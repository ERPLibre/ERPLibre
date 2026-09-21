#!/usr/bin/env python3
# © 2026 TechnoLibre (http://www.technolibre.ca)
# License AGPL-3.0 or later (http://www.gnu.org/licenses/agpl)
"""Adresse stable d'une VM : réservation DHCP sur l'hôte, bail gardé dans
l'invité.

Ce que ces tests gardent :

- les deux mécanismes sont actifs par défaut, et chacun se retire seul ;
- la réservation est idempotente, remplace ce qui est périmé et ne touche
  pas à la réservation d'un autre domaine existant ;
- un déploiement qui s'arrête avant sa VM ne réserve rien, et le processus
  détaché tourne sans terminal, hors des commandes que le déploiement
  attend ;
- l'attente du bail s'arrête dès que le domaine n'existe plus, sans rien
  réserver, et continue sur une erreur passagère de virsh ;
- l'annonce de sudo du mode --ip-reservation-only dit ce que fait ce mode ;
- le processus détaché écrit dans un journal par VM, au foyer de qui a lancé
  le déploiement, et chaque passage y finit par une ligne horodatée qui dit
  son issue ;
- le script de l'invité pose « SendRelease=no » sur le fichier .network que
  systemd-networkd applique réellement, et ne fait rien sans networkd ;
- chaque chemin de suppression retire la réservation AVANT « undefine », et
  seulement quand la suppression a lieu ;
- la question du formulaire et des invites atteint la commande.
"""

import asyncio
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import yaml

sys.argv = ["todo.py"]
from script.qemu import deploy_qemu as DQ  # noqa: E402
from script.todo import qemu_install_monitor as mon  # noqa: E402
from script.todo import qemu_privilege  # noqa: E402
from script.todo.deploy_form_lib import (  # noqa: E402
    STABLE_IP_CHOICES,
    build_spec,
    stable_ip_choice,
    stable_ip_flags,
)
from script.todo.todo import TODO  # noqa: E402
from script.vm import backend as vm_backend  # noqa: E402

try:
    import textual  # noqa: F401

    TEXTUAL = True
except Exception:  # pragma: no cover - dépend de l'environnement
    TEXTUAL = False

MAC = "52:54:00:0a:0b:0c"
AUTRE_MAC = "52:54:00:0d:0e:0f"

RESEAU_XML = """<network>
  <name>default</name>
  <ip address='10.99.7.1' netmask='255.255.255.0'>
    <dhcp>
      <range start='10.99.7.2' end='10.99.7.254'/>
      <host mac='{mac}' name='{nom}' ip='{ip}'/>
    </dhcp>
  </ip>
  <ip family='ipv6' address='fd00:99::1' prefix='64'>
    <dhcp>
      <host id='0:1:0:1:aa' name='v6' ip='fd00:99::5'/>
    </dhcp>
  </ip>
</network>
"""


def args_de(*argv):
    args = DQ.build_parser().parse_args(["--name", "vm-a", *argv])
    args.hostname = "vm-a"
    return args


class LesOptions(unittest.TestCase):
    def test_both_mechanisms_are_on_by_default(self):
        args = args_de()
        self.assertTrue(args.ip_reservation)
        self.assertTrue(args.keep_lease)
        self.assertFalse(args.ip_reservation_only)

    def test_each_mechanism_turns_off_alone(self):
        args = args_de("--no-ip-reservation")
        self.assertFalse(args.ip_reservation)
        self.assertTrue(args.keep_lease)
        args = args_de("--no-keep-lease")
        self.assertTrue(args.ip_reservation)
        self.assertFalse(args.keep_lease)

    def test_the_positive_form_is_accepted(self):
        args = args_de("--ip-reservation", "--keep-lease")
        self.assertTrue(args.ip_reservation)
        self.assertTrue(args.keep_lease)

    def test_reservation_only_needs_a_name(self):
        with mock.patch.object(
            sys, "argv", ["deploy_qemu.py", "--ip-reservation-only"]
        ):
            with self.assertRaises(SystemExit) as fin:
                DQ.main()
        self.assertIn("--name", str(fin.exception.code))


class LeXmlDeLaReservation(unittest.TestCase):
    def test_it_reads_ipv4_hosts_only(self):
        hotes = DQ.dhcp_hosts(
            RESEAU_XML.format(mac=MAC.upper(), nom="vm-a", ip="10.99.7.40")
        )
        self.assertEqual([{"mac": MAC, "name": "vm-a", "ip": "10.99.7.40"}], hotes)

    def test_an_unreadable_xml_gives_nothing(self):
        self.assertEqual([], DQ.dhcp_hosts("<"))

    def test_the_host_element_names_mac_name_and_ip(self):
        xml = DQ.dhcp_host_xml(MAC.upper(), "vm-a", "10.99.7.40")
        self.assertEqual(f'<host mac="{MAC}" name="vm-a" ip="10.99.7.40"/>', xml)

    def test_a_deletion_names_the_mac_alone(self):
        self.assertEqual(f'<host mac="{MAC}"/>', DQ.dhcp_host_xml(MAC))

    def test_attribute_values_are_escaped(self):
        import xml.etree.ElementTree as ET

        nom = "a\"b'<c&"
        hote = ET.fromstring(DQ.dhcp_host_xml(MAC, nom, "10.99.7.40"))
        self.assertEqual(nom, hote.get("name"))

    def test_live_and_config_on_an_active_network(self):
        cmd = DQ.net_update_cmd("default", "add", "<host/>", True)
        self.assertEqual(
            [
                "virsh",
                "-c",
                DQ.LIBVIRT_URI,
                "net-update",
                "default",
                "add",
                "ip-dhcp-host",
                "<host/>",
                "--live",
                "--config",
            ],
            cmd,
        )

    def test_config_only_on_a_stopped_network(self):
        cmd = DQ.net_update_cmd("default", "delete", "<host/>", False)
        self.assertEqual(["--config"], cmd[-1:])
        self.assertNotIn("--live", cmd)


def hote(mac, nom, ip):
    return {"mac": mac, "name": nom, "ip": ip}


class LePlan(unittest.TestCase):
    def test_an_exact_reservation_changes_nothing(self):
        plan = DQ.reservation_plan(
            [hote(MAC, "vm-a", "10.99.7.40")], MAC, "vm-a", "10.99.7.40", set()
        )
        self.assertEqual(([], False, ""), plan)

    def test_no_reservation_adds_one(self):
        plan = DQ.reservation_plan([], MAC, "vm-a", "10.99.7.40", set())
        self.assertEqual(([], True, ""), plan)

    def test_a_stale_reservation_of_the_same_mac_is_replaced(self):
        perimee = hote(MAC, "vm-a", "10.99.7.41")
        plan = DQ.reservation_plan([perimee], MAC, "vm-a", "10.99.7.40", {MAC})
        self.assertEqual(([perimee], True, ""), plan)

    def test_a_leftover_name_of_a_vanished_vm_is_replaced(self):
        """Même nom, MAC qu'aucun domaine ne porte : une VM détruite hors du
        menu, puis redéployée sous le même nom."""
        restee = hote(AUTRE_MAC, "vm-a", "10.99.7.41")
        plan = DQ.reservation_plan([restee], MAC, "vm-a", "10.99.7.40", {MAC})
        self.assertEqual(([restee], True, ""), plan)

    def test_another_live_domain_is_never_touched(self):
        autre = hote(AUTRE_MAC, "vm-b", "10.99.7.40")
        a_retirer, a_ajouter, conflit = DQ.reservation_plan(
            [autre], MAC, "vm-a", "10.99.7.40", {MAC, AUTRE_MAC}
        )
        self.assertEqual([], a_retirer)
        self.assertFalse(a_ajouter)
        self.assertIn(AUTRE_MAC, conflit)

    def test_unrelated_reservations_are_left_alone(self):
        voisine = hote(AUTRE_MAC, "vm-b", "10.99.7.50")
        plan = DQ.reservation_plan(
            [voisine], MAC, "vm-a", "10.99.7.40", {MAC, AUTRE_MAC}
        )
        self.assertEqual(([], True, ""), plan)


class FauxRunner:
    """Runner qui note les commandes et rend toujours 0."""

    def __init__(self):
        self.use_sudo = False
        self.dry_run = False
        self.cmds = []

    def run(self, cmd, **_kw):
        self.cmds.append(cmd)
        return (0, "")


