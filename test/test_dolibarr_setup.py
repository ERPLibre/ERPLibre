#!/usr/bin/env python3
# © 2026 TechnoLibre (http://www.technolibre.ca)
# License AGPL-3.0 or later (http://www.gnu.org/licenses/agpl)
"""setup.py : une instance Dolibarr configurée depuis un JSON, rejouable.

Un système simulé joue PHP : il rend l'état relu sur le marqueur
ERPLIBRE_SETUP_STATE et répond ERPLIBRE_SETUP_OK à tout le reste. Ce qui se
garde :
- le plan est pur : une valeur absente ou vide ne touche rien, une valeur
  égale non plus, une valeur différente écrase ;
- changer le pays d'une instance qui a des tiers ou des factures est refusé,
  sauf --force-country ;
- le nom de la société voyage sur stdin, jamais en argv ;
- --dry-run montre l'ancienne et la nouvelle valeur et n'écrit rien ;
- le pays s'applique avant la société ;
- une configuration invalide est refusée avant tout appel PHP ;
- une production exige son nom retapé, sauf pour --dry-run ;
- un nouveau pays sans province efface l'ancienne province ;
- les modules actifs suivent le tri de conf.class.php ;
- devise et langue ne se déduisent du pays que si le pays change ;
- une devise, un pays ou une province inconnus de Dolibarr sont refusés
  avant toute écriture, --dry-run compris ;
- un module actif à l'entité 0 (api, comme Dolibarr l'y pose) compte pour
  actif : la relance n'a rien à faire, même site arrêté ;
- chaque appel PHP refuse une entrée stdin illisible ;
- un module inconnu, une API sur un site arrêté ou une démo sans checkout
  de développement sont refusés avant toute écriture ;
- les étapes suivent l'ordre pays, société, modules, API, démo ; un module
  actif n'est pas réactivé, la démo générée ne se rejoue qu'avec
  --demo-again ;
- la démo officielle remplace la base : pays, société et modules sont
  écartés, l'API passe après elle avec une clé neuve, et une instance qui
  ne peut pas la recevoir est refusée avant toute sauvegarde.
"""

import contextlib
import io
import json
import shlex
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

RACINE = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(RACINE))

from script.dolibarr import demo_official, setup  # noqa: E402

NOM = "L'Atelier « Ça » inc. ✓"
# Les descripteurs que l'inventaire simulé trouve dans core/modules.
CLASSES = (
    "modSociete",
    "modProduct",
    "modPropale",
    "modCommande",
    "modFacture",
    "modBanque",
    "modStock",
    "modApi",
    "modAccounting",
    "modComptabilite",
)
# Les descripteurs, tels que les relit l'appel PHP en lecture seule : deux
# modules qui s'excluent, comme les deux comptabilités de Dolibarr.
DESCRIPTEURS = {
    "modAccounting": {"depends": [], "conflictwith": ["modComptabilite"]},
    "modComptabilite": {"depends": [], "conflictwith": ["modAccounting"]},
}


def etat_vierge():
    return {
        "consts": {},
        "country": "",
        "state": "",
        "modules": {},
        "counts": {"societe": 0, "facture": 0},
        "demo": "",
    }


class Systeme:
    def __init__(self):
        self.appels = []  # (argv, stdin)
        self.etat = etat_vierge()
        self.devises = {"CAD", "EUR", "USD"}
        self.classes = list(CLASSES)
        self.reponse_http = (200, "")
        self.http_appels = []
        self.descripteurs = dict(DESCRIPTEURS)
        # Script de démonstration -> (code, sortie) ; sinon il crée ses
        # enregistrements et répond 0.
        self.generation = {}
        # Les lignes de llx_const à l'entité 0, {constante: valeur} : là
        # que Dolibarr pose un module core_enabled ou always_enabled. Les
        # constantes d'etat sont à l'entité de l'instance. La relecture ne
        # voit l'entité 0 que si sa requête la demande, et une ligne de
        # l'entité de l'instance l'emporte, comme dans conf.class.php.
        self.entite0 = {}
        # Pays connus de Dolibarr -> codes de leurs provinces.
        self.lieux = {"CA": {"QC", "ON"}, "FR": {"75"}, "US": {"NY"}}

    def lieux_connus(self, demande):
        """« places » de la relecture : la province se cherche dans le pays
        demandé s'il est connu, sinon dans celui de l'instance."""
        lieux = {}
        pays = demande.get("country") or ""
        dans = self.etat["country"]
        if pays:
            lieux["country"] = pays in self.lieux
            if lieux["country"]:
                dans = pays
        if demande.get("state"):
            lieux["state"] = demande["state"] in self.lieux.get(dans, ())
        return lieux

    def run(self, argv, env=None, stdin_path=None):
        recu = Path(stdin_path).read_text() if stdin_path else None
        self.appels.append((list(argv), recu))
        if "ERPLIBRE_MODULES" in " ".join(argv):
            return 0, "core\ncustom\nERPLIBRE_MODULES\n%sERPLIBRE_END\n" % (
                "".join(
                    "core/modules/%s.class.php:numero = %d\n" % (c, n)
                    for n, c in enumerate(self.classes, 1)
                )
            )
        if "ERPLIBRE_SETUP_MODINFO" in " ".join(argv):
            infos = {
                c: self.descripteurs.get(
                    c, {"depends": [], "conflictwith": []}
                )
                for c in json.loads(recu)["classes"] + list(self.descripteurs)
            }
            return 0, "ERPLIBRE_SETUP_MODINFO %s\n" % json.dumps(infos)
        texte = " ".join(argv)
        if "generate-" in texte:
            for genre, reponse in self.generation.items():
                if "generate-%s.php" % genre in texte:
                    return reponse
            for genre, table in (
                ("thirdparty", "societe"),
                ("invoice", "facture"),
            ):
                if "generate-%s.php" % genre in texte:
                    self.etat["counts"][table] += int(argv[-1].split()[-1])
            return 0, "fait\n"
        if "ERPLIBRE_SETUP_STATE" in " ".join(argv):
            demande = json.loads(recu or "{}")
            devises = demande.get("currencies", [])
            etat = dict(
                self.etat,
                currencies={d: d in self.devises for d in devises},
                places=self.lieux_connus(demande),
            )
            if "entity IN (0, " in texte:
                noms = demande.get("names", [])
                modules = {
                    k: v
                    for k, v in self.entite0.items()
                    if k.startswith(setup.MODULE_PREFIX)
                }
                modules.update(self.etat["modules"])
                consts = {k: v for k, v in self.entite0.items() if k in noms}
                consts.update(self.etat["consts"])
                etat.update(modules=modules, consts=consts)
            return 0, "bruit\nERPLIBRE_SETUP_STATE %s\n" % json.dumps(etat)
        return 0, "ERPLIBRE_SETUP_OK\n"

    def http(self, url, host, headers):
        self.http_appels.append((url, host))
        return self.reponse_http

    def ecritures(self):
        """Les appels qui peuvent écrire : ni la relecture ni l'inventaire."""
        return [
            a
            for a in self.appels
            if "ERPLIBRE_SETUP_STATE" not in " ".join(a[0])
            and "ERPLIBRE_MODULES" not in " ".join(a[0])
            and "ERPLIBRE_SETUP_MODINFO" not in " ".join(a[0])
        ]

    def generations(self):
        return [
            " ".join(a) for a, _r in self.appels if "generate-" in " ".join(a)
        ]

    def engine(self, moteur):
        return {
            "moteur": moteur,
            "sans_sudo": True,
            "avec_sudo": False,
            "rootless": True,
            "docker_host": None,
        }


