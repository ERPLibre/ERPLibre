#!/usr/bin/env python3
# © 2021-2026 TechnoLibre (http://www.technolibre.ca)
# License AGPL-3.0 or later (http://www.gnu.org/licenses/agpl)

"""Le dialogue avec la base des trois outils d'après-montée.

`fix_cow_render`, `check_stale_scss` et `fix_duplicate_index` ont leurs
règles éprouvées ailleurs, fonction par fonction. Ce fichier éprouve ce
qui les relie à PostgreSQL et à la ligne de commande : la requête part en
lecture seule, une base muette donne le code 2 et non un faux « tout va
bien », `--apply` écrit UNE fois puis relit, et le code de sortie dit ce
que la relecture a vu.

psql n'est jamais lancé : `subprocess.run` ou `run_psql` est remplacé par
une fausse base qui répond aux requêtes que l'outil émet réellement, et
qui applique les UPDATE et DROP qu'il écrit.
"""

import contextlib
import io
import json
import os
import re
import shutil
import sys
import tempfile
import types
import unittest
from unittest import mock

sys.path.append(os.path.normpath(os.path.join(os.path.dirname(__file__), "..")))

from script.odoo.migration import check_stale_scss as scss  # noqa: E402
from script.odoo.migration import fix_cow_render as cow  # noqa: E402
from script.odoo.migration import fix_duplicate_index as idx  # noqa: E402

# Le module porte l'ancrage ; la copie ne l'a pas et appelle un gabarit
# que la base ne connaît plus. Le texte de la page est celui qu'un
# utilisateur aurait écrit.
ARCH_MODULE = (
    "<t t-name='website.demo_contact'>"
    "<t t-call='website.layout'>"
    "<t t-set='demo_form_values' t-value='1'/>"
    "<div id='wrap'><h1>Module</h1></div>"
    "</t></t>"
)
ARCH_COPIE = (
    "<t t-name='website.demo_contact'>"
    "<t t-call='website.layout'>"
    "<div id='wrap'><h1>Texte de la page demo</h1>"
    "<t t-call='website.demo_gabarit_disparu'/></div>"
    "</t></t>"
)
ARCH_COPIE_SAINE = (
    "<t t-name='website.demo_contact'>"
    "<t t-call='website.layout'>"
    "<t t-set='demo_form_values' t-value='1'/>"
    "<div id='wrap'><h1>Texte de la page demo</h1></div>"
    "</t></t>"
)
ARCH_ENFANT = (
    "<data><xpath expr=\"//t[@t-set='demo_form_values']\""
    " position='after'><t t-set='demo_autre' t-value='2'/></xpath></data>"
)
EXPR = "//t[@t-set='demo_form_values']"

# Le cadre de toute requête de `fetch` : la requête interne est extraite
# pour décider quoi répondre.
RE_FETCH = re.compile(
    r"^SELECT coalesce\(json_agg\(x\), '\[\]'\) FROM \((.*)\) x$", re.S
)
RE_UPDATE = re.compile(
    r"^UPDATE ir_ui_view SET arch_db = (.*) WHERE id = (\d+);$", re.S
)
RE_DOLLAR = re.compile(r"\$elcow\$(.*?)\$elcow\$", re.S)


class EnAnglais(unittest.TestCase):
    """Fixe la langue des messages pour toute la classe."""

    def setUp(self):
        from script.todo import todo_i18n

        self.addCleanup(setattr, todo_i18n, "_current_lang", todo_i18n._current_lang)
        todo_i18n._current_lang = "en"

    def patch(self, cible, attribut, **kw):
        patcher = mock.patch.object(cible, attribut, **kw)
        objet = patcher.start()
        self.addCleanup(patcher.stop)
        return objet

    def tmpdir(self):
        chemin = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, chemin, ignore_errors=True)
        return chemin

    def chdir(self, chemin):
        self.addCleanup(os.chdir, os.getcwd())
        os.chdir(chemin)


def termine(returncode=0, stdout="", stderr=""):
    """Le résultat d'un `subprocess.run` simulé."""
    return mock.Mock(returncode=returncode, stdout=stdout, stderr=stderr)


# ---------------------------------------------------------------------------
# fix_cow_render
# ---------------------------------------------------------------------------


class FausseBaseVues:
    """Une table ir_ui_view qui répond aux requêtes de fix_cow_render.

    Chaque vue est un dict : id, key, inherit_id, website_id, arch_fs,
    active, arch (dict par langue si `jsonb`, chaîne sinon). Les lectures
    exigent `read_only=True`, les UPDATE `read_only=False`, et un UPDATE
    réécrit réellement l'arch : la relecture de `--apply` voit donc ce que
    l'outil a écrit, et non ce que le test a prévu.
    """

    def __init__(self, vues, jsonb=True):
        self.vues = {v["id"]: v for v in vues}
        self.jsonb = jsonb
        self.ecritures = []
        self.muettes = []
        self.echec_ecriture = False

    def arch(self, vue, sql):
        if "json_build_object('', arch_db)" in sql:
            return {"": vue["arch"]}
        return vue["arch"]

    def run_psql(self, database, sql, read_only=True):
        if any(motif in sql for motif in self.muettes):
            return None
        if sql.startswith("UPDATE"):
            assert not read_only, "un UPDATE doit lever la lecture seule"
            if self.echec_ecriture:
                return None
            self.ecritures.append(sql)
            self.appliquer(sql)
            return "UPDATE 1\n"
        assert read_only, f"une lecture doit rester en lecture seule : {sql}"
        if "information_schema.columns" in sql:
            # website_id et arch_updated : la base les porte toutes deux.
            colonne = re.search(r"column_name='(website_id|arch_updated)'", sql)
            if colonne:
                return f"{colonne[1]}\n"
            return "jsonb\n" if self.jsonb else "character varying\n"
        if sql.startswith("SELECT key FROM ir_ui_view"):
            return "".join(f"{v['key']}\n" for v in self.vues.values() if v.get("key"))
        interne = RE_FETCH.match(sql).group(1)
        return json.dumps(self.lignes(interne))

    def lignes(self, sql):
        vues = list(self.vues.values())
        if "website_id IS NOT NULL" in sql:
            return [
                {"id": v["id"], "key": v["key"], "arch": self.arch(v, sql)}
                for v in vues
                if v.get("website_id")
                and (not v.get("arch_fs") or v.get("arch_updated"))
                and v.get("active", True)
            ]
        if "WHERE key IN (" in sql:
            # module_twins : la plus ancienne vue module de chaque clé.
            cles = set(re.findall(r"'([^']*)'", sql.split("IN (", 1)[1].split(")")[0]))
            jumelles = {}
            for v in sorted(vues, key=lambda v: v["id"]):
                if v["key"] in cles and not v.get("website_id"):
                    jumelles.setdefault(
                        v["key"], {"key": v["key"], "arch": self.arch(v, sql)}
                    )
            return list(jumelles.values())
        if "inherit_id IN (" in sql:
            parents = {int(i) for i in re.search(r"IN \(([\d,]+)\)", sql)[1].split(",")}
            return [
                {
                    "id": v["id"],
                    "key": v["key"],
                    "inherit_id": v["inherit_id"],
                    "arch": self.arch(v, sql),
                }
                for v in vues
                if v.get("inherit_id") in parents and v.get("active", True)
            ]
        if "WHERE key = '" in sql:
            cle = re.search(r"WHERE key = '([^']*)'", sql)[1]
            return [
                {"arch": self.arch(v, sql)}
                for v in vues
                if v["key"] == cle and not v.get("website_id") and v.get("arch_fs")
            ][:1]
        vue_id = int(re.search(r"WHERE id = (\d+)", sql)[1])
        return [
            {"id": v["id"], "key": v["key"], "arch": self.arch(v, sql)}
            for v in vues
            if v["id"] == vue_id
        ]

    def appliquer(self, sql):
        corps, vue_id = RE_UPDATE.match(sql).groups()
        morceaux = RE_DOLLAR.findall(corps)
        if corps.startswith("jsonb_build_object"):
            arch = dict(zip(morceaux[0::2], morceaux[1::2]))
        else:
            arch = morceaux[0]
        self.vues[int(vue_id)]["arch"] = arch


