#!/usr/bin/env python3
# © 2021-2026 TechnoLibre (http://www.technolibre.ca)
# License AGPL-3.0 or later (http://www.gnu.org/licenses/agpl)

"""Les sources de renommage que le fork et le registre laissent déduire.

L'analyse du fork apparie un champ DEL et un champ NEW aux noms
apparentés ; un script qui recopie une colonne mise de côté nomme le
champ qui la reçoit ; le registre de la cible révèle un `X_date` devenu
`X_datetime`. Aucune ne propose une paire de noms sans rapport, ni une
paire que deux candidats se disputent.
"""

import tempfile
import unittest
from pathlib import Path
from unittest import mock

from script.odoo.migration import view_field_renames as vfr

ANALYSIS = """---Fields in module 'x_show'---
x_show / x.show.seat / a_date (date) : DEL
x_show / x.show.seat / a_datetime (datetime) : NEW
x_show / x.show.seat / price (float) : DEL
x_show / x.show.seat / price_total (float) : NEW
x_show / x.show.seat / flag (boolean) : DEL
x_show / x.show.seat / seat_flag (boolean) : NEW
x_show / x.show.seat / status (selection) : DEL
x_show / x.show.seat / board_status (selection) : NEW
x_show / x.show.seat / colour (char) : DEL
x_show / x.show.seat / shade (char) : NEW
x_show / x.show.seat / owner_id (many2one) : DEL relation: x.person
x_show / x.show.seat / owner_ids (many2many) : NEW relation: x.person
x_show / x.show.seat / note (text) : DEL
x_show / x.show.seat / note_short (text) : NEW
x_show / x.show.seat / note_long (text) : NEW
x_show / x.show.seat / old_ref (char) : DEL
x_show / x.show.seat / new_ref (char) : NEW
x_show / x.show.seat / b_date (date) : DEL
x_show / x.show.seat / b_datetime (datetime) : NEW
x_show / x.show.seat / mode (boolean) : DEL
x_show / x.show.seat / pick_mode (selection) : NEW
"""

SCRIPT = """from openupgradelib import openupgrade

_column_renames = {"x_show_seat": [("b_date", None), ("mode", None)]}


def fill(env, old, new):
    pass


def migrate(env, version):
    fill(env, openupgrade.get_legacy_name("b_date"), "b_datetime")
    fill(env, openupgrade.get_legacy_name("old_ref"), "new_ref")
    openupgrade.map_values(
        env.cr,
        openupgrade.get_legacy_name("mode"),
        "pick_mode",
        [(True, "auto")],
        table="x_show_seat",
    )
    fill(env, openupgrade.get_legacy_name("same"), "same")
"""


def fork(racine, version=15):
    """Un dossier de module du fork, avec son analyse et son script."""
    dossier = (
        Path(racine)
        / f"odoo{version}.0/OCA_OpenUpgrade/openupgrade_scripts/scripts"
        / f"x_show/{version}.0.1.0"
    )
    dossier.mkdir(parents=True)
    (dossier / "upgrade_analysis.txt").write_text(ANALYSIS, encoding="utf-8")
    (dossier / "upgrade_analysis_work.txt").write_text(
        ANALYSIS, encoding="utf-8"
    )
    (dossier / "post-migration.py").write_text(SCRIPT, encoding="utf-8")
    return dossier


def triples(lst):
    return {(r["model"], r["old"], r["new"]) for r in lst}


