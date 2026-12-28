#!/usr/bin/env python3
# © 2026 TechnoLibre (http://www.technolibre.ca)
# License AGPL-3.0 or later (http://www.gnu.org/licenses/agpl)
"""Verrou d'installation et preuve d'un venv utilisable (install_lock.py),
et les chemins qui s'en servent : update_env_version.py et le « poetry
install » de repo_pull.py. Le menu TODO des versions de Python est éprouvé
dans test_poetry_venv_drift.py.

Deux installations dans un même checkout s'excluent par un flock, qu'une
commande lancée sous le verrou reprend sans attendre ; l'état « installé »
ne s'écrit, et « Nothing to do » ne se répond, que sur un venv qui importe
odoo. Les interpréteurs des venvs sont des scripts bouchons, les
détenteurs du verrou de vrais processus : aucun ne dure plus de quelques
secondes.
"""

import errno
import fcntl
import os
import shlex
import shutil
import signal
import subprocess
import sys
import tempfile
import textwrap
import time
import unittest
from unittest.mock import patch

from script.version import install_lock
from script.version import update_env_version as uev
from script.version.update_env_version import (
    Update,
    release_install_lock,
    take_install_lock,
    venv_imports_odoo,
)

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
VENV = ".venv.odoo18.0_python3.12.16"

# Un processus qui prend le verrou, le dit sur sa sortie, puis le garde
# `argv[2]` secondes. `argv[3]`, s'il est donné, est une commande lancée par
# os.system avant l'annonce, qui hérite du verrou.
DETENTEUR = textwrap.dedent(
    """
    import os, sys, time
    sys.path.insert(0, {root!r})
    from script.version.update_env_version import take_install_lock
    fh = take_install_lock(sys.argv[1])
    if len(sys.argv) > 3:
        os.system(sys.argv[3])
    print("pris", flush=True)
    time.sleep(float(sys.argv[2]))
    """
).format(root=ROOT)


