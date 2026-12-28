#!/usr/bin/env python3
# © 2026 TechnoLibre (http://www.technolibre.ca)
# License AGPL-3.0 or later (http://www.gnu.org/licenses/agpl)

"""Soustraire UNE VM au cache : l'exception par adresse MAC.

Le détournement est transparent et vaut pour tout le pont. Une VM ne peut pas
s'y soustraire de l'intérieur, et lui retirer l'autorité ne la dispense de
rien : elle est interceptée quand même et échoue sur un certificat qu'elle ne
reconnaît pas. L'exception se pose donc sur l'HÔTE, et elle a besoin d'un
identifiant que la VM porte de façon stable.

D'où ce que ces tests tiennent. L'adresse MAC est choisie AVANT la création :
la lire après laisserait la fenêtre où cloud-init télécharge déjà. Une MAC
posée à la main l'emporte sur le tirage. Et l'exception l'emporte sur
l'autorité, qu'il serait absurde de faire approuver à une VM qui ne
rencontrera jamais le cache.
"""

import argparse
import io
import shutil
import sys
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from unittest import mock

RACINE = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(RACINE))

from script.qemu import deploy_qemu  # noqa: E402


class FauxRunner:
    """Retient les commandes. Rend ce qu'on lui a dit de rendre."""

    def __init__(self, reponses=None):
        self.commandes = []
        self.reponses = reponses or {}
        self.use_sudo = True
        self.dry_run = False

    @property
    def libvirt_sudo(self):
        """Comme Runner : sudo pour libvirt seulement s'il est permis."""
        return self.use_sudo

    def run(self, cmd, *, privileged=False, check=True, capture=False):
        self.commandes.append(list(cmd))
        for motif, reponse in self.reponses.items():
            if motif in " ".join(cmd):
                return reponse
        return (0, "") if capture else None


def args_neufs(**kw):
    base = dict(
        name="vm-essai",
        network="network=default,model=virtio",
        cache_bypass=True,
        cache_ca="",
        distro="arch",
        dry_run=False,
    )
    base.update(kw)
    return argparse.Namespace(**base)


class TestLaMACChoisie(unittest.TestCase):
    def test_une_mac_deja_demandee_lemporte(self):
        """Une MAC posée à la main sert une réservation DHCP : la remplacer
        casserait ce que l'appelant a réglé ailleurs."""
        reseau = "network=default,model=virtio,mac=52:54:00:de:ad:be"
        self.assertEqual(deploy_qemu.mac_du_network(reseau), "52:54:00:de:ad:be")
        self.assertEqual(
            deploy_qemu.network_avec_mac(reseau, "52:54:00:11:11:11"), reseau
        )

    def test_sans_mac_elle_est_ajoutee(self):
        reseau = deploy_qemu.network_avec_mac(
            "network=default,model=virtio", "52:54:00:11:22:33"
        )
        self.assertEqual(reseau, "network=default,model=virtio,mac=52:54:00:11:22:33")
        self.assertEqual(deploy_qemu.mac_du_network(reseau), "52:54:00:11:22:33")

    def test_la_mac_tiree_porte_le_prefixe_qemu(self):
        mac = deploy_qemu.mac_neuve(set())
        self.assertTrue(
            mac.startswith(deploy_qemu.MAC_PREFIXE),
            f"{mac} n'est pas une adresse QEMU",
        )
        self.assertEqual(len(mac.split(":")), 6)

    def test_une_mac_prise_nest_pas_retiree(self):
        """Libvirt refuse un doublon, mais à la création — après le
        téléchargement de l'image. Le refus doit venir avant."""
        prises = set()
        for _ in range(30):
            mac = deploy_qemu.mac_neuve(prises)
            self.assertNotIn(mac, prises)
            prises.add(mac)


