#!/usr/bin/env python3
# © 2026 TechnoLibre (http://www.technolibre.ca)
# License AGPL-3.0 or later (http://www.gnu.org/licenses/agpl)
"""Le test long de la mémoire à chaud sur Proxmox (long_test/pve_memory.py).

Lui crée une vraie VM sur un vrai nœud ; ceux-ci tiennent sa propre
logique en quelques millisecondes, sans jamais rien envoyer au nœud :

- la table des étapes, leurs dépendances, des noms de contrôle uniques ;
- ses lectures du nœud et de l'agent invité, son contrôle de « qm create » ;
- le répondeur des invites du menu, qui refuse une invite inconnue ;
- --dry-run, « --detruire --dry-run » et --hote exigé hors --detruire ;
- le défaire : le rapport choisi, le nœud et le rebond relus du rapport,
  une VM qui porte un autre nom laissée intacte ;
- la VM au rapport avant la première commande qui la crée, aucune mémoire
  laissée en attente par une étape « revert » tombée ;
- son inscription au verrou et au menu des défaires.

Les noms, les nœuds et les valeurs sont inventés.
"""

import contextlib
import io
import json
import os
import re
import shutil
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

sys.argv = ["todo.py"]

RACINE = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(RACINE / "long_test"))
sys.path.insert(0, str(RACINE))

import pve_memory as pm  # noqa: E402

from script.todo.todo_i18n import t  # noqa: E402

SCRIPT = RACINE / "long_test" / "pve_memory.py"
NOM = "pve-mem-20260101-000000"
VMID = 4242
HOTE = {"target": "noeud-essai", "jump": "saut-essai", "sudo": "sudo "}

QM_LIST = (
    "      VMID NAME                 STATUS     MEM(MB)    BOOTDISK(GB) PID\n"
    f"      {VMID} {{nom}}  running    2048              20.00 31337\n"
)


def _mener(*args, maison, run=None, joindre=None):
    """mener() dans ce processus, sur un HOME vide, sans verrou. pve.run et
    joindre_racine sont remplacés : chaque appel est noté. Rend (code,
    sortie, commandes envoyées, nœuds joints)."""
    envoyes, joints = [], []

    def faux_run(host, remote, timeout=120):
        envoyes.append(remote)
        return run(remote) if run else (1, "")

    def faux_joindre(cible, jump=""):
        joints.append((cible, jump))
        return joindre(cible, jump) if joindre else None

    sortie = io.StringIO()
    with (
        mock.patch.dict(os.environ, {"HOME": maison}),
        mock.patch.object(pm, "autre_descente", lambda: []),
        mock.patch.object(pm.pve, "run", faux_run),
        mock.patch.object(pm, "joindre_racine", faux_joindre),
        contextlib.redirect_stdout(sortie),
    ):
        code = pm.mener(list(args))
    return code, sortie.getvalue(), envoyes, joints


class LeNom(unittest.TestCase):
    def test_the_vm_names_the_run(self):
        nom = pm.nom_vm("20260101-000000")
        self.assertEqual(nom, NOM)
        self.assertRegex(nom, r"^[a-z0-9-]+$")

    def test_no_other_long_test_shares_the_prefix(self):
        """Le défaire choisit ses rapports par ce préfixe : un autre test
        qui le porterait verrait les siens pris pour ceux-ci."""
        autres = []
        for chemin in (RACINE / "long_test").glob("*.py"):
            if chemin == SCRIPT:
                continue
            for base in re.findall(
                r'^NOM_BASE\s*=\s*"([^"]+)"', chemin.read_text(), re.M
            ):
                if base.startswith(pm.NOM_BASE) or pm.NOM_BASE.startswith(base + "-"):
                    autres.append((chemin.name, base))
        self.assertEqual(autres, [])

    def test_it_is_executable(self):
        self.assertTrue(os.access(SCRIPT, os.X_OK))


