#!/usr/bin/env python3
# © 2026 TechnoLibre (http://www.technolibre.ca)
# License AGPL-3.0 or later (http://www.gnu.org/licenses/agpl)
"""format_addon.py lit-il la norme que chaque dépôt déclare ?

Chaque cas bâtit un dépôt factice sous un dossier temporaire
(odoo18.0/addons/<dépôt>, git init) et remplace le localisateur d'outils :
aucun réseau, aucun venv installé. Les passes réelles empruntent le ruff,
le black et l'isort de .venv.erplibre ; le profil OCA est alors recopié à
la version de ce ruff, puisque le vrai refuse toute autre version que la
sienne.
"""

import importlib.util
import io
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import textwrap
import unittest
from unittest import mock

RACINE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(RACINE, "script", "maintenance"))

import format_addon as fa  # noqa: E402

RUFF = os.path.join(RACINE, ".venv.erplibre", "bin", "ruff")
ENV_GIT = {
    "GIT_AUTHOR_NAME": "Essai",
    "GIT_AUTHOR_EMAIL": "essai@exemple.invalid",
    "GIT_COMMITTER_NAME": "Essai",
    "GIT_COMMITTER_EMAIL": "essai@exemple.invalid",
}

NODE_FICTIF = "/fictif/node"
ESLINT_FICTIF = "/fictif/node-eslint/node_modules/eslint/bin/eslint.js"
DOSSIER_ESLINT = "/fictif/node-eslint"
CACHE_FICTIF = "/fictif/cache"
PRETTIER = fa.prettier_installe(os.path.join(RACINE, "node_modules"))
NODE = shutil.which("node")

MAL_FORME = "x = {  'a':1 }\n"
IMPORTS_EN_DESORDRE = "import sys\nimport os\n\nprint(os, sys)\n"

PRECOMMIT_RUFF = """\
exclude: |
  (?x)
  # Fichiers générés
  ^setup/|/static/description/index\\.html$|
  /static/(src/)?lib/
repos:
  - repo: https://github.com/astral-sh/ruff-pre-commit
    rev: v{version}
    hooks:
      - id: ruff
        args: [--fix, --exit-non-zero-on-fix]
      - id: ruff-format
  - repo: https://github.com/OCA/pylint-odoo
    rev: v9.1.3
    hooks:
      - id: pylint_odoo
"""


def version_ruff():
    if not os.access(RUFF, os.X_OK):
        return None
    sortie = subprocess.run([RUFF, "--version"], capture_output=True, text=True).stdout
    trouve = re.search(r"(\d+\.\d+\.\d+)", sortie)
    return trouve.group(1) if trouve else None


VERSION_RUFF = version_ruff()


def module_present(nom):
    return importlib.util.find_spec(nom) is not None


class FauxOutils:
    """Un localisateur sans installation : les outils de .venv.erplibre,
    quelle que soit la version demandée."""

    def __init__(self, indisponibles=()):
        self.demandes = []
        self.indisponibles = set(indisponibles)
        self.hors_cache = set()

    def commande(self, outil, version, serie):
        self.demandes.append((outil, version, serie))
        if (outil, version) in self.hors_cache:
            raise fa.OutilHorsCache(
                outil,
                version,
                "absent du cache",
                f"python3 -m venv /cache/{outil}-{version}",
            )
        if (outil, version) in self.indisponibles:
            raise fa.OutilIndisponible(
                outil,
                version,
                "pas de réseau",
                f"python3 -m venv /cache/{outil}-{version}",
            )
        if outil == "ruff":
            return [RUFF]
        return [sys.executable, "-m", outil]

    def commande_eslint(self, paquets):
        """Un eslint fictif : rien ne le lance pour de vrai, l'exécuteur
        du test répond à sa place."""
        self.demandes.append(("eslint", dict(paquets), None))
        if ("eslint", paquets.get("eslint")) in self.indisponibles:
            raise fa.OutilIndisponible(
                "eslint",
                paquets.get("eslint"),
                "node introuvable dans le PATH",
                "installer Node.js et npm, puis : npm install --prefix /cache",
            )
        return [NODE_FICTIF, fa.PILE_NODE, ESLINT_FICTIF], DOSSIER_ESLINT

    def commande_prettier(self, paquets):
        """Le vrai prettier de node_modules d'ERPLibre pour {} ou ses
        versions ; toute autre manque au cache, rien ne s'installe."""
        self.demandes.append(("prettier", dict(paquets), None))
        return fa.LocalisateurOutils(
            racine=RACINE, cache=CACHE_FICTIF, installer=False
        ).commande_prettier(paquets)


class Enregistreur:
    """Lance git pour de vrai ; les outils aussi, ou les simule (code 0)
    quand REEL est faux. Garde chaque appel."""

    def __init__(self, reel=True):
        self.reel = reel
        self.appels = []

    def __call__(self, argv, cwd=None, entree=None):
        self.appels.append((list(argv), cwd))
        if argv[0] == "git" or self.reel:
            return fa.lancer(argv, cwd=cwd, entree=entree)
        return subprocess.CompletedProcess(argv, 0, "", "")

    def outils(self):
        return [(a, c) for a, c in self.appels if a[0] != "git"]

    def git(self):
        return [(a, c) for a, c in self.appels if a[0] == "git"]


class Base(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="format_addon_")
        self.addCleanup(shutil.rmtree, self.tmp, ignore_errors=True)
        self.addons = os.path.join(self.tmp, "odoo18.0", "addons")
        os.makedirs(self.addons)
        self.profil = os.path.join(self.tmp, "ruff.addons.toml")
        with open(os.path.join(RACINE, fa.PROFIL_OCA)) as source:
            texte = source.read()
        if VERSION_RUFF:
            texte = re.sub(
                r'required-version = "[^"]*"',
                f'required-version = "=={VERSION_RUFF}"',
                texte,
            )
        with open(self.profil, "w") as cible:
            cible.write(texte)
        self.outils = FauxOutils()
        self.enregistreur = Enregistreur()
        self.sortie = io.StringIO()
        self.erreurs = io.StringIO()

    def contexte(self, **autres):
        valeurs = dict(
            racine=RACINE,
            outils=self.outils,
            profil=self.profil,
            sortie=self.sortie,
            erreurs=self.erreurs,
            executer=self.enregistreur,
            cwd=self.tmp,
        )
        valeurs.update(autres)
        return fa.Contexte(**valeurs)

    def ecrire(self, racine, fichiers):
        for relatif, contenu in fichiers.items():
            chemin = os.path.join(racine, relatif)
            os.makedirs(os.path.dirname(chemin), exist_ok=True)
            with open(chemin, "w") as fichier:
                fichier.write(textwrap.dedent(contenu))

    def git(self, racine, *args):
        env = dict(os.environ, **ENV_GIT)
        for cle in fa.ENV_RETIREES:
            env.pop(cle, None)
        subprocess.run(
            ["git", "-C", racine, *args],
            check=True,
            capture_output=True,
            env=env,
        )

    def depot(self, nom, fichiers, commit=True, parent=None):
        racine = os.path.join(parent or self.addons, nom)
        os.makedirs(racine)
        self.git(racine, "init", "-q")
        self.ecrire(racine, fichiers)
        if commit:
            self.git(racine, "add", ".")
            self.git(racine, "commit", "-q", "-m", "initial")
        return racine

    def lancer(self, *argv, **autres):
        return fa.main(list(argv), contexte=self.contexte(**autres))

    def lire(self, chemin):
        with open(chemin) as fichier:
            return fichier.read()

    def sans_tmp(self, texte):
        """`texte` où le dossier temporaire du cas, absolu ou relatif à
        RACINE comme format_addon.py affiche le profil OCA, devient
        « <tmp> ». Son nom est aléatoire, sous un TMPDIR quelconque : une
        recherche de sous-chaîne y trouverait aussi le mot cherché, et le
        test échouerait au hasard d'un nom de répertoire."""
        for racine in (
            os.path.realpath(self.tmp),
            self.tmp,
            os.path.relpath(self.tmp, RACINE),
        ):
            texte = texte.replace(racine, "<tmp>")
        return texte

    def avec_ruff(self):
        if not VERSION_RUFF:
            self.skipTest("ruff absent de .venv.erplibre")


class TestPreCommitRuff(Base):
    """Règle 1 : le hook ruff fixe la version, la config et l'exclusion."""

    def construire(self):
        return self.depot(
            "depot_ruff",
            {
                ".pre-commit-config.yaml": PRECOMMIT_RUFF.format(version="0.6.8"),
                ".ruff.toml": 'target-version = "py310"\nfix = true\n',
                "mod/models/a.py": IMPORTS_EN_DESORDRE + MAL_FORME,
                "setup/mod/setup.py": MAL_FORME,
                "mod/static/lib/x.py": MAL_FORME,
                "mod/README.md": "```python\nx = {  'a':1 }\n```\n",
            },
        )

    def test_explication(self):
        depot = self.construire()
        self.assertEqual(self.lancer("--explain", depot), 0)
        texte = self.sortie.getvalue()
        self.assertIn("règle 1 — hook de formatage", texte)
        self.assertIn("ruff 0.6.8 — hook ruff-format ; config .ruff.toml", texte)
        self.assertIn("cible déclarée par la configuration", texte)
        self.assertIn("1 fichier(s)", texte)
        self.assertEqual(self.enregistreur.outils(), [])

    def test_appel_avec_config_et_exclusions(self):
        depot = self.construire()
        self.enregistreur.reel = False
        self.assertEqual(self.lancer(depot), 0)
        self.assertEqual({d[:2] for d in self.outils.demandes}, {("ruff", "0.6.8")})
        appels = self.enregistreur.outils()
        self.assertEqual([a[1] for a, _ in appels], ["check", "format"])
        for argv, cwd in appels:
            self.assertEqual(cwd, os.path.realpath(depot))
            self.assertIn("--force-exclude", argv)
            config = argv[argv.index("--config") + 1]
            self.assertEqual(config, os.path.join(cwd, ".ruff.toml"))
            # La cible déclarée par le dépôt prime : aucune n'est ajoutée.
            self.assertNotIn("--target-version", argv)
            fichiers = argv[argv.index("--") + 1 :]
            self.assertEqual(fichiers, ["mod/models/a.py"])
        check = appels[0][0]
        self.assertEqual(check[check.index("--select") + 1], "I")
        self.assertIn("--fix", check)

    def test_formatage_reel(self):
        self.avec_ruff()
        depot = self.construire()
        with open(os.path.join(depot, ".ruff.toml"), "a") as fichier:
            fichier.write(f'required-version = "=={VERSION_RUFF}"\n')
        self.assertEqual(self.lancer(depot), 0, self.erreurs.getvalue())
        self.assertEqual(
            self.lire(os.path.join(depot, "mod/models/a.py")),
            'import os\nimport sys\n\nprint(os, sys)\nx = {"a": 1}\n',
        )
        for intact in ("setup/mod/setup.py", "mod/static/lib/x.py"):
            self.assertEqual(self.lire(os.path.join(depot, intact)), MAL_FORME)
        self.assertIn("x = {  'a':1 }", self.lire(f"{depot}/mod/README.md"))
        self.assertIn("mod/models/a.py", self.sortie.getvalue())