class TestLExceptionEstPoseeAvant(unittest.TestCase):
    def test_la_mac_entre_dans_le_reseau_avant_la_creation(self):
        args = args_neufs()
        runner = FauxRunner({"is-active": (0, "")})
        with (
            mock.patch.object(deploy_qemu.os.path, "isfile", return_value=True),
            mock.patch.object(deploy_qemu.shutil, "which", return_value="/usr/bin/nft"),
            mock.patch.object(deploy_qemu, "macs_deja_prises", return_value=set()),
        ):
            mac = deploy_qemu.cache_bypass_apply(args, runner)
        self.assertTrue(mac, "aucune MAC retenue")
        self.assertIn(f"mac={mac}", args.network)
        pose = [c for c in runner.commandes if "--bypass-add" in " ".join(c)]
        self.assertTrue(pose, "l'exception n'a pas été posée")
        self.assertIn("nft -f -", " ".join(pose[0]))

    def test_le_message_du_binaire_suit_la_langue(self):
        """La commande passe par sudo, qui retire EL_LANG : sans l'option, le
        binaire répondrait en français à qui déploie en anglais."""
        args = args_neufs()
        args.lang = "en"
        runner = FauxRunner({"is-active": (0, "")})
        with (
            mock.patch.object(deploy_qemu.os.path, "isfile", return_value=True),
            mock.patch.object(deploy_qemu.shutil, "which", return_value="/usr/bin/nft"),
            mock.patch.object(deploy_qemu, "macs_deja_prises", return_value=set()),
        ):
            deploy_qemu.cache_bypass_apply(args, runner)
        pose = [c for c in runner.commandes if "--bypass-add" in " ".join(c)]
        self.assertIn("--lang en", " ".join(pose[0]))

    def test_sans_cache_installe_rien_nest_pose(self):
        """Exiger un cache pour pouvoir s'en passer n'aurait aucun sens :
        sans lui, rien n'intercepte."""
        args = args_neufs()
        runner = FauxRunner()
        with mock.patch.object(deploy_qemu.os.path, "isfile", return_value=False):
            self.assertEqual(deploy_qemu.cache_bypass_apply(args, runner), "")
        self.assertEqual(runner.commandes, [])
        self.assertNotIn("mac=", args.network)

    def test_service_arrete_rien_nest_pose(self):
        args = args_neufs()
        runner = FauxRunner({"is-active": (3, "")})
        with mock.patch.object(deploy_qemu.os.path, "isfile", return_value=True):
            self.assertEqual(deploy_qemu.cache_bypass_apply(args, runner), "")
        self.assertNotIn("mac=", args.network)

    def test_sans_la_demande_rien_ne_bouge(self):
        args = args_neufs(cache_bypass=False)
        runner = FauxRunner()
        self.assertEqual(deploy_qemu.cache_bypass_apply(args, runner), "")
        self.assertEqual(runner.commandes, [])

    def test_sans_nft_le_service_est_repose(self):
        """iptables n'a pas d'ensemble nommé : l'exception n'entre qu'en
        reposant la chaîne, et seul un redémarrage la repose."""
        args = args_neufs()
        runner = FauxRunner({"is-active": (0, "")})
        with (
            mock.patch.object(deploy_qemu.os.path, "isfile", return_value=True),
            mock.patch.object(deploy_qemu.shutil, "which", return_value=None),
            mock.patch.object(deploy_qemu, "macs_deja_prises", return_value=set()),
        ):
            deploy_qemu.cache_bypass_apply(args, runner)
        dit = [" ".join(c) for c in runner.commandes]
        self.assertTrue(
            any("systemctl" in c and "restart" in c for c in dit),
            f"le service n'est pas reposé : {dit}",
        )