class LesEtapes(unittest.TestCase):
    def test_every_stage_has_its_function_and_dependencies(self):
        self.assertEqual(set(pm.FONCTIONS), set(pm.ETAPES))
        self.assertEqual(set(pm.DEPENDANCES), set(pm.ETAPES))
        self.assertEqual(set(pm.DESCRIPTION), set(pm.ETAPES))

    def test_a_stage_depends_only_on_earlier_ones(self):
        for rang, etape in enumerate(pm.ETAPES):
            for dep in pm.DEPENDANCES[etape]:
                with self.subTest(etape=etape, dep=dep):
                    self.assertLess(pm.ETAPES.index(dep), rang)

    def test_a_failed_dependency_blocks(self):
        verdicts = {"node": "PASSED", "deploy": "FAILED(deploy-config)"}
        self.assertEqual(pm.bloquee_par("guest", verdicts), ["deploy"])
        self.assertEqual(pm.bloquee_par("deploy", verdicts), [])

    def test_exit_code(self):
        ok = {"etape": "a", "verdict": "PASSED", "detail": ""}
        garde = {"etape": "cleanup", "verdict": "SKIPPED", "detail": "--garder"}
        saute = {"etape": "c", "verdict": "SKIPPED", "detail": "after a"}
        self.assertEqual(pm.code_sortie([ok, garde]), 0)
        self.assertEqual(pm.code_sortie([ok, saute]), 1)

    def test_check_names_are_unique_in_the_source(self):
        """Un verdict nomme un contrôle : deux contrôles du même nom ne
        diraient plus lequel est tombé. Les noms à préfixe (f-string) se
        distinguent par leur préfixe, unique à chaque appel."""
        src = SCRIPT.read_text(encoding="utf-8")
        noms = re.findall(r'course\.controle\(\s*"([a-z-]+)"', src)
        self.assertGreater(len(noms), 20)
        suffixes = {
            "piloter_menu": ("prompt",),
            "attendre_agent": ("agent",),
            "mesurer_reserve": ("reserve",),
            "attendre_memtotal": ("memtotal",),
        }
        for fonction, fins in suffixes.items():
            appels = re.findall(rf'{fonction}\(\s*course,[^"]*?"([a-z-]+)"\s*\)', src)
            self.assertTrue(appels, fonction)
            self.assertEqual(len(appels), len(set(appels)), (fonction, appels))
            noms += [f"{p}-{fin}" for p in appels for fin in fins]
        doublons = {n for n in noms if noms.count(n) > 1}
        self.assertFalse(doublons, doublons)


class LesLectures(unittest.TestCase):
    def test_the_next_vmid_among_ssh_noise(self):
        bruit = "Warning: Permanently added 'x' (ED25519) to the list of known hosts.\n"
        self.assertEqual(pm.lire_vmid(bruit + "105\n"), 105)
        self.assertEqual(pm.lire_vmid('"106"\n'), 106)
        self.assertEqual(pm.lire_vmid("no such path\n"), 0)

    def test_memtotal_read_through_the_agent(self):
        sortie = json.dumps(
            {"exitcode": 0, "exited": 1, "out-data": "MemTotal:  1945600 kB\n"}
        )
        self.assertEqual(pm.lire_memtotal_agent(sortie), 1900)
        echec = json.dumps({"exitcode": 1, "out-data": "MemTotal:  1945600 kB\n"})
        self.assertEqual(pm.lire_memtotal_agent(echec), 0)
        self.assertEqual(pm.lire_memtotal_agent("QEMU guest agent is not running"), 0)

    def test_an_unreadable_pending_is_not_an_empty_one(self):
        attente = [{"key": "memory", "value": 3072, "pending": 512}]
        self.assertEqual(pm.lire_attente(json.dumps(attente)), 512)
        self.assertEqual(pm.lire_attente(json.dumps([{"key": "memory"}])), 0)
        self.assertIsNone(pm.lire_attente("ipcc_send_rec failed"))

    def test_the_create_line_must_carry_memory_hotplug(self):
        bonne = (
            f"qm create {VMID} --name {NOM} --memory 2048 --numa 1"
            " --hotplug network,disk,usb,memory --cores 2"
        )
        self.assertTrue(pm.creation_conforme(["wget x", bonne])[0])
        for mauvaise in (
            bonne.replace(",memory", ""),
            bonne.replace("--memory 2048", "--memory 2048 --balloon 1024"),
            bonne.replace(" --numa 1", ""),
        ):
            with self.subTest(ligne=mauvaise):
                self.assertFalse(pm.creation_conforme([mauvaise])[0])


