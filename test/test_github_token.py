#!/usr/bin/env python3
# © 2026 TechnoLibre (http://www.technolibre.ca)
# License AGPL-3.0 or later (http://www.gnu.org/licenses/agpl)
"""Vérifier le jeton GitHub avant d'agir : portées d'un jeton classique,
jeton à granularité fine, adhésion à l'organisation, jeton refusé, et le
menu qui le vérifie une fois par organisation. GitHub est faux."""

import contextlib
import sys
import unittest
from unittest import mock

sys.argv = ["todo.py"]
from script.git import github_fork as gf  # noqa: E402
from script.git import manifest_repo as mr  # noqa: E402
from script.todo import git_fork_menu as gm  # noqa: E402
from script.todo import todo_i18n, ui  # noqa: E402
from script.todo.todo_i18n import t  # noqa: E402
from script.todo.ui.port import ScriptedPort  # noqa: E402
from test.test_pull_requests import Reponse, Session  # noqa: E402


def par_le_port(test, reponses):
    """Le port scripté qui répond `reponses`, lié jusqu'à la fin de
    `test` ; `input` y lève EOFError, comme une entrée fermée."""
    port = ScriptedPort(reponses)
    pile = contextlib.ExitStack()
    pile.enter_context(ui.bind(port))
    pile.enter_context(mock.patch("builtins.input", side_effect=EOFError))
    test.addCleanup(pile.close)
    return port


def confirmations(port):
    """(texte sans indice, défaut, `back`) de chaque question oui/non
    posée au port, dans l'ordre."""
    return [
        (e["prompt"], e["default"], e.get("back", False))
        for e in port.events
        if e.get("kind") == "confirm"
    ]


class AvecEntetes(Reponse):
    def __init__(self, statut, corps=None, entetes=None):
        super().__init__(statut, corps)
        self.headers = entetes or {}


class Client:
    def __init__(
        self,
        portees=("repo", "workflow"),
        adhesion=("membre", "admin"),
        refuse=False,
    ):
        self.portees = None if portees is None else list(portees)
        self.etat = adhesion
        self.refuse = refuse
        self.organisations = []

    def identite(self):
        if self.refuse:
            raise gf.ErreurGitHub("GET /user : 401 Bad credentials", 401)
        return "moi", self.portees

    def adhesion(self, organisation):
        self.organisations.append(organisation)
        return self.etat


class TestLaVerification(unittest.TestCase):
    def test_a_full_classic_token_reports_nothing(self):
        rapport = gf.verifier_jeton(Client(), "Org")
        self.assertEqual(
            rapport,
            {
                "login": "moi",
                "portees": ["repo", "workflow"],
                "role": "admin",
                "codes": [],
            },
        )

    def test_scopes(self):
        self.assertEqual(
            gf.verifier_jeton(Client(portees=()))["codes"],
            ["sans_repo", "sans_workflow"],
        )
        self.assertEqual(
            gf.verifier_jeton(Client(portees=("public_repo", "workflow")))[
                "codes"
            ],
            ["public_seulement"],
        )
        self.assertEqual(
            gf.verifier_jeton(Client(portees=None))["codes"], ["jeton_fin"]
        )

    def test_membership_only_for_another_organisation(self):
        client = Client(adhesion=("absent", None))
        self.assertEqual(gf.verifier_jeton(client, "MOI")["codes"], [])
        self.assertEqual(client.organisations, [])
        for etat, code in (
            ("absent", "pas_membre"),
            ("invitation", "invitation"),
            ("illisible", "adhesion_illisible"),
        ):
            self.assertEqual(
                gf.verifier_jeton(Client(adhesion=(etat, None)), "Org")[
                    "codes"
                ],
                [code],
            )
        self.assertTrue({"pas_membre", "invitation"} <= gf.PROBLEMES_JETON)
        self.assertNotIn("adhesion_illisible", gf.PROBLEMES_JETON)

    def test_a_refused_token_stops_there_other_errors_rise(self):
        client = Client(refuse=True)
        self.assertEqual(
            gf.verifier_jeton(client, "Org")["codes"], ["jeton_refuse"]
        )
        self.assertEqual(client.organisations, [])
        client = mock.Mock()
        client.identite.side_effect = gf.ErreurGitHub("GET /user : 502", 502)
        with self.assertRaises(gf.ErreurGitHub):
            gf.verifier_jeton(client)


