#!/usr/bin/env python3
# © 2026 TechnoLibre (http://www.technolibre.ca)
# License AGPL-3.0 or later (http://www.gnu.org/licenses/agpl)
"""Port d'interaction de TODO : ce qu'une interface sait faire pour poser
les questions de TODO, et deux ports qui le font.

Un port répond à `menu(view)`, `ask(text, default, kind, timeout)`,
`secret(text)`, `confirm(text, default, typed, timeout, back, letters)`,
`choose(text, options, multi, default, labels, letters, names,
timeout)`, `pause(text, letters, timeout, back)`,
`pick_path(start, directory)`, `notice(text, level)`, `run(cmd, **opts)`
et `open_view(view)`. `menu` et `ask` sont les deux primitives : elles
montrent leur texte tel quel et rendent la ligne répondue, sans son saut
de ligne. Une ligne vide rend "" et laisse le défaut à l'appelant, comme
`input` ; seul un compte à rebours (`kind="countdown"`, ou un message qui
porte `timeout_s`) rend `default` à l'échéance ; pour une confirmation,
le terminal rend ce défaut en un mot de la langue (`answer_word`), le
canal web en y ou n, que `confirmed` relit tous deux. `menu` pose un message
déjà fait : un `menu`, ou l'`ask` que construisent `confirm`, `choose` et
`pick_path` ; `pause` est un `choose`. `BasePort` en déduit les autres
questions.

Chaque question est aussi un message `todo.v1` (`question`, `menu_view`) :
`speak`, un libellé court pour la voix ; `requires`, les capacités qu'un
client doit annoncer pour y répondre sans le terminal ; `fallback`,
toujours `pty` : le terminal de la session répond à toute question.

`TerminalPort` appelle `input` et `getpass` du processus au moment de la
question, ou, sous la capture, les fonctions d'origine qu'elle garde dans
ORIGINAL ; `ScriptedPort` répond depuis une liste et garde ses
événements. Ce module n'importe aucune bibliothèque d'interface à son
chargement : auto_ask, Execute et le navigateur urwid le sont à l'appel.
"""

import builtins
import getpass
import os
import re
import shlex
from string.templatelib import Interpolation, Template

from script.todo.todo_i18n import t

# Capacités sans lesquelles un client ne répond pas à une question de ce
# genre ; `pty`, le terminal, répond à toutes.
REQUIRES = {
    "text": ["free_text"],
    "secret": ["secret"],
    "confirm": [],
    "typed": ["typed"],
    "countdown": [],
    "choose": [],
    "path": ["free_text"],
}
FALLBACK = "pty"
SPEAK_LIMIT = 80
YES = ("y", "yes", "o", "oui")
NO = ("n", "no", "non")
# Les mots qui, dans un choix multiple, prennent toutes les options.
ALL_WORDS = ("tout", "all", "*")
# Une plage de numéros tels qu'une liste les écrit, et ce qui sépare les
# réponses d'un choix multiple.
_RANGE = re.compile(r"([1-9][0-9]*)-([1-9][0-9]*)")
_SEPARATORS = re.compile(r"[\s,]+")
# Décor en tête de ligne (emoji, puces) et ponctuation d'invite en fin.
_SPEAK_HEAD = re.compile(r"^[^\w«\"'(\[]+")
_SPEAK_TAIL = re.compile(r"[\s:]+$")
_CONVERT = {None: lambda value: value, "r": repr, "s": str, "a": ascii}

# Fonctions d'origine que la capture remplace : `legacy.install` y range
# `input`, `getpass`, `auto_ask.ask` et `FileBrowser.run_main_frame` avant
# de poser ses crochets, et TerminalPort les y prend d'abord, jamais les
# crochets. Hors capture, il appelle celles du processus, qu'un test peut
# doubler.
ORIGINAL = {}


