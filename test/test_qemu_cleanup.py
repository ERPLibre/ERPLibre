#!/usr/bin/env python3
# © 2026 TechnoLibre (http://www.technolibre.ca)
# License AGPL-3.0 or later (http://www.gnu.org/licenses/agpl)
"""Le nettoyage ne doit jamais proposer un fichier EN USAGE.

Rapporté, et c'est le pire défaut possible ici : après avoir renommé une VM
« erplibre-ubuntu-2404 » en « erplibre-ubuntu-2404-MIGRATION », le nettoyage
offrait au « rm -f » son disque de 63 Go, son seed et son nvram — tous les
trois attachés à une VM EN MARCHE. La cause : l'orphelinat se jugeait sur le
NOM du fichier comparé aux noms de domaines.

Le nom ne dit rien de l'usage. L'autorité, c'est libvirt : ce qu'un domaine
référence n'est pas orphelin, quel que soit son nom. Et devant un « rm -f »
de 63 Go, un second contrôle indépendant (les fichiers qu'un processus tient
ouverts) vaut le coup.
"""

import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

sys.argv = ["todo.py"]
from script.qemu import deploy_qemu as DQ  # noqa: E402
from script.todo import qemu_manage  # noqa: E402
from script.todo import qemu_privilege  # noqa: E402
from script.todo.todo import TODO  # noqa: E402
from script.vm import backend as vm_backend  # noqa: E402

# La forme que libvirt écrit VRAIMENT : le nvram porte un attribut
# « template », ce qu'un filtre sur le seul nom de balise laisse passer.
XML_MIGRATION = """<domain type='kvm'>
  <name>erplibre-ubuntu-2404-MIGRATION</name>
  <os firmware='efi'>
    <loader readonly='yes' type='pflash'>/usr/share/OVMF/OVMF_CODE_4M.fd</loader>
    <nvram template='/usr/share/OVMF/OVMF_VARS_4M.fd'>/var/lib/libvirt/qemu/nvram/erplibre-ubuntu-2404_VARS.fd</nvram>
  </os>
  <devices>
    <disk type='file' device='disk'>
      <source file='/var/lib/libvirt/images/erplibre-ubuntu-2404.qcow2'/>
      <target dev='vda' bus='virtio'/>
    </disk>
    <disk type='file' device='disk'>
      <source file='/var/lib/libvirt/images/iso/erplibre-ubuntu-2404-seed.iso'/>
      <target dev='vdb' bus='virtio'/>
    </disk>
    <interface type='network'>
      <source network='default'/>
    </interface>
  </devices>
</domain>
"""
DISQUE = "/var/lib/libvirt/images/erplibre-ubuntu-2404.qcow2"
SEED = "/var/lib/libvirt/images/iso/erplibre-ubuntu-2404-seed.iso"
NVRAM = "/var/lib/libvirt/qemu/nvram/erplibre-ubuntu-2404_VARS.fd"


def todo_avec(xml_par_domaine, ouverts=()):
    """Une instance TODO dont libvirt et /proc sont remplacés par des faits."""
    todo = TODO.__new__(TODO)
    todo._qemu_list_domains = lambda: list(xml_par_domaine)
    todo._qemu_dumpxml = lambda nom, inactive=True: xml_par_domaine.get(nom, "")
    todo._qemu_files_in_use = lambda: set(ouverts)
    return todo


class TestCeQueLesDomainesReferencent(unittest.TestCase):
    def setUp(self):
        self.todo = todo_avec({"erplibre-ubuntu-2404-MIGRATION": XML_MIGRATION})

    def test_a_renamed_domain_still_owns_its_files(self):
        # Le cœur du rapport : le nom du fichier n'a plus rien à voir avec le
        # nom du domaine, et c'est parfaitement normal après un renommage.
        refs = self.todo._qemu_referenced_files()
        for chemin in (DISQUE, SEED, NVRAM):
            self.assertEqual(refs.get(chemin), "erplibre-ubuntu-2404-MIGRATION", chemin)

    def test_the_nvram_is_read_despite_its_attribute(self):
        # « <nvram template='…'>chemin</nvram> » : attendre « <nvram> » nu
        # manquait le fichier le plus facile à perdre.
        self.assertIn(NVRAM, self.todo._qemu_referenced_files())

    def test_the_network_source_is_not_a_file(self):
        # « <source network='default'/> » ne doit pas entrer dans la liste.
        for chemin in self.todo._qemu_referenced_files():
            self.assertTrue(chemin.startswith("/"), chemin)

    def test_a_domain_without_xml_is_simply_skipped(self):
        todo = todo_avec({"fantome": ""})
        self.assertEqual(todo._qemu_referenced_files(), {})


class TestLeTri(unittest.TestCase):
    """(orphelins, protégés) : c'est ce tri qui décide de ce qui est effacé."""

    def _tri(self, candidats, xml=None, ouverts=()):
        todo = todo_avec(xml if xml is not None else {"vm-a": XML_MIGRATION}, ouverts)
        return todo._qemu_split_orphans(candidats)

    def test_a_referenced_file_is_never_an_orphan(self):
        orph, prot = self._tri([(63, DISQUE, "disque orphelin")])
        self.assertEqual(orph, [])
        self.assertEqual(prot[0][2], "vm-a")

    def test_an_unreferenced_file_stays_an_orphan(self):
        perdu = "/var/lib/libvirt/images/plus-personne.qcow2"
        orph, prot = self._tri([(1, perdu, "disque orphelin")])
        self.assertEqual([o[1] for o in orph], [perdu])
        self.assertEqual(prot, [])

    def test_a_file_held_open_is_protected_even_without_libvirt(self):
        # Un qemu lancé à la main, ou une définition que libvirt a perdue :
        # le fichier est ouvert, donc il n'est pas à jeter.
        perdu = "/var/lib/libvirt/images/lancee-a-la-main.qcow2"
        orph, prot = self._tri(
            [(1, perdu, "disque orphelin")], xml={}, ouverts=(perdu,)
        )
        self.assertEqual(orph, [])
        self.assertIn(prot[0][2], (perdu, "un processus en cours", "a running process"))

    def test_the_three_files_of_the_report_are_all_kept(self):
        candidats = [
            (63_000_000_000, DISQUE, "disque orphelin"),
            (528_000, NVRAM, "nvram orpheline"),
            (368_000, SEED, "seed orphelin"),
        ]
        orph, prot = self._tri(candidats)
        self.assertEqual(orph, [], "un fichier en usage serait effacé")
        self.assertEqual(len(prot), 3)


