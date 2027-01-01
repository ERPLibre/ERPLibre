#!/usr/bin/env python3
# © 2026 TechnoLibre (http://www.technolibre.ca)
# License AGPL-3.0 or later (http://www.gnu.org/licenses/agpl)
"""Menu Exécution › Mobile : les téléphones Android vus par adb.

Douze sections : les appareils branchés ou connectés ; adb par Wi-Fi,
configuré par le câble ou appairé sans câble (Android 11+), ce qui libère
l'unique port USB du téléphone pour un Stream Deck en OTG, l'adresse
obtenue retenue dans `private/mobile/adb.json` ; les journaux du
téléphone, lus par USB ou par Wi-Fi, filtrés sur le Stream Deck ou sur
l'application ERPLibre Home, et copiés au fil de l'eau dans
`private/mobile/` sur demande ; la compilation de l'application, la même
que TODO › Run › Mobile, qui y choisit l'appareil où installer l'APK, et
celle de l'APK du banc avec la sonde d'appel, depuis le dépôt de
l'application ou un de ses worktrees qui la porte, ou l'épreuve qui
vérifie sur l'appareil qu'un lancement du banc est ignoré ; les
tests uiautomator de l'application, lancés depuis le PC sur le téléphone
choisi après avoir dit ce que chaque scénario écrit, sur un serveur ou sur
le téléphone, et leur configuration écrite dans `private/mobile/`, ses
secrets tapés sans écho et jamais réaffichés ; le scénario
semi-automatique de la carte NFC, lancé à part, où une personne présente
une carte de test que le scénario réécrit, ses invites affichées au fil de
l'eau et la touche Entrée lue sur le terminal du TODO ; le rapport
des usages Gradle dépréciés du projet Android de l'application, chacun
avec son fichier et sa ligne, à lire avant de monter de version Gradle,
le classement des applications d'un appareil prêt par mémoire vive et
par processeur (mobile_app_top), et ses ports réseau, à l'écoute puis
établis, chacun avec son exposition et l'application qui le tient
(mobile_app_ports), tous deux relus sur Entrée ;
le banc d'essai, un écran Textual (mobile_bench_tui) lancé dans son propre
processus, qui monte un Odoo 18 et un ntfy jetables sur cet ordinateur et
y fait passer les scénarios ; les émulateurs du poste (mobile_emulator) :
leur état, leurs AVD, le moteur de rendu de ceux qui tournent et
l'environnement qu'il leur faut, puis démarrer, avec le mode de rendu
graphique choisi, arrêter et redémarrer un émulateur, ou les arrêter
tous ; enfin créer un AVD sur une image système installée, télécharger
une image par sdkmanager, supprimer un AVD ou effacer ses données, ces
deux derniers sur un AVD arrêté et après que son nom a été retapé ; enfin l'application
sur un émulateur prêt : l'installer par `adb install -r` quand l'APK de
débogage porte les bibliothèques natives de son ABI, l'ouvrir, capturer
son écran dans `private/mobile/screenshots/`, et sa WebView, avec la page
du Play Store qui la met à jour ; enfin les instantanés d'un émulateur
prêt, enregistrés, chargés ou supprimés, ce dernier après que le nom de
l'instantané a été retapé, et ce qu'il simule : réseau, mode avion,
débit et latence, chargeur et batterie, avec l'état avant et après ;
la vérification des types de l'application ; enfin l'envoi de musique et
de vidéos de l'ordinateur dans un dossier d'album du téléphone
(mobile_media_push), chaque fichier reconnu à ses octets, un nom déjà pris
gardé avec un suffixe, l'espace libre vérifié avant le premier octet.

Chaque commande adb vient de mobile_adb, et chaque ligne de commande ou
lecture de configuration des tests de mobile_uia ; ni l'un ni l'autre ne
contient de phrase : ce fichier pose les questions, traduit et affiche.
Sans adb, chaque entrée qui touche un téléphone le dit et revient au menu.

Mixin de la classe TODO : ses méthodes vivent sur la même instance que
celles des autres fichiers, elles s'appellent donc par « self. ».
"""

import contextlib
import datetime
import getpass
import io
import json
import os
import posixpath
import shlex
import shutil
import subprocess
import sys
import textwrap
import time

import click

from script.todo import (
    mobile_adb,
    mobile_app_ports,
    mobile_app_top,
    mobile_bench,
    mobile_bench_phone,
    mobile_call_probe,
    mobile_emulator,
    mobile_gradle,
    mobile_media_push,
    mobile_uia,
    todo_journal,
)
from script.todo.system_menu import affichable
from script.todo.todo_couleur import retour
from script.todo.todo_i18n import get_lang, t

try:
    from script.todo import todo_file_browser
except Exception:
    # urwid peut manquer : l'envoi de médias pose alors ses questions au
    # terminal, chemins tapés ou glissés.
    todo_file_browser = None

# La racine du dépôt, sous laquelle vit `private/mobile/`.
RACINE = os.path.normpath(
    os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "..")
)

# L'état adb d'un appareil inutilisable -> le geste qui le rend prêt.
CONSEILS_ETAT = {
    "unauthorized": "accept the RSA key fingerprint prompt on the phone (Allow USB debugging), then try again.",
    "offline": "replug the cable, or run adb kill-server then try again.",
    "no permissions": "this account cannot open the USB device: the Android udev rules are missing (android-sdk-platform-tools-common or android-udev-rules package).",
}

# Une clé de chat_push ou de bench_setup -> sa ligne d'aide, traduite par
# t() ; le sens de chaque clé est celui de uia/config.py de l'application.
AIDES_CLAVARDAGE = {
    "UIA_CHAT_SERVER": "Odoo 18 server whose chat notifications are tested, as the app knows it; empty: the sync server, and bench_setup adds no application.",
    "UIA_CHAT_DB": "Its database, for the PC's JSON-RPC logins.",
    "UIA_CHAT_LABEL": "Optional: the account's name in the app's chat notification options, when it is not the first DNS label of the server.",
    "UIA_CHAT_CHANNEL": "Optional: id of the discuss.channel the peer posts in; empty: the direct chat between the two users.",
    "UIA_SELF_LOGIN": "Login of the account the phone uses on that server.",
    "UIA_SELF_PASSWORD": "Its password: the PC checks on the server what the phone did, then undoes it (secret, typed without echo).",
    "UIA_PEER_LOGIN": "A second user of the same server, who posts the messages the phone must notify.",
    "UIA_PEER_PASSWORD": "The second user's password (secret, typed without echo).",
    "UIA_NTFY_LINK": "The erplibre-ntfy:setup link bench_setup pastes into the account's notification options (secret, typed without echo).",
    "UIA_CHAT_WAIT_HOURLY": "1: the level 4 check waits up to 65 minutes for the hourly poll.",
    "UIA_BENCH_SETUP": "1: lets bench_setup add the bench application to the phone; otherwise it skips every check.",
    "UIA_ALLOW_HTTP": "1: accepts an http:// server; https only otherwise.",
}

# La raison du refus d'une valeur (mobile_uia.invalid) -> son message.
REFUS = {
    "url": "{key}: expected a URL starting with http:// or https://; nothing saved.",
    "integer": "{key}: expected a positive integer id; nothing saved.",
    "flag": "{key}: expected 1 to turn it on, 0 or empty to turn it off; nothing saved.",
    "ntfy": "{key}: expected a link starting with erplibre-ntfy:setup?; nothing saved.",
}
# L'état d'un AVD (mobile_emulator.STATES) -> sa clé de traduction.
ETATS_EMULATEUR = {
    "ready": "Emulator: ready",
    "booting": "Emulator: booting",
    "no_adb": "Emulator: started, not seen by adb",
    "stopped": "Emulator: stopped",
}

# Le mode de navigation (mobile_emulator.NAVIGATION_OVERLAYS) -> sa clé de
# traduction.
NAVIGATIONS = {
    "threebutton": "3-button navigation",
    "gestural": "Gesture navigation",
}

# Le mode de rendu (mobile_emulator.GPU_MODES) -> sa clé de traduction dans
# les options d'un lancement, puis dans la liste où il se choisit.
GPU_LIBELLES = {
    "auto": "GPU auto",
    "hardware": "GPU hardware",
    "software": "GPU software",
}
GPU_CHOIX = {
    "auto": "auto: the emulator decides (hw.gpu.mode of the AVD)",
    "hardware": "hardware: the computer's GPU through its OpenGL driver (-gpu host), window required",
    "software": "software: SwiftShader on the processor (-gpu swiftshader_indirect)",
}

# Pourquoi le mode « hardware » ne sert pas (_mobile_hardware_problem) -> la
# clé de traduction qui le dit quand il n'est pas proposé, puis quand un
# mode retenu cède la place à « auto ».
MATERIEL_ECARTE = {
    "window": "Without a window, the hardware mode is not offered: the emulator needs its window to render through the GPU of the computer.",
    "xwayland": "Wayland session without XWayland (DISPLAY is empty): the hardware mode is not offered, its window goes through XWayland (QT_QPA_PLATFORM=xcb).",
}
MATERIEL_REPLI = {
    "window": "Without a window, the hardware mode gives way to auto.",
    "xwayland": "Wayland session without XWayland (DISPLAY is empty): the hardware mode gives way to auto.",
}


def _colonnes(lignes):
    """Les `lignes` (listes de cellules) alignées en colonnes séparées par
    deux espaces, chaque colonne à la largeur de sa plus longue cellule ;
    la dernière n'est pas complétée."""
    largeurs = [max(len(c) for c in colonne) for colonne in zip(*lignes)]
    return [
        "  ".join(c.ljust(n) for c, n in zip(ligne, largeurs)).rstrip()
        for ligne in lignes
    ]


def _sans_colonnes_vides(lignes, vide="–"):
    """Les `lignes` d'un tableau (l'en-tête d'abord) sans les colonnes dont
    chaque cellule sous l'en-tête vaut `vide` ; la première colonne, qui
    nomme la ligne, reste toujours."""
    if len(lignes) < 2:
        return lignes
    gardees = [
        i
        for i in range(len(lignes[0]))
        if i == 0 or any(ligne[i] != vide for ligne in lignes[1:])
    ]
    return [[ligne[i] for i in gardees] for ligne in lignes]


# L'état de batterie que lit mobile_emulator.parse_power_display -> sa clé
# de traduction.
ETATS_BATTERIE = {
    "charging": "Battery charging",
    "discharging": "Battery discharging",
    "not-charging": "Battery not charging",
    "not charging": "Battery not charging",
    "full": "Battery full",
    "unknown": "Battery state unknown",
}

# La raison du refus d'un fichier à envoyer (mobile_media_push.check et
# collect, puis unique) -> sa clé de traduction.
RAISONS_ENVOI = {
    "not_a_file": "not a file",
    "unreadable": "cannot be read",
    "not_media": "neither audio nor video by its content",
    "type_mismatch": "its content does not match its extension",
    "too_large": "over 4 GiB",
    "too_many": "over 500 files in one sending",
    "name_taken": "every suffix up to (999) is taken on the phone",
    "unprintable_name": "its path holds a control character",
}

# Les caractères qu'un nom d'album refuse, ceux de FAT, montrés tels quels.
CARACTERES_REFUSES = '" * / : < > ? \\ |'

# Le transport d'un appareil -> son libellé, le même dans les deux langues ;
# "emulator" seul se traduit, par _mobile_transport.
TRANSPORTS = {"usb": "USB", "wifi": "Wi-Fi"}


