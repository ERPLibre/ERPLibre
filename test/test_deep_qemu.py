#!/usr/bin/env python3
# © 2026 TechnoLibre (http://www.technolibre.ca)
# License AGPL-3.0 or later (http://www.gnu.org/licenses/agpl)
"""Le test long QEMU-dans-QEMU, et le garde qui donne un sens à sa mesure.

`deploy_qemu.py` n'échoue PAS quand KVM manque : il pose « --virt-type qemu »
et crée une VM entièrement émulée, sept minutes et demie de démarrage, sans
qu'aucun code de retour ne le dise. Une descente qui ne le vérifierait pas
irait plus « profond » en mesurant de la TCG empilée — un chiffre plus
flatteur, et faux.

Ces tests-ci ne créent aucune machine : ils lisent des sorties de `virsh` et de
`/sys` telles qu'elles arrivent vraiment, et vérifient ce qu'on en conclut.
"""

import builtins
import contextlib
import io
import json
import os
import shutil
import sys
import tempfile
import unittest
from unittest import mock

RACINE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, RACINE)
sys.path.insert(0, os.path.join(RACINE, "long_test"))
sys.argv = ["todo.py"]

import deep_qemu  # noqa: E402


class TestLireCeQueVirshEcrit(unittest.TestCase):
    """La forme exacte de ce que virsh écrit — en-tête, colonnes, masque ;
    l'adresse et la MAC sont inventées."""

    def test_the_address_table_has_a_header_and_a_mask(self):
        vrai = (
            " Name       MAC address          Protocol     Address\n"
            "----------------------------------------------------------\n"
            " vnet3      52:54:00:00:00:01    ipv4         192.0.2.118/24\n"
        )
        self.assertEqual(deep_qemu.parse_domifaddr(vrai), "192.0.2.118")

    def test_a_domain_without_a_lease_yet_gives_nothing(self):
        vide = (
            " Name       MAC address          Protocol     Address\n"
            "----------------------------------------------------------\n"
            " vnet0      52:54:00:aa:bb:cc    N/A          N/A\n"
        )
        self.assertEqual(deep_qemu.parse_domifaddr(vide), "")
        self.assertEqual(deep_qemu.parse_domifaddr(""), "")
        self.assertEqual(deep_qemu.parse_domifaddr(None), "")

    def test_an_emulated_domain_is_recognised(self):
        emule = "<domain type='qemu' id='3'>\n  <name>deep-qemu-2</name>\n"
        self.assertEqual(deep_qemu.parse_domaine(emule)["type"], "qemu")

    def test_an_accelerated_domain_and_its_cpu_mode(self):
        vrai = (
            "<domain type='kvm' id='3'>\n"
            "  <name>deep-qemu-2</name>\n"
            "  <cpu mode='host-passthrough' check='none' migratable='on'/>\n"
        )
        vu = deep_qemu.parse_domaine(vrai)
        self.assertEqual(vu["type"], "kvm")
        self.assertEqual(vu["cpu"], "host-passthrough")

    def test_an_unreadable_dumpxml_claims_nothing(self):
        vu = deep_qemu.parse_domaine("error: failed to get domain")
        self.assertEqual(vu["type"], "")
        self.assertEqual(vu["cpu"], "")
        self.assertEqual(vu["uuid"], "")

    def test_the_proof_is_read_from_the_same_description(self):
        """Elle était JETÉE : cette description est lue de toute façon, et
        un nom de domaine se réemploie là où un UUID naît et meurt avec la
        machine."""
        vrai = (
            "<domain type='kvm' id='3'>\n"
            "  <name>deep-qemu-2</name>\n"
            "  <uuid>aaaaaaaa-1111-2222-3333-444444444444</uuid>\n"
        )
        self.assertEqual(
            "aaaaaaaa-1111-2222-3333-444444444444",
            deep_qemu.parse_domaine(vrai)["uuid"],
        )

    def test_the_name_is_never_mistaken_for_the_proof(self):
        """« <name> » est le frère immédiat de « <uuid> » : un motif trop
        large prendrait l'un pour l'autre."""
        vrai = "<domain type='kvm'>\n  <name>deep-qemu-2</name>\n"
        self.assertEqual("", deep_qemu.parse_domaine(vrai)["uuid"])

    def test_the_created_level_records_the_proof_and_not_the_name(self):
        """La création demande un parent vivant : l'invariant se tient donc
        sur l'ARBRE. Sans lui, l'identité redevient le nom et la
        destruction n'a plus rien à comparer — sans qu'aucune épreuve
        tombe, puisqu'un rapport sans UUID reste défaisable exprès."""
        import ast
        import os

        chemin = os.path.join(
            os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
            "long_test",
            "deep_qemu.py",
        )
        with open(chemin, encoding="utf-8") as fichier:
            arbre = ast.parse(fichier.read())
        corps = [
            noeud
            for noeud in ast.walk(arbre)
            if isinstance(noeud, ast.FunctionDef) and noeud.name == "creer_enfant"
        ]
        self.assertEqual(1, len(corps), "creer_enfant introuvable")
        rendus = [
            noeud
            for noeud in ast.walk(corps[0])
            if isinstance(noeud, ast.Return)
            and isinstance(noeud.value, ast.Tuple)
            and any(
                isinstance(n, ast.Constant) and n.value == "uuid"
                for n in ast.walk(noeud.value)
            )
        ]
        self.assertEqual(1, len(rendus), "l'identité rendue n'est pas l'UUID")


