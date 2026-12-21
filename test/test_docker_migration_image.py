#!/usr/bin/env python3
# © 2026 TechnoLibre (http://www.technolibre.ca)
# License AGPL-3.0 or later (http://www.gnu.org/licenses/agpl)
"""L'image de migration, toutes versions d'Odoo (docker/Dockerfile.migration).

Ce que ces tests gardent :

- une couche par version du catalogue, dans l'ordre de
  « install_odoo_versions.py --all », la version par défaut en dernier : une
  version ajoutée au catalogue sans sa couche ferait une image incomplète
  sans rien dire ;
- le contexte de construction ne contient QUE le bundle du commit HEAD, le
  Dockerfile et l'entrypoint de ce commit — jamais private/, tasks/ ni une
  modification non commitée. Le bundle porte l'arbre de HEAD sur une
  branche nommée, sans l'historique : un fichier retiré d'un commit passé
  n'y revient pas. Le script est lancé pour de vrai, dans un dépôt jetable,
  devant un faux « docker » qui note ce qu'on lui demande ;
- un fichier suivi sous private/, hors des trois fichiers publics, arrête la
  construction, comme un compte root ;
- une version hors catalogue est refusée avant toute construction, et le
  manque d'espace disque arrête avant de commencer ;
- geckodriver est vérifié par son empreinte avant d'être extrait ;
- le compose lit les sauvegardes en lecture seule, n'ouvre Odoo qu'à l'hôte
  local, et permet la coupure réseau de la migration.
"""

import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

RACINE = Path(__file__).resolve().parents[1]
DOCKERFILE = (RACINE / "docker/Dockerfile.migration").read_text(encoding="utf-8")
COMPOSE = (RACINE / "docker/docker-compose_migration.yml").read_text(
    encoding="utf-8"
)
SCRIPT = RACINE / "script/docker/docker_build_migration.sh"
ENTRYPOINT = RACINE / "docker/entrypoint_migration.sh"
CATALOGUE = json.loads(
    (RACINE / "conf/supported_version_erplibre.json").read_text(encoding="utf-8")
)

sys.path.insert(0, str(RACINE / "script/version"))
from install_odoo_versions import ordre_tout  # noqa: E402

FAUX_DOCKER = """#!/usr/bin/env bash
echo "$*" >> "${FAUX_DOCKER_JOURNAL}"
case "$1" in
  info) echo "${FAUX_RACINE}" ;;
  build)
    contexte="${@: -1}"
    ls -A "${contexte}" > "${FAUX_DOCKER_JOURNAL}.contexte"
    git clone --quiet "${contexte}/erplibre.bundle" "${FAUX_DOCKER_JOURNAL}.clone" ;;
esac
"""


def versions_par_defaut():
    trouve = re.search(r'^ARG EL_ODOO_VERSIONS="([^"]*)"', DOCKERFILE, re.M)
    return trouve.group(1).split() if trouve else []


