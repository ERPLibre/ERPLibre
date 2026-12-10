#!/usr/bin/env python3
# © 2021-2026 TechnoLibre (http://www.technolibre.ca)
# License AGPL-3.0 or later (http://www.gnu.org/licenses/agpl)

"""Les outils des copies COW de site web, sans base ni Odoo.

Cinq scripts lisent la même colonne `ir_ui_view.arch_db` par psql :
`check_cow_views` prédit la copie qui cassera, `cow_drift` montre ce
qu'elle porte, `neutralize_cow_views` la met de côté, `reset_stale_cow_views`
la réaligne sur sa vue module, `snapshot_cow_views` en garde un relevé.

Chaque appel à psql est remplacé : soit par une sortie écrite à la main,
soit, pour les UPDATE de la neutralisation, par une table SQLite en
mémoire qui en exécute la sémantique. Les arborescences de sources Odoo
sont fabriquées dans un dossier temporaire.
"""

import contextlib
import hashlib
import io
import json
import os
import re
import shutil
import sqlite3
import subprocess
import sys
import tempfile
import types
import unittest
from unittest import mock

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
MIGRATION = os.path.join(REPO, "script", "odoo", "migration")
for _chemin in (REPO, MIGRATION):
    if _chemin not in sys.path:
        sys.path.append(_chemin)

import check_cow_views as check  # noqa: E402
import cow_drift as drift  # noqa: E402
import neutralize_cow_views as neutralize  # noqa: E402
import reset_stale_cow_views as reset  # noqa: E402
import snapshot_cow_views as snapshot  # noqa: E402
from script.todo import todo_i18n  # noqa: E402

BASE = "demo_cow"

# Une vue module de la cible : elle porte un ancrage que la copie a perdu.
ARCH_MODULE = (
    "<t t-name='website.layout'><html><head>"
    "<script id='web.layout.odooscript'/></head>"
    "<body><div id='wrapwrap'/></body></html></t>"
)
ARCH_COPIE = (
    "<t t-name='website.layout'><html><head><script/></head>"
    "<body><div id='wrapwrap'/></body></html></t>"
)
ARCH_ENFANT = (
    "<data><xpath expr=\"//script[@id='web.layout.odooscript']\""
    " position='after'><meta name='demo'/></xpath></data>"
)


def psql_termine(stdout="", returncode=0, stderr=""):
    """Un CompletedProcess tel que psql le rendrait."""
    return subprocess.CompletedProcess(
        args=["psql"], returncode=returncode, stdout=stdout, stderr=stderr
    )


class CowCase(unittest.TestCase):
    """Langue anglaise, sortie capturée, et aucun psql réel possible."""

    def setUp(self):
        self.addCleanup(setattr, todo_i18n, "_current_lang", todo_i18n._current_lang)
        todo_i18n._current_lang = "en"
        garde = mock.patch(
            "subprocess.run",
            side_effect=AssertionError("psql réel appelé"),
        )
        self.subprocess_run = garde.start()
        self.addCleanup(garde.stop)

    def dossier(self):
        """Un dossier temporaire, supprimé à la fin du test."""
        chemin = tempfile.mkdtemp(prefix="el_cow_views_")
        self.addCleanup(shutil.rmtree, chemin, True)
        return chemin

    def ecrire(self, racine, relatif, contenu):
        """Écrit `contenu` sous `racine/relatif` et rend le chemin."""
        chemin = os.path.join(racine, relatif)
        os.makedirs(os.path.dirname(chemin), exist_ok=True)
        with open(chemin, "w", encoding="utf-8") as handle:
            handle.write(contenu)
        return chemin

    def lancer(self, fonction, *args, argv=None):
        """(valeur rendue, texte imprimé) ; `argv` remplace sys.argv."""
        sortie = io.StringIO()
        pile = contextlib.ExitStack()
        if argv is not None:
            pile.enter_context(mock.patch.object(sys, "argv", ["outil"] + list(argv)))
        with pile, contextlib.redirect_stdout(sortie):
            valeur = fonction(*args)
        return valeur, sortie.getvalue()


class TestLesEnveloppesPsql(CowCase):
    """Chaque outil lève une erreur lisible quand psql échoue."""

    MODULES = (check, drift, neutralize, reset, snapshot)

    def appeler(self, module, sql):
        if module is check:
            return check.run_sql(BASE, sql)
        return module.run_psql(BASE, sql)

    def test_un_echec_de_psql_leve_runtime_error_avec_stderr(self):
        """Un code de retour non nul devient une RuntimeError qui nomme la
        base et cite le stderr de psql."""
        self.subprocess_run.side_effect = None
        self.subprocess_run.return_value = psql_termine(
            returncode=2, stderr="FATAL: role does not exist\n"
        )
        for module in self.MODULES:
            with self.subTest(module=module.__name__):
                with self.assertRaises(RuntimeError) as ctx:
                    self.appeler(module, "SELECT 1")
                self.assertIn(BASE, str(ctx.exception))
                self.assertIn("does not exist", str(ctx.exception))

    def test_un_succes_rend_la_sortie_et_vise_la_base(self):
        """Un succès rend le stdout, et la commande porte `-d <base>`."""
        self.subprocess_run.side_effect = None
        self.subprocess_run.return_value = psql_termine(stdout="42\n")
        for module in self.MODULES:
            with self.subTest(module=module.__name__):
                self.assertEqual("42", self.appeler(module, "SELECT 1").strip())
                commande = self.subprocess_run.call_args[0][0]
                self.assertEqual(commande[0], "psql")
                self.assertEqual(commande[commande.index("-d") + 1], BASE)

    def test_neutralize_et_drift_ne_demandent_pas_de_mot_de_passe(self):
        """neutralize et cow_drift passent `-w` : psql échoue au lieu
        d'attendre un mot de passe qu'aucun pilote ne saisira."""
        self.subprocess_run.side_effect = None
        self.subprocess_run.return_value = psql_termine(stdout="")
        for module in (neutralize, drift):
            with self.subTest(module=module.__name__):
                module.run_psql(BASE, "SELECT 1")
                self.assertIn("-w", self.subprocess_run.call_args[0][0])


# --------------------------------------------------------------------------
# check_cow_views
# --------------------------------------------------------------------------


class TestLaFormeDeLArch(CowCase):
    """`arch_is_inheritance_spec` : des specs d'héritage ou un gabarit."""

    def test_data_et_xpath_sont_des_specs(self):
        """Une racine <data> ou <xpath> est une spec d'héritage."""
        self.assertTrue(check.arch_is_inheritance_spec("<data><xpath/></data>"))
        self.assertTrue(
            check.arch_is_inheritance_spec("<XPath expr='//a' position='x'/>")
        )

    def test_un_element_avec_position_est_une_spec(self):
        """<field position="after"> en racine est une spec d'héritage."""
        self.assertTrue(
            check.arch_is_inheritance_spec(
                '<field name="demo_x" position="after"><b/></field>'
            )
        )

    def test_un_gabarit_autonome_n_est_pas_une_spec(self):
        """<t t-name=...> est un gabarit autonome."""
        self.assertFalse(
            check.arch_is_inheritance_spec("<t t-name='website.x'><div/></t>")
        )

    def test_vide_ou_sans_balise_ne_tranche_pas(self):
        """Sans arch ou sans balise, la réponse est None : rien à juger."""
        self.assertIsNone(check.arch_is_inheritance_spec(""))
        self.assertIsNone(check.arch_is_inheritance_spec(None))
        self.assertIsNone(check.arch_is_inheritance_spec("texte libre"))

    def test_la_declaration_xml_est_ignoree(self):
        """La déclaration <?xml ...?> ne compte pas comme première balise."""
        self.assertTrue(
            check.arch_is_inheritance_spec(
                '<?xml version="1.0"?>\n<data><xpath expr="//a"/></data>'
            )
        )

    def test_le_jsonb_est_deballe(self):
        """Une arch jsonb (16.0+) est jugée sur sa traduction."""
        self.assertTrue(
            check.arch_is_inheritance_spec(json.dumps({"en_US": "<data/>"}))
        )
        self.assertFalse(
            check.arch_is_inheritance_spec(json.dumps({"fr_CA": "<t t-name='x'/>"}))
        )

    def test_un_jsonb_tronque_se_lit_quand_meme(self):
        """Un jsonb coupé à 400 caractères ne se décode pas : sa première
        balise se lit alors dans le texte brut."""
        self.assertTrue(check.arch_is_inheritance_spec('{"en_US": "<data><xp'))

    @unittest.expectedFailure
    def test_un_attribut_data_position_ne_fait_pas_une_spec(self):
        """Défaut : la recherche de « position= » dans les 200 caractères
        qui suivent la première balise attrape aussi `data-position=`. Un
        gabarit autonome dont un élément porte cet attribut est pris pour
        des specs d'héritage, et la copie qui cassera n'est pas signalée."""
        self.assertFalse(
            check.arch_is_inheritance_spec(
                "<t t-name='website.demo_popup'>"
                "<div class='s_popup' data-position='center'/></t>"
            )
        )


