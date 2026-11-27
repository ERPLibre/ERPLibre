#!/usr/bin/env python3
# © 2026 TechnoLibre (http://www.technolibre.ca)
# License AGPL-3.0 or later (http://www.gnu.org/licenses/agpl)
"""Le bloc qui installe le bureau d'une VM, exécuté contre de faux
gestionnaires de paquets.

Trois contrats se vérifient ici sans VM :

- le bloc rend NON NUL, sur une seule ligne claire, quand le bureau n'est pas
  là à la fin — un environnement dnf introuvable, ou un groupe qui réussit
  sans apporter le binaire du bureau, ne laissent pas croire à un bureau
  installé ;
- sur la famille RHEL, EPEL et CRB sont activés avant le bureau et xrdp ; un
  xrdp que même EPEL ne porte pas coûte un avertissement, pas le bureau ;
- un xrdp posé dans /usr/sbin, hors du PATH d'un utilisateur, est trouvé.

La saveur GNOME passe par le chemin de GNOME Remote Desktop tel que le bloc
l'exécute : sans grdctl dans le faux PATH, elle prend le repli xrdp. La
saveur Cinnamon couvre le chemin X11.

Le PATH ne contient QUE le répertoire des faux outils : un gnome-shell de
l'hôte qui exécute les tests ne doit pas répondre à la place de la VM. Les
chemins absolus que le bloc lit — /etc/os-release, /usr/sbin/xrdp,
/etc/pam.d/system-login, /etc/polkit-1 — sont remplacés par des chemins
du répertoire temporaire, pour la même raison.
"""

import pathlib
import shutil
import subprocess
import sys
import tempfile
import unittest

sys.argv = ["todo.py"]
from script.todo.todo import TODO  # noqa: E402

_FEDORA = 'ID=fedora\nVERSION_ID="42"\n'
_ALMA = 'ID="almalinux"\nID_LIKE="rhel centos fedora"\nVERSION_ID="10.1"\n'
_ALMA9 = 'ID="almalinux"\nID_LIKE="rhel centos fedora"\nVERSION_ID="9.6"\n'

# Faux dnf piloté par l'environnement :
#   DE_ENVS     environnements que « group install » sait installer
#   DE_NOSHELL  non vide : le groupe s'installe mais n'apporte pas le shell
#   XRDP_FROM   « base » : xrdp est dans les dépôts de base ; « epel » : il
#               faut epel-release d'abord ; vide : aucun dépôt ne le porte
_FAKE_DNF = r"""#!/bin/bash
echo "dnf $*" >> "$LOG"
case "$*" in
  *"group install"*)
    e="${@: -1}"
    for ok in $DE_ENVS; do
      if [ "$ok" = "$e" ]; then
        [ -n "$DE_NOSHELL" ] || { printf '#!/bin/sh\n' > "$BIN/$SHELL_BIN"; chmod +x "$BIN/$SHELL_BIN"; }
        exit 0
      fi
    done
    echo "No match for argument: $e"; exit 1;;
  *"install -y epel-release"*)
    touch "$BIN/.epel"; exit 0;;
  *"config-manager"*) exit 0;;
  *" install @"*)
    # Ligne de paquets d'une saveur (EL 9, Fedora) : le bureau est posé.
    [ -n "$DE_NOSHELL" ] || { printf '#!/bin/sh\n' > "$BIN/$SHELL_BIN"; chmod +x "$BIN/$SHELL_BIN"; }
    exit 0;;
  *"install -y xrdp"*)
    if [ "$XRDP_FROM" = base ] || { [ "$XRDP_FROM" = epel ] && [ -e "$BIN/.epel" ]; }; then
      printf '#!/bin/sh\n' > "$BIN/xrdp"; chmod +x "$BIN/xrdp"; exit 0
    fi
    echo "Error: Unable to find a match: xrdp"; exit 1;;
esac
exit 0
"""