def speak(text) -> str:
    """La dernière ligne de `text` qui porte un mot, sans décor en tête ni
    ponctuation d'invite en fin, SPEAK_LIMIT caractères au plus."""
    for line in reversed(str(text).splitlines()):
        line = _SPEAK_TAIL.sub("", _SPEAK_HEAD.sub("", line.strip()))
        if re.search(r"\w", line):
            return line[:SPEAK_LIMIT]
    return ""


def question(kind, text, default=None, timeout=None, **fields) -> dict:
    """Message `ask` d'une question de genre `kind` (une clé de REQUIRES) ;
    `timeout_s` pour un compte à rebours ; `fields` s'y ajoutent, ou
    remplacent `speak`."""
    message = {
        "t": "ask",
        "kind": kind,
        "text": text,
        "default": default,
        "speak": speak(text),
        "requires": list(REQUIRES[kind]),
        "fallback": FALLBACK,
    }
    if timeout is not None:
        message["timeout_s"] = timeout
    message.update(fields)
    return message


def confirm_question(
    text, default, timeout=None, back=False, letters=None
) -> dict:
    """Message `ask` de genre `confirm` : `text`, puis l'indice de la
    langue choisie et du booléen `default`, [O/n] ou [o/N], [Y/n] ou [y/N],
    invite comprise, qui liste ensuite chaque action de `letters`
    ({lettre: libellé}) : « [O/n, b = libellé] : » ; `prompt` et `speak`,
    la question sans indice, pour la page et la voix ; `default`, `y` ou
    `n` ; `timeout_s` pour un compte à rebours ; `back`, vrai, quand
    Annuler arrête l'action ; `options`, les actions à lettre, comme celles
    d'un choix (`choice_question`)."""
    hint = t("[Y/n]: ") if default else t("[y/N]: ")
    actions = [
        {"key": key, "label": str(label), "speak": speak(label)}
        for key, label in (letters or {}).items()
    ]
    if actions:
        listed = ", ".join(f"{a['key']} = {a['label']}" for a in actions)
        hint = hint.replace("]", f", {listed}]", 1)
    text = str(text).rstrip()
    return question(
        "confirm",
        f"{text} {hint}",
        "y" if default else "n",
        timeout,
        prompt=text,
        speak=speak(text),
        **({"back": True} if back else {}),
        **({"options": actions} if actions else {}),
    )


def confirmed(message, answer):
    """True pour un mot de YES, False pour un mot de NO, la lettre pour
    une action du message, sans casse ni blancs aux bouts ; pour une
    réponse vide, le défaut du message d'une confirmation
    (`confirm_question`) ; None pour toute autre réponse."""
    word = answer.strip().lower() or message["default"]
    if word in YES or word in NO:
        return word in YES
    keys = [option["key"] for option in message.get("options", ())]
    return word if word in keys else None


def answer_word(message) -> str:
    """Le défaut d'une confirmation (`confirm_question`) en un mot de la
    langue choisie, Oui ou Non, que `confirmed` relit comme lui : ce
    qu'affiche l'échéance d'un compte à rebours."""
    return t("Answer yes") if message["default"] == "y" else t("Answer no")


def path_question(start, directory=False) -> dict:
    """Message `ask` de genre `path` : le chemin d'un fichier, ou avec
    `directory` d'un répertoire, à choisir à partir du répertoire `start`,
    absolu. Le message porte `start` et `directory` pour la page ; son
    texte, pour le terminal, nomme `start`, d'où part un chemin relatif
    tapé, et dit qu'une ligne vide renonce."""
    if directory:
        invite = t("Directory path (empty to cancel): ")
    else:
        invite = t("File path (empty to cancel): ")
    return question(
        "path", f"📂 {start}\n{invite}", start=start, directory=bool(directory)
    )


