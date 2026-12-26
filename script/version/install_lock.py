#!/usr/bin/env python3
# © 2026 TechnoLibre (http://www.technolibre.ca)
# License AGPL-3.0 or later (http://www.gnu.org/licenses/agpl)
"""Le verrou d'installation d'un checkout et la preuve d'un venv utilisable.

Le prennent : update_env_version.py, le « poetry install » de
repo_pull.py, l'installation des versions de Python du menu TODO et
install_locally.sh — les chemins qui écrivent dans le venv ou inscrivent
une version « installée ». install_locally.sh, qui est du shell, passe par
la commande « exec » de ce fichier (voir _main) : lancé seul, par une
cible make ou par la mise à jour Poetry du menu TODO, il attend lui aussi
une autre installation. Seule la bibliothèque standard sert, et aucun
import de paquet : update_env_version.py et install_locally.sh le lancent
avec le Python du système.

L'attente est bornée par EL_INSTALL_LOCK_TIMEOUT, en secondes (voir
lock_timeout) ; passé ce délai, take_install_lock lève InstallLockTimeout
plutôt que d'attendre un détenteur figé.

Un processus lancé sous le verrou le reçoit par héritage : le numéro du
descripteur est dans EL_INSTALL_LOCK_FD, et take_install_lock le reprend
au lieu d'ouvrir le fichier une seconde fois. flock porte sur la
description de fichier ouverte : la reprendre réussit tout de suite, là où
une nouvelle ouverture du même chemin attendrait le parent, qui attend
lui-même cet enfant.
"""

import contextlib
import logging
import math
import os
import subprocess
import sys
import time

_logger = logging.getLogger(__name__)

# Le verrou d'installation du checkout, à sa racine. Son contenu est le PID
# du processus qui le tient, lu par celui qui attend pour le nommer.
INSTALL_LOCK_FILE = ".erplibre-install.lock"
# Variable d'environnement qui porte, pour les commandes lancées, le numéro
# du descripteur hérité qui tient le verrou.
INSTALL_LOCK_FD_ENV = "EL_INSTALL_LOCK_FD"
# Le PID du processus que la commande « exec » remplace par sa commande :
# exec garde le PID, si bien qu'un script qui y lit son propre $$ sait qu'il
# tourne déjà sous le verrou et ne se relance pas (voir install_locally.sh).
INSTALL_LOCK_PID_ENV = "EL_INSTALL_LOCK_PID"
# Délai d'attente du verrou, en secondes ; 0 : sans limite.
INSTALL_LOCK_TIMEOUT_ENV = "EL_INSTALL_LOCK_TIMEOUT"
# Quatre heures : une installation complète dépasse l'heure sur les
# architectures lentes, et celle qui attend ne doit pas renoncer avant elle.
DEFAULT_TIMEOUT = 14400
# Pas de la scrutation du verrou, et intervalle des messages d'attente.
POLL_INTERVAL = 1.0
PROGRESS_INTERVAL = 120


class InstallLockError(Exception):
    """Le verrou ne peut être pris : délai d'attente invalide ou écoulé.
    Le message s'adresse à l'utilisateur, sans trace d'appel."""


class InstallLockTimeout(InstallLockError):
    """Le verrou est resté pris au-delà du délai d'attente."""


def lock_timeout(timeout=None):
    """Le délai d'attente du verrou en secondes, math.inf pour aucune
    limite. `timeout` None lit EL_INSTALL_LOCK_TIMEOUT : absente ou vide,
    DEFAULT_TIMEOUT ; « 0 », sans limite. Un `timeout` donné est rendu tel
    quel, 0 compris, qui ne fait qu'essayer une fois. Lève InstallLockError
    sur une valeur qui n'est pas un nombre positif ou nul."""
    if timeout is not None:
        return timeout
    valeur = os.environ.get(INSTALL_LOCK_TIMEOUT_ENV, "").strip()
    if not valeur:
        return DEFAULT_TIMEOUT
    try:
        secondes = float(valeur)
    except ValueError:
        secondes = -1
    if not secondes >= 0:
        raise InstallLockError(
            f"Invalid {INSTALL_LOCK_TIMEOUT_ENV}={valeur!r}: expected a number"
            f" of seconds, 0 for no limit."
        )
    return math.inf if secondes == 0 else secondes


