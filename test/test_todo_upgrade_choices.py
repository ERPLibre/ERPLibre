#!/usr/bin/env python3
# © 2026 TechnoLibre (http://www.technolibre.ca)
# License AGPL-3.0 or later (http://www.gnu.org/licenses/agpl)
"""Les choix d'Upgrade Module et de la reprise d'une migration, sous des
doubles.

`execute_module_upgrade` choisit ce qu'il migre, puis bascule le checkout
sur une version d'Odoo, clone le migrateur et migre le code. Ici, rien de
cela ne part : `switch_odoo`, `install_OCA_odoo_module_migrator`,
`internal_module_upgrade` et `todo_upgrade_execute` sont des doubles qui
notent leur appel, le navigateur de fichiers un double qui ne choisit
rien, et le journal de migration un fichier d'un répertoire jetable. Les
pauses de la migration du code et le remote d'une branche à pousser se
jouent sur ces mêmes doubles. La reprise d'une migration et l'étape à
rejouer tournent dans un répertoire courant jetable, où s'écrit l'archive
du journal.
"""

import builtins
import contextlib
import copy
import glob
import io
import json
import os
import sys
import tempfile
import unittest
from unittest import mock

from script.todo import auto_ask, todo_upgrade, ui
from script.todo.todo_i18n import t
from script.todo.todo_upgrade import MigrationStop, TodoUpgrade
from script.todo.ui import port
from script.todo.ui.port import ScriptedPort

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from closed_input import closed_after  # noqa: E402


class Arret(Exception):
    """Levée par le double de `switch_odoo` : la migration s'arrête là."""


class NavigateurQuiRenonce:
    """Le navigateur de fichiers quitté sans rien choisir : son rappel
    n'est jamais appelé."""

    ouverts = []

    def __init__(self, start, callback, open_dir=False):
        NavigateurQuiRenonce.ouverts.append((start, open_dir))

    def run_main_frame(self):
        pass


class NavigateurQuiChoisit(NavigateurQuiRenonce):
    """Le navigateur où l'on choisit le répertoire `choix` : son rappel
    reçoit ce chemin."""

    choix = None

    def __init__(self, start, callback, open_dir=False):
        super().__init__(start, callback, open_dir)
        self.callback = callback

    def run_main_frame(self):
        self.callback(NavigateurQuiChoisit.choix)


class Banc(unittest.TestCase):
    def setUp(self):
        dossier = tempfile.TemporaryDirectory()
        self.addCleanup(dossier.cleanup)
        journal = os.path.join(dossier.name, "migration_log.json")
        patcher = mock.patch.object(
            todo_upgrade, "UPGRADE_DATABASE_CONFIG_LOG", journal
        )
        patcher.start()
        self.addCleanup(patcher.stop)
        NavigateurQuiRenonce.ouverts = []
        self.trouves = [["forged_module", "/forged"]]
        self.leve = {}
        # La porte des pauses exporte le mode automatique dans
        # l'environnement : il est rendu tel qu'il était.
        environnement = mock.patch.dict(os.environ)
        environnement.start()
        self.addCleanup(environnement.stop)

    def migrer(
        self,
        reponses,
        arret=True,
        navigateur=NavigateurQuiRenonce,
        upgrade=None,
    ):
        """Lance execute_module_upgrade sur `upgrade`, une instance neuve
        par défaut ; rend les gestes notés, dans
        l'ordre. Une réponse qui est une exception est levée (EOFError,
        Ctrl+D) ; une question de plus que de réponses fait échouer le
        test en le disant, une réponse restée non lue aussi : un retour
        qui vient avant la question visée ne passe pas pour elle. Le
        premier `switch_odoo` arrête la migration après l'avoir noté
        (`Arret`), sauf avec `arret` faux : la migration va alors au bout,
        et `pause`, la pause après chaque palier, est notée puis posée
        pour de vrai : elle lit une réponse. Un double nommé dans
        `self.leve` lève son exception une fois son appel noté.
        `check_addons_exist` trouve le module demandé, `self.trouves`, et
        `internal_module_upgrade` complète son troisième argument comme le
        vrai, chaque dépôt cible une fois ; les arguments sont notés tels
        qu'à l'appel.
        `navigateur` double le navigateur de fichiers, sans la boucle
        urwid que son choix quitte (`exit_program`). L'écran imprimé est
        dans `self.ecran`."""
        upgrade = upgrade or TodoUpgrade(todo=None)
        gestes = []

        def noter(nom):
            def double(*args, **kwargs):
                gestes.append((nom, copy.deepcopy(args)))
                if nom in self.leve:
                    raise self.leve[nom]
                if nom == "internal_module_upgrade":
                    for module in args[1]:
                        if module["target_addons_path"] not in args[2]:
                            args[2].append(module["target_addons_path"])
                if nom == "switch_odoo" and arret:
                    raise Arret
                if nom == "check_addons_exist":
                    return [], [], self.trouves, []
                if nom == "pause":
                    return TodoUpgrade.pause(upgrade, *args, **kwargs)

            return double

        for nom in (
            "switch_odoo",
            "install_OCA_odoo_module_migrator",
            "internal_module_upgrade",
            "todo_upgrade_execute",
            "check_addons_exist",
            "pause",
        ):
            setattr(upgrade, nom, noter(nom))
        suite = iter(reponses)

        def repondre(prompt=""):
            try:
                reponse = next(suite)
            except StopIteration:
                raise AssertionError(
                    f"question sans réponse prévue : {prompt!r}"
                ) from None
            if isinstance(reponse, BaseException):
                raise reponse
            return reponse

        ecran = io.StringIO()
        with (
            mock.patch.object(builtins, "input", repondre),
            mock.patch.object(
                todo_upgrade.todo_file_browser, "FileBrowser", navigateur
            ),
            mock.patch.object(todo_upgrade.todo_file_browser, "exit_program"),
            contextlib.redirect_stdout(ecran),
        ):
            try:
                upgrade.execute_module_upgrade()
            except Arret:
                pass
        self.ecran = ecran.getvalue()
        self.assertEqual(next(suite, None), None, "réponse non lue")
        return gestes


