#!/usr/bin/env python3
# © 2026 TechnoLibre (http://www.technolibre.ca)
# License AGPL-3.0 or later (http://www.gnu.org/licenses/agpl)

"""Le transformateur Python → CodeWriter, éprouvé par l'aller-retour.

`script/code_generator/transform_python_to_code_writer.py` lit un fichier
Python et écrit un GÉNÉRATEUR : un script qui, exécuté, réimprime le
fichier d'origine à travers des `cw.emit(...)` et des `with cw.indent():`.
La seule propriété qui compte est donc l'aller-retour : exécuter le
générateur rend le texte d'entrée, caractère pour caractère. Ce fichier
transforme de petites sources écrites dans un répertoire temporaire,
exécute le générateur produit, et compare.

Le module importe `code_writer`, une bibliothèque installée dans les venvs
Odoo mais absente de `.venv.erplibre`. Une doublure fidèle à son API
(`emit`, `emit_raw`, `indent`, `render`) est posée dans `sys.modules`
pour la durée du module, par setUpModule : le transformateur ET le
générateur qu'il produit l'importent.

La vérification de syntaxe par `python -m tabnanny` passe par
`subprocess.run`, remplacé par une doublure : aucun processus n'est lancé.
"""

import contextlib
import importlib.util
import io
import os
import shlex
import shutil
import sys
import tempfile
import types
import unittest
from pathlib import Path
from unittest import mock

RACINE = Path(__file__).resolve().parent.parent
CIBLE = (
    RACINE / "script" / "code_generator" / "transform_python_to_code_writer.py"
)

#: Le module sous test, chargé par setUpModule.
tp = None
_PILE = contextlib.ExitStack()


class FauxCodeWriter:
    """Doublure de `code_writer.CodeWriter` (1.3.x), réduite à ce que le
    transformateur et ses générateurs appellent.

    `render` joint le tampon par des sauts de ligne et en ajoute un final ;
    `emit` préfixe l'indentation courante et refuse un saut de ligne ;
    `emit_raw` exige un saut de ligne final et découpe en lignes ;
    `indent(n)` décale de n espaces, 4 par défaut, le temps du bloc."""

    def __init__(self):
        self.cur_indent = 0
        self._buffer = []

    def render(self):
        if self._buffer:
            return "\n".join(self._buffer) + "\n"
        return ""

    @contextlib.contextmanager
    def indent(self, dent=None):
        assert dent is None or dent >= 0
        delta = 4 if dent is None else dent
        self.cur_indent += delta
        yield
        self.cur_indent -= delta

    def emit(self, s=""):
        assert "\n" not in s, "emit refuse un saut de ligne"
        if s:
            self.emit_raw(" " * self.cur_indent + s + "\n")
        else:
            self.emit_raw("\n")

    def emit_raw(self, s):
        if s and s[-1] != "\n":
            raise AssertionError("emit_raw exige un saut de ligne final")
        self._buffer.extend(s.splitlines())


def setUpModule():
    global tp
    faux = types.ModuleType("code_writer")
    faux.CodeWriter = FauxCodeWriter
    _PILE.enter_context(mock.patch.dict(sys.modules, {"code_writer": faux}))
    spec = importlib.util.spec_from_file_location(
        "transform_python_to_code_writer_sous_test", CIBLE
    )
    tp = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(tp)


def tearDownModule():
    _PILE.close()


def imbrication(profondeur, retour):
    """Une source de `profondeur` `if` imbriqués, puis une ligne qui
    revient au niveau `retour`."""
    lignes = ["    " * i + f"if v{i}:\n" for i in range(profondeur)]
    lignes.append("    " * profondeur + "pass\n")
    lignes.append("    " * retour + "fin = 2\n")
    return "".join(lignes)


def saut(depart, arrivee):
    """Des `if` imbriqués un niveau à la fois jusqu'à `depart`, puis un
    appel dont l'argument, au niveau `arrivee`, saute plusieurs niveaux
    d'un coup, comme une ligne de continuation."""
    lignes = ["    " * i + f"if v{i}:\n" for i in range(depart)]
    lignes.append("    " * depart + "a = g(\n")
    lignes.append("    " * arrivee + "b,\n")
    lignes.append("    " * depart + ")\n")
    return "".join(lignes)