def parc(arch_copie_en, arch_copie_fr, jsonb=True):
    """Un module, sa copie de site, un enfant qui vise la copie.

    Plus une copie inactive cassée et une copie saine, qui ne doivent
    jamais apparaître au rapport.
    """

    def langues(en, fr):
        if not jsonb:
            return en
        return {"en_US": en, "fr_CA": fr}

    return [
        {
            "id": 10,
            "key": "website.demo_contact",
            "website_id": None,
            "arch_fs": "website/views/demo.xml",
            "arch": langues(ARCH_MODULE, ARCH_MODULE),
        },
        {
            "id": 11,
            "key": "website.demo_contact",
            "website_id": 1,
            "arch_fs": "",
            "arch": langues(arch_copie_en, arch_copie_fr),
        },
        {
            "id": 12,
            "key": "website_demo.contact_enfant",
            "inherit_id": 11,
            "website_id": None,
            "arch_fs": "website_demo/views/enfant.xml",
            "arch": langues(ARCH_ENFANT, ARCH_ENFANT),
        },
        {
            "id": 13,
            "key": "website.demo_inactive",
            "website_id": 1,
            "arch_fs": "",
            "active": False,
            "arch": langues(
                "<t><t t-call='demo.absent'/></t>",
                "<t><t t-call='demo.absent'/></t>",
            ),
        },
        {
            "id": 14,
            "key": "website.demo_saine",
            "website_id": 1,
            "arch_fs": "",
            "arch": langues(
                "<t><t t-call='website.layout'/></t>",
                "<t><t t-call='website.layout'/></t>",
            ),
        },
        {
            "id": 15,
            "key": "website.layout",
            "website_id": None,
            "arch_fs": "website/views/layout.xml",
            "arch": langues("<t/>", "<t/>"),
        },
    ]


class TestCowRunPsql(unittest.TestCase):
    def test_reads_are_read_only_on_the_server(self):
        """Une lecture part avec default_transaction_read_only et sans psqlrc."""
        with mock.patch.object(
            cow.subprocess, "run", return_value=termine(stdout="jsonb\n")
        ) as run:
            self.assertEqual("jsonb\n", cow.run_psql("demo_cow", "SELECT 1"))
        argv = run.call_args.args[0]
        env = run.call_args.kwargs["env"]
        self.assertEqual("psql", argv[0])
        self.assertIn("-X", argv)
        self.assertIn("-w", argv)
        self.assertEqual("demo_cow", argv[argv.index("-d") + 1])
        self.assertEqual("SELECT 1", argv[-1])
        self.assertIn("default_transaction_read_only=on", env["PGOPTIONS"])
        self.assertEqual("", env["PSQLRC"])

    def test_a_write_lifts_the_read_only_option(self):
        """`read_only=False` n'impose pas la lecture seule à la session."""
        with (
            mock.patch.dict(os.environ),
            mock.patch.object(cow.subprocess, "run", return_value=termine()) as run,
        ):
            os.environ.pop("PGOPTIONS", None)
            cow.run_psql("demo_cow", "UPDATE x", read_only=False)
        self.assertNotIn("PGOPTIONS", run.call_args.kwargs["env"])

    def test_a_failure_is_none_not_an_empty_answer(self):
        """Un code non nul rend None, que l'appelant distingue de « rien »."""
        with mock.patch.object(
            cow.subprocess,
            "run",
            return_value=termine(returncode=2, stdout="partiel"),
        ):
            self.assertIsNone(cow.run_psql("demo_cow", "SELECT 1"))


class TestCowQueries(unittest.TestCase):
    def test_the_column_type_decides_jsonb(self):
        """jsonb rend True ; varchar et une base muette rendent False."""
        for sortie, attendu in (
            ("jsonb\n", True),
            ("character varying\n", False),
            (None, False),
            ("", False),
        ):
            with (
                self.subTest(sortie=sortie),
                mock.patch.object(cow, "run_psql", return_value=sortie),
            ):
                self.assertIs(attendu, cow.arch_is_jsonb("demo_cow"))

    def test_fetch_wraps_the_query_in_one_json_round_trip(self):
        """La requête est enveloppée dans json_agg et le JSON est décodé."""
        with mock.patch.object(
            cow, "run_psql", return_value='[{"id": 1, "arch": "<a>\\n</a>"}]\n'
        ) as run:
            lignes = cow.fetch("demo_cow", "SELECT id FROM t")
        self.assertEqual([{"id": 1, "arch": "<a>\n</a>"}], lignes)
        self.assertEqual(
            "SELECT coalesce(json_agg(x), '[]') FROM (SELECT id FROM t) x",
            run.call_args.args[1],
        )

    def test_fetch_tells_silence_from_emptiness(self):
        """Base muette ou JSON illisible : None ; sortie vide : liste vide."""
        for sortie, attendu in ((None, None), ("pas du json", None), ("", [])):
            with (
                self.subTest(sortie=sortie),
                mock.patch.object(cow, "run_psql", return_value=sortie),
            ):
                self.assertEqual(attendu, cow.fetch("demo_cow", "SELECT 1"))

    def test_known_keys_drops_blank_lines(self):
        """Les clés sont nettoyées et les lignes vides écartées."""
        with mock.patch.object(
            cow, "run_psql", return_value=" website.layout \n\ndemo.a\n"
        ):
            self.assertEqual({"website.layout", "demo.a"}, cow.known_keys("demo_cow"))
        with mock.patch.object(cow, "run_psql", return_value=None):
            self.assertIsNone(cow.known_keys("demo_cow"))

    def test_no_copy_means_no_children_query(self):
        """Sans copie, aucune requête d'enfants n'est émise."""
        with mock.patch.object(cow, "fetch") as fetch:
            self.assertEqual({}, cow.children_of("demo_cow", True, []))
        fetch.assert_not_called()

    def test_children_are_grouped_by_parent(self):
        """Chaque enfant est rangé sous l'id de la vue dont il hérite."""
        lignes = [
            {"id": 3, "inherit_id": 1},
            {"id": 4, "inherit_id": 2},
            {"id": 5, "inherit_id": 1},
        ]
        with mock.patch.object(cow, "fetch", return_value=lignes) as fetch:
            enfants = cow.children_of("demo_cow", True, [1, 2])
        self.assertEqual([3, 5], [e["id"] for e in enfants[1]])
        self.assertEqual([4], [e["id"] for e in enfants[2]])
        self.assertIn("inherit_id IN (1,2)", fetch.call_args.args[1])

    def test_the_module_twin_is_a_file_backed_view_without_website(self):
        """La jumelle est cherchée par clé, sans website_id, avec arch_fs."""
        with mock.patch.object(cow, "fetch", return_value=[{"arch": "<t/>"}]) as fetch:
            self.assertEqual("<t/>", cow.module_twin("demo_cow", True, "k.v"))
        sql = fetch.call_args.args[1]
        self.assertIn("key = 'k.v'", sql)
        self.assertIn("website_id IS NULL", sql)
        self.assertIn("coalesce(arch_fs, '') <> ''", sql)
        for vide in (None, []):
            with (
                self.subTest(vide=vide),
                mock.patch.object(cow, "fetch", return_value=vide),
            ):
                self.assertIsNone(cow.module_twin("demo_cow", True, "k.v"))