class TestLeNavigateurQuitte(Banc):
    def test_leaving_the_browser_migrates_nothing(self):
        """Le navigateur de répertoires quitté sans choix : la migration
        revient sans erreur, sans basculer de version ni rien migrer."""
        gestes = self.migrer([""])
        self.assertEqual(len(NavigateurQuiRenonce.ouverts), 1)
        self.assertEqual(gestes, [])


class TestLesChoix(Banc):
    """Ce qu'on migre, comment on trouve le module, et les deux versions :
    des choix sous les règles d'un sélecteur."""

    def setUp(self):
        super().setUp()
        depot = tempfile.TemporaryDirectory()
        self.addCleanup(depot.cleanup)
        self.depot = depot.name

    def test_back_at_each_choice_migrates_nothing(self):
        """[0] ou Ctrl+D à chaque choix, et une réponse vide à une version,
        qui n'a pas de défaut : aucune version basculée, rien de migré."""
        avants = (
            [],
            ["1"],
            ["1", "2", "forged_module"],
            ["1", "2", "forged_module", "1"],
            ["2", self.depot],
            ["2", self.depot, "1"],
            ["1", "1", self.depot],
            ["1", "1", self.depot, "1"],
        )
        for avant in avants:
            vides = ("",) if len(avant) > 1 else ()
            for retour in ("0", EOFError(), *vides):
                with self.subTest(avant=avant, retour=retour):
                    gestes = self.migrer([*avant, retour])
                    self.assertEqual(gestes, [])

    def test_ctrl_d_at_the_module_name_or_the_path_migrates_nothing(self):
        """Ctrl+D au nom du module, au chemin du module ou à celui du
        dépôt : la migration revient sans ouvrir le navigateur, sans
        basculer de version ni rien migrer."""
        for avant in (["1", "2"], ["1", "1"], ["2"]):
            with self.subTest(avant=avant):
                self.assertEqual(self.migrer([*avant, EOFError()]), [])
        self.assertEqual(NavigateurQuiRenonce.ouverts, [])

    def test_an_empty_module_name_switches_nothing(self):
        """Un nom de module vide, ou fait de blancs, revient avant que les
        versions soient demandées : le checkout ne bascule pas."""
        for nom in ("", "   "):
            with self.subTest(nom=nom):
                self.assertEqual(self.migrer(["1", "2", nom]), [])

    def test_a_path_naming_a_file_migrates_nothing(self):
        """Un « Path » qui nomme un fichier, au module comme au dépôt : la
        migration le dit et revient avant les versions, sans basculer de
        version ni rien migrer."""
        fichier = os.path.join(self.depot, "forged_choice_module.txt")
        open(fichier, "w").close()
        for avant in (["1", "1"], ["2"]):
            with self.subTest(avant=avant):
                self.assertEqual(self.migrer([*avant, fichier]), [])
                self.assertIn(f"{t('Not a directory: ')}{fichier}", self.ecran)

    def test_a_module_by_name_switches_to_the_chosen_start(self):
        """Le module par son nom, la version de départ par la version
        affichée, l'arrivée par son numéro : le checkout bascule sur le
        départ, et rien d'autre ne part avant."""
        gestes = self.migrer(["1", "2", "forged_module", "12", "3"])
        self.assertEqual(gestes, [("switch_odoo", (12,))])

    def test_a_repo_climbs_from_the_version_after_its_start(self):
        gestes = self.migrer(["2", self.depot, "4", "18"])
        self.assertEqual(gestes, [("switch_odoo", (16,))])

    def test_the_arrival_offers_only_the_later_versions(self):
        self.migrer(["2", self.depot, "18", "17", "0"])
        self.assertIn(f"{t('Invalid choice: ')}18", self.ecran)
        arrivee = self.ecran.rsplit(t("To odoo version"), 1)[1]
        self.assertIn("[1] 18\n", arrivee)
        self.assertNotIn("[2] ", arrivee)

    def test_the_letters_of_old_are_said_invalid(self):
        """« m » et « r » sont des fautes : un numéro, ou Entrée pour le
        navigateur, le défaut marqué."""
        gestes = self.migrer(["m", "r", "0"])
        self.assertEqual(gestes, [])
        self.assertEqual(self.ecran.count(t("Invalid choice: ")), 2)
        self.assertIn(f"{t('Directory browser')} {t('(default)')}", self.ecran)


