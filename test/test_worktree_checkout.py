#!/usr/bin/env python3
# © 2021-2026 TechnoLibre (http://www.technolibre.ca)
# License AGPL-3.0 or later (http://www.gnu.org/licenses/agpl)

"""Les checkouts de travail : une migration de plus, un ERPLibre de plus.

Les commandes git et repo passent par un runner factice : ces tests
vérifient ce qui est demandé et ce qui est écrit sur disque, sans réseau ni
dépôts. Le vrai parcours (création, Odoo 18, installation de base, retrait)
se rejoue à la main par script/git/worktree_checkout.py.
"""

import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from unittest import mock

RACINE = os.path.normpath(os.path.join(os.path.dirname(__file__), ".."))
sys.path.append(RACINE)

from script.git import worktree_checkout as wt  # noqa: E402
from script.todo import migration_state, todo_upgrade  # noqa: E402

REGLAGES = {
    "location": "common",
    "root": None,
    "reference": "main",
    "mirror": "/nulle/part",
}


class Runner:
    """Note chaque commande ; « git worktree add » crée le dossier."""

    def __init__(self):
        self.lst = []

    def __call__(self, argv, cwd=None):
        self.lst.append((list(argv), cwd))
        if argv[:3] == ["git", "worktree", "add"]:
            os.makedirs(os.path.join(argv[-2], ".repo"), exist_ok=True)
        return subprocess.CompletedProcess(argv, 0)

    def avec(self, mot):
        return [a for a, _cwd in self.lst if mot in a]


class Base(unittest.TestCase):
    def setUp(self):
        self.dossier = tempfile.TemporaryDirectory()
        self.addCleanup(self.dossier.cleanup)
        self.principal = os.path.join(self.dossier.name, "erplibre")
        os.makedirs(os.path.join(self.principal, ".repo", "local_manifests"))
        with open(
            os.path.join(
                self.principal, ".repo", "local_manifests", "erplibre.xml"
            ),
            "w",
        ) as fichier:
            fichier.write(
                "<manifest>"
                '<project name="m.git" path="script/OCA_migrator"'
                ' groups="odoo"/>'
                '<project name="odoo.git" path="odoo18.0/odoo"'
                ' groups="odoo,odoo18.0"/>'
                '<project name="a.git" path="odoo18.0/addons/a"'
                ' groups="addons,odoo18.0"/>'
                "</manifest>"
            )
        os.makedirs(os.path.join(self.principal, ".venv.erplibre"))
        os.makedirs(os.path.join(self.principal, "conf"))
        with open(os.path.join(self.principal, wt.VERSIONS_FILE), "w") as f:
            json.dump(
                {
                    "odoo18.0_python3.12.16": {"odoo_version": "18.0"},
                    "odoo12.0_python3.7.17": {"odoo_version": "12.0"},
                },
                f,
            )
        os.makedirs(os.path.join(self.principal, "private", "odoo"))
        subprocess.run(
            ["git", "init", "-q", "-b", "dev", self.principal], check=True
        )
        self.reglages = dict(
            REGLAGES, root=os.path.join(self.dossier.name, "wt")
        )

    def creer(self, nom="client_a", **kwargs):
        runner = Runner()
        chemin = wt.create(
            nom,
            principal=self.principal,
            reglages=self.reglages,
            runner=runner,
            **kwargs,
        )
        return chemin, runner


class TestWhereTheyLive(unittest.TestCase):
    def test_common_folder_by_default(self):
        self.assertEqual(
            wt.path_for("a", "/g/erplibre", dict(REGLAGES, root="/w")),
            "/w/a",
        )

    def test_beside_the_main_checkout(self):
        self.assertEqual(
            wt.path_for("a", "/g/erplibre", dict(REGLAGES, location="beside")),
            "/g/erplibre_a",
        )

    def test_a_name_is_a_plain_word(self):
        for nom in ("", "../x", "a b", "A", "x/y"):
            with self.assertRaises(wt.Refused, msg=nom):
                wt.check_name(nom)
        wt.check_name("client_a-2")


