#!/usr/bin/env python3
# © 2026 TechnoLibre (http://www.technolibre.ca)
# License AGPL-3.0 or later (http://www.gnu.org/licenses/agpl)
"""La catégorie « Écoconception » : la fiche de GreenIT-Analysis.

Trois parties :

- l'installation locale (mode Perso « source ») : les étapes, le Node
  privé, et ce qui dit l'installation complète ;
- le lancement : les arguments de chaque mode, le chemin relatif du
  rapport, qui doit désigner le même dossier depuis le répertoire courant et
  depuis la racine de l'outil (en local comme dans l'image), les plafonds,
  le scénario de l'opérateur ; le Dockerfile qui porte ces invariants ;
- les crochets `fichiers` (la liste YAML générée) et `apres` (le résumé lu
  dans json/), sur des rapports inventés, abîmés ou absents.

Les cibles sont celles que les RFC réservent aux essais (.test).
"""

import json
import os
import posixpath
import re
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from script.todo import external_tools as et
from script.todo import external_tools_moteur as mo
from script.todo import external_tools_spec as spec
from script.todo.external_tools_specs import ecoconception as eco

RACINE = Path(et.RACINE)
DOCKERFILE = RACINE / "conf" / "external_tools" / "greenit" / "Dockerfile"
FICHE = eco.GREENIT
SOURCE = mo.mode_par_nom(FICHE, "source")
IMAGE = mo.mode_par_nom(FICHE, "local-image")
CIBLE = "https://exemple.test/"
MOTEUR = {"moteur": "podman", "sans_sudo": True}


def _contexte(racine, mode, options=None, scenario=None, en_root=False):
    """(ctx, montages, souche) d'une analyse de CIBLE sous `racine`, la
    souche rangée dans le dossier reports/ de l'outil comme le fait le
    menu."""
    souche = os.path.join(
        et.chemin_rapports(FICHE.cle, racine), "exemple.test_1"
    )
    valeurs = spec.plafonner(FICHE, {**spec.defauts(FICHE), **(options or {})})
    ctx, montages = mo.contexte(
        FICHE,
        mode,
        CIBLE,
        valeurs,
        souche,
        en_root=en_root,
        navigateur="/usr/bin/chromium",
        scenario=scenario,
        racine=racine,
    )
    return ctx, montages, souche


def _dockerfile():
    return DOCKERFILE.read_text(encoding="utf-8")


def _poser(chemin, contenu=""):
    os.makedirs(os.path.dirname(chemin), exist_ok=True)
    with open(chemin, "w", encoding="utf-8") as fichier:
        fichier.write(contenu)


def _installer(chemins):
    """Pose ce qui dit l'installation locale complète : Node, bundle et
    lanceur de Chromium exécutable."""
    _poser(chemins["node"])
    _poser(chemins["bundle"])
    _poser(chemins["chromium"])
    os.chmod(chemins["chromium"], 0o755)


class TestFiche(unittest.TestCase):
    """La fiche telle que le registre la charge."""

    def test_la_fiche_est_au_registre_et_valide(self):
        from script.todo.external_tools_specs import REGISTRE

        self.assertIs(REGISTRE["greenit"], FICHE)
        self.assertEqual(spec.valider_outil(FICHE), [])

    def test_local_d_abord_puis_l_image_locale(self):
        self.assertEqual(
            [m.nom for m in FICHE.modes], ["source", "local-image"]
        )
        self.assertEqual(SOURCE.TYPE, "perso")
        self.assertEqual(IMAGE.TYPE, "image_locale")

    def test_navigateur_passif_avec_scenarios_yaml(self):
        self.assertTrue(FICHE.navigateur)
        self.assertFalse(FICHE.intrusif)
        self.assertEqual(FICHE.cible, "url")
        self.assertEqual(FICHE.scenarios, (".yaml", ".yml"))
        self.assertIsNone(FICHE.service)

    def test_licence_du_fichier_license_et_non_de_package_json(self):
        self.assertEqual(FICHE.licence, "AGPL-3.0-or-later")

    def test_les_plafonds_sont_prudents(self):
        questions = {q.variable: q for q in FICHE.options}
        self.assertEqual(questions["onglets"].maximum, 5)
        self.assertEqual(questions["delai"].maximum, "5m")
        self.assertEqual(questions["attente"].maximum, "30s")
        plafonne = spec.plafonner(
            FICHE, {"onglets": 40, "delai": "1h", "attente": "5m"}
        )
        self.assertEqual(plafonne["onglets"], 5)
        self.assertEqual(plafonne["delai"], "5m")
        self.assertEqual(plafonne["attente"], "30s")