class TestLesSourcesDeLaCible(CowCase):
    """Lire, dans un arbre odoo<x>.0 fabriqué, ce que la cible déclare."""

    VUES = """<odoo>
  <template id="layout" name="Layout"><t t-name="website.layout"/></template>
  <template id="frontend" inherit_id="web.frontend_layout">
    <xpath expr="//head" position="inside"/>
  </template>
  <template id="primaire" inherit_id="website.layout" primary="True">
    <xpath expr="//body" position="inside"/>
  </template>
  <record id="formulaire" model="ir.ui.view">
    <field name="name">demo form</field>
    <field name="inherit_id" ref="base.view_demo"/>
    <field name="mode">primary</field>
  </record>
  <record id="racine" model="ir.ui.view">
    <field name="name">demo root</field>
  </record>
</odoo>
"""

    def setUp(self):
        super().setUp()
        self.cible = self.dossier()
        self.ecrire(self.cible, "odoo/addons/website/views/demo.xml", self.VUES)
        self.module = os.path.join(self.cible, "odoo", "addons", "website")

    def test_un_module_se_trouve_dans_les_trois_dispositions(self):
        """find_module_dir cherche sous odoo/addons, odoo/odoo/addons et
        addons/<dépôt>, et rend None pour un module absent."""
        self.ecrire(self.cible, "odoo/odoo/addons/base/__init__.py", "")
        self.ecrire(self.cible, "addons/demo_repo/demo_mod/__init__.py", "")
        self.assertEqual(check.find_module_dir(self.cible, "website"), self.module)
        self.assertTrue(
            check.find_module_dir(self.cible, "base").endswith(
                os.path.join("odoo", "odoo", "addons", "base")
            )
        )
        self.assertTrue(
            check.find_module_dir(self.cible, "demo_mod").endswith(
                os.path.join("demo_repo", "demo_mod")
            )
        )
        self.assertIsNone(check.find_module_dir(self.cible, "absent"))

    def test_la_forme_declaree_d_un_gabarit(self):
        """Un <template> sans inherit_id est primaire, avec inherit_id une
        extension, et primary="True" garde le mode primaire en héritant."""
        self.assertEqual(
            ("primary", False),
            check.declared_view_shape(self.module, "layout"),
        )
        self.assertEqual(
            ("extension", True),
            check.declared_view_shape(self.module, "frontend"),
        )
        self.assertEqual(
            ("primary", True),
            check.declared_view_shape(self.module, "primaire"),
        )

    def test_la_forme_declaree_d_un_record(self):
        """Un record ir.ui.view lit ses champs mode et inherit_id."""
        self.assertEqual(
            ("primary", True),
            check.declared_view_shape(self.module, "formulaire"),
        )
        self.assertEqual(
            ("primary", False),
            check.declared_view_shape(self.module, "racine"),
        )

    def test_un_id_inconnu_rend_none(self):
        """Un id que rien ne déclare rend None, même avec un XML cassé
        dans le module."""
        self.ecrire(self.module, "views/casse.xml", "<odoo><template")
        self.assertIsNone(check.declared_view_shape(self.module, "inconnu"))

    def test_les_modules_renommes_viennent_d_apriori(self):
        """renamed_modules se lit dans le premier apriori.py qui en porte,
        un apriori.py cassé étant sauté."""
        self.ecrire(self.cible, "a/apriori.py", "raise ValueError('demo')\n")
        self.ecrire(
            self.cible,
            "b/apriori.py",
            "renamed_modules = {'demo_ancien': 'website'}\n",
        )
        self.assertEqual(
            {"demo_ancien": "website"},
            check.load_renamed_modules(self.cible),
        )
        self.assertEqual({}, check.load_renamed_modules(self.dossier()))


class TestLeRelevePsqlDesCopies(CowCase):
    def test_query_cow_views_garde_les_barres_de_l_arch(self):
        """La sortie `id|clé|mode|site|arch` se découpe en cinq champs au
        plus : une barre verticale dans l'arch reste dans l'arch."""
        # Première requête : la colonne website_id existe-t-elle ?
        self.subprocess_run.side_effect = [
            psql_termine(stdout="website_id\n"),
            psql_termine(stdout="7|website.layout|primary|1|<t t-att-x='a|b'/>\n\n"),
        ]
        self.assertEqual(
            [(7, "website.layout", "primary", "1", "<t t-att-x='a|b'/>")],
            check.query_cow_views(BASE),
        )

    def test_query_cow_views_echoue_bruyamment(self):
        """Une base injoignable lève RuntimeError, jamais une liste vide."""
        self.subprocess_run.side_effect = None
        self.subprocess_run.return_value = psql_termine(
            returncode=2, stderr="connection refused"
        )
        with self.assertRaises(RuntimeError):
            check.query_cow_views(BASE)

    def test_query_cow_archs_suit_le_type_de_la_colonne(self):
        """En jsonb, l'arch est lue telle quelle ; en texte, elle est
        enveloppée sous une langue vide. Un JSON illisible rend []."""
        appels = []

        def faux(database, sql):
            appels.append(sql)
            if "column_name='website_id'" in sql:
                return "website_id\n"
            if "information_schema" in sql:
                return "jsonb\n"
            return json.dumps(
                [
                    {
                        "id": 4,
                        "key": "website.x",
                        "mode": "primary",
                        "website_id": 1,
                        "arch": {"fr_CA": "<t/>"},
                    }
                ]
            )

        with mock.patch.object(check, "run_sql", side_effect=faux):
            self.assertEqual(
                [(4, "website.x", "primary", 1, {"fr_CA": "<t/>"})],
                check.query_cow_archs(BASE),
            )
        self.assertIn(" 'arch', arch_db)", appels[-1])

        with mock.patch.object(
            check, "run_sql", side_effect=["website_id\n", "text\n", "pas du json"]
        ) as sql:
            self.assertEqual([], check.query_cow_archs(BASE))
        self.assertIn("json_build_object('', arch_db)", sql.call_args[0][1])

    def test_installed_modules_lit_une_ligne_par_module(self):
        """Les lignes vides de psql ne deviennent pas des modules."""
        with mock.patch.object(check, "run_sql", return_value="website\n\n base \n"):
            self.assertEqual(["website", "base"], check.installed_modules(BASE))