class TestCreate(Base):
    def test_a_deleted_but_registered_checkout_is_pruned_first(self):
        # Un vrai checkout, dont le dossier est ensuite effacé à la main :
        # git le garde inscrit et refuserait le même chemin.
        env = dict(
            os.environ,
            GIT_AUTHOR_NAME="x",
            GIT_AUTHOR_EMAIL="x@example.invalid",
            GIT_COMMITTER_NAME="x",
            GIT_COMMITTER_EMAIL="x@example.invalid",
        )
        subprocess.run(
            ["git", "commit", "-q", "--allow-empty", "-m", "x"],
            cwd=self.principal,
            check=True,
            env=env,
        )
        dest = wt.path_for("client_a", self.principal, self.reglages)
        subprocess.run(
            ["git", "worktree", "add", "-q", "--detach", dest, "HEAD"],
            cwd=self.principal,
            check=True,
        )
        shutil.rmtree(dest)
        self.assertTrue(wt.registered_missing(dest, self.principal))
        _chemin, runner = self.creer()
        commandes = [a for a, _cwd in runner.lst]
        self.assertLess(
            commandes.index(["git", "worktree", "prune"]),
            next(i for i, a in enumerate(commandes) if a[:3] == ["git", "worktree", "add"]),
        )

    def test_nothing_pruned_when_the_path_is_free(self):
        _chemin, runner = self.creer()
        self.assertNotIn(["git", "worktree", "prune"], [a for a, _c in runner.lst])

    def test_it_borrows_the_objects_and_starts_with_base_only(self):
        chemin, runner = self.creer()
        self.assertEqual(
            chemin, os.path.join(self.reglages["root"], "client_a")
        )
        (init,) = runner.avec("init")
        self.assertIn(f"--reference={self.principal}", init)
        self.assertEqual(
            init[init.index("-g") + 1], "base,path:script/OCA_migrator"
        )
        self.assertEqual(init[init.index("-b") + 1], "dev")
        self.assertTrue(runner.avec("sync"))

    def poser_profondeur(self, profondeur):
        config = os.path.join(self.principal, ".repo", "manifests.git", "config")
        os.makedirs(os.path.dirname(config), exist_ok=True)
        subprocess.run(
            ["git", "config", "--file", config, "repo.depth", profondeur],
            check=True,
        )

    def test_a_shallow_main_gives_its_depth_and_lends_no_objects(self):
        self.poser_profondeur("1")
        _chemin, runner = self.creer()
        (init,) = runner.avec("init")
        self.assertIn("--depth=1", init)
        self.assertFalse([a for a in init if a.startswith("--reference")])

    def test_a_full_main_keeps_lending_its_objects(self):
        _chemin, runner = self.creer()
        (init,) = runner.avec("init")
        self.assertFalse([a for a in init if a.startswith("--depth")])

    def test_a_dedicated_mirror_stays_a_reference_for_a_shallow_main(self):
        self.poser_profondeur("1")
        self.assertEqual(
            wt.init_source_args(self.principal, "/srv/miroir"),
            ["--depth=1", "--reference=/srv/miroir"],
        )

    def test_the_marker_and_the_shared_links(self):
        chemin, _ = self.creer(venv="create")
        marker = wt.read_marker(chemin)
        self.assertEqual(marker["main"], self.principal)
        self.assertEqual(marker["venv"], "create")
        self.assertEqual(marker["groups"], ["base"])
        self.assertTrue(marker["manifest"])
        for relatif in (".venv.erplibre", os.path.join("private", "odoo")):
            self.assertEqual(
                os.readlink(os.path.join(chemin, relatif)),
                os.path.join(self.principal, relatif),
            )
        # Le cluster de migration est UN par machine, même absent encore :
        # le dossier est créé dans le principal, puis lié.
        self.assertEqual(
            os.readlink(os.path.join(chemin, "private", "postgresql")),
            os.path.join(self.principal, "private", "postgresql"),
        )
        # L'état de la migration, lui, reste propre au checkout.
        self.assertFalse(
            os.path.islink(os.path.join(chemin, migration_state.STATE_DIR))
        )

    def test_an_existing_path_is_refused(self):
        self.creer()
        with self.assertRaises(wt.Refused):
            self.creer()

    def test_the_mirror_must_exist_first(self):
        with self.assertRaises(wt.Refused):
            self.creer(reference="mirror")

    def test_a_checkout_made_from_a_checkout_borrows_from_the_main(self):
        chemin, _ = self.creer()
        self.assertEqual(wt.main_root(chemin), self.principal)