class TestEffacerUneVm(unittest.TestCase):
    """L'autre bout du même défaut : effacer par le NOM laissait 63 Go.

    « rm /var/lib/libvirt/images/<nom>.qcow2 » ne trouve rien quand la VM a
    été renommée — la définition partait, le disque restait, et devenait un
    vrai orphelin de 63 Go que le nettoyage n'osait plus toucher.
    """

    def test_a_renamed_vm_deletes_its_real_files(self):
        todo = todo_avec({"erplibre-ubuntu-2404-MIGRATION": XML_MIGRATION})
        self.assertEqual(
            todo._qemu_vm_own_files("erplibre-ubuntu-2404-MIGRATION"),
            [DISQUE, SEED],
        )

    def test_the_nvram_is_left_to_virsh_undefine(self):
        # « virsh undefine --nvram » s'en charge : le lister deux fois ne
        # sert à rien, et un « rm » sur un nvram encore utilisé serait pire.
        todo = todo_avec({"vm-a": XML_MIGRATION})
        self.assertNotIn(NVRAM, todo._qemu_vm_own_files("vm-a"))

    def test_a_file_shared_with_a_neighbour_is_spared(self):
        # Image de FOND d'une chaîne de qcow2 : l'effacer creverait l'autre.
        partage = (
            "<domain><devices><disk><source file='"
            + DISQUE
            + "'/></disk></devices></domain>"
        )
        todo = todo_avec({"vm-a": XML_MIGRATION, "vm-b": partage})
        propres = todo._qemu_vm_own_files("vm-a")
        self.assertNotIn(DISQUE, propres)
        self.assertIn(SEED, propres)

    def test_a_vm_without_files_yields_nothing_rather_than_a_guess(self):
        todo = todo_avec({"vm-a": "<domain><devices/></domain>"})
        self.assertEqual(todo._qemu_vm_own_files("vm-a"), [])


# Les adresses sont INVENTÉES, prises dans les plages de documentation
# (RFC 5737) ou privées. Une fixture fige sa valeur pour toujours : celle-ci
# a d'abord porté l'adresse publique réelle d'une machine tierce, recopiée
# d'un ~/.ssh/config du parc.
#
# La première entrée n'est pas préfixée « erplibre- » exprès : elle tient la
# place d'un hôte personnel, que le nettoyage ne doit jamais candidater.
CONFIG_SSH = """Host poste-personnel
    HostName 203.0.113.51

Host erplibre-ubuntu-2404
    HostName 198.51.100.170
    User erplibre

Host erplibre-partie
    HostName 192.168.123.99
    User erplibre

Host erplibre-imbriquee
    HostName 10.10.10.150
    User erplibre
    ProxyJump erplibre-proxmox-9

Host erplibre-sur-proxmox
    HostName 10.10.10.151
    User erplibre
"""


class TestLesEntreesSsh(unittest.TestCase):
    """Le nettoyage des entrées ~/.ssh/config jugeait, lui aussi, sur le NOM.

    Conséquence vécue : après le renommage de la VM, son alias
    « erplibre-ubuntu-2404 » ne correspondait plus à aucun domaine et a été
    effacé — alors qu'il menait à une machine EN MARCHE. Trois autres preuves
    valent mieux qu'un nom.
    """

    def setUp(self):
        self.todo = TODO.__new__(TODO)
        self.domaines = {"erplibre-ubuntu-2404-MIGRATION"}
        self.adresses = {"198.51.100.170": "erplibre-ubuntu-2404-MIGRATION"}

    def _juge(self, nom, distantes=()):
        return self.todo._ssh_entry_alive(
            CONFIG_SSH, nom, self.domaines, self.adresses, set(distantes)
        )

    def test_a_renamed_vm_keeps_its_alias(self):
        # L'adresse mène à un domaine vivant : le nom n'a plus d'importance.
        self.assertEqual(
            self._juge("erplibre-ubuntu-2404"),
            "erplibre-ubuntu-2404-MIGRATION",
        )

    def test_a_name_that_matches_a_domain_is_kept(self):
        self.assertTrue(self._juge("erplibre-ubuntu-2404-MIGRATION"))

    def test_a_jump_is_not_a_direct_proof(self):
        # Un ProxyJump valait preuve À LUI SEUL. Il n'en est plus une ICI :
        # la réponse dépend du rebond, donc des AUTRES entrées, et elle se
        # décide dans ssh_orphans. Sinon une chaîne de rebonds morts se
        # soutiendrait toute seule.
        self.assertEqual(self._juge("erplibre-imbriquee"), "")

    def test_a_vm_of_the_proxmox_host_is_kept(self):
        self.assertTrue(self._juge("erplibre-sur-proxmox", ["erplibre-sur-proxmox"]))

    def test_an_entry_that_leads_nowhere_is_an_orphan(self):
        self.assertEqual(self._juge("erplibre-partie"), "")


