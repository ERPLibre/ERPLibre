#!/usr/bin/env python3
# © 2026 TechnoLibre (http://www.technolibre.ca)
# License AGPL-3.0 or later (http://www.gnu.org/licenses/agpl)
"""testssl.sh : l'audit de la configuration TLS d'un serveur, et sa lecture.

testssl.sh se connecte au port TLS d'un serveur — un nginx déployé devant
Odoo, typiquement — et y éprouve les protocoles, les suites de chiffrement,
le certificat et les vulnérabilités connues (Heartbleed, ROBOT…). Chaque
constat porte une sévérité : OK, INFO, LOW, MEDIUM, HIGH, CRITICAL, plus
WARN pour un problème du côté client du scan et FATAL pour une adresse
ou un scan avortés.

Avec `--jsonfile <fichier>`, il écrit un tableau JSON plat : un objet par
constat, aux clés `id`, `ip` (« nom/adresse »), `port`, `severity`, `cve`,
`cwe` et `finding`. La note globale, à la manière du guide de notation de
SSL Labs, arrive sous l'id `overall_grade`, le score sous `final_score` ;
elle n'est calculée que par un scan complet. La fin de validité du
certificat est `cert_notAfter` (« AAAA-MM-JJ HH:MM », en UTC) et son état
`cert_expirationStatus` ; un serveur à plusieurs certificats suffixe ces
ids de « <hostCert#N> ». `--jsonfile` refuse un fichier existant : chaque
exécution écrit dans un dossier neuf.

Codes de sortie (page de manuel) : 0 sans erreur ni résultat ambigu, 1+n
pour n résultats ambigus ou erreurs, 50 à 200 réservés à une notation, et
242 à 255 pour une erreur qui empêche le scan (connexion, DNS, ligne de
commande, OpenSSL…). Ce module ne garde un audit que si le code n'est pas
une de ces erreurs, que le JSON se lit, porte un vrai constat et que le
scan n'a pas été interrompu : sinon un audit vide ou partiel passerait
pour un serveur sans défaut. Ctrl-C et SIGTERM font sortir testssl.sh en
0, le pied du JSON portant alors `scanTime` « Scan interrupted » : c'est
ce pied qui trahit l'interruption, pas le code.

Réseau : par défaut, testssl.sh ne contacte que la cible et le résolveur
DNS (adresses, nom inverse, enregistrement CAA) ; la vérification de
révocation (`--phone-out`), qui interroge des tiers, n'est jamais demandée
ici. Aucune release GitHub ne publie de somme de contrôle :
l'installation passe par les paquets seulement, sinon par la page du
projet. Le binaire s'appelle `testssl` dans les paquets Debian, Ubuntu,
Fedora et Arch, `testssl.sh` sous openSUSE, Homebrew et dans le dépôt du
projet : les deux noms sont cherchés.

Les rapports vont dans `private/security/testssl/`, par
`security_tools.creer_dossier` : un dossier par exécution en 0700, chaque
fichier en 0600.

Les fonctions du haut sont pures pour se tester sans testssl.sh ; le mixin
du bas porte le dialogue.
"""

import datetime
import glob
import ipaddress
import json
import os
import re
import shutil
import sys
from collections import Counter, namedtuple

import click

from script.todo import security_ssh_audit as ssh_audit
from script.todo import security_tools as outils
from script.todo import todo_install
from script.todo.todo_i18n import t

OUTIL = "testssl"
NOM_TABLEAU = "testssl.sh"
BINAIRES = ("testssl", "testssl.sh")
URL_PROJET = "https://github.com/testssl/testssl.sh"
# Le paquet s'appelle testssl.sh sous Debian, Ubuntu (universe), Arch et
# openSUSE, testssl sous Fedora et dans EPEL. Homebrew pose la formule
# testssl, dont l'exécutable est testssl.sh, comme le paquet openSUSE.
PAQUETS = {
    "apt-get": ["testssl.sh"],
    "dnf": ["testssl"],
    "pacman": ["testssl.sh"],
    "zypper": ["testssl.sh"],
}
FORMULE_BREW = "testssl"
# Les familles dont le paquet pose `testssl.sh` et non `testssl`.
FAMILLES_NOM_LONG = ("zypper",)

NOM_JSON = "testssl.json"
NOM_MANIFESTE = "testssl-run.json"
NOM_MARKDOWN = "testssl-report.md"

PORT_DEFAUT = 443
CIBLE_LOCALE = "local"
CIBLE_NGINX = "nginx"
CIBLE_SAISIE = "saisie"
MODE_COMPLET = "full"
MODE_RAPIDE = "quick"
# Protocoles, catégories de chiffrement, valeurs par défaut du serveur
# (certificat compris) et vulnérabilités. testssl.sh désactive la notation
# dès que tous les tests qu'elle exige ne sont pas lancés : ce mode n'a pas
# de note globale.
OPTIONS_RAPIDES = ("-p", "-s", "-S", "-U")

# Les fichiers de sites que nginx inclut sous Debian et ses dérivées, et
# sous les autres familles ; script/nginx/ pose le site dans
# sites-available/ et le lie dans sites-enabled/.
MOTIFS_NGINX = (
    "/etc/nginx/sites-enabled/*",
    "/etc/nginx/conf.d/*.conf",
)

CODE_BON = 0
CODE_NON_LANCE = 127
# Le texte de `scanTime` quand le scan n'est pas allé au bout.
TEXTE_INTERRUPTION = "interrupt"
# 242 à 255 : les erreurs nommées ERR_* de la page de manuel.
CODES_ERREUR = range(242, 256)
LIBELLES_ERREUR = {
    242: "ERR_CHILD",
    244: "ERR_RESOURCE",
    245: "ERR_CLUELESS",
    246: "ERR_CONNECT",
    247: "ERR_DNSLOOKUP",
    248: "ERR_OTHERCLIENT",
    249: "ERR_DNSBIN",
    250: "ERR_OSSLBIN",
    251: "ERR_NOSUPPORT",
    252: "ERR_FNAMEPARSE",
    253: "ERR_FCREATE",
    254: "ERR_CMDLINE",
    255: "ERR_BASH",
}