class TestLeTriDesCopies(CowCase):
    """`check_cow_views.analyse` range chaque copie dans un des trois seaux."""

    XML = """<odoo>
  <template id="layout" name="Layout"><t/></template>
  <template id="frontend" inherit_id="web.frontend_layout">
    <xpath expr="//head" position="inside"/>
  </template>
  <template id="primaire" inherit_id="website.layout" primary="True">
    <xpath expr="//body" position="inside"/>
  </template>
</odoo>
"""

    def setUp(self):
        super().setUp()
        self.cible = self.dossier()
        self.ecrire(self.cible, "odoo/addons/website/views.xml", self.XML)
        self.ecrire(
            self.cible,
            "openupgrade/apriori.py",
            "renamed_modules = {'demo_ancien': 'website'}\n",
        )

    def trier(self, copies):
        with mock.patch.object(check, "query_cow_views", return_value=copies):
            return check.analyse(BASE, self.cible)

    def test_une_copie_autonome_d_une_cible_heritiere_est_a_risque(self):
        """La cible déclare un inherit_id et la copie garde un gabarit
        autonome : à risque, avec la raison qui le dit."""
        risque, absent, sans = self.trier(
            [(3, "website.frontend", "primary", "1", "<t t-name='x'/>")]
        )
        self.assertEqual(
            [
                (
                    3,
                    "website.frontend",
                    "primary",
                    "extension",
                    "1",
                    "target inherits, copy holds a standalone template",
                )
            ],
            risque,
        )
        self.assertEqual(([], []), (absent, sans))

    def test_des_specs_pour_une_cible_racine_sont_a_risque(self):
        """La cible est une vue racine et la copie porte des specs."""
        risque, _, _ = self.trier([(4, "website.layout", "extension", "1", "<data/>")])
        self.assertEqual(
            "target is a root view, copy holds inheritance specs",
            risque[0][5],
        )

    def test_un_mode_qui_change_sans_changer_de_forme_est_signale(self):
        """Forme juste mais mode différent : signalé, moins grave."""
        risque, _, _ = self.trier(
            [(5, "website.primaire", "extension", "1", "<data/>")]
        )
        self.assertEqual(
            [
                (
                    5,
                    "website.primaire",
                    "extension",
                    "primary",
                    "1",
                    "mode changes, arch shape unchanged",
                )
            ],
            risque,
        )

    def test_une_copie_en_regle_n_est_pas_signalee(self):
        """Même forme et même mode que la cible : aucun seau."""
        self.assertEqual(
            ([], [], []),
            self.trier([(6, "website.layout", "primary", "1", "<t/>")]),
        )

    def test_les_pages_de_l_editeur_et_les_modules_disparus(self):
        """Une clé que le module ne déclare pas est une page de l'éditeur ;
        un module introuvable va dans « module absent »."""
        risque, absent, sans = self.trier(
            [
                (7, "website.demo_page", "primary", "1", "<t/>"),
                (8, "demo_disparu.page", "primary", "1", "<t/>"),
                (9, "", "primary", "1", "<t/>"),
                (10, "sanspoint", "primary", "1", "<t/>"),
            ]
        )
        self.assertEqual([], risque)
        self.assertEqual([(8, "demo_disparu.page", "primary", "1")], absent)
        self.assertEqual([(7, "website.demo_page", "primary", "1")], sans)

    def test_un_module_renomme_est_suivi_sous_son_nouveau_nom(self):
        """Un module renommé en amont n'est pas pris pour un module
        disparu : sa vue est jugée dans le module qui le remplace."""
        risque, absent, _ = self.trier(
            [(11, "demo_ancien.frontend", "primary", "1", "<t/>")]
        )
        self.assertEqual([], absent)
        self.assertEqual(1, len(risque))


class TestLeRapportDeCheck(CowCase):
    """`check_cow_views.main` : codes de sortie et commandes à recopier."""

    RISQUE = (3, "website.frontend", "primary", "extension", 1, "reason")

    def lancer_main(self, argv, a_risque=(), absents=(), sans=(), rendu=()):
        with (
            mock.patch.object(
                check,
                "analyse",
                return_value=(list(a_risque), list(absents), list(sans)),
            ),
            mock.patch.object(check, "will_not_render", return_value=list(rendu)),
            # Les pages supprimées avec leur vue générique ont leurs tests.
            mock.patch.object(check, "doomed_with_generic", return_value=[]),
        ):
            return self.lancer(check.main, argv=argv)

    def test_une_cible_introuvable_rend_2(self):
        """Un dossier cible absent est une erreur d'usage : code 2."""
        code, texte = self.lancer_main(
            ["-d", BASE, "-t", os.path.join(self.dossier(), "absent")]
        )
        self.assertEqual(2, code)
        self.assertIn("not found", texte)

    def test_rien_a_signaler_rend_0(self):
        """Aucune copie à risque ni à réparer : code 0."""
        cible = self.dossier()
        code, texte = self.lancer_main(["-d", BASE, "-t", cible])
        self.assertEqual(0, code)
        self.assertIn("No website COW view changes shape", texte)

    def test_une_copie_a_risque_rend_1_et_des_commandes_completes(self):
        """Code 1, et les commandes proposées portent la vraie base et la
        vraie cible plutôt qu'un gabarit à compléter."""
        cible = self.dossier()
        code, texte = self.lancer_main(
            ["-d", BASE, "-t", cible], a_risque=[self.RISQUE]
        )
        self.assertEqual(1, code)
        self.assertIn("id=3 website=1 website.frontend", texte)
        self.assertIn(f"neutralize_cow_views.py -d {BASE} -t {cible} --apply", texte)
        self.assertIn(f"cow_drift.py -d {BASE} -t {cible} --shape", texte)

    def test_une_copie_qui_ne_rendra_pas_suffit_a_rendre_1(self):
        """Une copie qui passera la migration puis rendra 500 est aussi une
        trouvaille : code 1, et la réparation est proposée."""
        code, texte = self.lancer_main(
            ["-d", BASE, "-t", self.dossier()],
            rendu=[(5, "website.contactus", "primary", "primary", 1, "x")],
        )
        self.assertEqual(1, code)
        self.assertIn(f"fix_cow_render.py -d {BASE}", texte)

    def test_les_pages_de_l_editeur_ne_se_listent_qu_avec_v(self):
        """Sans -v, les pages de l'éditeur sont comptées ; avec -v, listées."""
        cible = self.dossier()
        sans = [(9, "website.demo_page", "primary", 1)]
        _code, court = self.lancer_main(["-d", BASE, "-t", cible], sans=sans)
        _code, long_ = self.lancer_main(["-d", BASE, "-t", cible, "-v"], sans=sans)
        self.assertNotIn("website.demo_page", court)
        self.assertIn("Use -v", court)
        self.assertIn("id=9 website=1 website.demo_page", long_)

    def test_un_module_absent_est_liste_sans_changer_le_code(self):
        """Un module absent de la cible est listé, et ne fait pas 1."""
        code, texte = self.lancer_main(
            ["-d", BASE, "-t", self.dossier()],
            absents=[(8, "demo_disparu.page", "primary", 1)],
        )
        self.assertEqual(0, code)
        self.assertIn("demo_disparu.page", texte)


# --------------------------------------------------------------------------
# cow_drift
# --------------------------------------------------------------------------


class TestLaLectureDeLArch(CowCase):
    """`unwrap_arch` et `normalise_arch` lisent la colonne de la même façon."""

    CAS = [
        "<t t-name='x'/>",
        json.dumps({"de_DE": "<t>de</t>", "en_US": "<t>en</t>"}),
        json.dumps({"fr_CA": "<t>fr</t>", "de_DE": "<t>de</t>"}),
        '{"en_US": "<t>tronqué',
        "",
        json.dumps({}),
        json.dumps({"en_US": 3, "fr_CA": "<t>fr</t>"}),
    ]

    def test_en_us_d_abord_puis_l_ordre_des_langues(self):
        """Le jsonb rend en_US s'il existe, sinon la première langue triée ;
        un texte ou un JSON illisible revient tel quel."""
        self.assertEqual("<t>en</t>", drift.unwrap_arch(self.CAS[1]))
        self.assertEqual("<t>de</t>", drift.unwrap_arch(self.CAS[2]))
        self.assertEqual(self.CAS[3], drift.unwrap_arch(self.CAS[3]))
        self.assertEqual("<t>fr</t>", drift.unwrap_arch(self.CAS[6]))
        self.assertEqual("", drift.unwrap_arch(None))

    def test_les_deux_lectures_sont_identiques(self):
        """Une lecture qui diffère sur un cas limite signalerait une dérive
        que personne n'a faite : les deux fonctions s'accordent."""
        for valeur in self.CAS:
            with self.subTest(valeur=valeur):
                self.assertEqual(
                    reset.normalise_arch(valeur), drift.unwrap_arch(valeur)
                )
        self.assertEqual("", reset.normalise_arch(None))


