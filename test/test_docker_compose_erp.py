#!/usr/bin/env python3
# © 2026 TechnoLibre (http://www.technolibre.ca)
# License AGPL-3.0 or later (http://www.gnu.org/licenses/agpl)
"""Les compose de Tryton 8.0 et d'ERPNext v16, lus sans rien lancer.

Ce qui se garde :
- chaque image est épinglée par empreinte, dépôt:étiquette@sha256:… ;
- l'étiquette suit l'épinglage natif : série de Tryton, étiquette
  d'erpnext au plus celle de conf/supported_version_erpnext.json, MariaDB
  de la même série, modules de Tryton les mêmes ;
- tout port publié n'écoute que sur 127.0.0.1 par défaut ;
- aucun mot de passe en clair : les secrets viennent de variables du .env,
  copiés en fichiers sous /run/secrets, et aucune variable de la
  configuration d'un conteneur ne porte de mot de passe ;
- l'adresse d'admin de Tryton est vide par défaut : l'image refuse une
  adresse dont le domaine ne reçoit pas de courrier ;
- les services longs redémarrent, les services d'un coup jamais, et les
  bases, redis et serveurs web ont une sonde ;
- les .env sont ignorés par git, leurs modèles suivis et sans valeur de
  mot de passe.
« docker compose config », quand docker est là, relit chaque fichier
comme le moteur le ferait, sans rien démarrer.
"""

import json
import re
import shutil
import signal
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path

import yaml

RACINE = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(RACINE))

from script.docker import compose_env  # noqa: E402

TRYTON = RACINE / "docker" / "docker-compose_tryton_8.0.yml"
ERPNEXT = RACINE / "docker" / "docker-compose_erpnext_16.yml"
PINNED = re.compile(
    r"^docker\.io/[a-z0-9._/-]+:[A-Za-z0-9._-]+@sha256:[0-9a-f]{64}$"
)
ONE_SHOT = {"init", "configurator", "create-site"}

# Le marqueur que create-site pose dans le dossier d'un site fini.
MARQUE = ".erplibre-site-created"

# Valeurs inventées, pour « docker compose config » seulement.
FAUX_ENV = (
    "TRYTON_DB_PASSWORD=motdepasse-invente-1\n"
    "TRYTON_ADMIN_PASSWORD=motdepasse-invente-2\n"
    "ERPNEXT_DB_ROOT_PASSWORD=motdepasse-invente-3\n"
    "ERPNEXT_ADMIN_PASSWORD=motdepasse-invente-4\n"
)


def charger(path):
    with open(path, encoding="utf-8") as f:
        return yaml.safe_load(f)


def conf(name):
    with open(RACINE / "conf" / name, encoding="utf-8") as f:
        return json.load(f)


def version(tag):
    return tuple(int(x) for x in tag.lstrip("v").split("."))


def docker_compose():
    """Vrai si « docker compose » répond ; rien ne touche au démon."""
    if not shutil.which("docker"):
        return False
    try:
        r = subprocess.run(
            ["docker", "compose", "version"],
            capture_output=True,
            timeout=20,
        )
    except (OSError, subprocess.TimeoutExpired):
        return False
    return r.returncode == 0