# Du plus grave au moins grave. PROBLEMES sont les sévérités d'un défaut du
# serveur ; WARN et FATAL disent un problème du scan lui-même.
SEVERITES = (
    "CRITICAL",
    "HIGH",
    "MEDIUM",
    "LOW",
    "WARN",
    "FATAL",
    "OK",
    "INFO",
    "DEBUG",
)
PROBLEMES = ("CRITICAL", "HIGH", "MEDIUM", "LOW")
SCAN = ("WARN", "FATAL")
RANG = {s: i for i, s in enumerate(PROBLEMES)}
# Les ids qui décrivent le scan et non le serveur : un JSON qui n'a qu'eux
# n'est pas un audit.
IDS_TECHNIQUES = (
    "scanTime",
    "scanProblem",
    "engine_problem",
    "service",
    "pre_128cipher",
)
ID_NOTE = "overall_grade"
ID_SCORE = "final_score"
ID_FIN = "cert_notAfter"
ID_EXPIRATION = "cert_expirationStatus"
FORMAT_DATE_CERT = "%Y-%m-%d %H:%M"
# Sous ce nombre de jours, un certificat à renouveler passe en attention ;
# Let's Encrypt renouvelle à 30 jours de l'échéance.
JOURS_ALERTE = 30
# Notes plafonnées par une faute grave : T (confiance), M (nom), F.
NOTES_CRITIQUES = ("F", "T", "M")
ELEMENTS_CITES = 5

Constat = namedtuple(
    "Constat", ("id", "ip", "port", "severite", "texte", "cve", "cwe")
)
Certificat = namedtuple("Certificat", ("suffixe", "fin", "etat", "severite"))

_ANSI = re.compile(r"\x1b\[[0-9;]*m")
_POSTFIX = re.compile(r"^(\w+?)(\s*<[^>]*>)?$")
_JETON_NGINX = re.compile(r"\"[^\"]*\"|'[^']*'|[{};]|[^\s{};\"']+")


def libelle_code(code):
    """Ce que dit le code de sortie de testssl.sh."""
    if code == CODE_BON:
        return t("finished without error nor ambiguous result")
    if code == CODE_NON_LANCE:
        return t("testssl.sh could not be started")
    if code in CODES_ERREUR:
        nom = LIBELLES_ERREUR.get(code, "")
        return f"{t('error that prevents the scan')} {nom}".strip()
    if 50 <= code <= 200:
        return t("code reserved for a vulnerability scoring")
    if code > 0:
        return t("%s ambiguous result(s) or error(s) during the run") % code
    return t("unknown exit code")


# --- Installation ----------------------------------------------------------


def trouver_binaire(base=None, which=shutil.which):
    """Le chemin de testssl.sh sous l'un de ses deux noms, ou None."""
    for nom in BINAIRES:
        chemin = outils.binaire(nom, which=which, base=base)
        if chemin:
            return chemin
    return None


def installation(plateforme=None, famille=None):
    """L'`Installation` de testssl.sh : le binaire attendu est celui que
    pose la voie du système, `testssl.sh` sous macOS et openSUSE, `testssl`
    ailleurs. Ni release ni pip : seule la page du projet reste hors des
    paquets."""
    plateforme = plateforme or sys.platform
    if plateforme == "darwin":
        binaire = "testssl.sh"
    else:
        famille = famille or todo_install.family()
        long = famille in FAMILLES_NOM_LONG
        binaire = "testssl.sh" if long else "testssl"
    return outils.Installation(
        "testssl.sh",
        binaire,
        paquets=PAQUETS,
        brew=FORMULE_BREW,
        url=URL_PROJET,
    )


def version_depuis_banniere(texte):
    """La version lue dans la bannière de `testssl.sh --version`, en tuple,
    ou None.

    La bannière nomme testssl.sh et sa version sur la même ligne, puis
    l'OpenSSL qu'il emploie sur une autre : seule une ligne qui nomme
    testssl.sh est lue, pour ne pas prendre la version d'OpenSSL. Les codes
    ANSI sont retirés.
    """
    for ligne in _ANSI.sub("", texte or "").splitlines():
        if "testssl" in ligne.lower() and "openssl" not in ligne.lower():
            trouve = outils.version(ligne)
            if trouve:
                return trouve
    return None


def version_lisible(version):
    return ".".join(str(n) for n in version) if version else "?"


# --- Cible -----------------------------------------------------------------


def analyser_cible(texte):
    """(hôte, port) de `hôte`, `hôte:port`, `[ipv6]:port` ou d'une adresse
    IPv6 nue, le port 443 par défaut. Mêmes règles que ssh-audit : ni blanc,
    ni « - » en tête, port de 1 à 65535. Lève ValueError sinon."""
    return ssh_audit.analyser_cible(texte, port_defaut=PORT_DEFAUT)


def hote_port(hote, port):
    """`hôte:port`, avec crochets autour d'une adresse IPv6 : la forme que
    testssl.sh exige pour une adresse IPv6."""
    return ssh_audit.hote_port(hote, port)


def est_ipv6(hote):
    return ":" in (hote or "")


def _port_listen(arguments):
    """(port, tls) d'une directive `listen`, ou None pour un socket Unix ou
    une adresse illisible. Sans port, nginx écoute en 80."""
    if not arguments:
        return None
    adresse = arguments[0]
    if adresse.startswith("unix:"):
        return None
    tls = "ssl" in arguments[1:]
    if adresse.isdigit():
        port = adresse
    elif adresse.startswith("["):
        fin = adresse.find("]")
        reste = adresse[fin + 1 :] if fin >= 0 else ""
        port = reste[1:] if reste.startswith(":") else "80"
    elif ":" in adresse:
        port = adresse.rsplit(":", 1)[1]
    else:
        port = "80"
    if not port.isdigit() or not 1 <= int(port) <= 65535:
        return None
    return int(port), tls