class TestUnRefusArreteLeDeploiement(unittest.TestCase):
    """Une exception demandée et non posée laisserait la VM traverser le
    cache qu'on lui demandait d'éviter, sans que rien ne le dise ensuite."""

    def poser(self, args, code, nft="/usr/bin/nft"):
        runner = FauxRunner(
            {
                "is-active": (0, ""),
                "--bypass-add": (code, "exception refusée : motif\n"),
            }
        )
        with (
            mock.patch.object(deploy_qemu.os.path, "isfile", return_value=True),
            mock.patch.object(deploy_qemu.shutil, "which", return_value=nft),
            mock.patch.object(deploy_qemu, "macs_deja_prises", return_value=set()),
        ):
            return runner, deploy_qemu.cache_bypass_apply(args, runner)

    def test_un_refus_termine_le_programme(self):
        args = args_neufs()
        with self.assertRaises(SystemExit) as fin:
            self.poser(args, 1)
        message = str(fin.exception.code)
        self.assertIn("vm-essai", message)
        self.assertIn(deploy_qemu.mac_du_network(args.network), message)
        self.assertEqual(message.count("\n"), 0, "une seule ligne")

    def test_le_message_suit_la_langue(self):
        args = args_neufs()
        args.lang = "en"
        with self.assertRaises(SystemExit) as fin:
            self.poser(args, 1)
        self.assertIn("deployment stopped", str(fin.exception.code))

    def test_sans_nft_un_refus_ne_redemarre_pas_le_service(self):
        """Redémarrer reposerait les règles pour rien : le fichier n'a pas
        changé, et les téléchargements des autres VM seraient coupés."""
        args = args_neufs()
        runner = FauxRunner({"is-active": (0, ""), "--bypass-add": (1, "refus\n")})
        with (
            mock.patch.object(deploy_qemu.os.path, "isfile", return_value=True),
            mock.patch.object(deploy_qemu.shutil, "which", return_value=None),
            mock.patch.object(deploy_qemu, "macs_deja_prises", return_value=set()),
            self.assertRaises(SystemExit),
        ):
            deploy_qemu.cache_bypass_apply(args, runner)
        dit = [" ".join(c) for c in runner.commandes]
        self.assertFalse(any("restart" in c for c in dit), dit)

    def test_une_exception_posee_laisse_continuer(self):
        args = args_neufs()
        _, mac = self.poser(args, 0)
        self.assertTrue(mac)

    def test_la_pose_precede_la_creation(self):
        """L'arrêt ne vaut que s'il survient AVANT virt-install."""
        src = (RACINE / "script" / "qemu" / "deploy_qemu.py").read_text(
            encoding="utf-8"
        )
        appel = src.index("    cache_bypass_apply(args, runner)\n")
        self.assertLess(appel, src.index("    virt_install(args,"))


class TestUnRefusDefaitLeDisque(unittest.TestCase):
    """main() entier, chaque étape système remplacée par un faux, sauf la
    pose de l'exception : un refus survient une fois le disque et le seed
    écrits, et passe par l'annulation de `Defaire` comme tout échec."""

    def lancer(self, dossier, code_pose):
        """Rend (SystemExit levé ou None, commandes rm, faux virt_install)."""
        runner = FauxRunner(
            {
                "is-active": (0, ""),
                "--bypass-add": (code_pose, "exception refusée : motif\n"),
            }
        )
        virt = mock.Mock()
        isfile, which = deploy_qemu.os.path.isfile, deploy_qemu.shutil.which
        argv = [
            "deploy_qemu.py",
            "--distro",
            "debian",
            "--name",
            "vm-essai",
            "--disk-dir",
            str(dossier),
            "--seed-dir",
            str(dossier),
            "--no-verify",
            "--no-wait-ip",
            "--cache-bypass",
            str(dossier / "image.qcow2"),
        ]
        faux = {
            "Runner": lambda **_kw: runner,
            "ensure_tools": mock.Mock(),
            "preflight_firmware": mock.Mock(),
            "host_arch": lambda: "amd64",
            "image_candidates": lambda *a, **k: ["https://x.invalid/i"],
            "download_image": mock.Mock(),
            "verify_pinned_sha256": mock.Mock(),
            "image_en_cache": lambda _p: True,
            "resolve_password": lambda _a: "$6$faux",
            "load_ssh_keys": lambda _p: [],
            "prepare_disk": lambda _i, disk, *_a, **_k: disk.touch(),
            "build_cloud_config": lambda *a: "",
            "build_seed": lambda _c, _h, seed, *_a, **_k: seed.touch(),
            "osinfo_arg": lambda *a: "debian13",
            "ensure_network": mock.Mock(),
            "macs_deja_prises": lambda _r: set(),
            "virt_install": virt,
            "domaine_present": lambda *_a: False,
            "disk_space_refusal": lambda *a, **k: "",
            # --no-wait-ip lancerait le VRAI processus détaché de réservation,
            # qui écrit son journal dans le foyer de l'utilisateur.
            "ip_reserve_later": mock.Mock(),
        }
        with (
            mock.patch.object(sys, "argv", argv),
            mock.patch.multiple(deploy_qemu, **faux),
            # Seuls le binaire du cache et nft sont donnés présents.
            mock.patch.object(
                deploy_qemu.os.path,
                "isfile",
                side_effect=lambda p: p == deploy_qemu.CACHE_BIN or isfile(p),
            ),
            mock.patch.object(
                deploy_qemu.shutil,
                "which",
                side_effect=lambda n, *a, **k: (
                    "/usr/bin/nft" if n == "nft" else which(n, *a, **k)
                ),
            ),
            redirect_stdout(io.StringIO()),
            mock.patch("sys.stderr", io.StringIO()),
        ):
            try:
                deploy_qemu.main()
                fin = None
            except SystemExit as exc:
                fin = exc
        rms = [c for c in runner.commandes if c[:1] == ["rm"]]
        return fin, rms, virt

    def test_un_refus_retire_le_disque_et_le_seed(self):
        with tempfile.TemporaryDirectory() as tmp:
            dossier = Path(tmp)
            fin, rms, virt = self.lancer(dossier, 1)
        self.assertIsNotNone(fin)
        self.assertIn("vm-essai", str(fin.code))
        virt.assert_not_called()
        self.assertEqual(
            [
                [
                    "rm",
                    "-f",
                    "--",
                    str(dossier / "vm-essai.qcow2"),
                    str(dossier / "vm-essai-seed.iso"),
                ]
            ],
            rms,
        )

    def test_une_exception_posee_ne_retire_rien(self):
        with tempfile.TemporaryDirectory() as tmp:
            fin, rms, virt = self.lancer(Path(tmp), 0)
        self.assertIsNone(fin)
        virt.assert_called_once()
        self.assertEqual([], rms)


