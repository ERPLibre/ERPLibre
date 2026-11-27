#!/usr/bin/env python3
# © 2026 TechnoLibre (http://www.technolibre.ca)
# License AGPL-3.0 or later (http://www.gnu.org/licenses/agpl)

"""Le menu Production : sous-menus, commandes tirées du profil, secrets.

La mise à jour arrête un service ; la sauvegarde, la restauration et la
minuterie écrivent. Le menu doit donc toujours passer par la simulation
(`--dry-run`, annoncée une seule fois), ne rien lancer quand elle refuse,
demander avant l'exécution réelle en nommant le service, la base et les
valeurs à risque du profil, et ne lancer celle-ci que sous sudo par
`todo_journal.lancer_au_terminal`, avec l'empreinte du profil simulé.

Chaque commande porte `--profile <chemin absolu>` quand le profil existe,
et `--service` seulement quand l'outil vise une unité. Un secret du
profil n'atteint l'outil que par le chemin d'un fichier 0600 d'un tmpfs,
retiré dans tous les cas ; sa valeur ne paraît ni dans les commandes, ni
dans le journal de session, ni à l'écran.

Rien n'est réellement exécuté : `execute`, `lancer_au_terminal` et le
`subprocess.run` du journal sont des doublures. Les profils, les
préférences, le dossier des unités et les tmpfs sont des dossiers
temporaires ; les valeurs sont inventées.
"""

import collections
import contextlib
import io
import os
import stat
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

RACINE = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(RACINE))
# Importé par son dossier et non par `test.` : sous le python3 du système,
# `test` est le paquet des tests de la bibliothèque standard.
sys.path.insert(0, str(RACINE / "test"))
sys.argv = ["todo.py"]

from profil_isole import profil_isole  # noqa: E402

from script.execute import execute as execution  # noqa: E402
from script.lib_ops import profil, systemd  # noqa: E402
from script.todo import (  # noqa: E402
    ops_menu,
    ops_settings,
    todo_i18n,
    todo_prefs,
)
from script.todo.todo import TODO  # noqa: E402

SERVICE = "odoo-exemple.service"
SECRET = "valeur-secrete-inventee-41f9"
REFERENCE = f"ERPLibre/Production/{SERVICE}/warmup.api_key"
DOSSIER_PROFILS = None
_LANGUE = []


def setUpModule():
    global DOSSIER_PROFILS
    # Les outils que le menu construit ne lisent jamais le vrai dossier des
    # profils : la couture vise un dossier temporaire, une garde refuse le
    # vrai.
    DOSSIER_PROFILS = profil_isole()
    preferences = tempfile.TemporaryDirectory(prefix="erplibre-prefs-")
    unittest.addModuleCleanup(preferences.cleanup)
    patch = mock.patch.object(
        todo_prefs,
        "_path",
        lambda: Path(preferences.name) / "todo_prefs.json",
    )
    patch.start()
    unittest.addModuleCleanup(patch.stop)
    _LANGUE.append(todo_i18n._current_lang)
    todo_i18n._current_lang = "en"
    unittest.addModuleCleanup(setattr, todo_i18n, "_current_lang", _LANGUE.pop())


class FauxExecute:
    """Retient les commandes et rend le code demandé. Comme le vrai, il
    écrit la commande au journal de session."""

    def __init__(self, code=0):
        self.code = code
        self.commandes = []
        self.options = []

    def exec_command_live(self, cmd, **kw):
        execution._journaliser(f"$ {cmd}\n")
        self.commandes.append(cmd)
        self.options.append(kw)
        return self.code


def chemin_profil():
    return os.path.join(DOSSIER_PROFILS, SERVICE + ".json")


def ecrire_profil(**groupes):
    doc = {"version": profil.VERSION, "service": SERVICE}
    doc.update(groupes)
    profil.ecrire(chemin_profil(), doc)
    return doc


def nouveau_todo(code=0):
    todo = TODO.__new__(TODO)
    todo.execute = FauxExecute(code)
    todo.config_file = None
    todo._ops_service_devine = None
    return todo


Jeu = collections.namedtuple("Jeu", "todo terminal confirm sortie")


class Base(unittest.TestCase):
    """Préférences vides, instance retenue, aucun profil, unités et
    WorkingDirectory simulés."""

    WORKING_DIRECTORY = str(RACINE)

    def setUp(self):
        todo_prefs._save({})
        ops_settings.OpsSettingsMixin._ops_retenir_service(SERVICE)
        if os.path.lexists(chemin_profil()):
            os.unlink(chemin_profil())
        unites = tempfile.TemporaryDirectory(prefix="erplibre-unites-")
        self.addCleanup(unites.cleanup)
        self.unites = unites.name
        # Entrer dans le menu purge les restes de secrets : la purge vise
        # un tmpfs temporaire, jamais celui d'une session réelle.
        tmpfs = tempfile.TemporaryDirectory(prefix="erplibre-tmpfs-")
        self.addCleanup(tmpfs.cleanup)
        self.tmpfs = tmpfs.name
        for patch in (
            mock.patch.dict(os.environ, {"XDG_RUNTIME_DIR": tmpfs.name}),
            mock.patch.object(ops_settings, "DEV_SHM", "/nulle/part"),
            mock.patch.object(profil, "DOSSIER_UNITES", unites.name),
            mock.patch.object(
                systemd,
                "lire_proprietes",
                lambda nom, cles, lanceur: {"WorkingDirectory": self.WORKING_DIRECTORY},
            ),
        ):
            patch.start()
            self.addCleanup(patch.stop)

    def jouer(
        self,
        methode,
        saisies=(),
        code=0,
        confirme=True,
        code_reel=0,
        todo=None,
        args=(),
    ):
        """Joue `methode` ; rend un `Jeu`. `confirme` est la réponse à
        toutes les questions oui/non, ou une liste de réponses."""
        todo = todo or nouveau_todo(code)
        sortie = io.StringIO()
        if isinstance(confirme, (list, tuple)):
            reponses = {"side_effect": list(confirme)}
        else:
            reponses = {"return_value": confirme}
        with (
            mock.patch("builtins.input", side_effect=list(saisies)),
            mock.patch("script.todo.ops_menu.click.confirm", **reponses) as confirm,
            mock.patch(
                "script.todo.ops_menu.todo_journal.lancer_au_terminal",
                return_value=mock.Mock(returncode=code_reel),
            ) as terminal,
            mock.patch(
                "script.todo.ops_menu.subprocess.run",
                side_effect=AssertionError("subprocess.run direct"),
            ),
            contextlib.redirect_stdout(sortie),
        ):
            getattr(todo, methode)(*args)
        return Jeu(todo, terminal, confirm, sortie.getvalue())

    def reelle(self, jeu):
        """L'argv de l'exécution réelle (la dernière)."""
        return jeu.terminal.call_args.args[0]


