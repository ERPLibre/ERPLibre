#!/usr/bin/env python3
# © 2026 TechnoLibre (http://www.technolibre.ca)
# License AGPL-3.0 or later (http://www.gnu.org/licenses/agpl)
"""Le banc d'essai mobile local : la façade Bench et l'écran Textual.

L'écran tourne sur un faux banc qui note les appels et rend un
BenchStatus fabriqué ; la façade tourne sur un dossier temporaire tenu
pour la racine du dépôt, avec un `run` de papier et les fonctions de
mobile_bench_server remplacées. Aucun Odoo, PostgreSQL, adb ni réseau ne
part. Les adresses viennent de la plage réservée à la documentation
(192.0.2.0/24), les modèles et les mots de passe sont inventés.

Ce que ces tests gardent :

- l'en-tête passe au rouge sans adresse LAN, au jaune quand elle a
  changé, et chaque élément dit sa raison ; il nomme le téléphone que
  servent les scénarios d'après la liste adb (cible choisie, seul
  téléphone prêt, téléphone retenu), avec son transport, jamais un
  émulateur ;
- les touches du panneau Serveur appellent le banc, et seulement depuis
  ce panneau ; « D » seul ne supprime rien, « D » puis « y » supprime
  tout ;
- le module montre son sha court et sa version, et un commit plus récent ;
  un gabarit périmé ouvre un bandeau ; un échec d'action se lit dans le
  journal sans fermer l'écran ;
- l'écran ne défile jamais, à aucune taille ni sur aucun onglet, bandeau
  ouvert compris : les onglets prennent la hauteur qui reste ; le journal
  et les listes trop pleines (scénarios, résultats, captures, AVD)
  défilent seuls jusqu'à leur dernière ligne, sans barre du panneau
  autour d'eux ;
- le journal se filtre par source ; un changement d'adresse LAN se suit
  d'une touche ;
- quitter demande d'arrêter les serveurs (par défaut) ou de les laisser ;
  pendant une action, il demande d'abord et attend sa fin ;
- la ligne de suivi montre l'action en cours, son temps et sa dernière
  ligne, puis son issue (✅, ❌, ⏹) ; une seule action tourne à la fois ;
  Échap annule la compilation et les scénarios, et seulement eux, par le
  jeton de leur tâche ; ⏹ n'apparaît que quand le banc confirme l'arrêt,
  sinon l'issue réelle reste ; les étapes se lisent dans des sorties
  inventées de compile_and_run.sh, de Gradle et de run.py ;
- (appareils) une autre signature montre le refus et rien d'autre ; `a`
  reste grisé tant que bench_setup manque ; aucun scénario ne part sur une
  WebView trop ancienne ; chat_push est grisé sans ntfy ; le tableau des
  résultats gagne une ligne dès qu'une vérification commence, la clôt à
  son statut, et le résumé de run.py n'en ajoute aucune, échéance
  comprise ; le journal du run se nomme au panneau Tests et à la fin de la
  ligne de suivi, et `g` l'ouvre ; la reconnexion
  tourne à chaque tick ; `e` est grisé sans KVM ; les prérequis se montrent
  avant de partir ; un certificat refusé pendant bench_setup ouvre les
  étapes de l'autorité ;
- (façade) cancel arrête le groupe de la compilation en cours, empêche
  un lancement qu'il précède, et ne survit pas à son bloc : un jeton
  tardif n'arrête jamais l'action suivante ; sans adresse
  LAN rien ne démarre ; un `state.json` ou un
  `bench.env` illisible est nommé et jamais réécrit ; une copie partielle
  est supprimée avant la copie ; un échec de construction du gabarit
  laisse la base ; chaque commande d'une action passe au journal, les
  secrets masqués ; un changement d'adresse LAN réémet le certificat et
  relance les services qui tournaient ; les journaux se suivent ligne à
  ligne ; (façade, appareils) la reconnexion éteinte ne lance rien, une
  autre signature laisse la variante, un certificat refusé marque
  l'autorité « not installed » et une réussite « confirmed », une WebView
  trop ancienne n'écrit ni ne lance rien ; chaque run laisse son journal
  (ligne de commande, sortie masquée, résumé), seuls les plus récents
  restent, et un run refusé avant son lancement n'en laisse aucun.
"""

import contextlib
import io
import os
import re
import signal
import stat
import subprocess
import sys
import tempfile
import threading
import unittest
from pathlib import Path
from unittest import mock

RACINE = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(RACINE))
sys.path.insert(0, str(RACINE / "test"))

from async_case import AsyncCase  # noqa: E402

from script.todo import (
    mobile_adb,  # noqa: E402
    todo_i18n,  # noqa: E402
)
from script.todo import mobile_bench as mb  # noqa: E402
from script.todo import mobile_bench_control as ctl  # noqa: E402
from script.todo import mobile_bench_phone as ph  # noqa: E402
from script.todo import mobile_bench_server as srv  # noqa: E402
from script.todo import mobile_bench_tui as tui  # noqa: E402

SHA = "c9d42c8" + "0" * 33
LAN = "192.0.2.10"
TAILLE = (140, 50)
TELEPHONE = "192.0.2.30:5555"
EMULATEUR = "emulator-5556"
SUMMARY = (
    "\n== Résumé / Summary (12s)\n"
    "  [OK] create_and_sync › task created\n"
    "  [ÉCHEC / FAIL] chat_push › notification shown\n"
    "  [IGNORÉ / SKIP] bench_setup › ntfy link\n"
    "  1 OK, 1 échec(s) / failed, 1 ignoré(s) / skipped\n"
)

SORTIE_RUN = (
    "== create_and_sync — Create and sync a task\n"
    "  ▸ task created\n"
    "    [OK] task created\n"
    "  ▸ task synced\n"
    "    [ÉCHEC / FAIL] task synced — not on the server\n"
    "      capture: /nonexistent/out/create_and_sync_task_synced.png\n"
    "\n== Résumé / Summary (3s)\n"
    "  [OK] create_and_sync › task created\n"
    "  [ÉCHEC / FAIL] create_and_sync › task synced\n"
    "  1 OK, 1 échec(s) / failed, 0 ignoré(s) / skipped\n"
)


def statut(**kw):
    """Un BenchStatus d'un banc en marche, sauf ce que `kw` change."""
    valeurs = dict(
        server="running",
        scheme="https",
        lan_ip=LAN,
        phone="Model Z",
        phone_state="ok",
        ca="confirmed",
        template="ok",
        module=mb.ModuleSource(sha=SHA, subject="Chat module", version="18.0.1.6.0"),
        urls=mb.urls(LAN, mb.PORTS),
        ports=dict(mb.PORTS),
    )
    valeurs.update(kw)
    return mb.BenchStatus(**valeurs)


class FakeBench:
    """Le faux banc : chaque action note son nom dans `calls` et lève
    l'exception que `raises` lui associe."""

    def __init__(self, status=None):
        self.calls = []
        self.schemes = []
        self.raises = {}
        self.log = lambda source, line: None
        self.statut = status or statut()
        self.ticks = 0
        self.appareils = [
            mobile_adb.Appareil(TELEPHONE, "device", "wifi", model="Model_Z")
        ]
        self.avd_list = []
        self.kvm = None
        self.setup_ok = True
        self.link = "erplibre-ntfy:setup?v=1"
        self.webviews = {}
        self.install_issue = "ok"
        self.outcome = ph.RunOutcome(0, "ok", [], [])
        self.targets = []
        self.builds = []
        self.cancels = 0
        # Les jetons des blocs annulables ouverts, puis ceux que cancel a
        # reçus.
        self.jetons = []
        self.jetons_annules = []
        # Le journal que run et run_bench_setup disent avoir écrit, et le
        # dossier des journaux que newest_run_log parcourt (None : aucun).
        self.run_log = None
        self.last_run_log = None
        self.runs = None

    def _note(self, nom):
        self.calls.append(nom)
        if nom in self.raises:
            raise self.raises[nom]

    def status(self):
        return self.statut

    def poll_logs(self):
        pass

    def newest_run_log(self):
        return ph.newest_run_log(self.runs) if self.runs else None

    def cancel(self, token):
        self.cancels += 1
        self.jetons_annules.append(token)
        self.calls.append("cancel")
        return True

    @contextlib.contextmanager
    def cancellable(self, token):
        self.jetons.append(token)
        yield

    def create(self):
        self._note("create")

    def reset(self):
        self._note("reset")

    def drop(self, all_=False):
        self._note("drop_all" if all_ else "drop")

    def start_all(self):
        self._note("start_all")

    def stop_all(self):
        self._note("stop_all")

    def set_scheme(self, scheme):
        self.schemes.append(scheme)
        self._note("set_scheme")

    def reissue_cert(self):
        self._note("reissue_cert")

    def fetch_module(self):
        self._note("fetch_module")
        self.log(
            "bench",
            "$ git -C odoo18.0/addons/ERPLibre_erplibre_addons fetch ERPLibre"
            " 18.0_mobile_chat",
        )
        return True, ""

    def users(self):
        self._note("users")
        return {"bench_phone": "invented-phone-pw", "bench_peer": "invented-peer-pw"}

    def follow_lan_change(self):
        self._note("follow_lan_change")

    # Les appareils : les sondes ne notent rien, les actions notent leur
    # nom et leur cible dans `targets`.

    def devices(self):
        return list(self.appareils)

    def phone_settings(self):
        return {
            "address": TELEPHONE,
            "model": "Model_Z",
            "auto_reconnect": True,
            "variant": None,
            "tests_checkout": "mobile/erplibre_home_mobile_uia",
        }

    def avds(self):
        return list(self.avd_list)

    def kvm_problem(self):
        return self.kvm

    def bench_setup_available(self):
        return self.setup_ok

    def setup_link(self):
        return self.link

    def webview(self, serial):
        return self.webviews.get(serial, ("120.0.6099.230", None))

    def reconnect_tick(self):
        self.ticks += 1
        return "ok"

    def _cible(self, nom, serial):
        self.targets.append(serial)
        self._note(nom)

    def wifi_auto(self):
        self._note("wifi_auto")
        return TELEPHONE

    def pair(self, hote_port, code):
        self._note("pair")
        self.pairing = (hote_port, code)
        return TELEPHONE

    def disconnect(self):
        self._note("disconnect")

    def build_install(self, serial, bench=True):
        self.builds.append(bench)
        self._cible("build_install", serial)
        return self.install_issue

    def run_bench_setup(self, serial):
        self.last_run_log = self.run_log
        self._cible("run_bench_setup", serial)
        return self.outcome

    def push_prerequisites(self, serial):
        self._cible("push_prerequisites", serial)
        return [["adb", "-s", serial, "shell", "dumpsys", "deviceidle", "whitelist"]]

    def apply_prerequisites(self, serial):
        self._cible("apply_prerequisites", serial)
        return []

    def install_ca(self, serial):
        self._cible("install_ca", serial)
        return ph.ca_steps(34)

    def reachability(self, serial):
        self._cible("reachability", serial)
        return {18080: True, 18443: False, 18090: True, 18453: None}

    def start_avd(self, name):
        self._cible("start_avd", name)

    def stop_emulator(self, serial):
        self._cible("stop_emulator", serial)

    def run(self, scenarios, serial):
        self.scenarios = list(scenarios)
        self.last_run_log = self.run_log
        self._cible("run", serial)
        return self.outcome


def texte(app, selecteur):
    return str(app.query_one(selecteur).content)


def avis(app):
    """Les messages des avis encore affichés."""
    return [str(n.message) for n in app._notifications]


def lignes_du_journal(app):
    vue = app.query_one("#log_view")
    return ["".join(seg.text for seg in ligne) for ligne in vue.lines]


class EnAnglais:
    def setUp(self):
        super().setUp()
        avant = todo_i18n._current_lang
        todo_i18n._current_lang = "en"
        self.addCleanup(setattr, todo_i18n, "_current_lang", avant)


def liste_adb(*devices, address=None, model=""):
    """Un Appareils dont adb liste `devices` (serial, état, modèle) et dont
    `state.json` retient `address` et `model`."""
    return tui.Appareils(
        devices=[
            mobile_adb.Appareil(
                serial, etat, mobile_adb.transport_de(serial), model=modele
            )
            for serial, etat, modele in devices
        ],
        settings={"address": address, "model": model} if address else {},
    )


#: Un téléphone branché en USB, au numéro de série inventé.
USB = "INVENTED0USB1"


class TestHeader(EnAnglais, unittest.TestCase):
    def styles(self, s):
        return [style for _texte, style in tui.header_segments(s)]

    def test_header_is_red_without_lan_ip(self):
        self.assertIn("red", self.styles(statut(lan_ip=None)))

    def test_header_is_green_when_all_is_well(self):
        segments = tui.header_segments(
            statut(), liste_adb((TELEPHONE, "device", "Model_Z"))
        )
        self.assertEqual({"green"}, {style for _t, style in segments})
        textes = " | ".join(t for t, _s in segments)
        for attendu in ("Server ● running https", f"LAN {LAN}", "Model_Z", "CA ✓"):
            self.assertIn(attendu, textes)
        self.assertIn("Template ✓ c9d42c8", textes)

    def test_each_item_says_its_reason(self):
        segments = dict(
            (t.split()[0], (t, s))
            for t, s in tui.header_segments(
                statut(
                    server="degraded",
                    degraded=["ntfy"],
                    lan_changed=True,
                    ca="not installed",
                    template="stale",
                ),
                liste_adb((USB, "unauthorized", "")),
            )
        )
        self.assertEqual("yellow", segments["Server"][1])
        self.assertIn("ntfy", segments["Server"][0])
        self.assertEqual(
            ("yellow", True), (segments["LAN"][1], "changed" in segments["LAN"][0])
        )
        self.assertEqual((f"Phone ● {USB} unauthorized", "red"), segments["Phone"])
        self.assertEqual(("CA ✗", "red"), segments["CA"])
        self.assertIn("stale", segments["Template"][0])
        self.assertEqual("yellow", segments["Template"][1])

    def test_unknown_ca_and_error_server(self):
        styles = dict(
            (t.split()[0], s)
            for t, s in tui.header_segments(statut(server="error", ca="unknown"))
        )
        self.assertEqual("red", styles["Server"])
        self.assertEqual("yellow", styles["CA"])


