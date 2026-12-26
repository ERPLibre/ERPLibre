#!/usr/bin/env python3
# © 2026 TechnoLibre (http://www.technolibre.ca)
# License AGPL-3.0 or later (http://www.gnu.org/licenses/agpl)
"""Délai d'attente du verrou d'installation (EL_INSTALL_LOCK_TIMEOUT), la
commande « exec » d'install_lock.py et la tête d'install_locally.sh qui
s'en sert.

L'attente est éprouvée sur une horloge simulée : le verrou est tenu par un
second descripteur du même processus, que flock traite comme un autre
détenteur, et aucune attente réelle ne dépasse une fraction de seconde. La
commande « exec » et la tête du script tournent dans de vrais processus,
avec la copie du vrai install_lock.py dans un checkout temporaire.
"""

import errno
import fcntl
import json
import math
import os
import shutil
import subprocess
import sys
import tempfile
import textwrap
import time
import unittest
from unittest.mock import patch

from script.version import install_lock
from script.version.install_lock import (
    InstallLockError,
    InstallLockTimeout,
    release_install_lock,
    take_install_lock,
)

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
HELPER = os.path.join(ROOT, "script", "version", "install_lock.py")
LOCK = install_lock.INSTALL_LOCK_FILE
VARIABLES = (
    install_lock.INSTALL_LOCK_FD_ENV,
    install_lock.INSTALL_LOCK_PID_ENV,
    install_lock.INSTALL_LOCK_TIMEOUT_ENV,
)

# Écrit dans « sonde.json » son PID, les variables du verrou et si le
# verrou du dossier courant est tenu par quelqu'un.
SONDE = textwrap.dedent(
    """
    import fcntl, json, os
    with open(".erplibre-install.lock", "a+") as f:
        try:
            fcntl.flock(f.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
            tenu = False
        except BlockingIOError:
            tenu = True
    json.dump({
        "pid": os.getpid(),
        "marque": os.environ.get("EL_INSTALL_LOCK_PID"),
        "fd": os.environ.get("EL_INSTALL_LOCK_FD"),
        "tenu": tenu,
    }, open("sonde.json", "w"))
    """
)


