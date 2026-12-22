#!/usr/bin/env python3
# © 2026 TechnoLibre (http://www.technolibre.ca)
# License AGPL-3.0 or later (http://www.gnu.org/licenses/agpl)
"""L'installateur natif de Tryton, sur un système simulé.

Rien n'est installé ni téléchargé : un Runner factice répond aux sondes
(paquets présents, base, venv, Node…), sert les URL à partir d'archives
fabriquées par le test, et enregistre ce qui aurait été lancé. Les
fichiers vont dans des racines jetables (XDG_DATA_HOME, XDG_CONFIG_HOME).

Ce qui se garde :
- un système hors de Debian 13 et Ubuntu 24.04+ amd64 est refusé avant
  toute écriture, comme un registre que git commiterait ;
- aucun secret sur argv, jamais ;
- le fichier de TRYTONPASSFILE tient en une ligne, trytond-admin le reçoit
  sans entrée standard, et il disparaît même quand trytond-admin échoue ;
- chaque archive se vérifie par sa somme, et une somme fausse arrête tout ;
- uv, uv pip et npm reçoivent de quoi approuver le magasin du système ;
- relancer une installation finie ne refait rien ;
- un mot de passe saisi à la relance, ou des versions qui ont changé,
  repassent par trytond-admin : secrets.env et le schéma suivent la base ;
- un épinglage relevé remonte toute la série, modules compris, et relance
  le serveur qui tourne ;
- un port pris par une autre instance est refusé ;
- systemctl --user attend le gestionnaire du compte que linger démarre ;
- le registre des instances est ignoré par git dans ce dépôt.
"""

import contextlib
import hashlib
import io
import json
import os
import subprocess
import sys
import tarfile
import tempfile
import unittest
from pathlib import Path
from unittest import mock

RACINE = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(RACINE))

from script.erp_common import archive as common_archive  # noqa: E402
from script.tryton import install_native, lib_tryton  # noqa: E402

FAITS = {
    "os_id": "debian",
    "version_id": "13",
    "machine": "x86_64",
    "has_systemd": True,
    "user": "dev",
    "uid": 1000,
    "registry_committable": False,
    "port_free": lambda port: True,
}


