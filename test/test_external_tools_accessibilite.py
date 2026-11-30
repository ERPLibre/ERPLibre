#!/usr/bin/env python3
# © 2026 TechnoLibre (http://www.technolibre.ca)
# License AGPL-3.0 or later (http://www.gnu.org/licenses/agpl)
"""La catégorie « Accessibilité » : axe-core CLI, Pa11y, pa11y-dashboard.

Quatre parties :

- les fiches telles que le registre les charge : ordre, modes, versions
  identiques dans la fiche et dans les Dockerfiles ;
- axe-core : les arguments de chaque mode (rapport, Chromium et
  chromedriver nommés, étiquettes, plafond d'attente, « no-sandbox » en
  root seulement), le chromedriver voisin, le résumé `apres` ;
- Pa11y : la configuration de pa11y-ci que `fichiers` écrit, les arguments
  (page, plan du site), le résumé `apres` et le sens du code 2 ;
- pa11y-dashboard : le gabarit compose (image construite ici et jamais
  tirée, base FerretDB, seul le tableau de bord publié), son Dockerfile, et
  « compose config » quand une commande compose répond.

Les cibles et les rapports sont inventés ; les domaines sont ceux que les
RFC réservent aux essais (.test).
"""

import dataclasses
import json
import os
import re
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from script.todo import external_tools as et
from script.todo import external_tools_moteur as mo
from script.todo import external_tools_spec as spec
from script.todo.external_tools_specs import accessibilite as acc

RACINE = Path(et.RACINE)
CONF = RACINE / "conf" / "external_tools"
CIBLE = "https://exemple.test/"
CHROMIUM = "/usr/bin/chromium"


def _contexte(fiche, nom_mode, racine, options=None, en_root=False):
    """(ctx, montages, souche) d'une analyse de CIBLE sous `racine`, la
    souche rangée dans le dossier reports/ de l'outil comme le fait le
    menu."""
    souche = os.path.join(
        et.chemin_rapports(fiche.cle, racine), "exemple.test_1"
    )
    valeurs = spec.plafonner(fiche, {**spec.defauts(fiche), **(options or {})})
    ctx, montages = mo.contexte(
        fiche,
        mo.mode_par_nom(fiche, nom_mode),
        CIBLE,
        valeurs,
        souche,
        en_root=en_root,
        navigateur=CHROMIUM,
        racine=racine,
    )
    return ctx, montages, souche


def _ecrire(chemin, contenu):
    os.makedirs(os.path.dirname(chemin), exist_ok=True)
    with open(chemin, "w", encoding="utf-8") as fichier:
        fichier.write(contenu)


def _compose():
    """La commande compose qui sait lire un fichier ici, ou None."""
    for cmd in (["docker", "compose"], ["podman", "compose"]):
        if not shutil.which(cmd[0]):
            continue
        try:
            code = subprocess.run(
                cmd + ["version"],
                capture_output=True,
                timeout=30,
                check=False,
            ).returncode
        except (OSError, subprocess.TimeoutExpired):
            continue
        if code == 0:
            return cmd
    return None


