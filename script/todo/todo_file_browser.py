#!/usr/bin/env python3
# © 2021-2026 TechnoLibre (http://www.technolibre.ca)
# License AGPL-3.0 or later (http://www.gnu.org/licenses/agpl)
"""Un navigateur de fichiers urwid, et urwid chargé seulement à l'usage.

urwid coûte à lui seul la moitié de l'import de TODO, qui charge ce module
au démarrage pour ses menus — et le navigateur ne s'ouvre que si l'on
choisit de parcourir. `FileBrowser`, qui hérite d'une classe urwid, est
donc bâtie à sa première demande (`__getattr__` de module), et
`exit_program` importe urwid à l'appel.

L'import vérifie pourtant qu'urwid est INSTALLÉ, sans le charger : les
appelants proposent la saisie directe d'un chemin quand ce module ne
s'importe pas, et ce repli doit toujours se décider à l'import.

Ce que le navigateur montre vient d'un FOND de lecture, un objet qui
répond à `normalize`, `listing` (dossiers, fichiers ; OSError quand le
dossier ne se lit pas), `parent` (None : on ne remonte pas plus haut),
`child`, `can_choose`, `can_create`, `unreadable` (la ligne d'erreur) et
`forget` (oublie un cache). `LocalBackend` lit le disque ; un autre fond
lit un téléphone par adb (mobile_media_push.PhoneBackend) sans que le
widget change.

Trois navigateurs partagent ce fond : `FileBrowser` choisit un fichier ou
un dossier et rend le chemin à son callback ; `PathPicker` marque
plusieurs fichiers et dossiers ; `FolderPicker` choisit un dossier ou le
nom d'un nouveau. Les deux derniers rangent leur réponse dans `result`,
un `Choice`, ou None quand on annule ; `pick_paths` et `pick_folder` les
ouvrent au terminal et rendent cette réponse.
"""

import collections
import functools
import importlib.util
import os

from script.todo.todo_i18n import t

if importlib.util.find_spec("urwid") is None:
    raise ModuleNotFoundError("urwid", name="urwid")


#: La réponse d'un navigateur : `action` vaut "paths" (value : la liste des
#: chemins marqués, dans l'ordre du marquage), "folder" (value : le dossier
#: choisi), "new" (value : (dossier courant, nom validé du nouveau
#: dossier)) ou "type" (value : None, la personne préfère taper) ; `where`
#: est le dossier courant au moment de la réponse.
Choice = collections.namedtuple("Choice", "action value where")


def visible(texte):
    """`texte` dont chaque caractère non imprimable devient « ? » : un nom
    de fichier porte n'importe quel octet, et une séquence d'échappement
    écrirait dans le terminal."""
    return "".join(c if c.isprintable() else "?" for c in str(texte))


class LocalBackend:
    """Le disque local. `hidden` faux laisse de côté les noms qui
    commencent par un point."""

    def __init__(self, hidden=True):
        self.hidden = hidden

    def normalize(self, chemin):
        return os.path.abspath(chemin)

    def listing(self, chemin):
        """(dossiers, fichiers) de `chemin`, chacun trié sans casse ; un
        lien vers un dossier compte comme dossier. OSError remonte."""
        dossiers = []
        fichiers = []
        for nom in os.listdir(chemin):
            if not self.hidden and nom.startswith("."):
                continue
            if os.path.isdir(os.path.join(chemin, nom)):
                dossiers.append(nom)
            else:
                fichiers.append(nom)
        dossiers.sort(key=str.lower)
        fichiers.sort(key=str.lower)
        return dossiers, fichiers

    def parent(self, chemin):
        parent = os.path.dirname(chemin)
        return None if parent == chemin else parent

    def child(self, chemin, nom):
        return os.path.join(chemin, nom)

    def can_choose(self, chemin):
        return True

    def can_create(self, chemin):
        return True

    def unreadable(self, chemin, exc):
        return f"Access Error: {exc}"

    def forget(self, chemin=None):
        """Le disque se relit à chaque listing : rien à oublier."""


def __getattr__(nom):
    if nom == "FileBrowser":
        return _file_browser()
    if nom in ("PathPicker", "FolderPicker"):
        return _pickers()[nom]
    raise AttributeError(f"module {__name__!r} has no attribute {nom!r}")


