#!/usr/bin/env python3
# © 2026 TechnoLibre (http://www.technolibre.ca)
# License AGPL-3.0 or later (http://www.gnu.org/licenses/agpl)
"""Le schéma de script/dolibarr/setup_config.py : normalisation, validation,
déductions pays → devise et langue, encodage, dernière saisie."""

import copy
import os
import stat
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

RACINE = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(RACINE))

from script.dolibarr import setup_config  # noqa: E402

FICTIVE = setup_config.FICTIVE


class TestLeSchema(unittest.TestCase):
    def test_normalize_fills_every_key(self):
        self.assertEqual(setup_config.normalize({}), setup_config.empty())
        got = setup_config.normalize({"country": " ca "})
        self.assertEqual(got["country"], "CA")

    def test_validate_refuses_bad_values(self):
        cases = [
            {"country": "CAN"},
            {"currency": "ca"},
            {"lang": "fr"},
            {"demo": "full"},
            {"modules": {"preset": "huge", "extra": []}},
            {"modules": {"preset": "", "extra": ["Stock!"]}},
            {"company": {"name": "a\nb"}},
        ]
        for raw in cases:
            with self.subTest(raw=raw):
                cfg = setup_config.normalize(raw)
                self.assertEqual(len(setup_config.validate(cfg)), 1)
        self.assertEqual(
            setup_config.validate(setup_config.normalize(FICTIVE)), []
        )

    def test_validate_never_raises_on_non_text_values(self):
        junk = (["x"], {"a": 1}, 5, None)
        paths = [
            ("country",),
            ("state",),
            ("currency",),
            ("lang",),
            ("demo",),
            ("vat_subject",),
            ("api",),
            ("modules",),
            ("modules", "preset"),
            ("modules", "extra"),
            ("company",),
            ("company", "name"),
            ("company", "email"),
        ]
        for path in paths:
            for value in junk:
                if path in (("company",), ("modules",)) and isinstance(
                    value, dict
                ):
                    continue  # un dict est la forme valide
                cfg = setup_config.normalize(FICTIVE)
                node = cfg
                for key in path[:-1]:
                    node = node[key]
                node[path[-1]] = value
                with self.subTest(path=path, value=value):
                    self.assertTrue(setup_config.validate(cfg))
        cfg = setup_config.normalize(FICTIVE)
        cfg["modules"]["extra"] = [["x"], None]
        self.assertEqual(len(setup_config.validate(cfg)), 1)

    def test_presets_are_known_modules(self):
        self.assertEqual(setup_config.PRESETS["minimal"], ("societe",))
        self.assertEqual(
            setup_config.PRESETS["complete"][:6],
            setup_config.PRESETS["commercial"],
        )


class TestLesDeductions(unittest.TestCase):
    def test_currency_and_lang_follow_the_country(self):
        cfg = setup_config.normalize({"country": "CA", "state": "QC"})
        got = setup_config.effective(cfg)
        self.assertEqual((got["currency"], got["lang"]), ("CAD", "fr_CA"))
        cfg = setup_config.normalize(
            {"country": "CA", "state": "QC", "lang": "en_CA"}
        )
        self.assertEqual(setup_config.effective(cfg)["lang"], "en_CA")

    def test_unknown_country_leaves_them_empty(self):
        got = setup_config.effective(setup_config.normalize({"country": "NZ"}))
        self.assertEqual((got["currency"], got["lang"]), ("", ""))

    def test_modules_preset_then_extra_without_duplicate(self):
        cfg = setup_config.normalize(
            {"modules": {"preset": "minimal", "extra": ["stock", "societe"]}}
        )
        self.assertEqual(setup_config.modules_of(cfg), ["societe", "stock"])


class TestLEncodage(unittest.TestCase):
    def test_encode_round_trips_and_has_no_underscore(self):
        cfg = setup_config.normalize(
            {"company": {"name": "L'Atelier « Ça » inc. ✓"}, "country": "CA"}
        )
        text = setup_config.encode(cfg)
        self.assertEqual(setup_config.decode(text), cfg)
        self.assertNotIn("_", text)

    def test_summary_is_one_line(self):
        line = setup_config.summary(setup_config.normalize(FICTIVE))
        self.assertNotIn("\n", line)
        self.assertIn(FICTIVE["company"]["name"], line)


class TestLaDerniereSaisie(unittest.TestCase):
    def test_last_input_is_private(self):
        with tempfile.TemporaryDirectory() as tmp:
            env = {"XDG_STATE_HOME": tmp, "LANG": "fr_FR.UTF-8"}
            self.assertIsNone(setup_config.load_last(env))
            first = setup_config.initial(env)
            self.assertEqual(first["country"], "FR")
            self.assertEqual(first["company"], FICTIVE["company"])
            cfg = setup_config.normalize({"company": {"name": "Zed"}})
            path = setup_config.save_last(cfg, env)
            self.assertEqual(stat.S_IMODE(os.stat(path).st_mode), 0o600)
            self.assertEqual(
                stat.S_IMODE(os.stat(os.path.dirname(path)).st_mode), 0o700
            )
            self.assertEqual(setup_config.load_last(env), cfg)
            self.assertEqual(setup_config.initial(env), cfg)

    def test_load_last_ignores_non_object_json(self):
        with tempfile.TemporaryDirectory() as tmp:
            env = {"XDG_STATE_HOME": tmp, "LANG": ""}
            path = setup_config.last_path(env)
            os.makedirs(os.path.dirname(path))
            with open(path, "w") as fh:
                fh.write("[]")
            self.assertIsNone(setup_config.load_last(env))
            self.assertEqual(
                setup_config.initial(env)["company"], FICTIVE["company"]
            )

    def test_initial_keeps_state_only_for_the_fictive_country(self):
        with tempfile.TemporaryDirectory() as tmp:
            got = setup_config.initial(
                {"XDG_STATE_HOME": tmp, "LANG": "fr_CA.UTF-8"}
            )
            self.assertEqual((got["country"], got["state"]), ("CA", "QC"))
            self.assertEqual(setup_config.effective(got)["lang"], "fr_CA")
            got = setup_config.initial(
                {"XDG_STATE_HOME": tmp, "LANG": "fr_FR.UTF-8"}
            )
            self.assertEqual((got["country"], got["state"]), ("FR", ""))

    def test_initial_defaults_to_canada(self):
        got = setup_config.initial({"XDG_STATE_HOME": "/nonexistent-xyz"})
        self.assertEqual(got["country"], "CA")

    def test_fictive_company_is_invented(self):
        name = FICTIVE["company"]["name"]
        out = subprocess.run(
            ["git", "grep", "--untracked", "-l", name],
            cwd=RACINE,
            capture_output=True,
            text=True,
        ).stdout.split()
        self.assertLessEqual(
            set(out),
            {
                "script/dolibarr/setup_config.py",
                "test/test_dolibarr_setup_config.py",
            },
        )


if __name__ == "__main__":
    unittest.main()
