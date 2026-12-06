#!/usr/bin/env python3
# © 2026 TechnoLibre (http://www.technolibre.ca)
# License AGPL-3.0 or later (http://www.gnu.org/licenses/agpl)
"""Menu Exécution › Mobile : les téléphones Android vus par adb.

Six sections : les appareils branchés ou connectés ; adb par Wi-Fi,
configuré par le câble ou appairé sans câble (Android 11+), ce qui libère
l'unique port USB du téléphone pour un Stream Deck en OTG ; les journaux du
téléphone, lus par USB ou par Wi-Fi, filtrés sur le Stream Deck ou sur
l'application ERPLibre Home, et copiés au fil de l'eau dans
`private/mobile/` sur demande ; la compilation de l'application, la même
que TODO › Run › Mobile, qui y choisit l'appareil où installer l'APK ; les
tests uiautomator de l'application, lancés depuis le PC sur le téléphone
choisi, et leur configuration écrite dans `private/mobile/` ; le rapport
des usages Gradle dépréciés du projet Android de l'application, chacun
avec son fichier et sa ligne, à lire avant de monter de version Gradle.

Chaque commande adb vient de mobile_adb, et chaque ligne de commande ou
lecture de configuration des tests de mobile_uia ; ni l'un ni l'autre ne
contient de phrase : ce fichier pose les questions, traduit et affiche.
Sans adb, chaque entrée qui touche un téléphone le dit et revient au menu.

Mixin de la classe TODO : ses méthodes vivent sur la même instance que
celles des autres fichiers, elles s'appellent donc par « self. ».
"""

import datetime
import os
import shlex
import sys

import click

