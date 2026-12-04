#!/usr/bin/env python3
# © 2026 TechnoLibre (http://www.technolibre.ca)
# License AGPL-3.0 or later (http://www.gnu.org/licenses/agpl)

"""Le menu de l'audit de performance : la cible choisie d'abord, son
profil d'hôte développé en options validées et citées, la commande ssh
construite, la durée validée avant tout envoi, les messages des codes de
sortie, la commande et son code au journal de session, et le lancement
local depuis le menu Production.

Aucune commande n'est lancée : le lanceur est injecté et retient ce qu'il
reçoit. Les préférences ne sont jamais lues (hôte placé en cache) ; les
profils d'hôte vivent dans le dossier temporaire de `profil_isole`.
"""

import io
import os
import subprocess
import sys
import unittest
from pathlib import Path
from unittest import mock

RACINE = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(RACINE))
# Importé par son dossier et non par `test.` : sous le python3 du système,
# `test` est le paquet des tests de la bibliothèque standard.
sys.path.insert(0, str(RACINE / "test"))
sys.argv = ["todo.py"]

from profil_isole import profil_isole  # noqa: E402
from profil_isole import tearDownModule as defaire_profils  # noqa: E402

from script.lib_ops import profil  # noqa: E402
from script.proxmox import host_perf_audit  # noqa: E402
from script.todo import ops_menu, ops_settings, todo_i18n  # noqa: E402
from script.todo.todo import TODO  # noqa: E402

AUDIT = str(RACINE / "script" / "proxmox" / "host_perf_audit.py")
_LANGUE = []


def setUpModule():
    """Les messages sont vérifiés en anglais, quelle que soit la langue
    du poste ; les profils d'hôte sont ceux d'un dossier temporaire."""
    profil_isole()
    _LANGUE.append(todo_i18n._current_lang)
    todo_i18n._current_lang = "en"


def tearDownModule():
    todo_i18n._current_lang = _LANGUE.pop()

    defaire_profils()


class FauxLanceur:
    """Retient argv et options ; écrit `json` dans le `stdout` reçu (le
    fichier du rapport) ; rend `code` ou lève `erreur`."""

    def __init__(self, code=0, erreur=None, json=b""):
        self.code = code
        self.erreur = erreur
        self.json = json
        self.appels = []

    def __call__(self, argv, stdin=None, timeout=None, **options):
        sortie = options.get("stdout")
        self.appels.append(
            {
                "argv": list(argv),
                "stdin": getattr(stdin, "name", stdin),
                "ouvert": stdin is not None and not stdin.closed,
                "timeout": timeout,
                "stdout": getattr(sortie, "name", None),
            }
        )
        if sortie is not None:
            sortie.write(self.json)
        if self.erreur is not None:
            raise self.erreur
        return self.code


def todo_avec_hote(**hote):
    todo = TODO.__new__(TODO)
    base = {
        "target": "root@pve.example.org",
        "jump": "jump.example.org",
        "sudo": "",
    }
    base.update(hote)
    todo._pve_host_cache = base
    return todo


def jouer(todo, reponses, lanceur):
    """Joue l'entrée du menu Proxmox ; rend ce qui a été affiché."""
    sortie = io.StringIO()
    with (
        mock.patch("builtins.input", side_effect=reponses),
        mock.patch("sys.stdout", sortie),
    ):
        todo._pve_perf_audit(runner=lanceur)
    return sortie.getvalue()


