#!/usr/bin/env python3
# © 2026 TechnoLibre (http://www.technolibre.ca)
# License AGPL-3.0 or later (http://www.gnu.org/licenses/agpl)
"""Guide de connexion SSH des VM QEMU et identité git injectée.

Ces fonctions sont PURES : elles rendent du texte. Les tester ne demande donc
ni VM ni réseau, alors qu'une erreur y coûte cher — un user-data invalide fait
rejeter TOUTE la configuration cloud-init, et la VM démarre sans utilisateur ni
clé SSH, donc inaccessible.
"""

import importlib.util
import io
import os
import unittest
from unittest import mock

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DEPLOY_QEMU = os.path.join(REPO, "script", "qemu", "deploy_qemu.py")

# script/qemu/ n'est pas un paquet : todo.py importe déjà ce fichier de cette
# façon (_qemu_import_module), le test fait pareil.
_spec = importlib.util.spec_from_file_location("deploy_qemu", DEPLOY_QEMU)
dq = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(dq)

try:
    import yaml
except ImportError:  # pragma: no cover - PyYAML absent du venv d'outils
    yaml = None

# Une combinaison par distribution du catalogue, dont les DEUX produits
# openSUSE : ils n'ont pas la même commande de mise à jour.
COMBOS = (
    ("ubuntu", "24.04", "amd64"),
    ("debian", "12", "s390x"),
    ("fedora", "44", "amd64"),
    ("almalinux", "9", "arm64"),
    ("rocky", "10", "amd64"),
    ("opensuse", "16.0", "amd64"),
    ("opensuse", "tumbleweed", "amd64"),
    ("arch", "latest", "amd64"),
    ("nixos", "26.05", "amd64"),
)

# Largeur d'un terminal standard. Au-delà, le guide se replie et devient
# illisible — c'est le seul défaut qui ne se voit qu'une fois la VM déployée.
TERM_WIDTH = 80


class TestMotdContent(unittest.TestCase):
    def test_each_distro_gets_its_package_manager(self):
        expected = {
            "ubuntu": "apt",
            "debian": "apt",
            "fedora": "dnf",
            "almalinux": "dnf",
            "rocky": "dnf",
            "opensuse": "zypper",
            "arch": "pacman",
            "nixos": "nix",
        }
        for distro, version, arch in COMBOS:
            motd = dq.build_motd(distro, version, arch)
            mgr = expected[distro]
            self.assertIn(f"Paquets — {mgr}", motd, distro)
            for other in set(expected.values()) - {mgr}:
                self.assertNotIn(f" {other} install", motd, distro)

    def test_leap_updates_with_up_and_tumbleweed_with_dup(self):
        """La distinction coûte cher à rater : « up » sur Tumbleweed laisse
        traîner des paquets retirés des dépôts."""
        leap = dq.build_motd("opensuse", "16.0", "amd64")
        rolling = dq.build_motd("opensuse", "tumbleweed", "amd64")
        self.assertIn("sudo zypper up", leap)
        self.assertNotIn("sudo zypper dup", leap)
        self.assertIn("sudo zypper dup", rolling)
        self.assertNotIn("sudo zypper up ", rolling)

    def test_pacman_never_suggests_a_bare_sy(self):
        motd = dq.build_motd("arch", "latest", "amd64")
        for line in motd.splitlines():
            self.assertNotIn("pacman -Sy ", line)
            self.assertNotIn("pacman -Sy\n", line)

    def test_header_names_the_distribution(self):
        self.assertIn("openSUSE Leap 16.0", dq.build_motd("opensuse", "16.0", "x"))
        self.assertIn(
            "openSUSE Tumbleweed", dq.build_motd("opensuse", "tumbleweed", "x")
        )
        # Rolling release : le numéro « latest » n'apprend rien.
        self.assertIn("Arch Linux ·", dq.build_motd("arch", "latest", "amd64"))


class TestMotdErplibreSection(unittest.TestCase):
    def test_absent_without_install_dir(self):
        """Une VM déployée sans ERPLibre ne doit pas annoncer un dépôt ni un
        service qui n'existent pas."""
        motd = dq.build_motd("ubuntu", "24.04", "amd64")
        self.assertNotIn("ERPLibre\n", motd.split("╯", 1)[1])
        self.assertNotIn("erplibre.service", motd)
        self.assertNotIn("make todo", motd)
        # En l'absence de section ERPLibre, les commandes de service doivent
        # apparaître dans le bloc système : sinon elles manqueraient partout.
        self.assertIn("systemctl status <service>", motd)
        self.assertIn("journalctl -u <service> -f", motd)

    def test_covers_what_an_operator_needs(self):
        motd = dq.build_motd(
            "ubuntu",
            "24.04",
            "amd64",
            "fr",
            "~/git/erplibre",
            "install_odoo_18",
            "vim",
        )
        for needed in (
            "cd ~/git/erplibre",  # aller au dépôt
            "make todo",  # menu ERPLibre
            "vim config.conf",  # éditer le serveur
            "sudo systemctl restart erplibre",  # redémarrer
            "systemctl status erplibre",  # inspecter
            "journalctl -u erplibre -f",  # inspecter
            "update_addons_all.sh <base>",  # mise à jour des modules
            "git pull && make install_odoo_18",  # mise à jour Odoo
            "http://<ip>:8069",  # interface web
        ):
            self.assertIn(needed, motd)

    def test_no_editor_names_no_command(self):
        """Sans éditeur connu, on nomme le fichier : « vi » n'est pas garanti
        sur toutes les images cloud, et un guide qui propose une commande
        absente est pire que muet."""
        motd = dq.build_motd("arch", "latest", "amd64", "fr", "/opt/erplibre")
        self.assertIn("config.conf", motd)
        self.assertNotIn("vi config.conf", motd)
        self.assertNotIn("nano config.conf", motd)

    def test_no_make_target_stops_at_git_pull(self):
        """Les profils sans Odoo (« ERPLibre seul », « mobile ») ne doivent pas
        se voir annoncer une cible make qui n'est pas la leur."""
        motd = dq.build_motd(
            "ubuntu", "24.04", "amd64", "fr", "~/git/erplibre", "", "vim"
        )
        self.assertIn("git pull", motd)
        self.assertNotIn("git pull && make", motd)


