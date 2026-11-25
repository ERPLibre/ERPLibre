#!/usr/bin/env python3
# © 2026 TechnoLibre (http://www.technolibre.ca)
# License AGPL-3.0 or later (http://www.gnu.org/licenses/agpl)

import json
import logging
import os
import sys
import tempfile
import unittest
from pathlib import Path

from script.todo.mail.accounts import account_from_preset
from script.todo.mail.menu import cache_summary
from script.todo.mail.store import Store
from script.todo.todo_i18n import t

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
# Argon2 remplacé pour tout le module : voir argon2_rapide.py.
from argon2_rapide import setUpModule  # noqa: E402,F401


class TestCacheSummary(unittest.TestCase):
    # Sans injection, `resolve_mode` retombe sur les VRAIES préférences de la
    # machine, et `todo_prefs` crée `~/.erplibre` au passage.
    CLEAR = staticmethod(lambda k, d=None: "clear")

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.base = Path(self.tmp.name)
        self.accounts = [
            account_from_preset("perso", "a@x.ca", "generic"),
            account_from_preset("travail", "b@x.ca", "generic"),
        ]

    def tearDown(self):
        self.tmp.cleanup()

    def test_one_row_per_account(self):
        rows = cache_summary(
            self.accounts, base=self.base, prefs_get=self.CLEAR
        )
        self.assertEqual([r["name"] for r in rows], ["perso", "travail"])

    def test_reports_the_effective_mode(self):
        self.accounts[0].cache_mode = "encrypted"
        rows = cache_summary(
            self.accounts, base=self.base, prefs_get=lambda k, d=None: "clear"
        )
        self.assertEqual(rows[0]["mode"], "encrypted")
        self.assertEqual(rows[1]["mode"], "clear")

    def test_size_is_zero_before_any_sync(self):
        rows = cache_summary(
            self.accounts, base=self.base, prefs_get=self.CLEAR
        )
        self.assertEqual(rows[0]["size"], 0)

    def test_size_grows_with_the_cache(self):
        store = Store(self.accounts[0], mode="clear", base=self.base)
        store.open()
        store.upsert_folder("INBOX")
        store.write_body("INBOX", 1, b"x" * 4096)
        store.close()
        rows = cache_summary(
            self.accounts, base=self.base, prefs_get=self.CLEAR
        )
        self.assertGreater(rows[0]["size"], 4000)

    def test_missing_cache_does_not_raise(self):
        rows = cache_summary(
            self.accounts,
            base=self.base / "inexistant",
            prefs_get=self.CLEAR,
        )
        self.assertEqual(len(rows), 2)


class TestAddAccountRollsBack(unittest.TestCase):
    """Une sauvegarde ratée ne doit pas laisser le mot de passe dans le coffre."""

    def test_failed_save_removes_the_orphan_secret(self):
        from unittest.mock import MagicMock, patch

        import script.todo.mail.menu as menu

        vault = MagicMock()
        vault.available_backends.return_value = ["kdbx"]
        with (
            patch.object(menu, "secret_store_for", return_value=vault),
            patch.object(
                menu.mail_accounts, "save", side_effect=OSError("disque plein")
            ),
            patch.object(menu, "_load_accounts", return_value=[]),
            patch(
                "builtins.input",
                side_effect=[
                    "perso",
                    "moi@x.ca",
                    "",
                    "4",
                    "imap.x.ca",
                    "smtp.x.ca",
                ],
            ),
            patch("getpass.getpass", return_value="hunter2"),
        ):
            menu._add_account(MagicMock())

        vault.set.assert_called_once()
        vault.delete.assert_called_once_with("kdbx:ERPLibre/Mail/perso")

    def test_failed_save_does_not_crash_the_menu(self):
        from unittest.mock import MagicMock, patch

        import script.todo.mail.menu as menu

        vault = MagicMock()
        vault.available_backends.return_value = ["kdbx"]
        with (
            patch.object(menu, "secret_store_for", return_value=vault),
            patch.object(
                menu.mail_accounts, "save", side_effect=OSError("disque plein")
            ),
            patch.object(menu, "_load_accounts", return_value=[]),
            patch(
                "builtins.input",
                side_effect=[
                    "perso",
                    "moi@x.ca",
                    "",
                    "4",
                    "imap.x.ca",
                    "smtp.x.ca",
                ],
            ),
            patch("getpass.getpass", return_value="hunter2"),
        ):
            menu._add_account(MagicMock())  # ne doit pas lever


class TestPickAccount(unittest.TestCase):
    """Delete an account, Test an account, le mode de cache d'un compte et
    Size and purge choisissent un compte par `_pick_account` : son numéro
    tel que la liste l'écrit ou son nom exact le désignent, [0] et une
    réponse vide n'en désignent aucun, toute autre réponse est dite
    invalide et la question revient."""

    ACCOUNTS = [
        account_from_preset("forged_a", "a@forged.invalid", "generic"),
        account_from_preset("forged_b", "b@forged.invalid", "generic"),
    ]

    def deleted(self, *answers):
        """Ce que Delete an account enregistre, None s'il n'enregistre
        rien, et les secrets qu'il retire, quand il reçoit `answers`, puis
        « 0 » ; ce qu'il imprime va dans `self.shown`."""
        import io
        from contextlib import redirect_stdout
        from unittest.mock import MagicMock, patch

        import script.todo.mail.menu as menu

        shown = io.StringIO()
        with (
            patch.object(
                menu.mail_accounts, "load", return_value=list(self.ACCOUNTS)
            ),
            patch.object(menu.mail_accounts, "save") as save,
            patch.object(menu, "secret_store_for") as store,
            patch("builtins.input", side_effect=[*answers, "0"]),
            redirect_stdout(shown),
        ):
            menu._delete_account(MagicMock())
        self.shown = shown.getvalue()
        saved = save.call_args.args[0] if save.called else None
        return saved, store.return_value.delete.call_args_list

    def test_only_a_shown_number_or_a_name_picks_an_account(self):
        # Delete an account efface sans autre question : « 0 » et une
        # réponse vide reviennent, et « -1 », « 01 », « +1 », un chiffre
        # d'une autre écriture, « tout » ou un nom mal écrit sont dits
        # invalides, puis « 0 » revient.
        for answer in ("0", ""):
            with self.subTest(answer=answer):
                self.assertEqual(self.deleted(answer), (None, []))
        for answer in ("-1", "01", "+1", "١", "3", "tout", "Forged_a"):
            with self.subTest(answer=answer):
                self.assertEqual(self.deleted(answer), (None, []))
                self.assertIn(f"{t('Invalid choice: ')}{answer}\n", self.shown)
        saved, secrets = self.deleted("2")
        self.assertEqual([account.name for account in saved], ["forged_a"])
        self.assertEqual(len(secrets), 1)
        saved, secrets = self.deleted("forged_a")
        self.assertEqual([account.name for account in saved], ["forged_b"])


class TestAddAccountPreset(unittest.TestCase):
    """Add an account demande son fournisseur dans une liste numérotée :
    un numéro tel que la liste l'écrit ou le libellé affiché en choisit
    un, une réponse vide prend le générique, marqué, qui demande les
    serveurs, [0] renonce au compte, et toute autre réponse repose la
    question."""

    def preset(self, *answers):
        """Le fournisseur que prend Add an account quand on lui répond
        `answers`, ou None s'il n'en prend aucun ; le compte ne
        s'enregistre pas. Ce qu'il imprime reste dans `self.shown`."""
        import io
        from contextlib import redirect_stdout
        from unittest.mock import MagicMock, patch

        import script.todo.mail.menu as menu
        from script.todo.mail.accounts import AccountError

        vault = MagicMock()
        vault.available_backends.return_value = ["keyring"]
        with (
            patch.object(menu, "secret_store_for", return_value=vault),
            patch.object(
                menu.mail_accounts,
                "account_from_preset",
                side_effect=AccountError("forged stop"),
            ) as built,
            patch(
                "builtins.input",
                side_effect=["forged_a", "a@forged.invalid", "", *answers],
            ),
            redirect_stdout(io.StringIO()) as shown,
        ):
            menu._add_account(MagicMock())
        self.shown = shown.getvalue()
        return built.call_args.args[2] if built.called else None

    def test_only_a_shown_number_picks_a_provider(self):
        # « 01 », « +1 », un chiffre d'une autre écriture, « -1 », un
        # numéro au-delà de la liste ou un nom qui n'est pas affiché ne
        # choisissent aucun fournisseur : la question revient, et une
        # réponse vide prend le générique.
        from script.todo.mail.accounts import PRESETS

        keys = list(PRESETS)
        beyond = str(len(PRESETS) + 1)
        for answer in ("01", "+1", "١", "-1", beyond, "gmail"):
            with self.subTest(answer=answer):
                self.assertEqual(self.preset(answer, ""), "generic")
                refused = f"{t('Invalid choice: ')}{answer}\n"
                self.assertEqual(self.shown.count(refused), 1)
        self.assertEqual(self.preset(""), "generic")
        self.assertEqual(self.preset("1"), keys[0])
        self.assertEqual(self.preset(PRESETS[keys[1]]["label"]), keys[1])
        self.assertIsNone(self.preset("0"))


