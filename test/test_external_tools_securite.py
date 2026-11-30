#!/usr/bin/env python3
# © 2026 TechnoLibre (http://www.technolibre.ca)
# License AGPL-3.0 or later (http://www.gnu.org/licenses/agpl)
"""Les fiches de la catégorie « Sécurité active » : ZAP, Wapiti, Nuclei.

Chaque crochet est appelé sur un Contexte construit par le moteur
(mo.contexte) dans un dossier temporaire, en mode local et en conteneur :
arguments exacts, plafonds réappliqués, ce que chaque outil s'interdit
(serveur de mises à jour de ZAP, point de rappel tiers et modules exclus de
Wapiti, interactsh et modèles dos/fuzz de Nuclei), plan d'automatisation
généré qui se relit, étapes d'installation du venv de Wapiti selon ce que
la machine offre, et résumés tirés de rapports d'exemple inventés.

Les cibles sont des noms réservés aux essais (exemple.test).
"""

import json
import os
import re
import tempfile
import unittest
from pathlib import Path

from script.todo import external_tools as et
from script.todo import external_tools_moteur as mo
from script.todo import external_tools_spec as spec
from script.todo.external_tools_specs import REGISTRE, securite

RACINE = Path(et.RACINE)
DOCKERFILE_WAPITI = (
    RACINE / "conf" / "external_tools" / "wapiti" / "Dockerfile"
)
CIBLE = "https://exemple.test/"
NOM = "exemple.test_20260101-000000"
PODMAN = {"moteur": "podman", "sans_sudo": True}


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


def _ecrire(chemin, contenu):
    os.makedirs(os.path.dirname(chemin), exist_ok=True)
    with open(chemin, "w", encoding="utf-8") as fichier:
        fichier.write(contenu)


class TestFichesSecurite(unittest.TestCase):
    def test_les_trois_fiches_sont_au_registre_et_valides(self):
        self.assertEqual(
            securite.OUTILS_CATEGORIE,
            [securite.ZAP, securite.WAPITI, securite.NUCLEI],
        )
        for fiche in securite.OUTILS_CATEGORIE:
            with self.subTest(cle=fiche.cle):
                self.assertIs(REGISTRE[fiche.cle], fiche)
                self.assertEqual(spec.valider_outil(fiche), [])
                self.assertTrue(fiche.intrusif)
                self.assertEqual(fiche.cible, "url")
                self.assertEqual(fiche.genre, "cli")
                self.assertIsNone(fiche.menu)

    def test_les_noms_de_mode_restent_stables(self):
        """state.json retient ces noms : ils ne changent plus."""
        noms = {
            f.cle: tuple(m.nom for m in f.modes)
            for f in securite.OUTILS_CATEGORIE
        }
        self.assertEqual(
            noms,
            {
                "zap": ("container", "package"),
                "wapiti": ("venv", "package", "local-image"),
                "nuclei": ("binary", "package", "container"),
            },
        )

    def test_l_image_de_zap_est_la_stable_datee(self):
        self.assertRegex(
            securite.IMAGE_ZAP, r"^ghcr\.io/zaproxy/zaproxy:\d{8}-stable$"
        )
        self.assertTrue(spec.image_epinglee(securite.IMAGE_ZAP))
        self.assertNotIn("weekly", securite.IMAGE_ZAP)

    def test_chaque_paquet_vise_une_seule_famille(self):
        attendus = {"zap": "pacman", "wapiti": "apt-get", "nuclei": "dnf"}
        for fiche in securite.OUTILS_CATEGORIE:
            paquet = mo.mode_par_nom(fiche, "package")
            familles = {
                f for f, v in paquet.par_famille.items() if v is not None
            }
            with self.subTest(cle=fiche.cle):
                self.assertEqual(familles, {attendus[fiche.cle]})
                self.assertEqual(
                    set(paquet.par_famille), set(securite.FAMILLES)
                )
                for famille in securite.FAMILLES:
                    if famille != attendus[fiche.cle]:
                        self.assertIsNone(mo.paquets_mode(paquet, famille))


