#!/usr/bin/env python3
# © 2026 TechnoLibre (http://www.technolibre.ca)
# License AGPL-3.0 or later (http://www.gnu.org/licenses/agpl)
"""Les skills `.claude/skills/erplibre-*` ne citent que ce qui existe.

Une skill est lue par un agent qui exécute ce qu'elle dit : une cible make
disparue, un script renommé ou un chemin `addons/` à la racine le font
échouer, ou chercher au mauvais endroit. Ces tests lisent chaque SKILL.md
et gardent :

- le frontmatter : `name` égal au nom du dossier, une `description` ;
- chaque `make <cible>` a une ligne `<cible>:` dans `Makefile` ou un
  `conf/make.*.Makefile` (une cible définie dans un bloc de la skill
  elle-même, un exemple de `private/make.private.Makefile`, compte aussi) ;
- chaque chemin `script/…`, `conf/…`, `doc/…`, `docker/…` ou `test/…`
  existe ; un chemin qui se poursuit par un gabarit (`<V>`, `*`) est un
  modèle et n'est pas vérifié ;
- aucun chemin ne commence par `addons/` : les dépôts sont sous
  `odoo<V>/addons/`. Seul l'argument `-d` de new_project.py s'écrit ainsi,
  le script le réécrit en `odoo<V>/addons/` ;
- chaque skill `erplibre-…` nommée par une autre existe ;
- git n'ignore aucun SKILL.md d'ERPLibre, contrairement au texte des
  skills d'Odoo.
"""

import os
import re
import shutil
import subprocess
import unittest
from pathlib import Path

RACINE = Path(__file__).resolve().parents[1]
SKILLS = RACINE / ".claude" / "skills"
ENV_GIT = dict(os.environ, GIT_CONFIG_NOSYSTEM="1", GIT_CONFIG_GLOBAL=os.devnull)

# Un caractère qui fait d'un chemin ou d'une cible un gabarit à compléter.
GABARIT = "<*{…$"

# Une commande : en début de ligne, entre accents graves, après && ou ;.
# Le mot « make » d'une phrase n'est pas une commande.
CIBLE_MAKE = re.compile(
    r"(?:^[ \t]*|`|&&[ \t]*|;[ \t]*)make\s+(?:-n\s+)?([a-z][\w-]*)", re.MULTILINE
)
CIBLE_DEFINIE = re.compile(r"^([a-z][\w-]*)\s*:", re.MULTILINE)
CHEMIN = re.compile(r"(?<![\w/.$-])(?:\./)?((?:script|conf|doc|docker|test)/[\w./-]*)")
CHEMIN_ADDONS = re.compile(r"(?<![\w/.$<>-])addons/")
ARGUMENT_NEW_PROJECT = re.compile(r"(?:-d|--directory)\s+$")
SKILL_NOMMEE = re.compile(r"(?<![\w/.-])(erplibre-[a-z][a-z0-9-]*[a-z0-9])")


def skills():
    """{nom: texte} de chaque .claude/skills/erplibre-*/SKILL.md."""
    return {
        dossier.name: (dossier / "SKILL.md").read_text(encoding="utf-8")
        for dossier in sorted(SKILLS.glob("erplibre-*"))
        if (dossier / "SKILL.md").is_file()
    }


def frontmatter(texte):
    """Les clés de premier niveau du frontmatter YAML, en texte brut."""
    if not texte.startswith("---\n"):
        return {}
    bloc = texte[4 : texte.index("\n---", 4)]
    cles = {}
    cle = None
    for ligne in bloc.splitlines():
        trouve = re.match(r"^([\w-]+):\s*(.*)$", ligne)
        if trouve:
            cle = trouve.group(1)
            cles[cle] = trouve.group(2).strip()
        elif cle and ligne.startswith(" "):
            cles[cle] = (cles[cle] + " " + ligne.strip()).strip()
    return cles


def cibles_du_depot():
    """Les cibles qu'une ligne `cible:` définit dans les Makefile suivis."""
    fichiers = [RACINE / "Makefile", *sorted((RACINE / "conf").glob("make.*.Makefile"))]
    cibles = set()
    for fichier in fichiers:
        cibles.update(CIBLE_DEFINIE.findall(fichier.read_text(encoding="utf-8")))
    return cibles


def suivi_d_un_gabarit(texte, fin):
    return fin < len(texte) and texte[fin] in GABARIT


def cibles_citees(texte):
    """Les cibles de `make <cible>`, hors gabarits (`make switch_odoo_<V>`)."""
    return {
        trouve.group(1)
        for trouve in CIBLE_MAKE.finditer(texte)
        if not suivi_d_un_gabarit(texte, trouve.end(1))
    }


def chemins_cites(texte):
    """Les chemins du dépôt cités, sans ponctuation finale ni gabarit."""
    chemins = set()
    for trouve in CHEMIN.finditer(texte):
        if suivi_d_un_gabarit(texte, trouve.end(1)):
            continue
        chemin = trouve.group(1).rstrip(".,;:")
        if chemin.count("/") >= 1 and chemin.rstrip("/") not in (
            "script",
            "conf",
            "doc",
            "docker",
            "test",
        ):
            chemins.add(chemin)
    return chemins