class TestLesRequetesDeDrift(CowCase):
    def test_la_vue_module_est_celle_sans_site(self):
        """fetch_module_view rend (id, arch déballée), échappe l'apostrophe
        de la clé, et rend (None, "") quand rien ne correspond."""
        with mock.patch.object(
            drift,
            "run_psql",
            return_value='12|{"en_US": "<t>a|b</t>"}\n',
        ) as psql:
            self.assertEqual(
                (12, "<t>a|b</t>"), drift.fetch_module_view(BASE, "demo.l'x")
            )
        sql = psql.call_args[0][1]
        self.assertIn("key = 'demo.l''x'", sql)
        self.assertIn("website_id IS NULL", sql)
        with mock.patch.object(drift, "run_psql", return_value="\n"):
            self.assertEqual((None, ""), drift.fetch_module_view(BASE, "k"))

    def test_fetch_arch_force_un_id_entier(self):
        """L'id est converti en entier avant d'entrer dans la requête."""
        with mock.patch.object(drift, "run_psql", return_value="<t/>\n") as psql:
            drift.fetch_arch(BASE, "15")
        self.assertIn("WHERE id = 15;", psql.call_args[0][1])
        with self.assertRaises(ValueError):
            drift.fetch_arch(BASE, "1 OR 1=1")

    def test_la_version_de_la_base_vient_du_module_base(self):
        """latest_version « 15.0.1.3 » donne odoo15.0 ; une réponse vide,
        sans point ou une base injoignable donne None."""
        for sortie, attendu in (
            ("15.0.1.3\n", "odoo15.0"),
            ("\n", None),
            ("15\n", None),
        ):
            with self.subTest(sortie=sortie):
                with mock.patch.object(drift, "run_psql", return_value=sortie):
                    self.assertEqual(attendu, drift.database_version_dir(BASE))
        with mock.patch.object(drift, "run_psql", side_effect=RuntimeError("down")):
            self.assertIsNone(drift.database_version_dir(BASE))


class TestLaDeclarationDansLesSources(CowCase):
    XML = """<odoo>
  <!-- commentaire -->
  <template id="frontend" inherit_id="web.frontend_layout">
    <xpath expr="//head" position="inside">
      <meta name="demo"/>
    </xpath>
    <!-- ligne 7 -->
  </template>
</odoo>
"""

    def test_l_extrait_part_de_la_ligne_de_la_declaration(self):
        """declaration rend le chemin du fichier et DECL_LINES lignes à
        partir de la balise elle-même, telles que le fichier les écrit."""
        racine = self.dossier()
        chemin = self.ecrire(racine, "odoo/addons/website/v.xml", self.XML)
        trouve = drift.declaration(racine, "website.frontend")
        self.assertEqual(chemin, trouve[0])
        lignes = trouve[1].splitlines()
        self.assertEqual(drift.DECL_LINES, len(lignes))
        self.assertIn('<template id="frontend"', lignes[0])

    def test_rien_a_montrer_rend_none(self):
        """Clé sans point, module absent ou id non déclaré : None."""
        racine = self.dossier()
        self.ecrire(racine, "odoo/addons/website/v.xml", self.XML)
        self.ecrire(racine, "odoo/addons/website/z.xml", "<odoo")
        self.assertIsNone(drift.declaration(racine, "sanspoint"))
        self.assertIsNone(drift.declaration(racine, "absent.frontend"))
        self.assertIsNone(drift.declaration(racine, "website.inconnu"))


def constat(**kw):
    """Un constat de cow_drift, complété par des valeurs neutres."""
    base = {
        "id": 21,
        "key": "website.frontend",
        "mode": "primary",
        "target_mode": "extension",
        "website_id": 1,
        "reason": "target inherits, copy holds a standalone template",
        "copy_arch": "<t>\n<a/>\n<b/>\n</t>",
        "module_id": 3,
        "module_arch": "<t>\n<a/>\n<c/>\n</t>",
        "decl_current": ("v12/website/v.xml", '<template id="frontend">'),
        "decl_target": (
            "v13/website/v.xml",
            '<template id="frontend" inherit_id="web.frontend_layout">',
        ),
        "current_version": "odoo12.0",
        "target_version": "odoo13.0",
    }
    base.update(kw)
    return base


class TestLeRenduDeDrift(CowCase):
    def test_le_diff_compte_ce_que_la_copie_ajoute_et_retire(self):
        """Le diff nomme les deux vues et compte les lignes de chaque côté."""
        texte = drift.render_diff(constat(copy_arch="<t>\n<a/>\n<b/>\n<d/>\n</t>"))
        self.assertIn("module id=3", texte)
        self.assertIn("copy id=21", texte)
        self.assertIn("2 line(s) added, 1 removed", texte)

    def test_une_copie_identique_le_dit(self):
        """Copie identique à sa vue module : aucun diff, une phrase."""
        texte = drift.render_diff(constat(copy_arch=constat()["module_arch"]))
        self.assertIn("identical to the module view", texte)
        self.assertNotIn("@@", texte)

    def test_une_page_de_l_editeur_n_a_rien_a_comparer(self):
        """Sans vue module, ni le diff ni le coût ne sont calculés."""
        texte = drift.render_diff(constat(module_id=None))
        self.assertIn("page made in the website editor", texte)
        self.assertIn(
            "nothing holds its content",
            drift.render_shape(constat(module_id=None)),
        )

    def test_la_forme_se_lit_dans_chaque_declaration(self):
        """La déclaration courante sans inherit_id est un gabarit autonome,
        celle de la cible avec inherit_id des specs ; le coût est chiffré."""
        texte = drift.render_shape(constat())
        courant, cible = texte.split("<!-- odoo13.0 -->")
        self.assertIn("-> a standalone template", courant)
        self.assertIn("-> inheritance specs (needs inherit_id)", cible)
        self.assertIn("by +1/-1 line(s)", texte)

    def test_une_declaration_disparue_et_une_copie_identique(self):
        """Une déclaration absente le dit ; une copie identique ne coûte
        rien à neutraliser."""
        texte = drift.render_shape(
            constat(decl_target=None, copy_arch=constat()["module_arch"])
        )
        self.assertIn("the module no longer declares this template", texte)
        self.assertIn("IDENTICAL to the module view", texte)

    @unittest.expectedFailure
    def test_un_record_avec_champ_inherit_id_est_une_extension(self):
        """Défaut : render_shape cherche `inherit_id\\s*=` dans l'extrait,
        forme d'un attribut de <template>. Un <record> déclare son parent
        par `<field name="inherit_id" ref=...>` et est alors décrit comme
        « a standalone template », à l'opposé de declared_view_shape."""
        extrait = (
            '<record id="frontend" model="ir.ui.view">\n'
            '    <field name="name">demo</field>\n'
            '    <field name="inherit_id" ref="web.frontend_layout"/>\n'
            '    <field name="arch" type="xml">'
        )
        texte = drift.render_shape(constat(decl_target=("v13/website/v.xml", extrait)))
        cible = texte.split("<!-- odoo13.0 -->")[1]
        self.assertIn("-> inheritance specs (needs inherit_id)", cible)

    def test_render_all_choisit_la_vue(self):
        """Aucun constat : une ligne verte ; sinon diff ou forme selon
        `shape`, un bloc par constat."""
        self.assertIn("No website COW view is at risk", drift.render_all([]))
        deux = [constat(), constat(id=22)]
        texte = drift.render_all(deux)
        self.assertEqual(2, texte.count("@@ -"))
        self.assertIn("<!-- odoo12.0 -->", drift.render_all(deux, shape=True))


class TestLaCollecteDeDrift(CowCase):
    def faux_psql(self, database, sql):
        if "latest_version" in sql:
            return "12.0.1.3\n"
        if "WHERE id = 21" in sql:
            return "<t>copie</t>\n"
        if "website_id IS NULL" in sql:
            return "3|<t>module</t>\n"
        raise AssertionError(sql)

    def test_collect_assemble_chaque_constat(self):
        """Chaque copie à risque reçoit son arch, celle de sa vue module,
        et la déclaration de chaque version."""
        risque = [(21, "website.frontend", "primary", "extension", 1, "r")]
        with (
            mock.patch.object(drift, "analyse", return_value=(risque, [], [])),
            mock.patch.object(drift, "run_psql", side_effect=self.faux_psql),
            mock.patch.object(drift, "declaration", side_effect=lambda v, k: (v, k)),
        ):
            (seul,) = drift.collect(BASE, "odoo13.0")
        self.assertEqual("<t>copie</t>\n", seul["copy_arch"])
        self.assertEqual((3, "<t>module</t>"), (seul["module_id"], seul["module_arch"]))
        self.assertEqual("odoo12.0", seul["current_version"])
        self.assertEqual(("odoo12.0", "website.frontend"), seul["decl_current"])
        self.assertEqual(("odoo13.0", "website.frontend"), seul["decl_target"])

    def test_sans_version_courante_rien_n_est_lu_dans_les_sources(self):
        """Une base dont la version est illisible n'a pas de déclaration
        courante, plutôt qu'une déclaration lue au mauvais endroit."""
        risque = [(21, "website.frontend", "primary", "extension", 1, "r")]

        def psql(database, sql):
            if "latest_version" in sql:
                return ""
            return self.faux_psql(database, sql)

        with (
            mock.patch.object(drift, "analyse", return_value=(risque, [], [])),
            mock.patch.object(drift, "run_psql", side_effect=psql),
            mock.patch.object(drift, "declaration", return_value=None) as decl,
        ):
            (seul,) = drift.collect(BASE, "odoo13.0")
        self.assertIsNone(seul["decl_current"])
        decl.assert_called_once_with("odoo13.0", "website.frontend")


