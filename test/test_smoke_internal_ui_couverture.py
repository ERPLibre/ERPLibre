#!/usr/bin/env python3
# © 2021-2026 TechnoLibre (http://www.technolibre.ca)
# License AGPL-3.0 or later (http://www.gnu.org/licenses/agpl)

"""Le client HTTP, l'ouverture d'une entrée de menu et les points d'entrée.

Complète `test_smoke_internal_ui`, `test_restore_config_defaults` et
`test_dms_access_repair` sur ce qu'ils ne touchent pas : le transport
(`Session.open`, `Session.rpc`, la connexion complète), le chemin entier de
`check_entry` étape par étape, le rapport du portail, et les codes de sortie
des trois `main`. Aucun serveur ni aucune base : l'ouverture HTTP, `call_kw`,
`run_psql`, `run_shell` et la garde de version sont remplacés par des
doublures.
"""

import contextlib
import io
import json
import os
import sys
import unittest
import urllib.error
from unittest import mock

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(REPO, "script", "odoo", "migration"))
sys.path.append(REPO)

import smoke_internal_ui as ui  # noqa: E402
import smoke_public_url  # noqa: E402

from script.odoo.migration import dms_access_repair as repair  # noqa: E402
from script.odoo.migration import restore_config_defaults as conf  # noqa: E402
from script.todo import todo_i18n  # noqa: E402

BASE_URL = "http://demo.invalid"


class EnAnglais(unittest.TestCase):
    """Fixe la langue des messages, et la rend à la fin du test."""

    def setUp(self):
        self.addCleanup(
            setattr, todo_i18n, "_current_lang", todo_i18n._current_lang
        )
        todo_i18n._current_lang = "en"


def reponse(code, corps, url):
    """Une réponse d'`urlopen`, utilisable comme gestionnaire de contexte."""
    answer = mock.MagicMock()
    answer.__enter__.return_value = answer
    answer.getcode.return_value = code
    answer.geturl.return_value = url
    answer.read.return_value = corps.encode("utf-8")
    return answer


class TestLeTransportHttp(unittest.TestCase):
    """`Session.open` rend (statut, corps) et retient où l'on a atterri."""

    def setUp(self):
        self.session = ui.Session(BASE_URL + "/")

    def test_la_barre_finale_de_l_adresse_est_retiree(self):
        self.assertEqual(self.session.base_url, BASE_URL)

    def test_une_redirection_suivie_est_retenue_comme_destination(self):
        self.session.opener = mock.Mock()
        self.session.opener.open.return_value = reponse(
            200, "<html>connexion</html>", BASE_URL + "/web/login?redirect=/my"
        )
        statut, corps = self.session.open("/my")
        self.assertEqual(statut, 200)
        self.assertEqual(corps, "<html>connexion</html>")
        self.assertEqual(
            self.session.last_url, BASE_URL + "/web/login?redirect=/my"
        )
        requete = self.session.opener.open.call_args.args[0]
        self.assertEqual(requete.full_url, BASE_URL + "/my")
        self.assertEqual(
            self.session.opener.open.call_args.kwargs, {"timeout": 60}
        )

    def test_une_erreur_http_rend_son_statut_et_son_corps(self):
        erreur = urllib.error.HTTPError(
            BASE_URL + "/my", 500, "oups", {}, io.BytesIO(b"trace du serveur")
        )
        self.session.opener = mock.Mock()
        self.session.opener.open.side_effect = erreur
        self.assertEqual(self.session.open("/my"), (500, "trace du serveur"))
        self.assertEqual(self.session.last_url, BASE_URL + "/my")

    def test_une_panne_de_transport_rend_zero_sans_lever(self):
        self.session.opener = mock.Mock()
        self.session.opener.open.side_effect = ConnectionRefusedError(
            "connexion refusée"
        )
        statut, corps = self.session.open("/web/login")
        self.assertEqual(statut, 0)
        self.assertIn("connexion refusée", corps)
        self.assertEqual(self.session.last_url, BASE_URL + "/web/login")