class TestAnalysisPairs(unittest.TestCase):
    def setUp(self):
        self.paires = set(vfr.pair_analysis(vfr.analysis_fields(ANALYSIS)))

    def test_related_names_of_compatible_types_pair(self):
        for attendu in (
            ("x.show.seat", "a_date", "a_datetime"),
            ("x.show.seat", "price", "price_total"),
            ("x.show.seat", "flag", "seat_flag"),
        ):
            self.assertIn(attendu, self.paires)

    def test_a_prefix_foreign_to_the_model_does_not_pair(self):
        self.assertNotIn(
            ("x.show.seat", "status", "board_status"), self.paires
        )

    def test_unrelated_names_never_pair_even_alone_of_their_type(self):
        self.assertNotIn(("x.show.seat", "colour", "shade"), self.paires)
        self.assertNotIn(("x.show.seat", "old_ref", "new_ref"), self.paires)

    def test_a_type_change_does_not_pair(self):
        self.assertNotIn(
            ("x.show.seat", "owner_id", "owner_ids"), self.paires
        )

    def test_two_candidates_for_one_field_give_nothing(self):
        self.assertFalse(
            {p for p in self.paires if p[1] == "note"}, self.paires
        )

    def test_a_field_both_del_and_new_is_neither(self):
        texte = (
            "a / x.thing / a_date (date) : DEL\n"
            "b / x.thing / a_date (date) : NEW\n"
            "b / x.thing / a_datetime (datetime) : NEW\n"
        )
        self.assertEqual(vfr.pair_analysis(vfr.analysis_fields(texte)), [])


class TestLegacyCopies(unittest.TestCase):
    def test_the_copy_call_names_the_new_field(self):
        self.assertIn(
            ("b_date", ["b_datetime"]), vfr.legacy_pairs_in_source(SCRIPT)
        )
        self.assertEqual(vfr.legacy_pairs_in_source("def ("), [])

    def test_the_analysis_confirms_model_and_type(self):
        with tempfile.TemporaryDirectory() as racine:
            dossier = fork(racine)
            champs = vfr.analysis_fields(vfr.analysis_text(str(dossier)))
            paires = vfr.legacy_renames(str(dossier), champs)
        # old_ref → new_ref : noms sans rapport, mais l'appel les lie et
        # l'analyse les note DEL / NEW du même type.
        self.assertEqual(
            sorted(paires),
            [
                ("x.show.seat", "b_date", "b_datetime"),
                ("x.show.seat", "old_ref", "new_ref"),
            ],
        )

    def test_the_copy_outranks_the_analysis_pair(self):
        with tempfile.TemporaryDirectory() as racine:
            fork(racine)
            lst = vfr.analysis_renames(15, racine)
        sources = {(r["model"], r["old"]): r["source"] for r in lst}
        self.assertEqual(
            sources[("x.show.seat", "b_date")], "openupgrade_legacy"
        )
        self.assertEqual(
            sources[("x.show.seat", "a_date")], "openupgrade_analysis"
        )
        self.assertNotIn(("x.show.seat", "mode"), sources)

    def test_the_layout_up_to_13_is_read_too(self):
        with tempfile.TemporaryDirectory() as racine:
            dossier = (
                Path(racine)
                / "odoo13.0/OCA_OpenUpgrade/addons/x_show/migrations"
                / "13.0.1.0"
            )
            dossier.mkdir(parents=True)
            (dossier / "openupgrade_analysis.txt").write_text(
                ANALYSIS, encoding="utf-8"
            )
            lst = vfr.analysis_renames(13, racine)
        self.assertIn(("x.show.seat", "a_date", "a_datetime"), triples(lst))


REGISTRY = {
    "x.show": ["name", "c_datetime", "d_datetime"],
    "x.show.seat": ["name", "c_datetime"],
    "x.other": ["name", "d_date"],
}


