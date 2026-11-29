#!/usr/bin/env python3
# © 2026 TechnoLibre (http://www.technolibre.ca)
# License AGPL-3.0 or later (http://www.gnu.org/licenses/agpl)
"""Hygiène de l'hôte : rkhunter, AIDE et ClamAV dans un seul sous-menu.

Trois outils qui surveillent la machine elle-même, chacun à sa façon :

- rkhunter compare les propriétés des commandes système (empreinte, inode,
  droits) à une base enregistrée par `--propupd`, et cherche les traces de
  rootkits connus. `--check` écrit son journal là où `--logfile` le dit,
  en anglais par `--lang en` quelle que soit la langue configurée : les
  avertissements y commencent par « Warning: », leurs lignes de suite par
  une indentation, et le bilan final porte « Suspect files: N » et
  « Possible rootkits: N ». Le code de sortie est non nul dès qu'une
  erreur OU un avertissement survient : seul le journal les distingue.
- AIDE compare le système de fichiers à une base créée par `--init`. Le
  code de `--check` est une somme de bits : 1 fichiers ajoutés, 2 retirés,
  4 modifiés ; 14 et au-delà sont des erreurs (écriture, argument,
  configuration, E/S, version, verrou, base, signal…). Debian initialise
  par `aideinit`, qui place lui-même la nouvelle base ; ailleurs
  `aide --init` écrit `database_out`, à renommer en `database_in` avant
  qu'AIDE ne la lise.
- ClamAV : `freshclam` met à jour les signatures, `clamscan` analyse un
  chemin et sort en 0 (rien), 1 (fichier infecté) ou 2 (erreur). Aucune
  option qui supprime ou déplace un fichier (`--remove`, `--move`) n'est
  jamais passée : le module rapporte, il ne touche à rien.

Le code de sortie seul ne suffit pas : sudo qui refuse le mot de passe sort
aussi en 1, le code d'AIDE pour « fichiers ajoutés ». Un code 1 à 7 ne vaut
donc constat que si la sortie porte le bilan d'AIDE, et un code 1 de
clamscan que si son journal nomme un fichier infecté.

Chaque vérification ou analyse range son rapport dans
`private/security/<rkhunter|aide|clamav>/<horodatage>_<suffixe>/` par
`security_tools.creer_dossier`, avec un manifeste `hygiene.json` (outil,
action, code, version, cible). Les fichiers écrits par root sous sudo sont
rendus à l'utilisateur par `sudo chown`, puis ramenés à 0600.

Les fonctions du haut sont pures pour se tester sans les outils ; le mixin
du bas porte le dialogue.
"""

import datetime
import json
import os
import re
import shlex
import shutil
import subprocess
from collections import namedtuple

import click

from script.todo import security_tools as outils
from script.todo import todo_install
from script.todo.todo_i18n import t

RKHUNTER = "rkhunter"
AIDE = "aide"
CLAMAV = "clamav"
OUTILS = (RKHUNTER, AIDE, CLAMAV)
NOMS = {RKHUNTER: "rkhunter", AIDE: "AIDE", CLAMAV: "ClamAV"}

NOM_MANIFESTE = "hygiene.json"
FICHIERS = {
    RKHUNTER: "rkhunter.log",
    AIDE: "aide-check.txt",
    CLAMAV: "clamscan.log",
}
NOM_MARKDOWN = "{}-report.md"
ACTION_VERIFICATION = "check"
ACTION_ANALYSE = "scan"
CODE_NON_LANCE = 127

URLS = {
    RKHUNTER: "https://rkhunter.sourceforge.net/",
    AIDE: "https://aide.github.io/",
    CLAMAV: "https://www.clamav.net/",
}

# Les noms de paquets par famille. Debian range aideinit et aide.conf dans
# aide-common, que le paquet aide ne fait que recommander, et freshclam dans
# clamav-freshclam ; Fedora et EPEL ont scindé freshclam de même. Arch ne
# livre AIDE que par l'AUR, openSUSE n'a rkhunter dans aucun dépôt
# officiel : la famille absente du dict n'a pas de plan, plutôt qu'une
# commande qui échoue après le mot de passe sudo.
INSTALLATIONS = {
    RKHUNTER: outils.Installation(
        "rkhunter",
        "rkhunter",
        paquets={
            "apt-get": ["rkhunter"],
            "dnf": ["rkhunter"],
            "pacman": ["rkhunter"],
        },
        brew="rkhunter",
        url=URLS[RKHUNTER],
    ),
    AIDE: outils.Installation(
        "AIDE",
        "aide",
        paquets={
            "apt-get": ["aide", "aide-common"],
            "dnf": ["aide"],
            "zypper": ["aide"],
        },
        brew="aide",
        url=URLS[AIDE],
    ),
    CLAMAV: outils.Installation(
        "ClamAV",
        "clamscan",
        paquets={
            "apt-get": ["clamav", "clamav-freshclam"],
            "dnf": ["clamav", "clamav-freshclam"],
            "pacman": ["clamav"],
            "zypper": ["clamav"],
        },
        brew="clamav",
        url=URLS[CLAMAV],
    ),
}
# Les dérivées de RHEL livrent rkhunter et ClamAV par EPEL seulement ; AIDE
# vient de leur dépôt AppStream, Fedora a les trois.
OS_ID_EPEL = ("rhel", "centos", "almalinux", "rocky")
EPEL_POUR = (RKHUNTER, CLAMAV)

# --- rkhunter ---
CONFIGS_RKHUNTER = ("/etc/rkhunter.conf", "/etc/rkhunter.conf.local")
BASE_RKHUNTER = "/var/lib/rkhunter/db/rkhunter.dat"
_HEURE_RKHUNTER = re.compile(r"^\[\d{2}:\d{2}:\d{2}\]\s?")
_BILAN_RKHUNTER = re.compile(
    r"^\s*(Files checked|Suspect files|Rootkits checked|Possible rootkits"
    r"|Applications checked|Suspect applications)\s*:\s*(\d+)"
)
_WEB_CMD = re.compile(r"""^\s*WEB_CMD\s*=\s*["']?([^"'\s]*)""")

# --- AIDE ---
# (configuration, base lue par --check, base écrite par --init) quand la
# configuration est illisible ; elle est en 0600 sur les dérivées de RHEL
# comme sur openSUSE, dont les bases ne sont pas compressées.
CHEMINS_AIDE = {
    "apt-get": (
        "/etc/aide/aide.conf",
        "/var/lib/aide/aide.db",
        "/var/lib/aide/aide.db.new",
    ),
    "dnf": (
        "/etc/aide.conf",
        "/var/lib/aide/aide.db.gz",
        "/var/lib/aide/aide.db.new.gz",
    ),
    "zypper": (
        "/etc/aide.conf",
        "/var/lib/aide/aide.db",
        "/var/lib/aide/aide.db.new",
    ),
}
CHEMINS_AIDE_DEFAUT = CHEMINS_AIDE["dnf"]
CODE_AIDE_AJOUTS = 1
CODE_AIDE_RETRAITS = 2
CODE_AIDE_MODIFS = 4
CODE_AIDE_ERREUR = 14
# rkhunter retire de `--logfile` les espaces, tabulations et guillemets :
# un chemin qui en porte désignerait un autre fichier.
_LOGFILE_ALTERE = re.compile(r"""[\s"']""")
_DEFINE_AIDE = re.compile(r"^\s*@@define\s+(\w+)\s+(\S+)")
_BASE_AIDE = re.compile(r"^\s*(database_in|database|database_out)\s*=\s*(\S+)")
_VARIABLE_AIDE = re.compile(r"@@\{(\w+)\}")
_BILAN_AIDE = re.compile(
    r"^\s*(Total number of entries|Added entries|Removed entries"
    r"|Changed entries)\s*:\s*(\d+)\s*$"
)
_SECTION_AIDE = re.compile(r"^\s*(Added|Removed|Changed) entries:\s*$")
_ENTREE_AIDE = re.compile(r"^\S[^:]*:\s+(/.*?)\s*$")
_MARQUE_AIDE = re.compile(r"AIDE found", re.IGNORECASE)
GENRES_AIDE = {"Added": "added", "Removed": "removed", "Changed": "changed"}