class TestBlackIsort(Base):
    """Règle 1 avec black et isort ; un pyproject sans [tool.ruff] ni
    [tool.black] ne règle rien."""

    def construire(self):
        return self.depot(
            "depot_black_isort",
            {
                ".pre-commit-config.yaml": """\
                    repos:
                      - repo: https://github.com/PyCQA/isort
                        rev: 5.13.2
                        hooks:
                          - id: isort
                      - repo: https://github.com/psf/black
                        rev: 24.4.2
                        hooks:
                          - id: black
                            args: ["--line-length=100"]
                            exclude: ^mod/lib/
                      - repo: https://github.com/PyCQA/flake8
                        rev: 7.0.0
                        hooks:
                          - id: flake8
                    """,
                ".isort.cfg": "[settings]\nprofile = black\n",
                ".flake8": "[flake8]\nmax-line-length = 100\n",
                "pyproject.toml": "[build-system]\nrequires = []\n",
                "mod/a.py": IMPORTS_EN_DESORDRE
                + "y = ["
                + ", ".join(f"'v{i}'" for i in range(14))
                + "]\n",
                "mod/lib/b.py": MAL_FORME,
            },
        )

    def test_explication(self):
        depot = self.construire()
        self.assertEqual(self.lancer("--explain", depot), 0)
        texte = self.sortie.getvalue()
        self.assertIn("isort 5.13.2 — hook isort ; config .isort.cfg", texte)
        self.assertIn("black 24.4.2 — hook black ; config aucune", texte)
        self.assertNotIn("résiduel", texte)

    def test_appels(self):
        depot = self.construire()
        self.enregistreur.reel = False
        self.assertEqual(self.lancer(depot), 0)
        self.assertEqual(
            [d[:2] for d in self.outils.demandes],
            [("isort", "5.13.2"), ("black", "24.4.2")],
        )
        (isort, _), (black, _) = self.enregistreur.outils()
        self.assertIn("--settings-path", isort)
        # L'exclude du hook black ne vaut pas pour isort.
        self.assertEqual(isort[isort.index("--") + 1 :], ["mod/a.py", "mod/lib/b.py"])
        self.assertEqual(black[black.index("--config") + 1], os.devnull)
        self.assertIn("--line-length=100", black)
        self.assertNotIn("mod/lib/b.py", black)

    def test_formatage_reel(self):
        if not (module_present("black") and module_present("isort")):
            self.skipTest("black ou isort absent de cet interpréteur")
        depot = self.construire()
        self.assertEqual(self.lancer(depot), 0, self.erreurs.getvalue())
        texte = self.lire(os.path.join(depot, "mod/a.py"))
        self.assertTrue(texte.startswith("import os\nimport sys\n"))
        # 92 colonnes : black à 100 la garde sur une ligne, à 88 il la
        # couperait.
        derniere = texte.splitlines()[-1]
        self.assertTrue(derniere.startswith('y = ["v0", '), derniere)
        self.assertEqual(len(derniere), 92)
        self.assertEqual(self.lire(f"{depot}/mod/lib/b.py"), MAL_FORME)


class TestHooksSansFormateur(Base):
    """Un black commenté n'existe pas ; un linter seul ne déclare rien."""

    def test_black_commente(self):
        depot = self.depot(
            "tiers_commente",
            {
                ".pre-commit-config.yaml": """\
                    repos:
                    #  - repo: https://github.com/psf/black
                    #    rev: 22.8.0
                    #    hooks:
                    #      - id: black
                      - repo: https://github.com/PyCQA/flake8
                        rev: 7.0.0
                        hooks:
                          - id: flake8
                    """,
                ".flake8": "[flake8]\n",
                "mod/a.py": MAL_FORME,
            },
        )
        self.assertEqual(self.lancer("--explain", depot), 0)
        texte = self.sortie.getvalue()
        self.assertIn("règle 4 — rien ou linter seul", texte)
        self.assertNotIn("black", self.sans_tmp(texte))
        self.assertNotIn("résiduel", texte)

    def test_pyproject_sans_tool_ruff(self):
        depot = self.depot(
            "tiers_pyproject",
            {
                "pyproject.toml": "[build-system]\nrequires = []\n",
                "mod/a.py": MAL_FORME,
            },
        )
        self.assertIsNone(fa.config_ruff(depot))
        self.assertEqual(self.lancer("--explain", depot), 0)
        self.assertIn("règle 4", self.sortie.getvalue())
        self.assertNotIn("règle 3", self.sortie.getvalue())


class TestIsortSeul(Base):
    """isort garde les imports des fichiers modifiés ; la mise en page
    relève de la règle 4, sur les lignes modifiées."""

    def test_appels(self):
        depot = self.depot(
            "depot_isort_seul",
            {
                ".pre-commit-config.yaml": """\
                    repos:
                      - repo: https://github.com/pycqa/isort
                        rev: 5.12.0
                        hooks:
                          - id: isort
                            args: ["--settings=."]
                    """,
                "mod/a.py": "import os\n\nprint(os)\n",
                "mod/b.py": MAL_FORME,
            },
        )
        with open(os.path.join(depot, "mod/a.py"), "a") as fichier:
            fichier.write(MAL_FORME)
        self.enregistreur.reel = False
        self.assertEqual(self.lancer("--explain", depot), 0)
        texte = self.sortie.getvalue()
        self.assertIn("isort 5.12.0 — hook isort ; config aucune", texte)
        self.assertIn("profil OCA, lignes modifiées seulement", texte)
        self.assertEqual(self.lancer(depot), 0)
        (isort, _), (ruff, _) = self.enregistreur.outils()
        self.assertEqual(isort[-2:], ["--", "mod/a.py"])
        self.assertIn("--settings=.", isort)
        self.assertNotIn("--settings-path", isort)
        self.assertEqual(ruff[1], "format")
        self.assertIn("--range=4-5", ruff)
        self.assertEqual(ruff[-1], "mod/a.py")

    def test_plages_relues_apres_le_tri(self):
        """isort insère une ligne vide : la mise en page vise la ligne
        modifiée dans le fichier trié, pas son ancien numéro."""
        self.avec_ruff()
        if not module_present("isort"):
            self.skipTest("isort absent")
        depot = self.depot(
            "depot_isort_decale",
            {
                ".pre-commit-config.yaml": """\
                    repos:
                      - repo: https://github.com/pycqa/isort
                        rev: 5.12.0
                        hooks:
                          - id: isort
                    """,
                "m.py": "import sys\nimport os\na = 1\nb=2\nc = 3\n",
            },
        )
        chemin = os.path.join(depot, "m.py")
        with open(chemin, "w") as fichier:
            fichier.write("import sys\nimport os\na = 1\nb=2\nc  =  3\n")
        self.assertEqual(self.lancer(depot), 0, self.erreurs.getvalue())
        self.assertEqual(
            self.lire(chemin),
            "import os\nimport sys\n\na = 1\nb=2\nc = 3\n",
        )


class TestConfigRuff(Base):
    """Règle 3, et le choix entre deux configs ruff."""

    def test_sans_hook_version_requise(self):
        depot = self.depot(
            "depot_config_seule",
            {
                ".ruff.toml": 'required-version = "==0.8.2"\n',
                "mod/a.py": MAL_FORME,
            },
        )
        self.enregistreur.reel = False
        self.assertEqual(self.lancer("--explain", depot), 0)
        self.assertIn("règle 3 — configuration ruff sans hook", self.sortie.getvalue())
        self.assertEqual(self.lancer(depot), 0)
        self.assertEqual({d[:2] for d in self.outils.demandes}, {("ruff", "0.8.2")})
        for argv, _ in self.enregistreur.outils():
            self.assertEqual(argv[argv.index("--target-version") + 1], "py312")

    def test_sans_hook_sans_version(self):
        depot = self.depot(
            "depot_config_sans_version",
            {"ruff.toml": "line-length = 88\n", "mod/a.py": MAL_FORME},
        )
        self.enregistreur.reel = False
        self.assertEqual(self.lancer(depot), 0)
        version = fa.version_oca(self.profil)
        self.assertEqual({d[:2] for d in self.outils.demandes}, {("ruff", version)})

    def test_deux_configs(self):
        depot = self.depot(
            "depot_deux_configs",
            {
                ".pre-commit-config.yaml": PRECOMMIT_RUFF.format(version="0.8.1"),
                ".ruff.toml": "line-length = 120\n",
                "pyproject.toml": "[tool.ruff]\nline-length = 100\n",
                "mod/a.py": MAL_FORME,
            },
        )
        self.assertEqual(self.lancer("--explain", depot), 0)
        texte = self.sortie.getvalue()
        self.assertIn("config .ruff.toml", texte)
        self.assertIn(
            "résiduel : pyproject.toml — ruff lit une autre configuration",
            texte,
        )

    def test_config_plus_profonde_que_le_hook(self):
        """Une config ruff sous le dossier du hook fait tourner ruff depuis
        son dossier : son exclude relatif vaut comme sous pre-commit."""
        self.avec_ruff()
        depot = self.depot(
            "depot_config_profonde",
            {
                ".pre-commit-config.yaml": PRECOMMIT_RUFF.format(version=VERSION_RUFF),
                "sub/.ruff.toml": '[format]\nexclude = ["gen/*"]\n',
                "sub/gen/x.py": MAL_FORME,
                "sub/mod/y.py": MAL_FORME,
            },
        )
        self.assertEqual(self.lancer("--check", depot), 1)
        sortie = self.sortie.getvalue()
        self.assertIn("sub/mod/y.py à reformater", sortie)
        self.assertNotIn("sub/gen/x.py", sortie)
        reel = os.path.realpath(depot)
        cwds = {cwd for _, cwd in self.enregistreur.outils()}
        self.assertEqual(cwds, {os.path.join(reel, "sub")})

    def test_black_residuel(self):
        depot = self.depot(
            "depot_residuel",
            {
                ".pre-commit-config.yaml": PRECOMMIT_RUFF.format(version="0.6.8"),
                ".ruff.toml": "fix = true\n",
                "pyproject.toml": "[tool.black]\nline-length = 119\n",
                "mod/a.py": MAL_FORME,
            },
        )
        self.assertEqual(self.lancer("--explain", depot), 0)
        self.assertIn(
            "résiduel : pyproject.toml [tool.black] — aucun hook ne lance black",
            self.sortie.getvalue(),
        )

    def test_lien_symbolique_ignore(self):
        """Un .py qui est un lien n'est pas formaté à travers : sa cible
        peut sortir de l'unité."""
        self.ecrire(self.tmp, {"dehors.py": MAL_FORME})
        depot = self.depot("depot_lien", {".ruff.toml": "line-length = 88\n"})
        os.symlink(
            os.path.join("..", "..", "..", "dehors.py"),
            os.path.join(depot, "lien.py"),
        )
        self.ecrire(depot, {"a.py": MAL_FORME})
        self.enregistreur.reel = False
        self.assertEqual(self.lancer(depot), 0)
        fichiers = {a[-1] for a, _ in self.enregistreur.outils()}
        self.assertEqual(fichiers, {"a.py"})


class TestImbrique(Base):
    """Règle 2 : chaque module configuré suit sa déclaration, depuis son
    propre dossier ; les autres relèvent de la règle 4."""

    def test_zones(self):
        depot = self.depot(
            "depot_imbrique",
            {
                "mod_a/ruff.toml": '[format]\nquote-style = "single"\n',
                "mod_a/.pre-commit-config.yaml": PRECOMMIT_RUFF.format(
                    version="0.15.19"
                ),
                "mod_a/models/a.py": MAL_FORME,
                "mod_b/models/b.py": MAL_FORME,
            },
        )
        with open(os.path.join(depot, "mod_b/models/b.py"), "a") as fichier:
            fichier.write(MAL_FORME)
        self.assertEqual(self.lancer("--explain", depot), 0)
        texte = self.sortie.getvalue()
        self.assertIn("règle 2 — configuration imbriquée", texte)
        self.assertIn("zone mod_a — règle 1", texte)
        self.assertIn("zone . — règle 4", texte)
        self.enregistreur.reel = False
        self.assertEqual(self.lancer(depot), 0)
        reel = os.path.realpath(depot)
        appels = self.enregistreur.outils()
        par_dossier = {}
        for argv, cwd in appels:
            par_dossier.setdefault(cwd, []).append(argv)
        self.assertEqual(
            [a[1] for a in par_dossier[os.path.join(reel, "mod_a")]],
            ["check", "format"],
        )
        argv_a = par_dossier[os.path.join(reel, "mod_a")][1]
        self.assertEqual(
            argv_a[argv_a.index("--config") + 1],
            os.path.join(reel, "mod_a", "ruff.toml"),
        )
        self.assertEqual(argv_a[-1], "models/a.py")
        (argv_b,) = par_dossier[reel]
        self.assertIn("--range=2-3", argv_b)
        self.assertIn(("ruff", "0.15.19", "18.0"), self.outils.demandes)