class TestLeRebondQuiNExistePlus(unittest.TestCase):
    """Le nettoyage a effacé la VM Proxmox locale, retiré son entrée — c'était
    juste — et GARDÉ les trois entrées qui rebondissaient par elle.

    Trois culs-de-sac, présentés comme « mènent encore quelque part ». Deux
    fautes : un ProxyJump valait preuve de vie sans qu'on regarde jamais si le
    rebond existait, et chaque entrée était jugée ISOLÉMENT — retirer le
    parent ne faisait pas réexaminer les enfants."""

    CONFIG = """
Host erplibre-vivante
    HostName 198.51.100.170

Host erplibre-proxmox-9
    HostName 192.168.123.208

Host erplibre-proxmox-9+enfant
    HostName 10.10.10.150
    ProxyJump erplibre-proxmox-9

Host erplibre-petit-enfant
    HostName 10.10.20.1
    ProxyJump erplibre-proxmox-9+enfant

Host erplibre-par-hote-personnel
    HostName 10.10.30.1
    ProxyJump mon-serveur-perso

Host mon-serveur-perso
    HostName 203.0.113.9
"""

    def _passe(self, vivants):
        from script.todo.qemu_manage import parse_ssh_blocks, ssh_orphans

        return ssh_orphans(
            parse_ssh_blocks(self.CONFIG),
            lambda nom: nom if nom in vivants else "",
        )

    def test_the_children_go_with_their_jump(self):
        _gardes, orphelines = self._passe({"erplibre-vivante"})
        noms = [n for n, _r in orphelines]
        self.assertIn("erplibre-proxmox-9", noms)
        self.assertIn("erplibre-proxmox-9+enfant", noms)

    def test_and_so_do_the_grandchildren(self):
        # Le point fixe : retirer un parent orpheline ses enfants, qui
        # orphelinent les leurs. Une seule passe n'aurait vu que le premier
        # étage.
        _gardes, orphelines = self._passe({"erplibre-vivante"})
        self.assertIn("erplibre-petit-enfant", [n for n, _r in orphelines])

    def test_the_reason_names_the_missing_jump(self):
        # Seule chose qui permet de répondre non en connaissance de cause.
        _gardes, orphelines = self._passe({"erplibre-vivante"})
        raison = dict(orphelines)["erplibre-proxmox-9+enfant"]
        self.assertIn("erplibre-proxmox-9", raison)

    def test_a_living_jump_keeps_its_children(self):
        gardes, _orphelines = self._passe({"erplibre-vivante", "erplibre-proxmox-9"})
        noms = [n for n, _r in gardes]
        self.assertIn("erplibre-proxmox-9+enfant", noms)
        self.assertIn("erplibre-petit-enfant", noms)

    def test_a_jump_whose_entry_is_already_gone(self):
        """L'état laissé par le nettoyage précédent : le parent RETIRÉ, les
        enfants gardés.

        Le rebond ne désigne alors plus rien du tout — ni entrée, ni domaine.
        Le prendre pour « un rebond qu'on ne gère pas » laissait les trois
        culs-de-sac en place une seconde fois."""
        from script.todo.qemu_manage import parse_ssh_blocks, ssh_orphans

        sans_parent = """
Host erplibre-vivante
    HostName 198.51.100.170

Host erplibre-proxmox-9+enfant
    HostName 10.10.10.150
    ProxyJump erplibre-proxmox-9
"""
        _gardes, orphelines = ssh_orphans(
            parse_ssh_blocks(sans_parent),
            lambda nom: nom if nom == "erplibre-vivante" else "",
        )
        self.assertEqual([n for n, _r in orphelines], ["erplibre-proxmox-9+enfant"])

    def test_a_jump_that_is_a_living_domain_without_an_entry(self):
        # Le nom est du nôtre et n'a pas d'entrée, mais le domaine TOURNE :
        # on ne coupe pas.
        from script.todo.qemu_manage import parse_ssh_blocks, ssh_orphans

        cfg = """
Host erplibre-enfant
    HostName 10.10.10.150
    ProxyJump erplibre-hote
"""
        gardes, _o = ssh_orphans(
            parse_ssh_blocks(cfg),
            lambda nom: nom if nom == "erplibre-hote" else "",
        )
        self.assertEqual([n for n, _r in gardes], ["erplibre-enfant"])

    def test_a_jump_we_do_not_manage_is_never_our_call(self):
        # Hôte personnel, adresse, nom DNS : on le suppose vivant plutôt que
        # d'effacer sur une supposition.
        gardes, _orphelines = self._passe({"erplibre-vivante"})
        self.assertIn("erplibre-par-hote-personnel", [n for n, _r in gardes])

    def test_entries_outside_the_prefix_are_never_judged(self):
        gardes, orphelines = self._passe({"erplibre-vivante"})
        tous = [n for n, _r in gardes] + [n for n, _r in orphelines]
        self.assertNotIn("mon-serveur-perso", tous)


