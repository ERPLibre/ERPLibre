#!/usr/bin/env python3
# © 2026 TechnoLibre (http://www.technolibre.ca)
# License AGPL-3.0 or later (http://www.gnu.org/licenses/agpl)
"""Le bilan d'ouverture du TODO : versions, hooks git d'ERPLibre et de
l'application mobile."""

import json
import os
import shutil
import subprocess
import tempfile
import unittest
from unittest import mock

from script.todo import todo_etat
from script.todo.todo_i18n import t


def git(racine, *args):
    subprocess.run(
        ["git", "-C", racine, *args],
        check=True,
        capture_output=True,
        env={
            **os.environ,
            "GIT_AUTHOR_NAME": "Essai",
            "GIT_AUTHOR_EMAIL": "essai@exemple.invalid",
            "GIT_COMMITTER_NAME": "Essai",
            "GIT_COMMITTER_EMAIL": "essai@exemple.invalid",
            "GIT_CONFIG_GLOBAL": os.devnull,
            "GIT_CONFIG_NOSYSTEM": "1",
        },
    )


@unittest.skipUnless(shutil.which("git"), "git absent")
class TestBilan(unittest.TestCase):
    def setUp(self):
        self.racine = tempfile.mkdtemp(prefix="todo_etat_")
        self.addCleanup(shutil.rmtree, self.racine)
        # Un core.hooksPath posé par la config globale de l'utilisateur
        # fausserait le cas « hooks manquants ».
        env = mock.patch.dict(
            os.environ,
            {"GIT_CONFIG_GLOBAL": os.devnull, "GIT_CONFIG_NOSYSTEM": "1"},
        )
        env.start()
        self.addCleanup(env.stop)
        git(self.racine, "init", "-q")
        self.hooks = os.path.join(self.racine, "script", "git", "hooks")
        os.makedirs(self.hooks)
        for hook in todo_etat.HOOKS_GIT:
            chemin = os.path.join(self.hooks, hook)
            with open(chemin, "w") as fh:
                fh.write("#!/bin/sh\n")
            os.chmod(chemin, 0o755)
        with open(os.path.join(self.racine, "CHANGELOG.md"), "w") as fh:
            fh.write("## [Unreleased]\n\n## [9.9.1] - 2099-01-01\n")
        git(self.racine, "add", ".")
        git(self.racine, "commit", "-q", "-m", "init")

    def test_hooks_missing_warns_and_points_to_the_menu(self):
        ligne = todo_etat.ligne_hooks_git(self.racine)
        self.assertTrue(ligne.startswith(todo_etat.ALERTE))
        self.assertIn(t("Git hooks missing"), ligne)

    def test_hooks_installed_get_the_check_mark(self):
        git(self.racine, "config", "core.hooksPath", "script/git/hooks")
        self.assertEqual(
            todo_etat.ligne_hooks_git(self.racine),
            f"{todo_etat.OK} {t('Git hooks installed')}",
        )

    def test_a_hook_without_exec_bit_warns(self):
        """git saute ce hook sans rien dire : le bilan, lui, le dit."""
        git(self.racine, "config", "core.hooksPath", "script/git/hooks")
        os.chmod(os.path.join(self.hooks, "commit-msg"), 0o644)
        ligne = todo_etat.ligne_hooks_git(self.racine)
        self.assertTrue(ligne.startswith(todo_etat.ALERTE))
        self.assertTrue(ligne.endswith("commit-msg"))

    def test_an_absolute_path_to_the_same_hooks_is_installed(self):
        """Une installation par chemin complet écrit core.hooksPath en
        absolu : c'est le même dossier, pas un autre."""
        git(self.racine, "config", "core.hooksPath", self.hooks)
        self.assertEqual(
            todo_etat.ligne_hooks_git(self.racine),
            f"{todo_etat.OK} {t('Git hooks installed')}",
        )
        self.assertTrue(
            todo_etat.chemin_hooks_du_depot(self.racine, "script/git/hooks")
        )
        self.assertFalse(todo_etat.chemin_hooks_du_depot(self.racine, "ailleurs/hooks"))

    def test_a_home_relative_path_to_the_same_hooks_is_installed(self):
        """git développe un « ~ » en tête de core.hooksPath ; git config
        --get le rend brut, la comparaison doit le développer aussi."""
        maison = os.path.dirname(self.racine)
        relatif = os.path.join(
            "~", os.path.basename(self.racine), "script", "git", "hooks"
        )
        with mock.patch.dict(os.environ, {"HOME": maison}):
            self.assertTrue(todo_etat.chemin_hooks_du_depot(self.racine, relatif))
            git(self.racine, "config", "core.hooksPath", relatif)
            self.assertEqual(
                todo_etat.ligne_hooks_git(self.racine),
                f"{todo_etat.OK} {t('Git hooks installed')}",
            )

    def test_the_opening_summary_names_the_healthcheck_fix(self):
        ligne = next(
            x for x in todo_etat.bilan(self.racine) if t("Git hooks missing") in x
        )
        self.assertTrue(
            ligne.endswith(f"→ {t('Healthcheck')} › {t('Install the git hooks')}")
        )
        git(self.racine, "config", "core.hooksPath", "script/git/hooks")
        self.assertNotIn("→", " ".join(todo_etat.bilan(self.racine)))

    def test_hooks_pointing_elsewhere_warn(self):
        git(self.racine, "config", "core.hooksPath", "ailleurs/hooks")
        ligne = todo_etat.ligne_hooks_git(self.racine)
        self.assertTrue(ligne.startswith(todo_etat.ALERTE))
        self.assertTrue(ligne.endswith("ailleurs/hooks"))

    def test_installing_sets_the_path_and_restores_an_execution_bit(self):
        os.chmod(os.path.join(self.hooks, "commit-msg"), 0o644)
        notees = []
        reussi, lignes = todo_etat.installer_hooks_git(self.racine, noter=notees.append)
        self.assertTrue(reussi)
        self.assertEqual(
            todo_etat.ligne_hooks_git(self.racine),
            f"{todo_etat.OK} {t('Git hooks installed')}",
        )
        self.assertEqual(notees[0], "chmod +x script/git/hooks/commit-msg")
        self.assertTrue(notees[-1].endswith("config core.hooksPath script/git/hooks"))
        self.assertEqual(lignes, [f"{t('Execution bit added: ')}commit-msg"])

    def test_installing_without_the_hooks_directory_fails(self):
        shutil.rmtree(self.hooks)
        reussi, lignes = todo_etat.installer_hooks_git(self.racine)
        self.assertFalse(reussi)
        self.assertTrue(lignes[-1].startswith(t("Hooks directory is missing: ")))

    def test_outside_a_checkout_the_hook_line_is_omitted(self):
        dehors = tempfile.mkdtemp(prefix="todo_etat_dehors_")
        self.addCleanup(shutil.rmtree, dehors)
        with mock.patch.dict(os.environ, {"GIT_CEILING_DIRECTORIES": dehors}):
            self.assertEqual(todo_etat.ligne_hooks_git(dehors), "")

    def test_version_on_the_tag(self):
        git(self.racine, "tag", "v9.9.2")
        self.assertEqual(todo_etat.version_erplibre(self.racine), "9.9.2")

    def test_version_after_the_tag_names_the_gap_and_the_commit(self):
        git(self.racine, "tag", "v9.9.2")
        git(self.racine, "commit", "-q", "--allow-empty", "-m", "suite")
        commit = subprocess.run(
            ["git", "-C", self.racine, "rev-parse", "--short=8", "HEAD"],
            capture_output=True,
            text=True,
        ).stdout.strip()
        version = todo_etat.version_erplibre(self.racine)
        self.assertRegex(version, r"^9\.9\.2 \+1 \([0-9a-f]+\)$")
        self.assertTrue(commit.startswith(version.split("(")[1][:7]))

    def test_without_tag_the_changelog_gives_the_version(self):
        self.assertEqual(todo_etat.version_erplibre(self.racine), "9.9.1")

    def ecrire(self, chemin, contenu):
        chemin = os.path.join(self.racine, chemin)
        os.makedirs(os.path.dirname(chemin) or self.racine, exist_ok=True)
        with open(chemin, "w") as fh:
            fh.write(contenu)

    def test_versions_lines_skip_what_is_missing(self):
        self.ecrire(".odoo-version", "18.0\n")
        self.assertEqual(
            todo_etat.lignes_versions(self.racine),
            ["ERPLibre 9.9.1", "Odoo 18.0"],
        )

    def test_other_installed_versions_follow_the_active_one(self):
        """L'état d'ERPLibre donne les versions installées et leur Python ;
        une version désinstallée n'apparaît pas, « 9.0 » se range sous
        « 18.0 »."""
        self.ecrire(".odoo-version", "16.0\n")
        self.ecrire(".python-odoo-version", "3.10.14\n")
        self.ecrire(
            todo_etat.ETAT_ERPLIBRE,
            json.dumps(
                {
                    "odoo_versions": {
                        "9.0": {"installed": True, "python": "2.7.18"},
                        "16.0": {"installed": True, "python": "3.10.14"},
                        "18.0": {"installed": True, "python": "3.12.16"},
                        "17.0": {"installed": False, "python": "3.10.18"},
                    }
                }
            ),
        )
        actif = t("(active)")
        self.assertEqual(
            todo_etat.lignes_versions(self.racine)[1:],
            [
                f"Odoo 16.0 · Python 3.10.14  {actif}",
                "Odoo 18.0 · Python 3.12.16",
                "Odoo 9.0 · Python 2.7.18",
            ],
        )

    def test_without_state_the_repo_list_and_catalogue_answer(self):
        self.ecrire(".odoo-version", "18.0\n")
        self.ecrire(todo_etat.VERSIONS_INSTALLEES, "odoo18.0\nodoo17.0\n")
        self.ecrire(
            todo_etat.CATALOGUE,
            json.dumps(
                {
                    "odoo17.0_python3.10.18": {
                        "odoo_version": "17.0",
                        "python_version": "3.10.18",
                    },
                    "odoo18.0_python3.12.16": {
                        "odoo_version": "18.0",
                        "python_version": "3.12.16",
                    },
                }
            ),
        )
        self.assertEqual(
            todo_etat.lignes_versions(self.racine)[1:],
            [
                f"Odoo 18.0 · Python 3.12.16  {t('(active)')}",
                "Odoo 17.0 · Python 3.10.18",
            ],
        )

    def test_the_tooling_python_joins_the_erplibre_line(self):
        self.ecrire(todo_etat.PYTHON_OUTILLAGE, "3.15.2\n")
        self.ecrire(".odoo-version", "18.0\n")
        self.assertEqual(
            todo_etat.lignes_versions(self.racine),
            ["ERPLibre 9.9.1 · Python 3.15.2", "Odoo 18.0"],
        )

    def test_an_unreadable_state_is_ignored(self):
        self.ecrire(".odoo-version", "18.0\n")
        self.ecrire(todo_etat.ETAT_ERPLIBRE, "{pas du json")
        self.assertEqual(
            todo_etat.lignes_versions(self.racine),
            ["ERPLibre 9.9.1", "Odoo 18.0"],
        )

    def test_a_failing_check_never_breaks_the_report(self):
        with mock.patch.object(todo_etat, "lignes_versions", side_effect=RuntimeError):
            lignes = todo_etat.bilan(self.racine)
        self.assertEqual(len(lignes), 1)
        self.assertTrue(lignes[0].startswith(todo_etat.ALERTE))