class LeRepondeur(unittest.TestCase):
    def test_the_answer_follows_the_prompt_text(self):
        vues = []
        repondre = pm.repondeur(
            [(pm.INVITE_TAILLE, "3G"), (pm.INVITE_APPLIQUER, "y")], vues
        )
        self.assertEqual(repondre(f"  {t(pm.INVITE_TAILLE)} "), "3G")
        self.assertEqual(repondre(t(pm.INVITE_APPLIQUER)), "y")
        self.assertTrue(pm.invite_vue(vues, pm.INVITE_TAILLE))
        self.assertFalse(pm.invite_vue(vues, pm.INVITE_ANNULER))

    def test_an_unknown_prompt_raises(self):
        vues = []
        repondre = pm.repondeur([(pm.INVITE_ANNULER, "y")], vues)
        with self.assertRaises(pm.InviteInattendue):
            repondre("Delete everything? (y/N): ")
        self.assertEqual(vues, ["Delete everything? (y/N): "])


class LePlan(unittest.TestCase):
    def setUp(self):
        self.maison = tempfile.mkdtemp(prefix="pve-mem-maison-")
        self.addCleanup(shutil.rmtree, self.maison, True)

    def test_dry_run_sends_nothing_to_the_node(self):
        code, sortie, envoyes, joints = _mener(
            "--hote", "noeud-essai", "--dry-run", maison=self.maison
        )
        self.assertEqual(code, 0)
        self.assertEqual((envoyes, joints), ([], []))
        for etape in pm.ETAPES:
            self.assertIn(etape, sortie)
        self.assertIn("--numa 1 --hotplug network,disk,usb,memory", sortie)
        self.assertIn("--memory 512", sortie)
        self.assertIn("rien n'a été lancé", sortie)
        rapports = list(Path(self.maison, ".erplibre/longtest").glob("*.json"))
        self.assertEqual(len(rapports), 1)
        self.assertTrue(rapports[0].name.endswith("-dryrun.json"))
        rapport = json.loads(rapports[0].read_text())
        self.assertTrue(rapport["dry_run"])
        self.assertEqual(rapport["hote"], {"target": "noeud-essai", "jump": ""})
        self.assertIsNone(rapport["vmid"])

    def test_the_node_is_required_except_to_undo(self):
        with contextlib.redirect_stderr(io.StringIO()):
            with self.assertRaises(SystemExit) as fin:
                _mener("--dry-run", maison=self.maison)
        self.assertEqual(fin.exception.code, 2)
        code, sortie, envoyes, _j = _mener(
            "--detruire", "--dry-run", maison=self.maison
        )
        self.assertEqual((code, envoyes), (0, []))
        self.assertIn("rien à faire", sortie)