class TestLAdresseDUneVm(unittest.TestCase):
    """« --source arp » remonte les passerelles des ponts : la dernière
    candidate n'est pas la bonne.

    Une VM renommée garde dans son bail l'ancien nom d'hôte : plus aucune
    correspondance par le nom, et le repli sur « la dernière candidate »
    rend alors la passerelle du pont au lieu de l'adresse de la machine.
    """

    def _todo(self, par_source):
        todo = TODO.__new__(TODO)
        todo._qemu_candidates_by_source = lambda nom: par_source
        todo._qemu_lease_ip_for_host = lambda nom, cands: None
        return todo

    def test_the_lease_wins_over_the_arp_table(self):
        todo = self._todo(
            {
                "lease": ["198.51.100.170"],
                "agent": ["198.51.100.170", "192.168.122.1"],
                "arp": ["198.51.100.170", "192.168.122.1"],
            }
        )
        self.assertEqual(todo._qemu_vm_ip_now("x"), "198.51.100.170")

    def test_without_a_lease_the_agent_speaks(self):
        todo = self._todo({"agent": ["10.0.0.5"], "arp": ["192.168.122.1"]})
        self.assertEqual(todo._qemu_vm_ip_now("x"), "10.0.0.5")

    def test_the_freshest_lease_of_the_source_is_taken(self):
        # Bail précoce (« ubuntu ») puis bail définitif : c'est le dernier du
        # BAIL qui compte, pas le dernier toutes sources confondues.
        todo = self._todo(
            {"lease": ["192.168.123.10", "192.168.123.11"], "arp": ["1.2.3.4"]}
        )
        self.assertEqual(todo._qemu_vm_ip_now("x"), "192.168.123.11")

    def test_nothing_known_yields_nothing(self):
        self.assertIsNone(self._todo({})._qemu_vm_ip_now("x"))

    def test_the_hosts_own_addresses_are_never_candidates(self):
        # virsh simulé : chaque source cite l'hôte — sa passerelle et sa
        # boucle locale — ET une adresse étrangère. Seule l'étrangère doit
        # survivre, quelle que soit la source.
        sortie = (
            " vnet0 52:54:00:00:00:01 ipv4 198.51.100.1/24\n"
            " lo    00:00:00:00:00:00 ipv4 127.0.0.1/8\n"
            " vnet0 52:54:00:00:00:02 ipv4 192.0.2.77/24\n"
        )
        with (
            mock.patch(
                "script.todo.qemu_manage.QemuManageMixin._qemu_host_addresses",
                return_value={"127.0.0.1", "198.51.100.1"},
            ),
            mock.patch(
                "script.todo.qemu_manage.subprocess.run",
                return_value=mock.Mock(stdout=sortie, returncode=0),
            ),
        ):
            par_source = TODO._qemu_candidates_by_source("x")
        self.assertEqual(
            par_source,
            {s: ["192.0.2.77"] for s in ("lease", "agent", "arp")},
        )


class TestLesFichiersOuverts(unittest.TestCase):
    """Le contrôle indépendant : /proc, sans privilège."""

    def test_it_finds_the_files_of_a_running_vm(self):
        # Sur cette machine, si une VM tourne, son disque est cité par la
        # ligne de commande de son qemu. Sinon, le test ne prouve rien et
        # doit le DIRE plutôt que de passer pour rien.
        #
        # virsh sans sudo, toujours : sur un hôte où libvirt n'est joignable
        # qu'en root, sudo demanderait un mot de passe au milieu de la suite.
        # Un refus rend une liste vide, et le test se déclare ignoré.
        todo = TODO.__new__(TODO)
        with mock.patch("script.todo.qemu_privilege.needs_sudo", return_value=False):
            domaines = todo._qemu_list_domains()
        if not domaines:
            self.skipTest("aucune VM définie sur cette machine")
        ouverts = TODO._qemu_files_in_use()
        if not ouverts:
            self.skipTest("aucune VM démarrée sur cette machine")
        self.assertTrue(all(o.startswith("/var/lib/libvirt/") for o in ouverts))

    def test_it_only_keeps_paths_that_exist(self):
        # La ligne de commande d'un processus quelconque peut contenir
        # n'importe quoi — ce test-ci en met la preuve dans la sienne :
        # /var/lib/libvirt/n-existe-pas-du-tout
        for chemin in TODO._qemu_files_in_use():
            self.assertTrue(os.path.exists(chemin), chemin)


class TestLesDomainesDeSonde(unittest.TestCase):
    """Un domaine de sonde firmware resté défini est proposé au retrait."""

    UUID = "0f0f0f0f-5555-6666-7777-888888888888"

    def _nettoyer(self, reponse, uuid=UUID):
        todo = todo_avec({"vm-a": "", "erplibre-fwprobe-0a1b2c3d": ""})
        todo._qemu_list_domains_proved = lambda: (
            vm_backend.libvirt_handle("vm-a", uuid="1" * 8 + self.UUID[8:]),
            vm_backend.libvirt_handle("erplibre-fwprobe-0a1b2c3d", uuid=uuid),
        )
        todo.execute = mock.Mock()
        with (
            mock.patch("builtins.input", return_value=reponse),
            mock.patch("sys.stdout"),
        ):
            todo._cleanup_probe_domains()
        return [c.args[0] for c in todo.execute.exec_command_live.call_args_list]

    def test_probe_domains_offered_and_removed(self):
        cmds = self._nettoyer("y")
        self.assertEqual(1, len(cmds))
        self.assertIn("destroy erplibre-fwprobe-0a1b2c3d", cmds[0])
        self.assertIn("undefine erplibre-fwprobe-0a1b2c3d --nvram", cmds[0])
        # Les journaux partent derrière « && » : un undefine en échec les
        # garde.
        self.assertLess(cmds[0].index(" undefine "), cmds[0].index(" && { _noms="))
        self.assertIn(f"{DQ.LIBVIRT_LOG_DIR} erplibre-fwprobe-0a1b2c3d", cmds[0])
        self.assertNotIn("vm-a", cmds[0])

    def test_the_identity_guard_runs_before_undefine(self):
        """Le retrait passe par le verbe gardé : l'UUID lu avec la liste est
        comparé avant tout « destroy »."""
        cmd = self._nettoyer("y")[0]
        self.assertIn(self.UUID, cmd)
        self.assertLess(cmd.index("REFUS"), cmd.index(" destroy "))

    def test_a_probe_without_proof_is_refused(self):
        self.assertEqual([], self._nettoyer("y", uuid=""))

    def test_refusal_runs_nothing(self):
        self.assertEqual([], self._nettoyer("n"))


