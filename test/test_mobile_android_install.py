#!/usr/bin/env python3
# © 2026 TechnoLibre (http://www.technolibre.ca)
# License AGPL-3.0 or later (http://www.gnu.org/licenses/agpl)

"""L'installation Android de l'application mobile.

`mobile/erplibre_home_mobile/install-android.sh` pose le JDK, les outils en
ligne de commande, la plateforme, les build-tools et le NDK, et désigne le SDK
et le JDK (`--print-sdk-root`, `--print-java-home`).
`script/mobile/lib_android_sdk.sh` lui pose la question avant une compilation.

Rien n'est téléchargé ni installé : le script tourne dans une application
inventée, avec un HOME, un dossier de JDK et un PATH à lui. Le PATH ne porte
que des liens vers les outils de base et des faux : sudo exécute la suite en
la notant, apt-get et pacman « installent » un faux JDK 21 et les outils,
wget copie une archive de faux outils Android, sdkmanager note ses arguments,
git crée le dossier cloné. Chaque appel est noté dans un journal.
"""

import os
import select
import shutil
import stat
import subprocess
import tempfile
import unittest
import zipfile
from pathlib import Path

RACINE = Path(__file__).resolve().parent.parent
INSTALLATEUR = RACINE / "mobile" / "erplibre_home_mobile" / "install-android.sh"
NDK = "ndk;27.0.12077973"
DEBUT_BLOC = "# >>> ERPLibre Android (install-android.sh) >>>"

# Outils de base que le script emploie, liés depuis le système.
OUTILS = (
    "bash sh sed awk grep mktemp readlink dirname date cat mv rm mkdir touch"
    " head yes unzip cp"
).split()

FAUX_JAVAC = """#!/usr/bin/env bash
echo "javac 21.0.5"
"""

# Pose ce qu'une installation de paquets apporte : le JDK 21 et les outils.
FAUX_GESTIONNAIRE = """#!/usr/bin/env bash
echo "{nom} $*" >> "${{FAUX_JOURNAL}}"
case " $* " in
  *" install "*|*" -S "*)
    mkdir -p "${{JVM_DIR}}/java-21-openjdk/bin"
    cp "${{FAUX_DIR}}/javac" "${{JVM_DIR}}/java-21-openjdk/bin/javac"
    for outil in cmake g++ wget git; do
      cp "${{FAUX_DIR}}/$outil" "${{FAUX_BIN}}/$outil"
    done
    ;;
esac
"""

FAUX_SUDO = """#!/usr/bin/env bash
echo "sudo $*" >> "${FAUX_JOURNAL}"
while [[ "$1" == *=* ]]; do export "$1"; shift; done
exec "$@"
"""

FAUX_WGET = """#!/usr/bin/env bash
echo "wget $*" >> "${FAUX_JOURNAL}"
while [[ $# -gt 0 ]]; do
  if [[ "$1" == "-O" ]]; then cp "${FAUX_DIR}/outils.zip" "$2"; shift; fi
  shift
done
"""

FAUX_GIT = """#!/usr/bin/env bash
echo "git $*" >> "${FAUX_JOURNAL}"
for dernier in "$@"; do :; done
mkdir -p "$dernier"
"""

FAUX_SIMPLE = """#!/usr/bin/env bash
echo "{nom} $*" >> "${{FAUX_JOURNAL}}"
"""

FAUX_SDKMANAGER = """#!/usr/bin/env bash
echo "sdkmanager $*" >> "${FAUX_JOURNAL}"
# Lit quelques réponses, comme le vrai, puis rend la main : `yes` en amont
# s'arrête alors sur SIGPIPE.
case " $* " in *" --licenses "*) head -n 3 >/dev/null ;; esac
"""


def executable(chemin, texte):
    chemin.parent.mkdir(parents=True, exist_ok=True)
    chemin.write_text(texte)
    chemin.chmod(chemin.stat().st_mode | stat.S_IXUSR)


# Le dépôt mobile suit sa propre branche : un `repo sync` peut y ramener un
# installateur antérieur aux options que ces tests exercent.
INSTALLATEUR_ACTUEL = (
    INSTALLATEUR.is_file()
    and "--print-sdk-root" in INSTALLATEUR.read_text(errors="replace")
)