class LaReservationSurLHote(unittest.TestCase):
    def reserve(self, xml, domaines=frozenset()):
        runner = FauxRunner()
        with (
            mock.patch.object(DQ, "network_state", return_value=(True, True)),
            mock.patch.object(DQ, "virsh_out", return_value=xml),
            mock.patch.object(DQ, "domain_macs", return_value=set(domaines)),
        ):
            ok = DQ.ip_reserve("default", "vm-a", MAC, "10.99.7.40", runner)
        return ok, runner.cmds

    def test_a_first_reservation_is_added_live_and_persistent(self):
        ok, cmds = self.reserve("<network/>")
        self.assertTrue(ok)
        self.assertEqual(1, len(cmds))
        self.assertEqual("add", cmds[0][5])
        self.assertIn(MAC, cmds[0][7])
        self.assertIn("10.99.7.40", cmds[0][7])
        self.assertEqual(["--live", "--config"], cmds[0][-2:])

    def test_a_second_run_changes_nothing(self):
        xml = RESEAU_XML.format(mac=MAC, nom="vm-a", ip="10.99.7.40")
        ok, cmds = self.reserve(xml)
        self.assertTrue(ok)
        self.assertEqual([], cmds)

    def test_a_stale_reservation_is_deleted_before_the_add(self):
        xml = RESEAU_XML.format(mac=MAC, nom="vm-a", ip="10.99.7.41")
        ok, cmds = self.reserve(xml)
        self.assertTrue(ok)
        self.assertEqual(["delete", "add"], [c[5] for c in cmds])

    def test_a_conflict_with_a_live_domain_changes_nothing(self):
        xml = RESEAU_XML.format(mac=AUTRE_MAC, nom="vm-b", ip="10.99.7.40")
        ok, cmds = self.reserve(xml, {MAC, AUTRE_MAC})
        self.assertFalse(ok)
        self.assertEqual([], cmds)

    def test_no_libvirt_network_no_reservation(self):
        runner = FauxRunner()
        self.assertFalse(DQ.ip_reserve_for("vm-a", None, "10.99.7.40", runner))
        self.assertEqual([], runner.cmds)

    def test_an_unreachable_lease_is_not_reserved(self):
        """Un bail précoce, pris avant que cloud-init ne nomme la VM, peut
        rester dans la table sans mener nulle part."""
        runner = FauxRunner()
        with mock.patch.object(DQ, "_ip_reachable", return_value=False):
            self.assertFalse(DQ.ip_reserve_for("vm-a", "default", "10.99.7.40", runner))
        self.assertEqual([], runner.cmds)

    def test_the_mac_is_read_on_the_named_network(self):
        sortie = (
            " Interface   Type      Source    Modèle   MAC\n"
            "-------------------------------------------\n"
            f" vnet1   bridge   br0   virtio   {AUTRE_MAC}\n"
            f" vnet2   network   default   virtio   {MAC.upper()}\n"
        )
        with mock.patch.object(DQ, "virsh_out", return_value=sortie):
            self.assertEqual(MAC, DQ.domain_mac_on("vm-a", "default", False))
            self.assertEqual("", DQ.domain_mac_on("vm-a", "autre", False))


