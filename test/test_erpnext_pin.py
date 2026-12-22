#!/usr/bin/env python3
# © 2026 TechnoLibre (http://www.technolibre.ca)
# License AGPL-3.0 or later (http://www.gnu.org/licenses/agpl)
"""Relever l'épinglage d'ERPNext sur GitHub.

Un réseau simulé rend des sorties de git ls-remote et des manifestes aux
étiquettes inventées v16.9x ; le fichier d'épinglage est une copie de
celui du dépôt. Ce qui se garde :
- dump_pin réécrit le fichier du dépôt à l'octet près : un relevé sans
  changement ne produit aucun diff ;
- une étiquette annotée se résout par sa forme pelée ^{} ; les
  préversions et les autres séries ne comptent pas ;
- frappe prend sa dernière étiquette ; erpnext et chaque optionnelle la
  plus récente dont [tool.bench.frappe-dependencies] admet les versions
  retenues, jamais plus ancienne que l'épinglage ;
- les dépendances git et les archives yarn se relisent dans les
  manifestes, celles d'une optionnelle qu'aucun manifeste ne déclare
  restent ;
- sans --apply, le diff s'affiche, rien ne s'écrit et le code vaut 3 ;
  avec, le fichier écrit se relit par parse_pin ;
- un réseau muet refuse sans rien écrire.
"""

import contextlib
import io
import json
import shutil
import sys
import tempfile
import unittest
from pathlib import Path

RACINE = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(RACINE))

from script.erpnext import lib_erpnext, pin  # noqa: E402

PIN = RACINE / "conf" / "supported_version_erpnext.json"


def sha(n):
    return f"{n:040x}"


def ls_remote(*etiquettes, annotees=()):
    lignes = []
    for i, tag in enumerate(etiquettes, start=1):
        lignes.append(f"{sha(i)}\trefs/tags/{tag}")
        if tag in annotees:
            lignes.append(f"{sha(1000 + i)}\trefs/tags/{tag}^{{}}")
    return "\n".join(lignes) + "\n"


def pyproject(**deps):
    lignes = [
        "[project]",
        'name = "x"',
        "",
        "[tool.bench.frappe-dependencies]",
    ]
    lignes += [f'{app} = "{spec}"' for app, spec in deps.items()]
    return "\n".join(lignes) + "\n"


class Reseau:
    """tags : {app: sortie de ls-remote} ; fichiers : {(app, tag, chemin):
    texte} ; muet : aucune réponse."""

    def __init__(self, tags, fichiers=None, muet=False):
        self.tags_, self.fichiers = tags, fichiers or {}
        self.muet = muet

    def tags(self, app):
        return None if self.muet else self.tags_.get(app)

    def raw(self, app, tag, path):
        return self.fichiers.get((app, tag, path))


class Fonctions(unittest.TestCase):
    def test_format_du_fichier(self):
        texte = PIN.read_text()
        self.assertEqual(pin.dump_pin(json.loads(texte)) + "\n", texte)

    def test_etiquettes_pelees_et_filtrees(self):
        sortie = ls_remote(
            "v16.1.0",
            "v16.2.0",
            "v16.3.0-beta.1",
            "v15.9.0",
            "v16.2.0-rc.1",
            annotees=("v16.2.0",),
        )
        found = pin.series_tags(sortie, "16")
        self.assertEqual(set(found), {"v16.1.0", "v16.2.0"})
        self.assertEqual(found["v16.2.0"], sha(1002))
        self.assertEqual(pin.newest_first(found), ["v16.2.0", "v16.1.0"])
        self.assertEqual(pin.newest_first(found, "v16.2.0"), ["v16.2.0"])

    def test_contraintes(self):
        self.assertTrue(pin.satisfies("v16.60.0", ">=16.60.0,<17.0.0"))
        self.assertFalse(pin.satisfies("v16.59.9", ">=16.60.0,<17.0.0"))
        self.assertFalse(pin.satisfies("v17.0.0", ">=16.60.0,<17.0.0"))
        self.assertTrue(pin.satisfies("v16.1", ">=16.1.0"))
        with self.assertRaises(pin.PinUpdateError):
            pin.satisfies("v16.1.0", "~=16.1")

    def test_section_de_dependances(self):
        texte = (
            pyproject(frappe=">=16.0.0,<17.0.0")
            + '\n[tool.x]\nerpnext = "1"\n'
        )
        self.assertEqual(
            pin.frappe_dependencies(texte), {"frappe": ">=16.0.0,<17.0.0"}
        )
        self.assertEqual(pin.frappe_dependencies(None), {})

    def test_dependances_des_manifestes(self):
        paquet = json.dumps(
            {
                "repository": "git+https://github.com/frappe/frappe.git",
                "dependencies": {
                    "a": "git+https://github.com/Exemple/Paquet.git#v1",
                    "b": "github:exemple/ui#" + sha(7),
                    "c": "^1.0.0",
                },
            }
        )
        git, archives = pin.manifest_dependencies("package.json", paquet)
        self.assertEqual(git, {"exemple/paquet"})
        self.assertEqual(archives, {f"exemple/ui#{sha(7)}"})
        projet = (
            'deps = ["x @ git+https://github.com/exemple/outil@'
            + sha(8)
            + '"]'
        )
        git, _a = pin.manifest_dependencies("pyproject.toml", projet)
        self.assertEqual(git, {"exemple/outil"})