from script.todo import mobile_adb, mobile_gradle, mobile_uia
from script.todo.todo_i18n import t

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
                    "Run every scenario (writes to the server)"
                )
            },
            {
                "prompt_description": t(
                    "Configure the tests (sync server, project)"
                )
            },
            {"prompt_description": t("List the scenarios")},
            {"section": t("Diagnostic")},
            {
                "prompt_description": t(
                    "Gradle deprecation warnings (before a Gradle upgrade)"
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
                self._mobile_uia_history()
            elif status == "8":
                self._mobile_uia_create_and_sync()
            elif status == "9":
                self._mobile_uia_stars()
            elif status == "10":
                self._mobile_uia_all()
            elif status == "11":
                self._mobile_uia_configure()
            elif status == "12":
                self._mobile_uia_list()
            elif status == "13":
                self._mobile_gradle_warnings()
            else:
                print(t("Command not found !"))

    def _mobile_adb(self):
        """Le chemin d'adb, ou None après avoir dit comment l'installer."""
        adb = mobile_adb.adb_path()
        if not adb:
            print(
                f"  ⚠ {t('adb is not installed: install the adb package of the distribution (adb or android-tools-adb), or the platform-tools of the Android SDK.')}"
            )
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

    def _ask_mobile_build_target(self):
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
        et la compilation ne part sans série que sur un oui."""
        adb = mobile_adb.adb_path()
        if not adb:
            print(
                f"  {t('adb is not installed: Capacitor will choose the target itself.')}"
            )
            return None, True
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
        if self._is_yes(
            input(
                t(
                    "Continue without a target? Capacitor will list its emulators (y/N): "
                )
            )
        ):
            return None, True
        print(t("Build cancelled."))
        return None, False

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
        print(
            f"  {t('TCP mode is lost when the phone restarts: run this entry again then.')}"
        )

    def _mobile_confirm_wifi(self, adb, hote_port):
        """Dit si `hote_port` est prêt par Wi-Fi ; rend vrai s'il l'est."""
        for a in mobile_adb.devices(adb):
            if a.serial == hote_port and a.pret:
                message = t(
                    "{device} is connected over Wi-Fi: the USB cable can be unplugged, the port is free for the Stream Deck."
                )
                print(f"  ✓ {message.format(device=hote_port)}")
                return True
        message = t(
            "{device} does not answer over Wi-Fi yet: list the devices again in a few seconds."
        )
        print(f"  ⚠ {message.format(device=hote_port)}")
        return False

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
        self._mobile_confirm_wifi(adb, cible)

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

    def _mobile_uia_all(self):
        self._mobile_uia_run([])

    def _mobile_uia_run(self, scenarios):
        """Lance run.py sur `scenarios` (tous si vide) et rend son code de
        sortie, ou None quand rien n'est lancé ou que Ctrl+C l'a arrêté.

        Le téléphone est le seul appareil prêt, sinon celui choisi par son
        numéro, UIA_SERIAL proposé par Entrée quand il est prêt ; sa série
        passe en --serial. Un scénario qui écrit sur le serveur montre
        d'abord le serveur configuré et ne part que sur un oui."""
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
        if mobile_uia.writes(scenarios) and not self._mobile_uia_confirm(
            config
        ):
            print(t("Tests cancelled."))
            return None
        commande = mobile_uia.argv(
            sys.executable, run, scenarios, serial=appareil.serial
        )
        code = self._mobile_uia_exec(commande)
        if code is not None:
            self._mobile_uia_report(code)
        return code

    def _mobile_uia_confirm(self, config):
        """Montre le serveur et le projet que les scénarios qui écrivent
        emploieront ; sans serveur, dit que leurs vérifications de synchro
        sont sautées (run.py les rend SKIP) et que rien n'est écrit sur un
        serveur. Vrai sur un oui, Entrée refuse."""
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
        return self._is_yes(input(t("Run them? (y/N): ")))

    def _mobile_uia_exec(self, commande):
        """Lance `commande` dans le dépôt de l'application, sortie affichée
        au fil de l'eau ; rend son code de sortie, ou None sur Ctrl+C.

        Ctrl+C atteint aussi run.py, du même groupe de processus au
        premier plan ; ici, il arrête l'attente, le dit et revient au menu
        Mobile au lieu de fermer le TODO."""
        dossier = shlex.quote(str(mobile_uia.app_dir(RACINE)))
        try:
            return self.execute.exec_command_live(
                f"cd {dossier} && {shlex.join(commande)}",
                source_erplibre=False,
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
        synchro et le projet, Entrée gardant la valeur actuelle et « - »
        la vidant, puis l'écrit par mobile_uia.write_file. Une variable
        d'environnement qui l'emporte sur une clé du fichier est nommée.
        Un fichier qui porte une ligne sans `=` n'est pas réécrit : run.py
        le refuse, chaque ligne fautive est nommée par son numéro."""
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
        for cle in (mobile_uia.SERVEUR, mobile_uia.PROJET, mobile_uia.SERIE):
            print(f"  {cle}={fichier.get(cle, '')}")
            if os.environ.get(cle):
                message = t(
                    "The environment variable {key} overrides this value."
                )
                print(f"    ⚠ {message.format(key=cle)}")
        serveur = self._mobile_uia_ask(
            t("Sync server URL, as the app sync panel shows it"),
            fichier.get(mobile_uia.SERVEUR, ""),
        )
        if serveur and not serveur.startswith(("http://", "https://")):
            print(
                f"  ⚠ {t('Expected a URL starting with http:// or https://: nothing saved.')}"
            )
            return
        projet = self._mobile_uia_ask(
            t("Project of the new task (optional)"),
            fichier.get(mobile_uia.PROJET, ""),
        )
        mobile_uia.write_file(
            RACINE,
            chemin,
            {mobile_uia.SERVEUR: serveur, mobile_uia.PROJET: projet},
        )
        print(f"  ✓ {t('Configuration saved:')} {chemin}")

    @staticmethod
    def _mobile_uia_ask(libelle, actuel):
        """La réponse à « libellé [actuel] » : Entrée garde `actuel`, « - »
        rend la chaîne vide."""
        invite = t("{label} [{current}], Enter keeps it, - clears it: ")
        reponse = input(invite.format(label=libelle, current=actuel)).strip()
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
