#!/usr/bin/env python3
# © 2026 TechnoLibre (http://www.technolibre.ca)
# License AGPL-3.0 or later (http://www.gnu.org/licenses/agpl)
"""Deux convertisseurs XML du générateur de code.

`transform_xml_to_code_writer` lit un fichier de données Odoo et écrit un
programme Python qui, exécuté, réimprime ce même XML en le construisant
avec `lxml.builder.E`. Ce que ce fichier protège d'abord : l'ALLER-RETOUR.
Le programme produit s'exécute ici, et le XML qu'il imprime doit redonner
les balises, les attributs et les textes d'origine, commentaire de tête
compris.

`technical/transform_xml_data_website_page_to_controller` lit les
`website.page` d'un fichier de données et en tire une méthode de
contrôleur par page protégée par `groups_id` : une route, un nom de
méthode dérivé de l'URL, et la vue rendue, préfixée du module qui porte
le fichier.

`code_writer` n'est pas installé dans le venv des scripts : un double fidèle
(indentation, `emit`, `render`) le remplace dans sys.modules le temps du
module, pour le convertisseur comme pour le programme qu'il produit. Le
second module appelle `logging.basicConfig` à l'import : l'appel est
neutralisé pour ne pas toucher la journalisation du processus de test.

Hermétique : les fichiers sont écrits dans un répertoire temporaire, la
configuration du projet (`env_var.sh`) n'est jamais lue.
"""

import ast
import contextlib
import importlib
import io
import logging
import os
import shutil
import sys
import tempfile
import textwrap
import types
import unittest
from unittest import mock
from xml.dom import minidom

import black
from lxml import etree

sys.path.append(
    os.path.normpath(os.path.join(os.path.dirname(__file__), ".."))
)

NOM_XML = "script.code_generator.transform_xml_to_code_writer"
NOM_PAGE = "script.code_generator.technical.transform_xml_data_website_page_to_controller"

# Les deux modules, importés par setUpModule.
xml_cw = None
page = None

_PILE = contextlib.ExitStack()


class FauxCodeWriter:
    """Double de `code_writer.CodeWriter` : mêmes signatures, même rendu.

    `indent(dent)` ajoute `dent` espaces (4 par défaut) le temps du bloc ;
    `emit("")` écrit une ligne vide sans indentation ; `render()` joint les
    lignes par des fins de ligne et en ajoute une finale, ou rend "" si
    rien n'a été émis.
    """

    def __init__(self):
        self.cur_indent = 0
        self._buffer = []

    @contextlib.contextmanager
    def indent(self, dent=None):
        delta = 4 if dent is None else dent
        self.cur_indent += delta
        try:
            yield
        finally:
            self.cur_indent -= delta

    def emit(self, s=""):
        assert "\n" not in s, "emit ne prend qu'une ligne"
        self._buffer.append(" " * self.cur_indent + s if s else "")

    def render(self):
        return "\n".join(self._buffer) + "\n" if self._buffer else ""


def setUpModule():
    faux = types.ModuleType("code_writer")
    faux.CodeWriter = FauxCodeWriter
    _PILE.enter_context(mock.patch.dict(sys.modules, {"code_writer": faux}))
    sys.modules.pop(NOM_XML, None)
    sys.modules.pop(NOM_PAGE, None)
    global xml_cw, page
    xml_cw = importlib.import_module(NOM_XML)
    with mock.patch.object(logging, "basicConfig"):
        page = importlib.import_module(NOM_PAGE)


def tearDownModule():
    _PILE.close()


class _AvecDossier(unittest.TestCase):
    """Un répertoire temporaire par test, retiré à la fin."""

    def setUp(self):
        self.dossier = tempfile.mkdtemp(prefix="code_writer_xml_")
        self.addCleanup(shutil.rmtree, self.dossier, True)

    def ecrire(self, chemin_relatif, contenu):
        chemin = os.path.join(self.dossier, chemin_relatif)
        os.makedirs(os.path.dirname(chemin), exist_ok=True)
        with open(chemin, "w", encoding="utf-8") as fichier:
            fichier.write(textwrap.dedent(contenu).lstrip())
        return chemin