class Commun:
    """Ce que les deux compose tiennent ; PATH et SECRETS par sous-classe."""

    PATH = None
    SECRETS = ()
    SERVICES = set()
    HEALTHY = set()

    @classmethod
    def setUpClass(cls):
        cls.doc = charger(cls.PATH)
        cls.text = cls.PATH.read_text(encoding="utf-8")
        cls.services = cls.doc["services"]

    def test_services(self):
        self.assertEqual(set(self.services), self.SERVICES)

    def test_nom_de_projet(self):
        # Les deux fichiers vivent dans docker/ : sans « name », ils
        # partageraient le projet « docker », volumes compris.
        self.assertTrue(self.doc["name"].startswith("erplibre_"))

    def test_images_epinglees_par_empreinte(self):
        for name, svc in self.services.items():
            with self.subTest(service=name):
                self.assertRegex(svc["image"], PINNED)

    def test_ports_sur_localhost_par_defaut(self):
        publies = 0
        for name, svc in self.services.items():
            for port in svc.get("ports", ()):
                publies += 1
                with self.subTest(service=name, port=port):
                    self.assertRegex(
                        port, r"^\$\{[A-Z_]+_BIND:-127\.0\.0\.1\}:"
                    )
        self.assertEqual(publies, 1)

    def test_secrets_depuis_le_env(self):
        secrets = self.doc["secrets"]
        self.assertEqual(set(secrets), set(self.SECRETS))
        for name, spec in secrets.items():
            with self.subTest(secret=name):
                self.assertEqual(set(spec), {"environment"})
                self.assertEqual(spec["environment"], name.upper())

    def test_aucune_variable_ne_porte_de_mot_de_passe(self):
        for name, svc in self.services.items():
            for key, value in (svc.get("environment") or {}).items():
                if "PASSWORD" not in key or key == "TRYTONPASSFILE":
                    continue
                with self.subTest(service=name, variable=key):
                    self.assertTrue(key.endswith("_FILE"))
                    self.assertTrue(str(value).startswith("/run/secrets/"))

    def test_aucun_mot_de_passe_en_clair(self):
        for motif in (
            r"password=admin",
            r"PASSWORD:\s*\S",
            r"mysecretpassword",
            r"--db-root-password",
            r"--admin-password",
        ):
            with self.subTest(motif=motif):
                for line in self.text.splitlines():
                    if "_FILE:" in line:
                        continue
                    self.assertNotRegex(line, motif)

    def test_redemarrage(self):
        for name, svc in self.services.items():
            with self.subTest(service=name):
                if name in ONE_SHOT:
                    self.assertIn(svc["restart"], ("no", "on-failure:5"))
                else:
                    self.assertEqual(svc["restart"], "unless-stopped")

    def test_sondes(self):
        for name in self.HEALTHY:
            with self.subTest(service=name):
                self.assertIn("test", self.services[name]["healthcheck"])

    def test_chaque_secret_monte_est_declare(self):
        for name, svc in self.services.items():
            for secret in svc.get("secrets", ()):
                with self.subTest(service=name, secret=secret):
                    self.assertIn(secret, self.doc["secrets"])

    @unittest.skipUnless(docker_compose(), "docker compose absent")
    def test_docker_compose_config(self):
        with tempfile.TemporaryDirectory() as tmp:
            env = Path(tmp) / "faux.env"
            env.write_text(FAUX_ENV, encoding="utf-8")
            r = subprocess.run(
                [
                    "docker",
                    "compose",
                    "--env-file",
                    str(env),
                    "-f",
                    str(self.PATH),
                    "config",
                    "--format",
                    "json",
                ],
                capture_output=True,
                text=True,
                timeout=60,
            )
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertNotIn("motdepasse-invente", r.stdout)
        normal = json.loads(r.stdout)
        for name, svc in normal["services"].items():
            for port in svc.get("ports", ()):
                with self.subTest(service=name):
                    self.assertEqual(port["host_ip"], "127.0.0.1")


