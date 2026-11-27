#!/usr/bin/env python3
# © 2026 TechnoLibre (http://www.technolibre.ca)
# License AGPL-3.0 or later (http://www.gnu.org/licenses/agpl)

"""script/lib_ops/addons_path.py : dossiers d'addons_path sans module
installé, modules server-wide, réécriture d'une clé de [options].

Les arbres d'addons et les fichiers de configuration sont inventés, dans
un dossier temporaire ; chaque texte réécrit est relu par configparser
STRICT, la brique qu'Odoo emploie.
"""

import configparser
import os
import sys
import tempfile
import unittest

sys.path.append(os.path.normpath(os.path.join(os.path.dirname(__file__), "..")))

from script.lib_ops import addons_path  # noqa: E402

PRECHARGEMENT = addons_path.PRECHARGEMENT


def options(texte):
    """La section [options] lue par configparser strict, comme Odoo."""
    parser = configparser.RawConfigParser()
    parser.read_string(texte)
    return dict(parser.items("options"))


class Arbre(unittest.TestCase):
    """Un addons_path inventé : le cœur (`base`, `web`), deux dépôts dont
    un seul porte un module installé, un dossier vide et un dossier dont
    le module n'a qu'un ancien manifeste."""

    DOSSIERS = {
        "noyau": ("base", "web"),
        "depot_a": ("module_a1", "module_a2"),
        "depot_b": ("module_b1",),
        "vide": (),
        "ancien": ("module_ancien",),
    }

    def setUp(self):
        d = tempfile.TemporaryDirectory()
        self.addCleanup(d.cleanup)
        self.racine = d.name
        self.chemins = {}
        for dossier, modules in self.DOSSIERS.items():
            chemin = os.path.join(self.racine, dossier)
            os.makedirs(chemin)
            for module in modules:
                os.makedirs(os.path.join(chemin, module))
                manifeste = (
                    "__openerp__.py" if module == "module_ancien" else "__manifest__.py"
                )
                with open(os.path.join(chemin, module, manifeste), "w") as f:
                    f.write("{}")
            self.chemins[dossier] = chemin
        # Un sous-dossier sans manifeste n'est pas un module.
        os.makedirs(os.path.join(self.chemins["depot_b"], "pas_un_module"))

    def valeur(self, *noms):
        return ",".join(self.chemins[n] for n in noms)


