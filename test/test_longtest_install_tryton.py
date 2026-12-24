#!/usr/bin/env python3
# © 2026 TechnoLibre (http://www.technolibre.ca)
# License AGPL-3.0 or later (http://www.gnu.org/licenses/agpl)
"""Le test long des VM Tryton de développement et de production, sans VM.

Lui crée trois VM et prend jusqu'à une heure et demie ; ceux-ci gardent sa
forme en quelques secondes. Ce qu'ils tiennent :

- la création et l'installation sont celles du MENU : la ligne de
  _qemu_deploy_parts_for (« --app tryton », clone de développement ou
  /opt/erplibre et accès web en production) et la commande de
  _qemu_erplibre_remote_cmd ;
- les sondes et la page sont celles du suivi, lues sur l'entrée qu'il
  écrit (web_target : tunnel en développement, HTTPS en production) ;
- ses règles pures : nom des VM, disposition, mot de passe lu, décodage du
  JSON-RPC de trytond, taxes, comptes et exercice de démonstration ;
- les refus de système passent par _qemu_run_spec sans rien créer ;
- la sauvegarde, la restauration et le bilan passent par backup.py et
  doctor.py du clone de l'invité, après la page et avant la relance, dans
  les deux modes ; le chemin de l'archive se lit dans leur sortie ;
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
import sys
import tempfile
import unittest
from decimal import Decimal
from pathlib import Path
from unittest import mock

sys.argv = ["todo.py"]

RACINE = Path(__file__).resolve().parents[1]
SCRIPT = RACINE / "long_test/install_tryton.py"
SRC = SCRIPT.read_text(encoding="utf-8")

sys.path.insert(0, str(RACINE))
sys.path.insert(0, str(RACINE / "long_test"))

import install_tryton as tryton_long  # noqa: E402

from script.tryton import demo_data  # noqa: E402


class LaPlace(unittest.TestCase):
    def test_it_is_executable_and_parses(self):
        self.assertTrue(os.access(SCRIPT, os.X_OK))
        ast.parse(SRC)

    def test_the_lock_the_undo_and_the_menu_know_it(self):
        """Deux tests longs se disputent la RAM, le disque et
        ~/.ssh/config ; le défaire du menu doit pouvoir le reprendre."""
        import descente

        from script.todo.longtest_menu import SCRIPTS_DEFAISABLES

        self.assertIn("install_tryton.py", descente.SCRIPTS)
        self.assertIn("install_tryton.py", SCRIPTS_DEFAISABLES)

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
            side_effect=["17", "18", "0"],
        ):
            with contextlib.redirect_stdout(io.StringIO()):
                todo.prompt_execute_longtest()
        self.assertEqual(
            [("install_tryton.py", "--dry-run"), ("install_tryton.py", "")],
            vus,
        )


class LeCheminDuMenu(unittest.TestCase):
    def setUp(self):
        self.todo = tryton_long.todo_menu()

    def spec(self, distro="debian", version="13"):
        return tryton_long.spec_de(
            [("long-tryton-essai", distro, version, "amd64")],
            tryton_long.bloc_installation("develop"),
        )

    def test_the_install_block_is_tryton_development(self):
        bloc = tryton_long.bloc_installation("develop")
        self.assertFalse(bloc["prod"])
        self.assertEqual("direct", bloc["access"])
        self.assertEqual("tryton", bloc["app"])
        self.assertEqual(tryton_long.SERIE, bloc["version"])
        self.assertIn("script/tryton/install_native.py", bloc["cmd"])
        self.assertFalse(bloc["monitor"])

    def test_every_target_has_its_checks(self):
        """Un mode de plus (la production) est une entrée de plus : chaque
        mode d'une cible a sa case Production et ses contrôles."""
        for cible in tryton_long.CIBLES:
            with self.subTest(cible=cible.cle):
                self.assertIn(cible.mode, tryton_long.PRODUCTION)
                methode = tryton_long.VmEprouvee.CONTROLES[cible.mode]
                self.assertTrue(hasattr(tryton_long.VmEprouvee, methode))
        self.assertEqual(
            ["debian13-dev", "ubuntu2404-dev", "ubuntu2404-prod"],
            [c.cle for c in tryton_long.CIBLES],
        )
        self.assertEqual(set(tryton_long.PRODUCTION), set(tryton_long.ACCES))

    def test_the_production_access_is_one_tryton_offers(self):
        from script.todo.qemu_erp import access
        from script.todo.qemu_erp import tryton as profil

        mode = tryton_long.ACCES[tryton_long.MODE_PROD]
        self.assertEqual(access.SELF_SIGNED, mode)
        self.assertIn(mode, profil.APP.access_modes)

    def test_the_creation_line_is_the_menu_one(self):
        argv = tryton_long.argv_creation(self.todo, self.spec(), True)
        self.assertNotEqual("sudo", argv[0])
        self.assertTrue(argv[0].endswith("deploy_qemu.py"))
        ligne = " ".join(argv)
        self.assertIn("--app tryton", ligne)
        self.assertIn("--erplibre-dir ~/git/erplibre", ligne)
        self.assertNotIn("--web-access", ligne)
        self.assertIn("--dry-run", argv)

    def test_a_real_creation_never_waits_for_a_password(self):
        argv = tryton_long.argv_creation(self.todo, self.spec(), False)
        self.assertEqual(["sudo", "-n"], argv[:2])
        self.assertNotIn("--dry-run", argv)

    def test_the_install_is_the_development_clone(self):
        cmd = tryton_long.commande_installation(self.todo, self.spec())
        self.assertIn("cd ~/git/erplibre && ", cmd)
        self.assertIn(tryton_long.commande_tryton(), cmd)
        self.assertNotIn("/opt/erplibre", cmd)
        self.assertNotIn("nginx", cmd)

    def test_no_install_chain_is_written_here(self):
        """Deux copies d'une chaîne d'installation divergent, et c'est la
        copie du test qui reste verte."""
        for appel in (
            "_qemu_deploy_parts_for",
            "_qemu_erplibre_remote_cmd",
            "guest_probe_argv",
            "guest_tunnel_argv",
            "restart_cmd_for",
            "credentials_cmd",
        ):
            with self.subTest(appel=appel):
                self.assertIn(appel, SRC)
        self.assertNotIn("git clone", SRC)
        self.assertNotIn("install_native.py --", SRC)

    def test_the_development_page_is_the_monitor_tunnel(self):
        from script.todo import qemu_install_monitor as moniteur

        entree = tryton_long.entree_suivi(
            "vm-essai",
            "10.99.0.7",
            "compte",
            "",
            tryton_long.commande_tryton(),
        )
        self.assertNotIn("access", entree)
        argv, url = moniteur.web_target(entree)
        self.assertIn("18000:127.0.0.1:8000", argv)
        self.assertEqual(
            tryton_long.Origine("127.0.0.1", 18000, False),
            tryton_long.origine_de(url),
        )

    def test_the_monitor_entry_names_tryton(self):
        """Les sondes du suivi lisent l'ERP sur l'entrée : sans « app »,
        elles sonderaient Odoo sur 8069."""
        from script.todo import qemu_install_monitor as moniteur

        entree = tryton_long.entree_suivi(
            "vm-essai",
            "10.99.0.7",
            "compte",
            "/chemin/cle",
            tryton_long.commande_tryton(),
        )
        self.assertEqual("tryton", entree["app"])
        sonde = moniteur.guest_probe_argv(entree)
        self.assertIn("compte@10.99.0.7", sonde)
        self.assertIn("http://127.0.0.1:8000/", sonde[-1])
        tunnel = moniteur.guest_tunnel_argv(entree)
        self.assertIn("18000:127.0.0.1:8000", tunnel)
        # « restart-relance-vraiment » tient par construction : la relance
        # du suivi passe par run.py restart, qui remplace le processus même
        # quand le serveur répond déjà.
        self.assertIn(
            "script/tryton/run.py restart", moniteur.restart_cmd_for(entree)
        )
        self.assertNotIn("run.py start", moniteur.restart_cmd_for(entree))


