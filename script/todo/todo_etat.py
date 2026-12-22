#!/usr/bin/env python3
# © 2026 TechnoLibre (http://www.technolibre.ca)
# License AGPL-3.0 or later (http://www.gnu.org/licenses/agpl)
"""Le bilan que le TODO affiche à son ouverture.

Chaque vérification est locale et ne touche pas au réseau : elle lit un
fichier ou lance une commande git qui répond en quelques millisecondes,
bornée par un délai. Aucune ne lève : une vérification qui échoue retire sa
ligne du bilan et n'empêche jamais le menu de s'ouvrir.
"""

import json
import os
import re
import subprocess
import sys

from script.todo import auto_ask, mobile_uia
from script.todo.todo_i18n import t

DELAI_GIT = 3

# Les hooks que le dépôt fournit, et l'endroit où core.hooksPath doit pointer.
HOOKS_GIT = ("commit-msg", "pre-commit")
CHEMIN_HOOKS_GIT = os.path.join("script", "git", "hooks")

# Le dépôt de l'application mobile, relatif à la racine, et le dossier de ses
# hooks, relatif au dépôt de l'application. Une branche de l'application qui
# précède ses hooks n'a pas ce dossier ; chacun de ses fichiers est un hook.
APP_MOBILE = str(mobile_uia.APP_MOBILE)
CHEMIN_HOOKS_MOBILE = ".githooks"

# Les dépendances npm de l'application, relatives à son dépôt : le verrou
# décrit chaque paquet installé par sa clé « node_modules/<nom> », imbriquée
# (« node_modules/a/node_modules/b ») pour un paquet qui n'est pas au premier
# niveau. La ligne du bilan nomme au plus PAQUETS_NOMMES écarts.
PACKAGE_JSON = "package.json"
LOCK_NPM = "package-lock.json"
NODE_MODULES = "node_modules"
PAQUETS_NOMMES = 3

# Les versions d'Odoo installées et leur Python : l'état d'ERPLibre d'abord,
# la liste de .repo/ à défaut ; le catalogue donne le Python d'une version que
# ni l'un ni l'autre ne précise.
ETAT_ERPLIBRE = ".erplibre-state.json"
VERSIONS_INSTALLEES = os.path.join(".repo", "installed_odoo_version.txt")
CATALOGUE = os.path.join("conf", "supported_version_erplibre.json")
# Le Python du venv d'outillage (.venv.erplibre), distinct de celui d'Odoo.
PYTHON_OUTILLAGE = os.path.join("conf", "python-erplibre-version")

# « v1.8.0 », ou « v1.8.0-391-g48722e8c » quand des commits suivent le tag.
RE_DESCRIBE = re.compile(r"^v?(\d+\.\d+\.\d+)(?:-(\d+)-g([0-9a-f]+))?$")
# Le premier titre de version publiée du CHANGELOG, « ## [1.8.0] - … ».
RE_CHANGELOG = re.compile(r"^## \[(\d+\.\d+\.\d+)\]", re.M)

OK = "✅"
ALERTE = "⚠️ "


def _git(racine, *args):
    """La sortie de `git -C racine args`, ou None si git échoue."""
    try:
        sortie = subprocess.run(
            ["git", "-C", racine, *args],
            capture_output=True,
            text=True,
            timeout=DELAI_GIT,
        )
    except (OSError, subprocess.SubprocessError):
        return None
    if sortie.returncode:
        return None
    return sortie.stdout.strip()


def _lire(chemin):
    """Le contenu d'un fichier, sans espaces autour ; "" s'il est illisible."""
    try:
        with open(chemin, encoding="utf-8") as fh:
            return fh.read().strip()
    except OSError:
        return ""