# Des noms inventés, de la forme que donne mkdtemp et de celle, par uid, des
# versions qui partageaient le répertoire.
VI = "/var/tmp/erplibre-virtinst-"


class TestLesRepertoiresVirtinstLus(unittest.TestCase):
    """_virtinst_orphans : ce qui part au « rm -rf », et ce qui reste."""

    def test_an_old_per_call_dir_and_the_old_shared_one_are_offered(self):
        sortie = f"D\t4096\t0\t{VI}k3j_x9q2\nD\t81920\t0\t{VI}0\n"
        self.assertEqual(
            [(4096, f"{VI}k3j_x9q2"), (81920, f"{VI}0")],
            TODO._virtinst_orphans(sortie),
        )

    def test_a_recent_dir_stays(self):
        # Un appel qui démarre n'a pas encore ouvert son journal.
        self.assertEqual([], TODO._virtinst_orphans(f"D\t10\t1\t{VI}abc\n"))

    def test_a_dir_held_open_by_a_process_stays(self):
        sortie = (
            f"D\t10\t0\t{VI}abc\nD\t20\t0\t{VI}abd\n"
            f"U\t{VI}abc/virt-manager/virt-install.log\n"
        )
        self.assertEqual([(20, f"{VI}abd")], TODO._virtinst_orphans(sortie))

    def test_an_open_file_in_a_longer_name_does_not_hold_a_shorter_one(self):
        # « …-ab » ne doit pas protéger par préfixe « …-abc ».
        sortie = f"D\t10\t0\t{VI}ab\nU\t{VI}abc/x.log\n"
        self.assertEqual([(10, f"{VI}ab")], TODO._virtinst_orphans(sortie))

    def test_a_path_of_any_other_shape_never_reaches_rm(self):
        for chemin in (
            f"{VI}",
            f"{VI}a b",
            f"{VI}../etc",
            f"{VI}abc/sous",
            "/var/tmp/autre-chose",
            "/tmp/erplibre-virtinst-abc",
        ):
            with self.subTest(chemin=chemin):
                self.assertEqual([], TODO._virtinst_orphans(f"D\t10\t0\t{chemin}\n"))

    def test_an_unreadable_size_skips_the_dir(self):
        self.assertEqual([], TODO._virtinst_orphans(f"D\t\t0\t{VI}abc\n"))


class TestLeBalayageVirtinstReel(unittest.TestCase):
    """La ligne sh, lancée pour de vrai sur une racine temporaire."""

    def test_only_the_old_free_dir_comes_out(self):
        import subprocess
        import tempfile
        import time

        with tempfile.TemporaryDirectory() as racine:
            prefixe = os.path.join(racine, TODO.VIRTINST_PREFIXE)
            vieux = time.time() - 3600

            def creer(suffixe, age):
                rep = prefixe + suffixe
                os.makedirs(os.path.join(rep, "virt-manager"))
                journal = os.path.join(rep, "virt-manager", "virt-install.log")
                with open(journal, "w") as fh:
                    fh.write("journal\n")
                for chemin in (journal, os.path.join(rep, "virt-manager"), rep):
                    os.utime(chemin, (age, age))
                return rep, journal

            libre, _ = creer("libre", vieux)
            creer("recent", time.time())
            tenu, journal_tenu = creer("tenu", vieux)
            # Vieux lui aussi : seul le test du lien doit l'écarter.
            os.symlink(libre, prefixe + "lien")
            os.utime(prefixe + "lien", (vieux, vieux), follow_symlinks=False)
            with open(journal_tenu) as garde:
                self.assertTrue(garde.readable())
                sortie = subprocess.run(
                    ["sh", "-c", TODO._virtinst_scan_cmd(racine=racine)],
                    capture_output=True,
                    text=True,
                    timeout=30,
                    check=True,
                ).stdout
            self.assertEqual(
                [libre],
                [c for _, c in TODO._virtinst_orphans(sortie, racine=racine)],
            )
            self.assertIn(f"U\t{journal_tenu}", sortie)


class TestLeNettoyageVirtinst(unittest.TestCase):
    """Le menu liste, confirme, puis retire par « sudo rm -rf »."""

    SORTIE = f"D\t4096\t0\t{VI}k3j_x9q2\nD\t10\t1\t{VI}frais\n"

    def _nettoyer(self, reponse, sortie=SORTIE):
        todo = todo_avec({})
        todo.execute = mock.Mock()
        demande = mock.Mock(return_value=reponse)
        with (
            mock.patch(
                "script.todo.qemu_manage.subprocess.run",
                return_value=mock.Mock(stdout=sortie, returncode=0),
            ),
            mock.patch("builtins.input", demande),
            mock.patch("sys.stdout"),
        ):
            todo._cleanup_virtinst_dirs()
        cmds = [c.args[0] for c in todo.execute.exec_command_live.call_args_list]
        return cmds, demande.called

    def test_the_old_dir_alone_is_removed(self):
        cmds, _ = self._nettoyer("y")
        self.assertEqual([f"sudo rm -rf -- {VI}k3j_x9q2"], cmds)

    def test_refusal_runs_nothing(self):
        self.assertEqual(([], True), self._nettoyer("n"))

    def test_nothing_left_asks_nothing(self):
        self.assertEqual(([], False), self._nettoyer("y", sortie=""))

    def test_deploy_qemu_still_creates_dirs_of_this_shape(self):
        # Le préfixe et la racine sont recopiés de deploy_qemu.py : si l'un
        # change là-bas sans ici, le ménage ne verrait plus rien.
        racine = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
        with open(os.path.join(racine, "script/qemu/deploy_qemu.py")) as fh:
            source = fh.read()
        self.assertIn(TODO.VIRTINST_PREFIXE, source)
        self.assertIn(TODO.VIRTINST_RACINE, source)