class TestHeaderPhone(EnAnglais, unittest.TestCase):
    """Le téléphone de l'en-tête, lu dans des listes adb inventées."""

    def telephone(self, a, target=None, **kw):
        return tui.phone_segment(statut(**kw), a, target)

    def test_a_usb_phone_ready_is_named_with_its_transport(self):
        self.assertEqual(
            ("Phone ● Pixel_7 (USB)", "green"),
            self.telephone(liste_adb((USB, "device", "Pixel_7")), phone=""),
        )

    def test_a_wifi_phone_ready_shows_its_address(self):
        self.assertEqual(
            (f"Phone ● Model_Z (Wi-Fi {TELEPHONE})", "green"),
            self.telephone(
                liste_adb(
                    (TELEPHONE, "device", "Model_Z"),
                    address=TELEPHONE,
                    model="Model_Z",
                )
            ),
        )

    def test_the_remembered_model_names_a_device_adb_lists_bare(self):
        self.assertEqual(
            (f"Phone ● Model_Z (Wi-Fi {TELEPHONE})", "green"),
            self.telephone(
                liste_adb((TELEPHONE, "device", ""), address=TELEPHONE, model="Model_Z")
            ),
        )

    def test_a_remembered_phone_out_of_reach_is_yellow(self):
        self.assertEqual(
            ("Phone ● Model_Z remembered, disconnected", "yellow"),
            self.telephone(liste_adb(address=TELEPHONE, model="Model_Z")),
        )

    def test_without_device_list_the_status_names_the_remembered_one(self):
        self.assertEqual(
            ("Phone ● Model Z remembered, disconnected", "yellow"),
            tui.phone_segment(statut()),
        )

    def test_unauthorized_and_offline_are_red_with_their_serial(self):
        for serial, etat in ((USB, "unauthorized"), (TELEPHONE, "offline")):
            with self.subTest(etat=etat):
                self.assertEqual(
                    (f"Phone ● {serial} {etat}", "red"),
                    self.telephone(liste_adb((serial, etat, ""), address=TELEPHONE)),
                )

    def test_the_remembered_address_comes_first_among_unready(self):
        texte, style = self.telephone(
            liste_adb(
                (USB, "unauthorized", ""),
                (TELEPHONE, "offline", ""),
                address=TELEPHONE,
            )
        )
        self.assertEqual((f"Phone ● {TELEPHONE} offline", "red"), (texte, style))

    def test_none_only_without_phone_listed_or_remembered(self):
        self.assertEqual(
            ("Phone ● none", "yellow"), self.telephone(liste_adb(), phone="")
        )

    def test_emulators_are_not_phones(self):
        emulateur = (EMULATEUR, "device", "sdk_gphone64")
        self.assertEqual(
            ("Phone ● none", "yellow"),
            self.telephone(liste_adb(emulateur), EMULATEUR, phone=""),
        )
        self.assertEqual(
            ("Phone ● Pixel_7 (USB)", "green"),
            self.telephone(liste_adb(emulateur, (USB, "device", "Pixel_7")), EMULATEUR),
        )

    def test_several_phones_without_target_give_their_number(self):
        a = liste_adb(
            (USB, "device", "Pixel_7"),
            (TELEPHONE, "device", "Model_Z"),
            (EMULATEUR, "device", "sdk_gphone64"),
        )
        self.assertEqual(("Phone ● 2 phones", "yellow"), self.telephone(a))
        self.assertEqual(("Phone ● 2 phones", "yellow"), self.telephone(a, EMULATEUR))
        self.assertEqual(("Phone ● Pixel_7 (USB)", "green"), self.telephone(a, USB))

    def test_one_phone_over_usb_and_wifi_counts_once(self):
        a = liste_adb(
            (USB, "device", "Model_Z"),
            (TELEPHONE, "device", "Model_Z"),
            address=TELEPHONE,
            model="Model_Z",
        )
        self.assertEqual(
            (f"Phone ● Model_Z (Wi-Fi {TELEPHONE})", "green"), self.telephone(a)
        )
        self.assertEqual(("Phone ● Model_Z (USB)", "green"), self.telephone(a, USB))

    def test_a_ready_phone_wins_over_an_unauthorized_one(self):
        a = liste_adb((USB, "unauthorized", ""), (TELEPHONE, "device", "Model_Z"))
        self.assertEqual("green", self.telephone(a)[1])

    def test_french(self):
        todo_i18n._current_lang = "fr"
        self.assertEqual(
            "Téléphone ● Pixel_7 (USB)",
            self.telephone(liste_adb((USB, "device", "Pixel_7")))[0],
        )
        self.assertEqual(
            "Téléphone ● Model_Z mémorisé, déconnecté",
            self.telephone(liste_adb(address=TELEPHONE, model="Model_Z"))[0],
        )
        self.assertEqual(
            "Téléphone ● 2 téléphones",
            self.telephone(
                liste_adb((USB, "device", "Pixel_7"), (TELEPHONE, "device", "Z"))
            )[0],
        )


class TuiCase(EnAnglais, AsyncCase):
    def ouvrir(self, fake, **kw):
        kw.setdefault("confirm_quit", False)
        return tui.build_app(fake, **kw)

    async def attendre(self, app, pilot):
        await pilot.pause()
        await app.workers.wait_for_complete()
        await pilot.pause()


class TestServerPanel(TuiCase):
    async def test_server_keys_call_the_bench(self):
        fake = FakeBench(statut(server="stopped"))
        app = self.ouvrir(fake)
        async with app.run_test(size=TAILLE) as pilot:
            await self.attendre(app, pilot)
            await pilot.press("1", "c")
            await self.attendre(app, pilot)
            self.assertIn("create", fake.calls)
            for touche, nom in (
                ("r", "reset"),
                ("d", "drop"),
                ("s", "start_all"),
                ("h", "set_scheme"),
                ("k", "reissue_cert"),
                ("m", "fetch_module"),
                ("u", "users"),
            ):
                await pilot.press(touche)
                await self.attendre(app, pilot)
                self.assertIn(nom, fake.calls, touche)
            self.assertEqual(["http"], fake.schemes)
            self.assertNotIn("drop_all", fake.calls)

    async def test_s_stops_running_servers(self):
        fake = FakeBench(statut(server="running"))
        app = self.ouvrir(fake)
        async with app.run_test(size=TAILLE) as pilot:
            await self.attendre(app, pilot)
            await pilot.press("s")
            await self.attendre(app, pilot)
        self.assertEqual(["stop_all"], fake.calls)

    async def test_server_keys_do_nothing_on_the_log_tab(self):
        fake = FakeBench()
        app = self.ouvrir(fake)
        async with app.run_test(size=TAILLE) as pilot:
            await self.attendre(app, pilot)
            await pilot.press("5", "c", "r", "d")
            await self.attendre(app, pilot)
        self.assertEqual([], fake.calls)

    async def test_drop_all_needs_a_second_key(self):
        fake = FakeBench()
        app = self.ouvrir(fake)
        async with app.run_test(size=TAILLE) as pilot:
            await self.attendre(app, pilot)
            await pilot.press("D")
            await self.attendre(app, pilot)
            self.assertEqual([], fake.calls)
            await pilot.press("y")
            await self.attendre(app, pilot)
            self.assertEqual(["drop_all"], fake.calls)

    async def test_another_action_cancels_drop_all(self):
        fake = FakeBench()
        app = self.ouvrir(fake)
        async with app.run_test(size=TAILLE) as pilot:
            await self.attendre(app, pilot)
            await pilot.press("D", "k", "y")
            await self.attendre(app, pilot)
        self.assertEqual(["reissue_cert"], fake.calls)

    async def test_module_line_shows_sha7_and_version(self):
        fake = FakeBench()
        app = self.ouvrir(fake)
        async with app.run_test(size=TAILLE) as pilot:
            await self.attendre(app, pilot)
            info = texte(app, "#server_info")
            self.assertIn("c9d42c8 18.0.1.6.0", info)
            self.assertNotIn("newer commit available", info)
            fake.statut = statut(module_newer=True)
            app.refresh_status()
            await self.attendre(app, pilot)
            self.assertIn("newer commit available", texte(app, "#server_info"))

    async def test_http_is_labelled_cleartext(self):
        fake = FakeBench(statut(scheme="http"))
        app = self.ouvrir(fake)
        async with app.run_test(size=TAILLE) as pilot:
            await self.attendre(app, pilot)
            self.assertIn("http (cleartext)", texte(app, "#server_info"))

    async def test_m_fetches_and_logs_the_git_command(self):
        fake = FakeBench()
        app = self.ouvrir(fake)
        async with app.run_test(size=TAILLE) as pilot:
            await self.attendre(app, pilot)
            await pilot.press("m")
            await self.attendre(app, pilot)
            await pilot.press("5")
            await self.attendre(app, pilot)
            # Le journal coupe les lignes longues : la commande se relit
            # bout à bout.
            journal = "".join(lignes_du_journal(app))
        self.assertIn("fetch_module", fake.calls)
        self.assertIn("fetch ERPLibre 18.0_mobile_chat", journal)

    async def test_stale_template_shows_a_banner(self):
        fake = FakeBench(statut(template="stale"))
        app = self.ouvrir(fake)
        async with app.run_test(size=TAILLE) as pilot:
            await self.attendre(app, pilot)
            bandeau = app.query_one("#banner")
            self.assertTrue(bandeau.display)
            self.assertIn("stale", texte(app, "#banner"))
            fake.statut = statut()
            app.refresh_status()
            await self.attendre(app, pilot)
            self.assertFalse(bandeau.display)

    async def test_problems_are_shown_in_the_banner(self):
        fake = FakeBench(statut(problems=["private/mobile_bench/state.json: bad JSON"]))
        app = self.ouvrir(fake)
        async with app.run_test(size=TAILLE) as pilot:
            await self.attendre(app, pilot)
            self.assertIn("state.json: bad JSON", texte(app, "#banner"))

    async def test_failed_action_is_logged_and_the_screen_stays(self):
        fake = FakeBench(statut(server="stopped"))
        fake.raises["start_all"] = mb.BenchError("no LAN address: nothing was started")
        app = self.ouvrir(fake)
        async with app.run_test(size=TAILLE) as pilot:
            await self.attendre(app, pilot)
            await pilot.press("s")
            await self.attendre(app, pilot)
            await pilot.press("5")
            await self.attendre(app, pilot)
            journal = "\n".join(lignes_du_journal(app))
            self.assertIn("no LAN address", journal)
            self.assertIsNone(app.return_code)

    async def test_odoo_failing_to_start_opens_the_log_on_odoo(self):
        fake = FakeBench(statut(server="stopped"))
        fake.raises["start_all"] = mb.BenchError("Odoo exited:\n--- odoo.log ---")
        app = self.ouvrir(fake)
        async with app.run_test(size=TAILLE) as pilot:
            await self.attendre(app, pilot)
            await pilot.press("s")
            await self.attendre(app, pilot)
            self.assertEqual("log", app.query_one("#tabs").active)
            self.assertEqual("odoo", app.query_one("#log_source").value)

    async def test_users_are_shown_on_request(self):
        fake = FakeBench()
        app = self.ouvrir(fake)
        async with app.run_test(size=TAILLE) as pilot:
            await self.attendre(app, pilot)
            await pilot.press("u")
            await self.attendre(app, pilot)
            self.assertIn(
                "invented-peer-pw", str(app.screen.query_one("#users_text").content)
            )
            await pilot.press("escape")
            await self.attendre(app, pilot)
            self.assertIs(app.screen, app.screen_stack[0])


class TestLogPanel(TuiCase):
    async def test_log_filter_by_source(self):
        fake = FakeBench()
        app = self.ouvrir(fake)
        async with app.run_test(size=TAILLE) as pilot:
            await self.attendre(app, pilot)
            await pilot.press("5")
            await self.attendre(app, pilot)
            fake.log("odoo", "odoo line [bracketed]")
            fake.log("ntfy", "ntfy line")
            fake.log("bench", "$ psql -X")
            await self.attendre(app, pilot)
            tout = "\n".join(lignes_du_journal(app))
            for attendu in ("odoo line [bracketed]", "ntfy line", "$ psql -X"):
                self.assertIn(attendu, tout)
            app.query_one("#log_source").value = "ntfy"
            await self.attendre(app, pilot)
            filtre = "\n".join(lignes_du_journal(app))
            self.assertIn("ntfy line", filtre)
            self.assertNotIn("odoo line", filtre)
            self.assertNotIn("psql", filtre)
            fake.log("odoo", "later odoo line")
            fake.log("ntfy", "later ntfy line")
            await self.attendre(app, pilot)
            filtre = "\n".join(lignes_du_journal(app))
            self.assertIn("later ntfy line", filtre)
            self.assertNotIn("later odoo line", filtre)

    async def test_f_toggles_follow(self):
        fake = FakeBench()
        app = self.ouvrir(fake)
        async with app.run_test(size=TAILLE) as pilot:
            await self.attendre(app, pilot)
            vue = app.query_one("#log_view")
            await pilot.press("5")
            self.assertTrue(vue.auto_scroll)
            await pilot.press("f")
            await self.attendre(app, pilot)
            self.assertFalse(vue.auto_scroll)
            await pilot.press("f")
            await self.attendre(app, pilot)
            self.assertTrue(vue.auto_scroll)

    async def test_lan_change_turns_yellow_and_one_key_follows_it(self):
        fake = FakeBench(statut(lan_changed=True, lan_ip="192.0.2.20"))
        app = self.ouvrir(fake)
        async with app.run_test(size=TAILLE) as pilot:
            await self.attendre(app, pilot)
            lan = [
                s for t, s in tui.header_segments(fake.statut) if t.startswith("LAN")
            ]
            self.assertEqual(["yellow"], lan)
            self.assertIn("192.0.2.20", texte(app, "#banner"))
            await pilot.press("l")
            await self.attendre(app, pilot)
        self.assertEqual(["follow_lan_change"], fake.calls)

    async def test_l_does_nothing_without_a_lan_change(self):
        fake = FakeBench()
        app = self.ouvrir(fake)
        async with app.run_test(size=TAILLE) as pilot:
            await self.attendre(app, pilot)
            await pilot.press("l")
            await self.attendre(app, pilot)
        self.assertEqual([], fake.calls)


#: Les tailles de terminal où la mise en page se mesure, et les onglets
#: avec la touche qui les ouvre.
TAILLES = ((80, 24), (100, 30), (120, 40), (160, 50))
ONGLETS = (
    ("1", "server"),
    ("2", "phone"),
    ("3", "tests"),
    ("4", "emulators"),
    ("5", "log"),
)


#: Les types des conteneurs que barres_verticales parcourt autour d'un
#: panneau : aucun ne doit défiler.
CONTENEURS = ("Screen", "TabbedContent", "ContentSwitcher", "TabPane")


def barres_verticales(app, onglet):
    """Les widgets de l'écran et de l'onglet `onglet` qui montrent une
    barre de défilement verticale : l'écran, les onglets, leur
    ContentSwitcher, le panneau et ce qu'il contient."""
    onglets = app.query_one("#tabs")
    panneau = app.query_one(f"#{onglet}")
    widgets = [app.screen, onglets, panneau.parent, panneau]
    widgets += list(panneau.walk_children())
    return [
        f"{type(w).__name__}#{w.id}"
        for w in widgets
        if w.display and w.show_vertical_scrollbar
    ]