class LeDeploiement(unittest.TestCase):
    """main() : la réservation suit le bail, ou part en arrière-plan."""

    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        # Les noms que wait_for_ip a reçus : un appel = un bail attendu.
        self.attentes = []
        # Le journal du processus détaché va au foyer de l'appelant : un
        # foyer temporaire, pour n'écrire nulle part ailleurs.
        self.foyer = Path(self._tmp.name) / "foyer"
        foyer = mock.patch.object(DQ, "invoking_home", return_value=self.foyer)
        foyer.start()
        self.addCleanup(foyer.stop)

    def deploie(self, *argv, ip="10.99.7.40", virt=None, sonde=None):
        """Lance main() avec chaque étape système remplacée par un faux.

        Disque et seed vont dans un répertoire temporaire : l'annulation d'un
        déploiement raté n'y retire que ce qui s'y trouve. `virt` et `sonde`
        remplacent virt_install et preflight_firmware, pour les faire
        échouer. Rend les réservations demandées, tout de suite (« now ») et
        en arrière-plan (« later »).
        """
        appels = self.reserves = {"now": [], "later": []}

        def attendre(nom, *_a):
            self.attentes.append(nom)
            if isinstance(ip, Exception):
                raise ip
            return ip

        with (
            mock.patch.object(
                sys,
                "argv",
                [
                    "deploy_qemu.py",
                    "--name",
                    "vm-a",
                    "--no-sudo",
                    "--no-git-identity",
                    "--disk-dir",
                    self._tmp.name,
                    "--seed-dir",
                    self._tmp.name,
                    *argv,
                ],
            ),
            mock.patch.object(DQ, "ensure_tools"),
            mock.patch.object(DQ, "domaine_present", return_value=False),
            mock.patch.object(DQ, "preflight_firmware", sonde or mock.Mock()),
            mock.patch.object(DQ, "download_image"),
            mock.patch.object(DQ, "verify_pinned_sha256"),
            mock.patch.object(DQ, "verify_sha256"),
            mock.patch.object(DQ, "prepare_disk"),
            mock.patch.object(DQ, "build_seed"),
            mock.patch.object(DQ, "ensure_network"),
            mock.patch.object(DQ, "cache_bypass_apply"),
            mock.patch.object(DQ, "virt_install", virt or mock.Mock()),
            mock.patch.object(DQ, "wait_for_ip", side_effect=attendre),
            mock.patch.object(
                DQ,
                "ip_reserve_for",
                side_effect=lambda *a: appels["now"].append(a),
            ),
            mock.patch.object(
                DQ,
                "ip_reserve_later",
                side_effect=lambda a: appels["later"].append(a.name),
            ),
            mock.patch("builtins.print"),
        ):
            DQ.main()
        return appels

    def test_the_first_lease_is_reserved(self):
        appels = self.deploie()
        self.assertEqual(1, len(appels["now"]))
        nom, reseau, ip, _runner = appels["now"][0]
        self.assertEqual(("vm-a", "default", "10.99.7.40"), (nom, reseau, ip))

    def test_a_vm_deleted_during_the_wait_ends_it_without_reserving(self):
        appels = self.deploie(ip=DQ.DomaineDisparu("vm-a"))
        self.assertEqual(["vm-a"], self.attentes)
        self.assertEqual({"now": [], "later": []}, appels)

    def test_no_wait_hands_the_reservation_to_a_background_process(self):
        appels = self.deploie("--no-wait-ip")
        self.assertEqual([], appels["now"])
        self.assertEqual(["vm-a"], appels["later"])

    def test_no_reservation_means_none_at_all(self):
        self.assertEqual({"now": [], "later": []}, self.deploie("--no-ip-reservation"))
        self.assertEqual(
            {"now": [], "later": []},
            self.deploie("--no-ip-reservation", "--no-wait-ip"),
        )

    def test_a_host_bridge_gets_no_background_process(self):
        appels = self.deploie("--no-wait-ip", "--network", "bridge=br0,model=virtio")
        self.assertEqual([], appels["later"])

    def test_a_deploy_that_stops_before_its_vm_reserves_nothing(self):
        """Sonde de firmware refusée, virt-install en échec : aucun domaine,
        donc aucun bail à attendre ni réservation à poser, pas même en
        arrière-plan."""
        for etape in ("sonde", "virt"):
            for argv in ((), ("--no-wait-ip",)):
                with self.subTest(etape=etape, argv=argv):
                    self.attentes.clear()
                    echec = mock.Mock(side_effect=SystemExit("échec"))
                    with self.assertRaises(SystemExit) as fin:
                        self.deploie(*argv, **{etape: echec})
                    self.assertEqual("échec", fin.exception.code)
                    echec.assert_called_once()
                    self.assertEqual([], self.attentes)
                    self.assertEqual({"now": [], "later": []}, self.reserves)

    def test_the_reservation_comes_after_the_rollback_block(self):
        """Garde-fou de source : réserver suppose le domaine, qui n'existe
        qu'à la sortie du bloc « with Defaire ». Un appel à l'intérieur
        laisserait une réservation à un déploiement annulé."""
        import inspect

        lignes = inspect.getsource(DQ.main).splitlines()

        def retrait(ligne):
            return len(ligne) - len(ligne.lstrip())

        def derniere(motif):
            return max(n for n, x in enumerate(lignes) if motif in x)

        i_bloc = derniere("with Defaire(")
        i_virt = derniere("virt_install(args, disk")
        # Première ligne, après virt-install, revenue au niveau du « with » :
        # le bloc est refermé là.
        i_sortie = next(
            n
            for n in range(i_virt + 1, len(lignes))
            if lignes[n].strip() and retrait(lignes[n]) <= retrait(lignes[i_bloc])
        )
        for appel in (
            "reserver = ",
            "ip_reserve_later(args)",
            "ip_reserve_for(args.name",
        ):
            with self.subTest(appel=appel):
                apres = [n for n, x in enumerate(lignes) if appel in x and n > i_bloc]
                self.assertTrue(apres)
                for n in apres:
                    self.assertLess(i_sortie, n)

    def test_the_reservation_only_mode_skips_the_deploy_guards(self):
        """Le processus détaché vise une VM DÉFINIE : le refus d'un domaine
        existant et la sonde de firmware, qui gardent un déploiement, ne le
        concernent pas et l'arrêteraient à tort."""
        with (
            mock.patch.object(
                sys,
                "argv",
                [
                    "deploy_qemu.py",
                    "--ip-reservation-only",
                    "--name",
                    "vm-a",
                    "--no-sudo",
                ],
            ),
            mock.patch.object(DQ, "domaine_present", return_value=True) as present,
            mock.patch.object(DQ, "preflight_firmware") as sonde,
            mock.patch.object(DQ, "wait_for_ip", return_value="10.99.7.40"),
            mock.patch.object(
                DQ, "ip_reserve_for", return_value=DQ.IssueReservation(True, "ok")
            ) as reserve,
            mock.patch("builtins.print"),
            self.assertRaises(SystemExit) as fin,
        ):
            DQ.main()
        self.assertEqual(0, fin.exception.code)
        present.assert_not_called()
        sonde.assert_not_called()
        self.assertEqual(("vm-a", "default", "10.99.7.40"), reserve.call_args.args[:3])

    def test_the_background_process_has_no_terminal_and_is_not_awaited(self):
        """Nouvelle session, entrée sur /dev/null et sortie dans un fichier :
        sans terminal de contrôle, aucun SIGTTIN ni SIGTTOU ne peut l'arrêter.
        Lancé hors de Runner.run, il n'entre dans aucune surveillance d'enfant
        arrêté, et le déploiement rend la main sans l'attendre."""
        args = args_de("--no-sudo")
        with (
            mock.patch.object(DQ.subprocess, "Popen") as popen,
            mock.patch.object(DQ, "run_watched") as surveille,
            mock.patch("builtins.print"),
        ):
            DQ.ip_reserve_later(args)
        kw = popen.call_args.kwargs
        self.assertTrue(kw["start_new_session"])
        self.assertIs(subprocess.DEVNULL, kw["stdin"])
        self.assertEqual(str(DQ.ip_reservation_log("vm-a")), kw["stdout"].name)
        self.assertIs(subprocess.STDOUT, kw["stderr"])
        surveille.assert_not_called()
        popen.return_value.wait.assert_not_called()
        popen.return_value.communicate.assert_not_called()

    def test_the_background_process_reruns_this_script(self):
        args = args_de("--no-sudo")
        with mock.patch.object(DQ.subprocess, "Popen") as popen:
            with mock.patch("builtins.print"):
                DQ.ip_reserve_later(args)
        cmd = popen.call_args.args[0]
        self.assertEqual(str(Path(DQ.__file__).resolve()), cmd[1])
        self.assertIn("--ip-reservation-only", cmd)
        self.assertEqual("vm-a", cmd[cmd.index("--name") + 1])
        self.assertIn("--no-sudo", cmd)
        self.assertTrue(popen.call_args.kwargs["start_new_session"])

    def programme(self, euid, sans_mot_de_passe):
        """Lance ip_reserve_later avec sudo ; rend (Popen, sonde, sortie)."""
        args = args_de()
        with (
            mock.patch.object(DQ.os, "geteuid", return_value=euid),
            mock.patch.object(
                DQ, "sudo_without_prompt", return_value=sans_mot_de_passe
            ) as sonde,
            mock.patch.object(DQ.subprocess, "Popen") as popen,
            mock.patch("builtins.print") as imprime,
        ):
            DQ.ip_reserve_later(args)
        sortie = "\n".join(str(c.args[0]) for c in imprime.call_args_list)
        return popen, sonde, sortie

    def test_a_sudo_asking_a_password_schedules_nothing(self):
        """Hors root, un sudo qui demande un mot de passe ferait échouer
        chaque virsh du processus détaché : rien n'est lancé, et la commande
        à lancer soi-même remplace l'annonce."""
        popen, _sonde, sortie = self.programme(1000, False)
        popen.assert_not_called()
        self.assertNotIn("posée en arrière-plan", sortie)
        self.assertIn("non programmée", sortie)
        self.assertIn("--ip-reservation-only --name vm-a", sortie)
        self.assertIn("--network network=default,model=virtio", sortie)

    def test_a_passwordless_sudo_schedules_it(self):
        popen, sonde, sortie = self.programme(1000, True)
        sonde.assert_called_once_with()
        popen.assert_called_once()
        self.assertIn("posée en arrière-plan", sortie)

    def test_root_needs_no_probe(self):
        popen, sonde, _sortie = self.programme(0, False)
        sonde.assert_not_called()
        popen.assert_called_once()

    def test_the_probe_runs_like_the_detached_process(self):
        """La sonde ignore le ticket en cache et n'a pas de terminal."""
        reponse = subprocess.CompletedProcess([], 0)
        with mock.patch.object(DQ.subprocess, "run", return_value=reponse) as run:
            self.assertTrue(DQ.sudo_without_prompt())
        self.assertEqual(["sudo", "-n", "-k", "true"], run.call_args.args[0])
        self.assertTrue(run.call_args.kwargs["start_new_session"])
        self.assertIs(subprocess.DEVNULL, run.call_args.kwargs["stdin"])
        for effet in (subprocess.CompletedProcess([], 1), OSError("absent")):
            with self.subTest(effet=effet):
                with mock.patch.object(DQ.subprocess, "run") as run:
                    if isinstance(effet, Exception):
                        run.side_effect = effet
                    else:
                        run.return_value = effet
                    self.assertFalse(DQ.sudo_without_prompt())