class TestFiches(unittest.TestCase):
    """Les fiches de la catégorie, et ce qui doit rester d'accord avec
    elles."""

    def test_la_categorie_dans_l_ordre(self):
        self.assertEqual(
            [o.cle for o in acc.OUTILS_CATEGORIE],
            ["asqatasun", "axe_core", "pa11y", "pa11y_dashboard"],
        )
        rangs = [o.rang for o in acc.OUTILS_CATEGORIE]
        self.assertEqual(rangs, sorted(rangs))

    def test_chaque_fiche_est_valide_et_au_registre(self):
        from script.todo.external_tools_specs import REGISTRE

        for outil in acc.OUTILS_CATEGORIE:
            with self.subTest(cle=outil.cle):
                self.assertIs(REGISTRE[outil.cle], outil)
                self.assertEqual(spec.valider_outil(outil), [])

    def test_asqatasun_garde_son_menu(self):
        self.assertEqual(acc.ASQATASUN.menu, "_ext_menu_asqatasun")
        self.assertEqual(acc.ASQATASUN.service.projet, "erplibre_asqatasun")

    def test_npm_d_abord_puis_l_image_locale(self):
        for fiche in (acc.AXE_CORE, acc.PA11Y):
            with self.subTest(cle=fiche.cle):
                self.assertEqual(
                    [m.nom for m in fiche.modes], ["npm", "local-image"]
                )
                self.assertTrue(fiche.navigateur)
                self.assertFalse(fiche.intrusif)
                self.assertIsNone(fiche.menu)

    def test_les_dockerfiles_epinglent_les_versions_de_la_fiche(self):
        for fiche in (acc.AXE_CORE, acc.PA11Y):
            npm = mo.mode_par_nom(fiche, "npm")
            texte = (CONF / fiche.cle / "Dockerfile").read_text("utf-8")
            with self.subTest(cle=fiche.cle):
                self.assertIn(f"{npm.paquet}@{npm.version}", texte)
                for supplement in npm.supplements:
                    self.assertIn(supplement, texte)
                self.assertIn("chromium", texte)
                self.assertIn("PUPPETEER_SKIP_DOWNLOAD=true", texte)
                for base in re.findall(r"^FROM\s+(\S+)", texte, re.M):
                    self.assertTrue(spec.image_epinglee(base), base)

    def test_axe_image_porte_le_chromedriver_de_debian(self):
        texte = (CONF / "axe_core" / "Dockerfile").read_text("utf-8")
        self.assertIn("chromium-driver", texte)
        self.assertIn("CHROMEDRIVER_SKIP_DOWNLOAD=true", texte)

    def test_l_installation_npm_ne_tire_aucun_pilote(self):
        mode = mo.mode_par_nom(acc.AXE_CORE, "npm")
        env = mo.environnement_mode("axe_core", mode)
        self.assertEqual(env["CHROMEDRIVER_SKIP_DOWNLOAD"], "true")
        self.assertEqual(env["PUPPETEER_SKIP_DOWNLOAD"], "true")

    def test_la_commande_npm_pose_les_trois_paquets_de_pa11y(self):
        mode = mo.mode_par_nom(acc.PA11Y, "npm")
        cmd = mo.commande_npm("pa11y", mode, "systeme")
        self.assertIn("pa11y-ci@5.0.0", cmd)
        self.assertIn("pa11y@10.0.0", cmd)
        self.assertIn("pa11y-ci-reporter-html@9.0.0", cmd)
        self.assertIn("--save-exact", cmd)


