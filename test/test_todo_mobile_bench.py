#!/usr/bin/env python3
# © 2026 TechnoLibre (http://www.technolibre.ca)
# License AGPL-3.0 or later (http://www.gnu.org/licenses/agpl)
"""Le banc d'essai mobile local, ses fonctions pures (mobile_bench).

Chaque test travaille dans un dossier temporaire tenu pour la racine du
dépôt ; aucun Odoo, adb ni réseau ne part. Les adresses viennent des plages
réservées à la documentation (192.0.2.0/24, 198.51.100.0/24) et le nom
d'hôte est inventé.

Ce que ces tests gardent :

- seules les deux bases du banc passent assert_bench_db ;
- `.gitignore` couvre `/private/mobile_bench/` ;
- la configuration d'Odoo n'écoute que la boucle locale et ne sert que la
  base du banc ; le module exporté passe en tête de l'addons_path ;
- le venv d'Odoo 18 se trouve par motif, et une autre version, un venv
  absent ou deux venvs refusent ;
- l'adresse LAN suit le sous-réseau du téléphone, sinon la source de la
  route ; ni la boucle locale ni un tunnel ne la remplacent ;
- state.json s'écrit en 0600 dans un dossier en 0700, et un fichier
  illisible rend les valeurs par défaut, est nommé et reste intact ;
- les fichiers d'environnement ne s'écrivent que sous
  `private/mobile_bench/`, en 0600 ;
- les noms du certificat, les URL et la clé du gabarit ;
- (mobile_bench_server) aucune suppression ne vise une autre base que les
  deux du banc, et le refus précède toute commande ; la récupération du
  module est un `git fetch` seul ; l'export remplace le module par le
  contenu d'une archive filtrée ; un gabarit sans clé est périmé, et la clé
  s'écrit en dernier ; une copie interrompue après createdb disparaît, et
  une copie sans sa marque de fin se lit partielle ; l'URL passe à psql
  comme variable, jamais dans le texte SQL ;
- (processus) un pidfile dont le pid vit sous un autre programme n'est
  ni adopté ni signalé, et un pid ≤ 1 jamais ; l'adoption exige aussi la
  réponse du serveur ; stop envoie SIGTERM puis SIGKILL au groupe ; spawn
  ouvre une session neuve ; la conf d'Odoo est en 0600 avant le
  lancement ; un port occupé nomme son propriétaire et le port suivant ;
  un Odoo qui sort montre la fin de son journal ;
- (certificats) une nouvelle émission garde l'autorité du banc, à son nom,
  et refait le certificat serveur pour la nouvelle adresse ; les clés sont
  en 0600 sous des dossiers en 0700 ; la fin de validité se lit en UTC ;
- (mandataires) ils n'écoutent que l'adresse LAN : sans elle, devant la
  boucle locale ou 0.0.0.0, et sans certificat, rien n'est lancé ; en
  https ils portent le certificat du banc, et le bus passe par le port web
  d'Odoo ; un mandataire du banc resté sur une ancienne adresse est
  arrêté, un pid étranger jamais signalé ; un échec arrête les mandataires
  lancés par le même appel et montre la sortie du fautif ;
- (ntfy) il n'écoute que l'adresse LAN, refuse par défaut tout accès
  anonyme et sert https avec le certificat du banc ; il se lance sans
  sudo, depuis son binaire, hors des variables NTFY_* ; l'accès du
  téléphone se crée une fois, par `sh` et sans sudo, et son jeton reste
  dans `bench.env` ; le lien de configuration donne à Odoo l'URL http de
  ntfy ; le paquet d'autorités d'Odoo est celui de certifi suivi de
  l'autorité du banc ;
- (téléphone) aucune commande ne désinstalle ni n'efface les données de
  l'application : l'APK se pose par `install -r` seul, et une autre
  signature rend « incompatible_signature », code 3 du script compris ;
  seul un `.crt` part vers le dossier Download ; la permission des
  notifications n'est accordée qu'à partir de l'API 33, la liste blanche
  de Doze toujours ; un appareil sans `nc` rend une joignabilité
  inconnue ; la version de WebView vient du fournisseur courant, puis des
  paquets, et une version inconnue ou sous le plancher bloque la cible ;
- (émulateurs) seuls les AVD `ERPLibre_*` se listent et se lancent, dans
  une session neuve ; l'arrêt refuse tout numéro de série qui n'est pas
  `emulator-<port>`, avant toute commande ; un /dev/kvm absent ou
  inaccessible dit sa raison ; l'attente du démarrage s'arrête à son
  échéance, et aucun émulateur ne part pendant les tests ;
- (scénarios) la configuration de run.py ne nomme que des URL du banc, et
  une URL d'ailleurs refuse l'écriture comme le lancement, avant toute
  commande ; aucune variable UIA_* héritée n'atteint run.py, qui reçoit
  UIA_LANG à la langue du TODO ; un run.py
  qui ne rend pas la main reçoit SIGTERM puis SIGKILL à son groupe et
  rend « timeout » ; un run.py sorti dont le tube reste tenu rend son
  code ; le résumé, en français, en anglais ou dans l'ancien format
  bilingue, la liste des scénarios, les captures du run et les
  textes d'un dump se lisent ; le journal d'un run porte la date et ses
  scénarios dans son nom, s'ouvre en 0600 sous un dossier en 0700 sans
  écraser un homonyme, finit sur un résumé (vérifications, totaux, durée,
  issue, captures), et seuls les plus récents restent. Aucun run.py ne
  part.
"""

import datetime
import io
import json
import os
import re
import shutil
import signal
import stat
import subprocess
import sys
import tarfile
import tempfile
import threading
import unittest
import urllib.parse
from pathlib import Path
from unittest import mock

RACINE = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(RACINE))

from script.todo import mobile_bench as mb  # noqa: E402
from script.todo import mobile_bench_phone as ph  # noqa: E402
from script.todo import mobile_bench_server as srv  # noqa: E402
from script.todo import ntfy_mobile as nm  # noqa: E402

IP_ADDR = (
    "1: lo    inet 127.0.0.1/8 scope host lo\\       valid_lft forever\n"
    "2: wlan0    inet 192.0.2.10/24 brd 192.0.2.255 scope global wlan0\\"
    "       valid_lft 3600sec\n"
    "3: tun0    inet 198.51.100.7/32 scope global tun0\\       valid_lft forever\n"
)


class Base(unittest.TestCase):
    def setUp(self):
        dossier = tempfile.TemporaryDirectory()
        self.addCleanup(dossier.cleanup)
        self.racine = Path(dossier.name)
        self.p = mb.paths(self.racine)


class TestPure(Base):
    def test_assert_bench_db_accepts_only_the_two_names(self):
        self.assertEqual(mb.assert_bench_db("mobile_bench"), "mobile_bench")
        self.assertEqual(mb.assert_bench_db("mobile_bench_tpl"), "mobile_bench_tpl")
        for name in (
            "postgres",
            "mobile_bench ",
            "MOBILE_BENCH",
            "mobile_bench_tpl_x",
            "",
            None,
        ):
            with self.assertRaises(ValueError):
                mb.assert_bench_db(name)

    def test_ports_and_services_of_the_bench(self):
        from script.todo import mobile_bench_control as ctl

        self.assertEqual(
            {
                "odoo": 18069,
                "http": 18080,
                "https": 18443,
                "ntfy_http": 18090,
                "ntfy_https": 18453,
                "stun": 3478,
            },
            mb.PORTS,
        )
        self.assertEqual(
            ("odoo", "proxy_http", "proxy_https", "ntfy", "stun", "callpeer"),
            ctl.SERVICES,
        )

    def test_gitignore_covers_private_mobile_bench(self):
        lines = (RACINE / ".gitignore").read_text(encoding="utf-8").splitlines()
        self.assertIn("/private/mobile_bench/", lines)

    def test_paths_layout(self):
        p = self.p
        self.assertEqual(p.private, self.racine / "private" / "mobile_bench")
        self.assertEqual(p.cache, self.racine / "cache" / "mobile_bench")
        for secret in (p.env, p.state, p.uia_env, p.odoo_conf, p.tls_ca, p.ntfy_yml):
            self.assertIn(p.private, secret.parents)
        for cache in (
            p.data,
            p.log,
            p.run,
            p.runs,
            p.addons_extra,
            p.ntfy_cache,
            p.ca_bundle,
        ):
            self.assertIn(p.cache, cache.parents)
        self.assertEqual(p.uia_env.name, "uiautomator.env")
        self.assertNotEqual(p.uia_env.parent.name, "mobile")

    def test_odoo_conf_binds_loopback_and_filters_the_bench_db(self):
        conf = mb.render_odoo_conf(
            self.p,
            addons=[self.p.addons_extra],
            admin_passwd="x" * 24,
            db_user="u",
            smtp_port=1,
            ports=mb.PORTS,
        )
        lines = conf.splitlines()
        self.assertEqual(lines[0], "[options]")
        for line in (
            "http_interface = 127.0.0.1",
            "http_port = 18069",
            "workers = 0",
            "max_cron_threads = 1",
            "proxy_mode = True",
            "list_db = False",
            "dbfilter = ^mobile_bench$",
            "smtp_server = 127.0.0.1",
            "smtp_port = 1",
            "db_host = False",
            "db_port = False",
            "db_user = u",
            "log_level = info",
            f"admin_passwd = {'x' * 24}",
            f"addons_path = {self.p.addons_extra}",
            f"data_dir = {self.p.data}",
            f"logfile = {self.p.log / 'odoo.log'}",
        ):
            self.assertIn(line, lines)
        self.assertNotIn("0.0.0.0", conf)
        self.assertNotIn("gevent_port", conf)

    def test_odoo_conf_refuses_a_value_with_a_line_break(self):
        with self.assertRaises(ValueError):
            mb.render_odoo_conf(
                self.p,
                addons=[self.p.addons_extra],
                admin_passwd="x\nlist_db = True",
                db_user="u",
                smtp_port=1,
                ports=mb.PORTS,
            )

    def test_addons_path_puts_the_exported_module_first(self):
        chemins = mb.addons_path(self.racine)
        self.assertEqual(chemins[0], self.racine / "cache/mobile_bench/addons_extra")
        self.assertEqual(
            chemins[1:],
            [
                self.racine / "odoo18.0/odoo/addons",
                self.racine / "odoo18.0/odoo/odoo/addons",
                self.racine / "odoo18.0/addons/ERPLibre_erplibre_addons",
            ],
        )

    def test_odoo_venv_python_refuses_other_version_and_ambiguous_venv(self):
        r = self.racine
        with self.assertRaises(mb.BenchError):
            mb.odoo_venv_python(r)  # no .odoo-version
        (r / ".odoo-version").write_text("17.0\n")
        with self.assertRaises(mb.BenchError):
            mb.odoo_venv_python(r)
        (r / ".odoo-version").write_text("18.0\n")
        with self.assertRaises(mb.BenchError):
            mb.odoo_venv_python(r)  # no odoo-bin
        (r / "odoo18.0/odoo").mkdir(parents=True)
        (r / "odoo18.0/odoo/odoo-bin").write_text("")
        with self.assertRaises(mb.BenchError):
            mb.odoo_venv_python(r)  # no venv
        venv = r / ".venv.odoo18.0_python3.12.99"
        (venv / "bin").mkdir(parents=True)
        (venv / "bin/python").write_text("")
        self.assertEqual(mb.odoo_venv_python(r), venv / "bin/python")
        (r / ".venv.odoo18.0_python3.11.99/bin").mkdir(parents=True)
        with self.assertRaises(mb.BenchError):
            mb.odoo_venv_python(r)  # two venvs
        # A venv of another Odoo version never counts.
        (r / ".venv.odoo18.0_python3.11.99/bin").rmdir()
        (r / ".venv.odoo18.0_python3.11.99").rmdir()
        (r / ".venv.odoo17.0_python3.10.99/bin").mkdir(parents=True)
        self.assertEqual(mb.odoo_venv_python(r), venv / "bin/python")

    def test_parse_ip_addr_drops_loopback(self):
        ifs = mb.parse_ip_addr(IP_ADDR)
        self.assertEqual([nom for nom, _ in ifs], ["wlan0", "tun0"])
        self.assertEqual(str(ifs[0][1]), "192.0.2.10/24")
        # The point-to-point form « inet A peer B/32 » carries no prefix.
        pair = mb.parse_ip_addr(
            "4: ppp0    inet 198.51.100.9 peer 198.51.100.1/32 scope global ppp0\\\n"
        )
        self.assertEqual(str(pair[0][1]), "198.51.100.9/32")
        self.assertEqual(mb.parse_ip_addr(""), [])
        self.assertEqual(mb.parse_ip_addr("garbage\n2: x inet nope/24\n"), [])

    def test_parse_route_src(self):
        self.assertEqual(
            mb.parse_route_src(
                "192.0.2.1 dev wlan0 src 192.0.2.10 uid 1000 \n    cache \n"
            ),
            "192.0.2.10",
        )
        self.assertIsNone(mb.parse_route_src(""))
        self.assertIsNone(mb.parse_route_src("192.0.2.1 dev wlan0 src not-an-ip\n"))

    def test_choose_lan_ip(self):
        ifs = mb.parse_ip_addr(IP_ADDR)
        self.assertEqual(mb.choose_lan_ip(ifs, "192.0.2.55", None), "192.0.2.10")
        self.assertEqual(mb.choose_lan_ip(ifs, None, "192.0.2.10"), "192.0.2.10")
        self.assertIsNone(mb.choose_lan_ip(ifs[:0], None, None))
        self.assertIsNone(
            mb.choose_lan_ip(
                mb.parse_ip_addr("1: lo    inet 127.0.0.1/8 scope host lo\\\n"),
                None,
                "127.0.0.1",
            )
        )
        # An address that no interface carries is never chosen.
        self.assertIsNone(mb.choose_lan_ip(ifs, None, "192.0.2.99"))
        # A phone on another subnet falls back to the route source.
        self.assertEqual(
            mb.choose_lan_ip(ifs, "203.0.113.5", "192.0.2.10"), "192.0.2.10"
        )
        self.assertEqual(mb.choose_lan_ip(ifs, "not-an-ip", "192.0.2.10"), "192.0.2.10")

    def test_choose_lan_ip_never_picks_a_tunnel_from_the_route(self):
        ifs = mb.parse_ip_addr(IP_ADDR)
        self.assertIsNone(mb.choose_lan_ip(ifs, None, "198.51.100.7"))
        vpn_only = mb.parse_ip_addr(
            "1: lo    inet 127.0.0.1/8 scope host lo\\\n"
            "5: wg0    inet 198.51.100.20/24 scope global wg0\\\n"
        )
        self.assertIsNone(mb.choose_lan_ip(vpn_only, None, "198.51.100.20"))

    def test_cert_names_and_urls(self):
        self.assertEqual(
            mb.cert_names("192.0.2.10", "benchhost"),
            ["192.0.2.10", "benchhost", "benchhost.local", "localhost", "127.0.0.1"],
        )
        self.assertEqual(
            mb.cert_names("127.0.0.1", "localhost"),
            ["127.0.0.1", "localhost", "localhost.local"],
        )
        u = mb.urls("192.0.2.10", mb.PORTS)
        self.assertEqual(
            u,
            {
                "http": "http://192.0.2.10:18080",
                "https": "https://192.0.2.10:18443",
                "ntfy_http": "http://192.0.2.10:18090",
                "ntfy_https": "https://192.0.2.10:18453",
            },
        )

    def test_template_key_changes_with_each_input(self):
        base = mb.template_key("a" * 40, "b" * 40, "script")
        self.assertTrue(base.startswith("mobile_bench:"))
        self.assertEqual(len(base), len("mobile_bench:") + 16)
        self.assertEqual(base, mb.template_key("a" * 40, "b" * 40, "script"))
        autres = {
            mb.template_key("c" * 40, "b" * 40, "script"),
            mb.template_key("a" * 40, "c" * 40, "script"),
            mb.template_key("a" * 40, "b" * 40, "script2"),
            # Moving a character across the boundary changes the key too.
            mb.template_key("a" * 40 + "b", "b" * 39, "script"),
        }
        self.assertNotIn(base, autres)
        self.assertEqual(len(autres), 4)

    def test_new_secrets_draws_five_values(self):
        s = mb.new_secrets()
        self.assertEqual(
            set(s),
            {
                "BENCH_ADMIN_PASSWD",
                "BENCH_PHONE_PASSWORD",
                "BENCH_PEER_PASSWORD",
                "BENCH_EMU_PASSWORD",
                "BENCH_CALLPEER_TOKEN",
            },
        )
        for valeur in s.values():
            self.assertEqual(len(valeur), 32)
            self.assertRegex(valeur, r"^[A-Za-z0-9_-]+$")
        self.assertEqual(len(set(s.values())), 5)

    def test_default_state(self):
        state = mb.default_state()
        self.assertEqual(state["scheme"], "https")
        self.assertEqual(state["ports"], mb.PORTS)
        self.assertIsNot(state["ports"], mb.PORTS)
        self.assertTrue(state["auto_reconnect"])
        self.assertIsNone(state["lan_ip"])

    def test_state_round_trip_is_0600_in_a_0700_dir(self):
        state = mb.default_state()
        state["lan_ip"] = "192.0.2.10"
        state["adb"] = {"address": "192.0.2.55:5555"}
        mb.save_state(self.p, state)
        self.assertEqual(stat.S_IMODE(self.p.private.stat().st_mode), 0o700)
        self.assertEqual(stat.S_IMODE(self.p.state.stat().st_mode), 0o600)
        self.assertEqual(mb.load_state(self.p.state), (state, None))
        self.assertEqual(
            [f.name for f in self.p.private.iterdir()], ["state.json"]
        )  # no temp file left behind

    def test_ensure_private_tightens_an_open_dir(self):
        self.p.private.mkdir(parents=True, mode=0o755)
        os.chmod(self.p.private, 0o755)
        mb.ensure_private(self.p)
        self.assertEqual(stat.S_IMODE(self.p.private.stat().st_mode), 0o700)
        self.assertTrue(self.p.cache.is_dir())

    def test_missing_state_gives_defaults(self):
        self.assertEqual(mb.load_state(self.p.state), (mb.default_state(), None))
        self.assertFalse(self.p.state.exists())

    def test_corrupt_state_falls_back_and_names_the_file(self):
        mb.ensure_private(self.p)
        for contenu in ("{not json", '["a list"]', '{"scheme": "https"', "\xff"):
            with self.subTest(contenu=contenu):
                self.p.state.write_text(contenu, encoding="latin-1")
                state, problem = mb.load_state(self.p.state)
                self.assertEqual(state, mb.default_state())
                self.assertIn(str(self.p.state), problem)
                self.assertEqual(
                    self.p.state.read_text(encoding="latin-1"), contenu
                )  # left untouched

    def test_partial_state_is_completed_with_defaults(self):
        mb.ensure_private(self.p)
        self.p.state.write_text(
            json.dumps({"scheme": "http", "ports": {"https": 28443}})
        )
        state, problem = mb.load_state(self.p.state)
        self.assertIsNone(problem)
        self.assertEqual(state["scheme"], "http")
        self.assertEqual(state["ports"], {**mb.PORTS, "https": 28443})
        self.assertTrue(state["auto_reconnect"])

    def test_write_env_refuses_a_path_outside_private_mobile_bench(self):
        user_env = self.racine / "private" / "mobile" / "uiautomator.env"
        for chemin in (
            user_env,
            self.p.private / ".." / "mobile" / "uiautomator.env",
            self.p.private,
            self.p.cache / "bench.env",
        ):
            with self.subTest(chemin=chemin):
                with self.assertRaises(mb.BenchError):
                    mb.write_env(self.p, chemin, {"A": "b"})
        self.assertFalse(user_env.exists())
        self.assertFalse(self.p.cache.exists())

    def test_write_env_is_0600_and_keeps_other_lines(self):
        mb.write_env(self.p, self.p.env, {"BENCH_ADMIN_PASSWD": "one"})
        mb.write_env(self.p, self.p.env, {"BENCH_PEER_PASSWORD": "two"})
        self.assertEqual(stat.S_IMODE(self.p.private.stat().st_mode), 0o700)
        self.assertEqual(stat.S_IMODE(self.p.env.stat().st_mode), 0o600)
        self.assertEqual(
            self.p.env.read_text(),
            "BENCH_ADMIN_PASSWD=one\nBENCH_PEER_PASSWORD=two\n",
        )

    def test_write_env_names_a_damaged_file_and_leaves_it(self):
        mb.ensure_private(self.p)
        self.p.env.write_text("BENCH_ADMIN_PASSWD=one\ntruncated-line\n")
        with self.assertRaises(mb.BenchError) as ctx:
            mb.write_env(self.p, self.p.env, {"BENCH_PEER_PASSWORD": "two"})
        self.assertIn(str(self.p.env), str(ctx.exception))
        self.assertEqual(
            self.p.env.read_text(), "BENCH_ADMIN_PASSWD=one\ntruncated-line\n"
        )

    def test_load_env(self):
        self.assertEqual(mb.load_env(self.p.env), ({}, None))
        mb.write_env(self.p, self.p.env, {"BENCH_ADMIN_PASSWD": "one"})
        self.assertEqual(mb.load_env(self.p.env), ({"BENCH_ADMIN_PASSWD": "one"}, None))
        self.p.env.write_text("BENCH_ADMIN_PASSWD=one\ntruncated-line\n")
        valeurs, problem = mb.load_env(self.p.env)
        self.assertEqual(valeurs, {"BENCH_ADMIN_PASSWD": "one"})
        self.assertIn(str(self.p.env), problem)
        self.p.env.write_bytes(b"\xff\xfe")
        valeurs, problem = mb.load_env(self.p.env)
        self.assertEqual(valeurs, {})
        self.assertIn(str(self.p.env), problem)
        self.assertEqual(self.p.env.read_bytes(), b"\xff\xfe")