# ---------------------------------------------------------------------------
# transform_xml_to_code_writer
# ---------------------------------------------------------------------------


def _premier_element(xml_texte):
    return minidom.parseString(xml_texte).documentElement


def _forme(element):
    """(balise, attributs, texte, enfants) d'un élément lxml, récursivement,
    commentaires exclus et textes débarrassés de leurs blancs."""
    return (
        element.tag,
        dict(element.attrib),
        (element.text or "").strip(),
        [_forme(e) for e in element if isinstance(e.tag, str)],
    )


class TestTransformStringToList(unittest.TestCase):
    def test_retire_les_lignes_vides_et_blanches(self):
        """Les lignes vides ou faites de blancs disparaissent, l'ordre
        des autres est gardé."""
        self.assertEqual(
            xml_cw.transform_string_to_list("a\n\n   \nb\n\t\nc\n"),
            ["a", "b", "c"],
        )

    def test_garde_l_indentation(self):
        """Une ligne utile garde ses blancs de tête : elle est recopiée
        telle quelle dans la docstring du programme produit."""
        self.assertEqual(
            xml_cw.transform_string_to_list("<a>\n\t<b/>\n    <c/>\n</a>"),
            ["<a>", "\t<b/>", "    <c/>", "</a>"],
        )

    def test_chaine_vide(self):
        """Une chaîne vide rend une liste vide."""
        self.assertEqual(xml_cw.transform_string_to_list(""), [])


class TestCodeWriterDeepXml(unittest.TestCase):
    def test_noeud_absent(self):
        """Sans nœud, rien n'est rendu."""
        self.assertIsNone(xml_cw.code_writer_deep_xml(None))

    def test_texte_seul_rendu_tel_quel(self):
        """Un élément dont l'unique enfant est un texte rend ce texte, non
        une liste."""
        noeud = _premier_element('<field name="nom">demo.vue</field>')
        self.assertEqual(xml_cw.code_writer_deep_xml(noeud), "demo.vue")

    def test_element_vide(self):
        """Un élément sans enfant rend une liste vide."""
        noeud = _premier_element('<field name="nom"/>')
        self.assertEqual(xml_cw.code_writer_deep_xml(noeud), [])

    def test_enfants_en_tuples_commentes(self):
        """Chaque enfant élément devient (commentaire, (appel E, valeur)) :
        le commentaire est la première ligne de son XML, l'appel porte la
        balise et le dictionnaire des attributs ; les blancs entre
        éléments sont ignorés."""
        noeud = _premier_element(
            '<record id="demo_a" model="demo.modele">\n'
            '  <field name="nom">Alpha</field>\n'
            '  <field name="vide"/>\n'
            "</record>"
        )
        self.assertEqual(
            xml_cw.code_writer_deep_xml(noeud),
            [
                (
                    '# <field name="nom">Alpha</field>',
                    ("E.field({'name': 'nom'})", "Alpha"),
                ),
                ('# <field name="vide"/>', ("E.field({'name': 'vide'})", [])),
            ],
        )

    def test_imbrication(self):
        """Un petit-enfant apparaît dans la valeur de son parent."""
        noeud = _premier_element("<a><b><c x='1'/></b></a>")
        resultat = xml_cw.code_writer_deep_xml(noeud)
        self.assertEqual(len(resultat), 1)
        commentaire, (appel, valeur) = resultat[0]
        self.assertEqual(commentaire, "# <b>")
        self.assertEqual(appel, "E.b({})")
        self.assertEqual(valeur, [('# <c x="1"/>', ("E.c({'x': '1'})", []))])

    def test_commentaire_interne_ignore(self):
        """Un commentaire XML dans un élément ne produit rien."""
        noeud = _premier_element("<a><!-- note --><b/></a>")
        self.assertEqual(
            xml_cw.code_writer_deep_xml(noeud),
            [("# <b/>", ("E.b({})", []))],
        )