class TestLaMigrationDuCode(Banc):
    """La migration du code, une fois ses choix faits, palier par palier :
    chaque geste noté par un double, dans l'ordre, pour un module de
    `forged_repo` présent sous odoo12.0 et odoo13.0."""

    def setUp(self):
        super().setUp()
        racine = tempfile.TemporaryDirectory()
        self.addCleanup(racine.cleanup)
        for version in (12, 13):
            depot = os.path.join(
                racine.name, f"odoo{version}.0", "forged_repo"
            )
            os.makedirs(os.path.join(depot, "forged_notes"))
            os.makedirs(os.path.join(depot, "forged_module"))
            manifeste = os.path.join(depot, "forged_module", "__manifest__.py")
            open(manifeste, "w").close()
        self.depot = os.path.join(racine.name, "odoo12.0", "forged_repo")
        self.module = os.path.join(self.depot, "forged_module")
        self.trouves = [["forged_module", self.module]]

    def paliers(self, depart, arrivee):
        """Les gestes de chaque palier de `depart` à `arrivee` : basculer,
        cloner le migrateur, migrer le module, commiter son dépôt, puis
        attendre la validation des commits."""
        gestes = []
        for version in range(depart, arrivee):
            suivante = version + 1
            source = self.module.replace("odoo12.0", f"odoo{version}.0")
            cible = source.replace(f"odoo{version}.0", f"odoo{suivante}.0")
            module = {
                "source_module_path": source,
                "source_manifest_path": os.path.join(
                    source, "__manifest__.py"
                ),
                "source_addons_path": os.path.dirname(source),
                "target_module_path": cible,
                "target_manifest_path": os.path.join(cible, "__manifest__.py"),
                "target_addons_path": os.path.dirname(cible),
                "module_name": "forged_module",
                "source_version_odoo": version,
                "target_version_odoo": suivante,
            }
            commit = (
                "./script/code/git_commit_migration_addons_path.py"
                f" --path {os.path.dirname(cible)}"
                f" --odoo_version {suivante}.0"
            )
            pause = f"💬 {t('Validate the git commits on the repositories')}"
            gestes += [
                ("switch_odoo", (suivante,)),
                ("install_OCA_odoo_module_migrator", ()),
                ("internal_module_upgrade", (suivante, [module], [])),
                ("todo_upgrade_execute", (commit,)),
                ("pause", (pause,)),
            ]
        return gestes

    def test_a_repo_migrates_each_of_its_modules_at_each_step(self):
        gestes = self.migrer(["2", self.depot, "1", "2", "", ""], arret=False)
        self.assertEqual(gestes, self.paliers(12, 14))

    def test_a_module_by_its_path_migrates_one_step(self):
        gestes = self.migrer(
            ["1", "1", self.module, "1", "1", ""], arret=False
        )
        self.assertEqual(gestes, self.paliers(12, 13))

    def test_a_directory_from_the_browser_migrates_its_modules(self):
        NavigateurQuiChoisit.choix = self.depot
        gestes = self.migrer(
            ["", "1", "1", ""], arret=False, navigateur=NavigateurQuiChoisit
        )
        self.assertEqual(gestes, self.paliers(12, 13))

    def test_a_module_by_its_name_switches_to_the_start_first(self):
        """Le nom tapé, sans ses blancs et en minuscules, est celui que
        `check_addons_exist` cherche."""
        trouve = ("check_addons_exist", (["forged_module"],))
        for nom in ("forged_module", "  Forged_Module "):
            with self.subTest(nom=nom):
                gestes = self.migrer(
                    ["1", "2", nom, "12", "2", "", ""], arret=False
                )
                self.assertEqual(
                    gestes,
                    [("switch_odoo", (12,)), trouve, *self.paliers(12, 14)],
                )

    def test_a_module_found_without_a_path_opens_the_browser_once(self):
        """Un module que `check_addons_exist` dit présent sans chemin : le
        navigateur s'ouvre une fois, après la bascule sur le départ, et
        le dépôt qu'on y choisit migre, sans que les versions soient
        redemandées."""
        self.trouves = []
        NavigateurQuiChoisit.choix = self.depot
        gestes = self.migrer(
            ["1", "2", "forged_module", "1", "1", ""],
            arret=False,
            navigateur=NavigateurQuiChoisit,
        )
        trouve = ("check_addons_exist", (["forged_module"],))
        self.assertEqual(
            gestes, [("switch_odoo", (12,)), trouve, *self.paliers(12, 13)]
        )
        self.assertEqual(len(NavigateurQuiChoisit.ouverts), 1)

    def test_a_module_by_name_never_migrates_a_previous_directory(self):
        """Upgrade Module lancé deux fois sur la même instance : un module
        par son chemin, puis un module par son nom que
        `check_addons_exist` dit présent sans chemin. Le second ouvre le
        navigateur, quitté ici sans choix, et ne migre pas le répertoire
        du premier."""
        upgrade = TodoUpgrade(todo=None)
        gestes = self.migrer(
            ["1", "1", self.module, "1", "1", ""],
            arret=False,
            upgrade=upgrade,
        )
        self.assertEqual(gestes, self.paliers(12, 13))
        self.assertEqual(NavigateurQuiRenonce.ouverts, [])
        self.trouves = []
        gestes = self.migrer(
            ["1", "2", "forged_module", "1", "1"], arret=False, upgrade=upgrade
        )
        trouve = ("check_addons_exist", (["forged_module"],))
        self.assertEqual(gestes, [("switch_odoo", (12,)), trouve])
        self.assertEqual(len(NavigateurQuiRenonce.ouverts), 1)

    def arret(self, version):
        return t("Stopped. The checkout is on odoo%s.0.") % version

    def test_zero_or_ctrl_d_between_two_steps_stops_there(self):
        """[0] ou Ctrl+D à la pause d'après un palier : rien ne bascule
        plus, et l'arrêt dit la version où le checkout est resté."""
        for retour in ("0", EOFError()):
            with self.subTest(retour=retour):
                gestes = self.migrer(
                    ["2", self.depot, "1", "2", retour], arret=False
                )
                self.assertEqual(gestes, self.paliers(12, 13))
                self.assertIn(self.arret(13), self.ecran)

    def test_c_continues_to_the_next_step_then_pauses_after_the_last(self):
        gestes = self.migrer(["2", self.depot, "1", "2", "c", ""], arret=False)
        self.assertEqual(gestes, self.paliers(12, 14))
        self.assertNotIn(self.arret(14), self.ecran)

    def test_in_auto_mode_the_deadline_continues(self):
        """En mode automatique, la pause compte à rebours : l'échéance
        continue, après chaque palier."""
        upgrade = TodoUpgrade(todo=None)
        upgrade.auto_execute = True
        entendu = []

        def echeance(text, default, seconds):
            entendu.append(seconds)
            return default

        with mock.patch.dict(port.ORIGINAL, {"auto_ask.ask": echeance}):
            gestes = self.migrer(
                ["2", self.depot, "1", "2"], arret=False, upgrade=upgrade
            )
        self.assertEqual(gestes, self.paliers(12, 14))
        self.assertEqual(entendu, [TodoUpgrade.AUTO_DELAY] * 2)

    def test_a_stop_inside_a_step_names_the_checkout_version(self):
        """MigrationStop levée dans un palier, par une pause de la migration
        du code, le remote d'une branche à pousser ou le menu d'erreur d'un
        commit : rien d'autre ne part, et l'arrêt dit la version du
        checkout."""
        for nom, fait in (
            ("internal_module_upgrade", 3),
            ("todo_upgrade_execute", 4),
        ):
            with self.subTest(nom=nom):
                self.leve = {nom: MigrationStop()}
                gestes = self.migrer(["2", self.depot, "1", "2"], arret=False)
                self.assertEqual(gestes, self.paliers(12, 13)[:fait])
                self.assertIn(self.arret(13), self.ecran)


