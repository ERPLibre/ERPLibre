#!/usr/bin/env python3
# © 2026 TechnoLibre (http://www.technolibre.ca)
# License AGPL-3.0 or later (http://www.gnu.org/licenses/agpl)
"""ssh-audit : l'audit de la configuration d'un serveur SSH, et sa lecture.

ssh-audit ouvre une connexion SSH sans s'authentifier, lit la bannière et
les listes d'algorithmes que le serveur propose — échange de clés, clés
d'hôte, chiffrements, MAC — et juge chacun : `fail`, `warn` ou `info`. Avec
`-j`, il écrit ce jugement en un seul objet JSON sur la sortie standard ; ce
module le capture dans un fichier, puis en tire son propre résumé, les
recommandations, des lignes de sshd_config À RELIRE, la comparaison de deux
audits d'une même cible et un export Markdown.

Les rapports vont dans `private/security/ssh-audit/`, par
`security_tools.creer_dossier` : un dossier par exécution en 0700, chaque
fichier en 0600. Aucune ligne n'est jamais écrite dans /etc.

Codes de sortie de ssh-audit (`exitcodes.py`, identiques de la 2.x à la
3.9) : 0 rien à signaler, 1 erreur de connexion, 2 au moins un `warn`,
3 au moins un `fail` ou une politique non respectée, et -1 — lu 255 par le
shell — pour une erreur d'usage. Une exception non rattrapée sort en 1 par
le script `ssh-audit` que posent pip et les paquets, dont `main()` ne
rattrape rien, et en 255 seulement par `python -m ssh_audit`.

Une connexion TCP établie dont la bannière ou le KEXINIT manque sort en 1
APRÈS avoir écrit un objet JSON : bannière, cible et recommandations, mais
ni `kex` ni `key`, `enc`, `mac`. Ce module ne garde donc un audit que si le
code n'est pas une erreur et que l'objet porte `kex` (`passed` pour une
politique) ; sinon un audit vide passerait pour un serveur sans défaut.

Le JSON a changé de forme d'une version à l'autre ; la lecture accepte les
deux. Avant la 3.0, `enc` et `mac` sont des listes de noms et aucune entrée
ne porte de `notes` ; la 2.9 ajoute `recommendations` et `cves`, la 3.1
`additional_notes`, la 3.3 le `port` d'un audit de politique, et depuis la
3.3 `cves` reste vide : ssh-audit ne déduit plus de CVE du numéro de
version.

Les fonctions du haut sont pures pour se tester sans ssh-audit ; le mixin du
bas porte le dialogue.
"""

import json
import os
import re
import shutil
import subprocess
from collections import namedtuple

import click

from script.todo import security_tools as outils
from script.todo import ssh_config, todo_install
from script.todo.todo_i18n import t

OUTIL = "ssh-audit"
BINAIRE = "ssh-audit"
URL_PROJET = "https://github.com/jtesta/ssh-audit"
URL_GUIDES = "https://www.ssh-audit.com/hardening_guides.html"
# Le paquet porte le nom du binaire dans les quatre familles, sous Homebrew
# et sur PyPI. Aucune release GitHub ne publie de binaire Linux ou macOS :
# la voie de repli est pip.
INSTALLATION = outils.Installation(
    "ssh-audit",
    BINAIRE,
    paquets={famille: [BINAIRE] for famille in todo_install.FAMILIES},
    brew=BINAIRE,
    pip="ssh-audit",
    url=URL_PROJET,
)
# Les dérivées de RHEL ne livrent ssh-audit que par EPEL ; Fedora l'a dans
# ses dépôts.
OS_ID_EPEL = ("rhel", "centos", "almalinux", "rocky")

NOM_JSON = "ssh-audit.json"
NOM_POLITIQUE = "ssh-audit-policy.json"
NOM_SSHD = "sshd_config.suggested"
NOM_MARKDOWN = "ssh-audit-report.md"
PREFIXE_POLITIQUE = "policy_"

# Seuils de version de ssh-audit, chacun lu dans son journal des
# modifications : `-j` (2.1), `-P`/`-L` (2.3), `recommendations` (2.9),
# `notes` par algorithme (3.0), `--skip-rate-test` (3.2).
VERSION_JSON = (2, 1)
VERSION_POLITIQUE = (2, 3)
VERSION_RECOS = (2, 9)
VERSION_NOTES = (3, 0)
VERSION_SAUT_DEBIT = (3, 2)
# sshd_config(5) documente le préfixe « - », qui RETIRE des algorithmes de
# l'ensemble par défaut, pour Ciphers, MACs et KexAlgorithms ; OpenSSH
# l'accepte depuis la 7.5. Il ne le documente pas pour HostKeyAlgorithms,
# qui reçoit donc toujours une liste explicite.
OPENSSH_RETRAIT = (7, 5)

CODE_BON = 0
CODE_CONNEXION = 1
CODE_AVERTISSEMENT = 2
CODE_ECHEC = 3
CODE_INCONNU = 255
CODE_NON_LANCE = 127
# Codes après lesquels la sortie n'est jamais un audit complet, même quand
# elle porte un objet JSON.
CODES_SANS_AUDIT = (CODE_CONNEXION, CODE_INCONNU, CODE_NON_LANCE)
# La clé sans laquelle un fichier de rapport n'est pas un audit complet.
CLE_COMPLETE = {NOM_JSON: "kex", NOM_POLITIQUE: "passed"}

PORT_DEFAUT = 22
CIBLE_LOCALE = "local"
CIBLE_ALIAS = "alias"
CIBLE_SAISIE = "saisie"

# (clé du JSON, mot-clé de sshd_config) dans l'ordre où ssh-audit les
# affiche.
CATEGORIES = (
    ("kex", "KexAlgorithms"),
    ("key", "HostKeyAlgorithms"),
    ("enc", "Ciphers"),
    ("mac", "MACs"),
)
MOT_CLE_SSHD = dict(CATEGORIES)
RETRAIT_DOCUMENTE = ("kex", "enc", "mac")
NIVEAUX_NOTE = ("fail", "warn", "info")
NIVEAUX_RECO = ("critical", "warning", "informational")
ACTIONS_RECO = ("del", "chg", "add")
# Les pseudo-algorithmes d'échange de clés signalent une extension du
# protocole : sshd_config ne les accepte pas dans une liste explicite.
_PSEUDO_KEX = re.compile(r"^(ext-info-[cs]|kex-strict-[cs]-v00@openssh\.com)$")

# Note d'un algorithme : `niveau` vaut "fail", "warn" ou "info".
Note = namedtuple("Note", ("categorie", "algorithme", "niveau", "texte"))
# Recommandation : `niveau` vaut "critical", "warning" ou "informational",
# `action` "del", "chg" ou "add".
Reco = namedtuple("Reco", ("niveau", "action", "categorie", "nom", "notes"))

_HOTE = re.compile(r"^[A-Za-z0-9_%:.-]+$")
_OPENSSH = re.compile(r"OpenSSH[_-](\d+)\.(\d+)")
_VERSION_AIDE = re.compile(r"\bv(\d+\.\d+(?:\.\d+)?)\b")
_ANSI = re.compile(r"\x1b\[[0-9;]*m")


def libelle_categorie(categorie):
    """Le nom lisible d'une catégorie du JSON."""
    return {
        "kex": t("Key exchange"),
        "key": t("Host keys"),
        "enc": t("Ciphers"),
        "mac": t("MACs"),
    }.get(categorie, categorie)


def libelle_action(action):
    return {
        "del": t("remove"),
        "chg": t("change"),
        "add": t("add"),
    }.get(action, action)


