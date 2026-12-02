#!/usr/bin/env python3
# © 2026 TechnoLibre (http://www.technolibre.ca)
# License AGPL-3.0 or later (http://www.gnu.org/licenses/agpl)
"""La largeur des caractères de l'assistant Textual du déploiement.

Textual place chaque segment d'une ligne d'après `rich.cells.cell_len`,
puis le terminal dessine le texte d'après SA table de largeurs (wcwidth :
East Asian Width W ou F, deux cases ; marque combinante ou sélecteur de
variante, zéro ; le reste, une). Un caractère que les deux comptent
différemment décale tout ce qui le suit sur sa ligne : « ⚠️ » (U+26A0 +
U+FE0F) vaut 2 cases pour rich et 1 pour le terminal, et la bordure du
volet comme la barre de défilement d'une ligne qui le porte se dessinent
une colonne trop à gauche.

Ce que ces tests gardent :

- aucune icône de `probe` ni aucune chaîne traduite que le formulaire ou
  les sondes peuvent afficher ne porte U+FE0F, et chacun de leurs
  caractères a la même largeur pour rich et pour le modèle wcwidth
  ci-dessous ;
- l'écran monté headless, en français et en anglais, avec des
  avertissements dans plusieurs sections, rend chaque ligne de la largeur
  exacte du terminal selon ce modèle, en disposition large, étroite et en
  vue d'ensemble détaillée.

Le modèle de largeur n'utilise que `unicodedata` : il tient sans rich, et
la comparaison avec rich ne se fait que lorsqu'il est importable.
"""

import ast
import glob
import os
import sys
import unicodedata
import unittest
from unittest import mock

sys.argv = ["todo.py"]

from script.deploy_local import probe  # noqa: E402
from script.deploy_local.common import Message  # noqa: E402
from script.todo import todo_i18n  # noqa: E402
from test.test_deploy_local_form import (  # noqa: E402
    TEXTUAL,
    make_ctx,
    run_app,
)

try:
    from rich.cells import cell_len
except ImportError:  # pragma: no cover - dépend de l'environnement
    cell_len = None

RACINE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
VS16 = "️"

# Les sources dont une chaîne peut finir à l'écran du formulaire : le
# formulaire, son socle commun et le moteur (sondes, liste de contrôle,
# messages du plan).
SOURCES = [
    os.path.join(RACINE, "script", "todo", "deploy_local_form.py"),
    os.path.join(RACINE, "script", "todo", "deploy_form_lib.py"),
] + sorted(glob.glob(os.path.join(RACINE, "script", "deploy_local", "*.py")))


def char_width(char):
    """Les cases qu'un terminal wcwidth donne à `char` : 0 pour un
    caractère de contrôle, une marque combinante, un format invisible ou un
    sélecteur de variante ; 2 pour East Asian Width W ou F ; 1 sinon."""
    if (
        unicodedata.category(char) in ("Cc", "Mn", "Me", "Cf")
        or unicodedata.combining(char)
        or 0xFE00 <= ord(char) <= 0xFE0F
    ):
        return 0
    return 2 if unicodedata.east_asian_width(char) in ("W", "F") else 1


def text_width(text):
    return sum(char_width(char) for char in text)


def disagreements(text):
    """Les caractères de `text` que le terminal et rich ne comptent pas
    pareil, plus U+FE0F dans tous les cas."""
    found = {VS16} & set(text)
    if cell_len is not None:
        found |= {c for c in set(text) if char_width(c) != cell_len(c)}
    return found


def i18n_keys_of(paths):
    """Les clés de TRANSLATIONS écrites en littéral dans `paths`."""
    keys = set()
    for path in paths:
        with open(path, encoding="utf-8") as handle:
            tree = ast.parse(handle.read())
        for node in ast.walk(tree):
            if (
                isinstance(node, ast.Constant)
                and isinstance(node.value, str)
                and node.value in todo_i18n.TRANSLATIONS
            ):
                keys.add(node.value)
    return keys


def user_report_checklist():
    """Une liste de contrôle à avertissements dans quatre sections, dont un
    message long qui se replie dans le volet, le reste complet."""
    sections = {name: probe.SectionState(name) for name in probe.SECTIONS}
    sections["mode"].warnings = [
        Message(
            "No prebuilt wheels for {arch}: the install compiles, and needs"
            " {tools}",
            {"arch": "s390x", "tools": "python3_headers"},
        )
    ]
    sections["workers"].warnings = [
        Message("Users need {need} workers", {"need": 2})
    ]
    sections["web"].warnings = [
        Message("{tool} is not installed on the host", {"tool": "nginx"})
    ]
    sections["security"].warnings = [
        Message("No active firewall on the host"),
        Message("fail2ban is not running on the host"),
    ]
    sections["ssl_dns"].missing = [Message("Domain missing")]
    return probe.Checklist([sections[name] for name in probe.SECTIONS])


