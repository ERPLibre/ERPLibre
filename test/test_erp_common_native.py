#!/usr/bin/env python3
# © 2026 TechnoLibre (http://www.technolibre.ca)
# License AGPL-3.0 or later (http://www.gnu.org/licenses/agpl)
"""script/erp_common/native.py : briques des installateurs natifs.

Ce qui se garde :
- un système se juge contre des bornes reçues, la borne haute sur sa
  propre longueur, l'architecture d'abord ;
- un téléchargement à la somme fausse est effacé et arrête tout ;
- les paquets présents ne sont pas redemandés, et un non tapé arrête ;
- l'unité --user reçoit linger, attend son gestionnaire, puis
  daemon-reload, enable et l'action demandée ;
- le gestionnaire du compte s'attend une seconde à la fois ;
- systemctl --user reçoit XDG_RUNTIME_DIR quand la session n'en a pas ;
- la sonde des versions d'un venv rend {} sans interpréteur ni JSON.
"""

import hashlib
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

RACINE = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(RACINE))

from script.erp_common import native  # noqa: E402
from script.erp_common.steps import StepError  # noqa: E402

BORNES = {"debian": ((13,), (13,)), "ubuntu": ((24, 4), None)}


class Runner:
    def __init__(self, reponses=None, dry_run=False):
        self.reponses = reponses or {}
        self.dry_run = dry_run
        self.lances = []
        self.sortie = []

    def out(self, texte):
        self.sortie.append(texte)

    def run(self, argv, input=None, cwd=None, env=None):
        self.lances.append(list(argv))
        return self.reponses.get(argv[0], (0, ""))

    def probe(self, argv, cwd=None):
        return self.reponses.get(" ".join(argv[:2]), (1, ""))


class TestSysteme(unittest.TestCase):
    def juger(self, os_id, version, machine="x86_64"):
        return native.system_support(
            os_id, version, machine, BORNES, "M %s", "S %s"
        )

    def test_bornes(self):
        self.assertTrue(self.juger("debian", "13")[0])
        self.assertTrue(self.juger("debian", "13.1")[0])
        self.assertTrue(self.juger("ubuntu", "26.04")[0])
        self.assertEqual(
            self.juger("debian", "12"), (False, ("S %s", "debian 12"))
        )
        self.assertFalse(self.juger("debian", "14")[0])
        self.assertFalse(self.juger("ubuntu", "22.04")[0])
        self.assertFalse(self.juger("fedora", "43")[0])
        self.assertFalse(self.juger("debian", "trixie")[0])
        self.assertEqual(
            self.juger("debian", "13", "aarch64"), (False, ("M %s", "aarch64"))
        )
        self.assertEqual(
            native.refusal_text(("S %s", "debian 12"), lambda k: "« " + k),
            "« S debian 12",
        )

    def test_os_release(self):
        with tempfile.NamedTemporaryFile("w", delete=False) as f:
            f.write('ID=ubuntu\nVERSION_ID="24.04"\n')
        self.addCleanup(os.remove, f.name)
        self.assertEqual(native.read_os_release(f.name), ("ubuntu", "24.04"))
        self.assertEqual(native.read_os_release("/nonexistent"), ("", ""))

    def test_courriel(self):
        self.assertTrue(native.valid_email("admin@example.com"))
        for mauvais in ("-x@y.z", "sans-arobase", "a b@c.d", "a@b"):
            self.assertFalse(native.valid_email(mauvais), mauvais)


class TestTelechargement(unittest.TestCase):
    def test_somme_fausse(self):
        with tempfile.TemporaryDirectory() as d:
            dest = os.path.join(d, "f")

            class R(Runner):
                def run(self, argv, input=None, cwd=None, env=None):
                    Path(argv[argv.index("-o") + 1]).write_bytes(b"autre")
                    return 0, ""

            with self.assertRaises(StepError) as e:
                native.download(R(), "https://x/f", dest, "0" * 64)
            self.assertFalse(e.exception.resumable)
            self.assertEqual(os.listdir(d), [])

    def test_fichier_conforme_garde(self):
        with tempfile.TemporaryDirectory() as d:
            dest = Path(d, "f")
            dest.write_bytes(b"x")
            somme = hashlib.sha256(b"x").hexdigest()
            runner = Runner()
            self.assertFalse(native.download(runner, "u", str(dest), somme))
            self.assertEqual(runner.lances, [])


