#!/usr/bin/env python3
# © 2026 TechnoLibre (http://www.technolibre.ca)
# License AGPL-3.0 or later (http://www.gnu.org/licenses/agpl)
"""Restaurer une sauvegarde ERPNext sur une instance inscrite.

L'archive est écrite par backup.py sur le même banc, puis restaurée ; un
système simulé joue bench, MariaDB et systemctl. Ce qui se garde :
- rien sans --confirm égal au nom ; une base existante sans --force sort
  en 2 sans rien toucher ; avec --force, une sauvegarde de sûreté la
  précède ;
- une archive altérée, d'une autre série, plus récente que le code ou qui
  porte une application que le bench n'a pas est refusée avant tout arrêt ;
  sans la commande file aussi ;
- bench restore reçoit la base, --with-public-files, --with-private-files
  et --non-interactive, puis bench migrate passe ; le mot de passe
  d'administration de MariaDB n'est sur aucun argv : il passe par
  common_site_config.json le temps de la commande, qui le perd ensuite et
  reprend son mode, même sur un échec ;
- les dossiers de fichiers du site se vident avant l'extraction ;
- les services de frappe s'arrêtent, les redis du bench restent servis,
  et tout repart ensuite, sur un échec aussi ;
- en production, les fichiers d'entrée passent au compte de l'instance
  par sudo install, et la configuration s'écrit sous sudo ;
- une archive forgée, empreintes recalculées, dont une archive de
  fichiers écraserait site_config.json ou poserait un lien sous
  public/files, est refusée avant tout arrêt ; une archive de fichiers
  chiffrée aussi, message à l'appui ;
- un common_site_config.json illisible arrête tout avant l'arrêt des
  services, et le fichier reste tel quel ;
- une archive d'une autre instance s'annonce par un avertissement ;
  --with-encryption-key pose l'encryption_key de l'archive sur le
  site_config.json de la cible, les autres clés intactes, et la
  sauvegarde de sûreté garde alors l'ancienne ; sans archive écrite avec
  --with-secrets, ou sur une clé qui n'a pas la forme Fernet, il refuse
  avant tout arrêt.
"""

import base64
import hashlib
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

from erpnext_ops_bench import (  # noqa: E402
    MDP_ADMIN,
    MDP_ADMIN_DB,
    MDP_SITE,
    Banc,
    bench_avec,
    flux_tar,
)

from script.erp_common.steps import t  # noqa: E402
from script.erpnext import backup, install_native, restore  # noqa: E402

DATE = "20261222-081500"
AVEC_SECRETS = "20261222-083000"
PLUS_TARD = "20261222-091500"
# Clés Fernet inventées : 32 octets en base64 urlsafe.
CLE_SOURCE = base64.urlsafe_b64encode(b"S" * 32).decode()
CLE_CIBLE = base64.urlsafe_b64encode(b"C" * 32).decode()


def reecrire_manifeste(archive, **champs):
    """Réécrit le manifeste de `archive` avec `champs`, membres intacts."""
    with tarfile.open(archive) as tar:
        membres = [
            (m, tar.extractfile(m).read() if m.isfile() else None)
            for m in tar.getmembers()
        ]
    with tarfile.open(archive, "w:gz") as tar:
        for info, donnees in membres:
            if info.name == "manifest.json":
                manifeste = json.loads(donnees)
                manifeste.update(champs)
                donnees = json.dumps(manifeste).encode()
                info.size = len(donnees)
            tar.addfile(info, io.BytesIO(donnees) if donnees else None)


def forger(archive, **membres):
    """Remplace les membres `membres` ({nom: octets}) de `archive` et
    recalcule leur empreinte dans le manifeste."""
    with tarfile.open(archive) as tar:
        lus = {
            m.name: (m, tar.extractfile(m).read())
            for m in tar.getmembers()
            if m.isfile()
        }
    manifeste = json.loads(lus["manifest.json"][1])
    for nom, donnees in membres.items():
        lus[nom] = (lus[nom][0], donnees)
        manifeste["sha256"][nom] = hashlib.sha256(donnees).hexdigest()
    lus["manifest.json"] = (
        lus["manifest.json"][0],
        json.dumps(manifeste).encode(),
    )
    with tarfile.open(archive, "w:gz") as tar:
        for info, donnees in lus.values():
            info.size = len(donnees)
            tar.addfile(info, io.BytesIO(donnees))


