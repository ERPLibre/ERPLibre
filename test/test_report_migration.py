#!/usr/bin/env python3
# © 2021-2026 TechnoLibre (http://www.technolibre.ca)
# License AGPL-3.0 or later (http://www.gnu.org/licenses/agpl)

"""Le rapport de migration d'un site : classement des pages, et HTML.

Le classement est ce qu'un responsable de site lit en premier ; une page
supprimée rangée parmi les inchangées est une page que personne ne
recréera. Le HTML porte du contenu de client : tout y est échappé.
"""

import contextlib
import io
import json
import os
import sys
import tempfile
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
from script.todo import todo_i18n  # noqa: E402


def page(path, status=200, text="", final=None, **extra):
    valeur = {
        "path": path,
        "status": status,
        "final": final or path,
        "text": text,
        "title": extra.pop("title", "Titre"),
        "description": "",
        "h1": [],
        "links": [],
        "broken_links": [],
        "broken_images": [],
        "forms": [],
        "shots": {},
    }
    valeur.update(extra)
    return valeur


LONG = "\n".join(
    f"Paragraphe numéro {i} du texte de la page." for i in range(20)
)


class TestThePaths(unittest.TestCase):
    def test_a_path_is_normalized(self):
        self.assertEqual(report.normalize_path("http://h:1/a/b/"), "/a/b")
        self.assertEqual(report.normalize_path("http://h/"), "/")
        self.assertEqual(report.normalize_path("/a?x=1"), "/a?x=1")

    def test_the_back_office_and_files_are_not_site_pages(self):
        for chemin in (
            "/web",
            "/web/login",
            "/website/info",
            "/my/home",
            "/sitemap.xml",
            "/logo.png",
        ):
            self.assertFalse(report.is_site_path(chemin), chemin)
        for chemin in ("/", "/contactus", "/webinaire", "/page/x"):
            self.assertTrue(report.is_site_path(chemin), chemin)

    def test_a_language_prefix_is_not_a_move(self):
        self.assertEqual(report.strip_lang("/fr/contactus"), "/contactus")
        self.assertEqual(report.strip_lang("/fr_CA"), "/")
        self.assertEqual(report.strip_lang("/aboutus"), "/aboutus")

    def test_only_internal_links_are_checked(self):
        self.assertEqual(report.internal_path("/a/"), "/a")
        self.assertEqual(report.internal_path("http://127.0.0.1:8172/b"), "/b")
        for href in (
            "https://example.org/x",
            "#top",
            "mailto:a@example.org",
            "tel:123",
            "/web/login",
            "",
            None,
        ):
            self.assertIsNone(report.internal_path(href), href)


class TestThePagesAreClassified(unittest.TestCase):
    def classe(self, source, cible):
        return {
            (e["path"], e["state"]): e
            for e in report.compare_pages(source, cible)
        }

    def test_same_page_same_text_is_unchanged(self):
        r = self.classe([page("/a", text=LONG)], [page("/a", text=LONG)])
        self.assertIn(("/a", "unchanged"), r)

    def test_a_text_change_is_a_modification(self):
        neuf = LONG.replace("numéro 3", "numéro trois")
        r = self.classe([page("/a", text=LONG)], [page("/a", text=neuf)])
        item = r[("/a", "modified")]
        self.assertIn(
            "Paragraphe numéro trois du texte de la page.", item["added_lines"]
        )

    def test_a_title_change_is_a_modification(self):
        r = self.classe(
            [page("/a", text=LONG)], [page("/a", text=LONG, title="Autre")]
        )
        self.assertEqual(r[("/a", "modified")]["seo"][0][0], "title")

    def test_a_404_in_the_target_is_a_removal(self):
        r = self.classe([page("/a", text=LONG)], [page("/a", status=404)])
        self.assertIn(("/a", "removed"), r)

    def test_a_page_absent_from_the_target_is_a_removal(self):
        r = self.classe([page("/a", text=LONG)], [])
        self.assertIn(("/a", "removed"), r)

    def test_a_500_in_the_target_is_an_error(self):
        r = self.classe([page("/a", text=LONG)], [page("/a", status=500)])
        self.assertIn(("/a", "error"), r)

    def test_a_redirect_is_a_move(self):
        r = self.classe(
            [page("/a", text=LONG)],
            [page("/a", final="/b", text=LONG), page("/b", text=LONG)],
        )
        item = r[("/a", "moved")]
        self.assertEqual(item["new_path"], "/b")
        self.assertEqual(item["via"], "redirect")
        # La destination n'est pas AUSSI une page ajoutée.
        self.assertNotIn(("/b", "added"), r)

    def test_a_redirect_to_the_language_is_not_a_move(self):
        r = self.classe(
            [page("/a", text=LONG)], [page("/a", final="/fr/a", text=LONG)]
        )
        self.assertIn(("/a", "unchanged"), r)

    def test_the_same_text_elsewhere_is_a_move(self):
        r = self.classe(
            [page("/a", text=LONG)],
            [page("/a", status=404), page("/b", text=LONG)],
        )
        item = r[("/a", "moved")]
        self.assertEqual(item["new_path"], "/b")
        self.assertEqual(item["via"], "content")
        self.assertNotIn(("/b", "added"), r)

    def test_a_different_text_elsewhere_stays_a_removal(self):
        r = self.classe(
            [page("/a", text=LONG)],
            [page("/a", status=404), page("/b", text="Tout autre chose.")],
        )
        self.assertIn(("/a", "removed"), r)
        self.assertIn(("/b", "added"), r)

    def test_a_page_broken_before_and_fixed_after_is_added(self):
        r = self.classe([page("/a", status=500)], [page("/a", text=LONG)])
        self.assertEqual(r[("/a", "added")]["note"], "was_broken")

    def test_the_worst_comes_first(self):
        entries = report.compare_pages(
            [page("/u", text=LONG), page("/r", text=LONG)],
            [
                page("/u", text=LONG),
                page("/r", status=404),
                page("/n", text="x"),
            ],
        )
        self.assertEqual(
            [e["state"] for e in entries], ["removed", "added", "unchanged"]
        )

    def test_a_form_change_is_a_modification(self):
        avant = page(
            "/c", text=LONG, forms=[{"action": "/f", "fields": ["a"]}]
        )
        apres = page(
            "/c", text=LONG, forms=[{"action": "/f", "fields": ["a", "b"]}]
        )
        r = self.classe([avant], [apres])
        self.assertIn(("/c", "modified"), r)

    def test_a_link_already_broken_before_is_not_new(self):
        avant = page("/c", text=LONG, broken_links=["/x"])
        apres = page("/c", text=LONG, broken_links=["/x"])
        r = self.classe([avant], [apres])
        self.assertIn(("/c", "unchanged"), r)


