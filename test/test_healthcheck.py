#!/usr/bin/env python3
# © 2026 TechnoLibre (http://www.technolibre.ca)
# License AGPL-3.0 or later (http://www.gnu.org/licenses/agpl)
"""Le healthcheck du TODO : portées, verdicts, commandes notées, sommaire."""

import ast
import json
import os
import shutil
import subprocess
import sys
import tempfile
import threading
import unittest
from pathlib import Path
from unittest import mock

from script.todo import healthcheck as h
from script.todo.todo_i18n import TRANSLATIONS, t

RACINE_DEPOT = Path(__file__).resolve().parent.parent
ENV_GIT = {
    "GIT_AUTHOR_NAME": "Essai",
    "GIT_AUTHOR_EMAIL": "essai@exemple.invalid",
    "GIT_COMMITTER_NAME": "Essai",
    "GIT_COMMITTER_EMAIL": "essai@exemple.invalid",
    "GIT_CONFIG_GLOBAL": os.devnull,
    "GIT_CONFIG_NOSYSTEM": "1",
}


def git(racine, *args, check=True):
    return subprocess.run(
        ["git", "-C", racine, *args],
        check=check,
        capture_output=True,
        text=True,
    )


def ecrire(racine, chemin, texte):
    complet = os.path.join(racine, chemin)
    os.makedirs(os.path.dirname(complet), exist_ok=True)
    with open(complet, "w", encoding="utf-8") as fh:
        fh.write(texte)


class TestCommandeBaseAmont(unittest.TestCase):
    """La commande qui recalcule une base amont retirée nomme les versions
    installées quand l'un des fichiers touchés est le leur."""

    def setUp(self):
        self.racine = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.racine, True)
        with open(os.path.join(self.racine, ".odoo-version"), "w") as fh:
            fh.write("18.0\n")

    def test_the_active_version_needs_no_flag(self):
        changes = {"manifest/git_manifest_odoo18.0.xml": ["a"]}
        self.assertEqual(
            h.commande_base_amont(self.racine, changes, ["a"]),
            "make repo_freeze UPSTREAM=1",
        )

    def test_an_installed_version_adds_all_versions(self):
        changes = {
            "manifest/git_manifest_odoo18.0.xml": ["a"],
            "manifest/git_manifest_odoo17.0.xml": ["b"],
        }
        self.assertEqual(
            h.commande_base_amont(self.racine, changes, ["b"]),
            "make repo_freeze UPSTREAM=1 ALL_VERSIONS=1",
        )
        self.assertEqual(
            h.commande_base_amont(self.racine, changes, ["a"]),
            "make repo_freeze UPSTREAM=1",
        )


class TestChemin(unittest.TestCase):
    def test_lines_of_each_kind(self):
        cas = {
            "1 .M N... 100644 100644 100644 a b chemin avec espace.py": (
                ".M",
                "chemin avec espace.py",
            ),
            "2 R. N... 100644 100644 100644 a b R100 neuf.py\tvieux.py": (
                "R.",
                "neuf.py",
            ),
            "u UU N... 100644 100644 100644 100644 a b c conflit.py": (
                "UU",
                "conflit.py",
            ),
            "? nouveau fichier.txt": ("??", "nouveau fichier.txt"),
        }
        for ligne, attendu in cas.items():
            with self.subTest(ligne=ligne):
                self.assertEqual(h.chemin_status(ligne), attendu)


class TestAccord(unittest.TestCase):
    """« n <nom> » : singulier pour 1, et pour 0 en français seulement."""

    def compter(self, langue, n):
        # `_compte` choisit la forme, `t` la traduit : les deux lisent la
        # langue, chacun par son propre nom.
        accord = mock.patch.object(h, "get_lang", return_value=langue)
        traduction = mock.patch("script.todo.todo_i18n.get_lang", return_value=langue)
        with accord, traduction:
            return h._compte(n, "unpushed commit", "unpushed commits")

    def test_french_puts_zero_and_one_in_the_singular(self):
        self.assertEqual(self.compter("fr", 0), "0 commit non poussé")
        self.assertEqual(self.compter("fr", 1), "1 commit non poussé")
        self.assertEqual(self.compter("fr", 2), "2 commits non poussés")

    def test_english_puts_only_one_in_the_singular(self):
        self.assertEqual(self.compter("en", 0), "0 unpushed commits")
        self.assertEqual(self.compter("en", 1), "1 unpushed commit")
        self.assertEqual(self.compter("en", 2), "2 unpushed commits")

    def accorder(self, langue, n, singulier, pluriel):
        accord = mock.patch.object(h, "get_lang", return_value=langue)
        traduction = mock.patch("script.todo.todo_i18n.get_lang", return_value=langue)
        with accord, traduction:
            return h._compte(n, singulier, pluriel)

    def test_venv_counts_agree_in_french(self):
        cas = {
            ("obsolete (one)", "obsolete"): ("obsolète", "obsolètes"),
            ("unreadable (one)", "unreadable"): ("illisible", "illisibles"),
            ("not examined (one)", "not examined"): (
                "non examiné",
                "non examinés",
            ),
            ("difference", "differences"): ("écart", "écarts"),
            ("file to reformat", "files to reformat"): (
                "fichier à reformater",
                "fichiers à reformater",
            ),
            (
                "repository is not on its freeze in the local manifest.",
                "repositories are not on their freeze in the local manifest.",
            ): (
                "dépôt n'est pas sur son gel dans le manifeste local.",
                "dépôts ne sont pas sur leur gel dans le manifeste local.",
            ),
        }
        for (singulier, pluriel), (un, plusieurs) in cas.items():
            with self.subTest(singulier=singulier):
                for n, nom in ((0, un), (1, un), (2, plusieurs)):
                    self.assertEqual(
                        self.accorder("fr", n, singulier, pluriel),
                        f"{n} {nom}",
                    )

    def test_one_repository_off_its_freeze_is_singular(self):
        lignes = []
        h._regenerer_manifeste(
            h.Contexte(tempfile.gettempdir()),
            [{"path": "A/x"}],
            demander=lambda _q: "n",
            sortie=lignes.append,
            en_danger=lambda: [],
        )
        self.assertIn(
            "1 " + t("repository is not on its freeze in the local manifest."),
            lignes,
        )

    def test_the_marker_of_one_unpushed_commit_is_singular(self):
        with mock.patch.object(h.todo_couleur, "orange", lambda x: x):
            self.assertEqual(h._marque_non_pousses(1), f" · 1 {t('unpushed commit')}")


@unittest.skipUnless(shutil.which("git"), "git absent")
class DepotJetable(unittest.TestCase):
    """Un dépôt « master » avec un commit, isolé de la config du compte."""

    def setUp(self):
        env = mock.patch.dict(os.environ, ENV_GIT)
        env.start()
        self.addCleanup(env.stop)
        self.racine = tempfile.mkdtemp(prefix="healthcheck_")
        self.addCleanup(shutil.rmtree, self.racine)
        git(self.racine, "init", "-q", "-b", "master")
        ecrire(self.racine, "a.py", "x = 1\n")
        ecrire(self.racine, "b.py", "y = 2\n")
        git(self.racine, "add", ".")
        git(self.racine, "commit", "-q", "-m", "init")

    def ctx(self, **kw):
        ctx = h.Contexte(self.racine, **kw)
        ctx.commencer()
        return ctx


class TestPorteeFichiers(DepotJetable):
    def test_uncommitted_takes_modified_and_new_not_deleted(self):
        ecrire(self.racine, "a.py", "x = 3\n")
        ecrire(self.racine, "neuf.py", "z = 1\n")
        os.remove(os.path.join(self.racine, "b.py"))
        fichiers, raison = self.ctx().fichiers(".", None)
        self.assertIsNone(raison)
        self.assertEqual(sorted(fichiers), ["a.py", "neuf.py"])

    def test_since_master_adds_the_branch_commits(self):
        git(self.racine, "switch", "-q", "-c", "dev/essai")
        ecrire(self.racine, "c.py", "c = 1\n")
        git(self.racine, "add", "c.py")
        git(self.racine, "commit", "-q", "-m", "c")
        ecrire(self.racine, "a.py", "x = 3\n")
        ctx = self.ctx(fichiers=h.FICHIERS_DEPUIS_BASE)
        fichiers, _ = ctx.fichiers(".", None)
        self.assertEqual(sorted(fichiers), ["a.py", "c.py"])
        # La commande notée est celle qu'on peut relancer telle quelle.
        self.assertIn("git -C . merge-base master HEAD", ctx.commandes())

    def test_since_master_without_master_says_why(self):
        git(self.racine, "branch", "-m", "master", "principal")
        fichiers, raison = self.ctx(fichiers=h.FICHIERS_DEPUIS_BASE).fichiers(".", None)
        self.assertIsNone(fichiers)
        self.assertIn("master", raison)

    def test_every_tracked_file(self):
        fichiers, _ = self.ctx(fichiers=h.FICHIERS_TOUS).fichiers(".", None)
        self.assertEqual(sorted(fichiers), ["a.py", "b.py"])


class TestVerificationsGit(DepotJetable):
    def test_clean_repository(self):
        ctx = self.ctx()
        self.assertEqual(h.verifier_non_commites(ctx).statut, h.OK)
        self.assertEqual(h.verifier_conflits(ctx).statut, h.OK)

    def test_uncommitted_files_warn_and_name_the_files(self):
        ecrire(self.racine, "a.py", "x = 3\n")
        resultat = h.executer(self.ctx(), h.verifier_non_commites)
        self.assertEqual(resultat.statut, h.ALERTE)
        self.assertIn("   .M a.py", resultat.details)
        self.assertIn(
            "git -C . status --porcelain=v2 --untracked-files=normal",
            resultat.commandes,
        )

    def test_a_merge_conflict_fails(self):
        git(self.racine, "switch", "-q", "-c", "autre")
        ecrire(self.racine, "a.py", "x = 'autre'\n")
        git(self.racine, "commit", "-q", "-am", "autre")
        git(self.racine, "switch", "-q", "master")
        ecrire(self.racine, "a.py", "x = 'master'\n")
        git(self.racine, "commit", "-q", "-am", "master")
        git(self.racine, "merge", "autre", check=False)
        resultat = h.verifier_conflits(self.ctx())
        self.assertEqual(resultat.statut, h.ECHEC)
        self.assertTrue(any("merge" in d for d in resultat.details))
        self.assertIn("   a.py", resultat.details)

    def test_unpushed_commits_against_the_known_remote_refs(self):
        distant = tempfile.mkdtemp(prefix="healthcheck_distant_")
        self.addCleanup(shutil.rmtree, distant)
        git(distant, "init", "-q", "--bare")
        git(self.racine, "remote", "add", "origin", distant)
        git(self.racine, "push", "-q", "-u", "origin", "master")
        self.assertEqual(h.verifier_non_pousses(self.ctx()).statut, h.OK)

        git(self.racine, "commit", "-q", "--allow-empty", "-m", "local")
        git(self.racine, "switch", "-q", "-c", "dev/seule")
        git(self.racine, "commit", "-q", "--allow-empty", "-m", "seule")
        resultat = h.verifier_non_pousses(self.ctx())
        self.assertEqual(resultat.statut, h.ALERTE)
        self.assertIn(f"ERPLibre : master +1 {t('commit')}", resultat.details)
        self.assertTrue(
            any(
                d.startswith(f"ERPLibre : dev/seule +2 {t('commits')}")
                for d in resultat.details
            )
        )


class TestFormatage(DepotJetable):
    def test_each_context_gets_the_formatters_of_make_format(self):
        ecrire(self.racine, "script/outil.py", "a=1\n")
        ecrire(self.racine, "odoo18.0/addons/depot/m/models.py", "b=1\n")
        appels = []

        def lancer(args, cwd=None, forme=None, delai=None, env=None):
            appels.append(args)
            sortie = ""
            if args[1].endswith("format_addon.py"):
                sortie = (
                    "odoo18.0/addons/depot : m/models.py à reformater "
                    "(ruff 0.6.8, mise en page)\n"
                )
            return subprocess.CompletedProcess(args, 1, sortie, "")

        ctx = self.ctx()
        with (
            mock.patch.object(ctx, "outil", side_effect=lambda n: f"/bin/{n}"),
            mock.patch.object(h.Contexte, "lancer", side_effect=lancer),
        ):
            # Le relevé des fichiers passe par git, que lancer remplace :
            # la portée se donne donc ici directement.
            with mock.patch.object(
                ctx,
                "fichiers",
                return_value=(
                    ["script/outil.py", "odoo18.0/addons/depot/m/models.py"],
                    None,
                ),
            ):
                resultat = h.verifier_formatage(ctx)
        par_outil = {a[0]: a for a in appels}
        addon = par_outil["/bin/python"]
        self.assertTrue(addon[1].endswith(h.FORMAT_ADDON))
        # Une vérification à sec : rien ne s'écrit, rien ne s'installe.
        self.assertIn("--check", addon)
        self.assertIn("--sans-installation", addon)
        self.assertIn("odoo18.0/addons/depot/m/models.py", addon)
        self.assertNotIn("script/outil.py", addon)
        self.assertIn("script/outil.py", par_outil["/bin/ruff"])
        verification_imports = next(
            a for a in appels if a[0] == "/bin/ruff" and "check" in a
        )
        self.assertIn("concise", verification_imports)
        self.assertNotIn("odoo18.0/addons/depot/m/models.py", par_outil["/bin/ruff"])
        self.assertEqual(resultat.statut, h.ALERTE)
        self.assertIn("ruff : odoo18.0/addons/depot/m/models.py", resultat.details)
        # Le nom s'accorde au nombre de fichiers à reformater, pas au total.
        self.assertEqual(resultat.resume, f"1 / 2 {t('file to reformat')}")

    def test_the_odoo_core_goes_to_format_addon(self):
        """Le cœur odoo<v>/odoo, addons compris, est jugé par
        format_addon.py, qui ne le formate jamais, et non par le ruff de
        l'outillage."""
        coeur = [
            "odoo18.0/odoo/odoo/tools/x.py",
            "odoo18.0/odoo/addons/base/y.py",
        ]
        appels = []

        def lancer(args, cwd=None, forme=None, delai=None, env=None):
            appels.append(args)
            return subprocess.CompletedProcess(args, 0, "", "")

        ctx = self.ctx()
        with (
            mock.patch.object(ctx, "outil", side_effect=lambda n: f"/bin/{n}"),
            mock.patch.object(h.Contexte, "lancer", side_effect=lancer),
            mock.patch.object(ctx, "fichiers", return_value=(coeur, None)),
        ):
            h.verifier_formatage(ctx)
        self.assertEqual([a[0] for a in appels], ["/bin/python"])
        for chemin in coeur:
            self.assertIn(chemin, appels[0])

    def test_a_separate_repository_goes_to_format_addon(self):
        """En portée « tous dépôts », le Python d'un dépôt séparé, que
        .ruff.toml exclut, est jugé par format_addon.py : ruff --force-exclude
        l'écarterait en silence, et il compterait vérifié sans l'être."""
        appels = []

        def lancer(args, cwd=None, forme=None, delai=None, env=None):
            appels.append(args)
            return subprocess.CompletedProcess(args, 0, "", "")

        def fichiers(depot, _attrs):
            return (["script/outil.py"] if depot == "." else ["jeu/a.py"]), None

        ctx = self.ctx()
        with (
            mock.patch.object(ctx, "outil", side_effect=lambda n: f"/bin/{n}"),
            mock.patch.object(h.Contexte, "lancer", side_effect=lancer),
            mock.patch.object(
                ctx,
                "depots",
                return_value=[(".", None), ("script/stream_deck/deck", {})],
            ),
            mock.patch.object(ctx, "fichiers", side_effect=fichiers),
        ):
            resultat = h.verifier_formatage(ctx)
        par_outil = {}
        for args in appels:
            par_outil.setdefault(args[0], []).extend(args)
        self.assertIn("script/stream_deck/deck/jeu/a.py", par_outil["/bin/python"])
        self.assertIn("--sans-installation", par_outil["/bin/python"])
        self.assertNotIn("script/stream_deck/deck/jeu/a.py", par_outil["/bin/ruff"])
        self.assertIn("script/outil.py", par_outil["/bin/ruff"])
        self.assertEqual(resultat.statut, h.OK)

    def test_files_format_addon_did_not_examine_are_not_counted_checked(self):
        """Un dépôt séparé sans norme déclarée : format_addon.py n'y juge
        que les lignes modifiées, et un fichier commité n'est vu par aucun
        outil. Il est dit non examiné, et non compté vérifié."""
        ligne = (
            "script/stream_deck/games : 1 fichier(s) non examiné(s) : aucune "
            "ligne modifiée, et leur norme ne juge que les lignes modifiées"
        )

        def lancer(args, cwd=None, forme=None, delai=None, env=None):
            sortie = ligne + "\n" if args[0] == "/bin/python" else ""
            return subprocess.CompletedProcess(args, 0, sortie, "")

        def fichiers(depot, _attrs):
            return (["script/outil.py"] if depot == "." else ["jeu.py"]), None

        ctx = self.ctx()
        with (
            mock.patch.object(ctx, "outil", side_effect=lambda n: f"/bin/{n}"),
            mock.patch.object(h.Contexte, "lancer", side_effect=lancer),
            mock.patch.object(
                ctx,
                "depots",
                return_value=[(".", None), ("script/stream_deck/games", {})],
            ),
            mock.patch.object(ctx, "fichiers", side_effect=fichiers),
        ):
            resultat = h.verifier_formatage(ctx)
        self.assertEqual(resultat.statut, h.OK)
        self.assertEqual(
            resultat.resume,
            f"1 {h.t('file checked')}, 1 {h.t('not examined (one)')}",
        )
        self.assertIn(ligne, resultat.details)

    def test_an_addon_zone_left_out_is_reported(self):
        """format_addon.py rend 2 (outil absent de son cache) : son
        message, qui donne la commande d'installation, est relayé."""
        ecrire(self.racine, "odoo18.0/addons/depot/m/models.py", "b=1\n")
        message = (
            "odoo18.0/addons/depot : ruff 0.8.1 absent du cache, "
            "installation désactivée ; zone . ignorée. Pour installer "
            "ruff 0.8.1 : python3 -m venv /cache/ruff-0.8.1"
        )

        def lancer(args, cwd=None, forme=None, delai=None, env=None):
            return subprocess.CompletedProcess(args, 2, "", message + "\n")

        ctx = self.ctx()
        with (
            mock.patch.object(ctx, "outil", side_effect=lambda n: f"/bin/{n}"),
            mock.patch.object(h.Contexte, "lancer", side_effect=lancer),
            mock.patch.object(
                ctx,
                "fichiers",
                return_value=(["odoo18.0/addons/depot/m/models.py"], None),
            ),
        ):
            resultat = h.verifier_formatage(ctx)
        self.assertEqual(resultat.statut, h.ALERTE)
        self.assertIn(message, resultat.details)

    def test_reported_paths_per_tool(self):
        def sortie(texte):
            return subprocess.CompletedProcess([], 1, "", texte)

        self.assertEqual(
            h.fichiers_fautifs("ruff", sortie("Would reformat: script/x.py\n"), "/r"),
            ["script/x.py"],
        )
        self.assertEqual(
            h.addons_fautifs(
                subprocess.CompletedProcess(
                    [],
                    1,
                    "odoo18.0/addons/d : m/a.py à reformater "
                    "(isort 5.13.2, imports)\n"
                    "/r/odoo18.0/addons/d : m/a.py à reformater "
                    "(black 24.4.2, mise en page)\n"
                    "odoo18.0/addons/d (ruff 0.6.8) :\n",
                    "",
                ),
                "/r",
            ),
            {"odoo18.0/addons/d/m/a.py": {"isort", "black"}},
        )
        self.assertEqual(
            h.fichiers_fautifs(
                "ruff",
                subprocess.CompletedProcess(
                    [], 1, "script/y.py:1:1: I001 [*] Import block\n", ""
                ),
                "/r",
            ),
            ["script/y.py"],
        )
        self.assertEqual(
            h.fichiers_fautifs(
                "ruff",
                sortie("script/z.py:1:6: unformatted: File would be reformatted\n"),
                "/r",
            ),
            ["script/z.py"],
        )

    def test_a_badly_formatted_tooling_file_is_found_by_real_ruff(self):
        """Le ruff de .venv.erplibre, lancé avec les options de la
        vérification : sa sortie désigne bien le fichier à reformater."""
        ruff = RACINE_DEPOT / ".venv.erplibre" / "bin" / "ruff"
        if not os.access(ruff, os.X_OK):
            self.skipTest("ruff absent de .venv.erplibre")
        ecrire(self.racine, "script/x.py", 'x = {  "a":1 }\n')
        ctx = self.ctx()
        with (
            mock.patch.object(
                ctx,
                "outil",
                side_effect=lambda n: str(ruff) if n == "ruff" else None,
            ),
            mock.patch.object(ctx, "fichiers", return_value=(["script/x.py"], None)),
        ):
            resultat = h.verifier_formatage(ctx)
        self.assertEqual(resultat.statut, h.ALERTE, resultat.details)
        self.assertIn("ruff : script/x.py", resultat.details)

    def test_nothing_in_scope_is_fine(self):
        self.assertEqual(h.verifier_formatage(self.ctx()).statut, h.OK)