# Les journaux que libvirt garde d'un domaine, ceux de domaines voisins aux
# noms proches, et deux fichiers d'une autre forme.
JOURNAUX_VM_A = [
    "vm-a.log",
    "vm-a.log.1",
    "vm-a.log.2.gz",
    "vm-a-console.log",
    "vm-a-console.log.0",
]
VOISINS = ["vm-ab.log", "vm-a.log.1.log", "vm-b.log", "vm-a.txt", "vm-b-console.log"]

# virsh remplacé : FAUX_DOMAINES est ce que « list » rend, FAUX_LIST_RC son
# code, FAUX_UNDEFINE_RC celui de « undefine ». sudo exécute la commande.
FAUX_VIRSH = """#!/bin/sh
echo "virsh $*" >> "$FAUX_JOURNAL"
case " $* " in
  *" domuuid "*) echo "${FAUX_UUID:-}" ;;
  *" list "*) [ "${FAUX_LIST_RC:-0}" = 0 ] || exit "$FAUX_LIST_RC"
    for d in $FAUX_DOMAINES; do echo "$d"; done ;;
  *" undefine "*) exit "${FAUX_UNDEFINE_RC:-0}" ;;
esac
exit 0
"""
FAUX_SUDO = """#!/bin/sh
echo "sudo $*" >> "$FAUX_JOURNAL"
exec "$@"
"""


class JournauxBase(unittest.TestCase):
    """Un répertoire de journaux jetable, à la place de LIBVIRT_LOG_DIR, et
    un PATH où virsh et sudo sont des doublures."""

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.base = Path(tmp.name)
        self.bin = self.base / "bin"
        self.journaux = self.base / "qemu"
        self.bin.mkdir()
        self.journaux.mkdir()
        for nom, corps in (("virsh", FAUX_VIRSH), ("sudo", FAUX_SUDO)):
            (self.bin / nom).write_text(corps)
            (self.bin / nom).chmod(0o755)
        for nom in JOURNAUX_VM_A + VOISINS:
            (self.journaux / nom).write_text("x")
        # Hors root, l'effacement passe par sudo, que les tests repèrent :
        # euid figé pour qu'un lancement en root suive le même chemin.
        for garde in (
            mock.patch.object(DQ, "LIBVIRT_LOG_DIR", str(self.journaux)),
            mock.patch.object(qemu_privilege, "sudo_prefix", lambda: ""),
            mock.patch("script.todo.qemu_manage.sudo_prefix", lambda: ""),
            mock.patch.object(qemu_privilege.os, "geteuid", lambda: 1000),
        ):
            garde.start()
            self.addCleanup(garde.stop)

    def lance(self, cmd, **env_faux):
        """(code, appels) de `cmd` sous bash. Le PATH remplace celui du
        lanceur : la doublure sudo de setUp doit y être, sans quoi le vrai
        sudo serait atteint."""
        self.assertTrue((self.bin / "sudo").exists(), "doublure sudo absente")
        journal = self.base / "appels"
        journal.unlink(missing_ok=True)
        env = {
            "PATH": f"{self.bin}:/usr/bin:/bin",
            "FAUX_JOURNAL": str(journal),
            "FAUX_DOMAINES": "",
            **{k: str(v) for k, v in env_faux.items()},
        }
        res = subprocess.run(["bash", "-c", cmd], env=env, capture_output=True)
        appels = journal.read_text().splitlines() if journal.exists() else []
        return res.returncode, appels

    def restants(self):
        return sorted(os.listdir(self.journaux))


class LeRetraitDesJournaux(JournauxBase):
    """logs_remove_shell : les journaux d'UN nom, et rien d'autre."""

    def test_only_the_logs_of_that_name_go(self):
        code, _ = self.lance(
            DQ.logs_remove_shell("vm-a", "virsh", "sudo "), FAUX_DOMAINES="vm-b"
        )
        self.assertEqual(0, code)
        self.assertEqual(sorted(VOISINS), self.restants())

    def test_the_console_log_of_a_defined_namesake_stays(self):
        """« vm-a-console.log » est aussi le journal QEMU d'un domaine
        « vm-a-console » : défini, il le garde."""
        self.lance(
            DQ.logs_remove_shell("vm-a", "virsh", "sudo "),
            FAUX_DOMAINES="vm-a-console",
        )
        self.assertIn("vm-a-console.log", self.restants())
        self.assertNotIn("vm-a.log", self.restants())

    def test_a_console_named_domain_spares_the_console_of_its_base(self):
        self.lance(
            DQ.logs_remove_shell("vm-a-console", "virsh", "sudo "),
            FAUX_DOMAINES="vm-a",
        )
        self.assertIn("vm-a-console.log", self.restants())

    def test_a_name_still_listed_keeps_its_logs(self):
        """Un destroy raté puis un undefine réussi laissent le domaine
        tourner en transitoire : ses journaux restent."""
        self.lance(DQ.logs_remove_shell("vm-a", "virsh", "sudo "), FAUX_DOMAINES="vm-a")
        self.assertEqual(sorted(JOURNAUX_VM_A + VOISINS), self.restants())

    def test_an_unreadable_domain_list_removes_nothing(self):
        code, _ = self.lance(
            DQ.logs_remove_shell("vm-a", "virsh", "sudo "), FAUX_LIST_RC=1
        )
        self.assertEqual(0, code)
        self.assertEqual(sorted(JOURNAUX_VM_A + VOISINS), self.restants())

    def test_a_name_is_never_a_pattern(self):
        (self.journaux / "vm-*.log").write_text("x")
        self.lance(DQ.logs_remove_shell("vm-*", "virsh", "sudo "))
        self.assertEqual(sorted(JOURNAUX_VM_A + VOISINS), self.restants())

    def test_a_hidden_or_path_name_removes_nothing(self):
        for nom in ("", ".vm-a", "../vm-a", "vm/a"):
            self.assertEqual(":", DQ.logs_remove_shell(nom, "virsh", "sudo "))

    def test_the_removal_runs_with_the_given_privilege(self):
        _, appels = self.lance(DQ.logs_remove_shell("vm-a", "virsh", "sudo "))
        self.assertTrue([a for a in appels if a.startswith("sudo sh -c")], appels)