@unittest.skipUnless(INSTALLATEUR.is_file(), "dépôt mobile absent")
@unittest.skipUnless(
    INSTALLATEUR_ACTUEL, "install-android.sh du dépôt mobile antérieur"
)
@unittest.skipUnless(shutil.which("unzip"), "unzip absent")
class TestInstallateur(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.racine = Path(tmp.name)
        self.home = self.racine / "home"
        self.home.mkdir()
        self.jvm = self.racine / "jvm"
        self.jvm.mkdir()
        self.bin = self.racine / "bin"
        self.bin.mkdir()
        self.faux = self.racine / "faux"
        self.journal = self.racine / "journal"
        self.journal.touch()
        self.app = self.racine / "app"
        (self.app / "android" / "app").mkdir(parents=True)
        shutil.copy(INSTALLATEUR, self.app / "install-android.sh")
        (self.app / "android" / "variables.gradle").write_text(
            "ext {\n    minSdkVersion = 24\n    compileSdkVersion = 36\n}\n"
        )
        (self.app / "android" / "app" / "capacitor.build.gradle").write_text(
            "sourceCompatibility JavaVersion.VERSION_21\n"
        )
        executable(
            self.app / "android" / "tools" / "build-host-tools.sh",
            FAUX_SIMPLE.format(nom="build-host-tools"),
        )
        for outil in OUTILS:
            (self.bin / outil).symlink_to(shutil.which(outil))
        executable(self.bin / "sudo", FAUX_SUDO)
        executable(self.faux / "javac", FAUX_JAVAC)
        executable(self.faux / "wget", FAUX_WGET)
        executable(self.faux / "git", FAUX_GIT)
        for outil in ("cmake", "g++"):
            executable(self.faux / outil, FAUX_SIMPLE.format(nom=outil))
        with zipfile.ZipFile(self.faux / "outils.zip", "w") as archive:
            info = zipfile.ZipInfo("cmdline-tools/bin/sdkmanager")
            info.external_attr = 0o755 << 16
            archive.writestr(info, FAUX_SDKMANAGER)

    def _gestionnaire(self, nom):
        executable(self.bin / nom, FAUX_GESTIONNAIRE.format(nom=nom))

    def _outils_presents(self):
        """La machine a déjà le JDK 21 et les outils."""
        for outil in ("cmake", "g++", "wget", "git"):
            shutil.copy(self.faux / outil, self.bin / outil)
        executable(self.jvm / "java-21-openjdk" / "bin" / "javac", FAUX_JAVAC)

    def _lancer(self, *args, **env):
        environ = {
            "HOME": str(self.home),
            "PATH": str(self.bin),
            "JVM_DIR": str(self.jvm),
            "FAUX_JOURNAL": str(self.journal),
            "FAUX_DIR": str(self.faux),
            "FAUX_BIN": str(self.bin),
            **env,
        }
        return subprocess.run(
            ["bash", str(self.app / "install-android.sh"), *args],
            env=environ,
            capture_output=True,
            text=True,
            timeout=60,
        )

    def _appels(self):
        return self.journal.read_text().splitlines()

    def test_fresh_apt_host(self):
        """Sur une machine apt sans JDK : openjdk-21-jdk et les outils par
        sudo, les outils Android sous ~/Android/Sdk, la plateforme et les
        build-tools que variables.gradle demande, le NDK, les clones."""
        self._gestionnaire("apt-get")
        res = self._lancer()
        self.assertEqual(0, res.returncode, res.stdout + res.stderr)
        appels = "\n".join(self._appels())
        self.assertIn("openjdk-21-jdk cmake g++ unzip wget git", appels)
        self.assertIn("DPkg::Lock::Timeout=600", appels)
        sdk = self.home / "Android" / "Sdk"
        self.assertTrue(
            (sdk / "cmdline-tools" / "latest" / "bin" / "sdkmanager").is_file()
        )
        self.assertIn(f"--sdk_root={sdk} --licenses", appels)
        self.assertIn("platforms;android-36 build-tools;36.0.0", appels)
        self.assertIn(NDK, appels)
        self.assertIn("whisper.cpp.git", appels)
        self.assertIn("sentencepiece.git", appels)
        self.assertIn("build-host-tools", appels)
        self.assertTrue((self.app / "android/app/src/main/cpp/whisper").is_dir())

    def test_second_run_changes_nothing_twice(self):
        """Un second passage ne demande ni sudo ni téléchargement, et le
        bloc de ~/.bashrc reste unique."""
        self._gestionnaire("apt-get")
        self.assertEqual(0, self._lancer().returncode)
        self.journal.write_text("")
        res = self._lancer()
        self.assertEqual(0, res.returncode, res.stdout + res.stderr)
        appels = "\n".join(self._appels())
        self.assertNotIn("sudo", appels)
        self.assertNotIn("wget", appels)
        self.assertNotIn("git clone", appels)
        self.assertIn(NDK, appels)
        bashrc = (self.home / ".bashrc").read_text()
        self.assertEqual(1, bashrc.count(DEBUT_BLOC))

    def test_pacman_host(self):
        """Sur Arch : jdk21-openjdk, gcc, par pacman sans question."""
        self._gestionnaire("pacman")
        res = self._lancer()
        self.assertEqual(0, res.returncode, res.stdout + res.stderr)
        self.assertIn(
            "sudo pacman -S --needed --noconfirm jdk21-openjdk cmake gcc"
            " unzip wget git",
            self._appels(),
        )

    def test_dnf_host(self):
        self._gestionnaire("dnf")
        res = self._lancer()
        self.assertEqual(0, res.returncode, res.stdout + res.stderr)
        self.assertIn(
            "sudo dnf install -y java-21-openjdk-devel cmake gcc-c++ unzip wget git",
            self._appels(),
        )

    def test_zypper_host(self):
        self._gestionnaire("zypper")
        res = self._lancer()
        self.assertEqual(0, res.returncode, res.stdout + res.stderr)
        self.assertIn(
            "sudo zypper --non-interactive install --auto-agree-with-licenses"
            " java-21-openjdk-devel cmake gcc-c++ unzip wget git",
            self._appels(),
        )

    def test_apt_update_retries_only_a_held_lock(self):
        """Une source injoignable fait échouer `apt-get update` à chaque
        essai : il n'est tenté qu'une fois, et l'installation suit."""
        executable(
            self.bin / "apt-get",
            FAUX_GESTIONNAIRE.format(nom="apt-get").replace(
                'case " $* " in',
                'case " $* " in *" update "*) echo "E: source injoignable" >&2;'
                ' exit 100 ;; esac\ncase " $* " in',
                1,
            ),
        )
        res = self._lancer()
        self.assertEqual(0, res.returncode, res.stdout + res.stderr)
        mises_a_jour = [a for a in self._appels() if a.endswith("update -qq")]
        self.assertEqual(2, len(mises_a_jour), mises_a_jour)  # sudo + apt-get
        self.assertIn("E: source injoignable", res.stdout)

    def test_check_lists_what_is_missing_then_nothing(self):
        """--check nomme chaque pièce absente sans rien installer, puis ne
        dit plus rien après une installation."""
        res = self._lancer("--check")
        self.assertEqual(1, res.returncode)
        sdk = self.home / "Android" / "Sdk"
        for piece in (
            "JDK 21",
            f"{sdk}/platform-tools",
            f"{sdk}/platforms/android-36",
            f"{sdk}/build-tools/36.0.0",
            f"{sdk}/ndk/27.0.12077973",
            "whisper.cpp v1.9.6",
            "sentencepiece v0.2.3",
        ):
            self.assertIn(piece, res.stdout.splitlines(), piece)
        self.assertEqual([], self._appels())
        self._outils_presents()
        self.assertEqual(0, self._lancer().returncode)
        for chemin in (
            "platform-tools/adb",
            "platforms/android-36/",
            "build-tools/36.0.0/",
            "ndk/27.0.12077973/",
        ):
            cible = sdk / chemin
            if chemin.endswith("/"):
                cible.mkdir(parents=True)
            else:
                executable(cible, "#!/bin/sh\n")
        res = self._lancer("--check")
        self.assertEqual(0, res.returncode, res.stdout)
        self.assertEqual("", res.stdout)

    def test_ready_host_needs_no_sudo(self):
        self._outils_presents()
        res = self._lancer()
        self.assertEqual(0, res.returncode, res.stdout + res.stderr)
        self.assertFalse(any(a.startswith("sudo") for a in self._appels()))

    def test_no_package_manager_says_so(self):
        """Sans apt, pacman, dnf ni zypper et sans JDK : arrêt qui le dit."""
        res = self._lancer()
        self.assertNotEqual(0, res.returncode)
        self.assertIn("--no-system", res.stdout)

    def test_bashrc_block_keeps_the_rest_and_the_link(self):
        """Le bloc s'écrit entre ses deux marqueurs, à la place du
        précédent ; le reste du fichier reste, et un ~/.bashrc qui est un
        lien reste un lien."""
        self._outils_presents()
        vrai = self.racine / "dotfiles_bashrc"
        vrai.write_text("alias ll='ls -l'\n")
        (self.home / ".bashrc").symlink_to(vrai)
        for _ in range(2):
            self.assertEqual(0, self._lancer().returncode)
        self.assertTrue((self.home / ".bashrc").is_symlink())
        texte = vrai.read_text()
        self.assertTrue(texte.startswith("alias ll='ls -l'\n"))
        self.assertEqual(1, texte.count(DEBUT_BLOC))
        sdk = self.home / "Android" / "Sdk"
        self.assertIn(f'export ANDROID_HOME="{sdk}"', texte)
        self.assertIn(f'export JAVA_HOME="{self.jvm}/java-21-openjdk"', texte)

    def test_bashrc_begin_without_end_is_left_alone(self):
        """Sans marqueur de fin, la fin du bloc est inconnue : réécrire
        effacerait tout ce qui suit le marqueur de début."""
        self._outils_presents()
        texte = f"alias a=b\n{DEBUT_BLOC}\nexport X=1\nalias c=d\n"
        (self.home / ".bashrc").write_text(texte)
        res = self._lancer()
        self.assertEqual(0, res.returncode, res.stdout + res.stderr)
        self.assertEqual(texte, (self.home / ".bashrc").read_text())
        self.assertIn("left untouched", res.stdout)

    def test_no_bashrc_option(self):
        self._outils_presents()
        self.assertEqual(0, self._lancer("--no-bashrc").returncode)
        self.assertFalse((self.home / ".bashrc").exists())

    def test_print_sdk_root_order(self):
        """$ANDROID_HOME, $ANDROID_SDK_ROOT, ~/android d'une installation
        précédente, puis ~/Android/Sdk ; rien n'est installé. ANDROID_HOME
        passe devant : le bloc de ~/.bashrc exporte les deux, et un
        `ANDROID_HOME=… ./install-android.sh` doit l'emporter."""
        sortie = self._lancer("--print-sdk-root").stdout.strip()
        self.assertEqual(str(self.home / "Android" / "Sdk"), sortie)
        ancien = self.home / "android" / "cmdline-tools" / "latest" / "bin"
        executable(ancien / "sdkmanager", FAUX_SDKMANAGER)
        sortie = self._lancer("--print-sdk-root").stdout.strip()
        self.assertEqual(str(self.home / "android"), sortie)
        sortie = self._lancer("--print-sdk-root", ANDROID_SDK_ROOT="/r").stdout
        self.assertEqual("/r", sortie.strip())
        sortie = self._lancer(
            "--print-sdk-root", ANDROID_HOME="/h", ANDROID_SDK_ROOT="/r"
        ).stdout
        self.assertEqual("/h", sortie.strip())
        self.assertEqual([], self._appels())

    def test_print_java_home(self):
        """Le JDK de la version que capacitor.build.gradle demande, ou 1."""
        self.assertEqual(1, self._lancer("--print-java-home").returncode)
        executable(
            self.jvm / "java-17-openjdk" / "bin" / "javac",
            "#!/bin/sh\necho 'javac 17.0.9'\n",
        )
        self.assertEqual(1, self._lancer("--print-java-home").returncode)
        self._outils_presents()
        res = self._lancer("--print-java-home")
        self.assertEqual(0, res.returncode)
        self.assertEqual(str(self.jvm / "java-21-openjdk"), res.stdout.strip())

    def test_unknown_argument(self):
        res = self._lancer("--rien")
        self.assertEqual(2, res.returncode)
        self.assertEqual([], self._appels())


FAUX_INSTALLATEUR = """#!/usr/bin/env bash
# Faux install-android.sh : FAUX_MANQUE est ce que --check déclare absent
# (vide : tout est là), FAUX_JAVA le JDK de --print-java-home ; lancé sans
# option, il note l'installation et vide FAUX_ETAT, le fichier qui tient lieu
# de FAUX_MANQUE ensuite.
manque="${FAUX_MANQUE:-}"
[[ -f "${FAUX_ETAT:-/nonexistent}" ]] && manque="$(cat "${FAUX_ETAT}")"
case "${1:-}" in
  --print-sdk-root) echo "${FAUX_SDK}"; exit 0 ;;
  --print-java-home) [[ -n "${FAUX_JAVA:-}" ]] && echo "${FAUX_JAVA}"; [[ -n "${FAUX_JAVA:-}" ]]; exit ;;
  --check) [[ -z "${manque}" ]] && exit 0; printf '%s\\n' "${manque}"; exit 1 ;;
esac
echo "installe $*" >> "${FAUX_JOURNAL}"
[[ -n "${FAUX_ETAT:-}" ]] && : > "${FAUX_ETAT}"
exit 0
"""

ANCIEN_INSTALLATEUR = """#!/usr/bin/env bash
# install-android.sh d'avant les options : installe dès qu'on le lance.
echo installe >> "${FAUX_JOURNAL}"
"""


class TestGarde(unittest.TestCase):
    """script/mobile/lib_android_sdk.sh, sourcée comme compile_and_run.sh."""

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.racine = Path(tmp.name)
        self.app = self.racine / "app"
        self.app.mkdir()
        self.sdk = self.racine / "sdk"
        self.journal = self.racine / "journal"
        self.journal.touch()

    def _environ(self, **env):
        environ = {
            k: v
            for k, v in os.environ.items()
            if k not in ("ANDROID_HOME", "ANDROID_SDK_ROOT", "JAVA_HOME")
        }
        environ.update(
            HOME=str(self.racine),
            FAUX_JOURNAL=str(self.journal),
            FAUX_SDK=str(self.sdk),
            FAUX_JAVA="/jdk21",
            EL_NON_INTERACTIVE="",
            **env,
        )
        return environ

    def _au_terminal(self, reponse, **env):
        """La garde sur un pseudo-terminal, où `reponse` est tapée."""
        maitre, esclave = os.openpty()
        proc = subprocess.Popen(
            ["bash", "-c", self._script()],
            cwd=RACINE,
            env=self._environ(**env),
            stdin=esclave,
            stdout=esclave,
            stderr=esclave,
        )
        os.close(esclave)
        os.write(maitre, (reponse + "\n").encode())
        proc.wait(timeout=30)
        lu = b""
        while select.select([maitre], [], [], 0.2)[0]:
            try:
                morceau = os.read(maitre, 4096)
            except OSError:
                break
            if not morceau:
                break
            lu += morceau
        os.close(maitre)
        return lu.decode(errors="replace")

    def _script(self):
        return (
            ". ./script/install/lib_non_interactive.sh;"
            " . ./script/mobile/lib_android_sdk.sh;"
            f' el_android_ready "{self.app}"; rc=$?;'
            ' echo "rc=$rc ANDROID_HOME=${ANDROID_HOME:-} JAVA_HOME=${JAVA_HOME:-}"'
            ' "SDK_ROOT=${ANDROID_SDK_ROOT:-}"; echo "PATH=$PATH"'
        )

    def _garde(self, **env):
        script = self._script()
        return subprocess.run(
            ["bash", "-c", script],
            cwd=RACINE,
            env=self._environ(**env),
            stdin=subprocess.DEVNULL,
            capture_output=True,
            text=True,
            timeout=30,
        )

    def test_without_installer_nothing_is_checked(self):
        res = self._garde()
        self.assertIn("rc=0 ANDROID_HOME= JAVA_HOME=", res.stdout)

    def test_an_old_installer_without_sdk_stops_the_build(self):
        """Un installateur qui ignore --print-sdk-root installerait tout à
        l'appel : il n'est pas lancé. Sans SDK nulle part, la garde arrête
        la compilation en le disant, au lieu de laisser native-run échouer
        après le bundle web."""
        executable(self.app / "install-android.sh", ANCIEN_INSTALLATEUR)
        res = self._garde()
        self.assertIn("rc=1", res.stdout)
        self.assertIn("aucun SDK Android", res.stdout)
        self.assertIn("--print-sdk-root", res.stdout)
        self.assertEqual("", self.journal.read_text())

    def test_an_old_installer_with_an_sdk_exports_it(self):
        """Un SDK déjà posé suffit, sous ~/Android/Sdk ou sous l'ancien
        ~/android : ANDROID_HOME, ANDROID_SDK_ROOT et platform-tools sur le
        PATH sont exportés pour Gradle et native-run, et l'installateur
        antérieur n'est pas lancé."""
        executable(self.app / "install-android.sh", ANCIEN_INSTALLATEUR)
        for sdk in (self.racine / "android", self.racine / "Android" / "Sdk"):
            executable(sdk / "platform-tools" / "adb", "#!/bin/sh\n")
            res = self._garde()
            self.assertIn(f"rc=0 ANDROID_HOME={sdk} ", res.stdout)
            self.assertIn(f"SDK_ROOT={sdk}\n", res.stdout)
            self.assertIn(f":{sdk}/platform-tools\n", res.stdout)
        self.assertEqual("", self.journal.read_text())

    def test_the_stop_message_says_how_to_get_through(self):
        """Le message nomme ce qui annule un checkout fait à la main (le
        repo sync de l'installation) et la marche qui aboutit."""
        executable(self.app / "install-android.sh", ANCIEN_INSTALLATEUR)
        sortie = self._garde().stdout
        self.assertIn("repo sync", sortie)
        self.assertIn(f"'{self.app}/install-android.sh' && source ~/.bashrc", sortie)
        self.assertIn("./mobile/compile_and_run.sh", sortie)

    def test_ready_exports_what_the_installer_names(self):
        executable(self.app / "install-android.sh", FAUX_INSTALLATEUR)
        res = self._garde()
        self.assertIn(f"rc=0 ANDROID_HOME={self.sdk} JAVA_HOME=/jdk21", res.stdout)
        self.assertEqual("", self.journal.read_text())

    def test_missing_without_terminal_stops_and_names_the_command(self):
        """Chaque pièce que --check nomme est affichée, rien n'est lancé."""
        executable(self.app / "install-android.sh", FAUX_INSTALLATEUR)
        res = self._garde(FAUX_MANQUE="JDK 21\n/sdk/ndk/27.0.12077973")
        self.assertIn("rc=1", res.stdout)
        self.assertIn("    JDK 21\n", res.stdout)
        self.assertIn("    /sdk/ndk/27.0.12077973\n", res.stdout)
        self.assertIn(str(self.app / "install-android.sh"), res.stdout)
        self.assertEqual("", self.journal.read_text())

    def test_yes_at_the_terminal_installs_then_exports(self):
        executable(self.app / "install-android.sh", FAUX_INSTALLATEUR)
        etat = self.racine / "etat"
        etat.write_text("JDK 21")
        sortie = self._au_terminal("o", FAUX_ETAT=str(etat))
        self.assertEqual("installe \n", self.journal.read_text())
        self.assertIn(f"rc=0 ANDROID_HOME={self.sdk} JAVA_HOME=/jdk21", sortie)

    def test_enter_at_the_terminal_installs_nothing(self):
        executable(self.app / "install-android.sh", FAUX_INSTALLATEUR)
        sortie = self._au_terminal("", FAUX_MANQUE="JDK 21")
        self.assertEqual("", self.journal.read_text())
        self.assertIn("rc=1", sortie)


class TestAppelants(unittest.TestCase):
    """La garde passe avant tout le reste de la compilation, et
    l'installation ne lance pas un installateur antérieur."""

    def test_the_builds_call_the_guard_first(self):
        """Avant d'entrer dans l'application, et avant la garde des outils
        hôtes : sans SDK rien n'aboutit, et l'installateur les construit."""
        for nom in ("compile_and_run.sh", "compile_and_run_livereload.sh"):
            texte = (RACINE / "mobile" / nom).read_text()
            garde = texte.index('el_android_ready "${APP_DIR}" || exit 1')
            self.assertLess(
                texte.index(". ./script/mobile/lib_android_sdk.sh"), garde, nom
            )
            self.assertLess(garde, texte.index("el_host_tools_ready"), nom)
            self.assertLess(garde, texte.index('cd "${APP_DIR}"'), nom)

    def test_the_install_runs_only_a_current_installer(self):
        """Un installateur antérieur n'est pas lancé ; sans SDK existant,
        l'installation rend 1 au lieu de laisser la compilation échouer."""
        texte = (RACINE / "mobile" / "install_mobile_dev.sh").read_text()
        self.assertIn("el_android_installer ./mobile/erplibre_home_mobile", texte)
        self.assertNotIn("\n./mobile/erplibre_home_mobile/install-android.sh", texte)
        sans_sdk = texte[texte.index("el_android_legacy_message") :]
        self.assertLess(sans_sdk.index("exit 1"), sans_sdk.index("fi\n"))

    def test_the_build_waits_for_a_successful_install(self):
        texte = (RACINE / "mobile" / "install_and_run.sh").read_text()
        self.assertIn("./mobile/install_mobile_dev.sh || exit 1\n", texte)
        self.assertLess(
            texte.index("install_mobile_dev.sh"),
            texte.index("./mobile/compile_and_run.sh"),
        )


if __name__ == "__main__":
    unittest.main()