# --- ClamAV ---
CODE_CLAMAV_INFECTE = 1
CODE_CLAMAV_ERREUR = 2
UNITES_FRESHCLAM = (
    "clamav-freshclam.service",
    "freshclam.service",
    "clamav-freshclam-once.timer",
)
CONFIGS_FRESHCLAM = ("/etc/clamav/freshclam.conf", "/etc/freshclam.conf")
_INFECTE = re.compile(r"^(.*): (\S+) FOUND$")
_BILAN_CLAMAV = re.compile(
    r"^(Known viruses|Engine version|Scanned directories|Scanned files"
    r"|Infected files|Total errors|Data scanned|Time)\s*:\s*(.*?)\s*$"
)
_ERREUR_CLAMAV = re.compile(
    r"^(.*:\s+)?(ERROR|LibClamAV Error)\b|^\S.*:\s.*\sERROR$"
)
_VERSION_CLAMAV = re.compile(r"ClamAV\s+([\w.~-]+)(?:/(\d+)/(.*))?")
FILESTORE_DEFAUT = os.path.join("~", ".local", "share", "Odoo")

Avertissement = namedtuple("Avertissement", ("message", "details"))
EntreeAide = namedtuple("EntreeAide", ("genre", "chemin"))
Infection = namedtuple("Infection", ("chemin", "signature"))


# --- Commun ----------------------------------------------------------------


def est_root():
    return os.geteuid() == 0


def avec_sudo(commande, root=None):
    """`commande` précédée de sudo, sauf si le processus est déjà root."""
    root = est_root() if root is None else root
    return list(commande) if root else ["sudo", *commande]


def commande_rendre(fichiers, uid=None, gid=None):
    """Le chown qui rend à l'utilisateur les fichiers écrits par root."""
    uid = os.getuid() if uid is None else uid
    gid = os.getgid() if gid is None else gid
    return ["sudo", "chown", f"{uid}:{gid}", *fichiers]


def plan_epel(outil, famille=None, os_id=None):
    """L'étape qui pose EPEL avant `outil` sur une dérivée de RHEL, ou []."""
    if outil not in EPEL_POUR:
        return []
    famille = famille or todo_install.family()
    if famille != "dnf":
        return []
    os_id = todo_install.os_id() if os_id is None else os_id
    if os_id not in OS_ID_EPEL:
        return []
    return [todo_install.install_command(["epel-release"], famille="dnf")]


def existe(chemin, exists=os.path.exists, access=os.access):
    """True ou False si l'on peut le savoir, None si le dossier parent n'est
    pas lisible : /var/lib/aide est souvent réservé à root, et un
    `os.path.exists` y répond False pour un fichier présent."""
    if exists(chemin):
        return True
    parent = os.path.dirname(chemin) or "."
    if access(parent, os.R_OK | os.X_OK):
        return False
    return None


def premiere_ligne(texte):
    for ligne in (texte or "").splitlines():
        if ligne.strip():
            return ligne.strip()
    return ""


def manifeste(outil, action, code, version="", cible="", maintenant=None):
    """Le manifeste d'une exécution, prêt pour json.dumps ; ses champs sont
    décrits par Execution."""
    maintenant = maintenant or datetime.datetime.now()
    return {
        "outil": outil,
        "action": action,
        "code": code,
        "version": version or "",
        "cible": cible or "",
        "date": maintenant.isoformat(timespec="seconds"),
    }


# --- rkhunter --------------------------------------------------------------


def commande_rkhunter_check(rkhunter, journal, root=None):
    """`--check` sans pause entre sections (`--sk`), seuls les
    avertissements à l'écran (`--rwo`), sans couleur, le journal en anglais
    pour que `lire_journal_rkhunter` le lise, et dans le dossier de
    l'exécution plutôt que dans /var/log.

    Lève ValueError si `journal` n'est pas absolu ou porte un blanc ou un
    guillemet, que rkhunter retirerait du chemin."""
    if not os.path.isabs(journal) or _LOGFILE_ALTERE.search(journal):
        raise ValueError(journal)
    return avec_sudo(
        [
            rkhunter,
            "--check",
            "--sk",
            "--rwo",
            "--nocolors",
            "--lang",
            "en",
            "--logfile",
            journal,
        ],
        root,
    )


def commande_rkhunter_baseline(rkhunter, root=None):
    return avec_sudo([rkhunter, "--propupd", "--nocolors"], root)


def commande_rkhunter_update(rkhunter, root=None):
    return avec_sudo([rkhunter, "--update", "--nocolors"], root)


def web_cmd_bloque(textes):
    """True si la dernière définition de WEB_CMD, lue dans la configuration
    principale puis locale, est `false` : Debian la règle à « /bin/false »
    pour couper `--update`, qui ne télécharge alors rien."""
    valeur = None
    for texte in textes:
        for ligne in (texte or "").splitlines():
            trouve = _WEB_CMD.match(ligne)
            if trouve:
                valeur = trouve.group(1)
    return bool(valeur) and os.path.basename(valeur) == "false"


def libelle_code_update_rkhunter(code):
    """Les trois codes que documente `--update`, et 127 quand la commande
    ne se lance pas."""
    if code == 0:
        return t("no update was available")
    if code == 2:
        return t("updates were available and have been installed")
    if code == 1:
        return t("a download error occurred")
    if code == CODE_NON_LANCE:
        return t("rkhunter could not be started")
    return t("unknown exit code")


def lire_journal_rkhunter(texte):
    """Le journal de `rkhunter --check` en dict : `avertissements` (liste
    d'Avertissement, ses lignes de suite en `details`) et les compteurs du
    bilan, `suspects`, `rootkits`, `applications`, `fichiers` (None s'ils
    manquent : un journal coupé n'a pas de bilan)."""
    avertissements = []
    courant = None
    bilan = {}
    for brute in (texte or "").splitlines():
        ligne = _HEURE_RKHUNTER.sub("", brute.rstrip())
        trouve = _BILAN_RKHUNTER.match(ligne)
        if trouve:
            bilan[trouve.group(1)] = int(trouve.group(2))
        if ligne.startswith("Warning:"):
            courant = [ligne[len("Warning:") :].strip(), []]
            avertissements.append(courant)
        elif courant and ligne[:1].isspace() and ligne.strip():
            courant[1].append(ligne.strip())
        else:
            courant = None
    return {
        "avertissements": [
            Avertissement(message, tuple(details))
            for message, details in avertissements
        ],
        "suspects": bilan.get("Suspect files"),
        "rootkits": bilan.get("Possible rootkits"),
        "applications": bilan.get("Suspect applications"),
        "fichiers": bilan.get("Files checked"),
    }