class TestInstallationLocale(unittest.TestCase):
    """Le mode Perso : un clone épinglé et un Node 24 dans le dossier
    privé."""

    def setUp(self):
        self._temp = tempfile.TemporaryDirectory()
        self.dossier = self._temp.name
        self.chemins = eco.greenit_chemins(self.dossier)

    def tearDown(self):
        self._temp.cleanup()

    def _etapes(self):
        with mock.patch.object(
            eco.shutil, "which", return_value="/usr/bin/mise"
        ):
            return SOURCE.commandes(self.dossier)

    def test_premier_clone_init_remote_fetch_du_commit(self):
        commandes = [cmd for cmd, _, _ in self._etapes()]
        src = self.chemins["src"]
        self.assertEqual(commandes[0], ["git", "init", "--quiet", src])
        self.assertEqual(
            commandes[1],
            ["git", "-C", src, "remote", "add", "origin", eco.GREENIT_DEPOT],
        )
        self.assertEqual(
            commandes[2],
            ["git", "-C", src, "fetch", "--depth", "1", "origin"]
            + [eco.GREENIT_COMMIT],
        )
        self.assertEqual(
            commandes[3],
            ["git", "-C", src, "checkout", "--detach", "FETCH_HEAD"],
        )

    def test_clone_present_suit_la_fiche_sans_reclonage(self):
        os.makedirs(os.path.join(self.chemins["src"], ".git"))
        commandes = [cmd for cmd, _, _ in self._etapes()]
        self.assertNotIn("init", [c[1] for c in commandes])
        self.assertFalse(any("remote" in c for c in commandes))
        self.assertIn(eco.GREENIT_COMMIT, commandes[0])

    def test_le_commit_est_complet(self):
        self.assertRegex(eco.GREENIT_COMMIT, r"^[0-9a-f]{40}$")
        self.assertTrue(spec.reference_epinglee(eco.GREENIT_COMMIT))

    def test_le_lanceur_de_chromium_est_copie_executable_dans_bin(self):
        cmd, env, cwd = self._etapes()[4]
        self.assertEqual(
            cmd,
            ["install", "-D", "-m", "0755", eco.GREENIT_LANCEUR]
            + [self.chemins["chromium"]],
        )
        self.assertEqual(
            self.chemins["chromium"],
            os.path.join(self.dossier, "bin", "chromium"),
        )
        self.assertTrue(os.access(eco.GREENIT_LANCEUR, os.X_OK))

    def test_mise_pose_node_dans_le_dossier_prive(self):
        cmd, env, cwd = self._etapes()[5]
        self.assertEqual(
            cmd, ["/usr/bin/mise", "install", f"node@{eco.GREENIT_NODE}"]
        )
        self.assertEqual(env["MISE_DATA_DIR"], self.chemins["mise"])
        self.assertEqual(cwd, self.dossier)
        self.assertTrue(
            self.chemins["node"].startswith(self.chemins["mise"] + os.sep)
        )

    def test_mise_ne_pose_rien_hors_du_dossier_prive(self):
        """Données, cache et état de mise vont sous bin/mise/."""
        for _, env, _ in self._etapes()[5:]:
            for nom in ("MISE_DATA_DIR", "MISE_CACHE_DIR", "MISE_STATE_DIR"):
                self.assertTrue(
                    (env[nom] + os.sep).startswith(
                        self.chemins["mise"] + os.sep
                    ),
                    nom,
                )

    def test_mise_et_lanceur_comptent_comme_installation(self):
        """bin/ porte le Node privé et le lanceur : les écrans des données
        les rangent dans « install », jamais dans « config »."""
        racine = self.dossier
        prive = et.chemin_prive(FICHE.cle, racine)
        chemins = eco.greenit_chemins(prive)
        _poser(chemins["node"], "x")
        _poser(chemins["chromium"], "x")
        _poser(chemins["bundle"], "x")
        groupes = {
            g["categorie"]: g["chemins"]
            for g in et.categories_fichiers(FICHE.cle, racine)
        }
        self.assertEqual(
            sorted(groupes["install"]),
            [os.path.join(prive, "bin"), os.path.join(prive, "src")],
        )
        self.assertNotIn("config", groupes)

    def test_npm_ci_sous_ce_node_sans_navigateur(self):
        cmd, env, cwd = self._etapes()[6]
        self.assertEqual(
            cmd[:5],
            ["/usr/bin/mise", "exec", f"node@{eco.GREENIT_NODE}", "--", "npm"],
        )
        self.assertEqual(cmd[5], "ci")
        self.assertIn("--omit=dev", cmd)
        # Le postinstall construit dist/greenItBundle.js.
        self.assertNotIn("--ignore-scripts", cmd)
        self.assertEqual(cwd, self.chemins["src"])
        for nom, valeur in mo.SANS_TELECHARGEMENT_NAVIGATEUR.items():
            self.assertEqual(env[nom], valeur)
        self.assertEqual(env["MISE_DATA_DIR"], self.chemins["mise"])

    def test_sans_mise_la_commande_le_nomme(self):
        with mock.patch.object(eco.shutil, "which", return_value=None):
            etapes = SOURCE.commandes(self.dossier)
        self.assertEqual(etapes[5][0][0], "mise")

    def test_node_epingle_a_la_version_du_dockerfile(self):
        self.assertRegex(eco.GREENIT_NODE, r"^24\.\d+\.\d+$")
        for base in re.findall(r"^FROM\s+(\S+)", _dockerfile(), re.M):
            self.assertIn(f"node:{eco.GREENIT_NODE}-", base)

    def test_executable_seulement_quand_tout_est_la(self):
        self.assertIsNone(SOURCE.executable(self.dossier))
        _poser(self.chemins["node"])
        self.assertIsNone(SOURCE.executable(self.dossier))
        _poser(self.chemins["bundle"])
        self.assertIsNone(SOURCE.executable(self.dossier))
        _poser(self.chemins["chromium"])
        # Un lanceur non exécutable ne compte pas.
        self.assertIsNone(SOURCE.executable(self.dossier))
        os.chmod(self.chemins["chromium"], 0o755)
        self.assertEqual(SOURCE.executable(self.dossier), self.chemins["node"])

    def test_le_moteur_retrouve_le_node_prive(self):
        prive = et.chemin_prive(FICHE.cle, self.dossier)
        chemins = eco.greenit_chemins(prive)
        _installer(chemins)
        self.assertEqual(
            mo.executable(FICHE.cle, SOURCE, racine=self.dossier),
            chemins["node"],
        )


