#!/usr/bin/env python3
# © 2026 TechnoLibre (http://www.technolibre.ca)
# License AGPL-3.0 or later (http://www.gnu.org/licenses/agpl)
"""Les fiches de la catégorie « Performance » : Lighthouse, Lighthouse CI,
sitespeed.io et Yellow Lab Tools.

Chaque crochet est appelé sur un Contexte construit par le moteur
(mo.contexte) dans un dossier temporaire, en mode local et en conteneur :
arguments exacts, plafonds réappliqués, lighthouserc.json généré qui se
relit, contexte de build qui ne doit rien à git, résumés tirés de rapports
d'exemple inventés (et [] sur un rapport absent ou abîmé). S'y ajoutent les
fichiers de conf/external_tools/ : Dockerfiles épinglés, gabarits compose
(`compose config` quand un moteur répond), le lanceur de Yellow Lab Tools
(sur un module factice, quand Node répond) et son sélecteur de Node (sur
des programmes factices).

Les cibles sont des noms et adresses réservés à la documentation et aux
essais (exemple.test, 192.0.2.0/24).
"""

import hashlib
import json
import os
import re
import shutil
import stat
import subprocess
import tempfile
import textwrap
import unittest
from pathlib import Path
from unittest import mock

from script.todo import external_tools as et
from script.todo import external_tools_moteur as mo
from script.todo import external_tools_spec as spec
from script.todo.external_tools_specs import REGISTRE, performance

RACINE = Path(et.RACINE)
CONF = RACINE / "conf" / "external_tools"
CIBLE = "https://exemple.test/"
NOM = "exemple.test_20260101-000000"
CHROMIUM = "/usr/bin/chromium"


def _contexte(fiche, nom_mode, dossier, cible=CIBLE, options=None, **kw):
    """(ctx, montages) du mode `nom_mode`, les options plafonnées comme le
    fait le menu ; la souche vit dans `dossier`/reports/."""
    mode = mo.mode_par_nom(fiche, nom_mode)
    valeurs = spec.plafonner(fiche, {**spec.defauts(fiche), **(options or {})})
    souche = os.path.join(dossier, "reports", NOM)
    os.makedirs(os.path.dirname(souche), exist_ok=True)
    return mo.contexte(
        fiche, mode, cible, valeurs, souche, racine=dossier, **kw
    )


def _valeur(args, drapeau):
    """La valeur qui suit `drapeau` dans `args`."""
    return args[args.index(drapeau) + 1]


def _ecrire(chemin, contenu):
    """Écrit `contenu` (texte, ou objet JSON) en créant les dossiers."""
    os.makedirs(os.path.dirname(chemin), exist_ok=True)
    if not isinstance(contenu, str):
        contenu = json.dumps(contenu)
    with open(chemin, "w", encoding="utf-8") as fichier:
        fichier.write(contenu)


class _Dossier(unittest.TestCase):
    """Un dossier temporaire par test, effacé après lui."""

    def setUp(self):
        self.dossier = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.dossier)
        self.souche = os.path.join(self.dossier, "reports", NOM)

    def langue(self, code):
        """Fixe la langue du CLI que lisent les Texte de la fiche."""
        patch = mock.patch.object(performance, "get_lang", return_value=code)
        patch.start()
        self.addCleanup(patch.stop)