class TestAxe(unittest.TestCase):
    """Les arguments et le résumé d'axe-core CLI."""

    def setUp(self):
        self._dossier = tempfile.TemporaryDirectory()
        self.racine = self._dossier.name

    def tearDown(self):
        self._dossier.cleanup()

    def test_npm_les_arguments_exacts(self):
        ctx, _, souche = _contexte(acc.AXE_CORE, "npm", self.racine)
        args, env = acc.AXE_CORE.arguments(ctx)
        self.assertEqual(
            args,
            [
                "--dir",
                os.path.dirname(souche),
                "--save",
                "exemple.test_1.json",
                "--timeout",
                "120",
                "--load-delay",
                "1000",
                "--chrome-options=disable-dev-shm-usage",
                "--tags",
                "wcag2a,wcag2aa",
                "--chrome-path",
                CHROMIUM,
                "--chromedriver-path",
                "/usr/bin/chromedriver",
                CIBLE,
            ],
        )
        self.assertEqual(
            env, {"CHROME_TEST_PATH": "", "CHROMEDRIVER_TEST_PATH": ""}
        )

    def test_le_rapport_tombe_sur_la_souche(self):
        ctx, _, souche = _contexte(acc.AXE_CORE, "npm", self.racine)
        args, _ = acc.AXE_CORE.arguments(ctx)
        dossier = args[args.index("--dir") + 1]
        nom = args[args.index("--save") + 1]
        self.assertEqual(os.path.join(dossier, nom), souche + ".json")

    def test_chaque_jeu_de_regles(self):
        for regles, etiquettes in acc.AXE_ETIQUETTES.items():
            with self.subTest(regles=regles):
                ctx, _, _ = _contexte(
                    acc.AXE_CORE, "npm", self.racine, {"regles": regles}
                )
                args, _ = acc.AXE_CORE.arguments(ctx)
                if etiquettes:
                    self.assertEqual(
                        args[args.index("--tags") + 1], ",".join(etiquettes)
                    )
                else:
                    self.assertNotIn("--tags", args)

    def test_l_attente_est_plafonnee(self):
        ctx, _, _ = _contexte(
            acc.AXE_CORE, "npm", self.racine, {"attente": 999999}
        )
        args, _ = acc.AXE_CORE.arguments(ctx)
        self.assertEqual(args[args.index("--load-delay") + 1], "30000")

    def test_image_locale_chemins_interieurs_sans_no_sandbox(self):
        ctx, montages, souche = _contexte(
            acc.AXE_CORE, "local-image", self.racine
        )
        args, _ = acc.AXE_CORE.arguments(ctx)
        self.assertEqual(args[args.index("--dir") + 1], "/reports")
        self.assertEqual(args[args.index("--save") + 1], "exemple.test_1.json")
        self.assertEqual(
            args[args.index("--chromedriver-path") + 1],
            "/usr/bin/chromedriver",
        )
        self.assertIn("--chrome-options=disable-dev-shm-usage", args)
        self.assertEqual(montages, [(os.path.dirname(souche), "/reports")])

    def test_en_root_no_sandbox(self):
        ctx, _, _ = _contexte(
            acc.AXE_CORE, "local-image", self.racine, en_root=True
        )
        args, _ = acc.AXE_CORE.arguments(ctx)
        self.assertIn(
            "--chrome-options=disable-dev-shm-usage,no-sandbox", args
        )

    def test_sans_navigateur_aucun_chemin(self):
        ctx, _, _ = _contexte(acc.AXE_CORE, "npm", self.racine)
        ctx = dataclasses.replace(ctx, navigateur=None)
        args, _ = acc.AXE_CORE.arguments(ctx)
        self.assertNotIn("--chrome-path", args)
        self.assertNotIn("--chromedriver-path", args)
        self.assertEqual(args[-1], CIBLE)

    def test_la_commande_locale_lance_axe_dans_reports(self):
        mode = mo.mode_par_nom(acc.AXE_CORE, "npm")
        programme = os.path.join(
            mo.dossier_mode("axe_core", mode, self.racine),
            "node_modules",
            ".bin",
            "axe",
        )
        _ecrire(programme, "")
        ctx, montages, _ = _contexte(acc.AXE_CORE, "npm", self.racine)
        cmd, env, cwd = mo.commande_lancement(
            acc.AXE_CORE, mode, ctx, montages, racine=self.racine
        )
        self.assertEqual(cmd[0], programme)
        self.assertEqual(cwd, et.chemin_rapports("axe_core", self.racine))
        self.assertEqual(env["CHROME_PATH"], CHROMIUM)
        self.assertEqual(env["CHROME_TEST_PATH"], "")
        self.assertEqual(env["CHROMEDRIVER_SKIP_DOWNLOAD"], "true")

    def test_chromedriver_voisin(self):
        cas = {
            "/usr/bin/chromium": "/usr/bin/chromedriver",
            "/usr/bin/chromium-browser": "/usr/bin/chromedriver",
            "/usr/lib64/chromium/chromium": "/usr/lib64/chromium/chromedriver",
            "/snap/bin/chromium": "/snap/bin/chromium.chromedriver",
        }
        for navigateur, pilote in cas.items():
            with self.subTest(navigateur=navigateur):
                self.assertEqual(acc.chromedriver_voisin(navigateur), pilote)
        self.assertIsNone(acc.chromedriver_voisin(None))

    def _rapport(self, souche, contenu):
        _ecrire(souche + ".json", contenu)

    def test_apres_resume_le_rapport(self):
        ctx, _, souche = _contexte(acc.AXE_CORE, "npm", self.racine)
        page = {
            "url": CIBLE,
            "violations": [
                {"id": "image-alt", "impact": "critical", "nodes": [{}]},
                {"id": "region", "impact": "moderate", "nodes": [{}, {}]},
                {"id": "html-has-lang", "impact": "serious", "nodes": [{}]},
            ],
            "incomplete": [{"id": "color-contrast"}],
        }
        self._rapport(souche, json.dumps([page]))
        with mock.patch.object(acc, "get_lang", return_value="en"):
            lignes = acc.AXE_CORE.apres(ctx, 0)
        self.assertEqual(
            lignes,
            [
                "3 rules violated on 4 elements (critical 1, serious 1,"
                " moderate 1); 1 to check by hand."
            ],
        )

    def test_apres_sans_violation(self):
        ctx, _, souche = _contexte(acc.AXE_CORE, "npm", self.racine)
        self._rapport(souche, json.dumps([{"violations": []}]))
        with mock.patch.object(acc, "get_lang", return_value="fr"):
            lignes = acc.AXE_CORE.apres(ctx, 0)
        self.assertEqual(
            lignes,
            ["Aucune infraction trouvée ; 0 à vérifier à la main."],
        )

    def test_apres_rapport_absent_ou_abime(self):
        ctx, _, souche = _contexte(acc.AXE_CORE, "npm", self.racine)
        self.assertEqual(acc.AXE_CORE.apres(ctx, 0), [])
        for contenu in ("{", "{}", "[]", "[1]", '[{"violations": 3}]'):
            with self.subTest(contenu=contenu):
                self._rapport(souche, contenu)
                self.assertEqual(acc.AXE_CORE.apres(ctx, 0), [])

    def test_apres_echec_local_dit_le_chromedriver_absent(self):
        ctx, _, _ = _contexte(acc.AXE_CORE, "npm", self.racine)
        navigateur = os.path.join(self.racine, "bin", "chromium")
        ctx = dataclasses.replace(ctx, navigateur=navigateur)
        with mock.patch.object(acc, "get_lang", return_value="en"):
            lignes = acc.AXE_CORE.apres(ctx, 1)
            self.assertEqual(len(lignes), 1)
            self.assertIn(
                os.path.join(self.racine, "bin", "chromedriver"), lignes[0]
            )
            self.assertIn("Debian: chromium-driver;", lignes[0])
            _ecrire(os.path.join(self.racine, "bin", "chromedriver"), "")
            self.assertEqual(acc.AXE_CORE.apres(ctx, 1), [])
            self.assertEqual(acc.AXE_CORE.apres(ctx, 0), [])

    def test_le_paquet_du_chromedriver_par_famille(self):
        """Ubuntu n'a pas de paquet « chromium-driver » : le sien est
        chromium-chromedriver, transition vers le snap."""
        texte = acc.PAQUETS_CHROMEDRIVER
        self.assertIn("Debian: chromium-driver;", texte.en)
        self.assertIn("Ubuntu: chromium-chromedriver", texte.en)
        self.assertIn("Fedora, openSUSE: chromedriver;", texte.en)
        self.assertIn("Arch: in chromium.", texte.en)
        self.assertIn("Debian : chromium-driver ;", texte.fr)
        self.assertIn("Ubuntu : chromium-chromedriver", texte.fr)
        self.assertIn("Fedora, openSUSE : chromedriver ;", texte.fr)
        self.assertIn("Arch : dans chromium.", texte.fr)
        self.assertNotIn("Ubuntu: chromium-driver", texte.en)