class TestMailLinesSpeakTheChosenLanguage(unittest.TestCase):
    """List accounts et Cache size and purge écrivent leurs lignes dans la
    langue choisie : un mot d'une autre langue au milieu d'un écran se
    lirait comme une donnée du compte."""

    def test_a_disabled_account_and_a_size_in_english(self):
        import io
        from contextlib import redirect_stdout
        from unittest.mock import patch

        import script.todo.mail.menu as menu
        from script.todo import todo_i18n

        saved = todo_i18n._current_lang
        self.addCleanup(setattr, todo_i18n, "_current_lang", saved)
        todo_i18n.use_lang("en")
        account = account_from_preset(
            "forged_a", "a@forged.invalid", "generic"
        )
        account.enabled = False
        row = {"name": "forged_a", "mode": "clear", "size": 2048}
        shown = io.StringIO()
        with (
            patch.object(menu.mail_accounts, "load", return_value=[account]),
            patch.object(menu, "cache_summary", return_value=[row]),
            patch.object(menu, "_pick_account", return_value=(None, [])),
            redirect_stdout(shown),
        ):
            menu._list_accounts()
            menu._cache_size_and_purge(None)
        self.assertIn(
            "  forged_a (disabled) — a@forged.invalid", shown.getvalue()
        )
        self.assertIn("  forged_a — clear — 2 KB\n", shown.getvalue())


class TestMailCacheMenu(unittest.TestCase):
    """Cache : [1] retient un mode par défaut, choisi par son numéro ou
    son nom ; [2] le mode d'un compte, ou le mode par défaut, sa dernière
    entrée ; une réponse invalide repose la question, et [0] ou une
    réponse vide ne change rien. Les préférences et les comptes sont des
    doubles."""

    def test_each_entry_keeps_what_it_is_answered(self):
        from unittest.mock import MagicMock, patch

        import script.todo.mail.menu as menu

        account = account_from_preset(
            "forged_a", "a@forged.invalid", "generic"
        )
        modes = []
        with (
            patch("click.prompt", side_effect=["1", "1", "2", "2", "2", "0"]),
            patch(
                "builtins.input",
                side_effect=["encrypted", "forged", "0", "1", "ephemeral"]
                + ["forged_a", "4", "1", ""],
            ),
            patch.object(menu.todo_prefs, "get", return_value="clear"),
            patch.object(menu.todo_prefs, "set") as kept,
            patch.object(menu.mail_accounts, "load", return_value=[account]),
            patch.object(
                menu.mail_accounts,
                "save",
                side_effect=lambda saved: modes.append(saved[0].cache_mode),
            ),
            patch("builtins.print"),
        ):
            self.assertIsNone(menu.prompt_mail_cache(MagicMock()))
        kept.assert_called_once_with("mail_cache_mode", "encrypted")
        self.assertEqual(modes, ["ephemeral", None])


class TestOpenTuiAllowsEmptyAccounts(unittest.TestCase):
    """Le TUI crée un compte depuis son propre écran : refuser de s'ouvrir
    sans compte (`mail_no_account`) rendrait cet écran inatteignable."""

    def test_opens_with_zero_accounts_instead_of_refusing(self):
        from unittest.mock import MagicMock, patch

        import script.todo.mail.menu as menu

        todo = MagicMock()
        with (
            patch.object(menu, "_load_accounts", return_value=[]),
            patch(
                "script.todo.mail.tui.open_sessions", return_value=[]
            ) as mock_open,
            patch("script.todo.mail.tui.run_tui") as mock_run,
        ):
            menu._open_tui(todo)

        mock_open.assert_called_once()
        mock_run.assert_called_once()

    def test_passes_config_file_and_the_secret_store_through(self):
        """Sans ça, l'écran d'ajout de compte du TUI n'aurait ni où écrire
        le chemin du kdbx, ni de coffre pour y déposer le mot de passe."""
        from unittest.mock import MagicMock, patch

        import script.todo.mail.menu as menu

        todo = MagicMock()
        secrets = MagicMock()
        with (
            patch.object(menu, "_load_accounts", return_value=[]),
            patch.object(menu, "secret_store_for", return_value=secrets),
            patch("script.todo.mail.tui.open_sessions", return_value=[]),
            patch("script.todo.mail.tui.run_tui") as mock_run,
        ):
            menu._open_tui(todo)

        _, kwargs = mock_run.call_args
        self.assertIs(kwargs["config_file"], todo.config_file)
        self.assertIs(kwargs["secret_store"], secrets)


class TestSyncNowSurfacesResync(unittest.TestCase):
    """`report.purged` (dossiers vidés car l'UIDVALIDITY a changé) doit
    atteindre l'utilisateur — il ne suffit pas qu'il soit calculé et testé
    dans `imap_sync.py`, encore faut-il qu'un appelant l'affiche."""

    def test_purged_folders_are_printed(self):
        import io
        from contextlib import redirect_stdout
        from types import SimpleNamespace
        from unittest.mock import MagicMock, patch

        import script.todo.mail.menu as menu

        account = account_from_preset("perso", "a@x.ca", "generic")

        class FakeSession:
            def __init__(self):
                self.account = account
                self.online = True
                self.error = ""

            def sync(self):
                return SimpleNamespace(
                    new_messages=1, errors=[], purged=["INBOX"]
                )

            def close(self):
                pass

        buf = io.StringIO()
        with (
            patch.object(menu, "_load_accounts", return_value=[account]),
            patch(
                "script.todo.mail.tui.open_sessions",
                return_value=[FakeSession()],
            ),
            redirect_stdout(buf),
        ):
            menu._sync_now(MagicMock())

        self.assertIn("INBOX", buf.getvalue())


class TestStatsReadAnEncryptedCache(unittest.TestCase):
    """L'entrée [5] ouvrait le cache SANS coffre.

    En mode clair cela marche, et c'est ce qui rendait le défaut discret :
    un compte chiffré n'a pas de clé sous la main, `open()` refuse, et
    l'entrée n'affichait qu'une erreur là où elle promet des chiffres.
    """

    class FauxCoffre:
        """Le minimum dont `Store` se sert : un get et un set."""

        def __init__(self):
            self.contenu = {}

        def get(self, ref):
            return self.contenu.get(ref)

        def set(self, ref, valeur):
            self.contenu[ref] = valeur

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.base = Path(self.tmp.name)
        self.coffre = self.FauxCoffre()
        self.account = account_from_preset("perso", "a@x.ca", "generic")
        self.account.cache_mode = "encrypted"

    def tearDown(self):
        self.tmp.cleanup()

    def _remplir(self):
        from script.todo.mail.store import MessageMeta

        store = Store(self.account, secrets=self.coffre, base=self.base)
        store.open()
        fid = store.upsert_folder("INBOX")
        store.upsert_messages(
            fid,
            [
                MessageMeta(
                    uid=1,
                    date=1700000000,
                    size=10,
                    flags="",
                    msgid="<1@x>",
                    frm="a@y.ca",
                    to="moi@x.ca",
                    subject="Devis",
                    snippet="x",
                )
            ],
        )
        store.close()

    def _lancer(self):
        import io
        from contextlib import redirect_stdout
        from unittest.mock import MagicMock, patch

        import script.todo.mail.menu as menu

        buf = io.StringIO()
        with patch.object(
            menu, "_load_accounts", return_value=[self.account]
        ), patch.object(
            menu, "secret_store_for", return_value=self.coffre
        ), redirect_stdout(
            buf
        ):
            menu._show_stats(MagicMock(), base=self.base)
        return buf.getvalue()

    def test_the_figures_come_out_instead_of_an_error(self):
        self._remplir()
        sortie = self._lancer()
        self.assertNotIn(t("mail_stats_error"), sortie)
        self.assertIn("1", sortie)

    def test_a_clear_account_still_asks_no_vault(self):
        """Le remède ne doit pas coûter une saisie de mot de passe aux
        comptes en clair, qui n'en ont jamais eu besoin."""
        from unittest.mock import MagicMock, patch

        import script.todo.mail.menu as menu

        self.account.cache_mode = "clear"
        with patch.object(
            menu, "_load_accounts", return_value=[self.account]
        ), patch.object(menu, "secret_store_for") as coffre:
            menu._show_stats(MagicMock(), base=self.base)
        coffre.assert_not_called()


