#!/usr/bin/env python3
# © 2026 TechnoLibre (http://www.technolibre.ca)
# License AGPL-3.0 or later (http://www.gnu.org/licenses/agpl)
"""Les choix des écrans de todo.py suivent les règles des sélecteurs.

Un numéro tel que la liste l'écrit, ou le nom exact qu'elle affiche ;
[0] Retour ; une réponse vide qui prend le défaut marqué, ou revient sans
lui ; une réponse invalide dite, puis la question reposée ; Ctrl+D qui
revient. Chaque réponse vient d'un double d'`input`, qui finit par une
réponse acceptée ou par « 0 » ; rien n'écrit dans env_var.sh ni dans les
préférences, et ce qu'un choix lancerait est un double qui note son appel.
"""

import contextlib
import getpass
import io
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from script.todo import todo as todo_module
from script.todo import todo_i18n
from script.todo.todo import TODO
from script.todo.todo_i18n import t


def joue(action, *reponses):
    """(ce que rend `action()`, ce qu'elle imprime), chaque `input`
    répondu par `reponses`, dans l'ordre ; une réponse qui est une
    exception est levée à sa place, EOFError pour Ctrl+D."""
    with (
        patch("builtins.input", side_effect=reponses),
        contextlib.redirect_stdout(io.StringIO()) as sortie,
    ):
        rendu = action()
    return rendu, sortie.getvalue()


def joue_tout(action, *reponses):
    """Comme `joue`, avec en troisième les réponses qu'`action` n'a pas
    lues : une liste vide quand elle les a toutes lues."""
    suite = iter(reponses)
    with (
        patch("builtins.input", side_effect=suite),
        contextlib.redirect_stdout(io.StringIO()) as sortie,
    ):
        rendu = action()
    return rendu, sortie.getvalue(), list(suite)


# `set_lang` y est un double ; ENV_VAR_FILE détourné vers un fichier qui
# n'existe pas fait qu'un `set_lang` réel n'y écrirait rien non plus, et
# c'est ce que la garde de test_todo_i18n exige de chaque test qui le nomme.
@patch.object(todo_i18n, "ENV_VAR_FILE", "/nonexistent/env_var.sh")
class TestLaLangue(unittest.TestCase):
    """La langue du premier lancement, puis Configuration › Language /
    Langue ; `set_lang`, qui écrit env_var.sh, est un double."""

    def setUp(self):
        self.todo = TODO.__new__(TODO)
        patcher = patch.object(todo_module, "set_lang")
        self.set_lang = patcher.start()
        self.addCleanup(patcher.stop)

    def test_the_first_launch_takes_a_number_or_a_shown_name(self):
        cas = (
            (["1"], "fr"),
            (["English"], "en"),
            (["01", "2"], "en"),
            (["français", "Français"], "fr"),
        )
        with patch.object(
            todo_module, "lang_is_configured", return_value=False
        ):
            for reponses, langue in cas:
                with self.subTest(reponses=reponses):
                    self.set_lang.reset_mock()
                    _, sortie = joue(self.todo._ask_language, *reponses)
                    self.set_lang.assert_called_once_with(langue)
                    fautes = sortie.count(t("Invalid choice: "))
                    self.assertEqual(fautes, len(reponses) - 1)

    def test_the_first_launch_left_open_keeps_no_language(self):
        # [0], une réponse vide ou Ctrl+D : rien n'est gardé, et TODO
        # redemande au lancement suivant.
        with patch.object(
            todo_module, "lang_is_configured", return_value=False
        ):
            for reponse in ("0", "", EOFError()):
                with self.subTest(reponse=reponse):
                    _, sortie = joue(self.todo._ask_language, reponse)
                    self.assertIn("[0] ", sortie)
        self.set_lang.assert_not_called()

    def test_the_first_launch_says_back_and_faults_in_both_languages(self):
        # Avant tout choix de langue, les lignes du port parlent les deux
        # langues, comme la question ; la langue du processus, le français
        # posé ici quel que soit l'ordre des tests, revient ensuite.
        with (
            patch.object(todo_i18n, "_current_lang", "fr"),
            patch.object(
                todo_module, "lang_is_configured", return_value=False
            ),
        ):
            _, sortie, reste = joue_tout(self.todo._ask_language, "x", "0")
            self.assertEqual(todo_i18n._current_lang, "fr")
        self.assertIn("[0] 🔙 Retour / Back\n", sortie)
        self.assertIn("Choix invalide : / Invalid choice: x\n", sortie)
        self.assertEqual(reste, [])
        self.set_lang.assert_not_called()

    def test_a_configured_language_asks_nothing(self):
        with patch.object(
            todo_module, "lang_is_configured", return_value=True
        ):
            _, sortie = joue(self.todo._ask_language)
        self.assertEqual(sortie, "")
        self.set_lang.assert_not_called()

    def test_the_language_changes_by_number_or_shown_name(self):
        for reponses, langue in (
            (["2"], "en"),
            ([t("French")], "fr"),
            (["x", "+1", "1"], "fr"),
        ):
            with self.subTest(reponses=reponses):
                self.set_lang.reset_mock()
                rendu, sortie = joue(self.todo._change_language, *reponses)
                self.set_lang.assert_called_once_with(langue)
                self.assertIsNone(rendu)
                fautes = sortie.count(t("Invalid choice: "))
                self.assertEqual(fautes, len(reponses) - 1)

    def test_back_or_an_empty_answer_changes_nothing(self):
        for reponse in ("0", "", EOFError()):
            with self.subTest(reponse=reponse):
                rendu, _ = joue(self.todo._change_language, reponse)
                self.assertIs(rendu, False)
        self.set_lang.assert_not_called()