class TestLAPI(unittest.TestCase):
    def test_scopes_header_and_membership_states(self):
        session = Session(
            [
                AvecEntetes(
                    200, {"login": "moi"}, {"X-OAuth-Scopes": "repo, read:org"}
                ),
                AvecEntetes(200, {"login": "moi"}),
                Reponse(200, {"state": "active", "role": "member"}),
                Reponse(200, {"state": "pending", "role": "member"}),
                Reponse(404, {"message": "Not Found"}),
                Reponse(403, {"message": "Forbidden"}),
            ]
        )
        client = gf.ClientGitHub("x", session)
        self.assertEqual(client.identite(), ("moi", ["repo", "read:org"]))
        self.assertEqual(client.identite(), ("moi", None))
        self.assertEqual(client.adhesion("Org"), ("membre", "member"))
        self.assertEqual(client.adhesion("Org"), ("invitation", None))
        self.assertEqual(client.adhesion("Org"), ("absent", None))
        self.assertEqual(client.adhesion("Org"), ("illisible", None))
        self.assertEqual(session.appels[2][1], "/user/memberships/orgs/Org")

    def test_an_api_error_carries_its_status(self):
        client = gf.ClientGitHub(
            "x", Session([Reponse(401, {"message": "Bad credentials"})])
        )
        with self.assertRaises(gf.ErreurGitHub) as ctx:
            client.utilisateur()
        self.assertEqual(ctx.exception.statut, 401)


class TestLeMenu(unittest.TestCase):
    def setUp(self):
        ancienne = todo_i18n._current_lang
        todo_i18n._current_lang = "fr"
        self.addCleanup(setattr, todo_i18n, "_current_lang", ancienne)
        from script.todo.todo import TODO

        self.todo = TODO.__new__(TODO)

    def client(self, faux, reponses=(), organisation=None):
        with (
            mock.patch.object(gm.github_fork, "jeton", return_value="x"),
            mock.patch.object(
                gm.github_fork, "ClientGitHub", return_value=faux
            ),
            mock.patch("builtins.input", side_effect=list(reponses)) as entree,
            mock.patch("builtins.print") as sortie,
        ):
            client = self.todo._git_client(organisation)
        texte = "\n".join(str(c.args[0]) for c in sortie.call_args_list)
        return client, entree.call_count, texte

    def test_checked_once_per_organisation(self):
        faux = Client()
        self.assertIs(self.client(faux, organisation="Org")[0], faux)
        self.assertIs(self.client(faux, organisation="org")[0], faux)
        self.assertEqual(faux.organisations, ["Org"])
        self.client(faux, organisation="Autre")
        self.assertEqual(faux.organisations, ["Org", "Autre"])

    def test_a_problem_asks_before_acting_a_warning_does_not(self):
        client, questions, texte = self.client(
            Client(adhesion=("absent", None)), ["n", "n"], "Org"
        )
        self.assertIsNone(client)
        self.assertEqual(questions, 2)
        self.assertIn("❌ Le compte du jeton n'est pas membre", texte)
        faux = Client(adhesion=("absent", None))
        self.assertIs(self.client(faux, ["n", "o"], "Org")[0], faux)
        faux = Client(portees=None)
        client, questions, texte = self.client(faux)
        self.assertEqual((client, questions), (faux, 0))
        self.assertIn("⚠ Jeton à granularité fine", texte)

    def test_a_refused_token_stops_unless_another_is_given(self):
        client, questions, _texte = self.client(Client(refuse=True), ["n"])
        self.assertEqual((client, questions), (None, 1))

    def test_a_problem_asks_through_the_port_and_a_typo_again(self):
        port = par_le_port(self, ["n", "peut-être", "o"])
        faux = Client(adhesion=("absent", None))
        with (
            mock.patch.object(gm.github_fork, "jeton", return_value="x"),
            mock.patch.object(
                gm.github_fork, "ClientGitHub", return_value=faux
            ),
            mock.patch("builtins.print"),
        ):
            self.assertIs(self.todo._git_client("Org"), faux)
        self.assertEqual(
            confirmations(port),
            [
                (t("Configure another GitHub token?"), "n", False),
                (t("Continue anyway?"), "n", False),
                (t("Continue anyway?"), "n", False),
            ],
        )

    def test_ctrl_d_at_offering_the_assistant_answers_no(self):
        port = par_le_port(self, [EOFError()])
        with (
            mock.patch.object(gm.github_fork, "jeton", return_value=""),
            mock.patch.object(
                type(self.todo), "_git_assistant_jeton"
            ) as assistant,
            mock.patch("builtins.print"),
        ):
            self.assertIsNone(self.todo._git_client())
        assistant.assert_not_called()
        self.assertEqual(
            confirmations(port),
            [(t("Configure a GitHub token now?"), "n", False)],
        )

    def test_ctrl_d_at_the_token_offered_queries_nothing(self):
        # Sans jeton, oui à l'assistant, puis Ctrl+D au jeton collé.
        port = par_le_port(self, ["o", EOFError(), "o"])
        with (
            mock.patch.object(gm.github_fork, "jeton", return_value=""),
            mock.patch("getpass.getpass", side_effect=EOFError),
            mock.patch.object(gm.github_fork, "ClientGitHub") as fabrique,
            mock.patch("builtins.print"),
        ):
            self.assertIsNone(self.todo._git_client())
        fabrique.assert_not_called()
        self.assertEqual(port.answers, ["o"])
        self.assertNotIn("_git_jeton_session", self.todo.__dict__)

    def test_ctrl_d_at_the_organisation_checks_nothing(self):
        port = par_le_port(self, [EOFError(), "Org"])
        with (
            mock.patch.object(gm.github_fork, "jeton", return_value="x"),
            mock.patch.object(gm.github_fork, "ClientGitHub") as fabrique,
            mock.patch.object(gm.github_fork, "verifier_jeton") as verifier,
            mock.patch("builtins.print"),
        ):
            self.assertIsNone(self.todo._git_verifier_jeton())
        fabrique.assert_not_called()
        verifier.assert_not_called()
        self.assertEqual(port.answers, ["Org"])
        self.assertEqual([e["kind"] for e in port.events], ["text"])

    def test_the_check_entry_shows_account_and_scopes(self):
        with (
            mock.patch.object(gm.github_fork, "jeton", return_value="x"),
            mock.patch.object(
                gm.github_fork, "ClientGitHub", return_value=Client()
            ),
            mock.patch("builtins.input", return_value="Org"),
            mock.patch("builtins.print") as sortie,
        ):
            self.assertEqual(self.todo._git_verifier_jeton(), 0)
        texte = "\n".join(str(c.args[0]) for c in sortie.call_args_list)
        self.assertIn(
            "Compte : moi · portées : repo, workflow · rôle : admin", texte
        )
        self.assertIn(
            "✓ Le jeton permet toutes les actions de ce menu.", texte
        )


