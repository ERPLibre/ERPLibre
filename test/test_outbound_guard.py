#!/usr/bin/env python3
# © 2021-2026 TechnoLibre (http://www.technolibre.ca)
# License AGPL-3.0 or later (http://www.gnu.org/licenses/agpl)

"""Le verrou des envois, armé dans chaque processus Python d'une
migration par sitecustomize.

Les modules et classes d'Odoo sont remplacés par des faux de même nom ;
le comportement réel a été éprouvé à part dans des shells Odoo 12 et 18.
"""

import importlib.machinery
import json
import os
import subprocess
import sys
import tempfile
import types
import unittest
from pathlib import Path
from unittest import mock

RACINE = Path(__file__).resolve().parent.parent
GARDE = RACINE / "script" / "odoo" / "outbound_guard"
sys.path.insert(0, str(GARDE))

import erplibre_outbound_guard as og  # noqa: E402

from script.todo import todo_upgrade as tu  # noqa: E402


class Journal(unittest.TestCase):
    def setUp(self):
        self.dossier = tempfile.TemporaryDirectory()
        self.addCleanup(self.dossier.cleanup)
        self.chemin = os.path.join(self.dossier.name, "j.jsonl")
        patcher = mock.patch.dict(os.environ, {og.JOURNAL_ENV: self.chemin})
        patcher.start()
        self.addCleanup(patcher.stop)

    def lignes(self):
        if not os.path.exists(self.chemin):
            return []
        with open(self.chemin) as fh:
            return [json.loads(ligne) for ligne in fh]


def faux_module(nom, **classes):
    module = types.ModuleType(nom)
    for nom_classe, methodes in classes.items():
        classe = type(nom_classe, (), dict(methodes))
        classe.__module__ = nom
        setattr(module, nom_classe, classe)
    return module


class FauxEnregistrement:
    ids = [7, 8]

    def __len__(self):
        return 2


class TestPatch(Journal):
    def test_mail_send_keeps_the_queue_and_is_journaled(self):
        appels = []
        module = faux_module(
            "odoo.addons.mail.models.mail_mail",
            MailMail={
                "send": lambda self, **k: appels.append("send"),
                "_send": lambda self, **k: appels.append("_send"),
            },
        )
        self.assertEqual(sorted(og.patch(module)), ["MailMail._send", "MailMail.send"])
        enr = FauxEnregistrement()
        self.assertTrue(module.MailMail.send(enr))
        self.assertTrue(module.MailMail._send(enr))
        self.assertEqual(appels, [])
        evenements = [l["event"] for l in self.lignes()]
        self.assertEqual(evenements.count("mail_blocked"), 2)

    def test_smtp_raises_the_delivery_error_never_fakes_success(self):
        class MailDeliveryException(Exception):
            pass

        module = faux_module(
            "odoo.addons.base.models.ir_mail_server",
            IrMailServer={
                "send_email": lambda self, m: "sent",
                "connect": lambda self: 1,
            },
        )
        module.MailDeliveryException = MailDeliveryException
        og.patch(module)
        with mock.patch.dict(sys.modules, {module.__name__: module}):
            with self.assertRaises(MailDeliveryException):
                module.IrMailServer.send_email(FauxEnregistrement(), "m")
            with self.assertRaises(MailDeliveryException):
                module.IrMailServer.connect(FauxEnregistrement())

    def test_odoo_12_two_argument_exception(self):
        class Ancienne(Exception):
            def __init__(self, nom, valeur):
                super().__init__(nom, valeur)

        module = faux_module(
            "odoo.addons.base.models.ir_mail_server",
            IrMailServer={"send_email": lambda self, m: "sent"},
        )
        module.MailDeliveryException = Ancienne
        og.patch(module)
        with mock.patch.dict(sys.modules, {module.__name__: module}):
            with self.assertRaises(Ancienne):
                module.IrMailServer.send_email(FauxEnregistrement(), "m")

    def test_cron_classmethod_blocked_once_per_database(self):
        lances = []
        module = faux_module(
            "odoo.addons.base.models.ir_cron",
            ir_cron={"_process_jobs": classmethod(lambda cls, db: lances.append(db))},
        )
        og.patch(module)
        module.ir_cron._process_jobs("x_base")
        module.ir_cron._process_jobs("x_base")
        self.assertEqual(lances, [])
        crons = [l for l in self.lignes() if l["event"] == "cron_blocked"]
        self.assertEqual([c["db"] for c in crons], ["x_base"])

    def test_backup_and_fetchmail_do_nothing(self):
        faits = []
        for nom, classe, methodes in (
            (
                "odoo.addons.auto_backup.models.db_backup",
                "DbBackup",
                ("action_backup", "action_backup_all", "cleanup"),
            ),
            ("odoo.addons.mail.models.fetchmail", "FetchmailServer", ("fetch_mail",)),
        ):
            module = faux_module(
                nom,
                **{classe: {m: (lambda self, m=m: faits.append(m)) for m in methodes}},
            )
            og.patch(module)
            for m in methodes:
                self.assertTrue(
                    getattr(getattr(module, classe), m)(FauxEnregistrement())
                )
        self.assertEqual(faits, [])

    def test_a_class_imported_from_elsewhere_is_left_alone(self):
        module = faux_module("odoo.addons.mail.models.mail_mail")
        etrangere = type("Autre", (), {"_send": lambda self: "x"})
        etrangere.__module__ = "x_ailleurs"
        module.Autre = etrangere
        self.assertEqual(og.patch(module), [])