class TestLayout(TuiCase):
    async def test_nothing_scrolls_when_the_content_fits(self):
        """L'écran ne défile jamais, et les onglets occupent toute la
        hauteur entre les lignes fixes et le pied."""
        for taille in TAILLES:
            app = self.ouvrir(FakeBench())
            async with app.run_test(size=taille) as pilot:
                await self.attendre(app, pilot)
                for touche, onglet in ONGLETS:
                    with self.subTest(taille=taille, onglet=onglet):
                        await pilot.press(touche)
                        await self.attendre(app, pilot)
                        self.assertEqual(onglet, app.query_one("#tabs").active)
                        self.assertEqual(taille, tuple(app.screen.virtual_size))
                        self.assertEqual([], barres_verticales(app, onglet))
                        self.assertEqual(
                            app.query_one("Footer").region.y,
                            app.query_one("#tabs").region.bottom,
                        )

    async def test_a_long_log_scrolls_by_itself_to_its_last_line(self):
        fake = FakeBench()
        app = self.ouvrir(fake)
        async with app.run_test(size=(80, 24)) as pilot:
            await self.attendre(app, pilot)
            await pilot.press("5")
            for i in range(200):
                fake.log("odoo", f"odoo line {i}")
            await self.attendre(app, pilot)
            vue = app.query_one("#log_view")
            self.assertEqual(["RichLog#log_view"], barres_verticales(app, "log"))
            self.assertGreater(vue.max_scroll_y, 0)
            self.assertEqual(vue.max_scroll_y, vue.scroll_y)
            self.assertTrue(lignes_du_journal(app)[-1].rstrip().endswith("line 199"))
            self.assertEqual(
                len(vue.lines), vue.scroll_y + vue.scrollable_content_region.height
            )

    async def test_a_long_results_table_scrolls_to_its_last_row(self):
        """Quarante vérifications et des captures dans 80×24 : le
        tableau garde ses lignes visibles et défile jusqu'à la dernière,
        sans que l'écran défile."""
        resume = "".join(f"  [OK] create_and_sync › check {i}\n" for i in range(40))
        fake = FakeBench()
        fake.outcome = ph.RunOutcome(
            0,
            "ok",
            mb.parse_run_summary("\n== Résumé / Summary (9s)\n" + resume),
            [f"/nonexistent/out/check_{i}.png" for i in range(8)],
        )
        app = self.ouvrir(fake)
        async with app.run_test(size=(80, 24)) as pilot:
            await self.attendre(app, pilot)
            await pilot.press("3")
            await self.attendre(app, pilot)
            cocher(app, "create_and_sync")
            await pilot.press("enter")
            await self.attendre(app, pilot)
            table = app.query_one("#results")
            self.assertEqual(40, table.row_count)
            self.assertGreaterEqual(table.size.height, 4)
            self.assertTrue(table.show_vertical_scrollbar)
            self.assertFalse(app.screen.show_vertical_scrollbar)
            table.move_cursor(row=39)
            await self.attendre(app, pilot)
            self.assertGreater(table.max_scroll_y, 0)
            self.assertEqual(table.max_scroll_y, table.scroll_y)
            self.assertIn("check 39", [str(c) for c in table.get_row_at(39)])

    async def test_the_screen_fits_under_a_banner(self):
        """Un bandeau de trois lignes serre les onglets : l'écran ne
        défile toujours pas et les onglets touchent le pied."""
        fake = FakeBench(
            statut(template="stale", problems=["invented problem one", "two"])
        )
        for taille in ((80, 24), (120, 40)):
            app = self.ouvrir(fake)
            async with app.run_test(size=taille) as pilot:
                await self.attendre(app, pilot)
                self.assertTrue(app.query_one("#banner").display)
                for touche, onglet in ONGLETS:
                    with self.subTest(taille=taille, onglet=onglet):
                        await pilot.press(touche)
                        await self.attendre(app, pilot)
                        self.assertEqual(taille, tuple(app.screen.virtual_size))
                        self.assertFalse(app.screen.show_vertical_scrollbar)
                        self.assertEqual(
                            app.query_one("Footer").region.y,
                            app.query_one("#tabs").region.bottom,
                        )

    async def verifier_liste_pleine(
        self, app, pilot, onglet, selecteur, dernier, seule=True
    ):
        """La liste `selecteur` de l'onglet `onglet` porte la seule barre
        verticale (`seule` faux : ni l'écran, ni les onglets, ni le
        panneau n'en portent, une liste voisine le peut), l'écran ne
        défile pas, et le curseur posé sur la ligne `dernier` la fait
        défiler jusqu'au bout."""
        liste = app.query_one(selecteur)
        barres = barres_verticales(app, onglet)
        nom = f"{type(liste).__name__}{selecteur}"
        if seule:
            self.assertEqual([nom], barres)
        else:
            self.assertIn(nom, barres)
            self.assertFalse(
                [b for b in barres if b.split("#")[0] in CONTENEURS], barres
            )
        self.assertEqual(app.size, app.screen.virtual_size)
        self.assertEqual(
            app.query_one("Footer").region.y, app.query_one("#tabs").region.bottom
        )
        if hasattr(liste, "move_cursor"):
            liste.move_cursor(row=dernier)
        else:
            liste.highlighted = dernier
        await self.attendre(app, pilot)
        self.assertGreater(liste.max_scroll_y, 0)
        self.assertEqual(liste.max_scroll_y, liste.scroll_y)

    async def test_forty_avds_scroll_in_their_table_only(self):
        fake = FakeBench()
        fake.avd_list = [(f"AVD_{i:02}", "stopped", None) for i in range(40)]
        for taille in ((80, 24), (120, 40)):
            with self.subTest(taille=taille):
                app = self.ouvrir(fake)
                async with app.run_test(size=taille) as pilot:
                    await self.attendre(app, pilot)
                    await pilot.press("4")
                    await self.attendre(app, pilot)
                    self.assertEqual(40, app.query_one("#avds").row_count)
                    await self.verifier_liste_pleine(
                        app, pilot, "emulators", "#avds", 39
                    )
                    self.assertEqual("AVD_39", app.selected_avd()[0])

    async def test_thirty_scenarios_scroll_in_their_list_only(self):
        noms = mb.SCENARIOS + tuple(f"invented_{i:02}" for i in range(26))
        fake = FakeBench()
        for taille in ((80, 24), (120, 40)):
            with self.subTest(taille=taille), mock.patch.object(mb, "SCENARIOS", noms):
                app = self.ouvrir(fake)
                async with app.run_test(size=taille) as pilot:
                    await self.attendre(app, pilot)
                    await pilot.press("3")
                    await self.attendre(app, pilot)
                    liste = app.query_one("#scenarios")
                    self.assertEqual(30, liste.option_count)
                    await self.verifier_liste_pleine(
                        app, pilot, "tests", "#scenarios", 29
                    )
                    self.assertEqual("invented_25", liste.get_option_at_index(29).value)

    async def test_twenty_screenshots_scroll_in_their_list_only(self):
        fake = FakeBench()
        fake.outcome = ph.RunOutcome(
            1,
            "fail",
            mb.parse_run_summary(SUMMARY),
            [f"/nonexistent/out/shot_{i:02}.png" for i in range(20)],
        )
        for taille in ((80, 24), (120, 40)):
            with self.subTest(taille=taille):
                app = self.ouvrir(fake)
                async with app.run_test(size=taille) as pilot:
                    await self.attendre(app, pilot)
                    await pilot.press("3")
                    await self.attendre(app, pilot)
                    cocher(app, "create_and_sync")
                    await pilot.press("enter")
                    await self.attendre(app, pilot)
                    liste = app.query_one("#shots")
                    self.assertEqual(20, liste.option_count)
                    # En 80×24, les captures laissent sa hauteur minimale
                    # à la liste des scénarios : elle défile aussi, à côté
                    # des captures et non autour.
                    await self.verifier_liste_pleine(
                        app, pilot, "tests", "#shots", 19, taille != (80, 24)
                    )
                    self.assertIn(
                        "shot_19.png", str(liste.get_option_at_index(19).prompt)
                    )


class TestQuit(TuiCase):
    async def test_quit_stops_the_servers_by_default(self):
        fake = FakeBench(statut(server="running"))
        app = self.ouvrir(fake, confirm_quit=True)
        async with app.run_test(size=TAILLE) as pilot:
            await self.attendre(app, pilot)
            await pilot.press("q")
            await self.attendre(app, pilot)
            self.assertIsNone(app.return_code)
            await pilot.press("enter")
            await self.attendre(app, pilot)
        self.assertEqual(["stop_all"], fake.calls)
        self.assertEqual(0, app.return_code)

    async def test_quit_can_leave_the_servers_running(self):
        fake = FakeBench(statut(server="running"))
        app = self.ouvrir(fake, confirm_quit=True)
        async with app.run_test(size=TAILLE) as pilot:
            await self.attendre(app, pilot)
            await pilot.press("q")
            await self.attendre(app, pilot)
            await pilot.click("#leave")
            await self.attendre(app, pilot)
        self.assertEqual([], fake.calls)
        self.assertEqual(0, app.return_code)

    async def test_quit_does_not_ask_when_nothing_runs(self):
        fake = FakeBench(statut(server="stopped"))
        app = self.ouvrir(fake, confirm_quit=True)
        async with app.run_test(size=TAILLE) as pilot:
            await self.attendre(app, pilot)
            await pilot.press("q")
            await self.attendre(app, pilot)
        self.assertEqual([], fake.calls)
        self.assertEqual(0, app.return_code)

    async def test_quit_during_an_action_asks_then_waits_for_its_end(self):
        fake = FakeBench(statut(server="stopped"))
        libere = threading.Event()
        fake.create = lambda: (fake.calls.append("create"), libere.wait(10))
        app = self.ouvrir(fake, confirm_quit=True)
        async with app.run_test(size=TAILLE) as pilot:
            await self.attendre(app, pilot)
            await pilot.press("c", "q")
            await pilot.pause()
            self.assertIn(
                "Create the database",
                str(app.screen.query_one("#job_quit_text").content),
            )
            # Création : rien à annuler, le bouton n'est pas offert.
            self.assertEqual([], list(app.screen.query("#cancel")))
            await pilot.press("enter")
            await pilot.pause()
            self.assertIsNone(app.return_code)
            self.assertEqual("create", app.occupe)
            libere.set()
            await self.attendre(app, pilot)
        self.assertEqual(["create"], fake.calls)
        self.assertEqual(0, app.return_code)

    async def test_staying_keeps_the_screen_and_the_action(self):
        fake = FakeBench(statut(server="stopped"))
        libere = threading.Event()
        fake.create = lambda: (fake.calls.append("create"), libere.wait(10))
        app = self.ouvrir(fake, confirm_quit=True)
        async with app.run_test(size=TAILLE) as pilot:
            await self.attendre(app, pilot)
            await pilot.press("c", "q")
            await pilot.pause()
            await pilot.press("escape")
            await pilot.pause()
            libere.set()
            await self.attendre(app, pilot)
            self.assertIsNone(app.return_code)
            self.assertIs(app.screen, app.screen_stack[0])