class TestLeMainDeDrift(CowCase):
    def test_cible_absente_ou_base_injoignable_rend_2(self):
        """Dossier cible introuvable, ou psql en échec : code 2 et un ❌."""
        code, texte = self.lancer(
            drift.main, ["-d", BASE, "-t", os.path.join(self.dossier(), "x")]
        )
        self.assertEqual(2, code)
        with mock.patch.object(
            drift, "collect", side_effect=RuntimeError("Query failed")
        ):
            code, texte = self.lancer(drift.main, ["-d", BASE, "-t", self.dossier()])
        self.assertEqual(2, code)
        self.assertIn("❌ Query failed", texte)

    def test_le_code_dit_s_il_y_a_des_constats(self):
        """1 avec des constats, 0 sans ; --shape imprime les déclarations."""
        cible = self.dossier()
        with mock.patch.object(drift, "collect", return_value=[constat()]):
            code, texte = self.lancer(drift.main, ["-d", BASE, "-t", cible, "--shape"])
        self.assertEqual(1, code)
        self.assertIn("<!-- odoo13.0 -->", texte)
        with mock.patch.object(drift, "collect", return_value=[]):
            code, _ = self.lancer(drift.main, ["-d", BASE, "-t", cible])
        self.assertEqual(0, code)

    def test_le_plein_ecran_remplace_le_rapport(self):
        """--tui ouvre l'écran ; s'il s'est affiché, le rapport texte n'est
        pas imprimé en plus. S'il refuse, le rapport l'est."""
        cible = self.dossier()
        for affiche, attendu_rapport in ((True, False), (False, True)):
            faux_tui = types.ModuleType("cow_drift_tui")
            faux_tui.run_tui = mock.Mock(return_value=affiche)
            with (
                mock.patch.dict(sys.modules, {"cow_drift_tui": faux_tui}),
                mock.patch.object(drift, "collect", return_value=[constat()]),
            ):
                code, texte = self.lancer(
                    drift.main, ["-d", BASE, "-t", cible, "--tui"]
                )
            with self.subTest(affiche=affiche):
                self.assertEqual(1, code)
                faux_tui.run_tui.assert_called_once()
                self.assertEqual(attendu_rapport, "copy id=21" in texte)


# --------------------------------------------------------------------------
# neutralize_cow_views
# --------------------------------------------------------------------------


class PsqlSqlite:
    """Exécute les UPDATE de neutralize_cow_views sur une table SQLite.

    Seule la forme « WITH updated AS (UPDATE … RETURNING 1) SELECT count(*)
    FROM updated » est acceptée ; `substring(key from n)` devient
    `substr(key, n)`. LIKE y est rendu sensible à la casse, comme dans
    PostgreSQL.
    """

    FORME = re.compile(
        r"^WITH updated AS \((.*) RETURNING 1\) SELECT count\(\*\)"
        r" FROM updated;$",
        re.S,
    )

    def __init__(self, lignes):
        self.db = sqlite3.connect(":memory:")
        self.db.execute("PRAGMA case_sensitive_like = ON")
        self.db.execute(
            "CREATE TABLE ir_ui_view (id INTEGER, key TEXT, active BOOLEAN)"
        )
        self.db.executemany("INSERT INTO ir_ui_view VALUES (?, ?, ?)", lignes)

    def __call__(self, database, sql):
        trouve = self.FORME.match(sql.strip())
        if not trouve:
            raise AssertionError(f"SQL inattendu : {sql}")
        update = re.sub(
            r"substring\(key from (\d+)\)", r"substr(key, \1)", trouve.group(1)
        )
        return str(self.db.execute(update).rowcount)

    def etat(self):
        return {
            i: (k, bool(a)) for i, k, a in self.db.execute("SELECT * FROM ir_ui_view")
        }


class TestNeutraliserEtRestaurer(CowCase):
    PREFIXE = neutralize.DEFAULT_PREFIX

    def setUp(self):
        super().setUp()
        self.psql = PsqlSqlite(
            [
                (1, "website.layout", True),
                (2, "website.footer", False),
                (3, "website.autre", True),
            ]
        )
        self.addCleanup(self.psql.db.close)
        patch = mock.patch.object(neutralize, "run_psql", side_effect=self.psql)
        patch.start()
        self.addCleanup(patch.stop)

    def test_neutraliser_renomme_et_desactive_les_seules_vues_visees(self):
        """La clé reçoit le préfixe, la vue est désactivée ; les autres
        vues ne bougent pas, et le compte rendu est celui des lignes."""
        self.assertEqual(2, neutralize.neutralize(BASE, [1, 2], self.PREFIXE))
        etat = self.psql.etat()
        self.assertEqual((f"{self.PREFIXE}.website.layout", False), etat[1])
        self.assertEqual((f"{self.PREFIXE}.website.footer", False), etat[2])
        self.assertEqual(("website.autre", True), etat[3])

    def test_neutraliser_deux_fois_ne_double_pas_le_prefixe(self):
        """Une vue déjà préfixée est sautée : rien n'est compté."""
        neutralize.neutralize(BASE, [1], self.PREFIXE)
        self.assertEqual(0, neutralize.neutralize(BASE, [1], self.PREFIXE))
        self.assertEqual(f"{self.PREFIXE}.website.layout", self.psql.etat()[1][0])

    def test_une_liste_vide_n_interroge_pas_la_base(self):
        """Sans id, aucune requête : un `IN ()` vide serait une erreur SQL."""
        with mock.patch.object(neutralize, "run_psql") as psql:
            self.assertEqual(0, neutralize.neutralize(BASE, [], self.PREFIXE))
        psql.assert_not_called()

    def test_restaurer_rend_la_cle_d_origine(self):
        """--restore retire le préfixe et compte les vues rendues."""
        neutralize.neutralize(BASE, [1], self.PREFIXE)
        self.assertEqual(1, neutralize.restore(BASE, self.PREFIXE))
        self.assertEqual(("website.layout", True), self.psql.etat()[1])

    @unittest.expectedFailure
    def test_restaurer_laisse_inactive_une_copie_qui_l_etait(self):
        """Défaut : neutralize ne garde pas l'état `active` d'origine et
        restore réactive toute vue préfixée. Une copie inactive avant la
        neutralisation ressort active, et se met à s'appliquer au site."""
        neutralize.neutralize(BASE, [2], self.PREFIXE)
        neutralize.restore(BASE, self.PREFIXE)
        self.assertEqual(("website.footer", False), self.psql.etat()[2])


class TestLaListeDesArchives(CowCase):
    def test_chaque_ligne_devient_un_dictionnaire(self):
        """id, clé sans préfixe, site (None si vide), actif et taille ; une
        ligne incomplète est ignorée."""
        sortie = "41|website.layout|1|f|1200\n42|website.x||t|\n\n43|incomplet"
        with mock.patch.object(neutralize, "run_psql", return_value=sortie) as psql:
            lignes = neutralize.list_archived(BASE, "zz_demo")
        self.assertEqual(
            [
                {
                    "id": 41,
                    "key": "website.layout",
                    "website_id": "1",
                    "active": False,
                    "arch_bytes": 1200,
                },
                {
                    "id": 42,
                    "key": "website.x",
                    "website_id": None,
                    "active": True,
                    "arch_bytes": 0,
                },
            ],
            lignes,
        )
        sql = psql.call_args[0][1]
        self.assertIn("substring(key from 9)", sql)
        self.assertIn("LIKE 'zz_demo.%'", sql)


