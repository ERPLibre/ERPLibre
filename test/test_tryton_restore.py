#!/usr/bin/env python3
# © 2026 TechnoLibre (http://www.technolibre.ca)
# License AGPL-3.0 or later (http://www.gnu.org/licenses/agpl)
"""Restaurer une sauvegarde sur une instance Tryton inscrite.

L'archive est écrite par backup.py avec le système simulé, puis restaurée
par lui ; le dossier de données est vrai. Ce qui se garde :
- rien ne s'écrase sans --confirm égal au nom, ni une base existante sans
  --force ; avec --force, une sauvegarde de sûreté vient d'abord ;
- une archive altérée (empreinte), d'une autre série, plus récente que
  l'instance, d'une version illisible, dont le nom de base sortirait du
  dossier de données ou dont un membre sortirait de son dossier est
  refusée avant d'arrêter quoi que ce soit ;
- une sauvegarde de sûreté qui échoue n'arrête rien et ne touche rien ;
- les services s'arrêtent avant que la base ne tombe ; pg_restore la
  charge en une transaction, sous le rôle de l'instance ;
- le dossier de données est remplacé, et le magasin de fichiers prend le
  nom de la base cible quand l'archive vient d'une autre instance ;
- trytond-admin --all -p tourne ensuite et lit le mot de passe de
  secrets.env de la CIBLE, dans un fichier retiré après ;
- en production, données et trytond-admin passent par sudo, sous le
  compte de l'instance, depuis / ;
- un échec, prévu ou non, relance les services et nomme la sauvegarde de
  sûreté ; en production, le fichier du mot de passe est retiré même
  quand trytond-admin échoue ; une page de sao muette est un échec.
"""

import io
import json
import os
import sys
import tarfile
import unittest
from pathlib import Path
from unittest import mock

RACINE = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(RACINE))
sys.path.insert(0, str(RACINE / "test"))

from tryton_ops_bench import MDP_ADMIN, Banc, flux_tar  # noqa: E402

from script.tryton import backup, restore  # noqa: E402

DATE = "20261222-081500"


class Restaurer(Banc):
    def setUp(self):
        super().setUp()
        self.archive = backup.create(
            "demo",
            self.entree,
            self.sys,
            str(self.sauvegardes()),
            "20261221-070000",
        )
        self.assertTrue(self.archive)
        self.sys.appels.clear()

    def restaurer(self, *argv, archive=None, nom="demo"):
        with mock.patch("time.sleep"):
            return self.sortie_de(
                backup.main,
                [
                    "restore",
                    "--instance",
                    nom,
                    "--archive",
                    archive or self.archive,
                    *argv,
                ],
                root=str(self.racine),
                system=self.sys,
                now=lambda: DATE,
            )

    def reecrire(self, modifier):
        """Réécrit l'archive : modifier({nom: octets}) change ses membres."""
        with tarfile.open(self.archive) as tar:
            membres = {
                m.name: tar.extractfile(m).read() for m in tar.getmembers()
            }
        modifier(membres)
        with tarfile.open(self.archive, "w:gz") as tar:
            for nom, donnees in membres.items():
                info = tarfile.TarInfo(nom)
                info.size = len(donnees)
                tar.addfile(info, io.BytesIO(donnees))

    def manifeste(self, **champs):
        def modifier(membres):
            m = json.loads(membres["manifest.json"])
            m.update(champs)
            membres["manifest.json"] = json.dumps(m).encode()

        self.reecrire(modifier)

    def rien_d_arrete(self):
        self.assertIsNone(self.sys.premier(lambda a: "stop" in a))
        self.assertIsNone(self.sys.premier(lambda a: "dropdb" in a))