class TestArguments(unittest.TestCase):
    """Les arguments de « greenit analyse », mode par mode."""

    def setUp(self):
        self._temp = tempfile.TemporaryDirectory()
        self.racine = self._temp.name

    def tearDown(self):
        self._temp.cleanup()

    def test_local_le_programme_en_tete_puis_l_entree_generee(self):
        ctx, _, souche = _contexte(self.racine, SOURCE)
        args, env = FICHE.arguments(ctx)
        programme = os.path.join(
            et.chemin_prive(FICHE.cle, self.racine), "src", "greenit"
        )
        self.assertEqual(
            args[:3], [programme, "analyse", souche + ".urls.yaml"]
        )
        self.assertEqual(
            args[3], "../reports/exemple.test_1/greenit-rapport.html"
        )
        self.assertEqual(
            args[4:],
            [
                "--format=html",
                "--language=fr",
                "--device=desktop",
                "--max_tab=2",
                "--retry=1",
                "--timeout=60000",
            ],
        )
        self.assertEqual(
            env,
            {
                "PUPPETEER_EXECUTABLE_PATH": eco.greenit_chemins(ctx.dossier)[
                    "chromium"
                ],
                "CHROME_PATH": eco.greenit_chemins(ctx.dossier)["chromium"],
                "GREENIT_CHROMIUM": "/usr/bin/chromium",
            },
        )

    def test_local_le_rapport_et_json_tombent_dans_le_dossier_de_l_analyse(
        self,
    ):
        """Le même chemin relatif, lu depuis reports/ (le répertoire
        courant) et depuis src/ (la racine de l'outil, où il range json/),
        mène au dossier <souche>/."""
        ctx, _, souche = _contexte(self.racine, SOURCE)
        rapport = FICHE.arguments(ctx)[0][3]
        prive = et.chemin_prive(FICHE.cle, self.racine)
        courant = et.chemin_rapports(FICHE.cle, self.racine)
        self.assertEqual(
            os.path.normpath(os.path.join(courant, rapport)),
            os.path.join(souche, "greenit-rapport.html"),
        )
        racine_outil = eco.greenit_chemins(prive)["src"]
        self.assertEqual(
            os.path.normpath(
                os.path.join(racine_outil, os.path.dirname(rapport), "json")
            ),
            os.path.join(souche, "json"),
        )

    def test_local_la_commande_lance_le_node_prive_dans_reports(self):
        """Le Chromium de l'hôte passe par le lanceur, qui lui rend son bac
        à sable : la variable de la fiche l'emporte sur celle du moteur."""
        prive = et.chemin_prive(FICHE.cle, self.racine)
        chemins = eco.greenit_chemins(prive)
        _installer(chemins)
        ctx, montages, _ = _contexte(self.racine, SOURCE)
        cmd, env, cwd = mo.commande_lancement(
            FICHE, SOURCE, ctx, montages, racine=self.racine
        )
        self.assertEqual(
            cmd[:3], [chemins["node"], chemins["programme"], "analyse"]
        )
        self.assertEqual(cwd, et.chemin_rapports(FICHE.cle, self.racine))
        self.assertEqual(env["PUPPETEER_EXECUTABLE_PATH"], chemins["chromium"])
        self.assertEqual(env["CHROME_PATH"], chemins["chromium"])
        self.assertEqual(env["GREENIT_CHROMIUM"], "/usr/bin/chromium")
        self.assertEqual(env["PUPPETEER_SKIP_DOWNLOAD"], "true")

    def test_conteneur_sans_programme_chemins_interieurs(self):
        ctx, _, _ = _contexte(self.racine, IMAGE)
        args, env = FICHE.arguments(ctx)
        self.assertEqual(
            args[:3],
            [
                "analyse",
                "/reports/exemple.test_1.urls.yaml",
                "../reports/exemple.test_1/greenit-rapport.html",
            ],
        )

    def test_conteneur_le_rapport_et_json_tombent_dans_le_montage(self):
        """Lu depuis le WORKDIR de l'image et depuis le dossier où elle pose
        l'outil, le chemin relatif mène au dossier de l'analyse sous le
        montage des rapports."""
        texte = _dockerfile()
        travail = re.findall(r"^WORKDIR\s+(\S+)", texte, re.M)[-1]
        entree = re.findall(r"^ENTRYPOINT\s+(\[.*\])", texte, re.M)[-1]
        programme = json.loads(entree)[-1]
        racine_outil = posixpath.dirname(programme)
        self.assertEqual(travail, IMAGE.rapports)
        ctx, _, _ = _contexte(self.racine, IMAGE)
        rapport = FICHE.arguments(ctx)[0][2]
        self.assertEqual(
            posixpath.normpath(posixpath.join(travail, rapport)),
            "/reports/exemple.test_1/greenit-rapport.html",
        )
        self.assertEqual(
            posixpath.normpath(
                posixpath.join(
                    racine_outil, posixpath.dirname(rapport), "json"
                )
            ),
            "/reports/exemple.test_1/json",
        )

    def test_conteneur_la_commande_monte_reports_et_agrandit_shm(self):
        ctx, montages, souche = _contexte(self.racine, IMAGE)
        cmd, env, cwd = mo.commande_lancement(
            FICHE, IMAGE, ctx, montages, MOTEUR, racine=self.racine
        )
        self.assertIsNone(env)
        self.assertIsNone(cwd)
        self.assertIn("--shm-size=1g", cmd)
        self.assertIn(f"{os.path.dirname(souche)}:/reports:z", cmd)
        image = cmd.index("erplibre/greenit:" + eco.GREENIT_VERSION)
        self.assertEqual(cmd[image + 1], "analyse")
        self.assertIn("PUPPETEER_EXECUTABLE_PATH=/usr/bin/chromium", cmd)

    def test_en_root_rien_a_ajouter(self):
        """L'outil passe lui-même --no-sandbox à Chromium ; en conteneur
        le lanceur n'intervient pas."""
        ctx, _, _ = _contexte(self.racine, IMAGE, en_root=False)
        ctx_root, _, _ = _contexte(self.racine, IMAGE, en_root=True)
        self.assertEqual(FICHE.arguments(ctx), FICHE.arguments(ctx_root))
        self.assertNotIn("--no-sandbox", FICHE.arguments(ctx_root)[0])
        self.assertNotIn("GREENIT_CHROMIUM", FICHE.arguments(ctx_root)[1])

    def test_options_choisies_et_plafonnees(self):
        ctx, _, _ = _contexte(
            self.racine,
            SOURCE,
            {
                "format": "xlsx",
                "langue": "en",
                "appareil": "iPad",
                "onglets": 99,
                "delai": "1h",
            },
        )
        args = FICHE.arguments(ctx)[0]
        self.assertEqual(
            args[3], "../reports/exemple.test_1/greenit-rapport.xlsx"
        )
        for drapeau in (
            "--format=xlsx",
            "--language=en",
            "--device=iPad",
            "--max_tab=5",
            "--timeout=300000",
        ):
            self.assertIn(drapeau, args)

    def test_scenario_de_l_operateur_remplace_l_entree(self):
        scenario = os.path.join(self.racine, "scenarios", "parcours.yaml")
        ctx, _, _ = _contexte(self.racine, SOURCE, scenario=scenario)
        self.assertEqual(FICHE.arguments(ctx)[0][2], scenario)
        ctx, montages, _ = _contexte(self.racine, IMAGE, scenario=scenario)
        self.assertEqual(
            FICHE.arguments(ctx)[0][1], "/scenarios/parcours.yaml"
        )
        self.assertIn(
            (os.path.dirname(scenario), mo.MONTAGE_SCENARIOS, True), montages
        )

    def test_tz_de_l_hote_passe_au_conteneur_seulement(self):
        with mock.patch.dict(os.environ, {"TZ": "Etc/UTC"}):
            ctx, _, _ = _contexte(self.racine, IMAGE)
            self.assertEqual(FICHE.arguments(ctx)[1], {"TZ": "Etc/UTC"})
            ctx, _, _ = _contexte(self.racine, SOURCE)
            self.assertNotIn("TZ", FICHE.arguments(ctx)[1])
        with mock.patch.dict(os.environ, clear=True):
            ctx, _, _ = _contexte(self.racine, IMAGE)
            self.assertEqual(FICHE.arguments(ctx)[1], {})