class TestLaLigneShellRendLeCodeDuBinaire(unittest.TestCase):
    """Lancée pour de vrai par sh, avec un faux nft en tête du PATH.

    Un tube direct « binaire | nft -f - » rend le code de nft, qui réussit
    sur une entrée vide : un refus du binaire y passe pour un succès.
    """

    def lancer(self, geste):
        import subprocess
        import tempfile

        with tempfile.TemporaryDirectory() as dossier:
            recu = Path(dossier) / "recu"
            # Le PATH remplacé perd la doublure du lanceur : un sudo qui
            # refuse en tient lieu, et nft écrit ce qu'il reçoit.
            doublures = {"nft": f'cat > "{recu}"', "sudo": "exit 1"}
            for nom, corps in doublures.items():
                outil = Path(dossier) / nom
                outil.write_text(f"#!/bin/sh\n{corps}\n", encoding="utf-8")
                outil.chmod(0o755)
            fini = subprocess.run(
                ["sh", "-c", deploy_qemu.shell_bypass(geste)],
                env={"PATH": f"{dossier}:/usr/bin:/bin"},
                capture_output=True,
                text=True,
            )
            lu = recu.read_text(encoding="utf-8") if recu.exists() else None
        return fini.returncode, lu

    def test_un_refus_du_binaire_rend_un_echec(self):
        code, lu = self.lancer("echo 'exception refusée' >&2; exit 1")
        self.assertNotEqual(code, 0)
        self.assertIsNone(lu, "nft lancé malgré le refus")

    def test_le_geste_rendu_parvient_a_nft(self):
        geste = "echo 'add element ip t bypass { 52:54:00:00:00:01 }'"
        code, lu = self.lancer(geste)
        self.assertEqual(code, 0)
        self.assertEqual(lu, "add element ip t bypass { 52:54:00:00:00:01 }\n")