class LeJournalDeReservation(unittest.TestCase):
    """Le journal du processus détaché : où il vit, à qui il appartient, et
    la ligne horodatée qui clôt chaque passage."""

    HORO = r"^\d{4}-\d\d-\d\d \d\d:\d\d:\d\d [+-]\d{4} "

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.foyer = Path(tmp.name) / "foyer"
        self.foyer.mkdir()
        foyer = mock.patch.object(DQ, "invoking_home", return_value=self.foyer)
        foyer.start()
        self.addCleanup(foyer.stop)

    def test_one_log_per_vm_next_to_the_deploy_logs(self):
        self.assertEqual(
            self.foyer / ".erplibre/qemu-install/vm-a-ip-reservation.log",
            DQ.ip_reservation_log("vm-a"),
        )
        self.assertEqual(
            "vm_b_-ip-reservation.log", DQ.ip_reservation_log("vm/b ").name
        )

    def lance_plus_tard(self):
        args = args_de("--no-sudo")
        with (
            mock.patch.object(DQ.subprocess, "Popen") as popen,
            mock.patch("builtins.print") as imprime,
        ):
            DQ.ip_reserve_later(args)
        sortie = "\n".join(str(c.args[0]) for c in imprime.call_args_list)
        return popen.call_args.kwargs, sortie

    def test_the_deploy_names_the_log_the_process_writes_to(self):
        journal = DQ.ip_reservation_log("vm-a")
        kw, sortie = self.lance_plus_tard()
        self.assertEqual(str(journal), kw["stdout"].name)
        self.assertEqual("a", kw["stdout"].mode)
        self.assertTrue(kw["stdout"].closed)
        self.assertIs(subprocess.STDOUT, kw["stderr"])
        self.assertIn(str(journal), sortie)

    def test_a_new_run_appends_to_the_previous_one(self):
        journal = DQ.ip_reservation_log("vm-a")
        journal.parent.mkdir(parents=True)
        journal.write_text("passage précédent\n", encoding="utf-8")
        kw, _sortie = self.lance_plus_tard()
        self.assertEqual("passage précédent\n", journal.read_text(encoding="utf-8"))
        self.assertEqual("a", kw["stdout"].mode)

    def test_an_unopenable_log_still_starts_the_process(self):
        with mock.patch.object(DQ, "open_user_log", side_effect=OSError("refus")):
            kw, sortie = self.lance_plus_tard()
        self.assertIs(subprocess.DEVNULL, kw["stdout"])
        self.assertIn("impossible à ouvrir", sortie)
        self.assertIn("posée en arrière-plan", sortie)

    def ouvre_sous_sudo(self, chemin):
        with (
            mock.patch.dict(DQ.os.environ, {"SUDO_UID": "1234", "SUDO_GID": "567"}),
            mock.patch.object(DQ.os, "geteuid", return_value=0),
            mock.patch.object(DQ.os, "chown") as chown,
        ):
            DQ.open_user_log(chemin).close()
        return [c.args for c in chown.call_args_list]

    def test_under_sudo_what_is_created_goes_back_to_the_caller(self):
        """Un répertoire du foyer laissé à root fermerait au menu le dossier
        où il range ses propres journaux."""
        journal = DQ.ip_reservation_log("vm-a")
        appels = self.ouvre_sous_sudo(journal)
        self.assertEqual(
            [
                (journal.parent.parent, 1234, 567),
                (journal.parent, 1234, 567),
                (journal, 1234, 567),
            ],
            appels,
        )

    def test_under_sudo_an_existing_directory_keeps_its_owner(self):
        journal = DQ.ip_reservation_log("vm-a")
        journal.parent.mkdir(parents=True)
        self.assertEqual([(journal, 1234, 567)], self.ouvre_sous_sudo(journal))

    def test_without_sudo_nothing_changes_owner(self):
        with (
            mock.patch.object(DQ.os, "geteuid", return_value=1000),
            mock.patch.object(DQ.os, "chown") as chown,
        ):
            DQ.open_user_log(DQ.ip_reservation_log("vm-a")).close()
        chown.assert_not_called()

    def passe(self, attente=lambda: "10.99.7.40", reserve=None):
        """Un passage de --ip-reservation-only ; rend (code, lignes)."""
        lignes = []
        reserve = reserve or mock.Mock(
            return_value=DQ.IssueReservation(True, "réservée : x")
        )
        with (
            mock.patch.object(
                sys,
                "argv",
                [
                    "deploy_qemu.py",
                    "--ip-reservation-only",
                    "--name",
                    "vm-a",
                    "--no-sudo",
                    "--ip-timeout",
                    "1800",
                ],
            ),
            mock.patch.object(DQ, "wait_for_ip", side_effect=lambda *_a: attente()),
            mock.patch.object(DQ, "ip_reserve_for", reserve),
            mock.patch(
                "builtins.print",
                side_effect=lambda *a, **_k: lignes.append(" ".join(map(str, a))),
            ),
            self.assertRaises(SystemExit) as fin,
        ):
            DQ.main()
        return fin.exception.code, lignes

    def test_each_run_starts_and_ends_with_a_timestamped_line(self):
        code, lignes = self.passe()
        self.assertEqual(0, code)
        self.assertRegex(lignes[0], self.HORO + "début : .*vm-a.*1800 s")
        self.assertRegex(lignes[-1], self.HORO + "réservée : x$")

    def test_every_outcome_is_the_last_line(self):
        def disparu():
            raise DQ.DomaineDisparu("vm-a")

        def casse():
            raise RuntimeError("libvirt en panne")

        def tue():
            os.kill(os.getpid(), DQ.signal.SIGTERM)
            return "10.99.7.40"

        for nom, attente, reserve, code, motif in (
            ("disparu", disparu, None, 1, "domaine disparu : vm-a n'existe plus"),
            ("délai", lambda: None, None, 1, "délai dépassé : .* en 1800 s"),
            ("erreur", casse, None, 1, "échec : RuntimeError: libvirt en panne"),
            ("sigterm", tue, None, 1, "interrompu : SIGTERM reçu, rien n'est"),
            (
                "sigterm pendant la réservation",
                lambda: "10.99.7.40",
                mock.Mock(side_effect=lambda *_a: os.kill(os.getpid(), 15)),
                1,
                "interrompu : SIGTERM reçu pendant la réservation, état incertain",
            ),
            (
                "refus",
                lambda: "10.99.7.40",
                mock.Mock(return_value=DQ.IssueReservation(False, "échec : conflit")),
                1,
                "échec : conflit$",
            ),
        ):
            with self.subTest(nom=nom):
                rendu, lignes = self.passe(attente, reserve)
                self.assertEqual(code, rendu)
                self.assertRegex(lignes[-1], self.HORO + motif)

    def test_the_sigterm_handler_is_restored(self):
        avant = DQ.signal.getsignal(DQ.signal.SIGTERM)
        self.passe()
        self.assertIs(avant, DQ.signal.getsignal(DQ.signal.SIGTERM))

    def reserve(self, xml):
        with (
            mock.patch.object(DQ, "network_state", return_value=(True, True)),
            mock.patch.object(DQ, "virsh_out", return_value=xml),
            mock.patch.object(DQ, "domain_macs", return_value=set()),
            mock.patch("builtins.print"),
        ):
            return DQ.ip_reserve("default", "vm-a", MAC, "10.99.7.40", FauxRunner())

    def test_a_new_and_an_existing_reservation_are_told_apart(self):
        nouvelle = self.reserve("<network/>")
        self.assertEqual(
            f"réservée : {MAC} -> 10.99.7.40 (réseau default)", nouvelle.texte
        )
        deja = self.reserve(RESEAU_XML.format(mac=MAC, nom="vm-a", ip="10.99.7.40"))
        self.assertTrue(deja)
        self.assertTrue(deja.texte.startswith("déjà réservée : "))

    def test_the_menu_shows_the_last_line(self):
        journal = DQ.ip_reservation_log("vm-a")
        journal.parent.mkdir(parents=True)
        journal.write_text("début\n2026-01-01 réservée : x\n\n", encoding="utf-8")
        todo = TODO.__new__(TODO)
        self.assertEqual(
            ("2026-01-01 réservée : x", journal),
            todo._qemu_reservation_outcome("vm-a"),
        )
        self.assertEqual(
            ("", DQ.ip_reservation_log("7")), todo._qemu_reservation_outcome("7")
        )

    def test_show_ip_mentions_the_outcome(self):
        journal = DQ.ip_reservation_log("vm-a")
        journal.parent.mkdir(parents=True)
        journal.write_text("2026-01-01 réservée : x\n", encoding="utf-8")
        todo = TODO.__new__(TODO)
        todo.execute = mock.Mock()
        with (
            mock.patch.object(TODO, "_qemu_list_vms"),
            mock.patch("builtins.input", return_value="vm-a"),
            mock.patch("builtins.print") as imprime,
        ):
            todo._qemu_show_ip()
        sortie = "\n".join(" ".join(map(str, c.args)) for c in imprime.call_args_list)
        self.assertIn("2026-01-01 réservée : x", sortie)
        self.assertIn(str(journal), sortie)


def virsh_faux(domifaddr, domstate):
    """subprocess.run qui répond à virsh ; rend (faux, commandes reçues).

    `domifaddr` et `domstate` : (code, sortie d'erreur), ou une exception à
    lever. Toute autre commande échoue sans rien dire.
    """
    cmds = []

    def run(cmd, *_a, **_kw):
        cmds.append(cmd)
        for verbe, reponse in (
            ("domifaddr", domifaddr),
            ("domstate", domstate),
        ):
            if verbe in cmd:
                if isinstance(reponse, Exception):
                    raise reponse
                code, err = reponse
                return subprocess.CompletedProcess(cmd, code, "", err)
        return subprocess.CompletedProcess(cmd, 1, "", "")

    return run, cmds


