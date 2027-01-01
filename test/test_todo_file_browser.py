#!/usr/bin/env python3
# © 2021-2026 TechnoLibre (http://www.technolibre.ca)
# License AGPL-3.0 or later (http://www.gnu.org/licenses/agpl)

"""Le sélecteur de fichier : choisir doit fermer l'écran, annuler doit exister.

Le défaut que ces tests verrouillent : un `select_file` qui appelle le
callback sans quitter la boucle urwid enregistre le choix et laisse l'écran
ouvert, sans aucune touche pour le fermer — le sélecteur paraît figé au
moment précis où il vient de faire son travail. Seul Ctrl+C en sort, ce qui
abandonne l'opération.

`ExitMainLoop` est ce qui termine une boucle urwid : la lever EST la
fermeture. Ces tests l'attendent donc comme un succès, pas comme une erreur.
"""

import os
import shutil
import tempfile
import unittest

import urwid

from script.todo import todo_file_browser as tfb
from script.todo.todo_file_browser import FileBrowser

TAILLE = (80, 24)


class BrowserCase(unittest.TestCase):
    def setUp(self):
        self.directory = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.directory)
        open(os.path.join(self.directory, "sauvegarde.zip"), "w").close()
        os.mkdir(os.path.join(self.directory, "sous_dossier"))
        self.chosen = []

    def browser(self, **kwargs):
        return FileBrowser(self.directory, self.chosen.append, **kwargs)

    def button(self, browser, label):
        for widget in browser.list_walker:
            if isinstance(widget, urwid.Button) and widget.label == label:
                return widget
        raise AssertionError(f"bouton '{label}' absent")


class TestChoosingClosesTheBrowser(BrowserCase):
    def test_selecting_a_file_reports_it_and_ends_the_loop(self):
        browser = self.browser()
        with self.assertRaises(urwid.ExitMainLoop):
            browser.select_file(self.button(browser, "sauvegarde.zip"))
        self.assertEqual(self.chosen, [os.path.join(self.directory, "sauvegarde.zip")])

    def test_selecting_a_directory_reports_it_and_ends_the_loop(self):
        browser = self.browser(open_dir=True)
        with self.assertRaises(urwid.ExitMainLoop):
            browser.select_directory(self.button(browser, "."))
        self.assertEqual(self.chosen, [self.directory])


class TestNavigatingDoesNotClose(BrowserCase):
    """Se déplacer n'est pas choisir : la boucle doit continuer."""

    def test_entering_a_directory(self):
        browser = self.browser()
        browser.open_directory(self.button(browser, "sous_dossier/"))
        self.assertEqual(
            browser.current_path, os.path.join(self.directory, "sous_dossier")
        )
        self.assertEqual(self.chosen, [])

    def test_going_up(self):
        browser = self.browser()
        browser.go_up_directory(None)
        self.assertEqual(browser.current_path, os.path.dirname(self.directory))
        self.assertEqual(self.chosen, [])

    def test_arrow_keys_do_not_quit(self):
        browser = self.browser()
        for key in ("up", "down", "enter", "a"):
            browser.unhandled_input(key)
        self.assertEqual(self.chosen, [])


class TestCancelling(BrowserCase):
    """Sortir sans choisir doit être possible.

    Toutes les autres sorties sélectionnent quelque chose. Un appelant qui
    propose une solution de rechange — taper un chemin — ne devient
    atteignable que si l'on peut renoncer.
    """

    def test_q_and_escape_quit_without_choosing(self):
        for key in ("q", "Q", "esc"):
            browser = self.browser()
            with self.assertRaises(urwid.ExitMainLoop):
                browser.unhandled_input(key)
            self.assertEqual(self.chosen, [], key)


class TestListing(BrowserCase):
    def test_files_are_offered_when_picking_a_file(self):
        labels = [
            w.label for w in self.browser().list_walker if isinstance(w, urwid.Button)
        ]
        self.assertIn("sauvegarde.zip", labels)
        self.assertIn("sous_dossier/", labels)

    def test_files_are_hidden_when_picking_a_directory(self):
        labels = [
            w.label
            for w in self.browser(open_dir=True).list_walker
            if isinstance(w, urwid.Button)
        ]
        self.assertNotIn("sauvegarde.zip", labels)
        self.assertIn(".", labels)

    def test_an_unreadable_directory_does_not_crash(self):
        browser = self.browser()
        browser.current_path = os.path.join(self.directory, "nowhere")
        browser.refresh_list()
        self.assertTrue(len(browser.list_walker) >= 1)