class MobileMenuMixin:
    def prompt_execute_mobile(self):
        print(f"📱 {t('Android devices over adb!')}")
        choices = [
            {"section": t("Devices")},
            {"prompt_description": t("Connected devices (USB and Wi-Fi)")},
            {"section": t("Wi-Fi")},
            {
                "prompt_description": t(
                    "Set up adb over Wi-Fi automatically (phone plugged in over USB)"
                )
            },
            {
                "prompt_description": t(
                    "Pair without a cable (Android 11+, Wireless debugging)"
                )
            },
            {"prompt_description": t("Disconnect the Wi-Fi devices")},
            {"section": t("Logs")},
            {
                "prompt_description": t(
                    "Show the phone logs (over USB or Wi-Fi)"
                )
            },
            {"section": t("Mobile app")},
            {"prompt_description": t("Mobile - Compile and run software")},
            {"prompt_description": t("Mobile - Compile the call probe (bench)")},
            {"section": t("uiautomator tests")},
            {
                "prompt_description": t(
                    "Run the migration history test (read-only)"
                )
            },
            {
                "prompt_description": t(
                    "Run create and sync (writes to the server)"
                )
            },
            {
                "prompt_description": t(
                    "Run the sync star checks (writes to the server)"
                )
            },
            {
                "prompt_description": t(
                    "Run the chat notifications, app closed (writes to the server)"
                )
            },
            {
                "prompt_description": t(
                    "Run the bench application setup (writes to the phone)"
                )
            },
            {
                "prompt_description": t(
                    "Run every scenario (writes to the server and the phone)"
                )
            },
            {"prompt_description": t("Semi-automatic tests (NFC card)")},
            {
                "prompt_description": t(
                    "Configure the tests (sync server, project, chat)"
                )
            },
            {"prompt_description": t("List the scenarios")},
            {"section": t("Diagnostic")},
            {
                "prompt_description": t(
                    "Gradle deprecation warnings (before a Gradle upgrade)"
                )
            },
            {
                "prompt_description": t(
                    "Mobile - RAM and CPU ranking of the phone's apps"
                )
            },
            {"prompt_description": t("Mobile - Network ports of the apps (adb)")},
            {"section": t("Test bench")},
            {"prompt_description": t("Mobile test bench (TUI)")},
            {"section": t("Emulators")},
            {"prompt_description": t("Emulator status")},
            {"prompt_description": t("Start an emulator")},
            {"prompt_description": t("Stop an emulator")},
            {"prompt_description": t("Restart an emulator")},
            {"prompt_description": t("Stop all emulators")},
            {"prompt_description": t("Create an emulator")},
            {"prompt_description": t("Download a system image")},
            {"prompt_description": t("Delete an emulator")},
            {"prompt_description": t("Wipe the data of an emulator")},
            {"section": t("App on an emulator")},
            {"prompt_description": t("Install the app on an emulator")},
            {"prompt_description": t("Launch the app on an emulator")},
            {"prompt_description": t("Screenshot of an emulator")},
            {"prompt_description": t("WebView of an emulator")},
            {"section": t("Snapshots and simulation")},
            {"prompt_description": t("Snapshots of an emulator")},
            {"prompt_description": t("Simulate network and battery on an emulator")},
            {"section": t("Code checks")},
            {"prompt_description": t("Mobile - Check the types (npm run typecheck)")},
            {"section": t("Media library")},
            {
                "prompt_description": t(
                    "Mobile - Push music and videos to an album (adb)"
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
                self._mobile_devices()
            elif status == "2":
                self._mobile_wifi_auto()
            elif status == "3":
                self._mobile_pair()
            elif status == "4":
                self._mobile_disconnect()
            elif status == "5":
                self._mobile_logs()
            elif status == "6":
                self._mobile_compile_and_run()
            elif status == "7":
                self._mobile_call_probe_build()
            elif status == "8":
                self._mobile_uia_history()
            elif status == "9":
                self._mobile_uia_create_and_sync()
            elif status == "10":
                self._mobile_uia_stars()
            elif status == "11":
                self._mobile_uia_chat()
            elif status == "12":
                self._mobile_uia_bench()
            elif status == "13":
                self._mobile_uia_all()
            elif status == "14":
                self._mobile_uia_semi_auto()
            elif status == "15":
                self._mobile_uia_configure()
            elif status == "16":
                self._mobile_uia_list()
            elif status == "17":
                self._mobile_gradle_warnings()
            elif status == "18":
                self._mobile_app_top()
            elif status == "19":
                self._mobile_app_ports()
            elif status == "20":
                self._mobile_bench_tui()
            elif status == "21":
                self._mobile_emulators_status()
            elif status == "22":
                self._mobile_emulator_start()
            elif status == "23":
                self._mobile_emulator_stop()
            elif status == "24":
                self._mobile_emulator_restart()
            elif status == "25":
                self._mobile_emulators_stop_all()
            elif status == "26":
                self._mobile_emulator_create()
            elif status == "27":
                self._mobile_emulator_download_image()
            elif status == "28":
                self._mobile_emulator_delete()
            elif status == "29":
                self._mobile_emulator_wipe()
            elif status == "30":
                self._mobile_emulator_install_app()
            elif status == "31":
                self._mobile_emulator_launch_app()
            elif status == "32":
                self._mobile_emulator_screenshot()
            elif status == "33":
                self._mobile_emulator_webview()
            elif status == "34":
                self._mobile_emulator_snapshots()
            elif status == "35":
                self._mobile_emulator_simulate()
            elif status == "36":
                self._mobile_typecheck()
            elif status == "37":
                self._mobile_media_push()
            else:
                print(t("Command not found !"))

    def _mobile_bench_tui(self):
        """Ouvre l'écran du banc d'essai dans son propre processus, au
        terminal : un plantage de l'écran ne fait pas tomber TODO. Rend son
        code de retour, ou None sans Textual."""
        from script.todo import textual_setup

        if not textual_setup.ensure():
            return None
        # jusqu_au_bout : l'écran reçoit lui aussi le Ctrl+C du terminal et
        # peut arrêter ses serveurs en sortant ; il doit pouvoir finir.
        return todo_journal.lancer_au_terminal(
            [sys.executable, "script/todo/mobile_bench_tui.py"],
            check=False,
            jusqu_au_bout=True,
        ).returncode

    def _mobile_emulators_status(self):
        """L'état des émulateurs, en lecture seule : une ligne par AVD,
        ceux qui tournent d'abord (mobile_emulator.snapshot), puis un
        second tableau pour les émulateurs en marche, puis chaque
        vérification de l'environnement, suivie de son conseil quand elle
        échoue. Deux tableaux de sept colonnes, sans celles qui sont vides
        à chaque ligne, tiennent dans 100 colonnes là où un seul de treize
        en prendrait plus de 120 ; le rendu graphique, dont le moteur
        d'un GPU tient une quarantaine de caractères, suit sur une ligne
        par AVD (_mobile_emulator_gpu_cell). Rien ne démarre, ne s'arrête
        ni ne s'écrit."""
        print(f"{t('Emulator status')}")
        instantane = mobile_emulator.snapshot()
        if instantane.statuses:
            entete = ["AVD", "API", "ABI", "Play", t("Profile"), t("Disk"), t("State")]
            lignes = [entete]
            lignes += [self._mobile_emulator_row(s) for s in instantane.statuses]
            for ligne in _colonnes(_sans_colonnes_vides(lignes)):
                print(f"  {ligne}")
            en_marche = [s for s in instantane.statuses if s.state != "stopped"]
            if en_marche:
                print()
                print(f"  {t('Running emulators')}")
                entete = [
                    "AVD",
                    t("Serial"),
                    "PID",
                    t("Emulator column: uptime"),
                    "RAM",
                    "WebView",
                    t("Screen"),
                ]
                lignes = [entete]
                lignes += [self._mobile_emulator_run_row(s) for s in en_marche]
                for ligne in _colonnes(_sans_colonnes_vides(lignes)):
                    print(f"  {ligne}")
            memoire = mobile_adb.load_memory(RACINE)
            print()
            print(f"  {t('Graphics rendering')}")
            lignes = [
                [s.name, self._mobile_emulator_gpu_cell(s, memoire)]
                for s in instantane.statuses
            ]
            for ligne in _colonnes(lignes):
                print(f"  {ligne}")
        else:
            print(
                f"  {t('No AVD in {path}: create one with Android Studio › Device Manager, or avdmanager create avd.').format(path=instantane.avd_dir)}"
            )
        print()
        print(t("Environment"))
        for verif in instantane.checks:
            marque = "✓" if verif.ok else "✗"
            print(f"  {marque} {t(verif.label)}  {verif.detail}".rstrip())
            if not verif.ok and verif.advice:
                print(f"      → {t(verif.advice)}")

    @staticmethod
    def _mobile_emulator_row(statut):
        """Les cellules de l'AVD d'un mobile_emulator.EmulatorStatus et son
        état ; « – » sans Play Store, « ? » pour ce que les fichiers de
        l'AVD ne disent pas."""
        avd = statut.avd or mobile_emulator.AvdInfo(statut.name)
        return [
            statut.name,
            avd.api or "?",
            avd.abi or "?",
            "✓" if avd.playstore else "–",
            avd.device or "?",
            mobile_emulator.format_size(avd.size),
            t(ETATS_EMULATEUR.get(statut.state, statut.state)),
        ]

    @staticmethod
    def _mobile_emulator_run_row(statut):
        """Les cellules de l'émulateur en marche d'un
        mobile_emulator.EmulatorStatus : numéro de série, processus,
        WebView et écran ; « – » pour ce qui ne se lit pas encore (pas de
        processus vu, pas d'adb, Android qui démarre)."""
        vide = "–"
        processus = statut.pid is not None
        return [
            statut.name,
            statut.serial or vide,
            str(statut.pid) if processus else vide,
            mobile_emulator.format_uptime(statut.uptime) if processus else vide,
            mobile_emulator.format_size(statut.rss_kb * 1024) if processus else vide,
            statut.webview or vide,
            statut.screen or vide,
        ]

    @staticmethod
    def _mobile_emulator_renderer_cell(statut):
        """Le moteur de rendu d'un mobile_emulator.EmulatorStatus : le nom
        du GPU qui rend, « logiciel (SwiftShader) », « ? » quand un
        émulateur prêt ne le dit pas ou qu'adb ne voit pas son processus,
        « – » pendant son démarrage."""
        if statut.state == "booting":
            return "–"
        if statut.state != "ready":
            return "?"
        if not statut.renderer:
            return "?"
        if mobile_emulator.is_software_renderer(statut.renderer):
            return t("software (SwiftShader)")
        return statut.renderer

    @staticmethod
    def _mobile_gpu_label(mode):
        """« GPU auto », « GPU matériel », « GPU logiciel » pour un mode de
        GPU_LIBELLES ; « GPU <valeur> » pour une autre valeur de `-gpu`,
        « GPU ? » pour un mode qui ne se lit pas (None)."""
        if mode in GPU_LIBELLES:
            return t(GPU_LIBELLES[mode])
        return f"GPU {mode or '?'}"

    def _mobile_emulator_gpu_cell(self, statut, memoire):
        """Le rendu graphique d'un mobile_emulator.EmulatorStatus. En
        marche : le mode de sa ligne de commande, puis le moteur de rendu
        (_mobile_emulator_renderer_cell), « GPU auto → logiciel
        (SwiftShader) ». Arrêté : le mode retenu pour son prochain
        démarrage dans `memoire` (le souvenir du menu), « auto » sans
        mode retenu."""
        if statut.state == "stopped":
            mode = mobile_emulator.remembered_gpu(memoire, statut.name)
            return t("{mode}, at the next start").format(
                mode=self._mobile_gpu_label(mode or mobile_emulator.GPU_DEFAULT)
            )
        rendu = self._mobile_emulator_renderer_cell(statut)
        return f"{self._mobile_gpu_label(statut.gpu_mode)} → {rendu}"

    @staticmethod
    def _mobile_emulator_statuses():
        """Les mobile_emulator.EmulatorStatus du dossier des AVD, sans
        mesurer leur taille sur le disque ; ceux qui tournent d'abord."""
        avds = mobile_emulator.read_avds(
            mobile_emulator.avd_home(), du=lambda _chemin: None
        )
        return mobile_emulator.statuses(avds, adb=mobile_adb.adb_path())

    def _mobile_emulator_pick(self, statuts):
        """Le statut choisi parmi `statuts` par son numéro, la liste
        affichée d'abord ; None sur Entrée ou une réponse hors liste."""
        for i, statut in enumerate(statuts, 1):
            api = statut.avd.api if statut.avd and statut.avd.api else "?"
            etat = t(ETATS_EMULATEUR.get(statut.state, statut.state))
            ligne = f"{statut.name}  API {api}  {etat}  {statut.serial or ''}"
            print(f"  [{i}] {ligne.rstrip()}")
        reponse = input(t("Emulator number, Enter to cancel: ")).strip()
        return self._mobile_number(statuts, reponse)

    @staticmethod
    def _mobile_emulator_options_label(
        window, cold_boot, gpu=mobile_emulator.GPU_DEFAULT
    ):
        """« avec fenêtre, démarrage rapide, GPU auto », dans la langue du
        menu."""
        fenetre = t("with a window") if window else t("without a window")
        demarrage = t("cold boot") if cold_boot else t("quick boot")
        return f"{fenetre}, {demarrage}, {t(GPU_LIBELLES[gpu])}"

    @staticmethod
    def _mobile_has_display():
        """Vrai quand une fenêtre peut s'ouvrir : $DISPLAY ou
        $WAYLAND_DISPLAY non vide."""
        return bool(os.environ.get("DISPLAY") or os.environ.get("WAYLAND_DISPLAY"))

    def _mobile_emulator_ask_window(self):
        """Vrai quand l'émulateur part avec une fenêtre. Sans affichage
        (_mobile_has_display), il part sans, sans le demander."""
        if self._mobile_has_display():
            return not self._is_yes(input(t("Without a window (headless)? (y/N): ")))
        print(f"  {t('No display: the emulator starts without a window.')}")
        return False

    @staticmethod
    def _mobile_hardware_problem(window):
        """Pourquoi le mode « hardware » ne peut pas servir, une clé de
        MATERIEL_ECARTE et de MATERIEL_REPLI ; None quand il le peut. Il
        exige une fenêtre, et, dans une session Wayland, XWayland
        (mobile_emulator.xwayland_missing), sa fenêtre partant avec
        QT_QPA_PLATFORM=xcb."""
        if not window:
            return "window"
        if mobile_emulator.xwayland_missing():
            return "xwayland"
        return None

    def _mobile_emulator_usable_gpu(self, window, gpu):
        """`gpu`, ou « auto » à la place de « hardware » quand celui-ci ne
        peut pas servir (_mobile_hardware_problem), après avoir dit
        pourquoi."""
        if gpu != "hardware":
            return gpu
        probleme = self._mobile_hardware_problem(window)
        if probleme is None:
            return gpu
        print(f"  {t(MATERIEL_REPLI[probleme])}")
        return mobile_emulator.GPU_DEFAULT

    def _mobile_emulator_ask_gpu(self, window, defaut=None):
        """Le mode de rendu (clé de mobile_emulator.GPU_MODES), choisi par
        son numéro. « hardware » exige une fenêtre, et XWayland dans une
        session Wayland (_mobile_hardware_problem) : sans eux, il n'est
        pas proposé, et une ligne dit pourquoi. Entrée, ou une réponse
        hors liste, garde `defaut` (le dernier choix de l'AVD) quand il
        est proposé, « auto » sinon."""
        probleme = self._mobile_hardware_problem(window)
        modes = [
            m for m in mobile_emulator.GPU_MODES if probleme is None or m != "hardware"
        ]
        if defaut not in modes:
            defaut = mobile_emulator.GPU_DEFAULT
        print(f"  {t('Graphics rendering:')}")
        for i, mode in enumerate(modes, 1):
            print(f"    [{i}] {t(GPU_CHOIX[mode])}")
        if probleme is not None:
            print(f"  {t(MATERIEL_ECARTE[probleme])}")
        invite = t("Rendering number, Enter for {mode}: ").format(
            mode=t(GPU_LIBELLES[defaut])
        )
        return self._mobile_number(modes, input(invite).strip()) or defaut

    def _mobile_emulator_ask_options(self, avd=None):
        """Demande les options de lancement ; rend (fenêtre, à froid, mode
        de rendu). Le mode retenu au dernier lancement de `avd` est
        proposé par Entrée."""
        window = self._mobile_emulator_ask_window()
        cold_boot = self._is_yes(
            input(t("Cold boot, without the quick-boot snapshot? (y/N): "))
        )
        retenu = None
        if avd is not None:
            retenu = mobile_emulator.remembered_gpu(mobile_adb.load_memory(RACINE), avd)
        return window, cold_boot, self._mobile_emulator_ask_gpu(window, retenu)

    def _mobile_emulator_tools(self):
        """Le chemin de l'émulateur quand il peut démarrer ; None après
        avoir dit ce qui manque (l'exécutable, ou /dev/kvm)."""
        emulateur = mobile_emulator.emulator_path()
        if emulateur is None:
            print(f"  ⚠ {t(mobile_emulator.EMULATOR_MISSING)}")
            return None
        probleme = mobile_emulator.kvm_problem()
        if probleme:
            print(f"  ⚠ {t(probleme)}")
            return None
        return emulateur

    def _mobile_emulator_launch(
        self,
        emulateur,
        avd,
        window,
        cold_boot,
        wipe_data=False,
        gpu=mobile_emulator.GPU_DEFAULT,
    ):
        """Lance `avd` avec ses options, mode de rendu `gpu` compris,
        retient celles-ci pour le redémarrage, puis suit son démarrage sur
        une ligne de progression.
        `wipe_data` remet d'abord ses données à l'état d'usine
        (`-wipe-data`) ; ce lancement-là ne se retient pas. Prêt, il
        reçoit le mode de navigation qui reste à lui poser
        (_mobile_emulator_apply_navigation). Ctrl+C rend la main au menu :
        l'émulateur, dans sa propre session, continue de démarrer. Rend
        l'issue de wait_started, None quand rien n'a pu partir ou après
        Ctrl+C."""
        options = self._mobile_emulator_options_label(window, cold_boot, gpu)
        if wipe_data:
            options += f", {t('data wiped')}"
        try:
            journal = mobile_emulator.log_path(RACINE, avd)
            print(
                f"  {t('Starting {avd} ({options}), log: {path}').format(avd=avd, options=options, path=journal)}"
            )
            if mobile_emulator.start_env(gpu) is not None:
                print(
                    f"  {t('Wayland session: the emulator window goes through XWayland (QT_QPA_PLATFORM=xcb).')}"
                )
            proc = mobile_emulator.start_emulator(
                emulateur,
                avd,
                log=journal,
                window=window,
                cold_boot=cold_boot,
                prefix=None,
                wipe_data=wipe_data,
                gpu=gpu,
            )
        except (OSError, ValueError) as e:
            print(f"  ⚠ {t('The emulator could not start:')} {e}")
            return None
        try:
            if not wipe_data:
                memoire = mobile_adb.load_memory(RACINE)
                mobile_adb.save_memory(
                    RACINE,
                    mobile_emulator.remember_options(
                        memoire, avd, window, cold_boot, gpu
                    ),
                )
        except OSError as e:
            print(f"  ⚠ {t('The start options could not be remembered:')} {e}")

        def progression(secondes, serial):
            if serial:
                texte = t("{seconds}s, booting on {serial}").format(
                    seconds=int(secondes), serial=serial
                )
            else:
                texte = t("{seconds}s, waiting for adb").format(seconds=int(secondes))
            print(f"\r  ⏳ {texte}\033[K", end="", flush=True)

        adb = mobile_adb.adb_path()
        try:
            issue, serial = mobile_emulator.wait_started(
                avd, proc, adb=adb, progress=progression
            )
        except KeyboardInterrupt:
            print()
            print(
                f"  {t('Back to the menu: {avd} keeps booting in the background.').format(avd=avd)}"
            )
            return None
        print()
        if issue == "ready":
            print(
                f"  ✓ {t('{avd} is ready on {serial}.').format(avd=avd, serial=serial)}"
            )
            self._mobile_emulator_apply_navigation(avd, serial, adb)
        elif issue == "exited":
            print(
                f"  ⚠ {t('{avd} stopped while booting; the end of its log:').format(avd=avd)}"
            )
            for ligne in mobile_emulator.log_tail(journal):
                print(f"      {ligne}")
        else:
            print(
                f"  ⚠ {t('{avd} is not ready yet; it keeps booting, Emulator status follows it.').format(avd=avd)}"
            )
        return issue

    def _mobile_emulators_stopped(self):
        """Les statuts des AVD arrêtés du dossier des AVD : ni adb ni ps ne
        voient leur émulateur."""
        return [
            s
            for s in self._mobile_emulator_statuses()
            if s.state == "stopped" and s.avd is not None and s.pid is None
        ]

    def _mobile_emulator_start(self):
        """Démarre un AVD arrêté du dossier des AVD, choisi par son
        numéro, avec ses options demandées, mode de rendu compris
        (_mobile_emulator_launch)."""
        emulateur = self._mobile_emulator_tools()
        if emulateur is None:
            return
        arretes = self._mobile_emulators_stopped()
        if not arretes:
            print(f"  {t('No stopped AVD to start.')}")
            return
        statut = self._mobile_emulator_pick(arretes)
        if statut is None:
            return
        window, cold_boot, gpu = self._mobile_emulator_ask_options(statut.name)
        self._mobile_emulator_launch(emulateur, statut.name, window, cold_boot, gpu=gpu)

    def _mobile_emulators_running(self):
        """Les statuts des émulateurs en marche ; None après l'avoir dit
        quand aucun ne tourne."""
        en_marche = [
            s for s in self._mobile_emulator_statuses() if s.state != "stopped"
        ]
        if not en_marche:
            print(f"  {t('No running emulator.')}")
            return None
        return en_marche

    @staticmethod
    def _mobile_emulator_halt(statut):
        """Arrête l'émulateur de `statut` (mobile_emulator.stop_and_wait)
        et dit comment, une ligne de progression pendant l'attente ; rend
        vrai quand il est arrêté, faux sinon. Un numéro de série hors
        `emulator-<port>` est refusé sans commande. Ctrl+C rend None après
        avoir dit que l'émulateur peut encore être en train de s'arrêter :
        l'appelant rend alors la main au menu."""
        print(f"  {t('Stopping {avd}…').format(avd=statut.name)}")
        ligne = []

        def progression(secondes):
            texte = t("{seconds}s, waiting for {avd} to stop").format(
                seconds=int(secondes), avd=statut.name
            )
            print(f"\r  ⏳ {texte}\033[K", end="", flush=True)
            ligne[:] = [True]

        try:
            arrete, moyen, message = mobile_emulator.stop_and_wait(
                statut.name,
                serial=statut.serial,
                pid=statut.pid,
                adb=mobile_adb.adb_path(),
                progress=progression,
            )
        except ValueError as e:
            print(f"  ⚠ {e}")
            return False
        except KeyboardInterrupt:
            print()
            print(
                f"  {t('Back to the menu: {avd} may still be stopping.').format(avd=statut.name)}"
            )
            return None
        if ligne:
            print()
        if arrete:
            cles = {
                "console": "{avd} stopped through its console.",
                "sigterm": "{avd} stopped by SIGTERM.",
            }
            cle = cles.get(moyen, "{avd} stopped.")
            print(f"  ✓ {t(cle).format(avd=statut.name)}")
        else:
            print(
                f"  ⚠ {t('{avd} is still running.').format(avd=statut.name)} {message}".rstrip()
            )
        return arrete

    def _mobile_emulator_stop(self):
        """Arrête un émulateur en marche, choisi par son numéro."""
        en_marche = self._mobile_emulators_running()
        if not en_marche:
            return
        statut = self._mobile_emulator_pick(en_marche)
        if statut is not None:
            self._mobile_emulator_halt(statut)

    def _mobile_emulators_stop_all(self):
        """Arrête chaque émulateur en marche, la liste montrée et
        confirmée d'abord (défaut non)."""
        en_marche = self._mobile_emulators_running()
        if not en_marche:
            return
        for statut in en_marche:
            print(f"  - {statut.name}  {statut.serial or ''}".rstrip())
        invite = t("Stop these {count} emulators? (y/N): ")
        if not self._is_yes(input(invite.format(count=len(en_marche)))):
            return
        for statut in en_marche:
            if self._mobile_emulator_halt(statut) is None:
                return

    def _mobile_emulator_restart(self):
        """Arrête un émulateur en marche puis le relance : avec les
        options retenues à son dernier lancement par le menu quand on les
        garde, mode de rendu compris (« auto » sans mode retenu), sinon
        avec celles qu'on donne. Sans affichage, une fenêtre retenue cède
        la place au mode sans fenêtre, et le rendu « hardware », qui exige
        une fenêtre et, sous Wayland, XWayland, à « auto »
        (_mobile_emulator_usable_gpu). Rien ne repart s'il ne s'est pas
        arrêté, ni après Ctrl+C pendant l'arrêt."""
        emulateur = self._mobile_emulator_tools()
        if emulateur is None:
            return
        en_marche = self._mobile_emulators_running()
        if not en_marche:
            return
        statut = self._mobile_emulator_pick(en_marche)
        if statut is None:
            return
        memoire = mobile_adb.load_memory(RACINE)
        retenues = mobile_emulator.remembered_options(memoire, statut.name)
        if retenues is not None:
            gpu = mobile_emulator.remembered_gpu(memoire, statut.name)
            retenues += (gpu or mobile_emulator.GPU_DEFAULT,)
        if retenues is not None and retenues[0] and not self._mobile_has_display():
            print(f"  {t('No display: the emulator starts without a window.')}")
            retenues = (False, retenues[1], retenues[2])
        if retenues is not None:
            window, cold_boot, gpu = retenues
            retenues = (
                window,
                cold_boot,
                self._mobile_emulator_usable_gpu(window, gpu),
            )
        if retenues is not None:
            invite = t(
                "Restart with the options of its last start ({options})? (Y/n): "
            )
            libelle = self._mobile_emulator_options_label(*retenues)
            if self._is_no(input(invite.format(options=libelle))):
                retenues = None
        options = retenues or self._mobile_emulator_ask_options(statut.name)
        arrete = self._mobile_emulator_halt(statut)
        if arrete is None:
            return
        if not arrete:
            print(f"  {t('Restart cancelled: the emulator did not stop.')}")
            return
        window, cold_boot, gpu = options
        self._mobile_emulator_launch(emulateur, statut.name, window, cold_boot, gpu=gpu)

    @staticmethod
    def _mobile_emulator_apply_navigation(avd, serial, adb):
        """Pose sur l'émulateur prêt `serial` le mode de navigation retenu
        pour `avd` tant qu'il ne l'est pas (après sa création ou un
        effacement de ses données), puis le retient comme posé. Sans mode
        retenu, rien ne part."""
        memoire = mobile_adb.load_memory(RACINE)
        mode, pose = mobile_emulator.navigation_of(memoire, avd)
        if mode is None or pose:
            return
        libelle = t(NAVIGATIONS[mode])
        try:
            ok, message = mobile_emulator.set_navigation(serial, mode, adb=adb)
        except ValueError as e:
            print(f"  ⚠ {e}")
            return
        if not ok:
            print(
                f"  ⚠ {t('The navigation could not be set ({navigation}):').format(navigation=libelle)} {message}".rstrip()
            )
            return
        print(f"  ✓ {libelle}")
        try:
            mobile_adb.save_memory(
                RACINE,
                mobile_emulator.remember_navigation(memoire, avd, mode, applied=True),
            )
        except OSError as e:
            print(f"  ⚠ {t('The start options could not be remembered:')} {e}")

    @staticmethod
    def _mobile_emulator_sdk_tool(nom):
        """Le chemin de `nom` (sdkmanager, avdmanager) et la racine du SDK
        qui le porte (mobile_emulator.sdk_of_tool) : l'outil, les images
        et l'espace libre lus ensuite visent le même SDK. (None, None)
        après avoir dit ce qui manque, le SDK ou ses Command-line Tools."""
        chemin = mobile_emulator.sdk_tool(nom)
        if chemin is not None:
            return chemin, mobile_emulator.sdk_of_tool(chemin)
        if mobile_emulator.sdk_root() is None:
            print(f"  ⚠ {t(mobile_emulator.SDK_MISSING)}")
        else:
            print(f"  ⚠ {t(mobile_emulator.CMDLINE_TOOLS_MISSING)}")
        return None, None

    @staticmethod
    def _mobile_emulator_confirm_name(nom, avertissement):
        """Vrai quand `nom` est retapé à l'identique après `avertissement` :
        recopier le nom oblige à regarder l'AVD visé, là où « o » se tape
        par réflexe."""
        print(f"  ⚠ {avertissement}")
        if input(f"💬 {t('Type its name to confirm: ')}").strip() != nom:
            print(f"  {t('Nothing to do.')}")
            return False
        return True

    @staticmethod
    def _mobile_emulator_output(sortie, lignes=10):
        """Les `lignes` dernières lignes de `sortie`, en retrait."""
        for ligne in (sortie or "").splitlines()[-lignes:]:
            print(f"      {ligne}")

    @staticmethod
    def _mobile_ask_int(invite, defaut, minimum, maximum):
        """L'entier saisi à `invite` (qui reçoit {value}, le défaut), le
        défaut sur Entrée ; None après l'avoir dit quand la réponse sort de
        [minimum, maximum]."""
        reponse = input(invite.format(value=defaut)).strip()
        if not reponse:
            return defaut
        if reponse.isascii() and reponse.isdigit():
            valeur = int(reponse)
            if minimum <= valeur <= maximum:
                return valeur
        print(
            f"  ⚠ {t('Expected a whole number from {minimum} to {maximum}.').format(minimum=minimum, maximum=maximum)}"
        )
        return None

    def _mobile_emulator_pick_image(self, images, proposee=None):
        """L'image système choisie parmi `images` par son numéro ;
        `proposee` sur Entrée quand elle est donnée, sinon None sur Entrée.
        None pour une réponse hors liste."""
        lignes = [
            [f"[{i}]", f"API {image.api}", image.tag, image.abi]
            for i, image in enumerate(images, 1)
        ]
        for ligne in _colonnes(lignes):
            print(f"  {ligne}")
        if proposee is None:
            invite = t("System image number, Enter to cancel: ")
        else:
            invite = t("System image number (Enter: {number}): ").format(
                number=images.index(proposee) + 1
            )
        reponse = input(invite).strip()
        if not reponse and proposee is not None:
            return proposee
        return self._mobile_number(images, reponse)

    @staticmethod
    def _mobile_emulator_ask_name(image, existants):
        """Le nom du nouvel AVD, mobile_emulator.propose_avd_name sur
        Entrée ; None après l'avoir dit pour un nom invalide ou déjà pris."""
        proposition = mobile_emulator.propose_avd_name(image, existants)
        invite = t("AVD name (Enter: {name}): ").format(name=proposition)
        nom = input(invite).strip() or proposition
        if not mobile_emulator.is_avd_name(nom):
            print(
                f"  ⚠ {t('Invalid AVD name: letters, digits, . _ and - only, not starting with -.')}"
            )
            return None
        if nom in existants:
            print(f"  ⚠ {t('An AVD named {avd} already exists.').format(avd=nom)}")
            return None
        return nom

    def _mobile_emulator_choose_reference(self, telephones, profils):
        """Le choix de référence quand aucun téléphone ne s'impose seul :
        les téléphones joignables `telephones` (modèle, numéro de série
        masqué, lien) puis les profils `profils` d'avdmanager, sans
        présélection. Rend l'Appareil choisi par son numéro, ou le profil
        tapé ; None après l'avoir dit sur Entrée, un numéro hors liste ou
        un profil inconnu."""
        if telephones:
            print(
                f"  {t('Several phones are reachable: choose the one the emulator copies, or an avdmanager profile.')}"
            )
            lignes = [
                [
                    f"[{i}]",
                    a.model or "?",
                    mobile_emulator.mask_serial(a.serial),
                    TRANSPORTS[a.transport],
                ]
                for i, a in enumerate(telephones, 1)
            ]
            for ligne in _colonnes(lignes):
                print(f"  {ligne}")
            invite = t("Phone number or avdmanager profile, Enter to cancel: ")
        else:
            print(
                f"  {t('No phone reachable over USB or adb Wi-Fi to copy: choose an avdmanager profile.')}"
            )
            invite = t("avdmanager profile, Enter to cancel: ")
        print(f"  {t('Device profiles of avdmanager:')}")
        for ligne in textwrap.wrap(", ".join(profils) or "–", 76):
            print(f"    {ligne}")
        reponse = input(invite).strip()
        if not reponse:
            print(
                f"  {t('Nothing created: no reference phone and no device profile chosen.')}"
            )
            return None
        if telephones and reponse.isascii() and reponse.isdigit():
            choisi = self._mobile_number(telephones, reponse)
            if choisi is None:
                print(t("Unknown choice: {choice}").format(choice=reponse))
            return choisi
        if profils and reponse not in profils:
            print(f"  ⚠ {t('Unknown device profile: {device}').format(device=reponse)}")
            return None
        return reponse

    def _mobile_emulator_reference(self, avdmanager):
        """La référence du nouvel AVD : (profil avdmanager, PhoneProfile du
        téléphone copié ou None, générique), ou None quand rien n'est
        choisi, après l'avoir dit.

        Le téléphone que mobile_emulator.pick_reference désigne seul
        (l'unique en USB, sinon l'unique en Wi-Fi) ; sinon le choix de
        _mobile_emulator_choose_reference, un profil tapé servant tel
        quel. Le téléphone se lit (mobile_emulator.phone_profile), son
        profil se déduit (mobile_emulator.choose_device), puis le tout
        s'affiche et se confirme (défaut oui). `générique` vrai : l'écran
        du téléphone est à poser dans le config.ini."""
        print(f"  {t('Reading the device profiles of avdmanager…')}")
        profils = mobile_emulator.list_devices(avdmanager)
        adb = mobile_adb.adb_path()
        appareils = mobile_adb.devices(adb) if adb else []
        telephone = mobile_emulator.pick_reference(appareils)
        if telephone is None:
            choix = self._mobile_emulator_choose_reference(
                mobile_emulator.reference_phones(appareils), profils
            )
            if choix is None:
                return None
            if isinstance(choix, str):
                return choix, None, False
            telephone = choix
        try:
            profil = mobile_emulator.phone_profile(
                telephone.serial, telephone.transport, adb=adb
            )
        except ValueError as e:
            print(f"  ⚠ {e}")
            return None
        if not profil.model and profil.screen is None:
            print(
                f"  ⚠ {t('The phone {serial} could not be read: nothing is created.').format(serial=mobile_emulator.mask_serial(profil.serial))}"
            )
            return None
        appareil, generique = mobile_emulator.choose_device(profil, profils)
        ecran = "×".join(str(n) for n in profil.screen) if profil.screen else "?"
        if not generique:
            cible = t("profile {device}").format(device=appareil)
        elif appareil:
            cible = t("generic profile {device} + copied screen").format(
                device=appareil
            )
        else:
            cible = t("default profile of avdmanager + copied screen")
        resume = t(
            "Reference: {model} ({link}) — screen {screen}, density {density}, Android API {api} → {target}"
        ).format(
            model=profil.model or "?",
            link=TRANSPORTS[profil.transport],
            screen=ecran,
            density=profil.density or "?",
            api=profil.api or "?",
            target=cible,
        )
        print(f"  {resume}")
        if self._is_no(input(t("Create the emulator from this reference? (Y/n): "))):
            print(f"  {t('Nothing to do.')}")
            return None
        return appareil, profil, generique

    @staticmethod
    def _mobile_emulator_ask_navigation(image):
        """Le mode de navigation du nouvel AVD : trois boutons sur Entrée ou
        1, gestes sur 2 ; None sans demander pour une API qui ne porte que
        les trois boutons."""
        if not mobile_emulator.navigation_supported(image.api):
            return None
        print(f"  [1] {t('3-button navigation')}")
        print(f"  [2] {t('Gesture navigation')}")
        while True:
            reponse = input(t("Navigation (Enter: 1): ")).strip()
            if reponse in ("", "1"):
                return "threebutton"
            if reponse == "2":
                return "gestural"
            print(t("Unknown choice: {choice}").format(choice=reponse))

    def _mobile_emulator_create(self):
        """Crée un AVD copié du téléphone de référence, sur une image
        système installée.

        La référence vient d'abord (_mobile_emulator_reference) : aucun
        profil n'est imposé, et sans téléphone ni profil choisi rien ne se
        crée. L'image est choisie par son numéro, celle de l'API du
        téléphone proposée sur Entrée quand elle est installée ; puis le
        nom, la navigation, la mémoire vive et la partition de données,
        chacun avec un défaut sur Entrée. avdmanager le crée sans rien
        demander au terminal, puis son config.ini reçoit
        mobile_emulator.avd_settings, et l'écran du téléphone sur un profil
        générique. Le mode de navigation, retenu, se pose au premier
        démarrage prêt lancé par le menu ; on propose de le démarrer
        aussitôt."""
        avdmanager, sdk = self._mobile_emulator_sdk_tool("avdmanager")
        if avdmanager is None:
            return
        images = mobile_emulator.installed_images(sdk)
        if not images:
            print(
                f"  {t('No system image installed: download one with Download a system image.')}"
            )
            return
        reference = self._mobile_emulator_reference(avdmanager)
        if reference is None:
            return
        profil, telephone, generique = reference
        proposee = None
        if telephone is not None:
            proposee = mobile_emulator.image_for_api(
                images, telephone.api, mobile_emulator.host_abi()
            )
        image = self._mobile_emulator_pick_image(images, proposee)
        if image is None:
            return
        dossier_avd = mobile_emulator.avd_home()
        existants = {
            a.name for a in mobile_emulator.read_avds(dossier_avd, du=lambda _c: None)
        }
        nom = self._mobile_emulator_ask_name(image, existants)
        if nom is None:
            return
        navigation = self._mobile_emulator_ask_navigation(image)
        ram = self._mobile_ask_int(
            t("RAM in MiB (Enter: {value}): "),
            mobile_emulator.DEFAULT_RAM_MB,
            1024,
            16384,
        )
        if ram is None:
            return
        donnees = self._mobile_ask_int(
            t("Data partition in GiB (Enter: {value}): "),
            mobile_emulator.DEFAULT_DATA_GB,
            2,
            256,
        )
        if donnees is None:
            return
        print(
            f"  {t('Creating {avd}: {package}, {device}…').format(avd=nom, package=image.package, device=profil or '–')}"
        )
        try:
            ok, sortie = mobile_emulator.create_avd(
                avdmanager, nom, image.package, profil
            )
        except ValueError as e:
            print(f"  ⚠ {e}")
            return
        dossier = mobile_emulator.avd_dir_of(dossier_avd, nom) if ok else None
        if dossier is None:
            print(f"  ⚠ {t('avdmanager did not create {avd}:').format(avd=nom)}")
            self._mobile_emulator_output(sortie)
            return
        reglages = mobile_emulator.avd_settings(ram, donnees, image.playstore)
        if generique and telephone is not None:
            reglages.update(mobile_emulator.screen_settings(telephone))
        try:
            mobile_emulator.update_ini(dossier / "config.ini", reglages)
        except OSError as e:
            print(f"  ⚠ {t('The settings of the AVD could not be written:')} {e}")
        if navigation:
            try:
                mobile_adb.save_memory(
                    RACINE,
                    mobile_emulator.remember_navigation(
                        mobile_adb.load_memory(RACINE), nom, navigation
                    ),
                )
            except OSError as e:
                print(f"  ⚠ {t('The start options could not be remembered:')} {e}")
        print(f"  ✓ {t('{avd} is created in {path}.').format(avd=nom, path=dossier)}")
        if navigation:
            print(
                f"  {t('{navigation} is set at its first start from this menu.').format(navigation=t(NAVIGATIONS[navigation]))}"
            )
        if not self._is_yes(input(t("Start it now? (y/N): "))):
            return
        emulateur = self._mobile_emulator_tools()
        if emulateur is None:
            return
        window, cold_boot, gpu = self._mobile_emulator_ask_options(nom)
        self._mobile_emulator_launch(emulateur, nom, window, cold_boot, gpu=gpu)

    def _mobile_emulator_download_image(self):
        """Télécharge une image système par sdkmanager : API et Play Store
        demandés, ABI de ce processeur. L'identifiant du paquet, sa taille
        d'après le cache de sdkmanager et l'espace libre sous le SDK
        s'affichent d'abord, et rien ne part sans un oui. sdkmanager tourne
        au terminal : il montre la licence non encore acceptée et attend la
        réponse de l'utilisateur."""
        sdkmanager, sdk = self._mobile_emulator_sdk_tool("sdkmanager")
        if sdkmanager is None:
            return
        invite = t("Android API level ({minimum} to {maximum}): ").format(
            minimum=mobile_emulator.API_MIN, maximum=mobile_emulator.API_MAX
        )
        reponse = input(invite).strip()
        api = mobile_emulator.parse_api(reponse)
        if api is None:
            print(t("Unknown choice: {choice}").format(choice=reponse))
            return
        playstore = self._is_yes(
            input(t("With the Play Store (google_apis_playstore)? (y/N): "))
        )
        tag = (
            mobile_emulator.TAG_PLAYSTORE
            if playstore
            else mobile_emulator.TAG_GOOGLE_APIS
        )
        paquet = mobile_emulator.image_package(api, tag, mobile_emulator.host_abi())
        print(f"  {t('Package:')} {paquet}")
        if mobile_emulator.image_installed(sdk, paquet):
            print(f"  ✓ {t('This system image is already installed.')}")
            return
        cache = mobile_emulator.sdk_cache()
        taille = mobile_emulator.package_size(paquet, cache)
        if taille is None and mobile_emulator.has_image_lists(cache):
            print(
                f"  ⚠ {t('Download size: unknown, this package is missing from the lists sdkmanager keeps; it may not exist for this API, tag and ABI, sdkmanager will say so.')}"
            )
        elif taille is None:
            print(
                f"  {t('Download size: unknown, sdkmanager has not listed this package yet; a system image weighs about 1 to 2 GiB.')}"
            )
        else:
            print(
                f"  {t('Download size: about {size}; unpacked, the image takes more.').format(size=mobile_emulator.format_size(taille))}"
            )
        try:
            libre = shutil.disk_usage(sdk).free
        except OSError:
            libre = None
        print(
            f"  {t('Free space under the SDK:')} {mobile_emulator.format_size(libre)}"
        )
        print(
            f"  {t('If its licence is not accepted yet, sdkmanager shows it and asks: y downloads, anything else cancels.')}"
        )
        if not self._is_yes(input(t("Download it now? (y/N): "))):
            return
        try:
            code = todo_journal.lancer_au_terminal(
                [str(sdkmanager), paquet], check=False
            ).returncode
        except KeyboardInterrupt:
            print()
            print(f"  {t('Download interrupted.')}")
            return
        except (OSError, subprocess.SubprocessError) as e:
            print(f"  ⚠ {e}")
            return
        if code == 0 and mobile_emulator.image_installed(sdk, paquet):
            print(
                f"  ✓ {t('System image installed: {package}').format(package=paquet)}"
            )
        else:
            print(
                f"  ⚠ {t('sdkmanager ended with code {code}; the image is not installed.').format(code=code)}"
            )

    @staticmethod
    def _mobile_emulator_still_stopped(nom, refus):
        """Vrai quand ps, relu à l'instant, ne voit aucun émulateur porter
        `nom`. Sinon dit pourquoi rien ne se fait, `refus` (clé de
        traduction, `{avd}` à remplir) quand l'AVD tourne : un ps illisible
        compte comme un AVD peut-être en marche, et refuse aussi."""
        processus = mobile_emulator.emulator_processes()
        if processus is None:
            print(
                f"  ⚠ {t('ps cannot be read, so {avd} may be running: nothing is done.').format(avd=nom)}"
            )
            return False
        if nom in processus:
            print(f"  ⚠ {t(refus).format(avd=nom)}")
            return False
        return True

    def _mobile_emulator_pick_stopped(self, message):
        """Un AVD arrêté choisi par son numéro ; None après avoir affiché
        `message` quand aucun ne l'est, ou sur Entrée."""
        arretes = self._mobile_emulators_stopped()
        if not arretes:
            print(f"  {message}")
            return None
        return self._mobile_emulator_pick(arretes)

    def _mobile_emulator_delete(self):
        """Supprime un AVD arrêté, choisi par son numéro, après que son nom
        a été retapé : `avdmanager delete avd` retire son `.ini` et son
        dossier. ps est relu juste avant : un émulateur parti entre-temps
        sur cet AVD, ou un ps illisible, annule tout. Son souvenir dans le
        menu part avec lui."""
        avdmanager, _sdk = self._mobile_emulator_sdk_tool("avdmanager")
        if avdmanager is None:
            return
        statut = self._mobile_emulator_pick_stopped(
            t("No stopped AVD: stop its emulator first.")
        )
        if statut is None:
            return
        chemin = statut.avd.path
        taille = mobile_emulator.format_size(
            mobile_emulator.disk_usage(chemin) if chemin else None
        )
        avertissement = t(
            "This deletes {avd} and its folder {path} ({size}): its apps, data and snapshots are lost."
        ).format(avd=statut.name, path=chemin or "?", size=taille)
        if not self._mobile_emulator_confirm_name(statut.name, avertissement):
            return
        if not self._mobile_emulator_still_stopped(
            statut.name, "{avd} is running now: nothing is deleted."
        ):
            return
        try:
            ok, sortie = mobile_emulator.delete_avd(avdmanager, statut.name)
        except ValueError as e:
            print(f"  ⚠ {e}")
            return
        if not ok:
            print(
                f"  ⚠ {t('avdmanager did not delete {avd}:').format(avd=statut.name)}"
            )
            self._mobile_emulator_output(sortie)
            return
        print(f"  ✓ {t('{avd} is deleted.').format(avd=statut.name)}")
        try:
            memoire = mobile_adb.load_memory(RACINE)
            if statut.name in (memoire.get("emulators") or {}):
                mobile_adb.save_memory(
                    RACINE, mobile_emulator.forget_avd(memoire, statut.name)
                )
        except OSError as e:
            print(f"  ⚠ {t('The start options could not be remembered:')} {e}")

    def _mobile_emulator_wipe(self):
        """Efface les données d'un AVD arrêté, choisi par son numéro, après
        que son nom a été retapé : il démarre avec `-wipe-data`, la manière
        que documente l'émulateur, qui remet sa partition de données à
        l'état d'usine de l'image. ps est relu juste avant le lancement,
        comme pour supprimer. Il part avec le mode de rendu retenu de
        l'AVD, « auto » sans lui ou quand le mode « hardware » ne peut pas
        servir (_mobile_emulator_usable_gpu). Le mode de navigation retenu
        se pose de nouveau quand il est prêt."""
        emulateur = self._mobile_emulator_tools()
        if emulateur is None:
            return
        statut = self._mobile_emulator_pick_stopped(
            t("No stopped AVD: stop its emulator first.")
        )
        if statut is None:
            return
        avertissement = t(
            "This erases the data of {avd} (installed apps, accounts, settings): it starts again like a new device, through emulator -wipe-data."
        ).format(avd=statut.name)
        if not self._mobile_emulator_confirm_name(statut.name, avertissement):
            return
        window = self._mobile_emulator_ask_window()
        memoire = mobile_adb.load_memory(RACINE)
        mode, _pose = mobile_emulator.navigation_of(memoire, statut.name)
        if mode is not None:
            try:
                mobile_adb.save_memory(
                    RACINE,
                    mobile_emulator.remember_navigation(memoire, statut.name, mode),
                )
            except OSError as e:
                print(f"  ⚠ {t('The start options could not be remembered:')} {e}")
        if not self._mobile_emulator_still_stopped(
            statut.name, "{avd} is running now: its data is not wiped."
        ):
            return
        gpu = mobile_emulator.remembered_gpu(memoire, statut.name)
        gpu = self._mobile_emulator_usable_gpu(
            window, gpu or mobile_emulator.GPU_DEFAULT
        )
        self._mobile_emulator_launch(
            emulateur, statut.name, window, True, wipe_data=True, gpu=gpu
        )

    def _mobile_emulators_ready(self):
        """Les statuts des émulateurs prêts sous un numéro de série
        `emulator-<port>` ; None après l'avoir dit quand aucun ne l'est. Un
        téléphone n'y figure jamais."""
        prets = [
            s
            for s in self._mobile_emulator_statuses()
            if s.state == "ready" and mobile_emulator.is_emulator_serial(s.serial)
        ]
        if not prets:
            print(f"  {t('No ready emulator: start one with Start an emulator.')}")
            return None
        return prets

    def _mobile_emulator_pick_ready(self):
        """L'émulateur prêt visé : le seul d'office, sinon choisi par son
        numéro ; None quand aucun n'est prêt, ou sur Entrée."""
        prets = self._mobile_emulators_ready()
        if not prets:
            return None
        if len(prets) == 1:
            print(f"  {t('Emulator:')} {prets[0].name}  {prets[0].serial}")
            return prets[0]
        return self._mobile_emulator_pick(prets)

    def _mobile_emulator_offer_build(self):
        """Dit comment compiler un APK pour les émulateurs (ALL_ABIS=1) et
        propose la compilation de TODO, sur un oui."""
        print(
            f"  {t('To build it for the emulators: Mobile - Compile and run software, answer y to personalize, then y to Package all ABIs (ALL_ABIS=1); or run ALL_ABIS=1 ./mobile/compile_and_run.sh.')}"
        )
        if self._is_yes(
            input(t("Open Mobile - Compile and run software now? (y/N): "))
        ):
            self._mobile_compile_and_run()

    def _mobile_emulator_install_app(self):
        """Installe l'APK de débogage sur un émulateur prêt, par `adb
        install -r` seul (mobile_bench_phone.install_apk), qui garde les
        données de l'application ; rien ne désinstalle. L'APK doit porter
        les bibliothèques natives de l'ABI de l'émulateur, ce que donne une
        compilation ALL_ABIS=1 : sinon, ou sans APK, le menu le dit et
        propose la compilation. Installée, l'application s'ouvre sur un
        oui."""
        apk = mobile_emulator.debug_apk(RACINE)
        if not apk.is_file():
            print(f"  ⚠ {t('No debug APK: {path} is missing.').format(path=apk)}")
            self._mobile_emulator_offer_build()
            return
        abis = mobile_emulator.apk_abis(apk)
        if abis is None:
            print(f"  ⚠ {t('{path} cannot be read as an APK.').format(path=apk)}")
            return
        statut = self._mobile_emulator_pick_ready()
        if statut is None:
            return
        if not mobile_emulator.is_emulator_serial(statut.serial):
            print(
                f"  ⚠ {t('{serial} is not the serial of an emulator: nothing is installed.').format(serial=statut.serial)}"
            )
            return
        info = apk.stat()
        date = datetime.datetime.fromtimestamp(info.st_mtime)
        print(
            f"  APK : {apk} ({mobile_emulator.format_size(info.st_size)}, {date:%Y-%m-%d %H:%M})"
        )
        print(f"  {t('Native libraries:')} {', '.join(sorted(abis)) or '–'}")
        abi = (statut.avd and statut.avd.abi) or mobile_emulator.host_abi()
        if not mobile_emulator.apk_fits(abis, abi):
            print(
                f"  ⚠ {t('This APK has no native libraries for {abi}, the ABI of {avd}: the app would crash at start.').format(abi=abi, avd=statut.name)}"
            )
            self._mobile_emulator_offer_build()
            return
        print(
            f"  {t('Installing on {avd} ({serial}) with adb install -r, which keeps the app data…').format(avd=statut.name, serial=statut.serial)}"
        )
        issue, sortie = mobile_bench_phone.install_apk(
            statut.serial, apk, adb=mobile_adb.adb_path()
        )
        if issue == "incompatible_signature":
            print(
                f"  ⚠ {t('The app on {avd} is signed with another key: installing would need an uninstall, which erases its data; TODO never uninstalls.').format(avd=statut.name)}"
            )
            return
        if issue != "ok":
            print(f"  ⚠ {t('adb install failed:')}")
            self._mobile_emulator_output(sortie)
            return
        print(f"  ✓ {t('The app is installed on {avd}.').format(avd=statut.name)}")
        if self._is_yes(input(t("Launch it now? (y/N): "))):
            self._mobile_emulator_open_app(statut)

    @staticmethod
    def _mobile_emulator_open_app(statut):
        """Ouvre l'application (son paquet, mobile_adb.app_package) sur
        l'émulateur de `statut` par son activité principale ; quand elle
        n'y est pas installée, le dit sans rien lancer."""
        adb = mobile_adb.adb_path()
        paquet = mobile_adb.app_package(RACINE)
        if not mobile_emulator.package_installed(statut.serial, paquet, adb=adb):
            print(
                f"  {t('{package} is not installed on {avd}: install it with Install the app on an emulator.').format(package=paquet, avd=statut.name)}"
            )
            return
        try:
            ok, message = mobile_emulator.launch_app(statut.serial, paquet, adb=adb)
        except ValueError as e:
            print(f"  ⚠ {e}")
            return
        if ok:
            print(
                f"  ✓ {t('{package} is open on {avd}.').format(package=paquet, avd=statut.name)}"
            )
        else:
            print(
                f"  ⚠ {t('{package} did not open on {avd}:').format(package=paquet, avd=statut.name)} {message}".rstrip()
            )

    def _mobile_emulator_launch_app(self):
        """Ouvre l'application sur un émulateur prêt."""
        statut = self._mobile_emulator_pick_ready()
        if statut is not None:
            self._mobile_emulator_open_app(statut)

    def _mobile_emulator_screenshot(self):
        """Capture l'écran d'un émulateur prêt dans
        `private/mobile/screenshots/<avd>-<horodatage>.png` (dossier 0700,
        fichier 0600), et affiche le chemin."""
        statut = self._mobile_emulator_pick_ready()
        if statut is None:
            return
        try:
            chemin = mobile_emulator.screenshot_path(
                RACINE, statut.name, datetime.datetime.now()
            )
            ok, message = mobile_emulator.screenshot(
                statut.serial, chemin, adb=mobile_adb.adb_path()
            )
        except (OSError, ValueError) as e:
            ok, message = False, str(e)
        if ok:
            print(
                f"  ✓ {t('Screenshot of {avd}: {path}').format(avd=statut.name, path=chemin)}"
            )
        else:
            print(f"  ⚠ {t('The screenshot failed:')} {message}".rstrip())

    def _mobile_emulator_webview(self):
        """La WebView d'un émulateur prêt : sa version, comparée au minimum
        de l'application (mobile_bench.WEBVIEW_MIN_MAJOR). Avec le Play
        Store, propose d'ouvrir la page de la WebView sur l'émulateur, où
        sa mise à jour se fait ; sans lui, dit que l'image ne peut pas la
        mettre à jour et propose une image google_apis_playstore."""
        statut = self._mobile_emulator_pick_ready()
        if statut is None:
            return
        adb = mobile_adb.adb_path()
        version = statut.webview or mobile_adb.webview_version(statut.serial, adb=adb)
        majeur = mobile_bench_phone.webview_major(version)
        minimum = mobile_bench.WEBVIEW_MIN_MAJOR
        print(f"  WebView : {version or '?'}")
        if majeur is None:
            print(f"  ⚠ {t('WebView version unknown.')}")
        elif majeur < minimum:
            print(
                f"  ⚠ {t('WebView {major} is older than {minimum}, the minimum of the app: update it.').format(major=majeur, minimum=minimum)}"
            )
        else:
            print(
                f"  ✓ {t('WebView {major} reaches {minimum}, the minimum of the app.').format(major=majeur, minimum=minimum)}"
            )
        if not mobile_emulator.has_play_store(statut.serial, statut.avd, adb=adb):
            print(
                f"  {t('This image has no Play Store: its WebView cannot be updated. Create an emulator on a google_apis_playstore image: Download a system image, answer y to the Play Store, then Create an emulator.')}"
            )
            return
        print(
            f"  {t('The Play Store updates the WebView; it asks once for a Google account sign-in on this emulator.')}"
        )
        invite = t("Open the WebView page of the Play Store on {avd}? (Y/n): ")
        if self._is_no(input(invite.format(avd=statut.name))):
            return
        try:
            ok, message = mobile_emulator.open_webview_store(statut.serial, adb=adb)
        except ValueError as e:
            print(f"  ⚠ {e}")
            return
        if ok:
            print(
                f"  ✓ {t('The WebView page is open on {avd}: sign in if asked, then tap Update.').format(avd=statut.name)}"
            )
        else:
            print(f"  ⚠ {t('The Play Store page did not open:')} {message}".rstrip())

    def _mobile_emulator_snapshot_show(self, statut, adb):
        """Affiche les instantanés de l'émulateur de `statut`, numérotés,
        et celui que sa session a chargé ; rend la liste des
        mobile_emulator.AvdSnapshot, None après l'avoir dit quand la
        console ne répond pas."""
        ok, instantanes, message = mobile_emulator.snapshot_list(statut.serial, adb=adb)
        if not ok:
            print(f"  ⚠ {t('The snapshots could not be read:')} {message}".rstrip())
            return None
        print(f"  {t('Snapshots of {avd}:').format(avd=statut.name)}")
        if not instantanes:
            print(f"    {t('No snapshot.')}")
        hors_todo = t("(name outside TODO)")
        for i, instantane in enumerate(instantanes, 1):
            ligne = f"[{i}] {instantane.name}  {instantane.detail}".rstrip()
            if not mobile_emulator.is_snapshot_name(instantane.name):
                ligne += f"  {hors_todo}"
            print(f"    {ligne}")
        charge = mobile_emulator.snapshot_loaded(statut.serial, adb=adb)
        if charge:
            print(f"  {t('Loaded in this session:')} {charge}")
        return instantanes

    def _mobile_emulator_snapshot_pick(self, instantanes):
        """L'instantané choisi parmi `instantanes` par son numéro ; None
        sur Entrée, une réponse hors liste, ou après l'avoir dit quand il
        n'y en a aucun. Un nom hors mobile_emulator.is_snapshot_name (fait
        par un autre outil) rend None aussitôt, avant toute confirmation :
        la console ne le recevrait pas."""
        if not instantanes:
            print(f"  {t('No snapshot.')}")
            return None
        reponse = input(t("Snapshot number, Enter to cancel: ")).strip()
        instantane = self._mobile_number(instantanes, reponse)
        if instantane is not None and not mobile_emulator.is_snapshot_name(
            instantane.name
        ):
            print(
                f"  ⚠ {t('{name} is not a snapshot name TODO accepts: TODO does not send it to the console. Load or delete it from Extended controls › Snapshots of the emulator window.').format(name=instantane.name)}"
            )
            return None
        return instantane

    @staticmethod
    def _mobile_emulator_result(ok, message):
        """« ✓ Fait. », ou l'avertissement suivi de la réponse de
        l'émulateur."""
        if ok:
            print(f"  ✓ {t('Done.')}")
        else:
            print(f"  ⚠ {t('The emulator refused:')}")
            MobileMenuMixin._mobile_emulator_output(message)

    def _mobile_emulator_snapshot_save(self, statut, instantanes, adb):
        """Enregistre l'état de l'émulateur dans un instantané : nom
        `snap_<horodatage>` sur Entrée, refusé hors
        mobile_emulator.is_snapshot_name. Un nom déjà pris remplace
        l'ancien instantané, ce qui le détruit : son nom est alors
        retapé."""
        proposition = f"snap_{datetime.datetime.now():%Y%m%d_%H%M%S}"
        invite = t("Snapshot name (Enter: {name}): ").format(name=proposition)
        nom = input(invite).strip() or proposition
        if not mobile_emulator.is_snapshot_name(nom):
            print(
                f"  ⚠ {t('Invalid snapshot name: letters, digits, _ and - only, not starting with -.')}"
            )
            return
        if nom in {i.name for i in instantanes}:
            avertissement = t(
                "The snapshot {name} of {avd} exists: saving replaces it."
            ).format(name=nom, avd=statut.name)
            if not self._mobile_emulator_confirm_name(nom, avertissement):
                return
        print(f"  {t('Saving {name} on {avd}…').format(name=nom, avd=statut.name)}")
        self._mobile_emulator_result(
            *mobile_emulator.snapshot_save(statut.serial, nom, adb=adb)
        )

    def _mobile_emulator_snapshot_load(self, statut, instantanes, adb):
        """Charge un instantané choisi par son numéro, après un oui : l'état
        en cours de l'émulateur, s'il n'est pas enregistré, est perdu."""
        instantane = self._mobile_emulator_snapshot_pick(instantanes)
        if instantane is None:
            return
        invite = t(
            "Load {name}? The current state of {avd} is replaced, what is not saved is lost. (y/N): "
        ).format(name=instantane.name, avd=statut.name)
        if not self._is_yes(input(invite)):
            return
        print(
            f"  {t('Loading {name} on {avd}…').format(name=instantane.name, avd=statut.name)}"
        )
        self._mobile_emulator_result(
            *mobile_emulator.snapshot_load(statut.serial, instantane.name, adb=adb)
        )

    def _mobile_emulator_snapshot_delete(self, statut, instantanes, adb):
        """Supprime un instantané choisi par son numéro, après que son nom
        a été retapé."""
        instantane = self._mobile_emulator_snapshot_pick(instantanes)
        if instantane is None:
            return
        avertissement = t(
            "This deletes the snapshot {name} of {avd}: it cannot be loaded again."
        ).format(name=instantane.name, avd=statut.name)
        if not self._mobile_emulator_confirm_name(instantane.name, avertissement):
            return
        self._mobile_emulator_result(
            *mobile_emulator.snapshot_delete(statut.serial, instantane.name, adb=adb)
        )

    def _mobile_emulator_snapshots(self):
        """Les instantanés d'un émulateur prêt, par sa console : la liste,
        reprise à chaque tour, puis enregistrer, charger ou supprimer,
        jusqu'à 0 ou Entrée. Un nom invalide ne part jamais vers la
        console."""
        statut = self._mobile_emulator_pick_ready()
        if statut is None:
            return
        adb = mobile_adb.adb_path()
        actions = [
            ("Save a snapshot", self._mobile_emulator_snapshot_save),
            ("Load a snapshot", self._mobile_emulator_snapshot_load),
            ("Delete a snapshot", self._mobile_emulator_snapshot_delete),
        ]
        while True:
            instantanes = self._mobile_emulator_snapshot_show(statut, adb)
            if instantanes is None:
                return
            action = self._mobile_emulator_ask_action(actions)
            if action is None:
                return
            try:
                action(statut, instantanes, adb)
            except ValueError as e:
                print(f"  ⚠ {e}")

    def _mobile_emulator_ask_action(self, actions):
        """L'action choisie parmi `actions` (paires clé de traduction,
        fonction) par son numéro, la liste affichée d'abord ; None sur 0 ou
        Entrée. Une réponse hors liste fait reposer la question."""
        for i, (cle, _action) in enumerate(actions, 1):
            print(f"  [{i}] {t(cle)}")
        print(f"  {retour(t('Back'))}")
        while True:
            reponse = input(t("Choice (blank = back): ")).strip()
            if reponse in ("", "0"):
                return None
            choisi = self._mobile_number(actions, reponse)
            if choisi is not None:
                return choisi[1]
            print(t("Unknown choice: {choice}").format(choice=reponse))

    @staticmethod
    def _mobile_emulator_show_state(serial, adb):
        """Affiche ce que simule l'émulateur `serial`
        (mobile_emulator.simulation_state) : mode avion, Wi-Fi et données,
        débits et latence, batterie et chargeur ; « ? » pour ce qui ne se
        lit pas."""
        etat = mobile_emulator.simulation_state(serial, adb=adb)

        def actif(valeur):
            return "?" if valeur is None else t("on" if valeur else "off")

        def debit(bps):
            return t("no limit") if bps == 0 else mobile_emulator.format_rate(bps)

        if etat.latency_min is None or etat.latency_max is None:
            latence = "?"
        elif etat.latency_min == etat.latency_max:
            latence = f"{etat.latency_min} ms"
        else:
            latence = f"{etat.latency_min}–{etat.latency_max} ms"
        niveau = "?" if etat.capacity is None else f"{etat.capacity} %"
        statut = etat.battery_status
        statut = t(ETATS_BATTERIE[statut]) if statut in ETATS_BATTERIE else statut
        if etat.ac is None:
            chargeur = "?"
        else:
            chargeur = t("plugged in") if etat.ac else t("unplugged")
        reseau = t("Wi-Fi: {wifi}, mobile data: {data}").format(
            wifi=actif(etat.wifi), data=actif(etat.data)
        )
        if etat.airplane:
            # Le mode avion coupe les radios sans remettre à 0 le réglage
            # mobile_data que la ligne lit : « activé » y resterait seul.
            reseau += f" {t('(cut by airplane mode)')}"
        lignes = [
            t("Airplane mode: {value}").format(value=actif(etat.airplane)),
            reseau,
            t("Network: download {down}, upload {up}, latency {latency}").format(
                down=debit(etat.down_bps), up=debit(etat.up_bps), latency=latence
            ),
            t("Battery: {level}, {status}, charger {charger}").format(
                level=niveau, status=statut or "?", charger=chargeur
            ),
        ]
        for ligne in lignes:
            print(f"    {ligne}")

    def _mobile_emulator_ask_profile(self):
        """Le profil de réseau choisi par son numéro parmi
        mobile_emulator.NETWORK_PROFILES ; None sur Entrée ou une réponse
        hors liste."""
        profils = list(mobile_emulator.NETWORK_PROFILES)
        for i, profil in enumerate(profils, 1):
            libelle = t("full (no limit, no latency)") if profil == "full" else profil
            print(f"    [{i}] {libelle}")
        reponse = input(t("Network profile number, Enter to cancel: ")).strip()
        return self._mobile_number(profils, reponse)

    def _mobile_emulator_simulate(self):
        """Ce que simule un émulateur prêt : son état d'abord, puis réseau
        (Wi-Fi et données), mode avion, profil de débit et de latence,
        niveau de batterie, chargeur, ou retour à l'état normal, chacun
        suivi de l'état après, jusqu'à 0 ou Entrée. Débit, latence et
        batterie tiennent jusqu'à l'arrêt de l'émulateur ; réseau et mode
        avion sont des réglages d'Android, qui restent."""
        statut = self._mobile_emulator_pick_ready()
        if statut is None:
            return
        adb = mobile_adb.adb_path()
        serial = statut.serial

        def profil():
            choisi = self._mobile_emulator_ask_profile()
            if choisi is None:
                return None
            return mobile_emulator.set_network_profile(serial, choisi, adb=adb)

        def batterie():
            niveau = self._mobile_ask_int(
                t("Battery level in % (Enter: {value}): "),
                mobile_emulator.LOW_BATTERY,
                0,
                100,
            )
            if niveau is None:
                return None
            return mobile_emulator.set_battery(serial, niveau, adb=adb)

        actions = [
            (
                "Network on (Wi-Fi and mobile data)",
                lambda: mobile_emulator.set_network(serial, True, adb=adb),
            ),
            (
                "Network off (Wi-Fi and mobile data)",
                lambda: mobile_emulator.set_network(serial, False, adb=adb),
            ),
            (
                "Airplane mode on",
                lambda: mobile_emulator.set_airplane(serial, True, adb=adb),
            ),
            (
                "Airplane mode off",
                lambda: mobile_emulator.set_airplane(serial, False, adb=adb),
            ),
            ("Network speed and latency (gsm, edge, umts, lte, full)", profil),
            ("Battery level", batterie),
            (
                "Charger plugged in",
                lambda: mobile_emulator.set_charger(serial, True, adb=adb),
            ),
            (
                "Charger unplugged",
                lambda: mobile_emulator.set_charger(serial, False, adb=adb),
            ),
            (
                "Reset to normal (network on, no limit, charger, full battery)",
                lambda: mobile_emulator.reset_simulation(serial, adb=adb),
            ),
        ]
        print(f"  {t('State of {avd}:').format(avd=statut.name)}")
        self._mobile_emulator_show_state(serial, adb)
        while True:
            action = self._mobile_emulator_ask_action(actions)
            if action is None:
                return
            try:
                resultat = action()
            except ValueError as e:
                print(f"  ⚠ {e}")
                continue
            if resultat is None:
                continue
            self._mobile_emulator_result(*resultat)
            # Android applique les réglages réseau de façon asynchrone : la
            # lecture qui suit aussitôt rendrait souvent l'état d'avant.
            time.sleep(1)
            print(f"  {t('State after:')}")
            self._mobile_emulator_show_state(serial, adb)

    def _mobile_adb(self):
        """Le chemin d'adb, ou None après avoir dit comment l'installer."""
        adb = mobile_adb.adb_path()
        if not adb:
            print(f"  ⚠ {t(mobile_emulator.ADB_MISSING)}")
        return adb

    @staticmethod
    def _mobile_transport(appareil):
        """Le libellé du transport : USB, Wi-Fi ou Émulateur."""
        if appareil.transport == "emulator":
            return t("Emulator")
        return TRANSPORTS.get(appareil.transport, appareil.transport)

    def _mobile_label(self, appareil):
        """« série [USB] modèle », la ligne d'un choix d'appareil."""
        transport = self._mobile_transport(appareil)
        modele = appareil.model.replace("_", " ")
        return f"{appareil.serial} [{transport}] {modele}".rstrip()

    @staticmethod
    def _mobile_advice(appareils):
        """Une ligne par appareil inutilisable : son état et le geste qui le
        rend prêt."""
        for a in appareils:
            conseil = CONSEILS_ETAT.get(a.state)
            if conseil:
                print(f"  ⚠ {a.serial} ({a.state}) : {t(conseil)}")

    def _mobile_choose(self, appareils, defaut=None):
        """L'appareil choisi parmi `appareils` : le seul d'office, sinon par
        son numéro. None sur Entrée, 0 ou une réponse hors liste.

        Avec `defaut`, un des `appareils`, l'invite donne son numéro et
        Entrée le rend ; 0 seul annule, et une réponse hors liste fait
        reposer la question."""
        if len(appareils) == 1:
            print(f"  {t('Device:')} {self._mobile_label(appareils[0])}")
            return appareils[0]
        for i, a in enumerate(appareils, 1):
            print(f"  [{i}] {self._mobile_label(a)}")
        if defaut is None:
            reponse = input(t("Device number, Enter to cancel: ")).strip()
            return self._mobile_number(appareils, reponse)
        numero = str(appareils.index(defaut) + 1)
        invite = t("Device number, Enter for {number}, 0 to cancel: ")
        while True:
            reponse = input(invite.format(number=numero)).strip() or numero
            if reponse == "0":
                return None
            appareil = self._mobile_number(appareils, reponse)
            if appareil is not None:
                return appareil
            print(t("Unknown choice: {choice}").format(choice=reponse))

    @staticmethod
    def _mobile_number(appareils, reponse):
        """L'appareil dont `reponse` donne le numéro, compté depuis 1 ;
        None pour une réponse qui n'en désigne aucun."""
        if reponse.isascii() and reponse.isdigit():
            numero = int(reponse)
            if 1 <= numero <= len(appareils):
                return appareils[numero - 1]
        return None

    def _ask_mobile_build_target(self, serial_required=False):
        """L'appareil où la compilation installe l'APK : rend (série ou
        None, poursuivre).

        La série devient CAP_TARGET : compile_and_run.sh installe alors par
        `adb -s`, et compile_and_run_livereload.sh la passe à `npx cap run
        android --target`. Sans elle, Capacitor ouvre son propre menu, qui
        liste aussi les émulateurs.

        Un seul appareil prêt est pris d'office. Plusieurs — le même
        téléphone par USB et par Wi-Fi en fait deux — se choisissent par
        numéro : Entrée prend le premier en USB, 0 annule. Chaque entrée
        pas prête est nommée avec son geste à côté de la cible : le
        déployeur de `cap run`, que le livereload emploie, perd tous les
        téléphones dès qu'une entrée de `adb devices` ne répond pas. Sans
        adb, la compilation part sans série et Capacitor choisit. Sans appareil
        prêt, chaque appareil vu est affiché avec le geste qui le rend prêt,
        et la compilation part sans série sur un oui. Le non relit
        adb : un appareil prêt entre-temps devient la cible, et s'il n'y en
        a toujours aucun, _mobile_no_target_choice offre de quitter, de
        relire adb encore, autant de fois qu'il le faut, ou de partir sans
        série vers les émulateurs.

        serial_required sert la compilation qui installe toujours par
        gradle puis `adb install`, sans le menu de Capacitor : sans adb ou
        sans appareil prêt, elle ne part pas (None, False), au lieu d'une
        compilation entière suivie d'un échec d'adb."""
        adb = mobile_adb.adb_path()
        if not adb:
            if serial_required:
                print(
                    f"  {t('adb is not installed: this APK is installed by adb, nothing is built.')}"
                )
                return None, False
            print(
                f"  {t('adb is not installed: Capacitor will choose the target itself.')}"
            )
            return None, True
        question = t(
            "Continue without a target? Capacitor will list its emulators (y/N): "
        )
        while True:
            trouve = self._mobile_scan_target(adb)
            if trouve is not None:
                return trouve
            if serial_required:
                print(
                    f"  {t('This APK is installed by adb on a ready device: nothing is built.')}"
                )
                return None, False
            if question is not None:
                if self._is_yes(input(question)):
                    return None, True
                question = None
                print(t("Checking the devices again…"))
                continue
            choix = self._mobile_no_target_choice()
            if choix == "q":
                print(t("Build cancelled."))
                return None, False
            if choix == "e":
                return None, True

    def _mobile_scan_target(self, adb):
        """Un balayage d'adb : (série, poursuivre) quand un appareil prêt
        tranche, None quand aucun n'est prêt.

        Un seul appareil prêt est pris d'office ; plusieurs passent par
        _mobile_choose, dont l'annulation rend (None, False). Sans appareil
        prêt, chaque appareil vu est affiché avec le geste qui le rend
        prêt, ou, sans aucun appareil, ce qu'il faut vérifier."""
        appareils = mobile_adb.devices(adb)
        prets = [a for a in appareils if a.pret]
        if prets:
            self._mobile_advice([a for a in appareils if not a.pret])
        if len(prets) == 1:
            print(f"📱 {t('Target:')} {self._mobile_label(prets[0])}")
            return prets[0].serial, True
        if prets:
            print(f"📱 {t('Several devices are ready, install on:')}")
            usb = [a for a in prets if a.transport == "usb"]
            appareil = self._mobile_choose(prets, defaut=(usb or prets)[0])
            if appareil is None:
                print(t("Build cancelled."))
                return None, False
            return appareil.serial, True
        if appareils:
            print(f"  {t('No device ready to install the APK.')}")
            for a in appareils:
                print(f"  {self._mobile_label(a)} ({a.state})")
            self._mobile_advice(appareils)
        else:
            print(
                f"  {t('No device found. Check the cable carries data (some only charge), that USB debugging is enabled in the Developer options, and that the phone is unlocked.')}"
            )
        return None

    @staticmethod
    def _mobile_no_target_choice():
        """« q » quitter, « r » relire adb, « e » partir sans cible vers les
        émulateurs de Capacitor ; Entrée vaut « r », et une autre réponse
        fait reposer la question."""
        invite = t(
            "Still no ready device: quit (q), scan again (r, Enter)"
            " or use the emulators (e)? "
        )
        while True:
            reponse = input(invite).strip().lower() or "r"
            if reponse in ("q", "r", "e"):
                return reponse
            print(t("Unknown choice: {choice}").format(choice=reponse))

    def _mobile_devices(self):
        adb = self._mobile_adb()
        if not adb:
            return
        appareils = mobile_adb.devices(adb)
        if not appareils:
            print(
                f"  {t('No device found. Check the cable carries data (some only charge), that USB debugging is enabled in the Developer options, and that the phone is unlocked.')}"
            )
            return
        entete = (
            f"  {t('Serial'):<34} {t('Transport'):<10} "
            f"{t('State'):<16} {t('Model')}"
        )
        print(entete)
        for a in appareils:
            transport = self._mobile_transport(a)
            print(
                f"  {a.serial:<34} {transport:<10} {a.state:<16} "
                f"{a.model.replace('_', ' ')}"
            )
        self._mobile_advice(appareils)

    def _mobile_wifi_auto(self):
        """Par le câble : lit l'IP Wi-Fi du téléphone, passe adbd en TCP
        sur 5555, s'y connecte et vérifie que l'appareil répond par Wi-Fi.
        """
        adb = self._mobile_adb()
        if not adb:
            return
        appareils = mobile_adb.devices(adb)
        usb = [a for a in appareils if a.transport == "usb" and a.pret]
        if not usb:
            print(f"  {t('No phone ready over USB.')}")
            self._mobile_advice(appareils)
            if self._is_yes(
                input(t("Pair without a cable instead (Android 11+)? (y/N): "))
            ):
                self._mobile_pair()
            return
        appareil = self._mobile_choose(usb)
        if appareil is None:
            return
        ip = mobile_adb.wifi_ip(appareil.serial, adb=adb)
        if not ip:
            print(
                f"  ⚠ {t('The phone has no Wi-Fi address: connect it to the same Wi-Fi network as this computer.')}"
            )
            return
        print(f"  {t('Wi-Fi address:')} {ip}")
        ok, message = mobile_adb.enable_tcpip(appareil.serial, adb=adb)
        if not ok:
            print(f"  ⚠ {t('adb tcpip failed:')} {message}")
            return
        mobile_adb.wait_ready(appareil.serial, adb=adb)
        hote_port = f"{ip}:{mobile_adb.PORT_TCPIP}"
        ok, message = mobile_adb.connect_retry(hote_port, adb=adb)
        if not ok:
            print(f"  ⚠ {t('adb connect failed:')} {message}")
            print(
                f"  {t('The computer and the phone must be on the same network; a guest network often isolates its clients.')}"
            )
            return
        self._mobile_confirm_wifi(adb, hote_port)
        self._mobile_remember(hote_port, appareil)
        print(
            f"  {t('TCP mode is lost when the phone restarts: run this entry again then.')}"
        )

    def _mobile_confirm_wifi(self, adb, hote_port):
        """Dit si `hote_port` est prêt par Wi-Fi ; rend son Appareil s'il
        l'est, None sinon."""
        for a in mobile_adb.devices(adb):
            if a.serial == hote_port and a.pret:
                message = t(
                    "{device} is connected over Wi-Fi: the USB cable can be unplugged, the port is free for the Stream Deck."
                )
                print(f"  ✓ {message.format(device=hote_port)}")
                return a
        message = t(
            "{device} does not answer over Wi-Fi yet: list the devices again in a few seconds."
        )
        print(f"  ⚠ {message.format(device=hote_port)}")
        return None

    def _mobile_remember(self, hote_port, appareil):
        """Retient `hote_port` dans `private/mobile/adb.json` après une
        connexion réussie, avec le modèle et le série USB d'`appareil`
        (mobile_adb.remember). Un fichier qu'on ne peut écrire se dit
        sans interrompre : la connexion, elle, a réussi."""
        try:
            memoire = mobile_adb.load_memory(RACINE)
            mobile_adb.save_memory(
                RACINE, mobile_adb.remember(memoire, hote_port, appareil)
            )
        except OSError as e:
            print(f"  ⚠ {t('The Wi-Fi address could not be remembered:')} {e}")

    def _mobile_pairing_address(self, adb):
        """L'IP:port d'appairage : celui que le téléphone annonce par mDNS
        (le seul d'office, sinon par son numéro), à défaut celui que
        l'utilisateur tape. None pour annuler ou sur une adresse mal
        formée."""
        reponse = input(
            t("Press Enter once the pairing code is on screen, 0 to cancel: ")
        ).strip()
        if reponse == "0":
            return None
        annonces = mobile_adb.find_pairing_services(adb=adb)
        if len(annonces) == 1:
            print(f"  ✓ {t('Pairing address found:')} {annonces[0]}")
            return annonces[0]
        if annonces:
            for i, hote_port in enumerate(annonces, 1):
                print(f"  [{i}] {hote_port}")
            reponse = input(t("Address number, Enter to cancel: ")).strip()
            if reponse.isascii() and reponse.isdigit():
                numero = int(reponse)
                if 1 <= numero <= len(annonces):
                    return annonces[numero - 1]
            return None
        print(
            f"  {t('No pairing address announced over mDNS: the pairing screen is closed, or the network blocks multicast.')}"
        )
        print(
            f"  {t('The phone IP is also in ERPLibre Home > Options > Device info; the port is under the pairing code.')}"
        )
        hote_port = input(
            t("Pairing IP:port shown by the phone, Enter to cancel: ")
        ).strip()
        if not hote_port:
            return None
        if not mobile_adb.valid_host_port(hote_port):
            print(f"  ⚠ {t('Expected an address such as IP:port.')}")
            return None
        return hote_port

    def _mobile_pair(self):
        """Appairage du Débogage sans fil d'Android 11+ : `adb pair` avec
        l'IP:port annoncé par mDNS ou tapé et le code que montre le
        téléphone, puis connexion au port qu'il annonce par mDNS, ou à
        celui que l'utilisateur tape."""
        adb = self._mobile_adb()
        if not adb:
            return
        print(
            f"  {t('On the phone: Developer options > Wireless debugging > Pair device with pairing code.')}"
        )
        hote_port = self._mobile_pairing_address(adb)
        if not hote_port:
            return
        code = input(t("Pairing code, Enter to cancel: ")).strip()
        if not code:
            return
        ok, message = mobile_adb.pair(hote_port, code, adb=adb)
        print(f"  {message}")
        if not ok:
            return
        hote = hote_port.rsplit(":", 1)[0]
        cible = mobile_adb.find_connect_port(hote, adb=adb)
        if not cible:
            cible = input(
                t(
                    "Connection IP:port shown under Wireless debugging, Enter to skip: "
                )
            ).strip()
            if not cible:
                return
            if not mobile_adb.valid_host_port(cible):
                print(f"  ⚠ {t('Expected an address such as IP:port.')}")
                return
        ok, message = mobile_adb.connect(cible, adb=adb)
        if not ok:
            print(f"  ⚠ {t('adb connect failed:')} {message}")
            return
        appareil = self._mobile_confirm_wifi(adb, cible)
        self._mobile_remember(cible, appareil)

    def _mobile_disconnect(self):
        adb = self._mobile_adb()
        if not adb:
            return
        wifi = [a for a in mobile_adb.devices(adb) if a.transport == "wifi"]
        if not wifi:
            print(f"  {t('No device is connected over Wi-Fi.')}")
            return
        for a in wifi:
            print(f"  {self._mobile_label(a)}")
        ok, message = mobile_adb.disconnect(adb=adb)
        prefixe = "✓" if ok else "⚠"
        print(f"  {prefixe} {message}")

    def _mobile_logs(self):
        """Le journal du téléphone en direct ; Ctrl+C revient au menu."""
        adb = self._mobile_adb()
        if not adb:
            return
        appareils = mobile_adb.devices(adb)
        prets = [a for a in appareils if a.pret]
        if not prets:
            print(f"  {t('No device ready.')}")
            self._mobile_advice(appareils)
            return
        appareil = self._mobile_choose(prets)
        if appareil is None:
            return
        argv = self._mobile_logcat_argv(adb, appareil.serial)
        if argv is None:
            return
        if self._is_yes(input(t("Clear the phone log buffer first? (y/N): "))):
            mobile_adb.logcat_clear(appareil.serial, adb=adb)
        chemin = None
        if self._is_yes(input(t("Save a copy in private/mobile/? (y/N): "))):
            chemin = mobile_adb.log_path(RACINE, datetime.datetime.now())
        print(f"  {t('Will execute:')} {shlex.join(argv)}")
        print(f"  {t('Ctrl+C stops the stream and returns to the menu.')}")
        self._mobile_stream(argv, chemin)

    def _mobile_logcat_argv(self, adb, serial):
        """L'argv de logcat pour le filtre choisi, ou None sur un abandon.
        Le filtre de l'application sans processus en cours propose celui
        du Stream Deck à sa place."""
        print(f"  [1] {t('Stream Deck (default)')}")
        print(f"  [2] {t('ERPLibre Home app')}")
        print(f"  [3] {t('Everything')}")
        reponse = input(t("Filter [1]: ")).strip() or "1"
        if reponse not in ("1", "2", "3"):
            print(t("Command not found !"))
            return None
        preset = mobile_adb.PRESETS[int(reponse) - 1]
        pid = None
        if preset == "app":
            pid = mobile_adb.app_pid(
                serial, adb=adb, paquet=mobile_adb.app_package(RACINE)
            )
            if pid is None:
                print(f"  {t('ERPLibre Home is not running on the phone.')}")
                if not self._is_yes_default_yes(
                    input(t("Use the Stream Deck filter instead? (Y/n): "))
                ):
                    return None
                preset = "streamdeck"
        return mobile_adb.logcat_argv(adb, serial, preset, pid=pid)

    @staticmethod
    def _mobile_stream(argv, chemin):
        """Affiche le flux de `argv` et, si `chemin`, l'y copie ligne à
        ligne : la copie tient ce qui a été lu même si le flux s'arrête."""
        copie = mobile_adb.open_log(chemin) if chemin else None

        def ecrire(ligne):
            print(ligne, end="", flush=True)
            if copie:
                copie.write(ligne)
                copie.flush()

        try:
            mobile_adb.stream(argv, ecrire)
        except OSError as e:
            print(f"  ⚠ {e}")
        finally:
            if copie:
                copie.close()
        print()
        if chemin:
            print(f"  ✓ {t('Log saved:')} {chemin}")

    def _mobile_compile_and_run(self):
        """La compilation de TODO › Run › Mobile, quand le dépôt de
        l'application est cloné ; sinon le dit et revient au menu."""
        if not mobile_uia.app_dir(RACINE).is_dir():
            message = t("The mobile app is not cloned: {path} is missing.")
            print(f"  ⚠ {message.format(path=mobile_uia.APP_MOBILE)}")
            return
        self.callback_make_mobile_home({})

    def _mobile_call_probe_build(self):
        """L'APK du banc avec la sonde d'appel : `compile_and_run.sh --bench
        --call-probe`, sans dépôt ni racine du workspace dans l'APK, whisper
        compris.

        Seuls les dépôts de l'application qui portent la sonde sont proposés
        (mobile_call_probe.candidates) : un dépôt sans elle donnerait un APK
        du banc ordinaire, sans erreur. L'appareil se choisit ensuite comme
        pour la compilation ordinaire (_ask_mobile_build_target), mais une
        série est exigée : --call-probe installe toujours par `adb install`,
        sans le menu des cibles de Capacitor.

        Vient le choix de l'action : [1], défaut d'Entrée, compile et
        installe ; [2] vérifie sur l'appareil qu'un lancement du banc est
        ignoré (_mobile_call_probe_check), sans rien compiler. Rend le code
        de la compilation, le Verdict de l'épreuve, ou None quand rien ne
        part.

        The first question picks the bench (_mobile_call_bench_kind): [1],
        Enter, the call probe as above; [2] the real app with voice calls
        on (_mobile_call_voice_build)."""
        if not mobile_uia.app_dir(RACINE).is_dir():
            message = t("The mobile app is not cloned: {path} is missing.")
            print(f"  ⚠ {message.format(path=mobile_uia.APP_MOBILE)}")
            return None
        banc = self._mobile_call_bench_kind()
        if banc is None:
            print(t("Cancelled."))
            return None
        racine = os.path.realpath(RACINE)
        porcelain = mobile_call_probe.worktree_porcelain(
            mobile_uia.app_dir(RACINE)
        )
        if banc == "2":
            return self._mobile_call_voice_build(racine, porcelain)
        depots = mobile_call_probe.candidates(
            porcelain,
            racine,
            lambda chemin: os.path.isdir(os.path.join(racine, chemin)),
        )
        if not depots:
            print(
                f"  {t('No checkout of the mobile app carries the call probe: it lives on dev/mobile_call_probe until it is merged.')}"
            )
            return None
        depot = self._mobile_call_probe_choose(depots)
        if depot is None:
            print(t("Build cancelled."))
            return None
        cible, poursuivre = self._ask_mobile_build_target(serial_required=True)
        if not poursuivre:
            return None
        action = self._mobile_call_probe_action()
        if action is None:
            print(t("Cancelled."))
            return None
        if action == "2":
            return self._mobile_call_probe_check(cible)
        print(
            t(
                "Building the bench APK with the call probe: cleartext HTTP,"
                " trust in the user CAs and the probe, off until switched on."
            )
        )
        code = self.execute.exec_command_live(
            mobile_call_probe.build_command(depot.path, cible),
            source_erplibre=False,
        )
        if code == 0:
            print(
                t(
                    "To switch the probe on: Options › About & maintenance ›"
                    " Call probe (bench), in developer mode; it takes effect"
                    " at the next app start."
                )
            )
        return code

    @staticmethod
    def _mobile_call_bench_kind():
        """"1" (the call probe, Enter's default), "2" (the real app with
        voice calls on), or None on 0. Another answer asks again."""
        print(t("Which call bench to build:"))
        print(f"  [1] {t('The call probe of phase 0 (default)')}")
        print(
            "  [2] "
            + t("The real app with voice calls on (CALL_VOICE=1, for m5 --app call)")
        )
        while True:
            reponse = input(t("Bench, Enter for 1, 0 to cancel: ")).strip()
            reponse = reponse or "1"
            if reponse == "0":
                return None
            if reponse in ("1", "2"):
                return reponse
            print(t("Unknown choice: {choice}").format(choice=reponse))

    def _mobile_call_voice_build(self, racine, porcelain):
        """The bench APK of the real app with voice calls on:
        `CALL_VOICE=1 compile_and_run.sh --bench`, without repos nor the
        workspace root in the APK, on a ready device (a serial required, as
        for the probe).

        Only the app checkouts whose vite.config.ts reads CALL_VOICE are
        offered (mobile_call_probe.carries_voice): another would build an
        APK without voice calls, with no error. `racine` is the ERPLibre
        root without symlinks, `porcelain` the app's `git worktree list
        --porcelain`. After a build that succeeds, one line gives the m5
        command on that device. Returns the build's code, or None when
        nothing runs."""
        depots = mobile_call_probe.candidates(
            porcelain,
            racine,
            lambda chemin: os.path.isdir(os.path.join(racine, chemin)),
            carries=lambda chemin: mobile_call_probe.carries_voice(
                chemin, mobile_call_probe.read_text
            ),
        )
        if not depots:
            print(
                f"  {t('No checkout of the mobile app reads CALL_VOICE: its vite.config.ts must turn voice calls on under CALL_VOICE=1.')}"
            )
            return None
        depot = self._mobile_call_probe_choose(
            depots, t("App checkouts that turn voice calls on with CALL_VOICE=1:")
        )
        if depot is None:
            print(t("Build cancelled."))
            return None
        cible, poursuivre = self._ask_mobile_build_target(serial_required=True)
        if not poursuivre:
            return None
        print(
            t(
                "Building the bench APK of the app with voice calls on"
                " (CALL_VOICE=1): cleartext HTTP and trust in the user CAs; a"
                " bench build, never a release."
            )
        )
        code = self.execute.exec_command_live(
            mobile_call_probe.build_command(depot.path, cible, voice=True),
            source_erplibre=False,
        )
        if code == 0:
            print(
                t(
                    "To measure the cold start of a call:"
                    " long_test/mobile_bench_calls_spike.py --serial {serial}"
                    " --measure m5 --app call"
                ).format(serial=cible)
            )
        return code

    @staticmethod
    def _mobile_call_probe_action():
        """"1" (compiler et installer, défaut d'Entrée), "2" (vérifier
        qu'un lancement est ignoré), ou None sur 0. Une autre réponse
        repose la question."""
        print(t("What to do with the call probe:"))
        print(
            "  [1] "
            + t("Build and install the bench APK with the probe (default)")
        )
        print(f"  [2] {t('Check that a bench launch is ignored')}")
        while True:
            reponse = input(t("Action, Enter for 1, 0 to cancel: ")).strip()
            reponse = reponse or "1"
            if reponse == "0":
                return None
            if reponse in ("1", "2"):
                return reponse
            print(t("Unknown choice: {choice}").format(choice=reponse))

    @staticmethod
    def _mobile_call_probe_channel():
        """L'id du canal de spike_join, DEFAULT_CHANNEL sur Entrée, ou
        None sur 0. Une réponse qui n'est pas un id repose la question."""
        invite = t("Channel id for spike_join, Enter for {channel}, 0 to cancel: ")
        invite = invite.format(channel=mobile_call_probe.DEFAULT_CHANNEL)
        while True:
            reponse = input(invite).strip() or mobile_call_probe.DEFAULT_CHANNEL
            if reponse == "0":
                return None
            if mobile_call_probe.valid_channel(reponse):
                return reponse
            print(t("Unknown choice: {choice}").format(choice=reponse))

    def _mobile_call_probe_check(self, serial):
        """Arrête l'application sur `serial`, la relance avec spike_join,
        puis dit en une ligne ce que le journal en montre
        (mobile_call_probe.check_launch). Une ligne annonce l'arrêt avant
        tout geste : il coupe un appel en cours. Rend le Verdict, None sur
        un abandon, un arrêt ou un lancement refusé par adb, ou un journal
        qui ne peut ni se vider ni se dater."""
        canal = self._mobile_call_probe_channel()
        if canal is None:
            print(t("Cancelled."))
            return None
        adb = mobile_adb.adb_path() or "adb"
        paquet = mobile_adb.app_package(RACINE)
        print(
            t(
                "The app will be closed (am force-stop) to start cold; a call"
                " in progress on the phone would be cut off."
            )
        )
        annonce = t(
            "Launching {package} with spike_join={channel}, then reading the"
            " log for up to {seconds} s."
        )
        print(
            annonce.format(
                package=paquet,
                channel=canal,
                seconds=mobile_call_probe.WAIT_S,
            )
        )
        lancee, message, verdict = mobile_call_probe.check_launch(
            serial, paquet, canal, adb=adb
        )
        if not lancee and verdict.kind == mobile_call_probe.NOT_STOPPED:
            echec = t("The app could not be stopped ({message}): nothing was launched.")
            print(f"  ⚠ {echec.format(message=message or '?')}")
            return None
        if not lancee and verdict.kind == mobile_call_probe.NO_LOG:
            echec = t(
                "The log could not be cleared ({message}) nor the phone's"
                " time read: nothing was launched."
            )
            print(f"  ⚠ {echec.format(message=message or '?')}")
            return None
        if not lancee:
            echec = t("The launch failed: {message}")
            print(f"  ⚠ {echec.format(message=message or '?')}")
            return None
        if verdict.kind == mobile_call_probe.IGNORED:
            ligne = t(
                "✓ join_ignored ({reason}): the probe refused the launch, as"
                " expected."
            ).format(reason=verdict.detail)
        elif verdict.kind == mobile_call_probe.ACCEPTED:
            ligne = t(
                "⚠ {event}: the probe accepted the launch, a debuggable build"
                " with the probe on; such a launch joins the call."
            ).format(event=verdict.detail)
        elif verdict.kind == mobile_call_probe.REFUSED:
            ligne = t(
                "⚠ join_refused ({reason}): the probe accepted the launch, a"
                " debuggable build with the probe on; only the page refused"
                " it, and with the bench account it joins the call."
            ).format(reason=verdict.detail)
        elif verdict.kind == mobile_call_probe.KEPT:
            ligne = t(
                "⚠ activity_create without join_ignored: the probe kept the"
                " launch, a debuggable build with the probe on; the page"
                " joins the call once it has started."
            )
        else:
            ligne = t(
                "Nothing seen in {seconds} s: an APK without the probe, or"
                " the app did not start."
            ).format(seconds=mobile_call_probe.WAIT_S)
        print(f"  {ligne}")
        return verdict

    @staticmethod
    def _mobile_call_probe_label(depot):
        """« chemin (branche) », la tête détachée ou « hors git » à la
        place de la branche."""
        if depot.branch:
            etat = depot.branch
        elif depot.head:
            etat = t("detached at {head}").format(head=depot.head[:12])
        else:
            etat = t("outside git")
        return f"{depot.path} ({etat})"

    def _mobile_call_probe_choose(self, depots, titre=None):
        """Le dépôt choisi parmi `depots`, par son numéro ; 0 rend None.
        Entrée prend le dépôt principal quand il est parmi eux, et repose la
        question sinon, comme une réponse hors liste. `titre`, already
        translated, heads the list instead of the probe's."""
        print(titre or t("App checkouts that carry the call probe:"))
        for i, depot in enumerate(depots, 1):
            print(f"  [{i}] {self._mobile_call_probe_label(depot)}")
        defaut = "1" if depots[0].main else ""
        if defaut:
            invite = t("Checkout number, Enter for {number}, 0 to cancel: ")
            invite = invite.format(number=defaut)
        else:
            invite = t("Checkout number, 0 to cancel: ")
        while True:
            reponse = input(invite).strip() or defaut
            if reponse == "0":
                return None
            if reponse.isascii() and reponse.isdigit():
                numero = int(reponse)
                if 1 <= numero <= len(depots):
                    return depots[numero - 1]
            print(t("Unknown choice: {choice}").format(choice=reponse))

    def _mobile_uia_run_py(self):
        """Le chemin de run.py, ou None après avoir dit qu'il manque."""
        run = mobile_uia.run_py(RACINE)
        if run is None:
            message = t(
                "No uiautomator tests in the mobile app: {path} is missing (a branch without them?)."
            )
            chemin = mobile_uia.APP_MOBILE / mobile_uia.RUN_PY
            print(f"  ⚠ {message.format(path=chemin)}")
        return run

    def _mobile_uia_config(self):
        """(chemin, valeurs du fichier, valeurs que run.py verra)."""
        chemin = mobile_uia.config_path(RACINE)
        fichier = mobile_uia.read_file(chemin)
        return chemin, fichier, mobile_uia.effective(fichier)

    def _mobile_uia_history(self):
        self._mobile_uia_run([mobile_uia.LECTURE_SEULE])

    def _mobile_uia_create_and_sync(self):
        self._mobile_uia_run([mobile_uia.CREE_ET_SYNCHRONISE])

    def _mobile_uia_stars(self):
        self._mobile_uia_run([mobile_uia.ETOILES])

    def _mobile_uia_chat(self):
        self._mobile_uia_run([mobile_uia.CLAVARDAGE])

    def _mobile_uia_bench(self):
        self._mobile_uia_run([mobile_uia.BANC])

    def _mobile_uia_all(self):
        self._mobile_uia_run([])

    #: Ce que fait chaque scénario de mobile_uia.SEMI_AUTO, clé de t(),
    #: montré dans la liste de _mobile_uia_semi_auto.
    SEMI_AUTO_DESCRIPTIONS = {
        mobile_uia.NFC_CARD: "writes a text on the card, opens it from the home screen as « Carte reçue », makes a note of it",
        mobile_uia.NFC_LECTURE: "writes a Wi-Fi network on the card, reads it, shares it as text without its password, makes a QR code of it",
    }

    def _mobile_uia_semi_auto(self):
        """Demande lequel des scénarios de mobile_uia.SEMI_AUTO lancer, par
        son numéro dans la liste, puis le lance par le même chemin que les
        autres : son accord est _mobile_uia_card_consent. Entrée, ou une
        réponse hors de la liste, ne lance rien et rend None."""
        print(f"🪪 {t('Semi-automatic scenario to run:')}")
        for numero, nom in enumerate(mobile_uia.SEMI_AUTO, start=1):
            print(f"  {numero}. {nom} : {t(self.SEMI_AUTO_DESCRIPTIONS[nom])}")
        reponse = input(t("Number (Enter: none): ")).strip()
        choix = {str(i): nom for i, nom in enumerate(mobile_uia.SEMI_AUTO, start=1)}
        if reponse not in choix:
            print(t("Tests cancelled."))
            return None
        return self._mobile_uia_run(
            [choix[reponse]], accord=self._mobile_uia_card_consent
        )

    def _mobile_uia_run(self, scenarios, accord=None):
        """Lance run.py sur `scenarios` (tous sauf SEMI_AUTO si vide) et
        rend son code de sortie, ou None quand rien n'est lancé ou que
        Ctrl+C l'a arrêté.

        Le téléphone est le seul appareil prêt, sinon celui choisi par son
        numéro, UIA_SERIAL proposé par Entrée quand il est prêt ; sa série
        passe en --serial. `accord(config, scenarios)` décide ensuite :
        None ne lance rien, un dict s'ajoute à l'environnement de run.py
        ({} n'y change rien). Par défaut, _mobile_uia_consent : un scénario
        qui écrit montre d'abord ce qu'il écrira et où, et ne part que sur
        un oui."""
        run = self._mobile_uia_run_py()
        if run is None:
            return None
        adb = self._mobile_adb()
        if not adb:
            return None
        appareils = mobile_adb.devices(adb)
        prets = [a for a in appareils if a.pret]
        if not prets:
            print(f"  {t('No device ready.')}")
            self._mobile_advice(appareils)
            return None
        self._mobile_advice([a for a in appareils if not a.pret])
        _chemin, _fichier, config = self._mobile_uia_config()
        if len(prets) > 1:
            print(f"📱 {t('Several devices are ready, run the tests on:')}")
        defaut = next(
            (a for a in prets if a.serial == config.get(mobile_uia.SERIE)),
            None,
        )
        appareil = self._mobile_choose(prets, defaut=defaut)
        if appareil is None:
            return None
        env = (accord or self._mobile_uia_consent)(config, scenarios)
        if env is None:
            print(t("Tests cancelled."))
            return None
        commande = mobile_uia.argv(
            sys.executable, run, scenarios, serial=appareil.serial
        )
        code = self._mobile_uia_exec(commande, env=env)
        if code is not None:
            self._mobile_uia_report(code)
        return code

    def _mobile_uia_consent(self, config, scenarios):
        """L'accord par défaut de _mobile_uia_run : {} quand aucun des
        `scenarios` n'écrit ou sur un oui à _mobile_uia_confirm, None
        sinon."""
        if mobile_uia.writes(scenarios) and not self._mobile_uia_confirm(
            config, scenarios
        ):
            return None
        return {}

    def _mobile_uia_card_consent(self, config, scenarios):
        """L'accord d'un scénario de mobile_uia.SEMI_AUTO : l'environnement
        de mobile_uia.semi_auto_env, ou None pour ne rien lancer.

        _mobile_uia_confirm dit d'abord ce que le scénario attend d'une
        personne et ce qu'il écrit, puis demande. Quand
        mobile_uia.CARTE_NFC_ACTIVE est éteint, run.py ignorerait chaque
        vérification : la question suivante l'allume pour ce seul
        lancement, par l'environnement de run.py, sans écrire le fichier de
        configuration ; un non ne lance rien."""
        if not self._mobile_uia_confirm(config, scenarios):
            return None
        cle = mobile_uia.CARTE_NFC_ACTIVE
        if mobile_uia.is_on(config.get(cle)):
            return mobile_uia.semi_auto_env(False)
        message = t("{key} is not 1: {scenario} would skip every check.")
        print(f"  ⚠ {message.format(key=cle, scenario=', '.join(scenarios))}")
        question = t(
            "Turn {key} on for this run only? The configuration file is not changed. (y/N): "
        )
        if not self._is_yes(input(question.format(key=cle))):
            return None
        message = t("{key}=1 for this run only.")
        print(f"  ✓ {message.format(key=cle)}")
        return mobile_uia.semi_auto_env(True)

    def _mobile_uia_confirm(self, config, scenarios):
        """Dit ce que chaque scénario de `scenarios` qui écrit écrira, par
        la clé de mobile_uia.ECRIT, puis demande ; vrai sur un oui, Entrée
        refuse. Aucun secret n'est montré : seuls serveurs et logins le
        sont."""
        ecrivains = mobile_uia.writers(scenarios)
        ecrit = {mobile_uia.ECRIT[s] for s in ecrivains}
        if "sync" in ecrit:
            self._mobile_uia_confirm_sync(config)
        if "chat" in ecrit:
            self._mobile_uia_confirm_chat(config)
        if mobile_uia.BANC in ecrivains:
            self._mobile_uia_confirm_bench(config)
        if mobile_uia.NFC_UI in ecrivains:
            self._mobile_uia_confirm_nfc_ui()
        for nom in (mobile_uia.QR, mobile_uia.PARTAGE_NOTE, mobile_uia.CARTES):
            if nom in ecrivains:
                print(f"  {nom} : {t(self.PHONE_WRITES[nom])}")
        if mobile_uia.NFC_CARD in ecrivains:
            self._mobile_uia_confirm_card()
        if mobile_uia.NFC_LECTURE in ecrivains:
            self._mobile_uia_confirm_card_read()
        return self._is_yes(input(t("Run them? (y/N): ")))

    #: Ce que qr_generate, note_share et maps écrivent sur le
    #: téléphone, clé de t(), dit par _mobile_uia_confirm.
    PHONE_WRITES = {
        mobile_uia.QR: "adds « QR généré » rows to the phone's NFC history, kept; nothing is shared, printed or sent to a server.",
        mobile_uia.PARTAGE_NOTE: "creates a note on the phone and opens Android's share chooser, closed without sharing, then deletes the note; nothing goes to a server.",
        mobile_uia.CARTES: "changes the phone's active map source, put back at the end; creates an offline zone, downloads its tiles from OpenFreeMap, then deletes it; records two GPS tracks into notes, then deletes those notes; no source is added nor removed.",
    }

    @staticmethod
    def _mobile_uia_confirm_nfc_ui():
        """Ce que nfc_ui écrit sur le téléphone : un modèle de carte, créé
        puis supprimé."""
        nom = mobile_uia.NFC_UI
        print(
            f"  {nom} : {t('creates an NFC card template on the phone, then deletes it; nothing goes to a server. Without NFC (an emulator), its checks after the first are skipped.')}"
        )

    @staticmethod
    def _mobile_uia_confirm_card():
        """Ce que nfc_card attend d'une personne — la carte loin du
        téléphone jusqu'à la consigne, la touche Entrée d'abord, puis la
        carte à chaque étape dans mobile_uia.DELAI_CARTE — et ce qu'il écrit
        sur la carte et sur le téléphone."""
        nom = mobile_uia.NFC_CARD
        message = t(
            "semi-automatic: a person holds a test NFC card, away from the phone until the terminal says to hold it; a card near the phone makes Android offer an app choice. The scenario first waits for Enter, once the card is away; then each step waits up to {seconds} s for the card at the back of the phone."
        )
        print(f"  {nom} : {message.format(seconds=mobile_uia.DELAI_CARTE)}")
        print(
            f"  {nom} : {t('the card is rewritten (its earlier content is replaced), never locked nor erased: use a test card only. A note is created on the phone, then deleted; nothing goes to a server.')}"
        )

    @staticmethod
    def _mobile_uia_confirm_card_read():
        """Ce que nfc_read_actions attend d'une personne, comme nfc_card, et
        ce qu'il écrit sur la carte et sur le téléphone."""
        nom = mobile_uia.NFC_LECTURE
        message = t(
            "semi-automatic: a person holds a test NFC card, away from the phone until the terminal says to hold it; a card near the phone makes Android offer an app choice. The scenario first waits for Enter, once the card is away; then each step waits up to {seconds} s for the card at the back of the phone."
        )
        print(f"  {nom} : {message.format(seconds=mobile_uia.DELAI_CARTE)}")
        print(
            f"  {nom} : {t('the card is rewritten with a Wi-Fi network and an invented password, never locked nor erased: use a test card only. The read stays in the NFC history and a « QR généré » row is added on the phone; nothing is shared nor sent to a server.')}"
        )

    @staticmethod
    def _mobile_uia_confirm_sync(config):
        """Le serveur et le projet de create_and_sync et sync_stars ; sans
        serveur, dit que leurs vérifications de synchro sont sautées
        (run.py les rend SKIP) et que rien n'est écrit sur un serveur."""
        serveur = config.get(mobile_uia.SERVEUR)
        if serveur:
            print(f"  {t('Sync server:')} {serveur}")
            projet = config.get(mobile_uia.PROJET) or t("(panel default)")
            print(f"  {t('Project:')} {projet}")
            print(
                f"  {t('These scenarios create notes on the phone and sync them to this server, where they stay.')}"
            )
        else:
            print(
                f"  ⚠ {t('No sync server configured: the checks that sync are skipped (Configure the tests sets it).')}"
            )
            print(
                f"  {t('Without a server nothing is written to one: only the checks that need no server run, the others are reported as skipped.')}"
            )

    @staticmethod
    def _mobile_uia_confirm_chat(config):
        """Le serveur du clavardage de chat_push, puis son second
        utilisateur et ce qu'il y écrit, ce qui n'est pas défait compris ;
        sans UIA_CHAT_CHANNEL, la conversation directe que channel_get
        crée quand aucune n'existe. Quand une clé requise manque, les nomme
        à la place : chaque vérification est alors ignorée."""
        nom = mobile_uia.CLAVARDAGE
        print(
            f"  {nom} : {t('Chat server:')} {mobile_uia.chat_server(config)}"
        )
        manque = mobile_uia.chat_missing(config)
        if manque:
            message = t(
                "missing {keys}: every check is skipped (Configure the tests sets them)."
            )
            print(f"  ⚠ {nom} : {message.format(keys=', '.join(manque))}")
            return
        print(f"  {nom} : {t('Second user:')} {config[mobile_uia.PAIR]}")
        print(
            f"  {nom} : {t('the second user posts messages on this server, kept; from the notification the phone replies (kept), reacts, marks read and mutes there. The reaction and the mute are undone, the read state « Marquer lu » sets is not; the phone settings it changes are restored.')}"
        )
        if not config.get(mobile_uia.CANAL):
            message = t(
                "without {key}, the second user creates the direct chat with {login} when none exists (discuss.channel.channel_get); it stays."
            )
            print(
                f"  {nom} : "
                + message.format(
                    key=mobile_uia.CANAL, login=config[mobile_uia.SOI]
                )
            )

    @staticmethod
    def _mobile_uia_confirm_bench(config):
        """Ce que bench_setup écrit sur le téléphone : l'application, le
        lien ntfy de son compte et, pour un serveur http:// avec
        UIA_ALLOW_HTTP allumé, l'option globale « Autoriser http ». Sans
        UIA_BENCH_SETUP allumé, dit qu'il n'écrit rien. Quand une clé de
        mobile_uia.BANC_REQUIS manque, la nomme à la place de
        l'application ; sans UIA_CHAT_SERVER seul, nomme encore le lien et
        l'option que les vérifications suivantes écrivent sur le serveur
        de repli (mobile_uia.bench_fallback)."""
        nom = mobile_uia.BANC
        if not mobile_uia.is_on(config.get(mobile_uia.BANC_ACTIF)):
            message = t(
                "{key} is not 1: it writes nothing on the phone, every check is skipped."
            )
            print(
                f"  {nom} : {message.format(key=mobile_uia.BANC_ACTIF)}"
            )
            return
        manque = mobile_uia.bench_missing(config)
        if manque:
            message = t(
                "missing {keys}: the application is not added (Configure the tests sets them)."
            )
            print(f"  ⚠ {nom} : {message.format(keys=', '.join(manque))}")
            repli = mobile_uia.bench_fallback(config)
            if not repli:
                return
            message = t(
                "the next checks still run on {server}, the sync server: when the phone already holds its application for {login}, they may write what follows."
            )
            print(
                f"  {nom} : "
                + message.format(server=repli, login=config[mobile_uia.SOI])
            )
        else:
            message = t(
                "adds to the phone the application {server} for {login}; it stays."
            )
            print(
                f"  {nom} : "
                + message.format(
                    server=config[mobile_uia.SERVEUR_CLAVARDAGE],
                    login=config[mobile_uia.SOI],
                )
            )
        if config.get(mobile_uia.LIEN_NTFY):
            lien = t(
                "pastes the ntfy link on the account's card in Options › Notifications du clavardage; it stays."
            )
            print(f"  {nom} : {lien}")
        else:
            message = t("{key} is empty: no ntfy link is pasted.")
            print(f"  {nom} : {message.format(key=mobile_uia.LIEN_NTFY)}")
        if mobile_uia.http_option(config):
            print(
                f"  {nom} : {t('if the app refuses http, ticks « Autoriser http » in Options › Synchronisation Odoo; the option is global to the app and stays ticked.')}"
            )

    def _mobile_uia_exec(self, commande, env=None):
        """Lance `commande` dans le dépôt de l'application, sortie affichée
        au fil de l'eau ; rend son code de sortie, ou None sur Ctrl+C.
        `env` s'ajoute à l'environnement du seul processus lancé, avec
        mobile_uia.lang_env de la langue du TODO : run.py parle la même
        langue que le menu qui le lance.

        Le processus hérite du terminal pour son entrée : exec_command_live
        ne redirige pas stdin, et la première étape de nfc_card lit la
        touche Entrée sur ce terminal (une entrée qui n'en est pas un la
        fait échouer). Sa sortie passe par un tube sans tampon, affichée
        dès qu'elle arrive. Ctrl+C
        atteint aussi run.py, du même groupe de processus au premier plan ;
        ici, il arrête l'attente, le dit et revient au menu Mobile au lieu
        de fermer le TODO."""
        dossier = shlex.quote(str(mobile_uia.app_dir(RACINE)))
        env = {**mobile_uia.lang_env(get_lang()), **(env or {})}
        try:
            return self.execute.exec_command_live(
                f"cd {dossier} && {shlex.join(commande)}",
                source_erplibre=False,
                new_env=env,
            )
        except KeyboardInterrupt:
            print()
            print(f"  ⚠ {t('uiautomator tests interrupted (Ctrl+C).')}")
            return None

    @staticmethod
    def _mobile_uia_report(code):
        """Une ligne : ce que le code de sortie de run.py veut dire."""
        sens = mobile_uia.meaning(code)
        if sens == "ok":
            print(
                f"  ✓ {t('uiautomator tests: nothing failed (a skipped check does not fail).')}"
            )
        elif sens == "failed":
            print(
                f"  ⚠ {t('uiautomator tests: a check failed; its screenshot and screen dump are under test-uiautomator/out/.')}"
            )
        elif sens == "not_started":
            print(
                f"  ⚠ {t('uiautomator tests could not start: unknown scenario, no phone, or screen locked.')}"
            )
        else:
            message = t("uiautomator tests ended with code {code}.")
            print(f"  ⚠ {message.format(code=code)}")

    def _mobile_uia_list(self):
        run = self._mobile_uia_run_py()
        if run is None:
            return
        self._mobile_uia_exec(mobile_uia.argv(sys.executable, run, lister=True))

    def _mobile_uia_configure(self):
        """Montre la configuration des tests, demande le serveur de
        synchro et le projet, puis, sur un oui, chaque clé de chat_push et
        de bench_setup précédée de sa ligne d'aide ; Entrée garde la valeur
        actuelle et « - » la vide. Le tout s'écrit d'un coup par
        mobile_uia.write_file, et rien ne s'écrit dès qu'une valeur est
        refusée (mobile_uia.invalid).

        Un secret (mobile_uia.SECRETS) se tape par getpass et s'affiche
        masqué, dans les valeurs montrées comme dans l'invite. Une variable
        d'environnement qui l'emporte sur une clé du fichier est nommée. Un
        fichier qui porte une ligne sans `=` n'est pas réécrit : run.py le
        refuse, chaque ligne fautive est nommée par son numéro.
        UIA_NFC_CARD (mobile_uia.CARTE_NFC_ACTIVE) est montré, jamais
        demandé : write_file garde la ligne que le fichier en porte."""
        chemin, fichier, _config = self._mobile_uia_config()
        print(f"  {t('Configuration file:')} {chemin}")
        sans_egal = mobile_uia.lines_without_equals(chemin)
        if sans_egal:
            message = t(
                "Line {number} has no '=': run.py refuses this file. Fix or remove it by hand; nothing saved."
            )
            for numero in sans_egal:
                print(f"  ⚠ {message.format(number=numero)}")
            return
        cles = (
            mobile_uia.SERVEUR,
            mobile_uia.PROJET,
            mobile_uia.SERIE,
            *mobile_uia.CLES_CLAVARDAGE,
            mobile_uia.CARTE_NFC_ACTIVE,
        )
        for cle in cles:
            print(f"  {cle}={mobile_uia.shown(cle, fichier.get(cle, ''))}")
            if os.environ.get(cle):
                message = t(
                    "The environment variable {key} overrides this value."
                )
                print(f"    ⚠ {message.format(key=cle)}")
        serveur = self._mobile_uia_ask(
            t("Sync server URL, as the app sync panel shows it"),
            fichier.get(mobile_uia.SERVEUR, ""),
        )
        if mobile_uia.invalid(mobile_uia.SERVEUR, serveur):
            print(
                f"  ⚠ {t('Expected a URL starting with http:// or https://: nothing saved.')}"
            )
            return
        projet = self._mobile_uia_ask(
            t("Project of the new task (optional)"),
            fichier.get(mobile_uia.PROJET, ""),
        )
        valeurs = {mobile_uia.SERVEUR: serveur, mobile_uia.PROJET: projet}
        if self._is_yes(
            input(t("Also set the chat_push and bench_setup keys? (y/N): "))
        ):
            for cle in mobile_uia.CLES_CLAVARDAGE:
                print(f"  {cle} : {t(AIDES_CLAVARDAGE[cle])}")
                valeur = self._mobile_uia_ask(
                    cle,
                    fichier.get(cle, ""),
                    secret=cle in mobile_uia.SECRETS,
                )
                raison = mobile_uia.invalid(cle, valeur)
                if raison:
                    print(f"  ⚠ {t(REFUS[raison]).format(key=cle)}")
                    return
                valeurs[cle] = valeur
        mobile_uia.write_file(RACINE, chemin, valeurs)
        print(f"  ✓ {t('Configuration saved:')} {chemin}")

    @staticmethod
    def _mobile_uia_ask(libelle, actuel, secret=False):
        """La réponse à « libellé [actuel] » : Entrée garde `actuel`, « - »
        rend la chaîne vide. Un `secret` se lit par getpass, sans écho, et
        l'invite montre mobile_uia.MASQUE à la place de `actuel`."""
        invite = t("{label} [{current}], Enter keeps it, - clears it: ")
        if secret:
            montre = mobile_uia.MASQUE if actuel else ""
            lire = getpass.getpass
        else:
            montre, lire = actuel, input
        reponse = lire(invite.format(label=libelle, current=montre)).strip()
        if reponse == "-":
            return ""
        return reponse or actuel

    def _mobile_gradle_warnings(self):
        """Lance `./gradlew help --warning-mode all` dans le projet Android
        de l'application, sortie affichée au fil de l'eau, et rend son code
        de sortie ; None quand gradlew manque ou que Ctrl+C l'a arrêté.

        La sortie, retenue par exec_command_live, donne ensuite le nombre
        d'usages dépréciés situés, par fichier."""
        if mobile_gradle.gradlew(RACINE) is None:
            message = t(
                "No Gradle wrapper: {path} is missing (mobile app not cloned?)."
            )
            chemin = mobile_uia.APP_MOBILE / mobile_gradle.ANDROID / "gradlew"
            print(f"  ⚠ {message.format(path=chemin)}")
            return None
        print(
            f"  {t('Shows each deprecated Gradle usage with the build file and line it comes from, plugins under node_modules included; it compiles nothing.')}"
        )
        dossier = shlex.quote(str(mobile_gradle.android_dir(RACINE)))
        try:
            code, lignes = self.execute.exec_command_live(
                f"cd {dossier} && {shlex.join(mobile_gradle.ARGV)}",
                source_erplibre=False,
                return_status_and_output=True,
            )
        except KeyboardInterrupt:
            print()
            print(f"  ⚠ {t('Gradle report interrupted (Ctrl+C).')}")
            return None
        if code == 0:
            print(
                f"  ✓ {t('Gradle report printed: each warning above names its build file and line.')}"
            )
            self._mobile_gradle_summary(lignes)
        else:
            message = t(
                "Gradle failed with code {code}: no JDK, or node_modules missing (run npm ci in the mobile app first)."
            )
            print(f"  ⚠ {message.format(code=code)}")
        return code

    @staticmethod
    def _mobile_gradle_summary(lignes):
        """Le nombre d'usages dépréciés situés, puis une ligne par fichier,
        le plus fréquent d'abord ; une ligne quand aucun n'est situé."""
        fichiers = mobile_gradle.by_file(lignes, mobile_uia.app_dir(RACINE))
        if not fichiers:
            print(f"  {t('No deprecated usage located in a build file.')}")
            return
        message = t("Deprecated usages located: {count}, in {files} file(s):")
        total = sum(n for _f, n in fichiers)
        print(f"  {message.format(count=total, files=len(fichiers))}")
        for fichier, n in fichiers:
            print(f"    {n:>4}  {fichier}")

    def _mobile_typecheck(self):
        """Lance `npm run typecheck` dans le dépôt de l'application, sortie
        affichée au fil de l'eau, et rend son code de sortie ; None quand
        le script manque, que tsc manque de node_modules/.bin ou que Ctrl+C
        l'a arrêté.

        Le script est celui du package.json de l'application : une branche
        qui ne le déclare pas est nommée et rien ne part. Sans tsc, les
        dépendances npm ne suivent pas le verrou, et la ligne nomme la
        résolution du bilan de santé qui les réinstalle. Il vérifie les
        types de l'application et de ses tests en mode strict, sans rien
        construire ni installer."""
        app = mobile_uia.app_dir(RACINE)
        try:
            with open(app / "package.json", encoding="utf-8") as fichier:
                scripts = json.load(fichier).get("scripts") or {}
        except (OSError, ValueError, AttributeError):
            scripts = {}
        if "typecheck" not in scripts:
            message = t(
                "No typecheck script in {path}: mobile app not cloned, or its branch predates the type check."
            )
            chemin = mobile_uia.APP_MOBILE / "package.json"
            print(f"  ⚠ {message.format(path=chemin)}")
            return None
        if not (app / "node_modules" / ".bin" / "tsc").exists():
            message = t(
                "tsc is missing from {path}: the mobile app's npm dependencies do not match its lock."
            )
            chemin = mobile_uia.APP_MOBILE / "node_modules" / ".bin"
            resolution = t("Install the mobile app's npm dependencies")
            print(
                f"  ⚠ {message.format(path=chemin)} → {t('Healthcheck')} › {resolution}"
            )
            return None
        print(
            f"  {t('Checks the types of the app and its tests in strict mode; nothing is built or installed.')}"
        )
        try:
            code, _lignes = self.execute.exec_command_live(
                f"cd {shlex.quote(str(app))} && npm run typecheck",
                source_erplibre=False,
                return_status_and_output=True,
            )
        except KeyboardInterrupt:
            print()
            print(f"  ⚠ {t('Type check interrupted (Ctrl+C).')}")
            return None
        if code == 0:
            print(f"  ✓ {t('No type error in the app or its tests.')}")
        else:
            message = t(
                "Type check failed with code {code}: each error above names its file and line."
            )
            print(f"  ⚠ {message.format(code=code)}")
        return code

    def _mobile_app_top(self):
        """Le classement des applications d'un appareil prêt par mémoire
        vive et par processeur (mobile_app_top.read), relu sur Entrée
        jusqu'à 0 ; rend la dernière Lecture, ou None quand aucun appareil
        n'est lu."""
        return self._mobile_reread(mobile_app_top.read, self._mobile_app_top_show)

    def _mobile_reread(self, lire, montrer, options=None):
        """`montrer(lire(serial, adb=adb))` sur un appareil prêt, relu sur
        Entrée jusqu'à 0 ; rend la dernière lecture, ou None quand aucun
        appareil n'est lu.

        Seuls les appareils prêts sont proposés, le seul d'office ; les
        autres sont nommés avec le geste qui les rend prêts.

        `options(lecture)` rend des (lettre, libellé, action) que l'invite
        propose entre Entrée et 0 : la lettre lance `action(lecture)` sur la
        lecture affichée, sans relire, puis l'invite revient."""
        adb = self._mobile_adb()
        if not adb:
            return None
        appareil = self._mobile_pick_ready(adb)
        if appareil is None:
            return None
        while True:
            lecture = lire(appareil.serial, adb=adb)
            montrer(lecture)
            choix = {
                lettre: (libelle, action)
                for lettre, libelle, action in (options(lecture) if options else [])
            }
            if choix:
                invite = t("Enter: read again, {choices}, 0: back: ").format(
                    choices=", ".join(
                        t("{letter}: {label}").format(letter=lettre, label=libelle)
                        for lettre, (libelle, _a) in choix.items()
                    )
                )
            else:
                invite = t("Enter: read again, 0: back: ")
            while True:
                reponse = input(invite).strip()
                if reponse in ("", "0"):
                    break
                if reponse in choix:
                    choix[reponse][1](lecture)
                    continue
                print(t("Unknown choice: {choice}").format(choice=reponse))
            if reponse == "0":
                return lecture

    def _mobile_pick_ready(self, adb):
        """L'appareil prêt choisi, le seul d'office, ou None ; les appareils
        qui ne sont pas prêts sont nommés avec le geste qui les rend prêts."""
        appareils = mobile_adb.devices(adb)
        prets = [a for a in appareils if a.pret]
        if not prets:
            print(f"  {t('No device ready.')}")
            self._mobile_advice(appareils)
            return None
        self._mobile_advice([a for a in appareils if not a.pret])
        return self._mobile_choose(prets)

    @staticmethod
    def _mobile_app_top_table(rangs, entete, cellule):
        """Les lignes d'un classement : rang, valeur mise en forme par
        `cellule` et alignée à droite, puis le paquet, suivi de « ×n » quand
        n processus s'y replient."""
        valeurs = [cellule(rang.value) for rang in rangs]
        largeur = max([len(entete)] + [len(v) for v in valeurs])
        lignes = [["#", entete.rjust(largeur), t("App or process")]]
        for i, (rang, valeur) in enumerate(zip(rangs, valeurs), 1):
            nom = rang.package
            if rang.processes > 1:
                nom += f" ×{rang.processes}"
            lignes.append([str(i), valeur.rjust(largeur), nom])
        for ligne in _colonnes(lignes):
            print(f"    {ligne}")

    def _mobile_app_top_show(self, lecture):
        """Les deux classements d'une Lecture, la mémoire en Mo (1024 kB),
        chacun avec ce qu'il mesure, puis la durée des deux lectures."""

        def mo(kb):
            return f"{kb / 1024:.1f}"

        print()
        if lecture.ram:
            titre = t("RAM by app ({kind}, as Android reports it), top {count}:")
            print(f"  📊 {titre.format(kind=lecture.ram_kind, count=len(lecture.ram))}")
            self._mobile_app_top_table(lecture.ram, t("MB"), mo)
            if lecture.total_ram_kb is not None:
                message = t(
                    "Total RAM: {total} MB, used: {used} MB; the processes Android lists: {listed} MB."
                )
                utilise = lecture.used_ram_kb
                print(
                    "  "
                    + message.format(
                        total=mo(lecture.total_ram_kb),
                        used=mo(utilise) if utilise is not None else "?",
                        listed=mo(lecture.ram_sum_kb),
                    )
                )
            else:
                message = t("The processes Android lists: {listed} MB.")
                print(f"  {message.format(listed=mo(lecture.ram_sum_kb))}")
        else:
            print(f"  ⚠ {t('No RAM reading: dumpsys meminfo gave no process list.')}")
        print()
        if lecture.cpu_source == "top":
            titre = t("CPU by app (one top iteration: an instant sample), top {count}:")
        elif lecture.cpu_source == "cpuinfo":
            titre = t(
                "CPU by app (top refused its options: dumpsys cpuinfo, the average of Android's last measurement window), top {count}:"
            )
        else:
            titre = None
        if titre is None:
            print(
                f"  ⚠ {t('No CPU reading: neither top nor dumpsys cpuinfo gave a process list.')}"
            )
        elif lecture.cpu:
            print(f"  ⚙️ {titre.format(count=len(lecture.cpu))}")
            self._mobile_app_top_table(lecture.cpu, "%CPU", lambda v: f"{v:.1f}")
            if lecture.cpu_capacity:
                message = t(
                    "100 % is one full core; the phone counts {capacity} % in all."
                )
                print(f"  {message.format(capacity=lecture.cpu_capacity)}")
            else:
                print(f"  {t('100 % is one full core.')}")
        else:
            print(f"  {t('No process used the CPU during the sample.')}")
        if lecture.error:
            print(f"  ⚠ adb: {lecture.error.splitlines()[0]}")
        message = t("Read on the phone in {cpu} s for the CPU and {ram} s for the RAM.")
        print(
            f"  ⏱ {message.format(cpu=f'{lecture.cpu_s:.1f}', ram=f'{lecture.ram_s:.1f}')}"
        )

    def _mobile_app_ports(self):
        """Les ports réseau d'un appareil prêt et l'application qui tient
        chacun (mobile_app_ports.read), relus sur Entrée jusqu'à 0 ; rend
        le dernier Releve, ou None quand aucun appareil n'est lu.

        La lettre u de l'invite, offerte quand des sockets ont un état sans
        nom, en montre le tableau sans relire le téléphone ; la lettre t,
        offerte quand le tableau du trafic est coupé à TRAFFIC_TOP lignes,
        le montre en entier, sans relire non plus ; la lettre p, offerte
        quand ps a listé un processus d'un uid du système ou inconnu, en
        montre la liste par uid, sans relire ; la lettre e exporte le
        relevé affiché (_mobile_app_ports_export).

        Chaque relevé lu depuis l'ouverture de l'entrée se compare au
        dernier relevé qu'une source a donné (_mobile_app_ports_show).
        Un relevé sans source ne le remplace pas."""
        precedent = []

        def montrer(releve):
            self._mobile_app_ports_show(releve, precedent[-1] if precedent else None)
            if releve.source is not None:
                precedent[:] = [releve]

        def options(releve):
            choix = []
            if releve.source is None:
                return choix
            if releve.unnamed:
                choix.append(
                    (
                        "u",
                        t("sockets in an unnamed state"),
                        self._mobile_app_ports_unnamed,
                    )
                )
            trafic = mobile_app_ports.traffic_by_app(
                releve.traffic, releve.packages, releve.sockets, releve.names
            )
            if len(trafic) > self.TRAFFIC_TOP:
                choix.append(
                    (
                        "t",
                        t("all the traffic"),
                        lambda r: self._mobile_app_ports_traffic(r, tout=True),
                    )
                )
            if self._mobile_app_ports_uids(releve):
                choix.append(
                    (
                        "p",
                        t("processes of the system and unknown uids"),
                        self._mobile_app_ports_processes,
                    )
                )
            choix.append(("e", t("export"), self._mobile_app_ports_export))
            return choix

        return self._mobile_reread(mobile_app_ports.read, montrer, options)

    @staticmethod
    def _mobile_app_ports_owner(genre, nom):
        """Le libellé d'un propriétaire rendu par mobile_app_ports.owner :
        ses paquets, « système (nom) » ou « uid inconnu »."""
        if genre == "package":
            return nom
        if genre == "system":
            return t("system") + (f" ({nom})" if nom else "")
        if genre == "removed":
            return t("uninstalled apps")
        if genre == "tethering":
            return t("tethering")
        return t("unknown uid")

    @classmethod
    def _mobile_app_ports_app(cls, socket, paquets, noms=None):
        """La cellule Appli d'un socket : son propriétaire, suivi du
        processus que donne -p, entre crochets. `noms` est celui de
        mobile_app_ports.owner."""
        cellule = cls._mobile_app_ports_owner(
            *mobile_app_ports.owner(socket.uid, paquets, noms)
        )
        if socket.program:
            cellule += f" [{socket.program}]"
        return cellule

    def _mobile_app_ports_summary(self, releve):
        """Le tableau par appli (mobile_app_ports.by_app) : une ligne par
        propriétaire, ses uid, ses ports à l'écoute, exposés, ses connexions
        établies et ses hôtes distants distincts, puis ses sockets à l'état
        sans nom dans une dernière colonne, montrée seulement quand le
        relevé en a."""
        resumes = mobile_app_ports.by_app(
            releve.sockets,
            releve.packages,
            releve.names,
            releve.unnamed,
            releve.interfaces,
        )
        if not resumes:
            return
        sans_nom = any(r.unnamed for r in resumes)
        print(f"  📋 {t('By app, the most exposed first:')}")
        lignes = [
            [
                t("App or process"),
                "UID",
                t("Listening"),
                t("Exposed"),
                t("Established"),
                t("Remote hosts"),
            ]
            + ([t("Unnamed state")] if sans_nom else [])
        ]
        for r in resumes:
            lignes.append(
                [
                    self._mobile_app_ports_owner(r.kind, r.name),
                    ", ".join(str(u) for u in r.uids) or "?",
                    str(r.listening),
                    str(r.exposed),
                    str(r.established),
                    str(len(r.remotes)),
                ]
                + ([str(r.unnamed)] if sans_nom else [])
            )
        for ligne in _colonnes(lignes):
            print(f"    {ligne}")
        print()

    #: Les lignes du tableau du trafic dans la vue par défaut ; la lettre t
    #: de l'invite montre les autres.
    TRAFFIC_TOP = 10

    @staticmethod
    def _mobile_app_ports_bytes(octets):
        """Des octets en o, ko, Mo ou Go (1024), une décimale au-delà de
        l'octet ; « – » pour zéro."""
        if not octets:
            return "–"
        for unite, taille in (("GB", 1 << 30), ("MB", 1 << 20), ("kB", 1 << 10)):
            if octets >= taille:
                return f"{octets / taille:.1f} {t(unite)}"
        return f"{octets} {t('B')}"

    def _mobile_app_ports_traffic(self, releve, tout=False):
        """Le tableau du trafic (mobile_app_ports.traffic_by_app) : une ligne
        par propriétaire, ses uid, ses sockets des tableaux, ses octets reçus
        et envoyés en Wi-Fi puis en mobile, puis sur les autres réseaux
        quand il y en a, alignés à droite. Coupé à TRAFFIC_TOP lignes, avec
        le nombre des autres, sauf quand `tout` est vrai. Rien quand aucun
        octet n'est compté : les avis de _mobile_app_ports_show le disent."""
        resumes = mobile_app_ports.traffic_by_app(
            releve.traffic, releve.packages, releve.sockets, releve.names
        )
        if not resumes:
            return
        montres = resumes if tout else resumes[: self.TRAFFIC_TOP]
        sens = ("rx", "tx")
        autres = any(a.bytes.get(("other", s)) for a in resumes for s in sens)
        reseaux = [r for r in mobile_app_ports.NETWORKS if r != "other" or autres]
        noms = {"wifi": "Wi-Fi", "mobile": t("Mobile"), "other": t("Other")}
        if tout:
            print()
        print(f"  📶 {t('Traffic by app since the phone started, the largest first:')}")
        lignes = [
            [t("App or process"), "UID", t("Sockets")]
            + [f"{noms[r]} {fleche}" for r in reseaux for fleche in ("↓", "↑")]
        ]
        for a in montres:
            lignes.append(
                [
                    self._mobile_app_ports_owner(a.kind, a.name),
                    ", ".join(str(u) for u in a.uids),
                    str(a.sockets) if a.sockets else "–",
                ]
                + [
                    self._mobile_app_ports_bytes(a.bytes.get((r, s), 0))
                    for r in reseaux
                    for s in sens
                ]
            )
        for i in range(3, len(lignes[0])):
            largeur = max(len(ligne[i]) for ligne in lignes)
            for ligne in lignes:
                ligne[i] = ligne[i].rjust(largeur)
        for ligne in _colonnes(lignes):
            print(f"    {ligne}")
        legende = t(
            "↓ received, ↑ sent: Android's count since the phone started, updated at intervals, not live."
        )
        print(f"  {legende}")
        if len(montres) < len(resumes):
            message = t("{count} more owner(s) with traffic: t lists them all.")
            print(f"  {message.format(count=len(resumes) - len(montres))}")
        print()

    def _mobile_app_ports_interfaces(self, releve):
        """Le tableau des interfaces (Releve.interfaces) : une ligne par
        interface, son genre, « par défaut » pour le réseau par défaut
        d'Android, les passerelles de ses routes par défaut, ses serveurs
        DNS (« ? » quand dumpsys connectivity n'a pas pu se lire) et ses
        adresses, celles de lien local seulement quand elle n'en a pas
        d'autre. Rien quand ip n'a pas pu se lire : les avis de
        _mobile_app_ports_show le disent."""
        if releve.interfaces is None:
            return
        if not releve.interfaces:
            print(f"  {t('No active network interface besides the loopback.')}")
            print()
            return
        genres = {
            "wifi": "Wi-Fi",
            "mobile": t("Mobile"),
            "vpn": "VPN",
            "tethering": t("tethering"),
            "ethernet": "Ethernet",
            "other": t("other"),
        }
        print(f"  🌐 {t('Network interfaces of the phone:')}")
        lignes = [
            [
                t("Interface"),
                t("Network"),
                t("Default route"),
                "DNS",
                t("Addresses"),
            ]
        ]
        for i in releve.interfaces:
            genre = genres[i.kind]
            if i.default:
                genre = t("{network} (default)").format(network=genre)
            adresses = [a for a in i.addresses if not a.lower().startswith("fe80:")]
            lignes.append(
                [
                    i.name,
                    genre,
                    ", ".join(g or t("on link") for g in i.gateways) or "–",
                    "?" if i.dns is None else ", ".join(i.dns) or "–",
                    ", ".join(adresses or i.addresses) or "–",
                ]
            )
        for ligne in _colonnes(lignes):
            print(f"    {ligne}")
        print()

    def _mobile_app_ports_unnamed(self, releve):
        """Le tableau des sockets dont l'état n'a pas de nom
        (mobile_app_ports.group_unnamed) : un groupe par protocole,
        adresse, état brut, uid et processus, ses ports en plages dans la
        dernière colonne, dont la longueur ne décale pas les autres."""
        print()
        print(
            f"  ❔ {t('Sockets in a state the phone does not name, left out of the port tables:')}"
        )
        lignes = [
            [
                t("Proto"),
                t("Local address"),
                t("Sockets"),
                t("Raw state"),
                "UID",
                t("App or process"),
                t("Ports"),
            ]
        ]
        for g in mobile_app_ports.group_unnamed(releve.unnamed):
            proprietaire = self._mobile_app_ports_owner(
                *mobile_app_ports.owner(g.uid, releve.packages, releve.names)
            )
            if g.program:
                proprietaire += f" [{g.program}]"
            lignes.append(
                [
                    g.proto,
                    g.address,
                    str(g.count),
                    g.state,
                    "?" if g.uid is None else str(g.uid),
                    proprietaire,
                    mobile_app_ports.port_ranges(g.ports),
                ]
            )
        for ligne in _colonnes(lignes):
            print(f"    {ligne}")
        print()

    @staticmethod
    def _mobile_app_ports_uids(releve):
        """mobile_app_ports.processes_by_uid du relevé."""
        return mobile_app_ports.processes_by_uid(
            releve.processes, releve.packages, releve.sockets, releve.names
        )

    def _mobile_app_ports_processes(self, releve):
        """Les processus des uid du système et des uid inconnus
        (mobile_app_ports.processes_by_uid) : pour chacun, une ligne avec
        ses uid, son propriétaire, ses sockets et son nombre de processus,
        puis leurs noms coupés à la largeur de l'écran, « ×n » pour un nom
        qui tourne n fois, et le nombre de fils du noyau."""
        print()
        print(f"  ⚙️ {t('Processes of the system uids and of the unknown uids:')}")
        for g in self._mobile_app_ports_uids(releve):
            entete = t("{uids} {owner}: {processes} process(es), {sockets} socket(s)")
            print(
                "    "
                + entete.format(
                    uids=", ".join(str(u) for u in g.uids),
                    owner=self._mobile_app_ports_owner(g.kind, g.name),
                    processes=len(g.processes),
                    sockets=g.sockets,
                )
            )
            noms = []
            for nom in dict.fromkeys(g.processes):
                fois = g.processes.count(nom)
                noms.append(f"{nom} ×{fois}" if fois > 1 else nom)
            if g.kernel:
                noms.append(t("{count} kernel thread(s)").format(count=g.kernel))
            largeur = max(40, shutil.get_terminal_size().columns - 1)
            for ligne in textwrap.wrap(
                ", ".join(noms),
                largeur,
                initial_indent="      ",
                subsequent_indent="      ",
                break_on_hyphens=False,
            ):
                print(ligne)
        print()

    @staticmethod
    def _mobile_app_ports_endpoint(socket):
        """L'adresse locale et le port d'un socket, l'IPv6 entre
        crochets."""
        if ":" in socket.address:
            return f"[{socket.address}]:{socket.port}"
        return f"{socket.address}:{socket.port}"

    #: Le plus de ports fermés, puis de connexions parties, que nomme la
    #: comparaison de deux relevés ; « n de plus » compte les autres.
    CHANGES_TOP = 10

    def _mobile_app_ports_changes(self, avant, releve, changes):
        """La comparaison du relevé au précédent : une ligne quand rien ne
        change, sinon le décompte des ports ouverts et fermés, des
        connexions apparues et parties, puis les ports fermés et les
        connexions parties, absents des tableaux, coupés à CHANGES_TOP
        chacun et à la largeur de l'écran. `changes` vaut None quand les
        deux relevés viennent de sources différentes, qui n'écrivent pas
        les sockets de la même façon : une ligne le dit."""
        secondes = f"{releve.started - avant.started:.0f}"
        if changes is None:
            message = t(
                "No comparison with the previous reading, made {seconds} s earlier with {source}: the sources differ."
            )
            print(f"  🔄 {message.format(seconds=secondes, source=avant.source)}")
            return
        if not changes:
            message = t("No change since the previous reading, {seconds} s earlier.")
            print(f"  🔄 {message.format(seconds=secondes)}")
            return
        message = t(
            "Since the previous reading, {seconds} s earlier: {opened} new listening port(s) and {appeared} new connection(s), marked +; {closed} port(s) closed and {gone} connection(s) gone."
        )
        print(
            "  🔄 "
            + message.format(
                seconds=secondes,
                opened=len(changes.opened),
                appeared=len(changes.appeared),
                closed=len(changes.closed),
                gone=len(changes.gone),
            )
        )
        # Un socket fermé ou parti vient du relevé précédent : ses paquets
        # et ses noms d'uid le nomment, même pour une appli désinstallée
        # depuis ; ceux du relevé courant servent quand ils manquaient.
        paquets = avant.packages if avant.packages is not None else releve.packages
        noms = avant.names or releve.names
        largeur = max(40, shutil.get_terminal_size().columns - 1)
        for titre, sockets, point in (
            (t("Closed:"), changes.closed, self._mobile_app_ports_endpoint),
            (t("Gone:"), changes.gone, lambda s: s.remote),
        ):
            if not sockets:
                continue
            noms = [
                f"{s.proto} {point(s)} ({self._mobile_app_ports_app(s, paquets, noms)})"
                for s in sockets[: self.CHANGES_TOP]
            ]
            if len(sockets) > self.CHANGES_TOP:
                noms.append(
                    t("{count} more").format(count=len(sockets) - self.CHANGES_TOP)
                )
            for ligne in textwrap.wrap(
                ", ".join(noms),
                largeur,
                initial_indent=f"    {titre} ",
                subsequent_indent="      ",
                break_on_hyphens=False,
            ):
                print(ligne)

    def _mobile_app_ports_export(self, releve):
        """Le relevé affiché écrit en texte (`.txt`, l'écran avec le trafic
        entier, les sockets sans nom d'état et les processus) et en JSON
        (`.json`, mobile_app_ports.export_data), sans numéro de série.

        Le chemin se demande sans extension, Entrée pour
        cache/mobile_ports/ports_<date> sous la racine du dépôt ; un
        dossier reçoit ce nom par défaut, et une extension .txt ou .json
        tapée tombe. Un fichier qui existe ne se remplace que sur « o » ;
        sinon rien ne s'écrit. Les adresses publiques sont masquées sauf
        « n » (mobile_app_ports.mask_public). Le dossier créé est en 0700,
        les fichiers en 0600. Les deux chemins s'impriment ; un fichier qui
        ne s'écrit pas le dit sans quitter l'entrée."""
        maintenant = datetime.datetime.now()
        defaut = os.path.join(
            RACINE, "cache", "mobile_ports", maintenant.strftime("ports_%Y%m%d_%H%M%S")
        )
        reponse = input(
            t("Export to (path without extension, Enter: {path}): ").format(path=defaut)
        ).strip()
        base = os.path.abspath(os.path.expanduser(reponse)) if reponse else defaut
        if os.path.isdir(base):
            base = os.path.join(base, os.path.basename(defaut))
        for extension in (".txt", ".json"):
            if base.lower().endswith(extension):
                base = base[: -len(extension)]
        existants = [
            f"{base}{e}" for e in (".txt", ".json") if os.path.exists(f"{base}{e}")
        ]
        if existants:
            question = t("Replace {paths}? (y/N): ").format(paths=", ".join(existants))
            if not self._is_yes(input(question)):
                print(f"  {t('Export cancelled: nothing was written.')}")
                return
        masque = not self._is_no(input(t("Mask the public addresses? (Y/n): ")))
        donnees = mobile_app_ports.mask_public(releve) if masque else releve
        texte = io.StringIO()
        with contextlib.redirect_stdout(texte):
            message = t("Network ports of the phone, exported on {date}.")
            print(f"  {message.format(date=maintenant.strftime('%Y-%m-%d %H:%M:%S'))}")
            self._mobile_app_ports_show(donnees)
            trafic = mobile_app_ports.traffic_by_app(
                donnees.traffic, donnees.packages, donnees.sockets, donnees.names
            )
            if len(trafic) > self.TRAFFIC_TOP:
                self._mobile_app_ports_traffic(donnees, tout=True)
            if donnees.unnamed:
                self._mobile_app_ports_unnamed(donnees)
            if self._mobile_app_ports_uids(donnees):
                self._mobile_app_ports_processes(donnees)
        export = mobile_app_ports.export_data(
            donnees, maintenant.isoformat(timespec="seconds"), masque
        )

        def ouvrir(chemin):
            # Le relevé nomme les applis, les processus et les adresses du
            # téléphone : seul le propriétaire lit le fichier, créé en 0600
            # ou ramené à 0600 quand il existait déjà.
            fichier = os.fdopen(
                os.open(chemin, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600),
                "w",
                encoding="utf-8",
            )
            try:
                os.fchmod(fichier.fileno(), 0o600)
            except OSError:
                fichier.close()
                raise
            return fichier

        try:
            # mode ne vaut que pour le dernier dossier créé ; un dossier qui
            # existait garde le sien.
            os.makedirs(os.path.dirname(base), mode=0o700, exist_ok=True)
            with ouvrir(f"{base}.txt") as fichier:
                fichier.write(texte.getvalue())
            with ouvrir(f"{base}.json") as fichier:
                json.dump(export, fichier, ensure_ascii=False, indent=2)
                fichier.write("\n")
        except OSError as erreur:
            message = t("The export could not be written: {error}")
            print(f"  ⚠ {message.format(error=erreur)}")
            return
        print(f"  💾 {t('Reading exported, without the serial number:')}")
        print(f"    {base}.txt")
        print(f"    {base}.json")
        if masque:
            message = t("{count} public address(es) replaced by public-1, public-2…")
            print(f"  {message.format(count=len(donnees.masked))}")
        else:
            print(f"  ⚠ {t('Public addresses kept: the files show them as read.')}")

    def _mobile_app_ports_show(self, releve, avant=None):
        """Les interfaces, le tableau par appli, celui du trafic, puis les
        sockets à l'écoute, exposés d'abord, puis les connexions établies et
        le réseau de leur hôte distant, chacun avec son uid et son
        application, suivis du décompte, des avis que les sockets lus
        justifient et de la durée des lectures.

        `avant`, le relevé précédent, ajoute la comparaison
        (mobile_app_ports.compare) : une première colonne « + » marque les
        ports et connexions apparus quand un tableau en a, et
        _mobile_app_ports_changes suit le décompte."""
        print()
        if releve.source is None:
            print(
                f"  ⚠ {t('No port reading: neither ss, netstat nor /proc/net gave a socket list.')}"
            )
            if releve.error:
                print(f"  ⚠ adb: {releve.error.splitlines()[0]}")
            message = t("Read on the phone in {ports} s.")
            print(f"  ⏱ {message.format(ports=f'{releve.ports_s:.1f}')}")
            return
        expositions = {
            "all": t("network: every address"),
            "address": t("network: one address"),
            "link-local": t("link-local"),
            "loopback": t("this phone only (loopback)"),
        }
        liens = {
            "wifi": "Wi-Fi",
            "mobile": t("mobile data"),
            "vpn": "VPN",
            "tethering": t("tethering"),
            "ethernet": "Ethernet",
            "other": t("unknown network"),
        }

        def interface(socket):
            return mobile_app_ports.address_interface(socket.address, releve.interfaces)

        def exposition(socket):
            """La cellule Exposition : la classe d'exposure, suivie pour
            une adresse précise du genre et du nom de l'interface qui la
            porte quand les interfaces la nomment ; une adresse de lien
            local qu'aucune ne porte se dit d'une interface inconnue."""
            genre = mobile_app_ports.exposure(socket.address)
            cellule = expositions[genre]
            porteuse = interface(socket) if genre != "all" else None
            if porteuse is not None:
                cellule += f" · {liens[porteuse.kind]} ({porteuse.name})"
            elif genre == "link-local":
                cellule += f" · {t('unknown interface')}"
            return cellule

        paquets = releve.packages
        noms = releve.names
        changes = None
        if avant is not None and avant.source == releve.source:
            changes = mobile_app_ports.compare(avant, releve)
        apparus = (
            {id(s) for s in changes.opened + changes.appeared} if changes else set()
        )

        def uid(socket):
            return "?" if socket.uid is None else str(socket.uid)

        adresse = self._mobile_app_ports_endpoint

        def marquer(lignes, sockets):
            """Les lignes du tableau, précédées d'une colonne « + » quand
            un de ses sockets est apparu."""
            if not any(id(s) in apparus for s in sockets):
                return lignes
            return [[""] + lignes[0]] + [
                ["+" if id(s) in apparus else ""] + ligne
                for s, ligne in zip(sockets, lignes[1:])
            ]

        distants = {
            "internet": "Internet",
            "local": t("local network"),
            "loopback": t("loopback"),
            None: "?",
        }

        def distant(socket):
            return mobile_app_ports.remote_network(socket, releve)

        self._mobile_app_ports_interfaces(releve)
        self._mobile_app_ports_summary(releve)
        self._mobile_app_ports_traffic(releve)
        ecoute = [s for s in releve.sockets if s.listening]
        connexions = [s for s in releve.sockets if not s.listening]
        if ecoute:
            print(f"  🔌 {t('Listening ports, exposed first:')}")
            lignes = [
                [
                    t("Proto"),
                    t("Local address"),
                    t("Exposure"),
                    t("Service"),
                    "UID",
                    t("App or process"),
                ]
            ]
            for s in ecoute:
                lignes.append(
                    [
                        s.proto,
                        adresse(s),
                        exposition(s),
                        mobile_app_ports.service(s) or "–",
                        uid(s),
                        self._mobile_app_ports_app(s, paquets, noms),
                    ]
                )
            for ligne in _colonnes(marquer(lignes, ecoute)):
                print(f"    {ligne}")
        else:
            print(f"  {t('No listening port.')}")
        print()
        if connexions:
            print(f"  🔗 {t('Established connections:')}")
            lignes = [
                [
                    t("Proto"),
                    t("Local address"),
                    t("Remote address"),
                    t("Remote network"),
                    t("Service"),
                    "UID",
                    t("App or process"),
                ]
            ]
            for s in connexions:
                lignes.append(
                    [
                        s.proto,
                        adresse(s),
                        s.remote,
                        distants[distant(s)],
                        mobile_app_ports.service(s) or "–",
                        uid(s),
                        self._mobile_app_ports_app(s, paquets, noms),
                    ]
                )
            for ligne in _colonnes(marquer(lignes, connexions)):
                print(f"    {ligne}")
        else:
            print(f"  {t('No established connection.')}")
        print()
        exposes = [s for s in ecoute if mobile_app_ports.exposed(s, releve.interfaces)]
        # Le lien local qu'exposed écarte, en deux groupes : celui d'un
        # réseau mobile ou d'un VPN, joignable du seul bout d'en face du
        # lien ; celui d'une interface non lue ou de genre inconnu, dont
        # rien ne dit si d'autres appareils partagent le lien.
        liens_locaux = [
            s
            for s in ecoute
            if mobile_app_ports.exposure(s.address) == "link-local"
            and not mobile_app_ports.exposed(s, releve.interfaces)
        ]
        liens_identifies = [
            s
            for s in liens_locaux
            if interface(s) is not None and interface(s).kind in ("mobile", "vpn")
        ]
        liens_inconnus = [s for s in liens_locaux if s not in liens_identifies]
        message = t(
            "{listening} listening, {exposed} exposed to the network, {established} established."
        )
        print(
            "  "
            + message.format(
                listening=len(ecoute),
                exposed=len(exposes),
                established=len(connexions),
            )
        )
        if connexions:
            hotes = {}
            for s in connexions:
                hotes[mobile_app_ports.remote_host(s)] = distant(s)
            genres = list(hotes.values())
            message = t(
                "Remote hosts: {internet} on the Internet, {local} on the local network, {loopback} on the loopback."
            )
            print(
                "  "
                + message.format(
                    internet=genres.count("internet"),
                    local=genres.count("local"),
                    loopback=genres.count("loopback"),
                )
            )
        if avant is not None:
            self._mobile_app_ports_changes(avant, releve, changes)
        if releve.unnamed:
            print(
                "  "
                + t(
                    "{count} socket(s) in a state the phone does not name: counted by app, left out of the port tables (u lists them)."
                ).format(count=len(releve.unnamed))
            )
        if exposes:
            print(
                f"  ⚠ {t('Exposed: other machines on the networks of the phone can try to connect to these ports.')}"
            )
        if any(mobile_app_ports.exposure(s.address) == "loopback" for s in ecoute):
            print(
                f"  {t('Loopback: reachable from this phone only, by any app on it allowed to use the network.')}"
            )
        if liens_identifies:
            print(
                f"  {t('Link-local on mobile data or a VPN: reachable only from the other end of that link, not from the Internet nor the Wi-Fi.')}"
            )
        if liens_inconnus:
            message = t(
                "Link-local on an interface the reading does not identify: {ports}, reachable only by the devices on that link, which may be shared."
            )
            ports = sorted({str(s.port) for s in liens_inconnus}, key=int)
            print(f"  {message.format(ports=', '.join(ports))}")
        operateur = sorted(
            {
                str(s.port)
                for s in liens_identifies
                if mobile_app_ports.owner(s.uid, paquets)[0] == "system"
                and interface(s).kind == "mobile"
            }
        )
        if operateur:
            message = t(
                "System sockets on the link-local address of mobile data: {ports} (operator: VoLTE/IMS calls, probably)."
            )
            print(f"  {message.format(ports=', '.join(operateur))}")
        if any(s.port == mobile_app_ports.ADB_TCP_PORT for s in exposes):
            print(
                f"  ⚠ {t('adb over TCP listens on port 5555: any computer on the same network can try to connect, until the phone restarts or USB debugging is turned off.')}"
            )
        privilegies = sorted(
            {
                str(s.port)
                for s in exposes
                if s.uid is not None
                and s.uid % mobile_app_ports.PER_USER_RANGE in (0, 1000)
            }
        )
        if privilegies:
            message = t(
                "Android's network security best practices: root and system processes should not expose listening sockets. Here: {ports}."
            )
            print(f"  ⚠ {message.format(ports=', '.join(privilegies))}")
        if paquets is None:
            print(
                f"  ⚠ {t('The package list could not be read: app uids stay numbers.')}"
            )
        if releve.processes is None:
            print(
                f"  ⚠ {t('No process reading: ps gave no process list; the system uids keep the names of the Android source.')}"
            )
        else:
            groupes = self._mobile_app_ports_uids(releve)
            if groupes:
                message = t(
                    "{uids} system or unknown uid(s) run {processes} process(es) (p lists them)."
                )
                print(
                    "  "
                    + message.format(
                        uids=len(groupes),
                        processes=sum(len(g.processes) for g in groupes),
                    )
                )
        if releve.traffic is None:
            print(
                f"  ⚠ {t('No traffic reading: dumpsys netstats gave no UID stats section.')}"
            )
        elif not mobile_app_ports.traffic_by_app(releve.traffic, paquets, noms=noms):
            print(
                f"  {t('No app traffic counted by Android since the phone started.')}"
            )
        if releve.interfaces is None:
            print(
                f"  ⚠ {t('No interface reading: ip listed no address; the local network is the private ranges only.')}"
            )
        if releve.connectivity is None:
            print(
                f"  ⚠ {t('dumpsys connectivity could not be read: the DNS servers and the default network stay unknown.')}"
            )
        sources = {
            "ss": " ".join(mobile_app_ports.SS_ARGS[1:]),
            "netstat": " ".join(mobile_app_ports.NETSTAT_ARGS[1:]),
            "proc": "/proc/net",
        }
        message = t("Read with {source}.")
        print(f"  {message.format(source=sources[releve.source])}")
        message = t(
            "Read on the phone in {ports} s for the ports, {packages} s for the packages, {traffic} s for the traffic, {network} s for the interfaces and {processes} s for the processes."
        )
        durees = {
            "ports": f"{releve.ports_s:.1f}",
            "packages": f"{releve.packages_s:.1f}",
            "traffic": f"{releve.traffic_s:.1f}",
            "network": f"{releve.network_s:.1f}",
            "processes": f"{releve.processes_s:.1f}",
        }
        print(f"  ⏱ {message.format(**durees)}")

    def _mobile_media_push(self):
        """Envoie des fichiers audio et vidéo de l'ordinateur dans un dossier
        d'album d'un appareil prêt : les fichiers et dossiers locaux
        (_mobile_media_push_sources ; mobile_media_push.collect reconnaît
        chaque fichier à ses octets), le dossier d'album du téléphone
        (_mobile_media_push_target), l'espace libre, puis une confirmation.
        Rend le nombre de fichiers envoyés, ou None quand rien ne part.

        Les noms déjà présents se relisent sur le téléphone juste avant
        l'envoi : `adb push` écrase sans rien dire un fichier du même nom,
        et seul un suffixe « (2) » garde les deux. Un nouvel album dont le
        nom, sans casse, est celui d'un dossier existant rejoint ce dossier
        sous son nom : FAT et FUSE n'en feraient qu'un. Ctrl+C pendant un
        envoi retire la copie partielle de ce fichier et s'arrête ; un envoi
        en échec la retire aussi, et le suivant part. Un dossier créé ici et
        resté vide est retiré.

        Tout nom venu du dehors, chemin local, dossier du téléphone ou nom
        envoyé, s'affiche par `affichable` : une séquence d'échappement
        dans un nom de fichier écrirait sinon dans le terminal."""
        adb = self._mobile_adb()
        if not adb:
            return None
        appareil = self._mobile_pick_ready(adb)
        if appareil is None:
            return None
        serial = appareil.serial
        chemins = self._mobile_media_push_sources()
        if not chemins:
            return None
        fichiers, refus = mobile_media_push.collect(chemins)
        for chemin, raison in refus:
            message = t("Left out: {name} ({reason})")
            motif = t(RAISONS_ENVOI[raison])
            print(f"  ⚠ {message.format(name=affichable(chemin), reason=motif)}")
        if not fichiers:
            print(f"  {t('No audio or video file to send.')}")
            return None
        total = sum(f.taille for f in fichiers)
        titre = t("{count} file(s) to send, {size}:")
        print(
            f"  {titre.format(count=len(fichiers), size=mobile_emulator.format_size(total))}"
        )
        for f in fichiers:
            taille = mobile_emulator.format_size(f.taille)
            print(f"    {affichable(f.nom)} ({taille})")
        cible = self._mobile_media_push_target(serial, adb)
        if cible is None:
            return None
        base, album, existe = cible
        dossier = f"{base}/{album}"
        if not all(c.isprintable() for c in dossier):
            # adb écrit lui-même le chemin distant dans le terminal pendant
            # l'envoi : un dossier au nom non imprimable n'est jamais une cible.
            message = t(
                "The folder {folder} holds a control character in its name: nothing sent."
            )
            print(f"  ⚠ {message.format(folder=affichable(dossier))}")
            return None
        libre = mobile_media_push.free_bytes(serial, dossier if existe else base, adb)
        if libre is None:
            print(
                f"  ⚠ {t('Free space unknown: adb stops cleanly if the phone fills up.')}"
            )
        else:
            message = t(
                "Free on the phone: {free}; needed: {needed} (512 MiB always left free)."
            )
            print(
                "  "
                + message.format(
                    free=mobile_emulator.format_size(libre),
                    needed=mobile_emulator.format_size(total),
                )
            )
            if total + mobile_media_push.RESERVE_BYTES > libre:
                print(f"  ⚠ {t('Not enough room on the phone: nothing sent.')}")
                return None
        invite = t("Send {count} file(s) to {folder}? [y/N] ")
        invite = invite.format(count=len(fichiers), folder=affichable(dossier))
        if not self._is_yes(input(invite)):
            return None
        if not existe and not mobile_media_push.mkdir(serial, dossier, adb):
            message = t("Cannot create {folder} on the phone.")
            print(f"  ⚠ {message.format(folder=affichable(dossier))}")
            return None
        lecture = mobile_media_push.list_dir(serial, dossier, adb)
        if lecture is None:
            message = t(
                "Cannot read {folder} on the phone: it does not exist, or adb refused."
            )
            print(f"  ⚠ {message.format(folder=affichable(dossier))}")
            return None
        sous_dossiers, pris = lecture
        pris |= {mobile_media_push.fold(d) for d in sous_dossiers}
        envoyes, annule = self._mobile_media_push_send(
            serial, adb, dossier, fichiers, pris
        )
        if envoyes and not annule:
            message = t("{count} file(s) sent to {folder}.")
            message = message.format(count=envoyes, folder=affichable(dossier))
            print(f"  ✓ {message}")
        if envoyes:
            print(
                f"  {t('In the app: Media › Rescan. The folder must lie in a library folder (or turn on « All phone media »).')}"
            )
        elif not existe:
            mobile_media_push.rmdir(serial, dossier, adb)
        return envoyes

    @staticmethod
    def _mobile_media_push_tui():
        """Vrai quand les navigateurs urwid peuvent s'ouvrir : urwid est
        installé, l'entrée et la sortie sont un terminal."""
        return (
            todo_file_browser is not None and sys.stdin.isatty() and sys.stdout.isatty()
        )

    def _mobile_media_push_sources(self):
        """Les chemins locaux à envoyer, ou None quand on annule.

        Au terminal, un PathPicker marque fichiers et dossiers ; il part du
        dossier où le dernier choix de cette session s'est fait, sinon du
        dossier personnel, et atténue ce qui n'a pas une extension de média.
        « t » dans le navigateur, urwid absent ou hors terminal : les
        chemins se tapent ou se glissent, découpés par shlex."""
        if self._mobile_media_push_tui():
            depart = getattr(self, "_media_push_depart", None)
            if not depart or not os.path.isdir(depart):
                depart = os.path.expanduser("~")
            choix = todo_file_browser.pick_paths(
                depart,
                accept=lambda nom: mobile_media_push.kind_of(nom) is not None,
                title=t("Files or folders to send to the phone"),
            )
            if choix is None:
                return None
            if choix.action == "paths":
                self._media_push_depart = choix.where
                return list(choix.value)
        reponse = input(
            t(
                "Files or folders to send (paths, drag and drop accepted), Enter to cancel: "
            )
        ).strip()
        if not reponse:
            return None
        try:
            return shlex.split(reponse)
        except ValueError:
            return [reponse]

    def _mobile_media_push_target(self, serial, adb):
        """(base, album, existe déjà) : le dossier d'album du téléphone,
        base/album, ou None quand on annule.

        Au terminal, un FolderPicker parcourt les dossiers du téléphone
        (mobile_media_push.PhoneBackend) à partir de BASE_DEFAULT. Le
        dossier choisi donne base = son parent et album = son nom ; un
        nouveau nom, validé par valid_folder, rejoint sans casse un dossier
        existant du même parent, sinon il se crée après la confirmation
        d'envoi, comme dans la saisie. « t » dans le navigateur, urwid
        absent ou hors terminal : _mobile_media_push_target_typed."""
        if self._mobile_media_push_tui():
            fond = mobile_media_push.PhoneBackend(
                serial,
                adb,
                unreadable=t(
                    "Cannot read {folder} on the phone: it does not exist, or adb refused."
                ),
            )
            refus = t(
                "Refused name: too long (240 bytes), a leading dot, or one of {characters}."
            )
            choix = todo_file_browser.pick_folder(
                mobile_media_push.BASE_DEFAULT,
                fond,
                title=t("Album folder on the phone"),
                new_folder=mobile_media_push.valid_folder,
                refused_name=refus.format(characters=CARACTERES_REFUSES),
            )
            if choix is None:
                return None
            if choix.action in ("folder", "new"):
                return self._mobile_media_push_picked(fond, choix)
        return self._mobile_media_push_target_typed(serial, adb)

    def _mobile_media_push_picked(self, fond, choix):
        """(base, album, existe) d'un Choice "folder" ou "new" du
        FolderPicker, ou None quand la base est refusée ou illisible."""
        if choix.action == "folder":
            base, album = posixpath.split(choix.value)
            existe = True
        else:
            base, album = choix.value
            existe = False
        if not album or not mobile_media_push.valid_base(base):
            print(
                f"  ⚠ {t('Refused folder: start with /sdcard/ or /storage/, no hidden or .. segment.')}"
            )
            return None
        if not existe:
            try:
                albums, _fichiers = fond.listing(base)
            except OSError as exc:
                print(f"  ⚠ {affichable(fond.unreadable(base, exc))}")
                return None
            album, existe = mobile_media_push.resolve_album(album, albums)
        return base, album, existe

    def _mobile_media_push_target_typed(self, serial, adb):
        """(base, album, existe) par les questions : le dossier des albums
        (BASE_DEFAULT sur Entrée), puis un album par son numéro ou un
        nouveau ; None quand on annule ou que la base ne se lit pas."""
        base = self._mobile_media_push_base()
        lecture = mobile_media_push.list_dir(serial, base, adb)
        if lecture is None:
            message = t(
                "Cannot read {folder} on the phone: it does not exist, or adb refused."
            )
            print(f"  ⚠ {message.format(folder=affichable(base))}")
            return None
        albums, _fichiers = lecture
        album, existe = self._mobile_media_push_album(base, albums)
        if album is None:
            return None
        return base, album, existe

    def _mobile_media_push_base(self):
        """Le dossier des albums sur le téléphone, BASE_DEFAULT sur Entrée ;
        un dossier refusé par valid_base fait reposer la question."""
        defaut = mobile_media_push.BASE_DEFAULT
        invite = t("Folder of the albums on the phone, Enter for {base}: ")
        while True:
            reponse = input(invite.format(base=defaut)).strip()
            base = reponse.rstrip("/") if reponse else defaut
            if mobile_media_push.valid_base(base):
                return base
            print(
                f"  ⚠ {t('Refused folder: start with /sdcard/ or /storage/, no hidden or .. segment.')}"
            )

    def _mobile_media_push_album(self, base, albums):
        """(nom de l'album, existe déjà) choisi parmi les dossiers `albums`
        de `base`, ou (None, False) sur Entrée. « n » demande le nom d'un
        nouvel album : un nom refusé par valid_folder se redemande, Entrée
        annule, et un nom égal sans casse à un dossier existant rend ce
        dossier, le nom exact d'abord."""
        print(f"  {t('Albums of {base}:').format(base=affichable(base))}")
        for i, nom in enumerate(albums, 1):
            print(f"    [{i}] {affichable(nom)}")
        while True:
            reponse = input(
                t("Album number, n for a new album, Enter to cancel: ")
            ).strip()
            if not reponse:
                return None, False
            if reponse.lower() == "n":
                break
            if (
                reponse.isascii()
                and reponse.isdigit()
                and 1 <= int(reponse) <= len(albums)
            ):
                return albums[int(reponse) - 1], True
            print(t("Unknown choice: {choice}").format(choice=reponse))
        while True:
            saisi = input(t("Name of the new album: "))
            if not saisi.strip():
                return None, False
            nom = mobile_media_push.valid_folder(saisi)
            if nom is not None:
                break
            message = t(
                "Refused name: too long (240 bytes), a leading dot, or one of {characters}."
            )
            print(f"  ⚠ {message.format(characters=CARACTERES_REFUSES)}")
        return mobile_media_push.resolve_album(nom, albums)

    @staticmethod
    def _mobile_media_push_partial_left(distant):
        """Nomme la copie partielle que `rm -f` n'a pas pu retirer."""
        message = t("Partial copy left on the phone, delete it by hand: {path}")
        print(f"  ⚠ {message.format(path=affichable(distant))}")

    def _mobile_media_push_send(self, serial, adb, dossier, fichiers, pris):
        """Envoie `fichiers` dans `dossier`, chacun sous un nom libre dans
        `pris` (les noms pliés du dossier, complétés à chaque envoi), puis
        l'annonce au scanner de médias. Rend (fichiers envoyés, annulé par
        Ctrl+C).

        Une copie interrompue par Ctrl+C ou en échec reste partielle sur le
        téléphone : elle est retirée par `rm -f`, puis Ctrl+C arrête la
        boucle là où un échec passe au fichier suivant. Un `rm` qui échoue
        à son tour (téléphone débranché, adb muet) fait afficher le chemin
        distant à effacer à la main : le balayage de la bibliothèque
        indexerait cette copie."""
        envoyes = 0
        for index, f in enumerate(fichiers, 1):
            nom = mobile_media_push.unique(f.nom, pris)
            if nom is None:
                message = t("Left out: {name} ({reason})")
                raison = t(RAISONS_ENVOI["name_taken"])
                message = message.format(name=affichable(f.nom), reason=raison)
                print(f"  ⚠ {message}")
                continue
            distant = f"{dossier}/{nom}"
            ligne = t("[{index}/{count}] {name} → {saved}")
            ligne = ligne.format(
                index=index,
                count=len(fichiers),
                name=affichable(f.nom),
                saved=affichable(nom),
            )
            print(f"  {ligne}")
            try:
                code = mobile_media_push.push(serial, f.chemin, distant, adb)
            except KeyboardInterrupt:
                retire = mobile_media_push.remove(serial, distant, adb)
                print()
                if retire:
                    message = t(
                        "Sending cancelled: {name} removed from the phone; {count} file(s) already sent stay."
                    )
                else:
                    message = t("Sending cancelled: {count} file(s) already sent stay.")
                message = message.format(name=affichable(nom), count=envoyes)
                print(f"  ⚠ {message}")
                if not retire:
                    self._mobile_media_push_partial_left(distant)
                return envoyes, True
            if code != 0:
                retire = mobile_media_push.remove(serial, distant, adb)
                if retire:
                    message = t(
                        "Sending failed: {name} (adb exit {code}); partial copy removed."
                    )
                else:
                    message = t("Sending failed: {name} (adb exit {code}).")
                print(f"  ⚠ {message.format(name=affichable(nom), code=code)}")
                if not retire:
                    self._mobile_media_push_partial_left(distant)
                continue
            pris.add(mobile_media_push.fold(nom))
            mobile_media_push.scan(serial, distant, adb)
            envoyes += 1
        return envoyes, False
