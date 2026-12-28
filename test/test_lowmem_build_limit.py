#!/usr/bin/env python3
# © 2026 TechnoLibre (http://www.technolibre.ca)
# License AGPL-3.0 or later (http://www.gnu.org/licenses/agpl)
"""el_build_limit_jobs (S390x/lib_lowmem.sh) partage le budget de
compilations entre les paquets que Poetry construit en même temps et les
tâches de chacun : leur produit ne dépasse jamais le budget.

La bibliothèque est sourcée telle quelle ; la mémoire et le nombre de cœurs
sont remplacés par des fonctions qui rendent des valeurs choisies, et ninja
est absent du PATH pour qu'aucune enveloppe ne soit écrite.
"""

import os
import subprocess
import tempfile
import unittest
from pathlib import Path

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
LIB = os.path.join(ROOT, "script", "install", "S390x", "lib_lowmem.sh")

# Le PATH système atteint le vrai sudo : une doublure qui refuse passe
# devant, la bibliothèque n'ayant aucune raison de l'appeler.
DOUBLURES = {"sudo": 'echo "sudo refuse dans ce test" >&2; exit 1'}


def poser_doublures(dossier, doublures):
    """Écrit `doublures` en exécutables dans `dossier`, et le rend."""
    for nom, corps in doublures.items():
        fichier = Path(dossier) / nom
        fichier.write_text(f"#!/bin/sh\n{corps}\n")
        fichier.chmod(0o755)
    return dossier


def limiter(mem_mb, swap_mb, cpus, workers=None):
    """Rend {variable: valeur} après el_build_limit_jobs."""
    with tempfile.TemporaryDirectory() as tmp:
        env = {
            "PATH": f"{poser_doublures(tmp, DOUBLURES)}:/usr/bin:/bin",
            "HOME": os.environ.get("HOME", "/tmp"),
            # Le répertoire temporaire n'est pas l'objet de ces tests : sans
            # seuil, el_build_tmpdir ne crée rien dans le cache de l'hôte.
            "EL_BUILD_TMP_MIN_GIB": "0",
        }
        if workers is not None:
            env["EL_POETRY_BUILD_WORKERS"] = str(workers)
        return _lire(_executer(mem_mb, swap_mb, cpus, env))


def _executer(mem_mb, swap_mb, cpus, env):
    """Sortie de el_build_limit_jobs, sous l'environnement `env`."""
    script = f"""
. "{LIB}"
el_mem_mb() {{ echo {mem_mb}; }}
el_swap_mb() {{ echo {swap_mb}; }}
nproc() {{ echo {cpus}; }}
command() {{ [ "$2" = ninja ] || [ "$2" = ninja-build ] && return 1; builtin command "$@"; }}
el_build_limit_jobs > /dev/null
echo "W=${{POETRY_INSTALLER_MAX_WORKERS}}"
echo "J=${{MAKEFLAGS#-j}}"
echo "C=${{CMAKE_BUILD_PARALLEL_LEVEL}}"
echo "M=${{MAX_JOBS}}"
"""
    out = subprocess.run(
        ["bash", "-c", script],
        env=env,
        capture_output=True,
        text=True,
        check=True,
    ).stdout
    return out


def _lire(out):
    """{variable: valeur} des lignes « NOM=valeur »."""
    return dict(line.split("=", 1) for line in out.split())


class LeBudgetEstPartage(unittest.TestCase):
    def test_workers_times_jobs_never_exceed_the_budget(self):
        # Budget = (RAM + swap) / 2048, plafonné au nombre de cœurs.
        for mem, swap, cpus in [
            (10032, 1326, 6),
            (8013, 8012, 4),
            (33000, 0, 12),
            (2000, 0, 8),
            (1024, 0, 1),
        ]:
            budget = max(1, min(cpus, (mem + swap) // 2048))
            v = limiter(mem, swap, cpus)
            with self.subTest(mem=mem, swap=swap, cpus=cpus):
                self.assertLessEqual(int(v["W"]) * int(v["J"]), budget)
                self.assertGreaterEqual(int(v["W"]), 1)
                self.assertGreaterEqual(int(v["J"]), 1)

    def test_poetry_builds_two_packages_by_default(self):
        v = limiter(10032, 1326, 6)
        self.assertEqual(v["W"], "2")
        self.assertEqual(v["J"], "2")

    def test_every_engine_gets_the_same_task_count(self):
        v = limiter(33000, 0, 12)
        self.assertEqual(v["J"], v["C"])
        self.assertEqual(v["J"], v["M"])

    def test_a_budget_of_one_builds_one_package(self):
        v = limiter(1024, 0, 1)
        self.assertEqual((v["W"], v["J"]), ("1", "1"))

    def test_the_worker_count_can_be_overridden(self):
        v = limiter(33000, 0, 12, workers=1)
        self.assertEqual((v["W"], v["J"]), ("1", "12"))

    def test_an_invalid_worker_count_falls_back_to_one(self):
        v = limiter(33000, 0, 12, workers="abc")
        self.assertEqual(v["W"], "1")


def tmpdir_retenu(seuil_gib, tmpdir, cache):
    """TMPDIR après el_build_tmpdir, sous un seuil et un cache donnés."""
    script = f'. "{LIB}"; el_build_tmpdir > /dev/null; echo "$TMPDIR"'
    with tempfile.TemporaryDirectory() as bin_:
        env = {
            "PATH": f"{poser_doublures(bin_, DOUBLURES)}:/usr/bin:/bin",
            "HOME": cache,
            "XDG_CACHE_HOME": cache,
            "TMPDIR": tmpdir,
            "EL_BUILD_TMP_MIN_GIB": str(seuil_gib),
        }
        return subprocess.run(
            ["bash", "-c", script],
            env=env,
            capture_output=True,
            text=True,
            check=True,
        ).stdout.strip()


class LeRepertoireTemporaireSuffit(unittest.TestCase):
    def test_enough_free_space_keeps_tmpdir(self):
        with tempfile.TemporaryDirectory() as tmp:
            with tempfile.TemporaryDirectory() as cache:
                self.assertEqual(tmpdir_retenu(0, tmp, cache), tmp)

    def test_a_replacement_with_no_more_space_is_refused(self):
        # Même système de fichiers des deux côtés : remplacer n'apporterait
        # rien, TMPDIR reste où il est malgré un seuil inatteignable.
        with tempfile.TemporaryDirectory() as tmp:
            cache = os.path.join(tmp, "cache")
            self.assertEqual(tmpdir_retenu(10**9, tmp, cache), tmp)


if __name__ == "__main__":
    unittest.main()
