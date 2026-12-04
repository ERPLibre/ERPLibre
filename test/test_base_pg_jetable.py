#!/usr/bin/env python3
# © 2021-2026 TechnoLibre (http://www.technolibre.ca)
# License AGPL-3.0 or later (http://www.gnu.org/licenses/agpl)

"""Le ménage des bases jetables : ne supprimer que ce qui est mort.

Une base supprimée à tort est celle d'un passage EN COURS d'un autre
lanceur, qui échoue alors sans raison visible. Chaque cas de doute doit
donc garder la base.
"""

import os
import subprocess
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import base_pg_jetable as bpj  # noqa: E402

PREFIXE = "tmp_essai_jetable"


def vivants(*pids):
    return lambda pid: pid in pids


class TestTheName(unittest.TestCase):
    def test_it_carries_the_current_pid(self):
        self.assertEqual(bpj.nom_de_base(PREFIXE), f"{PREFIXE}_{os.getpid()}")

    def test_a_name_it_writes_is_a_leftover_once_its_pid_is_gone(self):
        # Le motif du ménage et le nom écrit doivent rester d'accord.
        nom = bpj.nom_de_base(PREFIXE, 4321)
        self.assertEqual(
            bpj.restes_a_supprimer([nom], PREFIXE, vivants(), soi=1),
            [nom],
        )


class TestWhatIsALeftover(unittest.TestCase):
    def reste(self, noms, vivant=vivants(), soi=1):
        return bpj.restes_a_supprimer(noms, PREFIXE, vivant, soi=soi)

    def test_a_dead_pid_is_dropped(self):
        self.assertEqual(self.reste([f"{PREFIXE}_4321"]), [f"{PREFIXE}_4321"])

    def test_a_live_pid_is_kept(self):
        self.assertEqual(self.reste([f"{PREFIXE}_4321"], vivants(4321)), [])

    def test_its_own_base_is_kept_even_if_reported_dead(self):
        self.assertEqual(self.reste([f"{PREFIXE}_4321"], soi=4321), [])

    def test_the_old_fixed_name_is_kept(self):
        # Un lanceur d'une version antérieure peut s'en servir en ce
        # moment même.
        self.assertEqual(self.reste([PREFIXE]), [])

    def test_another_prefix_is_kept(self):
        self.assertEqual(self.reste(["tmp_autre_4321", "prod_4321", "4321"]), [])

    def test_a_longer_prefix_sharing_the_start_is_kept(self):
        # `<prefixe>_extra_4321` appartient à un autre fichier.
        self.assertEqual(self.reste([f"{PREFIXE}_extra_4321"]), [])

    def test_the_prefix_is_not_a_regex(self):
        # Un point dans le préfixe ne remplace pas n'importe quel caractère.
        self.assertEqual(
            bpj.restes_a_supprimer(["tmpXbase_4321"], "tmp.base", vivants(), soi=1),
            [],
        )

    def test_a_suffix_that_is_not_a_plain_pid_is_kept(self):
        for suffixe in ("abc", "0", "0123", "-12", "12a", "1" * 11, ""):
            with self.subTest(suffixe=suffixe):
                self.assertEqual(self.reste([f"{PREFIXE}_{suffixe}"]), [])

    def test_a_name_with_a_trailing_part_is_kept(self):
        self.assertEqual(self.reste([f"{PREFIXE}_4321_copie"]), [])

    def test_only_the_dead_among_many(self):
        noms = [f"{PREFIXE}_{pid}" for pid in (10, 20, 30, 40)]
        self.assertEqual(
            self.reste(noms, vivants(20, 40)),
            [f"{PREFIXE}_10", f"{PREFIXE}_30"],
        )


class TestPidAlive(unittest.TestCase):
    def test_this_process_is_alive(self):
        self.assertTrue(bpj.pid_vivant(os.getpid()))

    def test_a_reaped_child_is_dead(self):
        enfant = subprocess.Popen([sys.executable, "-c", "pass"])
        enfant.wait()
        self.assertFalse(bpj.pid_vivant(enfant.pid))

    def test_a_pid_out_of_range_is_dead(self):
        self.assertFalse(bpj.pid_vivant(2**40))

    def test_a_process_of_another_user_counts_as_alive(self):
        # PID 1 appartient à root : `kill` est refusé, le processus existe.
        if os.geteuid() == 0:
            self.skipTest("root peut signaler tout processus")
        self.assertTrue(bpj.pid_vivant(1))


class Execution:
    """Doublure de subprocess.run : rend `bases` à psql, note les dropdb."""

    def __init__(self, bases, lecture=0, suppression=0):
        self.bases = bases
        self.lecture = lecture
        self.suppression = suppression
        self.supprimees = []

    def __call__(self, cmd, **kw):
        if cmd[0] == "psql":
            sortie = "\n".join(self.bases) + "\n"
            return subprocess.CompletedProcess(cmd, self.lecture, sortie, "")
        if cmd[0] == "dropdb":
            self.supprimees.append(cmd[-1])
            return subprocess.CompletedProcess(cmd, self.suppression, "", "")
        raise AssertionError(f"commande inattendue : {cmd}")


class TestTheCleanup(unittest.TestCase):
    def setUp(self):
        self.mort = subprocess.Popen([sys.executable, "-c", "pass"])
        self.mort.wait()

    def test_it_drops_only_the_leftovers(self):
        bases = [
            "postgres",
            PREFIXE,
            f"{PREFIXE}_{self.mort.pid}",
            bpj.nom_de_base(PREFIXE),
            f"{PREFIXE}_{os.getppid()}",
        ]
        faux = Execution(bases)
        rendu = bpj.nettoyer_les_restes(PREFIXE, executer=faux)
        self.assertEqual(faux.supprimees, [f"{PREFIXE}_{self.mort.pid}"])
        self.assertEqual(rendu, [f"{PREFIXE}_{self.mort.pid}"])

    def test_an_unreadable_server_drops_nothing(self):
        faux = Execution([f"{PREFIXE}_{self.mort.pid}"], lecture=2)
        self.assertEqual(bpj.nettoyer_les_restes(PREFIXE, executer=faux), [])
        self.assertEqual(faux.supprimees, [])

    def test_a_refused_drop_is_not_reported(self):
        faux = Execution([f"{PREFIXE}_{self.mort.pid}"], suppression=1)
        self.assertEqual(bpj.nettoyer_les_restes(PREFIXE, executer=faux), [])
        self.assertEqual(faux.supprimees, [f"{PREFIXE}_{self.mort.pid}"])


if __name__ == "__main__":
    unittest.main()