class Coffre:
    """Un faux coffre pykeepass : groupes, entrées par titre, save."""

    class Groupe:
        def __init__(self, name):
            self.name = name
            self.subgroups = []
            self.entries = []

    def __init__(self):
        self.root_group = self.Groupe("Root")
        self.sauvegardes = 0

    def add_group(self, parent, name):
        groupe = self.Groupe(name)
        parent.subgroups.append(groupe)
        return groupe

    def add_entry(self, groupe, titre, utilisateur, mot_de_passe):
        entree = mock.Mock(title=titre, password=mot_de_passe)
        groupe.entries.append(entree)
        return entree

    def find_entries_by_title(self, titre, first=False):
        def tout(g):
            yield from g.entries
            for sg in g.subgroups:
                yield from tout(sg)

        return next(
            (e for e in tout(self.root_group) if e.title == titre), None
        )

    def save(self):
        self.sauvegardes += 1


class TestLeCoffre(unittest.TestCase):
    def setUp(self):
        ancienne = todo_i18n._current_lang
        todo_i18n._current_lang = "fr"
        self.addCleanup(setattr, todo_i18n, "_current_lang", ancienne)
        from script.todo.todo import TODO

        self.todo = TODO.__new__(TODO)
        self.coffre = Coffre()
        self.config = {"kdbx": {"path": "/x.kdbx"}}
        self.todo.config_file = mock.Mock()
        self.todo.config_file.get_config_value.side_effect = self.valeur
        self.todo.kdbx_manager = mock.Mock()
        self.todo.kdbx_manager.get_kdbx.return_value = self.coffre

    def valeur(self, cles):
        noeud = self.config
        for cle in cles:
            noeud = (noeud or {}).get(cle) if isinstance(noeud, dict) else None
        return noeud

    def test_the_token_is_read_env_first_then_vault_then_env_var(self):
        self.assertTrue(self.todo._git_ranger_jeton("du-coffre"))
        self.assertEqual(
            self.coffre.root_group.subgroups[0].name, gm.GROUPE_COFFRE
        )
        appels = []

        def coffre():
            appels.append(1)
            return "du-coffre"

        self.assertEqual(
            gf.jeton("/nulle/part", {"EL_GITHUB_TOKEN": "env"}, coffre), "env"
        )
        self.assertEqual(appels, [])
        with mock.patch.dict(gm.os.environ, {}, clear=True):
            self.assertEqual(self.todo._git_jeton(), "du-coffre")
        self.assertEqual(gf.jeton("/nulle/part", {}, lambda: ""), "")

    def test_storing_again_replaces_and_the_title_is_configurable(self):
        self.todo._git_ranger_jeton("a")
        self.todo._git_ranger_jeton("b")
        self.assertEqual(self.todo._git_jeton_du_coffre(), "b")
        self.assertEqual(len(self.coffre.root_group.subgroups[0].entries), 1)
        self.config["kdbx_config"] = {"github": {"kdbx_key": "Autre titre"}}
        self.assertEqual(self.todo._git_jeton_du_coffre(), "")
        self.assertEqual(self.coffre.sauvegardes, 2)

    def test_no_configured_vault_is_never_opened(self):
        self.config = {}
        self.assertEqual(self.todo._git_jeton_du_coffre(), "")
        self.assertFalse(self.todo._git_ranger_jeton("x"))
        self.todo.kdbx_manager.get_kdbx.assert_not_called()

    def assistant(self, colle, reponses, faux=None):
        with (
            mock.patch("getpass.getpass", return_value=colle),
            mock.patch.object(
                gm.github_fork, "ClientGitHub", return_value=faux or Client()
            ),
            mock.patch("builtins.input", side_effect=reponses),
            mock.patch("builtins.print") as sortie,
        ):
            jeton = self.todo._git_assistant_jeton()
        return jeton, "\n".join(str(c.args[0]) for c in sortie.call_args_list)

    def test_the_assistant_shows_both_kinds_checks_and_stores(self):
        jeton, texte = self.assistant("neuf", [""])
        self.assertEqual(jeton, "neuf")
        self.assertIn(gm.URL_JETON_CLASSIQUE, texte)
        self.assertIn(gm.URL_JETON_FIN, texte)
        self.assertIn("Administration", texte)
        self.assertEqual(self.todo._git_jeton_du_coffre(), "neuf")
        self.assertEqual(self.todo._git_jeton(), "neuf")

    def test_ctrl_d_at_storing_keeps_the_token_for_the_session(self):
        port = par_le_port(self, ["neuf", EOFError()])
        jeton, texte = self.assistant("neuf", [])
        self.assertEqual(jeton, "neuf")
        self.assertEqual(self.todo._git_jeton_du_coffre(), "")
        self.assertEqual(self.todo._git_jeton(), "neuf")
        self.assertNotIn("Rangé dans le coffre", texte)
        self.assertEqual(
            confirmations(port),
            [(t("Store it in the ERPLibre KeePass vault?"), "y", False)],
        )

    def test_ctrl_d_at_the_token_keeps_and_stores_nothing(self):
        # Le « o » qui suit, s'il était lu, rangerait un jeton.
        port = par_le_port(self, [EOFError(), "o"])
        with (
            mock.patch("getpass.getpass", side_effect=EOFError),
            mock.patch.object(gm.github_fork, "ClientGitHub") as fabrique,
            mock.patch("builtins.print"),
        ):
            self.assertIsNone(self.todo._git_assistant_jeton())
        fabrique.assert_not_called()
        self.assertEqual(port.answers, ["o"])
        self.assertEqual([e["kind"] for e in port.events], ["secret"])
        self.assertEqual(self.coffre.root_group.subgroups, [])
        self.assertNotIn("_git_jeton_session", self.todo.__dict__)

    def test_a_refused_or_empty_token_is_neither_kept_nor_stored(self):
        self.assertEqual(
            self.assistant("", []), (None, self.assistant("", [])[1])
        )
        jeton, _texte = self.assistant("mauvais", [], Client(refuse=True))
        self.assertIsNone(jeton)
        self.assertEqual(self.coffre.root_group.subgroups, [])
        self.assertNotIn("_git_jeton_session", self.todo.__dict__)

    def test_a_403_offers_the_assistant_a_404_does_not(self):
        with (
            mock.patch.object(
                type(self.todo), "_git_assistant_jeton"
            ) as assistant,
            mock.patch("builtins.input", return_value="o"),
            mock.patch("builtins.print"),
        ):
            self.todo._git_erreur_github(gf.ErreurGitHub("PATCH : 403", 403))
            self.todo._git_erreur_github(gf.ErreurGitHub("GET : 404", 404))
        assistant.assert_called_once_with()


class TestLaLigneDeCommande(unittest.TestCase):
    def test_a_problem_gives_exit_code_1(self):
        for faux, attendu in ((Client(), 0), (Client(portees=()), 1)):
            with (
                mock.patch.object(mr, "_client", return_value=faux),
                mock.patch.object(
                    mr.repo_upgrade, "version_active", return_value="18.0"
                ),
                mock.patch("builtins.print"),
            ):
                self.assertEqual(
                    mr.main(["token", "--organisation", "Org"]), attendu
                )


if __name__ == "__main__":
    unittest.main()