class TestTiers(Base):
    """Règle 4 : les seules lignes modifiées, un fichier non suivi en
    entier, aucun tri d'imports."""

    AVANT = "def f():\n    return {  'a':1 }\n\n\ndef g():\n    return {  'b':2 }\n"

    def construire_dans(self, nom):
        """Un dépôt commité dont mod/a.py a sa ligne 6 modifiée."""
        depot = self.depot(nom, {"mod/a.py": self.AVANT})
        with open(os.path.join(depot, "mod/a.py"), "w") as fichier:
            fichier.write(self.AVANT.replace("{  'b':2 }", "{  'b':3 }"))
        return depot

    def construire(self):
        depot = self.construire_dans("depot_tiers")
        self.ecrire(depot, {"mod/neuf.py": IMPORTS_EN_DESORDRE + MAL_FORME})
        return depot

    def test_appels(self):
        depot = self.construire()
        self.enregistreur.reel = False
        self.assertEqual(self.lancer(depot), 0)
        appels = [a for a, _ in self.enregistreur.outils()]
        self.assertTrue(all(a[1] == "format" for a in appels), appels)
        plage = [a for a in appels if any(x.startswith("--range") for x in a)]
        self.assertEqual(len(plage), 1)
        self.assertIn("--range=6-7", plage[0])
        self.assertEqual(plage[0][-1], "mod/a.py")
        entier = [a for a in appels if a not in plage]
        self.assertEqual(entier[0][-1], "mod/neuf.py")

    def test_formatage_reel(self):
        self.avec_ruff()
        depot = self.construire()
        # Une modification indexée compte comme une non indexée.
        self.git(depot, "add", "mod/a.py")
        self.assertEqual(self.lancer(depot), 0, self.erreurs.getvalue())
        texte = self.lire(os.path.join(depot, "mod/a.py"))
        self.assertIn("return {  'a':1 }", texte)
        self.assertIn('return {"b": 3}', texte)
        self.assertEqual(
            self.lire(os.path.join(depot, "mod/neuf.py")),
            'import sys\nimport os\n\nprint(os, sys)\nx = {"a": 1}\n',
        )

    def test_prefixes_du_diff_imposes(self):
        """diff.noprefix ou diff.mnemonicPrefix dans la config git ne
        cachent pas les lignes modifiées."""
        for reglage in ("diff.noprefix", "diff.mnemonicPrefix"):
            with self.subTest(reglage=reglage):
                depot = self.construire_dans(f"tiers_{reglage}")
                self.git(depot, "config", reglage, "true")
                self.enregistreur.appels.clear()
                self.enregistreur.reel = False
                self.assertEqual(self.lancer(depot), 0)
                appels = [a for a, _ in self.enregistreur.outils()]
                self.assertIn(
                    ["--range=6-7", "--", "mod/a.py"],
                    [a[-3:] for a in appels],
                )

    def test_fichier_ignore_nomme(self):
        """Un fichier nommé que git ignore se formate en entier, comme un
        fichier non suivi, et non en silence pas du tout."""
        depot = self.depot("tiers_ignore", {".gitignore": "gen/\n"})
        self.ecrire(depot, {"gen/a.py": MAL_FORME})
        self.enregistreur.reel = False
        self.assertEqual(self.lancer(os.path.join(depot, "gen/a.py")), 0)
        (argv,) = [a for a, _ in self.enregistreur.outils()]
        self.assertEqual(argv[-2:], ["--", "gen/a.py"])
        self.assertFalse(any(x.startswith("--range") for x in argv))

    def test_check_sans_modification(self):
        self.avec_ruff()
        depot = self.depot("tiers_propre", {"mod/a.py": MAL_FORME})
        self.assertEqual(self.lancer("--check", depot), 0)
        self.assertEqual(self.enregistreur.outils(), [])


class TestDepotSepare(Base):
    """Un clone hors de odoo<v> (un projet Google Repo sous script/) sans
    norme déclarée : la règle des tiers, et --explain le nomme."""

    def test_regle_des_tiers(self):
        depot = self.depot(
            "deck",
            {"jeu/a.py": "x = 1\n"},
            parent=os.path.join(self.tmp, "script", "stream"),
        )
        self.ecrire(depot, {"jeu/a.py": "x = 1\ny = {  'b':2 }\n"})
        self.enregistreur.reel = False
        self.assertEqual(self.lancer("--explain", "--serie", "18.0", depot), 0)
        texte = self.sortie.getvalue()
        self.assertIn("dépôt git séparé du checkout ERPLibre", texte)
        self.assertIn("profil OCA sur les seules lignes modifiées", texte)
        self.assertEqual(self.lancer("--serie", "18.0", depot), 0)
        (argv,) = [a for a, _ in self.enregistreur.outils()]
        self.assertEqual(argv[-3:], ["--range=2-3", "--", "jeu/a.py"])

    def test_non_examines_comptes(self):
        """--check sans norme déclarée : un fichier commité sans ligne
        modifiée n'est vu par aucun outil, et la sortie le compte non
        examiné ; le healthcheck ne le compte donc pas vérifié."""
        depot = self.depot(
            "games",
            {"jeu.py": "import os,sys\n", "autre.py": "x = 1\n"},
            parent=os.path.join(self.tmp, "script", "stream"),
        )
        self.ecrire(depot, {"autre.py": "x = 1\ny = {  'b':2 }\n"})
        self.enregistreur.reel = False
        self.assertEqual(self.lancer("--check", "--serie", "18.0", depot), 0)
        (argv,) = [a for a, _ in self.enregistreur.outils()]
        self.assertEqual(argv[-1], "autre.py")
        self.assertIn(
            "games : 1 fichier(s) non examiné(s) : aucune ligne modifiée",
            self.sortie.getvalue(),
        )


class TestPrettierSepare(Base):
    """La famille prettier d'un dépôt séparé suit la configuration qu'il
    déclare, sans aucune option d'ERPLibre ; rien sans elle."""

    JS = 'const a = {b: "x"};\n'
    JS_DECLARE = "const a = { b: 'x' };\n"

    def separe(self, fichiers, nom="ext"):
        return self.depot(nom, fichiers, parent=os.path.join(self.tmp, "script"))

    def prettier_reel(self):
        if PRETTIER is None or NODE is None:
            self.skipTest("prettier absent de node_modules, ou node absent")

    def appels_prettier(self):
        """Les appels de prettier : ruff, lui, n'écrit ni ne liste ainsi."""
        return [
            (a, c)
            for a, c in self.enregistreur.outils()
            if "--write" in a or "--list-different" in a
        ]

    def vider(self):
        self.sortie.seek(0)
        self.sortie.truncate()

    def test_configuration_declaree(self):
        """Guillemets simples du .prettierrc, et non les options d'ERPLibre
        (guillemets doubles, --no-bracket-spacing) ; TypeScript, CSS et XML
        y passent ; le .prettierignore écarte lib/."""
        self.prettier_reel()
        depot = self.separe(
            {
                ".prettierrc": '{"singleQuote": true, "tabWidth": 4}\n',
                ".prettierignore": "lib/\n",
                "src/a.js": self.JS,
                "src/b.ts": "const n: number = 1\n",
                "src/c.css": "a{color:red}\n",
                "src/v.xml": '<odoo><record   id="x"/></odoo>\n',
                "lib/d.js": self.JS,
            }
        )
        self.assertEqual(
            self.lancer("--serie", "18.0", depot), 0, self.erreurs.getvalue()
        )
        self.assertEqual(self.lire(os.path.join(depot, "src/a.js")), self.JS_DECLARE)
        self.assertEqual(
            self.lire(os.path.join(depot, "src/b.ts")), "const n: number = 1;\n"
        )
        self.assertEqual(
            self.lire(os.path.join(depot, "src/c.css")), "a {\n    color: red;\n}\n"
        )
        self.assertEqual(
            self.lire(os.path.join(depot, "src/v.xml")),
            '<odoo><record id="x" /></odoo>\n',
        )
        self.assertEqual(self.lire(os.path.join(depot, "lib/d.js")), self.JS)
        self.assertIn(
            f"src/a.js modifié (prettier {PRETTIER.version}, mise en page)",
            self.sortie.getvalue(),
        )
        self.assertEqual(self.outils.demandes, [("prettier", {}, None)])

    def test_check(self):
        self.prettier_reel()
        depot = self.separe({".prettierrc": '{"singleQuote": true}\n', "a.js": self.JS})
        self.assertEqual(self.lancer("--check", "--serie", "18.0", depot), 1)
        self.assertIn(
            f"script/ext : a.js à reformater (prettier {PRETTIER.version}, "
            "mise en page)",
            self.sortie.getvalue(),
        )
        self.assertEqual(self.lire(os.path.join(depot, "a.js")), self.JS)
        self.vider()
        self.assertEqual(self.lancer("--serie", "18.0", depot), 0)
        self.assertEqual(self.lancer("--check", "--serie", "18.0", depot), 0)

    def test_sans_configuration(self):
        """Aucun prettier : ses fichiers ne prennent jamais les options
        d'ERPLibre, et --explain le dit."""
        depot = self.separe({"a.js": self.JS, "b.xml": "<a   x='1'/>\n"})
        self.enregistreur.reel = False
        self.assertEqual(self.lancer("--serie", "18.0", depot), 0)
        self.assertEqual(self.appels_prettier(), [])
        self.assertEqual(self.lire(os.path.join(depot, "a.js")), self.JS)
        self.assertIn(
            "2 fichier(s) sans configuration prettier déclarée",
            self.sortie.getvalue(),
        )
        self.vider()
        self.assertEqual(self.lancer("--explain", "--serie", "18.0", depot), 0)
        texte = self.sortie.getvalue()
        self.assertIn("configuration à la racine : aucune", texte)
        self.assertIn("sans configuration : 2 fichier(s)", texte)

    def test_zones_imbriquees(self):
        """Chaque fichier suit la configuration la plus proche, nommée par
        --config, en un appel par zone, plugin XML compris ; aucune option
        de style d'ERPLibre ; prettier tourne à la racine du dépôt."""
        self.prettier_reel()
        depot = self.separe(
            {
                ".prettierrc": "{}\n",
                "a.js": "x\n",
                "sous/.prettierrc.json": "{}\n",
                "sous/b.js": "x\n",
                "sous/c.xml": "<a/>\n",
            }
        )
        self.enregistreur.reel = False
        self.assertEqual(self.lancer("--serie", "18.0", depot), 0)
        appels = self.appels_prettier()
        self.assertEqual(len(appels), 2)
        for argv, cwd in appels:
            self.assertEqual(cwd, depot)
            self.assertEqual(argv[:2], [NODE, PRETTIER.script])
            self.assertIn("--write", argv)
            for option in ("--tab-width", "--print-width", "--no-bracket-spacing"):
                self.assertNotIn(option, argv)
        par_fichiers = {tuple(a[a.index("--write") + 1 :]): a for a, _ in appels}
        racine = par_fichiers[("a.js",)]
        sous = par_fichiers[("sous/b.js", "sous/c.xml")]
        self.assertEqual(racine[racine.index("--config") + 1], f"{depot}/.prettierrc")
        self.assertEqual(
            sous[sous.index("--config") + 1], f"{depot}/sous/.prettierrc.json"
        )
        self.assertEqual(sous[sous.index("--plugin") + 1], PRETTIER.plugin)

    def test_package_json(self):
        """La clé « prettier » d'un package.json est une configuration ;
        ses devDependencies figent prettier et le plugin XML, qu'aucun
        cache ne porte : la zone est ignorée, avec la commande npm."""
        paquet = {
            "prettier": {"singleQuote": True},
            "devDependencies": {"prettier": "3.3.3", "@prettier/plugin-xml": "3.4.1"},
        }
        depot = self.separe({"package.json": json.dumps(paquet), "a.js": self.JS})
        self.assertEqual(self.lancer("--explain", "--serie", "18.0", depot), 0)
        texte = self.sortie.getvalue()
        self.assertIn("zone package.json : prettier 3.3.3", texte)
        self.assertIn("version figée par package.json", texte)
        self.assertIn("plugin XML : 3.4.1, figé aussi", texte)
        self.assertEqual(self.lancer("--serie", "18.0", depot), 2)
        erreurs = self.erreurs.getvalue()
        self.assertIn("zone package.json ignorée", erreurs)
        self.assertIn("@prettier/plugin-xml@3.4.1 prettier@3.3.3", erreurs)
        self.assertIn(
            ("prettier", {"prettier": "3.3.3", fa.PLUGIN_XML: "3.4.1"}, None),
            self.outils.demandes,
        )
        self.assertEqual(self.lire(os.path.join(depot, "a.js")), self.JS)

    def test_plages(self):
        """Une plage non figée prend le prettier d'ERPLibre, sauf si elle
        l'exclut : la zone est alors refusée, sans outil lancé."""
        if PRETTIER is None:
            self.skipTest("prettier absent de node_modules")
        majeure = int(PRETTIER.version.split(".")[0])
        admise = self.separe(
            {
                ".prettierrc": "{}\n",
                "package.json": json.dumps(
                    {"devDependencies": {"prettier": f"^{majeure}.0.0"}}
                ),
                "a.js": "x\n",
            },
            nom="admise",
        )
        exclue = self.separe(
            {
                ".prettierrc": "{}\n",
                "package.json": json.dumps(
                    {"devDependencies": {"prettier": f"^{majeure + 1}.0.0"}}
                ),
                "a.js": "x\n",
            },
            nom="exclue",
        )
        self.enregistreur.reel = False
        self.assertEqual(self.lancer("--explain", "--serie", "18.0", admise), 0)
        self.assertIn(f"plage « ^{majeure}.0.0 » non figée", self.sortie.getvalue())
        self.assertEqual(self.lancer("--serie", "18.0", admise), 0)
        self.assertEqual(self.lancer("--serie", "18.0", exclue), 2)
        self.assertIn("y figer une version exacte", self.erreurs.getvalue())
        self.assertEqual(len(self.appels_prettier()), 1)

    def test_erreur_en_code_1(self):
        """prettier 3 rend 1 pour une erreur aussi : en --check, une ligne
        « [error] » rend 2 et se signale ; un « [warn] » ne compte pas."""
        depot = self.separe({".prettierrc": "{}\n", "a.js": "x\n"})
        for stderr, attendu in (("[warn] option\n", 1), ("[error] boom\n", 2)):

            def executer(argv, cwd=None, entree=None, stderr=stderr):
                if "--list-different" not in argv:
                    return fa.lancer(argv, cwd=cwd, entree=entree)
                return subprocess.CompletedProcess(argv, 1, "a.js\n", stderr)

            self.assertEqual(
                self.lancer("--check", "--serie", "18.0", depot, executer=executer),
                attendu,
            )
            self.assertIn("a.js à reformater", self.sortie.getvalue())
        self.assertNotIn("[warn]", self.erreurs.getvalue())
        self.assertIn("échoue (code 1) : [error] boom", self.erreurs.getvalue())

    def test_fichiers_nommes(self):
        """Un JS nommé seul ne réveille pas le Python ; un .py nommé seul,
        pas prettier. Un dépôt d'addons n'a pas de passe prettier."""
        depot = self.separe({".prettierrc": "{}\n", "a.js": "x\n", "b.py": "x = 1\n"})
        addon = self.depot("OCA_x", {".prettierrc": "{}\n", "m/c.js": "x\n"})
        self.enregistreur.reel = False
        self.assertEqual(
            self.lancer("--explain", "--serie", "18.0", os.path.join(depot, "a.js")),
            0,
        )
        texte = self.sortie.getvalue()
        self.assertIn("prettier — dépôt séparé", texte)
        self.assertNotIn("règle", texte)
        self.vider()
        self.assertEqual(
            self.lancer("--explain", "--serie", "18.0", os.path.join(depot, "b.py")),
            0,
        )
        self.assertNotIn("prettier", self.sortie.getvalue())
        self.assertEqual(self.lancer("--serie", "18.0", os.path.join(addon, "m")), 0)
        self.assertEqual(self.appels_prettier(), [])