class TestLeMainDeNeutralize(CowCase):
    RISQUE = [(31, "website.frontend", "primary", "extension", 1, "r")]

    def lancer_main(self, argv, risque=()):
        with mock.patch.object(
            neutralize, "analyse", return_value=(list(risque), [], [])
        ):
            return self.lancer(neutralize.main, argv=argv)

    def test_sans_apply_rien_n_est_ecrit_et_le_code_est_1(self):
        """Le mode à blanc liste les copies, n'écrit rien et rend 1."""
        with mock.patch.object(neutralize, "neutralize") as ecrire:
            code, texte = self.lancer_main(
                ["-d", BASE, "-t", self.dossier()], self.RISQUE
            )
        self.assertEqual(1, code)
        self.assertIn("id=31 website=1 website.frontend", texte)
        ecrire.assert_not_called()

    def test_apply_neutralise_les_ids_a_risque(self):
        """--apply passe les ids à risque et le préfixe choisi, puis rend 0."""
        with mock.patch.object(neutralize, "neutralize", return_value=1) as ecrire:
            code, texte = self.lancer_main(
                [
                    "-d",
                    BASE,
                    "-t",
                    self.dossier(),
                    "--apply",
                    "--prefix",
                    "zz",
                ],
                self.RISQUE,
            )
        self.assertEqual(0, code)
        ecrire.assert_called_once_with(BASE, [31], "zz")
        self.assertIn("1 COW view(s) neutralized", texte)

    def test_rien_a_neutraliser_rend_0(self):
        """Aucune copie à risque : code 0, sans écriture."""
        with mock.patch.object(neutralize, "neutralize") as ecrire:
            code, _ = self.lancer_main(["-d", BASE, "-t", self.dossier()])
        self.assertEqual(0, code)
        ecrire.assert_not_called()

    def test_la_cible_est_exigee_sauf_pour_restaurer_ou_lister(self):
        """Sans -t, argparse refuse ; une cible introuvable rend 2."""
        with self.assertRaises(SystemExit) as ctx:
            with contextlib.redirect_stderr(io.StringIO()):
                self.lancer(neutralize.main, argv=["-d", BASE])
        self.assertEqual(2, ctx.exception.code)
        code, _ = self.lancer_main(
            ["-d", BASE, "-t", os.path.join(self.dossier(), "absent")]
        )
        self.assertEqual(2, code)

    def test_restore_et_list(self):
        """--restore rend le compte ; --list décrit chaque archive, ou dit
        qu'il n'y en a aucune."""
        with mock.patch.object(neutralize, "restore", return_value=3):
            code, texte = self.lancer(neutralize.main, argv=["-d", BASE, "--restore"])
        self.assertEqual((0, True), (code, "3 COW view(s) restored" in texte))
        archive = {
            "id": 41,
            "key": "website.layout",
            "website_id": None,
            "active": False,
            "arch_bytes": 9,
        }
        with mock.patch.object(neutralize, "list_archived", return_value=[archive]):
            code, texte = self.lancer(neutralize.main, argv=["-d", BASE, "--list"])
        self.assertEqual(0, code)
        self.assertIn("id=41 website=- website.layout (inactive, 9 B)", texte)
        with mock.patch.object(neutralize, "list_archived", return_value=[]):
            _code, texte = self.lancer(neutralize.main, argv=["-d", BASE, "--list"])
        self.assertIn("No view with this prefix", texte)

    def test_une_base_injoignable_rend_2_sans_trace(self):
        """Une RuntimeError de psql devient un ❌ et le code 2."""
        with mock.patch.object(
            neutralize, "restore", side_effect=RuntimeError("Query failed")
        ):
            code, texte = self.lancer(neutralize.main, argv=["-d", BASE, "--restore"])
        self.assertEqual(2, code)
        self.assertIn("❌ Query failed", texte)


# --------------------------------------------------------------------------
# reset_stale_cow_views
# --------------------------------------------------------------------------


def vue(view_id, key, arch, website_id=None, inherit_id=None, active=True):
    """Une ligne de fetch_views."""
    return {
        "id": view_id,
        "key": key,
        "inherit_id": inherit_id,
        "website_id": website_id,
        "active": active,
        "arch": arch,
    }


def parc(*lignes):
    return {ligne["id"]: ligne for ligne in lignes}


class TestLeReleveDesVues(CowCase):
    def test_fetch_views_indexe_par_id_et_deballe_l_arch(self):
        """Le JSON de psql devient {id: vue}, l'arch jsonb déballée."""
        sortie = json.dumps(
            [
                {
                    "id": 5,
                    "key": "website.layout",
                    "inherit_id": None,
                    "website_id": 1,
                    "active": True,
                    "arch": json.dumps({"en_US": "<t/>"}),
                }
            ]
        )
        with mock.patch.object(reset, "run_psql", return_value=sortie + "\n"):
            vues = reset.fetch_views(BASE)
        self.assertEqual([5], list(vues))
        self.assertEqual("<t/>", vues[5]["arch"])
        with mock.patch.object(reset, "run_psql", return_value="\n"):
            self.assertEqual({}, reset.fetch_views(BASE))

    def test_les_xpath_d_un_enfant_dans_les_deux_guillemets(self):
        """child_xpaths lit expr entre guillemets doubles ou simples."""
        arch = (
            "<data><xpath expr=\"//a[@x='1']\" position='after'/>"
            "<xpath position='inside' expr='//b'/><field name='x'/></data>"
        )
        self.assertEqual(["//a[@x='1']", "//b"], reset.child_xpaths(arch))


class TestLaResolution(CowCase):
    def setUp(self):
        super().setUp()
        self.etree = reset.require_lxml()

    def test_un_xpath_resout_ou_non(self):
        """Vrai si l'expression trouve un nœud, faux sinon."""
        self.assertTrue(reset.resolve(self.etree, ARCH_MODULE, "//script[@id]"))
        self.assertFalse(reset.resolve(self.etree, ARCH_COPIE, "//script[@id]"))

    def test_ce_qui_ne_s_evalue_pas_n_invente_pas_de_rupture(self):
        """Une arch illisible ou un xpath invalide comptent comme résolus."""
        self.assertTrue(reset.resolve(self.etree, "<t>", "//t"))
        self.assertTrue(reset.resolve(self.etree, "<t/>", "//t[@"))

    def test_sans_lxml_l_outil_refuse_de_repondre(self):
        """lxml absent : sortie bruyante, jamais « tout est propre »."""
        with mock.patch.dict(sys.modules, {"lxml": None}):
            with self.assertRaises(SystemExit) as ctx:
                reset.require_lxml()
        self.assertIn("lxml", str(ctx.exception.code))


class TestLaDeriveDifferentielle(CowCase):
    """`reset_stale_cow_views.analyse` compare la copie à sa jumelle."""

    def analyser(self, *lignes):
        with mock.patch.object(reset, "fetch_views", return_value=parc(*lignes)):
            return reset.analyse(BASE)

    def test_un_ancrage_perdu_par_la_copie_est_signale(self):
        """L'xpath résout dans la jumelle et pas dans la copie : dérive."""
        ((copie, jumelle, casses),) = self.analyser(
            vue(1, "website.layout", ARCH_MODULE),
            vue(2, "website.layout", ARCH_COPIE, website_id=1),
            vue(3, "demo.child", ARCH_ENFANT, inherit_id=2),
        )
        self.assertEqual((2, 1), (copie["id"], jumelle["id"]))
        self.assertEqual([(3, "//script[@id='web.layout.odooscript']")], casses)

    def test_un_ancrage_venu_d_un_ancetre_n_est_pas_une_derive(self):
        """L'xpath ne résout ni dans la jumelle ni dans la copie : il vise
        un ancêtre, et rien n'est signalé."""
        enfant = "<data><xpath expr='//header' position='inside'/></data>"
        self.assertEqual(
            [],
            self.analyser(
                vue(1, "website.layout", ARCH_MODULE),
                vue(2, "website.layout", ARCH_COPIE, website_id=1),
                vue(3, "demo.child", enfant, inherit_id=2),
            ),
        )

    def test_un_enfant_inactif_ne_casse_rien(self):
        """Odoo n'applique pas un enfant inactif : il est ignoré."""
        self.assertEqual(
            [],
            self.analyser(
                vue(1, "website.layout", ARCH_MODULE),
                vue(2, "website.layout", ARCH_COPIE, website_id=1),
                vue(3, "demo.child", ARCH_ENFANT, inherit_id=2, active=False),
            ),
        )

    def test_sans_jumelle_ou_hors_site_rien_n_est_compare(self):
        """Une copie sans vue module de même clé, ou une vue module dont un
        enfant casse, ne sont pas des dérives de copie."""
        self.assertEqual(
            [],
            self.analyser(
                vue(1, "website.layout", ARCH_COPIE),
                vue(2, "demo.page", ARCH_COPIE, website_id=1),
                vue(3, "demo.child", ARCH_ENFANT, inherit_id=1),
                vue(4, "demo.child2", ARCH_ENFANT, inherit_id=2),
            ),
        )