class LAttenteDuBail(unittest.TestCase):
    """wait_for_ip : un domaine disparu arrête l'attente, rien d'autre."""

    ABSENT = (1, "error: failed to get domain 'vm-a'\n")
    INTROUVABLE = (
        1,
        "error: failed to get domain 'vm-a'\n"
        "error: Domain not found: no domain with matching name 'vm-a'\n",
    )
    INJOIGNABLE = (1, "error: failed to connect to the hypervisor\n")

    def attend(self, domifaddr, domstate, use_sudo=True, timeout=30):
        """Lance wait_for_ip sur une horloge qui avance de 3 s par sommeil.

        Rend (résultat ou exception, commandes virsh, sommeils).
        """
        run, cmds = virsh_faux(domifaddr, domstate)
        horloge = [1000.0]
        sommeils = []

        def dormir(s):
            sommeils.append(s)
            horloge[0] += s

        with (
            mock.patch.object(DQ.subprocess, "run", side_effect=run),
            mock.patch.object(DQ.time, "time", lambda: horloge[0]),
            mock.patch.object(DQ.time, "sleep", side_effect=dormir),
            mock.patch.object(DQ, "_ip_reachable", return_value=False),
        ):
            try:
                rendu = DQ.wait_for_ip("vm-a", use_sudo, timeout)
            except DQ.DomaineDisparu as exc:
                rendu = exc
        return rendu, cmds, sommeils

    def domifaddr(self, cmds):
        return [c for c in cmds if "domifaddr" in c]

    def test_a_vanished_domain_stops_at_the_first_poll(self):
        for domstate in (self.ABSENT, self.INTROUVABLE):
            for use_sudo in (True, False):
                with self.subTest(domstate=domstate, use_sudo=use_sudo):
                    rendu, cmds, sommeils = self.attend(self.ABSENT, domstate, use_sudo)
                    self.assertIsInstance(rendu, DQ.DomaineDisparu)
                    self.assertEqual(1, len(self.domifaddr(cmds)))
                    self.assertEqual([], sommeils)

    def test_a_transient_error_keeps_polling_until_the_deadline(self):
        """libvirt injoignable, domstate qui expire, ou un message que la
        locale a traduit malgré LC_ALL=C : l'absence n'est pas établie, et
        l'attente continue jusqu'au délai, comme avant."""
        for domstate in (
            self.INJOIGNABLE,
            subprocess.TimeoutExpired("virsh", 20),
            (1, "erreur : Domaine introuvable : vm-a\n"),
        ):
            with self.subTest(domstate=domstate):
                rendu, cmds, sommeils = self.attend(self.INJOIGNABLE, domstate)
                self.assertIsNone(rendu)
                self.assertEqual(10, len(self.domifaddr(cmds)))
                self.assertEqual([3] * 10, sommeils)

    def test_a_domain_that_is_not_running_is_still_awaited(self):
        rendu, cmds, _s = self.attend(
            (
                1,
                "error: Requested operation is not valid: domain is not running",
            ),
            (0, "shut off\n"),
        )
        self.assertIsNone(rendu)
        self.assertEqual(10, len(self.domifaddr(cmds)))

    def test_a_successful_poll_asks_nothing_more(self):
        """Une VM en marche sans bail : domifaddr répond 0, aucun domstate,
        donc aucune entrée de journal sudo de plus que le sondage lui-même."""
        _r, cmds, _s = self.attend((0, ""), self.ABSENT)
        self.assertEqual(cmds, self.domifaddr(cmds))

    def test_the_poll_names_the_system_uri(self):
        """Sous --no-sudo, virsh sans URI lirait qemu:///session, où le
        domaine n'existe pas."""
        _r, cmds, _s = self.attend((0, ""), self.ABSENT, use_sudo=False)
        cmd = self.domifaddr(cmds)[0]
        self.assertEqual(DQ.LIBVIRT_URI, cmd[cmd.index("-c") + 1])

    def test_a_vanished_domain_gets_no_reservation(self):
        runner = FauxRunner()
        for present, motif in ((False, "n'existe plus"), (None, "illisible")):
            with self.subTest(present=present):
                with (
                    mock.patch.object(DQ, "_ip_reachable", return_value=True),
                    mock.patch.object(DQ, "virsh_out", return_value=""),
                    mock.patch.object(DQ, "domaine_present", return_value=present),
                    mock.patch("builtins.print") as imprime,
                ):
                    self.assertFalse(
                        DQ.ip_reserve_for("vm-a", "default", "10.99.7.40", runner)
                    )
                self.assertIn(motif, str(imprime.call_args.args[0]))
        self.assertEqual([], runner.cmds)


class LeModeReservationSeule(unittest.TestCase):
    """main() en --ip-reservation-only, lancé à la main hors root."""

    def lance(self, attente, *argv):
        ordre = []
        with (
            mock.patch.object(
                sys,
                "argv",
                [
                    "deploy_qemu.py",
                    "--ip-reservation-only",
                    "--name",
                    "vm-a",
                    *argv,
                ],
            ),
            mock.patch.object(DQ.os, "geteuid", return_value=1000),
            mock.patch.object(DQ, "libvirt_ready", return_value=False),
            mock.patch.object(
                DQ,
                "sudo_facts",
                return_value=[("ecriture", ("/srv/x", "root:root", "drwx"))],
            ),
            mock.patch.object(
                DQ,
                "wait_for_ip",
                side_effect=lambda *_a: ordre.append("attente") or attente(),
            ),
            mock.patch.object(
                DQ, "ip_reserve_for", return_value=DQ.IssueReservation(True, "ok")
            ) as reserve,
            mock.patch(
                "builtins.print",
                side_effect=lambda *a, **_k: ordre.append(" ".join(map(str, a))),
            ),
            self.assertRaises(SystemExit) as fin,
        ):
            DQ.main()
        return fin.exception.code, ordre, reserve

    def test_a_vanished_domain_exits_with_one_clear_line(self):
        def disparu():
            raise DQ.DomaineDisparu("vm-a")

        code, ordre, reserve = self.lance(disparu, "--no-sudo")
        self.assertEqual(1, code)
        self.assertIn("vm-a n'existe plus", ordre[-1])
        self.assertIn("rien n'est réservé", ordre[-1])
        reserve.assert_not_called()

    def test_the_sudo_notice_says_what_this_mode_does(self):
        """Le répertoire refusé que constate sudo_facts ne concerne pas ce
        mode, qui ne lance que virsh : l'annonce ne le cite pas, et elle
        précède le premier sudo, celui de l'attente du bail."""
        code, ordre, _reserve = self.lance(lambda: "10.99.7.40")
        self.assertEqual(0, code)
        annonce = "\n".join(ordre[: ordre.index("attente")])
        self.assertIn("sudo va demander", annonce)
        self.assertIn("virsh net-dumpxml, net-update", annonce)
        self.assertIn("virsh domifaddr", annonce)
        self.assertNotIn("écrire dans", annonce)
        self.assertNotIn("--no-sudo suffit", annonce)

    def test_a_libvirt_member_is_told_no_sudo_is_enough(self):
        with mock.patch.object(DQ, "libvirt_ready", return_value=True):
            lignes = DQ.sudo_lignes_reservation()
        self.assertIn("--no-sudo suffit", lignes[-1])

    def test_no_sudo_no_notice(self):
        _code, ordre, _reserve = self.lance(lambda: "10.99.7.40", "--no-sudo")
        self.assertNotIn("sudo va demander", "\n".join(ordre))

    def test_the_other_modes_keep_the_facts_of_the_machine(self):
        with (
            mock.patch.object(
                DQ,
                "sudo_facts",
                return_value=[("ecriture", ("/srv/x", "root:root", "drwx"))],
            ),
            mock.patch("builtins.print") as imprime,
        ):
            DQ.Runner(use_sudo=True, dry_run=True).run(["vrai"], privileged=True)
        sortie = "\n".join(str(c.args[0]) for c in imprime.call_args_list)
        self.assertIn("écrire dans /srv/x", sortie)


class LeCloudInit(unittest.TestCase):
    def config(self, *argv):
        return yaml.safe_load(DQ.build_cloud_config(args_de(*argv), None, []))

    def test_the_script_is_written_and_run_by_default(self):
        for distro in ("ubuntu", "debian", "arch", "fedora", "nixos"):
            with self.subTest(distro=distro):
                cfg = self.config("--distro", distro)
                ecrits = {w["path"]: w for w in cfg["write_files"]}
                script = ecrits[DQ.KEEP_LEASE_SCRIPT]
                self.assertEqual("0755", script["permissions"])
                self.assertIn("SendRelease=no", script["content"])
                self.assertIn(f"{DQ.KEEP_LEASE_SCRIPT} || true", cfg["runcmd"])

    def test_no_keep_lease_writes_nothing(self):
        texte = DQ.build_cloud_config(args_de("--no-keep-lease"), None, [])
        self.assertNotIn(DQ.KEEP_LEASE_SCRIPT, texte)
        self.assertNotIn("SendRelease", texte)

    def test_hand_built_arguments_do_not_get_it(self):
        """La voie Proxmox bâtit ses arguments à la main : elle ne reçoit
        pas un réglage qu'elle n'a pas demandé."""
        args = args_de()
        del args.keep_lease
        self.assertNotIn(DQ.KEEP_LEASE_SCRIPT, DQ.build_cloud_config(args, None, []))