class TestLAppelJsonRpc(unittest.TestCase):
    """`Session.rpc` traduit chaque forme de réponse en (résultat, erreur)."""

    def session(self, statut, corps):
        session = ui.Session(BASE_URL)
        self.vu = {}

        def faux(path, data=None, headers=None):
            self.vu.update(path=path, data=data, headers=headers)
            return statut, corps

        session.open = faux
        return session

    def test_le_resultat_d_un_appel_reussi_est_rendu(self):
        session = self.session(200, json.dumps({"result": {"uid": 7}}))
        self.assertEqual(session.rpc("/x", {}), ({"uid": 7}, None))

    def test_la_requete_est_un_appel_json_rpc_2(self):
        session = self.session(200, json.dumps({"result": []}))
        session.call_kw("res.partner", "read", [[1]], {"limit": 3})
        envoi = json.loads(self.vu["data"].decode("utf-8"))
        self.assertEqual(self.vu["path"], "/web/dataset/call_kw")
        self.assertEqual(
            self.vu["headers"]["Content-Type"], "application/json"
        )
        self.assertEqual(envoi["jsonrpc"], "2.0")
        self.assertEqual(envoi["method"], "call")
        self.assertEqual(
            envoi["params"],
            {
                "model": "res.partner",
                "method": "read",
                "args": [[1]],
                "kwargs": {"limit": 3},
            },
        )

    def test_call_kw_sans_kwargs_envoie_un_dictionnaire_vide(self):
        session = self.session(200, json.dumps({"result": []}))
        session.call_kw("res.partner", "read", [[1]])
        envoi = json.loads(self.vu["data"].decode("utf-8"))
        self.assertEqual(envoi["params"]["kwargs"], {})

    def test_une_panne_de_transport_est_nommee_transport(self):
        resultat, erreur = self.session(0, "x" * 500).rpc("/x", {})
        self.assertIsNone(resultat)
        self.assertEqual(erreur["name"], "transport")
        self.assertEqual(len(erreur["message"]), 200)

    def test_un_corps_qui_n_est_pas_du_json_nomme_le_statut_http(self):
        resultat, erreur = self.session(502, "  Bad Gateway  ").rpc("/x", {})
        self.assertIsNone(resultat)
        self.assertEqual(
            erreur, {"name": "HTTP 502", "message": "Bad Gateway"}
        )

    def test_une_erreur_odoo_rendue_en_200_n_est_pas_un_succes(self):
        corps = json.dumps(
            {
                "error": {
                    "message": "Odoo Server Error",
                    "data": {
                        "name": "builtins.KeyError",
                        "message": " demo_champ \n",
                        "debug": "Traceback...",
                    },
                }
            }
        )
        resultat, erreur = self.session(200, corps).rpc("/x", {})
        self.assertIsNone(resultat)
        self.assertEqual(
            erreur,
            {
                "name": "builtins.KeyError",
                "message": "demo_champ",
                "debug": "Traceback...",
            },
        )

    def test_une_erreur_sans_data_retombe_sur_son_message(self):
        corps = json.dumps({"error": {"message": "Session expirée"}})
        _resultat, erreur = self.session(200, corps).rpc("/x", {})
        self.assertEqual(erreur["name"], "Session expirée")
        self.assertEqual(erreur["message"], "Session expirée")
        self.assertEqual(erreur["debug"], "")

    def test_une_erreur_vide_est_encore_une_erreur(self):
        corps = json.dumps({"error": None})
        resultat, erreur = self.session(200, corps).rpc("/x", {})
        self.assertIsNone(resultat)
        self.assertEqual(erreur["name"], "error")

    @unittest.expectedFailure
    def test_un_json_qui_n_est_pas_un_objet_ne_leve_pas(self):
        """DÉFAUT : `rpc` promet de ne jamais lever, mais un corps JSON
        valide qui n'est pas un objet (`null`, une chaîne) atteint
        `"error" in answer` ou `answer.get` et lève TypeError ou
        AttributeError au lieu de rendre (None, erreur)."""
        resultat, erreur = self.session(200, "null").rpc("/x", {})
        self.assertIsNone(resultat)
        self.assertIsNotNone(erreur)


class TestLaConnexionComplete(EnAnglais):
    """`log_in` : la page, le jeton, le POST, puis la question au serveur."""

    PAGE = (
        '<form><input type="hidden" value="jeton-demo" name="csrf_token"/>'
        '<input name="login"/><input name="password"/></form>'
    )

    def session(self, page, info):
        session = ui.Session(BASE_URL)
        self.envois = []
        reponses = [(200, page), (200, "<html>accueil</html>"), (200, info)]

        def faux(path, data=None, headers=None):
            self.envois.append((path, data))
            return reponses.pop(0)

        session.open = faux
        return session

    def formulaire(self):
        import urllib.parse

        return dict(urllib.parse.parse_qsl(self.envois[1][1].decode("utf-8")))

    def test_le_jeton_est_lu_quel_que_soit_l_ordre_des_attributs(self):
        session = self.session(self.PAGE, json.dumps({"result": {"uid": 2}}))
        ok, raison = session.log_in("demo_base", "test", "test")
        self.assertTrue(ok)
        self.assertEqual(raison, "")
        self.assertEqual(session.uid, 2)
        self.assertEqual(self.formulaire()["csrf_token"], "jeton-demo")

    def test_le_champ_db_n_est_envoye_que_s_il_est_propose(self):
        session = self.session(self.PAGE, json.dumps({"result": {"uid": 2}}))
        session.log_in("demo_base", "test", "test")
        self.assertNotIn("db", self.formulaire())
        page = self.PAGE.replace("<form>", '<form><select name="db"/>')
        session = self.session(page, json.dumps({"result": {"uid": 2}}))
        session.log_in("demo_base", "test", "test")
        self.assertEqual(self.formulaire()["db"], "demo_base")

    def test_on_demande_au_serveur_qui_l_on_est(self):
        session = self.session(self.PAGE, json.dumps({"result": {"uid": 2}}))
        session.log_in("demo_base", "test", "secret-demo")
        self.assertEqual(self.envois[1][0], "/web/login")
        self.assertEqual(self.formulaire()["password"], "secret-demo")
        self.assertEqual(self.envois[2][0], "/web/session/get_session_info")

    def test_sans_uid_c_est_un_mot_de_passe_refuse(self):
        session = self.session(
            self.PAGE, json.dumps({"result": {"uid": False}})
        )
        ok, raison = session.log_in("demo_base", "test", "faux")
        self.assertFalse(ok)
        self.assertEqual(raison, ui.t("Wrong login or password for user"))
        self.assertIsNone(session.uid)

    def test_une_erreur_de_la_question_est_rapportee_telle_quelle(self):
        info = json.dumps(
            {
                "error": {
                    "data": {"name": "SessionExpired", "message": "perdue"}
                }
            }
        )
        ok, raison = self.session(self.PAGE, info).log_in("d", "test", "test")
        self.assertFalse(ok)
        self.assertEqual(raison, "SessionExpired : perdue")