# --- AIDE ------------------------------------------------------------------


def bases_depuis_config(texte):
    """(database_in, database_out) lus dans une configuration d'AIDE, chacun
    None s'il manque ou n'est pas un fichier.

    `@@define NOM valeur` puis `@@{NOM}` sont substitués ; `database` est le
    nom d'avant `database_in`. Le préfixe `file:` est retiré.
    """
    variables = {}
    bases = {}
    for ligne in (texte or "").splitlines():
        trouve = _DEFINE_AIDE.match(ligne)
        if trouve:
            variables[trouve.group(1)] = trouve.group(2)
            continue
        trouve = _BASE_AIDE.match(ligne)
        if not trouve:
            continue
        valeur = _VARIABLE_AIDE.sub(
            lambda m: variables.get(m.group(1), m.group(0)), trouve.group(2)
        )
        if valeur.startswith("file:"):
            valeur = valeur[len("file:") :]
        cle = "out" if trouve.group(1) == "database_out" else "in"
        bases[cle] = valeur if valeur.startswith("/") else None
    return bases.get("in"), bases.get("out")


def chemins_aide(famille, texte_config=None):
    """(configuration, base, nouvelle base) pour cette famille ; les bases
    viennent de la configuration quand on a pu la lire."""
    config, base, nouvelle = CHEMINS_AIDE.get(famille, CHEMINS_AIDE_DEFAUT)
    if texte_config:
        lue, ecrite = bases_depuis_config(texte_config)
        base = lue or base
        nouvelle = ecrite or nouvelle
    return config, base, nouvelle


def commande_aide(aide, action, config=None, root=None):
    """`aide --check` ou `aide --init`, avec `--config=` quand le fichier
    existe : Debian range le sien sous /etc/aide/. La forme collée est
    celle que documente la page de manuel, et `config` ne peut pas y être
    lu comme une option."""
    commande = [aide]
    if config:
        commande.append(f"--config={config}")
    return avec_sudo(commande + [action], root)


def commande_aideinit(aideinit="aideinit", root=None):
    """L'initialisation de Debian : `-y` écrase database_out, `-f` remplace
    la base en service par la nouvelle."""
    return avec_sudo([aideinit, "-y", "-f"], root)


def commande_installer_base(nouvelle, base, root=None):
    return avec_sudo(["mv", "-f", "--", nouvelle, base], root)


def bits_aide(code):
    """Les genres de différences d'un code de --check, ou [] pour 0 ou une
    erreur."""
    if not isinstance(code, int) or not 0 < code < CODE_AIDE_ERREUR:
        return []
    return [
        genre
        for bit, genre in (
            (CODE_AIDE_AJOUTS, "added"),
            (CODE_AIDE_RETRAITS, "removed"),
            (CODE_AIDE_MODIFS, "changed"),
        )
        if code & bit
    ]


def libelle_code_aide(code):
    if code == 0:
        return t("no difference")
    erreurs = {
        14: t("writing error"),
        15: t("invalid argument"),
        16: t("unimplemented function"),
        17: t("configuration error"),
        18: t("input/output error"),
        19: t("version mismatch"),
        20: t("exec error"),
        21: t("file lock error"),
        22: t("memory allocation error"),
        23: t("thread error"),
        24: t("database error"),
        25: t("interrupted by a signal"),
    }
    if code in erreurs:
        return erreurs[code]
    genres = bits_aide(code)
    if genres and code < 8:
        return ", ".join(libelle_genre_aide(g) for g in genres)
    if code == CODE_NON_LANCE:
        return t("AIDE could not be started")
    return t("unknown exit code")


def libelle_genre_aide(genre):
    return {
        "added": t("added"),
        "removed": t("removed"),
        "changed": t("changed"),
    }.get(genre, genre)


def lire_sortie_aide(texte):
    """La sortie de `aide --check` en dict : `comptes` ({"added",
    "removed", "changed", "total"}: entier, présents s'ils sont au bilan),
    `entrees` (liste d'EntreeAide des sections « Added/Removed/Changed
    entries ») et `rapport`, True si la sortie porte le bilan d'AIDE."""
    comptes = {}
    entrees = []
    genre = None
    for ligne in (texte or "").splitlines():
        trouve = _BILAN_AIDE.match(ligne)
        if trouve:
            cle = trouve.group(1).split()[0].lower()
            comptes["total" if cle == "total" else cle] = int(trouve.group(2))
            continue
        section = _SECTION_AIDE.match(ligne)
        if section:
            genre = GENRES_AIDE[section.group(1)]
            continue
        if ligne.strip().startswith(
            ("Detailed information", "The attributes")
        ):
            genre = None
            continue
        if genre:
            entree = _ENTREE_AIDE.match(ligne)
            if entree:
                entrees.append(EntreeAide(genre, entree.group(1)))
    return {
        "comptes": comptes,
        "entrees": entrees,
        "rapport": bool(comptes) or bool(_MARQUE_AIDE.search(texte or "")),
    }


# --- ClamAV ----------------------------------------------------------------


def commande_clamscan(clamscan, journal, cible):
    """Récursif, seuls les fichiers infectés à l'écran, le rapport dans
    `journal`. `cible` est un chemin absolu, jamais pris pour une option."""
    if not os.path.isabs(cible):
        raise ValueError(cible)
    return [clamscan, "-r", "-i", f"--log={journal}", cible]


def commande_freshclam(freshclam, root=None):
    return avec_sudo([freshclam], root)


def commande_unite_active(unite):
    return ["systemctl", "is-active", "--quiet", unite]


def config_freshclam_exemple(texte):
    """True si la configuration porte encore la ligne `Example`, qui fait
    refuser à freshclam de tourner tant qu'on ne l'a pas retirée."""
    return any(
        ligne.strip() == "Example" for ligne in (texte or "").splitlines()
    )


def version_clamav(texte):
    """(moteur, version des signatures, date des signatures) lus dans
    `clamscan --version` (« ClamAV 1.4.6/27000/<date> ») ; "" pour ce qui
    manque."""
    trouve = _VERSION_CLAMAV.search(texte or "")
    if not trouve:
        return "", "", ""
    return (
        trouve.group(1),
        trouve.group(2) or "",
        (trouve.group(3) or "").strip(),
    )


def lire_journal_clamscan(texte):
    """Le rapport de clamscan en dict : `infections` (liste d'Infection),
    `bilan` ({libellé: valeur} du « SCAN SUMMARY »), `infectes` (le compte
    du bilan, None s'il manque) et `erreurs` (lignes d'erreur)."""
    infections = []
    bilan = {}
    erreurs = []
    for ligne in (texte or "").splitlines():
        ligne = ligne.rstrip()
        trouve = _INFECTE.match(ligne)
        if trouve:
            infections.append(Infection(trouve.group(1), trouve.group(2)))
            continue
        trouve = _BILAN_CLAMAV.match(ligne)
        if trouve:
            bilan[trouve.group(1)] = trouve.group(2)
            continue
        if _ERREUR_CLAMAV.match(ligne):
            erreurs.append(ligne)
    infectes = bilan.get("Infected files", "")
    return {
        "infections": infections,
        "bilan": bilan,
        "infectes": int(infectes) if infectes.isdigit() else None,
        "erreurs": erreurs,
    }