class TestLesPausesDuCodeMigre(unittest.TestCase):
    """Les pauses d'`internal_module_upgrade`, qu'appellent Upgrade Module
    et le palier G de la migration de base : après la migration du code,
    puis, vers 17 et 18, avant et après les vues migrées. Entrée continue ;
    [0] et Ctrl+D lèvent MigrationStop, et rien de ce qui suit la pause
    n'est lancé. `todo_upgrade_execute` et le clone du dépôt cible sont des
    doubles."""

    # Les pauses de chaque version, et les commandes lancées avant chacune.
    LANCEES = {14: [1], 17: [1, 1, 2], 18: [1, 1, 2]}

    def setUp(self):
        environnement = mock.patch.dict(os.environ)
        environnement.start()
        self.addCleanup(environnement.stop)

    def lancer(self, version, reponses):
        """(MigrationStop levée, commandes lancées, pauses posées) sur
        `reponses`, qui doivent toutes être lues."""
        upgrade = TodoUpgrade(todo=None)
        lancees = []
        upgrade.todo_upgrade_execute = lambda cmd, **kw: lancees.append(cmd)
        upgrade.check_and_clone_source_to_target_migration_code = (
            lambda *args: None
        )
        module = {
            "module_name": "forged_choice_module",
            "source_module_path": "/forged/source/forged_choice_module",
            "source_addons_path": "/forged/source",
            "target_addons_path": "/forged/target",
            "source_version_odoo": version - 1,
            "target_version_odoo": version,
        }
        arrete = False
        with (
            mock.patch.object(builtins, "input", side_effect=AssertionError),
            contextlib.redirect_stdout(io.StringIO()),
            ui.bind(ScriptedPort(list(reponses))) as scripte,
        ):
            try:
                upgrade.internal_module_upgrade(version, [module], [])
            except MigrationStop:
                arrete = True
        self.assertEqual(scripte.answers, [])
        pauses = [e for e in scripte.events if e.get("kind") == "choose"]
        return arrete, lancees, pauses

    def test_enter_at_each_pause_runs_everything(self):
        for version, lancees in self.LANCEES.items():
            with self.subTest(version=version):
                arrete, faites, pauses = self.lancer(
                    version, [""] * len(lancees)
                )
                self.assertFalse(arrete)
                self.assertEqual(len(faites), lancees[-1])
                self.assertEqual(len(pauses), len(lancees))
                for pause in pauses:
                    touches = [o["key"] for o in pause["options"]]
                    self.assertEqual(touches, ["c", "0"])

    def test_zero_or_ctrl_d_at_each_pause_stops_there(self):
        for version, lancees in self.LANCEES.items():
            for rang, avant in enumerate(lancees):
                for retour in ("0", EOFError()):
                    with self.subTest(
                        version=version, rang=rang, retour=retour
                    ):
                        arrete, faites, pauses = self.lancer(
                            version, [*[""] * rang, retour]
                        )
                        self.assertTrue(arrete)
                        self.assertEqual(len(faites), avant)
                        self.assertEqual(len(pauses), rang + 1)

    def test_a_closed_input_stops_at_the_first_pause(self):
        with closed_after(1):
            arrete, faites, pauses = self.lancer(14, [])
        self.assertTrue(arrete)
        self.assertEqual((len(faites), len(pauses)), (1, 1))