class Releve(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.racine = Path(tmp.name)
        (self.racine / "conf").mkdir()
        shutil.copy(PIN, self.racine / "conf")
        self.actuel = lib_erpnext.read_pin(str(RACINE), "16")

    def fichier(self):
        return self.racine / "conf" / PIN.name

    def reseau_identique(self):
        """Le réseau qui rend exactement l'épinglage du dépôt."""
        p = self.actuel
        tags, fichiers = {}, {}
        for app in ("frappe", "erpnext", *p["apps"]):
            ref = lib_erpnext.app_ref(p, app)
            tags[app] = f"{ref['commit']}\trefs/tags/{ref['tag']}\n"
        fichiers[("frappe", p["frappe"]["tag"], "package.json")] = json.dumps(
            {
                "dependencies": {
                    repo.split("/")[1]: f"git+https://github.com/{repo}.git"
                    for repo in p["git_dependencies"]
                }
            }
        )
        fichiers[("frappe", p["frappe"]["tag"], "ui/package.json")] = (
            json.dumps(
                {
                    "dependencies": {
                        f"t{i}": f"github:{t}"
                        for i, t in enumerate(p["tarball_dependencies"])
                    }
                }
            )
        )
        return tags, fichiers

    def relever(self, net, *argv):
        tampon = io.StringIO()
        with contextlib.redirect_stdout(tampon):
            code = pin.main(["update", *argv], root=str(self.racine), net=net)
        return code, tampon.getvalue()

    def test_rien_a_changer(self):
        tags, fichiers = self.reseau_identique()
        avant = self.fichier().read_text()
        code, sortie = self.relever(Reseau(tags, fichiers), "--apply")
        self.assertEqual(code, 0, sortie)
        self.assertNotIn("@@", sortie)
        self.assertEqual(self.fichier().read_text(), avant)

    def test_frappe_plus_recent_essai_a_blanc(self):
        tags, fichiers = self.reseau_identique()
        neuf = "v16.99.0"
        tags["frappe"] += f"{sha(99)}\trefs/tags/{neuf}\n"
        for chemin in ("package.json", "ui/package.json"):
            fichiers[("frappe", neuf, chemin)] = fichiers[
                ("frappe", self.actuel["frappe"]["tag"], chemin)
            ]
        avant = self.fichier().read_text()
        code, sortie = self.relever(Reseau(tags, fichiers), "--dry-run")
        self.assertEqual(code, pin.PENDING)
        self.assertIn(f'+                "tag": "{neuf}"', sortie)
        self.assertEqual(self.fichier().read_text(), avant)
        code, sortie = self.relever(Reseau(tags, fichiers), "--apply")
        self.assertEqual(code, 0, sortie)
        ecrit = lib_erpnext.read_pin(str(self.racine), "16")
        self.assertEqual(ecrit["frappe"], {"tag": neuf, "commit": sha(99)})
        self.assertEqual(ecrit["erpnext"], self.actuel["erpnext"])
        self.assertEqual(
            ecrit["git_dependencies"], self.actuel["git_dependencies"]
        )
        self.assertEqual(
            ecrit["apps"]["crm"].get("git_dependencies"),
            self.actuel["apps"]["crm"].get("git_dependencies"),
        )

    def test_contrainte_qui_retient_erpnext(self):
        tags, fichiers = self.reseau_identique()
        tag_e = self.actuel["erpnext"]["tag"]
        tags["erpnext"] += f"{sha(98)}\trefs/tags/v16.98.0\n"
        fichiers[("erpnext", "v16.98.0", "pyproject.toml")] = pyproject(
            frappe=">=16.99.0,<17.0.0"
        )
        fichiers[("erpnext", tag_e, "pyproject.toml")] = pyproject(
            frappe=">=16.0.0,<17.0.0"
        )
        code, sortie = self.relever(Reseau(tags, fichiers), "--apply")
        self.assertEqual(code, 0, sortie)
        ecrit = lib_erpnext.read_pin(str(self.racine), "16")
        self.assertEqual(ecrit["erpnext"]["tag"], tag_e)

    def test_aucune_version_ne_s_accorde(self):
        tags, fichiers = self.reseau_identique()
        tag_h = self.actuel["apps"]["hrms"]["tag"]
        fichiers[("hrms", tag_h, "pyproject.toml")] = pyproject(
            erpnext=">=16.99.0,<17.0.0"
        )
        avant = self.fichier().read_text()
        code, sortie = self.relever(Reseau(tags, fichiers), "--apply")
        self.assertEqual(code, 1)
        self.assertIn("hrms", sortie)
        self.assertEqual(self.fichier().read_text(), avant)

    def test_reseau_muet(self):
        avant = self.fichier().read_text()
        code, sortie = self.relever(Reseau({}, muet=True), "--apply")
        self.assertEqual(code, 1)
        self.assertEqual(self.fichier().read_text(), avant)

    def test_affichage(self):
        tags, _f = self.reseau_identique()
        tampon = io.StringIO()
        with contextlib.redirect_stdout(tampon):
            code = pin.main(["show"], root=str(self.racine), net=Reseau(tags))
        self.assertEqual(code, 0)
        self.assertIn(self.actuel["frappe"]["tag"], tampon.getvalue())


if __name__ == "__main__":
    unittest.main()