def filestore_odoo(texte_config, maison=None, racine=None):
    """Le filestore d'Odoo, en chemin absolu : `<data_dir>/filestore`,
    `data_dir` lu dans la section [options] de config.conf ; le dossier
    par défaut d'Odoo, `~/.local/share/Odoo`, quand il manque ou vaut
    False. Un `data_dir` relatif part de `racine`, le dossier d'où ERPLibre
    lance Odoo (le dépôt par défaut)."""
    data_dir = ""
    section = ""
    for ligne in (texte_config or "").splitlines():
        propre = ligne.strip()
        if propre.startswith("[") and propre.endswith("]"):
            section = propre[1:-1].strip()
            continue
        if section not in ("", "options") or "=" not in propre:
            continue
        cle, valeur = propre.split("=", 1)
        if cle.strip() == "data_dir":
            data_dir = valeur.strip()
    if not data_dir or data_dir == "False":
        data_dir = FILESTORE_DEFAUT
    if data_dir.startswith("~"):
        if maison:
            data_dir = os.path.join(maison, data_dir[1:].lstrip("/"))
        else:
            data_dir = os.path.expanduser(data_dir)
    if not os.path.isabs(data_dir):
        data_dir = os.path.join(racine or outils.racine(), data_dir)
    return os.path.normpath(os.path.join(data_dir, "filestore"))


def chemin_a_analyser(texte, exists=os.path.exists):
    """Le chemin absolu tapé par l'utilisateur, ou None : vide, commençant
    par « - » ou inexistant, il est refusé."""
    texte = (texte or "").strip()
    if not texte or texte.startswith("-"):
        return None
    chemin = os.path.abspath(os.path.expanduser(texte))
    return chemin if exists(chemin) else None


# --- Exécutions ------------------------------------------------------------


class Execution:
    """Une exécution rangée : son manifeste et le texte de son rapport.

    `outil` est rkhunter, aide ou clamav ; `action` "check" ou "scan" ;
    `code` le code de sortie (None s'il manque) ; `cible` le chemin
    analysé par ClamAV. `analyse` est le dict de lecture propre à l'outil.
    """

    def __init__(self, manifeste, texte, dossier=""):
        self.manifeste = manifeste
        self.texte = texte or ""
        self.dossier = dossier
        self._analyse = None

    @classmethod
    def lire(cls, dossier, outil=None):
        """Lève OSError ou ValueError si le manifeste ou le rapport est
        illisible, ou si le manifeste nomme un autre outil que `outil`."""
        donnees = outils.lire_json(os.path.join(dossier, NOM_MANIFESTE))
        if not isinstance(donnees, dict) or donnees.get("outil") not in (
            OUTILS
        ):
            raise ValueError(t("Unknown manifest"))
        if outil and donnees["outil"] != outil:
            raise ValueError(t("Unknown manifest"))
        chemin = os.path.join(dossier, FICHIERS[donnees["outil"]])
        with open(chemin, encoding="utf-8", errors="replace") as fichier:
            return cls(donnees, fichier.read(), dossier=dossier)

    @property
    def nom(self):
        return os.path.basename(self.dossier.rstrip(os.sep))

    @property
    def outil(self):
        return self.manifeste.get("outil", "")

    @property
    def code(self):
        code = self.manifeste.get("code")
        # JSON `true` se lit en bool, sous-classe d'int : pas un code.
        return code if type(code) is int else None

    @property
    def version(self):
        return str(self.manifeste.get("version") or "")

    @property
    def cible(self):
        return str(self.manifeste.get("cible") or "")

    @property
    def analyse(self):
        if self._analyse is None:
            lecteur = {
                RKHUNTER: lire_journal_rkhunter,
                AIDE: lire_sortie_aide,
                CLAMAV: lire_journal_clamscan,
            }[self.outil]
            self._analyse = lecteur(self.texte)
        return self._analyse


def elements(execution):
    """Les constats d'une exécution en chaînes comparables d'une exécution
    à l'autre : un avertissement de rkhunter, une entrée d'AIDE, un fichier
    infecté."""
    analyse = execution.analyse
    if execution.outil == RKHUNTER:
        return [
            " — ".join((a.message, *a.details))
            for a in analyse["avertissements"]
        ]
    if execution.outil == AIDE:
        return [
            f"{libelle_genre_aide(e.genre)}: {e.chemin}"
            for e in analyse["entrees"]
        ]
    return [f"{i.chemin} ({i.signature})" for i in analyse["infections"]]


def comparer(ancien, nouveau):
    """{"apparus": [...], "resolus": [...]} : les constats d'`elements`
    présents dans une seule des deux exécutions, dans leur ordre."""
    avant = set(elements(ancien))
    apres = set(elements(nouveau))
    return {
        "apparus": [e for e in elements(nouveau) if e not in avant],
        "resolus": [e for e in elements(ancien) if e not in apres],
    }


def verdict(execution):
    """(état, titre, détails) d'une exécution, états de security_tools."""
    return {
        RKHUNTER: _verdict_rkhunter,
        AIDE: _verdict_aide,
        CLAMAV: _verdict_clamav,
    }[execution.outil](execution)


def _verdict_rkhunter(execution):
    analyse = execution.analyse
    avertissements = analyse["avertissements"]
    rootkits = analyse["rootkits"] or 0
    details = [
        f"{t('Suspect files:')} {_ou_inconnu(analyse['suspects'])}",
        f"{t('Possible rootkits:')} {_ou_inconnu(analyse['rootkits'])}",
    ]
    details += [f"⚠ {a.message}" for a in avertissements[:5]]
    if rootkits:
        etat = outils.ETAT_CRITIQUE
        titre = t("%s possible rootkit(s), %s warning(s)") % (
            rootkits,
            len(avertissements),
        )
    elif avertissements:
        etat = outils.ETAT_ATTENTION
        titre = t("%s warning(s)") % len(avertissements)
    elif execution.code != 0:
        etat = outils.ETAT_INCONNU
        titre = t(
            "Exit code %s and no warning in the log: rkhunter failed"
        ) % _ou_inconnu(execution.code)
    elif analyse["suspects"] is None and analyse["rootkits"] is None:
        # `--check` écrit toujours son bilan au journal : sans lui, le
        # journal est coupé et ne prouve rien.
        etat = outils.ETAT_INCONNU
        titre = t("The rkhunter log has no summary")
    else:
        etat, titre = outils.ETAT_OK, t("No warning")
    return etat, titre, details


def _verdict_aide(execution):
    analyse = execution.analyse
    code = execution.code
    comptes = analyse["comptes"]
    details = [
        f"{t('Exit code:')} {_ou_inconnu(code)}"
        f" ({libelle_code_aide(code)})"
    ]
    if comptes:
        details.append(
            t("Added: %s, removed: %s, changed: %s")
            % tuple(
                _ou_inconnu(comptes.get(g))
                for g in ("added", "removed", "changed")
            )
        )
    details += [
        f"• {libelle_genre_aide(e.genre)}: {e.chemin}"
        for e in analyse["entrees"][:5]
    ]
    if code == 0:
        return outils.ETAT_OK, t("No change since the baseline"), details
    if code is not None and 0 < code < 8 and analyse["rapport"]:
        genres = ", ".join(libelle_genre_aide(g) for g in bits_aide(code))
        return (
            outils.ETAT_ATTENTION,
            t("Files differ from the baseline: %s") % genres,
            details,
        )
    if code is not None and 0 < code < 8:
        titre = t("Exit code %s without an AIDE report") % code
    else:
        titre = t("AIDE error: %s") % libelle_code_aide(code)
    return outils.ETAT_INCONNU, titre, details