class CasTransformation(unittest.TestCase):
    """Transforme une source écrite dans un répertoire temporaire, et
    rejoue le générateur produit."""

    def setUp(self):
        self.dossier = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.dossier, ignore_errors=True)

    def ecrire(self, source, nom="entree_demo.py"):
        chemin = os.path.join(self.dossier, nom)
        with open(chemin, "w", encoding="utf-8") as fichier:
            fichier.write(source)
        return chemin

    def lancer_main(self, argv, verdict_tabnanny=""):
        """Lance main() avec `argv` ; rend (stdout, doublure de subprocess).

        `verdict_tabnanny` est ce que tabnanny écrit : vide, il accepte.
        Le stdout reste lisible dans self.stdout quand main() s'arrête."""
        faux_subprocess = mock.Mock()
        faux_subprocess.run.return_value = mock.Mock(
            stdout=verdict_tabnanny, stderr=""
        )
        self.stdout = io.StringIO()
        with (
            mock.patch.object(sys, "argv", ["transform"] + argv),
            mock.patch.object(tp, "subprocess", faux_subprocess),
            contextlib.redirect_stdout(self.stdout),
        ):
            tp.main()
        return self.stdout.getvalue(), faux_subprocess

    def generateur(self, source):
        """Le texte du générateur que main() écrit pour `source`."""
        entree = self.ecrire(source)
        produit = os.path.join(self.dossier, "generateur_demo.py")
        self.lancer_main(["-f", entree, "-o", produit])
        with open(produit, encoding="utf-8") as fichier:
            return fichier.read()

    @staticmethod
    def rejouer(generateur):
        """Ce que le générateur imprime quand on l'exécute."""
        sortie = io.StringIO()
        with contextlib.redirect_stdout(sortie):
            exec(compile(generateur, "<generateur>", "exec"), {})
        return sortie.getvalue()

    def aller_retour(self, source):
        return self.rejouer(self.generateur(source))


class TestCountSpaceTab(unittest.TestCase):
    """count_space_tab compte l'indentation en tabulations de 4 espaces,
    plus le reste d'espaces ; une ligne vide rend (-1, 0)."""

    def test_counts_groups_of_four_spaces_and_the_remainder(self):
        cas = {
            "x = 1\n": (0, 0),
            "    x\n": (1, 0),
            "      x\n": (1, 2),
            "        x\n": (2, 0),
            "   x\n": (0, 3),
        }
        for ligne, attendu in cas.items():
            with self.subTest(ligne=ligne):
                self.assertEqual(tp.count_space_tab(ligne), attendu)

    def test_a_tab_counts_as_one_level(self):
        self.assertEqual(tp.count_space_tab("\tx\n"), (1, 0))
        self.assertEqual(tp.count_space_tab("\t\t  x\n"), (2, 2))

    def test_blank_and_whitespace_only_lines_are_marked_minus_one(self):
        for ligne in ("\n", "\r", "\r\n", "        \n", "\t\n"):
            with self.subTest(ligne=ligne):
                self.assertEqual(tp.count_space_tab(ligne), (-1, 0))

    def test_counting_stops_at_the_first_visible_character(self):
        self.assertEqual(tp.count_space_tab("x    y\n"), (0, 0))
        self.assertEqual(tp.count_space_tab("    x    \n"), (1, 0))

    def test_a_last_line_of_spaces_without_newline_counts_its_levels(self):
        # Sans saut de ligne, rien ne marque la ligne comme vide.
        self.assertEqual(tp.count_space_tab("      "), (1, 2))

    def test_group_space_sets_the_width_of_a_level(self):
        self.assertEqual(tp.count_space_tab("    x", group_space=2), (2, 0))
        self.assertEqual(tp.count_space_tab("     x", group_space=2), (2, 1))