class TestConfirmation(Restaurer):
    def test_without_the_name_nothing_happens(self):
        code, sortie = self.restaurer("--confirm", "autre")
        self.assertEqual(code, 2)
        self.assertIn("--confirm", sortie)
        self.assertEqual(self.sys.appels, [])

    def test_an_existing_database_needs_force(self):
        code, sortie = self.restaurer("--confirm", "demo")
        self.assertEqual(code, 2)
        self.assertIn("--force", sortie)
        self.rien_d_arrete()

    def test_a_failed_safety_backup_touches_nothing(self):
        self.sys.echecs = {"pg_dump": (1, "pg_dump: invented error")}
        code, _sortie = self.restaurer("--confirm", "demo", "--force")
        self.assertEqual(code, 1)
        self.rien_d_arrete()
        self.assertIsNone(self.sys.premier(lambda a: "pg_restore" in a))


class TestRestauration(Restaurer):
    def test_the_full_restore_in_order(self):
        code, sortie = self.restaurer("--confirm", "demo", "--force")
        self.assertEqual(code, 0, sortie)
        surete = self.sauvegardes() / f"demo-pre-restore-{DATE}.tar.gz"
        self.assertTrue(surete.exists())
        arret = self.sys.premier(lambda a: "stop" in a)
        chute = self.sys.premier(lambda a: "dropdb" in a)
        charge = self.sys.premier(lambda a: "pg_restore" in a)
        admin = self.sys.premier(lambda a: a[0].endswith("trytond-admin"))
        depart = self.sys.premier(lambda a: "start" in a)
        self.assertTrue(arret < chute < charge < admin < depart)
        pg = self.sys.appels[charge]
        self.assertIn("--single-transaction", pg["argv"])
        self.assertIn("--role=tryton_demo", pg["argv"])
        self.assertEqual(pg["stdin"], b"PGDMP-invente")
        self.assertIn("--force", self.sys.appels[chute]["argv"])

    def test_the_data_folder_is_replaced(self):
        self.restaurer("--confirm", "demo", "--force")
        self.assertFalse((self.donnees / "tryton_demo" / "aa").exists())
        self.assertEqual(
            (self.donnees / "tryton_demo" / "ab" / "cd" / "abcd").read_text(),
            "piece",
        )

    def test_trytond_admin_sets_the_target_password(self):
        self.restaurer("--confirm", "demo", "--force")
        admin = self.sys.appel(lambda a: a[0].endswith("trytond-admin"))
        self.assertEqual(admin["argv"][-2:], ["--all", "-p"])
        self.assertEqual(admin["passfile"], MDP_ADMIN + "\n")
        self.assertFalse(os.path.exists(admin["env"]["TRYTONPASSFILE"]))
        self.assertNotIn(MDP_ADMIN, " ".join(admin["argv"]))

    def test_a_missing_database_needs_no_force_nor_safety_backup(self):
        self.sys.base_existe = False
        code, sortie = self.restaurer("--confirm", "demo")
        self.assertEqual(code, 0, sortie)
        self.assertEqual(
            [p.name for p in self.sauvegardes().glob("*pre-restore*")], []
        )


class TestExistenceDeLaBase(Restaurer):
    """La réponse de psql sur l'existence de la base, avertissements de la
    sortie d'erreur joints : un doute ne vaut jamais « absente »."""

    BRUIT = "sudo: unable to resolve host hote-invente: Name not known\n"

    def test_a_warning_after_the_answer_still_needs_force(self):
        self.sys.bruit = self.BRUIT
        code, sortie = self.restaurer("--confirm", "demo")
        self.assertEqual(code, 2, sortie)
        self.assertIn("--force", sortie)
        self.rien_d_arrete()

    def test_an_answer_without_the_mark_stops_before_anything(self):
        self.sys.run = self.sans_marque(self.sys.run)
        code, sortie = self.restaurer("--confirm", "demo", "--force")
        self.assertEqual(code, 1, sortie)
        self.assertIn("tryton_demo", sortie)
        self.assertIn("unable to resolve host", sortie)
        self.rien_d_arrete()
        self.assertEqual(
            [p.name for p in self.sauvegardes().glob("*pre-restore*")], []
        )

    def sans_marque(self, run):
        """Un psql qui répond sans la ligne marquée : l'ancienne requête,
        ou une sortie que rien ne permet de lire."""

        def faux(argv, env=None, stdin_path=None):
            if any("pg_database" in a for a in argv):
                self.sys.appels.append(
                    {"argv": list(argv), "env": {}, "stdin": None}
                )
                return 0, "1\n" + self.BRUIT
            return run(argv, env=env, stdin_path=stdin_path)

        return faux

    def test_the_query_never_prompts_for_a_password(self):
        self.restaurer("--confirm", "demo", "--force")
        requete = self.sys.appel(lambda a: any("pg_database" in x for x in a))
        self.assertIn("--no-password", requete["argv"])
        charge = self.sys.appel(lambda a: "pg_restore" in a)
        self.assertIn("--no-password", charge["argv"])