class TestSyncNowEmptiesTheOutbox(unittest.TestCase):
    """« Synchroniser maintenant » doit vider la file d'attente.

    Sans cela, un message écrit hors ligne attend qu'on ouvre le TUI —
    seul endroit d'où la file partait —, alors que la commande dont le nom
    promet une synchronisation vient de s'exécuter sans rien envoyer.
    """

    def _lancer(self, flush):
        import io
        from contextlib import redirect_stdout
        from types import SimpleNamespace
        from unittest.mock import MagicMock, patch

        import script.todo.mail.menu as menu

        account = account_from_preset("perso", "a@x.ca", "generic")

        class FakeSession:
            def __init__(self):
                self.account = account
                self.online = True
                self.error = ""

            def sync(self):
                return SimpleNamespace(new_messages=0, errors=[], purged=[])

            def close(self):
                pass

        buf = io.StringIO()
        with patch.object(
            menu, "_load_accounts", return_value=[account]
        ), patch(
            "script.todo.mail.tui.open_sessions",
            return_value=[FakeSession()],
        ), patch(
            "script.todo.mail.tui.flush_outbox", side_effect=flush
        ), redirect_stdout(
            buf
        ):
            menu._sync_now(MagicMock())
        return buf.getvalue()

    def test_the_queue_leaves_on_this_command_too(self):
        appels = []
        sortie = self._lancer(lambda s: appels.append(s) or (2, 0, 0))
        self.assertEqual(len(appels), 1)
        self.assertIn("2", sortie)

    def test_a_queue_that_refuses_to_leave_is_said_not_swallowed(self):
        sortie = self._lancer(lambda s: (0, 0, 3))
        self.assertIn("3", sortie)

    def test_a_flush_that_raises_does_not_lose_the_sync(self):
        """La vidange précède la relecture : si elle explose, la passe qui
        suit doit quand même avoir lieu."""

        def casse(session):
            raise OSError("smtp muet")

        sortie = self._lancer(casse)
        self.assertIn("perso", sortie)

    def test_nothing_is_printed_when_the_queue_was_empty(self):
        """Une ligne « file : 0 envoyés » à chaque synchronisation apprend
        à ne plus lire les lignes de la file."""
        sortie = self._lancer(lambda s: (0, 0, 0))
        self.assertNotIn(t("mail_outbox_flushed"), sortie)


class TestMailLogFile(unittest.TestCase):
    """Les modules de `script/todo/mail/` journalisent
    (`_logger.exception(...)`) sans poser de gestionnaire : le brancher est
    le travail de L'APPLICATION — ici, `prompt_execute_mail`, le seul point
    d'entrée du paquet. Jamais vers la console : Textual possède le
    terminal pendant tout le TUI.
    """

    def setUp(self):
        self.fake_home = tempfile.TemporaryDirectory()
        self._old_home = os.environ.get("HOME")
        os.environ["HOME"] = self.fake_home.name

    def tearDown(self):
        import script.todo.mail.menu as menu

        logger = logging.getLogger("script.todo.mail")
        for handler in list(logger.handlers):
            logger.removeHandler(handler)
            handler.close()
        logger.propagate = True
        menu._LOG_CONFIGURED = False

        if self._old_home is None:
            os.environ.pop("HOME", None)
        else:
            os.environ["HOME"] = self._old_home
        self.fake_home.cleanup()

    def test_creates_the_log_file_under_home(self):
        import script.todo.mail.menu as menu

        menu._configure_mail_logging()
        logging.getLogger("script.todo.mail.tui").error("boum")

        log_path = Path(self.fake_home.name) / ".erplibre" / "mail.log"
        self.assertTrue(log_path.exists())
        self.assertIn("boum", log_path.read_text())

    def test_is_idempotent(self):
        import script.todo.mail.menu as menu

        menu._configure_mail_logging()
        menu._configure_mail_logging()

        logger = logging.getLogger("script.todo.mail")
        file_handlers = [
            h for h in logger.handlers if isinstance(h, logging.FileHandler)
        ]
        self.assertEqual(len(file_handlers), 1)

    def test_never_installs_a_console_handler(self):
        import script.todo.mail.menu as menu

        menu._configure_mail_logging()

        logger = logging.getLogger("script.todo.mail")
        non_file_stream_handlers = [
            h
            for h in logger.handlers
            if isinstance(h, logging.StreamHandler)
            and not isinstance(h, logging.FileHandler)
        ]
        self.assertEqual(non_file_stream_handlers, [])

    def test_never_leaks_to_the_console_via_root_propagation(self):
        """`script/todo/todo.py` calls `logging.basicConfig()` at
        import time, which installs a `StreamHandler` on the ROOT logger.
        `propagate` defaults to `True`: without disabling it explicitly,
        every `_logger.exception(...)` in the mail package would ALSO
        reach that root handler — straight onto the terminal Textual owns
        for the whole TUI. `test_never_installs_a_console_handler` above
        cannot catch this: it only inspects `script.todo.mail`'s OWN
        handlers, never what a PARENT logger does with a propagated
        record. In a process where an earlier test file imports
        `script.todo.todo`, the leak would land in the middle of
        `unittest`'s dotted progress output.
        """
        import io

        import script.todo.mail.menu as menu
        import script.todo.todo  # noqa: F401 - installe le handler racine

        root = logging.getLogger()
        buf = io.StringIO()
        capture = logging.StreamHandler(buf)
        root.addHandler(capture)
        try:
            menu._configure_mail_logging()
            logging.getLogger("script.todo.mail.tui").error("ne doit pas fuir")
        finally:
            root.removeHandler(capture)

        self.assertEqual(buf.getvalue(), "")

    def test_prompt_execute_mail_configures_logging_before_the_loop(self):
        """`prompt_execute_mail` est le seul point d'entrée du paquet
        `mail` : c'est là, et nulle part ailleurs, que le gestionnaire doit
        être branché."""
        from unittest.mock import MagicMock, patch

        import script.todo.mail.menu as menu

        with patch("click.prompt", return_value="0"):
            menu.prompt_execute_mail(MagicMock())

        logger = logging.getLogger("script.todo.mail")
        self.assertTrue(
            any(isinstance(h, logging.FileHandler) for h in logger.handlers)
        )