class TestDockerfile(unittest.TestCase):
    """L'image locale : Debian et son Chromium, le commit de la fiche."""

    def test_le_commit_du_dockerfile_est_celui_de_la_fiche(self):
        defauts = re.findall(
            r"^ARG\s+GREENIT_COMMIT=(\S+)", _dockerfile(), re.M
        )
        self.assertEqual(defauts, [eco.GREENIT_COMMIT])
        self.assertEqual(
            IMAGE.arguments_build, {"GREENIT_COMMIT": eco.GREENIT_COMMIT}
        )
        self.assertIn(
            'test "$(git -C /greenit rev-parse HEAD)"', _dockerfile()
        )

    def test_chromium_de_debian_et_aucun_telechargement(self):
        texte = _dockerfile()
        self.assertRegex(texte, r"apt-get install[^\n]*\bchromium\b")
        self.assertIn("PUPPETEER_EXECUTABLE_PATH=/usr/bin/chromium", texte)
        self.assertIn("PUPPETEER_SKIP_DOWNLOAD=true", texte)
        self.assertEqual(IMAGE.navigateur, "/usr/bin/chromium")
        self.assertNotRegex(texte, r"(?i)dl\.google|apt-key|chrome-stable")

    def test_npm_ci_avec_son_postinstall(self):
        texte = _dockerfile()
        self.assertIn("npm ci --omit=dev", texte)
        self.assertNotIn("--ignore-scripts", texte)

    def test_chaque_from_est_epingle(self):
        bases = re.findall(r"^FROM\s+(\S+)", _dockerfile(), re.M)
        self.assertEqual(len(bases), 2)
        for base in bases:
            self.assertTrue(spec.image_epinglee(base), base)