def _ligne_de_commande(pid):
    """La ligne de commande du processus `pid` : /proc sous Linux, sinon
    « ps » (macOS, BSD), sinon "" ."""
    try:
        with open(f"/proc/{pid}/cmdline", "rb") as f:
            brut = f.read()
        return brut.replace(b"\0", b" ").decode(errors="replace").strip()
    except OSError:
        pass
    try:
        fini = subprocess.run(
            ["ps", "-o", "command=", "-p", str(pid)],
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
            timeout=5,
        )
    except (OSError, subprocess.SubprocessError):
        return ""
    return fini.stdout.decode(errors="replace").strip()


def _detenteur(fh):
    """Décrit le détenteur du verrou ouvert en `fh` d'après le PID qu'il y
    a inscrit. Un PID qui ne vit plus alors que le verrou est pris désigne
    un détenteur mort dont une commande lancée a hérité du descripteur :
    c'est elle qui tient le verrou, et la description le dit."""
    fh.seek(0)
    lu = fh.read().strip()
    if not lu.isdigit():
        return "an unknown process"
    pid = int(lu)
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return f"a command launched by pid {pid}, which has ended"
    except OSError:
        pass
    commande = _ligne_de_commande(pid)
    return f"pid {pid}" + (f" ({commande})" if commande else "")