def remplacer(texte, nombre):
    """`texte` dont les `nombre` premières lignes sont réécrites."""
    lignes = texte.splitlines()
    for i in range(nombre):
        lignes[i] = f"Ligne réécrite {i}."
    return "\n".join(lignes)


class TestTheMovedPagesToReview(unittest.TestCase):
    """Une page déplacée n'est à revoir que par son contenu."""

    def deplacee(self, texte_avant, texte_apres, statut=200):
        entries = report.compare_pages(
            [page("/a", text=texte_avant)],
            [
                page("/a", final="/b", text=texte_apres, status=statut),
                page("/b", text=texte_apres, status=statut),
            ],
        )
        (item,) = [e for e in entries if e["path"] == "/a"]
        return item

    def test_a_redirect_to_near_identical_content_is_not_to_review(self):
        item = self.deplacee(LONG, remplacer(LONG, 1))
        self.assertEqual((item["state"], item["via"]), ("moved", "redirect"))
        self.assertEqual(item["similarity"], 0.95)
        self.assertTrue(report.reached_by_redirect(item))
        self.assertFalse(report.to_review(item))

    def test_a_redirect_to_a_rewritten_content_is_to_review(self):
        item = self.deplacee(LONG, remplacer(LONG, 10))
        self.assertEqual(item["similarity"], 0.5)
        self.assertTrue(report.to_review(item))

    def test_a_move_found_by_content_is_to_review(self):
        entries = report.compare_pages(
            [page("/a", text=LONG)],
            [page("/a", status=404), page("/b", text=LONG)],
        )
        (item,) = [e for e in entries if e["path"] == "/a"]
        self.assertEqual((item["state"], item["via"]), ("moved", "content"))
        self.assertTrue(report.to_review(item))

    def test_a_redirect_that_does_not_answer_2xx_is_to_review(self):
        item = self.deplacee(LONG, LONG, statut=304)
        self.assertEqual(item["state"], "moved")
        self.assertTrue(report.to_review(item))

    def test_a_redirect_to_a_page_with_a_new_defect_is_to_review(self):
        entries = report.compare_pages(
            [page("/a", text=LONG)],
            [
                page("/a", final="/b", text=LONG),
                page("/b", text=LONG, broken_links=["/lien-mort"]),
            ],
        )
        (item,) = [e for e in entries if e["path"] == "/a"]
        self.assertEqual(item["similarity"], 1.0)
        self.assertFalse(report.reached_by_redirect(item))
        self.assertTrue(report.to_review(item))

    def test_a_redirect_to_a_broken_page_has_no_similarity_reason(self):
        entries = report.compare_pages(
            [page("/a", text=LONG)],
            [page("/a", final="/b", text=LONG), page("/b", status=404)],
        )
        (item,) = [e for e in entries if e["path"] == "/a"]
        self.assertEqual(item["state"], "moved")
        self.assertNotIn("similarity", item)
        self.assertTrue(report.to_review(item))
        self.assertEqual(
            report.state_hint(item),
            report.t("The old address redirects to the new one."),
        )

    def test_the_html_keeps_the_page_without_a_checkbox(self):
        item = self.deplacee(LONG, remplacer(LONG, 1))
        sortie = report.render(TestTheHtml().rapport([item]))
        self.assertIn("data-state='moved'", sortie)
        self.assertNotIn("class='review'", sortie)
        self.assertIn(f"{report.t('To review')} (0)", sortie)
        self.assertIn("(95 %)", sortie)


class TestAnEmptySourcePage(unittest.TestCase):
    """Une source sans texte ne se compare pas : ressemblance inconnue."""

    VIDE = "\t\t\t"

    def test_the_similarity_is_unknown_and_said(self):
        (item,) = report.compare_pages(
            [page("/c", text=self.VIDE)], [page("/c", text=LONG)]
        )
        self.assertIsNone(item["similarity"])
        self.assertTrue(item["empty_source"])
        # Rien ne prouve que la page est la même : elle reste à revoir.
        self.assertEqual(item["state"], "modified")
        self.assertTrue(report.to_review(item))
        raison = report.t(
            "Nothing to compare: the source page has no content."
        )
        self.assertIn(raison, report.state_hint(item))
        self.assertNotIn("%", report.state_hint(item))

    def test_a_redirect_from_an_empty_source_is_to_review(self):
        entries = report.compare_pages(
            [page("/c", text=self.VIDE)],
            [page("/c", final="/d", text=LONG), page("/d", text=LONG)],
        )
        (item,) = [e for e in entries if e["path"] == "/c"]
        self.assertEqual(item["state"], "moved")
        self.assertIsNone(item["similarity"])
        self.assertFalse(report.reached_by_redirect(item))
        self.assertTrue(report.to_review(item))

    def test_the_html_and_the_count_survive_the_json(self):
        entries = report.compare_pages(
            [page("/c", text=self.VIDE)], [page("/c", text=LONG)]
        )
        relu = json.loads(json.dumps(entries))
        sortie = report.render(TestTheHtml().rapport(relu))
        raison = report.t(
            "Nothing to compare: the source page has no content."
        )
        self.assertIn(report.esc(raison), sortie)
        self.assertIn(f"{report.t('To review')} (1)", sortie)
        self.assertIn("class='review'", sortie)

    def test_two_empty_texts_are_identical(self):
        (item,) = report.compare_pages(
            [page("/c", text=self.VIDE)], [page("/c", text="")]
        )
        self.assertEqual(item["similarity"], 1.0)
        self.assertNotIn("empty_source", item)

    def test_an_emptied_target_stays_to_review(self):
        (item,) = report.compare_pages(
            [page("/c", text=LONG)], [page("/c", text=self.VIDE)]
        )
        self.assertEqual(item["similarity"], 0.0)
        self.assertEqual(item["state"], "modified")
        self.assertTrue(report.to_review(item))
        entries = report.compare_pages(
            [page("/c", text=LONG)],
            [page("/c", final="/d", text=""), page("/d", text="")],
        )
        (item,) = [e for e in entries if e["path"] == "/c"]
        self.assertTrue(report.to_review(item))

    def test_an_empty_removed_page_is_not_matched_by_content(self):
        entries = report.compare_pages(
            [page("/c", text=self.VIDE)],
            [page("/c", status=404), page("/d", text="")],
        )
        (item,) = [e for e in entries if e["path"] == "/c"]
        self.assertEqual(item["state"], "removed")

    def test_the_timeline_says_the_content_appears(self):
        changes = report.hop_changes(
            page("/c", text=self.VIDE), page("/c", text=LONG), "."
        )
        self.assertEqual(changes, [report.t("Content appears")])