def chemins_addons_a_la_racine(texte):
    """Les lignes qui citent un chemin commençant par `addons/`."""
    fautives = []
    for trouve in CHEMIN_ADDONS.finditer(texte):
        debut_ligne = texte.rfind("\n", 0, trouve.start()) + 1
        avant = texte[debut_ligne : trouve.start()]
        if ARGUMENT_NEW_PROJECT.search(avant):
            continue
        fin_ligne = texte.find("\n", trouve.start())
        fautives.append(texte[debut_ligne : fin_ligne if fin_ligne >= 0 else None])
    return fautives


class Extraction(unittest.TestCase):
    """Les motifs eux-mêmes, sur des textes inventés."""

    def test_cible_et_gabarit(self):
        texte = (
            "`make run` puis `make -n repo_sync`, `make switch_odoo_<V>`, `make ssh_*`"
        )
        self.assertEqual(cibles_citees(texte), {"run", "repo_sync"})

    def test_cible_hors_commande(self):
        texte = "le Makefile, make.private.Makefile, une commande make ou un script"
        self.assertEqual(cibles_citees(texte), set())

    def test_cible_en_debut_de_ligne_ou_coupee(self):
        texte = "make config_gen_all\n  make repo_sync  # x\n`make\n  repo_freeze`"
        self.assertEqual(
            cibles_citees(texte), {"config_gen_all", "repo_sync", "repo_freeze"}
        )

    def test_skill_nommee(self):
        texte = "voir erplibre-doc-i18n ; .venv.$(cat .erplibre-version)"
        self.assertEqual(SKILL_NOMMEE.findall(texte), ["erplibre-doc-i18n"])

    def test_chemin_ponctuation_et_gabarit(self):
        texte = (
            "voir `script/test/README.md`. Puis doc/GIT_REPO.md, et "
            "script/nginx/template_nginx_*odoo_<V>.txt ou doc/<X>.base.md"
        )
        self.assertEqual(
            chemins_cites(texte), {"script/test/README.md", "doc/GIT_REPO.md"}
        )

    def test_chemin_dans_un_autre_chemin(self):
        texte = "odoo18.0/addons/R/m/tests/test_x.py et ./script/make.sh"
        self.assertEqual(chemins_cites(texte), {"script/make.sh"})

    def test_addons_a_la_racine(self):
        texte = (
            "cd addons/OCA_web\n"
            "odoo18.0/addons/OCA_web\n"
            "new_project.py -d addons/Org_depot -m mod\n"
            "odoo<V>/addons/addons\n"
        )
        self.assertEqual(chemins_addons_a_la_racine(texte), ["cd addons/OCA_web"])

    def test_frontmatter_en_bloc(self):
        texte = "---\nname: x\ndescription: >-\n  a b\n  c\n---\ncorps\n"
        self.assertEqual(frontmatter(texte), {"name": "x", "description": ">- a b c"})


class Skills(unittest.TestCase):
    """Les vraies skills d'ERPLibre, contre le dépôt tel qu'il est."""

    @classmethod
    def setUpClass(cls):
        cls.skills = skills()
        cls.cibles = cibles_du_depot()

    def test_il_y_a_des_skills(self):
        for nom in (
            "erplibre-commands",
            "erplibre-database",
            "erplibre-private-project",
            "erplibre-git-repo",
            "erplibre-code-generator",
            "erplibre-deployment",
            "erplibre-doc-i18n",
        ):
            self.assertIn(nom, self.skills)

    def test_frontmatter(self):
        for nom, texte in self.skills.items():
            with self.subTest(skill=nom):
                cles = frontmatter(texte)
                self.assertEqual(cles.get("name"), nom)
                self.assertGreater(len(cles.get("description", "")), 40)

    def test_chaque_cible_make_existe(self):
        for nom, texte in self.skills.items():
            locales = set(CIBLE_DEFINIE.findall(texte))
            for cible in sorted(cibles_citees(texte)):
                with self.subTest(skill=nom, cible=cible):
                    self.assertTrue(cible in self.cibles | locales, cible)

    def test_chaque_chemin_existe(self):
        for nom, texte in self.skills.items():
            for chemin in sorted(chemins_cites(texte)):
                with self.subTest(skill=nom, chemin=chemin):
                    self.assertTrue((RACINE / chemin).exists(), chemin)

    def test_aucun_chemin_addons_a_la_racine(self):
        for nom, texte in self.skills.items():
            with self.subTest(skill=nom):
                self.assertEqual(chemins_addons_a_la_racine(texte), [])

    def test_chaque_skill_nommee_existe(self):
        for nom, texte in self.skills.items():
            for nommee in sorted(set(SKILL_NOMMEE.findall(texte))):
                with self.subTest(skill=nom, nommee=nommee):
                    self.assertTrue(nommee in self.skills, nommee)

    @unittest.skipUnless(shutil.which("git"), "git absent")
    def test_git_n_ignore_aucune_skill(self):
        for nom in self.skills:
            chemin = f".claude/skills/{nom}/SKILL.md"
            fait = subprocess.run(
                ["git", "-C", str(RACINE), "check-ignore", "--no-index", "-q", chemin],
                capture_output=True,
                env=ENV_GIT,
            )
            if fait.returncode not in (0, 1):
                self.skipTest("pas un dépôt git")
            with self.subTest(skill=nom):
                self.assertEqual(fait.returncode, 1, chemin)


if __name__ == "__main__":
    unittest.main()