class TestLeRemoteAPousser(unittest.TestCase):
    """Le remote d'un dépôt dont la branche n'est pas poussée, demandé avant
    de cloner le dépôt de la version suivante : un remote quand le dépôt
    n'en a aucun (`check_and_clone_source_to_target_migration_code`), un
    « remote/branche » quand la branche n'en suit aucune
    (`get_local_branch_remote_actual_branch_git`). Vide, Ctrl+D et
    l'échéance du mode automatique disent de pousser la branche, puis
    lèvent MigrationStop avant toute autre commande git ; sans « / », le
    « remote/branche » est redemandé. Les commandes git sont des doubles."""

    def setUp(self):
        racine = tempfile.TemporaryDirectory()
        self.addCleanup(racine.cleanup)
        self.source = os.path.join(racine.name, "odoo16.0", "forged_repo")
        self.cible = os.path.join(racine.name, "odoo17.0", "forged_repo")
        os.makedirs(os.path.join(self.source, ".git"))
        environnement = mock.patch.dict(os.environ)
        environnement.start()
        self.addCleanup(environnement.stop)

    def cloner(self, reponses, sans_remote, auto=False):
        """(MigrationStop levée, commandes lancées, invites lues) ; le dépôt
        source n'a aucun remote avec `sans_remote`, sinon une branche qui
        n'en suit aucun. Une réponse qui est une exception est levée ;
        une invite de plus que de réponses fait échouer le test."""
        upgrade = TodoUpgrade(todo=None)
        upgrade.auto_execute = auto
        lancees, invites = [], []
        suite = iter(reponses)

        def executer(cmd, **kwargs):
            lancees.append(cmd)
            sortie = []
            if "--show-current" in cmd:
                sortie = ["16.0-forged\n"]
            elif "git branch -vv" in cmd:
                if sans_remote:
                    return 1, cmd, []
                sortie = ["* 16.0-forged abc1234 forged commit\n"]
            elif "get-url" in cmd:
                sortie = ["forged_repo_url\n"]
            return 0, cmd, sortie

        def repondre(prompt=""):
            invites.append(prompt)
            reponse = next(suite, AssertionError(f"sans réponse : {prompt}"))
            if isinstance(reponse, BaseException):
                raise reponse
            return reponse

        upgrade.todo_upgrade_execute = executer
        arrete = False
        ecran = io.StringIO()
        with (
            mock.patch.object(builtins, "input", repondre),
            mock.patch("select.select", return_value=([], [], [])),
            contextlib.redirect_stdout(ecran),
        ):
            try:
                upgrade.check_and_clone_source_to_target_migration_code(
                    17, self.source, self.cible
                )
            except MigrationStop:
                arrete = True
        self.ecran = ecran.getvalue()
        self.assertEqual(next(suite, None), None, "réponse non lue")
        return arrete, lancees, invites

    @staticmethod
    def git_vers_la_cible(lancees):
        return [c for c in lancees if "get-url" in c or "git clone" in c]

    def test_empty_or_ctrl_d_stops_before_cloning(self):
        for sans_remote in (True, False):
            for retour in ("", "  ", EOFError()):
                with self.subTest(sans_remote=sans_remote, retour=retour):
                    arrete, lancees, invites = self.cloner(
                        [retour], sans_remote
                    )
                    self.assertTrue(arrete)
                    self.assertEqual(len(invites), 1)
                    self.assertEqual(self.git_vers_la_cible(lancees), [])
                    self.assertIn(
                        t("Push the branch to its remote, then relaunch."),
                        self.ecran,
                    )

    def test_in_auto_mode_the_deadline_stops_without_waiting(self):
        for sans_remote in (True, False):
            with self.subTest(sans_remote=sans_remote):
                arrete, lancees, invites = self.cloner(
                    [], sans_remote, auto=True
                )
                self.assertTrue(arrete)
                self.assertEqual(invites, [])
                self.assertEqual(self.git_vers_la_cible(lancees), [])

    def test_a_remote_typed_clones_from_it(self):
        for sans_remote, reponse in (
            (True, " forged_remote "),
            (False, "forged_remote/16.0-forged"),
        ):
            with self.subTest(sans_remote=sans_remote):
                arrete, lancees, _invites = self.cloner([reponse], sans_remote)
                self.assertFalse(arrete)
                url = [c for c in lancees if "get-url" in c]
                self.assertEqual(len(url), 1)
                self.assertIn("git remote get-url forged_remote ", url[0])
                self.assertEqual(len(self.git_vers_la_cible(lancees)), 2)

    def test_a_remote_branch_without_a_slash_is_asked_again(self):
        for fin in ("forged_remote/16.0-forged", EOFError()):
            with self.subTest(fin=fin):
                arrete, lancees, invites = self.cloner(["x", fin], False)
                self.assertEqual(len(invites), 2)
                self.assertEqual(invites[0], invites[1])
                self.assertIn(f"{t('Not a remote/branch: ')}x", self.ecran)
                self.assertEqual(arrete, isinstance(fin, EOFError))


