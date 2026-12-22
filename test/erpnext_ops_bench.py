# © 2026 TechnoLibre (http://www.technolibre.ca)
# License AGPL-3.0 or later (http://www.gnu.org/licenses/agpl)
"""Banc partagé des tests de l'outillage d'exploitation d'ERPNext.

Une instance inventée, « demo », en développement ou en production : son
dossier d'état sous un XDG_DATA_HOME temporaire, son bench (clones à leur
commit épinglé, site, common_site_config.json), son registre et
l'épinglage du dépôt sous une racine temporaire ; les racines de la
production (lib_erpnext.PROD_ROOTS) pointent aussi sous ce dossier.
Systeme simule les commandes : bench, MariaDB, systemctl, systemd-run,
git, sudo et le ping de frappe. Les fichiers locaux (archive, dossiers de
travail, secrets) sont vrais, et le programme qui ôte les secrets de
site_config.json tourne pour de vrai sous le python3 du système.

Aucune valeur n'est réelle : les mots de passe, les noms d'instance, de
site et de base sont inventés pour ces tests.
"""

import contextlib
import io
import json
import os
import shutil
import subprocess
import tarfile
import tempfile
import unittest
from pathlib import Path
from unittest import mock

RACINE = Path(__file__).resolve().parents[1]

PONG = '{"message":"pong"}'
MDP_ADMIN_DB = "RacineInventee3k"
MDP_ADMIN = "AdminInvente8w"
MDP_SITE = "SiteInvente5p"
CLE = "CleInventee9q"
SITE = "demo.localhost"


def epinglage():
    """L'épinglage de la série 16 tel que lib_erpnext.read_pin le rend."""
    from script.erpnext import lib_erpnext

    return lib_erpnext.read_pin(str(RACINE), "16")


def flux_tar(fichiers, liens=None):
    """Un flux tar en mémoire : {nom: texte}, et {nom: cible} en liens."""
    tampon = io.BytesIO()
    with tarfile.open(fileobj=tampon, mode="w") as tar:
        for nom, texte in fichiers.items():
            donnees = texte.encode()
            info = tarfile.TarInfo(nom)
            info.size = len(donnees)
            tar.addfile(info, io.BytesIO(donnees))
        for nom, cible in (liens or {}).items():
            info = tarfile.TarInfo(nom)
            info.type = tarfile.SYMTYPE
            info.linkname = cible
            tar.addfile(info)
    return tampon.getvalue()


def _sans_prefixe(argv):
    """argv sans « sudo [-n] [-u compte] env [-C dossier] [VAR=…] »."""
    reel = list(argv)
    if reel[:1] == ["sudo"]:
        reel = reel[1:]
        if reel[:1] == ["-n"]:
            reel = reel[1:]
        if reel[:1] == ["-u"]:
            reel = reel[2:]
    if reel[:1] == ["env"]:
        reel = reel[1:]
        if reel[:1] == ["-C"]:
            reel = reel[2:]
        while reel and "=" in reel[0] and not reel[0].startswith("/"):
            reel = reel[1:]
    return reel