class TestLocalBackend(unittest.TestCase):
    """Le disque local : dossiers puis fichiers, chacun sans casse."""

    def setUp(self):
        self.directory = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.directory)
        for nom in ("b.mp3", "A.wav", ".cache.mp3"):
            open(os.path.join(self.directory, nom), "w").close()
        for nom in ("Zed", "alpha", ".config"):
            os.mkdir(os.path.join(self.directory, nom))

    def test_listing_separates_and_sorts(self):
        dossiers, fichiers = tfb.LocalBackend().listing(self.directory)
        self.assertEqual([".config", "alpha", "Zed"], dossiers)
        self.assertEqual([".cache.mp3", "A.wav", "b.mp3"], fichiers)

    def test_hidden_names_can_be_left_out(self):
        dossiers, fichiers = tfb.LocalBackend(hidden=False).listing(self.directory)
        self.assertEqual(["alpha", "Zed"], dossiers)
        self.assertEqual(["A.wav", "b.mp3"], fichiers)

    def test_an_absent_folder_raises(self):
        with self.assertRaises(OSError):
            tfb.LocalBackend().listing(os.path.join(self.directory, "nowhere"))

    def test_the_filesystem_root_has_no_parent(self):
        fond = tfb.LocalBackend()
        self.assertIsNone(fond.parent(os.path.abspath(os.sep)))
        self.assertEqual(os.path.dirname(self.directory), fond.parent(self.directory))


def focaliser(navigateur, libelle):
    """Met le focus sur l'entrée dont le libellé contient `libelle`."""
    for i, widget in enumerate(navigateur.walker):
        if widget.selectable() and libelle in widget.text:
            navigateur.walker.set_focus(i)
            return widget
    raise AssertionError(f"entrée '{libelle}' absente")


class PickerCase(unittest.TestCase):
    def setUp(self):
        self.directory = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.directory)
        self.album = os.path.join(self.directory, "Album")
        os.mkdir(self.album)
        for nom in ("01 a.mp3", "02 b.wav"):
            open(os.path.join(self.album, nom), "w").close()
        for nom in ("song.mp3", "notes.txt", ".hidden.mp3"):
            open(os.path.join(self.directory, nom), "w").close()

    def picker(self):
        return tfb.PathPicker(
            self.directory,
            backend=tfb.LocalBackend(hidden=False),
            accept=lambda nom: nom.endswith((".mp3", ".wav")),
            title="Test",
        )