class TestTheSitewideBreakage(unittest.TestCase):
    def test_a_footer_link_is_reported_once(self):
        lst = [page(f"/p{i}", text=LONG) for i in range(4)]
        cible = [
            page(f"/p{i}", text=LONG, broken_links=["/pied"]) for i in range(4)
        ]
        cible[0]["broken_links"].append("/propre")
        entries = report.compare_pages(lst, cible)
        commun = report.split_sitewide(entries)
        self.assertEqual(commun["links"], ["/pied"])
        par_page = {e["path"]: e for e in entries}
        self.assertEqual(par_page["/p0"]["broken_links_new"], ["/propre"])
        self.assertEqual(par_page["/p0"]["state"], "modified")
        # Seul le lien commun la changeait : elle redevient inchangée.
        self.assertEqual(par_page["/p1"]["state"], "unchanged")

    def test_too_few_pages_make_nothing_sitewide(self):
        lst = [page("/a", text=LONG), page("/b", text=LONG)]
        cible = [page(p["path"], text=LONG, broken_links=["/x"]) for p in lst]
        entries = report.compare_pages(lst, cible)
        self.assertEqual(report.split_sitewide(entries)["links"], [])


class TestTheAppearance(unittest.TestCase):
    def images(self, dossier, couleur_b, hauteur_b=400):
        from PIL import Image

        a = os.path.join(dossier, "a.jpg")
        b = os.path.join(dossier, "b.jpg")
        Image.new("RGB", (1366, 400), (240, 240, 240)).save(a)
        Image.new("RGB", (1366, hauteur_b), couleur_b).save(b)
        return a, b

    def test_the_same_image_does_not_differ(self):
        with tempfile.TemporaryDirectory() as dossier:
            a, b = self.images(dossier, (240, 240, 240))
            self.assertEqual(report.visual_change(a, b), (0.0, 0.0))

    def test_a_lost_palette_is_seen(self):
        with tempfile.TemporaryDirectory() as dossier:
            a, b = self.images(dossier, (40, 20, 90))
            pixels, hauteur = report.visual_change(a, b)
        self.assertGreater(pixels, report.VISUAL_PIXELS)
        self.assertEqual(hauteur, 0.0)

    def test_a_page_with_the_same_text_but_another_look_is_modified(self):
        # Le texte identique ne prouve rien : un thème qui perd ses
        # couleurs laisse le texte intact et la page illisible.
        with tempfile.TemporaryDirectory() as dossier:
            a, b = self.images(dossier, (40, 20, 90), hauteur_b=800)
            avant = page("/a", text=LONG)
            apres = page("/a", text=LONG)
            avant["shots"] = {"desktop": {"file": "a.jpg"}}
            apres["shots"] = {"desktop": {"file": "b.jpg"}}
            entries = report.compare_pages([avant], [apres])
            self.assertEqual(entries[0]["state"], "unchanged")
            report.add_visual(entries, dossier)
        self.assertEqual(entries[0]["state"], "modified")
        self.assertGreater(entries[0]["visual"]["height"], 0.4)

    def test_odoo_demo_content_is_flagged_when_new(self):
        avant = page("/a", text=LONG, full_text="Appelez le 418 555 0000")
        apres = page("/a", text=LONG, full_text="Appelez le +1 555-555-5556")
        entries = report.compare_pages([avant], [apres])
        self.assertEqual(entries[0]["state"], "modified")
        self.assertIn("+1 555-555-5556", entries[0]["placeholders_new"])

    def test_demo_content_already_there_before_is_not_new(self):
        avant = page("/a", text=LONG, full_text="Lorem ipsum dolor")
        apres = page("/a", text=LONG, full_text="Lorem ipsum dolor")
        entries = report.compare_pages([avant], [apres])
        self.assertEqual(entries[0]["state"], "unchanged")


class TestTheIllegibleText(unittest.TestCase):
    BLANC_SUR_CREME = {
        "text": "Administrer",
        "ratio": 1.09,
        "color": "rgb(255, 255, 255)",
        "background": "rgb(246, 245, 244)",
    }

    def test_text_that_became_invisible_is_a_modification(self):
        apres = page("/a", text=LONG, illegible=[self.BLANC_SUR_CREME])
        entries = report.compare_pages([page("/a", text=LONG)], [apres])
        self.assertEqual(entries[0]["state"], "modified")
        self.assertEqual(entries[0]["contrast_new"][0]["text"], "Administrer")

    def test_text_already_invisible_before_is_not_new(self):
        avant = page("/a", text=LONG, illegible=[self.BLANC_SUR_CREME])
        apres = page("/a", text=LONG, illegible=[self.BLANC_SUR_CREME])
        entries = report.compare_pages([avant], [apres])
        self.assertEqual(entries[0]["state"], "unchanged")

    def test_a_header_text_invisible_everywhere_is_said_once(self):
        source = [page(f"/p{i}", text=LONG) for i in range(4)]
        cible = [
            page(f"/p{i}", text=LONG, illegible=[dict(self.BLANC_SUR_CREME)])
            for i in range(4)
        ]
        entries = report.compare_pages(source, cible)
        commun = report.split_sitewide(entries)
        self.assertEqual(
            [c["text"] for c in commun["contrast"]], ["Administrer"]
        )
        self.assertTrue(all(e["state"] == "unchanged" for e in entries))

    def test_the_threshold_is_passed_to_the_browser(self):
        self.assertIn(
            f"const CONTRAST_MIN = {report.CONTRAST_MIN};", report.JS_EXTRACT
        )
        self.assertNotIn("%(", report.JS_EXTRACT)