def choice_question(
    text,
    labels,
    multi=False,
    default=None,
    names=None,
    letters=None,
    timeout=None,
) -> dict:
    """Message `ask` de genre `choose` : chaque libellé de `labels` sous
    son numéro, à partir de 1, puis chaque action de `letters` ({lettre:
    libellé}), puis [0] Retour. `default`, la clé qu'une réponse vide
    choisit, marque la première ligne de son entrée ; `names` ({nom:
    clé}) porte les options qu'un nom exact choisit. `text` montre la
    question, `prompt` la même, sans ses entrées, pour la page ;
    l'invite d'un choix multiple dit les réponses qu'il lit ; `timeout_s`
    pour un compte à rebours."""
    entries = [(str(n), label) for n, label in enumerate(labels, 1)]
    options = []
    for key, label in [*entries, *(letters or {}).items()]:
        if key == default:
            head, cut, rest = str(label).partition("\n")
            label = f"{head} {t('(default)')}{cut}{rest}"
        options.append(
            {"key": key, "label": str(label), "speak": speak(label)}
        )
    options.append({"key": "0", "label": t("Back"), "speak": speak(t("Back"))})
    invite = t("Several: 1 3, 2-5 or all; empty for none: ") if multi else ": "
    lines = [text, *(f"[{o['key']}] {o['label']}" for o in options)]
    return question(
        "choose",
        "\n".join(lines) + "\n" + invite,
        default,
        timeout,
        options=options,
        multi=bool(multi),
        names=dict(names or {}),
        prompt=text,
        speak=speak(text),
    )


def chosen_keys(message, answer):
    """Les clés que nomme `answer` à la question `message` d'un choix
    (`choice_question`) : un numéro tel que la liste l'écrit, jamais
    « 01 », « +1 » ni « ١ » ; une lettre d'action, sans casse, seule dans
    sa réponse ; le nom exact d'une option. « 0 » rend ["0"], le retour.
    Une réponse vide rend le défaut d'un choix simple, ["0"] sans lui, et
    [] pour un choix multiple : jamais toutes les options. Un choix
    multiple lit aussi les plages « 2-5 », dont chaque borne est un numéro
    affiché, et `ALL_WORDS`, séparés de virgules ou d'espaces, et rend ses
    clés dans l'ordre de la liste, sans doublon ; un nom qui porte une
    espace ou une virgule y est coupé en morceaux, et son option ne s'y
    choisit que par son numéro. None pour une réponse qui ne se lit pas
    ainsi, qui mêle une lettre à une autre réponse, ou dont un morceau se
    lit de deux façons : le nom d'une option qui est le numéro d'une
    autre, une lettre ou un mot de `ALL_WORDS`. `BasePort.choose` refuse,
    avant de demander, une liste où une lettre lirait le nom d'une option :
    seule une question bâtie hors de lui en porte une."""
    typed = answer.strip()
    keys = [option["key"] for option in message["options"]]
    numbers = [key for key in keys if key.isdecimal() and key != "0"]
    letters = [key for key in keys if not key.isdecimal()]
    names = message.get("names") or {}
    multi = message["multi"]
    if not typed:
        return [] if multi else [message.get("default") or "0"]
    if typed == "0":
        return ["0"]
    picked = set()
    for token in filter(None, _SEPARATORS.split(typed) if multi else [typed]):
        span = _RANGE.fullmatch(token) if multi else None
        readings = [{names[token]}] if token in names else []
        if token in numbers or token.lower() in letters:
            readings.append({token.lower()})
        if multi and token.lower() in ALL_WORDS:
            readings.append(set(numbers))
        bounds = span and span[1] in numbers and span[2] in numbers
        if bounds and int(span[1]) <= int(span[2]):
            first, last = int(span[1]), int(span[2])
            readings.append({str(n) for n in range(first, last + 1)})
        if not readings or any(r != readings[0] for r in readings):
            return None
        picked |= readings[0]
    if len(picked) > 1 and picked & set(letters):
        return None
    return [key for key in keys if key in picked]


