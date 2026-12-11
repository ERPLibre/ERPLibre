#!/usr/bin/env python3
# © 2026 TechnoLibre (http://www.technolibre.ca)
# License AGPL-3.0 or later (http://www.gnu.org/licenses/agpl)
"""Déployer sur un hôte Proxmox : l'hyperviseur est AILLEURS.

Toute la différence avec QEMU/KVM tient là. Rien ne s'exécute sur la machine
locale : il faut d'abord savoir OÙ, puis tout envoyer par SSH. Ces tests
gardent les modes de défaillance d'un hôte Proxmox VE 9.2 :

- « qm » exige root. La voie « VM QEMU locale » ne donne que l'accès
  d'erplibre : il faut sudo, et l'enrober AUTOUR de toute la commande — les
  commandes de ce module sont des suites et des redirections, et « sudo cmd »
  n'élèverait que le premier mot.
- Une Proxmox installée SUR Debian n'a AUCUN pont. On en propose un INTERNE :
  ajouter l'interface physique à un pont déplace l'adresse de l'hôte et coupe
  la session SSH — à distance, c'est sans retour.
- Sur un pont interne, aucun DHCP ne répond : l'adresse doit être fixe, et
  elle est alors connue AVANT le démarrage, inutile de la chercher ensuite.
- L'agent invité n'est pas dans l'image cloud Debian : le voisinage de l'hôte
  (« ip neigh ») est le seul repli, et il trouve l'adresse là où l'agent
  répond « not running ».
"""

# Le préfixe /16 exige un réseau privé de cette taille, et le pont du banc
# est la constante CIDR_PONT_BANC de long_test/setops_banc.py.
# hygiene-exemple: 10.10.0.1
# hygiene-exemple: 192.168.212.1

import configparser
import json
import os
import re
import shlex
import shutil
import subprocess
import sys
import tempfile
import unittest
from unittest import mock

sys.argv = ["todo.py"]
from script.proxmox import proxmox_deploy as pve  # noqa: E402
from script.remote import appliance_ssh  # noqa: E402
from script.todo.todo import TODO  # noqa: E402
from script.todo.todo_i18n import t  # noqa: E402

# Sorties au format exact des commandes d'un hôte Proxmox ; adresses des
# plages de documentation, MAC localement administrées, toutes inventées.
PVEVERSION = "pve-manager/9.2.11/f6997e698c7933ea (running kernel: 7.0.14-12-pve)"
# Ce que ssh écrit sur stderr à chaque connexion d'un hôte en
# UserKnownHostsFile=/dev/null. Ce n'est pas un diagnostic.
AVERTISSEMENT = (
    "Warning: Permanently added '198.51.100.27' (ED25519) to the list of known hosts.\n"
)
SPEC_VM = {
    "name": "essai",
    "memory": 512,
    "vcpus": 1,
    "disk": "4G",
    "storage": "local",
    "bridge": "vmbr0",
    "image": "debian-13.qcow2",
    "user": "erplibre",
    "start": True,
}
QM_LIST = """      VMID NAME                 STATUS     MEM(MB)    BOOTDISK(GB) PID
       100 vm-essai             running    2048              16.00 2726
       101 avec un espace       stopped    4096              32.00 0
"""
PVESM = """Name             Type     Status           Total            Used       Available        %
local             dir     active        32815812         6873084        24559348   20.94%
sauvegarde        dir   inactive        99999999               0        99999999    0.00%
"""
NEIGH = """198.51.100.254 dev enp1s0 lladdr 02:00:00:ab:cd:fe REACHABLE
10.10.10.150 dev vmbr0 lladdr 02:00:00:ab:cd:01 REACHABLE
"""
QM_CONFIG = """boot: order=scsi0
memory: 2048
net0: virtio=02:00:00:AB:CD:01,bridge=vmbr0
scsi0: local:100/vm-100-disk-0.raw,discard=on,size=16G,ssd=1
"""
INTERFACES = """auto lo
iface lo inet loopback

iface enp1s0 inet manual

auto vmbr0
iface vmbr0 inet static
    address 10.10.10.1/24
    bridge-ports none
    bridge-stp off

auto vmbr1
iface vmbr1 inet manual
    bridge-ports enp2s0
"""


class TestLectureDesSorties(unittest.TestCase):
    def test_the_version_proves_it_is_a_proxmox(self):
        """Une adresse saisie à la main peut être n'importe quelle machine :
        sans cette preuve, la première commande « qm » échouerait sur un
        « command not found » qui n'explique rien."""
        self.assertEqual("9.2.11", pve.parse_pveversion(PVEVERSION))
        self.assertEqual("", pve.parse_pveversion("bash: pveversion: not found"))

    def test_a_vm_name_with_spaces_is_read_whole(self):
        """« qm list » sépare par des espaces, et un nom peut en contenir : on
        découpe par les deux bouts, le milieu est le nom."""
        vms = pve.parse_qm_list(QM_LIST)
        self.assertEqual([100, 101], [v["vmid"] for v in vms])
        self.assertEqual("avec un espace", vms[1]["name"])
        self.assertEqual("running", vms[0]["status"])

    def test_the_header_is_not_a_vm(self):
        self.assertEqual([], pve.parse_qm_list("      VMID NAME  STATUS\n"))
        self.assertEqual([], pve.parse_qm_list(""))

    def test_only_active_storages_count_and_kib_become_bytes(self):
        st = pve.parse_storages(PVESM)
        self.assertEqual(["local", "sauvegarde"], [s["name"] for s in st])
        self.assertTrue(st[0]["actif"])
        self.assertFalse(st[1]["actif"])
        self.assertEqual(24559348 * 1024, st[0]["avail"])

    def test_bridges_are_read_without_their_at_suffix(self):
        texte = "3: vmbr0: <BROADCAST,UP>\n4: vmbr1@if2: <BROADCAST>\n"
        self.assertEqual(["vmbr0", "vmbr1"], pve.parse_bridges(texte))

    def test_the_guest_agent_answer_drops_loopback_and_ipv6(self):
        json_txt = (
            '[{"name":"lo","ip-addresses":[{"ip-address-type":"ipv4",'
            '"ip-address":"127.0.0.1"}]},{"name":"eth0","ip-addresses":['
            '{"ip-address-type":"ipv4","ip-address":"10.10.10.150"},'
            '{"ip-address-type":"ipv6","ip-address":"fe80::1"}]}]'
        )
        self.assertEqual(["10.10.10.150"], pve.parse_guest_ips(json_txt))

    def test_a_missing_agent_is_not_a_crash(self):
        """Sa réponse n'est pas du JSON : « QEMU guest agent is not running »."""
        self.assertEqual([], pve.parse_guest_ips("QEMU guest agent is not running"))

    def test_the_mac_links_a_vm_to_its_address(self):
        """Le seul lien quand l'agent manque, et l'image cloud Debian ne
        l'embarque pas."""
        mac = pve.mac_from_config(QM_CONFIG)
        self.assertEqual("02:00:00:ab:cd:01", mac)
        self.assertEqual("10.10.10.150", pve.ip_from_neigh(NEIGH, mac))

    def test_an_unknown_mac_finds_nothing(self):
        self.assertEqual("", pve.ip_from_neigh(NEIGH, "de:ad:be:ef:00:00"))
        self.assertEqual("", pve.ip_from_neigh(NEIGH, ""))

    def test_a_lan_bridge_and_an_internal_one_are_told_apart(self):
        ponts = pve.parse_bridge_config(INTERFACES)
        self.assertEqual("", ponts["vmbr0"]["ports"])
        self.assertEqual("10.10.10.1/24", ponts["vmbr0"]["address"])
        self.assertEqual("enp2s0", ponts["vmbr1"]["ports"])

    def test_orphans_are_the_volumes_no_vm_claims(self):
        liste = (
            "Volid                     Format  Type      Size VMID\n"
            "local:100/vm-100-disk-0.raw raw   images 17179869184 100\n"
            "local:999/vm-999-disk-0.raw raw   images  8589934592 999\n"
        )
        orph = pve.parse_orphans(liste, [100])
        self.assertEqual(1, len(orph))
        self.assertIn("999", orph[0][0])


class TestLeBruitDeSsh(unittest.TestCase):
    """Ce que ssh ajoute n'est pas la réponse de l'hôte.

    Sur un hôte sans pont, « ip -o link show type bridge » ne rend RIEN : la
    sortie ne contient que l'avertissement de ssh sur la clé. Lu comme un nom
    de pont, « (ED25519) » se retrouve dans « --net0 virtio,bridge=… »,
    enrobé de « sudo sh -c », et dash répond :

        sh: 1: Syntax error: "(" unexpected

    Trois lignes de code séparent la cause d'un message incompréhensible.
    """

    def test_the_warning_never_becomes_a_bridge(self):
        self.assertEqual(pve.parse_bridges(AVERTISSEMENT), [])

    def test_real_bridges_are_still_read(self):
        vrai = (
            "2: vmbr0: <BROADCAST,MULTICAST,UP,LOWER_UP> mtu 1500 qdisc "
            "noqueue state UP mode DEFAULT group default qlen 1000\\    "
            "link/ether bc:24:11:00:00:01\n"
            "3: vmbr1: <BROADCAST,MULTICAST> mtu 1500 qdisc noop state DOWN\n"
        )
        self.assertEqual(pve.parse_bridges(AVERTISSEMENT + vrai), ["vmbr0", "vmbr1"])

    def test_a_veth_pair_keeps_only_its_own_name(self):
        ligne = "7: fwln100i0@fwpr100p0: <BROADCAST,MULTICAST,UP> mtu 1500\n"
        self.assertEqual(pve.parse_bridges(ligne), ["fwln100i0"])

    def test_the_noise_is_stripped_at_the_source(self):
        for bruit in (
            AVERTISSEMENT,
            "Pseudo-terminal will not be allocated because stdin is not a terminal.\n",
            "Connection to 10.0.0.5 closed.\n",
            "Shared connection to 10.0.0.5 closed.\n",
            "mesg: ttyname failed: Inappropriate ioctl for device\n",
        ):
            self.assertEqual(pve.strip_ssh_noise(bruit), "")
        self.assertEqual(pve.strip_ssh_noise(AVERTISSEMENT + "vmbr0\n"), "vmbr0\n")

    def test_the_answer_survives_the_filter(self):
        # Un filtre qui mange la réponse serait pire que le bruit.
        self.assertIn("pve-manager", pve.strip_ssh_noise(AVERTISSEMENT + PVEVERSION))


class TestLeNoyau(unittest.TestCase):
    """Tant que l'hôte tourne le noyau de la distribution, il n'a ni module
    bridge ni table NAT : ifupdown2 répond « Operation not supported », et
    quand /run/network manque il répond même « Another instance of this
    program is already running » — un mensonge."""

    def test_the_running_kernel_is_read_from_pveversion(self):
        self.assertEqual(
            pve.parse_kernel(
                "pve-manager/9.2.11/abc (running kernel: 6.12.95+deb13-cloud-amd64)"
            ),
            "6.12.95+deb13-cloud-amd64",
        )
        self.assertEqual(
            pve.parse_kernel("pve-manager/9.2.11/abc (running kernel: 7.0.14-12-pve)"),
            "7.0.14-12-pve",
        )
        self.assertEqual(pve.parse_kernel("n'importe quoi"), "")

    def test_the_bridge_creates_the_lock_directory_first(self):
        # Sans /run/network, ifupdown2 accuse une autre instance et le pont
        # ne monte jamais.
        montee = pve.bridge_setup_cmds("vmbr0", "10.10.10.1/24", "enp1s0")[-1]
        self.assertIn("mkdir -p /run/network", montee)
        # Et l'erreur d'IFUP n'est pas masquée : c'est elle qui explique.
        # Porté sur l'appel lui-même, et non sur toute la ligne : le repli qui
        # suit sonde légitimement (« ip link show », « iptables -C »), et
        # interdire « 2>/dev/null » partout lui interdisait d'exister.
        ifup = montee[montee.index("ifup ") :].split("||")[0]
        self.assertNotIn("2>", ifup)


class TestLeDns(unittest.TestCase):
    """« --ipconfig0 » ne porte pas le DNS : une VM en adresse fixe se
    retrouve sans résolveur — le NAT route, mais aucun nom ne se résout."""

    def test_the_resolved_stub_is_useless_to_a_guest(self):
        self.assertEqual(pve.parse_nameservers("nameserver 127.0.0.53"), [])

    def test_real_resolvers_are_kept_in_order(self):
        self.assertEqual(
            pve.parse_nameservers(
                "nameserver 198.51.100.254\nnameserver 1.1.1.1\n"
                "nameserver 198.51.100.254\n"
            ),
            ["198.51.100.254", "1.1.1.1"],
        )

    def test_a_static_address_gets_the_resolvers(self):
        spec = dict(
            SPEC_VM,
            ipconfig="ip=10.10.10.150/24,gw=10.10.10.1",
            nameservers=["198.51.100.254"],
        )
        ci = [c for c in pve.create_cmds(100, spec) if "--ciuser" in c][0]
        self.assertIn("--nameserver 198.51.100.254", ci)

    def test_dhcp_needs_none(self):
        # Le bail DHCP porte déjà le DNS.
        spec = dict(SPEC_VM, ipconfig="ip=dhcp", nameservers=["198.51.100.254"])
        ci = [c for c in pve.create_cmds(100, spec) if "--ciuser" in c][0]
        self.assertNotIn("--nameserver", ci)


class TestLAvancement(unittest.TestCase):
    """Cent lignes « transferred … » enterrent l'erreur utile : les lignes
    d'avancement d'une création de disque sont plus nombreuses que toutes les
    autres réunies."""

    def test_a_burst_collapses_to_one_line(self):
        texte = (
            "Formatting 'disk.raw'\n"
            + "".join(f"transferred {i}.0 MiB of 3.0 GiB ({i}%)\n" for i in range(50))
            + "scsi0: successfully created disk\n"
        )
        propre = pve.collapse_progress(texte)
        self.assertIn("50 lignes d'avancement", propre)
        self.assertIn("successfully created disk", propre)
        self.assertLess(len(propre.splitlines()), 6)

    def test_what_is_not_progress_is_untouched(self):
        texte = "400 Parameter verification failed.\nnet0: invalid format\n"
        self.assertEqual(pve.collapse_progress(texte).strip(), texte.strip())


class TestLesChoix(unittest.TestCase):
    def test_the_vmid_skips_the_taken_ones(self):
        """Proxmox refuse un VMID pris, et le dit APRÈS le téléchargement de
        l'image : on choisit donc avant, d'après ce que l'hôte déclare."""
        self.assertEqual(
            102, pve.next_vmid([{"vmid": 100}, {"vmid": 101}, {"vmid": 103}])
        )
        self.assertEqual(100, pve.next_vmid([]))

    def test_a_reserved_vmid_is_skipped_like_a_taken_one(self):
        """Un VMID qu'un plan Set-OPS DÉCLARE n'existe pas encore sur
        l'hôte : le prendre poserait une VM là où la flotte veut la sienne,
        et la collision ne se verrait qu'au déploiement du moteur."""
        self.assertEqual(101, pve.next_vmid([{"vmid": 100}], reserves={100}))
        self.assertEqual(
            103, pve.next_vmid([{"vmid": 100}], reserves={101, 102})
        )

    def test_a_reservation_out_of_the_way_changes_nothing(self):
        self.assertEqual(100, pve.next_vmid([], reserves={999999999}))

    def test_what_is_not_a_whole_number_is_not_a_reservation(self):
        """Une réserve illisible ne doit pas décaler le choix en silence."""
        self.assertEqual(100, pve.next_vmid([], reserves={"100", None}))

    def test_the_storage_is_the_freest_active_one(self):
        st = pve.parse_storages(PVESM)
        self.assertEqual("local", pve.pick_storage(st))

    def test_an_unknown_storage_is_refused_not_guessed(self):
        """« local-lvm » n'existe pas partout : un repli deviné ferait échouer
        « qm set » après le téléchargement de l'image."""
        self.assertEqual("", pve.pick_storage(pve.parse_storages(PVESM), "nas"))

    def test_vmbr0_wins_when_it_exists(self):
        self.assertEqual("vmbr0", pve.pick_bridge(["vmbr9", "vmbr0"]))
        self.assertEqual("br-lan", pve.pick_bridge(["br-lan"]))
        self.assertEqual("", pve.pick_bridge([]))


