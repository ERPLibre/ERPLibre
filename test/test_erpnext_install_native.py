#!/usr/bin/env python3
# © 2026 TechnoLibre (http://www.technolibre.ca)
# License AGPL-3.0 or later (http://www.gnu.org/licenses/agpl)
"""L'installateur natif d'ERPNext, sur un système simulé.

Rien n'est installé ni téléchargé : un Runner factice répond aux sondes
(paquets présents, MariaDB, uv, nvm, bench, site…), fabrique le bench que
bench init et get-app poseraient, sert les URL à partir d'octets fabriqués
par le test, et enregistre ce qui aurait été lancé. Les fichiers vont dans
des racines jetables (XDG_DATA_HOME, XDG_CONFIG_HOME) ; ce qui s'écrirait
sous sudo reste en mémoire.

Ce qui se garde :
- un système hors de Debian 13 et Ubuntu 24.04+ amd64 est refusé avant
  toute écriture, comme un registre que git commiterait ;
- aucun secret sur argv, jamais ; bench new-site lit les siens dans
  common_site_config.json, en 0600, et ils en sortent même quand il
  échoue ;
- chaque clone se vérifie par son commit épinglé ;
- relancer une installation finie ne refait rien ;
- un refus (registre, instance existante, clone qui n'en est pas un,
  secret resté dans common_site_config.json) ne se dit pas reprenable, et
  un échec de commande, à chaque étape, se reprend à la relance ; un bench
  init que --rollback a défait aussi ;
- un MariaDB sous la version que frappe teste avertit sans refuser ;
- un mot de passe saisi à la relance se repose par l'entrée standard ;
- les cinq ports suivent --port, et un port pris est refusé en le nommant ;
- les applications optionnelles s'installent dans l'ordre de leurs
  dépendances ;
- Chromium qui ne se charge pas nomme la bibliothèque qui manque ;
- le registre des instances est ignoré par git dans ce dépôt.
"""

import contextlib
import hashlib
import io
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

RACINE = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(RACINE))

from script.erp_common import archive as common_archive  # noqa: E402
from script.erpnext import install_native, lib_erpnext  # noqa: E402


def tgz_uv():
    """Octets d'une archive tar.gz qui porte un binaire uv."""
    import tarfile

    tampon = io.BytesIO()
    with tarfile.open(fileobj=tampon, mode="w:gz") as tar:
        donnees = b"#!/bin/sh\n"
        info = tarfile.TarInfo("uv-x86_64-unknown-linux-gnu/uv")
        info.size = len(donnees)
        info.mode = 0o755
        tar.addfile(info, io.BytesIO(donnees))
    return tampon.getvalue()


def sha(octets):
    return hashlib.sha256(octets).hexdigest()