class TestGenerateCode(unittest.TestCase):
    def generer(self, entree):
        generateur = xml_cw.GenerateCode()
        self.assertEqual(generateur.result, "")
        generateur.generate_code(entree)
        return generateur.result

    def test_appel_sans_valeur_ferme_la_parenthese(self):
        """Sans valeur, l'appel est rendu tel quel, parenthèse fermée."""
        self.assertEqual(self.generer(("E.b({})", [])), "E.b({})")

    def test_texte_entre_apostrophes_et_debarrasse_des_blancs(self):
        """Une valeur texte devient un littéral entre apostrophes, sans ses
        blancs de bord, ajouté comme dernier argument."""
        self.assertEqual(
            self.generer(("E.b({'k': 'v'})", "  Alpha \n")),
            "E.b({'k': 'v'}, 'Alpha')",
        )

    def test_liste_separee_par_des_virgules(self):
        """Les éléments d'une liste sont séparés par une virgule, sans
        virgule finale, chacun précédé de son commentaire sur sa ligne."""
        resultat = self.generer(
            [("# un", ("E.a({})", [])), ("# deux", ("E.b({})", "x"))]
        )
        self.assertEqual(resultat, "\n# un\nE.a({}),\n# deux\nE.b({}, 'x')")

    def test_resultat_cumule(self):
        """Deux appels successifs ajoutent au même résultat."""
        generateur = xml_cw.GenerateCode()
        generateur.generate_code(("E.a({})", []))
        generateur.generate_code(("E.b({})", []))
        self.assertEqual(generateur.result, "E.a({})E.b({})")

    def test_sortie_est_une_expression_python(self):
        """Ce que rend un arbre réel est une expression Python valide."""
        noeud = _premier_element(
            "<record id='demo_a'><field name='a'>x</field>"
            "<field name='b'><form><sheet/></form></field></record>"
        )
        resultat = self.generer(xml_cw.code_writer_deep_xml(noeud))
        ast.parse(f"E.record({{}}, {resultat})", mode="eval")


class TestGetConfigXml(unittest.TestCase):
    def setUp(self):
        patcher = mock.patch.object(
            xml_cw.GitTool, "get_project_config", return_value={}
        )
        self.config_projet = patcher.start()
        self.addCleanup(patcher.stop)

    def test_lit_fichier_et_sortie(self):
        """-f et -o sont rendus tels quels ; la configuration du projet
        est consultée."""
        with mock.patch.object(
            sys, "argv", ["prog", "-f", "entree.xml", "-o", "sortie.py"]
        ):
            config = xml_cw.get_config()
        self.assertEqual(config.file, "entree.xml")
        self.assertEqual(config.output, "sortie.py")
        self.config_projet.assert_called_once_with()

    def test_sortie_facultative(self):
        """Sans -o, la sortie vaut None."""
        with mock.patch.object(sys, "argv", ["prog", "--file", "entree.xml"]):
            self.assertIsNone(xml_cw.get_config().output)

    def test_fichier_obligatoire(self):
        """Sans -f, argparse refuse et sort en code 2."""
        with (
            mock.patch.object(sys, "argv", ["prog"]),
            contextlib.redirect_stderr(io.StringIO()),
        ):
            with self.assertRaises(SystemExit) as sortie:
                xml_cw.get_config()
        self.assertEqual(sortie.exception.code, 2)


DONNEES_DEMO = """
<?xml version="1.0" encoding="utf-8"?>
<odoo>
    <!-- Vue de démonstration -->
    <record id="demo_vue" model="ir.ui.view">
        <field name="name">demo.vue</field>
        <field name="arch" type="xml">
            <form string="Demo">
                <sheet><field name="nom"/></sheet>
            </form>
        </field>
    </record>
    <record id="demo_menu" model="ir.ui.menu">
        <field name="name">Menu demo</field>
        <field name="sequence" eval="10"/>
    </record>
</odoo>
"""