class TestLesCommandes(unittest.TestCase):
    def _spec(self, **extra):
        base = {
            "name": "vm-essai",
            "memory": 2048,
            "vcpus": 2,
            "disk": "12G",
            "storage": "local",
            "bridge": "vmbr0",
            "image": "debian-13-generic-amd64.qcow2",
            "sshkey_path": "/root/.ssh/erplibre-deploy.pub",
            "ipconfig": "ip=10.10.10.150/24,gw=10.10.10.1",
        }
        base.update(extra)
        return base

    def test_the_sequence_is_in_the_order_proxmox_needs(self):
        cmds = pve.create_cmds(100, self._spec())
        joint = "\n".join(cmds)
        self.assertTrue(cmds[0].startswith("qm create 100"))
        self.assertIn("import-from=", joint)
        self.assertIn(":cloudinit", joint)
        self.assertIn("--boot order=scsi0", joint)
        self.assertIn("qm resize 100 scsi0 12G", joint)
        self.assertTrue(cmds[-1].endswith("qm start 100"))

    def test_without_3d_the_screen_stays_the_serial_console(self):
        """Le défaut d'une machine de serveur : « qm terminal » en dépend, et
        poser un périphérique vidéo d'office changerait son matériel."""
        creation = pve.create_cmds(100, self._spec())[0]
        self.assertIn("--vga serial0", creation)
        self.assertIn("--serial0 socket", creation)

    def test_3d_asks_for_an_accelerated_screen(self):
        """« virtio-gl » donne à l'invité un virtio-gpu que le VIRGL de
        l'hôte accélère."""
        creation = pve.create_cmds(100, self._spec(gpu3d=True))[0]
        self.assertIn("--vga virtio-gl", creation)
        self.assertNotIn("--vga serial0", creation)

    def test_the_serial_port_survives_the_accelerated_screen(self):
        """Le port série reste posé : sans lui, « qm terminal » n'a plus rien
        où s'attacher, et une VM qui ne démarre pas devient muette."""
        self.assertIn(
            "--serial0 socket", pve.create_cmds(100, self._spec(gpu3d=True))[0]
        )

    def test_the_agent_and_the_serial_console_are_asked_for(self):
        """Sans agent, aucune adresse ; sans serial0, « qm terminal » est
        inutilisable et il ne reste que l'interface web."""
        cmd = pve.create_cmds(100, self._spec())[0]
        self.assertIn("--agent enabled=1", cmd)
        self.assertIn("--serial0 socket", cmd)

    def test_a_name_with_a_space_cannot_break_the_command(self):
        """Le nom vient d'une saisie : découpée par le shell, elle doit rester
        UN argument. « rm » ne doit jamais devenir une commande."""
        mechant = "vm essai; rm -rf /"
        cmds = pve.create_cmds(100, self._spec(name=mechant))
        args = shlex.split(cmds[0])
        self.assertIn(mechant, args)
        self.assertNotIn("rm", args)

    def test_destroy_stops_first_and_purges(self):
        cmd = pve.destroy_cmd(100, "vm-essai")
        self.assertLess(cmd.index("qm stop 100"), cmd.index("qm destroy"))
        self.assertIn("--purge 1", cmd)

    def test_destroy_refuses_before_it_destroys(self):
        """Le VMID adresse, le nom prouve : un VMID libéré est RÉATTRIBUÉ,
        et détruire « le 101 » d'un écran d'il y a trois questions détruit
        ce qui porte le 101 maintenant — disques et sauvegardes compris."""
        cmd = pve.destroy_cmd(101, "vm-essai")
        self.assertLess(cmd.index("REFUS"), cmd.index("qm destroy"))
        self.assertIn("vm-essai", cmd)

    def test_destroy_is_one_string_and_not_two(self):
        """Rendues en deux morceaux, elles étaient jouées dans DEUX shells
        distants : le « exit 1 » du garde ne fermait que le premier, et la
        destruction partait quand même."""
        cmd = pve.destroy_cmd(101, "vm-essai")
        self.assertIsInstance(cmd, str)
        self.assertLess(cmd.index("exit 1"), cmd.index("qm stop"))

    def test_destroy_without_purge_keeps_the_disks(self):
        """Contrôle positif : « --purge » était inconditionnel côté menu,
        et « --destroy-unreferenced-disks » l'était tout à fait."""
        cmd = pve.destroy_cmd(101, "vm-essai", purge=False)
        self.assertNotIn("--purge", cmd)
        self.assertNotIn("--destroy-unreferenced-disks", cmd)

    def test_destroy_does_not_write_the_suite_itself(self):
        """Deux copies divergent, et c'est celle du menu qui perdrait le
        garde. Le corps vient du verbe partagé."""
        import ast
        import os

        racine = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
        chemin = os.path.join(racine, "script", "proxmox", "proxmox_deploy.py")
        with open(chemin, encoding="utf-8") as fichier:
            arbre = ast.parse(fichier.read())
        corps = [
            noeud
            for noeud in ast.walk(arbre)
            if isinstance(noeud, ast.FunctionDef)
            and noeud.name == "destroy_cmd"
        ][0]
        appels = [
            noeud.func.attr
            for noeud in ast.walk(corps)
            if isinstance(noeud, ast.Call)
            and isinstance(noeud.func, ast.Attribute)
        ]
        self.assertIn("pve_delete_suite", appels)

    def test_the_image_is_fetched_once_on_the_host(self):
        cmd = pve.image_fetch_cmd("https://x/deb.qcow2", "deb.qcow2")
        self.assertIn("if [ -s", cmd)
        self.assertIn("wget", cmd)

    def test_a_substituted_image_names_what_to_do_first(self):
        """Cet hôte peut être une VM derrière le cache de téléchargement :
        effacer l'image la fera resservir à l'identique depuis le magasin.
        L'entrée s'en retire d'abord, et l'échec le dit — c'est là que
        l'opérateur se tient quand la somme lâche."""
        cmd = pve.image_fetch_cmd("https://x/deb.qcow2", "deb.qcow2", sha256="ab" * 32)
        self.assertIn("--oublie", cmd)
        self.assertIn("rm -f", cmd)
        # Vers l'erreur standard : la sortie normale est lue par la machine.
        self.assertIn(">&2", cmd)

    def test_the_remedy_names_the_url_it_forgets(self):
        """Le message dit de lancer cette commande EN PREMIER, et une
        commande qu'on ne peut pas recopier telle quelle vaut moins que pas
        de commande.

        « printf %s » sans opérande n'écrit rien ; « --oublie » lit alors un
        flux vide, n'efface rien et sort à 0. L'opérateur croit avoir purgé,
        efface l'image, relance — et le magasin ressert les mêmes octets,
        indéfiniment. Le succès silencieux est le pire des deux."""
        url = "https://exemple.invalide/img/deb.qcow2"
        cmd = pve.image_fetch_cmd(url, "deb.qcow2", sha256="ab" * 32)
        self.assertIn(url, cmd)
        oubli = cmd[cmd.index("printf") : cmd.index("--oublie")]
        self.assertIn(url, oubli)
        self.assertIn("GET ", oubli)

    def test_the_remedy_survives_a_real_shell(self):
        """Joué pour de vrai : c'est la LIGNE RENDUE qui compte, pas la
        chaîne Python. Elle traverse deux quotages — celui de l'aide, puis
        celui du « echo » qui la porte — et une interpolation tombée ne se
        voit qu'ici."""
        import subprocess

        url = "https://exemple.invalide/img/deb.qcow2"
        cmd = pve.image_fetch_cmd(url, "deb.qcow2", sha256="ab" * 32)
        aide = cmd[cmd.index("echo 'rm -f") + len("echo ") :]
        aide = aide[: aide.index(" >&2")]
        rendu = subprocess.run(
            ["sh", "-c", f"echo {aide}"], capture_output=True, text=True
        )
        self.assertEqual(rendu.returncode, 0, rendu.stderr)
        self.assertIn(f"'GET {url}'", rendu.stdout)
        # Le tube est complet : un « printf » nu ne serait pas recopiable.
        self.assertIn("| sudo erplibre_go_qemu_cache --oublie", rendu.stdout)

    def test_the_failure_is_still_a_failure(self):
        """Un message n'absout pas : « false » garde le code de retour, sans
        quoi le déploiement continuerait sur une image substituée."""
        cmd = pve.image_fetch_cmd("https://x/deb.qcow2", "deb.qcow2", sha256="ab" * 32)
        self.assertIn("false;", cmd)

    # Un nom de lien montant qui ne peut pas apparaître par accident dans une
    # commande : l'épreuve compte SES occurrences.
    MONTANT = "enp7s0banc"

    def test_the_internal_bridge_never_touches_a_physical_nic(self):
        """Le point le plus important de ce module : ajouter l'interface au
        pont déplace l'adresse de l'hôte et coupe la session SSH — à distance,
        sans retour."""
        cmds = pve.bridge_setup_cmds(uplink="enp1s0")
        joint = "\n".join(cmds)
        self.assertIn("bridge-ports none", joint)
        self.assertNotIn("bridge-ports enp1s0", joint)
        self.assertIn("MASQUERADE", joint)
        self.assertIn("ip_forward", joint)

    def test_the_uplink_is_named_only_as_an_iptables_output(self):
        """MESURÉ SUR CHAQUE OCCURRENCE, et non sur une orthographe. Le garde
        d'à côté n'interdit qu'une façon d'enrôler la carte ; cette fonction en
        connaît une seconde — son repli monte le pont à la main, où un « ip link
        set <montant> master <pont> » asservirait la carte physique sans qu'un
        seul « bridge-ports » apparaisse. La catastrophe est la même : l'adresse
        de l'hôte se déplace et la session ssh tombe, à distance, sans retour.

        La seule place légitime du lien montant est la sortie d'une règle de
        NAT. Tout autre usage, connu ou à venir, fait rougir."""
        for vlan in (False, True):
            joint = "\n".join(
                pve.bridge_setup_cmds(uplink=self.MONTANT, vlan_aware=vlan)
            )
            self.assertIn(self.MONTANT, joint)
            for prise in re.finditer(re.escape(self.MONTANT), joint):
                avant = joint[max(0, prise.start() - 3) : prise.start()]
                with self.subTest(vlan=vlan, avant=avant):
                    self.assertEqual("-o ", avant)

    def test_no_uplink_means_the_name_appears_nowhere(self):
        self.assertNotIn(
            self.MONTANT, "\n".join(pve.bridge_setup_cmds(uplink=""))
        )

    def test_the_idempotence_test_matches_what_the_command_adds(self):
        """Mesuré sur l'EFFET, non sur « grep -qE » et « || » recopiés du
        source : un motif rendu incapable de trouver la strophe qu'il ajoute
        laissait le garde vert, et « /etc/network/interfaces » accumulait des
        « auto vmbr0 » en double. Une réécriture équivalente en « if ! … ; then
        … ; fi » le faisait rougir à tort."""
        cas = [
            (nom, vlan)
            for nom in ("vmbr0", "vmbr42")
            for vlan in (False, True)
        ]
        for nom, vlan in cas:
            with self.subTest(nom=nom, vlan=vlan):
                cmds = pve.bridge_setup_cmds(nom=nom, vlan_aware=vlan)
                pose = next(c for c in cmds if "/etc/network/interfaces" in c)
                motif = re.search(r"grep -qE '([^']+)'", pose)
                self.assertIsNotNone(motif, pose)
                self.assertIsNotNone(
                    re.search(motif.group(1), f"auto {nom}", re.M),
                    (motif.group(1), nom),
                )

    def test_the_bridge_is_not_vlan_aware_unless_asked(self):
        """CE QUI PROTÈGE LES USAGES DÉJÀ POSÉS DESSUS. Un pont qui devient
        conscient des VLAN filtre ce qu'il laissait passer, et le labo de
        développement imbriqué n'a pas demandé ce changement."""
        joint = "\n".join(pve.bridge_setup_cmds())
        self.assertNotIn("bridge-vlan-aware", joint)
        self.assertNotIn("bridge-vids", joint)

    def test_asking_for_it_declares_both_lines(self):
        """Une carte de VM taguée sur un pont qui ne l'est pas démarre et reste
        injoignable : la panne ne se voit ni à la création, ni dans un code de
        retour."""
        joint = "\n".join(pve.bridge_setup_cmds(vlan_aware=True))
        self.assertIn("bridge-vlan-aware yes", joint)
        self.assertIn("bridge-vids", joint)

    def test_the_vid_range_leaves_the_native_vlan_out(self):
        """Le VID 1 est le VLAN natif, non tagué : l'annoncer ferait passer le
        trafic sans étiquette pour du trafic étiqueté 1."""
        joint = "\n".join(pve.bridge_setup_cmds(vlan_aware=True))
        plage = re.search(r"bridge-vids (\d+)-(\d+)", joint)
        self.assertIsNotNone(plage, joint)
        bas, haut = int(plage.group(1)), int(plage.group(2))
        self.assertEqual(2, bas)
        self.assertEqual(pve.VLAN_MAX, haut)

    def test_the_vid_range_covers_what_the_engine_derives(self):
        """Le moteur Set-OPS dérive ses VLAN au-dessus de 1000 et sous la borne
        du 802.1Q ; une plage plus courte refuserait celles du haut."""
        self.assertEqual(4094, pve.VLAN_MAX)
        joint = "\n".join(pve.bridge_setup_cmds(vlan_aware=True))
        bas, haut = re.search(r"bridge-vids (\d+)-(\d+)", joint).groups()
        self.assertLessEqual(int(bas), 1000)
        self.assertGreaterEqual(int(haut), 4094)

    def test_a_vlan_aware_bridge_still_touches_no_physical_nic(self):
        joint = "\n".join(
            pve.bridge_setup_cmds(uplink="enp1s0", vlan_aware=True)
        )
        self.assertIn("bridge-ports none", joint)
        self.assertNotIn("bridge-ports enp1s0", joint)

    def test_an_internal_bridge_gets_a_static_address(self):
        """Aucun DHCP n'y répondrait : la VM resterait muette."""
        ponts = pve.parse_bridge_config(INTERFACES)
        self.assertEqual(
            "ip=10.10.10.150/24,gw=10.10.10.1",
            pve.ipconfig_for(ponts["vmbr0"], 100),
        )

    def test_a_lan_bridge_gets_dhcp(self):
        ponts = pve.parse_bridge_config(INTERFACES)
        self.assertEqual("ip=dhcp", pve.ipconfig_for(ponts["vmbr1"], 100))

    def test_two_vms_do_not_share_an_address(self):
        ponts = pve.parse_bridge_config(INTERFACES)
        a = pve.ipconfig_for(ponts["vmbr0"], 100)
        b = pve.ipconfig_for(ponts["vmbr0"], 101)
        self.assertNotEqual(a, b)

    def test_a_static_address_is_known_before_boot(self):
        self.assertEqual(
            "10.10.10.150",
            pve.ip_from_ipconfig("ip=10.10.10.150/24,gw=10.10.10.1"),
        )
        self.assertEqual("", pve.ip_from_ipconfig("ip=dhcp"))