class TestPrivateFiles(Base):
    """Les fichiers privés que lit l'outillage suivent le checkout."""

    def ecrire(self, relatif, texte="x\n"):
        chemin = os.path.join(self.principal, relatif)
        os.makedirs(os.path.dirname(chemin), exist_ok=True)
        with open(chemin, "w") as fichier:
            fichier.write(texte)

    def setUp(self):
        super().setUp()
        self.ecrire(
            wt.PRIVATE_MANIFEST_LIST,
            "filepath,name\n"
            "private/manifest/projet_fictif.xml,fictif\n"
            "private/manifest/absent.xml,absent\n"
            "private/conf/addons_path_private.txt,propre\n"
            "../hors_racine.xml,hors\n",
        )
        self.ecrire(
            os.path.join("private", "manifest", "projet_fictif.xml"),
            '<manifest><project name="p.git" path="odoo18.0/addons/p"/>'
            "</manifest>",
        )
        self.ecrire(os.path.join("private", "conf", "addons_path_private.txt"))
        self.ecrire(wt.PRIVATE_NAMES, "nomfictif\n")

    def test_the_list_its_manifests_and_the_names_are_linked(self):
        chemin, _ = self.creer()
        for relatif in (
            wt.PRIVATE_MANIFEST_LIST,
            os.path.join("private", "manifest", "projet_fictif.xml"),
            wt.PRIVATE_NAMES,
        ):
            self.assertEqual(
                os.readlink(os.path.join(chemin, relatif)),
                os.path.join(self.principal, relatif),
            )
        self.assertEqual(
            wt.read_marker(chemin)["links"],
            [
                wt.PRIVATE_MANIFEST_LIST,
                os.path.join("private", "manifest", "projet_fictif.xml"),
                wt.PRIVATE_NAMES,
            ],
        )

    def test_private_conf_missing_and_outside_files_are_not_linked(self):
        chemin, _ = self.creer()
        self.assertFalse(os.path.lexists(os.path.join(chemin, "private", "conf")))
        self.assertFalse(
            os.path.lexists(
                os.path.join(chemin, "private", "manifest", "absent.xml")
            )
        )
        self.assertFalse(
            os.path.lexists(os.path.join(os.path.dirname(chemin), "hors_racine.xml"))
        )
        # Seuls private/odoo et private/postgresql naissent dans le principal.
        self.assertFalse(
            os.path.exists(
                os.path.join(self.principal, "private", "manifest", "absent.xml")
            )
        )

    def test_private_only_paths_sees_the_private_repo(self):
        from script.git.git_tool import GitTool

        chemin, _ = self.creer()
        self.assertIn(
            "odoo18.0/addons/p", GitTool().private_only_paths(repo_path=chemin)
        )

    def test_an_existing_target_is_kept(self):
        with mock.patch.object(
            wt, "SHARED", wt.SHARED + (os.path.join("private", "manifest"),)
        ):
            chemin, _ = self.creer()
        # Le dossier lié porte déjà le manifeste : rien de plus n'est lié.
        self.assertNotIn(
            os.path.join("private", "manifest", "projet_fictif.xml"),
            wt.read_marker(chemin)["links"],
        )

    def test_nothing_is_linked_without_the_files(self):
        shutil.rmtree(os.path.join(self.principal, "private", "manifest"))
        os.remove(os.path.join(self.principal, wt.PRIVATE_MANIFEST_LIST))
        os.remove(os.path.join(self.principal, wt.PRIVATE_NAMES))
        chemin, _ = self.creer()
        self.assertEqual(wt.read_marker(chemin)["links"], [])
        self.assertFalse(
            os.path.lexists(os.path.join(chemin, wt.PRIVATE_MANIFEST_LIST))
        )

    def test_remove_unlinks_them_and_keeps_their_targets(self):
        chemin, _ = self.creer()
        unlinked = []
        vrai_unlink = os.unlink

        def noter(cible):
            unlinked.append(cible)
            vrai_unlink(cible)

        with mock.patch.object(wt.os, "unlink", side_effect=noter):
            with mock.patch.object(wt, "_rmtree_force"):
                with self.assertRaises(wt.Refused):
                    wt.remove(chemin, runner=Runner())
        for relatif in (
            wt.PRIVATE_MANIFEST_LIST,
            os.path.join("private", "manifest", "projet_fictif.xml"),
            wt.PRIVATE_NAMES,
        ):
            self.assertIn(os.path.join(chemin, relatif), unlinked)
            self.assertTrue(
                os.path.isfile(os.path.join(self.principal, relatif))
            )