class FakeRun:
    """Un `run` à la signature de subprocess.run : il note chaque appel
    (argv, kwargs) et répond par `answer(argv, kwargs)`, qui rend
    (code, stdout) ou None pour (0, "")."""

    def __init__(self, answer=None):
        self.calls = []
        self.answer = answer or (lambda argv, kw: None)

    def __call__(self, argv, **kw):
        self.calls.append((list(argv), kw))
        reponse = self.answer(list(argv), kw)
        code, sortie = reponse if reponse is not None else (0, "")
        vide = b"" if isinstance(sortie, bytes) else ""
        erreur = "boom" if code else vide
        return subprocess.CompletedProcess(argv, code, sortie, erreur)

    @property
    def argvs(self):
        return [argv for argv, _kw in self.calls]

    def sql(self):
        """Le texte SQL de chaque appel à psql, dans l'ordre."""
        return [kw.get("input", "") for argv, kw in self.calls if argv[0] == "psql"]


def fake_db(db_exists=True, key="", fail=(), installed=mb.MODULES):
    """Un PostgreSQL de papier : pg_database répond `db_exists`, la clé
    posée vaut `key`, ir_module_module rend `installed` ; une commande dont
    argv[0] est dans `fail` sort en 1, odoo-bin s'y nommant « install » ou
    « shell »."""

    def answer(argv, kw):
        nom = argv[0]
        if len(argv) > 2 and argv[1].endswith("odoo-bin"):
            nom = "shell" if argv[2] == "shell" else "install"
        if nom in fail:
            return 1, ""
        if nom == "psql":
            sql = kw.get("input", "")
            if "shobj_description" in sql:
                return 0, key
            if "FROM pg_database" in sql:
                return 0, "1" if db_exists else ""
            if "FROM ir_module_module" in sql:
                return 0, "\n".join(installed)
        return None

    return FakeRun(answer)


def tar_bytes(fichiers):
    """Une archive tar en mémoire de {chemin: contenu}."""
    tampon = io.BytesIO()
    with tarfile.open(fileobj=tampon, mode="w") as tar:
        for chemin, contenu in fichiers.items():
            donnees = contenu.encode("utf-8")
            info = tarfile.TarInfo(chemin)
            info.size = len(donnees)
            tar.addfile(info, io.BytesIO(donnees))
    return tampon.getvalue()


SHA = "c9d42c8" + "0" * 33
SECRETS = {
    "BENCH_ADMIN_PASSWD": "a" * 32,
    "BENCH_PHONE_PASSWORD": "p" * 32,
    "BENCH_PEER_PASSWORD": "q" * 32,
    "BENCH_EMU_PASSWORD": "e" * 32,
    "BENCH_CALLPEER_TOKEN": "t" * 32,
}


class TestServerDb(Base):
    def git_answer(
        self, manifest="{'version': '18.0.1.6.0'}", archive=b"", ref_ok=True
    ):
        def answer(argv, kw):
            if argv[:1] != ["git"]:
                return None
            if "log" in argv:
                return (0, f"{SHA}\x00[FIX] chat: x\n") if ref_ok else (128, "")
            if "show" in argv:
                return (0, manifest) if manifest is not None else (128, "")
            if "archive" in argv:
                return 0, archive
            return None

        return FakeRun(answer)

    # ── Suppressions ─────────────────────────────────────────────────────

    def test_drop_refuses_any_other_name_before_running_anything(self):
        run = FakeRun()
        for nom in ("postgres", "mobile_bench_x", ""):
            with self.assertRaises(ValueError):
                srv.drop(self.p, nom, run=run)
            with self.assertRaises(ValueError):
                srv.terminate(nom, run=run)
        self.assertEqual(run.calls, [])

    def test_drop_terminates_drops_and_removes_the_filestore(self):
        filestore = self.p.data / "filestore" / "mobile_bench"
        filestore.mkdir(parents=True)
        voisin = self.p.data / "filestore" / "mobile_bench_tpl"
        voisin.mkdir()
        run = FakeRun()
        srv.drop(self.p, "mobile_bench", run=run)
        self.assertIn("pg_terminate_backend", run.sql()[0])
        self.assertEqual(run.argvs[-1], ["dropdb", "--if-exists", "mobile_bench"])
        self.assertFalse(filestore.exists())
        self.assertTrue(voisin.exists())

    def test_failed_dropdb_keeps_the_filestore(self):
        filestore = self.p.data / "filestore" / "mobile_bench"
        filestore.mkdir(parents=True)
        run = FakeRun(lambda argv, kw: (1, "") if argv[0] == "dropdb" else None)
        with self.assertRaises(mb.BenchError):
            srv.drop(self.p, "mobile_bench", run=run)
        self.assertTrue(filestore.exists())

    # ── Source du module ─────────────────────────────────────────────────

    def test_fetch_runs_exactly_the_https_remote_fetch(self):
        run = FakeRun(lambda argv, kw: (0, "From https://example.com/x\n"))
        ok, sortie = srv.fetch_module(Path("repo"), run=run)
        self.assertEqual(
            run.argvs, [["git", "-C", "repo", "fetch", "ERPLibre", "18.0_mobile_chat"]]
        )
        self.assertTrue(ok)
        self.assertIn("example.com", sortie)
        interdits = ("checkout", "merge", "reset", "pull")
        self.assertFalse(any(a in interdits for c in run.argvs for a in c))

    def test_failed_fetch_returns_false_and_the_output(self):
        run = FakeRun(lambda argv, kw: (1, "fatal: unable to access\n"))
        ok, sortie = srv.fetch_module(Path("repo"), run=run)
        self.assertFalse(ok)
        self.assertIn("unable to access", sortie)
        self.assertIn("boom", sortie)

    def test_module_source_reads_sha_subject_and_manifest_version(self):
        run = self.git_answer()
        source = srv.module_source(Path("repo"), run=run)
        self.assertEqual(source, mb.ModuleSource(SHA, "[FIX] chat: x", "18.0.1.6.0"))
        self.assertIn("ERPLibre/18.0_mobile_chat", run.argvs[0])
        self.assertIn(f"{SHA}:erplibre_mobile_chat/__manifest__.py", run.argvs[1])

    def test_module_source_is_none_without_the_ref_or_the_module(self):
        self.assertIsNone(
            srv.module_source(Path("repo"), run=self.git_answer(ref_ok=False))
        )
        self.assertIsNone(
            srv.module_source(Path("repo"), run=self.git_answer(manifest=None))
        )

    def test_module_source_keeps_an_unreadable_version_empty(self):
        source = srv.module_source(Path("repo"), run=self.git_answer(manifest="{oops"))
        self.assertEqual(source.version, "")

    def test_module_source_refuses_a_ref_that_reads_as_an_option(self):
        run = FakeRun()
        with self.assertRaises(mb.BenchError):
            srv.module_source(Path("repo"), "--output=x", run=run)
        self.assertEqual(run.calls, [])

    def test_export_extracts_into_addons_extra_from_a_real_tar(self):
        ancien = self.p.addons_extra / "erplibre_mobile_chat" / "old.py"
        ancien.parent.mkdir(parents=True)
        ancien.write_text("old")
        archive = tar_bytes(
            {
                "erplibre_mobile_chat/__manifest__.py": "{'version': '18.0.1.6.0'}",
                "erplibre_mobile_chat/models/chat.py": "x = 1\n",
            }
        )
        run = self.git_answer(archive=archive)
        source = srv.export_module(self.p, Path("repo"), run=run)
        self.assertEqual(source.sha, SHA)
        module = self.p.addons_extra / "erplibre_mobile_chat"
        self.assertEqual((module / "models" / "chat.py").read_text(), "x = 1\n")
        self.assertFalse(ancien.exists())
        archive_argv = next(a for a in run.argvs if "archive" in a)
        self.assertEqual(
            archive_argv[-3:], ["--format=tar", SHA, "erplibre_mobile_chat"]
        )
        # Ni dossier temporaire ni ancienne copie ne restent dans le cache
        self.assertEqual(
            sorted(x.name for x in self.p.cache.iterdir()), ["addons_extra"]
        )

    def test_export_without_the_ref_names_the_fetch_command(self):
        with self.assertRaises(mb.BenchError) as e:
            srv.export_module(self.p, Path("repo"), run=self.git_answer(ref_ok=False))
        self.assertIn("git -C repo fetch ERPLibre 18.0_mobile_chat", str(e.exception))

    def test_export_refuses_an_archive_leaving_its_folder_and_keeps_the_module(self):
        ancien = self.p.addons_extra / "erplibre_mobile_chat" / "__manifest__.py"
        ancien.parent.mkdir(parents=True)
        ancien.write_text("{}")
        archive = tar_bytes(
            {
                "erplibre_mobile_chat/__manifest__.py": "{}",
                "../../evil.py": "x",
            }
        )
        with self.assertRaises(mb.BenchError):
            srv.export_module(
                self.p, Path("repo"), run=self.git_answer(archive=archive)
            )
        self.assertTrue(ancien.exists())
        self.assertFalse((self.racine / "evil.py").exists())
        self.assertFalse((self.p.root / "cache" / "evil.py").exists())
        self.assertEqual(
            sorted(x.name for x in self.p.cache.iterdir()), ["addons_extra"]
        )

    def test_export_failing_swap_puts_the_old_module_back(self):
        ancien = self.p.addons_extra / "erplibre_mobile_chat" / "__manifest__.py"
        ancien.parent.mkdir(parents=True)
        ancien.write_text("{'version': 'old'}")
        archive = tar_bytes({"erplibre_mobile_chat/__manifest__.py": "{}"})
        renommer = Path.rename

        def rename(soi, cible):
            if soi.name == "erplibre_mobile_chat" and ".export-" in str(soi):
                raise OSError("rename failed")
            return renommer(soi, cible)

        with mock.patch.object(Path, "rename", rename):
            with self.assertRaises(OSError):
                srv.export_module(
                    self.p, Path("repo"), run=self.git_answer(archive=archive)
                )
        self.assertEqual(ancien.read_text(), "{'version': 'old'}")
        self.assertEqual(
            sorted(x.name for x in self.p.cache.iterdir()), ["addons_extra"]
        )

    def test_export_refuses_an_archive_without_the_manifest(self):
        archive = tar_bytes({"erplibre_mobile_chat/README.md": "x"})
        with self.assertRaises(mb.BenchError):
            srv.export_module(
                self.p, Path("repo"), run=self.git_answer(archive=archive)
            )
        self.assertFalse((self.p.addons_extra / "erplibre_mobile_chat").exists())

    # ── Gabarit ──────────────────────────────────────────────────────────

    def test_template_without_key_is_stale(self):
        self.assertEqual(
            srv.template_state(self.p, "k", run=fake_db(db_exists=True, key="")),
            "stale",
        )
        self.assertEqual(
            srv.template_state(self.p, "k", run=fake_db(db_exists=False)), "missing"
        )
        self.assertEqual(
            srv.template_state(self.p, "k", run=fake_db(db_exists=True, key="k")), "ok"
        )
        self.assertEqual(
            srv.template_state(self.p, "k", run=fake_db(db_exists=True, key="j")),
            "stale",
        )
        # Une clé attendue vide ne valide jamais un gabarit sans clé
        self.assertEqual(
            srv.template_state(self.p, "", run=fake_db(db_exists=True, key="")), "stale"
        )

    def write_conf(self, export=True):
        """odoo.conf et, avec `export`, le manifeste du module exporté."""
        self.p.odoo_conf.parent.mkdir(parents=True)
        self.p.odoo_conf.write_text("[options]\n")
        if export:
            module = self.p.addons_extra / "erplibre_mobile_chat"
            module.mkdir(parents=True)
            (module / "__manifest__.py").write_text("{'version': '18.0.1.6.0'}")

    def test_build_template_writes_the_key_last(self):
        self.write_conf()
        run = fake_db()
        srv.build_template(
            self.p,
            Path("/venv/bin/python"),
            SECRETS,
            "https://192.0.2.10:18443",
            "mobile_bench:k",
            run=run,
            log=lambda *a: None,
            stun_uri="192.0.2.10:3478",
        )
        argvs = run.argvs
        self.assertEqual(argvs[1], ["dropdb", "--if-exists", "mobile_bench_tpl"])
        odoo_bin = str(self.racine / "odoo18.0" / "odoo" / "odoo-bin")
        self.assertEqual(
            argvs[2],
            [
                "/venv/bin/python",
                odoo_bin,
                "-c",
                str(self.p.odoo_conf),
                "-d",
                "mobile_bench_tpl",
                "-i",
                "mail,project,crm,erplibre_mobile_chat",
                "--without-demo=all",
                "--stop-after-init",
            ],
        )
        self.assertEqual(argvs[3][0], "psql")
        self.assertIn("-d", argvs[3])
        self.assertEqual(argvs[3][argvs[3].index("-d") + 1], "mobile_bench_tpl")
        self.assertIn("FROM ir_module_module", run.calls[3][1]["input"])
        self.assertIn("modules=mail,project,crm,erplibre_mobile_chat", argvs[3])
        self.assertEqual(argvs[4][:3], ["/venv/bin/python", odoo_bin, "shell"])
        shell = run.calls[4][1]
        self.assertEqual(shell["input"], srv.POST_INSTALL)
        self.assertEqual(shell["env"]["BENCH_PHONE_PASSWORD"], "p" * 32)
        self.assertEqual(shell["env"]["BENCH_PEER_PASSWORD"], "q" * 32)
        self.assertEqual(shell["env"]["BENCH_BASE_URL"], "https://192.0.2.10:18443")
        self.assertEqual(shell["env"]["BENCH_STUN_URI"], "192.0.2.10:3478")
        dernier_argv, dernier_kw = run.calls[-1]
        self.assertEqual(dernier_argv[0], "psql")
        self.assertIn("COMMENT ON DATABASE", dernier_kw["input"])
        self.assertIn("key=mobile_bench:k", dernier_argv)
        self.assertNotIn("mobile_bench:k", dernier_kw["input"])

    def test_failed_install_never_writes_the_key_and_shows_the_log_tail(self):
        self.write_conf()
        self.p.log.mkdir(parents=True)
        (self.p.log / "odoo.log").write_text(
            "".join(f"line {i}\n" for i in range(1, 51))
        )
        run = fake_db(fail=("install",))
        with self.assertRaises(mb.BenchError) as e:
            srv.build_template(
                self.p,
                Path("py"),
                SECRETS,
                "u",
                "mobile_bench:k",
                run=run,
                log=lambda *a: None,
                stun_uri="s",
            )
        self.assertIn("line 50", str(e.exception))
        self.assertIn("line 11\n", str(e.exception))
        self.assertNotIn("line 10\n", str(e.exception))
        self.assertFalse(any("COMMENT" in sql for sql in run.sql()))
        self.assertFalse(any("shell" in argv for argv in run.argvs))

    def test_install_exiting_0_without_the_module_never_writes_the_key(self):
        # Odoo ignore un module absent de l'addons_path et sort en 0
        self.write_conf()
        run = fake_db(installed=("mail", "project", "crm"))
        with self.assertRaises(mb.BenchError) as e:
            srv.build_template(
                self.p,
                Path("py"),
                SECRETS,
                "u",
                "mobile_bench:k",
                run=run,
                log=lambda *a: None,
                stun_uri="s",
            )
        self.assertIn("erplibre_mobile_chat", str(e.exception))
        # Le message cite le journal sous la racine temporaire : la retirer
        # empêche « crm » de se trouver dans un nom de dossier aléatoire.
        message = str(e.exception).replace(str(self.racine), "")
        self.assertNotIn("crm", message)
        self.assertFalse(any("COMMENT" in sql for sql in run.sql()))
        self.assertFalse(any("shell" in argv for argv in run.argvs))

    def test_build_template_needs_the_exported_module(self):
        self.write_conf(export=False)
        run = fake_db()
        with self.assertRaises(mb.BenchError) as e:
            srv.build_template(
                self.p,
                Path("py"),
                SECRETS,
                "u",
                "mobile_bench:k",
                run=run,
                log=lambda *a: None,
                stun_uri="s",
            )
        self.assertIn("__manifest__.py", str(e.exception))
        self.assertEqual(run.calls, [])

    def test_failed_post_install_never_writes_the_key(self):
        self.write_conf()
        run = fake_db(fail=("shell",))
        with self.assertRaises(mb.BenchError):
            srv.build_template(
                self.p,
                Path("py"),
                SECRETS,
                "u",
                "mobile_bench:k",
                run=run,
                log=lambda *a: None,
                stun_uri="s",
            )
        self.assertFalse(any("COMMENT" in sql for sql in run.sql()))

    def test_post_install_traceback_with_exit_0_still_fails(self):
        self.write_conf()

        def answer(argv, kw):
            if "shell" in argv:
                return 0, "Traceback (most recent call last):\n  KeyError\n"
            if "FROM ir_module_module" in kw.get("input", ""):
                return 0, "\n".join(mb.MODULES)
            return None

        run = FakeRun(answer)
        with self.assertRaises(mb.BenchError) as e:
            srv.build_template(
                self.p,
                Path("py"),
                SECRETS,
                "u",
                "mobile_bench:k",
                run=run,
                log=lambda *a: None,
                stun_uri="s",
            )
        self.assertIn("KeyError", str(e.exception))
        self.assertFalse(any("COMMENT" in sql for sql in run.sql()))

    def test_build_template_needs_the_conf_and_a_key(self):
        run = FakeRun()
        with self.assertRaises(mb.BenchError):
            srv.build_template(
                self.p,
                Path("py"),
                SECRETS,
                "u",
                "mobile_bench:k",
                run=run,
                log=lambda *a: None,
                stun_uri="s",
            )
        self.write_conf()
        with self.assertRaises(ValueError):
            srv.build_template(
                self.p,
                Path("py"),
                SECRETS,
                "u",
                "",
                run=run,
                log=lambda *a: None,
                stun_uri="s",
            )
        self.assertEqual(run.calls, [])

    def test_post_install_carries_no_secret_and_compiles(self):
        compile(srv.POST_INSTALL, "post_install", "exec")
        for nom in (
            *mb.USERS,
            mb.CHANNEL,
            mb.PROJECT,
            "BENCH_PHONE_PASSWORD",
            "BENCH_PEER_PASSWORD",
            "BENCH_BASE_URL",
            "BENCH_STUN_URI",
            "get_web_push_vapid_public_key",
            "web.base.url.freeze",
            "env.cr.commit()",
        ):
            self.assertIn(nom, srv.POST_INSTALL)
        for valeur in SECRETS.values():
            self.assertNotIn(valeur, srv.POST_INSTALL)

    def test_post_install_creates_the_call_conversations(self):
        script = srv.POST_INSTALL
        for nom in (
            "bench_emu",
            "BENCH_EMU_PASSWORD",
            mb.CHANNEL_PUBLIC,
            "channel_create(",
            "add_members(",
        ):
            self.assertIn(nom, script)
        self.assertEqual("Bench channel", mb.CHANNEL_PUBLIC)
        # Deux conversations directes : téléphone–pair et pair–émulateur.
        self.assertEqual(2, script.count("channel_get("))
        # « Bench chat » compte ses trois membres, et le script le vérifie.
        self.assertIn("emu.partner_id.id", script)
        self.assertRegex(
            script,
            r"attendus = \{\s*telephone\.partner_id\.id,\s*pair\.partner_id\.id,"
            r"\s*emu\.partner_id\.id,?\s*\}",
        )
        self.assertIn('!= "channel"', script)

    def test_build_template_passes_the_emu_password(self):
        self.write_conf()
        run = fake_db()
        srv.build_template(
            self.p,
            Path("/venv/bin/python"),
            SECRETS,
            "https://192.0.2.10:18443",
            "mobile_bench:k",
            run=run,
            log=lambda *a: None,
            stun_uri="192.0.2.10:3478",
        )
        shell = next(kw for a, kw in run.calls if "shell" in a)
        self.assertEqual("e" * 32, shell["env"]["BENCH_EMU_PASSWORD"])
        for argv in run.argvs:
            self.assertFalse(any("e" * 32 in a for a in argv), argv)

    # ── Copie ────────────────────────────────────────────────────────────

    def test_copy_template_copies_the_db_and_filestore_with_a_new_uuid(self):
        source = self.p.data / "filestore" / "mobile_bench_tpl" / "ab"
        source.mkdir(parents=True)
        (source / "f").write_text("x")
        run = fake_db(db_exists=False)
        srv.copy_template(self.p, run=run)
        self.assertIn(
            [
                "createdb",
                "-T",
                "mobile_bench_tpl",
                "--strategy=file_copy",
                "mobile_bench",
            ],
            run.argvs,
        )
        self.assertEqual(
            (self.p.data / "filestore" / "mobile_bench" / "ab" / "f").read_text(), "x"
        )
        uuid_calls = [
            (a, kw) for a, kw in run.calls if "database.uuid" in kw.get("input", "")
        ]
        self.assertEqual(len(uuid_calls), 1)
        argv, _kw = uuid_calls[0]
        self.assertEqual(argv[argv.index("-d") + 1], "mobile_bench")
        self.assertTrue(any(a.startswith("uuid=") for a in argv))
        # La marque de fin s'écrit en dernier
        self.assertIn("COMMENT ON DATABASE", run.calls[-1][1]["input"])
        self.assertIn(f"mark={srv.COPY_MARK}", run.calls[-1][0])

    def test_copy_template_refuses_an_existing_copy_and_touches_nothing(self):
        filestore = self.p.data / "filestore" / "mobile_bench"
        filestore.mkdir(parents=True)
        run = fake_db(db_exists=True)
        with self.assertRaises(mb.BenchError):
            srv.copy_template(self.p, run=run)
        self.assertTrue(filestore.exists())
        self.assertFalse(any(a[0] in ("createdb", "dropdb") for a in run.argvs))

    def test_copy_template_failure_after_createdb_drops_the_half_copy(self):
        (self.p.data / "filestore" / "mobile_bench_tpl").mkdir(parents=True)
        run = fake_db(db_exists=False)
        with mock.patch.object(
            srv.shutil, "copytree", side_effect=OSError("disk full")
        ):
            with self.assertRaises(OSError):
                srv.copy_template(self.p, run=run)
        argvs = run.argvs
        creation = argvs.index(
            [
                "createdb",
                "-T",
                "mobile_bench_tpl",
                "--strategy=file_copy",
                "mobile_bench",
            ]
        )
        self.assertIn(["dropdb", "--if-exists", "mobile_bench"], argvs[creation:])
        self.assertFalse(any(srv.COPY_MARK in " ".join(a) for a in argvs))

    def test_copy_template_interrupted_drops_the_half_copy(self):
        def answer(argv, kw):
            if "database.uuid" in kw.get("input", ""):
                raise KeyboardInterrupt
            if "FROM pg_database" in kw.get("input", ""):
                return 0, ""
            return None

        run = FakeRun(answer)
        with self.assertRaises(KeyboardInterrupt):
            srv.copy_template(self.p, run=run)
        self.assertEqual(run.argvs[-1], ["dropdb", "--if-exists", "mobile_bench"])

    def test_copy_state_needs_the_mark(self):
        self.assertEqual(srv.copy_state(run=fake_db(db_exists=False)), "missing")
        self.assertEqual(srv.copy_state(run=fake_db(db_exists=True, key="")), "partial")
        self.assertEqual(
            srv.copy_state(run=fake_db(db_exists=True, key=srv.COPY_MARK)), "ok"
        )

    # ── psql ─────────────────────────────────────────────────────────────

    def test_set_base_url_passes_the_url_as_a_psql_variable(self):
        url = "https://192.0.2.10:18443'; DROP"
        run = FakeRun()
        srv.set_base_url(url, run=run)
        argv, kw = run.calls[0]
        self.assertEqual(argv[argv.index(f"url={url}") - 1], "-v")
        self.assertEqual(argv[argv.index("-d") + 1], "mobile_bench")
        self.assertNotIn(url, kw["input"])
        self.assertIn(":'url'", kw["input"])
        self.assertNotIn("-c", argv)

    def test_set_base_url_signals_the_cache_of_a_running_odoo(self):
        run = FakeRun()
        srv.set_base_url("http://192.0.2.10:18069", run=run)
        self.assertEqual(1, len(run.calls))
        sql = run.calls[0][1]["input"]
        mise_a_jour = sql.index("UPDATE ir_config_parameter")
        signal = sql.index("nextval(")
        self.assertLess(mise_a_jour, signal)
        self.assertIn("'base_cache_signaling_default'", sql[signal:])

    def test_psql_raises_on_failure_with_its_error(self):
        run = FakeRun(lambda argv, kw: (1, ""))
        with self.assertRaises(mb.BenchError) as e:
            srv.psql("SELECT 1", run=run)
        self.assertIn("boom", str(e.exception))
        self.assertEqual(
            run.argvs[0][:7], ["psql", "-X", "-A", "-t", "-q", "-v", "ON_ERROR_STOP=1"]
        )

    def test_db_exists_and_key_on(self):
        self.assertTrue(srv.db_exists("mobile_bench", run=fake_db(db_exists=True)))
        self.assertFalse(srv.db_exists("mobile_bench", run=fake_db(db_exists=False)))
        self.assertEqual(srv.key_on("mobile_bench_tpl", run=fake_db(key="k")), "k")


