#!/usr/bin/env python3
# © 2026 TechnoLibre (http://www.technolibre.ca)
# License AGPL-3.0 or later (http://www.gnu.org/licenses/agpl)
"""Le test long de la clé USB ERPLibre (long_test/install_archiso_usb.py).

Lui construit une clé, installe une VM et en démarre la cible ; ceux-ci
tiennent ses parties pures en quelques millisecondes, sans virtualisation :

- la lecture de la console série : le marqueur de sortie exige sa fin de
  ligne, la raison d'un refus, les avis d'horloge ;
- le jugement de l'installation, scénario par scénario ;
- les argv des deux VM, de la vue brute et des constructions, réponses
  masquées au journal ;
- l'inspection : partitions, extraction debugfs, pacman, environnement,
  restes de l'autorité, balayage du disque brut sur ses seules étendues ;
- la console série de la cible, jouée sur une fausse socket, et ses
  contrôles par profil ;
- les verdicts, le défaire (dossier sûr, processus à soi), --dry-run et
  « --detruire » menés dans un HOME vide ;
- l'inscription au verrou des tests longs et au défaire du menu.

Les valeurs (mots de passe, autorités, noms) sont inventées.
"""

import base64
import contextlib
import datetime
import io
import json
import os
import socket
import stat
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

sys.argv = ["todo.py"]

RACINE = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(RACINE / "long_test"))
sys.path.insert(0, str(RACINE))

import descente  # noqa: E402
import install_archiso_usb as ia  # noqa: E402

SCRIPT = RACINE / "long_test" / "install_archiso_usb.py"
MARQUEUR = ia.ins.EXIT_MARKER

# Une autorité inventée : pem_ders ne lit que le base64 des blocs, pas
# l'ASN.1, et bundle_hits cherche ces octets tels quels.
DER_INVENTE = b"\x30\x82autorite-inventee-pour-le-test\x00\x01"
PEM_INVENTE = (
    "-----BEGIN CERTIFICATE-----\n"
    + base64.b64encode(DER_INVENTE).decode()
    + "\n-----END CERTIFICATE-----\n"
)
MOT_DE_PASSE = "Vx3-essai-invente-kq"


def _args(*argv):
    return ia._parseur().parse_args(list(argv))


def _ecrire(chemin, texte, mode=None):
    os.makedirs(os.path.dirname(chemin), exist_ok=True)
    with open(chemin, "w", encoding="utf-8") as fh:
        fh.write(texte)
    if mode is not None:
        os.chmod(chemin, mode)


class LaConsoleDInstallation(unittest.TestCase):
    def test_the_marker_needs_its_line_end(self):
        """Une lecture qui tombe entre « 2 » et « 8 » ne rend pas 2."""
        self.assertIsNone(ia.code_de_sortie(f"x\n{MARQUEUR} 2"))
        self.assertEqual(ia.code_de_sortie(f"x\n{MARQUEUR} 28\n"), 28)
        self.assertEqual(ia.code_de_sortie(f"{MARQUEUR} 28\r\n"), 28)

    def test_the_first_complete_marker_wins(self):
        texte = f"{MARQUEUR} 0\nbruit\n{MARQUEUR} 26\n"
        self.assertEqual(ia.code_de_sortie(texte), 0)
        self.assertIsNone(ia.code_de_sortie(""))
        self.assertIsNone(ia.code_de_sortie(None))

    def test_the_refusal_reason_is_read(self):
        texte = (
            "[erplibre] offline: start\n"
            "[erplibre] offline refused: profile-mismatch {'a': 1}\n"
        )
        self.assertEqual(ia.raison_de_refus(texte), "profile-mismatch")
        self.assertIsNone(ia.raison_de_refus("[erplibre] tout va bien\n"))

    def test_clock_notices_only_and_once(self):
        texte = (
            f"[erplibre] notice: {ia.ins.NOTICE_CLOCK} {{}}\n"
            f"[erplibre] notice: {ia.ins.NOTICE_CLOCK} {{}}\n"
            "[erplibre] notice: autre-avis {}\n"
            "[erplibre] notice: the installed system got the time; x\n"
        )
        self.assertEqual(ia.avis_horloge(texte), [ia.ins.NOTICE_CLOCK])
        self.assertEqual(ia.avis_horloge(""), [])

    def test_the_refusal_reason_is_the_live_one(self):
        """RAISON_REFUS est la chaîne que le live rend ; elle ne peut pas
        dériver sans que ce test le dise."""
        source = Path(ia.hl.__file__).read_text(encoding="utf-8")
        self.assertIn(f'"{ia.RAISON_REFUS}"', source)