class TestLExceptionLemporteSurLAutorite(unittest.TestCase):
    def test_pas_dautorite_dans_une_vm_exceptee(self):
        """Elle ne rencontrera jamais le cache : poser cette signature dans
        son magasin n'aurait aucun objet."""
        args = args_neufs(cache_ca="/var/lib/erplibre_go_qemu_cache/ca.crt")
        self.assertEqual(deploy_qemu.cache_files(args), [])

    def test_la_ligne_de_commande_ne_porte_pas_les_deux(self):
        from script.todo.qemu_deploy import QemuDeployMixin

        parts = QemuDeployMixin._qemu_build_deploy_parts(
            mock.MagicMock(_qemu_script_path=lambda: "deploy_qemu.py"),
            "arch",
            "latest",
            "x86_64",
            "vm",
            4096,
            2,
            "20G",
            "",
            "master",
            True,
            cache_ca="/var/lib/erplibre_go_qemu_cache/ca.crt",
            cache_bypass=True,
        )
        self.assertIn("--cache-bypass", parts)
        self.assertNotIn("--cache-ca", parts)

    def test_sans_exception_lautorite_passe(self):
        """Le cas courant : la VM approuve l'autorité et traverse le cache."""
        from script.todo.qemu_deploy import QemuDeployMixin

        parts = QemuDeployMixin._qemu_build_deploy_parts(
            mock.MagicMock(_qemu_script_path=lambda: "deploy_qemu.py"),
            "arch",
            "latest",
            "x86_64",
            "vm",
            4096,
            2,
            "20G",
            "",
            "master",
            True,
            cache_ca="/var/lib/erplibre_go_qemu_cache/ca.crt",
        )
        self.assertIn("--cache-ca", parts)
        self.assertNotIn("--cache-bypass", parts)


class TestLeMenageDesExceptions(unittest.TestCase):
    """Une exception qui survit à sa VM est le danger de cette liste.

    L'adresse MAC est libérée par la destruction et se réattribue : l'entrée
    restée derrière soustrairait au cache une machine neuve que personne n'a
    exceptée. Ni la VM ni le cache ne le diraient — la VM télécharge
    normalement, le journal du cache reste seulement muet à son sujet.
    """

    def test_une_vm_disparue_rend_son_entree_orpheline(self):
        from script.todo.qemu_cache_menu import QemuCacheMenuMixin as M

        entrees = [
            ("52:54:00:00:00:01", "vm-vivante"),
            ("52:54:00:00:00:02", "vm-detruite"),
        ]
        with mock.patch.object(M, "_cache_domaines", return_value={"vm-vivante"}):
            orphelines = M._cache_bypass_orphelines(entrees)
        self.assertEqual(orphelines, [("52:54:00:00:00:02", "vm-detruite")])

    def test_une_entree_sans_nom_nest_jamais_orpheline(self):
        """Posée à la main : rien ne dit à quelle VM elle se rapporte, et la
        retirer d'office déferait le travail de quelqu'un."""
        from script.todo.qemu_cache_menu import QemuCacheMenuMixin as M

        with mock.patch.object(M, "_cache_domaines", return_value=set()):
            self.assertEqual(
                M._cache_bypass_orphelines([("52:54:00:00:00:03", "")]), []
            )

    def test_le_menage_retire_du_fichier_et_du_noyau(self):
        """Les deux : le fichier est ce que le service reposera, l'ensemble
        est ce qui s'applique en ce moment."""
        from script.todo import qemu_cache_menu as menu

        execute = mock.MagicMock()
        with (
            mock.patch.object(menu.os.path, "isfile", return_value=True),
            mock.patch.object(
                menu.QemuCacheMenuMixin,
                "_cache_bypass_orphelines",
                return_value=[("52:54:00:00:00:04", "partie")],
            ),
        ):
            execute.exec_command_live.return_value = 0
            self.assertEqual(menu.bypass_menage(execute), 1)
        cmd = execute.exec_command_live.call_args.args[0]
        self.assertIn("--bypass-del 52:54:00:00:00:04", cmd)
        self.assertIn("nft -f -", cmd)

    def test_sans_cache_pose_le_menage_ne_fait_rien(self):
        from script.todo import qemu_cache_menu as menu

        execute = mock.MagicMock()
        with mock.patch.object(menu.os.path, "isfile", return_value=False):
            self.assertEqual(menu.bypass_menage(execute), 0)
        execute.exec_command_live.assert_not_called()

    def test_la_liste_est_lue_du_binaire(self):
        """Lui seul normalise une adresse et saute une ligne fautive : une
        seconde lecture écrite ici dériverait de la sienne."""
        from script.todo.qemu_cache_menu import QemuCacheMenuMixin as M

        sortie = "52:54:00:aa:bb:cc vm-une\n52:54:00:11:22:33\n\n"
        with (
            mock.patch.object(M, "_cache_lire", return_value=sortie),
            mock.patch("os.path.isfile", return_value=True),
        ):
            self.assertEqual(
                M._cache_bypass_lire(),
                [("52:54:00:aa:bb:cc", "vm-une"), ("52:54:00:11:22:33", "")],
            )