class TestLaCopieParCle(CowCase):
    def test_la_plus_petite_copie_et_la_plus_petite_jumelle(self):
        """find_copy_by_key rend la copie de site d'id le plus bas et la vue
        module d'id le plus bas pour cette clé."""
        vues = parc(
            vue(9, "website.k", "c9", website_id=2),
            vue(4, "website.k", "c4", website_id=1),
            vue(7, "website.k", "m7"),
            vue(3, "website.k", "m3"),
            vue(1, "website.autre", "x", website_id=1),
        )
        copie, jumelle = reset.find_copy_by_key(vues, "website.k")
        self.assertEqual((4, 3), (copie["id"], jumelle["id"]))
        self.assertEqual((None, None), reset.find_copy_by_key(vues, "absent"))


class TestLaSauvegardeEtLaRemise(CowCase):
    def test_la_sauvegarde_garde_l_arch_remplacee(self):
        """backup écrit, dans le dossier donné, un JSON qui porte la base,
        l'id, la clé et l'arch avant remise à zéro."""
        dossier = os.path.join(self.dossier(), "neuf")
        copie = vue(2, "website.layout", ARCH_COPIE, website_id=1)
        chemin = reset.backup(BASE, copie, dossier)
        self.assertEqual(dossier, os.path.dirname(chemin))
        self.assertTrue(os.path.basename(chemin).startswith("website.layout_2_"))
        with open(chemin, encoding="utf-8") as handle:
            contenu = json.load(handle)
        self.assertEqual(
            (BASE, 2, "website.layout", 1, ARCH_COPIE),
            (
                contenu["database"],
                contenu["id"],
                contenu["key"],
                contenu["website_id"],
                contenu["arch_db"],
            ),
        )

    def test_la_remise_copie_l_arch_module_sur_la_copie(self):
        """reset met à jour la copie (c.id) depuis la vue module (m.id)."""
        with mock.patch.object(reset, "run_psql") as psql:
            reset.reset(BASE, {"id": 2}, {"id": 1})
        sql = psql.call_args[0][1]
        self.assertIn("SET arch_db = m.arch_db", sql)
        self.assertIn("c.id = 2 AND m.id = 1", sql)


class TestLeMainDeReset(CowCase):
    VUES = (
        vue(1, "website.layout", ARCH_MODULE),
        vue(2, "website.layout", ARCH_COPIE, website_id=1),
        vue(3, "demo.child", ARCH_ENFANT, inherit_id=2),
        vue(4, "website.footer", "<t>module</t>"),
        vue(5, "website.footer", "<t>copie</t>", website_id=1),
        vue(6, "website.same", "<t/>"),
        vue(7, "website.same", "<t/>", website_id=1),
        vue(8, "website.orphan", "<t/>", website_id=1),
    )

    def setUp(self):
        super().setUp()
        self.sauvegardes = self.dossier()
        self.vues = parc(*self.VUES)
        for nom, valeur in (
            ("fetch_views", mock.Mock(return_value=self.vues)),
            ("run_psql", mock.Mock(return_value="")),
        ):
            patch = mock.patch.object(reset, nom, valeur)
            patch.start()
            self.addCleanup(patch.stop)

    def lancer_main(self, *argv):
        return self.lancer(
            reset.main,
            argv=["-d", BASE, "--backup-dir", self.sauvegardes, *argv],
        )

    def updates(self):
        return [
            appel[0][1]
            for appel in reset.run_psql.call_args_list
            if appel[0][1].startswith("UPDATE")
        ]

    def test_list_keys_n_imprime_que_les_cles(self):
        """--list-keys : une clé par ligne, rien d'autre, code 1."""
        code, texte = self.lancer_main("--list-keys")
        self.assertEqual((1, "website.layout\n"), (code, texte))

    def test_list_keys_sans_derive_rend_0(self):
        """Aucune dérive : rien d'imprimé, code 0."""
        del self.vues[3]
        self.assertEqual((0, ""), self.lancer_main("--list-keys"))

    def test_un_constat_sans_reset_ne_change_rien(self):
        """Le rapport montre le diff et rend 1, sans aucune écriture."""
        code, texte = self.lancer_main()
        self.assertEqual(1, code)
        self.assertIn("child 3 cannot apply", texte)
        self.assertIn("Nothing changed", texte)
        self.assertEqual([], self.updates())

    def test_aucune_derive_rend_0(self):
        """Sans dérive ni clé demandée : code 0."""
        del self.vues[3]
        code, texte = self.lancer_main()
        self.assertEqual(0, code)
        self.assertIn("No COW copy has drifted", texte)

    def test_reset_sans_apply_ne_fait_qu_annoncer(self):
        """--reset sans --apply annonce la remise, n'écrit ni base ni
        sauvegarde."""
        code, texte = self.lancer_main("--reset", "website.layout")
        self.assertEqual(0, code)
        self.assertIn("would reset id=2 (website.layout) onto id=1", texte)
        self.assertEqual([], self.updates())
        self.assertEqual([], os.listdir(self.sauvegardes))

    def test_reset_apply_sauvegarde_puis_remet(self):
        """--reset all --apply sauvegarde la copie, puis la remet sur sa
        vue module."""
        code, texte = self.lancer_main("--reset", "all", "--apply")
        self.assertEqual(0, code)
        self.assertEqual(1, len(os.listdir(self.sauvegardes)))
        (update,) = self.updates()
        self.assertIn("c.id = 2 AND m.id = 1", update)
        self.assertIn("1 copy(ies) reset", texte)

    def test_une_cle_hors_detection_est_remise_quand_meme(self):
        """Une copie périmée sans enfant cassé échappe à la détection ; la
        demander par sa clé la remet quand même, après sauvegarde. Elle
        porte des retouches : --overwrite-edits en donne l'accord."""
        del self.vues[3]
        code, texte = self.lancer_main(
            "--reset",
            "website.footer",
            "--overwrite-edits",
            "website.footer",
            "--apply",
        )
        self.assertEqual(0, code)
        self.assertIn("found nothing; resetting", texte)
        (update,) = self.updates()
        self.assertIn("c.id = 5 AND m.id = 4", update)

    def test_une_cle_deja_identique_n_est_pas_reecrite(self):
        """Une copie identique à sa vue module n'est ni sauvegardée ni
        réécrite, et ce n'est pas un échec."""
        code, texte = self.lancer_main("--reset", "website.same", "--apply")
        self.assertEqual(0, code)
        self.assertIn("already identical", texte)
        self.assertEqual([], self.updates())

    def test_une_cle_sans_effet_rend_2(self):
        """Une clé sans copie, ou sans vue module, n'est pas un succès :
        code 2, même quand une autre clé a été honorée."""
        for cle in ("website.inconnue", "website.orphan"):
            with self.subTest(cle=cle):
                code, _texte = self.lancer_main(
                    "--reset", "website.layout", "--reset", cle, "--apply"
                )
                self.assertEqual(2, code)
        self.assertTrue(any("c.id = 2 AND m.id = 1" in sql for sql in self.updates()))

    @unittest.expectedFailure
    def test_tui_seul_ouvre_le_plein_ecran(self):
        """Défaut : `--tui` sans `--reset` sort sur « Nothing changed » avant
        d'atteindre l'appel de run_tui. Le plein écran que la migration
        propose (« -d <base> --tui ») ne s'ouvre donc jamais."""
        faux_tui = types.ModuleType("reset_stale_cow_tui")
        faux_tui.run_tui = mock.Mock(return_value=True)
        with mock.patch.dict(sys.modules, {"reset_stale_cow_tui": faux_tui}):
            self.lancer_main("--tui")
        faux_tui.run_tui.assert_called_once()

    def test_tui_avec_reset_ouvre_le_plein_ecran(self):
        """Avec --reset, --tui ouvre l'écran sur les constats, puis la
        remise demandée suit son cours."""
        faux_tui = types.ModuleType("reset_stale_cow_tui")
        faux_tui.run_tui = mock.Mock(return_value=False)
        with mock.patch.dict(sys.modules, {"reset_stale_cow_tui": faux_tui}):
            code, _ = self.lancer_main("--tui", "--reset", "website.layout")
        self.assertEqual(0, code)
        (constats, base), _kw = faux_tui.run_tui.call_args
        self.assertEqual((BASE, 2), (base, constats[0][0]["id"]))