class TestFichesPerformance(unittest.TestCase):
    def test_les_quatre_fiches_sont_au_registre_et_valides(self):
        self.assertEqual(
            performance.OUTILS_CATEGORIE,
            [
                performance.LIGHTHOUSE,
                performance.LHCI,
                performance.SITESPEED,
                performance.YELLOWLABTOOLS,
            ],
        )
        for fiche in performance.OUTILS_CATEGORIE:
            with self.subTest(cle=fiche.cle):
                self.assertIs(REGISTRE[fiche.cle], fiche)
                self.assertEqual(spec.valider_outil(fiche), [])
                self.assertEqual(fiche.categorie, "performance")
                self.assertEqual(fiche.cible, "url")
                self.assertFalse(fiche.intrusif)
                self.assertTrue(spec.licence_libre(fiche.licence))

    def test_les_rangs_suivent_l_ordre_voulu(self):
        rangs = [f.rang for f in performance.OUTILS_CATEGORIE]
        self.assertEqual(rangs, sorted(rangs))
        self.assertEqual(len(set(rangs)), len(rangs))

    def test_modes_local_d_abord_puis_conteneur(self):
        attendus = {
            "lighthouse": ["npm", "local-image"],
            "lhci": ["npm", "local-image"],
            "sitespeed": ["npm", "container"],
            "yellowlabtools": ["npm", "local-image"],
        }
        for fiche in performance.OUTILS_CATEGORIE:
            with self.subTest(cle=fiche.cle):
                self.assertEqual(
                    [m.nom for m in fiche.modes], attendus[fiche.cle]
                )

    def test_les_outils_a_chromium_n_ont_que_des_images_construites(self):
        """Chromium : jamais d'image publiée en mode conteneur."""
        for fiche in performance.OUTILS_CATEGORIE:
            if not fiche.navigateur:
                continue
            with self.subTest(cle=fiche.cle):
                types = {m.TYPE for m in fiche.modes}
                self.assertNotIn("conteneur", types)
                self.assertIn("image_locale", types)

    def test_sitespeed_ne_tire_que_l_image_slim(self):
        """L'image complète embarque Chrome et Edge : seule « -slim »
        (Firefox seul) est admise."""
        conteneur = mo.mode_par_nom(performance.SITESPEED, "container")
        self.assertEqual(
            conteneur.image,
            "docker.io/sitespeedio/sitespeed.io:43.0.0-slim",
        )
        self.assertFalse(performance.SITESPEED.navigateur)

    def test_versions_epinglees_et_partagees(self):
        lighthouse = mo.mode_par_nom(performance.LIGHTHOUSE, "npm")
        self.assertEqual(lighthouse.version, "13.6.0")
        self.assertEqual(
            mo.mode_par_nom(
                performance.LIGHTHOUSE, "local-image"
            ).arguments_build["LIGHTHOUSE_VERSION"],
            lighthouse.version,
        )
        lhci = mo.mode_par_nom(performance.LHCI, "npm")
        self.assertEqual((lhci.paquet, lhci.version), ("@lhci/cli", "0.16.1"))
        self.assertEqual(
            performance.IMAGE_LHCI_SERVEUR,
            "docker.io/patrickhulce/lhci-server:0.16.1",
        )
        self.assertRegex(performance.YLT_SERVEUR_COMMIT, r"^[0-9a-f]{40}$")
        image = mo.mode_par_nom(performance.YELLOWLABTOOLS, "local-image")
        self.assertEqual(
            spec.etiquette_locale("yellowlabtools", image),
            performance.IMAGE_YLT,
        )

    def test_la_version_se_lit(self):
        for fiche in (
            performance.LIGHTHOUSE,
            performance.LHCI,
            performance.SITESPEED,
        ):
            with self.subTest(cle=fiche.cle):
                self.assertEqual(
                    mo.lire_version("13.6.0\n", fiche.version.motif),
                    (13, 6, 0),
                )

    def test_les_passages_sont_plafonnes(self):
        for fiche in (performance.LHCI, performance.SITESPEED):
            with self.subTest(cle=fiche.cle):
                self.assertEqual(
                    spec.plafonner(fiche, {"passages": 99})["passages"], 5
                )
                self.assertEqual(spec.defauts(fiche)["passages"], 1)

    def test_les_services_et_leurs_ports(self):
        lhci = performance.LHCI.service
        self.assertEqual(lhci.projet, "erplibre_lhci")
        self.assertEqual(
            spec.ports_defaut(performance.LHCI), [("LHCI_PORT", 4210)]
        )
        self.assertEqual(lhci.sonde, "/healthz")
        self.assertTrue(lhci.exposition_confirmee)
        ylt = performance.YELLOWLABTOOLS.service
        self.assertEqual(ylt.projet, "erplibre_yellowlabtools")
        self.assertEqual(
            spec.ports_defaut(performance.YELLOWLABTOOLS), [("YLT_PORT", 4230)]
        )
        self.assertEqual(ylt.images, (performance.IMAGE_YLT,))
        self.assertTrue(ylt.exposition_confirmee)
        debut, fin = spec.PLAGES_PORTS["performance"]
        for fiche in (performance.LHCI, performance.YELLOWLABTOOLS):
            for _, port in spec.ports_defaut(fiche):
                self.assertTrue(debut <= port <= fin, port)