@unittest.skipUnless(
    os.access(RACINE_DEPOT / ".venv.erplibre" / "bin" / "mmg", os.X_OK),
    "mmg absent",
)
class TestDocs(DepotJetable):
    BASE = (
        "<!---------------------------->\n"
        "<!-- multilingual suffix: en, fr -->\n"
        "<!-- no suffix: en -->\n"
        "<!---------------------------->\n\n"
        "<!-- [en] -->\n# Title\n\n<!-- [fr] -->\n# Titre\n"
    )

    def ctx(self, **kw):
        ctx = super().ctx(**kw)
        mmg = str(RACINE_DEPOT / ".venv.erplibre" / "bin" / "mmg")
        ctx.outil = lambda nom: mmg if nom == "mmg" else None
        return ctx

    def test_a_stale_generated_file_is_reported_then_cleared(self):
        ecrire(self.racine, "doc/X.base.md", self.BASE)
        ecrire(self.racine, "doc/X.md", "vieux\n")
        ecrire(self.racine, "doc/X.fr.md", "vieux\n")
        resultat = h.verifier_docs(self.ctx())
        self.assertEqual(resultat.statut, h.ALERTE)
        self.assertEqual(resultat.details, ["doc/X.md", "doc/X.fr.md"])
        # Le checkout n'est pas touché par la vérification.
        with open(os.path.join(self.racine, "doc/X.md")) as fh:
            self.assertEqual(fh.read(), "vieux\n")

        subprocess.run(
            [self.ctx().outil("mmg"), "--yes", "doc/X.base.md"],
            cwd=self.racine,
            capture_output=True,
            check=True,
        )
        self.assertEqual(h.verifier_docs(self.ctx()).statut, h.OK)