class Restaurer(Banc):
    def setUp(self):
        super().setUp()
        self.chemin = backup.create(
            "demo",
            self.entree,
            self.sys,
            str(self.sauvegardes()),
            DATE,
            root=str(self.racine),
        )
        self.assertIsNotNone(self.chemin)
        self.sys.appels.clear()

    def restaurer(self, *argv, confirm="demo"):
        return self.sortie_de(
            backup.main,
            [
                "restore",
                "--instance",
                "demo",
                "--archive",
                self.chemin,
                "--confirm",
                confirm,
                *argv,
            ],
            root=str(self.racine),
            system=self.sys,
            now=lambda: PLUS_TARD,
            sleep=lambda _s: None,
        )

    def appel_restore(self):
        return self.sys.appel(bench_avec("restore"))

    def indice(self, *mots):
        return self.sys.premier(bench_avec(*mots))


class Garde(Restaurer):
    def test_confirmation_exigee(self):
        code, sortie = self.restaurer(confirm="autre")
        self.assertEqual(code, 2)
        self.assertEqual(self.sys.appels, [])

    def test_base_existante_sans_force(self):
        code, sortie = self.restaurer()
        self.assertEqual(code, 2)
        self.assertIn("--force", sortie)
        self.assertIsNone(self.appel_restore())
        self.assertTrue(self.sys.actif)

    def test_archive_alteree(self):
        with tarfile.open(self.chemin) as tar:
            membres = [
                (m, tar.extractfile(m).read() if m.isfile() else None)
                for m in tar.getmembers()
            ]
        with tarfile.open(self.chemin, "w:gz") as tar:
            for info, donnees in membres:
                if info.name == "database.sql.gz":
                    donnees = b"autre-base"
                    info.size = len(donnees)
                tar.addfile(info, io.BytesIO(donnees) if donnees else None)
        code, sortie = self.restaurer("--force")
        self.assertEqual(code, 1)
        self.assertIsNone(self.appel_restore())
        self.assertTrue(self.sys.actif)

    def test_autre_serie(self):
        reecrire_manifeste(self.chemin, series="15")
        code, sortie = self.restaurer("--force")
        self.assertEqual(code, 1)
        self.assertIsNone(self.appel_restore())

    def test_frappe_plus_recent(self):
        reecrire_manifeste(self.chemin, frappe_version="v16.99.0")
        code, sortie = self.restaurer("--force")
        self.assertEqual(code, 1)
        self.assertIn("v16.99.0", sortie)

    def test_application_absente_du_bench(self):
        reecrire_manifeste(self.chemin, apps=["frappe", "erpnext", "crm"])
        code, sortie = self.restaurer("--force")
        self.assertEqual(code, 1)
        self.assertIn("crm", sortie)
        self.assertIsNone(self.appel_restore())

    def test_sans_commande_file(self):
        self.sys.sans_file = True
        code, sortie = self.restaurer("--force")
        self.assertEqual(code, 1)
        self.assertIn("file", sortie)
        self.assertIsNone(self.appel_restore())
        self.assertTrue(self.sys.actif)