class TestAuditDistant(unittest.TestCase):
    def test_commande_ssh_exacte(self):
        lanceur = FauxLanceur()
        affiche = jouer(todo_avec_hote(), ["1", "10m"], lanceur)
        self.assertEqual(len(lanceur.appels), 1)
        appel = lanceur.appels[0]
        self.assertEqual(
            appel["argv"],
            [
                "ssh",
                "-T",
                "-o",
                "ServerAliveInterval=30",
                "-o",
                "BatchMode=yes",
                "-o",
                "ConnectTimeout=10",
                "-J",
                "jump.example.org",
                "root@pve.example.org",
                "python3 -I - --duration 600",
            ],
        )
        self.assertEqual(appel["stdin"], AUDIT)
        self.assertTrue(appel["ouvert"])
        self.assertEqual(appel["timeout"], 600 + ops_menu.MARGE_AUDIT_S)
        self.assertIn("< script/proxmox/host_perf_audit.py", affiche)

    def test_independant_des_options_de_ssh_argv(self):
        """L'argv se construit quelles que soient les options que ssh_argv
        place avant la cible : aucune n'est cherchée par sa valeur."""
        from script.proxmox import proxmox_deploy

        for options in ([], ["-o", "ConnectTimeout=15"], ["-4"]):
            with self.subTest(options=options):
                faux = mock.Mock(
                    return_value=["ssh"] + options + ["root@pve.example.org", "r"]
                )
                with mock.patch.object(proxmox_deploy, "ssh_argv", faux):
                    argv = TODO._pve_perf_argv(
                        {"target": "root@pve.example.org"},
                        ["--duration", "60"],
                    )
                self.assertEqual(
                    argv,
                    ["ssh", "-T", "-o", "ServerAliveInterval=30"]
                    + options
                    + ["root@pve.example.org", "r"],
                )
                faux.assert_called_once_with(
                    {"target": "root@pve.example.org"},
                    "python3 -I - --duration 60",
                )

    def test_sudo_sans_mot_de_passe_et_port(self):
        lanceur = FauxLanceur()
        jouer(todo_avec_hote(sudo="sudo ", port="2222"), ["1", "10m"], lanceur)
        argv = lanceur.appels[0]["argv"]
        self.assertEqual(argv[-1], "sudo -n sh -c 'python3 -I - --duration 600'")
        self.assertEqual(argv[argv.index("-p") + 1], "2222")
        self.assertEqual(argv[:2], ["ssh", "-T"])

    def test_duree_refusee_avant_tout_envoi(self):
        for saisie in ("10m; touch /tmp/p", "0", "8d", "soon"):
            with self.subTest(saisie=saisie):
                lanceur = FauxLanceur()
                affiche = jouer(todo_avec_hote(), ["1", saisie], lanceur)
                self.assertEqual(lanceur.appels, [])
                self.assertIn("duration refused", affiche)

    def test_duree_par_defaut(self):
        lanceur = FauxLanceur()
        jouer(todo_avec_hote(), ["1", ""], lanceur)
        self.assertTrue(lanceur.appels[0]["argv"][-1].endswith(" 60"))

    def test_messages_des_codes(self):
        for code, attendu in (
            (127, "python3 is missing"),
            (255, "SSH connection failed"),
            (2, "could not run"),
            (1, "ended with code"),
        ):
            with self.subTest(code=code):
                affiche = jouer(todo_avec_hote(), ["1", "10m"], FauxLanceur(code))
                self.assertIn(attendu, affiche)

    def test_delai_et_ctrl_c(self):
        affiche = jouer(
            todo_avec_hote(),
            ["1", "10m"],
            FauxLanceur(erreur=subprocess.TimeoutExpired("ssh", 900)),
        )
        self.assertIn("did not finish in time", affiche)
        affiche = jouer(
            todo_avec_hote(),
            ["1", "10m"],
            FauxLanceur(erreur=KeyboardInterrupt()),
        )
        self.assertIn("without its report", affiche)

    def test_choix_inconnu_avant_toute_duree(self):
        """La cible se choisit d'abord : un choix inconnu ne demande
        aucune durée (une seconde saisie lèverait StopIteration)."""
        lanceur = FauxLanceur()
        affiche = jouer(todo_avec_hote(), ["9"], lanceur)
        self.assertEqual(lanceur.appels, [])
        self.assertIn("Cancel", affiche)