class TestMotdLayout(unittest.TestCase):
    def test_never_wider_than_a_standard_terminal(self):
        """Le guide ENTIER, outils et bureau compris.

        L'épreuve ne portait que sur le guide nu, et laissait donc passer ce
        qu'elle existait pour interdire : une VM équipée rendait 103 colonnes
        — le cadre débordait, le terminal repliait où il voulait, et
        l'alignement en deux colonnes, seule chose qui rend un guide lisible
        d'un coup d'œil, disparaissait.
        """
        outils = tuple(dq.TOOL_GUIDE)
        self.assertTrue(outils, "catalogue d'outils vide")
        for distro, version, arch in COMBOS:
            for lang in ("fr", "en"):
                for el_dir in ("", "~/git/erplibre", "/opt/erplibre"):
                    for equipee in (False, True):
                        motd = dq.build_motd(
                            distro,
                            version,
                            arch,
                            lang,
                            el_dir,
                            "install_odoo_18" if el_dir else "",
                            "vim" if el_dir else "",
                            desktop=equipee,
                            tools=outils if equipee else (),
                        )
                        for line in motd.splitlines():
                            self.assertLessEqual(
                                len(line),
                                TERM_WIDTH,
                                f"{distro} {version} {lang} {el_dir} "
                                f"outils={equipee} : {line}",
                            )

    def test_the_frame_is_never_narrower_than_what_it_frames(self):
        for distro, version, arch in COMBOS:
            motd = dq.build_motd(
                distro,
                version,
                arch,
                "fr",
                "~/git/erplibre",
                "install_odoo_18",
                "vim",
            )
            lines = motd.splitlines()
            frame = len(lines[0])
            self.assertTrue(lines[0].startswith("╭"))
            for line in lines:
                self.assertLessEqual(len(line), frame, f"{distro} : {line}")

    def test_no_tab_anywhere(self):
        """Une tabulation en tête de ligne est une erreur FATALE dans un
        scalaire bloc YAML : cloud-init rejette alors tout le user-data."""
        motd = dq.build_motd(
            "ubuntu",
            "24.04",
            "amd64",
            "fr",
            "~/git/erplibre",
            "install_odoo_18",
            "vim",
        )
        self.assertNotIn("\t", motd)

    def test_english_is_really_english(self):
        motd = dq.build_motd(
            "ubuntu",
            "24.04",
            "amd64",
            "en",
            "~/git/erplibre",
            "install_odoo_18",
            "vim",
        )
        self.assertIn("Packages — apt", motd)
        self.assertIn("upgrade the system", motd)
        self.assertNotIn("mettre à jour", motd)


class TestGitConfig(unittest.TestCase):
    def test_sections_and_values(self):
        cfg = dq.build_gitconfig("Ada Lovelace", "ada@example.org", "vim")
        self.assertIn("[user]", cfg)
        self.assertIn("name = Ada Lovelace", cfg)
        self.assertIn("email = ada@example.org", cfg)
        self.assertIn("[core]", cfg)
        self.assertIn("editor = vim", cfg)

    def test_indented_with_spaces_never_tabs(self):
        """git accepte les deux ; le scalaire bloc YAML qui transporte ce texte,
        non — une tabulation y fait rejeter tout le user-data."""
        self.assertNotIn("\t", dq.build_gitconfig("A", "a@b.c", "vim"))

    def test_empty_when_the_host_has_nothing_to_pass(self):
        self.assertEqual("", dq.build_gitconfig("", "", ""))

    def test_partial_identity_omits_the_missing_key(self):
        cfg = dq.build_gitconfig("Ada", "", "")
        self.assertIn("name = Ada", cfg)
        self.assertNotIn("email", cfg)
        self.assertNotIn("[core]", cfg)


class TestEditorResolution(unittest.TestCase):
    def test_known_editors_map_to_package_and_binary(self):
        self.assertEqual(("vim", "vim"), dq.EDITOR_PACKAGES["vi"])
        self.assertEqual(("neovim", "nvim"), dq.EDITOR_PACKAGES["nvim"])
        self.assertEqual(("nano", "nano"), dq.EDITOR_PACKAGES["nano"])

    def test_unknown_editor_is_ignored_not_guessed(self):
        """« code » n'est dans aucun dépôt de distribution : l'annoncer
        donnerait un core.editor qui fait échouer « git commit »."""
        self.assertNotIn("code", dq.EDITOR_PACKAGES)
        self.assertEqual(("", ""), dq.EDITOR_PACKAGES.get("code", ("", "")))

    def test_binary_drops_the_path_and_the_options(self):
        self.assertEqual("code", dq.editor_binary("/usr/bin/code --wait"))
        self.assertEqual("vim", dq.editor_binary("vim"))
        self.assertEqual("", dq.editor_binary("   "))


