#!/usr/bin/env python3
# © 2026 TechnoLibre (http://www.technolibre.ca)
# License AGPL-3.0 or later (http://www.gnu.org/licenses/agpl)
"""La production d'ERPNext : installateur, unités, run.py, nginx et VM.

Rien n'est installé ni créé : l'installateur tourne sur le système simulé
de test_erpnext_install_native, ses racines de production (/opt,
/var/lib, /etc/systemd/system) déplacées dans un dossier jetable ; une
commande lancée sous le compte de l'instance (« sudo -u <compte> env … »)
y est notée puis jouée sans ce préfixe. Les commandes de la VM sont lues
et leur syntaxe vérifiée par « bash -n » ; le site nginx est écrit par le
vrai script dans un dossier jetable.

Ce qui se garde :
- un compte système à l'instance possède le bench et fait tourner chaque
  commande bench, les sondes Python du site et les données de
  démonstration ; les outils partagés restent au compte qui installe ;
- bench init et get-app ne construisent pas les ressources : « bench
  build --production --force » les construit une fois, et ne se refait
  que quand les applications changent ;
- sept unités du système, après MariaDB et les deux redis du bench,
  activées au démarrage ; gunicorn sert le module WSGI d'ERPLibre, lié à
  127.0.0.1 derrière nginx, à toutes les interfaces en accès direct ;
- socketio joint frappe sur la boucle locale (webserver_host) ;
- le planificateur du site est activé ;
- aucun secret sur argv ; relancer une installation finie ne refait
  rien ; un mode différent de celui du registre est refusé ;
- run.py mène les sept unités par sudo systemctl et lit le journal ;
- le site nginx d'ERPNext sert /assets et /files depuis sites/, mène
  /socket.io à socketio, et ceux d'Odoo et de Tryton restent ceux
  d'avant ;
- la VM de production : commande depuis /opt/erplibre, sonde nginx,
  URL du suivi et ligne du guide selon le mode.
"""

import base64
import contextlib
import hashlib
import importlib.util
import io
import json
import os
import re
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

from test_erpnext_install_native import Base, FauxRunner, Systeme  # noqa: E402
from test_erpnext_run import PONG, FauxSysteme  # noqa: E402

from script.erpnext import (  # noqa: E402
    install_native,
    lib_erpnext,
    native_prod,
    run,
    units,
)
from script.nginx import deploy_nginx_and_certbot as ngx  # noqa: E402
from script.todo import qemu_erp as erp  # noqa: E402
from script.todo import qemu_install_monitor as mon  # noqa: E402
from script.todo.qemu_erp import access  # noqa: E402
from script.todo.qemu_erp import erpnext as en  # noqa: E402
from script.todo.qemu_install import nginx_kit_b64  # noqa: E402
from script.todo.todo import TODO  # noqa: E402
from script.todo.todo_i18n import t  # noqa: E402

_spec = importlib.util.spec_from_file_location(
    "deploy_qemu", RACINE / "script" / "qemu" / "deploy_qemu.py"
)
dq = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(dq)

CMD = en.install_cmd("16")
AVEC_CRM = en.install_cmd("16", apps=("crm",))
NGX_PY = "script/nginx/deploy_nginx_and_certbot.py"
# Valeurs inventées, dans les noms réservés à la documentation.
DOMAINE = "erp.example.org"
COURRIEL = "admin@example.org"
PVE = {"target": "root@pve.example", "addr": "198.51.100.5"}
NGINX_MODES = (access.SELF_SIGNED, access.HTTP, access.LETSENCRYPT)
COMPTE = "erpnext_demo"


def bash_ok(cmd):
    r = subprocess.run(
        ["bash", "-n", "-c", cmd], capture_output=True, text=True
    )
    return r.returncode == 0, r.stderr


# ---------------------------------------------------------------------------
# Cœur pur
# ---------------------------------------------------------------------------


class TestLaDisposition(unittest.TestCase):
    def test_the_layout_of_an_instance(self):
        lay = lib_erpnext.prod_layout("demo")
        self.assertEqual(COMPTE, lay["user"])
        self.assertEqual("/opt/erplibre-erpnext/demo", lay["code"])
        self.assertEqual(
            "/opt/erplibre-erpnext/demo/frappe-bench/sites", lay["sites"]
        )
        self.assertEqual("/opt/erplibre-erpnext/.tools", lay["tools"])
        self.assertEqual("/opt/erplibre-erpnext/.python", lay["python"])
        self.assertEqual("/var/lib/erplibre-erpnext/demo", lay["data"])

    def test_the_vm_site_names_the_production_bench(self):
        lay = lib_erpnext.prod_layout(en.INSTANCE)
        self.assertIn(f"--sites_path {lay['sites']}", en.NGINX_SITE_ARGS)
        self.assertIn(
            f"--frappe_site {lib_erpnext.site_name(en.INSTANCE)}",
            en.NGINX_SITE_ARGS,
        )
        self.assertIn("--default_port_websocket 9000", en.NGINX_SITE_ARGS)