class TestAnalyse(Arbre):
    def test_dossiers_sans_module_installe(self):
        analyse = addons_path.analyser(
            self.valeur("noyau", "depot_a", "depot_b", "vide", "ancien"),
            self.racine,
            {"base", "web", "module_a2"},
            ["base", "web"],
        )
        self.assertEqual(len(analyse.dossiers), 5)
        self.assertEqual(analyse.modules, 6)
        self.assertEqual(
            [d.chemin for d in analyse.inutiles],
            [self.chemins[n] for n in ("depot_b", "vide", "ancien")],
        )
        self.assertEqual(analyse.modules_inutiles, 2)
        self.assertEqual(
            [d.chemin for d in analyse.gardes],
            [self.chemins["noyau"], self.chemins["depot_a"]],
        )
        self.assertEqual(analyse.manquants, [])
        self.assertFalse(analyse.prechargement_actif)

    def test_un_module_server_wide_garde_son_dossier(self):
        analyse = addons_path.analyser(
            self.valeur("noyau", "depot_b"),
            self.racine,
            set(),
            ["base", "web", "module_b1"],
        )
        self.assertEqual(analyse.inutiles, [])

    def test_le_dossier_du_noyau_est_garde_seul(self):
        """Ni installé dans les bases lues, ni server-wide : le dossier de
        `base` et `web` reste gardé par la seule protection du noyau."""
        analyse = addons_path.analyser(
            self.valeur("noyau", "vide"),
            self.racine,
            {"module_a1"},
            ["module_exemple"],
        )
        self.assertEqual([d.chemin for d in analyse.gardes], [self.chemins["noyau"]])
        self.assertEqual([d.chemin for d in analyse.inutiles], [self.chemins["vide"]])

    def test_dossier_du_prechargement_toujours_garde(self):
        chemin = os.path.join(self.racine, "prechargement")
        os.makedirs(os.path.join(chemin, PRECHARGEMENT))
        with open(os.path.join(chemin, PRECHARGEMENT, "__manifest__.py"), "w") as f:
            f.write("{}")
        analyse = addons_path.analyser(
            self.valeur("noyau") + "," + chemin,
            self.racine,
            {"base"},
            ["base", "web"],
        )
        self.assertEqual(analyse.inutiles, [])
        self.assertEqual(analyse.dossier_prechargement.chemin, chemin)

    def test_installes_inconnus_rien_d_inutile(self):
        analyse = addons_path.analyser(
            self.valeur("noyau", "vide"), self.racine, None, ["base", "web"]
        )
        self.assertEqual(analyse.inutiles, [])
        self.assertIsNone(analyse.json()["installed"])

    def test_dossier_absent_relatif_et_doublon(self):
        valeur = "noyau, ./depot_a ,{}/absent,{}".format(
            self.racine, self.chemins["noyau"]
        )
        analyse = addons_path.analyser(
            valeur, self.racine, {"base", "module_a1"}, ["base", "web"]
        )
        self.assertEqual(
            [d.chemin for d in analyse.dossiers],
            [
                self.chemins["noyau"],
                self.chemins["depot_a"],
                os.path.join(self.racine, "absent"),
            ],
        )
        self.assertEqual(analyse.inutiles, [])
        self.assertEqual(
            [d.chemin for d in analyse.absents],
            [os.path.join(self.racine, "absent")],
        )
        self.assertEqual(analyse.dossiers[1].brut, "./depot_a")

    def test_installe_introuvable_sauf_base(self):
        analyse = addons_path.analyser(
            self.valeur("depot_a"),
            self.racine,
            {"base", "module_a1", "module_disparu"},
            ["base", "web"],
        )
        self.assertEqual(analyse.manquants, ["module_disparu"])

    def test_valeur_continuee_sur_plusieurs_lignes(self):
        valeur = self.valeur("noyau") + ",\n" + self.valeur("depot_a")
        self.assertEqual(
            addons_path.liste(valeur),
            [self.chemins["noyau"], self.chemins["depot_a"]],
        )

    def test_json_stable(self):
        analyse = addons_path.analyser(
            self.valeur("noyau", "vide"),
            self.racine,
            {"base", "web"},
            ["base", "web", PRECHARGEMENT],
        )
        self.assertEqual(
            analyse.json(),
            {
                "paths": 2,
                "modules": 2,
                "installed": 2,
                "unused_paths": [self.chemins["vide"]],
                "unused_modules": 0,
                "missing_paths": [],
                "installed_not_found": [],
                "server_wide_modules": ["base", "web", PRECHARGEMENT],
                "preload": True,
                "preload_path": None,
            },
        )


class TestLigneDeCommandeEtConfiguration(unittest.TestCase):
    def test_server_wide(self):
        cas = (
            ([], {}, (["base", "web"], "default")),
            (
                [],
                {"server_wide_modules": "None"},
                (["base", "web"], "default"),
            ),
            ([], {"server_wide_modules": ""}, (["base", "web"], "default")),
            (
                [],
                {"server_wide_modules": "base, web ,file_exemple"},
                (["base", "web", "file_exemple"], "config"),
            ),
            (
                ["./odoo-bin", "--load=base,x"],
                {"server_wide_modules": "base,web,y"},
                (["base", "x"], "argv"),
            ),
            (
                ["./odoo-bin", "--load", "base,web,z"],
                {},
                (["base", "web", "z"], "argv"),
            ),
        )
        for argv, config, attendu in cas:
            with self.subTest(argv=argv, config=config):
                self.assertEqual(addons_path.server_wide(argv, config), attendu)

    def test_addons_path_effectif(self):
        self.assertEqual(addons_path.addons_path_effectif([], {}), ("", ""))
        self.assertEqual(
            addons_path.addons_path_effectif([], {"addons_path": "/srv/a"}),
            ("/srv/a", "config"),
        )
        self.assertEqual(
            addons_path.addons_path_effectif(
                ["odoo-bin", "--addons-path=/srv/b"], {"addons_path": "/a"}
            ),
            ("/srv/b", "argv"),
        )

    def test_server_wide_avec_prechargement(self):
        self.assertEqual(
            addons_path.server_wide_avec_prechargement(["base", "web"]),
            ["base", "web", PRECHARGEMENT],
        )
        self.assertEqual(
            addons_path.server_wide_avec_prechargement(["file_exemple"]),
            ["base", "web", "file_exemple", PRECHARGEMENT],
        )
        self.assertEqual(
            addons_path.server_wide_avec_prechargement(["web", PRECHARGEMENT, "base"]),
            ["web", "base", PRECHARGEMENT],
        )