class TestLesBatisseursDeCommandeDeGestion(unittest.TestCase):
    """Cinq fonctions composent une commande pour un shell ROOT distant.

    Aucune n'avait d'épreuve. Elles ne décident rien et n'affichent rien —
    c'est justement ce qui les rend éprouvables sans hôte, et ce qui rendait
    leur absence de couverture facile à ne pas voir.

    Ce qui se vérifie ici n'est pas l'orthographe d'une chaîne, qui ne vaut
    qu'une relecture : ce sont les INVARIANTS QUI TRAVERSENT LES MODULES —
    un réglage posé à la création dont une action de gestion dépend des mois
    plus tard, et les valeurs qui, interpolées, arriveraient dans ce shell.
    """

    def test_the_serial_console_needs_what_creation_lays_down(self):
        """« qm terminal » ouvre serial0. Retirer « --serial0 » de la
        création laisserait cette action échouer sur des VM neuves
        seulement, longtemps après le changement qui l'a cassée."""
        spec = {
            "name": "vm-essai",
            "memory": 2048,
            "vcpus": 2,
            "disk": "12G",
            "storage": "local",
            "bridge": "vmbr0",
            "image": "debian-13-genericcloud-amd64.qcow2",
            "sshkey_path": "/root/.ssh/erplibre-deploy.pub",
            "ipconfig": "ip=dhcp",
        }
        # Le lien est à SENS UNIQUE et ne se voit dans aucune signature :
        # la commande de console ne nomme pas le périphérique, elle ouvre
        # celui que la création a posé. C'est donc le côté création qui se
        # tient ici — le seul des deux qui puisse casser l'autre.
        creation = "\n".join(pve.create_cmds(100, spec))
        self.assertIn("--serial0 socket", creation)
        self.assertIn("--vga serial0", creation)
        self.assertEqual("qm terminal 100", pve.console_cmd(100))

    def test_the_guest_ip_needs_the_agent_creation_enables(self):
        """L'adresse se demande à l'agent invité ; sans « --agent » à la
        création, la commande rend une erreur de l'outil plutôt qu'une
        adresse, et l'on cherche du côté du réseau."""
        spec = {
            "name": "vm-essai",
            "memory": 2048,
            "vcpus": 2,
            "disk": "12G",
            "storage": "local",
            "bridge": "vmbr0",
            "image": "debian-13-genericcloud-amd64.qcow2",
            "sshkey_path": "/root/.ssh/erplibre-deploy.pub",
            "ipconfig": "ip=dhcp",
        }
        self.assertIn("--agent", "\n".join(pve.create_cmds(100, spec)))
        self.assertIn("guest cmd", pve.guest_ip_cmd(100))

    def test_the_vmid_is_a_number_everywhere(self):
        """Le seul jeton interpolé dans ces commandes vient de « qm list »,
        où il est converti en entier derrière un contrôle de chiffres. Le
        vérifier ici plutôt que de s'en souvenir : ces fonctions sont
        publiques et le prochain appelant ne lira pas l'analyseur."""
        vmid = pve.parse_qm_list("100 nom running 2048 disque 1234")[0]["vmid"]
        self.assertIsInstance(vmid, int)
        for commande in (
            pve.status_cmd(vmid),
            pve.console_cmd(vmid),
            pve.guest_ip_cmd(vmid),
            pve.resize_cmd(vmid, "+10G"),
        ):
            with self.subTest(commande=commande):
                self.assertIn(" 100", commande)

    def test_nothing_shell_special_survives_the_size_check(self):
        """La taille est la SEULE valeur saisie qui entre dans ces
        commandes. Le contrôle vit chez l'appelant ; l'épreuve tient ce
        qu'il laisse passer, parce qu'un second appelant le recopiera."""
        motif = re.compile(r"^\+?\d+[MGT]$")
        for refuse in (
            "10G; rm -rf /",
            "$(id)",
            "`id`",
            "10G && reboot",
            "10G\nreboot",
            "",
            "10",
            "-5G",
        ):
            with self.subTest(saisie=refuse):
                self.assertIsNone(motif.match(refuse.strip()))
        for accepte in ("+10G", "40G", "512M", "2T"):
            with self.subTest(saisie=accepte):
                self.assertIsNotNone(motif.match(accepte))

    def test_resize_never_builds_a_shrink_of_its_own(self):
        """Proxmox refuse de rétrécir, et le dire AVANT évite de croire à
        une panne de l'outil. La fonction ne compose donc rien qui
        prétende le faire — elle recopie ce qu'on lui donne."""
        self.assertEqual("qm resize 7 scsi0 +10G", pve.resize_cmd(7, "+10G"))
        self.assertEqual(
            "qm resize 7 virtio0 40G", pve.resize_cmd(7, "40G", "virtio0")
        )

    def test_the_orphan_sweep_lists_and_never_erases(self):
        """« On les LISTE, on n'efface rien sans demander. » Un « rm » ou un
        « pvesm free » glissé là effacerait des disques à la lecture d'un
        écran d'inventaire."""
        commande = pve.orphan_disks_cmd()
        self.assertIn("pvesm list", commande)
        for destructeur in ("rm ", "free", "destroy", "delete", "wipe"):
            with self.subTest(mot=destructeur):
                self.assertNotIn(destructeur, commande)

    def test_the_verbose_status_asks_for_more_than_the_list_shows(self):
        """« qm list » rend cinq colonnes ; le détail d'UNE machine demande
        « --verbose », sans quoi cette action redirait ce qu'on vient de
        lire."""
        self.assertIn("--verbose", pve.status_cmd(100))


class TestLeModeDEmploiNeCompteNiNeNumerote(unittest.TestCase):
    """Une page qui compte des entrées de menu, ou qui en désigne une par
    son rang, vieillit au premier ajout — et sans un mot.

    Les deux sont arrivés ici : « les dix-sept entrées de QEMU/KVM » quand
    le menu en portait vingt, et « l'entrée 13 écrit ~/.ssh/config » dans
    la même phrase. Le lecteur n'a aucun moyen de savoir que le compte a
    bougé ; la page reste parfaitement lisible.

    Le contrôle porte sur la SOURCE bilingue et sur chaque langue : une
    moitié corrigée laisserait l'autre mentir.
    """

    CHIFFRES = (
        r"\d+",
        "dix-sept|dix-huit|dix-neuf|vingt|seize|quinze",
        "seventeen|eighteen|nineteen|twenty|sixteen|fifteen",
    )

    @classmethod
    def moities(cls):
        import pathlib

        racine = pathlib.Path(__file__).resolve().parents[1]
        chemin = racine / "script" / "proxmox" / "README.base.md"
        source = chemin.read_text(encoding="utf-8")
        anglais, _sep, francais = source.partition("<!-- [fr] -->")
        return (("en", anglais), ("fr", francais))

    def test_it_counts_no_menu_entry(self):
        # Jusqu'à trois mots entre le nombre et « entrées » : le compte
        # s'écrit « les vingt entrées de QEMU/KVM » comme « the twenty
        # QEMU/KVM entries ». Exiger l'adjacence laisse passer la
        # seconde forme.
        motif = re.compile(
            r"(%s)((\s+|\s*/\s*)[\w./-]+){0,3}\s+(entries|entrées)"
            % "|".join(self.CHIFFRES),
            re.IGNORECASE,
        )
        for langue, moitie in self.moities():
            with self.subTest(langue=langue):
                self.assertEqual([], motif.findall(moitie))

    def test_it_points_at_no_entry_by_its_rank(self):
        """Insérer une entrée au-dessus décale la cible, et la page
        continue d'envoyer au même rang."""
        motif = re.compile(r"(entry|entrée)\s+\d+", re.IGNORECASE)
        for langue, moitie in self.moities():
            with self.subTest(langue=langue):
                self.assertEqual([], motif.findall(moitie))


class TestLePrivilege(unittest.TestCase):
    def test_the_whole_command_is_wrapped_not_just_its_first_word(self):
        """« sudo mkdir && if … fi » n'élèverait que le mkdir, et la
        redirection resterait celle du shell non privilégié : « permission
        denied » sur /root ou /boot/efi."""
        compose = "mkdir -p /root/.ssh && printf x > /root/.ssh/k"
        enrobe = pve.wrap_privilege(compose, "sudo ")
        self.assertTrue(enrobe.startswith("sudo sh -c "))
        self.assertIn("printf x > /root/.ssh/k", enrobe)

    def test_without_sudo_the_command_is_untouched(self):
        self.assertEqual("qm list", pve.wrap_privilege("qm list", ""))

    def test_ssh_never_asks_a_question_it_cannot_show(self):
        """BatchMode : une invite de mot de passe dans un menu bloquerait sans
        rien afficher."""
        argv = pve.ssh_argv({"target": "root@h"}, "qm list")
        self.assertIn("BatchMode=yes", argv)
        self.assertIn("ConnectTimeout=10", " ".join(argv))

    def test_the_jump_and_the_port_travel(self):
        argv = pve.ssh_argv({"target": "root@h", "jump": "rebond", "port": "2222"}, "x")
        self.assertIn("-J", argv)
        self.assertIn("rebond", argv)
        self.assertIn("-p", argv)
        self.assertIn("2222", argv)

    def test_a_console_gets_a_tty_and_no_batchmode(self):
        argv = pve.ssh_argv({"target": "root@h"}, "qm terminal 100", tty=True)
        self.assertIn("-t", argv)
        self.assertNotIn("BatchMode=yes", argv)


class TestChoixDeLHote(unittest.TestCase):
    """La question propre à Proxmox : sur QUELLE machine ?"""

    def _todo(self):
        todo = TODO.__new__(TODO)
        todo._pve_remember_host = lambda h: None
        return todo

    def test_an_unknown_host_key_is_recognised(self):
        for texte in (
            "Host key verification failed.",
            "The authenticity of host '10.0.0.1' can't be established.",
            "No ED25519 host key is known for 10.0.0.1",
        ):
            self.assertTrue(appliance_ssh.hostkey_missing(texte), texte)
        self.assertFalse(appliance_ssh.hostkey_missing("Permission denied"))

    def _confirm(self, reponses):
        """reponses : [(code, sortie)] pour chaque appel à pve.run."""
        it = iter(reponses)
        with mock.patch.object(pve, "run", side_effect=lambda *a, **k: next(it)):
            import contextlib
            import io

            out = io.StringIO()
            with contextlib.redirect_stdout(out):
                host = self._todo()._pve_confirm_host(
                    {"target": "erplibre@10.0.0.5", "jump": ""}
                )
            return host, out.getvalue()

    def test_a_non_proxmox_host_is_refused_with_what_was_seen(self):
        # Deux appels : « pveversion », puis la sonde qui demande à ssh s'il
        # passe — c'est elle qui distingue les deux pannes.
        host, sortie = self._confirm([(127, "bash: pveversion: not found"), (0, "")])
        self.assertIsNone(host)
        self.assertIn("pveversion", sortie)

    def test_a_reachable_machine_without_proxmox_says_exactly_that(self):
        """La machine répond, c'est Proxmox qui manque : le message le dit,
        au lieu de parler d'injoignabilité."""
        host, sortie = self._confirm(
            [
                (127, AVERTISSEMENT + "bash: pveversion: command not found"),
                (0, AVERTISSEMENT),
            ]
        )
        self.assertIsNone(host)
        # Comparé à la TRADUCTION, pas à un mot français : la langue de
        # l'interface se change (EL_LANG), et un test qui la suppose échoue
        # pour une raison qui n'a rien à voir avec ce qu'il vérifie.
        self.assertIn(t("Reachable, but Proxmox VE is not there:"), sortie)
        self.assertIn("install_proxmox.sh", sortie)
        # Et surtout : ne plus envoyer chercher un problème de réseau.
        self.assertNotIn(t("SSH does not get through:"), sortie)

    def test_an_unreachable_machine_says_ssh_does_not_get_through(self):
        panne = "ssh: connect to host 10.0.0.9 port 22: No route to host"
        host, sortie = self._confirm([(255, panne), (255, panne)])
        self.assertIsNone(host)
        self.assertIn("No route to host", sortie)
        self.assertNotIn("install_proxmox.sh", sortie)

    def test_the_ssh_key_warning_is_never_shown_as_the_error(self):
        # Affichée comme preuve, elle envoyait chercher un problème de clé
        # d'hôte qui n'existait pas — c'est ce qu'on voyait dans le rapport.
        host, sortie = self._confirm([(127, AVERTISSEMENT), (0, AVERTISSEMENT)])
        self.assertIsNone(host)
        self.assertNotIn("Permanently added", sortie)

    def test_the_install_hint_pipes_the_repo_script(self):
        # Le script est autonome : « bash -s » suffit, rien à copier d'abord.
        indice = self._todo()._pve_install_hint({"target": "pve1"})
        self.assertIn(TODO.PVE_INSTALL_SCRIPT, indice)
        self.assertIn("ssh pve1 sudo bash -s", indice)

    def test_a_non_root_access_gets_sudo(self):
        """C'est le cas de la voie « VM QEMU locale » : cloud-init crée
        erplibre, pas root."""
        host, _s = self._confirm([(0, PVEVERSION), (0, "1000\n"), (0, "")])
        self.assertEqual("sudo ", host["sudo"])
        self.assertEqual("9.2.11", host["version"])

    def test_root_needs_no_sudo(self):
        host, _s = self._confirm([(0, PVEVERSION), (0, "0\n")])
        self.assertEqual("", host["sudo"])

    def test_without_root_nor_passwordless_sudo_it_stops(self):
        """Un sudo qui réclame un mot de passe bloquerait chaque commande du
        menu sur une invite que personne ne voit."""
        host, sortie = self._confirm(
            [
                (0, PVEVERSION),
                (0, "1000\n"),
                (1, "sudo: a password is required"),
            ]
        )
        self.assertIsNone(host)
        self.assertIn("root", sortie)