class TestWriteFilesBlock(unittest.TestCase):
    def _block(self):
        return dq.write_files_lines(
            [
                (
                    "/etc/motd",
                    "0644",
                    dq.build_motd("ubuntu", "24.04", "amd64"),
                    "",
                ),
                (
                    "/home/erplibre/.gitconfig",
                    "0644",
                    dq.build_gitconfig("Ada", "ada@example.org", "vim"),
                    "erplibre",
                ),
            ]
        )

    def test_permissions_are_quoted(self):
        """« permissions: 644 » non quoté est lu en DÉCIMAL et appliqué tel
        quel : 0o1204, soit le bit setuid, sans le moindre avertissement."""
        block = "\n".join(self._block())
        self.assertIn("permissions: '0644'", block)
        self.assertNotIn("permissions: 0644", block)

    def test_defer_only_for_owned_files(self):
        """write_files tourne AVANT la création des utilisateurs : sans
        « defer », le chown vers le compte de la VM échoue."""
        block = "\n".join(self._block())
        self.assertEqual(1, block.count("defer: true"))
        self.assertEqual(1, block.count("owner: erplibre:erplibre"))

    @unittest.skipIf(yaml is None, "PyYAML absent")
    def test_yaml_round_trip_is_byte_identical(self):
        """Le scalaire bloc doit rendre EXACTEMENT le texte d'origine : une
        indentation mal calculée passerait la validation en abîmant le fichier
        écrit dans la VM."""
        motd = dq.build_motd(
            "ubuntu",
            "24.04",
            "amd64",
            "fr",
            "~/git/erplibre",
            "install_odoo_18",
            "vim",
        )
        # « + "\n" » comme build_cloud_config, qui termine toujours le
        # document : sans ce saut final, un scalaire bloc en fin de flux perd sa
        # dernière fin de ligne.
        doc = "\n".join(dq.write_files_lines([("/etc/motd", "0644", motd, "")])) + "\n"
        self.assertEqual(motd, yaml.safe_load(doc)["write_files"][0]["content"])

    @unittest.skipIf(yaml is None, "PyYAML absent")
    def test_every_distro_produces_parsable_yaml(self):
        for distro, version, arch in COMBOS:
            motd = dq.build_motd(
                distro,
                version,
                arch,
                "fr",
                "~/git/erplibre",
                "install_odoo_18",
                "vim",
            )
            doc = (
                "\n".join(dq.write_files_lines([("/etc/motd", "0644", motd, "")]))
                + "\n"
            )
            self.assertEqual(
                motd, yaml.safe_load(doc)["write_files"][0]["content"], distro
            )


class TestGuideDelivery(unittest.TestCase):
    """Une VM à bureau ne reçoit PAS /etc/motd : GDM affiche le texte de
    pam_motd comme message PAM et retarde l'ouverture de session en proportion
    de sa longueur. Le guide passe alors par profile.d, pour ssh seulement."""

    GUIDE = "/etc/erplibre-login-guide"
    SNIPPET = "/etc/profile.d/erplibre-login-guide.sh"

    def _args(self, desktop):
        import argparse

        return argparse.Namespace(
            distro="arch",
            version="latest",
            arch="amd64",
            lang="en",
            erplibre_dir="~/git/erplibre",
            erplibre_make=False,
            desktop=desktop,
            no_git_identity=True,
            vm_tools="",
        )

    def _files(self, desktop):
        return {f[0]: f for f in dq.guide_files(self._args(desktop))}

    def test_server_keeps_etc_motd_only(self):
        files = self._files("")
        self.assertIn("/etc/motd", files)
        self.assertNotIn(self.GUIDE, files)
        self.assertNotIn(self.SNIPPET, files)

    def test_desktop_has_no_etc_motd(self):
        self.assertNotIn("/etc/motd", self._files("gnome"))

    def test_desktop_delivers_guide_and_snippet(self):
        files = self._files("gnome")
        self.assertEqual("0644", files[self.GUIDE][1])
        self.assertEqual("0644", files[self.SNIPPET][1])
        self.assertEqual("", files[self.GUIDE][3])
        self.assertEqual("", files[self.SNIPPET][3])

    def test_guide_text_is_what_etc_motd_would_hold(self):
        expected = dq.build_motd(
            "arch",
            "latest",
            "amd64",
            "en",
            "~/git/erplibre",
            False,
            "",
            "gnome",
            (),
        )
        self.assertEqual(expected, self._files("gnome")[self.GUIDE][2])

    def test_snippet_gates_on_interactive_ssh(self):
        snippet = self._files("gnome")[self.SNIPPET][2]
        self.assertIn("*i*", snippet)
        self.assertIn("SSH_CONNECTION", snippet)
        self.assertIn(self.GUIDE, snippet)
        self.assertNotRegex(snippet, r"\bexit\b")

    def test_snippet_status_is_zero_when_it_prints_nothing(self):
        import subprocess
        import tempfile

        snippet = self._files("gnome")[self.SNIPPET][2]
        with tempfile.TemporaryDirectory() as tmp:
            path = os.path.join(tmp, "snippet.sh")
            with open(path, "w") as fh:
                fh.write(snippet)
            for flags, env in (
                ("-c", {"PATH": os.environ["PATH"]}),
                ("-ic", {"PATH": os.environ["PATH"]}),
                ("-ic", {"PATH": os.environ["PATH"], "SSH_CONNECTION": "x"}),
            ):
                with self.subTest(flags=flags, ssh="SSH_CONNECTION" in env):
                    out = subprocess.run(
                        ["sh", flags, f". {path}; echo rc=$?"],
                        env=env,
                        capture_output=True,
                        text=True,
                    ).stdout
                    self.assertEqual("rc=0", out.strip().splitlines()[-1])

    def test_nixos_desktop_keeps_etc_motd(self):
        """Son sshd lit /etc/motd (PrintMotd), il n'a pas de pam_motd et son
        /etc/profile ne source pas profile.d : le guide ne s'y verrait pas."""
        args = self._args("gnome")
        args.distro = "nixos"
        files = {f[0] for f in dq.guide_files(args)}
        self.assertIn("/etc/motd", files)
        self.assertNotIn(self.GUIDE, files)
        self.assertNotIn(self.SNIPPET, files)

    def test_installer_maps_snippet_name_to_its_target_path(self):
        name = dq.installer_guide_name(self.SNIPPET)
        self.assertNotIn("/", name)
        self.assertNotEqual(name, dq.installer_guide_name(self.GUIDE))
        self.assertEqual("erplibre-etc-profile.d-erplibre-login-guide.sh", name)

    def test_late_command_copies_the_snippet_to_profile_d(self):
        args = dq.build_parser().parse_args(
            ["--distro", "debian", "--desktop", "gnome", "--hostname", "vm"]
        )
        pre = dq.build_preseed(args, "$6$x$y", [])
        name = dq.installer_guide_name(self.SNIPPET)
        self.assertIn(f"cp /{name} /target{self.SNIPPET}", pre)
        self.assertIn(f"chmod 0644 /target{self.SNIPPET}", pre)
        self.assertNotIn("/target/etc/motd", pre)


