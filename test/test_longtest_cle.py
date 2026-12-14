#!/usr/bin/env python3
# © 2026 TechnoLibre (http://www.technolibre.ca)
# License AGPL-3.0 or later (http://www.gnu.org/licenses/agpl)
"""La clé ssh que les tests longs donnent à leurs VM.

Sans ~/.ssh/id_ed25519.pub ni id_rsa.pub, une VM démarre sans accès ssh :
la clé jetable des tests longs prend alors le relais, créée une fois puis
réutilisée, sans toucher ~/.ssh.
"""

import contextlib
import io
import os
import shutil
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

RACINE = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(RACINE))
sys.path.insert(0, str(RACINE / "long_test"))

import descente  # noqa: E402


@unittest.skipUnless(shutil.which("ssh-keygen"), "ssh-keygen absent")
class TestCleJetable(unittest.TestCase):
    def setUp(self):
        self.maison = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.maison)
        patch = mock.patch.dict(os.environ, {"HOME": self.maison})
        patch.start()
        self.addCleanup(patch.stop)

    def test_sans_cle_par_defaut_une_cle_jetable_est_creee(self):
        pub = descente.cle_publique()
        attendu = os.path.join(self.maison, ".erplibre/longtest/ssh/id_ed25519.pub")
        self.assertEqual(pub, attendu)
        self.assertTrue(os.path.exists(pub[:-4]))
        self.assertFalse(os.path.exists(os.path.join(self.maison, ".ssh")))
        mode = os.stat(os.path.dirname(pub)).st_mode & 0o777
        self.assertEqual(mode, 0o700)

    def test_la_cle_jetable_est_reutilisee(self):
        premiere = descente.cle_publique()
        contenu = Path(premiere).read_text()
        self.assertEqual(descente.cle_publique(), premiere)
        self.assertEqual(Path(premiere).read_text(), contenu)

    def test_la_cle_par_defaut_passe_avant(self):
        ssh = os.path.join(self.maison, ".ssh")
        os.makedirs(ssh)
        Path(ssh, "id_ed25519.pub").write_text("ssh-ed25519 AAAA test\n")
        self.assertEqual(descente.cle_publique(), os.path.join(ssh, "id_ed25519.pub"))
        self.assertFalse(os.path.exists(os.path.join(self.maison, ".erplibre")))

    def test_sans_creer_le_chemin_seul(self):
        """Un essai à blanc nomme la clé sans la créer ni rien lancer."""
        with mock.patch.object(
            descente.subprocess, "run", side_effect=AssertionError("lancé")
        ):
            pub = descente.cle_publique(creer=False)
        self.assertEqual(
            pub,
            os.path.join(self.maison, ".erplibre/longtest/ssh/id_ed25519.pub"),
        )
        self.assertEqual(os.listdir(self.maison), [])

    def test_echec_de_ssh_keygen_rend_vide(self):
        with mock.patch.object(
            descente.subprocess, "run", side_effect=OSError("absent")
        ):
            self.assertEqual(descente.cle_publique(), "")


class LesEssaisABlanc(unittest.TestCase):
    """Un essai à blanc, sur un HOME sans clé, nomme la clé jetable sans la
    créer : aucun ssh-keygen, aucun dossier sous ~/.erplibre. Chaque chemin
    à blanc qui construit une commande de création y passe.

    subprocess.run lève : un essai à blanc ne lance aucun processus, et
    ssh-keygen en serait un."""

    def setUp(self):
        self.maison = tempfile.mkdtemp(prefix="longtest-cle-blanc-")
        self.addCleanup(shutil.rmtree, self.maison, ignore_errors=True)
        for patch in (
            mock.patch.dict(os.environ, {"HOME": self.maison}),
            mock.patch("subprocess.run", side_effect=self._aucun_processus),
            mock.patch.object(descente, "autre_descente", lambda: []),
        ):
            patch.start()
            self.addCleanup(patch.stop)
        self.sortie = io.StringIO()
        redirection = contextlib.redirect_stdout(self.sortie)
        redirection.__enter__()
        self.addCleanup(redirection.__exit__, None, None, None)

    @staticmethod
    def _aucun_processus(argv, *a, **k):
        raise AssertionError(f"processus lancé à blanc : {argv}")

    def tearDown(self):
        jetable = os.path.join(self.maison, ".erplibre/longtest/ssh")
        self.assertFalse(os.path.exists(jetable), self.sortie.getvalue())

    def _plan(self):
        return {
            "demandee": 2,
            "atteignable": 2,
            "arret": None,
            "plafonds": {},
            "niveaux": [
                {"niveau": n, "vcpu": 2, "ram": 2048, "disque": 20} for n in (1, 2)
            ],
        }

    def _descente(self, module):
        chemin = os.path.join(self.maison, "rapport-dryrun.json")
        return module.Descente(self._plan(), None, True, chemin, None, 0)

    def test_the_first_level(self):
        import deep_qemu

        d = self._descente(deep_qemu)
        self.assertEqual(d.creer_etage1(self._plan()["niveaux"][0]), d.nom_etage(1))

    def test_a_nested_qemu_level(self):
        import deep_qemu

        d = self._descente(deep_qemu)
        parent = {"target": "parent-invente", "sudo": "", "jump": ""}
        res = self._plan()["niveaux"][1]
        nom, _adresse = d.creer_enfant(parent, 2, res, d.preparer_parent(parent))
        self.assertEqual(nom, d.nom_etage(2))

    def test_a_nested_proxmox_level(self):
        import deep_proxmox

        d = self._descente(deep_proxmox)
        parent = {"target": "parent-invente", "sudo": "", "jump": ""}
        res = self._plan()["niveaux"][1]
        vmid, _adresse = d.creer_enfant(parent, 2, res, d.preparer_parent(parent))
        self.assertTrue(vmid)

    def test_install_erplibre_home(self):
        import install_erplibre_home as sd

        rendu = sd.creer_vm("long-sd-x", sd.MATRICE[0], None, True)
        self.assertEqual(rendu, ("long-sd-x", "", True))

    def test_install_nixos(self):
        import install_nixos

        self.assertEqual(install_nixos.creer_vm("essai", None, True), ("essai", ""))

    def test_call_infra(self):
        import call_infra

        rendu = call_infra.creer_vm("long-ci-x", "debian", None, True)
        self.assertEqual(rendu, ("long-ci-x", "", True))

    def test_qemu_cache(self):
        import qemu_cache

        self.assertTrue(qemu_cache.deployer("vm-essai", None, dry_run=True))

    def test_pve_memory(self):
        import pve_memory

        with (
            mock.patch.object(pve_memory.pve, "run", lambda *a, **k: (1, "")),
            mock.patch.object(pve_memory, "joindre_racine", lambda *a, **k: None),
        ):
            code = pve_memory.mener(["--hote", "noeud-essai", "--dry-run"])
        self.assertEqual(code, 0, self.sortie.getvalue())


if __name__ == "__main__":
    unittest.main()