class TestLeRenduDesVues(unittest.TestCase):
    """`views_of` ne retombe sur l'ancien nom que pour une méthode absente."""

    def session(self, reponses):
        session = ui.Session(BASE_URL)
        self.appels = []

        def faux(model, method, args, kwargs=None):
            self.appels.append(method)
            return reponses[method]

        session.call_kw = faux
        return session

    def test_une_vraie_panne_n_essaie_pas_l_ancien_nom(self):
        acces = {"name": "odoo.exceptions.AccessError", "message": "refusé"}
        session = self.session({"get_views": (None, acces)})
        self.assertEqual(session.views_of("demo.modele", []), (None, acces))
        self.assertEqual(self.appels, ["get_views"])
        self.assertIsNone(session._views_method)

    def test_deux_noms_absents_rendent_une_erreur(self):
        absent = {"name": "x", "message": "The method does not exist"}
        session = self.session(
            {"get_views": (None, absent), "load_views": (None, absent)}
        )
        resultat, erreur = session.views_of("demo.modele", [])
        self.assertIsNone(resultat)
        self.assertIs(erreur, absent)
        self.assertEqual(self.appels, ["get_views", "load_views"])

    @unittest.expectedFailure
    def test_l_erreur_du_nom_moderne_n_est_pas_masquee(self):
        """DÉFAUT : une AttributeError levée PENDANT le rendu de `get_views`
        (« 'NoneType' object has no attribute 'arch' ») passe pour une
        méthode absente ; `views_of` retombe sur `load_views`, absent en 18,
        et rend SON erreur — « does not exist ». La panne réelle de la vue
        disparaît derrière un « méthode inconnue »."""
        rendu = {
            "name": "builtins.AttributeError",
            "message": "'NoneType' object has no attribute 'arch'",
        }
        absent = {
            "name": "builtins.AttributeError",
            "message": "The method 'load_views' does not exist",
        }
        session = self.session(
            {"get_views": (None, rendu), "load_views": (None, absent)}
        )
        _resultat, erreur = session.views_of("demo.modele", [])
        self.assertIn("arch", erreur["message"])

    def test_les_champs_connus_sont_tries(self):
        session = ui.Session(BASE_URL)
        session.call_kw = lambda *a, **k: ({"name": {}, "amount": {}}, None)
        self.assertEqual(
            session.known_fields("demo.modele"), (["amount", "name"], None)
        )

    def test_une_erreur_de_fields_get_est_rendue(self):
        session = ui.Session(BASE_URL)
        erreur = {"name": "e", "message": "m"}
        session.call_kw = lambda *a, **k: (None, erreur)
        self.assertEqual(session.known_fields("demo.modele"), (None, erreur))


class TestLesPetitsAnalyseurs(unittest.TestCase):
    """Les fonctions pures que les tests existants n'atteignent pas."""

    def test_un_champ_dans_un_groupe_appartient_au_modele(self):
        arch = (
            '<form><sheet><group><field name="name"/>'
            '<field name="name"/></group></sheet></form>'
        )
        self.assertEqual(ui.arch_fields({"arch": arch}), ["name"])

    def test_un_arch_qui_est_lui_meme_un_champ_est_compte_une_fois(self):
        vues = [
            {"arch": '<field name="amount"/>'},
            {"arch": '<field name="amount"/>'},
            {"arch": '<field name="partner_id.name"/>'},
        ]
        self.assertEqual(ui.arch_fields(vues), ["amount"])

    def test_seuls_les_menus_a_action_sont_balayes(self):
        menus = [
            {"id": 1, "action": False},
            {"id": 2, "action": "ir.actions.act_window,5"},
        ]
        self.assertEqual([m["id"] for m in ui.actionable(menus)], [2])

    def test_une_reference_sans_virgule_ou_sans_entier(self):
        self.assertEqual(ui.split_action(None), (None, None))
        self.assertEqual(ui.split_action("ir.actions.client"), (None, None))
        self.assertEqual(
            ui.split_action(" ir.actions.act_window ,abc"),
            ("ir.actions.act_window", None),
        )

    def test_une_page_d_erreur_en_mode_debug_nomme_son_exception(self):
        page = (
            "<pre>Traceback (most recent call last):\n"
            "  File demo\n"
            "psycopg2.errors.UndefinedColumnError: column demo_col does not exist\n"
            "</pre>"
        )
        self.assertEqual(
            ui.error_from_page(page),
            "psycopg2.errors.UndefinedColumnError: column demo_col does not"
            " exist",
        )

    def test_les_exceptions_du_journal_sont_rendues_dans_l_ordre(self):
        journal = [
            "INFO demo: démarrage",
            "KeyError: 'demo_champ'",
            "werkzeug.exceptions.NotFound: 404 Not Found",
        ]
        self.assertEqual(
            ui.log_exceptions(journal),
            [
                "KeyError: 'demo_champ'",
                "werkzeug.exceptions.NotFound: 404 Not Found",
            ],
        )
        self.assertEqual(ui.log_exceptions(None), [])

    def test_une_trace_est_attachee_a_la_page_du_portail_qui_a_echoue(self):
        journal = [
            "ValueError: compteur cassé",
            '192.0.2.10 - - "GET /my HTTP/1.1" 500 -',
        ]
        portail = ui.blank_entry("Portail", "/my", kind=ui.PORTAL_KIND)
        portail["error"] = {"name": "HTTP 500", "message": "?"}
        appli = ui.blank_entry("Ventes", "/my", kind="ir.actions.act_window")
        appli["error"] = {"name": "KeyError", "message": "rpc"}
        ui.attach_log_reason([portail, appli], journal)
        self.assertEqual(portail["error"]["log"], "ValueError: compteur cassé")
        self.assertNotIn("log", appli["error"])

    def test_une_ligne_de_journal_ordinaire_ne_change_rien(self):
        journal = [
            "ValueError: compteur cassé",
            "INFO demo: une ligne sans requête",
            '192.0.2.10 - - "GET /my HTTP/1.1" 500 -',
        ]
        self.assertEqual(
            ui.reason_for_path(journal, "/my"), "ValueError: compteur cassé"
        )