class TestMainXml(_AvecDossier):
    def setUp(self):
        super().setUp()
        patcher = mock.patch.object(
            xml_cw.GitTool, "get_project_config", return_value={}
        )
        patcher.start()
        self.addCleanup(patcher.stop)

    def convertir(self, contenu, sortie=None):
        """Lance main() sur `contenu` ; rend le programme produit, lu dans
        `sortie` si elle est donnée, sinon sur la sortie standard."""
        entree = self.ecrire("donnees/demo.xml", contenu)
        argv = ["prog", "-f", entree]
        if sortie:
            argv += ["-o", sortie]
        tampon = io.StringIO()
        with (
            mock.patch.object(sys, "argv", argv),
            contextlib.redirect_stdout(tampon),
        ):
            xml_cw.main()
        if sortie:
            self.assertEqual(tampon.getvalue(), "")
            with open(sortie, encoding="utf-8") as fichier:
                return fichier.read()
        return tampon.getvalue()

    def executer(self, programme):
        """Exécute le programme produit et rend ce qu'il imprime."""
        tampon = io.StringIO()
        with contextlib.redirect_stdout(tampon):
            exec(compile(programme, "<produit>", "exec"), {"__name__": "x"})
        return tampon.getvalue()

    def test_aller_retour(self):
        """Le programme produit réimprime les enregistrements d'origine :
        mêmes balises, attributs et textes, dans le même ordre, sous
        <odoo>."""
        imprime = self.executer(self.convertir(DONNEES_DEMO))
        self.assertTrue(
            imprime.startswith(
                '<?xml version="1.0" encoding="utf-8"?>\n<odoo>'
            )
        )
        self.assertEqual(imprime.rstrip().splitlines()[-1], "</odoo>")
        racine_imprimee = etree.fromstring(imprime.encode("utf-8"))
        racine_origine = etree.fromstring(
            textwrap.dedent(DONNEES_DEMO).lstrip().encode("utf-8")
        )
        self.assertEqual(_forme(racine_imprimee), _forme(racine_origine))

    def test_commentaire_rattache_au_groupe_suivant(self):
        """Le commentaire qui précède un enregistrement est réimprimé juste
        avant lui, et une seule fois."""
        imprime = self.executer(self.convertir(DONNEES_DEMO))
        self.assertEqual(imprime.count("<!-- Vue de démonstration -->"), 1)
        racine = etree.fromstring(imprime.encode("utf-8"))
        enfants = list(racine)
        self.assertIsInstance(enfants[0], etree._Comment)
        self.assertEqual(enfants[0].text.strip(), "Vue de démonstration")
        self.assertEqual(enfants[1].get("id"), "demo_vue")
        self.assertEqual(enfants[2].get("id"), "demo_menu")

    def test_docstring_reprend_le_xml(self):
        """Chaque fonction produite porte en docstring le XML de son
        enregistrement, sans ligne vide."""
        programme = self.convertir(DONNEES_DEMO)
        arbre = ast.parse(programme)
        fonctions = [n for n in arbre.body if isinstance(n, ast.FunctionDef)]
        self.assertEqual(len(fonctions), 2)
        doc = ast.get_docstring(fonctions[1], clean=False)
        self.assertIn('<record id="demo_menu" model="ir.ui.menu">', doc)
        self.assertIn('<field name="sequence" eval="10"/>', doc)
        self.assertNotIn("\n\n", doc.strip("\n"))

    def test_ecrit_dans_le_fichier_de_sortie(self):
        """Avec -o, le programme va dans le fichier et rien n'est imprimé ;
        il est identique à celui imprimé sans -o, moins la fin de ligne
        qu'ajoute print."""
        sortie = os.path.join(self.dossier, "produit.py")
        dans_fichier = self.convertir(DONNEES_DEMO, sortie=sortie)
        self.assertEqual(dans_fichier + "\n", self.convertir(DONNEES_DEMO))
        self.assertTrue(
            dans_fichier.startswith("from lxml.builder import E\n")
        )

    def test_sans_odoo_seuls_les_cadres(self):
        """Sans balise <odoo>, le programme n'imprime que l'en-tête et le
        cadre vide."""
        imprime = self.executer(
            self.convertir('<?xml version="1.0"?>\n<autre><a/></autre>\n')
        )
        self.assertEqual(
            imprime,
            '<?xml version="1.0" encoding="utf-8"?>\n<odoo>\n</odoo>\n',
        )

    def test_xml_invalide_leve(self):
        """Un XML mal formé lève l'erreur de l'analyseur ; aucun fichier de
        sortie n'est écrit."""
        sortie = os.path.join(self.dossier, "produit.py")
        with self.assertRaises(Exception) as erreur:
            self.convertir("<odoo><record></odoo>\n", sortie=sortie)
        self.assertEqual(type(erreur.exception).__name__, "ExpatError")
        self.assertFalse(os.path.exists(sortie))

    def test_apostrophe_dans_un_texte(self):
        """Un texte est rendu en littéral Python échappé : « L'exemple »
        donne un programme valide, qui réimprime le texte intact. Le
        français porte des apostrophes partout."""
        imprime = self.executer(
            self.convertir(
                '<odoo><record id="demo_a" model="demo.modele">'
                '<field name="nom">L\'exemple</field></record></odoo>\n'
            )
        )
        racine = etree.fromstring(imprime.encode("utf-8"))
        self.assertEqual(racine.find("record/field").text, "L'exemple")

    def test_texte_mele_aux_elements(self):
        """Dans un élément qui a aussi des enfants, le texte est gardé à sa
        place, blancs compris : un gabarit QWeb comme
        « <p>Bonjour <b>demo</b> fin</p> » revient identique."""
        imprime = self.executer(
            self.convertir(
                '<odoo><template id="demo_t"><p>Bonjour <b>demo</b> fin</p>'
                "</template></odoo>\n"
            )
        )
        self.assertIn("<p>Bonjour <b>demo</b> fin</p>", imprime)

    def test_un_espace_entre_deux_elements_en_ligne_est_garde(self):
        """Seule l'indentation, un blanc qui porte un retour à la ligne, est
        retirée : l'espace entre deux éléments en ligne et l'espace
        insécable sont du texte."""
        imprime = self.executer(
            self.convertir(
                '<odoo><template id="demo_t">'
                "<p><b>un</b> <i>deux</i>\u00a0<u>trois</u></p>"
                "</template></odoo>\n"
            )
        )
        racine = etree.fromstring(imprime.encode("utf-8"))
        p = racine.find(".//p")
        self.assertEqual(p.find("b").tail, " ")
        self.assertEqual(p.find("i").tail, "\u00a0")