class TestLesPreferences(unittest.TestCase):
    """Configuration › QEMU deployment interface : la valeur courante est
    le défaut marqué ; les préférences sont un dict."""

    def setUp(self):
        self.todo = TODO.__new__(TODO)
        self.prefs = {"qemu_deploy_ui": "tui"}
        prefs = todo_module.todo_prefs
        for patcher in (
            patch.object(prefs, "get", side_effect=self.prefs.get),
            patch.object(prefs, "set", side_effect=self.prefs.__setitem__),
        ):
            patcher.start()
            self.addCleanup(patcher.stop)

    def edit(self, *reponses):
        return joue(lambda: self.todo._pref_edit("qemu_deploy_ui"), *reponses)

    def test_a_value_by_its_number_as_shown(self):
        _, sortie = self.edit("03", "+3", "3")
        self.assertEqual(self.prefs["qemu_deploy_ui"], "cli")
        self.assertEqual(sortie.count(t("Invalid choice: ")), 2)
        self.assertIn(f"✅ {t('QEMU deployment interface')} :", sortie)

    def test_the_current_value_is_the_default_an_empty_answer_keeps(self):
        _, sortie = self.edit("")
        self.assertIn(f"[2] {t('TUI form')} {t('(default)')}\n", sortie)
        self.assertEqual(self.prefs["qemu_deploy_ui"], "tui")

    def test_back_writes_nothing(self):
        for reponse in ("0", EOFError()):
            with self.subTest(reponse=reponse):
                with patch.object(todo_module.todo_prefs, "set") as ecrit:
                    _, sortie = self.edit(reponse)
                ecrit.assert_not_called()
                self.assertNotIn("✅", sortie)


class TestUnePreferenceGardee(unittest.TestCase):
    """Le vrai magasin des préférences, son fichier dans un répertoire
    temporaire : garder la valeur courante n'y écrit rien, si bien qu'une
    préférence jamais réglée suit encore le défaut de TODO."""

    def setUp(self):
        self.todo = TODO.__new__(TODO)
        racine = tempfile.TemporaryDirectory()
        self.addCleanup(racine.cleanup)
        self.fichier = Path(racine.name) / "todo_prefs.json"
        patcher = patch.object(
            todo_module.todo_prefs, "_path", return_value=self.fichier
        )
        patcher.start()
        self.addCleanup(patcher.stop)

    def edit(self, *reponses):
        return joue(lambda: self.todo._pref_edit("qemu_deploy_ui"), *reponses)

    def test_keeping_the_current_value_writes_nothing(self):
        # « ask », le défaut de TODO, est le [1] marqué de la liste.
        for reponse in ("", "1"):
            with self.subTest(reponse=reponse):
                _, sortie = self.edit(reponse)
                marque = f"[1] {t('Ask every time')} {t('(default)')}\n"
                self.assertIn(marque, sortie)
                self.assertFalse(self.fichier.exists())
                self.assertNotIn("✅", sortie)

    def test_another_value_is_written(self):
        _, sortie = self.edit("3")
        self.assertEqual(
            json.loads(self.fichier.read_text(encoding="utf-8")),
            {"qemu_deploy_ui": "cli"},
        )
        self.assertIn(f"✅ {t('QEMU deployment interface')} :", sortie)