def tgz(fichiers):
    """Octets d'une archive tar.gz qui porte {chemin: texte}."""
    tampon = io.BytesIO()
    with tarfile.open(fileobj=tampon, mode="w:gz") as tar:
        for chemin, texte in fichiers.items():
            donnees = texte.encode()
            info = tarfile.TarInfo(chemin)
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
        self.pg_actif = True
        self.base_existe = False
        self.python_pose = False
        self.node_pose = False
        self.versions = {}
        self.actives = None
        self.linger = False
        self.admin_echec = False
        self.demo_faite = False
        self.mdp_lu = None
        self.admin_env = None
        self.admin_stdin = "absent"
        self.admin_argvs = []
        self.urls = {}
        self.unite_active = False

    def repondre(self, argv, cwd=None, env=None, stdin=None):
        joint = " ".join(argv)
        if "--user" in argv and "is-active" in argv:
            return (0, "") if self.unite_active else (3, "")
        if argv[0] == "dpkg-query":
            ok = argv[-1] in self.paquets
            return (0, "install ok installed") if ok else (1, "")
        if argv[:2] == ["systemctl", "is-active"]:
            return (0, "") if self.pg_actif else (3, "")
        if argv[0] == "curl":
            dest, url = argv[argv.index("-o") + 1], argv[-1]
            if url not in self.urls:
                return 22, "404"
            Path(dest).write_bytes(self.urls[url])
            return 0, ""
        if "pg_database" in joint:
            return (0, "1") if self.base_existe else (0, "")
        if "ir_module" in joint:
            if self.actives is None:
                return 1, 'relation "ir_module" does not exist'
            return 0, "\n".join(sorted(self.actives))
        if argv[0] == "sudo" and "psql" in argv:
            if "CREATE DATABASE" in (stdin or ""):
                self.base_existe = True
            return 0, ""
        if argv[1:] == ["--version"]:
            return 0, f"uv {self.pin['uv_version']}"
        if argv[1:3] == ["python", "find"]:
            return (0, "/py") if self.python_pose else (2, "")
        if argv[1:3] == ["python", "install"]:
            self.python_pose = True
            return 0, ""
        if argv[1] == "venv":
            bin_ = Path(argv[-1], "bin")
            bin_.mkdir(parents=True, exist_ok=True)
            (bin_ / "python").write_text("")
            (bin_ / "trytond-admin").write_text("")
            return 0, ""
        if argv[1:3] == ["pip", "install"]:
            self.versions = {
                "trytond": self.pin["trytond"],
                "proteus": "8.0.0",
            }
            for m in self.pin["modules"]:
                self.versions[f"trytond-{m.replace('_', '-')}"] = "8.0.1"
            return 0, ""
        if argv[0].endswith("/python") and argv[1] == "-c":
            if argv[2] == install_native.PROBE_VERSIONS:
                return 0, json.dumps(self.versions)
            if "version_info" in argv[2]:
                return 0, "3.14"
            if "trytond.__version__" in argv[2]:
                return 0, self.versions.get("trytond", "")
        if "nvm which" in joint:
            return (0, "/n") if self.node_pose else (3, "N/A")
        if "nvm install" in joint:
            self.node_pose = True
            return 0, ""
        if "npm install" in joint:
            marque = Path(cwd, install_native.SAO_MARKER)
            marque.parent.mkdir(parents=True, exist_ok=True)
            marque.write_text("")
            return 0, ""
        if argv[0].endswith("trytond-admin"):
            self.admin_argvs.append(list(argv))
            self.admin_env = dict(env or {})
            self.admin_stdin = stdin
            self.mdp_lu = Path(env["TRYTONPASSFILE"]).read_text()
            if self.admin_echec:
                return 1, "Traceback: boom"
            if "-u" in argv:
                self.actives = set(self.pin["modules"]) | {"ir", "res"}
            return 0, ""
        if "demo_data.py" in joint:
            fait = "-" if self.demo_faite else "CAD, company, chart"
            self.demo_faite = True
            return 0, f"ERPLIBRE_DEMO {fait}"
        if argv[0] == "loginctl":
            return 0, "yes" if self.linger else "no"
        if argv[:3] == ["sudo", "loginctl", "enable-linger"]:
            self.linger = True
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
        os.environ.pop(lib_tryton.ENV_ADMIN_PASSWORD, None)
        patches = [
            mock.patch.dict(os.environ, env),
            mock.patch.object(install_native, "ROOT", str(self.racine)),
        ]
        pin = lib_tryton.read_pin(str(RACINE))
        uv = tgz({"uv-x86_64-unknown-linux-gnu/uv": "#!/bin/sh\n"})
        nvm = b"nvm() { :; }\n"
        sao = tgz(
            {
                "package/index.html": "<title>Tryton</title>",
                "package/package.json": json.dumps(
                    {"version": pin["sao_version"]}
                ),
            }
        )
        pin.update(uv_sha256=sha(uv), nvm_sha256=sha(nvm), sao_sha256=sha(sao))
        self.pin = pin
        patches.append(
            mock.patch.object(lib_tryton, "read_pin", return_value=pin)
        )
        # Le gestionnaire systemd du compte répond d'emblée ; son attente se
        # teste à part.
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
        self.systeme.urls = {
            pin["uv_url"]: uv,
            pin["nvm_url"]: nvm,
            pin["sao_url"]: sao,
        }
        self.systeme.paquets = set(install_native.APT_PACKAGES)

    def installer(self, *extra, faits=None, dry_run=False):
        runner = FauxRunner(self.systeme, dry_run=dry_run)
        sortie = io.StringIO()
        with contextlib.redirect_stdout(sortie):
            code = install_native.main(
                ["--instance", "demo", "--yes", *extra],
                facts=dict(FAITS, **(faits or {})),
                runner=runner,
            )
        self.texte = "\n".join(runner.sortie) + sortie.getvalue()
        return code, runner

    def etat(self, *parts):
        return Path(self.tmp.name, "data", "ERPLibre", "tryton", *parts)

    def reprise(self):
        """La ligne qui dit une étape reprenable, dans la langue de t() :
        chercher le texte anglais réussirait toujours sous une autre."""
        return install_native.t(
            "Nothing was undone: running again resumes at this step."
        )