class TestCowAudit(EnAnglais):
    def base(self, en=ARCH_COPIE, fr=ARCH_COPIE, jsonb=True):
        base = FausseBaseVues(parc(en, fr, jsonb=jsonb), jsonb=jsonb)
        self.patch(cow, "run_psql", side_effect=base.run_psql)
        return base

    def test_it_reports_the_missing_anchor_and_the_dangling_call(self):
        """La copie cassée est nommée avec l'enfant, l'xpath et l'appel."""
        self.base()
        rapport = cow.audit("demo_cow")
        self.assertTrue(rapport["jsonb"])
        self.assertEqual([11], [v["id"] for v in rapport["views"]])
        vue = rapport["views"][0]
        self.assertEqual(["website.demo_gabarit_disparu"], vue["calls"])
        self.assertEqual(
            {(12, EXPR, "en_US"), (12, EXPR, "fr_CA")},
            {(m["enfant"], m["expr"], m["langue"]) for m in vue["anchors"]},
        )

    def test_a_language_that_still_renders_is_not_reported(self):
        """Seule la langue privée de l'ancrage figure au rapport."""
        self.base(
            en=ARCH_COPIE_SAINE,
            fr=ARCH_COPIE_SAINE.replace(
                "<t t-set='demo_form_values' t-value='1'/>", ""
            ),
        )
        vue = cow.audit("demo_cow")["views"][0]
        self.assertEqual(["fr_CA"], [m["langue"] for m in vue["anchors"]])
        self.assertEqual([], vue["calls"])

    def test_inactive_and_healthy_copies_stay_out(self):
        """Une copie inactive ou saine n'apparaît jamais."""
        self.base(en=ARCH_COPIE_SAINE, fr=ARCH_COPIE_SAINE)
        self.assertEqual([], cow.audit("demo_cow")["views"])

    def test_a_varchar_arch_is_read_as_one_nameless_language(self):
        """En varchar, l'arch se lit sous la langue vide."""
        self.base(jsonb=False)
        rapport = cow.audit("demo_cow")
        self.assertFalse(rapport["jsonb"])
        self.assertEqual([""], [m["langue"] for m in rapport["views"][0]["anchors"]])

    def test_a_silent_database_gives_no_report(self):
        """Copies ou clés illisibles : audit rend None, pas un rapport vide."""
        for motif in ("website_id IS NOT NULL", "WHERE key IS NOT NULL"):
            with self.subTest(motif=motif):
                base = self.base()
                base.muettes.append(motif)
                self.assertIsNone(cow.audit("demo_cow"))

    @unittest.expectedFailure
    def test_a_silent_children_query_is_not_a_clean_bill(self):
        """Une requête d'enfants muette ne doit pas valoir « aucun enfant ».

        Défaut : `children_of` traite le None de `fetch` comme une liste
        vide ; `audit` ne voit alors aucun ancrage manquant et annonce la
        copie saine, alors que la base n'a pas répondu.
        """
        base = self.base(
            en=ARCH_COPIE_SAINE.replace(
                "<t t-set='demo_form_values' t-value='1'/>", ""
            ),
            fr=ARCH_COPIE_SAINE.replace(
                "<t t-set='demo_form_values' t-value='1'/>", ""
            ),
        )
        base.muettes.append("inherit_id IN (")
        rapport = cow.audit("demo_cow")
        self.assertTrue(rapport is None or rapport["views"], rapport)


class TestCowPlan(EnAnglais):
    def plan(self, en=ARCH_COPIE, fr=ARCH_COPIE, jsonb=True, sans_module=False):
        vues = parc(en, fr, jsonb=jsonb)
        if sans_module:
            vues = [v for v in vues if v["id"] != 10]
        base = FausseBaseVues(vues, jsonb=jsonb)
        self.patch(cow, "run_psql", side_effect=base.run_psql)
        return cow.plan("demo_cow", cow.audit("demo_cow")), base

    def test_every_repair_of_a_view_rides_one_write(self):
        """Ancrage et appel, deux langues : un seul geste « write », à la fin."""
        gestes, _base = self.plan()
        genres = [g[2] for g in gestes]
        self.assertEqual(1, genres.count("write"))
        self.assertEqual("write", genres[-1])
        self.assertEqual(2, genres.count("anchor"))
        self.assertEqual(2, genres.count("t-call"))

    def test_the_write_carries_both_repairs_in_every_language(self):
        """Le SQL écrit l'ancrage remis et retire l'appel dans chaque langue."""
        gestes, _base = self.plan()
        sql = gestes[-1][4]
        corps, vue_id = RE_UPDATE.match(sql).groups()
        self.assertEqual("11", vue_id)
        morceaux = RE_DOLLAR.findall(corps)
        langues = dict(zip(morceaux[0::2], morceaux[1::2]))
        self.assertEqual(["en_US", "fr_CA"], sorted(langues))
        for langue, texte in langues.items():
            with self.subTest(langue=langue):
                self.assertTrue(cow.locates(texte, EXPR), texte)
                self.assertNotIn("demo_gabarit_disparu", texte)
                self.assertIn("Texte de la page demo", texte)

    def test_without_module_twin_the_anchor_is_refused_not_invented(self):
        """Sans vue module, l'ancrage est « impossible » ; l'appel reste réparé."""
        gestes, _base = self.plan(sans_module=True)
        genres = {g[2] for g in gestes}
        self.assertIn("anchor-impossible", genres)
        self.assertNotIn("anchor", genres)
        self.assertIn("t-call", genres)
        self.assertNotIn(EXPR, gestes[-1][4])

    def test_nothing_repairable_writes_nothing(self):
        """Seul un ancrage impossible : aucun geste ne porte de SQL."""
        sans_appel = ARCH_COPIE.replace(
            "<t t-call='website.demo_gabarit_disparu'/>", ""
        )
        gestes, _base = self.plan(sans_appel, sans_appel, sans_module=True)
        self.assertTrue(gestes)
        self.assertEqual([None], list({g[4] for g in gestes}))

    def test_a_varchar_view_is_written_as_plain_text(self):
        """En varchar, l'UPDATE pose le texte seul, sans jsonb_build_object."""
        gestes, _base = self.plan(jsonb=False)
        sql = gestes[-1][4]
        self.assertNotIn("jsonb_build_object", sql)
        self.assertTrue(cow.locates(RE_DOLLAR.findall(sql)[0], EXPR))

    def test_a_vanished_view_is_skipped(self):
        """Une vue disparue entre l'audit et le plan ne produit aucun geste."""
        rapport = {
            "database": "demo_cow",
            "jsonb": True,
            "views": [{"id": 99, "key": "k", "anchors": [], "calls": []}],
        }
        self.patch(cow, "fetch", return_value=[])
        self.assertEqual([], cow.plan("demo_cow", rapport))

    @unittest.expectedFailure
    def test_an_unrepairable_anchor_is_counted_once_per_language(self):
        """Le même ancrage impossible n'est annoncé qu'une fois par langue.

        Défaut : `plan` parcourt, pour CHAQUE langue, les manques de TOUTES
        les langues. Un ancrage absent en en_US et en fr_CA sans vue
        module donne quatre gestes « anchor-impossible » identiques deux à
        deux, et `render` annonce 4 réparations impossibles au lieu de 2.
        """
        sans_appel = ARCH_COPIE.replace(
            "<t t-call='website.demo_gabarit_disparu'/>", ""
        )
        gestes, _base = self.plan(sans_appel, sans_appel, sans_module=True)
        self.assertEqual(len(gestes), len(set(gestes)), gestes)