def version_erplibre(racine):
    """La version d'ERPLibre du checkout, ou "" si rien ne la donne.

    `git describe` donne le dernier tag de version, suivi du nombre de commits
    qui le suivent et du commit courant : « 1.8.0 +391 (48722e8c) ». Sans
    historique git ni tag, comme dans une archive ou un clone superficiel,
    la première version publiée du CHANGELOG la remplace.
    """
    decrit = _git(racine, "describe", "--tags", "--match", "v[0-9]*")
    trouve = RE_DESCRIBE.match(decrit or "")
    if trouve:
        version, ecart, commit = trouve.groups()
        if ecart and ecart != "0":
            return f"{version} +{ecart} ({commit})"
        return version
    journal = _lire(os.path.join(racine, "CHANGELOG.md"))
    trouve = RE_CHANGELOG.search(journal)
    return trouve.group(1) if trouve else ""


def _json(chemin):
    """Le contenu JSON d'un fichier, ou {} s'il est absent ou illisible."""
    try:
        with open(chemin, encoding="utf-8") as fh:
            donnees = json.load(fh)
    except (OSError, ValueError):
        return {}
    return donnees if isinstance(donnees, dict) else {}


def _cle_version(version):
    """« 18.0 » → (18, 0) : « 9.0 » se range sous « 18.0 », pas au-dessus."""
    return tuple(int(x) if x.isdigit() else 0 for x in version.split("."))


def versions_odoo(racine):
    """[(odoo, python, active)] : l'active d'abord, puis les autres versions
    installées, de la plus récente à la plus ancienne. python vaut "" quand
    rien ne le donne."""
    catalogue = {
        entree.get("odoo_version"): entree.get("python_version", "")
        for entree in _json(os.path.join(racine, CATALOGUE)).values()
        if isinstance(entree, dict)
    }
    installees = {}
    etat = _json(os.path.join(racine, ETAT_ERPLIBRE)).get("odoo_versions")
    if isinstance(etat, dict):
        for version, fiche in etat.items():
            if isinstance(fiche, dict) and fiche.get("installed"):
                installees[version] = fiche.get("python") or ""
    else:
        lignes = _lire(os.path.join(racine, VERSIONS_INSTALLEES)).splitlines()
        for ligne in lignes:
            version = ligne.strip().removeprefix("odoo")
            if version:
                installees[version] = ""
    versions = []
    active = _lire(os.path.join(racine, ".odoo-version"))
    if active:
        python = _lire(os.path.join(racine, ".python-odoo-version"))
        versions.append(
            (
                active,
                python or installees.get(active) or catalogue.get(active, ""),
                True,
            )
        )
    for version in sorted(set(installees) - {active}, key=_cle_version, reverse=True):
        python = installees[version] or catalogue.get(version, "")
        versions.append((version, python, False))
    return versions


def lignes_versions(racine):
    """Les lignes de versions, sans les absentes.

    « ERPLibre 1.8.0 · Python 3.15.2 », le Python étant celui de
    l'outillage (.venv.erplibre), puis une ligne par version d'Odoo
    installée avec son Python — l'active marquée dès qu'il y en a d'autres.
    """
    lignes = []
    morceaux = []
    erplibre = version_erplibre(racine)
    if erplibre:
        morceaux.append(f"ERPLibre {erplibre}")
    outillage = _lire(os.path.join(racine, PYTHON_OUTILLAGE))
    if outillage:
        morceaux.append(f"Python {outillage}")
    if morceaux:
        lignes.append(" · ".join(morceaux))
    versions = versions_odoo(racine)
    for odoo, python, active in versions:
        ligne = f"Odoo {odoo}"
        if python:
            ligne += f" · Python {python}"
        if active and len(versions) > 1:
            ligne += f"  {t('(active)')}"
        lignes.append(ligne)
    return lignes