class LeDefaire(unittest.TestCase):
    def setUp(self):
        self.maison = tempfile.mkdtemp(prefix="pve-mem-defaire-")
        self.addCleanup(shutil.rmtree, self.maison, True)
        self.dossier = Path(self.maison, ".erplibre/longtest")
        self.dossier.mkdir(parents=True)

    def _rapport(self, fichier, **champs):
        rapport = {
            "outil": pm.OUTIL,
            "dry_run": False,
            "pid": None,
            "hote": {"target": HOTE["target"], "jump": HOTE["jump"]},
            "vmid": None,
            "nom": "",
            "snippet": "",
        }
        rapport.update(champs)
        (self.dossier / fichier).write_text(json.dumps(rapport))
        return rapport

    def test_the_newest_own_report_with_something_left_is_chosen(self):
        self._rapport("pve-mem-20260101-000000.json", vmid=VMID, nom=NOM)
        self._rapport("pve-mem-20260102-000000.json")  # tout défait
        self._rapport("pve-mem-20260103-000000-dryrun.json", dry_run=True, vmid=1)
        self._rapport("pve-mem-20260104-000000.json", outil="autre", vmid=2)
        self._rapport("pve-mem-20260105-000000.json", pid=31337, vmid=3)
        with (
            mock.patch.object(pm, "descente_vivante", lambda pid: pid == 31337),
            contextlib.redirect_stdout(io.StringIO()),
        ):
            chemin, rapport = pm.dernier_rapport_a_defaire(str(self.dossier))
        self.assertTrue(chemin.endswith("pve-mem-20260101-000000.json"))
        self.assertEqual(rapport["vmid"], VMID)

    def test_dry_run_lists_the_node_of_the_report_and_touches_nothing(self):
        self._rapport(
            "pve-mem-20260101-000000.json",
            vmid=VMID,
            nom=NOM,
            snippet=f"local:snippets/erplibre-{VMID}.yml",
        )
        code, sortie, envoyes, joints = _mener(
            "--detruire", "--dry-run", maison=self.maison
        )
        self.assertEqual(code, 0)
        self.assertEqual((envoyes, joints), ([], []))
        self.assertIn(f"{HOTE['target']} (rebond {HOTE['jump']})", sortie)
        self.assertIn(f"{VMID} « {NOM} »", sortie)
        self.assertIn(f"erplibre-{VMID}.yml", sortie)
        self.assertIn("rien ne sera défait", sortie)

    def test_only_a_yes_in_capitals_undoes(self):
        self._rapport("pve-mem-20260101-000000.json", vmid=VMID, nom=NOM)
        with mock.patch("builtins.input", lambda *a: "oui"):
            code, sortie, envoyes, joints = _mener("--detruire", maison=self.maison)
        self.assertEqual(code, 1)
        self.assertEqual((envoyes, joints), ([], []))
        self.assertIn("annulé", sortie)

    def _defaire(self, nom_sur_le_noeud):
        """defaire() d'un rapport qui nomme VMID, NOM et son extrait, sur un
        nœud où VMID s'appelle `nom_sur_le_noeud`. Rend (restes, rapport,
        commandes envoyées avec leur hôte, nœuds joints)."""
        rapport = {
            "hote": {"target": HOTE["target"], "jump": HOTE["jump"]},
            "vmid": VMID,
            "nom": NOM,
            "snippet": f"local:snippets/erplibre-{VMID}.yml",
        }
        envoyes, joints = [], []

        def faux_run(host, remote, timeout=120):
            envoyes.append((host, remote))
            if remote == pm.CMD_LISTE:
                return 0, QM_LIST.format(nom=nom_sur_le_noeud)
            if remote == pm.cmd_statut(VMID):
                return 0, "status: stopped\n"
            return 0, ""

        def faux_joindre(cible, jump=""):
            joints.append((cible, jump))
            return dict(HOTE)

        with (
            mock.patch.object(pm.pve, "run", faux_run),
            mock.patch.object(pm, "joindre_racine", faux_joindre),
            contextlib.redirect_stdout(io.StringIO()),
        ):
            restes = pm.defaire(rapport, lambda: None, None)
        return restes, rapport, envoyes, joints

    def test_a_vmid_under_another_name_is_left_alone(self):
        restes, rapport, envoyes, joints = self._defaire("vm-de-production")
        self.assertEqual(joints, [(HOTE["target"], HOTE["jump"])])
        self.assertEqual([r for _h, r in envoyes], [pm.CMD_LISTE])
        self.assertEqual(restes, [f"VM {VMID} ({NOM})"])
        # Rien d'effacé, rien d'oublié : l'extrait peut servir à l'autre VM.
        self.assertEqual(rapport["vmid"], VMID)
        self.assertTrue(rapport["snippet"])

    def test_the_vm_then_its_snippet_go_on_the_node_of_the_report(self):
        restes, rapport, envoyes, joints = self._defaire(NOM)
        self.assertEqual(restes, [])
        self.assertEqual(joints, [(HOTE["target"], HOTE["jump"])])
        commandes = [r for _h, r in envoyes]
        detruite = commandes.index(pm.cmd_detruire(VMID))
        retrait = commandes.index(
            pm.cmd_retrait_extrait(pm.volume_extrait("local", VMID))
        )
        self.assertLess(detruite, retrait)
        # L'hôte que joindre_racine rend, sudo déduit compris, porte tout.
        self.assertTrue(all(h == HOTE for h, _r in envoyes))
        self.assertIsNone(rapport["vmid"])
        self.assertEqual(rapport["snippet"], "")
        self.assertFalse(pm.a_defaire(rapport))


def _course(dossier):
    """Une Course sur un nœud inventé, son journal et son rapport sous
    `dossier`."""
    args = SimpleNamespace(
        dry_run=False,
        garder=False,
        hote=HOTE["target"],
        jump="",
        creer_pont=False,
        stockage="",
    )
    return pm.Course(
        args,
        os.path.join(dossier, "j.log"),
        os.path.join(dossier, "r.json"),
        "20260101-000000",
    )


