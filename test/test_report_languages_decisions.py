#!/usr/bin/env python3
# © 2021-2026 TechnoLibre (http://www.technolibre.ca)
# License AGPL-3.0 or later (http://www.gnu.org/licenses/agpl)

"""Le rapport de migration : chaque langue, la source photographiée avant
la migration, le back-office, les modules réinstallés et les décisions.

Toutes les valeurs sont inventées : bases, modules, chemins, réponses.
"""

import contextlib
import io
import json
import os
import sys
import tempfile
import types
import unittest
from unittest import mock

sys.path.append(
    os.path.normpath(os.path.join(os.path.dirname(__file__), ".."))
)
sys.path.insert(
    0,
    os.path.normpath(
        os.path.join(
            os.path.dirname(__file__), "..", "script", "odoo", "migration"
        )
    ),
)

import report_migration as report  # noqa: E402


def page(path, lang=None, status=200, text="Texte", final=None, **extra):
    valeur = {
        "path": path,
        "status": status,
        "final": final or path,
        "text": text,
        "title": "Titre",
        "description": "",
        "h1": [],
        "links": [],
        "broken_links": [],
        "broken_images": [],
        "forms": [],
        "shots": {},
    }
    if lang:
        valeur["lang"] = lang
    valeur.update(extra)
    return valeur


LONG = "\n".join(f"Ligne {i} du texte inventé." for i in range(20))


class TestTheLanguages(unittest.TestCase):
    def test_the_browser_asks_the_language_then_its_family(self):
        self.assertEqual(report.accept_languages("xx_YY"), "xx-yy, xx")
        self.assertEqual(report.accept_languages("xx"), "xx")
        self.assertEqual(report.accept_languages(None), "")

    def test_every_language_once_default_first(self):
        lignes = [["xx_YY"], ["zz_WW"], ["xx_YY"], [""]]
        with mock.patch.object(report.smoke, "run_psql", return_value=lignes):
            self.assertEqual(
                report.website_languages("db"), ["xx_YY", "zz_WW"]
            )

    def test_a_page_is_fetched_and_named_in_its_language(self):
        driver = mock.Mock()
        driver.execute_script.return_value = {}
        driver.get_full_page_screenshot_as_png.return_value = b""
        with tempfile.TemporaryDirectory() as out, mock.patch.object(
            report.smoke, "fetch", return_value=(200, "", "/zz/a")
        ) as fetch, mock.patch.object(
            report, "save_screenshot", return_value=(1, 1, False)
        ):
            resultat = report.capture(
                driver, "http://h", "/a", out, "source", False, lang="zz_WW"
            )
        self.assertEqual(fetch.call_args.kwargs.get("lang"), "zz_WW")
        self.assertEqual(resultat["lang"], "zz_WW")
        self.assertIn(
            "a_zz_WW_desktop.jpg", resultat["shots"]["desktop"]["file"]
        )
        self.assertEqual(resultat["final"], "/zz/a")

    def test_each_language_is_compared_with_itself(self):
        source = [
            page("/a", "xx_YY", text=LONG),
            page("/a", "zz_WW", text=LONG),
        ]
        cible = [
            page("/a", "xx_YY", text=LONG),
            page("/a", "zz_WW", status=404),
        ]
        entries = report.compare_by_lang(source, cible, ["xx_YY", "zz_WW"])
        par_lang = {e["lang"]: e["state"] for e in entries}
        self.assertEqual(par_lang, {"xx_YY": "unchanged", "zz_WW": "removed"})

    def test_a_prefixed_final_address_is_not_a_move(self):
        source = [page("/a", "zz_WW", text=LONG)]
        cible = [page("/a", "zz_WW", text=LONG, final="/zz/a")]
        entries = report.compare_by_lang(source, cible, ["zz_WW"])
        self.assertEqual(entries[0]["state"], "unchanged")

    def test_the_timeline_follows_the_page_in_its_language(self):
        entries = [
            {"path": "/a", "lang": "zz_WW", "state": "unchanged"},
        ]
        source = {
            "version": "12.0",
            "pages": [page("/a", "xx_YY"), page("/a", "zz_WW", status=500)],
        }
        cible = {"version": "18.0", "pages": [page("/a", "zz_WW")]}
        report.add_timeline(entries, source, [], cible, "/nulle/part")
        self.assertEqual(
            [s["status"] for s in entries[0]["timeline"]], [500, 200]
        )

    def test_redirects_are_proposed_once_per_address(self):
        entries = [
            {"state": "removed", "path": "/a", "lang": "xx_YY"},
            {"state": "removed", "path": "/a", "lang": "zz_WW"},
        ]
        self.assertEqual(
            report.proposed_redirects(
                report.primary_entries(entries, "xx_YY")
            ),
            [("/a", "/", "removed")],
        )

    def test_the_options_restrict_the_languages(self):
        config = types.SimpleNamespace(languages=" xx_YY, ,zz_WW")
        self.assertEqual(report.languages_option(config), ["xx_YY", "zz_WW"])
        self.assertIsNone(
            report.languages_option(types.SimpleNamespace(languages=None))
        )