class TestFichiers(unittest.TestCase):
    """La liste YAML d'une page, générée depuis la cible."""

    def setUp(self):
        self._temp = tempfile.TemporaryDirectory()
        self.racine = self._temp.name

    def tearDown(self):
        self._temp.cleanup()

    def _charger(self, texte):
        try:
            import yaml
        except ImportError:
            self.skipTest("PyYAML absent")
        return yaml.safe_load(texte)

    def test_une_page_nommee_par_la_souche(self):
        ctx, _, souche = _contexte(self.racine, SOURCE)
        fichiers = mo.fichiers_a_ecrire(FICHE, ctx)
        self.assertEqual(list(fichiers), [souche + ".urls.yaml"])
        pages = self._charger(fichiers[souche + ".urls.yaml"])
        self.assertEqual(pages, [{"name": "exemple.test_1", "url": CIBLE}])

    def test_une_url_aux_caracteres_yaml_reste_une_chaine(self):
        cible = 'https://exemple.test/a?b=1&c=- #x: "y"\\z'
        souche = os.path.join(self.racine, "exemple.test_2")
        ctx, _ = mo.contexte(FICHE, SOURCE, cible, spec.defauts(FICHE), souche)
        pages = self._charger(FICHE.fichiers(ctx)["urls.yaml"])
        self.assertEqual(pages[0]["url"], cible)

    def test_l_attente_devient_wait_for_timeout(self):
        ctx, _, _ = _contexte(self.racine, SOURCE, {"attente": "2s"})
        pages = self._charger(FICHE.fichiers(ctx)["urls.yaml"])
        self.assertEqual(pages[0]["waitForTimeout"], 2000)
        ctx, _, _ = _contexte(self.racine, SOURCE, {"attente": "0s"})
        pages = self._charger(FICHE.fichiers(ctx)["urls.yaml"])
        self.assertNotIn("waitForTimeout", pages[0])