class TestUnEtageQuiNeSaitPasHeberger(unittest.TestCase):
    """Ce qui n'a pas été lu vaut NON.

    Si /sys/module/kvm_amd/parameters/nested n'existe pas, c'est que le module
    n'est pas chargé — et l'étage suivant serait émulé. Traiter l'absence
    comme un oui rendrait le contrôle décoratif."""

    def test_a_missing_nested_line_is_not_a_yes(self):
        vu = deep_qemu.parse_controle("KVM=oui\nDISQUE=120G\n")
        self.assertTrue(vu["kvm"])
        self.assertFalse(vu["nested"])
        self.assertEqual(vu["disque_go"], 120)

    def test_both_spellings_of_yes_are_accepted(self):
        for valeur in ("Y", "1"):
            with self.subTest(valeur=valeur):
                vu = deep_qemu.parse_controle(f"KVM=oui\nNESTED={valeur}\n")
                self.assertTrue(vu["nested"])

    def test_nested_off_is_read_as_off(self):
        for valeur in ("N", "0"):
            with self.subTest(valeur=valeur):
                vu = deep_qemu.parse_controle(f"KVM=oui\nNESTED={valeur}\n")
                self.assertFalse(vu["nested"])

    def test_no_kvm_device_at_all(self):
        vu = deep_qemu.parse_controle("KVM=non\nNESTED=Y\nDISQUE=50G\n")
        self.assertFalse(vu["kvm"])

    def test_an_empty_answer_asserts_nothing(self):
        vu = deep_qemu.parse_controle("")
        self.assertFalse(vu["kvm"])
        self.assertFalse(vu["nested"])
        self.assertEqual(vu["disque_go"], 0)

    def test_the_probe_is_written_for_dash(self):
        """/bin/sh est dash sur Debian : « set -o pipefail » y répond
        « Illegal option » et sort à la première ligne."""
        for interdit in ("[[", "pipefail", "$(", "&&\n"):
            self.assertNotIn(interdit, deep_qemu.CONTROLE_CMD, interdit)


class TestLesListesAptAvantToute(unittest.TestCase):
    """Sur une VM qui vient de démarrer, les listes apt peuvent ne porter que
    « bookworm-security » : « --setup-host » échouerait alors en ZÉRO seconde
    sur « Unable to locate package qemu-system-x86 », alors que le paquet
    existe, et qu'un apt-get update complète les listes d'un coup.

    Le message parlait de paquets introuvables, pas de listes vides : c'est
    exactement le genre de diagnostic qui envoie chercher au mauvais endroit.
    """

    def setUp(self):
        self.d = deep_qemu.Descente.__new__(deep_qemu.Descente)
        self.d.dry_run = False
        self.d.journal = None
        self.d.niveau_courant = 1
        self.d._envoyer_cli = lambda hote: True
        self.faits = []

    def _repond(self, code_apt=0):
        def executer(hote, cmd, delai, etiquette="", **k):
            self.faits.append(etiquette)
            if etiquette == "apt-get update":
                return code_apt, ""
            return 0, ""

        self.d.executer = executer

    def test_the_lists_are_refreshed_before_the_install(self):
        self._repond()
        with contextlib.redirect_stdout(io.StringIO()):
            self.assertTrue(self.d.installer({"target": "h"}))
        self.assertEqual(self.faits, ["apt-get update", "deploy_qemu --setup-host"])

    def test_an_apt_lock_that_never_lets_go_stops_the_level(self):
        """Installer sur des listes vides donnerait « paquet introuvable » —
        un diagnostic qui envoie chercher au mauvais endroit."""
        self._repond(code_apt=1)
        with contextlib.redirect_stdout(io.StringIO()) as sortie:
            self.assertFalse(self.d.installer({"target": "h"}))
        self.assertIn("verrou reste tenu", sortie.getvalue())
        self.assertNotIn("deploy_qemu --setup-host", self.faits)

    def test_the_daily_timers_are_stopped_first(self):
        """apt-daily tient le verrou des listes au premier démarrage.
        install_proxmox.sh a la même parade, et pour la même raison."""
        self.assertIn("apt-daily.timer", deep_qemu.PREPARE_APT_CMD)
        self.assertIn("apt-daily.service", deep_qemu.PREPARE_APT_CMD)

    def test_it_retries_rather_than_giving_up_at_once(self):
        self.assertIn("while", deep_qemu.PREPARE_APT_CMD)
        self.assertIn("sleep", deep_qemu.PREPARE_APT_CMD)

    def test_the_apt_probe_is_written_for_dash(self):
        for interdit in ("[[", "pipefail", "seq "):
            self.assertNotIn(interdit, deep_qemu.PREPARE_APT_CMD, interdit)