_FAKE_APT = r"""#!/bin/bash
echo "apt-get $*" >> "$LOG"
case "$*" in
  *install*)
    [ -n "$DE_NOSHELL" ] || { printf '#!/bin/sh\n' > "$BIN/$SHELL_BIN"; chmod +x "$BIN/$SHELL_BIN"; }
    printf '#!/bin/sh\n' > "$BIN/xrdp"; chmod +x "$BIN/xrdp";;
esac
exit 0
"""


def _failures(stdout):
    """Lignes d'échec : « ✗ » de la sonde, « ❌ » de la cascade dnf."""
    return [ln for ln in stdout.splitlines() if "✗" in ln or "❌" in ln]


class _DesktopRun(unittest.TestCase):
    """Exécute le bloc du bureau avec « set -e », comme la commande distante."""

    flavour = "gnome"
    # Vides : la ligne par défaut de la saveur, ou la cascade de groupes.
    distro = ""
    version = ""

    def setUp(self):
        self.todo = TODO.__new__(TODO)
        self.cmd = self.todo._qemu_desktop_remote_cmd(
            self.flavour, "deb", distro=self.distro, version=self.version
        )
        self.tmp = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.bin = pathlib.Path(self.tmp) / "bin"
        self.bin.mkdir()
        self.log = pathlib.Path(self.tmp) / "calls.log"
        self.log.write_text("")
        for name, body in (
            # « sudo VAR=valeur commande » : l'affectation passe à
            # l'environnement, comme le fait le vrai sudo.
            (
                "sudo",
                "#!/bin/bash\n"
                'while [[ "$1" == *=* ]]; do export "$1"; shift; done\n'
                'exec "$@"\n',
            ),
            # Une unité xrdp n'existe que là où le faux dnf a posé xrdp :
            # le bloc reconnaît xrdp aussi à son unité.
            (
                "systemctl",
                '#!/bin/bash\necho "systemctl $*" >> "$LOG"\n'
                'case "$*" in "cat xrdp.service") '
                '[ -x "$BIN/xrdp" ] || exit 1;; esac\n',
            ),
            ("crb", '#!/bin/bash\necho "crb $*" >> "$LOG"\n'),
        ):
            self._tool(name, body)
        # Les seuls utilitaires externes que les branches dnf et apt et
        # l'accès distant appellent, en plus des faux. Ni grdctl, ni rm.
        for util in (
            "date",
            "sleep",
            "hostname",
            "awk",
            "cat",
            "touch",
            "grep",
            "cut",
            "mkdir",
            "dirname",
            "id",
            # Lecture du xserver-command de LightDM
            # (_qemu_greeter_no_blank_cmd).
            "sed",
            "tail",
        ):
            real = shutil.which(util)
            if real:
                (self.bin / util).symlink_to(real)

    def _tool(self, name, body):
        p = self.bin / name
        p.write_text(body)
        p.chmod(0o755)

    def run_block(self, os_release=_FEDORA, sbin_xrdp=None, **env):
        """sbin_xrdp : chemin qui tient lieu de /usr/sbin/xrdp ; par défaut,
        un chemin qui n'existe pas."""
        tmp = pathlib.Path(self.tmp)
        osr = tmp / "os-release"
        osr.write_text(os_release)
        sbin_xrdp = sbin_xrdp or tmp / "no-xrdp"
        script = "set -e; " + (
            self.cmd.replace("/etc/os-release", str(osr))
            .replace("/usr/sbin/xrdp", str(sbin_xrdp))
            .replace("/etc/pam.d/system-login", str(tmp / "no-pam"))
            .replace("/etc/polkit-1", str(tmp / "no-polkit"))
            # La configuration de LightDM de l'hôte ne doit ni être lue ni
            # recevoir le fichier du bloc.
            .replace("/usr/share/lightdm", str(tmp / "no-lightdm-share"))
            .replace("/etc/xdg/lightdm", str(tmp / "no-lightdm-xdg"))
            .replace("/etc/lightdm", str(tmp / "no-lightdm-etc"))
        )
        shell_bin = self.todo._QEMU_DESKTOP[self.flavour]["probe"]
        full_env = {
            "PATH": str(self.bin),
            "HOME": self.tmp,
            "LOG": str(self.log),
            "BIN": str(self.bin),
            "SHELL_BIN": shell_bin,
            "DE_ENVS": "",
            "DE_NOSHELL": "",
            "XRDP_FROM": "base",
        }
        full_env.update(env)
        res = subprocess.run(
            [shutil.which("bash"), "-c", script],
            capture_output=True,
            text=True,
            env=full_env,
            timeout=60,
        )
        return res, self.log.read_text()