class TestUnMenuEnBoucle(unittest.TestCase):
    """Un parent qui se désigne lui-même ne fait pas tourner la recherche."""

    def test_la_premiere_page_saute_un_menu_deja_vu(self):
        menus = [
            {"id": 1, "name": "A", "parent_id": False, "action": False},
            {"id": 1, "name": "A", "parent_id": [1, "A"], "action": False},
        ]
        self.assertEqual(ui.apps(menus)[0][1], None)

    def test_la_racine_d_un_menu_s_arrete_sur_une_boucle(self):
        par_id = {
            1: {"id": 1, "parent_id": [2, "B"]},
            2: {"id": 2, "parent_id": [1, "A"]},
        }
        self.assertIn(ui._root_of(par_id[1], par_id)["id"], (1, 2))

    def test_la_racine_est_l_ancetre_sans_parent(self):
        par_id = {
            1: {"id": 1, "name": "Ventes", "parent_id": False},
            2: {"id": 2, "name": "Commandes", "parent_id": [1, "Ventes"]},
            3: {"id": 3, "name": "Devis", "parent_id": [2, "Commandes"]},
        }
        self.assertEqual(ui._root_of(par_id[3], par_id)["name"], "Ventes")


class FausseBase:
    """Une base Odoo réduite à ses réponses `call_kw`, par (modèle, méthode)."""

    def __init__(self, reponses=None):
        self.reponses = {
            ("ir.actions.act_window", "read"): (
                [
                    {
                        "res_model": "demo.commande",
                        "view_mode": "list,form",
                        "domain": "[('state', '=', 'draft')]",
                        "context": "{'lang': 'fr_CA'}",
                        "limit": 5,
                    }
                ],
                None,
            ),
            ("demo.commande", "get_views"): (
                {
                    "views": {
                        "list": {
                            "arch": '<list><field name="name"/>'
                            '<field name="demo_disparu"/></list>'
                        }
                    }
                },
                None,
            ),
            ("demo.commande", "fields_get"): ({"name": {}, "state": {}}, None),
            ("demo.commande", "search_read"): ([], None),
        }
        self.reponses.update(reponses or {})
        self.appels = []

    def session(self):
        session = ui.Session(BASE_URL)

        def faux(model, method, args, kwargs=None):
            self.appels.append((model, method, args, kwargs or {}))
            return self.reponses[(model, method)]

        session.call_kw = faux
        return session

    def appel(self, method):
        return [a for a in self.appels if a[1] == method][0]