class TestChaqueEtageSonSousReseau(unittest.TestCase):
    """Le « default » de libvirt sert 192.168.122.0/24 à TOUS les étages.

    Un étage dont l'adresse, en 192.168.122.x, est servie par le « default »
    de son parent voit son propre « net-start default » refusé net :

        error: internal error: Network is already in use by interface enp1s0

    Un invité qui vit DANS un réseau ne peut pas servir le même."""

    def test_two_levels_never_share_a_subnet(self):
        vus = [deep_qemu.cidr_pour(p) for p in range(1, 11)]
        self.assertEqual(len(set(vus)), 10, vus)

    def test_it_avoids_libvirts_own_and_the_hosts(self):
        """122 est celui de libvirt, 123 celui de la machine où ce test a été
        écrit : tomber sur l'un ou l'autre recréerait la collision."""
        for profondeur in range(1, 11):
            prefixe = deep_qemu.cidr_pour(profondeur)
            self.assertNotIn(prefixe, ("192.168.122", "192.168.123"))

    def test_the_subnet_is_derived_not_drawn(self):
        # Deux appels pour la même profondeur donnent le même : rien de tiré
        # au hasard, sinon --detruire et le diagnostic ne se retrouveraient pas.
        self.assertEqual(deep_qemu.cidr_pour(3), deep_qemu.cidr_pour(3))

    def test_a_depth_of_zero_or_less_still_gives_a_subnet(self):
        for profondeur in (0, -1):
            self.assertTrue(deep_qemu.cidr_pour(profondeur).startswith("192."))

    def test_the_network_xml_is_one_line(self):
        """Elle traverse deux couches de quoting pour atterrir dans dash : un
        heredoc n'y survivrait pas."""
        xml = deep_qemu.reseau_xml("192.168.131")
        self.assertNotIn("\n", xml)
        self.assertIn("<name>default</name>", xml)
        self.assertIn("192.168.131.1", xml)
        self.assertIn("mode='nat'", xml)

    def test_the_dhcp_range_lives_in_its_own_subnet(self):
        xml = deep_qemu.reseau_xml("192.168.137")
        self.assertIn("start='192.168.137.10'", xml)
        self.assertIn("end='192.168.137.200'", xml)
        # Et la passerelle n'est pas dans la plage servie.
        self.assertIn("address='192.168.137.1'", xml)

    def test_the_level_redefines_before_starting(self):
        """« net-start » sur un réseau dont le sous-réseau collisionne échoue :
        il faut le REDÉFINIR, pas seulement le démarrer."""
        faits = []
        d = deep_qemu.Descente.__new__(deep_qemu.Descente)
        d.dry_run = False
        d.journal = None
        d.niveau_courant = 2
        d.profondeur_racine = 0

        def executer(hote, cmd, delai, etiquette="", **k):
            faits.append(cmd)
            return 0, "NET: Active:  yes\nUNITE:active\n"

        d.executer = executer
        with contextlib.redirect_stdout(io.StringIO()) as sortie:
            self.assertTrue(d.remettre_debout({"target": "h"}))
        pose = faits[0]
        self.assertLess(pose.index("net-undefine"), pose.index("net-define"))
        self.assertLess(pose.index("net-define"), pose.index("net-start"))
        # Le sous-réseau de CET étage, pas un autre.
        self.assertIn("192.168.132", pose)
        self.assertIn("192.168.132.0/24", sortie.getvalue())

    def test_a_borrowed_root_shifts_every_subnet(self):
        """Partir d'une racine déjà au troisième étage : le premier enfant est
        au quatrième, et doit prendre le sous-réseau du quatrième."""
        faits = []
        d = deep_qemu.Descente.__new__(deep_qemu.Descente)
        d.dry_run = False
        d.journal = None
        d.niveau_courant = 1
        d.profondeur_racine = 3
        d.executer = lambda h, c, delai, e="", **k: (
            faits.append(c) or (0, "NET: Active:  yes\nUNITE:active\n")
        )
        with contextlib.redirect_stdout(io.StringIO()):
            d.remettre_debout({"target": "h"})
        self.assertIn(deep_qemu.cidr_pour(4), faits[0])