class TestCacheSizeAndPurge(unittest.TestCase):
    """`_cache_size_and_purge` doit survivre à un coffre absent et à un
    cache corrompu : l'un ou l'autre terminerait sinon tout le CLI.

    `Store(account)` sans `base` retombe sur `~/.erplibre/mail` : on détourne
    `$HOME`, comme `ComposeScreenCase` (test_mail_compose.py), plutôt
    que d'ajouter un paramètre `base` qu'aucun appelant réel n'utilise.
    """

    def setUp(self):
        self.fake_home = tempfile.TemporaryDirectory()
        self._old_home = os.environ.get("HOME")
        os.environ["HOME"] = self.fake_home.name

    def tearDown(self):
        if self._old_home is None:
            os.environ.pop("HOME", None)
        else:
            os.environ["HOME"] = self._old_home
        self.fake_home.cleanup()

    def test_purges_a_healthy_encrypted_account_without_raising(self):
        from unittest.mock import MagicMock, patch

        import script.todo.mail.menu as menu

        account = account_from_preset("perso", "a@x.ca", "generic")
        account.cache_mode = "encrypted"
        vault = {}
        secrets = MagicMock()
        secrets.get.side_effect = vault.get
        secrets.set.side_effect = lambda ref, value: vault.__setitem__(
            ref, value
        )

        with (
            patch.object(menu, "_load_accounts", return_value=[account]),
            patch.object(menu, "secret_store_for", return_value=secrets),
            patch("builtins.input", side_effect=["1", "o"]),
        ):
            menu._cache_size_and_purge(MagicMock())  # ne doit pas lever

    def test_only_a_chosen_account_is_purged(self):
        # Une réponse vide, « 0 », « tout » ou une faute, chacune suivie de
        # « 0 » quand la question revient, ne choisissent aucun compte :
        # rien n'est ouvert ni purgé, et la confirmation n'est pas posée.
        from unittest.mock import MagicMock, patch

        import script.todo.mail.menu as menu

        account = account_from_preset("perso", "a@x.ca", "generic")
        for answers in ([""], ["0"], ["tout", "0"], ["x", "0"]):
            with (
                self.subTest(answers=answers),
                patch.object(menu, "_load_accounts", return_value=[account]),
                patch.object(menu, "secret_store_for") as secrets,
                patch.object(Store, "purge_all") as purge,
                patch.object(menu.shutil, "rmtree") as removed,
                patch("builtins.input", side_effect=answers) as typed,
                patch("builtins.print"),
            ):
                menu._cache_size_and_purge(MagicMock())
            self.assertEqual(typed.call_count, len(answers))
            calls = secrets.call_count + purge.call_count + removed.call_count
            self.assertEqual(calls, 0)

    def test_corrupted_cache_is_removed_from_disk_instead_of_crashing(self):
        from unittest.mock import MagicMock, patch

        import script.todo.mail.menu as menu

        account = account_from_preset("perso", "a@x.ca", "generic")
        store = Store(account)
        store.root.mkdir(parents=True, exist_ok=True)
        (store.root / "cache.db").write_bytes(b"pas une base sqlite" * 50)

        with (
            patch.object(menu, "_load_accounts", return_value=[account]),
            patch.object(menu, "secret_store_for", return_value=MagicMock()),
            patch("builtins.input", side_effect=["1", "o"]),
        ):
            menu._cache_size_and_purge(MagicMock())  # ne doit pas lever

        self.assertFalse(store.root.exists())

    def test_the_purge_asks_yes_or_no_default_no(self):
        # Entrée, une faute puis Ctrl+D et Ctrl+D ne purgent rien ; o, oui,
        # y et yes purgent, dans les deux langues. `input` n'est pas lu.
        from unittest.mock import MagicMock, patch

        import script.todo.mail.menu as menu
        from script.todo import ui
        from script.todo.ui.port import ScriptedPort

        account = account_from_preset("perso", "a@x.ca", "generic")
        refus = ([""], ["peut-être", EOFError()], [EOFError()])
        oui = (["o"], ["oui"], ["y"], ["YES"])
        with (
            patch.object(menu, "_load_accounts", return_value=[account]),
            patch.object(menu, "secret_store_for"),
            patch.object(Store, "open"),
            patch.object(Store, "close"),
            patch.object(Store, "purge_all") as purge,
            patch("builtins.input", side_effect=AssertionError),
            patch("builtins.print"),
        ):
            for answers in refus:
                with (
                    self.subTest(answers=answers),
                    ui.bind(ScriptedPort(["1", *answers, "o"])) as port,
                ):
                    menu._cache_size_and_purge(MagicMock())
                self.assertEqual(port.answers, ["o"])
            purge.assert_not_called()
            for answers in oui:
                with ui.bind(ScriptedPort(["1", *answers])) as port:
                    menu._cache_size_and_purge(MagicMock())
            self.assertEqual(purge.call_count, len(oui))
        self.assertEqual(
            [
                (e["prompt"], e["default"])
                for e in port.events
                if e.get("kind") == "confirm"
            ],
            [(menu.t("mail_purge_confirm"), "n")],
        )