class Execute:
    """Le double d'`Execute` : note chaque commande, n'en lance aucune."""

    def __init__(self):
        self.commandes = []

    def exec_command_live(self, cmd, **kwargs):
        self.commandes.append(cmd)
        return 0


ENTREES = [
    ("forged-a", {"hostname": "192.0.2.10", "user": "forged"}),
    ("forged-b", {}),
]


class TestLaCibleSSH(unittest.TestCase):
    """La saisie à la main ou un hôte de ~/.ssh/config, puis l'hôte, que
    lisent le proxy SOCKS et le montage sshfs ; ~/.ssh/config est un
    double."""

    def setUp(self):
        self.todo = TODO.__new__(TODO)
        patcher = patch.object(
            TODO, "_ssh_config_entries", return_value=ENTREES
        )
        patcher.start()
        self.addCleanup(patcher.stop)

    def cible(self, *reponses):
        return joue(self.todo._ask_ssh_target, *reponses)

    def test_a_host_by_its_number_or_its_alias(self):
        # L'utilisateur est le User que déclare ~/.ssh/config, et sans lui
        # celui de la session.
        for reponses, attendu in (
            (["2", "1"], ("forged-a", "forged", "192.0.2.10", "forged-a")),
            (
                ["2", "forged-b"],
                ("forged-b", getpass.getuser(), "forged-b", "forged-b"),
            ),
        ):
            with self.subTest(reponses=reponses):
                rendu, sortie = self.cible(*reponses)
                self.assertEqual(rendu[:4], attendu)
                self.assertIs(rendu[4], True)
                self.assertIn("[1] forged-a (192.0.2.10) [forged]\n", sortie)

    def test_an_empty_answer_types_the_address_by_hand(self):
        rendu, sortie = self.cible("", "forged@198.51.100.7")
        self.assertEqual(
            rendu,
            (
                "forged@198.51.100.7",
                "forged",
                "198.51.100.7",
                "198.51.100.7",
                False,
            ),
        )
        self.assertIn(f"[1] {t('Manual entry')} {t('(default)')}", sortie)

    def test_back_at_either_list_gives_up(self):
        for reponses in (
            ["0"],
            [EOFError()],
            ["2", "0"],
            ["2", ""],
            ["2", EOFError()],
        ):
            with self.subTest(reponses=reponses):
                rendu, _ = self.cible(*reponses)
                self.assertIsNone(rendu)

    def test_a_typo_asks_again(self):
        rendu, sortie = self.cible("3", "x", "2", "forged-A", "01", "1")
        self.assertEqual(rendu[0], "forged-a")
        self.assertEqual(sortie.count(t("Invalid choice: ")), 4)

    def test_ctrl_d_at_the_typed_host_gives_up(self):
        # Ctrl+D à l'hôte tapé, après la liste : None, comme une réponse
        # vide.
        for avant in ("1", ""):
            with self.subTest(avant=avant):
                rendu, _, reste = joue_tout(
                    self.todo._ask_ssh_target, avant, EOFError()
                )
                self.assertIsNone(rendu)
                self.assertEqual(reste, [])

    def test_ctrl_d_at_the_socks_port_opens_nothing(self):
        # La cible choisie, puis Ctrl+D au port du proxy SOCKS : aucun
        # tunnel.
        self.todo.execute = Execute()
        self.todo._first_free_port = lambda debut, essais=20: debut
        rendu, _, reste = joue_tout(
            self.todo._deploy_socks_proxy, "2", "1", EOFError()
        )
        self.assertIsNone(rendu)
        self.assertEqual(reste, [])
        self.assertEqual(self.todo.execute.commandes, [])

    def test_neither_tunnel_nor_mount_without_a_target(self):
        # Les deux appelants reviennent sur [0] avant de rien lancer ni
        # créer : ni ssh, ni répertoire de montage.
        self.todo.execute = Execute()
        with patch("os.makedirs") as cree:
            for appelant in ("_deploy_socks_proxy", "_configure_sshfs"):
                with self.subTest(appelant=appelant):
                    joue(getattr(self.todo, appelant), "0")
        self.assertEqual(self.todo.execute.commandes, [])
        cree.assert_not_called()


