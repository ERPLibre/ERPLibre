#!/usr/bin/env python3
# © 2026 TechnoLibre (http://www.technolibre.ca)
# License AGPL-3.0 or later (http://www.gnu.org/licenses/agpl)
"""Les fiches de la catégorie « Test de charge » : k6 et Locust.

Chaque crochet est appelé sur un Contexte construit par le moteur
(mo.contexte) dans un dossier temporaire, en mode local et en conteneur :
arguments exacts, plafonds réappliqués, scénario généré qui se lit (JSON des
options k6, `node --check` quand Node répond, ast.parse pour Locust),
résumés tirés de rapports d'exemple inventés, et le gabarit compose de
l'interface web de Locust (`compose config` quand un moteur répond).

Les cibles sont des noms et adresses réservés à la documentation et aux
essais (exemple.test, 192.0.2.0/24).
"""

import ast
import dataclasses
import json
import os
import re
import shutil
import subprocess
import tempfile
import textwrap
import unittest
from pathlib import Path

from script.todo import external_tools as et
from script.todo import external_tools_moteur as mo
from script.todo import external_tools_spec as spec
from script.todo.external_tools_specs import REGISTRE, charge

RACINE = Path(et.RACINE)
GABARIT = et.GABARIT
GABARIT_LOCUST = RACINE / "conf" / "external_tools" / "locust" / GABARIT
CIBLE = "https://exemple.test/"
NOM = "exemple.test_20260101-000000"


def _contexte(fiche, nom_mode, dossier, cible=CIBLE, options=None, **kw):
    """(ctx, montages) du mode `nom_mode`, les options plafonnées comme le
    fait le menu ; la souche vit dans `dossier`/reports/."""
    mode = mo.mode_par_nom(fiche, nom_mode)
    valeurs = spec.plafonner(fiche, {**spec.defauts(fiche), **(options or {})})
    souche = os.path.join(dossier, "reports", NOM)
    return mo.contexte(
        fiche, mode, cible, valeurs, souche, racine=dossier, **kw
    )


def _valeur(args, drapeau):
    """La valeur qui suit `drapeau` dans `args`."""
    return args[args.index(drapeau) + 1]


def _module(script):
    """(arbre, {nom: valeur}) du locustfile : ast.parse, puis les
    affectations de tête relues par literal_eval."""
    arbre = ast.parse(script)
    valeurs = {}
    for noeud in arbre.body:
        if isinstance(noeud, ast.Assign):
            valeurs[noeud.targets[0].id] = ast.literal_eval(noeud.value)
    return arbre, valeurs


def _options_k6(script):
    """L'objet `options` du scénario k6 généré, relu en JSON."""
    trouve = re.search(
        r"export const options = (\{.*?\});\n\nexport default",
        script,
        re.S,
    )
    return json.loads(trouve.group(1))


