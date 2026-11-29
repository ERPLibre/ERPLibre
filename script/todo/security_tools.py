#!/usr/bin/env python3
# © 2026 TechnoLibre (http://www.technolibre.ca)
# License AGPL-3.0 or later (http://www.gnu.org/licenses/agpl)
"""Le socle des outils d'audit de TODO › Execute › Security.

Chaque outil — Gitleaks, OSV-Scanner, ssh-audit — fait la même chose :
s'installer selon le système, se lancer, garder un rapport, le relire. Ce
module porte ces quatre gestes une seule fois.

Rapports : `private/security/<outil>/<AAAAMMJJ-HHMMSS>_<suffixe>/`, dossier
en 0700 et fichiers en 0600. `.gitignore` exclut `private/security/` : un
rapport décrit les faiblesses d'une machine ou d'un dépôt nommés, et
`private/` peut être poussé.

Installation, dans l'ordre de préférence :

1. le gestionnaire de paquets (`todo_install`, quatre familles), ou Homebrew
   sur macOS — l'outil se met alors à jour avec le reste du système ;
2. le binaire d'une release GitHub, vérifié par la somme SHA-256 que la
   même release publie, posé dans `~/.local/bin` sans sudo ;
3. pip, dans le venv dédié `.venv.todo.security`, pour un outil en Python.

Chaque plan s'affiche avant la question : on approuve ce qu'on a lu.
"""

import datetime
import hashlib
import http.client
import json
import os
import platform
import re
import shlex
import shutil
import subprocess
import sys
import tarfile
import tempfile
import urllib.request
import zipfile

from script.todo import todo_install
from script.todo.todo_i18n import t

FORMAT_HORODATAGE = "%Y%m%d-%H%M%S"
DOSSIER_LOCAL_BIN = os.path.join("~", ".local", "bin")
NOM_VENV = ".venv.todo.security"
# Debian pose une partie des outils système dans /usr/sbin, absent du PATH
# d'un utilisateur ordinaire.
REPLIS_SBIN = ("/usr/sbin", "/usr/local/sbin", "/sbin")
URL_API_RELEASE = "https://api.github.com/repos/{}/releases/latest"
DELAI_RESEAU = 60
# Une release d'outil en ligne de commande pèse quelques dizaines de Mo ;
# au-delà, l'asset choisi n'est pas le bon.
TAILLE_MAX_ASSET = 200 * 1024 * 1024
_SUFFIXE_SUR = re.compile(r"[^A-Za-z0-9_.-]+")
_VERSION = re.compile(r"(\d+)\.(\d+)(?:\.(\d+))?")


# --- Chemins et rapports ---------------------------------------------------


def racine():
    """La racine du dépôt, quel que soit le répertoire courant."""
    return os.path.normpath(
        os.path.join(os.path.dirname(__file__), "..", "..")
    )


def dossier_rapports(outil, base=None):
    """Le dossier qui reçoit un sous-dossier par exécution de `outil`."""
    return os.path.join(base or racine(), "private", "security", outil)


def suffixe_sur(texte):
    """`texte` réduit à `[A-Za-z0-9_.-]`, le reste remplacé par `_` : un
    nom d'hôte, un chemin ou un port devient un nom de dossier sans `/` ni
    `..` qui en sortirait. Jamais vide."""
    propre = _SUFFIXE_SUR.sub("_", texte or "").strip("._") or "x"
    return propre[:80]


def nom_dossier(suffixe, maintenant=None):
    """`AAAAMMJJ-HHMMSS_<suffixe>` : la date d'abord, pour que l'ordre
    alphabétique soit l'ordre chronologique."""
    maintenant = maintenant or datetime.datetime.now()
    return f"{maintenant.strftime(FORMAT_HORODATAGE)}_{suffixe_sur(suffixe)}"


def creer_dossier(outil, suffixe, base=None, maintenant=None):
    """Crée le dossier d'une exécution, en 0700, et rend son chemin.

    Lève OSError si le dossier existe déjà ou ne peut être créé : deux
    exécutions dans la même seconde ne partagent jamais un dossier.
    """
    parent = dossier_rapports(outil, base=base)
    # Chaque niveau sous private/ en 0700 : makedirs n'applique le mode
    # qu'au dernier, et les autres comptes verraient le nom des outils.
    niveau = os.path.join(base or racine(), "private")
    for nom in ("security", outil):
        niveau = os.path.join(niveau, nom)
        if not os.path.isdir(niveau):
            os.makedirs(niveau, mode=0o700, exist_ok=True)
    chemin = os.path.join(parent, nom_dossier(suffixe, maintenant=maintenant))
    os.makedirs(chemin, mode=0o700)
    return chemin