class TestLighthouse(_Dossier):
    fiche = performance.LIGHTHOUSE

    def test_arguments_locaux(self):
        ctx, montages = _contexte(
            self.fiche, "npm", self.dossier, navigateur=CHROMIUM
        )
        args, env = self.fiche.arguments(ctx)
        self.assertEqual(montages, [])
        self.assertEqual(
            args,
            [
                CIBLE,
                "--quiet",
                "--output=json",
                "--output=html",
                f"--output-path={self.souche}",
                "--chrome-flags=--headless=new",
            ],
        )
        self.assertEqual(env, {})

    def test_le_moteur_designe_le_chromium(self):
        ctx, montages = _contexte(
            self.fiche, "npm", self.dossier, navigateur=CHROMIUM
        )
        mode = mo.mode_par_nom(self.fiche, "npm")
        _, variables, cwd = mo.commande_lancement(
            self.fiche, mode, ctx, montages, racine=self.dossier
        )
        self.assertEqual(variables["CHROME_PATH"], CHROMIUM)
        self.assertEqual(variables["PUPPETEER_SKIP_DOWNLOAD"], "true")
        self.assertEqual(cwd, et.chemin_rapports("lighthouse", self.dossier))

    def test_bureau_ajoute_le_prereglage(self):
        ctx, _ = _contexte(
            self.fiche, "npm", self.dossier, options={"appareil": "desktop"}
        )
        args, _ = self.fiche.arguments(ctx)
        self.assertEqual(args[-1], "--preset=desktop")

    def test_conteneur_en_root_sans_bac_a_sable(self):
        ctx, montages = _contexte(
            self.fiche, "local-image", self.dossier, en_root=True
        )
        args, _ = self.fiche.arguments(ctx)
        self.assertIn(f"--output-path=/reports/{NOM}", args)
        self.assertIn("--chrome-flags=--headless=new --no-sandbox", args)
        self.assertEqual(ctx.navigateur, "/usr/bin/chromium")
        self.assertEqual(
            montages, [(os.path.dirname(self.souche), "/reports")]
        )

    def test_conteneur_sans_root_garde_le_bac_a_sable(self):
        ctx, _ = _contexte(self.fiche, "local-image", self.dossier)
        args, _ = self.fiche.arguments(ctx)
        self.assertNotIn("--no-sandbox", " ".join(args))

    def test_apres_lit_les_scores(self):
        _ecrire(
            self.souche + ".report.json",
            {
                "categories": {
                    "performance": {"title": "Performance", "score": 0.734},
                    "seo": {"title": "SEO", "score": 1},
                    "pwa": {"title": "PWA", "score": None},
                }
            },
        )
        ctx, _ = _contexte(self.fiche, "npm", self.dossier)
        self.assertEqual(
            self.fiche.apres(ctx, 0), ["Performance 73 · SEO 100 · PWA ?"]
        )

    def test_apres_dit_l_erreur_d_execution(self):
        _ecrire(
            self.souche + ".report.json",
            {
                "runtimeError": {"code": "NO_FCP", "message": "No paint."},
                "categories": {},
            },
        )
        ctx, _ = _contexte(self.fiche, "npm", self.dossier)
        self.assertEqual(self.fiche.apres(ctx, 1), ["⚠ No paint."])

    def test_apres_sans_rapport_ou_abime(self):
        ctx, _ = _contexte(self.fiche, "npm", self.dossier)
        self.assertEqual(self.fiche.apres(ctx, 1), [])
        _ecrire(self.souche + ".report.json", "{tronqué")
        self.assertEqual(self.fiche.apres(ctx, 1), [])
        _ecrire(self.souche + ".report.json", "[1, 2]")
        self.assertEqual(self.fiche.apres(ctx, 1), [])
        _ecrire(self.souche + ".report.json", '{"categories": [1]}')
        self.assertEqual(self.fiche.apres(ctx, 1), [])