class TestCouches(unittest.TestCase):
    def test_liste_par_defaut_est_le_catalogue_dans_l_ordre_du_lot(self):
        attendu = [e["odoo_version"] for e in ordre_tout(list(CATALOGUE.values()))]
        self.assertEqual(versions_par_defaut(), attendu)

    def test_une_couche_par_version_dans_le_meme_ordre(self):
        couches = re.findall(r"^RUN v=([0-9.]+) ", DOCKERFILE, re.M)
        self.assertEqual(couches, versions_par_defaut())

    def test_chaque_couche_installe_sa_version_d_erplibre(self):
        # La commande des cibles « make install_odoo_<N> », et non le lot,
        # qui rebascule après chaque installation vers la version d'avant.
        couches = re.findall(r"^RUN v=([0-9.]+) e=(\S+);(.*)$", DOCKERFILE, re.M)
        par_odoo = {v["odoo_version"]: k for k, v in CATALOGUE.items()}
        for odoo, erplibre, reste in couches:
            self.assertEqual(erplibre, par_odoo[odoo])
            self.assertIn(
                './script/version/update_env_version.py --erplibre_version "${e}"'
                " --install_dev",
                reste,
            )
            self.assertNotIn("install_odoo_versions.py", reste)

    def test_version_par_defaut_installee_en_dernier(self):
        defaut = [e["odoo_version"] for e in CATALOGUE.values() if e.get("default")]
        self.assertEqual(versions_par_defaut()[-1:], defaut)

    def test_le_code_n_entre_que_par_le_bundle(self):
        # Seul l'entrypoint est copié du contexte ; un « COPY . », drapeaux
        # ou non, ou un « ADD » emporterait le contexte entier.
        self.assertNotRegex(DOCKERFILE, r"(?m)^ADD\s")
        sources = []
        for ligne in re.findall(r"(?m)^COPY\s+(.*)$", DOCKERFILE):
            mots = [m for m in ligne.split() if not m.startswith("--")]
            sources += mots[:-1]
        self.assertEqual(sources, ["entrypoint_migration.sh"])
        self.assertIn("source=erplibre.bundle", DOCKERFILE)

    def test_compte_non_root_avec_user_pose(self):
        # Docker ne pose pas USER : les installateurs le lisent pour le rôle
        # PostgreSQL et le db_user de config.conf.
        self.assertRegex(DOCKERFILE, r"(?m)^ENV USER=erplibre")
        self.assertIn('if [ "${EL_UID}" = 0 ]', DOCKERFILE)

    def test_clones_sans_historique_avant_la_premiere_version(self):
        self.assertIn("\nARG EL_REPO_DEPTH=1\n", DOCKERFILE)
        self.assertLess(
            DOCKERFILE.index("ARG EL_REPO_DEPTH=1"),
            DOCKERFILE.index("update_env_version.py"),
        )

    def test_umask_des_shells_interactifs(self):
        # docker exec démarre en umask 0000 : les volumes recevraient des
        # fichiers modifiables par tous.
        self.assertRegex(DOCKERFILE, r"'umask 022' >> /etc/bash.bashrc")

    def test_mise_autorise_sans_terminal(self):
        self.assertRegex(DOCKERFILE, r"EL_INSTALL_MISE=1")

    def test_geckodriver_verifie_avant_extraction(self):
        verif = DOCKERFILE.index("sha256sum -c - \\\n    && tar -xzf /tmp/geckodriver")
        self.assertGreater(verif, 0)
        for arch in ("amd64", "arm64"):
            self.assertRegex(DOCKERFILE, rf"{arch}\) gd_arch=")


class TestCompose(unittest.TestCase):
    def test_volumes_nommes_crees_sous_le_compte_dans_l_image(self):
        # Un volume nommé vide reprend le propriétaire du dossier de l'image.
        for dossier in (".erplibre", ".local/share/Odoo"):
            self.assertIn(f"/home/erplibre/{dossier}", COMPOSE)
            self.assertIn(f'"${{HOME}}/{dossier}"', DOCKERFILE)
        self.assertNotIn("erplibre_worktree:", COMPOSE.split("volumes:", 2)[-1])

    def test_sauvegardes_en_lecture_seule_et_exigees(self):
        self.assertRegex(COMPOSE, r"\$\{EL_MIGRATION_BACKUPS:\?[^}]*\}:/backups:ro")

    def test_odoo_ouvert_a_l_hote_local_seulement(self):
        self.assertIn('"127.0.0.1:${EL_MIGRATION_PORT:-8069}:8069"', COMPOSE)

    def test_coupure_reseau_permise(self):
        self.assertIn("seccomp=unconfined", COMPOSE)
        self.assertIn("apparmor=unconfined", COMPOSE)


class TestEntrypoint(unittest.TestCase):
    def test_executable_et_syntaxe(self):
        self.assertTrue(os.access(ENTRYPOINT, os.X_OK))
        self.assertTrue(os.access(SCRIPT, os.X_OK))
        for chemin in (ENTRYPOINT, SCRIPT):
            subprocess.run(["bash", "-n", str(chemin)], check=True)