class TestPathPicker(PickerCase):
    """Plusieurs fichiers et dossiers se marquent, à travers les dossiers."""

    def test_space_marks_and_unmarks_a_file(self):
        p = self.picker()
        focaliser(p, "song.mp3")
        p.keypress(TAILLE, " ")
        self.assertEqual([os.path.join(self.directory, "song.mp3")], p.marked_paths())
        self.assertIn("[x] song.mp3", focaliser(p, "song.mp3").text)
        p.keypress(TAILLE, " ")
        self.assertEqual([], p.marked_paths())

    def test_enter_marks_a_file_and_opens_a_folder(self):
        p = self.picker()
        focaliser(p, "song.mp3")
        p.keypress(TAILLE, "enter")
        self.assertEqual(1, len(p.marked_paths()))
        focaliser(p, "Album/")
        p.keypress(TAILLE, "enter")
        self.assertEqual(self.album, p.current_path)

    def test_marks_survive_navigation_and_keep_their_order(self):
        p = self.picker()
        focaliser(p, "song.mp3")
        p.keypress(TAILLE, " ")
        focaliser(p, "Album/")
        p.keypress(TAILLE, "enter")
        focaliser(p, "02 b.wav")
        p.keypress(TAILLE, " ")
        p.keypress(TAILLE, "left")
        self.assertEqual(self.directory, p.current_path)
        self.assertIn("[x] song.mp3", focaliser(p, "song.mp3").text)
        focaliser(p, "Album/")
        p.keypress(TAILLE, " ")
        self.assertEqual(
            [
                os.path.join(self.directory, "song.mp3"),
                os.path.join(self.album, "02 b.wav"),
                self.album,
            ],
            p.marked_paths(),
        )
        self.assertIn("3", p.summary_text())

    def test_confirm_returns_the_marked_paths_and_ends_the_loop(self):
        p = self.picker()
        focaliser(p, "Album/")
        p.keypress(TAILLE, " ")
        with self.assertRaises(urwid.ExitMainLoop):
            p.keypress(TAILLE, "s")
        self.assertEqual(tfb.Choice("paths", [self.album], self.directory), p.result)

    def test_the_confirm_row_confirms_too(self):
        p = self.picker()
        focaliser(p, "song.mp3")
        p.keypress(TAILLE, " ")
        focaliser(p, "✓")
        with self.assertRaises(urwid.ExitMainLoop):
            p.keypress(TAILLE, "enter")
        self.assertEqual("paths", p.result.action)

    def test_confirm_with_nothing_marked_stays_open(self):
        p = self.picker()
        p.keypress(TAILLE, "s")
        self.assertIsNone(p.result)
        self.assertTrue(p.status_text())

    def test_typing_instead_and_cancelling(self):
        p = self.picker()
        with self.assertRaises(urwid.ExitMainLoop):
            p.keypress(TAILLE, "t")
        self.assertEqual("type", p.result.action)
        for key in ("q", "esc"):
            p = self.picker()
            focaliser(p, "song.mp3")
            p.keypress(TAILLE, " ")
            with self.assertRaises(urwid.ExitMainLoop):
                p.keypress(TAILLE, key)
            self.assertIsNone(p.result, key)

    def test_other_files_are_dimmed_and_hidden_names_left_out(self):
        p = self.picker()
        self.assertEqual("dim", focaliser(p, "notes.txt").attr)
        self.assertEqual("entry", focaliser(p, "song.mp3").attr)
        self.assertFalse(any(".hidden" in w.text for w in p.walker))

    def test_a_name_with_control_characters_prints_as_question_marks(self):
        open(os.path.join(self.directory, "bad\x1b[31m.mp3"), "w").close()
        p = self.picker()
        textes = " ".join(w.text for w in p.walker)
        self.assertNotIn("\x1b", textes)
        self.assertIn("bad?[31m.mp3", textes)

    def test_the_focus_starts_on_the_first_entry(self):
        p = self.picker()
        self.assertEqual("[ ] Album/", p.focused().text)
        p.keypress(TAILLE, " ")
        self.assertEqual([self.album], p.marked_paths())

    def test_arrows_and_other_keys_do_not_quit(self):
        p = self.picker()
        for key in ("down", "up", "page down", "x"):
            p.keypress(TAILLE, key)
        self.assertIsNone(p.result)


class FakeBackend:
    """Une arborescence en dictionnaire : chemin -> (dossiers, fichiers) ;
    un chemin absent de `arbre` ne se lit pas. La racine est « / »."""

    def __init__(self, arbre, choisissables=None):
        self.arbre = arbre
        self.choisissables = choisissables
        self.oublies = []

    def normalize(self, chemin):
        return chemin

    def listing(self, chemin):
        if chemin not in self.arbre:
            raise OSError("absent")
        return self.arbre[chemin]

    def parent(self, chemin):
        return None if chemin == "/" else os.path.dirname(chemin)

    def child(self, chemin, nom):
        return os.path.join(chemin, nom)

    def can_choose(self, chemin):
        return self.choisissables is None or chemin in self.choisissables

    def can_create(self, chemin):
        return chemin != "/"

    def unreadable(self, chemin, _exc):
        return f"unreadable {chemin}"

    def forget(self, chemin=None):
        self.oublies.append(chemin)


