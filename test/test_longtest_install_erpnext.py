#!/usr/bin/env python3
# © 2026 TechnoLibre (http://www.technolibre.ca)
# License AGPL-3.0 or later (http://www.gnu.org/licenses/agpl)
"""Le test long des VM ERPNext de développement et de production, sans VM.

Lui crée trois VM et prend jusqu'à trois heures ; ceux-ci gardent sa
forme en quelques secondes. Ce qu'ils tiennent :

- la création et l'installation sont celles du MENU, prises à
  install_tryton.py : « --app erpnext », clone de développement ou
  /opt/erplibre et accès web en production, les applications cochées dans
  la commande, la RAM du descripteur ;
- les sondes et la page sont celles du suivi, lues sur l'entrée qu'il
  écrit (web_target : tunnel en développement, HTTPS en production) ;
- ses règles pures : nom des VM, disposition, cookie de session, chemins
  REST, réglages, société, exercice, taxes et comptes de démonstration,
  applications installées, paquets Engine.IO et socket.io, ressources ;
- les refus de système passent par _qemu_run_spec sans rien créer ;
- il est dans long_test/, connu du verrou, du défaire et du menu, et
  « --dry-run » ne crée rien.
"""

import ast
import contextlib
import datetime
import io
import json
import os
import shutil
import socket
import sys
import tempfile
import unittest
import urllib.parse
from pathlib import Path
from unittest import mock

sys.argv = ["todo.py"]

RACINE = Path(__file__).resolve().parents[1]
SCRIPT = RACINE / "long_test/install_erpnext.py"
SRC = SCRIPT.read_text(encoding="utf-8")

sys.path.insert(0, str(RACINE))
sys.path.insert(0, str(RACINE / "long_test"))

import install_erpnext as erpnext_long  # noqa: E402
import install_tryton as tryton_long  # noqa: E402

from script.erpnext import demo_data  # noqa: E402


def _lignes():
    """Les lignes du modèle de taxes telles que demo_data les pose, sur
    deux comptes inventés."""
    return [
        {
            "description": description,
            "rate": taux,
            "account_head": f"{compte} - XY",
        }
        for description, taux, compte in demo_data.TAXES
    ]


def _comptes():
    return [
        {
            "name": f"{compte} - XY",
            "account_name": compte,
            "account_type": "Tax",
            "tax_rate": taux,
        }
        for _d, taux, compte in demo_data.TAXES
    ]


class LaPlace(unittest.TestCase):
    def test_it_is_executable_and_parses(self):
        self.assertTrue(os.access(SCRIPT, os.X_OK))
        ast.parse(SRC)

    def test_the_lock_the_undo_and_the_menu_know_it(self):
        import descente

        from script.todo.longtest_menu import SCRIPTS_DEFAISABLES

        self.assertIn("install_erpnext.py", descente.SCRIPTS)
        self.assertIn("install_erpnext.py", SCRIPTS_DEFAISABLES)

    def test_the_menu_dispatches_plan_and_run(self):
        sys.argv = ["todo.py"]
        from script.todo.todo import TODO

        todo = TODO.__new__(TODO)
        vus = []
        todo.fill_help_info = lambda choix: ""
        todo._longtest_run = lambda nom, args="", demander=None: vus.append(
            (nom, args)
        )
        with mock.patch(
            "script.todo.longtest_menu.click.prompt",
            side_effect=["19", "20", "0"],
        ):
            with contextlib.redirect_stdout(io.StringIO()):
                todo.prompt_execute_longtest()
        self.assertEqual(
            [("install_erpnext.py", "--dry-run"), ("install_erpnext.py", "")],
            vus,
        )

    def test_the_menu_labels_are_translated(self):
        from script.todo.todo_i18n import TRANSLATIONS

        for cle in (
            "ERPNext VMs (dev and prod): plan only (dry-run)",
            "ERPNext VMs (dev and prod): run it",
        ):
            with self.subTest(cle=cle):
                self.assertEqual({"fr", "en"}, set(TRANSLATIONS[cle]))