class TestImageDbGuard(Base):
    def test_every_sync_guards_image_db(self):
        with mock.patch.object(wt, "_guard_image_db") as garde:
            chemin, _ = self.creer()
            garde.assert_called_once_with(chemin)
            os.makedirs(os.path.join(chemin, "odoo18.0", "odoo"))
            wt.add_version("18", racine=chemin, venv="create", runner=Runner())
        self.assertEqual(garde.call_count, 2)
        garde.assert_called_with(chemin)

    def test_the_clone_of_the_checkout_excludes_zip(self):
        racine = os.path.join(self.dossier.name, "checkout")
        clone = os.path.join(racine, "image_db")
        subprocess.run(["git", "init", "-q", clone], check=True)
        wt._guard_image_db(racine)
        with open(os.path.join(clone, ".git", "info", "exclude")) as fichier:
            self.assertIn("*.zip", fichier.read().splitlines())


class TestAddVersion(Base):
    def setUp(self):
        super().setUp()
        os.makedirs(
            os.path.join(self.principal, ".venv.odoo18.0_python3.12.16")
        )
        with open(os.path.join(self.principal, wt.STATE_FILE), "w") as fichier:
            json.dump(
                {
                    "odoo_versions": {
                        "18.0": {"installed": True, "python": "3.12.16"}
                    }
                },
                fichier,
            )
        self.chemin, _ = self.creer()
        os.makedirs(os.path.join(self.chemin, "odoo18.0", "odoo"))

    def test_link_mode_syncs_the_group_and_links_the_venv(self):
        runner = Runner()
        wt.add_version("18", racine=self.chemin, runner=runner)
        (init,) = runner.avec("init")
        self.assertEqual(
            init[init.index("-g") + 1],
            "base,path:script/OCA_migrator,odoo18.0",
        )
        self.assertIn("-m", init)
        self.assertEqual(
            os.readlink(
                os.path.join(self.chemin, ".venv.odoo18.0_python3.12.16")
            ),
            os.path.join(self.principal, ".venv.odoo18.0_python3.12.16"),
        )
        self.assertTrue(
            os.path.isdir(
                os.path.join(self.chemin, "odoo18.0", "addons", "addons")
            )
        )
        with open(os.path.join(self.chemin, wt.INSTALLED)) as fichier:
            self.assertEqual(fichier.read().split(), ["odoo18.0"])
        with open(os.path.join(self.chemin, wt.STATE_FILE)) as fichier:
            entree = json.load(fichier)["odoo_versions"]["18.0"]
        self.assertEqual(entree["python"], "3.12.16")
        self.assertEqual(
            wt.read_marker(self.chemin)["groups"], ["base", "odoo18.0"]
        )

    def test_the_first_version_becomes_the_active_one(self):
        runner = Runner()
        wt.add_version("18", racine=self.chemin, runner=runner)
        self.assertEqual(runner.lst[-1][0], ["make", "switch_odoo_18"])
        with open(os.path.join(self.chemin, ".odoo-version"), "w") as f:
            f.write("18.0")
        runner = Runner()
        wt.add_version("18", racine=self.chemin, runner=runner)
        self.assertFalse(runner.avec("make"))

    def test_only_the_projects_of_the_new_version_are_synced(self):
        runner = Runner()
        with mock.patch.object(
            wt, "_git_out", return_value="odoo18.0/odoo\nodoo18.0/addons/a"
        ) as liste:
            wt.add_version("18", racine=self.chemin, runner=runner)
        self.assertIn(
            ["list", "-a", "-g", "odoo18.0", "-p"],
            [c.args[0][2:] for c in liste.call_args_list],
        )
        (sync,) = runner.avec("sync")
        self.assertEqual(sync[-2:], ["odoo18.0/odoo", "odoo18.0/addons/a"])

    def test_a_failed_sync_is_tried_once_more(self):
        class UneFois(Runner):
            def __call__(self, argv, cwd=None):
                fait = super().__call__(argv, cwd)
                if "sync" in argv and len(self.avec("sync")) == 1:
                    return subprocess.CompletedProcess(argv, 1)
                return fait

        runner = UneFois()
        wt.add_version("18", racine=self.chemin, runner=runner)
        self.assertEqual(len(runner.avec("sync")), 2)
        self.assertIn("--retry-fetches=3", runner.avec("sync")[0])

    def test_twice_does_not_repeat_the_group(self):
        wt.add_version("18", racine=self.chemin, runner=Runner())
        runner = Runner()
        wt.add_version("18.0", racine=self.chemin, runner=runner)
        self.assertFalse(runner.avec("init"))
        with open(os.path.join(self.chemin, wt.INSTALLED)) as fichier:
            self.assertEqual(fichier.read().split(), ["odoo18.0"])

    def test_create_mode_installs_locally_without_touching_repos(self):
        runner = Runner()
        wt.add_version("18", racine=self.chemin, venv="create", runner=runner)
        self.assertTrue(runner.avec("./script/install/install_locally.sh"))
        self.assertFalse(
            os.path.lexists(
                os.path.join(self.chemin, ".venv.odoo18.0_python3.12.16")
            )
        )

    def test_a_version_without_its_core_is_not_marked_installed(self):
        os.rmdir(os.path.join(self.chemin, "odoo18.0", "odoo"))
        with self.assertRaises(wt.Refused):
            wt.add_version("18", racine=self.chemin, runner=Runner())
        self.assertFalse(
            os.path.exists(os.path.join(self.chemin, wt.INSTALLED))
        )

    def test_an_unknown_version_is_refused(self):
        with self.assertRaises(wt.Refused):
            wt.add_version("7", racine=self.chemin, runner=Runner())