# Les réponses d'un nœud inventé aux lectures de l'étape « node ».
NOEUD = {
    pm.CMD_PVEVERSION: "pve-manager/9.9.9/0000000 (running kernel: 6.0)\n",
    pm.CMD_HOSTNAME: "noeud-essai\n",
    pm.CMD_STOCKAGES: (
        "Name Type Status Total Used Available %\n"
        "local dir active 100000000 10000000 90000000 10.00%\n"
    ),
    pm.CMD_EXTRAITS: (
        "Name Type Status Total Used Available %\n"
        "local dir active 100000000 10000000 90000000 10.00%\n"
    ),
    pm.CMD_PONTS: "5: vmbr0: <BROADCAST,MULTICAST,UP> mtu 1500\n",
    pm.CMD_INTERFACES: "iface vmbr0 inet manual\n    bridge-ports eth0\n",
    pm.pve.RESOLV_CMD: "",
    pm.CMD_MEMOIRE_NOEUD: "MemAvailable:   20000000 kB\n",
    pm.CMD_VMID: f"{VMID}\n",
}


class LaCourse(unittest.TestCase):
    def test_every_command_is_written_down_for_the_next_check(self):
        dossier = tempfile.mkdtemp(prefix="pve-mem-course-")
        self.addCleanup(shutil.rmtree, dossier, True)
        course = _course(dossier)
        with (
            mock.patch.object(pm.pve, "run", lambda h, r, d=120: (0, "")),
            contextlib.redirect_stdout(io.StringIO()),
        ):
            course.lancer("qm list")
            for _ in range(5):
                course.lancer(pm.cmd_ping(VMID), noter=False)
            self.assertEqual(len(course.lus), 1)
            course.controle("essai", True)
            with self.assertRaises(pm.Echec):
                course.controle("essai-ko", False)
        self.assertEqual(course.lus, [])
        journal = Path(dossier, "j.log").read_text(encoding="utf-8")
        self.assertIn(f"$ {pm.cmd_ping(VMID)}", journal)
        self.assertIn("contrôle essai-ko : ÉCHEC", journal)

    def test_the_vm_is_in_the_report_before_anything_creates_it(self):
        """Une création interrompue laisse une VM : --detruire ne la nomme
        que si le rapport sur disque porte déjà son VMID, son nom et son
        extrait quand la première commande de création part."""
        dossier = tempfile.mkdtemp(prefix="pve-mem-course-")
        self.addCleanup(shutil.rmtree, dossier, True)
        course = _course(dossier)
        vus = []
        # Une clé lisible : sans elle, le user-data et son extrait tombent.
        cle = os.path.join(dossier, "id_ed25519.pub")
        Path(cle).write_text("ssh-ed25519 AAAAessai\n", encoding="utf-8")

        def faux_run(host, remote, timeout=120):
            if remote in NOEUD:
                return 0, NOEUD[remote]
            # La première commande du déploiement : le rapport tel qu'il est
            # sur disque, puis un échec qui arrête la boucle.
            with open(course.chemin, encoding="utf-8") as fh:
                vus.append((remote, json.load(fh)))
            return 1, ""

        with (
            mock.patch.object(pm.pve, "run", faux_run),
            mock.patch.object(pm, "joindre_racine", lambda c, j="": dict(HOTE)),
            mock.patch.object(pm, "cle_publique", lambda **k: cle),
            contextlib.redirect_stdout(io.StringIO()),
        ):
            pm.etape_node(course)
            with self.assertRaises(pm.Echec) as echec:
                pm.etape_deploy(course)
        self.assertEqual(str(echec.exception), "deploy-run")
        self.assertEqual(len(vus), 1)
        _premiere, rapport = vus[0]
        self.assertEqual((rapport["vmid"], rapport["nom"]), (VMID, NOM))
        self.assertEqual(rapport["snippet"], pm.volume_extrait("local", VMID))

    def test_the_vm_user_data_carries_the_throwaway_key(self):
        """Sans clé dans ~/.ssh, les commandes de création portent la clé
        jetable que le test met dans le formulaire : _pve_vm_commands la lit
        dans « ssh_key », sans copie dans « ssh_key_local »."""
        dossier = tempfile.mkdtemp(prefix="pve-mem-cle-")
        self.addCleanup(shutil.rmtree, dossier, True)
        maison = os.path.join(dossier, "maison")
        os.makedirs(os.path.join(maison, ".ssh"))
        cle = os.path.join(dossier, "id_ed25519.pub")
        Path(cle).write_text("ssh-ed25519 AAAAjetable\n", encoding="utf-8")
        with (
            mock.patch.dict(os.environ, {"HOME": maison}),
            mock.patch.object(pm, "cle_publique", lambda **k: cle),
        ):
            cmds = pm.preparer_deploiement(
                pm.nouveau_menu(),
                NOM,
                VMID,
                "<stockage>",
                "<pont>",
                "<ipconfig>",
                (),
                creer=False,
            )
        self.assertTrue(
            any("AAAAjetable" in cmd for cmd in cmds),
            "la clé jetable manque aux commandes de création",
        )

    def test_a_failed_revert_leaves_nothing_pending(self):
        """Proxmox applique au prochain démarrage la valeur en attente :
        etape_revert tombée l'efface, sinon noballoon subirait 512 Mio."""
        dossier = tempfile.mkdtemp(prefix="pve-mem-course-")
        self.addCleanup(shutil.rmtree, dossier, True)
        course = _course(dossier)
        course.node, course.vmid = "noeud-essai", VMID
        envoyes = []

        def faux_run(host, remote, timeout=120):
            envoyes.append(remote)
            return 0, '[{"key": "memory", "value": 3072, "pending": 512}]'

        def tombe(c):
            raise pm.Echec("revert-refused")

        with (
            mock.patch.object(pm.pve, "run", faux_run),
            mock.patch.object(pm, "revert_par_le_menu", tombe),
            contextlib.redirect_stdout(io.StringIO()),
        ):
            with self.assertRaises(pm.Echec):
                pm.etape_revert(course)
        self.assertEqual(
            envoyes,
            [
                pm.pve.pending_cmd("noeud-essai", VMID),
                pm.pve.memory_revert_cmd("noeud-essai", VMID),
            ],
        )