class TestLaRedirectionDePort(unittest.TestCase):
    """Deploy › SSH port forwarding : un hôte de ~/.ssh/config ou une
    adresse tapée ; la sonde du port distant et le tunnel sont des
    doubles."""

    def setUp(self):
        self.todo = TODO.__new__(TODO)
        self.todo.execute = Execute()
        self.hotes = ["forged-a", "forged-b"]
        for nom, valeur in (
            ("_ssh_config_hosts", lambda: self.hotes),
            ("_remote_port_open", lambda host, port: True),
            ("_port_is_free", lambda port: True),
        ):
            patcher = patch.object(self.todo, nom, valeur)
            patcher.start()
            self.addCleanup(patcher.stop)

    def tunnel(self, *reponses):
        _, sortie = joue(self.todo._deploy_port_forward, *reponses)
        return self.todo.execute.commandes, sortie

    def test_a_host_by_its_number_or_its_name(self):
        for reponses, hote in (
            (["2"], "forged-b"),
            (["forged-a"], "forged-a"),
        ):
            with self.subTest(reponses=reponses):
                self.todo.execute.commandes.clear()
                commandes, _ = self.tunnel(*reponses, "", "")
                self.assertEqual(
                    commandes, [f"ssh -N -L 8069:localhost:8069 {hote}"]
                )

    def test_another_host_is_typed_after_the_list(self):
        commandes, sortie = self.tunnel("3", "forged@192.0.2.9", "", "")
        self.assertIn(f"[3] {t('Type an address')}\n", sortie)
        self.assertEqual(
            commandes, ["ssh -N -L 8069:localhost:8069 forged@192.0.2.9"]
        )

    def test_without_a_declared_host_the_address_is_asked(self):
        self.hotes = []
        commandes, sortie = self.tunnel("forged-c", "", "")
        self.assertNotIn("[0]", sortie)
        self.assertEqual(commandes, ["ssh -N -L 8069:localhost:8069 forged-c"])

    def test_back_or_no_address_opens_nothing(self):
        for reponses in (
            ["0"],
            [""],
            [EOFError()],
            ["3", ""],
            ["3", EOFError()],
        ):
            with self.subTest(reponses=reponses):
                commandes, _ = self.tunnel(*reponses)
                self.assertEqual(commandes, [])
        self.hotes = []
        commandes, sortie = self.tunnel("")
        self.assertEqual(commandes, [])
        self.assertIn(t("Cancelled."), sortie)
        commandes, _ = self.tunnel(EOFError())
        self.assertEqual(commandes, [])

    def test_zero_typed_as_the_address_opens_nothing(self):
        # « 0 » tapé comme adresse vaut une réponse vide : il suit une
        # liste où [0] veut dire Retour, et l'hôte « 0 » désigne la machine
        # locale. Ni sonde ni tunnel ; les deux réponses vides qui suivent
        # répondraient aux ports si la question continuait.
        sondes = []
        with patch.object(
            self.todo,
            "_remote_port_open",
            lambda host, port: sondes.append(host),
        ):
            for hotes, reponses in ((self.hotes, ["3", "0"]), ([], ["0"])):
                with self.subTest(reponses=reponses):
                    self.hotes = hotes
                    self.todo.execute.commandes.clear()
                    commandes, sortie = self.tunnel(*reponses, "", "")
                    self.assertEqual(commandes, [])
                    self.assertIn(t("Cancelled."), sortie)
        self.assertEqual(sondes, [])

    def test_ctrl_d_at_either_port_probes_and_opens_nothing(self):
        # Ctrl+D au port distant, ou au port local après un port distant
        # vide : ni sonde ni tunnel, et chaque réponse est lue.
        sondes = []
        self.todo._remote_port_open = lambda host, port: sondes.append(host)
        for apres in ([EOFError()], ["", EOFError()]):
            with self.subTest(apres=len(apres)):
                _, _, reste = joue_tout(
                    self.todo._deploy_port_forward, "1", *apres
                )
                self.assertEqual(reste, [])
        self.assertEqual(sondes, [])
        self.assertEqual(self.todo.execute.commandes, [])

    def test_a_typo_asks_again(self):
        commandes, sortie = self.tunnel("forged-B", "01", "1", "", "")
        self.assertEqual(sortie.count(t("Invalid choice: ")), 2)
        self.assertEqual(commandes, ["ssh -N -L 8069:localhost:8069 forged-a"])