def _action(**champs):
    """Une mesure inventée, aux champs des JSON de page de l'outil."""
    base = {
        "ecoIndex": 70,
        "grade": "B",
        "waterConsumption": 2.4,
        "greenhouseGasesEmission": 1.6,
        "nbRequest": 12,
        # 2150 Ko de 1000 octets, comme les rapports de l'outil ; 2100 en
        # Ko de 1024 : la valeur sépare les deux diviseurs.
        "responsesSize": 2150340,
    }
    base.update(champs)
    return base


class TestApres(unittest.TestCase):
    """Le résumé lu dans <souche>/json/, sur des rapports inventés."""

    def setUp(self):
        self._temp = tempfile.TemporaryDirectory()
        self.racine = self._temp.name
        self.ctx, _, self.souche = _contexte(self.racine, SOURCE)
        self.json = os.path.join(self.souche, "json")
        os.makedirs(self.json)
        langue = mock.patch.object(eco, "get_lang", return_value="fr")
        langue.start()
        self.addCleanup(langue.stop)

    def tearDown(self):
        self._temp.cleanup()

    def _ecrire(self, nom, contenu):
        texte = contenu if isinstance(contenu, str) else json.dumps(contenu)
        _poser(os.path.join(self.json, nom), texte)

    def _page(self, url, actions, regles=None):
        return {
            "url": url,
            "name": "chargement",
            "bestPractices": regles or {},
            "actions": actions,
        }

    def test_mesures_echecs_et_regles(self):
        self._ecrire(
            "1.json",
            {
                "success": True,
                "url": "https://exemple.test/",
                "pages": [
                    self._page(
                        "https://exemple.test/",
                        [_action(), _action(name="défilement", ecoIndex=65)],
                        {
                            "CompressHttp": {"complianceLevel": "C"},
                            "UseETags": {},
                            "MinifiedJs": {"complianceLevel": "A"},
                        },
                    )
                ],
            },
        )
        self._ecrire(
            "2.json", {"success": False, "url": "https://b.exemple.test/"}
        )
        self._ecrire(
            "globalReport.json",
            {"ecoIndex": None, "worstRules": ["CompressHttp", "UseETags"]},
        )
        self.assertEqual(
            FICHE.apres(self.ctx, 0),
            [
                "https://exemple.test/ : EcoIndex 70 (B) · eau 2.4 cl ·"
                " GES 1.6 gCO2e · 12 requêtes · 2150 Ko · bonnes pratiques"
                " à corriger : 1",
                "https://exemple.test/ › défilement : EcoIndex 65 (B) ·"
                " eau 2.4 cl · GES 1.6 gCO2e · 12 requêtes · 2150 Ko ·"
                " bonnes pratiques à corriger : 1",
                "Pages en échec : 1 (https://b.exemple.test/)",
                "Règles les moins suivies : CompressHttp, UseETags",
            ],
        )

    def test_en_anglais_selon_la_langue_de_l_interface(self):
        """Le résumé suit l'interface, et non la langue du rapport."""
        self._ecrire(
            "1.json",
            {
                "success": True,
                "pages": [self._page("https://exemple.test/", [_action()])],
            },
        )
        ctx, _, _ = _contexte(self.racine, SOURCE, {"langue": "fr"})
        with mock.patch.object(eco, "get_lang", return_value="en"):
            lignes = FICHE.apres(ctx, 0)
        self.assertEqual(
            lignes,
            [
                "https://exemple.test/: EcoIndex 70 (B) · water 2.4 cl ·"
                " GHG 1.6 gCO2e · 12 requests · 2150 KB · best practices"
                " to correct: 0"
            ],
        )

    def test_les_pages_suivent_l_ordre_numerique(self):
        for rang in (10, 2, 1):
            self._ecrire(
                f"{rang}.json",
                {
                    "success": True,
                    "pages": [
                        self._page(
                            f"https://p{rang}.exemple.test/", [_action()]
                        )
                    ],
                },
            )
        lignes = FICHE.apres(self.ctx, 0)
        self.assertEqual(
            [ligne.split(" ")[0] for ligne in lignes],
            [
                "https://p1.exemple.test/",
                "https://p2.exemple.test/",
                "https://p10.exemple.test/",
            ],
        )

    def test_au_dela_du_plafond_une_ligne_de_suite(self):
        actions = [
            _action(name=f"a{n}") for n in range(eco.GREENIT_LIGNES + 3)
        ]
        self._ecrire(
            "1.json",
            {
                "success": True,
                "pages": [self._page("https://exemple.test/", actions)],
            },
        )
        lignes = FICHE.apres(self.ctx, 0)
        self.assertEqual(len(lignes), eco.GREENIT_LIGNES + 1)
        self.assertEqual(lignes[-1], "… et 3 autres mesures dans le rapport")

    def test_dossier_absent_rien(self):
        ctx, _ = mo.contexte(
            FICHE,
            SOURCE,
            CIBLE,
            spec.defauts(FICHE),
            os.path.join(self.racine, "absente_1"),
        )
        self.assertEqual(FICHE.apres(ctx, 1), [])

    def test_json_abimes_sautes_sans_lever(self):
        self._ecrire("1.json", "{pas du json")
        self._ecrire("2.json", "[1, 2]")
        self._ecrire(
            "3.json",
            {
                "success": True,
                "pages": [
                    self._page("https://exemple.test/", [{"ecoIndex": 5}]),
                    "pas une page",
                    self._page("https://ok.exemple.test/", [_action()]),
                ],
            },
        )
        self._ecrire("globalReport.json", {"worstRules": "pas une liste"})
        self._ecrire("notes.json", {"success": True})
        lignes = FICHE.apres(self.ctx, 0)
        self.assertEqual(len(lignes), 1)
        self.assertTrue(lignes[0].startswith("https://ok.exemple.test/ :"))


if __name__ == "__main__":
    unittest.main()