class TestMiseAJour(Base):
    def test_simulation_puis_sudo_avec_profil(self):
        ecrire_profil(
            instance={"db": "exemple_db"},
            update_module={"ignore_error": ["^odoo\\.addons\\.exemple_a"]},
        )
        empreinte = profil.empreinte_fichier(chemin_profil())
        jeu = self.jouer("_ops_update_modules", ["my_module_a", "", "", "", ""])
        (simulation,) = jeu.todo.execute.commandes
        self.assertIn("update_module.py", simulation)
        self.assertIn(f"--service {SERVICE}", simulation)
        self.assertIn(f"--profile {chemin_profil()}", simulation)
        self.assertTrue(simulation.endswith("--dry-run"))
        self.assertEqual(
            jeu.todo.execute.options[0],
            {"source_erplibre": False, "announce": False},
        )
        # La commande s'annonce une seule fois.
        self.assertEqual(jeu.sortie.count(simulation), 1)
        question = jeu.confirm.call_args.args[0]
        self.assertIn(SERVICE, question)
        self.assertIn("exemple_db", question)
        self.assertIn("--ignore-error ^odoo\\.addons\\.exemple_a", question)
        argv = self.reelle(jeu)
        self.assertEqual(argv[0], "sudo")
        self.assertNotIn("--dry-run", argv)
        self.assertIn("my_module_a", argv)
        self.assertEqual(argv[-2:], ["--profile-sha256", empreinte])
        self.assertEqual(argv[argv.index("--profile") + 1], chemin_profil())

    def test_la_question_rappelle_la_purge_des_journaux(self):
        ecrire_profil(update_module={"log_keep_days": 30})
        jeu = self.jouer("_ops_update_modules", ["base", "", "", "", ""])
        self.assertIn("--log-keep-days 30", jeu.confirm.call_args.args[0])

    def test_sans_profil_ni_empreinte(self):
        jeu = self.jouer("_ops_update_modules", ["base", "", "", "", ""])
        argv = self.reelle(jeu)
        self.assertNotIn("--profile", argv)
        self.assertNotIn("--profile-sha256", argv)
        self.assertIn("--service", argv)
        self.assertIn(t_("(detected)"), jeu.confirm.call_args.args[0])

    def test_base_tapee_et_sans_sauvegarde(self):
        jeu = self.jouer("_ops_update_modules", ["base", "demo_db", "n", "", ""])
        argv = self.reelle(jeu)
        self.assertEqual(argv[argv.index("--db") + 1], "demo_db")
        self.assertIn("--no-backup", argv)
        self.assertIn("demo_db", jeu.confirm.call_args.args[0])

    def test_la_base_du_profil_sert_de_defaut(self):
        ecrire_profil(instance={"db": "exemple_db"})
        jeu = self.jouer("_ops_update_modules", ["base", "", "", "", ""])
        self.assertNotIn("--db", self.reelle(jeu))
        self.assertIn("exemple_db", jeu.sortie)

    def test_refus_de_la_confirmation(self):
        jeu = self.jouer("_ops_update_modules", ["base", "", "", "", ""], confirme=0)
        self.assertEqual(len(jeu.todo.execute.commandes), 1)
        self.assertFalse(jeu.terminal.called)

    def test_simulation_qui_refuse_n_execute_rien(self):
        jeu = self.jouer("_ops_update_modules", ["base", "", "", "", ""], code=2)
        self.assertFalse(jeu.confirm.called)
        self.assertFalse(jeu.terminal.called)

    def test_simulation_seule(self):
        jeu = self.jouer("_ops_simulate_modules", ["base", "", "", "", ""])
        self.assertEqual(len(jeu.todo.execute.commandes), 1)
        self.assertFalse(jeu.confirm.called)
        self.assertFalse(jeu.terminal.called)

    def test_sans_module_rien_n_est_lance(self):
        jeu = self.jouer("_ops_update_modules", [""])
        self.assertEqual(jeu.todo.execute.commandes, [])
        self.assertFalse(jeu.terminal.called)

    def test_valeurs_citees_pour_le_shell(self):
        jeu = self.jouer(
            "_ops_update_modules", ["base; id", "", "", "", ""], confirme=False
        )
        self.assertIn("'base; id'", jeu.todo.execute.commandes[0])

    def test_code_de_l_execution_reelle_affiche(self):
        jeu = self.jouer("_ops_update_modules", ["base", "", "", "", ""], code_reel=3)
        self.assertIn(f"{t_('The command ended with code')} 3", jeu.sortie)

    def test_autre_checkout_annonce_dans_la_question(self):
        self.WORKING_DIRECTORY = "/srv/autre-checkout-invente"
        jeu = self.jouer("_ops_update_modules", ["base", "", "", "", ""])
        question = jeu.confirm.call_args.args[0]
        self.assertIn("[ATTN]", question)
        self.assertIn("/srv/autre-checkout-invente", question)

    def test_traductions_et_prechauffage(self):
        """`--i18n-overwrite` sur oui seulement ; le préchauffage profond
        est le défaut, et un non le retire même quand le profil le pose."""
        for saisies, profil_pose, presents, absents in (
            (["o", ""], False, ["--i18n-overwrite", "--warmup-deep"], []),
            (["", ""], False, ["--warmup-deep"], ["--i18n-overwrite"]),
            (["", "n"], False, [], ["--warmup-deep", "--profile-unset"]),
            (["", ""], True, [], ["--warmup-deep", "--profile-unset"]),
            (["", "n"], True, ["--profile-unset", "warmup_deep"], []),
        ):
            with self.subTest(saisies=saisies, profil=profil_pose):
                if profil_pose:
                    ecrire_profil(update_module={"warmup_deep": True})
                elif os.path.lexists(chemin_profil()):
                    os.unlink(chemin_profil())
                jeu = self.jouer("_ops_update_modules", ["base", "", ""] + saisies)
                argv = self.reelle(jeu)
                for option in presents:
                    self.assertIn(option, argv)
                for option in absents:
                    self.assertNotIn(option, argv)

    def test_relance_seule(self):
        jeu = self.jouer("_ops_restart_only", ["", ""])
        (simulation,) = jeu.todo.execute.commandes
        self.assertIn("--restart-only", simulation)
        self.assertTrue(simulation.endswith("--dry-run"))
        argv = self.reelle(jeu)
        self.assertEqual(argv[0], "sudo")
        self.assertIn("--restart-only", argv)
        self.assertIn("--warmup-deep", argv)
        self.assertNotIn("--module", argv)
        self.assertIn(SERVICE, jeu.confirm.call_args.args[0])

    def test_liste_des_applications(self):
        jeu = self.jouer("_ops_update_list", ["demo_db"])
        argv = self.reelle(jeu)
        self.assertIn("--update-list", argv)
        self.assertEqual(argv[argv.index("--db") + 1], "demo_db")
        self.assertNotIn("--remove-missing", argv)
        self.assertNotIn("--module", argv)

    def test_retrait_simule_puis_choisi_au_terminal(self):
        """Le retrait n'est jamais confirmé d'avance : ni `--yes` dans la
        simulation, ni dans l'exécution réelle, que l'outil confirme au
        terminal. La sauvegarde est le défaut."""
        jeu = self.jouer("_ops_remove_missing", ["", ""])
        (simulation,) = jeu.todo.execute.commandes
        self.assertIn("--remove-missing", simulation)
        self.assertTrue(simulation.endswith("--dry-run"))
        argv = self.reelle(jeu)
        self.assertIn("--remove-missing", argv)
        self.assertNotIn("--yes", argv)
        self.assertNotIn("--yes", simulation)
        self.assertNotIn("--no-backup", argv)
        jeu = self.jouer("_ops_remove_missing", ["", "n"])
        self.assertIn("--no-backup", self.reelle(jeu))
        jeu = self.jouer("_ops_remove_missing", ["", ""], code=2)
        self.assertFalse(jeu.confirm.called)
        self.assertFalse(jeu.terminal.called)

    def test_relance_avec_postgresql_sans_yes(self):
        """L'outil demande au terminal : ni la simulation ni l'exécution
        réelle ne portent `--yes`."""
        jeu = self.jouer("_ops_restart_postgresql", ["", ""])
        (simulation,) = jeu.todo.execute.commandes
        self.assertIn("--restart-only --restart-postgresql", simulation)
        argv = self.reelle(jeu)
        self.assertEqual(argv[0], "sudo")
        self.assertIn("--restart-postgresql", argv)
        self.assertNotIn("--yes", argv)
        self.assertNotIn("--yes", simulation)
        jeu = self.jouer("_ops_restart_postgresql", ["", ""], code=2)
        self.assertFalse(jeu.terminal.called)

    def test_mise_a_jour_depuis_une_archive(self):
        jeu = self.jouer(
            "_ops_update_zip",
            ["/var/tmp/exemple.zip", "custom", "", "", "", ""],
        )
        argv = self.reelle(jeu)
        self.assertEqual(argv[argv.index("--zip") + 1], "/var/tmp/exemple.zip")
        self.assertEqual(argv[argv.index("--addons-dir") + 1], "custom")
        self.assertNotIn("--module", argv)
        self.assertNotIn("--no-backup", argv)
        self.assertNotIn("--rollback", argv)
        jeu = self.jouer(
            "_ops_update_zip",
            ["/var/tmp/exemple.zip", "", "my_module_a", "exemple_db", "", ""],
        )
        argv = self.reelle(jeu)
        self.assertNotIn("--addons-dir", argv)
        self.assertEqual(argv[argv.index("--module") + 1], "my_module_a")
        self.assertEqual(argv[argv.index("--db") + 1], "exemple_db")

    def test_archive_absente_rien_n_est_lance(self):
        jeu = self.jouer("_ops_update_zip", [""])
        self.assertEqual(jeu.todo.execute.commandes, [])
        self.assertFalse(jeu.terminal.called)

    def test_mise_a_jour_avec_retour_git(self):
        jeu = self.jouer("_ops_update_git_rollback", ["base", "", "", ""])
        argv = self.reelle(jeu)
        self.assertEqual(argv[argv.index("--rollback") + 1], "git")
        self.assertNotIn("--no-backup", argv)
        # Posé par le profil, il n'est pas répété ; la question le rappelle.
        ecrire_profil(update_module={"rollback": "git"})
        jeu = self.jouer("_ops_update_git_rollback", ["base", "", "", ""])
        self.assertNotIn("--rollback", self.reelle(jeu))
        self.assertIn("--rollback git", jeu.confirm.call_args.args[0])
        jeu = self.jouer("_ops_update_git_rollback", [""])
        self.assertFalse(jeu.terminal.called)

    def test_activite_lue_sans_sudo_ni_simulation(self):
        for code in (0, 3):
            with self.subTest(code=code):
                jeu = self.jouer("_ops_check_activity", [""], code=code)
                (commande,) = jeu.todo.execute.commandes
                self.assertIn("update_module.py", commande)
                self.assertIn("--check-activity", commande)
                self.assertIn(f"--service {SERVICE}", commande)
                self.assertNotIn("--dry-run", commande)
                self.assertNotIn("sudo", commande)
                # Un site occupé (3) ne propose pas sudo : l'outil a lu.
                self.assertFalse(jeu.confirm.called)
                self.assertFalse(jeu.terminal.called)
        jeu = self.jouer("_ops_check_activity", ["exemple_db"])
        (commande,) = jeu.todo.execute.commandes
        self.assertIn("--db exemple_db", commande)

    def test_activite_illisible_propose_sudo(self):
        jeu = self.jouer("_ops_check_activity", [""], code=2)
        (commande,) = jeu.todo.execute.commandes
        reelle = self.reelle(jeu)
        self.assertEqual(reelle[0], "sudo")
        self.assertEqual(ops_menu.joindre(reelle[1:]), commande)

    def test_activite_ne_lit_aucun_secret(self):
        ecrire_profil(
            warmup={
                "login": "warmup-bot",
                "api_key_file": {"kdbx": "ERPLibre/Production/exemple"},
            },
            update_module={"warmup_deep": True},
        )
        todo = nouveau_todo(code=2)
        todo._ops_coffre = mock.Mock(side_effect=AssertionError("coffre"))
        jeu = self.jouer("_ops_check_activity", [""], todo=todo)
        self.assertNotIn("--warmup-key-file", self.reelle(jeu))
        (commande,) = jeu.todo.execute.commandes
        self.assertNotIn("--warmup-key-file", commande)


def t_(texte):
    return ops_menu.t(texte)