class TestInstallerGuideNames(unittest.TestCase):
    def test_names_are_flat(self):
        """Le cpio est déplié séquentiellement et ne crée pas les répertoires
        parents manquants : une entrée « erplibre/etc-motd » sans entrée
        « erplibre » ferait échouer le dépliage de l'initrd entier."""
        for path in ("/etc/motd", "/home/erplibre/.gitconfig"):
            name = dq.installer_guide_name(path)
            self.assertNotIn("/", name)
            self.assertTrue(name.startswith("erplibre-"))

    def test_two_paths_never_collide(self):
        self.assertNotEqual(
            dq.installer_guide_name("/etc/motd"),
            dq.installer_guide_name("/home/erplibre/.gitconfig"),
        )


class TestDesktopBlock(unittest.TestCase):
    """Le bloc « Bureau » : présent seulement là où un bureau existe.

    Un gestionnaire de connexion posé après que graphical.target est atteinte
    ne démarre pas seul, et la console reste en mode texte. La commande qui
    répare tient sur une ligne, encore faut-il la lire quelque part. Sur un
    serveur, elle ne mènerait à aucune unité : le bloc n'y apparaît pas.
    """

    def _motd(self, desktop):
        return dq.build_motd(
            "ubuntu",
            "26.04",
            "amd64",
            "fr",
            "~/git/erplibre",
            "install_odoo_18",
            "vim",
            desktop,
        )

    def test_a_server_gets_no_desktop_block(self):
        self.assertNotIn("Bureau", self._motd(False))

    def test_a_graphical_vm_gets_it(self):
        self.assertIn("Bureau", self._motd(True))

    def test_it_carries_the_command_that_repairs(self):
        """« restart » sur l'alias, et non « enable » seul : sur Debian et
        Ubuntu, l'unité n'a pas de WantedBy, et « enable » rend 0 sans rien
        démarrer."""
        motd = self._motd(True)
        self.assertIn("sudo systemctl restart display-manager", motd)
        self.assertIn("systemctl status display-manager", motd)

    def test_it_names_no_display_manager(self):
        """GDM, LightDM, SDDM, greetd… l'alias display-manager vaut pour
        toutes les saveurs, le guide n'en nomme aucun."""
        motd = self._motd(True)
        self.assertNotIn("gdm", motd)
        self.assertNotIn("lightdm", motd)

    def test_it_says_how_to_reach_the_desktop_remotely(self):
        """Sans genre d'accès, RDP 3389 à travers l'hôte libvirt, avec le
        compte de la VM : l'accès de GNOME, saveur par défaut."""
        for lang, compte in (("fr", "compte et mot de"), ("en", "user")):
            with self.subTest(lang=lang):
                motd = dq.build_motd("debian", "13", "amd64", lang, desktop=True)
                self.assertIn("ssh -L 3390:<ip>:3389 <hote-libvirt>", motd)
                self.assertIn("localhost:3390", motd)
                self.assertIn(compte, motd)
                self.assertNotIn("5901", motd)

    def _acces(self, distro, remote, lang="fr", desktop="xfce", version="latest"):
        motd = dq.build_motd(
            distro, version, "amd64", lang, desktop=desktop, remote=remote
        )
        # La glose se replie sur plusieurs lignes : on la relit d'un seul
        # tenant.
        return " ".join(motd.split())

    def test_each_remote_kind_announces_its_own_port(self):
        """Le tunnel suit le serveur posé : port local = port distant + 1,
        comme l'annonce de la commande d'installation."""
        cas = (
            ("fedora", "grd", "ssh -L 3390:<ip>:3389", "RDP"),
            ("fedora", "krdp", "ssh -L 3390:<ip>:3389", "RDP"),
            ("ubuntu", "x11", "ssh -L 3390:<ip>:3389", "RDP"),
            ("arch", "x11", "ssh -L 5902:<ip>:5901", "VNC"),
            ("arch", "wayvnc", "ssh -L 5901:<ip>:5900", "VNC"),
        )
        for distro, remote, tunnel, client in cas:
            with self.subTest(distro=distro, remote=remote):
                texte = self._acces(distro, remote)
                self.assertIn(tunnel, texte)
                self.assertIn(f"client {client}", texte)
                self.assertEqual(texte.count("ssh -L"), 1)

    def test_tigervnc_takes_the_vm_account(self):
        """TigerVNC sous Arch tourne en service, authentifié par PAM : aucun
        mot de passe VNC à poser, aucun serveur à lancer à la main."""
        texte = self._acces("arch", "x11")
        self.assertIn("compte et mot de passe de la VM", texte)
        self.assertNotIn("vncpasswd", texte)
        self.assertNotIn("vncserver :1", texte)

    def test_a_locked_session_is_announced_where_one_is_opened_at_boot(self):
        """KRdp et wayvnc servent une session ouverte au démarrage puis
        verrouillée ; xrdp et GNOME Remote Desktop ouvrent la leur."""
        for remote in ("krdp", "wayvnc"):
            with self.subTest(remote=remote):
                self.assertIn("verrouillée", self._acces("arch", remote))
                self.assertIn("locked", self._acces("arch", remote, lang="en"))
        for remote in ("grd", "x11"):
            with self.subTest(remote=remote):
                self.assertNotIn("verrouillée", self._acces("ubuntu", remote))

    def test_krdp_before_6_8_asks_for_tls_security(self):
        """KRdp 6.6 (NixOS 26.05) et 6.7 (EPEL 10) refusent NLA en
        authentification PAM ; la 6.8 de Fedora et d'Arch le mène."""
        for distro, version in (
            ("nixos", "26.05"),
            ("almalinux", "10"),
            ("rocky", "10"),
        ):
            with self.subTest(distro=distro):
                self.assertIn("pas NLA", self._acces(distro, "krdp", version=version))
        for distro, version in (("fedora", "44"), ("arch", "latest")):
            with self.subTest(distro=distro):
                self.assertNotIn("NLA", self._acces(distro, "krdp", version=version))

    def test_a_console_flavour_gets_no_tunnel(self):
        """COSMIC n'a aucun serveur : un tunnel y mènerait à un port fermé."""
        texte = self._acces("fedora", "console", desktop="cosmic")
        self.assertNotIn("ssh -L", texte)
        self.assertIn("console de l'hyperviseur", texte)

    def test_the_flavour_titles_the_block(self):
        self.assertIn("Bureau — plasma", self._acces("arch", "krdp", desktop="plasma"))
        self.assertIn("Desktop — i3", self._acces("arch", "x11", "en", "i3"))

    def test_every_remote_kind_fits_a_standard_terminal(self):
        for distro in ("ubuntu", "arch", "fedora", "nixos"):
            for remote in dq.DESKTOP_REMOTES:
                for lang in ("fr", "en"):
                    motd = dq.build_motd(
                        distro,
                        "latest",
                        "amd64",
                        lang,
                        "~/git/erplibre",
                        "install_odoo_18",
                        "vim",
                        desktop="hyprland",
                        tools=tuple(dq.TOOL_GUIDE),
                        remote=remote,
                    )
                    for line in motd.splitlines():
                        self.assertLessEqual(
                            len(line), TERM_WIDTH, f"{remote} {lang}: {line}"
                        )

    def test_it_stays_inside_the_frame(self):
        """Le guide est encadré : une ligne trop longue casse la boîte."""
        lines = self._motd(True).splitlines()
        width = max(len(line) for line in lines)
        border = [line for line in lines if line.startswith("╭")][0]
        self.assertEqual(len(border), width)

    def test_the_default_is_no_block(self):
        """Un appelant qui n'en sait rien n'annonce pas un bureau."""
        motd = dq.build_motd("ubuntu", "26.04", "amd64", "fr")
        self.assertNotIn("Bureau", motd)


