# © 2026 TechnoLibre (http://www.technolibre.ca)
# License AGPL-3.0 or later (http://www.gnu.org/licenses/agpl)
"""Banc partagé des tests de l'outillage d'exploitation de Tryton.

Une instance inventée, « demo », en développement ou en production : son
dossier d'état sous un XDG_DATA_HOME temporaire, son registre et
l'épinglage du dépôt sous une racine temporaire. Systeme simule les
commandes : PostgreSQL, systemctl, sudo et la page de sao. Les fichiers
locaux (archive, dossier de données, secrets) sont vrais, et sed tourne
pour de vrai : l'expression qui ôte le mot de passe de trytond.conf est
éprouvée telle que GNU sed la lit.

Aucune valeur n'est réelle : les mots de passe, les noms d'instance et de
base sont inventés pour ces tests.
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

PAGE = '<script src="dist/tryton-sao.js"></script>'
MDP_BASE = "BaseInventee7q"
MDP_ADMIN = "AdminInvente4z"
CONF = (
    "[database]\n"
    f"uri = postgresql://tryton_demo:{MDP_BASE}@127.0.0.1:5432/\n"
    "path = {data}\n"
    "language = fr\n"
    "\n"
    "[web]\n"
    "listen = 127.0.0.1:8000\n"
    "root = {sao}\n"
)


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


class Systeme:
    """Commandes simulées.

    Chaque appel est noté {argv, env, stdin, passfile} : stdin est le
    contenu reçu, passfile celui du fichier de TRYTONPASSFILE lu PENDANT
    l'appel, comme trytond-admin le lirait. `echecs` : {mot: (code,
    sortie)}, rendu par le premier appel dont argv contient ce mot.
    """

    def __init__(self):
        self.appels = []
        self.base_existe = True
        # Ce que la sortie d'erreur ajoute à la réponse de psql, que
        # System.run joint à la sortie standard (avertissement de sudo).
        self.bruit = ""
        self.actif = True
        self.echecs = {}
        # Vrai : chaque échec de `echecs` ne sert qu'une fois.
        self.echecs_uniques = False
        self.reponses = {}
        self.sorties = {
            "pg_dump": b"PGDMP-invente",
            "tar": flux_tar({"./tryton_demo/ab/cd/abcd": "piece"}),
        }

    def _echec(self, argv):
        for mot, reponse in self.echecs.items():
            if mot in argv:
                if self.echecs_uniques:
                    del self.echecs[mot]
                return reponse
        return None

    def run_to_file(self, argv, path, env=None):
        self.appels.append({"argv": list(argv), "env": dict(env or {})})
        reponse = self._echec(argv)
        if reponse:
            return reponse
        reel = argv[1:] if argv[0] == "sudo" else argv
        if reel[0] in ("sed", "cat"):
            fini = subprocess.run(reel, capture_output=True)
            with open(path, "wb") as f:
                f.write(fini.stdout)
            return fini.returncode, fini.stderr.decode()
        mot = next((a for a in argv if a in self.sorties), None)
        with open(path, "wb") as f:
            f.write(self.sorties.get(mot, b""))
        return 0, ""

    def run(self, argv, env=None, stdin_path=None):
        appel = {"argv": list(argv), "env": dict(env or {}), "stdin": None}
        if stdin_path:
            with open(stdin_path, "rb") as f:
                appel["stdin"] = f.read()
        passfile = (env or {}).get("TRYTONPASSFILE")
        for a in argv:
            if a.startswith("TRYTONPASSFILE="):
                passfile = a.split("=", 1)[1]
        if passfile and os.path.exists(passfile):
            with open(passfile, encoding="utf-8") as f:
                appel["passfile"] = f.read()
        self.appels.append(appel)
        reponse = self._echec(argv)
        if reponse:
            return reponse
        if "is-active" in argv:
            return (0, "") if self.actif else (3, "")
        if "stop" in argv:
            self.actif = False
        if "start" in argv or "restart" in argv:
            self.actif = True
        if any("pg_database" in a for a in argv):
            reponse = f"erplibre-exists:{int(self.base_existe)}\n"
            return 0, reponse + self.bruit
        for mot, reponse in self.reponses.items():
            if any(mot in a for a in argv):
                return reponse
        return 0, ""

    def call(self, argv):
        return self.run(argv)

    def http_get(self, url):
        return PAGE if self.actif else ""

    def argvs(self):
        return [a["argv"] for a in self.appels]

    def premier(self, predicat):
        """Indice du premier appel dont argv vérifie `predicat`, ou None."""
        for i, a in enumerate(self.appels):
            if predicat(a["argv"]):
                return i
        return None

    def appel(self, predicat):
        i = self.premier(predicat)
        return None if i is None else self.appels[i]


class Banc(unittest.TestCase):
    """Une instance « demo » inscrite ; `prod` choisit la production."""

    prod = False

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.tmp = Path(tmp.name)
        self.racine = self.tmp / "depot"
        (self.racine / "conf").mkdir(parents=True)
        shutil.copy(
            RACINE / "conf" / "supported_version_tryton.json",
            self.racine / "conf",
        )
        xdg = self.tmp / "xdg"
        p = mock.patch.dict(
            os.environ,
            {"XDG_DATA_HOME": str(xdg), "XDG_RUNTIME_DIR": "/run/user/1"},
        )
        p.start()
        self.addCleanup(p.stop)
        self.etat = xdg / "ERPLibre" / "tryton" / "demo"
        self.etat.mkdir(parents=True)
        secrets = self.etat / "secrets.env"
        secrets.write_text(
            f"ADMIN_PASSWORD={MDP_ADMIN}\nDB_PASSWORD={MDP_BASE}\n"
        )
        secrets.chmod(0o600)
        if self.prod:
            self.code = self.tmp / "opt" / "demo"
            self.venv = self.code / "venv"
            self.sao = self.code / "sao"
            self.donnees = self.tmp / "var" / "demo"
            self.config = self.tmp / "etc" / "demo" / "trytond.conf"
        else:
            self.venv = self.etat / "venv"
            self.sao = self.etat / "sao"
            self.donnees = self.etat / "data"
            self.config = self.etat / "trytond.conf"
        (self.venv / "bin").mkdir(parents=True)
        (self.donnees / "tryton_demo" / "aa").mkdir(parents=True)
        (self.donnees / "tryton_demo" / "aa" / "ancien").write_text("x")
        self.config.parent.mkdir(parents=True, exist_ok=True)
        self.config.write_text(CONF.format(data=self.donnees, sao=self.sao))
        self.config.chmod(0o600)
        self.entree = self.fiche()
        self.ecrire_registre({"demo": self.entree})
        self.sys = Systeme()

    def fiche(self):
        commun = {
            "runtime": "native",
            "db": "postgresql",
            "db_name": "tryton_demo",
            "host": "local",
            "url": "http://127.0.0.1:8000",
            "port": 8000,
            "series": "8.0",
            "version": "8.0.15",
            "sao_version": "8.0.14",
            "state_dir": str(self.etat),
            "venv": str(self.venv),
            "config": str(self.config),
            "admin_login": "admin",
            "secrets": f"file:{self.etat}/secrets.env",
        }
        if not self.prod:
            return dict(
                commun,
                mode="dev",
                log=str(self.etat / "trytond.log"),
                unit="erplibre-tryton-demo.service",
            )
        unites = [
            "erplibre-tryton-demo.service",
            "erplibre-tryton-demo-cron.service",
            "erplibre-tryton-demo-worker.service",
        ]
        return dict(
            commun,
            mode="prod",
            web="proxy",
            bind="127.0.0.1",
            data=str(self.donnees),
            user="tryton_demo",
            unit=unites[0],
            units=unites,
        )

    def ecrire_registre(self, instances):
        registre = self.racine / "private" / "tryton" / "instances.json"
        registre.parent.mkdir(parents=True, exist_ok=True)
        registre.write_text(json.dumps({"instances": instances}))

    def registre(self):
        registre = self.racine / "private" / "tryton" / "instances.json"
        return json.loads(registre.read_text())["instances"]

    def sauvegardes(self, nom="demo"):
        return self.racine / "private" / "tryton" / "backups" / nom

    @staticmethod
    def sortie_de(fonction, *args, **kw):
        tampon = io.StringIO()
        with contextlib.redirect_stdout(tampon):
            code = fonction(*args, **kw)
        return code, tampon.getvalue()