# « pvesh get /nodes/<nœud>/hardware/usb --output-format json » : un
# concentrateur racine, un concentrateur, un clavier, un Stream Deck et deux
# Stream Deck identiques. Numéros de série inventés.
HARDWARE_USB = """[
 {"busnum": 1, "class": 9, "devnum": 1, "level": 0, "port": 0,
  "prodid": "0002", "vendid": "1d6b", "product": "xHCI Host Controller",
  "manufacturer": "Linux 6.8.12-4-pve xhci-hcd", "speed": "480"},
 {"busnum": 1, "class": 9, "devnum": 2, "level": 1, "port": 1,
  "prodid": "0608", "vendid": "05e3", "product": "USB2.0 Hub",
  "usbpath": "1", "speed": "480"},
 {"busnum": 1, "class": 0, "devnum": 3, "level": 2, "port": 4,
  "prodid": "c31c", "vendid": "046d", "product": "USB Keyboard",
  "manufacturer": "Logitech", "usbpath": "1.4", "speed": "1.5"},
 {"busnum": 3, "class": 0, "devnum": 5, "level": 1, "port": 2,
  "prodid": "0080", "vendid": "0fd9", "product": "Stream Deck MK.2",
  "manufacturer": "Elgato", "serial": "SERIE-ESSAI-A", "usbpath": "2",
  "speed": "12"},
 {"busnum": 2, "class": 0, "devnum": 7, "level": 1, "port": 3,
  "prodid": "006d", "vendid": "0FD9", "product": "Stream Deck Mini",
  "manufacturer": "Elgato", "usbpath": "3", "speed": "12"},
 {"busnum": 2, "class": 0, "devnum": 8, "level": 1, "port": 4,
  "prodid": "006d", "vendid": "0fd9", "product": "Stream Deck Mini",
  "manufacturer": "Elgato", "usbpath": "4", "speed": "12"}
]"""
QM_CONFIG_USB = """boot: order=scsi0
hotplug: network,disk
memory: 2048
usb0: host=0FD9:0080,usb3=1
usb2: spice
usb3: host=2-3
"""


class TestLUsb(unittest.TestCase):
    """« qm set -usbN » : un périphérique du nœud passé à une VM.

    Toujours persistant, sans le choix live/config de libvirt, et host=
    VID:PID suit le rebranchement : aucune règle udev côté Proxmox. Deux
    périphériques identiques se départagent par le port physique."""

    def test_the_list_is_read_with_pvesh_in_json(self):
        self.assertEqual(
            "pvesh get /nodes/pve-essai/hardware/usb --output-format json",
            pve.usb_list_cmd("pve-essai"),
        )

    def test_an_unknown_node_falls_back_to_localhost(self):
        self.assertIn("/nodes/localhost/hardware/usb", pve.usb_list_cmd(""))

    def test_a_node_name_cannot_break_the_command(self):
        args = shlex.split(pve.usb_list_cmd("x; rm -rf /"))
        self.assertNotIn("rm", args)
        self.assertEqual("--output-format", args[3])

    def test_hubs_are_dropped_and_decks_come_first(self):
        devs = pve.parse_hardware_usb(HARDWARE_USB)
        self.assertEqual(
            [
                ("0fd9", "006d", "2-3"),
                ("0fd9", "006d", "2-4"),
                ("0fd9", "0080", "3-2"),
                ("046d", "c31c", "1-1.4"),
            ],
            [(d["vid"], d["pid"], d["sysname"]) for d in devs],
        )
        self.assertTrue(devs[0]["is_deck"])
        self.assertFalse(devs[-1]["is_deck"])

    def test_the_device_keeps_the_fields_of_a_sysfs_read(self):
        """La forme de qemu_usb.read_usb_device : device_line et
        device_label s'en servent sans adaptation."""
        from script.todo import qemu_usb as qu

        deck = [d for d in pve.parse_hardware_usb(HARDWARE_USB)][2]
        self.assertEqual(3, deck["busnum"])
        self.assertEqual(5, deck["devnum"])
        self.assertEqual("SERIE-ESSAI-A", deck["serial"])
        self.assertEqual("Elgato Stream Deck MK.2", qu.device_label(deck))

    def test_an_unreadable_answer_gives_nothing(self):
        for texte in ("", "pvesh: not found", "{}", "[1, 2]"):
            self.assertEqual([], pve.parse_hardware_usb(texte), texte)

    def test_a_unique_device_is_taken_by_vid_pid(self):
        devs = pve.parse_hardware_usb(HARDWARE_USB)
        mk2 = [d for d in devs if d["pid"] == "0080"][0]
        self.assertEqual("0fd9:0080", pve.usb_selector_for(mk2, devs))

    def test_two_identical_devices_are_pinned_to_their_port(self):
        devs = pve.parse_hardware_usb(HARDWARE_USB)
        minis = [d for d in devs if d["pid"] == "006d"]
        self.assertEqual(["2-3", "2-4"], [pve.usb_selector_for(d, devs) for d in minis])

    def test_a_libvirt_bus_dev_becomes_a_physical_port(self):
        """« bus.périphérique » est la forme libvirt de deux decks
        identiques ; Proxmox ne la lit pas, et le chemin du nœud la
        remplace."""
        devs = pve.parse_hardware_usb(HARDWARE_USB)
        self.assertEqual("2-4", pve.usb_host_for("2.8", devs))
        self.assertEqual("2-4", pve.usb_host_for("002.008", devs))
        self.assertEqual("0fd9:0080", pve.usb_host_for("0fd9:0080", []))
        self.assertEqual("", pve.usb_host_for("9.9", devs))
        self.assertEqual("", pve.usb_host_for("n'importe quoi", devs))

    def test_the_usb_lines_of_qm_config(self):
        self.assertEqual(
            {0: "host=0FD9:0080,usb3=1", 2: "spice", 3: "host=2-3"},
            pve.parse_qm_config_usb(QM_CONFIG_USB),
        )
        self.assertEqual({}, pve.parse_qm_config_usb(QM_CONFIG))

    def test_the_device_of_a_usb_line(self):
        self.assertEqual("0fd9:0080", pve.usb_host_of("host=0FD9:0080,usb3=1"))
        self.assertEqual("2-3", pve.usb_host_of("host=2-3"))
        self.assertEqual("spice", pve.usb_host_of("spice"))
        self.assertEqual("", pve.usb_host_of("usb3=1"))

    def test_a_device_already_in_the_vm_is_found(self):
        ports = pve.parse_qm_config_usb(QM_CONFIG_USB)
        self.assertEqual([0], pve.usb_slots_for(ports, "0x0fd9:0x0080"))
        self.assertEqual([3], pve.usb_slots_for(ports, "2-3"))
        self.assertEqual([], pve.usb_slots_for(ports, "2-4"))

    def test_the_first_free_slot(self):
        ports = pve.parse_qm_config_usb(QM_CONFIG_USB)
        self.assertEqual(1, pve.next_usb_slot(ports))
        self.assertEqual(0, pve.next_usb_slot([]))
        self.assertEqual(4, pve.next_usb_slot([0, 1, 2, 3]))

    def test_a_full_vm_has_no_free_slot(self):
        self.assertIsNone(pve.next_usb_slot(range(5), pve.USB_SLOTS_LEGACY))
        self.assertEqual(5, pve.next_usb_slot(range(5)))
        self.assertIsNone(pve.next_usb_slot(range(pve.USB_SLOTS)))

    def test_the_slot_count_follows_the_version(self):
        self.assertEqual(14, pve.usb_slot_count("9.2.11"))
        self.assertEqual(14, pve.usb_slot_count("8.0.3"))
        self.assertEqual(5, pve.usb_slot_count("7.4-3"))
        self.assertEqual(5, pve.usb_slot_count(""))

    def test_the_attach_command(self):
        self.assertEqual(
            "qm set 100 -usb0 host=0fd9:0080,usb3=1",
            pve.usb_set_cmd(100, 0, "0x0FD9:0x0080"),
        )
        self.assertEqual(
            "qm set 100 -usb1 host=0fd9:0080",
            pve.usb_set_cmd(100, 1, "0fd9:0080", usb3=False),
        )

    def test_the_attach_command_accepts_a_physical_port(self):
        self.assertEqual(
            "qm set 100 -usb2 host=1-2.3,usb3=1",
            pve.usb_set_cmd(100, 2, "1-2.3"),
        )

    def test_an_unreadable_selector_is_refused(self):
        """La commande part dans un shell distant en root : rien d'autre
        qu'un VID:PID ou un bus-port n'y entre. « 3.5 » est la forme
        bus.périphérique de virt-install, que Proxmox ne lit pas."""
        for mauvais in ("3.5", "0fd9", "0fd9:0080; rm -rf /", "", "1-2/.."):
            with self.assertRaises(ValueError, msg=mauvais):
                pve.usb_set_cmd(100, 0, mauvais)
        with self.assertRaises(ValueError):
            pve.usb_set_cmd(100, -1, "0fd9:0080")

    def test_the_detach_command(self):
        self.assertEqual("qm set 100 -delete usb3", pve.usb_del_cmd(100, 3))

    def test_hotplug(self):
        self.assertTrue(pve.usb_hotplug(QM_CONFIG))
        self.assertFalse(pve.usb_hotplug(QM_CONFIG_USB))
        self.assertTrue(pve.usb_hotplug("hotplug: disk,usb\n"))
        self.assertTrue(pve.usb_hotplug("hotplug: 1\n"))
        self.assertFalse(pve.usb_hotplug("hotplug: 0\n"))


class TestLUsbALaCreation(unittest.TestCase):
    """spec["usb_hostdev"] : un port usbN par périphérique, AVANT le
    « qm start » final, pour que la VM naisse avec eux."""

    def _spec(self, **extra):
        return dict(SPEC_VM, **extra)

    def test_the_devices_come_before_the_start(self):
        cmds = pve.create_cmds(100, self._spec(usb_hostdev=["0fd9:0080", "2-3"]))
        self.assertEqual("qm start 100", cmds[-1])
        self.assertEqual(
            [
                "qm set 100 -usb0 host=0fd9:0080,usb3=1",
                "qm set 100 -usb1 host=2-3,usb3=1",
            ],
            cmds[-3:-1],
        )

    def test_a_single_string_and_duplicates(self):
        cmds = pve.create_cmds(100, self._spec(usb_hostdev="0fd9:0080"))
        self.assertEqual(1, sum("-usb" in c for c in cmds))
        cmds = pve.create_cmds(100, self._spec(usb_hostdev=["0fd9:0080", "0fd9:0080"]))
        self.assertEqual(1, sum("-usb" in c for c in cmds))

    def test_without_devices_nothing_changes(self):
        sans = pve.create_cmds(100, self._spec())
        for valeur in (None, [], True, False):
            self.assertEqual(sans, pve.create_cmds(100, self._spec(usb_hostdev=valeur)))

    def test_without_start_the_devices_close_the_sequence(self):
        cmds = pve.create_cmds(100, self._spec(usb_hostdev=["0fd9:0080"], start=False))
        self.assertEqual("qm set 100 -usb0 host=0fd9:0080,usb3=1", cmds[-1])

    def test_an_unreadable_selector_stops_the_sequence(self):
        with self.assertRaises(ValueError):
            pve.create_cmds(100, self._spec(usb_hostdev=["0fd9; reboot"]))


# Billet au format de « pvesh create …/spiceproxy --output-format json »,
# valeurs inventées. Le certificat y arrive avec des « \n » LITTÉRAUX.
BILLET_SPICE = {
    "type": "spice",
    "title": "VM 101 - vm-essai",
    "host": "pvespiceproxy:6566a1b2:101:pve-essai::0123abcd",
    "proxy": "http://pve-essai.invalid:3128",
    "tls-port": 61000,
    "password": "faux-billet",
    "ca": "-----BEGIN CERTIFICATE-----\\nMIIBinvente\\n-----END CERTIFICATE-----\\n",
    "host-subject": "OU=PVE Cluster Node,O=Proxmox Virtual Environment,"
    "CN=pve-essai.invalid",
    "secure-attention": "Ctrl+Alt+Ins",
    "delete-this-file": 1,
}


class TestLaRedirectionSpice(unittest.TestCase):
    """Un deck du POSTE redirigé vers une VM Proxmox par SPICE : un
    affichage SPICE, un port « usbN: spice » par deck, un billet pvesh mis
    en .vv, et remote-viewer avec le filtre des decks."""

    def test_the_display_type(self):
        self.assertEqual("std", pve.vga_type(QM_CONFIG))
        self.assertEqual("serial0", pve.vga_type("vga: serial0\n"))
        self.assertEqual("qxl", pve.vga_type("vga: qxl,memory=32\n"))
        self.assertEqual("virtio", pve.vga_type("vga: type=virtio\n"))

    def test_which_displays_run_spice(self):
        for vga in ("qxl", "qxl3", "virtio", "virtio-gl", "type=qxl2"):
            self.assertTrue(pve.spice_display(f"vga: {vga}\n"), vga)
        for vga in ("std", "serial0", "cirrus", "vmware", "none", "qxl5"):
            self.assertFalse(pve.spice_display(f"vga: {vga}\n"), vga)
        self.assertFalse(pve.spice_display(QM_CONFIG))

    def test_ready_needs_the_display_and_a_spice_port(self):
        self.assertTrue(pve.spice_ready("vga: qxl\nusb2: spice\n"))
        self.assertFalse(pve.spice_ready("vga: qxl\nusb0: host=0fd9:0080\n"))
        self.assertFalse(pve.spice_ready("vga: serial0\nusb0: spice\n"))

    def test_the_plan_of_a_deployed_vm(self):
        """Une VM du parc naît en « vga serial0 » : l'affichage change,
        et le port libre suit ceux du nœud déjà pris."""
        cfg = "vga: serial0\nusb0: host=0fd9:0080,usb3=1\n"
        plan = pve.spice_plan(cfg, wanted=2)
        self.assertEqual({"vga": True, "have": [], "slots": [1, 2], "short": 0}, plan)
        self.assertEqual(
            "qm set 101 -vga qxl -usb1 spice -usb2 spice",
            pve.spice_set_cmd(101, plan),
        )

    def test_existing_spice_ports_count(self):
        plan = pve.spice_plan("vga: virtio-gl\nusb3: spice\n", wanted=1)
        self.assertEqual({"vga": False, "have": [3], "slots": [], "short": 0}, plan)
        self.assertEqual("", pve.spice_set_cmd(101, plan))

    def test_a_full_vm_says_what_is_missing(self):
        pleine = "vga: qxl\n" + "".join(
            f"usb{n}: host=1-{n + 1}\n" for n in range(pve.USB_SLOTS_LEGACY)
        )
        plan = pve.spice_plan(pleine, 2, pve.USB_SLOTS_LEGACY)
        self.assertEqual([], plan["slots"])
        self.assertEqual(2, plan["short"])

    def test_the_ticket_command(self):
        self.assertEqual(
            "pvesh create /nodes/pve-essai/qemu/101/spiceproxy --output-format json",
            pve.spiceproxy_cmd("pve-essai", "101"),
        )
        self.assertIn("/nodes/localhost/", pve.spiceproxy_cmd("", 101))
        with self.assertRaises(ValueError):
            pve.spiceproxy_cmd("pve-essai", "101; reboot")

    def test_the_ticket_is_read(self):
        self.assertEqual(BILLET_SPICE, pve.parse_spiceproxy(json.dumps(BILLET_SPICE)))
        for mauvais in ("", "non json", "[]", '{"type": "spice"}'):
            self.assertEqual({}, pve.parse_spiceproxy(mauvais), mauvais)

    def test_the_ticket_is_read_among_stderr_lines(self):
        """stdout et stderr arrivent mêlés : l'objet se trouve avant, entre
        ou après des avertissements, compact ou indenté."""
        billet = json.dumps(BILLET_SPICE)
        for sortie in (
            billet + "\nperl: warning: Setting locale failed.\n",
            "sudo: avertissement invente\n" + billet,
            "bruit {pas du json\n" + json.dumps(BILLET_SPICE, indent=1),
            '{"type": "autre"}\n' + billet,
        ):
            self.assertEqual(BILLET_SPICE, pve.parse_spiceproxy(sortie), sortie)
        self.assertEqual({}, pve.parse_spiceproxy(None))

    def test_the_noise_never_carries_the_ticket(self):
        partiel = dict(BILLET_SPICE, proxy="")
        for billet in (json.dumps(partiel), json.dumps(partiel, indent=1)):
            sortie = billet + "\nperl: warning: locale\n"
            lignes = pve.spiceproxy_noise(sortie)
            self.assertEqual(["perl: warning: locale"], lignes)
            self.assertNotIn("faux-billet", "\n".join(lignes))
            self.assertNotIn("pvespiceproxy", "\n".join(lignes))

    def test_the_vv_file(self):
        vv = pve.spice_vv_text(BILLET_SPICE, "http://127.0.0.1:41234")
        lignes = vv.splitlines()
        self.assertEqual("[virt-viewer]", lignes[0])
        self.assertIn("proxy=http://127.0.0.1:41234", lignes)
        self.assertNotIn("pve-essai.invalid:3128", vv)
        self.assertIn("tls-port=61000", lignes)
        self.assertIn("delete-this-file=1", lignes)
        self.assertIn(
            "ca=-----BEGIN CERTIFICATE-----\\nMIIBinvente\\n-----END"
            " CERTIFICATE-----\\n",
            lignes,
        )
        # Lu comme le lit virt-viewer (GKeyFile) : une section, des clés.
        ini = configparser.ConfigParser(interpolation=None)
        ini.optionxform = str
        ini.read_string(vv)
        self.assertEqual("faux-billet", ini["virt-viewer"]["password"])

    def test_the_vv_file_cannot_gain_lines(self):
        """Une fin de ligne dans une valeur ou une clé hors forme
        ajouterait une ligne au fichier : la valeur s'échappe, la clé
        part."""
        vv = pve.spice_vv_text(
            {
                "host": "h",
                "password": "a\nproxy=http://ailleurs.invalid",
                "x\ny": "1",
                "fullscreen": True,
            }
        )
        self.assertEqual(
            [
                "[virt-viewer]",
                "host=h",
                "password=a\\nproxy=http://ailleurs.invalid",
                "fullscreen=1",
            ],
            vv.splitlines(),
        )

    def test_the_tunnel_follows_the_ssh_path(self):
        hote = {"target": "root@pve.invalid", "jump": "rebond", "port": "2222"}
        argv = pve.spice_tunnel_argv(hote, 41234)
        self.assertEqual("ssh", argv[0])
        self.assertEqual(["-f", "-o", "ExitOnForwardFailure=yes"], argv[1:4])
        self.assertEqual("127.0.0.1:41234:localhost:3128", argv[5])
        self.assertEqual(argv[6:], pve.ssh_argv(hote, "sleep 60")[1:])
        self.assertEqual("http://127.0.0.1:41234", pve.spice_tunnel_proxy(41234))

    def test_remote_viewer_redirects_the_decks(self):
        from script.todo import qemu_usb as qu

        argv = pve.remote_viewer_argv("/tmp/essai.vv")
        filtre = qu.usbredir_filter()
        self.assertEqual(
            [
                "remote-viewer",
                f"--spice-usbredir-auto-redirect-filter={filtre}",
                f"--spice-usbredir-redirect-on-connect={filtre}",
                "/tmp/essai.vv",
            ],
            argv,
        )
        self.assertEqual(
            ["remote-viewer", "/tmp/essai.vv"],
            pve.remote_viewer_argv("/tmp/essai.vv", auto_vendors=()),
        )


