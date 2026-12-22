#!/usr/bin/env python3
# © 2026 TechnoLibre (http://www.technolibre.ca)
# License AGPL-3.0 or later (http://www.gnu.org/licenses/agpl)
"""Bilan de santé d'une instance ERPNext.

Un système simulé répond pour systemctl, MariaDB, les ports, le disque,
nginx et le ping de frappe. Ce qui se garde :
- une instance saine : chaque vérification ok, code 0 ; le planificateur
  et nginx ne se vérifient qu'en production ;
- un service arrêté, un redis muet, une base absente, un site par défaut
  autre que celui de la fiche, un secrets.env lisible par d'autres : fail,
  code 1 ;
- un disque presque plein avertit puis échoue ;
- en production : planificateur coupé fail ; site_config.json lu par
  sudo -n stat, son silence avertit ; aucun site nginx vers le port : fail ;
- aucun mot de passe sur argv.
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

from erpnext_ops_bench import MDP_ADMIN_DB, Banc  # noqa: E402

from script.erpnext import doctor  # noqa: E402


class Bilan(Banc):
    def niveaux(self):
        return {
            r.key: r.level
            for r in doctor.check_instance(
                "demo", self.entree, self.pin, self.sys
            )
        }

    def lancer(self):
        return self.sortie_de(
            doctor.main,
            ["--instance", "demo"],
            root=str(self.racine),
            system=self.sys,
        )


class LigneDeCommande(Bilan):
    """Les refus de main, avant toute commande."""

    def lancer_avec(self, *argv):
        return self.sortie_de(
            doctor.main, list(argv), root=str(self.racine), system=self.sys
        )

    def casser_registre(self):
        registre = self.racine / "private" / "erpnext" / "instances.json"
        registre.write_text("{pas du json")

    def test_instance_inconnue(self):
        code, sortie = self.lancer_avec("--instance", "inconnue")
        self.assertEqual(code, 2)
        self.assertIn("inconnue", sortie)
        self.assertEqual(self.sys.appels, [])

    def test_registre_illisible(self):
        self.casser_registre()
        for argv in (["--instance", "demo"], ["--all"]):
            with self.subTest(argv=argv):
                code, sortie = self.lancer_avec(*argv)
                self.assertEqual(code, 2)
                self.assertIn("instances.json", sortie)
        self.assertEqual(self.sys.appels, [])


class EnDeveloppement(Bilan):
    def test_proprietaire_nomme(self):
        # Un fichier 0600 d'un autre compte : le message nomme le
        # propriétaire, pas un « mode 600, 600 attendu ».
        uid = os.getuid()
        with mock.patch.object(
            doctor.report.os, "getuid", return_value=uid + 1
        ):
            resultats = {
                r.key: r
                for r in doctor.check_instance(
                    "demo", self.entree, self.pin, self.sys
                )
            }
        for cle in ("secrets", "site_config"):
            with self.subTest(cle=cle):
                self.assertEqual(resultats[cle].level, "fail")
                self.assertIn(f"{uid}, {uid + 1}", resultats[cle].detail)
                self.assertNotIn("600", resultats[cle].detail)

    def test_base_sous_un_avertissement(self):
        self.sys.bruit = "sudo: unable to resolve host hote-invente\n"
        self.assertEqual(self.niveaux()["mariadb"], "ok")

    def test_tout_va(self):
        niveaux = self.niveaux()
        self.assertEqual(set(niveaux.values()), {"ok"}, niveaux)
        self.assertNotIn("scheduler", niveaux)
        self.assertNotIn("nginx", niveaux)
        code, sortie = self.lancer()
        self.assertEqual(code, 0, sortie)
        for argv in self.sys.argvs():
            self.assertFalse(any(MDP_ADMIN_DB in a for a in argv), argv)

    def test_service_arrete(self):
        self.sys.actif = False
        niveaux = self.niveaux()
        self.assertEqual(niveaux["services"], "fail")
        self.assertEqual(niveaux["served"], "fail")

    def test_redis_muet(self):
        self.sys.ports_ouverts = False
        self.assertEqual(self.niveaux()["redis"], "fail")

    def test_base_absente(self):
        self.sys.base_existe = False
        self.assertEqual(self.niveaux()["mariadb"], "fail")

    def test_site_par_defaut(self):
        self.common_conf.write_text(
            json.dumps({"default_site": "autre.localhost"})
        )
        self.assertEqual(self.niveaux()["default_site"], "fail")
        code, sortie = self.lancer()
        self.assertEqual(code, 1)

    def test_secrets_lisibles(self):
        (self.etat / "secrets.env").chmod(0o644)
        self.assertEqual(self.niveaux()["secrets"], "fail")

    def test_disque(self):
        self.sys.libre = 2 * 1024**3
        self.assertEqual(self.niveaux()["disk"], "warn")
        self.sys.libre = 100 * 1024**2
        self.assertEqual(self.niveaux()["disk"], "fail")


class EnProduction(Bilan):
    prod = True

    def setUp(self):
        super().setUp()
        self.sys.sites_nginx = ["/etc/nginx/sites-enabled/demo"]
        vrai_run = self.sys.run

        def run(argv, env=None, stdin_path=None):
            if argv[:4] == ["sudo", "-n", "stat", "-c"]:
                return 0, "600 erpnext_demo\n"
            return vrai_run(argv, env, stdin_path)

        self.sys.run = run

    def test_tout_va(self):
        niveaux = self.niveaux()
        self.assertEqual(set(niveaux.values()), {"ok"}, niveaux)
        self.assertIn("scheduler", niveaux)
        self.assertIn("nginx", niveaux)
        actifs = [a for a in self.sys.argvs() if "is-active" in a]
        self.assertGreaterEqual(len(actifs), 7)

    def test_planificateur_coupe(self):
        self.sys.planificateur = "0"
        self.assertEqual(self.niveaux()["scheduler"], "fail")

    def test_sans_nginx(self):
        self.sys.sites_nginx = []
        self.assertEqual(self.niveaux()["nginx"], "fail")

    def test_acces_direct_sans_nginx(self):
        self.entree["web"] = "direct"
        self.assertNotIn("nginx", self.niveaux())

    def test_site_config_sans_sudo(self):
        self.sys.run = self.sys.__class__.run.__get__(self.sys)
        self.sys.echecs["stat"] = (1, "sudo: a password is required")
        self.assertEqual(self.niveaux()["site_config"], "warn")


if __name__ == "__main__":
    unittest.main()