class TestRemove(Base):
    def test_a_running_migration_keeps_its_checkout(self):
        chemin, _ = self.creer()
        tenir = subprocess.Popen(
            [
                sys.executable,
                "-c",
                "import sys, time; sys.path.insert(0, %r);"
                "from script.todo.todo_upgrade import migration_lock;"
                "lock = migration_lock(%r); lock.__enter__();"
                "print('tenu', flush=True); time.sleep(30)"
                % (RACINE, os.path.join(chemin, migration_state.LOCK)),
            ],
            stdout=subprocess.PIPE,
            text=True,
        )
        try:
            self.assertEqual(tenir.stdout.readline().strip(), "tenu")
            self.assertTrue(wt.is_busy(chemin))
            with self.assertRaises(wt.Refused):
                wt.remove(chemin, runner=Runner())
        finally:
            tenir.kill()
            tenir.wait()
        self.assertFalse(wt.is_busy(chemin))

    def test_the_links_go_first_and_their_targets_stay(self):
        chemin, _ = self.creer()
        runner = Runner()
        wt.remove(chemin, runner=runner)
        self.assertFalse(
            os.path.lexists(os.path.join(chemin, ".venv.erplibre"))
        )
        self.assertTrue(
            os.path.isdir(os.path.join(self.principal, ".venv.erplibre"))
        )
        self.assertIn(
            ["git", "worktree", "remove", "--force", chemin],
            [argv for argv, _cwd in runner.lst],
        )

    def test_a_folder_git_leaves_behind_is_erased_then_pruned(self):
        # Le faux runner n'efface rien : le dossier reste comme après un
        # « git worktree remove » qui retire l'entrée mais pas le dossier.
        chemin, _ = self.creer()
        runner = Runner()
        self.assertEqual(wt.remove(chemin, runner=runner), chemin)
        self.assertFalse(os.path.lexists(chemin))
        self.assertEqual(runner.lst[-1][0], ["git", "worktree", "prune"])

    def test_a_read_only_folder_does_not_keep_the_checkout(self):
        chemin, _ = self.creer()
        bloque = os.path.join(chemin, "odoo12.0", "addons", "lecture")
        os.makedirs(bloque)
        with open(os.path.join(bloque, "f.py"), "w") as fichier:
            fichier.write("x = 1\n")
        os.chmod(bloque, 0o555)
        self.addCleanup(
            lambda: os.path.isdir(bloque) and os.chmod(bloque, 0o755)
        )
        wt.remove(chemin, runner=Runner())
        self.assertFalse(os.path.lexists(chemin))

    def test_what_cannot_be_erased_is_refused_and_named(self):
        chemin, _ = self.creer()
        runner = Runner()
        with mock.patch.object(wt, "_rmtree_force"):
            with self.assertRaises(wt.Refused) as refus:
                wt.remove(chemin, runner=runner)
        self.assertIn(chemin, refus.exception.args[0])
        self.assertEqual(runner.avec("prune"), [])

    def orphelin(self, cwd, programme="odoo-bin"):
        """Un processus détaché, chef de son groupe, qui tourne dans cwd ;
        son script porte le nom programme, comme un lanceur Odoo.

        Rendu une fois l'interpréteur démarré : Python résout son dossier
        courant à l'initialisation, et un test qui retire ce dossier avant
        tuerait l'enfant au lieu de le laisser orphelin."""
        script = os.path.join(self.dossier.name, "bin", programme)
        os.makedirs(os.path.dirname(script), exist_ok=True)
        with open(script, "w") as fichier:
            fichier.write(
                "import sys, time\n"
                "sys.stdout.write('pret\\n')\n"
                "sys.stdout.flush()\n"
                "time.sleep(60)\n"
            )
        dedans = subprocess.Popen(
            [sys.executable, script],
            cwd=cwd,
            start_new_session=True,
            stdout=subprocess.PIPE,
        )
        self.addCleanup(dedans.stdout.close)
        self.addCleanup(dedans.wait)
        self.addCleanup(lambda: dedans.poll() is None and dedans.kill())
        self.assertEqual(dedans.stdout.readline(), b"pret\n")
        return dedans

    @unittest.skipUnless(os.path.isdir("/proc"), "/proc absent")
    def test_a_detached_server_inside_is_stopped_before_removal(self):
        chemin, _ = self.creer()
        dedans = self.orphelin(chemin)
        with mock.patch("sys.stdout"):
            wt.remove(chemin, runner=Runner())
        self.assertIsNotNone(dedans.wait(timeout=15))
        self.assertFalse(os.path.lexists(chemin))

    @unittest.skipUnless(os.path.isdir("/proc"), "/proc absent")
    def test_a_server_in_a_deleted_folder_is_still_found(self):
        dossier = os.path.join(self.dossier.name, "parti")
        os.makedirs(dossier)
        dedans = self.orphelin(dossier)
        os.rmdir(dossier)
        self.assertIn(dedans.pid, wt._holder_pids(dossier))
        with mock.patch("sys.stdout"):
            self.assertEqual(len(wt.stop_holders(dossier, grace=5)), 1)
        self.assertIsNotNone(dedans.wait(timeout=15))

    @unittest.skipUnless(os.path.isdir("/proc"), "/proc absent")
    def test_what_is_not_an_odoo_server_is_left_running(self):
        # Un shell, un éditeur ou un serveur tmux ouvert dans le dossier.
        dossier = os.path.join(self.dossier.name, "garde")
        os.makedirs(dossier)
        dedans = self.orphelin(dossier, programme="editeur")
        with mock.patch("sys.stdout"):
            self.assertEqual(wt.stop_holders(dossier, grace=1), [])
        self.assertIsNone(dedans.poll())
        self.assertIn(dedans.pid, wt._holder_pids(dossier))

    @unittest.skipUnless(os.path.isdir("/proc"), "/proc absent")
    def test_a_folder_reached_through_a_link_is_still_matched(self):
        vrai = os.path.join(self.dossier.name, "vrai")
        os.makedirs(vrai)
        lien = os.path.join(self.dossier.name, "lien")
        os.symlink(vrai, lien)
        dedans = self.orphelin(vrai)
        self.assertIn(dedans.pid, wt._holder_pids(lien))

    def test_a_sibling_with_a_longer_name_is_not_held(self):
        chemin, _ = self.creer()
        voisin = chemin + "_2"
        os.makedirs(voisin)
        dedans = self.orphelin(voisin)
        self.assertNotIn(dedans.pid, wt._holder_pids(chemin))

    def test_the_caller_itself_is_never_stopped(self):
        chemin, _ = self.creer()
        self.addCleanup(os.chdir, os.getcwd())
        os.chdir(chemin)
        self.assertNotIn(os.getpid(), wt._holder_pids(chemin))

    @unittest.skipUnless(os.path.isdir("/proc"), "/proc absent")
    def test_a_process_inside_is_named(self):
        chemin, _ = self.creer()
        dedans = subprocess.Popen(
            [sys.executable, "-c", "import time; time.sleep(30)"], cwd=chemin
        )
        self.addCleanup(dedans.wait)
        self.addCleanup(dedans.kill)
        self.assertTrue(
            any(h.startswith(f"{dedans.pid} ") for h in wt._holders(chemin))
        )