class TestAddLine(unittest.TestCase):
    """add_line écrit, dans le générateur, l'instruction qui réémet une
    ligne, et rend le niveau d'indentation atteint."""

    def setUp(self):
        self.cw = FauxCodeWriter()

    def test_a_top_level_line_is_emitted_as_is(self):
        niveau = tp.add_line(self.cw, "x = 1", 1, 0, 0, 0, 0)
        self.assertEqual(niveau, 0)
        self.assertEqual(self.cw.render(), 'cw.emit("x = 1")\n')

    def test_a_blank_line_at_top_level_emits_an_empty_emit(self):
        niveau = tp.add_line(self.cw, "", 1, -1, 0, 0, 0)
        self.assertEqual(niveau, 0)
        self.assertEqual(self.cw.render(), "cw.emit()\n")

    def test_a_blank_line_inside_a_block_keeps_the_current_level(self):
        # Le niveau courant est rendu tel quel : la ligne suivante du
        # bloc ne rouvre pas de `with`.
        niveau = tp.add_line(self.cw, "", 5, -1, 2, 2, 0)
        self.assertEqual(niveau, 2)
        self.assertEqual(self.cw.render(), "        cw.emit()\n")

    def test_entering_a_block_opens_a_with_indent(self):
        niveau = tp.add_line(self.cw, "return x", 2, 1, 0, 0, 0)
        self.assertEqual(niveau, 1)
        self.assertEqual(
            self.cw.render(),
            'with cw.indent():\n    cw.emit("return x")\n',
        )

    def test_extra_spaces_widen_the_opened_indent(self):
        tp.add_line(self.cw, "1,", 2, 1, 0, 0, 2)
        self.assertEqual(
            self.cw.render(), 'with cw.indent(6):\n    cw.emit("1,")\n'
        )

    def test_returning_to_an_outer_level_opens_no_block(self):
        niveau = tp.add_line(self.cw, "fin = 2", 9, 1, 3, 3, 0)
        self.assertEqual(niveau, 1)
        self.assertNotIn("with", self.cw.render())

    def test_more_than_nineteen_levels_is_refused(self):
        sortie = io.StringIO()
        with (
            contextlib.redirect_stdout(sortie),
            self.assertRaises(SystemExit) as arret,
        ):
            tp.add_line(self.cw, "x", 1, 20, 19, 19, 0)
        self.assertEqual(arret.exception.code, -1)
        self.assertIn("19", sortie.getvalue())
        self.assertEqual(self.cw.render(), "")