class LaProduction(unittest.TestCase):
    def setUp(self):
        self.todo = tryton_long.todo_menu()
        self.bloc = tryton_long.bloc_installation(
            "develop", tryton_long.MODE_PROD
        )
        self.spec = tryton_long.spec_de(
            [("long-tryton-essai", "ubuntu", "24.04", "amd64")], self.bloc
        )

    def test_the_install_block_is_production_https_self_signed(self):
        self.assertTrue(self.bloc["prod"])
        self.assertEqual("selfsigned", self.bloc["access"])
        self.assertEqual("tryton", self.bloc["app"])
        self.assertEqual(tryton_long.commande_tryton(), self.bloc["cmd"])
        from script.todo import qemu_erp

        self.assertEqual([], qemu_erp.install_refusals(self.spec))

    def test_the_creation_line_is_the_production_one(self):
        ligne = " ".join(tryton_long.argv_creation(self.todo, self.spec, True))
        self.assertIn("--app tryton", ligne)
        self.assertIn("--erplibre-dir /opt/erplibre", ligne)
        self.assertIn("--web-access selfsigned", ligne)

    def test_the_install_is_production_then_nginx(self):
        cmd = tryton_long.commande_installation(self.todo, self.spec)
        self.assertIn("cd /opt/erplibre && ", cmd)
        self.assertIn("--mode prod --web proxy", cmd)
        self.assertIn("--erp tryton --default_port_http 8000", cmd)
        self.assertIn("openssl req -x509", cmd)
        self.assertLess(
            cmd.index("--mode prod"), cmd.index("--generate_nginx")
        )

    def test_the_page_is_https_on_the_vm_address(self):
        """Le suivi ouvre la VM de production par nginx sur son adresse,
        sans tunnel : c'est là que le test joint sao et JSON-RPC."""
        from script.todo import qemu_install_monitor as moniteur

        entree = tryton_long.entree_suivi(
            "vm-essai",
            "10.99.0.7",
            "compte",
            "",
            tryton_long.commande_tryton(),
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
        # La sonde du suivi reste dans l'invité : gunicorn y écoute sur la
        # boucle locale, au port du descripteur.
        self.assertIn(
            "http://127.0.0.1:8000/", moniteur.guest_probe_argv(entree)[-1]
        )
        self.assertIn(
            "script/tryton/run.py restart", moniteur.restart_cmd_for(entree)
        )

    def test_the_production_units_are_the_three_system_ones(self):
        serveur, cron, worker = tryton_long.unites_prod()
        self.assertEqual("erplibre-tryton-tryton.service", serveur)
        self.assertTrue(cron.endswith("-cron.service"))
        self.assertTrue(worker.endswith("-worker.service"))
        self.assertNotIn(tryton_long.unite_instance(), (cron, worker))


class LesOutils(unittest.TestCase):
    """La sauvegarde, la restauration et le bilan de chaque VM."""

    def test_the_commands_run_from_the_guest_clone(self):
        from script.todo.qemu_erp import pinned

        cd = pinned.cd_clone(
            tryton_long._moniteur().EL_DIR, pinned.PROD_EL_DIR
        )
        for commande, attendu in (
            (
                tryton_long.commande_sauvegarde(),
                "python3 script/tryton/backup.py create --instance tryton",
            ),
            (
                tryton_long.commande_bilan(),
                "python3 script/tryton/doctor.py --instance tryton",
            ),
        ):
            self.assertEqual(cd + attendu, commande)

    def test_the_restore_confirms_forces_and_quotes_the_archive(self):
        commande = tryton_long.commande_restauration("/x/a b.tar.gz")
        self.assertIn("backup.py restore --instance tryton", commande)
        self.assertIn("--archive '/x/a b.tar.gz'", commande)
        self.assertTrue(
            commande.endswith("--confirm tryton --force"), commande
        )

    def test_the_archive_is_read_whatever_the_language(self):
        for sortie in (
            "Backup written: /opt/erplibre/private/tryton/backups/t/t-1.tar.gz",
            "Sauvegarde écrite : /home/u/b/t-20261222-081500.tar.gz\n",
        ):
            self.assertTrue(
                tryton_long.archive_ecrite(sortie).endswith(".tar.gz")
            )
        self.assertEqual("", tryton_long.archive_ecrite("Impossible"))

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
        with mock.patch.object(tryton_long, "_git", return_value=""):
            self.assertEqual(
                ["backup.py", "restore.py", "doctor.py"],
                tryton_long.outils_publies("0" * 40),
            )


class LesRegles(unittest.TestCase):
    def test_a_vm_name_names_its_target_and_its_run(self):
        self.assertEqual(
            "long-tryton-ubuntu2404-dev-20990101-000000",
            tryton_long.nom_vm("ubuntu2404-dev", "20990101-000000"),
        )

    def test_the_host_decides_parallel_or_one_at_a_time(self):
        m = tryton_long
        ram = 2 * m.MEMOIRE_MO + m.MARGE_RAM_MO
        disque = 2 * m.DISQUE_ECRIT_GO + m.MARGE_DISQUE_GO
        coeurs = 2 * m.VCPUS
        self.assertEqual("parallele", m.disposition(coeurs, ram, disque, 2))
        self.assertEqual(
            "sequentiel", m.disposition(coeurs - 1, ram, disque, 2)
        )
        self.assertEqual(
            "sequentiel", m.disposition(coeurs, ram - 1, disque, 2)
        )
        self.assertEqual("", m.disposition(coeurs, m.MEMOIRE_MO, 999, 1))
        self.assertEqual("", m.disposition(coeurs, 99999, 1, 1))

    def test_the_password_is_read_after_its_label(self):
        sortie = "Identifiant : admin\nMot de passe : Abc123xyz\n"
        self.assertEqual(
            "Abc123xyz",
            tryton_long.mot_de_passe_de(sortie, "Mot de passe :"),
        )
        self.assertEqual(
            "", tryton_long.mot_de_passe_de("Mot de passe :", "Mot de passe :")
        )
        self.assertEqual(
            "", tryton_long.mot_de_passe_de("Pas de fichier", "Password:")
        )
        self.assertEqual("", tryton_long.mot_de_passe_de("", "Password:"))

    def test_the_password_label_is_the_descriptor_one(self):
        """La commande affiche l'étiquette traduite par le même t() que
        celui dont le test la relit."""
        from script.todo import qemu_erp
        from script.todo.qemu_erp import tryton

        self.assertIn(qemu_erp.t("Password:"), tryton.credentials_cmd())

    def test_the_trytond_json_is_decoded(self):
        texte = json.dumps(
            {
                "result": [
                    {"rate": {"__class__": "Decimal", "decimal": "0.05"}},
                    {
                        "start_date": {
                            "__class__": "date",
                            "year": 2099,
                            "month": 1,
                            "day": 2,
                        }
                    },
                ]
            }
        )
        lu = json.loads(texte, object_hook=tryton_long.decoder_tryton)
        self.assertEqual(Decimal("0.05"), lu["result"][0]["rate"])
        self.assertEqual(
            datetime.date(2099, 1, 2), lu["result"][1]["start_date"]
        )
        jour = datetime.date(2099, 3, 4)
        self.assertEqual(
            jour,
            tryton_long.decoder_tryton(tryton_long.date_tryton(jour)),
        )

    def test_the_session_header(self):
        import base64

        entete = tryton_long.jeton_session("admin", 1, "jeton")
        self.assertTrue(entete.startswith("Session "))
        self.assertEqual(b"admin:1:jeton", base64.b64decode(entete.split()[1]))

    def test_the_demo_taxes_are_those_of_demo_data(self):
        lues = [
            {"name": nom, "rate": Decimal(str(taux)) + Decimal("0.0000")}
            for nom, taux, _code, _compte in demo_data.TAXES
        ]
        self.assertEqual([], tryton_long.taxes_manquantes(lues))
        premier = demo_data.TAXES[0][0]
        self.assertEqual([premier], tryton_long.taxes_manquantes(lues[1:]))
        faux = [dict(lues[0], rate=Decimal("0.06"))] + lues[1:]
        self.assertEqual([premier], tryton_long.taxes_manquantes(faux))
        self.assertEqual(
            {Decimal("0.05"), Decimal("0.09975")},
            {taux for _n, taux, _c, _a in demo_data.TAXES},
        )

    def test_each_demo_tax_posts_to_its_own_account(self):
        lues = [
            {"name": nom, "invoice_account.": {"code": code, "id": i}}
            for i, (nom, _t, code, _a) in enumerate(demo_data.TAXES)
        ]
        self.assertEqual([], tryton_long.taxes_mal_posees(lues))
        self.assertEqual(
            2, len({code for _n, _t, code, _a in demo_data.TAXES})
        )
        partage = [
            dict(t, **{"invoice_account.": {"code": "6.3.6"}}) for t in lues
        ]
        self.assertEqual(
            [nom for nom, *_r in demo_data.TAXES],
            tryton_long.taxes_mal_posees(partage),
        )

    def test_the_demo_taxes_post_to_distinct_accounts(self):
        noms = [nom for nom, *_r in demo_data.TAXES]
        lues = [
            {"name": nom, "invoice_account": 40 + i}
            for i, nom in enumerate(noms)
        ]
        self.assertTrue(tryton_long.comptes_taxes_distincts(lues))
        meme = [dict(t, invoice_account=40) for t in lues]
        self.assertFalse(tryton_long.comptes_taxes_distincts(meme))
        self.assertFalse(tryton_long.comptes_taxes_distincts(lues[1:]))
        sans = [dict(lues[0], invoice_account=None)] + lues[1:]
        self.assertFalse(tryton_long.comptes_taxes_distincts(sans))
        self.assertFalse(tryton_long.comptes_taxes_distincts([]))

    def test_the_template_code_is_read_in_its_xml_id(self):
        self.assertEqual(
            "5.1.1",
            tryton_long.code_modele("account.account_template_5_1_1_fr"),
        )
        self.assertEqual(
            "6.3.0", tryton_long.code_modele("account_template_6_3_0_fr")
        )
        self.assertEqual(
            "", tryton_long.code_modele("account.account_type_template_fr")
        )
        self.assertEqual("", tryton_long.code_modele(""))
        self.assertEqual("5.1.1", tryton_long.code_charges_attendu())

    def test_the_expense_account_is_an_income_statement_expense(self):
        """2.2.1 porte le type « Dépenses » dans le plan : seul le code et
        le relevé du type distinguent le vrai compte de charges."""
        bon = {
            "code": "5.1.1",
            "type.": {"statement": "income", "expense": True},
        }
        self.assertTrue(tryton_long.compte_charges_conforme(bon))
        self.assertFalse(
            tryton_long.compte_charges_conforme(dict(bon, code="2.2.1"))
        )
        bilan = {"statement": "balance", "expense": True}
        self.assertFalse(
            tryton_long.compte_charges_conforme(dict(bon, **{"type.": bilan}))
        )
        self.assertFalse(tryton_long.compte_charges_conforme({}))
        self.assertFalse(tryton_long.compte_charges_conforme(None))

    def test_an_origin_is_read_in_a_page_url(self):
        o = tryton_long.origine_de
        self.assertEqual(
            tryton_long.Origine("127.0.0.1", 18000, False),
            o("http://127.0.0.1:18000/"),
        )
        self.assertEqual(
            tryton_long.Origine("10.99.0.7", 443, True),
            o("https://10.99.0.7/"),
        )
        self.assertEqual(
            tryton_long.Origine("10.99.0.7", 80, False), o("http://10.99.0.7")
        )
        self.assertIsNone(o("ftp://10.99.0.7/"))
        self.assertIsNone(o(""))

    def test_the_fiscal_year_covers_the_day(self):
        jour = datetime.date(2099, 6, 15)
        couvre = [
            {
                "start_date": datetime.date(2099, 1, 1),
                "end_date": datetime.date(2099, 12, 31),
            }
        ]
        self.assertTrue(tryton_long.exercice_couvre(couvre, jour))
        self.assertFalse(
            tryton_long.exercice_couvre(couvre, datetime.date(2100, 1, 1))
        )
        self.assertFalse(tryton_long.exercice_couvre([], jour))
        self.assertFalse(
            tryton_long.exercice_couvre([{"start_date": None}], jour)
        )

    def test_a_taken_port_is_seen(self):
        import socket

        with socket.socket() as s:
            s.bind(("127.0.0.1", 0))
            s.listen()
            port = s.getsockname()[1]
            self.assertFalse(tryton_long.port_libre(port))
            self.assertTrue(tryton_long.port_ecoute(port, 0))
        self.assertFalse(tryton_long.port_ecoute(port, 0))


class LesRefus(unittest.TestCase):
    def test_every_refused_system_is_refused_and_nothing_is_created(self):
        with contextlib.redirect_stdout(io.StringIO()):
            resultats = tryton_long.refus_systemes(None)
        self.assertTrue(all(resultats.values()), resultats)
        attendus = {
            "refus-fedora-44-amd64",
            "refus-arch-latest-amd64",
            "refus-nixos-25.11-amd64",
            "refus-debian-12-amd64",
            "refus-ubuntu-22.04-amd64",
            "refus-debian-13-amd64",
            "refus-ubuntu-24.04-amd64",
        }
        self.assertLessEqual(attendus, set(resultats))

    def test_the_accepted_systems_are_the_targets(self):
        recus = {
            (d, v) for d, v, a, refuse in tryton_long.SYSTEMES if not refuse
        }
        self.assertEqual(
            recus, {(c.distro, c.version) for c in tryton_long.CIBLES}
        )


class LEssaiABlanc(unittest.TestCase):
    def _mener(self, *args):
        """Le script mené dans ce processus, sur un HOME vide. Rend (code,
        sortie, HOME). Pas de sous-processus : un install_tryton.py vivant
        est, pour les « --detruire » des autres tests longs que le lanceur
        passe en parallèle, une descente en cours."""
        import descente

        maison = tempfile.mkdtemp(prefix="longtest-tryton-")
        self.addCleanup(shutil.rmtree, maison, ignore_errors=True)
        sortie = io.StringIO()
        with (
            mock.patch.dict(os.environ, {"HOME": maison}),
            mock.patch.object(descente, "autre_descente", lambda: []),
            mock.patch.object(tryton_long, "autre_descente", lambda: []),
            contextlib.redirect_stdout(sortie),
        ):
            code = tryton_long.mener(list(args))
        return code, sortie.getvalue(), maison

    def test_it_creates_nothing_and_says_so(self):
        code, sortie, maison = self._mener("--dry-run", "--branche", "develop")
        self.assertEqual(0, code, sortie)
        self.assertIn("rien n'a été créé", sortie)
        self.assertIn("deploy_qemu.py", sortie)
        self.assertIn("--app tryton", sortie)
        self.assertIn("long-tryton-debian13-dev-", sortie)
        self.assertIn("long-tryton-ubuntu2404-dev-", sortie)
        self.assertIn("long-tryton-ubuntu2404-prod-", sortie)
        self.assertIn("--web-access selfsigned", sortie)
        self.assertIn("--erplibre-dir /opt/erplibre", sortie)
        self.assertIn("production ubuntu2404-prod", sortie)
        self.assertNotIn("sudo -n", sortie)
        rapports = os.listdir(os.path.join(maison, ".erplibre/longtest"))
        self.assertTrue(
            [r for r in rapports if r.endswith("-dryrun.json")], rapports
        )

    def test_production_alone_does_not_need_the_tunnel_port(self):
        """Une course sans VM de développement n'ouvre pas de tunnel : le
        port local du suivi pris ne la bloque pas."""
        with mock.patch.object(tryton_long, "port_libre", lambda _p: False):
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
        self.assertIn("port local", sortie)

    def test_an_unknown_target_is_refused(self):
        code, sortie, _m = self._mener("--dry-run", "--cibles", "fedora44")
        self.assertEqual(1, code)
        self.assertIn("cibles inconnues", sortie)


class LeReadme(unittest.TestCase):
    def test_the_readme_documents_it_in_both_languages(self):
        base = (RACINE / "long_test/README.base.md").read_text(
            encoding="utf-8"
        )
        self.assertEqual(base.count("## install_tryton.py"), 2)
        for nom in ("README.md", "README.fr.md"):
            with self.subTest(nom=nom):
                texte = (RACINE / "long_test" / nom).read_text(
                    encoding="utf-8"
                )
                self.assertIn("## install_tryton.py", texte)


if __name__ == "__main__":
    unittest.main()


class LaSerie(unittest.TestCase):
    """lib_erp_vm.en_serie : une VM réussie est défaite avant la suivante,
    et une VM qui ne tient plus sur le disque de l'hôte n'est pas créée."""

    class Vm:
        def __init__(self, nom, ok=True):
            self.etat = {"nom": nom, "echec": "", "controles": {}}
            self.ok = ok
            self.menee = False
            self.dits = []

        def mener(self):
            self.menee = True
            self.etat["controles"]["installation"] = self.ok
            return self.etat

        def dire(self, texte):
            self.dits.append(texte)

        def echouer(self, etape):
            self.etat["echec"] = self.etat["echec"] or etape
            return False

    def setUp(self):
        import lib_erp_vm

        self.lib = lib_erp_vm
        self.banc = mock.Mock(gabarit=tryton_long.GABARIT, nom_base="t")
        self.defaites = []
        p = mock.patch.object(
            lib_erp_vm,
            "defaire_la_course",
            lambda c, j, b, noms=None: self.defaites.append(noms) or [],
        )
        p.start()
        self.addCleanup(p.stop)
        self.besoin = (
            tryton_long.GABARIT.disque_ecrit_go
            + tryton_long.GABARIT.marge_disque_go
        )

    def courir(self, vms, libre, garder=False):
        with mock.patch.object(
            self.lib, "capacite_hote", lambda: (16, 99999, libre)
        ):
            return self.lib.en_serie(self.banc, None, vms, None, garder)

    def test_une_vm_reussie_est_defaite_avant_la_suivante(self):
        vms = [self.Vm("a"), self.Vm("b"), self.Vm("c")]
        self.courir(vms, self.besoin)
        # La dernière reste au défaire final de la course.
        self.assertEqual(self.defaites, [{"a"}, {"b"}])
        self.assertTrue(all(vm.menee for vm in vms))

    def test_garder_ne_defait_rien(self):
        self.courir([self.Vm("a"), self.Vm("b")], self.besoin, garder=True)
        self.assertEqual(self.defaites, [])

    def test_une_vm_en_echec_reste_pour_l_inspection(self):
        self.courir([self.Vm("a", ok=False), self.Vm("b")], self.besoin)
        self.assertEqual(self.defaites, [])

    def test_sans_place_la_vm_suivante_n_est_pas_creee(self):
        vms = [self.Vm("a", ok=False), self.Vm("b")]
        etats = self.courir(vms, self.besoin - 1)
        self.assertTrue(vms[0].menee)
        self.assertFalse(vms[1].menee)
        self.assertEqual(etats[1]["echec"], "disque insuffisant")
        self.assertIn("VM non créée", vms[1].dits[0])


class LeRapport(unittest.TestCase):
    """Course.ecrire garde le rapport précédent entier quand le nouveau ne
    s'écrit pas, et ne lève pas sur un disque plein."""

    def test_un_disque_plein_laisse_le_rapport_precedent(self):
        with tempfile.TemporaryDirectory() as d:
            course = tryton_long.Course.__new__(tryton_long.Course)
            course.chemin = os.path.join(d, "r.json")
            course.verrou = __import__("threading").Lock()
            course.rapport = {"etages": [{"nom": "a"}]}
            course.ecrire()
            course.rapport = {"etages": [{"nom": "a"}, {"nom": "b"}]}
            reel = json.dump

            def plein(*a, **k):
                raise OSError(28, "No space left on device")

            with mock.patch.object(
                tryton_long.json, "dump", plein
            ), contextlib.redirect_stderr(io.StringIO()):
                course.ecrire()
            self.assertIs(json.dump, reel)
            with open(course.chemin, encoding="utf-8") as fh:
                self.assertEqual(json.load(fh), {"etages": [{"nom": "a"}]})
            self.assertEqual(os.listdir(d), ["r.json"])
