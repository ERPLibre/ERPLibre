#!/usr/bin/env python3
# © 2026 TechnoLibre (http://www.technolibre.ca)
# License AGPL-3.0 or later (http://www.gnu.org/licenses/agpl)
"""Monter une instance ERPNext aux étiquettes épinglées de sa série.

L'épinglage du banc nomme pour frappe une étiquette et un commit inventés,
plus récents que ceux des clones ; un système simulé joue git (checkout
déplace HEAD), bench, MariaDB et systemctl. Ce qui se garde :
- clones déjà à leurs commits : rien à faire, aucune sauvegarde ;
- un changement de série et une descente sont refusés avant tout ;
- la sauvegarde pre-upgrade précède l'arrêt ; seul le clone qui change
  reçoit son étiquette (fetch depuis upstream) et passe à son commit ;
  puis bench setup requirements, bench migrate, bench build --force
  (--production en production) et le départ des services, dans cet ordre ;
  le registre note ensuite les nouvelles étiquettes ;
- un HEAD qui ne porte pas le commit épinglé arrête la montée ;
- un échec revient aux commits gardés, refait l'environnement et les
  ressources, restaure la sauvegarde quand migrate a touché la base, et
  laisse le registre intact ; un clone qui ne revient pas laisse les
  services arrêtés, sans restauration ; une restauration de retour qui
  échoue, avant ou après son propre arrêt des services, les laisse
  arrêtés aussi, redis transitoires compris, et nomme la sauvegarde ;
- un ping muet au départ final laisse les unités démarrées : sur ces
  mêmes chemins, elles s'arrêtent avant le message qui les dit arrêtées ;
- --refresh-pin remet l'épinglage relevé sur un échec.
"""

import json
import sys
import unittest
from pathlib import Path
from unittest import mock

RACINE = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(RACINE))
sys.path.insert(0, str(RACINE / "test"))

from erpnext_ops_bench import Banc, bench_avec  # noqa: E402

from script.erpnext import pin as pin_tool  # noqa: E402
from script.erpnext import upgrade  # noqa: E402

DATE = "20261222-081500"
NOUVELLE = "v16.98.0"
COMMIT = "0123456789abcdef0123456789abcdef01234567"


class Monter(Banc):
    def setUp(self):
        super().setUp()
        self.ancien = self.head("frappe")
        self.epingler(NOUVELLE, COMMIT)

    def fichier_pin(self):
        return self.racine / "conf" / "supported_version_erpnext.json"

    def epingler(self, etiquette, commit, app="frappe"):
        donnees = json.loads(self.fichier_pin().read_text())
        serie = donnees["series"]["16"]
        ref = (
            serie[app] if app in ("frappe", "erpnext") else serie["apps"][app]
        )
        ref.update(tag=etiquette, commit=commit)
        self.fichier_pin().write_text(pin_tool.dump_pin(donnees) + "\n")

    def monter(self, *argv):
        return self.sortie_de(
            upgrade.main,
            ["--instance", "demo", *argv],
            root=str(self.racine),
            system=self.sys,
            now=lambda: DATE,
            sleep=lambda _s: None,
        )

    def indice(self, *mots):
        return self.sys.premier(bench_avec(*mots))

    def git(self, *mots):
        return [
            r
            for r in self.sys.reels()
            if r[:1] == ["git"] and all(m in r for m in mots)
        ]


class LigneDeCommande(Monter):
    """Les refus de main, avant toute commande."""

    def lancer(self, *argv):
        return self.sortie_de(
            upgrade.main,
            list(argv),
            root=str(self.racine),
            system=self.sys,
            now=lambda: DATE,
            sleep=lambda _s: None,
        )

    def casser_registre(self):
        registre = self.racine / "private" / "erpnext" / "instances.json"
        registre.write_text("{pas du json")

    def test_instance_inconnue(self):
        code, sortie = self.lancer("--instance", "inconnue")
        self.assertEqual(code, 2)
        self.assertIn("inconnue", sortie)
        self.assertEqual(self.sys.appels, [])
        self.assertEqual(self.head("frappe"), self.ancien)

    def test_registre_illisible(self):
        self.casser_registre()
        code, sortie = self.lancer("--instance", "demo")
        self.assertEqual(code, 2)
        self.assertIn("instances.json", sortie)
        self.assertEqual(self.sys.appels, [])
        self.assertEqual(self.head("frappe"), self.ancien)


class Gardes(Monter):
    def test_rien_a_faire(self):
        self.epingler(self.pin["frappe"]["tag"], self.ancien)
        code, sortie = self.monter()
        self.assertEqual(code, 0, sortie)
        self.assertEqual(self.sys.appels, [])

    def test_autre_serie(self):
        code, sortie = self.monter("--series", "17")
        self.assertEqual(code, 1)
        self.assertIn("17", sortie)
        self.assertEqual(self.sys.appels, [])

    def test_pas_de_descente(self):
        self.entree["frappe_version"] = "v16.99.0"
        self.ecrire_registre({"demo": self.entree})
        code, sortie = self.monter()
        self.assertEqual(code, 1)
        self.assertIn("v16.99.0", sortie)
        self.assertEqual(self.sys.appels, [])

    def test_sauvegarde_ratee(self):
        self.sys.echecs["--backup-path-db"] = (1, "disque plein inventé")
        code, sortie = self.monter()
        self.assertEqual(code, 1)
        self.assertEqual(self.git("checkout"), [])
        self.assertTrue(self.sys.actif)