class TestSauvegardes(Base):
    """Sauvegarde, restaurations et minuterie : simulation, accord, sudo
    par lancer_au_terminal, `--service` et `--profile`."""

    CAS = (
        ("_ops_backup_now", [""], "odoo_backup.py", []),
        ("_ops_test_restore", [""], "odoo_backup.py", ["--test-restore"]),
        (
            "_ops_restore_new_database",
            ["/srv/sauvegardes/exemple_db/x.zip", "copie_db"],
            "odoo_backup.py",
            [
                "--restore",
                "--file",
                "/srv/sauvegardes/exemple_db/x.zip",
                "--into",
                "copie_db",
            ],
        ),
        (
            "_ops_test_restore_file",
            [
                "/var/backups/odoo/exemple_db/exemple_db_2031-03-09_030000.tar.xz",
                "",
            ],
            "odoo_backup.py",
            [
                "--test-restore",
                "--file",
                "/var/backups/odoo/exemple_db/exemple_db_2031-03-09_030000.tar.xz",
            ],
        ),
        (
            "_ops_backup_timer_install",
            ["", "", ""],
            "install_backup_timer.py",
            [],
        ),
        (
            "_ops_backup_timer_remove",
            [""],
            "install_backup_timer.py",
            ["--uninstall"],
        ),
    )

    def setUp(self):
        super().setUp()
        ecrire_profil(
            backup={
                "keep_daily": 10,
                "copy_to": "sauvegarde@backup.example.org:/srv/hors-site",
            },
            backup_timer={"on_calendar": "*-*-* 02:30:00"},
        )

    def test_simulation_accord_puis_sudo(self):
        for methode, saisies, script, attendus in self.CAS:
            with self.subTest(methode=methode):
                jeu = self.jouer(methode, saisies)
                (simulation,) = jeu.todo.execute.commandes
                self.assertIn(script, simulation)
                self.assertIn(f"--service {SERVICE}", simulation)
                self.assertIn(f"--profile {chemin_profil()}", simulation)
                self.assertTrue(simulation.endswith("--dry-run"))
                self.assertIs(jeu.todo.execute.options[0]["announce"], False)
                self.assertTrue(jeu.confirm.called)
                argv = self.reelle(jeu)
                self.assertEqual(argv[0], "sudo")
                self.assertTrue(argv[2].endswith(script))
                self.assertNotIn("--dry-run", argv)
                self.assertIn("--profile-sha256", argv)
                for valeur in attendus:
                    self.assertIn(valeur, argv)

    def test_la_question_rappelle_les_valeurs_a_risque(self):
        jeu = self.jouer("_ops_backup_now", [""])
        question = jeu.confirm.call_args.args[0]
        self.assertIn(SERVICE, question)
        self.assertIn("--keep-daily 10", question)
        self.assertIn("--copy-to sauvegarde@backup.example.org", question)

    def test_valeur_tapee_pas_rappelee_comme_du_profil(self):
        jeu = self.jouer("_ops_backup_timer_remove", ["demo_db"])
        question = jeu.confirm.call_args.args[0]
        self.assertIn("demo_db", question)

    def test_la_minuterie_annonce_le_calendrier_du_profil(self):
        jeu = self.jouer("_ops_backup_timer_install", ["", "", ""])
        self.assertIn("*-*-* 02:30:00", jeu.confirm.call_args.args[0])
        self.assertNotIn("03:00", jeu.confirm.call_args.args[0])

    def test_sans_profil_le_calendrier_de_l_outil(self):
        os.unlink(chemin_profil())
        defaut = ops_settings.construire_parseurs(("backup_timer",))[
            "backup_timer"
        ].get_default("on_calendar")
        jeu = self.jouer("_ops_backup_timer_install", ["", "", ""])
        self.assertIn(str(defaut), jeu.confirm.call_args.args[0])

    def test_minuterie_copie_et_calendrier_tapes(self):
        """BKP-18-V : `--copy-to` et `--on-calendar` se tapent dans le menu ;
        vides, l'outil prend ceux du profil."""
        copie = "sauvegarde@backup.example.org:/srv/autre"
        jeu = self.jouer("_ops_backup_timer_install", ["", copie, "*-*-* 09,21:00:00"])
        argv = self.reelle(jeu)
        self.assertEqual(argv[argv.index("--copy-to") + 1], copie)
        self.assertEqual(argv[argv.index("--on-calendar") + 1], "*-*-* 09,21:00:00")
        question = jeu.confirm.call_args.args[0]
        self.assertIn("*-*-* 09,21:00:00", question)
        self.assertNotIn("02:30", question)
        jeu = self.jouer("_ops_backup_timer_install", ["", "", ""])
        argv = self.reelle(jeu)
        self.assertNotIn("--copy-to", argv)
        self.assertNotIn("--on-calendar", argv)

    def test_minuterie_question_de_copie_cite_le_profil(self):
        def invites():
            vues = []

            def saisir(question=""):
                vues.append(question)
                return ""

            with (
                mock.patch("builtins.input", side_effect=saisir),
                mock.patch("script.todo.ops_menu.click.confirm", return_value=False),
                contextlib.redirect_stdout(io.StringIO()),
            ):
                nouveau_todo(0)._ops_backup_timer_install()
            return vues

        attendu = t_("Off-site copy (empty = {value} from the profile): ")
        self.assertIn(
            attendu.format(value="sauvegarde@backup.example.org:/srv/hors-site"),
            invites(),
        )
        os.unlink(chemin_profil())
        self.assertIn(
            t_("Off-site copy [user@]host:/path (empty = no off-site copy): "),
            invites(),
        )

    def test_base_transmise_ou_laissee_au_profil(self):
        jeu = self.jouer("_ops_backup_now", ["demo_db"])
        argv = self.reelle(jeu)
        self.assertEqual(argv[argv.index("--db") + 1], "demo_db")
        jeu = self.jouer("_ops_backup_now", [""])
        self.assertNotIn("--db", self.reelle(jeu))

    def test_refus_de_l_accord(self):
        for methode, saisies, _script, _attendus in self.CAS:
            with self.subTest(methode=methode):
                jeu = self.jouer(methode, saisies, confirme=False)
                self.assertEqual(len(jeu.todo.execute.commandes), 1)
                self.assertFalse(jeu.terminal.called)

    def test_simulation_qui_refuse_n_execute_rien(self):
        for methode, saisies, _script, _attendus in self.CAS:
            with self.subTest(methode=methode):
                jeu = self.jouer(methode, saisies, code=2)
                self.assertFalse(jeu.confirm.called)
                self.assertFalse(jeu.terminal.called)

    def test_essai_d_un_fichier_sans_fichier(self):
        jeu = self.jouer("_ops_test_restore_file", [""])
        self.assertEqual(jeu.todo.execute.commandes, [])
        self.assertFalse(jeu.terminal.called)

    def test_restauration_sans_fichier_ni_base(self):
        for saisies in ([""], ["x.zip", ""]):
            with self.subTest(saisies=saisies):
                jeu = self.jouer("_ops_restore_new_database", saisies)
                self.assertEqual(jeu.todo.execute.commandes, [])
                self.assertFalse(jeu.terminal.called)

    def test_valeurs_citees_pour_le_shell(self):
        jeu = self.jouer(
            "_ops_restore_new_database", ["a b.zip", "x; id"], confirme=False
        )
        self.assertIn("'a b.zip'", jeu.todo.execute.commandes[0])
        self.assertIn("'x; id'", jeu.todo.execute.commandes[0])

    def test_etat_sans_sudo_ni_service(self):
        ecrire_profil()
        for code in (0, 1, 2):
            with self.subTest(code=code):
                jeu = self.jouer("_ops_backup_status", code=code)
                (commande,) = jeu.todo.execute.commandes
                self.assertIn("--status", commande)
                self.assertIn("--profile", commande)
                # --status liste toutes les bases : il ne vise aucune unité.
                self.assertNotIn("--service", commande)
                self.assertNotIn("sudo", commande)
                self.assertEqual(jeu.confirm.called, code == 2)
                self.assertEqual(jeu.terminal.called, code == 2)

    def test_etat_illisible_propose_sudo(self):
        ecrire_profil()
        jeu = self.jouer("_ops_backup_status", code=2)
        (commande,) = jeu.todo.execute.commandes
        reelle = self.reelle(jeu)
        self.assertEqual(reelle[0], "sudo")
        self.assertEqual(ops_menu.joindre(reelle[1:]), commande)
        jeu = self.jouer("_ops_backup_status", code=2, confirme=False)
        self.assertFalse(jeu.terminal.called)
        self.assertIn("sudo", jeu.sortie)


class TestTablesOrphelines(Base):
    """Sauvegardes › Maintenance de la base : la liste se lit sans sudo
    (proposé sur le code 2) ; l'export puis la suppression simule, demande
    l'accord, puis passe sous sudo SANS `--yes` — l'outil fait taper le
    nom de la table au terminal."""

    def test_liste_sans_sudo_puis_sudo_sur_le_code_2(self):
        for code in (0, 2):
            with self.subTest(code=code):
                jeu = self.jouer("_ops_orphan_tables", [""], code=code)
                (commande,) = jeu.todo.execute.commandes
                self.assertIn("orphan_tables.py", commande)
                self.assertIn(f"--service {SERVICE}", commande)
                self.assertNotIn("--drop", commande)
                self.assertNotIn("sudo", commande)
                self.assertEqual(jeu.terminal.called, code == 2)
                if code == 2:
                    self.assertEqual(self.reelle(jeu)[0], "sudo")

    def test_base_tapee_transmise(self):
        jeu = self.jouer("_ops_orphan_tables", ["autre_db"])
        (commande,) = jeu.todo.execute.commandes
        self.assertIn("--db autre_db", commande)

    def test_suppression_simulee_puis_sudo_sans_yes(self):
        ecrire_profil(orphan_tables={"export_dir": "/var/backups/exemple"})
        empreinte = profil.empreinte_fichier(chemin_profil())
        jeu = self.jouer("_ops_orphan_drop", ["x_ancien_rapport", ""])
        (simulation,) = jeu.todo.execute.commandes
        self.assertIn("orphan_tables.py", simulation)
        self.assertIn(f"--service {SERVICE}", simulation)
        self.assertTrue(
            simulation.endswith("--drop x_ancien_rapport --dry-run"),
            simulation,
        )
        self.assertIn("x_ancien_rapport", jeu.confirm.call_args.args[0])
        reelle = self.reelle(jeu)
        self.assertEqual(reelle[0], "sudo")
        self.assertIn("--drop", reelle)
        self.assertNotIn("--yes", reelle)
        self.assertNotIn("--dry-run", reelle)
        self.assertEqual(reelle[-2:], ["--profile-sha256", empreinte])

    def test_sans_table_rien_n_est_lance(self):
        jeu = self.jouer("_ops_orphan_drop", [""])
        self.assertEqual(jeu.todo.execute.commandes, [])
        self.assertFalse(jeu.terminal.called)
        self.assertIn(t_("Cancelled: no table given."), jeu.sortie)

    def test_nom_invalide_refuse_avant_simulation_et_sudo(self):
        """L'outil refuserait le nom par argparse (code 2, pris pour
        « illisible ») : le menu le refuse avant de rien lancer."""
        for nom in ("X_Majuscule", "public.x_table", "a;b"):
            with self.subTest(nom=nom):
                jeu = self.jouer("_ops_orphan_drop", [nom, ""], code=2)
                self.assertEqual(jeu.todo.execute.commandes, [])
                self.assertFalse(jeu.terminal.called)
                self.assertFalse(jeu.confirm.called)
                self.assertIn(
                    t_("invalid table name: {name}").format(name=nom),
                    jeu.sortie,
                )

    def test_table_refusee_sans_proposer_sudo(self):
        """Code 3 : la table n'est pas supprimable, sudo n'y change
        rien."""
        jeu = self.jouer("_ops_orphan_drop", ["res_partner", ""], code=3)
        self.assertFalse(jeu.confirm.called)
        self.assertFalse(jeu.terminal.called)
        self.assertIn(t_("The simulation refused: nothing was done."), jeu.sortie)

    def test_simulation_illisible_reprise_sous_sudo(self):
        jeu = self.jouer("_ops_orphan_drop", ["x_ancien_rapport", ""], code=2)
        premiere, seconde = [c.args[0] for c in jeu.terminal.call_args_list]
        self.assertEqual(premiere[0], "sudo")
        self.assertEqual(premiere[-1], "--dry-run")
        self.assertNotIn("--dry-run", seconde)
        self.assertNotIn("--yes", seconde)

    def test_refus_de_l_accord(self):
        jeu = self.jouer("_ops_orphan_drop", ["x_ancien_rapport", ""], confirme=False)
        self.assertEqual(len(jeu.todo.execute.commandes), 1)
        self.assertFalse(jeu.terminal.called)