def doublures(dossier, binaire, table=True, actif=True, nft="lit"):
    """Pose en tête du PATH un faux binaire du cache, un sudo qui lance ce
    qu'on lui donne, un systemctl et un nft. Rend (env, chemin du binaire,
    fichier où nft écrit).

    `table` : la table du cache est posée (le service tourne sous nft).
    `actif` : le service tourne. `nft` : « lit » écrit ce qu'il reçoit,
    « echoue » refuse tout geste comme sans table, « absent » n'existe pas.
    Les appels à systemctl, hors is-active, vont au fichier « appels »."""
    recu = Path(dossier) / "recu"
    appels = Path(dossier) / "appels"
    corps = {
        "cache": binaire,
        "sudo": 'while [ "${1#-}" != "$1" ]; do shift; done; exec "$@"',
        "systemctl": (
            f'[ "$1" = is-active ] && exit {0 if actif else 3}; echo "$@" >> "{appels}"'
        ),
    }
    if nft != "absent":
        corps["nft"] = f'[ "$1" = list ] && exit {0 if table else 1};' + (
            f' cat > "{recu}"'
            if nft == "lit"
            else " cat >/dev/null; echo 'Error: No such file' >&2; exit 1"
        )
    for nom, texte in corps.items():
        outil = Path(dossier) / nom
        outil.write_text(f"#!/bin/sh\n{texte}\n", encoding="utf-8")
        outil.chmod(0o755)
    # Aucun répertoire système dans le PATH : le vrai nft ou le vrai
    # systemctl y répondraient à la place d'une doublure absente. Les seuls
    # outils réels sont des liens, posés à part.
    outils = Path(dossier) / "outils"
    outils.mkdir()
    for nom in ("sh", "bash", "cat", "dirname"):
        (outils / nom).symlink_to(shutil.which(nom))
    env = {"PATH": f"{dossier}:{outils}"}
    return env, str(Path(dossier) / "cache"), recu


REFUS = "echo 'exception refusée : motif' >&2; exit 1"
RETRAIT = "echo 'delete element ip t bypass { 52:54:00:00:00:04 }'"


class TestLeMenageDitUnRetraitRefuse(unittest.TestCase):
    """Un tube direct « binaire | nft -f - » rend le code de nft, qui réussit
    sur une entrée vide : un retrait refusé passait pour fait, et
    l'exception restée soustrayait au cache la prochaine VM qui reçoit la
    MAC."""

    def lancer(self, binaire, **etat):
        """La ligne du menu, lancée par le bash d'exec_command_live. Rend
        (code, ce que nft a lu, appels à systemctl et au binaire)."""
        import subprocess
        import tempfile

        from script.todo import qemu_cache_menu as menu

        with tempfile.TemporaryDirectory() as dossier:
            env, faux, recu = doublures(dossier, binaire, **etat)
            with mock.patch.object(menu, "CACHE_BIN", faux):
                cmd = menu.bypass_retrait_cmd("52:54:00:00:00:04")
            fini = subprocess.run(
                ["bash", "-c", cmd], env=env, capture_output=True, text=True
            )
            lu = recu.read_text(encoding="utf-8") if recu.exists() else None
            appels = Path(dossier) / "appels"
            vu = appels.read_text(encoding="utf-8") if appels.exists() else ""
        return fini.returncode, lu, vu

    def test_un_refus_rend_un_echec(self):
        code, lu, _vu = self.lancer(REFUS)
        self.assertNotEqual(code, 0)
        self.assertIsNone(lu, "nft lancé malgré le refus")

    def test_un_retrait_accepte_parvient_a_nft(self):
        code, lu, _vu = self.lancer(RETRAIT)
        self.assertEqual(code, 0)
        self.assertEqual(lu, "delete element ip t bypass { 52:54:00:00:00:04 }\n")

    def test_table_posee_un_echec_de_nft_est_un_echec(self):
        """L'ensemble garde l'exception : elle s'applique encore."""
        code, _lu, _vu = self.lancer(RETRAIT, nft="echoue")
        self.assertNotEqual(code, 0)