class TestEnsureKdbx(unittest.TestCase):
    """`_ensure_kdbx` offre de créer un nouveau kdbx ou d'en choisir un
    existant quand aucun n'est configuré. Un vrai `ConfigFile`, pointé vers un
    dossier temporaire, sert de `todo.config_file` : on veut vérifier que
    `set_config_value` est réellement câblé, pas seulement appelé sur un
    mock.
    """

    def setUp(self):
        from types import SimpleNamespace
        from unittest.mock import patch as mock_patch

        from script.config.config_file import ConfigFile

        self.tmp = tempfile.TemporaryDirectory()
        self.private_path = os.path.join(
            self.tmp.name, "private", "todo", "todo_override_private.json"
        )
        # Rejoue la forme du vrai `script/todo/todo.json`, qui déclare déjà
        # une section "kdbx" avec path/password vides (ce squelette existe
        # justement pour que `get_config_value(["kdbx", "path"])` renvoie
        # toujours une chaîne, jamais None, quand rien n'est configuré) —
        # sans quoi l'absence totale de fichiers ferait planter
        # `get_config_value` (`"path" in None`), un cas que la vraie
        # configuration versionnée n'expose jamais.
        base_path = os.path.join(self.tmp.name, "base.json")
        with open(base_path, "w") as f:
            json.dump({"kdbx": {"path": "", "password": ""}}, f)
        self.patchers = [
            mock_patch(
                "script.config.config_file.CONFIG_OVERRIDE_PRIVATE_FILE",
                self.private_path,
            ),
            mock_patch(
                "script.config.config_file.CONFIG_FILE",
                base_path,
            ),
            mock_patch(
                "script.config.config_file.CONFIG_OVERRIDE_FILE",
                os.path.join(self.tmp.name, "nonexistent_override.json"),
            ),
        ]
        for patcher in self.patchers:
            patcher.start()
        self.todo = SimpleNamespace(config_file=ConfigFile())

    def tearDown(self):
        for patcher in self.patchers:
            patcher.stop()
        self.tmp.cleanup()

    def test_skips_the_prompt_when_already_configured(self):
        from unittest.mock import patch as mock_patch

        import script.todo.mail.menu as menu

        self.todo.config_file.set_config_value(
            ["kdbx", "path"], "/already/there.kdbx"
        )
        with mock_patch("builtins.input") as mock_input:
            result = menu._ensure_kdbx(self.todo)
        self.assertTrue(result)
        mock_input.assert_not_called()

    def test_create_writes_a_real_kdbx_and_records_its_path(self):
        from unittest.mock import patch as mock_patch

        import script.todo.mail.menu as menu

        kdbx_path = os.path.join(self.tmp.name, "new.kdbx")
        with (
            mock_patch("builtins.input", side_effect=["1", kdbx_path]),
            mock_patch("getpass.getpass", side_effect=["hunter2", "hunter2"]),
        ):
            result = menu._ensure_kdbx(self.todo)
        self.assertTrue(result)
        self.assertTrue(os.path.isfile(kdbx_path))
        self.assertEqual(
            self.todo.config_file.get_config_value(["kdbx", "path"]),
            kdbx_path,
        )

    def test_mismatched_passwords_are_refused_and_nothing_is_created(self):
        from unittest.mock import patch as mock_patch

        import script.todo.mail.menu as menu

        kdbx_path = os.path.join(self.tmp.name, "new.kdbx")
        with (
            mock_patch("builtins.input", side_effect=["1", kdbx_path]),
            mock_patch(
                "getpass.getpass", side_effect=["hunter2", "somethingelse"]
            ),
        ):
            result = menu._ensure_kdbx(self.todo)
        self.assertFalse(result)
        self.assertFalse(os.path.exists(kdbx_path))
        # Le squelette du vrai `todo.json` donne "" (pas None) tant que
        # rien n'a été configuré — c'est la valeur falsy que teste
        # `_ensure_kdbx`, peu importe sa forme exacte.
        self.assertFalse(
            self.todo.config_file.get_config_value(["kdbx", "path"])
        )

    def test_choosing_a_nonexistent_file_is_refused(self):
        from unittest.mock import patch as mock_patch

        import script.todo.mail.menu as menu

        missing_path = os.path.join(self.tmp.name, "nope.kdbx")
        with mock_patch("builtins.input", side_effect=["2", missing_path]):
            result = menu._ensure_kdbx(self.todo)
        self.assertFalse(result)
        # Le squelette du vrai `todo.json` donne "" (pas None) tant que
        # rien n'a été configuré — c'est la valeur falsy que teste
        # `_ensure_kdbx`, peu importe sa forme exacte.
        self.assertFalse(
            self.todo.config_file.get_config_value(["kdbx", "path"])
        )

    def test_choosing_an_existing_file_records_its_path(self):
        from unittest.mock import patch as mock_patch

        import script.todo.mail.menu as menu

        existing_path = os.path.join(self.tmp.name, "existing.kdbx")
        Path(existing_path).write_bytes(b"not a real kdbx, just a file")
        with mock_patch("builtins.input", side_effect=["2", existing_path]):
            result = menu._ensure_kdbx(self.todo)
        self.assertTrue(result)
        self.assertEqual(
            self.todo.config_file.get_config_value(["kdbx", "path"]),
            existing_path,
        )

    def _ctrl_d(self, appel, reponses):
        """`appel(self.todo)` sous un `ScriptedPort` de `reponses`, ni
        `input` ni `getpass` lus ; rend (ce qu'il rend, le port)."""
        import io
        from contextlib import redirect_stdout
        from unittest.mock import patch as mock_patch

        from script.todo import ui
        from script.todo.ui.port import ScriptedPort

        with (
            mock_patch("builtins.input", side_effect=AssertionError),
            mock_patch("getpass.getpass", side_effect=AssertionError),
            redirect_stdout(io.StringIO()),
            ui.bind(ScriptedPort(reponses)) as port,
        ):
            return appel(self.todo), port

    def test_ctrl_d_at_a_typed_value_creates_and_records_nothing(self):
        """Ctrl+D au chemin, au mot de passe ou à sa confirmation d'un
        nouveau coffre, ou au chemin d'un coffre existant : `_ensure_kdbx`
        rend faux, aucun fichier n'est créé, aucun chemin retenu, et aucun
        chemin, même vide, n'est proposé comme coffre existant."""
        from unittest.mock import patch as mock_patch

        import script.todo.mail.menu as menu

        kdbx_path = os.path.join(self.tmp.name, "new.kdbx")
        cas = (
            (["1", EOFError()], ["text"]),
            (["1", kdbx_path, EOFError()], ["text", "secret"]),
            (
                ["1", kdbx_path, "hunter2", EOFError()],
                ["text", "secret", "secret"],
            ),
            (["2", EOFError()], ["text"]),
        )
        for reponses, genres in cas:
            with (
                self.subTest(reponses=reponses),
                mock_patch.object(
                    menu.account_setup, "use_existing_vault"
                ) as existant,
            ):
                rendu, port = self._ctrl_d(menu._ensure_kdbx, reponses)
                existant.assert_not_called()
                self.assertIs(rendu, False)
                self.assertEqual(port.answers, [])
                self.assertEqual(
                    [
                        e["kind"]
                        for e in port.events
                        if e.get("kind") in ("text", "secret")
                    ],
                    genres,
                )
            self.assertFalse(os.path.exists(kdbx_path))
            self.assertFalse(
                self.todo.config_file.get_config_value(["kdbx", "path"])
            )

    def test_ctrl_d_at_the_vault_path_adds_no_account(self):
        """Add an account, sans coffre : Ctrl+D au chemin du nouveau coffre
        revient sans ouvrir de coffre ni enregistrer de compte."""
        from unittest.mock import patch as mock_patch

        import script.todo.mail.menu as menu

        with (
            mock_patch.object(menu, "secret_store_for") as store,
            mock_patch.object(menu.mail_accounts, "save") as save,
        ):
            _rendu, port = self._ctrl_d(menu._add_account, ["1", EOFError()])
        self.assertEqual(port.answers, [])
        store.assert_not_called()
        save.assert_not_called()
        self.assertFalse(
            self.todo.config_file.get_config_value(["kdbx", "path"])
        )

    def test_cancel_creates_neither_file_nor_account(self):
        from unittest.mock import patch as mock_patch

        import script.todo.mail.menu as menu

        with (
            mock_patch.object(menu.mail_accounts, "save") as mock_save,
            mock_patch("builtins.input", side_effect=["0"]),
        ):
            menu._add_account(self.todo)
        mock_save.assert_not_called()
        # Le squelette du vrai `todo.json` donne "" (pas None) tant que
        # rien n'a été configuré — c'est la valeur falsy que teste
        # `_ensure_kdbx`, peu importe sa forme exacte.
        self.assertFalse(
            self.todo.config_file.get_config_value(["kdbx", "path"])
        )


class TestMailKeysAreTranslated(unittest.TestCase):
    """Le seul filet contre une clé oubliée.

    `t()` rend la clé elle-même quand elle est absente : rien n'échoue, et
    l'interface affiche « mail_body_error » en toutes lettres à l'utilisateur.
    Aucun autre test ne peut attraper ça.
    """

    def test_every_key_used_in_the_mail_package_is_declared(self):
        import re
        from pathlib import Path

        import script.todo.mail as mail_pkg
        from script.todo.todo_i18n import TRANSLATIONS

        pattern = re.compile(r"""(?<![A-Za-z_])t\((["'])(mail_[a-z_]+)\1\)""")
        used = set()
        for path in Path(mail_pkg.__file__).parent.glob("*.py"):
            used |= {m.group(2) for m in pattern.finditer(path.read_text())}
        self.assertTrue(
            used, "aucune clé trouvée : le motif ne correspond plus"
        )
        missing = sorted(used - set(TRANSLATIONS))
        self.assertEqual(
            missing, [], f"clés utilisées mais non traduites : {missing}"
        )


class TestTodoWiring(unittest.TestCase):
    def test_todo_exposes_prompt_assistant(self):
        from script.todo.todo import TODO

        self.assertTrue(hasattr(TODO, "prompt_assistant"))

    def test_todo_keeps_the_ai_question(self):
        from script.todo.todo import TODO

        self.assertTrue(hasattr(TODO, "prompt_assistant_llm"))

    def test_assistant_key_is_translated(self):
        from script.todo.todo_i18n import TRANSLATIONS

        self.assertIn("Assistant", TRANSLATIONS)
        self.assertNotIn("Question", TRANSLATIONS)

    def test_one_dispatches_to_assistant_question_only(self):
        """`hasattr` seul ne verrait pas deux branches de menu échangées —
        on pilote `click.prompt` et on vérifie que `[1]` appelle
        `prompt_assistant_llm`, PAS `prompt_execute_mail`.

        `_menu_header()` enregistre aussi une télémétrie best-effort dans
        `~/.erplibre` : on la neutralise, sinon ce test écrirait pour de
        vrai sur la machine.
        """
        from unittest.mock import patch

        from script.todo.todo import TODO

        todo = TODO()
        with (
            patch.object(TODO, "prompt_assistant_llm") as mock_question,
            patch("script.todo.mail.menu.prompt_execute_mail") as mock_mail,
            patch("click.prompt", side_effect=["1", "0"]),
            patch("script.todo.todo_telemetry.record"),
        ):
            todo.prompt_assistant()

        mock_question.assert_called_once_with()
        mock_mail.assert_not_called()

    def test_two_dispatches_to_mail_only(self):
        """Symétrique : `[2]` appelle `prompt_execute_mail`, PAS
        `prompt_assistant_llm`."""
        from unittest.mock import patch

        from script.todo.todo import TODO

        todo = TODO()
        with (
            patch.object(TODO, "prompt_assistant_llm") as mock_question,
            patch("script.todo.mail.menu.prompt_execute_mail") as mock_mail,
            patch("script.todo.todo_telemetry.record"),
            patch("click.prompt", side_effect=["2", "0"]),
        ):
            todo.prompt_assistant()

        mock_mail.assert_called_once_with(todo)
        mock_question.assert_not_called()