def _nom_auditable(nom):
    """Un `server_name` qu'on peut viser tel quel : ni `_`, ni joker, ni
    expression régulière, ni variable."""
    return bool(
        nom
        and nom != "_"
        and not nom.startswith("~")
        and "*" not in nom
        and "$" not in nom
        and ssh_audit.hote_valide(nom)
    )


def candidats_nginx(texte):
    """[(nom, port)] des blocs `server` d'un fichier nginx qui écoutent en
    TLS, dans l'ordre du fichier.

    Les commentaires sont retirés, puis le texte est découpé en jetons ; un
    bloc `server` compte ses `server_name` et ses `listen`. Un port est TLS
    quand sa directive `listen` porte `ssl`, ou que le bloc a l'ancienne
    directive `ssl on;`. Un bloc qui n'écoute qu'en clair n'est pas une
    cible. Les blocs imbriqués (`location`) sont ignorés.
    """
    sans_commentaires = "\n".join(
        ligne.split("#", 1)[0] for ligne in (texte or "").splitlines()
    )
    pile, mots, resultat = [], [], []
    bloc = None
    for jeton in _JETON_NGINX.findall(sans_commentaires):
        if jeton == "{":
            pile.append(mots[0] if mots else "")
            if pile == ["server"] or pile[-2:] == ["http", "server"]:
                bloc = {"noms": [], "ports": [], "ssl": False}
            mots = []
        elif jeton == "}":
            ferme = pile.pop() if pile else ""
            if ferme == "server" and bloc is not None:
                ports = [p for p, tls in bloc["ports"] if tls or bloc["ssl"]]
                for nom in bloc["noms"]:
                    for port in ports:
                        if (nom, port) not in resultat:
                            resultat.append((nom, port))
                bloc = None
            mots = []
        elif jeton == ";":
            if bloc is not None and pile and pile[-1] == "server" and mots:
                directive, arguments = mots[0], mots[1:]
                if directive == "server_name":
                    bloc["noms"] += [a for a in arguments if _nom_auditable(a)]
                elif directive == "listen":
                    lu = _port_listen(arguments)
                    if lu:
                        bloc["ports"].append(lu)
                elif directive == "ssl" and arguments == ["on"]:
                    bloc["ssl"] = True
            mots = []
        else:
            mots.append(jeton.strip("\"'"))
    return resultat


def cibles_nginx(motifs=MOTIFS_NGINX):
    """[(nom, port)] lus dans les fichiers de sites nginx, sans doublon. Un
    fichier illisible — droits, lien cassé — est sauté."""
    resultat = []
    for motif in motifs:
        for chemin in sorted(glob.glob(motif)):
            try:
                with open(chemin, encoding="utf-8", errors="replace") as f:
                    texte = f.read()
            except OSError:
                continue
            for cible in candidats_nginx(texte):
                if cible not in resultat:
                    resultat.append(cible)
    return resultat


# --- Commande --------------------------------------------------------------


def commande_audit(chemin, hote, port, fichier, mode=MODE_COMPLET, ipv6=False):
    """La commande d'un audit, en liste d'arguments.

    `--jsonfile` écrit le tableau plat ; `--quiet` retire la bannière,
    `--warnings batch` évite toute question en cours de scan, `--color 0`
    les codes d'échappement. `-6` ajoute les adresses IPv6, toujours pour
    une adresse IPv6 littérale que testssl.sh ne teste pas sans lui. La
    cible est le dernier argument, comme testssl.sh l'exige ; il n'accepte
    pas « -- », d'où le refus d'un hôte qui serait lu comme une option.
    Lève ValueError sur une cible ou un mode invalide.
    """
    if not ssh_audit.hote_valide(hote):
        raise ValueError(hote)
    if ssh_audit.port_valide(str(port)) is None:
        raise ValueError(str(port))
    if mode not in (MODE_COMPLET, MODE_RAPIDE):
        raise ValueError(mode)
    commande = [
        chemin,
        "--quiet",
        "--warnings",
        "batch",
        "--color",
        "0",
        "--jsonfile",
        fichier,
    ]
    if mode == MODE_RAPIDE:
        commande += list(OPTIONS_RAPIDES)
    if ipv6 or est_ipv6(hote):
        commande.append("-6")
    return commande + [hote_port(hote, port)]


# --- Lecture d'un audit ----------------------------------------------------


def _constat(objet, ip="", port=""):
    if not isinstance(objet, dict) or not objet.get("id"):
        return None
    severite = str(objet.get("severity") or "").upper()
    return Constat(
        str(objet["id"]),
        str(objet.get("ip") or ip),
        str(objet.get("port") or port),
        severite,
        str(objet.get("finding") or ""),
        str(objet.get("cve") or ""),
        str(objet.get("cwe") or ""),
    )


def lire_constats(donnees):
    """Les constats d'un JSON de testssl.sh, dans l'ordre du fichier.

    Accepte le tableau plat de `--jsonfile` et l'objet de
    `--jsonfile-pretty`, où `scanResult` porte une entrée par adresse, ses
    sections étant des listes d'objets `id`/`severity`/`finding` ; l'ip et
    le port de l'entrée sont alors reportés sur chaque constat. Ce qui
    n'est pas un objet à `id` est ignoré.
    """
    resultat = []
    if isinstance(donnees, list):
        for objet in donnees:
            constat = _constat(objet)
            if constat:
                resultat.append(constat)
        return resultat
    if not isinstance(donnees, dict):
        return resultat
    cibles = donnees.get("scanResult")
    for cible in cibles if isinstance(cibles, list) else []:
        if not isinstance(cible, dict):
            continue
        hote = str(cible.get("targetHost") or "")
        adresse = str(cible.get("ip") or "")
        ip = f"{hote}/{adresse}" if hote and adresse else hote or adresse
        port = str(cible.get("port") or "")
        for valeur in cible.values():
            for objet in valeur if isinstance(valeur, list) else []:
                constat = _constat(objet, ip=ip, port=port)
                if constat:
                    resultat.append(constat)
    for cle in ("scanTime",):
        if cle in donnees:
            resultat.append(
                Constat(cle, "", "", "INFO", str(donnees[cle]), "", "")
            )
    return resultat