class EnDeveloppement(Monter):
    def test_montee_dans_l_ordre(self):
        code, sortie = self.monter()
        self.assertEqual(code, 0, sortie)
        self.assertEqual(self.head("frappe"), COMMIT)
        self.assertEqual(
            self.git("fetch"),
            [
                [
                    "git",
                    "-C",
                    str(self.bench / "apps" / "frappe"),
                    "fetch",
                    "--depth",
                    "1",
                    "upstream",
                    "tag",
                    NOUVELLE,
                ]
            ],
        )
        self.assertEqual(len(self.git("checkout")), 1)
        ordre = [
            self.indice("backup"),
            self.sys.premier(lambda a: "stop" in a),
            self.sys.premier(lambda a: "checkout" in a),
            self.indice("setup", "requirements"),
            self.indice("migrate"),
            self.indice("build", "--force"),
            self.sys.premier(
                lambda a: "start" in a and "erplibre-erpnext-demo.service" in a
            ),
        ]
        self.assertNotIn(None, ordre)
        self.assertEqual(ordre, sorted(ordre))
        self.assertNotIn(
            "--production", self.sys.appel(bench_avec("build"))["argv"]
        )
        self.assertEqual(self.registre()["demo"]["frappe_version"], NOUVELLE)
        self.assertTrue(
            (self.sauvegardes() / f"demo-pre-upgrade-{DATE}.tar.gz").exists()
        )

    def test_head_verifie(self):
        self.sys.git_bouge = False
        code, sortie = self.monter()
        self.assertEqual(code, 1)
        self.assertIn(COMMIT, sortie)
        self.assertIsNone(self.indice("migrate"))
        self.assertTrue(self.sys.actif)
        self.assertEqual(
            self.registre()["demo"]["frappe_version"],
            self.pin["frappe"]["tag"],
        )

    def test_echec_avant_migrate(self):
        self.sys.echecs["requirements"] = (1, "dépendance inventée")
        self.sys.echecs_uniques = True
        code, sortie = self.monter()
        self.assertEqual(code, 1)
        self.assertEqual(self.head("frappe"), self.ancien)
        self.assertIsNone(self.indice("restore"))
        self.assertIsNotNone(self.indice("build"))
        self.assertTrue(self.sys.actif)

    def test_echec_de_migrate_restaure(self):
        self.sys.echecs["migrate"] = (1, "correctif inventé")
        self.sys.echecs_uniques = True
        code, sortie = self.monter()
        self.assertEqual(code, 1)
        self.assertEqual(self.head("frappe"), self.ancien)
        argv = self.sys.appel(bench_avec("restore"))["argv"]
        self.assertTrue(argv[argv.index("restore") + 1].endswith(".sql.gz"))
        self.assertTrue(self.sys.actif)
        self.assertEqual(
            self.registre()["demo"]["frappe_version"],
            self.pin["frappe"]["tag"],
        )

    def test_clone_qui_ne_revient_pas(self):
        self.sys.echecs["migrate"] = (1, "correctif inventé")
        self.sys.echecs_uniques = True
        vrai_run = self.sys.run

        def run(argv, env=None, stdin_path=None):
            if "checkout" in argv and self.ancien in argv:
                return 1, "objet introuvable"
            return vrai_run(argv, env, stdin_path)

        self.sys.run = run
        code, sortie = self.monter()
        self.assertEqual(code, 1)
        self.assertIn(self.ancien, sortie)
        self.assertIsNone(self.indice("restore"))
        self.assertFalse(self.sys.actif)

    def redis_transitoires_arretes(self):
        """Vrai quand le dernier appel qui touche aux redis transitoires
        les arrête."""
        touches = [
            a
            for a in self.sys.argvs()
            if any("-ops-" in x for x in a) or "systemd-run" in a
        ]
        return bool(touches) and "stop" in touches[-1]

    def test_restauration_de_retour_qui_echoue(self):
        self.sys.echecs["migrate"] = (1, "correctif inventé")
        self.sys.echecs["--non-interactive"] = (1, "restauration inventée")
        self.sys.echecs_uniques = True
        code, sortie = self.monter()
        self.assertEqual(code, 1)
        self.assertIsNotNone(self.indice("restore"))
        self.assertIn(
            f"demo-pre-upgrade-{DATE}.tar.gz", sortie.splitlines()[-1]
        )
        self.assertFalse(self.sys.actif)
        self.assertTrue(self.redis_transitoires_arretes())

    def test_retour_qui_echoue_avant_son_arret(self):
        self.sys.echecs["migrate"] = (1, "correctif inventé")
        self.sys.echecs_uniques = True
        vrai_run = self.sys.run

        def run(argv, env=None, stdin_path=None):
            if any("pre-restore-" in a for a in argv):
                return 1, "disque plein inventé"
            return vrai_run(argv, env, stdin_path)

        self.sys.run = run
        code, sortie = self.monter()
        self.assertEqual(code, 1)
        self.assertIsNone(self.indice("restore"))
        self.assertIn(
            f"demo-pre-upgrade-{DATE}.tar.gz", sortie.splitlines()[-1]
        )
        self.assertFalse(self.sys.actif)
        self.assertTrue(self.redis_transitoires_arretes())

    def test_clone_qui_ne_revient_pas_arrete_les_redis(self):
        self.sys.echecs["migrate"] = (1, "correctif inventé")
        self.sys.echecs_uniques = True
        vrai_run = self.sys.run

        def run(argv, env=None, stdin_path=None):
            if "checkout" in argv and self.ancien in argv:
                return 1, "objet introuvable"
            return vrai_run(argv, env, stdin_path)

        self.sys.run = run
        self.monter()
        self.assertTrue(self.redis_transitoires_arretes())

    def ping_muet(self):
        """Le site ne répond plus au ping, unités démarrées ou non."""
        self.sys.http_get = lambda url: ""

    def test_ping_muet_et_clone_qui_ne_revient_pas(self):
        self.ping_muet()
        vrai_run = self.sys.run

        def run(argv, env=None, stdin_path=None):
            if "checkout" in argv and self.ancien in argv:
                return 1, "objet introuvable"
            return vrai_run(argv, env, stdin_path)

        self.sys.run = run
        code, sortie = self.monter()
        self.assertEqual(code, 1)
        self.assertIsNone(self.indice("restore"))
        depart = self.sys.premier(
            lambda a: "start" in a and "erplibre-erpnext-demo.service" in a
        )
        self.assertIsNotNone(depart)
        self.assertFalse(self.sys.actif)
        self.assertIn(self.ancien, sortie.splitlines()[-1])

    def test_ping_muet_et_retour_qui_echoue_avant_son_arret(self):
        self.ping_muet()
        vrai_run = self.sys.run

        def run(argv, env=None, stdin_path=None):
            if any("pre-restore-" in a for a in argv):
                return 1, "disque plein inventé"
            return vrai_run(argv, env, stdin_path)

        self.sys.run = run
        code, sortie = self.monter()
        self.assertEqual(code, 1)
        self.assertIsNone(self.indice("restore"))
        self.assertEqual(self.head("frappe"), self.ancien)
        self.assertFalse(self.sys.actif)
        self.assertIn(
            f"demo-pre-upgrade-{DATE}.tar.gz", sortie.splitlines()[-1]
        )

    def test_ping_muet_et_retour_dont_le_depart_echoue(self):
        self.ping_muet()
        code, sortie = self.monter()
        self.assertEqual(code, 1)
        self.assertIsNotNone(self.indice("restore"))
        self.assertFalse(self.sys.actif)
        self.assertTrue(self.redis_transitoires_arretes())

    def test_epinglage_releve_remis(self):
        texte = self.fichier_pin().read_text()

        def releve(root, series, net, apply):
            self.epingler("v16.97.0", "f" * 40)
            return 0

        self.sys.echecs["build"] = (1, "construction inventée")
        with mock.patch.object(pin_tool, "cmd_update", releve):
            code, sortie = self.monter("--refresh-pin")
        self.assertEqual(code, 1)
        self.assertEqual(self.fichier_pin().read_text(), texte)