@unittest.skipUnless(shutil.which("git"), "git absent")
class TestHooksMobile(unittest.TestCase):
    """Les hooks de l'application mobile, lus et posés dans SON dépôt,
    imbriqué sous la racine d'ERPLibre."""

    def setUp(self):
        self.racine = tempfile.mkdtemp(prefix="todo_etat_mobile_")
        self.addCleanup(shutil.rmtree, self.racine)
        env = mock.patch.dict(
            os.environ,
            {"GIT_CONFIG_GLOBAL": os.devnull, "GIT_CONFIG_NOSYSTEM": "1"},
        )
        env.start()
        self.addCleanup(env.stop)
        git(self.racine, "init", "-q")
        self.app = os.path.join(self.racine, todo_etat.APP_MOBILE)
        self.hooks = os.path.join(self.app, todo_etat.CHEMIN_HOOKS_MOBILE)

    def poser_app(self, hooks=True):
        os.makedirs(self.app)
        git(self.app, "init", "-q")
        if hooks:
            os.makedirs(self.hooks)
            chemin = os.path.join(self.hooks, "pre-commit")
            with open(chemin, "w") as fh:
                fh.write("#!/bin/sh\n")
            os.chmod(chemin, 0o755)

    def hooks_path(self, depot):
        return subprocess.run(
            ["git", "-C", depot, "config", "--get", "core.hooksPath"],
            capture_output=True,
            text=True,
        ).stdout.strip()

    def test_without_the_app_nothing_is_shown(self):
        self.assertEqual(todo_etat.ligne_hooks_mobile(self.racine), "")

    def test_a_branch_without_hooks_shows_nothing(self):
        self.poser_app(hooks=False)
        self.assertEqual(todo_etat.ligne_hooks_mobile(self.racine), "")

    def test_a_hooks_directory_outside_an_app_repository_is_ignored(self):
        """Sans dépôt propre, « git -C » lirait la configuration
        d'ERPLibre : la ligne se tait plutôt que de mentir."""
        os.makedirs(self.hooks)
        self.assertEqual(todo_etat.ligne_hooks_mobile(self.racine), "")

    def test_missing_hooks_warn(self):
        self.poser_app()
        ligne = todo_etat.ligne_hooks_mobile(self.racine)
        self.assertEqual(
            ligne, f"{todo_etat.ALERTE} {t('Mobile app git hooks missing')}"
        )

    def test_the_erplibre_setting_does_not_count(self):
        """Le réglage d'ERPLibre n'est pas celui de l'application."""
        self.poser_app()
        git(self.racine, "config", "core.hooksPath", "script/git/hooks")
        self.assertTrue(
            todo_etat.ligne_hooks_mobile(self.racine).startswith(todo_etat.ALERTE)
        )

    def test_hooks_pointing_elsewhere_warn(self):
        self.poser_app()
        git(self.app, "config", "core.hooksPath", "ailleurs/hooks")
        ligne = todo_etat.ligne_hooks_mobile(self.racine)
        self.assertTrue(ligne.startswith(todo_etat.ALERTE))
        self.assertIn(t("Mobile app git hooks point elsewhere: "), ligne)
        self.assertTrue(ligne.endswith("ailleurs/hooks"))

    def test_a_hook_without_exec_bit_warns(self):
        self.poser_app()
        git(self.app, "config", "core.hooksPath", ".githooks")
        os.chmod(os.path.join(self.hooks, "pre-commit"), 0o644)
        ligne = todo_etat.ligne_hooks_mobile(self.racine)
        self.assertTrue(ligne.startswith(todo_etat.ALERTE))
        self.assertIn(t("Mobile app git hooks not executable: "), ligne)
        self.assertTrue(ligne.endswith("pre-commit"))

    def test_installed_hooks_get_the_check_mark(self):
        self.poser_app()
        git(self.app, "config", "core.hooksPath", ".githooks")
        self.assertEqual(
            todo_etat.ligne_hooks_mobile(self.racine),
            f"{todo_etat.OK} {t('Mobile app git hooks installed')}",
        )

    def test_installing_writes_into_the_app_repository_only(self):
        self.poser_app()
        os.chmod(os.path.join(self.hooks, "pre-commit"), 0o644)
        notees = []
        reussi, lignes = todo_etat.installer_hooks_mobile(
            self.racine, noter=notees.append
        )
        self.assertTrue(reussi, lignes)
        self.assertEqual(self.hooks_path(self.app), ".githooks")
        self.assertEqual(self.hooks_path(self.racine), "")
        self.assertEqual(
            notees,
            [
                "chmod +x mobile/erplibre_home_mobile/.githooks/pre-commit",
                f"git -C {self.app} config core.hooksPath .githooks",
            ],
        )
        self.assertEqual(lignes, [f"{t('Execution bit added: ')}pre-commit"])
        self.assertEqual(
            todo_etat.ligne_hooks_mobile(self.racine),
            f"{todo_etat.OK} {t('Mobile app git hooks installed')}",
        )

    def test_installing_without_hooks_fails_and_writes_nothing(self):
        self.poser_app(hooks=False)
        reussi, lignes = todo_etat.installer_hooks_mobile(self.racine)
        self.assertFalse(reussi)
        self.assertTrue(lignes[-1].startswith(t("Hooks directory is missing: ")))
        self.assertEqual(self.hooks_path(self.app), "")
        self.assertEqual(self.hooks_path(self.racine), "")

    def test_the_opening_summary_names_the_healthcheck_fix(self):
        self.poser_app()
        ligne = next(
            x
            for x in todo_etat.bilan(self.racine)
            if t("Mobile app git hooks missing") in x
        )
        self.assertTrue(
            ligne.endswith(
                f"→ {t('Healthcheck')} › {t('Install the mobile app git hooks')}"
            )
        )
        git(self.app, "config", "core.hooksPath", ".githooks")
        self.assertIn(
            f"{todo_etat.OK} {t('Mobile app git hooks installed')}",
            todo_etat.bilan(self.racine),
        )