class TestFichesCharge(unittest.TestCase):
    def test_les_deux_fiches_sont_au_registre_et_valides(self):
        self.assertEqual(charge.OUTILS_CATEGORIE, [charge.K6, charge.LOCUST])
        for fiche in charge.OUTILS_CATEGORIE:
            with self.subTest(cle=fiche.cle):
                self.assertIs(REGISTRE[fiche.cle], fiche)
                self.assertEqual(spec.valider_outil(fiche), [])
                self.assertTrue(fiche.intrusif)
                self.assertEqual(fiche.cible, "url")
                self.assertEqual(fiche.categorie, "charge")

    def test_plafonds_prudents_et_durs(self):
        for fiche in charge.OUTILS_CATEGORIE:
            with self.subTest(cle=fiche.cle):
                questions = {q.variable: q for q in fiche.options}
                concurrence = questions.get("vus") or questions.get(
                    "utilisateurs"
                )
                self.assertEqual(concurrence.defaut, 10)
                self.assertEqual(concurrence.maximum, 200)
                self.assertEqual(questions["duree"].defaut, "30s")
                self.assertEqual(questions["duree"].maximum, "10m")
                self.assertEqual(questions["debit"].defaut, 0)
                self.assertEqual(questions["debit"].maximum, 500)
                plafonnees = spec.plafonner(
                    fiche,
                    {
                        concurrence.variable: 100000,
                        "duree": "2h",
                        "debit": 99999,
                    },
                )
                self.assertEqual(plafonnees[concurrence.variable], 200)
                self.assertEqual(plafonnees["duree"], "10m")
                self.assertEqual(plafonnees["debit"], 500)

    def test_modes_local_d_abord_puis_paquet_puis_conteneur(self):
        self.assertEqual(
            [m.nom for m in charge.K6.modes],
            ["binary", "package", "container"],
        )
        self.assertEqual(
            [m.nom for m in charge.LOCUST.modes],
            ["venv", "package", "container"],
        )

    def test_les_conteneurs_cli_partagent_le_reseau_de_l_hote(self):
        for fiche in charge.OUTILS_CATEGORIE:
            conteneur = mo.mode_par_nom(fiche, "container")
            with self.subTest(cle=fiche.cle):
                self.assertEqual(conteneur.options, ("--network=host",))
                self.assertTrue(spec.image_epinglee(conteneur.image))

    def test_le_binaire_k6_vise_l_archive_publiee(self):
        mode = mo.mode_par_nom(charge.K6, "binary")
        self.assertEqual(
            mo.url_binaire(mode, "amd64"),
            "https://github.com/grafana/k6/releases/download/v2.4.0/"
            "k6-v2.4.0-linux-amd64.tar.gz",
        )
        self.assertEqual(
            mo.membre_binaire(mode, "arm64"), "k6-v2.4.0-linux-arm64/k6"
        )
        self.assertEqual(set(mode.sha256), {"amd64", "arm64"})

    def test_les_paquets_ne_visent_que_les_depots_officiels(self):
        k6 = mo.mode_par_nom(charge.K6, "package")
        self.assertEqual(mo.paquets_mode(k6, "zypper"), (["k6"], []))
        for famille in ("apt-get", "dnf", "pacman"):
            self.assertIsNone(mo.paquets_mode(k6, famille))
        locust = mo.mode_par_nom(charge.LOCUST, "package")
        self.assertEqual(
            mo.paquets_mode(locust, "apt-get"), (["python3-locust"], [])
        )
        for famille in ("dnf", "pacman", "zypper"):
            self.assertIsNone(mo.paquets_mode(locust, famille))

    def test_les_versions_se_lisent(self):
        self.assertEqual(
            mo.lire_version(
                "k6 v2.4.0 (commit/0000000000, go1.26, linux/amd64)",
                charge.K6.version.motif,
            ),
            (2, 4, 0),
        )
        self.assertEqual(
            mo.lire_version(
                "locust 2.47.0 from /opt/venv/lib (Python 3.14.0)",
                charge.LOCUST.version.motif,
            ),
            (2, 47, 0),
        )


class TestCommun(unittest.TestCase):
    def test_secondes(self):
        self.assertEqual(charge.secondes("30s"), 30)
        self.assertEqual(charge.secondes("10m"), 600)
        self.assertEqual(charge.secondes("1500ms"), 2)
        self.assertEqual(charge.secondes("1h"), 3600)