class ExistenceDeLaBase(Restaurer):
    """La réponse de mariadb sur l'existence de la base, avertissements de
    la sortie d'erreur joints : un doute ne vaut jamais « absente »."""

    BRUIT = "sudo: unable to resolve host hote-invente: Name not known\n"

    def test_un_avertissement_apres_la_reponse_exige_force(self):
        self.sys.bruit = self.BRUIT
        code, sortie = self.restaurer()
        self.assertEqual(code, 2, sortie)
        self.assertIn("--force", sortie)
        self.assertIsNone(self.appel_restore())

    def test_une_reponse_sans_marque_arrete_tout(self):
        run = self.sys.run

        def sans_marque(argv, env=None, stdin_path=None):
            if any("SCHEMATA" in a for a in argv):
                self.sys.appels.append(
                    {"argv": list(argv), "env": {}, "stdin": None}
                )
                return 0, "1\n" + self.BRUIT
            return run(argv, env=env, stdin_path=stdin_path)

        self.sys.run = sans_marque
        code, sortie = self.restaurer("--force")
        self.assertEqual(code, 1, sortie)
        self.assertIn("erpnext_demo", sortie)
        self.assertIn("unable to resolve host", sortie)
        self.assertIsNone(self.appel_restore())
        self.assertIsNone(self.sys.appel(bench_avec("backup")))
        self.assertIsNone(self.sys.appel(lambda a: "stop" in a))
        self.assertTrue(self.sys.actif)


class CompteRacine(Restaurer):
    """root_login et root_password quittent common_site_config.json même
    quand la relecture d'après bench restore échoue."""

    def test_une_relecture_qui_echoue_retire_quand_meme_le_compte(self):
        lire = restore.Steps.read_conf
        appels = []

        def relecture_cassee(steps, path=None, label=None, **kw):
            appels.append(path)
            if steps.system.appel(bench_avec("restore")) and path is None:
                raise restore.RestoreError("relecture inventée")
            if label is None:
                return lire(steps, path)
            return lire(steps, path, label)

        with mock.patch.object(restore.Steps, "read_conf", relecture_cassee):
            code, sortie = self.restaurer("--force")
        self.assertEqual(code, 0, sortie)
        self.assertIn("relecture inventée", sortie)
        self.assertEqual(self.sys.conf_pendant["root_password"], MDP_ADMIN_DB)
        reste = json.loads(self.common_conf.read_text())
        self.assertNotIn("root_password", reste)
        self.assertNotIn("root_login", reste)
        self.assertEqual(reste["default_site"], "demo.localhost")
        self.assertEqual(self.common_conf.stat().st_mode & 0o777, 0o644)

    def test_une_reecriture_refusee_nomme_les_cles_a_retirer(self):
        ecrire = restore.Steps.write_conf
        ecrits = []

        def seconde_refusee(steps, conf, mode, *args, **kw):
            ecrits.append(mode)
            if len(ecrits) == 2:
                raise OSError(13, "écriture inventée refusée")
            return ecrire(steps, conf, mode, *args, **kw)

        with mock.patch.object(restore.Steps, "write_conf", seconde_refusee):
            code, sortie = self.restaurer("--force")
        self.assertEqual(code, 1, sortie)
        self.assertIn("root_password", sortie)
        self.assertIn(str(self.common_conf), sortie)
        self.assertIn("écriture inventée refusée", sortie)


class ArchiveForgee(Restaurer):
    def refusee(self):
        conf = self.site_config.read_bytes()
        code, sortie = self.restaurer("--force")
        self.assertEqual(code, 1, sortie)
        self.assertIsNone(self.appel_restore())
        self.assertIsNone(self.sys.appel(lambda a: "stop" in a))
        self.assertTrue(self.sys.actif)
        self.assertEqual(self.site_config.read_bytes(), conf)
        return sortie

    def test_configuration_du_site_dans_les_fichiers(self):
        piege = flux_tar({"./s/site_config.json": '{"db_password": "x"}'})
        forger(self.chemin, **{"public-files.tar": piege})
        sortie = self.refusee()
        self.assertIn("site_config.json", sortie)

    def test_lien_vers_le_dossier_des_sites(self):
        piege = flux_tar({}, liens={"./s/public/files/haut": "../../.."})
        forger(self.chemin, **{"public-files.tar": piege})
        sortie = self.refusee()
        self.assertIn("haut", sortie)

    def test_fichiers_prives_hors_de_leur_dossier(self):
        piege = flux_tar({"./s/public/files/a": "p"})
        forger(self.chemin, **{"private-files.tar": piege})
        self.refusee()

    def test_archive_chiffree(self):
        chiffre = b"\x8c\x0d\x04\x09\x03\x02" + b"\x00" * 600
        forger(self.chemin, **{"private-files.tar": chiffre})
        sortie = self.refusee()
        self.assertIn("private-files.tar", sortie)