class TestAutreInstance(Restaurer):
    def test_the_filestore_takes_the_target_database_name(self):
        cible = dict(self.entree, db_name="tryton_copie")
        self.ecrire_registre({"demo": self.entree, "copie": cible})
        self.sys.base_existe = False
        code, sortie = self.restaurer("--confirm", "copie", nom="copie")
        self.assertEqual(code, 0, sortie)
        self.assertTrue(
            (self.donnees / "tryton_copie" / "ab" / "cd" / "abcd").exists()
        )
        self.assertFalse((self.donnees / "tryton_demo").exists())
        charge = self.sys.appel(lambda a: "pg_restore" in a)
        self.assertIn("--role=tryton_copie", charge["argv"])


class TestRefus(Restaurer):
    def test_a_damaged_member_is_refused(self):
        def abimer(membres):
            membres["db.dump"] = b"PGDMP-tronque"

        self.reecrire(abimer)
        code, sortie = self.restaurer("--confirm", "demo", "--force")
        self.assertEqual(code, 1)
        self.assertIn("db.dump", sortie)
        self.rien_d_arrete()

    def test_a_member_without_checksum_is_refused(self):
        with tarfile.open(self.archive) as tar:
            sommes = json.load(tar.extractfile("manifest.json"))["sha256"]
        del sommes["db.dump"]
        self.manifeste(sha256=sommes)
        code, sortie = self.restaurer("--confirm", "demo", "--force")
        self.assertEqual(code, 1)
        self.assertIn("db.dump", sortie)
        self.rien_d_arrete()

    def test_another_series_is_refused(self):
        self.manifeste(series="7.0")
        code, sortie = self.restaurer("--confirm", "demo", "--force")
        self.assertEqual(code, 1)
        self.assertIn("7.0", sortie)
        self.rien_d_arrete()

    def test_a_newer_backup_is_refused(self):
        self.manifeste(version="8.0.99")
        code, sortie = self.restaurer("--confirm", "demo", "--force")
        self.assertEqual(code, 1)
        self.assertIn("8.0.99", sortie)
        self.rien_d_arrete()

    def test_an_unreadable_version_is_refused(self):
        for version in (None, "8.0.15.post1"):
            with self.subTest(version=version):
                self.manifeste(version=version)
                code, _sortie = self.restaurer("--confirm", "demo", "--force")
                self.assertEqual(code, 1)
                self.rien_d_arrete()

    def test_a_database_name_leaving_the_data_folder_is_refused(self):
        for nom in ("../x", "/abs", "tryton_demo/../../x", ".."):
            with self.subTest(db_name=nom):
                self.manifeste(db_name=nom)
                code, sortie = self.restaurer("--confirm", "demo", "--force")
                self.assertEqual(code, 1)
                self.assertIn(repr(nom), sortie)
                self.rien_d_arrete()

    def test_a_member_leaving_its_folder_is_refused(self):
        def piege(membres):
            membres["data.tar"] = flux_tar({}, liens={"./x": "/etc/passwd"})

        self.reecrire(piege)
        code, sortie = self.restaurer("--confirm", "demo", "--force")
        self.assertEqual(code, 1)
        self.assertRegex(sortie, "absolute path|outside the folder")
        self.rien_d_arrete()

    def test_a_failed_load_restarts_and_names_the_safety_backup(self):
        self.sys.echecs = {"pg_restore": (1, "pg_restore: error: invented")}
        code, sortie = self.restaurer("--confirm", "demo", "--force")
        self.assertEqual(code, 1)
        self.assertIn("invented", sortie)
        self.assertIn(f"demo-pre-restore-{DATE}.tar.gz", sortie)
        self.assertTrue(self.sys.actif)

    def test_an_unexpected_error_restarts_the_services(self):
        with mock.patch.object(
            restore, "_write_private", side_effect=OSError(28, "invented")
        ):
            code, sortie = self.restaurer("--confirm", "demo", "--force")
        self.assertEqual(code, 1)
        self.assertIn("invented", sortie)
        self.assertNotIn("Traceback", sortie)
        self.assertTrue(self.sys.actif)
        with mock.patch.object(
            restore.Steps, "data", side_effect=RuntimeError("invented")
        ):
            code, sortie = self.restaurer("--confirm", "demo", "--force")
        self.assertEqual(code, 1)
        self.assertIn("RuntimeError: invented", sortie)
        self.assertTrue(self.sys.actif)

    def test_a_silent_sao_page_is_a_failure(self):
        self.sys.http_get = lambda url: ""
        code, _sortie = self.restaurer("--confirm", "demo", "--force")
        self.assertEqual(code, 1)