class TestLeControleArreteLaDescente(unittest.TestCase):
    """Un étage sans KVM ne casse pas : il bascule en émulation et continue.
    C'est ce silence-là que le contrôle doit rompre."""

    def setUp(self):
        self.d = deep_qemu.Descente.__new__(deep_qemu.Descente)
        self.d.dry_run = False
        self.d.journal = None
        self.d.niveau_courant = 2

    def _repond(self, sortie, code=0):
        self.d.executer = lambda h, c, delai, etiquette="", **k: (code, sortie)

    def test_a_level_without_kvm_stops_the_descent(self):
        self._repond("KVM=non\nNESTED=Y\nDISQUE=90G\n")
        with contextlib.redirect_stdout(io.StringIO()) as sortie:
            self.assertFalse(self.d.controler({"target": "h"}))
        self.assertIn("serait ÉMULÉ", sortie.getvalue())

    def test_a_level_without_nesting_stops_the_descent(self):
        self._repond("KVM=oui\nNESTED=N\nDISQUE=90G\n")
        with contextlib.redirect_stdout(io.StringIO()) as sortie:
            self.assertFalse(self.d.controler({"target": "h"}))
        self.assertIn("imbriquée absente", sortie.getvalue())

    def test_an_unreadable_probe_concludes_nothing(self):
        # Une lecture qui échoue ne dit pas « pas de KVM » : elle ne dit rien.
        self._repond("", code=255)
        with contextlib.redirect_stdout(io.StringIO()) as sortie:
            self.assertFalse(self.d.controler({"target": "h"}))
        self.assertIn("illisible", sortie.getvalue())

    def test_a_healthy_level_passes(self):
        """Le contrôle NÉGATIF : sans lui, ce garde interdirait toute
        descente."""
        self._repond("KVM=oui\nNESTED=Y\nDISQUE=90G\n")
        with contextlib.redirect_stdout(io.StringIO()):
            self.assertTrue(self.d.controler({"target": "h"}))


class TestUneVmEmuleeNestPasUneMesure(unittest.TestCase):
    """« deploy_qemu » rend 0 en créant une VM émulée. La descente doit s'en
    apercevoir à la création, pas après sept minutes de démarrage."""

    def setUp(self):
        self.d = deep_qemu.Descente.__new__(deep_qemu.Descente)
        self.d.dry_run = False
        self.d.journal = None
        self.d.niveau_courant = 2
        self.d._envoyer_cli = lambda hote: True

    def _machine(self, xml, adresse="10.0.0.9"):
        """Chaque test une seule chose : l'attente du bail est bouchonnée ici,
        elle a sa propre classe. Sans ce bouchon, un enfant sans adresse
        faisait tourner la vraie boucle d'attente — des heures."""

        def executer(hote, cmd, delai, etiquette="", **k):
            if "dumpxml" in cmd:
                return 0, xml
            return 0, ""

        self.d.executer = executer
        self.d.attendre_adresse = lambda parent, nom: adresse

    def test_an_emulated_child_is_refused(self):
        self._machine("<domain type='qemu' id='1'><name>x</name>")
        with contextlib.redirect_stdout(io.StringIO()) as sortie:
            identite, adresse = self.d.creer_enfant(
                {"target": "p"},
                2,
                {"vcpu": 2, "ram": 2048, "disque": 20},
                ("default",),
            )
        self.assertIsNone(identite)
        self.assertIsNone(adresse)
        self.assertIn("ÉMULÉE", sortie.getvalue())

    def test_an_accelerated_child_is_kept(self):
        self._machine(
            "<domain type='kvm' id='1'><name>x</name><cpu mode='host-passthrough'/>"
        )
        with contextlib.redirect_stdout(io.StringIO()):
            identite, adresse = self.d.creer_enfant(
                {"target": "p"},
                2,
                {"vcpu": 2, "ram": 2048, "disque": 20},
                ("default",),
            )
        self.assertEqual(identite, "deep-qemu-2")
        self.assertEqual(adresse, "10.0.0.9")

    def test_the_identity_is_noted_before_anything_is_created(self):
        """Une création échouée à mi-chemin laisserait sinon une machine que
        le rapport ne nomme nulle part — et que --detruire ne peut pas
        défaire."""
        vus = []
        self._machine("<domain type='qemu'>")
        with contextlib.redirect_stdout(io.StringIO()):
            self.d.creer_enfant(
                {"target": "p"},
                4,
                {"vcpu": 2, "ram": 2048, "disque": 20},
                ("default",),
                noter=vus.append,
            )
        # Notée, alors même que la création a été REFUSÉE ensuite.
        self.assertEqual(vus, ["deep-qemu-4"])

    def test_a_child_without_an_address_is_refused(self):
        self._machine("<domain type='kvm'>", adresse="")
        with contextlib.redirect_stdout(io.StringIO()) as sortie:
            identite, _a = self.d.creer_enfant(
                {"target": "p"},
                2,
                {"vcpu": 2, "ram": 2048, "disque": 20},
                ("default",),
            )
        self.assertIsNone(identite)
        self.assertIn("sans adresse", sortie.getvalue())