class TestProfilDHote(unittest.TestCase):
    """Le profil `pve-<cible>` donne le défaut de la durée et les autres
    réglages, développés en options validées : l'hôte n'a pas le
    fichier."""

    CIBLE = "root@pve.example.org"

    def ecrire(self, valeurs):
        chemin = ops_settings.chemin_hote(ops_settings.slug_hote(self.CIBLE))
        profil.ecrire(
            chemin,
            {"version": 1, "host": self.CIBLE, profil.GROUPE_HOTE: valeurs},
        )
        self.addCleanup(os.unlink, chemin)
        return chemin

    def test_argv_developpe_depuis_le_profil(self):
        self.ecrire({"duration": "10m", "interval": 2, "no_guests": True, "top": 5})
        lanceur = FauxLanceur()
        with mock.patch("builtins.input", side_effect=["1", ""]) as saisie:
            with mock.patch("sys.stdout", io.StringIO()):
                todo_avec_hote()._pve_perf_audit(runner=lanceur)
        self.assertIn("default 10m", saisie.call_args.args[0])
        distante = lanceur.appels[0]["argv"][-1]
        self.assertTrue(distante.startswith("python3 -I - --duration 600"))
        for morceau in ("--interval 2", "--no-guests", "--top 5"):
            self.assertIn(morceau, distante)
        self.assertNotIn("--profile", distante)
        self.assertEqual(lanceur.appels[0]["timeout"], 600 + ops_menu.MARGE_AUDIT_S)

    def test_duree_tapee_l_emporte(self):
        self.ecrire({"duration": "10m", "top": 5})
        lanceur = FauxLanceur()
        jouer(todo_avec_hote(), ["1", "90"], lanceur)
        distante = lanceur.appels[0]["argv"][-1]
        self.assertTrue(distante.startswith("python3 -I - --duration 90 "))
        self.assertIn("--top 5", distante)

    def test_valeur_refusee_rien_n_est_envoye(self):
        lanceur = FauxLanceur()
        doc = {profil.GROUPE_HOTE: {"duration": "10m", "top": "5; reboot"}}
        with mock.patch.object(ops_settings, "lire_hote", return_value=doc):
            jouer(todo_avec_hote(), ["1", ""], lanceur)
        self.assertEqual(lanceur.appels, [])

    def test_chaque_valeur_est_citee(self):
        faux = mock.Mock(return_value=["ssh", "cible", "r"])
        from script.proxmox import proxmox_deploy

        with mock.patch.object(proxmox_deploy, "ssh_argv", faux):
            TODO._pve_perf_argv(
                {"target": self.CIBLE}, ["--duration", "60", "--x", "a b"]
            )
        faux.assert_called_once_with(
            {"target": self.CIBLE}, "python3 -I - --duration 60 --x 'a b'"
        )


class TestJournal(unittest.TestCase):
    """M03 : le Popen de l'audit reste, sa commande et son code vont au
    journal de session."""

    def test_commande_puis_code(self):
        with mock.patch.object(ops_menu.execution, "_journaliser") as journaliser:
            jouer(todo_avec_hote(), ["1", "10m"], FauxLanceur(3))
        textes = [appel.args[0] for appel in journaliser.call_args_list]
        self.assertEqual(len(textes), 2)
        self.assertIn("$ ssh -T", textes[0])
        self.assertIn("< script/proxmox/host_perf_audit.py", textes[0])
        self.assertEqual(textes[1], "[code 3]\n")


