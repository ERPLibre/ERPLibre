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
- une devise inconnue de Dolibarr est refusée avant toute écriture ;
- chaque appel PHP refuse une entrée stdin illisible.
"""

import contextlib
import io
import json
import sys
import tempfile
import unittest
from pathlib import Path

RACINE = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(RACINE))

from script.dolibarr import setup  # noqa: E402

NOM = "L'Atelier « Ça » inc. ✓"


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

    def run(self, argv, env=None, stdin_path=None):
        recu = Path(stdin_path).read_text() if stdin_path else None
        self.appels.append((list(argv), recu))
        if "ERPLIBRE_SETUP_STATE" in " ".join(argv):
            demande = json.loads(recu or "{}").get("currencies", [])
            etat = dict(
                self.etat, currencies={d: d in self.devises for d in demande}
            )
            return 0, "bruit\nERPLIBRE_SETUP_STATE %s\n" % json.dumps(etat)
        return 0, "ERPLIBRE_SETUP_OK\n"

    def ecritures(self):
        return [
            a
            for a in self.appels
            if "ERPLIBRE_SETUP_STATE" not in " ".join(a[0])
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


class TestEntree(unittest.TestCase):
    def test_every_php_step_refuses_an_unreadable_stdin(self):
        lecture = "json_decode(trim(stream_get_contents(STDIN)), true)"
        self.assertEqual(setup._PHP_FUNCTIONS.count(lecture), 1)
        self.assertIn(
            "if (!is_array($in)) erplibre_fail(", setup._PHP_FUNCTIONS
        )
        for corps in (setup._PHP_STATE, setup._PHP_COUNTRY, setup._PHP_CONSTS):
            self.assertIn("$in = erplibre_input();", corps)
            # La seule lecture de stdin est celle de l'aide partagée.
            self.assertEqual(corps.count(lecture), 1)


class TestModulesActifs(Banc):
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