class Systeme:
    """Une machine Debian simulée, que chaque test ajuste."""

    def __init__(self, pin):
        self.pin = pin
        self.paquets = set()
        self.mariadb_actif = True
        self.sudo_fichiers = {}
        self.sql = []
        self.python_pose = False
        self.node_pose = False
        self.yarn = ""
        self.bench_cli = ""
        self.commits = {}
        self.urls = {}
        self.linger = False
        self.unite_active = False
        self.relances = 0
        self.site_apps = None
        self.new_site_echec = False
        self.new_site_vu = None
        self.mot_de_passe = None
        self.demo_faite = False
        self.chrome_casse = False
        self.ports_pris = set()
        # Fragments de commande qui échouent (code 1), quel que soit le
        # reste de l'argv.
        self.echecs = set()
        # Vrai : les redis du bench n'écoutent jamais, unité active ou non.
        self.redis_muet = False
        # Vrai : bench init réussit sans poser le clone de frappe.
        self.init_sans_clone = False
        # Vrai : bench init échoue, efface le bench (--rollback) et sort
        # sur 0, comme frappe-bench le fait.
        self.init_defait = False
        # Version que rend SELECT VERSION().
        self.version_mariadb = "11.8.3-MariaDB-0+deb13u1"
        # Vrai : bench get-app réussit sans poser de clone.
        self.get_app_sans_clone = False
        # Appelé après demo_data.py, pour défaire ce qu'une étape a posé.
        self.apres_demo = None
        # Vrai : bench use écrit « Site … does not exist » et sort en 0
        # sans rien changer, comme frappe le fait d'un site sans
        # site_config.json.
        self.use_sans_effet = False
        # Vrai : le fichier de MariaDB se lit sans sudo, comme son mode
        # 0644 le permet.
        self.conf_lisible = False
        # Faux : le compte de l'instance n'a plus ses droits.
        self.compte_droits = True
        # Les fichiers d'options vus par le client mariadb sans sudo.
        self.options_vues = []

    def client_mariadb(self, argv):
        """Le client mariadb sans sudo : il lit compte et mot de passe dans
        son fichier d'options et se connecte quand le dernier SQL de
        « sudo mariadb » a posé ce mot de passe sur les deux hôtes."""
        chemin = argv[1].split("=", 1)[1]
        self.options_vues.append((chemin, os.stat(chemin).st_mode & 0o777))
        lu = dict(
            ligne.split("=", 1)
            for ligne in Path(chemin).read_text().splitlines()
            if "=" in ligne
        )
        compte, mdp = lu.get("user"), lu.get("password")
        sql = self.sql[-1] if self.sql else ""
        if not all(
            f"ALTER USER '{compte}'@'{hote}' IDENTIFIED BY '{mdp}';" in sql
            for hote in ("localhost", "127.0.0.1")
        ):
            return 1, "ERROR 1045 (28000): Access denied"
        droits = (
            f"GRANT ALL PRIVILEGES ON *.* TO `{compte}`@`127.0.0.1`"
            " IDENTIFIED BY PASSWORD '*X' WITH GRANT OPTION"
            if self.compte_droits
            else f"GRANT USAGE ON *.* TO `{compte}`@`127.0.0.1`"
        )
        return 0, f"{self.version_mariadb}\n{droits}\n"

    # -- aides -------------------------------------------------------------

    def bench(self, cwd):
        return Path(cwd)

    def poser_clone(self, chemin, commit):
        (chemin / ".git").mkdir(parents=True, exist_ok=True)
        self.commits[str(chemin)] = commit

    def ajouter_app(self, bench, app):
        apps = bench / "sites" / "apps.txt"
        lignes = apps.read_text().split() if apps.exists() else []
        if app not in lignes:
            lignes.append(app)
        apps.write_text("\n".join(lignes) + "\n")

    def port_libre(self, port):
        if port in self.ports_pris:
            return False
        redis = {13000, 11000, 13001, 11001}
        if self.redis_muet and port in redis:
            return True
        return not (self.unite_active and port in redis)

    # -- réponses ----------------------------------------------------------

    def repondre(self, argv, cwd=None, env=None, stdin=None):
        joint = " ".join(argv)
        if any(fragment in joint for fragment in self.echecs):
            return 1, "boom"
        if "--user" in argv and "is-active" in argv:
            return (0, "") if self.unite_active else (3, "")
        if argv[0] == "dpkg-query":
            ok = argv[-1] in self.paquets
            return (0, "install ok installed") if ok else (1, "")
        if argv[:2] == ["systemctl", "is-active"]:
            return (0, "") if self.mariadb_actif else (3, "")
        if argv[:2] == ["sudo", "cat"]:
            texte = self.sudo_fichiers.get(argv[2])
            return (0, texte) if texte is not None else (1, "")
        if argv == install_native.MARIADB_VERSION:
            return 0, self.version_mariadb + "\n"
        if argv == ["sudo", "mariadb"]:
            self.sql.append(stdin)
            return 0, ""
        if argv[0] == install_native.MARIADB_CLIENT:
            return self.client_mariadb(argv)
        if argv[0] == "curl":
            dest, url = argv[argv.index("-o") + 1], argv[-1]
            if url not in self.urls:
                return 22, "404"
            Path(dest).write_bytes(self.urls[url])
            return 0, ""
        if argv[1:] == ["--version"] and argv[0].endswith("/uv"):
            return 0, f"uv {self.pin['uv_version']}"
        if argv[1:3] == ["python", "find"]:
            return (0, "/py/bin/python3.14\n") if self.python_pose else (2, "")
        if argv[1:3] == ["python", "install"]:
            self.python_pose = True
            return 0, ""
        if len(argv) > 1 and argv[1] == "venv":
            bin_ = Path(argv[-1], "bin")
            bin_.mkdir(parents=True, exist_ok=True)
            (bin_ / "python").write_text("")
            return 0, ""
        if argv[1:3] == ["pip", "install"]:
            self.bench_cli = argv[-1].split("==")[1]
            python = Path(argv[argv.index("--python") + 1])
            (python.parent / "bench").write_text("")
            return 0, ""
        if argv[0].endswith("/python") and argv[1] == "-c":
            if argv[2] == install_native.PROBE_VERSIONS:
                out = (
                    {"frappe-bench": self.bench_cli} if self.bench_cli else {}
                )
                return 0, json.dumps(out)
            if argv[2] == install_native.INSTALLED_APPS:
                if self.site_apps is None:
                    return 1, "no site"
                return 0, json.dumps(self.site_apps)
            if argv[2] == install_native.SET_PASSWORD:
                self.mot_de_passe = stdin
                return 0, ""
        if "nvm which" in joint:
            if not self.node_pose:
                return 3, "N/A"
            return 0, "/n/versions/node/v24.9.0/bin/node\n"
        if "nvm install" in joint:
            self.node_pose = True
            return 0, ""
        if "yarn --version" in joint:
            return (0, self.yarn) if self.yarn else (127, "")
        if "npm install -g" in joint:
            self.yarn = argv[-1]
            return 0, ""
        if argv[:2] == ["git", "-C"]:
            commit = self.commits.get(argv[2])
            return (0, commit + "\n") if commit else (128, "")
        if argv[0].endswith("/bench"):
            return self.bench_cmd(argv[1:], Path(cwd or "."), stdin)
        if argv[-1] == "--version" and argv[0].endswith("headless_shell"):
            if self.chrome_casse:
                return 127, "error while loading shared libraries"
            return 0, "Google Chrome for Testing 133.0.6943.35\n"
        if argv[0] == "ldd":
            return 0, "\tlibnss3.so => not found\n\tlibc.so.6 => /lib/libc"
        if "demo_data.py" in joint:
            fait = "-" if self.demo_faite else "setup, TPS et TVQ (Québec)"
            self.demo_faite = True
            if self.apres_demo:
                self.apres_demo()
            return 0, f"ERPLIBRE_DEMO {fait}"
        if argv[0] == "loginctl":
            return 0, "yes" if self.linger else "no"
        if argv[:3] == ["sudo", "loginctl", "enable-linger"]:
            self.linger = True
            return 0, ""
        if argv[:2] == ["systemctl", "--user"] and argv[2] in (
            "start",
            "restart",
        ):
            if argv[2] == "restart" or not self.unite_active:
                self.relances += 1
            self.unite_active = True
            return 0, ""
        return 0, ""

    def bench_cmd(self, args, cwd, stdin):
        if args[0] == "init":
            bench = cwd / args[-1]
            if self.init_defait:
                return 0, "Traceback: boom\nRolling back Bench"
            (bench / "env" / "bin").mkdir(parents=True)
            (bench / "env" / "bin" / "python").write_text("")
            (bench / "sites").mkdir()
            if self.init_sans_clone:
                return 0, ""
            self.poser_clone(
                bench / "apps" / "frappe", self.pin["frappe"]["commit"]
            )
            self.ajouter_app(bench, "frappe")
            conf = lib_erpnext.ports_config(lib_erpnext.bench_ports(8000))
            (bench / "sites" / "common_site_config.json").write_text(
                json.dumps(conf)
            )
            return 0, ""
        if args[0] == "get-app":
            url = args[-2] if args[-1] == "--overwrite" else args[-1]
            app = url.rsplit("/", 1)[1].removesuffix(".git")
            if self.get_app_sans_clone:
                return 0, ""
            self.poser_clone(
                cwd / "apps" / app,
                lib_erpnext.app_ref(self.pin, app)["commit"],
            )
            self.ajouter_app(cwd, app)
            return 0, ""
        if args[0] == "setup-chrome":
            exe = cwd / install_native.CHROMIUM
            exe.parent.mkdir(parents=True)
            exe.write_text("")
            return 0, ""
        conf_path = cwd / "sites" / "common_site_config.json"
        if args[0] == "new-site":
            conf = json.loads(conf_path.read_text())
            self.new_site_vu = {
                "cles": {k: conf.get(k) for k in lib_erpnext.TEMP_CONF_KEYS},
                "mode": conf_path.stat().st_mode & 0o777,
                "argv": list(args),
            }
            site = cwd / "sites" / args[1]
            site.mkdir(exist_ok=True)
            if self.new_site_echec:
                return 1, "Traceback: boom"
            (site / "site_config.json").write_text('{"db_password": "x"}')
            self.site_apps = ["frappe"]
            return 0, ""
        if args[0] == "--site" and args[2] == "install-app":
            self.site_apps.append(args[3])
            return 0, ""
        if args[0] == "use":
            if self.use_sans_effet:
                return 0, f"Site {args[1]} does not exist"
            conf = json.loads(conf_path.read_text())
            conf["default_site"] = args[1]
            conf_path.write_text(json.dumps(conf))
            return 0, ""
        return 0, ""


