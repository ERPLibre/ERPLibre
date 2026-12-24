#!/usr/bin/env python3
# © 2026 TechnoLibre (http://www.technolibre.ca)
# License AGPL-3.0 or later (http://www.gnu.org/licenses/agpl)
"""Le verrou d'installation d'un checkout et la preuve d'un venv utilisable.

Le prennent : update_env_version.py, le « poetry install » de
repo_pull.py et l'installation des versions de Python du menu TODO — les
chemins qui inscrivent une version « installée » ou y mènent. Un
install_locally.sh lancé seul, par une cible make ou par la mise à jour
Poetry du menu TODO, écrit dans le venv sans le prendre. Seule la
bibliothèque standard sert : update_env_version.py tourne avec le Python
du système.

Un processus lancé sous le verrou le reçoit par héritage : le numéro du
descripteur est dans EL_INSTALL_LOCK_FD, et take_install_lock le reprend
au lieu d'ouvrir le fichier une seconde fois. flock porte sur la
description de fichier ouverte : la reprendre réussit tout de suite, là où
une nouvelle ouverture du même chemin attendrait le parent, qui attend
lui-même cet enfant.
"""

import contextlib
import logging
import os
import subprocess

_logger = logging.getLogger(__name__)

# Le verrou d'installation du checkout, à sa racine. Son contenu est le PID
# du processus qui le tient, lu par celui qui attend pour le nommer.
INSTALL_LOCK_FILE = ".erplibre-install.lock"
# Variable d'environnement qui porte, pour les commandes lancées, le numéro
# du descripteur hérité qui tient le verrou.
INSTALL_LOCK_FD_ENV = "EL_INSTALL_LOCK_FD"


def inherited_lock_fd(path=INSTALL_LOCK_FILE):
    """Le descripteur que nomme EL_INSTALL_LOCK_FD quand il est ouvert sur
    le fichier `path` lui-même, sinon None.

    La variable survit à la fermeture du descripteur : un Popen ferme par
    défaut ce qu'il ne transmet pas, et le git daemon du manifeste ferme le
    sien. Le numéro peut alors désigner un autre fichier, ou rien ; seule
    la comparaison du périphérique et de l'inode dit qu'il s'agit du
    verrou."""
    valeur = os.environ.get(INSTALL_LOCK_FD_ENV, "")
    if not valeur.isdigit():
        return None
    fd = int(valeur)
    try:
        ouvert = os.fstat(fd)
        fichier = os.stat(path)
    except OSError:
        return None
    if (ouvert.st_dev, ouvert.st_ino) != (fichier.st_dev, fichier.st_ino):
        return None
    return fd