class TestLhci(_Dossier):
    fiche = performance.LHCI
    JETON = "00000000-0000-4000-8000-000000000000"

    def _configuration(self, ctx):
        fichiers = mo.fichiers_a_ecrire(self.fiche, ctx)
        chemin = self.souche + ".lighthouserc.json"
        self.assertEqual(list(fichiers), [chemin])
        return json.loads(fichiers[chemin])["ci"]

    def test_sans_jeton_le_rapport_reste_local(self):
        ctx, _ = _contexte(self.fiche, "npm", self.dossier)
        ci = self._configuration(ctx)
        self.assertEqual(ci["collect"]["url"], [CIBLE])
        self.assertEqual(ci["collect"]["numberOfRuns"], 1)
        self.assertEqual(
            ci["collect"]["settings"], {"chromeFlags": "--headless=new"}
        )
        self.assertEqual(
            ci["upload"], {"target": "filesystem", "outputDir": self.souche}
        )

    def test_avec_jeton_vers_le_serveur_sans_le_jeton_dans_le_fichier(self):
        ctx, _ = _contexte(
            self.fiche,
            "npm",
            self.dossier,
            options={
                "jeton": self.JETON,
                "serveur": "http://192.0.2.10:4210/",
                "appareil": "desktop",
                "passages": 9,
            },
        )
        ci = self._configuration(ctx)
        self.assertEqual(
            ci["upload"],
            {"target": "lhci", "serverBaseUrl": "http://192.0.2.10:4210"},
        )
        self.assertEqual(ci["collect"]["numberOfRuns"], 5)
        self.assertEqual(ci["collect"]["settings"]["preset"], "desktop")
        texte = self.fiche.fichiers(ctx)["lighthouserc.json"]
        self.assertNotIn(self.JETON, texte)
        args, env = self.fiche.arguments(ctx)
        self.assertEqual(env["LHCI_TOKEN"], self.JETON)
        self.assertEqual(
            args,
            ["autorun", f"--config={self.souche}.lighthouserc.json"],
        )

    def test_le_contexte_de_build_ne_doit_rien_a_git(self):
        ctx, _ = _contexte(self.fiche, "npm", self.dossier)
        _, env = self.fiche.arguments(ctx)
        self.assertNotIn("LHCI_TOKEN", env)
        self.assertEqual(env["GIT_DIR"], "/dev/null")
        self.assertEqual(
            env["LHCI_BUILD_CONTEXT__CURRENT_HASH"],
            hashlib.sha1(NOM.encode()).hexdigest(),
        )
        self.assertEqual(
            env["LHCI_BUILD_CONTEXT__COMMIT_TIME"], "2026-01-01T00:00:00"
        )
        self.assertEqual(env["LHCI_BUILD_CONTEXT__CURRENT_BRANCH"], "main")
        self.assertEqual(env["LHCI_BUILD_CONTEXT__COMMIT_MESSAGE"], CIBLE)
        # Vides, ces variables renverraient lhci vers git.
        for nom in (
            "LHCI_BUILD_CONTEXT__AUTHOR",
            "LHCI_BUILD_CONTEXT__AVATAR_URL",
        ):
            self.assertTrue(env[nom], nom)
        self.assertNotIn("@", env["LHCI_BUILD_CONTEXT__AUTHOR"])

    def test_deux_souches_deux_empreintes(self):
        """Le serveur refuse deux mesures sous la même empreinte : la
        souche suffixée « -2 » en donne une autre."""
        ctx, _ = _contexte(self.fiche, "npm", self.dossier)
        autre = ctx.__class__(**{**ctx.__dict__, "souche": ctx.souche + "-2"})
        _, env = self.fiche.arguments(ctx)
        _, env2 = self.fiche.arguments(autre)
        self.assertNotEqual(
            env["LHCI_BUILD_CONTEXT__CURRENT_HASH"],
            env2["LHCI_BUILD_CONTEXT__CURRENT_HASH"],
        )
        self.assertEqual(
            env2["LHCI_BUILD_CONTEXT__COMMIT_TIME"], "2026-01-01T00:00:00"
        )

    def test_une_souche_sans_horodatage_garde_une_date(self):
        ctx, _ = _contexte(self.fiche, "npm", self.dossier)
        autre = ctx.__class__(
            **{**ctx.__dict__, "souche": os.path.join(self.dossier, "x")}
        )
        _, env = self.fiche.arguments(autre)
        self.assertRegex(
            env["LHCI_BUILD_CONTEXT__COMMIT_TIME"],
            r"^\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d$",
        )

    def test_un_serveur_qui_n_est_pas_une_url_est_refuse(self):
        ctx, _ = _contexte(
            self.fiche,
            "npm",
            self.dossier,
            options={"jeton": self.JETON, "serveur": "ftp://exemple.test"},
        )
        with self.assertRaises(ValueError):
            self.fiche.arguments(ctx)
        with self.assertRaises(ValueError):
            mo.fichiers_a_ecrire(self.fiche, ctx)
        self.assertEqual(self.fiche.apres(ctx, 1), [])

    def test_le_refus_du_serveur_se_dit_dans_la_langue_du_cli(self):
        ctx, _ = _contexte(
            self.fiche,
            "npm",
            self.dossier,
            options={"jeton": self.JETON, "serveur": "ftp://exemple.test"},
        )
        for code, debut in (("en", "not an http"), ("fr", "URL du serveur")):
            with self.subTest(langue=code):
                self.langue(code)
                with self.assertRaises(ValueError) as erreur:
                    self.fiche.arguments(ctx)
                self.assertTrue(str(erreur.exception).startswith(debut))
                self.assertIn("'ftp://exemple.test'", str(erreur.exception))

    def test_conteneur_chemins_interieurs_et_reseau_de_l_hote(self):
        ctx, montages = _contexte(
            self.fiche, "local-image", self.dossier, en_root=True
        )
        args, _ = self.fiche.arguments(ctx)
        self.assertEqual(args[1], f"--config=/reports/{NOM}.lighthouserc.json")
        ci = json.loads(self.fiche.fichiers(ctx)["lighthouserc.json"])["ci"]
        self.assertEqual(ci["upload"]["outputDir"], f"/reports/{NOM}")
        self.assertEqual(
            ci["collect"]["settings"]["chromeFlags"],
            "--headless=new --no-sandbox",
        )
        mode = mo.mode_par_nom(self.fiche, "local-image")
        self.assertEqual(mode.options, ("--network=host",))
        moteur = {"moteur": "podman", "binaire": "podman", "sans_sudo": True}
        cmd, _, _ = mo.commande_lancement(
            self.fiche, mode, ctx, montages, moteur, racine=self.dossier
        )
        self.assertIn("--network=host", cmd)
        self.assertEqual(cmd[cmd.index("erplibre/lhci:0.16.1") + 1], "autorun")

    def test_apres_lit_le_manifeste(self):
        _ecrire(
            os.path.join(self.souche, "manifest.json"),
            [
                {
                    "url": CIBLE,
                    "isRepresentativeRun": False,
                    "summary": {"performance": 0.1},
                },
                {
                    "url": CIBLE,
                    "isRepresentativeRun": True,
                    "summary": {"performance": 0.88, "seo": 1},
                },
            ],
        )
        ctx, _ = _contexte(self.fiche, "npm", self.dossier)
        self.langue("fr")
        self.assertEqual(
            self.fiche.apres(ctx, 0), [f"{CIBLE} : performance 88 · seo 100"]
        )
        self.langue("en")
        self.assertEqual(
            self.fiche.apres(ctx, 0), [f"{CIBLE}: performance 88 · seo 100"]
        )

    def test_apres_avec_jeton_donne_le_tableau_de_bord(self):
        """Le tableau de bord est le résultat d'un téléversement réussi :
        un Ailleurs, que le moteur compte comme un rapport."""
        ctx, _ = _contexte(
            self.fiche, "npm", self.dossier, options={"jeton": self.JETON}
        )
        self.langue("en")
        lignes = self.fiche.apres(ctx, 0)
        self.assertEqual(len(lignes), 1)
        self.assertIsInstance(lignes[0], spec.Ailleurs)
        self.assertTrue(lignes[0].texte.endswith("http://127.0.0.1:4210/app/"))

    def test_un_televersement_en_echec_n_est_pas_un_resultat(self):
        ctx, _ = _contexte(
            self.fiche, "npm", self.dossier, options={"jeton": self.JETON}
        )
        lignes = self.fiche.apres(ctx, 1)
        self.assertEqual(len(lignes), 1)
        self.assertNotIsInstance(lignes[0], spec.Ailleurs)
        self.assertTrue(lignes[0].endswith("http://127.0.0.1:4210/app/"))

    def test_la_note_ne_promet_plus_d_echec(self):
        from script.todo.todo_i18n import TRANSLATIONS

        message = TRANSLATIONS["No report written (code {code})."]
        for code in ("en", "fr"):
            with self.subTest(langue=code):
                cite = message[code].split(" (")[0]
                self.assertNotIn(cite, performance.tr(self.fiche.note, code))

    def test_apres_sans_manifeste_ou_abime(self):
        ctx, _ = _contexte(self.fiche, "npm", self.dossier)
        self.assertEqual(self.fiche.apres(ctx, 1), [])
        _ecrire(os.path.join(self.souche, "manifest.json"), "{")
        self.assertEqual(self.fiche.apres(ctx, 1), [])
        _ecrire(os.path.join(self.souche, "manifest.json"), '{"a": 1}')
        self.assertEqual(self.fiche.apres(ctx, 1), [])