class TestAddLine(unittest.TestCase):
    def setUp(self):
        self.cw = FauxCodeWriter()

    def test_ligne_vide(self):
        """Une indentation -1 émet une ligne vide et rend 0."""
        self.assertEqual(xml_cw.add_line(self.cw, "x", 1, -1, 0, 0, 0), 0)
        self.assertEqual(self.cw.render(), 'cw.emit("")\n')

    def test_niveau_zero(self):
        """Au niveau 0, la ligne est émise sans bloc d'indentation."""
        self.assertEqual(xml_cw.add_line(self.cw, "a = 1", 1, 0, 0, 0, 0), 0)
        self.assertEqual(self.cw.render(), 'cw.emit("a = 1")\n')

    def test_niveau_un_ouvre_un_bloc(self):
        """Au niveau 1, partant d'une autre indentation initiale, un bloc
        `with cw.indent():` s'ouvre et la ligne y est émise."""
        xml_cw.add_line(self.cw, "a = 1", 1, 1, 1, 0, 0)
        self.assertEqual(
            self.cw.render(),
            'with cw.indent():\n    cw.emit("a = 1")\n',
        )

    def test_niveau_un_avec_espaces_supplementaires(self):
        """Des espaces en plus élargissent le bloc de 4 + nb_space."""
        xml_cw.add_line(self.cw, "a", 1, 1, 1, 0, 2)
        self.assertEqual(
            self.cw.render().splitlines()[0], "with cw.indent(6):"
        )

    def test_niveau_un_meme_bloc(self):
        """Au niveau 1 déjà ouvert, la ligne est émise sans rouvrir de
        bloc."""
        xml_cw.add_line(self.cw, "a", 1, 1, 1, 1, 0)
        self.assertEqual(self.cw.render(), '    cw.emit("a")\n')

    def test_trop_d_indentation(self):
        """Au-delà de 19 niveaux, le script s'arrête en code -1."""
        with contextlib.redirect_stdout(io.StringIO()) as sortie:
            with self.assertRaises(SystemExit) as arret:
                xml_cw.add_line(self.cw, "a", 1, 20, 20, 0, 0)
        self.assertEqual(arret.exception.code, -1)
        self.assertIn("19", sortie.getvalue())
        self.assertEqual(self.cw.render(), "")

    @unittest.expectedFailure
    def test_niveau_deux_emet_la_ligne(self):
        """DÉFAUT : au niveau 2, seul `with cw.indent():` est émis, la
        ligne elle-même jamais. La fonction est inachevée (aucun appelant
        dans le dépôt)."""
        xml_cw.add_line(self.cw, "a = 1", 1, 2, 2, 0, 0)
        self.assertIn('cw.emit("a = 1")', self.cw.render())