@functools.cache
def _file_browser():
    """La classe FileBrowser, bâtie une fois, urwid chargé à ce moment."""
    import urwid

    class FileBrowser(urwid.WidgetWrap):
        def __init__(self, initial_path, callback, open_dir=False, backend=None):
            self.callback = callback
            self.backend = backend or LocalBackend()
            self.current_path = self.backend.normalize(initial_path)
            self.list_walker = urwid.SimpleFocusListWalker([])
            self.listbox = urwid.ListBox(self.list_walker)
            super().__init__(self.listbox)
            self.open_dir = open_dir
            self.refresh_list()

        def refresh_list(self):
            """Updates the list of files and directories."""
            self.list_walker.clear()
            self.list_walker.append(urwid.Button("..", on_press=self.go_up_directory))
            if self.open_dir:
                self.list_walker.append(
                    urwid.Button(".", on_press=self.select_directory)
                )

            try:
                dossiers, fichiers = self.backend.listing(self.current_path)
            except OSError as e:
                self.list_walker.append(
                    urwid.Text(self.backend.unreadable(self.current_path, e))
                )
                return
            for entry in dossiers:
                self.list_walker.append(
                    urwid.Button(f"{entry}/", on_press=self.open_directory)
                )
            if not self.open_dir:
                for entry in fichiers:
                    self.list_walker.append(
                        urwid.Button(entry, on_press=self.select_file)
                    )

        def go_up_directory(self, button):
            """Moves up one level in the directory hierarchy."""
            parent_path = self.backend.parent(self.current_path)
            if parent_path is not None:
                self.current_path = parent_path
                self.refresh_list()

        def open_directory(self, button):
            """Moves into a subdirectory."""
            dirname = button.label[:-1]
            self.current_path = self.backend.child(self.current_path, dirname)
            self.refresh_list()

        def select_directory(self, button):
            """Selects a directory, and closes the browser."""
            self.callback(self.current_path)
            exit_program()

        def select_file(self, button):
            """Selects a file, and closes the browser.

            The callback records the choice; leaving the loop is what ENDS the
            browser. Without it the selection worked and nothing seemed to happen:
            the screen stayed up, no key closed it, and only Ctrl+C got out — so
            the browser looked frozen at the exact moment it had done its job.
            """
            filename = button.label
            selected_file_path = self.backend.child(self.current_path, filename)
            self.callback(selected_file_path)
            exit_program()

        def unhandled_input(self, key):
            """Leaving without choosing has to be possible.

            Every other way out of this browser selects something. A caller that
            offers an alternative — typing a path — can only be reached by
            cancelling, so cancelling has to exist.
            """
            if key in ("q", "Q", "esc"):
                exit_program()

        def run_main_frame(self):
            main_frame = urwid.Frame(
                body=self,
                header=urwid.Text(("header", f"Navigate: {self.current_path}")),
                footer=urwid.Text(
                    (
                        "footer",
                        "Arrow keys to navigate, Enter to select, q to cancel.",
                    )
                ),
            )

            palette = [
                ("header", "dark cyan", "black"),
                ("footer", "dark cyan", "black"),
                ("body", "white", "black"),
                ("button", "black", "dark cyan", "standout"),
                ("focus", "white", "dark green", "bold"),
                ("bold", "bold", "black"),
            ]

            loop = urwid.MainLoop(
                main_frame, palette, unhandled_input=self.unhandled_input
            )
            loop.run()

    return FileBrowser