class TestOuvrirUneEntreeDeMenu(unittest.TestCase):
    """`check_entry` de bout en bout : chaque étape qui casse est nommée."""

    APP = {"name": "Ventes"}
    MENU = {"name": "Devis", "action": "ir.actions.act_window,42"}

    def ouvrir(self, base, menu=None, limit=20):
        return ui.check_entry(
            base.session(), self.APP, menu or self.MENU, limit
        )

    def test_une_page_saine_lit_ses_colonnes_et_pas_le_champ_disparu(self):
        base = FausseBase()
        resultat = self.ouvrir(base)
        self.assertIsNone(resultat["error"])
        self.assertEqual(resultat["model"], "demo.commande")
        self.assertEqual(resultat["kind"], "ir.actions.act_window")
        self.assertEqual(resultat["unknown_fields"], ["demo_disparu"])
        self.assertEqual(resultat["fields_read"], 1)
        _m, _meth, args, kwargs = base.appel("search_read")
        self.assertEqual(args, [[("state", "=", "draft")], ["name"]])
        self.assertEqual(kwargs["limit"], 5)
        self.assertEqual(kwargs["context"], {"lang": "fr_CA"})
        self.assertFalse(resultat["domain_ignored"])

    def test_l_action_est_lue_par_son_identifiant(self):
        base = FausseBase()
        self.ouvrir(base)
        _m, _meth, args, _kw = base.appel("read")
        self.assertEqual(args[0], [42])

    def test_les_vues_demandees_suivent_le_mode_de_l_action(self):
        base = FausseBase()
        self.ouvrir(base)
        _m, _meth, _args, kwargs = base.appel("get_views")
        self.assertEqual(kwargs["views"], [[False, "list"], [False, "form"]])

    def test_la_limite_de_l_outil_l_emporte_si_elle_est_plus_basse(self):
        base = FausseBase()
        self.ouvrir(base, limit=2)
        self.assertEqual(base.appel("search_read")[3]["limit"], 2)

    def test_une_action_client_n_est_pas_ouverte(self):
        base = FausseBase()
        resultat = self.ouvrir(
            base, menu={"name": "Tableau", "action": "ir.actions.client,7"}
        )
        self.assertEqual(resultat["kind"], "ir.actions.client")
        self.assertIsNone(resultat["error"])
        self.assertEqual(base.appels, [])

    def test_une_action_illisible_est_un_echec_a_l_etape_action(self):
        erreur = {"name": "AccessError", "message": "non"}
        base = FausseBase({("ir.actions.act_window", "read"): (None, erreur)})
        resultat = self.ouvrir(base)
        self.assertEqual(resultat["stage"], "action")
        self.assertIs(resultat["error"], erreur)

    def test_une_action_disparue_ou_sans_modele_n_est_pas_un_echec(self):
        for lecture in ([], [{"res_model": False}]):
            base = FausseBase(
                {("ir.actions.act_window", "read"): (lecture, None)}
            )
            resultat = self.ouvrir(base)
            self.assertIsNone(resultat["error"])
            self.assertEqual(len(base.appels), 1)

    def test_un_modele_absent_du_registre_est_nomme_registry(self):
        erreur = {"name": "werkzeug.exceptions.NotFound", "message": "404"}
        base = FausseBase({("demo.commande", "get_views"): (None, erreur)})
        self.assertEqual(self.ouvrir(base)["stage"], "registry")

    def test_une_vue_cassee_est_nommee_views(self):
        erreur = {"name": "ValueError", "message": "champ inconnu"}
        base = FausseBase({("demo.commande", "get_views"): (None, erreur)})
        resultat = self.ouvrir(base)
        self.assertEqual(resultat["stage"], "views")
        self.assertNotIn("fields_get", [a[1] for a in base.appels])

    def test_une_liste_de_champs_illisible_est_nommee_fields(self):
        erreur = {"name": "AccessError", "message": "non"}
        base = FausseBase({("demo.commande", "fields_get"): (None, erreur)})
        resultat = self.ouvrir(base)
        self.assertEqual(resultat["stage"], "fields")
        self.assertNotIn("search_read", [a[1] for a in base.appels])

    def test_des_donnees_qui_explosent_sont_nommees_records(self):
        erreur = {"name": "KeyError", "message": "demo"}
        base = FausseBase({("demo.commande", "search_read"): (None, erreur)})
        self.assertEqual(self.ouvrir(base)["stage"], "records")

    def test_un_domaine_qui_n_est_pas_une_liste_est_remplace_et_avoue(self):
        action = {
            "res_model": "demo.commande",
            "view_mode": "list",
            "domain": "{'a': 1}",
            "context": "[1]",
            "limit": False,
        }
        base = FausseBase(
            {("ir.actions.act_window", "read"): ([action], None)}
        )
        resultat = self.ouvrir(base, limit=7)
        self.assertTrue(resultat["domain_ignored"])
        _m, _meth, args, kwargs = base.appel("search_read")
        self.assertEqual(args[0], [])
        self.assertEqual(kwargs["context"], {})
        self.assertEqual(kwargs["limit"], 7)


class TestLeParcours(EnAnglais):
    """`crawl` lit les menus, puis ouvre le portail et les applications."""

    MENUS = [
        {
            "id": 1,
            "name": "Ventes",
            "parent_id": False,
            "sequence": 1,
            "action": False,
        },
        {
            "id": 2,
            "name": "Devis",
            "parent_id": [1, "Ventes"],
            "sequence": 1,
            "action": "ir.actions.client,3",
        },
        {
            "id": 3,
            "name": "Clients",
            "parent_id": [1, "Ventes"],
            "sequence": 2,
            "action": "ir.actions.client,4",
        },
    ]

    def session(self, menus):
        session = ui.Session(BASE_URL)
        session.call_kw = lambda *a, **k: menus
        return session

    def test_des_menus_illisibles_levent_avec_la_cause(self):
        session = self.session((None, {"name": "AccessError", "message": "x"}))
        with self.assertRaises(RuntimeError) as ctx:
            ui.crawl(session, lst_portal=[])
        self.assertIn("AccessError", str(ctx.exception))

    def test_par_defaut_une_seule_page_par_application(self):
        lst, echecs = ui.crawl(self.session((self.MENUS, None)), lst_portal=[])
        self.assertEqual(
            [(x["app"], x["menu"]) for x in lst], [("Ventes", "Devis")]
        )
        self.assertEqual(echecs, [])

    def test_tous_les_menus_remontent_a_leur_application(self):
        lst, _echecs = ui.crawl(
            self.session((self.MENUS, None)), every_menu=True, lst_portal=[]
        )
        self.assertEqual(
            [(x["app"], x["menu"]) for x in lst],
            [("Ventes", "Devis"), ("Ventes", "Clients")],
        )