class FakePopen:
    """Un `popen` à la signature de subprocess.Popen : il note (argv,
    kwargs), appelle `on_call(argv, kw)` s'il y en a un, et rend un objet
    dont `pid` vaut `pid`."""

    def __init__(self, pid=4242, on_call=None):
        self.calls = []
        self.pid = pid
        self.on_call = on_call

    def __call__(self, argv, **kw):
        self.calls.append((list(argv), kw))
        if self.on_call is not None:
            self.on_call(argv, kw)
        return mock.Mock(pid=self.pid)


class FakeOpener:
    """Un `opener` à la signature de urlopen : il note chaque Request et
    rend `body` (bytes), ou lève `error`."""

    def __init__(self, body=b"", error=None):
        self.requests = []
        self.body = body
        self.error = error

    def __call__(self, request, timeout=None):
        self.requests.append((request, timeout))
        if self.error is not None:
            raise self.error
        return io.BytesIO(self.body)


def version_info(major):
    return json.dumps(
        {"jsonrpc": "2.0", "id": None, "result": {"server_version_info": [major, 0]}}
    ).encode()


class TestServerProcess(Base):
    def setUp(self):
        super().setUp()
        self.p.run.mkdir(parents=True)
        self.proc = self.racine / "proc"
        self.proc.mkdir()
        self.bench_cmdline = "\0".join(
            ["/venv/bin/python", *srv.odoo_marker(self.p)]
        ).encode()

    def fake_proc(self, processus):
        """Pose /proc/<pid>/cmdline sous la racine de test ; rend son
        chemin."""
        for pid, cmdline in processus.items():
            (self.proc / str(pid)).mkdir(exist_ok=True)
            (self.proc / str(pid) / "cmdline").write_bytes(cmdline)
        return self.proc

    def pidfile(self, contenu="4242"):
        fichier = self.p.run / "odoo.pid"
        fichier.write_text(contenu)
        return fichier

    # ── Adoption ─────────────────────────────────────────────────────────

    def test_adopt_refuses_a_live_pid_running_something_else(self):
        fichier = self.pidfile()
        proc = self.fake_proc({4242: b"/usr/bin/vim\x00notes"})
        sante = mock.Mock(return_value=True)
        self.assertIsNone(
            srv.adopt("odoo", self.p, str(self.p.odoo_conf), health=sante, proc=proc)
        )
        self.assertFalse(fichier.exists())
        sante.assert_not_called()

    def test_adopt_needs_every_marker_as_a_whole_argument(self):
        # Un éditeur ouvert sur la conf du banc la nomme, sans odoo-bin.
        fichier = self.pidfile()
        conf = str(self.p.odoo_conf).encode()
        proc = self.fake_proc({4242: b"vim\x00" + conf})
        self.assertIsNone(
            srv.adopt("odoo", self.p, srv.odoo_marker(self.p), lambda: True, proc=proc)
        )
        self.assertFalse(fichier.exists())
        # Un argument qui ne fait que contenir le chemin ne compte pas non plus.
        self.pidfile()
        self.fake_proc({4242: b"python\x00" + conf + b".bak"})
        self.assertIsNone(
            srv.adopt("odoo", self.p, str(self.p.odoo_conf), lambda: True, proc=proc)
        )

    def test_adopt_requires_the_health_check(self):
        fichier = self.pidfile()
        proc = self.fake_proc({4242: self.bench_cmdline})
        self.assertIsNone(
            srv.adopt("odoo", self.p, srv.odoo_marker(self.p), lambda: False, proc=proc)
        )
        # Le processus est bien celui du banc : son pidfile reste, pour que
        # stop puisse encore l'arrêter.
        self.assertEqual(fichier.read_text(), "4242")

    def test_adopt_takes_a_bench_pid_that_answers(self):
        self.pidfile("4242\n")
        proc = self.fake_proc({4242: self.bench_cmdline})
        self.assertEqual(
            srv.adopt("odoo", self.p, srv.odoo_marker(self.p), lambda: True, proc=proc),
            4242,
        )

    def test_adopt_drops_the_pidfile_of_a_dead_or_unreadable_pid(self):
        sante = mock.Mock(return_value=True)
        for contenu in ("4242", "", "abc", "0", "1", "-5"):
            fichier = self.pidfile(contenu)
            self.assertIsNone(
                srv.adopt("odoo", self.p, "x", health=sante, proc=self.proc),
                contenu,
            )
            self.assertFalse(fichier.exists(), contenu)
        sante.assert_not_called()

    def test_adopt_without_a_pidfile_is_none(self):
        self.assertIsNone(srv.adopt("odoo", self.p, "x", lambda: True, proc=self.proc))

    # ── Arrêt ────────────────────────────────────────────────────────────

    def test_stop_never_signals_without_a_pidfile(self):
        kill = mock.Mock()
        srv.stop("odoo", self.p, "x", kill=kill, proc=self.proc, sleep=mock.Mock())
        kill.assert_not_called()

    def test_stop_never_signals_a_pid_that_is_not_the_bench(self):
        for contenu, processus in (
            ("4242", {4242: b"/usr/bin/vim\x00notes"}),
            ("4242", {}),
            ("0", {}),
            ("-1", {}),
        ):
            fichier = self.pidfile(contenu)
            kill = mock.Mock()
            proc = self.fake_proc(processus)
            srv.stop("odoo", self.p, srv.odoo_marker(self.p), kill=kill, proc=proc)
            kill.assert_not_called()
            self.assertFalse(fichier.exists())

    def test_stop_terms_the_group_and_returns_once_it_is_gone(self):
        fichier = self.pidfile()
        proc = self.fake_proc({4242: self.bench_cmdline})
        signaux = []

        def kill(pid, signal_):
            signaux.append((pid, signal_))
            (proc / "4242" / "cmdline").write_bytes(b"")  # zombie, puis rien

        srv.stop(
            "odoo",
            self.p,
            srv.odoo_marker(self.p),
            kill=kill,
            proc=proc,
            sleep=mock.Mock(),
        )
        self.assertEqual(signaux, [(4242, srv.signal.SIGTERM)])
        self.assertFalse(fichier.exists())

    def test_stop_kills_after_the_grace_period(self):
        fichier = self.pidfile()
        proc = self.fake_proc({4242: self.bench_cmdline})
        kill = mock.Mock()
        sleep = mock.Mock()
        srv.stop(
            "odoo",
            self.p,
            srv.odoo_marker(self.p),
            kill=kill,
            proc=proc,
            sleep=sleep,
            grace=1.0,
        )
        self.assertEqual(
            kill.call_args_list,
            [mock.call(4242, srv.signal.SIGTERM), mock.call(4242, srv.signal.SIGKILL)],
        )
        self.assertAlmostEqual(sum(c.args[0] for c in sleep.call_args_list), 1.0)
        self.assertFalse(fichier.exists())

    # ── Lancement ────────────────────────────────────────────────────────

    def test_spawn_starts_a_new_session_and_writes_the_pidfile(self):
        popen = FakePopen(pid=4242)
        env = {"A": "b"}
        pid = srv.spawn(
            "odoo", ["python", Path("odoo-bin")], self.p, popen=popen, env=env
        )
        self.assertEqual(pid, 4242)
        argv, kw = popen.calls[0]
        self.assertEqual(argv, ["python", "odoo-bin"])
        self.assertIs(kw["start_new_session"], True)
        self.assertEqual(kw["stdout"].name, str(self.p.log / "odoo.out"))
        self.assertEqual(kw["stderr"], subprocess.STDOUT)
        self.assertEqual(kw["stdin"], subprocess.DEVNULL)
        self.assertIs(kw["env"], env)
        self.assertEqual((self.p.run / "odoo.pid").read_text().strip(), "4242")

    def test_spawn_refuses_a_name_that_leaves_the_run_dir(self):
        popen = FakePopen()
        for nom in ("../odoo", "a/b", "", "Odoo"):
            with self.assertRaises(ValueError):
                srv.spawn(nom, ["true"], self.p, popen=popen)
        self.assertEqual(popen.calls, [])

    def test_odoo_argv(self):
        self.assertEqual(
            srv.odoo_argv(self.p, Path("/venv/bin/python")),
            [
                "/venv/bin/python",
                str(self.racine / "odoo18.0" / "odoo" / "odoo-bin"),
                "-c",
                str(self.p.odoo_conf),
            ],
        )

    # ── Santé et ports ───────────────────────────────────────────────────

    def test_health_odoo_wants_odoo_18_to_answer(self):
        opener = FakeOpener(version_info(18))
        self.assertTrue(srv.health_odoo("http://127.0.0.1:18069", opener=opener))
        requete, delai = opener.requests[0]
        self.assertEqual(
            requete.full_url, "http://127.0.0.1:18069/web/webclient/version_info"
        )
        self.assertEqual(requete.get_method(), "POST")
        self.assertEqual(delai, 2.0)
        self.assertFalse(
            srv.health_odoo("http://x", opener=FakeOpener(version_info(17)))
        )
        self.assertFalse(srv.health_odoo("http://x", opener=FakeOpener(b"<html>")))
        erreur = srv.urllib.error.URLError("refused")
        self.assertFalse(srv.health_odoo("http://x", opener=FakeOpener(error=erreur)))

    def test_port_owner_parses_ss_output(self):
        out = 'LISTEN 0 128 127.0.0.1:18069 0.0.0.0:* users:(("python3",pid=77,fd=5))\n'
        run = FakeRun(lambda argv, kw: (0, out))
        self.assertEqual(srv.port_owner(18069, run=run), "python3 (pid 77)")
        self.assertIn("sport = :18069", run.argvs[0])

    def test_port_owner_without_listener_or_without_process_info(self):
        self.assertIsNone(srv.port_owner(18069, run=FakeRun()))
        cache = "LISTEN 0 128 0.0.0.0:18069 0.0.0.0:*\n"
        self.assertEqual(
            srv.port_owner(18069, run=FakeRun(lambda a, k: (0, cache))),
            "unknown process",
        )

    def test_next_free_port_skips_busy_ports(self):
        occupes = {18069, 18070}
        self.assertEqual(srv.next_free_port(18069, lambda p: p not in occupes), 18071)
        with self.assertRaises(mb.BenchError):
            srv.next_free_port(18069, lambda p: False)

    # ── start_odoo ───────────────────────────────────────────────────────

    def start(self, **kw):
        defaut = dict(
            secrets=SECRETS,
            ports=mb.PORTS,
            run=FakeRun(),
            popen=FakePopen(),
            proc=self.fake_proc({4242: self.bench_cmdline}),
            health=lambda: True,
            is_free=lambda port: True,
            kill=mock.Mock(),
            sleep=mock.Mock(),
            db_user="u",
        )
        defaut.update(kw)
        return srv.start_odoo(self.p, Path("/venv/bin/python"), **defaut)

    def test_conf_is_written_0600_before_odoo_starts(self):
        vu = {}

        def on_call(argv, kw):
            vu["mode"] = stat.S_IMODE(self.p.odoo_conf.stat().st_mode)
            vu["conf"] = self.p.odoo_conf.read_text()

        popen = FakePopen(on_call=on_call)
        self.assertEqual(self.start(popen=popen), 4242)
        self.assertEqual(vu["mode"], 0o600)
        self.assertIn("admin_passwd = " + "a" * 32, vu["conf"].splitlines())
        self.assertIn("http_port = 18069", vu["conf"].splitlines())
        self.assertEqual(
            popen.calls[0][0], srv.odoo_argv(self.p, Path("/venv/bin/python"))
        )
        self.assertNotIn("REQUESTS_CA_BUNDLE", popen.calls[0][1]["env"])

    def test_start_odoo_hands_the_ca_bundle_to_requests(self):
        self.p.ca_bundle.parent.mkdir(parents=True, exist_ok=True)
        self.p.ca_bundle.write_text("pem")
        popen = FakePopen()
        self.start(popen=popen)
        self.assertEqual(
            popen.calls[0][1]["env"]["REQUESTS_CA_BUNDLE"], str(self.p.ca_bundle)
        )

    def test_start_odoo_adopts_a_bench_odoo_that_answers(self):
        self.pidfile()
        popen = FakePopen()
        self.assertEqual(self.start(popen=popen), 4242)
        self.assertEqual(popen.calls, [])

    def test_start_odoo_names_the_port_owner_and_the_next_free_port(self):
        out = 'LISTEN 0 128 127.0.0.1:18069 0.0.0.0:* users:(("python3",pid=77,fd=5))\n'
        popen = FakePopen()
        with self.assertRaises(mb.BenchError) as e:
            self.start(
                popen=popen,
                run=FakeRun(lambda argv, kw: (0, out)),
                is_free=lambda port: port != 18069,
            )
        self.assertIn("python3 (pid 77)", str(e.exception))
        self.assertIn("18070", str(e.exception))
        self.assertEqual(popen.calls, [])

    def test_start_odoo_that_exits_reports_the_log_tail(self):
        self.p.log.mkdir(parents=True)
        (self.p.log / "odoo.log").write_text("ligne\n" * 50 + "FATAL: role missing\n")
        popen = FakePopen(pid=5151)  # aucun /proc/5151 : sorti aussitôt
        with self.assertRaises(mb.BenchError) as e:
            self.start(popen=popen, health=lambda: False)
        self.assertIn("FATAL: role missing", str(e.exception))
        self.assertLessEqual(str(e.exception).count("ligne"), srv.LOG_TAIL)
        self.assertFalse((self.p.run / "odoo.pid").exists())

    def test_start_odoo_that_never_answers_is_stopped(self):
        kill = mock.Mock()
        with self.assertRaises(mb.BenchError):
            self.start(health=lambda: False, kill=kill, wait=1.0)
        self.assertIn(mock.call(4242, srv.signal.SIGTERM), kill.call_args_list)
        self.assertFalse((self.p.run / "odoo.pid").exists())

    def test_stop_odoo_uses_the_odoo_marker(self):
        self.pidfile()
        proc = self.fake_proc({4242: b"/usr/bin/vim\x00notes"})
        kill = mock.Mock()
        srv.stop_odoo(self.p, kill=kill, proc=proc)
        kill.assert_not_called()


