#!/usr/bin/env python3
# © 2026 TechnoLibre (http://www.technolibre.ca)
# License AGPL-3.0 or later (http://www.gnu.org/licenses/agpl)
"""Le test long de l'accès web de production, sans VM.

Lui crée deux VM et prend une à deux heures ; ceux-ci gardent sa forme en
quelques secondes. Ce qu'ils tiennent :

- la création et l'installation sont celles du MENU : la ligne de
  _qemu_deploy_parts_for et la commande de _qemu_erplibre_remote_cmd, avec
  le kit nginx de l'hôte et l'option de chaque mode ;
- ses règles pures : nom des VM, disposition sur l'hôte, lecture du
  certificat, port de /websocket, web.base.url attendue ;
- les refus Let's Encrypt passent par _qemu_run_spec sans rien créer ;
- il est dans long_test/, connu du verrou et du défaire, et « --dry-run »
  ne crée rien.
"""

import ast
import contextlib
import io
import os
import shutil
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

sys.argv = ["todo.py"]

RACINE = Path(__file__).resolve().parents[1]
SCRIPT = RACINE / "long_test/qemu_web_access.py"
SRC = SCRIPT.read_text(encoding="utf-8")

sys.path.insert(0, str(RACINE))
sys.path.insert(0, str(RACINE / "long_test"))

import qemu_web_access as web  # noqa: E402

from script.todo.qemu_install import nginx_kit_b64  # noqa: E402


class LaPlace(unittest.TestCase):
    def test_it_lives_out_of_the_unit_runner(self):
        self.assertTrue(SCRIPT.exists())
        self.assertFalse(
            (RACINE / "test/test_qemu_web_access_long.py").exists()
        )

    def test_it_is_executable(self):
        """Le menu et le README l'appellent directement."""
        self.assertTrue(os.access(SCRIPT, os.X_OK))

    def test_it_parses(self):
        ast.parse(SRC)

    def test_the_lock_and_the_undo_know_it(self):
        """Deux tests longs se disputent la RAM, le disque et
        ~/.ssh/config ; le défaire du menu doit pouvoir le reprendre."""
        import descente

        from script.todo.longtest_menu import SCRIPTS_DEFAISABLES

        self.assertIn("qemu_web_access.py", descente.SCRIPTS)
        self.assertIn("qemu_web_access.py", SCRIPTS_DEFAISABLES)


class LeCheminDuMenu(unittest.TestCase):
    def setUp(self):
        self.todo = web.todo_menu()

    def spec(self, mode):
        return web.spec_de(
            ["long-web-essai"], web.bloc_installation("develop", mode)
        )

    def test_the_install_block_is_production_odoo_18(self):
        bloc = web.bloc_installation("develop", "http")
        self.assertTrue(bloc["prod"])
        self.assertEqual("http", bloc["access"])
        self.assertEqual("odoo", bloc["app"])
        self.assertEqual("18.0", bloc["version"])
        self.assertIn("install_odoo_18", bloc["cmd"])
        self.assertFalse(bloc["monitor"])

    def test_the_creation_line_is_the_menu_one(self):
        for mode in web.MODES_VM:
            with self.subTest(mode=mode):
                argv = web.argv_creation(self.todo, self.spec(mode), True)
                self.assertNotEqual("sudo", argv[0])
                self.assertTrue(argv[0].endswith("deploy_qemu.py"))
                ligne = " ".join(argv)
                self.assertIn(f"--web-access {mode}", ligne)
                self.assertIn("--erplibre-dir /opt/erplibre", ligne)
                self.assertIn("--dry-run", argv)

    def test_a_real_creation_never_waits_for_a_password(self):
        """Les VM avancent dans des fils sans terminal : sudo échoue plutôt
        que d'attendre une réponse que personne ne voit."""
        argv = web.argv_creation(self.todo, self.spec("http"), False)
        self.assertEqual(["sudo", "-n"], argv[:2])
        self.assertNotIn("--dry-run", argv)

    def test_the_install_carries_the_host_nginx_kit(self):
        """Le kit vient de l'hôte : l'invité clone une branche publiée qui
        peut ne pas porter les options du site."""
        options = {
            "selfsigned": "--redirect_any_host",
            "http": "--behind_tls_proxy",
        }
        for mode, option in options.items():
            with self.subTest(mode=mode):
                cmd = web.commande_installation(self.todo, self.spec(mode))
                self.assertIn(nginx_kit_b64(), cmd)
                self.assertIn(option, cmd)
                self.assertIn("/opt/erplibre", cmd)

    def test_the_update_line_is_the_guide_one(self):
        self.assertEqual(
            "git pull && make install_odoo_18",
            web.ligne_mise_a_jour(self.todo, web.commande_odoo()),
        )

    def test_no_install_chain_is_written_here(self):
        """Deux copies d'une chaîne d'installation divergent, et c'est la
        copie du test qui reste verte."""
        self.assertIn("_qemu_deploy_parts_for", SRC)
        self.assertIn("_qemu_erplibre_remote_cmd", SRC)
        self.assertNotIn("git clone", SRC)
        self.assertNotIn("deploy_nginx_and_certbot", SRC)