class TestMinuteries(Base):
    def test_etat_et_credentials(self):
        Path(self.unites, "erplibre-backup-exemple.service").write_text(
            f"ExecStart=/x --profile {chemin_profil()}\n"
            "LoadCredentialEncrypted=warmup.api_key:/etc/credstore.encrypted"
            "/erplibre-backup-exemple.service.warmup.api_key\n"
        )
        Path(self.unites, "erplibre-sante-exemple.service").write_text(
            "LoadCredential=warmup.api_key:/etc/credstore"
            "/erplibre-sante-exemple.service.warmup.api_key\n"
        )
        Path(self.unites, "autre.service").write_text(
            "LoadCredential=x:/etc/credstore/autre.service.x\n"
        )
        ecrire_profil()
        jeu = self.jouer("_ops_timers_status")
        (commande,) = jeu.todo.execute.commandes
        self.assertEqual(commande, "systemctl list-timers --all 'erplibre-*'")
        self.assertNotIn("sudo", commande)
        self.assertIn("erplibre-backup-exemple.service", jeu.sortie)
        self.assertIn(t_("uses this profile"), jeu.sortie)
        self.assertIn(t_("encrypted"), jeu.sortie)
        ligne = next(
            ligne
            for ligne in jeu.sortie.splitlines()
            if t_("stored in clear, readable by root only") in ligne
        )
        self.assertIn("[ATTN]", ligne)
        self.assertNotIn("autre.service", jeu.sortie)

    def lanceur(self, version, creds):
        def lancer(argv, timeout):
            if argv[0] == "systemctl":
                return 0, f"systemd {version} (+PAM)\n"
            return (0, "systemd 255\n") if creds else (127, "")

        return lancer

    def controle(self, version, creds, confirme=True):
        todo = nouveau_todo()
        doc = {"backup_timer": {"cle_inventee": {"kdbx": REFERENCE}}}
        with (
            mock.patch.dict(
                profil.SECRETS, {("backup_timer", "cle_inventee"): "x.cle"}
            ),
            mock.patch.object(
                todo,
                "_ops_document",
                return_value=profil.Lu(doc, "0" * 64, chemin_profil()),
            ),
            mock.patch(
                "script.todo.ops_menu.click.confirm", return_value=confirme
            ) as confirm,
            contextlib.redirect_stdout(io.StringIO()) as sortie,
        ):
            resultat = todo._ops_controle_credentials(
                "backup_timer", lanceur=self.lanceur(version, creds)
            )
        return resultat, confirm, sortie.getvalue()

    def test_controle_des_credentials_avant_le_secret(self):
        resultat, confirm, _ = self.controle(255, True)
        self.assertTrue(resultat)
        self.assertFalse(confirm.called)
        resultat, confirm, _ = self.controle(249, False, confirme=False)
        self.assertFalse(resultat)
        self.assertIs(confirm.call_args.kwargs["default"], False)
        self.assertIn("x.cle", confirm.call_args.args[0])
        resultat, confirm, sortie = self.controle(246, False)
        self.assertFalse(resultat)
        self.assertFalse(confirm.called)
        self.assertIn("247", sortie)

    def test_sans_secret_aucun_controle(self):
        todo = nouveau_todo()
        lanceur = mock.Mock(side_effect=AssertionError("lancé"))
        self.assertTrue(todo._ops_controle_credentials("backup_timer", lanceur=lanceur))


class TestJournalEtCourriels(Base):
    """Le journal et la liste des courriels se lisent sans sudo ; un refus
    de lecture (code 2) propose la même commande sous sudo. Le renvoi des
    courriels passe par sudo, sans capture, après accord."""

    def jouer_lecture(self, methode, saisies=(), ecrit=True, **kw):
        with mock.patch(
            "script.todo.ops_menu._inscriptible", return_value=ecrit
        ) as inscriptible:
            jeu = self.jouer(methode, saisies, **kw)
        return jeu, inscriptible

    def test_lectures_sans_sudo(self):
        for methode, saisies, attendus in (
            ("_ops_log_since_last", [], ["log_check.py", "--since-last"]),
            ("_ops_log_last_hours", [""], ["log_check.py", "--last 24"]),
            ("_ops_log_last_hours", ["6"], ["--last 6"]),
            ("_ops_log_hourly", [""], ["--by-hour --days 7"]),
            ("_ops_log_hourly", ["3"], ["--by-hour --days 3"]),
            ("_ops_mail_list", [""], ["mail_retry.py", "--list"]),
            ("_ops_mail_list", ["base_essai"], ["--list --db base_essai"]),
        ):
            with self.subTest(methode=methode, saisies=saisies):
                jeu, _ = self.jouer_lecture(methode, saisies)
                (commande,) = jeu.todo.execute.commandes
                for attendu in attendus:
                    self.assertIn(attendu, commande)
                self.assertIn(f"--service {SERVICE}", commande)
                self.assertNotIn("sudo", commande)
                self.assertEqual(
                    jeu.todo.execute.options[0],
                    {"source_erplibre": False, "announce": False},
                )
                self.assertFalse(jeu.confirm.called)
                self.assertFalse(jeu.terminal.called)

    def test_refus_de_lecture_propose_sudo(self):
        for methode, saisies in (
            ("_ops_log_last_hours", [""]),
            ("_ops_mail_list", [""]),
        ):
            with self.subTest(methode=methode):
                jeu, _ = self.jouer_lecture(methode, saisies, code=2)
                self.assertTrue(jeu.confirm.called)
                argv = self.reelle(jeu)
                self.assertEqual(argv[0], "sudo")
                jeu, _ = self.jouer_lecture(methode, saisies, code=2, confirme=False)
                self.assertFalse(jeu.terminal.called)

    def test_nombres_refuses(self):
        """`entier` : « ² » et « ٣ » passent `isdigit()` mais pas int()."""
        for saisie in ("x", "²", "٣", "-1", "1.5", "0"):
            with self.subTest(saisie=saisie):
                jeu, _ = self.jouer_lecture("_ops_log_last_hours", [saisie])
                self.assertEqual(jeu.todo.execute.commandes, [])
                self.assertFalse(jeu.terminal.called)
                self.assertIn(
                    t_("Cancelled: expected a whole number >= 1."), jeu.sortie
                )

    def test_ops_nombre(self):
        todo = nouveau_todo()
        for saisie, attendu in (
            ("", 24),
            ("12", 12),
            ("²", None),
            ("٣", None),
            ("-1", None),
            ("1.5", None),
        ):
            with self.subTest(saisie=saisie):
                with (
                    mock.patch("builtins.input", return_value=saisie),
                    contextlib.redirect_stdout(io.StringIO()),
                ):
                    self.assertEqual(todo._ops_nombre("? ", 24), attendu)

    def test_jours_du_profil(self):
        ecrire_profil(log_check={"days": 14})
        jeu, _ = self.jouer_lecture("_ops_log_hourly", [""])
        (commande,) = jeu.todo.execute.commandes
        # Réponse vide : l'outil lit lui-même les jours du profil.
        self.assertTrue(commande.endswith("--by-hour"), commande)
        jeu, _ = self.jouer_lecture("_ops_log_hourly", ["3"])
        self.assertTrue(jeu.todo.execute.commandes[0].endswith("--days 3"))

    def test_horaire_passe_un_delai_proportionnel(self):
        from script.odoo import log_check

        for saisies, profil_lc, attendu in (
            ([""], None, log_check.delai_horaire(7)),
            (["30"], None, 30 * log_check.DELAI_PAR_JOUR),
            ([""], {"days": 20}, 20 * log_check.DELAI_PAR_JOUR),
            (["1"], {"timeout": 900}, 900),
            (["30"], {"timeout": "x"}, 30 * log_check.DELAI_PAR_JOUR),
        ):
            with self.subTest(saisies=saisies, profil=profil_lc):
                if profil_lc is None:
                    if os.path.lexists(chemin_profil()):
                        os.unlink(chemin_profil())
                else:
                    ecrire_profil(log_check=profil_lc)
                jeu, _ = self.jouer_lecture("_ops_log_hourly", saisies)
                (commande,) = jeu.todo.execute.commandes
                self.assertIn(f"--timeout {attendu} --by-hour", commande)

    def test_erreurs_seules(self):
        jeu, _ = self.jouer_lecture("_ops_log_errors_only", ["6"])
        (commande,) = jeu.todo.execute.commandes
        self.assertIn("--last 6 --errors-only", commande)
        self.assertNotIn("sudo", commande)
        jeu, _ = self.jouer_lecture("_ops_log_errors_only", ["x"])
        self.assertEqual(jeu.todo.execute.commandes, [])

    def test_diagnostic_des_courriels_avec_la_base(self):
        with mock.patch.object(ops_menu.os, "geteuid", return_value=1000):
            jeu, _ = self.jouer_lecture("_ops_log_with_db", ["", "base_essai"])
        self.assertEqual(jeu.todo.execute.commandes, [])
        argv = self.reelle(jeu)
        self.assertEqual(argv[0], "sudo")
        self.assertIn("--with-db", argv)
        self.assertEqual(
            argv[argv.index("--last") + 1 : argv.index("--last") + 4],
            ["24", "--db", "base_essai"],
        )
        # Les données personnelles ne sont jamais demandées d'ici.
        self.assertNotIn("--details", argv)
        # Refus de sudo : la lecture part sans sudo.
        with mock.patch.object(ops_menu.os, "geteuid", return_value=1000):
            jeu, _ = self.jouer_lecture("_ops_log_with_db", ["2", ""], confirme=False)
        (commande,) = jeu.todo.execute.commandes
        self.assertIn("--last 2 --with-db", commande)
        self.assertFalse(jeu.terminal.called)

    def test_diagnostic_des_courriels_profil_avec_la_base(self):
        ecrire_profil(log_check={"with_db": True})
        with mock.patch.object(ops_menu.os, "geteuid", return_value=0):
            jeu, _ = self.jouer_lecture("_ops_log_with_db", ["", ""])
        (commande,) = jeu.todo.execute.commandes
        # Root : aucune question, et le profil porte déjà --with-db.
        self.assertFalse(jeu.confirm.called)
        self.assertNotIn("--with-db", commande)
        self.assertIn("--last 24", commande)

    def test_invite_des_jours_montre_le_profil(self):
        ecrire_profil(log_check={"days": 14})
        with mock.patch("builtins.input", return_value="") as saisie:
            todo = nouveau_todo()
            with (
                mock.patch("script.todo.ops_menu._inscriptible"),
                contextlib.redirect_stdout(io.StringIO()),
            ):
                todo._ops_log_hourly()
        self.assertIn("[14]", saisie.call_args.args[0])

    def test_since_last_lit_le_dossier_d_etat_du_profil(self):
        if os.geteuid() == 0:
            self.skipTest("root écrit partout")
        ecrire_profil(log_check={"state_dir": "/srv/etat-invente"})
        jeu, inscriptible = self.jouer_lecture("_ops_log_since_last", ecrit=False)
        inscriptible.assert_called_once_with("/srv/etat-invente")
        self.assertIn("/srv/etat-invente", jeu.confirm.call_args.args[0])
        self.assertEqual(jeu.todo.execute.commandes, [])
        argv = self.reelle(jeu)
        self.assertEqual(argv[0], "sudo")
        self.assertIn("--since-last", argv)

    def test_since_last_sans_profil(self):
        if os.geteuid() == 0:
            self.skipTest("root écrit partout")
        _jeu, inscriptible = self.jouer_lecture("_ops_log_since_last")
        inscriptible.assert_called_once_with(ops_menu.ETAT_LOG_CHECK)
        jeu, _ = self.jouer_lecture("_ops_log_since_last", ecrit=False, confirme=False)
        self.assertFalse(jeu.terminal.called)
        self.assertEqual(len(jeu.todo.execute.commandes), 1)

    def test_renvoi_sous_sudo_apres_accord(self):
        # Accord, renvoi en file (ni espacé ni immédiat).
        jeu = self.jouer(
            "_ops_mail_retry", ["base_essai"], confirme=[True, False, False]
        )
        self.assertTrue(jeu.confirm.called)
        argv = self.reelle(jeu)
        self.assertEqual(argv[0], "sudo")
        self.assertTrue(argv[2].endswith("mail_retry.py"))
        self.assertEqual(argv[-2:], ["--db", "base_essai"])
        self.assertNotIn("--yes", argv)
        self.assertNotIn("--interval", argv)
        self.assertNotIn("--send-now", argv)
        jeu = self.jouer("_ops_mail_retry", [""], confirme=False)
        self.assertFalse(jeu.terminal.called)
        self.assertEqual(jeu.todo.execute.commandes, [])

    def test_renvoi_espace_ou_immediat(self):
        jeu = self.jouer("_ops_mail_retry", ["", "45"], confirme=[True, True])
        self.assertEqual(self.reelle(jeu)[-2:], ["--interval", "45"])
        jeu = self.jouer("_ops_mail_retry", ["", ""], confirme=[True, True])
        self.assertEqual(
            self.reelle(jeu)[-2:],
            ["--interval", str(ops_menu.INTERVALLE_MENU)],
        )
        jeu = self.jouer("_ops_mail_retry", [""], confirme=[True, False, True])
        self.assertEqual(self.reelle(jeu)[-1], "--send-now")
        self.assertNotIn("--interval", self.reelle(jeu))
        # Un nombre refusé n'ouvre rien.
        jeu = self.jouer("_ops_mail_retry", ["", "x"], confirme=[True, True])
        self.assertFalse(jeu.terminal.called)
        # Au-delà de la borne de l'outil : refusé ici, avant sudo.
        from script.odoo import mail_retry

        maximum = str(mail_retry.INTERVALLE_MAX)
        jeu = self.jouer(
            "_ops_mail_retry",
            ["", str(mail_retry.INTERVALLE_MAX + 1)],
            confirme=[True, True],
        )
        self.assertFalse(jeu.terminal.called)
        jeu = self.jouer("_ops_mail_retry", ["", maximum], confirme=[True, True])
        self.assertEqual(self.reelle(jeu)[-2:], ["--interval", maximum])

    def test_renvoi_et_intervalle_du_profil(self):
        ecrire_profil(mail_retry={"interval": 12})
        with mock.patch("builtins.input", side_effect=["", ""]):
            todo = nouveau_todo()
            with (
                mock.patch(
                    "script.todo.ops_menu.click.confirm",
                    side_effect=[True, True],
                ) as confirm,
                mock.patch(
                    "script.todo.ops_menu.todo_journal.lancer_au_terminal",
                    return_value=mock.Mock(returncode=0),
                ) as terminal,
                contextlib.redirect_stdout(io.StringIO()),
            ):
                todo._ops_mail_retry()
        # La question de l'envoi espacé vaut oui par défaut avec le profil.
        self.assertIs(confirm.call_args_list[1].kwargs["default"], True)
        self.assertEqual(terminal.call_args.args[0][-2:], ["--interval", "12"])
        # Refusé : `--interval 0` écarte la valeur du profil.
        jeu = self.jouer("_ops_mail_retry", [""], confirme=[True, False, False])
        self.assertEqual(self.reelle(jeu)[-2:], ["--interval", "0"])

    def test_vue_d_ensemble_des_courriels(self):
        jeu, _ = self.jouer_lecture("_ops_mail_overview", ["", ""])
        (commande,) = jeu.todo.execute.commandes
        self.assertIn(
            f"--list --all-databases --sent {ops_menu.ENVOYES_MENU}", commande
        )
        self.assertNotIn("--details", commande)
        self.assertNotIn("sudo", commande)
        jeu, _ = self.jouer_lecture("_ops_mail_overview", ["base_essai", "5"])
        (commande,) = jeu.todo.execute.commandes
        self.assertIn("--sent 5 --db base_essai", commande)
        jeu, _ = self.jouer_lecture("_ops_mail_overview", ["", "x"])
        self.assertEqual(jeu.todo.execute.commandes, [])
        from script.odoo import mail_retry

        jeu, _ = self.jouer_lecture(
            "_ops_mail_overview", ["", str(mail_retry.ENVOYES_MAX + 1)]
        )
        self.assertEqual(jeu.todo.execute.commandes, [])

    def test_code_sous_sudo_affiche(self):
        for code, montre in ((0, False), (1, False), (2, True)):
            with self.subTest(code=code):
                jeu = self.jouer(
                    "_ops_mail_retry",
                    [""],
                    confirme=[True, False, False],
                    code_reel=code,
                )
                attendu = f"{t_('The command ended with code')} {code}"
                self.assertEqual(attendu in jeu.sortie, montre)