class TestTryton(Commun, unittest.TestCase):
    PATH = TRYTON
    SECRETS = ("tryton_db_password", "tryton_admin_password")
    SERVICES = {"postgres", "init", "server", "cron"}
    HEALTHY = {"postgres", "server"}

    def test_serie_de_l_epinglage(self):
        pin = conf("supported_version_tryton.json")
        tag = self.services["server"]["image"].split("@")[0].rsplit(":", 1)[1]
        self.assertEqual(tag, pin["default"])

    def test_modules_de_l_epinglage(self):
        pin = conf("supported_version_tryton.json")
        modules = pin["series"][pin["default"]]["modules"]
        defaut = self.services["init"]["environment"]["TRYTON_MODULES"]
        m = re.fullmatch(r"\$\{TRYTON_MODULES:-(.*)\}", defaut)
        self.assertEqual(m.group(1).split(), modules)

    def test_init_avant_le_serveur(self):
        for name in ("server", "cron"):
            with self.subTest(service=name):
                dep = self.services[name]["depends_on"]["init"]
                self.assertEqual(
                    dep["condition"], "service_completed_successfully"
                )
        commande = self.services["init"]["command"][-1]
        for option in ("--all", "--activate-dependencies", "-p"):
            self.assertIn(option, commande.split())
        env = self.services["init"]["environment"]
        self.assertEqual(
            env["TRYTONPASSFILE"], "/run/secrets/tryton_admin_password"
        )

    def test_adresse_d_admin_vide_par_defaut(self):
        defaut = self.services["init"]["environment"]["TRYTON_ADMIN_EMAIL"]
        self.assertEqual(defaut, "${TRYTON_ADMIN_EMAIL:-}")
        modele = (RACINE / "docker" / "tryton.env.example").read_text(
            encoding="utf-8"
        )
        self.assertRegex(modele, r"(?m)^TRYTON_ADMIN_EMAIL=$")
        # Domaines réservés : MX nul ou refus d'email_validator.
        reserve = re.compile(
            r"@(?:[\w.-]+\.)?(?:example\.(?:com|net|org)|localhost"
            r"|[\w-]+\.(?:test|invalid|local))\b",
            re.I,
        )
        for nom, texte in (("compose", self.text), ("modele", modele)):
            with self.subTest(fichier=nom):
                self.assertNotRegex(texte, reserve)

    def lancer_init(self, adresse, secret="mdp-invente"):
        """(code, argv, entrée standard) de la commande d'init, jouée par
        bash avec un trytond-admin factice et le secret dans un dossier
        temporaire. Le PATH système passe après une doublure de sudo qui
        refuse."""
        script = self.services["init"]["command"][-1].replace("$$", "$")
        with tempfile.TemporaryDirectory() as tmp:
            tmp = Path(tmp)
            (tmp / "tryton_admin_password").write_text(secret)
            faux = tmp / "trytond-admin"
            faux.write_text(
                "#!/bin/bash\n"
                'printf "%s\\n" "$@" > "$SORTIE.argv"\n'
                'cat > "$SORTIE.stdin"\n'
            )
            faux.chmod(0o755)
            sudo = tmp / "sudo"
            sudo.write_text("#!/bin/sh\nexit 1\n")
            sudo.chmod(0o755)
            env = {
                "PATH": f"{tmp}:/usr/bin:/bin",
                "SORTIE": str(tmp / "sortie"),
                "TRYTON_DB_NAME": "base_inventee",
                "TRYTON_MODULES": "party company",
                "TRYTON_LANG": "fr",
                "TRYTON_ADMIN_EMAIL": adresse,
            }
            script = script.replace("/run/secrets/", f"{tmp}/")
            r = subprocess.run(
                ["bash", "-ec", script],
                env=env,
                capture_output=True,
                text=True,
                timeout=20,
                stdin=subprocess.DEVNULL,
            )
            if r.returncode:
                return r.returncode, None, None
            argv = (tmp / "sortie.argv").read_text().splitlines()
            stdin = (tmp / "sortie.stdin").read_text()
        return r.returncode, argv, stdin

    @unittest.skipUnless(shutil.which("bash"), "bash absent")
    def test_init_sans_adresse_repond_aucune(self):
        code, argv, stdin = self.lancer_init("")
        self.assertEqual(code, 0)
        self.assertNotIn("--email", argv)
        self.assertEqual(argv[-1], "-p")
        self.assertEqual(
            argv[argv.index("-u") + 1 : argv.index("--all")],
            ["party", "company"],
        )
        self.assertEqual(stdin, "\n")

    @unittest.skipUnless(shutil.which("bash"), "bash absent")
    def test_init_avec_adresse(self):
        code, argv, _stdin = self.lancer_init("admin@courriel-invente.ca")
        self.assertEqual(code, 0)
        i = argv.index("--email")
        self.assertEqual(argv[i + 1], "admin@courriel-invente.ca")

    @unittest.skipUnless(shutil.which("bash"), "bash absent")
    def test_init_refuse_un_secret_d_admin_vide(self):
        code, _argv, _stdin = self.lancer_init("", secret="")
        self.assertEqual(code, 1)

    def test_postgres_par_fichier(self):
        env = self.services["postgres"]["environment"]
        self.assertEqual(
            env["POSTGRES_PASSWORD_FILE"], "/run/secrets/tryton_db_password"
        )