class TestPaquets(unittest.TestCase):
    def test_present(self):
        class R(Runner):
            def probe(self, argv, cwd=None):
                return 0, "install ok installed"

        runner = R()
        self.assertEqual(
            native.install_packages(runner, ("a", "b"), yes=False),
            native.t("already done"),
        )
        self.assertEqual(runner.lances, [])

    def test_refus_tape(self):
        runner = Runner()
        with self.assertRaises(StepError):
            native.install_packages(
                runner, ("a",), yes=False, ask=lambda q: "n"
            )
        self.assertEqual(runner.lances, [])

    def test_oui(self):
        runner = Runner()
        native.install_packages(runner, ("a",), yes=False, ask=lambda q: "o")
        self.assertEqual(runner.lances[0], ["sudo", "apt-get", "update"])
        self.assertIn("a", runner.lances[1])


class TestUnite(unittest.TestCase):
    def test_actions(self):
        runner = Runner()
        with mock.patch.dict(os.environ, {"XDG_RUNTIME_DIR": "/run/x"}):
            native.enable_user_unit(
                runner, "dev", 1000, "u.service", "start", wait=lambda u: True
            )
        self.assertEqual(
            runner.lances,
            [
                ["sudo", "loginctl", "enable-linger", "dev"],
                ["systemctl", "--user", "daemon-reload"],
                ["systemctl", "--user", "enable", "u.service"],
                ["systemctl", "--user", "start", "u.service"],
            ],
        )

    def test_gestionnaire_absent(self):
        runner = Runner()
        with self.assertRaises(StepError):
            native.enable_user_unit(
                runner, "dev", 1000, "u.service", wait=lambda u: False
            )
        self.assertFalse(any("systemctl" in a for a in runner.lances))

    def test_attente(self):
        attentes = []
        presentes = set()

        def dormir(s):
            attentes.append(s)
            if len(attentes) == 2:
                presentes.add("/run/user/7/bus")

        with mock.patch.dict(os.environ, {"XDG_RUNTIME_DIR": ""}):
            self.assertTrue(
                native.wait_user_manager(
                    7, tries=5, exists=presentes.__contains__, sleep=dormir
                )
            )
        self.assertEqual(attentes, [1, 1])

    def test_systemctl_du_compte(self):
        with mock.patch.dict(os.environ, {"XDG_RUNTIME_DIR": "/run/x"}):
            self.assertEqual(
                native.user_systemctl(7, "stop", "u"),
                ["systemctl", "--user", "stop", "u"],
            )
        with mock.patch.dict(os.environ, {"XDG_RUNTIME_DIR": ""}):
            self.assertEqual(
                native.user_systemctl(7, "stop", "u"),
                [
                    "env",
                    "XDG_RUNTIME_DIR=/run/user/7",
                    "systemctl",
                    "--user",
                    "stop",
                    "u",
                ],
            )


class TestSondes(unittest.TestCase):
    def test_versions_du_venv(self):
        with tempfile.TemporaryDirectory() as d:
            python = os.path.join(d, "python")
            Path(python).write_text("")
            cle = f"{python} -c"
            runner = Runner({cle: (0, 'bruit\n{"a": "1.2"}\n')})
            self.assertEqual(
                native.probe_versions(runner, python, ["a", "b"]),
                {"a": "1.2"},
            )
            runner = Runner({cle: (1, "")})
            self.assertEqual(
                native.probe_versions(runner, python, ["a", "b"]), {}
            )
        self.assertEqual(native.probe_versions(Runner(), "/absent", ["a"]), {})
        compile(native.PROBE_VERSIONS, "<sonde>", "exec")

    def test_langue_par_defaut(self):
        self.assertIn(native.default_lang(), ("fr", "en"))


if __name__ == "__main__":
    unittest.main()