class TestTheTestUser(unittest.TestCase):
    def run_it(
        self, etat, database, version="16.0", stdout="ERPLIBRE_TEST_USER 9"
    ):
        lignes = []
        with mock.patch.object(
            report.internal, "user_state", return_value=etat
        ), mock.patch.object(
            report, "shell_argv", return_value=["odoo", "shell"]
        ), mock.patch.object(
            report.subprocess, "run"
        ) as run:
            run.return_value = mock.Mock(stdout=stdout, stderr="")
            ok = report.ensure_test_user(version, database, {}, lignes.append)
        return ok, run, lignes

    def test_a_present_user_is_left_alone(self):
        ok, run, _l = self.run_it("present", "x_neutralize")
        self.assertTrue(ok)
        run.assert_not_called()

    def test_never_on_a_database_that_is_not_neutralized(self):
        ok, run, _l = self.run_it("absent", "x_production")
        self.assertFalse(ok)
        run.assert_not_called()

    def test_an_unreadable_database_creates_nothing(self):
        ok, run, _l = self.run_it("unknown", "x_neutralize")
        self.assertFalse(ok)
        run.assert_not_called()

    def test_a_neutralized_database_receives_it(self):
        ok, run, lignes = self.run_it("absent", "x_neutralize_upgrade_15")
        self.assertTrue(ok)
        script = run.call_args.kwargs["input"]
        self.assertIn("'test'", script)
        self.assertIn("group_ids", script)
        self.assertIn("no_reset_password=True", script)
        compile(script, "<test_user>", "exec")
        self.assertTrue(lignes)

    def test_odoo_8_has_no_shell(self):
        ok, run, _l = self.run_it("absent", "x_neutralize", version="8.0")
        self.assertFalse(ok)
        run.assert_not_called()

    def test_a_failed_shell_is_said(self):
        ok, _run, lignes = self.run_it(
            "absent", "x_neutralize", stdout="Traceback"
        )
        self.assertFalse(ok)
        self.assertTrue(any("Traceback" in ligne for ligne in lignes))

    def test_an_archived_account_with_the_login_is_not_taken_over(self):
        ok, run, lignes = self.run_it(
            "absent", "x_neutralize", stdout="ERPLIBRE_TEST_USER_TAKEN 7"
        )
        self.assertFalse(ok)
        self.assertTrue(lignes)
        script = run.call_args.kwargs["input"]
        # Le compte trouvé n'est jamais écrit : seul le compte créé l'est.
        branche = script.split("if user:", 1)[1].split("else:", 1)[0]
        self.assertNotIn(".write(", branche)
        self.assertNotIn('"active": True', script)