class TestTheMigrationUsesThem(unittest.TestCase):
    def upgrade(self):
        upgrade = todo_upgrade.TodoUpgrade.__new__(todo_upgrade.TodoUpgrade)
        upgrade.dct_progression = {}
        return upgrade

    def test_enter_creates_one_and_runs_the_migration_there(self):
        upgrade = self.upgrade()
        with (
            mock.patch.object(upgrade, "ask", side_effect=["", "", "", ""]),
            mock.patch.object(wt, "list_worktrees", return_value=[]),
            mock.patch.object(wt, "create", return_value="/w/m") as create,
            mock.patch.object(wt, "remove") as remove,
            mock.patch.object(todo_upgrade.subprocess, "call") as call,
            mock.patch("builtins.print"),
        ):
            self.assertEqual(upgrade.run_in_worktree(), "/w/m")
        self.assertEqual(create.call_args.kwargs["venv"], "link")
        call.assert_called_once_with(["./todo.sh", "migration"], cwd="/w/m")
        remove.assert_not_called()

    def test_a_free_checkout_is_resumed(self):
        upgrade = self.upgrade()
        libre = {"name": "a", "path": "/w/a", "busy": False, "versions": []}
        with (
            mock.patch.object(upgrade, "ask", side_effect=["1", "y"]),
            mock.patch.object(wt, "list_worktrees", return_value=[libre]),
            mock.patch.object(wt, "create") as create,
            mock.patch.object(wt, "remove") as remove,
            mock.patch.object(todo_upgrade.subprocess, "call") as call,
            mock.patch("builtins.print"),
        ):
            upgrade.run_in_worktree()
        create.assert_not_called()
        call.assert_called_once_with(["./todo.sh", "migration"], cwd="/w/a")
        remove.assert_called_once_with("/w/a")

    def test_only_the_database_migration_offers_one(self):
        upgrade = self.upgrade()
        with (
            mock.patch.object(
                todo_upgrade,
                "migration_lock",
                side_effect=todo_upgrade.MigrationBusy("1 x"),
            ),
            mock.patch.object(
                todo_upgrade.TodoUpgrade, "run_in_worktree"
            ) as offre,
            mock.patch("builtins.print"),
        ):
            upgrade.execute_module_upgrade()
            offre.assert_not_called()
            upgrade.execute_odoo_upgrade()
            offre.assert_called_once()

    def test_a_missing_version_is_added_not_installed(self):
        import inspect

        source = inspect.getsource(
            todo_upgrade.TodoUpgrade.execute_odoo_upgrade
        )
        bloc = source[source.index("if worktree_marker():") :][:400]
        self.assertIn("worktree_checkout.py", bloc)
        self.assertIn("add-version", bloc)
        self.assertIn("make install_odoo_", bloc)

    def test_todo_runs_the_migration_from_the_command_line(self):
        with open(
            os.path.join(RACINE, "script", "todo", "todo.py")
        ) as fichier:
            source = fichier.read()
        bloc = source[source.index('if sys.argv[1:2] == ["migration"]:') :][
            :200
        ]
        self.assertIn("todo._update_odoo_migration(", bloc)
        self.assertIn("parse_migration_args(sys.argv[2:])", bloc)


