#!/usr/bin/env python3
# © 2026 TechnoLibre (http://www.technolibre.ca)
# License AGPL-3.0 or later (http://www.gnu.org/licenses/agpl)
"""Bilan de santé d'une instance Tryton, système simulé.

Ce qui se garde :
- une instance saine rend 0, chaque vérification à ok ;
- un service tombé, une base injoignable ou à une autre série, un port
  muet, des secrets trop ouverts, un disque plein font échouer le bilan ;
- un trytond en retard sur l'épinglage avertit sans échouer ;
- la base se joint comme trytond la joint : le compte de l'instance par
  TCP, son mot de passe dans l'environnement, jamais sur argv ;
- en production derrière nginx, nginx actif et un site vers le port ;
  trytond.conf se vérifie par « sudo -n », qui ne demande jamais de mot
  de passe, et un refus avertit.
"""

import json
import os
import sys
import unittest
from pathlib import Path
from unittest import mock

RACINE = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(RACINE))
sys.path.insert(0, str(RACINE / "test"))

from tryton_ops_bench import MDP_BASE, Banc, Systeme  # noqa: E402

from script.erp_common import archive as common_archive  # noqa: E402
from script.erp_common.native import PROBE_VERSIONS  # noqa: E402
from script.tryton import doctor, lib_tryton  # noqa: E402


class Sonde(Systeme):
    def __init__(self, pin):
        super().__init__()
        self.series = "8.0"
        self.versions = {"trytond": pin["trytond"], "proteus": "8.0.3"}
        self.versions.update({f"trytond_{m}": "8.0.2" for m in pin["modules"]})
        self.versions["gunicorn"] = pin["gunicorn"]
        self.ouvert = True
        self.libre = 50 * 1024**3
        self.sites = ["/etc/nginx/sites-enabled/erplibre"]
        self.stat = "640 root tryton_demo"

    def run(self, argv, env=None, stdin_path=None):
        code, out = super().run(argv, env=env, stdin_path=stdin_path)
        if code:
            return code, out
        if PROBE_VERSIONS in argv:
            noms = argv[argv.index(PROBE_VERSIONS) + 1 :]
            return 0, json.dumps(
                {n: self.versions[n] for n in noms if n in self.versions}
            )
        if "ir_configuration" in " ".join(argv):
            return 0, self.series + "\n"
        if argv[:3] == ["sudo", "-n", "stat"]:
            return 0, self.stat + "\n"
        return 0, out

    def port_open(self, port):
        return self.ouvert

    def disk_free(self, path):
        return self.libre

    def nginx_sites(self, port):
        return self.sites


class Bilan(Banc):
    def setUp(self):
        super().setUp()
        self.pin = lib_tryton.read_pin(str(self.racine))
        self.sys = Sonde(self.pin)
        self.sao.mkdir(parents=True, exist_ok=True)
        (self.sao / "index.html").write_text("<html></html>")
        (self.sao / "package.json").write_text(
            json.dumps({"version": self.pin["sao_version"]})
        )
        jquery = self.sao / "node_modules" / "jquery" / "dist" / "jquery.js"
        jquery.parent.mkdir(parents=True)
        jquery.write_text("")
        self.outils = self.tmp / "outils"
        (self.outils / "downloads").mkdir(parents=True)
        self.archive_sao = (
            self.outils
            / "downloads"
            / f"tryton-sao-{self.pin['sao_version']}.tgz"
        )
        self.archive_sao.write_bytes(b"sao")
        self.pin_sao = common_archive.sha256_file(self.archive_sao)

    def bilan(self):
        # L'empreinte de l'archive de sao factice remplace celle de
        # l'épinglage, que seule la vraie archive porterait.
        fichier = self.racine / lib_tryton.PIN_JSON
        data = json.loads(fichier.read_text())
        data["series"]["8.0"]["sao"]["sha256"] = self.pin_sao
        fichier.write_text(json.dumps(data))
        return self.sortie_de(
            doctor.main,
            ["--instance", "demo"],
            root=str(self.racine),
            system=self.sys,
            tools=str(self.outils),
        )

    def resultats(self):
        pin = lib_tryton.read_pin(str(self.racine))
        return {
            r.key: r
            for r in doctor.check_instance(
                "demo", self.entree, pin, self.sys, str(self.outils)
            )
        }


class TestSaine(Bilan):
    def test_a_healthy_instance_passes(self):
        code, sortie = self.bilan()
        self.assertEqual(code, 0, sortie)
        niveaux = {r.key: r.level for r in self.resultats().values()}
        self.assertEqual(set(niveaux.values()), {"ok"}, niveaux)
        self.assertNotIn("nginx", niveaux)

    def test_the_database_is_joined_like_trytond(self):
        self.bilan()
        base = self.sys.appel(lambda a: "ir_configuration" in " ".join(a))
        self.assertEqual(
            base["argv"][:5], ["psql", "-h", "127.0.0.1", "-U", "tryton_demo"]
        )
        self.assertEqual(base["env"], {"PGPASSWORD": MDP_BASE})
        self.assertNotIn(MDP_BASE, " ".join(base["argv"]))