def menu_view(
    text,
    items,
    crumbs=(),
    sections=(),
    source="text",
    printed=False,
    notes=(),
) -> dict:
    """Message `menu` : `text` s'affiche tel quel, `items` sont des dict
    `key`, `label`, `section` (None hors section) ; chacun reçoit son
    `speak`. `source` dit qui l'a produit : `fill_help_info` ou `text`
    (un écran lu). `printed` : vrai quand le terminal montre, au-dessus du
    menu, ce que TODO a écrit depuis la dernière réponse ; `notes` : les
    lignes de `text` que les entrées ne disent pas (une ligne d'état)."""
    return {
        "t": "menu",
        "text": text,
        "crumbs": list(crumbs),
        "sections": list(sections),
        "items": [dict(item, speak=speak(item["label"])) for item in items],
        "source": source,
        "printed": bool(printed),
        "notes": list(notes),
        "speak": speak(crumbs[-1] if crumbs else text),
        "requires": [],
        "fallback": FALLBACK,
    }


def shell(cmd) -> str:
    """La commande shell de `cmd`. Une str passe telle quelle ; dans une
    t-string (`Template`), chaque valeur interpolée, convertie (`!r`, `!s`,
    `!a`) et formatée comme dans une f-string, passe par `shlex.quote` :
    elle reste un seul mot, espaces et `;` compris. TypeError sinon.
    Jamais de guillemets autour de `{…}` : la citation est faite ici, et
    `t"echo '{x}'"` la refermerait, rendant `x` à plusieurs mots."""
    if isinstance(cmd, str):
        return cmd
    if not isinstance(cmd, Template):
        raise TypeError(f"a command is a str or a t-string, not {cmd!r}")
    words = []
    for part in cmd:
        if isinstance(part, Interpolation):
            value = _CONVERT[part.conversion](part.value)
            words.append(shlex.quote(format(value, part.format_spec)))
        else:
            words.append(part)
    return "".join(words)