class TestLeRapportDuPortail(EnAnglais):
    """Le portail est compté à part des applications."""

    def portail(self, erreur=None, statut=200):
        item = ui.blank_entry(ui.t("Portal"), "/my", kind=ui.PORTAL_KIND)
        item["status"] = statut
        item["error"] = erreur
        return item

    def appli(self, **kw):
        item = ui.blank_entry("Ventes", "Devis", kind="ir.actions.act_window")
        item.update(model="demo.commande", **kw)
        return item

    def test_un_portail_sain_montre_son_statut(self):
        texte = ui.render([self.portail(), self.appli()], [])
        self.assertIn("✅ /my — HTTP 200", texte)
        self.assertIn(": 1/1", texte)
        self.assertIn(ui.t("Every app opened its first page."), texte)

    def test_un_portail_casse_n_est_pas_un_tout_va_bien(self):
        casse = self.portail(
            {"name": "HTTP 500", "message": "oups", "log": "KeyError: 'x'"},
            statut=500,
        )
        texte = ui.render([casse, self.appli()], [casse])
        self.assertIn("0/1", texte)
        self.assertIn("❌ /my — HTTP 500 : oups", texte)
        self.assertIn("KeyError: 'x'", texte)
        self.assertNotIn(ui.t("Every app opened its first page."), texte)
        self.assertNotIn(ui.t("Apps that failed to open"), texte)

    def test_une_action_non_ouvrable_est_comptee_a_part(self):
        texte = ui.render([self.appli(kind="ir.actions.client")], [])
        self.assertIn(
            "1 " + ui.t("not openable this way (client or server"), texte
        )

    def test_un_echec_montre_l_etape_et_la_premiere_ligne(self):
        item = self.appli(
            stage="records",
            error={"name": "KeyError", "message": "ligne un\nligne deux"},
        )
        texte = ui.render([item], [item])
        self.assertIn(ui.t("loading the first records") + " : KeyError", texte)
        self.assertIn("ligne un", texte)
        self.assertNotIn("ligne deux", texte)
        self.assertIn("[demo.commande]", texte)


class TestSeConnecterPuisParcourir(EnAnglais):
    """`run` ne parcourt rien sans connexion."""

    def test_une_connexion_refusee_leve_avec_le_login(self):
        with (
            mock.patch.object(
                ui.Session, "log_in", return_value=(False, "raison-demo")
            ),
            mock.patch.object(ui, "crawl") as crawl,
        ):
            with self.assertRaises(RuntimeError) as ctx:
                ui.run(BASE_URL, "demo_base", "test", "test", 5)
        self.assertIn("'test'", str(ctx.exception))
        self.assertIn("raison-demo", str(ctx.exception))
        crawl.assert_not_called()

    def test_une_connexion_reussie_transmet_les_options(self):
        with (
            mock.patch.object(ui.Session, "log_in", return_value=(True, "")),
            mock.patch.object(ui, "crawl", return_value=([], [])) as crawl,
        ):
            self.assertEqual(
                ui.run(
                    BASE_URL, "demo_base", "test", "test", 5, True, ["/my/a"]
                ),
                ([], []),
            )
        kwargs = crawl.call_args.kwargs
        self.assertEqual(
            kwargs, {"limit": 5, "every_menu": True, "lst_portal": ["/my/a"]}
        )
        self.assertEqual(crawl.call_args.args[0].base_url, BASE_URL)


class TestLEtatDuCompteTest(unittest.TestCase):
    """`user_state` et `user_exists`, au-delà des cas déjà couverts."""

    def test_une_ligne_illisible_est_inconnue(self):
        self.assertEqual(
            ui.user_state("demo_base", run_psql=lambda b, s: [["?"]]),
            "unknown",
        )

    def test_seul_present_vaut_oui(self):
        self.assertTrue(
            ui.user_exists("demo_base", run_psql=lambda b, s: [["1"]])
        )
        self.assertFalse(
            ui.user_exists("demo_base", run_psql=lambda b, s: [["0"]])
        )
        self.assertFalse(ui.user_exists("demo_base", run_psql=lambda b, s: []))

    def test_sans_executeur_fourni_celui_du_test_public_est_pris(self):
        with mock.patch.object(
            smoke_public_url, "run_psql", return_value=[["1"]]
        ) as psql:
            self.assertEqual(
                ui.user_state("demo_base", "demo_login"), "present"
            )
        base, sql = psql.call_args.args
        self.assertEqual(base, "demo_base")
        self.assertIn("login = 'demo_login'", sql)

    @unittest.expectedFailure
    def test_un_login_avec_apostrophe_donne_une_requete_valide(self):
        """DÉFAUT : le login est collé tel quel entre apostrophes dans le
        SQL. « o'demo » produit `login = 'o'demo'`, une requête invalide :
        psql échoue, et l'outil répond « inconnu » pour un compte qui
        existe. L'apostrophe n'est pas doublée."""
        vu = []
        ui.user_state(
            "demo_base", "o'demo", run_psql=lambda b, s: vu.append(s)
        )
        self.assertIn("login = 'o''demo'", vu[0])