class EnDeveloppement(Restaurer):
    def test_restauration_complete(self):
        code, sortie = self.restaurer("--force")
        self.assertEqual(code, 0, sortie)
        argv = self.appel_restore()["argv"]
        base = argv[argv.index("restore") + 1]
        self.assertTrue(base.endswith("database.sql.gz"))
        self.assertTrue(
            argv[argv.index("--with-public-files") + 1].endswith(
                "public-files.tar"
            )
        )
        self.assertTrue(
            argv[argv.index("--with-private-files") + 1].endswith(
                "private-files.tar"
            )
        )
        self.assertIn("--non-interactive", argv)
        self.assertNotIn("--install-app", argv)
        self.assertLess(self.indice("restore"), self.indice("migrate"))
        self.assertTrue(self.sys.actif)

    def test_surete_avant_tout(self):
        self.restaurer("--force")
        surete = self.sauvegardes() / f"demo-pre-restore-{PLUS_TARD}.tar.gz"
        self.assertTrue(surete.exists())
        self.assertLess(self.indice("backup"), self.indice("restore"))

    def test_sans_base_pas_de_surete(self):
        self.sys.base_existe = False
        code, sortie = self.restaurer()
        self.assertEqual(code, 0, sortie)
        self.assertIsNone(self.sys.appel(bench_avec("backup")))

    def test_mots_de_passe_hors_argv(self):
        self.restaurer("--force")
        for argv in self.sys.argvs():
            self.assertFalse(any(MDP_ADMIN_DB in a for a in argv), argv)
            self.assertFalse(any(MDP_ADMIN in a for a in argv), argv)
        self.assertEqual(
            self.sys.conf_pendant["root_login"], "erpnext_demo_admin"
        )
        self.assertEqual(self.sys.conf_pendant["root_password"], MDP_ADMIN_DB)
        reste = json.loads(self.common_conf.read_text())
        self.assertNotIn("root_password", reste)
        self.assertNotIn("root_login", reste)
        self.assertEqual(reste["default_site"], "demo.localhost")
        self.assertEqual(self.common_conf.stat().st_mode & 0o777, 0o644)

    def test_mot_de_passe_admin_sur_stdin(self):
        self.restaurer("--force")
        appel = self.sys.appel(lambda a: install_native.SET_PASSWORD in a)
        self.assertEqual(appel["stdin"], f"{MDP_ADMIN}\n".encode())

    def test_fichiers_vides_avant(self):
        self.restaurer("--force")
        ancien = self.bench / "sites" / "demo.localhost" / "public" / "files"
        self.assertEqual(list(ancien.iterdir()), [])

    def test_services_et_redis(self):
        self.restaurer("--force")
        arret = self.sys.premier(
            lambda a: "stop" in a and "erplibre-erpnext-demo.service" in a
        )
        redis = self.sys.premier(lambda a: "systemd-run" in a)
        self.assertIsNotNone(arret)
        self.assertLess(arret, redis)
        self.assertLess(redis, self.indice("restore"))
        depart = self.sys.premier(
            lambda a: "start" in a and "erplibre-erpnext-demo.service" in a
        )
        self.assertLess(self.indice("migrate"), depart)

    def test_application_ajoutee(self):
        self.entree["apps"] = ["erpnext", "hrms"]
        self.poser_head("hrms", self.commit_epingle("hrms"))
        self.ecrire_registre({"demo": self.entree})
        code, sortie = self.restaurer("--force")
        self.assertEqual(code, 0, sortie)
        argv = self.appel_restore()["argv"]
        self.assertEqual(argv[argv.index("--install-app") + 1], "hrms")

    def test_configuration_commune_illisible(self):
        self.common_conf.write_text('{"default_site": "demo.localhost",')
        avant = self.common_conf.read_bytes()
        code, sortie = self.restaurer("--force")
        self.assertEqual(code, 1, sortie)
        self.assertIn("common_site_config.json", sortie)
        self.assertEqual(self.common_conf.read_bytes(), avant)
        self.assertIsNone(self.appel_restore())
        self.assertIsNone(self.sys.appel(lambda a: "stop" in a))
        self.assertIsNone(self.sys.appel(bench_avec("backup")))
        ancien = self.bench / "sites" / "demo.localhost" / "public" / "files"
        self.assertEqual([p.name for p in ancien.iterdir()], ["ancien"])

    def test_configuration_commune_pas_un_objet(self):
        self.common_conf.write_text("[]")
        code, sortie = self.restaurer("--force")
        self.assertEqual(code, 1, sortie)
        self.assertEqual(self.common_conf.read_text(), "[]")
        self.assertIsNone(self.appel_restore())

    def test_echec_relance_et_nettoie(self):
        self.sys.echecs["--non-interactive"] = (1, "erreur inventée")
        self.sys.echecs_uniques = True
        code, sortie = self.restaurer("--force")
        self.assertEqual(code, 1)
        self.assertIn("erreur inventée", sortie)
        self.assertIn("pre-restore", sortie)
        self.assertTrue(self.sys.actif)
        reste = json.loads(self.common_conf.read_text())
        self.assertNotIn("root_password", reste)
        self.assertIsNone(self.sys.appel(bench_avec("migrate")))
        travail = [p for p in self.sauvegardes().iterdir() if p.is_dir()]
        self.assertEqual(travail, [])