class TestZap(unittest.TestCase):
    fiche = securite.ZAP

    def test_passive_en_conteneur_lance_zap_baseline(self):
        with tempfile.TemporaryDirectory() as dossier:
            ctx, montages = _contexte(self.fiche, "container", dossier)
            args, env = self.fiche.arguments(ctx)
        self.assertEqual(args[0], "zap-baseline.py")
        self.assertEqual(_valeur(args, "-t"), CIBLE)
        self.assertEqual(_valeur(args, "-m"), "1")
        # Les rapports se nomment relativement à /zap/wrk.
        self.assertEqual(_valeur(args, "-r"), NOM + ".html")
        self.assertEqual(_valeur(args, "-J"), NOM + ".json")
        self.assertEqual(_valeur(args, "-w"), NOM + ".md")
        self.assertIn("-I", args)
        self.assertEqual(_valeur(args, "-z"), "-silent -dir /tmp/zap")
        self.assertEqual(montages[0][1], "/zap/wrk")
        self.assertEqual(env["ZAP_RAPPORTS"], "/zap/wrk")
        self.assertEqual(env["ZAP_SOUCHE"], NOM)
        self.assertEqual(env["ZAP_CIBLE"], CIBLE)

    def test_active_en_conteneur_plafonne_l_attaque(self):
        with tempfile.TemporaryDirectory() as dossier:
            ctx, _ = _contexte(
                self.fiche,
                "container",
                dossier,
                options={
                    "analyse": "active",
                    "attaque": 999,
                    "exploration": 99,
                },
            )
            args, _ = self.fiche.arguments(ctx)
        self.assertEqual(args[0], "zap-full-scan.py")
        self.assertEqual(_valeur(args, "-m"), "10")
        options_zap = _valeur(args, "-z").split()
        self.assertEqual(options_zap[:3], ["-silent", "-dir", "/tmp/zap"])
        self.assertIn("scanner.maxScanDurationInMins=60", options_zap)
        self.assertIn("scanner.threadPerHost=2", options_zap)

    def test_la_commande_du_conteneur_travaille_dans_tmp(self):
        """zap.out s'écrit dans le répertoire courant : /tmp, inscriptible
        par tout compte ; aucun port n'est publié, aucun réseau de l'hôte."""
        mode = mo.mode_par_nom(self.fiche, "container")
        with tempfile.TemporaryDirectory() as dossier:
            ctx, montages = _contexte(self.fiche, "container", dossier)
            cmd, _, _ = mo.commande_lancement(
                self.fiche, mode, ctx, montages, PODMAN, racine=dossier
            )
        self.assertIn("--workdir=/tmp", cmd)
        self.assertIn(securite.IMAGE_ZAP, cmd)
        self.assertNotIn("-p", cmd)
        self.assertFalse(any("network" in a for a in cmd))
        self.assertFalse(any("webswing" in a.lower() for a in cmd))

    def test_une_cible_en_boucle_locale_ne_met_jamais_zap_sur_l_hote(self):
        """Le scan actif ouvre l'API de ZAP sans clé sur 0.0.0.0 : le
        réseau de l'hôte ne se propose pas, et la commande le refuse même
        demandé ; Wapiti et Nuclei, qui n'écoutent rien, le reçoivent."""
        from unittest import mock

        from script.todo.todo import TODO

        todo = TODO.__new__(TODO)
        todo.execute = mock.Mock()
        mode = mo.mode_par_nom(self.fiche, "container")
        self.assertFalse(mode.reseau_hote)
        with (
            mock.patch("sys.platform", "linux"),
            mock.patch("sys.stdout"),
            mock.patch.object(TODO, "_ext_oui", return_value=True) as oui,
        ):
            reseau = todo._ext_reseau_boucle(
                self.fiche, mode, PODMAN, "http://127.0.0.1:8069/"
            )
        self.assertEqual(reseau, ())
        self.assertNotIn("--network=host", oui.call_args.args[0])
        with tempfile.TemporaryDirectory() as dossier:
            ctx, montages = _contexte(self.fiche, "container", dossier)
            with self.assertRaises(ValueError):
                mo.commande_lancement(
                    self.fiche,
                    mode,
                    ctx,
                    montages,
                    PODMAN,
                    racine=dossier,
                    options=(mo.OPTION_RESEAU_HOTE,),
                )
        for cle in ("wapiti", "nuclei"):
            for conteneur in REGISTRE[cle].modes:
                if mo.en_conteneur(conteneur):
                    self.assertTrue(conteneur.reseau_hote, cle)

    def test_le_conteneur_keep_id_pose_home_sur_tmp(self):
        """Sous --userns=keep-id, le compte de l'hôte garde son uid : le
        HOME de l'image (/home/zap, à l'uid 1000) ne lui est pas
        inscriptible, et zap-baseline.py y écrit son plan. La commande
        porte donc HOME=/tmp, pour le script empaqueté comme pour
        « -autorun » d'un plan de l'opérateur."""
        mode = mo.mode_par_nom(self.fiche, "container")
        with tempfile.TemporaryDirectory() as dossier:
            plan = os.path.join(dossier, "scenarios", "mon_plan.yaml")
            commandes = []
            for scenario in (None, plan):
                ctx, montages = _contexte(
                    self.fiche, "container", dossier, scenario=scenario
                )
                cmd, _, _ = mo.commande_lancement(
                    self.fiche, mode, ctx, montages, PODMAN, racine=dossier
                )
                commandes.append(cmd)
        for cmd in commandes:
            self.assertIn("--userns=keep-id", cmd)
            self.assertIn("HOME=/tmp", cmd)
            self.assertEqual(cmd[cmd.index("HOME=/tmp") - 1], "-e")
            self.assertLess(
                cmd.index("HOME=/tmp"), cmd.index(securite.IMAGE_ZAP)
            )
        self.assertIn("zap-baseline.py", commandes[0])
        self.assertIn("-autorun", commandes[1])

    def test_le_paquet_garde_home_dans_le_dossier_prive(self):
        with tempfile.TemporaryDirectory() as dossier:
            ctx, _ = _contexte(self.fiche, "package", dossier)
            _, env = self.fiche.arguments(ctx)
            prive = et.chemin_prive("zap", dossier)
        self.assertEqual(env["HOME"], os.path.join(prive, "home"))

    def test_le_conteneur_n_ecrit_aucun_plan(self):
        with tempfile.TemporaryDirectory() as dossier:
            ctx, _ = _contexte(self.fiche, "container", dossier)
            self.assertEqual(mo.fichiers_a_ecrire(self.fiche, ctx), {})

    def test_le_paquet_lance_le_plan_genere(self):
        with tempfile.TemporaryDirectory() as dossier:
            ctx, _ = _contexte(self.fiche, "package", dossier)
            args, env = self.fiche.arguments(ctx)
            ecrits = mo.fichiers_a_ecrire(self.fiche, ctx)
            prive = et.chemin_prive("zap", dossier)
            rapports = os.path.join(dossier, "reports")
        plan = ctx.fichier("plan.yaml")
        self.assertEqual(
            args,
            [
                "-cmd",
                "-silent",
                "-dir",
                os.path.join(prive, "home"),
                "-autorun",
                plan,
            ],
        )
        self.assertEqual(list(ecrits), [plan])
        self.assertEqual(env["ZAP_RAPPORTS"], rapports)

    def _plan(self, options=None):
        with tempfile.TemporaryDirectory() as dossier:
            ctx, _ = _contexte(self.fiche, "package", dossier, options=options)
            ecrits = mo.fichiers_a_ecrire(self.fiche, ctx)
            rapports = os.path.join(dossier, "reports")
        return json.loads(next(iter(ecrits.values()))), rapports

    def test_le_plan_passif_explore_puis_attend_les_regles_passives(self):
        plan, rapports = self._plan()
        types = [tache["type"] for tache in plan["jobs"]]
        self.assertEqual(
            types, ["spider", "passiveScan-wait", "report", "report"]
        )
        self.assertEqual(plan["env"]["contexts"][0]["urls"], [CIBLE])
        self.assertEqual(plan["jobs"][0]["parameters"]["maxDuration"], 1)
        rapports_plan = [t["parameters"] for t in plan["jobs"][-2:]]
        self.assertEqual(
            [(r["template"], r["reportFile"]) for r in rapports_plan],
            [
                ("traditional-html", NOM + ".html"),
                ("traditional-json", NOM + ".json"),
            ],
        )
        self.assertTrue(all(r["reportDir"] == rapports for r in rapports_plan))

    def test_le_plan_actif_porte_l_analyse_plafonnee(self):
        plan, _ = self._plan({"analyse": "active", "attaque": 500})
        actif = [t for t in plan["jobs"] if t["type"] == "activeScan"]
        self.assertEqual(len(actif), 1)
        self.assertEqual(actif[0]["parameters"]["maxScanDurationInMins"], 60)
        types = [tache["type"] for tache in plan["jobs"]]
        self.assertLess(
            types.index("activeScan"), types.index("passiveScan-wait")
        )

    def test_le_plan_se_relit_en_yaml(self):
        try:
            import yaml
        except ImportError:
            self.skipTest("PyYAML absent")
        with tempfile.TemporaryDirectory() as dossier:
            ctx, _ = _contexte(self.fiche, "package", dossier)
            texte = next(iter(mo.fichiers_a_ecrire(self.fiche, ctx).values()))
        self.assertEqual(yaml.safe_load(texte), json.loads(texte))

    def test_un_plan_de_l_operateur_passe_par_autorun(self):
        with tempfile.TemporaryDirectory() as dossier:
            scenarios = os.path.join(dossier, "scenarios")
            plan = os.path.join(scenarios, "mon_plan.yaml")
            ctx, montages = _contexte(
                self.fiche, "container", dossier, scenario=plan
            )
            args, env = self.fiche.arguments(ctx)
            local, _ = _contexte(self.fiche, "package", dossier, scenario=plan)
            args_local, _ = self.fiche.arguments(local)
        self.assertEqual(
            args,
            [
                "zap.sh",
                "-cmd",
                "-silent",
                "-dir",
                "/tmp/zap",
                "-autorun",
                "/scenarios/mon_plan.yaml",
            ],
        )
        self.assertIn((scenarios, "/scenarios", True), montages)
        self.assertEqual(args_local[-1], plan)
        self.assertEqual(env["ZAP_SOUCHE"], NOM)

    def test_apres_compte_les_alertes_par_risque(self):
        rapport = {
            "site": [
                {
                    "@name": CIBLE,
                    "alerts": [
                        {"alert": "A", "riskcode": "3"},
                        {"alert": "B", "riskcode": "2"},
                        {"alert": "C", "riskcode": "2"},
                        {"alert": "D", "riskcode": "0"},
                    ],
                },
                {"@name": "https://autre.exemple.test", "alerts": []},
            ]
        }
        with tempfile.TemporaryDirectory() as dossier:
            ctx, _ = _contexte(self.fiche, "container", dossier)
            self.assertEqual(self.fiche.apres(ctx, 0), [])
            _ecrire(ctx.souche + ".json", json.dumps(rapport))
            lignes = self.fiche.apres(ctx, 0)
            _ecrire(ctx.souche + ".json", "{abîmé")
            abime = self.fiche.apres(ctx, 0)
            _ecrire(ctx.souche + ".json", json.dumps({"site": [3]}))
            etrange = self.fiche.apres(ctx, 0)
        self.assertEqual(
            lignes, ["ZAP — High: 1, Medium: 2, Low: 0, Informational: 1"]
        )
        self.assertEqual(abime, [])
        self.assertEqual(etrange, [])