class CountingPopen(FakePopen):
    """Un FakePopen dont chaque lancement reçoit le pid suivant."""

    def __call__(self, argv, **kw):
        processus = super().__call__(argv, **kw)
        self.pid += 1
        return processus


class TestTls(Base):
    LAN = "192.0.2.10"

    def setUp(self):
        super().setUp()
        self.proc = self.racine / "proc"
        self.proc.mkdir()

    def poser_certificat(self):
        """Un certificat serveur factice, là où le banc le lit."""
        self.p.tls_server.mkdir(parents=True)
        for nom in ("server.crt", "server.key"):
            (self.p.tls_server / nom).write_text("factice")

    def vivant(self, argv_par_pid):
        """Pose /proc/<pid>/cmdline pour chaque argv lancé."""
        for pid, argv in argv_par_pid.items():
            (self.proc / str(pid)).mkdir(exist_ok=True)
            (self.proc / str(pid) / "cmdline").write_bytes(
                "\0".join(argv).encode() + b"\0"
            )

    def demarrer(self, popen, **kw):
        options = {
            "python": "python3",
            "proc": self.proc,
            "health": lambda scheme: True,
            "is_free": lambda port: True,
            "sleep": lambda s: None,
            "kill": mock.Mock(),
        }
        options.update(kw)
        return srv.start_proxies(self.p, self.LAN, mb.PORTS, popen, **options)

    # ── Certificats, par openssl ─────────────────────────────────────────

    @unittest.skipUnless(shutil.which("openssl"), "openssl absent")
    def test_reissue_keeps_the_ca(self):
        premier = srv.issue_cert(self.p, self.LAN, "poste-invente")
        ca = Path(premier["ca_crt"]).read_bytes()
        serveur = Path(premier["server_crt"]).read_bytes()
        second = srv.issue_cert(self.p, "192.0.2.20", "poste-invente")
        self.assertEqual(Path(second["ca_crt"]).read_bytes(), ca)
        self.assertNotEqual(Path(second["server_crt"]).read_bytes(), serveur)
        self.assertEqual(Path(second["ca_crt"]).parent, self.p.tls_ca)
        self.assertEqual(Path(second["server_crt"]).parent, self.p.tls_server)
        texte = subprocess.run(
            ["openssl", "x509", "-in", second["server_crt"], "-noout", "-text"],
            capture_output=True,
            text=True,
            check=True,
        ).stdout
        for nom in (
            "IP Address:192.0.2.20",
            "DNS:poste-invente",
            "DNS:poste-invente.local",
            "DNS:localhost",
            "IP Address:127.0.0.1",
        ):
            self.assertIn(nom, texte)
        self.assertNotIn("192.0.2.10", texte)
        sujet = subprocess.run(
            [
                "openssl",
                "x509",
                "-in",
                second["ca_crt"],
                "-noout",
                "-subject",
                "-nameopt",
                "RFC2253",
            ],
            capture_output=True,
            text=True,
            check=True,
        ).stdout
        self.assertIn(f"CN={mb.CA_NAME}", sujet)

    @unittest.skipUnless(shutil.which("openssl"), "openssl absent")
    def test_keys_are_0600(self):
        chemins = srv.issue_cert(self.p, self.LAN, "poste-invente")
        for cle in (chemins["ca_key"], chemins["server_key"]):
            self.assertEqual(stat.S_IMODE(os.stat(cle).st_mode), 0o600, cle)
        for dossier in (self.p.private, self.p.tls_ca, self.p.tls_server):
            self.assertEqual(stat.S_IMODE(os.stat(dossier).st_mode), 0o700, dossier)
        self.assertEqual(stat.S_IMODE(os.stat(self.p.tls_ca.parent).st_mode), 0o700)

    @unittest.skipUnless(shutil.which("openssl"), "openssl absent")
    def test_cert_expiry_reads_the_real_certificate(self):
        chemins = srv.issue_cert(self.p, self.LAN, "poste-invente")
        fin = srv.cert_expiry(Path(chemins["server_crt"]))
        self.assertIsNotNone(fin)
        self.assertEqual(fin.utcoffset(), datetime.timedelta(0))
        reste = fin - datetime.datetime.now(datetime.timezone.utc)
        self.assertGreater(reste.days, 390)
        self.assertLessEqual(reste.days, 397)

    def test_cert_expiry_parses_openssl_and_gives_none_on_failure(self):
        crt = self.racine / "server.crt"
        crt.write_text("factice")
        run = mock.Mock(
            return_value=subprocess.CompletedProcess(
                [], 0, stdout="notAfter=Jan  5 09:08:07 2027 GMT\n", stderr=""
            )
        )
        self.assertEqual(
            srv.cert_expiry(crt, run=run),
            datetime.datetime(2027, 1, 5, 9, 8, 7, tzinfo=datetime.timezone.utc),
        )
        self.assertEqual(
            run.call_args.args[0],
            ["openssl", "x509", "-enddate", "-noout", "-in", str(crt)],
        )
        for reponse in (
            subprocess.CompletedProcess([], 1, stdout="", stderr="unable to load"),
            subprocess.CompletedProcess([], 0, stdout="notAfter=demain\n", stderr=""),
        ):
            self.assertIsNone(srv.cert_expiry(crt, run=mock.Mock(return_value=reponse)))
        self.assertIsNone(
            srv.cert_expiry(crt, run=mock.Mock(side_effect=FileNotFoundError))
        )
        absent = mock.Mock()
        self.assertIsNone(srv.cert_expiry(self.racine / "absent.crt", run=absent))
        absent.assert_not_called()

    # ── Commande des mandataires ─────────────────────────────────────────

    def test_proxy_argv_http_listens_on_the_lan_ip_without_tls(self):
        argv = mb.proxy_argv(self.p, "http", self.LAN, mb.PORTS, "python3")
        self.assertEqual(
            argv,
            [
                "python3",
                str(self.racine / "script" / "reverse_proxy" / "main.py"),
                "--listen",
                self.LAN,
                "--port",
                "18080",
                "--odoo-host",
                "127.0.0.1",
                "--web-port",
                "18069",
                "--websocket-port",
                "18069",
                "--quiet",
            ],
        )

    def test_proxy_argv_https_carries_the_bench_cert_and_the_web_port_for_the_bus(
        self,
    ):
        argv = mb.proxy_argv(self.p, "https", self.LAN, mb.PORTS, "python3")
        self.assertEqual(argv[argv.index("--port") + 1], "18443")
        # workers = 0 : le bus passe par le port web d'Odoo.
        self.assertEqual(argv[argv.index("--web-port") + 1], "18069")
        self.assertEqual(argv[argv.index("--websocket-port") + 1], "18069")
        self.assertEqual(
            argv[argv.index("--tls-cert") + 1], str(self.p.tls_server / "server.crt")
        )
        self.assertEqual(
            argv[argv.index("--tls-key") + 1], str(self.p.tls_server / "server.key")
        )
        self.assertEqual(argv[argv.index("--listen") + 1], self.LAN)

    def test_proxy_argv_follows_the_ports_of_the_state(self):
        ports = {**mb.PORTS, "odoo": 28069, "http": 28080}
        argv = mb.proxy_argv(self.p, "http", self.LAN, ports, "python3")
        self.assertEqual(argv[argv.index("--port") + 1], "28080")
        self.assertEqual(argv[argv.index("--web-port") + 1], "28069")

    def test_proxy_argv_refuses_wildcard_and_loopback(self):
        for ip in ("0.0.0.0", "127.0.0.1", "127.1.2.3", None, "", "pas-une-ip", "::1"):
            with self.subTest(ip=ip), self.assertRaises(ValueError):
                mb.proxy_argv(self.p, "http", ip, mb.PORTS, "python3")
        with self.assertRaises(ValueError):
            mb.proxy_argv(self.p, "ftp", self.LAN, mb.PORTS, "python3")

    # ── Lancement et arrêt ───────────────────────────────────────────────

    def test_start_proxies_without_lan_ip_spawns_nothing(self):
        self.poser_certificat()
        popen = CountingPopen()
        with self.assertRaises(mb.BenchError) as erreur:
            srv.start_proxies(self.p, None, mb.PORTS, popen, proc=self.proc)
        self.assertIn("no LAN address", str(erreur.exception))
        for ip in ("0.0.0.0", "127.0.0.1"):
            with self.assertRaises(mb.BenchError) as erreur:
                srv.start_proxies(self.p, ip, mb.PORTS, popen, proc=self.proc)
            self.assertIn("no LAN address", str(erreur.exception))
        self.assertEqual(popen.calls, [])
        self.assertFalse(self.p.run.exists() and any(self.p.run.iterdir()))

    def test_start_proxies_without_the_certificate_spawns_nothing(self):
        popen = CountingPopen()
        with self.assertRaises(mb.BenchError) as erreur:
            self.demarrer(popen)
        self.assertIn("certificate", str(erreur.exception))
        self.assertEqual(popen.calls, [])

    def test_start_proxies_spawns_both_on_the_lan_ip(self):
        self.poser_certificat()
        popen = CountingPopen(pid=500)
        pids = self.demarrer(popen)
        self.assertEqual(pids, {"proxy_http": 500, "proxy_https": 501})
        (http, kw_http), (https, _kw) = popen.calls
        self.assertEqual(
            http, mb.proxy_argv(self.p, "http", self.LAN, mb.PORTS, "python3")
        )
        self.assertEqual(
            https, mb.proxy_argv(self.p, "https", self.LAN, mb.PORTS, "python3")
        )
        self.assertIs(kw_http["start_new_session"], True)
        self.assertEqual((self.p.run / "proxy_http.pid").read_text().strip(), "500")
        self.assertEqual((self.p.run / "proxy_https.pid").read_text().strip(), "501")

    def test_start_proxies_adopts_bench_proxies_that_answer(self):
        self.poser_certificat()
        self.p.run.mkdir(parents=True)
        argv = {
            700: mb.proxy_argv(self.p, "http", self.LAN, mb.PORTS, "/venv/python"),
            701: mb.proxy_argv(self.p, "https", self.LAN, mb.PORTS, "/venv/python"),
        }
        self.vivant(argv)
        (self.p.run / "proxy_http.pid").write_text("700")
        (self.p.run / "proxy_https.pid").write_text("701")
        popen = CountingPopen()
        self.assertEqual(self.demarrer(popen), {"proxy_http": 700, "proxy_https": 701})
        self.assertEqual(popen.calls, [])

    def test_start_proxies_replaces_a_bench_proxy_on_an_old_lan_ip(self):
        # Le Wi-Fi a changé d'adresse : l'ancien mandataire n'écoute plus
        # l'adresse LAN, il est arrêté puis relancé sur la nouvelle.
        self.poser_certificat()
        self.p.run.mkdir(parents=True)
        ancien = mb.proxy_argv(self.p, "http", "192.0.2.99", mb.PORTS, "python3")
        self.vivant({700: ancien})
        (self.p.run / "proxy_http.pid").write_text("700")
        kill = mock.Mock(
            side_effect=lambda pid, sig: (self.proc / "700").rename(self.proc / "mort")
        )
        popen = CountingPopen(pid=800)
        sante = {"http": False}

        def health(scheme):
            return sante.get(scheme, True) or bool(popen.calls)

        pids = self.demarrer(popen, health=health, kill=kill)
        kill.assert_called_once_with(700, srv.signal.SIGTERM)
        self.assertEqual(pids["proxy_http"], 800)
        self.assertIn(self.LAN, popen.calls[0][0])

    def test_start_proxies_never_signals_a_pid_that_is_not_the_bench(self):
        self.poser_certificat()
        self.p.run.mkdir(parents=True)
        self.vivant({700: ["/usr/bin/vim", "notes"]})
        (self.p.run / "proxy_http.pid").write_text("700")
        kill = mock.Mock()
        popen = CountingPopen(pid=800)
        self.demarrer(popen, kill=kill)
        kill.assert_not_called()
        self.assertEqual((self.p.run / "proxy_http.pid").read_text().strip(), "800")

    def test_start_proxies_names_the_owner_of_a_busy_port_and_stops_its_own(self):
        self.poser_certificat()
        popen = CountingPopen(pid=500)
        self.vivant({500: mb.proxy_argv(self.p, "http", self.LAN, mb.PORTS, "python3")})
        kill = mock.Mock(
            side_effect=lambda pid, sig: (self.proc / str(pid)).rename(
                self.proc / "mort"
            )
        )
        sortie = 'LISTEN 0 5 192.0.2.10:18443 0.0.0.0:* users:(("nginx",pid=31,fd=6))'
        run = mock.Mock(
            return_value=subprocess.CompletedProcess([], 0, stdout=sortie, stderr="")
        )
        with self.assertRaises(mb.BenchError) as erreur:
            self.demarrer(
                popen,
                is_free=lambda port: port not in (18443,),
                run=run,
                kill=kill,
            )
        message = str(erreur.exception)
        self.assertIn("18443", message)
        self.assertIn("nginx (pid 31)", message)
        self.assertIn("18444", message)
        # Le mandataire http lancé par cet appel ne reste pas seul.
        kill.assert_any_call(500, srv.signal.SIGTERM)
        self.assertFalse((self.p.run / "proxy_http.pid").exists())
        self.assertEqual(len(popen.calls), 1)

    def test_start_proxies_that_exits_reports_its_output(self):
        self.poser_certificat()
        popen = CountingPopen(pid=500)

        def ecrit(argv, kw):
            kw["stdout"].write(b"OSError: cannot assign requested address\n")

        popen.on_call = ecrit
        with self.assertRaises(mb.BenchError) as erreur:
            self.demarrer(popen, health=lambda scheme: False)
        self.assertIn("proxy_http exited", str(erreur.exception))
        self.assertIn("cannot assign requested address", str(erreur.exception))
        self.assertFalse((self.p.run / "proxy_http.pid").exists())
        self.assertEqual(len(popen.calls), 1)

    def test_stop_proxies_stops_both_with_their_markers(self):
        self.poser_certificat()
        self.p.run.mkdir(parents=True)
        self.vivant(
            {
                700: mb.proxy_argv(self.p, "http", self.LAN, mb.PORTS, "python3"),
                701: ["/usr/bin/vim", "notes"],
            }
        )
        (self.p.run / "proxy_http.pid").write_text("700")
        (self.p.run / "proxy_https.pid").write_text("701")
        kill = mock.Mock(
            side_effect=lambda pid, sig: (self.proc / str(pid)).rename(
                self.proc / f"mort{pid}"
            )
        )
        srv.stop_proxies(self.p, kill=kill, proc=self.proc, sleep=lambda s: None)
        kill.assert_called_once_with(700, srv.signal.SIGTERM)
        self.assertEqual(list(self.p.run.iterdir()), [])