def poser_deps_npm(app, verrou, installes=None):
    """Une application npm sous `app` : son package.json, un
    package-lock.json dont la table "packages" porte `verrou`
    ({clé: entrée}), et node_modules avec chaque paquet de `installes`
    ({nom: version}) ; pas de node_modules quand `installes` est None."""
    os.makedirs(app, exist_ok=True)
    with open(os.path.join(app, todo_etat.PACKAGE_JSON), "w") as fh:
        json.dump({"name": "app-inventee"}, fh)
    with open(os.path.join(app, todo_etat.LOCK_NPM), "w") as fh:
        paquets = {"": {"name": "app-inventee"}, **verrou}
        json.dump({"lockfileVersion": 3, "packages": paquets}, fh)
    if installes is None:
        return
    os.makedirs(os.path.join(app, todo_etat.NODE_MODULES), exist_ok=True)
    for nom, version in installes.items():
        dossier = os.path.join(app, todo_etat.NODE_MODULES, nom)
        os.makedirs(dossier)
        with open(os.path.join(dossier, todo_etat.PACKAGE_JSON), "w") as fh:
            json.dump({"name": nom, "version": version}, fh)


INSTALLER_DEPS = "Install the mobile app's npm dependencies"


class TestDepsMobile(unittest.TestCase):
    """Les dépendances npm de l'application mobile face à son verrou, lues
    dans les fichiers : chaque paquet du premier niveau, sauf les
    optionnels, à la version du verrou."""

    VERROU = {
        "node_modules/typescript": {"version": "5.9.3", "dev": True},
        "node_modules/@types/node": {"version": "24.0.1", "dev": True},
        "node_modules/vite": {"version": "7.1.0"},
        "node_modules/vite/node_modules/esbuild": {"version": "0.25.0"},
        "node_modules/@esbuild/plateforme-inventee": {
            "version": "0.25.0",
            "optional": True,
        },
    }
    INSTALLES = {"typescript": "5.9.3", "@types/node": "24.0.1", "vite": "7.1.0"}

    def setUp(self):
        self.racine = tempfile.mkdtemp(prefix="todo_etat_")
        self.addCleanup(shutil.rmtree, self.racine)
        self.app = os.path.join(self.racine, todo_etat.APP_MOBILE)

    def test_without_the_app_nothing_is_shown(self):
        self.assertEqual(todo_etat.ligne_deps_mobile(self.racine), "")

    def test_without_package_json_or_lock_nothing_is_shown(self):
        poser_deps_npm(self.app, self.VERROU)
        os.remove(os.path.join(self.app, todo_etat.LOCK_NPM))
        self.assertEqual(todo_etat.ligne_deps_mobile(self.racine), "")
        poser_deps_npm(self.app, self.VERROU)
        os.remove(os.path.join(self.app, todo_etat.PACKAGE_JSON))
        self.assertEqual(todo_etat.ligne_deps_mobile(self.racine), "")

    def test_missing_node_modules_is_an_alert(self):
        poser_deps_npm(self.app, self.VERROU)
        self.assertEqual(
            todo_etat.ligne_deps_mobile(self.racine),
            f"{todo_etat.ALERTE} "
            + t("Mobile app npm dependencies not installed: no node_modules"),
        )

    def test_all_good(self):
        """Le paquet imbriqué et l'optionnel absents ne comptent pas."""
        poser_deps_npm(self.app, self.VERROU, self.INSTALLES)
        self.assertEqual(
            todo_etat.ligne_deps_mobile(self.racine),
            f"{todo_etat.OK} {t('Mobile app npm dependencies match the lock')}",
        )

    def test_a_missing_package_is_named(self):
        installes = dict(self.INSTALLES)
        del installes["typescript"]
        poser_deps_npm(self.app, self.VERROU, installes)
        ligne = todo_etat.ligne_deps_mobile(self.racine)
        self.assertTrue(ligne.startswith(todo_etat.ALERTE))
        self.assertIn("(1)", ligne)
        self.assertIn(t("{name} missing").format(name="typescript"), ligne)

    def test_a_version_mismatch_is_named(self):
        poser_deps_npm(self.app, self.VERROU, {**self.INSTALLES, "vite": "6.0.0"})
        ligne = todo_etat.ligne_deps_mobile(self.racine)
        self.assertTrue(ligne.startswith(todo_etat.ALERTE))
        self.assertIn("(1)", ligne)
        self.assertIn(
            t("{name} {installed} instead of {locked}").format(
                name="vite", installed="6.0.0", locked="7.1.0"
            ),
            ligne,
        )

    def test_an_optional_package_is_ignored(self):
        """Absent ou installé à une autre version, l'optionnel ne compte
        pas : npm ne le pose que sur la plateforme qu'il vise."""
        poser_deps_npm(
            self.app,
            self.VERROU,
            {**self.INSTALLES, "@esbuild/plateforme-inventee": "0.1.0"},
        )
        self.assertTrue(
            todo_etat.ligne_deps_mobile(self.racine).startswith(todo_etat.OK)
        )

    def test_at_most_three_packages_are_named_with_the_count(self):
        verrou = {f"node_modules/paquet-{i}": {"version": "1.0.0"} for i in range(5)}
        poser_deps_npm(self.app, verrou, {})
        ligne = todo_etat.ligne_deps_mobile(self.racine)
        self.assertIn("(5)", ligne)
        self.assertIn("paquet-2", ligne)
        self.assertNotIn("paquet-3", ligne)
        self.assertTrue(ligne.endswith(", …"))

    def test_an_unreadable_lock_shows_nothing(self):
        poser_deps_npm(self.app, self.VERROU, self.INSTALLES)
        with open(os.path.join(self.app, todo_etat.LOCK_NPM), "w") as fh:
            fh.write("{pas du json")
        self.assertEqual(todo_etat.ligne_deps_mobile(self.racine), "")

    def test_the_opening_summary_names_the_healthcheck_fix(self):
        poser_deps_npm(self.app, self.VERROU)
        manque = t("Mobile app npm dependencies not installed: no node_modules")
        with mock.patch.object(todo_etat, "lignes_versions", return_value=[]):
            ligne = next(x for x in todo_etat.bilan(self.racine) if manque in x)
            self.assertTrue(
                ligne.endswith(f"→ {t('Healthcheck')} › {t(INSTALLER_DEPS)}")
            )
            poser_deps_npm(self.app, self.VERROU, self.INSTALLES)
            self.assertIn(
                f"{todo_etat.OK} {t('Mobile app npm dependencies match the lock')}",
                todo_etat.bilan(self.racine),
            )