class TestTheBackOffice(unittest.TestCase):
    def test_every_menu_failure_is_flattened(self):
        echec = {
            "app": "Appli",
            "menu": "Menu",
            "stage": "views",
            "error": {"name": "ValueError", "message": "champ inconnu"},
        }
        with mock.patch.object(
            report.internal, "crawl", return_value=([echec, {}], [echec])
        ):
            resultat = report.check_backoffice_menus(object())
        self.assertEqual(resultat["visited"], 2)
        self.assertEqual(
            resultat["failures"][0]["error"], "ValueError champ inconnu"
        )

    def test_a_failure_already_there_before_is_marked(self):
        avant = {"visited": 3, "failures": [{"app": "A", "menu": "M"}]}
        apres = {
            "visited": 4,
            "failures": [{"app": "A", "menu": "M"}, {"app": "B", "menu": "N"}],
        }
        resultat = report.compare_backoffice_checks(avant, apres)
        self.assertEqual(
            [f["before"] for f in resultat["failures"]], [True, False]
        )
        self.assertEqual(resultat["visited_old"], 3)

    def test_the_failures_are_shown_escaped(self):
        sortie = report.backoffice_checks_html(
            {
                "visited_new": 2,
                "failures": [
                    {
                        "app": "<b>A</b>",
                        "menu": "M",
                        "stage": "views",
                        "error": "x",
                        "before": True,
                    }
                ],
            }
        )
        self.assertIn("&lt;b&gt;A&lt;/b&gt;", sortie)
        self.assertIn("<table>", sortie)


class TestTheSnapshot(unittest.TestCase):
    def ecrire(self, dossier, **data):
        with open(os.path.join(dossier, report.SNAPSHOT_FILE), "w") as f:
            json.dump(data, f)

    def test_the_snapshot_of_the_same_database_is_read(self):
        with tempfile.TemporaryDirectory() as dossier:
            self.ecrire(
                dossier,
                database="db_x",
                oid="11",
                taken="2001-02-03 04:05",
                side={"pages": []},
            )
            with mock.patch.object(report, "database_oid", return_value="11"):
                side, quand = report.load_snapshot(dossier, "db_x")
        self.assertEqual(side, {"pages": []})
        self.assertEqual(quand, "2001-02-03 04:05")

    def test_a_recreated_database_refuses_its_old_snapshot(self):
        with tempfile.TemporaryDirectory() as dossier:
            self.ecrire(dossier, database="db_x", oid="11", side={"p": 1})
            with mock.patch.object(report, "database_oid", return_value="12"):
                self.assertEqual(
                    report.load_snapshot(dossier, "db_x"), (None, None)
                )

    def test_another_database_or_no_file_gives_nothing(self):
        with tempfile.TemporaryDirectory() as dossier:
            self.assertEqual(
                report.load_snapshot(dossier, "db_x"), (None, None)
            )
            self.ecrire(dossier, database="db_y", side={"p": 1})
            self.assertEqual(
                report.load_snapshot(dossier, "db_x"), (None, None)
            )

    def test_main_takes_the_snapshot_alone(self):
        with mock.patch.object(
            report, "snapshot_source", return_value="/x/s.json"
        ) as prise, mock.patch.object(
            report, "build"
        ) as build, contextlib.redirect_stdout(
            io.StringIO()
        ):
            code = report.main(["--snapshot-source", "db_x"])
        self.assertEqual(code, 0)
        self.assertEqual(prise.call_args[0][0].snapshot_source, "db_x")
        build.assert_not_called()