class TestSitespeed(_Dossier):
    fiche = performance.SITESPEED
    COMMUNS = [
        "-b",
        "firefox",
        "--headless",
        "-n",
        "1",
        "--video",
        "false",
        "--visualMetrics",
        "false",
        "--plugins.add",
        "analysisstorer",
        "--outputFolder",
    ]

    def test_arguments_locaux(self):
        ctx, _ = _contexte(self.fiche, "npm", self.dossier)
        args, env = self.fiche.arguments(ctx)
        self.assertEqual(args, [CIBLE] + self.COMMUNS + [self.souche])
        self.assertEqual(env, {})
        self.assertIsNone(ctx.navigateur)

    def test_arguments_conteneur_par_node_sans_start_sh(self):
        ctx, montages = _contexte(
            self.fiche, "container", self.dossier, options={"passages": 3}
        )
        args, env = self.fiche.arguments(ctx)
        self.assertEqual(
            args[:3],
            [
                "--max-old-space-size=2048",
                "/usr/src/app/bin/sitespeed.js",
                CIBLE,
            ],
        )
        self.assertEqual(_valeur(args, "-n"), "3")
        self.assertEqual(
            _valeur(args, "--outputFolder"), f"/sitespeed.io/{NOM}"
        )
        self.assertEqual(env, {"HOME": "/tmp"})
        self.assertEqual(
            montages, [(os.path.dirname(self.souche), "/sitespeed.io")]
        )
        mode = mo.mode_par_nom(self.fiche, "container")
        self.assertIn("--entrypoint=node", mode.options)
        self.assertIn("--shm-size=2g", mode.options)

    def test_apres_lit_les_resumes(self):
        donnees = os.path.join(self.souche, "data")
        _ecrire(
            os.path.join(donnees, "coach.summary-total.json"),
            {"score": {"median": 87, "mean": 87}},
        )
        _ecrire(
            os.path.join(donnees, "browsertime.summary-total.json"),
            {
                "googleWebVitals": {
                    "firstContentfulPaint": {"median": 500},
                    "largestContentfulPaint": {"median": 640},
                },
                "timings": {"fullyLoaded": {"median": 900}},
            },
        )
        _ecrire(os.path.join(self.souche, "index.html"), "<html></html>")
        ctx, _ = _contexte(self.fiche, "npm", self.dossier)
        self.langue("en")
        self.assertEqual(self.fiche.apres(ctx, 0)[0], "Coach: 87/100")
        self.langue("fr")
        lignes = self.fiche.apres(ctx, 0)
        self.assertEqual(lignes[0], "Coach : 87/100")
        self.assertEqual(
            lignes[1], "FCP 500 ms · LCP 640 ms · fullyLoaded 900 ms"
        )
        self.assertTrue(
            lignes[2].endswith(os.path.join(self.souche, "index.html"))
        )

    def test_apres_sans_rapport_ou_abime(self):
        ctx, _ = _contexte(self.fiche, "npm", self.dossier)
        self.assertEqual(self.fiche.apres(ctx, 1), [])
        donnees = os.path.join(self.souche, "data")
        _ecrire(os.path.join(donnees, "coach.summary-total.json"), "[")
        _ecrire(
            os.path.join(donnees, "browsertime.summary-total.json"),
            {"timings": "rien"},
        )
        self.assertEqual(self.fiche.apres(ctx, 1), [])