class TestLesUnites(unittest.TestCase):
    BENCH = "/opt/e/demo/frappe-bench"

    def rendu(self, host="127.0.0.1"):
        return units.render_prod_units(
            "demo",
            COMPTE,
            self.BENCH,
            "/opt/e/.tools/node/bin/node",
            "/opt/e/.tools/node/bin:/usr/bin:/bin",
            "/var/lib/e/demo",
            host,
            8000,
        )

    def test_seven_system_units_after_mariadb_and_redis(self):
        textes = self.rendu()
        self.assertEqual(list(units.prod_unit_names("demo")), list(textes))
        self.assertEqual(7, len(textes))
        redis = set(units.redis_unit_names("demo"))
        for nom, texte in textes.items():
            with self.subTest(nom):
                self.assertIn(f"User={COMPTE}\n", texte)
                self.assertIn(f"Group={COMPTE}\n", texte)
                self.assertIn("WantedBy=multi-user.target\n", texte)
                self.assertIn("ProtectSystem=strict\n", texte)
                self.assertIn("NoNewPrivileges=yes\n", texte)
                self.assertIn("Restart=on-failure\n", texte)
                if nom in redis:
                    self.assertNotIn("mariadb", texte)
                    continue
                self.assertIn("mariadb.service", texte)
                for r in redis:
                    self.assertIn(r, texte)
                self.assertIn(
                    f"ReadWritePaths={self.BENCH} /var/lib/e/demo\n", texte
                )
                self.assertIn("Environment=HOME=/var/lib/e/demo\n", texte)

    def test_gunicorn_serves_the_erplibre_wsgi_module(self):
        web = self.rendu()[units.prod_unit_names("demo")[0]]
        start = next(
            ligne for ligne in web.splitlines() if ligne.startswith("Exec")
        )
        self.assertIn(f"ExecStart={self.BENCH}/env/bin/gunicorn ", start)
        for morceau in (
            f"--chdir {self.BENCH}/sites",
            f"--pythonpath {self.BENCH}/config",
            "--bind 127.0.0.1:8000",
            "--worker-class gthread",
            "--worker-tmp-dir /dev/shm",
            "--timeout 120",
            "--preload",
        ):
            self.assertIn(morceau, start)
        self.assertTrue(start.endswith(" erplibre_wsgi:application"))
        self.assertIn("TimeoutStopSec=40\n", web)
        direct = self.rendu("0.0.0.0")[units.prod_unit_names("demo")[0]]
        self.assertIn("--bind 0.0.0.0:8000", direct)

    def test_direct_gunicorn_parks_connections_until_their_request(self):
        """Sans nginx devant lui, gunicorn tient une connexion hors des fils
        jusqu'à sa ligne de requête ; derrière nginx, la ligne est celle
        de frappe_docker, sans l'option."""
        web = units.prod_unit_names("demo")[0]
        direct = self.rendu("0.0.0.0")[web]
        self.assertIn(
            "--worker-class gthread --worker-tmp-dir /dev/shm"
            " --enable-adaptive-queueing --timeout 120",
            direct,
        )
        for host in units.LOOPBACK_HOSTS:
            with self.subTest(host):
                self.assertNotIn("adaptive", self.rendu(host)[web])
        proxy = self.rendu()
        self.assertEqual(
            proxy[web].replace(" --bind 127.0.0.1:", " --bind 0.0.0.0:"),
            direct.replace(" --enable-adaptive-queueing", ""),
        )
        for nom in units.prod_unit_names("demo")[1:]:
            self.assertEqual(proxy[nom], self.rendu("0.0.0.0")[nom])

    def test_socketio_workers_and_scheduler(self):
        noms = units.prod_unit_names("demo")
        textes = self.rendu()
        self.assertIn(
            "ExecStart=/opt/e/.tools/node/bin/node "
            f"{self.BENCH}/apps/frappe/socketio.js\n",
            textes[noms[1]],
        )
        helper = f"{self.BENCH}/env/bin/python -m frappe.utils.bench_helper"
        self.assertIn(
            f"{helper} frappe worker --queue short,default\n",
            textes[noms[2]],
        )
        self.assertIn(
            f"{helper} frappe worker --queue long,default,short\n",
            textes[noms[3]],
        )
        self.assertIn(f"{helper} frappe schedule\n", textes[noms[4]])
        self.assertIn("TimeoutStopSec=1560\n", textes[noms[3]])

    def test_gunicorn_trusts_the_proto_of_nginx_on_the_loopback(self):
        """Le cookie de session porte Secure en https : gunicorn croit le
        X-Forwarded-Proto venu de 127.0.0.1, sa liste par défaut, que ni
        la commande ni l'environnement ne changent ; nginx l'y envoie."""
        web = self.rendu()[units.prod_unit_names("demo")[0]]
        self.assertNotIn("forwarded-allow-ips", web)
        self.assertNotIn("FORWARDED_ALLOW_IPS", web)
        code, texte = site(*ERPNEXT, *SSL_AUTO)
        self.assertEqual(0, code, texte)
        self.assertIn("server 127.0.0.1:8000 fail_timeout=0;", texte)
        self.assertIn("proxy_set_header X-Forwarded-Proto $scheme;", texte)

    def test_a_stop_is_a_warm_shutdown(self):
        """gunicorn et les ouvriers reçoivent SIGTERM sur leur seul
        processus principal (KillMode=mixed), qui finit le travail en
        cours dans le délai d'arrêt de frappe-bench (stopwaitsecs) ; le
        reste du groupe ne reçoit SIGKILL qu'à son échéance. Les autres
        unités gardent le mode par défaut."""
        noms = units.prod_unit_names("demo")
        textes = self.rendu()
        attendus = {noms[0]: 40, noms[2]: 360, noms[3]: 1560}
        for nom, texte in textes.items():
            service = texte.split("[Service]\n", 1)[1].split("[Install]")[0]
            modes = [
                ligne
                for ligne in service.splitlines()
                if ligne.startswith("KillMode=")
            ]
            arrets = [
                ligne
                for ligne in service.splitlines()
                if ligne.startswith("TimeoutStopSec=")
            ]
            with self.subTest(unit=nom):
                if nom in attendus:
                    self.assertEqual(["KillMode=mixed"], modes)
                    self.assertEqual(
                        [f"TimeoutStopSec={attendus[nom]}"], arrets
                    )
                else:
                    self.assertEqual([], modes)
                    self.assertEqual([], arrets)
        # Le délai d'arrêt de gunicorn reste sous celui de systemd : ses
        # processus finissent avant le SIGKILL du groupe.
        self.assertLess(units.GUNICORN_GRACEFUL, units.WEB_STOP_SEC)
        self.assertEqual(
            [360, 1560], [arret for _s, _q, arret in units.WORKERS]
        )

    def test_only_socketio_is_held_to_the_loopback(self):
        """socketio.js écoute sur toutes les interfaces : son unité, et elle
        seule, filtre tout trafic hors de la boucle locale, dans les deux
        modes web ; gunicorn en accès direct reste joignable."""
        noms = units.prod_unit_names("demo")
        for host in ("127.0.0.1", "0.0.0.0"):
            textes = self.rendu(host)
            for nom, texte in textes.items():
                with self.subTest(host=host, unit=nom):
                    filtres = [
                        ligne
                        for ligne in texte.splitlines()
                        if ligne.startswith("IPAddress")
                    ]
                    if nom == noms[1]:
                        self.assertEqual(
                            ["IPAddressDeny=any", "IPAddressAllow=localhost"],
                            filtres,
                        )
                        service = texte.split("[Service]\n", 1)[1]
                        service = service.split("[Install]", 1)[0]
                        self.assertIn("IPAddressDeny=any\n", service)
                        self.assertIn("IPAddressAllow=localhost\n", service)
                    else:
                        self.assertEqual([], filtres)

    def test_redis_runs_the_bench_configuration(self):
        textes = units.render_redis_units("demo", COMPTE, self.BENCH)
        for (nom, texte), conf in zip(
            textes.items(), ("redis_cache.conf", "redis_queue.conf")
        ):
            with self.subTest(nom):
                self.assertIn(
                    f"ExecStart=/usr/bin/redis-server {self.BENCH}"
                    f"/config/{conf}\n",
                    texte,
                )
                self.assertIn(
                    f"ReadWritePaths={self.BENCH}/config/pids\n", texte
                )

    def test_the_wsgi_module_names_the_site(self):
        proxy = units.render_wsgi("erpnext.localhost", statics=False)
        self.assertIn('frappe.app._site = "erpnext.localhost"', proxy)
        self.assertIn("application = frappe.app.application\n", proxy)
        direct = units.render_wsgi("erpnext.localhost", statics=True)
        self.assertIn("frappe.app.application_with_statics()", direct)
        compile(proxy, "erplibre_wsgi.py", "exec")
        compile(direct, "erplibre_wsgi.py", "exec")
        with self.assertRaises(ValueError):
            units.render_wsgi('x"; import os', statics=False)


