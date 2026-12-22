#!/usr/bin/env python3
# © 2026 TechnoLibre (http://www.technolibre.ca)
# License AGPL-3.0 or later (http://www.gnu.org/licenses/agpl)
"""La production de Tryton : installateur, unités, run.py, nginx et VM.

Rien n'est installé ni créé : l'installateur tourne sur le système simulé
de test_tryton_install_native, ses racines de production (/opt, /var/lib,
/etc, /etc/systemd/system) déplacées dans un dossier jetable ; les
commandes de la VM sont lues et leur syntaxe vérifiée par « bash -n » ; le
site nginx est écrit par le vrai script dans un dossier jetable.

Ce qui se garde :
- un compte système à l'instance fait tourner gunicorn, trytond-cron et
  trytond-worker, trois unités du système après PostgreSQL, activées au
  démarrage ; trytond-admin et les données de démonstration tournent sous
  ce compte ;
- trytond.conf est root:<compte> en 0640, porte [queue] worker = True et,
  derrière nginx, num_proxies = 1 avec gunicorn sur 127.0.0.1 ; en accès
  direct, gunicorn écoute partout et aucun X-Forwarded-* n'est cru ;
- gunicorn est épinglé et installé dans le venv ; aucun secret sur argv ;
- relancer une installation finie ne refait rien ; un mode différent de
  celui du registre est refusé ;
- run.py mène les trois unités par sudo systemctl et lit le journal ;
- le site nginx de Tryton n'a ni websocket ni longpolling, et le site
  d'Odoo reste celui d'avant ;
- la VM de production : commande depuis /opt/erplibre, bloc nginx sans
  config.conf d'Odoo, URL du suivi et ligne du guide selon le mode.
"""

import base64
import contextlib
import importlib.util
import io
import json
import os
import shlex
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

sys.argv = ["todo.py"]
RACINE = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(RACINE))
sys.path.insert(0, str(RACINE / "test"))

from test_tryton_install_native import Base, FauxRunner, Systeme  # noqa: E402
from test_tryton_run import FauxSysteme  # noqa: E402

from script.nginx import deploy_nginx_and_certbot as ngx  # noqa: E402
from script.todo import qemu_erp as erp  # noqa: E402
from script.todo import qemu_install_monitor as mon  # noqa: E402
from script.todo.qemu_erp import access  # noqa: E402
from script.todo.qemu_erp import erpnext as en  # noqa: E402
from script.todo.qemu_erp import tryton as tq  # noqa: E402
from script.todo.qemu_install import nginx_kit_b64  # noqa: E402
from script.todo.todo import TODO  # noqa: E402
from script.todo.todo_i18n import t  # noqa: E402
from script.tryton import (  # noqa: E402
    install_native,
    lib_tryton,
    native_prod,
    run,
    units,
)

_spec = importlib.util.spec_from_file_location(
    "deploy_qemu", RACINE / "script" / "qemu" / "deploy_qemu.py"
)
dq = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(dq)

CMD = tq.install_cmd("8.0")
ODOO_18 = "make install_os && make install_odoo_18"
NGX_PY = "script/nginx/deploy_nginx_and_certbot.py"
PAGE = '<script src="dist/tryton-sao.js"></script>'
# Valeurs inventées, dans les noms réservés à la documentation.
DOMAINE = "erp.example.org"
COURRIEL = "admin@example.org"
PVE = {"target": "root@pve.example", "addr": "198.51.100.5"}
NGINX_MODES = (access.SELF_SIGNED, access.HTTP, access.LETSENCRYPT)


def bash_ok(cmd):
    r = subprocess.run(
        ["bash", "-n", "-c", cmd], capture_output=True, text=True
    )
    return r.returncode == 0, r.stderr


# ---------------------------------------------------------------------------
# Cœur pur
# ---------------------------------------------------------------------------


class TestLeCoeur(unittest.TestCase):
    def test_gunicorn_is_pinned_and_installed_in_production_only(self):
        pin = lib_tryton.read_pin(str(RACINE))
        self.assertRegex(pin["gunicorn"], r"^[0-9]+\.[0-9]+\.[0-9]+$")
        self.assertNotIn(
            f"gunicorn=={pin['gunicorn']}", lib_tryton.requirements(pin)
        )
        self.assertIn(
            f"gunicorn=={pin['gunicorn']}",
            lib_tryton.requirements(pin, prod=True),
        )

    def test_a_pin_without_gunicorn_is_refused(self):
        data = json.loads((RACINE / lib_tryton.PIN_JSON).read_text())
        for valeur in (None, "27", "x.y.z"):
            with self.subTest(valeur):
                serie = data["series"][data["default"]]
                if valeur is None:
                    serie.pop("gunicorn", None)
                else:
                    serie["gunicorn"] = valeur
                with self.assertRaises(lib_tryton.PinError):
                    lib_tryton.parse_pin(data)

    def test_the_development_conf_is_unchanged(self):
        conf = lib_tryton.render_trytond_conf(
            "tryton_demo", "abc", 8000, "/s", "/d", "fr"
        )
        self.assertEqual(
            "[database]\n"
            "uri = postgresql://tryton_demo:abc@127.0.0.1:5432/\n"
            "path = /d\n"
            "language = fr\n"
            "\n"
            "[web]\n"
            "listen = 127.0.0.1:8000\n"
            "root = /s\n",
            conf,
        )

    def test_the_production_conf(self):
        conf = lib_tryton.render_trytond_conf(
            "tryton_demo",
            "abc",
            8000,
            "/s",
            "/d",
            "fr",
            host="0.0.0.0",
            num_proxies=1,
            queue_worker=True,
        )
        self.assertIn("listen = 0.0.0.0:8000\n", conf)
        self.assertIn("num_proxies = 1\n", conf)
        self.assertTrue(conf.endswith("\n[queue]\nworker = True\n"))

    def test_the_production_layout(self):
        lay = lib_tryton.prod_layout("demo")
        self.assertEqual("tryton_demo", lay["user"])
        self.assertEqual("/opt/erplibre-tryton/demo/venv", lay["venv"])
        self.assertEqual("/opt/erplibre-tryton/demo/sao", lay["sao"])
        self.assertEqual("/opt/erplibre-tryton/.python", lay["python"])
        self.assertEqual("/var/lib/erplibre-tryton/demo", lay["data"])
        self.assertEqual(
            "/etc/erplibre-tryton/demo/trytond.conf", lay["config"]
        )