class BasePort:
    """Les questions que chaque port déduit de ses primitives `menu` et
    `ask`."""

    def secret(self, text) -> str:
        return self.ask(text, kind="secret")

    def confirm(
        self,
        text,
        default=None,
        typed=None,
        timeout=None,
        back=False,
        letters=None,
    ):
        """True pour un mot de YES, False pour un mot de NO, sans casse ni
        blancs aux bouts ; `default`, un booléen, pour une réponse vide.
        Une action de `letters` ({lettre: libellé}), tapée seule, sans
        casse, rend sa lettre.
        Une autre réponse le dit (`notice`) et la même question revient.
        Ctrl+D (EOFError) rend False, ou None avec `back`, que l'appelant
        lit comme l'abandon de toute son action ; une page n'offre Annuler
        qu'avec `back`, où il rend None. Avec `timeout`, en secondes, un
        compte à rebours rend le défaut à l'échéance, et Ctrl+D comme
        Annuler y valent Entrée : le défaut, `back` compris. Ce compte à
        rebours et `back` sont les deux seules exceptions à « Ctrl+D vaut
        non ». Ctrl+C passe. La question, un `ask` de genre `confirm`
        (`confirm_question`), est posée par `menu`.

        Avec `typed`, vrai seulement si la réponse est ce texte exact : la
        question, un `ask` de genre `typed` posé par `menu`, le porte
        (`expected`) pour qu'une page n'active sa réponse qu'à l'égalité,
        et c'est ici qu'elle se vérifie. Une page n'y offre donc aucun
        « non » : son Annuler lève EOFError (Abort sous click), comme
        Ctrl+D, et l'appelant prend l'une et l'autre pour non.

        ValueError, avant de demander : sans `typed`, un `default` qui
        n'est pas un booléen, une lettre hors de a à z ou qui est un mot de
        YES ou de NO ; `timeout` ou `letters` avec `typed`."""
        if typed is not None:
            if timeout is not None or letters:
                raise ValueError(
                    "a typed confirmation has no countdown nor letter"
                )
            message = question("typed", text, expected=typed)
            return self.menu(message).strip() == typed
        if not isinstance(default, bool):
            raise ValueError("a yes/no question states its default")
        if not all(
            re.fullmatch("[a-z]+", key) and key not in YES + NO
            for key in letters or ()
        ):
            raise ValueError("letters from a to z, none of yes or no")
        message = confirm_question(text, default, timeout, back, letters)
        while True:
            try:
                answer = self.menu(message)
            except EOFError:
                if timeout is not None:
                    return default
                return None if back else False
            verdict = confirmed(message, answer)
            if verdict is not None:
                return verdict
            self.notice(f"{t('Answer yes or no: ')}{answer.strip()}", "error")

    def choose(
        self,
        text,
        options,
        multi=False,
        default=None,
        labels=None,
        letters=None,
        names=None,
        timeout=None,
    ):
        """L'option choisie, ou avec `multi` la liste de celles choisies,
        dans l'ordre de `options` ; None pour [0] Retour, Ctrl+D (EOFError)
        ou, sans `default`, une réponse vide d'un choix simple, et [] pour
        celle d'un choix multiple. Avec `timeout`, en secondes, un compte à
        rebours prend à l'échéance ce que prend une réponse vide, et Ctrl+D
        comme Annuler y valent Entrée : le défaut, None sans lui, [] en
        choix multiple. Chaque option se montre par son libellé
        de `labels`, `str(option)` sans eux, et se choisit par son numéro,
        ou par un nom de `names` ({nom affiché: option}) ; sans `labels`,
        une option qui est une chaîne est aussi son nom. `default`, une
        option d'un choix simple, ou la lettre d'une de ses actions, est
        ce que prend une réponse vide ; une action de `letters` ({lettre:
        libellé}), tapée seule, rend sa lettre, en choix multiple comme en
        choix simple. Dans un choix multiple, un nom qui porte une espace ou
        une virgule ne se tape pas, coupé par les séparateurs : son option
        s'y choisit par son numéro. Une réponse invalide le dit (`notice`)
        et la question revient. Les règles sont celles de `chosen_keys` ; la
        question, un `ask` de genre `choose` (`choice_question`), posé par
        `menu`. ValueError, avant de demander, pour un défaut dans un choix
        multiple, une lettre hors de a à z, une option égale à une lettre,
        que son numéro rendrait comme la lettre, un nom qu'une lettre lirait
        à sa place, sans casse (une option sans libellé est son propre nom),
        un libellé de plus ou de moins que d'options, un défaut hors des
        options et des lettres, un nom hors des options."""
        options = list(options)
        if labels is None:
            labels = [str(option) for option in options]
            strings = [option for option in options if isinstance(option, str)]
            names = {**{name: name for name in strings}, **(names or {})}
        if multi and default is not None:
            raise ValueError("a multiple choice has no default")
        if len(labels) != len(options) or not all(
            re.fullmatch("[a-z]+", letter) for letter in letters or ()
        ):
            raise ValueError("one label per option, letters from a to z")
        taken = set(letters or ())
        if any(isinstance(o, str) and o in taken for o in options) or any(
            name.lower() in taken for name in names or {}
        ):
            raise ValueError("an option or a name read as a letter")
        shown = {
            name: str(options.index(option) + 1)
            for name, option in (names or {}).items()
        }
        if isinstance(default, str) and default in (letters or {}):
            key = default
        else:
            key = None if default is None else str(options.index(default) + 1)
        message = choice_question(
            text, labels, multi, key, shown, letters, timeout
        )
        while True:
            try:
                answer = self.menu(message)
            except EOFError:
                if timeout is None:
                    return None
                answer = ""
            keys = chosen_keys(message, answer)
            if keys is None:
                self.notice(
                    f"{t('Invalid choice: ')}{answer.strip()}", "error"
                )
            elif keys == ["0"]:
                return None
            elif keys and not keys[0].isdecimal():
                return keys[0]
            elif multi:
                return [options[int(key) - 1] for key in keys]
            else:
                return options[int(keys[0]) - 1]

    def pause(self, text, letters=None, timeout=None, back=False):
        """Une pause : `choose` sans option, [c] Continuer par défaut, les
        actions de `letters` ({lettre: libellé}), [0] Retour. Rend "" pour
        continuer : Entrée, « c », l'échéance de `timeout` et, à rebours,
        Ctrl+D ; la lettre d'une action ; pour [0], et pour Ctrl+D hors
        compte à rebours, None avec `back`, que l'appelant lit comme l'arrêt
        de son action, et "" sans lui : une pause d'affichage n'a rien à
        arrêter.
        Une réponse invalide le dit et la question revient (`choose`).
        ValueError, avant de demander, pour une lettre « c » dans
        `letters`, et pour ce que `choose` refuse."""
        if "c" in (letters or {}):
            raise ValueError("c is the letter of Continue")
        actions = {"c": t("Continue"), **(letters or {})}
        answer = self.choose(
            text, [], default="c", letters=actions, timeout=timeout
        )
        if answer is None:
            return None if back else ""
        return "" if answer == "c" else answer

    def pick_path(self, start, directory=False):
        """Le chemin absolu d'un fichier, ou avec `directory` d'un
        répertoire, choisi à partir du répertoire `start` ; None quand
        l'utilisateur renonce : Annuler (EOFError, comme Ctrl+D) ou une
        réponse blanche. La question est un `ask` de genre `path`
        (`path_question`), posé par `menu`. Un chemin relatif part de
        `start`, `~` du répertoire de l'utilisateur. La réponse se lit
        telle quelle, puis sans les blancs de ses bouts : un nom qui finit
        vraiment par une espace se choisit, et des blancs tapés autour d'un
        chemin ne le font pas refuser. Un chemin qui n'existe pas, ou d'un
        autre genre, se dit par `notice`, et la question revient sur lui
        s'il est un répertoire, sinon sur le plus proche répertoire existant
        qui le contient (`_folder`), d'où part alors un chemin relatif : le
        sélecteur de la page y rouvre, là où l'utilisateur était. Le refus
        et la reprise suivent la réponse telle quelle si elle existe, sinon
        la réponse sans ses blancs."""
        start = os.path.abspath(start)
        while True:
            try:
                answer = self.menu(path_question(start, directory))
            except EOFError:
                return None
            if not answer.strip():
                return None
            variants = [
                os.path.abspath(os.path.join(start, os.path.expanduser(text)))
                for text in dict.fromkeys((answer, answer.strip()))
            ]
            for path in variants:
                if os.path.isdir(path) if directory else os.path.isfile(path):
                    return path
            path = next(filter(os.path.exists, variants), variants[-1])
            if os.path.exists(path):
                wrong = ("Not a file: ", "Not a directory: ")
            else:
                wrong = ("No such file: ", "No such directory: ")
            self.notice(f"{t(wrong[bool(directory)])}{path}", "error")
            start = path if os.path.isdir(path) else _folder(path)