class TestEnvironnement(unittest.TestCase):
    def ctx_df(self, libre_ko):
        ctx = h.Contexte(tempfile.gettempdir())
        sortie = (
            "Filesystem 1024-blocks Used Available Capacity Mounted on\n"
            f"/dev/x 100 1 {libre_ko} 1% /\n"
        )
        ctx.lancer = lambda *a, **k: subprocess.CompletedProcess([], 0, sortie, "")
        return ctx

    def test_disk_thresholds(self):
        gio = 1024**2
        self.assertEqual(h.verifier_disque(self.ctx_df(20 * gio)).statut, h.OK)
        self.assertEqual(h.verifier_disque(self.ctx_df(3 * gio)).statut, h.ALERTE)
        self.assertEqual(h.verifier_disque(self.ctx_df(gio // 2)).statut, h.ECHEC)

    def test_a_stopped_odoo_is_information_not_a_fault(self):
        ctx = h.Contexte(tempfile.gettempdir())
        with mock.patch.object(h, "_port_ouvert", return_value=False):
            self.assertEqual(h.verifier_odoo(ctx).statut, h.INFO)


class TestCacheQemu(unittest.TestCase):
    """La version du cache QEMU installé face à celle de son code, avec un
    faux binaire qui annonce la version voulue."""

    def setUp(self):
        self.racine = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.racine)
        self.binaire = os.path.join(self.racine, "erplibre_go_qemu_cache")
        patch = mock.patch.object(h, "CACHE_QEMU_BINAIRE", self.binaire)
        patch.start()
        self.addCleanup(patch.stop)
        self.code("0.2.18")

    def code(self, version):
        dossier = os.path.join(self.racine, "script", "qemu_cache")
        os.makedirs(dossier, exist_ok=True)
        with open(os.path.join(dossier, "main.go"), "w") as fh:
            fh.write(f'package main\n\nconst version = "{version}"\n')

    def installer(self, sortie, code=0):
        with open(self.binaire, "w") as fh:
            fh.write(f"#!/bin/sh\necho '{sortie}'\nexit {code}\n")
        os.chmod(self.binaire, 0o755)

    def verifier(self):
        return h.verifier_cache_qemu(h.Contexte(self.racine))

    def test_it_is_one_of_the_environment_checks(self):
        self.assertIn(("environnement", h.verifier_cache_qemu), h.VERIFICATIONS)

    def test_an_absent_cache_is_information_not_a_fault(self):
        resultat = self.verifier()
        self.assertEqual(h.INFO, resultat.statut)
        self.assertIn("0.2.18", resultat.resume)

    def test_the_version_of_the_code_is_ok(self):
        self.installer("erplibre_go_qemu_cache 0.2.18")
        resultat = self.verifier()
        self.assertEqual(h.OK, resultat.statut)
        self.assertEqual("0.2.18", resultat.resume)

    def test_an_older_binary_is_an_alert_naming_the_rebuild(self):
        """0.2.9 est plus ancien que 0.2.18 : la comparaison est numérique,
        pas celle de deux chaînes."""
        self.installer("erplibre_go_qemu_cache 0.2.9")
        resultat = self.verifier()
        self.assertEqual(h.ALERTE, resultat.statut)
        self.assertIn("0.2.9", resultat.resume)
        self.assertIn("0.2.18", resultat.resume)
        (resolution,) = resultat.resolutions
        self.assertTrue(resolution.actionnable)
        self.assertEqual(h.CACHE_QEMU, resolution.cle)
        self.assertIn("0.2.9 → 0.2.18", resolution.libelle)
        self.assertEqual(
            [
                t(
                    "Execute › Deploy › QEMU cache › Cache - Install or"
                    " reinstall builds the binary from the code of this"
                    " checkout and puts it in place, with sudo; the service"
                    " then runs the version of the code."
                )
            ],
            resolution.lignes,
        )

    def test_its_resolution_runs_the_install_of_todo(self):
        """L'entrée du menu Résolution lance la même installation que
        Déployer › Cache QEMU › Installer ou réinstaller, qui pose ses
        propres questions."""
        self.installer("erplibre_go_qemu_cache 0.2.9")
        (resolution,) = self.verifier().resolutions
        rebatir = mock.Mock()
        change = h.executer_resolution(
            h.Contexte(self.racine),
            resolution,
            demander=lambda _q: self.fail("no question of its own"),
            sortie=lambda _l: None,
            rebatir_cache_qemu=rebatir,
        )
        rebatir.assert_called_once_with()
        self.assertTrue(change)

    def test_without_the_install_its_resolution_changes_nothing(self):
        self.installer("erplibre_go_qemu_cache 0.2.9")
        (resolution,) = self.verifier().resolutions
        lignes = []
        change = h.executer_resolution(
            h.Contexte(self.racine), resolution, sortie=lignes.append
        )
        self.assertFalse(change)
        self.assertEqual([t("Nothing changed.")], lignes)

    def test_a_newer_binary_is_information(self):
        self.installer("erplibre_go_qemu_cache 0.3.0")
        resultat = self.verifier()
        self.assertEqual(h.INFO, resultat.statut)
        self.assertEqual([], resultat.resolutions)

    def test_an_unreadable_answer_is_an_alert(self):
        for sortie, code in (("no version here", 0), ("0.2.18", 2)):
            with self.subTest(sortie=sortie, code=code):
                self.installer(sortie, code)
                self.assertEqual(h.ALERTE, self.verifier().statut)

    def test_a_code_without_version_skips_the_check(self):
        self.code("x")
        self.installer("erplibre_go_qemu_cache 0.2.18")
        self.assertEqual(h.SAUTE, self.verifier().statut)

    def test_the_checkout_reads_its_own_version(self):
        """Le vrai main.go du dépôt porte une version que la règle lit."""
        racine = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
        with open(os.path.join(racine, h.CACHE_QEMU_SOURCE)) as fh:
            self.assertRegex(fh.read(), h._VERSION_GO)


def correctives(resultat):
    """Les résolutions de `resultat` sans les permanentes : « Ouvrir
    terminaux sur (…) » accompagne tout dépôt en avance, et les tests qui
    portent sur les corrections du gel la mettent de côté."""
    return [r for r in resultat.resolutions if not r.permanente]


class TestManifeste(unittest.TestCase):
    """« Addons face au manifeste » sur une sortie de `repo_state` simulée."""

    def setUp(self):
        # Texte nu par défaut, que la suite tourne dans un terminal ou non ;
        # un test qui veut la couleur la rallume par son propre patch.
        sans_couleur = mock.patch.object(
            h.todo_couleur, "couleurs_actives", return_value=False
        )
        sans_couleur.start()
        self.addCleanup(sans_couleur.stop)

    def ctx_snapshot(self, depots, sales=(), mode=None):
        """Un Contexte dont `repo_state snapshot` rend `depots`, dans le
        mode `mode` du checkout, et dont `git status` dit modifiés les
        chemins de `sales`."""
        ctx = h.Contexte(tempfile.gettempdir())
        sortie = json.dumps({"local_manifest": True, "mode": mode, "repos": depots})

        def lancer(args, *a, **k):
            if "status" in args:
                chemin = args[args.index("-C") + 1]
                modifie = " M x.py\n" if chemin in sales else ""
                return subprocess.CompletedProcess(args, 0, modifie, "")
            return subprocess.CompletedProcess(args, 0, sortie, "")

        ctx.lancer = lancer
        return ctx

    def test_resolutions_by_kind_of_gap(self):
        def ecart(alignement):
            return {"ahead": None, "behind": None, "alignment": alignement}

        resultat = h.verifier_manifeste(
            self.ctx_snapshot(
                [
                    self.depot("A/retard", "b" * 40, ecart("en_retard")),
                    self.depot("A/introuvable", "c" * 40, ecart("introuvable")),
                    self.depot("A/avance", "d" * 40, ecart("en_avance")),
                    self.depot("A/decale", "e" * 40, ecart("decale")),
                    self.depot("A/sale", "f" * 40, ecart("en_retard")),
                    self.depot("A/gel", "a" * 40, ecart("conforme")),
                ],
                sales={"A/sale"},
            )
        )
        par_cle = {r.cle: r for r in resultat.resolutions}
        remettre = par_cle[h.freeze_resolution.REMETTRE]
        self.assertEqual(
            [d["path"] for d in remettre.depots], ["A/retard", "A/introuvable"]
        )
        self.assertIn("2", remettre.libelle)
        # Son icône n'est pas celle de « Passer en production » (📌), qu'elle
        # côtoie dans le même menu, et la première ligne dit que le
        # manifeste local reste tel quel.
        self.assertTrue(remettre.libelle.startswith("📍 "))
        self.assertIn(
            t(
                "Moves these clones only: the local manifest is not updated, so the next sync puts them back on what it targets; Switch to production updates it."
            ),
            remettre.lignes[0],
        )
        self.assertEqual(
            [d["path"] for d in par_cle[h.freeze_resolution.MAJ_GEL].depots],
            ["A/avance"],
        )
        # Le dépôt modifié ne se voit offrir que de montrer ses fichiers ;
        # l'écart dans les deux sens ne fait qu'expliquer.
        voir = par_cle[h.VOIR_MODIFS]
        self.assertEqual([d["path"] for d in voir.depots], ["A/sale"])
        self.assertTrue(voir.libelle.startswith("📝 "))
        self.assertIn("A/sale", "\n".join(voir.lignes))
        (explication,) = [r for r in resultat.resolutions if not r.actionnable]
        self.assertIn(
            "git -C A/decale log --oneline --left-right",
            "\n".join(explication.lignes),
        )
        self.assertNotIn("A/sale", "\n".join(remettre.lignes))

    def test_a_repository_without_freeze_is_proposed_a_first_one(self):
        """Dans un checkout gelé, un clone sans gel est proposé à « mettre
        à jour le gel avec HEAD », sans changer le statut de la
        vérification."""
        gele = self.depot(
            "A/gel",
            "a" * 40,
            {"ahead": 0, "behind": 0, "alignment": "conforme"},
        )
        sans = self.depot("A/sans_gel")
        resultat = h.verifier_manifeste(self.ctx_snapshot([gele, sans], mode="frozen"))
        self.assertEqual(resultat.statut, h.OK)
        (maj,) = resultat.resolutions
        self.assertEqual(maj.cle, h.freeze_resolution.MAJ_GEL)
        self.assertEqual([d["path"] for d in maj.depots], ["A/sans_gel"])
        self.assertIn(f"   A/sans_gel — {t('no freeze yet')}", maj.lignes)

    def test_branch_mode_proposes_no_first_freeze(self):
        """En mode branches, un clone sans gel suit sa branche : rien n'est
        proposé, même quand d'autres dépôts portent un gel, comme les
        fragments communs aux versions."""
        gele = self.depot(
            "A/gel",
            "a" * 40,
            {"ahead": 0, "behind": 0, "alignment": "conforme"},
        )
        sans = self.depot("A/sans_gel")
        for mode in ("branches", None):
            with self.subTest(mode=mode):
                resultat = h.verifier_manifeste(
                    self.ctx_snapshot([gele, sans], mode=mode)
                )
                self.assertEqual(resultat.resolutions, [])

    def test_branch_mode_still_offers_the_other_resolutions(self):
        """Le mode branches n'écarte que SANS_GEL : un dépôt en retard sur
        son gel reste proposé à y être remis."""
        retard = self.depot(
            "A/retard",
            "b" * 40,
            {"ahead": 0, "behind": 2, "alignment": "en_retard"},
        )
        resultat = h.verifier_manifeste(
            self.ctx_snapshot([retard, self.depot("A/sans_gel")], mode="branches")
        )
        (remettre,) = resultat.resolutions
        self.assertEqual(remettre.cle, h.freeze_resolution.REMETTRE)
        self.assertEqual([d["path"] for d in remettre.depots], ["A/retard"])

    def test_no_resolution_when_every_repository_is_on_its_freeze(self):
        resultat = h.verifier_manifeste(
            self.ctx_snapshot(
                [
                    self.depot(
                        "A/gel",
                        "a" * 40,
                        {"ahead": 0, "behind": 0, "alignment": "conforme"},
                    )
                ]
            )
        )
        self.assertEqual(resultat.resolutions, [])

    def depot(self, chemin, gel=None, ecart=None):
        return {
            "path": chemin,
            "state": "conforme",
            "head": "a" * 40,
            "freeze_revision": gel,
            "freeze": ecart,
        }

    def test_a_repository_conforming_to_its_branch_but_off_its_freeze(self):
        resultat = h.verifier_manifeste(
            self.ctx_snapshot(
                [
                    self.depot(
                        "odoo18.0/addons/R_gel",
                        "a" * 40,
                        {"ahead": 0, "behind": 0, "alignment": "conforme"},
                    ),
                    self.depot("odoo18.0/addons/R_sans_gel"),
                    self.depot(
                        "odoo18.0/addons/R_retard",
                        "b" * 40,
                        {"ahead": 0, "behind": 2, "alignment": "en_retard"},
                    ),
                    self.depot(
                        "odoo18.0/addons/R_introuvable",
                        "c" * 40,
                        {
                            "ahead": None,
                            "behind": None,
                            "alignment": "introuvable",
                        },
                    ),
                ]
            )
        )
        self.assertEqual(resultat.statut, h.ALERTE)
        self.assertIn(f"2 {t('off the freeze')}", resultat.resume)
        self.assertEqual(len(resultat.details), 2)
        retard, introuvable = resultat.details
        self.assertIn("odoo18.0/addons/R_retard", retard)
        self.assertIn(t("behind the freeze"), retard)
        self.assertIn("(+0 −2)", retard)
        self.assertIn("odoo18.0/addons/R_introuvable", introuvable)
        self.assertIn(t("frozen commit missing from the clone"), introuvable)
        self.assertNotIn("(+", introuvable)

    def test_a_repository_whose_target_is_its_freeze_shows_once(self):
        depot = self.depot(
            "odoo18.0/addons/R_gele",
            "b" * 40,
            {"ahead": 0, "behind": 1, "alignment": "en_retard"},
        )
        depot.update(state="decale", target="b" * 40)
        resultat = h.verifier_manifeste(self.ctx_snapshot([depot]))
        self.assertEqual(resultat.statut, h.ALERTE)
        self.assertEqual(
            resultat.details,
            [f"decale_du_gel : odoo18.0/addons/R_gele · {t('freeze')} bbbbbbbbbb"],
        )
        self.assertNotIn(t("off the freeze"), resultat.resume)

    def test_ahead_of_a_target_that_is_the_freeze_names_the_frozen_commit(
        self,
    ):
        gel = "4250511" + "4" * 33
        depot = self.depot(
            "odoo18.0/addons/R_gele",
            gel,
            {"ahead": 6, "behind": 0, "alignment": "en_avance"},
        )
        depot.update(
            state="en_avance",
            target=gel.upper(),
            head="f" * 40,
            ahead=6,
            behind=0,
            branch="18.0",
        )
        conforme = self.depot("odoo18.0/addons/R_conforme")
        resultat = h.verifier_manifeste(self.ctx_snapshot([depot, conforme]))
        self.assertEqual(resultat.statut, h.ALERTE)
        self.assertEqual(
            resultat.details,
            [
                "en_avance_du_gel : odoo18.0/addons/R_gele (+6 −0)"
                f" · {t('freeze')} 4250511444 · HEAD 18.0"
            ],
        )
        self.assertEqual(resultat.resume, "1 conforme · 1 en_avance_du_gel")

    def test_ahead_of_a_branch_target_keeps_its_state_name(self):
        # Hors d'un checkout gelé, la cible est une branche : l'avance est
        # sur elle, pas sur le gel.
        depot = self.depot(
            "odoo18.0/addons/R_branche",
            "a" * 40,
            {"ahead": 2, "behind": 0, "alignment": "en_avance"},
        )
        depot.update(state="en_avance", target="c" * 40, ahead=2, behind=0)
        resultat = h.verifier_manifeste(self.ctx_snapshot([depot]))
        self.assertIn("en_avance : odoo18.0/addons/R_branche (+2 −0)", resultat.details)
        self.assertNotIn("du_gel", resultat.resume)

    def test_an_ahead_head_with_unpushed_commits_ends_in_orange(self):
        depot = self.depot("odoo18.0/addons/R_local")
        depot.update(
            state="en_avance",
            ahead=3,
            behind=0,
            branch="travail",
            head="e" * 40,
        )
        pousse = self.depot("odoo18.0/addons/R_pousse")
        pousse.update(state="en_avance", ahead=1, behind=0, head="f" * 40)
        ctx = self.ctx_snapshot([depot, pousse])
        snapshot = ctx.lancer

        def lancer(args, *a, **k):
            if "--remotes" in args:
                n = "3" if args[args.index("--count") + 1] == "e" * 40 else "0"
                return subprocess.CompletedProcess(args, 0, n + "\n", "")
            return snapshot(args, *a, **k)

        ctx.lancer = lancer
        resultat = h.verifier_manifeste(ctx)
        self.assertEqual(
            resultat.details,
            [
                "en_avance : odoo18.0/addons/R_local (+3 −0) · HEAD travail"
                f" · 3 {t('unpushed commits')}",
                "en_avance : odoo18.0/addons/R_pousse (+1 −0)",
            ],
        )
        with mock.patch.object(h.todo_couleur, "couleurs_actives", return_value=True):
            ligne = h.verifier_manifeste(ctx).details[0]
            marque = h.todo_couleur.orange(f"3 {t('unpushed commits')}")
        self.assertIn("\x1b[", marque)
        self.assertTrue(ligne.endswith(f" · {marque}"))

    def test_ahead_and_diverged_repositories_are_named_with_their_gap(self):
        avance = self.depot("odoo18.0/addons/R_avance")
        avance.update(state="en_avance", ahead=2, behind=0)
        decale = self.depot("odoo18.0/addons/R_decale")
        decale.update(state="decale", ahead=1, behind=3)
        resultat = h.verifier_manifeste(self.ctx_snapshot([avance, decale]))
        self.assertEqual(resultat.statut, h.ALERTE)
        self.assertEqual(
            resultat.details,
            [
                "en_avance : odoo18.0/addons/R_avance (+2 −0)",
                "decale : odoo18.0/addons/R_decale (+1 −3)",
            ],
        )

    def test_the_checked_out_branch_follows_the_line_in_powder_blue(self):
        avance = self.depot("odoo18.0/addons/R_avance")
        avance.update(state="en_avance", ahead=2, behind=0, branch="travail")
        detache = self.depot("odoo18.0/addons/R_detache")
        detache.update(state="en_avance", ahead=1, behind=0, branch=None)
        resultat = h.verifier_manifeste(self.ctx_snapshot([avance, detache]))
        self.assertEqual(
            resultat.details,
            [
                "en_avance : odoo18.0/addons/R_avance (+2 −0) · HEAD travail",
                "en_avance : odoo18.0/addons/R_detache (+1 −0)",
            ],
        )
        with mock.patch.object(h.todo_couleur, "couleurs_actives", return_value=True):
            resultat = h.verifier_manifeste(self.ctx_snapshot([avance]))
        (ligne,) = resultat.details
        self.assertIn(h.todo_couleur.bleu_poudre("HEAD travail"), ligne)
        self.assertIn("\x1b[", ligne)

    def ctx_gele(self, depots, mode="frozen"):
        ctx = h.Contexte(tempfile.gettempdir())
        ctx.snapshot = lambda: (
            {"local_manifest": True, "mode": mode, "repos": depots},
            "",
        )
        ctx.lancer = lambda args, *a, **k: subprocess.CompletedProcess(args, 0, "", "")
        return ctx

    def depot_perime(self):
        # La cible locale est l'ancien gel ; HEAD est sur le gel actuel.
        depot = self.depot(
            "odoo18.0/addons/R_perime",
            "b" * 40,
            {"ahead": 0, "behind": 0, "alignment": "conforme"},
        )
        depot.update(
            state="en_avance",
            revision="a" * 40,
            target="a" * 40,
            head="b" * 40,
            ahead=1,
            behind=0,
        )
        return depot

    def test_a_stale_local_manifest_is_named_not_counted_ahead(self):
        resultat = h.verifier_manifeste(self.ctx_gele([self.depot_perime()]))
        self.assertEqual(resultat.statut, h.ALERTE)
        self.assertIn(f"1 {t('stale local manifest')}", resultat.resume)
        self.assertNotIn("en_avance", resultat.resume)
        (ligne,) = resultat.details
        self.assertIn("odoo18.0/addons/R_perime", ligne)
        self.assertIn("aaaaaaaaaa", ligne)
        self.assertIn("bbbbbbbbbb", ligne)
        (resolution,) = resultat.resolutions
        self.assertEqual(resolution.cle, h.REGENERER)
        self.assertIn(h.COMMANDE_REGENERER, resolution.libelle)
        self.assertIn(
            t("📌 Switch to production: each repository on its frozen commit"),
            resolution.libelle,
        )

    def test_the_command_is_the_one_of_switch_to_production(self):
        # Le libellé promet la commande de Repo › Passer en production : les
        # deux ne doivent pas diverger.
        from script.todo import git_repo_menu
        from script.todo.todo import TODO

        todo = TODO.__new__(TODO)
        todo.execute = mock.Mock()
        todo.execute.exec_command_live.return_value = 0
        with (
            mock.patch.object(git_repo_menu, "gel_des_sources", lambda: (1, 1)),
            mock.patch.object(
                git_repo_menu.freeze_resolution,
                "depots_en_danger",
                return_value=[],
            ),
            mock.patch("builtins.print"),
        ):
            todo._git_repo_reconfigurer(freeze=True)
        (appel,) = todo.execute.exec_command_live.call_args_list
        self.assertTrue(appel.args[0].endswith(f"&& {h.COMMANDE_REGENERER}"))

    def test_a_branch_checkout_is_never_stale(self):
        depot = self.depot_perime()
        depot["revision"] = "18.0"
        resultat = h.verifier_manifeste(self.ctx_gele([depot], mode="branches"))
        self.assertNotIn(t("stale local manifest"), resultat.resume)
        self.assertIn("1 en_avance", resultat.resume)

    def depot_non_epingle(self):
        # Gelé dans manifest/, mais le manifeste local suit la branche.
        depot = self.depot(
            "odoo17.0/addons/R_branche",
            "a" * 40,
            {"ahead": 3, "behind": 0, "alignment": "en_avance"},
        )
        depot.update(revision="17.0", head="b" * 40)
        return depot

    def test_an_unpinned_frozen_repository_offers_production_first(self):
        """Un dépôt gelé que le manifeste local laisse sur sa branche se voit
        proposer « Passer en production » avant « Mettre à jour le gel »."""
        depot = self.depot_non_epingle()
        resultat = h.verifier_manifeste(self.ctx_gele([depot]))
        premiere, *autres = correctives(resultat)
        self.assertEqual(premiere.cle, h.REGENERER)
        self.assertEqual(premiere.depots, [depot])
        self.assertEqual(
            [r.cle for r in autres],
            [h.freeze_resolution.REMETTRE, h.freeze_resolution.MAJ_GEL],
        )

    def depot_branche_extraite(self):
        # Épinglé sur son gel, puis une branche extraite à la main.
        depot = self.depot(
            "odoo18.0/addons/R_extrait",
            "a" * 40,
            {"ahead": 2, "behind": 0, "alignment": "en_avance"},
        )
        depot.update(revision="a" * 40, head="b" * 40)
        return depot

    def test_a_frozen_repository_ahead_is_put_back_before_updating(self):
        """En checkout gelé, un dépôt en avance sur son gel se voit
        proposer d'y revenir avant d'avancer le gel."""
        depot = self.depot_branche_extraite()
        resultat = h.verifier_manifeste(self.ctx_gele([depot]))
        self.assertEqual(
            [r.cle for r in correctives(resultat)],
            [h.freeze_resolution.REMETTRE, h.freeze_resolution.MAJ_GEL],
        )
        self.assertEqual(correctives(resultat)[0].depots, [depot])

    def depot_decale(self, alignement="decale"):
        # Épinglé sur son gel, puis une branche de travail qui a divergé.
        depot = self.depot(
            "odoo18.0/addons/R_decale",
            "a" * 40,
            {"ahead": 2, "behind": 3, "alignment": alignement},
        )
        depot.update(revision="a" * 40, head="b" * 40)
        return depot

    def test_a_frozen_repository_diverged_is_offered_put_back(self):
        """En checkout gelé, un dépôt divergé de son gel se voit proposer
        d'y revenir, et garde la commande qui compare les deux côtés."""
        depot = self.depot_decale()
        resultat = h.verifier_manifeste(self.ctx_gele([depot]))
        remettre, comparer = correctives(resultat)
        self.assertEqual(remettre.cle, h.freeze_resolution.REMETTRE)
        self.assertEqual(remettre.depots, [depot])
        self.assertFalse(comparer.actionnable)
        self.assertEqual(
            comparer.lignes[0],
            t(
                "Diverged from their freeze, also offered in Put back on the freeze: HEAD and the freeze both carry commits, or the shallow clone hides the gap. Compare first with:"
            ),
        )
        texte = "\n".join(comparer.lignes)
        self.assertIn(
            "git -C odoo18.0/addons/R_decale log --oneline --left-right"
            " HEAD...aaaaaaaaaa",
            texte,
        )

    def test_a_branch_checkout_diverged_is_left_to_a_human(self):
        resultat = h.verifier_manifeste(
            self.ctx_gele([self.depot_decale()], mode="branches")
        )
        (comparer,) = correctives(resultat)
        self.assertFalse(comparer.actionnable)
        self.assertEqual(
            comparer.lignes[0],
            t(
                "To settle by hand: HEAD and the freeze both carry commits, or the shallow clone hides the gap. Compare with:"
            ),
        )

    def test_a_frozen_repository_undetermined_is_left_to_a_human(self):
        """Seul l'écart « decale » rejoint la remise au gel : un écart que
        le snapshot n'a pas su mesurer reste à trancher à la main."""
        resultat = h.verifier_manifeste(
            self.ctx_gele([self.depot_decale("indetermine")])
        )
        (comparer,) = correctives(resultat)
        self.assertFalse(comparer.actionnable)
        self.assertEqual(
            comparer.lignes[0],
            t(
                "To settle by hand: HEAD and the freeze both carry commits, or the shallow clone hides the gap. Compare with:"
            ),
        )

    def test_a_branch_checkout_ahead_only_updates_the_freeze(self):
        resultat = h.verifier_manifeste(
            self.ctx_gele([self.depot_branche_extraite()], mode="branches")
        )
        self.assertEqual(
            [r.cle for r in correctives(resultat)],
            [h.freeze_resolution.MAJ_GEL],
        )

    def test_an_unpinned_repository_on_its_freeze_offers_nothing(self):
        depot = self.depot_non_epingle()
        depot["freeze"] = {"ahead": 0, "behind": 0, "alignment": "conforme"}
        resultat = h.verifier_manifeste(self.ctx_gele([depot]))
        self.assertNotIn(h.REGENERER, [r.cle for r in resultat.resolutions])

    def test_a_branch_checkout_is_never_offered_production(self):
        resultat = h.verifier_manifeste(
            self.ctx_gele([self.depot_non_epingle()], mode="branches")
        )
        self.assertNotIn(h.REGENERER, [r.cle for r in resultat.resolutions])

    def test_regenerating_asks_first_and_shows_the_command(self):
        ctx = h.Contexte(tempfile.gettempdir())
        lances, lignes = [], []

        def lancer(commande):
            lances.append(commande)
            return 0

        self.assertFalse(
            h._regenerer_manifeste(
                ctx,
                [{}],
                lambda _q: "",
                lignes.append,
                lancer=lancer,
                en_danger=list,
            )
        )
        self.assertEqual(lances, [])
        self.assertTrue(
            h._regenerer_manifeste(
                ctx,
                [{}],
                lambda _q: "o",
                lignes.append,
                lancer=lancer,
                en_danger=list,
            )
        )
        self.assertEqual(lances, [h.COMMANDE_REGENERER])
        self.assertIn(f"   $ {h.COMMANDE_REGENERER}", lignes)

    def test_the_sync_is_refused_when_it_would_discard_local_commits(self):
        """La synchronisation abandonnerait des commits : elle est refusée
        avant toute question, et la commande qui les garde est donnée."""
        ctx = h.Contexte(racine="/nulle/part")
        lignes, lances, questions = [], [], []
        fait = h._regenerer_manifeste(
            ctx,
            [{"path": "odoo18.0/addons/R_vise", "head": "a" * 40}],
            lambda q: questions.append(q) or "o",
            lignes.append,
            lancer=lambda c: lances.append(c) or 0,
            en_danger=lambda: [{"path": "odoo18.0/addons/R_local"}],
        )
        self.assertFalse(fait)
        self.assertEqual((questions, lances), ([], []))
        self.assertIn("   git -C odoo18.0/addons/R_local switch -c <branch>", lignes)

    def test_the_sync_guard_reads_the_clones_when_acting(self):
        """La garde lit l'état des clones au moment d'agir, sur les commits
        gelés, et non l'instantané du bilan."""
        with mock.patch.object(
            h.freeze_resolution, "depots_en_danger", return_value=[]
        ) as garde:
            h._regenerer_manifeste(
                h.Contexte(racine="/nulle/part"),
                [{}],
                lambda _q: "",
                lambda _l: None,
            )
        garde.assert_called_once_with(os.path.abspath("/nulle/part"), gel=True)

    def test_every_repository_on_its_freeze_is_fine(self):
        resultat = h.verifier_manifeste(
            self.ctx_snapshot(
                [
                    self.depot(
                        "odoo18.0/addons/R_gel",
                        "a" * 40,
                        {"ahead": 0, "behind": 0, "alignment": "conforme"},
                    ),
                    self.depot("odoo18.0/addons/R_sans_gel"),
                ]
            )
        )
        self.assertEqual(resultat.statut, h.OK)
        self.assertEqual(resultat.resume, "2 conforme")


def _ecart_epingle(verdict, chemin="script/stream_deck/games"):
    """Un écart de `erplibre_home_versions.pins_off_freeze`."""
    return {
        "label": "Stream Deck games",
        "path": chemin,
        "required": f"{chemin}_contract",
        "pin": "3.0",
        "frozen": {"below": "3.1", "above": "2.9", "major": "4.0"}[verdict],
        "freeze": "9" * 40,
        "verdict": verdict,
    }


class TestEpinglesDeContrat(unittest.TestCase):
    """Une épingle `*_contract` qui ne dit pas le contrat du commit gelé
    est signalée par Addons face au manifeste ; seule celle en retard,
    même MAJEURE, se monte depuis le menu."""

    def setUp(self):
        self.racine = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.racine)

    def ctx(self):
        ctx = h.Contexte(self.racine)
        sortie = json.dumps({"local_manifest": True, "mode": None, "repos": []})
        ctx.lancer = lambda args, *a, **k: subprocess.CompletedProcess(
            args, 0, sortie, ""
        )
        return ctx

    def test_the_report_names_each_pin_and_offers_to_raise_the_lagging(self):
        ecarts = [_ecart_epingle(v) for v in ("below", "above", "major")]
        with mock.patch.object(h.versions, "pins_off_freeze", return_value=ecarts):
            resultat = h.verifier_manifeste(self.ctx())
        self.assertEqual(h.ALERTE, resultat.statut)
        self.assertIn("3 ", resultat.resume)
        self.assertEqual(3, len(resultat.details))
        self.assertIn("script/stream_deck/games_contract 3.0", resultat.details[0])
        par_cle = {r.cle: r for r in resultat.resolutions}
        self.assertEqual([ecarts[0]], par_cle[h.EPINGLES].depots)

    def test_pins_survive_a_long_report(self):
        """Les lignes d'épingles passent avant celles des dépôts : la coupe
        à MAX_DETAILS ne les retire pas."""
        depots = [
            {
                "path": f"A/{i}",
                "state": "conforme",
                "head": "a" * 40,
                "freeze_revision": "b" * 40,
                "freeze": {"alignment": "en_retard", "ahead": 0, "behind": 1},
            }
            for i in range(h.MAX_DETAILS + 5)
        ]
        ctx = self.ctx()
        sortie = json.dumps({"local_manifest": True, "mode": None, "repos": depots})
        ctx.lancer = lambda args, *a, **k: subprocess.CompletedProcess(
            args, 0, sortie, ""
        )
        ecart = _ecart_epingle("major")
        with mock.patch.object(h.versions, "pins_off_freeze", return_value=[ecart]):
            resultat = h.verifier_manifeste(ctx)
        self.assertIn(ecart["required"], resultat.details[0])

    def test_no_pin_to_raise_no_resolution(self):
        ecarts = [_ecart_epingle("major")]
        with mock.patch.object(h.versions, "pins_off_freeze", return_value=ecarts):
            resultat = h.verifier_manifeste(self.ctx())
        self.assertNotIn(h.EPINGLES, [r.cle for r in resultat.resolutions])
        with mock.patch.object(h.versions, "pins_off_freeze", return_value=[]):
            resultat = h.verifier_manifeste(self.ctx())
        self.assertEqual(h.OK, resultat.statut)

    def test_the_resolution_writes_the_frozen_contract(self):
        ecart = _ecart_epingle("below")
        epingle = os.path.join(self.racine, ecart["required"])
        os.makedirs(os.path.dirname(epingle))
        with open(epingle, "w") as fh:
            fh.write("3.0\n")
        res = h.resolution_epingles([ecart])
        lignes = []
        self.assertTrue(
            h.executer_resolution(
                h.Contexte(self.racine),
                res,
                demander=lambda _q: "a",
                sortie=lignes.append,
            )
        )
        with open(epingle) as fh:
            self.assertEqual("3.1\n", fh.read())
        self.assertIn(f"   ✅ {ecart['required']} 3.0 → 3.1", lignes)

    def test_going_back_changes_nothing(self):
        ecart = _ecart_epingle("below")
        res = h.resolution_epingles([ecart])
        self.assertFalse(
            h.executer_resolution(
                h.Contexte(self.racine),
                res,
                demander=lambda _q: "0",
                sortie=lambda _l: None,
            )
        )
        self.assertFalse(os.path.exists(os.path.join(self.racine, ecart["required"])))

    def test_a_moved_freeze_offers_its_pins(self):
        """Après « Mettre à jour le gel avec HEAD », les épingles des dépôts
        gelés de nouveau : celle en retard se monte, l'autre est nommée,
        celle d'un dépôt resté hors du choix n'est pas touchée."""
        depot = {
            "path": "script/stream_deck/games",
            "freeze": {"alignment": "en_avance"},
        }
        a_monter = _ecart_epingle("below")
        autre_depot = _ecart_epingle("below", chemin="script/stream_deck/deck")
        majeure = dict(_ecart_epingle("major"), required="x_contract")
        res = h.Resolution(h.freeze_resolution.MAJ_GEL, "🧊 X", ["e"], [depot])
        lignes = []
        with (
            mock.patch.object(
                h.freeze_resolution, "publication", return_value=(True, "main")
            ),
            mock.patch.object(
                h.freeze_resolution,
                "mettre_a_jour_gel",
                return_value=({"manifest/m.xml": ["k"]}, []),
            ),
            mock.patch.object(
                h.versions,
                "pins_off_freeze",
                return_value=[a_monter, autre_depot, majeure],
            ),
            mock.patch.object(h, "_monter_epingles", return_value=True) as monter,
        ):
            self.assertTrue(
                h.executer_resolution(
                    h.Contexte(self.racine),
                    res,
                    demander=lambda _q: "a",
                    sortie=lignes.append,
                )
            )
        self.assertEqual([a_monter], monter.call_args.args[1])
        self.assertTrue(any("x_contract" in ligne for ligne in lignes))


class TestBranches(unittest.TestCase):
    """« Branches des dépôts » sur un vrai dépôt jetable."""

    def setUp(self):
        # Texte nu par défaut, que la suite tourne dans un terminal ou non ;
        # un test qui veut la couleur la rallume par son propre patch.
        sans_couleur = mock.patch.object(
            h.todo_couleur, "couleurs_actives", return_value=False
        )
        sans_couleur.start()
        self.addCleanup(sans_couleur.stop)
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.racine = tmp.name
        self.chemin = "odoo18.0/addons/R_branches"
        clone = os.path.join(self.racine, self.chemin)
        os.makedirs(clone)
        env = {**os.environ, **ENV_GIT}

        def g(*args):
            return subprocess.run(
                ["git", "-C", clone, *args],
                env=env,
                check=True,
                capture_output=True,
                text=True,
            ).stdout.strip()

        self.g = g
        g("init", "-q", "-b", "18.0")
        for nom in ("un", "deux"):
            ecrire(clone, f"{nom}.txt", nom)
            g("add", ".")
            g("commit", "-q", "-m", nom)
        self.head = g("rev-parse", "HEAD")
        # Une ref distante locale tient lieu de push : HEAD et ses ancêtres
        # comptent comme poussés, sans réseau ni dépôt distant.
        g("update-ref", "refs/remotes/origin/18.0", "HEAD")

    def verifier(self, branche=None, gel=None, alignement=None):
        """La vérification sur le dépôt ; `gel`, un commit, en fait le
        « freeze-revision », et son écart à HEAD se compte comme
        `repo_state` le ferait, sauf `alignement` imposé."""
        ctx = h.Contexte(self.racine)
        depot = {"path": self.chemin, "head": self.head, "branch": branche}
        if gel:
            seul_gel, seul_head = map(
                int,
                self.g("rev-list", "--left-right", "--count", f"{gel}...HEAD").split(),
            )
            depot["freeze_revision"] = gel
            depot["freeze"] = {
                "ahead": seul_head,
                "behind": seul_gel,
                "alignment": alignement or ("en_avance" if seul_head else "conforme"),
            }
        ctx.snapshot = lambda: ({"repos": [depot]}, "")
        return h.verifier_branches(ctx)

    def branche_en_avance(self, nom="travail"):
        """`nom` porte un commit que HEAD n'a pas ; HEAD reste détaché."""
        self.g("checkout", "-q", "-b", nom)
        ecrire(os.path.join(self.racine, self.chemin), "trois.txt", "trois")
        self.g("add", ".")
        self.g("commit", "-q", "-m", "trois")
        self.g("checkout", "-q", "--detach", self.head)

    def test_unpushed_commits_close_the_line_after_head(self):
        self.branche_en_avance()
        self.g("branch", "vieille", "HEAD~1")
        resultat = self.verifier(branche="18.0")
        self.assertEqual(
            resultat.details,
            [
                f"{self.chemin} : travail (+1 −0) · HEAD 18.0"
                f" · 1 {t('unpushed commit')}",
                f"{self.chemin} : vieille (+0 −1) · HEAD 18.0",
            ],
        )

    def test_a_pushed_branch_carries_no_marker(self):
        self.branche_en_avance()
        self.g("update-ref", "refs/remotes/origin/travail", "travail")
        resultat = self.verifier(branche="18.0")
        self.assertEqual(
            resultat.details,
            [f"{self.chemin} : travail (+1 −0) · HEAD 18.0"],
        )

    def test_the_marker_is_orange_on_a_terminal(self):
        from script.todo import todo_couleur

        self.branche_en_avance()
        with (
            mock.patch.object(todo_couleur, "couleurs_actives", return_value=True),
            mock.patch.dict(os.environ, {"COLORTERM": "truecolor"}),
        ):
            ligne = self.verifier(branche="18.0").details[0]
        marque = (
            f" · {todo_couleur.ORANGE_VRAI}1 {t('unpushed commit')}{todo_couleur.FIN}"
        )
        self.assertTrue(ligne.endswith(marque))
        self.assertIn(f"HEAD 18.0{todo_couleur.FIN}{marque}", ligne)

    def test_the_marker_is_plain_off_a_terminal(self):
        from script.todo import todo_couleur

        self.branche_en_avance()
        with mock.patch.object(todo_couleur, "couleurs_actives", return_value=False):
            ligne = self.verifier(branche="18.0").details[0]
        self.assertNotIn("\x1b", ligne)
        self.assertTrue(ligne.endswith(f" · 1 {t('unpushed commit')}"))

    def test_each_line_names_the_checked_out_branch(self):
        self.g("branch", "vieille", "HEAD~1")
        resultat = self.verifier(branche="18.0")
        self.assertEqual(
            resultat.details,
            [f"{self.chemin} : vieille (+0 −1) · HEAD 18.0"],
        )

    def test_branch_on_head_is_fine(self):
        resultat = self.verifier()
        self.assertEqual(resultat.statut, h.OK)
        self.assertIn(t("no local branch off HEAD"), resultat.resume)

    def test_a_branch_with_commits_head_lacks_is_flagged(self):
        self.g("checkout", "-q", "-b", "travail")
        ecrire(os.path.join(self.racine, self.chemin), "trois.txt", "trois")
        self.g("add", ".")
        self.g("commit", "-q", "-m", "trois")
        self.g("checkout", "-q", "--detach", self.head)
        self.g("branch", "vieille", "HEAD~1")
        resultat = self.verifier()
        self.assertEqual(resultat.statut, h.ALERTE)
        self.assertIn(
            f"{self.chemin} : travail (+1 −0) · 1 {t('unpushed commit')}",
            resultat.details,
        )
        self.assertIn(f"{self.chemin} : vieille (+0 −1)", resultat.details)

    def test_a_branch_only_behind_head_is_information(self):
        self.g("branch", "vieille", "HEAD~1")
        resultat = self.verifier()
        self.assertEqual(resultat.statut, h.INFO)
        self.assertEqual(resultat.details, [f"{self.chemin} : vieille (+0 −1)"])
        # Rien en avance : aucun onglet à proposer.
        self.assertEqual(resultat.resolutions, [])

    def test_a_branch_ahead_offers_terminals_once_per_repository(self):
        self.branche_en_avance("travail")
        self.branche_en_avance("autre")
        resultat = self.verifier()
        (resolution,) = resultat.resolutions
        self.assertEqual(resolution.cle, h.OUVRIR_TERMINAUX)
        self.assertTrue(resolution.permanente)
        self.assertEqual([d["path"] for d in resolution.depots], [self.chemin])
        self.assertEqual(
            resolution.libelle,
            f"💻 {t('Open terminals on')} ({h.titre(h.verifier_branches)})",
        )
        self.assertIn(f"   {self.chemin} · {t('ahead of HEAD')}", resolution.lignes)

    def test_head_ahead_of_the_freeze_is_information_with_a_legend(self):
        gel = self.g("rev-parse", "HEAD~1")
        resultat = self.verifier(branche="18.0", gel=gel)
        self.assertEqual(resultat.statut, h.INFO)
        self.assertEqual(
            resultat.details,
            [
                h.legende_branches(),
                f"{self.chemin} : HEAD · {t('freeze')} +1 −0 · HEAD 18.0",
            ],
        )
        self.assertIn(f"1 {t('repository')} {t('ahead of freeze')}", resultat.resume)
        (resolution,) = resultat.resolutions
        self.assertEqual(
            resolution.decrire(resolution.depots[0]),
            f"{self.chemin} · {t('ahead of freeze')}",
        )

    def test_a_branch_shows_both_measures(self):
        gel = self.g("rev-parse", "HEAD~1")
        self.branche_en_avance()
        self.g("update-ref", "refs/remotes/origin/travail", "travail")
        resultat = self.verifier(gel=gel)
        self.assertEqual(resultat.statut, h.ALERTE)
        self.assertEqual(
            resultat.details,
            [
                h.legende_branches(),
                f"{self.chemin} : travail (+1 −0) · {t('freeze')} +2 −0",
                f"{self.chemin} : HEAD · {t('freeze')} +1 −0",
            ],
        )
        (resolution,) = resultat.resolutions
        self.assertEqual(
            resolution.decrire(resolution.depots[0]),
            f"{self.chemin} · {t('ahead of HEAD')} · {t('ahead of freeze')}",
        )

    def test_a_branch_on_the_freeze_carries_no_freeze_marker(self):
        self.g("branch", "vieille", "HEAD~1")
        resultat = self.verifier(gel=self.head)
        self.assertEqual(resultat.details, [f"{self.chemin} : vieille (+0 −1)"])
        self.assertEqual(resultat.resolutions, [])

    def test_a_branch_behind_head_does_not_repeat_the_head_freeze_gap(self):
        # 18.0, en retard d'un commit sur HEAD, porte un commit que le gel
        # n'a pas mais que HEAD a : seule la ligne de HEAD le compte.
        gel = self.g("rev-parse", "HEAD~1")
        self.g("checkout", "-q", "--detach")
        ecrire(os.path.join(self.racine, self.chemin), "trois.txt", "trois")
        self.g("add", ".")
        self.g("commit", "-q", "-m", "trois")
        self.head = self.g("rev-parse", "HEAD")
        self.g("update-ref", "refs/remotes/origin/18.0", "HEAD")
        resultat = self.verifier(gel=gel)
        self.assertEqual(resultat.statut, h.INFO)
        self.assertEqual(
            resultat.details,
            [
                h.legende_branches(),
                f"{self.chemin} : HEAD · {t('freeze')} +2 −0",
                f"{self.chemin} : 18.0 (+0 −1)",
            ],
        )

    def test_an_unmeasurable_freeze_is_not_measured(self):
        self.branche_en_avance()
        self.g("update-ref", "refs/remotes/origin/travail", "travail")
        resultat = self.verifier(
            gel=self.g("rev-parse", "HEAD~1"), alignement="indetermine"
        )
        self.assertEqual(resultat.details, [f"{self.chemin} : travail (+1 −0)"])

    def test_head_is_green_and_the_freeze_magenta_on_a_terminal(self):
        from script.todo import todo_couleur

        gel = self.g("rev-parse", "HEAD~1")
        self.branche_en_avance()
        self.g("update-ref", "refs/remotes/origin/travail", "travail")
        with (
            mock.patch.object(todo_couleur, "couleurs_actives", return_value=True),
            mock.patch.dict(os.environ, {"COLORTERM": "truecolor"}),
        ):
            resultat = self.verifier(gel=gel)
            decrite = resultat.resolutions[0].decrire(resultat.resolutions[0].depots[0])
        vert, magenta, fin = (
            todo_couleur.VERT_VRAI,
            todo_couleur.MAGENTA_VRAI,
            todo_couleur.FIN,
        )
        legende, branche, head = resultat.details
        self.assertNotIn(vert, legende)
        self.assertIn(
            t("branch against HEAD, in green when it carries commits HEAD lacks"),
            legende,
        )
        self.assertIn(f"{magenta}{t('freeze')} +n −m{fin}", legende)
        self.assertEqual(
            branche,
            f"{self.chemin} : travail {vert}(+1 −0){fin}"
            f" · {magenta}{t('freeze')} +2 −0{fin}",
        )
        self.assertEqual(
            head, f"{self.chemin} : HEAD · {magenta}{t('freeze')} +1 −0{fin}"
        )
        self.assertEqual(
            decrite,
            f"{self.chemin} · {vert}{t('ahead of HEAD')}{fin}"
            f" · {magenta}{t('ahead of freeze')}{fin}",
        )

    def test_the_choice_list_marks_each_repository(self):
        gel = self.g("rev-parse", "HEAD~1")
        resultat = self.verifier(gel=gel)
        lignes = []
        h.executer_resolution(
            h.Contexte(self.racine),
            resultat.resolutions[0],
            demander=lambda _q: "0",
            sortie=lignes.append,
        )
        self.assertIn(f"   [1] {self.chemin} · {t('ahead of freeze')}", lignes)


class TestOuvrirTerminaux(unittest.TestCase):
    """« Ouvrir terminaux sur (…) » : les dépôts en avance, leurs onglets,
    le repli sur les `cd`. Aucun terminal ne s'ouvre : `ouvrir` est une
    doublure."""

    def setUp(self):
        sans_couleur = mock.patch.object(
            h.todo_couleur, "couleurs_actives", return_value=False
        )
        sans_couleur.start()
        self.addCleanup(sans_couleur.stop)
        self.ctx = h.Contexte(tempfile.gettempdir())

    def depot(self, chemin, state="conforme", ahead=None, gel=None):
        return {
            "path": chemin,
            "state": state,
            "head": "a" * 40,
            "ahead": ahead,
            "behind": 0,
            "freeze_revision": "b" * 40 if gel else None,
            "freeze": gel,
        }

    def manifeste(self, depots):
        ctx = h.Contexte(tempfile.gettempdir())
        sortie = json.dumps({"local_manifest": True, "mode": None, "repos": depots})
        ctx.lancer = lambda args, *a, **k: subprocess.CompletedProcess(
            args, 0, "0\n" if "--remotes" in args else sortie, ""
        )
        return h.verifier_manifeste(ctx)

    def terminaux(self, resultat):
        return [r for r in resultat.resolutions if r.cle == h.OUVRIR_TERMINAUX]

    def test_the_manifest_check_offers_repositories_ahead_only(self):
        en_avance_gel = self.depot(
            "A/gel",
            gel={"ahead": 2, "behind": 0, "alignment": "en_avance"},
        )
        en_avance_cible = self.depot("A/cible", state="en_avance", ahead=1)
        en_retard = self.depot(
            "A/retard",
            gel={"ahead": 0, "behind": 3, "alignment": "en_retard"},
        )
        conforme = self.depot("A/conforme")
        (resolution,) = self.terminaux(
            self.manifeste([en_avance_gel, en_avance_cible, en_retard, conforme])
        )
        self.assertEqual([d["path"] for d in resolution.depots], ["A/gel", "A/cible"])
        self.assertTrue(resolution.permanente)
        self.assertEqual(
            resolution.libelle,
            f"💻 {t('Open terminals on')} ({h.titre(h.verifier_manifeste)})",
        )
        self.assertEqual(self.terminaux(self.manifeste([en_retard, conforme])), [])

    def test_the_label_is_the_french_menu_entry(self):
        with mock.patch("script.todo.todo_i18n.get_lang", return_value="fr"):
            self.assertEqual(
                h.libelle_terminaux(h.verifier_manifeste),
                "💻 Ouvrir terminaux sur (🧩 Addons face au manifeste)",
            )
            self.assertEqual(
                h.libelle_terminaux(h.verifier_branches),
                "💻 Ouvrir terminaux sur (🌿 Branches des dépôts)",
            )

    def test_the_report_does_not_announce_it_under_resolution(self):
        res = h.resolution_terminaux(
            h.verifier_branches, [{"path": "A/x"}], "explication"
        )
        texte = h.rendre_resolutions([res])
        self.assertIn(f"{t('Menu entry:')} {res.libelle}", texte)
        self.assertNotIn(
            t("These entries now appear in the menu, under Resolution."), texte
        )

    def ouvrir(self, reponse, rendu):
        """Lance la résolution sur deux dépôts, `reponse` au choix, et
        `ouvrir` doublé pour rendre `rendu(chemins)`."""
        res = h.resolution_terminaux(
            h.verifier_manifeste, [{"path": "A/un"}, {"path": "A/deux"}], ""
        )
        appels, lignes = [], []

        def ouvrir(chemins, noter):
            appels.append(chemins)
            terminal, rates = rendu(chemins)
            for chemin in chemins:
                noter(["ptyxis", "--tab", f"--working-directory={chemin}"])
            return terminal, rates

        with mock.patch.object(
            h.onglets_terminal, "ouvrir_onglets", side_effect=ouvrir
        ):
            change = h.executer_resolution(
                self.ctx,
                res,
                demander=lambda _q: reponse,
                sortie=lignes.append,
            )
        self.assertFalse(change)
        return appels, lignes

    def test_tabs_open_on_the_chosen_repositories(self):
        appels, lignes = self.ouvrir("a", lambda _c: ("ptyxis", []))
        un = os.path.join(self.ctx.racine, "A/un")
        deux = os.path.join(self.ctx.racine, "A/deux")
        self.assertEqual(appels, [[un, deux]])
        self.assertIn(f"   $ ptyxis --tab --working-directory={un}", lignes)
        self.assertIn(f"✅ {t('Tabs opened in')} ptyxis : 2", lignes)
        self.assertFalse(any(l.startswith("   cd ") for l in lignes))

    def test_without_a_terminal_the_cd_commands_are_printed(self):
        appels, lignes = self.ouvrir("2", lambda c: (None, list(c)))
        deux = os.path.join(self.ctx.racine, "A/deux")
        self.assertEqual(appels, [[deux]])
        self.assertIn(t("No terminal tab can be opened here. Go there with:"), lignes)
        self.assertIn(f"   cd {deux}", lignes)

    def test_a_tab_that_failed_is_given_its_cd(self):
        _appels, lignes = self.ouvrir("a", lambda c: ("tmux", c[1:]))
        self.assertIn(f"✅ {t('Tabs opened in')} tmux : 1", lignes)
        self.assertIn(t("These tabs did not open. Go there with:"), lignes)
        self.assertIn(f"   cd {os.path.join(self.ctx.racine, 'A/deux')}", lignes)

    def test_going_back_opens_nothing(self):
        appels, lignes = self.ouvrir("0", lambda _c: ("ptyxis", []))
        self.assertEqual(appels, [])
        self.assertIn(t("Nothing changed."), lignes)

    def test_the_default_opener_spawns_the_terminal_argv(self):
        res = h.resolution_terminaux(h.verifier_manifeste, [{"path": "A/un"}], "")
        with (
            mock.patch.object(h.onglets_terminal, "detecter", return_value="ptyxis"),
            mock.patch.object(
                h.onglets_terminal, "_lancer_detache", return_value=True
            ) as lancer,
        ):
            h.executer_resolution(
                self.ctx, res, demander=lambda _q: "1", sortie=lambda _l: None
            )
        lancer.assert_called_once_with(
            [
                "ptyxis",
                "--tab",
                f"--working-directory={os.path.join(self.ctx.racine, 'A/un')}",
            ]
        )

    def test_the_fixed_entry_runs_its_check_then_opens(self):
        res = h.resolution_terminaux(h.verifier_branches, [], "")

        # Le titre se lit au nom de la fonction : la doublure porte celui
        # de la vraie vérification.
        def verifier_branches(_ctx):
            return h.Resultat("B", h.ALERTE, "", resolutions=[res])

        lignes = []
        with mock.patch.object(h, "executer_resolution") as executer:
            resultat = h.ouvrir_terminaux(
                self.ctx, verifier_branches, sortie=lignes.append
            )
            executer.assert_called_once()
            self.assertIs(executer.call_args.args[1], res)
            self.assertEqual(resultat.resolutions, [res])

            def verifier_branches(_ctx):  # noqa: F811
                return h.Resultat("B", h.OK, "")

            executer.reset_mock()
            h.ouvrir_terminaux(self.ctx, verifier_branches, sortie=lignes.append)
            executer.assert_not_called()
        self.assertIn(t("No repository carries commits ahead: no tab to open."), lignes)


class TestResolutions(unittest.TestCase):
    """Le bloc « Résolution » et l'exécution confirmée."""

    def resolution(self, cle, depots):
        return h.Resolution(cle, "🧊 X", ["explication"], depots)

    def test_the_report_explains_and_announces_the_menu_entries(self):
        res = self.resolution(h.freeze_resolution.REMETTRE, [])

        def verifier_manifeste(_ctx):
            return h.Resultat("M", h.ALERTE, "", resolutions=[res])

        lignes = []
        h.lancer(
            h.Contexte(tempfile.gettempdir()),
            [("code", verifier_manifeste)],
            sortie=lignes.append,
        )
        texte = "\n".join(lignes)
        self.assertIn(f"── {t('Resolution')} ──", texte)
        self.assertLess(texte.index(t("Summary")), texte.index(t("Resolution")))
        self.assertIn("explication", texte)
        self.assertIn(f"{t('Menu entry:')} 🧊 X", texte)
        self.assertIn(
            t("These entries now appear in the menu, under Resolution."), texte
        )

    def test_selection_by_numbers_ranges_all_or_back(self):
        depots = [
            {"path": f"A/{n}", "freeze": {"alignment": "en_retard"}}
            for n in ("un", "deux", "trois")
        ]

        def choisir(*reponses):
            suite = iter(reponses)
            lignes = []
            choisis = h.choisir_depots(depots, lambda _q: next(suite), lignes.append)
            return [d["path"] for d in choisis], lignes

        self.assertEqual(choisir("1 3")[0], ["A/un", "A/trois"])
        self.assertEqual(choisir("3,1")[0], ["A/un", "A/trois"])
        self.assertEqual(choisir("2-3")[0], ["A/deux", "A/trois"])
        self.assertEqual(choisir("a")[0], ["A/un", "A/deux", "A/trois"])
        self.assertEqual(choisir("0")[0], [])
        self.assertEqual(choisir("")[0], [])
        # Une partie fautive refuse toute la saisie, qui est redemandée.
        choisis, lignes = choisir("1 9", "2")
        self.assertEqual(choisis, ["A/deux"])
        self.assertIn(f"{t('Error, cannot understand value')} '1 9'", lignes)
        self.assertIn("   [1] A/un — " + t("behind the freeze"), lignes)
        self.assertIn(f"   [a] {t('All repositories')}", lignes)

    def test_put_back_asks_first(self):
        depots = [{"path": "A/x", "freeze": {"alignment": "en_retard"}}]
        res = self.resolution(h.freeze_resolution.REMETTRE, depots)
        ctx = h.Contexte(tempfile.gettempdir())
        with mock.patch.object(
            h.freeze_resolution, "remettre_au_gel", return_value=(True, "ok")
        ) as remettre:
            self.assertFalse(
                h.executer_resolution(
                    ctx, res, demander=lambda _q: "", sortie=lambda _l: None
                )
            )
            remettre.assert_not_called()
            self.assertTrue(
                h.executer_resolution(
                    ctx, res, demander=lambda _q: "1", sortie=lambda _l: None
                )
            )
            remettre.assert_called_once()
            self.assertEqual(remettre.call_args.args, (ctx.racine, depots[0]))

    def voir(self, depots, *reponses):
        """(commandes lancées, lignes affichées, rendu) de
        `_voir_modifications` sur `depots`, avec ces réponses."""
        suite = iter(reponses)
        lances, lignes = [], []

        def demander(_question):
            return next(suite)

        rendu = h._voir_modifications(
            h.Contexte(tempfile.gettempdir()),
            depots,
            demander,
            lignes.append,
            lancer=lambda argv: lances.append(argv) or 0,
        )
        return lances, lignes, rendu

    def test_show_modified_files_of_a_lone_repository_without_asking(self):
        depots = [{"path": "A/x", "freeze": {"alignment": "decale"}}]
        lances, lignes, rendu = self.voir(depots)
        self.assertFalse(rendu)
        self.assertEqual(
            lances,
            [
                ["git", "-C", "A/x", "status", "--short"],
                ["git", "-C", "A/x", "diff", "HEAD"],
            ],
        )
        self.assertIn("   $ git -C A/x diff HEAD", lignes)

    def test_show_modified_files_asks_which_repository(self):
        depots = [
            {"path": f"A/{n}", "freeze": {"alignment": "en_retard"}}
            for n in ("un", "deux")
        ]
        lances, lignes, _rendu = self.voir(depots, "2")
        self.assertIn(t("Repositories whose modified files to show:"), lignes)
        self.assertEqual({argv[2] for argv in lances}, {"A/deux"})
        lances, _lignes, _rendu = self.voir(depots, "0")
        self.assertEqual(lances, [])

    def test_show_modified_files_runs_from_the_resolution_menu(self):
        depots = [{"path": "A/x", "freeze": {"alignment": "decale"}}]
        res = self.resolution(h.VOIR_MODIFS, depots)
        with mock.patch.object(h.subprocess, "run") as run:
            run.return_value.returncode = 0
            self.assertFalse(
                h.executer_resolution(
                    h.Contexte(tempfile.gettempdir()),
                    res,
                    demander=lambda _q: self.fail("un seul dépôt"),
                    sortie=lambda _l: None,
                )
            )
        self.assertEqual(
            [c.args[0][3:] for c in run.call_args_list],
            [["status", "--short"], ["diff", "HEAD"]],
        )

    def test_the_commands_show_as_they_run(self):
        depots = [{"path": "A/x", "freeze": {"alignment": "en_retard"}}]
        res = self.resolution(h.freeze_resolution.REMETTRE, depots)

        def remettre(_racine, _depot, noter):
            noter("git -C A/x checkout --quiet --detach abc")
            return True, "abc"

        lignes = []
        with mock.patch.object(
            h.freeze_resolution, "remettre_au_gel", side_effect=remettre
        ):
            h.executer_resolution(
                h.Contexte(tempfile.gettempdir()),
                res,
                demander=lambda _q: "a",
                sortie=lignes.append,
            )
        commande = lignes.index("   $ git -C A/x checkout --quiet --detach abc")
        self.assertLess(commande, lignes.index("   ✅ A/x — abc"))

    def test_end_of_input_means_no(self):
        res = self.resolution(
            h.freeze_resolution.REMETTRE,
            [{"path": "A/x", "freeze": {"alignment": "en_retard"}}],
        )

        def fin(_question):
            raise EOFError

        with mock.patch.object(h.freeze_resolution, "remettre_au_gel") as remettre:
            self.assertFalse(
                h.executer_resolution(
                    h.Contexte(tempfile.gettempdir()),
                    res,
                    demander=fin,
                    sortie=lambda _l: None,
                )
            )
        remettre.assert_not_called()

    def test_freeze_update_writes_only_pushed_heads(self):
        publie = {"path": "A/publie", "freeze": {"alignment": "en_avance"}}
        local = {"path": "A/local", "freeze": {"alignment": "en_avance"}}
        res = self.resolution(h.freeze_resolution.MAJ_GEL, [publie, local])
        ctx = h.Contexte(tempfile.gettempdir())
        lignes = []
        with (
            mock.patch.object(
                h.freeze_resolution,
                "publication",
                side_effect=lambda _r, d, noter=None: {
                    "A/publie": (True, "18.0"),
                    "A/local": (False, "git push x"),
                }[d["path"]],
            ),
            mock.patch.object(
                h.freeze_resolution,
                "mettre_a_jour_gel",
                return_value=({"manifest/m.xml": ["k"]}, []),
            ) as maj,
        ):
            change = h.executer_resolution(
                ctx, res, demander=lambda _q: "a", sortie=lignes.append
            )
        self.assertTrue(change)
        self.assertEqual(maj.call_args_list[-1].args[1], [publie])
        self.assertIn("git push x", "\n".join(lignes))

    def test_freeze_update_names_repositories_no_manifest_carries(self):
        """Un dépôt dont aucun fichier manifeste ne porte l'ancien gel est
        nommé, au lieu d'un seul « Rien n'a changé »."""
        ecrit = {
            "name": "e.git",
            "path": "A/ecrit",
            "freeze_revision": "a" * 40,
        }
        orphelin = {
            "name": "o.git",
            "path": "A/orphelin",
            "freeze_revision": "a" * 40,
        }
        for d in (ecrit, orphelin):
            d["freeze"] = {"alignment": "en_avance"}
        for changes, nommes in (
            ({"manifest/m.xml": ["e.git+A/ecrit"]}, ["A/orphelin"]),
            ({}, ["A/ecrit", "A/orphelin"]),
        ):
            change_attendu = bool(changes)
            with self.subTest(change_attendu=change_attendu):
                res = self.resolution(h.freeze_resolution.MAJ_GEL, [ecrit, orphelin])
                lignes = []
                with (
                    mock.patch.object(
                        h.freeze_resolution,
                        "publication",
                        return_value=(True, "main"),
                    ),
                    mock.patch.object(
                        h.freeze_resolution,
                        "mettre_a_jour_gel",
                        return_value=(changes, []),
                    ),
                ):
                    change = h.executer_resolution(
                        h.Contexte(tempfile.gettempdir()),
                        res,
                        demander=lambda _q: "a",
                        sortie=lignes.append,
                    )
                self.assertEqual(change, change_attendu)
                titre = lignes.index(
                    t("No manifest file carries the current freeze of:")
                )
                self.assertEqual(
                    lignes[titre + 1 : titre + 1 + len(nommes)],
                    [f"   ⚠️  {chemin}" for chemin in nommes],
                )
                self.assertEqual(
                    len(nommes),
                    sum(ligne.startswith("   ⚠️  A/") for ligne in lignes),
                )
                self.assertEqual(t("Nothing changed.") in lignes, not change_attendu)

    def en_parallele_dans_l_ordre(self, cle, fonction, rendu, verdict):
        """Lance la résolution `cle` sur deux dépôts, `fonction` de
        freeze_resolution remplacée. La barrière ne s'ouvre que si les deux
        appels sont en cours ensemble ; le second finit d'abord. Vérifie
        que l'affichage suit quand même l'ordre des dépôts, chaque commande
        avec son verdict, `verdict(chemin)` donnant la ligne attendue."""
        premier = {"path": "A/premier", "freeze": {"alignment": "en_avance"}}
        second = {"path": "A/second", "freeze": {"alignment": "en_avance"}}
        res = self.resolution(cle, [premier, second])
        barriere = threading.Barrier(2, timeout=5)
        second_fini = threading.Event()

        def appel(_racine, depot, noter=None):
            noter(f"git -C {depot['path']} fetch")
            barriere.wait()
            if depot is premier:
                second_fini.wait(5)
            else:
                second_fini.set()
            return rendu

        lignes = []
        with (
            mock.patch.object(h.freeze_resolution, fonction, side_effect=appel),
            mock.patch.object(
                h.freeze_resolution,
                "mettre_a_jour_gel",
                return_value=({"manifest/m.xml": ["k"]}, []),
            ),
        ):
            self.assertTrue(
                h.executer_resolution(
                    h.Contexte(tempfile.gettempdir()),
                    res,
                    demander=lambda _q: "a",
                    sortie=lignes.append,
                )
            )
        rapport = [ligne for ligne in lignes if ligne.startswith(("   $", "   ✅"))]
        self.assertEqual(
            rapport,
            [
                "   $ git -C A/premier fetch",
                verdict("A/premier"),
                "   $ git -C A/second fetch",
                verdict("A/second"),
            ],
        )

    def test_freeze_update_checks_repositories_in_parallel_in_order(self):
        self.en_parallele_dans_l_ordre(
            h.freeze_resolution.MAJ_GEL,
            "publication",
            (True, "18.0"),
            lambda chemin: f"   ✅ {chemin} — {t('pushed on')} 18.0",
        )

    def test_put_back_runs_repositories_in_parallel_in_order(self):
        self.en_parallele_dans_l_ordre(
            h.freeze_resolution.REMETTRE,
            "remettre_au_gel",
            (True, "abc"),
            lambda chemin: f"   ✅ {chemin} — abc",
        )


class TestDependancesVenvs(unittest.TestCase):
    """« Dépendances des venvs » : chaque venv face à son lock ou à ses
    exigences, Poetry et l'analyse remplacés."""

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.racine = tmp.name
        self.version = "odoo18.0_python3.12.16"
        ecrire(self.racine, ".erplibre-version", self.version + "\n")
        for f in (
            f".venv.{self.version}/bin/poetry",
            f"requirement/poetry.{self.version}.lock",
        ):
            ecrire(self.racine, f, "")
        self.venvs = [
            {
                "venv": f".venv.{self.version}",
                "genre": "odoo",
                "version": self.version,
                "active": True,
            },
            {
                "venv": ".venv.erplibre",
                "genre": "outillage",
                "version": None,
                "active": False,
            },
        ]

    def verifier(self, simulation, analyse):
        ctx = h.Contexte(self.racine)
        ctx.lancer = lambda *a, **k: subprocess.CompletedProcess(
            [], 0, json.dumps(analyse), ""
        )
        with (
            mock.patch.object(h.drift, "venvs", return_value=self.venvs),
            mock.patch.object(h.drift, "simuler", return_value=simulation),
        ):
            return h.verifier_dependances_venvs(ctx)

    def simulation(self, texte):
        return {
            "ok": True,
            "operations": h.drift.lire_operations(texte),
            "sortie": texte,
            "commande": "poetry sync --dry-run",
        }

    ANALYSE_OK = {
        "exigences": 3,
        "manquantes": [],
        "hors_bornes": [],
        "illisibles": [],
        "de_trop": [],
    }

    def test_every_venv_aligned_is_fine(self):
        resultat = self.verifier(self.simulation(""), self.ANALYSE_OK)
        self.assertEqual(resultat.statut, h.OK)
        self.assertEqual(resultat.resume, "2 venvs")
        self.assertEqual(resultat.resolutions, [])

    def test_gaps_are_listed_and_offered_to_the_resolution(self):
        analyse = dict(self.ANALYSE_OK, manquantes=["absent>=1"])
        resultat = self.verifier(
            self.simulation(
                "  - Updating requests (2.31.0 -> 2.32.3)\n"
                "  - Removing poetry (2.1.3)\n"
            ),
            analyse,
        )
        self.assertEqual(resultat.statut, h.ALERTE)
        self.assertIn(f"2 {t('to update')}", resultat.resume)
        texte = "\n".join(resultat.details)
        self.assertIn("requests 2.31.0 → 2.32.3", texte)
        self.assertIn("absent>=1", texte)
        self.assertIn(f"1 {t('outside the lock')}", texte)
        (resolution,) = resultat.resolutions
        self.assertEqual(resolution.cle, h.MAJ_VENVS)
        self.assertEqual(
            [c["venv"] for c in resolution.depots],
            [f".venv.{self.version}", ".venv.erplibre"],
        )

    def test_the_resolution_updates_the_chosen_venvs(self):
        choix = [
            {"venv": ".venv.a", "resume": "1 écart"},
            {"venv": ".venv.b", "resume": "2 écarts"},
        ]
        res = h.Resolution(h.MAJ_VENVS, "📦 X", [], choix)
        mis_a_jour = []
        change = h.executer_resolution(
            h.Contexte(tempfile.gettempdir()),
            res,
            demander=lambda _q: "2",
            sortie=lambda _l: None,
            mettre_a_jour_venv=mis_a_jour.append,
        )
        self.assertTrue(change)
        self.assertEqual(mis_a_jour, [choix[1]])

    def test_a_venv_missing_from_the_catalogue_is_obsolete(self):
        ecrire(
            self.racine,
            "conf/supported_version_erplibre.json",
            json.dumps({self.version: {}}),
        )
        ancien = "odoo18.0_python3.12.10"
        self.venvs[0] = dict(self.venvs[0], venv=f".venv.{ancien}", version=ancien)
        resultat = self.verifier(self.simulation(""), self.ANALYSE_OK)
        self.assertEqual(resultat.statut, h.ALERTE)
        self.assertIn(f"1 {t('obsolete (one)')}", resultat.resume)
        self.assertNotIn(t("unreadable"), resultat.resume)
        (resolution,) = resultat.resolutions
        self.assertEqual(resolution.cle, h.VENVS_OBSOLETES)
        self.assertEqual(resolution.depots[0]["remplacant"], self.version)

    def test_the_replacement_is_the_newest_python_of_that_odoo(self):
        cles = {
            "odoo18.0_python3.12.9",
            "odoo18.0_python3.12.16",
            "odoo17.0_python3.10.18",
        }
        self.assertEqual(
            h.remplacant("odoo18.0_python3.12.10", cles),
            "odoo18.0_python3.12.16",
        )
        self.assertIsNone(h.remplacant("odoo11.0_python3.7.17", cles))

    def test_packages_nothing_requires_are_offered_for_removal(self):
        analyse = dict(self.ANALYSE_OK, de_trop=[["agithub", "2.2.2"]])
        resultat = self.verifier(self.simulation(""), analyse)
        self.assertEqual(resultat.statut, h.INFO)
        (resolution,) = resultat.resolutions
        self.assertEqual(resolution.cle, h.PAQUETS_DE_TROP)
        self.assertEqual(
            resolution.depots,
            [
                {
                    "venv": ".venv.erplibre",
                    "paquet": "agithub",
                    "version": "2.2.2",
                }
            ],
        )

    def test_removing_packages_runs_one_pip_for_the_chosen_ones(self):
        paquets = [
            {"venv": ".venv.erplibre", "paquet": p, "version": "1"}
            for p in ("agithub", "cssselect", "giturlparse")
        ]
        lances, lignes = [], []
        change = h._retirer_paquets(
            h.Contexte(self.racine),
            paquets,
            lambda _q: "1 3",
            lignes.append,
            lancer=lambda c: lances.append(c) or 0,
        )
        self.assertTrue(change)
        self.assertEqual(
            lances,
            [
                [
                    ".venv.erplibre/bin/python",
                    "-m",
                    "pip",
                    "uninstall",
                    "-y",
                    "agithub",
                    "giturlparse",
                ]
            ],
        )
        self.assertIn(
            "   $ .venv.erplibre/bin/python -m pip uninstall -y agithub giturlparse",
            lignes,
        )

    def obsolete(self):
        ancien = f"{self.racine}/.venv.odoo18.0_python3.12.10"
        os.makedirs(os.path.join(ancien, "bin"))
        return ancien, [
            {
                "venv": ".venv.odoo18.0_python3.12.10",
                "remplacant": self.version,
            }
        ]

    def test_a_missing_replacement_is_installed_then_the_old_venv_deleted(
        self,
    ):
        shutil.rmtree(os.path.join(self.racine, f".venv.{self.version}"))
        ancien, venvs = self.obsolete()
        reponses = iter(["a", "o", "o"])
        lances = []
        change = h._remplacer_venvs_obsoletes(
            h.Contexte(self.racine),
            venvs,
            lambda _q: next(reponses),
            lambda _l: None,
            lancer=lambda c: lances.append(c) or 0,
        )
        self.assertTrue(change)
        self.assertEqual(
            lances,
            [
                [
                    "./script/version/update_env_version.py",
                    "--erplibre_version",
                    self.version,
                    "--install_dev",
                ]
            ],
        )
        self.assertFalse(os.path.isdir(ancien))

    def test_a_refused_installation_keeps_the_obsolete_venv(self):
        shutil.rmtree(os.path.join(self.racine, f".venv.{self.version}"))
        ancien, venvs = self.obsolete()
        reponses = iter(["a", ""])
        lances = []
        self.assertFalse(
            h._remplacer_venvs_obsoletes(
                h.Contexte(self.racine),
                venvs,
                lambda _q: next(reponses),
                lambda _l: None,
                lancer=lambda c: lances.append(c) or 0,
            )
        )
        self.assertEqual(lances, [])
        self.assertTrue(os.path.isdir(ancien))

    def test_an_existing_replacement_only_asks_to_delete(self):
        ancien, venvs = self.obsolete()
        reponses = iter(["1", "o"])
        lances = []
        self.assertTrue(
            h._remplacer_venvs_obsoletes(
                h.Contexte(self.racine),
                venvs,
                lambda _q: next(reponses),
                lambda _l: None,
                lancer=lambda c: lances.append(c) or 0,
            )
        )
        self.assertEqual(lances, [])
        self.assertFalse(os.path.isdir(ancien))


class TestRapport(unittest.TestCase):
    def test_a_crashing_check_fails_under_its_title(self):
        def verifier_conflits(_ctx):
            raise RuntimeError("boum")

        ctx = h.Contexte(tempfile.gettempdir())
        resultat = h.executer(ctx, verifier_conflits)
        self.assertEqual(resultat.statut, h.ECHEC)
        self.assertEqual(resultat.titre, h.titre(h.verifier_conflits))
        self.assertIn("boum", resultat.resume)

    def test_each_block_shows_its_commands_and_the_summary_counts(self):
        def verifier_disque(ctx):
            ctx.noter("df -Pk .")
            return h.Resultat("D", h.ALERTE, "peu")

        def verifier_odoo(ctx):
            ctx.noter("python3 -c x")
            ctx.noter("python3 -c x")
            return h.Resultat("O", h.OK, "bien")

        lignes = []
        h.lancer(
            h.Contexte(tempfile.gettempdir()),
            [
                ("environnement", verifier_disque),
                ("environnement", verifier_odoo),
            ],
            sortie=lignes.append,
        )
        texte = "\n".join(lignes)
        self.assertIn("   $ df -Pk .", texte)
        self.assertIn("   $ python3 -c x   (×2)", texte)
        self.assertIn("1 ✅ · 1 ⚠️", texte)
        # L'icône du titre vit dans sa traduction : le code n'en ajoute pas.
        from script.todo.todo_i18n import t

        self.assertTrue(lignes[0].startswith(f"{t('Healthcheck')} — "))
        self.assertNotIn("🩺 🩺", lignes[0])

    def test_failures_then_warnings_are_repeated_above_the_summary(self):
        def verifier_conflits(ctx):
            ctx.noter("git status")
            return h.Resultat("C", h.ALERTE, "conflit", ["fichier.py"])

        def verifier_disque(_ctx):
            return h.Resultat("D", h.OK, "assez")

        def verifier_odoo(_ctx):
            return h.Resultat("O", h.ECHEC, "plantage", ["trace"])

        lignes = []
        h.lancer(
            h.Contexte(tempfile.gettempdir()),
            [
                ("code", verifier_conflits),
                ("environnement", verifier_disque),
                ("environnement", verifier_odoo),
            ],
            sortie=lignes.append,
        )
        texte = "\n".join(lignes)
        attention = texte.index(f"── ⚠️  {t('Attention')} ──")
        resume = texte.index(f"── {t('Summary')} ──")
        self.assertLess(attention, resume)
        bloc = texte[attention:resume]
        # Le détail est celui du rapport, commandes comprises, l'échec en
        # premier ; une vérification qui va bien n'y figure pas.
        self.assertLess(bloc.index("── O ──"), bloc.index("── C ──"))
        self.assertIn("   $ git status", bloc)
        self.assertIn("      fichier.py", bloc)
        self.assertIn("      trace", bloc)
        self.assertNotIn("── D ──", bloc)
        self.assertEqual(texte.count("      fichier.py"), 2)

    def test_no_attention_block_when_everything_is_fine(self):
        lignes = []
        h.lancer(
            h.Contexte(tempfile.gettempdir()),
            [("environnement", lambda _ctx: h.Resultat("D", h.OK, "assez"))],
            sortie=lignes.append,
        )
        self.assertNotIn(t("Attention"), "\n".join(lignes))


class TestParallele(unittest.TestCase):
    """« Tout vérifier » lance les vérifications en parallèle et affiche
    leurs blocs, et leurs commandes, toujours dans le même ordre."""

    def test_checks_run_together_and_print_in_list_order(self):
        import threading

        signal = threading.Event()

        def verifier_disque(ctx):
            # Bloquerait jusqu'au délai si la suivante ne tournait pas en
            # même temps.
            ctx.noter("attend")
            self.assertTrue(signal.wait(timeout=10))
            return h.Resultat("D", h.OK, "premier")

        def verifier_odoo(ctx):
            ctx.noter("signale")
            signal.set()
            return h.Resultat("O", h.OK, "second")

        lignes = []
        h.lancer(
            h.Contexte(tempfile.gettempdir()),
            [
                ("environnement", verifier_disque),
                ("environnement", verifier_odoo),
            ],
            sortie=lignes.append,
        )
        texte = "\n".join(lignes)
        self.assertLess(texte.index("premier"), texte.index("second"))
        # Chaque bloc ne porte que ses propres commandes.
        bloc_d = texte[texte.index("── D ──") : texte.index("── O ──")]
        self.assertIn("$ attend", bloc_d)
        self.assertNotIn("signale", bloc_d)

    def test_commands_of_parallel_items_keep_the_items_order(self):
        import time

        ctx = h.Contexte(tempfile.gettempdir())
        ctx.commencer()

        def examiner(rang):
            # Le premier élément finit le dernier.
            time.sleep(0.05 * (3 - rang))
            ctx.noter(f"commande {rang}")
            return rang

        self.assertEqual(ctx.en_parallele(examiner, [0, 1, 2]), [0, 1, 2])
        self.assertEqual(ctx.commandes(), ["commande 0", "commande 1", "commande 2"])


class TestHooks(DepotJetable):
    """Des hooks git absents, inertes ou pointés ailleurs : la vérification
    offre de les installer, la résolution les pose."""

    def setUp(self):
        super().setUp()
        for hook in h.todo_etat.HOOKS_GIT:
            ecrire(self.racine, f"script/git/hooks/{hook}", "#!/bin/sh\n")

    def hooks_path(self):
        return git(
            self.racine, "config", "--get", "core.hooksPath", check=False
        ).stdout.strip()

    def test_missing_hooks_offer_their_installation(self):
        resultat = h.verifier_hooks(self.ctx())
        self.assertEqual(resultat.statut, h.ALERTE)
        self.assertEqual([r.cle for r in resultat.resolutions], [h.HOOKS_GIT])

    def test_missing_hooks_are_found_silently_at_menu_opening(self):
        """La passe d'ouverture du menu trouve les hooks manquants sans
        rien afficher."""
        self.assertIn(h.verifier_hooks, h.VERIFICATIONS_IMMEDIATES)
        with mock.patch("builtins.print") as imprime:
            resultats = h.verifier_en_silence(self.ctx(), [h.verifier_hooks])
        imprime.assert_not_called()
        self.assertEqual([r.cle for r in resultats[0].resolutions], [h.HOOKS_GIT])

    def test_installed_hooks_offer_nothing(self):
        for hook in h.todo_etat.HOOKS_GIT:
            os.chmod(os.path.join(self.racine, "script/git/hooks", hook), 0o755)
        git(self.racine, "config", "core.hooksPath", "script/git/hooks")
        resultat = h.verifier_hooks(self.ctx())
        self.assertEqual(resultat.statut, h.OK)
        self.assertEqual(resultat.resolutions, [])

    def test_the_resolution_sets_the_path_and_the_execution_bits(self):
        lignes = []
        resolution = h.verifier_hooks(self.ctx()).resolutions[0]
        self.assertTrue(
            h.executer_resolution(self.ctx(), resolution, lambda _q: "", lignes.append)
        )
        self.assertEqual(self.hooks_path(), "script/git/hooks")
        for hook in h.todo_etat.HOOKS_GIT:
            self.assertTrue(
                os.access(
                    os.path.join(self.racine, "script/git/hooks", hook),
                    os.X_OK,
                )
            )
        self.assertIn("   $ git -C . config core.hooksPath script/git/hooks", lignes)
        self.assertEqual(h.verifier_hooks(self.ctx()).statut, h.OK)

    def test_an_absolute_path_to_the_same_hooks_needs_no_resolution(self):
        for hook in h.todo_etat.HOOKS_GIT:
            os.chmod(os.path.join(self.racine, "script/git/hooks", hook), 0o755)
        git(
            self.racine,
            "config",
            "core.hooksPath",
            os.path.join(self.racine, "script/git/hooks"),
        )
        resultat = h.verifier_hooks(self.ctx())
        self.assertEqual(resultat.statut, h.OK)
        self.assertEqual(resultat.resolutions, [])

    def test_another_hooks_path_is_replaced_only_on_a_yes(self):
        git(self.racine, "config", "core.hooksPath", "ailleurs/hooks")
        resolution = h.verifier_hooks(self.ctx()).resolutions[0]
        self.assertFalse(
            h.executer_resolution(self.ctx(), resolution, lambda _q: "", print)
        )
        self.assertEqual(self.hooks_path(), "ailleurs/hooks")
        with mock.patch("builtins.print"):
            self.assertTrue(
                h.executer_resolution(self.ctx(), resolution, lambda _q: "o", print)
            )
        self.assertEqual(self.hooks_path(), "script/git/hooks")


class TestHooksMobile(DepotJetable):
    """Les hooks de l'application mobile : sautés sans application ou sans
    dossier de hooks, offerts à l'installation sinon, posés dans le dépôt
    de l'application et jamais dans celui d'ERPLibre."""

    def poser_app(self, hooks=True):
        self.app = os.path.join(self.racine, h.todo_etat.APP_MOBILE)
        os.makedirs(self.app)
        git(self.app, "init", "-q")
        if hooks:
            ecrire(self.app, ".githooks/pre-commit", "#!/bin/sh\n")

    def hooks_path(self, depot):
        return git(
            depot, "config", "--get", "core.hooksPath", check=False
        ).stdout.strip()

    def test_without_the_app_the_check_is_skipped(self):
        resultat = h.verifier_hooks_mobile(self.ctx())
        self.assertEqual(resultat.statut, h.SAUTE)
        self.assertEqual(resultat.resolutions, [])

    def test_a_branch_without_hooks_is_skipped(self):
        self.poser_app(hooks=False)
        self.assertEqual(h.verifier_hooks_mobile(self.ctx()).statut, h.SAUTE)

    def test_missing_hooks_offer_their_installation(self):
        self.poser_app()
        resultat = h.verifier_hooks_mobile(self.ctx())
        self.assertEqual(resultat.statut, h.ALERTE)
        self.assertEqual([r.cle for r in resultat.resolutions], [h.HOOKS_MOBILE])

    def test_it_is_a_code_check_run_at_menu_opening(self):
        """Il ne lit qu'un réglage git et des fichiers : sa place est dans
        la passe d'ouverture du menu."""
        self.assertIn(("code", h.verifier_hooks_mobile), h.VERIFICATIONS)
        self.assertIn(h.verifier_hooks_mobile, h.VERIFICATIONS_IMMEDIATES)
        self.poser_app()
        with mock.patch("builtins.print") as imprime:
            resultats = h.verifier_en_silence(self.ctx(), [h.verifier_hooks_mobile])
        imprime.assert_not_called()
        self.assertEqual([r.cle for r in resultats[0].resolutions], [h.HOOKS_MOBILE])

    def test_the_resolution_writes_into_the_app_repository(self):
        self.poser_app()
        lignes = []
        resolution = h.verifier_hooks_mobile(self.ctx()).resolutions[0]
        self.assertTrue(
            h.executer_resolution(self.ctx(), resolution, lambda _q: "", lignes.append)
        )
        self.assertEqual(self.hooks_path(self.app), ".githooks")
        self.assertEqual(self.hooks_path(self.racine), "")
        self.assertTrue(
            os.access(os.path.join(self.app, ".githooks/pre-commit"), os.X_OK)
        )
        self.assertIn(
            "   $ git -C ./mobile/erplibre_home_mobile config core.hooksPath .githooks",
            lignes,
        )
        self.assertEqual(lignes[-1], f"✅ {t('Mobile app git hooks installed!')}")
        resultat = h.verifier_hooks_mobile(self.ctx())
        self.assertEqual(resultat.statut, h.OK)
        self.assertEqual(resultat.resolutions, [])

    def test_another_hooks_path_is_replaced_only_on_a_yes(self):
        self.poser_app()
        git(self.app, "config", "core.hooksPath", "ailleurs/hooks")
        resolution = h.verifier_hooks_mobile(self.ctx()).resolutions[0]
        with mock.patch("builtins.print"):
            self.assertFalse(
                h.executer_resolution(self.ctx(), resolution, lambda _q: "", print)
            )
            self.assertEqual(self.hooks_path(self.app), "ailleurs/hooks")
            self.assertTrue(
                h.executer_resolution(self.ctx(), resolution, lambda _q: "o", print)
            )
        self.assertEqual(self.hooks_path(self.app), ".githooks")


class TestDepsMobile(unittest.TestCase):
    """Les dépendances npm de l'application mobile : sautées sans
    l'application ou sans son verrou, offertes à `npm ci` sinon, lancé
    dans l'application et seulement après un oui."""

    def setUp(self):
        self.racine = tempfile.mkdtemp(prefix="healthcheck_")
        self.addCleanup(shutil.rmtree, self.racine)
        self.app = os.path.join(self.racine, h.todo_etat.APP_MOBILE)

    def ctx(self):
        ctx = h.Contexte(self.racine)
        ctx.commencer()
        return ctx

    def poser_app(self, typescript=None):
        """L'application, un verrou qui demande typescript 5.9.3, et
        node_modules avec typescript à la version `typescript` (absent si
        None)."""
        ecrire(self.app, "package.json", '{"name": "app-inventee"}')
        verrou = {"packages": {"node_modules/typescript": {"version": "5.9.3"}}}
        ecrire(self.app, "package-lock.json", json.dumps(verrou))
        os.makedirs(os.path.join(self.app, "node_modules"))
        if typescript:
            ecrire(
                self.app,
                "node_modules/typescript/package.json",
                json.dumps({"version": typescript}),
            )

    def test_without_the_app_the_check_is_skipped(self):
        resultat = h.verifier_deps_mobile(self.ctx())
        self.assertEqual(resultat.statut, h.SAUTE)
        self.assertEqual(resultat.resolutions, [])

    def test_matching_dependencies_are_ok(self):
        self.poser_app(typescript="5.9.3")
        resultat = h.verifier_deps_mobile(self.ctx())
        self.assertEqual(resultat.statut, h.OK)
        self.assertEqual(resultat.resolutions, [])

    def test_a_missing_package_offers_npm_ci(self):
        self.poser_app()
        resultat = h.verifier_deps_mobile(self.ctx())
        self.assertEqual(resultat.statut, h.ALERTE)
        self.assertIn("typescript", resultat.resume)
        self.assertEqual([r.cle for r in resultat.resolutions], [h.DEPS_MOBILE])

    def test_it_is_an_environment_check_run_at_menu_opening(self):
        """Il ne lit que des fichiers : sa place est dans la passe
        d'ouverture du menu."""
        self.assertIn(("environnement", h.verifier_deps_mobile), h.VERIFICATIONS)
        self.assertIn(h.verifier_deps_mobile, h.VERIFICATIONS_IMMEDIATES)
        self.poser_app()
        with mock.patch("builtins.print") as imprime:
            resultats = h.verifier_en_silence(self.ctx(), [h.verifier_deps_mobile])
        imprime.assert_not_called()
        self.assertEqual([r.cle for r in resultats[0].resolutions], [h.DEPS_MOBILE])

    def test_the_resolution_runs_nothing_without_a_yes(self):
        lances, lignes = [], []
        self.assertFalse(
            h._installer_deps_mobile(
                self.ctx(),
                lambda _q: "",
                lignes.append,
                lancer=lambda c: lances.append(c) or 0,
            )
        )
        self.assertEqual(lances, [])
        self.assertIn("vite", lignes[0])
        self.assertEqual(lignes[-1], t("Nothing changed."))

    def test_the_resolution_runs_npm_ci_after_a_yes(self):
        lances, lignes = [], []
        self.assertTrue(
            h._installer_deps_mobile(
                self.ctx(),
                lambda _q: "o",
                lignes.append,
                lancer=lambda c: lances.append(c) or 0,
            )
        )
        self.assertEqual(lances, [["npm", "ci"]])
        self.assertIn("   $ cd mobile/erplibre_home_mobile && npm ci", lignes)
        self.assertEqual(
            lignes[-1], f"✅ {t('Mobile app npm dependencies installed!')}"
        )

    def test_a_failed_npm_ci_names_its_code(self):
        lignes = []
        self.assertFalse(
            h._installer_deps_mobile(
                self.ctx(), lambda _q: "o", lignes.append, lancer=lambda c: 1
            )
        )
        self.assertEqual(lignes[-1], f"❌ npm ci : {t('failure, code')} 1")

    def test_the_menu_resolution_runs_npm_ci_in_the_app(self):
        self.poser_app()
        resolution = h.verifier_deps_mobile(self.ctx()).resolutions[0]
        termine = subprocess.CompletedProcess(["npm", "ci"], 0)
        with mock.patch.object(h.subprocess, "run", return_value=termine) as run:
            self.assertTrue(
                h.executer_resolution(
                    self.ctx(), resolution, lambda _q: "o", lambda _l: None
                )
            )
        run.assert_called_once_with(["npm", "ci"], cwd=self.app)

    def test_a_missing_npm_is_a_failure(self):
        with mock.patch.object(h.subprocess, "run", side_effect=FileNotFoundError):
            self.assertFalse(
                h._installer_deps_mobile(self.ctx(), lambda _q: "o", lambda _l: None)
            )


class TestCommandesClaude(unittest.TestCase):
    """Les commandes Claude manquantes ou périmées : offertes au
    déploiement, sans jamais écrire dans le vrai ~/.claude."""

    COMMANDES = {"commit": "gabarit_commit.md", "autre": "gabarit_autre.md"}

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.home = os.path.join(tmp.name, "home")
        os.makedirs(self.home)
        env = mock.patch.dict(os.environ, {"HOME": self.home})
        env.start()
        self.addCleanup(env.stop)
        sans_claude = mock.patch.object(h.shutil, "which", return_value=None)
        sans_claude.start()
        self.addCleanup(sans_claude.stop)
        self.racine = os.path.join(tmp.name, "depot")
        for gabarit in self.COMMANDES.values():
            ecrire(self.racine, f"conf/{gabarit}", gabarit)

    def ctx(self):
        def etat(deploye, gabarit):
            if not os.path.isfile(deploye):
                return t("missing")
            with open(deploye) as a, open(gabarit) as b:
                return t("up to date") if a.read() == b.read() else t("redeploy needed")

        return h.Contexte(
            self.racine,
            etat_commande_claude=etat,
            commandes_claude=self.COMMANDES,
        )

    def test_without_claude_code_the_check_is_skipped(self):
        self.assertEqual(h.verifier_commandes_claude(self.ctx()).statut, h.SAUTE)

    def test_claude_code_without_its_commands_offers_them_all(self):
        os.makedirs(os.path.join(self.home, ".claude"))
        resultat = h.verifier_commandes_claude(self.ctx())
        self.assertEqual(resultat.statut, h.ALERTE)
        (resolution,) = resultat.resolutions
        self.assertEqual(resolution.cle, h.CLAUDE)
        self.assertEqual(
            sorted(c["commande"] for c in resolution.depots),
            ["autre", "commit"],
        )

    def test_only_the_stale_command_is_offered(self):
        commandes = os.path.join(self.home, ".claude", "commands")
        ecrire(commandes, "commit.md", "gabarit_commit.md")
        ecrire(commandes, "autre.md", "ancienne copie")
        (resolution,) = h.verifier_commandes_claude(self.ctx()).resolutions
        self.assertEqual(
            [(c["commande"], c["etat"]) for c in resolution.depots],
            [("autre", t("redeploy needed"))],
        )

    def test_every_command_up_to_date_offers_nothing(self):
        commandes = os.path.join(self.home, ".claude", "commands")
        for commande, gabarit in self.COMMANDES.items():
            ecrire(commandes, f"{commande}.md", gabarit)
        resultat = h.verifier_commandes_claude(self.ctx())
        self.assertEqual(resultat.statut, h.OK)
        self.assertEqual(resultat.resolutions, [])

    def test_the_resolution_deploys_the_chosen_commands_only(self):
        os.makedirs(os.path.join(self.home, ".claude"))
        (resolution,) = h.verifier_commandes_claude(self.ctx()).resolutions
        deployees = []

        def deployer(commande, gabarit):
            deployees.append((commande, gabarit))
            return True

        with mock.patch("builtins.print"):
            self.assertFalse(
                h.executer_resolution(
                    self.ctx(),
                    resolution,
                    lambda _q: "0",
                    print,
                    deployer_commande_claude=deployer,
                )
            )
            self.assertEqual(deployees, [])
            self.assertTrue(
                h.executer_resolution(
                    self.ctx(),
                    resolution,
                    lambda _q: "a",
                    print,
                    deployer_commande_claude=deployer,
                )
            )
        self.assertEqual(
            sorted(deployees),
            [("autre", "gabarit_autre.md"), ("commit", "gabarit_commit.md")],
        )


class TestSkillsOdoo(unittest.TestCase):
    """Les skills d'Odoo pour Claude : l'état vient de
    `sync_odoo_skills.sh --status`, ici une doublure qui rend le code et
    les lignes voulus ; seules les skills manquantes s'installent par la
    résolution."""

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.racine = tmp.name
        present = mock.patch.object(h, "claude_code_present", return_value=True)
        present.start()
        self.addCleanup(present.stop)

    def doublure(self, status, lignes, install=0):
        """Le faux script : --status rend `status` après `lignes`, sans
        option il note son passage et rend `install`."""
        ecrire(
            self.racine,
            h.SCRIPT_SKILLS_ODOO,
            "#!/bin/bash\n"
            'if [ "$1" = --status ]; then\n'
            + "".join(f"  echo '{ligne}'\n" for ligne in lignes)
            + f"  exit {status}\n"
            "fi\n"
            "echo installé > installe.txt\n"
            "echo 'Skills Odoo installées au commit 01234567'\n"
            f"exit {install}\n",
        )

    def test_skipped_without_the_script_or_claude_code(self):
        resultat = h.verifier_skills_odoo(h.Contexte(self.racine))
        self.assertEqual(resultat.statut, h.SAUTE)
        self.doublure(0, ["ok"])
        with mock.patch.object(h, "claude_code_present", return_value=False):
            resultat = h.verifier_skills_odoo(h.Contexte(self.racine))
        self.assertEqual(resultat.statut, h.SAUTE)

    def test_installed_is_ok_with_the_script_line(self):
        self.doublure(0, ["Skills Odoo installées au commit 3864bdc3"])
        resultat = h.verifier_skills_odoo(h.Contexte(self.racine))
        self.assertEqual(resultat.statut, h.OK)
        self.assertIn("3864bdc3", resultat.resume)
        self.assertEqual(resultat.resolutions, [])

    def test_missing_offers_the_install_and_it_runs(self):
        self.doublure(1, ["Non installée : odoo-review", "Installer : x"])
        resultat = h.verifier_skills_odoo(h.Contexte(self.racine))
        self.assertEqual(resultat.statut, h.ALERTE)
        self.assertIn("Non installée : odoo-review", resultat.details)
        (resolution,) = resultat.resolutions
        self.assertEqual(resolution.cle, h.SKILLS_ODOO)
        lu = []
        self.assertTrue(
            h.executer_resolution(
                h.Contexte(self.racine), resolution, lambda _q: "", lu.append
            )
        )
        self.assertTrue(os.path.isfile(os.path.join(self.racine, "installe.txt")))
        self.assertIn("   Skills Odoo installées au commit 01234567", lu)

    def test_a_failed_install_says_so(self):
        self.doublure(1, ["Non installée : odoo-git"], install=1)
        (resolution,) = h.verifier_skills_odoo(h.Contexte(self.racine)).resolutions
        lu = []
        self.assertFalse(
            h.executer_resolution(
                h.Contexte(self.racine), resolution, lambda _q: "", lu.append
            )
        )
        self.assertTrue(any(ligne.startswith("❌") for ligne in lu))

    def test_references_without_target_warn_without_install(self):
        ligne = "odoo-git/ERPLIBRE.md:2 : SKILL.md#x : section absente"
        self.doublure(3, [ligne])
        resultat = h.verifier_skills_odoo(h.Contexte(self.racine))
        self.assertEqual(resultat.statut, h.ALERTE)
        self.assertEqual(resultat.details, [ligne])
        self.assertEqual(resultat.resolutions, [])

    def test_a_usage_error_fails(self):
        self.doublure(2, ["Option inconnue"])
        resultat = h.verifier_skills_odoo(h.Contexte(self.racine))
        self.assertEqual(resultat.statut, h.ECHEC)

    def test_it_is_an_immediate_check_on_the_real_script(self):
        self.assertIn(h.verifier_skills_odoo, h.VERIFICATIONS_IMMEDIATES)
        self.assertTrue((RACINE_DEPOT / h.SCRIPT_SKILLS_ODOO).is_file())


class TestHooksTelemetrie(unittest.TestCase):
    """Les hooks de télémétrie des agents, lus sous un HOME jetable : le vrai
    ~/.claude n'est jamais lu ni écrit. `exemple.invalid` n'existe nulle
    part."""

    def setUp(self):
        from script.todo.assistant.agents import pose

        self.pose = pose
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.home = os.path.join(tmp.name, "home")
        os.makedirs(os.path.join(self.home, ".claude"))
        env = mock.patch.dict(os.environ, {"HOME": self.home})
        env.start()
        self.addCleanup(env.stop)
        present = mock.patch.object(h, "claude_code_present", return_value=True)
        present.start()
        self.addCleanup(present.stop)
        self.racine = os.path.join(tmp.name, "depot")
        self.script = os.path.join(self.racine, pose.RELATIF)
        ecrire(self.racine, pose.RELATIF, "")

    def poser(self, endroit, reglages):
        chemin = self.pose.chemin_de(endroit, racine_depot=self.racine)
        ecrire(os.path.dirname(chemin), os.path.basename(chemin), reglages)

    def bloc(self, endroit=None, **kw):
        endroit = endroit or self.pose.GLOBAL
        if endroit == self.pose.GLOBAL:
            kw.setdefault("python", sys.executable)
            kw.setdefault("script", self.script)
        return json.dumps(self.pose.fusionner({}, self.pose.bloc(endroit, **kw)))

    def ancienne(self):
        entree = {"hooks": [{"type": "command", "command": f"python3 {self.script}"}]}
        return json.dumps(
            {"hooks": {e: [entree] for e in self.pose.journal.EVENEMENTS}}
        )

    def verifier(self):
        return h.verifier_hooks_telemetrie(h.Contexte(self.racine))

    def actionnables(self, resultat):
        return [r for r in resultat.resolutions if r.actionnable]

    def test_without_claude_code_the_check_is_skipped(self):
        with mock.patch.object(h, "claude_code_present", return_value=False):
            self.assertEqual(self.verifier().statut, h.SAUTE)

    def test_no_hook_is_only_information(self):
        resultat = self.verifier()
        self.assertEqual(resultat.statut, h.INFO)
        self.assertEqual(resultat.resolutions, [])

    def test_the_safe_form_with_its_files_passes(self):
        self.poser(self.pose.GLOBAL, self.bloc())
        resultat = self.verifier()
        self.assertEqual(resultat.statut, h.OK, resultat.details)
        self.assertEqual(resultat.resolutions, [])

    def test_the_older_form_is_offered_to_the_rewrite(self):
        self.poser(self.pose.GLOBAL, self.ancienne())
        resultat = self.verifier()
        self.assertEqual(resultat.statut, h.ALERTE)
        (resolution,) = self.actionnables(resultat)
        self.assertEqual(resolution.cle, h.TELEMETRIE)
        self.assertEqual(resolution.depots, [self.pose.GLOBAL])

    def test_the_rewrite_leaves_the_safe_form_and_the_other_hooks(self):
        reglages = json.loads(self.ancienne())
        autre = {"hooks": [{"type": "command", "command": "/bin/true"}]}
        reglages["hooks"]["Stop"] = [autre]
        reglages["permissions"] = {"allow": ["Bash(ls:*)"]}
        self.poser(self.pose.GLOBAL, json.dumps(reglages))
        (resolution,) = self.actionnables(self.verifier())
        with mock.patch("builtins.print"):
            self.assertTrue(h.executer_resolution(h.Contexte(self.racine), resolution))
        chemin = self.pose.chemin_de(self.pose.GLOBAL)
        with open(chemin) as fh:
            apres = json.load(fh)
        self.assertEqual(self.pose.a_reecrire(apres), ())
        self.assertEqual(apres["hooks"]["Stop"], [autre])
        self.assertEqual(apres["permissions"], {"allow": ["Bash(ls:*)"]})
        self.assertEqual(self.verifier().statut, h.OK)

    def test_a_missing_global_script_is_offered_to_the_rewrite(self):
        self.poser(
            self.pose.GLOBAL,
            self.bloc(script="/exemple.invalid/" + self.pose.RELATIF),
        )
        resultat = self.verifier()
        self.assertEqual(resultat.statut, h.ALERTE)
        (resolution,) = self.actionnables(resultat)
        self.assertEqual(resolution.depots, [self.pose.GLOBAL])
        self.assertTrue(any("/exemple.invalid/" in d for d in resultat.details))

    def test_a_partial_install_is_offered_to_the_rewrite(self):
        reglages = json.loads(self.bloc())
        reglages["hooks"].pop("SessionEnd")
        self.poser(self.pose.GLOBAL, json.dumps(reglages))
        (resolution,) = self.actionnables(self.verifier())
        self.assertEqual(resolution.depots, [self.pose.GLOBAL])

    def test_a_missing_repository_interpreter_is_left_to_a_human(self):
        self.poser(
            self.pose.DEPOT,
            self.bloc(self.pose.DEPOT, python="interprete-exemple-invalide"),
        )
        resultat = self.verifier()
        self.assertEqual(resultat.statut, h.ALERTE)
        self.assertEqual(self.actionnables(resultat), [])
        self.assertTrue(resultat.resolutions)

    def test_both_places_are_information_without_writing(self):
        """Le journal apparie par `tool_use_id` : un événement écrit deux
        fois ne compte pas deux appels, d'où une information."""
        self.poser(self.pose.GLOBAL, self.bloc())
        self.poser(self.pose.DEPOT, self.bloc(self.pose.DEPOT, python=sys.executable))
        resultat = self.verifier()
        self.assertEqual(resultat.statut, h.INFO)
        self.assertEqual(self.actionnables(resultat), [])
        self.assertTrue(resultat.resolutions)

    def test_the_older_form_without_its_script_fails(self):
        """La forme antérieure sort en 2 sur un script introuvable : Claude
        Code est bloqué, et la réécriture reste offerte."""
        entree = {
            "hooks": [
                {
                    "type": "command",
                    "command": f"{sys.executable} /exemple.invalid/{self.pose.RELATIF}",
                }
            ]
        }
        self.poser(
            self.pose.GLOBAL,
            json.dumps({"hooks": {e: [entree] for e in self.pose.journal.EVENEMENTS}}),
        )
        resultat = self.verifier()
        self.assertEqual(resultat.statut, h.ECHEC)
        (resolution,) = self.actionnables(resultat)
        self.assertEqual(resolution.depots, [self.pose.GLOBAL])

    def test_the_older_form_with_its_script_only_warns(self):
        self.poser(self.pose.GLOBAL, self.ancienne())
        self.assertEqual(self.verifier().statut, h.ALERTE)

    def test_a_foreign_entry_of_another_shape_does_not_raise(self):
        reglages = json.loads(self.bloc())
        reglages["hooks"]["Stop"] = [{"hooks": 5}]
        self.poser(self.pose.GLOBAL, json.dumps(reglages))
        self.assertEqual(self.verifier().statut, h.OK)

    def test_unreadable_settings_are_never_offered_to_the_rewrite(self):
        self.poser(self.pose.GLOBAL, "{ pas du json")
        resultat = self.verifier()
        self.assertEqual(resultat.statut, h.ALERTE)
        self.assertEqual(self.actionnables(resultat), [])

    def test_a_refused_rewrite_is_shown_and_changes_nothing(self):
        def refuser(_endroit, racine_depot=None):
            raise OSError("refus")

        lu = []
        self.assertFalse(
            h._reposer_hooks_telemetrie(
                h.Contexte(self.racine), [self.pose.GLOBAL], lu.append, poser=refuser
            )
        )
        self.assertEqual(lu, ["❌ refus"])

    def test_the_place_labels_follow_the_installer(self):
        self.assertEqual(set(h._LIBELLES_ENDROITS), {self.pose.GLOBAL, self.pose.DEPOT})

    def test_it_is_an_immediate_check(self):
        self.assertIn(h.verifier_hooks_telemetrie, h.VERIFICATIONS_IMMEDIATES)


class TestTraductions(unittest.TestCase):
    """Chaque libellé du healthcheck a sa traduction : une clé absente
    s'afficherait en anglais dans un TODO en français."""

    def test_every_key_is_translated(self):
        source = (RACINE_DEPOT / "script/todo/healthcheck.py").read_text()
        cles = {
            n.args[0].value
            for n in ast.walk(ast.parse(source))
            if isinstance(n, ast.Call)
            and getattr(n.func, "id", None) == "t"
            and n.args
            and isinstance(n.args[0], ast.Constant)
        }
        cles |= set(h.TITRES.values())
        cles |= set(h.LIBELLES_FICHIERS.values())
        cles |= set(h.LIBELLES_DEPOTS.values())
        cles |= set(h.SECTIONS.values())
        cles |= set(h.ECARTS_GEL.values())
        cles.discard("PostgreSQL")
        self.assertEqual(sorted(cles - set(TRANSLATIONS)), [])

    def test_every_check_has_a_title(self):
        for _section, verification in h.VERIFICATIONS:
            self.assertIn(verification.__name__, h.TITRES)

    def test_every_check_has_a_one_code_point_icon(self):
        """Le sommaire aligne par len() : une icône suivie d'un sélecteur
        de variante (U+FE0F) compterait deux et décalerait sa ligne."""
        for _section, verification in h.VERIFICATIONS:
            icone = h.ICONES_VERIFICATIONS[verification.__name__]
            self.assertEqual(len(icone), 1, verification.__name__)
            self.assertTrue(h.titre(verification).startswith(f"{icone} "))


class TestImmediates(unittest.TestCase):
    def test_immediate_checks_belong_to_the_healthcheck(self):
        """Une vérification immédiate est aussi une vérification du
        bilan : sa résolution repasse par elle, et une passe la remplace."""
        toutes = {v for _s, v in h.VERIFICATIONS}
        for verification in h.VERIFICATIONS_IMMEDIATES:
            self.assertIn(verification, toutes)

    def test_a_failing_immediate_check_does_not_raise(self):
        def casse(ctx):
            raise RuntimeError("boom")

        casse.__name__ = "verifier_hooks"
        resultats = h.verifier_en_silence(h.Contexte(tempfile.gettempdir()), [casse])
        self.assertEqual(resultats[0].statut, h.ECHEC)
        self.assertEqual(resultats[0].resolutions, [])


class TestMenu(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        import sys

        sys.argv = ["todo.py"]
        from script.todo.todo import TODO

        cls.TODO = TODO

    def test_a_resolution_becomes_a_menu_entry_and_reruns_its_check(self):
        obj = self.TODO.__new__(self.TODO)
        obj._claude_context_root = lambda: tempfile.gettempdir()
        res = h.Resolution(h.freeze_resolution.REMETTRE, "🧊 X", [], [])
        manifeste = next(
            (s, v) for s, v in h.VERIFICATIONS if v is h.verifier_manifeste
        )
        appels = []

        def lancer(ctx, v=None):
            appels.append(v)
            return [
                h.Resultat(
                    h.titre(h.verifier_manifeste),
                    h.ALERTE,
                    "",
                    resolutions=[res] if len(appels) == 1 else [],
                )
            ]

        # Juste après les deux entrées de portée, que précède l'entrée
        # « Ouvrir terminaux sur » du manifeste, analysé par « 1 ».
        entree = "6"
        with (
            mock.patch.object(self.TODO, "fill_help_info", return_value=""),
            mock.patch(
                "script.todo.todo.click.prompt",
                side_effect=["1", entree, entree, "0"],
            ),
            mock.patch.object(h, "lancer", side_effect=lancer),
            mock.patch.object(h, "verifier_en_silence", return_value=[]),
            mock.patch.object(h, "executer_resolution") as executer,
        ):
            obj.prompt_healthcheck()
        executer.assert_called_once()
        self.assertIs(executer.call_args.args[1], res)
        # L'installation du cache QEMU de TODO est passée à la résolution
        # qui le rebâtit, comme le déploiement des commandes Claude.
        self.assertEqual(
            executer.call_args.kwargs["rebatir_cache_qemu"],
            obj._deploy_qemu_cache,
        )
        # La régénération de la surveillance est celle du menu Système.
        self.assertEqual(
            executer.call_args.kwargs["regenerer_surveillance"],
            obj._system_watch_installer,
        )
        # La vérification repasse ; sans résolution, l'entrée disparaît.
        self.assertEqual(appels, [None, [manifeste]])

    def test_an_immediate_check_offers_its_resolution_without_a_pass(self):
        """Un écart qu'une vérification immédiate trouve à l'ouverture
        du menu est une entrée dès le premier choix : aucune passe ne
        tourne avant qu'on la lance, puis sa vérification repasse."""
        obj = self.TODO.__new__(self.TODO)
        obj._claude_context_root = lambda: tempfile.gettempdir()
        res = h.Resolution(h.HOOKS_GIT, "🪝 X", [], [])
        hooks = next((s, v) for s, v in h.VERIFICATIONS if v is h.verifier_hooks)
        appels = []
        with (
            mock.patch.object(self.TODO, "fill_help_info", return_value=""),
            mock.patch("script.todo.todo.click.prompt", side_effect=["5", "5", "0"]),
            mock.patch.object(
                h,
                "verifier_en_silence",
                return_value=[
                    h.Resultat(
                        h.titre(h.verifier_hooks),
                        h.ALERTE,
                        "",
                        resolutions=[res],
                    )
                ],
            ),
            mock.patch.object(
                h,
                "lancer",
                side_effect=lambda ctx, v=None: (
                    appels.append(v)
                    or [h.Resultat(h.titre(h.verifier_hooks), h.OK, "")]
                ),
            ),
            mock.patch.object(h, "executer_resolution") as executer,
            mock.patch("builtins.print"),
        ):
            obj.prompt_healthcheck()
        executer.assert_called_once()
        self.assertIs(executer.call_args.args[1], res)
        # Le second « 5 » ne trouve plus d'entrée : les hooks sont posés.
        self.assertEqual(appels, [[hooks]])

    def test_entries_3_and_4_open_terminals_on_their_check(self):
        """Absentes avant toute analyse, [3] et [4] suivent « Une seule
        vérification » une fois le manifeste et les branches passés ;
        chacune passe sa vérification et en ouvre les onglets. Sa
        résolution permanente ne s'ajoute pas à la section « Résolution »."""
        obj = self.TODO.__new__(self.TODO)
        obj._claude_context_root = lambda: tempfile.gettempdir()
        menus, ouvertes = [], []
        permanente = h.resolution_terminaux(h.verifier_branches, [], "")

        def ouvrir(ctx, verification):
            ouvertes.append(verification)
            return h.Resultat(
                h.titre(verification), h.ALERTE, "", resolutions=[permanente]
            )

        with (
            mock.patch.object(
                self.TODO,
                "fill_help_info",
                side_effect=lambda choix: menus.append(choix) or "",
            ),
            mock.patch(
                "script.todo.todo.click.prompt",
                side_effect=["1", "3", "4", "0"],
            ),
            mock.patch.object(
                h,
                "lancer",
                return_value=[
                    h.Resultat(h.titre(v), h.OK, "") for v in h.VERIFICATIONS_TERMINAUX
                ],
            ),
            mock.patch.object(h, "ouvrir_terminaux", side_effect=ouvrir),
            mock.patch.object(h, "verifier_en_silence", return_value=[]),
            mock.patch("builtins.print"),
        ):
            obj.prompt_healthcheck()
        self.assertEqual(ouvertes, [h.verifier_manifeste, h.verifier_branches])
        avant = [c["prompt_description"] for c in menus[0] if "section" not in c]
        self.assertEqual(len(avant), 4, "aucune entrée avant l'analyse")
        entrees = [c["prompt_description"] for c in menus[-1] if "section" not in c]
        self.assertEqual(
            entrees[2:4],
            [
                h.libelle_terminaux(h.verifier_manifeste),
                h.libelle_terminaux(h.verifier_branches),
            ],
        )
        self.assertEqual(len(entrees), 6)
        self.assertNotIn({"section": t("Resolution")}, menus[-1], "aucune résolution")

    def test_one_check_lists_every_check_in_its_own_menu(self):
        obj = self.TODO.__new__(self.TODO)
        menus = []
        with (
            mock.patch.object(
                self.TODO,
                "fill_help_info",
                side_effect=lambda choix: menus.append(choix) or "",
            ),
            mock.patch("script.todo.todo.click.prompt", side_effect=["0"]),
            mock.patch("builtins.print"),
        ):
            self.assertIsNone(obj._healthcheck_une_verification(list(h.VERIFICATIONS)))
        self.assertEqual(
            [c["prompt_description"] for c in menus[0]],
            [h.titre(v) for _s, v in h.VERIFICATIONS],
        )

    def test_scopes_cycle_and_one_check_runs_alone(self):
        obj = self.TODO.__new__(self.TODO)
        appels = []
        with (
            mock.patch.object(self.TODO, "fill_help_info", return_value=""),
            mock.patch(
                "script.todo.todo.click.prompt",
                # 3 et 4 font tourner les portées (aucune vérification à
                # terminaux n'est passée) ; 2 ouvre la liste des
                # vérifications, 1 y choisit la première, 0 revient sans
                # rien lancer.
                side_effect=[
                    "3",
                    "4",
                    "1",
                    "2",
                    "1",
                    "2",
                    "0",
                    "3",
                    "3",
                    "1",
                    "0",
                ],
            ),
            mock.patch.object(
                h,
                "lancer",
                side_effect=lambda ctx, v=None: appels.append(
                    (ctx.portee_fichiers, ctx.portee_depots, v)
                ),
            ),
            mock.patch.object(h, "verifier_en_silence", return_value=[]),
        ):
            obj.prompt_healthcheck()
        self.assertEqual(
            appels,
            [
                (h.FICHIERS_DEPUIS_BASE, h.DEPOTS_TOUS, None),
                (h.FICHIERS_DEPUIS_BASE, h.DEPOTS_TOUS, [h.VERIFICATIONS[0]]),
                # Deux pas de plus : « tous » puis retour au début.
                (h.FICHIERS_NON_COMMITES, h.DEPOTS_TOUS, None),
            ],
        )


class TestJournaux(unittest.TestCase):
    """Les journaux de session : compte, poids, droits."""

    def setUp(self):
        self.etat = tempfile.mkdtemp(prefix="hc_journaux_")
        self.addCleanup(shutil.rmtree, self.etat, ignore_errors=True)
        env = mock.patch.dict(
            os.environ, {"XDG_STATE_HOME": self.etat, "ERPLIBRE_TODO_LOG": ""}
        )
        env.start()
        self.addCleanup(env.stop)
        self.dossier = os.path.join(self.etat, "erplibre", "todo")
        self.ctx = h.Contexte(self.etat)

    def journal(self, nom, taille, mode=0o600):
        os.makedirs(self.dossier, mode=0o700, exist_ok=True)
        chemin = os.path.join(self.dossier, nom)
        with open(chemin, "w") as fh:
            fh.write("x" * taille)
        os.chmod(chemin, mode)
        return chemin

    def test_sans_dossier_rien_encore(self):
        r = h.executer(self.ctx, h.verifier_journaux)
        self.assertEqual(r.statut, h.INFO)
        self.assertIn(t("no log yet"), r.resume)

    def test_compte_et_poids_des_seuls_journaux_du_todo(self):
        self.journal("todo_2026-01-01_10h00m00s_1.log", 1024)
        self.journal("todo_2026-01-02_10h00m00s_2.log", 2048)
        self.journal("autre.txt", 999999)
        r = h.executer(self.ctx, h.verifier_journaux)
        self.assertEqual(r.statut, h.OK)
        self.assertIn(f"2 {t('logs')}, 3.0 Kio", r.resume)
        self.assertTrue(r.commandes)

    def test_un_journal_lisible_par_d_autres_alerte(self):
        self.journal("todo_2026-01-01_10h00m00s_1.log", 10, mode=0o644)
        r = h.executer(self.ctx, h.verifier_journaux)
        self.assertEqual(r.statut, h.ALERTE)
        self.assertIn("todo_2026-01-01_10h00m00s_1.log", r.details[-1])

    def test_desactive_par_la_variable(self):
        with mock.patch.dict(os.environ, {"ERPLIBRE_TODO_LOG": "0"}):
            r = h.executer(self.ctx, h.verifier_journaux)
        self.assertEqual(r.statut, h.SAUTE)

    def test_un_secret_dans_un_journal_alerte_sans_etre_recopie(self):
        cle = "AKIA" + "Z" * 16
        chemin = self.journal("todo_2026-01-01_10h00m00s_1.log", 0)
        with open(chemin, "w") as fh:
            fh.write("ligne propre\nexport CLE=" + cle + "\n")
        r = h.executer(self.ctx, h.verifier_journaux)
        self.assertEqual(r.statut, h.ALERTE)
        texte = "\n".join(r.details)
        self.assertIn("todo_2026-01-01_10h00m00s_1.log:2", texte)
        self.assertNotIn(cle, texte)

    def test_la_session_en_cours_est_nommee(self):
        from script.todo import todo_journal

        chemin = todo_journal.ouvrir()
        self.addCleanup(todo_journal.fermer)
        r = h.executer(self.ctx, h.verifier_journaux)
        detail = [d for d in r.details if d.startswith(t("current session:"))]
        self.assertEqual(len(detail), 1)
        self.assertIn(os.path.basename(chemin), detail[0])
        self.assertIn(t("display copied"), detail[0])

    def test_au_dela_du_seuil_alerte(self):
        self.journal("todo_2026-01-01_10h00m00s_1.log", 10)
        with mock.patch.object(h, "JOURNAUX_ALERTE", 5):
            r = h.executer(self.ctx, h.verifier_journaux)
        self.assertEqual(r.statut, h.ALERTE)


class TestSurveillance(unittest.TestCase):
    """verifier_surveillance : les pièces de la surveillance sous un HOME
    temporaire, son état remplacé ; aucune commande ne se lance."""

    def setUp(self):
        import sys

        sys.argv = ["todo.py"]
        from test.test_system_watch_menu import (
            environnement,
            etat_watch,
            installe,
        )

        self.etat_watch = etat_watch
        self.installe = installe
        self.tmp = tempfile.mkdtemp(prefix="hc_watch_")
        self.addCleanup(shutil.rmtree, self.tmp)
        for patch in (
            mock.patch.dict(os.environ, environnement(self.tmp)),
            mock.patch("subprocess.run", side_effect=AssertionError),
        ):
            patch.start()
            self.addCleanup(patch.stop)
        self.etat = mock.patch.object(h.system_watch_service, "etat").start()
        self.addCleanup(mock.patch.stopall)
        self.ctx = h.Contexte(self.tmp)
        self.chemins = h.system_watch_service.chemins()

    def poser(self, *pieces):
        for piece in pieces:
            ecrire(self.tmp, self.chemins[piece], "# piece\n")

    def verifier(self):
        return h.executer(self.ctx, h.verifier_surveillance)

    def test_not_installed_is_skipped_without_reading_its_state(self):
        r = self.verifier()
        self.assertEqual(r.statut, h.SAUTE)
        self.assertEqual(r.resume, t("watch not installed"))
        self.assertEqual(r.resolutions, [])
        self.etat.assert_not_called()
        self.assertTrue(any(c.startswith("test -f ") for c in r.commandes))

    def test_a_copy_alone_is_not_installed(self):
        # Une copie sans unité n'est lancée par rien : la définition de
        # system_watch_service.installe la dit non installée.
        self.poser("copie")
        r = self.verifier()
        self.assertEqual(r.statut, h.SAUTE)
        self.etat.assert_not_called()

    def test_installed_and_up_to_date_is_ok(self):
        self.poser("copie", "service", "timer")
        self.etat.return_value = self.installe(self.tmp)
        avant = sorted(os.walk(self.tmp))
        r = self.verifier()
        self.assertEqual(r.statut, h.OK, r.resume)
        self.assertEqual(r.resolutions, [])
        # La vérification n'écrit rien.
        self.assertEqual(sorted(os.walk(self.tmp)), avant)

    def test_each_gap_alerts_with_the_regenerate_resolution(self):
        self.poser("copie", "service", "timer")
        cas = {
            "stale": {"copie_perimee": True},
            "no copy": {"copie_presente": False, "copie_perimee": None},
            "no interpreter": {"python_present": False},
            "failed pass": {
                "dernier": {
                    "fin": "Sun 2026-03-01 10:00:00 UTC",
                    "code": 1,
                    "resultat": "exit-code",
                }
            },
            "partial": {"timer_present": False},
        }
        for nom, valeurs in cas.items():
            with self.subTest(nom):
                self.etat.return_value = self.installe(self.tmp, **valeurs)
                r = self.verifier()
                self.assertEqual(r.statut, h.ALERTE)
                self.assertEqual([x.cle for x in r.resolutions], [h.SURVEILLANCE])
                self.assertTrue(r.resolutions[0].actionnable)

    def test_a_silent_systemctl_is_not_a_failed_pass(self):
        self.poser("copie", "service", "timer")
        self.etat.return_value = self.installe(self.tmp, dernier=None)
        self.assertEqual(self.verifier().statut, h.OK)

    def test_the_commands_of_the_state_are_noted(self):
        self.poser("service")
        fait = subprocess.CompletedProcess([], 0, stdout="active\n")

        def etat(lancer):
            lancer(["systemctl", "--user", "is-active", "x.timer"])
            return self.installe(self.tmp)

        self.etat.side_effect = etat
        with mock.patch("subprocess.run", return_value=fait):
            r = self.verifier()
        self.assertIn("systemctl --user is-active x.timer", r.commandes)


class TestResolutionSurveillance(unittest.TestCase):
    def test_the_resolution_runs_the_regeneration_of_todo(self):
        regenerer = mock.Mock(return_value=True)
        res = h.Resolution(h.SURVEILLANCE, "X", [])
        self.assertTrue(
            h.executer_resolution(
                h.Contexte(tempfile.gettempdir()),
                res,
                demander=mock.Mock(side_effect=AssertionError),
                sortie=mock.Mock(),
                regenerer_surveillance=regenerer,
            )
        )
        regenerer.assert_called_once_with()

    def test_without_todo_nothing_changes(self):
        sortie = mock.Mock()
        self.assertFalse(
            h.executer_resolution(
                h.Contexte(tempfile.gettempdir()),
                h.Resolution(h.SURVEILLANCE, "X", []),
                sortie=sortie,
            )
        )
        sortie.assert_called_once_with(t("Nothing changed."))


def _banc():
    import sys

    sys.argv = ["todo.py"]
    from test.test_system_watch_menu import Banc

    return Banc


class TestRegenererDepuisLeBilan(_banc()):
    """La résolution lancée avec la régénération du menu Système : le plan
    de régénération, puis appliquer, puis les commandes après un oui."""

    def setUp(self):
        super().setUp()
        from test.test_system_watch_menu import installe

        self.etat.return_value = installe(self.racine)
        self.ordre = mock.Mock()
        self.ordre.attach_mock(
            self.patcher(
                h.system_watch_service,
                "plan_regenerer",
                wraps=h.system_watch_service.plan_regenerer,
            ),
            "plan_regenerer",
        )
        self.ordre.attach_mock(
            self.patcher(
                h.system_watch_service,
                "plan_installer",
                wraps=h.system_watch_service.plan_installer,
            ),
            "plan_installer",
        )
        from script.todo import system_plan_menu

        self.ordre.attach_mock(
            self.patcher(
                system_plan_menu, "appliquer", wraps=system_plan_menu.appliquer
            ),
            "appliquer",
        )

    def resoudre(self, reponse):
        with mock.patch("builtins.input", side_effect=[reponse]):
            return h.executer_resolution(
                h.Contexte(self.racine),
                h.Resolution(h.SURVEILLANCE, "X", []),
                sortie=mock.Mock(),
                regenerer_surveillance=self.todo._system_watch_installer,
            )

    def test_yes_regenerates_then_applies_then_restarts(self):
        self.assertTrue(self.resoudre("o"))
        self.assertEqual(
            [appel[0] for appel in self.ordre.mock_calls],
            ["plan_regenerer", "appliquer"],
        )
        self.assertEqual(
            self.lances()[-1],
            "systemctl --user try-restart erplibre-system-watch.timer",
        )

    def test_no_launches_nothing(self):
        self.assertFalse(self.resoudre("n"))
        self.todo.execute.exec_command_live.assert_not_called()


if __name__ == "__main__":
    unittest.main()