class TestYellowLabTools(_Dossier):
    fiche = performance.YELLOWLABTOOLS

    def _mode(self):
        return mo.mode_par_nom(self.fiche, "npm")

    def test_installation_locale_sans_script_et_sans_navigateur(self):
        prive = os.path.join(self.dossier, "prive")
        etapes = self._mode().commandes(prive)
        npm = os.path.join(prive, "npm")
        noeud = os.path.join(npm, "ylt-node")
        conf = et.chemin_conf("yellowlabtools")
        self.assertEqual(etapes[0], (["mkdir", "-p", npm], None, None))
        self.assertEqual(
            etapes[1][0],
            ["install", "-m", "0755", os.path.join(conf, "ylt-node"), noeud],
        )
        self.assertEqual(
            etapes[2][0][-1], os.path.join(npm, "ylt-rapport.cjs")
        )
        installation, env, cwd = etapes[3]
        self.assertEqual(installation[:3], [noeud, "npm", "install"])
        self.assertIn("--ignore-scripts", installation)
        self.assertEqual(installation[-1], "yellowlabtools@3.0.1")
        self.assertEqual(_valeur(installation, "--prefix"), npm)
        self.assertEqual(cwd, npm)
        self.assertEqual(env["PUPPETEER_SKIP_DOWNLOAD"], "true")
        self.assertEqual(env["SHARP_IGNORE_GLOBAL_LIBVIPS"], "1")
        self.assertEqual(
            etapes[4][0], [noeud, "npm", "rebuild", "--prefix", npm, "sharp"]
        )
        for cmd, _, _ in etapes:
            self.assertTrue(all(isinstance(a, str) for a in cmd), cmd)
        for source in ("ylt-node", "ylt-rapport.cjs"):
            self.assertTrue((CONF / "yellowlabtools" / source).is_file())

    def test_l_executable_attend_paquet_et_lanceur(self):
        prive = os.path.join(self.dossier, "prive")
        npm = os.path.join(prive, "npm")
        self.assertIsNone(self._mode().executable(prive))
        _ecrire(os.path.join(npm, "ylt-node"), "#!/bin/sh\n")
        _ecrire(os.path.join(npm, "ylt-rapport.cjs"), "")
        self.assertIsNone(self._mode().executable(prive))
        _ecrire(
            os.path.join(
                npm, "node_modules", "yellowlabtools", "package.json"
            ),
            "{}",
        )
        self.assertEqual(
            self._mode().executable(prive), os.path.join(npm, "ylt-node")
        )

    def test_arguments_locaux_par_le_selecteur_de_node(self):
        ctx, _ = _contexte(
            self.fiche, "npm", self.dossier, navigateur=CHROMIUM
        )
        args, env = self.fiche.arguments(ctx)
        lanceur = os.path.join(
            self.dossier, et.PRIVE, "yellowlabtools", "npm", "ylt-rapport.cjs"
        )
        self.assertEqual(
            args,
            [
                "node",
                lanceur,
                CIBLE,
                self.souche + ".json",
                "--device=desktop",
                f"--screenshot={self.souche}.png",
            ],
        )
        self.assertEqual(env, {"PHANTOMAS_CHROMIUM_EXECUTABLE": CHROMIUM})

    def test_arguments_conteneur(self):
        ctx, _ = _contexte(
            self.fiche,
            "local-image",
            self.dossier,
            options={"appareil": "phone"},
        )
        args, env = self.fiche.arguments(ctx)
        self.assertEqual(
            args,
            [
                CIBLE,
                f"/reports/{NOM}.json",
                "--device=phone",
                f"--screenshot=/reports/{NOM}.png",
            ],
        )
        self.assertEqual(
            env, {"PHANTOMAS_CHROMIUM_EXECUTABLE": "/usr/bin/chromium"}
        )

    def test_un_appareil_inconnu_reprend_le_defaut(self):
        self.assertEqual(
            spec.plafonner(self.fiche, {"appareil": "--x"})["appareil"],
            "desktop",
        )

    def test_apres_lit_les_notes(self):
        _ecrire(
            self.souche + ".json",
            {
                "scoreProfiles": {
                    "generic": {
                        "globalScore": 58,
                        "categories": {
                            "pageWeight": {
                                "label": "Network",
                                "categoryScore": 90,
                            },
                            "badCSS": {"categoryScore": 29},
                        },
                    }
                }
            },
        )
        ctx, _ = _contexte(self.fiche, "npm", self.dossier)
        lignes = self.fiche.apres(ctx, 0)
        self.assertEqual(len(lignes), 2)
        self.assertIn("58/100", lignes[0])
        self.assertEqual(lignes[1], "Network 90 · badCSS 29")

    def test_apres_sans_rapport_ou_abime(self):
        ctx, _ = _contexte(self.fiche, "npm", self.dossier)
        self.assertEqual(self.fiche.apres(ctx, 1), [])
        _ecrire(self.souche + ".json", "{")
        self.assertEqual(self.fiche.apres(ctx, 1), [])
        _ecrire(self.souche + ".json", '{"scoreProfiles": []}')
        self.assertEqual(self.fiche.apres(ctx, 1), [])
        _ecrire(
            self.souche + ".json",
            '{"scoreProfiles": {"generic": {"categories": [1]}}}',
        )
        self.assertEqual(self.fiche.apres(ctx, 1), [])