class TestLeMenu(unittest.TestCase):
    def test_proxmox_sits_right_under_qemu_in_the_deploy_menu(self):
        src = open("script/todo/todo.py", encoding="utf-8").read()
        i_qemu = src.index('"QEMU/KVM - Deploy an Ubuntu VM (libvirt)"')
        i_pve = src.index('"Proxmox VE - Deploy a VM on a remote host"')
        i_ntfy = src.index('"Deploy - Install NTFY notification server"')
        self.assertLess(i_qemu, i_pve)
        self.assertLess(i_pve, i_ntfy)

    def test_the_dispatch_follows_the_list(self):
        src = open("script/todo/todo.py", encoding="utf-8").read()
        self.assertIn(
            'elif status == "7":\n                self.prompt_execute_proxmox()',
            src,
        )
        self.assertIn(
            'elif status == "8":\n                self._deploy_ntfy_server()',
            src,
        )

    def test_every_qemu_entry_has_its_proxmox_counterpart(self):
        """L'équivalent des dix-sept commandes, plus le choix de l'hôte.

        Le menu vit dans son propre fichier depuis le refactor : la cohérence
        numéro/dispatch, elle, est vérifiée par le socle commun de
        test_todo_menu.py, qui sert les deux menus.
        """
        src = open("script/todo/proxmox_menu.py", encoding="utf-8").read()
        debut = src.index("    def prompt_execute_proxmox(self):")
        bloc = src[debut : src.index("    def _pve_fetch_image(self):")]
        for n in range(1, 20):
            self.assertIn(f'elif status == "{n}":', bloc, f"entrée {n}")

    def test_the_script_is_valid_python(self):
        res = subprocess.run(
            [
                sys.executable,
                "-c",
                "import ast;ast.parse(open('script/proxmox/proxmox_deploy.py',encoding='utf-8').read())",
            ],
            capture_output=True,
            text=True,
        )
        self.assertEqual(0, res.returncode, res.stderr)


class TestLaTableNat(unittest.TestCase):
    """« Table does not exist » : six lignes d'iptables et « code de retour 1 »,
    après avoir déjà écrit la strophe dans /etc/network/interfaces.

    Rien dans ce bruit ne dit qu'il faut redémarrer. Et le cas n'a rien
    d'exotique : notre propre install_proxmox.sh pose le noyau Proxmox sans
    redémarrer — lancé par ssh, un reboot couperait la session. Une Proxmox
    imbriquée fraîchement installée est donc TOUJOURS sur le noyau cloud de
    Debian, qui est dépouillé de tout netfilter.

    On demande donc à la table NAT elle-même, et non au NOM du noyau : « -pve »
    est un indice, pas une preuve."""

    def _sortie(self, kernel, nat, pve_kernel=""):
        return (
            f"{kernel}\n---ERPLIBRE-NAT---\n"
            f"{'NAT-OK' if nat else 'NAT-KO'}\n"
            f"---ERPLIBRE-PVE-KERNEL---\n{pve_kernel}\n"
        )

    def test_a_working_host(self):
        lu = pve.parse_nat_check(self._sortie("7.0.14-14-pve", True, "7.0.14-14-pve"))
        self.assertTrue(lu["nat"])
        self.assertEqual(lu["kernel"], "7.0.14-14-pve")

    def test_the_cloud_kernel_waiting_for_a_reboot(self):
        # Le noyau Proxmox est POSÉ, pas amorcé : l'hôte attend un redémarrage.
        lu = pve.parse_nat_check(
            self._sortie("6.12.101+deb13-cloud-amd64", False, "7.0.14-14-pve")
        )
        self.assertFalse(lu["nat"])
        self.assertEqual(lu["pve_kernel"], "7.0.14-14-pve")

    def test_an_unfinished_install_has_no_pve_kernel(self):
        lu = pve.parse_nat_check(self._sortie("6.12.101+deb13-cloud-amd64", False))
        self.assertFalse(lu["nat"])
        self.assertEqual(lu["pve_kernel"], "")

    def test_ssh_noise_does_not_become_a_kernel(self):
        brut = (
            "Warning: Permanently added 'x' (ED25519) to the list of known"
            " hosts.\n" + self._sortie("7.0.14-14-pve", True, "7.0.14-14-pve")
        )
        self.assertEqual(pve.parse_nat_check(brut)["kernel"], "7.0.14-14-pve")

    def test_the_probe_asks_the_table_not_the_name(self):
        self.assertIn("iptables -t nat", pve.NAT_CHECK_CMD)
        self.assertIn("uname -r", pve.NAT_CHECK_CMD)


class TestLeReseauDuPontInterne(unittest.TestCase):
    """Le pont interne ne prend pas INTERNAL_CIDR à l'aveugle.

    Un Proxmox dans un Proxmox hérite du réseau interne de son parent :
    l'adresse de INTERNAL_CIDR y est celle de sa PASSERELLE. La poser sur son
    propre pont, c'est prendre l'adresse de sa passerelle et rendre tout le
    /24 local — la machine s'isole au milieu de la commande qui la configure :
    « ifup » ne rend jamais la main, et la VM ne répond plus ni en ssh ni en
    ping."""

    IMBRIQUE = (
        "2: eth0    inet 10.10.10.152/24 brd 10.10.10.255 scope global eth0\n"
        "default via 10.10.10.1 dev eth0 onlink\n"
        "10.10.10.0/24 dev eth0 proto kernel scope link src 10.10.10.152\n"
    )

    def test_a_nested_host_gets_another_subnet(self):
        self.assertNotEqual(pve.pick_internal_cidr(self.IMBRIQUE), "10.10.10.1/24")
        self.assertEqual(pve.pick_internal_cidr(self.IMBRIQUE), "10.10.20.1/24")

    def test_a_fresh_host_keeps_the_usual_one(self):
        vierge = "1: lo    inet 127.0.0.1/8 scope host lo\n"
        self.assertEqual(pve.pick_internal_cidr(vierge), "10.10.10.1/24")

    def test_a_route_alone_is_enough_to_collide(self):
        # Une route sans adresse locale suffit : c'est le cas exact de la
        # route par défaut « via » la passerelle du parent.
        seule = "default via 10.10.10.1 dev eth0\n"
        self.assertNotEqual(pve.pick_internal_cidr(seule), "10.10.10.1/24")

    def test_a_supernet_rules_out_everything_under_it(self):
        # « 10.0.0.0/8 » couvre tous les candidats en 10.x. Un test sur les
        # trois premiers octets l'aurait raté.
        choisi = pve.pick_internal_cidr("10.0.0.0/8 dev x\n")
        self.assertFalse(choisi.startswith("10."), choisi)

    def test_when_nothing_is_free_it_says_so(self):
        tout = "\n".join(c.replace("1/24", "0/24") for c in pve.INTERNAL_CANDIDATES)
        self.assertEqual(pve.pick_internal_cidr(tout), "")

    def test_the_chosen_subnet_reaches_every_command(self):
        cmds = pve.bridge_setup_cmds(cidr="10.10.20.1/24", uplink="eth0")
        texte = "\n".join(cmds)
        self.assertIn("address 10.10.20.1/24", texte)
        self.assertIn("10.10.20.0/24", texte)
        self.assertNotIn("10.10.10.", texte)


class TestLeRepliQuiNeCoupePasLaLigne(unittest.TestCase):
    """« ifreload -a » en repli rechargeait TOUTES les interfaces.

    Y compris celle qui porte la session ssh — et sur une image cloud
    l'interface principale est décrite ailleurs (interfaces.d, netplan), donc
    ifupdown2 la descend sans la remonter. Le repli monte donc le pont à la
    main, sans toucher à rien d'autre."""

    def test_ifreload_is_gone(self):
        texte = "\n".join(pve.bridge_setup_cmds(uplink="eth0"))
        self.assertNotIn("ifreload", texte)

    def test_the_fallback_builds_the_bridge_itself(self):
        derniere = pve.bridge_setup_cmds(cidr="10.10.20.1/24", uplink="eth0")[-1]
        self.assertIn("ifup vmbr0 ||", derniere)
        self.assertIn(
            f"ip link add vmbr0 address {pve.mac_du_pont('vmbr0')} type bridge",
            derniere,
        )
        self.assertIn("ip addr add 10.10.20.1/24 dev vmbr0", derniere)
        self.assertIn("ip link set vmbr0 up", derniere)

    def test_the_masquerade_rule_is_idempotent(self):
        # « -C » avant « -A » : rejouée, la commande n'empile pas les règles.
        derniere = pve.bridge_setup_cmds(uplink="eth0")[-1]
        self.assertIn("iptables -t nat -C POSTROUTING", derniere)
        self.assertLess(derniere.index("-t nat -C"), derniere.index("-t nat -A"))

    def test_the_fallback_is_valid_shell(self):
        """Exécuté pour de vrai, ip/iptables/ifup bouchonnés.

        Un repli qu'on ne sait pas exécuter s'ouvre le jour où il casse — et
        celui-là tourne sur une machine qu'on ne peut plus joindre s'il rate.
        """
        import subprocess

        derniere = pve.bridge_setup_cmds(cidr="10.10.20.1/24", uplink="eth0")[-1]
        res = subprocess.run(
            ["bash", "-c", BOUCHONS_IP + "ifup() { return 1; }\n" + derniere],
            capture_output=True,
            text=True,
            timeout=30,
        )
        self.assertEqual(res.stderr, "", res.stderr)
        self.assertEqual(0, res.returncode)


# UN `ip` À ÉTAT : l'interface est absente, puis créée éteinte, puis montée,
# selon ce que la commande lui demande. `ip -o link show` imprime les drapeaux
# comme le vrai ; c'est eux que le constat lit.
BOUCHONS_IP = (
    "etat=absent\n"
    "ip() {\n"
    '  case "$*" in\n'
    '    "link show "*) [ "$etat" != absent ] ;;\n'
    '    "-o link show "*) [ "$etat" = absent ] && return 1;'
    ' [ "$etat" = up ] && f=BROADCAST,UP,LOWER_UP || f=BROADCAST;'
    ' echo "7: x: <$f> mtu 1500" ;;\n'
    '    "link add "*) etat=eteinte ;;\n'
    '    "link set "*" up") [ "$ip_refuse_up" = 1 ] && return 2; etat=up ;;\n'
    "    *) return 0 ;;\n"
    "  esac\n"
    "}\n"
    "iptables() { return 1; }\n"
    "mkdir() { :; }\n"
)


class TestLeMontageSeConstate(unittest.TestCase):
    """ifup rend 0 en laissant une interface de VLAN ÉTEINTE quand son pont
    n'a plus d'adresse MAC : sans constat, la passerelle d'une flotte est
    dite posée et la flotte reste injoignable sans que rien ne nomme
    l'interface."""

    def joue(self, derniere, avant):
        import subprocess

        return subprocess.run(
            ["bash", "-c", BOUCHONS_IP + avant + derniere],
            capture_output=True,
            text=True,
            timeout=30,
        )

    def lignes(self):
        return {
            "pont": pve.bridge_setup_cmds(cidr="10.10.20.1/24")[-1],
            "vlan": pve.svi_setup_cmds("vmbr9", 140, "198.51.100.1/24")[-1],
        }

    def test_an_ifup_that_leaves_it_down_fails_and_names_it(self):
        """Le défaut d'origine : ifup rend 0, l'interface reste éteinte."""
        for sorte, derniere in self.lignes().items():
            with self.subTest(sorte=sorte):
                vu = self.joue(
                    derniere, "etat=eteinte\nifup() { return 0; }\n"
                )
                self.assertNotEqual(0, vu.returncode)
                self.assertIn("pas montée", vu.stderr)

    def test_an_interface_that_came_up_passes(self):
        """Contrôle positif : un constat qui refuse tout passerait l'épreuve
        ci-dessus."""
        for sorte, derniere in self.lignes().items():
            with self.subTest(sorte=sorte):
                vu = self.joue(derniere, "etat=up\nifup() { return 0; }\n")
                self.assertEqual(0, vu.returncode, vu.stderr)

    def test_a_fallback_the_kernel_refuses_to_raise_fails_too(self):
        """Le repli manuel est jugé de la même façon : « ip link set up »
        refusé — ce que fait le noyau sur une MAC nulle — ne passe pas."""
        vu = self.joue(
            self.lignes()["vlan"],
            "ip_refuse_up=1\nifup() { return 1; }\n",
        )
        self.assertNotEqual(0, vu.returncode)


