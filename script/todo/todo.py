#!/usr/bin/env python3
# © 2021-2026 TechnoLibre (http://www.technolibre.ca)
# License AGPL-3.0 or later (http://www.gnu.org/licenses/agpl)

import ast
import configparser
import datetime
import difflib
import importlib.util
import inspect
import json
import logging
import os
import re
import shlex
import shutil
import socket
import subprocess
import sys
import tempfile
import time
import xml.etree.ElementTree as ET
import zipfile

new_path = os.path.normpath(os.path.join(os.path.dirname(__file__), "..", ".."))
sys.path.append(new_path)


# Garde d'amorçage, joué seulement quand todo.py est le programme lancé : il
# relance dans le venv d'outillage, ou refuse avec le geste qui le bâtit, au
# lieu d'une trace brute à l'import. Il parse sous 3.7 pour parler à un vieux
# python. Messages en anglais hors t() : todo_i18n n'est pas encore importé.
RELAUNCH_ENV = "EL_TODO_VENV_RELAUNCHED"
# Modules tiers que charge l'import de ce fichier et de ses mixins : un seul
# absent fait lever l'import, ou boucler crash_diagnostic. Ceux qu'un menu
# n'importe qu'à l'usage n'y figurent pas, ils ne bloquent pas le démarrage.
REQUIRED_MODULES = "click colorama dotenv humanize urwid".split()
INSTALL_CMD = "./script/install/install_erplibre.sh"


def _read_conf(name, fallback):
    """Rend la première ligne non vide et non commentée de conf/<name>."""
    try:
        with open(os.path.join(new_path, "conf", name), encoding="utf-8") as f:
            for line in f:
                line = line.strip()
                if line and not line.startswith("#"):
                    return line
    except (OSError, UnicodeDecodeError):
        pass
    sys.stderr.write("conf/%s unreadable, assuming %s\n" % (name, fallback))
    return fallback


VENV_ERPLIBRE = _read_conf("python-erplibre-venv", ".venv.erplibre")
VENV_DIR = os.path.join(new_path, VENV_ERPLIBRE)
VENV_PYTHON = os.path.join(VENV_DIR, "bin", "python")
# Interpréteur du venv dédié au Stream Deck. Les jeux tournent sous lui et
# non par leur shebang : un shebang ne peut pas nommer un chemin relatif au
# checkout, et le python du système n'a pas les modules du deck.
VENV_STREAMDECK_PYTHON = os.path.join(new_path, ".venv.streamdeck", "bin", "python")
# Passe le deck du service Stream Deck au jeu, puis le lui rend.
ERPLIBRE_HOME_STREAMDECK_HANDOVER = os.path.join(
    new_path, "script", "install", "erplibre_home_streamdeck_handover.sh"
)
# Les jeux sont un dépôt à part, que Google Repo pose dans
# script/stream_deck/games/ ; games_cli.py, que chaque jeu importe,
# témoigne qu'ils sont installés, comme deck_games_present de
# erplibre_home_settings.sh.
STREAMDECK_GAMES_CLI = os.path.join(
    new_path, "script", "stream_deck", "games", "games_cli.py"
)


def _in_venv():
    # sys.prefix et non le binaire : <venv>/bin/python est un lien vers sa base.
    return os.path.realpath(sys.prefix) == os.path.realpath(VENV_DIR)


def _relaunch(marker):
    """Remplace le processus par le python du venv ; OSError si impossible."""
    env = dict(os.environ)
    env[RELAUNCH_ENV] = marker
    argv = [VENV_PYTHON, os.path.abspath(__file__)] + sys.argv[1:]
    os.execve(VENV_PYTHON, argv, env)


def _bootstrap():
    # La relance passe avant la version : un python trop vieux avec un venv
    # sain doit relancer, pas refuser.
    relaunched = os.environ.get(RELAUNCH_ENV)
    if not relaunched and not _in_venv() and os.access(VENV_PYTHON, os.X_OK):
        try:
            _relaunch("1")
        except OSError:
            pass
    voulue = _read_conf("python-erplibre-version", "3.15")
    missing = [m for m in REQUIRED_MODULES if not importlib.util.find_spec(m)]
    if sys.version_info[:2] >= tuple(map(int, voulue.split(".")[:2])):
        if not missing:
            os.environ.pop(RELAUNCH_ENV, None)
            return
        reason = "missing modules: %s" % ", ".join(missing)
    else:
        reason = "Python %s is older than %s" % (
            sys.version.split()[0],
            voulue,
        )
    print("TODO cannot start from %s: %s." % (sys.executable, reason))
    print("Install the tools virtualenv %s with:" % VENV_ERPLIBRE)
    print("\n    %s\n" % INSTALL_CMD)
    # Amorçage de « make » sur un clone neuf : proposer l'installation, une
    # fois. En mode non interactif, la lancer sans question : ce mode EST la
    # demande d'installer, et rien ne suit sans le venv d'outillage.
    non_interactive = (
        os.environ.get("EL_NON_INTERACTIVE") == "1"
        or "--non-interactive" in sys.argv[1:]
    )
    if non_interactive:
        os.environ["EL_NON_INTERACTIVE"] = "1"
        # Rien ne s'installe tant qu'une réponse manque : le module de
        # réponses ne dépend que de la bibliothèque standard.
        from script.todo import install_non_interactif

        argv = sys.argv[2:] if sys.argv[1:2] == ["install"] else []
        code = install_non_interactif.verifier(argv, os.environ)
        if code:
            sys.exit(code)
        # La réponse sur mise sert déjà au venv d'outillage, posé ci-dessous.
        reponses, mode, _ = install_non_interactif.preparer(argv, os.environ)
        install_non_interactif.exporter(reponses, mode, os.environ)
    if relaunched != "installed" and (
        non_interactive or (os.isatty(0) and os.isatty(1))
    ):
        if non_interactive:
            print("Run it now? yes (EL_NON_INTERACTIVE=1)")
            answer = "y"
        else:
            try:
                answer = input("Run it now? [y/o/N] ")
            except (EOFError, KeyboardInterrupt):
                answer = ""
        if answer.strip().lower() in ("y", "yes", "o", "oui"):
            if subprocess.call([INSTALL_CMD], cwd=new_path) != 0:
                print("Installation failed, see above.")
            else:
                try:
                    _relaunch("installed")
                except OSError:
                    print("Installed, but %s does not start." % VENV_PYTHON)
    sys.exit(1)


if __name__ == "__main__":
    _bootstrap()


from script.config import config_file
from script.execute import execute
from script.todo import (
    claude_reglages,
    dev_tools,
    healthcheck,
    install_non_interactif,
    mobile_build,
    postgresql_upgrade,
    ssh_config,
    todo_etat,
    todo_install,
    todo_journal,
    todo_prefs,
)
from script.todo import erplibre_home_service as service
from script.todo.assistant_menu import AssistantMenuMixin
from script.todo.call_infra_menu import CallInfraMenuMixin
from script.todo.container_menu import ContainerMenuMixin
from script.todo.database_manager import DatabaseManager
from script.todo.erplibre_target_menu import ErplibreTargetMenuMixin
from script.todo.format_menu import FormatMenuMixin
from script.todo.geocoder_menu import GeocoderMenuMixin
from script.todo.git_fork_menu import GitForkMenuMixin
from script.todo.git_worktree_menu import GitWorktreeMenuMixin
from script.todo.worktree_checkout_menu import WorktreeCheckoutMenuMixin
from script.todo.git_repo_menu import GitRepoMenuMixin, gel_des_sources
from script.todo.install_update_menu import InstallUpdateMenuMixin
from script.todo.kdbx_manager import KdbxManager
from script.todo.longtest_menu import LongTestMenuMixin
from script.todo.mobile_menu import MobileMenuMixin
from script.todo.module_menu import ModuleMenuMixin
from script.todo.ntfy_mobile_menu import NtfyMobileMenuMixin
from script.todo.proxmox_menu import ProxmoxMenuMixin
from script.todo.python_menu import PythonMenuMixin
from script.todo.qemu_access import QemuAccessMixin
from script.todo.qemu_cache_menu import QemuCacheMenuMixin
from script.todo.qemu_deploy import QemuDeployMixin
from script.todo.qemu_install import QemuInstallMixin
from script.todo.qemu_manage import QemuManageMixin
from script.todo.qemu_menu import QemuMenuMixin
from script.todo.qemu_network import QemuNetworkMixin
from script.todo.qemu_recover import QemuRecoverMixin
from script.todo.qemu_usb_menu import QemuUsbMixin
from script.todo.seal_menu import SealMenuMixin
from script.todo.ssh_key_menu import SshKeyMenuMixin
from script.todo import erplibre_home_status
from script.todo.streamdeck_menu import RACINE as ERPLIBRE_HOME_RACINE
from script.todo.streamdeck_menu import StreamDeckMenuMixin
from script.todo.studio_menu import StudioMenuMixin
from script.todo.system_crash_menu import SystemCrashMenuMixin
from script.todo.system_fd_menu import SystemFdMenuMixin
from script.todo.system_io_menu import SystemIoMenuMixin
from script.todo.system_journal_menu import SystemJournalMenuMixin
from script.todo.system_menu import SystemMenuMixin
from script.todo.system_watch_menu import SystemWatchMenuMixin
from script.todo.todo_couleur import bleu_poudre, quitter, retour
from script.todo.todo_i18n import get_lang, lang_is_configured, set_lang, t
from script.todo.transform_menu import TransformMenuMixin
from script.todo.version_manager import get_odoo_version, odoo_tree_layout
from script.todo.vpn_menu import VpnMenuMixin
from script.version import install_odoo_versions

ERROR_LOG_PATH = ".erplibre.error.txt"
# Le générateur des images de image_db/, lancé avec le Python des outils.
IMAGE_DB_BIN = f"./{VENV_ERPLIBRE}/bin/python3 ./script/database/image_db.py"
ENABLE_CRASH = False
CRASH_E = None
# Support mobile ERPLibre
ANDROID_DIR = "android"
MOBILE_HOME_PATH = "./mobile/erplibre_home_mobile"
STRINGS_FILE = os.path.join(
    MOBILE_HOME_PATH, ANDROID_DIR, "app/src/main/res/values/strings.xml"
)
GRADLE_FILE = os.path.join(MOBILE_HOME_PATH, ANDROID_DIR, "app/build.gradle")

# GitPython, importé plus bas, refuse de se charger sans exécutable git et
# rendrait un traceback. ./todo.sh, par install.sh, propose de le poser.
if shutil.which("git") is None:
    print(
        t(
            "git is missing and TODO needs it: run ./todo.sh, which offers to install it."
        )
    )
    sys.exit(1)

try:
    import click
    import dotenv
    import humanize

    # openai n'est chargé qu'à l'usage, par l'assistant : l'importer ici
    # doublerait la durée de l'import de TODO, à chaque lancement.
    import todo_file_browser

    # import urwid
    # TODO implement rich for beautiful print and table
    # import rich
    import todo_upgrade
except ModuleNotFoundError as e:
    humanize = None
    ENABLE_CRASH = True
    CRASH_E = e

# Seulement pour le programme lancé : un groupe de processus (forkserver)
# réimporte ce fichier sous « __mp_main__ », et la ligne s'afficherait une
# seconde fois au milieu d'un menu.
if not ENABLE_CRASH and __name__ == "__main__":
    print(t("Importation success!"))

logging.basicConfig(
    format=(
        "%(asctime)s,%(msecs)d %(levelname)-8s [%(filename)s:%(lineno)d] %(message)s"
    ),
    datefmt="%Y-%m-%d:%H:%M:%S",
    level=logging.INFO,
)
_logger = logging.getLogger(__name__)

CONFIG_FILE = "./script/todo/todo.json"
CONFIG_OVERRIDE_FILE = "./private/todo/todo.json"
LOGO_ASCII_FILE = "./script/todo/logo_ascii.txt"


class TODO(
    # L'ordre est celui de la lecture, pas de la résolution : aucun nom n'est
    # défini deux fois (une classe unique jusqu'ici), donc aucune priorité à
    # arbitrer. Chaque fichier porte un sujet, et son en-tête dit sa frontière.
    QemuCacheMenuMixin,
    QemuMenuMixin,
    QemuDeployMixin,
    QemuInstallMixin,
    QemuManageMixin,
    QemuNetworkMixin,
    QemuRecoverMixin,
    QemuAccessMixin,
    QemuUsbMixin,
    ProxmoxMenuMixin,
    LongTestMenuMixin,
    StudioMenuMixin,
    NtfyMobileMenuMixin,
    CallInfraMenuMixin,
    TransformMenuMixin,
    VpnMenuMixin,
    GeocoderMenuMixin,
    PythonMenuMixin,
    AssistantMenuMixin,
    ContainerMenuMixin,
    GitRepoMenuMixin,
    GitForkMenuMixin,
    GitWorktreeMenuMixin,
    WorktreeCheckoutMenuMixin,
    InstallUpdateMenuMixin,
    ErplibreTargetMenuMixin,
    ModuleMenuMixin,
    FormatMenuMixin,
    SealMenuMixin,
    SshKeyMenuMixin,
    StreamDeckMenuMixin,
    SystemMenuMixin,
    SystemFdMenuMixin,
    SystemIoMenuMixin,
    SystemJournalMenuMixin,
    SystemCrashMenuMixin,
    SystemWatchMenuMixin,
    MobileMenuMixin,
):
    def __init__(self):
        self.dir_path = None
        self.selected_file_path = None
        self.config_file = config_file.ConfigFile()
        self.execute = execute.Execute()
        self.kdbx_manager = KdbxManager(self.config_file)
        self.db_manager = DatabaseManager(self.execute, self.fill_help_info)

    def _ask_language(self):
        if not lang_is_configured():
            print()
            print("🌍 Choisir la langue / Choose language:")
            print("[1] 🇫🇷 Français")
            print("[2] 🇬🇧 English")
            choice = ""
            while choice not in ("1", "2"):
                choice = input("Select / Choisir : ").strip()
            if choice == "1":
                set_lang("fr")
            else:
                set_lang("en")

    def _change_language(self):
        print()
        print("🌍 " + t("Choose language / Choisir la langue") + ":")
        print(f"[1] 🇫🇷 {t('French')}")
        print(f"[2] 🇬🇧 {t('English')}")
        print(f"{retour(t('Back'))}")
        choice = ""
        while choice not in ("0", "1", "2"):
            choice = input(t("Select: ")).strip()
        if choice == "0":
            return False
        elif choice == "1":
            set_lang("fr")
        else:
            set_lang("en")
        print(t("Language changed to: English"))

    def run(self):
        with open(self.config_file.get_logo_ascii_file_path()) as my_file:
            print(my_file.read())
        self._ask_language()
        print(t("Opening TODO ..."))
        todo_etat.afficher(self._claude_context_root())
        todo_etat.proposer_surveillance(self._system_watch_installer)
        print(f"🤖 {t('=> Enter your choice by number and press Enter!')}")
        help_info = f"""{self._menu_header()}
[1] {t("Execute")}
[2] {t("Install")}
[3] {t("Assistant")}
[4] {t("Healthcheck")}
[5] {t("Navigation telemetry (TUI)")}
[6] {t("Configuration")}
{quitter()}
"""
        while True:
            try:
                status = click.prompt(help_info)
            except NameError:
                print("Do")
                print(f"source ./{VENV_ERPLIBRE}/bin/activate && make")
                sys.exit(1)
            except ImportError:
                print("Do")
                print(f"source ./{VENV_ERPLIBRE}/bin/activate && make")
                sys.exit(1)
            except click.exceptions.Abort:
                sys.exit(0)
            print()
            if status == "0":
                break
            elif status == "1":
                self.prompt_execute()
            elif status == "2":
                self.prompt_install()
            elif status == "3":
                self.prompt_assistant()
            elif status == "4":
                self.prompt_healthcheck()
            elif status == "5":
                self._todo_telemetry_tui()
            elif status == "6":
                self.prompt_configuration()
            # elif status == "3" or status == "install":
            #     print("install")
            else:
                print(t("Command not found !"))

        print(status)
        # manipuler()

    def prompt_assistant(self):
        """Ce qui s'adresse à l'humain : une question, son courriel, ses SMS."""
        from script.todo.mail.menu import prompt_execute_mail
        from script.todo.modem.menu import prompt_execute_modem
        from script.todo.sms.menu import prompt_execute_sms

        while True:
            help_info = f"""{self._menu_header()}
[1] {t("AI - Agents, models and telemetry")}
[2] {t("mail_menu")}
[3] {t("sms_menu")}
[4] {t("modem_menu")}
{retour(t("Back"))}"""
            status = click.prompt(help_info)
            print()
            if status == "0":
                return
            if status == "1":
                self.prompt_assistant_ia()
            elif status == "2":
                prompt_execute_mail(self)
            elif status == "3":
                prompt_execute_sms(self, "mobile")
            elif status == "4":
                prompt_execute_modem(self)
            else:
                print(t("Command not found !"))

    def prompt_execute(self):
        help_info = f"""{self._menu_header()}

── {t("Development")} ──
[1] {t("Code - Developer tools")}
[2] {t("Config - Configuration file management")}
[3] {t("Run - Execute and install an instance")}
[4] {t("Test - Test an Odoo module")}
[5] {t("Process - Execution tools")}
[6] {t("Uninstall - Remove an Odoo version")}
[7] {t("Image Odoo - Database images for a quick installation")}
[8] {t("Analyse module - Odoo modules of the checkout")}
[9] {t("Python - Poetry and Python tools")}
[10] {t("Git repository - Repositories and git tools")}
[11] {t("Coverage - Track the code covered by tests")}

── {t("Data")} ──
[12] {t("Database - Database tools")}
[13] {t("Analyse - Odoo database analysis")}
[14] {t("Transform data - Transform your data")}

── {t("Sources & documentation")} ──
[15] {t("Shell - Shell tools")}
[16] {t("Doc - Documentation search")}

── {t("AI & automation")} ──
[17] {t("Automation - Demonstration of developed features")}

── {t("Deployment, network & security")} ──
[18] {t("Deploy - Deploy ERPLibre locally")}
[19] {t("Network - Network tools")}
[20] {t("Security - Dependency audit and key generation")}
[21] {t("Docker / Podman - Container engines")}

── {t("System")} ──
[22] {t("System - Diagnostic and disk space")}
[23] {t("Mobile - Android devices over adb")}

── {t("🏠 ERPLibre Home")} ──
[24] {t("ERPLibre Home - GNOME extension and Stream Deck")}
{retour(t("Back"))}
"""
        while True:
            status = click.prompt(help_info)
            print()
            if status == "0":
                return
            elif status == "1":
                status = self.prompt_execute_code()
                if status is not False:
                    return
            elif status == "2":
                status = self.prompt_execute_config()
                if status is not False:
                    return
            elif status == "3":
                status = self.prompt_execute_instance()
                if status is not False:
                    return
            elif status == "4":
                status = self.prompt_execute_test()
                if status is not False:
                    return
            elif status == "5":
                status = self.prompt_execute_process()
                if status is not False:
                    return
            elif status == "6":
                status = self.prompt_execute_uninstall()
                if status is not False:
                    return
            elif status == "7":
                status = self.prompt_execute_image_db()
                if status is not False:
                    return
            elif status == "8":
                status = self.prompt_execute_module_analysis()
                if status is not False:
                    return
            elif status == "9":
                status = self.prompt_execute_python()
                if status is not False:
                    return
            elif status == "10":
                status = self.prompt_execute_git()
                if status is not False:
                    return
            elif status == "11":
                status = self.prompt_execute_coverage()
                if status is not False:
                    return
            elif status == "12":
                status = self.prompt_execute_database()
                if status is not False:
                    return
            elif status == "13":
                status = self.prompt_execute_analyse()
                if status is not False:
                    return
            elif status == "14":
                status = self.prompt_execute_transform()
                if status is not False:
                    return
            elif status == "15":
                status = self.prompt_execute_shell()
                if status is not False:
                    return
            elif status == "16":
                status = self.prompt_execute_doc()
                if status is not False:
                    return
            elif status == "17":
                status = self.prompt_execute_function()
                if status is not False:
                    return
            elif status == "18":
                status = self.prompt_execute_deploy()
                if status is not False:
                    return
            elif status == "19":
                status = self.prompt_execute_network()
                if status is not False:
                    return
            elif status == "20":
                status = self.prompt_execute_security()
                if status is not False:
                    return
            elif status == "21":
                status = self.prompt_execute_container()
                if status is not False:
                    return
            elif status == "22":
                status = self.prompt_execute_system()
                if status is not False:
                    return
            elif status == "23":
                status = self.prompt_execute_mobile()
                if status is not False:
                    return
            elif status == "24":
                status = self.prompt_execute_streamdeck()
                if status is not False:
                    return
            else:
                print(t("Command not found !"))

    def _demander_systeme(self):
        """Demande l'étape système ; rend True sur un oui. Posée APRÈS le
        choix de prompt_install : une technologie qui installe ses propres
        paquets ne passe pas ici. Pour une version d'Odoo, elle vient après
        la dernière question qui offre « 0: Back » : un retour ne laisse
        rien d'installé.

        Entrée vaut oui quand _systeme_manquant trouve un manque, qui est
        nommé ; non quand tout est là."""
        manque = self._systeme_manquant()
        if manque:
            print(f"⚠  {t('System packages missing:')} {', '.join(manque)}")
            return self._is_yes_default_yes(
                input(
                    f"💬 {t('First system installation? Installs the system packages first (Y/n): ')}"
                )
            )
        return self._is_yes(
            input(
                f"💬 {t('First system installation? Installs the system packages first (y/N): ')}"
            )
            .strip()
            .lower()
        )

    @staticmethod
    def _systeme_manquant():
        """Rend ce que l'étape système poserait et qui manque, dans une
        liste vide quand tout est là. Sondé sans rien installer, pour tous
        les systèmes que sert install_dev.sh : les commandes git, make,
        cc, psql, node et npm, puis le rôle PostgreSQL du compte, que pose
        el_postgres_role (script/install/lib_postgres_role.sh) et sans
        lequel Odoo ne se connecte pas. Une sonde, et non un inventaire des
        paquets : elle ne fait que choisir le défaut de la question.

        Les commandes se cherchent dans le PATH, puis dans les dossiers où
        Homebrew pose postgresql@15 sans le lier (« keg-only ») : sur macOS,
        psql n'est jamais dans le PATH. psql ne demande jamais de mot de
        passe (-w) : une invite sur le terminal, tuée au bout du délai,
        laisserait l'écho coupé pour toutes les questions suivantes."""
        chemin = os.pathsep.join(
            [os.environ.get("PATH", "")]
            + [
                d
                for d in (
                    "/opt/homebrew/opt/postgresql@15/bin",
                    "/usr/local/opt/postgresql@15/bin",
                )
                if os.path.isdir(d)
            ]
        )
        trouvees = {
            commande: shutil.which(commande, path=chemin)
            for commande in ("git", "make", "cc", "psql", "node", "npm")
        }
        manque = [c for c, trouvee in trouvees.items() if not trouvee]
        if trouvees["psql"]:
            try:
                role = subprocess.run(
                    [trouvees["psql"], "-w", "-X", "-At", "-d", "postgres"]
                    + ["-c", "SELECT 1"],
                    cwd="/",
                    env={**os.environ, "PGCONNECT_TIMEOUT": "5"},
                    stdin=subprocess.DEVNULL,
                    capture_output=True,
                    timeout=10,
                )
                role_ok = role.returncode == 0
            except (OSError, subprocess.TimeoutExpired):
                role_ok = False
            if not role_ok:
                manque.append(t("PostgreSQL role of this account"))
        return manque

    def _choisir_suite(self):
        """Demande comment se déroule la suite de l'installation ; rend True
        pour « sans interaction ». Entrée choisit le sans interaction :
        chaque question suivante (identité git, mise, PyCharm) prend sa
        valeur par défaut, et personne n'a plus à rester devant
        l'installation. L'interactif les pose."""
        choix = {
            "1": f"1: {t('Interactive: the next questions are asked')}",
            "2": f"2: {t('Unattended: each next question takes its default answer (default)')}",
        }
        while True:
            saisie = (
                input(
                    f"💬 {t('Rest of the installation:')}\n\t"
                    + "\n\t".join(choix.values())
                    + f"\n{t('Select [2]: ')}"
                ).strip()
                or "2"
            )
            if saisie in choix:
                return saisie == "2"
            print(f"{t('Error, cannot understand value')} '{saisie}'")

    @staticmethod
    def _ouvrir_ticket_sudo():
        """Demande le mot de passe sudo tant que quelqu'un est là, avant la
        suite sans interaction : l'étape système vérifie un sudo sans mot
        de passe dès son départ (el_sudo_preflight) et garde le ticket
        vivant. Rend False si sudo refuse ou manque ; vrai d'office pour
        root.

        « sudo -n true » passe d'abord, comme el_sudo_preflight : un compte
        sans mot de passe (NOPASSWD), ou un ticket encore valide, n'a rien
        à saisir. « sudo -v » seul ne suffit pas : sudo-rs le fait
        authentifier même sous NOPASSWD."""
        if os.geteuid() == 0:
            return True
        try:
            if subprocess.run(["sudo", "-n", "true"]).returncode == 0:
                return True
            print(t("Unattended: sudo asks for its password now, once."))
            if subprocess.run(["sudo", "-v"]).returncode == 0:
                return True
        except OSError:
            pass  # sudo absent : un refus comme un autre.
        print(f"❌ {t('sudo refused: nothing was installed.')}")
        return False

    def _install_system_step(
        self, systeme=None, non_interactif=False, prefixe="", pg_version=None
    ):
        """Installe la pile de l'OS pour Odoo si l'utilisateur le demande,
        et propose d'ouvrir PyCharm.

        `systeme` (True/False) répond d'avance à la question, posée par
        _demander_systeme sinon. `prefixe`, des affectations de variables
        terminées par une espace, précède la commande. En mode non
        interactif, l'installation système tourne dans ce terminal et
        l'appelant attend sa fin, au lieu d'une fenêtre à part ; PyCharm
        n'est pas proposé. Rend le code de l'installation système, 0 quand
        elle n'a pas lieu.

        `pg_version`, le PostgreSQL majeur minimum des versions choisies,
        atteint install_debian_dependency.sh par la variable PG_VERSION, à
        travers update_env_version.py --install ; None laisse l'installeur
        choisir."""
        if systeme is None:
            systeme = self._demander_systeme()
        if systeme:
            cmd = prefixe + "./script/version/update_env_version.py --install"
            pg_env = (
                {"new_env": {"PG_VERSION": str(pg_version)}}
                if pg_version
                else {}
            )
            if non_interactif:
                code = self.execute.exec_command_live(
                    cmd,
                    source_erplibre=False,
                    single_source_erplibre=True,
                    **pg_env,
                )
                if code:
                    print(f"❌ {t('The system installation failed with code')} {code}.")
                    return code
            else:
                self.execute.exec_command_live(
                    cmd, source_erplibre=True, **pg_env
                )
                print(
                    t("Wait for the system installation to finish before continuing.")
                )
        if non_interactif:
            return 0

        # First detect pycharm, need to be open before installation and close to increase speed
        has_pycharm = False
        has_pycharm_community = False
        result = subprocess.run(
            ["which", "pycharm"],
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
        )
        if result.returncode == 0:
            has_pycharm = True
        else:
            result = subprocess.run(
                ["which", "pycharm-community"],
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                text=True,
            )
            has_pycharm_community = result.returncode == 0
        if (has_pycharm or has_pycharm_community) and not os.path.exists(".idea"):
            pycharm_configuration_input = (
                input(f"💬 {t('Open PyCharm? (y/N): ')}").strip().lower()
            )
            if self._is_yes(pycharm_configuration_input):
                pycharm_bin = "pycharm" if has_pycharm else "pycharm-community"

                cmd = f"cd {os.getcwd()} && {pycharm_bin} ./"
                self.execute.exec_command_live(
                    cmd,
                    source_erplibre=False,
                    single_source_erplibre=False,
                    new_window=True,
                )
                self._wait_pycharm_closed()
        return 0

    def _wait_pycharm_closed(self):
        """Attend que PyCharm, ouvert pour indexer le projet, soit refermé.

        PyCharm s'ouvre dans sa propre fenêtre, sans bloquer. Resté ouvert,
        il analyse le projet pendant que l'installation y ajoute des
        fichiers : il annule et reprend son analyse à chaque fois, et prend
        le processeur dont l'installation a besoin. L'installation part
        donc seulement une fois qu'aucun processus PyCharm ne tourne plus,
        ce que « pgrep » vérifie après chaque Entrée. « c » passe outre :
        un PyCharm sans lien avec ce projet peut tourner à côté.
        """
        while True:
            reponse = (
                input(
                    f"👹 {t('Wait until PyCharm has loaded the project, close it, then press Enter (c to continue anyway): ')}"
                )
                .strip()
                .lower()
            )
            if reponse == "c":
                return
            encore = subprocess.run(
                ["pgrep", "-f", "-i", "pycharm"],
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                text=True,
            )
            if encore.returncode != 0:
                return
            print(f"⚠️  {t('PyCharm is still running: close it before continuing.')}")

    def install_cli(self, argv):
        """« ./todo.sh install [options] » : le menu Installation, ses
        réponses prises dans les options `argv` ou l'environnement (voir
        script/todo/install_non_interactif.py). Rend le code de sortie :
        celui de l'installation, 2 pour une réponse invalide ou manquante,
        1 pour un sudo qui demanderait un mot de passe en mode non
        interactif. Rien n'est lancé tant qu'une réponse manque."""
        reponses, non_interactif, erreurs = install_non_interactif.preparer(
            argv, os.environ
        )
        for ligne in erreurs:
            print(ligne if ligne.startswith("   ") else f"❌ {ligne}")
        if erreurs:
            return 2
        # Pour chaque processus enfant : scripts shell, make, poetry.
        install_non_interactif.exporter(reponses, non_interactif, os.environ)
        if non_interactif:
            if reponses.get("systeme"):
                preflight = subprocess.run(
                    [
                        "bash",
                        "-c",
                        ". ./script/install/lib_non_interactive.sh"
                        " && el_sudo_preflight",
                    ],
                    cwd=os.path.dirname(
                        os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
                    ),
                )
                if preflight.returncode:
                    return 1
        code = self.prompt_install(reponses=reponses, non_interactif=non_interactif)
        return 0 if code is None else code

    def prompt_install(self, reponses=None, non_interactif=False):
        """Le menu Installation.

        `reponses` donne d'avance des réponses, aux clés décrites dans
        script/todo/install_non_interactif.py ; une réponse absente est
        demandée, sauf en mode `non_interactif`, où l'appelant a vérifié
        qu'aucune ne manque. Rend None sur « 0 », sinon le code de
        l'installation, 0 si elle réussit. Lancé depuis le menu
        (`reponses` à None), un échec relance TODO au lieu de rendre son
        code.

        Lancé du menu avec une version d'Odoo installée et présente sur
        disque, il demande d'abord s'il faut la mettre à jour, ce qui mène
        à `prompt_install_update` et rend None, ou installer
        (_choisir_maj_ou_installation). La ligne de commande, qui passe
        `reponses`, ne voit jamais cette question.

        L'ordre : la cible, l'environnement et le type pour une version
        d'Odoo, l'étape système, puis, hors du mode `non_interactif`, la
        suite : sans interaction par défaut, ses valeurs par défaut
        prises, ou interactive (_choisir_suite). La cible « m » n'offre pas ce
        choix : sa dernière étape fait choisir un appareil Android au
        clavier.

        Plusieurs numéros séparés par des espaces installent ces versions
        en lot (_install_lot) : l'environnement, le type et l'étape système
        valent pour tout le lot, et un échec n'arrête pas les versions
        suivantes ni ne relance TODO."""
        depuis_cli = reponses is not None
        reponses = reponses or {}
        key_i = 0
        commands_begin = {
            "q": (
                "q",
                f"q: {t('ERPLibre only, without Odoo, with the required Python')}",
                "./script/install/install_erplibre.sh",
            ),
            "w": (
                "w",
                f"w: {t('All Odoo versions with ERPLibre')}",
                "./script/version/install_odoo_versions.py --all",
            ),
            "m": (
                "m",
                f"m: {t('ERPLibre with the mobile home application')}",
                "./mobile/install_and_run.sh",
            ),
            # Sans commande : « s » demande l'extension GNOME puis le
            # Stream Deck, et passe par l'entrée d'installation choisie.
            "s": (
                "s",
                f"s: {t('ERPLibre Home with the GNOME extension and the Stream Deck')}",
            ),
            "0": (
                "0",
                bleu_poudre(f"0: {t('Quit')}"),
            ),
        }
        commands_end = {}
        versions, installed_versions, odoo_installed_version = get_odoo_version()

        if not depuis_cli:
            presentes = self._versions_installees_presentes(installed_versions)
            if presentes:
                choix = self._choisir_maj_ou_installation(presentes)
                if choix != "installation":
                    if choix == "maj":
                        self.prompt_install_update()
                    return None

        version_par_cle = {}
        entree_par_cle = {}
        for version_info in versions[::-1]:
            key_i += 1
            key_s = str(key_i)
            version_par_cle[key_s] = version_info.get("odoo_version")
            entree_par_cle[key_s] = version_info
            label = f"{key_s}: Odoo {version_info.get('odoo_version')}"

            odoo_version = f"odoo{version_info.get('odoo_version')}"
            if odoo_version in installed_versions:
                label += f" - {t('odoo_version_installed')}"
            if odoo_version == odoo_installed_version:
                label += f" - {t('odoo_version_current')}"
            if version_info.get("default"):
                label += f" - {t('odoo_version_default')}"
            if version_info.get("is_deprecated"):
                label += f" - {t('odoo_version_deprecated')}"
            erplibre_version = version_info.get("erplibre_version")
            commands_begin[key_s] = (
                key_s,
                label,
                f"./script/version/update_env_version.py --erplibre_version {erplibre_version} --install_dev",
            )

        # Add final command
        install_commands = {**commands_begin, **commands_end}

        selection = None
        cible = reponses.get("cible")
        if cible is not None:
            cle = self._cle_de_cible(cible, version_par_cle)
            if cle is None:
                valides = ", ".join(
                    ["q", "w", "m"] + list(version_par_cle.values())
                )
                print(
                    f"❌ {t('Unknown install target:')} '{cible}'"
                    f" ({t('expected')} {valides})"
                )
                return 2
            selection = [cle]
        while selection is None:
            str_input_dyn_odoo_version = (
                f"💬 {t('Choose one or more versions:')}\n\t"
                + "\n\t".join([a[1] for a in install_commands.values()])
                + "\n"
                + t(
                    "Several numbers separated by spaces install those"
                    " versions one after the other, in the order typed."
                )
                + f"\n{t('Select: ')}"
            )
            saisie = input(str_input_dyn_odoo_version).strip().lower()
            selection, erreur = self._lire_selection_installation(
                saisie, install_commands
            )
            if erreur:
                print(erreur)

        if selection == ["0"]:
            return
        if selection == ["s"]:
            self._erplibre_home_choose_install()
            return

        entrees, active_avant = [], None
        if not selection[0].isdigit():
            commandes = [install_commands[selection[0]][2]]
            # « w » installe tout le catalogue : le PostgreSQL le plus exigeant.
            pg_version = (
                self._postgresql_minimum(versions)
                if selection == ["w"]
                else None
            )
        else:
            entrees = [entree_par_cle[cle] for cle in selection]
            odoo_versions = [entree.get("odoo_version") for entree in entrees]
            prefixes = self._choisir_mode_installation_lot(
                odoo_versions,
                saisie={"dev": "1", "prod": "2"}.get(
                    reponses.get("environnement")
                ),
            )
            if prefixes is None:
                return
            avec_extra = self._choisir_modules_extra(
                saisie={"standard": "1", "extra": "2"}.get(
                    reponses.get("type")
                )
            )
            if avec_extra is None:
                return
            commandes = []
            for cle, odoo_version in zip(selection, odoo_versions):
                cmd_intern = (
                    f"{prefixes[odoo_version]} {install_commands[cle][2]}"
                )
                if avec_extra:
                    cmd_intern = cmd_intern + " --with_extra"
                commandes.append(cmd_intern)
            pg_version = self._postgresql_minimum(entrees)
            # Lue avant l'étape système : la version à retrouver à la fin.
            active_avant = self._poetry_drift_version()

        # Ici et pas plus tôt : le choix est entier, plus rien ne revient.
        systeme = reponses.get("systeme")
        if systeme is None:
            systeme = self._demander_systeme()
        # La suite sans interaction, choisie au menu, passe aux commandes
        # par leur préfixe et non par os.environ : TODO, relancé après un
        # échec, refuserait son menu sous EL_NON_INTERACTIVE=1.
        sans_interaction, prefixe = non_interactif, ""
        if not non_interactif and selection != ["m"]:
            sans_interaction = self._choisir_suite()
            if sans_interaction:
                print(
                    t(
                        "Unattended: the default answers are taken. No git identity is written, mise is installed if absent, PyCharm is not offered."
                    )
                )
                if systeme and not self._ouvrir_ticket_sudo():
                    return 1
                # mise par défaut, sauf réponse donnée : --mise ou
                # EL_INSTALL_MISE, qu'une affectation en préfixe écraserait.
                mise = reponses.get("mise")
                if mise is None and os.environ.get("EL_INSTALL_MISE") in (
                    "0",
                    "1",
                ):
                    mise = os.environ["EL_INSTALL_MISE"] == "1"
                prefixe = (
                    "EL_NON_INTERACTIVE=1"
                    f" EL_INSTALL_MISE={'0' if mise is False else '1'} "
                )
        # « q » n'installe qu'ERPLibre et ne lance pas repo init.
        if selection != ["q"]:
            self._proposer_identite_git(
                nom=reponses.get("git_nom"),
                courriel=reponses.get("git_courriel"),
                non_interactif=sans_interaction,
            )
        code = self._install_system_step(
            systeme=systeme,
            non_interactif=sans_interaction,
            prefixe=prefixe,
            pg_version=pg_version,
        )
        if code:
            return code
        commandes = [prefixe + cmd for cmd in commandes]
        if len(commandes) == 1:
            return self._install_lancer_unique(commandes[0], depuis_cli)
        return self._install_lot(entrees, commandes, active_avant)

    @staticmethod
    def _lire_selection_installation(saisie, install_commands):
        """Découpe la saisie du menu Installation sur les espaces.

        Rend (clés, erreur) : les clés de `install_commands` dans l'ordre
        tapé, ou None avec le message à afficher avant de reposer la
        question. Une saisie vide rend (None, None). Une clé seule est
        acceptée telle quelle ; plusieurs ne peuvent être que des numéros de
        version, chacun une seule fois. Les lettres et « 0 » restent des
        choix uniques : mêlés à des numéros, ils sont refusés.
        """
        cles = saisie.split()
        if not cles:
            return None, None
        if len(cles) == 1:
            if cles[0] in install_commands:
                return cles, None
            return None, f"{t('Error, cannot understand value')} '{saisie}'"
        vues = []
        for cle in cles:
            if cle in install_commands and (not cle.isdigit() or cle == "0"):
                return None, (
                    f"{t('Letters and 0 are single choices, to type alone:')}"
                    f" '{saisie}'"
                )
            if not cle.isdigit():
                return None, f"{t('Error, cannot understand value')} '{cle}'"
            if cle not in install_commands:
                return None, f"{t('Unknown version number:')} '{cle}'"
            if cle in vues:
                return None, f"{t('Version number given twice:')} '{cle}'"
            vues.append(cle)
        return vues, None

    @staticmethod
    def _postgresql_minimum(entrees):
        """Le PostgreSQL majeur qu'exigent ensemble des entrées du catalogue,
        ou None (voir install_odoo_versions.postgresql_minimum)."""
        return install_odoo_versions.postgresql_minimum(entrees)

    def _install_lancer_unique(self, cmd_intern, depuis_cli=False):
        """Lance une commande d'installation et rend son code, 0 si elle
        réussit. Lancé depuis le menu (`depuis_cli` faux), un échec relance
        TODO avant de rendre son code."""
        print(f"{t('Will execute:')}\n{cmd_intern}")

        # TODO use external script to detect terminal to use on system
        # TODO check script open_terminal_code_generator.sh
        # cmd_extern = f"gnome-terminal -- bash -c '{cmd_intern};bash'"
        try:
            todo_journal.lancer_au_terminal(
                cmd_intern, shell=True, executable="/bin/bash", check=True
            )
        except subprocess.CalledProcessError as e:
            print(f"{t('The Bash script failed with return code')} {e.returncode}.")
            print(
                t(
                    "Wait for the installation to finish, then open the projects from a terminal:"
                )
            )
            print("make open_terminal")
            if depuis_cli:
                return e.returncode
            self.restart_script(str(e))
            return e.returncode
        return 0

    def _install_lot(self, entrees, commandes, active_avant):
        """Installe plusieurs versions d'Odoo l'une après l'autre, par le même
        chemin que « w » et « make install_odoo_all_version »
        (install_odoo_versions.installer_lot). `active_avant` est la version
        à retrouver, lue avant l'étape système. Rend 0 si toutes ont
        réussi, 1 sinon."""
        return install_odoo_versions.installer_lot(
            entrees,
            commandes,
            lancer=lambda cmd: todo_journal.lancer_au_terminal(
                cmd, shell=True, executable="/bin/bash"
            ).returncode,
            active=self._poetry_drift_version,
            marquer=self._python_versions_marquer_courante,
            t=t,
            active_avant=active_avant,
            installees=lambda: get_odoo_version()[1],
        )

    def _choisir_modules_extra(self, saisie=None):
        """Installation standard ou avec les modules extra (CybroOdoo).

        `saisie` (« 1 » ou « 2 ») répond d'avance à la question ; sinon,
        Entrée choisit l'installation standard. Rend True pour les modules
        extra, False sans eux, None pour revenir.
        """
        extra_choices = {
            "1": (
                "1",
                f"1: {t('Standard install (without extra modules)')}"
                f" {t('(default)')}",
            ),
            "2": (
                "2",
                f"2: {t('Install with extra modules (CybroOdoo - large, slow)')}",
            ),
            "0": ("0", bleu_poudre(f"0: {t('Back')}")),
        }
        extra_input = saisie or ""
        while extra_input not in extra_choices:
            if extra_input:
                print(f"{t('Error, cannot understand value')} '{extra_input}'")
            str_extra = (
                f"💬 {t('Install type:')}\n\t"
                + "\n\t".join([a[1] for a in extra_choices.values()])
                + f"\n{t('Select [1]: ')}"
            )
            # Entrée : l'installation standard.
            extra_input = input(str_extra).strip() or "1"
        if extra_input == "0":
            return None
        return extra_input == "2"

    @staticmethod
    def _versions_installees_presentes(installed_versions):
        """Les versions de `installed_versions` (« odoo18.0 ») dont les
        sources sont encore sur disque. La liste installée n'est qu'un
        fichier : une version retirée à la main y reste, et la proposer à
        la mise à jour ne mènerait à rien. Le lanceur cherché suit
        `odoo_tree_layout` : openerp-server jusqu'à 9.0, odoo-bin
        ensuite."""
        return [
            version
            for version in installed_versions
            if os.path.isfile(
                odoo_tree_layout(os.path.join(version, "odoo"))[0]
            )
        ]

    def _choisir_maj_ou_installation(self, presentes):
        """Demande, quand une version d'Odoo est déjà installée, s'il faut
        la mettre à jour ou installer. Entrée choisit la mise à jour. Rend
        « maj », « installation » ou None pour quitter."""
        noms = ", ".join(f"Odoo {v[len('odoo') :]}" for v in presentes)
        choix = {
            "1": (
                "maj",
                f"1: {t('Update - Python, venvs, repositories (default)')}",
            ),
            "2": (
                "installation",
                f"2: {t('Installation - another version, ERPLibre alone, mobile')}",
            ),
            "0": (None, bleu_poudre(f"0: {t('Quit')}")),
        }
        while True:
            saisie = (
                input(
                    f"💬 {t('Already installed: %s. What to do?') % noms}\n\t"
                    + "\n\t".join(libelle for _, libelle in choix.values())
                    + f"\n{t('Select [1]: ')}"
                ).strip()
                or "1"
            )
            if saisie in choix:
                return choix[saisie][0]
            print(f"{t('Error, cannot understand value')} '{saisie}'")

    @staticmethod
    def _cle_de_cible(cible, version_par_cle):
        """La touche du menu Installation pour `cible` : « q », « w » ou
        « m » tels quels, une version d'Odoo (« 18.0 ») par son numéro
        affiché. None pour une cible inconnue. La version et non le
        numéro : celui-ci se décale à chaque version ajoutée."""
        if cible in ("q", "w", "m"):
            return cible
        for cle, version in version_par_cle.items():
            if version == cible:
                return cle
        return None

    def _proposer_identite_git(self, nom=None, courriel=None, non_interactif=False):
        """Propose de saisir l'identité git que repo init demanderait.

        `nom` et `courriel`, donnés ensemble, sont écrits sans rien
        demander, même sur une identité existante : ils ont été fournis
        pour cela. Sinon, ne demande rien quand repo_identity_ready, de
        script/manifest/repo_init.sh, la trouve déjà : c'est le même test
        que celui de repo. En mode non interactif, n'en demande pas
        davantage. Sinon, sur un oui, demande le nom et le courriel, les
        fait confirmer, et les écrit par repo_identity_set. Un « non » à
        la confirmation reprend la saisie, les valeurs précédentes
        proposées par défaut. Sur un non à la première question, rien
        n'est écrit : repo_init lance alors repo init sans terminal sur
        l'entrée, et il ne demande pas d'identité.
        """
        if nom and courriel:
            self._ecrire_identite_git(nom, courriel)
            return
        if self._fragment_repo_init("repo_identity_ready").returncode == 0:
            return
        if non_interactif:
            print(
                t(
                    "No git identity: repo init runs without asking for one (EL_GIT_NAME and EL_GIT_EMAIL set it)."
                )
            )
            return
        print(
            f"⚠  {t('No git identity (user.name, user.email): repo init would ask for it.')}"
        )
        if not self._is_yes_default_yes(input(f"💬 {t('Configure it now? (Y/n): ')}")):
            print(t("Skipped: the installation will not ask for it."))
            return
        nom = courriel = ""
        while True:
            nom = self._saisir_defaut(t("Your name"), nom)
            courriel = self._saisir_defaut(t("Your email"), courriel)
            while not re.fullmatch(r"[^@\s]+@[^@\s]+", courriel):
                print(f"{t('Invalid email:')} '{courriel}'")
                courriel = self._saisir_defaut(t("Your email"), "")
            print(f"{t('Your identity is:')} {nom} <{courriel}>")
            if self._is_yes(input(f"💬 {t('Is this correct? (y/N): ')}")):
                break
        self._ecrire_identite_git(nom, courriel)

    def _ecrire_identite_git(self, nom, courriel):
        """Écrit l'identité par repo_identity_set et dit si c'est fait."""
        fait = self._fragment_repo_init("repo_identity_set", nom, courriel)
        if fait.returncode == 0:
            print(f"✅ {t('Git identity saved.')}")
        else:
            print(f"❌ {t('Git identity not saved:')} {fait.stderr.strip()}")

    @staticmethod
    def _saisir_defaut(libelle, defaut):
        """Rend la saisie non vide pour `libelle` ; Entrée seule rend
        `defaut` s'il n'est pas vide, sinon redemande."""
        while True:
            invite = f"{libelle} [{defaut}] : " if defaut else f"{libelle} : "
            valeur = input(invite).strip()
            if valeur or defaut:
                return valeur or defaut

    @staticmethod
    def _fragment_repo_init(fonction, *args):
        """Lance `fonction` de script/manifest/repo_init.sh avec `args`,
        passés en paramètres positionnels et jamais interpolés dans le
        code bash. Le fragment lit .repo/ relativement au dossier courant :
        il tourne à la racine d'ERPLibre. Rend le CompletedProcess."""
        return subprocess.run(
            [
                "bash",
                "-c",
                '. ./script/manifest/repo_init.sh && "$@"',
                "repo_init",
                fonction,
                *args,
            ],
            cwd=os.path.dirname(
                os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
            ),
            capture_output=True,
            text=True,
        )

    def _choisir_mode_installation(self, odoo_version, saisie=None):
        """Développement ou production pour `odoo_version` (« 18.0 »).

        `saisie` (« 1 » ou « 2 ») répond d'avance à la question ; sinon,
        Entrée choisit la production.

        Rend le préfixe de la commande d'installation, « EL_FREEZE=0 » ou
        « EL_FREEZE=1 », ou None pour revenir. Le développement suit les
        branches, la « revision » des manifestes. La production pose chaque
        dépôt sur son « freeze-revision » ; quand aucun manifeste de cette
        version n'en porte, elle se rabat sur le développement et le dit.
        EL_FREEZE atteint le script de manifeste par l'environnement, à
        travers update_env_version.py et install_locally_dev.sh. Il est posé
        dans les deux cas : une valeur exportée par le shell ne décide pas à
        la place du choix.
        """
        prefixes = self._choisir_mode_installation_lot([odoo_version], saisie)
        if prefixes is None:
            return None
        return prefixes[odoo_version]

    def _choisir_mode_installation_lot(self, odoo_versions, saisie=None):
        """Le choix de _choisir_mode_installation, posé une seule fois pour
        toutes les `odoo_versions`.

        Rend {version: préfixe}, ou None pour revenir. La production se
        décide version par version : celle dont aucun manifeste ne porte de
        gel se rabat sur le développement, et le message la nomme dès que
        le lot en compte plusieurs.
        """
        geles, details = {}, {}
        for odoo_version in odoo_versions:
            etat = gel_des_sources(odoo_version=odoo_version)
            geles[odoo_version] = etat[0] if etat else 0
            if geles[odoo_version]:
                details[odoo_version] = (
                    f"{geles[odoo_version]}/{etat[1]} {t('projects frozen')}"
                )
            else:
                details[odoo_version] = t(
                    "no freeze, falls back to development"
                )
        seule = len(odoo_versions) == 1
        if seule:
            detail = details[odoo_versions[0]]
        else:
            detail = "; ".join(
                f"Odoo {odoo_version}: {details[odoo_version]}"
                for odoo_version in odoo_versions
            )
        choix = {
            "1": f"1: {t('Development: follows the branches (revision)')}",
            "2": (
                f"2: {t('Production: frozen commits (freeze-revision)')}"
                f" — {detail} {t('(default)')}"
            ),
            "0": bleu_poudre(f"0: {t('Back')}"),
        }
        saisie = saisie or ""
        while saisie not in choix:
            if saisie:
                print(f"{t('Error, cannot understand value')} '{saisie}'")
            saisie = (
                input(
                    f"💬 {t('Environment:')}\n\t"
                    + "\n\t".join(choix.values())
                    + f"\n{t('Select [2]: ')}"
                ).strip()
                or "2"
            )
        if saisie == "0":
            return None
        prefixes = {}
        for odoo_version in odoo_versions:
            nom = "" if seule else f"Odoo {odoo_version}: "
            if saisie == "2" and geles[odoo_version]:
                print(
                    f"🧊 {nom}{t('Production: each repository on its frozen commit.')}"
                )
                prefixes[odoo_version] = "EL_FREEZE=1"
                continue
            if saisie == "2":
                print(
                    f"⚠  {nom}{t('No frozen commit for this Odoo version: installing the development, on the branches.')}"
                )
            prefixes[odoo_version] = "EL_FREEZE=0"
        return prefixes

    def execute_from_configuration(
        self, instance, exec_run_db=False, ignore_makefile=False
    ):
        # exec_run_db need argument database
        kdbx_key = instance.get("kdbx_key")
        odoo_user = instance.get("user")
        odoo_password = instance.get("password")

        # Le mot de passe voyage par l'environnement, jamais par argv : la
        # ligne de commande est lisible par tout utilisateur de la machine.
        web_login_env = {}
        if kdbx_key:
            (
                extra_cmd_web_login,
                web_login_env,
            ) = self.kdbx_manager.get_extra_command_user(kdbx_key)
        elif odoo_user and odoo_password:
            web_login_env = {"EL_WEB_LOGIN_PWD_0": odoo_password}
            extra_cmd_web_login = (
                f" --default_email_auth {odoo_user}"
                " --default_password_auth_env EL_WEB_LOGIN_PWD_0"
            )
        else:
            extra_cmd_web_login = ""

        makefile_cmd = instance.get("makefile_cmd")
        if makefile_cmd and not ignore_makefile:
            status = self.execute.exec_command_live(
                f"make {makefile_cmd}",
                source_erplibre=False,
                single_source_erplibre=True,
            )
            if status:
                _logger.error(f"Status {status} - exit execute_from_configuration")
                return

        if exec_run_db:
            db_name = instance.get("database")
            self.prompt_execute_selenium_and_run_db(
                db_name,
                extra_cmd_web_login=extra_cmd_web_login,
                web_login_env=web_login_env,
            )

        bash_command = instance.get("bash_command")
        if bash_command:
            print(f"{t('Will execute:')} {bash_command}")
            self.execute.exec_command_live(bash_command, source_erplibre=False)

        # Clé de CONFIGURATION, pas une chaîne d'interface : le passage aux
        # clés i18n en texte anglais (4fc15c3) a renommé celle-ci en
        # « Command: », le libellé affiché. Plus aucune entrée de todo.json
        # ne correspondait, et « Open ERPLibre with TODO 🤖 » ne faisait
        # plus rien — sans erreur, puisque le `if` était simplement faux.
        command = instance.get("command")
        if command:
            self.prompt_execute_selenium(
                command=command,
                extra_cmd_web_login=extra_cmd_web_login,
                web_login_env=web_login_env,
            )

        callback = instance.get("callback")
        if callback:
            callback(instance)

    # Étiquettes du fil d'Ariane par méthode de menu. Le fil est dérivé de la
    # pile d'appels (aucune méthode de menu à modifier). Labels courts et
    # stables, pensés pour être copiés afin de situer précisément un menu.
    _MENU_LABELS = {
        "run": "TODO",
        "prompt_healthcheck": "Healthcheck",
        "prompt_execute": "Execute",
        "prompt_assistant": "Assistant",
        "prompt_assistant_ia": "IA",
        "_agents_hooks": "Hooks",
        "_agents_disque": "Disk",
        "_agents_mcp": "MCP",
        "prompt_assistant_llm": "LLM",
        "_apertus_menu": "Apertus",
        "_panorama": "Panorama",
        "_apertus_cible": "Target",
        "_apertus_moteur": "Engine",
        "_apertus_modele": "Model",
        "_apertus_choisir": "Model",
        "_ia_installation": "Installation",
        "_aider_menu": "Aider",
        "_harnais_autres": "Other harnesses",
        "_apertus_reprise": "Resume",
        "_llm_reprendre": "Conversations",
        "_llm_dossier": "Folder",
        "_llm_specialistes": "Specialists",
        "_llm_courses": "Background",
        "_llm_specialiste_agir": "Agent",
        "_llm_servers": "Servers",
        "_llm_search": "Search",
        "_llm_search_remote": "Over SSH",
        "_llm_models": "Models",
        "_llm_copier_config": "Copy configuration",
        "_llm_transfert_choix": "Transfer",
        "prompt_install": "Install",
        "prompt_install_update": "Update",
        "prompt_execute_function": "Automation",
        "prompt_execute_code": "Code",
        "prompt_execute_config": "Config",
        "prompt_execute_database": "Database",
        "prompt_execute_analyse": "Analyse",
        "prompt_execute_transform": "Transform data",
        "prompt_execute_doc": "Doc",
        "prompt_execute_git": "Git repository",
        "prompt_execute_coverage": "Coverage",
        "prompt_execute_shell": "Shell",
        "prompt_execute_git_repo": "Repo",
        "prompt_execute_git_manifest": "Manifest",
        "prompt_execute_git_forks": "Forks",
        "prompt_execute_git_branches": "Branches",
        "prompt_execute_git_worktrees": "Worktrees",
        "prompt_execute_git_checkouts": "Working checkouts",
        "prompt_execute_git_pull_requests": "Pull requests",
        "prompt_execute_git_settings": "Settings",
        "prompt_execute_git_tools": "Tools",
        "prompt_execute_git_server": "Server",
        "prompt_execute_git_local_server": "Git local server",
        "_prompt_git_server_actions": "Actions",
        "_prompt_claude_configs": "Claude configs",
        "_claude_reglages_depot": "Repository settings",
        "_healthcheck_une_verification": "One check",
        "prompt_execute_claude_plugins": "Plugins",
        "prompt_claude_sessions": "Claude Code",
        "prompt_execute_skills_odoo": "Odoo skills",
        "prompt_opencode_seances": "Open Code",
        "_opencode_cout": "Cost",
        "_claude_gerer": "Manage",
        "prompt_execute_process": "Process",
        "prompt_execute_uninstall": "Uninstall",
        "prompt_execute_image_db": "Image Odoo",
        "prompt_execute_module_analysis": "Analyse module",
        "prompt_execute_instance": "Run",
        "prompt_execute_rtk": "RTK",
        "prompt_execute_update": "Update",
        "_migration_reports": "Migration reports",
        "prompt_execute_deploy": "Deploy",
        "prompt_execute_deploy_ssh": "SSH",
        "_deploy_erplibre": "Install ERPLibre",
        "_deploy_cible": "Target",
        "_deploy_cible_alias": "SSH",
        "_deploy_methode": "Method",
        "prompt_execute_qemu_cache": "QEMU cache",
        "prompt_execute_call_infra": "Call infrastructure",
        "prompt_execute_ntfy_mobile": "ntfy mobile",
        "_cache_service": "Service",
        "_cache_tests": "Tests",
        "_cache_age": "Age and cleanup",
        "_cache_exceptions": "Exceptions",
        "_cache_journaux": "Logs",
        "_cache_miroir_git": "Git mirrors",
        "_cache_nettoyage_auto": "Automatic cleanup",
        "prompt_execute_qemu": "QEMU/KVM",
        "_qemu_usb_menu": "USB",
        "prompt_execute_proxmox": "Proxmox VE",
        "prompt_execute_vpn": "VPN",
        "prompt_execute_network": "Network",
        "prompt_execute_security": "Security",
        "prompt_execute_seal": "PAdES seal",
        "prompt_execute_python": "Python",
        "prompt_execute_container": "Docker / Podman",
        "prompt_execute_system": "System",
        "_system_conteneurs": "Containers",
        "_system_swap": "Swap memory",
        "_system_fd": "File descriptors",
        "_system_io": "Input/output",
        "_system_journal": "Logs",
        "_system_crash": "Crashes",
        "_system_watch": "Background watch",
        "_container_service": "Service",
        "_container_compose": "Compose",
        "_container_erplibre": "ERPLibre container",
        "prompt_execute_mobile": "Mobile",
        "prompt_execute_streamdeck": "ERPLibre Home",
        "prompt_execute_streamdeck_games": "Games",
        "prompt_execute_test": "Test",
        "prompt_execute_longtest": "Long test",
        "prompt_execute_studio": "ERPLibre studio",
        "prompt_configuration": "Configuration",
    }

    def _menu_header(self):
        """En-tête de menu : fil d'Ariane (dérivé de la pile d'appels) suivi de
        la ligne « Commande : ». Le fil situe le menu courant et se copie pour
        décrire sans ambiguïté où l'on se trouve."""
        crumbs = []
        # Les cadres remontés à la main, et non `inspect.stack()` : celui-ci
        # relit la source de chaque niveau et parcourt tous les modules
        # chargés pour la trouver, à chaque menu affiché — et réveille au
        # passage les anciens noms de modules d'urwid, qui avertissent.
        cadres = []
        cadre = inspect.currentframe()
        while cadre is not None:
            cadres.append(cadre)
            cadre = cadre.f_back
        for cadre in reversed(cadres):
            if cadre.f_locals.get("self") is not self:
                continue
            label = self._MENU_LABELS.get(cadre.f_code.co_name)
            if label and (not crumbs or crumbs[-1] != label):
                crumbs.append(label)
        header = ""
        if crumbs:
            header = "📍 " + " › ".join(crumbs) + "\n"
            # Télémétrie de navigation (best-effort, ne casse jamais le menu).
            try:
                from script.todo import todo_telemetry

                todo_telemetry.record(" › ".join(crumbs))
            except Exception:
                pass
        return header + t("Command:")

    def _todo_telemetry_tui(self):
        """Ouvre le TUI de télémétrie (arbre/Kanban). Une commande choisie est
        exécutée au retour (hors du TUI) ; on propose ensuite de REVENIR (l'état
        et la position du curseur sont restaurés) ou de quitter."""
        from script.todo import textual_setup
        from script.todo.todo_telemetry import run_tui

        if not textual_setup.ensure():
            return
        state = None
        while True:
            try:
                result = run_tui(state=state)
            except ImportError:
                return
            if not result:
                return
            action, state = result
            if not action:
                return  # quitté sans choisir de commande
            method, kwargs = action
            # Fil d'Ariane : la commande étant lancée DEPUIS la télémétrie (et
            # non via la navigation), aucun menu n'a affiché le chemin. On le
            # montre ici (dernier segment traduit + icône) et on l'enregistre.
            path = state.get("path") if isinstance(state, dict) else None
            if path:
                segs = path.split(" › ")
                segs[-1] = t(segs[-1])
                print(f"\n📍 {' › '.join(segs)}")
                try:
                    from script.todo import todo_telemetry

                    todo_telemetry.record(path)
                except Exception:
                    pass
            fn = getattr(self, method, None)
            if not callable(fn):
                print(f"{t('Command not found !')} ({method})")
            else:
                try:
                    fn(**(kwargs or {}))
                except Exception as exc:
                    print(f"{t('Command failed: ')}{exc}")
            # Revenir (curseur restauré) ou quitter ?
            ans = input(f"\n{t('Back to telemetry (r) or quit (Enter)? ')}")
            if ans.strip().lower() not in ("r", "revenir", "o", "oui", "y"):
                return

    # Préférences éditables depuis le menu Configuration : clé, libellé, et
    # valeurs proposées (valeur stockée -> libellé affiché). Une seule table :
    # l'écran, la lecture et l'écriture en découlent.
    _PREF_CHOICES = {
        "qemu_deploy_ui": (
            "QEMU deployment interface",
            (
                ("ask", "Ask every time"),
                ("tui", "TUI form"),
                ("cli", "Classic questions (line by line)"),
            ),
        ),
        "qemu_deploy_progress": (
            "Display while deploying",
            (
                ("cli", "CLI output (easy to copy)"),
                ("tui", "TUI, collapsible blocks per VM"),
            ),
        ),
        "chat_ui": (
            "Chat interface",
            (
                ("ask", "Ask every time"),
                ("tui", "TUI form"),
                ("cli", "Classic questions (line by line)"),
            ),
        ),
        "apertus_progress": (
            "Display while installing Apertus",
            (
                ("ask", "Ask every time"),
                ("tui", "TUI form"),
                ("cli", "Classic questions (line by line)"),
            ),
        ),
        "migration_ui": (
            "Odoo migration interface",
            (
                ("ask", "Ask every time"),
                ("tui", "TUI form"),
                ("cli", "Classic questions (line by line)"),
            ),
        ),
        "migration_postgresql": (
            "PostgreSQL of the migration",
            (
                ("system", "The system server"),
                ("16", "PostgreSQL 16 cluster of the migration"),
            ),
        ),
        "migration_batch_first_here": (
            "Migration batch: first database in this checkout",
            (
                (False, "No, a working checkout for each database"),
                (True, "Yes, the others in working checkouts"),
            ),
        ),
        "migration_multiplexer": (
            "Terminal multiplexer of the migration",
            (
                ("byobu", "byobu (tmux with a status bar)"),
                ("tmux", "tmux"),
            ),
        ),
        "worktree_location": (
            "Location of the working checkouts",
            (
                ("common", "Under a common folder"),
                ("beside", "Beside the checkout, <checkout>_<name>"),
            ),
        ),
        "worktree_reference": (
            "Git objects of the working checkouts",
            (
                ("main", "Borrowed from the main checkout"),
                ("mirror", "Borrowed from the dedicated mirror"),
            ),
        ),
    }

    def _worktree_location_label(self):
        """« Sous un dossier commun (~/erplibre_worktree) » ou « À côté… »."""
        label = self._pref_label("worktree_location")
        if todo_prefs.get("worktree_location") == "common":
            label += f" ({todo_prefs.get('worktree_root')})"
        return label

    def _worktree_location_edit(self):
        """Le mode d'emplacement, puis, en dossier commun, son chemin."""
        self._pref_edit("worktree_location")
        if todo_prefs.get("worktree_location") != "common":
            return
        titre = t("Common folder of the working checkouts")
        actuel = todo_prefs.get("worktree_root")
        chemin = input(f"{titre} ({actuel}, {t('blank = keep')}) : ")
        if chemin.strip():
            todo_prefs.set("worktree_root", chemin.strip())
            print(f"  ✅ {titre} : {chemin.strip()}")

    def _pref_label(self, key):
        """Libellé traduit de la valeur courante d'une préférence."""
        value = todo_prefs.get(key)
        for stored, label in self._PREF_CHOICES[key][1]:
            if stored == value:
                return t(label)
        return str(value)

    def _pref_edit(self, key):
        """Fait choisir une valeur parmi celles proposées pour `key`."""
        title, options = self._PREF_CHOICES[key]
        current = todo_prefs.get(key)
        print(f"\n{t(title)} :")
        for i, (stored, label) in enumerate(options, 1):
            star = " *" if stored == current else ""
            print(f"  [{i}] {t(label)}{star}")
        sel = input(f"{t('Choice (number, blank = keep):')} ").strip()
        try:
            idx = int(sel) - 1
        except ValueError:
            return
        if 0 <= idx < len(options):
            todo_prefs.set(key, options[idx][0])
            print(f"  ✅ {t(title)} : {self._pref_label(key)}")

    def prompt_healthcheck(self):
        """Vérifications à sec du checkout et de son environnement.

        Les deux portées partent de la plus étroite — fichiers non commités,
        ERPLibre seul — et chaque entrée de portée passe à la suivante. Elles
        valent pour la durée du menu.

        « Une seule vérification » ouvre la liste des vérifications ; celle
        qu'on choisit tourne seule, puis le menu revient. « Ouvrir terminaux
        sur (…) », une entrée par vérification de
        `healthcheck.VERIFICATIONS_TERMINAUX`, la passe sans afficher son
        rapport et ouvre un onglet du terminal sur chaque dépôt qu'elle
        trouve en avance ; une telle entrée n'apparaît qu'une fois sa
        vérification passée dans ce menu, puis y reste, qu'il y ait des
        dépôts en avance ou non. Les numéros des entrées qui suivent se
        décalent d'autant. Les résolutions
        qu'une vérification propose deviennent des entrées de la section
        « Résolution », juste après. Chaque vérification garde les siennes
        jusqu'à sa prochaine passe ; une résolution lancée repasse sa
        vérification.

        À l'ouverture, les vérifications immédiates du bilan
        (`healthcheck.VERIFICATIONS_IMMEDIATES`) passent sans rien afficher :
        un écart qu'elles trouvent, comme les hooks git que le bilan
        d'ouverture du TODO dit manquants, est offert en résolution sans
        lancer de passe.
        """
        portee_fichiers = 0
        portee_depots = 0
        # {titre de vérification: [Resolution actionnables]}
        resolutions = {}
        # Les titres des vérifications passées dans ce menu.
        analysees = set()

        def contexte(fichiers, depots):
            return healthcheck.Contexte(
                self._claude_context_root(),
                fichiers=fichiers,
                depots=depots,
                etat_commande_claude=self._claude_command_state,
                commandes_claude=self._CLAUDE_COMMAND_TEMPLATES,
            )

        def retenir(resultats):
            for resultat in resultats or []:
                analysees.add(resultat.titre)
                resolutions[resultat.titre] = [
                    r
                    for r in resultat.resolutions
                    if r.actionnable and not r.permanente
                ]

        retenir(
            healthcheck.verifier_en_silence(
                contexte(
                    healthcheck.PORTEES_FICHIERS[portee_fichiers],
                    healthcheck.PORTEES_DEPOTS[portee_depots],
                )
            )
        )
        while True:
            ctx = contexte(
                healthcheck.PORTEES_FICHIERS[portee_fichiers],
                healthcheck.PORTEES_DEPOTS[portee_depots],
            )
            # Une entrée « Ouvrir terminaux sur (…) » par vérification
            # déjà passée.
            terminaux = [
                v
                for v in healthcheck.VERIFICATIONS_TERMINAUX
                if healthcheck.titre(v) in analysees
            ]
            choices = [
                {"prompt_description": t("Run every check")},
                {"prompt_description": f"🔎 {t('One check')}"},
                *[
                    {"prompt_description": healthcheck.libelle_terminaux(v)}
                    for v in terminaux
                ],
                {"section": t("Scope")},
                {
                    "prompt_description": (
                        f"{t('Files:')} "
                        f"{t(healthcheck.LIBELLES_FICHIERS[ctx.portee_fichiers])}"
                    )
                },
                {
                    "prompt_description": (
                        f"{t('Repositories:')} "
                        f"{t(healthcheck.LIBELLES_DEPOTS[ctx.portee_depots])}"
                    )
                },
            ]
            seules = list(healthcheck.VERIFICATIONS)
            premiere_portee = 3 + len(terminaux)
            premiere_resolution = premiere_portee + 2
            # Dans l'ordre des vérifications qui les ont proposées.
            offertes = [
                (verification, r)
                for _section, verification in seules
                for r in resolutions.get(healthcheck.titre(verification), [])
            ]
            if offertes:
                choices.append({"section": t("Resolution")})
                for _verification, resolution in offertes:
                    choices.append({"prompt_description": resolution.libelle})
            status = click.prompt(self.fill_help_info(choices))
            print()
            try:
                numero = int(status)
            except ValueError:
                numero = -1
            if numero == 0:
                return
            elif numero == 1:
                retenir(healthcheck.lancer(ctx))
            elif numero == 2:
                choisie = self._healthcheck_une_verification(seules)
                if choisie:
                    retenir(healthcheck.lancer(ctx, [choisie]))
            elif 3 <= numero < premiere_portee:
                retenir([healthcheck.ouvrir_terminaux(ctx, terminaux[numero - 3])])
            elif numero == premiere_portee:
                portee_fichiers = (portee_fichiers + 1) % len(
                    healthcheck.PORTEES_FICHIERS
                )
            elif numero == premiere_portee + 1:
                portee_depots = (portee_depots + 1) % len(healthcheck.PORTEES_DEPOTS)
            elif premiere_resolution <= numero < premiere_resolution + len(offertes):
                verification, resolution = offertes[numero - premiere_resolution]
                healthcheck.executer_resolution(
                    ctx,
                    resolution,
                    mettre_a_jour_venv=self.mettre_a_jour_venv,
                    deployer_commande_claude=self.deployer_commande_claude,
                    rebatir_cache_qemu=self._deploy_qemu_cache,
                    regenerer_surveillance=self._system_watch_installer,
                )
                print()
                # La vérification repasse : ses résolutions suivent l'état.
                section = next(s for s, v in seules if v is verification)
                retenir(
                    healthcheck.lancer(
                        contexte(ctx.portee_fichiers, ctx.portee_depots),
                        [(section, verification)],
                    )
                )
            else:
                print(t("Command not found !"))

    def _healthcheck_une_verification(self, verifications):
        """Le sous-menu des vérifications du bilan. Rend le couple (section,
        vérification) choisi, ou None pour revenir sans rien lancer."""
        print(f"🔎 {t('One check')}")
        choices = [
            {"prompt_description": healthcheck.titre(verification)}
            for _section, verification in verifications
        ]
        while True:
            status = click.prompt(self.fill_help_info(choices))
            print()
            try:
                numero = int(status)
            except ValueError:
                numero = -1
            if numero == 0:
                return None
            if 1 <= numero <= len(verifications):
                return verifications[numero - 1]
            print(t("Command not found !"))

    def prompt_configuration(self):
        """Réglages persistants de l'utilisateur (~/.erplibre/todo_prefs.json).
        La langue vit à part, dans env_var.sh, et garde son propre mécanisme.
        """
        while True:
            lang = "français" if get_lang() == "fr" else "English"
            choices = [
                {"section": t("Interface")},
                {"prompt_description": f"{t('Language / Langue')}  ({lang})"},
                {
                    "prompt_description": (
                        f"{t('QEMU deployment interface')}  "
                        f"({self._pref_label('qemu_deploy_ui')})"
                    )
                },
                {
                    "prompt_description": (
                        f"{t('Display while deploying')}  "
                        f"({self._pref_label('qemu_deploy_progress')})"
                    )
                },
                {
                    "prompt_description": (
                        f"{t('Odoo migration interface')}  "
                        f"({self._pref_label('migration_ui')})"
                    )
                },
                {
                    "prompt_description": (
                        f"{t('PostgreSQL of the migration')}  "
                        f"({self._pref_label('migration_postgresql')})"
                    )
                },
                {
                    "prompt_description": (
                        f"{t('Migration batch: first database in this checkout')}"
                        f"  ({self._pref_label('migration_batch_first_here')})"
                    )
                },
                {
                    "prompt_description": (
                        f"{t('Terminal multiplexer of the migration')}  "
                        f"({self._pref_label('migration_multiplexer')})"
                    )
                },
                {
                    "prompt_description": (
                        f"{t('Display while installing Apertus')}  "
                        f"({self._pref_label('apertus_progress')})"
                    )
                },
                {
                    "prompt_description": (
                        f"{t('Chat interface')}  ({self._pref_label('chat_ui')})"
                    )
                },
                {"section": t("Working checkouts")},
                {
                    "prompt_description": (
                        f"{t('Location of the working checkouts')}  "
                        f"({self._worktree_location_label()})"
                    )
                },
                {
                    "prompt_description": (
                        f"{t('Git objects of the working checkouts')}  "
                        f"({self._pref_label('worktree_reference')})"
                    )
                },
                {"section": t("Other")},
                {"prompt_description": t("Fork - Open TODO in a new tab")},
                {"section": t("Maintenance")},
                {"prompt_description": t("Reset all preferences")},
            ]
            status = click.prompt(self.fill_help_info(choices))
            print()
            if status == "0":
                return
            elif status == "1":
                self._change_language()
            elif status == "2":
                self._pref_edit("qemu_deploy_ui")
            elif status == "3":
                self._pref_edit("qemu_deploy_progress")
            elif status == "4":
                self._pref_edit("migration_ui")
            elif status == "5":
                self._pref_edit("migration_postgresql")
            elif status == "6":
                self._pref_edit("migration_batch_first_here")
            elif status == "7":
                self._pref_edit("migration_multiplexer")
            elif status == "8":
                self._pref_edit("apertus_progress")
            elif status == "9":
                self._pref_edit("chat_ui")
            elif status == "10":
                self._worktree_location_edit()
            elif status == "11":
                self._pref_edit("worktree_reference")
            elif status == "12":
                self.execute.exec_command_live(
                    "make todo", source_erplibre=True
                )
            elif status == "13":
                n = todo_prefs.reset()
                print(f"✅ {t('Preferences reset')} ({n})")
            else:
                print(t("Command not found !"))

    def fill_help_info(self, choices):
        # Une entrée {"section": "..."} affiche un titre de section SANS
        # consommer de numéro : la numérotation reste continue sur les vraies
        # commandes (compatible avec les elif codés en dur des menus).
        help_info = self._menu_header() + "\n"
        help_end = f"{retour(t('Back'))}\n"
        n = 0
        for instance in choices:
            section = instance.get("section")
            if section:
                help_info += f"\n── {section} ──\n"
                continue
            n += 1
            desc_key = instance.get("prompt_description_key")
            if desc_key:
                desc = t(desc_key)
            else:
                desc = instance["prompt_description"]
            help_info += f"[{n}] " + desc + "\n"
        help_info += help_end
        return help_info

    def prompt_execute_instance(self):
        """Le menu Run : « Choose your database », les instances de la
        configuration, puis le mobile quand il est installé.

        Une instance de la configuration demande si l'on veut une nouvelle
        instance (sa cible make) et ouvre sa base ; les deux autres entrées
        ne font que leur callback. Le numéro affiché saute les titres de
        section (fill_help_info) : il désigne la n-ième ENTRÉE, et c'est
        l'identité de l'entrée, pas sa position, qui dit d'où elle vient.
        """
        # TODO proposer le déploiement à distance
        # TODO proposer l'exécution de docker
        # TODO proposer la création de docker
        configurees = list(self.config_file.get_config("instance") or [])
        choices = [
            {
                "prompt_description": t("Choose your database"),
                "callback": self.callback_execute_custom_database,
            }
        ] + configurees
        if os.path.exists(MOBILE_HOME_PATH):
            choices.append(
                {
                    "prompt_description": t("Mobile - Compile and run software"),
                    "callback": self.callback_make_mobile_home,
                }
            )
        help_info = self.fill_help_info(choices)
        entrees = [c for c in choices if not c.get("section")]

        while True:
            status = click.prompt(help_info)
            print()
            if status == "0":
                return False
            try:
                int_cmd = int(status)
            except ValueError:
                int_cmd = 0
            if not 1 <= int_cmd <= len(entrees):
                print(t("Command not found !"))
                continue
            instance = entrees[int_cmd - 1]
            if any(instance is c for c in configurees):
                status = click.confirm(t("Do you want a new instance?"))
                self.execute_from_configuration(
                    instance,
                    exec_run_db=True,
                    ignore_makefile=not bool(status),
                )
            else:
                self.execute_from_configuration(instance)

    def prompt_execute_function(self):
        choices = self.config_file.get_config("function")
        help_info = self.fill_help_info(choices)

        while True:
            status = click.prompt(help_info)
            print()
            if status == "0":
                return False
            else:
                cmd_no_found = True
                try:
                    int_cmd = int(status)
                    if 0 < int_cmd <= len(choices):
                        cmd_no_found = False
                        instance = choices[int_cmd - 1]
                        self.execute_from_configuration(instance)
                except ValueError:
                    pass
                if cmd_no_found:
                    print(t("Command not found !"))

    def prompt_execute_update(self):
        # self.execute.exec_command_live(f"make {makefile_cmd}")
        print(f"🤖 {t('Development update')}")
        # TODO détecter les modules en modification pour faire la mise à jour en cours
        # TODO demander sur quel BD faire la mise à jour
        # TODO proposer les modules manuelles selon la configuration à mettre à jour
        # TODO proposer la mise à jour de l'IDE
        # TODO proposer la mise à jour des git-repo
        # TODO faire la mise à jour de ERPLibre
        # TODO faire l'upgrade d'un odoo vers un autre

        choices = self.config_file.get_config("update_from_makefile")
        # « method » porte la destination dans l'entrée elle-même. Un rang
        # calculé sur la taille de la liste désignait l'entrée voisine dès
        # qu'une autre s'ajoutait à la fin, et la soustraction en double du
        # repli générique rendait la PREMIÈRE entrée injoignable.
        choices.append(
            {
                "prompt_description": t("Upgrade Odoo - Migration Database"),
                "method": "_update_odoo_migration",
            }
        )
        choices.append(
            {
                "prompt_description": t("Migration dashboard"),
                "method": "_migration_dashboard",
            }
        )
        choices.append(
            {
                "prompt_description": t("Upgrade Poetry - Dependency of Odoo"),
                "method": "upgrade_poetry",
            }
        )
        choices.append(
            {
                "prompt_description": t("Migration reports - archive index"),
                "method": "_migration_reports",
            }
        )
        help_info = self.fill_help_info(choices)

        while True:
            status = click.prompt(help_info)
            print()
            if status == "0":
                return False
            cmd_no_found = True
            try:
                int_cmd = int(status)
                if 0 < int_cmd <= len(choices):
                    cmd_no_found = False
                    instance = choices[int_cmd - 1]
                    method = instance.get("method")
                    if method:
                        getattr(self, method)()
                    else:
                        self.execute_from_configuration(instance)
            except ValueError:
                pass
            if cmd_no_found:
                print(t("Command not found !"))

    def _update_odoo_migration(self, preset=None):
        """La migration d'une base d'une version d'Odoo vers la suivante.

        `preset` : les réponses données d'avance
        (todo_upgrade.parse_migration_args). Quand la migration pose
        `pending_tui`, la TUI du lot s'ouvre ici, APRÈS la libération du
        verrou du checkout : une session qu'elle lance dans ce checkout doit
        le trouver libre.

        Rend True quand la migration a atteint son étape finale, ou quand
        la TUI a pris la suite (rien n'a échoué ici) ; False sur tout arrêt
        anticipé. C'est le code de sortie d'une session du lot.
        """
        upgrade = todo_upgrade.TodoUpgrade(self, preset=preset)
        if (preset or {}).get("dashboard"):
            # Aucune migration ne démarre, donc aucun verrou n'est pris.
            upgrade.pending_tui = {"screen": "dashboard"}
            self._run_pending_tui(upgrade)
            return True
        # La migration peut brancher ce processus sur son cluster
        # PostgreSQL et y poser son journal des réponses : le reste du menu
        # retrouve le serveur d'avant, et ses invites ne s'y journalisent pas.
        from script.todo.auto_ask import ENV_ANSWERS_FILE

        pg_avant = {
            cle: os.environ.get(cle)
            for cle in ("PGHOST", "PGPORT", ENV_ANSWERS_FILE)
        }
        # Toute fin de session archive son essai — réussite, échec, arrêt,
        # interruption, retour en arrière. Ce dernier est marqué « rewound » :
        # la session suivante réécrit la progression, la copie d'avant le
        # rembobinage n'existe plus que dans l'archive.
        rembobine = False
        try:
            upgrade.execute_odoo_upgrade()
        except todo_upgrade.MigrationRewind:
            rembobine = True
            # L'état est déjà rembobiné et écrit : il ne reste qu'à
            # relancer, et l'écran de reprise repartira de l'étape
            # choisie. Sortir d'ici plutôt que de rappeler la méthode
            # évite de la reprendre au milieu de son état local.
            print(
                f"\n⏪ {t('Rewound.')}"
                f" {t('Relaunch the migration to resume from there.')}"
            )
        finally:
            upgrade.archive_session(rewound=rembobine)
            for cle, valeur in pg_avant.items():
                if valeur is None:
                    os.environ.pop(cle, None)
                else:
                    os.environ[cle] = valeur
        upgrade.print_final_backup()
        if isinstance(getattr(upgrade, "pending_tui", None), dict):
            return self._run_pending_tui(upgrade)
        return bool(getattr(upgrade, "finished", False))

    def _migration_dashboard(self):
        """Le tableau de bord des migrations du lot : rien ne démarre,
        aucun verrou n'est pris ; `./todo.sh migration --dashboard`."""
        self._update_odoo_migration(preset={"dashboard": True})

    def _migration_reports(self):
        """L'archive commune des rapports de migration
        (script/odoo/migration/migration_archive.py) : ouvrir son index,
        rapatrier les rapports dispersés dans les checkouts, l'index
        régénéré dans les deux cas."""
        from script.odoo.migration import migration_archive as archive

        principal = archive.main_root(".")
        choices = [
            {"prompt_description": t("Open the index of the reports")},
            {
                "prompt_description": t(
                    "Bring back the reports scattered in the checkouts"
                )
            },
        ]
        help_info = self.fill_help_info(choices)
        while True:
            status = click.prompt(help_info)
            print()
            if status == "0":
                return False
            if status == "1":
                # Un dossier non inscriptible ou un disque plein est dit,
                # et l'on reste dans le sous-menu plutôt que d'en sortir
                # sur une trace.
                try:
                    chemin = archive.write_index(principal)
                except OSError as exc:
                    print(
                        f"⚠️ {t('Could not archive the migration reports')}"
                        f" : {exc}"
                    )
                    continue
                print(f"🗂️ {chemin}")
                if not archive.open_in_browser(chemin):
                    print(
                        f"ℹ️  {t('No xdg-open: open the file above in a browser.')}"
                    )
            elif status == "2":
                if not archive.run_import(principal, dry_run=True):
                    print(f"ℹ️  {t('Nothing to bring back.')}")
                    continue
                reponse = click.prompt(
                    f"💬 {t('Copy these attempts into the archive? The originals stay.')}"
                    " (Y/n)",
                    default="y",
                    show_default=False,
                )
                if reponse.strip().lower() in ("", "y", "o", "yes", "oui"):
                    try:
                        archive.run_import(principal)
                    except OSError as exc:
                        print(
                            f"⚠️ {t('Could not archive the migration reports')}"
                            f" : {exc}"
                        )
                        continue
                    print(f"🗂️ {archive.index_path(principal)}")
            else:
                print(t("Command not found !"))

    def _run_pending_tui(self, upgrade):
        """Ouvrir l'écran `upgrade.pending_tui` de la TUI du lot.

        `migration_batch_tui.run(pending)` rend None quand tout s'est fait
        dans la TUI, ou un dict de préréglages pour continuer en ligne de
        commande dans ce checkout : la migration est alors relancée avec
        ces préréglages, interface « cli » imposée, l'auto-exécution déjà
        choisie reprise si le dict ne la donne pas. Module absent : l'écran
        de préparation retombe sur la ligne de commande, le tableau de bord
        le dit et rend la main. Rend le résultat de la migration relancée,
        True quand la TUI a tout pris en charge.
        """
        pending = upgrade.pending_tui
        upgrade.pending_tui = None
        try:
            from script.todo import migration_batch_tui
        except ImportError as exc:
            print(f"⚠️ {t('The migration TUI is unavailable')} : {exc}")
            if pending.get("screen") == "dashboard":
                return True
            suite = {}
        else:
            suite = migration_batch_tui.run(pending)
            if not isinstance(suite, dict):
                return True
        suite = dict(suite, ui="cli")
        if "auto" not in suite and hasattr(upgrade, "auto_execute"):
            suite["auto"] = upgrade.auto_execute
        print(f"\n➤ {t('Continuing the migration in CLI.')}")
        return self._update_odoo_migration(preset=suite)

    def prompt_execute_deploy(self):
        title = t(
            "Deploy ERPLibre and its services: this machine, a remote host or a VM!"
        )
        print(f"🤖 {title}")
        choices = [
            {"section": t("ERPLibre")},
            {
                "prompt_description": t(
                    "Install ERPLibre - this machine or a host of ~/.ssh/config"
                )
            },
            {"section": t("Local")},
            {"prompt_description": t("Configure sshfs")},
            {"prompt_description": t("SSH port forwarding (open Odoo in the browser)")},
            {"prompt_description": t("Configure a SOCKS proxy over SSH")},
            {"section": t("Remote & services")},
            {"prompt_description": t("SSH (remote host)...")},
            {"prompt_description": t("QEMU/KVM - Deploy an Ubuntu VM (libvirt)")},
            {"prompt_description": t("Proxmox VE - Deploy a VM on a remote host")},
            {"prompt_description": t("Deploy - Call infrastructure")},
            {"prompt_description": t("Deploy - Install map server (tiles, OSRM)")},
            {"prompt_description": t("Deploy - Install geocoder (Nominatim)")},
            {"prompt_description": t("QEMU cache - Download mirror for local VMs")},
            {
                "prompt_description": t(
                    "Deploy - Install Asterisk VoIP server (hardened)"
                )
            },
            {"section": t("VPN & tunnels")},
            {
                "prompt_description": t(
                    "VPN - Tunnels (L2TP/IPsec, WireGuard, OpenVPN...)"
                )
            },
        ]
        help_info = self.fill_help_info(choices)

        while True:
            status = click.prompt(help_info)
            print()
            if status == "0":
                return False
            elif status == "1":
                self._deploy_erplibre()
            elif status == "2":
                self._configure_sshfs()
            elif status == "3":
                self._deploy_port_forward()
            elif status == "4":
                self._deploy_socks_proxy()
            elif status == "5":
                self.prompt_execute_deploy_ssh()
            elif status == "6":
                self.prompt_execute_qemu()
            elif status == "7":
                self.prompt_execute_proxmox()
            elif status == "8":
                self.prompt_execute_call_infra()
            elif status == "9":
                self._deploy_map_server()
            elif status == "10":
                self._deploy_geocoder()
            elif status == "11":
                self.prompt_execute_qemu_cache()
            elif status == "12":
                self._deploy_asterisk_server()
            elif status == "13":
                self.prompt_execute_vpn()
            else:
                print(t("Command not found !"))

    def prompt_execute_deploy_ssh(self):
        """Sous-menu : opérations de déploiement sur un hôte distant via SSH."""
        print(f"🤖 {t('Deploy ERPLibre to a remote host over SSH!')}")
        choices = [
            {"prompt_description": t("SSH - Check connection")},
            {"prompt_description": t("SSH - Sync files (rsync)")},
            {"prompt_description": t("SSH - Install ERPLibre")},
            {"prompt_description": t("SSH - Start Odoo")},
            {"prompt_description": t("SSH - Stop Odoo")},
            {"prompt_description": t("SSH - Restart Odoo")},
            {"prompt_description": t("SSH - Service status")},
            {"prompt_description": t("SSH - View logs")},
            {"prompt_description": t("SSH - Run make target")},
            {"prompt_description": t("SSH - Install systemd service")},
            {"prompt_description": t("SSH - Configure nginx + SSL")},
        ]
        help_info = self.fill_help_info(choices)

        while True:
            status = click.prompt(help_info)
            print()
            if status == "0":
                return False
            elif status == "1":
                self._deploy_ssh_check()
            elif status == "2":
                self._deploy_ssh_push()
            elif status == "3":
                self._deploy_ssh_install()
            elif status == "4":
                self._deploy_ssh_run()
            elif status == "5":
                self._deploy_ssh_stop()
            elif status == "6":
                self._deploy_ssh_restart()
            elif status == "7":
                self._deploy_ssh_status()
            elif status == "8":
                self._deploy_ssh_logs()
            elif status == "9":
                self._deploy_ssh_make()
            elif status == "10":
                self._deploy_ssh_install_systemd()
            elif status == "11":
                self._deploy_ssh_install_nginx()
            else:
                print(t("Command not found !"))

    @staticmethod
    def _native_arch():
        """Architecture native de l'hôte, en jeton de deploy_qemu.py
        (amd64/arm64/s390x). Défaut amd64 si indéterminée."""
        try:
            machine = os.uname().machine
        except (AttributeError, OSError):
            machine = ""
        return {
            "x86_64": "amd64",
            "amd64": "amd64",
            "aarch64": "arm64",
            "arm64": "arm64",
            "s390x": "s390x",
        }.get(machine, "amd64")

    @staticmethod
    def _port_in_use(port):
        """Le port est-il déjà pris sur CETTE machine ?

        Un second tunnel sur le même port échouerait, et le message d'ssh
        (« bind: Address already in use ») se perd en mode détaché."""
        with socket.socket() as sock:
            sock.settimeout(1)
            return sock.connect_ex(("127.0.0.1", port)) == 0

    @staticmethod
    def _ssh_proxyjump(host):
        """ProxyJump effectif d'un hôte, tel que ssh le calcule lui-même.

        « ssh -G » rend la configuration RÉSOLUE : Match, wildcards et Include
        compris. Relire ~/.ssh/config à la main raterait tout cela.
        """
        try:
            res = subprocess.run(
                ["ssh", "-G", host], capture_output=True, text=True, timeout=10
            )
        except (OSError, subprocess.SubprocessError):
            return ""
        for line in res.stdout.splitlines():
            if line.startswith("proxyjump "):
                value = line.split(None, 1)[1].strip()
                return "" if value.lower() == "none" else value
        return ""

    def _ssh_ensure_key(self):
        """Chemin de la clé PUBLIQUE, générée si aucune n'existe.

        Sans clé, ssh-copy-id n'a rien à déployer. On en crée une ed25519 sans
        passphrase — le même choix que `deploy_qemu.ensure_ssh_key`, pour que
        les VM créées et celles adoptées ici partagent la même clé."""
        existing = self._qemu_default_ssh_key()
        if existing:
            return existing
        path = os.path.expanduser("~/.ssh/id_ed25519")
        os.makedirs(os.path.dirname(path), mode=0o700, exist_ok=True)
        print(f"🔑 {t('Generating an ed25519 SSH key')}: {path}")
        try:
            res = subprocess.run(
                ["ssh-keygen", "-t", "ed25519", "-N", "", "-f", path],
                capture_output=True,
                text=True,
                timeout=60,
            )
        except (OSError, subprocess.SubprocessError) as exc:
            print(f"  ⚠ {t('Cannot generate the key')}: {exc}")
            return ""
        if res.returncode != 0:
            print(f"  ⚠ {t('Cannot generate the key')}: {res.stderr.strip()}")
            return ""
        return f"{path}.pub"

    @staticmethod
    def _ssh_key_accepted(alias):
        """Vrai si la connexion par CLÉ passe déjà (aucun mot de passe).

        `PasswordAuthentication=no` est le point clé : sans lui, ssh
        basculerait sur le mot de passe et on croirait la clé installée."""
        try:
            res = subprocess.run(
                [
                    "ssh",
                    "-o",
                    "BatchMode=yes",
                    "-o",
                    "PasswordAuthentication=no",
                    "-o",
                    "ConnectTimeout=10",
                    alias,
                    "true",
                ],
                capture_output=True,
                timeout=45,
            )
            return res.returncode == 0
        except (OSError, subprocess.SubprocessError):
            return False

    def _ssh_deploy_keys(self, aliases):
        """Déploie la clé publique sur les hôtes qui ne l'ont pas encore.

        ssh-copy-id passe par ssh, donc par ~/.ssh/config : le ProxyJump d'une
        VM imbriquée s'applique tout seul. Le mot de passe est demandé
        directement dans le terminal (pas de capture de la sortie), sinon
        l'invite serait invisible."""
        if not aliases:
            return
        pub = self._ssh_ensure_key()
        if not pub:
            return
        print(
            f"\n🔑 {t('Deploying the key on')} {len(aliases)} "
            f"{self._plural(t('host'), len(aliases))} ({pub})"
        )
        n_ok = n_skip = n_fail = 0
        for alias in aliases:
            if self._ssh_key_accepted(alias):
                print(f"  ·  {alias}: {t('key already accepted')}")
                n_skip += 1
                continue
            print(f"  ⤴  ssh-copy-id {alias}")
            try:
                res = subprocess.run(["ssh-copy-id", "-i", pub, alias], timeout=180)
                ok = res.returncode == 0
            except (OSError, subprocess.SubprocessError) as exc:
                print(f"     ⚠ {exc}")
                ok = False
            if ok:
                n_ok += 1
            else:
                n_fail += 1
        print(
            f"  {n_ok} {t('deployed')} · {n_skip} {t('already there')} · "
            f"{n_fail} {t('failed')}"
        )

    # Connexions de virt-manager : stockées dans GSettings, pas dans un
    # fichier. Le schéma est le même depuis des années (virt-manager 5.1
    # inclus) ; on LIT d'abord, et on n'écrit que si la lecture a marché.
    _VIRT_MANAGER_SCHEMA = "org.virt-manager.virt-manager.connections"
    # Schéma RELOCATABLE d'UNE connexion : il porte son nom affiché.
    _VIRT_MANAGER_CONN_SCHEMA = "org.virt-manager.virt-manager.connection"

    @staticmethod
    def _virt_manager_conn_path(uri):
        """Chemin dconf des réglages d'une connexion.

        virt-manager ne fait aucun échappement : il retire simplement TOUS
        les « / » de l'URI et s'en sert comme segment unique
        (virtManager/config.py, _make_perconn_key). Le « :», le « @» et le
        « + » restent donc tels quels."""
        return f"/org/virt-manager/virt-manager/conns/{uri.replace('/', '')}/"

    def _virt_manager_set_label(self, uri, label):
        """Fixe le nom affiché d'une connexion. Sans lui, virt-manager
        fabrique un libellé à partir de l'URI, où l'imbrication se lit mal."""
        target = f"{self._VIRT_MANAGER_CONN_SCHEMA}:{self._virt_manager_conn_path(uri)}"
        try:
            res = subprocess.run(
                ["gsettings", "set", target, "pretty-name", label],
                capture_output=True,
                text=True,
                timeout=15,
            )
        except (OSError, subprocess.SubprocessError):
            return False
        return res.returncode == 0

    def _virt_manager_uris(self):
        """URI déjà connues de virt-manager, ou None s'il n'est pas là."""
        if not shutil.which("virt-manager") or not shutil.which("gsettings"):
            return None
        try:
            res = subprocess.run(
                ["gsettings", "get", self._VIRT_MANAGER_SCHEMA, "uris"],
                capture_output=True,
                text=True,
                timeout=15,
            )
        except (OSError, subprocess.SubprocessError):
            return None
        if res.returncode != 0:
            return None
        # GSettings rend du littéral Python : ['a', 'b'] ou @as [].
        raw = res.stdout.strip()
        if raw.startswith("@as "):
            raw = raw[4:].strip()
        try:
            value = ast.literal_eval(raw)
        except (ValueError, SyntaxError):
            return None
        return [str(item) for item in value] if isinstance(value, list) else []

    def _virt_manager_add(self, uris):
        """Ajoute les URI manquantes à virt-manager. Renvoie le nb ajouté."""
        current = self._virt_manager_uris()
        if current is None:
            return 0
        missing = [uri for uri in uris if uri not in current]
        if not missing:
            print(f"  ·  {t('virt-manager: every connection already there')}")
            return 0
        merged = current + missing
        literal = "[" + ", ".join(f"'{uri}'" for uri in merged) + "]"
        try:
            res = subprocess.run(
                [
                    "gsettings",
                    "set",
                    self._VIRT_MANAGER_SCHEMA,
                    "uris",
                    literal,
                ],
                capture_output=True,
                text=True,
                timeout=15,
            )
        except (OSError, subprocess.SubprocessError) as exc:
            print(f"  ⚠ virt-manager: {exc}")
            return 0
        if res.returncode != 0:
            print(f"  ⚠ virt-manager: {res.stderr.strip()}")
            return 0
        for uri in missing:
            print(f"  ✅ virt-manager: {uri}")
        return len(missing)

    def _virt_manager_offer(self, hosts):
        """Propose d'ajouter à virt-manager les machines qui font tourner
        libvirt, pour piloter leurs VM depuis l'interface graphique locale.

        On passe par l'ALIAS SSH et non par l'IP : le transport qemu+ssh
        utilise le binaire ssh, donc ~/.ssh/config — l'alias porte déjà
        l'adresse ET le ProxyJump, ce qu'une IP brute ne saurait pas faire
        pour une VM imbriquée. `hosts` = [(alias_chaîné, compte)], de sorte
        que l'imbrication se lise aussi dans l'interface graphique et que le
        compte soit celui de ~/.ssh/config, pas un défaut supposé."""
        if self._virt_manager_uris() is None:
            return
        labels = {
            f"qemu+ssh://{user or self.QEMU_VM_USER}@{alias}/system": alias
            for alias, user in hosts
        }
        uris = ["qemu:///system"] + list(labels)
        print(f"\n🖥  {t('virt-manager detected')}")
        for uri in uris:
            print(f"     {uri}")
        if not self._is_yes_default_yes(
            input(t("Add the missing connections to virt-manager? (Y/n): "))
        ):
            return
        # Le nom affiché est posé AVANT l'ajout à la liste : virt-manager le
        # lit au moment d'afficher la connexion, pas à l'inscription.
        for uri, label in labels.items():
            self._virt_manager_set_label(uri, label)
        added = self._virt_manager_add(uris)
        if added:
            # Le NOM est relu à chaud (virt-manager écoute /pretty-name),
            # mais la liste des connexions est lue au démarrage : une
            # nouvelle entrée n'apparaît qu'au prochain lancement.
            note = t("Restart virt-manager to see the new connections")
            print(f"  ℹ️  {note} ({t('the names apply live')})")

    # Signatures d'un refus d'AUTHENTIFICATION dans la sortie de ssh, par
    # opposition à un hôte éteint ou introuvable. C'est la distinction qui
    # décide s'il vaut la peine de parler de clé SSH.
    _SSH_AUTH_ERRORS = (
        "permission denied",
        "too many authentication failures",
        "no such identity",
        "host key verification failed",
        "publickey",
    )

    @classmethod
    def _ssh_error_kind(cls, stderr):
        """« auth » si ssh a refusé l'identité, « net » sinon.

        Un hôte éteint et une clé absente produisent tous deux « injoignable »
        alors qu'ils n'appellent pas du tout la même réponse."""
        text = (stderr or "").lower()
        if any(marker in text for marker in cls._SSH_AUTH_ERRORS):
            return "auth"
        return "net"

    @staticmethod
    def _fmt_uptime(secs):
        """Durée depuis le démarrage, en six caractères au plus.

        « _fmt_dur » s'arrête aux minutes — bon pour une installation, illisible
        pour une VM debout depuis trois jours. Ici la précision décroît avec la
        durée : personne ne lit les secondes d'un uptime de 19 heures."""
        secs = int(secs)
        if secs < 60:
            return f"{secs}s"
        if secs < 3600:
            return f"{secs // 60}m"
        if secs < 86400:
            return f"{secs // 3600}h{(secs % 3600) // 60:02d}"
        days = secs // 86400
        # Au-delà de 99 jours, les heures ne rentrent plus dans la colonne — et
        # personne ne les lit sur une machine debout depuis un an.
        if days >= 100:
            return f"{days}j"
        return f"{days}j{(secs % 86400) // 3600:02d}h"

    # Outils requis pour la réduction sûre (tous « base » : e2fsprogs, gdisk,
    # util-linux, qemu-utils) — PAS libguestfs (souvent cassé : appliance
    # supermin sans noyau dans /boot).
    _SHRINK_TOOLS = (
        "qemu-nbd",
        "e2fsck",
        "resize2fs",
        "sgdisk",
        "partprobe",
        "lsblk",
        "dumpe2fs",
        "blockdev",
    )
    _SECT = 512
    _MiB = 1024 * 1024

    # Commande d'extension du FS racine (partition + FS) réutilisée par SSH
    # et par le repli console série.
    _GROW_FS_REMOTE = (
        "set -e; "
        "root=$(findmnt -no SOURCE /); "
        'dev=$(lsblk -no PKNAME "$root" | head -1); '
        "part=$(echo \"$root\" | grep -oE '[0-9]+$'); "
        "sudo growpart /dev/$dev $part || true; "
        "fstype=$(findmnt -no FSTYPE /); "
        'case "$fstype" in '
        'ext*) sudo resize2fs "$root";; '
        "xfs) sudo xfs_growfs /;; "
        "btrfs) sudo btrfs filesystem resize max /;; "
        "esac; "
        "df -h /"
    )

    @staticmethod
    def _ssh_private_key(pub_path):
        """Clé PRIVÉE correspondant à une clé publique, ou '' si introuvable.
        C'est elle que réclame IdentityFile ; donner le « .pub » ferait
        échouer l'authentification."""
        if not pub_path:
            return ""
        priv = pub_path[:-4] if pub_path.endswith(".pub") else pub_path
        return priv if os.path.exists(os.path.expanduser(priv)) else ""

    @staticmethod
    def _ssh_config_drop_hosts(content, names):
        """Retire de ~/.ssh/config ce qui déclare l'un de `names`.

        On découpe en blocs plutôt que de substituer par expression
        régulière : une ligne Host peut porter PLUSIEURS noms.

        Deux règles, chacune corrigeant une perte de données que ce
        découpage provoque sans elles.

        1. Seuls « Host » et « Match » clôturent un bloc. La règle d'avant —
           « une ligne non indentée clôt le bloc » — prenait l'indentation
           pour de la syntaxe, alors qu'elle est cosmétique dans ce format et
           qu'un fichier écrit à la main s'en passe souvent. Sur un bloc au
           corps non indenté, seule la ligne « Host » partait : HostName,
           User, IdentityFile et « StrictHostKeyChecking no » restaient, sans
           Host au-dessus, et ssh les rattachait au bloc PRÉCÉDENT. La
           vérification de clé d'hôte se retrouvait désactivée sur un serveur
           de production.

        2. Un bloc qui déclare AUSSI des noms qu'on ne retire pas survit,
           amputé de ceux-là seulement. Il partait en entier : « Host prod-db
           vm-a » perdait le prod-db de l'utilisateur, et le surnom qu'on
           ajoute à un bloc généré disparaissait au déploiement suivant.

        La queue du bloc — lignes vides et commentaires — n'est pas emportée :
        elle précède le plus souvent le bloc SUIVANT, et l'utilisateur y met
        ses propres notes.
        """
        drop = set(names)
        out, block, block_names = [], [], []

        def flush():
            if not block:
                return
            restants = [n for n in block_names if n not in drop]
            if restants == block_names:
                out.extend(block)
                return
            fin = len(block)
            while fin > 1 and (
                not block[fin - 1].strip() or block[fin - 1].lstrip().startswith("#")
            ):
                fin -= 1
            if restants:
                tete = block[0]
                marge = tete[: len(tete) - len(tete.lstrip())]
                out.append(f"{marge}Host {' '.join(restants)}\n")
                out.extend(block[1:fin])
            out.extend(block[fin:])

        for line in content.splitlines(keepends=True):
            if re.match(r"^[ \t]*Host[ \t]+", line, re.I):
                flush()
                block = [line]
                block_names = line.split()[1:]
            elif re.match(r"^[ \t]*Match[ \t]+", line, re.I):
                # Match ouvre une section qui n'appartient à aucun Host : la
                # garder telle quelle, quel que soit le sort du bloc d'avant.
                flush()
                block, block_names = [], []
                out.append(line)
            elif block:
                block.append(line)
            else:
                out.append(line)
        flush()
        return "".join(out)

    @staticmethod
    def _ssh_config_add_line(content, name, line):
        """`content` avec `line` ajoutée au bloc « Host » qui nomme `name`.

        Rend None quand aucun bloc ne nomme `name` SEUL : un alias déclaré
        par un motif, ou dans un fichier inclus, n'a pas de bloc ici où
        écrire, et en créer un changerait la façon dont ssh le résout. Un
        bloc qui nomme plusieurs hôtes ne convient pas non plus : ssh y
        applique chaque réglage à chacun d'eux, et un tunnel déclaré pour
        l'un s'ouvrirait aussi vers les autres. Un commentaire en fin de
        ligne `Host` ne compte pas pour un nom. Le premier bloc qui le nomme
        seul reçoit la ligne, comme ssh lit la première valeur d'un
        mot-clé. Une ligne déjà présente, à la casse et aux espaces près,
        rend `content` tel quel.

        La ligne se place après le dernier réglage du bloc, avec son
        indentation, et avant sa queue de lignes vides et de commentaires,
        qui précède le plus souvent le bloc SUIVANT.
        """
        lignes = content.splitlines(keepends=True)
        debut = None
        for rang, texte in enumerate(lignes):
            if re.match(r"^[ \t]*Host[ \t]+", texte, re.I):
                if debut is not None:
                    fin = rang
                    break
                noms = []
                for mot in texte.split()[1:]:
                    if mot.startswith("#"):
                        break
                    noms.append(mot)
                if noms == [name]:
                    debut = rang
            elif re.match(r"^[ \t]*Match[ \t]+", texte, re.I) and debut is not None:
                fin = rang
                break
        else:
            fin = len(lignes)
        if debut is None:
            return None
        voulu = " ".join(line.split()).lower()
        for texte in lignes[debut + 1 : fin]:
            if " ".join(texte.split()).lower() == voulu:
                return content
        dernier = debut
        for rang in range(debut + 1, fin):
            texte = lignes[rang].strip()
            if texte and not texte.startswith("#"):
                dernier = rang
        marge = "    "
        if dernier > debut:
            modele = lignes[dernier]
            marge = modele[: len(modele) - len(modele.lstrip())]
        if not lignes[dernier].endswith("\n"):
            lignes[dernier] += "\n"
        lignes.insert(dernier + 1, f"{marge}{line}\n")
        return "".join(lignes)

    def _write_ssh_config_entry(
        self,
        host,
        user,
        ip,
        proxy_jump=None,
        identity_file=None,
        also_drop=(),
        trust_any_host_key=True,
    ):
        """Écrit/remplace un bloc « Host <host> » dans ~/.ssh/config.

        `host` peut être une liste de noms : ils partagent alors un seul bloc.

        `trust_any_host_key` : désactive la vérification de la clé d'hôte.
        Juste pour une VM, dont l'IP DHCP passe d'une machine à l'autre ;
        faux pour une machine durable, où une clé changée doit alerter.

        `also_drop` : noms dont le bloc doit DISPARAÎTRE sans être réécrit.
        Sert quand une convention de nommage change : l'ancienne entrée ne
        désigne pas le nom qu'on écrit, donc rien ne la retirerait, et deux
        blocs finiraient par mener à la même machine — ce qu'on venait
        justement d'enlever. L'appelant vérifie que l'ancien bloc est BIEN le
        sien avant de le nommer ici.

        `proxy_jump` : alias du rebond pour une VM imbriquée, dont l'IP n'est
        joignable que depuis son hôte. OpenSSH enchaîne les ProxyJump tout
        seul dès que le parent a lui-même le sien.

        `identity_file` : clé PRIVÉE à présenter. Sans elle, ssh propose
        toutes les identités de l'agent et un parc un peu fourni déclenche
        « Too many authentication failures » avant d'arriver à la bonne."""
        names = [host] if isinstance(host, str) else list(host)
        cfg = os.path.expanduser("~/.ssh/config")
        os.makedirs(os.path.dirname(cfg), exist_ok=True)
        existing = ""
        if os.path.exists(cfg):
            with open(cfg, encoding="utf-8") as fh:
                existing = fh.read()
        existing = self._ssh_config_drop_hosts(
            existing, names + [n for n in also_drop if n not in names]
        ).rstrip("\n")
        if not names:
            # Retirer sans réécrire est un appel légitime : les machines
            # n'existent plus. Sans ce retour, un « Host » NU était écrit dans
            # le ~/.ssh/config de l'utilisateur — un bloc sans nom, suivi d'un
            # « HostName » vide, qui s'applique alors à rien et brouille la
            # lecture du fichier.
            self._ssh_config_replace(cfg, existing + "\n" if existing else "")
            retires = ", ".join(also_drop)
            print(f"🗑  {t('Removed from ~/.ssh/config:')} {retires}")
            return
        block = f"Host {' '.join(names)}\n    HostName {ip}\n    User {user}\n"
        if trust_any_host_key:
            # IP DHCP réutilisées entre VM -> on évite l'erreur de clé d'hôte.
            block += "    StrictHostKeyChecking no\n    UserKnownHostsFile /dev/null\n"
        if identity_file:
            # IdentitiesOnly : sans lui, IdentityFile s'AJOUTE aux clés de
            # l'agent au lieu de les remplacer, et le serveur coupe après
            # 5 essais infructueux.
            block += f"    IdentityFile {identity_file}\n    IdentitiesOnly yes\n"
        if proxy_jump:
            block += f"    ProxyJump {proxy_jump}\n"
        content = (existing + "\n\n" + block) if existing else block
        self._ssh_config_replace(cfg, content)
        print(f"✅ {t('Added to ~/.ssh/config:')} ssh {names[0]}")

    @staticmethod
    def _ssh_config_replace(cfg, content):
        """Remplace le fichier `cfg` par `content` d'un seul geste, en 0600.

        Le texte va dans un temporaire du même dossier, qui prend la place
        de la cible par os.replace : un ssh lancé pendant l'écriture lit
        l'ancien fichier entier ou le nouveau, jamais un fichier vidé par
        l'ouverture en écriture. Un `cfg` lien symbolique reste un lien :
        c'est sa cible qui est remplacée. Un échec laisse l'ancien fichier
        intact et retire le temporaire."""
        cible = os.path.realpath(cfg)
        fd, tmp = tempfile.mkstemp(
            dir=os.path.dirname(cible), prefix=".config.", suffix=".tmp"
        )
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as fh:
                fh.write(content)
            os.chmod(tmp, 0o600)
            os.replace(tmp, cible)
        except BaseException:
            try:
                os.unlink(tmp)
            except OSError:
                pass
            raise

    @staticmethod
    def _human_size(n):
        """Octets -> taille lisible (Ko/Mo/Go…)."""
        size = float(n)
        for unit in ("o", "Ko", "Mo", "Go", "To"):
            if size < 1024:
                return f"{size:.0f} {unit}"
            size /= 1024
        return f"{size:.0f} Po"

    # ------------------------------------------------------------------ #
    # QEMU : déploiement d'un parc « infra ERPLibre »
    # ------------------------------------------------------------------ #
    ERPLIBRE_GIT_URL = "https://github.com/erplibre/erplibre"

    @staticmethod
    def _parse_disk_gb(size):
        """« 20G » -> 20 (Go, best effort)."""
        m = re.match(r"\s*(\d+)", str(size))
        return int(m.group(1)) if m else 0

    @staticmethod
    def _is_yes(ans):
        """Réponse affirmative, FR et EN (o/oui/y/yes)."""
        return ans.strip().lower() in ("y", "yes", "o", "oui")

    @staticmethod
    def _is_yes_default_yes(ans):
        """Comme _is_yes mais le DÉFAUT (réponse vide) est OUI."""
        a = ans.strip().lower()
        return a == "" or a in ("y", "yes", "o", "oui")

    @staticmethod
    def _is_no(ans):
        """Réponse négative explicite, FR et EN (n/no/non). Utile pour les
        invites « défaut oui » où tout sauf « non » vaut oui."""
        return ans.strip().lower() in ("n", "no", "non")

    @staticmethod
    def _host_disk_gb(path="/var/lib/libvirt/images"):
        """(libre, total) en Go du système de fichiers qui portera les disques.

        On remonte vers le premier parent qui existe : le répertoire d'images
        n'est créé qu'au premier déploiement, et « /var/lib/libvirt » ou « / »
        répondent de la même partition dans la quasi-totalité des cas. (0, 0)
        si rien ne répond — la place libre s'affiche alors comme inconnue
        plutôt qu'inventée.
        """
        chemin = path
        while chemin and not os.path.isdir(chemin):
            parent = os.path.dirname(chemin)
            if parent == chemin:
                break
            chemin = parent
        try:
            usage = shutil.disk_usage(chemin or "/")
        except OSError:
            return 0, 0
        return usage.free // (1 << 30), usage.total // (1 << 30)

    @staticmethod
    def _host_free_ram_mb():
        """RAM disponible de l'hôte en Mo (MemAvailable), 0 si inconnu."""
        try:
            with open("/proc/meminfo") as fh:
                for line in fh:
                    if line.startswith("MemAvailable:"):
                        return int(line.split()[1]) // 1024
        except OSError:
            pass
        return 0

    @staticmethod
    def _is_index(token, options):
        """Vrai si le jeton est un numéro valide dans la liste (1-based)."""
        try:
            return 1 <= int(token) <= len(options)
        except ValueError:
            return False

    @staticmethod
    def _parse_index_selection(raw, options):
        """« 1 3 » ou « 1,3 » -> sous-liste d'options (indices 1-based)."""
        chosen = []
        for tok in re.split(r"[\s,]+", raw.strip()):
            if not tok:
                continue
            try:
                idx = int(tok) - 1
            except ValueError:
                if tok in options and tok not in chosen:
                    chosen.append(tok)
                continue
            if 0 <= idx < len(options) and options[idx] not in chosen:
                chosen.append(options[idx])
        return chosen

    @staticmethod
    def _fmt_dur(secs):
        """Durée lisible : « 45s » ou « 2m05s »."""
        secs = int(secs)
        if secs < 60:
            return f"{secs}s"
        return f"{secs // 60}m{secs % 60:02d}s"

    # Cible d'installation Odoo exécutée dans la VM : la version que
    # conf/supported_version_erplibre.json marque « default ».
    ERPLIBRE_ODOO_TARGET = "install_odoo_18"
    # Go ajoutés au disque quand on installe ERPLibre (le minimum d'image ne
    # laisse que ~97 Mo libres après l'installation).
    ERPLIBRE_EXTRA_DISK_GB = 5

    @staticmethod
    def _plural(word, count):
        """Accord simple : « échec » / « échecs ». Vaut pour fr et en."""
        return word if abs(count) <= 1 else f"{word}s"

    # Les trois invites ci-dessous sont posées à DEUX endroits — le profil
    # global « Personnalisé » et la personnalisation par VM. Elles vivent donc
    # ici : une seule définition, mêmes suggestions, mêmes validations.
    # Chacune renvoie None pour « garder la valeur actuelle ».

    def _confirm_or_discard(self, question):
        """Confirmation à défaut OUI, avec double validation sur le NON.

        Un « non » distrait ferait perdre toutes les réponses déjà saisies. On
        ne renonce donc que si l'abandon est confirmé ; sinon on repose la
        question."""
        while True:
            if self._is_yes_default_yes(input(f"\n{question}")):
                return True
            if self._is_yes(
                input(f"  {t('Discard everything and start over? (y/N): ')}")
            ):
                return False

    def prompt_execute_streamdeck_games(self):
        # Seul le niveau Stream Deck de l'installateur crée .venv.streamdeck :
        # sans lui, aucun jeu ne démarre, et le menu dit quelle commande
        # l'ajoute au lieu d'en lancer un.
        if not os.access(VENV_STREAMDECK_PYTHON, os.X_OK):
            print(
                t(
                    "ERPLibre Home Stream Deck is not installed:"
                    " make erplibre_home_streamdeck_install"
                )
            )
            return False
        if not os.path.isfile(STREAMDECK_GAMES_CLI):
            print(
                t(
                    "Stream Deck games are not installed"
                    " (no games_cli.py in script/stream_deck/games/):"
                    " make erplibre_home_streamdeck_install"
                )
            )
            return False
        # GAMES=off, ou une valeur inconnue, coupe la bibliothèque de jeux ;
        # le programme du deck n'en dépend pas.
        if not service.games_enabled(service.read_settings(service.settings_path())):
            print(
                t(
                    "Stream Deck games are disabled (GAMES): enable them in"
                    " TODO › ERPLibre Home › Games on/off, or set GAMES=on"
                    " in {path}"
                ).format(path=service.settings_path())
            )
            return False
        print(f"🎮 {t('Stream Deck games! Choose a game to play.')}")
        games = self._scan_streamdeck_games()
        if not games:
            print(t("No Stream Deck games found."))
            return False

        choices = [{"prompt_description": g["description"]} for g in games]
        help_info = self.fill_help_info(choices)

        while True:
            status = click.prompt(help_info)
            print()
            if status == "0":
                return False
            try:
                idx = int(status) - 1
                if 0 <= idx < len(games):
                    game = games[idx]
                    print(f"{t('Launching game:')} {game['name']}")
                    try:
                        self.execute.exec_command_live(
                            self._streamdeck_game_command(game["path"]),
                            source_erplibre=False,
                            recap=False,
                        )
                    except KeyboardInterrupt:
                        print()
                else:
                    print(t("Command not found !"))
            except ValueError:
                print(t("Command not found !"))

    def _streamdeck_game_command(self, path):
        """Rend la commande shell qui lance le jeu `path` sous le python de
        .venv.streamdeck, à travers erplibre_home_streamdeck_handover.sh :
        le service du deck s'arrête pendant la partie et revient après. Les
        trois chemins sont cités pour bash."""
        return (
            f"{shlex.quote(ERPLIBRE_HOME_STREAMDECK_HANDOVER)}"
            f" {shlex.quote(VENV_STREAMDECK_PYTHON)} {shlex.quote(path)}"
        )

    @staticmethod
    def _streamdeck_game_description(filepath):
        """Rend la description du jeu `filepath` dans la langue du menu :
        description_fr de son GAME_META en français, description sinon ou
        quand description_fr manque. GAME_META se lit dans l'arbre
        syntaxique, sans lancer le jeu ni importer ses dépendances, qui ne
        vivent que dans .venv.streamdeck. Sans GAME_META littéral, ou dans
        un fichier que Python ne sait pas lire, rend la première ligne de
        la docstring, et "" sans elle."""
        try:
            with open(filepath, encoding="utf-8") as f:
                source = f.read()
        except OSError:
            return ""
        try:
            arbre = ast.parse(source)
        except (SyntaxError, ValueError, MemoryError, RecursionError):
            arbre = None
        if arbre is not None:
            for noeud in arbre.body:
                if not (
                    isinstance(noeud, ast.Assign)
                    and any(
                        isinstance(cible, ast.Name) and cible.id == "GAME_META"
                        for cible in noeud.targets
                    )
                ):
                    continue
                try:
                    meta = ast.literal_eval(noeud.value)
                except (ValueError, TypeError, MemoryError, RecursionError):
                    break
                if not isinstance(meta, dict):
                    break
                for cle in (
                    ("description_fr", "description")
                    if get_lang() == "fr"
                    else ("description",)
                ):
                    valeur = meta.get(cle)
                    if isinstance(valeur, str) and valeur.strip():
                        return valeur.strip()
                break
        if arbre is not None:
            doc = ast.get_docstring(arbre) or ""
        else:
            doc = TODO._streamdeck_docstring_lines(source)
        for line in doc.splitlines():
            if line.strip():
                return line.strip()
        return ""

    @staticmethod
    def _streamdeck_docstring_lines(source):
        """Rend le texte de la docstring de module de `source`, lue ligne
        à ligne pour un fichier que ast refuse : du premier triple
        guillemet en tête de ligne au suivant, le texte de la ligne qui
        l'ouvre compris, sans les guillemets ; "" sans docstring."""
        lines = []
        in_doc = False
        for line in source.splitlines():
            if not in_doc:
                if not line.startswith('"""'):
                    continue
                in_doc = True
                line = line[3:]
            head, fin, _reste = line.partition('"""')
            lines.append(head)
            if fin:
                break
        return "\n".join(lines)

    def _scan_streamdeck_games(self):
        """Rend les jeux de script/stream_deck/games/game_*.py, triés par
        fichier : {"name", "description", "path"}. Chaque fichier se lit
        une fois par appel, donc une fois par affichage du menu des jeux.
        Le nom vient de l'id du fichier, la description du jeu lui-même
        (_streamdeck_game_description) : ERPLibre ne nomme aucun jeu."""
        import glob

        game_dir = os.path.join(
            os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
            "stream_deck",
            "games",
        )
        pattern = os.path.join(game_dir, "game_*.py")
        games = []

        for filepath in sorted(glob.glob(pattern)):
            name = (
                os.path.basename(filepath)
                .replace("game_", "")
                .replace(".py", "")
                .replace("_", " ")
                .title()
            )
            description = self._streamdeck_game_description(filepath) or name
            games.append(
                {
                    "name": name,
                    "description": f"{name} — {description}",
                    "path": filepath,
                }
            )
        return games

    # install_erplibre_home.sh sort en 2 pour un système hors périmètre
    # (distribution, version de GNOME) et en écrit la raison sur une ligne
    # « UNSUPPORTED: <raison> » ; tout autre code non nul est un échec.
    _ERPLIBRE_HOME_INSTALLER = "./script/install/install_erplibre_home.sh"
    _ERPLIBRE_HOME_UNSUPPORTED = 2

    def _erplibre_home_choose_install(self):
        """Le choix « s » du menu Installation, selon ce que le poste porte
        déjà. Rien : l'extension GNOME, oui par défaut, puis le Stream Deck,
        non par défaut, avant les questions de l'installation Stream Deck ;
        refuser l'extension n'installe rien, le Stream Deck l'exigeant, et
        sans le Stream Deck la base seule est posée. L'extension seule :
        seul l'ajout du Stream Deck est demandé, l'installateur gardant la
        base. Les deux : une réinstallation, qui met l'extension et le deck
        à jour. Rend False : le menu reste ouvert."""
        niveau = erplibre_home_status.installed_level(ERPLIBRE_HOME_RACINE)
        if niveau == erplibre_home_status.LEVEL_STREAM_DECK:
            print(t("ERPLibre Home with the Stream Deck is already installed."))
            if self._is_yes(
                input(t("Reinstall it to update the extension and the deck? (y/N): "))
            ):
                return self._erplibre_home_streamdeck_install_local()
            return False
        if niveau == erplibre_home_status.LEVEL_BASE:
            print(t("The GNOME extension is already installed."))
        elif not self._is_yes_default_yes(
            input(t("Install the GNOME extension? (Y/n): "))
        ):
            print(t("Nothing to install: the Stream Deck needs the GNOME extension."))
            return False
        if self._is_yes(
            input(t("Add the Stream Deck (deck program and service)? (y/N): "))
        ):
            return self._erplibre_home_streamdeck_install_local()
        if niveau == erplibre_home_status.LEVEL_BASE:
            return False
        return self._erplibre_home_install_local()

    def _erplibre_home_install_local(self):
        """Installer la base d'ERPLibre Home sur ce poste, sans Odoo :
        l'extension GNOME, ses schémas et ses traductions, activée. Rend
        False : le menu reste ouvert."""
        return self._erplibre_home_run_installer(self._ERPLIBRE_HOME_INSTALLER)

    def _erplibre_home_streamdeck_install_local(self):
        """Installer le niveau Stream Deck d'ERPLibre Home : la base au
        besoin, puis les paquets USB, la règle udev, .venv.streamdeck et le
        service du deck. Les questions du service deviennent des options ;
        celle des outils facultatifs, l'installateur la pose lui-même. La
        commande s'affiche par l'annonce d'exec_command_live, juste avant
        de partir : aucune confirmation ne l'attend ici. Rend False : le
        menu reste ouvert."""
        options = self._erplibre_home_streamdeck_options()
        if options is None:
            return False
        commande = " ".join([self._ERPLIBRE_HOME_INSTALLER, "--stream-deck", *options])
        return self._erplibre_home_run_installer(commande)

    def _erplibre_home_run_installer(
        self,
        commande,
        succes=("ERPLibre Home installed. Log out and back in to load the extension."),
        echec="ERPLibre Home installation failed, see the output above.",
        annoncee=False,
    ):
        """Lance `commande`, l'installateur et ses options, et en résume
        l'issue sur une ligne ; `succes` et `echec` sont les clés de
        traduction de la ligne d'un code 0 et d'un code d'échec.

        La commande s'affiche une seule fois : par l'annonce du lanceur,
        ou, quand `annoncee` est vrai, par l'appelant qui l'a déjà montrée
        dans sa question de confirmation ; le lanceur ne l'annonce alors
        pas. Le récapitulatif du lanceur ne la répète jamais : la ligne
        d'issue ferme l'affichage.

        L'installateur tourne en direct et hors du venv ERPLibre : la base
        n'a pas de venv, et le niveau Stream Deck crée le sien,
        .venv.streamdeck. exec_command_live fusionne stdout et stderr et en
        retient les lignes ; la ligne « UNSUPPORTED: » y est cherchée, pour
        qu'un code 2 se résume par sa raison et non par un code d'erreur nu.
        Rend False.
        """
        status, lignes = self.execute.exec_command_live(
            commande,
            source_erplibre=False,
            return_status_and_output=True,
            announce=not annoncee,
            recap=False,
        )
        if status == self._ERPLIBRE_HOME_UNSUPPORTED:
            prefixe = "UNSUPPORTED:"
            raison = next(
                (
                    ligne.strip()[len(prefixe) :].strip()
                    for ligne in lignes
                    if ligne.strip().startswith(prefixe)
                ),
                "",
            )
            if not raison:
                raison = t("no reason reported by the installer")
            print(f"⛔ {t('ERPLibre Home not supported on this system:')} {raison}")
        elif status:
            print("❌ " + t(echec))
        else:
            print("✅ " + t(succes))
        return False

    # ---------------------------------------------------------------- #
    # Déploiement : catalogue (pur) -> collecte (CLI ou TUI) -> exécution
    # ---------------------------------------------------------------- #

    def _deploy_asterisk_server(self):
        """Installe un serveur VoIP Asterisk, nu et durci.

        Les lignes sont demandees ici plutot que laissees pour plus tard :
        sans elles le serveur s'installe mais ne peut appeler personne, et on
        decouvre la moitie de la configuration au premier essai rate.

        Plusieurs lignes sont acceptees, pour la redondance ou pour router
        selon le cout. Le CHOIX de la ligne pour un appel donne appartient a
        Odoo et non au plan de numerotation : lui seul sait ce que coute
        chaque ligne, laquelle est en alerte, et quelles minutes sont deja
        incluses.

        Les mots de passe passent par l'environnement du sous-processus et ne
        sont ni affiches ni journalises. Ils finissent dans
        /etc/erplibre/asterisk.env en 0600, jamais dans la base de donnees :
        le module est publie sous AGPL-3 et son code ne peut porter aucun
        secret.
        """
        import getpass

        print(f"\n{t('Deploy a hardened Asterisk VoIP server (no FreePBX)')}")
        print(
            t(
                "No web admin panel is installed: it is the main attack surface"
                " of a PBX. Anonymous SIP is refused and the dial plan accepts"
                " North American numbers only."
            )
        )

        script_path = os.path.realpath(
            os.path.join(
                os.path.dirname(os.path.abspath(__file__)),
                "..",
                "install",
                "install_asterisk.sh",
            )
        )
        if not os.path.isfile(script_path):
            print(f"{t('Asterisk install script not found: ')}{script_path}")
            return

        # Plusieurs lignes : redondance, ou routage selon le cout. On les
        # saisit une a une jusqu'a une entree vide plutot que de demander une
        # chaine a separateurs, ou une faute de frappe se voit mal.
        lignes = []
        while True:
            rang = len(lignes) + 1
            hote = input(t("SIP trunk host #%s (blank to finish): ") % rang).strip()
            if not hote:
                break
            nom = (
                input(t("Line name (default: line%s): ") % rang).strip()
                or f"line{rang}"
            )
            util = input(t("SIP trunk username: ")).strip()
            # getpass et non input : le mot de passe ne doit rester ni a
            # l'ecran ni dans l'historique du terminal.
            mdp = getpass.getpass(t("SIP trunk password: "))
            if not util or not mdp:
                print(t("Username and password are both required."))
                continue
            if any(c in nom + hote + util for c in "|;"):
                # Ces deux caracteres separent les champs : les laisser
                # passer produirait une configuration silencieusement fausse.
                print(t("The characters | and ; are not allowed here."))
                continue
            lignes.append((nom, hote, util, mdp))

        if not lignes:
            print(
                t(
                    "No trunk: the server will install but cannot call out."
                    " That is deliberate — a mute PBX beats an open one."
                )
            )
        else:
            print(t("Lines to configure: %s") % ", ".join(n for n, _, _, _ in lignes))

        # Les mots de passe voyagent par l'environnement du sous-processus,
        # jamais dans la commande : elle est affichee, journalisee, et reste
        # visible dans la liste des processus le temps de l'installation.
        trunks = ";".join(f"{n}|{h}|{u}|{m}" for n, h, u, m in lignes)
        cmd = f"sudo -E bash {script_path}"
        print(f"\n{t('Will execute:')} {cmd}\n")
        precedent = os.environ.get("AST_TRUNKS")
        try:
            if trunks:
                os.environ["AST_TRUNKS"] = trunks
            self.execute.exec_command_live(cmd, source_erplibre=False)
        except Exception as e:
            print(f"{t('Error installing Asterisk: ')}{e}")
        finally:
            if precedent is None:
                os.environ.pop("AST_TRUNKS", None)
            else:
                os.environ["AST_TRUNKS"] = precedent

    def _deploy_map_server(self):
        """Installe le serveur de cartes (tuiles PMTiles, style, OSRM en option).

        Les réponses deviennent les variables MAP_* que lit
        install_map_server.sh. L'application n'accepte que des sources
        https : sans certificat, le script suppose un mandataire TLS en
        amont (MAP_BEHIND_PROXY=1).
        """
        print(f"\n{t('Deploy a map server (tiles, style, optional OSRM routing)')}")
        pbf_url = input(t("Region extract URL (.osm.pbf): ")).strip()
        if not pbf_url:
            print(t("An extract URL is required."))
            return
        name = input(t("Map name (default: region): ")).strip() or "region"
        base_url = input(t("Public https base URL: ")).strip()
        port = input(t("Server port (default: 8443): ")).strip() or "8443"
        cert = input(
            t("TLS certificate file (empty: behind a TLS reverse proxy): ")
        ).strip()
        env = {
            "MAP_PBF_URL": pbf_url,
            "MAP_NAME": name,
            "MAP_BASE_URL": base_url,
            "MAP_PORT": port,
        }
        if cert:
            env["MAP_CERT_FILE"] = cert
            env["MAP_KEY_FILE"] = input(t("TLS private key file: ")).strip()
        else:
            env["MAP_BEHIND_PROXY"] = "1"
        osrm = input(t("Install OSRM routing (y/N): ")).strip().lower()
        env["MAP_WITH_OSRM"] = "1" if osrm in ("y", "o", "yes", "oui") else "0"
        if env["MAP_WITH_OSRM"] == "1":
            print(t("Each OSRM profile holds its own routing data in memory."))
            # Le script refuse un profil inconnu : pas de validation ici.
            profils = input(
                t(
                    "OSRM profiles among car, bicycle, foot"
                    " (default: car bicycle foot): "
                )
            )
            env["OSRM_PROFILES"] = " ".join(profils.split()) or "car bicycle foot"

        script_path = os.path.realpath(
            os.path.join(
                os.path.dirname(os.path.abspath(__file__)),
                "..",
                "install",
                "install_map_server.sh",
            )
        )
        if not os.path.isfile(script_path):
            print(f"{t('Map server install script not found: ')}{script_path}")
            return

        variables = " ".join(f"{k}={shlex.quote(v)}" for k, v in env.items())
        cmd = f"sudo {variables} bash {shlex.quote(script_path)}"
        print(f"\n{t('Installing map server (requires sudo)...')}")
        print(f"{t('Will execute:')} {cmd}\n")
        try:
            self.execute.exec_command_live(cmd, source_erplibre=False)
            print(f"\n{t('Map server installed successfully!')}")
        except Exception as e:
            print(f"{t('Error installing map server: ')}{e}")

    def _deploy_qemu_cache(self):
        """Pose le miroir de téléchargement partagé par les VM QEMU de l'hôte.

        Idempotente : l'installateur recompile, réécrit l'unité et redémarre le
        service, qu'il existe déjà ou non.

        Ce que l'entrée ANNONCE avant de demander sudo, et pourquoi : elle fait
        écrire des règles sur le pont de l'hôte. Une règle trop large y prive la
        machine de son propre réseau, et l'invite de sudo tombe entre deux
        lignes de journal sans dire ce qu'elle sert à faire."""
        print(
            f"\n{t('Install the download cache shared by the QEMU VMs of this host')}"
        )

        http_port = (
            input(t("HTTP port of the cache (default: 8898): ")).strip() or "8898"
        )
        tls_port = input(t("TLS port of the cache (default: 8899): ")).strip() or "8899"
        cache_dir = (
            input(
                t("Cache directory (default: /var/cache/erplibre_go_qemu_cache): ")
            ).strip()
            or "/var/cache/erplibre_go_qemu_cache"
        )

        script_path = os.path.realpath(
            os.path.join(
                os.path.dirname(os.path.abspath(__file__)),
                "..",
                "install",
                "install_qemu_cache.sh",
            )
        )
        if not os.path.isfile(script_path):
            print(f"{t('QEMU cache install script not found: ')}{script_path}")
            return

        print(f"\n{t('Will write network rules on the host bridge:')}")
        print(f"  {t('Only what leaves the VM subnet is redirected')}")
        print(f"  {t('The rules exist only while the service runs')}")
        if not shutil.which("go"):
            print(f"  {t('Go is absent; the installer lays it down')}")
        print(f"  {t('No eviction is written: this cache never shrinks by itself')}")

        cmd = (
            f"sudo EL_HTTP_PORT={http_port}"
            f" EL_TLS_PORT={tls_port}"
            f" EL_CACHE_DIR={cache_dir}"
            f" EL_LANG={get_lang()}"
            f" bash {script_path}"
        )
        print(f"\n{t('Will execute:')} {cmd}\n")
        if not click.confirm(t("Install the QEMU download cache?")):
            return

        print(f"\n{t('Installing the QEMU download cache (requires sudo)...')}")
        try:
            code = self.execute.exec_command_live(cmd, source_erplibre=False)
        except Exception as e:
            print(f"{t('The cache install failed, nothing is started')} : {e}")
            return
        # Le CODE de sortie, et pas seulement l'absence d'exception. Un
        # installateur qui meurt — réseau libvirt absent, compilation qui
        # cède — rend un code non nul sans rien lever, et l'entrée annonçait
        # « installé et démarré » au-dessus de son propre message d'erreur.
        # Rien n'est plus coûteux qu'un succès annoncé à tort : on cherche
        # ensuite la panne partout sauf là où elle est.
        if code:
            print(f"\n  ✗ {t('The cache install failed, nothing is started')}")
            print(f"    {t('Read the error above, fix it, and run entry 1.')}")
            return
        print(f"\n{t('QEMU download cache installed and started')}")
        print(
            f"{t('Certificate authority a VM must trust: ')}"
            "/var/lib/erplibre_go_qemu_cache/ca.crt"
        )

    @staticmethod
    def _ssh_config_hosts():
        """Noms d'hôtes déclarés dans ~/.ssh/config, dans l'ordre du fichier.

        Une ligne « Host » peut porter plusieurs noms : on les rend tous.
        Ce qui compte comme un nom de machine est tranché par
        `ssh_config.declared_names`, en un seul endroit pour les trois
        lecteurs de ce fichier — la casse du mot-clé, la tabulation qui
        sépare et le motif nié s'y décidaient autrement dans chacun.

        La lecture ne suit PAS `Include` : un alias déclaré dans un fichier
        inclus reste invisible ici, alors même que `ssh -G` le résoudrait. La
        source est donc incomplète sans être fausse."""
        path = os.path.expanduser("~/.ssh/config")
        names = []
        try:
            with open(path, encoding="utf-8") as fh:
                for line in fh:
                    for name in ssh_config.declared_names(line) or ():
                        if name not in names:
                            names.append(name)
        except OSError:
            pass
        return names

    @classmethod
    def _ssh_config_block(cls, name):
        """Le bloc « Host … » qui déclare `name`, ou {}.

        Rend ses noms ET ses directives : savoir qu'un nom est pris ne suffit
        pas, il faut savoir PAR QUI. Le ProxyJump distingue notre propre
        entrée — celle d'une VM derrière tel hôte — de celle d'une machine
        qui se trouve porter le même nom.

        {"names": [...], "proxyjump": "...", "hostname": "..."}."""
        path = os.path.expanduser("~/.ssh/config")
        try:
            with open(path, encoding="utf-8") as fh:
                contenu = fh.read()
        except OSError:
            return {}
        bloc = None
        for line in contenu.splitlines():
            if re.match(r"^[ \t]*Host[ \t]+", line):
                if bloc is not None:
                    return bloc
                noms = line.split()[1:]
                bloc = {"names": noms} if name in noms else None
                continue
            if bloc is None:
                continue
            # Une ligne non indentée et non vide clôt le bloc.
            if line.strip() and not line[:1].isspace():
                return bloc
            mots = line.split()
            if len(mots) >= 2 and mots[0].lower() in ("proxyjump", "hostname"):
                bloc[mots[0].lower()] = mots[1]
        return bloc or {}

    @classmethod
    def _ssh_jump_depth(cls, cible, maxi=12):
        """Nombre de rebonds pour joindre `cible`, en suivant la chaîne.

        C'est la mesure de PROFONDEUR d'un hôte imbriqué, et la seule dont on
        dispose de l'extérieur. Elle est exacte pour les hôtes que cet outil
        déploie : c'est lui qui écrit ces entrées, un ProxyJump par étage.

        `maxi` borne le parcours : une boucle dans ~/.ssh/config — A qui
        rebondit par B qui rebondit par A — tournerait sinon sans fin.
        """
        vus, sauts = set(), 0
        courant = cible
        while sauts < maxi:
            bloc = cls._ssh_config_block(courant)
            saut = (bloc or {}).get("proxyjump")
            if not saut or saut in vus:
                break
            vus.add(saut)
            courant = saut
            sauts += 1
        return sauts

    @staticmethod
    def _ssh_config_user(host):
        """`User` déclaré pour cet hôte dans ~/.ssh/config, ou "".

        On suit la règle d'OpenSSH : le PREMIER `User` rencontré parmi les
        blocs qui correspondent l'emporte, motifs (`Host *`) compris. Sans
        déclaration on renvoie "" — il n'y a alors rien à copier, et
        l'appelant garde son défaut plutôt que d'inventer le nom de session
        locale."""
        import fnmatch

        path = os.path.expanduser("~/.ssh/config")
        matching = False
        try:
            with open(path, encoding="utf-8") as fh:
                for line in fh:
                    stripped = line.strip()
                    if re.match(r"^Host[ \t]+", stripped):
                        matching = any(
                            fnmatch.fnmatch(host, pattern)
                            for pattern in stripped.split()[1:]
                        )
                        continue
                    if matching:
                        found = re.match(r"^User[ \t]+(\S+)", stripped, re.IGNORECASE)
                        if found:
                            return found.group(1)
        except OSError:
            pass
        return ""

    def _first_free_port(self, debut, essais=20):
        """Le premier port libre en local parmi `essais` à partir de
        `debut`, ou None s'ils sont tous pris."""
        for port in range(debut, min(debut + essais, 65536)):
            if self._port_is_free(port):
                return port
        return None

    @staticmethod
    def _port_is_free(port):
        """Vrai si rien n'écoute sur ce port en local."""
        import socket

        with socket.socket() as sock:
            sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
            try:
                sock.bind(("127.0.0.1", int(port)))
                return True
            except OSError:
                return False

    @staticmethod
    def _remote_port_open(host, port):
        """Quelqu'un écoute-t-il sur ce port DEPUIS l'hôte distant ?

        True / False / None quand on n'a pas pu conclure (hôte injoignable,
        pas de bash). On teste une vraie connexion TCP vers « localhost » et
        non la table d'écoute : c'est exactement ce que fera le tunnel, y
        compris le choix IPv4/IPv6 de la résolution.
        """
        probe = f"exec 3<>/dev/tcp/localhost/{int(port)} && echo OPEN || echo CLOSED"
        try:
            res = subprocess.run(
                [
                    "ssh",
                    "-o",
                    "BatchMode=yes",
                    "-o",
                    "ConnectTimeout=10",
                    host,
                    f"bash -c {shlex.quote(probe)} 2>/dev/null",
                ],
                capture_output=True,
                text=True,
                timeout=45,
            )
        except (OSError, subprocess.SubprocessError):
            return None
        out = res.stdout.strip()
        if "OPEN" in out:
            return True
        if "CLOSED" in out:
            return False
        return None

    def _deploy_port_forward(self):
        """Ouvre un tunnel SSH pour joindre un service distant depuis le
        navigateur local.

        Le port distant est vu DEPUIS la machine cible : « -L
        local:localhost:distant ». Un rebond éventuel n'a pas à être indiqué —
        le ProxyJump du bloc ~/.ssh/config s'applique tout seul, ce qui rend
        joignable une VM imbriquée sans route directe."""
        print(f"\n🔌 {t('SSH port forwarding')}")
        hosts = self._ssh_config_hosts()
        if hosts:
            for i, name in enumerate(hosts, 1):
                print(f"  [{i}] {name}")
        host = input(f"{t('Host (number or name):')} ").strip()
        if not host:
            print(t("Cancelled."))
            return
        if host.isdigit() and 1 <= int(host) <= len(hosts):
            host = hosts[int(host) - 1]

        raw = input(f"{t('Remote port (default:')} 8069): ").strip()
        remote = raw if raw.isdigit() else "8069"
        raw = input(f"{t('Local port (default:')} {remote}): ").strip()
        local = raw if raw.isdigit() else remote

        # Sonde AVANT d'ouvrir : sans elle, un service arrêté à l'autre bout
        # ne se manifeste que par un mur de « channel N: open failed » à
        # chaque requête du navigateur, qui ne dit pas d'où vient le refus.
        print(f"  {t('Checking the remote port...')}")
        listening = self._remote_port_open(host, remote)
        if listening is False:
            print(f"  ⚠ {t('Nothing is listening on port')} {remote} {t('of')} {host}")
            print(f"    {t('Start the service there, or continue anyway.')}")
            if not self._is_yes(input(t("Continue anyway? (y/N): "))):
                return
        elif listening is None:
            print(f"  ℹ️  {t('Could not probe the remote port; going on.')}")

        if not self._port_is_free(local):
            print(f"  ⚠ {t('Local port already in use:')} {local}")
            if not self._is_yes(input(t("Try anyway? (y/N): "))):
                return
        if local != remote:
            # Odoo redirige d'après web.base.url : un port local différent
            # renvoie le navigateur vers une adresse qui n'existe pas chez lui.
            print(f"  ⚠ {t('Local port differs from the remote one.')}")
            print(f"    {t('Odoo redirects using web.base.url; check it')}")
            print(f"    {t('matches http://localhost:')}{local}")

        cmd = f"ssh -N -L {local}:localhost:{remote} {shlex.quote(host)}"
        print(f"\n  🌐 http://localhost:{local}")
        print(f"  {t('Will execute:')} {cmd}")
        print(f"  {t('Ctrl+C closes the tunnel.')}\n")
        try:
            self.execute.exec_command_live(cmd, source_erplibre=False)
        except KeyboardInterrupt:
            pass
        print(f"\n  {t('Tunnel closed.')}")

    # sshfs lit « a+b » comme un CHAÎNAGE d'hôtes — « ssh a, puis ssh b depuis
    # a » — et ne consulte donc PAS ~/.ssh/config pour l'alias entier. Or c'est
    # todo.py qui nomme les VM découvertes « jump+domaine » (voir la marche
    # SSH) : ce sont les alias les plus utiles, et les seuls que sshfs échoue à
    # monter tel quel : le montage échoue, la seconde moitié du nom étant un
    # domaine libvirt et non un alias SSH du rebond.
    SSHFS_CHAIN_SEP = "+"

    # Options à rendre à sshfs quand on contourne l'alias : exactement celles
    # que todo.py écrit dans l'entrée qu'il génère. Sans elles, une VM dont la
    # clé d'hôte a changé — IP DHCP réutilisée — ferait échouer le montage.
    SSH_FORWARD_OPTS = (
        ("port", "Port"),
        ("proxyjump", "ProxyJump"),
        ("identityfile", "IdentityFile"),
        ("identitiesonly", "IdentitiesOnly"),
        ("stricthostkeychecking", "StrictHostKeyChecking"),
        ("userknownhostsfile", "UserKnownHostsFile"),
    )

    # Ce que dit stderr, et ce qu'il faut aller corriger. L'ordre compte : le
    # premier motif trouvé gagne.
    SSH_FAILURE_HINTS = (
        ("could not resolve hostname", "unknown host name: check HostName"),
        ("name or service not known", "unknown host name: check HostName"),
        ("connection timed out", "no answer: is the server up and reachable?"),
        ("operation timed out", "no answer: is the server up and reachable?"),
        ("no route to host", "no route: check the network or the ProxyJump"),
        ("connection refused", "nothing listening on the SSH port"),
        ("permission denied", "authentication refused: check User and key"),
        ("host key verification failed", "host key changed for this address"),
    )

    @staticmethod
    def _ssh_config_entries(path):
        """[(alias, {hostname, user})] de ~/.ssh/config, dans l'ordre du fichier.

        Pendant de `_ssh_config_hosts`, qui ne rend que les NOMS : ici le menu
        de montage a besoin d'afficher aussi l'adresse et l'utilisateur.

        « Host a b » déclare DEUX alias pour la même machine — c'est ce que
        todo.py écrit lui-même quand une VM porte plusieurs noms. Les prendre
        pour un seul nom donnait un alias « a b », que sshfs ne peut pas
        monter. Ce qui compte comme un nom de machine est tranché par
        `ssh_config.declared_names`, partagé avec les deux autres lecteurs.
        """
        hosts = []
        noms = []
        info = {}

        def clore():
            for nom in noms:
                hosts.append((nom, dict(info)))

        try:
            with open(path, encoding="utf-8", errors="replace") as fh:
                lignes = fh.readlines()
        except OSError:
            return []
        for ligne in lignes:
            ligne = ligne.strip()
            declares = ssh_config.declared_names(ligne)
            if declares is not None:
                clore()
                noms = declares
                info = {}
            elif noms:
                paire = ligne.split(None, 1)
                if len(paire) == 2 and paire[0].lower() in (
                    "hostname",
                    "user",
                ):
                    info[paire[0].lower()] = paire[1].strip()
        clore()
        return hosts

    @staticmethod
    def _ssh_resolve_all(alias):
        """Configuration RÉSOLUE de l'alias, TOUTES ses valeurs (ssh -G).

        Rend {mot-clé en minuscules: [valeurs, dans l'ordre de la sortie]},
        et {} quand ssh ne répond pas, expire ou refuse l'alias.

        On délègue à ssh au lieu de relire le fichier : lui seul connaît les
        Include, les Match, l'ordre des motifs et ses propres défauts.

        Les LISTES sont ce qui sépare ce lecteur de `_ssh_resolve`. Plusieurs
        mots-clés de ssh_config se répètent légitimement : `identityfile`
        déclare plusieurs clés, `localforward` plusieurs tunnels. Une seule
        valeur par mot-clé fait disparaître tout ce qui suit la première, et
        un hôte qui ouvre trois tunnels n'en annonce alors qu'un.
        """
        try:
            res = subprocess.run(
                ["ssh", "-G", alias],
                capture_output=True,
                text=True,
                timeout=15,
                env=TODO._qemu_c_env(),
            )
        except (OSError, subprocess.SubprocessError):
            return {}
        if res.returncode != 0:
            return {}
        out = {}
        for ligne in res.stdout.splitlines():
            cle, _, val = ligne.strip().partition(" ")
            if cle and val:
                out.setdefault(cle.lower(), []).append(val)
        return out

    @staticmethod
    def _ssh_resolve(alias):
        """Configuration résolue de l'alias, UNE valeur par mot-clé.

        La PREMIÈRE gagne, et c'est ce qu'attendent ses lecteurs : devant un
        `identityfile` répété, la première entrée est celle que ssh présente
        en premier. Ce qui a besoin des répétitions appelle
        `_ssh_resolve_all`, dont cette vue n'est que le premier élément.
        """
        return {
            cle: valeurs[0] for cle, valeurs in TODO._ssh_resolve_all(alias).items()
        }

    def _sshfs_command(self, alias, mount_point, resolved=None):
        """(commande sshfs, alias contourné ?) pour monter cet alias.

        Sans « + » dans le nom, on laisse sshfs faire : c'est ssh qui lit la
        config, et rien ne vaut mieux. Avec un « + », on résout l'alias
        soi-même et on rend à sshfs une cible qu'il ne peut plus mal lire.
        """
        base = "sshfs -o follow_symlinks"
        if self.SSHFS_CHAIN_SEP not in alias:
            return f"{base} {alias}:/ {mount_point}", False
        cfg = resolved if resolved is not None else self._ssh_resolve(alias)
        host = cfg.get("hostname")
        # Un hostname qui contient encore un « + » ne réglerait rien, et un
        # alias non résolu vaut mieux qu'une cible inventée.
        if not host or self.SSHFS_CHAIN_SEP in host:
            return f"{base} {alias}:/ {mount_point}", False
        opts = []
        for cle, nom in self.SSH_FORWARD_OPTS:
            val = cfg.get(cle)
            if val and val.lower() != "none":
                opts.append(f"-o {nom}={val}")
        user = cfg.get("user")
        cible = f"{user}@{host}" if user else host
        pieces = [base] + opts + [f"{cible}:/", mount_point]
        return " ".join(pieces), True

    @classmethod
    def _ssh_failure_hint(cls, stderr):
        """Première ligne utile de stderr, et ce qu'elle désigne."""
        texte = (stderr or "").lower()
        for motif, indice in cls.SSH_FAILURE_HINTS:
            if motif in texte:
                return indice
        return ""

    @staticmethod
    def _ssh_probe(alias, timeout=8):
        """(code, stderr) d'un « ssh <alias> true » sans invite de mot de passe.

        BatchMode : une invite bloquerait le menu. Un refus d'authentification
        se distingue donc d'un hôte injoignable, et le diagnostic le dit.
        """
        try:
            res = subprocess.run(
                [
                    "ssh",
                    "-o",
                    "BatchMode=yes",
                    "-o",
                    f"ConnectTimeout={timeout}",
                    alias,
                    "true",
                ],
                capture_output=True,
                text=True,
                timeout=timeout + 12,
                env=TODO._qemu_c_env(),
            )
        except subprocess.TimeoutExpired:
            return 255, "Connection timed out"
        except (OSError, subprocess.SubprocessError) as exc:
            return 255, str(exc)
        return res.returncode, res.stderr.strip()

    def _sshfs_diagnose(self, alias, mount_point, bypassed):
        """Dit POURQUOI le montage a échoué, et où aller corriger.

        Le message est ciblé, pas une liste de causes possibles : on interroge
        ssh, et selon qu'il passe ou non, le fautif n'est pas le même.
        """
        print(f"\n  ⚠ {t('sshfs mount failed.')}")
        if not alias:
            print(f"  → {t('Check the SSH host and that the server is up.')}")
            return
        print(f"  {t('Checking SSH access…')} ({alias})")
        code, err = self._ssh_probe(alias)
        if code == 0:
            print(f"  ✓ {t('SSH reaches this host: ~/.ssh/config is fine.')}")
            if not bypassed and self.SSHFS_CHAIN_SEP in alias:
                print(f"  → {t('sshfs reads the « + » as host chaining.')}")
                cmd, ok = self._sshfs_command(alias, mount_point)
                if ok:
                    print(f"  → {t('Run this instead:')}")
                    print(f"    {cmd}")
                else:
                    # Annoncer une commande puis n'en donner aucune serait
                    # pire que se taire : on dit ce qui manque.
                    print(f"  → {t('ssh -G resolved nothing: check ~/.ssh/config.')}")
            else:
                print(f"  → {t('Is sshfs (and fuse) installed here?')}")
            return
        indice = self._ssh_failure_hint(err)
        if indice:
            print(f"  ✗ {t('SSH fails too:')} {t(indice)}")
        else:
            print(f"  ✗ {t('SSH fails too:')} {err.splitlines()[0] if err else code}")
        print(f"  → {t('Update ~/.ssh/config, or check the server is up.')}")

    def _ask_ssh_target(self):
        """Demande OÙ se connecter, à la main ou depuis ~/.ssh/config.

        Rend (cible, utilisateur, hôte, nom, depuis_config), ou None si l'on
        renonce. La CIBLE est ce qu'on passe à ssh : l'alias quand il vient du
        fichier de configuration, pour que son User et son ProxyJump
        s'appliquent — un « user@hôte » écrit à la main les perdrait, et une VM
        imbriquée sans route directe deviendrait injoignable.

        DEPUIS_CONFIG distingue les deux, que le nom seul ne sépare pas :
        l'appelant n'interroge ~/.ssh/config que pour une adresse qui en vient.

        ~/.ssh/config est le choix par défaut dès qu'il déclare un hôte. Sans
        hôte déclaré — fichier absent compris —, la question n'a qu'une
        réponse et n'est pas posée : on passe droit à la saisie.
        """
        entries = self._ssh_config_entries(os.path.expanduser("~/.ssh/config"))
        if not entries:
            print(f"\n{t('No SSH hosts found in ~/.ssh/config')}")
            return self._ask_ssh_target_manual(entries)

        print(f"\n{t('SSH address input method')}")
        print(f"[1] {t('Manual entry')}")
        print(f"[2] {t('From ~/.ssh/config')}")
        choice = input(t("Your choice (1/2, default 2): ")).strip()
        if choice == "1":
            return self._ask_ssh_target_manual(entries)
        if choice not in ("", "2"):
            print(t("Invalid selection!"))
            return None

        picked = self._pick_ssh_config_host(entries)
        if not picked:
            return None
        return self._ssh_target_from_alias(*picked)

    @staticmethod
    def _ssh_target_from_alias(alias, info):
        """Le quintuplet de `_ask_ssh_target` pour un alias de ~/.ssh/config.

        La cible est l'alias SEUL : ssh y lit l'utilisateur, le port et le
        ProxyJump du bloc."""
        import getpass

        hostname = info.get("hostname", alias)
        user = info.get("user", getpass.getuser())
        return alias, user, hostname, alias, True

    @staticmethod
    def _pick_ssh_config_host(entries, indent=""):
        """Fait choisir un hôte parmi `entries` de `_ssh_config_entries`.

        Chaque ligne montre l'alias, son adresse quand elle diffère, et son
        utilisateur. Rend (alias, info), ou None sur une saisie hors liste.
        """
        print()
        for i, (host, info) in enumerate(entries, 1):
            hn = info.get("hostname", host)
            u = info.get("user", "")
            desc = host + (f" ({hn})" if hn != host else "")
            print(f"{indent}[{i}] {desc}{f' [{u}]' if u else ''}")
        sel = input(t("Select SSH host number: ")).strip()
        if not sel.isdigit() or not 1 <= int(sel) <= len(entries):
            print(t("Invalid selection!"))
            return None
        return entries[int(sel) - 1]

    def _ask_ssh_target_manual(self, entries):
        """Saisie libre « utilisateur@hôte », puis offre de l'ajouter à
        ~/.ssh/config.

        Un alias déjà déclaré reste un alias, seul ou précédé d'un
        utilisateur : la cible garde son HostName et son ProxyJump, et rien
        n'est proposé à l'ajout — un second bloc pointerait sur le NOM de
        l'alias, que ssh ne repasse pas par les blocs Host. Ajoutée au
        fichier, une adresse revient sous son nouvel alias, comme si elle en
        avait été choisie.

        Utilisateur et hôte sont validés avant tout usage : écrits tels
        quels, un « HostName » vide ou à deux mots est une erreur de syntaxe
        qui fait refuser à ssh le fichier ENTIER, pour tous ses hôtes.
        """
        import getpass

        ssh_host = input(t("SSH host (e.g.: user@192.168.1.100): ")).strip()
        if not ssh_host:
            print(t("SSH host is required!"))
            return None
        known = dict(entries)
        if ssh_host in known:
            return self._ssh_target_from_alias(ssh_host, known[ssh_host])
        user, _, hostname = ssh_host.rpartition("@")
        user = user or getpass.getuser()
        if not hostname:
            print(t("SSH host is required!"))
            return None
        if not self._ssh_host_valid(hostname) or not self._SSH_USER_RE.match(user):
            print(f"{t('Invalid address:')} {ssh_host}")
            return None
        if hostname in known:
            # « utilisateur@alias » : ssh applique le bloc de l'alias et
            # n'en remplace que l'utilisateur. La cible est passée telle
            # quelle, d'où depuis_config faux.
            info = known[hostname]
            return (
                f"{user}@{hostname}",
                user,
                info.get("hostname", hostname),
                hostname,
                False,
            )
        alias = self._offer_ssh_config_entry(user, hostname)
        if alias:
            return alias, user, hostname, alias, True
        return f"{user}@{hostname}", user, hostname, hostname, False

    # Un alias ~/.ssh/config est un seul mot que ssh compare tel quel : les
    # jokers « * ? » et la négation « ! » en feraient un motif, et un blanc
    # deux alias.
    _SSH_ALIAS_RE = re.compile(r"^[A-Za-z0-9_][A-Za-z0-9._-]*$")
    # Nom de compte POSIX, « $ » final compris (comptes machine).
    _SSH_USER_RE = re.compile(r"^[A-Za-z0-9._][A-Za-z0-9._-]*\$?$")
    # Nom DNS : libellés séparés par des points, ni blanc ni « :port ».
    _SSH_HOSTNAME_RE = re.compile(
        r"^[A-Za-z0-9]([A-Za-z0-9-]*[A-Za-z0-9])?"
        r"(\.[A-Za-z0-9]([A-Za-z0-9-]*[A-Za-z0-9])?)*\.?$"
    )

    @classmethod
    def _ssh_host_valid(cls, hostname):
        """Vrai pour une IP (v4, v6 entre crochets ou non) ou un nom DNS.

        « hôte:port » est refusé : ssh lirait le tout comme un nom, et le
        port se donne ailleurs.
        """
        import ipaddress

        try:
            ipaddress.ip_address(hostname.strip("[]"))
            return True
        except ValueError:
            return bool(cls._SSH_HOSTNAME_RE.match(hostname))

    @staticmethod
    def _ssh_alias_suggestion(hostname, taken):
        """Alias proposé pour `hostname`, absent de `taken`.

        Le premier libellé d'un nom DNS (« srv » pour « srv.exemple.test »),
        « hote-<adresse> » pour une IP, dont les points et deux-points
        deviennent des tirets. Un nom pris reçoit le suffixe « -2 », « -3 »…
        """
        import ipaddress

        try:
            ipaddress.ip_address(hostname.strip("[]"))
            base = "hote-" + re.sub(r"[.:]+", "-", hostname.strip("[]"))
        except ValueError:
            base = hostname.split(".", 1)[0]
        base = re.sub(r"[^A-Za-z0-9._-]", "-", base).strip("-.") or "hote"
        alias, n = base, 2
        while alias in taken:
            alias, n = f"{base}-{n}", n + 1
        return alias

    def _ssh_alias_taken(self, alias, taken):
        """Vrai si `alias` est déjà déclaré, aux yeux de ssh lui-même.

        `taken` vient de la lecture du fichier, qui ne voit ni les Include,
        ni « Host=nom », ni les noms entre guillemets. ssh -G les voit : un
        nom qu'aucun bloc ne connaît se résout en lui-même, un nom déclaré
        se résout vers son HostName. Sans ssh, la lecture du fichier reste
        le seul avis.
        """
        if alias in taken:
            return True
        resolu = self._ssh_resolve(alias).get("hostname", "")
        return bool(resolu) and resolu.lower() != alias.lower()

    def _offer_ssh_config_entry(self, user, hostname):
        """Propose d'ajouter « utilisateur@hôte » à ~/.ssh/config.

        Rend l'alias écrit, ou None si l'on décline ou si l'alias écrit ne
        mène pas à cette adresse ; l'appelant se rabat alors sur la cible
        tapée. Un alias déjà déclaré est refusé plutôt que remplacé :
        `_write_ssh_config_entry` réécrit le bloc du même nom, et celui-ci
        appartient à quelqu'un d'autre. Le bloc est montré AVANT d'être
        écrit, et garde la vérification de la clé d'hôte : une adresse tapée
        à la main n'est pas une VM jetable.

        Un bloc plus haut dans le fichier — « Host * » qui fixe un User —
        l'emporte sur celui qu'on ajoute en fin de fichier : ssh retient la
        première valeur lue. ssh -G le révèle après écriture.
        """
        if not self._is_yes_default_yes(
            input(t("Add this host to ~/.ssh/config? (Y/n): "))
        ):
            return None
        try:
            taken = set(self._ssh_config_hosts())
        except ValueError:
            # UnicodeDecodeError : la réécriture passerait par la même
            # lecture stricte, et un fichier qu'on ne sait pas relire ne se
            # réécrit pas.
            print(f"  ⚠ {t('~/.ssh/config is not UTF-8: nothing added.')}")
            return None
        default = self._ssh_alias_suggestion(hostname, taken)
        while self._ssh_alias_taken(default, taken):
            taken.add(default)
            default = self._ssh_alias_suggestion(hostname, taken)
        while True:
            alias = (
                input(f"{t('Name for ~/.ssh/config')} ({default}): ").strip() or default
            )
            if not self._SSH_ALIAS_RE.match(alias):
                print(f"  ⚠ {t('Invalid name: one word, letters, digits, . _ -')}")
                continue
            if self._ssh_alias_taken(alias, taken):
                print(
                    f"  ⚠ {t('Name already in ~/.ssh/config, pick another:')} {alias}"
                )
                continue
            break
        print(f"  {t('Will add to ~/.ssh/config:')}")
        print(f"    Host {alias}")
        print(f"        HostName {hostname}")
        print(f"        User {user}")
        self._write_ssh_config_entry(alias, user, hostname, trust_any_host_key=False)
        resolu = self._ssh_resolve(alias)
        if resolu and (
            resolu.get("user") != user
            or resolu.get("hostname", "").lower() != hostname.lower()
        ):
            print(
                f"  ⚠ {t('An earlier block of ~/.ssh/config overrides it:')}"
                f" {resolu.get('user', '?')}@{resolu.get('hostname', '?')}"
            )
            print(f"    {t('Connecting to the typed address instead.')}")
            return None
        return alias

    def _deploy_socks_proxy(self):
        """Ouvre un proxy SOCKS qui fait sortir le navigateur PAR la machine
        distante.

        « -D » n'ouvre pas un tunnel vers UN service, comme « -L », mais un
        relais SOCKS : le navigateur y envoie n'importe quelle destination, et
        c'est la machine distante qui l'atteint. De quoi lire une interface
        qui n'écoute que sur sa boucle locale, ou joindre un hôte de son
        réseau sans route depuis ici.

        « -N » n'ouvre aucun shell — rien à exécuter là-bas —, et « -C »
        comprime, ce qui se sent sur une liaison lente.
        """
        print(f"\n🧦 {t('SOCKS proxy over SSH')}")
        choisi = self._ask_ssh_target()
        if not choisi:
            return
        cible = choisi[0]

        # Le défaut proposé est déjà libre : un autre relais — un premier
        # proxy SOCKS, un client Tor — tient souvent 1080.
        defaut = self._first_free_port(1080) or 1080
        raw = input(f"{t('SOCKS port (default:')} {defaut}): ").strip()
        port = int(raw) if raw.isdigit() else defaut

        if not self._port_is_free(port):
            # Le relais n'a pas de port imposé : le navigateur prend celui
            # que le mode d'emploi lui donne. Le suivant libre vaut donc
            # mieux qu'une question.
            libre = self._first_free_port(port + 1)
            if libre:
                print(
                    f"  ⚠ {t('Local port already in use:')} {port}"
                    f" → {t('using port')} {libre}"
                )
                port = libre
            else:
                print(f"  ⚠ {t('Local port already in use:')} {port}")
                if not self._is_yes(input(t("Try anyway? (y/N): "))):
                    return

        cmd = f"ssh -D {port} -N -C {shlex.quote(cible)}"
        print(f"\n  {t('Will execute:')} {cmd}")
        # Le mode d'emploi passe AVANT : la commande ne rend la main qu'au
        # Ctrl+C, et c'est pendant qu'elle tourne qu'on règle le navigateur.
        self._print_socks_help(port)
        print(f"  {t('Ctrl+C closes the tunnel.')}\n")
        try:
            self.execute.exec_command_live(cmd, source_erplibre=False)
        except KeyboardInterrupt:
            pass
        print(f"\n  {t('Tunnel closed.')}")

    @staticmethod
    def _print_socks_help(port):
        """Le réglage du navigateur, qu'aucune commande ne fait à sa place."""
        # Les deux libellés qui portent des guillemets sortent de la
        # f-string : les y laisser en réutiliserait le délimiteur, ce que
        # Python n'accepte qu'à partir de 3.12.
        choix = t('then choose "Manual proxy configuration":')
        dns = t('Tick "Proxy DNS when using SOCKS v5"')
        print(f"\n  ── {t('Firefox configuration')} ──")
        print(f"  {t('Settings, then Network Settings and Settings...,')}")
        print(f"  {choix}\n")
        print(f"    {t('SOCKS host:')} 127.0.0.1, {t('port')} {port}")
        print(f"    {t('Tick SOCKS v5')}")
        print(f"    {dns}")
        print(f"\n  {t('Domain names are then resolved on the remote side,')}")
        print(f"  {t('which reaches internal names such as localhost, or')}")
        print(f"  {t('hosts of the remote network.')}\n")

    def _configure_sshfs(self):
        import re
        from datetime import datetime

        choisi = self._ask_ssh_target()
        if not choisi:
            return
        cible, user, hostname, ssh_name, depuis_config = choisi
        target = f"{cible}:/"

        safe_name = re.sub(r"[^a-zA-Z0-9_-]", "_", ssh_name)
        timestamp = datetime.now().strftime("%Y%m%d_%H%M%S")
        mount_point = f"/tmp/sshfs_{safe_name}_{timestamp}"
        os.makedirs(mount_point, exist_ok=True)

        # -o follow_symlinks : sshfs résout les liens symboliques CÔTÉ SERVEUR.
        # Indispensable pour les dépôts google-repo (ERPLibre) : leur .git est
        # une chaîne de symlinks relatifs profonds (.repo/projects -> project-
        # objects) que git ne peut pas traverser sur un montage sshfs par
        # défaut (« erreur à la lecture de .git » -> git status/commit KO).
        # L'alias vient de ~/.ssh/config : c'est lui qui peut porter un « + »,
        # et lui qu'on peut interroger en cas d'échec. Une saisie manuelle est
        # rendue telle quelle — si elle contient un « + », c'est un chaînage
        # demandé exprès.
        alias = ssh_name if depuis_config else ""
        if alias:
            cmd, bypassed = self._sshfs_command(alias, mount_point)
        else:
            cmd, bypassed = (
                f"sshfs -o follow_symlinks {target} {mount_point}",
                False,
            )
        print(f"{t('Mounting sshfs on: ')}{mount_point}")
        print(f"{t('Will execute:')} {cmd}")
        try:
            status = self.execute.exec_command_live(cmd, source_erplibre=False)
        except Exception as e:
            print(f"{t('Error mounting sshfs: ')}{e}")
            status = 1
        # Le reste ne s'affiche QUE si le montage a réussi : « Monté sur … »
        # après un code 1 envoyait chercher des fichiers dans un répertoire
        # vide, et faisait passer l'échec pour un détail.
        if status:
            self._sshfs_diagnose(alias, mount_point, bypassed)
            # Le point de montage n'a jamais servi : le laisser accumulerait
            # un répertoire vide dans /tmp à chaque tentative.
            try:
                os.rmdir(mount_point)
            except OSError:
                pass
            return
        print(f"{t('Mounted on: ')}{mount_point}")
        print("mount | grep sshfs")
        print(f"{t('To unmount: ')}fusermount -u {mount_point}")
        print(f"nautilus {mount_point}/home/{user}")

    def _get_ssh_params(self):
        """Prompt for SSH connection parameters. Returns dict or None on cancel."""
        host = click.prompt(
            t("Remote host (user@hostname or hostname): "), prompt_suffix=""
        ).strip()
        if not host:
            print(t("SSH host is required!"))
            return None
        user = (
            click.prompt(t("SSH user (default: erplibre): "), prompt_suffix="").strip()
            or "erplibre"
        )
        port = (
            click.prompt(t("SSH port (default: 22): "), prompt_suffix="").strip()
            or "22"
        )
        key = click.prompt(
            t("SSH key path (default: ~/.ssh/id_rsa, empty for none): "),
            prompt_suffix="",
        ).strip()
        path = (
            click.prompt(
                t("Remote path (default: ~/erplibre_deploy_2): "),
                prompt_suffix="",
            ).strip()
            or "~/erplibre_deploy_2"
        )
        return {
            "SSH_HOST": host,
            "SSH_USER": user,
            "SSH_PORT": port,
            "SSH_KEY": key,
            "SSH_PATH": path,
        }

    def _build_ssh_make_cmd(self, target, params, extra=None):
        """Build a make SSH command string from params dict."""
        parts = [f"make {target}"]
        for k, v in params.items():
            if v:
                parts.append(f'{k}="{v}"')
        if extra:
            for k, v in extra.items():
                if v:
                    parts.append(f'{k}="{v}"')
        return " ".join(parts)

    def _deploy_ssh_check(self):
        params = self._get_ssh_params()
        if not params:
            return
        cmd = self._build_ssh_make_cmd("ssh_check", params)
        print(f"{t('Will execute:')} {cmd}")
        self.execute.exec_command_live(
            cmd, source_erplibre=False, single_source_erplibre=True
        )

    def _deploy_ssh_push(self):
        params = self._get_ssh_params()
        if not params:
            return
        cmd = self._build_ssh_make_cmd("ssh_push", params)
        print(f"{t('Will execute:')} {cmd}")
        self.execute.exec_command_live(
            cmd, source_erplibre=False, single_source_erplibre=True
        )

    def _deploy_ssh_install(self):
        params = self._get_ssh_params()
        if not params:
            return
        cmd = self._build_ssh_make_cmd("ssh_install", params)
        print(f"{t('Will execute:')} {cmd}")
        self.execute.exec_command_live(
            cmd, source_erplibre=False, single_source_erplibre=True
        )

    def _deploy_ssh_run(self):
        params = self._get_ssh_params()
        if not params:
            return
        cmd = self._build_ssh_make_cmd("ssh_run", params)
        print(f"{t('Will execute:')} {cmd}")
        self.execute.exec_command_live(
            cmd, source_erplibre=False, single_source_erplibre=True
        )

    def _deploy_ssh_stop(self):
        params = self._get_ssh_params()
        if not params:
            return
        cmd = self._build_ssh_make_cmd("ssh_stop", params)
        print(f"{t('Will execute:')} {cmd}")
        self.execute.exec_command_live(
            cmd, source_erplibre=False, single_source_erplibre=True
        )

    def _deploy_ssh_restart(self):
        params = self._get_ssh_params()
        if not params:
            return
        cmd = self._build_ssh_make_cmd("ssh_restart", params)
        print(f"{t('Will execute:')} {cmd}")
        self.execute.exec_command_live(
            cmd, source_erplibre=False, single_source_erplibre=True
        )

    def _deploy_ssh_status(self):
        params = self._get_ssh_params()
        if not params:
            return
        cmd = self._build_ssh_make_cmd("ssh_status", params)
        print(f"{t('Will execute:')} {cmd}")
        self.execute.exec_command_live(
            cmd, source_erplibre=False, single_source_erplibre=True
        )

    def _deploy_ssh_logs(self):
        params = self._get_ssh_params()
        if not params:
            return
        cmd = self._build_ssh_make_cmd("ssh_logs", params)
        print(f"{t('Will execute:')} {cmd}")
        self.execute.exec_command_live(
            cmd, source_erplibre=False, single_source_erplibre=True
        )

    def _deploy_ssh_make(self):
        params = self._get_ssh_params()
        if not params:
            return
        target = click.prompt(
            t("Make target to run remotely: "), prompt_suffix=""
        ).strip()
        if not target:
            print(t("SSH host is required!"))
            return
        cmd = self._build_ssh_make_cmd("ssh_make", params, extra={"SSH_TARGET": target})
        print(f"{t('Will execute:')} {cmd}")
        self.execute.exec_command_live(
            cmd, source_erplibre=False, single_source_erplibre=True
        )

    def _deploy_ssh_install_systemd(self):
        params = self._get_ssh_params()
        if not params:
            return
        cmd = self._build_ssh_make_cmd("ssh_install_systemd", params)
        print(f"{t('Will execute:')} {cmd}")
        self.execute.exec_command_live(
            cmd, source_erplibre=False, single_source_erplibre=True
        )

    def _deploy_ssh_install_nginx(self):
        params = self._get_ssh_params()
        if not params:
            return
        domain = click.prompt(
            t("Domain name (e.g.: example.com): "), prompt_suffix=""
        ).strip()
        if not domain:
            print(t("SSH host is required!"))
            return
        email = click.prompt(
            t("Admin email for SSL certificate: "), prompt_suffix=""
        ).strip()
        cmd = self._build_ssh_make_cmd(
            "ssh_install_nginx",
            params,
            extra={"SSH_DOMAIN": domain, "SSH_ADMIN_EMAIL": email},
        )
        print(f"{t('Will execute:')} {cmd}")
        self.execute.exec_command_live(
            cmd, source_erplibre=False, single_source_erplibre=True
        )

    def prompt_execute_code(self):
        print(f"🤖 {t('What do you need for development?')}")
        #         help_info = """Commande :
        #         [1] Status Git local et distant
        #         [2] Démarrer le générateur de code
        #         [3] Format - Formatage automatique selon changement [ou manuelle]
        #         [4] Qualité - Qualité logiciel, détecter les fichiers qui manquent les licences AGPLv3
        #         [0] Retour
        # """
        #         help_info = """Commande :
        #         [1] Status Git local et distant
        #         [0] Retour
        # """

        choices = self.config_file.get_config("code_from_makefile")

        # « method » porte la destination dans l'entrée elle-même. Le rang
        # des entrées codées en dur dépend du nombre d'entrées venues de
        # todo.json : un rang calculé sur la taille de la liste tient tant
        # que rien ne s'insère, et désigne le voisin le jour où quelque chose
        # s'insère. Le formatage complet suit le formatage du code modifié,
        # que porte todo.json.
        choices.append(
            {
                "prompt_description": t(
                    "Format whole repositories of the local manifest"
                ),
                "method": "_code_format_depots",
            }
        )
        choices.append(
            {
                "prompt_description": t("Open SHELL"),
                "method": "open_shell_on_database",
            }
        )
        choices.append(
            {
                "prompt_description": t("Upgrade Module"),
                "method": "upgrade_module",
            }
        )
        choices.append(
            {
                "prompt_description": t("Debug"),
                "method": "debug_ide",
            }
        )
        # Déplacé depuis le menu Execute : mise à jour de tout le code source
        # de dev en staging (sous-menu de mise à jour).
        choices.append(
            {
                "prompt_description": t(
                    "Update - Update all developed staging source code"
                ),
                "method": "prompt_execute_update",
            }
        )

        help_info = self.fill_help_info(choices)

        while True:
            status = click.prompt(help_info)
            print()
            if status == "0":
                return False
            cmd_no_found = True
            try:
                int_cmd = int(status)
                if 0 < int_cmd <= len(choices):
                    cmd_no_found = False
                    instance = choices[int_cmd - 1]
                    method = instance.get("method")
                    if method:
                        getattr(self, method)()
                    else:
                        self.execute_from_configuration(instance)
            except ValueError:
                pass
            if cmd_no_found:
                print(t("Command not found !"))

    # Les hooks que le dépôt fournit. git saute silencieusement un hook qui
    # ne porte pas le bit d'exécution, d'où la vérification à l'installation.
    _GIT_HOOKS = ("commit-msg", "pre-commit")
    _GIT_HOOKS_PATH = os.path.join("script", "git", "hooks")

    def prompt_execute_git(self):
        print(f"🤖 {t('Git repositories and git tools!')}")
        choices = self._git_menu_choices(
            self.config_file.get_config("git_from_makefile")
        )
        self._lancer_par_methodes(choices, self.fill_help_info(choices))
        return False

    def prompt_execute_shell(self):
        print(f"🤖 {t('Shell tools!')}")
        choices = [
            {"section": t("Installation")},
            {
                "prompt_description": t("Install Starship on Shell"),
                "method": "_shell_install_starship",
            },
            {
                "prompt_description": t("Install Claude Code"),
                "method": "_shell_install_claude_code",
            },
            {
                "prompt_description": t("Install opencode"),
                "method": "_shell_install_opencode",
            },
        ]
        self._lancer_par_methodes(choices, self.fill_help_info(choices))
        return False

    def _lancer_par_methodes(self, choices, help_info):
        """Affiche `help_info` et lance l'entrée tapée de `choices` jusqu'à
        « 0 ». Le menu qui appelle calcule `help_info` lui-même : c'est lui
        l'écran, avec son étiquette de fil d'Ariane.

        Une entrée porte sa destination dans « method », ou vient de
        todo.json et passe par execute_from_configuration. Les sections ne
        consomment pas de numéro : le numéro tapé indexe la liste des seules
        commandes, dans l'ordre de l'affichage."""
        commandes = [c for c in choices if not c.get("section")]

        while True:
            status = click.prompt(help_info)
            print()
            if status == "0":
                return False
            try:
                numero = int(status)
            except ValueError:
                numero = 0
            if not 0 < numero <= len(commandes):
                print(t("Command not found !"))
                continue
            instance = commandes[numero - 1]
            method = instance.get("method")
            if method:
                getattr(self, method)()
            else:
                self.execute_from_configuration(instance)

    # Section où va une entrée de `git_from_makefile`, selon sa clé
    # « menu_group ». Une entrée sans clé, ou à la clé inconnue, va dans les
    # outils : c'est la forme qu'écrit « Ajouter une automatisation ».
    _GIT_MENU_GROUPS = ("repositories", "configuration", "tools")

    # Sous-menus du menu Git, dans l'ordre affiché : (clé, titre, méthode
    # qui l'ouvre). « repositories » reste à plat dans le menu Git : ce sont
    # les commandes de tous les jours, à un seul chiffre.
    _GIT_SUBMENUS = (
        ("manifest", "prompt_execute_git_manifest"),
        ("forks", "prompt_execute_git_forks"),
        ("branches", "prompt_execute_git_branches"),
        ("worktrees", "prompt_execute_git_worktrees"),
        ("checkouts", "prompt_execute_git_checkouts"),
        ("pull_requests", "prompt_execute_git_pull_requests"),
        ("settings", "prompt_execute_git_settings"),
        ("tools", "prompt_execute_git_tools"),
        ("server", "prompt_execute_git_server"),
    )
    _GIT_SUBMENU_ICONS = {
        "manifest": "📜",
        "forks": "🍴",
        "branches": "🌿",
        "worktrees": "🗂 ",
        "checkouts": "🧳",
        "pull_requests": "📬",
        "settings": "🪝",
        "tools": "🧰",
        "server": "🗄 ",
    }

    def _git_menu_groups(self, config_entries):
        """{clé: (titre, entrées)} du menu Git, dans l'ordre affiché.

        Chaque entrée codée en dur porte sa destination dans « method » : les
        entrées de todo.json s'insèrent dans le groupe que nomme leur
        « menu_group », donc aucun rang n'est connu à la lecture du source.
        """
        groupes = {nom: [] for nom in self._GIT_MENU_GROUPS}
        for entree in config_entries or []:
            groupe = entree.get("menu_group")
            if groupe not in groupes:
                groupe = "tools"
            groupes[groupe].append(entree)
        lst_repositories = [
            {
                "prompt_description": t("🔃 Update git repo"),
                "method": "prompt_execute_git_repo",
            },
            *groupes["repositories"],
            {
                "prompt_description": t("🔄 Synchronise one repository"),
                "method": "_git_synchroniser_depot",
            },
            {
                "prompt_description": t("🧊 Freeze one repository on a commit"),
                "method": "_git_regeler_depot",
            },
        ]
        lst_manifest = [
            {
                "prompt_description": t("➕ Add a repository to a manifest"),
                "method": "_git_ajouter_depot",
            },
            {
                "prompt_description": t(
                    "📁 Add a repository from an existing directory"
                ),
                "method": "_git_ajouter_existant",
            },
            {
                "prompt_description": t("➖ Remove a repository from a manifest"),
                "method": "_git_retirer_depot",
            },
        ]
        lst_forks = [
            {
                "prompt_description": t("🍴 Fork a repository for an organisation"),
                "method": "_git_fork_organisation",
            },
            {
                "prompt_description": t("🔭 Add the upstream remote of a repository"),
                "method": "_git_ajouter_amont",
            },
            {
                "prompt_description": t(
                    "⏩ Update forks from their upstream on GitHub"
                ),
                "method": "_git_mettre_forks_a_jour",
            },
            {
                "prompt_description": t("🪦 List the orphan forks of an organisation"),
                "method": "_git_forks_orphelins",
            },
            {
                "prompt_description": t(
                    "🔑 Check the GitHub token (scopes, organisation)"
                ),
                "method": "_git_verifier_jeton",
            },
        ]
        lst_branches = [
            {
                "prompt_description": t("🌿 Create a branch in a repository"),
                "method": "_git_creer_branche",
            },
            {
                "prompt_description": t(
                    "🌳 Create the same branch in several repositories"
                ),
                "method": "_git_creer_branche_plusieurs",
            },
            {
                "prompt_description": t("🧹 Clean the merged branches of a repository"),
                "method": "_git_nettoyer_branches",
            },
        ]
        lst_worktrees = [
            {
                "prompt_description": t("🗂  List the worktrees with their path"),
                "method": "_git_worktree_lister",
            },
            {
                "prompt_description": t("➕ Create a worktree on a branch"),
                "method": "_git_worktree_creer",
            },
            {
                "prompt_description": t("🗑  Delete a worktree"),
                "method": "_git_worktree_supprimer",
            },
            {
                "prompt_description": t(
                    "🧽 Forget the worktrees whose directory is gone"
                ),
                "method": "_git_worktree_nettoyer",
            },
            {
                "prompt_description": t("📍 Find the worktree that holds a branch"),
                "method": "_git_worktree_branche",
            },
        ]
        lst_checkouts = [
            {
                "prompt_description": t(
                    "🧳 List the working checkouts (one per migration)"
                ),
                "method": "_wt_checkout_lister",
            },
            {
                "prompt_description": t("➕ Create a working checkout"),
                "method": "_wt_checkout_creer",
            },
            {
                "prompt_description": t(
                    "📦 Add an Odoo version to a working checkout"
                ),
                "method": "_wt_checkout_ajouter_version",
            },
            {
                "prompt_description": t("🗑  Remove a working checkout"),
                "method": "_wt_checkout_retirer",
            },
            {
                "prompt_description": t(
                    "🪞 Create or update the dedicated mirror"
                ),
                "method": "_wt_checkout_miroir",
            },
        ]
        lst_pull_requests = [
            {
                "prompt_description": t("📋 List the pull requests of an organisation"),
                "method": "_git_lister_pull_requests",
            },
            {
                "prompt_description": t(
                    "📬 Open a pull request from the current branch"
                ),
                "method": "_git_creer_pull_request",
            },
            {
                "prompt_description": t(
                    "🚦 Status of my pull requests (review, CI, merged)"
                ),
                "method": "_git_statut_mes_pull_requests",
            },
        ]
        lst_settings = [
            {
                "prompt_description": t("Install git hooks (commit-msg, pre-commit)"),
                "method": "_git_install_hooks",
            },
            {
                "prompt_description": t("Set merge.conflictStyle to zdiff3 (global)"),
                "method": "_git_set_conflict_style",
            },
            *groupes["configuration"],
        ]
        lst_tools = [
            {
                "prompt_description": t("Add a remote to a local repository"),
                "method": "_git_add_remote",
            },
            *groupes["tools"],
        ]
        lst_server = [
            {
                "prompt_description": t("Local git server"),
                "method": "prompt_execute_git_local_server",
            },
            {
                "prompt_description": t("Kill git daemon server process"),
                "method": "process_kill_git_daemon",
            },
        ]
        return {
            "repositories": (t("Repositories"), lst_repositories),
            "manifest": (t("Manifest"), lst_manifest),
            "forks": (t("Forks"), lst_forks),
            "branches": (t("Branches"), lst_branches),
            "worktrees": (t("Worktrees"), lst_worktrees),
            "checkouts": (t("Working checkouts"), lst_checkouts),
            "pull_requests": (t("Pull requests"), lst_pull_requests),
            "settings": (t("Settings"), lst_settings),
            "tools": (t("Tools"), lst_tools),
            "server": (t("Server"), lst_server),
        }

    def _git_menu_choices(self, config_entries):
        """La liste du menu Git : les dépôts à plat, puis un sous-menu par
        sujet, avec son nombre d'entrées."""
        groupes = self._git_menu_groups(config_entries)
        titre, depots = groupes["repositories"]
        choices = [{"section": titre}, *depots]
        for rang, (cle, methode) in enumerate(self._GIT_SUBMENUS):
            # Deux sections de cinq au plus : le code et ses copies, puis
            # le partage et l'outillage.
            if rang == 0:
                choices.append({"section": t("Code")})
            elif rang == 5:
                choices.append({"section": t("Other")})
            titre, entrees = groupes[cle]
            choices.append(
                {
                    "prompt_description": (
                        f"{self._GIT_SUBMENU_ICONS[cle]} {titre}"
                        f" ({len(entrees)})"
                    ),
                    "method": methode,
                }
            )
        return choices

    def _git_sous_menu_choices(self, cle):
        """Les entrées du sous-menu cle du menu Git, sous leur titre."""
        titre, entrees = self._git_menu_groups(
            self.config_file.get_config("git_from_makefile")
        )[cle]
        return [{"section": titre}, *entrees]

    def prompt_execute_git_manifest(self):
        choices = self._git_sous_menu_choices("manifest")
        self._lancer_par_methodes(choices, self.fill_help_info(choices))
        return False

    def prompt_execute_git_forks(self):
        choices = self._git_sous_menu_choices("forks")
        self._lancer_par_methodes(choices, self.fill_help_info(choices))
        return False

    def prompt_execute_git_branches(self):
        choices = self._git_sous_menu_choices("branches")
        self._lancer_par_methodes(choices, self.fill_help_info(choices))
        return False

    def prompt_execute_git_worktrees(self):
        choices = self._git_sous_menu_choices("worktrees")
        self._lancer_par_methodes(choices, self.fill_help_info(choices))
        return False

    def prompt_execute_git_checkouts(self):
        choices = self._git_sous_menu_choices("checkouts")
        self._lancer_par_methodes(choices, self.fill_help_info(choices))
        return False

    def prompt_execute_git_pull_requests(self):
        choices = self._git_sous_menu_choices("pull_requests")
        self._lancer_par_methodes(choices, self.fill_help_info(choices))
        return False

    def prompt_execute_git_settings(self):
        choices = self._git_sous_menu_choices("settings")
        self._lancer_par_methodes(choices, self.fill_help_info(choices))
        return False

    def prompt_execute_git_tools(self):
        choices = self._git_sous_menu_choices("tools")
        self._lancer_par_methodes(choices, self.fill_help_info(choices))
        return False

    def prompt_execute_git_server(self):
        choices = self._git_sous_menu_choices("server")
        self._lancer_par_methodes(choices, self.fill_help_info(choices))
        return False

    def _git_add_remote(self):
        remote_name = (
            input(t("Remote name (default: localhost): ")).strip() or "localhost"
        )
        remote_url = input(
            t("Repository address (e.g.: git://192.168.1.100/my-repo.git): ")
        ).strip()
        if not remote_url:
            print(t("Repository address is required!"))
            return
        cmd = f"git remote add {remote_name} {remote_url}"
        print(f"{t('Will execute:')} {cmd}")
        try:
            self.execute.exec_command_live(cmd, source_erplibre=False)
            print(t("Remote added successfully!"))
        except Exception as e:
            print(f"{t('Error adding remote: ')}{e}")

    def _git_install_hooks(self):
        """Pointer core.hooksPath sur les hooks du dépôt, par
        todo_etat.installer_hooks_git, que le Healthcheck partage. Une autre
        valeur déjà posée n'est remplacée que sur un oui."""
        racine = self._claude_context_root()
        absolu = os.path.join(racine, self._GIT_HOOKS_PATH)
        if not os.path.isdir(absolu):
            print(f"{t('Hooks directory is missing: ')}{absolu}")
            return
        actuel = self._git_hooks_path(racine)
        if actuel and not todo_etat.chemin_hooks_du_depot(racine, actuel):
            print(f"{t('Another hooks path is already set: ')}{actuel}")
            if not self._is_yes(input(t("Replace it? (y/Y): "))):
                print(t("Nothing to do."))
                return
        reussi, lignes = todo_etat.installer_hooks_git(
            racine,
            noter=lambda commande: print(f"{t('Will execute:')} {commande}"),
        )
        for ligne in lignes:
            print(ligne)
        if not reussi:
            return
        print(t("Git hooks installed!"))
        for hook in self._GIT_HOOKS:
            pose = os.access(os.path.join(absolu, hook), os.X_OK)
            marque = t("hook installed") if pose else t("hook not installed")
            print(f"   {hook:<26} {marque}")

    def _git_set_conflict_style(self):
        """Poser merge.conflictStyle=zdiff3 dans la configuration globale.

        zdiff3 ajoute la base commune aux marqueurs de conflit et sort de la
        zone contestée les lignes que les deux côtés ont en commun : il reste
        moins à arbitrer à la main. Le style demande git 2.35, que toutes les
        plateformes supportées dépassent.

        La valeur est relue après écriture : « git config » ne rend rien à
        l'écriture, et une configuration globale en lecture seule échouerait
        sans que le menu le sache.
        """
        status = self.execute.exec_command_live(
            "git config --global merge.conflictStyle zdiff3",
            source_erplibre=False,
        )
        if status:
            print(f"❌ {t('Failed to set merge.conflictStyle, see the output above.')}")
            return
        result = self.execute.exec_command_live(
            "git config --global --get merge.conflictStyle",
            source_erplibre=False,
            quiet=True,
            return_status_and_output=True,
        )
        value = " ".join(result[1]).strip() if isinstance(result, tuple) else ""
        print(f"✅ merge.conflictStyle = {value}")

    # Le shell -> son fichier de configuration.
    _SHELL_RC = {
        "bash": "~/.bashrc",
        "zsh": "~/.zshrc",
        "fish": "~/.config/fish/config.fish",
    }

    # Ces quatre tables vivent dans dev_tools : le déploiement QEMU pose les
    # mêmes outils DANS une VM, et deux copies d'une URL amont dérivent dès
    # que l'une change. Les noms de classe restent, ils sont l'interface.
    _STARSHIP_LINE = dev_tools.STARSHIP_LINE
    _STARSHIP_UPSTREAM = dev_tools.STARSHIP_UPSTREAM
    _UPSTREAM_TOOLS = dev_tools.AGENTS

    @staticmethod
    def _shell_name():
        """Le nom du shell de l'utilisateur d'après $SHELL, '' s'il est vide."""
        return os.path.basename(os.environ.get("SHELL", "")).strip()

    def _shell_rc_present(self):
        """Les shells dont le fichier de configuration existe déjà."""
        return [
            nom
            for nom, fichier in self._SHELL_RC.items()
            if os.path.exists(os.path.expanduser(fichier))
        ]

    def _shell_rc_target(self):
        """Le shell à modifier. Ne demande que devant un vrai choix.

        Aucun fichier de configuration présent : bash, sans question — l'appel
        le créera. Un seul présent : celui-là, il n'y a rien à choisir. Deux ou
        trois : à l'opérateur de trancher, le sien proposé par défaut.
        """
        presents = self._shell_rc_present()
        if not presents:
            return "bash"
        if len(presents) == 1:
            return presents[0]
        courant = self._shell_name()
        defaut = courant if courant in presents else presents[0]
        print(f"\n{t('Which shell configuration?')}")
        for i, nom in enumerate(presents, 1):
            print(f"  [{i}] {nom:<5} {self._SHELL_RC[nom]}")
        sel = input(f"{t('Choice (number or name, default:')} {defaut}) : ").strip()
        if not sel:
            return defaut
        if sel in presents:
            return sel
        try:
            idx = int(sel) - 1
            if 0 <= idx < len(presents):
                return presents[idx]
        except ValueError:
            pass
        return defaut

    def _shell_rc_append(self, shell, ligne, marqueur):
        """Ajouter la ligne au fichier du shell si le marqueur n'y est pas.

        Rend le chemin du fichier quand la ligne est écrite, None quand le
        marqueur y était déjà. Le marqueur, et non la ligne entière, parce
        qu'une variante écrite à la main ou par un installateur amont compte
        autant : ce qui importe est que l'effet soit là, pas la graphie.
        """
        chemin = os.path.expanduser(self._SHELL_RC[shell])
        contenu = ""
        if os.path.exists(chemin):
            with open(chemin, encoding="utf-8") as fh:
                contenu = fh.read()
        if marqueur in contenu:
            return None
        os.makedirs(os.path.dirname(chemin), exist_ok=True)
        with open(chemin, "a", encoding="utf-8") as fh:
            # Un fichier qui ne finit pas par un saut de ligne collerait la
            # ligne ajoutée à la dernière commande.
            if contenu and not contenu.endswith("\n"):
                fh.write("\n")
            fh.write(f"{ligne}\n")
        return chemin

    @staticmethod
    def _shell_path_line(shell, repertoire):
        """La ligne qui met un répertoire dans le PATH, selon le shell.

        Le tilde devient `$HOME` : entre guillemets, un shell NE l'étend PAS,
        et la ligne ajoute alors un répertoire littéralement nommé « ~ » que
        rien ne porte. Le défaut reste invisible tant qu'un installateur amont
        écrit sa propre ligne juste à côté.
        """
        if repertoire.startswith("~/"):
            repertoire = "$HOME/" + repertoire[2:]
        if shell == "fish":
            return f"fish_add_path {repertoire}"
        return f'export PATH="{repertoire}:$PATH"'

    def _shell_ensure_on_path(self, shell, repertoire):
        """Garantir que le répertoire est dans le PATH du shell choisi.

        Ne fait rien si le répertoire y figure déjà, quelle que soit la
        graphie — les installateurs amont écrivent souvent la ligne eux-mêmes.
        """
        ligne = self._shell_path_line(shell, repertoire)
        chemin = self._shell_rc_append(shell, ligne, repertoire)
        if chemin is None:
            print(f"✅ {t('Already on the PATH: ')}{repertoire}")
            return
        print(f"✅ {t('PATH line added to: ')}{chemin}")
        print(f"   {ligne}")

    def _shell_install_starship(self):
        """Poser starship, puis l'accrocher au shell de l'utilisateur.

        Deux étapes qui échouent séparément : le binaire, que le gestionnaire
        de paquets de la distribution fournit quand il le connaît, et la ligne
        d'initialisation dans le fichier de configuration du shell. Sans la
        seconde, starship est installé et le prompt ne change pas.
        """
        if shutil.which("starship") is None:
            self._shell_install_starship_binary()
        if shutil.which("starship") is None:
            print(f"❌ {t('starship is not installed, shell left untouched.')}")
            return
        self._shell_hook_starship()

    def _shell_install_starship_binary(self):
        """Poser le binaire : le paquet de la distribution, sinon l'amont.

        Un refus de l'opérateur arrête là. Un paquet inconnu ou une
        installation en échec passent au recours amont, qui couvre les dépôts
        où starship n'est pas empaqueté. Les index se rafraîchissent avant
        le paquet (todo_install.install_steps).
        """
        etapes = todo_install.install_steps(["starship"])
        if etapes:
            status = todo_install.ask_and_install(
                self.execute,
                etapes,
                t("Install starship? (y/N): "),
                self._is_yes,
            )
            if status is None:
                return
            if status == 0 and shutil.which("starship"):
                return
        print(f"  {t('No starship package here, falling back upstream.')}")
        todo_install.ask_and_install(
            self.execute,
            self._STARSHIP_UPSTREAM,
            t("Run the upstream installer? (y/N): "),
            self._is_yes,
        )

    def _shell_hook_starship(self):
        """Ajouter la ligne d'initialisation au fichier du shell choisi.

        La ligne n'est écrite qu'une fois : « starship init » cherché dans le
        fichier couvre les trois shells, dont les lignes diffèrent. L'écriture
        ne demande pas de confirmation — le choix du fichier, quand il y en a
        un à faire, l'a déjà donnée.
        """
        shell = self._shell_rc_target()
        ligne = self._STARSHIP_LINE[shell]
        chemin = self._shell_rc_append(shell, ligne, "starship init")
        if chemin is None:
            fichier = os.path.expanduser(self._SHELL_RC[shell])
            print(f"✅ {t('starship is already hooked into: ')}{fichier}")
            return
        print(f"✅ {t('starship hooked into: ')}{chemin}")
        print(f"   {ligne}")
        print(f"   {t('Open a new shell to see it.')}")

    def _shell_install_claude_code(self):
        self._shell_install_upstream_tool("claude")

    def _shell_install_opencode(self):
        self._shell_install_upstream_tool("opencode")

    def _shell_install_upstream_tool(self, binaire, pose=None):
        """Lancer l'installateur amont d'un assistant, puis garantir le PATH.

        `pose` est le couple (commande, répertoire) quand l'appelant l'a déjà
        lu au registre des harnais ; sinon il se lit dans `_UPSTREAM_TOOLS`.

        Ces installateurs posent leur binaire dans un répertoire du HOME que
        le PATH d'un shell ne porte pas toujours : sans la ligne d'export, le
        binaire est là et la commande reste introuvable. Le répertoire est
        aussi ajouté en tête du PATH de CE processus, figé depuis son
        démarrage : le menu voit le binaire aussitôt, seuls les autres shells
        sont à rouvrir.
        """
        commande, repertoire = pose or self._UPSTREAM_TOOLS[binaire]
        status = self.execute.exec_command_live(
            commande,
            source_erplibre=False,
        )
        if status:
            print(f"❌ {t('Installation failed, see the output above.')}")
            return
        self._shell_ensure_on_path(self._shell_rc_target(), repertoire)
        pose = os.path.join(os.path.expanduser(repertoire), binaire)
        if not os.path.exists(pose):
            print(f"⚠ {t('Binary not found at: ')}{pose}")
            return
        # Le PATH du processus est figé à son démarrage : sans cette ligne,
        # l'écran qui vient de poser le binaire continue de le déclarer
        # introuvable, et seul un redémarrage du menu le révélerait.
        os.environ["PATH"] = os.pathsep.join(
            [os.path.dirname(pose), os.environ.get("PATH", "")]
        )
        print(f"✅ {binaire} : {pose}")
        print(f"   {t('Other shells need to be reopened to see it.')}")

    def prompt_execute_git_local_server(self):
        print(f"🤖 {t('Manage local git repository server!')}")
        choices = [
            {"prompt_description": t("Deploy a local git server (~/.git-server)")},
            {
                "prompt_description": t(
                    "Deploy a production git server (/srv/git, root required)"
                )
            },
        ]
        help_info = self.fill_help_info(choices)

        while True:
            status = click.prompt(help_info)
            print()
            if status == "0":
                return False
            elif status == "1":
                self._prompt_git_server_actions(production_ready=False)
            elif status == "2":
                self._prompt_git_server_actions(production_ready=True)
            else:
                print(t("Command not found !"))

    def _prompt_git_server_actions(self, production_ready=False):
        mode = (
            t("Production mode (/srv/git, root required)")
            if production_ready
            else t("Local mode (~/.git-server)")
        )
        print(f"🤖 {mode}")
        choices = [
            {"prompt_description": t("Run all (init + remote + push + serve)")},
            {"prompt_description": t("Init - Create bare repos")},
            {"prompt_description": t("Remote - Add local remotes")},
            {"prompt_description": t("Push - Push to local server")},
            {"prompt_description": t("Serve - Start git daemon")},
        ]
        help_info = self.fill_help_info(choices)

        while True:
            status = click.prompt(help_info)
            print()
            if status == "0":
                return False
            elif status == "1":
                self._deploy_git_server(
                    production_ready=production_ready,
                    action="all",
                )
            elif status == "2":
                self._deploy_git_server(
                    production_ready=production_ready,
                    action="init",
                )
            elif status == "3":
                self._deploy_git_server(
                    production_ready=production_ready,
                    action="remote",
                )
            elif status == "4":
                self._deploy_git_server(
                    production_ready=production_ready,
                    action="push",
                )
            elif status == "5":
                self._deploy_git_server(
                    production_ready=production_ready,
                    action="serve",
                )
            else:
                print(t("Command not found !"))

    def _deploy_git_server(self, production_ready=False, action="all"):
        print(t("Starting git server deployment..."))
        cmd = f"python3 ./script/git/git_local_server.py -v --action {action}"
        if production_ready:
            cmd += " --production-ready"
        self.execute.exec_command_live(
            cmd,
            source_erplibre=False,
        )

    def prompt_execute_skills_odoo(self):
        """Les skills d'agent d'Odoo de .claude/skills/odoo-* : chaque
        entrée lance script/claude/sync_odoo_skills.sh, dont
        conf/odoo_skills/README.md décrit la mise à niveau. Seul --upgrade
        écrit un fichier versionné (conf/odoo_skills/UPSTREAM), et demande
        un oui d'abord."""
        print(f"🧠 {t('Odoo agent skills for Claude Code!')}")
        choices = [
            {"prompt_description": t("Status of the installed copy")},
            {"prompt_description": t("Install at the noted commit")},
            {
                "prompt_description": t(
                    "Check upstream: changes and references without target"
                )
            },
            {"prompt_description": t("Upgrade to the head of the followed branch")},
        ]
        help_info = self.fill_help_info(choices)
        script = "./script/claude/sync_odoo_skills.sh"

        while True:
            status = click.prompt(help_info)
            print()
            if status == "0":
                return False
            elif status == "1":
                self.execute.exec_command_live(
                    f"{script} --status", source_erplibre=False
                )
            elif status == "2":
                self.execute.exec_command_live(script, source_erplibre=False)
            elif status == "3":
                _, lignes = self.execute.exec_command_live(
                    f"{script} --check",
                    source_erplibre=False,
                    return_status_and_output=True,
                )
                self._lire_diff_odoo_skills(lignes)
            elif status == "4":
                print(
                    t(
                        "The upgrade notes the new commit in conf/odoo_skills/UPSTREAM: review the upstream diff against each ERPLIBRE.md, then commit it with them."
                    )
                )
                if self._oui_odoo_skills(f"💬 {t('Upgrade? (y/N): ')}"):
                    self.execute.exec_command_live(
                        f"{script} --upgrade", source_erplibre=False
                    )
                else:
                    print(t("Nothing changed."))
            else:
                print(t("Command not found !"))

    @staticmethod
    def _diff_complet_odoo_skills(lignes):
        """Le chemin du diff complet que `sync_odoo_skills.sh --check` nomme
        sur sa ligne « Diff complet (N lignes) : <chemin> », ou None."""
        for ligne in lignes or []:
            trouve = re.match(r"^Diff complet \(\d+ lignes\) : (.+)$", ligne.strip())
            if trouve and os.path.isfile(trouve.group(1)):
                return trouve.group(1)
        return None

    def _lire_diff_odoo_skills(self, lignes):
        """Offre d'ouvrir dans less le diff complet que --check a écrit :
        l'écran n'en montre que le résumé."""
        chemin = self._diff_complet_odoo_skills(lignes)
        if not (
            chemin
            and sys.stdout.isatty()
            and shutil.which("less")
            and self._oui_odoo_skills(f"💬 {t('Read the full diff in less? (y/N): ')}")
        ):
            return
        try:
            subprocess.run(["less", "-R", chemin])
        except (OSError, KeyboardInterrupt):
            print()

    def _oui_odoo_skills(self, invite):
        """Vrai sur un oui à `invite` ; non par défaut, et non sur Ctrl-D ou
        Ctrl-C, qui ramènent au menu au lieu de quitter TODO."""
        try:
            return self._is_yes(input(invite))
        except (EOFError, KeyboardInterrupt):
            print()
            return False

    def _prompt_claude_configs(self):
        print(f"🤖 {t('Deploy Claude Code commands!')}")
        choices = [
            {"prompt_description": t("Commit - OCA/Odoo commit command")},
            {
                "prompt_description": t(
                    "Git prepare merge - Git merge preparation command"
                )
            },
            {
                "prompt_description": t(
                    "Todo Add Command + Plan Max - Plan and add a todo.py command"
                )
            },
            {
                "prompt_description": t(
                    "Todo Generate Code - Code by the OCA rules at high effort"
                )
            },
            {"prompt_description": t("Show installed custom commands")},
            {
                "prompt_description": t(
                    "⚙️ Repository settings: ultracode and session message"
                )
            },
        ]
        help_info = self.fill_help_info(choices)

        while True:
            status = click.prompt(help_info)
            print()
            if status == "0":
                return False
            elif status == "1":
                self._setup_claude_command(
                    "commit",
                    "template_claude_commands_commit.md",
                    personalize=True,
                )
            elif status == "2":
                self._setup_claude_command(
                    "git_prepare_merge",
                    "template_claude_commands_git_prepare_merge.md",
                )
            elif status == "3":
                # Les deux gabarits vont ensemble : /todo_plan_max produit la
                # spécification que /todo_add_command implémente, et l'un sans
                # l'autre laisse la moitié de la chaîne.
                self._setup_claude_command(
                    "todo_plan_max",
                    "template_claude_commands_todo_plan_max.md",
                )
                self._setup_claude_command(
                    "todo_add_command",
                    "template_claude_commands_todo_add_command.md",
                )
            elif status == "4":
                self._setup_claude_command(
                    "todo_generate_code",
                    "template_claude_commands_todo_generate_code.md",
                )
            elif status == "5":
                self._list_claude_commands()
            elif status == "6":
                self._claude_reglages_depot()
            else:
                print(t("Command not found !"))

    def _claude_reglages_depot(self):
        """Ultracode et le message de session dans .claude/settings.json,
        le fichier versionné du dépôt : chaque bascule montre la clé qui
        change et demande un oui avant d'écrire."""
        racine = self._claude_context_root()
        while True:
            try:
                reglages = claude_reglages.lire(racine)
            except ValueError as e:
                print(f"❌ {e}")
                return
            ultracode = claude_reglages.ultracode_actif(reglages)
            hook = claude_reglages.hook_installe(reglages)
            print(f"⚙️ {claude_reglages.FICHIER}")
            print(
                f"   ultracode : {t('on') if ultracode else t('off')}"
                f" · {t('session message:')}"
                f" {t('installed') if hook else t('not installed')}"
            )
            choices = [
                {
                    "prompt_description": (
                        t("Turn ultracode off by default")
                        if ultracode
                        else t("Turn ultracode on by default")
                    )
                },
                {
                    "prompt_description": (
                        t("Remove the session message")
                        if hook
                        else t("Install the session message")
                    )
                },
                {"prompt_description": t("Preview the session message")},
            ]
            status = click.prompt(self.fill_help_info(choices))
            print()
            if status == "0":
                return
            elif status == "1":
                neuf = claude_reglages.avec_ultracode(reglages, not ultracode)
            elif status == "2":
                neuf = claude_reglages.avec_hook(reglages, not hook)
            elif status == "3":
                commande = ["python3", "script/claude/session_start.py"]
                print(f"{t('Will execute:')} {shlex.join(commande)}")
                try:
                    fait = subprocess.run(
                        commande,
                        cwd=racine,
                        stdin=subprocess.DEVNULL,
                        capture_output=True,
                        text=True,
                        timeout=30,
                    )
                    print(json.loads(fait.stdout)["systemMessage"])
                except (
                    OSError,
                    subprocess.SubprocessError,
                    ValueError,
                    KeyError,
                ):
                    print(f"❌ {t('The session message could not be built.')}")
                print()
                continue
            else:
                print(t("Command not found !"))
                continue
            print(f"{t('Will write')} {claude_reglages.FICHIER} :")
            print(json.dumps(neuf, indent=2, ensure_ascii=False))
            print(
                t(
                    "This file is versioned: the change applies to every clone once committed."
                )
            )
            if self._is_yes(input(t("Write it? (y/Y): "))):
                claude_reglages.ecrire(racine, neuf)
                print(t("File written."))
            else:
                print(t("Nothing to do."))
            print()

    # Les commandes `/…` qu'ERPLibre déploie, et le gabarit de `conf/` dont
    # chacune est la copie. La liste et l'écran de contexte en dérivent l'état
    # de chaque copie ; le menu nomme les siens en littéraux, que les tests
    # relient à `conf/`.
    _CLAUDE_COMMAND_TEMPLATES = {
        "commit": "template_claude_commands_commit.md",
        "git_prepare_merge": "template_claude_commands_git_prepare_merge.md",
        "todo_add_command": "template_claude_commands_todo_add_command.md",
        "todo_generate_code": "template_claude_commands_todo_generate_code.md",
        "todo_plan_max": "template_claude_commands_todo_plan_max.md",
    }
    _CLAUDE_COMMANDS_DIR = "~/.claude/commands"

    # La ligne où le déploiement de /commit substitue le nom et le courriel.
    _IDENTITE_GIT = re.compile(
        r'user\.name="(?P<nom>[^"]*)" -c user\.email="(?P<courriel>[^"]*)"'
    )

    def _claude_template_path(self, gabarit):
        """Le chemin d'un gabarit de commande dans `conf/`."""
        return os.path.join(self._claude_context_root(), "conf", gabarit)

    @staticmethod
    def _lignes_stables(chemin):
        """Les lignes d'un fichier, hors celles qui portent l'identité git.

        Le déploiement de /commit y substitue le nom et le courriel : les
        comparer déclarerait périmée toute copie personnalisée.
        """
        with open(chemin, encoding="utf-8", errors="replace") as fh:
            return [x for x in fh if "user.name=" not in x]

    def _claude_command_diff(self, deployed, template):
        """Le diff unifié de la copie déployée vers le gabarit.

        Rend une liste de lignes, vide quand les deux concordent hors
        identité git. Les lignes « + » sont ce qu'un redéploiement apporte,
        les lignes « - » ce qu'il retire.
        """
        return list(
            difflib.unified_diff(
                self._lignes_stables(deployed),
                self._lignes_stables(template),
                fromfile=t("installed copy"),
                tofile=t("template"),
            )
        )

    @staticmethod
    def _compte_diff(diff):
        """(ajoutées, retirées) d'un diff unifié, en-têtes exclus."""
        plus = sum(1 for x in diff if x.startswith("+") and not x.startswith("+++"))
        moins = sum(1 for x in diff if x.startswith("-") and not x.startswith("---"))
        return plus, moins

    def _redeploy_claude_command(self, command_name, template_filename):
        """Réécrit une copie déployée depuis son gabarit, SANS question.

        L'identité git que la copie portait est reportée dans la nouvelle :
        une mise à jour ne redemande ni le nom ni le courriel. Rend True si
        le fichier est écrit.
        """
        dest_file = os.path.join(
            os.path.expanduser(self._CLAUDE_COMMANDS_DIR),
            f"{command_name}.md",
        )
        try:
            with open(
                self._claude_template_path(template_filename),
                encoding="utf-8",
            ) as fh:
                content = fh.read()
            with open(dest_file, encoding="utf-8", errors="replace") as fh:
                identite = self._IDENTITE_GIT.search(fh.read())
            if identite:
                content = content.replace("Your Name", identite.group("nom")).replace(
                    "your@email.com", identite.group("courriel")
                )
            with open(dest_file, "w", encoding="utf-8") as fh:
                fh.write(content)
        except OSError as e:
            print(f"{t('Error creating file: ')}{e}")
            return False
        print(f"{t('File created successfully: ')}{dest_file}")
        return True

    def deployer_commande_claude(self, commande, gabarit):
        """Déploie la commande `commande` depuis `gabarit`, pour la
        résolution du Healthcheck qui l'a fait choisir. Une copie présente
        est réécrite sans question, son identité git gardée ; une copie
        absente est posée, /commit demandant le nom et le courriel. Rend
        True si le fichier est écrit."""
        dest = os.path.join(
            os.path.expanduser(self._CLAUDE_COMMANDS_DIR), f"{commande}.md"
        )
        if os.path.isfile(dest):
            return self._redeploy_claude_command(commande, gabarit)
        self._setup_claude_command(commande, gabarit, personalize=commande == "commit")
        return os.path.isfile(dest)

    def _list_claude_commands(self):
        """Les commandes `/…` : installées ou non, à jour ou à redéployer.

        Chaque gabarit d'ERPLibre est comparé à sa copie de
        ~/.claude/commands ; une commande installée qui n'en vient pas est
        listée à part. Propose ensuite le diff des copies périmées, puis leur
        redéploiement, chaque fois sur un oui explicite.
        """
        commands_dir = os.path.expanduser(self._CLAUDE_COMMANDS_DIR)
        installees = set()
        if os.path.isdir(commands_dir):
            installees = {f[:-3] for f in os.listdir(commands_dir) if f.endswith(".md")}

        def date_de(nom):
            mtime = os.path.getmtime(os.path.join(commands_dir, f"{nom}.md"))
            return datetime.datetime.fromtimestamp(mtime).strftime("%Y-%m-%d %H:%M")

        largeur = 70
        print(t("Claude Code custom commands:"))
        print("-" * largeur)
        perimees, absentes = [], []
        for nom, gabarit in sorted(self._CLAUDE_COMMAND_TEMPLATES.items()):
            modele = self._claude_template_path(gabarit)
            if nom not in installees:
                absentes.append(nom)
                etat = t("command not installed")
                print(f"  /{nom:<26} {'-':<16}  {etat}")
                continue
            copie = os.path.join(commands_dir, f"{nom}.md")
            if not os.path.isfile(modele):
                etat = t("not in the repository")
            else:
                diff = self._claude_command_diff(copie, modele)
                if diff:
                    perimees.append((nom, diff))
                    plus, moins = self._compte_diff(diff)
                    etat = f"{t('redeploy needed')} (+{plus} -{moins})"
                else:
                    etat = t("up to date")
            print(f"  /{nom:<26} {date_de(nom):<16}  {etat}")

        autres = sorted(installees - set(self._CLAUDE_COMMAND_TEMPLATES))
        for nom in autres:
            etat = t("not from ERPLibre")
            print(f"  /{nom:<26} {date_de(nom):<16}  {etat}")
        print("-" * largeur)
        print(
            t("Total: %s installed, %s to redeploy, %s not installed")
            % (len(installees), len(perimees), len(absentes))
        )
        if absentes:
            print(t("A command not installed is deployed from this menu."))

        if not perimees:
            return
        print()
        if self._is_yes(input(t("Show the differences? [o/N] "))):
            for nom, diff in perimees:
                print(f"\n/{nom}")
                for ligne in diff:
                    print(ligne.rstrip("\n"))
        print()
        question = t("Redeploy the %s outdated command(s)? [o/N] ") % len(perimees)
        if not self._is_yes(input(question)):
            print(t("Nothing to do."))
            return
        for nom, _ in perimees:
            self._redeploy_claude_command(nom, self._CLAUDE_COMMAND_TEMPLATES[nom])

    def _claude_context_root(self):
        """La racine du dépôt, deux niveaux au-dessus de ce fichier."""
        return os.path.normpath(os.path.join(os.path.dirname(__file__), "..", ".."))

    def _compte_lignes(self, chemin):
        """Le nombre de lignes d'un fichier ; 0 s'il est illisible."""
        try:
            with open(chemin, encoding="utf-8", errors="replace") as fh:
                return sum(1 for _ in fh)
        except OSError:
            return 0

    def _claude_command_state(self, deployed, template):
        """La copie déployée d'une commande suit-elle encore le gabarit ?

        La comparaison ignore les lignes qui portent une identité git : le
        déploiement y substitue le nom et le courriel, et une égalité stricte
        déclarerait périmée toute commande personnalisée.
        """
        if not os.path.isfile(template):
            return t("not in the repository")
        if not os.path.isfile(deployed):
            return t("missing")
        try:
            if not self._claude_command_diff(deployed, template):
                return t("up to date")
        except OSError:
            return t("missing")
        return t("redeploy needed")

    def _claude_memory_dir(self):
        """Le répertoire de mémoire de Claude Code pour CE dépôt.

        Le nom du projet est le chemin absolu dont chaque séparateur devient
        un tiret : c'est la convention de Claude Code, pas la nôtre.
        """
        racine = self._claude_context_root()
        projet = racine.replace(os.sep, "-")
        return os.path.expanduser(os.path.join("~/.claude/projects", projet, "memory"))

    def _show_claude_context(self):
        """Ce que Claude reçoit avant la première question : sources et état.

        Rend None. Écrit un tableau et ne modifie rien. Ne relève que ce qui
        est versionné ou déployé ; ce que `private/` contient n'y figure pas.
        """
        racine = self._claude_context_root()
        largeur = 62
        print(f"🧠 {t('Context given to Claude')}")
        print("-" * largeur)

        instructions = os.path.join(racine, "CLAUDE.md")
        if os.path.isfile(instructions):
            n = self._compte_lignes(instructions)
            print(f"{t('Instructions'):<22} CLAUDE.md  {n} {t('lines')}")
        else:
            print(f"{t('Instructions'):<22} CLAUDE.md  {t('missing')}")

        regles = os.path.join(racine, ".claude", "rules")
        if os.path.isdir(regles):
            noms = sorted(f for f in os.listdir(regles) if f.endswith(".md"))
            total = sum(self._compte_lignes(os.path.join(regles, f)) for f in noms)
            print(
                f"{t('Rules'):<22} .claude/rules/  {len(noms)}"
                f" {t('files')}, {total} {t('lines')}"
            )
            for nom in noms:
                n = self._compte_lignes(os.path.join(regles, nom))
                print(f"{'':<22}   {nom:<28} {n} {t('lines')}")
        else:
            print(f"{t('Rules'):<22} .claude/rules/  {t('missing')}")

        skills = os.path.join(racine, ".claude", "skills")
        if os.path.isdir(skills):
            noms = sorted(
                d
                for d in os.listdir(skills)
                if os.path.isfile(os.path.join(skills, d, "SKILL.md"))
            )
            print(f"{t('Skills'):<22} .claude/skills/  {len(noms)}")
            for nom in noms:
                print(f"{'':<22}   {nom}")
        else:
            print(f"{t('Skills'):<22} .claude/skills/  {t('missing')}")

        print(f"{t('Deployed commands'):<22} ~/.claude/commands/")
        gabarits = self._CLAUDE_COMMAND_TEMPLATES
        for nom, gabarit in sorted(gabarits.items()):
            etat = self._claude_command_state(
                os.path.expanduser(f"~/.claude/commands/{nom}.md"),
                os.path.join(racine, "conf", gabarit),
            )
            print(f"{'':<22}   /{nom:<26} {etat}")

        chemin_hooks = self._git_hooks_path(racine)
        print(f"{t('Git hooks'):<22} {chemin_hooks or t('hook not installed')}")
        if chemin_hooks:
            absolu = os.path.join(racine, chemin_hooks)
            for hook in self._GIT_HOOKS:
                pose = os.access(os.path.join(absolu, hook), os.X_OK)
                marque = t("hook installed") if pose else t("hook not installed")
                print(f"{'':<22}   {hook:<26} {marque}")

        memoire = self._claude_memory_dir()
        if os.path.isdir(memoire):
            n = len([f for f in os.listdir(memoire) if f.endswith(".md")])
            print(f"{t('Memory'):<22} ~/.claude/projects/…/memory/  {n}")
        else:
            print(f"{t('Memory'):<22} {t('missing')}")

        print("-" * largeur)

    def _git_hooks_path(self, racine):
        """La valeur de core.hooksPath, ou None si git n'en déclare aucune."""
        try:
            sortie = subprocess.run(
                ["git", "config", "--get", "core.hooksPath"],
                capture_output=True,
                text=True,
                cwd=racine,
                timeout=10,
            )
        except (OSError, subprocess.SubprocessError):
            return None
        chemin = sortie.stdout.strip()
        return chemin or None

    def _setup_claude_command(self, command_name, template_filename, personalize=False):
        dest_dir = os.path.expanduser("~/.claude/commands")
        dest_file = os.path.join(dest_dir, f"{command_name}.md")

        if os.path.exists(dest_file):
            print(f"{t('File already exists: ')}{dest_file}")
            overwrite = input(t("Do you want to overwrite the file? (y/Y): "))
            if not self._is_yes(overwrite):
                print(t("Nothing to do."))
                return

        template_path = os.path.join(
            os.path.dirname(__file__),
            "..",
            "..",
            "conf",
            template_filename,
        )
        try:
            with open(template_path) as f:
                content = f.read()

            if personalize:
                name = input(t("Enter your full name: ")).strip()
                email = input(t("Enter your email: ")).strip()
                content = content.replace("your@email.com", email)
                content = content.replace("Your Name", name)

            os.makedirs(dest_dir, exist_ok=True)
            with open(dest_file, "w") as f:
                f.write(content)

            print(f"{t('File created successfully: ')}{dest_file}")
        except Exception as e:
            print(f"{t('Error creating file: ')}{e}")

    def _claude_add_automation(self):
        description = input(t("Description of the command to add: ")).strip()
        if not description:
            return
        command = input(t("Bash command to execute: ")).strip()
        if not command:
            return
        section = (
            input(t("Menu section (git/code/config/network/process): ")).strip()
            or "git"
        )
        section_key = f"{section}_from_makefile"
        config_path = os.path.join(os.path.dirname(__file__), "todo.json")
        try:
            with open(config_path) as f:
                config = json.load(f)
            if section_key not in config:
                config[section_key] = []
            config[section_key].append(
                {
                    "prompt_description": description,
                    "bash_command": command,
                }
            )
            with open(config_path, "w") as f:
                json.dump(config, f, indent=4, ensure_ascii=False)
                f.write("\n")
            print(t("Automation added successfully in todo.json!"))
        except Exception as e:
            print(f"{t('Error adding automation: ')}{e}")

    # Les plugins qu'ERPLibre pose par défaut, chacun avec la clé qui dit à
    # quoi il sert. Tous viennent du marketplace officiel et travaillent sur
    # le poste : aucun n'appelle un service tiers ni ne réclame de compte.
    _CLAUDE_PREFERRED_PLUGINS = (
        ("superpowers", "brainstorming, subagent-driven development, TDD"),
        ("pyright-lsp", "Python type checking and code intelligence"),
        ("claude-security", "vulnerability scan run entirely in session"),
        (
            "skill-creator",
            "write, improve and evaluate the repository skills",
        ),
    )
    _CLAUDE_MARKETPLACES_DIR = "~/.claude/plugins/marketplaces"

    def prompt_execute_claude_plugins(self):
        print(f"🤖 {t('Manage Claude Code plugins and marketplaces!')}")
        choices = [
            {"section": t("Inventory")},
            {"prompt_description": t("List installed plugins")},
            {"prompt_description": t("List configured marketplaces")},
            {"prompt_description": t("Search a plugin in the marketplaces")},
            {"prompt_description": t("Show a plugin detail and its token cost")},
            {"section": t("Install plugins")},
            {"prompt_description": t("Install the ERPLibre preferred list")},
            {"prompt_description": t("Install a plugin by name")},
            {"prompt_description": t("Add a marketplace")},
            {"section": t("Maintenance")},
            {"prompt_description": t("Update the marketplaces and the plugins")},
            {"prompt_description": t("Uninstall a plugin")},
        ]
        help_info = self.fill_help_info(choices)

        while True:
            status = click.prompt(help_info)
            print()
            if status == "0":
                return False
            elif status == "1":
                self._claude_plugin_exec("list")
            elif status == "2":
                self._claude_plugin_exec("marketplace list")
            elif status == "3":
                self._claude_plugin_search()
            elif status == "4":
                self._claude_plugin_details()
            elif status == "5":
                self._claude_install_preferred_plugins()
            elif status == "6":
                self._claude_plugin_install_by_name()
            elif status == "7":
                self._claude_marketplace_add()
            elif status == "8":
                self._claude_plugin_update()
            elif status == "9":
                self._claude_plugin_uninstall()
            else:
                print(t("Command not found !"))

    def _claude_plugin_exec(self, args, quiet=False, capture=False):
        """Lance « claude plugin <args> », ou signale que claude est absent.

        Rend le code de sortie, ou le couple (code, lignes) quand capture est
        vrai. Le code 1 sans sortie signale l'absence de l'exécutable : rien
        n'a tourné, et l'appelant ne doit pas conclure à un échec de la
        commande elle-même.
        """
        claude = shutil.which("claude")
        if claude is None:
            print(t("The claude command is not in the PATH."))
            return (1, []) if capture else 1
        return self.execute.exec_command_live(
            f"{shlex.quote(claude)} plugin {args}",
            source_erplibre=False,
            quiet=quiet,
            return_status_and_output=capture,
        )

    def _claude_plugin_is_installed(self, name):
        """Le plugin est-il déjà posé ?

        La liste est lue telle que la CLI l'écrit, et le nom y est cherché
        comme un mot entier : « code-review » ne doit pas se reconnaître dans
        « pr-review-toolkit ». Un doute rend faux, et l'installation qui suit
        est de toute façon idempotente.
        """
        result = self._claude_plugin_exec("list", quiet=True, capture=True)
        if not isinstance(result, tuple) or result[0] != 0:
            return False
        motif = re.compile(rf"(?<![\w-]){re.escape(name)}(?![\w-])")
        return any(motif.search(ligne) for ligne in result[1])

    def _claude_install_preferred_plugins(self):
        """Pose la liste préférée d'ERPLibre après confirmation.

        L'installation passe par « -y » : la sortie de TODO est un tuyau, pas
        un terminal, et la CLI refuse sans lui toute installation qui exécute
        une commande déclarée par un marketplace. La liste est donc affichée
        AVANT la confirmation, qui est la seule occasion de la lire.
        """
        print(t("ERPLibre preferred plugins:"))
        print("-" * 62)
        for nom, raison in self._CLAUDE_PREFERRED_PLUGINS:
            print(f"  {nom:<18} {t(raison)}")
        print("-" * 62)
        if not self._is_yes(input(t("Install these plugins? (y/Y): "))):
            print(t("Nothing to do."))
            return
        for nom, _ in self._CLAUDE_PREFERRED_PLUGINS:
            print(f"\n📦 {nom}")
            if self._claude_plugin_is_installed(nom):
                print(t("Already installed, skipped."))
                continue
            self._claude_plugin_exec(f"install {shlex.quote(nom)} -y")
        print(f"\n{t('A restart of Claude Code applies the change.')}")

    def _claude_plugin_install_by_name(self):
        nom = input(t("Plugin name: ")).strip()
        if not nom:
            print(t("Nothing to do."))
            return
        self._claude_plugin_exec(f"install {shlex.quote(nom)} -y")
        print(t("A restart of Claude Code applies the change."))

    def _claude_plugin_details(self):
        nom = input(t("Plugin name: ")).strip()
        if not nom:
            print(t("Nothing to do."))
            return
        self._claude_plugin_exec(f"details {shlex.quote(nom)}")

    def _claude_plugin_uninstall(self):
        nom = input(t("Plugin name: ")).strip()
        if not nom:
            print(t("Nothing to do."))
            return
        if not self._is_yes(input(t("Uninstall this plugin? (y/Y): "))):
            print(t("Nothing to do."))
            return
        self._claude_plugin_exec(f"uninstall {shlex.quote(nom)}")
        print(t("A restart of Claude Code applies the change."))

    def _claude_marketplace_add(self):
        source = input(t("Marketplace source (URL, path or owner/repo): ")).strip()
        if not source:
            print(t("Nothing to do."))
            return
        self._claude_plugin_exec(f"marketplace add {shlex.quote(source)}")

    def _claude_plugin_update(self):
        """Met à jour les marketplaces, puis les plugins déjà posés.

        Les catalogues passent d'abord : « plugin update » installe la version
        que le catalogue local annonce, et sur un catalogue périmé il ne fait
        rien tout en sortant en 0.
        """
        self._claude_plugin_exec("marketplace update")
        for nom, _ in self._CLAUDE_PREFERRED_PLUGINS:
            if self._claude_plugin_is_installed(nom):
                self._claude_plugin_exec(f"update {shlex.quote(nom)}")
        print(t("A restart of Claude Code applies the change."))

    def _claude_marketplace_catalog(self):
        """Les plugins des marketplaces posés, en triplets (nom, source, mot).

        Le catalogue est lu sur le disque plutôt que par la CLI : la recherche
        reste possible hors ligne, et un marketplace dont le manifeste est
        illisible est sauté sans faire échouer les autres.
        """
        racine = os.path.expanduser(self._CLAUDE_MARKETPLACES_DIR)
        catalogue = []
        if not os.path.isdir(racine):
            return catalogue
        for nom_marche in sorted(os.listdir(racine)):
            manifeste = os.path.join(
                racine, nom_marche, ".claude-plugin", "marketplace.json"
            )
            try:
                with open(manifeste, encoding="utf-8") as fh:
                    contenu = json.load(fh)
            except (OSError, ValueError):
                continue
            for plugin in contenu.get("plugins", []):
                nom = plugin.get("name", "")
                if nom:
                    catalogue.append((nom, nom_marche, plugin.get("description", "")))
        return catalogue

    def _claude_plugin_search(self):
        """Cherche un mot-clé dans le nom et la description des plugins."""
        catalogue = self._claude_marketplace_catalog()
        if not catalogue:
            print(t("No marketplace is configured."))
            return
        mot = input(t("Keyword to search: ")).strip().lower()
        if not mot:
            print(t("Nothing to do."))
            return
        trouves = [
            (nom, marche, desc)
            for nom, marche, desc in catalogue
            if mot in nom.lower() or mot in desc.lower()
        ]
        if not trouves:
            print(t("No plugin matches this keyword."))
            return
        print("-" * 78)
        for nom, marche, desc in trouves:
            print(f"  {nom}@{marche}")
            if desc:
                print(f"      {desc[:70]}")
        print("-" * 78)
        print(f"{t('Total:')} {len(trouves)}")

    def prompt_execute_doc(self):
        print(f"🤖 {t('Looking for documentation?')}")
        choices = [
            {"prompt_description": t("Migration module coverage")},
            {"prompt_description": t("What change between version")},
            {"prompt_description": t("OCA guidelines")},
            {"prompt_description": t("OCA migration Odoo 19 milestone")},
        ]
        help_info = self.fill_help_info(choices)

        while True:
            status = click.prompt(help_info)
            print()
            if status == "0":
                return False
            elif status == "1":
                str_version = input("Select version to upgrade Odoo CE (5-17) : ")
                try:
                    int_version = int(str_version)
                    print(
                        "https://oca.github.io/OpenUpgrade/coverage_analysis/modules"
                        f"{int_version * 10}-{(int_version + 1) * 10}.html"
                    )
                except ValueError:
                    print(
                        "https://oca.github.io/OpenUpgrade/030_coverage_analysis.html"
                    )
            elif status == "2":
                str_version = input(
                    "Select version to show what change for Odoo CE version 8-18) : "
                )
                try:
                    int_version = int(str_version)
                    print(
                        f"https://github.com/OCA/maintainer-tools/wiki/Migration-to-version-{int_version}.0"
                    )
                except ValueError:
                    print("https://github.com/OCA/maintainer-tools/wiki")
            elif status == "3":
                print(
                    "https://github.com/OCA/odoo-community.org/blob/master/website/Contribution/CONTRIBUTING.rst"
                )
            elif status == "4":
                print("https://github.com/OCA/maintainer-tools/issues/658")
            else:
                print(t("Command not found !"))

    def execute_postgresql_upgrade(self):
        """Passe le cluster du port 5432 à la version de PostgreSQL qu'exige
        l'Odoo actif ; tout le travail est dans postgresql_upgrade."""
        postgresql_upgrade.mettre_a_niveau()

    def prompt_execute_database(self):
        print(f"🤖 {t('Make changes to databases!')}")
        choices = [
            {"section": t("Backup")},
            {"prompt_description": t("Create backup (.zip)")},
            {"prompt_description": t("Download database to create backup (.zip)")},
            {"section": t("Restore")},
            {"prompt_description": t("Restore from backup (.zip)")},
            {"section": t("Duplicate")},
            {"prompt_description": t("Duplicate a database")},
            {"section": t("PostgreSQL server")},
            {"prompt_description": t("Upgrade the PostgreSQL server")},
            {"section": t("Danger zone")},
            {"prompt_description": t("Erase databases")},
        ]
        help_info = self.fill_help_info(choices)

        while True:
            status = click.prompt(help_info)
            print()
            if status == "0":
                return False
            elif status == "1":
                self.db_manager.create_backup_from_database()
            elif status == "2":
                self.db_manager.download_database_backup_cli()
            elif status == "3":
                self.db_manager.restore_from_database()
            elif status == "4":
                self.db_manager.duplicate_database()
            elif status == "5":
                self.execute_postgresql_upgrade()
            elif status == "6":
                self.db_manager.drop_database()
            else:
                print(t("Command not found !"))

    def prompt_execute_analyse(self):
        """Analyses d'une base Odoo, en lecture seule.

        Toute LECTURE passe par une connexion psql ouverte avec
        `default_transaction_read_only=on` : c'est le serveur qui refuse
        l'écriture, pas une promesse du code.

        Une seule action écrit — installer les modules suggérés, à la fin
        de l'analyse [5]. Elle ne part jamais seule : question explicite,
        défaut à « non », liste à confirmer, et refus net si le checkout
        n'est pas sur la version de la base.
        """
        print(f"🤖 {t('Analyse a database. Reading never writes.')}")
        choices = [
            {"section": t("Structure")},
            {"prompt_description": t("Tables and database size")},
            {"section": t("Customisation")},
            {"prompt_description": t("Customised views, website copies included")},
            {"prompt_description": t("Studio and hand-made x_ fields")},
            {"section": t("Migration")},
            {"prompt_description": t("Quality of a migration, step by step")},
            {"section": t("Modules")},
            {"prompt_description": t("Modules missing from the default package")},
            {"prompt_description": t("Dependencies between modules")},
            {"section": t("Files")},
            {"prompt_description": t("Attachment files missing from the filestore")},
            {"section": t("Instance")},
            {
                "prompt_description": t(
                    "Monitoring - a backup, a remote copy or a live instance"
                )
            },
        ]
        help_info = self.fill_help_info(choices)

        while True:
            status = click.prompt(help_info)
            print()
            if status == "0":
                return False
            elif status == "1":
                self.execute_analyse_schema_size()
            elif status == "2":
                self.execute_analyse_view_custom()
            elif status == "3":
                self.execute_analyse_custom_field()
            elif status == "4":
                self.execute_analyse_migration_quality()
            elif status == "5":
                self.execute_analyse_module_package()
            elif status == "6":
                self.execute_analyse_module_dependency()
            elif status == "7":
                self.execute_analyse_filestore()
            elif status == "8":
                self.execute_analyse_monitoring()
            else:
                print(t("Command not found !"))

    def execute_analyse_module_package(self):
        """Ce que la base n'a pas, alors que l'installation par défaut l'a.

        Pas de choix « sauvegarde .zip » ici, contrairement aux autres
        analyses : l'outil interroge `ir_module_module`, qu'un zip
        n'expose pas sans restauration. Proposer l'option pour la refuser
        ensuite ferait perdre le temps de la choisir.
        """
        from script.analyse import check_module_package as modules

        database = self._analyse_select_database()
        if not database:
            return
        try:
            rapport = modules.audit(database)
        except Exception as exc:
            print(f"❌ {t('Analysis failed: ')}{exc}")
            return
        if rapport.get("unavailable"):
            print(f"❌ {t('Cannot read the database: ')}{database}")
            return
        print("\n".join(modules.render(rapport, limit=8)))
        self._analyse_offer_install(database, rapport)

        def handler(rank):
            if rank == 1:
                print("\n".join(modules.render(rapport, limit=0)))
            elif rank == 2:
                for nom in sorted(modules.read_packages()):
                    print(f"   {nom}")
            else:
                self._analyse_export_json(
                    rapport, os.path.basename(database), "module_package"
                )

        self._analyse_follow_up(
            [
                {"prompt_description": t("Show every entry")},
                {"prompt_description": t("List the known packages")},
                {"prompt_description": t("Export as JSON")},
            ],
            handler,
        )

    def execute_analyse_module_dependency(self):
        """Qui dépend de qui, pour savoir ce qu'on peut retirer.

        L'écran est ouvert par l'outil lui-même, qui retombe sur son
        rapport texte s'il ne peut pas — terminal absent, Textual absent.

        Pas d'option « sauvegarde .zip » : les dépendances vivent dans
        `ir_module_module_dependency`, qu'un zip n'expose pas sans
        restauration.
        """
        from script.analyse import check_module_dependency as dependency

        database = self._analyse_select_database()
        if not database:
            return
        print(f"⧖ {t('Reading the modules and their dependencies…')}")
        try:
            rapport = dependency.survey(database)
        except Exception as exc:
            print(f"❌ {t('Analysis failed: ')}{exc}")
            return
        if rapport.get("unavailable"):
            print(f"❌ {t('Cannot read the database: ')}{database}")
            return
        try:
            from script.analyse.check_module_dependency_tui import run_tui
        except Exception:
            run_tui = None
        if not (run_tui and run_tui(rapport)):
            # Borné : une base porte trois mille modules, et déverser six
            # mille lignes dans le menu n'est pas un repli.
            print("\n".join(dependency.render_text(rapport, limit=8, cap=40)))

        def handler(rank):
            if rank == 1:
                print("\n".join(dependency.render_text(rapport, limit=0)))
            else:
                self._analyse_export_json(
                    rapport, os.path.basename(database), "module_dependency"
                )

        self._analyse_follow_up(
            [
                {"prompt_description": t("Show every entry")},
                {"prompt_description": t("Export as JSON")},
            ],
            handler,
        )

    def execute_analyse_filestore(self):
        """Ce qui manque au filestore, et ce qu'on peut encore récupérer.

        Pas d'option « sauvegarde .zip » : l'outil compare une BASE à son
        filestore, et un zip porte les deux ensemble par construction —
        il n'y a rien à y trouver.
        """
        from script.analyse import check_filestore as filestore

        database = self._analyse_select_database()
        if not database:
            return
        print(f"⧖ {t('Scanning filestores and backups…')}")
        try:
            rapport = filestore.audit(database)
        except Exception as exc:
            print(f"❌ {t('Analysis failed: ')}{exc}")
            return
        if rapport.get("unavailable"):
            print(f"❌ {t('Cannot read the database: ')}{database}")
            return
        etat = {"rapport": rapport}
        print("\n".join(filestore.render(rapport, limit=20)))

        def relire():
            """Relire APRÈS une réparation.

            Sans cela « Tout afficher » rejouait le rapport d'avant :
            on purgeait, on relisait, et l'on voyait encore ce qui
            venait de disparaître. Pire, on repurgeait des lignes déjà
            effacées en croyant le travail inachevé.
            """
            print(f"⧖ {t('Scanning filestores and backups…')}")
            etat["rapport"] = filestore.audit(database)

        def handler(rank):
            if rank == 1:
                print("\n".join(filestore.render(etat["rapport"], limit=0)))
            elif rank == 2:
                if self._filestore_purge_dead(database, etat["rapport"]):
                    relire()
            elif rank == 3:
                if self._filestore_tidy_nested(etat["rapport"]):
                    relire()
            else:
                self._analyse_export_json(
                    etat["rapport"], os.path.basename(database), "filestore"
                )

        self._analyse_follow_up(
            [
                {"prompt_description": t("Show every entry")},
                {
                    "prompt_description": t(
                        "🧹 Purge attachments whose field no longer exists"
                    )
                },
                {
                    "prompt_description": t(
                        "🧹 Tidy the nested filestore Odoo never reads"
                    )
                },
                {"prompt_description": t("Export as JSON")},
            ],
            handler,
        )

    def _filestore_purge_dead(self, database, rapport):
        """Effacer les pièces jointes dont le champ a disparu.

        La seule ÉCRITURE en base de tout le menu Analyse. Elle porte sur
        des lignes que plus rien ne lit — `res.country.image` est devenu
        `image_url`, calculé, en 13 — mais elle reste une suppression :
        question explicite, défaut à « non », et le compte est relu avant
        de partir.
        """
        from script.analyse import check_filestore as filestore
        from script.todo import auto_ask

        lignes = rapport["groups"]["dead_field"]
        sql = filestore.purge_dead_sql(rapport)
        if not sql:
            print(f"ℹ️  {t('Nothing to purge.')}")
            return False
        print()
        for texte in filestore.summarise(lignes):
            print(f"   {texte}")
        question = (
            f"💬 {t('Delete these')} {len(lignes)}"
            f" {t('attachment row(s) for good?')} (y/N) : "
        )
        if auto_ask.ask(question, default="n").strip().lower() not in (
            "y",
            "yes",
            "o",
        ):
            print(f"ℹ️  {t('Nothing was deleted.')}")
            return False
        status, sortie = self.execute.exec_command_live(
            f'psql -d {database} -c "{sql}"',
            source_erplibre=False,
            single_source_erplibre=True,
            return_status_and_output=True,
        )
        if status:
            print(f"❌ {t('The purge failed.')}")
            return False
        # Le nombre ANNONCÉ par PostgreSQL, pas celui qu'on espérait :
        # rejouer une purge déjà faite rendait « DELETE 0 » et l'outil
        # se félicitait quand même d'avoir supprimé.
        efface = filestore.rows_deleted(sortie)
        if efface is None:
            print(f"⚠ {t('The purge ran but said nothing.')}")
            return True
        print(f"✅ {efface} {t('attachment row(s) deleted.')}")
        return True

    def _filestore_tidy_nested(self, rapport):
        """Remonter ce qui manque, effacer les doublons purs.

        Deux tas, deux gestes. Écraser un fichier présent par une copie
        identique ne gagnerait rien et brouillerait la trace ; c'est
        pourquoi les doublons sont comptés à part et jamais déplacés.
        """
        from script.analyse import check_filestore as filestore
        from script.todo import auto_ask

        remonter, doublons = filestore.tidy_nested_plan(rapport)
        if not remonter and not doublons:
            print(f"ℹ️  {t('No nested filestore to tidy.')}")
            return False
        print()
        print(f"   {len(remonter)} {t('file(s) to move up')}")
        print(f"   {len(doublons)} {t('pure duplicate(s) to delete')}")
        print(f"   {t('Directory:')} {filestore.nested_dir(rapport)}")
        if auto_ask.ask(
            f"💬 {t('Go ahead?')} (y/N) : ", default="n"
        ).strip().lower() not in ("y", "yes", "o"):
            print(f"ℹ️  {t('Nothing was moved.')}")
            return False
        deplaces, effaces = filestore.tidy_nested(rapport, remonter, doublons)
        print(
            f"✅ {deplaces} {t('moved up')}, {effaces}"
            f" {t('duplicate(s) removed')}."
        )
        return True

    def _analyse_offer_install(self, database, rapport):
        """Proposer d'installer ce qui manque, quand c'est installable.

        Seuls les modules « available » sont offerts. Le dire est
        nécessaire : le rapport vient d'en annoncer onze, la liste n'en
        montre qu'un, et sans un mot on croirait à un bogue.

        C'est la seule écriture de tout le menu Analyse, d'où trois
        garde-fous : la version du checkout doit être celle de la base —
        un Odoo 18 lancé sur une base 12 la réécrit avant d'échouer —, la
        question par défaut est « non », et la liste choisie est
        confirmée avant que rien ne parte.
        """
        from script.analyse import check_module_package as modules
        from script.odoo.migration import database_cleanup
        from script.todo import auto_ask

        candidats = modules.installable(rapport)
        if not candidats:
            return
        autres = len(modules.missing(rapport)) - len(candidats)

        souci = database_cleanup.require_matching_version(database)
        if souci:
            print(f"\n⚠ {souci}")
            print(f"   {t('Cannot install from here.')}")
            return

        print()
        detail = f" ({autres} {t('need repair first')})" if autres else ""
        question = (
            f"💬 {t('Install some of the')} {len(candidats)}"
            f" {t('suggested module(s) waiting in this database?')}{detail}"
            f" (y/N) : "
        )
        if auto_ask.ask(question, default="n").strip().lower() not in (
            "y",
            "yes",
            "o",
        ):
            return

        print()
        for rang, nom in enumerate(candidats, start=1):
            print(f"   [{rang}] {nom}")
        print(f"   [a] {t('every one of them')}")
        print(f"   {t('Enter = cancel')}")
        choisis, refuses = modules.parse_selection(
            auto_ask.ask(f"💬 {t('Numbers, space separated:')} ", default=""),
            candidats,
        )
        # Un jeton refusé n'est JAMAIS avalé : en demander cinq et en
        # recevoir quatre sans un mot ferait croire l'installation faite.
        if refuses:
            print(f"⚠ {t('Ignored, not in the list:')} {' '.join(refuses)}")
        if not choisis:
            print(f"ℹ️  {t('Nothing selected.')}")
            return

        print()
        print(f"   {t('About to install into')} {database} :")
        print(f"       {', '.join(choisis)}")
        if auto_ask.ask(
            f"💬 {t('Go ahead?')} (y/N) : ", default="n"
        ).strip().lower() not in ("y", "yes", "o"):
            print(f"ℹ️  {t('Nothing selected.')}")
            return
        self.execute.exec_command_live(
            f"./script/addons/install_addons.sh {database} {','.join(choisis)}",
            source_erplibre=False,
            single_source_erplibre=True,
        )

    def execute_analyse_migration_quality(self):
        """Ce qu'une migration a gagné et perdu, palier par palier.

        Appelé comme les autres analyses — même interpréteur, aucun
        sous-processus — mais l'écran plein est ouvert par l'outil
        lui-même, qui sait retomber sur son rapport texte s'il ne peut pas.

        Lecture seule de bout en bout : les bases de palier sont parfois la
        seule copie qui reste d'un état intermédiaire.
        """
        from script.analyse import check_migration_quality as quality

        dct = quality.read_progression()
        if not quality.chain(dct):
            print(f"\nℹ️  {t('No migration in progress.')}")
            return
        try:
            lst = quality.survey(
                dct, echo=lambda texte: print(f"⧖ {texte}", flush=True)
            )
        except Exception as exc:
            print(f"❌ {t('Analysis failed: ')}{exc}")
            return
        try:
            from script.analyse.check_migration_quality_tui import run_tui
        except Exception:
            run_tui = None
        if not (run_tui and run_tui(lst)):
            print(quality.render_text(lst))

    def _analyse_select_source(self):
        """(est_une_sauvegarde, cible), ou None si l'on renonce.

        La sauvegarde n'est pas un cas dégradé : restaurer celle d'une
        instance Enterprise sur une installation Community échoue — Odoo veut
        charger des modules qu'on n'a pas — donc c'est souvent la SEULE façon
        de lire ce qu'elle contient.
        """
        print()
        print(f"[1] {t('A database')}")
        print(f"[2] {t('A backup .zip, without restoring it')}")
        print(f"{retour(t('Back'))}")
        answer = click.prompt(t("Command:"), prompt_suffix=" ")
        print()
        if answer == "1":
            database = self._analyse_select_database()
            return (False, database) if database else None
        if answer == "2":
            path = self.db_manager.select_backup_path()
            return (True, path) if path else None
        return None

    def _analyse_select_database(self):
        """Faire choisir la base à analyser, ou None si on abandonne."""
        database = self.db_manager.select_database()
        return database or None

    def _analyse_json_path(self, database, tool):
        """Où écrire un export JSON. Le dossier est créé au besoin."""
        directory = os.path.join("private", "analyse", database)
        os.makedirs(directory, exist_ok=True)
        return os.path.join(directory, f"{tool}.json")

    def _analyse_export_json(self, data, database, tool):
        """Écrire le résultat brut, et dire où.

        Sous `private/`, qui ne se versionne que sur un dépôt privé, jamais
        sur le dépôt public principal : un rapport d'analyse porte des noms
        de vues, de champs et de sociétés du client.
        """
        path = self._analyse_json_path(database, tool)
        with open(path, "w", encoding="utf-8") as handle:
            json.dump(data, handle, indent=2, ensure_ascii=False, default=str)
        print(f"✅ {t('Written to: ')}{path}")

    def _analyse_follow_up(self, choices, handler):
        """Boucle « aller plus loin » après une analyse.

        Le rapport suggérait « utilisez -v », « --exact », « ajoutez --diff ».
        Dans un menu, c'est demander à l'utilisateur de sortir et de retaper
        une commande pour obtenir ce que le menu pouvait lui offrir. Les
        options sont donc devenues des entrées, et les conseils en ligne de
        commande ne s'affichent plus que dans la vraie ligne de commande.
        """
        help_info = self.fill_help_info([{"section": t("Go further")}] + choices)
        while True:
            status = click.prompt(help_info)
            print()
            if status == "0":
                return
            try:
                rank = int(status)
            except ValueError:
                rank = 0
            if not 1 <= rank <= len(choices):
                print(t("Command not found !"))
                continue
            if handler(rank) is False:
                return

    def execute_analyse_schema_size(self):
        """Poids de la base et tables qu'aucun modèle installé ne réclame.

        L'outil est importé et appelé, pas lancé en sous-processus : `todo.py`
        tourne déjà sous le même interpréteur, donc le sous-processus
        n'apporterait aucun isolement et coûterait un second démarrage.

        Contrepartie assumée de cet appel direct : une exception remonterait
        dans la boucle du menu et ferait sortir du TODO. D'où le `try`.
        """
        from script.analyse import analyse_schema_size as analyse

        target = self._analyse_select_source()
        if not target:
            return
        is_backup, database = target
        state = {"data": None, "exact": is_backup}

        def run(exact=False):
            try:
                state["data"] = (
                    analyse.collect_from_backup(database)
                    if is_backup
                    else analyse.collect(database, exact=exact)
                )
                state["exact"] = exact or is_backup
            except Exception as exc:
                print(f"❌ {t('Analysis failed: ')}{exc}")
                return False
            return True

        if not run():
            return
        print(analyse.render(state["data"], hints=False))

        def handler(rank):
            data = state["data"]
            if rank == 1:
                print(analyse.render(data, verbose=True, hints=False))
            elif rank == 2:
                print(f"⏳ {t('Counting rows exactly, one scan per table…')}")
                if run(exact=True):
                    print(analyse.render(state["data"], hints=False))
            else:
                self._analyse_export_json(
                    data, os.path.basename(database), "schema_size"
                )

        self._analyse_follow_up(
            [
                {"prompt_description": t("Show every table")},
                {"prompt_description": t("Count rows exactly (full scan)")},
                {"prompt_description": t("Export as JSON")},
            ],
            handler,
        )

    def execute_analyse_view_custom(self):
        """Vues qui ne viennent pas telles quelles d'un module, COW comprises."""
        from script.analyse import analyse_view_custom as analyse

        target = self._analyse_select_source()
        if not target:
            return
        is_backup, database = target
        state = {"data": None}

        def run(**kwargs):
            try:
                # Une sauvegarde compare déjà ses copies COW à la lecture :
                # les deux arch sont dans le dump, il n'y a rien à demander.
                state["data"] = (
                    analyse.collect_from_backup(database)
                    if is_backup
                    else analyse.collect(database, **kwargs)
                )
            except Exception as exc:
                print(f"❌ {t('Analysis failed: ')}{exc}")
                return False
            return True

        if not run():
            return
        print(analyse.render(state["data"], hints=False))
        if not state["data"]["findings"]:
            return

        # Comparer exige un registre Odoo chargé. Une sauvegarde n'en a pas,
        # et rien ne peut l'y ajouter : proposer quand même la comparaison
        # ferait trois entrées qui ne répondent pas, et une quatrième qui
        # réclamerait indéfiniment une comparaison impossible.
        can_compare = not is_backup
        state["tried"] = False

        def compare(scope):
            print(f"⏳ {t('Loading the Odoo registry, this takes a moment…')}")
            if not run(with_diff=True, scope=scope):
                return
            state["tried"] = True
            data = state["data"]
            print(analyse.render(data, hints=False))
            if data["compared_with_module_source"] and not [
                row for row in data["findings"] if row.get("differs")
            ]:
                print(f"✅ {t('No view differs from its module source.')}")

        def browse():
            """Ouvrir l'écran, ou dire précisément ce qui l'en empêche.

            Trois raisons distinctes, trois messages. Répondre « comparez
            d'abord » à quelqu'un qui vient de comparer lui reproche ce que
            l'outil n'a pas pu faire, et le laisse recommencer sans fin.
            """
            data = state["data"]
            if not state["tried"]:
                print(f"ℹ️  {t('Compare first, then browse.')}")
            elif not data.get("compared_with_module_source"):
                print(
                    f"⚠️  {t('No reference arch, so nothing was compared: ')}"
                    f"{data.get('arch_ref_error') or ''}"
                )
            elif not [row for row in data["findings"] if row.get("differs")]:
                print(f"✅ {t('No view differs from its module source.')}")
            elif not analyse.open_tui(data):
                print(analyse.render(data, verbose=True, hints=False))

        lst_choice = [{"prompt_description": t("Show every view")}]
        # La comparaison des copies COW n'a besoin d'aucun registre : les deux
        # arch sont dans la base, appariées par leur clé. Elle est donc offerte
        # partout, y compris sur une sauvegarde et sur une base dont la version
        # diffère du checkout — là où l'autre comparaison est refusée.
        has_cow = bool(state["data"]["counts"].get("website_cow_copy"))
        if has_cow:
            lst_choice.append(
                {
                    "prompt_description": t(
                        "Compare the website copies with the view they shadow"
                    )
                }
            )
        if can_compare:
            lst_choice += [
                {
                    "prompt_description": t(
                        "Compare the flagged views with the module source"
                    )
                },
                {"prompt_description": t("Compare every view (slower, noisier)")},
                {"prompt_description": t("Browse the differences (TUI)")},
            ]
        lst_choice.append({"prompt_description": t("Export as JSON")})

        def compare_cow():
            if not run(with_cow_diff=True):
                return
            state["tried"] = True
            data = state["data"]
            print(analyse.render(data, hints=False))
            n = data.get("n_cow_compared") or 0
            n_diff = len([r for r in data["findings"] if r.get("differs")])
            print(
                f"  {n} {t('website copies compared with their module view,')}"
                f" {n_diff} {t('differ.')}"
            )

        def handler(rank):
            data = state["data"]
            offset = 1 if has_cow else 0
            if rank == 1:
                print(analyse.render(data, verbose=True, hints=False))
            elif has_cow and rank == 2:
                compare_cow()
            elif rank == len(lst_choice):
                self._analyse_export_json(
                    data, os.path.basename(database), "view_custom"
                )
            elif can_compare and rank == 2 + offset:
                compare("flagged")
            elif can_compare and rank == 3 + offset:
                compare("all")
            elif can_compare and rank == 4 + offset:
                browse()

        self._analyse_follow_up(lst_choice, handler)

    def execute_analyse_custom_field(self):
        """Champs et modèles ajoutés hors module : Studio, ou faits à la main.

        Deux provenances, parce que la plus utile est souvent la sauvegarde :
        restaurer celle d'une instance Enterprise sur une installation
        Community échoue — Odoo veut charger des modules qu'on n'a pas — alors
        que les champs Studio ne sont que des lignes de `ir_model_fields`, et
        qu'un dump.sql est du texte.
        """
        from script.analyse import analyse_custom_field as analyse

        target = self._analyse_select_source()
        if not target:
            return
        is_backup, database = target
        try:
            data = (
                analyse.collect_from_backup(database)
                if is_backup
                else analyse.collect(database)
            )
        except Exception as exc:
            print(f"❌ {t('Analysis failed: ')}{exc}")
            return
        print(analyse.render(data, hints=False))
        if not data["fields"] and not data["models"]:
            return

        def handler(rank):
            if rank == 1:
                print(analyse.render(data, verbose=True, hints=False))
            else:
                self._analyse_export_json(
                    data, os.path.basename(database), "custom_field"
                )

        self._analyse_follow_up(
            [
                {"prompt_description": t("Show every field")},
                {"prompt_description": t("Export as JSON")},
            ],
            handler,
        )

    def execute_analyse_monitoring(self):
        """Ausculter une instance dont la base n'est pas forcément ici.

        Les analyses existent déjà ; ce qui manquait est le chemin d'avant.
        Une sauvegarde, locale ou distante, se RESTAURE — après quoi tout
        ce que le dépôt sait faire s'applique. Une instance vivante, non :
        on n'a pas la base, on a une session, et ce que RPC laisse lire est
        un sous-ensemble. L'écran de choix le dit au lieu de proposer des
        analyses qui échoueraient à l'ouverture.
        """
        from script.analyse import monitoring, monitoring_tui

        print(f"🛰  {t('Inspect an instance.')}")
        source = self._monitoring_select_source()
        if not source:
            return
        kind, target = source
        print()
        print(monitoring.describe_source(kind, target))
        print()

        choix = monitoring_tui.run_tui(kind, target)
        if not choix:
            return
        analyse = monitoring.analysis_by_key(choix)
        if not analyse:
            return
        if kind not in analyse["kinds"]:
            print(f"✖ {t('Not available for this source.')}")
            return
        extra = None
        if analyse.get("asks_expect"):
            extra = ["--expect", self._monitoring_expect(kind)]
        if analyse.get("writes"):
            self._monitoring_write_flow(analyse, target)
            return
        monitoring.run_analysis(analyse, target, extra=extra)

    def _monitoring_write_flow(self, analyse, database):
        """La seule analyse qui écrit : montrer, puis demander.

        On lance TOUJOURS la marche à blanc d'abord, et l'on demande
        ensuite. Une question posée avant de savoir ce qui sera touché
        n'est pas un consentement : c'est un pari. Le rapport dit combien
        de modèles et de colonnes, et lesquels sont traduits ou uniques.

        La confirmation redemande le NOM de la base. Une frappe sur « o »
        se tape par réflexe ; recopier un nom long oblige à regarder ce
        qu'on détruit.

        Rend VRAI seulement si l'écriture a eu lieu. L'appelant qui tire
        une sauvegarde derrière en a besoin : sans distinction, un
        renoncement produisait un zip de la base NON anonymisée, annoncé
        comme le résultat d'une anonymisation.

        Les codes de sortie de la marche à blanc sont un CONTRAT, et le
        travail s'annonce par un code À LUI — voir `anonymize.SORTIE_*`.
        Lire « tout ce qui n'est ni 0 ni 2 » comme du travail faisait
        demander la confirmation destructrice après une trace Python,
        laquelle sort en 1, puis « appliquer » un plan jamais calculé.
        """
        from script.analyse import anonymize, monitoring

        choix = self._monitoring_anonymize_options()
        if choix is None:
            return False
        print()
        code = monitoring.run_analysis(analyse, database, extra=choix)
        if code != anonymize.SORTIE_A_FAIRE:
            if code == anonymize.SORTIE_RIEN:
                # Demander de retaper le nom d'une base qu'on ne touchera
                # pas obtient un consentement sans objet, et l'appelant
                # tirait ensuite une sauvegarde de la base INTACTE en
                # l'annonçant anonymisée.
                print(f"↩️  {t('Nothing to anonymise: nothing to confirm.')}")
            elif code != anonymize.SORTIE_REFUS:
                print(f"❌ {t('The dry run ended on an unexpected code:')} {code}")
            return False
        print()
        print(
            f"⚠️  {t('This DESTROYS the data of')} '{database}'"
            f" — {t('there is no undo.')}"
        )
        tape = input(
            f"💬 {t('Type the database name to confirm (empty to cancel): ')}"
        ).strip()
        if tape != database:
            print(f"↩️  {t('Cancelled: nothing was written.')}")
            return False
        # SEUL le code de succès vaut « l'écriture a eu lieu » : un plan
        # devenu vide entre les deux passes rend SORTIE_SANS_EFFET, et non
        # le 0 que psql donnait sur un script vide.
        return (
            monitoring.run_analysis(
                analyse,
                database,
                extra=choix + ["--apply", "--confirm", database],
            )
            == anonymize.SORTIE_RIEN
        )

    def _monitoring_anonymize_options(self):
        """Le mode et ses listes, ou None si l'on renonce."""
        print()
        print(f"[1] {t('Hybrid: the default personal-data models, adjusted')}")
        print(f"[2] {t('Whitelist: only the models I name')}")
        print(f"[3] {t('Blacklist: every model except those I name')}")
        print(f"{retour(t('Back'))}")
        answer = click.prompt(t("Command:"), prompt_suffix=" ")
        print()
        mode = {"1": "hybrid", "2": "whitelist", "3": "blacklist"}.get(answer)
        if not mode:
            return None
        extra = ["--mode", mode]
        invite = (
            t("Models to ADD, comma separated (empty for none): ")
            if mode != "blacklist"
            else t("Models to EXCLUDE, comma separated: ")
        )
        noms = input(f"💬 {invite}").strip()
        if noms:
            extra += ["--exclude" if mode == "blacklist" else "--models", noms]
        elif mode == "whitelist":
            print(f"❌ {t('A whitelist with no model would do nothing.')}")
            return None
        # Les logins RESTENT par défaut : on anonymise pour pouvoir
        # partager une copie UTILISABLE, et tout randomiser empêcherait
        # quiconque de s'y connecter.
        if self._is_yes(input(f"💬 {t('Anonymise the logins too? (y/N): ')}")):
            extra.append("--include-logins")
        # Le calibre échange une garantie contre une autre : l'étendue
        # mesurée protège les bornes que le CODE d'Odoo impose — une heure
        # de la journée, une probabilité — et la largeur sert un export
        # relu à l'œil. L'invite le dit avant de demander.
        print(f"   {t('Keeping the digit count drops the measured extent.')}")
        if self._is_yes(input(f"💬 {t('Keep the digit count? (y/N): ')}")):
            extra.append("--keep-digits")
        mots = input(
            f"💬 {t('Python file declaring MOTS (empty for the built-in): ')}"
        ).strip()
        if mots:
            if not os.path.isfile(os.path.expanduser(mots)):
                print(f"❌ {t('No such file: ')}{mots}")
                return None
            extra += ["--words", os.path.expanduser(mots)]
        return extra

    def _monitoring_expect(self, kind):
        """Copie de développement, ou instance en service ?

        Zéro cron actif est le SUCCÈS attendu d'une copie et une panne
        totale sur une production ; zéro serveur de courriel rassure sur
        l'une et condamne l'autre. Deviner à la place de l'utilisateur,
        c'est afficher du rouge sur ce qu'il vient de demander — et l'on
        cesse alors de lire le rapport.
        """
        from script.analyse import check_instance_state, monitoring

        if kind == monitoring.KIND_LIVE:
            return check_instance_state.LIVE
        print()
        print(f"[1] {t('A development copy (restored, neutralised)')}")
        print(f"[2] {t('An instance in service')}")
        answer = click.prompt(t("Command:"), prompt_suffix=" ")
        print()
        return check_instance_state.LIVE if answer == "2" else check_instance_state.COPY

    def _monitoring_select_source(self):
        """(genre, cible), ou None si l'on renonce.

        Le zip et la sauvegarde distante mènent tous deux à une base
        restaurée : passé la restauration, ils ne se distinguent plus, et
        le reste du code n'a pas à savoir d'où ils venaient.
        """
        from script.analyse import monitoring

        print()
        # La base locale d'abord : c'est la provenance la plus directe, et
        # `_analyse_select_source` du même menu range déjà la base avant la
        # sauvegarde. Deux ordres différents dans un même menu se paient en
        # hésitation à chaque usage.
        print(f"[1] {t('A local database')}")
        print(f"[2] {t('A local backup .zip')}")
        print(f"[3] {t('A remote backup (https + master password)')}")
        print(f"[4] {t('A live remote instance')}")
        print(f"{retour(t('Back'))}")
        answer = click.prompt(t("Command:"), prompt_suffix=" ")
        print()
        if answer == "1":
            database = self.db_manager.select_database()
            return (monitoring.KIND_DATABASE, database) if database else None
        if answer == "2":
            path = self.db_manager.select_backup_path()
            database = self._monitoring_restore(path) if path else None
            return (monitoring.KIND_DATABASE, database) if database else None
        if answer == "3":
            status, path, _name = self.db_manager.download_database_backup_cli()
            if status or not path or not os.path.isfile(path):
                print(f"❌ {t('The download did not produce a usable file.')}")
                return None
            database = self._monitoring_restore(path)
            return (monitoring.KIND_DATABASE, database) if database else None
        if answer == "4":
            return self._monitoring_live()
        return None

    def _monitoring_live(self):
        """Se connecter pour de bon, ou ne pas prétendre l'être.

        Une faute dans l'URL ou dans la clé ne se verrait sinon qu'à la
        première analyse, et passerait pour un défaut de l'analyse.
        """
        import getpass

        from script.analyse import monitoring

        base_url = input(t("Instance URL (ex. https://example.com): ")).strip()
        if not base_url:
            return None
        database = input(t("Database name on that instance: ")).strip()
        if not database:
            return None
        login = input(t("User login: ")).strip()
        if not login:
            return None
        print()
        print(f"[1] {t('An API key')}")
        print(f"[2] {t('A password')}")
        genre = click.prompt(t("Command:"), prompt_suffix=" ")
        secret = getpass.getpass(t("API key: ") if genre == "1" else t("Password: "))
        if not secret:
            return None
        try:
            uid, version = monitoring.live_connect(base_url, database, login, secret)
        except Exception as exc:
            print(f"❌ {t('Cannot connect: ')}{exc}")
            return None
        print(f"✅ {t('Connected as uid')} {uid}, {t('Odoo')} {version}")
        return (monitoring.KIND_LIVE, f"{base_url} · {database}")

    def _monitoring_restore(self, zip_path):
        """Restaurer la sauvegarde, puis DIRE ce que la neutralisation a pris.

        Une base dont le nom annonce la neutralisation peut n'en porter
        aucune trace : `database.is_neutralized` absent, des crons encore
        actifs, un domaine de courriel toujours en place. Poser la question,
        recevoir oui et ne rien vérifier reproduit exactement cette illusion
        — on relit donc la base.
        """
        from script.analyse import monitoring
        from script.database import db_duplicate

        image = self._monitoring_image_name(zip_path)
        if not image:
            return None
        defaut = image
        database = input(f"💬 {t('Database name (default=')}{defaut}) : ").strip()
        database = database or defaut

        neutralise = (
            input(f"💬 {t('Neutralize the database (Y/n, default: Y)? ')}")
            .strip()
            .lower()
        )
        neutraliser = neutralise != "n"
        more_arg = ""
        if neutraliser:
            # Avant Odoo 16, odoo_db_legacy.py refuse « --neutralize » :
            # update_prod_to_dev.sh neutralise alors seul, plus bas.
            if db_duplicate.supporte_neutralisation():
                more_arg = "--neutralize "
            database += "_neutralize"
        else:
            # Refuser est un choix légitime — reproduire un bug de cron
            # sur une copie en est un — mais il faut savoir ce que la
            # copie pourra faire depuis cette machine.
            print(
                f"⚠  {t('Not neutralized: this copy can send mail and run')}"
                f" {t('its crons from this machine.')}"
            )

        status, _ = self.execute.exec_command_live(
            f"python3 ./script/database/db_restore.py -d {database} "
            f"{more_arg}--ignore_cache --image {image}",
            return_status_and_output=True,
            single_source_erplibre=True,
            source_erplibre=False,
        )
        if status:
            print(f"❌ {t('The restore failed.')}")
            return None
        if neutraliser:
            status, _ = self.execute.exec_command_live(
                f"./script/addons/update_prod_to_dev.sh {database}",
                return_status_and_output=True,
                single_source_erplibre=True,
                source_erplibre=False,
            )
            print()
            print(
                monitoring.neutralize_report(
                    monitoring.neutralize_state(database), colour=True
                )
            )
            if status:
                # Le compte test/test vient de `user_test`, posé par ce
                # script. S'il n'a pas fini, l'annoncer quand même enverrait
                # se heurter à un refus d'authentification.
                print(
                    f"⚠  {t('update_prod_to_dev did not finish: do not')}"
                    f" {t('count on the test/test account.')}"
                )
            else:
                print(f"ℹ️  {t('You can log in with test / test.')}")
        return database

    def _monitoring_image_name(self, zip_path):
        """db_restore veut un NOM sous image_db/, pas un chemin.

        Une sauvegarde qui vient d'ailleurs n'est donc pas restaurable telle
        quelle. Plutôt que de recopier plusieurs gigaoctets, on propose un
        lien — et on le demande, parce que cela pose un fichier dans un
        répertoire qui n'est pas à nous.
        """
        image_db = os.path.join(os.getcwd(), "image_db")
        nom = os.path.basename(zip_path)
        if nom.endswith(".zip"):
            nom = nom[:-4]
        if os.path.dirname(os.path.abspath(zip_path)) == image_db:
            return nom
        cible = os.path.join(image_db, f"{nom}.zip")
        if os.path.exists(cible):
            print(f"ℹ️  {t('Using the file already in image_db: ')}{cible}")
            return nom
        answer = (
            input(
                f"💬 {t('db_restore only reads image_db/. Link it there')}"
                f" ({cible}) (Y/n)? "
            )
            .strip()
            .lower()
        )
        if answer == "n":
            return None
        try:
            os.makedirs(image_db, exist_ok=True)
            os.symlink(os.path.abspath(zip_path), cible)
        except OSError as exc:
            print(f"❌ {t('Cannot link into image_db: ')}{exc}")
            return None
        print(f"🔗 {cible}")
        return nom

    def prompt_execute_process(self):
        print(f"🤖 {t('Manage execution processes!')}")
        choices = [
            {"prompt_description": t("Kill Odoo process from actual port")},
            {"prompt_description": t("Kill git daemon server process")},
        ]
        help_info = self.fill_help_info(choices)

        while True:
            status = click.prompt(help_info)
            print()
            if status == "0":
                return False
            elif status == "1":
                self.process_kill_from_port()
            elif status == "2":
                self.process_kill_git_daemon()
            else:
                print(t("Command not found !"))

    def process_kill_git_daemon(self):
        self.execute.exec_command_live(
            "pkill -f 'git daemon'",
            source_erplibre=False,
        )
        print(t("Git daemon process killed."))

    def prompt_execute_uninstall(self):
        print(f"🤖 {t('Remove what an Odoo version installed!')}")
        choices = [
            {"prompt_description": t("Remove an Odoo version")},
            {"prompt_description": t("Remove every Odoo version")},
        ]
        help_info = self.fill_help_info(choices)

        while True:
            status = click.prompt(help_info)
            print()
            if status == "0":
                return False
            elif status == "1":
                self.uninstall_odoo_version()
            elif status == "2":
                self.uninstall_odoo_version(tout=True)
            else:
                print(t("Command not found !"))

    def uninstall_odoo_version(self, tout=False):
        """Lance script/version/odoo_version_remove.py dans ce terminal : il
        affiche son plan et demande lui-même la confirmation. La version
        active n'est pas proposée, le script la refuse hors de --all."""
        from script.version import odoo_version_remove

        argv = ["--all"]
        if not tout:
            active = odoo_version_remove.lire_active(".")
            choix = [
                v for v in odoo_version_remove.versions_connues(".") if v != active
            ]
            if not choix:
                print(t("No Odoo version to remove besides the active one."))
                return
            for i, version in enumerate(choix, 1):
                print(f"[{i}] {version}")
            print(f"{retour(t('Back'))}")
            versions = odoo_version_remove.versions_choisies(
                input(t("Versions to remove, numbers separated by spaces: ")),
                choix,
            )
            if not versions:
                if versions is None:
                    print(t("Command not found !"))
                return
            argv = [a for v in versions for a in ("--version", v)]
        todo_journal.lancer_au_terminal(
            [
                os.path.join(".venv.erplibre", "bin", "python"),
                os.path.join("script", "version", "odoo_version_remove.py"),
                *argv,
            ]
        )

    def prompt_execute_image_db(self):
        print(f"🤖 {t('Database images for a quick installation!')}")
        choices = [
            {"prompt_description": t("List the images of an Odoo version")},
            {"prompt_description": t("Regenerate every image of an Odoo version")},
            {"prompt_description": t("Regenerate one image")},
        ]
        help_info = self.fill_help_info(choices)

        while True:
            status = click.prompt(help_info)
            print()
            if status == "0":
                return False
            elif status == "1":
                self.image_db_list()
            elif status == "2":
                self.image_db_regenerate(tout=True)
            elif status == "3":
                self.image_db_regenerate(tout=False)
            else:
                print(t("Command not found !"))

    def _image_db_choose_version(self, generer):
        """La version d'Odoo choisie parmi celles qui ont des images, ou
        None. Une image se génère avec l'Odoo ACTIF — odoo_bin.sh suit
        .erplibre-version et config.conf — : pour `generer`, la version doit
        être installée, et une autre que l'active n'est retenue qu'après le
        passage à elle, proposé ici (make switch_odoo_<N>)."""
        from script.database import image_db

        versions = image_db.versions_with_images(image_db.load_image_config())
        # get_odoo_version nomme les versions comme leurs dossiers,
        # « odoo18.0 » ; celles des images sont nues, « 18.0 ».
        _entries, installees, active = get_odoo_version()
        installees = {v.removeprefix("odoo") for v in installees}
        active = (active or "").removeprefix("odoo")
        for i, version in enumerate(versions, 1):
            marques = []
            if version in installees:
                marques.append(t("Odoo version installed"))
            if version == active:
                marques.append(t("Odoo version active"))
            suffixe = f" ({', '.join(marques)})" if marques else ""
            print(f"[{i}] Odoo {version}{suffixe}")
        print(f"{retour(t('Back'))}")
        reponse = input(t("Odoo version of the images: ")).strip()
        if not reponse.isdigit() or not 0 < int(reponse) <= len(versions):
            return None
        version = versions[int(reponse) - 1]
        if not generer or version == active:
            return version
        if version not in installees:
            print(
                t("Odoo %s is not installed: install it first (TODO › Installation).")
                % version
            )
            return None
        majeure = version.split(".")[0]
        if not self._is_yes(
            input(
                t(
                    "The images are generated with the active Odoo: switch to"
                    " Odoo %s now (make switch_odoo_%s)? [y/N] "
                )
                % (version, majeure)
            )
        ):
            return None
        status = self.execute.exec_command_live(
            f"make switch_odoo_{majeure}", source_erplibre=False
        )
        return version if status == 0 else None

    def image_db_list(self):
        version = self._image_db_choose_version(generer=False)
        if version:
            self.execute.exec_command_live(
                f"{IMAGE_DB_BIN} --odoo_version {version} --show_list_only",
                source_erplibre=False,
            )

    def image_db_regenerate(self, tout):
        """Regénère les images de `image_db/` d'une version : toutes, comme
        make image_db_create_all_parallel, ou celle que l'on choisit."""
        from script.database import image_db

        version = self._image_db_choose_version(generer=True)
        if not version:
            return
        if tout:
            if not shutil.which("parallel"):
                print(t("GNU parallel is missing: install the « parallel » package."))
                return
            cmd = (
                "./script/database/db_restore.py --clean_cache"
                f" && {IMAGE_DB_BIN} --odoo_version {version} --check_addons_exist"
                f" && {IMAGE_DB_BIN} --odoo_version {version}"
                " --generate_bash_cmd_parallel | bash"
                " ; status=$? ; ./script/database/db_restore.py --clean_cache"
                " ; exit $status"
            )
        else:
            images = image_db.images_of_version(image_db.load_image_config(), version)
            for i, nom in enumerate(images, 1):
                print(f"[{i}] {nom}")
            print(f"{retour(t('Back'))}")
            reponse = input(t("Image to regenerate: ")).strip()
            if not reponse.isdigit() or not 0 < int(reponse) <= len(images):
                return
            cmd = (
                f"{IMAGE_DB_BIN} --odoo_version {version}"
                f" --image {images[int(reponse) - 1]}"
            )
        self.execute.exec_command_live(cmd, source_erplibre=False)

    def prompt_execute_rtk(self):
        print(f"🤖 {t('Manage RTK (Rust Token Killer) for token optimization!')}")
        choices = [
            {"section": t("Setup")},
            {"prompt_description": t("Install RTK")},
            {"prompt_description": t("Initialize global auto-rewrite hook")},
            {"section": t("Status")},
            {"prompt_description": t("Check RTK version")},
            {"prompt_description": t("Check RTK status")},
            {"prompt_description": t("Show cumulative token savings")},
            {"section": t("Optimize")},
            {"prompt_description": t("Discover optimization opportunities")},
        ]
        help_info = self.fill_help_info(choices)

        while True:
            status = click.prompt(help_info)
            print()
            if status == "0":
                return False
            elif status == "1":
                self.rtk_install()
            elif status == "2":
                self.rtk_init_global()
            elif status == "3":
                self.rtk_check_version()
            elif status == "4":
                self.rtk_check_status()
            elif status == "5":
                self.rtk_show_gain()
            elif status == "6":
                self.rtk_discover()
            else:
                print(t("Command not found !"))

    def rtk_locate(self):
        """Localise l'exécutable rtk.

        Rend le couple (chemin, visible_dans_le_PATH). Le chemin vaut None
        quand rtk est introuvable. Le second membre est faux quand le binaire
        existe à l'emplacement où l'installateur le dépose sans que le PATH y
        mène : un processus garde le PATH qu'il avait au démarrage, donc une
        installation faite pendant que TODO tourne lui reste invisible tant
        qu'il n'est pas relancé.
        """
        rtk_path = shutil.which("rtk")
        if rtk_path:
            return rtk_path, True
        # Emplacement par défaut de l'installateur (RTK_INSTALL_DIR le change).
        fallback = os.path.expanduser("~/.local/bin/rtk")
        if os.access(fallback, os.X_OK):
            return fallback, False
        return None, False

    def rtk_exec(self, args):
        """Lance rtk par son chemin absolu, ou signale qu'il est absent.

        Le chemin absolu évite le code 127 d'un « rtk » nu quand le PATH du
        processus ne mène pas à l'emplacement d'installation.
        """
        rtk_path, _ = self.rtk_locate()
        if rtk_path is None:
            print(t("RTK is not installed. Use option 1 to install it."))
            return 1
        return self.execute.exec_command_live(
            f"{shlex.quote(rtk_path)} {args}",
            source_erplibre=False,
        )

    def rtk_version(self, rtk_path):
        """Rend la version qu'annonce le binaire, « ? » s'il ne répond pas."""
        result = self.execute.exec_command_live(
            f"{shlex.quote(rtk_path)} --version",
            source_erplibre=False,
            quiet=True,
            return_status_and_output=True,
        )
        if isinstance(result, tuple) and result[0] == 0:
            return " ".join(result[1]).strip()
        return "?"

    def rtk_report_path_warning(self):
        """Dit comment rendre rtk appelable quand le PATH ne le porte pas."""
        print(t("rtk is not in the PATH of this process, restart TODO."))
        print(t("To make it permanent, add to your shell profile:"))
        print('   export PATH="$HOME/.local/bin:$PATH"')

    def rtk_report_install(self, exit_code):
        """Annonce le résultat de l'installation, PATH compris.

        Une installation réussie ne rend pas rtk appelable pour autant : le
        binaire atterrit dans un répertoire que le PATH du processus courant
        peut ignorer. Distinguer les deux cas évite de conclure à un échec
        devant un « commande introuvable » qui ne tient qu'au PATH.
        """
        if exit_code:
            print(f"❌ {t('RTK installation failed, see the output above.')}")
            return
        rtk_path, in_path = self.rtk_locate()
        if rtk_path is None:
            print(
                "❌"
                f" {t('Installation ended without error, but no rtk binary was found.')}"
            )
            return
        print(f"✅ {t('RTK is installed, version: ')}{self.rtk_version(rtk_path)}")
        print(f"   {rtk_path}")
        if not in_path:
            self.rtk_report_path_warning()

    def rtk_install(self):
        print(f"🤖 {t('Installation method:')}")
        choices = [
            {"prompt_description": t("curl - Automatic install script")},
            {"prompt_description": t("brew - Homebrew (macOS/Linux)")},
            {"prompt_description": t("cargo - Build from source (Rust required)")},
        ]
        help_info = self.fill_help_info(choices)
        status = click.prompt(help_info)
        print()
        if status == "0":
            return
        elif status == "1":
            command = (
                "curl -fsSL https://raw.githubusercontent.com/rtk-ai/rtk/"
                "refs/heads/master/install.sh | sh"
            )
        elif status == "2":
            command = "brew install rtk"
        elif status == "3":
            command = "cargo install --git https://github.com/rtk-ai/rtk"
        else:
            print(t("Command not found !"))
            return
        exit_code = self.execute.exec_command_live(
            command,
            source_erplibre=False,
        )
        self.rtk_report_install(exit_code)

    def rtk_check_version(self):
        self.rtk_exec("--version")

    def rtk_show_gain(self):
        self.rtk_exec("gain")

    def rtk_discover(self):
        self.rtk_exec("discover")

    def rtk_init_global(self):
        self.rtk_exec("init --global")

    def rtk_check_status(self):
        rtk_path, in_path = self.rtk_locate()
        if rtk_path is None:
            print(t("RTK is not installed. Use option 1 to install it."))
            return

        print(f"{t('RTK is installed, version: ')}{self.rtk_version(rtk_path)}")
        print(f"   {rtk_path}")
        if not in_path:
            self.rtk_report_path_warning()

        config_path = os.path.expanduser("~/.config/rtk/config.toml")
        if os.path.exists(config_path):
            print(t("Global auto-rewrite hook: active"))
        else:
            print(t("Global auto-rewrite hook: inactive"))

    def prompt_execute_config(self):
        print(f"🤖 {t('Manage ERPLibre and Odoo configuration!')}")
        choices = [
            {"section": t("Generate")},
            {"prompt_description": t("Generate all configuration")},
            {"prompt_description": t("Generate from pre-configuration")},
            {"prompt_description": t("Generate from backup file")},
            {"prompt_description": t("Generate from database")},
            {"section": t("Advanced")},
            {"prompt_description": t("Setup queue job for parallelism")},
        ]
        help_info = self.fill_help_info(choices)

        while True:
            status = click.prompt(help_info)
            print()
            if status == "0":
                return False
            elif status == "1":
                self.generate_config()
            elif status == "2":
                self.generate_config_from_preconfiguration()
            elif status == "3":
                self.generate_config_from_backup()
            elif status == "4":
                self.generate_config_from_database()
            elif status == "5":
                self.generate_config_queue_job()
            else:
                print(t("Command not found !"))

    def prompt_execute_network(self):
        print(f"🤖 {t('Network tools!')}")
        choices = [
            {"prompt_description": t("SSH port-forwarding")},
            {"prompt_description": t("Network performance request per second")},
            {
                "prompt_description": t(
                    "VPN - Tunnels (L2TP/IPsec, WireGuard, OpenVPN...)"
                )
            },
            {
                "prompt_description": t(
                    "Odoo reverse proxy (pages and websocket on one port)"
                )
            },
            {"prompt_description": t("Local TLS certificates for testing (HTTPS)")},
        ]
        help_info = self.fill_help_info(choices)

        while True:
            status = click.prompt(help_info)
            print()
            if status == "0":
                return False
            elif status == "1":
                self.generate_network_port_forwarding()
            elif status == "2":
                self.generate_network_performance_test()
            elif status == "3":
                self.prompt_execute_vpn()
            elif status == "4":
                self.network_reverse_proxy()
            elif status == "5":
                self.network_local_certificates()
            else:
                print(t("Command not found !"))

    def generate_network_port_forwarding(self, add_arg=None):
        # ssh -L local_port:localhost:remote_port SSH_connection
        ssh_connection = click.prompt(
            "SSH connection, check ~/.ssh/config or user@address"
        )
        local_port = click.prompt("local port (8069)")
        remote_port = click.prompt("remote port (8069)")
        cmd = f"ssh -L {local_port}:localhost:{remote_port} {ssh_connection}"
        self.execute.exec_command_live(
            cmd,
            source_erplibre=False,
            single_source_erplibre=False,
        )

    def generate_network_performance_test(self, add_arg=None):
        # ./script/performance/test_performance.sh
        address = click.prompt("https address, like https://erplibre.com")
        cmd = f"./script/performance/test_performance.sh {address}"
        self.execute.exec_command_live(
            cmd,
            source_erplibre=False,
            single_source_erplibre=True,
        )

    def network_reverse_proxy(self, config_path="./config.conf", cert_dir=None):
        """Lance script/reverse_proxy/main.py avec les ports de config_path.

        Demande l'écoute — la machine seule ou tout le réseau — et le
        protocole. En HTTPS, le certificat local de cert_dir sert, émis au
        premier usage. Signale ensuite les réglages d'Odoo sans lesquels le
        mandataire ne sert à rien : proxy_mode (Odoo ignore sinon les
        en-têtes X-Forwarded-*) et workers (à 0, aucun port de bus n'écoute
        et /websocket échoue). Le mandataire tourne au premier plan ; Ctrl+C
        le rend au menu.
        """
        from script.reverse_proxy import local_cert
        from script.reverse_proxy.main import read_odoo_config

        cert_dir = cert_dir or local_cert.DEFAULT_DIR
        odoo = read_odoo_config(config_path)
        print(f"\n{t('Listen on:')}")
        print(f"  [1] {t('Local only (127.0.0.1)')} *")
        print(f"  [2] {t('Whole network (0.0.0.0)')}")
        choice = input(t("Choice (1-2, default 1): ")).strip()
        listen = "0.0.0.0" if choice == "2" else "127.0.0.1"
        print(f"\n{t('Protocol:')}")
        print("  [1] HTTP *")
        print(f"  [2] HTTPS ({t('local certificate')})")
        https = input(t("Choice (1-2, default 1): ")).strip() == "2"
        tls = ""
        if https:
            files = local_cert.paths(cert_dir)
            if not local_cert.exists(cert_dir):
                print(t("No local certificate yet: issuing one."))
                local_cert.issue(cert_dir, local_cert.default_names())
            print(f"{t('Authority to import in the browser:')} {files['ca_crt']}")
            tls = f" --tls-cert {files['server_crt']} --tls-key {files['server_key']}"
        if listen == "0.0.0.0":
            reachable = t("The proxy is reachable by every machine on the network.")
            print(f"⚠️  {reachable}")
        print(
            f"{t('Ports read from')} {config_path} : web"
            f" {odoo['web_port']}, bus {odoo['websocket_port']}"
        )
        if not odoo["proxy_mode"]:
            missing = t("is missing: Odoo ignores the X-Forwarded-* headers.")
            print(f"⚠️  proxy_mode = True {missing}")
        if odoo["workers"] < 1:
            no_bus = t("no bus port listens, /websocket will fail.")
            print(f"⚠️  workers = {odoo['workers']} : {no_bus}")
        print(t("Ctrl+C stops the proxy."))
        self.execute.exec_command_live(
            "./script/reverse_proxy/main.py"
            f" --listen {listen}"
            f" --web-port {odoo['web_port']}"
            f" --websocket-port {odoo['websocket_port']}" + tls,
            source_erplibre=False,
        )

    def network_local_certificates(self, cert_dir=None):
        """Émet le certificat local du mandataire, et son autorité au besoin.

        Couvre localhost, les boucles locales, le nom d'hôte et ses adresses,
        plus les noms saisis. L'autorité existante est gardée : déjà importée
        dans le navigateur, elle y reste valable.
        """
        from script.reverse_proxy import local_cert

        cert_dir = cert_dir or local_cert.DEFAULT_DIR
        names = local_cert.default_names()
        print(f"{t('Names covered:')} {', '.join(names)}")
        extra = input(t("Other names or addresses, comma separated (Enter: none): "))
        for name in (n.strip() for n in extra.split(",")):
            if name and name not in names:
                names.append(name)
        files = local_cert.issue(cert_dir, names)
        print(f"{t('Authority to import in the browser:')} {files['ca_crt']}")
        print(f"{t('Server certificate:')} {files['server_crt']}")
        print(
            t(
                "Import the authority once (Firefox: Settings › Certificates"
                " › Authorities › Import); a new server certificate needs no"
                " new import."
            )
        )

    def prompt_execute_security(self):
        print(f"🤖 {t('Dependency audit and key generation!')}")
        choices = [
            {"section": t("Dependencies")},
            {
                "prompt_description": t(
                    "pip-audit - Check vulnerabilities on Python environments"
                )
            },
            {"section": t("Key generation")},
            {"prompt_description": t("Seal for PAdES signature")},
            {"prompt_description": t("SSH key")},
        ]
        help_info = self.fill_help_info(choices)

        while True:
            status = click.prompt(help_info)
            print()
            if status == "0":
                return False
            elif status == "1":
                self.execute_pip_audit()
            elif status == "2":
                self.prompt_execute_seal()
            elif status == "3":
                self.execute_generate_ssh_key()
            else:
                print(t("Command not found !"))

    def prompt_execute_test(self):
        print(f"🤖 {t('Test an Odoo module on a temporary database!')}")
        choices = [
            {"prompt_description": t("Test a module")},
            {"prompt_description": t("Test a module with code coverage")},
            # TOUT test/test_*.py : les tests du courriel et de l'analyse en
            # font partie, et le tableau du lanceur les montre un à un.
            {"prompt_description": t("ERPLibre unit tests")},
            # Hors de la suite unitaire, et le libellé le dit : ceux-là créent
            # de vraies machines et durent des heures.
            {"prompt_description": t("Long tests - real VMs, hours")},
            # Les scénarios du générateur de code : de vraies bases Odoo,
            # quelques minutes, hors de la suite unitaire.
            {"prompt_description": t("ERPLibre studio - code generator")},
        ]
        help_info = self.fill_help_info(choices)

        while True:
            status = click.prompt(help_info)
            print()
            if status == "0":
                return False
            elif status == "1":
                self.execute_test_module(coverage=False)
            elif status == "2":
                self.execute_test_module(coverage=True)
            elif status == "3":
                self.execute_unit_tests()
            elif status == "4":
                self.prompt_execute_longtest()
            elif status == "5":
                self.prompt_execute_studio()
            else:
                print(t("Command not found !"))

    def execute_test_module(self, coverage=False):
        """Ouvre le formulaire de script/test/test_module.py au terminal.

        Le script porte la chaîne entière — base jetable, installation,
        tests, suppression — et le formulaire pose chaque option de test
        d'Odoo. L'interpréteur de .venv.erplibre, parce que Textual y est.
        `coverage` coche la couverture d'avance. Rend le code de retour.
        """
        cmd = [
            os.path.join(".venv.erplibre", "bin", "python"),
            os.path.join("script", "test", "test_module.py"),
        ]
        if coverage:
            cmd.append("--coverage")
        return todo_journal.lancer_au_terminal(
            cmd, check=False, jusqu_au_bout=True
        ).returncode

    def execute_unit_tests(self):
        """Lance toute la suite unitaire par le lanceur.

        Le lanceur, et non `unittest discover` : il tient les tests à
        l'écart de l'hôte (pas de terminal, sudo et virsh refusés), les
        borne dans le temps et les lance en parallèle. `--tui` montre
        chaque fichier en attente, en cours ou fini avec sa durée — ce qui
        désigne celui qui bloque. Le tableau a besoin du terminal : la
        commande en hérite au lieu d'être capturée.
        """
        print(f"\n--- {t('Running unit tests')} ---")
        cmd = ["./script/test/run_unit_test.sh", "--tui"]
        status_code = todo_journal.lancer_au_terminal(
            cmd, check=False, jusqu_au_bout=True
        ).returncode
        if status_code == 0:
            print(f"\n✅ {t('All unit tests passed')}")
        else:
            print(f"\n❌ {t('Some unit tests failed, exit code')}: {status_code}")

    # Couverture de code : script/test/couverture.py tient les données,
    # les rapports et l'historique de chaque jeu, que
    # script/test/couverture_tui.py montre.
    _COVERAGE_UNIT = ["./script/test/run_unit_test.sh", "--tui", "--coverage"]

    def prompt_execute_coverage(self):
        """Le suivi de la couverture : l'écran, les passages mesurés des
        deux jeux, le rapport HTML et l'effacement des données d'un jeu."""
        choices = [
            {"prompt_description": t("Open the coverage screen")},
            {"prompt_description": t("Run the unit tests with coverage")},
            # La même commande que Test › ERPLibre studio › avec couverture.
            {"prompt_description": t("Run ERPLibre studio with coverage")},
            {"prompt_description": t("Open the HTML coverage report")},
            {"prompt_description": t("Erase the coverage data of a set")},
        ]
        help_info = self.fill_help_info(choices)

        while True:
            status = click.prompt(help_info)
            print()
            if status == "0":
                return False
            elif status == "1":
                self._coverage_tui()
            elif status == "2":
                self._coverage_run_unit()
            elif status == "3":
                self._studio_run_coverage()
            elif status == "4":
                self._coverage_html()
            elif status == "5":
                self._coverage_erase()
            else:
                print(t("Command not found !"))

    def _coverage_tui(self):
        """Ouvre l'écran de couverture dans son propre processus, au
        terminal. Rend son code de retour, ou None sans Textual."""
        from script.todo import textual_setup

        if not textual_setup.ensure():
            return None
        # jusqu_au_bout : l'écran peut lancer un passage, qui reçoit lui
        # aussi le Ctrl+C du terminal et doit pouvoir démonter.
        return todo_journal.lancer_au_terminal(
            [sys.executable, "script/test/couverture_tui.py"],
            check=False,
            jusqu_au_bout=True,
        ).returncode

    def _coverage_run_unit(self):
        """Toute la suite unitaire mesurée, avec le tableau du lanceur ;
        le bilan donne le total et l'écart. Rend le code de retour."""
        print(f"\n--- {t('Running unit tests with coverage')} ---")
        rc = todo_journal.lancer_au_terminal(
            list(self._COVERAGE_UNIT), check=False, jusqu_au_bout=True
        ).returncode
        if rc == 0:
            print(f"\n✅ {t('All unit tests passed')}")
        else:
            print(f"\n❌ {t('Some unit tests failed, exit code')}: {rc}")
        return rc

    def _coverage_choose_set(self):
        """Le jeu de couverture choisi, « erplibre » ou « odoo », ou None
        sur 0."""
        print(f"[1] erplibre - {t('ERPLibre code, measured by the unit tests')}")
        print(f"[2] odoo - {t('Odoo modules, measured by ERPLibre studio')}")
        print(retour(t("Back")))
        choix = click.prompt(t("Coverage set"), default="1")
        return {"1": "erplibre", "2": "odoo"}.get(str(choix).strip())

    def _coverage_html(self):
        """Produit le rapport HTML d'un jeu et l'ouvre dans le navigateur.
        Rend le chemin de son index, ou None."""
        from script.test import couverture, couverture_tui

        nom = self._coverage_choose_set()
        if nom is None:
            return None
        if couverture.lire_json(nom) is None:
            print(f"❌ {t('No coverage data yet for this set.')}")
            return None
        try:
            chemin = couverture.produire_html(nom)
        except (RuntimeError, OSError) as err:
            print(f"❌ {err}")
            return None
        if couverture_tui.ouvrir(chemin):
            print(chemin)
        else:
            print(f"{t('No program to open it; the report is here:')} {chemin}")
        return chemin

    def _coverage_erase(self):
        """Efface, après confirmation (non par défaut), les données de
        mesure d'un jeu ; son coverage.json, son HTML et son historique
        restent. Rend le nom du jeu effacé, ou None."""
        from script.test import couverture

        nom = self._coverage_choose_set()
        if nom is None:
            return None
        if not click.confirm(
            t(
                "Erase the measurement data of this set? The report and the"
                " history are kept."
            ),
            default=False,
        ):
            return None
        couverture.effacer(nom)
        print(f"✅ {t('Coverage data erased')} : {couverture.donnees(nom)}")
        return nom

    def execute_pip_audit(self):
        versions, installed_versions, odoo_installed_version = get_odoo_version()

        # Build list of installed environments
        environments = {}
        key_i = 0
        for version_info in versions[::-1]:
            erplibre_version = version_info.get("erplibre_version")
            venv_path = f".venv.{erplibre_version}"
            req_path = f"requirement/requirements.{erplibre_version}.txt"
            odoo_version = f"odoo{version_info.get('odoo_version')}"

            if not os.path.isdir(venv_path):
                continue

            key_i += 1
            key_s = str(key_i)
            label = f"{key_s}: {erplibre_version}"
            if odoo_version == odoo_installed_version:
                label += f" - {t('Current')}"
            if version_info.get("default"):
                label += f" - {t('Default')}"

            environments[key_s] = {
                "label": label,
                "venv_path": venv_path,
                "req_path": req_path,
                "erplibre_version": erplibre_version,
            }

        if not environments:
            print(t("No installed environment found. Install an Odoo version first."))
            # Les venvs cherchés sont ceux du json : un checkout resté sur un
            # Python qui n'y figure plus a un venv que cette liste ignore.
            self._afficher_versions_supportees()
            return

        # Show selection menu
        str_input = (
            f"💬 {t('Choose an environment for the audit:')}\n\t"
            + "\n\t".join([v["label"] for v in environments.values()])
            + "\n\t"
            + bleu_poudre(f"0: {t('Back')}")
            + f"\n{t('Select: ')}"
        )
        env_input = ""
        while env_input not in environments and env_input != "0":
            if env_input:
                print(f"{t('Error, cannot understand value')} '{env_input}'")
            env_input = input(str_input).strip()

        if env_input == "0":
            return

        selected = environments[env_input]
        venv_path = selected["venv_path"]
        req_path = selected["req_path"]

        if not os.path.isfile(req_path):
            print(f"{t('Dependencies file not found: ')}{req_path}")
            return

        # TODO support bash from parameter if open gnome-terminal
        cmd = f"pip-audit -r {req_path} -l;bash"
        print(f"{t('Execution: ')}{cmd}")
        self.execute.exec_command_live(
            cmd,
            source_erplibre=True,
            single_source_erplibre=False,
        )

    def generate_config(self, add_arg=None):
        # Repeating to get all item before get group
        cmd = (
            f"./script/git/git_merge_repo_manifest.py --output .repo/local_manifests/erplibre_manifest.xml --with_OCA;"
            f"./script/git/git_repo_update_group.py;"
            f"./script/generate_config.sh"
        )
        if add_arg:
            # « && » et non « ; » : un filtre qui échoue (sauvegarde sans zip,
            # aucun dépôt reconnu) ne doit pas être suivi d'un
            # generate_config.sh, qui écrirait une configuration sans les
            # dépôts communautaires. config.conf garde alors la première
            # passe, sans filtre, et l'échec est dit.
            cmd += (
                f";./script/git/git_repo_update_group.py {add_arg}"
                f" && ./script/generate_config.sh"
            )
        status = self.execute.exec_command_live(
            cmd,
            source_erplibre=False,
            single_source_erplibre=True,
        )
        if status and add_arg:
            print(
                "❌ "
                + t(
                    "Configuration not filtered, see the output above:"
                    " config.conf keeps the first pass, without the filter."
                )
            )
        return status

    def generate_config_from_preconfiguration(self):
        choices = [
            {"prompt_description": t("base")},
            {"prompt_description": t("base + code_generator")},
            {"prompt_description": t("base + image_db")},
            {"prompt_description": t("all")},
            # {"prompt_description": "base + migration"},
        ]
        help_info = self.fill_help_info(choices)

        while True:
            status = click.prompt(help_info)
            print()
            if status == "0":
                return False
            elif status == "1":
                group = "base"
                str_group = f"--group {group}"
                self.generate_config(add_arg=str_group)
            elif status == "2":
                group = "base,code_generator"
                str_group = f"--group {group}"
                self.generate_config(add_arg=str_group)
            elif status == "3":
                group = "base,image_db"
                str_group = f"--group {group}"
                self.generate_config(add_arg=str_group)
            elif status == "4":
                self.generate_config()
            # elif status == "5":
            #     group = "base,migration"
            #     str_group = f"--group {group}"
            #     self.generate_config(add_arg=str_group)
            else:
                print(t("Command not found !"))

    def debug_ide(self):
        choices = [
            {"prompt_description": t("Debug todo.py")},
        ]
        help_info = self.fill_help_info(choices)

        while True:
            status = click.prompt(help_info)
            print()
            if status == "0":
                return False
            elif status == "1":
                self.open_pycharm_file(
                    os.getcwd(),
                    os.path.join(os.getcwd(), "script/todo/todo.py"),
                )
            else:
                print(t("Command not found !"))

    def generate_config_from_backup(self):
        file_name = self.db_manager.open_file_image_db()
        add_arg = f"--from_backup_name {file_name} --add_repo odoo18.0/addons/MathBenTech_development"
        self.generate_config(add_arg=add_arg)

    def generate_config_from_database(self):
        database_name = self.db_manager.select_database()
        str_arg = f"--database {database_name}"
        self.generate_config(add_arg=str_arg)
        return False

    def generate_config_queue_job(self):
        cmd = "./script/config/setup_odoo_config_conf_devops.py"
        self.execute.exec_command_live(
            cmd,
            source_erplibre=False,
            single_source_erplibre=True,
        )

    def prompt_execute_selenium_and_run_db(
        self, db_name, extra_cmd_web_login="", web_login_env=None
    ):
        cmd_server = f"./run.sh -d {db_name};bash"
        # Ce serveur se teste depuis le navigateur de la personne : il garde
        # le réseau, même lancé par une migration qui le coupe à ses autres
        # processus (netns.py). Le verrou des envois, lui, reste armé.
        self.execute.exec_command_live(
            cmd_server, new_env={"ERPLIBRE_NETNS": "0"}
        )
        cmd_client = f"sleep 3;./script/selenium/web_login.py{extra_cmd_web_login};bash"
        self.execute.exec_command_live(cmd_client, new_env=web_login_env or None)

    def prompt_execute_selenium(
        self, command=None, extra_cmd_web_login="", web_login_env=None
    ):
        commands = []
        if not command:
            cmd = "./script/selenium/web_login.py"
        else:
            cmd = command

        if type(extra_cmd_web_login) is list:
            for item in extra_cmd_web_login:
                commands.append(cmd + item)
        else:
            commands.append(cmd + extra_cmd_web_login)

        env = web_login_env or None
        if len(commands) == 1:
            self.execute.exec_command_live(commands[0], new_env=env)
        elif len(commands) > 1:
            new_cmd = "parallel ::: "
            for i, cmd in enumerate(commands):
                new_cmd += f' "sleep {1 * i};{cmd}"'
            # « parallel » hérite de l'environnement, et chaque entrée lit
            # SA variable : un nom par identifiant, d'où EL_WEB_LOGIN_PWD_N.
            self.execute.exec_command_live(new_cmd, new_env=env)

    def crash_diagnostic(self, e):
        # TODO show message at start if os.path.exists(ERROR_LOG_PATH)
        if os.path.exists(ERROR_LOG_PATH) and not os.path.exists(VENV_ERPLIBRE):
            print("Got error : ")
            print(e)
            print("Got error at first execution.", ERROR_LOG_PATH)
            try:
                file = open(ERROR_LOG_PATH, "r")
                content = file.read()
                # TODO si vide, ajouter notre erreur
                print(content)
            except FileNotFoundError:
                print("Error: File not found.")
            finally:
                if "file" in locals() and file:
                    file.close()
            # Force auto installation
            print("Auto installation")
            time.sleep(0.5)
            cmd = "./script/todo/source_todo.sh"
            # self.restart_script(e)
            self.execute.exec_command_live(cmd, source_erplibre=True)
            sys.exit(1)
        if os.path.exists(VENV_ERPLIBRE):
            print("Import error : ")
            print(e)
            # TODO auto-detect gnome-terminal, or choose another. Is it done already?
            self.restart_script(e)
            # self.prompt_install()

            # print(
            #     f"You forgot to activate source \nsource ./{VENV_ERPLIBRE}/bin/activate"
            # )
            # time.sleep(0.5)
            # cmd = "./script/todo/source_todo.sh"
            print("Re-execute TODO 🤖 or execute :")
            print()
            print(f"source {VENV_ERPLIBRE}/bin/activate;make")
            print()
            cmd = "./script/todo/todo.py"
            # # self.restart_script(e)
            try:
                # TODO duplicate
                import click
                import humanize
                import openai
                import urwid
                from pykeepass import PyKeePass
            except ImportError:
                print("Rerun and exit")
                if _in_venv():  # la relance tournerait dans ce même venv
                    sys.exit(1)
                self.execute.exec_command_live(cmd, source_erplibre=True)
                sys.exit(1)
            print("No error")
        else:
            self.prompt_install()

    def open_shell_on_database(self):
        database = self.db_manager.select_database()
        if database:
            cmd_server = f"./odoo_bin.sh shell -d {database}"
            status, databases = self.execute.exec_command_live(
                cmd_server,
                return_status_and_output=True,
                source_erplibre=False,
                single_source_erplibre=True,
                new_window=True,
            )

    def open_pycharm_file(self, folder, filename):
        cmd = "~/.local/share/JetBrains/Toolbox/scripts/pycharm"
        # cmd = "/snap/bin/pycharm-community"
        # if pycharm_arg:
        #     cmd += f" {pycharm_arg}"
        if folder:
            cmd += f" {folder}"
        if filename:
            cmd += f" --line 1 {filename}"
        self.execute.exec_command_live(cmd, source_erplibre=False)

    def upgrade_module(self):
        upgrade = todo_upgrade.TodoUpgrade(self)
        upgrade.execute_module_upgrade()

    def upgrade_poetry(self):
        # Only show the version to the user
        status = self.execute.exec_command_live(
            f"make version",
            source_erplibre=False,
        )
        # TODO maybe autodetect to update it
        git_repo_update_input = input(
            "💬 Would you like to fetch all your git repositories, you need it (y/Y) : "
        )
        if self._is_yes(git_repo_update_input):
            status = self.execute.exec_command_live(
                f"./script/manifest/update_manifest_local_dev.sh",
                source_erplibre=False,
            )

        odoo_long_version = ""
        if os.path.exists("./.erplibre-version"):
            with open("./.erplibre-version") as f:
                odoo_long_version = f.read().strip()

        # « -f » résout sans le verrou actuel, puis rend à « ./poetry.lock »
        # son lien vers requirement/ : rien à effacer ni à recopier ici.
        status = self.execute.exec_command_live(
            f"pip install -r requirement/erplibre_require-ments-poetry.txt && "
            f"./script/poetry/poetry_update.py -f",
            source_erplibre=False,
            single_source_erplibre=False,
            single_source_odoo=True,
            source_odoo=odoo_long_version,
        )
        if status != 0:
            print(t("The Poetry update failed: the venv is left unchanged."))
            return
        # Le nouveau verrou n'est pas encore dans le venv d'Odoo.
        if self._is_yes(
            input(t("Install the new dependencies in the Odoo venv now? [y/N] "))
        ):
            self.execute.exec_command_live(
                "EL_PHASE=poetry ./script/install/install_locally.sh",
                source_erplibre=False,
            )
        else:
            print(
                t("To install them later: %s")
                % "EL_PHASE=poetry ./script/install/install_locally.sh"
            )

    def callback_execute_custom_database(self, config):
        database_name = self.db_manager.select_database()
        self.prompt_execute_selenium_and_run_db(database_name)

    def process_kill_from_port(self):
        # script/generate_config.sh écrit xmlrpc_port, l'ancien nom qu'Odoo
        # lit encore comme http_port ; sans l'un ni l'autre, Odoo écoute sur
        # son port par défaut.
        cfg = configparser.ConfigParser(interpolation=None)
        cfg.read("./config.conf")
        http_port = 8069
        for option in ("http_port", "xmlrpc_port"):
            try:
                http_port = cfg.getint("options", option)
                break
            except (configparser.Error, ValueError):
                continue

        status = self.execute.exec_command_live(
            f"./script/process/kill_process_by_port.py {http_port} --kill-tree",
            source_erplibre=False,
        )

    def restart_script(self, last_error):
        print(f"🤖 {t('Reboot TODO ...')}")
        # os.execv(sys.executable, ['python'] + sys.argv)
        # TODO mettre check que le répertoire est créé, s'il existe, auto-loop à corriger
        if os.path.exists(VENV_ERPLIBRE) and not os.path.exists(ERROR_LOG_PATH):
            # TODO mettre check import suivant ne vont pas planter
            try:
                with open(ERROR_LOG_PATH, "w") as f_file:
                    f_file.write(str(last_error))
                    pass  # The file is created and closed here, no content is written
                print(
                    f"Try to reopen process with before :\nsource ./{VENV_ERPLIBRE}/bin/activate && exec python "
                    + " ".join(sys.argv)
                )
                os.execv(
                    "/bin/bash",
                    [
                        "/bin/bash",
                        "-c",
                        f"source ./{VENV_ERPLIBRE}/bin/activate && exec python "
                        + " ".join(sys.argv),
                    ],
                )
            except Exception as e:
                print("Error detect at first execution.")
                print(e)

    def on_dir_selected(self, dir_path):
        self.dir_path = dir_path
        todo_file_browser.exit_program()

    def callback_make_mobile_home(self, config):
        # Read file
        default_project_name = "ERPLibre"
        default_package_name = "ca.erplibre.home"
        # Read default information
        if os.path.exists(STRINGS_FILE):
            tree = ET.parse(STRINGS_FILE)
            root = tree.getroot()
            for elem in root.findall("string"):
                if elem.get("name") == "app_name":
                    default_project_name = elem.text
                if elem.get("name") == "package_name":
                    default_package_name = elem.text

        default_project_url_name = "https://erplibre.ca"
        # Read default information
        dotenv_file = dotenv.find_dotenv(
            filename=os.path.join(MOBILE_HOME_PATH, "src", ".env.production")
        )
        default_project_url_name = dotenv.get_key(dotenv_file, "VITE_WEBSITE_URL")
        default_project_note_subject = dotenv.get_key(dotenv_file, "VITE_LABEL_NOTE")

        default_debug = False
        default_skip_whisper = False
        default_all_abis = False
        default_livereload = False
        project_name = default_project_name
        project_url_name = default_project_url_name
        project_principal_subject = default_project_note_subject
        package_name = default_package_name
        do_debug = default_debug
        do_skip_whisper = default_skip_whisper
        do_all_abis = default_all_abis
        do_livereload = default_livereload
        do_change_picture_menu = False

        do_personalize = self._is_yes(
            input("Do you want to personalize the mobile application (Y) : ")
        )
        if do_personalize:
            project_name = (
                input(
                    f'Your project name (Separate by space in title), default "{default_project_name}" : '
                ).strip()
                or default_project_name
            )
            package_name = (
                input(
                    f'Your package name (separate by . lower case, 3 works like DOMAIN.NAME.OBJECT), default "{default_package_name}" : '
                ).strip()
                or default_package_name
            )
            project_url_name = (
                input(
                    f'Your project url website, default "{default_project_url_name}" : '
                ).strip()
                or default_project_url_name
            )
            project_principal_subject = (
                input(
                    f'Your project subject, default "{default_project_note_subject}" : '
                ).strip()
                or default_project_note_subject
            )
            do_debug = self._is_yes(
                input("Compilation with debug information, default No (Y) : ")
            )
            do_skip_whisper = self._is_yes(
                input(
                    "Skip whisper.cpp native build — disables transcription,"
                    " saves ~5min first build + ~3.5MB APK,"
                    " default No (Y) : "
                )
            )
            do_all_abis = self._is_yes(
                input(
                    "Package all ABIs (arm64 + arm + x86 + x86_64) — needed"
                    " for emulator, ~50% bigger native libs,"
                    " default No (Y) : "
                )
            )
            do_livereload = self._is_yes(
                input(
                    t(
                        "Use Capacitor livereload — the script starts a Vite"
                        " dev server on this machine and the phone WebView"
                        " loads src/ from it, hot-reload on every TS/SCSS"
                        " save; Ctrl+C stops it. Over USB through adb reverse"
                        " by default, Wi-Fi only with LIVERELOAD_HOST (same"
                        " network). Native (Java/Gradle/migrations) changes"
                        " still need a regular rebuild. default No (Y) : "
                    )
                )
            )
            do_change_picture_menu = self._is_yes(
                input(
                    "Want to change picture from menu, you need android-studio (Y) : "
                )
            )

        # Rename with script bash
        cmd_client = f'cd {MOBILE_HOME_PATH} && npx cap init "{project_name}" "{package_name}" && ./rename_android.sh "{project_name}" "{package_name}" && npx cap sync android'
        self.execute.exec_command_live(cmd_client, source_erplibre=False)

        # src/.env.production est suivi par le git de l'application. Le
        # nom, le site et le sujet de la personnalisation y restent, comme
        # rename_android.sh laisse le projet Android renommé, et la
        # personnalisation suivante y relit le site et le sujet par défaut.
        # Seule une valeur que la personnalisation change s'y écrit. Le débogage
        # est un choix de compilation : il passe par l'environnement de la
        # commande (env_prefix), que Vite fait primer sur le fichier.
        if do_personalize and dotenv_file:
            for cle, valeur in (
                ("VITE_TITLE", project_name),
                ("VITE_WEBSITE_URL", project_url_name),
                ("VITE_LABEL_NOTE", project_principal_subject),
            ):
                if valeur is not None and valeur != dotenv.get_key(
                    dotenv_file, cle
                ):
                    dotenv.set_key(
                        dotenv_file, cle, valeur, quote_mode="always"
                    )

        if do_change_picture_menu:
            status = self.execute.exec_command_live(
                f"cd {MOBILE_HOME_PATH} && npx cap open android;bash",
                source_erplibre=False,
                new_window=True,
            )
            print(
                "Guide for Android-Studio, wait loading is finish. Right-click to app/New/Image Asset and load your image."
            )
            input(
                "Did you finish to update image with Android-Studio ? Press to continue ..."
            )
            cmd_client = "cp ./mobile/erplibre_home_mobile/android/app/src/main/ic_launcher-playstore.png ./mobile/erplibre_home_mobile/src/assets/company_logo.png"
            self.execute.exec_command_live(cmd_client, source_erplibre=False)
            cmd_client = "cp ./mobile/erplibre_home_mobile/android/app/src/main/ic_launcher-playstore.png ./mobile/erplibre_home_mobile/src/assets/imgs/logo.png"
            self.execute.exec_command_live(cmd_client, source_erplibre=False)

        # None : le choix des sources ne s'applique pas au livereload, dont
        # le WebView lit src/ sur le serveur Vite et non dans l'APK.
        sources = manifeste_reduit = None
        avec_erplibre = True
        do_lan_cleartext = False
        if do_livereload:
            # Le WebView charge src/ depuis le serveur Vite : le script de
            # livereload ne connait pas --lan-cleartext.
            commande = "./mobile/compile_and_run_livereload.sh"
        else:
            # Choix de construction, hors de la personnalisation comme le
            # HTTP en clair : il décide de ce que l'APK porte, et la seule
            # question des dépôts est celle-ci.
            sources, manifeste_reduit = self._ask_mobile_sources()
            # [1] et [2] décident eux-mêmes de Bundle › ERPLibre : la
            # question ne suit que les choix qui embarquent la source de
            # l'application.
            if mobile_build.asks_erplibre(sources):
                avec_erplibre = not self._is_no(
                    input(
                        t(
                            "🏠 Include Bundle › ERPLibre (workspace root,"
                            " over 100 MB), default Yes (N): "
                        )
                    )
                )
            # Pose AVANT la compilation, et hors de la personnalisation :
            # c'est un choix de construction, pas d'habillage. Sans lui, la
            # politique reseau d'Android refuse le HTTP en clair vers une
            # adresse du reseau local — la passerelle en Wi-Fi ne joint alors
            # rien, et chaque reconstruction ordinaire remplace l'APK qui le
            # tolerait.
            print(t("mobile_lan_cleartext_warning"))
            do_lan_cleartext = self._is_yes(input(t("mobile_lan_cleartext_ask")))
            commande = "./mobile/compile_and_run.sh"
            if do_lan_cleartext:
                commande += " --lan-cleartext"
        # L'appareil se choisit après les questions, juste avant la
        # compilation : adb voit alors un téléphone branché entre-temps.
        # Sous --lan-cleartext, compile_and_run.sh installe par gradle puis
        # `adb install`, sans le menu de Capacitor : sans adb ou sans
        # appareil prêt, rien ne se construit.
        cible, poursuivre = self._ask_mobile_build_target(
            serial_required=do_lan_cleartext
        )
        if not poursuivre:
            return
        env_prefix = mobile_build.env_prefix(
            sources,
            manifest_path=manifeste_reduit,
            skip_whisper=do_skip_whisper,
            all_abis=do_all_abis,
            include_erplibre=avec_erplibre,
            target=cible,
            debug_dev=do_debug,
        )
        status = self.execute.exec_command_live(
            f"{env_prefix}{commande}", source_erplibre=False
        )

    def _ask_mobile_sources(self, workspace="."):
        """Demande les sources du code que l'APK embarque, et rend
        (choix, manifeste réduit) : le choix est une des
        mobile_build.CHOICES, le manifeste un chemin absolu pour SELECTED et
        None sinon. Redemande, options réaffichées, tant que la réponse est
        invalide ; le refus de l'avertissement de ALL et le retour depuis les
        dépôts de SELECTED ramènent au choix."""
        while True:
            print(t("Code sources embedded in the APK (Code tool):"))
            print(
                "  "
                + t(
                    "Always present: 🧪 Bundle › Test; 🖥 SSH Path does not"
                    " depend on the APK."
                )
            )
            print(
                "[1] "
                + t(
                    "⚡ No extra source, without Bundle › ERPLibre: fast"
                    " build (default)"
                )
            )
            print(
                "[2] "
                + t("🏠 Bundle › ERPLibre: workspace root, over 100 MB")
            )
            print(f"[3] {t('📱 Bundle › Mobile: application source')}")
            print(
                "[4] " + t("🔗 Bundle › Mobile + Git URL: chosen repositories")
            )
            print(
                "[5] "
                + t(
                    "📚 Bundle › Mobile + Git URL: every repository of the"
                    " manifest"
                )
            )
            choix = input(t("Choice [1]: ")).strip() or mobile_build.NONE
            if choix == mobile_build.NONE:
                print(
                    t(
                        "Code › Bundle › ERPLibre, Code › Bundle › Mobile and"
                        " Code › Git URL will be unavailable in this APK."
                    )
                )
                return choix, None
            if choix == mobile_build.ERPLIBRE_ONLY:
                print(
                    t(
                        "Code › Bundle › Mobile and Code › Git URL will be"
                        " unavailable in this APK."
                    )
                )
                return choix, None
            if choix == mobile_build.APP:
                return choix, None
            if choix == mobile_build.ALL:
                print(
                    t(
                        "Every repository: an APK of several hundred MB, over"
                        " 1 GB on a full manifest; the install is slow, or"
                        " refused by the phone."
                    )
                )
                if self._is_yes(input(t("Build it anyway? (y/N): "))):
                    return choix, None
                continue
            if choix == mobile_build.SELECTED:
                manifeste = self._ask_mobile_repositories(workspace)
                if manifeste:
                    return choix, manifeste
                continue
            print(t("Unknown choice: {choice}").format(choice=choix))

    def _ask_mobile_repositories(self, workspace):
        """Demande les dépôts à embarquer, écrit le manifeste réduit et rend
        son chemin absolu ; None pour revenir au choix des sources : sur « 0 »,
        sur Entrée sans jeu de test, ou quand le workspace n'a pas de
        manifeste à réduire. Entrée prend le jeu de test, selon
        `.odoo-version`. Un chemin absent du manifeste ou du disque est nommé,
        et la question reposée."""
        source = os.path.join(workspace, mobile_build.WORKSPACE_MANIFEST)
        try:
            with open(source, encoding="utf-8") as fh:
                manifeste_xml = fh.read()
        except OSError:
            print(t("No manifest to reduce: {path}").format(path=source))
            return None
        try:
            with open(
                os.path.join(workspace, ".odoo-version"), encoding="utf-8"
            ) as fh:
                version = fh.read().strip()
        except OSError:
            version = ""
        defauts = mobile_build.default_paths(version) if version else []
        question = t(
            "Repository paths, separated by commas, default {paths},"
            " 0 to go back: "
        ).format(paths=", ".join(defauts))
        while True:
            reponse = input(question)
            if reponse.strip() == "0":
                return None
            chemins = mobile_build.parse_paths(reponse) or defauts
            if not chemins:
                print(t("No repository given."))
                return None
            inconnus = mobile_build.unknown_paths(manifeste_xml, chemins)
            if inconnus:
                print(
                    t("Not in {manifest}: {paths}").format(
                        manifest=mobile_build.WORKSPACE_MANIFEST,
                        paths=", ".join(inconnus),
                    )
                )
                continue
            absents = mobile_build.missing_on_disk(workspace, chemins)
            if absents:
                print(
                    t("Not on disk: {paths}").format(paths=", ".join(absents))
                )
                continue
            manifeste = mobile_build.write_reduced_manifest(workspace, chemins)
            print(t("Reduced manifest: {path}").format(path=manifeste))
            return manifeste


if __name__ == "__main__":
    start_time = time.time()
    chemin_journal = todo_journal.ouvrir()
    if chemin_journal:
        print(f"📝 {t('Session log:')} {chemin_journal}")
    try:
        todo = TODO()
        if ENABLE_CRASH:
            todo.crash_diagnostic(CRASH_E)
        # SystemExit traverse les except ci-dessous, et le finally imprime
        # quand même la durée et le journal.
        if sys.argv[1:2] == ["install"]:
            raise SystemExit(todo.install_cli(sys.argv[2:]))
        # La migration d'une base, sans passer par le menu : c'est ainsi
        # qu'une migration se lance dans un checkout de travail.
        # Les options (--file, --database, --target, --auto, --ui, --resume,
        # --dashboard) répondent d'avance aux invites : c'est ainsi que la
        # TUI du lot lance une migration par base sans rien demander.
        # Code de sortie : 0 quand la migration atteint son étape finale,
        # 1 sur un arrêt anticipé, 130 sur une interruption — le tableau de
        # bord du lot en tire « finie » ou « échouée ».
        if sys.argv[1:2] == ["migration"]:
            try:
                reussi = todo._update_odoo_migration(
                    preset=todo_upgrade.parse_migration_args(sys.argv[2:])
                )
            except (KeyboardInterrupt, click.exceptions.Abort):
                print(t("Keyboard interrupt"))
                raise SystemExit(130)
            raise SystemExit(0 if reussi else 1)
        if sys.argv[1:2] == ["fd-limit"]:
            raise SystemExit(todo.fd_limit_cli(sys.argv[2:]))
        if (
            os.environ.get(install_non_interactif.NON_INTERACTIF) == "1"
            or "--non-interactive" in sys.argv[1:]
        ):
            print(
                f"❌ {t('Non-interactive mode: the TODO menu needs someone at the keyboard. Use: ./todo.sh install --non-interactive --help')}"
            )
            raise SystemExit(2)
        todo.run()
    except (KeyboardInterrupt, click.exceptions.Abort):
        # click.prompt() raises Abort (not a KeyboardInterrupt subclass) on
        # both Ctrl+C and Ctrl+D/EOF. run() only catches it for its own
        # top-level prompt; every submenu's click.prompt() would otherwise
        # let Abort escape here as an uncaught exception.
        print(t("Keyboard interrupt"))
    except Exception:
        # Le traceback s'affiche quand même : il va aussi au journal, seule
        # trace d'un plantage une fois le terminal fermé.
        todo_journal.noter_exception()
        raise
    finally:
        end_time = time.time()
        duration_sec = end_time - start_time
        if humanize:
            duration_delta = datetime.timedelta(seconds=duration_sec)
            humain_time = humanize.precisedelta(duration_delta)
            print(f"\n{t('TODO execution time')} {humain_time}\n")
        else:
            print(f"\n{t('TODO execution time')} {duration_sec:.2f} sec.\n")
        if chemin_journal:
            print(f"📝 {t('Session log:')} {chemin_journal}")
        todo_journal.fermer()