class TestLeBailSeFaitAttendre(unittest.TestCase):
    """Un domaine créé, en type='kvm', peut n'avoir encore aucune adresse :
    « domifaddr » ne rend rien tant que l'invité n'a pas demandé son bail.
    Plus l'étage est profond, plus il démarre lentement, et c'est justement
    ce qu'on mesure.

    `deploy_qemu` attend lui-même l'adresse puis rend 0 quand il ne l'a pas
    trouvée : son code de sortie ne prouve rien ici non plus."""

    def setUp(self):
        self.d = deep_qemu.Descente.__new__(deep_qemu.Descente)
        self.d.dry_run = False
        self.d.journal = None
        self.d.niveau_courant = 3
        self.d.profondeur_racine = 0
        vrai = deep_qemu.time.sleep
        deep_qemu.time.sleep = lambda _s: None
        self.addCleanup(setattr, deep_qemu.time, "sleep", vrai)

    def test_it_retries_until_the_lease_appears(self):
        tours = {"n": 0}

        def executer(hote, cmd, delai, etiquette="", **k):
            tours["n"] += 1
            if tours["n"] < 3:
                return 0, " x y N/A N/A"
            return 0, " vnet0 52:54:00:aa:bb:cc ipv4 192.168.133.42/24"

        self.d.executer = executer
        with contextlib.redirect_stdout(io.StringIO()):
            self.assertEqual(
                self.d.attendre_adresse({"target": "p"}, "deep-qemu-3"),
                "192.168.133.42",
            )
        self.assertEqual(tours["n"], 3)

    def test_a_single_probe_would_have_missed_it(self):
        """Le contrôle qui dit pourquoi la boucle existe : au premier tour, il
        n'y a rien à lire.

        Borné DANS la sonde plutôt qu'en détournant l'horloge : détourner
        time.time détourne aussi celle d'unittest, et le test ne finissait
        plus. Vécu il y a dix minutes.
        """
        tours = {"n": 0}

        def executer(hote, cmd, delai, etiquette="", **k):
            tours["n"] += 1
            if tours["n"] > 4:
                raise AssertionError("sondé sans fin")
            return 0, " x y N/A N/A"

        self.d.executer = executer
        with contextlib.redirect_stdout(io.StringIO()):
            with self.assertRaises(AssertionError):
                self.d.attendre_adresse({"target": "p"}, "deep-qemu-3")
        # Plusieurs tours, pas un seul : c'est tout l'objet de la boucle.
        self.assertGreater(tours["n"], 1)

    def test_the_wait_grows_with_the_depth(self):
        """Le budget est celui du ssh à cet étage : un invité au quatrième
        démarre des dizaines de fois plus lentement qu'au premier."""
        self.d.niveau_courant = 1
        court = self.d.delai("ssh")
        self.d.niveau_courant = 4
        self.assertGreater(self.d.delai("ssh"), court)