class CleDeChiffrement(Restaurer):
    """Une archive écrite avec --with-secrets sous CLE_SOURCE, restaurée
    sur une cible dont la clé est devenue CLE_CIBLE."""

    def setUp(self):
        super().setUp()
        self.sans_secrets = self.chemin
        self.poser_cle(CLE_SOURCE)
        self.chemin = backup.create(
            "demo",
            self.entree,
            self.sys,
            str(self.sauvegardes()),
            AVEC_SECRETS,
            with_secrets=True,
            root=str(self.racine),
        )
        self.assertIsNotNone(self.chemin)
        self.poser_cle(CLE_CIBLE)
        self.sys.appels.clear()

    def poser_cle(self, cle):
        conf = json.loads(self.site_config.read_text())
        conf["encryption_key"] = cle
        self.site_config.write_text(json.dumps(conf, indent=1))
        self.site_config.chmod(0o600)

    def conf_du_site(self):
        return json.loads(self.site_config.read_text())

    def refusee(self):
        code, sortie = self.restaurer("--force", "--with-encryption-key")
        self.assertEqual(code, 1, sortie)
        self.assertIsNone(self.appel_restore())
        self.assertIsNone(self.sys.appel(lambda a: "stop" in a))
        self.assertEqual(self.conf_du_site()["encryption_key"], CLE_CIBLE)
        return sortie

    def test_cle_posee(self):
        code, sortie = self.restaurer("--force", "--with-encryption-key")
        self.assertEqual(code, 0, sortie)
        conf = self.conf_du_site()
        self.assertEqual(conf["encryption_key"], CLE_SOURCE)
        self.assertEqual(conf["db_password"], MDP_SITE)
        self.assertEqual(self.site_config.stat().st_mode & 0o777, 0o600)
        self.assertIn(t("Encryption key restored"), sortie)
        self.assertNotIn(CLE_SOURCE, sortie)

    def test_surete_garde_l_ancienne_cle(self):
        self.restaurer("--force", "--with-encryption-key")
        surete = self.sauvegardes() / f"demo-pre-restore-{PLUS_TARD}.tar.gz"
        with tarfile.open(surete) as tar:
            manifeste = json.load(tar.extractfile("manifest.json"))
            conf = json.load(tar.extractfile("site_config.json"))
        self.assertIs(manifeste["secrets"], True)
        self.assertEqual(conf["encryption_key"], CLE_CIBLE)

    def test_sans_option_la_cle_reste(self):
        code, sortie = self.restaurer("--force")
        self.assertEqual(code, 0, sortie)
        self.assertEqual(self.conf_du_site()["encryption_key"], CLE_CIBLE)
        self.assertNotIn("--with-encryption-key", sortie)

    def test_archive_sans_secrets_refusee(self):
        self.chemin = self.sans_secrets
        sortie = self.refusee()
        self.assertIn("--with-secrets", sortie)

    def test_cle_invalide_refusee(self):
        conf = json.loads(self.site_config.read_text())
        conf["encryption_key"] = "CleInventee9q"
        forger(self.chemin, **{"site_config.json": json.dumps(conf).encode()})
        sortie = self.refusee()
        self.assertIn("encryption_key", sortie)

    def test_autre_instance_avertit(self):
        self.chemin = self.sans_secrets
        reecrire_manifeste(self.chemin, instance="autre")
        code, sortie = self.restaurer("--force")
        self.assertEqual(code, 0, sortie)
        self.assertIn("autre", sortie)
        self.assertIn("--with-encryption-key", sortie)