class Systeme:
    """Commandes simulées.

    Chaque appel est noté {argv, env, stdin} : stdin est le contenu reçu.
    `echecs` : {mot: (code, sortie)}, rendu par le premier appel dont argv
    contient ce mot ; `echecs_uniques` vrai n'en sert chacun qu'une fois.
    `conf_pendant` garde common_site_config.json tel que bench restore le
    voit ; `git_bouge` faux laisse HEAD en place sur git checkout.
    """

    def __init__(self, banc):
        self.banc = banc
        self.appels = []
        self.actif = True
        self.base_existe = True
        # Ce que la sortie d'erreur ajoute à la réponse de mariadb, que
        # System.run joint à la sortie standard (avertissement de sudo).
        self.bruit = ""
        self.planificateur = "1"
        self.sans_file = False
        self.ports_ouverts = True
        self.echecs = {}
        self.echecs_uniques = False
        self.git_status = {}
        self.git_bouge = True
        self.sites_nginx = []
        self.conf_pendant = None
        self.libre = 10 * 1024**3

    def _echec(self, argv):
        for mot, reponse in list(self.echecs.items()):
            if any(mot in a for a in argv):
                if self.echecs_uniques:
                    del self.echecs[mot]
                return reponse
        return None

    # ── erp_common.archive ──

    def run_to_file(self, argv, path, env=None):
        self.appels.append({"argv": list(argv), "env": dict(env or {})})
        reponse = self._echec(argv)
        if reponse:
            return reponse
        reel = _sans_prefixe(argv)
        fini = subprocess.run(reel, capture_output=True)
        with open(path, "wb") as f:
            f.write(fini.stdout)
        return fini.returncode, fini.stderr.decode()

    def run(self, argv, env=None, stdin_path=None):
        appel = {"argv": list(argv), "env": dict(env or {}), "stdin": None}
        if stdin_path:
            with open(stdin_path, "rb") as f:
                appel["stdin"] = f.read()
        self.appels.append(appel)
        reponse = self._echec(argv)
        if reponse:
            return reponse
        reel = _sans_prefixe(argv)
        prog = os.path.basename(reel[0]) if reel else ""
        if "is-active" in argv:
            if "mariadb" in argv or "nginx" in argv:
                return 0, ""
            return (0, "") if self.actif else (3, "")
        if prog == "systemctl":
            # Seules les unités de frappe comptent : arrêter ou démarrer
            # les redis seuls ne change pas l'état des services.
            frappe = any(
                a.endswith(".service") and "redis" not in a for a in argv
            )
            if "stop" in argv and frappe:
                self.actif = False
            if ("start" in argv or "restart" in argv) and frappe:
                self.actif = True
            return 0, ""
        if prog == "systemd-run":
            return 0, ""
        if prog == "file":
            return (127, "file: not found") if self.sans_file else (0, "5")
        if prog == "mariadb":
            sql = reel[-1]
            if "SCHEMATA" in sql:
                reponse = f"erplibre-exists:{int(self.base_existe)}\n"
                return 0, reponse + self.bruit
            if "tabSingles" in sql:
                return 0, self.planificateur + "\n"
            return 0, ""
        if prog == "install":
            return self._install(reel, appel["stdin"])
        if prog in ("rm", "find", "test", "chown"):
            return self._fichiers(reel)
        if prog in ("cat", "stat"):
            fini = subprocess.run(reel, capture_output=True, text=True)
            return fini.returncode, fini.stdout + fini.stderr
        if prog == "git":
            return self._git(reel)
        if prog == "bench":
            return self._bench(reel)
        return 0, ""

    def _install(self, reel, stdin):
        if "-d" in reel:
            os.makedirs(reel[-1], exist_ok=True)
            return 0, ""
        mode = reel[reel.index("-m") + 1] if "-m" in reel else "644"
        with open(reel[-1], "wb") as f:
            f.write(stdin or b"")
        os.chmod(reel[-1], int(mode, 8))
        return 0, ""

    def _fichiers(self, reel):
        if reel[0] == "rm":
            for p in reel[2:]:
                shutil.rmtree(p, ignore_errors=True)
            return 0, ""
        if reel[0] == "test":
            return (0, "") if os.path.isdir(reel[-1]) else (1, "")
        if reel[0] == "find":
            dossier = reel[1]
            for nom in os.listdir(dossier):
                plein = os.path.join(dossier, nom)
                if os.path.isdir(plein):
                    shutil.rmtree(plein)
                else:
                    os.remove(plein)
        return 0, ""

    def _git(self, reel):
        chemin = reel[reel.index("-C") + 1]
        if "status" in reel:
            return 0, self.git_status.get(os.path.basename(chemin), "")
        if "checkout" in reel and self.git_bouge:
            commit = reel[-1]
            with open(os.path.join(chemin, ".git", "HEAD"), "w") as f:
                f.write(commit + "\n")
        return 0, ""

    def _bench(self, reel):
        if "backup" in reel:
            for option, contenu in (
                ("--backup-path-db", b"base-inventee"),
                ("--backup-path-files", flux_tar({"./x/public/files/a": "p"})),
                (
                    "--backup-path-private-files",
                    flux_tar({"./x/private/files/b": "q"}),
                ),
            ):
                with open(reel[reel.index(option) + 1], "wb") as f:
                    f.write(contenu)
            shutil.copy(
                self.banc.site_config,
                reel[reel.index("--backup-path-conf") + 1],
            )
        if "restore" in reel:
            with open(self.banc.common_conf) as f:
                self.conf_pendant = json.load(f)
        return 0, ""

    def call(self, argv):
        return self.run(argv)

    def http_get(self, url):
        return PONG if self.actif else ""

    def port_open(self, port):
        return self.ports_ouverts

    def disk_free(self, path):
        return self.libre

    def nginx_sites(self, port):
        return list(self.sites_nginx)

    # ── Lecture des appels ──

    def argvs(self):
        return [a["argv"] for a in self.appels]

    def reels(self):
        return [_sans_prefixe(a) for a in self.argvs()]

    def premier(self, predicat):
        """Indice du premier appel dont argv vérifie `predicat`, ou None."""
        for i, a in enumerate(self.appels):
            if predicat(a["argv"]):
                return i
        return None

    def appel(self, predicat):
        i = self.premier(predicat)
        return None if i is None else self.appels[i]