class TestTheMigrationState(unittest.TestCase):
    def ecrire(self, chemin, contenu):
        os.makedirs(os.path.dirname(chemin), exist_ok=True)
        with open(chemin, "w", encoding="utf-8") as f:
            f.write(contenu)

    def test_the_progression_of_this_database_is_found(self):
        with tempfile.TemporaryDirectory() as un, tempfile.TemporaryDirectory() as deux:
            self.ecrire(
                os.path.join(un, report.PROGRESSION_FILE),
                json.dumps({"config_database_name": "autre"}),
            )
            self.ecrire(
                os.path.join(deux, report.PROGRESSION_FILE),
                json.dumps({"config_database_name": "db_x", "k": 1}),
            )
            self.ecrire(
                os.path.join(deux, report.ANSWERS_FILE),
                '{"prompt": "Q1", "answer": "y", "how": "typed"}\n'
                "pas du json\n"
                '{"prompt": "Q2", "answer": "", "how": "auto"}\n',
            )
            with mock.patch.object(
                report, "checkouts", return_value=[un, deux]
            ):
                progression, reponses, chemin = report.migration_state("db_x")
        self.assertEqual(progression["k"], 1)
        self.assertEqual([r["prompt"] for r in reponses], ["Q1", "Q2"])
        self.assertTrue(chemin.startswith(deux))

    def test_an_archived_progression_brings_its_answers(self):
        with tempfile.TemporaryDirectory() as un:
            base = os.path.join(
                un, "private", "odoo", "migration", "db_x", "migration_log"
            )
            self.ecrire(
                os.path.join(base, "db_x_2001.json"),
                json.dumps({"config_database_name": "db_x", "k": 2}),
            )
            self.ecrire(
                os.path.join(base, "db_x_2001.answers.jsonl"),
                '{"prompt": "Q", "answer": "n", "how": "typed"}\n',
            )
            progression, reponses, _c = report.migration_state(
                "db_x", checkout=un
            )
        self.assertEqual(progression["k"], 2)
        self.assertEqual(reponses[0]["answer"], "n")

    def test_nothing_found_is_empty(self):
        with tempfile.TemporaryDirectory() as un:
            self.assertEqual(
                report.migration_state("db_x", checkout=un), ({}, [], None)
            )

    def test_reinstalled_rows_carry_the_replacement(self):
        progression = {
            "modules_reinstalled": {
                "mod_neuf": {
                    "removed_at": "13.0",
                    "reason": "replaces mod_vieux",
                    "reinstalled_at": "18.0",
                    "status": "ok",
                },
                "mod_b": {"removed_at": "16.0", "status": "failed"},
            },
            "module_renamed": {"mod_vieux": "mod_neuf"},
        }
        lignes = report.reinstalled_rows(progression, ["mod_neuf"])
        self.assertEqual([l["module"] for l in lignes], ["mod_b", "mod_neuf"])
        self.assertEqual(lignes[1]["replaces"], "mod_vieux")
        self.assertTrue(lignes[1]["installed"])
        self.assertFalse(lignes[0]["installed"])

    def test_each_gone_module_gets_its_reason(self):
        with tempfile.TemporaryDirectory() as racine:
            self.ecrire(
                os.path.join(
                    racine,
                    "script",
                    "odoo",
                    "migration",
                    "uninstall_module_list_odoo120_to_odoo130.txt",
                ),
                "# commentaire\nmod_liste  if_installed=x  # raison inventée\n",
            )
            chain = [
                (
                    "12.0",
                    "12.0",
                    ["mod_liste", "mod_r", "mod_m", "mod_s", "mod_z"],
                    "db",
                ),
                ("13.0", "13.0", ["mod_s2"], "db_upgrade_13"),
            ]
            progression = {
                "modules_reinstalled": {"mod_r": {"reason": "sans code"}},
                "state_4_lst_module_missing": ["mod_m"],
            }
            with mock.patch.object(
                report, "successors", return_value={"mod_s": "mod_s2"}
            ):
                lst = report.uninstalled_per_step(
                    chain, progression, "db", racine
                )
        raisons = {r["module"]: r["reason"] for r in lst}
        self.assertIn("raison inventée", raisons["mod_liste"])
        self.assertEqual(raisons["mod_r"], "sans code")
        self.assertEqual(raisons["mod_m"], report.t("no code in this version"))
        self.assertIn("mod_s2", raisons["mod_s"])
        self.assertEqual(
            raisons["mod_z"], report.t("removed by the migration")
        )

    def test_a_lost_module_with_code_at_the_target_is_named(self):
        with tempfile.TemporaryDirectory() as racine:
            depot = os.path.join(racine, "odoo18.0", "addons", "depot")
            self.ecrire(os.path.join(depot, "mod_a", "__manifest__.py"), "{}")
            with mock.patch.object(
                report,
                "odoo_layout",
                return_value=("py", "odoo-bin", [depot]),
            ):
                self.assertEqual(
                    report.code_at_target(["mod_a", "mod_b"], "18.0", racine),
                    ["mod_a"],
                )

    def test_a_reset_copy_points_to_its_backup(self):
        with tempfile.TemporaryDirectory() as racine:
            chemin = os.path.join(
                racine,
                "private",
                "odoo",
                "migration",
                "db_u",
                "cow_reset",
                "cle_1.json",
            )
            self.ecrire(
                chemin,
                json.dumps(
                    {
                        "key": "site.cle",
                        "saved_at": "s",
                        "removed_edits": ["a"],
                    }
                ),
            )
            lst = report.cow_resets(["db_u", "db_v"], racine)
        self.assertEqual(lst[0]["key"], "site.cle")
        self.assertEqual(lst[0]["removed_edits"], 1)
        self.assertTrue(lst[0]["file"].endswith("cle_1.json"))

    def test_themes_are_said_only_from_a_snapshot(self):
        chain = [
            ("12.0 (photo)", "12.0", ["theme_x", "theme_default", "a"], "db"),
            ("12.0", "12.0", ["a"], "db"),
            ("18.0", "18.0", ["a"], "db_upgrade_18"),
        ]
        avec = report.decisions(
            {},
            [],
            chain,
            "db_neutralize",
            "db_upgrade_18",
            "18.0",
            [],
            racine="/nulle/part",
            snapshot=True,
        )
        sans = report.decisions(
            {},
            [],
            chain[1:],
            "db_neutralize",
            "db_upgrade_18",
            "18.0",
            [],
            racine="/nulle/part",
        )
        self.assertEqual(avec["themes_removed"], ["theme_x"])
        self.assertEqual(sans["themes_removed"], [])
        self.assertTrue(avec["neutralized"])

    def test_the_answers_are_kept_in_order_and_cleaned(self):
        reponses = [
            {
                "time": "2001-01-01T01:02:03.4",
                "prompt": "💬 Q ?\n (Y/n) : ",
                "default": "y",
                "answer": "",
                "how": "enter",
            },
        ]
        d = report.decisions(
            {"lst_event": [{"name": "outil", "status": 2}, {"status": 0}]},
            reponses,
            [],
            "db",
            "db_upgrade_18",
            "18.0",
            [],
            racine="/nulle/part",
        )
        self.assertEqual(d["answers"][0]["prompt"], "💬 Q ? (Y/n)")
        self.assertEqual(d["answers"][0]["time"], "2001-01-01T01:02:03")
        self.assertEqual([e["name"] for e in d["failed_events"]], ["outil"])