class LesRegles(unittest.TestCase):
    def test_a_vm_name_names_its_mode_and_its_run(self):
        self.assertEqual(
            "long-web-selfsigned-20990101-000000",
            web.nom_vm("selfsigned", "20990101-000000"),
        )

    def test_the_host_decides_parallel_or_one_at_a_time(self):
        ram = 2 * web.MEMOIRE_MO + web.MARGE_RAM_MO
        disque = 2 * web.DISQUE_ECRIT_GO + web.MARGE_DISQUE_GO
        coeurs = 2 * web.VCPUS
        self.assertEqual("parallele", web.disposition(coeurs, ram, disque, 2))
        self.assertEqual(
            "sequentiel", web.disposition(coeurs - 1, ram, disque, 2)
        )
        self.assertEqual(
            "sequentiel", web.disposition(coeurs, ram - 1, disque, 2)
        )
        self.assertEqual("", web.disposition(coeurs, web.MEMOIRE_MO, 999, 1))
        self.assertEqual("", web.disposition(coeurs, 99999, 1, 1))

    def test_the_certificate_is_read_in_both_openssl_forms(self):
        avant_3 = (
            "subject=CN = vm-essai\n"
            "X509v3 Subject Alternative Name: \n"
            "    DNS:vm-essai, IP Address:10.99.0.7\n"
        )
        depuis_3 = (
            "subject=CN=vm-essai\n"
            "X509v3 Subject Alternative Name:\n"
            "    DNS:vm-essai, IP Address:10.99.0.7\n"
        )
        for texte in (avant_3, depuis_3):
            with self.subTest(texte=texte):
                self.assertEqual(
                    ("vm-essai", ["DNS:vm-essai", "IP Address:10.99.0.7"]),
                    web.analyser_certificat(texte),
                )
        self.assertEqual(("", []), web.analyser_certificat(""))

    def test_the_websocket_port_follows_the_workers(self):
        self.assertEqual(8069, web.port_websocket_attendu("0"))
        self.assertEqual(8069, web.port_websocket_attendu(""))
        self.assertEqual(8069, web.port_websocket_attendu("n/a"))
        self.assertEqual(8072, web.port_websocket_attendu("2"))

    def test_the_websocket_upstream_is_read_from_nginx(self):
        site = (
            "upstream erplibre_vm {\n  server 127.0.0.1:8069;\n}\n"
            "upstream erplibre_vm_chat {\n  server 127.0.0.1:8072;\n}\n"
        )
        self.assertEqual(8072, web.port_websocket_du_site(site))
        self.assertEqual(0, web.port_websocket_du_site("server {}"))

    def test_the_expected_base_url(self):
        self.assertEqual(
            "https://10.99.0.7", web.base_attendue("https", "10.99.0.7")
        )
        self.assertEqual(
            "https://10.99.0.7:18480",
            web.base_attendue("https", "10.99.0.7", 18480),
        )

    def test_the_reset_value_is_one_odoo_cannot_produce(self):
        """Une lecture inchangée doit se voir : la valeur remise n'est pas
        une URL que nginx et Odoo puissent écrire."""
        self.assertNotIn(web.URL_REMISE, ("http://", "https://"))
        self.assertTrue(web.URL_REMISE.endswith(".invalid"))