class TestPrune(Base):
    """Un checkout dont le dossier a disparu : ses serveurs s'arrêtent et
    git l'oublie ; un dossier présent est refusé."""

    def test_a_vanished_checkout_is_stopped_then_pruned(self):
        chemin = os.path.join(self.dossier.name, "wt", "parti")
        runner = Runner()
        with mock.patch.object(wt, "stop_holders") as arret:
            wt.prune(chemin, self.principal, runner=runner)
        arret.assert_called_once_with(chemin)
        self.assertEqual(runner.lst[-1][0], ["git", "worktree", "prune"])

    def test_a_folder_still_there_is_refused(self):
        chemin, _ = self.creer()
        with mock.patch.object(wt, "stop_holders") as arret:
            with self.assertRaises(wt.Refused):
                wt.prune(chemin, self.principal, runner=Runner())
        arret.assert_not_called()


def _git(cwd, *argv):
    subprocess.run(
        ["git", "-c", "user.name=t", "-c", "user.email=t@x.invalid", *argv],
        cwd=cwd,
        check=True,
        capture_output=True,
    )


class TestCarryLocalChanges(unittest.TestCase):
    """Le travail d'un dépôt du principal absent du dépôt distant suit le
    checkout de travail ; ce qui n'est pas du code reste."""

    def setUp(self):
        self.dossier = tempfile.TemporaryDirectory()
        self.addCleanup(self.dossier.cleanup)
        self.principal = os.path.join(self.dossier.name, "principal")
        self.travail = os.path.join(self.dossier.name, "travail")
        self.projet = os.path.join("odoo77.0", "x_addons")
        source = os.path.join(self.principal, self.projet)
        os.makedirs(source)
        _git(source, "init", "-q", "-b", "main")
        self.ecrire(source, "a.py", "x = 1\n")
        _git(source, "add", "a.py")
        _git(source, "commit", "-q", "-m", "base")
        # Le checkout de travail reçoit la révision du dépôt distant.
        _git(
            self.dossier.name,
            "clone",
            "-q",
            source,
            os.path.join(self.travail, self.projet),
        )
        self.source = source
        self.dest = os.path.join(self.travail, self.projet)

    def ecrire(self, racine, nom, texte, mode="w"):
        chemin = os.path.join(racine, nom)
        os.makedirs(os.path.dirname(chemin), exist_ok=True)
        with open(chemin, mode) as fichier:
            fichier.write(texte)

    def tete(self, chemin):
        return subprocess.run(
            ["git", "rev-parse", "HEAD"],
            cwd=chemin,
            capture_output=True,
            text=True,
        ).stdout.strip()

    def porter(self):
        with mock.patch("sys.stdout"):
            return wt.carry_local_changes(
                self.principal, self.travail, [self.projet]
            )

    def test_commits_changes_and_new_code_follow(self):
        self.ecrire(self.source, "b.py", "y = 2\n")
        _git(self.source, "add", "b.py")
        _git(self.source, "commit", "-q", "-m", "correctif local")
        self.ecrire(self.source, "a.py", "x = 3\n")
        self.ecrire(self.source, "neuf/c.py", "z = 4\n")
        self.ecrire(self.source, "__pycache__/a.cpython-312.pyc", "x")
        self.ecrire(self.source, "sauvegarde.zip", "x")
        portes = self.porter()
        self.assertEqual(self.tete(self.dest), self.tete(self.source))
        with open(os.path.join(self.dest, "a.py")) as fichier:
            self.assertEqual(fichier.read(), "x = 3\n")
        present = os.path.join(self.dest, "neuf", "c.py")
        self.assertTrue(os.path.isfile(present))
        for absent in ("__pycache__", "sauvegarde.zip"):
            self.assertFalse(os.path.exists(os.path.join(self.dest, absent)))
        self.assertEqual(
            portes,
            [{"path": self.projet, "commits": 1, "files": 2, "skipped": []}],
        )

    def test_a_newer_remote_revision_is_kept_and_reported(self):
        self.ecrire(self.dest, "d.py", "w = 5\n")
        _git(self.dest, "add", "d.py")
        _git(self.dest, "commit", "-q", "-m", "plus récent")
        avant = self.tete(self.dest)
        self.ecrire(self.source, "a.py", "x = 3\n")
        portes = self.porter()
        self.assertEqual(self.tete(self.dest), avant)
        self.assertEqual(
            portes[0]["skipped"],
            ["different revision", "uncommitted changes not applied"],
        )

    def test_nothing_local_carries_nothing(self):
        self.assertEqual(self.porter(), [])

    def test_a_file_already_linked_to_the_source_is_not_copied(self):
        """Un fichier privé lié au principal ne se copie pas sur son lien."""
        self.ecrire(self.source, "lie.xml", "<manifest/>\n")
        os.symlink(
            os.path.join(self.source, "lie.xml"), os.path.join(self.dest, "lie.xml")
        )
        self.assertEqual(self.porter(), [])
        self.assertTrue(os.path.islink(os.path.join(self.dest, "lie.xml")))

    def test_the_scan_names_the_repositories_with_local_work(self):
        _git(self.principal, "init", "-q", "-b", "main")
        self.ecrire(self.source, "a.py", "x = 3\n")
        self.ecrire(self.source, "big.py", "x" * 16, "w")
        with mock.patch.object(wt, "UNTRACKED_MAX_BYTES", 8):
            trouves = wt.local_changes(self.principal, [self.projet])
        # Sans dépôt distant, le commit de base n'est sur aucune branche
        # distante : il compte.
        self.assertEqual(
            trouves, [{"dirty": ["a.py"], "ahead": 1, "path": self.projet}]
        )


if __name__ == "__main__":
    unittest.main()