def chemin_hooks_du_depot(racine, chemin, dossier=CHEMIN_HOOKS_GIT):
    """Vrai si `chemin`, la valeur de core.hooksPath, désigne le dossier
    `dossier` (script/git/hooks par défaut) du dépôt `racine`. Un chemin
    relatif se lit depuis la racine, comme git le lit pour un dépôt non nu ;
    un chemin absolu vers le même dossier, qu'écrit par exemple une
    installation par un chemin complet, est le même réglage. Un « ~ » en tête
    se développe comme git le fait, alors que `git config --get` le rend tel
    quel."""
    chemin = os.path.expanduser(chemin)
    return os.path.realpath(os.path.join(racine, chemin)) == os.path.realpath(
        os.path.join(racine, dossier)
    )


def _hooks_du_dossier(absolu):
    """Les fichiers ordinaires du dossier `absolu`, triés : les hooks d'un
    dépôt qui ne les énumère pas. [] si le dossier est illisible."""
    try:
        noms = os.listdir(absolu)
    except OSError:
        return []
    return sorted(nom for nom in noms if os.path.isfile(os.path.join(absolu, nom)))


def _ligne_hooks(depot, dossier, hooks, phrases):
    """L'état des hooks du dépôt git `depot`, une ligne avec son icône.

    `dossier` est le dossier des hooks relatif à `depot`, `hooks` les noms
    qui doivent y être exécutables (None : chacun de ses fichiers).
    `phrases` donne, traduits, les libellés « manquants », « pointent
    ailleurs : », « non exécutables : » et « installés »."""
    manquants, ailleurs, non_executables, installes = phrases
    chemin = _git(depot, "config", "--get", "core.hooksPath")
    if not chemin:
        return f"{ALERTE} {manquants}"
    if not chemin_hooks_du_depot(depot, chemin, dossier):
        return f"{ALERTE} {ailleurs}{chemin}"
    absolu = os.path.join(depot, dossier)
    if hooks is None:
        hooks = _hooks_du_dossier(absolu)
    inertes = [
        hook for hook in hooks if not os.access(os.path.join(absolu, hook), os.X_OK)
    ]
    if inertes:
        return f"{ALERTE} {non_executables}{', '.join(inertes)}"
    return f"{OK} {installes}"


def ligne_hooks_git(racine):
    """L'état des hooks git du checkout, une ligne avec son icône.

    Les hooks ne tournent que si core.hooksPath pointe sur le dossier du
    dépôt ET si chaque hook porte le bit d'exécution : git saute sans rien
    dire un hook qui ne l'a pas. "" hors d'un checkout git, où la question ne
    se pose pas.
    """
    if _git(racine, "rev-parse", "--git-dir") is None:
        return ""
    return _ligne_hooks(
        racine,
        CHEMIN_HOOKS_GIT,
        HOOKS_GIT,
        (
            t("Git hooks missing"),
            t("Git hooks point elsewhere: "),
            t("Git hooks not executable: "),
            t("Git hooks installed"),
        ),
    )


def depot_app_mobile(racine):
    """Le dépôt de l'application mobile sous `racine` quand sa branche
    extraite porte des hooks (CHEMIN_HOOKS_MOBILE), sinon None.

    Le dossier doit être la racine de son propre dépôt git : un dossier
    APP_MOBILE qui n'en est pas un appartient au dépôt d'ERPLibre, et
    « git -C » y lirait et y écrirait la configuration d'ERPLibre."""
    app = os.path.join(racine, APP_MOBILE)
    if not os.path.isdir(os.path.join(app, CHEMIN_HOOKS_MOBILE)):
        return None
    haut = _git(app, "rev-parse", "--show-toplevel")
    if not haut or os.path.realpath(haut) != os.path.realpath(app):
        return None
    return app


def ligne_hooks_mobile(racine):
    """L'état des hooks git de l'application mobile, une ligne avec son
    icône, lue dans le dépôt de l'application et non dans celui d'ERPLibre.

    Chaque fichier de CHEMIN_HOOKS_MOBILE est un hook qui doit porter le bit
    d'exécution. "" quand l'application est absente ou que sa branche
    extraite n'a pas de hooks : la question ne se pose pas."""
    app = depot_app_mobile(racine)
    if app is None:
        return ""
    return _ligne_hooks(
        app,
        CHEMIN_HOOKS_MOBILE,
        None,
        (
            t("Mobile app git hooks missing"),
            t("Mobile app git hooks point elsewhere: "),
            t("Mobile app git hooks not executable: "),
            t("Mobile app git hooks installed"),
        ),
    )