class TestLanceurYellowLabTools(_Dossier):
    """ylt-rapport.cjs sur un module yellowlabtools factice (YLT_MODULES),
    quand Node répond."""

    LANCEUR = CONF / "yellowlabtools" / "ylt-rapport.cjs"

    def setUp(self):
        super().setUp()
        self.node = shutil.which("node")
        if not self.node:
            self.skipTest("node absent")
        self.modules = os.path.join(self.dossier, "modules")

    def _factice(self, corps):
        _ecrire(
            os.path.join(self.modules, "yellowlabtools", "index.js"),
            textwrap.dedent(corps),
        )

    def _lancer(self, *args):
        return subprocess.run(
            [self.node, str(self.LANCEUR), *args],
            capture_output=True,
            text=True,
            timeout=60,
            env={**os.environ, "YLT_MODULES": self.modules},
            check=False,
        )

    def test_le_lanceur_se_compile(self):
        fin = subprocess.run(
            [self.node, "--check", str(self.LANCEUR)],
            capture_output=True,
            text=True,
            timeout=60,
            check=False,
        )
        self.assertEqual(fin.returncode, 0, fin.stderr)

    def test_le_resultat_s_ecrit_dans_le_fichier(self):
        self._factice(
            """
            module.exports = (url, options) =>
              Promise.resolve({ url, options, scoreProfiles: {} });
            """
        )
        sortie = os.path.join(self.dossier, "r.json")
        fin = self._lancer(CIBLE, sortie, "--device=phone")
        self.assertEqual(fin.returncode, 0, fin.stderr)
        with open(sortie, encoding="utf-8") as fichier:
            resultat = json.load(fichier)
        self.assertEqual(resultat["url"], CIBLE)
        self.assertEqual(resultat["options"], {"device": "phone"})
        self.assertFalse(os.path.exists(sortie + ".part"))

    def test_un_echec_rend_1_sans_rapport(self):
        self._factice(
            """
            module.exports = () => Promise.reject(new Error("refus"));
            """
        )
        sortie = os.path.join(self.dossier, "r.json")
        fin = self._lancer(CIBLE, sortie)
        self.assertEqual(fin.returncode, 1)
        self.assertIn("refus", fin.stderr)
        self.assertFalse(os.path.exists(sortie))

    def test_arguments_invalides(self):
        self._factice("module.exports = () => Promise.resolve({});\n")
        self.assertEqual(self._lancer(CIBLE).returncode, 2)
        self.assertEqual(
            self._lancer(
                CIBLE, os.path.join(self.dossier, "r.txt")
            ).returncode,
            2,
        )
        fin = self._lancer(
            CIBLE,
            os.path.join(self.dossier, "r.json"),
            "--screenshot=capture.jpg",
        )
        self.assertEqual(fin.returncode, 2)


class TestSelecteurDeNode(_Dossier):
    """ylt-node choisit le Node du PATH s'il est de 18 à 22, sinon mise ;
    des programmes factices tiennent lieu de node et de mise."""

    SELECTEUR = CONF / "yellowlabtools" / "ylt-node"

    def setUp(self):
        super().setUp()
        self.bin = os.path.join(self.dossier, "bin")
        os.makedirs(self.bin)
        self._programme("temoin", 'echo "temoin $*"')

    def _programme(self, nom, corps):
        chemin = os.path.join(self.bin, nom)
        _ecrire(chemin, f"#!/bin/sh\n{corps}\n")
        os.chmod(chemin, os.stat(chemin).st_mode | stat.S_IXUSR)

    def _lancer(self):
        return subprocess.run(
            ["/bin/sh", str(self.SELECTEUR), "temoin", "a", "b"],
            capture_output=True,
            text=True,
            timeout=30,
            env={"PATH": self.bin},
            check=False,
        )

    def test_la_syntaxe_tient(self):
        fin = subprocess.run(
            ["/bin/sh", "-n", str(self.SELECTEUR)],
            capture_output=True,
            text=True,
            check=False,
        )
        self.assertEqual(fin.returncode, 0, fin.stderr)

    def test_node_22_du_path(self):
        self._programme("node", "echo 22")
        fin = self._lancer()
        self.assertEqual(fin.returncode, 0, fin.stderr)
        self.assertEqual(fin.stdout.strip(), "temoin a b")

    def test_node_trop_recent_passe_par_mise(self):
        self._programme("node", "echo 26")
        self._programme("mise", 'echo "mise $*"')
        fin = self._lancer()
        self.assertEqual(fin.returncode, 0, fin.stderr)
        self.assertEqual(fin.stdout.strip(), "mise exec node@22 -- temoin a b")

    def test_ni_node_ni_mise(self):
        fin = self._lancer()
        self.assertEqual(fin.returncode, 3)
        self.assertIn("Node 18", fin.stderr)