class TestJobTracking(EnAnglais, unittest.TestCase):
    """Les fonctions pures de la ligne de suivi, sur des sorties inventées
    de compile_and_run.sh, de Gradle et de run.py."""

    def tache(self, genre=""):
        return tui.Tache("build", "Build", 100.0, genre=genre)

    def test_build_steps_follow_the_script_markers_and_gradle(self):
        tache = self.tache("build")
        for ligne in (
            "==> [1/4] web bundle (npm install, npm run build)",
            "vite v5.4.0 building for production...",
        ):
            tui.feed(tache, "build", ligne)
        self.assertEqual("step 1/4: web bundle (npm, vite)", tui.step_text(tache))
        self.assertEqual("vite v5.4.0 building for production...", tache.derniere)
        for ligne in (
            "==> [2/4] Capacitor sync",
            "==> [3/4] Gradle :app:assembleDebug",
            "> Task :app:preBuild UP-TO-DATE",
            "> Task :app:mergeDebugAssets",
        ):
            tui.feed(tache, "build", ligne)
        self.assertEqual(
            "step 3/4: Gradle assembleDebug :app:mergeDebugAssets",
            tui.step_text(tache),
        )
        tui.feed(tache, "build", "==> [4/4] adb install -r")
        tui.feed(tache, "build", "Performing Streamed Install")
        self.assertEqual("step 4/4: adb install -r", tui.step_text(tache))
        self.assertEqual("Performing Streamed Install", tache.derniere)

    def test_lines_of_the_server_logs_are_not_the_last_line(self):
        tache = self.tache("build")
        tui.feed(tache, "build", "==> [1/4] web bundle (npm install, npm run build)")
        tui.feed(tache, "odoo", "INFO mobile_bench werkzeug: GET /web 200")
        tui.feed(tache, "build", "   ")
        self.assertEqual(
            "==> [1/4] web bundle (npm install, npm run build)", tache.derniere
        )

    def test_run_steps_follow_the_scenarios_and_count_the_checks(self):
        tache = self.tache("run")
        self.assertEqual("", tui.step_text(tache))
        for ligne in (
            "Téléphone / phone: 192.0.2.30:5555 — ca.erplibre.home 1.2 (12)",
            "",
            "== create_and_sync — Create and sync a task",
            "  ▸ task created",
            "    $ adb -s 192.0.2.30:5555 shell input tap 10 10",
            "    [OK] task created",
            "  ▸ task synced",
            "    [ÉCHEC / FAIL] task synced — not on the server",
            "== chat_push — Push notification",
            "  ▸ notification shown",
        ):
            tui.feed(tache, "run.py", ligne)
        self.assertEqual(
            "chat_push › notification shown · 1 OK · 1 FAIL", tui.step_text(tache)
        )
        for ligne in SUMMARY.splitlines():
            tui.feed(tache, "run.py", ligne)
        self.assertEqual((1, 1), (tache.ok, tache.echecs))

    def test_run_steps_read_run_py_in_one_language(self):
        for echec, resume in (("ÉCHEC", "Résumé"), ("FAIL", "Summary")):
            with self.subTest(langue=resume):
                tache = self.tache("run")
                for ligne in (
                    "== nfc_card — Carte NFC",
                    "  ▸ ecrire_carte",
                    "    ⏳ en attente de la carte… 59 s",
                    "    ✅ carte détectée (12 s)",
                    "    ✅ [OK] ecrire_carte",
                    "  ▸ carte_recue",
                    "    ❌ aucune carte en 60 s",
                    f"    ❌ [{echec}] carte_recue — rien en 60 s",
                    "",
                    f"== {resume} (24s)",
                    "  ✅ [OK] nfc_card › ecrire_carte",
                    f"  ❌ [{echec}] nfc_card › carte_recue",
                ):
                    tui.feed(tache, "run.py", ligne, maintenant=1.0)
                self.assertEqual((1, 1), (tache.ok, tache.echecs))
                self.assertTrue(tache.resume)
                self.assertEqual(
                    [
                        ("ecrire_carte", "ok", ""),
                        ("carte_recue", "fail", "rien en 60 s"),
                    ],
                    [(v.check, v.statut, v.detail) for v in tache.verifications],
                )

    def test_checks_are_rows_as_soon_as_they_start(self):
        tache = self.tache("run")
        lignes = SORTIE_RUN.splitlines()
        tui.feed(tache, "run.py", lignes[0], 100.0)
        tui.feed(tache, "run.py", lignes[1], 101.0)
        self.assertEqual(
            [("⏳", "create_and_sync", "task created", "4 s", "")],
            [tui.check_row(v, 105.0) for v in tache.verifications],
        )
        tui.feed(tache, "run.py", lignes[2], 103.0)
        tui.feed(tache, "run.py", lignes[3], 104.0)
        for ligne in lignes[4:]:
            tui.feed(tache, "run.py", ligne, 110.0)
        # Le résumé répète les vérifications : il n'ajoute aucune ligne.
        attendu = [
            ("✅", "create_and_sync", "task created", "2 s", ""),
            ("❌", "create_and_sync", "task synced", "6 s", "not on the server"),
        ]
        self.assertEqual(
            attendu, [tui.check_row(v, 200.0) for v in tache.verifications]
        )
        issue = ph.RunOutcome(1, "failed", mb.parse_run_summary(SORTIE_RUN), [])
        self.assertEqual(attendu, tui.result_rows(issue, tache.verifications))
        # Sans lignes vivantes, le résumé seul donne les lignes, sans durée.
        self.assertEqual(
            [(i, sc, c, "", d) for i, sc, c, _du, d in attendu],
            tui.result_rows(issue),
        )

    def test_a_run_cut_short_marks_its_open_check_interrupted(self):
        # Échéance, plantage ou sortie prématurée : aucune annulation
        # confirmée, la vérification ouverte n'est pas « annulée ».
        tache = self.tache("run")
        for ligne in SORTIE_RUN.splitlines()[:4]:
            tui.feed(tache, "run.py", ligne, 100.0)
        tui.close_checks(tache, 116.0)
        issue = ph.RunOutcome(-15, "other", [], [])
        self.assertEqual(
            [
                ("✅", "create_and_sync", "task created", "0 s", ""),
                ("⚠", "create_and_sync", "task synced", "16 s", "interrupted"),
                ("❌", "run.py", "—", "", "other, code -15"),
            ],
            tui.result_rows(issue, tache.verifications),
        )

    def test_a_confirmed_cancel_marks_the_open_check_cancelled(self):
        tache = self.tache("run")
        for ligne in SORTIE_RUN.splitlines()[:4]:
            tui.feed(tache, "run.py", ligne, 100.0)
        tache.annulee = tache.arretee = True
        tui.close_checks(tache, 116.0)
        self.assertEqual(
            [
                ("✅", "create_and_sync", "task created", "0 s", ""),
                ("⏹", "create_and_sync", "task synced", "16 s", "cancelled"),
            ],
            [tui.check_row(v, 200.0) for v in tache.verifications],
        )
        # Une annulation demandée mais pas confirmée ne compte pas.
        autre = self.tache("run")
        tui.feed(autre, "run.py", SORTIE_RUN.splitlines()[1], 100.0)
        autre.annulee = True
        tui.close_checks(autre, 101.0)
        self.assertEqual("⚠", tui.check_row(autre.verifications[0], 101.0)[0])
        delai = tui.result_rows(ph.RunOutcome(None, ph.TIMEOUT, [], []))
        self.assertEqual([("❌", "run.py", "—", "", "timeout")], delai)

    def test_a_build_ignores_run_lines_and_the_reverse(self):
        build, run = self.tache("build"), self.tache("run")
        tui.feed(build, "run.py", "== chat_push — Push notification")
        tui.feed(run, "build", "==> [3/4] Gradle :app:assembleDebug")
        self.assertEqual(("", ""), (tui.step_text(build), tui.step_text(run)))

    def test_duration(self):
        self.assertEqual("0 s", tui.duration(-1))
        self.assertEqual("42 s", tui.duration(42.9))
        self.assertEqual("1 min 05 s", tui.duration(65))
        self.assertEqual("1 h 02 min", tui.duration(3725))

    def test_running_line_is_cut_to_the_width(self):
        tache = self.tache("build")
        tache.derniere = "x" * 200
        ligne = tui.running_line(tache, 165.0, 60, image=1)
        self.assertEqual(60, len(ligne))
        self.assertTrue(ligne.startswith(f"{tui.SPINNER[1]} Build — 1 min 05 s"))
        self.assertTrue(ligne.endswith("…"))
        self.assertIn("x" * 200, tui.running_line(tache, 165.0, 0))

    def test_end_lines(self):
        tache = self.tache()
        self.assertEqual(("✅ Build — 3 s", "green"), tui.end_line(tache, 103.0))
        texte, style = tui.end_line(tache, 103.0, "adb install failed")
        self.assertEqual("red", style)
        self.assertEqual("❌ Build — adb install failed (see the Log tab)", texte)
        # Demandée sans que le banc ait rien arrêté, l'annulation ne change
        # pas l'issue ; confirmée, elle la remplace.
        tache.annulee = True
        self.assertEqual(("✅ Build — 3 s", "green"), tui.end_line(tache, 103.0))
        tache.arretee = True
        self.assertEqual(
            ("⏹ Build — cancelled — 3 s", "yellow"), tui.end_line(tache, 103.0)
        )
        # Le journal d'un run se nomme au bout de la ligne, quelle que soit
        # l'issue.
        journal = Path("/nonexistent/runs/20261207-101500-chat_push.log")
        self.assertEqual(
            "⏹ Build — cancelled — 3 s — log: 20261207-101500-chat_push.log",
            tui.end_line(tache, 103.0, journal=journal)[0],
        )
        tache.arretee = False
        self.assertTrue(
            tui.end_line(tache, 103.0, "run.py: failed", journal)[0].endswith(
                "(see the Log tab) — log: 20261207-101500-chat_push.log"
            )
        )

    def test_failure_reasons(self):
        self.assertIsNone(tui.install_failure("ok"))
        self.assertIn("never uninstalls", tui.install_failure("incompatible_signature"))
        self.assertIn("failed", tui.install_failure("failed"))
        ok = ("S", ph.RunOutcome(0, "ok", [], []), None)
        echec = ("S", ph.RunOutcome(1, "failed", [], []), None)
        self.assertIsNone(tui.run_failure(ok))
        self.assertEqual("run.py: failed", tui.run_failure(echec))
        self.assertIsNone(tui.fetch_failure((True, "")))
        self.assertIsNotNone(tui.fetch_failure((False, "fatal")))

    def test_every_action_has_a_label(self):
        source = Path(tui.__file__).read_text(encoding="utf-8")
        noms = set(re.findall(r'self\._lancer\(\s*"([^"]+)"', source))
        self.assertTrue(noms)
        self.assertEqual(set(), noms - set(tui.JOB_LABELS))
        for cle in (
            list(tui.JOB_LABELS.values())
            + list(tui.BUILD_STEPS.values())
            + list(tui.CHECK_LABELS.values())
        ):
            self.assertTrue(cle in todo_i18n.TRANSLATIONS, cle)


class TestJobLine(TuiCase):
    """La ligne de suivi sur le faux banc : une action lente, son issue,
    une seule action à la fois, Échap."""

    def lente(self, fake, nom, *lignes, resultat=None):
        """Remplace l'action `nom` de `fake` par une qui écrit `lignes` au
        journal (source, ligne), puis attend que le test la libère."""
        libere = threading.Event()

        def action(*_args, **_kw):
            fake.calls.append(nom)
            for source, ligne in lignes:
                fake.log(source, ligne)
            libere.wait(10)
            return resultat

        setattr(fake, nom, action)
        return libere

    async def test_a_slow_action_shows_its_label_elapsed_and_last_line(self):
        fake = FakeBench(statut(server="stopped"))
        libere = self.lente(fake, "create", ("bench", "mobile_bench_tpl: building"))
        app = self.ouvrir(fake)
        async with app.run_test(size=TAILLE) as pilot:
            await self.attendre(app, pilot)
            self.assertIn("No task running", texte(app, "#job"))
            await pilot.press("c")
            await pilot.pause(tui.JOB_REFRESH_SECONDS + 0.2)
            ligne = texte(app, "#job")
            self.assertIn("Create the database — ", ligne)
            self.assertRegex(ligne, r"— \d+ s")
            self.assertIn("mobile_bench_tpl: building", ligne)
            self.assertIn(ligne[0], tui.SPINNER)
            fake.log("bench", "x" * 400)
            await pilot.pause(tui.JOB_REFRESH_SECONDS + 0.2)
            largeur = app.query_one("#job").size.width
            self.assertEqual(largeur, len(texte(app, "#job")))
            libere.set()
            await self.attendre(app, pilot)
            self.assertRegex(texte(app, "#job"), r"^✅ Create the database — \d+ s$")

    async def test_another_action_key_is_refused_while_one_runs(self):
        fake = FakeBench(statut(server="stopped"))
        libere = self.lente(fake, "create")
        app = self.ouvrir(fake)
        async with app.run_test(size=TAILLE) as pilot:
            await self.attendre(app, pilot)
            await pilot.press("c")
            await pilot.pause()
            await pilot.press("r", "D", "2", "b", "w")
            await pilot.pause()
            # Les touches de navigation passent.
            self.assertEqual("phone", app.query_one("#tabs").active)
            self.assertIn("A task is already running: Create the database", avis(app))
            libere.set()
            await self.attendre(app, pilot)
        self.assertEqual(["create"], fake.calls)

    async def test_a_failed_action_ends_red_with_its_reason(self):
        fake = FakeBench(statut(server="stopped"))
        fake.raises["start_all"] = mb.BenchError("no LAN address: nothing was started")
        app = self.ouvrir(fake)
        async with app.run_test(size=TAILLE) as pilot:
            await self.attendre(app, pilot)
            await pilot.press("s")
            await self.attendre(app, pilot)
            ligne = texte(app, "#job")
        self.assertTrue(ligne.startswith("❌ Start the servers — no LAN address"))
        self.assertIn("(see the Log tab)", ligne)

    async def test_the_build_shows_its_steps_then_the_refusal(self):
        fake = FakeBench()
        libere = self.lente(
            fake,
            "build_install",
            ("build", "==> [3/4] Gradle :app:assembleDebug"),
            ("build", "> Task :app:compileDebugJavaWithJavac"),
            resultat="incompatible_signature",
        )
        app = self.ouvrir(fake)
        async with app.run_test(size=TAILLE) as pilot:
            await self.attendre(app, pilot)
            await pilot.press("2", "b")
            await pilot.pause(tui.JOB_REFRESH_SECONDS + 0.2)
            ligne = texte(app, "#job")
            self.assertIn("Build and install the bench APK", ligne)
            self.assertIn(
                "step 3/4: Gradle assembleDebug :app:compileDebugJavaWithJavac", ligne
            )
            libere.set()
            await self.attendre(app, pilot)
            fin = texte(app, "#job")
            self.assertIn(
                "never uninstalls", str(app.screen.query_one("#message_text").content)
            )
        self.assertTrue(fin.startswith("❌ Build and install the bench APK — "))
        self.assertIn("never uninstalls", fin)

    async def test_the_scenario_run_counts_its_checks(self):
        fake = FakeBench()
        libere = self.lente(
            fake,
            "run",
            ("run.py", "== create_and_sync — Create and sync a task"),
            ("run.py", "  ▸ task created"),
            ("run.py", "    [OK] task created"),
            ("run.py", "  ▸ task synced"),
            resultat=ph.RunOutcome(0, "ok", [], []),
        )
        app = self.ouvrir(fake)
        async with app.run_test(size=TAILLE) as pilot:
            await self.attendre(app, pilot)
            await pilot.press("3")
            await self.attendre(app, pilot)
            cocher(app, "create_and_sync")
            await pilot.press("enter")
            await pilot.pause(tui.JOB_REFRESH_SECONDS + 0.2)
            self.assertIn(
                "create_and_sync › task synced · 1 OK · 0 FAIL", texte(app, "#job")
            )
            libere.set()
            await self.attendre(app, pilot)
            self.assertTrue(texte(app, "#job").startswith("✅ Run the scenarios"))

    async def test_checks_appear_live_then_the_summary_adds_no_row(self):
        fake = FakeBench()
        lignes = SORTIE_RUN.splitlines()
        libere = threading.Event()

        def run(scenarios, serial):
            fake.calls.append("run")
            for ligne in lignes[:4]:
                fake.log("run.py", ligne)
            libere.wait(10)
            for ligne in lignes[4:]:
                fake.log("run.py", ligne)
            return ph.RunOutcome(1, "failed", mb.parse_run_summary(SORTIE_RUN), [])

        fake.run = run
        app = self.ouvrir(fake)
        async with app.run_test(size=TAILLE) as pilot:
            await self.attendre(app, pilot)
            await pilot.press("3")
            await self.attendre(app, pilot)
            cocher(app, "create_and_sync")
            await pilot.press("enter")
            await pilot.pause(tui.JOB_REFRESH_SECONDS + 0.2)
            pendant = lignes_du_tableau(app)
            libere.set()
            await self.attendre(app, pilot)
            apres = lignes_du_tableau(app)
        self.assertEqual(2, len(pendant))
        self.assertEqual(("✅", "create_and_sync", "task created"), pendant[0][:3])
        self.assertEqual(("⏳", "create_and_sync", "task synced"), pendant[1][:3])
        self.assertRegex(pendant[1][3], r"^\d+ s$")
        self.assertEqual(
            [
                ("✅", "create_and_sync", "task created"),
                ("❌", "create_and_sync", "task synced"),
            ],
            [ligne[:3] for ligne in apres],
        )
        self.assertEqual("not on the server", apres[1][4])

    async def test_escape_cancels_the_build(self):
        fake = FakeBench()
        libere = self.lente(fake, "build_install", resultat="failed")
        fake.cancel = lambda _j: (fake.calls.append("cancel"), libere.set(), True)[-1]
        app = self.ouvrir(fake)
        async with app.run_test(size=TAILLE) as pilot:
            await self.attendre(app, pilot)
            await pilot.press("2", "b")
            await pilot.pause()
            await pilot.press("escape")
            await self.attendre(app, pilot)
            ligne = texte(app, "#job")
            # Une compilation annulée n'ouvre ni refus ni avis d'échec.
            self.assertIs(app.screen, app.screen_stack[0])
        self.assertEqual(["build_install", "cancel"], fake.calls)
        self.assertRegex(ligne, r"^⏹ Build and install the bench APK — cancelled — ")

    async def test_escape_retries_until_the_process_has_started(self):
        fake = FakeBench()
        libere = self.lente(fake, "build_install", resultat="failed")
        reponses = [False, False, True]

        def cancel(_jeton):
            fake.calls.append("cancel")
            if reponses[0]:
                libere.set()
            return reponses.pop(0)

        fake.cancel = cancel
        app = self.ouvrir(fake)
        async with app.run_test(size=TAILLE) as pilot:
            await self.attendre(app, pilot)
            await pilot.press("2", "b")
            await pilot.pause()
            await pilot.press("escape")
            await self.attendre(app, pilot)
        self.assertEqual(["build_install"] + ["cancel"] * 3, fake.calls)

    async def test_cancel_carries_the_token_of_its_task(self):
        """Échap n'annule que par le jeton du bloc qui entoure la tâche :
        un jeton par tâche, jamais celui d'une autre."""
        fake = FakeBench()
        libere = self.lente(fake, "build_install", resultat="failed")

        def cancel(jeton):
            fake.jetons_annules.append(jeton)
            libere.set()
            return True

        fake.cancel = cancel
        app = self.ouvrir(fake)
        async with app.run_test(size=TAILLE) as pilot:
            await self.attendre(app, pilot)
            await pilot.press("2", "b")
            await pilot.pause()
            await pilot.press("escape")
            await self.attendre(app, pilot)
            await pilot.press("b")
            await self.attendre(app, pilot)
        self.assertEqual(2, len(fake.jetons))
        self.assertIsNot(fake.jetons[0], fake.jetons[1])
        self.assertEqual([fake.jetons[0]], fake.jetons_annules)

    async def test_an_unconfirmed_cancel_ends_on_the_real_outcome(self):
        """Une annulation que le banc ne confirme pas (rien à arrêter :
        l'action finissait) laisse l'issue réelle et sa suite."""
        fake = FakeBench()
        libere = self.lente(fake, "build_install", resultat="ok")

        def cancel(_jeton):
            fake.calls.append("cancel")
            libere.set()
            return False

        fake.cancel = cancel
        app = self.ouvrir(fake)
        async with app.run_test(size=TAILLE) as pilot:
            await self.attendre(app, pilot)
            await pilot.press("2", "b")
            await pilot.pause()
            await pilot.press("escape")
            await self.attendre(app, pilot)
            ligne = texte(app, "#job")
            self.assertIn("Bench APK installed.", avis(app))
        self.assertRegex(ligne, r"^✅ Build and install the bench APK — ")

    async def test_cancelled_before_it_started_ends_stopped(self):
        """BenchError CANCELLED confirme l'annulation : rien n'est parti."""
        fake = FakeBench()
        libere = threading.Event()

        def build_install(serial, bench=True):
            fake.calls.append("build_install")
            libere.wait(10)
            raise mb.BenchError(ctl.CANCELLED)

        def cancel(_jeton):
            fake.calls.append("cancel")
            libere.set()
            return False

        fake.build_install = build_install
        fake.cancel = cancel
        app = self.ouvrir(fake)
        async with app.run_test(size=TAILLE) as pilot:
            await self.attendre(app, pilot)
            await pilot.press("2", "b")
            await pilot.pause()
            await pilot.press("escape")
            await self.attendre(app, pilot)
            ligne = texte(app, "#job")
        self.assertRegex(ligne, r"^⏹ Build and install the bench APK — cancelled — ")

    async def test_escape_does_not_cancel_a_database_action(self):
        fake = FakeBench(statut(server="stopped"))
        libere = self.lente(fake, "create")
        app = self.ouvrir(fake)
        async with app.run_test(size=TAILLE) as pilot:
            await self.attendre(app, pilot)
            await pilot.press("c")
            await pilot.pause()
            await pilot.press("escape")
            await pilot.pause()
            self.assertIn(
                "Create the database cannot be cancelled: it runs to its end.",
                avis(app),
            )
            libere.set()
            await self.attendre(app, pilot)
            self.assertTrue(texte(app, "#job").startswith("✅"))
        self.assertEqual(["create"], fake.calls)

    async def test_quit_can_cancel_the_build_first(self):
        fake = FakeBench(statut(server="stopped"))
        libere = self.lente(fake, "build_install", resultat="failed")
        fake.cancel = lambda _j: (fake.calls.append("cancel"), libere.set(), True)[-1]
        app = self.ouvrir(fake, confirm_quit=True)
        async with app.run_test(size=TAILLE) as pilot:
            await self.attendre(app, pilot)
            await pilot.press("2", "b")
            await pilot.pause()
            await pilot.press("q")
            await pilot.pause()
            await pilot.click("#cancel")
            await self.attendre(app, pilot)
        self.assertEqual(["build_install", "cancel"], fake.calls)
        self.assertEqual(0, app.return_code)