# Une doublure de sudo : aucune commande lancée par ces tests n'atteint le
# vrai, même si une chaîne générée en garde le préfixe.
FAUX_SUDO = """#!/bin/sh
exec "$@"
"""

FAUX_NETWORKCTL = """#!/bin/sh
echo "networkctl $*" >> "$FAUX_JOURNAL"
[ -n "$FAUX_SANS_NETWORKD" ] && exit 1
case "$1" in
  list) printf ' 1 lo     loopback carrier  unmanaged\\n'
        printf ' 2 enp1s0 ether    routable configured\\n'
        printf ' 3 virbr9 bridge   no-carrier unmanaged\\n' ;;
  status) [ "$2" = enp1s0 ] || { echo "Interface \\"$2\\" not found."; exit 1; }
          printf '\\342\\227\\217 2: %s\\n' "$2"
          printf '      Link File: /usr/lib/systemd/network/99-default.link\\n'
          printf '   Network File: /run/systemd/network/10-netplan-eth0.network\\n'
          printf '          State: routable (configured)\\n' ;;
esac
exit 0
"""


class LeScriptDeLInvite(unittest.TestCase):
    """Le script posé par cloud-init, lancé avec un networkctl factice et
    son répertoire cible déplacé dans un répertoire temporaire."""

    def lance(self, **env_faux):
        coin = tempfile.TemporaryDirectory()
        self.addCleanup(coin.cleanup)
        racine = Path(coin.name, "etc-network")
        outils = Path(coin.name, "bin")
        outils.mkdir()
        for nom, corps in (
            ("networkctl", FAUX_NETWORKCTL),
            ("sudo", FAUX_SUDO),
        ):
            faux = outils / nom
            faux.write_text(corps)
            faux.chmod(0o755)
        script = Path(coin.name, "keep-lease")
        script.write_text(
            DQ.KEEP_LEASE_BODY.replace("/etc/systemd/network", str(racine))
        )
        journal = Path(coin.name, "journal")
        env = {
            "PATH": f"{outils}:/usr/bin:/bin",
            "FAUX_JOURNAL": str(journal),
            **env_faux,
        }
        res = subprocess.run(
            ["sh", str(script)], env=env, capture_output=True, text=True
        )
        appels = journal.read_text().splitlines() if journal.exists() else []
        return res, racine, appels

    def test_the_dropin_lands_next_to_the_applied_network_file(self):
        res, racine, appels = self.lance()
        self.assertEqual(0, res.returncode, res.stderr)
        dropin = racine / "10-netplan-eth0.network.d" / DQ.KEEP_LEASE_DROPIN
        self.assertEqual("[DHCPv4]\nSendRelease=no\n", dropin.read_text())
        self.assertEqual(["10-netplan-eth0.network.d"], os.listdir(racine))
        self.assertIn("networkctl reload", appels)

    def test_without_networkd_nothing_is_written(self):
        res, racine, _appels = self.lance(FAUX_SANS_NETWORKD="1")
        self.assertEqual(0, res.returncode, res.stderr)
        self.assertFalse(racine.exists())


FAUX_VIRSH = """#!/bin/sh
echo "virsh $*" >> "$FAUX_JOURNAL"
case " $* " in
  *" list "*) for d in $FAUX_DOMAINES; do echo "$d"; done ;;
  *" domuuid "*) echo "$FAUX_UUID" ;;
  *" domiflist "*)
    [ -n "$FAUX_SANS_DOMAINE" ] && exit 1
    echo " Interface   Type      Source    Modèle   MAC"
    echo "-------------------------------------------------"
    echo " vnet1       network   default   virtio   52:54:00:0a:0b:0c"
    echo " vnet2       bridge    br0       virtio   52:54:00:0d:0e:0f" ;;
  *" net-update "*" --live "*) exit "${FAUX_LIVE_RC:-0}" ;;
esac
exit 0
"""


class LeRetraitALaSuppression(unittest.TestCase):
    """Les commandes de suppression exécutées sous sh, virsh remplacé."""

    def lance(self, cmd, **env_faux):
        coin = tempfile.TemporaryDirectory()
        self.addCleanup(coin.cleanup)
        for nom, corps in (("virsh", FAUX_VIRSH), ("sudo", FAUX_SUDO)):
            faux = Path(coin.name, nom)
            faux.write_text(corps)
            faux.chmod(0o755)
        journal = Path(coin.name, "journal")
        env = {
            "PATH": f"{coin.name}:/usr/bin:/bin",
            "FAUX_JOURNAL": str(journal),
            "FAUX_DOMAINES": "",
            "FAUX_UUID": "",
            **{k: str(v) for k, v in env_faux.items()},
        }
        res = subprocess.run(
            ["bash", "-c", cmd], env=env, capture_output=True, text=True
        )
        appels = journal.read_text().splitlines() if journal.exists() else []
        return res, appels

    @staticmethod
    def retraits(appels):
        return [a for a in appels if " net-update " in a]

    def test_the_reservation_of_each_libvirt_interface_is_deleted(self):
        res, appels = self.lance(DQ.ip_release_shell("vm-a", "virsh"))
        self.assertEqual(0, res.returncode)
        self.assertEqual(
            [
                "virsh net-update default delete ip-dhcp-host"
                f" <host mac='{MAC}'/> --live --config"
            ],
            self.retraits(appels),
        )

    def test_a_stopped_network_falls_back_to_the_definition(self):
        res, appels = self.lance(DQ.ip_release_shell("vm-a", "virsh"), FAUX_LIVE_RC=1)
        self.assertEqual(0, res.returncode)
        self.assertEqual(2, len(self.retraits(appels)))
        self.assertTrue(self.retraits(appels)[-1].endswith(" --config"))

    def test_without_a_domain_it_does_nothing_and_succeeds(self):
        res, appels = self.lance(
            DQ.ip_release_shell("vm-a", "virsh"), FAUX_SANS_DOMAINE=1
        )
        self.assertEqual(0, res.returncode)
        self.assertEqual([], self.retraits(appels))

    def test_the_name_is_quoted(self):
        self.assertIn("domiflist 'vm a;x'", DQ.ip_release_shell("vm a;x", "v"))

    def avant_undefine(self, appels):
        idx_retrait = [i for i, a in enumerate(appels) if "net-update" in a]
        idx_undefine = [i for i, a in enumerate(appels) if " undefine " in a]
        self.assertTrue(idx_retrait, appels)
        self.assertTrue(idx_undefine, appels)
        self.assertLess(max(idx_retrait), min(idx_undefine))

    def test_the_monitor_deletion_releases_before_undefine(self):
        with (
            mock.patch.object(mon, "sudo_prefix", lambda: ""),
            mock.patch.object(qemu_privilege, "sudo_prefix", lambda: ""),
        ):
            cmd = mon.delete_vm_cmd("vm-a", False)
        _res, appels = self.lance(cmd)
        self.avant_undefine(appels)

    def test_the_recreation_releases_before_undefine(self):
        with (
            mock.patch.object(mon, "sudo_prefix", lambda: ""),
            mock.patch.object(qemu_privilege, "sudo_prefix", lambda: ""),
        ):
            cmd = mon.recreate_delete_cmd("vm-a", "uuid-a")
        _res, appels = self.lance(
            cmd.replace("sudo rm -f", "true"),
            FAUX_DOMAINES="vm-a",
            FAUX_UUID="uuid-a",
        )
        self.avant_undefine(appels)

    def test_a_refused_recreation_keeps_the_reservation(self):
        """Un nom repris par une autre VM : rien n'est effacé, pas même la
        réservation de cette autre VM."""
        with (
            mock.patch.object(mon, "sudo_prefix", lambda: ""),
            mock.patch.object(qemu_privilege, "sudo_prefix", lambda: ""),
        ):
            cmd = mon.recreate_delete_cmd("vm-a", "uuid-a")
        _res, appels = self.lance(cmd, FAUX_DOMAINES="vm-a", FAUX_UUID="uuid-autre")
        self.assertEqual([], self.retraits(appels))

    def menu(self, entrees, methode):
        """La commande que joue le menu. La liste prouvée donne à « vm-a »
        l'UUID que la doublure virsh rend à « domuuid » quand le test passe
        FAUX_UUID="uuid-a" : le garde d'identité laisse alors passer."""
        todo = TODO.__new__(TODO)
        todo.execute = mock.MagicMock()
        todo._qemu_list_vms = lambda: None
        todo._qemu_list_domains = lambda: ["vm-a"]
        todo._qemu_list_domains_proved = lambda: (
            vm_backend.libvirt_handle("vm-a", uuid="uuid-a"),
        )
        with (
            mock.patch("builtins.input", side_effect=entrees),
            mock.patch("builtins.print"),
            mock.patch.object(qemu_privilege, "sudo_prefix", lambda: ""),
            mock.patch("script.todo.qemu_manage.sudo_prefix", lambda: ""),
            mock.patch("script.todo.qemu_manage.bypass_menage", return_value=0),
        ):
            getattr(todo, methode)()
        return todo.execute.exec_command_live.call_args.args[0]

    def test_the_menu_deletion_releases_before_undefine(self):
        cmd = self.menu(["1", "n", "vm-a"], "_qemu_delete_vm")
        _res, appels = self.lance(cmd, FAUX_UUID="uuid-a")
        self.avant_undefine(appels)

    def test_the_ghost_cleanup_releases_before_undefine(self):
        def faux_run(argv, **_kw):
            if "domblklist" in argv:
                sortie = " file  disk  vda  /n/existe/pas.qcow2\n"
                return subprocess.CompletedProcess(argv, 0, sortie, "")
            return subprocess.CompletedProcess(argv, 1, "", "")

        with (
            mock.patch.object(TODO, "_qemu_c_env", lambda self: None, create=True),
            mock.patch("script.todo.qemu_manage.virsh_argv", lambda *a: list(a)),
            mock.patch("script.todo.qemu_manage.subprocess.run", side_effect=faux_run),
        ):
            cmd = self.menu(["y"], "_cleanup_ghost_domains")
        _res, appels = self.lance(cmd, FAUX_UUID="uuid-a")
        self.avant_undefine(appels)