class TestNeDetruireQueLeSien(unittest.TestCase):
    """« virsh undefine --remove-all-storage » efface un disque pour de bon.

    Le nom ADRESSE, l'UUID PROUVE. Entre l'écriture d'un rapport et son
    défaisage, une autre machine peut avoir pris ce nom : le nom seul ne
    dit alors rien de ce qu'on détruit.
    """

    # Preuves inventées.
    UUID_A = "aaaaaaaa-1111-2222-3333-444444444444"
    UUID_B = "bbbbbbbb-1111-2222-3333-444444444444"

    def setUp(self):
        self.vrai = deep_qemu.pve.run
        self.addCleanup(setattr, deep_qemu.pve, "run", self.vrai)
        self.lances = []

    def _parent_avec(self, par_nom):
        """par_nom : {nom: uuid}. Un uuid vide simule une lecture cassée."""

        def faux(hote, remote, timeout=120):
            self.lances.append(remote)
            if "list --all" in remote:
                lignes = [f"{uuid} {nom}".strip() for nom, uuid in par_nom.items()]
                return 0, "\n".join(lignes) + "\n"
            return 0, ""

        deep_qemu.pve.run = faux

    def _detruire(self, identite, nom="deep-qemu-2"):
        with contextlib.redirect_stdout(io.StringIO()) as sortie:
            res = deep_qemu.detruire_une("p", identite, nom, None)
        return res, sortie.getvalue()

    def _destructeurs(self):
        return [c for c in self.lances if "destroy" in c or "undefine" in c]

    def test_a_name_that_merely_contains_ours_is_left_alone(self):
        self._parent_avec({"deep-qemu-lab": self.UUID_A, "autre": self.UUID_B})
        res, _vu = self._detruire(self.UUID_A)
        self.assertTrue(res)  # absente, donc rien à faire
        self.assertEqual([], self._destructeurs())

    def test_our_own_machine_is_stopped_then_undefined(self):
        self._parent_avec({"deep-qemu-2": self.UUID_A})
        res, _vu = self._detruire(self.UUID_A)
        self.assertTrue(res)
        ordre = self._destructeurs()
        self.assertEqual(len(ordre), 2)
        self.assertIn("destroy", ordre[0])
        self.assertIn("--remove-all-storage", ordre[1])

    def test_a_borrowed_parent_is_joined_by_the_host_it_is_given(self):
        """Le nœud emprunté se joint par le dict que rend joindre_racine :
        son rebond, et sudo déduit — pas « sudo » supposé, sans rebond."""
        vus = []

        def faux(hote, remote, timeout=120):
            vus.append((hote["target"], hote["sudo"], hote["jump"]))
            if "list --all" in remote:
                return 0, f"{self.UUID_A} deep-qemu-1\n"
            return 0, ""

        deep_qemu.pve.run = faux
        hote = {"target": "noeud-invente-hote", "sudo": "", "jump": "rebond-invente"}
        with contextlib.redirect_stdout(io.StringIO()):
            res = deep_qemu.detruire_une(
                "noeud-invente-hote", self.UUID_A, "deep-qemu-1", None, hote=hote
            )
        self.assertTrue(res)
        self.assertEqual(set(vus), {("noeud-invente-hote", "", "rebond-invente")})

    def test_the_logs_go_after_a_successful_undefine(self):
        self._parent_avec({"deep-qemu-2": self.UUID_A})
        self._detruire(self.UUID_A)
        undefine = [i for i, c in enumerate(self.lances) if "undefine" in c]
        journaux = [
            i
            for i, c in enumerate(self.lances)
            if "sh -c" in c and "/var/log/libvirt/qemu deep-qemu-2" in c
        ]
        self.assertTrue(undefine and journaux, self.lances)
        self.assertLess(max(undefine), min(journaux))

    def test_a_failed_undefine_keeps_the_logs(self):
        def faux(hote, remote, timeout=120):
            self.lances.append(remote)
            if "list --all" in remote:
                return 0, f"{self.UUID_A} deep-qemu-2\n"
            return (1, "") if "undefine" in remote else (0, "")

        deep_qemu.pve.run = faux
        res, _vu = self._detruire(self.UUID_A)
        self.assertFalse(res)
        self.assertFalse([c for c in self.lances if "/var/log/libvirt" in c])

    def test_a_name_taken_over_since_the_report_is_refused(self):
        """LE cas que le nom seul ne voyait pas : la machine porte bien ce
        nom, et ce n'est plus la nôtre."""
        self._parent_avec({"deep-qemu-2": self.UUID_B})
        res, vu = self._detruire(self.UUID_A)
        self.assertFalse(res)
        self.assertEqual([], self._destructeurs())
        self.assertIn("rien touché", vu)

    def test_an_older_report_without_a_uuid_stays_undoable(self):
        """Les rapports écrits avant portent le NOM comme identité : les
        refuser rendrait indéfaisable ce qu'ils décrivent."""
        self._parent_avec({"deep-qemu-2": self.UUID_A})
        res, vu = self._detruire("deep-qemu-2")
        self.assertTrue(res)
        self.assertEqual(2, len(self._destructeurs()))
        self.assertIn("sans UUID", vu)

    def test_the_listing_asks_for_the_proof(self):
        """Sans « --uuid », il n'y a rien à comparer."""
        self._parent_avec({"deep-qemu-2": self.UUID_A})
        self._detruire(self.UUID_A)
        listes = [c for c in self.lances if "list --all" in c]
        self.assertTrue(listes)
        self.assertIn("--uuid", listes[0])

    def test_an_unreachable_parent_touches_nothing(self):
        deep_qemu.pve.run = lambda h, r, t=120: (255, "")
        with contextlib.redirect_stdout(io.StringIO()) as sortie:
            self.assertFalse(
                deep_qemu.detruire_une("p", "deep-qemu-2", "deep-qemu-2", None)
            )
        self.assertIn("rien touché", sortie.getvalue())