class TestProduction(Restaurer):
    prod = True

    def test_data_and_admin_go_through_sudo_as_the_instance(self):
        code, sortie = self.restaurer("--confirm", "demo", "--force")
        self.assertEqual(code, 0, sortie)
        argvs = self.sys.argvs()
        donnees = str(self.donnees)
        self.assertIn(
            ["sudo", "find", donnees, "-mindepth", "1", "-delete"], argvs
        )
        self.assertIn(["sudo", "tar", "-x", "-C", donnees, "-f", "-"], argvs)
        self.assertIn(
            ["sudo", "chown", "-R", "tryton_demo:tryton_demo", donnees],
            argvs,
        )
        passfile = "/etc/erplibre-tryton/demo/admin.pass"
        pose = self.sys.appel(lambda a: a[-1] == passfile)
        self.assertEqual(pose["stdin"], (MDP_ADMIN + "\n").encode())
        admin = self.sys.appel(lambda a: a[-1] == "-p")
        self.assertEqual(
            admin["argv"][:7],
            [
                "sudo",
                "-u",
                "tryton_demo",
                "env",
                "-C",
                "/",
                f"TRYTONPASSFILE={passfile}",
            ],
        )
        retrait = self.sys.premier(
            lambda a: a == ["sudo", "rm", "-f", passfile]
        )
        self.assertGreater(retrait, self.sys.premier(lambda a: a[-1] == "-p"))
        units = self.sys.appel(lambda a: "stop" in a)["argv"]
        self.assertEqual(units[:3], ["sudo", "systemctl", "stop"])
        self.assertEqual(len(units), 6)

    def test_the_password_file_goes_even_when_admin_fails(self):
        self.sys.echecs = {"--all": (1, "trytond-admin: invented error")}
        code, _sortie = self.restaurer("--confirm", "demo", "--force")
        self.assertEqual(code, 1)
        passfile = "/etc/erplibre-tryton/demo/admin.pass"
        retrait = self.sys.premier(
            lambda a: a == ["sudo", "rm", "-f", passfile]
        )
        self.assertIsNotNone(retrait)
        self.assertGreater(retrait, self.sys.premier(lambda a: "--all" in a))
        self.assertTrue(self.sys.actif)

    def test_a_database_name_leaving_the_data_folder_moves_nothing(self):
        self.manifeste(db_name="/abs")
        code, _sortie = self.restaurer("--confirm", "demo", "--force")
        self.assertEqual(code, 1)
        self.assertIsNone(self.sys.premier(lambda a: "mv" in a))
        self.rien_d_arrete()


if __name__ == "__main__":
    unittest.main()