def ecrire_prive(chemin, texte):
    """Écrit `texte` dans `chemin`, créé en 0600 avant la première écriture,
    jamais lisible par un autre compte même un instant. Un fichier existant
    revient à 0600 (O_TRUNC garde son mode), et un lien symbolique est
    refusé plutôt que suivi."""
    drapeaux = os.O_WRONLY | os.O_CREAT | os.O_TRUNC
    drapeaux |= getattr(os, "O_NOFOLLOW", 0)
    descripteur = os.open(chemin, drapeaux, 0o600)
    with os.fdopen(descripteur, "w", encoding="utf-8") as fichier:
        os.fchmod(fichier.fileno(), 0o600)
        fichier.write(texte)


def proteger(chemin):
    """Ramène un fichier écrit par un outil tiers à 0600 ; sans effet s'il
    n'existe pas ou n'appartient pas à l'utilisateur."""
    try:
        os.chmod(chemin, 0o600)
    except OSError:
        pass


def executions_connues(outil, nom_fichier, base=None):
    """Les dossiers d'exécution de `outil` qui portent `nom_fichier`, la
    plus récente d'abord."""
    parent = dossier_rapports(outil, base=base)
    try:
        noms = os.listdir(parent)
    except OSError:
        return []
    return [
        os.path.join(parent, nom)
        for nom in sorted(noms, reverse=True)
        if os.path.isfile(os.path.join(parent, nom, nom_fichier))
    ]


def lire_json(chemin):
    """Le JSON de `chemin` ; lève OSError ou ValueError s'il est illisible."""
    with open(chemin, encoding="utf-8", errors="replace") as fichier:
        return json.load(fichier)


# --- Tableau de bord --------------------------------------------------------
#
# Chaque module d'outil expose `resume_tableau_de_bord(base=None)`, qui rend un
# dict de `resume()` — ou une liste de ces dicts quand le module porte
# plusieurs outils. La fonction lit SEULEMENT les rapports déjà rangés : elle
# ne lance aucun outil, n'ouvre pas le réseau, répond vite, et ne lève jamais
# (une lecture ratée rend ETAT_INCONNU avec la raison dans `titre`).

ETAT_OK = "ok"
ETAT_ATTENTION = "attention"
ETAT_CRITIQUE = "critique"
ETAT_INCONNU = "inconnu"
ETAT_JAMAIS = "jamais"
# Du plus grave au moins grave : l'ordre de tri du tableau de bord.
ORDRE_ETATS = (
    ETAT_CRITIQUE,
    ETAT_ATTENTION,
    ETAT_INCONNU,
    ETAT_JAMAIS,
    ETAT_OK,
)
_HORODATAGE_DOSSIER = re.compile(r"^(\d{8}-\d{6})_")


def date_du_dossier(chemin):
    """`AAAA-MM-JJ HH:MM` lu dans le nom d'un dossier d'exécution, ou ""."""
    trouve = _HORODATAGE_DOSSIER.match(os.path.basename(chemin or ""))
    if not trouve:
        return ""
    try:
        moment = datetime.datetime.strptime(trouve.group(1), FORMAT_HORODATAGE)
    except ValueError:
        return ""
    return moment.strftime("%Y-%m-%d %H:%M")


def resume(outil, etat, titre, dossier="", details=(), cle=""):
    """Une ligne du tableau de bord.

    `outil` : nom affiché ; `etat` : une des constantes ETAT_* ; `titre` :
    une phrase déjà traduite, sans secret ; `dossier` : l'exécution lue, dont
    la date se déduit ; `details` : quelques lignes traduites ; `cle` : le
    nom du dossier de rapports, `private/security/<cle>/`.
    """
    if etat not in ORDRE_ETATS:
        etat = ETAT_INCONNU
    return {
        "outil": outil,
        "cle": cle,
        "etat": etat,
        "titre": titre,
        "date": date_du_dossier(dossier),
        "dossier": dossier or "",
        "details": [str(d) for d in details],
    }