TOKEN = "tk_" + "x" * 29
SORTIE_JETON = f"token {TOKEN} created for user erm_bench, never expires\n"


class TestNtfy(Base):
    LAN = "192.0.2.10"
    NTFY = "/opt/invente/bin/ntfy"

    def setUp(self):
        super().setUp()
        self.proc = self.racine / "proc"
        self.proc.mkdir()

    def poser_certificat(self):
        """Un certificat serveur factice, là où le banc le lit."""
        self.p.tls_server.mkdir(parents=True)
        for nom in ("server.crt", "server.key"):
            (self.p.tls_server / nom).write_text("factice")

    def vivant(self, argv_par_pid):
        for pid, argv in argv_par_pid.items():
            (self.proc / str(pid)).mkdir(exist_ok=True)
            (self.proc / str(pid) / "cmdline").write_bytes(
                "\0".join(argv).encode() + b"\0"
            )

    def demarrer(self, popen, lan_ip=LAN, **kw):
        options = {
            "which": lambda nom: self.NTFY,
            "proc": self.proc,
            "health": lambda: True,
            "is_free": lambda port: True,
            "sleep": lambda s: None,
            "kill": mock.Mock(),
        }
        options.update(kw)
        return srv.start_ntfy(self.p, lan_ip, mb.PORTS, popen, **options)

    # ── server.yml ───────────────────────────────────────────────────────

    def test_ntfy_yml_is_deny_all_on_the_lan_ip_only(self):
        yml = mb.render_ntfy_yml(self.p, self.LAN, mb.PORTS)
        self.assertIn('auth-default-access: "deny-all"', yml)
        self.assertIn('listen-http: "192.0.2.10:18090"', yml)
        self.assertIn('listen-https: "192.0.2.10:18453"', yml)
        self.assertIn('base-url: "https://192.0.2.10:18453"', yml)
        self.assertNotIn("0.0.0.0", yml)
        self.assertNotIn("127.0.0.1", yml)
        cles = nm.read_yml_keys(yml)
        crt, key = mb.server_cert(self.p)
        self.assertEqual(cles["cert-file"], str(crt))
        self.assertEqual(cles["key-file"], str(key))
        self.assertEqual(cles["auth-file"], str(self.p.ntfy_auth))
        self.assertEqual(Path(cles["cache-file"]).parent, self.p.ntfy_cache)
        # Ce que le menu ntfy de TODO exige d'un serveur pour le mobile.
        self.assertEqual(nm.config_problems(cles), [])

    def test_ntfy_yml_follows_the_ports_of_the_state(self):
        ports = {**mb.PORTS, "ntfy_http": 28090, "ntfy_https": 28453}
        cles = nm.read_yml_keys(mb.render_ntfy_yml(self.p, self.LAN, ports))
        self.assertEqual(cles["listen-http"], "192.0.2.10:28090")
        self.assertEqual(cles["base-url"], "https://192.0.2.10:28453")

    def test_ntfy_yml_refuses_wildcard_and_loopback(self):
        for ip in ("0.0.0.0", "127.0.0.1", None, "", "pas-une-ip"):
            with self.subTest(ip=ip), self.assertRaises(ValueError):
                mb.render_ntfy_yml(self.p, ip, mb.PORTS)

    def test_ntfy_yml_refuses_a_path_that_breaks_the_quotes(self):
        p = mb.paths(self.racine / 'a"b')
        with self.assertRaises(ValueError):
            mb.render_ntfy_yml(p, self.LAN, mb.PORTS)

    # ── Lien de configuration ────────────────────────────────────────────

    def test_setup_link_gives_odoo_the_plain_http_ntfy(self):
        link = mb.setup_link("https", mb.urls(self.LAN, mb.PORTS), "tk_x", "abc")
        self.assertTrue(link.startswith("erplibre-ntfy:setup?"))
        q = urllib.parse.parse_qs(link.split("?", 1)[1])
        self.assertEqual(q["url"], ["https://192.0.2.10:18453"])
        self.assertEqual(q["odoo"], ["http://192.0.2.10:18090"])
        self.assertEqual(q["token"], ["tk_x"])
        self.assertEqual(q["prefix"], ["abc"])
        self.assertEqual(q["cache"], [str(nm.DEFAULT_CACHE_SECONDS)])

    def test_setup_link_over_http_gives_the_phone_the_http_ntfy(self):
        link = mb.setup_link("http", mb.urls(self.LAN, mb.PORTS), "tk_x", "abc")
        q = urllib.parse.parse_qs(link.split("?", 1)[1])
        self.assertEqual(q["url"], ["http://192.0.2.10:18090"])
        self.assertEqual(q["odoo"], ["http://192.0.2.10:18090"])
        with self.assertRaises(ValueError):
            mb.setup_link("ftp", mb.urls(self.LAN, mb.PORTS), "tk_x", "abc")

    # ── Accès du téléphone ───────────────────────────────────────────────

    def poser_yml(self):
        self.p.ntfy_dir.mkdir(parents=True)
        self.p.ntfy_yml.write_text("auth-file: x\n")

    def test_ensure_access_runs_sh_without_sudo_and_stores_the_token(self):
        self.poser_yml()
        run = FakeRun(lambda argv, kw: (0, "user erm_bench added\n" + SORTIE_JETON))
        with mock.patch.dict(os.environ, {"NTFY_AUTH_FILE": "/ailleurs/user.db"}):
            acces = srv.ensure_access(self.p, {}, run=run, which=lambda nom: self.NTFY)
        self.assertEqual(acces["BENCH_NTFY_TOKEN"], TOKEN)
        self.assertRegex(acces["BENCH_NTFY_PREFIX"], r"^up[a-z0-9]{8}$")
        ((argv, kw),) = run.calls
        self.assertEqual(argv[:2], ["sh", "-c"])
        script = argv[2]
        # La racine temporaire et le préfixe tiré au hasard sont retirés
        # avant la recherche : « sudo » s'y trouverait par hasard.
        commande = (
            " ".join(argv)
            .replace(str(self.racine), "")
            .replace(acces["BENCH_NTFY_PREFIX"], "")
        )
        self.assertNotIn("sudo", commande)
        self.assertIn(
            f"{self.NTFY} user --config {self.p.ntfy_yml} add erm_bench", script
        )
        self.assertIn(acces["BENCH_NTFY_PREFIX"] + "*", script)
        self.assertIn("--label=erplibre-mobile-bench", script)
        self.assertNotIn("NTFY_AUTH_FILE", kw["env"])
        valeurs, probleme = mb.load_env(self.p.env)
        self.assertIsNone(probleme)
        self.assertEqual(valeurs["BENCH_NTFY_TOKEN"], TOKEN)
        self.assertEqual(valeurs["BENCH_NTFY_PREFIX"], acces["BENCH_NTFY_PREFIX"])
        self.assertEqual(stat.S_IMODE(os.stat(self.p.env).st_mode), 0o600)

    def test_ensure_access_removes_an_orphan_phone_user_first(self):
        # Un user.db qui porte déjà erm_bench sans que bench.env garde son
        # jeton : `ntfy user add` le refuserait.
        self.poser_yml()
        run = FakeRun(lambda argv, kw: (0, SORTIE_JETON))
        srv.ensure_access(self.p, {}, run=run, which=lambda nom: self.NTFY)
        script = run.calls[0][0][2]
        suppression = script.index(f"user --config {self.p.ntfy_yml} del erm_bench")
        self.assertLess(suppression, script.index("set -e"))
        self.assertLess(suppression, script.index(" add erm_bench"))

    def test_ensure_access_is_skipped_when_a_token_exists(self):
        run = FakeRun()
        secrets = {"BENCH_NTFY_TOKEN": TOKEN, "BENCH_NTFY_PREFIX": "upabc12345"}
        self.assertEqual(
            srv.ensure_access(self.p, secrets, run=run, which=lambda nom: self.NTFY),
            secrets,
        )
        self.assertEqual(run.calls, [])
        self.assertFalse(self.p.env.exists())

    def test_ensure_access_renews_a_token_without_its_prefix(self):
        # Un lien sans préfixe serait refusé par l'application.
        self.poser_yml()
        run = FakeRun(lambda argv, kw: (0, SORTIE_JETON))
        acces = srv.ensure_access(
            self.p, {"BENCH_NTFY_TOKEN": "tk_ancien"}, run=run, which=lambda n: "ntfy"
        )
        self.assertEqual(acces["BENCH_NTFY_TOKEN"], TOKEN)
        self.assertTrue(acces["BENCH_NTFY_PREFIX"])
        self.assertEqual(len(run.calls), 1)

    def test_ensure_access_without_a_token_stores_nothing(self):
        self.poser_yml()
        for reponse in ((1, "user erm_bench already exists\n"), (0, "rien\n")):
            run = FakeRun(lambda argv, kw, reponse=reponse: reponse)
            with self.subTest(reponse=reponse), self.assertRaises(mb.BenchError) as e:
                srv.ensure_access(self.p, {}, run=run, which=lambda nom: self.NTFY)
            self.assertIn(reponse[1].strip(), str(e.exception))
            self.assertFalse(self.p.env.exists())

    def test_ensure_access_refuses_without_binary_or_config(self):
        run = FakeRun()
        with self.assertRaises(mb.BenchError) as e:
            srv.ensure_access(self.p, {}, run=run, which=lambda nom: self.NTFY)
        self.assertIn(str(self.p.ntfy_yml), str(e.exception))
        self.poser_yml()
        with self.assertRaises(mb.BenchError) as e:
            srv.ensure_access(self.p, {}, run=run, which=lambda nom: None)
        self.assertIn(srv.NTFY_DEPLOY_ENTRY, str(e.exception))
        self.assertEqual(run.calls, [])

    # ── Paquet d'autorités d'Odoo ────────────────────────────────────────

    def test_ca_bundle_is_certifi_then_the_bench_ca(self):
        certifi = self.racine / "cacert.pem"
        certifi.write_text("-----CERTIFI-----")
        self.p.tls_ca.mkdir(parents=True)
        (self.p.tls_ca / "ca.crt").write_text("-----BENCH-----\n")
        chemin = srv.write_ca_bundle(self.p, str(certifi))
        self.assertEqual(chemin, self.p.ca_bundle)
        self.assertEqual(chemin.read_text(), "-----CERTIFI-----\n-----BENCH-----\n")

    def test_ca_bundle_refuses_without_the_bench_ca(self):
        certifi = self.racine / "cacert.pem"
        certifi.write_text("-----CERTIFI-----\n")
        with self.assertRaises(mb.BenchError):
            srv.write_ca_bundle(self.p, str(certifi))
        self.assertFalse(self.p.ca_bundle.exists())

    # ── Binaire, santé ───────────────────────────────────────────────────

    def test_ntfy_binary_comes_from_the_path(self):
        self.assertEqual(srv.ntfy_binary(which=lambda nom: f"/x/{nom}"), "/x/ntfy")
        self.assertIsNone(srv.ntfy_binary(which=lambda nom: None))

    def test_health_ntfy_reads_v1_health(self):
        opener = FakeOpener(body=b'{"healthy":true}')
        self.assertTrue(srv.health_ntfy("http://192.0.2.10:18090", opener=opener))
        self.assertEqual(
            opener.requests[0][0].full_url, "http://192.0.2.10:18090/v1/health"
        )
        for opener in (
            FakeOpener(body=b'{"healthy":false}'),
            FakeOpener(body=b"<html>"),
            FakeOpener(body=b"[]"),
            FakeOpener(error=OSError("refused")),
        ):
            self.assertFalse(srv.health_ntfy("http://192.0.2.10:18090", opener=opener))

    # ── Lancement et arrêt ───────────────────────────────────────────────

    def test_start_ntfy_without_lan_ip_spawns_nothing(self):
        self.poser_certificat()
        popen = CountingPopen()
        for ip in (None, "0.0.0.0", "127.0.0.1"):
            with self.subTest(ip=ip), self.assertRaises(mb.BenchError) as e:
                self.demarrer(popen, lan_ip=ip)
            self.assertIn("no LAN address", str(e.exception))
        self.assertEqual(popen.calls, [])
        self.assertFalse(self.p.ntfy_yml.exists())

    def test_start_ntfy_without_binary_names_the_deploy_entry(self):
        self.poser_certificat()
        popen = CountingPopen()
        with self.assertRaises(mb.BenchError) as e:
            self.demarrer(popen, which=lambda nom: None)
        self.assertIn(srv.NTFY_DEPLOY_ENTRY, str(e.exception))
        self.assertEqual(popen.calls, [])

    def test_the_deploy_entry_names_the_menu_that_installs_ntfy(self):
        """L'entrée nommée suit les libellés anglais du menu Deploy : le
        sous-menu Call infrastructure et son choix d'installation."""
        from script.todo.todo_i18n import TRANSLATIONS

        menu = TRANSLATIONS["Deploy - Call infrastructure"]["en"]
        choix = TRANSLATIONS["Call infra - Install on a host (coturn, ntfy)"]["en"]
        self.assertTrue(menu.endswith("Deploy - Call infrastructure"), menu)
        self.assertIn(f"Call infrastructure › {choix}", srv.NTFY_DEPLOY_ENTRY)
        self.assertNotIn("NTFY notification server", srv.NTFY_DEPLOY_ENTRY)

    def test_start_ntfy_without_the_certificate_spawns_nothing(self):
        popen = CountingPopen()
        with self.assertRaises(mb.BenchError) as e:
            self.demarrer(popen)
        self.assertIn("certificate", str(e.exception))
        self.assertEqual(popen.calls, [])

    def test_start_ntfy_writes_the_yml_0600_and_runs_the_binary(self):
        self.poser_certificat()
        vu = {}

        def avant(argv, kw):
            vu["mode"] = stat.S_IMODE(os.stat(self.p.ntfy_yml).st_mode)

        popen = CountingPopen(pid=600, on_call=avant)
        with mock.patch.dict(os.environ, {"NTFY_LISTEN_HTTP": ":80"}):
            self.assertEqual(self.demarrer(popen), 600)
        ((argv, kw),) = popen.calls
        self.assertEqual(argv, [self.NTFY, "serve", "--config", str(self.p.ntfy_yml)])
        self.assertEqual(vu["mode"], 0o600)
        self.assertEqual(
            self.p.ntfy_yml.read_text(), mb.render_ntfy_yml(self.p, self.LAN, mb.PORTS)
        )
        self.assertEqual(stat.S_IMODE(os.stat(self.p.ntfy_dir).st_mode), 0o700)
        self.assertTrue(self.p.ntfy_cache.is_dir())
        self.assertIs(kw["start_new_session"], True)
        self.assertNotIn("NTFY_LISTEN_HTTP", kw["env"])
        self.assertEqual((self.p.run / "ntfy.pid").read_text().strip(), "600")

    def test_start_ntfy_adopts_the_bench_ntfy_that_answers(self):
        self.poser_certificat()
        self.p.run.mkdir(parents=True)
        self.vivant({700: srv.ntfy_argv(self.p, self.NTFY)})
        (self.p.run / "ntfy.pid").write_text("700")
        popen = CountingPopen()
        self.assertEqual(self.demarrer(popen), 700)
        self.assertEqual(popen.calls, [])

    def test_start_ntfy_never_signals_a_pid_that_is_not_the_bench(self):
        self.poser_certificat()
        self.p.run.mkdir(parents=True)
        self.vivant({700: ["/usr/bin/vim", str(self.p.ntfy_yml)]})
        (self.p.run / "ntfy.pid").write_text("700")
        kill = mock.Mock()
        popen = CountingPopen(pid=800)
        self.assertEqual(self.demarrer(popen, kill=kill), 800)
        kill.assert_not_called()

    def test_start_ntfy_names_the_owner_of_a_busy_port(self):
        self.poser_certificat()
        sortie = 'LISTEN 0 5 192.0.2.10:18453 0.0.0.0:* users:(("ntfy",pid=31,fd=6))'
        run = mock.Mock(
            return_value=subprocess.CompletedProcess([], 0, stdout=sortie, stderr="")
        )
        popen = CountingPopen()
        with self.assertRaises(mb.BenchError) as e:
            self.demarrer(popen, is_free=lambda port: port != 18453, run=run)
        self.assertIn("18453", str(e.exception))
        self.assertIn("ntfy (pid 31)", str(e.exception))
        self.assertIn("18454", str(e.exception))
        self.assertEqual(popen.calls, [])

    def test_start_ntfy_that_exits_reports_its_output(self):
        self.poser_certificat()

        def ecrit(argv, kw):
            kw["stdout"].write(b"error: listen tcp: bind: address already in use\n")

        popen = CountingPopen(pid=500, on_call=ecrit)
        with self.assertRaises(mb.BenchError) as e:
            self.demarrer(popen, health=lambda: False)
        self.assertIn("ntfy exited", str(e.exception))
        self.assertIn("address already in use", str(e.exception))
        self.assertFalse((self.p.run / "ntfy.pid").exists())

    def test_stop_ntfy_signals_only_the_bench_ntfy(self):
        self.p.run.mkdir(parents=True)
        self.vivant({700: srv.ntfy_argv(self.p, self.NTFY)})
        (self.p.run / "ntfy.pid").write_text("700")
        kill = mock.Mock(
            side_effect=lambda pid, sig: (self.proc / str(pid)).rename(
                self.proc / "mort"
            )
        )
        srv.stop_ntfy(self.p, kill=kill, proc=self.proc, sleep=lambda s: None)
        kill.assert_called_once_with(700, srv.signal.SIGTERM)
        self.assertFalse((self.p.run / "ntfy.pid").exists())