ORPHELINE = "52:54:00:ee:ee:21"
ORPHELINE_ARRETEE = "52:54:00:ee:ee:22"

PARC_XML = """<network>
  <name>default</name>
  <ip address='10.99.7.1' netmask='255.255.255.0'>
    <dhcp>
      <host mac='{orpheline}' name='vm-partie' ip='10.99.7.50'/>
      <host mac='{mac}' name='vm-a' ip='10.99.7.40'/>
      <host mac='52:54:00:ee:ee:23' name='vm-a' ip='10.99.7.41'/>
      <host mac='{autre}' ip='10.99.7.42'/>
      <host name='sans-mac' ip='10.99.7.43'/>
    </dhcp>
  </ip>
  <ip family='ipv6' address='fd00:99::1' prefix='64'>
    <dhcp>
      <host id='0:1:0:1:aa' name='v6' ip='fd00:99::5'/>
    </dhcp>
  </ip>
</network>
"""


def parc_xml():
    return PARC_XML.format(orpheline=ORPHELINE, mac=MAC, autre=AUTRE_MAC)


class LesReservationsOrphelines(unittest.TestCase):
    """La règle : orpheline quand ni la MAC ni le nom ne sont à un domaine."""

    def orphelines(self, noms=frozenset({"vm-a"}), macs=frozenset({MAC})):
        return DQ.orphan_reservations(parc_xml(), set(noms), set(macs))

    def test_only_what_no_domain_carries_is_an_orphan(self):
        self.assertEqual(
            [
                {"mac": ORPHELINE, "name": "vm-partie", "ip": "10.99.7.50"},
                {"mac": AUTRE_MAC, "name": "", "ip": "10.99.7.42"},
            ],
            self.orphelines(),
        )

    def test_the_mac_of_a_domain_keeps_its_reservation(self):
        macs = {o["mac"] for o in self.orphelines(macs={MAC, AUTRE_MAC})}
        self.assertNotIn(AUTRE_MAC, macs)

    def test_the_name_of_a_domain_keeps_its_reservation(self):
        """Même nom, autre MAC : c'est au prochain déploiement de la
        remplacer, pas à ce ménage de l'effacer."""
        macs = {o["mac"] for o in self.orphelines()}
        self.assertNotIn("52:54:00:ee:ee:23", macs)

    def test_without_any_domain_every_ipv4_reservation_with_a_mac(self):
        self.assertEqual(
            [ORPHELINE, MAC, "52:54:00:ee:ee:23", AUTRE_MAC],
            [o["mac"] for o in self.orphelines(noms=(), macs=())],
        )

    def test_the_mac_compares_without_case(self):
        xml = parc_xml().replace(ORPHELINE, ORPHELINE.upper())
        self.assertNotIn(
            ORPHELINE,
            [o["mac"] for o in DQ.orphan_reservations(xml, set(), {ORPHELINE})],
        )

    def test_an_unreadable_xml_gives_none(self):
        self.assertEqual([], DQ.orphan_reservations("<", set(), set()))


class LeRetraitDUneReservation(unittest.TestCase):
    """La commande de retrait, exécutée sous sh, virsh remplacé."""

    lance = LeRetraitALaSuppression.lance

    def retraits(self, cmd, **env_faux):
        res, appels = self.lance(cmd, **env_faux)
        return res, [a for a in appels if " net-update " in a]

    def test_an_active_network_is_changed_live_and_persistent(self):
        res, appels = self.retraits(
            DQ.reservation_delete_shell("default", ORPHELINE, True, "virsh")
        )
        self.assertEqual(0, res.returncode)
        self.assertEqual(
            [
                "virsh net-update default delete ip-dhcp-host"
                f' <host mac="{ORPHELINE}"/> --live --config'
            ],
            appels,
        )

    def test_a_live_refusal_falls_back_to_the_definition(self):
        res, appels = self.retraits(
            DQ.reservation_delete_shell("default", ORPHELINE, True, "virsh"),
            FAUX_LIVE_RC=1,
        )
        self.assertEqual(0, res.returncode)
        self.assertEqual(2, len(appels))
        self.assertTrue(appels[-1].endswith(f'"/> --config'))

    def test_a_stopped_network_gets_the_definition_only(self):
        res, appels = self.retraits(
            DQ.reservation_delete_shell("isole", ORPHELINE, False, "virsh")
        )
        self.assertEqual(0, res.returncode)
        self.assertEqual(1, len(appels))
        self.assertNotIn("--live", appels[0])
        self.assertTrue(appels[0].endswith(" --config"))

    def test_the_network_is_quoted(self):
        cmd = DQ.reservation_delete_shell("a b;c", ORPHELINE, False, "v")
        self.assertIn("net-update 'a b;c' delete", cmd)