class Terminal:
    def __init__(self, tty):
        self.tty = tty

    def isatty(self):
        return self.tty


class TestSurveillanceAuDemarrage(unittest.TestCase):
    """La question « Régénérer la surveillance ? » du bilan d'ouverture :
    la copie sous un XDG_DATA_HOME temporaire, sa péremption remplacée."""

    def setUp(self):
        from script.todo import system_watch_copie, system_watch_service

        self.copie_mod = system_watch_copie
        self.tmp = tempfile.mkdtemp(prefix="todo_etat_watch_")
        self.addCleanup(shutil.rmtree, self.tmp)
        self.env = {
            "HOME": self.tmp,
            "XDG_DATA_HOME": os.path.join(self.tmp, "data"),
            "XDG_CONFIG_HOME": os.path.join(self.tmp, "config"),
        }
        self.chemins = system_watch_service.chemins(self.env)
        self.copie = self.chemins["copie"]
        self.regenerer = mock.Mock(return_value=True)
        self.vus = []

    def poser_copie(self, unites=("service", "timer")):
        """La copie, et les unités `unites` : la surveillance n'est
        installée qu'avec une unité (system_watch_service.installe)."""
        for piece in ("copie",) + tuple(unites):
            chemin = self.chemins[piece]
            os.makedirs(os.path.dirname(chemin), exist_ok=True)
            with open(chemin, "w") as fh:
                fh.write("# %s\n" % piece)

    def proposer(self, reponses=(), tty=True, perimee=True, **env):
        demander = mock.Mock(side_effect=list(reponses))
        with mock.patch.object(self.copie_mod, "perimee", return_value=perimee) as lue:
            rendu = todo_etat.proposer_surveillance(
                self.regenerer,
                environ={**self.env, **env},
                entree=Terminal(tty),
                demander=demander,
                sortie=self.vus.append,
            )
        return rendu, demander, lue

    def test_stale_and_yes_runs_the_regeneration(self):
        self.poser_copie()
        rendu, demander, _ = self.proposer(["o"])
        self.assertTrue(rendu)
        self.regenerer.assert_called_once_with()
        demander.assert_called_once()
        self.assertIn(t("Regenerate the watch? (y/N): "), demander.call_args.args[0])
        self.assertEqual(len(self.vus), 1)
        self.assertIn(t("Background watch out of date"), self.vus[0])

    def test_no_or_enter_changes_nothing(self):
        self.poser_copie()
        for reponse in ("n", ""):
            with self.subTest(reponse=reponse):
                rendu, _, _ = self.proposer([reponse])
                self.assertFalse(rendu)
        self.regenerer.assert_not_called()

    def test_eof_or_ctrl_c_changes_nothing(self):
        self.poser_copie()
        for erreur in (EOFError, KeyboardInterrupt):
            with self.subTest(erreur=erreur.__name__):
                rendu, _, _ = self.proposer([erreur()])
                self.assertFalse(rendu)
        self.regenerer.assert_not_called()

    def test_no_question_without_a_terminal_or_in_auto_mode(self):
        self.poser_copie()
        for options in ({"tty": False}, {"ERPLIBRE_AUTO_EXECUTE": "1"}):
            with self.subTest(**options):
                self.vus.clear()
                rendu, demander, _ = self.proposer(**options)
                self.assertFalse(rendu)
                demander.assert_not_called()
                # Le bilan le dit quand même.
                self.assertEqual(len(self.vus), 1)
        self.regenerer.assert_not_called()

    def test_a_copy_without_units_is_not_installed(self):
        self.poser_copie(unites=())
        rendu, demander, _ = self.proposer(["o"])
        self.assertFalse(rendu)
        demander.assert_not_called()
        self.assertEqual(self.vus, [])

    def test_an_up_to_date_copy_says_nothing(self):
        self.poser_copie()
        rendu, demander, lue = self.proposer(perimee=False)
        self.assertFalse(rendu)
        lue.assert_called_once()
        demander.assert_not_called()
        self.assertEqual(self.vus, [])

    def test_not_installed_reads_nothing_beyond_the_existence_test(self):
        # proposer_surveillance avale toute exception : une lecture interdite
        # ne se voit qu'aux appels enregistrés par les mocks, et à
        # surveillance_perimee appelée hors de ce filet.
        with (
            mock.patch("builtins.open", side_effect=AssertionError) as ouvrir,
            mock.patch("os.listdir", side_effect=AssertionError) as lister,
            mock.patch("subprocess.run", side_effect=AssertionError) as lancer,
            mock.patch.object(
                self.copie_mod, "sha_source", side_effect=AssertionError
            ) as sha,
        ):
            self.assertFalse(todo_etat.surveillance_perimee(self.env))
            rendu, demander, lue = self.proposer(["o"])
        self.assertFalse(rendu)
        for lecture in (ouvrir, lister, lancer, sha, lue, demander):
            lecture.assert_not_called()
        self.assertEqual(self.vus, [])

    def test_ctrl_c_during_the_probes_is_a_no(self):
        # Ctrl-C pendant la lecture de la copie, ou pendant les sondes de
        # la régénération (systemctl, journalctl, interpréteur), vaut
        # « non » : TODO s'ouvre quand même.
        self.poser_copie()
        with mock.patch.object(
            self.copie_mod, "perimee", side_effect=KeyboardInterrupt
        ):
            rendu = todo_etat.proposer_surveillance(
                self.regenerer,
                environ=self.env,
                entree=Terminal(True),
                demander=mock.Mock(side_effect=AssertionError),
                sortie=self.vus.append,
            )
        self.assertFalse(rendu)
        self.regenerer.assert_not_called()
        self.assertEqual(self.vus, [""])
        self.vus.clear()
        self.regenerer.side_effect = KeyboardInterrupt
        rendu, _, _ = self.proposer(["o"])
        self.assertFalse(rendu)
        self.regenerer.assert_called_once_with()
        self.assertEqual(self.vus[-1], "")

    def test_a_failing_check_never_blocks_the_opening(self):
        self.poser_copie()
        with mock.patch.object(self.copie_mod, "perimee", side_effect=RuntimeError):
            rendu = todo_etat.proposer_surveillance(
                self.regenerer,
                environ=self.env,
                entree=Terminal(True),
                demander=mock.Mock(side_effect=AssertionError),
                sortie=self.vus.append,
            )
        self.assertFalse(rendu)
        self.assertEqual(self.vus, [])


class TestOuvertureDuTodo(unittest.TestCase):
    def test_run_offers_the_regeneration_after_the_report(self):
        import sys

        sys.argv = ["todo.py"]
        from script.todo.todo import TODO

        obj = TODO.__new__(TODO)
        obj.config_file = mock.Mock()
        obj.config_file.get_logo_ascii_file_path.return_value = os.devnull
        ordre = mock.Mock()
        with (
            mock.patch.object(TODO, "_ask_language"),
            mock.patch.object(TODO, "_menu_header", return_value=""),
            mock.patch("script.todo.todo.click.prompt", return_value="0"),
            mock.patch("builtins.print"),
            mock.patch.object(todo_etat, "afficher", ordre.afficher),
            mock.patch.object(todo_etat, "proposer_surveillance", ordre.proposer),
        ):
            obj.run()
        self.assertEqual(
            [appel[0] for appel in ordre.mock_calls],
            ["afficher", "proposer"],
        )
        self.assertEqual(ordre.proposer.call_args.args[0], obj._system_watch_installer)


if __name__ == "__main__":
    unittest.main()