class TestWapitiInstallation(unittest.TestCase):
    """Le mode venv de Wapiti : les bornes de Python, appliquées par le
    moteur au Python du PATH, à uv et à mise."""

    mode = securite.WAPITI.modes[0]

    def test_le_mode_venv_borne_python(self):
        self.assertEqual(self.mode.TYPE, "venv")
        self.assertEqual(self.mode.nom, "venv")
        self.assertEqual(self.mode.exigences, ("wapiti3==3.3.5",))
        self.assertEqual(self.mode.python_min, (3, 12))
        self.assertEqual(self.mode.python_max, (3, 15))

    def test_uv_l_emporte_avec_la_plage_de_python(self):
        vus = [((3, 14, 0), "/usr/bin/python3.14")]
        choix = mo.choix_python(self.mode, vus, "/usr/bin/uv", "/u/mise")
        self.assertEqual(choix, ("uv", "/usr/bin/uv"))
        with tempfile.TemporaryDirectory() as dossier:
            etapes = mo.commandes_venv("wapiti", self.mode, *choix, dossier)
            venv = mo.dossier_mode("wapiti", self.mode, dossier)
        self.assertEqual(
            etapes[0],
            ["/usr/bin/uv", "venv", "--allow-existing", "--python"]
            + [">=3.12,<3.15", venv],
        )
        self.assertEqual(etapes[1][-1], "wapiti3==3.3.5")

    def test_un_python_de_la_plage_du_path_sinon(self):
        vus = [
            ((3, 15, 0), "/usr/bin/python3.15"),
            ((3, 13, 1), "/usr/bin/python3.13"),
            ((3, 12, 4), "/usr/bin/python3.12"),
        ]
        self.assertEqual(
            mo.choix_python(self.mode, vus, None, "/u/mise"),
            ("python", "/usr/bin/python3.13"),
        )

    def test_python3_15_ne_suffit_pas_et_mise_prend_le_relais(self):
        vus = [((3, 15, 0), "/usr/bin/python3.15")]
        choix = mo.choix_python(self.mode, vus, None, "/usr/bin/mise")
        self.assertEqual(choix, ("mise", "/usr/bin/mise"))
        with tempfile.TemporaryDirectory() as dossier:
            etapes = mo.commandes_venv("wapiti", self.mode, *choix, dossier)
            venv = mo.dossier_mode("wapiti", self.mode, dossier)
        self.assertEqual(
            etapes[0],
            ["/usr/bin/mise", "exec", "python@3.12", "--", "python3", "-m"]
            + ["venv", venv],
        )

    def test_rien_ne_s_installe_sans_python_de_la_plage(self):
        vus = [((3, 11, 2), "/usr/bin/python3")]
        self.assertEqual(mo.choix_python(self.mode, vus), (None, (3, 11, 2)))

    def test_l_executable_est_celui_du_venv(self):
        with tempfile.TemporaryDirectory() as dossier:
            self.assertIsNone(mo.executable("wapiti", self.mode, dossier))
            chemin = os.path.join(
                mo.dossier_mode("wapiti", self.mode, dossier), "bin", "wapiti"
            )
            _ecrire(chemin, "")
            self.assertEqual(
                mo.executable("wapiti", self.mode, dossier), chemin
            )

    def test_l_image_locale_recoit_la_version_de_la_fiche(self):
        mode = mo.mode_par_nom(securite.WAPITI, "local-image")
        self.assertEqual(
            mode.arguments_build, {"WAPITI_VERSION": securite.WAPITI_VERSION}
        )
        texte = DOCKERFILE_WAPITI.read_text(encoding="utf-8")
        self.assertIn("ARG WAPITI_VERSION\n", texte)
        self.assertIn('"wapiti3==${WAPITI_VERSION}"', texte)
        self.assertIn('ENTRYPOINT ["wapiti"]', texte)
        base = re.search(r"^FROM\s+\S+:(\d+)\.(\d+)\.", texte, re.M)
        self.assertTrue((3, 12) <= tuple(map(int, base.groups())) < (3, 15))