class TestLAnalyse(unittest.TestCase):
    """Execute › Analyse : la source d'une analyse, puis « aller plus
    loin » ; la base, la sauvegarde et ce qu'une entrée lance sont des
    doubles."""

    def setUp(self):
        self.todo = TODO.__new__(TODO)
        self.demandes = []
        self.todo._analyse_select_database = lambda: (
            self.demandes.append("base") or "forged_db"
        )
        self.todo.db_manager = type(
            "Bases",
            (),
            {
                "select_backup_path": lambda _s: (
                    self.demandes.append("zip") or "/forged/copie.zip"
                )
            },
        )()

    def test_a_source_by_its_number(self):
        for reponses, attendu in (
            (["1"], (False, "forged_db")),
            (["2"], (True, "/forged/copie.zip")),
            (["3", "01", "1"], (False, "forged_db")),
        ):
            with self.subTest(reponses=reponses):
                rendu, sortie = joue(
                    self.todo._analyse_select_source, *reponses
                )
                self.assertEqual(rendu, attendu)
                fautes = sortie.count(t("Invalid choice: "))
                self.assertEqual(fautes, len(reponses) - 1)

    def test_back_asks_for_no_database_and_no_backup(self):
        for reponse in ("0", "", EOFError()):
            with self.subTest(reponse=reponse):
                rendu, sortie = joue(self.todo._analyse_select_source, reponse)
                self.assertIsNone(rendu)
                self.assertIn(f"[0] {t('Back')}", sortie)
        self.assertEqual(self.demandes, [])

    def test_ctrl_d_at_the_backup_path_analyses_nothing(self):
        """Une sauvegarde, puis Ctrl+D au chemin tapé du vrai
        `select_backup_path`, sans le parcours : ni base ni sauvegarde
        analysée."""
        from script.analyse import analyse_custom_field
        from script.todo import database_manager

        self.todo.db_manager = database_manager.DatabaseManager(None, None)
        with (
            patch.object(database_manager, "todo_file_browser", None),
            patch.object(analyse_custom_field, "collect") as base,
            patch.object(analyse_custom_field, "collect_from_backup") as zip_,
        ):
            rendu, _, reste = joue_tout(
                self.todo.execute_analyse_custom_field, "2", EOFError()
            )
        self.assertIsNone(rendu)
        self.assertEqual(reste, [])
        base.assert_not_called()
        zip_.assert_not_called()

    def suite(self, *reponses, rend=None):
        """Les rangs que reçoit le `handler` d'« aller plus loin », qui
        rend `rend`, et ce qui s'imprime."""
        rangs = []
        choix = [
            {"prompt_description": t("Show every entry")},
            {"prompt_description": t("Export as JSON")},
        ]
        _, sortie = joue(
            lambda: self.todo._analyse_follow_up(
                choix, lambda rang: rangs.append(rang) or rend
            ),
            *reponses,
        )
        return rangs, sortie

    def test_going_further_asks_again_until_back(self):
        rangs, sortie = self.suite("2", "1", "0")
        self.assertEqual(rangs, [2, 1])
        self.assertIn(f"[2] {t('Export as JSON')}\n", sortie)
        self.assertEqual(sortie.count(t("Go further")), 3)

    def test_going_further_a_typo_asks_again_and_empty_goes_back(self):
        rangs, sortie = self.suite("x", "01", "2", "")
        self.assertEqual(rangs, [2])
        self.assertEqual(sortie.count(t("Invalid choice: ")), 2)

    def test_going_further_closes_on_ctrl_d(self):
        rangs, _ = self.suite("2", EOFError())
        self.assertEqual(rangs, [2])

    def test_a_handler_that_returns_false_closes_the_list(self):
        rangs, _ = self.suite("1", rend=False)
        self.assertEqual(rangs, [1])


