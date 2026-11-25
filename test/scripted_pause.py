#!/usr/bin/env python3
# © 2026 TechnoLibre (http://www.technolibre.ca)
# License AGPL-3.0 or later (http://www.gnu.org/licenses/agpl)
"""`ctrl_d_at_the_pause` et `assert_paused` : une aide des tests des pauses
du suivi QEMU et de la TUI SMS, pas un fichier de tests.

Le lanceur unitaire ne collecte que `test/test_*.py` : sans ce préfixe, ce
module n'est qu'importé par les fichiers de tests qui en ont besoin.
"""

import contextlib
from unittest import mock

from script.todo import todo_i18n, ui
from script.todo.ui.port import ScriptedPort

# Une pause du port dans chaque langue : son texte, [c] Continuer par
# défaut, [0] Retour, l'invite.
SHAPE = {
    "en": "{}\n[c] Continue (default)\n[0] 🔙 Back\n: ",
    "fr": "{}\n[c] Continuer (défaut)\n[0] 🔙 Retour\n: ",
}


@contextlib.contextmanager
def ctrl_d_at_the_pause(lang, *answers):
    """Le port scripté, lié le temps du bloc, qui répond `answers` puis
    Ctrl+D ; TODO parle `lang`, rendue ensuite. `input` lève EOFError :
    une pause qui le lit encore échoue au lieu d'attendre le clavier."""
    saved = todo_i18n._current_lang
    scripted = ScriptedPort([*answers, EOFError()])
    try:
        todo_i18n.use_lang(lang)
        with (
            ui.bind(scripted),
            mock.patch("builtins.input", side_effect=EOFError),
        ):
            yield scripted
    finally:
        todo_i18n._current_lang = saved


def assert_paused(test, scripted, lang, text):
    """La dernière question de `scripted` est une pause du port de texte
    `text` dans la langue `lang` : un `choose` aux seules clés `c` et `0`,
    `c` par défaut. Aucune question ne parle d'Entrée."""
    asked = scripted.events[-1]
    test.assertEqual(asked["text"], SHAPE[lang].format(text))
    test.assertEqual(
        (
            asked["kind"],
            asked["default"],
            [o["key"] for o in asked["options"]],
        ),
        ("choose", "c", ["c", "0"]),
    )
    for event in scripted.events:
        test.assertNotRegex(event.get("text", ""), "Enter|Entrée")