class TestPa11y(unittest.TestCase):
    """La configuration, les arguments et le résumé de Pa11y."""

    def setUp(self):
        self._dossier = tempfile.TemporaryDirectory()
        self.racine = self._dossier.name

    def tearDown(self):
        self._dossier.cleanup()

    def test_le_node_systeme_respecte_les_engines(self):
        """Un Node système hors de ^22.13 || ^24.11 || >=26 passe par
        mise, sauf 25 ; un 22.x admis aussi, Npm n'ayant qu'un minimum."""
        mode = mo.mode_par_nom(acc.PA11Y, "npm")
        attendus = {
            (22, 12, 0): "mise",
            (22, 22, 0): "mise",
            (23, 11, 0): "mise",
            (24, 0, 0): "mise",
            (24, 10, 0): "mise",
            (24, 11, 0): "systeme",
            (26, 1, 0): "systeme",
        }
        for version, choix in attendus.items():
            with self.subTest(version=version):
                self.assertEqual(
                    mo.choix_node(mode.node_min, version, True, True), choix
                )
        self.assertEqual(mo.mise_node(mode.node_min), "node@24")

    def _configuration(self, ctx):
        fichiers = acc.PA11Y.fichiers(ctx)
        self.assertEqual(list(fichiers), ["pa11yci.json"])
        return json.loads(fichiers["pa11yci.json"])

    def test_page_la_configuration_porte_la_cible_et_les_rapports(self):
        ctx, _, souche = _contexte(acc.PA11Y, "npm", self.racine)
        config = self._configuration(ctx)
        self.assertEqual(config["urls"], [CIBLE])
        defauts = config["defaults"]
        self.assertEqual(defauts["standard"], "WCAG2AA")
        self.assertEqual(defauts["runners"], ["axe", "htmlcs"])
        self.assertFalse(defauts["includeWarnings"])
        self.assertEqual(defauts["concurrency"], 1)
        self.assertEqual(
            defauts["chromeLaunchConfig"],
            {"args": ["--disable-dev-shm-usage"], "executablePath": CHROMIUM},
        )
        self.assertEqual(
            defauts["reporters"],
            [
                "cli",
                ["json", {"fileName": souche + ".json"}],
                [
                    "pa11y-ci-reporter-html",
                    {"destination": souche + ".report"},
                ],
            ],
        )

    def test_page_les_arguments(self):
        ctx, _, souche = _contexte(acc.PA11Y, "npm", self.racine)
        args, env = acc.PA11Y.arguments(ctx)
        self.assertEqual(args, ["--config", souche + ".pa11yci.json"])
        self.assertEqual(env, {})
        ecrits = mo.fichiers_a_ecrire(acc.PA11Y, ctx)
        self.assertEqual(list(ecrits), [souche + ".pa11yci.json"])

    def test_plan_du_site(self):
        ctx, _, souche = _contexte(
            acc.PA11Y, "npm", self.racine, {"portee": "sitemap"}
        )
        args, _ = acc.PA11Y.arguments(ctx)
        self.assertEqual(
            args,
            [
                "--config",
                souche + ".pa11yci.json",
                "--sitemap",
                "https://exemple.test/sitemap.xml",
            ],
        )
        self.assertEqual(self._configuration(ctx)["urls"], [])

    def test_plan_du_site_depuis_la_cible(self):
        cas = {
            "https://exemple.test/": "https://exemple.test/sitemap.xml",
            "https://exemple.test/a/b?x=1": "https://exemple.test/sitemap.xml",
            "http://exemple.test:8080/": "http://exemple.test:8080/sitemap.xml",
            "https://exemple.test/plan-index.XML": (
                "https://exemple.test/plan-index.XML"
            ),
        }
        for cible, plan in cas.items():
            with self.subTest(cible=cible):
                self.assertEqual(acc.plan_du_site(cible), plan)

    def test_options_choisies(self):
        ctx, _, _ = _contexte(
            acc.PA11Y,
            "npm",
            self.racine,
            {"norme": "WCAG2AAA", "moteurs": "htmlcs", "avertissements": "y"},
        )
        defauts = self._configuration(ctx)["defaults"]
        self.assertEqual(defauts["standard"], "WCAG2AAA")
        self.assertEqual(defauts["runners"], ["htmlcs"])
        self.assertTrue(defauts["includeWarnings"])

    def test_une_option_inconnue_prend_le_defaut(self):
        ctx, _, _ = _contexte(
            acc.PA11Y, "npm", self.racine, {"norme": "WCAG3", "moteurs": "x"}
        )
        defauts = self._configuration(ctx)["defaults"]
        self.assertEqual(defauts["standard"], "WCAG2AA")
        self.assertEqual(defauts["runners"], ["axe", "htmlcs"])

    def test_image_locale_chemins_interieurs(self):
        ctx, _, _ = _contexte(acc.PA11Y, "local-image", self.racine)
        args, _ = acc.PA11Y.arguments(ctx)
        self.assertEqual(
            args, ["--config", "/reports/exemple.test_1.pa11yci.json"]
        )
        defauts = self._configuration(ctx)["defaults"]
        self.assertEqual(
            defauts["reporters"][1][1]["fileName"],
            "/reports/exemple.test_1.json",
        )
        self.assertEqual(
            defauts["reporters"][2][1]["destination"],
            "/reports/exemple.test_1.report",
        )
        self.assertEqual(
            defauts["chromeLaunchConfig"]["executablePath"],
            "/usr/bin/chromium",
        )
        self.assertNotIn("--no-sandbox", defauts["chromeLaunchConfig"]["args"])

    def test_en_root_no_sandbox(self):
        ctx, _, _ = _contexte(
            acc.PA11Y, "local-image", self.racine, en_root=True
        )
        lancement = self._configuration(ctx)["defaults"]["chromeLaunchConfig"]
        self.assertEqual(
            lancement["args"], ["--disable-dev-shm-usage", "--no-sandbox"]
        )

    def test_sans_navigateur_puppeteer_choisit(self):
        ctx, _, _ = _contexte(acc.PA11Y, "npm", self.racine)
        ctx = dataclasses.replace(ctx, navigateur=None)
        lancement = self._configuration(ctx)["defaults"]["chromeLaunchConfig"]
        self.assertNotIn("executablePath", lancement)

    def _rapport(self, souche, rapport):
        _ecrire(souche + ".json", json.dumps(rapport))

    def test_le_code_2_est_un_constat(self):
        self.assertEqual(acc.PA11Y.codes_constat, (2,))
        self.assertEqual(acc.AXE_CORE.codes_constat, ())

    def test_apres_resume_le_rapport_et_le_code_2(self):
        ctx, _, souche = _contexte(acc.PA11Y, "npm", self.racine)
        self._rapport(
            souche,
            {
                "total": 2,
                "passes": 1,
                "errors": 3,
                "results": {
                    "https://exemple.test/": [
                        {"code": "a", "type": "error"},
                        {"code": "b", "type": "error"},
                        {"code": "c", "type": "warning"},
                    ],
                    "https://exemple.test/b": [],
                },
            },
        )
        _ecrire(os.path.join(souche + ".report", "index.html"), "<html>")
        with mock.patch.object(acc, "get_lang", return_value="en"):
            lignes = acc.PA11Y.apres(ctx, 2)
        self.assertEqual(
            lignes,
            [
                "2 page(s), 1 without issue, 3 issue(s) (error 2, warning 1).",
                "HTML report: "
                + os.path.join(souche + ".report", "index.html"),
                "Code 2 means issues were found: the report is complete.",
            ],
        )

    def test_apres_une_page_en_echec_n_est_pas_un_rapport_complet(self):
        ctx, _, souche = _contexte(acc.PA11Y, "npm", self.racine)
        self._rapport(
            souche,
            {
                "total": 1,
                "passes": 0,
                "errors": 0,
                "results": {
                    CIBLE: [{"message": "net::ERR_NAME_NOT_RESOLVED"}]
                },
            },
        )
        with mock.patch.object(acc, "get_lang", return_value="en"):
            lignes = acc.PA11Y.apres(ctx, 2)
        self.assertEqual(
            lignes,
            [
                "1 page(s), 0 without issue, 0 issue(s) (-).",
                "1 page(s) could not be analysed: net::ERR_NAME_NOT_RESOLVED",
            ],
        )

    def test_apres_rapport_absent_ou_abime(self):
        ctx, _, souche = _contexte(acc.PA11Y, "npm", self.racine)
        self.assertEqual(acc.PA11Y.apres(ctx, 1), [])
        for contenu in ("{", "[]", "{}", '{"results": []}'):
            with self.subTest(contenu=contenu):
                _ecrire(souche + ".json", contenu)
                self.assertEqual(acc.PA11Y.apres(ctx, 2), [])

    def test_resume_ignore_les_entrees_etrangeres(self):
        resume = acc.resume_pa11y(
            {"results": {"u": [3, {"type": "notice"}, {}], "v": "x"}}
        )
        self.assertEqual(resume, (2, 0, 1, {"notice": 1}, 0, ""))


