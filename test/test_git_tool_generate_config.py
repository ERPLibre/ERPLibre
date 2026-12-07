#!/usr/bin/env python3
# © 2026 TechnoLibre (http://www.technolibre.ca)
# License AGPL-3.0 or later (http://www.gnu.org/licenses/agpl)
"""GitTool.generate_generate_config : chaque chemin entre une seule fois
dans addons_path.

La ligne d'en-tête porte déjà odoo<V>/addons/addons ; un manifeste qui
déclare ce chemin ne doit pas le réécrire dans la liste des dépôts. Le
fichier réécrit est une copie réduite de script/generate_config.sh, dans un
dossier jetable ; les dépôts viennent d'un get_repo_info remplacé.
"""

import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

RACINE = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(RACINE))

from script.git.git_tool import GitTool  # noqa: E402

GABARIT = """\
printf "addons_path = ancien," >> "${EL_CONFIG_FILE}"

if [[ ${EL_MINIMAL_ADDONS} = "False" ]]; then
    printf "${EL_HOME_ODOO_PROJECT}/addons/ancien," >> "${EL_CONFIG_FILE}"
fi
"""


class TestAddonsPathSansDoublon(unittest.TestCase):
    def generer(self, chemins, **kwargs):
        """Réécrit le gabarit pour les dépôts `chemins` ; rend le
        addons_path que le script écrirait, une entrée par élément."""
        with tempfile.TemporaryDirectory() as racine:
            os.makedirs(os.path.join(racine, "script"))
            fichier = os.path.join(racine, "script", "generate_config.sh")
            Path(fichier).write_text(GABARIT)
            outil = GitTool.__new__(GitTool)
            with (
                mock.patch.object(
                    GitTool,
                    "odoo_version_long",
                    new_callable=mock.PropertyMock,
                    return_value="odoo18.0",
                ),
                mock.patch.object(
                    GitTool,
                    "get_repo_info",
                    return_value=[{"path": c} for c in chemins],
                ),
                mock.patch("sys.stdout"),
            ):
                outil.generate_generate_config(repo_path=racine, **kwargs)
            texte = Path(fichier).read_text()
        env = {
            "EL_HOME": "/r",
            "EL_ODOO_VERSION": "18.0",
            "EL_HOME_ODOO": "/r/odoo18.0/odoo",
            "EL_HOME_ODOO_PROJECT": "/r/odoo18.0",
        }
        entrees = []
        for ligne in texte.splitlines():
            ligne = ligne.strip()
            if not ligne.startswith('printf "'):
                continue
            valeur = ligne[len('printf "') :].split('"', 1)[0]
            valeur = valeur.replace("addons_path = ", "")
            for nom, chemin in env.items():
                valeur = valeur.replace(f"${{{nom}}}", chemin)
            entrees += [e for e in valeur.split(",") if e]
        return entrees

    def test_addons_addons_declared_by_a_manifest_appears_once(self):
        entrees = self.generer(
            [
                "odoo18.0/addons/OCA_sign",
                "odoo18.0/addons/addons",
                "odoo18.0/addons/OCA_web",
            ]
        )
        self.assertEqual(entrees.count("/r/odoo18.0/addons/addons"), 1)
        self.assertIn("/r/odoo18.0/addons/OCA_sign", entrees)
        self.assertEqual(len(entrees), len(set(entrees)))

    def test_without_the_odoo_header_the_manifest_path_stays(self):
        entrees = self.generer(["odoo18.0/addons/addons"], ignore_odoo_path=True)
        self.assertEqual(entrees, ["/r/odoo18.0/addons/addons"])

    def test_an_extra_path_already_listed_is_not_repeated(self):
        entrees = self.generer(
            ["odoo18.0/addons/OCA_sign"],
            extra_path="/x/extra,/x/extra",
        )
        self.assertEqual(entrees.count("/x/extra"), 1)

    def test_a_repository_listed_twice_appears_once(self):
        entrees = self.generer(["odoo18.0/addons/OCA_sign", "odoo18.0/addons/OCA_sign"])
        self.assertEqual(entrees.count("/r/odoo18.0/addons/OCA_sign"), 1)


PUBLIC = """<manifest>
    <project name="sign.git" path="odoo18.0/addons/OCA_sign" groups="addons,odoo18.0" />
</manifest>
"""
PRIVE = """<manifest>
    <project name="m.git" path="odoo18.0/addons/Exemple_m" groups="addons,odoo18.0" />
    <project name="sign.git" path="odoo18.0/addons/OCA_sign" groups="addons,odoo18.0" />
</manifest>
"""