class TestLePointDEntreeDuBackOffice(EnAnglais):
    """Les sorties de `main` qui précèdent le démarrage du serveur."""

    def lancer(self, etat, mismatch=None, pris=False):
        sortie = io.StringIO()
        with (
            mock.patch.object(
                ui, "user_state", return_value=etat
            ) as etat_mock,
            mock.patch.object(
                smoke_public_url,
                "require_matching_version",
                return_value=mismatch,
            ) as garde,
            mock.patch.object(
                smoke_public_url, "port_is_taken", return_value=pris
            ) as port,
            # Une barrière, pas un sujet : chacune de ces sorties précède le
            # démarrage d'Odoo. Une régression qui l'atteindrait échoue ici
            # au lieu de lancer un vrai serveur.
            mock.patch.object(
                smoke_public_url,
                "start_server",
                side_effect=AssertionError("serveur démarré"),
                create=True,
            ),
            contextlib.redirect_stdout(sortie),
        ):
            code = ui.main(["-d", "demo_base", "--login", "demo_login"])
        self.garde, self.port, self.etat = garde, port, etat_mock
        return code, sortie.getvalue()

    def test_un_etat_inconnu_est_un_echec_de_l_outil(self):
        code, texte = self.lancer("unknown")
        self.assertEqual(code, 2)
        self.assertIn("'demo_login'", texte)
        self.assertIn("'demo_base'", texte)
        self.garde.assert_not_called()
        self.etat.assert_called_once_with("demo_base", "demo_login")

    def test_une_base_non_neutralisee_n_a_rien_a_parcourir(self):
        code, texte = self.lancer("absent")
        self.assertEqual(code, 0)
        self.assertIn(ui.t("the database was not neutralized"), texte)
        self.garde.assert_not_called()

    def test_une_autre_version_d_odoo_est_refusee(self):
        code, texte = self.lancer("present", mismatch="18.0 contre 12.0")
        self.assertEqual(code, 2)
        self.assertIn("18.0 contre 12.0", texte)
        self.port.assert_not_called()

    def test_un_port_deja_pris_est_refuse(self):
        code, texte = self.lancer("present", pris=True)
        self.assertEqual(code, 2)
        self.port.assert_called_once_with(smoke_public_url.DEFAULT_PORT)
        self.assertIn(str(smoke_public_url.DEFAULT_PORT), texte)


def rapport_conf(**extra):
    base = {
        "dry_run": True,
        "pricelist_before": 1,
        "pricelist_after": 1,
        "pricelist_group": True,
        "reconcile_before": 0,
        "reconcile_after": 0,
        "cash_journals": 2,
    }
    base.update(extra)
    return base


class TestLePointDEntreeDesReglages(EnAnglais):
    """`restore_config_defaults.main` : garde, script et code de sortie."""

    def lancer(self, argv, rapport=None, souci=None, panne=None):
        sortie = io.StringIO()
        shell = mock.Mock(return_value=rapport, side_effect=panne)
        with (
            mock.patch.object(
                conf.database_cleanup,
                "require_matching_version",
                return_value=souci,
            ),
            mock.patch.object(conf.database_cleanup, "run_shell", shell),
            contextlib.redirect_stdout(sortie),
        ):
            code = conf.main(["-d", "demo_base"] + argv)
        self.shell = shell
        return code, sortie.getvalue()

    def test_une_autre_version_est_refusee_avant_odoo(self):
        code, texte = self.lancer([], souci="18.0 contre 12.0")
        self.assertEqual(code, 2)
        self.assertIn("18.0 contre 12.0", texte)
        self.shell.assert_not_called()

    def test_sans_apply_le_script_est_en_lecture_seule(self):
        self.lancer([], rapport=rapport_conf())
        base, config, script = self.shell.call_args.args
        self.assertEqual((base, config), ("demo_base", "config.conf"))
        self.assertIn("DRY = True", script)

    def test_avec_apply_le_script_ecrit(self):
        self.lancer(["--apply"], rapport=rapport_conf())
        self.assertIn("DRY = False", self.shell.call_args.args[2])

    def test_l_echo_du_shell_est_imprime_avec_son_sablier(self):
        self.lancer([], rapport=rapport_conf())
        sortie = io.StringIO()
        with contextlib.redirect_stdout(sortie):
            self.shell.call_args.kwargs["echo"]("démarrage")
        self.assertEqual(sortie.getvalue(), "⧖ démarrage\n")

    def test_un_shell_en_panne_est_un_echec(self):
        code, texte = self.lancer([], panne=RuntimeError("odoo-bin absent"))
        self.assertEqual(code, 2)
        self.assertIn("odoo-bin absent", texte)

    def test_une_erreur_du_script_est_un_echec(self):
        code, texte = self.lancer(
            [], rapport=rapport_conf(error="KeyError: x")
        )
        self.assertEqual(code, 2)
        self.assertIn("KeyError: x", texte)

    def test_une_base_saine_rend_zero(self):
        code, _texte = self.lancer(
            [], rapport=rapport_conf(reconcile_before=3)
        )
        self.assertEqual(code, 0)

    def test_un_manque_sans_apply_rend_un(self):
        code, texte = self.lancer([], rapport=rapport_conf())
        self.assertEqual(code, 1)
        self.assertIn(ui.t("No bank reconciliation model, for"), texte)
        self.assertNotIn(
            ui.t("No pricelist, and the pricelist feature is on."), texte
        )

    def test_une_reparation_reussie_rend_zero(self):
        code, texte = self.lancer(
            ["--apply"], rapport=rapport_conf(reconcile_after=4)
        )
        self.assertEqual(code, 0)
        self.assertIn(conf.t("Odoo recreated them."), texte)

    def test_une_reparation_incomplete_rend_un_et_nomme_le_reste(self):
        code, texte = self.lancer(
            ["--apply"],
            rapport=rapport_conf(pricelist_before=0, pricelist_after=1),
        )
        self.assertEqual(code, 1)
        self.assertIn(
            conf.t("Still missing after the repair.") + " reconcile", texte
        )
        self.assertIn(conf.t("pricelists:") + " 0 → 1", texte)
        self.assertIn(conf.t("reconcile models:") + " 0 → 0", texte)