def resume_jamais(outil, cle=""):
    """La ligne d'un outil qui n'a encore aucune exécution rangée."""
    return resume(outil, ETAT_JAMAIS, t("No run yet."), cle=cle)


# --- Lancement -------------------------------------------------------------


def lancer_au_terminal(commande):
    """Lance `commande` (liste d'arguments) en lui laissant le terminal ;
    rend son code de sortie, 127 si elle ne se lance pas. La commande et
    son code vont au journal de session de TODO."""
    from script.todo import todo_journal

    try:
        return todo_journal.lancer_au_terminal(commande).returncode
    except (OSError, subprocess.SubprocessError) as erreur:
        print(f"❌ {erreur}")
        return 127


def sortie(commande, timeout=60):
    """(code, stdout) d'une commande courte, ou (127, "") si elle ne se
    lance pas ou dépasse `timeout` secondes."""
    try:
        fini = subprocess.run(
            commande, capture_output=True, text=True, timeout=timeout
        )
    except (OSError, subprocess.SubprocessError):
        return 127, ""
    return fini.returncode, fini.stdout or ""


def version(texte):
    """Le premier `X.Y[.Z]` de `texte` en tuple d'entiers, ou None."""
    trouve = _VERSION.search(texte or "")
    if not trouve:
        return None
    return tuple(int(g) for g in trouve.groups() if g is not None)


# La version d'un paquet installé, par famille : le repli d'un binaire
# construit sans numéro de version, comme le paquet Arch de Gitleaks, dont
# `gitleaks version` répond « version is set by build process ».
_VERSION_PAQUET = {
    "pacman": ("pacman", "-Q"),
    "apt-get": ("dpkg-query", "-W", "-f=${Version}"),
    "dnf": ("rpm", "-q", "--qf", "%{VERSION}"),
    "zypper": ("rpm", "-q", "--qf", "%{VERSION}"),
}


def version_paquet(paquet, famille=None, plateforme=None, executer=None):
    """La version de `paquet` selon le gestionnaire de paquets, en tuple
    d'entiers, ou None : paquet absent, famille inconnue ou réponse
    illisible. Homebrew sur macOS. Ne lance que des requêtes locales."""
    executer = executer or sortie
    plateforme = plateforme or sys.platform
    if plateforme == "darwin":
        commande = ["brew", "list", "--versions", paquet]
    else:
        famille = famille or todo_install.family()
        prefixe = _VERSION_PAQUET.get(famille)
        if not prefixe:
            return None
        commande = [*prefixe, paquet]
    code, texte = executer(commande)
    if code != 0:
        return None
    # pacman et brew rendent « nom version » ; le nom peut porter un
    # chiffre, d'où la lecture après lui.
    if texte.startswith(paquet):
        texte = texte[len(paquet) :]
    return version(texte)


def afficher_commande(commande):
    print(f"{t('Will execute:')} {shlex.join(commande)}")


# --- Binaire ---------------------------------------------------------------


def chemin_venv(base=None):
    return os.path.join(base or racine(), NOM_VENV)


def binaire(nom, which=shutil.which, base=None, replis=REPLIS_SBIN):
    """Le chemin de `nom` : le PATH, puis `~/.local/bin` (où la release se
    pose, absent du PATH de bien des shells), le venv dédié, puis les
    dossiers sbin. None s'il n'est nulle part."""
    trouve = which(nom)
    if trouve:
        return trouve
    dossiers = [
        os.path.expanduser(DOSSIER_LOCAL_BIN),
        os.path.join(chemin_venv(base), "bin"),
        *replis,
    ]
    for dossier in dossiers:
        candidat = os.path.join(dossier, nom)
        if os.path.isfile(candidat) and os.access(candidat, os.X_OK):
            return candidat
    return None


# --- Installation : paquets ------------------------------------------------


def plan_paquets(
    paquets, brew=None, famille=None, plateforme=None, which=None
):
    """Les étapes qui posent l'outil par le gestionnaire de paquets, ou [].

    `paquets` est le dict {famille: [noms]} de `todo_install` ; une famille
    absente du dict n'a pas de paquet, et le plan est vide plutôt que de
    proposer une commande qui échouera après le mot de passe sudo. `brew`
    est le nom de la formule Homebrew, utilisée sur macOS seulement.
    """
    which = which or shutil.which
    plateforme = plateforme or sys.platform
    if plateforme == "darwin":
        return [["brew", "install", brew]] if brew and which("brew") else []
    famille = famille or todo_install.family()
    if not famille or not paquets.get(famille):
        return []
    return todo_install.install_steps(paquets, famille=famille)