class TestWapitiAnalyse(unittest.TestCase):
    fiche = securite.WAPITI

    def _args(self, nom_mode="venv", options=None):
        with tempfile.TemporaryDirectory() as dossier:
            ctx, _ = _contexte(self.fiche, nom_mode, dossier, options=options)
            args, env = self.fiche.arguments(ctx)
            prive = et.chemin_prive("wapiti", dossier)
        return args, env, ctx, prive

    def test_le_defaut_est_le_preset_passif_sans_modules_exclus(self):
        args, env, ctx, prive = self._args()
        self.assertEqual(_valeur(args, "-u"), CIBLE)
        self.assertEqual(
            _valeur(args, "-m"), "passive,-ssrf,-xxe,-log4shell,-nikto"
        )
        self.assertEqual(_valeur(args, "-S"), "polite")
        self.assertEqual(_valeur(args, "--tasks"), "4")
        self.assertEqual(_valeur(args, "--max-scan-time"), "600")
        self.assertIn("--flush-session", args)
        self.assertIn("--no-bugreport", args)
        # Le rapport HTML est un dossier : la souche elle-même.
        self.assertEqual(_valeur(args, "-f"), "html")
        self.assertEqual(_valeur(args, "-o"), ctx.sortie(""))
        self.assertEqual(env, {"HOME": os.path.join(prive, "home")})

    def test_aucun_rappel_vers_un_serveur_tiers(self):
        args, _, _, _ = self._args(options={"modules": "common"})
        self.assertEqual(
            _valeur(args, "--endpoint"), "http://wapiti-endpoint.invalid/"
        )
        self.assertEqual(
            _valeur(args, "--dns-endpoint"), "wapiti-endpoint.invalid"
        )
        modules = _valeur(args, "-m").split(",")
        self.assertEqual(modules[0], "common")
        for exclu in ("ssrf", "xxe", "log4shell", "nikto"):
            self.assertIn(f"-{exclu}", modules)
            self.assertNotIn(exclu, modules)
        self.assertFalse(any("wapiti3.ovh" in a for a in args))
        self.assertNotIn("--update", args)

    def test_les_plafonds_s_appliquent(self):
        args, _, _, _ = self._args(
            options={"taches": 500, "duree": "5h", "force": "insane"}
        )
        self.assertEqual(_valeur(args, "--tasks"), "16")
        self.assertEqual(_valeur(args, "--max-scan-time"), "3600")
        self.assertEqual(_valeur(args, "-S"), "polite")
        self.assertNotIn("aggressive", securite.WAPITI_FORCES)
        self.assertNotIn("insane", securite.WAPITI_FORCES)

    def test_le_json_et_le_conteneur(self):
        args, env, ctx, _ = self._args(
            "local-image", options={"format": "json"}
        )
        self.assertEqual(_valeur(args, "-f"), "json")
        self.assertEqual(_valeur(args, "-o"), f"/reports/{NOM}.json")
        self.assertEqual(env, {"HOME": "/tmp"})

    def test_apres_resume_le_rapport_json(self):
        rapport = {
            "vulnerabilities": {
                "Reflected Cross Site Scripting": [{"path": "/f"}],
                "Content Security Policy Configuration": [{}, {}],
                "SQL Injection": [],
            },
            "anomalies": {"Internal Server Error": []},
        }
        with tempfile.TemporaryDirectory() as dossier:
            ctx, _ = _contexte(self.fiche, "venv", dossier)
            self.assertEqual(self.fiche.apres(ctx, 0), [])
            _ecrire(ctx.souche + ".json", json.dumps(rapport))
            lignes = self.fiche.apres(ctx, 0)
            _ecrire(ctx.souche + ".json", "[1, 2")
            abime = self.fiche.apres(ctx, 0)
            _ecrire(ctx.souche + ".json", "[]")
            liste = self.fiche.apres(ctx, 0)
        self.assertEqual(
            lignes,
            [
                "Wapiti — vulnerabilities: 3 (Content Security Policy"
                " Configuration: 2, Reflected Cross Site Scripting: 1)",
                "Wapiti — anomalies: 0",
            ],
        )
        self.assertEqual(abime, [])
        self.assertEqual(liste, [])