class LeCheminDuMenu(unittest.TestCase):
    def setUp(self):
        self.todo = erpnext_long.todo_menu()

    def spec(self, distro="debian", version="13", options=()):
        return erpnext_long.spec_de(
            [("long-erpnext-essai", distro, version, "amd64")],
            erpnext_long.bloc_installation(
                "develop", erpnext_long.MODE_DEV, options
            ),
        )

    def test_the_install_block_is_erpnext_development(self):
        bloc = erpnext_long.bloc_installation("develop")
        self.assertFalse(bloc["prod"])
        self.assertEqual("direct", bloc["access"])
        self.assertEqual("erpnext", bloc["app"])
        self.assertEqual(erpnext_long.SERIE, bloc["version"])
        self.assertIn("script/erpnext/install_native.py", bloc["cmd"])
        self.assertNotIn("--apps", bloc["cmd"])
        self.assertEqual(
            {"hrms": False, "crm": False, "payments": False}, bloc["options"]
        )
        self.assertFalse(bloc["monitor"])

    def test_the_ticked_apps_are_in_the_command_and_the_options(self):
        bloc = erpnext_long.bloc_installation(
            "develop", erpnext_long.MODE_DEV, ("hrms", "crm", "payments")
        )
        self.assertIn("--apps hrms,crm,payments", bloc["cmd"])
        self.assertEqual(
            {"hrms": True, "crm": True, "payments": True}, bloc["options"]
        )

    def test_every_target_has_its_checks(self):
        for cible in erpnext_long.CIBLES:
            with self.subTest(cible=cible.cle):
                self.assertIn(cible.mode, erpnext_long.PRODUCTION)
                methode = erpnext_long.VmEprouvee.CONTROLES[cible.mode]
                self.assertTrue(hasattr(erpnext_long.VmEprouvee, methode))
        self.assertEqual(
            ["debian13-dev", "ubuntu2404-dev", "ubuntu2404-prod"],
            [c.cle for c in erpnext_long.CIBLES],
        )
        self.assertEqual(set(erpnext_long.PRODUCTION), set(erpnext_long.ACCES))

    def test_one_target_ticks_every_optional_app(self):
        from script.todo.qemu_erp import erpnext as profil

        toutes = tuple(o.key for o in profil.APP_OPTIONS)
        avec = [c.cle for c in erpnext_long.CIBLES if c.options]
        self.assertEqual(["ubuntu2404-dev"], avec)
        self.assertEqual(
            toutes,
            next(c.options for c in erpnext_long.CIBLES if c.options),
        )

    def test_the_vm_memory_is_the_descriptor_minimum(self):
        """raise_app_ram n'a rien à relever : la VM a déjà la RAM que le
        descripteur demande, et c'est elle que la ligne de création
        porte."""
        from script.todo import qemu_erp
        from script.todo.qemu_erp import erpnext as profil

        self.assertEqual(profil.MIN_RAM_MB, erpnext_long.MEMOIRE_MO)
        spec = self.spec()
        self.assertEqual([], qemu_erp.raise_app_ram(spec))
        ligne = erpnext_long.argv_creation(self.todo, spec, True)
        self.assertIn(str(profil.MIN_RAM_MB), ligne)

    def test_the_production_access_is_one_erpnext_offers(self):
        from script.todo.qemu_erp import access
        from script.todo.qemu_erp import erpnext as profil

        mode = erpnext_long.ACCES[erpnext_long.MODE_PROD]
        self.assertEqual(access.SELF_SIGNED, mode)
        self.assertIn(mode, profil.APP.access_modes)

    def test_the_creation_line_is_the_menu_one(self):
        argv = erpnext_long.argv_creation(self.todo, self.spec(), True)
        self.assertNotEqual("sudo", argv[0])
        self.assertTrue(argv[0].endswith("deploy_qemu.py"))
        ligne = " ".join(argv)
        self.assertIn("--app erpnext", ligne)
        self.assertIn("--erplibre-dir ~/git/erplibre", ligne)
        self.assertNotIn("--web-access", ligne)
        # 20 Go, la marge d'ERPLibre et celle du descripteur.
        self.assertIn("--disk-size 40G", ligne)
        self.assertIn("--dry-run", argv)

    def test_a_real_creation_never_waits_for_a_password(self):
        argv = erpnext_long.argv_creation(self.todo, self.spec(), False)
        self.assertEqual(["sudo", "-n"], argv[:2])
        self.assertNotIn("--dry-run", argv)

    def test_the_install_is_the_development_clone(self):
        cmd = erpnext_long.commande_installation(self.todo, self.spec())
        self.assertIn("cd ~/git/erplibre && ", cmd)
        self.assertIn(erpnext_long.commande_erpnext(), cmd)
        self.assertNotIn("/opt/erplibre", cmd)
        self.assertNotIn("nginx", cmd)

    def test_the_install_carries_the_ticked_apps(self):
        apps = ("hrms", "crm", "payments")
        cmd = erpnext_long.commande_installation(
            self.todo, self.spec("ubuntu", "24.04", apps)
        )
        self.assertIn("--apps hrms,crm,payments", cmd)

    def test_the_menu_path_is_the_tryton_one(self):
        """Deux copies d'une chaîne d'installation divergent, et c'est la
        copie du test qui reste verte : la ligne de création, la commande
        et la machinerie de VM sont celles d'install_tryton.py."""
        self.assertIs(tryton_long.argv_creation, erpnext_long.argv_creation)
        self.assertIs(
            tryton_long.commande_installation,
            erpnext_long.commande_installation,
        )
        self.assertTrue(
            issubclass(erpnext_long.VmEprouvee, tryton_long.VmEprouvee)
        )
        self.assertTrue(issubclass(erpnext_long.Course, tryton_long.Course))
        self.assertNotIn("git clone", SRC)
        self.assertNotIn("install_native.py --", SRC)

    def test_the_vm_is_judged_on_the_erpnext_descriptor(self):
        """Les méthodes héritées lisent le descripteur par app() : le
        tunnel, l'identifiant et le port de gunicorn sont ceux d'ERPNext."""
        from script.todo.qemu_erp import erpnext as profil

        self.assertIs(profil.APP, erpnext_long.VmEprouvee.app())
        self.assertIsNot(
            tryton_long.VmEprouvee.app(), erpnext_long.VmEprouvee.app()
        )
        self.assertEqual(
            erpnext_long.DELAI_INSTALL, erpnext_long.VmEprouvee.DELAI_INSTALL
        )

    def test_the_development_page_is_the_monitor_tunnel(self):
        from script.todo import qemu_install_monitor as moniteur

        entree = tryton_long.entree_suivi(
            "vm-essai",
            "10.99.0.7",
            "compte",
            "",
            erpnext_long.commande_erpnext(("crm",)),
        )
        self.assertEqual("erpnext", entree["app"])
        self.assertNotIn("access", entree)
        argv, url = moniteur.web_target(entree)
        self.assertIn("18800:127.0.0.1:8000", argv)
        self.assertEqual(
            tryton_long.Origine("127.0.0.1", 18800, False),
            tryton_long.origine_de(url),
        )
        self.assertIn(
            "http://127.0.0.1:8000/", moniteur.guest_probe_argv(entree)[-1]
        )
        self.assertIn(
            "script/erpnext/run.py restart", moniteur.restart_cmd_for(entree)
        )

    def test_the_units_and_their_roles(self):
        unites = erpnext_long.unites_prod()
        self.assertEqual(7, len(unites))
        self.assertEqual("erplibre-erpnext-erpnext.service", unites[0])
        self.assertEqual(
            [
                "erpnext",
                "erpnext-socketio",
                "erpnext-worker-short",
                "erpnext-worker-long",
                "erpnext-schedule",
                "erpnext-redis-cache",
                "erpnext-redis-queue",
            ],
            [erpnext_long.role_unite(u) for u in unites],
        )
        self.assertEqual(
            "erplibre-erpnext-erpnext.service", erpnext_long.unite_instance()
        )