class TestRefus(Base):
    def test_systemes_refuses_avant_toute_ecriture(self):
        for faits in (
            {"os_id": "ubuntu", "version_id": "22.04"},
            {"os_id": "fedora", "version_id": "43"},
            {"machine": "aarch64"},
            {"has_systemd": False},
            {"registry_committable": True},
        ):
            with self.subTest(**faits):
                code, runner = self.installer(faits=faits)
                self.assertEqual(code, 1)
                self.assertEqual(runner.lances, [])
                self.assertFalse(self.etat().exists())
                self.assertNotIn(self.reprise(), self.texte)

    def test_instance_existante_sur_un_autre_port(self):
        registre = self.racine / lib_tryton.REGISTRY
        registre.parent.mkdir(parents=True)
        registre.write_text(
            json.dumps({"instances": {"demo": {"port": 8100}}})
        )
        code, runner = self.installer()
        self.assertEqual(code, 1)
        self.assertEqual(runner.lances, [])

    def test_port_d_une_autre_instance(self):
        registre = self.racine / lib_tryton.REGISTRY
        registre.parent.mkdir(parents=True)
        registre.write_text(
            json.dumps({"instances": {"autre": {"port": 8000}}})
        )
        code, runner = self.installer()
        self.assertEqual(code, 1)
        self.assertEqual(runner.lances, [])
        self.assertIn("autre", self.texte)
        self.assertEqual(self.installer("--port", "8001")[0], 0, self.texte)

    def test_port_pris_par_un_autre_serveur(self):
        code, runner = self.installer(faits={"port_free": lambda p: False})
        self.assertEqual(code, 1)
        self.assertEqual(runner.lances, [])
        self.assertIn("8000", self.texte)
        self.assertIn("127.0.0.1", self.texte)

    def test_port_tenu_par_l_unite_de_l_instance(self):
        # Relance d'une installation dont le serveur tourne : le port pris
        # est le sien.
        self.systeme.unite_active = True
        code, _runner = self.installer(faits={"port_free": lambda p: False})
        self.assertEqual(code, 0, self.texte)

    def test_le_refus_git_nomme_le_gitignore_racine(self):
        code, _runner = self.installer(faits={"registry_committable": True})
        self.assertEqual(code, 1)
        dossier = os.path.dirname(lib_tryton.REGISTRY)
        self.assertIn(f"/{dossier}/", self.texte)
        self.assertNotIn("private/.gitignore", self.texte)
        lignes = (RACINE / ".gitignore").read_text().splitlines()
        self.assertIn(f"/{dossier}/", lignes)

    def test_saisies_invalides(self):
        for argv in (
            ["--instance", "Demo"],
            ["--instance", "demo", "--port", "80"],
            ["--instance", "demo", "--admin-email=-x@y.z"],
            ["--instance", "demo", "--admin-email", "sans-arobase"],
        ):
            with self.subTest(argv=argv):
                with contextlib.redirect_stdout(io.StringIO()):
                    self.assertEqual(install_native.main(argv, facts=FAITS), 2)

    def test_mot_de_passe_saisi_sur_deux_lignes(self):
        with mock.patch.dict(
            os.environ, {lib_tryton.ENV_ADMIN_PASSWORD: "a\nb"}
        ):
            code, runner = self.installer()
        self.assertEqual(code, 2)
        self.assertEqual(runner.lances, [])