APK = Path("/build/app-debug.apk")
DUMPSYS_WEBVIEW = (
    "Packages:\n"
    "  Package [com.google.android.webview] (1a2b3c):\n"
    "    versionCode=372918535 minSdk=29 targetSdk=33\n"
    "    versionName=74.0.3729.185\n"
)
WEBVIEWUPDATE = (
    "Current WebView Update Service state\n"
    "  Current WebView package (name, version):"
    " (com.android.chrome, 120.0.6099.230)\n"
)


class TestPhone(Base):
    """Le téléphone du banc : chaque commande passe par un FakeRun, et
    tearDown relit chacune : aucune ne désinstalle ni n'efface les données
    de l'application."""

    def setUp(self):
        super().setUp()
        self.runs = []

    def tearDown(self):
        for argv in self.argvs():
            self.assertNotIn("uninstall", argv)
            self.assertNotIn("clear", argv)

    def fake(self, answer=None):
        run = FakeRun(answer)
        self.runs.append(run)
        return run

    def argvs(self):
        return [argv for run in self.runs for argv in run.argvs]

    def test_install_outcome_maps_the_signature_refusal(self):
        self.assertEqual(ph.install_outcome(3), "incompatible_signature")
        self.assertEqual(
            ph.install_outcome(1, "Failure [INSTALL_FAILED_UPDATE_INCOMPATIBLE: ...]"),
            "incompatible_signature",
        )
        self.assertEqual(ph.install_outcome(0, "Success"), "ok")
        self.assertEqual(ph.install_outcome(0), "ok")
        self.assertEqual(ph.install_outcome(1, "boom"), "failed")
        # Un adb ancien sort en 0 sur un échec : le texte tranche.
        self.assertEqual(
            ph.install_outcome(0, "Failure [INSTALL_FAILED_INSUFFICIENT_STORAGE]"),
            "failed",
        )

    def test_refusal_says_the_bench_never_uninstalls(self):
        self.assertIn("never uninstalls", ph.REFUSAL)
        self.assertIn("erases its data", ph.REFUSAL)

    def test_install_apk_is_install_r_only(self):
        run = self.fake(lambda argv, kw: (0, "Performing Streamed Install\nSuccess\n"))
        outcome, _ = ph.install_apk("S", APK, adb="adb", run=run)
        self.assertEqual("ok", outcome)
        self.assertEqual([["adb", "-s", "S", "install", "-r", str(APK)]], run.argvs)

    def test_install_apk_reports_the_refusal_without_retrying(self):
        run = self.fake(
            lambda argv, kw: (
                1,
                "adb: failed to install app-debug.apk: Failure"
                " [INSTALL_FAILED_UPDATE_INCOMPATIBLE: Package"
                " ca.erplibre.home signatures do not match]\n",
            )
        )
        outcome, sortie = ph.install_apk("S", APK, run=run)
        self.assertEqual("incompatible_signature", outcome)
        self.assertIn("INSTALL_FAILED_UPDATE_INCOMPATIBLE", sortie)
        self.assertEqual(1, len(run.calls))

    def test_build_argv_and_env(self):
        script = self.racine / "mobile" / "compile_and_run.sh"
        script.parent.mkdir(parents=True)
        script.write_text("")
        self.assertEqual(
            ["bash", "mobile/compile_and_run.sh", "--bench"],
            ph.build_argv(self.racine, True),
        )
        self.assertEqual(
            ["bash", "mobile/compile_and_run.sh"],
            ph.build_argv(self.racine, False),
        )
        # Un PATH sans répertoire système : il ne sert qu'à voir passer la
        # valeur, et n'atteint aucun sudo.
        environ = {"PATH": "/opt/bench/bin", "CAP_TARGET": "ANCIEN"}
        env = ph.build_env("S", environ)
        self.assertEqual("S", env["CAP_TARGET"])
        self.assertEqual("1", env["ALL_ABIS"])
        self.assertEqual("/opt/bench/bin", env["PATH"])
        self.assertEqual("ANCIEN", environ["CAP_TARGET"])

    def test_build_argv_without_the_script_refuses(self):
        with self.assertRaises(mb.BenchError) as e:
            ph.build_argv(self.racine, True)
        self.assertIn("compile_and_run.sh", str(e.exception))

    def test_no_uninstall_or_clear_command(self):
        script = (RACINE / "mobile/compile_and_run.sh").read_text()
        self.assertNotRegex(script, r'"\$\{ADB\}"[^\n]*\buninstall\b')
        self.assertNotRegex(script, r"\badb\b[^\n]*\buninstall\b")
        self.assertNotIn("pm clear", script)
        # Chaque fonction qui parle à l'appareil, une fois ; tearDown relit
        # leurs commandes.
        run = self.fake()
        ca = self.racine / "ca.crt"
        ca.write_text("cert")
        ph.install_apk("S", APK, run=run)
        ph.push_ca("S", ca, run=run)
        ph.open_security_settings("S", run=run)
        ph.sdk_int("S", run=run)
        ph.apply_prerequisites("S", 34, run=run)
        ph.can_reach("S", "192.0.2.5", 18443, run=run)
        ph.webview_version("S", run=run)
        self.assertGreaterEqual(len(run.calls), 8)

    def test_compile_and_run_bench_flag_and_exit_3(self):
        script = (RACINE / "mobile/compile_and_run.sh").read_text()
        for texte in (
            "--bench)",
            "-PtrustUserCa",
            "INSTALL_FAILED_UPDATE_INCOMPATIBLE",
            "exit 3",
        ):
            self.assertIn(texte, script)
        self.assertEqual(3, ph.INCOMPATIBLE)

    def test_compile_and_run_marks_each_step_for_the_bench(self):
        """Les marqueurs que la ligne de suivi du banc lit : chaque
        `echo "==> [n/4] …"` du script se lit par build_step, dans
        l'ordre ; la branche `npx cap run android` a son propre 3/4."""
        script = (RACINE / "mobile/compile_and_run.sh").read_text()
        marqueurs = re.findall(r'^\s*echo "(==> [^"]*)"$', script, re.M)
        self.assertEqual(
            [(1, 4), (2, 4), (3, 4), (3, 4), (4, 4)],
            [ph.build_step(m) for m in marqueurs],
        )
        self.assertLess(script.index("==> [4/4]"), script.index("install -r \\\n"))
        for ligne in (
            "> Task :app:assembleDebug",
            "==> [x/4] web",
            "  ==> [1/4] indented",
            "",
        ):
            self.assertIsNone(ph.build_step(ligne), ligne)

    def test_push_ca_goes_to_the_download_folder(self):
        ca = self.racine / "ca.crt"
        ca.write_text("cert")
        run = self.fake(lambda argv, kw: (0, "1 file pushed, 0 skipped.\n"))
        ok, _ = ph.push_ca("S", ca, run=run)
        self.assertTrue(ok)
        self.assertEqual([["adb", "-s", "S", "push", str(ca), ph.CA_REMOTE]], run.argvs)
        self.assertEqual("/sdcard/Download/erplibre-bench-ca.crt", ph.CA_REMOTE)

    def test_push_ca_never_sends_the_key(self):
        """Seul ca.crt quitte le poste : un chemin de clé est refusé avant
        toute commande."""
        cle = self.racine / "ca.key"
        cle.write_text("secret")
        run = self.fake()
        ok, _ = ph.push_ca("S", cle, run=run)
        self.assertFalse(ok)
        self.assertEqual([], run.calls)

    def test_push_ca_without_the_certificate_runs_nothing(self):
        run = self.fake()
        ok, message = ph.push_ca("S", self.racine / "absent.crt", run=run)
        self.assertFalse(ok)
        self.assertEqual(ph.CA_MISSING, message)
        self.assertEqual([], run.calls)

    def test_push_ca_failure(self):
        ca = self.racine / "ca.crt"
        ca.write_text("cert")
        run = self.fake(lambda argv, kw: (1, "adb: error: failed to copy\n"))
        ok, message = ph.push_ca("S", ca, run=run)
        self.assertFalse(ok)
        self.assertIn("failed to copy", message)

    def test_open_security_settings(self):
        run = self.fake(
            lambda argv, kw: (
                0,
                "Starting: Intent { act=android.settings.SECURITY_SETTINGS }\n",
            )
        )
        ok, _ = ph.open_security_settings("S", run=run)
        self.assertTrue(ok)
        self.assertEqual(
            [
                [
                    "adb",
                    "-s",
                    "S",
                    "shell",
                    "am",
                    "start",
                    "-a",
                    "android.settings.SECURITY_SETTINGS",
                ]
            ],
            run.argvs,
        )
        run = self.fake(
            lambda argv, kw: (0, "Error: Activity not started, unable to resolve\n")
        )
        self.assertFalse(ph.open_security_settings("S", run=run)[0])

    def test_ca_steps_follow_the_android_version(self):
        recent = ph.ca_steps(34)
        ancien = ph.ca_steps(29)
        self.assertIn(ph.CA_STEP_SETTINGS_11, recent)
        self.assertNotIn(ph.CA_STEP_SETTINGS_OLD, recent)
        self.assertIn(ph.CA_STEP_SETTINGS_OLD, ancien)
        self.assertEqual(recent, ph.ca_steps(None))
        for etapes in (recent, ancien):
            self.assertEqual(ph.CA_STEP_FILE, etapes[0])
            self.assertEqual(ph.CA_STEP_REMOVE, etapes[-1])
            self.assertTrue(any(mb.CA_NAME in e for e in etapes))
        self.assertIn("erplibre-bench-ca.crt", ph.CA_STEP_FILE)

    def test_sdk_int(self):
        self.assertEqual(34, ph.sdk_int("S", run=self.fake(lambda a, k: (0, "34\n"))))
        self.assertIsNone(ph.sdk_int("S", run=self.fake(lambda a, k: (1, ""))))
        self.assertIsNone(ph.sdk_int("S", run=self.fake(lambda a, k: (0, "\n"))))
        run = self.fake(lambda a, k: (0, "33\n"))
        ph.sdk_int("S", run=run)
        self.assertEqual(
            [["adb", "-s", "S", "shell", "getprop", "ro.build.version.sdk"]],
            run.argvs,
        )

    def test_push_prerequisites_grant_only_from_api_33(self):
        grant = [
            "shell",
            "pm",
            "grant",
            "ca.erplibre.home",
            "android.permission.POST_NOTIFICATIONS",
        ]
        idle = ["shell", "dumpsys", "deviceidle", "whitelist", "+ca.erplibre.home"]
        self.assertEqual([grant, idle], ph.push_prerequisites(33))
        self.assertEqual([grant, idle], ph.push_prerequisites(35))
        self.assertEqual([idle], ph.push_prerequisites(32))
        self.assertEqual(
            [["shell", "dumpsys", "deviceidle", "whitelist", "+org.example.app"]],
            ph.push_prerequisites(29, package="org.example.app"),
        )

    def test_apply_prerequisites_runs_each_command_on_the_serial(self):
        run = self.fake()
        resultats = ph.apply_prerequisites("S", 34, run=run)
        self.assertEqual(
            [["adb", "-s", "S"] + args for args in ph.push_prerequisites(34)],
            run.argvs,
        )
        self.assertEqual([True, True], [ok for _args, ok, _m in resultats])
        run = self.fake(lambda a, k: (255, "Exception occurred"))
        resultats = ph.apply_prerequisites("S", 34, run=run)
        self.assertEqual([False, False], [ok for _args, ok, _m in resultats])

    def test_can_reach_parses_nc_and_reports_missing_nc_as_none(self):
        run = self.fake()
        self.assertTrue(ph.can_reach("S", "192.0.2.5", 18443, run=run))
        self.assertEqual(
            [
                [
                    "adb",
                    "-s",
                    "S",
                    "shell",
                    "toybox",
                    "nc",
                    "-z",
                    "-w",
                    "2",
                    "192.0.2.5",
                    "18443",
                ]
            ],
            run.argvs,
        )
        self.assertFalse(
            ph.can_reach("S", "192.0.2.5", 18443, run=self.fake(lambda a, k: (1, "")))
        )
        for sortie in (
            "toybox: Unknown command nc\n",
            "/system/bin/sh: toybox: not found\n",
            "nc: Unknown option 'z'\n",
        ):
            with self.subTest(sortie=sortie):
                run = self.fake(lambda a, k, s=sortie: (1, s))
                self.assertIsNone(ph.can_reach("S", "192.0.2.5", 18443, run=run))
        # adb lui-même ne joint pas l'appareil : rien n'est su du réseau.
        for code, sortie in ((1, "error: device offline\n"), (124, "timeout")):
            run = self.fake(lambda a, k, c=code, s=sortie: (c, s))
            self.assertIsNone(ph.can_reach("S", "192.0.2.5", 18443, run=run))

    def test_webview_major_and_floor(self):
        v = ph.parse_webview_version(
            "Packages:\n  Package [com.google.android.webview]\n"
            "    versionName=74.0.3729.185\n"
        )
        self.assertEqual("74.0.3729.185", v)
        self.assertEqual(ph.webview_major(v), 74)
        self.assertIsNotNone(ph.webview_problem(74))
        # 111 : le Chrome minimal que l'écran de démarrage de l'app exige.
        self.assertIsNotNone(ph.webview_problem(110))
        self.assertIsNone(ph.webview_problem(111))
        self.assertIn("111", ph.webview_problem(110))
        self.assertIsNone(ph.webview_problem(120))
        self.assertIsNotNone(ph.webview_problem(None))
        self.assertIsNone(ph.webview_major(None))
        self.assertIsNone(ph.webview_major("inconnue"))
        self.assertIsNone(ph.parse_webview_version("Unable to find package\n"))
        self.assertEqual("120.0.6099.230", ph.parse_webview_version(WEBVIEWUPDATE))

    def test_webview_version_asks_the_update_service_first(self):
        """Le fournisseur de WebView peut être Chrome : le service de mise
        à jour nomme celui qui sert, avant tout paquet nommé d'avance."""
        run = self.fake(lambda a, k: (0, WEBVIEWUPDATE))
        self.assertEqual("120.0.6099.230", ph.webview_version("S", run=run))
        self.assertEqual(
            [["adb", "-s", "S", "shell", "dumpsys", "webviewupdate"]],
            run.argvs,
        )

    def test_webview_version_falls_back_to_the_packages(self):
        def answer(argv, kw):
            if argv[-1] == "com.android.webview":
                return 0, DUMPSYS_WEBVIEW
            return 0, "Unable to find package\n"

        run = self.fake(answer)
        self.assertEqual("74.0.3729.185", ph.webview_version("S", run=run))
        self.assertEqual(
            [
                ["adb", "-s", "S", "shell", "dumpsys", "webviewupdate"],
                [
                    "adb",
                    "-s",
                    "S",
                    "shell",
                    "dumpsys",
                    "package",
                    "com.google.android.webview",
                ],
                [
                    "adb",
                    "-s",
                    "S",
                    "shell",
                    "dumpsys",
                    "package",
                    "com.android.webview",
                ],
            ],
            run.argvs,
        )
        run = self.fake(lambda a, k: (1, ""))
        self.assertIsNone(ph.webview_version("S", run=run))


DEVICES_EMU = (
    "List of devices attached\n"
    "emulator-5554          device product:sdk_gphone64 model:sdk transport_id:1\n"
    "emulator-5556          offline transport_id:2\n"
    "USBFAKE1               device usb:1-1 product:p model:m transport_id:3\n"
)