def _verrou_libre():
    with open(LOCK, "a+") as f:
        try:
            fcntl.flock(f.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            return False
    return True


def _env(**ajouts):
    """L'environnement de ce processus sans les variables du verrou."""
    env = {k: v for k, v in os.environ.items() if k not in VARIABLES}
    env.update(ajouts)
    return env


class _Horloge:
    """Remplace le module time d'install_lock : sleep avance le temps
    simulé, et ferme `tenant` (libérant le verrou) passé `liberer_a`."""

    def __init__(self, tenant=None, liberer_a=None):
        self.t = 0.0
        self.sommeils = []
        self.tenant = tenant
        self.liberer_a = liberer_a

    def monotonic(self):
        return self.t

    def sleep(self, secondes):
        self.sommeils.append(secondes)
        self.t += secondes
        if self.liberer_a is not None and self.t >= self.liberer_a:
            self.tenant.close()


class _DansUnDossier(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.tmp, ignore_errors=True)
        cwd = os.getcwd()
        os.chdir(self.tmp)
        self.addCleanup(os.chdir, cwd)
        p = patch.dict(os.environ)
        p.start()
        self.addCleanup(p.stop)
        for nom in VARIABLES:
            os.environ.pop(nom, None)

    def tenir(self, pid=None):
        """Tient le verrou par un descripteur à part, au nom de `pid`."""
        tenant = open(LOCK, "a+")
        self.addCleanup(tenant.close)
        fcntl.flock(tenant.fileno(), fcntl.LOCK_EX)
        tenant.write(f"{os.getpid() if pid is None else pid}\n")
        tenant.flush()
        return tenant

    def horloge(self, **kwargs):
        horloge = _Horloge(**kwargs)
        p = patch.object(install_lock, "time", horloge)
        p.start()
        self.addCleanup(p.stop)
        return horloge


class TestLockTimeout(_DansUnDossier):
    def test_the_default_is_four_hours(self):
        self.assertEqual(install_lock.lock_timeout(), 14400)
        os.environ[install_lock.INSTALL_LOCK_TIMEOUT_ENV] = ""
        self.assertEqual(install_lock.lock_timeout(), 14400)

    def test_zero_means_no_limit(self):
        os.environ[install_lock.INSTALL_LOCK_TIMEOUT_ENV] = "0"
        self.assertEqual(install_lock.lock_timeout(), math.inf)

    def test_an_argument_overrides_the_variable(self):
        os.environ[install_lock.INSTALL_LOCK_TIMEOUT_ENV] = "abc"
        self.assertEqual(install_lock.lock_timeout(0), 0)

    def test_an_invalid_value_is_a_clear_error_before_any_wait(self):
        for valeur in ("abc", "-5", "nan"):
            os.environ[install_lock.INSTALL_LOCK_TIMEOUT_ENV] = valeur
            with self.assertRaises(InstallLockError) as erreur:
                take_install_lock()
            self.assertIn(install_lock.INSTALL_LOCK_TIMEOUT_ENV, str(erreur.exception))
            self.assertNotIsInstance(erreur.exception, InstallLockTimeout)
        self.assertTrue(_verrou_libre())

    def test_expiry_names_the_holder_and_the_variable(self):
        self.tenir()
        horloge = self.horloge()
        os.environ[install_lock.INSTALL_LOCK_TIMEOUT_ENV] = "30"
        with self.assertLogs(install_lock._logger, "WARNING") as journal:
            with self.assertRaises(InstallLockTimeout) as erreur:
                take_install_lock()
        message = str(erreur.exception)
        self.assertIn(f"pid {os.getpid()}", message)
        self.assertIn(os.path.basename(sys.executable), message)
        self.assertIn(install_lock.INSTALL_LOCK_TIMEOUT_ENV, message)
        self.assertIn("at most 30s", journal.output[0])
        self.assertGreaterEqual(horloge.t, 30)
        self.assertLess(horloge.t, 31)
        self.assertTrue(all(s <= install_lock.POLL_INTERVAL for s in horloge.sommeils))
        self.assertNotIn(install_lock.INSTALL_LOCK_FD_ENV, os.environ)

    def test_the_argument_bounds_the_wait(self):
        self.tenir()
        horloge = self.horloge()
        os.environ[install_lock.INSTALL_LOCK_TIMEOUT_ENV] = "0"
        with self.assertLogs(install_lock._logger, "WARNING"):
            with self.assertRaises(InstallLockTimeout):
                take_install_lock(timeout=2.5)
        self.assertEqual(horloge.t, 2.5)

    def test_a_zero_argument_tries_once(self):
        self.tenir()
        horloge = self.horloge()
        with self.assertLogs(install_lock._logger, "WARNING"):
            with self.assertRaises(InstallLockTimeout):
                take_install_lock(timeout=0)
        self.assertEqual(horloge.sommeils, [])

    def test_no_limit_waits_past_the_default_and_reports_progress(self):
        tenant = self.tenir()
        horloge = self.horloge(tenant=tenant, liberer_a=20000)
        os.environ[install_lock.INSTALL_LOCK_TIMEOUT_ENV] = "0"
        with self.assertLogs(install_lock._logger, "WARNING") as journal:
            fh = take_install_lock()
        self.addCleanup(release_install_lock, fh)
        self.assertIsNotNone(fh)
        self.assertGreaterEqual(horloge.t, 20000)
        self.assertIn("no limit", journal.output[0])
        rappels = [m for m in journal.output if "Still waiting" in m]
        self.assertEqual(len(rappels), int(20000 // install_lock.PROGRESS_INTERVAL))
        with open(LOCK) as f:
            self.assertEqual(f.read().strip(), str(os.getpid()))

    def test_an_ended_holder_is_said_to_have_ended(self):
        """Le PID inscrit ne vit plus mais le verrou est pris : c'est une
        commande qu'il a lancée qui le tient, et le message le dit."""
        mort = subprocess.Popen(["true"])
        mort.wait()
        self.tenir(pid=mort.pid)
        self.horloge()
        with self.assertLogs(install_lock._logger, "WARNING"):
            with self.assertRaises(InstallLockTimeout) as erreur:
                take_install_lock(timeout=1)
        self.assertIn(
            f"a command launched by pid {mort.pid}, which has ended",
            str(erreur.exception),
        )

    def test_the_command_line_falls_back_on_ps(self):
        """Sans /proc (macOS), la ligne de commande vient de « ps »."""
        if not shutil.which("ps"):
            self.skipTest("ps missing")
        with patch.object(install_lock, "open", side_effect=OSError, create=True):
            ligne = install_lock._ligne_de_commande(os.getpid())
        self.assertIn(os.path.basename(sys.executable), ligne)

    def test_an_unreadable_command_line_is_left_out(self):
        with (
            patch.object(install_lock, "open", side_effect=OSError, create=True),
            patch.object(install_lock.subprocess, "run", side_effect=OSError),
        ):
            self.assertEqual(install_lock._ligne_de_commande(os.getpid()), "")


class TestTakeInstallLock(_DansUnDossier):
    """take_install_lock hors délai : ouverture refusée, attente interrompue."""

    def test_an_unopenable_lock_file_gives_none(self):
        refus = PermissionError(errno.EACCES, "Permission denied")
        with (
            patch.object(install_lock, "open", side_effect=refus, create=True),
            self.assertLogs(install_lock._logger, "WARNING") as journal,
        ):
            self.assertIsNone(take_install_lock())
        self.assertIn("no install lock", journal.output[0])
        self.assertNotIn(install_lock.INSTALL_LOCK_FD_ENV, os.environ)

    def test_an_interrupted_wait_carries_no_flock_context(self):
        """L'attente tourne hors du « except BlockingIOError » : une
        interruption n'y traîne pas ce contexte dans sa trace."""
        self.tenir()
        horloge = self.horloge()
        horloge.sleep = lambda s: (_ for _ in ()).throw(KeyboardInterrupt)
        with self.assertLogs(install_lock._logger, "WARNING"):
            with self.assertRaises(KeyboardInterrupt) as arret:
                take_install_lock(timeout=10)
        self.assertIsNone(arret.exception.__context__)


class TestExecCommand(_DansUnDossier):
    """« install_lock.py exec -- COMMANDE » dans de vrais processus."""

    def lancer(self, env=None, pass_fds=(), commande=None):
        commande = commande or [sys.executable, "-c", SONDE]
        return subprocess.run(
            [sys.executable, "-I", HELPER, "exec", "--", *commande],
            env=env if env is not None else _env(),
            pass_fds=pass_fds,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            timeout=30,
        )

    def sonde(self):
        with open("sonde.json") as f:
            return json.load(f)

    def test_the_command_runs_under_the_lock_with_the_same_pid(self):
        fini = self.lancer()
        self.assertEqual(fini.returncode, 0, fini.stderr)
        vu = self.sonde()
        self.assertTrue(vu["tenu"])
        self.assertEqual(vu["marque"], str(vu["pid"]))
        self.assertTrue(vu["fd"].isdigit())
        with open(LOCK) as f:
            self.assertEqual(f.read().strip(), str(vu["pid"]))
        self.assertTrue(_verrou_libre())

    def test_the_exit_code_is_the_command_s(self):
        fini = self.lancer(commande=["sh", "-c", "exit 7"])
        self.assertEqual(fini.returncode, 7)

    def test_an_inherited_lock_does_not_wait(self):
        fh = take_install_lock()
        self.addCleanup(release_install_lock, fh)
        env = _env(EL_INSTALL_LOCK_FD=str(fh.fileno()), EL_INSTALL_LOCK_TIMEOUT="2")
        debut = time.monotonic()
        fini = self.lancer(env=env, pass_fds=(fh.fileno(),))
        self.assertLess(time.monotonic() - debut, 1.5)
        self.assertEqual(fini.returncode, 0, fini.stderr)
        vu = self.sonde()
        self.assertEqual(vu["fd"], str(fh.fileno()))
        self.assertEqual(vu["marque"], str(vu["pid"]))
        with open(LOCK) as f:
            self.assertEqual(f.read().strip(), str(os.getpid()))
        self.assertFalse(_verrou_libre())

    def test_an_expired_wait_does_not_run_the_command(self):
        fh = take_install_lock()
        self.addCleanup(release_install_lock, fh)
        fini = self.lancer(env=_env(EL_INSTALL_LOCK_TIMEOUT="0.3"))
        self.assertEqual(fini.returncode, 1)
        self.assertIn(f"pid {os.getpid()}", fini.stderr)
        self.assertNotIn("Traceback", fini.stderr)
        self.assertFalse(os.path.exists("sonde.json"))

    def test_an_invalid_timeout_does_not_run_the_command(self):
        fini = self.lancer(env=_env(EL_INSTALL_LOCK_TIMEOUT="later"))
        self.assertEqual(fini.returncode, 1)
        self.assertIn("EL_INSTALL_LOCK_TIMEOUT", fini.stderr)
        self.assertFalse(os.path.exists("sonde.json"))

    def test_a_missing_command_and_a_bad_usage(self):
        fini = self.lancer(commande=["el-no-such-command-for-this-test"])
        self.assertEqual(fini.returncode, 127)
        for argv in (["exec"], ["exec", "--"], ["run", "true"], []):
            with patch("sys.stderr"):
                self.assertEqual(install_lock._main(argv), 2)

    def test_without_flock_the_command_runs_without_lock(self):
        refus = OSError(errno.ENOLCK, "No locks available")
        with (
            patch("fcntl.flock", side_effect=refus),
            patch.object(install_lock.os, "execvp") as execvp,
            patch.object(install_lock.logging, "basicConfig"),
            self.assertLogs(install_lock._logger, "WARNING") as journal,
        ):
            install_lock._main(["exec", "--", "make", "x"])
        execvp.assert_called_once_with("make", ["make", "x"])
        self.assertIn("no install lock", journal.output[0])
        self.assertEqual(
            os.environ[install_lock.INSTALL_LOCK_PID_ENV], str(os.getpid())
        )
        self.assertNotIn(install_lock.INSTALL_LOCK_FD_ENV, os.environ)

    def test_an_unopenable_lock_file_runs_the_command_without_lock(self):
        """Un fichier du verrou d'un autre compte ou en lecture seule ne
        s'ouvre pas : comme un flock refusé, la commande tourne sans
        verrou, sans trace d'appel."""
        if os.geteuid() == 0:
            self.skipTest("root opens a read-only file")
        open(LOCK, "w").close()
        os.chmod(LOCK, 0o444)
        temoin = (
            "import json, os; json.dump({'pid': os.getpid(),"
            " 'marque': os.environ.get('EL_INSTALL_LOCK_PID'),"
            " 'fd': os.environ.get('EL_INSTALL_LOCK_FD')}, open('sonde.json', 'w'))"
        )
        fini = self.lancer(commande=[sys.executable, "-c", temoin])
        self.assertEqual(fini.returncode, 0, fini.stderr)
        self.assertIn("no install lock", fini.stderr)
        self.assertNotIn("Traceback", fini.stderr)
        vu = self.sonde()
        self.assertIsNone(vu["fd"])
        self.assertEqual(vu["marque"], str(vu["pid"]))

    def test_an_unexpected_os_error_still_runs_the_command(self):
        with (
            patch.object(install_lock, "take_install_lock", side_effect=OSError("x")),
            patch.object(install_lock.os, "execvp") as execvp,
            patch.object(install_lock.logging, "basicConfig"),
            patch("sys.stderr") as erreur,
        ):
            install_lock._main(["exec", "--", "make", "x"])
        execvp.assert_called_once_with("make", ["make", "x"])
        self.assertIn("no install lock", str(erreur.write.call_args_list))

    def test_ctrl_c_during_the_wait_is_a_short_message(self):
        with (
            patch.object(
                install_lock, "take_install_lock", side_effect=KeyboardInterrupt
            ),
            patch.object(install_lock.os, "execvp") as execvp,
            patch.object(install_lock.logging, "basicConfig"),
            patch("sys.stderr") as erreur,
        ):
            self.assertEqual(install_lock._main(["exec", "--", "make"]), 130)
        execvp.assert_not_called()
        self.assertIn("Interrupted", str(erreur.write.call_args_list))


class TestInstallLocallyHead(_DansUnDossier):
    """La tête d'install_locally.sh, jusqu'à « . ./env_var.sh », suivie
    d'un corps témoin, dans un checkout temporaire."""

    CORPS = textwrap.dedent(
        """
        echo "$$|${EL_INSTALL_LOCK_PID:-}|${EL_INSTALL_LOCK_FD:-}|${EL_PHASE:-}|$1|$2" >> passes.txt
        echo "$-" > options.txt
        [[ -n "${PY:-}" ]] && "${PY}" -c "$SONDE"
        if [[ "$1" == "parent" ]]; then
            "${BASH}" ./faux.sh enfant "x y" || exit 9
        fi
        exit 0
        """
    )

    def setUp(self):
        super().setUp()
        with open(os.path.join(ROOT, "script", "install", "install_locally.sh")) as f:
            source = f.read()
        tete = source[: source.index(". ./env_var.sh")]
        self.assertIn("install_lock.py exec", tete)
        with open("faux.sh", "w") as f:
            f.write(tete + self.CORPS)
        os.makedirs(os.path.join("script", "version"))
        shutil.copy(HELPER, os.path.join("script", "version"))
        # Un python3 sur le PATH, celui de ce test.
        os.makedirs("bin")
        os.symlink(sys.executable, os.path.join("bin", "python3"))

    def jouer(self, *args, chemin=None, options=(), **env):
        defaut = {
            "PATH": chemin
            or os.pathsep.join([os.path.abspath("bin"), os.environ["PATH"]]),
            "PY": sys.executable,
            "SONDE": SONDE,
        }
        env = _env(**{**defaut, **env})
        return subprocess.run(
            [shutil.which("bash"), *options, "faux.sh", *args],
            env=env,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            timeout=30,
        )

    def passes(self):
        with open("passes.txt") as f:
            return [ligne.rstrip("\n").split("|") for ligne in f]

    def test_it_reruns_once_under_the_lock_and_keeps_args_and_env(self):
        fini = self.jouer("parent", "a b", EL_PHASE="poetry")
        self.assertEqual(fini.returncode, 0, fini.stderr)
        parent, enfant = self.passes()
        self.assertEqual(parent[0], parent[1])
        self.assertEqual(parent[3:], ["poetry", "parent", "a b"])
        self.assertEqual(enfant[0], enfant[1])
        self.assertNotEqual(enfant[0], parent[0])
        self.assertEqual(enfant[3:], ["poetry", "enfant", "x y"])
        self.assertTrue(parent[2].isdigit())
        self.assertEqual(enfant[2], parent[2])
        with open("sonde.json") as f:
            self.assertTrue(json.load(f)["tenu"])
        self.assertTrue(_verrou_libre())

    def test_a_child_does_not_wait_for_its_parent(self):
        debut = time.monotonic()
        fini = self.jouer("parent", "", EL_INSTALL_LOCK_TIMEOUT="2")
        self.assertEqual(fini.returncode, 0, fini.stderr)
        self.assertLess(time.monotonic() - debut, 1.8)
        self.assertEqual(len(self.passes()), 2)

    def test_another_installation_makes_it_wait_then_fail(self):
        fh = take_install_lock()
        self.addCleanup(release_install_lock, fh)
        fini = self.jouer("seul", "", EL_INSTALL_LOCK_TIMEOUT="0.3")
        self.assertEqual(fini.returncode, 1)
        self.assertIn(f"pid {os.getpid()}", fini.stderr)
        self.assertFalse(os.path.exists("passes.txt"))

    def test_the_bash_options_survive_the_rerun(self):
        fini = self.jouer("seul", "", options=("-e", "-x"))
        self.assertEqual(fini.returncode, 0, fini.stderr)
        ((pid, marque, *_reste),) = self.passes()
        self.assertEqual(pid, marque)
        with open("options.txt") as f:
            options = f.read().strip()
        self.assertIn("e", options)
        self.assertIn("x", options)

    def test_no_option_is_added_by_the_rerun(self):
        fini = self.jouer("seul", "", options=("-u",))
        self.assertEqual(fini.returncode, 0, fini.stderr)
        with open("options.txt") as f:
            options = f.read().strip()
        self.assertIn("u", options)
        self.assertNotIn("x", options)
        self.assertNotIn("e", options)

    def test_without_python3_it_runs_without_lock(self):
        vide = os.path.abspath("vide")
        os.makedirs(vide)
        fini = self.jouer("seul", "", chemin=vide, PY="")
        self.assertEqual(fini.returncode, 0, fini.stderr)
        self.assertIn("without the install lock", fini.stderr)
        ((pid, marque, fd, *_reste),) = self.passes()
        self.assertEqual((marque, fd), ("", ""))

    def test_without_the_helper_it_runs_without_lock(self):
        os.remove(os.path.join("script", "version", "install_lock.py"))
        fini = self.jouer("seul", "")
        self.assertEqual(fini.returncode, 0, fini.stderr)
        self.assertIn("without the install lock", fini.stderr)
        self.assertEqual(len(self.passes()), 1)


if __name__ == "__main__":
    unittest.main()