def scan_interrompu(constats):
    """Le pied `scanTime` dit-il que le scan n'est pas allé au bout ?"""
    return any(
        c.id == "scanTime" and TEXTE_INTERRUPTION in c.texte.lower()
        for c in constats
    )


def audit_complet(constats, code):
    """Les constats sont-ils un audit à garder ?

    Non après un code de CODES_ERREUR, CODE_NON_LANCE ou négatif (tué par
    un signal), ni pour un scan interrompu, ni sans un constat qui décrive
    le serveur. Un FATAL seul ne suffit pas à refuser : sur un nom à
    plusieurs adresses, testssl.sh note FATAL l'adresse injoignable et
    poursuit avec les suivantes ; un FATAL qui arrête tout sort, lui, par
    un code de CODES_ERREUR.
    """
    if not isinstance(code, int) or code < 0:
        return False
    if code in CODES_ERREUR or code == CODE_NON_LANCE:
        return False
    if scan_interrompu(constats):
        return False
    return any(c.id not in IDS_TECHNIQUES for c in constats)


def problemes_du_scan(constats):
    """Les constats WARN et FATAL : ce qui a gêné le scan lui-même."""
    return [c for c in constats if c.severite in SCAN]


def base_id(identifiant):
    """(id sans suffixe, suffixe) : « cert_notAfter <hostCert#2> » rend
    ("cert_notAfter", "<hostCert#2>")."""
    trouve = _POSTFIX.match(identifiant or "")
    if not trouve:
        return identifiant, ""
    return trouve.group(1), (trouve.group(2) or "").strip()


def date_certificat(texte):
    """La date de `cert_notAfter`, en datetime UTC naïf, ou None."""
    try:
        return datetime.datetime.strptime(
            (texte or "").strip()[:16], FORMAT_DATE_CERT
        )
    except ValueError:
        return None


def jours_restants(texte, maintenant=None):
    """Les jours pleins avant la fin de validité lue dans `texte`, négatifs
    après l'échéance ; None si la date est illisible. `maintenant` est un
    datetime UTC naïf, l'heure courante par défaut."""
    fin = date_certificat(texte)
    if fin is None:
        return None
    if maintenant is None:
        maintenant = datetime.datetime.now(datetime.timezone.utc).replace(
            tzinfo=None
        )
    return (fin - maintenant).days


class Audit:
    """Les constats d'un audit testssl.sh et ce qu'on en lit.

    `manifeste` est ce que TODO a noté de l'exécution : cible, mode, code
    de sortie, version ; `dossier` le dossier d'exécution, "" hors de tout
    dossier.
    """

    def __init__(self, constats, dossier="", manifeste=None):
        self.constats = list(constats)
        self.dossier = dossier
        self.manifeste = manifeste if isinstance(manifeste, dict) else {}

    @classmethod
    def lire(cls, dossier):
        """L'audit d'un dossier d'exécution ; lève OSError ou ValueError.
        Un manifeste absent ou illisible laisse un manifeste vide."""
        donnees = outils.lire_json(os.path.join(dossier, NOM_JSON))
        if not isinstance(donnees, (list, dict)):
            raise ValueError(NOM_JSON)
        try:
            manifeste = outils.lire_json(os.path.join(dossier, NOM_MANIFESTE))
        except (OSError, ValueError):
            manifeste = {}
        return cls(
            lire_constats(donnees), dossier=dossier, manifeste=manifeste
        )

    @property
    def nom(self):
        return os.path.basename(self.dossier.rstrip(os.sep))

    @property
    def cible(self):
        """La cible notée au manifeste, sinon le nom et le port du premier
        constat qui en porte."""
        cible = self.manifeste.get("cible")
        if isinstance(cible, str) and cible:
            return cible
        for c in self.constats:
            if c.ip and c.port:
                return hote_port(c.ip.split("/", 1)[0], c.port)
        return ""

    @property
    def mode(self):
        return str(self.manifeste.get("mode") or "")

    @property
    def code(self):
        code = self.manifeste.get("code")
        return code if isinstance(code, int) else None

    @property
    def adresses(self):
        """Les ip distinctes des constats, dans l'ordre du fichier."""
        return list(dict.fromkeys(c.ip for c in self.constats if c.ip))

    def _premier(self, identifiant):
        for c in self.constats:
            if c.id == identifiant:
                return c
        return None

    @property
    def note(self):
        """La note globale (« A+ », « B », « T »…), ou "" sans notation."""
        constat = self._premier(ID_NOTE)
        return constat.texte.strip() if constat else ""

    @property
    def score(self):
        constat = self._premier(ID_SCORE)
        return constat.texte.strip() if constat else ""

    @property
    def interrompu(self):
        """testssl.sh a-t-il noté une interruption dans son pied de page ?"""
        return scan_interrompu(self.constats)

    @property
    def note_attendue_en_local(self):
        """Une note M sur localhost : le certificat y nomme le domaine et
        non localhost, la non-correspondance du nom y est attendue."""
        hote = self.cible.rsplit(":", 1)[0] if self.cible else ""
        return hote == "localhost" and self.note.upper() == "M"

    @property
    def problemes(self):
        """Les constats LOW à CRITICAL, du plus grave au moins grave, dans
        l'ordre du fichier à sévérité égale."""
        trouves = [c for c in self.constats if c.severite in RANG]
        return sorted(trouves, key=lambda c: RANG[c.severite])

    def filtrer(self, minimum):
        """Les problèmes de sévérité `minimum` ou plus grave ; `minimum`
        valant WARN, les problèmes du scan."""
        if minimum in SCAN:
            return problemes_du_scan(self.constats)
        seuil = RANG.get(minimum, len(RANG) - 1)
        return [c for c in self.problemes if RANG[c.severite] <= seuil]

    def comptes(self):
        """{sévérité: nombre} pour PROBLEMES et SCAN, zéros compris."""
        compte = Counter(c.severite for c in self.constats)
        return {s: compte.get(s, 0) for s in PROBLEMES + SCAN}

    def certificats(self, maintenant=None):
        """[(Certificat, jours restants)] : un par suffixe de certificat,
        dans l'ordre du fichier. Une même fin de validité vue sur plusieurs
        adresses ne compte qu'une fois."""
        fins, etats, ordre = {}, {}, []
        for c in self.constats:
            nom, suffixe = base_id(c.id)
            if nom == ID_FIN:
                fins.setdefault(suffixe, c)
            elif nom == ID_EXPIRATION:
                etats.setdefault(suffixe, c)
            else:
                continue
            if suffixe not in ordre:
                ordre.append(suffixe)
        resultat = []
        for suffixe in ordre:
            fin = fins.get(suffixe)
            etat = etats.get(suffixe)
            severite = (etat or fin).severite
            certificat = Certificat(
                suffixe,
                fin.texte if fin else "",
                etat.texte if etat else "",
                severite,
            )
            jours = jours_restants(certificat.fin, maintenant=maintenant)
            resultat.append((certificat, jours))
        return resultat