class TestInstall(unittest.TestCase):
    def test_nothing_without_the_variable(self):
        with mock.patch.dict(os.environ, {}, clear=True):
            self.assertFalse(og.install())

    def test_a_real_python_process_is_armed_by_sitecustomize(self):
        # Un processus Python neuf, PYTHONPATH sur le dossier : le chercheur
        # d'import est en place sans rien appeler.
        env = dict(os.environ, PYTHONPATH=str(GARDE), **{og.GUARD_ENV: "1"})
        sortie = subprocess.run(
            [
                sys.executable,
                "-c",
                "import sys; print(any(type(c).__name__ == '_Chercheur'"
                " for c in sys.meta_path))",
            ],
            env=env,
            capture_output=True,
            text=True,
        )
        self.assertEqual(sortie.stdout.strip(), "True")
        env[og.GUARD_ENV] = "0"
        sortie = subprocess.run(
            [
                sys.executable,
                "-c",
                "import sys; print(any(type(c).__name__ =="
                " '_Chercheur' for c in sys.meta_path))",
            ],
            env=env,
            capture_output=True,
            text=True,
        )
        self.assertEqual(sortie.stdout.strip(), "False")


def python2():
    """Un interpréteur Python 2.7 : le venv d'Odoo 8 à 10 du checkout,
    sinon pyenv, sinon le PATH ; None s'il n'y en a aucun."""
    candidats = sorted(RACINE.glob(".venv.odoo*_python2.7*/bin/python"))
    candidats += sorted(Path.home().glob(".pyenv/versions/2.7*/bin/python"))
    for chemin in candidats:
        if chemin.is_file():
            return str(chemin)
    import shutil

    return shutil.which("python2.7")


class TestPython2Protocol(unittest.TestCase):
    """find_module et load_module, le protocole d'import de Python 2.7 :
    Python 2 les appelle sur chaque chercheur, à chaque import."""

    def setUp(self):
        self.dossier = tempfile.TemporaryDirectory()
        self.addCleanup(self.dossier.cleanup)
        paquet = Path(self.dossier.name) / "x_paquet_garde"
        paquet.mkdir()
        (paquet / "__init__.py").write_text("")
        (paquet / "mail_mail.py").write_text(
            "class Mail(object):\n"
            "    def send(self):\n"
            "        return 'envoyé'\n"
        )
        sys.path.insert(0, self.dossier.name)
        self.addCleanup(sys.path.remove, self.dossier.name)
        self.nom = "x_paquet_garde.mail_mail"
        self.addCleanup(sys.modules.pop, self.nom, None)
        self.addCleanup(sys.modules.pop, "x_paquet_garde", None)
        patcher = mock.patch.dict(og.TARGETS, {self.nom: og._MAIL})
        patcher.start()
        self.addCleanup(patcher.stop)

    def test_any_other_name_is_left_to_the_ordinary_import(self):
        chercheur = og._Chercheur()
        self.assertIsNone(chercheur.find_module("encodings.idna"))
        self.assertIsNone(chercheur.find_module("json", None))

    def test_a_target_is_imported_then_patched(self):
        chercheur = og._Chercheur()
        self.assertIs(chercheur.find_module(self.nom), chercheur)
        with mock.patch.object(og, "journal"):
            module = chercheur.load_module(self.nom)
        self.assertIs(sys.modules[self.nom], module)
        self.assertIs(module.Mail().send(), True)
        self.assertEqual(og._en_cours, set())

    def test_the_finder_steps_aside_while_it_loads(self):
        chercheur = og._Chercheur()
        vus = []
        vrai = importlib.import_module

        def espion(nom):
            vus.append(chercheur.find_module(nom))
            return vrai(nom)

        with (
            mock.patch("importlib.import_module", espion),
            mock.patch.object(og, "journal"),
        ):
            chercheur.load_module(self.nom)
        self.assertEqual(vus, [None])

    def test_both_odoo_package_names_write_the_armed_line(self):
        for racine in ("odoo", "openerp"):
            with self.subTest(racine=racine):
                chercheur = og._Chercheur()
                self.assertIs(chercheur.find_module(racine), chercheur)


    @unittest.skipUnless(python2(), "aucun interpréteur Python 2.7")
    def test_a_real_python_2_process_starts_armed(self):
        env = dict(os.environ, PYTHONPATH=str(GARDE), **{og.GUARD_ENV: "1"})
        env.pop(og.JOURNAL_ENV, None)
        sortie = subprocess.run(
            [
                python2(),
                "-c",
                "import encodings.idna, json, sys;"
                " print(any(type(c).__name__ == '_Chercheur'"
                " for c in sys.meta_path))",
            ],
            env=env,
            capture_output=True,
            text=True,
            stdin=subprocess.DEVNULL,
        )
        self.assertEqual(sortie.returncode, 0, sortie.stderr)
        self.assertEqual(sortie.stdout.strip(), "True")