class TestCowRender(EnAnglais):
    def test_it_counts_feasible_and_impossible_repairs_apart(self):
        """Le rapport compte à part les réparations faisables et impossibles."""
        rapport = {
            "database": "demo_cow",
            "jsonb": True,
            "views": [
                {
                    "id": 11,
                    "key": "website.demo_contact",
                    "anchors": [{"enfant": 12, "expr": EXPR}],
                    "calls": [],
                }
            ],
        }
        gestes = [
            (11, "k", "anchor", EXPR, None),
            (11, "k", "anchor", EXPR, None),
            (11, "k", "anchor-impossible", EXPR, None),
            (11, "k", "write", "2", "SQL"),
        ]
        texte = "\n".join(cow.render(rapport, gestes))
        self.assertIn(f"2 {cow.t('repair(s) available with --apply')}", texte)
        self.assertIn(f"⚠ 1 {cow.t('cannot be repaired automatically')}", texte)
        self.assertIn("demo_cow", texte)


class TestCowMain(EnAnglais):
    def base(self, en=ARCH_COPIE, fr=ARCH_COPIE, jsonb=True):
        base = FausseBaseVues(parc(en, fr, jsonb=jsonb), jsonb=jsonb)
        self.patch(cow, "run_psql", side_effect=base.run_psql)
        return base

    def main(self, *argv):
        sortie = io.StringIO()
        with contextlib.redirect_stdout(sortie):
            code = cow.main(["-d", "demo_cow", *argv])
        return code, sortie.getvalue()

    def test_an_unreachable_database_exits_2(self):
        """Base muette : code 2 et message, jamais « tout va bien »."""
        self.patch(cow, "run_psql", return_value=None)
        code, texte = self.main()
        self.assertEqual(2, code)
        self.assertIn(cow.t("Cannot read the database: "), texte)
        self.assertNotIn("✅", texte)

    def test_a_clean_database_exits_0(self):
        """Aucune copie cassée : code 0 et confirmation."""
        self.base(ARCH_COPIE_SAINE, ARCH_COPIE_SAINE)
        code, texte = self.main()
        self.assertEqual(0, code)
        self.assertIn(cow.t("Every website copy still renders."), texte)

    def test_the_report_alone_writes_nothing_and_exits_1(self):
        """Sans --apply : rapport, code 1, aucune écriture."""
        base = self.base()
        code, texte = self.main()
        self.assertEqual(1, code)
        self.assertEqual([], base.ecritures)
        self.assertIn("website.demo_gabarit_disparu", texte)

    def test_json_output_is_the_report_itself(self):
        """--json imprime le rapport décodable et rend 1 s'il y a des vues."""
        base = self.base()
        code, texte = self.main("--json")
        self.assertEqual(1, code)
        rapport = json.loads(texte)
        self.assertEqual("demo_cow", rapport["database"])
        self.assertEqual([11], [v["id"] for v in rapport["views"]])
        self.assertEqual([], base.ecritures)

    def test_json_of_a_clean_database_exits_0(self):
        """--json sur une base saine rend 0."""
        self.base(ARCH_COPIE_SAINE, ARCH_COPIE_SAINE)
        code, texte = self.main("--json")
        self.assertEqual(0, code)
        self.assertEqual([], json.loads(texte)["views"])

    def test_apply_repairs_then_rereads(self):
        """--apply écrit une fois, relit, et la vue rend dans les deux langues."""
        base = self.base()
        code, texte = self.main("--apply")
        self.assertEqual(0, code, texte)
        self.assertEqual(1, len(base.ecritures))
        self.assertIn(cow.t("Every website copy renders again."), texte)
        # jsonb_build_object remplace l'objet entier : une langue absente
        # de l'UPDATE disparaît de la vue.
        self.assertEqual(["en_US", "fr_CA"], sorted(base.vues[11]["arch"]))
        for langue, arch in base.vues[11]["arch"].items():
            with self.subTest(langue=langue):
                self.assertTrue(cow.locates(arch, EXPR))
                self.assertNotIn("demo_gabarit_disparu", arch)
                self.assertIn("Texte de la page demo", arch)

    def test_apply_on_a_varchar_database(self):
        """--apply répare aussi l'arch stockée en varchar."""
        base = self.base(jsonb=False)
        code, texte = self.main("--apply")
        self.assertEqual(0, code, texte)
        self.assertTrue(cow.locates(base.vues[11]["arch"], EXPR))

    def test_a_failed_write_exits_2(self):
        """UPDATE refusé : code 2 et message d'échec."""
        base = self.base()
        base.echec_ecriture = True
        code, texte = self.main("--apply")
        self.assertEqual(2, code)
        self.assertIn(cow.t("The correction failed."), texte)

    def test_what_cannot_be_repaired_is_said_after_rereading(self):
        """Un ancrage sans vue module reste : code 1 et avertissement."""
        base = FausseBaseVues(
            [v for v in parc(ARCH_COPIE, ARCH_COPIE) if v["id"] != 10]
        )
        self.patch(cow, "run_psql", side_effect=base.run_psql)
        code, texte = self.main("--apply")
        self.assertEqual(1, code)
        self.assertIn(cow.t("Some copies still cannot render."), texte)
        self.assertNotIn("demo_gabarit_disparu", base.vues[11]["arch"]["en_US"])

    def test_a_reread_that_fails_exits_2(self):
        """La relecture muette après écriture rend 2, pas une victoire."""
        base = self.base()
        appels = []

        def run_psql(database, sql, read_only=True):
            if base.ecritures and "information_schema" not in sql:
                appels.append(sql)
                return None
            return base.run_psql(database, sql, read_only)

        self.patch(cow, "run_psql", side_effect=run_psql)
        code, texte = self.main("--apply")
        self.assertEqual(2, code)
        self.assertTrue(appels)
        self.assertNotIn("✅", texte)


# ---------------------------------------------------------------------------
# check_stale_scss
# ---------------------------------------------------------------------------