class LInscription(unittest.TestCase):
    def test_the_lock_and_the_undo_know_it(self):
        """descente_vivante et autre_descente ne reconnaissent que les
        scripts de descente.SCRIPTS : absent, --detruire prendrait le
        rapport d'une course vivante et détruirait la VM qu'elle mesure."""
        import descente

        from script.todo.longtest_menu import SCRIPTS_DEFAISABLES

        self.assertIn(SCRIPT.name, descente.SCRIPTS)
        self.assertIn(SCRIPT.name, SCRIPTS_DEFAISABLES)


class LeMenu(unittest.TestCase):
    """Le menu nomme le nœud emprunté : sans lui, le script refuserait de
    partir, et --creer-pont n'arrive que sur un oui, puisqu'il écrit dans le
    réseau du nœud."""

    def _lancer(self, cle, reponses, connu=HOTE, choisi=None):
        from script.todo.longtest_menu import LongTestMenuMixin

        menu = LongTestMenuMixin()
        menu.fill_help_info = lambda choices: ""
        menu._is_yes = lambda r: r.strip().lower() in ("y", "o", "yes", "oui")
        menu._pve_host = lambda ask=True: connu
        menu._pve_label = lambda h: h["target"]
        menu._pve_pick_host = lambda: choisi
        lances = []
        menu._longtest_run = lambda script, args, **kw: lances.append((script, args))
        cles = iter([cle, "0"])
        reponses = iter(reponses)
        with (
            mock.patch("click.prompt", lambda *a, **k: next(cles)),
            mock.patch("builtins.input", lambda *a: next(reponses)),
            contextlib.redirect_stdout(io.StringIO()),
        ):
            menu.prompt_execute_longtest()
        return lances

    def test_run_passes_the_remembered_node(self):
        lances = self._lancer("18", ["", "n"])
        self.assertEqual(1, len(lances))
        script, args = lances[0]
        self.assertEqual("pve_memory.py", script)
        self.assertIn("--hote noeud-essai --jump saut-essai", args)
        self.assertNotIn("--dry-run", args)
        self.assertNotIn("--creer-pont", args)

    def test_plan_only_is_a_dry_run(self):
        script, args = self._lancer("17", ["", "n"])[0]
        self.assertIn("--dry-run", args)

    def test_the_bridge_is_created_only_on_a_yes(self):
        _script, args = self._lancer("18", ["", "y"])[0]
        self.assertIn("--creer-pont", args)

    def test_no_node_runs_nothing(self):
        self.assertEqual([], self._lancer("18", ["n"], choisi=None))


if __name__ == "__main__":
    unittest.main()