class FauxRunner:
    """Runner simulé : il délègue au Systeme et note ce qu'il lance."""

    def __init__(self, systeme, dry_run=False):
        self.systeme = systeme
        self.dry_run = dry_run
        self.lances = []  # (argv, stdin, env)
        self.sondes = []
        self.sortie = []

    def out(self, texte):
        self.sortie.append(texte)

    def run(self, argv, input=None, cwd=None, env=None):
        self.lances.append((list(argv), input, env))
        if self.dry_run:
            return 0, ""
        return self.systeme.repondre(list(argv), cwd, env, input)

    def probe(self, argv, cwd=None):
        self.sondes.append(list(argv))
        if self.dry_run and argv[0] == "sudo":
            return None
        return self.systeme.repondre(list(argv), cwd)

    def write(
        self, path, text, mode=0o600, sudo=False, owner=None, group=None
    ):
        if self.dry_run:
            return
        if sudo:
            self.systeme.sudo_fichiers[path] = text
            return
        Path(path).write_text(text)
        os.chmod(path, mode)


class Base(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        racine = Path(self.tmp.name)
        self.racine = racine / "depot"
        self.racine.mkdir()
        env = {
            "XDG_DATA_HOME": str(racine / "data"),
            "XDG_CONFIG_HOME": str(racine / "config"),
        }
        os.environ.pop(lib_erpnext.ENV_ADMIN_PASSWORD, None)
        patches = [
            mock.patch.dict(os.environ, env),
            mock.patch.object(install_native, "ROOT", str(self.racine)),
        ]
        pin = lib_erpnext.read_pin(str(RACINE))
        uv = tgz_uv()
        nvm = b"nvm() { :; }\n"
        pin.update(uv_sha256=sha(uv), nvm_sha256=sha(nvm))
        self.pin = pin
        patches.append(
            mock.patch.object(lib_erpnext, "read_pin", return_value=pin)
        )
        # Le gestionnaire systemd du compte répond d'emblée ; son attente se
        # teste dans test_erp_common_native.
        patches.append(
            mock.patch.object(
                install_native, "wait_user_manager", return_value=True
            )
        )
        for p in patches:
            p.start()
            self.addCleanup(p.stop)
        self.addCleanup(self.tmp.cleanup)
        self.systeme = Systeme(pin)
        self.systeme.urls = {pin["uv_url"]: uv, pin["nvm_url"]: nvm}
        self.systeme.paquets = set(install_native.APT_PACKAGES)

    def faits(self, **extra):
        faits = {
            "os_id": "debian",
            "version_id": "13",
            "machine": "x86_64",
            "has_systemd": True,
            "user": "dev",
            "uid": 1000,
            "mem_mb": 8192,
            "registry_committable": False,
            "port_free": self.systeme.port_libre,
            "http_get": lambda url: (
                '{"message":"pong"}' if self.systeme.unite_active else ""
            ),
            "sleep": lambda s: None,
            "read_text": lambda chemin: (
                self.systeme.sudo_fichiers.get(chemin)
                if self.systeme.conf_lisible
                else None
            ),
        }
        faits.update(extra)
        return faits

    def installer(self, *extra, faits=None, dry_run=False):
        runner = FauxRunner(self.systeme, dry_run=dry_run)
        sortie = io.StringIO()
        with contextlib.redirect_stdout(sortie):
            code = install_native.main(
                ["--instance", "demo", "--yes", *extra],
                facts=self.faits(**(faits or {})),
                runner=runner,
            )
        self.texte = "\n".join(runner.sortie) + sortie.getvalue()
        return code, runner

    def etat(self, *parts):
        return Path(self.tmp.name, "data", "ERPLibre", "erpnext", *parts)

    def bench(self, *parts):
        return self.etat("demo", install_native.BENCH_DIR, *parts)

    def secrets(self):
        texte = (self.etat("demo") / "secrets.env").read_text()
        return dict(ligne.split("=", 1) for ligne in texte.splitlines())

    def reprise(self):
        """La ligne qui dit une étape reprenable, dans la langue de t() :
        chercher le texte anglais réussirait toujours sous une autre."""
        return install_native.t(
            "Nothing was undone: running again resumes at this step."
        )

    def message(self, cle, *valeurs):
        """Le message `cle` traduit par t(), rempli de `valeurs`."""
        texte = install_native.t(cle)
        return texte % valeurs if valeurs else texte

    def commandes(self, runner):
        return [" ".join(a) for a, _i, _e in runner.lances]


class TestRefus(Base):
    def test_systemes_refuses_avant_toute_ecriture(self):
        for faits in (
            {"os_id": "debian", "version_id": "12"},
            {"os_id": "ubuntu", "version_id": "22.04"},
            {"os_id": "fedora", "version_id": "43"},
            {"os_id": "arch", "version_id": ""},
            {"os_id": "nixos", "version_id": "25.05"},
            {"machine": "aarch64"},
            {"has_systemd": False},
            {"uid": 0},
            {"registry_committable": True},
        ):
            with self.subTest(**faits):
                code, runner = self.installer(faits=faits)
                self.assertEqual(code, 1)
                self.assertEqual(runner.lances, [])
                self.assertFalse(self.etat().exists())
                self.assertNotIn(self.reprise(), self.texte)

    def test_refus_nomme_le_systeme(self):
        self.installer(faits={"os_id": "debian", "version_id": "12"})
        self.assertIn("debian 12", self.texte)
        self.installer(faits={"machine": "aarch64"})
        self.assertIn("aarch64", self.texte)

    def test_port_pris_par_un_autre_serveur(self):
        self.systeme.ports_pris = {9000}
        code, runner = self.installer()
        self.assertEqual(code, 1)
        self.assertEqual(runner.lances, [])
        self.assertIn("9000", self.texte)
        self.assertIn("socketio_port", self.texte)

    def test_ports_tenus_par_l_unite_de_l_instance(self):
        self.systeme.unite_active = True
        self.systeme.ports_pris = {8000, 9000}
        code, _runner = self.installer()
        self.assertEqual(code, 0, self.texte)

    def test_port_d_une_autre_instance(self):
        registre = self.racine / lib_erpnext.REGISTRY
        registre.parent.mkdir(parents=True)
        registre.write_text(
            json.dumps({"instances": {"autre": {"port": 8000}}})
        )
        code, runner = self.installer()
        self.assertEqual(code, 1)
        self.assertEqual(runner.lances, [])
        self.assertIn("autre", self.texte)

    def refus_avant_ecriture(self, *nommes):
        """L'installation échoue au premier contrôle sans rien lancer ni
        écrire, nomme chacun de `nommes`, et ne se dit pas reprenable."""
        code, runner = self.installer()
        self.assertEqual(code, 1, self.texte)
        self.assertEqual(runner.lances, [])
        self.assertFalse(self.etat().exists())
        for nomme in nommes:
            self.assertIn(nomme, self.texte)
        self.assertNotIn(self.reprise(), self.texte)

    def ecrire_registre(self, texte):
        registre = self.racine / lib_erpnext.REGISTRY
        registre.parent.mkdir(parents=True, exist_ok=True)
        registre.write_text(texte)

    def test_instance_existante_en_production(self):
        fiche = {"mode": "prod", "port": 8000}
        self.ecrire_registre(json.dumps({"instances": {"demo": fiche}}))
        self.refus_avant_ecriture("demo", "prod")

    def test_instance_existante_sur_un_autre_port(self):
        fiche = {"mode": "dev", "port": 8001}
        self.ecrire_registre(json.dumps({"instances": {"demo": fiche}}))
        self.refus_avant_ecriture("demo", "8001")

    def test_registre_illisible(self):
        self.ecrire_registre("{pas du JSON")
        self.refus_avant_ecriture(
            self.message("ERPNext registry unreadable: %s", "")
        )

    def test_le_refus_git_nomme_le_gitignore_racine(self):
        code, _runner = self.installer(faits={"registry_committable": True})
        self.assertEqual(code, 1)
        dossier = os.path.dirname(lib_erpnext.REGISTRY)
        self.assertIn(f"/{dossier}/", self.texte)
        lignes = (RACINE / ".gitignore").read_text().splitlines()
        self.assertIn(f"/{dossier}/", lignes)

    def test_saisies_invalides(self):
        for argv in (
            ["--instance", "Demo"],
            ["--instance", "demo", "--port", "80"],
            ["--instance", "demo", "--port", "63000"],
            ["--instance", "demo", "--apps", "helpdesk"],
            ["--instance", "demo", "--mode", "prod", "--web", "nginx"],
        ):
            with self.subTest(argv=argv):
                with contextlib.redirect_stdout(io.StringIO()):
                    with contextlib.redirect_stderr(io.StringIO()):
                        try:
                            code = install_native.main(
                                argv, facts=self.faits()
                            )
                        except SystemExit as e:
                            code = e.code
                self.assertEqual(code, 2)

    def test_mot_de_passe_saisi_sur_deux_lignes(self):
        with mock.patch.dict(
            os.environ, {lib_erpnext.ENV_ADMIN_PASSWORD: "a\nb"}
        ):
            code, runner = self.installer()
        self.assertEqual(code, 2)
        self.assertEqual(runner.lances, [])

    def test_ram_faible_avertit_sans_refuser(self):
        code, _runner = self.installer(faits={"mem_mb": 2048})
        self.assertEqual(code, 0, self.texte)
        self.assertIn("2048", self.texte)
        self.assertIn(str(lib_erpnext.RAM_RECOMMENDED_MB), self.texte)


class TestInstallation(Base):
    def test_installation_complete(self):
        code, runner = self.installer()
        self.assertEqual(code, 0, self.texte)
        valeurs = self.secrets()
        self.assertEqual(set(valeurs), set(install_native.SECRET_LENGTHS))
        for argv, _stdin, _env in runner.lances:
            for secret in valeurs.values():
                self.assertNotIn(secret, " ".join(argv))
        for argv in runner.sondes:
            for secret in valeurs.values():
                self.assertNotIn(secret, " ".join(argv))
        for secret in valeurs.values():
            self.assertNotIn(secret, self.texte)
        mode = (self.etat("demo") / "secrets.env").stat().st_mode & 0o777
        self.assertEqual(mode, 0o600)
        # MariaDB : utf8mb4, et le compte d'administration de l'instance.
        self.assertIn(
            "utf8mb4_unicode_ci",
            self.systeme.sudo_fichiers[install_native.MARIADB_CONF],
        )
        (sql,) = self.systeme.sql
        self.assertIn("'erpnext_demo_admin'@'127.0.0.1'", sql)
        self.assertIn(valeurs["DB_ROOT_PASSWORD"], sql)
        # new-site a lu ses secrets dans le fichier, en 0600, et ils en
        # sont sortis ; le fichier a repris son mode.
        vu = self.systeme.new_site_vu
        self.assertEqual(vu["mode"], 0o600)
        self.assertEqual(vu["cles"]["root_login"], "erpnext_demo_admin")
        self.assertEqual(
            vu["cles"]["root_password"], valeurs["DB_ROOT_PASSWORD"]
        )
        self.assertEqual(
            vu["cles"]["admin_password"], valeurs["ADMIN_PASSWORD"]
        )
        self.assertEqual(
            vu["argv"][:4],
            ["new-site", "demo.localhost", "--db-name", "erpnext_demo"],
        )
        conf_path = self.bench("sites", "common_site_config.json")
        conf = json.loads(conf_path.read_text())
        for cle in lib_erpnext.TEMP_CONF_KEYS:
            self.assertNotIn(cle, conf)
        self.assertEqual(conf_path.stat().st_mode & 0o777, 0o644)
        self.assertEqual(conf["default_site"], "demo.localhost")
        site = self.bench("sites", "demo.localhost", "site_config.json")
        self.assertEqual(site.stat().st_mode & 0o777, 0o600)
        # Le bench sur l'étiquette de frappe, erpnext installé sur le site.
        commandes = self.commandes(runner)
        (init,) = [c for c in commandes if " init " in c]
        self.assertIn(f"--frappe-branch {self.pin['frappe']['tag']}", init)
        self.assertIn("--python /py/bin/python3.14", init)
        self.assertIn("--rollback", init)
        self.assertEqual(self.systeme.site_apps, ["frappe", "erpnext"])
        # Unité, linger, relance avant la vérification.
        unite = Path(
            self.tmp.name,
            "config",
            "systemd",
            "user",
            "erplibre-erpnext-demo.service",
        ).read_text()
        self.assertIn("bench start", unite)
        self.assertIn("/n/versions/node/v24.9.0/bin", unite)
        self.assertTrue(self.systeme.linger)
        self.assertIn(
            [
                "systemctl",
                "--user",
                "restart",
                "erplibre-erpnext-demo.service",
            ],
            [a for a, _i, _e in runner.lances],
        )
        registre = json.loads((self.racine / lib_erpnext.REGISTRY).read_text())
        fiche = registre["instances"]["demo"]
        self.assertEqual(fiche["port"], 8000)
        self.assertEqual(fiche["site"], "demo.localhost")
        self.assertEqual(fiche["version"], self.pin["erpnext"]["tag"])
        self.assertEqual(fiche["apps"], ["erpnext"])
        self.assertEqual(fiche["admin_login"], "Administrator")

    def test_relance_ne_refait_rien(self):
        self.assertEqual(self.installer()[0], 0, self.texte)
        code, runner = self.installer()
        self.assertEqual(code, 0, self.texte)
        commandes = self.commandes(runner)
        for interdit in (
            "curl",
            "uv python install",
            " venv ",
            "pip install",
            "nvm install",
            "npm install",
            " init ",
            "get-app",
            "setup-chrome",
            "setup redis",
            "new-site",
            "install-app",
            " use ",
            "enable-linger",
            "restart",
        ):
            self.assertFalse(
                any(interdit in c for c in commandes), (interdit, commandes)
            )
        self.assertIsNone(self.systeme.mot_de_passe)
        demo = next(x for x in runner.sortie if x.startswith("[19/22]"))
        self.assertTrue(demo.endswith(install_native.t("already done")))

    def test_mot_de_passe_saisi_a_la_relance(self):
        self.assertEqual(self.installer()[0], 0)
        with mock.patch.dict(
            os.environ, {lib_erpnext.ENV_ADMIN_PASSWORD: "Nouveau42"}
        ):
            code, runner = self.installer()
        self.assertEqual(code, 0, self.texte)
        self.assertEqual(self.systeme.mot_de_passe, "Nouveau42\n")
        for argv, _i, _e in runner.lances:
            self.assertNotIn("Nouveau42", " ".join(argv))
        self.assertEqual(self.secrets()["ADMIN_PASSWORD"], "Nouveau42")
        # Posé une fois, il ne se repose plus.
        self.systeme.mot_de_passe = None
        self.assertEqual(self.installer()[0], 0)
        self.assertIsNone(self.systeme.mot_de_passe)

    def test_echec_de_new_site_retire_les_secrets_et_reprend(self):
        self.systeme.new_site_echec = True
        self.assertEqual(self.installer()[0], 1)
        conf = json.loads(
            self.bench("sites", "common_site_config.json").read_text()
        )
        for cle in lib_erpnext.TEMP_CONF_KEYS:
            self.assertNotIn(cle, conf)
        premier = self.secrets()
        self.systeme.new_site_echec = False
        code, _runner = self.installer()
        self.assertEqual(code, 0, self.texte)
        # Le site à moitié créé est repris par --force, avec les MÊMES
        # secrets.
        self.assertIn("--force", self.systeme.new_site_vu["argv"])
        self.assertEqual(self.secrets(), premier)

    def test_applications_optionnelles_dans_l_ordre(self):
        code, runner = self.installer("--apps", "payments,hrms")
        self.assertEqual(code, 0, self.texte)
        get_apps = [c for c in self.commandes(runner) if "get-app" in c]
        self.assertEqual(len(get_apps), 3)
        attendues = ("erpnext", "hrms", "payments")
        for commande, app in zip(get_apps, attendues, strict=True):
            ref = lib_erpnext.app_ref(self.pin, app)
            self.assertIn(f"--branch {ref['tag']}", commande)
            self.assertTrue(commande.endswith(f"/frappe/{app}.git"))
        self.assertEqual(
            self.systeme.site_apps, ["frappe", "erpnext", "hrms", "payments"]
        )

    def test_relance_garde_les_applications_installees(self):
        self.assertEqual(self.installer("--apps", "crm")[0], 0)
        code, runner = self.installer()
        self.assertEqual(code, 0, self.texte)
        self.assertFalse(any("get-app" in c for c in self.commandes(runner)))
        registre = json.loads((self.racine / lib_erpnext.REGISTRY).read_text())
        self.assertEqual(
            registre["instances"]["demo"]["apps"], ["erpnext", "crm"]
        )

    def test_commit_qui_differe_de_l_epinglage(self):
        self.assertEqual(self.installer()[0], 0)
        self.systeme.commits[str(self.bench("apps", "frappe"))] = "f" * 40
        code, _runner = self.installer()
        self.assertEqual(code, 1)
        self.assertIn("f" * 40, self.texte)
        self.assertIn(self.pin["frappe"]["commit"], self.texte)
        self.assertNotIn(self.reprise(), self.texte)

    def test_bench_incomplet_est_nomme(self):
        self.bench().mkdir(parents=True)
        code, runner = self.installer()
        self.assertEqual(code, 1)
        self.assertIn(str(self.bench()), self.texte)
        self.assertFalse(any(" init " in c for c in self.commandes(runner)))

    def test_application_qui_n_est_pas_un_clone(self):
        self.assertEqual(self.installer()[0], 0, self.texte)
        dossier = self.bench("apps", "erpnext")
        shutil.rmtree(dossier)
        dossier.mkdir()
        code, runner = self.installer()
        self.assertEqual(code, 1)
        self.assertIn(
            self.message(
                "%s exists but is not a git clone: remove it, then run again.",
                dossier,
            ),
            self.texte,
        )
        self.assertFalse(any("get-app" in c for c in self.commandes(runner)))
        self.assertNotIn(self.reprise(), self.texte)

    def test_secret_reste_dans_la_configuration_commune(self):
        self.assertEqual(self.installer()[0], 0, self.texte)
        conf_path = self.bench("sites", "common_site_config.json")
        conf = json.loads(conf_path.read_text())
        conf["root_password"] = "ValeurInventee73"
        conf_path.write_text(json.dumps(conf))
        code, _runner = self.installer()
        self.assertEqual(code, 1)
        self.assertIn("root_password", self.texte)
        self.assertNotIn("ValeurInventee73", self.texte)
        self.assertNotIn(self.reprise(), self.texte)

    def test_clone_que_bench_n_a_pas_inscrit(self):
        self.assertEqual(self.installer()[0], 0, self.texte)
        apps = self.bench("sites", "apps.txt")
        apps.write_text("frappe\n")
        code, runner = self.installer()
        self.assertEqual(code, 0, self.texte)
        (get_app,) = [c for c in self.commandes(runner) if "get-app" in c]
        self.assertTrue(get_app.endswith("/frappe/erpnext.git --overwrite"))
        self.assertIn("erpnext", apps.read_text().split())

    def test_mariadb_arrete_est_demarre(self):
        self.systeme.mariadb_actif = False
        code, runner = self.installer()
        self.assertEqual(code, 0, self.texte)
        self.assertIn(
            ["sudo", "systemctl", "enable", "--now", "mariadb"],
            [a for a, _i, _e in runner.lances],
        )

    def test_redis_qui_ne_repondent_pas(self):
        self.systeme.redis_muet = True
        code, runner = self.installer()
        self.assertEqual(code, 1)
        self.assertIn("13000", self.texte)
        self.assertIn(str(self.etat("demo", "bench.log")), self.texte)
        self.assertFalse(any("new-site" in c for c in self.commandes(runner)))

    def test_bench_init_sans_clone_de_frappe(self):
        self.systeme.init_sans_clone = True
        code, runner = self.installer()
        self.assertEqual(code, 1)
        self.assertIn(
            self.message("bench init left no frappe clone."), self.texte
        )
        self.assertIn(
            self.message(
                "%s is an incomplete bench: remove it, then run again.",
                self.bench(),
            ),
            self.texte,
        )
        self.assertNotIn(self.reprise(), self.texte)
        self.assertFalse(any("get-app" in c for c in self.commandes(runner)))

    def test_chromium_qui_ne_se_charge_pas(self):
        self.systeme.chrome_casse = True
        code, _runner = self.installer()
        self.assertEqual(code, 1)
        self.assertIn("libnss3.so", self.texte)

    def test_autre_port_decale_les_cinq(self):
        code, runner = self.installer("--port", "8001")
        self.assertEqual(code, 0, self.texte)
        conf = json.loads(
            self.bench("sites", "common_site_config.json").read_text()
        )
        self.assertEqual(conf["webserver_port"], 8001)
        self.assertEqual(conf["webserver_host"], "127.0.0.1")
        self.assertEqual(conf["socketio_port"], 9001)
        self.assertEqual(conf["redis_queue"], "redis://127.0.0.1:11001")
        self.assertEqual(conf["redis_cache"], "redis://127.0.0.1:13001")
        self.assertEqual(conf["redis_socketio"], "redis://127.0.0.1:13001")
        commandes = self.commandes(runner)
        self.assertTrue(any(c.endswith("setup redis") for c in commandes))
        self.assertTrue(
            any(c.endswith("setup procfile --yes") for c in commandes)
        )

    def test_commandes_bench_sans_question(self):
        _code, runner = self.installer()
        for argv, stdin, env in runner.lances:
            if argv[0].endswith("/bench"):
                self.assertEqual(stdin, "", argv)
                self.assertIn("/n/versions/node/v24.9.0/bin", env["PATH"])
                self.assertEqual(env["UV_SYSTEM_CERTS"], "1")

    def test_paquets_manquants(self):
        self.systeme.paquets = {"curl"}
        _code, runner = self.installer()
        apt = [a for a, _i, _e in runner.lances if "apt-get" in a]
        self.assertEqual(apt[0], ["sudo", "apt-get", "update"])
        self.assertNotIn("curl", apt[1])
        for paquet in (
            "mariadb-server",
            "redis-server",
            "libmariadb-dev",
            "pkg-config",
            "build-essential",
            "libatomic1",
            "libnss3",
        ):
            self.assertIn(paquet, apt[1])

    def test_sans_demo(self):
        _code, runner = self.installer("--no-demo")
        self.assertFalse(
            any("demo_data.py" in c for c in self.commandes(runner))
        )

    def test_essai_a_blanc_ecrit_rien(self):
        code, runner = self.installer(dry_run=True)
        self.assertEqual(code, 0, self.texte)
        self.assertFalse(self.etat().exists())
        self.assertFalse((self.racine / "private").exists())
        self.assertEqual(self.systeme.sudo_fichiers, {})


class TestEchecsReprenables(Base):
    """Une commande qui échoue arrête l'installation sur son message, se
    dit reprenable, et la relance, une fois la cause levée, termine."""

    def echoue_puis_reprend(self, fragment, message, *extra, apres=None):
        """`message` : (clé i18n, valeurs) du refus attendu ; `extra` :
        arguments des deux passages ; `apres` : appelé entre les deux, pour
        poser l'état qu'un échec réel laisse. Rend le runner de la relance."""
        self.systeme.echecs = {fragment}
        code, _runner = self.installer(*extra)
        self.assertEqual(code, 1)
        self.assertIn(self.message(*message), self.texte)
        self.assertIn(self.reprise(), self.texte)
        self.systeme.echecs = set()
        if apres:
            apres()
        code, runner = self.installer(*extra)
        self.assertEqual(code, 0, self.texte)
        return runner

    def test_bench_use_sans_effet(self):
        """bench use qui sort en 0 sans poser default_site arrête
        l'installation sur son nom, au lieu d'un « fait » trompeur."""
        self.systeme.use_sans_effet = True
        code, _runner = self.installer()
        self.assertEqual(code, 1)
        self.assertIn(
            self.message(
                "bench use did not make %s the default site.",
                "demo.localhost",
            ),
            self.texte,
        )
        self.assertIn("does not exist", self.texte)
        self.systeme.use_sans_effet = False
        code, _runner = self.installer()
        self.assertEqual(code, 0, self.texte)

    def test_default_site_sans_site_config_se_repose(self):
        """default_site nommé mais site_config.json illisible n'est pas
        « déjà fait » : bench use repasse."""
        code, _runner = self.installer()
        self.assertEqual(code, 0, self.texte)
        conf = self.bench("sites", "demo.localhost", "site_config.json")
        sauve = conf.read_text()
        conf.write_text("")
        self.systeme.use_sans_effet = True
        code, _runner = self.installer()
        self.assertEqual(code, 1)
        conf.write_text(sauve)
        self.systeme.use_sans_effet = False

    def test_mariadb_qui_ne_demarre_pas(self):
        self.systeme.mariadb_actif = False
        self.echoue_puis_reprend(
            "enable --now mariadb", ("Database server does not start.",)
        )

    def test_python_d_uv(self):
        self.echoue_puis_reprend(
            "python install --no-bin",
            ("uv cannot install Python %s.", self.pin["python"]),
        )

    def test_node_de_nvm(self):
        self.echoue_puis_reprend(
            "nvm install", ("nvm cannot install Node %s.", self.pin["node"])
        )

    def test_yarn(self):
        self.echoue_puis_reprend(
            "npm install -g", ("npm cannot install yarn %s.", self.pin["yarn"])
        )

    def test_frappe_bench(self):
        self.echoue_puis_reprend(
            "pip install",
            ("Cannot install frappe-bench %s.", self.pin["bench"]),
        )

    def test_mot_de_passe_de_l_administrateur(self):
        self.assertEqual(self.installer()[0], 0, self.texte)
        with mock.patch.dict(
            os.environ, {lib_erpnext.ENV_ADMIN_PASSWORD: "Inventee58"}
        ):
            self.echoue_puis_reprend(
                "update_password", ("Cannot set the admin password.",)
            )
        self.assertEqual(self.systeme.mot_de_passe, "Inventee58\n")
        self.assertNotIn("Inventee58", self.texte)

    def test_mariadb_qui_ne_redemarre_pas(self):
        # Un redémarrage manqué laisse le serveur arrêté : la relance le
        # démarre, et il lit alors le fichier déjà posé.
        def arrete():
            self.systeme.mariadb_actif = False

        runner = self.echoue_puis_reprend(
            "restart mariadb",
            ("MariaDB does not restart with %s.", install_native.MARIADB_CONF),
            apres=arrete,
        )
        self.assertIn(
            ["sudo", "systemctl", "enable", "--now", "mariadb"],
            [a for a, _i, _e in runner.lances],
        )

    def test_compte_mariadb(self):
        self.echoue_puis_reprend(
            "sudo mariadb",
            ("Cannot create the MariaDB account %s.", "erpnext_demo_admin"),
        )
        self.assertIn("'erpnext_demo_admin'@'localhost'", self.systeme.sql[-1])

    def test_bench_init(self):
        runner = self.echoue_puis_reprend(
            "init --frappe-branch", ("bench init failed.",)
        )
        self.assertTrue(any(" init " in c for c in self.commandes(runner)))

    def test_bench_init_defait_par_rollback(self):
        # --rollback efface le bench et bench sort sur 0 : l'échec se dit
        # reprenable, sans parler d'un bench incomplet qui n'existe plus.
        self.systeme.init_defait = True
        code, _runner = self.installer()
        self.assertEqual(code, 1)
        self.assertFalse(self.bench().exists())
        self.assertIn(self.message("bench init failed."), self.texte)
        self.assertIn(self.reprise(), self.texte)
        self.assertNotIn(
            self.message(
                "%s is an incomplete bench: remove it, then run again.",
                self.bench(),
            ),
            self.texte,
        )
        self.systeme.init_defait = False
        code, _runner = self.installer()
        self.assertEqual(code, 0, self.texte)

    def test_bench_get_app(self):
        self.echoue_puis_reprend(
            "get-app", ("bench get-app %s failed.", "erpnext")
        )
        self.assertIn("erpnext", self.bench("sites", "apps.txt").read_text())

    def test_bench_get_app_sans_clone(self):
        self.systeme.get_app_sans_clone = True
        code, _runner = self.installer()
        self.assertEqual(code, 1)
        self.assertIn(
            self.message("bench get-app left no %s clone.", "erpnext"),
            self.texte,
        )
        self.assertIn(self.reprise(), self.texte)
        self.systeme.get_app_sans_clone = False
        self.assertEqual(self.installer()[0], 0, self.texte)

    def test_bench_setup_redis(self):
        # Les ports reprennent leur ancienne valeur : la relance régénère
        # la configuration des redis.
        runner = self.echoue_puis_reprend(
            "setup redis",
            ("bench %s failed.", "setup redis"),
            "--port",
            "8001",
        )
        commandes = self.commandes(runner)
        self.assertTrue(any(c.endswith("setup redis") for c in commandes))
        conf = json.loads(
            self.bench("sites", "common_site_config.json").read_text()
        )
        self.assertEqual(conf["webserver_port"], 8001)

    def test_bench_setup_procfile(self):
        self.echoue_puis_reprend(
            "setup procfile",
            ("bench %s failed.", "setup procfile --yes"),
            "--port",
            "8001",
        )

    def test_bench_setup_chrome(self):
        self.echoue_puis_reprend(
            "setup-chrome", ("bench setup-chrome failed.",)
        )

    def test_bench_install_app(self):
        self.echoue_puis_reprend(
            "install-app", ("bench install-app %s failed.", "erpnext")
        )
        self.assertEqual(self.systeme.site_apps, ["frappe", "erpnext"])

    def test_bench_use(self):
        self.echoue_puis_reprend(" use demo.localhost", ("bench use failed.",))
        conf = json.loads(
            self.bench("sites", "common_site_config.json").read_text()
        )
        self.assertEqual(conf["default_site"], "demo.localhost")

    def test_donnees_de_demonstration(self):
        self.echoue_puis_reprend("demo_data.py", ("Demo data failed.",))
        self.assertTrue(self.systeme.demo_faite)

    def test_demonstration_sans_ligne_temoin(self):
        with mock.patch.object(install_native, "DEMO_MARKER", "ABSENT "):
            code, _runner = self.installer()
        self.assertEqual(code, 1)
        self.assertIn(self.message("Demo data failed."), self.texte)
        self.assertIn(self.reprise(), self.texte)

    def test_relance_du_serveur(self):
        # Le site par défaut perdu se repose, ce qui demande une relance du
        # serveur ; manquée, elle laisse l'unité arrêtée, et la relance de
        # l'installation la démarre.
        self.assertEqual(self.installer()[0], 0, self.texte)
        conf_path = self.bench("sites", "common_site_config.json")
        conf = json.loads(conf_path.read_text())
        del conf["default_site"]
        conf_path.write_text(json.dumps(conf))
        unite = "erplibre-erpnext-demo.service"

        def arretee():
            self.systeme.unite_active = False

        relances = self.systeme.relances
        self.echoue_puis_reprend(
            f"restart {unite}",
            (
                "systemctl --user does not answer: %s",
                f"systemctl --user restart {unite}",
            ),
            apres=arretee,
        )
        self.assertEqual(self.systeme.relances, relances + 1)
        self.assertTrue(self.systeme.unite_active)

    def test_page_qui_ne_repond_pas(self):
        code, _runner = self.installer(faits={"http_get": lambda url: ""})
        self.assertEqual(code, 1)
        self.assertIn(
            self.message(
                "The unit runs, but %s does not answer.",
                "http://127.0.0.1:8000",
            ),
            self.texte,
        )
        self.assertIn(self.reprise(), self.texte)
        self.assertEqual(self.installer()[0], 0, self.texte)

    def test_site_qui_ne_repond_pas(self):
        self.assertEqual(self.installer()[0], 0, self.texte)
        apps = self.systeme.site_apps
        self.systeme.site_apps = None
        code, runner = self.installer()
        self.assertEqual(code, 1)
        self.assertIn(
            self.message("The site %s does not answer.", "demo.localhost"),
            self.texte,
        )
        self.assertIn(self.reprise(), self.texte)
        self.assertFalse(
            any("install-app" in c for c in self.commandes(runner))
        )
        self.systeme.site_apps = apps
        self.assertEqual(self.installer()[0], 0, self.texte)

    def test_clone_disparu_avant_la_verification(self):
        def efface():
            shutil.rmtree(self.bench("apps", "erpnext"))
            self.systeme.apres_demo = None

        self.systeme.apres_demo = efface
        code, _runner = self.installer()
        self.assertEqual(code, 1)
        self.assertIn(
            self.message("%s is missing from the bench.", "erpnext"),
            self.texte,
        )
        self.assertIn(self.reprise(), self.texte)
        code, runner = self.installer()
        self.assertEqual(code, 0, self.texte)
        (get_app,) = [c for c in self.commandes(runner) if "get-app" in c]
        self.assertNotIn("--overwrite", get_app)


class TestMariadbSansSudo(Base):
    """Une installation finie juge MariaDB sans sudo."""

    def etape(self, runner):
        return next(x for x in runner.sortie if x.startswith("[4/22]"))

    def sudo_mariadb(self, runner):
        return [
            c
            for c in self.commandes(runner)
            if c.startswith("sudo mariadb")
            or c == f"sudo cat {install_native.MARIADB_CONF}"
        ]

    def test_relance_sans_sudo(self):
        self.assertEqual(self.installer()[0], 0, self.texte)
        self.systeme.conf_lisible = True
        code, runner = self.installer()
        self.assertEqual(code, 0, self.texte)
        self.assertTrue(
            self.etape(runner).endswith(install_native.t("already done"))
        )
        self.assertEqual([], self.sudo_mariadb(runner))
        self.assertNotIn(install_native.MARIADB_VERSION, runner.sondes)
        # Les deux voies, par un fichier d'options 0600, retiré ensuite ;
        # le mot de passe ne passe jamais par la ligne de commande.
        self.assertEqual(2, len(self.systeme.options_vues))
        for chemin, mode in self.systeme.options_vues:
            self.assertEqual(0o600, mode)
            self.assertFalse(os.path.exists(chemin))
        mdp = self.secrets()["DB_ROOT_PASSWORD"]
        for argv in runner.sondes + [a for a, _i, _e in runner.lances]:
            self.assertFalse(any(mdp in a for a in argv), argv)
        routes = [
            a for a in runner.sondes if a[0] == install_native.MARIADB_CLIENT
        ]
        self.assertIn("--protocol=socket", routes[0])
        self.assertIn("--host=127.0.0.1", routes[1])

    def test_compte_sans_ses_droits_repasse_par_sudo(self):
        self.assertEqual(self.installer()[0], 0, self.texte)
        self.systeme.conf_lisible = True
        self.systeme.compte_droits = False
        code, runner = self.installer()
        self.assertEqual(code, 0, self.texte)
        self.assertIn("sudo mariadb", self.commandes(runner))

    def test_mot_de_passe_ecarte_repasse_par_sudo(self):
        self.assertEqual(self.installer()[0], 0, self.texte)
        self.systeme.conf_lisible = True
        self.systeme.sql.append("-- un autre mot de passe\n")
        code, runner = self.installer()
        self.assertEqual(code, 0, self.texte)
        self.assertIn("sudo mariadb", self.commandes(runner))
        self.assertFalse(self.etape(runner).endswith(t_deja()))

    def test_fichier_ecarte_repasse_par_sudo(self):
        self.assertEqual(self.installer()[0], 0, self.texte)
        self.systeme.conf_lisible = True
        self.systeme.sudo_fichiers[install_native.MARIADB_CONF] = "[x]\n"
        code, runner = self.installer()
        self.assertEqual(code, 0, self.texte)
        commandes = self.commandes(runner)
        self.assertIn("sudo systemctl restart mariadb", commandes)
        self.assertIn("sudo mariadb", commandes)

    def test_version_ancienne_avertit_sans_sudo(self):
        self.systeme.version_mariadb = "10.11.7-MariaDB-2ubuntu2"
        faits = {"os_id": "ubuntu", "version_id": "24.04"}
        self.assertEqual(self.installer(faits=faits)[0], 0, self.texte)
        self.systeme.conf_lisible = True
        code, runner = self.installer(faits=faits)
        self.assertEqual(code, 0, self.texte)
        self.assertEqual([], self.sudo_mariadb(runner))
        self.assertIn("10.11.7-MariaDB-2ubuntu2", self.texte)


def t_deja():
    return install_native.t("already done")


class TestVersionMariadb(Base):
    def test_mariadb_sous_la_version_testee_avertit(self):
        self.systeme.version_mariadb = "10.11.7-MariaDB-2ubuntu2"
        code, _runner = self.installer(
            faits={"os_id": "ubuntu", "version_id": "24.04"}
        )
        self.assertEqual(code, 0, self.texte)
        avertissement = self.message(
            "Warning: MariaDB %s is older than %s, the version Frappe v%s"
            " is tested on.",
            "10.11.7-MariaDB-2ubuntu2",
            self.pin["mariadb"],
            self.pin["series"],
        )
        self.assertIn(avertissement, self.texte)

    def test_mariadb_a_la_version_testee_se_tait(self):
        code, _runner = self.installer()
        self.assertEqual(code, 0, self.texte)
        cle = (
            "Warning: MariaDB %s is older than %s, the version Frappe v%s"
            " is tested on."
        )
        texte = self.message(
            cle,
            self.systeme.version_mariadb,
            self.pin["mariadb"],
            self.pin["series"],
        )
        self.assertNotIn(texte, self.texte)


class TestCommandes(unittest.TestCase):
    def test_scripts_bash_valides(self):
        for script in (
            install_native.YARN_VERSION,
            install_native.YARN_INSTALL,
        ):
            r = subprocess.run(["bash", "-n", "-c", script])
            self.assertEqual(r.returncode, 0, script)

    def test_programmes_du_site_se_compilent(self):
        for code in (
            install_native.PROBE_VERSIONS,
            install_native.INSTALLED_APPS,
            install_native.SET_PASSWORD,
        ):
            compile(code, "<site>", "exec")

    def test_mot_de_passe_par_l_entree_standard(self):
        self.assertIn("sys.stdin.read()", install_native.SET_PASSWORD)
        self.assertNotIn("argv[2]", install_native.SET_PASSWORD)

    def test_registre_ignore_par_git(self):
        registre = os.path.join(str(RACINE), lib_erpnext.REGISTRY)
        self.assertFalse(common_archive.committable(registre))

    def test_memoire(self):
        with tempfile.NamedTemporaryFile("w", delete=False) as f:
            f.write("MemTotal:        8037120 kB\nMemFree: 1 kB\n")
        self.addCleanup(os.remove, f.name)
        self.assertEqual(install_native.mem_total_mb(f.name), 7848)
        self.assertIsNone(install_native.mem_total_mb("/nonexistent"))

    def test_installateur_sans_dependance(self):
        """L'amorce tourne sous le python3 du système : rien hors de la
        bibliothèque standard et du dépôt n'est importé à son chargement."""
        code = (
            "import sys; sys.path.insert(0, %r);"
            "import script.erpnext.install_native, script.erpnext.run,"
            " script.erpnext.demo_data;"
            "tiers = [m for m in sys.modules if m.split('.')[0] in"
            " ('yaml', 'requests', 'click', 'colorama', 'frappe')];"
            "print(tiers)" % str(RACINE)
        )
        r = subprocess.run(
            [sys.executable, "-I", "-c", code], capture_output=True, text=True
        )
        self.assertEqual(r.stdout.strip(), "[]", r.stderr)


if __name__ == "__main__":
    unittest.main()