# ---------------------------------------------------------------------------
# L'installateur de production, sur le système simulé
# ---------------------------------------------------------------------------


class SystemeProd(Systeme):
    """Le système simulé, plus un compte système, des dossiers créés sous
    sudo et des unités du système."""

    def __init__(self, pin):
        super().__init__(pin)
        self.comptes = set()
        self.sous_compte = []  # (argv sans préfixe, env posé)
        self.actives = set()
        self.demarrages = []
        self.planificateur = False
        self.builds = 0
        # Ports redis qui ne répondent jamais, unités actives ou non.
        self.redis_muets = set()

    def port_libre(self, port):
        if port in self.ports_pris:
            return False
        if port in self.redis_muets:
            return True
        redis = {13000, 11000}
        return not (port in redis and self.actives)

    def repondre(self, argv, cwd=None, env=None, stdin=None):
        if argv[:2] == ["sudo", "-u"] and argv[3] == "env":
            compte, reste = argv[2], argv[4:]
            poses = {}
            while reste and "=" in reste[0] and not reste[0].startswith("/"):
                cle, valeur = reste.pop(0).split("=", 1)
                poses[cle] = valeur
            self.sous_compte.append((list(reste), poses, compte))
            return self.repondre(reste, cwd, dict(env or {}, **poses), stdin)
        if argv[0] == "env" and "=" in argv[1]:
            return self.repondre(argv[2:], cwd, env, stdin)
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
        if argv[:2] == ["sudo", "cat"] and argv[2] not in self.sudo_fichiers:
            chemin = Path(argv[2])
            if chemin.is_file():
                return 0, chemin.read_text()
            return 1, ""
        if argv[:2] == ["systemctl", "is-active"] and "--quiet" in argv:
            # Comme systemctl : 0 dès qu'une des unités nommées tourne.
            noms = [a for a in argv[3:] if a.endswith(".service")]
            if noms:
                une = any(n in self.actives for n in noms)
                return (0, "") if une else (3, "")
        if argv[:2] == ["sudo", "systemctl"] and argv[2] in (
            "start",
            "restart",
        ):
            self.demarrages.append((argv[2], list(argv[3:])))
            self.actives.update(argv[3:])
            return 0, ""
        if argv[0].endswith("/python") and argv[1:2] == ["-c"]:
            if argv[2] == native_prod.SCHEDULER_STATE:
                return 0, "1\n" if self.planificateur else "0\n"
        if argv[0].endswith("/python") and argv[1:2] == ["-"]:
            fait = "-" if self.demo_faite else "setup, TPS et TVQ (Québec)"
            self.demo_faite = True
            self.demo_stdin = stdin
            return 0, f"ERPLIBRE_DEMO {fait}"
        return super().repondre(argv, cwd, env, stdin)

    def bench_cmd(self, args, cwd, stdin):
        if args[:2] == ["build", "--production"]:
            self.builds += 1
            manifeste = cwd / "sites" / native_prod.ASSETS_MANIFEST
            manifeste.parent.mkdir(parents=True, exist_ok=True)
            manifeste.write_text("{}")
            return 0, ""
        if args[0] == "new-site":
            # make_site_dirs de frappe : les dossiers privés du site.
            site = cwd / "sites" / args[1]
            for sous in ("private/files", "public/files", "logs"):
                (site / sous).mkdir(parents=True, exist_ok=True)
            (cwd / "logs").mkdir(exist_ok=True)
        if args[0] == "--site" and args[2] == "enable-scheduler":
            self.planificateur = True
            return 0, ""
        return super().bench_cmd(args, cwd, stdin)


class FauxRunnerProd(FauxRunner):
    """Le Runner simulé : une écriture sous sudo dans le dossier jetable va
    sur le disque, pour que bench la relise ; chaque écriture est notée
    avec ses droits."""

    def __init__(self, systeme, racine, dry_run=False):
        super().__init__(systeme, dry_run)
        self.racine = racine
        self.ecrits = []

    def write(
        self, path, text, mode=0o600, sudo=False, owner=None, group=None
    ):
        self.ecrits.append((str(path), mode, sudo, owner, group))
        if self.dry_run:
            return
        if sudo and str(path).startswith(self.racine):
            Path(path).parent.mkdir(parents=True, exist_ok=True)
            Path(path).write_text(text)
            os.chmod(path, mode)
            return
        super().write(path, text, mode, sudo, owner, group)


class BaseProd(Base):
    def setUp(self):
        super().setUp()
        prod = Path(self.tmp.name, "prod")
        self.roots = {
            "code": str(prod / "opt" / "erplibre-erpnext"),
            "data": str(prod / "var" / "lib" / "erplibre-erpnext"),
        }
        self.systemd = prod / "etc" / "systemd" / "system"
        self.systemd.mkdir(parents=True)
        for p in (
            mock.patch.dict(lib_erpnext.PROD_ROOTS, self.roots),
            mock.patch.object(native_prod, "SYSTEMD_DIR", str(self.systemd)),
        ):
            p.start()
            self.addCleanup(p.stop)
        ancien = self.systeme
        self.systeme = SystemeProd(self.pin)
        self.systeme.urls = ancien.urls
        self.systeme.paquets = ancien.paquets
        self.lay = lib_erpnext.prod_layout("demo")
        self.noms = list(units.prod_unit_names("demo"))

    def faits(self, **extra):
        web = self.noms[0]
        return super().faits(
            http_get=lambda url: (
                PONG
                if web in self.systeme.actives or self.systeme.unite_active
                else ""
            ),
            **extra,
        )

    def installer_prod(self, *extra, dry_run=False):
        runner = FauxRunnerProd(self.systeme, self.tmp.name, dry_run=dry_run)
        sortie = io.StringIO()
        with contextlib.redirect_stdout(sortie):
            code = install_native.main(
                ["--instance", "demo", "--yes", "--mode", "prod", *extra],
                facts=self.faits(),
                runner=runner,
            )
        self.texte = "\n".join(runner.sortie) + sortie.getvalue()
        return code, runner

    def unite(self, nom):
        return (self.systemd / nom).read_text()


