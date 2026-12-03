#!/usr/bin/env python3
# © 2026 TechnoLibre (http://www.technolibre.ca)
# License AGPL-3.0 or later (http://www.gnu.org/licenses/agpl)
"""Les options Arch Linux de l'installation, script/install/lib_arch_options.sh.

Rien de réel ne tourne : sudo, pacman, makepkg, yay, reflector, systemctl,
curl, git, id, uname, locale-gen et sysctl sont des scripts d'un dossier
temporaire, seuls sur le PATH avec les quelques commandes de base que la
bibliothèque appelle. Chacun note son appel dans un journal ; pacman et
systemctl gardent leur état (paquets posés, unités activées) dans des
fichiers. EL_ARCH_ROOT fait écrire /etc et lire /proc/swaps sous le même
dossier.

Ce qui est gardé : un second passage ne change rien ; makepkg ne tourne
jamais sous sudo ni en root ; un AUR injoignable n'arrête rien ; une
configuration zram présente n'est pas réécrite ; la mirrorlist d'avant
reflector est copiée avant d'être remplacée ; un bureau ou un gestionnaire
de fenêtres présent est gardé.
"""

import os
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

RACINE = Path(__file__).resolve().parents[1]
LIB = ". ./script/install/lib_arch_options.sh"

# Les commandes réelles que la bibliothèque appelle, liées dans le PATH
# du test : rien d'autre de l'hôte n'est visible, pas même un bureau.
COMMANDES_DE_BASE = (
    "bash sh env cat grep sed head tee mkdir dirname rm cp mktemp chmod touch"
).split()

STUBS = {
    "sudo": """#!/bin/sh
echo "sudo $*" >> "$EL_STUB_LOG"
EL_STUB_SUDO=1
export EL_STUB_SUDO
exec "$@"
""",
    "id": """#!/bin/sh
echo "${EL_STUB_UID:-1000}"
""",
    "uname": """#!/bin/sh
echo "${EL_STUB_ARCH:-x86_64}"
""",
    "pacman": """#!/bin/sh
etat="$EL_STUB_ETAT/paquets"
touch "$etat"
case "$1" in
  -Qi) grep -qx "$2" "$etat"; exit $? ;;
  -S)
    shift
    for p in "$@"; do
      case "$p" in -*) continue ;; esac
      if ! grep -qx "$p" "$etat"; then
        echo "$p" >> "$etat"
        echo "pacman install $p sudo=${EL_STUB_SUDO:-0}" >> "$EL_STUB_LOG"
      fi
    done
    ;;
esac
exit 0
""",
    "systemctl": """#!/bin/sh
etat="$EL_STUB_ETAT/unites"
touch "$etat"
case "$1" in
  is-enabled) grep -qx "$3" "$etat"; exit $? ;;
  enable)
    shift
    [ "$1" = "--now" ] && shift
    echo "$1" >> "$etat"
    echo "systemctl enable $* sudo=${EL_STUB_SUDO:-0}" >> "$EL_STUB_LOG"
    # Un gestionnaire de session activé devient display-manager.service.
    if [ "$1" = "gdm" ]; then
      mkdir -p "$EL_ARCH_ROOT/etc/systemd/system"
      touch "$EL_ARCH_ROOT/etc/systemd/system/display-manager.service"
    fi
    ;;
  *) echo "systemctl $*" >> "$EL_STUB_LOG" ;;
esac
exit 0
""",
    "curl": """#!/bin/sh
echo "curl $*" >> "$EL_STUB_LOG"
exit "${EL_STUB_CURL:-0}"
""",
    "git": """#!/bin/sh
echo "git $*" >> "$EL_STUB_LOG"
for dernier in "$@"; do :; done
mkdir -p "$dernier"
exit 0
""",
    # makepkg pose yay dans le dossier des faux, comme pacman le ferait.
    "makepkg": """#!/bin/sh
echo "makepkg $* sudo=${EL_STUB_SUDO:-0} uid=$(id -u)" >> "$EL_STUB_LOG"
if [ "${EL_STUB_SUDO:-0}" = "1" ] || [ "$(id -u)" = "0" ]; then
  exit 1
fi
printf '#!/bin/sh\\necho "yay $* sudo=${EL_STUB_SUDO:-0}" >> "$EL_STUB_LOG"\\n' \\
  > "$EL_STUB_BIN/yay"
chmod +x "$EL_STUB_BIN/yay"
""",
    "reflector": """#!/bin/sh
echo "reflector $*" >> "$EL_STUB_LOG"
while [ $# -gt 0 ]; do
  [ "$1" = "--save" ] && sortie="$2"
  shift
done
[ -n "$EL_STUB_REFLECTOR_VIDE" ] && exit 0
echo 'Server = https://miroir.example.invalid/$repo/os/$arch' > "$sortie"
""",
    "locale-gen": """#!/bin/sh
echo "locale-gen sudo=${EL_STUB_SUDO:-0}" >> "$EL_STUB_LOG"
""",
    "sysctl": """#!/bin/sh
echo "sysctl $*" >> "$EL_STUB_LOG"
""",
}