class TestLAuditDesDependances(unittest.TestCase):
    """Security › pip-audit : l'environnement à auditer, parmi ceux qui
    sont installés, du plus récent au plus ancien. Le catalogue des
    versions est un double, comme les répertoires des environnements et
    la commande, que rien ne lance."""

    VERSIONS = [
        {"erplibre_version": "forged_env_a", "odoo_version": "16.0"},
        {
            "erplibre_version": "forged_env_b",
            "odoo_version": "17.0",
            "default": True,
        },
        {"erplibre_version": "forged_env_c", "odoo_version": "18.0"},
    ]

    def setUp(self):
        self.todo = TODO.__new__(TODO)
        self.todo.execute = Execute()
        installes = {".venv.forged_env_a", ".venv.forged_env_b"}
        catalogue = (self.VERSIONS, [], "odoo16.0")
        self.enterContext(
            patch.object(todo_module, "get_odoo_version", lambda: catalogue)
        )
        self.enterContext(
            patch.object(
                todo_module.os.path, "isdir", lambda p: p in installes
            )
        )
        self.enterContext(
            patch.object(todo_module.os.path, "isfile", lambda p: True)
        )

    def audit(self, *reponses):
        _, sortie = joue(self.todo.execute_pip_audit, *reponses)
        return self.todo.execute.commandes, sortie

    def test_an_installed_environment_by_number_or_name(self):
        for reponse, env in (
            ("1", "forged_env_b"),
            ("forged_env_a", "forged_env_a"),
        ):
            with self.subTest(reponse=reponse):
                self.todo.execute.commandes = []
                commandes, _ = self.audit(reponse)
                self.assertEqual(
                    commandes,
                    [
                        f"pip-audit -r requirement/requirements.{env}.txt -l;bash"
                    ],
                )

    def test_the_list_marks_the_current_and_the_default(self):
        _, sortie = self.audit("0")
        self.assertIn(f"[1] forged_env_b {t('(default)')}\n", sortie)
        self.assertIn(f"[2] forged_env_a - {t('Current')}\n", sortie)
        self.assertNotIn("forged_env_c", sortie)

    def test_an_empty_answer_audits_the_default(self):
        commandes, _ = self.audit("")
        self.assertEqual(
            commandes,
            ["pip-audit -r requirement/requirements.forged_env_b.txt -l;bash"],
        )

    def test_without_a_default_an_empty_answer_audits_nothing(self):
        sans_defaut = [dict(v, default=False) for v in self.VERSIONS]
        catalogue = (sans_defaut, [], "odoo16.0")
        with patch.object(todo_module, "get_odoo_version", lambda: catalogue):
            commandes, _ = self.audit("")
        self.assertEqual(commandes, [])

    def test_a_default_not_installed_marks_and_audits_nothing(self):
        """Le défaut du catalogue n'est pas installé : la liste ne marque
        aucun défaut, et une réponse vide revient sans rien auditer."""
        defaut_absent = [
            dict(v, default=v["erplibre_version"] == "forged_env_c")
            for v in self.VERSIONS
        ]
        catalogue = (defaut_absent, [], "odoo16.0")
        with patch.object(todo_module, "get_odoo_version", lambda: catalogue):
            commandes, sortie = self.audit("")
        self.assertEqual(commandes, [])
        self.assertNotIn(t("(default)"), sortie)

    def test_back_or_ctrl_d_audit_nothing(self):
        for reponse in ("0", EOFError()):
            with self.subTest(reponse=reponse):
                commandes, _ = self.audit(reponse)
                self.assertEqual(commandes, [])

    def test_a_typo_is_said_and_asked_again(self):
        commandes, sortie = self.audit("3", "x", "0")
        self.assertEqual(commandes, [])
        self.assertEqual(sortie.count(t("Invalid choice: ")), 2)


if __name__ == "__main__":
    unittest.main()