class TestLesUnites(unittest.TestCase):
    def rendu(self, host="127.0.0.1"):
        return units.render_prod_units(
            "demo",
            "tryton_demo",
            "/opt/t/venv",
            "/etc/t/trytond.conf",
            "/var/lib/t",
            "tryton_demo",
            host,
            8000,
        )

    def test_three_system_units_after_postgresql(self):
        textes = self.rendu()
        self.assertEqual(list(units.prod_unit_names("demo")), list(textes))
        for nom, texte in textes.items():
            with self.subTest(nom):
                self.assertIn("User=tryton_demo\n", texte)
                self.assertIn("Group=tryton_demo\n", texte)
                self.assertIn("After=network-online.target postgresql", texte)
                self.assertIn("Wants=postgresql.service\n", texte)
                self.assertIn("WantedBy=multi-user.target\n", texte)
                self.assertIn("ReadWritePaths=/var/lib/t\n", texte)
                self.assertIn("ProtectSystem=strict\n", texte)
                self.assertIn("NoNewPrivileges=yes\n", texte)

    def test_gunicorn_serves_the_trytond_application(self):
        serveur, cron, worker = self.rendu().values()
        self.assertIn(
            "Environment=TRYTOND_CONFIG=/etc/t/trytond.conf", serveur
        )
        self.assertIn(
            "Environment=TRYTOND_DATABASE_NAMES=tryton_demo", serveur
        )
        self.assertIn(
            "ExecStart=/opt/t/venv/bin/gunicorn --no-control-socket"
            " --workers 2 --bind 127.0.0.1:8000 --timeout 120"
            " --access-logfile - trytond.application:app\n",
            serveur,
        )
        self.assertIn(
            "ExecStart=/opt/t/venv/bin/trytond-cron -c /etc/t/trytond.conf"
            " -d tryton_demo -n 1\n",
            cron,
        )
        self.assertIn("bin/trytond-worker -c /etc/t/trytond.conf", worker)
        self.assertIn(
            "--bind 0.0.0.0:8000",
            self.rendu("0.0.0.0")["erplibre-tryton-demo.service"],
        )

    def test_direct_gunicorn_serves_slow_clients_on_threads(self):
        """Sans nginx devant lui, gunicorn prend gthread et ses fils ;
        derrière nginx, l'ouvrier sync reste, et la ligne est la même."""
        serveur = "erplibre-tryton-demo.service"
        direct = self.rendu("0.0.0.0")[serveur]
        self.assertIn(
            "ExecStart=/opt/t/venv/bin/gunicorn --no-control-socket"
            " --workers 2 --worker-class gthread --threads 4"
            " --bind 0.0.0.0:8000 --timeout 120"
            " --access-logfile - trytond.application:app\n",
            direct,
        )
        for host in units.LOOPBACK_HOSTS:
            with self.subTest(host):
                self.assertNotIn("--worker-class", self.rendu(host)[serveur])
                self.assertNotIn("--threads", self.rendu(host)[serveur])
        # Les unités cron et worker ne changent pas avec l'adresse.
        proxy = self.rendu()
        for nom in units.prod_unit_names("demo")[1:]:
            self.assertEqual(proxy[nom], self.rendu("0.0.0.0")[nom])

    def test_a_path_with_a_space_is_refused(self):
        with self.assertRaises(ValueError):
            units.render_prod_units(
                "demo", "u", "/opt/a b", "/c", "/d", "db", "127.0.0.1", 8000
            )


# ---------------------------------------------------------------------------
# Installateur, --mode prod
# ---------------------------------------------------------------------------


class SystemeProd(Systeme):
    """Le système simulé, plus sudo -u, sudo cat, install -d, useradd."""

    def __init__(self, pin):
        super().__init__(pin)
        self.comptes = set()
        self.sous_compte = []  # (compte, argv, env, cwd, stdin)
        self.sondes_env = []

    def repondre(self, argv, cwd=None, env=None, stdin=None):
        argv = list(argv)
        if argv[:2] == ["sudo", "-u"] and argv[3:4] == ["env"]:
            compte, reste, vars_ = argv[2], argv[4:], {}
            while reste and "=" in reste[0]:
                cle, valeur = reste.pop(0).split("=", 1)
                vars_[cle] = valeur
            self.sous_compte.append((compte, reste, vars_, cwd, stdin))
            if reste[1:2] == ["-"]:
                fait = "-" if self.demo_faite else "CAD, company, chart"
                self.demo_faite = True
                return 0, f"ERPLIBRE_DEMO {fait}"
            return super().repondre(
                reste, cwd, {**(env or {}), **vars_}, stdin
            )
        if argv[:1] == ["env"] and argv[1].startswith("UV_PYTHON"):
            self.sondes_env.append(argv[1])
            return self.repondre(argv[2:], cwd, env, stdin)
        if argv[:2] == ["sudo", "cat"]:
            chemin = Path(argv[2])
            if chemin.exists():
                return 0, chemin.read_text()
            return 1, "No such file or directory"
        if argv[:3] == ["sudo", "rm", "-f"]:
            Path(argv[3]).unlink(missing_ok=True)
            return 0, ""
        if argv[:2] == ["id", "-u"]:
            return (0, "999") if argv[2] in self.comptes else (1, "no user")
        if argv[:2] == ["sudo", "useradd"]:
            self.comptes.add(argv[-1])
            return 0, ""
        if argv[:3] == ["sudo", "install", "-d"]:
            for chemin in argv[3:]:
                if chemin.startswith("/"):
                    Path(chemin).mkdir(parents=True, exist_ok=True)
            return 0, ""
        if argv[1:3] == ["pip", "install"]:
            code, out = super().repondre(argv, cwd, env, stdin)
            if any(a.startswith("gunicorn==") for a in argv):
                self.versions["gunicorn"] = self.pin["gunicorn"]
            return code, out
        return super().repondre(argv, cwd, env, stdin)