# Les lignes du journal qui changent la machine.
CHANGEMENTS = (
    "pacman install",
    "systemctl enable",
    "systemctl start",
    "systemctl daemon-reload",
    "makepkg",
    "reflector",
    "sudo tee",
    "sudo cp",
    "sudo sed",
    "locale-gen",
    "sysctl",
    "yay -S",
)

MIRRORLIST = "Server = https://origine.example.invalid/$repo/os/$arch\n"
AVANT_REFLECTOR = "pacman.d/mirrorlist.erplibre-avant-reflector"


class Banc(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.tmp = Path(tmp.name)
        self.bin = self.tmp / "bin"
        self.base = self.tmp / "base"
        self.etat = self.tmp / "etat"
        self.root = self.tmp / "root"
        for dossier in (self.bin, self.base, self.etat, self.root):
            dossier.mkdir()
        for nom, contenu in STUBS.items():
            chemin = self.bin / nom
            chemin.write_text(contenu, encoding="utf-8")
            chemin.chmod(0o755)
        for nom in COMMANDES_DE_BASE:
            reel = shutil.which(nom)
            self.assertIsNotNone(reel, nom)
            (self.base / nom).symlink_to(reel)
        self.journal = self.tmp / "journal"
        self.journal.touch()
        etc = self.root / "etc"
        (etc / "pacman.d").mkdir(parents=True)
        (etc / "pacman.d" / "mirrorlist").write_text(MIRRORLIST)
        (etc / "locale.gen").write_text("#en_US.UTF-8 UTF-8\n#fr_FR.UTF-8 UTF-8\n")
        (self.root / "proc").mkdir()
        (self.root / "proc" / "swaps").write_text(
            "Filename\tType\tSize\tUsed\tPriority\n"
        )
        self.env = {
            "PATH": f"{self.bin}:{self.base}",
            "HOME": str(self.tmp),
            "TMPDIR": str(self.tmp),
            "EL_ARCH_ROOT": str(self.root),
            "EL_STUB_LOG": str(self.journal),
            "EL_STUB_ETAT": str(self.etat),
            "EL_STUB_BIN": str(self.bin),
        }

    def lancer(self, script, **extra):
        """Source la bibliothèque, lance `script` ; rend (code, sortie,
        lignes du journal écrites par ce lancement)."""
        avant = self.journal.read_text().splitlines()
        fait = subprocess.run(
            ["bash", "-c", f"{LIB}; {script}"],
            cwd=RACINE,
            env={**self.env, **extra},
            capture_output=True,
            text=True,
            check=False,
        )
        apres = self.journal.read_text().splitlines()
        return fait.returncode, fait.stdout + fait.stderr, apres[len(avant) :]

    def changements(self, lignes):
        return [l for l in lignes if l.startswith(CHANGEMENTS)]

    def instantane(self):
        return {
            str(p.relative_to(self.root)): p.read_bytes()
            for p in sorted(self.root.rglob("*"))
            if p.is_file()
        }

    def etc(self, chemin):
        return self.root / "etc" / chemin


class TestIdempotence(Banc):
    TOUT = (
        "el_arch_mirrors France; el_arch_aur_helper; el_arch_zram;"
        " el_arch_comfort; el_arch_desktop"
    )

    def test_a_second_run_changes_nothing(self):
        code, sortie, premier = self.lancer(self.TOUT)
        self.assertEqual(code, 0, sortie)
        self.assertTrue(self.changements(premier))
        fichiers = self.instantane()
        code, sortie, second = self.lancer(self.TOUT)
        self.assertEqual(code, 0, sortie)
        self.assertEqual(self.changements(second), [], second)
        self.assertEqual(self.instantane(), fichiers)


class TestAur(Banc):
    def test_makepkg_runs_as_the_user_never_under_sudo(self):
        code, sortie, journal = self.lancer("el_arch_aur_helper")
        self.assertEqual(code, 0, sortie)
        makepkg = [l for l in journal if l.startswith("makepkg")]
        self.assertEqual(len(makepkg), 1, journal)
        self.assertIn("sudo=0 uid=1000", makepkg[0])
        self.assertNotIn("sudo makepkg", "\n".join(journal))
        self.assertIn("pacman install base-devel sudo=1", journal)

    def test_as_root_makepkg_is_never_called(self):
        code, sortie, journal = self.lancer("el_arch_aur_helper", EL_STUB_UID="0")
        self.assertEqual(code, 1)
        self.assertFalse(any(l.startswith("makepkg") for l in journal))
        self.assertIn("root", sortie)

    def test_unreachable_aur_is_not_fatal(self):
        code, sortie, journal = self.lancer(
            'el_arch_aur_helper; echo "rendu $?"; el_arch_comfort',
            EL_STUB_CURL="7",
        )
        self.assertEqual(code, 0, sortie)
        self.assertIn("rendu 1", sortie)
        self.assertFalse(any(l.startswith(("git", "makepkg")) for l in journal))
        # La suite tourne : l'option suivante est posée.
        self.assertIn("pacman install bash-completion sudo=1", journal)

    def test_aur_package_installed_by_yay_as_the_user(self):
        self.lancer("el_arch_aur_helper")
        code, sortie, journal = self.lancer("el_arch_aur_install wkhtmltopdf-bin")
        self.assertEqual(code, 0, sortie)
        self.assertEqual(
            [l for l in journal if l.startswith("yay")],
            ["yay -S --needed --noconfirm wkhtmltopdf-bin sudo=0"],
        )

    def test_aur_package_without_yay_is_skipped(self):
        code, _, journal = self.lancer("el_arch_aur_install wkhtmltopdf-bin")
        self.assertEqual(code, 1)
        self.assertEqual(self.changements(journal), [])


class TestZram(Banc):
    def test_config_and_sysctl_written(self):
        code, sortie, journal = self.lancer("el_arch_zram")
        self.assertEqual(code, 0, sortie)
        conf = self.etc("systemd/zram-generator.conf").read_text()
        self.assertIn("[zram0]", conf)
        self.assertIn("zram-size = min(ram / 4, 32768)", conf)
        self.assertIn("compression-algorithm = zstd", conf)
        self.assertIn(
            "vm.swappiness = 180",
            self.etc("sysctl.d/99-zram.conf").read_text(),
        )
        self.assertIn("systemctl start systemd-zram-setup@zram0.service", journal)

    def test_an_existing_config_is_never_overwritten(self):
        conf = self.etc("systemd/zram-generator.conf")
        conf.parent.mkdir(parents=True)
        conf.write_text("[zram0]\nzram-size = 2048\n")
        code, sortie, journal = self.lancer("el_arch_zram")
        self.assertEqual(code, 0, sortie)
        self.assertEqual(conf.read_text(), "[zram0]\nzram-size = 2048\n")
        self.assertFalse(any("zram-setup" in l for l in journal))

    def test_an_active_zram_from_another_tool_is_left_alone(self):
        (self.root / "proc" / "swaps").write_text(
            "Filename\tType\tSize\tUsed\tPriority\n"
            "/dev/zram0\tpartition\t4194300\t0\t100\n"
        )
        code, _, _ = self.lancer("el_arch_zram")
        self.assertEqual(code, 0)
        self.assertFalse(self.etc("systemd/zram-generator.conf").exists())
        self.assertFalse(self.etc("sysctl.d/99-zram.conf").exists())


class TestComfort(Banc):
    def test_packages_and_cache_timer(self):
        code, sortie, journal = self.lancer("el_arch_comfort")
        self.assertEqual(code, 0, sortie)
        self.assertIn("pacman install pacman-contrib sudo=1", journal)
        self.assertIn("systemctl enable paccache.timer sudo=1", journal)


class TestDesktop(Banc):
    def test_without_a_desktop_gnome_is_installed_and_gdm_enabled(self):
        code, sortie, journal = self.lancer("el_arch_desktop")
        self.assertEqual(code, 0, sortie)
        self.assertIn("pacman install gnome sudo=1", journal)
        # Activé pour le prochain démarrage, pas démarré.
        self.assertIn("systemctl enable gdm sudo=1", journal)
        self.assertIn("pacman install cups sudo=1", journal)

    def test_an_existing_desktop_is_kept(self):
        dm = self.etc("systemd/system/display-manager.service")
        dm.parent.mkdir(parents=True)
        dm.write_text("")
        code, sortie, journal = self.lancer("el_arch_desktop")
        self.assertEqual(code, 0, sortie)
        self.assertNotIn("pacman install gnome sudo=1", journal)
        self.assertNotIn("systemctl enable gdm sudo=1", journal)
        self.assertIn("pacman install noto-fonts sudo=1", journal)

    def assert_gnome_skipped(self, **extra):
        code, sortie, journal = self.lancer("el_arch_desktop", **extra)
        self.assertEqual(code, 0, sortie)
        self.assertIn("déjà là", sortie)
        self.assertNotIn("pacman install gnome sudo=1", journal)
        self.assertNotIn("systemctl enable gdm sudo=1", journal)

    def test_a_window_manager_alone_is_kept(self):
        for wm in ("i3", "sway", "bspwm", "niri", "openbox", "xfwm4"):
            with self.subTest(wm=wm):
                chemin = self.bin / wm
                chemin.write_text("#!/bin/sh\n")
                chemin.chmod(0o755)
                try:
                    self.assert_gnome_skipped()
                finally:
                    chemin.unlink()

    def test_xinitrc_means_startx_is_used(self):
        (self.tmp / ".xinitrc").write_text("exec i3\n")
        self.assert_gnome_skipped()

    def test_xorg_xinit_installed_means_startx_is_used(self):
        (self.etat / "paquets").write_text("xorg-xinit\n")
        self.assert_gnome_skipped()

    def test_language_written_only_when_unset(self):
        self.lancer("el_arch_desktop")
        self.assertEqual(self.etc("locale.conf").read_text(), "LANG=en_US.UTF-8\n")
        self.assertIn("\nen_US.UTF-8 UTF-8", "\n" + self.etc("locale.gen").read_text())
        self.assertFalse(self.etc("vconsole.conf").exists())

    def test_an_existing_language_and_keymap_are_kept(self):
        self.etc("locale.conf").write_text("LANG=fr_FR.UTF-8\n")
        self.etc("vconsole.conf").write_text("KEYMAP=fr\n")
        _, _, journal = self.lancer(
            "el_arch_desktop",
            EL_ARCH_LOCALE="de_DE.UTF-8",
            EL_ARCH_KEYMAP="de",
        )
        self.assertEqual(self.etc("locale.conf").read_text(), "LANG=fr_FR.UTF-8\n")
        self.assertEqual(self.etc("vconsole.conf").read_text(), "KEYMAP=fr\n")
        self.assertFalse(any(l.startswith("locale-gen") for l in journal))

    def test_keymap_written_only_when_given(self):
        self.lancer("el_arch_desktop", EL_ARCH_KEYMAP="fr")
        self.assertEqual(self.etc("vconsole.conf").read_text(), "KEYMAP=fr\n")


class TestMirrors(Banc):
    def test_previous_list_backed_up_then_replaced(self):
        code, sortie, _ = self.lancer("el_arch_mirrors France")
        self.assertEqual(code, 0, sortie)
        liste = self.etc("pacman.d/mirrorlist").read_text()
        self.assertTrue(liste.startswith("# ERPLibre reflector country: France\n"))
        self.assertIn("miroir.example.invalid", liste)
        self.assertEqual(
            self.etc(AVANT_REFLECTOR).read_text(),
            MIRRORLIST,
        )

    def test_another_country_keeps_the_first_backup(self):
        self.lancer("el_arch_mirrors France")
        self.lancer("el_arch_mirrors Germany")
        self.assertTrue(
            self.etc("pacman.d/mirrorlist")
            .read_text()
            .startswith("# ERPLibre reflector country: Germany\n")
        )
        self.assertEqual(
            self.etc(AVANT_REFLECTOR).read_text(),
            MIRRORLIST,
        )

    def test_without_country_the_mirrorlist_is_kept(self):
        code, _, journal = self.lancer('el_arch_mirrors ""')
        self.assertEqual(code, 0)
        self.assertIn("pacman install reflector sudo=1", journal)
        self.assertFalse(any(l.startswith("reflector") for l in journal))
        self.assertEqual(self.etc("pacman.d/mirrorlist").read_text(), MIRRORLIST)

    def test_no_mirror_found_keeps_the_mirrorlist(self):
        code, _, _ = self.lancer(
            "el_arch_mirrors Atlantide", EL_STUB_REFLECTOR_VIDE="1"
        )
        self.assertEqual(code, 1)
        self.assertEqual(self.etc("pacman.d/mirrorlist").read_text(), MIRRORLIST)
        self.assertFalse(self.etc(AVANT_REFLECTOR).exists())

    def test_arm_keeps_the_mirrorlist(self):
        code, _, journal = self.lancer("el_arch_mirrors France", EL_STUB_ARCH="aarch64")
        self.assertEqual(code, 1)
        self.assertFalse(any(l.startswith("reflector") for l in journal))
        self.assertEqual(self.etc("pacman.d/mirrorlist").read_text(), MIRRORLIST)


class TestChoixDesOptions(Banc):
    def test_option_membership(self):
        code, sortie, _ = self.lancer(
            "el_arch_option zram && echo zram;"
            " el_arch_option aur || echo sans-aur;"
            " el_arch_option comf || echo sans-comf",
            EL_ARCH_OPTIONS="mirrors,zram,comfort",
        )
        self.assertEqual(code, 0)
        self.assertEqual(sortie.split(), ["zram", "sans-aur", "sans-comf"])

    def test_unknown_values_are_named(self):
        code, sortie, _ = self.lancer(
            "el_arch_options_verifier", EL_ARCH_OPTIONS="zram,nvidia"
        )
        self.assertEqual(code, 1)
        self.assertIn("nvidia", sortie)
        self.assertNotIn(" zram ", sortie.split("connues")[0])

    def test_empty_options_select_nothing(self):
        code, sortie, _ = self.lancer(
            "el_arch_options_verifier && for o in aur zram comfort desktop"
            " mirrors; do el_arch_option $o && echo $o; done; true",
            EL_ARCH_OPTIONS="",
        )
        self.assertEqual((code, sortie), (0, ""))


class TestScriptArch(unittest.TestCase):
    """install_arch_linux.sh appelle chaque option sous sa garde."""

    def test_each_option_is_wired_behind_its_guard(self):
        script = (RACINE / "script/install/install_arch_linux.sh").read_text()
        self.assertIn(". ./script/install/lib_arch_options.sh", script)
        for option, fonction in (
            ("mirrors", 'el_arch_mirrors "${EL_ARCH_MIRROR_COUNTRY}"'),
            ("aur", "el_arch_aur_helper"),
            ("zram", "el_arch_zram"),
            ("comfort", "el_arch_comfort"),
            ("desktop", "el_arch_desktop"),
        ):
            garde = f"if el_arch_option {option}; then"
            self.assertIn(garde, script)
            self.assertIn(fonction, script.split(garde, 1)[1].split("fi", 1)[0])

    def test_mirrors_before_the_full_upgrade_which_reloads(self):
        """Les miroirs choisis servent dès la mise à jour complète, qui
        force alors le rechargement des bases ; aucun « -Sy » à part."""
        script = (RACINE / "script/install/install_arch_linux.sh").read_text()
        code = [l for l in script.splitlines() if not l.lstrip().startswith("#")]
        texte = "\n".join(code)
        ajout = texte.index("mirror.quantum5.ca")
        miroirs = texte.index('el_arch_mirrors "${EL_ARCH_MIRROR_COUNTRY}"')
        maj = texte.index('sudo pacman "${EL_ARCH_SYNC}" --noconfirm')
        self.assertLess(ajout, miroirs)
        self.assertLess(miroirs, maj)
        self.assertIn('EL_ARCH_SYNC="-Syyu"', texte[miroirs:maj])
        self.assertNotIn("-Syu", texte[maj:])
        self.assertFalse(
            any("pacman -Sy " in l or l.rstrip().endswith("pacman -Sy") for l in code)
        )

    def test_syntax(self):
        for nom in ("install_arch_linux.sh", "lib_arch_options.sh"):
            fait = subprocess.run(
                ["bash", "-n", str(RACINE / "script/install" / nom)],
                capture_output=True,
                text=True,
            )
            self.assertEqual(fait.returncode, 0, fait.stderr)


if __name__ == "__main__":
    unittest.main()