class TestLInstallationDeProduction(BaseProd):
    def test_a_silent_redis_names_its_own_journal(self):
        """L'aide nomme le journal du redis qui ne répond pas, et lui
        seul."""
        cache, file = units.redis_unit_names("demo")
        for port, muette, parlante in (
            (11000, file, cache),
            (13000, cache, file),
        ):
            with self.subTest(muette):
                self.systeme.redis_muets = {port}
                code, _runner = self.installer_prod()
                self.assertEqual(1, code)
                self.assertIn(f"sudo journalctl -u {muette} -n 40", self.texte)
                self.assertNotIn(f"journalctl -u {parlante}", self.texte)
        self.systeme.redis_muets = set()

    def test_production_complete(self):
        code, runner = self.installer_prod()
        self.assertEqual(0, code, self.texte)
        lances = self.commandes(runner)
        for etape in (
            "System account",
            "Production directories",
            "Tool permissions",
            "redis services",
            "Production assets",
            "Scheduler",
            "systemd services",
        ):
            self.assertIn(t(etape), self.texte)
        # Le compte système, sans shell, chez lui dans /var/lib.
        useradd = next(a for a, _i, _e in runner.lances if "useradd" in a)
        self.assertIn("--system", useradd)
        self.assertEqual(COMPTE, useradd[-1])
        self.assertEqual(
            self.lay["data"], useradd[useradd.index("--home-dir") + 1]
        )
        # Les dossiers : code et dossier personnel au compte, outils au
        # compte qui installe, lisibles de tous.
        self.assertIn(
            f"sudo install -d -o {COMPTE} -g {COMPTE} -m 700 "
            + self.lay["data"],
            lances,
        )
        self.assertIn(
            f"sudo install -d -o {COMPTE} -g {COMPTE} -m 755 "
            + self.lay["code"],
            lances,
        )
        self.assertIn(
            "sudo install -d -o dev -m 755 "
            f"{os.path.dirname(self.lay['tools'])} {self.lay['tools']}",
            lances,
        )
        self.assertIn(
            f"chmod -R u+rwX,go+rX,go-w {self.lay['tools']} "
            + self.lay["python"],
            lances,
        )
        # Le Python d'uv sous /opt, venv par copie.
        env_uv = next(
            e for a, _i, e in runner.lances if a[1:3] == ["python", "install"]
        )
        self.assertEqual(self.lay["python"], env_uv["UV_PYTHON_INSTALL_DIR"])
        self.assertEqual("copy", env_uv["UV_LINK_MODE"])
        # Le bench, chez le compte, avec ses sept unités.
        self.assertTrue(Path(self.lay["bench"], "apps", "erpnext").is_dir())
        for nom in self.noms:
            self.assertTrue((self.systemd / nom).is_file(), nom)
        self.assertIn("sudo systemctl daemon-reload", lances)
        self.assertIn("sudo systemctl enable " + " ".join(self.noms), lances)
        self.assertLessEqual(set(self.noms), self.systeme.actives)

    def test_every_bench_command_runs_as_the_instance_account(self):
        code, runner = self.installer_prod("--apps", "crm")
        self.assertEqual(0, code, self.texte)
        bench = [a for a, _i, _e in runner.lances if a[0].endswith("/bench")]
        self.assertEqual([], bench, "bench sans le compte de l'instance")
        sous = [(a, p, c) for a, p, c in self.systeme.sous_compte]
        self.assertTrue(all(c == COMPTE for _a, _p, c in sous))
        verbes = [a[1] for a, _p, _c in sous if a[0].endswith("/bench")]
        for verbe in ("init", "get-app", "new-site", "use", "build"):
            self.assertIn(verbe, verbes)
        poses = next(p for a, p, _c in sous if a[1:2] == ["init"])
        self.assertEqual(self.lay["data"], poses["HOME"])
        self.assertEqual(self.lay["python"], poses["UV_PYTHON_INSTALL_DIR"])
        self.assertIn(os.path.dirname(self.lay["tools"]), poses["PATH"])
        # Les sondes Python du site et les clones aussi.
        self.assertTrue(
            any(
                a[1:3] == ["-c", install_native.INSTALLED_APPS]
                for a, _p, _c in sous
            )
        )
        self.assertTrue(any(a[:2] == ["git", "-C"] for a, _p, _c in sous))

    def test_assets_are_built_once_in_production_mode(self):
        code, runner = self.installer_prod()
        self.assertEqual(0, code, self.texte)
        sous = [a for a, _p, _c in self.systeme.sous_compte]
        init = next(a for a in sous if a[1:2] == ["init"])
        self.assertIn("--skip-assets", init)
        for get_app in (a for a in sous if a[1:2] == ["get-app"]):
            self.assertIn("--skip-assets", get_app)
        self.assertTrue(
            any(a[1:] == ["build", "--production", "--force"] for a in sous)
        )
        self.assertEqual(1, self.systeme.builds)
        code, _runner = self.installer_prod()
        self.assertEqual(0, code, self.texte)
        self.assertEqual(1, self.systeme.builds)
        # Une application de plus reconstruit.
        code, _runner = self.installer_prod("--apps", "crm")
        self.assertEqual(0, code, self.texte)
        self.assertEqual(2, self.systeme.builds)

    def test_socketio_reaches_frappe_on_loopback(self):
        code, _runner = self.installer_prod()
        self.assertEqual(0, code, self.texte)
        conf = json.loads(
            Path(self.lay["sites"], "common_site_config.json").read_text()
        )
        self.assertEqual("127.0.0.1", conf["webserver_host"])
        self.assertEqual(8000, conf["webserver_port"])
        self.assertEqual(9000, conf["socketio_port"])
        for cle in lib_erpnext.TEMP_CONF_KEYS:
            self.assertNotIn(cle, conf)

    def test_the_wsgi_module_and_the_bind_follow_the_web_mode(self):
        wsgi = Path(self.lay["bench"], "config", "erplibre_wsgi.py")
        for web, bind, statique in (
            ("proxy", "127.0.0.1", False),
            ("direct", "0.0.0.0", True),
        ):
            with self.subTest(web):
                code, runner = self.installer_prod("--web", web)
                self.assertEqual(0, code, self.texte)
                self.assertIn(
                    (str(wsgi), 0o644, True, "root", "root"), runner.ecrits
                )
                self.assertEqual(
                    statique, "application_with_statics" in wsgi.read_text()
                )
                self.assertIn(f"--bind {bind}:8000", self.unite(self.noms[0]))
                fiche = lib_erpnext.load_registry(str(self.racine))["demo"]
                self.assertEqual(web, fiche["web"])
                self.assertEqual(bind, fiche["bind"])
                # Le changement de mode relance les services de frappe.
                verbe, relances = self.systeme.demarrages[-1]
                self.assertIn(self.noms[0], relances)

    def test_the_scheduler_is_enabled_once(self):
        code, _runner = self.installer_prod()
        self.assertEqual(0, code, self.texte)
        self.assertTrue(self.systeme.planificateur)
        n = len(self.systeme.sous_compte)
        code, runner = self.installer_prod()
        self.assertEqual(0, code, self.texte)
        self.assertFalse(
            any(
                "enable-scheduler" in a
                for a, _p, _c in self.systeme.sous_compte[n:]
            )
        )

    def test_demo_data_reaches_the_account_through_stdin(self):
        code, runner = self.installer_prod()
        self.assertEqual(0, code, self.texte)
        demo = next(
            (a, i)
            for a, i, _e in runner.lances
            if a[:3] == ["sudo", "-u", COMPTE] and "-" in a and "--lang" in a
        )
        argv, entree = demo
        self.assertNotIn(install_native.DEMO_SCRIPT, argv)
        self.assertEqual(Path(install_native.DEMO_SCRIPT).read_text(), entree)

    def test_no_secret_on_argv_and_the_site_stays_private(self):
        code, runner = self.installer_prod()
        self.assertEqual(0, code, self.texte)
        secrets = self.secrets()
        joint = "\n".join(self.commandes(runner))
        for cle, valeur in secrets.items():
            with self.subTest(cle):
                self.assertNotIn(valeur, joint)
        site = lib_erpnext.site_name("demo")
        conf = Path(self.lay["sites"], site, "site_config.json")
        self.assertIn(f"sudo chmod 600 {conf}", joint)
        prives = " ".join(
            str(p)
            for p in (
                conf.parent / "private",
                conf.parent / "logs",
                Path(self.lay["bench"], "logs"),
            )
        )
        self.assertIn(f"sudo chmod 700 {prives}", joint)
        self.assertEqual(
            0o600, (self.etat("demo") / "secrets.env").stat().st_mode & 0o777
        )

    def test_a_finished_install_does_nothing_again(self):
        code, _runner = self.installer_prod()
        self.assertEqual(0, code, self.texte)
        demarrages = list(self.systeme.demarrages)
        code, runner = self.installer_prod()
        self.assertEqual(0, code, self.texte)
        sous = [a for a, _p, _c in self.systeme.sous_compte]
        self.assertEqual(
            1, sum(1 for a in sous if a[1:2] == ["new-site"]), self.texte
        )
        # Rien n'a changé : les services démarrent s'ils sont tombés, sans
        # relance, et aucune ressource n'est reconstruite.
        verbes = {v for v, _u in self.systeme.demarrages[len(demarrages) :]}
        self.assertEqual({"start"}, verbes)
        self.assertEqual(1, self.systeme.builds)

    def test_the_registry_record(self):
        code, _runner = self.installer_prod()
        self.assertEqual(0, code, self.texte)
        fiche = lib_erpnext.load_registry(str(self.racine))["demo"]
        self.assertEqual("prod", fiche["mode"])
        self.assertEqual(COMPTE, fiche["user"])
        self.assertEqual(self.noms, fiche["units"])
        self.assertEqual(self.noms[0], fiche["unit"])
        self.assertEqual(self.lay["bench"], fiche["bench"])
        self.assertNotIn("log", fiche)
        self.assertTrue(fiche["secrets"].startswith("file:"))

    def test_a_mode_different_from_the_registry_is_refused(self):
        code, _runner = self.installer(faits={"mem_mb": 8192})
        self.assertEqual(0, code, self.texte)
        code, runner = self.installer_prod()
        self.assertEqual(1, code)
        self.assertIn("dev", self.texte)
        self.assertNotIn(self.reprise(), self.texte)

    def test_the_web_mode_is_checked(self):
        with contextlib.redirect_stderr(io.StringIO()):
            with self.assertRaises(SystemExit) as e:
                self.installer_prod("--web", "nginx")
        self.assertEqual(2, e.exception.code)

    def test_dry_run_writes_nothing(self):
        code, runner = self.installer_prod(dry_run=True)
        self.assertEqual(0, code, self.texte)
        self.assertFalse(Path(self.lay["code"]).exists())
        self.assertEqual([], list(self.systemd.iterdir()))
        self.assertFalse(self.systeme.actives)
        self.assertTrue(
            any(
                a[:3] == ["sudo", "-u", COMPTE] and "enable-scheduler" in a
                for a, _i, _e in runner.lances
            )
        )