class TestAddingAnOAuthAccount(unittest.TestCase):
    """Un compte dont le fournisseur n'accepte plus de mot de passe doit
    pouvoir s'ajouter quand même : c'est ce que l'entrée de menu permet.

    Le jeton est demandé comme un mot de passe l'était — sans écho — et
    range sous SA référence, jamais sur celle du mot de passe.
    """

    def _ajouter(self, preset, saisies, secret):
        from unittest.mock import MagicMock, patch

        import script.todo.mail.menu as menu

        coffre = MagicMock()
        coffre.available_backends.return_value = ["kdbx"]
        # Un `MagicMock` rend un objet VRAI à toute lecture : le client y
        # verrait un identifiant client configuré, et proposerait le
        # parcours navigateur que ces tests ne jouent pas.
        todo = MagicMock()
        todo.config_file.get_config_value.return_value = None
        sauvegardes = []
        with patch.object(
            menu, "secret_store_for", return_value=coffre
        ), patch.object(menu, "_ensure_kdbx", return_value=True), patch.object(
            menu, "_load_accounts", return_value=[]
        ), patch.object(
            menu.mail_accounts,
            "save",
            side_effect=lambda comptes: sauvegardes.append(comptes),
        ), patch(
            "builtins.input", side_effect=saisies
        ), patch(
            "getpass.getpass", return_value=secret
        ), patch(
            "builtins.print"
        ):
            menu._add_account(todo)
        return coffre, (sauvegardes[0][0] if sauvegardes else None)

    def _numero(self, cle):
        from script.todo.mail.accounts import PRESETS

        return str(list(PRESETS).index(cle) + 1)

    def test_a_microsoft_account_is_created_as_an_oauth_account(self):
        """Le préréglage n'a plus de mot de passe possible : proposer le
        choix serait proposer une impasse."""
        coffre, compte = self._ajouter(
            "outlook",
            ["perso", "moi@x.ca", "", self._numero("outlook")],
            "jeton-collé",
        )
        self.assertEqual(compte.auth, "oauth")
        coffre.set.assert_called_once_with(
            compte.refresh_token_ref(), "jeton-collé"
        )

    def test_a_gmail_account_may_choose_between_the_two(self):
        """Gmail accepte encore les deux : la question se pose, et la
        réponse par défaut reste le mot de passe d'application."""
        coffre, compte = self._ajouter(
            "gmail",
            ["perso", "moi@x.ca", "", self._numero("gmail"), "2"],
            "jeton-collé",
        )
        self.assertEqual(compte.auth, "oauth")
        coffre.set.assert_called_once_with(
            compte.refresh_token_ref(), "jeton-collé"
        )

    def test_the_default_answer_keeps_the_app_password(self):
        coffre, compte = self._ajouter(
            "gmail",
            ["perso", "moi@x.ca", "", self._numero("gmail"), ""],
            "mot-de-passe",
        )
        self.assertEqual(compte.auth, "login")
        coffre.set.assert_called_once_with(compte.secret_ref, "mot-de-passe")

    def test_the_kind_is_a_choice_by_number(self):
        """« oauth » n'est pas un numéro affiché : la faute est nommée et la
        question revient, où toute réponse autre que « 2 » donnait le mot
        de passe."""
        from unittest.mock import patch

        with patch("script.todo.ui.port.TerminalPort.notice") as notice:
            coffre, compte = self._ajouter(
                "gmail",
                ["perso", "moi@x.ca", "", self._numero("gmail"), "oauth", "2"],
                "jeton-collé",
            )
        self.assertEqual(compte.auth, "oauth")
        self.assertIn("oauth", notice.call_args.args[0])

    def test_back_or_ctrl_d_at_the_kind_saves_nothing(self):
        """[0] ou Ctrl+D au choix de l'authentification : ni compte, ni
        secret, ni question de plus."""
        for retour in ("0", EOFError()):
            with self.subTest(retour=retour):
                coffre, compte = self._ajouter(
                    "gmail",
                    ["perso", "moi@x.ca", "", self._numero("gmail"), retour],
                    "mot-de-passe",
                )
                self.assertIsNone(compte)
                coffre.set.assert_not_called()

    def test_a_provider_without_oauth_is_never_asked_the_question(self):
        """iCloud n'en offre pas : poser la question ferait choisir une
        voie qui n'existe pas."""
        coffre, compte = self._ajouter(
            "icloud",
            ["perso", "moi@x.ca", "", self._numero("icloud")],
            "mot-de-passe",
        )
        self.assertEqual(compte.auth, "login")
        coffre.set.assert_called_once_with(compte.secret_ref, "mot-de-passe")


class TestReplacingAToken(unittest.TestCase):
    """Un jeton révoqué se remplace sans refaire le compte."""

    def _compte(self):
        return account_from_preset("perso", "a@x.ca", "gmail", auth="oauth")

    def _lancer(self, secret="jeton-neuf"):
        import io
        from contextlib import redirect_stdout
        from unittest.mock import MagicMock, patch

        import script.todo.mail.menu as menu

        compte = self._compte()
        coffre = MagicMock()
        todo = MagicMock()
        todo.config_file.get_config_value.return_value = None
        buf = io.StringIO()
        with patch.object(
            menu, "secret_store_for", return_value=coffre
        ), patch.object(menu, "_load_accounts", return_value=[compte]), patch(
            "builtins.input", side_effect=["1"]
        ), patch(
            "getpass.getpass", return_value=secret
        ), redirect_stdout(
            buf
        ):
            menu._set_oauth_token(todo)
        return compte, coffre, buf.getvalue()

    def test_the_token_replaces_the_old_one_under_its_own_reference(self):
        compte, coffre, _ = self._lancer()
        coffre.set.assert_called_once_with(
            compte.refresh_token_ref(), "jeton-neuf"
        )

    def test_an_empty_entry_writes_nothing(self):
        """Abandonner ne doit pas effacer le jeton en place : sans lui, le
        compte cesse de se synchroniser."""
        _, coffre, _ = self._lancer(secret="")
        coffre.set.assert_not_called()

    def test_back_or_ctrl_d_at_the_account_writes_nothing(self):
        """[0], une réponse vide ou Ctrl+D au choix du compte : aucun jeton
        demandé ni écrit."""
        from unittest.mock import MagicMock, patch

        import script.todo.mail.menu as menu

        for retour in ("0", "", EOFError()):
            with (
                self.subTest(retour=retour),
                patch.object(menu, "secret_store_for") as coffre,
                patch.object(
                    menu, "_load_accounts", return_value=[self._compte()]
                ),
                patch("builtins.input", side_effect=[retour]),
                patch("getpass.getpass") as secret,
                patch("builtins.print"),
            ):
                menu._set_oauth_token(MagicMock())
            secret.assert_not_called()
            coffre.return_value.set.assert_not_called()