class TestLaMacDuPontInterne(unittest.TestCase):
    """Un pont sans port physique prend la MAC de ses VM ; la dernière partie,
    la sienne tombe à zéro, et ses interfaces de VLAN ne montent plus."""

    def test_the_stanza_declares_it(self):
        texte = "\n".join(pve.bridge_setup_cmds(nom="vmbr9", vlan_aware=True))
        self.assertIn(f"hwaddress {pve.mac_du_pont('vmbr9')}", texte)

    def test_it_is_locally_administered_and_unicast(self):
        premier = int(pve.mac_du_pont("vmbr9").split(":")[0], 16)
        self.assertTrue(premier & 0x02)
        self.assertFalse(premier & 0x01)

    def test_it_is_the_same_at_every_pose_and_differs_per_bridge(self):
        self.assertEqual(pve.mac_du_pont("vmbr9"), pve.mac_du_pont("vmbr9"))
        self.assertNotEqual(pve.mac_du_pont("vmbr9"), pve.mac_du_pont("vmbr8"))

    def test_it_has_the_form_ifupdown2_takes(self):
        self.assertRegex(
            pve.mac_du_pont("vmbr9"), r"^([0-9a-f]{2}:){5}[0-9a-f]{2}$"
        )


class TestPourquoiAucunStockage(unittest.TestCase):
    """« Il manque le stockage » est un symptôme, pas une cause.

    « pvesm » ne parle qu'à travers /etc/pve, monté par pmxcfs. pmxcfs à
    terre, la commande répond « Connection refused », la liste est vide, et
    l'écran s'arrête sur le symptôme — le défaut est trois étages plus bas.

    Sur un Proxmox imbriqué, le nom d'hôte peut ne résoudre que vers
    127.0.1.1, parce que cloud-init réécrit /etc/hosts à CHAQUE démarrage : le
    redémarrage automatique défait la correction que l'installation vient de
    poser."""

    def _sortie(self, actif, monte, adresses):
        return (
            f"{'active' if actif else 'inactive'}\n"
            "---ERPLIBRE-PVE-FS---\n"
            f"{'MONTE' if monte else 'ABSENT'}\n"
            "---ERPLIBRE-HOSTNAME-IP---\n"
            f"{' '.join(adresses)}\n"
        )

    def test_a_healthy_host(self):
        lu = pve.parse_cluster_check(self._sortie(True, True, ["10.10.10.152"]))
        self.assertTrue(lu["monte"])
        self.assertEqual(lu["routables"], ["10.10.10.152"])

    def test_a_probe_that_did_not_answer_says_so(self):
        """« La sonde n'a pas répondu » n'est PAS « rien n'est monté ».

        Un dépassement de délai — hostname bloqué sur un DNS injoignable —
        rend les mêmes vides. Les lire comme un constat fait affirmer « le nom
        ne résout que vers ? » sans rien avoir mesuré, et envoie réécrire
        /etc/hosts sur une machine peut-être saine."""
        self.assertFalse(pve.parse_cluster_check("timeout")["lu"])
        self.assertFalse(pve.parse_cluster_check("")["lu"])
        self.assertTrue(
            pve.parse_cluster_check(self._sortie(True, True, ["10.0.0.1"]))["lu"]
        )

    def test_a_link_local_address_is_not_routable(self):
        """« hostname --ip-address » peut ne rendre QUE des fe80::.

        Un test réduit à « ne commence pas par 127. » les prend pour
        routables, et une APIPA en 169.254 aussi. pmxcfs n'a alors rien
        d'utilisable, mais le diagnostic conclut l'inverse — et renvoie vers
        journalctl au lieu de /etc/hosts."""
        for adresses in (
            ["fe80::ff:feab:cd02", "fe80::ff:feab:cd03"],
            ["169.254.3.4"],
            ["127.0.1.1"],
        ):
            with self.subTest(adresses=adresses):
                lu = pve.parse_cluster_check(self._sortie(False, False, adresses))
                self.assertEqual(lu["routables"], [])
                self.assertEqual(lu["adresses"], adresses)

    def test_a_real_address_among_link_locals_still_counts(self):
        lu = pve.parse_cluster_check(
            self._sortie(True, True, ["10.10.10.152", "fe80::1"])
        )
        self.assertEqual(lu["routables"], ["10.10.10.152"])

    def test_the_loopback_only_case(self):
        lu = pve.parse_cluster_check(self._sortie(False, False, ["127.0.1.1"]))
        self.assertFalse(lu["monte"])
        self.assertEqual(lu["routables"], [])
        self.assertEqual(lu["adresses"], ["127.0.1.1"])

    def test_the_probe_does_not_ask_for_storage_cfg(self):
        """storage.cfg N'EXISTE PAS sur une installation neuve.

        Proxmox se contente alors de ses stockages par défaut, et « local »
        répond parfaitement alors que /etc/pve est monté sans ce fichier. Le
        tester reviendrait à déclarer /etc/pve absent sur un hôte sain."""
        self.assertNotIn("storage.cfg", pve.CLUSTER_CHECK_CMD)
        self.assertIn("/etc/pve/.version", pve.CLUSTER_CHECK_CMD)

    def test_inactive_is_not_read_as_active(self):
        # « inactive » contient « active » : la naïveté coûterait un
        # diagnostic inversé.
        lu = pve.parse_cluster_check(self._sortie(False, False, []))
        self.assertFalse(lu["actif"])


class TestLInstalleurRendPmxcfsAuMonde(unittest.TestCase):
    """Deux gestes sans lesquels l'installation laisse un hôte inutilisable."""

    @classmethod
    def setUpClass(cls):
        from pathlib import Path as P

        cls.src = P("script/proxmox/install_proxmox.sh").read_text(encoding="utf-8")

    def test_cloud_init_stops_rewriting_etc_hosts(self):
        # Sans ce gel, tout ce que fait fix_hosts est ANNULÉ au prochain
        # démarrage — celui que nous déclenchons nous-mêmes désormais.
        self.assertIn("manage_etc_hosts: false", self.src)
        self.assertIn("/etc/cloud/cloud.cfg.d", self.src)
        self.assertIn("freeze_cloud_hosts", self.src)

    def test_every_failed_pve_service_is_revived(self):
        """systemd marque l'unité « failed » après cinq essais rapprochés et
        n'y revient jamais seul : corriger /etc/hosts ne suffit pas.

        Tant que le fichier est faux, ils échouent TOUS — pvestatd journalise
        « ipcc_send_rec failed: Connection refused », c'est-à-dire pve-cluster
        absent. Relancer le seul pve-cluster laisse pvestatd mort, donc un hôte
        qui ne nomme même pas ses VM."""
        self.assertIn("reset-failed", self.src)
        for unite in ("pve-cluster", "pvestatd", "pvedaemon", "pveproxy"):
            self.assertIn(unite, self.src, unite)

    def test_pve_cluster_comes_first(self):
        # Il monte /etc/pve, dont les autres dépendent.
        import re

        m = re.search(r'PVE_SERVICES="([^"]+)"', self.src)
        self.assertIsNotNone(m)
        self.assertEqual(m.group(1).split()[0], "pve-cluster")

    def test_the_firewall_is_never_started_from_outside(self):
        """pve-firewall n'est jamais démarré par ce script.

        La configuration de pve-firewall vit dans
        /var/lib/pve-cluster/config.db : elle est donc INVISIBLE tant que
        /etc/pve n'est pas monté — c'est-à-dire exactement dans l'état qu'on
        répare. Le démarrer, c'est appliquer des règles qu'on ne peut pas lire
        sur la seule voie d'accès à la machine ; ce script tourne au bout d'un
        ssh, et une VM imbriquée n'a pas d'autre porte.

        Il n'est pas nécessaire au but : le stockage et le suivi demandent
        pve-cluster et pvestatd, l'interface web pveproxy."""
        import re

        m = re.search(r'PVE_SERVICES="([^"]+)"', self.src)
        self.assertIsNotNone(m)
        self.assertNotIn("pve-firewall", m.group(1).split())

    def test_the_freeze_is_guarded_on_content(self):
        """« printf … > fichier » TRONQUE avant d'écrire.

        Une coupure au mauvais moment laisse zéro octet, et une garde à
        l'EXISTENCE annonce « déjà gelé » pour toujours : cloud-init continue
        de remettre 127.0.1.1 à chaque démarrage et le défaut redevient
        invisible."""
        bloc = self.src[self.src.index("freeze_cloud_hosts() {") :]
        bloc = bloc[: bloc.index("\nfix_hosts()")]
        self.assertIn("manage_etc_hosts:[[:space:]]*false", bloc)
        self.assertNotIn('[ -f "${fichier}" ]', bloc)

    def test_the_first_apt_survives_the_boot_time_lock(self):
        """Juste après le premier ssh d'une image cloud, apt peut répondre :

            E: Could not get lock /var/lib/apt/lists/lock.
               It is held by process 1026 (apt-get)

        Ce n'est pas cloud-init — « status --wait » a déjà rendu la main.
        C'est apt-daily, qui se déclenche au démarrage. Et le verrou des
        LISTES n'est pas couvert par « DPkg::Lock::Timeout », qui ne vaut que
        pour celui de dpkg."""
        self.assertIn("prepare_apt", self.src)
        bloc = self.src[self.src.index("prepare_apt() {") :]
        bloc = bloc[: bloc.index("\ninstall_pve()")]
        self.assertIn("apt-daily", bloc)
        # Arrêter le minuteur n'interrompt pas l'apt-get déjà en vol : il faut
        # RÉESSAYER, pas seulement stopper.
        self.assertIn("for i in", bloc)
        self.assertIn("nouvel essai", bloc)

    def test_the_retry_loop_really_retries(self):
        """Exécutée, apt_get bouchonné : elle doit insister puis rendre 0."""
        import re
        import subprocess

        fonction = re.search(r"^prepare_apt\(\) \{.*?^\}", self.src, re.M | re.S)
        self.assertIsNotNone(fonction)
        shell = (
            "say() { :; }; die() { exit 9; }; run() { :; }; sudo() { :; }; "
            "sleep() { :; }; N=0; "
            "apt_get() { N=$((N+1)); [ $N -ge 3 ] && return 0 || return 100; };"
            + fonction.group(0)
            + '\nprepare_apt && echo "ESSAIS $N"'
        )
        res = subprocess.run(
            ["bash", "-c", shell], capture_output=True, text=True, timeout=60
        )
        self.assertEqual(res.returncode, 0, res.stderr)
        self.assertIn("ESSAIS 3", res.stdout)

    def test_the_retry_loop_gives_up_loudly(self):
        # Une boucle qui abandonne en silence laisserait « apt update » échoué
        # passer pour un succès.
        import re
        import subprocess

        fonction = re.search(r"^prepare_apt\(\) \{.*?^\}", self.src, re.M | re.S)
        shell = (
            "say() { :; }; die() { echo ABANDON; exit 9; }; run() { :; }; "
            "sudo() { :; }; sleep() { :; }; apt_get() { return 100; };"
            + fonction.group(0)
            + "\nprepare_apt"
        )
        res = subprocess.run(
            ["bash", "-c", shell], capture_output=True, text=True, timeout=60
        )
        self.assertEqual(res.returncode, 9)
        self.assertIn("ABANDON", res.stdout)

    def test_the_mount_is_verified_not_assumed(self):
        self.assertIn("/etc/pve/.version", self.src)

    def test_the_script_is_valid_shell(self):
        import subprocess

        res = subprocess.run(
            ["bash", "-n", "script/proxmox/install_proxmox.sh"],
            capture_output=True,
            text=True,
        )
        self.assertEqual(res.returncode, 0, res.stderr)