# --- Installation : release GitHub -----------------------------------------


def systeme_et_arch(plateforme=None, machine=None):
    """("linux" | "darwin", "amd64" | "arm64"), ou None pour une plateforme
    dont aucune release n'est attendue."""
    plateforme = plateforme or sys.platform
    machine = (machine or platform.machine()).lower()
    systeme = {"linux": "linux", "darwin": "darwin"}.get(plateforme)
    arch = {
        "x86_64": "amd64",
        "amd64": "amd64",
        "aarch64": "arm64",
        "arm64": "arm64",
    }.get(machine)
    if not systeme or not arch:
        return None
    return systeme, arch


def lire_release(depot, ouvrir=None):
    """Le JSON de la dernière release de `depot` (« propriétaire/nom »)."""
    ouvrir = ouvrir or _ouvrir
    with ouvrir(URL_API_RELEASE.format(depot)) as reponse:
        return json.loads(reponse.read().decode("utf-8"))


def choisir_assets(release, motif_asset, motif_sommes):
    """(asset, sommes) : les deux entrées de `release["assets"]` dont le nom
    correspond EN ENTIER à chaque motif. Lève LookupError si l'un manque ou
    si un motif en désigne plusieurs : deviner entre deux binaires, c'est
    risquer de poser le mauvais."""

    def un_seul(motif):
        trouves = [
            a
            for a in release.get("assets", [])
            if re.fullmatch(motif, a.get("name", ""))
        ]
        if len(trouves) != 1:
            raise LookupError(motif)
        return trouves[0]

    return un_seul(motif_asset), un_seul(motif_sommes)


def somme_attendue(texte_sommes, nom_asset):
    """La somme SHA-256 de `nom_asset` dans un fichier de sommes au format
    de `sha256sum` (« <hex>  <nom> » ou « <hex> *<nom> »), ou None."""
    for ligne in texte_sommes.splitlines():
        champs = ligne.split()
        if len(champs) == 2 and champs[1].lstrip("*") == nom_asset:
            if re.fullmatch(r"[0-9a-fA-F]{64}", champs[0]):
                return champs[0].lower()
    return None


# Les archives tar que tarfile ouvre seul ("r:*"), et les formats qui ne
# sont ni un binaire nu ni une archive lisible ici : ceux-là sont refusés
# plutôt que copiés tels quels comme exécutable.
ARCHIVES_TAR = (
    ".tar.gz",
    ".tgz",
    ".tar.xz",
    ".txz",
    ".tar.bz2",
    ".tbz2",
    ".tar",
)
ARCHIVES_REFUSEES = (
    ".gz",
    ".xz",
    ".bz2",
    ".zst",
    ".7z",
    ".deb",
    ".rpm",
    ".apk",
    ".dmg",
    ".pkg",
    ".msi",
)


def extraire_binaire(archive, nom_asset, binaire_nom, destination):
    """Copie le binaire `binaire_nom` de l'asset téléchargé vers
    `destination`. Un asset qui n'est pas une archive EST le binaire.

    Seul le membre dont le nom de base est `binaire_nom` est lu, par son
    contenu : jamais d'extraction d'arborescence, qu'un membre en `../`
    ferait sortir du dossier temporaire. Lève LookupError s'il manque, ou
    si l'asset est d'un format d'ARCHIVES_REFUSEES.
    """
    if nom_asset.endswith(ARCHIVES_TAR):
        with tarfile.open(archive, "r:*") as tar:
            for membre in tar.getmembers():
                if membre.isfile() and (
                    os.path.basename(membre.name) == binaire_nom
                ):
                    source = tar.extractfile(membre)
                    with open(destination, "wb") as cible:
                        shutil.copyfileobj(source, cible)
                    return
        raise LookupError(binaire_nom)
    if nom_asset.endswith(".zip"):
        with zipfile.ZipFile(archive) as zf:
            for info in zf.infolist():
                if os.path.basename(info.filename) == binaire_nom:
                    with zf.open(info) as source, open(
                        destination, "wb"
                    ) as cible:
                        shutil.copyfileobj(source, cible)
                    return
        raise LookupError(binaire_nom)
    if nom_asset.endswith(ARCHIVES_REFUSEES):
        raise LookupError(nom_asset)
    shutil.copyfile(archive, destination)