class LeGuideNixosSeVoitEtDitVrai(unittest.TestCase):
    """Sur NixOS rien ne lisait /etc/motd — mesuré sur une VM installée :
    sshd en « printmotd no » et aucun pam_motd dans son PAM. Le fichier était
    écrit, complet, et personne ne le montrait. Le module le fait afficher ;
    ces tests gardent ce qu'il montre.
    """

    def _motd(self, distro="nixos", **kw):
        return dq.build_motd(distro, "26.05", "amd64", el_dir="~/git/erplibre", **kw)

    def test_the_file_that_gets_rewritten_is_named_as_such(self):
        """Le piège que ce bloc existe pour dire : « make install_os » repose
        /etc/nixos/erplibre.nix depuis le dépôt, et ce qu'on y avait ajouté
        disparaît sans un mot."""
        motd = self._motd()
        self.assertIn("/etc/nixos/erplibre.nix", motd)
        self.assertIn("make install_os", motd)

    def test_where_ones_own_declarations_survive(self):
        """Un guide qui nomme le piège sans nommer l'issue laisse l'opérateur
        devant un fichier qu'il n'ose plus toucher."""
        self.assertIn("/etc/nixos/configuration.nix", self._motd())

    def test_the_source_of_truth_is_the_repository(self):
        self.assertIn("conf/nixos/erplibre.nix", self._motd())

    def test_the_block_is_translated(self):
        for lang, attendu in (("fr", "déclaratif"), ("en", "declarative")):
            with self.subTest(lang=lang):
                self.assertIn(attendu, self._motd(lang=lang))

    def test_the_other_distributions_are_left_alone(self):
        """Rien de ceci ne veut dire quoi que ce soit ailleurs."""
        for distro in ("debian", "ubuntu", "fedora", "arch", "opensuse"):
            with self.subTest(distro=distro):
                self.assertNotIn("/etc/nixos/", self._motd(distro))

    def test_a_vm_without_erplibre_says_nothing_of_it(self):
        """Même règle que le bloc AUR : c'est l'installation qui pose le
        module dont ces lignes parlent."""
        nu = dq.build_motd("nixos", "26.05", "amd64")
        self.assertNotIn("conf/nixos/erplibre.nix", nu)

    def test_the_module_turns_the_display_on(self):
        """Écrire le guide sans rien pour le lire ne sert personne."""
        from pathlib import Path

        racine = Path(__file__).resolve().parent.parent
        module = (racine / "conf/nixos/erplibre.nix").read_text(encoding="utf-8")
        self.assertIn("services.openssh.settings.PrintMotd = true;", module)


