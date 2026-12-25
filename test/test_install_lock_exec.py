#!/usr/bin/env python3
# © 2026 TechnoLibre (http://www.technolibre.ca)
# License AGPL-3.0 or later (http://www.gnu.org/licenses/agpl)
"""Délai d'attente du verrou d'installation (EL_INSTALL_LOCK_TIMEOUT).

L'attente est éprouvée sur une horloge simulée : le verrou est tenu par un
second descripteur du même processus, que flock traite comme un autre
détenteur, et aucune attente réelle ne dépasse une fraction de seconde.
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

LOCK = install_lock.INSTALL_LOCK_FILE
VARIABLES = (
    install_lock.INSTALL_LOCK_FD_ENV,
    install_lock.INSTALL_LOCK_TIMEOUT_ENV,
)


def _verrou_libre():
    with open(LOCK, "a+") as f:
        try:
            fcntl.flock(f.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            return False
    return True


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


if __name__ == "__main__":
    unittest.main()