class TestAllerRetour(CasTransformation):
    """Exécuter le générateur réimprime la source d'origine."""

    def test_a_flat_module_comes_back_identical(self):
        source = 'import os\n\nNOM = "demo_base"\nx = 1\n'
        self.assertEqual(self.aller_retour(source), source)

    def test_quotes_and_backslashes_survive_the_escaping(self):
        source = "a = '\"'\nb = \"\\\\n\"\nc = \"tab\\t\" + 'x'\nd = r'\\d+'\n"
        self.assertEqual(self.aller_retour(source), source)

    def test_triple_quotes_come_back_and_leave_no_placeholder(self):
        source = 'def f():\n    """Résumé."""\n    return """a\nb"""\n'
        generateur = self.generateur(source)
        self.assertNotIn('"""', generateur.split("print(")[0])
        self.assertEqual(self.rejouer(generateur), source)

    def test_nested_blocks_and_multi_level_dedent_come_back(self):
        source = (
            "class Demo:\n"
            "    def f(self, x):\n"
            "        if x:\n"
            "            for i in x:\n"
            "                yield i\n"
            "        return None\n"
            "\n"
            "\n"
            "demo = Demo()\n"
        )
        self.assertEqual(self.aller_retour(source), source)

    def test_blank_lines_inside_a_block_come_back(self):
        source = "def f():\n    a = 1\n\n\n    return a\n"
        self.assertEqual(self.aller_retour(source), source)

    def test_a_continuation_line_keeps_its_extra_spaces(self):
        source = "def f():\n    x = g(\n          1)\n    y = 2\n"
        self.assertEqual(self.aller_retour(source), source)
        source = "x = g(\n      1,\n)\n"
        self.assertEqual(self.aller_retour(source), source)

    def test_the_final_newline_is_kept_or_left_out_like_the_source(self):
        for source in ("x = 1\ny = 2\n", "x = 1\ny = 2", "x = 1\n\n"):
            with self.subTest(source=source):
                self.assertEqual(self.aller_retour(source), source)

    def test_every_depth_up_to_nineteen_comes_back(self):
        for profondeur in range(1, 20):
            for retour in (0, profondeur // 2, profondeur - 1, profondeur):
                source = imbrication(profondeur, retour)
                with self.subTest(profondeur=profondeur, retour=retour):
                    self.assertEqual(self.aller_retour(source), source)

    def test_a_two_level_jump_comes_back_at_the_supported_depths(self):
        # Les profondeurs 14, 15, 18 et 19 sont éprouvées par
        # TestDefautsConnus.
        for arrivee in sorted(set(range(2, 20)) - {14, 15, 18, 19}):
            source = saut(arrivee - 2, arrivee)
            with self.subTest(arrivee=arrivee):
                self.assertEqual(self.aller_retour(source), source)

    def test_a_tab_is_rewritten_as_four_spaces(self):
        self.assertEqual(
            self.aller_retour("def f():\n\treturn 1\n"),
            "def f():\n    return 1\n",
        )

    def test_trailing_whitespace_is_dropped(self):
        self.assertEqual(
            self.aller_retour("if a:\n    b = 1   \n    \n    c = 2\n"),
            "if a:\n    b = 1\n\n    c = 2\n",
        )


class TestMain(CasTransformation):
    """main() : la vérification tabnanny, puis l'écriture du générateur."""

    def test_the_generator_starts_by_building_its_code_writer(self):
        generateur = self.generateur("x = 1\n")
        self.assertEqual(
            generateur.splitlines()[:3],
            [
                "from code_writer import CodeWriter",
                "cw = CodeWriter()",
                'cw.emit("x = 1")',
            ],
        )
        self.assertTrue(generateur.splitlines()[-1].startswith("print("))

    def test_without_output_the_generator_is_printed(self):
        entree = self.ecrire("x = 1\n")
        sortie, _ = self.lancer_main(["-f", entree])
        self.assertIn('cw.emit("x = 1")', sortie)
        self.assertEqual(self.rejouer(sortie), "x = 1\n")

    def test_with_output_nothing_is_printed(self):
        entree = self.ecrire("x = 1\n")
        produit = os.path.join(self.dossier, "generateur_demo.py")
        sortie, _ = self.lancer_main(["-f", entree, "-o", produit])
        self.assertEqual(sortie, "")
        self.assertTrue(os.path.isfile(produit))

    def test_the_file_is_checked_by_tabnanny_first(self):
        entree = self.ecrire("x = 1\n")
        _, faux_subprocess = self.lancer_main(["-f", entree])
        commande = faux_subprocess.run.call_args.args[0]
        self.assertIn("-m tabnanny", commande)
        self.assertTrue(commande.endswith(entree))

    def test_a_tabnanny_complaint_stops_before_writing(self):
        entree = self.ecrire("if a:\n\t    b = 1\n")
        produit = os.path.join(self.dossier, "generateur_demo.py")
        plainte = f"{entree} 2 '\\t    b = 1\\n'\n"
        with self.assertRaises(SystemExit) as arret:
            self.lancer_main(
                ["-f", entree, "-o", produit], verdict_tabnanny=plainte
            )
        self.assertEqual(arret.exception.code, 1)
        self.assertFalse(os.path.exists(produit))

    def test_the_complaint_is_shown_to_the_user(self):
        entree = self.ecrire("x = 1\n")
        with self.assertRaises(SystemExit):
            self.lancer_main(
                ["-f", entree], verdict_tabnanny="retrait ambigu inventé\n"
            )
        self.assertIn("retrait ambigu inventé", self.stdout.getvalue())

    def test_the_file_option_is_required(self):
        with (
            mock.patch.object(sys, "argv", ["transform"]),
            contextlib.redirect_stderr(io.StringIO()),
            self.assertRaises(SystemExit) as arret,
        ):
            tp.get_config()
        self.assertEqual(arret.exception.code, 2)


class TestDefautsConnus(CasTransformation):
    """Bords du transformateur : sous-indentation, saut de plusieurs
    niveaux, fichier vide, chemin qui contient une espace."""

    def test_sub_indentation_on_the_same_level_is_kept(self):
        """Au niveau ≥ 1, une ligne garde ses espaces en surplus d'un
        multiple de 4, qu'elle reste au niveau de la précédente (texte
        décalé dans une docstring) ou qu'elle y revienne par une
        désindentation ; la ligne suivante sans surplus revient au
        multiple de 4."""
        source = (
            "def f():\n"
            '    """Résumé.\n'
            "\n"
            "    Exemple :\n"
            "      valeur_decalee\n"
            '    """\n'
        )
        self.assertEqual(self.aller_retour(source), source)
        source = (
            "def f():\n"
            "    x = g(\n"
            "          1,\n"
            "          2,\n"
            "        h(\n"
            "            3),\n"
            "      4)\n"
            "    return x\n"
        )
        self.assertEqual(self.aller_retour(source), source)

    def test_extra_spaces_at_top_level_are_kept(self):
        """Au niveau 0, une continuation indentée de moins de 4 espaces
        garde ses espaces, et la ligne suivante revient à la marge."""
        source = "x = (\n  1)\ny = 2\n"
        self.assertEqual(self.aller_retour(source), source)

    def test_a_block_under_extra_spaces_adds_only_its_own(self):
        """Un niveau ouvert sous une ligne qui porte des espaces en
        surplus garde le retrait de la source : son bloc ne rajoute pas
        le surplus de son parent."""
        for source in (
            "x = f(\n      a(\n          b))\n",
            'def f():\n    """Résumé.\n\n      décalé\n'
            '          plus_decale\n    """\n',
        ):
            with self.subTest(source=source):
                self.assertEqual(self.aller_retour(source), source)

    def verifier_saut(self, arrivee):
        """Une ligne qui arrive de deux niveaux plus haut ouvre un seul
        `with cw.indent():` par niveau traversé, et le générateur compile.
        Une méthode par profondeur : chacune nomme la sienne en échec."""
        source = saut(arrivee - 2, arrivee)
        self.assertEqual(self.aller_retour(source), source)

    def test_a_two_level_jump_to_depth_14_compiles(self):
        """Voir verifier_saut."""
        self.verifier_saut(14)

    def test_a_two_level_jump_to_depth_15_compiles(self):
        """Voir verifier_saut."""
        self.verifier_saut(15)

    def test_a_two_level_jump_to_depth_18_compiles(self):
        """Voir verifier_saut."""
        self.verifier_saut(18)

    def test_a_two_level_jump_to_depth_19_compiles(self):
        """Voir verifier_saut."""
        self.verifier_saut(19)

    def test_an_empty_file_gives_an_empty_generator_output(self):
        """Un fichier vide produit un générateur qui n'imprime rien, pas
        même un saut de ligne."""
        self.assertEqual(self.aller_retour(""), "")

    def test_a_path_with_a_space_reaches_tabnanny_as_one_argument(self):
        """La commande tabnanny, passée au shell, cite le chemin : un
        chemin qui contient une espace arrive en un seul argument. Elle
        lance l'interpréteur courant, et non le `python` du PATH."""
        entree = self.ecrire("x = 1\n", nom="dossier demo.py")
        _, faux_subprocess = self.lancer_main(["-f", entree])
        commande = faux_subprocess.run.call_args.args[0]
        self.assertEqual(
            shlex.split(commande), [sys.executable, "-m", "tabnanny", entree]
        )


if __name__ == "__main__":
    unittest.main()