class TestSante(Base):
    def test_sante_locale_sans_les_url_du_profil(self):
        jeu = self.jouer("_ops_health_local")
        (commande,) = jeu.todo.execute.commandes
        self.assertTrue(
            commande.endswith("--local --strict-config --profile-unset url"),
            commande,
        )
        self.assertIn(f"--service {SERVICE}", commande)
        self.assertFalse(jeu.confirm.called)
        jeu = self.jouer("_ops_health_local", code=2)
        self.assertTrue(jeu.confirm.called)
        self.assertEqual(self.reelle(jeu)[0], "sudo")
        self.assertEqual(self.reelle(jeu)[-1], "url")

    def test_sante_avec_les_paquets_d_assets(self):
        jeu = self.jouer("_ops_health_assets")
        (commande,) = jeu.todo.execute.commandes
        self.assertTrue(
            commande.endswith("--local --strict-config --assets --profile-unset url"),
            commande,
        )
        self.assertIn(f"--service {SERVICE}", commande)
        self.assertFalse(jeu.confirm.called)
        # Configuration illisible par ce compte : code 2, puis l'offre
        # de sudo, comme l'entrée de la santé locale.
        jeu = self.jouer("_ops_health_assets", code=2)
        self.assertTrue(jeu.confirm.called)
        self.assertEqual(self.reelle(jeu)[0], "sudo")
        self.assertIn("--strict-config", self.reelle(jeu))

    def test_prechauffage(self):
        jeu = self.jouer("_ops_warmup_deep")
        (commande,) = jeu.todo.execute.commandes
        self.assertTrue(commande.endswith("--deep --local"), commande)
        self.assertIn(f"--service {SERVICE}", commande)

    def test_validation_d_odoo_conf_de_l_instance(self):
        jeu = self.jouer("_ops_odoo_conf_check", [""])
        (commande,) = jeu.todo.execute.commandes
        self.assertIn("odoo_conf_check.py", commande)
        self.assertIn(f"--service {SERVICE}", commande)
        self.assertNotIn("--file", commande)
        self.assertFalse(jeu.confirm.called)
        jeu = self.jouer("_ops_odoo_conf_check", [""], code=2)
        self.assertTrue(jeu.confirm.called)
        self.assertEqual(self.reelle(jeu)[0], "sudo")

    def test_validation_d_un_fichier_tape(self):
        with tempfile.TemporaryDirectory() as dossier:
            chemin = os.path.join(dossier, "exemple.conf")
            with open(chemin, "w") as f:
                f.write("[options]\n")
            jeu = self.jouer("_ops_odoo_conf_check", [chemin])
            (commande,) = jeu.todo.execute.commandes
            self.assertTrue(commande.endswith(f"--file {chemin}"), commande)
            self.assertNotIn("--service", commande)
            jeu = self.jouer("_ops_odoo_conf_check", [os.path.join(dossier, "absent")])
        self.assertEqual(jeu.todo.execute.commandes, [])
        self.assertFalse(jeu.terminal.called)
        self.assertIn(t_("Cancelled: file not found: {path}").split("{")[0], jeu.sortie)

    def test_prechargement_simule_puis_sudo_sans_yes(self):
        for methode, option in (
            ("_ops_odoo_conf_preload", "--preload"),
            ("_ops_odoo_conf_trim", "--trim"),
        ):
            with self.subTest(option=option):
                jeu = self.jouer(methode)
                (simulation,) = jeu.todo.execute.commandes
                self.assertIn("odoo_conf_check.py", simulation)
                self.assertIn(f"--service {SERVICE}", simulation)
                self.assertTrue(simulation.endswith(f"{option} --dry-run"), simulation)
                reelle = self.reelle(jeu)
                self.assertEqual(reelle[0], "sudo")
                self.assertEqual(reelle[-1], option)
                self.assertNotIn("--yes", reelle)
                self.assertNotIn("--dry-run", reelle)

    def test_prechargement_sudo_lie_au_profil_simule(self):
        """L'exécution sous sudo relit le profil que la simulation a lu :
        `--profile-sha256` l'y lie."""
        ecrire_profil(odoo_conf={"cpus": 4})
        empreinte = profil.empreinte_fichier(chemin_profil())
        for methode, option in (
            ("_ops_odoo_conf_preload", "--preload"),
            ("_ops_odoo_conf_trim", "--trim"),
        ):
            with self.subTest(option=option):
                jeu = self.jouer(methode)
                (simulation,) = jeu.todo.execute.commandes
                self.assertIn(f"--profile {chemin_profil()}", simulation)
                reelle = self.reelle(jeu)
                self.assertEqual(reelle[0], "sudo")
                self.assertIn(option, reelle)
                self.assertEqual(reelle[-2:], ["--profile-sha256", empreinte])
                self.assertNotIn("--yes", reelle)
                self.assertNotIn("--dry-run", reelle)

    def test_refus_d_ecrire_sans_proposer_sudo(self):
        """Code 3 : un refus d'écrire que sudo ne change pas (Odoo avant
        16, `--load` de l'unité) ; ni sudo proposé, ni exécution."""
        jeu = self.jouer("_ops_odoo_conf_preload", code=3)
        self.assertFalse(jeu.confirm.called)
        self.assertFalse(jeu.terminal.called)
        self.assertNotIn(t_("Not readable by this account; with sudo:"), jeu.sortie)
        self.assertIn(t_("The simulation refused: nothing was done."), jeu.sortie)

    def test_prechargement_refuse_ou_abandonne_n_ecrit_rien(self):
        jeu = self.jouer("_ops_odoo_conf_preload", code=1)
        self.assertFalse(jeu.terminal.called)
        self.assertFalse(jeu.confirm.called)
        self.assertIn(t_("The simulation refused: nothing was done."), jeu.sortie)
        jeu = self.jouer("_ops_odoo_conf_trim", confirme=False)
        self.assertFalse(jeu.terminal.called)

    def test_prechargement_illisible_simule_sous_sudo(self):
        jeu = self.jouer("_ops_odoo_conf_trim", code=2)
        premiere, seconde = [appel.args[0] for appel in jeu.terminal.call_args_list]
        self.assertEqual(premiere[0], "sudo")
        self.assertEqual(premiere[-2:], ["--trim", "--dry-run"])
        self.assertEqual(seconde[-1], "--trim")
        self.assertNotIn("--yes", seconde)
        jeu = self.jouer("_ops_odoo_conf_trim", code=2, confirme=False)
        self.assertFalse(jeu.terminal.called)

    def test_sante_d_une_url_tapee(self):
        for saisies, attendu in (
            (["example.org", "", ""], "--url https://example.org"),
            (
                ["https://www.example.org/web", "example.org", ""],
                "--url https://www.example.org --mail-domain example.org",
            ),
            (
                ["example.org", "", "127.0.0.1:8443"],
                "--url https://example.org --connect-to 127.0.0.1:8443",
            ),
        ):
            with self.subTest(saisies=saisies):
                jeu = self.jouer("_ops_health_url", saisies)
                (commande,) = jeu.todo.execute.commandes
                self.assertIn("health_check.py", commande)
                self.assertNotIn("--service", commande)
                self.assertTrue(commande.endswith(attendu), commande)
                self.assertFalse(jeu.terminal.called)
        jeu = self.jouer("_ops_health_url", ["example.org", "", ""], code=2)
        self.assertFalse(jeu.terminal.called)
        jeu = self.jouer("_ops_health_url", ["example.org", "", "a b"])
        self.assertEqual(jeu.todo.execute.commandes, [])

    def test_sante_des_url_du_profil(self):
        ecrire_profil(health_check={"url": ["https://erp.example.org"]})
        jeu = self.jouer("_ops_health_url", [""])
        (commande,) = jeu.todo.execute.commandes
        self.assertNotIn("--url", commande)
        self.assertNotIn("--service", commande)
        self.assertTrue(commande.endswith(chemin_profil()), commande)
        self.assertIn("https://erp.example.org", jeu.confirm.call_args.args[0])
        jeu = self.jouer("_ops_health_url", ["www.example.org", "", ""], confirme=False)
        (commande,) = jeu.todo.execute.commandes
        self.assertTrue(commande.endswith("--url https://www.example.org"), commande)

    def test_sante_et_adresse_de_connexion_du_profil(self):
        """L'adresse du profil s'applique d'elle-même : rien à passer sur
        une réponse vide, `--profile-unset` sur « - », la saisie sinon."""
        ecrire_profil(
            health_check={
                "url": ["https://erp.example.org"],
                "connect_to": "127.0.0.1",
            }
        )
        for saisie, fin in (
            ("", chemin_profil()),
            ("-", "--profile-unset connect_to"),
            ("192.0.2.10:8443", "--connect-to 192.0.2.10:8443"),
        ):
            with self.subTest(saisie=saisie):
                jeu = self.jouer("_ops_health_url", [saisie])
                (commande,) = jeu.todo.execute.commandes
                self.assertTrue(commande.endswith(fin), commande)

    def test_prechauffage_d_une_url(self):
        """URL validée, adresse de connexion et workers facultatifs ; ni
        `--service` ni sudo."""
        for saisies, fin in (
            (["example.org", "", ""], "--deep --url https://example.org"),
            (
                ["https://www.example.org/x", "127.0.0.1", "4"],
                "--deep --url https://www.example.org --connect-to 127.0.0.1"
                " --workers 4",
            ),
        ):
            with self.subTest(saisies=saisies):
                jeu = self.jouer("_ops_warmup_url", saisies)
                (commande,) = jeu.todo.execute.commandes
                self.assertIn("warmup_http.py", commande)
                self.assertNotIn("--service", commande)
                self.assertTrue(commande.endswith(fin), commande)
        jeu = self.jouer("_ops_warmup_url", ["example.org", "", ""], code=2)
        self.assertFalse(jeu.terminal.called)
        for saisies in (
            ["ftp://example.org"],
            ["example.org", "hote invalide"],
            ["example.org", "", "-1"],
            ["example.org", "", "quatre"],
        ):
            with self.subTest(saisies=saisies):
                jeu = self.jouer("_ops_warmup_url", saisies)
                self.assertEqual(jeu.todo.execute.commandes, [])

    def test_prechauffage_d_une_url_et_adresse_du_profil(self):
        """Le préchauffage n'a pas d'adresse de connexion dans son profil :
        celle de la santé est proposée, et passée explicitement."""
        ecrire_profil(health_check={"connect_to": "127.0.0.1"})
        jeu = self.jouer("_ops_warmup_url", ["example.org", "", ""])
        (commande,) = jeu.todo.execute.commandes
        self.assertIn("--connect-to 127.0.0.1", commande)
        jeu = self.jouer("_ops_warmup_url", ["example.org", "-", ""])
        (commande,) = jeu.todo.execute.commandes
        self.assertNotIn("--connect-to", commande)

    def test_prechauffage_d_une_url_hors_du_profil(self):
        """Le login et la base de l'instance ne partent vers un hôte qui
        n'est pas une URL de santé du profil que sur accord ; sans accord,
        `--profile-unset` les écarte et aucun secret n'est lu."""
        ecrire_profil(
            instance={"db": "exemple_db"},
            warmup={"login": "bot"},
            health_check={"url": ["https://erp.example.org"]},
        )
        ecartes = "--profile-unset login --profile-unset database"
        question = todo_i18n.t(
            "{host} is not a URL of the profile (health_check.url): send"
            " it the login, the API key and the database of {service}?"
        ).format(host="autre.example.org", service=SERVICE)
        # L'hôte du profil : aucune question.
        todo = nouveau_todo()
        with mock.patch.object(
            todo, "_ops_secrets", wraps=todo._ops_secrets
        ) as secrets:
            jeu = self.jouer("_ops_warmup_url", ["erp.example.org", "-", ""], todo=todo)
        (commande,) = jeu.todo.execute.commandes
        self.assertNotIn("--profile-unset login", commande)
        jeu.confirm.assert_not_called()
        secrets.assert_called_once()
        # Un autre hôte, refusé : rien de l'instance ne part.
        todo = nouveau_todo()
        with mock.patch.object(
            todo, "_ops_secrets", side_effect=AssertionError
        ) as secrets:
            jeu = self.jouer(
                "_ops_warmup_url",
                ["autre.example.org", "-", ""],
                confirme=False,
                todo=todo,
            )
        (commande,) = jeu.todo.execute.commandes
        self.assertIn(ecartes, commande)
        self.assertEqual(jeu.confirm.call_args.args[0], question)
        secrets.assert_not_called()
        # Accepté : le profil s'applique.
        jeu = self.jouer(
            "_ops_warmup_url", ["autre.example.org", "-", ""], confirme=True
        )
        (commande,) = jeu.todo.execute.commandes
        self.assertNotIn("--profile-unset login", commande)

    def test_url_ou_domaine_invalide_ne_lance_rien(self):
        for saisies in (
            ["ftp://example.org"],
            ["https://u:p@example.org"],
            [""],
            ["example.org", "-f/etc/passwd"],
            ["example.org", "a;b"],
        ):
            with self.subTest(saisies=saisies):
                jeu = self.jouer("_ops_health_url", saisies)
                self.assertEqual(jeu.todo.execute.commandes, [])