class _DnfRun(_DesktopRun):
    """Le même banc, un faux dnf en plus : la VM est de la famille dnf."""

    def setUp(self):
        super().setUp()
        self._tool("dnf", _FAKE_DNF)


class TestTheBlockIsValidShell(unittest.TestCase):
    def setUp(self):
        self.todo = TODO.__new__(TODO)

    def _bash_n(self, script):
        res = subprocess.run(
            ["bash", "-n"], input=script, capture_output=True, text=True
        )
        self.assertEqual(0, res.returncode, res.stderr)

    def test_the_desktop_only_command_parses(self):
        """La commande du menu QEMU que le test long réutilise."""
        self._bash_n(self.todo._qemu_erplibre_remote_cmd(None, desktop="gnome"))

    def test_every_flavour_parses(self):
        for flavour in TODO._QEMU_DESKTOP:
            self._bash_n(self.todo._qemu_desktop_remote_cmd(flavour, "deb"))

    def test_every_flavour_names_its_probe(self):
        """La sonde est le binaire du bureau lui-même : un groupe de paquets
        peut réussir sans l'apporter."""
        self.assertEqual(
            {
                "gnome": "gnome-shell",
                "cinnamon": "cinnamon",
                "plasma": "plasmashell",
                "xfce": "xfce4-session",
                "cosmic": "cosmic-session",
                "hyprland": "Hyprland",
                "i3": "i3",
            },
            {k: d["probe"] for k, d in TODO._QEMU_DESKTOP.items()},
        )

    def test_every_xrdp_lookup_also_reads_sbin(self):
        """Chaque « command -v xrdp » du bloc a son pendant /usr/sbin."""
        for flavour in TODO._QEMU_DESKTOP:
            cmd = self.todo._qemu_desktop_remote_cmd(flavour, "deb")
            self.assertEqual(
                cmd.count("command -v xrdp"),
                cmd.count("[ -x /usr/sbin/xrdp ] || command -v xrdp"),
                flavour,
            )


class TestDnfDesktopFailsLoudly(_DnfRun):
    def test_the_fake_dnf_is_the_one_used(self):
        """Garde du banc : sans le faux dnf, ces tests ne prouvent rien."""
        _, calls = self.run_block(DE_ENVS="workstation-product-environment")
        self.assertIn("group install", calls)

    def test_no_environment_installs_means_non_zero(self):
        """Tous les environnements de la cascade échouent : le bloc
        s'arrête, il ne finit pas sur 0."""
        res, _ = self.run_block(DE_ENVS="")
        self.assertNotEqual(0, res.returncode, res.stdout)
        failures = _failures(res.stdout)
        self.assertEqual(1, len(failures), res.stdout)
        self.assertIn("GNOME", failures[0])

    def test_it_stops_before_the_remote_access(self):
        """Sans bureau, l'accès distant ne sert à rien : l'échec arrive tôt."""
        _, calls = self.run_block(DE_ENVS="")
        self.assertNotIn("gnome-remote-desktop", calls)
        self.assertNotIn("install -y xrdp", calls)
        self.assertNotIn("set-default graphical.target", calls)

    def test_a_group_without_the_shell_is_a_failure(self):
        """Le groupe dit avoir réussi, le binaire du bureau manque."""
        res, calls = self.run_block(
            DE_ENVS="workstation-product-environment", DE_NOSHELL="1"
        )
        self.assertNotEqual(0, res.returncode, res.stdout)
        failures = _failures(res.stdout)
        self.assertEqual(1, len(failures), res.stdout)
        self.assertIn("gnome-shell", failures[0])
        self.assertNotIn("set-default graphical.target", calls)
        self.assertNotIn("install -y xrdp", calls)

    def test_a_fedora_desktop_succeeds_without_epel(self):
        res, calls = self.run_block(DE_ENVS="workstation-product-environment")
        self.assertEqual(0, res.returncode, res.stdout + res.stderr)
        self.assertNotIn("epel-release", calls)
        self.assertNotIn("crb", calls)
        self.assertIn("install -y xrdp", calls)
        self.assertIn("set-default graphical.target", calls)
        self.assertIn("RDP 3389", res.stdout)


