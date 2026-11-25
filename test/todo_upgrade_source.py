#!/usr/bin/env python3
# © 2026 TechnoLibre (http://www.technolibre.ca)
# License AGPL-3.0 or later (http://www.gnu.org/licenses/agpl)
"""Le déroulé de la migration de base, lu par étape : une aide des tests.

Le lanceur unitaire ne collecte que `test/test_*.py` : sans ce préfixe, ce
module n'est qu'importé par les fichiers de tests qui en ont besoin.

`execute_odoo_upgrade` confie ses étapes à des méthodes de `TodoUpgrade`
dont le nom commence par `_upgrade_`, `_step` ou `_bump_`, ou vaut
`_begin_step`. Un test qui cherche un texte, un appel ou un ordre dans le
déroulé lit `run_source()` ou parcourt `run_methods()` : il vaut quelle
que soit la méthode qui porte l'étape, et à chaque état du découpage.

`reachable_methods` répond à une autre question, plus large : tout ce que
la migration peut appeler, questions voisines comprises. `automatic_methods`
en retire ce qui bloque exprès (BLOCKING_ON_PURPOSE) : ce qui reste ne doit
jamais attendre une frappe en mode automatique, et `method_calls` en donne
les appels à relire.
"""

import ast
import functools
import inspect
import textwrap

ROOT = "execute_odoo_upgrade"
STEP_PREFIXES = ("_upgrade_", "_step", "_bump_")
# Les méthodes atteintes depuis la migration qui attendent une frappe
# exprès : nom -> ce qui le permet. La table ne fait que baisser.
BLOCKING_ON_PURPOSE = {
    "prompt_auto_execute": (
        "la question qui active le mode automatique, posée avant lui ; elle"
        " ne l'active jamais d'elle-même"
    ),
    "stats_cow": (
        "atteinte seulement par [3] des statistiques, une réponse tapée :"
        " quelqu'un est au clavier"
    ),
    "rewind_to_chosen_step": (
        "atteinte seulement par « b » d'une porte, une réponse tapée :"
        " quelqu'un est au clavier"
    ),
}


def _todo_upgrade():
    from script.todo.todo_upgrade import TodoUpgrade

    return TodoUpgrade


def is_step(name):
    """Vrai pour le nom d'une méthode qui porte une étape du déroulé."""
    return name.startswith(STEP_PREFIXES) or name == "_begin_step"


@functools.lru_cache(maxsize=None)
def _self_calls(cls, name):
    """Les appels `self.X(…)` de la méthode `name`, en paires (X, indice
    de la ligne de l'appel dans `inspect.getsource`), dans l'ordre du
    source (ligne, puis colonne), répétitions comprises."""
    tree = ast.parse(textwrap.dedent(inspect.getsource(getattr(cls, name))))
    calls = [
        node
        for node in ast.walk(tree)
        if isinstance(node, ast.Call)
        and isinstance(node.func, ast.Attribute)
        and isinstance(node.func.value, ast.Name)
        and node.func.value.id == "self"
    ]
    calls.sort(key=lambda node: (node.lineno, node.col_offset))
    return tuple((node.func.attr, node.lineno - 1) for node in calls)


def _is_method(cls, name):
    return inspect.isroutine(getattr(cls, name, None))


def _run(cls):
    """(noms, texte) du déroulé : chaque méthode d'étape entre à son
    premier appel, et son source, déplié de même, s'insère devant la ligne
    de cet appel. Le texte se lit donc dans l'ordre où la migration
    s'exécute, quelle que soit la place des méthodes dans le fichier."""
    order = []

    def unfold(name):
        order.append(name)
        lines = inspect.getsource(getattr(cls, name)).splitlines(True)
        before = {}
        for called, line in _self_calls(cls, name):
            if (
                called not in order
                and is_step(called)
                and _is_method(cls, called)
            ):
                before.setdefault(line, []).append(unfold(called))
        return "".join(
            "".join(before.get(index, ())) + text
            for index, text in enumerate(lines)
        )

    return order, unfold(ROOT)


def run_methods(cls=None):
    """`execute_odoo_upgrade`, puis chaque méthode d'étape (`is_step`)
    dans l'ordre de son premier appel : un parcours en profondeur qui ne
    suit que les méthodes d'étape. Rend une liste de noms, sans doublon."""
    return _run(cls or _todo_upgrade())[0]


def run_source(cls=None):
    """Le texte du déroulé : le source d'`execute_odoo_upgrade`, où chaque
    méthode de `run_methods()` est insérée à son premier appel. Vaut
    `inspect.getsource(execute_odoo_upgrade)` tant qu'aucune étape n'en
    sort ; ne contient le `def` d'aucune autre méthode."""
    return _run(cls or _todo_upgrade())[1]


def reachable_methods(root=ROOT, cls=None):
    """La fermeture transitive des appels `self.X(…)` depuis la méthode
    `root`, limitée aux méthodes de la classe : un ensemble de noms, `root`
    compris."""
    cls = cls or _todo_upgrade()
    seen, todo = {root}, [root]
    while todo:
        for called, _line in _self_calls(cls, todo.pop()):
            if called not in seen and _is_method(cls, called):
                seen.add(called)
                todo.append(called)
    return seen


def automatic_methods(cls=None):
    """Les méthodes que la migration automatique peut atteindre et qui ne
    doivent jamais attendre une frappe : `reachable_methods()` moins
    BLOCKING_ON_PURPOSE. Un ensemble de noms."""
    return reachable_methods(cls=cls) - set(BLOCKING_ON_PURPOSE)


def method_calls(name, cls=None):
    """Les appels du source de la méthode `name`, celui de la fonction
    d'un autre module que la classe lie sous ce nom compris : une liste de
    (fonction appelée sous `ast.unparse`, nœud `ast.Call`), chaque nœud à
    son numéro de ligne dans son fichier."""
    lines, start = inspect.getsourcelines(
        getattr(cls or _todo_upgrade(), name)
    )
    tree = ast.parse(textwrap.dedent("".join(lines)))
    ast.increment_lineno(tree, start - 1)
    return [
        (ast.unparse(node.func), node)
        for node in ast.walk(tree)
        if isinstance(node, ast.Call)
    ]