URL_CUSTOM = "/website/static/src/scss/demo_vars.custom.web.assets_frontend.scss"
SCSS_MODULE = "$o-demo-couleur: red;\n$o-demo-taille: 2px;\n"
SCSS_CUSTOM = (
    "$o-demo-locale: 1;\n"
    "@mixin demo-boite($demo-param) { width: $demo-param; }\n"
    "a { color: $o-demo-couleur; margin: $o-demo-locale;"
    " padding: $o-demo-ancienne; border: $o-demo-hors-base; }\n"
)


class TestScssPlumbing(EnAnglais):
    def test_it_asks_only_when_both_ends_are_a_terminal(self):
        """Il faut stdin ET stdout sur un terminal pour poser une question."""
        for entree, sortie, attendu in (
            (True, True, True),
            (True, False, False),
            (False, True, False),
        ):
            with (
                self.subTest(stdin=entree, stdout=sortie),
                mock.patch.object(scss.sys, "stdin", mock.Mock(isatty=lambda: entree)),
                mock.patch.object(scss.sys, "stdout", mock.Mock(isatty=lambda: sortie)),
            ):
                self.assertIs(attendu, scss.can_ask())

    def test_psql_rows_are_split_on_the_unit_separator(self):
        """Chaque ligne non vide devient une liste de champs."""
        with mock.patch.object(
            scss.subprocess,
            "run",
            return_value=termine(stdout="1\x1fa\x1fb\n\n2\x1fc\x1fd\n"),
        ) as run:
            lignes = scss.run_psql("demo_scss", "SELECT 1")
        self.assertEqual([["1", "a", "b"], ["2", "c", "d"]], lignes)
        argv = run.call_args.args[0]
        env = run.call_args.kwargs["env"]
        self.assertEqual("\x1f", argv[argv.index("-tAF") + 1])
        self.assertIn("ON_ERROR_STOP=1", argv)
        self.assertIn("default_transaction_read_only=on", env["PGOPTIONS"])
        self.assertIn("statement_timeout", env["PGOPTIONS"])

    def test_a_psql_failure_raises_with_its_message(self):
        """Un échec lève RuntimeError portant stderr, ou un texte par défaut."""
        for stderr, attendu in (
            ("  FATAL: demo  \n", "FATAL: demo"),
            ("", "psql failed"),
        ):
            with (
                self.subTest(stderr=stderr),
                mock.patch.object(
                    scss.subprocess,
                    "run",
                    return_value=termine(returncode=1, stderr=stderr),
                ),
            ):
                with self.assertRaises(RuntimeError) as ctx:
                    scss.run_psql("demo_scss", "SELECT 1")
                self.assertEqual(attendu, str(ctx.exception))

    def test_the_filestore_defaults_to_the_odoo_data_dir(self):
        """Sans surcharge, le filestore est ~/.local/share/Odoo/filestore/<db>."""
        maison = self.tmpdir()
        with mock.patch.dict(os.environ, {"HOME": maison}):
            self.assertEqual(
                os.path.join(
                    maison, ".local", "share", "Odoo", "filestore", "demo_scss"
                ),
                scss.filestore_dir("demo_scss"),
            )
        self.assertEqual("/x", scss.filestore_dir("demo_scss", "/x"))

    def test_installed_modules_skips_blank_names(self):
        """Les modules installés forment un ensemble sans nom vide."""
        with mock.patch.object(
            scss, "run_psql", return_value=[["website"], [""], [], ["web"]]
        ) as run:
            self.assertEqual({"website", "web"}, scss.installed_modules("d"))
        self.assertIn("state = 'installed'", run.call_args.args[1])

    def test_the_running_version_comes_from_the_checkout(self):
        """.odoo-version donne le répertoire ; son absence donne None."""
        racine = self.tmpdir()
        self.chdir(racine)
        self.assertIsNone(scss.running_odoo_dir())
        with open(".odoo-version", "w", encoding="utf-8") as handle:
            handle.write("13.0\n")
        self.assertEqual("odoo13.0", scss.running_odoo_dir())

    def test_the_reset_runs_in_an_odoo_shell_and_commits(self):
        """apply_reset passe un reset_asset par copie puis un commit."""
        lot = [
            {"base_url": "/a/b.scss", "bundle": "web.assets_frontend"},
            {"base_url": "/c/d.scss", "bundle": "web.assets_common"},
        ]
        with mock.patch.object(
            scss.subprocess,
            "run",
            return_value=termine(returncode=3, stdout="sortie ", stderr="err"),
        ) as run:
            code, texte = scss.apply_reset(lot, "demo_scss", "demo.conf")
        self.assertEqual((3, "sortie err"), (code, texte))
        self.assertEqual(
            ["./odoo_bin.sh", "shell", "-c", "demo.conf", "-d", "demo_scss"],
            run.call_args.args[0],
        )
        script = run.call_args.kwargs["input"]
        self.assertIn("reset_asset('/a/b.scss', 'web.assets_frontend')", script)
        self.assertIn("reset_asset('/c/d.scss', 'web.assets_common')", script)
        self.assertTrue(script.rstrip().endswith("env.cr.commit()"))


class TestScssReading(EnAnglais):
    def setUp(self):
        super().setUp()
        self.filestore = self.tmpdir()
        os.makedirs(os.path.join(self.filestore, "ab"))
        with open(
            os.path.join(self.filestore, "ab", "demo1"), "w", encoding="utf-8"
        ) as handle:
            handle.write("a { b: $x; }")

    def test_custom_scss_reads_the_filestore_or_the_database(self):
        """Le contenu vient du filestore, sinon de db_datas ; le reste est écarté."""
        lignes = [
            ["1", "/a.custom.b.scss", "ab/demo1", ""],
            ["2", "/c.custom.b.scss", "", "c { d: $y; }"],
            ["3", "/e.custom.b.scss", "ab/absent", ""],
            ["4", "/f.custom.b.scss", "", ""],
            ["5", "/trop-court"],
        ]
        with mock.patch.object(scss, "run_psql", return_value=lignes) as run:
            lot = scss.custom_scss("demo_scss", self.filestore)
        self.assertEqual(
            [
                (1, "/a.custom.b.scss", "a { b: $x; }"),
                (2, "/c.custom.b.scss", "c { d: $y; }"),
            ],
            lot,
        )
        sql = run.call_args.args[1]
        self.assertIn("LIKE '%.custom.%'", sql)
        self.assertIn("NOT LIKE '%.css'", sql)

    @unittest.expectedFailure
    def test_a_multiline_scss_stored_in_the_database_is_read_whole(self):
        """Un SCSS de plusieurs lignes stocké en db_datas est lu en entier.

        Défaut : `encode(db_datas, 'escape')` laisse les sauts de ligne
        tels quels, et `run_psql` découpe la sortie par lignes. Seule la
        première ligne du fichier reste ; une variable périmée plus bas
        échappe à l'analyse.
        """
        sortie = (
            "7\x1f/a/b.custom.web.assets_frontend.scss\x1f\x1f"
            "// en-tete\na { color: $o-demo-ancienne; }\n"
        )
        with mock.patch.object(
            scss.subprocess, "run", return_value=termine(stdout=sortie)
        ):
            lot = scss.custom_scss("demo_scss", self.filestore)
        self.assertIn("$o-demo-ancienne", lot[0][2])