class TestDnfRemoteAccessOnRhelFamily(_DnfRun):
    def test_epel_comes_before_xrdp(self):
        """xrdp n'est pas dans les dépôts de base d'AlmaLinux ni de Rocky."""
        res, calls = self.run_block(
            _ALMA, DE_ENVS="graphical-server-environment", XRDP_FROM="epel"
        )
        self.assertEqual(0, res.returncode, res.stdout + res.stderr)
        self.assertIn("install -y epel-release", calls)
        self.assertLess(
            calls.index("install -y epel-release"),
            calls.index("install -y xrdp"),
        )
        self.assertIn("RDP 3389", res.stdout)

    def test_epel_comes_before_the_desktop(self):
        """EPEL et CRB précèdent toute installation de bureau : activés
        après, les paquets que porte EPEL ne seraient jamais disponibles."""
        _, calls = self.run_block(_ALMA, DE_ENVS="graphical-server-environment")
        self.assertLess(
            calls.index("install -y epel-release"),
            calls.index("group install"),
        )
        self.assertLess(calls.index("crb enable"), calls.index("group install"))

    def test_crb_is_looked_up_in_the_path(self):
        """Un chemin absolu contournerait le faux PATH du banc et lancerait
        le vrai « crb » d'un hôte de la famille RHEL."""
        self.assertIn("sudo crb enable", self.cmd)
        self.assertNotIn("/usr/bin/crb", self.cmd)

    def test_xrdp_nowhere_is_a_warning_not_a_failure(self):
        """EPEL ne porte pas xrdp pour toutes les versions : le bureau reste
        installé, et une ligne le dit."""
        res, calls = self.run_block(
            _ALMA, DE_ENVS="graphical-server-environment", XRDP_FROM=""
        )
        self.assertEqual(0, res.returncode, res.stdout + res.stderr)
        warnings = [ln for ln in res.stdout.splitlines() if "⚠" in ln and "xrdp" in ln]
        self.assertEqual(1, len(warnings), res.stdout)
        self.assertIn("set-default graphical.target", calls)
        self.assertNotIn("restart xrdp", calls)


class TestXrdpInSbin(_DnfRun):
    def test_xrdp_outside_the_path_is_still_enabled(self):
        """Debian et openSUSE posent xrdp dans /usr/sbin, hors du PATH d'un
        utilisateur : le bloc l'y cherche aussi."""
        sbin_xrdp = pathlib.Path(self.tmp) / "sbin-xrdp"
        sbin_xrdp.write_text("#!/bin/sh\n")
        sbin_xrdp.chmod(0o755)
        # Le faux dnf réussit sans poser de xrdp dans le PATH.
        self._tool(
            "dnf",
            _FAKE_DNF.replace(
                'echo "Error: Unable to find a match: xrdp"; exit 1',
                "exit 0",
            ),
        )
        res, calls = self.run_block(
            sbin_xrdp=sbin_xrdp,
            DE_ENVS="workstation-product-environment",
            XRDP_FROM="",
        )
        self.assertEqual(0, res.returncode, res.stdout + res.stderr)
        self.assertIn("RDP 3389", res.stdout)
        self.assertIn("restart xrdp", calls)