class LeJugementDeLInstallation(unittest.TestCase):
    def juge(self, code, raison=None, avis=(), refus=False, attendu=None):
        return ia.juger_installation(code, raison, list(avis), refus, attendu)

    def test_success_without_clock_offset(self):
        self.assertIsNone(self.juge(0, attendu=False))
        self.assertEqual(
            self.juge(0, avis=["clock-from-iso"], attendu=False),
            "clock-notice-unexpected",
        )

    def test_clock_offset_requires_a_notice(self):
        self.assertEqual(self.juge(0, attendu=True), "clock-notice-missing")
        self.assertIsNone(
            self.juge(0, avis=["clock-from-payload"], attendu=True)
        )

    def test_online_does_not_judge_notices(self):
        self.assertIsNone(self.juge(0, avis=["clock-from-iso"], attendu=None))

    def test_failures_are_named(self):
        self.assertEqual(self.juge(None), "no-exit-marker")
        self.assertEqual(self.juge(11), "exit-11")
        self.assertEqual(self.juge(28, raison="checksum"), "exit-28-checksum")

    def test_expected_refusal(self):
        ok = ia.ins.EXIT_OFFLINE
        self.assertIsNone(self.juge(ok, ia.RAISON_REFUS, refus=True))
        self.assertEqual(
            self.juge(ok, "checksum", refus=True), "refusal-checksum"
        )
        self.assertEqual(self.juge(0, refus=True), f"exit-0-not-{ok}")
        self.assertEqual(self.juge(None, refus=True), "no-exit-marker")


class LesArgv(unittest.TestCase):
    def setUp(self):
        self.c = ia.fichiers("/r/archiso-usb-20260101-000000")
        self.c["cle_image"] = "/r/cle.iso"

    def test_install_vm_offline(self):
        argv = ia.argv_installation(self.c, "ligne", "vm-i", 6144, 4)
        texte = " ".join(argv)
        self.assertEqual(argv[argv.index("-nic") + 1], "none")
        self.assertIn(f"file={ia.OVMF_CODE}", texte)
        self.assertIn("if=pflash,format=raw,readonly=on", texte)
        self.assertIn("qemu-xhci,id=xhci", argv)
        self.assertIn("file=/r/cle.iso,format=raw,readonly=on", texte)
        self.assertIn("usb-storage,bus=xhci.0,drive=cle", texte)
        self.assertIn("-no-reboot", argv)
        self.assertEqual(argv[argv.index("-append") + 1], "ligne")
        self.assertEqual(argv[argv.index("-name") + 1], "vm-i")
        self.assertNotIn("-rtc", argv)
        self.assertEqual(
            argv[argv.index("-serial") + 1],
            "file:" + self.c["serie_installation"],
        )

    def test_install_vm_online_and_clock(self):
        argv = ia.argv_installation(
            self.c,
            "l",
            "vm",
            4096,
            2,
            en_ligne=True,
            rtc="2026-01-01T00:00:00",
        )
        self.assertEqual(
            argv[argv.index("-nic") + 1], "user,model=virtio-net-pci"
        )
        self.assertEqual(
            argv[argv.index("-rtc") + 1], "base=2026-01-01T00:00:00"
        )

    def test_target_vm_boots_its_own_loader(self):
        argv = ia.argv_cible(self.c, "vm-c", 4096, 4)
        self.assertNotIn("-kernel", argv)
        self.assertEqual(argv[argv.index("-nic") + 1], "none")
        self.assertEqual(
            argv[argv.index("-smbios") + 1],
            f"type=11,value={ia.CREDENTIEL_GETTY}",
        )
        chardev = argv[argv.index("-chardev") + 1]
        self.assertIn(f"path={self.c['socket_cible']}", chardev)
        self.assertIn(f"logfile={self.c['serie_cible']}", chardev)
        self.assertIn(self.c["vars"], " ".join(argv))

    def test_raw_view_is_read_only(self):
        argv = ia.argv_vue("/r/c.qcow2", "/r/v.raw", "/r/v.pid")
        texte = " ".join(argv)
        self.assertEqual(texte.count("read-only=on"), 2)
        self.assertIn("writable=off", texte)
        self.assertIn("mountpoint=/r/v.raw", texte)

    def test_builds_stay_in_the_run_directory(self):
        iso = ia.argv_construction_iso(self.c, "develop")
        self.assertEqual(iso[iso.index("--output-dir") + 1], self.c["iso"])
        self.assertEqual(
            iso[iso.index("--work-dir") + 1], self.c["iso_travail"]
        )
        self.assertEqual(iso[-2:], ["--branch", "develop"])
        fab = ia.argv_fabrique(self.c, "home", "/r/x.iso", graine="/g")
        self.assertEqual(fab[fab.index("--out") + 1], self.c["paquet"])
        self.assertEqual(fab[fab.index("--profile") + 1], "home")
        self.assertIn("--seed-git-mirrors", fab)
        self.assertNotIn("--branch", fab)

    def test_answers_are_masked_in_the_log(self):
        doc = ia.reponses("gnome", MOT_DE_PASSE)
        ligne = ia.ligne_noyau("2026-01-01-00-00-00-00", doc)
        argv = ia.argv_installation(self.c, ligne, "vm", 1, 1)
        masque = " ".join(ia.masquer(argv))
        self.assertNotIn(ia.valeur_reponses(doc), masque)
        self.assertIn("erplibre.answers=<masqué>", masque)
        self.assertIn("archisosearchuuid=2026-01-01-00-00-00-00", masque)

    def test_rtc_base(self):
        maintenant = datetime.datetime(2026, 3, 1, 12, 0, 0)
        self.assertEqual(ia.base_rtc(maintenant, 60), "2025-12-31T12:00:00")
        self.assertIsNone(ia.base_rtc(maintenant, None))
        self.assertIsNone(ia.base_rtc(maintenant, 0))