class Banc(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.racine = Path(tmp.name)
        self.entree = {
            "mode": "dev",
            "runtime": "native",
            "code_root": str(self.racine / "dolibarr"),
            "data_root": str(self.racine / "etat" / "documents"),
            "state_dir": str(self.racine / "etat"),
            "url": "http://127.0.0.1:8081",
        }
        self.sys = Systeme()

    def config(self, cfg):
        chemin = self.racine / "config.json"
        chemin.write_text(json.dumps(cfg))
        return str(chemin)

    def lancer(self, *argv, entree=None, stdin=None):
        registre = self.racine / "private" / "dolibarr" / "instances.json"
        registre.parent.mkdir(parents=True, exist_ok=True)
        registre.write_text(
            json.dumps({"instances": {"erp": entree or self.entree}})
        )
        sortie = io.StringIO()
        with contextlib.redirect_stdout(sortie):
            code = setup.main(
                list(argv),
                root=str(self.racine),
                system=self.sys,
                stdin=stdin,
            )
        return code, sortie.getvalue()


class TestLePlan(unittest.TestCase):
    def cfg(self, raw):
        return setup.setup_config.normalize(raw)

    def test_absent_values_change_nothing(self):
        # Même pays : devise et langue vides ne se déduisent pas, celles que
        # l'administrateur a choisies (autres que celles du pays) restent.
        etat = etat_vierge()
        etat["country"] = "CA"
        etat["consts"] = {
            "MAIN_INFO_SOCIETE_NOM": "Ancien nom",
            "MAIN_INFO_SOCIETE_TOWN": "Ancienne ville",
            "MAIN_MONNAIE": "USD",
            "MAIN_LANG_DEFAULT": "fr_CA",
            "FACTURE_TVAOPTION": "1",
        }
        plan = setup.plan(etat, self.cfg({"country": "CA"}))
        self.assertEqual(plan, [])

    def test_a_new_country_deduces_currency_and_lang(self):
        etat = etat_vierge()
        etat["country"] = "FR"
        etat["consts"] = {
            "MAIN_MONNAIE": "EUR",
            "MAIN_LANG_DEFAULT": "fr_FR",
            "FACTURE_TVAOPTION": "1",
        }
        plan = setup.plan(etat, self.cfg({"country": "CA"}))
        self.assertIn(
            setup.Change("const", "MAIN_MONNAIE", "EUR", "CAD"), plan
        )
        self.assertIn(
            setup.Change("const", "MAIN_LANG_DEFAULT", "fr_FR", "en_CA"), plan
        )

    def test_a_currency_dolibarr_does_not_know_is_refused(self):
        etat = etat_vierge()
        etat["currencies"] = {"ZZZ": False}
        with self.assertRaises(setup.Refused):
            setup.plan(etat, self.cfg({"currency": "ZZZ"}))

    def test_a_different_value_overwrites(self):
        etat = etat_vierge()
        etat["consts"] = {
            "MAIN_INFO_SOCIETE_TOWN": "A",
            "FACTURE_TVAOPTION": "1",
        }
        plan = setup.plan(etat, self.cfg({"company": {"town": "B"}}))
        self.assertEqual(
            plan,
            [setup.Change("const", "MAIN_INFO_SOCIETE_TOWN", "A", "B")],
        )

    def test_same_config_twice_plans_nothing(self):
        cfg = self.cfg(
            {
                "company": {"name": NOM, "town": "Ville"},
                "country": "CA",
                "state": "QC",
                "vat_subject": False,
            }
        )
        etat = etat_vierge()
        for change in setup.plan(etat, cfg):
            if change.kind == "country":
                etat["country"] = change.new
            elif change.kind == "state":
                etat["state"] = change.new
            else:
                etat["consts"][change.name] = change.new
        self.assertEqual(setup.plan(etat, cfg), [])

    def test_vat_off_matches_an_unset_option(self):
        plan = setup.plan(etat_vierge(), self.cfg({"vat_subject": False}))
        self.assertEqual(plan, [])

    def test_country_change_refused_with_data(self):
        etat = etat_vierge()
        etat["country"] = "FR"
        etat["counts"]["facture"] = 3
        with self.assertRaises(setup.Refused):
            setup.plan(etat, self.cfg({"country": "CA"}))

    def test_force_country_allows_it(self):
        etat = etat_vierge()
        etat["country"] = "FR"
        etat["counts"]["facture"] = 3
        plan = setup.plan(
            etat, self.cfg({"country": "CA"}), force_country=True
        )
        self.assertIn(
            setup.Change("country", setup.COUNTRY_CONST, "FR", "CA"), plan
        )

    def test_new_country_without_state_drops_the_old_one(self):
        etat = etat_vierge()
        etat["country"], etat["state"] = "CA", "QC"
        plan = setup.plan(etat, self.cfg({"country": "FR"}))
        self.assertIn(setup.Change("state", setup.STATE_CONST, "QC", ""), plan)

    def test_same_country_without_state_keeps_it(self):
        etat = etat_vierge()
        etat["country"], etat["state"] = "CA", "QC"
        plan = setup.plan(etat, self.cfg({"country": "CA"}))
        self.assertEqual([c for c in plan if c.kind == "state"], [])

    def test_an_unknown_country_is_refused(self):
        etat = etat_vierge()
        etat["places"] = {"country": False}
        with self.assertRaises(setup.Refused) as e:
            setup.plan(etat, self.cfg({"country": "ZZ"}))
        self.assertIn("ZZ", str(e.exception))

    def test_a_state_of_another_country_is_refused(self):
        # Le pays change, la province de l'ancien est restée dans la saisie.
        etat = etat_vierge()
        etat["country"], etat["state"] = "CA", "QC"
        etat["places"] = {"country": True, "state": False}
        with self.assertRaises(setup.Refused) as e:
            setup.plan(etat, self.cfg({"country": "FR", "state": "QC"}))
        self.assertIn("QC", str(e.exception))
        self.assertIn("FR", str(e.exception))

    def test_a_first_country_is_not_a_change_of_country(self):
        etat = etat_vierge()
        etat["counts"]["societe"] = 2
        plan = setup.plan(etat, self.cfg({"country": "CA"}))
        self.assertEqual(plan[0].kind, "country")


class TestLaSociete(Banc):
    def test_name_travels_verbatim_on_stdin(self):
        code, sortie = self.lancer(
            "--instance",
            "erp",
            "--config",
            self.config({"company": {"name": NOM}}),
        )
        self.assertEqual(code, 0, sortie)
        for argv, _recu in self.sys.appels:
            texte = " ".join(argv)
            self.assertNotIn(NOM, texte)
            self.assertNotIn("Atelier", texte)
        envoye = [json.loads(r) for _a, r in self.sys.ecritures()]
        self.assertIn(["MAIN_INFO_SOCIETE_NOM", NOM], envoye[-1]["set"])

    def test_config_on_stdin(self):
        code, sortie = self.lancer(
            "--instance",
            "erp",
            "--config",
            "-",
            stdin=io.StringIO(json.dumps({"company": {"name": NOM}})),
        )
        self.assertEqual(code, 0, sortie)
        self.assertEqual(len(self.sys.ecritures()), 1)

    def test_dry_run_lists_changes_and_writes_nothing(self):
        self.sys.etat["consts"]["MAIN_INFO_SOCIETE_TOWN"] = "Ancienne"
        code, sortie = self.lancer(
            "--instance",
            "erp",
            "--config",
            self.config({"company": {"town": "Nouvelle"}}),
            "--dry-run",
        )
        self.assertEqual(code, 0, sortie)
        self.assertIn("MAIN_INFO_SOCIETE_TOWN", sortie)
        self.assertIn('"Ancienne" → "Nouvelle"', sortie)
        self.assertEqual(len(self.sys.appels), 1)
        self.assertEqual(self.sys.ecritures(), [])

    def test_nothing_to_change_is_said(self):
        self.sys.etat["consts"]["MAIN_INFO_SOCIETE_TOWN"] = "Même"
        self.sys.etat["consts"]["FACTURE_TVAOPTION"] = "1"
        code, sortie = self.lancer(
            "--instance",
            "erp",
            "--config",
            self.config({"company": {"town": "Même"}}),
        )
        self.assertEqual(code, 0, sortie)
        self.assertIn(setup.t("Nothing to change."), sortie)
        self.assertEqual(self.sys.ecritures(), [])

    def test_country_before_company(self):
        code, sortie = self.lancer(
            "--instance",
            "erp",
            "--config",
            self.config(
                {"company": {"name": NOM}, "country": "CA", "state": "QC"}
            ),
        )
        self.assertEqual(code, 0, sortie)
        ecritures = [" ".join(a) for a, _r in self.sys.ecritures()]
        self.assertEqual(len(ecritures), 2)
        self.assertIn("activateModulesRequiredByCountry", ecritures[0])
        self.assertIn("MAIN_INFO_SOCIETE_SETUP_TODO_WARNING", ecritures[1])
        pays = json.loads(self.sys.ecritures()[0][1])
        self.assertEqual(
            pays,
            {"country": "CA", "state": "QC", "vat": True, "drop_state": False},
        )
        societe = dict(json.loads(self.sys.ecritures()[1][1])["set"])
        # Devise et langue déduites du pays et de la province.
        self.assertEqual(societe["MAIN_MONNAIE"], "CAD")
        self.assertEqual(societe["MAIN_LANG_DEFAULT"], "fr_CA")

    def test_a_php_refusal_fails(self):
        self.sys.run = lambda argv, env=None, stdin_path=None: (
            (
                0,
                "ERPLIBRE_SETUP_STATE %s\n" % json.dumps(etat_vierge()),
            )
            if "ERPLIBRE_SETUP_STATE" in " ".join(argv)
            else (1, 'ERPLIBRE_SETUP_ERR ["unknown country ZZ"]\n')
        )
        code, sortie = self.lancer(
            "--instance", "erp", "--config", self.config({"country": "ZZ"})
        )
        self.assertEqual(code, 1)
        self.assertIn("unknown country ZZ", sortie)

    def test_invalid_config_is_refused_before_php(self):
        code, _s = self.lancer(
            "--instance", "erp", "--config", self.config({"demo": "full"})
        )
        self.assertEqual(code, 2)
        self.assertEqual(self.sys.appels, [])

    def test_unreadable_config_is_refused_before_php(self):
        chemin = self.racine / "config.json"
        chemin.write_text("{pas du json")
        code, _s = self.lancer("--instance", "erp", "--config", str(chemin))
        self.assertEqual(code, 2)
        self.assertEqual(self.sys.appels, [])

    def test_country_change_with_data_is_refused_before_any_write(self):
        self.sys.etat["country"] = "FR"
        self.sys.etat["counts"]["societe"] = 1
        code, sortie = self.lancer(
            "--instance", "erp", "--config", self.config({"country": "CA"})
        )
        self.assertEqual(code, 2, sortie)
        self.assertIn("--force-country", sortie)
        self.assertEqual(self.sys.ecritures(), [])

    def test_production_needs_confirm(self):
        prod = dict(self.entree, mode="prod")
        cfg = self.config({"company": {"name": NOM}})
        code, _s = self.lancer(
            "--instance", "erp", "--config", cfg, entree=prod
        )
        self.assertEqual(code, 2)
        self.assertEqual(self.sys.ecritures(), [])
        code, sortie = self.lancer(
            "--instance",
            "erp",
            "--config",
            cfg,
            "--confirm",
            "erp",
            entree=prod,
        )
        self.assertEqual(code, 0, sortie)
        self.assertEqual(len(self.sys.ecritures()), 1)

    def test_country_change_without_state_drops_it(self):
        self.sys.etat["country"], self.sys.etat["state"] = "CA", "QC"
        code, sortie = self.lancer(
            "--instance", "erp", "--config", self.config({"country": "FR"})
        )
        self.assertEqual(code, 0, sortie)
        pays = json.loads(self.sys.ecritures()[0][1])
        self.assertEqual(pays["state"], "")
        self.assertTrue(pays["drop_state"])
        self.assertIn('MAIN_INFO_SOCIETE_STATE: "QC" → ""', sortie)

    def test_dry_run_on_production_needs_no_confirm(self):
        prod = dict(self.entree, mode="prod")
        code, sortie = self.lancer(
            "--instance",
            "erp",
            "--config",
            self.config({"company": {"name": NOM}}),
            "--dry-run",
            entree=prod,
        )
        self.assertEqual(code, 0, sortie)
        self.assertEqual(len(self.sys.appels), 1)
        self.assertEqual(self.sys.ecritures(), [])

    def test_unknown_currency_is_refused_before_any_write(self):
        code, sortie = self.lancer(
            "--instance",
            "erp",
            "--config",
            self.config({"country": "CA", "currency": "ZZZ"}),
        )
        self.assertEqual(code, 2, sortie)
        self.assertIn("ZZZ", sortie)
        self.assertEqual(self.sys.ecritures(), [])
        demande = json.loads(self.sys.appels[0][1])["currencies"]
        self.assertIn("ZZZ", demande)

    def test_unknown_country_is_refused_before_any_write(self):
        for essai in ((), ("--dry-run",)):
            with self.subTest(essai=essai):
                code, sortie = self.lancer(
                    "--instance",
                    "erp",
                    "--config",
                    self.config({"country": "ZZ"}),
                    *essai,
                )
                self.assertEqual(code, 2, sortie)
                self.assertIn("ZZ", sortie)
                self.assertNotIn(setup.t("Changes:"), sortie)
                self.assertEqual(self.sys.ecritures(), [])
        demande = json.loads(self.sys.appels[0][1])
        self.assertEqual((demande["country"], demande["state"]), ("ZZ", ""))

    def test_a_state_left_from_the_old_country_is_refused(self):
        self.sys.etat["country"], self.sys.etat["state"] = "CA", "QC"
        for essai in ((), ("--dry-run",)):
            with self.subTest(essai=essai):
                code, sortie = self.lancer(
                    "--instance",
                    "erp",
                    "--config",
                    self.config({"country": "FR", "state": "QC"}),
                    *essai,
                )
                self.assertEqual(code, 2, sortie)
                self.assertIn("QC", sortie)
                self.assertEqual(self.sys.ecritures(), [])
        # Une province du pays demandé passe.
        code, sortie = self.lancer(
            "--instance",
            "erp",
            "--config",
            self.config({"country": "FR", "state": "75"}),
        )
        self.assertEqual(code, 0, sortie)

    def test_a_refused_state_read_plans_nothing(self):
        self.sys.run = lambda argv, env=None, stdin_path=None: (
            1,
            'ERPLIBRE_SETUP_ERR ["unreadable input on stdin"]\n',
        )
        code, sortie = self.lancer(
            "--instance", "erp", "--config", self.config({"country": "CA"})
        )
        self.assertEqual(code, 1)
        self.assertIn("unreadable input on stdin", sortie)
        self.assertNotIn(setup.t("Changes:"), sortie)

    def test_unknown_instance(self):
        code, _s = self.lancer(
            "--instance", "autre", "--config", self.config({})
        )
        self.assertEqual(code, 2)
        self.assertEqual(self.sys.appels, [])


class TestShow(Banc):
    def test_show_prints_the_state(self):
        self.sys.etat["country"] = "CA"
        self.sys.etat["modules"] = {"MAIN_MODULE_SOCIETE": "1"}
        code, sortie = self.lancer("--instance", "erp", "--show")
        self.assertEqual(code, 0, sortie)
        self.assertEqual(
            json.loads(sortie), dict(self.sys.etat, modules=["societe"])
        )
        self.assertEqual(self.sys.ecritures(), [])
        argv, recu = self.sys.appels[0]
        self.assertIn("MAIN_INFO_SOCIETE_NOM", json.loads(recu)["names"])

    def test_an_unreadable_state_fails(self):
        self.sys.run = lambda argv, env=None, stdin_path=None: (
            255,
            "PHP Fatal error\n",
        )
        code, sortie = self.lancer("--instance", "erp", "--show")
        self.assertEqual(code, 1)
        self.assertIn("PHP Fatal error", sortie)


# Les lignes de generate-proposal.php (24.0) que initdata_generator touche.
SOURCE_PROPOSITION = """<?php
$path = dirname(__FILE__).'/';
require __DIR__. '/../../htdocs/master.inc.php';
$user->loadRights();
$user->rights->propal->creer=1;
$user->rights->propal->propal_advance->validate=1;
$fuser = new User($db);
$fuser->fetch(mt_rand(1, 2));
echo $path;
"""


class TestGenerateurPhp8(unittest.TestCase):
    def test_each_missing_rights_object_is_created_first(self):
        source = setup.initdata_generator(SOURCE_PROPOSITION, "/x/initdata")
        lignes = source.splitlines()
        avance = "$user->rights->propal->propal_advance"
        garde = (
            "if (!isset(%s) || !is_object(%s)) { %s = new stdClass(); }"
            % (avance, avance, avance)
        )
        self.assertLess(
            lignes.index(garde),
            lignes.index(avance + "->validate = 1;"),
        )
        propal = "$user->rights->propal"
        self.assertLess(
            lignes.index(
                "if (!isset(%s) || !is_object(%s)) { %s = new stdClass(); }"
                % (propal, propal, propal)
            ),
            lignes.index(propal + "->creer = 1;"),
        )

    def test_the_script_folder_becomes_the_initdata_folder(self):
        source = setup.initdata_generator(SOURCE_PROPOSITION, "/x/l'init")
        self.assertIn("$path = '/x/l\\'init'.'/';", source)
        self.assertIn("require '/x/l\\'init'. '/../../htdocs", source)
        self.assertNotIn("__DIR__", source)
        self.assertNotIn("__FILE__", source)

    def test_each_document_author_is_the_admin_of_the_script(self):
        # Les ids tirés n'existent que dans la base de démonstration.
        for appel in (
            "$fuser->fetch(mt_rand(1, 2));",
            "$fuser->fetch($listofuserid[mt_rand(0, 2)]);",
        ):
            with self.subTest(appel=appel):
                source = setup.initdata_generator(
                    "<?php\n\t%s\n\t$fuser->loadRights();\n" % appel, "/x"
                )
                self.assertIn("\t$fuser->fetch($user->id);\n", source)
                self.assertNotIn("mt_rand", source)

    def test_the_order_date_also_feeds_its_numbering(self):
        source = setup.initdata_generator(
            "<?php\n\t$object->date_commande  = $dates[1];\n", "/x"
        )
        self.assertIn(
            "\t$object->date_commande  = $dates[1];\n"
            "\t$object->date = $object->date_commande;\n",
            source,
        )

    def test_a_script_without_rights_assignment_is_left_alone(self):
        self.assertIsNone(
            setup.initdata_generator("<?php\nrequire __DIR__.'/x';\n", "/x")
        )


class TestEntite(unittest.TestCase):
    def test_constants_are_read_at_entity_0_and_the_instance_one(self):
        # Dolibarr pose MAIN_MODULE_API (core_enabled) à l'entité 0 ; la
        # ligne de l'entité de l'instance, lue après, l'emporte.
        plat = " ".join(setup._PHP_STATE.split())
        lecture = 'entity IN (0, ".$ent.") ORDER BY entity'
        self.assertEqual(plat.count(lecture), 2)
        self.assertIn("MAIN_MODULE_%", plat)
        self.assertNotIn('AND entity = ".$ent', plat)


class TestEntree(unittest.TestCase):
    def test_every_php_step_refuses_an_unreadable_stdin(self):
        lecture = "json_decode(trim(stream_get_contents(STDIN)), true)"
        self.assertEqual(setup._PHP_FUNCTIONS.count(lecture), 1)
        self.assertIn(
            "if (!is_array($in)) erplibre_fail(", setup._PHP_FUNCTIONS
        )
        for corps in (
            setup._PHP_STATE,
            setup._PHP_COUNTRY,
            setup._PHP_CONSTS,
            setup._PHP_MODULES,
            setup._PHP_MODINFO,
            setup._PHP_DEMO,
        ):
            self.assertIn("$in = erplibre_input();", corps)
            # La seule lecture de stdin est celle de l'aide partagée.
            self.assertEqual(corps.count(lecture), 1)


class TestModulesApiDemo(Banc):
    def setUp(self):
        super().setUp()
        # Assujetti comme la configuration par défaut : la TVA ne change pas.
        self.sys.etat["consts"]["FACTURE_TVAOPTION"] = "1"

    def test_unknown_module_refused_before_any_write(self):
        code, sortie = self.lancer(
            "--instance",
            "erp",
            "--config",
            self.config(
                {"company": {"name": NOM}, "modules": {"extra": ["zorglub"]}}
            ),
        )
        self.assertEqual(code, 2, sortie)
        self.assertIn("zorglub", sortie)
        self.assertEqual(self.sys.ecritures(), [])
        php = [a for a, _r in self.sys.appels if "php -r" in " ".join(a)]
        self.assertEqual(len(php), 1)
        self.assertIn("ERPLIBRE_SETUP_STATE", " ".join(php[0]))

    def test_modules_activated_after_the_country(self):
        code, sortie = self.lancer(
            "--instance",
            "erp",
            "--config",
            self.config(
                {
                    "company": {"name": NOM},
                    "country": "CA",
                    "modules": {"extra": ["stock"]},
                }
            ),
        )
        self.assertEqual(code, 0, sortie)
        ecritures = self.sys.ecritures()
        self.assertEqual(len(ecritures), 3)
        self.assertIn(
            "activateModulesRequiredByCountry", " ".join(ecritures[0][0])
        )
        self.assertIn(
            "MAIN_INFO_SOCIETE_SETUP_TODO_WARNING", " ".join(ecritures[1][0])
        )
        self.assertIn("activateModule($cls)", " ".join(ecritures[2][0]))
        self.assertEqual(
            json.loads(ecritures[2][1]), {"classes": ["modStock"]}
        )
        self.assertIn('MAIN_MODULE_STOCK: "" → "1"', sortie)

    def test_a_preset_is_resolved_to_its_classes_in_order(self):
        code, sortie = self.lancer(
            "--instance",
            "erp",
            "--config",
            self.config({"modules": {"preset": "minimal", "extra": ["api"]}}),
        )
        self.assertEqual(code, 0, sortie)
        recu = json.loads(self.sys.ecritures()[-1][1])
        self.assertEqual(recu, {"classes": ["modSociete", "modApi"]})

    def test_active_module_is_not_reactivated(self):
        self.sys.etat["modules"] = {"MAIN_MODULE_STOCK": "1"}
        code, sortie = self.lancer(
            "--instance",
            "erp",
            "--config",
            self.config({"modules": {"extra": ["stock"]}}),
        )
        self.assertEqual(code, 0, sortie)
        self.assertIn(setup.t("Nothing to change."), sortie)
        self.assertEqual(self.sys.ecritures(), [])

    def test_a_failed_step_is_named(self):
        def run(argv, env=None, stdin_path=None):
            reponse = Systeme.run(self.sys, argv, env, stdin_path)
            if "activateModule($cls)" in " ".join(argv):
                return 1, 'ERPLIBRE_SETUP_ERR ["modStock: refused"]\n'
            return reponse

        self.sys.run = run
        code, sortie = self.lancer(
            "--instance",
            "erp",
            "--config",
            self.config({"modules": {"extra": ["stock"]}}),
        )
        self.assertEqual(code, 1, sortie)
        self.assertIn("modStock: refused", sortie)
        self.assertIn("modules", sortie)

    def test_api_on_a_stopped_site_is_refused_first(self):
        self.sys.reponse_http = (0, "")
        with mock.patch.object(setup.api, "enable") as enable:
            code, sortie = self.lancer(
                "--instance",
                "erp",
                "--config",
                self.config({"company": {"name": NOM}, "api": True}),
            )
        self.assertEqual(code, 2, sortie)
        self.assertIn("run.py start", sortie)
        self.assertEqual(self.sys.ecritures(), [])
        enable.assert_not_called()
        self.assertEqual(self.sys.http_appels[0][0], "http://127.0.0.1:8081/")

    def test_api_delegates_to_api_enable(self):
        moments = []

        def enable(*args):
            moments.append(len(self.sys.ecritures()))
            return 0

        with mock.patch.object(
            setup.api, "enable", side_effect=enable
        ) as appel:
            code, sortie = self.lancer(
                "--instance",
                "erp",
                "--config",
                self.config({"modules": {"extra": ["stock"]}, "api": True}),
            )
        self.assertEqual(code, 0, sortie)
        appel.assert_called_once_with(
            "erp",
            self.entree,
            "erplibre_api",
            False,
            str(self.racine),
            self.sys,
        )
        # Après l'activation des modules.
        self.assertEqual(moments, [1])

    def test_api_already_on_with_its_key_is_left(self):
        # modApi est core_enabled : Dolibarr pose MAIN_MODULE_API à
        # l'entité 0. La relance n'a rien à faire, et le site arrêté ne la
        # refuse pas : elle n'a pas besoin de lui.
        self.sys.entite0 = {"MAIN_MODULE_API": "1"}
        self.sys.reponse_http = (0, "")
        cle = self.racine / "private" / "dolibarr" / "api" / "erp.key"
        cle.parent.mkdir(parents=True)
        cle.write_text("k" * 32 + "\n")
        with mock.patch.object(setup.api, "enable") as enable:
            code, sortie = self.lancer(
                "--instance", "erp", "--config", self.config({"api": True})
            )
        self.assertEqual(code, 0, sortie)
        self.assertIn(setup.t("Nothing to change."), sortie)
        enable.assert_not_called()
        self.assertEqual(self.sys.ecritures(), [])
        code, sortie = self.lancer("--instance", "erp", "--show")
        self.assertIn("api", json.loads(sortie)["modules"])
        self.sys.reponse_http = (200, "")
        cle.unlink()
        with mock.patch.object(setup.api, "enable", return_value=0) as enable:
            code, sortie = self.lancer(
                "--instance", "erp", "--config", self.config({"api": True})
            )
        self.assertEqual(code, 0, sortie)
        enable.assert_called_once()

    def demo_possible(self):
        self.entree["admin_login"] = "admin"
        initdata = self.racine / "dolibarr" / "dev" / "initdata"
        initdata.mkdir(parents=True)
        return initdata

    def test_generated_demo_runs_the_five_scripts_in_order(self):
        initdata = self.demo_possible()
        code, sortie = self.lancer(
            "--instance",
            "erp",
            "--config",
            self.config({"demo": "generated"}),
        )
        self.assertEqual(code, 0, sortie)
        generations = self.sys.generations()
        attendus = [
            "generate-thirdparty.php 20",
            "generate-product.php 20",
            "generate-proposal.php 10",
            "generate-order.php 10",
            "generate-invoice.php 10",
        ]
        self.assertEqual(len(generations), 5)
        for appel, attendu in zip(generations, attendus):
            self.assertIn(attendu, appel)
            self.assertIn("cd %s &&" % initdata, appel)
        marque = self.sys.ecritures()[-1]
        self.assertEqual(
            json.loads(marque[1]),
            {"name": "ERPLIBRE_SETUP_DEMO", "value": "generated"},
        )

    def test_a_generator_for_the_demo_database_runs_as_an_adapted_copy(self):
        # generate-proposal.php (24.0) affecte un droit *_advance que
        # loadRights ne charge pas sans MAIN_USE_ADVANCED_PERMS.
        initdata = self.demo_possible()
        (initdata / "generate-proposal.php").write_text(SOURCE_PROPOSITION)
        (initdata / "generate-order.php").write_text("<?php\necho 1;\n")
        copies = []

        def run(argv, env=None, stdin_path=None):
            texte = " ".join(argv)
            if "generate-proposal" in texte:
                copie = shlex.split(argv[-1].split("&& exec php ", 1)[1])[0]
                copies.append(copie)
                copies.append(Path(copie).read_text())
            return Systeme.run(self.sys, argv, env, stdin_path)

        self.sys.run = run
        code, sortie = self.lancer(
            "--instance", "erp", "--config", self.config({"demo": "generated"})
        )
        self.assertEqual(code, 0, sortie)
        copie, source = copies
        self.assertEqual(Path(copie).name, "generate-proposal.php")
        self.assertNotEqual(Path(copie).parent, initdata)
        self.assertFalse(Path(copie).exists())
        self.assertIn("require '%s'. '/../../htdocs" % initdata, source)
        generations = self.sys.generations()
        self.assertIn(
            "cd %s && exec php generate-order.php 10" % initdata,
            generations[3],
        )
        self.assertIn("exec php generate-thirdparty.php 20", generations[0])

    def test_generated_demo_is_not_repeated(self):
        self.demo_possible()
        self.sys.etat["demo"] = "generated"
        cfg = self.config({"demo": "generated"})
        code, sortie = self.lancer("--instance", "erp", "--config", cfg)
        self.assertEqual(code, 0, sortie)
        self.assertIn(setup.t("Nothing to change."), sortie)
        self.assertEqual(self.sys.generations(), [])
        code, sortie = self.lancer(
            "--instance", "erp", "--config", cfg, "--demo-again"
        )
        self.assertEqual(code, 0, sortie)
        self.assertEqual(len(self.sys.generations()), 5)

    def test_generated_demo_needs_a_dev_checkout(self):
        conteneur = {
            "mode": "dev",
            "runtime": "container",
            "engine": "podman",
            "containers": ["x-db", "x-web", "x-cron"],
            "url": "http://127.0.0.1:8081",
            "admin_login": "admin",
        }
        cfg = self.config({"company": {"name": NOM}, "demo": "generated"})
        code, sortie = self.lancer(
            "--instance", "erp", "--config", cfg, entree=conteneur
        )
        self.assertEqual(code, 2, sortie)
        self.assertIn(
            setup.t(
                "Generated demo data needs a native development instance."
            ),
            sortie,
        )
        self.assertEqual(self.sys.ecritures(), [])
        # En natif, sans dev/initdata, puis sans le login « admin ».
        code, sortie = self.lancer("--instance", "erp", "--config", cfg)
        self.assertEqual(code, 2, sortie)
        self.assertIn("initdata", sortie)
        self.demo_possible()
        self.entree["admin_login"] = "patron"
        code, sortie = self.lancer("--instance", "erp", "--config", cfg)
        self.assertEqual(code, 2, sortie)
        self.assertIn("patron", sortie)
        self.assertEqual(self.sys.ecritures(), [])
        self.assertEqual(self.sys.generations(), [])

    def test_a_failed_demo_script_stops_before_the_mark(self):
        self.demo_possible()

        def run(argv, env=None, stdin_path=None):
            reponse = Systeme.run(self.sys, argv, env, stdin_path)
            if "generate-product" in " ".join(argv):
                return 255, "PHP Fatal error: x\n"
            return reponse

        self.sys.run = run
        code, sortie = self.lancer(
            "--instance", "erp", "--config", self.config({"demo": "generated"})
        )
        self.assertEqual(code, 1, sortie)
        self.assertIn("PHP Fatal error", sortie)
        self.assertEqual(len(self.sys.generations()), 2)
        self.assertEqual(self.marques(), [])

    def marques(self):
        """Les valeurs de marque de démonstration envoyées."""
        return [
            json.loads(r)["value"]
            for _a, r in self.sys.ecritures()
            if r and '"ERPLIBRE_SETUP_DEMO"' in r
        ]

    def test_a_demo_script_saying_error_with_rc_0_fails(self):
        self.demo_possible()
        for sortie_script in (
            'A user with login "admin" and all permissions must be created\n',
            "Error: bad value\n",
            "Proposal 3 KO\n",
        ):
            with self.subTest(sortie_script=sortie_script):
                self.sys.generation = {"proposal": (0, sortie_script)}
                code, sortie = self.lancer(
                    "--instance",
                    "erp",
                    "--config",
                    self.config({"demo": "generated"}),
                )
                self.assertEqual(code, 1, sortie)
                self.assertIn("generate-proposal.php", sortie)
                self.assertEqual(self.marques(), [])

    def test_each_demo_script_failure_line_is_caught(self):
        # Les lignes d'échec de dev/initdata/generate-*.php en 24.0, telles
        # que chaque script les imprime ; une erreur suit souvent, sans
        # retour à la ligne, le début de ligne de l'enregistrement.
        echecs = {
            "admin absent": 'A user with login "admin" and all permissions'
            " must be created to use this script.\n",
            "php-cgi": "Error: You are using PHP for CGI. To execute"
            " generate-product.php from command line, you must use PHP for"
            " CLI mode.\n",
            "thirdparty": "Company 3\n> client=1, fournisseur=0, remise=\n"
            "Error: ErrorCustomerCodeAlreadyUsed\n",
            "product": "Generates 20 products\nProduct 0 OK with ref"
            " P17000000000\nProduct 1Error -1 - ErrorProductAlreadyExists\n",
            "lecture refusée": "***** generate-product.php (24.0.0) pid=7"
            " *****\nerrerrGenerates 20 products\n",
            "proposal": "Proposal 1 for socid 3 KO\n",
            "order": "Process order 0\n KO\n",
            "invoice": "Invoice 1 for socid 4> Error detected:\n"
            "generate-invoice.php\n> Message:\nErrorBadValue\n",
            "invoice, production": "Invoice 1 for socid 4This website or"
            " feature is currently temporarily not available or failed after"
            " a technical error.<br><br>",
        }
        for cas, sortie_script in echecs.items():
            with self.subTest(cas=cas):
                self.assertTrue(setup._DEMO_FAILURE.search(sortie_script))
        reussites = (
            "***** generate-thirdparty.php (24.0.0) pid=7 *****\n"
            "Generates 20 companies\nCompany 0\n"
            "> client=2, fournisseur=1, remise=5\n> Generates 3 contact(s)\n"
            "Company 0 created nom=Company num 17000000000\n",
            "Product 0 OK with ref S17000000000\n",
            "Build 10 orders\nProcess order 0\n OK with ref CO2411-0001\n",
            "Proposal 1 for socid 3 OK with ref PR2411-0001\n",
            "Invoice 1 for socid 4 OK with ref FA2411-0001\n",
        )
        for sortie_script in reussites:
            with self.subTest(sortie_script=sortie_script):
                self.assertIsNone(setup._DEMO_FAILURE.search(sortie_script))

    def test_a_failed_product_with_rc_0_stops_the_demo(self):
        self.demo_possible()
        self.sys.generation = {
            "product": (0, "Product 0Error -1 - ErrorProductAlreadyExists\n")
        }
        code, sortie = self.lancer(
            "--instance", "erp", "--config", self.config({"demo": "generated"})
        )
        self.assertEqual(code, 1, sortie)
        self.assertIn("generate-product.php", sortie)
        self.assertEqual(len(self.sys.generations()), 2)
        self.assertEqual(self.marques(), [])

    def test_a_demo_that_adds_no_records_is_not_marked(self):
        self.demo_possible()
        self.sys.generation = {"invoice": (0, "rien\n")}
        code, sortie = self.lancer(
            "--instance", "erp", "--config", self.config({"demo": "generated"})
        )
        self.assertEqual(code, 1, sortie)
        self.assertIn("facture", sortie)
        self.assertEqual(self.marques(), [])

    def test_a_module_conflicting_with_an_active_one_is_refused(self):
        self.sys.etat["modules"] = {"MAIN_MODULE_COMPTABILITE": "1"}
        code, sortie = self.lancer(
            "--instance",
            "erp",
            "--config",
            self.config({"modules": {"extra": ["accounting"]}}),
        )
        self.assertEqual(code, 2, sortie)
        self.assertIn("modAccounting", sortie)
        self.assertIn("modComptabilite", sortie)
        self.assertEqual(self.sys.ecritures(), [])

    def test_two_planned_modules_in_conflict_are_refused(self):
        code, sortie = self.lancer(
            "--instance",
            "erp",
            "--config",
            self.config(
                {"modules": {"extra": ["accounting", "comptabilite"]}}
            ),
        )
        self.assertEqual(code, 2, sortie)
        self.assertIn("modAccounting", sortie)
        self.assertIn("modComptabilite", sortie)
        self.assertEqual(self.sys.ecritures(), [])

    def test_a_dependency_conflicting_with_an_active_module_is_refused(self):
        self.sys.etat["modules"] = {"MAIN_MODULE_COMPTABILITE": "1"}
        self.sys.descripteurs["modStock"] = {
            "depends": ["modAccounting"],
            "conflictwith": [],
        }
        code, sortie = self.lancer(
            "--instance",
            "erp",
            "--config",
            self.config({"modules": {"extra": ["stock"]}}),
        )
        self.assertEqual(code, 2, sortie)
        self.assertIn("modComptabilite", sortie)
        self.assertEqual(self.sys.ecritures(), [])
        # Déjà active, une dépendance n'est pas réactivée : pas de conflit.
        self.sys.etat["modules"]["MAIN_MODULE_ACCOUNTING"] = "1"
        self.sys.etat["modules"]["MAIN_MODULE_COMPTABILITE"] = "0"
        code, sortie = self.lancer(
            "--instance",
            "erp",
            "--config",
            self.config({"modules": {"extra": ["stock"]}}),
        )
        self.assertEqual(code, 0, sortie)

    def vidage_officiel(self):
        initdemo = self.racine / "dolibarr" / "dev" / "initdemo"
        initdemo.mkdir(parents=True)
        (initdemo / "mysqldump_dolibarr_24.0.0.sql").write_text("--\n")
        secrets = self.racine / "etat" / "secrets.env"
        secrets.parent.mkdir(parents=True, exist_ok=True)
        secrets.write_text("ADMIN_PASSWORD=MdpInvente3\n")
        self.entree["secrets"] = f"file:{secrets}"

    def test_official_demo_skips_company_and_modules(self):
        self.vidage_officiel()
        ordre = []

        def charge(name, entry, system, root, version, stamp):
            ordre.append(("demo", name, entry, system, root, version))
            return 0

        def enable(name, entry, login, rotate, root, system):
            ordre.append(("api", login, rotate))
            return 0

        epingle = {"version": "24.0.1", "commit": "b" * 40}
        with mock.patch.object(
            demo_official, "load", side_effect=charge
        ), mock.patch.object(
            setup.lib_dolibarr, "read_pin", return_value=epingle
        ), mock.patch.object(
            setup.api, "enable", side_effect=enable
        ):
            code, sortie = self.lancer(
                "--instance",
                "erp",
                "--config",
                self.config(
                    {
                        "company": {"name": NOM},
                        "country": "CA",
                        "modules": {"extra": ["stock"]},
                        "api": True,
                        "demo": "official",
                    }
                ),
            )
        self.assertEqual(code, 0, sortie)
        # La clé gardée dans private/ n'existe pas dans la base chargée :
        # l'API se refait avec une clé neuve.
        self.assertEqual(
            ordre,
            [
                (
                    "demo",
                    "erp",
                    self.entree,
                    self.sys,
                    str(self.racine),
                    "24.0.1",
                ),
                ("api", setup.API_LOGIN, True),
            ],
        )
        self.assertEqual(self.sys.ecritures(), [])
        self.assertNotIn("MAIN_INFO_SOCIETE_NOM", sortie)
        self.assertNotIn("MAIN_MODULE_STOCK", sortie)

    def test_official_demo_refused_before_backup_on_postgresql(self):
        self.vidage_officiel()
        self.entree["db"] = "postgresql"
        epingle = {"version": "24.0.1", "commit": "b" * 40}
        with mock.patch.object(
            setup.backup, "create"
        ) as cree, mock.patch.object(
            demo_official, "load"
        ) as charge, mock.patch.object(
            setup.lib_dolibarr, "read_pin", return_value=epingle
        ):
            code, sortie = self.lancer(
                "--instance",
                "erp",
                "--config",
                self.config({"company": {"name": NOM}, "demo": "official"}),
            )
        self.assertEqual(code, 2, sortie)
        self.assertIn("MariaDB", sortie)
        cree.assert_not_called()
        charge.assert_not_called()
        self.assertEqual(self.sys.ecritures(), [])

    def test_official_demo_refused_on_unreadable_pin_or_newer_dump(self):
        self.vidage_officiel()
        with mock.patch.object(demo_official, "load") as charge:
            code, sortie = self.lancer(
                "--instance",
                "erp",
                "--config",
                self.config({"demo": "official"}),
            )
            self.assertEqual(code, 2, sortie)
            ancien = {"version": "23.0.4", "commit": "b" * 40}
            with mock.patch.object(
                setup.lib_dolibarr, "read_pin", return_value=ancien
            ):
                code, sortie = self.lancer(
                    "--instance",
                    "erp",
                    "--config",
                    self.config({"demo": "official"}),
                )
            self.assertEqual(code, 2, sortie)
            self.assertIn("23.0.4", sortie)
        charge.assert_not_called()
        self.assertEqual(self.sys.ecritures(), [])


class TestModulesActifs(Banc):
    def test_a_const_kept_at_entity_0_counts_as_set(self):
        self.sys.entite0 = {"MAIN_MONNAIE": "CAD", "FACTURE_TVAOPTION": "1"}
        code, sortie = self.lancer(
            "--instance", "erp", "--config", self.config({"currency": "CAD"})
        )
        self.assertEqual(code, 0, sortie)
        self.assertIn(setup.t("Nothing to change."), sortie)
        # Une ligne de l'entité de l'instance l'emporte sur l'entité 0.
        self.sys.etat["consts"]["MAIN_MONNAIE"] = "EUR"
        code, sortie = self.lancer(
            "--instance",
            "erp",
            "--config",
            self.config({"currency": "CAD"}),
            "--dry-run",
        )
        self.assertIn('MAIN_MONNAIE: "EUR" → "CAD"', sortie)

    def test_underscore_names_count_and_parts_do_not(self):
        brut = {
            "MAIN_MODULE_SOCIETE": "1",
            "MAIN_MODULE_SOCIETE_TABS_0": "thirdparty:+onglet",
            "MAIN_MODULE_ZORGLUB_V2": "1",
            "MAIN_MODULE_ZORGLUB_V2_TRIGGERS": "1",
            "MAIN_MODULE_ZORGLUB_V2_HOOKS": '["main"]',
            "MAIN_MODULE_FACTURE": "0",
            "MAIN_MODULE_STOCK": "",
        }
        self.assertEqual(setup.active_modules(brut), ["societe", "zorglub_v2"])
        self.sys.etat["modules"] = brut
        code, sortie = self.lancer("--instance", "erp", "--show")
        self.assertEqual(code, 0, sortie)
        self.assertEqual(
            json.loads(sortie)["modules"], ["societe", "zorglub_v2"]
        )


if __name__ == "__main__":
    unittest.main()