class TestLocalisateurPrettier(unittest.TestCase):
    """Le prettier de node_modules d'ERPLibre sert sans installation ; une
    autre version s'installe une fois, en cache, avec son contrôle de
    santé ; le plugin XML d'ERPLibre complète un prettier sans le sien."""

    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="format_addon_prettier_")
        self.addCleanup(shutil.rmtree, self.tmp, ignore_errors=True)
        self.racine = os.path.join(self.tmp, "racine")
        self.paquet(os.path.join(self.racine, "node_modules"), "2.8.8", "2.2.0")
        self.appels = []
        self.sante = "x = 1;\n"
        self.chemins = {"node": "/fictif/node", "npm": "/fictif/npm"}

    def paquet(self, modules, version, plugin=None):
        """Un faux prettier sous MODULES, son « bin » à la manière de sa
        version majeure, et le plugin XML s'il est donné, avec son
        « main »."""
        binaire = (
            "./bin-prettier.js"
            if version.startswith("2.")
            else {"prettier": "./bin/prettier.cjs"}
        )
        os.makedirs(os.path.join(modules, "prettier"))
        with open(os.path.join(modules, "prettier", "package.json"), "w") as f:
            json.dump({"version": version, "bin": binaire}, f)
        if plugin:
            dossier = os.path.join(modules, "@prettier", "plugin-xml")
            os.makedirs(dossier)
            with open(os.path.join(dossier, "package.json"), "w") as f:
                json.dump({"version": plugin, "main": "src/plugin.js"}, f)

    def executer(self, argv, cwd=None, entree=None):
        self.appels.append((argv, cwd, entree))
        if argv[0] == "/fictif/npm":
            specs = dict(s.rsplit("@", 1) for s in argv if "@" in s[1:])
            self.paquet(
                os.path.join(cwd, "node_modules"),
                specs["prettier"],
                specs.get(fa.PLUGIN_XML),
            )
            return subprocess.CompletedProcess(argv, 0, "", "")
        return subprocess.CompletedProcess(argv, 0, self.sante, "")

    def localisateur(self, installer=True):
        return fa.LocalisateurOutils(
            racine=self.racine,
            cache=os.path.join(self.tmp, "cache"),
            journal=io.StringIO(),
            executer=self.executer,
            installer=installer,
            which=self.chemins.get,
        )

    def test_celui_d_erplibre(self):
        modules = os.path.join(self.racine, "node_modules")
        attendu = (
            ["/fictif/node", os.path.join(modules, "prettier", "bin-prettier.js")],
            os.path.join(modules, "@prettier", "plugin-xml", "src", "plugin.js"),
        )
        loc = self.localisateur(installer=False)
        for paquets in (
            {},
            {"prettier": "2.8.8"},
            {"prettier": "2.8.8", fa.PLUGIN_XML: "2.2.0"},
        ):
            self.assertEqual(loc.commande_prettier(paquets), attendu)
        self.assertEqual(self.appels, [])

    def test_autre_version_puis_cache(self):
        loc = self.localisateur()
        argv, plugin = loc.commande_prettier({"prettier": "3.3.3"})
        dossier = loc.dossier(
            "node-prettier", fa.empreinte_paquets({"prettier": "3.3.3"})
        )
        script = os.path.join(
            dossier, "node_modules", "prettier", "bin", "prettier.cjs"
        )
        self.assertEqual(argv, ["/fictif/node", script])
        # Le plugin d'ERPLibre, faute d'un plugin figé.
        modules = os.path.join(self.racine, "node_modules")
        self.assertEqual(
            plugin,
            os.path.join(modules, "@prettier", "plugin-xml", "src", "plugin.js"),
        )
        (npm, _, _), (sante, _, entree) = self.appels
        self.assertEqual(npm[-1], "prettier@3.3.3")
        self.assertEqual(sante[:2], ["/fictif/node", script])
        self.assertIn("--no-config", sante)
        self.assertEqual(entree, "x=1\n")
        self.assertEqual(loc.commande_prettier({"prettier": "3.3.3"}), (argv, plugin))
        self.assertEqual(len(self.appels), 2)

    def test_plugin_fige(self):
        paquets = {"prettier": "3.3.3", fa.PLUGIN_XML: "3.4.1"}
        loc = self.localisateur()
        _, plugin = loc.commande_prettier(paquets)
        dossier = loc.dossier("node-prettier", fa.empreinte_paquets(paquets))
        # Son fichier d'entrée, et non son dossier, que prettier 3 refuse.
        modules = os.path.join(dossier, "node_modules")
        self.assertEqual(
            plugin,
            os.path.join(modules, "@prettier", "plugin-xml", "src", "plugin.js"),
        )

    def test_sante_echouee(self):
        self.sante = "x=1\n"
        loc = self.localisateur()
        with self.assertRaises(fa.OutilIndisponible) as erreur:
            loc.commande_prettier({"prettier": "3.3.3"})
        self.assertIn("contrôle de santé", str(erreur.exception))
        dossier = loc.dossier(
            "node-prettier", fa.empreinte_paquets({"prettier": "3.3.3"})
        )
        self.assertFalse(os.path.exists(dossier))

    def test_sans_installation(self):
        with self.assertRaises(fa.OutilHorsCache) as erreur:
            self.localisateur(installer=False).commande_prettier({"prettier": "3.3.3"})
        self.assertIn("prettier@3.3.3", erreur.exception.commande)
        self.assertEqual(self.appels, [])

    def test_sans_node_modules(self):
        shutil.rmtree(os.path.join(self.racine, "node_modules"))
        with self.assertRaises(fa.OutilIndisponible) as erreur:
            self.localisateur().commande_prettier({})
        self.assertIn("npm install", erreur.exception.commande)

    def test_sans_node(self):
        del self.chemins["node"]
        with self.assertRaises(fa.OutilIndisponible) as erreur:
            self.localisateur().commande_prettier({})
        self.assertIn("node introuvable", str(erreur.exception))


class TestPrive(Base):
    """Le dépôt privé n'est pas un dépôt git : os.walk, jamais git, et le
    profil OCA en entier."""

    def test_sans_git(self):
        prive = os.path.join(self.addons, "addons")
        self.ecrire(
            prive,
            {
                "mod/a.py": IMPORTS_EN_DESORDRE + MAL_FORME,
                "mod/__pycache__/a.py": MAL_FORME,
            },
        )
        self.enregistreur.reel = False
        self.assertEqual(self.lancer("--explain", prive), 0)
        self.assertIn(
            "dépôt privé sans configuration : profil OCA complet",
            self.sortie.getvalue(),
        )
        self.assertEqual(self.lancer(prive), 0)
        self.assertEqual(self.enregistreur.git(), [])
        appels = self.enregistreur.outils()
        self.assertEqual([a[1] for a, _ in appels], ["check", "format"])
        for argv, cwd in appels:
            self.assertEqual(cwd, os.path.realpath(prive))
            self.assertEqual(argv[-2:], ["--", "mod/a.py"])
            self.assertEqual(argv[argv.index("--config") + 1], self.profil)
            self.assertEqual(argv[argv.index("--target-version") + 1], "py312")

    def test_bibliotheques_embarquees(self):
        """static/lib et static/src/lib restent hors du profil OCA, comme
        hors des hooks du gabarit OCA."""
        prive = os.path.join(self.addons, "addons")
        self.ecrire(
            prive,
            {
                "mod/a.py": MAL_FORME,
                "mod/static/lib/vendu.py": MAL_FORME,
                "mod/static/src/lib/vendu.py": MAL_FORME,
            },
        )
        self.enregistreur.reel = False
        self.assertEqual(self.lancer(prive), 0)
        for argv, _ in self.enregistreur.outils():
            self.assertEqual(argv[argv.index("--") :], ["--", "mod/a.py"])

    def test_formatage_reel(self):
        self.avec_ruff()
        prive = os.path.join(self.addons, "addons")
        self.ecrire(prive, {"mod/a.py": IMPORTS_EN_DESORDRE + MAL_FORME})
        self.assertEqual(self.lancer(prive), 0, self.erreurs.getvalue())
        self.assertEqual(
            self.lire(os.path.join(prive, "mod/a.py")),
            'import os\nimport sys\n\nprint(os, sys)\nx = {"a": 1}\n',
        )


# L'en-tête que le runbot écrit en tête du ruff.toml du cœur, réduit à
# trois règles : E741 n'y est « pas encore activée », E241 tolérée dans les
# tests.
RUFF_TOML_COEUR = """\
# automatically generated file by the runbot nightly ruff checks, do not modify
# for ruff version 0.16.1 (or higher)
# note: 'E241' are ignored on runbot in test files when formating a table
# some rules present here are not enabled on runbot (yet) : ["E741"]

target-version = "py310"

[lint]
preview = true
select = ["E241", "E741", "F401"]
"""
ESLINTRC_COEUR = """\
{"extends": ["eslint:recommended", "plugin:prettier/recommended"],
 "rules": {"prettier/prettier": ["error", {"tabWidth": 4}]}}
"""
ESLINTIGNORE_COEUR = "*\n!addons\naddons/*\n!addons/web\n!addons/web/**/*\n"
PACKAGE_COEUR = """\
{"devDependencies": {"eslint": "^8.27.0", "prettier": "^2.7.1",
 "@odoo/o-spreadsheet": "alpha"}}
"""