def bench_avec(*mots):
    """Prédicat d'un appel de bench dont argv porte chacun des `mots`."""

    def predicat(argv):
        reel = _sans_prefixe(argv)
        return (
            bool(reel)
            and os.path.basename(reel[0]) == "bench"
            and all(m in reel for m in mots)
        )

    return predicat


class Banc(unittest.TestCase):
    """Une instance « demo » inscrite ; `prod` choisit la production,
    `apps` ses applications optionnelles."""

    prod = False
    apps = ()

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.tmp = Path(tmp.name)
        self.racine = self.tmp / "depot"
        (self.racine / "conf").mkdir(parents=True)
        shutil.copy(
            RACINE / "conf" / "supported_version_erpnext.json",
            self.racine / "conf",
        )
        xdg = self.tmp / "xdg"
        env = {"XDG_DATA_HOME": str(xdg), "XDG_RUNTIME_DIR": "/run/user/1"}
        p = mock.patch.dict(os.environ, env)
        p.start()
        self.addCleanup(p.stop)
        from script.erpnext import lib_erpnext

        racines = {
            "code": str(self.tmp / "opt"),
            "data": str(self.tmp / "var"),
        }
        p = mock.patch.dict(lib_erpnext.PROD_ROOTS, racines)
        p.start()
        self.addCleanup(p.stop)
        self.pin = epinglage()
        self.etat = xdg / "ERPLibre" / "erpnext" / "demo"
        self.etat.mkdir(parents=True)
        secrets = self.etat / "secrets.env"
        secrets.write_text(
            f"ADMIN_PASSWORD={MDP_ADMIN}\nDB_ROOT_PASSWORD={MDP_ADMIN_DB}\n"
        )
        secrets.chmod(0o600)
        if self.prod:
            layout = lib_erpnext.prod_layout("demo")
            self.bench = Path(layout["bench"])
            self.maison = Path(layout["data"])
            self.maison.mkdir(parents=True)
            outils = Path(layout["tools"])
        else:
            self.bench = self.etat / "frappe-bench"
            outils = self.etat.parent / ".tools"
        self.bench_bin = (
            outils / f"bench-{self.pin['bench']}" / "bin" / "bench"
        )
        self.bench_bin.parent.mkdir(parents=True)
        self.bench_bin.write_text("#!/bin/sh\n")
        noeud = (
            outils
            / f"nvm-{self.pin['nvm_version']}"
            / "versions"
            / "node"
            / f"v{self.pin['node']}.1.0"
        )
        (noeud / "bin").mkdir(parents=True)
        sites = self.bench / "sites"
        (sites / SITE / "public" / "files").mkdir(parents=True)
        (sites / SITE / "private" / "files").mkdir(parents=True)
        (sites / SITE / "private" / "backups").mkdir(parents=True)
        (sites / SITE / "public" / "files" / "ancien").write_text("x")
        self.site_config = sites / SITE / "site_config.json"
        self.site_config.write_text(
            json.dumps(
                {
                    "db_name": "erpnext_demo",
                    "db_password": MDP_SITE,
                    "db_type": "mariadb",
                    "encryption_key": CLE,
                    "s3": {"secret_access_key": "SecretInvente2b"},
                },
                indent=1,
            )
        )
        self.site_config.chmod(0o600)
        self.common_conf = sites / "common_site_config.json"
        self.common_conf.write_text(
            json.dumps({"default_site": SITE, "webserver_port": 8000})
        )
        self.common_conf.chmod(0o644)
        (sites / "apps.txt").write_text(
            "\n".join(["frappe", "erpnext", *self.apps]) + "\n"
        )
        for app in ("frappe", "erpnext", *self.apps):
            self.poser_head(app, self.commit_epingle(app))
        self.entree = self.fiche()
        self.ecrire_registre({"demo": self.entree})
        self.sys = Systeme(self)

    def commit_epingle(self, app):
        if app in ("frappe", "erpnext"):
            return self.pin[app]["commit"]
        return self.pin["apps"][app]["commit"]

    def poser_head(self, app, commit):
        git = self.bench / "apps" / app / ".git"
        git.mkdir(parents=True, exist_ok=True)
        (git / "HEAD").write_text(commit + "\n")

    def head(self, app):
        return (
            (self.bench / "apps" / app / ".git" / "HEAD").read_text().strip()
        )

    def fiche(self):
        ports = {
            "webserver_port": 8000,
            "socketio_port": 9000,
            "file_watcher_port": 6787,
            "redis_queue": 11000,
            "redis_cache": 13000,
        }
        commun = {
            "runtime": "native",
            "db": "mariadb",
            "db_name": "erpnext_demo",
            "host": "local",
            "url": "http://127.0.0.1:8000",
            "port": 8000,
            "ports": ports,
            "series": "16",
            "version": self.pin["erpnext"]["tag"],
            "frappe_version": self.pin["frappe"]["tag"],
            "apps": ["erpnext", *self.apps],
            "site": SITE,
            "bench": str(self.bench),
            "state_dir": str(self.etat),
            "admin_login": "Administrator",
            "secrets": f"file:{self.etat}/secrets.env",
        }
        if not self.prod:
            return dict(
                commun,
                mode="dev",
                log=str(self.etat / "bench.log"),
                unit="erplibre-erpnext-demo.service",
            )
        from script.erpnext import units

        unites = list(units.prod_unit_names("demo"))
        return dict(
            commun,
            mode="prod",
            web="proxy",
            bind="127.0.0.1",
            user="erpnext_demo",
            unit=unites[0],
            units=unites,
        )

    def ecrire_registre(self, instances):
        registre = self.racine / "private" / "erpnext" / "instances.json"
        registre.parent.mkdir(parents=True, exist_ok=True)
        registre.write_text(json.dumps({"instances": instances}))

    def registre(self):
        registre = self.racine / "private" / "erpnext" / "instances.json"
        return json.loads(registre.read_text())["instances"]

    def sauvegardes(self, nom="demo"):
        return self.racine / "private" / "erpnext" / "backups" / nom

    @staticmethod
    def sortie_de(fonction, *args, **kw):
        tampon = io.StringIO()
        with contextlib.redirect_stdout(tampon):
            code = fonction(*args, **kw)
        return code, tampon.getvalue()