class TestInstallation(Base):
    def test_installation_complete(self):
        code, runner = self.installer()
        self.assertEqual(code, 0, self.texte)
        secrets = (self.etat("demo") / "secrets.env").read_text()
        valeurs = dict(l.split("=", 1) for l in secrets.splitlines())
        for argv, stdin, _env in runner.lances:
            for secret in valeurs.values():
                self.assertNotIn(secret, " ".join(argv))
        # trytond-admin : une ligne, sans entrée standard, fichier effacé.
        self.assertEqual(self.systeme.mdp_lu, valeurs["ADMIN_PASSWORD"] + "\n")
        self.assertEqual(self.systeme.admin_stdin, "")
        self.assertFalse((self.etat("demo") / "admin.pass").exists())
        # Les droits des fichiers qui portent un secret.
        for nom in ("secrets.env", "trytond.conf"):
            mode = (self.etat("demo") / nom).stat().st_mode & 0o777
            self.assertEqual(mode, 0o600, nom)
        conf = (self.etat("demo") / "trytond.conf").read_text()
        self.assertIn(valeurs["DB_PASSWORD"], conf)
        self.assertIn("listen = 127.0.0.1:8000", conf)
        # uv extrait, sao déballé, unité écrite, registre tenu.
        uv = self.etat(".tools", f"uv-{self.pin['uv_version']}", "uv")
        self.assertTrue(os.access(uv, os.X_OK))
        self.assertTrue((self.etat("demo") / "sao" / "index.html").exists())
        unite = Path(
            self.tmp.name,
            "config",
            "systemd",
            "user",
            "erplibre-tryton-demo.service",
        )
        self.assertIn("bin/trytond -c", unite.read_text())
        registre = json.loads((self.racine / lib_tryton.REGISTRY).read_text())
        fiche = registre["instances"]["demo"]
        self.assertEqual(fiche["port"], 8000)
        self.assertEqual(fiche["version"], self.pin["trytond"])
        self.assertTrue(self.systeme.linger)

    def test_relance_ne_refait_rien(self):
        self.assertEqual(self.installer()[0], 0)
        code, runner = self.installer()
        self.assertEqual(code, 0, self.texte)
        lances = [" ".join(a) for a, _i, _e in runner.lances]
        for interdit in (
            "curl",
            "uv python install",
            " venv ",
            "pip install",
            "nvm install",
            "npm install",
            "trytond-admin",
            "enable-linger",
            "try-restart",
        ):
            self.assertFalse(
                any(interdit in a for a in lances), (interdit, lances)
            )
        demo = next(x for x in runner.sortie if x.startswith("[13/16]"))
        self.assertTrue(demo.endswith(install_native.t("already done")))

    def test_meme_secrets_a_la_relance(self):
        self.systeme.admin_echec = True
        self.assertEqual(self.installer()[0], 1)
        premier = self.systeme.mdp_lu
        self.assertFalse((self.etat("demo") / "admin.pass").exists())
        self.systeme.admin_echec = False
        self.assertEqual(self.installer()[0], 0)
        self.assertEqual(self.systeme.mdp_lu, premier)

    def test_mot_de_passe_saisi(self):
        with mock.patch.dict(
            os.environ, {lib_tryton.ENV_ADMIN_PASSWORD: "Choisi42"}
        ):
            self.assertEqual(self.installer()[0], 0)
        self.assertEqual(self.systeme.mdp_lu, "Choisi42\n")

    def test_mot_de_passe_saisi_a_la_relance(self):
        self.assertEqual(self.installer()[0], 0)
        self.systeme.admin_argvs = []
        with mock.patch.dict(
            os.environ, {lib_tryton.ENV_ADMIN_PASSWORD: "Nouveau42"}
        ):
            self.assertEqual(self.installer()[0], 0, self.texte)
        (argv,) = self.systeme.admin_argvs
        self.assertNotIn("-u", argv)
        self.assertNotIn("--email", argv)
        self.assertIn("-p", argv)
        self.assertEqual(self.systeme.mdp_lu, "Nouveau42\n")
        secrets = (self.etat("demo") / "secrets.env").read_text()
        self.assertIn("ADMIN_PASSWORD=Nouveau42\n", secrets)
        # Posé une fois, il ne se repose plus.
        self.systeme.admin_argvs = []
        self.assertEqual(self.installer()[0], 0)
        self.assertEqual(self.systeme.admin_argvs, [])

    def test_mot_de_passe_repose_apres_echec(self):
        self.assertEqual(self.installer()[0], 0)
        self.systeme.admin_echec = True
        with mock.patch.dict(
            os.environ, {lib_tryton.ENV_ADMIN_PASSWORD: "Nouveau42"}
        ):
            self.assertEqual(self.installer()[0], 1)
        # secrets.env porte déjà le nouveau : la relance sans saisie le
        # pose encore, faute de témoin.
        self.systeme.admin_echec = False
        self.systeme.admin_argvs = []
        self.assertEqual(self.installer()[0], 0, self.texte)
        self.assertEqual(len(self.systeme.admin_argvs), 1)
        self.assertEqual(self.systeme.mdp_lu, "Nouveau42\n")

    def test_versions_changees_mettent_la_base_a_jour(self):
        self.assertEqual(self.installer()[0], 0)
        self.systeme.versions["trytond-sale"] = "8.0.9"
        self.systeme.admin_argvs = []
        code, runner = self.installer()
        self.assertEqual(code, 0, self.texte)
        (argv,) = self.systeme.admin_argvs
        self.assertIn("-u", argv)
        self.assertIn("--all", argv)
        self.assertNotIn("--email", argv)
        init = next(x for x in runner.sortie if x.startswith("[12/16]"))
        self.assertTrue(init.endswith(install_native.t("database updated")))
        self.systeme.admin_argvs = []
        self.assertEqual(self.installer()[0], 0)
        self.assertEqual(self.systeme.admin_argvs, [])

    def test_epinglage_releve_remonte_la_serie(self):
        self.assertEqual(self.installer()[0], 0)
        self.pin["trytond"] = "8.0.98"
        self.systeme.admin_argvs = []
        code, runner = self.installer()
        self.assertEqual(code, 0, self.texte)
        lances = [a for a, _i, _e in runner.lances]
        (pip,) = [a for a in lances if a[1:3] == ["pip", "install"]]
        remontes = {
            pip[i + 1] for i, x in enumerate(pip) if x == "--upgrade-package"
        }
        self.assertEqual(remontes, set(install_native.distributions(self.pin)))
        self.assertIn("trytond[postgresql]==8.0.98", pip)
        (admin,) = self.systeme.admin_argvs
        self.assertIn("-u", admin)
        # Le serveur repart après la mise à jour de la base, pas avant.
        unite = "erplibre-tryton-demo.service"
        relance = ["systemctl", "--user", "try-restart", unite]
        self.assertIn(relance, lances)
        self.assertGreater(
            lances.index(relance),
            lances.index(["systemctl", "--user", "enable", unite]),
        )
        self.assertGreater(
            lances.index(relance),
            next(i for i, a in enumerate(lances) if "trytond-admin" in a[0]),
        )

    def test_gestionnaire_du_compte_absent(self):
        with mock.patch.object(
            install_native, "wait_user_manager", return_value=False
        ):
            code, runner = self.installer()
        self.assertEqual(code, 1)
        self.assertFalse(
            any(
                a[:2] == ["systemctl", "--user"] for a, _i, _e in runner.lances
            )
        )

    def test_somme_fausse(self):
        self.systeme.urls[self.pin["sao_url"]] = b"autre chose"
        code, _runner = self.installer()
        self.assertEqual(code, 1)
        self.assertIn(self.pin["sao_sha256"], self.texte)
        self.assertFalse(
            any(self.etat(".tools", "downloads").glob("tryton-sao-*"))
        )

    def test_environnement_des_outils(self):
        _code, runner = self.installer()
        for argv, _i, env in runner.lances:
            joint = " ".join(argv)
            if "uv" in os.path.basename(argv[0]) or "npm" in joint:
                self.assertEqual(env.get("UV_SYSTEM_CERTS"), "1", joint)
                self.assertEqual(env.get("NPM_CONFIG_AUDIT"), "false")
                self.assertTrue(env["NVM_DIR"].endswith("nvm-v0.41.0"))
        pip = [
            a for a, _i, _e in runner.lances if a[1:3] == ["pip", "install"]
        ]
        self.assertIn("--only-binary", pip[0])
        self.assertIn(f"trytond[postgresql]=={self.pin['trytond']}", pip[0])

    def test_sans_demo(self):
        _code, runner = self.installer("--no-demo")
        self.assertFalse(
            any("demo_data.py" in " ".join(a) for a, _i, _e in runner.lances)
        )

    def test_paquets_manquants(self):
        self.systeme.paquets = {"curl"}
        _code, runner = self.installer()
        apt = [a for a, _i, _e in runner.lances if "apt-get" in a]
        self.assertEqual(apt[0], ["sudo", "apt-get", "update"])
        self.assertNotIn("curl", apt[1])
        self.assertIn("postgresql", apt[1])
        # Node 26 se lie à libatomic.so.1, absent d'une image minimale.
        self.assertIn("libatomic1", apt[1])

    def test_essai_a_blanc_ecrit_rien(self):
        code, runner = self.installer(dry_run=True)
        self.assertEqual(code, 0, self.texte)
        self.assertFalse(self.etat().exists())
        self.assertFalse((self.racine / "private").exists())