class TestScssSources(EnAnglais):
    def setUp(self):
        super().setUp()
        self.version = os.path.join(self.tmpdir(), "odoo13.0")
        for module, contenu in (
            ("website", SCSS_MODULE),
            ("demo_absent", "$o-demo-hors-base: 1;\n"),
        ):
            dossier = os.path.join(
                self.version, "addons", module, "static", "src", "scss"
            )
            os.makedirs(dossier)
            with open(
                os.path.join(dossier, "demo_vars.scss"), "w", encoding="utf-8"
            ) as handle:
                handle.write(contenu)

    def test_only_installed_modules_define_variables(self):
        """Un module absent de la base ne compte pas comme définissant."""
        self.assertEqual(
            {"o-demo-couleur", "o-demo-taille"},
            scss.defined_in_sources(self.version, {"website"}),
        )
        self.assertEqual(set(), scss.defined_in_sources(self.version, {"autre"}))

    def test_the_module_file_is_found_from_the_url(self):
        """Le premier segment d'URL est le module, le reste son chemin."""
        chemin = scss.module_file(
            "/website/static/src/scss/demo_vars.scss", self.version
        )
        self.assertEqual(
            os.path.join(
                self.version,
                "addons",
                "website",
                "static",
                "src",
                "scss",
                "demo_vars.scss",
            ),
            chemin,
        )
        self.assertIsNone(scss.module_file("/seul.scss", self.version))
        self.assertIsNone(scss.module_file("/website/static/absent.scss", self.version))

    def fausse_base(self, filestore):
        with open(os.path.join(filestore, "custom1"), "w", encoding="utf-8") as handle:
            handle.write(SCSS_CUSTOM)

        def run_psql(database, sql):
            if "ir_module_module" in sql:
                return [["website"], ["web"]]
            return [
                ["41", URL_CUSTOM, "custom1", ""],
                [
                    "42",
                    "/web/x.custom.web.assets_common.scss",
                    "",
                    "a { b: $o-demo-taille; }",
                ],
            ]

        return run_psql

    def test_analyse_names_only_what_the_target_no_longer_defines(self):
        """Usage local, paramètre de mixin et variable cible ne sont pas manquants."""
        filestore = self.tmpdir()
        self.patch(scss, "run_psql", side_effect=self.fausse_base(filestore))
        lot = scss.analyse("demo_scss", self.version, filestore)
        self.assertEqual([41], [f["id"] for f in lot])
        trouve = lot[0]
        self.assertEqual(["o-demo-ancienne", "o-demo-hors-base"], trouve["missing"])
        self.assertEqual("/website/static/src/scss/demo_vars.scss", trouve["base_url"])
        self.assertEqual("web.assets_frontend", trouve["bundle"])
        self.assertEqual(SCSS_MODULE, trouve["module_content"])
        self.assertEqual(SCSS_CUSTOM, trouve["custom"])
        self.assertEqual("demo_scss", trouve["database"])

    def test_analyse_without_module_file_keeps_an_empty_content(self):
        """Sans fichier module dans la cible, le chemin est None et le contenu vide."""
        filestore = self.tmpdir()
        self.patch(scss, "run_psql", side_effect=self.fausse_base(filestore))
        autre = os.path.join(self.tmpdir(), "odoo14.0")
        os.makedirs(autre)
        trouve = scss.analyse("demo_scss", autre, filestore)
        self.assertEqual(2, len(trouve))
        self.assertIsNone(trouve[0]["module_path"])
        self.assertEqual("", trouve[0]["module_content"])


def constat(**kw):
    valeurs = {
        "id": 41,
        "url": URL_CUSTOM,
        "missing": ["o-demo-ancienne"],
        "custom": "a { b: 2; }",
        "base_url": "/website/static/src/scss/demo_vars.scss",
        "bundle": "web.assets_frontend",
        "module_path": "odoo13.0/website/demo_vars.scss",
        "module_content": "a { b: 1; }",
        "version_dir": "odoo13.0",
        "database": "demo_scss",
    }
    valeurs.update(kw)
    return valeurs


class TestScssFullScreen(EnAnglais):
    def prompt(self, reponses, run_tui=None):
        self.patch(scss, "running_odoo_dir", return_value="odoo13.0")
        self.patch(scss, "reset_supported", return_value=True)
        suite = iter(reponses)
        module = None
        if run_tui is not None:
            module = types.ModuleType("check_stale_scss_tui")
            module.run_tui = run_tui
        sortie = io.StringIO()
        with (
            mock.patch.dict(sys.modules, {"check_stale_scss_tui": module}),
            contextlib.redirect_stdout(sortie),
        ):
            ecrit = scss.prompt([constat()], "demo_scss", ask=lambda p: next(suite))
        return ecrit, sortie.getvalue()

    def test_w_without_the_tui_says_so_and_asks_again(self):
        """« w » sans module plein écran l'annonce puis repose la question."""
        ecrit, texte = self.prompt(["w", "n"])
        self.assertFalse(ecrit)
        self.assertIn(scss.t("Full screen view unavailable."), texte)

    def test_w_falls_back_to_the_diff_when_the_tui_cannot_run(self):
        """Plein écran impossible : l'écart s'imprime à la place."""
        vus = []
        ecrit, texte = self.prompt(
            ["w", "n"], run_tui=lambda lot: vus.append(lot) or False
        )
        self.assertFalse(ecrit)
        self.assertEqual(1, len(vus))
        self.assertIn("+1/-1", texte)

    def test_w_shows_nothing_more_when_the_tui_ran(self):
        """Plein écran réussi : rien n'est réimprimé."""
        ecrit, texte = self.prompt(["w", ""], run_tui=lambda lot: True)
        self.assertFalse(ecrit)
        self.assertNotIn("+1/-1", texte)