class LaProduction(unittest.TestCase):
    def setUp(self):
        self.todo = erpnext_long.todo_menu()
        self.bloc = erpnext_long.bloc_installation(
            "develop", erpnext_long.MODE_PROD
        )
        self.spec = erpnext_long.spec_de(
            [("long-erpnext-essai", "ubuntu", "24.04", "amd64")], self.bloc
        )

    def test_the_install_block_is_production_https_self_signed(self):
        from script.todo import qemu_erp

        self.assertTrue(self.bloc["prod"])
        self.assertEqual("selfsigned", self.bloc["access"])
        self.assertEqual("erpnext", self.bloc["app"])
        self.assertEqual([], qemu_erp.install_refusals(self.spec))

    def test_the_creation_line_is_the_production_one(self):
        ligne = " ".join(
            erpnext_long.argv_creation(self.todo, self.spec, True)
        )
        self.assertIn("--app erpnext", ligne)
        self.assertIn("--erplibre-dir /opt/erplibre", ligne)
        self.assertIn("--web-access selfsigned", ligne)

    def test_the_install_is_production_then_nginx(self):
        cmd = erpnext_long.commande_installation(self.todo, self.spec)
        self.assertIn("cd /opt/erplibre && ", cmd)
        self.assertIn("--mode prod --web proxy", cmd)
        self.assertIn("--erp erpnext --default_port_http 8000", cmd)
        self.assertIn("--default_port_websocket 9000", cmd)
        self.assertIn("openssl req -x509", cmd)
        self.assertLess(
            cmd.index("--mode prod"), cmd.index("--generate_nginx")
        )

    def test_the_page_is_https_on_the_vm_address(self):
        from script.todo import qemu_install_monitor as moniteur

        entree = tryton_long.entree_suivi(
            "vm-essai",
            "10.99.0.7",
            "compte",
            "",
            erpnext_long.commande_erpnext(),
            True,
            "selfsigned",
        )
        self.assertEqual("selfsigned", entree["access"])
        argv, url = moniteur.web_target(entree)
        self.assertIsNone(argv)
        self.assertEqual(
            tryton_long.Origine("10.99.0.7", 443, True),
            tryton_long.origine_de(url),
        )