class TestLesInstantanesCOW(unittest.TestCase):
    """Les statistiques de migration › COW : deux instantanés à comparer,
    l'un puis l'autre ; la comparaison est un double."""

    SNAPS = [
        {"label": "forged_snap_before", "count": 3, "taken_at": "t1"},
        {"label": "forged_snap_after", "count": 4, "taken_at": "t2"},
        {"label": "forged_snap_final", "count": 5, "taken_at": "t3"},
    ]

    def comparer(self, *reponses, snaps=None):
        """Les paires comparées, et l'écran imprimé dans `self.ecran` ;
        une réponse restée non lue fait échouer le test."""
        upgrade = TodoUpgrade(todo=None)
        paires = []
        upgrade.diff_cow_views = lambda base, a, b: paires.append((a, b))
        suite = iter(reponses)
        ecran = io.StringIO()
        with (
            mock.patch.object(builtins, "input", side_effect=suite),
            contextlib.redirect_stdout(ecran),
        ):
            upgrade.stats_cow({"cow": snaps or self.SNAPS}, "forged_db")
        self.ecran = ecran.getvalue()
        self.assertEqual(next(suite, None), None, "réponse non lue")
        return paires

    def test_two_snapshots_by_number_or_name(self):
        self.assertEqual(
            self.comparer("1", "forged_snap_final"),
            [("forged_snap_before", "forged_snap_final")],
        )

    def test_back_an_empty_answer_or_ctrl_d_at_either_compare_nothing(self):
        for avant in ([], ["2"]):
            for retour in ("0", "", EOFError()):
                with self.subTest(avant=avant, retour=retour):
                    self.assertEqual(self.comparer(*avant, retour), [])

    def test_a_typo_is_said_and_asked_again(self):
        self.assertEqual(
            self.comparer("1,2", "1", "3", "1"),
            [("forged_snap_before", "forged_snap_after")],
        )
        self.assertEqual(self.ecran.count(t("Invalid choice: ")), 2)

    def test_the_second_choice_offers_the_others_only(self):
        """Le second choix n'offre plus le premier : son nom n'y est pas
        lu, et ses numéros ne vont que jusqu'au nombre qui reste."""
        self.assertEqual(
            self.comparer("1", "forged_snap_before", "3", "1"),
            [("forged_snap_before", "forged_snap_after")],
        )
        self.assertEqual(self.ecran.count(t("Invalid choice: ")), 2)

    def test_a_single_snapshot_asks_nothing(self):
        self.assertEqual(self.comparer(snaps=self.SNAPS[:1]), [])
        self.assertIn(t("Need two snapshots to diff."), self.ecran)


class Reprise(unittest.TestCase):
    """Une migration arrêtée au premier de ses deux paliers, vers 16 : le
    journal de migration est un fichier d'un répertoire courant jetable,
    sous lequel `archive_progression` écrit ses archives (private/…)."""

    # Les fonctions qui effacent la progression, ou l'archivent avant.
    EFFACENT = (
        "archive_progression",
        "rewind_progression",
        "rewind_version_bump",
    )

    PROGRESSION = {
        "migration_file": "./image_db/forged_resume.zip",
        "config_database_name": "forged_resume_db",
        "target_odoo_version": "16.0",
        "state_0_install_odoo": True,
        "state_1_restore_database": True,
        "state_4_switch_odoo_lst": [True, False],
    }

    def setUp(self):
        dossier = tempfile.TemporaryDirectory()
        self.addCleanup(dossier.cleanup)
        self.addCleanup(os.chdir, os.getcwd())
        os.chdir(dossier.name)
        self.journal = os.path.join(dossier.name, "migration_log.json")
        patcher = mock.patch.object(
            todo_upgrade, "UPGRADE_DATABASE_CONFIG_LOG", self.journal
        )
        patcher.start()
        self.addCleanup(patcher.stop)

    def repondre(self, action, reponses):
        """Ce que rend `action()`, chaque `input` répondu par `reponses` ;
        l'écran dans `self.ecran`, les invites passées à `input` dans
        `self.invites`, celles des fonctions d'EFFACENT qui ont été
        appelées dans `self.effacements` ; une réponse restée non lue fait
        échouer le test."""
        suite = iter(reponses)
        ecran = io.StringIO()
        with contextlib.ExitStack() as pile:
            entree = pile.enter_context(
                mock.patch.object(builtins, "input", side_effect=suite)
            )
            espions = {
                nom: pile.enter_context(
                    mock.patch.object(
                        TodoUpgrade, nom, side_effect=getattr(TodoUpgrade, nom)
                    )
                )
                for nom in self.EFFACENT
            }
            pile.enter_context(contextlib.redirect_stdout(ecran))
            rendu = action()
        self.ecran = ecran.getvalue()
        self.invites = [appel.args[0] for appel in entree.call_args_list]
        self.effacements = [
            n for n, espion in espions.items() if espion.called
        ]
        self.assertEqual(next(suite, None), None, "réponse non lue")
        return rendu

    @staticmethod
    def archives():
        return glob.glob("private/odoo/migration/*/migration_log/*.json")

    def attendu(self, rembobiner, *args):
        """La progression que rend `rembobiner(PROGRESSION, *args)`, ce
        qu'il imprime tu."""
        with contextlib.redirect_stdout(io.StringIO()):
            return rembobiner(dict(self.PROGRESSION), *args)