def faire_manifeste(cible, mode, code, version):
    """Le manifeste d'une exécution, prêt pour `json.dumps`."""
    return {
        "cible": cible,
        "mode": mode,
        "code": code,
        "version": version_lisible(version) if version else "",
    }


# --- Analyse ---------------------------------------------------------------


def _cle(constat):
    return (constat.id, constat.severite, constat.texte)


def comparer(ancien, nouveau):
    """Les problèmes LOW à CRITICAL apparus et résolus d'`ancien` à
    `nouveau` : {"apparus": [Constat], "resolus": [Constat]}. Un constat se
    reconnaît à son id, sa sévérité et son texte, quelle que soit
    l'adresse qui le porte : un même défaut vu sur deux adresses compte une
    fois."""

    def uniques(audit):
        vus = {}
        for c in audit.problemes:
            vus.setdefault(_cle(c), c)
        return vus

    avant, apres = uniques(ancien), uniques(nouveau)
    return {
        "apparus": [c for k, c in apres.items() if k not in avant],
        "resolus": [c for k, c in avant.items() if k not in apres],
    }


def libelle_jours(jours):
    if jours is None:
        return "?"
    if jours < 0:
        return t("expired %s day(s) ago") % -jours
    return t("%s day(s) left") % jours


def etat_tableau(audit, maintenant=None):
    """L'état ETAT_* d'un audit au tableau de bord.

    Critique : un constat HIGH ou CRITICAL, une note F, T ou M, ou un
    certificat échu. Inconnu : un scan interrompu sans rien de critique,
    puisque l'absence de constat n'y vaut que pour ce qui a été testé ; il
    passe avant l'attention, que le WARN de son propre pied déclencherait.
    Attention : un constat MEDIUM ou LOW, une note sous A, un certificat à
    moins de JOURS_ALERTE jours, ou un problème de scan (WARN, ou FATAL
    d'une adresse injoignable).
    """
    comptes = audit.comptes()
    note = audit.note.upper()
    jours = [j for _, j in audit.certificats(maintenant) if j is not None]
    if (
        comptes["CRITICAL"]
        or comptes["HIGH"]
        or note[:1] in NOTES_CRITIQUES
        or any(j < 0 for j in jours)
    ):
        return outils.ETAT_CRITIQUE
    if audit.interrompu:
        return outils.ETAT_INCONNU
    if (
        comptes["MEDIUM"]
        or comptes["LOW"]
        or comptes["WARN"]
        or comptes["FATAL"]
        or (note and not note.startswith("A"))
        or any(j < JOURS_ALERTE for j in jours)
    ):
        return outils.ETAT_ATTENTION
    return outils.ETAT_OK


def message_note_locale():
    return t(
        "On localhost, grade M is expected: the certificate names the"
        " domain, not localhost. Audit a server_name of the local nginx for"
        " the real grade."
    )


def ligne_comptes(audit):
    """« CRITICAL 0, HIGH 1, … » des sévérités de PROBLEMES."""
    comptes = audit.comptes()
    return ", ".join(f"{s} {comptes[s]}" for s in PROBLEMES)


def resume_tableau_de_bord(base=None):
    """La ligne de testssl.sh au tableau de bord, lue dans le dernier
    audit rangé sous `base`. Ne lance rien, n'ouvre pas le réseau et ne
    lève jamais : un rapport illisible rend ETAT_INCONNU."""
    dossier = ""
    try:
        executions = outils.executions_connues(OUTIL, NOM_JSON, base=base)
        if not executions:
            return outils.resume_jamais(NOM_TABLEAU, cle=OUTIL)
        dossier = executions[0]
        audit = Audit.lire(dossier)
        etat = etat_tableau(audit)
        note = audit.note or t("no grade")
        titre = f"{audit.cible or '?'} — {t('Grade:')} {note}"
        details = [ligne_comptes(audit)]
        for certificat, jours in audit.certificats()[:ELEMENTS_CITES]:
            details.append(
                f"{t('Certificate expires:')} {certificat.fin or '?'}"
                f" ({libelle_jours(jours)})"
            )
        if audit.interrompu:
            details.append(f"⚠ {t('The scan was interrupted.')}")
        if audit.note_attendue_en_local:
            details.append(message_note_locale())
        if audit.mode == MODE_RAPIDE:
            details.append(t("Quick audit: no grade is computed."))
        return outils.resume(
            NOM_TABLEAU, etat, titre, dossier, details, cle=OUTIL
        )
    except Exception as erreur:  # le tableau de bord ne lève jamais
        return outils.resume(
            NOM_TABLEAU,
            outils.ETAT_INCONNU,
            f"{t('Report not readable:')} {type(erreur).__name__}",
            dossier,
            cle=OUTIL,
        )