class TestErpnext(Commun, unittest.TestCase):
    PATH = ERPNEXT
    SECRETS = ("erpnext_db_root_password", "erpnext_admin_password")
    SERVICES = {
        "configurator",
        "create-site",
        "backend",
        "frontend",
        "websocket",
        "queue-short",
        "queue-long",
        "scheduler",
        "db",
        "redis-cache",
        "redis-queue",
    }
    HEALTHY = {"db", "redis-cache", "redis-queue", "backend", "frontend"}

    def tag(self, service):
        return self.services[service]["image"].split("@")[0].rsplit(":", 1)[1]

    def test_etiquette_erpnext_de_la_serie(self):
        pin = conf("supported_version_erpnext.json")
        serie = pin["series"][pin["default"]]
        tag = self.tag("backend")
        self.assertEqual(version(tag)[0], int(pin["default"]))
        self.assertLessEqual(version(tag), version(serie["erpnext"]["tag"]))

    def test_une_seule_image_erpnext(self):
        images = {
            svc["image"]
            for svc in self.services.values()
            if "/frappe/erpnext:" in svc["image"]
        }
        self.assertEqual(len(images), 1)

    def test_mariadb_de_la_serie(self):
        pin = conf("supported_version_erpnext.json")
        self.assertEqual(
            self.tag("db"), pin["series"][pin["default"]]["mariadb"]
        )

    def test_mariadb_par_fichier(self):
        env = self.services["db"]["environment"]
        self.assertEqual(
            env["MARIADB_ROOT_PASSWORD_FILE"],
            "/run/secrets/erpnext_db_root_password",
        )

    def test_create_site_lit_les_secrets_hors_argv(self):
        script = self.services["create-site"]["command"][0]
        self.assertIn(
            "--rawfile root /run/secrets/erpnext_db_root_password", script
        )
        self.assertIn("trap clean EXIT", script)
        self.assertIn("trap stop TERM INT", script)
        self.assertIn("bench new-site", script)

    def preparer_site(self, tmp, config, bench_attend=False):
        """(script, env) de create-site, joué par bash dans `tmp` avec des
        doublures de wait-for-it, jq, bench et d'un sudo qui refuse, les
        secrets sous `tmp` et `config` comme common_site_config.json. La
        doublure de bench copie la configuration qu'elle voit dans
        `vu.json`, crée le dossier du site, puis, si `bench_attend`, touche
        `lance` et dort ; à « --site <site> list-apps », elle rend le
        contenu de `apps.lst`, ou échoue sans lui."""
        (tmp / "sites").mkdir()
        conf_site = tmp / "sites" / "common_site_config.json"
        conf_site.write_text(json.dumps(config))
        conf_site.chmod(0o644)
        for nom, valeur in (
            ("erpnext_db_root_password", "racine-inventee"),
            ("erpnext_admin_password", "admin-invente"),
        ):
            (tmp / nom).write_text(valeur)
        bin_ = tmp / "bin"
        bin_.mkdir()
        doublures = {
            "wait-for-it": "#!/bin/sh\nexit 0\n",
            "sudo": "#!/bin/sh\nexit 1\n",
            "jq": (
                f"#!{sys.executable}\n"
                "import json, sys\n"
                "a = sys.argv[1:]\n"
                "d = json.load(open(a[-1]))\n"
                "cles = ('root_login', 'root_password', 'admin_password')\n"
                "if a[0] == '-e':\n"
                "    sys.exit(0 if any(c in d for c in cles) else 1)\n"
                "if a[0].startswith('del('):\n"
                "    for c in cles:\n"
                "        d.pop(c, None)\n"
                "else:\n"
                "    lu = {a[i + 1]: open(a[i + 2]).read()\n"
                "          for i, x in enumerate(a) if x == '--rawfile'}\n"
                "    d.update(root_login='root', root_password=lu['root'],\n"
                "             admin_password=lu['admin'])\n"
                "print(json.dumps(d))\n"
            ),
            "bench": (
                "#!/bin/bash\n"
                'if [ "$3" = list-apps ]; then exec cat apps.lst; fi\n'
                "cp sites/common_site_config.json vu.json\n"
                'mkdir "sites/${@: -1}"\n'
                + ("touch lance\nexec sleep 30\n" if bench_attend else "")
            ),
        }
        for nom, texte in doublures.items():
            (bin_ / nom).write_text(texte)
            (bin_ / nom).chmod(0o755)
        script = self.services["create-site"]["command"][0]
        script = script.replace("$$", "$").replace("/run/secrets/", f"{tmp}/")
        env = {"PATH": f"{bin_}:/usr/bin:/bin", "SITE_NAME": "site-invente"}
        return script, env

    def config_apres(self, tmp):
        conf_site = tmp / "sites" / "common_site_config.json"
        return (
            json.loads(conf_site.read_text()),
            conf_site.stat().st_mode & 0o777,
        )

    @unittest.skipUnless(shutil.which("bash"), "bash absent")
    def test_create_site_retire_les_secrets_apres_bench(self):
        with tempfile.TemporaryDirectory() as tmp:
            tmp = Path(tmp)
            script, env = self.preparer_site(tmp, {"db_host": "db"})
            r = subprocess.run(
                ["bash", "-ec", script],
                cwd=tmp,
                env=env,
                capture_output=True,
                text=True,
                timeout=20,
            )
            self.assertEqual(r.returncode, 0, r.stderr)
            vu = json.loads((tmp / "vu.json").read_text())
            self.assertEqual(vu["root_password"], "racine-inventee")
            self.assertEqual(vu["admin_password"], "admin-invente")
            config, mode = self.config_apres(tmp)
            fini = (tmp / "sites" / "site-invente" / MARQUE).exists()
        self.assertEqual(config, {"db_host": "db"})
        self.assertEqual(mode, 0o644)
        self.assertTrue(fini)

    def lancer_site(self, tmp, config, site=None, apps=None):
        """create-site joué dans `tmp`, avec un dossier du site déjà là
        quand `site` donne ses fichiers ({nom: texte}), et `apps` comme
        réponse de bench list-apps."""
        script, env = self.preparer_site(tmp, config)
        if site is not None:
            dossier = tmp / "sites" / "site-invente"
            dossier.mkdir()
            for nom, texte in site.items():
                (dossier / nom).write_text(texte)
        if apps is not None:
            (tmp / "apps.lst").write_text(apps)
        return subprocess.run(
            ["bash", "-ec", script],
            cwd=tmp,
            env=env,
            capture_output=True,
            text=True,
            timeout=20,
        )

    @unittest.skipUnless(shutil.which("bash"), "bash absent")
    def test_create_site_refuse_un_site_a_moitie_cree(self):
        # Un dossier sans marqueur ni site_config.json : la création a été
        # interrompue, rien ne doit démarrer dessus.
        with tempfile.TemporaryDirectory() as tmp:
            tmp = Path(tmp)
            r = self.lancer_site(tmp, {"db_host": "db"}, site={})
            cree = (tmp / "vu.json").exists()
        self.assertEqual(r.returncode, 1, r.stdout)
        self.assertIn("half-made site", r.stderr)
        self.assertIn("sites/site-invente", r.stderr)
        self.assertNotIn("already exists", r.stdout)
        self.assertFalse(cree)

    @unittest.skipUnless(shutil.which("bash"), "bash absent")
    def test_create_site_refuse_un_site_sans_erpnext(self):
        with tempfile.TemporaryDirectory() as tmp:
            tmp = Path(tmp)
            r = self.lancer_site(
                tmp,
                {"db_host": "db"},
                site={"site_config.json": "{}"},
                apps="frappe 16.0.0 version-16\n",
            )
            marque = (tmp / "sites" / "site-invente" / MARQUE).exists()
        self.assertEqual(r.returncode, 1, r.stdout)
        self.assertIn("half-made site", r.stderr)
        self.assertFalse(marque)

    @unittest.skipUnless(shutil.which("bash"), "bash absent")
    def test_create_site_garde_un_site_fini_sans_marqueur(self):
        # Un site d'avant le marqueur : site_config.json, et erpnext que
        # list-apps nomme. Il compte pour fini et reçoit le marqueur.
        with tempfile.TemporaryDirectory() as tmp:
            tmp = Path(tmp)
            r = self.lancer_site(
                tmp,
                {"db_host": "db"},
                site={"site_config.json": "{}"},
                apps="frappe 16.0.0 version-16\nerpnext 16.1.0 version-16\n",
            )
            marque = (tmp / "sites" / "site-invente" / MARQUE).exists()
            cree = (tmp / "vu.json").exists()
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("already exists", r.stdout)
        self.assertTrue(marque)
        self.assertFalse(cree)

    @unittest.skipUnless(shutil.which("bash"), "bash absent")
    def test_create_site_retire_les_restes_d_un_site_present(self):
        # Clés laissées par une création tuée : le site existe déjà.
        restes = {"db_host": "db", "root_login": "root"}
        restes["root_password"] = "racine-inventee"
        restes["admin_password"] = "admin-invente"
        with tempfile.TemporaryDirectory() as tmp:
            tmp = Path(tmp)
            r = self.lancer_site(tmp, restes, site={MARQUE: ""})
            self.assertEqual(r.returncode, 0, r.stderr)
            self.assertIn("already exists", r.stdout)
            self.assertFalse((tmp / "vu.json").exists())
            config, _mode = self.config_apres(tmp)
        self.assertEqual(config, {"db_host": "db"})

    @unittest.skipUnless(shutil.which("bash"), "bash absent")
    def test_create_site_retire_les_secrets_sur_sigterm(self):
        with tempfile.TemporaryDirectory() as tmp:
            tmp = Path(tmp)
            script, env = self.preparer_site(
                tmp, {"db_host": "db"}, bench_attend=True
            )
            p = subprocess.Popen(
                ["bash", "-ec", script],
                cwd=tmp,
                env=env,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
            )
            try:
                for _ in range(200):
                    if (tmp / "lance").exists():
                        break
                    time.sleep(0.05)
                self.assertTrue((tmp / "lance").exists())
                p.send_signal(signal.SIGTERM)
                code = p.wait(timeout=10)
            finally:
                if p.poll() is None:
                    p.kill()
                    p.wait()
            config, mode = self.config_apres(tmp)
            marque = (tmp / "sites" / "site-invente" / MARQUE).exists()
        self.assertEqual(code, 143)
        self.assertEqual(config, {"db_host": "db"})
        self.assertEqual(mode, 0o644)
        self.assertFalse(marque)

    def test_site_du_frontend(self):
        env = self.services["frontend"]["environment"]
        self.assertEqual(
            env["FRAPPE_SITE_NAME_HEADER"], "${ERPNEXT_SITE:-frontend}"
        )
        self.assertEqual(
            self.services["create-site"]["environment"]["SITE_NAME"],
            "${ERPNEXT_SITE:-frontend}",
        )