class LeCheminDuDepotEstEntierDansLeGuide(unittest.TestCase):
    """Le guide est lu par quelqu'un qui vient d'entrer en ssh, donc posé
    dans son foyer, et qui va TAPER ce qu'il lit.

    « conf/nixos/erplibre.nix » était la seule ligne du bloc à n'être ni un
    chemin absolu ni une commande : depuis le foyer elle ne désigne rien, et
    la racine change avec le profil — ~/git/erplibre en développement,
    /opt/erplibre en production. Elle porte donc la racine, comme les autres
    blocs le font déjà pour les leurs.
    """

    def _lignes(self, el_dir="~/git/erplibre"):
        return dq.nixos_rows(el_dir)

    def test_the_checkout_path_is_complete(self):
        chemins = [c for c, _, _ in self._lignes() if "conf/nixos" in c]
        self.assertEqual(len(chemins), 1)
        self.assertTrue(chemins[0].startswith("~/git/erplibre/"), chemins[0])

    def test_the_root_follows_the_profile(self):
        """Écrire « ~/git/erplibre » en dur enverrait une machine de
        production chercher un dépôt qui n'y est pas."""
        chemins = [c for c, _, _ in self._lignes("/opt/erplibre") if "conf/nixos" in c]
        self.assertEqual(chemins, ["/opt/erplibre/conf/nixos/erplibre.nix"])

    def test_a_missing_root_falls_back_rather_than_breaking(self):
        """Un marqueur non substitué serait affiché tel quel."""
        rendu = "\n".join(c for c, _, _ in self._lignes(""))
        self.assertNotIn("{el_dir}", rendu)
        self.assertIn("~/git/erplibre/conf/nixos/erplibre.nix", rendu)

    def test_no_line_is_a_bare_relative_path(self):
        """La règle que la ligne fautive violait, sur TOUTES les lignes : ce
        qui n'est pas une commande est un chemin qu'on peut ouvrir d'où l'on
        est."""
        for cmd, _, _ in self._lignes():
            with self.subTest(cmd=cmd):
                if "/" not in cmd or " " in cmd:
                    continue  # une commande, pas un chemin
                self.assertTrue(
                    cmd.startswith(("/", "~/")),
                    f"{cmd} ne s'ouvre pas depuis le foyer",
                )


class LeGuideNixosDitCeQueNixosChange(unittest.TestCase):
    """Ce que le bloc ajoute, et qui ne se devine pas.

    Chaque ligne vaut sur une VM NixOS : « nixos-version » rend sa version,
    « --rollback » est dans le synopsis de nixos-rebuild, et « ls /bin » rend
    VIDE sur une machine où /bin/bash s'exécute.

    Aucune recherche de paquet n'y figure : « nix-env -qaP » ne rend rien sur
    cette image, dont le canal n'est pas peuplé, et « nix search » tire un
    canal entier. Un guide qui envoie taper une commande muette coûte plus
    qu'un guide qui se tait.
    """

    def _motd(self, **kw):
        return dq.build_motd("nixos", "26.05", "amd64", el_dir="~/git/erplibre", **kw)

    def test_the_safety_net_of_editing_is_named(self):
        """Une déclaration fautive se défait par une commande ; ailleurs elle
        laisse un système à réparer à la main."""
        self.assertIn("nixos-rebuild switch --rollback", self._motd())

    def test_the_version_is_reachable(self):
        self.assertIn("nixos-version", self._motd())

    def test_the_trap_of_an_empty_bin_is_told(self):
        """envfs résout un nom sans jamais énumérer : tout ce qui cherche par
        motif ne trouve rien, quand le nom exact marche."""
        motd = self._motd()
        self.assertIn("ls /bin", motd)
        self.assertIn("envfs", motd)

    def test_it_does_not_repeat_the_package_block(self):
        """nix-shell, « nixos-rebuild switch » nu et nix-collect-garbage sont
        déjà dans le bloc du gestionnaire de paquets. Les redire userait la
        seule chose que ce bloc a — dire ce qui n'est écrit nulle part."""
        commandes = [c for c, _, _ in dq.nixos_rows("~/git/erplibre")]
        for deja in (
            "nix-shell -p <paquet>",
            "sudo nixos-rebuild switch",
            "sudo nix-collect-garbage -d",
        ):
            with self.subTest(commande=deja):
                self.assertNotIn(deja, commandes)

    def test_both_languages_carry_every_line(self):
        """Un bloc à moitié traduit se voit tout de suite, et fait douter du
        reste."""
        for _, fr, en in dq.nixos_rows("~/git/erplibre"):
            with self.subTest(fr=fr):
                self.assertTrue(fr.strip())
                self.assertTrue(en.strip())
                self.assertNotEqual(fr, en)