class TestTheHeaderRepairAcrossHops(unittest.TestCase):
    def ecrire(self, racine, base, donnees):
        chemin = os.path.join(
            racine, report.HEADER_DEMO_FILE.format(database=base)
        )
        os.makedirs(os.path.dirname(chemin), exist_ok=True)
        with open(chemin, "w", encoding="utf-8") as fichier:
            json.dump(donnees, fichier)

    def test_the_work_done_at_17_reaches_a_target_at_18(self):
        racine = tempfile.mkdtemp()
        self.addCleanup(__import__("shutil").rmtree, racine)
        action = {"action": "disable", "key": "k.demo", "reason": "demo"}
        self.ecrire(
            racine,
            "base_inventee_upgrade_17",
            {
                "sites": [{"site": 1, "name": "Site A", "actions": [action]}],
                "warnings": [
                    {"site": 1, "warning": "zone_not_carried", "key": "k.z"}
                ],
            },
        )
        self.ecrire(
            racine,
            "base_inventee_upgrade_18",
            {
                "sites": [{"site": 1, "name": "Site A", "actions": []}],
                "warnings": [
                    {"site": 1, "warning": "zone_not_carried", "key": "k.z"}
                ],
                "placeholders": [
                    {"site": 1, "url": "/page", "found": ["Lorem ipsum"]}
                ],
            },
        )
        actions, lignes = report.header_demo_chain(
            [
                "base_inventee_upgrade_16",
                "base_inventee_upgrade_17",
                "base_inventee_upgrade_18",
            ],
            racine,
        )
        self.assertEqual(len(actions), 1)
        self.assertEqual(actions[0]["database"], "base_inventee_upgrade_17")
        # Les avertissements de la dernière base seulement, lisibles.
        self.assertEqual(len(lignes), 2)
        self.assertNotIn("{", "".join(lignes))
        self.assertIn("zone_not_carried k.z", lignes[0])
        self.assertIn("/page", lignes[1])
        self.assertIn("Lorem ipsum", lignes[1])

    def test_no_file_gives_nothing(self):
        self.assertEqual(
            report.header_demo_chain(["base_absente"], tempfile.gettempdir()),
            ([], []),
        )