def _verdict_clamav(execution):
    analyse = execution.analyse
    infections = analyse["infections"]
    nombre = max(len(infections), analyse["infectes"] or 0)
    cible = execution.cible or "?"
    details = [f"{t('Target:')} {cible}"]
    if "Scanned files" in analyse["bilan"]:
        details.append(
            f"{t('Scanned files:')} {analyse['bilan']['Scanned files']}"
        )
    details += [f"☣ {i.chemin} ({i.signature})" for i in infections[:5]]
    details += [f"⚠ {e}" for e in analyse["erreurs"][:3]]
    if nombre:
        return (
            outils.ETAT_CRITIQUE,
            t("%s infected file(s) in %s") % (nombre, cible),
            details,
        )
    if execution.code == 0 and analyse["infectes"] == 0:
        return (
            outils.ETAT_OK,
            t("No infected file in %s") % cible,
            details,
        )
    return (
        outils.ETAT_INCONNU,
        t("Scan error, exit code %s") % _ou_inconnu(execution.code),
        details,
    )


def _ou_inconnu(valeur):
    return "?" if valeur is None else valeur


def resume_execution(execution):
    """La ligne de tableau de bord d'une exécution."""
    etat, titre, details = verdict(execution)
    return outils.resume(
        NOMS[execution.outil],
        etat,
        titre,
        execution.dossier,
        details,
        cle=execution.outil,
    )


def resume_outil(outil, base=None):
    """La ligne de `outil` au tableau de bord, lue dans sa dernière
    exécution ; ne lève jamais."""
    dossier = ""
    try:
        executions = outils.executions_connues(outil, NOM_MANIFESTE, base=base)
        if not executions:
            return outils.resume_jamais(NOMS[outil], cle=outil)
        dossier = executions[0]
        return resume_execution(Execution.lire(dossier, outil=outil))
    except Exception as erreur:  # le tableau de bord ne lève jamais
        return outils.resume(
            NOMS.get(outil, outil),
            outils.ETAT_INCONNU,
            f"{t('Report not readable:')} {erreur}",
            dossier,
            cle=outil,
        )


def resume_tableau_de_bord(base=None):
    """Les trois lignes du tableau de bord — rkhunter, AIDE, ClamAV —
    chacune lue dans la dernière exécution rangée de son outil. Ne lance
    rien, n'ouvre pas le réseau et ne lève jamais."""
    return [resume_outil(outil, base=base) for outil in OUTILS]


def en_markdown(execution):
    """L'exécution en Markdown : en-tête, verdict, puis ses constats."""

    def cellule(texte):
        return str(texte or "").replace("|", "\\|").replace("\n", " ")

    etat, titre, details = verdict(execution)
    nom = NOMS[execution.outil]
    lignes = [
        f"# {nom} — {execution.nom}",
        "",
        f"- {t('Date:')} {outils.date_du_dossier(execution.dossier)}",
        f"- {t('Version:')} {execution.version or '?'}",
        f"- {t('Exit code:')} {_ou_inconnu(execution.code)}",
        f"- {t('Verdict:')} {titre}",
    ]
    lignes += [f"- {d}" for d in details]
    lignes.append("")
    analyse = execution.analyse
    if execution.outil == RKHUNTER:
        constats = analyse["avertissements"]
        lignes += [f"## {t('Warnings')} ({len(constats)})", ""]
        if not constats:
            lignes += [t("None."), ""]
        else:
            lignes += [f"| {t('Warning')} | {t('Details')} |", "|---|---|"]
            lignes += [
                f"| {cellule(a.message)} | {cellule(' / '.join(a.details))} |"
                for a in constats
            ]
            lignes.append("")
    elif execution.outil == AIDE:
        entrees = analyse["entrees"]
        lignes += [f"## {t('Entries')} ({len(entrees)})", ""]
        if not entrees:
            lignes += [t("None."), ""]
        else:
            lignes += [f"| {t('Change')} | {t('Path')} |", "|---|---|"]
            lignes += [
                f"| {libelle_genre_aide(e.genre)} | `{cellule(e.chemin)}` |"
                for e in entrees
            ]
            lignes.append("")
    else:
        infections = analyse["infections"]
        lignes += [f"## {t('Infected files')} ({len(infections)})", ""]
        if not infections:
            lignes += [t("None."), ""]
        else:
            lignes += [f"| {t('Path')} | {t('Signature')} |", "|---|---|"]
            lignes += [
                f"| `{cellule(i.chemin)}` | {cellule(i.signature)} |"
                for i in infections
            ]
            lignes.append("")
    return "\n".join(lignes)


# --- Menu ------------------------------------------------------------------