class TestCronOdoo8(Journal):
    def test_acquire_job_says_nothing_to_take(self):
        """Le fil des tâches d'Odoo 8 et 9 rappelle _acquire_job tant
        qu'elle rend vrai."""
        rien = og.no_cron_job(lambda cls, db_name: True)
        with mock.patch.object(og, "_deja", set()):
            self.assertIs(rien(object, "x_base"), False)
            self.assertIs(rien(object, "x_base"), False)
        self.assertEqual(
            [ligne["event"] for ligne in self.lignes()], ["cron_blocked"]
        )


def modules_vises(racine_version):
    """{module importé: rôle} des fichiers que le verrou doit couvrir dans
    les sources d'une version d'Odoo : odoo<V>/odoo."""
    source = racine_version / "odoo"
    paquet = "openerp" if (source / "openerp").is_dir() else "odoo"
    # {fichier: (rôle, addons qui DÉFINISSENT le modèle)}. Un autre addon
    # qui porte un fichier du même nom l'étend par _inherit, et son super()
    # aboutit à la méthode remplacée.
    roles = {
        "mail_mail.py": ("mail", ("mail",)),
        "ir_mail_server.py": ("smtp", ("base",)),
        "fetchmail.py": ("fetchmail", ("fetchmail", "mail")),
        "ir_cron.py": ("cron", ("base",)),
    }
    trouves = {}
    for addons in (source / "addons", source / paquet / "addons"):
        for fichier in addons.glob("*/**/*.py"):
            role, definissent = roles.get(fichier.name, (None, ()))
            if role is None or "tests" in fichier.parts:
                continue
            module = fichier.relative_to(addons).with_suffix("")
            if module.parts[0] not in definissent:
                continue
            nom = ".".join((paquet, "addons") + module.parts)
            trouves[nom] = role
    return trouves


class TestTargetsCoverEveryVersion(unittest.TestCase):
    """Chaque version d'Odoo du checkout : ses fichiers de courriel, de
    relève et de tâches planifiées sont dans TARGETS sous le nom même
    qu'Odoo leur donne à l'import."""

    def test_each_installed_version(self):
        versions = sorted(RACINE.glob("odoo*.0"))
        if not versions:
            self.skipTest("aucune version d'Odoo dans ce checkout")
        for version in versions:
            for nom, role in modules_vises(version).items():
                with self.subTest(version=version.name, module=nom):
                    self.assertTrue(nom in og.TARGETS, role)

class TestPilot(unittest.TestCase):
    def test_arm_sets_the_environment_for_every_child(self):
        obj = tu.TodoUpgrade.__new__(tu.TodoUpgrade)
        with (
            tempfile.TemporaryDirectory() as dossier,
            mock.patch.dict(os.environ, {"PYTHONPATH": "/x_existant"}),
            mock.patch("builtins.print"),
        ):
            ancien = os.getcwd()
            os.chdir(dossier)
            try:
                journal = tu.TodoUpgrade.arm_outbound_guard(obj)
                self.assertEqual(os.environ[og.GUARD_ENV], "1")
                self.assertEqual(os.environ[og.JOURNAL_ENV], journal)
                chemins = os.environ["PYTHONPATH"].split(os.pathsep)
                self.assertTrue(chemins[0].endswith("script/odoo/outbound_guard"))
                self.assertIn("/x_existant", chemins)
                # Une seconde fois ne double pas le chemin.
                tu.TodoUpgrade.arm_outbound_guard(obj)
                self.assertEqual(
                    os.environ["PYTHONPATH"].split(os.pathsep).count(chemins[0]), 1
                )
            finally:
                os.chdir(ancien)

    def test_armed_before_the_first_step(self):
        import inspect

        source = inspect.getsource(tu.TodoUpgrade)
        arme = source.index("self.arm_outbound_guard()")
        self.assertLess(arme, source.index('msg = "1 - Import database from zip"'))

    def test_message_translated(self):
        from script.todo.todo_i18n import TRANSLATIONS

        self.assertIn(
            "Outbound mail, mail fetching, backups and scheduled actions are"
            " blocked in every Odoo process of this migration.",
            TRANSLATIONS,
        )


if __name__ == "__main__":
    unittest.main()