class TestTheMenus(unittest.TestCase):
    def test_the_site_language_is_read_and_generic_menus_dropped(self):
        reponses = [
            [["fr_CA"]],
            [
                ["1", "0", "Racine", "/default-main-menu", "1"],
                ["2", "1", "Accueil", "/", "1"],
                ["3", "2", "Équipe", "/equipe", "1"],
                ["4", "0", "Top", "/", "0"],
                ["5", "4", "Home", "/", "0"],
            ],
        ]
        with mock.patch.object(
            report.smoke,
            "run_psql",
            side_effect=lambda db, sql: reponses.pop(0),
        ):
            menus = report.read_menus("db")
        self.assertEqual(
            [(m["label"], m["url"]) for m in menus],
            [("Accueil", "/"), ("Accueil › Équipe", "/equipe")],
        )

    def test_a_translated_name_is_read_in_french_first(self):
        self.assertEqual(
            report.menu_name('{"en_US": "Home", "fr_CA": "Accueil"}'),
            "Accueil",
        )
        self.assertEqual(report.menu_name("Accueil"), "Accueil")

    def test_removed_added_and_moved_menus(self):
        vieux = [
            {"label": "Accueil", "url": "/", "website": "1"},
            {"label": "À propos", "url": "/aboutus", "website": "1"},
            {"label": "Contact", "url": "/contactus", "website": "1"},
        ]
        neufs = [
            {"label": "Accueil", "url": "/", "website": "1"},
            {"label": "Contact", "url": "/contact", "website": "1"},
            {"label": "Blogue", "url": "/blog", "website": "1"},
        ]
        retires, ajoutes, changes = report.compare_menus(vieux, neufs)
        self.assertEqual([m["label"] for m in retires], ["À propos"])
        self.assertEqual([m["label"] for m in ajoutes], ["Blogue"])
        self.assertEqual(
            [(a["url"], b["url"]) for a, b in changes],
            [("/contactus", "/contact")],
        )


class TestTheModules(unittest.TestCase):
    def test_a_renamed_module_is_not_lost(self):
        perdus, remplaces, ajoutes = report.compare_modules(
            ["base", "muk_dms", "project_agile"],
            ["base", "dms", "html_editor"],
            {"muk_dms": "dms"},
        )
        self.assertEqual(perdus, ["project_agile"])
        self.assertEqual(remplaces, {"muk_dms": "dms"})
        self.assertEqual(ajoutes, ["html_editor"])

    def test_a_successor_that_is_not_installed_does_not_count(self):
        perdus, remplaces, _a = report.compare_modules(
            ["muk_dms"], ["base"], {"muk_dms": "dms"}
        )
        self.assertEqual(perdus, ["muk_dms"])
        self.assertEqual(remplaces, {})

    def test_the_successors_follow_the_chain(self):
        with tempfile.TemporaryDirectory() as racine:
            for version, donnees in (
                (13, "renamed_modules = {'a': 'b'}"),
                (15, "merged_modules = {'b': 'c'}"),
            ):
                dossier = os.path.join(
                    racine, f"odoo{version}.0", "OCA_OpenUpgrade", "x"
                )
                os.makedirs(dossier)
                with open(os.path.join(dossier, "apriori.py"), "w") as f:
                    f.write(donnees)
            self.assertEqual(
                report.successors("12.0", "16.0", racine)["a"], "c"
            )

    def test_the_successors_read_merges_written_as_pairs(self):
        """OpenUpgrade 8 à 10 écrivent merged_modules en liste de couples."""
        with tempfile.TemporaryDirectory() as racine:
            dossier = os.path.join(racine, "odoo9.0", "OCA_OpenUpgrade", "x")
            os.makedirs(dossier)
            with open(os.path.join(dossier, "apriori.py"), "w") as f:
                f.write("merged_modules = [('x_ancien', 'x_nouveau')]")
            self.assertEqual(
                report.successors("8.0", "9.0", racine),
                {"x_ancien": "x_nouveau"},
            )


class TestTheServer(unittest.TestCase):
    def layout(self, racine, version, executable="odoo-bin"):
        tronc = os.path.join(racine, f"odoo{version}")
        os.makedirs(
            os.path.join(racine, f".venv.odoo{version}_python3", "bin")
        )
        os.makedirs(os.path.join(tronc, "odoo"))
        open(os.path.join(tronc, "odoo", executable), "w").close()
        for depot in ("OCA_web", "OCA_OpenUpgrade", "vide"):
            os.makedirs(os.path.join(tronc, "addons", depot, "m"))
            if depot != "vide":
                open(
                    os.path.join(
                        tronc, "addons", depot, "m", "__manifest__.py"
                    ),
                    "w",
                ).close()

    def test_each_version_is_served_by_its_own_odoo(self):
        with tempfile.TemporaryDirectory() as racine:
            self.layout(racine, "12.0")
            argv = report.server_argv(
                "12.0", "base_x", 8171, {"data_dir": "/d"}, racine
            )
        self.assertIn(".venv.odoo12.0_python3", argv[0])
        self.assertTrue(argv[1].endswith("odoo12.0/odoo/odoo-bin"))
        chemins = argv[argv.index("--addons-path") + 1]
        self.assertIn("OCA_web", chemins)
        # OpenUpgrade porte sa propre copie d'Odoo, un dépôt vide rien.
        self.assertNotIn("OCA_OpenUpgrade", chemins)
        self.assertNotIn("vide", chemins)
        self.assertEqual(argv[argv.index("--http-port") + 1], "8171")
        self.assertIn("--db-filter=^base_x$", argv)
        self.assertEqual(argv[argv.index("--data-dir") + 1], "/d")

    def test_before_11_the_port_is_called_xmlrpc(self):
        with tempfile.TemporaryDirectory() as racine:
            self.layout(racine, "9.0", executable="openerp-server")
            argv = report.server_argv("9.0", "b", 8171, {}, racine)
        self.assertIn("--xmlrpc-port", argv)
        self.assertTrue(argv[1].endswith("openerp-server"))

    def test_a_missing_venv_is_said(self):
        with tempfile.TemporaryDirectory() as racine:
            with self.assertRaises(RuntimeError):
                report.server_argv("12.0", "b", 8171, {}, racine)