class LeMenuDesOrphelines(unittest.TestCase):
    """L'entrée du menu, virsh remplacé par un état en mémoire."""

    def setUp(self):
        self.etat = {
            ("list", "--all", "--name"): "vm-a\n",
            ("domiflist", "vm-a"): (
                " Interface  Type     Source   Model   MAC\n"
                f" vnet1      network  default  virtio  {MAC.upper()}\n"
            ),
            ("net-list", "--all", "--name"): "default\nisole\n",
            ("net-list", "--name"): "default\n",
            ("net-dumpxml", "default"): parc_xml(),
            ("net-dumpxml", "isole"): (
                "<network><ip address='10.99.8.1'><dhcp>"
                f"<host mac='{ORPHELINE_ARRETEE}' name='vm-b'"
                " ip='10.99.8.9'/></dhcp></ip></network>"
            ),
        }
        self.todo = TODO.__new__(TODO)
        self.todo.execute = mock.MagicMock()
        self.todo._qemu_virsh_read = lambda *a: self.etat.get(a)
        self.sorties = []

    def lance(self, entrees, retire=True):
        """Lance l'entrée ; `retire` : le retrait vide-t-il les réseaux ?"""

        def execute(cmd, **_kw):
            if retire:
                self.etat[("net-dumpxml", "default")] = "<network/>"
                self.etat[("net-dumpxml", "isole")] = "<network/>"

        self.todo.execute.exec_command_live.side_effect = execute
        with (
            mock.patch("builtins.input", side_effect=entrees),
            mock.patch(
                "builtins.print",
                side_effect=lambda *a, **_k: self.sorties.append(
                    " ".join(str(x) for x in a)
                ),
            ),
            mock.patch("script.todo.qemu_manage.sudo_prefix", lambda: ""),
        ):
            self.todo._qemu_ip_reservation_cleanup()
        appels = self.todo.execute.exec_command_live.call_args_list
        return appels[0].args[0] if appels else None

    def test_all_removes_every_orphan_and_nothing_else(self):
        cmd = self.lance(["all", "y"])
        self.assertIn(ORPHELINE, cmd)
        self.assertIn(AUTRE_MAC, cmd)
        self.assertIn(ORPHELINE_ARRETEE, cmd)
        self.assertNotIn(MAC, cmd)
        self.assertNotIn("52:54:00:ee:ee:23", cmd)

    def test_each_network_gets_its_own_scope(self):
        """Actif : à chaud et définition ; arrêté : la définition seule."""
        cmd = self.lance(["all", "y"])
        virsh = f"virsh --connect {qemu_privilege.LIBVIRT_URI}"
        self.assertEqual(
            [
                DQ.reservation_delete_shell("default", ORPHELINE, True, virsh),
                DQ.reservation_delete_shell("default", AUTRE_MAC, True, virsh),
                DQ.reservation_delete_shell("isole", ORPHELINE_ARRETEE, False, virsh),
            ],
            cmd.split("; "),
        )

    def test_a_domain_mac_keeps_a_reservation_under_another_name(self):
        """Une VM renommée garde sa réservation par sa MAC, que virsh
        domiflist peut écrire en majuscules."""
        self.etat[("domiflist", "vm-a")] += (
            f" vnet2      network  default  virtio  {AUTRE_MAC.upper()}\n"
        )
        cmd = self.lance(["all", "y"])
        self.assertIn(ORPHELINE, cmd)
        self.assertNotIn(AUTRE_MAC, cmd)

    def test_a_number_picks_one(self):
        cmd = self.lance(["2", "y"], retire=False)
        self.assertIn(AUTRE_MAC, cmd)
        self.assertNotIn(ORPHELINE, cmd)
        self.assertNotIn(ORPHELINE_ARRETEE, cmd)

    def test_a_refused_confirmation_runs_nothing(self):
        self.assertIsNone(self.lance(["all", "n"]))

    def test_an_empty_selection_runs_nothing(self):
        self.assertIsNone(self.lance([""]))

    def test_an_unreadable_vm_list_runs_nothing(self):
        """Une liste de domaines illisible rendrait tout orphelin."""
        del self.etat[("list", "--all", "--name")]
        self.assertIsNone(self.lance([]))

    def test_an_unreadable_domain_runs_nothing(self):
        del self.etat[("domiflist", "vm-a")]
        self.assertIsNone(self.lance([]))

    def test_no_orphan_asks_nothing(self):
        self.etat[("net-dumpxml", "default")] = "<network/>"
        self.etat[("net-dumpxml", "isole")] = "<network/>"
        self.assertIsNone(self.lance([]))

    def test_what_survives_the_removal_is_reported(self):
        self.lance(["all", "y"], retire=False)
        cle = t_cle("Still reserved:")
        self.assertIn(cle, self.sorties[-4])
        self.assertEqual(
            [f"  {ORPHELINE}  (default)", f"  {AUTRE_MAC}  (default)"],
            self.sorties[-3:-1],
        )
        self.assertNotIn(t_cle("Cleanup done."), "\n".join(self.sorties))

    def test_a_clean_removal_says_so(self):
        self.lance(["all", "y"])
        self.assertIn(t_cle("Cleanup done."), self.sorties[-1])
        self.assertNotIn(t_cle("Still reserved:"), "\n".join(self.sorties))


def t_cle(cle):
    from script.todo.todo_i18n import t

    return t(cle)


class LaQuestion(unittest.TestCase):
    def test_four_answers_both_first(self):
        self.assertEqual(
            ["both", "reservation", "lease", "none"],
            [v for v, _l in STABLE_IP_CHOICES],
        )

    def test_each_answer_maps_to_its_flags(self):
        self.assertEqual([], stable_ip_flags("both"))
        self.assertEqual(["--no-keep-lease"], stable_ip_flags("reservation"))
        self.assertEqual(["--no-ip-reservation"], stable_ip_flags("lease"))
        self.assertEqual(
            ["--no-ip-reservation", "--no-keep-lease"],
            stable_ip_flags("none"),
        )

    def test_an_old_or_unknown_spec_gets_both(self):
        self.assertEqual("both", stable_ip_choice(None))
        self.assertEqual("both", stable_ip_choice("n'importe"))
        self.assertEqual([], stable_ip_flags(None))

    def test_the_spec_carries_the_answer(self):
        form = {
            "res_label": "x1",
            "ssh_key": "",
            "install": None,
            "add_ssh_config": True,
            "parallelism": 1,
        }
        self.assertEqual("both", build_spec([], [], form)["stable_ip"])
        form["stable_ip"] = "none"
        self.assertEqual("none", build_spec([], [], form)["stable_ip"])

    def parts(self, stable_ip):
        todo = TODO.__new__(TODO)
        vm = {
            "name": "vm-a",
            "distro": "ubuntu",
            "version": "26.04",
            "arch": "amd64",
            "ram": 4096,
            "vcpus": 2,
            "disk": "20G",
        }
        spec = {
            "vms": [vm],
            "install": None,
            "ssh_key": "",
            "vm_tools": (),
            "stable_ip": stable_ip,
        }
        return todo._qemu_deploy_parts_for(vm, spec, dry_run=True)

    def test_the_answer_reaches_the_command(self):
        self.assertNotIn("--no-ip-reservation", self.parts("both"))
        self.assertNotIn("--no-keep-lease", self.parts("both"))
        self.assertIn("--no-keep-lease", self.parts("reservation"))
        self.assertNotIn("--no-ip-reservation", self.parts("reservation"))
        self.assertIn("--no-ip-reservation", self.parts("lease"))
        none = self.parts("none")
        self.assertIn("--no-ip-reservation", none)
        self.assertIn("--no-keep-lease", none)

    def demande(self, saisie):
        todo = TODO.__new__(TODO)
        with (
            mock.patch("builtins.input", return_value=saisie),
            mock.patch("builtins.print"),
        ):
            return todo._qemu_ask_stable_ip()

    def test_the_prompt_defaults_to_both(self):
        self.assertEqual("both", self.demande(""))
        self.assertEqual("both", self.demande("9"))
        self.assertEqual("both", self.demande("x"))

    def test_the_prompt_picks_by_number(self):
        self.assertEqual("reservation", self.demande("2"))
        self.assertEqual("lease", self.demande("3"))
        self.assertEqual("none", self.demande("4"))

    def test_every_label_is_translated(self):
        from script.todo.todo_i18n import TRANSLATIONS

        cles = [lbl for _v, lbl in STABLE_IP_CHOICES] + [
            "Stable IP address across reboots",
            "Stable IP:",
            "Choice (Enter = default): ",
        ]
        for cle in cles:
            with self.subTest(cle=cle):
                self.assertIn("fr", TRANSLATIONS[cle])
                self.assertIn("en", TRANSLATIONS[cle])


def contexte():
    todo = TODO.__new__(TODO)
    mod = todo._qemu_import_module()
    todo._qemu_list_domains = lambda: []
    todo._qemu_branch_list = lambda: ["develop", "master"]
    return todo._qemu_form_context(mod)


@unittest.skipUnless(TEXTUAL, "Textual absent")
class LeFormulaire(unittest.TestCase):
    def valeurs(self, choix=None):
        from script.todo.qemu_deploy_form import run_deploy_form

        vu = {}

        async def scenario():
            from textual.widgets import Select

            app = run_deploy_form(contexte(), run_app=False)
            async with app.run_test(size=(200, 50)) as pilote:
                await pilote.pause()
                select = app.query_one("#f_stable_ip", Select)
                vu["defaut"] = select.value
                if choix:
                    select.value = choix
                    await pilote.pause()
                vu["form"] = app._form_values()["stable_ip"]

        asyncio.run(scenario())
        return vu

    def test_the_form_asks_with_both_by_default(self):
        vu = self.valeurs()
        self.assertEqual("both", vu["defaut"])
        self.assertEqual("both", vu["form"])

    def test_the_form_returns_the_choice(self):
        self.assertEqual("lease", self.valeurs("lease")["form"])


if __name__ == "__main__":
    unittest.main(verbosity=2)