class TestDashboard(unittest.TestCase):
    """Le service pa11y-dashboard : gabarit, Dockerfile, compose."""

    GABARIT = CONF / "pa11y_dashboard" / "docker-compose.yml"
    DOCKERFILE = CONF / "pa11y_dashboard" / "Dockerfile"

    def _gabarit(self):
        return self.GABARIT.read_text(encoding="utf-8")

    def test_postgres_documentdb_declare_postgis(self):
        """DocumentDB exige PostGIS, sous GPL-2.0-or-later."""
        licence = acc.PA11Y_DASHBOARD.licences_images[
            acc.IMAGE_POSTGRES_DOCUMENTDB
        ]
        self.assertEqual(licence, "PostgreSQL AND MIT AND GPL-2.0-or-later")

    def test_chromium_garde_son_bac_a_sable(self):
        """Ni l'image ni le défaut du gabarit ne retirent le bac à sable ;
        le .env seul peut l'ajouter."""
        dockerfile = self.DOCKERFILE.read_text(encoding="utf-8")
        self.assertIn("CHROMIUM_FLAGS=--disable-dev-shm-usage \\", dockerfile)
        self.assertNotIn("--no-sandbox,", dockerfile)
        self.assertNotRegex(dockerfile, r"(?m)^[^#]*no-sandbox")
        gabarit = self._gabarit()
        self.assertIn(
            'CHROMIUM_FLAGS: "${PA11Y_DASHBOARD_CHROMIUM_FLAGS:-'
            '--disable-dev-shm-usage}"',
            gabarit,
        )
        self.assertNotRegex(gabarit, r"(?m)^[^#]*no-sandbox")
        indice = acc.PA11Y_DASHBOARD.service.admin.indice
        for texte in (indice.en, indice.fr):
            with self.subTest(texte=texte[:20]):
                self.assertIn("PA11Y_DASHBOARD_CHROMIUM_FLAGS", texte)
                self.assertIn("00:30 UTC", texte)

    def test_licences_libres_sans_mongodb(self):
        fiche = acc.PA11Y_DASHBOARD
        for image in spec.images_outil(fiche):
            with self.subTest(image=image):
                licence = fiche.licences_images.get(image, fiche.licence)
                self.assertTrue(spec.licence_libre(licence))
                self.assertNotIn("mongo", image.lower())
        self.assertNotIn("mongo:", self._gabarit())

    def test_l_image_se_construit_ici_et_ne_se_tire_jamais(self):
        """Le moteur la construit avant « up » (Service.image_locale) ;
        le gabarit la cite sans « build: », jamais tirée."""
        texte = self._gabarit()
        bloc = texte.split("\n  ferretdb:")[0]
        self.assertIn(f"image: {acc.IMAGE_PA11Y_DASHBOARD}", bloc)
        self.assertIn("pull_policy: never", bloc)
        self.assertNotIn("build:", bloc)
        self.assertEqual(
            mo.image_service_locale(acc.PA11Y_DASHBOARD),
            acc.IMAGE_PA11Y_DASHBOARD,
        )
        self.assertEqual(
            mo.images_service_a_tirer(acc.PA11Y_DASHBOARD),
            [acc.IMAGE_FERRETDB, acc.IMAGE_POSTGRES_DOCUMENTDB],
        )

    def test_seul_le_tableau_de_bord_est_publie(self):
        texte = self._gabarit()
        self.assertEqual(texte.count("ports:"), 1)
        self.assertIn(
            '"${PA11Y_DASHBOARD_BIND:-127.0.0.1}:${PA11Y_DASHBOARD_PORT:-4110}'
            ':4000"',
            texte,
        )
        for port in ("3000", "27017", "5432", "8088"):
            with self.subTest(port=port):
                self.assertNotRegex(texte, rf'"[^"\n]*:{port}"')

    def test_chaque_usage_du_secret_l_exige(self):
        texte = self._gabarit()
        usages = re.findall(r"\$\{PA11Y_DASHBOARD_DB_PASSWORD([^}]*)\}", texte)
        self.assertEqual(len(usages), 3)
        for usage in usages:
            self.assertTrue(usage.startswith(":?"), usage)

    def test_le_port_par_defaut_du_gabarit_est_celui_de_la_fiche(self):
        port = acc.PA11Y_DASHBOARD.service.ports[0]
        self.assertIn(f"${{{port.variable}:-{port.defaut}}}", self._gabarit())

    def test_le_dockerfile_verifie_le_commit_de_l_etiquette(self):
        texte = self.DOCKERFILE.read_text(encoding="utf-8")
        self.assertRegex(texte, r"ARG PA11Y_DASHBOARD_COMMIT=[0-9a-f]{40}\n")
        self.assertIn("ARG PA11Y_DASHBOARD_ETIQUETTE=5.2.1", texte)
        self.assertIn('rev-parse HEAD)" = "$PA11Y_DASHBOARD_COMMIT"', texte)
        self.assertTrue(
            acc.IMAGE_PA11Y_DASHBOARD.endswith(":5.2.1"),
            acc.IMAGE_PA11Y_DASHBOARD,
        )

    def test_le_dockerfile_pose_chromium_de_debian_et_garde_l_api_dedans(
        self,
    ):
        texte = self.DOCKERFILE.read_text(encoding="utf-8")
        self.assertIn("install -y --no-install-recommends chromium", texte)
        self.assertIn("CHROMIUM_EXECUTABLE=/usr/bin/chromium", texte)
        self.assertIn("PUPPETEER_SKIP_DOWNLOAD=true", texte)
        self.assertIn("WEBSERVICE_HOST=127.0.0.1", texte)
        self.assertIn("NODE_ENV=production", texte)
        self.assertIn("USER node", texte)
        for base in re.findall(r"^FROM\s+(\S+)", texte, re.M):
            self.assertTrue(spec.image_epinglee(base), base)

    def test_la_sonde_et_l_exposition(self):
        service = acc.PA11Y_DASHBOARD.service
        self.assertEqual(service.sonde, "/")
        self.assertTrue(service.exposition_confirmee)
        self.assertEqual(
            [s.variable for s in service.secrets],
            ["PA11Y_DASHBOARD_DB_PASSWORD"],
        )

    def test_compose_config_lit_le_gabarit_copie(self):
        """Le gabarit copié comme au déploiement, sous une racine
        temporaire : compose le lit, secrets et défauts posés."""
        cmd = _compose()
        if cmd is None:
            self.skipTest("no compose command answers here")
        cle = "pa11y_dashboard"
        service = acc.PA11Y_DASHBOARD.service
        env = {k: v for k, v in os.environ.items() if k != "DOCKER_HOST"}
        with tempfile.TemporaryDirectory() as racine:
            os.makedirs(et.chemin_conf(cle, racine))
            shutil.copyfile(self.GABARIT, et.chemin_gabarit(cle, racine))
            copie = et.copier_gabarit(cle, racine)
            secret = et.mot_de_passe()
            et.ecrire_env(
                et.chemin_env(cle, racine),
                {
                    service.bind: "127.0.0.1",
                    "PA11Y_DASHBOARD_PORT": "40000",
                    "PA11Y_DASHBOARD_DB_PASSWORD": secret,
                },
            )
            fin = subprocess.run(
                cmd + ["-p", "test_" + cle, "-f", copie, "config"],
                capture_output=True,
                text=True,
                timeout=120,
                env=env,
                check=False,
            )
            self.assertEqual(fin.returncode, 0, fin.stderr)
            self.assertIn("40000", fin.stdout)
            self.assertIn(f"pa11y:{secret}@ferretdb:27017", fin.stdout)
            self.assertIn(f"pa11y:{secret}@postgres:5432", fin.stdout)
            self.assertIn("0 30 0 * * *", fin.stdout)
            self.assertIn(
                "CHROMIUM_FLAGS: --disable-dev-shm-usage", fin.stdout
            )
            self.assertNotIn("no-sandbox", fin.stdout)


if __name__ == "__main__":
    unittest.main()
