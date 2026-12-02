#!/usr/bin/env python3
# © 2026 TechnoLibre (http://www.technolibre.ca)
# License AGPL-3.0 or later (http://www.gnu.org/licenses/agpl)
"""« make docker_exec_erplibre » entre-t-il en odoo, et en root seulement
avec --privilege ?

Le script est lancé pour de vrai devant un faux « docker » qui note ce qu'on
lui demande et ne connaît que les conteneurs qu'on lui nomme.

Ce que ces tests gardent :

- sans argument, bash en odoo, sans capacité ajoutée ;
- --privilege, bash en root avec --privileged ;
- les arguments suivants remplacent bash ;
- le nom de compose v1 sert quand celui de v2 n'existe pas, et l'exec n'est
  lancé qu'une fois ;
- sans conteneur, rien n'est lancé et le script échoue.
"""

import os
import subprocess
import tempfile
import unittest
from pathlib import Path

RACINE = Path(__file__).resolve().parents[1]
SCRIPT = RACINE / "script/docker/docker_exec.sh"
MAKEFILE = (RACINE / "conf/make.docker.Makefile").read_text(encoding="utf-8")

# Le dossier du checkout porte un point et des majuscules : le script les
# retire pour retrouver le nom du projet compose.
DOSSIER = "Depot_Essai.x"
PROJET = "depot_essaix"

FAUX_DOCKER = """#!/usr/bin/env bash
echo "$*" >> "${FAUX_DOCKER_JOURNAL}"
if [ "$1 $2" = "container inspect" ]; then
  for c in ${FAUX_CONTENEURS}; do
    [ "$c" = "$3" ] && exit 0
  done
  exit 1
fi
"""


def lancer(*arguments, conteneurs=f"{PROJET}-ERPLibre-1"):
    """Lance le script depuis un dossier nommé ``DOSSIER``. Rend la sortie et
    les appels ``docker exec`` reçus par le faux docker."""
    with tempfile.TemporaryDirectory() as racine:
        outils = Path(racine) / "bin"
        outils.mkdir()
        faux = outils / "docker"
        faux.write_text(FAUX_DOCKER, encoding="utf-8")
        faux.chmod(0o755)
        journal = Path(racine) / "journal"
        journal.touch()
        checkout = Path(racine) / DOSSIER
        checkout.mkdir()
        env = dict(
            os.environ,
            PATH=f"{outils}:{os.environ['PATH']}",
            FAUX_DOCKER_JOURNAL=str(journal),
            FAUX_CONTENEURS=conteneurs,
        )
        sortie = subprocess.run(
            [str(SCRIPT), *arguments],
            cwd=checkout,
            env=env,
            capture_output=True,
            text=True,
        )
        appels = journal.read_text(encoding="utf-8").splitlines()
        return sortie, [a for a in appels if a.startswith("exec ")]


class TestUtilisateur(unittest.TestCase):
    def test_par_defaut_bash_en_odoo(self):
        sortie, execs = lancer()
        self.assertEqual(0, sortie.returncode, sortie.stderr)
        self.assertEqual([f"exec -ti -u odoo {PROJET}-ERPLibre-1 bash"], execs)

    def test_privilege_bash_en_root_avec_toutes_les_capacites(self):
        sortie, execs = lancer("--privilege")
        self.assertEqual(0, sortie.returncode, sortie.stderr)
        self.assertEqual(
            [f"exec -ti -u root --privileged {PROJET}-ERPLibre-1 bash"], execs
        )

    def test_les_arguments_remplacent_bash(self):
        _, execs = lancer("--privilege", "apt-get", "install", "-y", "tig")
        self.assertEqual(
            [
                f"exec -ti -u root --privileged {PROJET}-ERPLibre-1"
                " apt-get install -y tig"
            ],
            execs,
        )
        _, execs = lancer("tig")
        self.assertEqual([f"exec -ti -u odoo {PROJET}-ERPLibre-1 tig"], execs)


class TestConteneur(unittest.TestCase):
    def test_le_nom_de_compose_v1_sert_sans_le_nom_v2(self):
        _, execs = lancer(conteneurs=f"{PROJET}_ERPLibre_1")
        self.assertEqual([f"exec -ti -u odoo {PROJET}_ERPLibre_1 bash"], execs)

    def test_sans_conteneur_rien_n_est_lance(self):
        sortie, execs = lancer(conteneurs="")
        self.assertEqual(1, sortie.returncode)
        self.assertEqual([], execs)
        self.assertIn(PROJET, sortie.stderr)


class TestMakefile(unittest.TestCase):
    def test_les_deux_cibles_passent_par_le_script(self):
        self.assertIn(
            "docker_exec_erplibre:\n\t./script/docker/docker_exec.sh\n",
            MAKEFILE,
        )
        self.assertIn(
            "docker_exec_erplibre_privilege:\n"
            "\t./script/docker/docker_exec.sh --privilege\n",
            MAKEFILE,
        )


if __name__ == "__main__":
    unittest.main()