class HygieneMenuMixin(outils.SecurityToolMixin):
    """TODO › Execute › Security › Hygiène de l'hôte."""

    def prompt_execute_hygiene(self):
        print(t("Host hygiene - rkhunter, AIDE, ClamAV"))
        choices = [
            {"section": t("Host hygiene: installation")},
            {"prompt_description": t("Status of rkhunter, AIDE and ClamAV")},
            {"prompt_description": t("Install or update rkhunter")},
            {"prompt_description": t("Install or update AIDE")},
            {"prompt_description": t("Install or update ClamAV")},
            {"section": t("Host hygiene: rkhunter")},
            {"prompt_description": t("rkhunter: check the system (sudo)")},
            {
                "prompt_description": t(
                    "rkhunter: record the baseline of file properties (sudo)"
                )
            },
            {
                "prompt_description": t(
                    "rkhunter: update its data files (network, sudo)"
                )
            },
            {"section": t("Host hygiene: AIDE")},
            {"prompt_description": t("AIDE: initialise the database (sudo)")},
            {
                "prompt_description": t(
                    "AIDE: check the files against the database (sudo)"
                )
            },
            {
                "prompt_description": t(
                    "AIDE: accept the changes as the new baseline (sudo)"
                )
            },
            {"section": t("Host hygiene: ClamAV")},
            {
                "prompt_description": t(
                    "ClamAV: update the signatures (network, sudo)"
                )
            },
            {"prompt_description": t("ClamAV: scan the Odoo filestore")},
            {"prompt_description": t("ClamAV: scan a path of your choice")},
            {"section": t("Host hygiene: analysis")},
            {"prompt_description": t("Summary of the latest runs")},
            {"prompt_description": t("Compare two runs of a tool")},
            {"prompt_description": t("Export a run to Markdown")},
        ]
        help_info = self.fill_help_info(choices)
        while True:
            status = click.prompt(help_info)
            print()
            if status == "0":
                return False
            elif status == "1":
                self.execute_hygiene_status()
            elif status == "2":
                self.execute_hygiene_install(RKHUNTER)
            elif status == "3":
                self.execute_hygiene_install(AIDE)
            elif status == "4":
                self.execute_hygiene_install(CLAMAV)
            elif status == "5":
                self.execute_hygiene_rkhunter_check()
            elif status == "6":
                self.execute_hygiene_rkhunter_baseline()
            elif status == "7":
                self.execute_hygiene_rkhunter_update()
            elif status == "8":
                self.execute_hygiene_aide_init()
            elif status == "9":
                self.execute_hygiene_aide_check()
            elif status == "10":
                self.execute_hygiene_aide_accept()
            elif status == "11":
                self.execute_hygiene_clamav_update()
            elif status == "12":
                self.execute_hygiene_clamav_scan_filestore()
            elif status == "13":
                self.execute_hygiene_clamav_scan_path()
            elif status == "14":
                self.execute_hygiene_summary()
            elif status == "15":
                self.execute_hygiene_compare()
            elif status == "16":
                self.execute_hygiene_export()
            else:
                print(t("Command not found !"))

    # --- Installation ---

    def execute_hygiene_status(self):
        dossier = os.path.dirname(outils.dossier_rapports(RKHUNTER))
        print(f"{t('Reports folder:')} {dossier}")
        for outil in OUTILS:
            installation = INSTALLATIONS[outil]
            print(f"\n── {installation.nom} ──")
            chemin = outils.binaire(installation.binaire)
            if chemin:
                print(f"✅ {t('Installed:')} {chemin}")
                version = self._hygiene_version(chemin)
                print(f"\t{t('Version:')} {version or '?'}")
            else:
                print(f"⚠ {t('%s is not installed.') % installation.nom}")
            getattr(self, f"_hygiene_etat_{outil}")(chemin)
            ligne = resume_outil(outil)
            print(f"\t{t('Latest run:')} {ligne['date'] or '-'}")
            print(f"\t{ligne['titre']}")

    def _hygiene_etat_rkhunter(self, chemin):
        self._hygiene_afficher_existe(t("Baseline:"), BASE_RKHUNTER)
        if web_cmd_bloque(self._hygiene_lire_textes(CONFIGS_RKHUNTER)):
            print(f"\t⚠ {self._hygiene_message_web_cmd()}")

    def _hygiene_etat_aide(self, chemin):
        config, base, _ = self._hygiene_chemins_aide()
        print(f"\t{t('Configuration:')} {config or '?'}")
        self._hygiene_afficher_existe(t("Database:"), base)

    def _hygiene_etat_clamav(self, chemin):
        if chemin:
            _, signatures, date = version_clamav(self._hygiene_version(chemin))
            print(
                f"\t{t('Signatures:')} {signatures or '?'}"
                f" ({date or t('date unknown')})"
            )
        unite = self._hygiene_freshclam_actif()
        if unite:
            print(f"\t✅ {t('Signatures kept up to date by:')} {unite}")
        else:
            print(f"\t⚠ {t('No freshclam service is running.')}")

    def execute_hygiene_install(self, outil):
        installation = INSTALLATIONS[outil]
        chemin = outils.binaire(installation.binaire)
        if chemin:
            print(f"✅ {t('Installed:')} {chemin}")
            print(f"\t{t('Version:')} {self._hygiene_version(chemin) or '?'}")
            self._secu_installer(installation, mise_a_jour=True)
            return
        chemin = self._hygiene_assurer(outil)
        if not chemin:
            return
        print(f"✅ {t('Installed:')} {chemin}")
        suite = {
            RKHUNTER: (
                t(
                    "rkhunter compares the system to a baseline: record it"
                    " now, while the system is known to be clean? (Y/n): "
                ),
                self.execute_hygiene_rkhunter_baseline,
            ),
            AIDE: (
                t(
                    "AIDE needs its database before any check; initialise"
                    " it now (it may take several minutes)? (y/N): "
                ),
                self.execute_hygiene_aide_init,
            ),
            CLAMAV: (
                t("ClamAV needs signatures; download them now? (Y/n): "),
                self.execute_hygiene_clamav_update,
            ),
        }
        question, action = suite[outil]
        accepte = self._is_yes if outil == AIDE else self._is_yes_default_yes
        if accepte(input(f"💬 {question}")):
            action()

    def _hygiene_assurer(self, outil):
        """Le chemin du binaire de `outil`, installé au besoin ; None si
        refusé. Sur une dérivée de RHEL, EPEL se pose d'abord : refusé ou
        en échec, l'installation s'arrête là, puisque le paquet ne viendrait
        d'aucun autre dépôt."""
        installation = INSTALLATIONS[outil]
        chemin = outils.binaire(installation.binaire)
        if chemin:
            return chemin
        etapes = plan_epel(outil)
        if etapes:
            print(t("On this system, %s comes from EPEL.") % installation.nom)
            code = todo_install.ask_and_install(
                self.execute,
                etapes,
                f"💬 {t('Enable EPEL first? (Y/n): ')}",
                self._is_yes_default_yes,
            )
            if code is None or code:
                print(f"⚠ {t('%s is not installed.') % installation.nom}")
                return None
        return self._secu_installer(installation)

    # --- rkhunter ---

    def execute_hygiene_rkhunter_check(self):
        chemin = self._hygiene_assurer(RKHUNTER)
        if not chemin:
            return
        if existe(BASE_RKHUNTER) is False:
            print(
                f"⚠ {t('No baseline yet: every file property check will warn.')}"
            )
            print(
                t("Use « %s » first.")
                % t("rkhunter: record the baseline of file properties (sudo)")
            )
        dossier = self._hygiene_creer_dossier(RKHUNTER, ACTION_VERIFICATION)
        if not dossier:
            return
        journal = os.path.join(dossier, FICHIERS[RKHUNTER])
        try:
            commande = commande_rkhunter_check(chemin, journal)
        except ValueError:
            refus = t(
                "rkhunter cannot write its log to a path with a space or a"
                " quote:"
            )
            print(f"❌ {refus} {journal}")
            self._hygiene_retirer(dossier)
            return
        outils.afficher_commande(commande)
        code = self._hygiene_lancer(commande)
        self._hygiene_rendre(commande, [journal])
        if not os.path.isfile(journal):
            print(f"❌ {t('rkhunter wrote no log, exit code')}: {code}")
            self._hygiene_retirer(dossier)
            return
        self._hygiene_ranger(
            dossier, RKHUNTER, ACTION_VERIFICATION, code, chemin
        )

    def execute_hygiene_rkhunter_baseline(self):
        chemin = self._hygiene_assurer(RKHUNTER)
        if not chemin:
            return
        print(
            t(
                "rkhunter warns when a system command differs from the"
                " properties it stored. Record them right after the"
                " installation, and again after a system update you made"
                " yourself from the package manager: the updated commands"
                " then become the new reference. Recording them on a"
                " compromised system would hide the compromise."
            )
        )
        commande = commande_rkhunter_baseline(chemin)
        outils.afficher_commande(commande)
        if not self._is_yes(
            input(f"💬 {t('Record the baseline now? (y/N): ')}")
        ):
            print(t("Nothing to do."))
            return
        code = self._hygiene_lancer(commande)
        if code:
            print(f"❌ {t('rkhunter ended with exit code')} {code}")
        else:
            print(f"✅ {t('Baseline recorded.')}")

    def execute_hygiene_rkhunter_update(self):
        chemin = self._hygiene_assurer(RKHUNTER)
        if not chemin:
            return
        if web_cmd_bloque(self._hygiene_lire_textes(CONFIGS_RKHUNTER)):
            print(f"⚠ {self._hygiene_message_web_cmd()}")
            return
        print(
            t(
                "Network: rkhunter downloads its data files (mirror list,"
                " known rootkit and file data, language files) from the"
                " mirrors of its mirrors.dat file. It sends only the"
                " requests for those files."
            )
        )
        commande = commande_rkhunter_update(chemin)
        outils.afficher_commande(commande)
        if not self._is_yes(input(f"💬 {t('Download them now? (y/N): ')}")):
            print(t("Nothing to do."))
            return
        code = self._hygiene_lancer(commande)
        print(
            f"{t('Exit code:')} {code} ({libelle_code_update_rkhunter(code)})"
        )

    def _hygiene_message_web_cmd(self):
        return t(
            "WEB_CMD is set to /bin/false in the rkhunter configuration:"
            " --update downloads nothing. The package manager keeps the data"
            " files up to date instead."
        )

    # --- AIDE ---

    def _hygiene_chemins_aide(self):
        """(configuration, base, nouvelle base) de cette machine. La
        configuration est None quand le fichier attendu n'existe pas."""
        famille = todo_install.family()
        config = CHEMINS_AIDE.get(famille, CHEMINS_AIDE_DEFAUT)[0]
        textes = self._hygiene_lire_textes([config])
        config, base, nouvelle = chemins_aide(famille, textes[0])
        return (config if os.path.exists(config) else None), base, nouvelle

    def execute_hygiene_aide_init(self, accepter=False):
        chemin = self._hygiene_assurer(AIDE)
        if not chemin:
            return
        config, base, nouvelle = self._hygiene_chemins_aide()
        aideinit = outils.binaire("aideinit")
        if aideinit and todo_install.family() == "apt-get":
            etapes = [commande_aideinit(aideinit)]
        else:
            etapes = [
                commande_aide(chemin, "--init", config),
                commande_installer_base(nouvelle, base),
            ]
        if accepter:
            print(
                t(
                    "Every difference of the last check becomes the new"
                    " reference: accept only the changes you have reviewed"
                    " and can explain."
                )
            )
        elif existe(base) is not False:
            print(
                f"⚠ {t('A database may already exist; it will be replaced:')}"
                f" {base}"
            )
        print(t("AIDE reads every file it watches: it may take minutes."))
        for etape in etapes:
            outils.afficher_commande(etape)
        if not self._is_yes(
            input(f"💬 {t('Create the new database now? (y/N): ')}")
        ):
            print(t("Nothing to do."))
            return
        for etape in etapes:
            code = self._hygiene_lancer(etape)
            if code:
                print(f"❌ {shlex.join(etape)}: {t('exit code')} {code}")
                return
        print(f"✅ {t('Database in place:')} {base}")

    def execute_hygiene_aide_check(self):
        chemin = self._hygiene_assurer(AIDE)
        if not chemin:
            return
        config, base, _ = self._hygiene_chemins_aide()
        if existe(base) is False:
            print(
                t("No AIDE database yet: run « %s » first.")
                % t("AIDE: initialise the database (sudo)")
            )
            return
        dossier = self._hygiene_creer_dossier(AIDE, ACTION_VERIFICATION)
        if not dossier:
            return
        rapport = os.path.join(dossier, FICHIERS[AIDE])
        commande = commande_aide(chemin, "--check", config)
        outils.afficher_commande(commande)
        print(
            t("AIDE writes its report to %s; it may take minutes.") % rapport
        )
        try:
            outils.ecrire_prive(rapport, "")
            code = self._hygiene_lancer(commande, fichier=rapport)
        except OSError as erreur:
            print(f"❌ {erreur}")
            self._hygiene_retirer(dossier)
            return
        self._hygiene_ranger(dossier, AIDE, ACTION_VERIFICATION, code, chemin)

    def execute_hygiene_aide_accept(self):
        derniere = resume_outil(AIDE)
        print(f"{t('Latest check:')} {derniere['date'] or '-'}")
        print(f"\t{derniere['titre']}")
        for detail in derniere["details"]:
            print(f"\t{detail}")
        self.execute_hygiene_aide_init(accepter=True)

    # --- ClamAV ---

    def _hygiene_freshclam_actif(self):
        """L'unité systemd ou le processus qui tient déjà freshclam, ou ""."""
        for unite in UNITES_FRESHCLAM:
            code, _ = outils.sortie(commande_unite_active(unite), timeout=10)
            if code == 0:
                return unite
        code, _ = outils.sortie(["pgrep", "-x", "freshclam"], timeout=10)
        return "freshclam" if code == 0 else ""

    def execute_hygiene_clamav_update(self):
        if not self._hygiene_assurer(CLAMAV):
            return
        unite = self._hygiene_freshclam_actif()
        if unite:
            print(
                t(
                    "%s already updates the signatures; a second freshclam"
                    " would fight it for the database lock. Nothing to do."
                )
                % unite
            )
            return
        freshclam = outils.binaire("freshclam")
        if not freshclam:
            print(f"⚠ {t('%s is not installed.') % 'freshclam'}")
            return
        for texte, chemin in zip(
            self._hygiene_lire_textes(CONFIGS_FRESHCLAM), CONFIGS_FRESHCLAM
        ):
            if config_freshclam_exemple(texte):
                refus = t(
                    "freshclam refuses to run while its configuration keeps"
                    " the « Example » line:"
                )
                print(f"⚠ {refus} {chemin}")
                return
        print(
            t(
                "Network: freshclam downloads the signature databases from"
                " the ClamAV mirrors set in freshclam.conf. Its requests"
                " carry the ClamAV version, the system and the versions of"
                " the databases already present."
            )
        )
        commande = commande_freshclam(freshclam)
        outils.afficher_commande(commande)
        if not self._is_yes_default_yes(
            input(f"💬 {t('Download the signatures now? (Y/n): ')}")
        ):
            print(t("Nothing to do."))
            return
        code = self._hygiene_lancer(commande)
        if code:
            print(f"❌ {t('freshclam ended with exit code')} {code}")
        else:
            print(f"✅ {t('Signatures up to date.')}")

    def execute_hygiene_clamav_scan_filestore(self):
        racine = outils.racine()
        config = os.path.join(racine, "config.conf")
        filestore = filestore_odoo(
            self._hygiene_lire_textes([config])[0], racine=racine
        )
        if not os.path.isdir(filestore):
            print(f"⚠ {t('Odoo filestore not found:')} {filestore}")
            return
        self._hygiene_clamscan(filestore, "filestore")

    def execute_hygiene_clamav_scan_path(self):
        reponse = input(f"💬 {t('Path to scan: ')}")
        chemin = chemin_a_analyser(reponse)
        if not chemin:
            print(f"{t('Error, cannot understand value')} '{reponse.strip()}'")
            return
        self._hygiene_clamscan(chemin, os.path.basename(chemin) or "racine")

    def _hygiene_clamscan(self, cible, suffixe):
        clamscan = self._hygiene_assurer(CLAMAV)
        if not clamscan:
            return
        dossier = self._hygiene_creer_dossier(CLAMAV, suffixe)
        if not dossier:
            return
        journal = os.path.join(dossier, FICHIERS[CLAMAV])
        try:
            commande = commande_clamscan(clamscan, journal, cible)
        except ValueError:
            print(f"{t('Error, cannot understand value')} '{cible}'")
            self._hygiene_retirer(dossier)
            return
        outils.afficher_commande(commande)
        print(t("ClamAV only reports: no file is deleted or moved."))
        try:
            outils.ecrire_prive(journal, "")
        except OSError as erreur:
            print(f"❌ {erreur}")
            self._hygiene_retirer(dossier)
            return
        code = self._hygiene_lancer(commande)
        outils.proteger(journal)
        self._hygiene_ranger(
            dossier, CLAMAV, ACTION_ANALYSE, code, clamscan, cible=cible
        )

    # --- Analyse ---

    def execute_hygiene_summary(self):
        for ligne in resume_tableau_de_bord():
            icone = {
                outils.ETAT_OK: "✅",
                outils.ETAT_ATTENTION: "⚠",
                outils.ETAT_CRITIQUE: "❌",
            }.get(ligne["etat"], "•")
            date = f" ({ligne['date']})" if ligne["date"] else ""
            print(f"{icone} {ligne['outil']}{date}: {ligne['titre']}")
            for detail in ligne["details"]:
                print(f"\t{detail}")
            if ligne["dossier"]:
                print(f"\t{ligne['dossier']}")

    def execute_hygiene_compare(self):
        outil = self._hygiene_choisir_outil()
        if not outil:
            return
        executions = outils.executions_connues(outil, NOM_MANIFESTE)
        if len(executions) < 2:
            print(t("Two runs are needed to compare."))
            return
        print(t("Older run:"))
        ancien = self._hygiene_choisir_execution(outil, defaut=1)
        if not ancien:
            return
        print(t("Newer run:"))
        nouveau = self._hygiene_choisir_execution(outil, defaut=0)
        if not nouveau:
            return
        avant, apres = verdict(ancien)[1], verdict(nouveau)[1]
        print(f"\n{avant} → {apres}")
        ecart = comparer(ancien, nouveau)
        for titre, liste, signe in (
            (t("New findings"), ecart["apparus"], "+"),
            (t("Resolved findings"), ecart["resolus"], "-"),
        ):
            print(f"\n── {titre} ({len(liste)}) ──")
            for element in liste:
                print(f" {signe} {element}")

    def execute_hygiene_export(self):
        outil = self._hygiene_choisir_outil()
        if not outil:
            return
        execution = self._hygiene_choisir_execution(outil)
        if not execution:
            return
        cible = os.path.join(execution.dossier, NOM_MARKDOWN.format(outil))
        try:
            outils.ecrire_prive(cible, en_markdown(execution))
        except OSError as erreur:
            print(f"❌ {erreur}")
            return
        print(f"✅ {t('Markdown written:')} {cible}")

    # --- Aides ---

    def _hygiene_choisir_outil(self):
        for numero, outil in enumerate(OUTILS, 1):
            print(f"\t{numero}: {NOMS[outil]}")
        index = self._secu_choisir(OUTILS, t("Tool number (default: %s): "))
        return None if index is None else OUTILS[index]

    def _hygiene_choisir_execution(self, outil, defaut=0):
        """L'exécution choisie parmi celles de `outil`, la plus récente par
        défaut ; ou None."""
        executions = outils.executions_connues(outil, NOM_MANIFESTE)
        if not executions:
            print(t("No run yet."))
            return None
        for numero, chemin in enumerate(executions, 1):
            try:
                titre = verdict(Execution.lire(chemin, outil=outil))[1]
            except (OSError, ValueError, KeyError) as erreur:
                titre = f"{t('Report not readable:')} {erreur}"
            print(f"\t{numero}: {os.path.basename(chemin)} — {titre}")
        index = self._secu_choisir(
            executions, t("Run number (default: %s): "), defaut=defaut
        )
        if index is None:
            return None
        try:
            return Execution.lire(executions[index], outil=outil)
        except (OSError, ValueError) as erreur:
            print(f"❌ {t('Report not readable:')} {erreur}")
            return None

    def _hygiene_creer_dossier(self, outil, suffixe):
        try:
            return outils.creer_dossier(outil, suffixe)
        except OSError as erreur:
            print(f"❌ {t('Cannot create the reports folder:')} {erreur}")
            return None

    @staticmethod
    def _hygiene_retirer(dossier):
        shutil.rmtree(dossier, ignore_errors=True)

    def _hygiene_rendre(self, commande, fichiers):
        """Rend à l'utilisateur les fichiers qu'une commande lancée par sudo
        a écrits en root, puis les ramène à 0600."""
        presents = [f for f in fichiers if os.path.exists(f)]
        if commande[0] == "sudo" and presents:
            self._hygiene_lancer(commande_rendre(presents))
        for fichier in presents:
            outils.proteger(fichier)

    def _hygiene_ranger(self, dossier, outil, action, code, chemin, cible=""):
        """Écrit le manifeste de l'exécution et affiche son verdict."""
        donnees = manifeste(
            outil,
            action,
            code,
            version=self._hygiene_version(chemin),
            cible=cible,
        )
        try:
            outils.ecrire_prive(
                os.path.join(dossier, NOM_MANIFESTE),
                json.dumps(donnees, indent=2),
            )
            execution = Execution.lire(dossier, outil=outil)
        except (OSError, ValueError) as erreur:
            print(f"❌ {t('Report not readable:')} {erreur}")
            return
        print(f"\n✅ {t('Run kept in:')} {dossier}")
        etat, titre, details = verdict(execution)
        print(f"{NOMS[outil]}: {titre}")
        for detail in details:
            print(f"\t{detail}")

    def _hygiene_afficher_existe(self, libelle, chemin):
        present = existe(chemin)
        if present is None:
            etat = t("unknown (folder readable by root only)")
        else:
            etat = t("present") if present else t("missing")
        print(f"\t{libelle} {chemin} — {etat}")

    @staticmethod
    def _hygiene_lire_textes(chemins):
        """Le texte de chaque fichier, "" s'il est absent ou illisible."""
        textes = []
        for chemin in chemins:
            try:
                with open(chemin, encoding="utf-8", errors="replace") as f:
                    textes.append(f.read())
            except OSError:
                textes.append("")
        return textes

    @staticmethod
    def _hygiene_version(chemin):
        """La première ligne de `<chemin> --version`, sortie standard puis
        erreur : AIDE 0.16 écrit sa version sur la seconde."""
        if not chemin:
            return ""
        try:
            fini = subprocess.run(
                [chemin, "--version"],
                capture_output=True,
                text=True,
                timeout=30,
                stdin=subprocess.DEVNULL,
            )
        except (OSError, subprocess.SubprocessError):
            return ""
        return premiere_ligne((fini.stdout or "") + "\n" + (fini.stderr or ""))

    def _hygiene_lancer(self, commande, fichier=None):
        """Lance au terminal — sudo y demande son mot de passe — et rend le
        code de sortie, 127 si la commande ne se lance pas. Avec `fichier`,
        la sortie standard et l'erreur s'y ajoutent au lieu de l'écran."""
        from script.todo import todo_journal

        try:
            if fichier is None:
                return todo_journal.lancer_au_terminal(commande).returncode
            with open(fichier, "a", encoding="utf-8") as sortie:
                return todo_journal.lancer_au_terminal(
                    commande, stdout=sortie, stderr=subprocess.STDOUT
                ).returncode
        except (OSError, subprocess.SubprocessError) as erreur:
            print(f"❌ {erreur}")
            return CODE_NON_LANCE
