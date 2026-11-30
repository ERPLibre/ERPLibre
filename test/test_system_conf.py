#!/usr/bin/env python3
# © 2026 TechnoLibre (http://www.technolibre.ca)
# License AGPL-3.0 or later (http://www.gnu.org/licenses/agpl)
"""Résolution des fichiers systemd qui fixent une clé, sur une arborescence
fabriquée sous un répertoire temporaire."""

import os
import shutil
import sys
import tempfile
import unittest

sys.argv = ["todo.py"]
from script.todo import system_conf as sc  # noqa: E402

PRINCIPAL = "systemd/user.conf"
CLE = "DefaultLimitNOFILE"


class TestSystemConf(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.tmp)

    def ecrire(self, chemin, texte):
        complet = os.path.join(self.tmp, chemin.lstrip("/"))
        os.makedirs(os.path.dirname(complet), exist_ok=True)
        with open(complet, "w") as f:
            f.write(texte)
        return complet

    def valeur_de(self, section="Manager", **kw):
        return sc.setters(self.tmp, PRINCIPAL, section, CLE, **kw)

    def test_dropin_sorted_by_name_wins_over_main(self):
        p = self.ecrire(
            "/etc/systemd/user.conf",
            "[Manager]\nDefaultLimitNOFILE=1024:4096\n",
        )
        d = self.ecrire(
            "/etc/systemd/user.conf.d/50-a.conf",
            "[Manager]\nDefaultLimitNOFILE=2048:8192\n",
        )
        res = self.valeur_de()
        self.assertEqual([r["path"] for r in res], [p, d])
        self.assertEqual(sc.valeur(res), "2048:8192")

    def test_etc_masks_same_name_in_usr_lib(self):
        self.ecrire(
            "/usr/lib/systemd/user.conf.d/10-x.conf",
            "[Manager]\nDefaultLimitNOFILE=1\n",
        )
        e = self.ecrire(
            "/etc/systemd/user.conf.d/10-x.conf",
            "[Manager]\nDefaultLimitNOFILE=2\n",
        )
        autre = self.ecrire(
            "/usr/lib/systemd/user.conf.d/20-y.conf",
            "[Manager]\nDefaultLimitNOFILE=3\n",
        )
        res = self.valeur_de()
        self.assertEqual([r["path"] for r in res], [e, autre])
        self.assertEqual(sc.valeur(res), "3")

    def test_run_masks_same_name_in_usr_local_lib(self):
        self.ecrire(
            "/usr/local/lib/systemd/user.conf.d/10-x.conf",
            "[Manager]\nDefaultLimitNOFILE=1\n",
        )
        r = self.ecrire(
            "/run/systemd/user.conf.d/10-x.conf",
            "[Manager]\nDefaultLimitNOFILE=2\n",
        )
        res = self.valeur_de()
        self.assertEqual([x["path"] for x in res], [r])
        self.assertEqual(sc.valeur(res), "2")

    def test_etc_masks_same_name_in_run(self):
        self.ecrire(
            "/run/systemd/user.conf.d/10-x.conf",
            "[Manager]\nDefaultLimitNOFILE=1\n",
        )
        e = self.ecrire(
            "/etc/systemd/user.conf.d/10-x.conf",
            "[Manager]\nDefaultLimitNOFILE=2\n",
        )
        res = self.valeur_de()
        self.assertEqual([x["path"] for x in res], [e])
        self.assertEqual(sc.valeur(res), "2")

    def test_empty_value_resets_to_the_default(self):
        # « Cle= » remet la clé à son défaut : le fichier la fixe encore,
        # mais sa valeur est None, comme sans aucun fichier.
        self.ecrire(
            "/etc/systemd/user.conf",
            "[Manager]\nDefaultLimitNOFILE=1024:4096\n",
        )
        d = self.ecrire(
            "/etc/systemd/user.conf.d/50-a.conf",
            "[Manager]\nDefaultLimitNOFILE=\n",
        )
        res = self.valeur_de()
        self.assertEqual(res[-1], {"path": d, "value": ""})
        self.assertIsNone(sc.valeur(res))

    def test_sorted_by_name_across_directories(self):
        a = self.ecrire(
            "/etc/systemd/user.conf.d/90-z.conf",
            "[Manager]\nDefaultLimitNOFILE=9\n",
        )
        b = self.ecrire(
            "/usr/lib/systemd/user.conf.d/10-a.conf",
            "[Manager]\nDefaultLimitNOFILE=1\n",
        )
        res = self.valeur_de()
        self.assertEqual([r["path"] for r in res], [b, a])

    def test_commented_and_other_section_ignored(self):
        self.ecrire(
            "/etc/systemd/user.conf",
            "#DefaultLimitNOFILE=1\n;DefaultLimitNOFILE=2\n"
            "[Autre]\nDefaultLimitNOFILE=3\n"
            "[Manager]\n# DefaultLimitNOFILE=4\n",
        )
        res = self.valeur_de()
        self.assertEqual(res, [])
        self.assertIsNone(sc.valeur(res))

    def test_key_before_any_section_and_duplicates_tolerated(self):
        self.ecrire(
            "/etc/systemd/user.conf",
            "DefaultLimitNOFILE=7\n[Manager]\n"
            "DefaultLimitNOFILE = 1\nDefaultLimitNOFILE = 2\n",
        )
        res = self.valeur_de()
        self.assertEqual(len(res), 1)
        self.assertEqual(res[0]["value"], "2")

    def test_user_config_applies_last(self):
        self.ecrire(
            "/etc/systemd/user.conf.d/99-z.conf",
            "[Manager]\nDefaultLimitNOFILE=5\n",
        )
        home = os.path.join(self.tmp, "home/exemple")
        u = self.ecrire(
            "/home/exemple/.config/systemd/user.conf",
            "[Manager]\nDefaultLimitNOFILE=6\n",
        )
        ud = self.ecrire(
            "/home/exemple/.config/systemd/user.conf.d/a.conf",
            "[Manager]\nDefaultLimitNOFILE=7\n",
        )
        res = self.valeur_de(utilisateur=home)
        self.assertEqual([r["path"] for r in res][-2:], [u, ud])
        self.assertEqual(sc.valeur(res), "7")

    def test_valeur_empty(self):
        self.assertIsNone(sc.valeur([]))


if __name__ == "__main__":
    unittest.main()