class TestFolderPicker(unittest.TestCase):
    ARBRE = {
        "/": (["Music"], []),
        "/Music": (["Album A", "Album B"], ["x.mp3", "y.mp3"]),
        "/Music/Album A": ([], []),
    }

    def picker(self, depart="/Music", **kwargs):
        kwargs.setdefault("new_folder", lambda nom: nom.strip() or None)
        kwargs.setdefault("refused_name", "refused")
        return tfb.FolderPicker(
            depart, backend=FakeBackend(self.ARBRE, **kwargs.pop("fond", {})),
            title="Test", **kwargs,
        )  # fmt: skip

    def test_folders_are_listed_and_files_only_counted(self):
        p = self.picker()
        textes = [w.text for w in p.walker]
        self.assertIn("Album A/", " ".join(textes))
        self.assertFalse(any("x.mp3" in t for t in textes))
        self.assertTrue(
            any("2" in t and not w.selectable() for t, w in zip(textes, p.walker))
        )

    def test_choosing_the_current_folder(self):
        p = self.picker()
        focaliser(p, "Album A/")
        p.keypress(TAILLE, "enter")
        with self.assertRaises(urwid.ExitMainLoop):
            p.keypress(TAILLE, "s")
        self.assertEqual(
            tfb.Choice("folder", "/Music/Album A", "/Music/Album A"), p.result
        )

    def test_a_folder_that_cannot_be_chosen_stays_open(self):
        p = self.picker(fond={"choisissables": {"/Music/Album A"}})
        self.assertFalse(any("✓" in w.text for w in p.walker))
        p.keypress(TAILLE, "s")
        self.assertIsNone(p.result)
        self.assertTrue(p.status_text())

    def test_the_top_has_no_parent_row(self):
        p = self.picker(depart="/")
        self.assertFalse(any(w.text == ".." for w in p.walker))
        p.keypress(TAILLE, "left")
        self.assertEqual("/", p.current_path)

    def test_new_folder_refused_then_accepted(self):
        p = self.picker(new_folder=lambda nom: None if "/" in nom else nom.strip())
        p.keypress(TAILLE, "n")
        self.assertIsNotNone(p.prompt)
        for c in "a/b":
            p.keypress(TAILLE, c)
        p.keypress(TAILLE, "enter")
        self.assertIsNone(p.result)
        self.assertIn("refused", p.status_text())
        p.prompt.set_edit_text(" Nouvel été ")
        with self.assertRaises(urwid.ExitMainLoop):
            p.keypress(TAILLE, "enter")
        self.assertEqual(
            tfb.Choice("new", ("/Music", "Nouvel été"), "/Music"), p.result
        )

    def test_typing_q_in_the_prompt_does_not_quit_and_esc_closes_it(self):
        p = self.picker()
        p.keypress(TAILLE, "n")
        p.keypress(TAILLE, "q")
        self.assertEqual("q", p.prompt.edit_text)
        p.keypress(TAILLE, "esc")
        self.assertIsNone(p.prompt)
        self.assertIsNone(p.result)

    def test_no_new_folder_where_it_cannot_be_created(self):
        p = self.picker(depart="/")
        p.keypress(TAILLE, "n")
        self.assertIsNone(p.prompt)
        self.assertTrue(p.status_text())

    def test_a_listing_error_shows_a_line_and_parent_still_works(self):
        p = self.picker()
        focaliser(p, "Album B/")
        p.keypress(TAILLE, "enter")
        self.assertIn("unreadable /Music/Album B", " ".join(w.text for w in p.walker))
        p.keypress(TAILLE, "backspace")
        self.assertEqual("/Music", p.current_path)

    def test_an_unreadable_folder_cannot_be_chosen_until_reread(self):
        arbre = dict(self.ARBRE)
        p = tfb.FolderPicker(
            "/Music/Album B", backend=FakeBackend(arbre), title="Test"
        )
        self.assertFalse(any("✓" in w.text for w in p.walker))
        p.keypress(TAILLE, "s")
        self.assertIsNone(p.result)
        self.assertTrue(p.status_text())
        arbre["/Music/Album B"] = ([], [])
        p.keypress(TAILLE, "r")
        self.assertTrue(any("✓" in w.text for w in p.walker))
        with self.assertRaises(urwid.ExitMainLoop):
            p.keypress(TAILLE, "s")
        self.assertEqual("/Music/Album B", p.result.value)

    def test_reread_forgets_the_cache(self):
        p = self.picker()
        p.keypress(TAILLE, "r")
        self.assertEqual(["/Music"], p.backend.oublies)

    def test_typing_instead_and_cancelling(self):
        p = self.picker()
        with self.assertRaises(urwid.ExitMainLoop):
            p.keypress(TAILLE, "t")
        self.assertEqual("type", p.result.action)
        p = self.picker()
        with self.assertRaises(urwid.ExitMainLoop):
            p.keypress(TAILLE, "esc")
        self.assertIsNone(p.result)


if __name__ == "__main__":
    unittest.main()