class EnregistreurCoeur(Enregistreur):
    """git et ruff pour de vrai ; eslint répond RAPPORTS, au format JSON
    d'eslint, pour les fichiers qu'on lui passe. Avec --fix, il écrit
    CORRECTIONS[fichier] dans le fichier ; avec --stdin, il garde ce qu'il
    lit dans ENTREES[nom]."""

    def __init__(self):
        super().__init__()
        self.rapports = {}
        self.corrections = {}
        self.entrees = {}

    def __call__(self, argv, cwd=None, entree=None):
        if ESLINT_FICTIF not in argv:
            return super().__call__(argv, cwd, entree)
        self.appels.append((list(argv), cwd))
        rapports = []
        for argument in argv[argv.index("json") + 1 :]:
            if argument.startswith(("-", "{")):
                continue
            if "--stdin" in argv:
                self.entrees[argument] = entree
            if "--fix" in argv and argument in self.corrections:
                with open(os.path.join(cwd, argument), "w") as fichier:
                    fichier.write(self.corrections[argument])
            messages = self.rapports.get(argument, [])
            rapports.append(
                {
                    "filePath": os.path.join(cwd, argument),
                    "messages": messages,
                    "errorCount": sum(m["severity"] == 2 for m in messages),
                }
            )
        code = int(any(r["errorCount"] for r in rapports))
        return subprocess.CompletedProcess(argv, code, json.dumps(rapports), "")

    def eslint(self):
        return [(a, c) for a, c in self.appels if ESLINT_FICTIF in a]

    def ruff(self):
        return [(a, c) for a, c in self.appels if a[0] == RUFF]


class TestCoeur(Base):
    """Règle 0 : du cœur, les seuls fichiers indexés ou nommés ; le Python
    en lint --check seulement, le JS par l'outil du cœur, le reste
    jamais."""

    def setUp(self):
        super().setUp()
        self.enregistreur = EnregistreurCoeur()
        self.coeur = os.path.join(self.tmp, "odoo18.0", "odoo")
        tooling = "addons/web/tooling/"
        self.ecrire(
            self.coeur,
            {
                "ruff.toml": RUFF_TOML_COEUR,
                tooling + "_eslintrc.json": ESLINTRC_COEUR,
                tooling + "_eslintignore": ESLINTIGNORE_COEUR,
                tooling + "_package.json": PACKAGE_COEUR,
                "odoo/models.py": "x = 1\n",
                "addons/web/tests/test_a.py": "x = 1\n",
                "addons/web/static/src/a.js": "export const a = 1;\n",
                "addons/web/static/lib/vendu.js": "var v = 1;\n",
                "addons/web/views/vue.xml": "<odoo/>\n",
                "addons/web/static/src/hors.js": "export const h = 1;\n",
            },
        )
        self.git(self.coeur, "init", "-q")
        self.git(self.coeur, "add", ".")
        self.git(self.coeur, "commit", "-q", "-m", "initial")

    def modifier(self, fichiers, indexer=True):
        self.ecrire(self.coeur, fichiers)
        if indexer:
            self.git(self.coeur, "add", *fichiers)

    def indexe(self, relatif):
        """Le contenu que l'index du cœur porte pour RELATIF."""
        env = dict(os.environ, **ENV_GIT)
        for cle in fa.ENV_RETIREES:
            env.pop(cle, None)
        return subprocess.run(
            ["git", "-C", self.coeur, "show", f":{relatif}"],
            capture_output=True,
            text=True,
            check=True,
            env=env,
        ).stdout

    def test_entete_ruff_toml(self):
        config = os.path.join(self.coeur, "ruff.toml")
        self.assertEqual(fa.entete_ruff_coeur(config), ("0.16.1", ["E741"], ["E241"]))

    def test_explication(self):
        self.modifier(
            {
                "odoo/models.py": "import os\n",
                "addons/web/static/src/a.js": "export const a=1\n",
                "addons/web/static/lib/vendu.js": "var v=1\n",
                "addons/web/views/vue.xml": "<odoo />\n",
            }
        )
        self.assertEqual(self.lancer("--explain", self.coeur), 0)
        texte = self.sortie.getvalue()
        self.assertIn("règle 0 — cœur d'Odoo", texte)
        self.assertIn("4 fichier(s) indexé(s)", texte)
        self.assertIn("python       : ruff 0.16.1 — lint seul, en --check", texte)
        self.assertIn("extend-ignore (not enabled on runbot) : E741", texte)
        self.assertIn("tolérées dans **/tests/** : E241", texte)
        self.assertIn("javascript   : eslint 8.57.1", texte)
        self.assertIn("exclus (lib/, libs/, o_spreadsheet.js) : 1", texte)
        self.assertIn("autres       : rien", texte)
        self.assertEqual(self.enregistreur.eslint() + self.enregistreur.ruff(), [])

    def test_application(self):
        """Le Python et le XML restent tels quels, sans aucun outil ; eslint
        --fix reçoit le seul JS indexé hors bibliothèque, depuis la racine
        du cœur, avec la configuration et la liste blanche du cœur."""
        modifies = {
            "odoo/models.py": "x = {  'a':1 }\n",
            "addons/web/static/src/a.js": "export const a=1\n",
            "addons/web/static/lib/vendu.js": "var v=1\n",
            "addons/web/views/vue.xml": "<odoo   />\n",
        }
        self.modifier(modifies)
        # Modifié mais non indexé : hors de portée.
        self.modifier({"addons/web/static/src/hors.js": "x=1\n"}, indexer=False)
        self.assertEqual(self.lancer(self.coeur), 0, self.erreurs.getvalue())
        self.assertEqual(self.enregistreur.ruff(), [])
        ((argv, cwd),) = self.enregistreur.eslint()
        self.assertEqual(cwd, os.path.realpath(self.coeur))
        self.assertEqual(argv[:3], [NODE_FICTIF, "--stack-size=30000", ESLINT_FICTIF])
        tooling = os.path.join(cwd, "addons", "web", "tooling")
        self.assertIn("--no-eslintrc", argv)
        self.assertEqual(argv[argv.index("-c") + 1], f"{tooling}/_eslintrc.json")
        self.assertEqual(
            argv[argv.index("--ignore-path") + 1], f"{tooling}/_eslintignore"
        )
        self.assertEqual(
            argv[argv.index("--resolve-plugins-relative-to") + 1], DOSSIER_ESLINT
        )
        self.assertEqual(argv[-2:], ["--fix", "addons/web/static/src/a.js"])
        # Les options du cœur, sans .prettierrc pris au-dessus de lui.
        self.assertEqual(
            json.loads(argv[argv.index("--rule") + 1]),
            {
                "prettier/prettier": [
                    "error",
                    {"tabWidth": 4},
                    {"usePrettierrc": False},
                ]
            },
        )
        for relatif, contenu in modifies.items():
            self.assertEqual(self.lire(os.path.join(self.coeur, relatif)), contenu)
        self.assertIn("Python du cœur laissé", self.sortie.getvalue())
        self.assertIn("vendu.js bibliothèque", self.sortie.getvalue())

    def test_fichier_nomme(self):
        """Un fichier nommé compte, indexé ou non ; un dossier nommé ne
        donne que ses fichiers indexés."""
        self.modifier(
            {"addons/web/static/src/hors.js": "x=1\n", "odoo/models.py": "y=2\n"},
            indexer=False,
        )
        nomme = os.path.join(self.coeur, "addons/web/static/src/hors.js")
        self.assertEqual(self.lancer(nomme, os.path.join(self.coeur, "odoo")), 0)
        ((argv, _),) = self.enregistreur.eslint()
        self.assertEqual(argv[-1], "addons/web/static/src/hors.js")
        self.assertNotIn("Python", self.sortie.getvalue())

    def test_rien_d_indexe(self):
        self.assertEqual(self.lancer(self.coeur), 0)
        self.assertIn("aucun fichier indexé ni nommé", self.sortie.getvalue())
        self.assertEqual(self.enregistreur.outils(), [])

    def test_check_lint_python(self):
        """--check : le lint du ruff.toml du cœur, à la version de son
        en-tête, sans corriger, moins E741 et E241 dans les tests ; un
        constat ne change pas le code de retour."""
        self.avec_ruff()
        self.modifier(
            {
                "odoo/models.py": "import os\nl = 1\n",
                "addons/web/tests/test_a.py": "x = [1,   2]\n",
            }
        )
        self.assertEqual(self.lancer("--check", self.coeur), 0, self.erreurs.getvalue())
        self.assertIn(("ruff", "0.16.1", "18.0"), self.outils.demandes)
        ((argv, cwd),) = self.enregistreur.ruff()
        self.assertEqual(cwd, os.path.realpath(self.coeur))
        self.assertIn("--no-fix", argv)
        self.assertEqual(argv[argv.index("--extend-ignore") + 1], "E741")
        sortie = self.sortie.getvalue()
        self.assertIn("lint odoo/models.py:1:8:", sortie)
        self.assertNotIn("models.py:2", sortie)
        self.assertNotIn("test_a.py", sortie)
        self.assertEqual(
            self.lire(os.path.join(self.coeur, "odoo/models.py")), "import os\nl = 1\n"
        )

    def test_check_eslint(self):
        """Une erreur de prettier rend 1 et nomme le fichier ; un fichier
        hors liste blanche est dit laissé tel quel."""
        self.modifier(
            {
                "addons/web/static/src/a.js": "export const a=1\n",
                "addons/web/static/src/hors.js": "x=1\n",
            }
        )
        self.enregistreur.rapports = {
            "addons/web/static/src/a.js": [
                {
                    "ruleId": "prettier/prettier",
                    "severity": 2,
                    "message": "Insert ;",
                    "fix": {"range": [16, 16], "text": ";"},
                }
            ],
            "addons/web/static/src/hors.js": [
                {"severity": 1, "message": "File ignored because of a matching"}
            ],
        }
        self.assertEqual(self.lancer("--check", self.coeur), 1)
        ((argv, _),) = self.enregistreur.eslint()
        self.assertNotIn("--fix", argv)
        sortie = self.sortie.getvalue()
        self.assertIn(
            "addons/web/static/src/a.js à reformater (eslint 8.57.1, mise en page)",
            sortie,
        )
        self.assertIn("hors.js hors de la liste blanche", sortie)

    def test_check_lint_non_corrigeable(self):
        """--check rend 1 pour ce que --fix corrigerait, rôle par rôle ; une
        erreur qu'il ne corrige pas (no-undef) est un constat « lint » sans
        effet sur le code de retour, comme celles qui restent après
        l'application : le --check qui suit l'application rend 0."""
        self.modifier({"addons/web/static/src/a.js": "let a=1\ninconnue();\n"})
        prefer_const = {
            "ruleId": "prefer-const",
            "severity": 2,
            "message": "'a' is never reassigned.",
            "fix": {"range": [0, 3], "text": "const"},
        }
        no_undef = {
            "ruleId": "no-undef",
            "severity": 2,
            "message": "'inconnue' is not defined.",
            "line": 2,
            "column": 1,
        }
        self.enregistreur.rapports = {
            "addons/web/static/src/a.js": [prefer_const, no_undef]
        }
        self.assertEqual(self.lancer("--check", self.coeur), 1)
        sortie = self.sortie.getvalue()
        self.assertIn("a.js à reformater (eslint 8.57.1, lint prefer-const)", sortie)
        self.assertIn(
            "lint addons/web/static/src/a.js:2:1 no-undef : 'inconnue' is not "
            "defined. (eslint 8.57.1)",
            sortie,
        )
        self.enregistreur.rapports = {"addons/web/static/src/a.js": [no_undef]}
        self.assertEqual(self.lancer("--check", self.coeur), 0)

    def test_application_reindexe(self):
        """Comme le hook lint-staged du cœur, un fichier indexé que --fix
        corrige est réindexé : sinon le commit prend la version d'avant, et
        le --check, qui lit le disque, passe au vert."""
        self.modifier({"addons/web/static/src/a.js": "export const a=1\n"})
        relatif = "addons/web/static/src/a.js"
        self.enregistreur.corrections = {relatif: "export const a = 1;\n"}
        self.assertEqual(self.lancer(self.coeur), 0, self.erreurs.getvalue())
        self.assertIn(
            f"{relatif} modifié et réindexé (eslint 8.57.1 --fix)",
            self.sortie.getvalue(),
        )
        indexe = self.indexe(relatif)
        self.assertEqual(indexe, "export const a = 1;\n")

    def test_partiellement_indexe(self):
        """Un fichier dont l'arbre de travail diffère de l'index : --check
        lit sa version indexée, ce que le commit prendra ; l'application ne
        le réindexe pas, ce qui indexerait aussi le reste, et le dit."""
        relatif = "addons/web/static/src/a.js"
        self.modifier({relatif: "export const a=1\n"})
        self.modifier({relatif: "export const a=1\nexport const b=2\n"}, False)
        self.enregistreur.rapports = {
            relatif: [
                {
                    "ruleId": "prettier/prettier",
                    "severity": 2,
                    "message": "Insert ;",
                    "fix": {"range": [16, 16], "text": ";"},
                }
            ]
        }
        self.assertEqual(self.lancer("--check", self.coeur), 1)
        ((argv, _),) = self.enregistreur.eslint()
        self.assertEqual(argv[-3:], ["--stdin", "--stdin-filename", relatif])
        self.assertEqual(self.enregistreur.entrees[relatif], "export const a=1\n")
        self.assertIn(
            f"{relatif} (version indexée) à reformater", self.sortie.getvalue()
        )
        self.enregistreur.rapports = {}
        self.enregistreur.corrections = {relatif: "export const a = 1;\n"}
        self.assertEqual(self.lancer(self.coeur), 0, self.erreurs.getvalue())
        self.assertIn("à réindexer après relecture", self.sortie.getvalue())
        indexe = self.indexe(relatif)
        self.assertEqual(indexe, "export const a=1\n")

    def test_pos_hors_liste_blanche(self):
        """Le static/ d'un module PoS va à eslint en --no-ignore, comme le
        test_eslint du cœur le vérifie, même hors de la liste blanche ; le
        reste garde la liste blanche."""
        self.modifier(
            {
                "addons/pos_x/static/src/p.js": "export const p=1\n",
                "addons/x_pos/models/m.js": "export const m=1\n",
                "addons/web/static/src/a.js": "export const a=1\n",
            }
        )
        self.assertEqual(self.lancer(self.coeur), 0, self.erreurs.getvalue())
        liste_blanche, pos = self.enregistreur.eslint()
        self.assertIn("--ignore-path", liste_blanche[0])
        self.assertEqual(
            liste_blanche[0][-2:],
            ["addons/web/static/src/a.js", "addons/x_pos/models/m.js"],
        )
        self.assertIn("--no-ignore", pos[0])
        self.assertNotIn("--ignore-path", pos[0])
        self.assertEqual(pos[0][-1], "addons/pos_x/static/src/p.js")

    def test_versions_hors_plage(self):
        """Une version de conf/eslint.coeur.toml hors de la plage du cœur :
        rien ne tourne, le message nomme le fichier à mettre à jour."""
        self.ecrire(
            self.coeur,
            {
                "addons/web/tooling/_package.json": (
                    '{"devDependencies": {"eslint": "^9.0.0"}}'
                ),
            },
        )
        self.git(self.coeur, "commit", "-qam", "eslint 9")
        self.modifier({"addons/web/static/src/a.js": "export const a=1\n"})
        self.assertEqual(self.lancer(self.coeur), 2)
        self.assertEqual(self.enregistreur.eslint(), [])
        self.assertIn("eslint 8.57.1 hors de « ^9.0.0 »", self.erreurs.getvalue())
        self.assertIn(fa.PAQUETS_ESLINT, self.erreurs.getvalue())

    def test_node_absent(self):
        self.outils.indisponibles.add(("eslint", "8.57.1"))
        self.modifier({"addons/web/static/src/a.js": "export const a=1\n"})
        self.assertEqual(self.lancer(self.coeur), 2)
        self.assertEqual(self.enregistreur.eslint(), [])
        self.assertIn("installer Node.js et npm", self.erreurs.getvalue())
        self.assertIn("JavaScript du cœur ignoré", self.erreurs.getvalue())

    def test_sans_tooling(self):
        """Un cœur sans addons/web/tooling ne déclare aucun outil JS : son
        JavaScript reste tel quel, sans échec."""
        shutil.rmtree(os.path.join(self.coeur, "addons/web/tooling"))
        self.modifier({"addons/web/static/src/a.js": "export const a=1\n"})
        self.assertEqual(self.lancer(self.coeur), 0)
        self.assertEqual(self.enregistreur.eslint(), [])
        self.assertIn("aucun outil JavaScript déclaré", self.sortie.getvalue())