class FauxCoffre:
    def __init__(self, valeurs=None):
        self.valeurs = dict(valeurs or {})
        self.lus = []

    def get(self, ref):
        self.lus.append(ref)
        return self.valeurs.get(ref)


class TestSecretsDuPrechauffage(Base):
    """La clé d'API du profil (référence KeePass) arrive au préchauffage
    par un fichier 0600 du tmpfs, retiré après succès, exception, Ctrl-C
    et reprise sous sudo ; sa valeur ne paraît nulle part."""

    def setUp(self):
        super().setUp()
        ecrire_profil(
            warmup={"login": "warmup-bot", "api_key_file": {"kdbx": REFERENCE}}
        )
        tmpfs = tempfile.TemporaryDirectory(prefix="erplibre-tmpfs-")
        self.addCleanup(tmpfs.cleanup)
        self.tmpfs = tmpfs.name
        self.journal = io.StringIO()
        execution.set_session_journal(self.journal)
        self.addCleanup(execution.set_session_journal, None)
        for patch in (
            mock.patch.dict(os.environ, {"XDG_RUNTIME_DIR": self.tmpfs}),
            mock.patch.object(ops_settings, "DEV_SHM", "/nulle/part"),
        ):
            patch.start()
            self.addCleanup(patch.stop)
        self.vus = []

    def todo(self, code=0, coffre=True):
        todo = nouveau_todo(code)
        todo._ops_coffre = lambda: (
            FauxCoffre({"kdbx:" + REFERENCE: SECRET}) if coffre else None
        )
        return todo

    def terminal_reel(self, effet=None):
        """`lancer_au_terminal` réel (il journalise), son subprocess.run
        remplacé : il retient l'état du fichier de secret au lancement."""

        def run(argv, **kw):
            chemin = argv[argv.index("--api-key-file") + 1]
            info = os.stat(chemin)
            self.vus.append(
                (
                    chemin,
                    stat.S_IMODE(info.st_mode),
                    Path(chemin).read_text(),
                )
            )
            if effet is not None:
                raise effet
            return mock.Mock(returncode=0)

        return mock.patch("script.todo.todo_journal.subprocess.run", side_effect=run)

    def jouer_secret(self, todo, confirme=True, effet=None):
        sortie = io.StringIO()
        with (
            mock.patch(
                "script.todo.ops_menu.click.confirm", return_value=confirme
            ) as confirm,
            self.terminal_reel(effet),
            contextlib.redirect_stdout(sortie),
            contextlib.redirect_stderr(sortie),
        ):
            todo._ops_warmup_deep()
        return sortie.getvalue(), confirm

    def assertJamaisExpose(self, todo, sortie):
        self.assertNotIn(SECRET, sortie)
        self.assertNotIn(SECRET, " ".join(todo.execute.commandes))
        self.assertNotIn(SECRET, self.journal.getvalue())
        self.assertEqual(os.listdir(self.tmpfs), [])

    def test_fichier_0600_puis_retire(self):
        vus = []

        class Execute(FauxExecute):
            def exec_command_live(self, cmd, **kw):
                chemin = cmd.split("--api-key-file ")[1].split()[0]
                vus.append((Path(chemin).read_text(), os.stat(chemin)))
                return super().exec_command_live(cmd, **kw)

        todo = self.todo()
        todo.execute = Execute()
        sortie, _ = self.jouer_secret(todo)
        (commande,) = todo.execute.commandes
        self.assertIn(f"--api-key-file {self.tmpfs}{os.sep}", commande)
        self.assertNotIn("--profile-unset login", commande)
        ((contenu, info),) = vus
        self.assertEqual(contenu, SECRET)
        self.assertEqual(stat.S_IMODE(info.st_mode), 0o600)
        self.assertJamaisExpose(todo, sortie)

    def test_reprise_sous_sudo_dans_le_meme_bloc(self):
        todo = self.todo(code=2)
        sortie, confirm = self.jouer_secret(todo)
        self.assertTrue(confirm.called)
        ((chemin, mode, contenu),) = self.vus
        self.assertEqual((mode, contenu), (0o600, SECRET))
        self.assertIn(chemin, todo.execute.commandes[0])
        self.assertIn(f"--api-key-file {chemin}", self.journal.getvalue())
        self.assertJamaisExpose(todo, sortie)

    def test_retire_apres_exception_et_ctrl_c(self):
        for erreur in (RuntimeError("panne"), KeyboardInterrupt()):
            with self.subTest(erreur=type(erreur).__name__):
                todo = self.todo(code=2)
                with self.assertRaises(type(erreur)):
                    self.jouer_secret(todo, effet=erreur)
                self.assertEqual(os.listdir(self.tmpfs), [])

    def test_coffre_absent_option_omise(self):
        todo = self.todo(coffre=False)
        sortie, confirm = self.jouer_secret(todo)
        self.assertIn(
            t_("Continue without the authenticated warm-up?"),
            confirm.call_args.args[0],
        )
        (commande,) = todo.execute.commandes
        self.assertNotIn("--api-key-file", commande)
        self.assertNotIn("--profile-unset", commande)
        todo = self.todo(coffre=False)
        self.jouer_secret(todo, confirme=False)
        self.assertEqual(todo.execute.commandes, [])

    def test_refus_sans_tmpfs(self):
        todo = self.todo()
        with mock.patch.dict(os.environ, {"XDG_RUNTIME_DIR": ""}):
            sortie, _ = self.jouer_secret(todo)
        self.assertIn("tmpfs", sortie)
        self.assertNotIn("--api-key-file", todo.execute.commandes[0])
        self.assertNotIn(SECRET, sortie)

    def test_la_mise_a_jour_recoit_la_cle_du_groupe_warmup(self):
        """Le login et la clé du groupe `warmup` servent au préchauffage
        d'update_module (alias) : la clé arrive à l'exécution réelle par
        `--warmup-key-file`, un fichier 0600 retiré ensuite, jamais à la
        simulation."""

        def run(argv, **kw):
            chemin = argv[argv.index("--warmup-key-file") + 1]
            info = os.stat(chemin)
            self.vus.append((stat.S_IMODE(info.st_mode), Path(chemin).read_text()))
            return mock.Mock(returncode=0)

        todo = self.todo()
        sortie = io.StringIO()
        with (
            mock.patch("builtins.input", side_effect=["base", "", "", "", ""]),
            mock.patch("script.todo.ops_menu.click.confirm", return_value=True),
            mock.patch("script.todo.todo_journal.subprocess.run", side_effect=run),
            contextlib.redirect_stdout(sortie),
            contextlib.redirect_stderr(sortie),
        ):
            todo._ops_update_modules()
        self.assertEqual(self.vus, [(0o600, SECRET)])
        (simulation,) = todo.execute.commandes
        self.assertNotIn("--warmup-key-file", simulation)
        self.assertIn("--warmup-deep", simulation)
        self.assertJamaisExpose(todo, sortie.getvalue())

    def test_sans_prechauffage_le_coffre_n_est_pas_ouvert(self):
        """La liste des applications, ou une mise à jour sans
        préchauffage profond, ne lit pas la clé : le coffre n'est pas
        ouvert, aucune option de clé ne part."""
        for methode, saisies in (
            ("_ops_update_list", [""]),
            ("_ops_remove_missing", ["", ""]),
            ("_ops_update_modules", ["base", "", "", "", "n"]),
            ("_ops_restart_only", ["", "n"]),
        ):
            with self.subTest(methode=methode):
                todo = self.todo()
                todo._ops_coffre = mock.Mock(
                    side_effect=AssertionError("coffre ouvert")
                )
                jeu = self.jouer(methode, saisies, todo=todo)
                self.assertNotIn("--warmup-key-file", self.reelle(jeu))

    def test_cle_sans_login_ni_lue_ni_passee(self):
        """Une clé du profil sans `warmup.login` : update_module refuserait
        la paire incomplète (code 2). La clé n'est ni lue ni passée, et
        l'exécution réelle préchauffe sans les vues, comme la
        simulation."""
        ecrire_profil(warmup={"api_key_file": {"kdbx": REFERENCE}})
        for methode, saisies in (
            ("_ops_update_modules", ["base", "", "", "", ""]),
            ("_ops_restart_only", ["", ""]),
        ):
            with self.subTest(methode=methode):
                todo = self.todo()
                todo._ops_coffre = mock.Mock(
                    side_effect=AssertionError("coffre ouvert")
                )
                jeu = self.jouer(methode, saisies, todo=todo)
                reelle = self.reelle(jeu)
                self.assertIn("--warmup-deep", reelle)
                self.assertNotIn("--warmup-key-file", reelle)
                self.assertFalse(todo._ops_coffre.called)

    def test_purge_a_l_entree_du_menu(self):
        reste = os.path.join(self.tmpfs, "erplibre-secret-abc123")
        os.mkdir(reste)
        Path(reste, "warmup.api_key").write_text(SECRET)
        # Le dossier d'un todo vivant (un autre onglet) reste.
        vivant = f"erplibre-secret-{os.getpid()}-xyz789"
        os.mkdir(os.path.join(self.tmpfs, vivant))
        self.addCleanup(os.rmdir, os.path.join(self.tmpfs, vivant))
        todo = self.todo()
        with (
            mock.patch("script.todo.ops_menu.click.prompt", return_value="0"),
            mock.patch.object(TODO, "fill_help_info", return_value=""),
            contextlib.redirect_stdout(io.StringIO()),
        ):
            self.assertIs(todo.prompt_execute_production(), False)
        self.assertEqual(os.listdir(self.tmpfs), [vivant])