class TestLaReprise(Reprise):
    """Upgrade Odoo - Migration Database, une migration en cours : la
    reprise par le port, sur une progression qui n'est pas écrite ici
    (l'appelant l'écrit quand elle change)."""

    def reprendre(self, *reponses, auto=False, delai=None):
        """La reprise par le port ; avec `auto`, en mode automatique, où
        une question à compte à rebours imprimerait « ⏱ », un compte de
        `delai` secondes quand il est donné."""
        upgrade = TodoUpgrade(todo=None)
        if delai is not None:
            upgrade.AUTO_DELAY = delai
        if auto:
            upgrade.auto_execute = True
            auto_ask.export(True, upgrade.AUTO_DELAY)
            self.addCleanup(auto_ask.export, False)
        progression = dict(self.PROGRESSION)
        return self.repondre(
            lambda: upgrade.prompt_resume(progression), reponses
        )

    def test_an_empty_answer_or_c_continues_without_a_question(self):
        """La réponse vide prend le défaut marqué, [c], et « c » tapé, sans
        casse, continue aussi : sans confirmation ni compte à rebours."""
        for reponse in ("", "c", "C"):
            with self.subTest(reponse=reponse):
                rendu = self.reprendre(reponse)
                self.assertEqual(rendu, (self.PROGRESSION, False))
                self.assertEqual(self.invites, [": "])
                self.assertNotIn("⏱", self.ecran)
                self.assertEqual(self.effacements, [])
        self.assertIn(
            f"[c] {t('Continue where it stopped')} {t('(default)')}\n",
            self.ecran,
        )
        self.assertEqual(self.archives(), [])

    def test_in_auto_mode_the_deadline_continues(self):
        """En mode automatique, la reprise compte à rebours AUTO_DELAY
        secondes, et son échéance prend [c] : une reprise automatique
        n'attend pas une frappe qui ne vient pas."""
        from script.todo.ui import port

        entendu = []

        def echeance(texte, defaut, secondes):
            entendu.append((defaut, secondes))
            return defaut

        with mock.patch.dict(port.ORIGINAL, {"auto_ask.ask": echeance}):
            rendu = self.reprendre(auto=True)
        self.assertEqual(rendu, (self.PROGRESSION, False))
        self.assertEqual(entendu, [("c", TodoUpgrade.AUTO_DELAY)])
        self.assertEqual(self.effacements, [])
        self.assertEqual(self.archives(), [])

    def test_back_or_ctrl_d_quits_and_erases_nothing(self):
        for reponse in ("0", EOFError()):
            with self.subTest(reponse=reponse):
                self.assertIsNone(self.reprendre(reponse))
                self.assertEqual(self.effacements, [])
        self.assertEqual(self.archives(), [])

    def test_a_typo_is_said_and_asked_again(self):
        """« q » ne se lit ni comme un numéro, ni comme une lettre, ni
        comme un nom de la liste : une faute, comme un numéro qu'elle
        n'affiche pas ; la question revient."""
        self.assertIsNone(self.reprendre("q", "9", "0"))
        self.assertEqual(self.ecran.count(t("Invalid choice: ")), 2)
        self.assertEqual(self.archives(), [])

    def test_new_or_keep_the_zip_archive_the_log_once_confirmed(self):
        cas = (
            ("n", {}),
            ("r", {"migration_file": "./image_db/forged_resume.zip"}),
        )
        for nombre, (lettre, reste) in enumerate(cas, 1):
            with self.subTest(lettre=lettre):
                progression, change = self.reprendre(lettre, "y")
                self.assertTrue(change)
                self.assertEqual(
                    {k: v for k, v in progression.items() if v}, reste
                )
                self.assertEqual(len(self.archives()), nombre)
                self.assertEqual(self.effacements, ["archive_progression"])
        self.assertIn(
            f"[n] {t('New migration, erase everything')}\n", self.ecran
        )
        self.assertEqual(
            self.invites[-1],
            f"💬 {t('Keep the zip only, ask every question again')}."
            f" {t('Confirm?')} {t('[y/N]: ')}",
        )

    def test_a_step_by_its_number_or_its_name_rewinds_once_confirmed(self):
        """L'étape 0 par le numéro que la liste affiche, [1], ou par son
        nom, puis oui : la progression rembobinée, sans archive. La
        confirmation nomme l'étape."""
        attendu = self.attendu(TodoUpgrade.rewind_progression, 0)
        for reponse in ("1", f"{t('Step')} 0"):
            with self.subTest(reponse=reponse):
                self.assertEqual(self.reprendre(reponse, "y"), (attendu, True))
                self.assertEqual(self.effacements, ["rewind_progression"])
        self.assertNotIn("state_0_install_odoo", attendu)
        self.assertIn(f"[1] {t('Step')} 0 · ", self.ecran)
        self.assertTrue(
            self.invites[-1].startswith(
                f"💬 {t('Step')} 0 : {t('Replay from that step')}"
            )
        )
        self.assertEqual(self.archives(), [])

    def test_a_bump_by_its_number_or_its_name_rewinds_once_confirmed(self):
        """Le palier vers 15 par son numéro, [6], ou par son nom, puis oui :
        la progression rembobinée, sans archive. La confirmation nomme le
        palier et dit qu'il recrée la base intermédiaire, comme la liste."""
        attendu = self.attendu(TodoUpgrade.rewind_version_bump, 0)
        self.assertEqual(attendu["state_4_switch_odoo_lst"], [False, False])
        for reponse in ("6", f"{t('Step')} 4.15"):
            with self.subTest(reponse=reponse):
                self.assertEqual(self.reprendre(reponse, "o"), (attendu, True))
                self.assertEqual(self.effacements, ["rewind_version_bump"])
        self.assertIn(f"[6] {t('Step')} 4.15 · ", self.ecran)
        self.assertEqual(
            self.invites[-1],
            f"💬 {t('Step')} 4.15 : Odoo 15.0 —"
            f" {t('rebuilds the intermediate database')}."
            f" {t('Confirm?')} {t('[y/N]: ')}",
        )
        self.assertEqual(self.archives(), [])

    def test_an_erasing_answer_not_confirmed_changes_nothing(self):
        """n, r, une étape ou un palier, puis une réponse vide, « n »,
        « non », Ctrl+D, ou une faute, qui est dite et redemandée, puis
        « n » ou Ctrl+D à la confirmation : rien d'archivé ni de
        rembobiné, et la question revient ; [0] quitte ensuite."""
        refus = ([""], ["n"], ["non"], [EOFError()])
        refus += (["x", "n"], ["x", EOFError()])
        for efface in ("n", "r", "1", f"{t('Step')} 4.15"):
            for non in refus:
                with self.subTest(efface=efface, non=non):
                    self.assertIsNone(self.reprendre(efface, *non, "0"))
                    self.assertEqual(self.effacements, [])
                    fautes = self.ecran.count(t("Answer yes or no: "))
                    self.assertEqual(fautes, int("x" in non))
        self.assertEqual(self.archives(), [])

    def test_ctrl_d_at_the_confirmation_rewinds_nothing(self):
        """Hors mode automatique, Ctrl+D à la confirmation vaut non : la
        question de la reprise revient, rien n'est rembobiné."""
        for efface in ("3", f"{t('Step')} 4.15", "r"):
            with self.subTest(efface=efface):
                rendu = self.reprendre(efface, EOFError(), "0")
                self.assertIsNone(rendu)
                self.assertNotIn("⏱", self.ecran)
                self.assertEqual(self.effacements, [])
        self.assertEqual(self.archives(), [])

    def test_the_countdown_at_the_confirmation_rewinds_nothing(self):
        """En mode automatique, une étape ou « n » tapée au compte à
        rebours de la reprise, puis la confirmation laissée au sien, sur
        une entrée qui ne dit plus rien sans être fermée : son échéance
        prend le défaut, non, rien n'est archivé ni rembobiné, et
        l'échéance de la reprise, qui revient, continue."""
        lecture, ecriture = os.pipe()
        self.addCleanup(os.close, ecriture)
        entree = os.fdopen(lecture)
        self.addCleanup(entree.close)
        for efface in ("3", "n"):
            os.write(ecriture, f"{efface}\n".encode())
            with (
                self.subTest(efface=efface),
                mock.patch.object(sys, "stdin", entree),
            ):
                rendu = self.reprendre(auto=True, delai=0.1)
                self.assertEqual(rendu, (self.PROGRESSION, False))
                non = t("Answer no")
                self.assertIn(f"⏱ → {t('Enter')} ({non})", self.ecran)
                self.assertEqual(self.effacements, [])
        self.assertEqual(self.archives(), [])

    def test_an_answer_no_screen_returns_changes_nothing(self):
        """« q » de l'écran Textual, ou une chaîne qu'aucun écran ne rend
        (un palier hors de la migration) : None, rien d'archivé."""
        upgrade = TodoUpgrade(todo=None)
        ctx = upgrade.resume_context(dict(self.PROGRESSION))
        for reponse in ("q", "4.17", "x"):
            with self.subTest(reponse=reponse):
                rendu = upgrade.apply_resume_answer(
                    dict(self.PROGRESSION), reponse, ctx
                )
                self.assertIsNone(rendu)
        self.assertEqual(self.archives(), [])