class TestTheNewSections(unittest.TestCase):
    def rapport(self, **extra):
        entries = report.compare_by_lang(
            [page("/a", "xx_YY", text=LONG), page("/a", "zz_WW", text=LONG)],
            [page("/a", "xx_YY", status=404), page("/a", "zz_WW", status=404)],
            ["xx_YY", "zz_WW"],
        )
        valeur = {
            "generated": "2001-01-01 00:00",
            "mobile": False,
            "source": {
                "version": "12.0",
                "database": "avant",
                "snapshot": "s",
            },
            "target": {"version": "18.0", "database": "apres"},
            "languages": ["xx_YY", "zz_WW"],
            "entries": entries,
            "sitewide": {},
            "menus": ([], [], []),
            "modules": ([], {}, []),
            "redirects": [],
            "command": "cmd",
            "command_redirects": "cmd",
            "reinstalled": [
                {
                    "module": "<mod>",
                    "removed_at": "13.0",
                    "reason": "r",
                    "reinstalled_at": "18.0",
                    "status": "failed",
                    "detail": "d",
                    "replaces": "vieux",
                    "installed": False,
                }
            ],
            "decisions": {
                "target_version": "18.0",
                "neutralized": True,
                "uninstalled": [
                    {
                        "step": "13.0",
                        "version": "13.0",
                        "module": "m",
                        "reason": "x",
                    }
                ],
                "lost_with_code": ["mod_c"],
                "cow_resets": [
                    {
                        "database": "d",
                        "key": "k",
                        "removed_edits": 2,
                        "file": "/f",
                    }
                ],
                "answers": [
                    {
                        "time": "t",
                        "prompt": "<Q>",
                        "default": "y",
                        "answer": "",
                        "how": "auto",
                    }
                ],
            },
        }
        valeur.update(extra)
        return valeur

    def test_the_sections_are_there_and_escaped(self):
        sortie = report.render(self.rapport())
        for ancre in ("reinstalled", "decisions"):
            self.assertIn(f"id='{ancre}'", sortie)
            self.assertIn(f"href='#{ancre}'", sortie)
        self.assertIn("&lt;mod&gt;", sortie)
        self.assertIn("&lt;Q&gt;", sortie)
        self.assertNotIn("<Q>", sortie)
        self.assertIn("mod_c", sortie)
        self.assertIn(report.t("automatic (default)"), sortie)

    def test_each_language_gets_its_card_and_its_key(self):
        sortie = report.render(self.rapport())
        self.assertIn("data-lang='zz_WW'", sortie)
        # La langue par défaut garde la clé d'avant ; l'autre la préfixe.
        self.assertIn("data-page='/a'", sortie)
        self.assertIn("data-page='zz_WW:/a'", sortie)
        self.assertIn("class='badge lang'", sortie)

    def test_a_report_without_the_new_data_still_renders(self):
        rapport = self.rapport()
        for cle in ("reinstalled", "decisions", "languages"):
            rapport.pop(cle)
        sortie = report.render(rapport)
        self.assertIn(
            report.t("No answer journal for this migration."), sortie
        )