# ---------------------------------------------------------------------------
# technical/transform_xml_data_website_page_to_controller
# ---------------------------------------------------------------------------


def _page(identifiant, url, vue, groupes=True):
    groupe = (
        '<field name="groups_id" eval="[(4, ref(\'base.group_user\'))]"/>'
        if groupes
        else ""
    )
    return (
        f'<record id="{identifiant}" model="website.page">'
        f'<field name="url">{url}</field>'
        f'<field name="view_id" ref="{vue}"/>'
        f"{groupe}</record>"
    )


class TestGetModuleName(_AvecDossier):
    def test_dossier_du_manifeste_le_plus_proche(self):
        """Le module est le premier dossier parent qui porte un
        __manifest__.py, même plusieurs niveaux au-dessus du fichier."""
        self.ecrire("demo_module/__manifest__.py", "{}\n")
        fichier = self.ecrire("demo_module/data/pages/demo.xml", "<odoo/>\n")
        self.assertEqual(page.get_module_name(fichier), "demo_module")

    def test_manifeste_imbrique_gagne(self):
        """Un manifeste plus proche l'emporte sur un manifeste plus haut."""
        self.ecrire("demo_parent/__manifest__.py", "{}\n")
        self.ecrire("demo_parent/demo_enfant/__manifest__.py", "{}\n")
        fichier = self.ecrire(
            "demo_parent/demo_enfant/data/demo.xml", "<odoo/>\n"
        )
        self.assertEqual(page.get_module_name(fichier), "demo_enfant")

    def test_sans_manifeste(self):
        """Sans manifeste jusqu'à la racine, FileNotFoundError nomme le
        fichier."""
        fichier = self.ecrire("hors_module/demo.xml", "<odoo/>\n")
        with mock.patch.object(
            page.os.path,
            "isfile",
            side_effect=lambda p: not p.endswith("__manifest__.py"),
        ):
            with self.assertRaises(FileNotFoundError) as erreur:
                page.get_module_name(fichier)
        self.assertIn(fichier, str(erreur.exception))