class TestLigneDeCommande(Bilan):
    """Les refus de main, avant toute commande."""

    def lancer(self, *argv):
        return self.sortie_de(
            doctor.main,
            list(argv),
            root=str(self.racine),
            system=self.sys,
            tools=str(self.outils),
        )

    def test_an_unknown_instance_is_refused(self):
        code, sortie = self.lancer("--instance", "inconnue")
        self.assertEqual(code, 2)
        self.assertIn("inconnue", sortie)
        self.assertEqual(self.sys.appels, [])

    def test_an_unreadable_registry_is_refused(self):
        registre = self.racine / "private" / "tryton" / "instances.json"
        registre.write_text("{pas du json")
        for argv in (["--instance", "demo"], ["--all"]):
            with self.subTest(argv=argv):
                code, sortie = self.lancer(*argv)
                self.assertEqual(code, 2)
                self.assertIn("instances.json", sortie)
        self.assertEqual(self.sys.appels, [])


class TestEchecs(Bilan):
    def test_a_secrets_file_without_db_password_fails_without_psql(self):
        (self.etat / "secrets.env").write_text("ADMIN_PASSWORD=x\n")
        r = self.resultats()["database"]
        self.assertEqual(r.level, "fail")
        self.assertIn("DB_PASSWORD", r.detail)
        self.assertIsNone(self.sys.premier(lambda a: a[0] == "psql"))

    def test_psql_never_prompts_for_a_password(self):
        self.bilan()
        base = self.sys.appel(lambda a: "ir_configuration" in " ".join(a))
        self.assertIn("--no-password", base["argv"])

    def test_a_file_of_another_owner_names_the_owner(self):
        uid = os.getuid()
        with mock.patch.object(
            doctor.report.os, "getuid", return_value=uid + 1
        ):
            r = self.resultats()
        for cle in ("secrets", "conf"):
            with self.subTest(cle=cle):
                self.assertEqual(r[cle].level, "fail")
                self.assertIn(f"{uid}, {uid + 1}", r[cle].detail)
                self.assertNotIn("600", r[cle].detail)

    def test_a_stopped_service_fails(self):
        self.sys.actif = False
        self.bilan()
        self.assertEqual(self.resultats()["services"].level, "fail")
        self.assertEqual(self.resultats()["served"].level, "fail")

    def test_another_database_series_fails(self):
        self.sys.series = "7.0"
        self.bilan()
        r = self.resultats()["database"]
        self.assertEqual(r.level, "fail")
        self.assertIn("7.0", r.detail)

    def test_an_unreachable_database_fails(self):
        self.sys.echecs = {"psql": (2, "connection refused")}
        code, _s = self.bilan()
        self.assertEqual(code, 1)
        self.assertEqual(self.resultats()["database"].level, "fail")

    def test_a_silent_port_fails(self):
        self.sys.ouvert = False
        self.bilan()
        self.assertEqual(self.resultats()["port"].level, "fail")

    def test_open_secrets_fail(self):
        (self.etat / "secrets.env").chmod(0o644)
        self.bilan()
        self.assertEqual(self.resultats()["secrets"].level, "fail")

    def test_a_full_disk_fails_a_low_one_warns(self):
        self.sys.libre = 100 * 1024**2
        self.bilan()
        self.assertEqual(self.resultats()["disk"].level, "fail")
        self.sys.libre = 1024**3
        self.assertEqual(self.resultats()["disk"].level, "warn")

    def test_a_trytond_behind_the_pin_warns(self):
        self.sys.versions["trytond"] = "8.0.14"
        code, _s = self.bilan()
        self.assertEqual(code, 0)
        self.assertEqual(self.resultats()["versions"].level, "warn")


class TestProduction(Bilan):
    prod = True

    def test_nginx_and_the_conf_are_checked(self):
        code, sortie = self.bilan()
        self.assertEqual(code, 0, sortie)
        r = self.resultats()
        self.assertEqual(r["nginx"].level, "ok")
        self.assertEqual(r["conf"].level, "ok")
        self.assertIn(
            ["sudo", "-n", "stat", "-c", "%a %U %G", str(self.config)],
            self.sys.argvs(),
        )

    def test_no_site_to_the_port_fails(self):
        self.sys.sites = []
        self.bilan()
        self.assertEqual(self.resultats()["nginx"].level, "fail")

    def test_sudo_refused_warns_on_the_conf(self):
        self.sys.echecs = {"-n": (1, "sudo: a password is required")}
        self.bilan()
        self.assertEqual(self.resultats()["conf"].level, "warn")

    def test_a_wrong_conf_owner_fails(self):
        self.sys.stat = "644 root root"
        self.bilan()
        self.assertEqual(self.resultats()["conf"].level, "fail")

    def test_direct_web_has_no_nginx_check(self):
        self.entree["web"] = "direct"
        self.assertNotIn("nginx", self.resultats())


if __name__ == "__main__":
    unittest.main()