class LesReponses(unittest.TestCase):
    def test_offline_answers_of_the_payload_profile(self):
        doc = ia.reponses("home", MOT_DE_PASSE)
        self.assertTrue(doc["offline"])
        self.assertEqual(doc["erplibre_profile"], "home")
        self.assertEqual(doc["confirm"], {"disk": ia.DISQUE_CIBLE})
        self.assertEqual(doc["secrets"]["user_password"], MOT_DE_PASSE)
        self.assertEqual(doc["answers"]["user.name"], ia.UTILISATEUR)

    def test_refusal_answers_another_profile(self):
        for profil in ("gnome", "home", "odoo18"):
            with self.subTest(profil=profil):
                doc = ia.reponses(profil, MOT_DE_PASSE, refus=True)
                self.assertNotEqual(doc["erplibre_profile"], profil)
                self.assertIn(doc["erplibre_profile"], ia.PROFILS)

    def test_online_answers(self):
        self.assertFalse(ia.reponses("gnome", "x", en_ligne=True)["offline"])

    def test_answer_value_is_the_kernel_line_one(self):
        doc = ia.reponses("gnome", MOT_DE_PASSE)
        ligne = ia.ligne_noyau("U", doc)
        self.assertIn(f"erplibre.answers=b64:{ia.valeur_reponses(doc)}", ligne)

    def test_the_live_is_copied_to_memory(self):
        # Le paquet est une partition du support : gardé monté, celui-ci
        # empêche de la monter. La ligne est celle de la fabrique, ce
        # paramètre en moins.
        doc = ia.reponses("gnome", MOT_DE_PASSE)
        fabrique = ia.op.kernel_cmdline("U", doc).split()
        self.assertIn(ia.COPIE_GARDEE, fabrique)
        ligne = ia.ligne_noyau("U", doc).split()
        self.assertNotIn(ia.COPIE_GARDEE, ligne)
        self.assertNotIn("copytoram=y", ligne)
        self.assertEqual(ligne, [x for x in fabrique if x != ia.COPIE_GARDEE])
        self.assertIn("archisosearchuuid=U", ligne)


class LesOptions(unittest.TestCase):
    def test_defaults_are_valid(self):
        self.assertEqual(ia.options_incompatibles(_args()), [])
        self.assertEqual(_args().profile, "gnome")

    def test_online_excludes_offline_scenarios(self):
        for extra in (
            ["--payload", "/p"],
            ["--build-payload"],
            ["--expect-refusal"],
            ["--rtc-offset-days", "3"],
        ):
            with self.subTest(extra=extra):
                self.assertTrue(
                    ia.options_incompatibles(_args("--online", *extra))
                )

    def test_other_exclusions(self):
        self.assertTrue(
            ia.options_incompatibles(_args("--iso", "/i", "--build-iso"))
        )
        self.assertTrue(
            ia.options_incompatibles(
                _args("--expect-refusal", "--rtc-offset-days", "2")
            )
        )
        self.assertTrue(
            ia.options_incompatibles(_args("--rtc-offset-days", "0"))
        )

    def test_space_grows_with_what_is_built(self):
        base = ia.espace_requis(
            "gnome", 2 * ia.GIO, 3 * ia.GIO, False, False, False
        )
        en_ligne = ia.espace_requis("gnome", 2 * ia.GIO, 0, False, False, True)
        construit = ia.espace_requis("gnome", 0, 0, True, True, False)
        self.assertLess(en_ligne, base)
        self.assertLess(base, construit)
        self.assertGreaterEqual(en_ligne, ia.GARDE_DISQUE)

    def test_virtual_disk(self):
        self.assertEqual(ia.disque_virtuel_gib("odoo18"), 96)
        self.assertEqual(ia.disque_virtuel_gib("gnome"), 32)
        self.assertEqual(ia.disque_virtuel_gib("gnome", 40), 40)


class LeDisqueBrut(unittest.TestCase):
    def test_extents_are_merged(self):
        carte = [
            {"start": 0, "length": 10, "data": True},
            {"start": 10, "length": 5, "data": True},
            {"start": 15, "length": 100, "data": False},
            {"start": 115, "length": 5, "data": True},
        ]
        self.assertEqual(ia.etendues_donnees(carte), [(0, 15), (115, 5)])
        self.assertEqual(ia.etendues_donnees(None), [])

    def test_a_refused_disk_holds_only_its_mark(self):
        self.assertTrue(ia.disque_intact([(0, ia.OCTETS_MOTIF)]))
        self.assertFalse(ia.disque_intact([(0, ia.OCTETS_MOTIF + 1)]))
        self.assertFalse(
            ia.disque_intact([(0, ia.OCTETS_MOTIF), (10**9, 4096)])
        )
        self.assertTrue(ia.motif_relu("read 1048576/1048576 bytes", 0))
        self.assertFalse(
            ia.motif_relu("Pattern verification failed at offset 0", 0)
        )
        self.assertFalse(ia.motif_relu("", 1))

    def test_patterns_across_a_block_boundary(self):
        with tempfile.TemporaryDirectory() as tmp:
            chemin = os.path.join(tmp, "disque.raw")
            donnees = bytearray(4096)
            donnees[60 : 60 + len(MOT_DE_PASSE)] = MOT_DE_PASSE.encode()
            donnees[3000:3006] = b"motif2"
            with open(chemin, "wb") as fh:
                fh.write(donnees)
            motifs = [MOT_DE_PASSE.encode(), b"motif2", b"absent"]
            self.assertEqual(
                ia.motifs_trouves(chemin, [(0, 4096)], motifs, bloc=64),
                [0, 1],
            )
            # Hors des étendues, rien n'est lu.
            self.assertEqual(
                ia.motifs_trouves(chemin, [(2048, 512)], motifs, bloc=64),
                [],
            )
            self.assertEqual(ia.motifs_trouves(chemin, [(0, 4096)], []), [])