class TestGetValueFromField(unittest.TestCase):
    CHAMPS = [
        {"@name": "url", "#text": "/demo"},
        {"@name": "view_id", "@ref": "demo_vue"},
        {"@name": "url", "#text": "/autre"},
    ]

    def test_premier_champ_correspondant(self):
        """Rend l'attribut demandé du PREMIER champ qui correspond."""
        self.assertEqual(
            page.get_value_from_field(
                self.CHAMPS, "@name", "url", "r", "#text"
            ),
            "/demo",
        )
        self.assertEqual(
            page.get_value_from_field(
                self.CHAMPS, "@name", "view_id", "r", "@ref"
            ),
            "demo_vue",
        )

    def test_attribut_absent(self):
        """Un champ trouvé sans l'attribut demandé rend None."""
        self.assertIsNone(
            page.get_value_from_field(self.CHAMPS, "@name", "url", "r", "@ref")
        )

    def test_champ_absent(self):
        """Un champ absent lève ValueError, qui nomme le champ et
        l'enregistrement."""
        with self.assertRaises(ValueError) as erreur:
            page.get_value_from_field(
                self.CHAMPS, "@name", "groups_id", "demo_page", "@eval"
            )
        message = str(erreur.exception)
        self.assertIn("groups_id", message)
        self.assertIn("demo_page", message)

    def test_message_du_champ_absent(self):
        """Le message cite la balise manquante en XML bien formé, la valeur
        entre deux apostrophes."""
        with self.assertRaises(ValueError) as erreur:
            page.get_value_from_field(
                self.CHAMPS, "@name", "groups_id", "demo_page", "@eval"
            )
        self.assertEqual(
            str(erreur.exception),
            "Missing <field name='groups_id'/> from record demo_page",
        )


class TestGetConfigPage(_AvecDossier):
    def test_source_existante(self):
        """--source vers un fichier existant est rendue telle quelle."""
        fichier = self.ecrire("demo.xml", "<odoo/>\n")
        with mock.patch.object(sys, "argv", ["prog", "--source", fichier]):
            self.assertEqual(page.get_config().source, fichier)

    def test_source_inexistante(self):
        """--source vers un fichier absent est refusée."""
        absent = os.path.join(self.dossier, "absent.xml")
        with mock.patch.object(sys, "argv", ["prog", "--source", absent]):
            with self.assertRaisesRegex(Exception, "--source"):
                page.get_config()

    def test_source_obligatoire(self):
        """Sans --source, argparse refuse et sort en code 2."""
        with (
            mock.patch.object(sys, "argv", ["prog"]),
            contextlib.redirect_stderr(io.StringIO()),
        ):
            with self.assertRaises(SystemExit) as sortie:
                page.get_config()
        self.assertEqual(sortie.exception.code, 2)