def env_git_isole():
    """L'environnement d'un git qui n'obéit qu'au test : ni la configuration
    globale de l'hôte (une signature des commits exigée y ferait échouer
    « commit »), ni un dépôt hérité d'un hook qui lancerait le test."""
    env = {
        k: v
        for k, v in os.environ.items()
        if k not in ("GIT_DIR", "GIT_WORK_TREE", "GIT_INDEX_FILE", "GIT_OBJECT_DIRECTORY")
    }
    env.update(
        GIT_CONFIG_GLOBAL=os.devnull,
        GIT_CONFIG_NOSYSTEM="1",
        GIT_AUTHOR_NAME="t",
        GIT_AUTHOR_EMAIL="t@example.invalid",
        GIT_COMMITTER_NAME="t",
        GIT_COMMITTER_EMAIL="t@example.invalid",
    )
    return env


@unittest.skipUnless(shutil.which("git"), "git absent")
class TestScriptDeConstruction(unittest.TestCase):
    """Le script, lancé dans un dépôt jetable qui porte ce qu'il lit."""

    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.dossier = Path(self._tmp.name)
        self.depot = self.dossier / "depot"
        for relatif in (
            "script/docker/docker_build_migration.sh",
            "script/docker/lib_docker_host.sh",
            "docker/Dockerfile.migration",
            "docker/entrypoint_migration.sh",
            "conf/supported_version_erplibre.json",
            ".erplibre-semver-version",
            "private/.gitignore",
            "private/TODO.md",
            "private/__init__.py",
        ):
            cible = self.depot / relatif
            cible.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(RACINE / relatif, cible)
        self.env_git = env_git_isole()
        self.git("init", "-q", "-b", "dev/essai")
        # Un secret commité PUIS retiré : l'historique le garde, l'image non.
        (self.depot / "ancien_secret.txt").write_text("JETON-RETIRE-7f3a", encoding="utf-8")
        self.git("add", "-f", ".")
        self.git("commit", "-qm", "init")
        self.git("rm", "-q", "ancien_secret.txt")
        self.git("commit", "-qm", "retrait")
        # Après le commit : une modification que l'image ne doit pas voir.
        with open(self.depot / "docker/Dockerfile.migration", "a") as fichier:
            fichier.write("# non commité\n")
        bin_ = self.dossier / "bin"
        bin_.mkdir()
        (bin_ / "docker").write_text(FAUX_DOCKER, encoding="utf-8")
        (bin_ / "docker").chmod(0o755)
        self.journal = self.dossier / "journal"
        self.env = dict(
            self.env_git,
            PATH=f"{bin_}:{os.environ['PATH']}",
            FAUX_DOCKER_JOURNAL=str(self.journal),
            FAUX_RACINE=str(self.dossier),
            DOCKER_HOST="unix:///var/run/docker.sock",
        )

    def tearDown(self):
        self._tmp.cleanup()

    def git(self, *args, cwd=None):
        return subprocess.run(
            ["git", *args], cwd=cwd or self.depot, check=True,
            env=self.env_git, stdin=subprocess.DEVNULL,
            capture_output=True, text=True,
        ).stdout

    def lancer(self, *args, **env):
        return subprocess.run(
            [str(self.depot / "script/docker/docker_build_migration.sh"), *args],
            env=dict(self.env, **env), capture_output=True, text=True,
            stdin=subprocess.DEVNULL,
        )

    def test_contexte_ne_porte_que_l_arbre_du_commit(self):
        fait = self.lancer("--min-free-gb=0", "--versions=12.0 18.0", "--uid=1234")
        self.assertEqual(fait.returncode, 0, fait.stderr)
        contexte = Path(f"{self.journal}.contexte").read_text().split()
        self.assertEqual(
            sorted(contexte),
            ["Dockerfile.migration", "entrypoint_migration.sh", "erplibre.bundle"],
        )
        clone = Path(f"{self.journal}.clone")
        self.assertNotIn(
            "non commité",
            (clone / "docker/Dockerfile.migration").read_text(encoding="utf-8"),
        )
        # Un seul commit, sur la branche courante : ni l'historique, ni le
        # secret qu'il garde, ni une tête détachée qui casserait repo init.
        self.assertEqual(self.git("rev-list", "--count", "--all", cwd=clone).strip(), "1")
        self.assertNotIn("JETON-RETIRE-7f3a", self.git("log", "--all", "-p", cwd=clone))
        self.assertEqual(self.git("symbolic-ref", "--short", "HEAD", cwd=clone).strip(), "dev/essai")
        self.assertEqual(
            self.git("rev-parse", "HEAD^{tree}", cwd=clone),
            self.git("rev-parse", "HEAD^{tree}"),
        )
        self.assertIn("modifications non commitées", fait.stdout)
        build = [l for l in self.journal.read_text().splitlines() if l.startswith("build")]
        self.assertEqual(len(build), 1)
        self.assertIn("--build-arg EL_ODOO_VERSIONS=12.0 18.0", build[0])
        self.assertIn("--build-arg EL_UID=1234", build[0])
        self.assertIn("--build-arg EL_GIT_BRANCH=dev/essai", build[0])

    def test_fichier_prive_suivi_arrete_la_construction(self):
        (self.depot / "private/client.txt").write_text("x", encoding="utf-8")
        self.git("add", "-f", "private/client.txt")
        self.git("commit", "-qm", "privé")
        fait = self.lancer("--min-free-gb=0", "--uid=1234")
        self.assertEqual(fait.returncode, 1)
        self.assertIn("private/client.txt", fait.stderr)
        self.assertFalse(self.journal.exists())

    def test_fichiers_de_l_image_absents_de_head(self):
        self.git("rm", "-q", "docker/entrypoint_migration.sh")
        self.git("commit", "-qm", "retrait")
        fait = self.lancer("--min-free-gb=0", "--uid=1234")
        self.assertEqual(fait.returncode, 1)
        self.assertIn("commiter d'abord", fait.stderr)

    def test_root_refuse(self):
        fait = self.lancer("--min-free-gb=0", "--uid=0")
        self.assertEqual(fait.returncode, 2)
        self.assertIn("root", fait.stderr)

    def test_version_hors_catalogue_refusee(self):
        fait = self.lancer("--min-free-gb=0", "--versions=18.0 7.0", "--uid=1234")
        self.assertEqual(fait.returncode, 2)
        self.assertIn("7.0", fait.stderr)
        self.assertFalse(self.journal.exists())

    def test_espace_insuffisant_arrete_avant_la_construction(self):
        fait = self.lancer("--min-free-gb=999999999", "--uid=1234")
        self.assertEqual(fait.returncode, 1)
        self.assertIn("exigés", fait.stderr)
        self.assertNotIn("build", self.journal.read_text())

    def test_demon_distant_espace_non_mesure(self):
        fait = self.lancer(
            "--min-free-gb=999999999", "--uid=1234",
            DOCKER_HOST="tcp://192.0.2.1:2376",
        )
        self.assertEqual(fait.returncode, 0, fait.stderr)
        self.assertIn("n'est pas vérifié", fait.stdout)

    def test_profondeur_laissee_au_dockerfile_ou_remplacee(self):
        fait = self.lancer("--dry-run", "--uid=1234")
        self.assertNotIn("EL_REPO_DEPTH", fait.stdout)
        fait = self.lancer("--dry-run", "--uid=1234", "--repo-depth=")
        self.assertIn("EL_REPO_DEPTH=", fait.stdout)
        fait = self.lancer("--dry-run", "--uid=1234", "--repo-depth=5")
        self.assertIn("EL_REPO_DEPTH=5", fait.stdout)

    def test_essai_a_sec_ne_prepare_rien(self):
        fait = self.lancer("--dry-run", "--uid=1234")
        self.assertEqual(fait.returncode, 0, fait.stderr)
        self.assertIn("DOCKER_BUILDKIT=1 docker build", fait.stdout)
        self.assertIn("\\<contexte\\>", fait.stdout)
        self.assertFalse(self.journal.exists())


if __name__ == "__main__":
    unittest.main()