TRACE = """2026-01-01 00:00:00,000 1 INFO test_db odoo.modules.loading: loaded
Traceback (most recent call last):
  File "/opt/x/odoo-bin", line 8, in <module>
    odoo.cli.main()
  File "/opt/x/odoo/cli/shell.py", line 123, in shell
    exec(sys.stdin.read(), local_vars)
  File "<string>", line 87, in <module>
  File "/opt/x/odoo/api.py", line 129, in run
    return self.registry[model_name]._browse(self, (), ())
KeyError: 'x_model.utils'
"""


class TestTheShellFailure(unittest.TestCase):
    """Ce qu'un outil affiche derrière ❌ quand le shell Odoo échoue."""

    def test_a_traceback_gives_its_final_exception(self):
        self.assertEqual(
            report.shell_failure(TRACE), "KeyError: 'x_model.utils'"
        )

    def test_a_long_traceback_is_never_cut_inside_a_frame(self):
        cadres = '  File "/opt/x/m.py", line 1, in f\n    f()\n' * 200
        sortie = "Traceback (most recent call last):\n" + cadres
        sortie += "ValueError: Element x_anchor cannot be located\n"
        self.assertEqual(
            report.shell_failure(sortie),
            "ValueError: Element x_anchor cannot be located",
        )

    def test_a_multiline_exception_keeps_its_whole_lines(self):
        sortie = TRACE.replace(
            "KeyError: 'x_model.utils'",
            "odoo.tools.convert.ParseError: while parsing None:6\n"
            "Element x_anchor cannot be located",
        )
        self.assertEqual(
            report.shell_failure(sortie).splitlines(),
            [
                "odoo.tools.convert.ParseError: while parsing None:6",
                "Element x_anchor cannot be located",
            ],
        )

    def test_without_a_traceback_the_last_whole_lines_stay(self):
        sortie = "\n".join(f"ligne {i} " + "x" * 50 for i in range(100))
        resultat = report.shell_failure(sortie, limit=200)
        self.assertLessEqual(len(resultat), 200)
        lignes = resultat.splitlines()
        self.assertEqual(lignes[-1], sortie.splitlines()[-1])
        for ligne in lignes:
            self.assertIn(ligne, sortie.splitlines())

    def test_nothing_gives_nothing(self):
        self.assertEqual(report.shell_failure(""), "")
        self.assertEqual(report.shell_failure(None), "")


class TestTheInstalledModule(unittest.TestCase):
    def test_an_installed_module_is_found(self):
        with mock.patch.object(
            report.smoke, "run_psql", return_value=[["1"]]
        ) as psql:
            self.assertTrue(report.module_installed("test_db", "x_mod"))
        sql = psql.call_args[0][1]
        self.assertIn("name = 'x_mod'", sql)
        self.assertIn("'to upgrade'", sql)

    def test_an_absent_module_is_not(self):
        with mock.patch.object(report.smoke, "run_psql", return_value=[["0"]]):
            self.assertFalse(report.module_installed("test_db", "x_mod"))

    def test_an_unreadable_database_is_not_a_database_without_it(self):
        """psql en échec rend [] : la réponse est « inconnu », pas « non »."""
        with mock.patch.object(report.smoke, "run_psql", return_value=[]):
            self.assertIsNone(report.module_installed("test_db", "x_mod"))

    def test_a_name_that_is_not_a_module_is_refused(self):
        with self.assertRaises(ValueError):
            report.module_installed("test_db", "x'; DROP TABLE x; --")


class TestTheRedirects(unittest.TestCase):
    def test_moved_pages_go_to_their_new_address(self):
        entries = [
            {
                "state": "moved",
                "via": "content",
                "path": "/a",
                "new_path": "/b",
            },
            {
                "state": "moved",
                "via": "redirect",
                "path": "/c",
                "new_path": "/d",
            },
            {"state": "removed", "path": "/e", "new_path": None},
        ]
        self.assertEqual(
            report.proposed_redirects(entries),
            [("/a", "/b", "moved"), ("/e", "/", "removed")],
        )

    def test_removed_pages_are_redirected_only_on_request(self):
        with tempfile.TemporaryDirectory() as dossier:
            chemin = os.path.join(dossier, "report.json")
            with open(chemin, "w") as f:
                json.dump(
                    {
                        "target": {"database": "cible"},
                        "redirects": [
                            ["/a", "/b", "moved"],
                            ["/o'k", "/", "removed"],
                        ],
                    },
                    f,
                )
            with mock.patch.object(
                report.subprocess, "run"
            ) as run, contextlib.redirect_stdout(io.StringIO()):
                run.return_value = mock.Mock(returncode=0, stderr="")
                report.apply_redirects(chemin)
                sql = run.call_args[0][0][-1]
                self.assertIn("'/a'", sql)
                self.assertNotIn("/o''k", sql)
                report.apply_redirects(chemin, include_removed=True)
                sql = run.call_args[0][0][-1]
                # L'apostrophe est doublée : la valeur ne sort pas du SQL.
                self.assertIn("'/o''k'", sql)
                self.assertIn("NOT EXISTS", sql)