class TestRemplacerCle(unittest.TestCase):
    def test_remplace_la_ligne_et_garde_le_reste(self):
        texte = (
            "; en-tête\n[options]\n# addons_path = /ancien\n"
            "addons_path = /a,/b\nhttp_port = 8069 \n\n[autre]\n"
            "addons_path = /ne/pas/toucher\n"
        )
        nouveau = addons_path.remplacer_cle(texte, "addons_path", "/a")
        self.assertEqual(
            nouveau,
            texte.replace("addons_path = /a,/b\n", "addons_path = /a\n"),
        )
        self.assertEqual(options(nouveau)["addons_path"], "/a")

    def test_lignes_de_continuation_retirees(self):
        texte = "[options]\naddons_path = /a,\n    /b,\n\n    /c\nworkers = 2\n"
        nouveau = addons_path.remplacer_cle(texte, "addons_path", "/a,/c")
        self.assertEqual(nouveau, "[options]\naddons_path = /a,/c\nworkers = 2\n")
        self.assertEqual(options(nouveau)["workers"], "2")

    def test_cle_absente_ajoutee_apres_options(self):
        texte = "[options]\nworkers = 2\n"
        nouveau = addons_path.remplacer_cle(texte, "server_wide_modules", "base,web")
        self.assertEqual(
            nouveau,
            "[options]\nserver_wide_modules = base,web\nworkers = 2\n",
        )

    def test_sans_section_options(self):
        nouveau = addons_path.remplacer_cle("", "server_wide_modules", "base")
        self.assertEqual(options(nouveau)["server_wide_modules"], "base")

    def test_fin_de_ligne_windows_et_casse(self):
        texte = "[options]\r\nServer_Wide_Modules : base\r\nworkers = 2\r\n"
        nouveau = addons_path.remplacer_cle(texte, "server_wide_modules", "base,web")
        self.assertEqual(
            nouveau,
            "[options]\r\nserver_wide_modules = base,web\r\nworkers = 2\r\n",
        )

    def test_en_tete_sans_fin_de_ligne(self):
        nouveau = addons_path.remplacer_cle("[options]", "workers", "2")
        self.assertEqual(nouveau, "[options]\nworkers = 2\n")

    def test_cles_indentees(self):
        """configparser lit une clé indentée comme une clé : remplacée à
        son retrait, ou ajoutée à celui de la première clé, chaque autre
        clé garde sa valeur."""
        texte = (
            "[options]\n  addons_path = /a,\n      /b\n"
            "  server_wide_modules = base,web\n  db_name = exemple_db\n"
        )
        for cle, valeur in (
            ("server_wide_modules", "base,web,module_exemple"),
            ("addons_path", "/a"),
            ("workers", "2"),
        ):
            with self.subTest(cle=cle):
                nouveau = addons_path.remplacer_cle(texte, cle, valeur)
                attendu = dict(options(texte), **{cle: valeur})
                self.assertEqual(options(nouveau), attendu)
                self.assertIn(f"  {cle} = {valeur}\n", nouveau)

    def test_continuation_selon_le_retrait_de_la_cle(self):
        """Une ligne n'est la continuation d'une clé que plus indentée
        qu'elle : `db_name`, moins indentée que `addons_path`, reste une
        clé, et la remplacer ne touche pas la précédente."""
        texte = "[options]\n    addons_path = /a\n  db_name = exemple_db\n"
        nouveau = addons_path.remplacer_cle(texte, "db_name", "autre_db")
        self.assertEqual(options(nouveau), {"addons_path": "/a", "db_name": "autre_db"})


class TestModulesDuDossier(Arbre):
    def test_manifestes_et_dossier_illisible(self):
        self.assertEqual(
            addons_path.modules_du_dossier(self.chemins["depot_b"]),
            ["module_b1"],
        )
        self.assertEqual(
            addons_path.modules_du_dossier(self.chemins["ancien"]),
            ["module_ancien"],
        )
        self.assertEqual(
            addons_path.modules_du_dossier(os.path.join(self.racine, "absent")),
            [],
        )


if __name__ == "__main__":
    unittest.main()