class LesOutilsPosesSAnnoncent(unittest.TestCase):
    """Le guide ne disait rien des outils installés dans la VM : on entrait
    en ssh sans savoir que nix, PyCharm ou la forge étaient là, ni par quelle
    commande s'en servir.

    Ce qui est écrit doit être VRAI sur la machine : le lecteur va taper ces
    lignes, et une commande absente coûte plus qu'un guide muet.
    """

    def _motd(self, tools, **kw):
        return dq.build_motd(
            "ubuntu",
            "24.04",
            "amd64",
            el_dir="~/git/erplibre",
            tools=tools,
            **kw,
        )

    def test_the_extension_manager_is_the_one_installed(self):
        """Fedora n'empaquette pas « extension-manager » : sa liste pose
        gnome-extensions-app, et le guide doit nommer celle-là."""
        for distro, version, attendu, absent in (
            ("fedora", "44", "gnome-extensions-app", "extension-manager"),
            ("debian", "13", "extension-manager", "gnome-extensions-app"),
            ("ubuntu", "24.04", "extension-manager", "gnome-extensions-app"),
            ("arch", "latest", "extension-manager", "gnome-extensions-app"),
        ):
            with self.subTest(distro=distro):
                motd = dq.build_motd(
                    distro,
                    version,
                    "amd64",
                    el_dir="~/git/erplibre",
                    desktop=True,
                    tools=("gnome_ext",),
                )
                lignes = [ligne.split() for ligne in motd.splitlines()]
                commandes = {mots[0] for mots in lignes if mots}
                self.assertIn(attendu, commandes)
                self.assertNotIn(absent, commandes)
                self.assertNotIn("{ext_app}", motd)

    def test_only_what_was_installed_is_announced(self):
        motd = self._motd(("pycharm",))
        self.assertIn("PyCharm", motd)
        self.assertNotIn("nixos-anywhere", motd)
        self.assertNotIn("Forgejo", motd)

    def test_a_vm_without_tools_gains_nothing(self):
        """Le cas ordinaire ne doit pas gagner de bloc vide."""
        motd = self._motd(())
        for libelle, _lignes in dq.TOOL_GUIDE.values():
            with self.subTest(libelle=libelle):
                self.assertNotIn(libelle, motd)

    def test_the_checkout_root_is_substituted(self):
        """« {el_dir} » laissé tel quel ferait taper une accolade."""
        motd = self._motd(("pycharm",), el_make="install_odoo_18")
        self.assertIn("pycharm ~/git/erplibre", motd)
        self.assertNotIn("{el_dir}", motd)

    def test_nix_on_another_distribution_is_not_nixos(self):
        """L'outil pose nix en démon SUR une distribution ordinaire : il n'y a
        ni /etc/nixos ni nixos-rebuild, et reprendre les lignes du bloc NixOS
        enverrait chercher des commandes qui n'existent pas ici."""
        motd = self._motd(("nixanywhere",))
        self.assertIn("nix shell nixpkgs#", motd)
        self.assertNotIn("nixos-rebuild", motd)
        self.assertNotIn("/etc/nixos", motd)

    def test_the_deprecated_profile_verb_is_not_taught(self):
        """« nix profile install » est un alias déprécié depuis nix 2.30, et
        l'installateur amont sert une version postérieure : le proposer ferait
        répondre un avertissement à qui le tape."""
        motd = self._motd(("nixanywhere",))
        self.assertIn("nix profile add", motd)
        self.assertNotIn("nix profile install", motd)

    def test_every_key_exists_in_the_catalogue(self):
        """Une clé d'ici que le menu ne sait pas poser annoncerait un outil
        qui n'arrivera jamais."""
        import sys

        sys.argv = ["todo.py"]
        from script.todo.todo import TODO

        for cle in dq.TOOL_GUIDE:
            with self.subTest(cle=cle):
                self.assertIn(cle, TODO._QEMU_VM_TOOLS)

    def test_the_menu_hands_over_the_filtered_list(self):
        """La liste cochée vaut pour le parc ; celle-ci est filtrée par la
        machine. Android Studio n'existe qu'en x86_64 et PyCharm veut un
        bureau — les annoncer ailleurs enverrait chercher une commande qui ne
        sera jamais posée."""
        import sys

        sys.argv = ["todo.py"]
        from script.todo.todo import TODO

        todo = TODO.__new__(TODO)
        choisis = ("nixanywhere", "pycharm", "android")

        def parts(arch, desktop):
            p = todo._qemu_build_deploy_parts(
                "ubuntu",
                "24.04",
                arch,
                "vm",
                4096,
                2,
                "40G",
                None,
                "develop",
                desktop=desktop,
                vm_tools=choisis,
                dry_run=True,
            )
            return p[p.index("--vm-tools") + 1] if "--vm-tools" in p else ""

        self.assertEqual("nixanywhere,pycharm,android", parts("amd64", True))
        self.assertEqual("nixanywhere", parts("arm64", False))


class LaGloseSeReplieAuLieuDeDeborder(unittest.TestCase):
    """Ce qui arrive à une entrée trop longue pour 80 colonnes.

    Raccourcir les textes aurait tenu jusqu'au prochain outil ajouté ; c'est
    la MISE EN PAGE qui porte désormais la règle, et elle vaut pour ce qui
    n'est pas encore écrit.
    """

    def _lignes(self, cmd, glose, col=None):
        return dq._lignes_glose(cmd, glose, col if col else len(cmd) + 2)

    def test_a_short_entry_stays_on_one_line(self):
        """Replier ce qui tient serait une régression à soi seul."""
        lignes = self._lignes("make todo", "menu ERPLibre")
        self.assertEqual(len(lignes), 1)
        self.assertIn("make todo", lignes[0])
        self.assertIn("menu ERPLibre", lignes[0])

    def test_a_long_gloss_keeps_its_column(self):
        """La suite s'aligne sous la glose, pas sous la commande : c'est
        l'alignement qui fait lire un bloc d'un coup d'œil."""
        lignes = self._lignes("npm start", "a " * 40, col=20)
        self.assertGreater(len(lignes), 1)
        debut = lignes[0].index("a a")
        for suite in lignes[1:]:
            self.assertEqual(suite[:debut], " " * debut, suite)
            self.assertTrue(suite[debut:].strip())

    def test_a_command_that_leaves_no_room_pushes_the_gloss_under_it(self):
        """Au-delà d'un seuil, garder la colonne donnerait des bribes de
        trois mots. La glose passe sous sa commande et retrouve la largeur."""
        longue = "dbus-run-session -- gnome-extensions enable <uuid>"
        lignes = self._lignes(longue, "activer depuis ssh")
        self.assertEqual(lignes[0].strip(), longue)
        self.assertEqual(lignes[1], "      activer depuis ssh")

    def test_an_empty_gloss_yields_the_command_alone(self):
        """Une entrée sans glose ne doit pas rendre une ligne d'espaces."""
        lignes = self._lignes("hostname -I", "")
        self.assertEqual(lignes, ["    hostname -I"])

    def test_no_produced_line_exceeds_the_budget(self):
        """L'invariant, sur des entrées fabriquées bien pires que celles du
        catalogue : quoi qu'on lui donne, rien ne dépasse."""
        for cmd, glose in (
            ("a", "z " * 80),
            ("x" * 60, "y " * 40),
            ("x" * 70, "court"),
            ("court", ""),
        ):
            with self.subTest(cmd=cmd[:12]):
                for ligne in self._lignes(cmd, glose):
                    self.assertLessEqual(len(ligne), dq.MOTD_TEXT_WIDTH, ligne)

    def test_the_budget_leaves_room_for_the_frame(self):
        """build_motd ajoute quatre colonnes de cadre : un budget égal à la
        largeur ferait déborder le cadre de ce qu'il encadre."""
        self.assertEqual(dq.MOTD_TEXT_WIDTH, dq.MOTD_MAX_WIDTH - 4)
        self.assertEqual(dq.MOTD_MAX_WIDTH, TERM_WIDTH)