class TestScssMain(EnAnglais):
    def setUp(self):
        super().setUp()
        self.version = os.path.join(self.tmpdir(), "odoo13.0")
        os.makedirs(self.version)
        self.chdir(self.tmpdir())
        self.analyse = self.patch(scss, "analyse", return_value=[constat()])
        self.can_ask = self.patch(scss, "can_ask", return_value=False)
        self.prompt = self.patch(scss, "prompt", return_value=False)
        self.journal = []
        self.apply_reset = self.patch(
            scss,
            "apply_reset",
            side_effect=lambda lot, db, cfg: (
                self.journal.append(("reset", db, cfg)) or (0, " fait ")
            ),
        )

    def main(self, *argv):
        sortie = io.StringIO()
        with contextlib.redirect_stdout(sortie):
            code = scss.main(["-d", "demo_scss", "-t", self.version, *argv])
        return code, sortie.getvalue()

    def sauvegardes(self):
        dossier = os.path.join(
            "private", "odoo", "migration", "demo_scss", "scss_backup"
        )
        if not os.path.isdir(dossier):
            return []
        return sorted(os.listdir(dossier))

    def test_a_missing_target_directory_exits_2(self):
        """Répertoire cible absent : code 2, sans interroger la base."""
        sortie = io.StringIO()
        with contextlib.redirect_stdout(sortie):
            code = scss.main(["-d", "demo_scss", "-t", "/nonexistent/odoo13.0"])
        self.assertEqual(2, code)
        self.analyse.assert_not_called()

    def test_a_database_error_exits_2(self):
        """RuntimeError de psql : code 2 et son message."""
        self.analyse.side_effect = RuntimeError("demo: connexion refusée")
        code, texte = self.main()
        self.assertEqual(2, code)
        self.assertIn("demo: connexion refusée", texte)

    def test_the_filestore_option_reaches_the_analysis(self):
        """--filestore est transmis à analyse avec la base et la cible."""
        self.main("--filestore", "/demo/filestore", "--report-only")
        self.analyse.assert_called_once_with(
            "demo_scss", self.version, "/demo/filestore"
        )

    def test_nothing_at_risk_exits_0(self):
        """Aucun constat : code 0, sans question."""
        self.analyse.return_value = []
        self.can_ask.return_value = True
        code, _texte = self.main()
        self.assertEqual(0, code)
        self.prompt.assert_not_called()

    def test_report_only_never_asks(self):
        """--report-only rend 1 sans question, même devant un terminal."""
        self.can_ask.return_value = True
        code, texte = self.main("--report-only")
        self.assertEqual(1, code)
        self.prompt.assert_not_called()
        self.assertIn("id=41", texte)

    def test_no_terminal_means_no_question(self):
        """Hors terminal, aucune invite : code 1."""
        code, _texte = self.main()
        self.assertEqual(1, code)
        self.prompt.assert_not_called()

    def test_a_terminal_hands_over_to_the_prompt(self):
        """Devant un terminal, l'invite décide : écrit → 0, sinon → 1."""
        self.can_ask.return_value = True
        for ecrit, attendu in ((True, 0), (False, 1)):
            with self.subTest(ecrit=ecrit):
                self.prompt.return_value = ecrit
                code, _texte = self.main("-c", "demo.conf")
                self.assertEqual(attendu, code)
                self.prompt.assert_called_with([constat()], "demo_scss", "demo.conf")

    def test_diff_prints_what_the_copy_changed_without_asking(self):
        """--diff imprime l'écart, ne pose aucune question, rend 1."""
        self.can_ask.return_value = True
        code, texte = self.main("--diff")
        self.assertEqual(1, code)
        self.assertIn("+1/-1", texte)
        self.prompt.assert_not_called()

    def test_tui_falls_back_to_the_diff(self):
        """--tui qui ne peut s'ouvrir imprime l'écart à la place."""
        module = types.ModuleType("check_stale_scss_tui")
        module.run_tui = mock.Mock(return_value=False)
        with mock.patch.dict(sys.modules, {"check_stale_scss_tui": module}):
            code, texte = self.main("--tui")
        self.assertEqual(1, code)
        module.run_tui.assert_called_once_with([constat()])
        self.assertIn("+1/-1", texte)

    def test_apply_is_refused_where_reset_asset_does_not_exist(self):
        """--apply sous une version sans reset_asset : code 2, rien d'écrit."""
        self.patch(scss, "running_odoo_dir", return_value="odoo12.0")
        self.patch(scss, "reset_supported", return_value=False)
        code, texte = self.main("--apply")
        self.assertEqual(2, code)
        self.assertIn("KeyError", texte)
        self.apply_reset.assert_not_called()
        self.assertEqual([], self.sauvegardes())

    def test_apply_saves_then_resets_then_exits_0(self):
        """--apply sauvegarde la copie AVANT le reset et rend 0."""
        self.patch(scss, "running_odoo_dir", return_value="odoo13.0")
        self.patch(scss, "reset_supported", return_value=True)

        def reset(lot, db, cfg):
            self.journal.append(("sauvegardes", self.sauvegardes()))
            return 0, "fait"

        self.apply_reset.side_effect = reset
        code, texte = self.main("--apply", "-c", "demo.conf")
        self.assertEqual(0, code, texte)
        nom = "41_" + URL_CUSTOM.strip("/").replace("/", "_")
        self.assertEqual([("sauvegardes", [nom])], self.journal)
        self.apply_reset.assert_called_once_with([constat()], "demo_scss", "demo.conf")
        self.assertIn(scss.t("Reset done."), texte)

    def test_a_failed_reset_exits_2(self):
        """Reset en échec : code 2 et « rien n'a changé »."""
        self.patch(scss, "running_odoo_dir", return_value="odoo13.0")
        self.patch(scss, "reset_supported", return_value=True)
        self.apply_reset.side_effect = lambda lot, db, cfg: (1, "KeyError")
        code, texte = self.main("--apply")
        self.assertEqual(2, code)
        self.assertIn(scss.t("Reset failed, nothing was changed."), texte)


# ---------------------------------------------------------------------------
# fix_duplicate_index
# ---------------------------------------------------------------------------


def paire(table, a, b, a_ctr=False, b_ctr=False, a_size=2048, b_size=4096):
    return {
        "table": table,
        "a": a,
        "a_size": a_size,
        "a_ctr": a_ctr,
        "b": b,
        "b_size": b_size,
        "b_ctr": b_ctr,
    }


class FausseBaseIndex:
    """pg_index réduit à ses paires ; un DROP retire la paire concernée."""

    def __init__(self, paires):
        self.paires = list(paires)
        self.ecritures = []
        self.lectures = 0
        self.echec_ecriture = False
        self.muette_apres_ecriture = False
        self.refuse_drop = False

    def run_psql(self, database, sql, read_only=True):
        if sql.startswith("DROP"):
            assert not read_only, "un DROP doit lever la lecture seule"
            if self.echec_ecriture:
                return None
            self.ecritures.append(sql)
            if not self.refuse_drop:
                noms = set(re.findall(r'DROP INDEX IF EXISTS "([^"]+)";', sql))
                self.paires = [
                    p for p in self.paires if p["a"] not in noms and p["b"] not in noms
                ]
            return "DROP INDEX\n"
        assert read_only
        assert sql is idx.DETECTION
        if self.muette_apres_ecriture and self.ecritures:
            return None
        self.lectures += 1
        return json.dumps(self.paires)


class TestIndexRunPsql(unittest.TestCase):
    def test_read_only_is_imposed_by_the_server(self):
        """Lecture : PGOPTIONS en lecture seule ; écriture : sans ; échec : None."""
        with (
            mock.patch.dict(os.environ),
            mock.patch.object(
                idx.subprocess, "run", return_value=termine(stdout="[]")
            ) as run,
        ):
            os.environ.pop("PGOPTIONS", None)
            self.assertEqual("[]", idx.run_psql("demo_idx", "SELECT 1"))
            lecture = run.call_args.kwargs["env"]
            idx.run_psql("demo_idx", "DROP", read_only=False)
            ecriture = run.call_args.kwargs["env"]
        self.assertIn("default_transaction_read_only=on", lecture["PGOPTIONS"])
        self.assertEqual("", lecture["PSQLRC"])
        self.assertNotIn("PGOPTIONS", ecriture)
        with mock.patch.object(
            idx.subprocess, "run", return_value=termine(returncode=1)
        ):
            self.assertIsNone(idx.run_psql("demo_idx", "SELECT 1"))