def _verrou_libre():
    """Vrai si personne ne tient le verrou du dossier courant."""
    with open(uev.INSTALL_LOCK_FILE) as f:
        try:
            fcntl.flock(f.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            return False
    return True


def _pid_lu(chemin):
    with open(chemin) as f:
        return int(f.read())


def _attendre_fin(pid, delai=10):
    fin = time.monotonic() + delai
    while os.path.exists(f"/proc/{pid}") and time.monotonic() < fin:
        time.sleep(0.05)


class _DansUnDossier(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.tmp, ignore_errors=True)
        cwd = os.getcwd()
        os.chdir(self.tmp)
        self.addCleanup(os.chdir, cwd)

    def detenteur(self, duree, commande=None):
        """Lance un détenteur du verrou et attend qu'il le tienne."""
        args = [sys.executable, "-c", DETENTEUR, uev.INSTALL_LOCK_FILE, str(duree)]
        if commande:
            args.append(commande)
        proc = subprocess.Popen(args, stdout=subprocess.PIPE, text=True)
        self.addCleanup(proc.wait)
        self.addCleanup(proc.kill)
        self.assertEqual(proc.stdout.readline().strip(), "pris")
        return proc


class TestInstallLock(_DansUnDossier):
    def setUp(self):
        super().setUp()
        # take_install_lock exporte le descripteur dans l'environnement de ce
        # processus : chaque test le rend tel qu'il l'a trouvé.
        p = patch.dict(os.environ)
        p.start()
        self.addCleanup(p.stop)

    def test_the_holder_writes_its_pid(self):
        fh = take_install_lock()
        self.addCleanup(fh.close)
        with open(uev.INSTALL_LOCK_FILE) as f:
            self.assertEqual(f.read().strip(), str(os.getpid()))

    def test_the_descriptor_is_exported_and_inheritable(self):
        fh = take_install_lock()
        self.addCleanup(release_install_lock, fh)
        self.assertEqual(os.environ[uev.INSTALL_LOCK_FD_ENV], str(fh.fileno()))
        self.assertTrue(os.get_inheritable(fh.fileno()))
        release_install_lock(fh)
        self.assertNotIn(uev.INSTALL_LOCK_FD_ENV, os.environ)
        self.assertTrue(_verrou_libre())

    def test_a_second_installation_waits_and_names_the_holder(self):
        """L'installation qui arrive pendant une autre attend sa fin, puis
        prend le verrou : jamais deux à la fois dans le checkout."""
        proc = self.detenteur(1.5)
        debut = time.monotonic()
        with self.assertLogs(install_lock._logger, "WARNING") as journal:
            fh = take_install_lock()
        self.addCleanup(fh.close)
        self.assertGreaterEqual(time.monotonic() - debut, 1.0)
        self.assertIn(f"pid {proc.pid}", journal.output[0])

    def test_the_lock_is_free_once_closed(self):
        take_install_lock().close()
        with open(uev.INSTALL_LOCK_FILE) as f:
            fcntl.flock(f.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)

    def test_a_command_outliving_the_holder_keeps_it(self):
        """Le script qui meurt pendant l'installation ne libère pas le
        checkout tant qu'une commande qu'il a lancée écrit encore : c'est
        poetry qui continue après un kill du script."""
        proc = self.detenteur(0, "sleep 30 & echo $! > enfant.pid")
        proc.wait(timeout=10)
        enfant = _pid_lu("enfant.pid")
        self.addCleanup(_tuer, enfant)
        self.assertTrue(os.path.exists(f"/proc/{enfant}"))
        self.assertFalse(_verrou_libre())
        _tuer(enfant)
        _attendre_fin(enfant)
        self.assertTrue(_verrou_libre())

    def test_a_killed_holder_does_not_free_it_under_its_command(self):
        """kill -9 du seul script : sa commande en cours garde le verrou."""
        proc = self.detenteur(30, "sleep 30 & echo $! > enfant.pid")
        enfant = _pid_lu("enfant.pid")
        self.addCleanup(_tuer, enfant)
        proc.kill()
        proc.wait(timeout=10)
        self.assertFalse(_verrou_libre())
        _tuer(enfant)
        _attendre_fin(enfant)
        self.assertTrue(_verrou_libre())

    def test_the_git_daemon_of_the_manifest_does_not_keep_it(self):
        """Le lancement du git daemon de update_manifest_local_dev.sh ferme
        le descripteur hérité : un daemon orphelin ne bloque personne."""
        script = os.path.join(
            ROOT, "script", "manifest", "update_manifest_local_dev.sh"
        )
        with open(script) as f:
            source = f.read()
        debut = source.index('(\n  case "${EL_INSTALL_LOCK_FD}"')
        fin = source.index(") &\n", debut) + len(") &\n")
        lancement = source[debut:fin].replace(
            "exec git daemon --base-path=. --export-all --reuseaddr"
            " --informative-errors ${DAEMON_VERBOSE}",
            "exec sleep 30",
        )
        self.assertIn("exec sleep 30", lancement)
        with open("lance.sh", "w") as f:
            f.write(lancement + "echo $! > enfant.pid\n")
        proc = self.detenteur(0, "bash lance.sh")
        proc.wait(timeout=10)
        enfant = _pid_lu("enfant.pid")
        self.addCleanup(_tuer, enfant)
        self.assertTrue(os.path.exists(f"/proc/{enfant}"))
        self.assertTrue(_verrou_libre())

    def test_a_filesystem_without_flock_installs_without_lock(self):
        refus = OSError(errno.ENOLCK, "No locks available")
        with patch("fcntl.flock", side_effect=refus):
            with self.assertLogs(install_lock._logger, "WARNING"):
                self.assertIsNone(take_install_lock())


def _tuer(pid):
    try:
        os.kill(pid, signal.SIGKILL)
    except ProcessLookupError:
        pass


def _interpreteur(venv, code, message=""):
    """Un bin/python bouchon qui écrit `message` sur stderr et rend `code`."""
    os.makedirs(os.path.join(venv, "bin"), exist_ok=True)
    chemin = os.path.join(venv, "bin", "python")
    with open(chemin, "w") as f:
        f.write(f"#!/bin/sh\necho '{message}' >&2\nexit {code}\n")
    os.chmod(chemin, 0o755)


class TestVenvImportsOdoo(_DansUnDossier):
    def test_an_importable_venv(self):
        _interpreteur(VENV, 0)
        self.assertTrue(venv_imports_odoo(VENV))

    def test_a_missing_dependency_is_named(self):
        _interpreteur(VENV, 1, "ModuleNotFoundError: No module named 'werkzeug'")
        with self.assertLogs(install_lock._logger, "INFO") as journal:
            self.assertFalse(venv_imports_odoo(VENV))
        self.assertIn("werkzeug", journal.output[-1])

    def test_a_venv_without_interpreter(self):
        os.makedirs(VENV)
        self.assertFalse(venv_imports_odoo(VENV))

    def test_the_interpreter_is_isolated(self):
        """« -I » : ni PYTHONPATH ni le dossier courant ne fournissent odoo."""
        os.makedirs(os.path.join(VENV, "bin"))
        chemin = os.path.join(VENV, "bin", "python")
        with open(chemin, "w") as f:
            f.write('#!/bin/sh\necho "$@" > args.txt\n')
        os.chmod(chemin, 0o755)
        venv_imports_odoo(VENV)
        with open("args.txt") as f:
            self.assertEqual(f.read().split(), ["-I", "-c", "import", "odoo"])


class _Update(_DansUnDossier):
    def setUp(self):
        super().setUp()
        with patch("sys.argv", ["prog", "--install_dev"]):
            self.update = Update()
        self.update.new_version_python = "3.12.16"
        self.update.new_version_erplibre = "odoo18.0_python3.12.16"
        self.update.new_version_odoo = "18.0"
        self.update.new_version_poetry = "2.5.1"
        self.update.expected_venv_name = VENV
        self.update.expected_addons_name = os.path.join("odoo18.0", "addons")
        self.update.expected_odoo_name = "odoo18.0"


class TestTheSkipVerifiesTheVenv(_Update):
    """Une version marquée installée, au venv et aux sources présents, mais
    dont le venv n'importe pas odoo, se réinstalle."""

    def setUp(self):
        super().setUp()
        os.makedirs(os.path.join("odoo18.0", "addons"))
        os.makedirs(os.path.join("odoo18.0", "odoo"))
        open(os.path.join("odoo18.0", "odoo", "odoo-bin"), "w").close()
        site = os.path.join(VENV, "lib", "python3.12", "site-packages")
        os.makedirs(os.path.join(site, "poetry-2.5.1.dist-info"))
        for cible, valeur in (
            ("get_version_installed", True),
            ("local_manifest_frozen", None),
        ):
            p = patch.object(uev, cible, return_value=valeur)
            p.start()
            self.addCleanup(p.stop)
        p = patch.object(Update, "update_link_file", return_value=True)
        p.start()
        self.addCleanup(p.stop)

    def test_an_incomplete_venv_requires_install(self):
        _interpreteur(VENV, 1, "ModuleNotFoundError: No module named 'werkzeug'")
        self.assertFalse(self.update.validate_environment())

    def test_a_usable_venv_has_nothing_to_do(self):
        _interpreteur(VENV, 0)
        self.assertTrue(self.update.validate_environment())

    def test_a_switch_does_not_import(self):
        self.update.config.install_dev = False
        with patch.object(uev, "venv_imports_odoo") as importe:
            self.assertTrue(self.update.validate_environment())
        importe.assert_not_called()


class TestTheStateFollowsTheVenv(_Update):
    """L'état « installé » ne s'écrit que sur un venv qui importe odoo."""

    def installer(self, code_install, importe):
        with (
            patch.object(Update, "install_erplibre", return_value=code_install),
            patch.object(uev, "venv_imports_odoo", return_value=importe),
            patch.object(uev, "set_version_installed") as marque,
        ):
            code = self.update.update_environment()
        return code, marque

    def test_success_and_usable_venv_is_recorded(self):
        code, marque = self.installer(0, True)
        self.assertFalse(code)
        marque.assert_called_once()

    def test_success_on_an_unusable_venv_is_a_failure(self):
        code, marque = self.installer(0, False)
        self.assertTrue(code)
        marque.assert_not_called()

    def test_a_failed_install_is_not_recorded(self):
        code, marque = self.installer(256, True)
        self.assertTrue(code)
        marque.assert_not_called()


# Une commande lancée sous le verrou : elle le prend, l'écrit dans
# « enfant.ok », puis le rend. `timeout` borne l'attente : une commande qui
# attendrait son propre parent sort en 124 au lieu de figer le test.
ENFANT = (
    f"timeout 10 {shlex.quote(sys.executable)} -c "
    + shlex.quote(
        f"import sys; sys.path.insert(0, {ROOT!r})\n"
        "from script.version.install_lock import (\n"
        "    release_install_lock, take_install_lock)\n"
        "fh = take_install_lock()\n"
        "open('enfant.ok', 'w').write('repris')\n"
        "release_install_lock(fh)\n"
    )
    + "; echo $? > enfant.code"
)


class TestTheInheritedLock(_DansUnDossier):
    """Une commande lancée sous le verrou le reprend sans attendre le
    processus qui l'a lancée, et sans le libérer."""

    def setUp(self):
        super().setUp()
        p = patch.dict(os.environ)
        p.start()
        self.addCleanup(p.stop)

    def test_a_child_under_the_lock_does_not_wait_for_its_parent(self):
        debut = time.monotonic()
        proc = self.detenteur(0, ENFANT)
        proc.wait(timeout=20)
        self.assertLess(time.monotonic() - debut, 8)
        with open("enfant.code") as f:
            self.assertEqual(f.read().strip(), "0")
        with open("enfant.ok") as f:
            self.assertEqual(f.read(), "repris")

    def test_taking_it_again_keeps_the_holder(self):
        """La reprise rend un duplicata : le fermer ne libère pas le
        détenteur, et le PID inscrit reste le sien."""
        fh = take_install_lock()
        self.addCleanup(release_install_lock, fh)
        repris = take_install_lock()
        self.assertNotEqual(repris.fileno(), fh.fileno())
        release_install_lock(repris)
        self.assertEqual(os.environ[uev.INSTALL_LOCK_FD_ENV], str(fh.fileno()))
        self.assertFalse(_verrou_libre())
        release_install_lock(fh)
        self.assertTrue(_verrou_libre())

    def test_a_variable_naming_another_file_is_ignored(self):
        with open("autre", "w") as autre:
            os.environ[uev.INSTALL_LOCK_FD_ENV] = str(autre.fileno())
            self.assertIsNone(install_lock.inherited_lock_fd())
            fh = take_install_lock()
            self.addCleanup(release_install_lock, fh)
            self.assertEqual(os.environ[uev.INSTALL_LOCK_FD_ENV], str(fh.fileno()))

    def test_a_closed_descriptor_waits_for_the_holder(self):
        """La variable survit au descripteur qu'un Popen a fermé : la
        commande attend alors le détenteur, comme toute autre."""
        proc = self.detenteur(1.5)
        os.environ[uev.INSTALL_LOCK_FD_ENV] = "1000"
        debut = time.monotonic()
        with self.assertLogs(install_lock._logger, "WARNING") as journal:
            fh = take_install_lock()
        self.addCleanup(fh.close)
        self.assertGreaterEqual(time.monotonic() - debut, 1.0)
        self.assertIn(f"pid {proc.pid}", journal.output[0])

    def test_execute_hands_the_lock_to_its_command(self):
        """exec_command_live transmet le descripteur : update_env_version.py
        lancé par le menu TODO reprend le verrou du menu."""
        from script.execute.execute import Execute

        fh = take_install_lock()
        self.addCleanup(release_install_lock, fh)
        self.assertEqual(install_lock.lock_fds(), (fh.fileno(),))
        with patch("sys.stdout"):
            code = Execute().exec_command_live(
                ENFANT, source_erplibre=False, quiet=True
            )
        self.assertFalse(code)
        with open("enfant.code") as f:
            self.assertEqual(f.read().strip(), "0")
        self.assertFalse(_verrou_libre())


class TestRepoPullPoetry(_DansUnDossier):
    """Le « poetry install » de repo_pull.py tourne sous le verrou
    d'installation, et poetry le reçoit."""

    COUPLE = "odoo18.0_python3.12.16"

    def setUp(self):
        super().setUp()
        from script.git import repo_pull

        self.repo_pull = repo_pull
        p = patch.dict(os.environ)
        p.start()
        self.addCleanup(p.stop)
        with open(".erplibre-version", "w") as f:
            f.write(self.COUPLE + "\n")
        os.makedirs(os.path.join(f".venv.{self.COUPLE}", "bin"))
        open(os.path.join(f".venv.{self.COUPLE}", "bin", "poetry"), "w").close()
        self.vu = {}

    def faux_lancer(self, argv, delai, cwd, env, en_direct=False, pass_fds=()):
        """Relève ce que poetry recevrait, et si le verrou est tenu."""
        self.vu = {
            "quand": time.monotonic(),
            "libre": _verrou_libre(),
            "pass_fds": pass_fds,
            "env": env.get(uev.INSTALL_LOCK_FD_ENV),
        }
        return 0, "ok\n"

    def installer(self, echeance=None):
        with patch.object(self.repo_pull, "lancer", side_effect=self.faux_lancer):
            return self.repo_pull._installer(
                os.getcwd(), "20261224T0000", echeance=echeance
            )

    def test_poetry_waits_for_a_held_lock(self):
        self.detenteur(1.5)
        debut = time.monotonic()
        with self.assertLogs(install_lock._logger, "WARNING"):
            _charge, code = self.installer()
        self.assertEqual(code, self.repo_pull.EXIT_OK)
        self.assertGreaterEqual(self.vu["quand"] - debut, 1.0)
        self.assertFalse(self.vu["libre"])
        self.assertTrue(_verrou_libre())

    def test_a_budget_spent_waiting_does_not_start_poetry(self):
        """Le budget plus court que le délai du verrou borne l'attente :
        la passe n'attend pas la fin du détenteur pour sauter poetry."""
        proc = self.detenteur(3)
        debut = time.monotonic()
        with self.assertLogs(install_lock._logger, "WARNING"):
            charge, code = self.installer(echeance=time.monotonic() + 0.5)
        self.assertLess(time.monotonic() - debut, 2)
        self.assertEqual(code, self.repo_pull.EXIT_OK)
        self.assertEqual(self.vu, {})
        self.assertTrue(charge["saute_delai"])
        self.assertEqual(charge["error"], self.repo_pull.MOTIF_DELAI)
        proc.kill()
        proc.wait(timeout=10)
        self.assertTrue(_verrou_libre())

    def test_a_lock_timeout_shorter_than_the_budget_fails_the_step(self):
        """EL_INSTALL_LOCK_TIMEOUT écoulé avant le budget : l'étape échoue
        avec le message du verrou, ce n'est pas un budget épuisé."""
        proc = self.detenteur(3)
        os.environ[install_lock.INSTALL_LOCK_TIMEOUT_ENV] = "0.3"
        with self.assertLogs(install_lock._logger, "WARNING"):
            charge, code = self.installer(echeance=time.monotonic() + 60)
        self.assertEqual(code, self.repo_pull.EXIT_DEPS)
        self.assertEqual(self.vu, {})
        self.assertNotIn("saute_delai", charge)
        self.assertIn(f"pid {proc.pid}", charge["error"])

    def test_an_invalid_lock_timeout_fails_the_step(self):
        os.environ[install_lock.INSTALL_LOCK_TIMEOUT_ENV] = "soon"
        charge, code = self.installer()
        self.assertEqual(code, self.repo_pull.EXIT_DEPS)
        self.assertEqual(self.vu, {})
        self.assertIn(install_lock.INSTALL_LOCK_TIMEOUT_ENV, charge["error"])

    def test_a_budget_left_after_the_wait_starts_poetry(self):
        self.detenteur(0.5)
        with self.assertLogs(install_lock._logger, "WARNING"):
            charge, code = self.installer(echeance=time.monotonic() + 60)
        self.assertEqual(code, self.repo_pull.EXIT_OK)
        self.assertIn("pass_fds", self.vu)
        self.assertNotIn("saute_delai", charge)

    def test_poetry_receives_the_descriptor(self):
        self.installer()
        (fd,) = self.vu["pass_fds"]
        self.assertEqual(self.vu["env"], str(fd))
        self.assertNotIn(uev.INSTALL_LOCK_FD_ENV, os.environ)

    def test_a_pass_launched_under_the_lock_does_not_wait(self):
        fh = take_install_lock()
        self.addCleanup(release_install_lock, fh)
        debut = time.monotonic()
        _charge, code = self.installer()
        self.assertEqual(code, self.repo_pull.EXIT_OK)
        self.assertLess(self.vu["quand"] - debut, 1.0)
        self.assertEqual(self.vu["pass_fds"], (fh.fileno(),))
        self.assertFalse(_verrou_libre())


class TestApplyExtraModules(_Update):
    """--with_extra inscrit le choix des extras, et « installé » seulement
    sur un venv qui importe odoo."""

    def appliquer(self, importe):
        with (
            patch.object(uev, "venv_imports_odoo", return_value=importe),
            patch.object(uev, "set_version_installed") as installe,
            patch.object(uev, "set_version_extra") as extra,
            patch.object(uev.os, "system", return_value=0),
        ):
            self.assertEqual(self.update.apply_extra_modules(), 0)
        return installe, extra

    def test_a_usable_venv_is_recorded_with_its_extras(self):
        installe, extra = self.appliquer(True)
        installe.assert_called_once()
        self.assertTrue(installe.call_args.kwargs["extra"])
        extra.assert_not_called()

    def test_an_unusable_venv_records_only_the_extras(self):
        installe, extra = self.appliquer(False)
        installe.assert_not_called()
        extra.assert_called_once_with("18.0", True)


class TestMainTakesTheLock(_DansUnDossier):
    """main() prend le verrou avant de valider quand il modifie le
    checkout, et pas pour la simple lecture des versions."""

    def lancer(self, argv):
        etapes = ("check_version_data", "detect_version", "validate_version")
        patchs = [patch.object(Update, nom) for nom in etapes]
        patchs += [
            patch.object(Update, "validate_environment", return_value=True),
            patch.object(Update, "pycharm_update"),
            patch.object(uev.erplibre_home_versions, "log_versions"),
            patch.object(uev.os, "system", return_value=0),
            patch("sys.argv", ["prog"] + argv),
        ]
        for p in patchs:
            p.start()
            self.addCleanup(p.stop)
        with patch.object(uev, "take_install_lock", return_value=None) as verrou:
            self.assertEqual(uev.main(), 0)
        return verrou

    def test_install_dev_takes_the_lock(self):
        self.lancer(["--install_dev"]).assert_called_once()

    def test_the_lock_comes_before_reading_the_versions(self):
        """Une installation qui a attendu lit les fichiers de version que
        l'autre a laissés, pas ceux d'avant son attente."""
        ordre = []
        for nom in ("check_version_data", "detect_version", "validate_version"):
            p = patch.object(Update, nom, side_effect=lambda *a, n=nom: ordre.append(n))
            p.start()
            self.addCleanup(p.stop)
        with patch.object(
            uev, "take_install_lock", side_effect=lambda: ordre.append("verrou")
        ):
            p = patch("sys.argv", ["prog", "--install_dev"])
            p.start()
            self.addCleanup(p.stop)
            for q in (
                patch.object(Update, "validate_environment", return_value=True),
                patch.object(Update, "pycharm_update"),
                patch.object(uev.os, "system", return_value=0),
            ):
                q.start()
                self.addCleanup(q.stop)
            self.assertEqual(uev.main(), 0)
        self.assertEqual(ordre[0], "verrou")
        self.assertEqual(
            ordre[1:], ["check_version_data", "detect_version", "validate_version"]
        )

    def test_reading_versions_does_not(self):
        self.lancer([]).assert_not_called()

    def test_a_lock_not_obtained_exits_with_its_message(self):
        """Délai écoulé : main() rend 1 et journalise le message, sans
        trace d'appel ni lecture des versions."""
        refus = install_lock.InstallLockTimeout("lock held by pid 4242")
        with (
            patch("sys.argv", ["prog", "--install_dev"]),
            patch.object(uev, "take_install_lock", side_effect=refus),
            patch.object(Update, "check_version_data") as lecture,
            self.assertLogs(uev._logger, "ERROR") as journal,
        ):
            self.assertEqual(uev.main(), 1)
        lecture.assert_not_called()
        self.assertIn("pid 4242", journal.output[-1])
        self.assertNotIn("Traceback", "\n".join(journal.output))

    def test_with_extra_takes_the_lock(self):
        for nom in ("apply_extra_modules", "add_extra_to_config_conf"):
            p = patch.object(Update, nom, return_value=0)
            p.start()
            self.addCleanup(p.stop)
        self.lancer(["--with_extra"]).assert_called_once()


if __name__ == "__main__":
    unittest.main()