def libelle_code(code):
    """Ce que dit le code de sortie de ssh-audit."""
    if code == CODE_BON:
        return t("nothing to report")
    if code == CODE_CONNEXION:
        return t("connection error, or crash of ssh-audit")
    if code == CODE_AVERTISSEMENT:
        return t("warnings found")
    if code == CODE_ECHEC:
        return t("failures found, or policy not met")
    if code == CODE_NON_LANCE:
        return t("ssh-audit could not be started")
    return t("usage error or crash of ssh-audit")


# --- Installation ----------------------------------------------------------


def trouver_binaire(base=None, which=shutil.which):
    """Le chemin de ssh-audit, ou None.

    Le venv dédié passe AVANT le PATH : il n'existe que si l'on y a posé
    la version de PyPI, faute d'une version assez récente dans les paquets
    du système — qui resterait sinon la première trouvée.
    """
    candidat = os.path.join(outils.chemin_venv(base), "bin", BINAIRE)
    if os.path.isfile(candidat) and os.access(candidat, os.X_OK):
        return candidat
    return outils.binaire(BINAIRE, which=which, base=base)


def dans_le_venv(chemin, base=None):
    """`chemin` est-il le ssh-audit du venv dédié ?"""
    venv = os.path.join(outils.chemin_venv(base), "")
    return bool(chemin) and os.path.abspath(chemin).startswith(venv)


def plan_epel(famille=None, os_id=None):
    """L'étape qui pose EPEL sur une dérivée de RHEL, ou []."""
    famille = famille or todo_install.family()
    if famille != "dnf":
        return []
    os_id = todo_install.os_id() if os_id is None else os_id
    if os_id not in OS_ID_EPEL:
        return []
    return [todo_install.install_command(["epel-release"], famille="dnf")]


def version_depuis_aide(texte):
    """La version lue dans l'aide de ssh-audit, en tuple, ou None.

    `-h` sert de sonde : `-V` n'existe pas dans toutes les versions, alors
    que l'aide s'ouvre partout par « # ssh-audit vX.Y.Z, <url> ». Cette
    ligne d'en-tête peut être en couleur : les codes ANSI sont retirés.
    """
    for ligne in _ANSI.sub("", texte or "").splitlines():
        if "ssh-audit" in ligne:
            trouve = _VERSION_AIDE.search(ligne)
            if trouve:
                return outils.version(trouve.group(1))
    return None


def version_lisible(version):
    return ".".join(str(n) for n in version) if version else "?"


# --- Cible -----------------------------------------------------------------


def port_valide(texte, defaut=PORT_DEFAUT):
    """Le port de `texte`, `defaut` si vide ; None hors de 1 à 65535."""
    texte = (texte or "").strip()
    if not texte:
        return defaut
    if not texte.isdigit():
        return None
    port = int(texte)
    return port if 1 <= port <= 65535 else None


def hote_valide(hote):
    """Un nom d'hôte ou une adresse passable à ssh-audit.

    Refuse le vide, tout blanc, et ce qui commence par « - » : un argument
    qui s'ouvre ainsi serait lu comme une option. Les crochets d'une adresse
    IPv6 sont retirés AVANT ce contrôle, par `analyser_cible`.
    """
    return bool(
        hote
        and not hote.startswith(("-", "."))
        and _HOTE.match(hote)
        and len(hote) <= 255
    )


def analyser_cible(texte, port_defaut=PORT_DEFAUT):
    """(hôte, port) de `hôte`, `hôte:port`, `[ipv6]:port` ou d'une adresse
    IPv6 nue. Lève ValueError sur tout le reste."""
    texte = (texte or "").strip()
    if not texte or any(c.isspace() for c in texte):
        raise ValueError(texte)
    crochets = re.fullmatch(r"\[([^\]]+)\](?::(\d*))?", texte)
    if crochets:
        hote, port = crochets.group(1), crochets.group(2)
    elif texte.count(":") == 1:
        hote, port = texte.split(":")
    else:
        hote, port = texte, None
    port = port_valide(port, defaut=port_defaut)
    if port is None or not hote_valide(hote):
        raise ValueError(texte)
    return hote, port


def hote_port(hote, port):
    """`hôte:port`, avec crochets autour d'une adresse IPv6."""
    return f"[{hote}]:{port}" if ":" in hote else f"{hote}:{port}"


def alias_ssh(chemin=None):
    """Les noms d'hôtes déclarés dans ~/.ssh/config, dans l'ordre du fichier.

    Ce qui est un nom de machine est tranché par `ssh_config.declared_names`.
    `Include` n'est pas suivi : un alias déclaré dans un fichier inclus
    reste invisible ici.
    """
    chemin = chemin or os.path.expanduser(os.path.join("~", ".ssh", "config"))
    noms = []
    try:
        with open(chemin, encoding="utf-8", errors="replace") as fichier:
            for ligne in fichier:
                for nom in ssh_config.declared_names(ligne) or ():
                    if nom not in noms:
                        noms.append(nom)
    except OSError:
        pass
    return noms


def lire_ssh_g(texte):
    """Les directives effectives d'un alias, lues dans la sortie de
    `ssh -G <alias>` : une paire « mot-clé valeur » par ligne, mot-clé en
    minuscules. Rend {mot-clé: valeur}, la première occurrence gagnante."""
    resultat = {}
    for ligne in (texte or "").splitlines():
        champs = ligne.strip().split(None, 1)
        if len(champs) == 2 and champs[0].lower() not in resultat:
            resultat[champs[0].lower()] = champs[1].strip()
    return resultat


def rebond(directives):
    """Le ProxyJump ou ProxyCommand d'un alias, ou "".

    ssh-audit ouvre lui-même sa connexion TCP : il ne passe ni par un
    rebond ni par une commande. Un alias qui en exige un n'est pas
    joignable directement par lui.
    """
    for cle in ("proxyjump", "proxycommand"):
        valeur = directives.get(cle, "")
        if valeur and valeur.lower() != "none":
            return valeur
    return ""


def cible_depuis_ssh_g(directives, alias):
    """(hôte, port) que `ssh -G` donne pour `alias` ; lève ValueError si
    l'hôte ou le port est illisible."""
    hote = directives.get("hostname") or alias
    port = port_valide(directives.get("port", ""))
    if port is None or not hote_valide(hote):
        raise ValueError(alias)
    return hote, port


# --- Commandes -------------------------------------------------------------


def commande_audit(chemin, hote, port, sauter_debit=False, politique=None):
    """La commande d'un audit, en liste d'arguments.

    `-j` écrit un seul objet JSON sur la sortie standard. Le port passe
    par `-p`, ce qui laisse l'hôte — même une adresse IPv6 — tel quel, et
    « -- » ferme les options avant lui. `sauter_debit` ajoute
    `--skip-rate-test` ; `politique` est le nom complet d'une politique
    intégrée, version comprise. Lève ValueError sur un argument qui serait
    lu comme une option.
    """
    if not hote_valide(hote) or port_valide(str(port)) is None:
        raise ValueError(hote)
    commande = [chemin, "-j", "-p", str(port)]
    if sauter_debit:
        commande.append("--skip-rate-test")
    if politique is not None:
        if not politique.strip() or politique.startswith("-"):
            raise ValueError(politique)
        commande += ["-P", politique]
    return commande + ["--", hote]