def lignes_du_tableau(app, selecteur="#results"):
    table = app.query_one(selecteur)
    return [tuple(str(c) for c in table.get_row_at(i)) for i in range(table.row_count)]


def cocher(app, *noms):
    liste = app.query_one("#scenarios")
    for nom in noms:
        liste.select(nom)


class TestPhonePanel(TuiCase):
    async def test_phone_keys_call_the_bench(self):
        fake = FakeBench()
        app = self.ouvrir(fake)
        async with app.run_test(size=TAILLE) as pilot:
            await self.attendre(app, pilot)
            await pilot.press("2", "w")
            await self.attendre(app, pilot)
            await pilot.press("x")
            await self.attendre(app, pilot)
            await pilot.press("p")
            await self.attendre(app, pilot)
            app.screen.query_one("#pair_address").value = "192.0.2.30:37000"
            await pilot.press("enter")
            self.assertEqual("pair_code", app.focused.id)
            app.screen.query_one("#pair_code").value = "123456"
            await pilot.press("enter")
            await self.attendre(app, pilot)
            self.assertIn(TELEPHONE, texte(app, "#phone_info"))
        self.assertEqual(["wifi_auto", "disconnect", "pair"], fake.calls)
        self.assertEqual(("192.0.2.30:37000", "123456"), fake.pairing)

    async def test_phone_keys_do_nothing_on_the_server_tab(self):
        fake = FakeBench()
        app = self.ouvrir(fake)
        async with app.run_test(size=TAILLE) as pilot:
            await self.attendre(app, pilot)
            await pilot.press("1", "w", "x", "b", "a", "n", "i")
            await self.attendre(app, pilot)
        self.assertEqual([], fake.calls)

    async def test_incompatible_signature_shows_the_refusal(self):
        fake = FakeBench()
        fake.install_issue = "incompatible_signature"
        app = self.ouvrir(fake)
        async with app.run_test(size=TAILLE) as pilot:
            await self.attendre(app, pilot)
            await pilot.press("2", "b")
            await self.attendre(app, pilot)
            message = str(app.screen.query_one("#message_text").content)
        self.assertIn("never uninstalls", message)
        self.assertEqual(["build_install"], fake.calls)
        self.assertEqual([TELEPHONE], fake.targets)

    async def test_shift_b_installs_the_normal_build(self):
        fake = FakeBench()
        fake.avd_list = [("ERPLibre_api34", "ready", EMULATEUR)]
        app = self.ouvrir(fake)
        async with app.run_test(size=TAILLE) as pilot:
            await self.attendre(app, pilot)
            await pilot.press("2", "B")
            await self.attendre(app, pilot)
            await pilot.press("b")
            await self.attendre(app, pilot)
            await pilot.press("4", "B")
            await self.attendre(app, pilot)
        self.assertEqual(["build_install"] * 3, fake.calls)
        self.assertEqual([False, True, False], fake.builds)
        self.assertEqual([TELEPHONE, TELEPHONE, EMULATEUR], fake.targets)

    async def test_a_is_disabled_until_bench_setup_exists(self):
        fake = FakeBench()
        fake.setup_ok = False
        app = self.ouvrir(fake)
        async with app.run_test(size=TAILLE) as pilot:
            await self.attendre(app, pilot)
            await pilot.press("2", "a")
            await self.attendre(app, pilot)
            self.assertEqual([], fake.calls)
            self.assertIn(
                "bench_setup is not in the tests checkout yet",
                texte(app, "#phone_info"),
            )
            fake.setup_ok = True
            app.refresh_status()
            await self.attendre(app, pilot)
            await pilot.press("a")
            await self.attendre(app, pilot)
        self.assertEqual(["run_bench_setup"], fake.calls)

    async def test_prerequisites_are_listed_before_they_run(self):
        fake = FakeBench()
        app = self.ouvrir(fake)
        async with app.run_test(size=TAILLE) as pilot:
            await self.attendre(app, pilot)
            await pilot.press("2", "n")
            await self.attendre(app, pilot)
            self.assertEqual(["push_prerequisites"], fake.calls)
            liste = str(app.screen.query_one("#confirm_text").content)
            self.assertIn(f"adb -s {TELEPHONE} shell dumpsys deviceidle", liste)
            await pilot.press("enter")
            await self.attendre(app, pilot)
        self.assertEqual(["push_prerequisites", "apply_prerequisites"], fake.calls)

    async def test_prerequisites_can_be_cancelled(self):
        fake = FakeBench()
        app = self.ouvrir(fake)
        async with app.run_test(size=TAILLE) as pilot:
            await self.attendre(app, pilot)
            await pilot.press("2", "n")
            await self.attendre(app, pilot)
            await pilot.press("escape")
            await self.attendre(app, pilot)
        self.assertEqual(["push_prerequisites"], fake.calls)

    async def test_i_shows_the_ca_steps(self):
        fake = FakeBench()
        app = self.ouvrir(fake)
        async with app.run_test(size=TAILLE) as pilot:
            await self.attendre(app, pilot)
            await pilot.press("2", "i")
            await self.attendre(app, pilot)
            etapes = str(app.screen.query_one("#message_text").content)
        self.assertEqual(["install_ca"], fake.calls)
        self.assertIn("Install a certificate", etapes)
        self.assertIn("User credentials", etapes)

    async def test_tls_error_in_bench_setup_opens_the_ca_steps(self):
        fake = FakeBench()
        fake.outcome = ph.RunOutcome(1, "failed", [], [])
        original = fake.run_bench_setup

        def setup(serial):
            fake.statut = statut(ca="not installed")
            return original(serial)

        fake.run_bench_setup = setup
        app = self.ouvrir(fake)
        async with app.run_test(size=TAILLE) as pilot:
            await self.attendre(app, pilot)
            await pilot.press("2", "a")
            await self.attendre(app, pilot)
            await self.attendre(app, pilot)
            etapes = str(app.screen.query_one("#message_text").content)
        self.assertIn("Install a certificate", etapes)
        self.assertEqual(["run_bench_setup", "reachability", "install_ca"], fake.calls)

    async def test_reconnect_tick_runs_on_the_interval(self):
        fake = FakeBench()
        app = self.ouvrir(fake, tick_seconds=0.05)
        async with app.run_test(size=TAILLE) as pilot:
            await pilot.pause(0.5)
        self.assertGreaterEqual(fake.ticks, 3)

    async def test_no_reconnect_tick_while_an_action_runs(self):
        fake = FakeBench(statut(server="stopped"))
        libere = threading.Event()
        fake.create = lambda: (fake.calls.append("create"), libere.wait(10))
        app = self.ouvrir(fake, tick_seconds=0.05)
        async with app.run_test(size=TAILLE) as pilot:
            await pilot.pause(0.1)
            await pilot.press("c")
            await pilot.pause(0.1)
            avant = fake.ticks
            await pilot.pause(0.3)
            pendant = fake.ticks
            libere.set()
            await pilot.pause(0.3)
            apres = fake.ticks
        self.assertEqual(avant, pendant)
        self.assertGreater(apres, pendant)


class TestHeaderInTheApp(TuiCase):
    async def test_the_header_names_the_phone_adb_lists(self):
        """Le téléphone branché en USB, que `state.json` ne retient pas,
        se nomme dans l'en-tête ; la cible choisie au panneau Tests le
        change."""
        fake = FakeBench(statut(phone="", phone_state=""))
        fake.appareils = [
            mobile_adb.Appareil(USB, "device", "usb", model="Pixel_7"),
            mobile_adb.Appareil(TELEPHONE, "device", "wifi", model="Model_Z"),
        ]
        app = self.ouvrir(fake)
        async with app.run_test(size=TAILLE) as pilot:
            await self.attendre(app, pilot)
            self.assertEqual(USB, app.target_serial())
            self.assertIn("Phone ● Pixel_7 (USB)", texte(app, "#header"))
            app.query_one("#target").value = TELEPHONE
            await self.attendre(app, pilot)
            self.assertIn(f"Phone ● Model_Z (Wi-Fi {TELEPHONE})", texte(app, "#header"))