def _folder(path) -> str:
    """Le plus proche répertoire existant qui contient `path`, un chemin
    absolu ; « / » au plus haut."""
    folder = os.path.dirname(path)
    while not os.path.isdir(folder):
        folder = os.path.dirname(folder)
    return folder


def _colour_back(screen) -> str:
    """`screen`, l'écran d'un choix (`choice_question`), sa ligne « [0]
    Retour » passée par `todo_couleur.retour` : en bleu poudre vers un
    terminal qui montre la couleur, telle quelle sinon. Le message, lui,
    reste sans couleur, pour la page et pour le lecteur d'écrans."""
    from script.todo.todo_couleur import retour

    label = t("Back")
    return "\n".join(
        retour(label) if line == f"[0] {label}" else line
        for line in screen.split("\n")
    )


def _line(read, *args) -> str:
    """`read(*args)`, une lecture du terminal ; à Ctrl+D (EOFError), un
    saut de ligne finit celle de l'invite, que la lecture laisse ouverte,
    puis l'EOFError remonte telle quelle."""
    try:
        return read(*args)
    except EOFError:
        print()
        raise


def _countdown(text, default, timeout) -> str:
    """La réponse au compte à rebours d'auto_ask d'origine, `default` à
    l'échéance de `timeout` secondes. Ce compte à rebours ne compte qu'en
    mode automatique exporté (`auto_ask.enabled()`) : hors de lui, c'est
    un `input` qui attend sans échéance, là où une page prend le défaut à
    l'échéance."""
    from script.todo import auto_ask

    countdown = ORIGINAL.get("auto_ask.ask", auto_ask.ask)
    return _line(countdown, text, default or "", timeout)