class TestTheHtml(unittest.TestCase):
    def rapport(self, entries):
        return {
            "generated": "2026-01-01 00:00",
            "mobile": True,
            "source": {"version": "12.0", "database": "avant"},
            "target": {"version": "19.0", "database": "apres"},
            "entries": entries,
            "sitewide": {"links": ["/pied"], "images": []},
            "menus": ([], [], []),
            "modules": (["vieux"], {"a": "b"}, ["neuf"]),
            "cow_history": [
                {"version": 13, "removed": ["k"], "added": [], "changed": []}
            ],
            "put_aside": [
                {"id": "1", "key": "zz_cow_archive.k", "active": False}
            ],
            "redirects": [("/a", "/", "removed")],
            "command": "cmd",
            "command_redirects": "cmd --apply-redirects",
            "hops": ["13.0", "14.0"],
            "view_errors": {
                "13.0": {
                    "total": 7,
                    "distinct": 2,
                    "by_kind": {"not_located": 5, "field_missing": 2},
                    "attempts": 2,
                    "rows": [
                        {
                            "kind": "not_located",
                            "view": "base.vue_inventee",
                            "model": "res.partner",
                            "message": "Element '<xpath expr=\"//x\">'"
                            " cannot be located in parent view",
                            "count": 5,
                        },
                        {
                            "kind": "field_missing",
                            "view": None,
                            "model": None,
                            "message": "Field `champ_invente` does not exist",
                            "count": 2,
                        },
                    ],
                    "dropped": 0,
                    "logged": True,
                },
                "14.0": {
                    "total": 0,
                    "distinct": 0,
                    "by_kind": {},
                    "attempts": 0,
                    "rows": [],
                    "dropped": 0,
                    "logged": False,
                },
            },
        }

    def test_customer_content_is_escaped(self):
        hostile = page(
            "/a", text="<script>alert(1)</script>", title="<b>x</b>"
        )
        entries = report.compare_pages([page("/a", text=LONG)], [hostile])
        sortie = report.render(self.rapport(entries))
        self.assertNotIn("<script>alert(1)</script>", sortie)
        self.assertIn("&lt;b&gt;x&lt;/b&gt;", sortie)

    def test_every_section_is_there(self):
        entries = report.compare_pages(
            [page("/a", text=LONG)], [page("/a", status=404)]
        )
        sortie = report.render(self.rapport(entries))
        for ancre in (
            "summary",
            "todo",
            "pages",
            "menus",
            "redirects",
            "migration",
            "backoffice",
        ):
            self.assertIn(f"id='{ancre}'", sortie)
        self.assertIn("data-state='removed'", sortie)
        self.assertIn("class='review'", sortie)
        self.assertIn("/pied", sortie)

    def test_view_problems_are_counted_per_hop(self):
        entries = report.compare_pages([page("/a", text=LONG)], [page("/a")])
        sortie = report.render(self.rapport(entries))
        self.assertIn("id='view-errors'", sortie)
        self.assertIn("href='#view-errors'", sortie)
        # 13.0 : total, distincts, par type (not_located puis field_missing,
        # dans l'ordre des types), tentatives.
        self.assertIn(
            "<tr><td>13.0</td><td>7</td><td>2</td><td>5</td><td>2</td>"
            "<td>2</td></tr>",
            sortie,
        )
        self.assertIn("OpenUpgrade 14", sortie)
        # 19.0, la cible, n'a pas de journal lu.
        self.assertIn("<tr><td>19.0</td><td colspan='5'>", sortie)
        self.assertIn("base.vue_inventee", sortie)
        self.assertNotIn('<xpath expr="//x">', sortie)
        self.assertIn("&lt;xpath expr=&quot;//x&quot;&gt;", sortie)

    def test_the_hop_detail_agrees_with_problems_in_french(self):
        from script.todo import todo_i18n

        entries = report.compare_pages([page("/a", text=LONG)], [page("/a")])
        rapport = self.rapport(entries)
        with mock.patch.object(todo_i18n, "_current_lang", "fr"):
            sortie = report.view_errors_by_hop_html(rapport)
        self.assertIn("Odoo 13.0 — 7 problèmes, 2 distincts</summary>", sortie)

    def test_a_report_without_view_problems_renders(self):
        entries = report.compare_pages([page("/a", text=LONG)], [page("/a")])
        rapport = self.rapport(entries)
        del rapport["view_errors"]
        del rapport["hops"]
        sortie = report.render(rapport)
        self.assertIn("id='view-errors'", sortie)

    def test_the_step_logs_come_from_the_progression_checkout(self):
        racine = os.path.join(os.sep, "x", "checkout_invente")
        self.assertEqual(
            report.step_log_dir(
                "base_inventee", os.path.join(racine, report.PROGRESSION_FILE)
            ),
            os.path.join(
                racine,
                "private",
                "odoo",
                "migration",
                "base_inventee",
                "step_log",
            ),
        )
        archive = os.path.join(
            racine,
            "private",
            "odoo",
            "migration",
            "base_inventee",
            "migration_log",
            "a.json",
        )
        self.assertEqual(
            report.step_log_dir("base_inventee", archive),
            os.path.join(
                racine,
                "private",
                "odoo",
                "migration",
                "base_inventee",
                "step_log",
            ),
        )
        self.assertIsNone(report.step_log_dir("base_inventee", None))

    def test_a_screenshot_is_linked_full_size(self):
        avec = page("/a", text=LONG)
        avec["shots"] = {
            "desktop": {
                "file": "images/target/a_desktop.jpg",
                "width": 1366,
                "height": 2000,
                "cut": False,
            }
        }
        entries = report.compare_pages([page("/a", text=LONG)], [avec])
        sortie = report.render(self.rapport(entries))
        self.assertIn("href='images/target/a_desktop.jpg'", sortie)
        self.assertIn("loading='lazy'", sortie)

    def test_every_label_is_translated(self):
        import re

        with open(report.__file__, encoding="utf-8") as f:
            source = f.read()
        cles = set(re.findall(r"""\bt\(\s*["']([^"']+)["']\s*\)""", source))
        cles |= set(report.STATE_LABEL.values())
        manquantes = sorted(c for c in cles if c not in todo_i18n.TRANSLATIONS)
        self.assertEqual(manquantes, [])