# Un binaire qui accepte le retrait et note son passage dans « appels » :
# l'ordre entre l'arrêt du service, le geste et la relance s'y lit.
RETRAIT_NOTE = 'echo geste >> "$(dirname "$0")/appels"; ' + RETRAIT
REFUS_NOTE = 'echo geste >> "$(dirname "$0")/appels"; ' + REFUS
ARRET = f"stop {deploy_qemu.CACHE_SERVICE}\ngeste\n"
RELANCE = f"start {deploy_qemu.CACHE_SERVICE}\n"


class TestUnRetraitFaitNestPasDitRefuse(unittest.TestCase):
    """Le binaire a retiré l'exception, et seul le geste à chaud manque :
    service arrêté, dont l'arrêt a retiré la table, ou hôte sans nft. Le
    retrait est fait, et ni le menu ni le test long ne le disent refusé."""

    lancer = TestLeMenageDitUnRetraitRefuse.lancer

    def test_service_arrete_nft_n_est_pas_lance(self):
        code, lu, vu = self.lancer(RETRAIT_NOTE, table=False, actif=False, nft="echoue")
        self.assertEqual(code, 0)
        self.assertIsNone(lu)
        self.assertEqual(vu, "geste\n", "service touché alors qu'arrêté")

    def test_sans_nft_service_arrete_le_retrait_reussit(self):
        code, _lu, _vu = self.lancer(RETRAIT, table=False, actif=False, nft="absent")
        self.assertEqual(code, 0)

    def test_sous_iptables_le_service_s_arrete_avant_le_geste(self):
        """Son arrêt ne défait que les règles des MAC encore au fichier :
        arrêté après, il laisserait la règle de celle-ci en place."""
        code, _lu, vu = self.lancer(RETRAIT_NOTE, table=False, nft="absent")
        self.assertEqual(code, 0)
        self.assertEqual(vu, ARRET + RELANCE)

    def test_sous_iptables_un_refus_relance_le_service(self):
        code, _lu, vu = self.lancer(REFUS_NOTE, table=False, nft="absent")
        self.assertNotEqual(code, 0)
        self.assertEqual(vu, ARRET + RELANCE)

    def test_le_menage_compte_le_retrait_service_arrete(self):
        """Le binaire réussit, nft échouerait faute de table : le retrait
        est compté, et aucun avertissement n'est écrit."""
        import contextlib
        import io
        import subprocess
        import tempfile

        from script.todo import qemu_cache_menu as menu

        with tempfile.TemporaryDirectory() as dossier:
            env, faux, _recu = doublures(
                dossier, RETRAIT, table=False, actif=False, nft="echoue"
            )
            execute = mock.MagicMock()
            execute.exec_command_live.side_effect = lambda cmd, **_: (
                subprocess.run(["bash", "-c", cmd], env=env).returncode
            )
            with (
                mock.patch.object(menu, "CACHE_BIN", faux),
                mock.patch.object(menu.os.path, "isfile", return_value=True),
                mock.patch.object(
                    menu.QemuCacheMenuMixin,
                    "_cache_bypass_orphelines",
                    return_value=[("52:54:00:00:00:04", "partie")],
                ),
                contextlib.redirect_stdout(io.StringIO()) as sortie,
            ):
                rendu = menu.bypass_menage(execute)
        self.assertEqual(rendu, 1)
        self.assertNotIn("⚠", sortie.getvalue())

    def menage(self, codes):
        import contextlib
        import io

        from script.todo import qemu_cache_menu as menu

        execute = mock.MagicMock()
        execute.exec_command_live.side_effect = codes
        orphelines = [(f"52:54:00:00:00:0{i}", "partie") for i in (1, 2)]
        with (
            mock.patch.object(menu.os.path, "isfile", return_value=True),
            mock.patch.object(
                menu.QemuCacheMenuMixin,
                "_cache_bypass_orphelines",
                return_value=orphelines,
            ),
            contextlib.redirect_stdout(io.StringIO()) as sortie,
        ):
            rendu = menu.bypass_menage(execute)
        return rendu, sortie.getvalue()

    def test_un_retrait_refuse_n_est_pas_compte(self):
        rendu, ecrit = self.menage([1, 0])
        self.assertEqual(rendu, 1)
        self.assertIn("52:54:00:00:00:01", ecrit, "l'échec n'est pas dit")
        self.assertNotIn("52:54:00:00:00:02", ecrit)

    def test_le_retrait_a_la_main_dit_aussi_l_echec(self):
        import contextlib
        import io

        from script.todo import qemu_cache_menu as menu

        faux = mock.MagicMock()
        faux.execute.exec_command_live.return_value = 1
        with contextlib.redirect_stdout(io.StringIO()) as sortie:
            menu.QemuCacheMenuMixin._cache_bypass_retirer(faux, "52:54:00:00:00:07")
        dernier = sortie.getvalue().strip().splitlines()[-1]
        self.assertIn("52:54:00:00:00:07", dernier)
        self.assertIn("⚠", dernier)