class TestConfPerformance(unittest.TestCase):
    def test_les_dockerfiles_sont_epingles_et_recoivent_leurs_arguments(self):
        for fiche in performance.OUTILS_CATEGORIE:
            for mode in fiche.modes:
                if mode.TYPE != "image_locale":
                    continue
                with self.subTest(cle=fiche.cle):
                    texte = (CONF / fiche.cle / "Dockerfile").read_text(
                        encoding="utf-8"
                    )
                    bases = re.findall(r"^FROM\s+(\S+)", texte, re.M)
                    self.assertTrue(bases)
                    for base in bases:
                        self.assertTrue(spec.image_epinglee(base), base)
                    for nom in mode.arguments_build:
                        self.assertRegex(texte, rf"(?m)^ARG {nom}$")
                    self.assertIn("apt-get install", texte)
                    self.assertIn("chromium", texte)
                    self.assertNotRegex(
                        texte, r"(?i)google-chrome|cache/puppeteer"
                    )

    def test_le_gabarit_ylt_ne_tire_jamais_son_image(self):
        texte = (CONF / "yellowlabtools" / et.GABARIT).read_text(
            encoding="utf-8"
        )
        self.assertIn(f"image: {performance.IMAGE_YLT}", texte)
        self.assertIn("pull_policy: never", texte)

    def test_le_deploiement_construit_l_image_de_la_fiche(self):
        """L'image du serveur est celle du mode « image construite ici » :
        le déploiement la construit par le moteur, avec ses arguments ; le
        gabarit ne porte aucun « build: »."""
        texte = (CONF / "yellowlabtools" / et.GABARIT).read_text(
            encoding="utf-8"
        )
        self.assertNotIn("build:", texte)
        mode = mo.mode_par_nom(performance.YELLOWLABTOOLS, "local-image")
        service = performance.YELLOWLABTOOLS.service
        self.assertIs(service.image_locale, mode)
        self.assertEqual(
            mo.image_service_locale(performance.YELLOWLABTOOLS),
            performance.IMAGE_YLT,
        )
        self.assertEqual(
            mo.images_service_a_tirer(performance.YELLOWLABTOOLS), []
        )
        self.assertEqual(
            set(mode.arguments_build),
            {"YLT_SERVEUR_DEPOT", "YLT_SERVEUR_COMMIT"},
        )
        self.assertIn("user: node", texte)
        self.assertIn('entrypoint: ["node", "bin/server.js"]', texte)
        self.assertIn(":8383", texte)

    def test_le_gabarit_lhci_garde_sa_base_en_volume(self):
        texte = (CONF / "lhci" / et.GABARIT).read_text(encoding="utf-8")
        self.assertIn(f"image: {performance.IMAGE_LHCI_SERVEUR}", texte)
        self.assertIn("- data:/data", texte)
        self.assertIn(":9001", texte)
        self.assertIn("/healthz", texte)

    @staticmethod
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

    def test_compose_config_lit_les_gabarits(self):
        cmd = self._compose()
        if cmd is None:
            self.skipTest("no compose command answers here")
        env = {k: v for k, v in os.environ.items() if k != "DOCKER_HOST"}
        for fiche in (performance.LHCI, performance.YELLOWLABTOOLS):
            service = fiche.service
            with (
                self.subTest(cle=fiche.cle),
                tempfile.TemporaryDirectory() as racine,
            ):
                dossier = et.chemin_prive(fiche.cle, racine)
                os.makedirs(dossier)
                shutil.copyfile(
                    et.chemin_gabarit(fiche.cle),
                    os.path.join(dossier, et.GABARIT),
                )
                valeurs = {service.bind: "127.0.0.1"}
                valeurs[service.port_web] = "40000"
                et.ecrire_env(os.path.join(dossier, et.ENV), valeurs)
                fin = subprocess.run(
                    cmd
                    + [
                        "-p",
                        "test_" + fiche.cle,
                        "-f",
                        os.path.join(dossier, et.GABARIT),
                        "config",
                    ],
                    capture_output=True,
                    text=True,
                    timeout=120,
                    env=env,
                    check=False,
                )
                self.assertEqual(fin.returncode, 0, fin.stderr)
                self.assertIn("127.0.0.1", fin.stdout)
                self.assertIn("40000", fin.stdout)


if __name__ == "__main__":
    unittest.main()