def installer_release(*args, **kwargs):
    """`_installer_release`, dont les erreurs d'archive et de transfert
    (TarError, BadZipFile, HTTPException : aucune n'est une OSError)
    deviennent des ValueError, que le dialogue attrape."""
    try:
        return _installer_release(*args, **kwargs)
    except (
        tarfile.TarError,
        zipfile.BadZipFile,
        http.client.HTTPException,
    ) as erreur:
        raise ValueError(str(erreur) or type(erreur).__name__) from erreur


def _installer_release(
    depot, motif_asset, motif_sommes, binaire_nom, ouvrir=None, dossier=None
):
    """Pose le binaire de la dernière release de `depot` dans `dossier`
    (`~/.local/bin` par défaut). Rend son chemin ; lève OSError, ValueError
    ou LookupError, avec un message, sur tout ce qui ne va pas.

    `motif_asset` et `motif_sommes` sont des expressions régulières sur les
    noms d'assets, déjà résolues pour ce système et cette architecture. La
    somme est vérifiée AVANT que quoi que ce soit ne touche `dossier`, et
    le binaire remplace l'ancien d'un seul `os.replace`.
    """
    ouvrir = ouvrir or _ouvrir
    dossier = os.path.expanduser(dossier or DOSSIER_LOCAL_BIN)
    release = lire_release(depot, ouvrir=ouvrir)
    asset, sommes = choisir_assets(release, motif_asset, motif_sommes)
    with ouvrir(sommes["browser_download_url"]) as reponse:
        texte_sommes = reponse.read().decode("utf-8", errors="replace")
    attendue = somme_attendue(texte_sommes, asset["name"])
    if not attendue:
        raise ValueError(t("No checksum published for %s") % asset["name"])
    with tempfile.TemporaryDirectory() as temporaire:
        archive = os.path.join(temporaire, "asset.download")
        empreinte = hashlib.sha256()
        taille = 0
        with ouvrir(asset["browser_download_url"]) as reponse, open(
            archive, "wb"
        ) as fichier:
            for bloc in iter(lambda: reponse.read(1 << 16), b""):
                taille += len(bloc)
                if taille > TAILLE_MAX_ASSET:
                    raise ValueError(
                        t("Download too large: %s") % asset["name"]
                    )
                empreinte.update(bloc)
                fichier.write(bloc)
        if empreinte.hexdigest() != attendue:
            raise ValueError(t("Checksum mismatch for %s") % asset["name"])
        extrait = os.path.join(temporaire, binaire_nom)
        extraire_binaire(archive, asset["name"], binaire_nom, extrait)
        os.chmod(extrait, 0o755)
        os.makedirs(dossier, exist_ok=True)
        final = os.path.join(dossier, binaire_nom)
        provisoire = f"{final}.tmp-{os.getpid()}"
        try:
            shutil.copyfile(extrait, provisoire)
            os.chmod(provisoire, 0o755)
            os.replace(provisoire, final)
        except OSError:
            if os.path.lexists(provisoire):
                os.unlink(provisoire)
            raise
    return final


def _ouvrir(url):
    requete = urllib.request.Request(
        url, headers={"User-Agent": "erplibre-todo", "Accept": "*/*"}
    )
    return urllib.request.urlopen(requete, timeout=DELAI_RESEAU)


def dans_le_path(dossier, path=None):
    """`dossier` figure-t-il dans le PATH ?"""
    path = os.environ.get("PATH", "") if path is None else path
    cible = os.path.normpath(os.path.expanduser(dossier))
    return any(
        os.path.normpath(os.path.expanduser(p)) == cible
        for p in path.split(os.pathsep)
        if p
    )


# --- Installation : pip ----------------------------------------------------


def plan_pip(paquet, base=None):
    """Les deux commandes qui posent `paquet` dans le venv dédié."""
    venv = chemin_venv(base)
    return [
        [sys.executable, "-m", "venv", venv],
        [os.path.join(venv, "bin", "pip"), "install", "--upgrade", paquet],
    ]


# --- Dialogue --------------------------------------------------------------