class TestPlagesNpm(unittest.TestCase):
    def test_satisfait(self):
        for version, plage, attendu in (
            ("8.57.1", "^8.27.0", True),
            ("9.0.0", "^8.27.0", False),
            ("8.26.0", "^8.27.0", False),
            ("0.6.9", "^0.6.1", True),
            ("0.7.0", "^0.6.1", False),
            ("2.7.9", "~2.7.1", True),
            ("2.8.0", "~2.7.1", False),
            ("2.8.8", "2.8.8", True),
            ("3.0.0", ">=2.0", True),
            ("1.0.0", "alpha", None),
        ):
            with self.subTest(version=version, plage=plage):
                self.assertIs(fa.satisfait(version, plage), attendu)

    def test_conf_dans_les_plages_du_coeur(self):
        """Les versions figées d'ERPLibre satisfont les plages du cœur
        installé, quand il l'est."""
        tooling = os.path.join(RACINE, "odoo18.0", "odoo", fa.OUTILLAGE_JS)
        if not os.path.isdir(tooling):
            self.skipTest("cœur odoo18.0 absent")
        self.assertEqual(fa.hors_plages(fa.lire_paquets(RACINE), tooling), "")


class TestFormatPython(unittest.TestCase):
    """format_python.sh aiguille chaque fichier, dans une racine jetable
    qui porte ses scripts, conf/ et un lien vers .venv.erplibre."""

    def setUp(self):
        if not VERSION_RUFF:
            self.skipTest("ruff absent de .venv.erplibre")
        self.racine = tempfile.mkdtemp(prefix="format_python_")
        self.addCleanup(shutil.rmtree, self.racine, ignore_errors=True)
        maintenance = os.path.join(self.racine, "script", "maintenance")
        os.makedirs(maintenance)
        for nom in ("format_python.sh", "zone_formatage.sh", "format_addon.py"):
            shutil.copy2(
                os.path.join(RACINE, "script", "maintenance", nom),
                maintenance,
            )
        shutil.copytree(os.path.join(RACINE, "conf"), os.path.join(self.racine, "conf"))
        os.symlink(
            os.path.realpath(os.path.join(RACINE, ".venv.erplibre")),
            os.path.join(self.racine, ".venv.erplibre"),
        )
        with open(os.path.join(self.racine, ".odoo-version"), "w") as f:
            f.write("18.0\n")

    def test_coeur_jamais_formate(self):
        """Un fichier du cœur hors de odoo<v>/odoo/addons ne part pas à
        l'outillage, où ruff appliquerait le ruff.toml de lint du cœur."""
        coeur = os.path.join(self.racine, "odoo18.0", "odoo")
        fichiers = ("odoo/tools/a.py", "addons/base/b.py")
        for relatif in (*fichiers, "ruff.toml"):
            chemin = os.path.join(coeur, relatif)
            os.makedirs(os.path.dirname(chemin), exist_ok=True)
            with open(chemin, "w") as fichier:
                fichier.write("[lint]\n" if relatif == "ruff.toml" else MAL_FORME)
        resultat = subprocess.run(
            [
                "./script/maintenance/format_python.sh",
                *(os.path.join("odoo18.0", "odoo", f) for f in fichiers),
            ],
            cwd=self.racine,
            capture_output=True,
            text=True,
        )
        self.assertEqual(resultat.returncode, 0, resultat.stderr)
        for relatif in fichiers:
            with open(os.path.join(coeur, relatif)) as fichier:
                self.assertEqual(fichier.read(), MAL_FORME, relatif)

    def test_depot_git_separe(self):
        """Un fichier sous un dépôt git séparé (son .git, dossier ou lien
        brisé comme Google Repo en pose) va à format_addon.py, comme le
        dépôt privé ; l'outillage d'ERPLibre reste à ruff."""
        journal = os.path.join(self.racine, "appels.txt")
        with open(
            os.path.join(self.racine, "script", "maintenance", "format_addon.py"), "w"
        ) as fichier:
            fichier.write(
                "import sys\n"
                f"with open({journal!r}, 'a') as f:\n"
                "    f.write('\\n'.join(sys.argv[1:]) + '\\n')\n"
            )
        separes = (
            "script/gnome-extension/erplibre_home/ext/a.py",
            "mobile/app/b.py",
            "odoo18.0/addons/addons/mod/c.py",
        )
        for relatif in (*separes, "script/outil.py"):
            chemin = os.path.join(self.racine, relatif)
            os.makedirs(os.path.dirname(chemin), exist_ok=True)
            with open(chemin, "w") as fichier:
                fichier.write(MAL_FORME)
        os.mkdir(os.path.join(self.racine, "script/gnome-extension/erplibre_home/.git"))
        os.symlink(
            "../.repo/projects/app.git", os.path.join(self.racine, "mobile/app/.git")
        )
        resultat = subprocess.run(
            ["./script/maintenance/format_python.sh", *separes, "script/outil.py"],
            cwd=self.racine,
            capture_output=True,
            text=True,
        )
        self.assertEqual(resultat.returncode, 0, resultat.stderr)
        with open(journal) as fichier:
            self.assertEqual(fichier.read().split(), list(separes))
        for relatif in separes:
            with open(os.path.join(self.racine, relatif)) as fichier:
                self.assertEqual(fichier.read(), MAL_FORME, relatif)
        with open(os.path.join(self.racine, "script/outil.py")) as fichier:
            self.assertEqual(fichier.read(), 'x = {"a": 1}\n')


class TestFormatSh(unittest.TestCase):
    """format.sh : le JS du cœur va à format_addon.py, ses autres fichiers
    à aucun outil ; la famille prettier d'un dépôt séparé aussi ; les
    addons et l'outillage gardent prettier.sh. Chaque outil est un
    enregistreur, dans une racine jetable."""

    OUTILS = (
        "format_python.sh",
        "prettier.sh",
        "prettier_xml.sh",
        "format_bash.sh",
        "format_addon.py",
    )

    def setUp(self):
        self.racine = tempfile.mkdtemp(prefix="format_sh_")
        self.addCleanup(shutil.rmtree, self.racine, ignore_errors=True)
        # format.sh passe par GNU parallel, qui tient son état sous
        # $PARALLEL_HOME, ~/.parallel par défaut : il reste dans le banc.
        environ = mock.patch.dict(
            os.environ, PARALLEL_HOME=os.path.join(self.racine, ".parallel")
        )
        environ.start()
        self.addCleanup(environ.stop)
        maintenance = os.path.join(self.racine, "script", "maintenance")
        os.makedirs(maintenance)
        for nom in ("format.sh", "zone_formatage.sh"):
            shutil.copy2(
                os.path.join(RACINE, "script", "maintenance", nom), maintenance
            )
        self.journal = os.path.join(self.racine, "appels.txt")
        for nom in self.OUTILS:
            chemin = os.path.join(maintenance, nom)
            with open(chemin, "w") as fichier:
                fichier.write(
                    f'#!/usr/bin/env bash\necho "{nom} $*" >> {self.journal}\n'
                )
            os.chmod(chemin, 0o755)
        os.makedirs(os.path.join(self.racine, "conf"))
        with open(os.path.join(self.racine, "conf", "python-erplibre-venv"), "w") as f:
            f.write(".venv.erplibre\n")
        # Un « python » qui lance son script : format_addon.py, l'enregistreur.
        python = os.path.join(self.racine, ".venv.erplibre", "bin", "python")
        os.makedirs(os.path.dirname(python))
        with open(python, "w") as fichier:
            fichier.write('#!/usr/bin/env bash\nexec "$@"\n')
        os.chmod(python, 0o755)

    def test_coeur(self):
        fichiers = (
            "odoo18.0/odoo/addons/web/static/src/a.js",
            "odoo18.0/odoo/addons/web/views/v.xml",
            "odoo18.0/odoo/addons/web/static/src/s.scss",
            "odoo18.0/odoo/setup/s.sh",
            "script/x.js",
            "script/y.xml",
        )
        for relatif in fichiers:
            chemin = os.path.join(self.racine, relatif)
            os.makedirs(os.path.dirname(chemin), exist_ok=True)
            with open(chemin, "w"):
                pass
        resultat = subprocess.run(
            [
                "./script/maintenance/format.sh",
                "odoo18.0",
                "script/x.js",
                "script/y.xml",
            ],
            cwd=self.racine,
            capture_output=True,
            text=True,
        )
        self.assertEqual(resultat.returncode, 0, resultat.stderr)
        with open(self.journal) as fichier:
            appels = sorted(fichier.read().splitlines())
        self.assertEqual(
            appels,
            [
                "format_addon.py odoo18.0/odoo",
                "prettier.sh script/x.js",
                "prettier_xml.sh script/y.xml",
            ],
        )

    def test_coeur_jamais_developpe(self):
        """Un dossier du cœur part à format_addon.py comme dossier, qui n'y
        prend que l'index : développé en fichiers nommés, il ferait
        réécrire tout le JS amont qu'il contient. Un fichier nommé, lui,
        part tel quel."""
        appels = self.appels(
            "odoo18.0/odoo/addons/web/static/src/core/a.js",
            "odoo18.0/odoo/addons/web/static/src/core/b.js",
            "odoo18.0/odoo/addons/mail/static/src/c.js",
        )
        self.assertEqual(appels[0].split()[0], "format_addon.py")
        self.assertEqual(len(appels), 1)
        os.remove(self.journal)
        resultat = subprocess.run(
            [
                "./script/maintenance/format.sh",
                "odoo18.0/odoo/addons/web",
                "odoo18.0/odoo/addons/mail/static/src/c.js",
            ],
            cwd=self.racine,
            capture_output=True,
            text=True,
        )
        self.assertEqual(resultat.returncode, 0, resultat.stderr)
        with open(self.journal) as fichier:
            self.assertEqual(
                fichier.read().splitlines(),
                [
                    "format_addon.py odoo18.0/odoo/addons/web "
                    "odoo18.0/odoo/addons/mail/static/src/c.js"
                ],
            )

    def appels(self, *chemins):
        for relatif in chemins:
            chemin = os.path.join(self.racine, relatif)
            os.makedirs(os.path.dirname(chemin), exist_ok=True)
            with open(chemin, "w"):
                pass
        resultat = subprocess.run(
            ["./script/maintenance/format.sh", *chemins],
            cwd=self.racine,
            capture_output=True,
            text=True,
        )
        self.assertEqual(resultat.returncode, 0, resultat.stderr)
        with open(self.journal) as fichier:
            return sorted(fichier.read().splitlines())

    def test_depot_separe(self):
        """Un dépôt séparé (.git en dossier, ou lien brisé comme Google Repo
        en pose) : sa famille prettier, TypeScript compris, va à
        format_addon.py en UN appel, jamais à prettier.sh ; son shell reste
        à format_bash.sh. Un dépôt d'addons garde prettier.sh."""
        os.makedirs(os.path.join(self.racine, "script/gnome/ext/.git"))
        os.makedirs(os.path.join(self.racine, "mobile/app"))
        os.symlink(
            "../../.repo/projects/app.git",
            os.path.join(self.racine, "mobile/app/.git"),
        )
        separes = (
            "mobile/app/src/a.ts",
            "mobile/app/src/b.scss",
            "script/gnome/ext/c.js",
            "script/gnome/ext/d.mjs",
            "script/gnome/ext/e.xml",
        )
        appels = self.appels(
            *separes,
            "script/gnome/ext/f.sh",
            "odoo18.0/addons/depot/m/static/g.js",
            "odoo18.0/addons/depot/m/static/h.ts",
            "script/i.ts",
        )
        (format_addon,) = [a for a in appels if a.startswith("format_addon.py")]
        self.assertEqual(sorted(format_addon.split()[1:]), sorted(separes))
        self.assertEqual(
            [a for a in appels if not a.startswith("format_addon.py")],
            [
                "format_bash.sh script/gnome/ext/f.sh",
                "prettier.sh odoo18.0/addons/depot/m/static/g.js",
            ],
        )

    def test_sans_bibliotheque(self):
        """Sans zone_formatage.sh, rien ne s'aiguille au hasard."""
        os.remove(os.path.join(self.racine, "script/maintenance/zone_formatage.sh"))
        resultat = subprocess.run(
            ["./script/maintenance/format.sh", "script"],
            cwd=self.racine,
            capture_output=True,
            text=True,
        )
        self.assertEqual(resultat.returncode, 2)
        self.assertFalse(os.path.exists(self.journal))