class TestGlyphWidth(unittest.TestCase):
    def test_width_model(self):
        self.assertEqual(2, text_width("✅"))
        self.assertEqual(1, text_width("é"))
        self.assertEqual(1, text_width("é"))
        self.assertEqual(1, text_width("⚠" + VS16))
        if cell_len is not None:
            self.assertEqual(2, cell_len("⚠" + VS16))

    def test_probe_icons_are_one_wide_char(self):
        icons = (
            list(probe.STATUS_ICONS.values())
            + list(probe.STATE_ICONS.values())
            + [probe.NOT_APPLICABLE_ICON]
        )
        for icon in icons:
            with self.subTest(icon=icon):
                self.assertEqual(1, len(icon))
                self.assertEqual(2, text_width(icon))
                self.assertEqual(set(), disagreements(icon))

    def test_labels_and_form_strings_in_both_languages(self):
        keys = i18n_keys_of(SOURCES)
        keys |= set(probe.SECTION_LABELS.values())
        keys |= set(probe.CATEGORY_LABELS.values())
        self.assertGreater(len(keys), 100)
        bad = {}
        for key in sorted(keys):
            entry = todo_i18n.TRANSLATIONS.get(key, {})
            for lang in ("fr", "en"):
                text = entry.get(lang, key)
                found = disagreements(text)
                if found:
                    bad["%s [%s]" % (key, lang)] = sorted(found)
        self.assertEqual({}, bad)

    def test_source_literals_of_the_form_and_engine(self):
        """Une chaîne non traduite (icône, séparateur, « … ») s'affiche
        telle quelle : la même règle s'applique à chaque littéral."""
        bad = {}
        for path in SOURCES:
            with open(path, encoding="utf-8") as handle:
                tree = ast.parse(handle.read())
            for node in ast.walk(tree):
                if isinstance(node, ast.Constant) and isinstance(
                    node.value, str
                ):
                    found = disagreements(node.value)
                    if found:
                        where = "%s:%d" % (
                            os.path.relpath(path, RACINE),
                            node.lineno,
                        )
                        bad[where] = sorted(found)
        self.assertEqual({}, bad)


@unittest.skipUnless(TEXTUAL, "Textual absent")
class TestRenderedCellWidth(unittest.TestCase):
    """L'écran monté, ligne par ligne, tel que le compositeur l'envoie au
    terminal."""

    def _screens(self, lang, size, toggle_overview=False):
        seen = {}

        async def gestes(app, pilot):
            if toggle_overview:
                app.screen.set_focus(None)
                await pilot.press("o")
                await pilot.pause()
            strips = app.screen._compositor.render_strips()
            seen["lines"] = [strip.text for strip in strips]
            seen["cells"] = [strip.cell_length for strip in strips]

        with mock.patch.object(todo_i18n, "_current_lang", lang):
            run_app(
                make_ctx(),
                gestes,
                size=size,
                checklist=user_report_checklist(),
            )
        return seen

    def _assert_every_line_fills_the_width(self, seen, width):
        self.assertTrue(seen["lines"])
        for row, (line, cells) in enumerate(zip(seen["lines"], seen["cells"])):
            with self.subTest(row=row, line=line):
                self.assertEqual(width, cells)
                self.assertEqual(width, text_width(line))

    def test_overview_lines_align_in_both_languages(self):
        warn = probe.STATE_ICONS[probe.WARN]
        for lang in ("fr", "en"):
            for size, toggle in (
                ((140, 40), False),
                ((100, 40), False),
                ((100, 40), True),
            ):
                with self.subTest(lang=lang, size=size, detail=toggle):
                    seen = self._screens(lang, size, toggle)
                    screen = "\n".join(seen["lines"])
                    self.assertIn(warn, screen)
                    if size[0] >= 120 or toggle:
                        self.assertIn("nginx", screen)
                    self._assert_every_line_fills_the_width(seen, size[0])


@unittest.skipUnless(TEXTUAL, "Textual absent")
class TestButtonsAreNotClipped(unittest.TestCase):
    """Chaque bouton visible de l'écran a une zone de contenu au moins aussi
    large que son libellé, et tient en entier dans chacun de ses
    conteneurs : une rangée de boutons plus large que le volet de la vue
    d'ensemble (38 colonnes) est rognée par lui et coupe le texte du
    dernier bouton."""

    def _clipped(self, lang, size):
        from textual.widgets import Button

        seen = []

        async def gestes(app, pilot):
            await pilot.pause()
            for button in app.screen.query(Button):
                if not button.display or not button.region.width:
                    continue
                label = str(button.label)
                if button.content_region.width < text_width(label):
                    seen.append((label, button.content_region.width))
                    continue
                # Un conteneur plus étroit que sa rangée de boutons les
                # rogne sans réduire leur propre région.
                parent = button.parent
                while parent is not None and parent is not app.screen:
                    zone = getattr(parent, "region", None)
                    if (
                        zone
                        and zone.width
                        and not zone.contains_region(button.region)
                    ):
                        seen.append((label, parent.id))
                        break
                    parent = parent.parent

        with mock.patch.object(todo_i18n, "_current_lang", lang):
            run_app(
                make_ctx(),
                gestes,
                size=size,
                checklist=user_report_checklist(),
            )
        return seen

    def test_labels_fit_in_wide_and_narrow_layouts(self):
        for lang in ("fr", "en"):
            for size in ((140, 40), (120, 40), (100, 40)):
                with self.subTest(lang=lang, size=size):
                    self.assertEqual([], self._clipped(lang, size))


if __name__ == "__main__":
    unittest.main()