class TestTheRemovedPagesAreRestored(unittest.TestCase):
    def lire(self, reponses):
        return mock.patch.object(
            report, "psql_rows", side_effect=lambda db, sql: reponses.pop(0)
        )

    def test_the_site_copy_and_its_translated_terms_are_read(self):
        reponses = [
            [
                {
                    "id": 7,
                    "name": "About us",
                    "website_id": 1,
                    "indexed": True,
                    "arch": '<t t-name="website.aboutus"><h1>About us</h1></t>',
                }
            ],
            [{"src": "About us", "value": "À propos"}],
        ]
        with self.lire(reponses):
            page_lue = report.source_page("db", "/aboutus", "fr_CA")
        self.assertIn("<h1>À propos</h1>", page_lue["arch"])
        self.assertEqual(page_lue["website_id"], 1)

    def test_a_json_arch_gives_the_site_language(self):
        reponses = [
            [
                {
                    "id": 7,
                    "name": "x",
                    "website_id": 0,
                    "indexed": False,
                    "arch": json.dumps(
                        {"en_US": "<t>en</t>", "fr_CA": "<t>fr</t>"}
                    ),
                }
            ]
        ]
        with self.lire(reponses):
            page_lue = report.source_page("db", "/x", "fr_CA")
        self.assertEqual(page_lue["arch"], "<t>fr</t>")
        self.assertFalse(page_lue["indexed"])

    def test_a_module_route_cannot_be_restored(self):
        with self.lire([[]]):
            self.assertIsNone(report.source_page("db", "/livechat", "fr_CA"))

    def test_the_pushed_script_is_valid_python(self):
        import ast

        script = report.RESTORE_SCRIPT % {"data": json.dumps([{"url": "/a"}])}
        ast.parse(script)
        # Une page déjà présente n'est jamais écrasée.
        self.assertIn('"exists"', script)
        self.assertIn("env.cr.savepoint()", script)

    def test_only_a_page_with_a_record_gets_a_command(self):
        entries = [
            {"state": "removed", "path": "/aboutus"},
            {"state": "removed", "path": "/livechat"},
            {"state": "modified", "path": "/"},
        ]
        with mock.patch.object(
            report, "site_lang", return_value="fr_CA"
        ), mock.patch.object(
            report,
            "source_page",
            side_effect=lambda db, p, l: (
                {"url": p} if p == "/aboutus" else None
            ),
        ):
            nombre = report.mark_restorable(entries, "db", "r.json")
        self.assertEqual(nombre, 1)
        self.assertIn("--path /aboutus --apply", entries[0]["restore_command"])
        self.assertNotIn("restore_command", entries[1])

    def test_the_dry_run_writes_nothing(self):
        with tempfile.TemporaryDirectory() as dossier:
            chemin = os.path.join(dossier, "report.json")
            with open(chemin, "w") as f:
                json.dump(
                    {
                        "source": {"database": "s", "version": "12.0"},
                        "target": {"database": "c", "version": "19.0"},
                        "entries": [{"state": "removed", "path": "/a"}],
                    },
                    f,
                )
            with mock.patch.object(
                report, "site_lang", return_value="fr_CA"
            ), mock.patch.object(
                report,
                "source_page",
                return_value={"url": "/a", "arch": "<t/>"},
            ), mock.patch.object(
                report.subprocess, "run"
            ) as run, contextlib.redirect_stdout(
                io.StringIO()
            ):
                self.assertEqual(report.restore_pages(chemin), 1)
            run.assert_not_called()


class TestTheVersionWhereItChanged(unittest.TestCase):
    def test_the_intermediate_databases_are_found_by_name(self):
        versions = {
            "b": "12.0",
            "b_upgrade_13": "13.0",
            "b_upgrade_15": "15.0",
            "b_upgrade_16": "16.0",
        }
        with mock.patch.object(
            report, "database_version", side_effect=versions.get
        ):
            self.assertEqual(
                report.intermediate_databases("b", "b_upgrade_16"),
                # 14 manque : il est simplement absent de la frise.
                [("13.0", "b_upgrade_13"), ("15.0", "b_upgrade_15")],
            )

    def test_the_first_differing_version_is_named(self):
        source = {"version": "12.0", "pages": [page("/a", text=LONG)]}
        hops = [
            {"version": "13.0", "pages": [page("/a", text=LONG)]},
            {"version": "14.0", "pages": [page("/a", status=404)]},
        ]
        target = {"version": "15.0", "pages": [page("/a", status=404)]}
        entries = report.compare_pages(source["pages"], target["pages"])
        report.add_timeline(entries, source, hops, target, "/nulle/part")
        item = entries[0]
        self.assertEqual(item["changed_at"], "14.0")
        self.assertEqual(
            [e["version"] for e in item["timeline"]],
            ["12.0", "13.0", "14.0", "15.0"],
        )
        self.assertEqual(item["timeline"][2]["changes"], ["HTTP 404"])
        # Toujours 404 au palier suivant : rien de NOUVEAU n'y change.
        self.assertEqual(item["timeline"][3]["changes"], [])

    def test_a_text_change_is_dated(self):
        neuf = LONG.replace("numéro 1 ", "numéro un ")
        changes = report.hop_changes(
            page("/a", text=LONG), page("/a", text=neuf), "/nulle/part"
        )
        self.assertEqual(len(changes), 1)

    def test_the_strip_needs_more_than_two_versions(self):
        deux = {"timeline": [{"version": "12.0"}, {"version": "19.0"}]}
        self.assertEqual(report.timeline_html(deux), "")
        trois = {
            "changed_at": "14.0",
            "timeline": [
                {"version": v, "status": 200, "file": None, "changes": c}
                for v, c in (
                    ("12.0", []),
                    ("14.0", ["HTTP 404"]),
                    ("19.0", []),
                )
            ],
        }
        sortie = report.timeline_html(trois)
        self.assertIn("class='hop changed'", sortie)
        self.assertIn("14.0", sortie)


class TestTheTheme(unittest.TestCase):
    PALETTE_12 = {
        "alpha": "#f15928",
        "beta": "#280353",
        "gamma": "#8AA8A1",
        "delta": "#cdd4d2",
        "epsilon": "#5f716e",
        "menu": "#280353",
        "footer": "#280353",
    }

    def test_the_named_colours_become_numbered(self):
        plan = report.theme_plan(self.PALETTE_12)
        self.assertEqual(plan["o-color-1"], "#f15928")
        self.assertEqual(plan["o-color-2"], "#280353")
        self.assertEqual(plan["o-color-3"], "#8AA8A1")
        self.assertEqual(plan["o-color-5"], "#5f716e")
        # o-color-4 est le fond de toutes les pages depuis la 14.
        self.assertNotIn("o-color-4", plan)

    def test_header_and_footer_take_the_preset_with_their_background(self):
        plan = report.theme_plan(self.PALETTE_12)
        # beta → o-color-2, fond de la combinaison o_cc3.
        self.assertEqual(plan["menu"], "3")
        self.assertEqual(plan["footer"], "3")

    def test_a_colour_outside_the_palette_sets_no_preset(self):
        plan = report.theme_plan({"alpha": "#111111", "menu": "#222222"})
        self.assertNotIn("menu", plan)

    def test_the_scss_maps_are_read(self):
        texte = (
            "$o-user-theme-color-palette: map-merge(x, o-map-omit((\n"
            "    'alpha': #f15928,\n    'footer': 5,\n"
            "    // -- hook --\n)));"
        )
        self.assertEqual(
            dict(report.RE_SCSS_COLOR.findall(texte)),
            {"alpha": "#f15928", "footer": "5"},
        )

    def test_the_pushed_script_is_valid_python(self):
        import ast

        ast.parse(report.THEME_SCRIPT % {"data": json.dumps({"plan": {}})})

    def test_the_section_shows_before_after_and_the_command(self):
        rapport = {
            "theme": {
                "source": self.PALETTE_12,
                "target": {"footer": "5"},
                "plan": report.theme_plan(self.PALETTE_12),
            },
            "command_theme": "cmd --restore-theme r.json --apply",
        }
        sortie = report.theme_html(rapport, "Odoo 12.0", "Odoo 19.0")
        self.assertIn("background:#f15928", sortie)
        self.assertIn("--restore-theme", sortie)
        self.assertEqual(report.theme_html({}, "a", "b"), "")