class TestArchives(unittest.TestCase):
    def test_sao_qui_sort_du_dossier_est_refuse(self):
        with tempfile.TemporaryDirectory() as d:
            archive = Path(d, "s.tgz")
            archive.write_bytes(tgz({"../evade": "x"}))
            ctx = mock.Mock(sao=os.path.join(d, "sao"))
            runner = mock.Mock(dry_run=False)
            with self.assertRaises(install_native.StepError):
                install_native._unpack_sao(ctx, runner, str(archive))
            self.assertFalse(Path(d, "evade").exists())


class TestCommandes(unittest.TestCase):
    def test_scripts_bash_valides(self):
        for script in (
            install_native.NVM_INSTALL,
            install_native.NVM_WHICH,
            install_native.NPM_INSTALL,
        ):
            r = subprocess.run(["bash", "-n", "-c", script])
            self.assertEqual(r.returncode, 0, script)

    def test_sonde_des_versions(self):
        r = subprocess.run(
            [
                sys.executable,
                "-c",
                install_native.PROBE_VERSIONS,
                "pip",
                "paquet-qui-n-existe-pas",
            ],
            capture_output=True,
            text=True,
        )
        data = json.loads(r.stdout)
        self.assertNotIn("paquet-qui-n-existe-pas", data)

    def test_admin_argv(self):
        ctx = mock.Mock(
            venv="/v",
            config="/c",
            db_name="tryton_demo",
            pin={"modules": ["party", "sale"]},
            args=mock.Mock(admin_email="a@example.com", lang="fr"),
        )
        argv = install_native.admin_argv(ctx)
        for attendu in ("--activate-dependencies", "-p", "--email"):
            self.assertIn(attendu, argv)
        # « --all » suit la liste de -u, qui le remplacerait sinon.
        debut = argv.index("-u")
        self.assertEqual(
            argv[debut + 1 : debut + 4], ["party", "sale", "--all"]
        )
        self.assertEqual(
            install_native.admin_argv(ctx, update=False, new_db=False),
            ["/v/bin/trytond-admin", "-c", "/c", "-d", "tryton_demo", "-p"],
        )
        self.assertNotIn(
            "--email", install_native.admin_argv(ctx, new_db=False)
        )

    def test_attente_du_gestionnaire(self):
        attentes = []
        presentes = set()

        def existe(chemin):
            return chemin in presentes

        def dormir(secondes):
            attentes.append(secondes)
            if len(attentes) == 3:
                presentes.add("/run/user/1000/systemd/private")

        with mock.patch.dict(os.environ, {"XDG_RUNTIME_DIR": ""}):
            self.assertTrue(
                install_native.wait_user_manager(
                    1000, tries=10, exists=existe, sleep=dormir
                )
            )
            self.assertEqual(len(attentes), 3)
            attentes.clear()
            presentes.clear()
            self.assertFalse(
                install_native.wait_user_manager(
                    1001, tries=4, exists=existe, sleep=dormir
                )
            )
            self.assertEqual(len(attentes), 3)

    def test_registre_ignore_par_git(self):
        """Le .gitignore de la racine suit le dépôt et le clone de l'invité :
        sans sa règle, step_preflight refuse toute installation."""
        registre = os.path.join(str(RACINE), lib_tryton.REGISTRY)
        self.assertFalse(common_archive.committable(registre))

    def test_installateur_sans_dependance(self):
        """L'amorce tourne sous le python3 du système : rien hors de la
        bibliothèque standard et du dépôt n'est importé à son chargement."""
        code = (
            "import sys; sys.path.insert(0, %r);"
            "import script.tryton.install_native, script.tryton.run,"
            " script.tryton.pin;"
            "tiers = [m for m in sys.modules if m.split('.')[0] in"
            " ('yaml', 'requests', 'click', 'colorama', 'proteus')];"
            "print(tiers)" % str(RACINE)
        )
        r = subprocess.run(
            [sys.executable, "-I", "-c", code], capture_output=True, text=True
        )
        self.assertEqual(r.stdout.strip(), "[]", r.stderr)


if __name__ == "__main__":
    unittest.main()