class TestAuditLocal(unittest.TestCase):
    def test_depuis_le_menu_proxmox(self):
        lanceur = FauxLanceur()
        jouer(todo_avec_hote(), ["2", ""], lanceur)
        appel = lanceur.appels[0]
        self.assertEqual(appel["argv"], [sys.executable, AUDIT, "--duration", "60"])
        self.assertIsNone(appel["stdin"])
        self.assertNotIn("ssh", appel["argv"])
        self.assertNotIn("sudo", appel["argv"])
        self.assertEqual(appel["timeout"], 60 + ops_menu.MARGE_AUDIT_S)

    def test_depuis_le_menu_production(self):
        lanceur = FauxLanceur()
        todo = TODO.__new__(TODO)
        sortie = io.StringIO()
        with (
            mock.patch("builtins.input", side_effect=["2h"]),
            mock.patch("sys.stdout", sortie),
            mock.patch.object(ops_menu, "lancer_en_direct", lanceur),
        ):
            todo._ops_perf_audit()
        self.assertEqual(
            lanceur.appels[0]["argv"],
            [sys.executable, AUDIT, "--duration", "7200"],
        )
        self.assertIn("sudo", sortie.getvalue())

    def test_ctrl_c_local(self):
        affiche = jouer(
            todo_avec_hote(),
            ["2", ""],
            FauxLanceur(erreur=KeyboardInterrupt()),
        )
        self.assertIn("covers the samples", affiche)

    def test_profil_local(self):
        chemin = ops_settings.chemin_hote("local")
        profil.ecrire(
            chemin,
            {
                "version": 1,
                "host": "local",
                profil.GROUPE_HOTE: {"duration": 90},
            },
        )
        self.addCleanup(os.unlink, chemin)
        lanceur = FauxLanceur()
        jouer(todo_avec_hote(), ["2", ""], lanceur)
        appel = lanceur.appels[0]
        self.assertEqual(appel["argv"], [sys.executable, AUDIT, "--profile", chemin])
        self.assertEqual(appel["timeout"], 90 + ops_menu.MARGE_AUDIT_S)

    def test_le_fichier_existe(self):
        self.assertTrue(os.path.isfile(ops_menu.HOST_PERF_AUDIT))


class FauxProcessus:
    def __init__(self, attentes):
        self.attentes = list(attentes)
        self.termine = False
        self.tue = False
        self.delais = []

    def wait(self, timeout=None):
        self.delais.append(timeout)
        effet = self.attentes.pop(0) if self.attentes else 0
        if isinstance(effet, BaseException):
            raise effet
        return effet

    def terminate(self):
        self.termine = True

    def kill(self):
        self.tue = True


class TestLancerEnDirect(unittest.TestCase):
    def lancer(self, attentes):
        proc = FauxProcessus(attentes)
        with mock.patch.object(ops_menu.subprocess, "Popen", return_value=proc):
            try:
                return ops_menu.lancer_en_direct(["x"], timeout=5), proc
            except BaseException as err:  # noqa: B036
                return err, proc

    def test_code_rendu(self):
        code, proc = self.lancer([3])
        self.assertEqual(code, 3)
        self.assertFalse(proc.termine)
        self.assertEqual(proc.delais, [5])

    def test_ctrl_c_attend_le_rapport(self):
        err, proc = self.lancer([KeyboardInterrupt(), 0])
        self.assertIsInstance(err, KeyboardInterrupt)
        self.assertFalse(proc.termine)
        self.assertEqual(proc.delais, [5, ops_menu.ATTENTE_RAPPORT_S])

    def test_second_ctrl_c_arrete(self):
        err, proc = self.lancer([KeyboardInterrupt(), KeyboardInterrupt(), 0])
        self.assertIsInstance(err, KeyboardInterrupt)
        self.assertTrue(proc.termine)
        self.assertEqual(proc.delais, [5, ops_menu.ATTENTE_RAPPORT_S, 10])

    def test_delai(self):
        err, proc = self.lancer([subprocess.TimeoutExpired("x", 5), 0])
        self.assertIsInstance(err, subprocess.TimeoutExpired)
        self.assertTrue(proc.termine)
        self.assertEqual(proc.delais, [5, 10])