class TestLEtapeARejouer(Reprise):
    """« b » à une invite de la migration : l'étape à rejouer, puis la
    progression rembobinée et écrite dans le journal."""

    def rejouer(self, *reponses):
        upgrade = TodoUpgrade(todo=None)
        upgrade.dct_progression = dict(self.PROGRESSION)
        return self.repondre(upgrade.rewind_to_chosen_step, reponses)

    def test_a_step_by_its_number_or_its_name_is_written_once_confirmed(
        self,
    ):
        attendu = self.attendu(TodoUpgrade.rewind_progression, 0)
        for reponse in ("1", f"{t('Step')} 0"):
            with self.subTest(reponse=reponse):
                self.assertTrue(self.rejouer(reponse, "y"))
                self.assertEqual(self.effacements, ["rewind_progression"])
                with open(self.journal) as journal:
                    ecrit = json.load(journal)
                for date in ("date_create", "date_update"):
                    ecrit.pop(date)
                self.assertEqual(ecrit, attendu)
        self.assertIn(f"[1] {t('Step')} 0 · ", self.ecran)
        self.assertTrue(self.invites[-1].startswith(f"💬 {t('Step')} 0 : "))

    def test_a_step_not_confirmed_writes_nothing(self):
        """Une étape, puis une réponse vide, « n », Ctrl+D, ou une faute,
        dite puis redemandée, puis « n » à la confirmation : rien de
        rembobiné ni d'écrit."""
        for refus in ([""], ["n"], [EOFError()], ["x", "n"]):
            with self.subTest(refus=refus):
                self.assertFalse(self.rejouer("1", *refus))
                self.assertEqual(self.effacements, [])
        self.assertFalse(os.path.exists(self.journal))

    def test_back_an_empty_answer_or_ctrl_d_writes_nothing(self):
        for reponse in ("0", "", EOFError()):
            with self.subTest(reponse=reponse):
                self.assertFalse(self.rejouer(reponse))
                self.assertEqual(self.effacements, [])
        self.assertFalse(os.path.exists(self.journal))

    def test_a_typo_is_said_and_asked_again(self):
        self.assertFalse(self.rejouer("6", "x", "0"))
        self.assertEqual(self.ecran.count(t("Invalid choice: ")), 2)
        self.assertFalse(os.path.exists(self.journal))


if __name__ == "__main__":
    unittest.main()