class LesRegles(unittest.TestCase):
    def test_a_vm_name_names_its_target_and_its_run(self):
        self.assertEqual(
            "long-erpnext-ubuntu2404-dev-20990101-000000",
            erpnext_long.nom_vm("ubuntu2404-dev", "20990101-000000"),
        )

    def test_the_host_decides_parallel_or_one_at_a_time(self):
        m = erpnext_long
        ram = 2 * m.MEMOIRE_MO + m.MARGE_RAM_MO
        disque = 2 * m.DISQUE_ECRIT_GO + m.MARGE_DISQUE_GO
        coeurs = 2 * m.VCPUS
        self.assertEqual("parallele", m.disposition(coeurs, ram, disque, 2))
        self.assertEqual(
            "sequentiel", m.disposition(coeurs - 1, ram, disque, 2)
        )
        self.assertEqual(
            "sequentiel", m.disposition(coeurs, ram, disque - 1, 2)
        )
        self.assertEqual("", m.disposition(coeurs, m.MEMOIRE_MO, 999, 1))
        self.assertEqual("", m.disposition(coeurs, 99999, 1, 1))

    def test_the_session_cookie_is_read_among_several(self):
        """frappe pose plusieurs Set-Cookie : le sid se lit parmi eux, et
        la session anonyme ne compte pas."""
        entetes = [
            ("Content-Type", "application/json"),
            ("Set-Cookie", "sid=abc123def; Expires=Sat, 01 Jan 2099; Path=/"),
            ("Set-Cookie", "system_user=yes; Path=/"),
            ("Set-Cookie", "full_name=Administrator; Path=/"),
        ]
        self.assertEqual("abc123def", erpnext_long.sid_de(entetes))
        self.assertEqual(
            "", erpnext_long.sid_de([("Set-Cookie", "sid=Guest; Path=/")])
        )
        self.assertEqual("", erpnext_long.sid_de([]))
        self.assertEqual("", erpnext_long.sid_de(None))

    def test_a_resource_path_is_encoded(self):
        chemin = erpnext_long.url_ressource(
            "Sales Taxes and Charges Template",
            champs=("name",),
            filtres=(("title", "=", "Modèle (essai)"),),
            limite=5,
        )
        base, _sep, requete = chemin.partition("?")
        self.assertEqual(
            "/api/resource/Sales%20Taxes%20and%20Charges%20Template", base
        )
        lu = urllib.parse.parse_qs(requete)
        self.assertEqual(["name"], json.loads(lu["fields"][0]))
        self.assertEqual(
            [["title", "=", "Modèle (essai)"]], json.loads(lu["filters"][0])
        )
        self.assertEqual(["5"], lu["limit_page_length"])
        self.assertEqual(
            "/api/resource/Account/TPS%20%C3%A0%20payer%20-%20XY",
            erpnext_long.url_ressource("Account", "TPS à payer - XY"),
        )
        self.assertEqual(
            "/api/resource/System%20Settings/System%20Settings",
            erpnext_long.url_ressource("System Settings", "System Settings"),
        )

    def test_the_json_body_is_a_dict_or_nothing(self):
        self.assertEqual({"a": 1}, erpnext_long.json_de(b'{"a": 1}'))
        self.assertEqual({}, erpnext_long.json_de(b"[1]"))
        self.assertEqual({}, erpnext_long.json_de(b"<html>"))
        self.assertEqual({}, erpnext_long.json_de(b""))

    def test_the_system_settings_are_those_of_the_setup_wizard(self):
        bon = {"country": "Canada", "currency": "CAD", "language": "fr"}
        self.assertTrue(erpnext_long.reglages_conformes(bon))
        self.assertFalse(
            erpnext_long.reglages_conformes(dict(bon, language="en"))
        )
        self.assertFalse(
            erpnext_long.reglages_conformes(dict(bon, currency="USD"))
        )
        self.assertFalse(erpnext_long.reglages_conformes(None))

    def test_the_demo_company_is_in_cad_and_canada(self):
        bonne = {
            "name": demo_data.COMPANY_NAME,
            "default_currency": "CAD",
            "country": "Canada",
        }
        self.assertTrue(erpnext_long.societe_conforme([bonne]))
        self.assertFalse(
            erpnext_long.societe_conforme(
                [dict(bonne, default_currency="EUR")]
            )
        )
        self.assertFalse(
            erpnext_long.societe_conforme([dict(bonne, name="Autre")])
        )
        self.assertFalse(erpnext_long.societe_conforme([]))

    def test_the_fiscal_year_covers_the_day(self):
        jour = datetime.date(2099, 6, 15)
        couvre = [
            {"year_start_date": "2099-01-01", "year_end_date": "2099-12-31"}
        ]
        self.assertTrue(erpnext_long.exercice_couvre(couvre, jour))
        self.assertFalse(
            erpnext_long.exercice_couvre(couvre, datetime.date(2100, 1, 1))
        )
        self.assertFalse(erpnext_long.exercice_couvre([], jour))
        self.assertFalse(
            erpnext_long.exercice_couvre([{"year_start_date": None}], jour)
        )

    def test_the_demo_taxes_are_those_of_demo_data(self):
        lignes = _lignes()
        self.assertEqual([], erpnext_long.taxes_manquantes(lignes))
        premiere = demo_data.TAXES[0][0]
        self.assertEqual([premiere], erpnext_long.taxes_manquantes(lignes[1:]))
        faux = [dict(lignes[0], rate=6.0)] + lignes[1:]
        self.assertEqual([premiere], erpnext_long.taxes_manquantes(faux))
        self.assertEqual(
            {5.0, 9.975}, {taux for _d, taux, _c in demo_data.TAXES}
        )

    def test_the_demo_taxes_post_to_distinct_accounts(self):
        lignes = _lignes()
        self.assertTrue(erpnext_long.comptes_distincts(lignes))
        meme = [dict(lg, account_head="Commun - XY") for lg in lignes]
        self.assertFalse(erpnext_long.comptes_distincts(meme))
        self.assertFalse(erpnext_long.comptes_distincts(lignes[1:]))
        sans = [dict(lignes[0], account_head="")] + lignes[1:]
        self.assertFalse(erpnext_long.comptes_distincts(sans))

    def test_each_demo_tax_posts_to_its_own_tax_account(self):
        lignes, comptes = _lignes(), _comptes()
        self.assertEqual([], erpnext_long.taxes_mal_posees(lignes, comptes))
        premiere = demo_data.TAXES[0][0]
        pas_taxe = [dict(comptes[0], account_type="Payable")] + comptes[1:]
        self.assertEqual(
            [premiere], erpnext_long.taxes_mal_posees(lignes, pas_taxe)
        )
        autre_taux = [dict(comptes[0], tax_rate=0)] + comptes[1:]
        self.assertEqual(
            [premiere], erpnext_long.taxes_mal_posees(lignes, autre_taux)
        )
        self.assertEqual(
            [d for d, _t, _c in demo_data.TAXES],
            erpnext_long.taxes_mal_posees(lignes, []),
        )

    def test_the_installed_apps_follow_the_ticked_options(self):
        self.assertEqual(
            ["frappe", "erpnext"], erpnext_long.apps_attendues(())
        )
        self.assertEqual(
            ["frappe", "erpnext", "hrms", "crm", "payments"],
            erpnext_long.apps_attendues(("payments", "hrms", "crm")),
        )

    def test_the_engineio_handshake_is_read(self):
        ouverture = '0{"sid":"Ab12_cd","upgrades":["websocket"]}'
        self.assertEqual("Ab12_cd", erpnext_long.sid_eio(ouverture))
        self.assertEqual("Ab12_cd", erpnext_long.sid_eio(ouverture + "\x1e40"))
        self.assertEqual("", erpnext_long.sid_eio("4{}"))
        self.assertEqual("", erpnext_long.sid_eio("0pas du json"))
        self.assertEqual("", erpnext_long.sid_eio(""))

    def test_the_namespace_reply_is_read(self):
        espace = "erpnext.localhost"
        self.assertEqual(
            (True, "acceptée"),
            erpnext_long.connexion_espace(
                f'2\x1e40/{espace},{{"sid":"xyz"}}', espace
            ),
        )
        ok, detail = erpnext_long.connexion_espace(
            f'44/{espace},{{"message":"Invalid origin"}}', espace
        )
        self.assertFalse(ok)
        self.assertIn("Invalid origin", detail)
        self.assertEqual(
            (False, "aucune réponse"),
            erpnext_long.connexion_espace("2", espace),
        )
        self.assertFalse(
            erpnext_long.connexion_espace('40/autre,{"sid":"x"}', espace)[0]
        )

    def test_the_resources_are_read(self):
        sortie = "3915 2104 1532\n  12345M  40000M\n"
        self.assertEqual(
            {
                "ram_totale_mo": 3915,
                "ram_utilisee_mo": 2104,
                "ram_disponible_mo": 1532,
                "disque_utilise_mo": 12345,
                "disque_total_mo": 40000,
            },
            erpnext_long.ressources_de(sortie),
        )
        self.assertEqual({}, erpnext_long.ressources_de("erreur"))
        self.assertEqual({}, erpnext_long.ressources_de(""))
        self.assertIn("free -m", erpnext_long.RESSOURCES_CMD)
        self.assertIn("df -BM", erpnext_long.RESSOURCES_CMD)

    def test_a_closed_port_is_seen(self):
        with socket.socket() as s:
            s.bind(("127.0.0.1", 0))
            s.listen()
            port = s.getsockname()[1]
            self.assertTrue(erpnext_long.tcp_ouvert("127.0.0.1", port, 1))
        self.assertFalse(erpnext_long.tcp_ouvert("127.0.0.1", port, 1))

    def test_the_password_never_goes_to_the_log(self):
        """Le corps de /api/method/login porte le mot de passe : la
        connexion ne journalise ni lui ni la session."""
        import inspect

        src = inspect.getsource(erpnext_long.VmEprouvee.connexion)
        self.assertNotIn("_ajouter", src)
        self.assertNotIn("self.dire", src)
        src_lire = inspect.getsource(erpnext_long.VmEprouvee.lire)
        self.assertNotIn("_sid}", src_lire.split("_ajouter")[1])