class TestTestsPanel(TuiCase):
    async def test_low_webview_target_cannot_run(self):
        fake = FakeBench()
        fake.webviews[TELEPHONE] = ("74.0.3729.185", ph.WEBVIEW_TOO_OLD)
        app = self.ouvrir(fake)
        async with app.run_test(size=TAILLE) as pilot:
            await self.attendre(app, pilot)
            await pilot.press("3")
            await self.attendre(app, pilot)
            cocher(app, "create_and_sync")
            self.assertIn("WebView 74.0.3729.185", texte(app, "#tests_info"))
            await pilot.press("enter")
            await self.attendre(app, pilot)
        self.assertNotIn("run", fake.calls)

    async def test_enter_runs_the_ticked_scenarios_on_the_target(self):
        fake = FakeBench()
        app = self.ouvrir(fake)
        async with app.run_test(size=TAILLE) as pilot:
            await self.attendre(app, pilot)
            await pilot.press("3")
            await self.attendre(app, pilot)
            cocher(app, "create_and_sync", "sync_stars")
            await pilot.press("enter")
            await self.attendre(app, pilot)
        self.assertEqual(["run"], fake.calls)
        self.assertEqual([TELEPHONE], fake.targets)
        self.assertEqual(["create_and_sync", "sync_stars"], fake.scenarios)

    async def test_enter_in_the_target_select_picks_and_does_not_run(self):
        fake = FakeBench()
        fake.avd_list = [("ERPLibre_api34", "ready", EMULATEUR)]
        app = self.ouvrir(fake)
        async with app.run_test(size=TAILLE) as pilot:
            await self.attendre(app, pilot)
            await pilot.press("3")
            await self.attendre(app, pilot)
            cocher(app, "create_and_sync")
            avant = app.target_serial()
            app.query_one("#target").focus()
            await pilot.pause()
            await pilot.press("enter")
            await pilot.pause()
            self.assertTrue(app.query_one("#target").expanded)
            await pilot.press("down", "enter")
            await self.attendre(app, pilot)
            apres = app.target_serial()
        self.assertNotIn("run", fake.calls)
        self.assertNotEqual(avant, apres)
        self.assertIn(apres, (TELEPHONE, EMULATEUR))

    async def test_chat_push_disabled_without_ntfy(self):
        fake = FakeBench(statut(server="degraded", degraded=["ntfy"]))
        app = self.ouvrir(fake)
        async with app.run_test(size=TAILLE) as pilot:
            await self.attendre(app, pilot)
            liste = app.query_one("#scenarios")
            option = liste.get_option("chat_push")
            self.assertTrue(option.disabled)
            self.assertIn("ntfy is not running", str(option.prompt))
            self.assertFalse(liste.get_option("create_and_sync").disabled)
            fake.statut = statut()
            fake.link = None
            app.refresh_status()
            await self.attendre(app, pilot)
            option = liste.get_option("chat_push")
            self.assertTrue(option.disabled)
            self.assertIn("no ntfy setup link", str(option.prompt))
            fake.link = "erplibre-ntfy:setup?v=1"
            app.refresh_status()
            await self.attendre(app, pilot)
            self.assertFalse(liste.get_option("chat_push").disabled)

    async def test_results_table_from_a_canned_summary(self):
        fake = FakeBench()
        fake.outcome = ph.RunOutcome(1, "failed", mb.parse_run_summary(SUMMARY), [])
        app = self.ouvrir(fake)
        async with app.run_test(size=TAILLE) as pilot:
            await self.attendre(app, pilot)
            await pilot.press("3")
            await self.attendre(app, pilot)
            cocher(app, "create_and_sync")
            await pilot.press("enter")
            await self.attendre(app, pilot)
            lignes = lignes_du_tableau(app)
            info = texte(app, "#run_info")
        self.assertEqual(
            [
                ("✅", "create_and_sync", "task created", "", ""),
                ("❌", "chat_push", "notification shown", "", ""),
                ("⏭", "bench_setup", "ntfy link", "", ""),
            ],
            lignes,
        )
        # Un run en échec montre ce que l'appareil joint.
        self.assertIn("18443 ✗", info)

    async def test_timeout_row_is_shown(self):
        fake = FakeBench()
        fake.outcome = ph.RunOutcome(None, "timeout", [], [])
        app = self.ouvrir(fake)
        async with app.run_test(size=TAILLE) as pilot:
            await self.attendre(app, pilot)
            await pilot.press("3")
            await self.attendre(app, pilot)
            cocher(app, "migration_history")
            await pilot.press("enter")
            await self.attendre(app, pilot)
            lignes = lignes_du_tableau(app)
        self.assertEqual(("❌", "run.py", "—", "", "timeout"), lignes[-1])

    async def test_the_run_log_is_named_and_g_opens_it(self):
        dossier = tempfile.TemporaryDirectory()
        self.addCleanup(dossier.cleanup)
        journal = Path(dossier.name) / "20261207-101500-create_and_sync.log"
        journal.write_text(
            "$ python run.py create_and_sync\n== bench summary\n", encoding="utf-8"
        )
        fake = FakeBench()
        fake.run_log = journal
        app = self.ouvrir(fake)
        async with app.run_test(size=TAILLE) as pilot:
            await self.attendre(app, pilot)
            await pilot.press("3")
            await self.attendre(app, pilot)
            self.assertNotIn(str(journal), texte(app, "#tests_info"))
            await pilot.press("g")
            await pilot.pause()
            self.assertIs(app.screen, app.screen_stack[0])
            cocher(app, "create_and_sync")
            await pilot.press("enter")
            await self.attendre(app, pilot)
            self.assertIn(str(journal), texte(app, "#tests_info"))
            self.assertTrue(texte(app, "#job").endswith(f"log: {journal.name}"))
            await pilot.press("g")
            await pilot.pause()
            await pilot.pause()
            vue = app.screen.query_one("#run_log_view")
            lignes = ["".join(seg.text for seg in ligne) for ligne in vue.lines]
            self.assertIn("== bench summary", [ligne.rstrip() for ligne in lignes])
            self.assertIn(
                str(journal), str(app.screen.query_one("#run_log_path").content)
            )
            await pilot.press("escape")
            await pilot.pause()
            self.assertIs(app.screen, app.screen_stack[0])

    async def test_the_newest_run_log_survives_a_restart(self):
        dossier = tempfile.TemporaryDirectory()
        self.addCleanup(dossier.cleanup)
        runs = Path(dossier.name)
        ancien = runs / "20261206-090000-chat_push.log"
        recent = runs / "20261207-101500-create_and_sync.log"
        for temps, chemin in ((100, ancien), (200, recent)):
            chemin.write_text(f"$ python run.py {chemin.stem}\n", encoding="utf-8")
            os.utime(chemin, (temps, temps))
        # Plus récents, mais pas des journaux : ils ne comptent pas.
        (runs / "notes.txt").write_text("")
        (runs / "zz.log").mkdir()
        fake = FakeBench()
        fake.runs = runs
        app = self.ouvrir(fake)
        async with app.run_test(size=TAILLE) as pilot:
            await self.attendre(app, pilot)
            await pilot.press("3")
            await self.attendre(app, pilot)
            self.assertIn(str(recent), texte(app, "#tests_info"))
            await pilot.press("g")
            await pilot.pause()
            await pilot.pause()
            self.assertIn(
                str(recent), str(app.screen.query_one("#run_log_path").content)
            )
            await pilot.press("escape")
            await pilot.pause()
            # Un journal écrit depuis (un autre écran du banc) se lit au
            # retour sur le panneau Tests.
            nouveau = runs / "20261207-111500-chat_push.log"
            nouveau.write_text("", encoding="utf-8")
            os.utime(nouveau, (300, 300))
            await pilot.press("1")
            await pilot.press("3")
            await self.attendre(app, pilot)
            self.assertIn(str(nouveau), texte(app, "#tests_info"))

    async def test_g_stays_off_without_any_run_log(self):
        dossier = tempfile.TemporaryDirectory()
        self.addCleanup(dossier.cleanup)
        (Path(dossier.name) / "notes.txt").write_text("")
        fake = FakeBench()
        fake.runs = Path(dossier.name)
        app = self.ouvrir(fake)
        async with app.run_test(size=TAILLE) as pilot:
            await self.attendre(app, pilot)
            await pilot.press("3")
            await self.attendre(app, pilot)
            self.assertIsNone(app.dernier_journal)
            self.assertIsNone(app.check_action("open_run_log", ()))
            self.assertNotIn("Last run log", texte(app, "#tests_info"))

    async def test_failure_screenshots_are_listed(self):
        fake = FakeBench()
        fake.outcome = ph.RunOutcome(
            1, "failed", [], [Path("/nonexistent/out/chat_push_1.png")]
        )
        app = self.ouvrir(fake)
        async with app.run_test(size=TAILLE) as pilot:
            await self.attendre(app, pilot)
            await pilot.press("3")
            await self.attendre(app, pilot)
            cocher(app, "chat_push")
            await pilot.press("enter")
            await self.attendre(app, pilot)
            captures = app.query_one("#shots")
            self.assertTrue(captures.display)
            self.assertEqual(1, captures.option_count)


class TestEmulatorsPanel(TuiCase):
    async def test_emulator_tab_disabled_without_kvm(self):
        fake = FakeBench()
        fake.kvm = ph.KVM_MISSING
        fake.avd_list = [("ERPLibre_api34", "stopped", None)]
        app = self.ouvrir(fake)
        async with app.run_test(size=TAILLE) as pilot:
            await self.attendre(app, pilot)
            await pilot.press("4", "e")
            await self.attendre(app, pilot)
            self.assertIn("No /dev/kvm", texte(app, "#emulators_info"))
        self.assertEqual([], fake.calls)

    async def test_e_starts_and_q_stops_the_selected_emulator(self):
        fake = FakeBench()
        fake.avd_list = [
            ("ERPLibre_api34", "ready", EMULATEUR),
            ("ERPLibre_api24", "stopped", None),
        ]
        app = self.ouvrir(fake)
        async with app.run_test(size=TAILLE) as pilot:
            await self.attendre(app, pilot)
            await pilot.press("4", "q")
            await self.attendre(app, pilot)
            self.assertIsNone(app.return_code)
            app.query_one("#avds").move_cursor(row=1)
            await pilot.press("e")
            await self.attendre(app, pilot)
        self.assertEqual(["stop_emulator", "start_avd"], fake.calls)
        self.assertEqual([EMULATEUR, "ERPLibre_api24"], fake.targets)

    async def test_a_ready_emulator_is_a_test_target(self):
        fake = FakeBench()
        fake.appareils = []
        fake.avd_list = [("ERPLibre_api34", "ready", EMULATEUR)]
        app = self.ouvrir(fake)
        async with app.run_test(size=TAILLE) as pilot:
            await self.attendre(app, pilot)
            self.assertEqual(EMULATEUR, app.target_serial())
            await pilot.press("4", "b")
            await self.attendre(app, pilot)
        self.assertEqual([EMULATEUR], fake.targets)


# ─── La façade ────────────────────────────────────────────────────────────

IP_ADDR = (
    "1: lo    inet 127.0.0.1/8 scope host lo\\       valid_lft forever\n"
    "2: wlan0    inet {ip}/24 brd 192.0.2.255 scope global wlan0\\"
    "       valid_lft 3600sec\n"
)
IP_LO = "1: lo    inet 127.0.0.1/8 scope host lo\\       valid_lft forever\n"


class FakeRun:
    """Un `run` à la signature de subprocess.run : il note chaque argv et
    répond par `answer(argv, kw)` -> (code, stdout), ou (0, "")."""

    def __init__(self, answer=None):
        self.argvs = []
        self.answer = answer or (lambda argv, kw: None)

    def __call__(self, argv, **kw):
        self.argvs.append([str(a) for a in argv])
        code, sortie = self.answer(list(argv), kw) or (0, "")
        return subprocess.CompletedProcess(argv, code, sortie, "boom" if code else "")


def reseau(ip=LAN, db=False):
    """Un poste dont l'adresse LAN est `ip` (None : la boucle locale
    seule) ; psql dit la base `db` présente ; git échoue."""

    def answer(argv, kw):
        if argv[:2] == ["ip", "-4"] and "addr" in argv:
            return 0, IP_ADDR.format(ip=ip) if ip else IP_LO
        if argv[:2] == ["ip", "-4"] and "route" in argv:
            return (0, f"192.0.2.1 dev wlan0 src {ip} uid 1000\n") if ip else (2, "")
        if argv[0] == "psql":
            return 0, "1" if db else ""
        if argv[0] == "git":
            return 128, ""
        return None

    return FakeRun(answer)


class BenchCase(unittest.TestCase):
    """Un dossier temporaire tenu pour la racine du dépôt, un journal en
    liste et un `popen` qui refuse tout lancement."""

    def setUp(self):
        dossier = tempfile.TemporaryDirectory()
        self.addCleanup(dossier.cleanup)
        self.racine = Path(dossier.name)
        self.p = mb.paths(self.racine)
        self.journal = []
        self.popen = mock.Mock(side_effect=AssertionError("nothing may start"))

    def bench(self, run):
        return ctl.Bench(
            self.racine,
            run=run,
            popen=self.popen,
            log=lambda source, ligne: self.journal.append((source, ligne)),
        )

    def patch(self, nom, **kw):
        remplace = mock.patch.object(srv, nom, **kw)
        self.addCleanup(remplace.stop)
        return remplace.start()

    def state(self, **valeurs):
        etat = mb.default_state()
        etat.update(valeurs)
        mb.save_state(self.p, etat)