@functools.cache
def _pickers():
    """PathPicker et FolderPicker, bâtis une fois, urwid chargé à ce moment."""
    import urwid

    class _Row(urwid.WidgetWrap):
        """Une ligne de la liste. `kind` vaut "up", "confirm", "dir", "file",
        "note" ou "error" ; `name` est le nom réel, `text` le libellé affiché
        (déjà passé par `visible`) et `attr` son style. Une note ou une
        erreur ne prend jamais le focus. Toute touche remonte au navigateur,
        qui décide d'après la ligne focalisée : Espace et Entrée n'ont pas
        le même sens, là où un urwid.Button les confond."""

        def __init__(self, kind, text, attr="entry", name=None):
            self.kind = kind
            self.name = name
            self.text = text
            self.attr = attr
            if self.selectable():
                widget = urwid.AttrMap(urwid.SelectableIcon(text, 0), attr, "focus")
            else:
                widget = urwid.AttrMap(urwid.Text(text), attr)
            super().__init__(widget)

        def selectable(self):
            return self.kind not in ("note", "error")

        def keypress(self, size, key):
            return key

    class _Picker(urwid.WidgetWrap):
        """Ce que les deux navigateurs partagent : l'en-tête (titre, dossier
        courant, résumé), la liste relue par le fond à chaque `refresh`, le
        pied (état, touches), les déplacements et les sorties.

        `keypress` laisse d'abord la liste traiter la touche (flèches,
        pages), puis cherche le reste dans KEYMAP ; quand une invite est
        ouverte, chaque touche va à l'invite, « q » compris."""

        KEYMAP = {
            "enter": "activate",
            "left": "go_up",
            "backspace": "go_up",
            "s": "confirm",
            "S": "confirm",
            "t": "type_instead",
            "T": "type_instead",
            "esc": "cancel",
            "q": "cancel",
            "Q": "cancel",
        }

        def __init__(self, start, backend, title):
            self.backend = backend
            self.current_path = backend.normalize(start)
            self.result = None
            self.prompt = None
            self.walker = urwid.SimpleFocusListWalker([])
            self._path = urwid.Text("", wrap="ellipsis")
            self._summary = urwid.Text("", wrap="ellipsis")
            self._status = urwid.Text("")
            self._keys = urwid.Text(("footer", self.keys_text()))
            self.frame = urwid.Frame(
                body=urwid.ListBox(self.walker),
                header=urwid.Pile(
                    [urwid.Text(("header", visible(title))), self._path, self._summary]
                ),
                footer=urwid.Pile([self._status, self._keys]),
            )
            super().__init__(self.frame)
            self.refresh()

        # Ce que chaque navigateur précise.
        def keys_text(self):
            return ""

        def summary_text(self):
            return ""

        def top_rows(self):
            return []

        def entry_rows(self, dossiers, fichiers):
            return []

        def on_file(self, row):
            pass

        def confirm(self):
            pass

        # Le commun.
        def refresh(self, focus_path=None, keep_focus=False):
            """Relit le dossier courant et refait la liste. Le focus va à la
            ligne de `focus_path`, reste à sa place avec `keep_focus`, sinon
            va au premier dossier ou fichier, à défaut à la première ligne
            qu'on active. `readable` dit si la dernière lecture a réussi ;
            elle précède `top_rows`, qui peut en dépendre."""
            ancien = self.walker.focus if keep_focus else None
            libelle = self.current_path or t("Storage volumes")
            self._path.set_text(("path", visible(libelle)))
            self._summary.set_text(self.summary_text())
            try:
                dossiers, fichiers = self.backend.listing(self.current_path)
            except OSError as exc:
                self.readable = False
                message = self.backend.unreadable(self.current_path, exc)
                entries = [_Row("error", visible(message), "error")]
            else:
                self.readable = True
                entries = self.entry_rows(dossiers, fichiers)
            rows = []
            if self.backend.parent(self.current_path) is not None:
                rows.append(_Row("up", ".."))
            rows.extend(self.top_rows())
            rows.extend(entries)
            self.walker[:] = rows
            cible = None
            if ancien is not None and ancien < len(rows):
                cible = ancien
            for i, row in enumerate(rows):
                if cible is not None:
                    break
                if focus_path is not None:
                    if row.name is not None and self.path_of(row) == focus_path:
                        cible = i
                elif row.kind in ("dir", "file"):
                    cible = i
            if cible is None:
                cible = next((i for i, r in enumerate(rows) if r.selectable()), None)
            if cible is not None:
                self.walker.set_focus(cible)

        def path_of(self, row):
            return self.backend.child(self.current_path, row.name)

        def focused(self):
            return self.walker.get_focus()[0] if len(self.walker) else None

        def set_status(self, texte):
            self._status.set_text(("status", texte))

        def status_text(self):
            return self._status.text

        def keypress(self, size, key):
            if self.prompt is not None:
                return self.prompt_keypress(size, key)
            key = super().keypress(size, key)
            action = self.KEYMAP.get(key) if isinstance(key, str) else None
            if action is None:
                return key
            getattr(self, action)()
            return None

        def prompt_keypress(self, size, key):
            return self.frame.keypress(size, key)

        def activate(self):
            row = self.focused()
            if row is None:
                return
            if row.kind == "up":
                self.go_up()
            elif row.kind == "confirm":
                self.confirm()
            elif row.kind == "dir":
                self.open(row.name)
            elif row.kind == "file":
                self.on_file(row)

        def go_up(self):
            parent = self.backend.parent(self.current_path)
            if parent is None:
                return
            venu_de = self.current_path
            self.current_path = parent
            self.set_status("")
            self.refresh(focus_path=venu_de)

        def open(self, name):
            self.current_path = self.backend.child(self.current_path, name)
            self.set_status("")
            self.refresh()

        def finish(self, choice):
            self.result = choice
            exit_program()

        def cancel(self):
            self.result = None
            exit_program()

        def type_instead(self):
            self.finish(Choice("type", None, self.current_path))

        def run(self):
            """Ouvre le navigateur au terminal ; rend `result`."""
            palette = [
                ("header", "white,bold", "dark blue"),
                ("path", "dark cyan", ""),
                ("footer", "dark cyan", ""),
                ("status", "yellow", ""),
                ("entry", "", ""),
                ("dim", "dark gray", ""),
                ("confirm", "light green", ""),
                ("error", "light red", ""),
                ("focus", "white", "dark green", "bold"),
            ]
            urwid.MainLoop(self, palette).run()
            return self.result

    class PathPicker(_Picker):
        """Marque des fichiers et des dossiers, à travers les dossiers.

        Espace marque ou démarque la ligne focalisée ; Entrée ouvre un
        dossier et marque un fichier ; « s » ou la ligne « ✓ » rend
        Choice("paths", chemins dans l'ordre du marquage, dossier courant).
        Un fichier que `accept(nom)` refuse s'affiche atténué et reste
        marquable : c'est l'appelant qui juge les fichiers, à leur contenu."""

        KEYMAP = dict(_Picker.KEYMAP, **{" ": "toggle"})

        def __init__(self, start, backend=None, accept=None, title=""):
            self.accept = accept or (lambda _nom: True)
            # chemin -> (nom, est un dossier), dans l'ordre du marquage.
            self.marked = {}
            super().__init__(start, backend or LocalBackend(hidden=False), title)

        def keys_text(self):
            return t(
                "↑↓ move · Enter: open a folder, mark a file · Space: mark · ←: parent · s: confirm · t: type the paths · q: cancel"
            )

        def summary_text(self):
            if not self.marked:
                return t("Nothing marked yet: Space marks a file or a folder.")
            noms = ", ".join(
                visible(nom) + ("/" if dossier else "")
                for nom, dossier in self.marked.values()
            )
            return t("{count} marked: {names}").format(
                count=len(self.marked), names=noms
            )

        def _case(self, chemin):
            return "[x]" if chemin in self.marked else "[ ]"

        def top_rows(self):
            libelle = t("Confirm the {count} marked item(s)")
            return [
                _Row(
                    "confirm", "✓ " + libelle.format(count=len(self.marked)), "confirm"
                )
            ]

        def entry_rows(self, dossiers, fichiers):
            rows = []
            for nom in dossiers:
                case = self._case(self.backend.child(self.current_path, nom))
                rows.append(_Row("dir", f"{case} {visible(nom)}/", "entry", nom))
            for nom in fichiers:
                case = self._case(self.backend.child(self.current_path, nom))
                style = "entry" if self.accept(nom) else "dim"
                rows.append(_Row("file", f"{case} {visible(nom)}", style, nom))
            return rows

        def toggle(self):
            row = self.focused()
            if row is None or row.kind not in ("dir", "file"):
                return
            chemin = self.path_of(row)
            if chemin in self.marked:
                del self.marked[chemin]
            else:
                self.marked[chemin] = (row.name, row.kind == "dir")
            self.refresh(keep_focus=True)

        def on_file(self, row):
            self.toggle()

        def marked_paths(self):
            return list(self.marked)

        def confirm(self):
            if not self.marked:
                self.set_status(
                    t(
                        "Nothing marked: Space marks a file or a folder, then s confirms."
                    )
                )
                return
            self.finish(Choice("paths", self.marked_paths(), self.current_path))

    class FolderPicker(_Picker):
        """Choisit un dossier du fond, ou nomme un nouveau dossier.

        Seuls les dossiers se listent ; les fichiers du dossier courant se
        comptent sur une ligne atténuée. « s » ou la ligne « ✓ » rend
        Choice("folder", dossier courant, …) quand `backend.can_choose` le
        permet et que le dossier s'est lu : un dossier illisible, absent ou
        sur un appareil parti, ne se choisit pas avant d'avoir été relu.
        « n » ouvre une invite quand `new_folder` est donné et que
        `backend.can_create` le permet : le nom passe par
        `new_folder(texte)`, qui rend le nom retenu ou None (`refused_name`
        s'affiche alors), puis Choice("new", (dossier courant, nom), …).
        Rien ne se crée ici : l'appelant crée le dossier après sa propre
        confirmation. « r » fait oublier au fond le cache du dossier."""

        KEYMAP = dict(_Picker.KEYMAP, **{"n": "start_prompt", "r": "reload"})

        def __init__(self, start, backend, title="", new_folder=None, refused_name=""):
            self.new_folder = new_folder
            self.refused_name = refused_name
            super().__init__(start, backend, title)

        def keys_text(self):
            return t(
                "↑↓ move · Enter: open · ←: parent · s: choose this folder · n: new folder here · r: reread · t: type the path · q: cancel"
            )

        def top_rows(self):
            if not self.readable or not self.backend.can_choose(self.current_path):
                return []
            return [_Row("confirm", "✓ " + t("Choose this folder"), "confirm")]

        def entry_rows(self, dossiers, fichiers):
            rows = [_Row("dir", f"{visible(nom)}/", "entry", nom) for nom in dossiers]
            if fichiers:
                message = t("{count} file(s) here, not listed")
                rows.append(_Row("note", message.format(count=len(fichiers)), "dim"))
            return rows

        def confirm(self):
            if not self.backend.can_choose(self.current_path):
                self.set_status(
                    t(
                        "This folder cannot be chosen: open a folder inside it, or n names a new one here."
                    )
                )
                return
            if not self.readable:
                self.set_status(
                    t(
                        "This folder cannot be read: r rereads it, ← goes back to the parent."
                    )
                )
                return
            self.finish(Choice("folder", self.current_path, self.current_path))

        def reload(self):
            self.backend.forget(self.current_path)
            self.refresh(keep_focus=True)

        def start_prompt(self):
            if self.new_folder is None or not self.backend.can_create(
                self.current_path
            ):
                self.set_status(t("No new folder here: open a folder first."))
                return
            self.prompt = urwid.Edit(
                t("Name of the new folder (Enter: confirm, Esc: back): ")
            )
            self.frame.footer = urwid.Pile([self._status, self.prompt])
            self.frame.focus_position = "footer"

        def close_prompt(self):
            self.prompt = None
            self.frame.footer = urwid.Pile([self._status, self._keys])
            self.frame.focus_position = "body"

        def prompt_keypress(self, size, key):
            if key == "esc":
                self.close_prompt()
                return None
            if key == "enter":
                nom = self.new_folder(self.prompt.edit_text)
                if nom is None:
                    self.set_status(self.refused_name)
                    return None
                self.finish(Choice("new", (self.current_path, nom), self.current_path))
                return None
            return self.frame.keypress(size, key)

    return {"PathPicker": PathPicker, "FolderPicker": FolderPicker}


def pick_paths(start, accept=None, backend=None, title=""):
    """Ouvre un PathPicker au terminal ; rend son Choice, ou None."""
    return _pickers()["PathPicker"](
        start, backend=backend, accept=accept, title=title
    ).run()


def pick_folder(start, backend, title="", new_folder=None, refused_name=""):
    """Ouvre un FolderPicker au terminal ; rend son Choice, ou None."""
    return _pickers()["FolderPicker"](
        start,
        backend=backend,
        title=title,
        new_folder=new_folder,
        refused_name=refused_name,
    ).run()


def exit_program():
    """Exits the program."""
    import urwid

    raise urwid.ExitMainLoop()