class TestK6(unittest.TestCase):
    def setUp(self):
        self.dossier = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.dossier)

    def test_periode_du_tableau_de_bord(self):
        self.assertEqual(charge.k6_periode(5), 1)
        self.assertEqual(charge.k6_periode(60), 2)
        self.assertEqual(charge.k6_periode(600), 10)

    def test_scenario_boucle_fermee(self):
        forme = charge.k6_scenario(10, 30, 0)
        self.assertEqual(forme["executor"], "constant-vus")
        self.assertEqual(forme["vus"], 10)
        self.assertEqual(forme["duration"], "30s")
        self.assertEqual(forme["gracefulStop"], "5s")

    def test_scenario_debit_d_arrivee(self):
        forme = charge.k6_scenario(8, 60, 50)
        self.assertEqual(forme["executor"], "constant-arrival-rate")
        self.assertEqual(forme["rate"], 50)
        self.assertEqual(forme["timeUnit"], "1s")
        self.assertEqual(forme["maxVUs"], 8)
        self.assertEqual(forme["preAllocatedVUs"], 8)

    def test_fichiers_scenario_genere(self):
        ctx, _ = _contexte(
            charge.K6, "binary", self.dossier, options={"vus": 3}
        )
        fichiers = mo.fichiers_a_ecrire(charge.K6, ctx)
        chemin = os.path.join(self.dossier, "reports", NOM + ".scenario.js")
        self.assertEqual(list(fichiers), [chemin])
        script = fichiers[chemin]
        self.assertIn(f"const TARGET = {json.dumps(CIBLE)};", script)
        options = _options_k6(script)
        self.assertTrue(options["discardResponseBodies"])
        self.assertEqual(options["maxRedirects"], 0)
        self.assertEqual(
            options["scenarios"]["charge"], charge.k6_scenario(3, 30, 0)
        )
        self.assertIn("sleep(1);", script)

    def test_fichiers_debit_sans_pause(self):
        ctx, _ = _contexte(
            charge.K6, "binary", self.dossier, options={"debit": 20}
        )
        script = charge.K6.fichiers(ctx)["scenario.js"]
        self.assertEqual(
            _options_k6(script)["scenarios"]["charge"]["rate"], 20
        )
        self.assertNotIn("sleep(1);", script)

    def test_fichiers_cible_avec_guillemets_reste_une_chaine(self):
        cible = 'https://exemple.test/a?b="c"'
        script = charge.k6_script(cible, 1, 1, 0)
        self.assertIn(f"const TARGET = {json.dumps(cible)};", script)

    def test_le_script_genere_se_compile(self):
        node = shutil.which("node")
        if not node:
            self.skipTest("node absent")
        chemin = os.path.join(self.dossier, "scenario.mjs")
        with open(chemin, "w", encoding="utf-8") as fichier:
            fichier.write(charge.k6_script(CIBLE, 5, 30, 10))
        fin = subprocess.run(
            [node, "--check", chemin],
            capture_output=True,
            text=True,
            timeout=60,
            check=False,
        )
        self.assertEqual(fin.returncode, 0, fin.stderr)

    def test_arguments_locaux_du_scenario_genere(self):
        ctx, _ = _contexte(charge.K6, "binary", self.dossier)
        args, env = charge.K6.arguments(ctx)
        souche = os.path.join(self.dossier, "reports", NOM)
        self.assertEqual(args[:3], ["run", "--quiet", "--no-usage-report"])
        self.assertEqual(_valeur(args, "--summary-export"), souche + ".json")
        self.assertEqual(_valeur(args, "-e"), f"TARGET_URL={CIBLE}")
        self.assertEqual(args[-1], souche + ".scenario.js")
        # Le scénario généré porte sa forme : ni --vus ni --duration ; le
        # plafond --rps l'accompagne, une requête/s par utilisateur.
        for drapeau in ("--vus", "--duration"):
            self.assertNotIn(drapeau, args)
        self.assertEqual(_valeur(args, "--rps"), "10")
        self.assertEqual(
            env,
            {
                "K6_NO_USAGE_REPORT": "true",
                "K6_WEB_DASHBOARD": "true",
                "K6_WEB_DASHBOARD_PORT": "-1",
                "K6_WEB_DASHBOARD_PERIOD": "1s",
                "K6_WEB_DASHBOARD_EXPORT": souche + ".html",
            },
        )

    def test_arguments_debit_ajoute_rps(self):
        ctx, _ = _contexte(
            charge.K6, "binary", self.dossier, options={"debit": 40}
        )
        args, _ = charge.K6.arguments(ctx)
        self.assertEqual(_valeur(args, "--rps"), "40")

    def test_script_de_l_operateur_toujours_borne_par_rps(self):
        """Débit nul : --rps vaut la concurrence plafonnée, une requête par
        seconde et par utilisateur ; sinon le débit plafonné. Aucun
        lancement n'échappe au plafond, en local comme en conteneur."""
        scenario = os.path.join(self.dossier, "scenarios", "parcours.js")
        for nom_mode in ("binary", "container"):
            for vus, debit, attendu in (
                (2, 0, 2),
                (10, 0, 10),
                (5000, 0, 200),
                (2, 5, 5),
                (3, 99999, 500),
            ):
                with self.subTest(mode=nom_mode, vus=vus, debit=debit):
                    ctx, _ = _contexte(
                        charge.K6,
                        nom_mode,
                        self.dossier,
                        options={"vus": vus, "debit": debit},
                        scenario=scenario,
                    )
                    args, _ = charge.K6.arguments(ctx)
                    self.assertEqual(args.count("--rps"), 1)
                    self.assertEqual(_valeur(args, "--rps"), str(attendu))

    def test_arguments_conteneur_avec_script_de_l_operateur(self):
        scenario = os.path.join(self.dossier, "scenarios", "parcours.js")
        ctx, montages = _contexte(
            charge.K6,
            "container",
            self.dossier,
            options={"vus": 999, "duree": "3h", "debit": 7},
            scenario=scenario,
        )
        args, env = charge.K6.arguments(ctx)
        self.assertEqual(
            _valeur(args, "--summary-export"), f"/reports/{NOM}.json"
        )
        self.assertEqual(
            env["K6_WEB_DASHBOARD_EXPORT"], f"/reports/{NOM}.html"
        )
        self.assertEqual(env["K6_WEB_DASHBOARD_PERIOD"], "10s")
        # Les plafonds remplacent la forme de charge du script.
        self.assertEqual(_valeur(args, "--vus"), "200")
        self.assertEqual(_valeur(args, "--duration"), "600s")
        self.assertEqual(_valeur(args, "--rps"), "7")
        self.assertEqual(args[-1], "/scenarios/parcours.js")
        self.assertIn(
            (os.path.join(self.dossier, "scenarios"), "/scenarios", True),
            montages,
        )

    def test_commande_conteneur_sur_le_reseau_de_l_hote(self):
        ctx, montages = _contexte(charge.K6, "container", self.dossier)
        moteur = {"moteur": "podman", "sans_sudo": True}
        mode = mo.mode_par_nom(charge.K6, "container")
        cmd, env, cwd = mo.commande_lancement(
            charge.K6, mode, ctx, montages, moteur
        )
        self.assertIn("--network=host", cmd)
        self.assertLess(cmd.index("--network=host"), cmd.index(mode.image))
        self.assertIsNone(env)
        self.assertIsNone(cwd)

    def _ecrire(self, contenu):
        souche = os.path.join(self.dossier, NOM)
        with open(souche + ".json", "w", encoding="utf-8") as fichier:
            fichier.write(contenu)
        return souche

    def _apres(self, souche):
        ctx, _ = _contexte(charge.K6, "binary", self.dossier)
        ctx = dataclasses.replace(ctx, souche=souche)
        return charge.K6.apres(ctx, 0)

    def test_apres_lit_le_resume(self):
        resume = {
            "metrics": {
                "http_reqs": {"count": 150, "rate": 5.0123},
                "http_req_failed": {"passes": 3, "fails": 147, "value": 0.02},
                "http_req_duration": {"avg": 12.345, "p(95)": 40.5},
            }
        }
        souche = self._ecrire(json.dumps(resume))
        self.assertEqual(
            self._apres(souche),
            [
                "http_reqs = 150 (5.01/s)",
                "http_req_failed = 2 %",
                "http_req_duration avg = 12.35 ms, p(95) = 40.5 ms",
            ],
        )

    def test_apres_sans_rapport_ou_abime(self):
        self.assertEqual(self._apres(os.path.join(self.dossier, "absent")), [])
        self.assertEqual(self._apres(self._ecrire("{pas du json")), [])
        self.assertEqual(self._apres(self._ecrire('{"metrics": []}')), [])
        self.assertEqual(self._apres(self._ecrire("[1, 2]")), [])

    def test_resume_valeurs_manquantes(self):
        lignes = charge.k6_resume(
            {"metrics": {"http_req_duration": {"avg": "x"}}}
        )
        self.assertEqual(
            lignes, ["http_req_duration avg = ? ms, p(95) = ? ms"]
        )