class TestReparerEtcHosts(unittest.TestCase):
    """La réécriture de /etc/hosts, EXÉCUTÉE sur de faux fichiers.

    Trois hôtes de suite sont tombés sur la même panne, et le conseil
    « rejouer install_proxmox.sh » ne pouvait pas la corriger : la VM clone le
    dépôt distant, donc sa copie du script est celle qui ne corrige rien.
    L'outil répare donc lui-même — et une réécriture de /etc/hosts sur une
    machine qu'on ne joint que par ssh doit être ÉPROUVÉE, pas relue.

    Aucun bouchon de vérification ici : la commande relit elle-même ce qu'elle
    a écrit. La première version s'en remettait à « getent hosts $short », qui
    réussit via mDNS même quand rien n'a été écrit — et les tests bouchonnaient
    getent à « return 0 », donc ils mesuraient le bouchon."""

    def _joue(self, contenu, court="pve", passages=3, ecrivable=True):
        """Rejoue la commande RÉELLE `passages` fois sur un faux /etc/hosts."""
        import os
        import shutil
        import subprocess
        import tempfile

        d = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, d)
        hosts = os.path.join(d, "hosts")
        with open(hosts, "w", encoding="utf-8") as fh:
            fh.write(contenu)
        cmd = pve.hosts_repair_cmd("10.10.10.150").replace("/etc/hosts", hosts)
        if not ecrivable:
            os.chmod(d, 0o500)
        verdicts = []
        try:
            for _ in range(passages):
                res = subprocess.run(
                    ["sh", "-c", f"hostname() {{ echo {court}; }}; " + cmd],
                    capture_output=True,
                    text=True,
                )
                verdicts.append(res.stdout.strip())
        finally:
            os.chmod(d, 0o700)
        with open(hosts, encoding="utf-8") as fh:
            brut = fh.read()
        restes = [f for f in os.listdir(d) if f != "hosts"]
        return {
            "lignes": [ligne for ligne in brut.splitlines() if ligne.strip()],
            "verdicts": verdicts,
            "brut": brut,
            "restes": restes,
        }

    def test_the_cloud_init_line_is_replaced(self):
        vu = self._joue("127.0.1.1 pve pve\n127.0.0.1 localhost\n")
        self.assertEqual(vu["verdicts"], ["HOSTS-OK"] * 3)
        self.assertIn("10.10.10.150\tpve pve\t# erplibre-hosts", vu["lignes"])
        self.assertFalse(
            [ligne for ligne in vu["lignes"] if ligne.startswith("127.0.1.1")]
        )

    def test_a_refused_write_leaves_the_file_ALONE(self):
        """Une écriture refusée laisse le fichier intact, quelle qu'en soit la
        cause : /etc en lecture seule, fichier immuable, quota atteint.

        « sed -i » puis « printf >> » feraient DEUX écritures. Sed refusé et
        ajout réussi, la ligne 127.0.1.1 survivrait EN PREMIER et notre ligne
        s'ajouterait une fois par tentative. Sed réussi et ajout refusé,
        l'hôte perdrait l'entrée de son nom — et sur une machine qu'on ne
        joint que par ssh, chaque sudo attend ensuite le résolveur.

        Une seule écriture, la dernière, et elle est vérifiée avant."""
        vu = self._joue("127.0.1.1 pve.lan pve\n127.0.0.1 localhost\n", ecrivable=False)
        self.assertEqual(vu["verdicts"], ["HOSTS-KO"] * 3)
        self.assertEqual(vu["lignes"], ["127.0.1.1 pve.lan pve", "127.0.0.1 localhost"])
        self.assertEqual(vu["restes"], [], "aucun temporaire ne doit rester")

    def test_a_file_without_a_final_newline(self):
        """cloud-init « write_files » n'en met pas.

        sed PRÉSERVE l'absence, et notre ligne se collerait au nom
        « autre-machine » de la précédente : le nom du nœud résoudrait alors
        vers l'adresse d'une AUTRE machine. awk émet un saut de ligne par
        enregistrement, donc il normalise."""
        vu = self._joue("127.0.0.1 localhost\n127.0.1.1 pve\n192.0.2.9 autre-machine")
        self.assertEqual(vu["verdicts"], ["HOSTS-OK"] * 3)
        self.assertIn("192.0.2.9 autre-machine", vu["lignes"])
        self.assertIn("10.10.10.150\tpve\t# erplibre-hosts", vu["lignes"])
        self.assertTrue(vu["brut"].endswith("\n"))

    def test_a_real_fqdn_survives_every_pass(self):
        """Un vrai FQDN tient à chaque passage, pas seulement au premier.

        Rejouée, la commande ne trouve plus de ligne 127.0.1.1 — c'est elle
        qui l'a retirée. Retomber alors sur « <court>.local » remplacerait un
        vrai FQDN par un nom réservé au mDNS, au deuxième passage, par la
        réparation elle-même."""
        vu = self._joue("127.0.1.1\tpve.lan.example.com pve\n127.0.0.1 localhost\n")
        self.assertIn(
            "10.10.10.150\tpve.lan.example.com pve\t# erplibre-hosts",
            vu["lignes"],
        )
        self.assertNotIn("pve.local", " ".join(vu["lignes"]))

    def test_nothing_accumulates(self):
        # En DHCP l'adresse change : sans marqueur, une ligne s'ajoute à
        # chaque passage sans que la précédente soit retirée.
        for contenu in (
            "127.0.1.1 pve pve\n",
            "10.0.0.9\tpve.lan.example.com pve\t# erplibre-hosts\n",
        ):
            with self.subTest(depart=contenu.strip()):
                vu = self._joue(contenu, passages=4)
                marquees = [
                    ligne for ligne in vu["lignes"] if "erplibre-hosts" in ligne
                ]
                self.assertEqual(len(marquees), 1, vu["lignes"])

    def test_tabs_everywhere_do_not_duplicate_the_short_name(self):
        """L'installeur Debian écrit /etc/hosts avec des TABULATIONS.

        Le test du nom court cherchait des ESPACES : « pve.example.com\tpve »
        ne contenait pas « pve » entouré d'espaces, et le rejeu écrivait
        « pve.example.com pve pve »."""
        vu = self._joue("127.0.0.1\tlocalhost\n127.0.1.1\tpve.example.com\tpve\n")
        self.assertIn(
            "10.10.10.150\tpve.example.com pve\t# erplibre-hosts",
            vu["lignes"],
        )

    def test_a_trailing_comment_is_stripped(self):
        vu = self._joue("127.0.1.1 pve # posé à la main\n")
        self.assertEqual(vu["lignes"], ["10.10.10.150\tpve\t# erplibre-hosts"])

    def test_the_short_name_is_always_there(self):
        # C'est lui que pmxcfs résout : une ligne sans lui ne sert à rien.
        vu = self._joue("127.0.1.1 autre-nom\n", court="pve")
        self.assertIn("pve", vu["lignes"][0].split())

    def test_an_unusable_address_produces_no_command(self):
        for mauvaise in (
            "",
            "127.0.0.1",
            "fe80::1",
            "169.254.3.4",
            "pas-une-ip",
        ):
            with self.subTest(ip=mauvaise):
                self.assertEqual(pve.hosts_repair_cmd(mauvaise), "")

    def test_no_sudo_in_the_body(self):
        """wrap_privilege porte le privilège, pas le corps.

        Sur un hôte root@ il n'enrobe rien — et un Proxmox installé par l'ISO
        n'a pas forcément le paquet sudo : « sh: 1: sudo: not found », code
        127, au milieu d'une réécriture de /etc/hosts."""
        for cmd in (
            pve.hosts_repair_cmd("10.0.0.1"),
            pve.cloud_hosts_freeze_cmd(),
            pve.mount_wait_cmd(),
        ) + tuple(pve.pve_unit_cmd(u) for u in pve.PVE_UNITS):
            with self.subTest(cmd=cmd[:40]):
                self.assertNotIn("sudo", cmd)


class TestGelerCloudInit(unittest.TestCase):
    """Le gel EXÉCUTÉ, y compris sur le fichier tronqué à zéro octet."""

    def _joue(self, etat):
        import os
        import shutil
        import subprocess
        import tempfile

        racine = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, racine)
        dossier = os.path.join(racine, "cloud.cfg.d")
        fichier = os.path.join(dossier, "99-erplibre-hosts.cfg")
        if etat != "sans-cloud":
            os.makedirs(dossier)
            if etat == "vide":
                open(fichier, "w").close()
            elif etat == "gele":
                with open(fichier, "w", encoding="utf-8") as fh:
                    fh.write("manage_etc_hosts: false\n")
        cmd = (
            pve.cloud_hosts_freeze_cmd()
            .replace("/etc/cloud/cloud.cfg.d", dossier)
            .replace("/etc/cloud", racine if etat != "sans-cloud" else "/nexistepas")
        )
        res = subprocess.run(["sh", "-c", cmd], capture_output=True, text=True)
        contenu = ""
        if os.path.exists(fichier):
            with open(fichier, encoding="utf-8") as fh:
                contenu = fh.read()
        return res.stdout.strip(), contenu

    def test_a_fresh_host_gets_frozen(self):
        verdict, contenu = self._joue("neuf")
        self.assertEqual(verdict, "FREEZE-OK")
        self.assertIn("manage_etc_hosts: false", contenu)

    def test_an_empty_file_is_rewritten(self):
        """Un fichier vide n'est pas un gel : la garde porte sur le contenu.

        « printf … > » TRONQUE avant d'écrire : une coupure laisse zéro octet,
        et une garde à l'EXISTENCE annoncerait « déjà gelé » pour toujours.
        cloud-init continuerait de remettre 127.0.1.1 à chaque démarrage."""
        verdict, contenu = self._joue("vide")
        self.assertEqual(verdict, "FREEZE-OK")
        self.assertIn("manage_etc_hosts: false", contenu)

    def test_an_already_frozen_host_is_left_alone(self):
        verdict, _c = self._joue("gele")
        self.assertEqual(verdict, "FREEZE-DEJA")

    def test_a_host_without_cloud_init_says_so(self):
        verdict, _c = self._joue("sans-cloud")
        self.assertEqual(verdict, "FREEZE-SANS-OBJET")


class TestQuelleAdressePourLeNoeud(unittest.TestCase):
    """L'adresse écrite doit être celle par laquelle on JOINT l'hôte.

    Sur un Proxmox imbriqué, « hostname -I » rend aussi l'adresse du pont
    interne que notre propre code vient de créer. La poser ferait s'identifier
    le nœud par une adresse que personne ne joint."""

    def test_the_server_field_of_ssh_connection(self):
        self.assertEqual(
            pve.ssh_server_ip("10.10.10.1 33580 10.10.10.150 22"),
            "10.10.10.150",
        )

    def test_ssh_noise_does_not_shift_the_fields(self):
        brut = (
            "Warning: Permanently added 'x' (ED25519) to the list of known"
            " hosts.\n10.10.10.1 33580 10.10.10.150 22"
        )
        self.assertEqual(pve.ssh_server_ip(brut), "10.10.10.150")

    def test_an_empty_or_short_value_gives_nothing(self):
        for brut in ("", "10.0.0.1 22", "n'importe quoi"):
            with self.subTest(brut=brut):
                self.assertEqual(pve.ssh_server_ip(brut), "")

    def test_a_loopback_server_field_is_refused(self):
        # Un tunnel local peut faire de l'hôte « 127.0.0.1 » : l'écrire dans
        # /etc/hosts ne réglerait rien.
        self.assertEqual(pve.ssh_server_ip("127.0.0.1 5555 127.0.0.1 22"), "")


class TestRelancerLesUnites(unittest.TestCase):
    """Chaque unité à part, jamais fatale, et le journal quand ça échoue.

    Les bouchons ÉCHOUENT ici. Des bouchons qui ne font jamais rater un
    « start » n'atteignent jamais le journalctl bouchonné, et laissent tous
    les tests verts même sans « reset-failed » dans la commande."""

    def _joue(self, unite, etat, monte, existe=True, start_ok=True, **kw):
        import os
        import shutil
        import subprocess
        import tempfile

        d = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, d)
        temoin = os.path.join(d, "version")
        if monte:
            open(temoin, "w").close()
        bouchons = (
            "systemctl() { "
            '  case "$1" in '
            f"    list-unit-files) return {0 if existe else 1};; "
            f"    is-active) echo {etat};; "
            '    reset-failed) echo "RESET $2";; '
            f'    start|restart) echo "STARTED $1 $2"; '
            f"      return {0 if start_ok else 1};; "
            "  esac; }; "
            "journalctl() { echo LIGNE-DE-JOURNAL; }; "
        )
        cmd = pve.pve_unit_cmd(unite, **kw).replace("/etc/pve/.version", temoin)
        res = subprocess.run(
            ["sh", "-c", bouchons + cmd], capture_output=True, text=True
        )
        return res.returncode, res.stdout

    def test_an_absent_unit_is_skipped_not_fatal(self):
        code, out = self._joue("pveproxy", "failed", False, existe=False)
        self.assertEqual(code, 0)
        self.assertIn("SKIP pveproxy", out)

    def test_a_failed_unit_is_RESET_then_started(self):
        # Le reset débloque la limite de démarrage : sans lui, systemd refuse
        # le start sans même le tenter. Son absence doit faire ROUGIR le test.
        code, out = self._joue("pvestatd", "failed", False)
        self.assertEqual(code, 0)
        self.assertIn("RESET pvestatd", out)
        self.assertIn("STARTED start", out)
        self.assertLess(out.index("RESET"), out.index("STARTED"))

    def test_a_start_that_fails_names_the_unit_and_shows_the_journal(self):
        """La seule façon de dire la cause à quelqu'un dont l'unique accès à
        l'hôte est cet outil."""
        code, out = self._joue("pve-cluster", "failed", False, start_ok=False)
        self.assertEqual(code, 0, "jamais fatale")
        self.assertIn("KO pve-cluster", out)
        self.assertIn("LIGNE-DE-JOURNAL", out)

    def test_a_stale_mount_gets_a_restart_not_a_start(self):
        """« start » sur une unité ACTIVE est un no-op qui rend 0.

        pmxcfs tué par l'OOM killer laisse /etc/pve monté mais mort, l'unité
        pouvant rester « active » : la réparation ne convergeait jamais et ne
        nommait rien."""
        code, out = self._joue("pve-cluster", "active", False)
        self.assertEqual(code, 0)
        self.assertIn("STARTED restart", out)

    def test_an_active_unit_with_the_mount_is_left_alone(self):
        code, out = self._joue("pve-cluster", "active", True)
        self.assertEqual(code, 0)
        self.assertIn("DEJA pve-cluster", out)

    def test_the_dependents_are_restarted_when_the_mount_was_absent(self):
        """Leur état actif ne prouve rien sur leur lien à pmxcfs.

        pvestatd, pvedaemon et pveproxy tournaient pendant toute la panne, en
        échouant sur ipcc_send_rec. Les laisser après avoir remonté /etc/pve
        donnait une GUI qui répond « communication failure » juste après le ✓
        de la réparation."""
        for unite in ("pvestatd", "pvedaemon", "pveproxy"):
            with self.subTest(unite=unite):
                _c, out = self._joue(unite, "active", True, remonte=True)
                self.assertIn("STARTED restart", out)
                _c, sans = self._joue(unite, "active", True)
                self.assertIn(f"DEJA {unite}", sans)

    def test_the_firewall_is_not_in_the_list(self):
        # Sa configuration vit dans config.db, invisible tant que /etc/pve
        # n'est pas monté : on appliquerait des règles illisibles sur la seule
        # voie d'accès à la machine.
        self.assertNotIn("pve-firewall", pve.PVE_UNITS)

    def test_rrdcached_comes_before_pve_cluster(self):
        # pve-cluster le requiert : une limite atteinte sur rrdcached fait
        # échouer pve-cluster sur « dependency », et reset-failed sur
        # pve-cluster n'y change rien.
        units = list(pve.PVE_UNITS)
        self.assertLess(units.index("rrdcached"), units.index("pve-cluster"))


class TestConstaterLeMontage(unittest.TestCase):
    """Une seule observation ne prouve rien, et un silence n'est pas une
    absence."""

    def test_a_mount_that_holds(self):
        lu = pve.parse_mount_wait("MONTE\nNRESTARTS 0\n")
        self.assertEqual((lu["verdict"], lu["relances"]), ("MONTE", 0))

    def test_a_mount_that_flaps_is_not_a_success(self):
        # reset-failed vient d'effacer la limite de relance : un pmxcfs qui
        # battait repart pour une salve entière, et le ✓ serait suivi d'un
        # « pvesm ne répond plus » dix secondes après.
        lu = pve.parse_mount_wait("BATTEMENT\nNRESTARTS 4\n")
        self.assertEqual((lu["verdict"], lu["relances"]), ("BATTEMENT", 4))

    def test_silence_is_not_absence(self):
        # Conclure « /etc/pve n'est pas monté » d'une perte de contact envoie
        # chercher dans journalctl une panne qui n'existe pas.
        for brut in ("", "timeout", "ssh: connect to host … port 22"):
            with self.subTest(brut=brut):
                self.assertEqual(pve.parse_mount_wait(brut)["verdict"], "INCONNU")

    def test_the_wait_is_a_single_round_trip(self):
        cmd = pve.mount_wait_cmd()
        self.assertIn("while", cmd)
        self.assertIn("sleep", cmd)
        self.assertEqual(cmd.count("NRESTARTS"), 1)

    def _attends(self, present, disparait=False):
        """Exécute la commande RÉELLE, sentinelle créée puis retirée."""
        import os
        import shutil
        import subprocess
        import tempfile

        d = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, d)
        temoin = os.path.join(d, "version")
        if present:
            open(temoin, "w").close()
        cmd = pve.mount_wait_cmd(tours=2, repos=1).replace("/etc/pve/.version", temoin)
        if disparait:
            # Retiré PENDANT la pause de reconfirmation — la SECONDE, celle
            # qui suit « then ». La première est dans la boucle d'attente.
            cmd = cmd.replace("then sleep 1;", f"then rm -f {temoin}; sleep 1;", 1)
        res = subprocess.run(
            ["sh", "-c", "systemctl() { echo 3; }; " + cmd],
            capture_output=True,
            text=True,
        )
        return pve.parse_mount_wait(res.stdout)

    def test_a_mount_that_holds_is_measured(self):
        self.assertEqual(self._attends(True)["verdict"], "MONTE")

    def test_a_mount_that_disappears_is_a_flap(self):
        """La raison d'être de la reconfirmation.

        reset-failed vient d'effacer la limite de relance, donc un pmxcfs qui
        battait repart pour une salve entière : vu une fois, il peut mourir
        dix secondes après notre ✓."""
        self.assertEqual(self._attends(True, disparait=True)["verdict"], "BATTEMENT")

    def test_a_mount_that_never_comes_is_absent(self):
        self.assertEqual(self._attends(False)["verdict"], "ABSENT")