class TestSuffix(unittest.TestCase):
    def test_a_date_become_datetime_is_proposed(self):
        lst = vfr.suffix_renames(REGISTRY)
        self.assertEqual(
            triples(lst),
            {
                ("x.show", "c_date", "c_datetime"),
                ("x.show.seat", "c_date", "c_datetime"),
            },
        )
        self.assertEqual({r["source"] for r in lst}, {"registry_suffix"})

    def test_an_old_name_another_model_keeps_is_not_proposed(self):
        self.assertNotIn(
            ("x.show", "d_date", "d_datetime"),
            triples(vfr.suffix_renames(REGISTRY)),
        )

    def test_only_names_the_views_mention_and_others_win(self):
        lst = vfr.suffix_renames(
            REGISTRY,
            known={("x.show.seat", "c_date")},
            mentioned="<t t-esc='show.c_date'/>",
        )
        self.assertEqual(triples(lst), {("x.show", "c_date", "c_datetime")})
        self.assertEqual(vfr.suffix_renames(REGISTRY, mentioned="x"), [])

    def test_the_new_name_alone_does_not_mention_the_old(self):
        self.assertEqual(
            vfr.suffix_renames(
                REGISTRY, mentioned="<t t-esc='show.c_datetime'/>"
            ),
            [],
        )

    def test_a_view_is_rewritten_from_the_registry_alone(self):
        index = vfr.Index(vfr.suffix_renames(REGISTRY), REGISTRY)
        neuf, changes, unmapped = vfr.rewrite_arch(
            "<t><span t-field='show.c_date'/>"
            "<t t-foreach='seats' t-as='seat'>"
            "<t t-esc='seat.c_date'/></t></t>",
            index,
        )
        self.assertNotIn("c_date'", neuf)
        self.assertIn("t-field=\"show.c_datetime\"", neuf)
        self.assertIn(
            "(seat.c_datetime and seat.c_datetime.date())", neuf
        )
        self.assertEqual(unmapped, [])
        self.assertEqual(
            {c["source"] for c in changes}, {"registry_suffix"}
        )


class TestPrecedence(unittest.TestCase):
    def test_written_sources_then_registry_then_deduced(self):
        def r(modele, ancien, nouveau, source):
            return {
                "model": modele,
                "old": ancien,
                "new": nouveau,
                "source": source,
            }

        ecrit = [r("x.show", "c_date", "c_written", "openupgrade")]
        deduit = [
            r("x.show", "c_date", "c_deduced", "openupgrade_analysis"),
            r("x.show.seat", "c_date", "c_deduced", "openupgrade_analysis"),
        ]
        with mock.patch.object(
            vfr, "openupgrade_renames", return_value=ecrit
        ), mock.patch.object(
            vfr, "analysis_renames", return_value=deduit
        ):
            sans = vfr.all_renames(15)
            avec = vfr.all_renames(
                15,
                models={
                    "x.show": ["c_written", "c_deduced", "c_datetime"],
                    "x.show.seat": ["c_deduced", "c_datetime"],
                },
            )
        self.assertEqual(
            triples(sans),
            {
                ("x.show", "c_date", "c_written"),
                ("x.show.seat", "c_date", "c_deduced"),
            },
        )
        # Le suffixe ne vient qu'après : les deux (modèle, champ) sont
        # déjà nommés par un renommage que le registre confirme.
        self.assertEqual(triples(avec), triples(sans))

    def test_the_image_mixin_of_13_outranks_the_analysis(self):
        modeles = {
            "x.pic": [
                "name",
                "image_1920",
                "image_1024",
                "image_512",
                "image_128",
            ],
        }
        deduit = [
            {
                "model": "x.pic",
                "old": "image",
                "new": "image_128",
                "source": "openupgrade_analysis",
            }
        ]
        with mock.patch.object(
            vfr, "openupgrade_renames", return_value=[]
        ), mock.patch.object(
            vfr, "analysis_renames", return_value=deduit
        ):
            lst = vfr.all_renames(13, models=modeles)
        self.assertIn(("x.pic", "image", "image_1920"), triples(lst))
        self.assertNotIn(("x.pic", "image", "image_128"), triples(lst))

    def test_a_rename_the_registry_refuses_yields_to_the_next(self):
        modeles = {"x.pic": ["name", "image_128"]}
        ecrit = [
            {
                "model": "x.pic",
                "old": "image",
                "new": "image_1920",
                "source": "curated",
            }
        ]
        deduit = [
            {
                "model": "x.pic",
                "old": "image",
                "new": "image_128",
                "source": "openupgrade_analysis",
            }
        ]
        with mock.patch.object(
            vfr, "openupgrade_renames", return_value=[]
        ), mock.patch.object(
            vfr, "curated_renames", return_value=ecrit
        ), mock.patch.object(
            vfr, "analysis_renames", return_value=deduit
        ):
            lst = vfr.all_renames(13, models=modeles)
        self.assertEqual(triples(lst), {("x.pic", "image", "image_128")})
        neuf, _c, unmapped = vfr.rewrite_arch(
            '<img t-att-src="image_data_uri(pic.image)"/>',
            vfr.Index(lst, modeles),
        )
        self.assertIn("pic.image_128", neuf)
        self.assertEqual(unmapped, [])

    def test_a_refused_rename_stays_when_nothing_replaces_it(self):
        r = {"model": "x.pic", "old": "a", "new": "b", "source": "curated"}
        lst = vfr.merge([r], accepts=lambda _r: False)
        self.assertEqual(lst, [r])