def _poser_hooks(racine, sous_depot, dossier, hooks, etat, noter):
    """Pose les hooks du dépôt `sous_depot` (relatif à `racine`, "" pour
    la racine elle-même) : le bit d'exécution de chaque hook de `dossier`
    (`hooks`, ou chacun de ses fichiers si None), puis core.hooksPath. Rend
    (réussi, [lignes à afficher]) ; réussi veut dire que `etat(racine)`
    commence ensuite par OK, sinon la dernière ligne dit pourquoi.

    core.hooksPath s'écrit par « git -C <dépôt> » : depuis un dépôt imbriqué,
    git l'écrirait dans ce dépôt-là. `noter(commande)` reçoit chaque
    commande avant qu'elle tourne, ses chemins relatifs à `racine`."""
    noter = noter or (lambda commande: None)
    depot = os.path.join(racine, sous_depot) if sous_depot else racine
    absolu = os.path.join(depot, dossier)
    if not os.path.isdir(absolu):
        return False, [f"{t('Hooks directory is missing: ')}{absolu}"]
    if hooks is None:
        hooks = _hooks_du_dossier(absolu)
    lignes = []
    for hook in hooks:
        chemin = os.path.join(absolu, hook)
        if os.path.isfile(chemin) and not os.access(chemin, os.X_OK):
            noter(f"chmod +x {os.path.join(sous_depot, dossier, hook)}")
            os.chmod(chemin, os.stat(chemin).st_mode | 0o111)
            lignes.append(f"{t('Execution bit added: ')}{hook}")
    noter(f"git -C {depot} config core.hooksPath {dossier}")
    if _git(depot, "config", "core.hooksPath", dossier) is None:
        return False, lignes + [f"{t('Error installing hooks: ')}git config"]
    ligne = etat(racine)
    if not ligne.startswith(OK):
        return False, lignes + [ligne]
    return True, lignes


def installer_hooks_git(racine, noter=None):
    """Pose les hooks du dépôt dans le checkout `racine`. Rend (réussi,
    [lignes à afficher]).

    Le bit d'exécution fait partie de l'installation : git saute sans rien
    dire un hook qui ne l'a pas. core.hooksPath s'écrit par « git -C
    racine » : lancé depuis un dépôt imbriqué (odoo18.0/addons/…), git
    l'écrirait dans ce dépôt-là et la racine resterait sans garde-fou. Une
    valeur qui pointait ailleurs est remplacée : c'est à l'appelant de
    demander avant. `noter(commande)` reçoit chaque commande avant qu'elle
    tourne. Réussi veut dire que ligne_hooks_git dit ensuite les hooks
    installés ; sinon la dernière ligne dit pourquoi."""
    return _poser_hooks(racine, "", CHEMIN_HOOKS_GIT, HOOKS_GIT, ligne_hooks_git, noter)


def installer_hooks_mobile(racine, noter=None):
    """Pose les hooks de l'application mobile dans SON dépôt : le bit
    d'exécution de chaque fichier de CHEMIN_HOOKS_MOBILE, puis
    « git -C <application> config core.hooksPath .githooks », qui n'écrit
    rien dans la configuration d'ERPLibre. Une valeur qui pointait ailleurs
    est remplacée : c'est à l'appelant de demander avant. Rend (réussi,
    [lignes à afficher]), comme installer_hooks_git."""
    if depot_app_mobile(racine) is None:
        absolu = os.path.join(racine, APP_MOBILE, CHEMIN_HOOKS_MOBILE)
        return False, [f"{t('Hooks directory is missing: ')}{absolu}"]
    return _poser_hooks(
        racine, APP_MOBILE, CHEMIN_HOOKS_MOBILE, None, ligne_hooks_mobile, noter
    )