def politiques_depuis_sortie(texte):
    """Les politiques SERVEUR lues dans la sortie de `ssh-audit -L`.

    La liste suit l'en-tête « Server policies: », une ligne « * "Nom
    (version N)" » par politique, et s'arrête à « Client policies: ». Les
    guillemets et les couleurs ANSI sont retirés.
    """
    politiques, dans_serveur = [], False
    for ligne in _ANSI.sub("", texte or "").splitlines():
        propre = ligne.strip()
        if propre.lower().startswith("server policies"):
            dans_serveur = True
            continue
        if propre.lower().startswith("client policies"):
            dans_serveur = False
            continue
        if dans_serveur and propre.startswith("*"):
            nom = propre[1:].strip().strip('"').strip()
            if nom and not nom.startswith("-") and nom not in politiques:
                politiques.append(nom)
    return politiques


def extraire_json(texte):
    """L'objet JSON de la sortie de ssh-audit ; lève ValueError s'il n'y en
    a pas.

    La sortie de `-j` est un objet seul, mais une ligne de diagnostic peut
    le précéder : le décodage part alors de la première ligne qui s'ouvre
    sur « { ». Une liste, forme de `-T`, rend son premier objet.
    """
    texte = texte or ""
    try:
        donnees = json.loads(texte)
    except ValueError:
        donnees = None
        debut = 0
        for ligne in texte.splitlines(keepends=True):
            if ligne.lstrip().startswith("{"):
                try:
                    donnees, _ = json.JSONDecoder().raw_decode(
                        texte, debut + len(ligne) - len(ligne.lstrip())
                    )
                    break
                except ValueError:
                    pass
            debut += len(ligne)
    if isinstance(donnees, list) and donnees:
        donnees = donnees[0]
    if not isinstance(donnees, dict):
        raise ValueError(t("No JSON in the output of ssh-audit."))
    return donnees


def diagnostic(texte, limite=2000):
    """Ce que la sortie de ssh-audit porte hors de l'objet JSON : les lignes
    qui ne s'ouvrent pas sur « { », les `limite` derniers caractères. Le
    JSON tient sur une ligne et le message d'erreur le suit."""
    lignes = [
        ligne
        for ligne in (texte or "").splitlines()
        if ligne.strip() and not ligne.lstrip().startswith("{")
    ]
    return "\n".join(lignes)[-limite:]


def audit_complet(donnees, nom_fichier, code):
    """L'objet tiré de la sortie est-il un audit à garder ? Non après un
    code de `CODES_SANS_AUDIT`, ni sans la clé de `CLE_COMPLETE`."""
    if code in CODES_SANS_AUDIT:
        return False
    cle = CLE_COMPLETE.get(nom_fichier)
    return cle is None or cle in donnees


# --- Lecture d'un audit ----------------------------------------------------


def _textes(valeur):
    """Les chaînes non vides d'une liste de notes ; le reste est écarté."""
    if isinstance(valeur, str):
        valeur = [valeur]
    if not isinstance(valeur, list):
        return []
    return [v for v in valeur if isinstance(v, str) and v.strip()]


class Audit:
    """Le JSON d'un audit de serveur, et ce qu'on en lit.

    `donnees` est l'objet tel que ssh-audit l'écrit ; `dossier` est le
    dossier d'exécution qui le porte, "" hors de tout dossier.
    """

    def __init__(self, donnees, dossier=""):
        self.donnees = donnees if isinstance(donnees, dict) else {}
        self.dossier = dossier

    @classmethod
    def lire(cls, dossier):
        """L'audit d'un dossier d'exécution ; lève OSError ou ValueError."""
        donnees = outils.lire_json(os.path.join(dossier, NOM_JSON))
        if not isinstance(donnees, dict):
            raise ValueError(NOM_JSON)
        return cls(donnees, dossier=dossier)

    @property
    def nom(self):
        return os.path.basename(self.dossier.rstrip(os.sep))

    @property
    def cible(self):
        return str(
            self.donnees.get("target") or self.donnees.get("client_ip") or ""
        )

    @property
    def _banniere(self):
        banniere = self.donnees.get("banner")
        return banniere if isinstance(banniere, dict) else {}

    @property
    def banniere(self):
        return str(self._banniere.get("raw") or "")

    @property
    def logiciel(self):
        return str(self._banniere.get("software") or "")

    @property
    def protocole(self):
        """« 2.0 » : une chaîne depuis la 3.0, une liste [2, 0] avant."""
        brut = self._banniere.get("protocol")
        if isinstance(brut, list):
            return ".".join(str(x) for x in brut)
        return str(brut or "")

    @property
    def compression(self):
        brut = self.donnees.get("compression")
        return [str(c) for c in brut] if isinstance(brut, list) else []

    @property
    def version_openssh(self):
        """(majeure, mineure) d'un serveur OpenSSH, ou None pour un autre
        logiciel ou une bannière illisible."""
        for texte in (self.logiciel, self.banniere):
            trouve = _OPENSSH.search(texte)
            if trouve:
                return int(trouve.group(1)), int(trouve.group(2))
        return None

    def algorithmes(self, categorie):
        """[(nom, {niveau: [textes]})] d'une catégorie, dans l'ordre du
        serveur. Une entrée réduite à son nom (`enc`, `mac` avant la 3.0)
        rend un dict de notes vide."""
        resultat = []
        brut = self.donnees.get(categorie)
        for entree in brut if isinstance(brut, list) else []:
            if isinstance(entree, str):
                resultat.append((entree, {}))
            elif isinstance(entree, dict) and entree.get("algorithm"):
                notes = entree.get("notes")
                notes = notes if isinstance(notes, dict) else {}
                resultat.append(
                    (
                        str(entree["algorithm"]),
                        {n: _textes(notes.get(n)) for n in NIVEAUX_NOTE},
                    )
                )
        return resultat

    @property
    def a_des_notes(self):
        """Le JSON porte-t-il des notes par algorithme (ssh-audit ≥ 3.0) ?"""
        for categorie, _ in CATEGORIES:
            brut = self.donnees.get(categorie)
            for entree in brut if isinstance(brut, list) else []:
                if isinstance(entree, dict) and "notes" in entree:
                    return True
        return False

    @property
    def a_des_recommandations(self):
        """Le JSON porte-t-il la clé `recommendations` (ssh-audit ≥ 2.9) ?
        Vraie même vide : une clé vide dit « rien à changer », une clé
        absente dit « version trop ancienne pour en donner »."""
        return isinstance(self.donnees.get("recommendations"), dict)

    @property
    def notes(self):
        """Toutes les notes, catégorie par catégorie, `fail` puis `warn`
        puis `info` pour chaque algorithme."""
        resultat = []
        for categorie, _ in CATEGORIES:
            for nom, notes in self.algorithmes(categorie):
                for niveau in NIVEAUX_NOTE:
                    for texte in notes.get(niveau, []):
                        resultat.append(Note(categorie, nom, niveau, texte))
        return resultat

    @property
    def problemes(self):
        """Les notes `fail` et `warn`, celles que l'on corrige."""
        return [n for n in self.notes if n.niveau in ("fail", "warn")]

    def comptes(self):
        """[(catégorie, algorithmes, en fail, en warn)] : un algorithme
        compte une fois par niveau, quel que soit son nombre de notes."""
        resultat = []
        for categorie, _ in CATEGORIES:
            algos = self.algorithmes(categorie)
            resultat.append(
                (
                    categorie,
                    len(algos),
                    sum(1 for _, n in algos if n.get("fail")),
                    sum(1 for _, n in algos if n.get("warn")),
                )
            )
        return resultat

    @property
    def cves(self):
        """[(nom, score, description)] ; vide depuis ssh-audit 3.3."""
        resultat = []
        brut = self.donnees.get("cves")
        for cve in brut if isinstance(brut, list) else []:
            if isinstance(cve, dict):
                resultat.append(
                    (
                        str(cve.get("name", "")),
                        cve.get("cvssv2", ""),
                        str(cve.get("description", "")),
                    )
                )
            elif isinstance(cve, str):
                resultat.append((cve, "", ""))
        return resultat

    @property
    def recommandations(self):
        """Les recommandations, du niveau le plus grave au plus léger.

        Le JSON les range `{niveau: {action: {catégorie: [{name, notes}]}}}`
        — le niveau d'abord, puis l'action, puis la catégorie.
        """
        resultat = []
        brut = self.donnees.get("recommendations")
        brut = brut if isinstance(brut, dict) else {}
        niveaux = list(NIVEAUX_RECO) + [
            n for n in brut if n not in NIVEAUX_RECO
        ]
        for niveau in niveaux:
            actions = brut.get(niveau)
            if not isinstance(actions, dict):
                continue
            for action in ACTIONS_RECO:
                par_categorie = actions.get(action)
                if not isinstance(par_categorie, dict):
                    continue
                for categorie, _ in CATEGORIES:
                    items = par_categorie.get(categorie)
                    for item in items if isinstance(items, list) else []:
                        if isinstance(item, dict) and item.get("name"):
                            nom, notes = item["name"], item.get("notes", "")
                        elif isinstance(item, str):
                            nom, notes = item, ""
                        else:
                            continue
                        resultat.append(
                            Reco(niveau, action, categorie, str(nom), notes)
                        )
        return resultat

    @property
    def empreintes(self):
        """[(type de clé, algorithme de hachage, empreinte)]."""
        resultat = []
        brut = self.donnees.get("fingerprints")
        for fp in brut if isinstance(brut, list) else []:
            if isinstance(fp, dict):
                resultat.append(
                    (
                        str(fp.get("hostkey", "")),
                        str(fp.get("hash_alg", "")),
                        str(fp.get("hash", "")),
                    )
                )
        return resultat

    @property
    def notes_supplementaires(self):
        return _textes(self.donnees.get("additional_notes"))