class EnProduction(Monter):
    prod = True

    def test_production(self):
        code, sortie = self.monter()
        self.assertEqual(code, 0, sortie)
        build = self.sys.appel(bench_avec("build"))["argv"]
        self.assertIn("--production", build)
        self.assertEqual(build[:3], ["sudo", "-u", "erpnext_demo"])
        checkout = self.sys.appel(lambda a: "checkout" in a)["argv"]
        self.assertEqual(checkout[:3], ["sudo", "-u", "erpnext_demo"])
        temoin = json.loads((self.etat / "assets.json").read_text())
        self.assertEqual(temoin["frappe"], NOUVELLE)
        self.assertTrue(self.sys.actif)

    def test_ping_muet_arrete_les_unites_de_frappe(self):
        self.sys.http_get = lambda url: ""
        vrai_run = self.sys.run

        def run(argv, env=None, stdin_path=None):
            if "checkout" in argv and self.ancien in argv:
                return 1, "objet introuvable"
            return vrai_run(argv, env, stdin_path)

        self.sys.run = run
        code, _sortie = self.monter()
        self.assertEqual(code, 1)
        self.assertFalse(self.sys.actif)
        arrets = [
            a
            for a in self.sys.argvs()
            if a[:3] == ["sudo", "systemctl", "stop"]
        ]
        self.assertEqual(len(arrets), 2)
        self.assertFalse(any("redis" in u for u in arrets[-1]))


if __name__ == "__main__":
    unittest.main()