SFDISK = {
    "partitiontable": {
        "sectorsize": 512,
        "partitions": [
            {
                "node": "v1",
                "start": 2048,
                "size": 2097152,
                "type": "C12A7328-F81F-11D2-BA4B-00A0C93EC93B",
            },
            {
                "node": "v2",
                "start": 2099200,
                "size": 60000000,
                "type": "0FC63DAF-8483-4772-8E79-3D69D8477DE4",
            },
        ],
    }
}


class LesPartitions(unittest.TestCase):
    def test_root_and_esp(self):
        parts = ia.partitions_brutes(SFDISK)
        self.assertEqual(parts[1]["debut"], 2099200 * 512)
        racine, esp, defaut = ia.choisir_partitions(
            parts, {"v1": "vfat", "v2": "ext4"}
        )
        self.assertEqual(
            (racine["node"], esp["node"], defaut), ("v2", "v1", None)
        )

    def test_unreadable_root_is_named(self):
        parts = ia.partitions_brutes(SFDISK)
        _r, _e, defaut = ia.choisir_partitions(
            parts, {"v1": "vfat", "v2": "xfs"}
        )
        self.assertEqual(defaut, "root-not-ext4-xfs")
        _r, _e, defaut = ia.choisir_partitions(parts, {})
        self.assertEqual(defaut, "root-missing")
        _r, _e, defaut = ia.choisir_partitions(parts[1:], {"v2": "ext4"})
        self.assertEqual(defaut, "esp-missing")

    def test_blkid_export(self):
        self.assertEqual(
            ia.lire_export_blkid("DEVNAME=v\nTYPE=ext4\nUSAGE=filesystem\n")[
                "TYPE"
            ],
            "ext4",
        )

    def test_debugfs_source_and_stat(self):
        self.assertEqual(
            ia.source_debugfs("/r/v.raw", 4096), "/r/v.raw?offset=4096"
        )
        self.assertEqual(
            ia.type_debugfs("Inode: 12   Type: symlink    Mode:  0777"),
            "symlink",
        )
        self.assertIsNone(
            ia.type_debugfs("stat: File not found by ext2_lookup while x")
        )


class LExtraction(unittest.TestCase):
    def test_rdump_writes_under_each_parent(self):
        a_creer, lignes = ia.plan_extraction("/d", "compte")
        self.assertIn('rdump "/etc" "/d"', lignes)
        self.assertIn('rdump "/var/log/erplibre-install" "/d/var/log"', lignes)
        self.assertIn(
            'dump -p "/home/compte/.bashrc" "/d/home/compte/.bashrc"', lignes
        )
        self.assertEqual(len(a_creer), len(set(a_creer)))
        self.assertIn("/d/home/compte/.config", a_creer)
        self.assertTrue(
            all(f"/home/{ia.UTILISATEUR}/" not in x for x in lignes)
        )