class TerminalPort(BasePort):
    """Le terminal, comme au CLI : `input`, `getpass` et le compte à
    rebours d'auto_ask d'origine, `print`, `Execute.exec_command_live`."""

    def menu(self, view) -> str:
        """Les lignes du texte de `view` s'impriment, sauf la dernière,
        l'invite, seule passée à `input` : un double d'`input` qui
        n'écrit pas son invite laisse l'écran à la sortie. Un message qui
        porte `timeout_s` passe son invite au compte à rebours."""
        screen, cut, invite = view["text"].rpartition("\n")
        if cut:
            if view.get("kind") == "choose":
                screen = _colour_back(screen)
            print(screen)
        if view.get("timeout_s") is not None:
            default = view["default"]
            if view.get("kind") == "confirm":
                default = answer_word(view)  # l'échéance l'affiche
            return _countdown(invite, default, view["timeout_s"])
        return _line(ORIGINAL.get("input", builtins.input), invite)

    def ask(self, text, default=None, kind="text", timeout=None) -> str:
        if kind == "secret":
            return _line(ORIGINAL.get("getpass", getpass.getpass), text)
        if kind == "countdown":
            return _countdown(text, default, timeout)
        return _line(ORIGINAL.get("input", builtins.input), text)

    def pick_path(self, start, directory=False):
        """Le navigateur urwid de TODO, plein écran, par sa boucle
        d'origine : le chemin choisi, ou None pour `q`."""
        from script.todo import todo_file_browser

        browser = todo_file_browser.FileBrowser
        run = ORIGINAL.get(
            "FileBrowser.run_main_frame", browser.run_main_frame
        )
        chosen = []
        run(browser(start, chosen.append, open_dir=directory))
        return chosen[-1] if chosen else None

    def notice(self, text, level="info") -> None:
        print(text)

    def run(self, cmd, **opts) -> int:
        from script.execute import execute

        return execute.Execute().exec_command_live(cmd, **opts)

    def open_view(self, view) -> bool:
        """Aucune page n'est ouverte depuis un terminal : faux."""
        return False


class ScriptedPort(BasePort):
    """Répond depuis `answers`, dans l'ordre, et garde chaque message dans
    `events`. Une réponse qui est une exception est levée ; sans réponse,
    EOFError, comme `input` en fin de fichier. `run` rend les `codes` dans
    l'ordre, puis 0."""

    def __init__(self, answers=(), codes=()):
        self.answers = list(answers)
        self.codes = list(codes)
        self.events = []

    def _answer(self, message) -> str:
        self.events.append(message)
        if not self.answers:
            raise EOFError("no scripted answer left")
        answer = self.answers.pop(0)
        if isinstance(answer, BaseException):
            raise answer
        return answer

    def menu(self, view) -> str:
        return self._answer(view)

    def ask(self, text, default=None, kind="text", timeout=None) -> str:
        return self._answer(question(kind, text, default, timeout))

    def notice(self, text, level="info") -> None:
        self.events.append({"t": "notice", "text": text, "level": level})

    def run(self, cmd, **opts) -> int:
        self.events.append({"t": "run", "cmd": cmd, "opts": opts})
        return self.codes.pop(0) if self.codes else 0

    def open_view(self, view) -> bool:
        self.events.append({"t": "open_view", "view": view})
        return True