class TestCtrlDAtATypedValueWritesNothing(unittest.TestCase):
    """Ctrl+D à une valeur tapée d'Add an account (nom, courriel, nom
    affiché, serveurs IMAP et SMTP, mot de passe) ou au jeton collé d'un
    compte OAuth : ni compte ni secret écrits, et le menu le dit."""

    # Nom, courriel, nom affiché, fournisseur (le générique), IMAP, SMTP.
    VALEURS = [
        "forged_a",
        "a@forged.invalid",
        "",
        "",
        "imap.forged.invalid",
        "smtp.forged.invalid",
    ]
    # Rang de chaque valeur tapée dans les réponses, et son genre.
    SAISIES = ((0, "text"), (1, "text"), (2, "text"), (4, "text"))
    SAISIES += ((5, "text"), (6, "secret"))

    def _joue(self, appel, reponses, comptes=()):
        """`appel(todo)` sous un `ScriptedPort` de `reponses`, le coffre et
        les comptes doublés ; rend (le port, le coffre, l'enregistrement
        du compte, ce qui est imprimé)."""
        import io
        from contextlib import redirect_stdout
        from unittest.mock import MagicMock, patch

        import script.todo.mail.menu as menu
        from script.todo import ui
        from script.todo.ui.port import ScriptedPort

        coffre = MagicMock()
        coffre.available_backends.return_value = ["kdbx"]
        todo = MagicMock()
        todo.config_file.get_config_value.return_value = None
        with (
            patch("builtins.input", side_effect=AssertionError),
            patch("getpass.getpass", side_effect=AssertionError),
            patch.object(menu, "secret_store_for", return_value=coffre),
            patch.object(menu, "_ensure_kdbx", return_value=True),
            patch.object(menu, "_load_accounts", return_value=list(comptes)),
            patch.object(menu.account_setup, "save_new_account") as enregistre,
            redirect_stdout(io.StringIO()) as sortie,
            ui.bind(ScriptedPort(reponses)) as port,
        ):
            appel(todo)
        return port, coffre, enregistre, sortie.getvalue()

    def _rien_ecrit(self, port, coffre, enregistre, sortie):
        self.assertEqual(port.answers, [])
        enregistre.assert_not_called()
        coffre.set.assert_not_called()
        self.assertIn(t("mail_nothing_written"), sortie)

    def test_ctrl_d_at_each_value_of_a_new_account(self):
        import script.todo.mail.menu as menu

        for rang, genre in self.SAISIES:
            with self.subTest(rang=rang):
                port, *reste = self._joue(
                    menu._add_account, [*self.VALEURS[:rang], EOFError()]
                )
                self._rien_ecrit(port, *reste)
                self.assertEqual(port.events[-1]["kind"], genre)

    def test_ctrl_d_at_the_pasted_token_of_a_new_account(self):
        import script.todo.mail.menu as menu
        from script.todo.mail.accounts import PRESETS

        outlook = str(list(PRESETS).index("outlook") + 1)
        port, *reste = self._joue(
            menu._add_account, [*self.VALEURS[:3], outlook, EOFError()]
        )
        self._rien_ecrit(port, *reste)
        self.assertEqual(port.events[-1]["kind"], "secret")

    def test_ctrl_d_at_the_token_that_replaces_another(self):
        import script.todo.mail.menu as menu

        compte = account_from_preset(
            "forged_a", "a@forged.invalid", "gmail", auth="oauth"
        )
        port, *reste = self._joue(
            menu._set_oauth_token, ["1", EOFError()], comptes=[compte]
        )
        self._rien_ecrit(port, *reste)
        self.assertEqual(port.events[-1]["kind"], "secret")


class TestAuthorisingInTheBrowser(unittest.TestCase):
    """Quand un identifiant client est configuré, le client peut mener le
    parcours lui-même — coller un jeton n'est plus la seule voie.

    Sans identifiant, la question ne se pose pas : proposer un parcours qui
    afficherait « invalid_client » ferait chercher la panne chez le
    fournisseur.
    """

    def _compte(self):
        return account_from_preset("perso", "a@x.ca", "gmail", auth="oauth")

    def _lancer(self, client_id, saisies, autoriser=None):
        import io
        from contextlib import redirect_stdout
        from unittest.mock import MagicMock, patch

        import script.todo.mail.menu as menu
        from script.todo.mail.oauth import TokenSet

        compte = self._compte()
        coffre = MagicMock()
        todo = MagicMock()
        todo.config_file.get_config_value.side_effect = lambda cles: (
            client_id if tuple(cles)[-1] == "client_id" else None
        )
        defaut = lambda *a, **k: TokenSet(  # noqa: E731
            refresh_token="r-du-navigateur", access_token="a", expires_at=9e9
        )
        buf = io.StringIO()
        with patch.object(
            menu, "secret_store_for", return_value=coffre
        ), patch.object(menu, "_load_accounts", return_value=[compte]), patch(
            "script.todo.mail.oauth.authorize",
            side_effect=autoriser or defaut,
        ) as mock_auth, patch(
            "builtins.input", side_effect=saisies
        ), patch(
            "getpass.getpass", return_value="jeton-collé"
        ), redirect_stdout(
            buf
        ):
            menu._set_oauth_token(todo)
        return compte, coffre, mock_auth, buf.getvalue()

    def test_the_browser_flow_stores_what_it_brings_back(self):
        compte, coffre, mock_auth, _ = self._lancer("un-client", ["1", "1"])
        mock_auth.assert_called_once()
        coffre.set.assert_called_once_with(
            compte.refresh_token_ref(), "r-du-navigateur"
        )

    def test_pasting_stays_available(self):
        compte, coffre, mock_auth, _ = self._lancer("un-client", ["1", "2"])
        mock_auth.assert_not_called()
        coffre.set.assert_called_once_with(
            compte.refresh_token_ref(), "jeton-collé"
        )

    def test_without_a_client_id_the_question_is_not_asked(self):
        """Une seule saisie consommée : le choix du compte. Poser la
        question ferait offrir une voie qui ne peut pas aboutir."""
        compte, coffre, mock_auth, _ = self._lancer(None, ["1"])
        mock_auth.assert_not_called()
        coffre.set.assert_called_once_with(
            compte.refresh_token_ref(), "jeton-collé"
        )

    def test_back_or_ctrl_d_at_the_way_writes_nothing(self):
        """[0] ou Ctrl+D au choix de la voie : ni navigateur, ni jeton
        collé, rien d'écrit."""
        for retour in ("0", EOFError()):
            with self.subTest(retour=retour):
                _, coffre, mock_auth, sortie = self._lancer(
                    "un-client", ["1", retour]
                )
                mock_auth.assert_not_called()
                coffre.set.assert_not_called()
                self.assertIn(t("mail_nothing_written"), sortie)

    def test_an_empty_answer_takes_the_browser(self):
        compte, coffre, mock_auth, _ = self._lancer("un-client", ["1", ""])
        mock_auth.assert_called_once()
        coffre.set.assert_called_once_with(
            compte.refresh_token_ref(), "r-du-navigateur"
        )

    def test_a_failed_authorisation_writes_nothing(self):
        """Le compte garde le jeton qu'il avait : un parcours abandonné ne
        doit pas couper un compte qui marchait."""
        from script.todo.mail.oauth import OAuthError

        def echoue(*a, **k):
            raise OAuthError("autorisation refusée")

        _, coffre, _, sortie = self._lancer(
            "un-client", ["1", "1"], autoriser=echoue
        )
        coffre.set.assert_not_called()
        self.assertIn("refusée", sortie)


class TestSignatureAccount(unittest.TestCase):
    """La signature se change sur un compte choisi : [0], une réponse vide
    ou Ctrl+D au choix du compte ne lisent ni n'écrivent rien."""

    def test_back_or_ctrl_d_writes_nothing(self):
        from unittest.mock import patch

        import script.todo.mail.menu as menu

        compte = account_from_preset("perso", "a@x.ca", "generic")
        for retour in ("0", "", EOFError()):
            with (
                self.subTest(retour=retour),
                patch.object(menu, "_load_accounts", return_value=[compte]),
                patch.object(menu.mail_accounts, "save") as save,
                patch("builtins.input", side_effect=[retour]) as entree,
                patch("builtins.print"),
            ):
                menu._set_signature()
            save.assert_not_called()
            self.assertEqual(entree.call_count, 1)

    def test_the_chosen_account_gets_the_lines(self):
        from unittest.mock import patch

        import script.todo.mail.menu as menu

        compte = account_from_preset("perso", "a@x.ca", "generic")
        with (
            patch.object(menu, "_load_accounts", return_value=[compte]),
            patch.object(menu.mail_accounts, "save") as save,
            patch("builtins.input", side_effect=["perso", "Ana", ""]),
            patch("builtins.print"),
        ):
            menu._set_signature()
        save.assert_called_once()
        self.assertEqual(compte.signature, "Ana")