def take_install_lock(path=INSTALL_LOCK_FILE):
    """Prend le verrou d'installation du checkout et rend le fichier ouvert
    qui le tient ; le verrou dure tant que ce fichier reste ouvert. Rend
    None, sans verrou, quand fcntl manque ou que le système de fichiers
    refuse flock.

    Deux installations dans un même checkout écrivent dans le même venv et
    le même état : sans verrou, l'une inscrit « installé » par-dessus
    l'échec de l'autre, ou décide d'après un état que l'autre est en train
    de changer. Un verrou déjà pris fait attendre, et le dit : la suite
    valide alors l'environnement tel que l'autre l'a laissé.

    Le descripteur est hérité par les commandes que lance le détenteur, et
    son numéro exporté dans EL_INSTALL_LOCK_FD : le verrou dure tant que
    l'une d'elles l'a ouvert. Un script tué pendant « poetry install » ne
    libère donc pas le checkout tant que poetry écrit encore dans le venv.
    Une commande qui reste en arrière-plan au-delà de l'installation (un
    git daemon) ferme ce descripteur, sans quoi elle tiendrait le verrou
    pour toujours.

    Une commande qui a hérité du descripteur (inherited_lock_fd) le prend
    sur sa copie : flock sur la même description réussit sans attendre, et
    le fichier rendu en est un duplicata, que release_install_lock ferme
    sans libérer le détenteur. Le PID inscrit reste celui du détenteur, et
    la variable garde le numéro hérité pour les commandes suivantes."""
    try:
        import fcntl
    except ImportError:
        return None
    herite = inherited_lock_fd(path)
    if herite is not None:
        fh = os.fdopen(os.dup(herite), "a+")
    else:
        # « a+ » : ouvrir ne vide pas le fichier, le PID du détenteur reste
        # lisible pour qui attend.
        fh = open(path, "a+")
    try:
        try:
            fcntl.flock(fh.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            fh.seek(0)
            detenteur = fh.read().strip() or "?"
            _logger.warning(
                f"Another installation is running in this checkout"
                f" (pid {detenteur} or a command it launched, lock {path}):"
                f" waiting for it to end."
            )
            fcntl.flock(fh.fileno(), fcntl.LOCK_EX)
    except OSError as e:
        _logger.warning(f"Lock {path} unavailable ({e}): no install lock.")
        fh.close()
        return None
    if herite is not None:
        return fh
    fh.seek(0)
    fh.truncate()
    fh.write(f"{os.getpid()}\n")
    fh.flush()
    os.set_inheritable(fh.fileno(), True)
    os.environ[INSTALL_LOCK_FD_ENV] = str(fh.fileno())
    return fh


def release_install_lock(fh):
    """Ferme le verrou `fh` rendu par take_install_lock ; sans effet sur
    None. Le verrou n'est libre qu'une fois fermé aussi par les commandes
    lancées qui l'ont hérité et vivent encore. Un second appel est sans
    effet."""
    if fh is None or fh.closed:
        return
    if os.environ.get(INSTALL_LOCK_FD_ENV) == str(fh.fileno()):
        del os.environ[INSTALL_LOCK_FD_ENV]
    fh.close()


@contextlib.contextmanager
def install_lock(path=INSTALL_LOCK_FILE):
    """take_install_lock pour la durée du bloc, relâché à sa sortie, même
    sur une exception. Rend le fichier qui tient le verrou, ou None."""
    fh = take_install_lock(path)
    try:
        yield fh
    finally:
        release_install_lock(fh)


def lock_fds(path=INSTALL_LOCK_FILE):
    """Les descripteurs à transmettre à une commande lancée par Popen pour
    qu'elle reste sous le verrou : celui que nomme EL_INSTALL_LOCK_FD
    quand il est ouvert sur le verrou, sinon aucun. Popen ferme par défaut
    tout descripteur absent de « pass_fds » : sans lui, une commande qui
    prend le verrou attendrait le processus qui l'a lancée."""
    fd = inherited_lock_fd(path)
    return () if fd is None else (fd,)


def venv_imports_odoo(venv, timeout=600):
    """Vrai si l'interpréteur du venv `venv` importe le paquet odoo.

    `import odoo` charge les dépendances qu'Odoo exige au démarrage
    (werkzeug, lxml, psycopg2…) : c'est la preuve qu'un venv est utilisable,
    là où sa seule présence ne prouve rien — un « poetry install » arrêté en
    route laisse un venv, son Poetry et ses sources. Le paquet odoo y est
    visible par le lien que install_locally.sh pose dans site-packages.

    « -I » écarte PYTHONPATH et le dossier courant : seul le venv répond.
    La dernière ligne d'erreur de l'import est journalisée."""
    python = os.path.join(venv, "bin", "python")
    if not os.access(python, os.X_OK):
        _logger.info(f"Missing interpreter '{python}'.")
        return False
    try:
        fini = subprocess.run(
            [python, "-I", "-c", "import odoo"],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.PIPE,
            timeout=timeout,
        )
    except (OSError, subprocess.TimeoutExpired) as e:
        _logger.info(f"'{python}' cannot import odoo: {e}")
        return False
    if fini.returncode != 0:
        lignes = fini.stderr.decode(errors="replace").strip().splitlines()
        _logger.info(
            f"'{python}' cannot import odoo: {lignes[-1] if lignes else fini.returncode}"
        )
        return False
    return True