class TestModelesEnv(unittest.TestCase):
    MODELES = (
        RACINE / "docker" / "tryton.env.example",
        RACINE / "docker" / "erpnext.env.example",
    )

    def test_mots_de_passe_vides(self):
        for path in self.MODELES:
            text = path.read_text(encoding="utf-8")
            noms = [
                line.split("=", 1)[0]
                for line in text.splitlines()
                if re.match(r"^[A-Z_]+_PASSWORD=", line)
            ]
            with self.subTest(modele=path.name):
                self.assertEqual(len(noms), 2)
                _text, remplis = compose_env.fill(text, lambda: "x")
                self.assertEqual(remplis, noms)

    def test_chaque_secret_a_sa_variable(self):
        for path, compose in zip(self.MODELES, (TRYTON, ERPNEXT), strict=True):
            text = path.read_text(encoding="utf-8")
            for spec in charger(compose)["secrets"].values():
                with self.subTest(modele=path.name, var=spec["environment"]):
                    self.assertRegex(text, rf"(?m)^{spec['environment']}=$")

    @unittest.skipUnless(shutil.which("git"), "git absent")
    def test_env_ignores_modeles_suivis(self):
        def ignored(rel):
            r = subprocess.run(
                ["git", "-C", str(RACINE), "check-ignore", "-q", rel],
                capture_output=True,
            )
            return r.returncode == 0

        for erp in ("tryton", "erpnext"):
            with self.subTest(erp=erp):
                self.assertTrue(ignored(f"docker/{erp}.env"))
                self.assertFalse(ignored(f"docker/{erp}.env.example"))


if __name__ == "__main__":
    unittest.main()