class TestAptDesktopProbe(_DesktopRun):
    def setUp(self):
        super().setUp()
        self._tool("apt-get", _FAKE_APT)

    def test_an_installed_desktop_succeeds(self):
        res, calls = self.run_block()
        self.assertEqual(0, res.returncode, res.stdout + res.stderr)
        self.assertIn("set-default graphical.target", calls)

    def test_an_install_without_the_shell_fails(self):
        res, calls = self.run_block(DE_NOSHELL="1")
        self.assertNotEqual(0, res.returncode, res.stdout)
        failures = _failures(res.stdout)
        self.assertEqual(1, len(failures), res.stdout)
        self.assertIn("gnome-shell", failures[0])
        self.assertNotIn("set-default graphical.target", calls)


class TestCinnamonProbe(_DnfRun):
    flavour = "cinnamon"

    def test_cinnamon_is_probed_by_its_own_binary(self):
        res, _ = self.run_block(DE_ENVS="cinnamon-desktop", DE_NOSHELL="1")
        self.assertNotEqual(0, res.returncode, res.stdout)
        self.assertIn("cinnamon", res.stdout)
        self.assertNotIn("gnome-shell", res.stdout)

    def test_an_installed_cinnamon_gets_xrdp(self):
        res, calls = self.run_block(_ALMA, DE_ENVS="cinnamon-desktop")
        self.assertEqual(0, res.returncode, res.stdout + res.stderr)
        self.assertLess(
            calls.index("install -y epel-release"),
            calls.index("group install"),
        )
        self.assertIn("restart xrdp", calls)

    def test_xrdp_nowhere_keeps_the_cinnamon_desktop(self):
        """Le chemin X11 suit la même règle : l'accès distant manquant est
        un avertissement."""
        res, calls = self.run_block(_ALMA, DE_ENVS="cinnamon-desktop", XRDP_FROM="")
        self.assertEqual(0, res.returncode, res.stdout + res.stderr)
        self.assertTrue(
            any("⚠" in ln and "xrdp" in ln for ln in res.stdout.splitlines()),
            res.stdout,
        )
        self.assertIn("set-default graphical.target", calls)


class TestEl9CinnamonLine(_DnfRun):
    """Le vrai chemin d'AlmaLinux 9 : Cinnamon y est une ligne de paquets
    d'EPEL, sans groupe comps."""

    flavour = "cinnamon"
    distro = "almalinux"
    version = "9"

    def test_epel_then_the_line_then_xrdp(self):
        res, calls = self.run_block(_ALMA9)
        self.assertEqual(0, res.returncode, res.stdout + res.stderr)
        self.assertLess(
            calls.index("install -y epel-release"),
            calls.index("install @base-x cinnamon"),
        )
        self.assertNotIn("group install", calls)
        self.assertIn("restart xrdp", calls)

    def test_a_line_without_the_binary_fails(self):
        res, calls = self.run_block(_ALMA9, DE_NOSHELL="1")
        self.assertNotEqual(0, res.returncode, res.stdout)
        failures = _failures(res.stdout)
        self.assertEqual(1, len(failures), res.stdout)
        self.assertIn("cinnamon", failures[0])
        self.assertNotIn("set-default graphical.target", calls)


class TestXfceProbe(_DnfRun):
    """Une saveur ajoutée après GNOME et Cinnamon tranche aussi par son
    propre binaire."""

    flavour = "xfce"
    distro = "fedora"
    version = "44"

    def test_xfce_without_its_session_fails(self):
        res, calls = self.run_block(DE_NOSHELL="1")
        self.assertNotEqual(0, res.returncode, res.stdout)
        failures = _failures(res.stdout)
        self.assertEqual(1, len(failures), res.stdout)
        self.assertIn("xfce4-session", failures[0])
        self.assertNotIn("set-default graphical.target", calls)

    def test_xfce_with_its_session_succeeds(self):
        res, calls = self.run_block()
        self.assertEqual(0, res.returncode, res.stdout + res.stderr)
        self.assertIn("set-default graphical.target", calls)


if __name__ == "__main__":
    unittest.main()