class TestBench(BenchCase):
    def test_status_survives_a_corrupt_state_file(self):
        mb.ensure_private(self.p)
        self.p.state.write_text("{ truncated", encoding="utf-8")
        s = self.bench(reseau()).status()
        self.assertIsInstance(s, mb.BenchStatus)
        self.assertTrue(any(str(self.p.state) in pb for pb in s.problems))
        self.assertEqual("{ truncated", self.p.state.read_text(encoding="utf-8"))

    def test_status_without_postgresql_is_an_error(self):
        def answer(argv, kw):
            return (2, "") if argv[0] == "psql" else reseau().answer(argv, kw)

        s = self.bench(FakeRun(answer)).status()
        self.assertEqual("error", s.server)
        self.assertTrue(any("psql" in pb for pb in s.problems))

    def test_status_sees_a_lan_change(self):
        self.state(lan_ip=LAN)
        s = self.bench(reseau(ip="192.0.2.20")).status()
        self.assertEqual(("192.0.2.20", True), (s.lan_ip, s.lan_changed))
        self.assertEqual("no db", s.server)
        self.assertEqual(f"https://{LAN}:{mb.PORTS['https']}", s.urls["https"])

    def test_status_without_lan_address(self):
        s = self.bench(reseau(ip=None)).status()
        self.assertIsNone(s.lan_ip)
        self.assertFalse(s.lan_changed)

    def test_status_names_the_services_down(self):
        self.state(lan_ip=LAN)
        self.patch("template_state", return_value="ok")
        self.patch("copy_state", return_value="ok")
        self.patch(
            "adopt",
            side_effect=lambda nom, *a, **kw: None if nom == "ntfy" else 1234,
        )
        s = self.bench(reseau()).status()
        self.assertEqual(("degraded", ["ntfy"]), (s.server, s.degraded))

    def test_start_all_without_lan_starts_nothing(self):
        demarrages = [
            self.patch(nom)
            for nom in ("start_odoo", "start_proxies", "start_ntfy", "issue_cert")
        ]
        bench = self.bench(reseau(ip=None))
        with self.assertRaisesRegex(mb.BenchError, "no LAN address"):
            bench.start_all()
        for demarrage in demarrages:
            demarrage.assert_not_called()
        self.popen.assert_not_called()
        self.assertIn("no LAN address", bench.last_error)

    def preparer_creation(self, template="ok", copie="missing"):
        mb.write_env(self.p, self.p.env, mb.new_secrets())
        self.addCleanup(mock.patch.stopall)
        mock.patch.object(mb, "odoo_venv_python", return_value=Path("python")).start()
        self.patch("write_odoo_conf")
        self.patch(
            "export_module",
            return_value=mb.ModuleSource(sha=SHA, subject="s", version="18.0.1.6.0"),
        )
        self.patch("odoo_sha", return_value="f" * 40)
        self.patch("template_state", return_value=template)
        self.patch("copy_state", return_value=copie)
        ordre = mock.Mock()
        for nom in ("drop", "copy_template", "build_template", "stop_odoo"):
            ordre.attach_mock(self.patch(nom), nom)
        return ordre

    def test_create_drops_a_partial_copy_before_copying(self):
        ordre = self.preparer_creation(copie="partial")
        self.bench(reseau(db=True)).create()
        noms = [c[0] for c in ordre.mock_calls]
        self.assertEqual(["drop", "copy_template"], noms)
        self.assertEqual(mb.DB, ordre.mock_calls[0].args[1])
        etat, _pb = mb.load_state(self.p.state)
        self.assertEqual(SHA, etat["module"]["sha"])

    def test_create_builds_a_stale_template(self):
        ordre = self.preparer_creation(template="stale")
        self.bench(reseau()).create()
        noms = [c[0] for c in ordre.mock_calls]
        self.assertEqual(["build_template", "copy_template"], noms)
        cle = ordre.mock_calls[0].args[4]
        self.assertEqual(mb.template_key(SHA, "f" * 40, srv.POST_INSTALL), cle)

    def test_reset_keeps_the_database_when_the_template_build_fails(self):
        ordre = self.preparer_creation(template="stale", copie="ok")
        ordre.build_template.side_effect = mb.BenchError("module install failed")
        with self.assertRaises(mb.BenchError):
            self.bench(reseau(db=True)).reset()
        self.assertEqual(["build_template"], [c[0] for c in ordre.mock_calls])

    def test_corrupt_bench_env_is_never_rewritten(self):
        self.preparer_creation()
        self.p.env.write_text("not a key value line\n", encoding="utf-8")
        with self.assertRaisesRegex(mb.BenchError, "bench.env"):
            self.bench(reseau()).create()
        self.assertEqual(
            "not a key value line\n", self.p.env.read_text(encoding="utf-8")
        )

    def test_commands_are_logged_and_secrets_masked(self):
        mb.write_env(self.p, self.p.env, {"BENCH_PHONE_PASSWORD": "invented-secret-1"})

        def answer(argv, kw):
            return 0, "remote said invented-secret-1\n"

        bench = self.bench(FakeRun(answer))
        ok, _sortie = bench.fetch_module()
        self.assertTrue(ok)
        lignes = [ligne for source, ligne in self.journal if source == "bench"]
        repo = self.racine / mb.ADDONS_REPO
        self.assertIn(f"$ git -C {repo} fetch {mb.REMOTE} {mb.BRANCH}", lignes)
        self.assertIn("remote said ***", lignes)
        self.assertNotIn("invented-secret-1", "\n".join(lignes))

    def test_status_probes_are_not_logged(self):
        self.bench(reseau()).status()
        self.assertEqual([], self.journal)

    def test_drop_all_drops_both_databases(self):
        self.patch("stop_odoo")
        suppression = self.patch("drop")
        bench = self.bench(reseau())
        bench.drop()
        self.assertEqual([mb.DB], [c.args[1] for c in suppression.call_args_list])
        suppression.reset_mock()
        bench.drop(all_=True)
        self.assertEqual(
            [mb.DB, mb.TEMPLATE], [c.args[1] for c in suppression.call_args_list]
        )

    def test_follow_lan_change_reissues_and_restarts(self):
        self.state(lan_ip=LAN)
        mb.ensure_private(self.p)
        emission = self.patch("issue_cert")
        self.patch("adopt", return_value=4321)
        self.patch("stop_proxies")
        self.patch("stop_ntfy")
        arret_stun = self.patch("stop_stun")
        mandataires = self.patch("start_proxies")
        ntfy = self.patch("start_ntfy")
        stun = self.patch("start_stun")
        self.patch("ensure_access")
        self.patch("copy_state", return_value="ok")
        url = self.patch("set_base_url")
        ice = self.patch("set_stun")
        nouvelle = "192.0.2.20"
        self.bench(reseau(ip=nouvelle)).follow_lan_change()
        self.assertEqual(nouvelle, emission.call_args.args[1])
        self.assertEqual(nouvelle, mandataires.call_args.args[1])
        self.assertEqual(nouvelle, ntfy.call_args.args[1])
        arret_stun.assert_called_once()
        self.assertEqual(nouvelle, stun.call_args.args[1])
        self.assertEqual(
            f"https://{nouvelle}:{mb.PORTS['https']}", url.call_args.args[0]
        )
        self.assertEqual(f"{nouvelle}:{mb.PORTS['stun']}", ice.call_args.args[0])
        etat, _pb = mb.load_state(self.p.state)
        self.assertEqual(nouvelle, etat["lan_ip"])

    def test_set_scheme_on_a_running_odoo_signals_its_cache(self):
        self.state(lan_ip=LAN)
        self.patch("adopt", return_value=4321)
        self.patch("template_state", return_value="ok")
        self.patch("copy_state", return_value="ok")
        entrees = []

        def answer(argv, kw):
            if argv[0] == "psql":
                entrees.append((argv, kw["input"]))
            return reseau().answer(argv, kw)

        bench = self.bench(FakeRun(answer))
        self.assertEqual("running", bench.status().server)
        entrees.clear()
        bench.set_scheme("http")
        self.assertIsNone(bench.last_error)
        ecritures = [e for e in entrees if "web.base.url" in e[1]]
        self.assertEqual(1, len(ecritures))
        argv, sql = ecritures[0]
        self.assertIn(f"url=http://{LAN}:{mb.PORTS['http']}", argv)
        self.assertIn("nextval(", sql)
        self.assertIn("'base_cache_signaling_default'", sql)

    def test_start_all_sets_the_base_url_before_odoo_starts(self):
        self.state(scheme="http")
        mb.write_env(self.p, self.p.env, mb.new_secrets())
        self.addCleanup(mock.patch.stopall)
        mock.patch.object(mb, "odoo_venv_python", return_value=Path("python")).start()
        self.patch("copy_state", return_value="ok")
        self.patch("issue_cert")
        self.patch("start_proxies")
        self.patch("ensure_access")
        ordre = mock.Mock()
        for nom in (
            "set_base_url",
            "set_stun",
            "start_odoo",
            "start_ntfy",
            "start_stun",
            "start_callpeer",
        ):
            ordre.attach_mock(self.patch(nom), nom)
        self.bench(reseau()).start_all()
        self.assertEqual(
            [
                "set_base_url",
                "set_stun",
                "start_odoo",
                "start_ntfy",
                "start_stun",
                "start_callpeer",
            ],
            [c[0] for c in ordre.mock_calls],
        )
        secrets, _pb = mb.load_env(self.p.env)
        self.assertEqual(secrets, ordre.start_callpeer.call_args.args[1])
        self.assertEqual(f"{LAN}:{mb.PORTS['stun']}", ordre.set_stun.call_args.args[0])
        self.assertEqual(LAN, ordre.start_stun.call_args.args[1])
        self.assertEqual(
            f"http://{LAN}:{mb.PORTS['http']}", ordre.set_base_url.call_args.args[0]
        )

    def test_start_all_without_stun_leaves_the_bench_degraded(self):
        mb.write_env(self.p, self.p.env, mb.new_secrets())
        self.addCleanup(mock.patch.stopall)
        mock.patch.object(mb, "odoo_venv_python", return_value=Path("python")).start()
        self.patch("copy_state", return_value="ok")
        for nom in ("issue_cert", "set_base_url", "set_stun", "start_odoo"):
            self.patch(nom)
        mandataires = self.patch("start_proxies")
        self.patch("start_ntfy")
        self.patch("ensure_access")
        self.patch("start_stun", side_effect=mb.BenchError("UDP port 3478 is busy"))
        self.patch("start_callpeer")
        bench = self.bench(reseau())
        with self.assertRaisesRegex(mb.BenchError, "STUN is not running: UDP port"):
            bench.start_all()
        mandataires.assert_called_once()
        self.assertNotIn("ntfy", bench.last_error)

    def test_start_all_without_the_web_peer_leaves_the_bench_degraded(self):
        mb.write_env(self.p, self.p.env, mb.new_secrets())
        self.addCleanup(mock.patch.stopall)
        mock.patch.object(mb, "odoo_venv_python", return_value=Path("python")).start()
        self.patch("copy_state", return_value="ok")
        for nom in (
            "issue_cert",
            "set_base_url",
            "set_stun",
            "start_odoo",
            "start_proxies",
            "start_ntfy",
            "ensure_access",
            "start_stun",
        ):
            self.patch(nom)
        self.patch(
            "start_callpeer", side_effect=mb.BenchError("chromium is not in PATH")
        )
        bench = self.bench(reseau())
        with self.assertRaisesRegex(mb.BenchError, "web peer is not running: chromium"):
            bench.start_all()
        self.assertNotIn("STUN", bench.last_error)

    def test_stop_all_stops_the_web_peer_and_stun_first(self):
        ordre = mock.Mock()
        noms = ("stop_callpeer", "stop_stun", "stop_ntfy", "stop_proxies", "stop_odoo")
        for nom in noms:
            ordre.attach_mock(self.patch(nom), nom)
        self.bench(reseau()).stop_all()
        self.assertEqual(list(noms), [c[0] for c in ordre.mock_calls])

    def test_poll_logs_tails_new_lines(self):
        self.p.log.mkdir(parents=True)
        journal_odoo = self.p.log / "odoo.log"
        journal_odoo.write_text("a\nb\n", encoding="utf-8")
        bench = self.bench(reseau())
        bench.poll_logs()
        self.assertEqual([("odoo", "a"), ("odoo", "b")], self.journal)
        with open(journal_odoo, "a", encoding="utf-8") as f:
            f.write("c\nd")
        bench.poll_logs()
        self.assertEqual(("odoo", "c"), self.journal[-1])
        with open(journal_odoo, "a", encoding="utf-8") as f:
            f.write("\n")
        bench.poll_logs()
        self.assertEqual(("odoo", "d"), self.journal[-1])
        journal_odoo.write_text("e\n", encoding="utf-8")
        bench.poll_logs()
        self.assertEqual(("odoo", "e"), self.journal[-1])

    def test_users_come_from_bench_env(self):
        mb.write_env(
            self.p,
            self.p.env,
            {
                "BENCH_PHONE_PASSWORD": "invented-a",
                "BENCH_PEER_PASSWORD": "invented-b",
                "BENCH_EMU_PASSWORD": "invented-c",
            },
        )
        self.assertEqual(
            {
                "bench_phone": "invented-a",
                "bench_peer": "invented-b",
                "bench_emu": "invented-c",
            },
            self.bench(reseau()).users(),
        )


class ProcessusFini:
    """Un processus déjà sorti en `code` après avoir écrit `sortie`."""

    def __init__(self, sortie, code):
        self.pid = 4242
        self.stdout = io.StringIO(sortie)
        self.returncode = code

    def poll(self):
        return self.returncode

    def wait(self, timeout=None):
        return self.returncode


class PopenFini:
    """Un `popen` qui note (argv, kwargs) et rend un ProcessusFini."""

    def __init__(self, sortie, code=0):
        self.calls = []
        self.sortie = sortie
        self.code = code

    def __call__(self, argv, **kw):
        self.calls.append(([str(a) for a in argv], kw))
        return ProcessusFini(self.sortie, self.code)


def appareils(webview="120.0.6099.230"):
    """Un poste au LAN de test dont adb voit le téléphone TELEPHONE, prêt,
    avec la WebView `webview`."""
    base = reseau()

    def answer(argv, kw):
        if argv[0] == "adb" and argv[1:3] == ["devices", "-l"]:
            return 0, f"List of devices attached\n{TELEPHONE} device model:Model_Z\n"
        if argv[0] == "adb" and "dumpsys" in argv:
            return 0, f"versionName={webview}\n"
        if argv[0] == "adb" and "getprop" in argv:
            return 0, "34\n"
        return base.answer(argv, kw)

    return FakeRun(answer)