class TestIndexFind(unittest.TestCase):
    def test_find_classifies_and_measures_the_dropped_one(self):
        """Le poids annoncé est celui de l'index supprimé, pas du gardé."""
        paires = [
            paire("demo_b", "demo_b_x_index", "demo_b__x_index"),
            paire("demo_a", "demo_a__y_index", "demo_a_y_index"),
            paire("demo_a", "demo_a_k", "demo_a_uniq", b_ctr=True),
            paire("demo_c", "demo_c_z", "demo_c_w", a_size=None),
        ]
        with mock.patch.object(idx, "run_psql", return_value=json.dumps(paires)):
            lot = idx.find("demo_idx")
        resume = [(v, tbl, g, s, o) for v, tbl, g, s, o, _p in lot]
        self.assertEqual(
            [
                ("ambiguous", "demo_c", None, None, 0),
                ("constraint", "demo_a", None, None, 2048),
                ("safe", "demo_a", "demo_a__y_index", "demo_a_y_index", 4096),
                ("safe", "demo_b", "demo_b__x_index", "demo_b_x_index", 2048),
            ],
            resume,
        )
        self.assertEqual(paires[0], lot[3][5])

    def test_a_silent_or_garbled_answer_is_none(self):
        """Base muette ou JSON illisible : None ; sortie vide : liste vide."""
        for sortie, attendu in ((None, None), ("{oups", None), ("\n", [])):
            with (
                self.subTest(sortie=sortie),
                mock.patch.object(idx, "run_psql", return_value=sortie),
            ):
                self.assertEqual(attendu, idx.find("demo_idx"))


class TestIndexRender(EnAnglais):
    def test_a_long_list_is_cut_at_twenty(self):
        """Au-delà de vingt paires sûres, le reste est compté, pas listé."""
        lot = [
            (
                "safe",
                "demo_t",
                f"demo_t__c{i}_index",
                f"demo_t_c{i}_index",
                1024,
                {},
            )
            for i in range(25)
        ]
        texte = "\n".join(idx.render(lot))
        self.assertIn("demo_t_c19_index", texte)
        self.assertNotIn("demo_t_c20_index", texte)
        self.assertIn(f"… 5 {idx.t('more')}", texte)
        self.assertIn("(25 kB)", texte)

    def test_unsafe_pairs_are_listed_up_to_six(self):
        """Les paires ambiguës sont listées par six au plus, sous leur verdict."""
        lot = [
            (
                "ambiguous",
                "demo_t",
                None,
                None,
                0,
                {"a": f"demo_a{i}", "b": f"demo_b{i}"},
            )
            for i in range(8)
        ]
        texte = "\n".join(idx.render(lot))
        self.assertIn(
            f"⚠ 8 {idx.t('neither name follows the convention — your call')}",
            texte,
        )
        self.assertIn("demo_a5", texte)
        self.assertNotIn("demo_a6", texte)

    def test_after_applying_the_flag_is_not_offered_again(self):
        """Après --apply, le rapport ne propose plus --apply."""
        lot = [("safe", "demo_t", "demo_t__c_index", "demo_t_c_index", 0, {})]
        self.assertNotIn("--apply", "\n".join(idx.render(lot, applique=True)))


class TestIndexMain(EnAnglais):
    def base(self, paires):
        base = FausseBaseIndex(paires)
        self.patch(idx, "run_psql", side_effect=base.run_psql)
        return base

    def main(self, *argv):
        sortie = io.StringIO()
        with contextlib.redirect_stdout(sortie):
            code = idx.main(["-d", "demo_idx", *argv])
        return code, sortie.getvalue()

    def lot(self):
        return [
            paire("demo_t", "demo_t_a_index", "demo_t__a_index"),
            paire("demo_t", "demo_t_k", "demo_t_uniq", a_ctr=True),
        ]

    def test_an_unreachable_database_exits_2(self):
        """Base muette : code 2."""
        self.patch(idx, "run_psql", return_value=None)
        code, texte = self.main()
        self.assertEqual(2, code)
        self.assertIn(idx.t("Cannot read the database: "), texte)

    def test_a_clean_database_exits_0(self):
        """Aucune paire : code 0."""
        self.base([])
        code, texte = self.main()
        self.assertEqual(0, code)
        self.assertIn("✅", texte)

    def test_the_report_alone_drops_nothing(self):
        """Sans --apply : code 1 et aucune écriture."""
        base = self.base(self.lot())
        code, texte = self.main()
        self.assertEqual(1, code)
        self.assertEqual([], base.ecritures)
        self.assertIn("demo_t_a_index", texte)

    def test_json_lists_every_pair_with_its_verdict(self):
        """--json : une entrée par paire, clés stables, aucune écriture."""
        base = self.base(self.lot())
        code, texte = self.main("--json")
        self.assertEqual(1, code)
        self.assertEqual(
            [
                {
                    "bytes": 2048,
                    "drop": None,
                    "keep": None,
                    "table": "demo_t",
                    "verdict": "constraint",
                },
                {
                    "bytes": 2048,
                    "drop": "demo_t_a_index",
                    "keep": "demo_t__a_index",
                    "table": "demo_t",
                    "verdict": "safe",
                },
            ],
            json.loads(texte),
        )
        self.assertEqual([], base.ecritures)

    def test_json_of_a_clean_database_exits_0(self):
        """--json sans paire : liste vide et code 0."""
        self.base([])
        code, texte = self.main("--json")
        self.assertEqual((0, []), (code, json.loads(texte)))

    def test_apply_drops_the_safe_ones_and_rereads(self):
        """--apply supprime le sûr, épargne la contrainte, relit, rend 0."""
        base = self.base(self.lot())
        code, texte = self.main("--apply")
        self.assertEqual(0, code, texte)
        self.assertEqual(['DROP INDEX IF EXISTS "demo_t_a_index";'], base.ecritures)
        self.assertEqual(2, base.lectures)
        self.assertEqual(["demo_t_k"], [p["a"] for p in base.paires])
        self.assertIn(idx.t("Duplicate indexes dropped."), texte)

    def test_nothing_safe_issues_no_write(self):
        """Que des paires intouchables : --apply n'écrit rien."""
        base = self.base(self.lot()[1:])
        code, _texte = self.main("--apply")
        self.assertEqual(0, code)
        self.assertEqual([], base.ecritures)

    def test_a_refused_drop_exits_2(self):
        """DROP refusé : code 2 et message d'échec."""
        base = self.base(self.lot())
        base.echec_ecriture = True
        code, texte = self.main("--apply")
        self.assertEqual(2, code)
        self.assertIn(idx.t("The correction failed."), texte)

    def test_a_duplicate_still_there_after_rereading_exits_1(self):
        """Un verrou a gardé l'index : la relecture le voit, code 1."""
        base = self.base(self.lot())
        base.refuse_drop = True
        code, texte = self.main("--apply")
        self.assertEqual(1, code)
        self.assertIn(idx.t("Some duplicates are still there."), texte)
        self.assertNotIn(idx.t("Duplicate indexes dropped."), texte)

    def test_a_silent_reread_exits_2(self):
        """Relecture muette après le DROP : code 2, pas de victoire."""
        base = self.base(self.lot())
        base.muette_apres_ecriture = True
        code, texte = self.main("--apply")
        self.assertEqual(2, code)
        self.assertNotIn(idx.t("Duplicate indexes dropped."), texte)


if __name__ == "__main__":
    unittest.main()