class LesRefusLetsEncrypt(unittest.TestCase):
    def test_every_faulty_spec_is_refused_and_nothing_is_created(self):
        sortie = io.StringIO()
        with contextlib.redirect_stdout(sortie):
            resultats = web.refus_letsencrypt(None)
        self.assertTrue(resultats)
        self.assertTrue(all(resultats.values()), resultats)
        self.assertIn("le-valide", resultats)
        self.assertIn("le-domaine-partage", resultats)

    def test_the_invented_values_are_under_a_reserved_name(self):
        self.assertTrue(web.LE_DOMAINE.endswith(".test"))
        self.assertTrue(web.LE_COURRIEL.endswith(".test"))


class LEssaiABlanc(unittest.TestCase):
    def _mener(self, *args):
        """Le script mené dans ce processus, sur un HOME vide. Rend (code,
        sortie, HOME).

        Pas de sous-processus : un qemu_web_access.py vivant est, pour les
        « --detruire » des autres tests longs que le lanceur unitaire passe
        en parallèle, une descente en cours, et ils refusent alors de
        travailler. Le verrou entre descentes n'est pas le sujet ici :
        autre_descente n'y voit rien."""
        import descente

        maison = tempfile.mkdtemp(prefix="longtest-web-")
        self.addCleanup(shutil.rmtree, maison, ignore_errors=True)
        sortie = io.StringIO()
        with (
            mock.patch.dict(os.environ, {"HOME": maison}),
            mock.patch.object(descente, "autre_descente", lambda: []),
            mock.patch.object(web, "autre_descente", lambda: []),
            contextlib.redirect_stdout(sortie),
        ):
            code = web.mener(list(args))
        return code, sortie.getvalue(), maison

    def test_it_creates_nothing_and_says_so(self):
        code, sortie, maison = self._mener("--dry-run", "--branche", "develop")
        self.assertEqual(0, code, sortie)
        self.assertIn("rien n'a été créé", sortie)
        self.assertIn("deploy_qemu.py", sortie)
        self.assertIn("--web-access selfsigned", sortie)
        self.assertIn("--web-access http", sortie)
        self.assertNotIn("sudo -n", sortie)
        # Ses traces restent dans le HOME du test, sous un nom d'essai à
        # blanc : le défaire ne les prend jamais pour une course.
        rapports = os.listdir(os.path.join(maison, ".erplibre/longtest"))
        self.assertTrue(
            [r for r in rapports if r.endswith("-dryrun.json")], rapports
        )

    def test_the_dry_run_report_is_named_apart(self):
        """Un rapport d'essai à blanc n'a rien créé : le confondre avec un
        vrai ferait détruire d'après une liste vide."""
        self.assertIn("-dryrun.json", SRC)


class LeReadme(unittest.TestCase):
    def test_the_readme_documents_it_in_both_languages(self):
        """La source est le .base.md ; les deux .md en sont générés."""
        base = (RACINE / "long_test/README.base.md").read_text(
            encoding="utf-8"
        )
        self.assertEqual(base.count("## qemu_web_access.py"), 2)
        for nom in ("README.md", "README.fr.md"):
            with self.subTest(nom=nom):
                texte = (RACINE / "long_test" / nom).read_text(
                    encoding="utf-8"
                )
                self.assertIn("## qemu_web_access.py", texte)


if __name__ == "__main__":
    unittest.main()