class TestTheBackOffice(unittest.TestCase):
    def test_the_web_client_address_follows_the_version(self):
        self.assertEqual(
            report.app_url("12.0", 5, 42), "/web#action=42&menu_id=5"
        )
        self.assertEqual(
            report.app_url("17.0", 5, 42), "/web#action=42&menu_id=5"
        )
        self.assertEqual(report.app_url("18.0", 5, 42), "/odoo/action-42")
        self.assertEqual(report.app_url("19.0", 5, 42), "/odoo/action-42")

    def test_the_apps_are_paired_by_name(self):
        avant = [{"name": "CRM"}, {"name": "Agile"}]
        apres = [{"name": "CRM"}, {"name": "Documents"}]
        paires = {n: (a, b) for n, a, b in report.compare_apps(avant, apres)}
        self.assertTrue(all(paires["CRM"]))
        self.assertIsNone(paires["Agile"][1])
        self.assertIsNone(paires["Documents"][0])

    def test_each_state_is_shown(self):
        rapport = {
            "apps": report.compare_apps(
                [{"name": "CRM", "menu": "Pipeline"}, {"name": "Agile"}],
                [
                    {"name": "CRM", "menu": "Pipeline", "error": "Boum <b>"},
                    {"name": "Documents", "menu": "Fichiers"},
                ],
            )
        }
        sortie = report.backoffice_html(rapport, "Odoo 12.0", "Odoo 19.0")
        self.assertIn("data-state='error'", sortie)
        self.assertIn("data-state='removed'", sortie)
        self.assertIn("data-state='added'", sortie)
        self.assertIn("Boum &lt;b&gt;", sortie)

    def test_no_test_user_is_said(self):
        sortie = report.backoffice_html({"apps": []}, "a", "b")
        self.assertIn("id='backoffice'", sortie)
        self.assertIn("--no-backoffice", sortie)


class TestTheReportReadsInBothThemes(unittest.TestCase):
    def test_a_link_takes_the_accent_of_the_theme(self):
        # Sans règle, un lien garde le bleu foncé du navigateur, illisible
        # sur le fond sombre.
        self.assertIn("a{color:var(--accent)}", report.CSS)
        self.assertIn("color-scheme:light dark", report.CSS)

    def test_the_size_tabs_hide_only_the_screenshots(self):
        # Les boutons portent eux aussi data-size : les viser les cacherait,
        # et l'onglet Bureau disparaîtrait au premier clic sur Mobile.
        self.assertIn("querySelectorAll('.shots[data-size]')", report.JS)
        carte = report.page_card(
            {"state": "modified", "path": "/x"}, 0, "12", "19", True
        )
        self.assertIn("<button data-size='desktop'", carte)
        self.assertIn("<div class='shots' data-size='mobile' hidden>", carte)


class TestTheEndOfMigrationOffersIt(unittest.TestCase):
    def offre(self, reponse, statut=0):
        from script.todo.todo_upgrade import TodoUpgrade

        upgrade = TodoUpgrade.__new__(TodoUpgrade)
        lancees = []
        self.evenements = []
        upgrade.ask = lambda texte, default=None: reponse or default
        upgrade.run_captured = lambda cmd: lancees.append(cmd) or statut
        upgrade.record_event = lambda *a: self.evenements.append(a)
        with mock.patch("sys.stdout", new_callable=io.StringIO) as sortie:
            upgrade.prompt_migration_report("avant", "avant_upgrade_19")
        self.sortie = sortie.getvalue()
        return lancees

    def test_a_failed_report_is_a_problem_with_its_command(self):
        """Un rapport en échec laisse une ligne « ❌ » que le détecteur relève,
        un événement d'échec, et la commande qui le refait."""
        lancees = self.offre("", statut=1)
        self.assertIn("❌", self.sortie)
        self.assertIn(lancees[0], self.sortie)
        self.assertEqual(self.evenements[0][:3], ("command", "report_migration.py", 1))

    def test_a_written_report_records_nothing(self):
        self.offre("")
        self.assertEqual(self.evenements, [])
        self.assertNotIn("❌", self.sortie)

    def test_enter_writes_the_report_of_the_first_and_last_bases(self):
        lancees = self.offre("")
        self.assertEqual(len(lancees), 1)
        self.assertIn("report_migration.py", lancees[0])
        self.assertIn("-s avant -t avant_upgrade_19", lancees[0])

    def test_n_writes_nothing(self):
        self.assertEqual(self.offre("n"), [])


class TestStartOdooIsAGroup(unittest.TestCase):
    """start_odoo rend un groupe de processus que smoke.stop_server arrête
    en entier ; un Popen brut n'a pas le `tuer` que stop_server appelle."""

    def test_stop_server_stops_what_start_odoo_started(self):
        dossier = tempfile.TemporaryDirectory()
        self.addCleanup(dossier.cleanup)
        journal = os.path.join(dossier.name, "odoo.log")
        argv = [sys.executable, "-c", "import time; time.sleep(60)"]
        libre = mock.patch.object(
            report.smoke, "port_is_taken", return_value=False
        )
        argv_patch = mock.patch.object(
            report, "server_argv", return_value=argv
        )
        with libre, argv_patch:
            server = report.start_odoo("18.0", "base_x", 8999, {}, journal)
        self.addCleanup(lambda: server.vivant() and server.tuer(grace=0))
        self.assertTrue(server.vivant())
        server.grace = 0
        report.smoke.stop_server(server)
        self.assertFalse(server.vivant())
        self.assertTrue(server.erplibre_log.closed)


if __name__ == "__main__":
    unittest.main()