class LesProprietairesDUnJournal(unittest.TestCase):
    def test_owners_by_shape(self):
        self.assertEqual({"a"}, DQ.log_owners("a.log.3.gz"))
        self.assertEqual({"a-console", "a"}, DQ.log_owners("a-console.log.1"))
        self.assertEqual({"a.log.1"}, DQ.log_owners("a.log.1.log"))
        self.assertEqual({"-console"}, DQ.log_owners("-console.log"))
        for autre in ("a.txt", ".a.log", "a.log.123", "a.log.gz"):
            self.assertEqual(set(), DQ.log_owners(autre))

    def test_an_orphan_has_no_defined_owner(self):
        self.assertEqual(
            sorted(JOURNAUX_VM_A + ["vm-ab.log", "vm-a.log.1.log"]),
            sorted(DQ.log_orphans(JOURNAUX_VM_A + VOISINS, {"vm-b"})),
        )

    def test_a_helper_log_of_a_defined_domain_stays(self):
        """virtiofsd écrit « <id>-<nom>-<alias>-virtiofsd.log » à côté des
        journaux de la VM : il est vivant tant qu'elle est définie."""
        aides = ["3-vm-a-fs0-virtiofsd.log", "vm-a-fs1-virtiofsd.log"]
        self.assertEqual([], DQ.log_orphans(aides, {"vm-a"}))
        self.assertEqual(sorted(aides), sorted(DQ.log_orphans(aides, {"vm-b"})))

    def test_either_owner_of_a_console_log_keeps_it(self):
        for definis in ({"vm-a"}, {"vm-a-console"}):
            self.assertNotIn("vm-a-console.log", DQ.log_orphans(JOURNAUX_VM_A, definis))


class LesCheminsDeSuppression(JournauxBase):
    """Chaque suppression du menu efface les journaux APRÈS un undefine
    réussi, et seulement alors.

    L'effacement et le nettoyage des fantômes passent par le garde
    d'identité : la liste donne à chaque domaine son UUID, et la doublure
    virsh le rend à « domuuid », sans quoi la commande s'arrête avant
    l'undefine."""

    UUID = "0f0f0f0f-1111-2222-3333-444444444444"

    def lance(self, cmd, **env_faux):
        return super().lance(cmd, **{"FAUX_UUID": self.UUID, **env_faux})

    def menu(self, entrees, methode, domaines=("vm-a",)):
        todo = TODO.__new__(TODO)
        todo.execute = mock.MagicMock()
        todo._qemu_list_vms = lambda: None
        todo._qemu_list_domains = lambda: list(domaines)
        todo._qemu_list_domains_proved = lambda: tuple(
            vm_backend.libvirt_handle(d, uuid=self.UUID) for d in domaines
        )
        with (
            mock.patch("builtins.input", side_effect=entrees),
            mock.patch("builtins.print"),
            mock.patch("script.todo.qemu_manage.bypass_menage", return_value=0),
        ):
            getattr(todo, methode)()
        return todo.execute.exec_command_live.call_args.args[0]

    def fantome(self):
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
            return self.menu(["y"], "_cleanup_ghost_domains")

    def commandes(self):
        return {
            "suppression": self.menu(["1", "n", "vm-a"], "_qemu_delete_vm"),
            "fantôme": self.fantome(),
        }

    def test_each_path_removes_the_logs_after_undefine(self):
        for chemin, cmd in self.commandes().items():
            with self.subTest(chemin):
                for nom in JOURNAUX_VM_A:
                    (self.journaux / nom).write_text("x")
                code, appels = self.lance(cmd)
                self.assertEqual(0, code)
                self.assertEqual(sorted(VOISINS), self.restants())
                undefine = [i for i, a in enumerate(appels) if " undefine " in a]
                retrait = [i for i, a in enumerate(appels) if "sudo sh -c" in a]
                self.assertTrue(undefine and retrait, appels)
                self.assertLess(max(undefine), min(retrait))

    def test_a_failed_undefine_keeps_the_logs(self):
        for chemin, cmd in self.commandes().items():
            with self.subTest(chemin):
                code, _ = self.lance(cmd, FAUX_UNDEFINE_RC=1)
                self.assertNotEqual(0, code)
                self.assertEqual(sorted(JOURNAUX_VM_A + VOISINS), self.restants())

    def test_the_probe_cleanup_removes_its_logs(self):
        sonde = "erplibre-fwprobe-0a1b2c3d"
        (self.journaux / f"{sonde}.log").write_text("x")
        cmd = self.menu(["y"], "_cleanup_probe_domains", domaines=(sonde,))
        code, _ = self.lance(cmd)
        self.assertEqual(0, code)
        self.assertNotIn(f"{sonde}.log", self.restants())
        self.assertIn("vm-a.log", self.restants())