class TestRapportJson(unittest.TestCase):
    """--json depuis les deux menus : la sortie de l'audit, distant
    compris, va dans un fichier 0600 de ce poste, rangé sous `audit/` à
    côté des profils d'hôte ; un fichier resté vide est retiré."""

    RAPPORT = b'{"tool": "host_perf_audit"}\n'

    def dossier(self):
        return os.path.join(profil.racine_profils(), "audit")

    def fichiers(self):
        try:
            return sorted(os.listdir(self.dossier()))
        except FileNotFoundError:
            return []

    def setUp(self):
        for nom in self.fichiers():
            os.unlink(os.path.join(self.dossier(), nom))

    def jouer_json(self, reponses, lanceur, todo=None):
        sortie = io.StringIO()
        with (
            mock.patch("builtins.input", side_effect=reponses),
            mock.patch("sys.stdout", sortie),
        ):
            (todo or todo_avec_hote())._pve_perf_audit_json(runner=lanceur)
        return sortie.getvalue()

    def test_audit_distant(self):
        lanceur = FauxLanceur(json=self.RAPPORT)
        affiche = self.jouer_json(["1", "10m"], lanceur)
        appel = lanceur.appels[0]
        self.assertEqual(appel["argv"][-1], "python3 -I - --duration 600 --json")
        self.assertEqual(appel["stdin"], AUDIT)
        noms = self.fichiers()
        self.assertEqual(len(noms), 1)
        self.assertTrue(noms[0].startswith("pve-root@pve.example.org-"))
        chemin = os.path.join(self.dossier(), noms[0])
        self.assertEqual(appel["stdout"], chemin)
        self.assertEqual(os.stat(chemin).st_mode & 0o777, 0o600)
        with open(chemin, "rb") as f:
            self.assertEqual(f.read(), self.RAPPORT)
        self.assertIn("> " + chemin, affiche)
        self.assertIn(todo_i18n.t("JSON report saved:") + " " + chemin, affiche)

    def test_audit_local_depuis_le_menu_production(self):
        lanceur = FauxLanceur(json=self.RAPPORT)
        sortie = io.StringIO()
        with (
            mock.patch("builtins.input", side_effect=["2h"]),
            mock.patch("sys.stdout", sortie),
            mock.patch.object(ops_menu, "lancer_en_direct", lanceur),
        ):
            TODO.__new__(TODO)._ops_perf_audit_json()
        self.assertEqual(
            lanceur.appels[0]["argv"],
            [sys.executable, AUDIT, "--duration", "7200", "--json"],
        )
        noms = self.fichiers()
        self.assertEqual(len(noms), 1)
        self.assertTrue(noms[0].startswith("local-"))

    def test_audit_local_depuis_le_menu_proxmox(self):
        lanceur = FauxLanceur(json=self.RAPPORT)
        self.jouer_json(["2", ""], lanceur)
        self.assertEqual(lanceur.appels[0]["argv"][-1], "--json")
        self.assertTrue(self.fichiers()[0].startswith("local-"))

    def test_rapport_vide_retire(self):
        lanceur = FauxLanceur(code=2)
        affiche = self.jouer_json(["1", "10m"], lanceur)
        self.assertEqual(len(lanceur.appels), 1)
        self.assertEqual(self.fichiers(), [])
        self.assertNotIn(todo_i18n.t("JSON report saved:"), affiche)

    def test_fichier_impossible_rien_n_est_lance(self):
        lanceur = FauxLanceur(json=self.RAPPORT)
        with mock.patch.object(
            ops_menu, "ouvrir_rapport", side_effect=PermissionError("refusé")
        ):
            affiche = self.jouer_json(["1", "10m"], lanceur)
        self.assertEqual(lanceur.appels, [])
        self.assertIn(todo_i18n.t("The JSON report could not be created:"), affiche)

    def test_jamais_un_fichier_existant(self):
        chemin = os.path.join(self.dossier(), "existant.json")
        os.makedirs(self.dossier(), exist_ok=True)
        with open(chemin, "w") as f:
            f.write("garde")
        with self.assertRaises(FileExistsError):
            ops_menu.ouvrir_rapport(chemin)
        with open(chemin) as f:
            self.assertEqual(f.read(), "garde")

    def test_sans_json_rien_n_est_redirige(self):
        lanceur = FauxLanceur()
        jouer(todo_avec_hote(), ["1", "10m"], lanceur)
        self.assertIsNone(lanceur.appels[0]["stdout"])
        self.assertNotIn("--json", lanceur.appels[0]["argv"][-1])
        self.assertEqual(self.fichiers(), [])

    def test_lancer_en_direct_transmet_stdout(self):
        proc = FauxProcessus([0])
        with mock.patch.object(
            ops_menu.subprocess, "Popen", return_value=proc
        ) as popen:
            ops_menu.lancer_en_direct(["x"], timeout=5, stdout="f")
        popen.assert_called_once_with(["x"], stdin=None, stdout="f")