class LesRefus(unittest.TestCase):
    def test_every_refused_system_is_refused_and_nothing_is_created(self):
        with contextlib.redirect_stdout(io.StringIO()):
            resultats = erpnext_long.refus_systemes(None)
        self.assertTrue(all(resultats.values()), resultats)
        self.assertLessEqual(
            {
                "refus-fedora-44-amd64",
                "refus-arch-latest-amd64",
                "refus-nixos-25.11-amd64",
                "refus-debian-12-amd64",
                "refus-ubuntu-22.04-amd64",
                "refus-debian-13-arm64",
                "refus-debian-13-amd64",
                "refus-ubuntu-24.04-amd64",
            },
            set(resultats),
        )

    def test_the_accepted_systems_are_the_targets(self):
        recus = {
            (d, v) for d, v, a, refuse in erpnext_long.SYSTEMES if not refuse
        }
        self.assertEqual(
            recus, {(c.distro, c.version) for c in erpnext_long.CIBLES}
        )


class LEssaiABlanc(unittest.TestCase):
    def _mener(self, *args):
        """Le script mené dans ce processus, sur un HOME vide. Rend (code,
        sortie, HOME). Pas de sous-processus : un install_erpnext.py vivant
        est, pour les « --detruire » des autres tests longs que le lanceur
        passe en parallèle, une descente en cours."""
        import descente

        maison = tempfile.mkdtemp(prefix="longtest-erpnext-")
        self.addCleanup(shutil.rmtree, maison, ignore_errors=True)
        sortie = io.StringIO()
        with (
            mock.patch.dict(os.environ, {"HOME": maison}),
            mock.patch.object(descente, "autre_descente", lambda: []),
            mock.patch.object(erpnext_long, "autre_descente", lambda: []),
            contextlib.redirect_stdout(sortie),
        ):
            code = erpnext_long.mener(list(args))
        return code, sortie.getvalue(), maison

    def test_it_creates_nothing_and_says_so(self):
        code, sortie, maison = self._mener("--dry-run", "--branche", "develop")
        self.assertEqual(0, code, sortie)
        self.assertIn("rien n'a été créé", sortie)
        self.assertIn("deploy_qemu.py", sortie)
        self.assertIn("--app erpnext", sortie)
        self.assertIn("long-erpnext-debian13-dev-", sortie)
        self.assertIn("long-erpnext-ubuntu2404-dev-", sortie)
        self.assertIn("long-erpnext-ubuntu2404-prod-", sortie)
        self.assertIn("applications hrms, crm, payments", sortie)
        self.assertIn("--web-access selfsigned", sortie)
        self.assertIn("--erplibre-dir /opt/erplibre", sortie)
        self.assertIn("production ubuntu2404-prod", sortie)
        self.assertNotIn("sudo -n", sortie)
        rapports = os.listdir(os.path.join(maison, ".erplibre/longtest"))
        self.assertTrue(
            [r for r in rapports if r.endswith("-dryrun.json")], rapports
        )
        self.assertFalse(
            [r for r in rapports if not r.endswith(("-dryrun.json", ".log"))],
            rapports,
        )

    def test_production_alone_does_not_need_the_tunnel_port(self):
        with mock.patch.object(erpnext_long, "port_libre", lambda _p: False):
            code, sortie, _m = self._mener(
                "--dry-run",
                "--branche",
                "develop",
                "--cibles",
                "ubuntu2404-prod",
            )
            self.assertEqual(0, code, sortie)
            self.assertNotIn("port local", sortie)
            self.assertNotIn("tunnel du suivi", sortie)
            self.assertNotIn("-dev-", sortie)
            code, sortie, _m = self._mener(
                "--dry-run", "--branche", "develop", "--cibles", "debian13-dev"
            )
        self.assertIn("port local 18800", sortie)
        self.assertIn("port local 9000", sortie)

    def test_an_unknown_target_is_refused(self):
        code, sortie, _m = self._mener("--dry-run", "--cibles", "fedora44")
        self.assertEqual(1, code)
        self.assertIn("cibles inconnues", sortie)