class TestDossierInscriptible(unittest.TestCase):
    """`_inscriptible` sur de vrais dossiers : celui qui existe, sinon son
    parent existant le plus proche."""

    def test_dossiers(self):
        d = tempfile.TemporaryDirectory()
        self.addCleanup(d.cleanup)
        racine = d.name
        self.assertTrue(ops_menu._inscriptible(racine))
        self.assertTrue(ops_menu._inscriptible(os.path.join(racine, "a", "b")))
        if os.geteuid() == 0:
            self.skipTest("root écrit partout")
        fermee = os.path.join(racine, "fermee")
        os.makedirs(fermee)
        os.chmod(fermee, 0o555)
        self.addCleanup(os.chmod, fermee, 0o755)
        self.assertFalse(ops_menu._inscriptible(fermee))
        self.assertFalse(ops_menu._inscriptible(os.path.join(fermee, "etat")))


class TestPrechauffageApresDemarrage(Base):
    """Le déployeur du préchauffage simule sans option : la simulation est
    l'outil seul ; après accord, l'exécution réelle sous sudo porte
    `--apply --yes` et l'empreinte du profil."""

    def setUp(self):
        super().setUp()
        ecrire_profil(warmup_unit={"delay": 45})

    def test_simulation_accord_puis_sudo(self):
        for methode, saisies, attendus in (
            ("_ops_warmup_unit_install", ["", ""], []),
            ("_ops_warmup_unit_install", ["", "30"], ["--delay", "30"]),
            ("_ops_warmup_unit_remove", [""], ["--remove"]),
        ):
            with self.subTest(methode=methode, saisies=saisies):
                jeu = self.jouer(methode, saisies)
                (simulation,) = jeu.todo.execute.commandes
                self.assertIn("install_warmup_unit.py", simulation)
                self.assertIn(f"--service {SERVICE}", simulation)
                self.assertIn(f"--profile {chemin_profil()}", simulation)
                self.assertNotIn("--apply", simulation)
                self.assertNotIn("--dry-run", simulation)
                argv = self.reelle(jeu)
                self.assertEqual(argv[0], "sudo")
                self.assertTrue(argv[2].endswith("install_warmup_unit.py"))
                for option in ("--apply", "--yes", "--profile-sha256"):
                    self.assertIn(option, argv)
                for valeur in attendus:
                    self.assertIn(valeur, argv)

    def test_l_attente_du_profil_est_proposee(self):
        questions = []

        def saisir(question=""):
            questions.append(question)
            return ""

        todo = nouveau_todo()
        with (
            mock.patch("builtins.input", side_effect=saisir),
            mock.patch(
                "script.todo.ops_menu.click.confirm", return_value=False
            ) as confirm,
            contextlib.redirect_stdout(io.StringIO()),
        ):
            todo._ops_warmup_unit_install()
        self.assertIn(
            t_("Seconds to wait after the start of Odoo (empty = {value}): ").format(
                value=45
            ),
            questions,
        )
        self.assertIn(SERVICE, confirm.call_args.args[0])

    def test_refus_et_saisie_invalide(self):
        jeu = self.jouer("_ops_warmup_unit_install", ["", ""], code=2)
        self.assertFalse(jeu.terminal.called)
        self.assertIn(t_("The simulation refused: nothing was done."), jeu.sortie)
        jeu = self.jouer("_ops_warmup_unit_install", ["", "-5"])
        self.assertEqual(jeu.todo.execute.commandes, [])
        jeu = self.jouer("_ops_warmup_unit_install", ["", ""], confirme=False)
        self.assertFalse(jeu.terminal.called)

    def test_la_cle_du_profil_part_en_credential(self):
        """La clé d'API rangée dans KeePass arrive à l'exécution réelle par
        `--credential warmup.api_key=<fichier 0600>`, jamais à la
        simulation ; sa valeur ne paraît pas."""
        ecrire_profil(
            warmup={"login": "warmup-bot", "api_key_file": {"kdbx": REFERENCE}}
        )
        vus = []

        def terminal(argv):
            option = next(a for a in argv if a.startswith("warmup.api_key="))
            chemin = option.partition("=")[2]
            vus.append(
                (
                    stat.S_IMODE(os.stat(chemin).st_mode),
                    Path(chemin).read_text(),
                )
            )
            return mock.Mock(returncode=0)

        todo = nouveau_todo()
        todo._ops_coffre = lambda: FauxCoffre({"kdbx:" + REFERENCE: SECRET})
        sortie = io.StringIO()
        with (
            mock.patch("builtins.input", side_effect=["", ""]),
            mock.patch("script.todo.ops_menu.click.confirm", return_value=True),
            mock.patch(
                "script.todo.ops_menu.todo_journal.lancer_au_terminal",
                side_effect=terminal,
            ),
            mock.patch.object(
                ops_menu.credentials, "detecter", return_value=(252, True)
            ),
            contextlib.redirect_stdout(sortie),
        ):
            todo._ops_warmup_unit_install()
        self.assertEqual(vus, [(0o600, SECRET)])
        (simulation,) = todo.execute.commandes
        self.assertNotIn("--credential", simulation)
        self.assertNotIn(SECRET, sortie.getvalue() + simulation)
        self.assertEqual(os.listdir(self.tmpfs), [])