class FauxRunnerProd(FauxRunner):
    """Le Runner simulé, qui note chaque écriture et ses droits."""

    def __init__(self, systeme, dry_run=False):
        super().__init__(systeme, dry_run)
        self.ecrits = []

    def write(
        self, path, text, mode=0o600, sudo=False, owner=None, group=None
    ):
        self.ecrits.append((str(path), mode, sudo, owner, group))
        super().write(path, text, mode, sudo, owner, group)


class BaseProd(Base):
    def setUp(self):
        super().setUp()
        prod = Path(self.tmp.name, "prod")
        self.roots = {
            "code": str(prod / "opt" / "erplibre-tryton"),
            "data": str(prod / "var" / "lib" / "erplibre-tryton"),
            "etc": str(prod / "etc" / "erplibre-tryton"),
        }
        self.systemd = prod / "etc" / "systemd" / "system"
        self.systemd.mkdir(parents=True)
        for p in (
            mock.patch.dict(lib_tryton.PROD_ROOTS, self.roots),
            mock.patch.object(native_prod, "SYSTEMD_DIR", str(self.systemd)),
        ):
            p.start()
            self.addCleanup(p.stop)
        ancien = self.systeme
        self.systeme = SystemeProd(self.pin)
        self.systeme.urls = ancien.urls
        self.systeme.paquets = ancien.paquets
        self.lay = lib_tryton.prod_layout("demo")
        self.page = PAGE

    def installer_prod(self, *extra, faits=None, dry_run=False):
        runner = FauxRunnerProd(self.systeme, dry_run=dry_run)
        sortie = io.StringIO()
        faits = {
            **{
                "os_id": "debian",
                "version_id": "13",
                "machine": "x86_64",
                "has_systemd": True,
                "user": "dev",
                "uid": 1000,
                "registry_committable": False,
                "port_free": lambda port: True,
                "http_get": lambda url: self.page,
                "sleep": lambda s: None,
            },
            **(faits or {}),
        }
        with contextlib.redirect_stdout(sortie):
            code = install_native.main(
                ["--instance", "demo", "--yes", "--mode", "prod", *extra],
                facts=faits,
                runner=runner,
            )
        self.texte = "\n".join(runner.sortie) + sortie.getvalue()
        return code, runner

    def lances(self, runner):
        return [" ".join(a) for a, _i, _e in runner.lances]