class LesDelais(unittest.TestCase):
    def test_the_restart_wait_covers_the_slowest_stop_then_the_ping(self):
        """run.py restart attend l'arrêt de chaque unité, au plus son
        TimeoutStopSec, puis le ping : le délai de la relance les couvre
        tous deux, pour qu'un ouvrier long qui finit son travail ne fasse
        pas échouer la course."""
        from script.erp_common import process
        from script.erpnext import run, units

        arrets = [units.WEB_STOP_SEC] + [a for _s, _q, a in units.WORKERS]
        self.assertEqual(max(arrets), erpnext_long.ARRET_MAX)
        self.assertGreaterEqual(
            erpnext_long.VmEprouvee.DELAI_RELANCE,
            max(arrets) + run.START_TRIES * (1 + process.HTTP_TIMEOUT),
        )

    def test_the_tunnel_delay_is_the_class_one(self):
        """VmEprouvee.tunnel lit DELAI_TUNNEL sur la classe : une
        sous-classe le change pour son tunnel."""
        self.assertFalse(hasattr(erpnext_long, "DELAI_TUNNEL"))
        self.assertEqual(
            tryton_long.DELAI_TUNNEL, erpnext_long.VmEprouvee.DELAI_TUNNEL
        )
        source = Path(tryton_long.__file__).read_text(encoding="utf-8")
        self.assertIn("port_ecoute(port, self.DELAI_TUNNEL)", source)