class TestUnNomPrisNestPasNote(unittest.TestCase):
    """Un étage QEMU s'adresse par le nom de son domaine. Noté alors qu'un
    domaine le porte déjà chez le parent, il ferait désigner par le rapport
    une machine que la course n'a pas créée, et detruire_une, qui cherche par
    le nom, l'effacerait avec ses disques.

    Le dumpxml bouchonné ne porte pas d'UUID : l'identité notée est alors le
    nom, et seul le nom libre garde la destruction.

    Les rapports sont écrits par le VRAI parcourir avec le vrai creer_enfant ;
    seuls les appels aux machines sont bouchonnés. Le défaire est le vrai
    detruire."""

    NOEUD = "noeud-invente-qemu"

    def setUp(self):
        import descente

        self.moteur = descente
        self.maison = tempfile.mkdtemp(prefix="longtest-qemu-")
        self.addCleanup(shutil.rmtree, self.maison, ignore_errors=True)
        self.dossier = os.path.join(self.maison, ".erplibre/longtest")
        os.makedirs(self.dossier)
        environ = mock.patch.dict(os.environ, {"HOME": self.maison})
        environ.start()
        self.addCleanup(environ.stop)
        for nom in ("autre_descente", "retirer_alias"):
            self.addCleanup(setattr, descente, nom, getattr(descente, nom))
        self.addCleanup(setattr, descente.subprocess, "run", descente.subprocess.run)
        self.addCleanup(setattr, deep_qemu.pve, "run", deep_qemu.pve.run)
        self.addCleanup(setattr, builtins, "input", builtins.input)
        descente.autre_descente = lambda: []
        descente.retirer_alias = lambda *a, **k: None
        builtins.input = lambda prompt="": "OUI"
        self.locales = []
        descente.subprocess.run = lambda argv, *a, **k: self.locales.append(argv)
        deep_qemu.pve.run = self._faux_distant
        # Les domaines de chaque machine, par alias : ce que « virsh list »
        # y montre, et ce que deploy_qemu refuse de recréer.
        self.domaines = {}
        self.distantes = []
        self.deployes = []

    def _faux_distant(self, hote, remote, timeout=120):
        self.distantes.append((hote["target"], remote))
        if remote == "id -u":
            return 0, "0\n"
        # Des lignes sans UUID : la liste reste lisible avec ou sans
        # « --uuid », un nom sans preuve y garde son entrée.
        if "list --all" in remote:
            return 0, "".join(n + "\n" for n in self.domaines.get(hote["target"], []))
        return 0, ""

    def _course(self, numero, liste_illisible=False):
        plan = {
            "demandee": 2,
            "atteignable": 2,
            "arret": None,
            "plafonds": {},
            "niveaux": [
                {"niveau": n, "vcpu": 2, "ram": 2048, "disque": 20} for n in (1, 2)
            ],
        }
        chemin = os.path.join(self.dossier, f"deep-qemu-2099010{numero}-000000.json")
        racine = {"target": self.NOEUD, "sudo": "", "jump": ""}
        d = deep_qemu.Descente(plan, None, False, chemin, racine, 1)
        d.preparer_parent = lambda parent: ("default",)
        d._envoyer_cli = lambda hote: True

        def executer(hote, remote, delai, etiquette, montrer=False):
            presents = self.domaines.setdefault(hote["target"], [])
            if etiquette == "domaines":
                if liste_illisible:
                    return 255, "ssh: connect to host: Connection timed out"
                return 0, "".join(n + "\n" for n in presents)
            if etiquette == "deploy_qemu":
                nom = remote.split("--name ")[1].split()[0]
                if nom in presents:
                    return 1, f"Le domaine « {nom} » existe déjà"
                presents.append(nom)
                self.deployes.append((hote["target"], nom))
                return 0, ""
            if etiquette == "dumpxml":
                return 0, "<domain type='kvm'><cpu mode='host-passthrough'/>"
            return 0, ""

        d.executer = executer
        d.attendre_adresse = lambda parent, nom: "adresse-inventee"
        d.ecrire_alias = lambda *a, **k: None
        d.attendre_ssh = lambda *a, **k: 1
        for crochet in (
            "installer",
            "redemarrer_et_verifier",
            "preparer_systeme",
            "remettre_debout",
            "controler",
        ):
            setattr(d, crochet, lambda *a, **k: True)
        with contextlib.redirect_stdout(io.StringIO()):
            rapport = d.parcourir()
        with open(chemin, "w", encoding="utf-8") as fh:
            json.dump(rapport, fh)
        return json.loads(json.dumps(rapport))

    def _detruire(self):
        with contextlib.redirect_stdout(io.StringIO()) as sortie:
            code = self.moteur.detruire(deep_qemu.FAMILLE, None)
        return code, sortie.getvalue()

    def _noms(self, numero):
        """[(hôte, domaine)] que la course `numero` crée : son étiquette vient
        de l'horodatage de son rapport, « 2099010<numero>-000000 »."""
        base = f"{deep_qemu.NOM_BASE}-2099010{numero}000000"
        return [
            (self.NOEUD, f"{base}-1"),
            (self.moteur.alias_de(self.NOEUD, f"{base}-1"), f"{base}-2"),
        ]

    def _undefine(self):
        return [(c, r) for c, r in self.distantes if " undefine " in r]

    def test_a_dry_run_reads_the_domains_and_undefines_none(self):
        self._course(1)
        with contextlib.redirect_stdout(io.StringIO()) as sortie:
            code = self.moteur.detruire(deep_qemu.FAMILLE, None, dry_run=True)
        texte = sortie.getvalue()
        self.assertEqual(code, 0, texte)
        self.assertEqual(self._undefine(), [], texte)
        self.assertIn(f"{self._noms(1)[0][1]} présent sur", texte)

    def test_two_runs_on_one_node_keep_their_own_names(self):
        """Une course gardée sur le nœud n'empêche pas la suivante : chacune
        nomme ses domaines et ses alias de son étiquette, et le défaire de
        la plus récente ne touche que les siens."""
        self._course(1)
        self._course(2)
        un, deux = self._noms(1), self._noms(2)
        self.assertEqual(self.deployes, un + deux)
        self.assertNotEqual({n for _c, n in un}, {n for _c, n in deux})
        code, texte = self._detruire()
        self.assertEqual(code, 0, texte)
        self.assertEqual([(c, r.split()[4]) for c, r in self._undefine()], deux[::-1])

    def test_a_name_already_taken_on_the_node_is_not_noted(self):
        """Un domaine porte déjà le nom que la course s'apprête à créer : elle
        n'y crée rien, ne le note pas, et son rapport ne masque pas celui de
        la course précédente."""
        self._course(1)
        self.domaines[self.NOEUD].append(self._noms(2)[0][1])
        rapport2 = self._course(2)
        self.assertEqual(len(self.deployes), 2)  # rien de plus créé
        (etage,) = rapport2["etages"]
        self.assertFalse(self.moteur.nomme_une_machine(etage), etage)
        self.assertNotIn("identite", etage)
        with contextlib.redirect_stdout(io.StringIO()):
            choisi = self.moteur.dernier_rapport(deep_qemu.OUTIL, deep_qemu.NOM_BASE)
        self.assertTrue(choisi["fichier"].endswith("20990101-000000.json"))
        # Le défaire est celui de la course 1 : l'étage imbriqué part d'abord,
        # chez son parent, puis l'étage 1 chez le nœud.
        code, texte = self._detruire()
        self.assertEqual(code, 0, texte)
        self.assertEqual(
            [(c, r.split()[4]) for c, r in self._undefine()], self._noms(1)[::-1]
        )

    def test_a_homonym_of_the_users_own_is_never_undefined(self):
        """Le nœud porte déjà un domaine de ce nom, que rien ne nomme : la
        course n'écrit rien à défaire, et le défaire ne touche à rien."""
        self.domaines[self.NOEUD] = [self._noms(1)[0][1]]
        rapport = self._course(1)
        self.assertEqual(self.deployes, [])
        self.assertFalse(
            any(self.moteur.nomme_une_machine(e) for e in rapport["etages"])
        )
        code, texte = self._detruire()
        self.assertEqual(code, 0, texte)
        self.assertIn("aucun rapport", texte)
        self.assertEqual(self._undefine(), [])
        self.assertEqual(self.locales, [])

    def test_an_unreadable_domain_list_creates_nothing(self):
        """Une liste illisible ne prouve pas que le nom est libre."""
        rapport = self._course(1, liste_illisible=True)
        self.assertEqual(self.deployes, [])
        self.assertFalse(
            any(self.moteur.nomme_une_machine(e) for e in rapport["etages"])
        )