class TestLInstallationDeProduction(BaseProd):
    def test_production_complete(self):
        code, runner = self.installer_prod()
        self.assertEqual(0, code, self.texte)
        lances = self.lances(runner)
        for etape in (
            "System account",
            "Production directories",
            "Code permissions",
            "systemd services",
        ):
            self.assertIn(t(etape), self.texte)
        # Le compte système, sans shell, chez lui dans les données.
        useradd = next(a for a, _i, _e in runner.lances if "useradd" in a)
        self.assertIn("--system", useradd)
        self.assertEqual("tryton_demo", useradd[-1])
        self.assertEqual(
            self.lay["data"], useradd[useradd.index("--home-dir") + 1]
        )
        self.assertIn("nologin", " ".join(useradd) + " /bin/false")
        # Les dossiers : données au compte seul, configuration lisible du
        # groupe, code au compte qui installe.
        self.assertIn(
            "sudo install -d -o tryton_demo -g tryton_demo -m 700 "
            + self.lay["data"],
            lances,
        )
        self.assertIn(
            "sudo install -d -o root -g tryton_demo -m 750 " + self.lay["etc"],
            lances,
        )
        self.assertTrue(
            any(
                a.startswith("sudo install -d -o dev -m 755")
                and a.endswith(self.lay["code"])
                for a in lances
            )
        )
        # gunicorn épinglé, Python d'uv sous /opt, venv par copie.
        pip = next(a for a, _i, _e in runner.lances if "pip" in a)
        self.assertIn(f"gunicorn=={self.pin['gunicorn']}", pip)
        env_uv = next(
            e for a, _i, e in runner.lances if a[1:3] == ["python", "install"]
        )
        self.assertEqual(self.lay["python"], env_uv["UV_PYTHON_INSTALL_DIR"])
        self.assertEqual("copy", env_uv["UV_LINK_MODE"])
        self.assertIn(
            f"UV_PYTHON_INSTALL_DIR={self.lay['python']}",
            self.systeme.sondes_env,
        )
        # trytond.conf : root:tryton_demo 0640, file d'attente, mandataire.
        self.assertIn(
            (self.lay["config"], 0o640, True, "root", "tryton_demo"),
            runner.ecrits,
        )
        conf = Path(self.lay["config"]).read_text()
        self.assertIn("listen = 127.0.0.1:8000\n", conf)
        self.assertIn("num_proxies = 1\n", conf)
        self.assertIn("[queue]\nworker = True\n", conf)
        self.assertIn(f"path = {self.lay['data']}\n", conf)
        self.assertIn(f"root = {self.lay['sao']}\n", conf)

    def test_admin_and_demo_run_as_the_instance_account(self):
        code, runner = self.installer_prod()
        self.assertEqual(0, code, self.texte)
        secrets = (self.etat("demo") / "secrets.env").read_text()
        valeurs = dict(ligne.split("=", 1) for ligne in secrets.splitlines())
        self.assertEqual(
            0o600, (self.etat("demo") / "secrets.env").stat().st_mode & 0o777
        )
        for argv, _stdin, _env in runner.lances:
            for secret in valeurs.values():
                self.assertNotIn(secret, " ".join(argv))
        comptes = {c for c, *_r in self.systeme.sous_compte}
        self.assertEqual({"tryton_demo"}, comptes)
        admin = next(
            s for s in self.systeme.sous_compte if "trytond-admin" in s[1][0]
        )
        self.assertEqual({"TRYTONPASSFILE": self.lay["passfile"]}, admin[2])
        self.assertEqual("/", admin[3])
        self.assertEqual(self.systeme.mdp_lu, valeurs["ADMIN_PASSWORD"] + "\n")
        self.assertIn(
            (self.lay["passfile"], 0o600, True, "tryton_demo", "tryton_demo"),
            runner.ecrits,
        )
        self.assertFalse(Path(self.lay["passfile"]).exists())
        demo = next(s for s in self.systeme.sous_compte if s[1][1:2] == ["-"])
        self.assertEqual(Path(install_native.DEMO_SCRIPT).read_text(), demo[4])
        self.assertEqual(self.lay["config"], demo[1][demo[1].index("-c") + 1])

    def test_three_units_enabled_and_started(self):
        code, runner = self.installer_prod()
        self.assertEqual(0, code, self.texte)
        noms = units.prod_unit_names("demo")
        for nom in noms:
            with self.subTest(nom):
                chemin = self.systemd / nom
                self.assertIn("User=tryton_demo", chemin.read_text())
                self.assertIn(
                    (str(chemin), 0o644, True, "root", "root"), runner.ecrits
                )
        lances = self.lances(runner)
        self.assertIn("sudo systemctl daemon-reload", lances)
        self.assertIn("sudo systemctl enable " + " ".join(noms), lances)
        self.assertIn("sudo systemctl restart " + " ".join(noms), lances)
        self.assertFalse(any("systemctl --user" in a for a in lances))
        self.assertFalse(any("linger" in a for a in lances))
        fiche = json.loads((self.racine / lib_tryton.REGISTRY).read_text())[
            "instances"
        ]["demo"]
        self.assertEqual("prod", fiche["mode"])
        self.assertEqual(list(noms), fiche["units"])
        self.assertEqual(lib_tryton.WEB_PROXY, fiche["web"])
        self.assertEqual("127.0.0.1", fiche["bind"])
        self.assertEqual("tryton_demo", fiche["user"])
        self.assertNotIn("log", fiche)

    def test_direct_listens_everywhere_and_trusts_no_proxy(self):
        code, _runner = self.installer_prod("--web", lib_tryton.WEB_DIRECT)
        self.assertEqual(0, code, self.texte)
        conf = Path(self.lay["config"]).read_text()
        self.assertIn("listen = 0.0.0.0:8000\n", conf)
        self.assertNotIn("num_proxies", conf)
        serveur = (self.systemd / units.prod_unit_names("demo")[0]).read_text()
        self.assertIn("--bind 0.0.0.0:8000", serveur)

    def test_a_finished_install_does_nothing_again(self):
        self.assertEqual(0, self.installer_prod()[0], self.texte)
        code, runner = self.installer_prod()
        self.assertEqual(0, code, self.texte)
        lances = self.lances(runner)
        for interdit in (
            "useradd",
            "pip install",
            "npm install",
            "trytond-admin",
            "systemctl restart",
        ):
            self.assertFalse(
                any(interdit in a for a in lances), (interdit, lances)
            )
        self.assertIn(
            "sudo systemctl start " + " ".join(units.prod_unit_names("demo")),
            lances,
        )
        self.assertEqual(
            [], [e for e in runner.ecrits if e[2] and "trytond.conf" in e[0]]
        )

    def test_a_page_that_never_serves_sao_fails(self):
        self.page = ""
        code, _runner = self.installer_prod()
        self.assertEqual(1, code)
        self.assertIn("journalctl -u erplibre-tryton-demo.service", self.texte)

    def test_the_other_mode_of_the_same_instance_is_refused(self):
        registre = self.racine / lib_tryton.REGISTRY
        registre.parent.mkdir(parents=True)
        registre.write_text(
            json.dumps({"instances": {"demo": {"mode": "dev", "port": 8000}}})
        )
        code, runner = self.installer_prod()
        self.assertEqual(1, code)
        self.assertEqual([], runner.lances)
        self.assertIn("dev", self.texte)

    def test_dry_run_writes_nothing(self):
        code, runner = self.installer_prod(dry_run=True)
        self.assertEqual(0, code, self.texte)
        for racine in self.roots.values():
            self.assertFalse(Path(racine).exists(), racine)
        self.assertEqual([], list(self.systemd.iterdir()))
        self.assertTrue(any("useradd" in a for a in self.lances(runner)))

    def test_the_steps_order(self):
        noms = [nom for nom, _f in native_prod.STEPS]
        self.assertLess(
            noms.index("System account"), noms.index("Production directories")
        )
        self.assertLess(
            noms.index("sao web client"), noms.index("Code permissions")
        )
        self.assertLess(
            noms.index("Demo data"), noms.index("systemd services")
        )
        self.assertEqual("Instance record", noms[-1])


# ---------------------------------------------------------------------------
# run.py
# ---------------------------------------------------------------------------