class TestLePointDEntreeDms(EnAnglais):
    """`dms_access_repair.main` : 0 rien à faire, 1 à faire, 2 échec."""

    def lancer(self, argv, rapport=None, panne=None):
        sortie = io.StringIO()
        shell = mock.Mock(return_value=rapport, side_effect=panne)
        with (
            mock.patch.object(
                repair.database_cleanup,
                "require_matching_version",
                return_value=None,
            ),
            mock.patch.object(repair.database_cleanup, "run_shell", shell),
            contextlib.redirect_stdout(sortie),
        ):
            code = repair.main(["-d", "demo_base"] + argv)
        self.shell = shell
        return code, sortie.getvalue()

    def rapport(self, **extra):
        base = {
            "files": 12,
            "directories": 3,
            "witness": "demo_temoin",
            "before": {"directories": 0, "files": 0},
            "roots": ["Racine demo"],
            "already_repaired": False,
            "access_groups_before": 0,
        }
        base.update(extra)
        return base

    def test_le_script_suit_l_option_apply(self):
        self.lancer([], rapport=self.rapport())
        self.assertIn("DRY = True", self.shell.call_args.args[2])
        self.lancer(["--apply"], rapport=self.rapport())
        self.assertIn("DRY = False", self.shell.call_args.args[2])

    def test_un_shell_en_panne_est_un_echec(self):
        code, texte = self.lancer([], panne=RuntimeError("odoo-bin absent"))
        self.assertEqual(code, 2)
        self.assertIn("odoo-bin absent", texte)

    def test_une_erreur_du_script_est_un_echec(self):
        code, _texte = self.lancer([], rapport={"error": "KeyError: x"})
        self.assertEqual(code, 2)

    def test_sans_dms_il_n_y_a_rien_a_faire(self):
        code, texte = self.lancer(["--apply"], rapport={"absent": True})
        self.assertEqual(code, 0)
        self.assertIn(
            repair.t("No DMS in this database, nothing to repair."), texte
        )

    def test_des_documents_invisibles_sont_a_reparer(self):
        code, _texte = self.lancer([], rapport=self.rapport())
        self.assertEqual(code, 1)

    def test_des_documents_visibles_n_ont_rien_a_reparer(self):
        code, _texte = self.lancer(
            [], rapport=self.rapport(before={"directories": 3, "files": 12})
        )
        self.assertEqual(code, 0)

    def test_une_reparation_qui_rend_les_fichiers_visibles_rend_zero(self):
        apres = {"directories": 3, "files": 12}
        code, texte = self.lancer(
            ["--apply"], rapport=self.rapport(created=True, after=apres)
        )
        self.assertEqual(code, 0)
        self.assertIn(repair.t("Now visible to") + " demo_temoin : 3", texte)

    def test_une_reparation_qui_ne_montre_rien_est_un_echec(self):
        apres = {"directories": 3, "files": 0}
        code, _texte = self.lancer(
            ["--apply"], rapport=self.rapport(created=True, after=apres)
        )
        self.assertEqual(code, 2)

    def test_une_base_deja_reparee_rend_zero(self):
        code, _texte = self.lancer(
            ["--apply"], rapport=self.rapport(already_repaired=True)
        )
        self.assertEqual(code, 0)

    @unittest.expectedFailure
    def test_un_dms_vide_n_est_pas_un_echec_de_reparation(self):
        """DÉFAUT : avec `--apply` sur un DMS installé mais vide — aucun
        fichier, aucun dossier racine —, rien n'est créé, `after` reste
        absent, et `main` rend 2 (« échec ») au lieu de 0 (« rien à
        faire ») : une chaîne make qui l'appelle échoue sans motif."""
        vide = self.rapport(
            files=0,
            directories=0,
            roots=[],
            before={"directories": 0, "files": 0},
        )
        code, _texte = self.lancer(["--apply"], rapport=vide)
        self.assertEqual(code, 0)

    @unittest.expectedFailure
    def test_un_dms_vide_n_a_rien_a_faire_en_lecture(self):
        """DÉFAUT : sans `--apply`, un DMS sans aucun fichier rend 1 (« il
        y a à faire ») parce que le témoin voit zéro fichier — mais il n'y
        a rien à voir. Le code de sortie annonce une trouvaille qui n'existe
        pas."""
        vide = self.rapport(
            files=0, directories=0, before={"directories": 0, "files": 0}
        )
        code, _texte = self.lancer([], rapport=vide)
        self.assertEqual(code, 0)


if __name__ == "__main__":
    unittest.main()