class CleEnProduction(CleDeChiffrement):
    prod = True

    def test_cle_sous_sudo(self):
        self.restaurer("--force", "--with-encryption-key")
        ecrit = [
            a
            for a in self.sys.appels
            if a["argv"][:2] == ["sudo", "install"]
            and a["argv"][-1] == str(self.site_config)
        ]
        self.assertEqual(len(ecrit), 1)
        self.assertIn("600", ecrit[0]["argv"])
        self.assertIn(CLE_SOURCE.encode(), ecrit[0]["stdin"])
        migrate = self.indice("migrate")
        self.assertLess(self.sys.appels.index(ecrit[0]), migrate)


class EnProduction(Restaurer):
    prod = True

    def test_entrees_au_compte(self):
        code, sortie = self.restaurer("--force")
        self.assertEqual(code, 0, sortie)
        poses = [
            a
            for a in self.sys.appels
            if a["argv"][:2] == ["sudo", "install"] and a["stdin"]
        ]
        cibles = [os.path.basename(a["argv"][-1]) for a in poses]
        for nom in (
            "database.sql.gz",
            "public-files.tar",
            "private-files.tar",
        ):
            self.assertIn(nom, cibles)
        argv = self.appel_restore()["argv"]
        self.assertEqual(argv[:3], ["sudo", "-u", "erpnext_demo"])
        base = argv[argv.index("restore") + 1]
        self.assertTrue(base.startswith(str(self.maison)))

    def test_les_lectures_ne_comptent_pas_pour_des_etapes(self):
        # La relecture de common_site_config.json avant l'arrêt ne change
        # rien : le bilan ne la coche pas avant les étapes qui ont eu lieu.
        code, sortie = self.restaurer("--force")
        self.assertEqual(code, 0, sortie)
        coches = [
            ligne.strip()[2:]
            for ligne in sortie.splitlines()
            if ligne.strip().startswith("✓")
        ]
        self.assertEqual(coches[0], t("Archive staged"), coches)
        self.assertLess(
            coches.index(t("Services stopped")),
            coches.index(t("Root account for restore")),
        )

    def test_configuration_sous_sudo(self):
        self.restaurer("--force")
        ecrit = [
            a
            for a in self.sys.appels
            if a["argv"][:2] == ["sudo", "install"]
            and a["argv"][-1] == str(self.common_conf)
        ]
        self.assertEqual(len(ecrit), 2)
        self.assertIn(MDP_ADMIN_DB.encode(), ecrit[0]["stdin"])
        self.assertNotIn(MDP_ADMIN_DB.encode(), ecrit[1]["stdin"])
        self.assertIn("644", ecrit[1]["argv"])
        self.assertEqual(
            [p for p in os.listdir(self.maison) if p.startswith(".erp")], []
        )

    def test_unites_de_production(self):
        self.restaurer("--force")
        arret = self.sys.appel(
            lambda a: a[:3] == ["sudo", "systemctl", "stop"]
        )
        self.assertFalse(any("redis" in u for u in arret["argv"]))
        redis = self.sys.appel(
            lambda a: a[:3] == ["sudo", "systemctl", "start"]
        )
        self.assertTrue(all("redis" in u for u in redis["argv"][3:]))
        self.assertTrue(self.sys.actif)


if __name__ == "__main__":
    unittest.main()