class TestRunEnProduction(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.racine = tmp.name
        self.noms = list(units.prod_unit_names("demo"))
        registre = Path(self.racine, lib_tryton.REGISTRY)
        registre.parent.mkdir(parents=True)
        registre.write_text(
            json.dumps(
                {
                    "instances": {
                        "demo": {
                            "mode": "prod",
                            "unit": self.noms[0],
                            "units": self.noms,
                            "url": "http://127.0.0.1:8000",
                            "version": "8.0.15",
                        }
                    }
                }
            )
        )
        self.systeme = FauxSysteme()

    def main(self, *argv):
        sortie = io.StringIO()
        with contextlib.redirect_stdout(sortie):
            code = run.main(
                list(argv),
                root=self.racine,
                system=self.systeme,
                sleep=lambda s: None,
            )
        return code, sortie.getvalue()

    def test_start_restart_stop_drive_the_three_units(self):
        for action in ("start", "restart", "stop"):
            with self.subTest(action):
                self.systeme.appels.clear()
                code, _texte = self.main(action, "--instance", "demo")
                self.assertEqual(0, code)
                self.assertIn(
                    ["sudo", "systemctl", action, *self.noms],
                    self.systeme.appels,
                )

    def test_status_reads_the_three_units_without_sudo(self):
        """Une instance de production ne tourne que si le serveur, les
        tâches planifiées et la file tournent : is-active les lit toutes,
        sans sudo, et start relance l'instance dont l'une est tombée."""
        self.systeme.actif, self.systeme.page = True, PAGE
        code, texte = self.main("status")
        self.assertEqual(0, code)
        self.assertIn(
            ["systemctl", "is-active", "--quiet", *self.noms],
            self.systeme.appels,
        )
        self.assertIn("demo", texte)

    def test_logs_read_the_journal(self):
        code, _texte = self.main("logs", "--instance", "demo")
        self.assertEqual(0, code)
        self.assertIn(
            [
                "sudo",
                "journalctl",
                "-u",
                self.noms[0],
                "-n",
                "40",
                "--no-pager",
            ],
            self.systeme.appels,
        )

    def test_an_unknown_instance(self):
        code, texte = self.main("start", "--instance", "autre")
        self.assertEqual(2, code)
        self.assertIn("autre", texte)


# ---------------------------------------------------------------------------
# Le site nginx
# ---------------------------------------------------------------------------


def site(*options, cwd=RACINE):
    """Le site que le script écrit avec `options`, et son code de sortie."""
    with tempfile.TemporaryDirectory() as tmp:
        conf = os.path.join(tmp, "site")
        r = subprocess.run(
            [
                sys.executable,
                NGX_PY,
                "--generate_nginx",
                "--default_server",
                "--nginx_conf",
                conf,
                "--domain",
                DOMAINE,
                *options,
            ],
            cwd=cwd,
            capture_output=True,
            text=True,
        )
        texte = Path(conf).read_text() if r.returncode == 0 else r.stderr
    return r.returncode, texte


SSL_AUTO = (
    "--ssl_exist",
    "--force_ssl_dir",
    "/etc/ssl/erplibre",
    "--no_certbot_options",
    "--redirect_any_host",
)


class TestLeSiteNginx(unittest.TestCase):
    def test_template_paths(self):
        self.assertEqual(
            "./script/nginx/template_nginx_odoo_18.0.txt",
            ngx.template_path("odoo", "18.0", False),
        )
        self.assertEqual(
            "./script/nginx/template_nginx_ssl_tryton.txt",
            ngx.template_path("tryton", "18.0", True),
        )

    def test_the_tryton_site_for_each_mode(self):
        for nom, options in (
            ("http", ("--behind_tls_proxy",)),
            ("selfsigned", SSL_AUTO),
            ("letsencrypt", ()),
        ):
            with self.subTest(nom):
                code, texte = site("--erp", "tryton", *options)
                self.assertEqual(0, code, texte)
                self.assertIn("server 127.0.0.1:8000;", texte)
                self.assertNotIn("PORT_HTTP", texte)
                for absent in ("websocket", "longpolling", "8069", "8072"):
                    self.assertNotIn(absent, texte)
                self.assertIn(
                    "X-Forwarded-For $proxy_add_x_forwarded_for", texte
                )
                self.assertIn("listen 80 default_server;", texte)
        code, texte = site("--erp", "tryton", *SSL_AUTO)
        self.assertIn("listen 443 ssl default_server;", texte)
        self.assertIn(
            "ssl_certificate /etc/ssl/erplibre/fullchain.pem;", texte
        )
        self.assertNotIn("letsencrypt", texte)
        self.assertIn("X-Forwarded-Host $http_host;", texte)
        code, texte = site("--erp", "tryton", "--behind_tls_proxy")
        self.assertTrue(texte.startswith(ngx.FORWARDED_PROTO_MAP))
        self.assertIn("X-Forwarded-Proto $erplibre_forwarded_proto;", texte)
        self.assertNotIn("X-Forwarded-Proto $scheme;", texte)

    def test_the_port_follows_the_option(self):
        code, texte = site("--erp", "tryton", "--default_port_http", "8100")
        self.assertEqual(0, code, texte)
        self.assertIn("server 127.0.0.1:8100;", texte)

    def test_the_odoo_site_is_the_same_with_or_without_erp(self):
        versions = sorted(
            p.name[len("template_nginx_odoo_") : -len(".txt")]
            for p in (RACINE / "script" / "nginx").glob(
                "template_nginx_odoo_*.txt"
            )
        )
        self.assertIn("18.0", versions)
        for version in versions:
            for options in ((), SSL_AUTO, ("--behind_tls_proxy",)):
                with self.subTest(version=version, options=options):
                    avant = site("--odoo_version", version, *options)
                    apres = site(
                        "--erp", "odoo", "--odoo_version", version, *options
                    )
                    self.assertEqual(0, avant[0], avant[1])
                    self.assertEqual(avant, apres)
                    self.assertIn("127.0.0.1:8069;", avant[1])

    def test_the_kit_carries_the_tryton_templates(self):
        with tempfile.TemporaryDirectory() as tmp:
            subprocess.run(
                ["tar", "-xzf", "-", "-C", tmp],
                input=base64.b64decode(nginx_kit_b64()),
                check=True,
            )
            for nom in (
                "template_nginx_tryton.txt",
                "template_nginx_ssl_tryton.txt",
            ):
                self.assertTrue(Path(tmp, "script", "nginx", nom).is_file())
            code, texte = site("--erp", "tryton", *SSL_AUTO, cwd=tmp)
            self.assertEqual(0, code, texte)


# ---------------------------------------------------------------------------
# La VM de production
# ---------------------------------------------------------------------------


def todo():
    return TODO.__new__(TODO)


class TestLeBlocNginx(unittest.TestCase):
    def test_each_nginx_mode_parses_and_names_the_tryton_site(self):
        for mode in NGINX_MODES:
            with self.subTest(mode):
                cmd = todo()._qemu_nginx_cmd(mode, DOMAINE, COURRIEL, tq.APP)
                ok, err = bash_ok(cmd)
                self.assertTrue(ok, err)
                self.assertIn(tq.NGINX_SITE_ARGS, cmd)
                for absent in (
                    "$SVC_DIR",
                    "proxy_mode",
                    "erplibre.service",
                    "--odoo_version",
                    "EL_WS",
                ):
                    self.assertNotIn(absent, cmd)
                m = access.get(mode)
                self.assertIn(f"EL_PURL={m.scheme}://127.0.0.1/;", cmd)
                self.assertIn(t("%s may still be starting") % "Tryton", cmd)

    def test_the_options_follow_the_mode(self):
        auto = todo()._qemu_nginx_cmd(access.SELF_SIGNED, app=tq.APP)
        self.assertIn("--ssl_exist --force_ssl_dir /etc/ssl/erplibre", auto)
        http = todo()._qemu_nginx_cmd(access.HTTP, app=tq.APP)
        self.assertIn("--behind_tls_proxy", http)
        le = todo()._qemu_nginx_cmd(
            access.LETSENCRYPT, DOMAINE, COURRIEL, tq.APP
        )
        certbot = le[le.index("--run_certbot") :]
        self.assertIn(tq.NGINX_SITE_ARGS, certbot[: certbot.index("then")])
        self.assertEqual("", todo()._qemu_nginx_cmd(access.DIRECT, app=tq.APP))

    def test_odoo_keeps_its_block(self):
        for mode in NGINX_MODES:
            with self.subTest(mode):
                odoo = todo()._qemu_nginx_cmd(mode, DOMAINE, COURRIEL)
                self.assertEqual(
                    odoo,
                    todo()._qemu_nginx_cmd(
                        mode, DOMAINE, COURRIEL, erp.DEFAULT
                    ),
                )
                self.assertIn('--odoo_version "$EL_V"', odoo)
                self.assertIn("proxy_mode = True", odoo)
                self.assertIn("127.0.0.1/web/login;", odoo)


def remote(mode, prod=True):
    web = {"access": mode, "domain": DOMAINE, "email": COURRIEL}
    return todo()._qemu_erplibre_remote_cmd(
        "develop", CMD, prod, web_access=web
    )


class TestLaCommandeDeProduction(unittest.TestCase):
    def test_each_mode_installs_from_opt(self):
        for mode in access.ALL_KEYS:
            with self.subTest(mode):
                cmd = remote(mode)
                ok, err = bash_ok(cmd)
                self.assertTrue(ok, err)
                self.assertIn(
                    f"cd /opt/erplibre && {tq.prod_cmd(CMD, mode)}", cmd
                )
                self.assertNotIn("erplibre.service", cmd)
                self.assertEqual(
                    access.get(mode).nginx, "== nginx (" in cmd, mode
                )

    def test_the_web_option_follows_the_mode(self):
        for mode in NGINX_MODES:
            self.assertIn("--mode prod --web proxy", tq.prod_cmd(CMD, mode))
        self.assertIn(
            "--mode prod --web direct", tq.prod_cmd(CMD, access.DIRECT)
        )
        self.assertEqual("x", tq.prod_cmd("x", access.DIRECT))

    def test_development_is_unchanged(self):
        cmd = remote(access.SELF_SIGNED, prod=False)
        self.assertIn(f"cd ~/git/erplibre && {CMD}", cmd)
        self.assertNotIn("--mode prod", cmd)
        self.assertNotIn("nginx", cmd)

    def test_the_access_of_a_tryton_vm(self):
        for mode in access.ALL_KEYS:
            with self.subTest(mode):
                self.assertEqual(mode, erp.effective_access(True, CMD, mode))
                self.assertEqual(
                    access.DIRECT, erp.effective_access(False, CMD, mode)
                )

    def test_refusals(self):
        def spec(distro, **install):
            return {
                "install": {
                    "prod": True,
                    "cmd": CMD,
                    "app": "tryton",
                    **install,
                },
                "vms": [{"name": "vm-t", "distro": distro, "version": ""}],
            }

        self.assertEqual(
            [], erp.install_refusals(spec("debian", access=access.SELF_SIGNED))
        )
        refus = erp.install_refusals(spec("debian", access=access.LETSENCRYPT))
        self.assertIn(f"vm-t: {access.domain_error('')}", refus)
        nixos = erp.install_refusals(spec("nixos", access=access.SELF_SIGNED))
        self.assertIn(f"vm-t: {t(access.NIXOS_REFUSAL)}", nixos)
        self.assertTrue(
            any(
                r.startswith("vm-t: ")
                for r in erp.install_refusals(
                    spec("fedora", access=access.DIRECT)
                )
            )
        )


class TestLeSuiviEtLeGuide(unittest.TestCase):
    VM = {"name": "vm-t", "ip": "192.0.2.8", "app": "tryton"}

    def test_nginx_wins_over_the_guest_tunnel(self):
        self.assertEqual(
            (None, "https://192.0.2.8/"),
            mon.web_target(dict(self.VM, access=access.SELF_SIGNED)),
        )
        self.assertEqual(
            (None, f"https://{DOMAINE}/"),
            mon.web_target(
                dict(self.VM, access=access.LETSENCRYPT, domain=DOMAINE)
            ),
        )
        argv, url = mon.web_target(dict(self.VM, access=access.HTTP, pve=PVE))
        self.assertIn("18480:198.51.100.5:80", argv)
        self.assertEqual("http://127.0.0.1:18480/", url)

    def test_direct_and_development_keep_the_guest_tunnel(self):
        for vm in (self.VM, dict(self.VM, access=access.DIRECT)):
            argv, url = mon.web_target(vm)
            self.assertEqual(mon.guest_tunnel_argv(vm), argv)
            self.assertEqual("http://127.0.0.1:18000/", url)

    def test_the_manifest_entry_carries_the_mode(self):
        vu = {}
        t_ = todo()
        t_._qemu_import_module = lambda: object()
        t_._qemu_vm_meta = lambda nom, mod: ("debian", "13", "amd64")

        def capture(vms, branche, remote):
            vu["vms"] = vms
            raise SystemExit

        with mock.patch.object(mon, "launch_installs", capture):
            with contextlib.suppress(SystemExit):
                t_._qemu_install_erplibre_monitored(
                    ["vm-t"],
                    "develop",
                    {"vm-t": "192.0.2.8"},
                    CMD,
                    True,
                    web_access={"access": access.HTTP},
                )
        entree = vu["vms"][0]
        self.assertEqual("tryton", entree["app"])
        self.assertEqual(access.HTTP, entree["access"])

    def _motd(self, el_dir="/opt/erplibre", **kw):
        return dq.build_motd(
            "debian", "13", "amd64", "en", el_dir, "", "", app="tryton", **kw
        )

    def test_the_production_guide_gives_the_url_of_the_mode(self):
        direct = self._motd()
        self.assertIn("http://<ip>:8000", direct)
        self.assertNotIn("nginx", direct)
        self.assertIn("run.py restart --instance tryton", direct)
        self.assertIn("/etc/erplibre-tryton/tryton/trytond.conf", direct)
        self.assertIn("https://<ip>/", self._motd(access=access.SELF_SIGNED))
        le = self._motd(access=access.LETSENCRYPT, domain=DOMAINE)
        self.assertIn(f"https://{DOMAINE}/", le)
        self.assertIn("sudo systemctl reload nginx", le)
        for txt in (direct, le):
            self.assertLessEqual(max(len(lg) for lg in txt.splitlines()), 80)

    def test_the_development_guide_is_unchanged(self):
        dev = self._motd("~/git/erplibre")
        self.assertIn("listens in the VM only: monitor key w", dev)
        self.assertNotIn("trytond.conf", dev)
        self.assertEqual(tq.PROD_EL_DIR, dq.PROD_EL_DIR)

    def test_the_direct_label_names_the_port_of_the_erp(self):
        m = access.get(access.DIRECT)
        self.assertIn(":8000", access.mode_label(m, tq.PORT))
        self.assertIn(":8069", access.mode_label(m))


class TestUneEntreeDAvantLaProduction(unittest.TestCase):
    """Une VM Tryton surchargée sous un profil commun Odoo de production,
    écrite quand Tryton ne s'installait qu'en développement : sa spec
    porte la case Production, sa commande est celle du développement, et
    son entrée du suivi n'a pas de clé « prod » — le suivi ne l'écrivait
    pour aucune VM. Recréée ou ouverte, elle reste de développement."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.spec = {
            "install": {
                "branch": "develop",
                "prod": True,
                "cmd": ODOO_18,
                "app": "odoo",
                "access": access.SELF_SIGNED,
                "domain": "",
                "email": "",
            },
            "vms": [
                {
                    "name": "vm-t",
                    "distro": "debian",
                    "version": "13",
                    "install_cmd": CMD,
                    "app": "tryton",
                    "access": "",
                }
            ],
            "existing": [],
        }
        chemin = Path(self.tmp.name, "vm-t.spec.json")
        chemin.write_text(json.dumps(self.spec))
        self.ancienne = {
            "name": "vm-t",
            "ip": "192.0.2.8",
            "app": "tryton",
            "remote_cmd": todo()._qemu_erplibre_remote_cmd(
                "develop", CMD, False
            ),
            "spec_file": str(chemin),
        }

    def nouvelle(self, mode=access.DIRECT, prod=True):
        """L'entrée d'une VM Tryton installée en production ; `prod` faux,
        sans la clé « prod », comme le suivi l'écrivait avant de la
        porter."""
        entree = dict(
            self.ancienne,
            remote_cmd=todo()._qemu_erplibre_remote_cmd(
                "develop", CMD, True, web_access={"access": mode}
            ),
        )
        if prod:
            entree["prod"] = True
        return entree

    def test_the_old_entry_reads_as_development(self):
        self.assertNotIn("prod", self.ancienne)
        self.assertNotIn(tq.PROD_FLAG, self.ancienne["remote_cmd"])
        self.assertFalse(erp.entry_prod(self.ancienne))
        # La clé « prod » ne contredit pas la commande lancée.
        self.assertFalse(erp.entry_prod(dict(self.ancienne, prod=True)))
        for mode in access.ALL_KEYS:
            for prod in (True, False):
                with self.subTest(mode=mode, prod=prod):
                    self.assertTrue(erp.entry_prod(self.nouvelle(mode, prod)))

    def test_the_old_spec_replays_in_development(self):
        rejouee = mon.read_vm_spec(self.ancienne)
        self.assertFalse(rejouee["install"]["prod"])
        self.assertEqual(
            {**self.spec["install"], "prod": False}, rejouee["install"]
        )
        self.assertEqual(self.spec["vms"], rejouee["vms"])
        vm, install = rejouee["vms"][0], rejouee["install"]
        self.assertEqual(access.DIRECT, erp.vm_access(vm, install))
        cmd = todo()._qemu_erplibre_remote_cmd(
            "develop",
            vm["install_cmd"],
            install["prod"],
            web_access=erp.vm_access_fields(vm, install),
        )
        self.assertEqual(self.ancienne["remote_cmd"], cmd)

    def test_the_old_spec_replays_in_development_whatever_prod_says(self):
        rejouee = mon.read_vm_spec(dict(self.ancienne, prod=True))
        self.assertFalse(rejouee["install"]["prod"])

    def test_a_production_entry_replays_its_spec_unchanged(self):
        mode = erp.vm_access(self.spec["vms"][0], self.spec["install"])
        for prod in (True, False):
            with self.subTest(prod=prod):
                entree = self.nouvelle(mode, prod)
                rejouee = mon.read_vm_spec(entree)
                self.assertEqual(self.spec, rejouee)
                vm, install = rejouee["vms"][0], rejouee["install"]
                cmd = todo()._qemu_erplibre_remote_cmd(
                    "develop",
                    vm["install_cmd"],
                    install["prod"],
                    web_access=erp.vm_access_fields(vm, install),
                )
                self.assertEqual(entree["remote_cmd"], cmd)

    def test_other_entries_are_left_as_written(self):
        # Sans commande lancée, l'entrée en croit « prod », et sa spec se
        # rejoue telle quelle.
        sans = {k: v for k, v in self.ancienne.items() if k != "remote_cmd"}
        self.assertFalse(erp.entry_prod(sans))
        self.assertTrue(erp.entry_prod(dict(sans, prod=True)))
        self.assertEqual(self.spec, erp.replay_spec(self.spec, sans))
        # Dolibarr s'installe en développement quelle que soit la case, et
        # sa spec se rejoue telle quelle.
        dolibarr = dict(self.ancienne, app="dolibarr")
        self.assertFalse(erp.entry_prod(dolibarr))
        self.assertEqual(self.spec, erp.replay_spec(self.spec, dolibarr))
        self.assertFalse(erp.entry_prod({"app": "tryton"}))
        self.assertIsNone(erp.replay_spec(None, self.ancienne))
        sans_install = {"vms": [], "install": None}
        self.assertIs(
            sans_install, erp.replay_spec(sans_install, self.ancienne)
        )

    def spec_pve(self, cmd, app):
        """La spec Proxmox VE d'une VM écrite avant la production de son
        ERP : l'hôte, le VMID, et la clé « prod » de premier niveau que
        proxmox_deploy_form recopie du bloc d'installation."""
        vm = dict(self.spec["vms"][0], install_cmd=cmd, app=app, vmid=4242)
        return {
            **self.spec,
            "host": {"target": "root@pve.example.invalid", "sudo": ""},
            "prod": True,
            "vms": [vm],
        }

    def test_an_old_proxmox_spec_replays_in_development(self):
        for app, cmd in (("tryton", CMD), ("erpnext", en.install_cmd("16"))):
            with self.subTest(app=app):
                spec = self.spec_pve(cmd, app)
                chemin = Path(self.tmp.name, f"{app}.spec.json")
                chemin.write_text(json.dumps(spec))
                lancee = todo()._qemu_erplibre_remote_cmd(
                    "develop", cmd, False
                )
                ancienne = dict(
                    self.ancienne,
                    app=app,
                    remote_cmd=lancee,
                    spec_file=str(chemin),
                )
                self.assertFalse(erp.entry_prod(ancienne))
                rejouee = mon.read_vm_spec(ancienne)
                self.assertTrue(mon.is_pve_spec(rejouee))
                self.assertFalse(rejouee["prod"])
                self.assertFalse(rejouee["install"]["prod"])
                self.assertEqual(
                    {**spec, "prod": False, "install": rejouee["install"]},
                    rejouee,
                )
                # La recréation sur l'hôte passe la clé de premier niveau à
                # la commande distante (proxmox_menu._pve_after_create).
                vm = rejouee["vms"][0]
                refaite = todo()._qemu_erplibre_remote_cmd(
                    "develop",
                    vm["install_cmd"],
                    bool(rejouee.get("prod")),
                    web_access=erp.vm_access_fields(vm, rejouee["install"]),
                )
                self.assertNotIn(tq.PROD_FLAG, refaite)
                self.assertEqual(lancee, refaite)
                # Une entrée de production rejoue sa spec telle quelle.
                production = dict(
                    ancienne,
                    remote_cmd=todo()._qemu_erplibre_remote_cmd(
                        "develop",
                        cmd,
                        True,
                        web_access={"access": access.DIRECT},
                    ),
                )
                self.assertTrue(erp.entry_prod(production))
                self.assertEqual(spec, mon.read_vm_spec(production))


class TestLaRelance(unittest.TestCase):
    """restart_cmd sous bash, avec un faux python3 qui note où il tourne."""

    def test_without_a_home_clone_it_runs_from_the_production_clone(self):
        with tempfile.TemporaryDirectory() as tmp:
            racine = Path(os.path.realpath(tmp))
            prod = racine / "opt-erplibre"
            prod.mkdir()
            bin_ = racine / "bin"
            bin_.mkdir()
            faux = bin_ / "python3"
            faux.write_text('#!/bin/sh\necho "$PWD $*" >> "$LOG"\n')
            faux.chmod(0o755)
            log = racine / "appels.log"
            env = dict(
                os.environ,
                HOME=str(racine),
                LOG=str(log),
                PATH=f"{bin_}:{os.environ.get('PATH', '')}",
            )
            with mock.patch.object(tq, "PROD_EL_DIR", shlex.quote(str(prod))):
                cmd = tq.restart_cmd("~/git/erplibre")
            r = subprocess.run(["bash", "-c", cmd], env=env)
            self.assertEqual(0, r.returncode)
            self.assertIn(
                f"{prod} script/tryton/run.py restart --instance tryton",
                log.read_text(),
            )


if __name__ == "__main__":
    unittest.main(verbosity=2)