class TestModesDeLAudit(unittest.TestCase):
    """Santé, état brut, intérieur des invités, latence des E/S, retrait
    du fichier d'état et réglages réversibles, depuis Production (ce
    poste) et depuis le menu Proxmox (hôte retenu) : options transmises,
    durée demandée ou non, sudo proposé ou exigé hors root, état brut
    rangé en 0600 sous `audit/`, bilan des codes de la santé et de
    `--apply`."""

    def dossier(self):
        return os.path.join(profil.racine_profils(), "audit")

    def fichiers(self):
        try:
            return sorted(os.listdir(self.dossier()))
        except FileNotFoundError:
            return []

    def setUp(self):
        for nom in self.fichiers():
            os.unlink(os.path.join(self.dossier(), nom))

    def local(self, methode, lanceur, reponses=(), confirmations=(), uid=1000):
        """Joue une entrée de Production ; rend ce qui a été affiché et la
        liste des questions de confirmation posées."""
        sortie = io.StringIO()
        todo = TODO.__new__(TODO)
        questions = []

        def confirmer(question, default=False):
            questions.append(question)
            return reponses_confirm.pop(0)

        reponses_confirm = list(confirmations)
        with (
            mock.patch("builtins.input", side_effect=list(reponses)),
            mock.patch("sys.stdout", sortie),
            mock.patch.object(ops_menu, "lancer_en_direct", lanceur),
            mock.patch.object(ops_menu.os, "geteuid", return_value=uid),
            mock.patch.object(ops_menu.click, "confirm", side_effect=confirmer),
        ):
            getattr(todo, methode)()
        return sortie.getvalue(), questions

    def distant(self, reponses, lanceur, confirmations=()):
        sortie = io.StringIO()
        with (
            mock.patch("builtins.input", side_effect=list(reponses)),
            mock.patch("sys.stdout", sortie),
            mock.patch(
                "script.todo.proxmox_menu.click.confirm",
                side_effect=list(confirmations),
            ),
        ):
            todo_avec_hote()._pve_perf_modes(runner=lanceur)
        return sortie.getvalue()

    def test_sante_sans_duree_sudo_propose(self):
        lanceur = FauxLanceur()
        _affiche, questions = self.local(
            "_ops_perf_health", lanceur, confirmations=[False]
        )
        self.assertEqual(lanceur.appels[0]["argv"], [sys.executable, AUDIT, "--health"])
        self.assertEqual(
            lanceur.appels[0]["timeout"],
            ops_menu.DELAI_SANS_MESURE_S + ops_menu.MARGE_AUDIT_S,
        )
        self.assertEqual(
            questions,
            [todo_i18n.t("SMART and the kernel journal need root: run it with sudo?")],
        )
        lanceur = FauxLanceur()
        self.local("_ops_perf_health", lanceur, confirmations=[True])
        self.assertEqual(
            lanceur.appels[0]["argv"],
            ["sudo", sys.executable, AUDIT, "--health"],
        )

    def test_en_root_aucune_question(self):
        lanceur = FauxLanceur()
        _affiche, questions = self.local(
            "_ops_perf_inside", lanceur, reponses=["90"], uid=0
        )
        self.assertEqual(questions, [])
        self.assertEqual(
            lanceur.appels[0]["argv"],
            [sys.executable, AUDIT, "--duration", "90", "--inside"],
        )
        self.assertEqual(
            lanceur.appels[0]["timeout"],
            90 + ops_menu.DELAI_INTERIEUR_S + ops_menu.MARGE_AUDIT_S,
        )

    def test_root_exige_refus_rien_n_est_lance(self):
        for methode in ("_ops_perf_inside", "_ops_perf_io_latency"):
            with self.subTest(methode=methode):
                lanceur = FauxLanceur()
                affiche, questions = self.local(
                    methode, lanceur, reponses=["90"], confirmations=[False]
                )
                self.assertEqual(lanceur.appels, [])
                self.assertEqual(
                    questions,
                    [todo_i18n.t("This mode needs root: run it with sudo?")],
                )
                self.assertIn(todo_i18n.t("Cancelled."), affiche)
        lanceur = FauxLanceur()
        self.local(
            "_ops_perf_io_latency",
            lanceur,
            reponses=["90"],
            confirmations=[True],
        )
        self.assertEqual(
            lanceur.appels[0]["argv"],
            [
                "sudo",
                sys.executable,
                AUDIT,
                "--duration",
                "90",
                "--io-latency",
            ],
        )

    def test_reglages_reversibles_sans_yes(self):
        """`--apply` exige root : sudo refusé, rien n'est lancé ; accepté,
        l'audit part sans `--yes` (il liste puis demande lui-même au
        terminal), avec le temps de répondre en plus du délai."""
        lanceur = FauxLanceur()
        affiche, questions = self.local(
            "_ops_perf_apply", lanceur, reponses=["90"], confirmations=[False]
        )
        self.assertEqual(lanceur.appels, [])
        self.assertEqual(
            questions, [todo_i18n.t("This mode needs root: run it with sudo?")]
        )
        self.assertIn(todo_i18n.t("Cancelled."), affiche)
        lanceur = FauxLanceur()
        affiche, _q = self.local(
            "_ops_perf_apply", lanceur, reponses=["90"], confirmations=[True]
        )
        argv = lanceur.appels[0]["argv"]
        self.assertEqual(
            argv,
            ["sudo", sys.executable, AUDIT, "--duration", "90", "--apply"],
        )
        self.assertNotIn("--yes", argv)
        self.assertEqual(
            lanceur.appels[0]["timeout"],
            90 + ops_menu.DELAI_APPLICATION_S + ops_menu.MARGE_AUDIT_S,
        )
        self.assertIn(
            todo_i18n.t(
                "The audit measures, prints its report and lists each"
                " reversible change with its current value, then asks"
                " once before changing anything; the undo script is"
                " written first."
            ),
            affiche,
        )

    def test_bilan_des_reglages(self):
        affiche, _q = self.local(
            "_ops_perf_apply", FauxLanceur(4), reponses=["90"], uid=0
        )
        self.assertIn(
            todo_i18n.t(
                "The tunings stopped after a failure: run the undo script"
                " shown above to restore the previous values."
            ),
            affiche,
        )
        affiche, _q = self.local(
            "_ops_perf_apply", FauxLanceur(2), reponses=["90"], uid=0
        )
        self.assertIn(
            todo_i18n.t("The audit could not run (code 2): see the message above."),
            affiche,
        )

    def test_reglages_arretes_redisent_l_annulation(self):
        """Délai dépassé ou Ctrl-C en mode `--apply` : une partie des
        changements a pu être faite, le chemin du script d'annulation est
        redit ; un audit ordinaire arrêté ne le dit pas."""
        rappel = todo_i18n.t(
            "Changes may already have been made: the undo script"
            " {directory}/undo-*.sh shown above restores the previous"
            " values."
        ).format(directory=host_perf_audit.ETAT_DOSSIER)
        for erreur in (
            subprocess.TimeoutExpired("sudo", 900),
            KeyboardInterrupt(),
        ):
            with self.subTest(erreur=type(erreur).__name__):
                affiche, _q = self.local(
                    "_ops_perf_apply",
                    FauxLanceur(erreur=erreur),
                    reponses=["90"],
                    uid=0,
                )
                self.assertIn(rappel, affiche)
                affiche, _q = self.local(
                    "_ops_perf_audit",
                    FauxLanceur(erreur=erreur),
                    reponses=["90"],
                    uid=0,
                )
                self.assertNotIn(rappel, affiche)

    def test_retrait_confirme_d_abord(self):
        lanceur = FauxLanceur()
        affiche, _q = self.local(
            "_ops_perf_remove_state", lanceur, confirmations=[False]
        )
        self.assertEqual(lanceur.appels, [])
        self.assertIn(todo_i18n.t("Cancelled."), affiche)
        lanceur = FauxLanceur()
        self.local("_ops_perf_remove_state", lanceur, confirmations=[True, True])
        self.assertEqual(
            lanceur.appels[0]["argv"],
            ["sudo", sys.executable, AUDIT, "--remove-state"],
        )

    def test_etat_brut_local_range_en_0600(self):
        lanceur = FauxLanceur(json=b"# Raw state of exemple\n")
        affiche, _q = self.local("_ops_perf_raw_state", lanceur)
        self.assertEqual(
            lanceur.appels[0]["argv"], [sys.executable, AUDIT, "--raw-state"]
        )
        noms = self.fichiers()
        self.assertEqual(len(noms), 1)
        self.assertTrue(noms[0].startswith("local-"))
        self.assertTrue(noms[0].endswith(".md"))
        chemin = os.path.join(self.dossier(), noms[0])
        self.assertEqual(os.stat(chemin).st_mode & 0o777, 0o600)
        self.assertEqual(lanceur.appels[0]["stdout"], chemin)
        self.assertIn(todo_i18n.t("Raw state saved (private):") + " " + chemin, affiche)
        # Rangé sous la racine des profils, jamais ailleurs dans le dépôt.
        self.assertTrue(chemin.startswith(profil.racine_profils()))

    def test_distant(self):
        for reponses, attendu, extension in (
            (["1", "1"], "python3 -I - --health", None),
            (["2", "1"], "python3 -I - --raw-state", ".md"),
            (["3", "1", "10m"], "python3 -I - --duration 600 --inside", None),
            (
                ["4", "1", "10m"],
                "python3 -I - --duration 600 --io-latency",
                None,
            ),
        ):
            with self.subTest(attendu=attendu):
                self.setUp()
                lanceur = FauxLanceur(json=b"x\n")
                self.distant(reponses, lanceur)
                appel = lanceur.appels[0]
                self.assertEqual(appel["argv"][-1], attendu)
                self.assertEqual(appel["stdin"], AUDIT)
                if extension:
                    self.assertTrue(appel["stdout"].endswith(extension))
                    nom = os.path.basename(appel["stdout"])
                    self.assertTrue(nom.startswith("pve-root@pve.example.org-"))
                else:
                    self.assertIsNone(appel["stdout"])
        lanceur = FauxLanceur()
        self.distant(["3", "1", "10m"], lanceur)
        self.assertEqual(
            lanceur.appels[0]["timeout"],
            600 + ops_menu.DELAI_INTERIEUR_S + ops_menu.MARGE_AUDIT_S,
        )

    def test_distant_retrait_et_choix_inconnu(self):
        lanceur = FauxLanceur()
        self.distant(["5", "1"], lanceur, confirmations=[False])
        self.assertEqual(lanceur.appels, [])
        self.distant(["5", "1"], lanceur, confirmations=[True])
        self.assertEqual(lanceur.appels[0]["argv"][-1], "python3 -I - --remove-state")
        lanceur = FauxLanceur()
        affiche = self.distant(["9"], lanceur)
        self.assertEqual(lanceur.appels, [])
        self.assertIn(todo_i18n.t("Cancelled."), affiche)

    def test_distant_vers_ce_poste(self):
        lanceur = FauxLanceur()
        with mock.patch.object(ops_menu.os, "geteuid", return_value=0):
            self.distant(["1", "2"], lanceur)
        self.assertEqual(lanceur.appels[0]["argv"], [sys.executable, AUDIT, "--health"])

    def test_bilan_de_la_sante(self):
        for code, attendu in (
            (0, "Healthy: nothing to watch."),
            (1, "Something to watch: see the findings above."),
            (3, "A problem to fix: see the findings above."),
        ):
            with self.subTest(code=code):
                affiche = self.distant(["1", "1"], FauxLanceur(code))
                self.assertIn(todo_i18n.t(attendu), affiche)
        affiche = self.distant(["1", "1"], FauxLanceur(2))
        self.assertIn(
            todo_i18n.t("The audit could not run (code 2): see the message above."),
            affiche,
        )


if __name__ == "__main__":
    unittest.main()