class AuditPolitique:
    """Le JSON d'un audit de politique : `host`, `port` (3.3 et après),
    `policy`, `passed`, `errors` et `warnings`."""

    def __init__(self, donnees, dossier=""):
        self.donnees = donnees if isinstance(donnees, dict) else {}
        self.dossier = dossier

    @classmethod
    def lire(cls, dossier):
        donnees = outils.lire_json(os.path.join(dossier, NOM_POLITIQUE))
        if not isinstance(donnees, dict):
            raise ValueError(NOM_POLITIQUE)
        return cls(donnees, dossier=dossier)

    @property
    def nom(self):
        return os.path.basename(self.dossier.rstrip(os.sep))

    @property
    def politique(self):
        return str(self.donnees.get("policy") or "")

    @property
    def cible(self):
        hote = str(self.donnees.get("host") or "")
        port = self.donnees.get("port")
        return hote_port(hote, port) if hote and port else hote

    @property
    def reussi(self):
        return self.donnees.get("passed") is True

    @property
    def ecarts(self):
        """[(champ, attendu, optionnel, constaté)], chaque liste jointe par
        des virgules ; une erreur réduite à un texte rend (texte, "", "",
        "")."""

        def joindre(valeur):
            if isinstance(valeur, list):
                return ", ".join(str(v) for v in valeur if str(v))
            return str(valeur or "")

        resultat = []
        brut = self.donnees.get("errors")
        for erreur in brut if isinstance(brut, list) else []:
            if isinstance(erreur, dict):
                resultat.append(
                    (
                        str(erreur.get("mismatched_field", "")),
                        joindre(erreur.get("expected_required")),
                        joindre(erreur.get("expected_optional")),
                        joindre(erreur.get("actual")),
                    )
                )
            elif isinstance(erreur, str):
                resultat.append((erreur.strip(), "", "", ""))
        return resultat

    @property
    def avertissements(self):
        return _textes(self.donnees.get("warnings"))


# --- Analyse ---------------------------------------------------------------


def _cle(note):
    return (note.categorie, note.algorithme, note.niveau, note.texte)


def comparer(ancien, nouveau):
    """Les notes `fail` et `warn` apparues et résolues d'`ancien` à
    `nouveau` : {"apparus": [Note], "resolus": [Note]}, chaque liste dans
    l'ordre de l'audit qui la porte. Une note se reconnaît à sa catégorie,
    son algorithme, son niveau et son texte."""
    avant = {_cle(n) for n in ancien.problemes}
    apres = {_cle(n) for n in nouveau.problemes}
    return {
        "apparus": [n for n in nouveau.problemes if _cle(n) not in avant],
        "resolus": [n for n in ancien.problemes if _cle(n) not in apres],
    }


def lignes_sshd(audit):
    """Les lignes de sshd_config que suggèrent les recommandations `del` et
    `add` de niveau critical ou warning, commentaires compris. Liste vide
    quand rien n'est à changer, et pour un serveur dont la bannière
    n'annonce pas OpenSSH : Dropbear, libssh ou un équipement réseau n'ont
    pas de sshd_config, leurs recommandations se lisent telles quelles.

    Pour Ciphers, MACs et KexAlgorithms d'un OpenSSH ≥ 7.5, sans ajout, la
    forme « -a,b » retire seulement ce qu'il faut de l'ensemble PAR DÉFAUT.
    Partout ailleurs, la ligne est la liste explicite : les algorithmes que
    le serveur propose, moins les retraits, plus les ajouts, sans les
    pseudo-algorithmes d'échange de clés. Une recommandation `chg` devient
    un commentaire : elle vise une taille de module, pas une liste.
    """
    lignes = []
    openssh = audit.version_openssh
    if openssh is None:
        return lignes
    recos = recommandations_a_suivre(audit)
    for categorie, mot_cle in CATEGORIES:
        retraits = [
            r.nom
            for r in recos
            if r.categorie == categorie and r.action == "del"
        ]
        ajouts = [
            r.nom
            for r in recos
            if r.categorie == categorie and r.action == "add"
        ]
        for r in recos:
            if r.categorie == categorie and r.action == "chg":
                lignes.append(f"# {mot_cle}: {r.nom} — {r.notes}".rstrip(" —"))
        if not retraits and not ajouts:
            continue
        retraits = list(dict.fromkeys(retraits))
        ajouts = list(dict.fromkeys(ajouts))
        if (
            categorie in RETRAIT_DOCUMENTE
            and not ajouts
            and openssh >= OPENSSH_RETRAIT
        ):
            lignes.append(f"{mot_cle} -{','.join(retraits)}")
            continue
        proposes = [nom for nom, _ in audit.algorithmes(categorie)]
        liste = [
            nom
            for nom in proposes + [a for a in ajouts if a not in proposes]
            if nom not in retraits and not _PSEUDO_KEX.match(nom)
        ]
        if liste:
            lignes.append(f"{mot_cle} {','.join(liste)}")
        else:
            lignes.append(
                f"# {mot_cle}: "
                + t("removing %s leaves no algorithm") % ",".join(retraits)
            )
    return lignes


def recommandations_a_suivre(audit):
    """Les recommandations de niveau critical ou warning."""
    return [r for r in audit.recommandations if r.niveau != "informational"]


_LIGNE_RETRAIT = re.compile(r"^\w+ -")


def avertissements_sshd(lignes):
    """Les mises en garde qui accompagnent `lignes` de `lignes_sshd`, au
    terminal comme dans l'export : rien n'est appliqué par TODO, la forme
    « - » quand une ligne l'emploie, la seconde session ouverte."""
    textes = [
        t(
            "Never applied by TODO. sshd keeps the first value of each"
            " keyword: replace an existing line rather than adding one,"
            " then validate with « sudo sshd -t » before reloading sshd."
        )
    ]
    if any(_LIGNE_RETRAIT.match(ligne) for ligne in lignes):
        textes.append(
            t(
                "The « - » form removes from the DEFAULT set (OpenSSH %s and"
                " later), not from a list already written in sshd_config."
            )
            % version_lisible(OPENSSH_RETRAIT)
        )
    textes.append(t("Keep a second session open while reloading sshd."))
    return textes