class TestRetryPassword(unittest.TestCase):
    def setUp(self):
        self.account = account_from_preset("perso", "a@x.ca", "generic")
        self.vault = {}

    def _todo(self):
        from unittest.mock import MagicMock

        return MagicMock()

    def test_a_timeout_does_not_blame_the_password(self):
        """Le serveur n'a RIEN dit : la commande est partie, aucune réponse.
        Accuser le mot de passe envoie chercher un mot de passe
        d'application pour un problème qui est ailleurs : un délai d'attente
        dépassé n'est pas un refus d'authentification."""
        lignes = self._lignes_affichees(
            "gmail",
            cause="connexion IMAP refusée : The read operation timed out",
        )
        self.assertNotIn("mot de passe d'application", lignes)

    def _invite(self, preset_key):
        """L'invite EXACTE affichée par `getpass`, pas ce qui la précède."""
        from unittest.mock import patch

        from script.todo.mail.menu import retry_password

        vues = []
        with (
            patch(
                "getpass.getpass",
                side_effect=lambda p="": vues.append(p) or "",
            ),
            patch("script.todo.mail.menu.secret_store_for"),
            patch("builtins.print"),
        ):
            retry_password(
                self._todo(),
                account_from_preset("essai", "a@x.ca", preset_key),
                connect_fn=lambda a, p: None,
            )
        return vues[0]

    def test_the_prompt_itself_asks_for_the_app_password(self):
        """La note se lit une fois ; l'invite se relit à CHAQUE tentative.
        « Mot de passe : » inviterait à saisir celui du compte, que ces
        fournisseurs refusent."""
        self.assertIn("application", self._invite("gmail"))

    def test_a_generic_provider_keeps_the_plain_prompt(self):
        self.assertNotIn("application", self._invite("generic"))

    def test_the_note_gives_the_address_not_a_menu_path(self):
        """Google cache cette page : un chemin de menu ne suffit pas, et
        les intitulés changent. L'URL, elle, se colle."""
        lignes = self._lignes_affichees("gmail")
        self.assertIn("https://myaccount.google.com/apppasswords", lignes)

    def test_googles_own_wording_is_recognised(self):
        """Une fois la double authentification active, Gmail répond
        « [ALERT] Application-specific password required » — sans
        « invalid credentials » ni « authentication failed ». Une liste de
        libellés attendus est toujours en retard sur les serveurs réels."""
        lignes = self._lignes_affichees(
            "gmail",
            cause=(
                "b'[ALERT] Application-specific password required:"
                " https://support.google.com/accounts/answer/185833'"
            ),
        )
        self.assertIn("mot de passe d'application", lignes)

    def test_an_unknown_refusal_still_shows_the_note(self):
        """La note est un CONSEIL, pas un verdict : la taire à tort coûte
        la panne, la donner à tort coûte une ligne. Un serveur dont on ne
        connaît pas la formulation doit donc l'obtenir."""
        lignes = self._lignes_affichees(
            "gmail", cause="b'[NO] something we have never seen before'"
        )
        self.assertIn("mot de passe d'application", lignes)

    def test_a_microsoft_refusal_says_why_it_will_keep_refusing(self):
        """Microsoft n'accepte plus aucun mot de passe sur IMAP. Redemander
        le mot de passe sans le dire fait retaper un secret correct à
        quelqu'un qui croira s'être trompé, autant de fois qu'on le lui
        redemande. La note ne dépendait que du drapeau « mot de passe
        d'application », que ce fournisseur n'a justement plus."""
        lignes = self._lignes_affichees(
            "outlook", cause="b'[AUTHENTICATIONFAILED] Invalid credentials'"
        )
        self.assertIn("OAuth", lignes)

    def test_a_provider_without_an_app_password_keeps_its_note(self):
        """Le contrôle : la note du préréglage générique existe aussi, et
        la restriction retirée ne doit pas l'avoir noyée pour autant."""
        lignes = self._lignes_affichees("generic")
        self.assertNotIn("mot de passe d'application", lignes)

    def test_an_explicit_refusal_still_blames_the_password(self):
        """Le contrôle symétrique : restreindre l'affichage ne doit pas
        l'avoir supprimé dans le cas où il sert."""
        lignes = self._lignes_affichees(
            "gmail", cause="b'[AUTHENTICATIONFAILED] Invalid credentials'"
        )
        self.assertIn("mot de passe d'application", lignes)

    def _lignes_affichees(self, preset_key, cause=None):
        """Ce que l'utilisateur LIT avant qu'on lui redemande son mot de
        passe, quand la connexion vient d'être refusée."""
        from unittest.mock import patch

        from script.todo.mail.menu import retry_password

        compte = account_from_preset("essai", "a@x.ca", preset_key)
        vues = []
        with (
            patch("getpass.getpass", return_value=""),
            patch("script.todo.mail.menu.secret_store_for"),
            patch(
                "builtins.print",
                side_effect=lambda *a: vues.append(" ".join(map(str, a))),
            ),
        ):
            retry_password(
                self._todo(),
                compte,
                connect_fn=lambda a, p: None,
                cause=cause,
            )
        return "\n".join(vues)

    def test_a_provider_needing_an_app_password_says_so_before_reasking(self):
        """Gmail répond « Invalid credentials » au mot de passe habituel
        exactement comme à une faute de frappe. Sans cette note, l'invite
        pousse à retaper le même — et à se le faire refuser trois fois."""
        lignes = self._lignes_affichees("gmail")
        self.assertIn("mot de passe d'application", lignes)
        # L'instruction PRÉCISE, pas seulement le constat : sans elle, on
        # sait qu'il faut autre chose sans savoir où le prendre.
        self.assertIn("myaccount.google.com", lignes)

    def test_a_generic_provider_says_nothing_of_the_kind(self):
        """Le contrôle négatif : sans lui, une note affichée à TOUS
        passerait ce test aussi bien."""
        self.assertNotIn(
            "mot de passe d'application", self._lignes_affichees("generic")
        )

    def test_updates_the_vault_after_a_good_password(self):
        from unittest.mock import patch

        from script.todo.mail.menu import retry_password

        class OkTransport:
            def logout(self):
                pass

        with (
            patch("getpass.getpass", return_value="bon"),
            patch("script.todo.mail.menu.secret_store_for") as store,
        ):
            store.return_value.set.side_effect = self.vault.__setitem__
            ok = retry_password(
                self._todo(),
                self.account,
                connect_fn=lambda a, p: OkTransport(),
            )
        self.assertTrue(ok)
        self.assertEqual(self.vault[self.account.secret_ref], "bon")

    def test_does_not_touch_the_vault_when_every_try_fails(self):
        from unittest.mock import patch

        from script.todo.mail.menu import retry_password

        def refuse(account, password):
            raise OSError("530 refus")

        with (
            patch("getpass.getpass", return_value="faux"),
            patch("script.todo.mail.menu.secret_store_for") as store,
        ):
            store.return_value.set.side_effect = self.vault.__setitem__
            ok = retry_password(
                self._todo(), self.account, attempts=2, connect_fn=refuse
            )
        self.assertFalse(ok)
        self.assertEqual(self.vault, {})

    def test_ctrl_d_gives_up_without_touching_the_vault(self):
        """Ctrl+D, ou Annuler sur la page, au mot de passe redemandé :
        False, comme une réponse vide, et le coffre n'est pas écrit."""
        from unittest.mock import patch

        from script.todo.mail.menu import retry_password

        with (
            patch("getpass.getpass", side_effect=EOFError),
            patch("script.todo.mail.menu.secret_store_for") as store,
            patch("builtins.print"),
        ):
            self.assertFalse(
                retry_password(
                    self._todo(),
                    self.account,
                    connect_fn=lambda a, p: None,
                    cause=OSError("530 refus"),
                )
            )
        store.return_value.set.assert_not_called()

    def test_empty_input_gives_up(self):
        from unittest.mock import patch

        from script.todo.mail.menu import retry_password

        with patch("getpass.getpass", return_value=""):
            self.assertFalse(
                retry_password(
                    self._todo(), self.account, connect_fn=lambda a, p: None
                )
            )


if __name__ == "__main__":
    unittest.main()
