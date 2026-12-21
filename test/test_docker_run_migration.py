#!/usr/bin/env python3
# © 2026 TechnoLibre (http://www.technolibre.ca)
# License AGPL-3.0 or later (http://www.gnu.org/licenses/agpl)
"""Le lancement de l'image de migration, script/docker/docker_run_migration.sh.

Le script tourne pour de vrai devant un faux « docker » et un faux
« setfacl », qui notent ce qu'on leur demande : rien n'est lancé ni modifié.

Ce que ces tests gardent :

- sous Docker rootless, le compte de l'image (uid N du conteneur) reçoit, sur
  le dossier des sauvegardes, une ACL de lecture pour SON uid sur l'hôte —
  début de la plage de /etc/subuid + N - 1 — et pour lui seul ;
- sous un démon root, aucune ACL : l'uid est le même des deux côtés ;
- un compte sans plage subordonnée s'arrête avant de rien toucher ;
- le compose reçoit le dossier, l'image et le port.
"""

import getpass
import os
import subprocess
import tempfile
import unittest
from pathlib import Path

RACINE = Path(__file__).resolve().parents[1]
SCRIPT = RACINE / "script/docker/docker_run_migration.sh"

FAUX_DOCKER = """#!/usr/bin/env bash
echo "docker $*" >> "${JOURNAL}"
case "$1" in
  info)
    if [ "$2" = "--format" ]; then echo "${FAUX_SECURITE}"; fi ;;
  run) echo "${FAUX_UID_IMAGE}" ;;
  compose)
    echo "env ${EL_MIGRATION_BACKUPS} ${EL_MIGRATION_IMAGE} ${EL_MIGRATION_PORT}" >> "${JOURNAL}"
    echo "sortie ${EL_MIGRATION_OUTPUT}" >> "${JOURNAL}" ;;
esac
"""
FAUX_SETFACL = """#!/usr/bin/env bash
echo "setfacl $*" >> "${JOURNAL}"
"""


class TestLancement(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.dossier = Path(self._tmp.name)
        self.sauvegardes = self.dossier / "sauvegardes"
        self.sauvegardes.mkdir()
        # Jamais le défaut, private/image_db/ du checkout : un test ne crée
        # rien dans le dépôt.
        self.sortie = self.dossier / "sortie"
        bin_ = self.dossier / "bin"
        bin_.mkdir()
        for nom, corps in (("docker", FAUX_DOCKER), ("setfacl", FAUX_SETFACL)):
            (bin_ / nom).write_text(corps, encoding="utf-8")
            (bin_ / nom).chmod(0o755)
        self.subuid = self.dossier / "subuid"
        self.journal = self.dossier / "journal"
        self.env = dict(
            os.environ,
            PATH=f"{bin_}:{os.environ['PATH']}",
            JOURNAL=str(self.journal),
            EL_SUBUID_FILE=str(self.subuid),
            DOCKER_HOST="unix:///run/faux.sock",
            FAUX_UID_IMAGE="1000",
            EL_MIGRATION_OUTPUT=str(self.sortie),
        )

    def tearDown(self):
        self._tmp.cleanup()

    def lancer(self, *args, securite="name=seccomp,profile=builtin"):
        fait = subprocess.run(
            [str(SCRIPT), f"--backups={self.sauvegardes}", *args],
            env=dict(self.env, FAUX_SECURITE=securite),
            capture_output=True, text=True, stdin=subprocess.DEVNULL,
        )
        journal = self.journal.read_text() if self.journal.exists() else ""
        return fait, journal

    def test_rootless_acl_pour_le_seul_uid_du_compte(self):
        self.subuid.write_text(f"{getpass.getuser()}:100000:65536\n")
        fait, journal = self.lancer(
            securite="name=seccomp,profile=builtin name=rootless"
        )
        self.assertEqual(fait.returncode, 0, fait.stderr)
        self.assertIn(f"setfacl -R -m u:100999:rX {self.sauvegardes}", journal)
        self.assertIn(f"setfacl -d -m u:100999:rX {self.sauvegardes}", journal)
        self.assertIn("setfacl -R -x u:100999", fait.stdout)
        self.assertLess(journal.index("setfacl"), journal.index("docker compose"))

    def test_rootless_ecriture_du_seul_dossier_de_sortie(self):
        self.subuid.write_text(f"{getpass.getuser()}:100000:65536\n")
        fait, journal = self.lancer(securite="name=rootless")
        self.assertEqual(fait.returncode, 0, fait.stderr)
        self.assertIn(f"setfacl -R -m u:100999:rwX {self.sortie}", journal)
        self.assertIn(f"setfacl -d -m u:100999:rwX {self.sortie}", journal)
        self.assertNotIn(f"rwX {self.sauvegardes}", journal)

    def test_le_dossier_de_sortie_est_cree_et_va_a_compose(self):
        autre = self.dossier / "ailleurs" / "finales"
        fait, journal = self.lancer(f"--output={autre}")
        self.assertEqual(fait.returncode, 0, fait.stderr)
        self.assertTrue(autre.is_dir())
        self.assertIn(f"sortie {autre}", journal)

    def test_demon_root_aucune_acl(self):
        fait, journal = self.lancer()
        self.assertEqual(fait.returncode, 0, fait.stderr)
        self.assertNotIn("setfacl", journal)
        self.assertNotIn("docker run", journal)

    def test_no_acl(self):
        fait, journal = self.lancer(
            "--no-acl", securite="name=rootless"
        )
        self.assertEqual(fait.returncode, 0, fait.stderr)
        self.assertNotIn("setfacl", journal)

    def test_sans_plage_subordonnee_rien_n_est_touche(self):
        self.subuid.write_text("quelqu_un_d_autre:200000:65536\n")
        fait, journal = self.lancer(securite="name=rootless")
        self.assertEqual(fait.returncode, 1)
        self.assertIn("/etc/subuid", fait.stderr)
        self.assertNotIn("setfacl", journal)
        self.assertNotIn("compose", journal)

    def test_compose_recoit_dossier_image_port_et_commande(self):
        fait, journal = self.lancer("--image=essai:1", "--port=8170", "./todo.sh")
        self.assertEqual(fait.returncode, 0, fait.stderr)
        self.assertIn(f"env {self.sauvegardes} essai:1 8170", journal)
        self.assertIn(
            "docker compose -f docker/docker-compose_migration.yml run --rm"
            " --service-ports migration ./todo.sh",
            journal,
        )

    def test_dossier_absent_refuse(self):
        fait = subprocess.run(
            [str(SCRIPT), f"--backups={self.dossier}/absent"],
            env=dict(self.env, FAUX_SECURITE=""), capture_output=True,
            text=True, stdin=subprocess.DEVNULL,
        )
        self.assertEqual(fait.returncode, 2)
        self.assertFalse(self.journal.exists())


if __name__ == "__main__":
    unittest.main()