def message_sans_recommandations():
    """Ce qu'on dit d'un audit sans clé `recommendations`."""
    return t(
        "This audit comes from an ssh-audit older than %s, which gives no"
        " recommendation (notes per algorithm need %s): use « Install or"
        " update ssh-audit », then audit again."
    ) % (version_lisible(VERSION_RECOS), version_lisible(VERSION_NOTES))


def message_hors_openssh():
    return t(
        "The server does not announce OpenSSH: it has no sshd_config, apply"
        " the recommendations in its own configuration."
    )


def en_markdown(audit):
    """L'audit en Markdown : en-tête, comptes par catégorie, notes `fail`
    et `warn`, recommandations, lignes de sshd_config à relire, empreintes."""

    def cellule(texte):
        return str(texte or "").replace("|", "\\|").replace("\n", " ")

    lignes = [
        f"# ssh-audit — {audit.nom or audit.cible}",
        "",
        f"- {t('Target:')} {audit.cible}",
        f"- {t('Banner:')} {audit.banniere}",
        f"- {t('Software:')} {audit.logiciel or '?'}",
        f"- {t('Compression:')} {', '.join(audit.compression) or '?'}",
        "",
        f"## {t('Algorithms')}",
        "",
        f"| {t('Category')} | {t('Algorithms')} | fail | warn |",
        "|---|---|---|---|",
    ]
    for categorie, nombre, echecs, alertes in audit.comptes():
        lignes.append(
            f"| {libelle_categorie(categorie)} | {nombre} | {echecs}"
            f" | {alertes} |"
        )
    lignes.append("")
    problemes = audit.problemes
    lignes += [f"## {t('Failures and warnings')} ({len(problemes)})", ""]
    if problemes:
        lignes += [
            f"| {t('Category')} | {t('Algorithm')} | {t('Level')}"
            f" | {t('Note')} |",
            "|---|---|---|---|",
        ]
        for n in problemes:
            lignes.append(
                f"| {libelle_categorie(n.categorie)}"
                f" | `{cellule(n.algorithme)}`"
                f" | {n.niveau} | {cellule(n.texte)} |"
            )
    else:
        lignes.append(t("None."))
    lignes.append("")
    recos = audit.recommandations
    lignes += [f"## {t('Recommendations')} ({len(recos)})", ""]
    if recos:
        lignes += [
            f"| {t('Level')} | {t('Action')} | {t('Category')}"
            f" | {t('Algorithm')} | {t('Note')} |",
            "|---|---|---|---|---|",
        ]
        for r in recos:
            lignes.append(
                f"| {r.niveau} | {libelle_action(r.action)}"
                f" | {libelle_categorie(r.categorie)} | `{cellule(r.nom)}`"
                f" | {cellule(r.notes)} |"
            )
        if audit.version_openssh is None:
            lignes += ["", message_hors_openssh()]
    elif not audit.a_des_recommandations:
        lignes.append(message_sans_recommandations())
    else:
        lignes.append(t("None."))
    lignes.append("")
    cves = audit.cves
    if cves:
        lignes += [f"## CVE ({len(cves)})", ""]
        for nom, score, description in cves:
            lignes.append(f"- {nom} ({score}) {cellule(description)}")
        lignes.append("")
    suggestion = lignes_sshd(audit)
    if suggestion:
        lignes += [f"## {t('sshd_config lines to review')}", ""]
        lignes += [f"- {texte}" for texte in avertissements_sshd(suggestion)]
        lignes += [
            "",
            "```",
            *suggestion,
            "```",
            "",
        ]
    if audit.empreintes:
        lignes += [f"## {t('Host key fingerprints')}", ""]
        for cle, algo, empreinte in audit.empreintes:
            lignes.append(f"- {cle} {algo}: `{empreinte}`")
        lignes.append("")
    if audit.notes_supplementaires:
        lignes += [f"## {t('Additional notes')}", ""]
        lignes += [f"- {cellule(n)}" for n in audit.notes_supplementaires]
        lignes.append("")
    return "\n".join(lignes)


# --- Tableau de bord -------------------------------------------------------

NOM_TABLEAU = "ssh-audit"


def resume_tableau_de_bord(base=None):
    """La ligne de ssh-audit au tableau de bord, lue dans l'exécution la
    plus récente rangée sous `base` : un audit de serveur ou un audit de
    politique, selon lequel des deux est le dernier.

    Un audit de serveur est ETAT_CRITIQUE dès qu'un algorithme est en
    `fail`, qu'une CVE est citée ou qu'une recommandation est `critical`
    (la seule trace d'un `fail` dans le JSON d'avant la 3.0, sans notes) ;
    ETAT_ATTENTION sur un `warn` ou une recommandation `warning` ; ETAT_OK
    sinon. Un audit de politique est ETAT_OK si elle est respectée,
    ETAT_CRITIQUE sinon — ssh-audit range ce cas avec les `fail` sous son
    code de sortie 3. Ne lance rien et ne lève jamais.
    """
    dossier = ""
    try:
        audits = outils.executions_connues(OUTIL, NOM_JSON, base=base)
        politiques = outils.executions_connues(OUTIL, NOM_POLITIQUE, base=base)
        if not audits and not politiques:
            return outils.resume_jamais(NOM_TABLEAU, cle=OUTIL)
        # Le nom commence par l'horodatage : le plus grand est le dernier.
        dossier = max(audits[:1] + politiques[:1], key=os.path.basename)
        if politiques and dossier == politiques[0]:
            return _tableau_politique(AuditPolitique.lire(dossier))
        return _tableau_audit(Audit.lire(dossier))
    except Exception as erreur:  # le tableau de bord ne lève jamais
        return outils.resume(
            NOM_TABLEAU,
            outils.ETAT_INCONNU,
            f"{t('Report not readable:')} {erreur}",
            dossier,
            cle=OUTIL,
        )


def _tableau_audit(audit):
    """La ligne du tableau de bord d'un audit de serveur."""
    comptes = audit.comptes()
    echecs = sum(c[2] for c in comptes)
    alertes = sum(c[3] for c in comptes)
    cves = audit.cves
    recos = audit.recommandations
    recos_critiques = sum(1 for r in recos if r.niveau == "critical")
    recos_alertes = sum(1 for r in recos if r.niveau == "warning")
    if echecs or cves or recos_critiques:
        etat = outils.ETAT_CRITIQUE
    elif alertes or recos_alertes:
        etat = outils.ETAT_ATTENTION
    else:
        etat = outils.ETAT_OK
    titre = t("%s: %s algorithm(s) in fail, %s in warn, %s CVE(s)") % (
        audit.cible or "?",
        echecs,
        alertes,
        len(cves),
    )
    details = [
        f"{t('Target:')} {audit.cible or '?'}",
        f"{t('Software:')} {audit.logiciel or '?'}",
    ]
    for categorie, nombre, en_echec, en_alerte in comptes:
        details.append(
            f"{libelle_categorie(categorie)}: {nombre}"
            f" {t('algorithm(s)')}, {en_echec} fail, {en_alerte} warn"
        )
    details.append(
        f"{t('Recommendations')}: {len(recos)}"
        f" — {t('critical:')} {recos_critiques}"
    )
    for nom, score, _ in cves:
        details.append(f"CVE {nom} ({score})" if score else f"CVE {nom}")
    if not audit.a_des_recommandations:
        details.append(f"⚠ {message_sans_recommandations()}")
    return outils.resume(
        NOM_TABLEAU, etat, titre, audit.dossier, details, cle=OUTIL
    )