class TestLesDeuxTestsLongsSeRessemblent(unittest.TestCase):
    """Ce qui doit être identique doit l'être, et ce qui doit différer aussi."""

    def setUp(self):
        import deep_proxmox

        self.pve, self.qemu = deep_proxmox, deep_qemu

    def test_they_share_one_engine(self):
        import descente

        for module in (self.pve, self.qemu):
            self.assertTrue(issubclass(module.Descente, descente.Descente))

    def test_every_hook_is_implemented_by_both(self):
        import descente

        crochets = (
            "preparer_parent",
            "creer_enfant",
            "installer",
            "noyau_convient",
            "remettre_debout",
            "controler",
        )
        for module in (self.pve, self.qemu):
            for crochet in crochets:
                self.assertIsNot(
                    getattr(module.Descente, crochet),
                    getattr(descente.Descente, crochet),
                    f"{module.OUTIL} n'implémente pas {crochet}",
                )

    def test_they_never_share_a_name_a_tool_or_a_report(self):
        self.assertNotEqual(self.pve.OUTIL, self.qemu.OUTIL)
        self.assertNotEqual(self.pve.NOM_BASE, self.qemu.NOM_BASE)
        self.assertNotEqual(
            self.pve.FAMILLE.detruire_une, self.qemu.FAMILLE.detruire_une
        )

    def test_the_qemu_stack_asks_for_less_disk(self):
        """Une Debian avec qemu-kvm occupe ~3 Go là où un nœud Proxmox en
        prend 5,6 — et l'image cloud que l'étage télécharge pour son enfant
        pèse plus lourd que son propre système."""
        from script.proxmox import nesting

        pve = nesting.nesting_plan(3, 28, 39000, 150)
        qemu = nesting.nesting_plan(3, 28, 39000, 150, nesting.COUTS_QEMU)
        self.assertLess(qemu["niveaux"][0]["disque"], pve["niveaux"][0]["disque"])

    def test_every_parent_keeps_room_to_breathe(self):
        """La mémoire de la pile QEMU a été DOUBLÉE après mesure, et n'est
        donc plus inférieure à celle de Proxmox : à cinq étages, l'étage 2
        avait 5 Go, hébergeait un invité de 4 Go, et il ne lui restait que
        127 Mo de libre. Ce qui compte n'est pas le plancher mais l'ÉCART —
        un parent qui ne respire pas sert mal son enfant."""
        from script.proxmox import nesting

        niveaux = nesting.nesting_plan(5, 28, 39000, 200, nesting.COUTS_QEMU)["niveaux"]
        for parent, enfant in zip(niveaux, niveaux[1:]):
            self.assertGreaterEqual(
                parent["ram"] - enfant["ram"],
                2048,
                f"étage {parent['niveau']} n'a pas 2 Go de marge",
            )


if __name__ == "__main__":
    unittest.main()