class LesTaxesLues(unittest.TestCase):
    def test_an_unexpected_answer_is_an_absent_template(self):
        """controler_taxes juge « absent » une réponse d'une autre forme
        au lieu de lever."""
        for donnees in (
            "texte",
            ["texte"],
            [None],
            [{"name": 7}],
            {"name": "x"},
            [],
            None,
        ):
            with self.subTest(donnees):
                vm = erpnext_long.VmEprouvee.__new__(erpnext_long.VmEprouvee)
                vues = {}
                vm.noter = lambda n, ok, _d="", v=vues: v.setdefault(n, ok)
                vm.lire = lambda _c, d=donnees: {"data": d}
                vm.controler_taxes()
                self.assertFalse(vues["demo-taxes"])

    def test_taxes_of_another_shape_are_ignored(self):
        vm = erpnext_long.VmEprouvee.__new__(erpnext_long.VmEprouvee)
        vues = {}
        vm.noter = lambda n, ok, _d="": vues.setdefault(n, ok)
        reponses = iter(
            [{"data": [{"name": "m"}]}, {"data": {"taxes": 5}}, {"data": []}]
        )
        vm.lire = lambda _c: next(reponses, {})
        vm.controler_taxes()
        self.assertFalse(vues["demo-taxes"])


class LeSocketio(unittest.TestCase):
    """controler_socketio joint socketio là où le bureau le joint."""

    def _vm(self, prod):
        vm = erpnext_long.VmEprouvee.__new__(erpnext_long.VmEprouvee)
        vm.prod = prod
        vm._sid = "jeton"
        vm.noter = lambda nom, ok, detail="": vues.setdefault(nom, ok)
        vues = {}
        vm.vues = vues
        page = (
            tryton_long.Origine("10.99.0.7", 443, True)
            if prod
            else tryton_long.Origine("127.0.0.1", 18800, False)
        )
        vm.origine = lambda: page
        return vm

    def _mener(self, vm):
        appels = []
        espace = erpnext_long.site_instance()

        def requete(origine, chemin, methode="GET", corps=None, entetes=None):
            appels.append((origine, chemin, methode, dict(entetes or {})))
            if "&sid=" not in chemin:
                return 200, [], b'0{"sid":"s1"}'
            if methode == "POST":
                return 200, [], b"ok"
            return 200, [], f"40/{espace},".encode()

        with mock.patch.object(erpnext_long, "requete_brute", requete):
            vm.controler_socketio()
        return appels

    def test_dev_goes_to_the_socketio_port_with_the_page_origin(self):
        vm = self._vm(prod=False)
        appels = self._mener(vm)
        for origine, _chemin, _m, entetes in appels:
            self.assertEqual(
                tryton_long.Origine("127.0.0.1", 9000, False), origine
            )
            self.assertEqual("http://127.0.0.1:18800", entetes["Origin"])
            self.assertEqual("sid=jeton", entetes["Cookie"])
        self.assertEqual(
            {"socketio-poignee": True, "socketio-espace": True}, vm.vues
        )

    def test_prod_goes_through_nginx_which_sets_the_origin(self):
        vm = self._vm(prod=True)
        appels = self._mener(vm)
        for origine, _chemin, _m, entetes in appels:
            self.assertEqual(
                tryton_long.Origine("10.99.0.7", 443, True), origine
            )
            self.assertNotIn("Origin", entetes)
        self.assertTrue(all(vm.vues.values()))