# --------------------------------------------------------------------------
# snapshot_cow_views
# --------------------------------------------------------------------------


def psql_releve(lignes, colonnes=("id", "key", "mode", "active", "website_id")):
    """(faux run_psql, requêtes reçues) pour snapshot_cow_views.collect."""
    appels = []

    def psql(database, sql):
        appels.append(sql)
        if "information_schema" in sql:
            return "\n".join(colonnes) + "\n\n"
        return json.dumps(lignes) + "\n"

    return psql, appels


class TestLeReleve(CowCase):
    def test_seules_les_colonnes_presentes_sont_lues(self):
        """Une colonne absente de cette version d'ir_ui_view n'entre pas
        dans la requête ; l'arch est toujours lue en texte."""
        psql, appels = psql_releve([], colonnes=("id", "key", "mode", "website_id"))
        with mock.patch.object(snapshot, "run_psql", side_effect=psql):
            self.assertEqual([], snapshot.collect(BASE))
        self.assertIn(
            "SELECT v.id, v.key, v.mode, v.website_id, v.arch_db::text AS arch_db",
            appels[1],
        )
        # La vue standard de même clé, sans site, est relevée à côté.
        self.assertIn("s.key = v.key AND s.website_id IS NULL", appels[1])
        self.assertNotIn("arch_updated", appels[1])

    def test_chaque_vue_recoit_l_empreinte_et_la_taille_de_son_arch(self):
        """arch_md5 et arch_len décrivent l'arch ; une arch nulle compte
        comme vide."""
        psql, _ = psql_releve(
            [
                {"id": 1, "key": "website.a", "arch_db": "<t>é</t>"},
                {"id": 2, "key": "website.b", "arch_db": None},
            ]
        )
        with mock.patch.object(snapshot, "run_psql", side_effect=psql):
            vues = snapshot.collect(BASE)
        self.assertEqual(
            hashlib.md5("<t>é</t>".encode("utf-8")).hexdigest(),
            vues[0]["arch_md5"],
        )
        self.assertEqual((8, "<t>é</t>"), (vues[0]["arch_len"], vues[0]["arch_db"]))
        self.assertEqual((0, ""), (vues[1]["arch_len"], vues[1]["arch_db"]))

    def test_save_ecrit_le_releve_sous_son_etiquette(self):
        """Le relevé va dans <dossier>/<étiquette>.json avec la base,
        l'étiquette et le compte des vues."""
        dossier = os.path.join(self.dossier(), "releves")
        psql, _ = psql_releve([{"id": 1, "key": "k", "arch_db": "<t/>"}])
        with mock.patch.object(snapshot, "run_psql", side_effect=psql):
            chemin, texte = self.lancer(snapshot.save, BASE, "avant_13", dossier)
        self.assertEqual(os.path.join(dossier, "avant_13.json"), chemin)
        with open(chemin, encoding="utf-8") as handle:
            contenu = json.load(handle)
        self.assertEqual(
            (BASE, "avant_13", 1),
            (contenu["database"], contenu["label"], contenu["count"]),
        )
        self.assertIn("1 COW view(s) recorded", texte)


class TestLaComparaisonDesReleves(CowCase):
    def releve(self, dossier, nom, vues, label=None):
        chemin = os.path.join(dossier, f"{nom}.json")
        with open(chemin, "w", encoding="utf-8") as handle:
            json.dump(
                {"label": label or nom, "count": len(vues), "views": vues},
                handle,
            )
        return chemin

    def comparer(self, avant, apres):
        dossier = self.dossier()
        return self.lancer(
            snapshot.diff,
            self.releve(dossier, "avant", avant),
            self.releve(dossier, "apres", apres),
        )

    def v(self, view_id, **kw):
        base = {
            "id": view_id,
            "key": f"website.v{view_id}",
            "mode": "primary",
            "inherit_id": None,
            "active": True,
            "arch_md5": "a",
            "arch_len": 10,
        }
        base.update(kw)
        return base

    def test_disparues_apparues_et_modifiees(self):
        """Une vue disparue, une apparue, une clé et une arch réécrites
        sont nommées chacune dans sa rubrique."""
        code, texte = self.comparer(
            [self.v(1), self.v(2), self.v(3)],
            [
                self.v(2, key="website.renamed"),
                self.v(3, arch_md5="b", arch_len=12),
                self.v(4, mode="extension"),
            ],
        )
        self.assertEqual(0, code)
        self.assertIn("1 COW view(s) disappeared", texte)
        self.assertIn("- id=1 website.v1", texte)
        self.assertIn("- id=4 website.v4 (extension)", texte)
        self.assertIn("key: website.v2 -> website.renamed", texte)
        self.assertIn("arch rewritten (10 -> 12 chars)", texte)
        self.assertIn("2 COW view(s) changed", texte)

    def test_une_copie_recreee_sous_un_nouvel_id_n_a_pas_disparu(self):
        """La même clé sur le même site, sous un autre id : recréée, et
        ses changements sont nommés. Seule une clé absente de l'après est
        signalée disparue, en avertissement et non en erreur."""
        code, texte = self.comparer(
            [
                self.v(1, key="x_mod.page", website_id=1),
                self.v(2, key="x_mod.gone", website_id=1),
                self.v(3, key="x_mod.dup", website_id=1),
                self.v(4, key="x_mod.dup", website_id=1),
            ],
            [
                self.v(10, key="x_mod.page", website_id=1, arch_md5="b", arch_len=12),
                self.v(11, key="x_mod.dup", website_id=1),
                self.v(12, key="x_mod.page", website_id=2),
            ],
        )
        self.assertEqual(0, code)
        self.assertIn("⚠️ 1 COW view(s) disappeared", texte)
        self.assertNotIn("❌", texte)
        self.assertIn("- id=2 x_mod.gone", texte)
        self.assertIn("3 COW view(s) recreated under a new id", texte)
        self.assertIn("- id=1 -> id=10 x_mod.page", texte)
        self.assertIn("arch rewritten (10 -> 12 chars)", texte)
        self.assertIn("- id=3 -> id=11 x_mod.dup", texte)
        self.assertIn("- id=4 x_mod.dup (duplicate removed, the key remains)", texte)
        # La même clé sur un autre site est une autre copie : elle apparaît.
        self.assertIn("1 COW view(s) appeared", texte)
        self.assertIn("- id=12 x_mod.page (primary)", texte)

    def test_deux_releves_identiques(self):
        """Rien n'a bougé : une seule ligne verte, aucune rubrique."""
        _code, texte = self.comparer([self.v(1)], [self.v(1)])
        self.assertIn("No change on the website COW views", texte)
        self.assertNotIn("changed", texte.replace("No change", ""))

    @unittest.expectedFailure
    def test_le_passage_au_jsonb_n_est_pas_une_reecriture(self):
        """Défaut : collect empreinte `arch_db::text` sans déballer le jsonb,
        à l'inverse des outils voisins. Entre un relevé en 15.0 (texte) et
        un en 16.0 (jsonb), chaque copie inchangée est déclarée « arch
        rewritten »."""
        arch = "<t t-name='website.demo'/>"
        dossier = self.dossier()
        chemins = []
        for nom, stockee in (
            ("avant", arch),
            ("apres", json.dumps({"en_US": arch})),
        ):
            with mock.patch.object(
                snapshot,
                "run_psql",
                side_effect=psql_releve(
                    [{"id": 1, "key": "website.demo", "arch_db": stockee}]
                )[0],
            ):
                chemins.append(self.lancer(snapshot.save, BASE, nom, dossier)[0])
        _code, texte = self.lancer(snapshot.diff, *chemins)
        self.assertNotIn("arch rewritten", texte)

    def test_main_compare_ou_exige_base_et_etiquette(self):
        """--diff compare deux fichiers ; prendre un relevé sans -d ni -l
        est refusé par argparse."""
        dossier = self.dossier()
        chemin = self.releve(dossier, "seul", [self.v(1)])
        code, texte = self.lancer(snapshot.main, argv=["--diff", chemin, chemin])
        self.assertEqual(0, code)
        self.assertIn("No change", texte)
        with self.assertRaises(SystemExit) as ctx:
            with contextlib.redirect_stderr(io.StringIO()):
                self.lancer(snapshot.main, argv=["-d", BASE])
        self.assertEqual(2, ctx.exception.code)


if __name__ == "__main__":
    unittest.main()