# ---------------------------------------------------------------------------
# run.py
# ---------------------------------------------------------------------------


class TestRunEnProduction(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.racine = tmp.name
        self.noms = list(units.prod_unit_names("demo"))
        registre = Path(self.racine, lib_erpnext.REGISTRY)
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
                            "version": "v16.0.0",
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

    def test_start_restart_stop_drive_the_seven_units(self):
        for action in ("start", "restart", "stop"):
            with self.subTest(action):
                self.systeme.appels.clear()
                code, _texte = self.main(action, "--instance", "demo")
                self.assertEqual(0, code)
                self.assertIn(
                    ["sudo", "systemctl", action, *self.noms],
                    self.systeme.appels,
                )

    def test_status_reads_each_unit_without_sudo(self):
        """systemctl is-active rend 0 dès qu'une unité nommée tourne :
        chacune se lit à part, sans sudo."""
        self.systeme.actif = True
        code, _texte = self.main("status")
        self.assertEqual(0, code)
        for nom in self.noms:
            self.assertIn(
                ["systemctl", "is-active", "--quiet", nom],
                self.systeme.appels,
            )
        self.assertFalse(
            any("--user" in a for a in self.systeme.appels), "--user"
        )

    def test_logs_read_the_gunicorn_journal(self):
        code, _texte = self.main("logs", "--instance", "demo")
        self.assertEqual(0, code)
        self.assertEqual(
            ["sudo", "journalctl", "-u", self.noms[0]],
            self.systeme.appels[-1][:4],
        )


# ---------------------------------------------------------------------------
# Le site nginx
# ---------------------------------------------------------------------------

SITES = "/opt/erplibre-erpnext/erpnext/frappe-bench/sites"
SSL_AUTO = (
    "--ssl_exist",
    "--force_ssl_dir",
    "/etc/ssl/erplibre",
    "--no_certbot_options",
    "--redirect_any_host",
)
ERPNEXT = (
    "--erp",
    "erpnext",
    "--sites_path",
    SITES,
    "--frappe_site",
    "erpnext.localhost",
)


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
        texte = Path(conf).read_text() if os.path.exists(conf) else r.stderr
        return r.returncode, texte


class TestLeSiteNginx(unittest.TestCase):
    def test_template_paths(self):
        self.assertEqual(
            "./script/nginx/template_nginx_erpnext.txt",
            ngx.template_path("erpnext", "18.0", False),
        )
        self.assertEqual(
            "./script/nginx/template_nginx_ssl_erpnext.txt",
            ngx.template_path("erpnext", "18.0", True),
        )

    def test_the_erpnext_site_for_each_mode(self):
        for nom, options in (
            ("http", ("--behind_tls_proxy",)),
            ("selfsigned", SSL_AUTO),
            ("letsencrypt", ()),
        ):
            with self.subTest(nom):
                code, texte = site(*ERPNEXT, *options)
                self.assertEqual(0, code, texte)
                for present in (
                    "server 127.0.0.1:8000 fail_timeout=0;",
                    "server 127.0.0.1:9000 fail_timeout=0;",
                    f"root {SITES};",
                    "location /assets {",
                    "try_files /erpnext.localhost/public$uri @webserver;",
                    "location /socket.io {",
                    'proxy_set_header Connection "upgrade";',
                    "proxy_set_header X-Frappe-Site-Name erpnext.localhost;",
                    "client_max_body_size 50m;",
                    "listen 80 default_server;",
                ):
                    self.assertIn(present, texte)
                for absent in (
                    "PORT_HTTP",
                    "PORT_WEBSOCKET",
                    "SITES_PATH",
                    "FRAPPE_SITE",
                    "8069",
                    "8072",
                    "longpolling",
                    "X-Accel",
                    "$proxy_add_x_forwarded_for",
                ):
                    self.assertNotIn(absent, texte)
        code, texte = site(*ERPNEXT, *SSL_AUTO)
        self.assertIn("listen 443 ssl default_server;", texte)
        self.assertIn(
            "ssl_certificate /etc/ssl/erplibre/fullchain.pem;", texte
        )
        self.assertNotIn("letsencrypt", texte)
        self.assertIn("X-Forwarded-Proto $scheme;", texte)
        self.assertIn(ngx.FORWARDED_FOR_REMOTE, texte)
        self.assertNotIn("erplibre_forwarded_for", texte)
        code, texte = site(*ERPNEXT, "--behind_tls_proxy")
        self.assertTrue(texte.startswith(ngx.FORWARDED_PROTO_MAP))
        self.assertIn("X-Forwarded-Proto $erplibre_forwarded_proto;", texte)
        self.assertNotIn("X-Forwarded-Proto $scheme;", texte)

    def test_behind_a_tls_proxy_the_client_address_passes_through(self):
        """frappe prend la première entrée de X-Forwarded-For : derrière
        un proxy TLS, nginx y met la dernière entrée reçue, l'adresse que
        le proxy a vue, au lieu de la sienne ; sans en-tête, $remote_addr.
        Les deux maps précèdent le site, une fois chacune."""
        code, texte = site(*ERPNEXT, "--behind_tls_proxy")
        self.assertEqual(0, code, texte)
        self.assertNotIn(ngx.FORWARDED_FOR_REMOTE, texte)
        self.assertEqual(
            1,
            texte.count(
                "proxy_set_header X-Forwarded-For $erplibre_forwarded_for;"
            ),
        )
        self.assertEqual(1, texte.count(ngx.FORWARDED_FOR_MAP))
        self.assertEqual(1, texte.count(ngx.FORWARDED_PROTO_MAP))
        self.assertLess(
            texte.index(ngx.FORWARDED_FOR_MAP), texte.index("upstream ")
        )
        cle = re.search(r'"~(.*)" \$erplibre_last_for;', texte).group(1)
        motif = re.compile(cle.replace("?<", "?P<"))
        for recu, client in (
            ("203.0.113.5", "203.0.113.5"),
            ("198.51.100.1, 203.0.113.5", "203.0.113.5"),
            ("198.51.100.1,203.0.113.5", "203.0.113.5"),
        ):
            with self.subTest(recu):
                self.assertEqual(
                    client, motif.search(recu).group("erplibre_last_for")
                )

    def test_every_location_keeps_the_security_headers(self):
        """Une location qui pose son propre add_header n'hérite d'aucun de
        ceux du serveur : /assets et les fichiers html les répètent."""
        for options, entetes in (
            (("--behind_tls_proxy",), 2),
            (SSL_AUTO, 3),
            ((), 2),
        ):
            with self.subTest(options):
                code, texte = site(*ERPNEXT, *options)
                self.assertEqual(0, code, texte)
                serveur = texte.split("server {", 1)[1]
                communs = [
                    ligne.strip()
                    for ligne in serveur.split("\n    location ", 1)[
                        0
                    ].splitlines()
                    if ligne.strip().startswith("add_header")
                ]
                self.assertEqual(entetes, len(communs), communs)
                blocs = re.findall(r"location [^{]*\{([^{}]*)\}", serveur)
                for bloc in blocs:
                    if "add_header" not in bloc:
                        continue
                    for entete in communs:
                        self.assertIn(entete, bloc)

    def test_a_refused_option_writes_and_announces_nothing(self):
        with tempfile.TemporaryDirectory() as tmp:
            conf = os.path.join(tmp, "site")
            r = subprocess.run(
                [
                    sys.executable,
                    NGX_PY,
                    "--generate_nginx",
                    "--nginx_conf",
                    conf,
                    "--domain",
                    DOMAINE,
                    "--erp",
                    "erpnext",
                ],
                cwd=RACINE,
                capture_output=True,
                text=True,
            )
            self.assertNotEqual(0, r.returncode)
            self.assertIn("--sites_path", r.stderr)
            self.assertNotIn("Create file", r.stdout)
            self.assertFalse(os.path.exists(conf))

    def test_the_ports_follow_the_options(self):
        code, texte = site(
            *ERPNEXT,
            "--default_port_http",
            "8100",
            "--default_port_websocket",
            "9100",
        )
        self.assertEqual(0, code, texte)
        self.assertIn("server 127.0.0.1:8100 fail_timeout=0;", texte)
        self.assertIn("server 127.0.0.1:9100 fail_timeout=0;", texte)

    def test_the_bench_options_are_required_and_checked(self):
        for options in (
            ("--erp", "erpnext"),
            ("--erp", "erpnext", "--sites_path", SITES),
            (*ERPNEXT[:4], "--frappe_site", "x; return 200"),
            ("--erp", "erpnext", "--sites_path", "relatif", "--frappe_site")
            + ("erpnext.localhost",),
        ):
            with self.subTest(options):
                code, texte = site(*options)
                self.assertNotEqual(0, code)
                self.assertIn("ValueError", texte)

    def test_odoo_and_tryton_sites_are_unchanged_by_the_new_options(self):
        """Les marques d'ERPNext ne touchent ni les gabarits d'Odoo ni ceux
        de Tryton : même site avec ou sans --sites_path et --frappe_site,
        et le websocket d'Odoo reste au port 8072."""
        extra = ("--sites_path", SITES, "--frappe_site", "erpnext.localhost")
        for erp_opts in (("--erp", "odoo"), ("--erp", "tryton")):
            for options in ((), SSL_AUTO, ("--behind_tls_proxy",)):
                with self.subTest(erp=erp_opts, options=options):
                    avant = site(*erp_opts, *options)
                    apres = site(*erp_opts, *options, *extra)
                    self.assertEqual(0, avant[0], avant[1])
                    self.assertEqual(avant, apres)
                    self.assertNotIn("9000", avant[1])
        self.assertIn("127.0.0.1:8072", site("--erp", "odoo")[1])

    # sha256 des sites d'Odoo (par version) et de Tryton, chacun sur ses
    # GOLDEN_VARIANTS mis bout à bout, séparés par un octet nul : les
    # sites que le script rendait avant le gabarit d'ERPNext. Un changement
    # voulu d'un site d'Odoo ou de Tryton met à jour son empreinte ici.
    GOLDEN_VARIANTS = (
        (),
        SSL_AUTO,
        ("--behind_tls_proxy",),
        ("--default_port_http", "8100", "--default_port_websocket", "8172"),
        (*SSL_AUTO, "--default_port_http", "8100")
        + ("--default_port_websocket", "8172"),
    )
    GOLDEN = {
        ("odoo", "12.0"): "736c91289db4e3b464c08ff66945d018"
        "0262c93a3ca481380420263d52fede28",
        ("odoo", "13.0"): "736c91289db4e3b464c08ff66945d018"
        "0262c93a3ca481380420263d52fede28",
        ("odoo", "14.0"): "a2ea25ce101c0d5caff442a421a68e70"
        "778f402c101d4311743d238f8148e5bf",
        ("odoo", "15.0"): "a2ea25ce101c0d5caff442a421a68e70"
        "778f402c101d4311743d238f8148e5bf",
        ("odoo", "16.0"): "a2ea25ce101c0d5caff442a421a68e70"
        "778f402c101d4311743d238f8148e5bf",
        ("odoo", "17.0"): "a2ea25ce101c0d5caff442a421a68e70"
        "778f402c101d4311743d238f8148e5bf",
        ("odoo", "18.0"): "dfd05e9422c94e163e31e50bafafd027"
        "c1a514fd1e3ee2e065a3b4e9a76c8dd8",
        ("tryton", ""): "bb5befd23b8a1b9d7f7be87003a3212e"
        "1eaabb4db9b02c28b04b0aeaafc14821",
    }

    def test_odoo_and_tryton_sites_match_their_golden_digests(self):
        for (erp_key, version), attendu in self.GOLDEN.items():
            erp_opts = ("--erp", erp_key)
            if version:
                erp_opts += ("--odoo_version", version)
            with self.subTest(erp=erp_key, version=version):
                empreinte = hashlib.sha256()
                for options in self.GOLDEN_VARIANTS:
                    code, texte = site(*erp_opts, *options)
                    self.assertEqual(0, code, texte)
                    empreinte.update(texte.encode() + b"\0")
                self.assertEqual(attendu, empreinte.hexdigest())

    def test_the_kit_carries_the_erpnext_templates(self):
        with tempfile.TemporaryDirectory() as tmp:
            subprocess.run(
                ["tar", "-xzf", "-", "-C", tmp],
                input=base64.b64decode(nginx_kit_b64()),
                check=True,
            )
            for nom in (
                "template_nginx_erpnext.txt",
                "template_nginx_ssl_erpnext.txt",
            ):
                self.assertTrue(Path(tmp, "script", "nginx", nom).is_file())
            code, texte = site(*ERPNEXT, *SSL_AUTO, cwd=tmp)
            self.assertEqual(0, code, texte)


# ---------------------------------------------------------------------------
# La VM de production
# ---------------------------------------------------------------------------


def todo():
    return TODO.__new__(TODO)


class TestLeBlocNginx(unittest.TestCase):
    def test_each_nginx_mode_parses_and_names_the_erpnext_site(self):
        for mode in NGINX_MODES:
            with self.subTest(mode):
                cmd = todo()._qemu_nginx_cmd(mode, DOMAINE, COURRIEL, en.APP)
                ok, err = bash_ok(cmd)
                self.assertTrue(ok, err)
                self.assertIn(en.NGINX_SITE_ARGS, cmd)
                for absent in ("proxy_mode", "erplibre.service", "EL_WS"):
                    self.assertNotIn(absent, cmd)
                m = access.get(mode)
                self.assertIn(
                    f"EL_PURL={m.scheme}://127.0.0.1/api/method/ping;", cmd
                )
                self.assertIn(t("%s may still be starting") % "ERPNext", cmd)
        self.assertEqual("", todo()._qemu_nginx_cmd(access.DIRECT, app=en.APP))


def remote(mode, cmd=AVEC_CRM, prod=True):
    web = {"access": mode, "domain": DOMAINE, "email": COURRIEL}
    return todo()._qemu_erplibre_remote_cmd(
        "develop", cmd, prod, web_access=web
    )


class TestLaCommandeDeProduction(unittest.TestCase):
    def test_each_mode_installs_from_opt(self):
        for mode in access.ALL_KEYS:
            with self.subTest(mode):
                cmd = remote(mode)
                ok, err = bash_ok(cmd)
                self.assertTrue(ok, err)
                self.assertIn(
                    f"cd /opt/erplibre && {en.prod_cmd(AVEC_CRM, mode)}", cmd
                )
                self.assertNotIn("erplibre.service", cmd)
                self.assertEqual(
                    access.get(mode).nginx, "== nginx (" in cmd, mode
                )

    def test_the_web_option_follows_the_mode_and_keeps_the_apps(self):
        for mode in NGINX_MODES:
            prod = en.prod_cmd(AVEC_CRM, mode)
            self.assertIn("--apps crm --mode prod --web proxy --yes", prod)
        self.assertIn(
            "--mode prod --web direct", en.prod_cmd(CMD, access.DIRECT)
        )
        self.assertEqual("x", en.prod_cmd("x", access.DIRECT))
        ok, err = bash_ok(en.prod_cmd(AVEC_CRM, access.SELF_SIGNED))
        self.assertTrue(ok, err)

    def test_development_is_unchanged(self):
        cmd = remote(access.SELF_SIGNED, prod=False)
        self.assertIn(f"cd ~/git/erplibre && {AVEC_CRM}", cmd)
        self.assertNotIn("--mode prod", cmd)
        self.assertNotIn("nginx", cmd)

    def test_the_access_of_an_erpnext_vm(self):
        for mode in access.ALL_KEYS:
            with self.subTest(mode):
                self.assertEqual(mode, erp.effective_access(True, CMD, mode))
                self.assertEqual(
                    access.DIRECT, erp.effective_access(False, CMD, mode)
                )

    def test_refusals(self):
        def spec(distro, version="13", **install):
            return {
                "install": {
                    "prod": True,
                    "cmd": CMD,
                    "app": "erpnext",
                    **install,
                },
                "vms": [
                    {"name": "vm-e", "distro": distro, "version": version}
                ],
            }

        self.assertEqual(
            [], erp.install_refusals(spec("debian", access=access.SELF_SIGNED))
        )
        refus = erp.install_refusals(spec("debian", access=access.LETSENCRYPT))
        self.assertIn(f"vm-e: {access.domain_error('')}", refus)
        for distro, version in (("debian", "12"), ("ubuntu", "22.04")):
            with self.subTest(distro=distro, version=version):
                refus = erp.install_refusals(
                    spec(distro, version, access=access.SELF_SIGNED)
                )
                self.assertTrue(any(r.startswith("vm-e: ") for r in refus))


class TestLeSuiviEtLeGuide(unittest.TestCase):
    VM = {"name": "vm-e", "ip": "192.0.2.8", "app": "erpnext"}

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
            self.assertEqual("http://127.0.0.1:18800/", url)

    def test_direct_production_says_there_is_no_real_time(self):
        prod = dict(self.VM, prod=True)
        self.assertEqual(
            [
                t(
                    "Without nginx the ERPNext desk has no real-time updates:"
                    " gunicorn does not serve /socket.io."
                ),
                t("Real-time updates need an nginx web access mode."),
            ],
            mon.web_note_lines(prod),
        )
        for lignes in (
            mon.web_note_lines(prod),
            en.web_note("192.0.2.8", True),
        ):
            self.assertFalse(
                any("9000" in lg or "8000" in lg for lg in lignes)
            )
        self.assertEqual(en.web_note("192.0.2.8"), mon.web_note_lines(self.VM))
        nginx = dict(prod, access=access.SELF_SIGNED)
        self.assertEqual([], mon.web_note_lines(nginx))
        self.assertEqual([], erp.no_note("192.0.2.8", True))

    def test_the_manifest_entry_says_production(self):
        vu = {}

        def capture(vms, branche, remote):
            vu["vms"] = vms
            raise SystemExit

        for prod in (True, False):
            vu.clear()
            t_ = todo()
            t_._qemu_import_module = lambda: object()
            t_._qemu_vm_meta = lambda nom, mod: ("debian", "13", "amd64")
            with self.subTest(prod=prod):
                with mock.patch.object(mon, "launch_installs", capture):
                    with contextlib.suppress(SystemExit):
                        t_._qemu_install_erplibre_monitored(
                            ["vm-e"],
                            "develop",
                            {"vm-e": "192.0.2.8"},
                            CMD,
                            prod,
                        )
                entree = vu["vms"][0]
                self.assertEqual("erpnext", entree["app"])
                self.assertIs(prod, entree.get("prod", False))

    def test_the_monitor_manifest_keeps_production(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        with (
            mock.patch.object(mon, "_launch_one", lambda *a, **k: None),
            mock.patch.object(mon, "session_dir", lambda: Path(tmp.name)),
            mock.patch.object(mon, "local_uuid", lambda _n: ""),
        ):
            chemin = mon.launch_installs(
                [
                    dict(self.VM, prod=True),
                    {"name": "vm-d", "ip": "192.0.2.9", "app": "erpnext"},
                ],
                "develop",
                "true",
            )
        par = {
            v["name"]: v for v in json.loads(Path(chemin).read_text())["vms"]
        }
        self.assertIs(True, par["vm-e"]["prod"])
        self.assertNotIn("prod", par["vm-d"])

    def _motd(self, el_dir="/opt/erplibre", **kw):
        return dq.build_motd(
            "debian", "13", "amd64", "en", el_dir, "", "", app="erpnext", **kw
        )

    def test_the_production_guide_gives_the_url_of_the_mode(self):
        direct = self._motd()
        self.assertIn("http://<ip>:8000", direct)
        self.assertNotIn("nginx", direct)
        self.assertNotIn("Werkzeug", direct)
        self.assertIn("run.py restart --instance erpnext", direct)
        self.assertIn("journalctl -u erplibre-erpnext-erpnext", direct)
        self.assertIn("https://<ip>/", self._motd(access=access.SELF_SIGNED))
        le = self._motd(access=access.LETSENCRYPT, domain=DOMAINE)
        self.assertIn(f"https://{DOMAINE}/", le)
        self.assertIn("sudo systemctl reload nginx", le)
        for txt in (direct, le):
            self.assertLessEqual(max(len(lg) for lg in txt.splitlines()), 80)

    def test_the_development_guide_is_unchanged(self):
        dev = self._motd("~/git/erplibre")
        self.assertIn("Werkzeug", dev)
        self.assertNotIn("journalctl", dev)
        self.assertEqual(en.PROD_EL_DIR, dq.PROD_EL_DIR)
        self.assertEqual(
            units.prod_unit_names(en.INSTANCE)[0],
            f"erplibre-erpnext-{dq.ERPNEXT_INSTANCE}.service",
        )


class TestLaRelance(unittest.TestCase):
    """restart_cmd sous bash, avec un faux python3 qui note où il tourne."""

    def lancer(self, el_dir, prod_dir):
        with tempfile.TemporaryDirectory() as tmp:
            racine = Path(os.path.realpath(tmp))
            bin_ = racine / "bin"
            bin_.mkdir()
            trace = racine / "trace"
            (bin_ / "python3").write_text(
                f'#!/bin/sh\npwd > {trace}\necho "$@" >> {trace}\n'
            )
            (bin_ / "python3").chmod(0o755)
            cmd = en.restart_cmd(str(el_dir(racine))).replace(
                en.PROD_EL_DIR, str(prod_dir(racine))
            )
            env = dict(os.environ, PATH=f"{bin_}:{os.environ['PATH']}")
            r = subprocess.run(["bash", "-c", cmd], env=env)
            lu = trace.read_text() if trace.exists() else ""
            return r.returncode, lu, racine

    def test_without_a_home_clone_it_runs_from_the_production_clone(self):
        def prod(r):
            (r / "opt").mkdir(exist_ok=True)
            return r / "opt"

        code, lu, racine = self.lancer(lambda r: r / "absent", prod)
        self.assertEqual(0, code)
        self.assertTrue(lu.startswith(str(racine / "opt")))
        self.assertIn("restart --instance erpnext", lu)

    def test_without_any_clone_it_runs_nothing(self):
        code, lu, _racine = self.lancer(
            lambda r: r / "absent", lambda r: r / "aussi-absent"
        )
        self.assertEqual(1, code)
        self.assertEqual("", lu)


if __name__ == "__main__":
    unittest.main(verbosity=2)