class TestLeReleveDesReseauxDeLHote(unittest.TestCase):
    """Le choix du réseau interne lit le CODE du relevé, pas sa seule sortie.

    Un relevé qui échoue ne contient aucun réseau, donc `parse_used_nets`
    n'en trouve aucun, donc « rien n'est pris », donc le PREMIER candidat
    est rendu — celui que l'hôte utilise peut-être déjà. Le poser sur le
    pont rend tout le /24 local : la passerelle devient injoignable et la
    machine s'isole au milieu de la commande qui la configure.

    Les deux échecs sont nommés SÉPARÉMENT. Ils mènent au même refus mais
    pas au même geste : libérer un réseau, ou chercher pourquoi la commande
    distante a cédé.
    """

    def menu(self, code, sortie):
        """Un TODO nu dont le relevé distant rend ce couple, et qui note la
        commande réellement partie."""
        todo = TODO.__new__(TODO)
        self.vu = {}
        self.addCleanup(setattr, pve, "run", pve.run)
        pve.run = lambda host, remote, timeout=120, entree=None: (
            self.vu.update(remote=remote) or (code, sortie)
        )
        return todo

    def test_a_survey_that_failed_yields_no_network_at_all(self):
        """Le défaut lui-même : sans lecture du code, le premier candidat
        sortait d'ici."""
        todo = self.menu(255, "timeout")
        cidr, raison = todo._pve_internal_cidr({"target": "c@h.example"})
        self.assertEqual("", cidr)
        self.assertIn(t("Could not read the networks this host uses."), raison)

    def test_a_full_host_says_the_other_thing(self):
        """Le même refus, une autre raison, un autre geste. Un préfixe plus
        large qu'un /24 écarte tous les candidats d'un coup."""
        pris = "\n".join(f"1: x inet {c}" for c in pve.INTERNAL_CANDIDATES)
        todo = self.menu(0, pris)
        cidr, raison = todo._pve_internal_cidr({"target": "c@h.example"})
        self.assertEqual("", cidr)
        self.assertEqual(
            t("No free subnet left for an internal bridge."), raison
        )

    def test_a_survey_that_succeeded_picks_a_free_one(self):
        """Contrôle positif : refuser toujours passerait les deux autres."""
        todo = self.menu(0, "1: lo inet 127.0.0.1/8")
        cidr, raison = todo._pve_internal_cidr({"target": "c@h.example"})
        self.assertEqual("", raison)
        self.assertTrue(cidr)

    def test_no_bridge_is_built_on_a_survey_that_failed(self):
        """Le refus doit atteindre le GESTE, pas seulement le relevé."""
        todo = self.menu(255, "timeout")
        todo._pve_uplink = lambda: ""
        # L'hôte est MÉMORISÉ, pas passé : le geste le relit lui-même.
        todo._pve_host = lambda ask=True: {"target": "c@h.example"}
        todo._pve_nat_reason = lambda host: ""
        pont, raison = todo._pve_make_internal_bridge()
        self.assertEqual("", pont)
        self.assertIn(t("Could not read the networks this host uses."), raison)
        # Le relevé est la SEULE commande partie : rien n'a été écrit sur
        # l'hôte.
        self.assertEqual(pve.USED_NETS_CMD, self.vu["remote"])


class TestLePontRefusePlutotQueDeBatir(unittest.TestCase):
    """UN CONSTRUCTEUR DE COMMANDES QUI NE PEUT PAS BÂTIR REFUSE. Ce chemin pose
    le réseau d'un hyperviseur : un nom vide y écrivait une strophe « auto » sans
    interface, que l'hôte recharge en silence, et un CIDR vide levait une erreur
    d'indice depuis un découpage fait avant qu'on sache s'il sert."""

    VALIDE = {"nom": "vmbr42", "cidr": "192.0.2.1/24"}

    def test_a_valid_pair_still_builds(self):
        """Le contrôle positif : sans lui, un constructeur qui refuse toujours
        passerait tous les refus ci-dessous."""
        self.assertNotEqual([], pve.bridge_setup_cmds(**self.VALIDE))

    def test_it_refuses_rather_than_raise(self):
        """LA PROPRIÉTÉ : aucune entrée ne fait LEVER. Une exception d'indice
        remplaçait le verdict d'un geste lancé sur un hyperviseur."""
        for change in (
            {"nom": ""},
            {"nom": "   "},
            {"cidr": ""},
            {"cidr": None},
            {"cidr": "pas-un-cidr"},
            {"cidr": "192.0.2.1"},
            {"cidr": "192.0.2.1/99"},
            {"cidr": "300.1.1.1/24"},
        ):
            with self.subTest(**change):
                self.assertEqual(
                    [], pve.bridge_setup_cmds(**{**self.VALIDE, **change})
                )

    def test_an_explicit_prefix_is_required(self):
        """Sans préfixe, la dérivation le suppose à /32 et la strophe sort avec
        une adresse sans masque, qu'« inet static » refuse."""
        self.assertEqual(
            [], pve.bridge_setup_cmds(nom="vmbr42", cidr="192.0.2.1")
        )

    def test_the_masqueraded_network_follows_the_prefix(self):
        """LE RÉSEAU EST DÉRIVÉ, non recomposé. Remplacer le dernier octet par
        zéro est juste en /24 et faux dès que le préfixe ne tombe pas sur un
        octet : en /25, une adresse de la moitié haute faisait masquer la
        moitié basse — donc les VM du pont ne sortaient pas."""
        for cidr, attendu in (
            ("10.10.10.1/24", "10.10.10.0/24"),
            ("10.10.10.130/25", "10.10.10.128/25"),
            ("10.10.10.1/25", "10.10.10.0/25"),
            ("10.10.0.1/16", "10.10.0.0/16"),
        ):
            with self.subTest(cidr=cidr):
                joint = "\n".join(
                    pve.bridge_setup_cmds(cidr=cidr, uplink="eth0")
                )
                self.assertIn(attendu, joint)

    def test_the_two_halves_of_a_slash_25_do_not_mix(self):
        """Le contrôle positif du précédent : sans lui, une dérivation qui
        rendrait toujours la moitié basse passerait pour la moitié haute."""
        basse = "\n".join(
            pve.bridge_setup_cmds(cidr="10.10.10.1/25", uplink="eth0")
        )
        self.assertNotIn("10.10.10.128/25", basse)


class TestLInterfaceRouteeDuneVlan(unittest.TestCase):
    """Un pont conscient des VLAN sépare les domaines de diffusion mais ne ROUTE
    rien : une VM dont la carte est étiquetée démarre dans un domaine où aucune
    adresse ne répond, sa passerelle reste muette, et elle ne joint que ses
    voisines de la même étiquette. La panne ressemble à un pare-feu."""

    def cmds(self, **change):
        champs = dict(pont="vmbr9", vlan=140, cidr="198.51.100.1/24")
        champs.update(change)
        return pve.svi_setup_cmds(**champs)

    def motif(self, cmds):
        pose = next(c for c in cmds if "grep -qE" in c)
        return re.search(r"grep -qE '([^']+)'", pose).group(1)

    def test_the_interface_is_named_after_bridge_and_vid(self):
        joint = "\n".join(self.cmds())
        self.assertIn("vmbr9.140", joint)

    def test_the_dot_of_the_name_is_escaped_in_the_pattern(self):
        """LA PROPRIÉTÉ : un point est un JOKER dans une expression régulière.
        Non échappé, le motif reconnaîtrait un nom voisin dont seul ce caractère
        diffère, et la strophe ne serait JAMAIS ajoutée."""
        motif = self.motif(self.cmds())
        self.assertIsNotNone(re.search(motif, "auto vmbr9.140", re.M))
        self.assertIsNone(re.search(motif, "auto vmbr9X140", re.M))

    def test_the_bridge_does_not_see_its_own_vlan_interface(self):
        """Sinon poser le pont après son SVI serait sauté, et le pont n'aurait
        jamais sa strophe."""
        motif = self.motif(pve.bridge_setup_cmds("vmbr9", "192.0.2.1/24"))
        self.assertIsNone(re.search(motif, "auto vmbr9.140", re.M))

    def test_the_parent_device_is_declared(self):
        """Déclaré plutôt que deviné du nom : un humain qui relit le fichier ne
        devrait pas avoir à le déduire."""
        self.assertIn("vlan-raw-device vmbr9", "\n".join(self.cmds()))

    def test_the_native_vlan_is_refused(self):
        """Le VID 1 est le VLAN natif, non étiqueté : lui poser une interface
        routée dédoublerait l'adresse que le pont porte déjà."""
        self.assertEqual([], self.cmds(vlan=1))

    def test_a_vid_outside_the_standard_is_refused(self):
        for vlan in (0, 1, 4095, 9999, -1, "x", None):
            with self.subTest(vlan=vlan):
                self.assertEqual([], self.cmds(vlan=vlan))

    def test_it_refuses_without_a_bridge_or_a_prefix(self):
        for change in (
            {"pont": ""},
            {"pont": "   "},
            {"cidr": "198.51.100.1"},
            {"cidr": ""},
            {"cidr": None},
            {"cidr": "pas-un-reseau/24"},
        ):
            with self.subTest(**change):
                self.assertEqual([], self.cmds(**change))

    def test_a_valid_set_does_build(self):
        """Le contrôle positif : sans lui, un constructeur qui refuse toujours
        passerait tous les refus ci-dessus."""
        self.assertNotEqual([], self.cmds())

    def test_the_masqueraded_network_is_that_of_the_zone(self):
        joint = "\n".join(self.cmds(uplink="eth0"))
        self.assertIn("198.51.100.0/24", joint)
        self.assertNotIn("198.51.100.1/24'", joint.split("POSTROUTING")[-1])

    def test_no_masquerading_without_an_uplink(self):
        """Le contrôle positif du précédent : sans montant, rien à masquer."""
        self.assertNotIn("MASQUERADE", "\n".join(self.cmds()))

    def test_the_manual_fallback_creates_a_vlan_not_a_bridge(self):
        """Le repli est CHIRURGICAL : monter l'interface à la main sans toucher
        à rien d'autre. Un `type bridge` y fabriquerait un second pont."""
        montee = self.cmds()[-1]
        self.assertIn("type vlan id 140", montee)
        self.assertNotIn("type bridge", montee)

    def test_it_shares_the_lock_lesson_with_the_bridge(self):
        """`mkdir -p /run/network` d'abord : ifupdown2 y pose son verrou, et
        quand le répertoire manque il annonce qu'une autre instance tourne — un
        message qui est un mensonge."""
        for cmds in (
            self.cmds(),
            pve.bridge_setup_cmds("vmbr9", "192.0.2.1/24"),
        ):
            with self.subTest(cmds=cmds[-1][:30]):
                self.assertIn("mkdir -p /run/network", cmds[-1])


class TestLeRetraitDuneInterfaceNEmporteQueLaSienne(unittest.TestCase):
    """Ce chemin réécrit la configuration réseau d'un hôte distant. L'interface
    voisine porte peut-être la session ssh : une suppression trop large la coupe,
    et l'on ne revient pas sur la machine pour réparer."""

    AVANT = (
        "# autogenerated\n"
        "auto lo\niface lo inet loopback\n\n"
        "iface enp1s0 inet manual\n\n"
        "auto vmbr9\niface vmbr9 inet static\n"
        "    address 192.168.212.1/24\n"
        "    bridge-ports none\n"
        "    bridge-vlan-aware yes\n\n"
        "auto vmbr9.140\niface vmbr9.140 inet static\n"
        "    address 198.51.100.1/24\n"
        "    vlan-raw-device vmbr9\n\n"
        "auto vmbr9.110\niface vmbr9.110 inet static\n"
        "    address 203.0.113.1/24\n"
        "    vlan-raw-device vmbr9\n"
    )

    def apres(self, cible):
        """Le fichier, une fois le filtre du module joué dessus pour de vrai.

        JOUÉ, et non relu : ce qui est éprouvé est le comportement d'`awk` sur un
        fichier, pas l'orthographe de la commande qui l'appelle. Un garde qui
        comparerait le texte de la commande resterait vert sur une réécriture
        équivalente et rouge sur une amélioration."""
        dossier = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, dossier, True)
        fichier = os.path.join(dossier, "interfaces")
        with open(fichier, "w", encoding="utf-8") as ecrit:
            ecrit.write(self.AVANT)
        filtre = next(
            c for c in pve.interface_teardown_cmds(cible) if "awk" in c
        ).replace("/etc/network/interfaces", fichier)
        subprocess.run(["sh", "-c", filtre], capture_output=True, text=True)
        with open(fichier, encoding="utf-8") as lu:
            return lu.read()

    def test_the_targeted_stanza_is_gone(self):
        self.assertNotIn("vmbr9.140", self.apres("vmbr9.140"))

    def test_the_neighbour_that_differs_by_one_character_survives(self):
        """LA PROPRIÉTÉ. Le point d'un nom d'interface de VLAN est un joker : une
        comparaison par expression régulière emporterait la voisine."""
        apres = self.apres("vmbr9.140")
        self.assertIn("auto vmbr9.110", apres)
        self.assertIn("203.0.113.1/24", apres)

    def test_the_parent_bridge_survives_with_its_attributes(self):
        """Les attributs sont INDENTÉS, donc ils ne terminent pas une strophe :
        un filtre qui s'arrêterait à la première ligne vide en avalerait une."""
        apres = self.apres("vmbr9.140")
        self.assertIn("auto vmbr9\n", apres)
        self.assertIn("bridge-vlan-aware yes", apres)

    def test_the_interface_carrying_the_session_survives(self):
        apres = self.apres("vmbr9.140")
        self.assertIn("iface enp1s0 inet manual", apres)
        self.assertIn("auto lo", apres)

    def test_removing_the_bridge_leaves_its_vlan_stanzas(self):
        """L'inverse : retirer le pont ne doit pas emporter ses interfaces de
        VLAN par appariement de préfixe."""
        apres = self.apres("vmbr9")
        self.assertIn("auto vmbr9.140", apres)
        self.assertIn("auto vmbr9.110", apres)
        self.assertNotIn("bridge-vlan-aware", apres)

    def test_removing_something_absent_changes_nothing(self):
        """Le contrôle positif : sans lui, un filtre qui vide le fichier
        passerait les épreuves de survie ci-dessus."""
        self.assertEqual(self.AVANT, self.apres("vmbr42"))

    def test_the_interface_is_brought_down_before_the_file_changes(self):
        """L'état courant doit suivre le fichier : réécrit d'abord, l'interface
        resterait montée sans strophe, et le prochain démarrage la perdrait sans
        que rien ne l'ait annoncé."""
        cmds = pve.interface_teardown_cmds("vmbr9.140")
        descente = next(i for i, c in enumerate(cmds) if "ifdown" in c)
        reecriture = next(i for i, c in enumerate(cmds) if "awk" in c)
        self.assertLess(descente, reecriture)

    def test_it_refuses_without_a_name(self):
        for nom in ("", "   ", None):
            with self.subTest(nom=nom):
                self.assertEqual([], pve.interface_teardown_cmds(nom))


if __name__ == "__main__":
    unittest.main(verbosity=1)