class TestLocust(unittest.TestCase):
    def setUp(self):
        self.dossier = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.dossier)

    def test_hote_et_chemin(self):
        self.assertEqual(
            charge.locust_hote_chemin("https://exemple.test:8443/a/b?x=1"),
            ("https://exemple.test:8443", "/a/b?x=1"),
        )
        self.assertEqual(
            charge.locust_hote_chemin("http://192.0.2.10"),
            ("http://192.0.2.10", "/"),
        )

    def test_debit_par_utilisateur_et_montee(self):
        self.assertEqual(charge.locust_debit_utilisateur(10, 0), 1.0)
        self.assertEqual(charge.locust_debit_utilisateur(10, 50), 5.0)
        # Débit sous la concurrence : deux utilisateurs à une requête/s.
        self.assertEqual(charge.locust_utilisateurs(4, 2), 2)
        self.assertEqual(charge.locust_debit_utilisateur(4, 2), 1.0)
        self.assertEqual(charge.locust_utilisateurs(40, 0), 40)
        self.assertEqual(charge.locust_montee(1), 1)
        self.assertEqual(charge.locust_montee(10), 2)
        self.assertEqual(charge.locust_montee(200), 40)

    def test_fichiers_locustfile_genere(self):
        cible = "https://exemple.test/page?q=1"
        ctx, _ = _contexte(
            charge.LOCUST,
            "venv",
            self.dossier,
            cible=cible,
            options={"utilisateurs": 4, "debit": 8},
        )
        fichiers = mo.fichiers_a_ecrire(charge.LOCUST, ctx)
        chemin = os.path.join(self.dossier, "reports", NOM + ".locustfile.py")
        self.assertEqual(list(fichiers), [chemin])
        arbre, valeurs = _module(fichiers[chemin])
        self.assertEqual(valeurs["TARGET_PATH"], "/page?q=1")
        self.assertEqual(valeurs["RATE_PER_USER"], 2.0)
        classes = [n.name for n in arbre.body if isinstance(n, ast.ClassDef)]
        self.assertEqual(classes, ["Target"])

    def test_le_debit_reste_un_plafond_des_la_montee(self):
        """Chaque utilisateur démarré lance une requête dès son démarrage :
        les démarrés ne dépassent pas le débit, et leur rythme cumulé non
        plus ; débit nul, une requête/s par utilisateur."""
        for utilisateurs in (1, 2, 3, 7, 10, 40, 199, 200):
            for debit in (0, 1, 2, 3, 7, 10, 41, 199, 200, 500):
                with self.subTest(utilisateurs=utilisateurs, debit=debit):
                    demarres = charge.locust_utilisateurs(utilisateurs, debit)
                    rythme = charge.locust_debit_utilisateur(
                        utilisateurs, debit
                    )
                    self.assertGreaterEqual(demarres, 1)
                    self.assertLessEqual(demarres, utilisateurs)
                    if debit:
                        self.assertLessEqual(demarres, debit)
                        self.assertGreaterEqual(rythme, 1.0)
                        self.assertLessEqual(
                            demarres * rythme, debit * (1 + 1e-9)
                        )
                    else:
                        self.assertEqual(demarres, utilisateurs)
                        self.assertEqual(rythme, 1.0)

    def test_arguments_debit_sous_la_concurrence(self):
        ctx, _ = _contexte(
            charge.LOCUST,
            "venv",
            self.dossier,
            options={"utilisateurs": 40, "debit": 2},
        )
        args, _ = charge.LOCUST.arguments(ctx)
        self.assertEqual(_valeur(args, "-u"), "2")
        self.assertEqual(_valeur(args, "-r"), "1")
        fichiers = mo.fichiers_a_ecrire(charge.LOCUST, ctx)
        (script,) = fichiers.values()
        _, valeurs = _module(script)
        self.assertEqual(valeurs["RATE_PER_USER"], 1.0)

    def test_locustfile_de_l_operateur_garde_sa_concurrence(self):
        """Le débit ne s'applique pas à un locustfile de l'opérateur : -u
        reste la concurrence plafonnée, et la question le dit."""
        scenario = os.path.join(self.dossier, "scenarios", "parcours.py")
        ctx, _ = _contexte(
            charge.LOCUST,
            "venv",
            self.dossier,
            options={"utilisateurs": 40, "debit": 2},
            scenario=scenario,
        )
        args, _ = charge.LOCUST.arguments(ctx)
        self.assertEqual(_valeur(args, "-u"), "40")
        question = {q.variable: q for q in charge.LOCUST.options}["debit"]
        self.assertIn("generated scenario only", question.texte.en)
        self.assertIn("scénario généré seulement", question.texte.fr)
        self.assertIn("no cap bounds", charge.LOCUST.note.en)
        self.assertIn("--rps", charge.K6.note.en)

    def test_fichiers_chemin_avec_apostrophes(self):
        _, valeurs = _module(charge.locust_script("/a'b\"c", 1))
        self.assertEqual(valeurs["TARGET_PATH"], "/a'b\"c")

    def test_arguments_locaux(self):
        ctx, _ = _contexte(
            charge.LOCUST,
            "venv",
            self.dossier,
            cible="https://exemple.test/page",
        )
        args, env = charge.LOCUST.arguments(ctx)
        souche = os.path.join(self.dossier, "reports", NOM)
        self.assertEqual(_valeur(args, "-f"), souche + ".locustfile.py")
        self.assertIn("--headless", args)
        self.assertIn("--only-summary", args)
        self.assertEqual(_valeur(args, "-H"), "https://exemple.test")
        self.assertEqual(_valeur(args, "-u"), "10")
        self.assertEqual(_valeur(args, "-r"), "2")
        self.assertEqual(_valeur(args, "-t"), "30s")
        self.assertEqual(_valeur(args, "--stop-timeout"), "5")
        self.assertEqual(_valeur(args, "--exit-code-on-error"), "0")
        self.assertEqual(_valeur(args, "--csv"), souche + ".locust")
        self.assertEqual(_valeur(args, "--html"), souche + ".html")
        self.assertEqual(_valeur(args, "--json-file"), souche)
        self.assertEqual(
            env,
            {
                "TARGET_URL": "https://exemple.test/page",
                "PYTHONDONTWRITEBYTECODE": "1",
            },
        )

    def test_arguments_conteneur_plafonnes_avec_script_de_l_operateur(self):
        scenario = os.path.join(self.dossier, "scenarios", "parcours.py")
        ctx, montages = _contexte(
            charge.LOCUST,
            "container",
            self.dossier,
            options={"utilisateurs": 5000, "duree": "1h"},
            scenario=scenario,
        )
        args, _ = charge.LOCUST.arguments(ctx)
        self.assertEqual(_valeur(args, "-f"), "/scenarios/parcours.py")
        self.assertEqual(_valeur(args, "-u"), "200")
        self.assertEqual(_valeur(args, "-r"), "40")
        self.assertEqual(_valeur(args, "-t"), "600s")
        self.assertEqual(_valeur(args, "--csv"), f"/reports/{NOM}.locust")
        self.assertEqual(_valeur(args, "--json-file"), f"/reports/{NOM}")
        self.assertIn(
            (os.path.join(self.dossier, "reports"), "/reports"), montages
        )

    def _apres(self, contenu):
        souche = os.path.join(self.dossier, NOM)
        if contenu is not None:
            with open(
                souche + ".locust_stats.csv", "w", encoding="utf-8"
            ) as fichier:
                fichier.write(contenu)
        ctx, _ = _contexte(charge.LOCUST, "venv", self.dossier)
        ctx = dataclasses.replace(ctx, souche=souche)
        return charge.LOCUST.apres(ctx, 0)

    def test_apres_lit_la_ligne_agregee(self):
        contenu = (
            "Type,Name,Request Count,Failure Count,Median Response Time,"
            "Average Response Time,Min Response Time,Max Response Time,"
            "Average Content Size,Requests/s,Failures/s,50%,66%,75%,80%,"
            "90%,95%,98%,99%,99.9%,99.99%,100%\n"
            "GET,/,20,1,2,1.9612,1,4,29.0,5.7123,0.0,2,2,2,3,3,3,4,4,4,4,4\n"
            ",Aggregated,20,1,2,1.9612,1,4,29.0,5.7123,0.0,2,2,2,3,3,3,4,4,"
            "4,4,4\n"
        )
        self.assertEqual(
            self._apres(contenu),
            [
                "Request Count = 20, Failure Count = 1, Requests/s = 5.71/s,"
                " Average Response Time = 1.96 ms, 95% = 3 ms"
            ],
        )

    def test_apres_sans_rapport_ou_abime(self):
        self.assertEqual(self._apres(None), [])
        self.assertEqual(self._apres(""), [])
        self.assertEqual(self._apres("Name,Request Count\nGET,abc\n"), [])
        self.assertEqual(self._apres("Name,95%\nAggregated,N/A\n"), [])
        self.assertEqual(self._apres('"\0\n,,,\n'), [])