class LInspection(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.r = self.tmp.name
        _ecrire(
            os.path.join(self.r, "etc/pacman.conf"),
            "[core]\nInclude = /etc/pacman.d/mirrorlist\n",
        )
        _ecrire(
            os.path.join(self.r, "etc/pacman.d/mirrorlist"),
            "Server = https://miroir.invalid/$repo/os/$arch\n",
        )
        _ecrire(os.path.join(self.r, "etc/ssl/certs/ca-certificates.crt"), "")
        _ecrire(
            os.path.join(self.r, "var/lib/erplibre-install/status"),
            "rc=0\nprofile=gnome\n",
        )

    def tearDown(self):
        self.tmp.cleanup()

    def test_pacman_sources(self):
        self.assertEqual(
            ia.controle_pacman("", "Server = https://m.invalid/x\n"),
            (True, "1 miroirs"),
        )
        ok, preuve = ia.controle_pacman(
            "Server = file:///run/x\n", "Server = https://m.invalid/x\n"
        )
        self.assertFalse(ok)
        self.assertIn("file://", preuve)
        self.assertFalse(
            ia.controle_pacman("", f"Server = http://{ia.hl.FAKE_ADDR}/x\n")[0]
        )
        self.assertFalse(ia.controle_pacman("", "# vide\n")[0])
        self.assertFalse(ia.controle_pacman(None, "x")[0])

    def test_environment_residues(self):
        self.assertEqual(ia.restes_environnement(self.r), [])
        _ecrire(os.path.join(self.r, "etc/environment"), "SSL_CERT_FILE=/x\n")
        # Les journaux de l'installateur nomment le mandataire : passés.
        _ecrire(
            os.path.join(self.r, "var/log/erplibre-install/installer.log"),
            "erplibre-offline-proxy started\n",
        )
        _ecrire(
            os.path.join(self.r, "etc/ssl/certs/autre.pem"), "erplibre-offline"
        )
        os.symlink("/etc/environment", os.path.join(self.r, "etc/lien"))
        self.assertEqual(ia.restes_environnement(self.r), ["etc/environment"])

    def test_a_clean_target_passes(self):
        res = ia.controles_inspection(self.r, PEM_INVENTE, False, False)
        self.assertIsNone(ia.premier_echec(res), res)
        self.assertIn("bundles-clean", res)
        self.assertIn("clock-notice-target", res)

    def test_the_authority_left_in_a_bundle_fails(self):
        _ecrire(
            os.path.join(self.r, "etc/ssl/certs/ca-certificates.crt"),
            PEM_INVENTE,
        )
        res = ia.controles_inspection(self.r, PEM_INVENTE, False, None)
        self.assertEqual(ia.premier_echec(res), "offline-residues")
        self.assertFalse(res["bundles-clean"][0])

    def test_anchor_and_missing_notice(self):
        _ecrire(
            os.path.join(
                self.r, ia.hl.ANCHOR_DIR.lstrip("/"), ia.hl.ANCHOR_NAME
            ),
            PEM_INVENTE,
        )
        res = ia.controles_inspection(self.r, PEM_INVENTE, False, True)
        self.assertFalse(res["offline-residues"][0])
        self.assertFalse(res["clock-notice-target"][0])

    def test_failed_stage_and_online(self):
        _ecrire(
            os.path.join(self.r, "var/lib/erplibre-install/status"), "rc=11\n"
        )
        res = ia.controles_inspection(self.r, None, True, None)
        self.assertEqual(ia.premier_echec(res), "stage-status")
        self.assertNotIn("bundles-clean", res)
        self.assertNotIn("clock-notice-target", res)

    def test_nothing_extracted(self):
        with tempfile.TemporaryDirectory() as vide:
            res = ia.controles_inspection(vide, None, True, None)
        self.assertEqual(ia.premier_echec(res), "extraction")


class FausseSocket:
    """Une socket série : `repondre(envoyé)` rend les octets que la cible
    renverrait, livrés en morceaux de `taille` pour couper les lectures."""

    def __init__(self, repondre, taille=3):
        self.repondre = repondre
        self.taille = taille
        self.file = b""
        self.envoye = []

    def settimeout(self, _t):
        pass

    def sendall(self, donnees):
        texte = donnees.decode()
        self.envoye.append(texte)
        self.file += self.repondre(texte)

    def recv(self, _n):
        if not self.file:
            raise socket.timeout()
        morceau, self.file = self.file[: self.taille], self.file[self.taille :]
        return morceau


def _jeton(texte):
    import re

    m = re.search(r"echo (FIN\S+) \$\?", texte)
    return m.group(1) if m else None


class LaConsoleDeLaCible(unittest.TestCase):
    def test_login_then_command_cut_mid_code(self):
        def repondre(texte):
            if texte == "\r":
                return b"\r\nerplibre login: "
            if texte == "compte\r":
                return b"Password: "
            if texte == MOT_DE_PASSE + "\r":
                return b"Last login\r\n[compte@h ~]$ "
            jeton = _jeton(texte)
            if jeton:
                return f"sortie\r\n{jeton} 28\r\n".encode()
            return b""

        fausse = FausseSocket(repondre)
        serie = ia.Serie(fausse, pause=lambda _s: None)
        serie.connexion("compte", MOT_DE_PASSE, delai=5)
        self.assertTrue(any("unset HISTFILE" in e for e in fausse.envoye))
        code, sortie = serie.commande("true", delai=5)
        self.assertEqual((code, sortie), (28, "sortie\n"))

    def test_terminal_marks_are_washed_out(self):
        # Le profil de systemd entoure chaque commande de marques OSC 3008 ;
        # une couleur ou le mode « bracketed paste » ajoutent des CSI.
        osc = "\x1b]3008;start=0;type=command;user=compte\x1b\\"
        fin = "\x1b]3008;end=0;exit=success\x07"

        def repondre(texte):
            if texte == "\r":
                return b"login: "
            if texte == "compte\r":
                return b"Password: "
            if texte == MOT_DE_PASSE + "\r":
                return b"[compte@h ~]$ "
            jeton = _jeton(texte)
            if jeton:
                return (
                    f"{osc}\x1b[?2004l\x1b[0;32mrunning\x1b[0m\r\n"
                    f"{jeton} 0\r\n{fin}"
                ).encode()
            return b""

        fausse = FausseSocket(repondre, taille=7)
        serie = ia.Serie(fausse, pause=lambda _s: None)
        serie.connexion("compte", MOT_DE_PASSE, delai=5)
        reglage = next(e for e in fausse.envoye if "unset HISTFILE" in e)
        for retire in ("PROMPT_COMMAND", "PS0", "PS1=''"):
            self.assertIn(retire, reglage)
        self.assertEqual(serie.commande("x", delai=5), (0, "running\n"))
        self.assertEqual(
            ia.derniere_ligne(serie.commande("x", delai=5)[1]), "running"
        )

    def test_escape_sequences(self):
        self.assertEqual(
            ia.sans_echappements(
                "\x1b]3008;a=b\x1b\\x\x1b]0;titre\x07y\x1b[1;31mz\x1b[0m\x1bc\r\n"
            ),
            "xyz\n",
        )
        self.assertEqual(ia.sans_echappements(None), "")

    def test_refused_login(self):
        def repondre(texte):
            if texte == "\r":
                return b"login: "
            if texte == "compte\r":
                return b"Password: "
            return b"\r\nLogin incorrect\r\n"

        serie = ia.Serie(FausseSocket(repondre), pause=lambda _s: None)
        with self.assertRaises(ValueError):
            serie.connexion("compte", "faux", delai=5)

    def test_no_prompt_times_out(self):
        serie = ia.Serie(FausseSocket(lambda _t: b""), pause=lambda _s: None)
        with self.assertRaises(TimeoutError):
            serie.attendre("login: ", 0.05)


class FausseSerie:
    """Rend, pour chaque commande, la sortie de la première clé de
    `table` qu'elle contient ; `table` peut tenir une liste consommée."""

    def __init__(self, table):
        self.table = table
        self.vues = []

    def commande(self, ligne, delai=0):
        self.vues.append(ligne)
        for cle, sortie in self.table.items():
            if cle in ligne:
                if isinstance(sortie, list):
                    return 0, sortie.pop(0) if len(sortie) > 1 else sortie[0]
                return 0, sortie
        return 0, ""


SAIN = {
    "is-system-running": "running\n",
    "--failed": "",
    "is-active gdm": "active\n",
    "env |": "",
    "trust list": "0\n",
}


class LesControlesDeLaCible(unittest.TestCase):
    def test_gnome(self):
        res = ia.controles_demarrage(FausseSerie(dict(SAIN)), "gnome")
        self.assertIsNone(ia.premier_echec(res), res)
        self.assertNotIn("odoo-http", res)

    def test_degraded_and_failed_units(self):
        table = dict(
            SAIN,
            **{
                "is-system-running": "degraded\n",
                "--failed": "x.service loaded failed failed X\n",
            },
        )
        res = ia.controles_demarrage(FausseSerie(table), "gnome")
        self.assertEqual(ia.premier_echec(res), "system-running")
        self.assertEqual(res["no-failed-unit"], (False, "x.service"))

    def test_odoo_is_waited_for(self):
        pauses = []
        table = dict(
            SAIN,
            **{
                "is-active erplibre": "active\nactive\n",
                "web/login": ["000", "000", "303"],
                "version_info": json.dumps(
                    {"result": {"server_version": "18.0"}}
                ),
            },
        )
        res = ia.controles_demarrage(
            FausseSerie(table), "odoo18", pause=pauses.append
        )
        self.assertIsNone(ia.premier_echec(res), res)
        self.assertEqual(len(pauses), 2)

    def test_odoo_that_never_answers(self):
        instants = iter([0, 10**6, 10**6])
        table = dict(SAIN, **{"is-active erplibre": "active\nactive\n"})
        res = ia.controles_demarrage(
            FausseSerie(table),
            "odoo18",
            pause=lambda _s: None,
            horloge=lambda: next(instants),
        )
        self.assertFalse(res["odoo-http"][0])
        self.assertFalse(res["odoo-version"][0])

    def test_home_extension(self):
        table = dict(
            SAIN,
            **{
                "readlink": "/home/compte/git/x/ext\n",
                "enabled-extensions": f"['{ia.EXTENSION_HOME}']\n",
            },
        )
        res = ia.controles_demarrage(FausseSerie(table), "home")
        self.assertIsNone(ia.premier_echec(res), res)
        res = ia.controles_demarrage(FausseSerie(dict(SAIN)), "home")
        self.assertEqual(ia.premier_echec(res), "home-extension")

    def test_trust_that_lists_nothing_is_not_clean(self):
        """Seul un « 0 » imprimé par grep après une liste lue passe : un
        trust absent, une sortie vide ou un compte non nul échouent."""
        for sortie, propre in (
            ("0\n", True),
            ("2\n", False),
            ("", False),
            ("bash: trust: command not found\n", False),
        ):
            with self.subTest(sortie=sortie):
                table = dict(SAIN, **{"trust list": sortie})
                serie = FausseSerie(table)
                res = ia.controles_demarrage(serie, "gnome")
                self.assertEqual(res["trust-clean"][0], propre, res)
                commande = next(v for v in serie.vues if "trust" in v)
                self.assertIn("&&", commande)
                self.assertNotIn("2>/dev/null", commande)

    def test_versions(self):
        self.assertEqual(ia.version_attendue("odoo18"), "18.0")
        self.assertIsNone(ia.version_attendue("gnome"))
        self.assertEqual(ia.version_odoo("pas du json"), "")


class LesVerdicts(unittest.TestCase):
    def test_exit_code(self):
        ok = ia.ligne_etape("install", "PASSED")
        saute = ia.ligne_etape("payload", "SKIPPED", "--online")
        tombe = ia.ligne_etape("inspection", "FAILED", "secret-absent-raw")
        self.assertEqual(ia.code_sortie([ok, saute]), 0)
        self.assertEqual(ia.code_sortie([ok, tombe, saute]), 1)
        self.assertEqual(ia.code_sortie([]), 1)
        self.assertEqual(ia.verdict_texte(tombe), "FAILED(secret-absent-raw)")
        self.assertEqual(len(ia.resume([ok, tombe])), 3)

    def test_scenario_skips(self):
        course = mock.Mock(args=_args("--expect-refusal"))
        self.assertEqual(ia.sautee(course, "inspection"), "--expect-refusal")
        self.assertIsNone(ia.sautee(course, "disk-intact"))
        course = mock.Mock(args=_args("--online"))
        self.assertEqual(ia.sautee(course, "payload"), "--online")
        self.assertEqual(ia.sautee(course, "disk-intact"), "no refusal")

    def test_a_failed_step_skips_the_rest(self):
        course = mock.Mock(args=_args(), rapport={"etapes": []})
        appels = []

        def tombe(_c):
            appels.append("iso")
            raise ia.Echec("build-iso-1")

        with mock.patch.object(ia, "ETAPES", (("iso", tombe), ("key", tombe))):
            ia.mener_etapes(course)
        etapes = course.rapport["etapes"]
        self.assertEqual(appels, ["iso"])
        self.assertEqual(etapes[0]["verdict"], "FAILED")
        self.assertEqual(ia.verdict_texte(etapes[1]), "SKIPPED(after-iso)")
        self.assertEqual(ia.code_sortie(etapes), 1)

    def test_a_tool_error_is_a_verdict(self):
        course = mock.Mock(args=_args(), rapport={"etapes": []})

        def casse(_c):
            raise OSError("disque")

        with mock.patch.object(ia, "ETAPES", (("iso", casse),)):
            ia.mener_etapes(course)
        self.assertEqual(
            ia.verdict_texte(course.rapport["etapes"][0]),
            "FAILED(error-OSError)",
        )


class LeDefaire(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.maison = self.tmp.name
        self.longtest = os.path.join(self.maison, ".erplibre", "longtest")
        os.makedirs(self.longtest)
        self.env = mock.patch.dict(os.environ, {"HOME": self.maison})
        self.env.start()

    def tearDown(self):
        self.env.stop()
        self.tmp.cleanup()

    def rapport(self, nom, dossier, **champs):
        doc = {
            "outil": ia.OUTIL,
            "dry_run": False,
            "pid": 0,
            "dossier": dossier,
            "processus": [],
            "defait": False,
            **champs,
        }
        chemin = os.path.join(self.longtest, nom + ".json")
        with open(chemin, "w", encoding="utf-8") as fh:
            json.dump(doc, fh)
        return chemin

    def test_safe_directory(self):
        bon = os.path.join(self.longtest, "archiso-usb-20260101-000000")
        os.makedirs(bon)
        self.assertTrue(ia.dossier_sur(bon))
        self.assertFalse(ia.dossier_sur(os.path.join(self.longtest, "autre")))
        self.assertFalse(ia.dossier_sur(self.maison))
        self.assertFalse(ia.dossier_sur(""))
        lien = os.path.join(self.longtest, "archiso-usb-20260101-000001")
        os.symlink(self.maison, lien)
        self.assertFalse(ia.dossier_sur(lien))

    def test_own_processes_only(self):
        self.assertTrue(
            ia.processus_est_le_notre(["qemu", "-name", "vm-a"], "vm-a")
        )
        self.assertTrue(
            ia.processus_est_le_notre(
                ["qsd", "type=fuse,mountpoint=/r/v.raw,x=y"], "/r/v.raw"
            )
        )
        self.assertFalse(
            ia.processus_est_le_notre(["qemu", "-name", "vm-ab"], "vm-a")
        )
        self.assertFalse(ia.processus_est_le_notre(["x"], ""))

    def test_mountinfo(self):
        vue = os.path.join(self.maison, "vue.raw")
        info = os.path.join(self.maison, "mountinfo")
        _ecrire(info, f"40 30 0:50 / {vue} ro,nosuid - fuse x rw\n")
        self.assertTrue(ia.vue_montee(vue, info))
        self.assertFalse(ia.vue_montee(vue + "2", info))

    def test_remove_a_read_only_tree(self):
        arbre = os.path.join(self.maison, "extrait")
        _ecrire(os.path.join(arbre, "etc/x"), "x", mode=0o000)
        os.chmod(os.path.join(arbre, "etc"), stat.S_IRUSR | stat.S_IXUSR)
        self.assertTrue(ia.retirer_arbre(arbre))
        self.assertTrue(ia.retirer_arbre(arbre))

    def _detruire(self, reponse, dry_run=False):
        sortie = io.StringIO()
        with (
            mock.patch.object(ia, "autre_descente", return_value=[]),
            mock.patch("builtins.input", return_value=reponse),
            contextlib.redirect_stdout(sortie),
        ):
            code = ia.detruire(None, dry_run=dry_run)
        return code, sortie.getvalue()

    def test_detruire_lists_then_removes(self):
        dossier = os.path.join(self.longtest, "archiso-usb-20260101-000000")
        _ecrire(os.path.join(dossier, "vm/cible.qcow2"), "x")
        chemin = self.rapport("archiso-usb-20260101-000000", dossier)
        code, sortie = self._detruire("OUI", dry_run=True)
        self.assertEqual(code, 0)
        self.assertIn(dossier, sortie)
        self.assertTrue(os.path.isdir(dossier))
        self.assertEqual(self._detruire("non")[0], 1)
        self.assertTrue(os.path.isdir(dossier))
        self.assertEqual(self._detruire("OUI")[0], 0)
        self.assertFalse(os.path.exists(dossier))
        with open(chemin, encoding="utf-8") as fh:
            self.assertTrue(json.load(fh)["defait"])
        self.assertEqual(self._detruire("OUI")[0], 0)

    def test_detruire_never_removes_a_foreign_directory(self):
        etranger = os.path.join(self.maison, ".erplibre", "iso")
        os.makedirs(etranger)
        self.rapport("archiso-usb-20260101-000000", etranger)
        code, _sortie = self._detruire("OUI")
        self.assertEqual(code, 1)
        self.assertTrue(os.path.isdir(etranger))

    def test_detruire_waits_for_another_long_test(self):
        with (
            mock.patch.object(ia, "autre_descente", return_value=[4242]),
            contextlib.redirect_stdout(io.StringIO()),
        ):
            self.assertEqual(ia.detruire(None), 1)

    def test_reports_of_others_and_plans_are_ignored(self):
        dossier = os.path.join(self.longtest, "archiso-usb-20260101-000000")
        os.makedirs(dossier)
        self.rapport("archiso-usb-20260101-000000", dossier, outil="autre")
        self.rapport("archiso-usb-20260101-000001", dossier, dry_run=True)
        self.assertEqual(ia.dernier_rapport_a_defaire(), ("", {}))


class LePlanABlanc(unittest.TestCase):
    def test_dry_run_creates_nothing(self):
        with tempfile.TemporaryDirectory() as maison:
            iso = os.path.join(maison, "erplibre-archlinux-x-x86_64.iso")
            _ecrire(iso, "")
            paquet = {
                "dossier": "/p/gnome-x",
                "profil": "gnome",
                "erreurs": [],
            }
            sortie = io.StringIO()
            with (
                mock.patch.dict(os.environ, {"HOME": maison}),
                mock.patch.object(
                    ia.su, "iso_erplibre_locale", return_value=iso
                ),
                mock.patch.object(
                    ia.su, "paquets_hors_ligne", return_value=[paquet]
                ),
                mock.patch.object(
                    ia.subprocess, "run", side_effect=AssertionError("run")
                ),
                mock.patch.object(
                    ia.subprocess, "Popen", side_effect=AssertionError("Popen")
                ),
                contextlib.redirect_stdout(sortie),
            ):
                code = ia.mener(["--dry-run", "--rtc-offset-days", "60"])
            texte = sortie.getvalue()
            longtest = os.path.join(maison, ".erplibre", "longtest")
            fichiers = os.listdir(longtest)
            self.assertEqual(code, 0)
            self.assertFalse(
                [
                    f
                    for f in fichiers
                    if os.path.isdir(os.path.join(longtest, f))
                ]
            )
            rapports = [f for f in fichiers if f.endswith("-dryrun.json")]
            self.assertEqual(len(rapports), 1)
            with open(
                os.path.join(longtest, rapports[0]), encoding="utf-8"
            ) as fh:
                rapport = json.load(fh)
            self.assertEqual(rapport["outil"], ia.OUTIL)
            self.assertTrue(rapport["dry_run"])
            self.assertIn("erplibre.answers=<masqué>", texte)
            self.assertIn("-nic none", texte)
            self.assertIn("-rtc base=", texte)
            self.assertIn("/p/gnome-x", texte)


class LInscription(unittest.TestCase):
    def test_it_is_executable(self):
        self.assertTrue(os.access(SCRIPT, os.X_OK))

    def test_the_lock_and_the_undo_know_it(self):
        from script.todo.longtest_menu import SCRIPTS_DEFAISABLES

        self.assertIn("install_archiso_usb.py", descente.SCRIPTS)
        self.assertIn("install_archiso_usb.py", SCRIPTS_DEFAISABLES)
        self.assertTrue(
            descente._execute_un_script(
                ["python3", "long_test/install_archiso_usb.py"]
            )
        )

    def test_it_never_writes_into_the_catalogue(self):
        """Sous un même HOME : chaque chemin de la course, et chaque
        sortie que les deux constructions reçoivent, sous le dossier de
        course et hors du catalogue. Une option de sortie absente
        laisserait l'outil écrire à son défaut, dans le catalogue : leur
        présence est exigée. Le cache pacman, partagé par toute
        construction, reste au défaut de build_iso (docstring du
        module)."""
        with (
            tempfile.TemporaryDirectory() as maison,
            mock.patch.dict(os.environ, {"HOME": maison}),
        ):
            *_r, dossier = ia.chemins_de_course("20260101-000000")
            catalogue = ia.su.dossier_iso()
            self.assertTrue(catalogue.startswith(maison + os.sep))
            c = ia.fichiers(dossier)
            iso = os.path.join(catalogue, "erplibre-inventee.iso")
            sorties = {
                "construction": (
                    ia.argv_construction_iso(c, "develop"),
                    ("--output-dir", "--work-dir"),
                ),
                "fabrique": (
                    ia.argv_fabrique(c, "gnome", iso, "develop", "/g"),
                    ("--out",),
                ),
            }
            chemins = dict(c)
            for nom, (argv, options) in sorties.items():
                self.assertNotIn("--pkg-cache", argv)
                for option in options:
                    with self.subTest(nom=nom, option=option):
                        self.assertIn(option, argv)
                        chemins[f"{nom} {option}"] = argv[
                            argv.index(option) + 1
                        ]
            for cle, chemin in chemins.items():
                with self.subTest(cle=cle):
                    reel = os.path.realpath(chemin)
                    self.assertTrue(
                        reel == os.path.realpath(dossier)
                        or reel.startswith(os.path.realpath(dossier) + os.sep)
                    )
                    self.assertFalse(
                        reel.startswith(os.path.realpath(catalogue) + os.sep)
                    )


if __name__ == "__main__":
    unittest.main()