def _tableau_politique(audit):
    """La ligne du tableau de bord d'un audit de politique."""
    if audit.reussi:
        etat, verdict = outils.ETAT_OK, t("Policy met")
    else:
        etat, verdict = outils.ETAT_CRITIQUE, t("Policy not met")
    titre = f"{audit.cible or '?'}: {verdict}"
    details = [
        f"{t('Target:')} {audit.cible or '?'}",
        f"{t('Policy:')} {audit.politique or '?'}",
    ]
    details += [f"• {champ}" for champ, _, _, _ in audit.ecarts]
    details += [f"⚠ {a}" for a in audit.avertissements]
    return outils.resume(
        NOM_TABLEAU, etat, titre, audit.dossier, details, cle=OUTIL
    )


# --- Menu ------------------------------------------------------------------


class SshAuditMenuMixin(outils.SecurityToolMixin):
    """TODO › Execute › Security › ssh-audit."""

    def prompt_execute_ssh_audit(self):
        print(t("ssh-audit - Configuration audit of an SSH server"))
        choices = [
            {"section": t("ssh-audit: installation")},
            {"prompt_description": t("Status of ssh-audit and its reports")},
            {"prompt_description": t("Install or update ssh-audit")},
            {"section": t("ssh-audit: audit")},
            {"prompt_description": t("Audit this machine (localhost)")},
            {"prompt_description": t("Audit a host of ~/.ssh/config")},
            {"prompt_description": t("Audit a host typed by hand")},
            {"prompt_description": t("Audit against a built-in policy")},
            {"section": t("ssh-audit: analysis")},
            {"prompt_description": t("Summary of an audit")},
            {"prompt_description": t("Recommendations of an audit")},
            {"prompt_description": t("sshd_config lines to review")},
            {"prompt_description": t("Compare two audits")},
            {"prompt_description": t("Export an audit to Markdown")},
        ]
        help_info = self.fill_help_info(choices)
        while True:
            status = click.prompt(help_info)
            print()
            if status == "0":
                return False
            elif status == "1":
                self.execute_ssh_audit_status()
            elif status == "2":
                self.execute_ssh_audit_install()
            elif status == "3":
                self.execute_ssh_audit_audit(CIBLE_LOCALE)
            elif status == "4":
                self.execute_ssh_audit_audit(CIBLE_ALIAS)
            elif status == "5":
                self.execute_ssh_audit_audit(CIBLE_SAISIE)
            elif status == "6":
                self.execute_ssh_audit_policy()
            elif status == "7":
                self.execute_ssh_audit_summary()
            elif status == "8":
                self.execute_ssh_audit_recommendations()
            elif status == "9":
                self.execute_ssh_audit_sshd_config()
            elif status == "10":
                self.execute_ssh_audit_compare()
            elif status == "11":
                self.execute_ssh_audit_export()
            else:
                print(t("Command not found !"))

    # --- Installation ---

    def execute_ssh_audit_status(self):
        chemin = trouver_binaire()
        if chemin:
            print(f"✅ {t('ssh-audit installed:')} {chemin}")
            version = self._ssh_audit_version(chemin)
            print(f"\t{t('ssh-audit version:')} {version_lisible(version)}")
            self._ssh_audit_avertir_version(version)
        else:
            print(f"⚠ {t('ssh-audit is not installed.')}")
        dossier = outils.dossier_rapports(OUTIL)
        audits = outils.executions_connues(OUTIL, NOM_JSON)
        politiques = outils.executions_connues(OUTIL, NOM_POLITIQUE)
        print(f"{t('Reports folder:')} {dossier}")
        print(f"{t('Audits kept:')} {len(audits)}")
        for chemin_audit in audits[:5]:
            self._ssh_audit_ligne(chemin_audit)
        print(f"{t('Policy audits kept:')} {len(politiques)}")
        for chemin_politique in politiques[:5]:
            self._ssh_audit_ligne_politique(chemin_politique)

    def execute_ssh_audit_install(self):
        """Pose ou met à jour ssh-audit par la voie qui l'a posé : le venv
        dédié par pip, sinon le gestionnaire de paquets. Une version sans
        notes par algorithme (< 3.0) propose ensuite celle de PyPI."""
        chemin = trouver_binaire()
        if not chemin:
            self._ssh_audit_installer()
        elif dans_le_venv(chemin):
            print(f"✅ {t('ssh-audit installed:')} {chemin}")
            self._secu_installer_pip(INSTALLATION)
        else:
            print(f"✅ {t('ssh-audit installed:')} {chemin}")
            self._secu_installer(INSTALLATION, mise_a_jour=True)
        # Les installateurs communs rendent le premier du PATH ; le venv
        # dédié, s'il vient d'être posé, passe devant.
        chemin = trouver_binaire()
        if not chemin:
            return
        version = self._ssh_audit_version(chemin)
        print(f"\t{t('ssh-audit version:')} {version_lisible(version)}")
        if (
            version
            and version < VERSION_NOTES
            and not dans_le_venv(chemin)
            and INSTALLATION.pip
        ):
            self._ssh_audit_avertir_version(version)
            self._secu_installer_pip(INSTALLATION)

    def _ssh_audit_installer(self):
        """Pose ssh-audit, EPEL d'abord sur une dérivée de RHEL ; rend son
        chemin, ou None."""
        etapes = plan_epel()
        if etapes:
            print(t("On this system, ssh-audit comes from EPEL."))
            todo_install.ask_and_install(
                self.execute,
                etapes,
                f"💬 {t('Enable EPEL first? (Y/n): ')}",
                self._is_yes_default_yes,
            )
        self._secu_installer(INSTALLATION)
        return trouver_binaire()

    def _ssh_audit_assurer(self):
        """(chemin, version) de ssh-audit, installé au besoin ; None si
        refusé ou trop ancien pour écrire du JSON."""
        chemin = trouver_binaire() or self._ssh_audit_installer()
        if not chemin:
            return None
        version = self._ssh_audit_version(chemin)
        if version and version < VERSION_JSON:
            message = t(
                "ssh-audit %s cannot write JSON; it needs %s or later."
            ) % (version_lisible(version), version_lisible(VERSION_JSON))
            print(f"❌ {message}")
            print(f"  {t('Use « Install or update ssh-audit ».')}")
            return None
        self._ssh_audit_avertir_version(version)
        return chemin, version

    def _ssh_audit_avertir_version(self, version):
        if version and version < VERSION_NOTES:
            message = t(
                "ssh-audit older than %s: its JSON carries no note per"
                " algorithm, the analysis stays partial."
            ) % version_lisible(VERSION_NOTES)
            print(f"⚠ {message}")

    def _ssh_audit_version(self, chemin):
        _, texte = self._ssh_audit_sortie([chemin, "-h"])
        return version_depuis_aide(texte)

    # --- Audit ---

    def execute_ssh_audit_audit(self, genre):
        outil = self._ssh_audit_assurer()
        if not outil:
            return
        chemin, version = outil
        cible = self._ssh_audit_cible(genre)
        if not cible:
            return
        hote, port = cible
        commande = commande_audit(
            chemin,
            hote,
            port,
            sauter_debit=self._ssh_audit_sauter_debit(version),
        )
        self._ssh_audit_executer(commande, hote_port(hote, port), NOM_JSON)

    def execute_ssh_audit_policy(self):
        outil = self._ssh_audit_assurer()
        if not outil:
            return
        chemin, version = outil
        if version and version < VERSION_POLITIQUE:
            message = t(
                "Policy audits need ssh-audit %s or later."
            ) % version_lisible(VERSION_POLITIQUE)
            print(f"❌ {message}")
            return
        _, texte = self._ssh_audit_sortie([chemin, "-L"])
        politiques = politiques_depuis_sortie(texte)
        if not politiques:
            print(f"❌ {t('ssh-audit listed no server policy.')}")
            return
        for i, nom in enumerate(politiques, 1):
            print(f"\t{i}: {nom}")
        index = self._secu_choisir(
            politiques, t("Policy number (default: %s): ")
        )
        if index is None:
            return
        print(t("Target of the policy audit:"))
        print(f"\t1: {t('Audit this machine (localhost)')}")
        print(f"\t2: {t('Audit a host of ~/.ssh/config')}")
        print(f"\t3: {t('Audit a host typed by hand')}")
        genres = [CIBLE_LOCALE, CIBLE_ALIAS, CIBLE_SAISIE]
        choix = self._secu_choisir(genres, t("Target number (default: %s): "))
        if choix is None:
            return
        cible = self._ssh_audit_cible(genres[choix])
        if not cible:
            return
        hote, port = cible
        commande = commande_audit(
            chemin,
            hote,
            port,
            sauter_debit=self._ssh_audit_sauter_debit(version),
            politique=politiques[index],
        )
        self._ssh_audit_executer(
            commande,
            PREFIXE_POLITIQUE + hote_port(hote, port),
            NOM_POLITIQUE,
        )

    def _ssh_audit_sauter_debit(self, version):
        """Demande s'il faut sauter le test de débit de connexions ; False
        quand la version ne connaît pas l'option."""
        if version and version < VERSION_SAUT_DEBIT:
            return False
        print(
            t(
                "The connection rate test opens up to 38 connections in 1.5 s"
                " to detect the DHEat denial of service; it can trip"
                " fail2ban or MaxStartups."
            )
        )
        return self._is_yes(
            input(f"💬 {t('Skip the connection rate test? (y/N): ')}")
        )

    def _ssh_audit_cible(self, genre):
        """(hôte, port) à auditer selon `genre`, ou None."""
        if genre == CIBLE_LOCALE:
            port = port_valide(
                input(f"💬 {t('SSH port (default: %s): ') % PORT_DEFAUT}")
            )
            if port is None:
                print(t("Invalid port: 1 to 65535."))
                return None
            return "localhost", port
        if genre == CIBLE_ALIAS:
            cible = self._ssh_audit_cible_alias()
        else:
            texte = input(f"💬 {t('Host to audit, host[:port]: ')}")
            try:
                cible = analyser_cible(texte)
            except ValueError:
                regle = t(
                    "a name or an address, without spaces, not starting with"
                    " « - », port 1 to 65535."
                )
                print(f"❌ {t('Invalid target:')} '{texte.strip()}' — {regle}")
                return None
        if not cible:
            return None
        rappel = t(
            "Audit only servers you are responsible for, or that you are"
            " allowed in writing to test."
        )
        print(f"⚠ {rappel}")
        if not self._is_yes_default_yes(
            input(
                f"💬 {t('Audit %s? (Y/n): ') % hote_port(cible[0], cible[1])}"
            )
        ):
            print(t("Cancelled."))
            return None
        return cible

    def _ssh_audit_cible_alias(self):
        """(hôte, port) d'un alias de ~/.ssh/config, résolu par `ssh -G`,
        ou None."""
        alias = alias_ssh()
        if not alias:
            print(t("No host declared in ~/.ssh/config."))
            return None
        for i, nom in enumerate(alias, 1):
            print(f"\t{i}: {nom}")
        reponse = input(f"{t('Host (number or name):')} ").strip()
        if reponse.isdigit() and 1 <= int(reponse) <= len(alias):
            nom = alias[int(reponse) - 1]
        elif reponse in alias:
            nom = reponse
        else:
            print(f"{t('Error, cannot understand value')} '{reponse}'")
            return None
        if not hote_valide(nom):
            print(f"❌ {t('Invalid target:')} '{nom}'")
            return None
        code, texte = self._ssh_audit_sortie(["ssh", "-G", nom])
        if code != 0:
            print(f"❌ {t('ssh -G could not resolve the host:')} {nom}")
            return None
        directives = lire_ssh_g(texte)
        saut = rebond(directives)
        if saut:
            message = t(
                "%s goes through ProxyJump or ProxyCommand (%s): ssh-audit"
                " connects directly and cannot follow it. Audit the last hop"
                " from a machine that reaches it."
            ) % (nom, saut)
            print(f"⚠ {message}")
            return None
        try:
            return cible_depuis_ssh_g(directives, nom)
        except ValueError:
            print(f"❌ {t('Invalid target:')} '{nom}'")
            return None

    def _ssh_audit_executer(self, commande, suffixe, nom_fichier):
        """Lance `commande`, sa sortie standard capturée dans `nom_fichier`
        d'un nouveau dossier d'exécution, puis résume ce qui revient. Un
        dossier sans audit complet — pas de JSON, un code d'erreur, ou un
        objet sans la clé de `CLE_COMPLETE` — est retiré, après avoir
        montré ce que la sortie porte hors du JSON."""
        try:
            dossier = outils.creer_dossier(OUTIL, suffixe)
        except OSError as erreur:
            print(f"❌ {t('Cannot create the reports folder:')} {erreur}")
            return
        fichier = os.path.join(dossier, nom_fichier)
        outils.afficher_commande(commande)
        code = self._ssh_audit_lancer_vers(commande, fichier)
        outils.proteger(fichier)
        print(f"{t('Exit code of ssh-audit:')} {code} — {libelle_code(code)}")
        try:
            with open(fichier, encoding="utf-8", errors="replace") as f:
                texte = f.read()
        except OSError:
            texte = ""
        try:
            donnees = extraire_json(texte)
            if not audit_complet(donnees, nom_fichier, code):
                raise ValueError(t("ssh-audit did not complete the audit."))
        except ValueError as erreur:
            print(f"❌ {erreur}")
            reste = diagnostic(texte)
            if reste:
                print(reste)
            shutil.rmtree(dossier, ignore_errors=True)
            return
        outils.ecrire_prive(fichier, json.dumps(donnees, indent=2) + "\n")
        print(f"\n✅ {t('Audit kept in:')} {dossier}")
        if nom_fichier == NOM_POLITIQUE:
            self._ssh_audit_resume_politique(AuditPolitique(donnees, dossier))
        else:
            self._ssh_audit_resume(Audit(donnees, dossier))

    def _ssh_audit_lancer_vers(self, commande, fichier):
        """Lance `commande`, sa sortie standard vers `fichier` créé en 0600,
        l'erreur standard au terminal ; rend le code de sortie, 127 si elle
        ne se lance pas (`CODE_NON_LANCE`). La commande et son code vont au
        journal de TODO."""
        from script.todo import todo_journal

        try:
            descripteur = os.open(
                fichier, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600
            )
            with os.fdopen(descripteur, "w", encoding="utf-8") as sortie:
                return todo_journal.lancer_au_terminal(
                    commande, stdout=sortie
                ).returncode
        except (OSError, subprocess.SubprocessError) as erreur:
            print(f"❌ {erreur}")
            return CODE_NON_LANCE

    @staticmethod
    def _ssh_audit_sortie(commande):
        return outils.sortie(commande)

    # --- Analyse ---

    def execute_ssh_audit_summary(self):
        audit = self._ssh_audit_choisir()
        if audit:
            self._ssh_audit_resume(audit)

    def execute_ssh_audit_recommendations(self):
        audit = self._ssh_audit_choisir()
        if not audit:
            return
        if not audit.a_des_recommandations:
            print(f"⚠ {message_sans_recommandations()}")
            return
        recos = audit.recommandations
        if not recos:
            print(t("No recommendation in this audit."))
            return
        icones = {"critical": "❌", "warning": "⚠"}
        for r in recos:
            note = f" ({r.notes})" if r.notes else ""
            print(
                f"{icones.get(r.niveau, 'ℹ')} {r.niveau} —"
                f" {libelle_action(r.action)}"
                f" — {libelle_categorie(r.categorie)}: {r.nom}{note}"
            )
        print(f"\n{t('Hardening guides:')} {URL_GUIDES}")

    def execute_ssh_audit_sshd_config(self):
        audit = self._ssh_audit_choisir()
        if not audit:
            return
        if not audit.a_des_recommandations:
            print(f"⚠ {message_sans_recommandations()}")
            return
        if audit.version_openssh is None:
            self._ssh_audit_hors_openssh(audit)
            return
        lignes = lignes_sshd(audit)
        if not lignes:
            print(
                t("Nothing to change in sshd_config according to this audit.")
            )
            return
        print(f"── {t('sshd_config lines to review')} ──")
        print("\n".join(lignes))
        print()
        for texte in avertissements_sshd(lignes):
            print(texte)
        cible = os.path.join(audit.dossier, NOM_SSHD)
        try:
            outils.ecrire_prive(cible, "\n".join(lignes) + "\n")
        except OSError as erreur:
            print(f"❌ {erreur}")
            return
        print(f"✅ {t('Lines kept in:')} {cible}")

    def execute_ssh_audit_compare(self):
        if len(outils.executions_connues(OUTIL, NOM_JSON)) < 2:
            print(t("Two audits are needed to compare."))
            return
        print(t("Older audit:"))
        ancien = self._ssh_audit_choisir(defaut=1)
        if not ancien:
            return
        print(t("Newer audit:"))
        nouveau = self._ssh_audit_choisir(defaut=0)
        if not nouveau:
            return
        if ancien.cible != nouveau.cible:
            print(
                f"⚠ {t('The two audits target different servers:')}"
                f" {ancien.cible} ≠ {nouveau.cible}"
            )
            if not self._is_yes(input(t("Continue anyway? (y/N): "))):
                return
        ecart = comparer(ancien, nouveau)
        for titre, notes, signe in (
            (t("New findings"), ecart["apparus"], "+"),
            (t("Resolved findings"), ecart["resolus"], "-"),
        ):
            print(f"\n── {titre} ({len(notes)}) ──")
            for n in notes:
                print(
                    f" {signe} [{n.niveau}] {libelle_categorie(n.categorie)}"
                    f" {n.algorithme}: {n.texte}"
                )

    def execute_ssh_audit_export(self):
        audit = self._ssh_audit_choisir()
        if not audit:
            return
        cible = os.path.join(audit.dossier, NOM_MARKDOWN)
        try:
            outils.ecrire_prive(cible, en_markdown(audit))
        except OSError as erreur:
            print(f"❌ {erreur}")
            return
        print(f"✅ {t('Markdown written:')} {cible}")

    # --- Aides ---

    def _ssh_audit_hors_openssh(self, audit):
        """Les changements critical et warning d'un serveur qui n'est pas
        OpenSSH, sans ligne de sshd_config ni conseil `sshd -t`."""
        print(f"ℹ {message_hors_openssh()}")
        print(f"{t('Banner:')} {audit.banniere or '?'}")
        recos = recommandations_a_suivre(audit)
        if not recos:
            print(t("No recommendation in this audit."))
            return
        for r in recos:
            print(
                f"\t{r.niveau} — {libelle_action(r.action)}"
                f" — {libelle_categorie(r.categorie)}: {r.nom}"
            )

    def _ssh_audit_choisir(self, defaut=0):
        """L'audit choisi parmi ceux gardés, ou None ; Entrée seule prend le
        `defaut`-ième, le plus récent par défaut."""
        audits = outils.executions_connues(OUTIL, NOM_JSON)
        if not audits:
            print(
                t("No audit yet: run « %s » first.")
                % t("Audit this machine (localhost)")
            )
            return None
        for i, chemin in enumerate(audits, 1):
            self._ssh_audit_ligne(chemin, numero=i)
        index = self._secu_choisir(
            audits, t("Audit number (default: %s): "), defaut=defaut
        )
        if index is None:
            return None
        try:
            return Audit.lire(audits[index])
        except (OSError, ValueError) as erreur:
            print(f"❌ {t('Report not readable:')} {erreur}")
            return None

    def _ssh_audit_ligne(self, chemin, numero=None):
        try:
            audit = Audit.lire(chemin)
        except (OSError, ValueError):
            return
        echecs = sum(1 for n in audit.problemes if n.niveau == "fail")
        alertes = sum(1 for n in audit.problemes if n.niveau == "warn")
        tete = f"\t{numero}: " if numero else "\t"
        print(
            f"{tete}{audit.nom} — {audit.cible}, {echecs} fail,"
            f" {alertes} warn"
        )

    def _ssh_audit_ligne_politique(self, chemin):
        try:
            audit = AuditPolitique.lire(chemin)
        except (OSError, ValueError):
            return
        etat = t("Policy met") if audit.reussi else t("Policy not met")
        print(f"\t{audit.nom} — {audit.politique}: {etat}")

    def _ssh_audit_resume(self, audit):
        print(f"\n── {t('ssh-audit report')} {audit.nom} ──")
        print(f"{t('Target:')} {audit.cible}")
        print(f"{t('Banner:')} {audit.banniere}")
        print(f"{t('Software:')} {audit.logiciel or '?'}")
        print(f"{t('Compression:')} {', '.join(audit.compression) or '?'}")
        if not audit.a_des_recommandations:
            print(f"⚠ {message_sans_recommandations()}")
        elif not audit.a_des_notes:
            message = t(
                "This audit carries no note per algorithm: only the"
                " recommendations can be read."
            )
            print(f"⚠ {message}")
        for categorie, nombre, echecs, alertes in audit.comptes():
            print(
                f"\t{libelle_categorie(categorie)}: {nombre}"
                f" {t('algorithm(s)')}, {echecs} fail, {alertes} warn"
            )
        for n in audit.problemes:
            icone = "❌" if n.niveau == "fail" else "⚠"
            print(
                f"\t{icone} [{libelle_categorie(n.categorie)}]"
                f" {n.algorithme}: {n.texte}"
            )
        cves = audit.cves
        print(f"CVE: {len(cves)}")
        for nom, score, description in cves:
            print(f"\t{nom} ({score}) {description}")
        recos = audit.recommandations
        critiques = sum(1 for r in recos if r.niveau == "critical")
        print(
            f"{t('Recommendations')}: {len(recos)}"
            f" — {t('critical:')} {critiques}"
        )
        for note in audit.notes_supplementaires:
            print(f"ℹ {note}")

    def _ssh_audit_resume_politique(self, audit):
        print(f"\n── {t('Policy audit')} {audit.nom} ──")
        print(f"{t('Target:')} {audit.cible}")
        print(f"{t('Policy:')} {audit.politique}")
        if audit.reussi:
            print(f"✅ {t('Policy met')}")
        else:
            print(f"❌ {t('Policy not met')}")
        for champ, attendu, optionnel, constate in audit.ecarts:
            print(f"\t• {champ}")
            if attendu:
                print(f"\t  {t('Expected:')} {attendu}")
            if optionnel:
                print(f"\t  {t('Optional:')} {optionnel}")
            if constate:
                print(f"\t  {t('Actual:')} {constate}")
        for avertissement in audit.avertissements:
            print(f"⚠ {avertissement}")