class TestEmulators(Base):
    """Les émulateurs, cibles en plus du téléphone : aucun n'est lancé,
    chaque commande passe par un FakeRun ou un FakePopen."""

    def poser_emulateur(self, racine):
        binaire = Path(racine) / "emulator" / "emulator"
        binaire.parent.mkdir(parents=True)
        binaire.write_text("#!/bin/sh\n")
        binaire.chmod(0o755)
        return binaire

    def test_emulator_path_follows_the_sdk_roots_then_home(self):
        sdk = self.racine / "sdk"
        home = self.racine / "home"
        self.assertIsNone(ph.emulator_path(environ={}, home=home))
        dans_home = self.poser_emulateur(home / "Android" / "Sdk")
        self.assertEqual(dans_home, ph.emulator_path(environ={}, home=home))
        dans_sdk = self.poser_emulateur(sdk)
        for cle in ("ANDROID_SDK_ROOT", "ANDROID_HOME"):
            with self.subTest(cle=cle):
                self.assertEqual(
                    dans_sdk, ph.emulator_path(environ={cle: str(sdk)}, home=home)
                )
        # Une racine sans émulateur passe la main à la suivante.
        self.assertEqual(
            dans_home,
            ph.emulator_path(
                environ={"ANDROID_SDK_ROOT": str(self.racine / "vide")}, home=home
            ),
        )
        dans_home.chmod(0o644)
        self.assertIsNone(ph.emulator_path(environ={}, home=home))

    def test_list_avds_keeps_only_erplibre(self):
        emulateur = Path("/sdk/emulator/emulator")
        run = FakeRun(
            lambda a, k: (
                0,
                "INFO    | Storing crashdata in: /tmp/x\n"
                "ERPLibre_API_24\nPixel_7_API_34\nERPLibre_API_29\n\n",
            )
        )
        self.assertEqual(
            ["ERPLibre_API_24", "ERPLibre_API_29"], ph.list_avds(emulateur, run=run)
        )
        self.assertEqual([[str(emulateur), "-list-avds"]], run.argvs)
        self.assertEqual(
            [], ph.list_avds(emulateur, run=FakeRun(lambda a, k: (1, "ERPLibre_X\n")))
        )

    def test_list_avds_survives_a_missing_or_hung_binary(self):
        def absent(argv, **kw):
            raise FileNotFoundError(argv[0])

        def bloque(argv, **kw):
            raise subprocess.TimeoutExpired(argv, 30)

        for run in (absent, bloque):
            self.assertEqual([], ph.list_avds(Path("/sdk/emulator/emulator"), run=run))

    def test_kvm_missing_names_the_reason(self):
        absent = self.racine / "kvm"
        self.assertEqual(ph.KVM_MISSING, ph.kvm_problem(absent))
        absent.write_text("")
        self.assertEqual(
            ph.KVM_DENIED, ph.kvm_problem(absent, access=lambda p, m: False)
        )
        vus = []
        self.assertIsNone(
            ph.kvm_problem(absent, access=lambda p, m: vus.append(m) or True)
        )
        self.assertEqual([os.R_OK | os.W_OK], vus)
        self.assertIn("/dev/kvm", ph.KVM_MISSING)
        self.assertIn("kvm", ph.KVM_DENIED)

    def test_start_uses_a_new_session(self):
        popen = FakePopen()
        emulateur = Path("/sdk/emulator/emulator")
        processus = ph.start_emulator(emulateur, "ERPLibre_API_29", popen=popen)
        self.assertEqual(4242, processus.pid)
        ((argv, kw),) = popen.calls
        self.assertEqual(
            [str(emulateur), "-avd", "ERPLibre_API_29", "-no-boot-anim"], argv
        )
        self.assertTrue(kw["start_new_session"])
        self.assertEqual(subprocess.DEVNULL, kw["stdin"])
        self.assertEqual(subprocess.DEVNULL, kw["stdout"])

    def test_start_appends_its_output_to_the_log(self):
        popen = FakePopen()
        journal = self.racine / "log" / "emulator.out"
        ph.start_emulator(
            Path("/sdk/emulator/emulator"), "ERPLibre_API_24", popen=popen, log=journal
        )
        ((_argv, kw),) = popen.calls
        self.assertEqual(str(journal), kw["stdout"].name)
        self.assertEqual("ab", kw["stdout"].mode)
        self.assertTrue(kw["stdout"].closed)
        self.assertEqual(subprocess.STDOUT, kw["stderr"])

    def test_start_refuses_an_avd_outside_the_bench(self):
        popen = FakePopen()
        for avd in ("Pixel_7_API_34", "-wipe-data", "ERPLibre_", "ERPLibre_A B", ""):
            with self.subTest(avd=avd):
                with self.assertRaises(ValueError):
                    ph.start_emulator(Path("/sdk/emulator/emulator"), avd, popen=popen)
        self.assertEqual([], popen.calls)

    def test_avd_of_reads_the_first_line(self):
        run = FakeRun(lambda a, k: (0, "ERPLibre_API_29\r\nOK\r\n"))
        self.assertEqual("ERPLibre_API_29", ph.avd_of("emulator-5554", run=run))
        self.assertEqual(
            [["adb", "-s", "emulator-5554", "emu", "avd", "name"]], run.argvs
        )
        for code, sortie in (
            (1, "error: no emulator detected\n"),
            (0, "\n"),
            (0, "OK\n"),
        ):
            with self.subTest(sortie=sortie):
                run = FakeRun(lambda a, k, c=code, s=sortie: (c, s))
                self.assertIsNone(ph.avd_of("emulator-5554", run=run))
        run = FakeRun()
        self.assertIsNone(ph.avd_of("USBFAKE1", run=run))
        self.assertEqual([], run.calls)

    def test_boot_completed(self):
        run = FakeRun(lambda a, k: (0, "1\n"))
        self.assertTrue(ph.boot_completed("emulator-5554", run=run))
        self.assertEqual(
            [
                [
                    "adb",
                    "-s",
                    "emulator-5554",
                    "shell",
                    "getprop",
                    "sys.boot_completed",
                ]
            ],
            run.argvs,
        )
        for code, sortie in ((0, "\n"), (0, "0\n"), (1, "error: device offline\n")):
            run = FakeRun(lambda a, k, c=code, s=sortie: (c, s))
            self.assertFalse(ph.boot_completed("emulator-5554", run=run))

    def test_wait_boot_polls_until_completed(self):
        temps = [0.0]
        attentes = []

        def sleep(s):
            attentes.append(s)
            temps[0] += s

        reponses = iter(["", "0\n", "1\n"])
        run = FakeRun(lambda a, k: (0, next(reponses)))
        self.assertTrue(
            ph.wait_boot(
                "emulator-5554",
                timeout=300,
                run=run,
                clock=lambda: temps[0],
                sleep=sleep,
                interval=2,
            )
        )
        self.assertEqual(3, len(run.calls))
        self.assertEqual([2, 2], attentes)

    def test_wait_boot_gives_up_at_the_timeout(self):
        temps = [0.0]

        def sleep(s):
            temps[0] += s

        run = FakeRun(lambda a, k: (0, "0\n"))
        self.assertFalse(
            ph.wait_boot(
                "emulator-5554",
                timeout=10,
                run=run,
                clock=lambda: temps[0],
                sleep=sleep,
                interval=3,
            )
        )
        # Questions à 0, 3, 6, 9, puis une dernière à l'échéance : aucune
        # attente ne la dépasse.
        self.assertEqual(10, temps[0])
        self.assertEqual(5, len(run.calls))

    def test_stop_refuses_a_phone_serial(self):
        run = FakeRun()
        for serial in (
            "192.0.2.10:5555",
            "USBFAKE1",
            "emulator-",
            "emulator-5554\n",
            "adb-FAKE._adb-tls-connect._tcp",
            None,
        ):
            with self.subTest(serial=serial):
                with self.assertRaises(ValueError):
                    ph.stop_emulator(serial, run=run)
        self.assertEqual([], run.calls)

    def test_stop_kills_through_the_console(self):
        run = FakeRun(lambda a, k: (0, "OK: killing emulator, bye bye\n"))
        ok, _ = ph.stop_emulator("emulator-5554", run=run)
        self.assertTrue(ok)
        self.assertEqual([["adb", "-s", "emulator-5554", "emu", "kill"]], run.argvs)
        run = FakeRun(lambda a, k: (1, "error: no emulator detected\n"))
        self.assertFalse(ph.stop_emulator("emulator-5554", run=run)[0])

    def test_emulator_states_maps_each_avd(self):
        def answer(argv, kw):
            if argv[1:] == ["devices", "-l"]:
                return 0, DEVICES_EMU
            serial = argv[2]
            if argv[3:] == ["emu", "avd", "name"]:
                return 0, {
                    "emulator-5554": "ERPLibre_API_29\nOK\n",
                    "emulator-5556": "ERPLibre_API_24\nOK\n",
                }[serial]
            if argv[3:] == ["shell", "getprop", "sys.boot_completed"]:
                return (0, "1\n") if serial == "emulator-5554" else (1, "offline")
            raise AssertionError(argv)

        run = FakeRun(answer)
        etats = ph.emulator_states(
            ["ERPLibre_API_24", "ERPLibre_API_29", "ERPLibre_API_35"], run=run
        )
        self.assertEqual(
            {
                "ERPLibre_API_24": ("booting", "emulator-5556"),
                "ERPLibre_API_29": ("ready", "emulator-5554"),
                "ERPLibre_API_35": ("stopped", None),
            },
            etats,
        )
        self.assertNotIn("USBFAKE1", [a for argv in run.argvs for a in argv])


LAN = "192.0.2.10"
SUMMARY = (
    "\n== Résumé / Summary (12s)\n"
    "  [OK] create_and_sync › task created\n"
    "  [ÉCHEC / FAIL] chat_push › notification shown\n"
    "  [IGNORÉ / SKIP] bench_setup › ntfy link\n"
    "  1 OK, 1 échec(s) / failed, 1 ignoré(s) / skipped\n"
)
RUN_OUTPUT = (
    "Téléphone / phone: S — ca.erplibre.home 1.0 (1)\n"
    "\n== create_and_sync — Create and sync\n"
    "  ▸ task created\n"
    "    [OK] task created\n"
    "\n== chat_push — Chat push\n"
    "    [ÉCHEC / FAIL] notification shown — nothing within 30 s\n"
    "      capture: /out/x.png\n"
    "\n== bench_setup — Bench setup\n"
    "    [IGNORÉ / SKIP] ntfy link — no link given\n" + SUMMARY
)
#: La sortie d'un run.py qui parle une seule langue (UIA_LANG) : icône
#: devant chaque statut, cadre d'une demande de carte et décompte, qui ne
#: font aucun résultat.
RUN_OUTPUT_FR = (
    "Téléphone : S — ca.erplibre.home 1.0 (1)\n"
    "\n== nfc_card — Carte NFC, semi-automatique\n"
    "  ▸ ecrire_carte\n"
    "\n"
    "    ╔════════\n"
    "    ║ 🪪 👉 TENEZ LA CARTE AU DOS DU TÉLÉPHONE\n"
    "    ║ Attente : 60 s, sans touche à presser.\n"
    "    ╚════════\n"
    "\n"
    "    ⏳ en attente de la carte… 59 s\n"
    "    ✅ carte détectée (12 s)\n"
    "    ✅ [OK] ecrire_carte\n"
    "  ▸ carte_recue\n"
    "    ⏳ en attente de la carte… 0 s\n"
    "    ❌ aucune carte en 60 s\n"
    "    ❌ [ÉCHEC] carte_recue — rien en 60 s\n"
    "      capture: /out/x.png\n"
    "  ▸ note_de_la_carte\n"
    "    ⏭ [IGNORÉ] note_de_la_carte — carte_recue n'a pas réussi\n"
    "\n== Résumé (24s)\n"
    "  ✅ [OK] nfc_card › ecrire_carte\n"
    "  ❌ [ÉCHEC] nfc_card › carte_recue\n"
    "  ⏭ [IGNORÉ] nfc_card › note_de_la_carte\n"
    "  1 OK, 1 échec(s), 1 ignoré(s)\n"
)
RUN_OUTPUT_EN = (
    RUN_OUTPUT_FR.replace("[ÉCHEC]", "[FAIL]")
    .replace("[IGNORÉ]", "[SKIP]")
    .replace("== Résumé", "== Summary")
)
LIST_OUTPUT = (
    "migration_history    Migration history\n"
    "                     Reads the history, writes nothing.\n"
    "create_and_sync      Create and sync\n"
    "                     Creates a note.\n"
    "a_very_long_scenario_name Long\n"
    "\n"
)


class HangingProcess:
    """Un processus qui ne sort qu'à SIGKILL : sa sortie est close, poll()
    rend None jusque-là, et wait(timeout) lève TimeoutExpired."""

    def __init__(self, pid, sortie=""):
        self.pid = pid
        self.stdout = io.StringIO(sortie)
        self.returncode = None

    def poll(self):
        return self.returncode

    def wait(self, timeout=None):
        if self.returncode is None:
            raise subprocess.TimeoutExpired("run.py", timeout)
        return self.returncode


class FinishedProcess(HangingProcess):
    """Un processus qui a déjà rendu `code` après avoir écrit `sortie`."""

    def __init__(self, pid, sortie, code):
        super().__init__(pid, sortie)
        self.returncode = code


class RunPopen:
    """Un `popen` qui rend `processus(pid)` et note (argv, kwargs) ; `kill`
    reçoit les signaux de groupe à sa place, et SIGKILL termine le
    processus."""

    def __init__(self, fabrique):
        self.calls = []
        self.fabrique = fabrique
        self.signals = []
        self.process = None

    def __call__(self, argv, **kw):
        self.calls.append((list(argv), kw))
        self.process = self.fabrique(4242)
        return self.process

    def kill(self, pid, sig):
        self.signals.append((pid, sig))
        if sig == signal.SIGKILL:
            self.process.returncode = -9

    @property
    def group_killed(self):
        return [s for _p, s in self.signals] == [signal.SIGTERM, signal.SIGKILL]


def fake_clock_stepping(pas):
    temps = [-pas]

    def clock():
        temps[0] += pas
        return temps[0]

    return clock