class TestBenchDevices(BenchCase):
    """La façade côté appareils, sur un `run` et un `popen` de papier :
    aucun adb, aucune compilation ni run.py ne part."""

    def setUp(self):
        super().setUp()
        remplace = mock.patch.object(mobile_adb, "adb_path", return_value="adb")
        remplace.start()
        self.addCleanup(remplace.stop)
        self.checkout = self.racine / "uia"
        run_py = self.checkout / "test-uiautomator" / "run.py"
        run_py.parent.mkdir(parents=True)
        run_py.write_text("")

    def banc_demarre(self, scheme="https", **etat):
        self.state(
            lan_ip=LAN,
            scheme=scheme,
            tests_checkout=str(self.checkout),
            adb={"address": TELEPHONE, "model": "Model_Z"},
            **etat,
        )
        mb.write_env(
            self.p,
            self.p.env,
            {
                "BENCH_PHONE_PASSWORD": "invented-phone-pw",
                "BENCH_PEER_PASSWORD": "invented-peer-pw",
                "BENCH_EMU_PASSWORD": "invented-emu-pw",
                "BENCH_NTFY_TOKEN": "tk_invented",
                "BENCH_NTFY_PREFIX": "invented",
            },
        )

    def test_reconnect_tick_is_ignored_when_auto_reconnect_is_off(self):
        self.banc_demarre(auto_reconnect=False)
        run = appareils()
        self.assertEqual("", self.bench(run).reconnect_tick())
        self.assertEqual([], run.argvs)

    def test_reconnect_tick_keeps_quiet_when_the_phone_is_there(self):
        self.banc_demarre()
        bench = self.bench(appareils())
        self.assertEqual("ok", bench.reconnect_tick())
        self.assertEqual("ok", bench.phone_state)
        self.assertEqual([], self.journal)

    def test_disconnect_turns_auto_reconnect_off(self):
        self.banc_demarre()

        def answer(argv, kw):
            return 0, f"disconnected {TELEPHONE}\n"

        run = FakeRun(answer)
        self.bench(run).disconnect()
        self.assertEqual([["adb", "disconnect", TELEPHONE]], run.argvs)
        etat, _pb = mb.load_state(self.p.state)
        self.assertFalse(etat["auto_reconnect"])

    def test_incompatible_signature_leaves_the_variant(self):
        self.banc_demarre(variant="plain")
        (self.racine / "mobile").mkdir()
        (self.racine / "mobile" / "compile_and_run.sh").write_text("")
        popen = PopenFini("Failure [INSTALL_FAILED_UPDATE_INCOMPATIBLE: ...]\n", 3)
        self.popen = popen
        issue = self.bench(FakeRun()).build_install(TELEPHONE)
        self.assertEqual("incompatible_signature", issue)
        ((argv, kw),) = popen.calls
        self.assertEqual(["bash", "mobile/compile_and_run.sh", "--bench"], argv)
        self.assertEqual(TELEPHONE, kw["env"]["CAP_TARGET"])
        self.assertEqual(self.racine, Path(kw["cwd"]))
        etat, _pb = mb.load_state(self.p.state)
        self.assertEqual("plain", etat["variant"])
        self.assertIn(("build", ph.REFUSAL), self.journal)

    def test_a_successful_install_remembers_the_bench_variant(self):
        self.banc_demarre()
        (self.racine / "mobile").mkdir()
        (self.racine / "mobile" / "compile_and_run.sh").write_text("")
        self.popen = PopenFini("Success\n", 0)
        self.assertEqual("ok", self.bench(FakeRun()).build_install(TELEPHONE))
        etat, _pb = mb.load_state(self.p.state)
        self.assertEqual("bench", etat["variant"])

    def compilation(self):
        self.banc_demarre()
        (self.racine / "mobile").mkdir()
        (self.racine / "mobile" / "compile_and_run.sh").write_text("")

    def test_cancel_stops_the_group_of_the_running_build(self):
        self.compilation()
        signaux = []
        bench = None
        jeton = object()

        class EnCours(ProcessusFini):
            """Un script qui tourne jusqu'à son groupe tué ; sa sortie
            appelle cancel, comme Échap depuis le fil de l'écran."""

            def __init__(self):
                super().__init__("", None)
                self.stdout = self.lignes()

            def lignes(self):
                yield "==> [1/4] web bundle (npm install, npm run build)\n"
                self.annule = bench.cancel(jeton)
                yield "npm ERR! signal SIGTERM\n"

            def poll(self):
                return None if not signaux else -15

            def wait(self, timeout=None):
                return -15

        processus = EnCours()
        self.popen = mock.Mock(return_value=processus)
        bench = ctl.Bench(
            self.racine,
            run=FakeRun(),
            popen=self.popen,
            log=lambda source, ligne: self.journal.append((source, ligne)),
            kill=lambda pid, sig: signaux.append((pid, sig)),
        )
        with bench.cancellable(jeton):
            self.assertEqual("failed", bench.build_install(TELEPHONE))
        self.assertTrue(processus.annule)
        self.assertEqual([(4242, signal.SIGTERM)], signaux)
        self.assertIn(("bench", "cancel: SIGTERM to process group 4242"), self.journal)
        # Hors de son bloc, le jeton n'arrête rien ; la compilation suivante
        # part.
        self.assertFalse(bench.cancel(jeton))
        self.popen.return_value = ProcessusFini("Success\n", 0)
        self.assertEqual("ok", bench.build_install(TELEPHONE))

    def test_a_late_cancel_never_stops_the_next_build(self):
        """Le jeton d'une action finie n'arrête ni ne prépare l'arrêt de
        la suivante, même quand il arrive pendant qu'elle tourne."""
        self.compilation()
        signaux = []
        bench = None
        ancien, nouveau = object(), object()

        class EnCours(ProcessusFini):
            def __init__(self):
                super().__init__("", 0)
                self.stdout = self.lignes()
                self.annule = None

            def lignes(self):
                yield "==> [1/4] web bundle (npm install, npm run build)\n"
                self.annule = bench.cancel(ancien)
                yield "Success\n"

            def poll(self):
                # Toujours en vie : seul le jeton protège la compilation.
                return None

        processus = EnCours()
        self.popen = mock.Mock(return_value=ProcessusFini("Success\n", 0))
        bench = ctl.Bench(
            self.racine,
            run=FakeRun(),
            popen=self.popen,
            log=lambda source, ligne: self.journal.append((source, ligne)),
            kill=lambda pid, sig: signaux.append((pid, sig)),
        )
        with bench.cancellable(ancien):
            self.assertEqual("ok", bench.build_install(TELEPHONE))
        self.popen.return_value = processus
        with bench.cancellable(nouveau):
            self.assertEqual("ok", bench.build_install(TELEPHONE))
        self.assertIs(False, processus.annule)
        self.assertEqual([], signaux)
        # Une action sans bloc n'a pas de jeton : rien ne l'annule.
        self.assertFalse(bench.cancel(None))

    def test_cancel_during_the_preparation_starts_nothing(self):
        self.compilation()
        bench = self.bench(FakeRun())
        env = ph.build_env

        jeton = object()

        def build_env(serial, environ):
            self.assertFalse(bench.cancel(jeton))
            return env(serial, environ)

        with mock.patch.object(ph, "build_env", side_effect=build_env):
            with self.assertRaisesRegex(mb.BenchError, ctl.CANCELLED):
                with bench.cancellable(jeton):
                    bench.build_install(TELEPHONE)
        self.popen.assert_not_called()

    def test_a_run_keeps_its_own_log(self):
        self.banc_demarre()
        self.popen = PopenFini(
            "    $ adb shell input text invented-phone-pw\n" + SORTIE_RUN, 1
        )
        bench = self.bench(appareils())
        issue = bench.run(["create_and_sync", "chat_push"], TELEPHONE)
        chemin = bench.last_run_log
        self.assertEqual("failed", issue.meaning)
        self.assertEqual(self.p.runs, chemin.parent)
        self.assertRegex(chemin.name, r"^\d{8}-\d{6}-create_and_sync\+chat_push\.log$")
        self.assertEqual(0o700, stat.S_IMODE(self.p.runs.stat().st_mode))
        self.assertEqual(0o600, stat.S_IMODE(chemin.stat().st_mode))
        contenu = chemin.read_text(encoding="utf-8")
        self.assertNotIn("invented-phone-pw", contenu)
        self.assertIn("    $ adb shell input text ***\n", contenu)
        premiere = contenu.splitlines()[0]
        self.assertTrue(premiere.startswith("$ "), premiere)
        self.assertIn("run.py create_and_sync chat_push --serial", premiere)
        self.assertIn("  ▸ task synced\n", contenu)
        _sortie, resume = contenu.split("\n== bench summary\n")
        self.assertRegex(resume, r"^duration: \d+ s\n")
        self.assertIn("exit: code 1 (failed)\n", resume)
        self.assertIn("checks: 1 OK, 1 FAIL, 0 SKIP\n", resume)
        self.assertIn(
            "  [FAIL] create_and_sync › task synced — not on the server\n", resume
        )
        self.assertIn("screenshots: none\n", resume)

    def test_a_run_log_masks_the_ntfy_token_and_reads_bench_env_once(self):
        self.banc_demarre()
        lien = "erplibre-ntfy:setup?v=1&token=tk_invented&prefix=invented"
        lus = []
        charger = mb.load_env

        def load_env(chemin):
            if Path(chemin) == self.p.env:
                lus.append(chemin)
            return charger(chemin)

        def lancer(n):
            lus.clear()
            self.popen = PopenFini(f"    UIA_NTFY_LINK={lien}\n" * n + SORTIE_RUN, 1)
            bench = self.bench(appareils())
            with mock.patch.object(mb, "load_env", side_effect=load_env):
                bench.run(["create_and_sync"], TELEPHONE)
            return bench, len(lus)

        bench, peu = lancer(1)
        contenu = bench.last_run_log.read_text(encoding="utf-8")
        self.assertNotIn("tk_invented", contenu)
        self.assertIn(
            "    UIA_NTFY_LINK=erplibre-ntfy:setup?v=1&token=***&prefix=***\n",
            contenu,
        )
        lignes = [ligne for source, ligne in self.journal if source == "run.py"]
        self.assertTrue(lignes)
        self.assertNotIn("tk_invented", "\n".join(lignes))
        # Cent lignes de plus ne relisent pas bench.env : il se lit par
        # run, pas par ligne.
        _bench, beaucoup = lancer(101)
        self.assertEqual(peu, beaucoup)

    def test_a_secret_written_during_an_action_is_masked_at_once(self):
        mb.write_env(self.p, self.p.env, {"BENCH_PHONE_PASSWORD": "invented-pw-1"})
        bench = self.bench(FakeRun())
        bench._journal("bench", "token tk_invented-later")
        mb.write_env(self.p, self.p.env, {"BENCH_NTFY_TOKEN": "tk_invented-later"})
        bench._journal("bench", "token tk_invented-later, invented-pw-1")
        self.assertEqual(
            [("bench", "token tk_invented-later"), ("bench", "token ***, ***")],
            self.journal,
        )

    def test_a_cancelled_run_log_says_so(self):
        self.banc_demarre()
        signaux = []
        bench = None
        jeton = object()

        class EnCours(ProcessusFini):
            """Un run.py qui tourne jusqu'à son groupe tué ; sa sortie
            appelle cancel, comme Échap depuis le fil de l'écran."""

            def __init__(self):
                super().__init__("", None)
                self.stdout = self.lignes()

            def lignes(self):
                yield "== create_and_sync — Create and sync a task\n"
                yield "  ▸ task created\n"
                self.annule = bench.cancel(jeton)

            def poll(self):
                return None if not signaux else -15

            def wait(self, timeout=None):
                return -15

        processus = EnCours()
        bench = ctl.Bench(
            self.racine,
            run=appareils(),
            popen=mock.Mock(return_value=processus),
            log=lambda source, ligne: self.journal.append((source, ligne)),
            kill=lambda pid, sig: signaux.append((pid, sig)),
        )
        with bench.cancellable(jeton):
            bench.run(["create_and_sync"], TELEPHONE)
        self.assertTrue(processus.annule)
        self.assertEqual([(4242, signal.SIGTERM)], signaux)
        contenu = bench.last_run_log.read_text(encoding="utf-8")
        self.assertIn("  ▸ task created\n", contenu)
        _sortie, resume = contenu.split("\n== bench summary\n")
        self.assertIn("cancelled: the bench stopped run.py\n", resume)

    def test_newest_run_log_survives_the_bench(self):
        self.banc_demarre()
        self.assertIsNone(self.bench(FakeRun()).newest_run_log())
        self.popen = PopenFini(SORTIE_RUN, 1)
        bench = self.bench(appareils())
        bench.run(["create_and_sync"], TELEPHONE)
        # Un autre Bench, comme après un redémarrage de l'écran.
        self.assertEqual(bench.last_run_log, self.bench(FakeRun()).newest_run_log())

    def test_run_logs_keep_the_newest_fifty(self):
        self.banc_demarre()
        self.p.runs.mkdir(parents=True)
        for i in range(55):
            (self.p.runs / f"20200101-0000{i:02d}-old.log").write_text("")
        (self.p.runs / "notes.txt").write_text("")
        self.popen = PopenFini(SORTIE_RUN, 1)
        bench = self.bench(appareils())
        bench.run(["create_and_sync"], TELEPHONE)
        journaux = sorted(f.name for f in self.p.runs.glob("*.log"))
        self.assertEqual(ph.RUN_LOG_KEEP, len(journaux))
        self.assertEqual("20200101-000006-old.log", journaux[0])
        self.assertEqual(bench.last_run_log.name, journaux[-1])
        self.assertTrue((self.p.runs / "notes.txt").exists())

    def test_a_run_refused_before_its_launch_leaves_no_log(self):
        self.banc_demarre()
        bench = self.bench(appareils())
        bench.last_run_log = Path("/nonexistent/runs/old.log")
        with self.assertRaisesRegex(mb.BenchError, "no scenario"):
            bench.run([], TELEPHONE)
        self.assertIsNone(bench.last_run_log)
        self.assertFalse(self.p.runs.exists())

    def test_tls_error_in_bench_setup_marks_ca_not_installed(self):
        self.banc_demarre()
        self.popen = PopenFini(
            "ssl.SSLCertVerificationError: [SSL: CERTIFICATE_VERIFY_FAILED]\n", 1
        )
        issue = self.bench(appareils()).run_bench_setup(TELEPHONE)
        self.assertEqual("failed", issue.meaning)
        etat, _pb = mb.load_state(self.p.state)
        self.assertEqual("not installed", etat["ca"])
        ((argv, kw),) = self.popen.calls
        self.assertIn(mb.BENCH_SETUP, argv)
        self.assertEqual(str(self.p.uia_env), kw["env"]["UIA_CONFIG"])
        valeurs, _pb = mb.load_env(self.p.uia_env)
        self.assertEqual(TELEPHONE, valeurs["UIA_SERIAL"])
        self.assertIn("tk_invented", valeurs["UIA_NTFY_LINK"])

    def test_bench_setup_over_https_confirms_the_ca(self):
        self.banc_demarre()
        self.popen = PopenFini(SUMMARY.replace("ÉCHEC / FAIL", "OK"), 0)
        self.bench(appareils()).run_bench_setup(TELEPHONE)
        etat, _pb = mb.load_state(self.p.state)
        self.assertEqual("confirmed", etat["ca"])

    def test_bench_setup_over_http_leaves_the_ca(self):
        self.banc_demarre(scheme="http")
        self.popen = PopenFini("CERTIFICATE_VERIFY_FAILED\n", 1)
        self.bench(appareils()).run_bench_setup(TELEPHONE)
        etat, _pb = mb.load_state(self.p.state)
        self.assertEqual("unknown", etat.get("ca", "unknown"))

    def test_low_webview_writes_and_starts_nothing(self):
        self.banc_demarre()
        with self.assertRaisesRegex(mb.BenchError, "WebView older"):
            self.bench(appareils(webview="74.0.3729.185")).run(
                ["create_and_sync"], TELEPHONE
            )
        self.popen.assert_not_called()
        self.assertFalse(self.p.uia_env.exists())

    def test_chat_push_needs_the_ntfy_access(self):
        self.banc_demarre()
        self.p.env.write_text(
            "BENCH_PHONE_PASSWORD=invented-phone-pw\n"
            "BENCH_PEER_PASSWORD=invented-peer-pw\n"
            "BENCH_EMU_PASSWORD=invented-emu-pw\n",
            encoding="utf-8",
        )
        bench = self.bench(appareils())
        with self.assertRaisesRegex(mb.BenchError, "chat_push"):
            bench.run(["chat_push"], TELEPHONE)
        self.popen.assert_not_called()

    def test_scenarios_need_every_user_password(self):
        # Un bench.env antérieur au troisième utilisateur n'a pas son mot
        # de passe : le lancement est refusé avant d'écrire quoi que ce soit.
        self.banc_demarre()
        self.p.env.write_text(
            "BENCH_PHONE_PASSWORD=invented-phone-pw\n"
            "BENCH_PEER_PASSWORD=invented-peer-pw\n",
            encoding="utf-8",
        )
        with self.assertRaisesRegex(mb.BenchError, "no user passwords"):
            self.bench(appareils()).run(["create_and_sync"], TELEPHONE)
        self.popen.assert_not_called()
        self.assertFalse(self.p.uia_env.exists())

    def test_prerequisites_list_the_full_commands(self):
        self.banc_demarre()
        commandes = self.bench(appareils()).push_prerequisites(TELEPHONE)
        paquet = mobile_adb.app_package(self.racine)
        self.assertEqual(
            [
                [
                    "adb",
                    "-s",
                    TELEPHONE,
                    "shell",
                    "pm",
                    "grant",
                    paquet,
                    "android.permission.POST_NOTIFICATIONS",
                ],
                [
                    "adb",
                    "-s",
                    TELEPHONE,
                    "shell",
                    "dumpsys",
                    "deviceidle",
                    "whitelist",
                    "+" + paquet,
                ],
            ],
            commandes,
        )

    def test_reachability_probes_each_lan_port(self):
        self.banc_demarre()

        def answer(argv, kw):
            if "nc" in argv:
                return (0, "") if argv[-1] == str(mb.PORTS["http"]) else (1, "")
            return None

        joignable = self.bench(FakeRun(answer)).reachability(TELEPHONE)
        self.assertEqual(
            {
                mb.PORTS["http"]: True,
                mb.PORTS["https"]: False,
                mb.PORTS["ntfy_http"]: False,
                mb.PORTS["ntfy_https"]: False,
            },
            joignable,
        )

    def test_stop_emulator_refuses_a_phone(self):
        run = FakeRun()
        with self.assertRaises(mb.BenchError):
            self.bench(run).stop_emulator(TELEPHONE)
        self.assertEqual([], run.argvs)

    def test_start_avd_refuses_without_kvm(self):
        with mock.patch.object(ph, "kvm_problem", return_value=ph.KVM_MISSING):
            with self.assertRaisesRegex(mb.BenchError, "kvm"):
                self.bench(FakeRun()).start_avd("ERPLibre_api34")
        self.popen.assert_not_called()

    def test_install_ca_never_sends_the_key(self):
        self.banc_demarre()
        self.p.tls_ca.mkdir(parents=True)
        (self.p.tls_ca / "ca.crt").write_text("cert")
        (self.p.tls_ca / "ca.key").write_text("key")
        run = appareils()
        etapes = self.bench(run).install_ca(TELEPHONE)
        self.assertIn(ph.CA_STEP_SETTINGS_11, etapes)
        envois = [a for a in run.argvs if "push" in a]
        self.assertEqual(1, len(envois))
        self.assertEqual(str(self.p.tls_ca / "ca.crt"), envois[0][-2])
        self.assertNotIn("ca.key", " ".join(" ".join(a) for a in run.argvs))


if __name__ == "__main__":
    unittest.main()