def _cellule(texte):
    return str(texte or "").replace("|", "\\|").replace("\n", " ")


def en_markdown(audit, maintenant=None):
    """L'audit en Markdown : en-tête, note, comptes par sévérité,
    certificats, problèmes LOW à CRITICAL puis problèmes du scan."""
    lignes = [
        f"# testssl.sh — {audit.nom or audit.cible}",
        "",
        f"- {t('Target:')} {audit.cible or '?'}",
        f"- {t('Addresses:')} {', '.join(audit.adresses) or '?'}",
        f"- {t('Grade:')} {audit.note or t('no grade')}",
        f"- {t('Score:')} {audit.score or '?'}",
        f"- {t('Mode:')} {audit.mode or '?'}",
        "",
        f"## {t('Findings by severity')}",
        "",
        "| " + " | ".join(PROBLEMES + SCAN) + " |",
        "|" + "---|" * len(PROBLEMES + SCAN),
        "| " + " | ".join(str(n) for n in audit.comptes().values()) + " |",
        "",
    ]
    certificats = audit.certificats(maintenant)
    if certificats:
        lignes += [
            f"## {t('Certificates')}",
            "",
            f"| # | {t('Expires')} | {t('Days left')} | {t('Status')} |",
            "|---|---|---|---|",
        ]
        for certificat, jours in certificats:
            lignes.append(
                f"| {_cellule(certificat.suffixe) or '1'}"
                f" | {_cellule(certificat.fin)}"
                f" | {'?' if jours is None else jours}"
                f" | {_cellule(certificat.etat)} |"
            )
        lignes.append("")
    problemes = audit.problemes
    lignes += [f"## {t('Findings')} ({len(problemes)})", ""]
    if problemes:
        lignes += [
            f"| {t('Severity')} | id | {t('Finding')} | CVE | CWE |",
            "|---|---|---|---|---|",
        ]
        for c in problemes:
            lignes.append(
                f"| {c.severite} | `{_cellule(c.id)}` | {_cellule(c.texte)}"
                f" | {_cellule(c.cve)} | {_cellule(c.cwe)} |"
            )
    else:
        lignes.append(t("None."))
    lignes.append("")
    scan = problemes_du_scan(audit.constats)
    if scan:
        lignes += [f"## {t('Scan problems')} ({len(scan)})", ""]
        lignes += [
            f"- {c.severite} `{_cellule(c.id)}`: {_cellule(c.texte)}"
            for c in scan
        ]
        lignes.append("")
    return "\n".join(lignes)


# --- Menu ------------------------------------------------------------------