class TestSerie(Base):
    def racine_sans_version(self):
        racine = os.path.join(self.tmp, "erplibre")
        os.makedirs(os.path.join(racine, "conf"))
        shutil.copy(
            os.path.join(RACINE, fa.VERSIONS),
            os.path.join(racine, fa.VERSIONS),
        )
        return racine

    def test_introuvable(self):
        dossier = os.path.join(self.tmp, "sortie")
        self.ecrire(dossier, {"mod/a.py": MAL_FORME})
        code = self.lancer(dossier, racine=self.racine_sans_version())
        self.assertEqual(code, 2)
        self.assertIn("série Odoo introuvable", self.erreurs.getvalue())
        self.assertEqual(self.enregistreur.appels, [])

    def test_inconnue(self):
        dossier = os.path.join(self.tmp, "sortie")
        self.ecrire(dossier, {"mod/a.py": MAL_FORME})
        self.assertEqual(self.lancer("--serie", "7.0", dossier), 2)
        self.assertIn("7.0 absente", self.erreurs.getvalue())

    def test_option_et_chemin_contradictoires(self):
        depot = self.depot("tiers", {"a.py": MAL_FORME})
        self.assertEqual(self.lancer("--serie", "16.0", depot), 2)

    def test_hors_depot_avec_option(self):
        dossier = os.path.join(self.tmp, "sortie")
        self.ecrire(dossier, {"mod/a.py": MAL_FORME})
        self.enregistreur.reel = False
        code = self.lancer(
            "--serie", "16.0", dossier, racine=self.racine_sans_version()
        )
        self.assertEqual(code, 0)
        for argv, _ in self.enregistreur.outils():
            self.assertEqual(argv[argv.index("--target-version") + 1], "py310")

    def test_cible_python(self):
        self.assertEqual(fa.cible_python("18.0"), ("py312", "3.12.16"))
        with self.assertRaises(fa.Refus):
            fa.cible_python("7.0")

    def test_cible_python_2_refusee(self):
        """Odoo 8 à 10 tournent en Python 2 : aucune cible « py27 »."""
        with self.assertRaises(fa.Refus) as refus:
            fa.cible_python("10.0")
        self.assertIn("Python 2", str(refus.exception))


class TestCheck(Base):
    """--check n'écrit rien, même devant un .ruff.toml à « fix = true »."""

    def construire(self):
        return self.depot(
            "depot_fix",
            {
                ".pre-commit-config.yaml": PRECOMMIT_RUFF.format(
                    version=VERSION_RUFF or "0.6.8"
                ),
                # fix = true et F401 : un « ruff check » sans --no-fix
                # retirerait l'import inutilisé.
                ".ruff.toml": "fix = true\n[lint]\nextend-select = ['F']\n",
                "mod/a.py": IMPORTS_EN_DESORDRE + "import json\n",
            },
        )

    def test_no_fix(self):
        depot = self.construire()
        self.enregistreur.reel = False
        self.assertEqual(self.lancer("--check", depot), 0)
        check, format_ = [a for a, _ in self.enregistreur.outils()]
        self.assertIn("--no-fix", check)
        self.assertNotIn("--fix", check)
        self.assertIn("--check", format_)

    def test_reel(self):
        self.avec_ruff()
        depot = self.construire()
        chemin = os.path.join(depot, "mod/a.py")
        avant = self.lire(chemin)
        self.assertEqual(self.lancer("--check", depot), 1)
        self.assertEqual(self.lire(chemin), avant)
        self.assertIn(
            f"mod/a.py à reformater (ruff {VERSION_RUFF}, imports)",
            self.sortie.getvalue(),
        )

    def test_une_ligne_par_fichier_et_par_etape(self):
        """Une sortie d'outil reconnue devient une ligne par fichier ; deux
        plages d'un même fichier n'en font qu'une."""
        depot = self.construire()

        def executer(argv, cwd=None, entree=None):
            if argv[0] == "git":
                return fa.lancer(argv, cwd=cwd, entree=entree)
            if "format" in argv:
                sortie = (
                    "Would reformat: mod/a.py\n"
                    "Would reformat: mod/a.py\n"
                    "1 file would be reformatted"
                )
            else:
                sortie = "mod/a.py:1:1: I001 [*] Import block is un-sorted\n"
            return subprocess.CompletedProcess(argv, 1, sortie, "")

        self.assertEqual(self.lancer("--check", depot, executer=executer), 1)
        lignes = self.sortie.getvalue().splitlines()
        self.assertIn(
            "odoo18.0/addons/depot_fix : mod/a.py à reformater "
            f"(ruff {VERSION_RUFF or '0.6.8'}, mise en page)",
            lignes,
        )
        self.assertEqual(sum("à reformater" in ligne for ligne in lignes), 2, lignes)
        self.assertNotIn("1 file would be reformatted", lignes)


class TestRepli(Base):
    """Une version figée qui ne s'installe pas : le profil OCA à la
    largeur du dépôt, et un message qui le dit."""

    def construire(self):
        return self.depot(
            "depot_hors_ligne",
            {
                ".pre-commit-config.yaml": PRECOMMIT_RUFF.format(version="0.8.1"),
                ".ruff.toml": "line-length = 120\n",
                "mod/a.py": MAL_FORME,
            },
        )

    def test_message_et_largeur(self):
        depot = self.construire()
        self.outils.indisponibles = {("ruff", "0.8.1")}
        self.enregistreur.reel = False
        self.assertEqual(self.lancer(depot), 0)
        message = self.erreurs.getvalue()
        self.assertIn("ruff 0.8.1 indisponible (pas de réseau)", message)
        self.assertIn("Repli sur le profil OCA", message)
        self.assertIn("à 120 colonnes", message)
        self.assertIn("python3 -m venv /cache/ruff-0.8.1", message)
        for argv, _ in self.enregistreur.outils():
            self.assertEqual(argv[argv.index("--config") + 1], self.profil)
            self.assertEqual(argv[argv.index("--line-length") + 1], "120")

    def test_rien_ne_s_installe(self):
        depot = self.construire()
        version = fa.version_oca(self.profil)
        self.outils.indisponibles = {("ruff", "0.8.1"), ("ruff", version)}
        self.assertEqual(self.lancer(depot), 2)
        message = self.erreurs.getvalue()
        self.assertIn("ne s'installent", message)
        self.assertIn("zone . ignorée", message)
        self.assertEqual(self.enregistreur.outils(), [])
        # Deux étapes (imports, mise en page), une tentative et un message
        # par outil.
        demandes = [d[:2] for d in self.outils.demandes]
        self.assertEqual(demandes.count(("ruff", "0.8.1")), 1)
        self.assertEqual(message.count("ruff 0.8.1 indisponible"), 1)

    def test_profil_oca_indisponible(self):
        """Le ruff du profil OCA qui manque n'annonce pas de repli sur
        lui-même : un seul message, qui ignore la zone."""
        depot = self.depot("tiers_hors_ligne", {"mod/a.py": MAL_FORME})
        self.ecrire(depot, {"mod/neuf.py": MAL_FORME})
        version = fa.version_oca(self.profil)
        self.outils.indisponibles = {("ruff", version)}
        self.assertEqual(self.lancer(depot), 2)
        message = self.erreurs.getvalue()
        self.assertNotIn("Repli", message)
        self.assertNotIn("ni ruff", message)
        self.assertIn(
            f"ruff {version} (profil OCA) indisponible (pas de réseau) ; "
            "zone . ignorée",
            message,
        )
        self.assertEqual(self.enregistreur.outils(), [])

    def test_hors_cache_sans_repli(self):
        """--sans-installation : la zone est ignorée, jamais formatée par le
        profil OCA, et le message donne la commande d'installation."""
        depot = self.construire()
        self.outils.hors_cache = {("ruff", "0.8.1")}
        self.assertEqual(self.lancer("--check", depot), 2)
        message = self.erreurs.getvalue()
        self.assertIn("ruff 0.8.1 absent du cache", message)
        self.assertIn("zone . ignorée", message)
        self.assertIn("python3 -m venv /cache/ruff-0.8.1", message)
        self.assertNotIn("Repli", message)
        self.assertEqual(self.enregistreur.outils(), [])
        self.assertEqual({d[:2] for d in self.outils.demandes}, {("ruff", "0.8.1")})

    def test_option_sans_installation(self):
        """--sans-installation désactive l'installation du localisateur."""
        depot = self.construire()
        self.outils.installer = True
        self.enregistreur.reel = False
        self.lancer("--sans-installation", "--check", depot)
        self.assertFalse(self.outils.installer)