class TestServiceLocust(unittest.TestCase):
    def test_service(self):
        service = charge.LOCUST.service
        self.assertEqual(service.projet, "erplibre_locust")
        self.assertEqual(service.images, (charge.IMAGE_LOCUST,))
        self.assertEqual(
            spec.ports_defaut(charge.LOCUST), [("LOCUST_PORT", 4710)]
        )
        debut, fin = spec.PLAGES_PORTS["charge"]
        self.assertTrue(debut <= 4710 <= fin)
        self.assertTrue(service.exposition_confirmee)
        self.assertIsNone(service.secrets or None)
        self.assertIsNone(service.env)

    def test_l_indice_de_demarrage_n_est_pas_un_compte(self):
        """L'interface n'a aucun compte : ce qu'elle lance et son réseau
        se disent par indice_demarrage, sans Admin."""
        service = charge.LOCUST.service
        self.assertIsNone(service.admin)
        self.assertIn("without the guard", service.indice_demarrage.en)
        self.assertIn("sans la garde", service.indice_demarrage.fr)
        self.assertTrue(charge.LOCUST.intrusif)

    def test_k6_dit_un_seuil_franchi_comme_un_constat(self):
        self.assertEqual(charge.K6.codes_constat, (99,))
        self.assertEqual(charge.LOCUST.codes_constat, ())

    def test_gabarit_publie_le_port_de_l_interface(self):
        """Un port publié depuis le réseau compose vaut pour tous les
        moteurs ; le réseau de l'hôte, sous Docker sans privilège ou dans
        une machine virtuelle, n'est pas celui de cette machine."""
        texte = GABARIT_LOCUST.read_text(encoding="utf-8")
        self.assertIn(f"image: {charge.IMAGE_LOCUST}", texte)
        self.assertIn(
            '- "${LOCUST_BIND:-127.0.0.1}:${LOCUST_PORT:-4710}:8089"', texte
        )
        self.assertNotIn("network_mode", texte)
        self.assertNotIn("--master", texte)

    def test_gabarit_porte_le_scenario_web(self):
        texte = GABARIT_LOCUST.read_text(encoding="utf-8")
        bloc = textwrap.indent(
            charge.SCENARIO_WEB_LOCUST, "      ", lambda ligne: ligne.strip()
        )
        self.assertIn(bloc, texte)
        _, valeurs = _module(charge.SCENARIO_WEB_LOCUST)
        self.assertEqual(valeurs["TARGET_PATH"], "")
        self.assertEqual(valeurs["RATE_PER_USER"], 1.0)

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

    def test_compose_config_lit_le_gabarit(self):
        cmd = self._compose()
        if cmd is None:
            self.skipTest("no compose command answers here")
        env = {k: v for k, v in os.environ.items() if k != "DOCKER_HOST"}
        for variable in ("LOCUST_BIND", "LOCUST_PORT"):
            env.pop(variable, None)
        with tempfile.TemporaryDirectory() as dossier:
            shutil.copyfile(GABARIT_LOCUST, os.path.join(dossier, GABARIT))
            et.ecrire_env(
                os.path.join(dossier, et.ENV),
                {"LOCUST_BIND": "192.0.2.10", "LOCUST_PORT": "40010"},
            )
            fin = subprocess.run(
                cmd
                + ["-p", "test_locust", "-f", os.path.join(dossier, GABARIT)]
                + ["config"],
                capture_output=True,
                text=True,
                timeout=120,
                env=env,
                check=False,
            )
        self.assertEqual(fin.returncode, 0, fin.stderr)
        self.assertIn("host_ip: 192.0.2.10", fin.stdout)
        self.assertIn('published: "40010"', fin.stdout)
        self.assertIn("target: 8089", fin.stdout)
        self.assertNotIn("network_mode", fin.stdout)


if __name__ == "__main__":
    unittest.main()