class TestDepotsPrives(unittest.TestCase):
    """Un dépôt que seul un manifeste privé déclare n'entre pas dans
    script/generate_config.sh, suivi et public, mais dans le fichier ignoré
    private/conf/addons_path_private.txt, que le script lit."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.racine = self.tmp.name
        for chemin, texte in (
            ("script/generate_config.sh", GABARIT),
            ("manifest/git_manifest_odoo18.0.xml", PUBLIC),
            ("private/manifest/git_manifest_private_odoo18.0.xml", PRIVE),
            (
                "private/default_git_manifest.csv",
                '"filepath"\nprivate/manifest/git_manifest_private_odoo18.0.xml\n',
            ),
        ):
            os.makedirs(
                os.path.join(self.racine, os.path.dirname(chemin)), exist_ok=True
            )
            Path(self.racine, chemin).write_text(texte)
        self.prive = Path(self.racine, "private", "conf", "addons_path_private.txt")

    def generer(self, chemins):
        outil = GitTool.__new__(GitTool)
        with (
            mock.patch.object(
                GitTool,
                "odoo_version_long",
                new_callable=mock.PropertyMock,
                return_value="odoo18.0",
            ),
            mock.patch.object(
                GitTool, "get_repo_info", return_value=[{"path": c} for c in chemins]
            ),
            mock.patch.object(GitTool, "get_manifest_file", return_value=""),
            mock.patch("sys.stdout"),
        ):
            outil.generate_generate_config(repo_path=self.racine)
        return Path(self.racine, "script", "generate_config.sh").read_text()

    def test_a_private_only_repository_goes_to_the_ignored_file(self):
        texte = self.generer(["odoo18.0/addons/OCA_sign", "odoo18.0/addons/Exemple_m"])
        self.assertNotIn("Exemple_m", texte)
        # Déclaré aussi par manifest/, OCA_sign reste dans le fichier suivi.
        self.assertIn("addons/OCA_sign", texte)
        self.assertEqual(self.prive.read_text(), "odoo18.0/addons/Exemple_m\n")

    def test_the_ignored_file_goes_when_no_private_repository_remains(self):
        self.generer(["odoo18.0/addons/Exemple_m"])
        self.assertTrue(self.prive.exists())
        self.generer(["odoo18.0/addons/OCA_sign"])
        self.assertFalse(self.prive.exists())

    def non_fusionnes(self, fusion):
        """private_paths_not_merged() avec `fusion` pour manifeste fusionné."""
        fichier = Path(self.racine, "erplibre_manifest.xml")
        fichier.write_text(fusion)
        outil = GitTool.__new__(GitTool)
        with (
            mock.patch.object(
                GitTool,
                "odoo_version_long",
                new_callable=mock.PropertyMock,
                return_value="odoo18.0",
            ),
            mock.patch.object(GitTool, "get_manifest_file", return_value=str(fichier)),
        ):
            return outil.private_paths_not_merged(self.racine)

    def test_a_private_repository_missing_from_the_merge_is_named(self):
        # La fusion d'avant l'ajout au manifeste privé : publique seulement.
        self.assertEqual(self.non_fusionnes(PUBLIC), ["odoo18.0/addons/Exemple_m"])

    def test_a_merged_private_repository_is_not_named(self):
        self.assertEqual(self.non_fusionnes(PRIVE), [])

    def test_generate_config_reads_the_ignored_file(self):
        # Le bloc de script/generate_config.sh qui lit le fichier, lancé seul.
        script = Path(RACINE, "script", "generate_config.sh").read_text()
        debut = script.index('EL_ADDONS_PATH_PRIVATE="')
        fin = script.index("\nfi\n", debut) + 4
        self.prive.parent.mkdir(parents=True)
        self.prive.write_text("odoo18.0/addons/Exemple_m\nodoo18.0/addons/Exemple_n")
        config = Path(self.racine, "config.conf")
        sortie = subprocess.run(
            ["bash", "-c", script[debut:fin]],
            env={
                "EL_HOME": self.racine,
                "EL_MINIMAL_ADDONS": "False",
                "EL_CONFIG_FILE": str(config),
                "PATH": os.environ["PATH"],
            },
            capture_output=True,
            text=True,
        )
        self.assertEqual(sortie.returncode, 0, sortie.stderr)
        self.assertEqual(
            config.read_text(),
            f"{self.racine}/odoo18.0/addons/Exemple_m,"
            f"{self.racine}/odoo18.0/addons/Exemple_n,",
        )


class TestGroupeDeVersion(unittest.TestCase):
    def test_a_project_without_the_version_group_is_named(self):
        with tempfile.TemporaryDirectory() as racine:
            manifeste = Path(racine, "local.xml")
            manifeste.write_text(
                "<manifest>"
                '<project name="a.git" path="odoo18.0/addons/A" groups="addons,odoo18.0"/>'
                '<project name="b.git" path="odoo18.0/addons/B"/>'
                '<project name="c.git" path="odoo18.0/addons/C" groups="addons"/>'
                '<project name="d.git" path="odoo17.0/addons/D" groups="odoo17.0"/>'
                "</manifest>"
            )
            outil = GitTool.__new__(GitTool)
            with (
                mock.patch.object(
                    GitTool,
                    "odoo_version_long",
                    new_callable=mock.PropertyMock,
                    return_value="odoo18.0",
                ),
                mock.patch.object(
                    GitTool, "get_manifest_file", return_value=str(manifeste)
                ),
            ):
                self.assertEqual(
                    outil.paths_without_version_group(racine),
                    ["odoo18.0/addons/B", "odoo18.0/addons/C"],
                )

    def test_the_generation_warns_for_it(self):
        with tempfile.TemporaryDirectory() as racine:
            os.makedirs(os.path.join(racine, "script"))
            Path(racine, "script", "generate_config.sh").write_text(GABARIT)
            outil = GitTool.__new__(GitTool)
            with (
                mock.patch.object(
                    GitTool,
                    "odoo_version_long",
                    new_callable=mock.PropertyMock,
                    return_value="odoo18.0",
                ),
                mock.patch.object(
                    GitTool,
                    "paths_without_version_group",
                    return_value=["odoo18.0/addons/B"],
                ),
                mock.patch.object(GitTool, "get_repo_info", return_value=[]),
                mock.patch("builtins.print") as imprime,
            ):
                outil.generate_generate_config(repo_path=racine)
        texte = " ".join(str(a) for appel in imprime.call_args_list for a in appel.args)
        self.assertIn("odoo18.0/addons/B", texte)
        self.assertIn('groups="addons,odoo18.0"', texte)


if __name__ == "__main__":
    unittest.main()