class TestNuclei(unittest.TestCase):
    fiche = securite.NUCLEI

    def _args(self, nom_mode="binary", options=None, **kw):
        with tempfile.TemporaryDirectory() as dossier:
            ctx, montages = _contexte(
                self.fiche, nom_mode, dossier, options=options, **kw
            )
            args, env = self.fiche.arguments(ctx)
            prive = et.chemin_prive("nuclei", dossier)
        return args, env, ctx, prive

    def test_le_binaire_vise_l_archive_publiee(self):
        mode = mo.mode_par_nom(self.fiche, "binary")
        self.assertEqual(
            mo.url_binaire(mode, "amd64"),
            "https://github.com/projectdiscovery/nuclei/releases/download"
            "/v3.11.1/nuclei_3.11.1_linux_amd64.zip",
        )
        self.assertEqual(mo.membre_binaire(mode, "arm64"), "nuclei")
        self.assertEqual(set(mode.sha256), {"amd64", "arm64"})
        self.assertEqual(
            securite.IMAGE_NUCLEI, "docker.io/projectdiscovery/nuclei:v3.11.1"
        )

    def test_les_arguments_par_defaut(self):
        args, env, ctx, prive = self._args()
        self.assertEqual(_valeur(args, "-u"), CIBLE)
        self.assertIn("-ni", args)
        self.assertIn("-nc", args)
        self.assertEqual(_valeur(args, "-rl"), "10")
        self.assertEqual(_valeur(args, "-c"), "5")
        self.assertEqual(_valeur(args, "-bs"), "1")
        self.assertEqual(_valeur(args, "-s"), "info,low,medium,high,critical")
        self.assertEqual(_valeur(args, "-etags"), "dos,fuzz")
        self.assertEqual(_valeur(args, "-je"), ctx.sortie(".json"))
        self.assertEqual(_valeur(args, "-o"), ctx.sortie(".txt"))
        # Mise à jour des modèles par défaut : pas de « -duc ».
        self.assertNotIn("-duc", args)
        self.assertNotIn("-tags", args)
        self.assertNotIn("-t", args)
        self.assertEqual(env, {"HOME": os.path.join(prive, "home")})
        for interdit in (
            "-pd",
            "-dashboard",
            "-auth",
            "-headless",
            "-code",
            "-dast",
            "-iserver",
            "-up",
        ):
            self.assertNotIn(interdit, args)

    def test_plafonds_gravite_etiquettes_et_sans_mise_a_jour(self):
        args, _, _, _ = self._args(
            options={
                "debit": 1000,
                "concurrence": 99,
                "gravite": "high",
                "etiquettes": "cve,exposure",
                "maj_modeles": False,
            }
        )
        self.assertEqual(_valeur(args, "-rl"), "50")
        self.assertEqual(_valeur(args, "-c"), "10")
        self.assertEqual(_valeur(args, "-s"), "high,critical")
        self.assertEqual(_valeur(args, "-tags"), "cve,exposure")
        self.assertIn("-duc", args)

    def test_le_conteneur_et_un_modele_de_l_operateur(self):
        with tempfile.TemporaryDirectory() as dossier:
            modele = os.path.join(dossier, "scenarios", "mon-modele.yaml")
            args, env, _, _ = self._args("container", scenario=modele)
            local, _, _, _ = self._args("binary", scenario=modele)
        self.assertEqual(_valeur(args, "-t"), "/scenarios/mon-modele.yaml")
        self.assertEqual(_valeur(args, "-je"), f"/reports/{NOM}.json")
        self.assertEqual(env, {"HOME": securite.NUCLEI_HOME_CONTENEUR})
        self.assertEqual(_valeur(local, "-t"), modele)

    def test_les_modeles_du_conteneur_survivent_dans_le_dossier_prive(self):
        """Le HOME du conteneur est un volume du dossier privé : la
        collection de modèles ne se retélécharge pas à chaque lancement."""
        with tempfile.TemporaryDirectory() as dossier:
            mode = mo.mode_par_nom(self.fiche, "container")
            ctx, montages = _contexte(self.fiche, "container", dossier)
            volume = os.path.join(
                et.chemin_prive("nuclei", dossier), securite.NUCLEI_VOLUME
            )
        self.assertIn((volume, securite.NUCLEI_HOME_CONTENEUR), montages)
        self.assertEqual(
            mode.volumes,
            {securite.NUCLEI_VOLUME: securite.NUCLEI_HOME_CONTENEUR},
        )

    def test_les_gravites(self):
        self.assertEqual(securite._nuclei_gravites("critical"), "critical")
        self.assertEqual(
            securite._nuclei_gravites("medium"), "medium,high,critical"
        )

    def test_apres_compte_par_gravite(self):
        resultats = [
            {"template-id": "a", "info": {"severity": "info"}},
            {"template-id": "b", "info": {"severity": "info"}},
            {"template-id": "c", "info": {"severity": "high"}},
            {"template-id": "d", "info": {}},
            "abîmé",
        ]
        with tempfile.TemporaryDirectory() as dossier:
            ctx, _ = _contexte(self.fiche, "binary", dossier)
            self.assertEqual(self.fiche.apres(ctx, 0), [])
            _ecrire(ctx.souche + ".json", json.dumps(resultats))
            lignes = self.fiche.apres(ctx, 0)
            _ecrire(ctx.souche + ".json", "[]")
            vide = self.fiche.apres(ctx, 0)
            _ecrire(ctx.souche + ".json", "{")
            abime = self.fiche.apres(ctx, 0)
        self.assertEqual(
            lignes,
            ["Nuclei — 5 (critical: 0, high: 1, medium: 0, low: 0, info: 2)"],
        )
        self.assertEqual(
            vide,
            ["Nuclei — 0 (critical: 0, high: 0, medium: 0, low: 0, info: 0)"],
        )
        self.assertEqual(abime, [])


if __name__ == "__main__":
    unittest.main()