def vue(arch):
    return {
        "id": 1,
        "key": "x_show.page",
        "name": "page",
        "type": "qweb",
        "active": True,
        "arch": arch,
        "langs": {"en_US": arch},
    }


class TestScan(unittest.TestCase):
    def scan(self, vues, version="20"):
        lecture = mock.Mock(return_value=REGISTRY)
        with mock.patch.object(
            vfr.fcr, "arch_is_jsonb", return_value=False
        ), mock.patch.object(
            vfr, "customized_views", return_value=vues
        ), mock.patch.object(
            vfr, "fork_renames", return_value=([], [])
        ), mock.patch.object(vfr, "read_registry", lecture):
            return vfr.scan("x_base", version), lecture

    def test_a_view_naming_an_old_date_is_rewritten_from_the_registry(self):
        rapport, lecture = self.scan(
            [vue("<t><span t-field='show.c_date'/></t>")]
        )
        lecture.assert_called_once()
        self.assertEqual(rapport["error"], "")
        vues = vfr.to_rewrite(rapport)
        self.assertEqual(len(vues), 1)
        self.assertEqual(
            {c["source"] for c in vues[0]["changes"]}, {"registry_suffix"}
        )

    def test_nothing_to_find_skips_the_registry_shell(self):
        rapport, lecture = self.scan(
            [vue("<t><span t-field='show.c_datetime'/></t>")]
        )
        lecture.assert_not_called()
        self.assertEqual(rapport["error"], "")
        self.assertEqual(rapport["views"], [])


class TestDateBecomesDatetime(unittest.TestCase):
    """Une expression qui lisait un champ Date lit toujours une date."""

    def index(self):
        renommage = {
            "model": "x.show",
            "old": "a_date",
            "new": "a_datetime",
            "source": "registry_suffix",
        }
        return vfr.Index(
            [renommage], {"x.show": ["name", "a_datetime"]}
        )

    def rewrite(self, arch):
        neuf, _changes, _unmapped = vfr.rewrite_arch(arch, self.index())
        return neuf

    def test_a_comparison_keeps_reading_a_date(self):
        neuf = self.rewrite(
            '<t t-if="show.a_date and show.a_date &gt; today"/>'
        )
        self.assertIn(
            "(show.a_datetime and show.a_datetime.date()) and"
            " (show.a_datetime and show.a_datetime.date()) &gt; today",
            neuf,
        )

    def test_a_t_field_keeps_the_bare_path(self):
        neuf = self.rewrite('<span t-field="show.a_date"/>')
        self.assertIn('t-field="show.a_datetime"', neuf)
        self.assertNotIn(".date()", neuf)

    def test_a_method_call_after_it_applies_to_the_date(self):
        neuf = self.rewrite(
            "<t t-esc=\"show.a_date.strftime('%d')\"/>"
        )
        self.assertIn(
            "(show.a_datetime and show.a_datetime.date()).strftime", neuf
        )

    def test_the_wrapped_value_is_the_old_date(self):
        import datetime

        class Fiche:
            a_datetime = datetime.datetime(2001, 2, 3, 4, 5)

        expr = vfr.as_date("show.a_datetime")
        self.assertEqual(
            eval(expr, {"show": Fiche()}), datetime.date(2001, 2, 3)
        )
        Fiche.a_datetime = False
        self.assertIs(eval(expr, {"show": Fiche()}), False)


if __name__ == "__main__":
    unittest.main()