def _paquets_du_lock(app):
    """Les paquets que le package-lock.json de `app` installe au premier
    niveau de node_modules, [(nom, version)] dans l'ordre du verrou ; la
    version est None pour une entrée qui n'en porte pas (un lien).

    Un paquet marqué "optional" est écarté : npm ne l'installe que sur la
    plateforme qu'il vise. None quand package.json ou le verrou manque, ou
    que le verrou ne porte pas de table "packages" (lockfileVersion 1)."""
    if not os.path.isfile(os.path.join(app, PACKAGE_JSON)):
        return None
    try:
        with open(os.path.join(app, LOCK_NPM), encoding="utf-8") as fichier:
            paquets = json.load(fichier).get("packages")
    except (OSError, ValueError, AttributeError):
        return None
    if not isinstance(paquets, dict):
        return None
    prefixe = NODE_MODULES + "/"
    retenus = []
    for cle, entree in paquets.items():
        if not cle.startswith(prefixe) or f"/{prefixe}" in cle:
            continue
        if not isinstance(entree, dict) or entree.get("optional") is True:
            continue
        retenus.append((cle[len(prefixe) :], entree.get("version")))
    return retenus


def _version_installee(node_modules, nom):
    """La version du paquet `nom` installé dans `node_modules`, lue dans
    son package.json ; None quand il manque ou ne se lit pas."""
    chemin = os.path.join(node_modules, nom, PACKAGE_JSON)
    try:
        with open(chemin, encoding="utf-8") as fichier:
            version = json.load(fichier).get("version")
    except (OSError, ValueError, AttributeError):
        return None
    return version if isinstance(version, str) else None


def ligne_deps_mobile(racine):
    """L'état des dépendances npm de l'application mobile face à son
    package-lock.json, une ligne avec son icône.

    Une alerte quand node_modules manque, ou qu'un paquet que le verrou
    installe au premier niveau (_paquets_du_lock) y manque ou porte une
    autre version ; elle nomme les PAQUETS_NOMMES premiers écarts et leur
    nombre. Un npm install lancé sur une autre branche de l'application
    retire les paquets que seul le verrou de la branche extraite demande.
    Rien que des lectures de fichiers, sans processus npm : une lecture par
    paquet retenu. "" quand l'application, son package.json ou son verrou
    est absent : la question ne se pose pas."""
    app = os.path.join(racine, APP_MOBILE)
    paquets = _paquets_du_lock(app)
    if paquets is None:
        return ""
    node_modules = os.path.join(app, NODE_MODULES)
    if not os.path.isdir(node_modules):
        return f"{ALERTE} {t('Mobile app npm dependencies not installed: no node_modules')}"
    ecarts = []
    for nom, verrouillee in paquets:
        installee = _version_installee(node_modules, nom)
        if installee is None:
            ecarts.append(t("{name} missing").format(name=nom))
        elif verrouillee and installee != verrouillee:
            ecarts.append(
                t("{name} {installed} instead of {locked}").format(
                    name=nom, installed=installee, locked=verrouillee
                )
            )
    if not ecarts:
        return f"{OK} {t('Mobile app npm dependencies match the lock')}"
    noms = ", ".join(ecarts[:PAQUETS_NOMMES])
    if len(ecarts) > PAQUETS_NOMMES:
        noms += ", …"
    message = t(
        "Mobile app npm dependencies differ from the lock ({count}): {packages}"
    )
    return f"{ALERTE} {message.format(count=len(ecarts), packages=noms)}"