class TestLocalisateur(unittest.TestCase):
    """Le venv se crée une fois, et se contrôle sur du code mal formé."""

    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="format_addon_cache_")
        self.addCleanup(shutil.rmtree, self.tmp, ignore_errors=True)
        self.appels = []
        self.code_sante = 1

    def executer(self, argv, cwd=None, entree=None):
        self.appels.append((argv, entree))
        if argv[1:3] == ["-m", "venv"]:
            os.makedirs(os.path.join(argv[3], "bin"))
            return subprocess.CompletedProcess(argv, 0, "", "")
        if "pip" in argv:
            return subprocess.CompletedProcess(argv, 0, "", "")
        return subprocess.CompletedProcess(
            argv,
            self.code_sante,
            "",
            "error: module 'ast' has no attribute 'Str'",
        )

    def localisateur(self):
        return fa.LocalisateurOutils(
            racine=RACINE,
            cache=os.path.join(self.tmp, "cache"),
            journal=io.StringIO(),
            executer=self.executer,
        )

    def test_installation_puis_cache(self):
        loc = self.localisateur()
        with mock.patch.object(loc, "interpreteur", return_value="/py3.12"):
            argv = loc.commande("black", "22.3.0", "18.0")
            self.assertEqual(argv[1:], ["-m", "black"])
            self.assertEqual(self.appels[0][0][:3], ["/py3.12", "-m", "venv"])
            self.assertIn("black==22.3.0", self.appels[1][0])
            sante, entree = self.appels[2]
            self.assertIn("--check", sante)
            self.assertEqual(entree, "x=1\n")
            self.assertTrue(loc.est_installe("black", "22.3.0"))
            loc.commande("black", "22.3.0", "18.0")
            self.assertEqual(len(self.appels), 3)

    def test_sante_echouee(self):
        loc = self.localisateur()
        self.code_sante = 123
        with mock.patch.object(loc, "interpreteur", return_value="/py3.15"):
            with self.assertRaises(fa.OutilIndisponible) as erreur:
                loc.commande("black", "22.3.0", "18.0")
        self.assertIn("ast", erreur.exception.raison)
        self.assertIn("pip install black==22.3.0", erreur.exception.commande)
        self.assertFalse(os.path.exists(loc.dossier("black", "22.3.0")))

    def test_sans_installation(self):
        """installer=False : un outil absent du cache lève OutilHorsCache,
        sans rien lancer ; un outil en cache sert."""
        loc = self.localisateur()
        loc.installer = False
        with mock.patch.object(loc, "interpreteur", return_value="/py3.12"):
            with self.assertRaises(fa.OutilHorsCache) as erreur:
                loc.commande("ruff", "0.6.8", "18.0")
            self.assertIn("pip install ruff==0.6.8", erreur.exception.commande)
            self.assertEqual(self.appels, [])
            pret = os.path.join(loc.dossier("ruff", "0.6.8"), ".pret")
            os.makedirs(os.path.dirname(pret))
            with open(pret, "w"):
                pass
            self.assertEqual(
                loc.commande("ruff", "0.6.8", "18.0"),
                loc.argv("ruff", "0.6.8"),
            )

    def test_ruff_de_erplibre(self):
        """ruff à la version de celui de .venv.erplibre sert tel quel, même
        sans installation, sans rien lancer ; une autre version reste au
        cache."""
        racine = os.path.join(self.tmp, "erplibre")
        venv = os.path.join(racine, ".venv.erplibre")
        ruff = os.path.join(venv, "bin", "ruff")
        os.makedirs(os.path.dirname(ruff))
        os.makedirs(
            os.path.join(
                venv, "lib", "python3.12", "site-packages", "ruff-0.17.4.dist-info"
            )
        )
        os.makedirs(os.path.join(racine, "conf"))
        with open(os.path.join(racine, fa.VENV_ERPLIBRE), "w") as fichier:
            fichier.write(".venv.erplibre\n")
        with open(ruff, "w"):
            pass
        os.chmod(ruff, 0o755)
        loc = fa.LocalisateurOutils(
            racine=racine,
            cache=os.path.join(self.tmp, "cache"),
            executer=self.executer,
            installer=False,
        )
        self.assertEqual(loc.commande("ruff", "0.17.4", "18.0"), [ruff])
        self.assertTrue(loc.est_installe("ruff", "0.17.4"))
        self.assertIn(".venv.erplibre", fa.etat_outil(loc, "ruff", "0.17.4"))
        with self.assertRaises(fa.OutilHorsCache):
            loc.commande("ruff", "0.6.8", "18.0")
        self.assertEqual(self.appels, [])

    def test_version_illisible(self):
        """Une rev qui sortirait du cache n'est jamais installée."""
        loc = self.localisateur()
        for version in ("../../hors", "stable", "1..2", ""):
            with self.assertRaises(fa.OutilIndisponible):
                loc.commande("ruff", version, "18.0")
        self.assertEqual(self.appels, [])

    def test_interpreteur_de_la_serie(self):
        racine = os.path.join(self.tmp, "erplibre")
        python = os.path.join(racine, ".venv.odoo18.0_python3.12.16", "bin", "python")
        os.makedirs(os.path.dirname(python))
        os.makedirs(os.path.join(racine, "conf"))
        shutil.copy(
            os.path.join(RACINE, fa.VERSIONS),
            os.path.join(racine, fa.VERSIONS),
        )
        with open(python, "w"):
            pass
        os.chmod(python, 0o755)
        loc = fa.LocalisateurOutils(racine=racine, cache=self.tmp)
        self.assertEqual(loc.interpreteur("isort", "18.0"), python)
        self.assertEqual(loc.interpreteur("ruff", "18.0"), sys.executable)


class TestLocalisateurEslint(unittest.TestCase):
    """Les paquets npm du cœur s'installent ensemble, une fois, aux
    versions exactes ; sans node, rien ne se lance."""

    PAQUETS = {"eslint": "8.57.1", "prettier": "2.8.8"}

    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="format_addon_npm_")
        self.addCleanup(shutil.rmtree, self.tmp, ignore_errors=True)
        self.appels = []
        self.code_sante = 1
        self.chemins = {"node": "/fictif/node", "npm": "/fictif/npm"}

    def executer(self, argv, cwd=None, entree=None):
        self.appels.append((argv, cwd, entree))
        if argv[0] == "/fictif/npm":
            return subprocess.CompletedProcess(argv, 0, "", "")
        return subprocess.CompletedProcess(argv, self.code_sante, "", "x=1")

    def localisateur(self, installer=True):
        return fa.LocalisateurOutils(
            racine=RACINE,
            cache=os.path.join(self.tmp, "cache"),
            journal=io.StringIO(),
            executer=self.executer,
            installer=installer,
            which=self.chemins.get,
        )

    def test_installation_puis_cache(self):
        loc = self.localisateur()
        argv, dossier = loc.commande_eslint(self.PAQUETS)
        empreinte = fa.empreinte_paquets(self.PAQUETS)
        self.assertEqual(os.path.basename(dossier), f"node-eslint-{empreinte}")
        self.assertEqual(
            argv,
            [
                "/fictif/node",
                "--stack-size=30000",
                os.path.join(dossier, "node_modules", "eslint", "bin", "eslint.js"),
            ],
        )
        (npm, cwd, _), (sante, _, entree) = self.appels
        self.assertEqual(npm[:4], ["/fictif/npm", "install", "--prefix", dossier])
        self.assertIn("--save-exact", npm)
        self.assertEqual(npm[-2:], ["eslint@8.57.1", "prettier@2.8.8"])
        self.assertEqual(cwd, dossier)
        self.assertEqual(entree, "x=1\n")
        self.assertIn("--stdin", sante)
        self.assertTrue(loc.est_installe("node-eslint", empreinte))
        self.assertEqual(loc.commande_eslint(self.PAQUETS), (argv, dossier))
        self.assertEqual(len(self.appels), 2)

    def test_autre_version_autre_dossier(self):
        autre = dict(self.PAQUETS, prettier="2.7.1")
        self.assertNotEqual(
            fa.empreinte_paquets(self.PAQUETS), fa.empreinte_paquets(autre)
        )

    def test_sante_echouee(self):
        self.code_sante = 2
        loc = self.localisateur()
        with self.assertRaises(fa.OutilIndisponible) as erreur:
            loc.commande_eslint(self.PAQUETS)
        self.assertIn("npm install --prefix", erreur.exception.commande)
        empreinte = fa.empreinte_paquets(self.PAQUETS)
        self.assertFalse(os.path.exists(loc.dossier("node-eslint", empreinte)))

    def test_sans_node(self):
        del self.chemins["node"]
        with self.assertRaises(fa.OutilIndisponible) as erreur:
            self.localisateur().commande_eslint(self.PAQUETS)
        self.assertIn("installer Node.js", erreur.exception.commande)
        self.assertIn("eslint@8.57.1", erreur.exception.commande)
        self.assertEqual(self.appels, [])

    def test_sans_installation(self):
        with self.assertRaises(fa.OutilHorsCache):
            self.localisateur(installer=False).commande_eslint(self.PAQUETS)
        self.assertEqual(self.appels, [])

    def test_paquet_illisible(self):
        for paquets in ({"eslint": "^8.0.0"}, {"../x": "1.0.0", "eslint": "8.57.1"}):
            with self.assertRaises(fa.OutilIndisponible):
                self.localisateur().commande_eslint(paquets)
        self.assertEqual(self.appels, [])


class TestTexte(Base):
    def test_profil_oca(self):
        self.avec_ruff()
        texte = "from odoo import api\nimport requests\nimport os\nx = {  'a':1 }\n"
        resultat = fa.formater_texte_oca(
            texte, serie="18.0", outils=self.outils, profil=self.profil
        )
        self.assertEqual(
            resultat,
            'import os\n\nimport requests\n\nfrom odoo import api\n\nx = {"a": 1}\n',
        )

    def test_syntaxe_invalide(self):
        self.avec_ruff()
        with self.assertRaises(fa.ErreurFormatage):
            fa.formater_texte_oca(
                "def (:\n",
                serie="18.0",
                outils=self.outils,
                profil=self.profil,
            )


class TestOutils(unittest.TestCase):
    def test_valeur_option(self):
        self.assertEqual(fa.valeur_option(["-l", "100"], "-l"), "100")
        self.assertEqual(fa.valeur_option(["-l120"], "-l"), "120")
        self.assertEqual(fa.valeur_option(["--line-length=99"], "--line-length"), "99")
        self.assertIsNone(fa.valeur_option(["--fix"], "--config"))

    def test_fichiers_a_reformater(self):
        cas = {
            ("ruff", "Would reformat: m/a.py\n2 files would be reformatted"): [
                "/z/m/a.py"
            ],
            # Format « text » ou « concise », puis le « full » récent.
            ("ruff", "m/b.py:3:1: I001 [*] Import block is un-sorted\n"): ["/z/m/b.py"],
            (
                "ruff",
                "I001 [*] Import block is un-sorted\n --> m/c.py:1:1\n"
                "  |\n1 | import sys\nFound 1 error.",
            ): ["/z/m/c.py"],
            ("black", "would reformat m/d.py\nOh no!"): ["/z/m/d.py"],
            ("black", "error: cannot format m/e.py: Cannot parse"): ["/z/m/e.py"],
            (
                "isort",
                "ERROR: /ailleurs/f.py Imports are incorrectly sorted",
            ): ["/ailleurs/f.py"],
            ("ruff", "warning: No Python files found"): [],
        }
        for (outil, sortie), attendu in cas.items():
            with self.subTest(outil=outil, sortie=sortie):
                self.assertEqual(fa.fichiers_a_reformater(outil, sortie, "/z"), attendu)

    def test_analyser_diff(self):
        diff = textwrap.dedent(
            """\
            diff --git a/m/a.py b/m/a.py
            --- a/m/a.py
            +++ b/m/a.py
            @@ -3 +3 @@ def f():
            @@ -10,2 +11,4 @@
            @@ -20,3 +23,0 @@
            --- a/m/b.py
            +++ /dev/null
            @@ -1,2 +0,0 @@
            """
        )
        self.assertEqual(
            fa.analyser_diff(diff, "/r"), {"/r/m/a.py": [(3, 4), (11, 15)]}
        )

    def test_noms_cites(self):
        """git cite un nom qui porte un guillemet, une barre oblique
        inverse ou un caractère de contrôle ; une espace le suit d'une
        tabulation."""
        diff = (
            '+++ "b/q\\"u\\\\o\\tte.py"\n@@ -1 +1 @@\n'
            '+++ "b/t\\303\\251l\\303\\251.py"\n@@ -2 +2 @@\n'
            "+++ b/mod un.py\t\n@@ -3 +3 @@\n"
        )
        self.assertEqual(
            fa.analyser_diff(diff, "/r"),
            {
                '/r/q"u\\o\tte.py': [(1, 2)],
                "/r/télé.py": [(2, 3)],
                "/r/mod un.py": [(3, 4)],
            },
        )
        self.assertEqual(fa.nom_git("b/simple.py"), "b/simple.py")

    def test_nom_depot_hook(self):
        self.assertEqual(
            fa.nom_depot_hook("https://github.com/PyCQA/isort.git/"),
            "pycqa/isort",
        )


if __name__ == "__main__":
    unittest.main()