class TestLeTestLongDitUnRetraitRefuse(unittest.TestCase):
    """Le ménage du test long retire les exceptions qu'il a posées. Un refus
    caché laisserait l'exception derrière la VM détruite, et le journal
    l'annoncerait retirée."""

    @classmethod
    def setUpClass(cls):
        import importlib.util

        spec = importlib.util.spec_from_file_location(
            "longtest_qemu_cache", RACINE / "long_test" / "qemu_cache.py"
        )
        cls.lt = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(cls.lt)

    def defaire(self, binaire, **etat):
        import subprocess
        import tempfile

        lt = self.lt
        with tempfile.TemporaryDirectory() as dossier:
            env, faux, recu = doublures(dossier, binaire, **etat)
            journal = Path(dossier) / "journal"

            def executer(cmd, delai, journal=None, montrer=False):
                if "--bypass-list" in cmd:
                    return 0, "52:54:00:00:00:04 el-cache-arch-minimum-1\n"
                fini = subprocess.run(
                    cmd,
                    shell=True,
                    env=env,
                    capture_output=True,
                    text=True,
                )
                return fini.returncode, fini.stdout + fini.stderr

            with (
                mock.patch.object(lt, "CACHE_BIN", faux),
                mock.patch.object(lt, "executer", executer),
                mock.patch("builtins.print"),
            ):
                lt.defaire_les_exceptions(["el-cache-arch-minimum-1"], str(journal))
            dit = journal.read_text(encoding="utf-8")
            lu = recu.read_text(encoding="utf-8") if recu.exists() else None
        return dit, lu

    def test_un_refus_n_est_pas_annonce_comme_fait(self):
        dit, lu = self.defaire(REFUS)
        self.assertIn("NON retirée", dit)
        self.assertNotIn("  exception retirée", dit)
        self.assertIsNone(lu, "nft lancé malgré le refus")

    def test_un_retrait_accepte_est_dit(self):
        dit, lu = self.defaire(RETRAIT)
        self.assertIn("  exception retirée : 52:54:00:00:00:04", dit)
        self.assertEqual(lu, "delete element ip t bypass { 52:54:00:00:00:04 }\n")

    def test_service_arrete_le_retrait_est_dit_fait(self):
        """Faute de table, nft échouerait : il n'est pas lancé."""
        dit, lu = self.defaire(RETRAIT, table=False, actif=False, nft="echoue")
        self.assertIn("  exception retirée : 52:54:00:00:00:04", dit)
        self.assertNotIn("NON retirée", dit)
        self.assertIsNone(lu)


class TestLaSuppressionFaitLeMenage(unittest.TestCase):
    def test_la_suppression_de_vm_appelle_le_menage(self):
        """Le seul endroit qui SAIT que la VM vient de disparaître."""
        src = (RACINE / "script" / "todo" / "qemu_manage.py").read_text(
            encoding="utf-8"
        )
        bloc = src[src.index("def _qemu_delete_vm(") :]
        bloc = bloc[: bloc.index("\n    def ")]
        self.assertIn("bypass_menage(self.execute)", bloc)


if __name__ == "__main__":
    unittest.main()