class TestSantePeriodique(Base):
    """Le déployeur de la santé périodique simule sans option, sans secret
    ni base demandée. Sur un hôte Proxmox VE (`DOSSIER_PVE`), le menu
    demande d'abord la cible ; `--host` vise l'hôte, sans `--service`."""

    def setUp(self):
        super().setUp()
        ecrire_profil(health_timer={"on_calendar": "*-*-* *:20:00"})
        d = tempfile.TemporaryDirectory()
        self.addCleanup(d.cleanup)
        # Absent : ce poste n'est pas un hôte Proxmox VE.
        self.pve = os.path.join(d.name, "pve")
        correctif = mock.patch.object(ops_menu, "DOSSIER_PVE", self.pve)
        correctif.start()
        self.addCleanup(correctif.stop)

    def test_simulation_accord_puis_sudo(self):
        for methode, saisies, pve, attendus, absents in (
            ("_ops_health_timer_install", [""], False, [], ["--host"]),
            (
                "_ops_health_timer_install",
                ["daily"],
                False,
                ["--on-calendar", "daily"],
                ["--host"],
            ),
            ("_ops_health_timer_remove", [], False, ["--remove"], ["--host"]),
            ("_ops_health_timer_install", ["1", ""], True, [], ["--host"]),
            ("_ops_health_timer_install", ["2", ""], True, ["--host"], []),
            (
                "_ops_health_timer_remove",
                ["2"],
                True,
                ["--host", "--remove"],
                [],
            ),
        ):
            with self.subTest(methode=methode, saisies=saisies):
                if pve:
                    os.makedirs(self.pve, exist_ok=True)
                elif os.path.isdir(self.pve):
                    os.rmdir(self.pve)
                jeu = self.jouer(methode, saisies)
                (simulation,) = jeu.todo.execute.commandes
                self.assertIn("install_health_timer.py", simulation)
                self.assertIn(f"--profile {chemin_profil()}", simulation)
                self.assertNotIn("--apply", simulation)
                self.assertNotIn("--db", simulation)
                if "--host" in attendus:
                    self.assertNotIn("--service", simulation)
                else:
                    self.assertIn(f"--service {SERVICE}", simulation)
                argv = self.reelle(jeu)
                self.assertEqual(argv[0], "sudo")
                self.assertTrue(argv[2].endswith("install_health_timer.py"))
                for option in ("--apply", "--yes", "--profile-sha256"):
                    self.assertIn(option, argv)
                for valeur in attendus:
                    self.assertIn(valeur, argv)
                for valeur in absents:
                    self.assertNotIn(valeur, argv)
                self.assertFalse(any(a.startswith("--credential") for a in argv))

    def test_le_calendrier_du_profil_est_propose(self):
        questions = []

        def saisir(question=""):
            questions.append(question)
            return ""

        todo = nouveau_todo()
        with (
            mock.patch("builtins.input", side_effect=saisir),
            mock.patch(
                "script.todo.ops_menu.click.confirm", return_value=False
            ) as confirm,
            contextlib.redirect_stdout(io.StringIO()),
        ):
            todo._ops_health_timer_install()
        self.assertEqual(
            questions,
            [
                t_("When to check, OnCalendar (empty = {value}): ").format(
                    value="*-*-* *:20:00"
                )
            ],
        )
        self.assertIn("*-*-* *:20:00", confirm.call_args.args[0])
        self.assertIn(SERVICE, confirm.call_args.args[0])

    def test_refus_desaccord_ou_cible_inconnue(self):
        jeu = self.jouer("_ops_health_timer_install", [""], code=2)
        self.assertFalse(jeu.terminal.called)
        self.assertIn(t_("The simulation refused: nothing was done."), jeu.sortie)
        jeu = self.jouer("_ops_health_timer_install", [""], confirme=False)
        self.assertFalse(jeu.terminal.called)
        os.makedirs(self.pve)
        jeu = self.jouer("_ops_health_timer_remove", ["3"])
        self.assertEqual(jeu.todo.execute.commandes, [])
        self.assertIn(t_("Cancelled: expected 1 or 2."), jeu.sortie)


class TestLesMenusSontBranches(Base):
    """Chaque entrée de la racine et de chaque sous-menu, jouée au
    clavier, atteint sa méthode."""

    CHEMINS = (
        (["1"], "_ops_choisir_instance"),
        (["2", "1"], "_ops_update_modules"),
        (["2", "2"], "_ops_simulate_modules"),
        (["2", "3"], "_ops_restart_only"),
        (["2", "4"], "_ops_update_list"),
        (["2", "5"], "_ops_remove_missing"),
        (["2", "6"], "_ops_restart_postgresql"),
        (["2", "7"], "_ops_update_zip"),
        (["2", "8"], "_ops_update_git_rollback"),
        (["2", "9"], "_ops_check_activity"),
        (["3", "1"], "_ops_backup_now"),
        (["3", "2"], "_ops_backup_status"),
        (["3", "3"], "_ops_test_restore"),
        (["3", "4"], "_ops_restore_new_database"),
        (["3", "5"], "_ops_test_restore_file"),
        (["3", "6"], "_ops_orphan_tables"),
        (["3", "7"], "_ops_orphan_drop"),
        (["4", "1"], "_ops_log_since_last"),
        (["4", "2"], "_ops_log_last_hours"),
        (["4", "3"], "_ops_log_hourly"),
        (["4", "4"], "_ops_mail_list"),
        (["4", "5"], "_ops_mail_retry"),
        (["4", "6"], "_ops_log_errors_only"),
        (["4", "7"], "_ops_log_with_db"),
        (["4", "8"], "_ops_mail_overview"),
        (["5", "1"], "_ops_health_local"),
        (["5", "2"], "_ops_health_url"),
        (["5", "3"], "_ops_warmup_deep"),
        (["5", "4"], "_ops_odoo_conf_check"),
        (["5", "5"], "_ops_warmup_url"),
        (["5", "6"], "_ops_odoo_conf_preload"),
        (["5", "7"], "_ops_odoo_conf_trim"),
        (["5", "8"], "_ops_health_assets"),
        (["6", "1"], "_ops_perf_audit"),
        (["6", "2"], "_ops_settings_host_local"),
        (["6", "3"], "_ops_perf_audit_json"),
        (["6", "4"], "_ops_perf_health"),
        (["6", "5"], "_ops_perf_raw_state"),
        (["6", "6"], "_ops_perf_inside"),
        (["6", "7"], "_ops_perf_io_latency"),
        (["6", "8"], "_ops_perf_remove_state"),
        (["7", "1"], "_ops_timers_status"),
        (["7", "2"], "_ops_backup_timer_install"),
        (["7", "3"], "_ops_backup_timer_remove"),
        (["7", "4"], "_ops_warmup_unit_install"),
        (["7", "5"], "_ops_warmup_unit_remove"),
        (["7", "6"], "_ops_health_timer_install"),
        (["7", "7"], "_ops_health_timer_remove"),
        (["8", "1"], "_ops_settings_edit"),
        (["8", "2"], "_ops_settings_show"),
        (["8", "3"], "_ops_settings_check"),
        (["8", "4"], "_ops_settings_secrets"),
        (["8", "5"], "_ops_settings_delete"),
        (["8", "6"], "_ops_settings_host"),
    )

    def naviguer(self, touches, methode):
        todo = nouveau_todo()
        retours = touches + ["0"] * len(touches)
        sortie = io.StringIO()
        with (
            mock.patch("script.todo.ops_menu.click.prompt", side_effect=retours),
            mock.patch.object(TODO, "fill_help_info", return_value=""),
            mock.patch.object(TODO, methode) as feuille,
            contextlib.redirect_stdout(sortie),
        ):
            self.assertIs(todo.prompt_execute_production(), False)
        return feuille, sortie.getvalue()

    def test_chaque_entree_atteint_sa_methode(self):
        for touches, methode in self.CHEMINS:
            with self.subTest(touches=touches, methode=methode):
                feuille, _ = self.naviguer(list(touches), methode)
                feuille.assert_called_once_with()

    def test_l_en_tete_nomme_l_instance_et_le_profil(self):
        ecrire_profil(backup={"keep_daily": 10})
        _feuille, sortie = self.naviguer(["8", "2"], "_ops_settings_show")
        self.assertIn(f"🏭 {t_('Instance:')} {SERVICE}", sortie)
        self.assertIn("(1 value(s))", sortie)

    def test_choix_inconnu(self):
        _feuille, sortie = self.naviguer(["9"], "_ops_menu_update")
        self.assertIn(t_("Command not found !"), sortie)

    def test_entree_26_du_menu_execute(self):
        source = (RACINE / "script" / "todo" / "todo.py").read_text()
        self.assertIn(
            '[26] {t("Production - Update, back up, restore and watch a'
            ' systemd instance")}',
            source,
        )
        self.assertIn("status = self.prompt_execute_production()", source)
        self.assertEqual(TODO._MENU_LABELS["prompt_execute_production"], "Production")


if __name__ == "__main__":
    unittest.main()