class TestTheBuildUsesTheSnapshot(unittest.TestCase):
    def test_the_source_is_not_crawled_again(self):
        source = {
            "version": "12.0",
            "database": "src_neutralize",
            "languages": ["xx_YY"],
            "pages": [page("/a", "xx_YY", text=LONG)],
            "apps": [],
            "backoffice_checks": {},
            "menus": [],
            "modules": ["theme_x", "a"],
        }
        cible = dict(
            source,
            version="18.0",
            database="src_neutralize_upgrade_18",
            modules=["a"],
        )
        appels = []

        def crawl(side, *args, **kw):
            appels.append(side)
            return cible

        with tempfile.TemporaryDirectory() as out:
            config = report.main.__globals__["argparse"].Namespace(
                config="/nulle/part.conf",
                source="src_neutralize",
                target="src_neutralize_upgrade_18",
                output=out,
                no_mobile=True,
                no_hops=True,
                no_backoffice=True,
                languages=None,
                fresh_source=False,
                checkout=out,
            )
            versions = {
                "src_neutralize": "12.0",
                "src_neutralize_upgrade_18": "18.0",
            }
            with contextlib.ExitStack() as pile:
                for nom, valeur in (
                    ("load_snapshot", (source, "2001-01-01 00:00")),
                    ("installed_modules", ["a"]),
                    ("intermediate_databases", []),
                    ("cow_history", []),
                    ("put_aside_views", []),
                    ("mark_restorable", 0),
                    ("successors", {}),
                    ("source_theme", {}),
                    ("read_palette", {}),
                    ("read_user_values", {}),
                ):
                    pile.enter_context(
                        mock.patch.object(report, nom, return_value=valeur)
                    )
                pile.enter_context(
                    mock.patch.object(report, "crawl", side_effect=crawl)
                )
                pile.enter_context(
                    mock.patch.object(
                        report, "database_version", side_effect=versions.get
                    )
                )
                pile.enter_context(
                    mock.patch.object(report, "add_visual", return_value=None)
                )
                _index, rapport = report.build(config, log=lambda *_a: None)
        self.assertEqual(appels, ["target"])
        self.assertEqual(rapport["source"]["snapshot"], "2001-01-01 00:00")
        self.assertEqual(rapport["decisions"]["themes_removed"], ["theme_x"])
        self.assertEqual(rapport["languages"], ["xx_YY"])


class TestTheMigrationTakesTheSnapshot(unittest.TestCase):
    def upgrade(self, lst_theme):
        from script.todo.todo_upgrade import TodoUpgrade

        obj = TodoUpgrade.__new__(TodoUpgrade)
        obj.installed_theme = lambda db: lst_theme
        self.lst_cmd = []
        obj.run_captured = lambda cmd: self.lst_cmd.append(cmd) or 0
        return obj

    def test_a_theme_to_remove_means_a_snapshot_first(self):
        with contextlib.redirect_stdout(io.StringIO()):
            self.upgrade(["theme_x"]).snapshot_source_report("db_x")
        self.assertEqual(len(self.lst_cmd), 1)
        self.assertIn(
            "report_migration.py --snapshot-source db_x", self.lst_cmd[0]
        )

    def test_no_theme_no_snapshot(self):
        with contextlib.redirect_stdout(io.StringIO()):
            self.upgrade([]).snapshot_source_report("db_x")
        self.assertEqual(self.lst_cmd, [])

    def test_it_comes_before_the_theme_is_uninstalled(self):
        import inspect

        from script.todo.todo_upgrade import TodoUpgrade

        source = inspect.getsource(TodoUpgrade.execute_odoo_upgrade)
        self.assertLess(
            source.index("snapshot_source_report("),
            source.index("prompt_uninstall_theme("),
        )


if __name__ == "__main__":
    unittest.main()