class LesOutils(unittest.TestCase):
    """La sauvegarde, la restauration et le bilan de chaque VM."""

    def test_the_commands_run_from_the_guest_clone(self):
        from script.todo.qemu_erp import pinned

        cd = pinned.cd_clone(
            erpnext_long._moniteur().EL_DIR, pinned.PROD_EL_DIR
        )
        for commande, attendu in (
            (
                erpnext_long.commande_sauvegarde(),
                "python3 script/erpnext/backup.py create --instance erpnext",
            ),
            (
                erpnext_long.commande_bilan(),
                "python3 script/erpnext/doctor.py --instance erpnext",
            ),
        ):
            self.assertEqual(cd + attendu, commande)

    def test_the_restore_confirms_forces_and_quotes_the_archive(self):
        commande = erpnext_long.commande_restauration("/x/a b.tar.gz")
        self.assertIn("script/erpnext/backup.py restore", commande)
        self.assertIn("--instance erpnext", commande)
        self.assertIn("--archive '/x/a b.tar.gz'", commande)
        self.assertTrue(
            commande.endswith("--confirm erpnext --force"), commande
        )

    def test_the_archive_is_read_whatever_the_language(self):
        for sortie in (
            "Backup written: /opt/erplibre/private/erpnext/backups/e/e-1.tar.gz",
            "Sauvegarde écrite : /home/u/b/e-20261222-081500.tar.gz\n",
        ):
            self.assertTrue(
                erpnext_long.archive_ecrite(sortie).endswith(".tar.gz")
            )

    def test_the_erpnext_check_replaces_the_tryton_one(self):
        self.assertIsNot(
            erpnext_long.VmEprouvee.controler_sauvegarde,
            tryton_long.VmEprouvee.controler_sauvegarde,
        )
        corps = ast.get_source_segment(
            SRC,
            next(
                n
                for n in ast.walk(ast.parse(SRC))
                if isinstance(n, ast.FunctionDef)
                and n.name == "controler_sauvegarde"
            ),
        )
        self.assertIn("DELAI_SAUVEGARDE", corps)
        self.assertNotIn("tryton", corps)

    def test_both_modes_check_backup_after_the_page_before_restart(self):
        for methode in ("controler_dev", "controler_prod"):
            with self.subTest(methode=methode):
                corps = ast.get_source_segment(
                    SRC,
                    next(
                        n
                        for n in ast.walk(ast.parse(SRC))
                        if isinstance(n, ast.FunctionDef) and n.name == methode
                    ),
                )
                page = corps.index("self.par_le_web(complet=True)")
                sauvegarde = corps.index("self.controler_sauvegarde()")
                relance = corps.index("self.relancer()")
                self.assertTrue(page < sauvegarde < relance)

    def test_a_published_commit_without_the_tools_is_said(self):
        with mock.patch.object(erpnext_long, "_git", return_value=""):
            self.assertEqual(
                list(erpnext_long.OUTILS),
                erpnext_long.outils_publies("0" * 40),
            )

    def test_the_tools_exist_in_the_checkout(self):
        for nom in erpnext_long.OUTILS:
            self.assertTrue((RACINE / "script" / "erpnext" / nom).exists())


class LeReadme(unittest.TestCase):
    def test_the_readme_documents_it_in_both_languages(self):
        base = (RACINE / "long_test/README.base.md").read_text(
            encoding="utf-8"
        )
        self.assertEqual(base.count("## install_erpnext.py"), 2)
        for nom in ("README.md", "README.fr.md"):
            with self.subTest(nom=nom):
                texte = (RACINE / "long_test" / nom).read_text(
                    encoding="utf-8"
                )
                self.assertIn("## install_erpnext.py", texte)


if __name__ == "__main__":
    unittest.main()