class TestDesktopFlag(unittest.TestCase):
    """« --desktop [SAVEUR] » : nu, il garde son sens d'avant, GNOME."""

    def _args(self, *opts):
        return dq.build_parser().parse_args(["--name", "vm", *opts])

    def test_bare_flag_means_gnome(self):
        self.assertEqual("gnome", self._args("--desktop").desktop)

    def test_a_flavour_is_kept(self):
        self.assertEqual("xfce", self._args("--desktop=xfce").desktop)

    def test_absent_means_a_server(self):
        args = self._args()
        self.assertFalse(args.desktop)
        self.assertEqual("", args.desktop_remote)

    def test_an_image_path_is_not_taken_for_a_flavour(self):
        """La forme séparée happerait le positionnel de l'image."""
        with mock.patch("sys.stderr", io.StringIO()):
            with self.assertRaises(SystemExit):
                self._args("--desktop", "/var/lib/img/debian.qcow2")

    def test_an_unknown_remote_kind_is_refused(self):
        with mock.patch("sys.stderr", io.StringIO()):
            with self.assertRaises(SystemExit):
                self._args("--desktop", "--desktop-remote", "spice")

    def test_the_guide_files_carry_the_flavour_block(self):
        args = self._args(
            "--desktop=hyprland",
            "--desktop-remote",
            "wayvnc",
            "--distro",
            "arch",
            "--no-git-identity",
        )
        args.lang = "en"
        # Une VM à bureau hors NixOS lit le guide par profile.d.
        fichiers = dict((f[0], f[2]) for f in dq.guide_files(args))
        guide = fichiers[dq.LOGIN_GUIDE_PATH]
        self.assertNotIn("/etc/motd", fichiers)
        self.assertIn("Desktop — hyprland", guide)
        self.assertIn("ssh -L 5901:<ip>:5900", guide)


@unittest.skipIf(yaml is None, "PyYAML absent")
class TestMcelogMasked(unittest.TestCase):
    """mcelog.service, qui échoue dans une VM faute de signalement « machine
    check » exploitable, est masqué par le runcmd : toujours sur la famille dnf, dont les bureaux
    l'apportent après le premier démarrage ; ailleurs si l'unité existe.

    L'élément de runcmd est EXÉCUTÉ par /bin/sh, comme cloud-init le fait,
    contre un faux systemctl qui note ses appels."""

    def _items(self, distro, version):
        args = dq.build_parser().parse_args(
            ["--distro", distro, "--version", version, "--hostname", "x"]
        )
        runcmd = yaml.safe_load(dq.build_cloud_config(args, None, []))["runcmd"]
        return [c for c in runcmd if "mcelog" in str(c)]

    def _run(self, item, unit_exists, systemctl_rc=0):
        import shutil
        import subprocess
        import tempfile

        with tempfile.TemporaryDirectory() as tmp:
            log = os.path.join(tmp, "log")
            sc = os.path.join(tmp, "systemctl")
            with open(sc, "w") as fh:
                fh.write(
                    "#!/bin/sh\n"
                    f'echo "$*" >> {log}\n'
                    'case "$1" in cat) '
                    f"{'exit 0' if unit_exists else 'exit 1'};; esac\n"
                    f"exit {systemctl_rc}\n"
                )
            os.chmod(sc, 0o755)
            res = subprocess.run(
                [shutil.which("sh"), "-c", item],
                env={"PATH": tmp},
                capture_output=True,
                text=True,
            )
            journal = open(log).read() if os.path.exists(log) else ""
        return res.returncode, journal

    def test_the_dnf_family_masks_before_the_unit_exists(self):
        for distro, version in (
            ("fedora", "44"),
            ("almalinux", "9"),
            ("almalinux", "10"),
            ("rocky", "10"),
        ):
            with self.subTest(distro=distro):
                (item,) = self._items(distro, version)
                rc, journal = self._run(item, unit_exists=False)
                self.assertEqual(0, rc)
                self.assertIn("mask mcelog.service", journal)
                self.assertIn("reset-failed mcelog.service", journal)

    def test_elsewhere_only_an_existing_unit_is_masked(self):
        for distro, version in (
            ("ubuntu", "26.04"),
            ("debian", "13"),
            ("opensuse", "16.0"),
            ("arch", "latest"),
        ):
            with self.subTest(distro=distro):
                (item,) = self._items(distro, version)
                rc, journal = self._run(item, unit_exists=False)
                self.assertEqual(0, rc)
                self.assertNotIn("mask", journal)
                rc, journal = self._run(item, unit_exists=True)
                self.assertEqual(0, rc)
                self.assertIn("mask mcelog.service", journal)

    def test_a_refusing_systemctl_never_fails_runcmd(self):
        (item,) = self._items("fedora", "44")
        rc, _ = self._run(item, unit_exists=True, systemctl_rc=1)
        self.assertEqual(0, rc)

    def test_nixos_gets_nothing(self):
        """/etc/systemd y est en lecture seule."""
        self.assertEqual([], self._items("nixos", "26.05"))


if __name__ == "__main__":
    unittest.main()