class TestRuns(Base):
    """Les scénarios contre le banc : leur configuration ne nomme que le
    banc, leur sortie se lit, et un run.py qui ne rend pas la main est
    arrêté avec son groupe. Aucun run.py ne part."""

    def setUp(self):
        super().setUp()
        self.u = mb.urls(LAN, mb.PORTS)
        self.lien = mb.setup_link("https", self.u, "tk_x", "abc")
        self.checkout = self.racine / "uia"
        run_py = self.checkout / "test-uiautomator" / "run.py"
        run_py.parent.mkdir(parents=True)
        run_py.write_text("")

    def env(self, scheme="https", serial="S", **kw):
        return mb.uia_env(
            scheme=scheme,
            u=self.u,
            serial=serial,
            secrets=SECRETS,
            ntfy_link=self.lien,
            **kw,
        )

    def poser_banc(self, valeurs=None, lan_ip=LAN):
        etat = mb.default_state()
        etat["lan_ip"] = lan_ip
        mb.save_state(self.p, etat)
        mb.write_env(self.p, self.p.uia_env, valeurs or self.env())

    def test_parse_run_summary(self):
        r = mb.parse_run_summary(SUMMARY)
        self.assertEqual(
            [(x.scenario, x.check, x.status) for x in r],
            [
                ("create_and_sync", "task created", "ok"),
                ("chat_push", "notification shown", "fail"),
                ("bench_setup", "ntfy link", "skip"),
            ],
        )
        self.assertEqual([], mb.parse_run_summary("== chat_push — Chat\n"))

    def test_parse_run_summary_reads_the_detail_of_each_check(self):
        r = mb.parse_run_summary(RUN_OUTPUT)
        self.assertEqual(
            ["", "nothing within 30 s", "no link given"], [x.detail for x in r]
        )
        # Les lignes des scénarios, hors du résumé, ne font pas de résultat.
        self.assertEqual(3, len(r))

    def test_parse_run_summary_in_one_language(self):
        attendu = [
            ("nfc_card", "ecrire_carte", "ok", ""),
            ("nfc_card", "carte_recue", "fail", "rien en 60 s"),
            ("nfc_card", "note_de_la_carte", "skip", "carte_recue n'a pas réussi"),
        ]
        for nom, sortie in (("fr", RUN_OUTPUT_FR), ("en", RUN_OUTPUT_EN)):
            with self.subTest(langue=nom):
                r = mb.parse_run_summary(sortie)
                self.assertEqual(
                    attendu, [(x.scenario, x.check, x.status, x.detail) for x in r]
                )

    def test_run_status_lines_and_summary_header(self):
        for ligne in ("== Résumé (3s)", "== Summary (3s)", "== Résumé / Summary (3s)"):
            with self.subTest(ligne=ligne):
                self.assertTrue(mb.RE_RUN_SUMMARY.match(ligne))
        self.assertIsNone(mb.RE_RUN_SUMMARY.match("== nfc_card — Carte NFC"))
        for ligne, statut in (
            ("    ✅ [OK] a", "OK"),
            ("    ❌ [ÉCHEC] a — b", "ÉCHEC"),
            ("    ⏭ [SKIP] a", "SKIP"),
            ("    [ÉCHEC / FAIL] a", "ÉCHEC / FAIL"),
        ):
            with self.subTest(ligne=ligne):
                self.assertEqual(statut, mb.RE_RUN_STATUS.match(ligne)["statut"])
                self.assertIn(statut, mb.RUN_STATUSES)
        # Le décompte, le cadre et l'issue d'une attente ne sont pas des
        # statuts.
        for ligne in (
            "    ✅ carte détectée (12 s)",
            "    ║ 🪪 👉 TENEZ LA CARTE AU DOS DU TÉLÉPHONE",
            "    ⏳ en attente de la carte… 50 s",
        ):
            with self.subTest(ligne=ligne):
                self.assertIsNone(mb.RE_RUN_STATUS.match(ligne))

    def test_run_env_sets_the_language_of_run_py(self):
        environ = {"PATH": "/opt/bench/bin", "UIA_LANG": "de"}
        for langue in ("fr", "en"):
            with self.subTest(langue=langue):
                env = ph.run_env(self.p, environ, lang=langue)
                self.assertEqual(langue, env["UIA_LANG"])
        # Sans langue donnée, celle du TODO.
        with mock.patch.object(ph.todo_i18n, "get_lang", return_value="en"):
            self.assertEqual("en", ph.run_env(self.p, environ)["UIA_LANG"])

    def test_run_log_name_carries_the_date_and_the_scenarios(self):
        quand = datetime.datetime(2026, 12, 7, 10, 15, 0)
        self.assertEqual(
            "20261207-101500-create_and_sync+chat_push.log",
            mb.run_log_name(["create_and_sync", "chat_push"], quand),
        )
        # Rien d'un nom de scénario ne sort du dossier des journaux.
        self.assertEqual(
            "20261207-101500-.._x+a_b-2.log",
            mb.run_log_name(["../x", "a b"], quand, 2),
        )

    def test_open_run_log_is_private_and_never_overwrites(self):
        quand = datetime.datetime(2026, 12, 7, 10, 15, 0)
        premier, f = ph.open_run_log(self.p, ["chat_push"], quand)
        f.close()
        second, f = ph.open_run_log(self.p, ["chat_push"], quand)
        f.close()
        self.assertEqual(self.p.runs / "20261207-101500-chat_push.log", premier)
        self.assertEqual(self.p.runs / "20261207-101500-chat_push-2.log", second)
        self.assertEqual(0o700, stat.S_IMODE(self.p.runs.stat().st_mode))
        for chemin in (premier, second):
            self.assertEqual(0o600, stat.S_IMODE(chemin.stat().st_mode))

    def test_prune_run_logs_keeps_the_newest(self):
        self.p.runs.mkdir(parents=True)
        for i in range(5):
            (self.p.runs / f"2026120{i + 1}-101500-x.log").write_text("")
        (self.p.runs / "notes.txt").write_text("")
        supprimes = ph.prune_run_logs(self.p.runs, keep=2)
        self.assertEqual(
            ["20261201-101500-x.log", "20261202-101500-x.log", "20261203-101500-x.log"],
            [f.name for f in supprimes],
        )
        self.assertEqual(
            ["20261204-101500-x.log", "20261205-101500-x.log", "notes.txt"],
            sorted(f.name for f in self.p.runs.iterdir()),
        )
        self.assertEqual([], ph.prune_run_logs(self.racine / "absent"))

    def test_newest_run_log_takes_the_latest_regular_log(self):
        self.assertIsNone(ph.newest_run_log(self.racine / "absent"))
        self.p.runs.mkdir(parents=True)
        self.assertIsNone(ph.newest_run_log(self.p.runs))
        for nom, temps in (
            ("20261207-101500-b.log", 200),
            ("20261207-101500-a.log", 200),
            ("20261208-090000-x.log", 100),
        ):
            (self.p.runs / nom).write_text("")
            os.utime(self.p.runs / nom, (temps, temps))
        # Plus récents, mais ni des journaux ni des fichiers ordinaires.
        (self.p.runs / "notes.txt").write_text("")
        (self.p.runs / "zz.log").mkdir()
        (self.p.runs / "zzz.log").symlink_to(self.p.runs / "notes.txt")
        # La date de modification d'abord, le nom départage.
        self.assertEqual(
            self.p.runs / "20261207-101500-b.log", ph.newest_run_log(self.p.runs)
        )

    def test_run_log_summary(self):
        issue = ph.RunOutcome(
            1,
            "failed",
            [
                mb.CheckResult("create_and_sync", "task created", "ok"),
                mb.CheckResult(
                    "create_and_sync", "task synced", "fail", "not synced\ntrace"
                ),
                mb.CheckResult("chat_push", "ntfy link", "skip", "no link"),
            ],
            [Path("/nonexistent/out/create_and_sync_task_synced.png")],
        )
        self.assertEqual(
            [
                "== bench summary",
                "duration: 65 s",
                "exit: code 1 (failed)",
                "checks: 1 OK, 1 FAIL, 1 SKIP",
                "  [OK] create_and_sync › task created",
                "  [FAIL] create_and_sync › task synced — not synced",
                "      trace",
                "  [SKIP] chat_push › ntfy link — no link",
                "screenshots:",
                "  /nonexistent/out/create_and_sync_task_synced.png",
            ],
            ph.run_log_summary(issue, 65.4),
        )
        delai = ph.run_log_summary(ph.RunOutcome(None, ph.TIMEOUT, [], []), 1800)
        self.assertIn("exit: timeout (no exit code)", delai)
        self.assertIn("checks: none", delai)
        self.assertIn("screenshots: none", delai)
        arret = ph.run_log_summary(None, 3, error="cannot start run.py", cancelled=True)
        self.assertIn("exit: error: cannot start run.py", arret)
        self.assertIn("cancelled: the bench stopped run.py", arret)

    def test_uia_env_carries_only_bench_urls(self):
        env = self.env()
        self.assertEqual(mb.check_uia_env(env, LAN, mb.PORTS), [])
        self.assertEqual(self.u["https"], env["UIA_SYNC_SERVER"])
        self.assertEqual(self.u["https"], env["UIA_CHAT_SERVER"])
        env["UIA_SYNC_SERVER"] = "https://demo.example.com"
        self.assertEqual(mb.check_uia_env(env, LAN, mb.PORTS), ["UIA_SYNC_SERVER"])

    def test_check_uia_env_names_each_url_off_the_bench(self):
        mauvais = {
            "UIA_SYNC_SERVER": f"https://{LAN}:443",
            "UIA_CHAT_SERVER": f"https://{LAN}:{mb.PORTS['odoo']}",
            "UIA_NTFY_LINK": nm.build_link(
                "https://ntfy.example.com",
                "tk_x",
                "abc",
                60,
                odoo_url=self.u["ntfy_http"],
            ),
            "UIA_OTHER_SERVER": f"https://{LAN}:{mb.PORTS['https']}@example.com",
            "UIA_SELF_LOGIN": "https://example.com",
        }
        self.assertEqual(
            ["UIA_CHAT_SERVER", "UIA_NTFY_LINK", "UIA_OTHER_SERVER", "UIA_SYNC_SERVER"],
            mb.check_uia_env(mauvais, LAN, mb.PORTS),
        )
        # Sans adresse LAN connue, aucune URL n'est celle du banc.
        self.assertEqual(
            ["UIA_CHAT_SERVER", "UIA_NTFY_LINK", "UIA_SYNC_SERVER"],
            mb.check_uia_env(self.env(), None, mb.PORTS),
        )
        # Une clé d'URL que uia_env pose toujours ne peut pas manquer.
        self.assertEqual(
            ["UIA_CHAT_SERVER", "UIA_NTFY_LINK", "UIA_SYNC_SERVER"],
            mb.check_uia_env({}, LAN, mb.PORTS),
        )

    def test_uia_env_values(self):
        env = self.env(scheme="http")
        self.assertEqual(self.u["http"], env["UIA_SYNC_SERVER"])
        self.assertEqual("1", env["UIA_ALLOW_HTTP"])
        self.assertEqual("0", self.env()["UIA_ALLOW_HTTP"])
        self.assertEqual("Bench project", env["UIA_SYNC_PROJECT"])
        self.assertEqual("S", env["UIA_SERIAL"])
        self.assertEqual("mobile_bench", env["UIA_CHAT_DB"])
        self.assertEqual("bench_phone", env["UIA_SELF_LOGIN"])
        self.assertEqual(SECRETS["BENCH_PHONE_PASSWORD"], env["UIA_SELF_PASSWORD"])
        self.assertEqual("bench_peer", env["UIA_PEER_LOGIN"])
        self.assertEqual(SECRETS["BENCH_PEER_PASSWORD"], env["UIA_PEER_PASSWORD"])
        self.assertEqual("1", env["UIA_BENCH_SETUP"])
        self.assertEqual(self.lien, env["UIA_NTFY_LINK"])
        # run.py attend un id de discuss.channel : vide, il prend la
        # conversation directe des deux utilisateurs.
        self.assertEqual("", env["UIA_CHAT_CHANNEL"])
        self.assertEqual("7", self.env(channel_id=7)["UIA_CHAT_CHANNEL"])
        with self.assertRaises(ValueError):
            self.env(scheme="ftp")

    def test_uia_env_logs_an_emulator_in_as_bench_emu(self):
        env = self.env(serial="emulator-5554")
        self.assertEqual("bench_emu", env["UIA_SELF_LOGIN"])
        self.assertEqual(SECRETS["BENCH_EMU_PASSWORD"], env["UIA_SELF_PASSWORD"])
        self.assertEqual("bench_peer", env["UIA_PEER_LOGIN"])
        self.assertEqual(SECRETS["BENCH_PEER_PASSWORD"], env["UIA_PEER_PASSWORD"])
        self.assertEqual("bench_emu", env["UIA_EMU_LOGIN"])
        self.assertEqual(SECRETS["BENCH_EMU_PASSWORD"], env["UIA_EMU_PASSWORD"])

    def test_uia_env_keeps_bench_phone_for_a_phone(self):
        # Un numéro de série qui ressemble à un émulateur sans l'être
        # reste un téléphone.
        for serial in ("0123456789ABCDEF", "emulator-", "my-emulator-5554"):
            env = self.env(serial=serial)
            self.assertEqual("bench_phone", env["UIA_SELF_LOGIN"], serial)
            self.assertEqual(
                SECRETS["BENCH_PHONE_PASSWORD"], env["UIA_SELF_PASSWORD"], serial
            )
            self.assertEqual("bench_emu", env["UIA_EMU_LOGIN"], serial)
            self.assertEqual(SECRETS["BENCH_EMU_PASSWORD"], env["UIA_EMU_PASSWORD"])

    def test_uia_env_carries_the_peer_url_and_token(self):
        env = self.env()
        self.assertEqual("", env["UIA_CALLPEER_URL"])
        self.assertEqual(SECRETS["BENCH_CALLPEER_TOKEN"], env["UIA_CALLPEER_TOKEN"])
        env = self.env(callpeer_url="http://127.0.0.1:40123")
        self.assertEqual("http://127.0.0.1:40123", env["UIA_CALLPEER_URL"])
        # L'URL du pair n'écoute que la boucle locale : check_uia_env ne la
        # compte pas parmi les URL qui doivent viser le banc.
        self.assertEqual([], mb.check_uia_env(env, LAN, mb.PORTS))

    def test_uia_env_file_is_0600_under_private_mobile_bench(self):
        utilisateur = self.racine / "private" / "mobile" / "uiautomator.env"
        mb.write_uia_env(self.p, self.env(), LAN, mb.PORTS)
        self.assertEqual(0o600, stat.S_IMODE(self.p.uia_env.stat().st_mode))
        self.assertEqual(0o700, stat.S_IMODE(self.p.private.stat().st_mode))
        self.assertEqual(self.env(), mb.load_env(self.p.uia_env)[0])
        self.assertFalse(utilisateur.exists())
        # Une URL hors du banc refuse l'écriture, en nommant la clé.
        avant = self.p.uia_env.read_text()
        env = self.env()
        env["UIA_CHAT_SERVER"] = "https://demo.example.com"
        with self.assertRaises(mb.BenchError) as e:
            mb.write_uia_env(self.p, env, LAN, mb.PORTS)
        self.assertIn("UIA_CHAT_SERVER", str(e.exception))
        self.assertEqual(avant, self.p.uia_env.read_text())

    def test_scenario_list_and_availability(self):
        self.assertEqual(
            ["migration_history", "create_and_sync", "a_very_long_scenario_name"],
            mb.parse_scenario_list(LIST_OUTPUT),
        )
        run = FakeRun(lambda a, k: (0, LIST_OUTPUT))
        self.assertTrue(
            ph.scenario_available(self.checkout, "create_and_sync", "python3", run=run)
        )
        ((argv, kw),) = run.calls
        self.assertEqual(
            ["python3", str(self.checkout / "test-uiautomator" / "run.py"), "--list"],
            argv,
        )
        self.assertEqual(self.checkout, Path(kw["cwd"]))
        self.assertFalse(
            ph.scenario_available(self.checkout, "bench_setup", "python3", run=run)
        )
        # Un run.py qui échoue, bloque ou manque ne liste rien.
        echec = FakeRun(lambda a, k: (1, LIST_OUTPUT))
        self.assertFalse(
            ph.scenario_available(
                self.checkout, "create_and_sync", "python3", run=echec
            )
        )

        def bloque(argv, **kw):
            raise subprocess.TimeoutExpired(argv, 60)

        self.assertFalse(
            ph.scenario_available(
                self.checkout, "create_and_sync", "python3", run=bloque
            )
        )
        vide = FakeRun()
        self.assertFalse(
            ph.scenario_available(
                self.racine / "x", "create_and_sync", "python3", run=vide
            )
        )
        self.assertEqual([], vide.calls)

    def test_tests_checkout_defaults_to_the_app_repository(self):
        self.assertEqual(
            self.racine / "mobile" / "erplibre_home_mobile",
            ph.tests_checkout(self.racine, mb.default_state()),
        )
        self.assertEqual(
            self.racine / "elsewhere",
            ph.tests_checkout(self.racine, {"tests_checkout": "elsewhere"}),
        )
        self.assertEqual(
            Path("/abs/uia"),
            ph.tests_checkout(self.racine, {"tests_checkout": "/abs/uia"}),
        )

    def test_screenshots_since_keeps_newer_png_only(self):
        sortie = self.racine / "out"
        sortie.mkdir()
        for nom, temps in (("old.png", 100), ("new_b.png", 300), ("new_a.png", 200)):
            (sortie / nom).write_bytes(b"")
            os.utime(sortie / nom, (temps, temps))
        (sortie / "new.xml").write_text("<x/>")
        os.utime(sortie / "new.xml", (300, 300))
        self.assertEqual(
            [sortie / "new_a.png", sortie / "new_b.png"],
            mb.screenshots_since(sortie, 150),
        )
        self.assertEqual([], mb.screenshots_since(self.racine / "absent", 0))

    def test_xml_texts_lists_the_visible_texts_in_order(self):
        dump = self.racine / "dump.xml"
        dump.write_text(
            "<?xml version='1.0' encoding='UTF-8'?><hierarchy rotation='0'>"
            "<node text='Applications' content-desc=''>"
            "<node text='' content-desc='Add'/>"
            "<node text='  ' content-desc='Retour'/></node>"
            "<node text='Login' content-desc='Login button'/></hierarchy>",
            encoding="utf-8",
        )
        self.assertEqual(
            ["Applications", "Add", "Retour", "Login", "Login button"],
            mb.xml_texts(dump),
        )
        dump.write_text("<hierarchy><node", encoding="utf-8")
        self.assertEqual([], mb.xml_texts(dump))
        self.assertEqual([], mb.xml_texts(self.racine / "absent.xml"))

    def test_run_scenarios_sets_uia_config_and_ssl_cert_file(self):
        self.poser_banc()
        popen = RunPopen(lambda pid: FinishedProcess(pid, RUN_OUTPUT, 1))
        lignes = []
        # Un PATH sans répertoire système : il ne sert qu'à voir passer la
        # valeur, et n'atteint aucun sudo.
        environ = {
            "PATH": "/opt/bench/bin",
            "UIA_SYNC_SERVER": "https://demo.example.com",
            "UIA_CONFIG": "/elsewhere.env",
        }
        out = ph.run_scenarios(
            self.p,
            self.checkout,
            ["create_and_sync", "chat_push"],
            "S",
            "python3",
            popen=popen,
            on_line=lignes.append,
            environ=environ,
            kill=popen.kill,
            lang="en",
        )
        ((argv, kw),) = popen.calls
        self.assertEqual(
            [
                "python3",
                str(self.checkout / "test-uiautomator" / "run.py"),
                "create_and_sync",
                "chat_push",
                "--serial",
                "S",
            ],
            argv,
        )
        env = kw["env"]
        self.assertEqual(str(self.p.uia_env), env["UIA_CONFIG"])
        self.assertEqual(str(self.p.tls_ca / "ca.crt"), env["SSL_CERT_FILE"])
        # Une variable UIA_* héritée l'emporterait sur le fichier du banc.
        self.assertNotIn("UIA_SYNC_SERVER", env)
        self.assertEqual("en", env["UIA_LANG"])
        self.assertEqual("/opt/bench/bin", env["PATH"])
        self.assertEqual("1", env["PYTHONUNBUFFERED"])
        self.assertTrue(kw["start_new_session"])
        self.assertEqual(self.checkout, Path(kw["cwd"]))
        self.assertEqual(1, out.code)
        self.assertEqual("failed", out.meaning)
        self.assertEqual(3, len(out.results))
        self.assertIn("  [OK] create_and_sync › task created", lignes)
        self.assertEqual([], popen.signals)

    def test_run_scenarios_refuses_an_env_off_the_bench(self):
        env = self.env()
        env["UIA_SYNC_SERVER"] = "https://demo.example.com"
        self.poser_banc(env)
        popen = RunPopen(lambda pid: FinishedProcess(pid, "", 0))
        with self.assertRaises(mb.BenchError) as e:
            ph.run_scenarios(self.p, self.checkout, [], "S", "python3", popen=popen)
        self.assertIn("UIA_SYNC_SERVER", str(e.exception))
        self.assertEqual([], popen.calls)
        # Sans fichier du banc, les URL manquent : rien ne part non plus.
        self.p.uia_env.unlink()
        with self.assertRaises(mb.BenchError):
            ph.run_scenarios(self.p, self.checkout, [], "S", "python3", popen=popen)
        self.assertEqual([], popen.calls)

        # Un interpréteur absent se lit comme un refus du banc.
        def absent(argv, **kw):
            raise FileNotFoundError(argv[0])

        self.poser_banc()
        with self.assertRaises(mb.BenchError):
            ph.run_scenarios(self.p, self.checkout, [], "S", "nope", popen=absent)
        # Un checkout sans run.py ne lance rien.
        self.poser_banc()
        with self.assertRaises(mb.BenchError):
            ph.run_scenarios(self.p, self.racine / "x", [], "S", "python3", popen=popen)
        self.assertEqual([], popen.calls)

    def test_run_scenarios_timeout_kills_the_group(self):
        self.poser_banc()
        hanging_popen = RunPopen(lambda pid: HangingProcess(pid, "== chat_push — C\n"))
        lignes = []
        out = ph.run_scenarios(
            self.p,
            self.checkout,
            ["chat_push"],
            "S",
            "python3",
            popen=hanging_popen,
            on_line=lignes.append,
            timeout=5,
            clock=fake_clock_stepping(10),
            kill=hanging_popen.kill,
            grace=0,
        )
        self.assertEqual(out.meaning, "timeout")
        self.assertIsNone(out.code)
        self.assertTrue(hanging_popen.group_killed)
        self.assertEqual({4242}, {pid for pid, _s in hanging_popen.signals})
        self.assertEqual(["== chat_push — C"], lignes)

    def test_run_scenarios_ends_when_run_py_exits_with_its_pipe_held(self):
        # Un processus lancé par run.py garde le tube ouvert : la fin de
        # sortie n'arrive pas, et l'issue suit quand même le code de run.py.
        self.poser_banc()
        libere = threading.Event()
        self.addCleanup(libere.set)

        class TubeTenu:
            def __iter__(self):
                libere.wait(30)
                yield from ()

        def fabrique(pid):
            processus = FinishedProcess(pid, "", 0)
            processus.stdout = TubeTenu()
            return processus

        popen = RunPopen(fabrique)
        out = ph.run_scenarios(
            self.p,
            self.checkout,
            [],
            "S",
            "python3",
            popen=popen,
            on_line=lambda ligne: None,
            timeout=100,
            clock=fake_clock_stepping(1),
            kill=popen.kill,
        )
        self.assertEqual((0, "ok"), (out.code, out.meaning))
        self.assertEqual([], popen.signals)

    def test_run_scenarios_lists_the_screenshots_of_the_run(self):
        self.poser_banc()
        sortie = self.checkout / "test-uiautomator" / "out"
        sortie.mkdir()
        (sortie / "old.png").write_bytes(b"")
        os.utime(sortie / "old.png", (100, 100))

        def fabrique(pid):
            (sortie / "chat_push_x.png").write_bytes(b"")
            return FinishedProcess(pid, SUMMARY, 1)

        out = ph.run_scenarios(
            self.p,
            self.checkout,
            ["chat_push"],
            "S",
            "python3",
            popen=RunPopen(fabrique),
            on_line=lambda ligne: None,
        )
        self.assertEqual([sortie / "chat_push_x.png"], out.screenshots)


if __name__ == "__main__":
    unittest.main()