class Installation:
    """Ce qu'il faut savoir pour poser un outil, voie par voie.

    `paquets` : {famille: [noms]} pour `todo_install` ; `brew` : formule
    Homebrew ; `release` : (dépôt, fonction(système, arch) -> (motif de
    l'asset, motif des sommes)) ; `pip` : nom du paquet PyPI ; `url` : la
    page du projet, citée quand aucune voie ne s'applique.
    """

    def __init__(
        self,
        nom,
        binaire,
        paquets=None,
        brew=None,
        release=None,
        pip=None,
        url="",
    ):
        self.nom = nom
        self.binaire = binaire
        self.paquets = paquets or {}
        self.brew = brew
        self.release = release
        self.pip = pip
        self.url = url


class SecurityToolMixin:
    """Le dialogue d'installation commun aux outils de Security."""

    def _secu_assurer(self, installation):
        """Le chemin du binaire, installé au besoin ; None si refusé."""
        return binaire(installation.binaire) or self._secu_installer(
            installation
        )

    def _secu_installer(self, installation, mise_a_jour=False):
        """Propose la meilleure voie d'installation ; rend le chemin du
        binaire, ou None."""
        if not mise_a_jour:
            print(f"⚠ {t('%s is not installed.') % installation.nom}")
        etapes = plan_paquets(installation.paquets, brew=installation.brew)
        if etapes:
            question = t("Install %s through the package manager? (Y/n): ")
            code = todo_install.ask_and_install(
                self.execute,
                etapes,
                f"💬 {question % installation.nom}",
                self._is_yes_default_yes,
            )
            trouve = binaire(installation.binaire)
            # Refusé (None) ou réussi : on s'arrête. Une installation qui a
            # tourné sans poser le binaire — paquet absent des dépôts de
            # cette version de la distribution — passe à la voie suivante.
            if trouve or code is None:
                return trouve
            if not (installation.release or installation.pip):
                return None
            print(
                t(
                    "The package manager did not install %s; trying another way."
                )
                % installation.nom
            )
        cible = systeme_et_arch()
        if installation.release and cible:
            return self._secu_installer_release(installation, cible)
        if installation.pip:
            return self._secu_installer_pip(installation)
        conseil = todo_install.conseil_sans_gestionnaire()
        if conseil:
            print(f"  {conseil}")
        aide = t("No installation path known here, see:")
        print(f"  {aide} {installation.url}")
        return binaire(installation.binaire)

    def _secu_installer_release(self, installation, cible):
        depot, motifs = installation.release
        motif_asset, motif_sommes = motifs(*cible)
        dossier = os.path.expanduser(DOSSIER_LOCAL_BIN)
        print(
            t(
                "Download the latest release of %s from GitHub, check its"
                " SHA-256 sum, and install it in %s."
            )
            % (f"https://github.com/{depot}", dossier)
        )
        if not self._is_yes_default_yes(
            input(f"💬 {t('Download and install it? (Y/n): ')}")
        ):
            print(t("Nothing to do."))
            return None
        try:
            chemin = installer_release(
                depot, motif_asset, motif_sommes, installation.binaire
            )
        except (OSError, ValueError, LookupError) as erreur:
            print(f"❌ {t('Installation failed:')} {erreur}")
            return None
        print(f"✅ {t('Installed:')} {chemin}")
        if not dans_le_path(dossier):
            print(
                t("%s is not in the PATH; TODO finds the tool anyway.")
                % dossier
            )
        return chemin

    def _secu_installer_pip(self, installation):
        etapes = plan_pip(installation.pip)
        for etape in etapes:
            afficher_commande(etape)
        if not self._is_yes_default_yes(
            input(f"💬 {t('Install it in a dedicated environment? (Y/n): ')}")
        ):
            print(t("Nothing to do."))
            return None
        for etape in etapes:
            if lancer_au_terminal(etape):
                print(f"❌ {t('Installation failed:')} {shlex.join(etape)}")
                return None
        return binaire(installation.binaire)

    def _secu_choisir(self, elements, libelle, defaut=0):
        """L'index choisi dans `elements` (déjà affichés, numérotés à partir
        de 1), ou None. Entrée seule prend `defaut`."""
        if not elements:
            return None
        defaut = max(0, min(defaut, len(elements) - 1))
        reponse = input(f"💬 {libelle % (defaut + 1)}").strip()
        if not reponse:
            return defaut
        if (
            reponse.isascii()
            and reponse.isdigit()
            and 1 <= int(reponse) <= len(elements)
        ):
            return int(reponse) - 1
        print(f"{t('Error, cannot understand value')} '{reponse}'")
        return None