class TestsslMenuMixin(outils.SecurityToolMixin):
    """TODO › Execute › Security › testssl.sh."""

    def prompt_execute_testssl(self):
        print(t("testssl.sh - TLS configuration of a server"))
        choices = [
            {"section": t("testssl.sh: installation")},
            {"prompt_description": t("Status of testssl.sh and its reports")},
            {"prompt_description": t("Install or update testssl.sh")},
            {"section": t("testssl.sh: audit")},
            {"prompt_description": t("Audit this machine (localhost:443)")},
            {
                "prompt_description": t(
                    "Audit a server_name of the local nginx"
                )
            },
            {"prompt_description": t("Audit a host typed by hand")},
            {"section": t("testssl.sh: analysis")},
            {"prompt_description": t("Summary of an audit")},
            {"prompt_description": t("Findings of an audit by severity")},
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
                self.execute_testssl_status()
            elif status == "2":
                self.execute_testssl_install()
            elif status == "3":
                self.execute_testssl_audit(CIBLE_LOCALE)
            elif status == "4":
                self.execute_testssl_audit(CIBLE_NGINX)
            elif status == "5":
                self.execute_testssl_audit(CIBLE_SAISIE)
            elif status == "6":
                self.execute_testssl_summary()
            elif status == "7":
                self.execute_testssl_findings()
            elif status == "8":
                self.execute_testssl_compare()
            elif status == "9":
                self.execute_testssl_export()
            else:
                print(t("Command not found !"))

    # --- Installation ---

    def execute_testssl_status(self):
        chemin = trouver_binaire()
        if chemin:
            print(f"✅ {t('testssl.sh installed:')} {chemin}")
            version = self._testssl_version(chemin)
            print(f"\t{t('testssl.sh version:')} {version_lisible(version)}")
        else:
            print(f"⚠ {t('%s is not installed.') % 'testssl.sh'}")
        dossier = outils.dossier_rapports(OUTIL)
        audits = outils.executions_connues(OUTIL, NOM_JSON)
        print(f"{t('Reports folder:')} {dossier}")
        print(f"{t('Audits kept:')} {len(audits)}")
        for chemin_audit in audits[:ELEMENTS_CITES]:
            self._testssl_ligne(chemin_audit)

    def execute_testssl_install(self):
        """Pose testssl.sh, ou le met à jour par le gestionnaire de paquets
        quand il y est déjà."""
        chemin = trouver_binaire()
        if chemin:
            print(f"✅ {t('testssl.sh installed:')} {chemin}")
            self._secu_installer(installation(), mise_a_jour=True)
        else:
            self._testssl_installer()
        chemin = trouver_binaire()
        if chemin:
            version = self._testssl_version(chemin)
            print(f"\t{t('testssl.sh version:')} {version_lisible(version)}")

    def _testssl_installer(self):
        """Pose testssl.sh, EPEL d'abord sur une dérivée de RHEL ; rend son
        chemin sous l'un de ses deux noms, ou None."""
        etapes = ssh_audit.plan_epel()
        if etapes:
            print(t("On this system, testssl.sh comes from EPEL."))
            todo_install.ask_and_install(
                self.execute,
                etapes,
                f"💬 {t('Enable EPEL first? (Y/n): ')}",
                self._is_yes_default_yes,
            )
        self._secu_installer(installation())
        return trouver_binaire()

    def _testssl_version(self, chemin):
        _, texte = self._testssl_sortie([chemin, "--version"])
        return version_depuis_banniere(texte)

    @staticmethod
    def _testssl_sortie(commande):
        return outils.sortie(commande)

    # --- Audit ---

    def execute_testssl_audit(self, genre):
        chemin = trouver_binaire() or self._testssl_installer()
        if not chemin:
            return
        cible = self._testssl_cible(genre)
        if not cible:
            return
        hote, port = cible
        mode = self._testssl_mode()
        if mode is None:
            return
        ipv6 = est_ipv6(hote) or self._testssl_ipv6(hote)
        if not self._testssl_confirmer(hote, port, mode, ipv6):
            return
        version = self._testssl_version(chemin)
        self._testssl_executer(chemin, hote, port, mode, ipv6, version)

    def _testssl_cible(self, genre):
        """(hôte, port) à auditer selon `genre`, ou None."""
        if genre == CIBLE_LOCALE:
            port = ssh_audit.port_valide(
                input(f"💬 {t('TLS port (default: %s): ') % PORT_DEFAUT}"),
                defaut=PORT_DEFAUT,
            )
            if port is None:
                print(t("Invalid port: 1 to 65535."))
                return None
            return "localhost", port
        if genre == CIBLE_NGINX:
            return self._testssl_cible_nginx()
        texte = input(f"💬 {t('Host to audit, host[:port]: ')}")
        try:
            return analyser_cible(texte)
        except ValueError:
            regle = t(
                "a name or an address, without spaces, not starting with"
                " « - », port 1 to 65535."
            )
            print(f"❌ {t('Invalid target:')} '{texte.strip()}' — {regle}")
            return None

    def _testssl_cible_nginx(self):
        cibles = cibles_nginx()
        if not cibles:
            print(
                t(
                    "No server_name listening with TLS found in the readable"
                    " nginx site files:"
                )
            )
            for motif in MOTIFS_NGINX:
                print(f"\t{motif}")
            return None
        for i, (nom, port) in enumerate(cibles, 1):
            print(f"\t{i}: {hote_port(nom, port)}")
        index = self._secu_choisir(cibles, t("Target number (default: %s): "))
        return None if index is None else cibles[index]

    def _testssl_mode(self):
        print(t("Kind of audit:"))
        print(f"\t1: {t('Full audit, with the grade')}")
        rapide = t(
            "Quick audit: protocols, ciphers, certificate and"
            " vulnerabilities, no grade"
        )
        print(f"\t2: {rapide}")
        modes = [MODE_COMPLET, MODE_RAPIDE]
        index = self._secu_choisir(modes, t("Kind number (default: %s): "))
        return None if index is None else modes[index]

    def _testssl_ipv6(self, hote):
        """Faut-il ajouter les adresses IPv6 d'un nom ? Non par défaut :
        testssl.sh ne les teste qu'avec -6. Ni localhost ni une adresse
        littérale n'appellent la question."""
        if hote == "localhost":
            return False
        try:
            ipaddress.ip_address(hote)
            return False
        except ValueError:
            pass
        return self._is_yes(
            input(
                f"💬 {t('Also test the IPv6 addresses of %s? (y/N): ') % hote}"
            )
        )

    def _testssl_confirmer(self, hote, port, mode, ipv6):
        """Annonce ce qui part sur le réseau, la responsabilité et la durée,
        puis demande l'accord."""
        cible = hote_port(hote, port)
        print(
            t(
                "testssl.sh connects to %s: TLS handshakes and the HTTP"
                " requests of the header checks. It asks the DNS resolver for"
                " the addresses, the reverse names and the CAA record. No"
                " other party is contacted: revocation checks (--phone-out)"
                " stay off."
            )
            % cible
        )
        if hote == "localhost":
            print(message_note_locale())
        if ipv6:
            print(t("IPv6 addresses are tested too (-6)."))
        rappel = t(
            "Audit only servers you are responsible for, or that you are"
            " allowed in writing to test."
        )
        print(f"⚠ {rappel}")
        if mode == MODE_COMPLET:
            print(
                t(
                    "A full audit takes several minutes per address; the"
                    " report is written at the end."
                )
            )
        if not self._is_yes_default_yes(
            input(f"💬 {t('Audit %s? (Y/n): ') % cible}")
        ):
            print(t("Cancelled."))
            return False
        return True

    def _testssl_executer(self, chemin, hote, port, mode, ipv6, version):
        """Lance l'audit au terminal, son JSON dans un nouveau dossier
        d'exécution, puis résume ce qui revient. Un dossier sans audit
        complet est retiré, après avoir montré les problèmes du scan."""
        cible = hote_port(hote, port)
        try:
            dossier = outils.creer_dossier(OUTIL, cible)
        except OSError as erreur:
            print(f"❌ {t('Cannot create the reports folder:')} {erreur}")
            return
        fichier = os.path.join(dossier, NOM_JSON)
        commande = commande_audit(
            chemin, hote, port, fichier, mode=mode, ipv6=ipv6
        )
        outils.afficher_commande(commande)
        try:
            code = self._testssl_lancer(commande)
        except KeyboardInterrupt:
            print(f"\n⚠ {t('The scan was interrupted.')}")
            shutil.rmtree(dossier, ignore_errors=True)
            return
        outils.proteger(fichier)
        print(f"{t('Exit code of testssl.sh:')} {code} — {libelle_code(code)}")
        try:
            donnees = outils.lire_json(fichier)
            constats = lire_constats(donnees)
            if not audit_complet(constats, code):
                for c in problemes_du_scan(constats):
                    print(f"\t{c.severite} {c.id}: {c.texte}")
                if scan_interrompu(constats):
                    print(f"⚠ {t('The scan was interrupted.')}")
                raise ValueError(t("testssl.sh did not complete the audit."))
        except (OSError, ValueError) as erreur:
            print(f"❌ {erreur}")
            shutil.rmtree(dossier, ignore_errors=True)
            return
        manifeste = faire_manifeste(cible, mode, code, version)
        try:
            outils.ecrire_prive(
                os.path.join(dossier, NOM_MANIFESTE),
                json.dumps(manifeste, indent=2) + "\n",
            )
        except OSError as erreur:
            print(f"❌ {erreur}")
        print(f"\n✅ {t('Audit kept in:')} {dossier}")
        self._testssl_resume(Audit(constats, dossier, manifeste))

    @staticmethod
    def _testssl_lancer(commande):
        return outils.lancer_au_terminal(commande)

    # --- Analyse ---

    def execute_testssl_summary(self):
        audit = self._testssl_choisir()
        if audit:
            self._testssl_resume(audit)

    def execute_testssl_findings(self):
        audit = self._testssl_choisir()
        if not audit:
            return
        niveaux = list(PROBLEMES) + ["WARN"]
        print(t("Minimum severity:"))
        for i, niveau in enumerate(niveaux, 1):
            libelle = (
                t("problems of the scan itself")
                if niveau == "WARN"
                else f"{niveau} {t('and more severe')}"
            )
            print(f"\t{i}: {libelle}")
        index = self._secu_choisir(
            niveaux, t("Severity number (default: %s): "), defaut=2
        )
        if index is None:
            return
        trouves = audit.filtrer(niveaux[index])
        if not trouves:
            print(t("No finding at this severity."))
            return
        plusieurs = len(audit.adresses) > 1
        for c in trouves:
            adresse = f" ({c.ip})" if plusieurs and c.ip else ""
            references = " ".join(r for r in (c.cve, c.cwe) if r)
            references = f" [{references}]" if references else ""
            print(f"\t{c.severite} {c.id}{adresse}: {c.texte}{references}")

    def execute_testssl_compare(self):
        if len(outils.executions_connues(OUTIL, NOM_JSON)) < 2:
            print(t("Two audits are needed to compare."))
            return
        print(t("Older audit:"))
        ancien = self._testssl_choisir(defaut=1)
        if not ancien:
            return
        print(t("Newer audit:"))
        nouveau = self._testssl_choisir(defaut=0)
        if not nouveau:
            return
        if ancien.cible != nouveau.cible:
            print(
                f"⚠ {t('The two audits target different servers:')}"
                f" {ancien.cible} ≠ {nouveau.cible}"
            )
            if not self._is_yes(input(f"💬 {t('Continue anyway? (y/N): ')}")):
                return
        print(f"{t('Grade:')} {ancien.note or '-'} → {nouveau.note or '-'}")
        ecart = comparer(ancien, nouveau)
        for titre, constats, signe in (
            (t("New findings"), ecart["apparus"], "+"),
            (t("Resolved findings"), ecart["resolus"], "-"),
        ):
            print(f"\n── {titre} ({len(constats)}) ──")
            for c in constats:
                print(f" {signe} [{c.severite}] {c.id}: {c.texte}")

    def execute_testssl_export(self):
        audit = self._testssl_choisir()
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

    def _testssl_choisir(self, defaut=0):
        """L'audit choisi parmi ceux gardés, ou None ; Entrée seule prend le
        `defaut`-ième, le plus récent par défaut."""
        audits = outils.executions_connues(OUTIL, NOM_JSON)
        if not audits:
            print(
                t("No audit yet: run « %s » first.")
                % t("Audit this machine (localhost:443)")
            )
            return None
        for i, chemin in enumerate(audits, 1):
            self._testssl_ligne(chemin, numero=i)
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

    def _testssl_ligne(self, chemin, numero=None):
        try:
            audit = Audit.lire(chemin)
        except (OSError, ValueError):
            return
        tete = f"\t{numero}: " if numero else "\t"
        print(
            f"{tete}{audit.nom} — {audit.cible or '?'},"
            f" {t('Grade:')} {audit.note or '-'}, {ligne_comptes(audit)}"
        )

    def _testssl_resume(self, audit):
        print(f"\n── {t('testssl.sh report')} {audit.nom} ──")
        print(f"{t('Target:')} {audit.cible or '?'}")
        print(f"{t('Addresses:')} {', '.join(audit.adresses) or '?'}")
        if audit.note:
            score = f" ({audit.score})" if audit.score else ""
            print(f"{t('Grade:')} {audit.note}{score}")
        elif audit.mode == MODE_RAPIDE:
            print(t("Quick audit: no grade is computed."))
        else:
            print(
                t(
                    "No grade: the scan was partial, or testssl.sh is too old"
                    " to rate."
                )
            )
        comptes = audit.comptes()
        for severite in PROBLEMES + SCAN:
            print(f"\t{severite}: {comptes[severite]}")
        for certificat, jours in audit.certificats():
            suffixe = f" {certificat.suffixe}" if certificat.suffixe else ""
            print(
                f"{t('Certificate expires:')}{suffixe}"
                f" {certificat.fin or '?'} ({libelle_jours(jours)})"
                f" — {certificat.etat or '?'}"
            )
        if audit.interrompu:
            print(f"⚠ {t('The scan was interrupted.')}")
        if audit.note_attendue_en_local:
            print(message_note_locale())
        for c in audit.filtrer("HIGH"):
            print(f"\t❌ {c.severite} {c.id}: {c.texte}")