def _attendre(fh, path, timeout):
    """Attend le verrou exclusif sur `fh` en scrutant flock sans blocage,
    au plus `timeout` secondes (math.inf : sans limite) ; une attente qui
    dépasse PROGRESS_INTERVAL est rappelée à ce rythme. Lève
    InstallLockTimeout, qui nomme le détenteur, à l'échéance ; une OSError
    de flock remonte. La scrutation, plutôt qu'un signal, laisse libres
    les gestionnaires de signaux de l'appelant."""
    import fcntl

    debut = time.monotonic()
    rappel = debut + PROGRESS_INTERVAL
    while True:
        try:
            fcntl.flock(fh.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
            return
        except BlockingIOError:
            pass
        maintenant = time.monotonic()
        ecoule = maintenant - debut
        if ecoule >= timeout:
            raise InstallLockTimeout(
                f"Install lock {path} still held by {_detenteur(fh)} after"
                f" {int(ecoule)}s of waiting. Set {INSTALL_LOCK_TIMEOUT_ENV}"
                f" to wait longer, in seconds (0: no limit)."
            )
        if maintenant >= rappel:
            rappel = maintenant + PROGRESS_INTERVAL
            _logger.warning(
                f"Still waiting for the install lock {path}, held by"
                f" {_detenteur(fh)} ({int(ecoule)}s)."
            )
        time.sleep(max(0.0, min(POLL_INTERVAL, timeout - ecoule)))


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


def take_install_lock(path=INSTALL_LOCK_FILE, timeout=None):
    """Prend le verrou d'installation du checkout et rend le fichier ouvert
    qui le tient ; le verrou dure tant que ce fichier reste ouvert. Rend
    None, sans verrou, quand fcntl manque ou que le système de fichiers
    refuse flock.

    L'attente dure au plus `timeout` secondes, par défaut celui de
    EL_INSTALL_LOCK_TIMEOUT (lock_timeout) ; au-delà, InstallLockTimeout
    nomme le détenteur. Un délai invalide lève InstallLockError avant toute
    attente.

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
    delai = lock_timeout(timeout)
    try:
        import fcntl
    except ImportError:
        return None
    herite = inherited_lock_fd(path)
    try:
        if herite is not None:
            fh = os.fdopen(os.dup(herite), "a+")
        else:
            # « a+ » : ouvrir ne vide pas le fichier, le PID du détenteur
            # reste lisible pour qui attend.
            fh = open(path, "a+")
    except OSError as e:
        # Fichier d'un autre compte, en lecture seule, racine non inscriptible
        # : comme un flock refusé, l'installation continue sans verrou.
        _logger.warning(f"Lock {path} unavailable ({e}): no install lock.")
        return None
    try:
        try:
            fcntl.flock(fh.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
            libre = True
        except BlockingIOError:
            libre = False
        # Hors du « except » : une interruption de l'attente ne traîne pas
        # le BlockingIOError en contexte de sa trace.
        if not libre:
            limite = "no limit" if delai == math.inf else f"at most {int(delai)}s"
            _logger.warning(
                f"Another installation is running in this checkout"
                f" ({_detenteur(fh)}, or a command it launched, lock {path}):"
                f" waiting for it to end ({limite})."
            )
            _attendre(fh, path, delai)
    except OSError as e:
        _logger.warning(f"Lock {path} unavailable ({e}): no install lock.")
        fh.close()
        return None
    except BaseException:
        fh.close()
        raise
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
def install_lock(path=INSTALL_LOCK_FILE, timeout=None):
    """take_install_lock pour la durée du bloc, relâché à sa sortie, même
    sur une exception. Rend le fichier qui tient le verrou, ou None ; lève
    InstallLockError, avant le bloc, quand le verrou n'est pas obtenu."""
    fh = take_install_lock(path, timeout)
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


def _main(argv):
    """« install_lock.py exec [--] COMMANDE ARGS... » : prend le verrou du
    checkout courant puis devient COMMANDE par execvp, qui garde le PID et
    les descripteurs hérités. Le verrou vit donc autant que la commande et
    ses enfants, sans processus qui l'attende. EL_INSTALL_LOCK_PID reçoit
    ce PID, que la commande reconnaît pour le sien.

    Sans verrou possible (fcntl absent, fichier du verrou impossible à
    ouvrir, flock refusé), la commande tourne quand même, après un
    avertissement : une installation ne se bloque pas faute de verrou. Un
    délai invalide ou écoulé sort en 1 sans la lancer ; une attente
    interrompue par Ctrl-C, en 130 ; une commande introuvable, en 127 ; un
    usage incorrect, en 2."""
    if argv[:1] != ["exec"]:
        print("usage: install_lock.py exec [--] COMMAND [ARGS...]", file=sys.stderr)
        return 2
    commande = argv[1:]
    if commande[:1] == ["--"]:
        commande = commande[1:]
    if not commande:
        print("usage: install_lock.py exec [--] COMMAND [ARGS...]", file=sys.stderr)
        return 2
    logging.basicConfig(level=logging.INFO, format="%(levelname)s: %(message)s")
    try:
        verrou = take_install_lock()  # noqa: F841 (tenu jusqu'à execvp)
    except InstallLockError as e:
        print(f"ERROR: {e}", file=sys.stderr)
        return 1
    except KeyboardInterrupt:
        print("Interrupted while waiting for the install lock.", file=sys.stderr)
        return 130
    except OSError as e:
        # Dernier recours : take_install_lock rend déjà None sur les OSError
        # qu'il connaît.
        print(f"WARNING: no install lock ({e}).", file=sys.stderr)
    # Le fichier rendu reste ouvert jusqu'à execvp : un verrou pris ici a
    # son descripteur hérité par la commande, un verrou repris garde celui
    # qu'il a reçu ; le duplicata se ferme à l'exec.
    os.environ[INSTALL_LOCK_PID_ENV] = str(os.getpid())
    sys.stdout.flush()
    sys.stderr.flush()
    try:
        os.execvp(commande[0], commande)
    except OSError as e:
        print(f"ERROR: cannot run {commande[0]}: {e}", file=sys.stderr)
        return 127


if __name__ == "__main__":
    sys.exit(_main(sys.argv[1:]))
