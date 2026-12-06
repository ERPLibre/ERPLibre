#!/usr/bin/env python3
# © 2021-2026 TechnoLibre (http://www.technolibre.ca)
# License AGPL-3.0 or later (http://www.gnu.org/licenses/agpl)

"""La session ouverte par RPC, donnée au navigateur des captures du
back-office.

Le cookie se pose depuis /robots.txt, page sans JavaScript : depuis
/web/login, une requête du site en vol l'écrasait par la session
publique. Une application qui s'ouvre quand même sur la page de
connexion est reprise une fois, puis signalée. Le navigateur est un faux.
"""

import os
import sys
import tempfile
import unittest
from unittest import mock

RACINE = os.path.normpath(os.path.join(os.path.dirname(__file__), ".."))
sys.path.insert(0, RACINE)
sys.path.insert(0, os.path.join(RACINE, "script", "odoo", "migration"))

import report_migration as rm  # noqa: E402


class FauxNavigateur:
    """Rend /web/login pour les `refus` premières ouvertures du
    back-office, l'URL demandée ensuite."""

    def __init__(self, refus=0):
        self.refus = refus
        self.visites = []
        self.cookies = []
        self.current_url = ""

    def get(self, url):
        self.visites.append(url)
        if "/web#" in url and self.refus:
            self.refus -= 1
            self.current_url = url.replace("/web#", "/web/login#")
        else:
            self.current_url = url

    def delete_all_cookies(self):
        self.cookies = []

    def add_cookie(self, cookie):
        self.cookies.append(cookie)

    def execute_script(self, script):
        return ""


class TestHandSession(unittest.TestCase):
    def test_the_cookie_is_set_from_a_page_without_javascript(self):
        nav = FauxNavigateur()
        rm.hand_session(nav, "http://x", "a_sid")
        self.assertEqual(nav.visites, ["http://x/robots.txt"])
        self.assertEqual(
            nav.cookies, [{"name": "session_id", "value": "a_sid", "path": "/"}]
        )
        self.assertNotIn("hand_session(driver, base_url", rm.hand_session.__doc__)

    def test_login_page_is_recognised(self):
        nav = FauxNavigateur()
        nav.current_url = "http://x/web/login#action=1"
        self.assertTrue(rm.on_login_page(nav))
        nav.current_url = "http://x/web#action=1"
        self.assertFalse(rm.on_login_page(nav))

    def test_crawl_never_sets_the_cookie_from_the_login_page(self):
        import inspect

        source = inspect.getsource(rm.crawl_backoffice)
        self.assertNotIn('"/web/login")', source)
        self.assertIn("hand_session(driver, base_url, cookie.value)", source)


class FauxCookie:
    name = "session_id"
    value = "a_rpc_sid"


class FausseSession:
    def __init__(self, base_url):
        self.jar = [FauxCookie()]

    def log_in(self, *args):
        return True, ""


class TestCrawl(unittest.TestCase):
    def lancer(self, refus):
        nav = FauxNavigateur(refus=refus)
        menus = [{"id": 5, "name": "An app", "action": "ir.actions.act_window,7"}]
        with tempfile.TemporaryDirectory() as dossier, mock.patch.multiple(
            rm.internal,
            Session=FausseSession,
            menu_rows=lambda s: (menus, None),
            apps=lambda lst: [(menus[0], menus[0])],
        ), mock.patch.object(rm.time, "sleep"), mock.patch.object(
            rm, "save_screenshot", return_value=(1, 1, False)
        ), mock.patch.object(nav, "get_screenshot_as_png", create=True):
            nav.set_window_size = lambda *a: None
            apps = rm.crawl_backoffice(
                nav, "http://x", "x_base", "12.0", dossier, "source", lambda m: None
            )
        return nav, apps

    def test_a_lost_session_is_handed_again_once(self):
        nav, apps = self.lancer(refus=1)
        self.assertEqual(apps[0]["error"], "")
        self.assertEqual(nav.visites.count("http://x/robots.txt"), 2)

    def test_a_session_lost_twice_is_reported_not_captured_silently(self):
        _nav, apps = self.lancer(refus=2)
        self.assertEqual(
            apps[0]["error"],
            rm.t("Not logged in: the browser shows the login page"),
        )


if __name__ == "__main__":
    unittest.main()