class TestMainPage(_AvecDossier):
    def setUp(self):
        super().setUp()
        self.ecrire("demo_site/__manifest__.py", "{}\n")

    def lancer(self, corps):
        """Écrit `corps` dans un fichier de données du module demo_site,
        lance main() et rend (code, sortie)."""
        source = self.ecrire("demo_site/data/website_page.xml", corps)
        tampon = io.StringIO()
        with (
            mock.patch.object(sys, "argv", ["prog", "--source", source]),
            contextlib.redirect_stdout(tampon),
        ):
            code = page.main()
        return code, tampon.getvalue()

    def methodes(self, sortie):
        """Les fonctions de la sortie, par nom, analysées par ast."""
        arbre = ast.parse(sortie)
        return {
            n.name: n for n in arbre.body if isinstance(n, ast.FunctionDef)
        }

    def test_une_methode_par_page_protegee(self):
        """Chaque page qui porte groups_id donne une méthode routée sur son
        URL, nommée d'après l'URL, qui rend la vue préfixée du module ;
        une page sans groups_id est ignorée."""
        code, sortie = self.lancer(
            "<odoo><data>"
            + _page("demo_p1", "/demo-page/sous-page", "demo_vue_1")
            + _page("demo_p2", "/publique", "demo_vue_2", groupes=False)
            + _page("demo_p3", "/autre", "demo_vue_3")
            + "</data></odoo>\n"
        )
        self.assertEqual(code, 0)
        methodes = self.methodes(sortie)
        self.assertEqual(
            sorted(methodes), ["get_autre", "get_demo_page_sous_page"]
        )
        methode = methodes["get_demo_page_sous_page"]
        decorateur = methode.decorator_list[0]
        self.assertEqual(ast.unparse(decorateur.func), "http.route")
        self.assertEqual(
            ast.literal_eval(decorateur.args[0]), ["/demo-page/sous-page"]
        )
        options = {
            k.arg: ast.literal_eval(k.value) for k in decorateur.keywords
        }
        self.assertEqual(
            options, {"type": "http", "auth": "user", "website": True}
        )
        self.assertIn(
            "request.env.ref('demo_site.demo_vue_1').render()",
            ast.unparse(methode.body[0]),
        )
        self.assertEqual([a.arg for a in methode.args.args], ["self"])
        self.assertEqual(methode.args.kwarg.arg, "kw")

    def test_sortie_formatee_par_black(self):
        """La sortie est déjà au format black : le reformater n'y change
        rien."""
        _code, sortie = self.lancer(
            "<odoo><data>"
            + _page("demo_p1", "/demo", "demo_vue_1")
            + "</data></odoo>\n"
        )
        corps = sortie[:-1]  # print ajoute une fin de ligne
        self.assertEqual(black.format_str(corps, mode=black.Mode()), corps)

    def test_enregistrement_unique(self):
        """Un seul <record> (pas une liste pour xmltodict) est traité."""
        _code, sortie = self.lancer(
            "<odoo><data>"
            + _page("demo_p1", "/seule", "demo_vue")
            + "</data></odoo>\n"
        )
        self.assertEqual(list(self.methodes(sortie)), ["get_seule"])

    def test_champ_unique_ignore(self):
        """Un <record> d'un seul champ (pas une liste) est lu sans erreur,
        puis ignoré faute de groups_id."""
        code, sortie = self.lancer(
            '<odoo><data><record id="demo_p" model="website.page">'
            '<field name="url">/demo</field></record></data></odoo>\n'
        )
        self.assertEqual(code, 0)
        self.assertEqual(self.methodes(sortie), {})

    def test_url_manquante(self):
        """Une page protégée sans url lève ValueError qui nomme
        l'enregistrement."""
        with self.assertRaisesRegex(ValueError, "demo_sans_url"):
            self.lancer(
                '<odoo><data><record id="demo_sans_url" model="website.page">'
                '<field name="groups_id" eval="[]"/>'
                '<field name="view_id" ref="demo_vue"/>'
                "</record></data></odoo>\n"
            )

    def test_structure_manquante(self):
        """Il faut <odoo>, puis <data>, puis <record> : chaque absence lève
        ValueError qui nomme la balise."""
        cas = {
            "<odoo>": "<autre><data/></autre>\n",
            "<data>": "<odoo><template id='demo_t'/></odoo>\n",
            "<record>": "<odoo><data><template id='demo_t'/></data></odoo>\n",
        }
        for balise, corps in cas.items():
            with self.subTest(balise=balise):
                with self.assertRaisesRegex(ValueError, balise):
                    self.lancer(corps)

    def test_plusieurs_blocs_data(self):
        """Deux blocs <data> (par exemple l'un en noupdate), qui font de
        `odoo.data` une liste, sont lus tous les deux : chacun donne ses
        pages."""
        _code, sortie = self.lancer(
            "<odoo><data>"
            + _page("demo_p1", "/un", "demo_vue_1")
            + '</data><data noupdate="1">'
            + _page("demo_p2", "/deux", "demo_vue_2")
            + "</data></odoo>\n"
        )
        self.assertEqual(sorted(self.methodes(sortie)), ["get_deux", "get_un"])

    def test_un_bloc_data_vide_parmi_d_autres(self):
        """Un bloc <data/> vide à côté d'un autre est ignoré ; s'ils sont
        tous vides, l'absence de <record> est signalée."""
        _code, sortie = self.lancer(
            "<odoo><data/><data>"
            + _page("demo_p1", "/un", "demo_vue_1")
            + "</data></odoo>\n"
        )
        self.assertEqual(list(self.methodes(sortie)), ["get_un"])
        with self.assertRaisesRegex(ValueError, "<record>"):
            self.lancer("<odoo><data/><data/></odoo>\n")


if __name__ == "__main__":
    unittest.main()