class LeNettoyageDesJournaux(unittest.TestCase):
    """L'étape du menu Nettoyer QEMU : liste, confirme, « sudo rm -f »."""

    REP = "/var/log/libvirt/qemu"

    def _nettoyer(self, reponse, domaines="vm-b\nvm-a-console\n"):
        todo = TODO.__new__(TODO)
        todo.execute = mock.Mock()
        todo._qemu_virsh_read = lambda *a: (
            domaines if a == ("list", "--all", "--name") else None
        )
        todo._qemu_find_files = lambda rep, motif: [
            (10, f"{rep}/{f}") for f in JOURNAUX_VM_A + VOISINS
        ]
        demande = mock.Mock(return_value=reponse)
        with (
            mock.patch.object(DQ, "LIBVIRT_LOG_DIR", self.REP),
            mock.patch("builtins.input", demande),
            mock.patch("sys.stdout"),
        ):
            todo._cleanup_libvirt_logs()
        cmds = [c.args[0] for c in todo.execute.exec_command_live.call_args_list]
        return cmds, demande.called

    def test_only_logs_of_undefined_domains_are_removed(self):
        cmds, _ = self._nettoyer("y")
        self.assertEqual(1, len(cmds))
        offerts = set(cmds[0].removeprefix("sudo rm -f ").split())
        # vm-a-console.log* et vm-b-console.log sont aussi les journaux
        # QEMU des domaines définis « vm-a-console » et de la console de
        # « vm-b » : gardés.
        attendus = {
            f"{self.REP}/{f}"
            for f in (
                "vm-a.log",
                "vm-a.log.1",
                "vm-a.log.2.gz",
                "vm-ab.log",
                "vm-a.log.1.log",
            )
        }
        self.assertEqual(attendus, offerts)

    def test_refusal_runs_nothing(self):
        self.assertEqual(([], True), self._nettoyer("n"))

    def test_an_unreadable_domain_list_asks_nothing(self):
        self.assertEqual(([], False), self._nettoyer("y", domaines=None))

    def test_nothing_orphan_asks_nothing(self):
        tous = "vm-a\nvm-ab\nvm-b\nvm-a.log.1\n"
        self.assertEqual(([], False), self._nettoyer("y", domaines=tous))

    def test_the_cleanup_menu_runs_this_step(self):
        todo = TODO.__new__(TODO)
        todo._qemu_list_domains = lambda: []
        todo._qemu_find_files = lambda *a: []
        todo._qemu_split_orphans = lambda orphelins: ([], [])
        for etape in (
            "_cleanup_ghost_domains",
            "_cleanup_probe_domains",
            "_cleanup_virtinst_dirs",
            "_cleanup_libvirt_logs",
            "_cleanup_delete_files",
            "_cleanup_ssh_config",
            "_cleanup_stale_leases",
        ):
            setattr(todo, etape, mock.Mock())
        with mock.patch("sys.stdout"):
            todo._qemu_cleanup()
        todo._cleanup_libvirt_logs.assert_called_once_with()


class TestRetirerUneEntreeSansEmporterSaVoisine(unittest.TestCase):
    """Une ligne « Host » peut porter PLUSIEURS noms, qui partagent un corps.

    Le retrait était bâti sur « ^Host <nom> » suivi d'une fin de ligne : il
    exigeait que le nom soit SEUL. Une entrée « Host a b » était donc
    annoncée orpheline, confirmée, et jamais retirée — sous un « nettoyage
    fait » sur un fichier intact.

    Et l'inverse compte autant : retirer le bloc entier parce qu'UN de ses
    noms est orphelin emporterait les autres, qui mènent encore quelque
    part. On nomme, on n'efface pas.
    """

    CONFIG = (
        "Host erplibre-a erplibre-b\n"
        "    HostName 192.0.2.10\n"
        "    User erplibre\n"
        "\n"
        "Host erplibre-c\n"
        "    HostName 192.0.2.11\n"
        "\n"
        "Host *\n"
        "    ServerAliveInterval 30\n"
    )

    def sans(self, *noms):
        return qemu_manage.ssh_config_without(self.CONFIG, list(noms))

    def noms(self, contenu):
        return set(qemu_manage.parse_ssh_blocks(contenu))

    def test_a_shared_line_actually_loses_the_name_asked_for(self):
        """Le défaut lui-même : rien ne partait."""
        self.assertNotIn("erplibre-a", self.noms(self.sans("erplibre-a")))

    def test_its_neighbour_on_the_same_line_stays(self):
        reste = self.sans("erplibre-a")
        self.assertIn("erplibre-b", self.noms(reste))
        # Le CORPS reste avec elle : une entrée sans HostName ne mène nulle
        # part, et l'aurait perdue sans le dire.
        self.assertIn("192.0.2.10", reste)

    def test_the_block_goes_only_when_no_name_is_left(self):
        reste = self.sans("erplibre-a", "erplibre-b")
        self.assertNotIn("192.0.2.10", reste)
        self.assertIn("erplibre-c", self.noms(reste))

    def test_a_lone_entry_still_goes_whole(self):
        """Contrôle : le cas simple ne doit pas régresser."""
        reste = self.sans("erplibre-c")
        self.assertNotIn("192.0.2.11", reste)

    def test_patterns_are_never_touched(self):
        """« Host * » est une règle, pas une machine : elle porte souvent
        les options de tout le fichier."""
        reste = self.sans("erplibre-a", "erplibre-b", "erplibre-c")
        self.assertIn("Host *", reste)
        self.assertIn("ServerAliveInterval", reste)

    def test_asking_for_nothing_changes_nothing(self):
        """Contrôle positif : tout effacer passerait les autres."""
        self.assertEqual(self.CONFIG, self.sans())


if __name__ == "__main__":
    unittest.main(verbosity=2)