def bilan(racine):
    """Les lignes du bilan d'ouverture, dans l'ordre d'affichage. Une
    alerte des hooks nomme la résolution du bilan de santé, qui les
    installe d'un choix, que le chemin soit absent, autre ou inerte ; une
    alerte des dépendances npm de l'application, celle qui les réinstalle
    depuis le verrou."""
    resolutions = {
        ligne_hooks_git: t("Install the git hooks"),
        ligne_hooks_mobile: t("Install the mobile app git hooks"),
        ligne_deps_mobile: t("Install the mobile app's npm dependencies"),
    }
    lignes = []
    for verification in (
        lignes_versions,
        ligne_hooks_git,
        ligne_hooks_mobile,
        ligne_deps_mobile,
    ):
        try:
            sortie = verification(racine)
        except Exception:
            sortie = ""
        if isinstance(sortie, str):
            sortie = [sortie]
        if verification in resolutions:
            sortie = [
                f"{ligne} → {t('Healthcheck')} › {resolutions[verification]}"
                if ligne.startswith(ALERTE)
                else ligne
                for ligne in sortie
            ]
        lignes.extend(ligne for ligne in sortie if ligne)
    return lignes


def afficher(racine):
    for ligne in bilan(racine):
        print(f"   {ligne}")


def surveillance_perimee(environ=os.environ):
    """Vrai si la surveillance est installée et sa copie à régénérer, selon
    system_watch_service.installe et perimee, les définitions du menu, du
    Bilan de santé et du Diagnostic, lues dans les fichiers sans aucune
    commande (etat_fichiers).

    Un test d'existence du fichier de la copie passe d'abord, sans aucune
    lecture : sans copie, rien n'est lu et la question ne se pose pas, même
    si des unités restent ; le Bilan de santé le signale."""
    from script.todo import system_watch_service

    if not os.path.isfile(system_watch_service.chemins(environ)["copie"]):
        return False
    etat = system_watch_service.etat_fichiers(environ)
    return system_watch_service.installe(etat) and system_watch_service.perimee(etat)


def _terminal(entree):
    try:
        return entree.isatty()
    except (AttributeError, OSError, ValueError):
        return False


def proposer_surveillance(
    regenerer,
    environ=os.environ,
    entree=None,
    demander=None,
    sortie=print,
):
    """La ligne du bilan d'ouverture d'une surveillance périmée, puis la
    question « Régénérer la surveillance ? », non par défaut. Rend vrai si
    `regenerer()` (la régénération du menu Système, qui montre son plan et
    pose sa propre question) a tourné jusqu'au bout.

    La question n'est posée que si `entree` est un terminal et que
    ERPLIBRE_AUTO_EXECUTE n'est pas posée ; la ligne s'affiche dans tous
    les cas. Une surveillance à jour ou absente n'affiche rien. Rien ne
    lève : une lecture ou une régénération qui échoue n'empêche jamais le
    menu de s'ouvrir, et Ctrl-C pendant la lecture, les sondes de la
    régénération ou la question vaut « non », après une ligne vide.
    `entree` vaut sys.stdin et `demander` input, lus à l'appel."""
    try:
        if not surveillance_perimee(environ):
            return False
    except KeyboardInterrupt:
        sortie("")
        return False
    except Exception:
        return False
    sortie(
        f"   {ALERTE} {t('Background watch out of date')}"
        f" → {t('Healthcheck')} › {t('Regenerate the watch')}"
    )
    entree = sys.stdin if entree is None else entree
    if environ.get(auto_ask.ENV_ENABLED) or not _terminal(entree):
        return False
    try:
        reponse = (demander or input)(f"💬 {t('Regenerate the watch? (y/N): ')}")
    except (EOFError, KeyboardInterrupt):
        sortie("")
        return False
    if reponse.strip().lower() not in ("y", "yes", "o", "oui"):
        return False
    try:
        return bool(regenerer())
    except KeyboardInterrupt:
        sortie("")
        return False
    except Exception as exc:
        sortie(f"   {ALERTE} {type(exc).__name__}: {exc}")
        return False
