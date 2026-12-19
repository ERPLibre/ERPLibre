#!/usr/bin/env python3
# © 2026 TechnoLibre (http://www.technolibre.ca)
# License AGPL-3.0 or later (http://www.gnu.org/licenses/agpl)
"""Le test long de l'infrastructure d'appel mène une LISTE de courses.

`--courses système:scénario[:moteur],...` en nomme plusieurs, un seul
rapport les couvre, et `--paralleles N` en mène jusqu'à N à la fois dans
ce processus. Le plan annonce la durée totale estimée et sa source. Rien
ici ne crée de VM : les courses sont des faux, les horloges aussi, et
aucun processus ne part.
"""

import contextlib
import io
import json
import os
import shutil
import sys
import tempfile
import threading
import unittest
from pathlib import Path
from unittest import mock

sys.argv = ["todo.py"]

RACINE = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(RACINE))
sys.path.insert(0, str(RACINE / "long_test"))

import call_infra as lt  # noqa: E402
import descente  # noqa: E402

# Assez de place pour dix VM : la capacité ne limite rien.
LARGE = (64, 10 * (lt.MEMOIRE_MO + lt.MARGE_RAM_MO), 1000)


def _aucun_processus(argv, *args, **kwargs):
    raise AssertionError(f"processus lancé : {argv}")


def _sudo_inutile(paralleles, journal):
    return paralleles, False


def lancer(
    maison,
    *args,
    descentes=(),
    capacite=LARGE,
    mener_un=None,
    sudo=_sudo_inutile,
    garder_sudo=None,
):
    """`mener(args)` dans ce processus, sur un HOME vide, sans processus.

    `mener_un` remplace la course d'une VM ; `capacite` est celle de
    l'hôte ; `sudo` remplace `autoriser_sudo`, qui sinon lancerait sudo,
    et `garder_sudo`, quand il est donné, le fil qui renouvelle son jeton.
    Rend (code, sortie)."""
    sortie = io.StringIO()
    with contextlib.ExitStack() as pile:
        pile.enter_context(mock.patch.object(lt, "autoriser_sudo", side_effect=sudo))
        if garder_sudo is not None:
            pile.enter_context(
                mock.patch.object(lt, "garder_sudo", side_effect=garder_sudo)
            )
        pile.enter_context(mock.patch.dict(os.environ, {"HOME": maison}))
        pile.enter_context(
            mock.patch.object(descente, "autre_descente", lambda: list(descentes))
        )
        pile.enter_context(
            mock.patch.object(lt, "capacite_hote", return_value=capacite)
        )
        pile.enter_context(mock.patch.object(lt, "cle_publique", return_value="/k.pub"))
        pile.enter_context(mock.patch("subprocess.run", side_effect=_aucun_processus))
        pile.enter_context(mock.patch("subprocess.Popen", side_effect=_aucun_processus))
        if mener_un is not None:
            pile.enter_context(mock.patch.object(lt, "mener_un", side_effect=mener_un))
        pile.enter_context(contextlib.redirect_stdout(sortie))
        pile.enter_context(contextlib.redirect_stderr(io.StringIO()))
        code = lt.mener(list(args))
    return code, sortie.getvalue()


def ligne_verte(distro, scenario, variante=None):
    return {
        "distro": distro,
        "scenario": scenario,
        "variante": variante,
        "verdict": "OK",
    }


class LaListe(unittest.TestCase):
    def test_one_element_per_run(self):
        self.assertEqual(
            [("debian", "dev", None), ("arch", "prod", None)],
            lt.courses_de_liste("debian:dev,arch:prod"),
        )

    def test_an_engine_names_one_container_run(self):
        self.assertEqual(
            [("debian", "conteneur", "docker")],
            lt.courses_de_liste("debian:conteneur:docker"),
        )

    def test_an_omitted_engine_means_every_engine(self):
        self.assertEqual(
            lt.courses("debian", "conteneur"),
            lt.courses_de_liste("debian:conteneur"),
        )

    def test_every_field_accepts_tous(self):
        self.assertEqual(lt.courses(), lt.courses_de_liste("tous:tous"))
        self.assertEqual(lt.courses("tous", "dev"), lt.courses_de_liste("tous:dev"))

    def test_a_run_named_twice_runs_once_in_its_first_place(self):
        self.assertEqual(
            [("arch", "dev", None), ("debian", "dev", None)],
            lt.courses_de_liste("arch:dev, tous:dev ,arch:dev,"),
        )

    def test_each_run_key_names_that_run_only(self):
        for course in lt.courses():
            with self.subTest(course=course):
                cle = lt.cle_course(*course)
                self.assertEqual([course], lt.courses_de_liste(cle))

    def test_bad_lists_are_refused_with_a_reason(self):
        for texte, motif in (
            ("debian", "système:scénario"),
            ("debian:dev:docker:x", "système:scénario"),
            ("fedora:dev", "fedora"),
            ("debian:staging", "staging"),
            ("debian:conteneur:lxc", "lxc"),
            ("debian:dev:docker", "conteneur"),
            ("arch:odoo", "debian"),
            (" , ", "vide"),
        ):
            with self.subTest(texte=texte):
                with self.assertRaisesRegex(ValueError, motif):
                    lt.courses_de_liste(texte)


class LesDurees(unittest.TestCase):
    def setUp(self):
        self.dossier = tempfile.mkdtemp(prefix="longtest-call-infra-")
        self.addCleanup(shutil.rmtree, self.dossier, ignore_errors=True)

    def _rapport(self, nom, systemes, **champs):
        rapport = {"outil": "call_infra", "dry_run": False, "pid": 1}
        rapport.update(champs, systemes=systemes)
        with open(os.path.join(self.dossier, nom), "w", encoding="utf-8") as fh:
            json.dump(rapport, fh)

    def test_one_place_sums_the_runs(self):
        self.assertEqual(60, lt.duree_totale([30, 20, 10], 1))

    def test_each_run_takes_the_first_free_place(self):
        self.assertEqual(30, lt.duree_totale([30, 20, 10], 2))
        self.assertEqual(30, lt.duree_totale([30, 20, 10], 3))
        self.assertEqual(30, lt.duree_totale([30, 20, 10], 9))
        # Dans l'ordre de la liste, la plus longue partie en dernier.
        self.assertEqual(40, lt.duree_totale([10, 10, 30], 2))

    def test_several_places_start_the_longest_first(self):
        a_mener = [("a", "x", None), ("b", "y", None), ("c", "z", None)]
        durees = dict(zip(a_mener, (10, 30, 20)))
        self.assertEqual(a_mener, lt.ordre_de_lancement(a_mener, durees, 1))
        self.assertEqual(
            [a_mener[1], a_mener[2], a_mener[0]],
            lt.ordre_de_lancement(a_mener, durees, 2),
        )
        self.assertEqual(30, lt.duree_totale([durees[c] for c in a_mener[1:]], 2))

    def test_readable_durations(self):
        self.assertEqual("25 min", lt.duree_lisible(25 * 60))
        self.assertEqual("1 h 00", lt.duree_lisible(3600))
        self.assertEqual("2 h 05", lt.duree_lisible(2 * 3600 + 5 * 60))

    def test_every_scenario_has_a_constant(self):
        self.assertEqual(set(lt.SCENARIOS_NOMS), set(lt.DUREES_SCENARIO))

    def test_the_latest_green_measure_wins(self):
        self._rapport(
            "long-call-infra-19990101-000000.json",
            [dict(ligne_verte("debian", "dev"), duree_s=900)],
        )
        self._rapport(
            "long-call-infra-19990102-000000.json",
            [
                dict(ligne_verte("debian", "dev"), duree_s=1200),
                # Une course en échec s'arrête tôt : sa durée ne compte pas.
                dict(
                    ligne_verte("arch", "dev"),
                    verdict="ECHEC(vm)",
                    duree_s=30,
                ),
                dict(
                    ligne_verte("debian", "conteneur", "docker"),
                    duree_s=2000,
                ),
                # Une ligne d'avant la mesure n'a pas de durée.
                ligne_verte("arch", "prod"),
            ],
        )
        self._rapport(
            "long-call-infra-19990103-000000-dryrun.json",
            [dict(ligne_verte("debian", "dev"), duree_s=1)],
            dry_run=True,
        )
        self._rapport(
            "long-call-infra-19990104-000000.json",
            [dict(ligne_verte("debian", "dev"), duree_s=2)],
            outil="autre",
        )
        with open(os.path.join(self.dossier, "long-call-infra-1.json"), "w") as fh:
            fh.write("{illisible")
        self.assertEqual(
            {
                ("debian", "dev", None): 1200,
                ("debian", "conteneur", "docker"): 2000,
            },
            lt.durees_mesurees(self.dossier),
        )

    def test_the_source_of_each_duration_is_told(self):
        a_mener = [("debian", "dev", None), ("arch", "prod", None)]
        mesurees = {("debian", "dev", None): 600}
        durees, sources = lt.durees_estimees(a_mener, mesurees)
        self.assertEqual(
            {a_mener[0]: 600, a_mener[1]: lt.DUREES_SCENARIO["prod"]}, durees
        )
        self.assertEqual({a_mener[0]: "rapport", a_mener[1]: "constante"}, sources)
        _ordre, _d, total, source = lt.estimation(a_mener, 1, mesurees)
        self.assertEqual(600 + lt.DUREES_SCENARIO["prod"], total)
        self.assertIn("1 mesurée(s) par les rapports précédents", source)
        self.assertIn("1 d'après DUREES_SCENARIO", source)
        _ordre, _d, total, _s = lt.estimation(a_mener, 2, mesurees)
        self.assertEqual(lt.DUREES_SCENARIO["prod"], total)

    def test_no_report_means_the_constants(self):
        _o, _d, total, source = lt.estimation(lt.courses(), 1, {})
        self.assertEqual(
            sum(lt.DUREES_SCENARIO[s] for _d, s, _v in lt.courses()), total
        )
        self.assertNotIn("rapports", source)


class LaPlace(unittest.TestCase):
    """Chaque VM de plus compte sa mémoire et son disque écrit."""

    def _pour(self, vm):
        return (
            64,
            vm * lt.MEMOIRE_MO + lt.MARGE_RAM_MO,
            vm * lt.DISQUE_ECRIT_GO + lt.MARGE_DISQUE_GO,
        )

    def test_room_for_every_place(self):
        self.assertEqual((3, []), lt.paralleles_tenables(3, self._pour(3)))

    def test_the_ram_caps_the_places(self):
        coeurs, _ram, disque = self._pour(9)
        places, avis = lt.paralleles_tenables(4, (coeurs, self._pour(2)[1], disque))
        self.assertEqual(2, places)
        self.assertIn("au lieu de 4", avis[0])

    def test_the_disk_caps_the_places(self):
        coeurs, ram, _disque = self._pour(9)
        places, _avis = lt.paralleles_tenables(4, (coeurs, ram, self._pour(3)[2]))
        self.assertEqual(3, places)

    def test_never_under_one(self):
        """`plan_tient` refuse ensuite l'hôte qui n'en porte aucune."""
        places, _avis = lt.paralleles_tenables(3, (64, 0, 0))
        self.assertEqual(1, places)

    def test_more_vcpus_than_cores_only_warns(self):
        _c, ram, disque = self._pour(4)
        places, avis = lt.paralleles_tenables(4, (lt.VCPUS * 2, ram, disque))
        self.assertEqual(4, places)
        self.assertEqual(1, len(avis))
        self.assertIn("vCPU", avis[0])


class LOrdonnanceur(unittest.TestCase):
    """`mener_les_courses` : une place, dans ce fil ; plusieurs, des fils
    démons, `apres_course` toujours dans le fil appelant."""

    def test_one_place_runs_in_order_in_this_thread(self):
        vus, fils = [], set()

        def mener(c):
            fils.add(threading.get_ident())
            return {"c": c}

        lt.mener_les_courses(
            [(1,), (2,), (3,)], 1, mener, lambda c, li: vus.append(c) or True
        )
        self.assertEqual([(1,), (2,), (3,)], vus)
        self.assertEqual({threading.get_ident()}, fils)

    def test_a_refusal_stops_the_next_launches(self):
        menees = []
        lt.mener_les_courses(
            [(1,), (2,), (3,)],
            1,
            lambda c: menees.append(c),
            lambda c, li: c != (2,),
        )
        self.assertEqual([(1,), (2,)], menees)

    def test_never_more_than_n_at_once_and_n_reached(self):
        verrou = threading.Lock()
        etat = {"en_cours": 0, "max": 0}
        ensemble = threading.Barrier(3, timeout=5)
        appelant = threading.get_ident()
        apres = []

        def mener(c):
            with verrou:
                etat["en_cours"] += 1
                etat["max"] = max(etat["max"], etat["en_cours"])
            if c[0] < 3:
                # Les trois premières s'attendent : elles tournent ensemble.
                ensemble.wait()
            with verrou:
                etat["en_cours"] -= 1
            return {"c": c}

        def noter(c, ligne):
            apres.append((c, ligne["c"], threading.get_ident()))
            return True

        a_mener = [(i,) for i in range(7)]
        lt.mener_les_courses(a_mener, 3, mener, noter)
        self.assertEqual(3, etat["max"])
        self.assertEqual(a_mener, sorted(c for c, _l, _f in apres))
        self.assertTrue(all(c == li for c, li, _f in apres))
        self.assertEqual({appelant}, {f for _c, _l, f in apres})

    def test_a_refusal_lets_the_running_ones_finish(self):
        menees = []
        verrou = threading.Lock()

        def mener(c):
            with verrou:
                menees.append(c)
            return {"c": c}

        notees = []

        def noter(c, _ligne):
            notees.append(c)
            return False

        lt.mener_les_courses([(i,) for i in range(6)], 2, mener, noter)
        # Deux parties avant le premier refus, aucune après.
        self.assertEqual(2, len(menees))
        self.assertEqual(sorted(menees), sorted(notees))

    def test_a_crashing_run_is_a_failed_line(self):
        lignes = {}

        def mener(c):
            if c[1] == "prod":
                raise RuntimeError("boum")
            return ligne_verte(*c)

        lt.mener_les_courses(
            [("debian", "dev", None), ("debian", "prod", None)],
            2,
            mener,
            lambda c, li: lignes.setdefault(c, li) and True,
        )
        rate = lignes[("debian", "prod", None)]
        self.assertEqual("ECHEC(exception)", rate["verdict"])
        self.assertIn("boum", rate["details"]["exception"])
        self.assertEqual("OK", lignes[("debian", "dev", None)]["verdict"])

    def test_the_label_of_the_run_prefixes_its_lines(self):
        sortie = io.StringIO()

        def mener(c):
            lt.dire("      ✓ vm")
            return ligne_verte(*c)

        with contextlib.redirect_stdout(sortie):
            lt.mener_les_courses(
                [("debian", "conteneur", "docker"), ("arch", "dev", None)],
                2,
                mener,
                lambda c, li: True,
            )
            lt.dire("  sans étiquette")
        texte = sortie.getvalue()
        self.assertIn("      [debian conteneur docker] ✓ vm", texte)
        self.assertIn("      [arch dev] ✓ vm", texte)
        self.assertIn("]   sans étiquette", texte)


class LeRapportUnique(unittest.TestCase):
    def setUp(self):
        self.dossier = tempfile.mkdtemp(prefix="longtest-call-infra-")
        self.addCleanup(shutil.rmtree, self.dossier, ignore_errors=True)
        self.course = lt.Course(False, os.path.join(self.dossier, "x.log"))

    def _lu(self):
        with open(self.course.chemin, encoding="utf-8") as fh:
            return json.load(fh)

    def test_runs_from_several_threads_land_in_one_report(self):
        def course(i):
            for j in range(20):
                etage = {"niveau": 1, "nom": f"vm-{i}-{j}", "uuid": ""}
                self.course.inscrire(etage)
                self.course.noter({"i": i, "j": j})
                self.course.retirer(etage)

        fils = [threading.Thread(target=course, args=(i,)) for i in range(4)]
        for f in fils:
            f.start()
        for f in fils:
            f.join()
        rapport = self._lu()
        self.assertEqual(80, len(rapport["systemes"]))
        self.assertEqual([], rapport["etages"])

    def test_forgetting_bases_keeps_those_of_another_harness(self):
        for base in ("call_infra_odoo_1_2_a", "call_infra_odoo_1_20_a"):
            self.course.noter_base(base)
        self.course.oublier_odoo(["call_infra_odoo_1_2_a"])
        self.assertEqual(["call_infra_odoo_1_20_a"], self._lu()["odoo"]["bases"])
        self.course.oublier_odoo()
        self.assertEqual([], self._lu()["odoo"]["bases"])

    def test_a_frozen_report_is_no_longer_written(self):
        self.course.ecrire()
        self.course.figer()
        fil = threading.Thread(
            target=self.course.noter, args=({"tard": True},), daemon=True
        )
        fil.start()
        fil.join(0.2)
        self.assertTrue(fil.is_alive())
        self.assertEqual([], self._lu()["systemes"])

    def test_an_interrupted_write_keeps_the_previous_report(self):
        """Ctrl-C au milieu de `json.dump` sur le fil principal : le
        rapport précédent reste entier et lisible, et aucun voisin
        temporaire ne traîne dans le dossier des rapports."""
        self.course.inscrire({"niveau": 1, "nom": "vm-a", "uuid": "u"})

        def coupe(obj, fh, **kw):
            fh.write('{"outil": "tronqu')
            raise KeyboardInterrupt

        with mock.patch.object(lt.json, "dump", side_effect=coupe):
            with self.assertRaises(KeyboardInterrupt):
                self.course.noter({"tard": True})
        self.assertEqual(["vm-a"], [e["nom"] for e in self._lu()["etages"]])
        self.assertEqual(
            [os.path.basename(self.course.chemin)], os.listdir(self.dossier)
        )

    def test_undoing_one_run_leaves_the_others(self):
        for nom in ("vm-a", "vm-b"):
            self.course.inscrire({"niveau": 1, "nom": nom, "uuid": "u"})
        with (
            mock.patch.object(lt, "detruire_etage1", return_value=True) as d,
            mock.patch.object(lt, "retirer_alias"),
        ):
            self.assertTrue(lt.defaire_vm(self.course, ["vm-a"]))
        self.assertEqual(["vm-a"], [c.args[1] for c in d.call_args_list])
        self.assertEqual(["vm-b"], [e["nom"] for e in self._lu()["etages"]])
        with (
            mock.patch.object(lt, "detruire_etage1", return_value=False),
            mock.patch.object(lt, "retirer_alias"),
        ):
            self.assertFalse(lt.defaire_vm(self.course, ["vm-b"]))
            self.assertTrue(lt.defaire_vm(self.course, ["vm-c"]))


class LeHarnaisParBase(unittest.TestCase):
    def test_two_harnesses_of_one_launch_use_two_folders(self):
        """Les harnais `odoo` et `migration` d'un lancement prennent la
        lettre « a » tous deux : leurs dossiers suivent la base."""
        dossier = tempfile.mkdtemp(prefix="longtest-call-infra-")
        self.addCleanup(shutil.rmtree, dossier, ignore_errors=True)
        course = mock.Mock(identifiant="1_19990101000000")
        vus = []
        with (
            mock.patch.object(
                lt.mso, "versions_installees", return_value={18: mock.Mock()}
            ),
            mock.patch.object(lt.mso, "construire_gabarit"),
            mock.patch.object(lt.mso, "copier_gabarit"),
            mock.patch.object(
                lt.mso,
                "demarrer_serveur",
                side_effect=lambda v, b, r: vus.append(str(r)) or mock.Mock(),
            ),
        ):
            lt.Harnais(dossier, lt.identifiant_de(course), course).preparer()
            lt.Harnais(
                dossier,
                lt.identifiant_migration(course),
                course,
                lettres=("a",),
            ).preparer()
        self.assertEqual(4, len(set(vus)))
        for chemin in vus:
            with self.subTest(chemin=chemin):
                # Le défaire reconnaît ses serveurs à ce préfixe.
                self.assertTrue(chemin.startswith(os.path.join(dossier, "odoo-")))


class LEntreeSsh(unittest.TestCase):
    """Chaque course résout sa VM par ~/.ssh/config pendant que les
    autres y écrivent : le fichier est remplacé d'un seul geste, jamais
    vidé puis réécrit en place."""

    def setUp(self):
        from script.todo.todo import TODO

        self.maison = Path(tempfile.mkdtemp(prefix="longtest-call-infra-"))
        self.addCleanup(shutil.rmtree, self.maison, ignore_errors=True)
        patch = mock.patch.dict(os.environ, {"HOME": str(self.maison)})
        patch.start()
        self.addCleanup(patch.stop)
        self.todo = TODO.__new__(TODO)
        (self.maison / ".ssh").mkdir()
        self.cfg = self.maison / ".ssh" / "config"

    def ecrire(self, *noms, also_drop=()):
        with contextlib.redirect_stdout(io.StringIO()):
            self.todo._write_ssh_config_entry(
                list(noms), "u", "192.0.2.21", also_drop=also_drop
            )

    def test_a_reader_never_sees_a_truncated_file(self):
        """Au moment où le nouveau fichier prend sa place, l'ancien est
        encore entier : un ssh lancé à cet instant y trouve son alias."""
        self.ecrire("long-call-infra-debian-dev")
        vrai = os.replace
        lus = []

        def espion(src, dst):
            lus.append(Path(dst).read_text(encoding="utf-8"))
            vrai(src, dst)

        with mock.patch.object(os, "replace", side_effect=espion):
            self.ecrire("long-call-infra-arch-dev")
            self.ecrire(also_drop=("long-call-infra-arch-dev",))
        self.assertEqual(2, len(lus))
        for avant in lus:
            self.assertIn("Host long-call-infra-debian-dev", avant)
        texte = self.cfg.read_text(encoding="utf-8")
        self.assertIn("Host long-call-infra-debian-dev", texte)
        self.assertNotIn("arch", texte)
        self.assertEqual(0o600, self.cfg.stat().st_mode & 0o777)
        self.assertEqual(["config"], os.listdir(self.cfg.parent))

    def test_a_linked_config_stays_a_link(self):
        vrai = self.maison / "dotfiles-ssh-config"
        vrai.write_text("Host autre\n    HostName 192.0.2.30\n")
        self.cfg.symlink_to(vrai)
        self.ecrire("long-call-infra-debian-dev")
        self.assertTrue(self.cfg.is_symlink())
        texte = vrai.read_text(encoding="utf-8")
        self.assertIn("Host autre", texte)
        self.assertIn("Host long-call-infra-debian-dev", texte)

    def test_a_failed_write_keeps_the_old_file(self):
        self.ecrire("long-call-infra-debian-dev")
        avant = self.cfg.read_text(encoding="utf-8")
        with mock.patch.object(os, "replace", side_effect=OSError("plein")):
            with self.assertRaises(OSError):
                self.ecrire("long-call-infra-arch-dev")
        self.assertEqual(avant, self.cfg.read_text(encoding="utf-8"))
        self.assertEqual(["config"], os.listdir(self.cfg.parent))


class LaLigneDeCommande(unittest.TestCase):
    def setUp(self):
        self.maison = tempfile.mkdtemp(prefix="longtest-call-infra-")
        self.addCleanup(shutil.rmtree, self.maison, ignore_errors=True)
        self.dossier = os.path.join(self.maison, ".erplibre/longtest")

    def _rapports(self, suffixe=".json"):
        return sorted(
            os.path.join(self.dossier, f)
            for f in os.listdir(self.dossier)
            if f.endswith(suffixe) and not f.endswith("-dryrun.json")
        )

    @staticmethod
    def _courses(sortie):
        return [
            ligne.split("── ", 1)[1].strip()
            for ligne in sortie.splitlines()
            if "── " in ligne
        ]

    def test_the_plan_of_a_list(self):
        code, sortie = lancer(
            self.maison,
            "--dry-run",
            "--courses",
            "arch:prod,debian:conteneur:docker",
        )
        self.assertEqual(0, code, sortie)
        self.assertEqual(
            ["arch latest (prod)", "debian 13 (conteneur docker)"],
            self._courses(sortie),
        )
        self.assertIn("--name long-call-infra-arch-prod", sortie)
        self.assertIn("--name long-call-infra-debian-conteneur-docker", sortie)
        total = lt.DUREES_SCENARIO["prod"] + lt.DUREES_SCENARIO["conteneur"]
        self.assertIn(
            f"durée estimée : ~{lt.duree_lisible(total)} pour 2 course(s),"
            " l'une après l'autre",
            sortie,
        )
        self.assertIn("2 d'après DUREES_SCENARIO", sortie)

    def test_the_plan_in_parallel_starts_the_longest_first(self):
        code, sortie = lancer(
            self.maison,
            "--dry-run",
            "--courses",
            "debian:dev,debian:migration,arch:dev",
            "--paralleles",
            "2",
        )
        self.assertEqual(0, code, sortie)
        self.assertEqual(
            ["debian 13 (migration)", "debian 13 (dev)", "arch latest (dev)"],
            self._courses(sortie),
        )
        total = lt.DUREES_SCENARIO["migration"]
        self.assertIn(f"~{lt.duree_lisible(total)} pour 3 course(s)", sortie)
        self.assertIn("2 à la fois", sortie)

    def test_the_plan_says_a_measured_duration(self):
        os.makedirs(self.dossier)
        with open(
            os.path.join(self.dossier, "long-call-infra-19990101-000000.json"),
            "w",
            encoding="utf-8",
        ) as fh:
            json.dump(
                {
                    "outil": "call_infra",
                    "dry_run": False,
                    "pid": 1,
                    "etages": [],
                    "systemes": [dict(ligne_verte("arch", "dev"), duree_s=600)],
                },
                fh,
            )
        code, sortie = lancer(self.maison, "--dry-run", "--courses", "arch:dev")
        self.assertEqual(0, code, sortie)
        self.assertIn("durée estimée : ~10 min", sortie)
        self.assertIn("1 mesurée(s) par les rapports précédents", sortie)

    def test_a_host_too_small_caps_the_places(self):
        capacite = (64, 2 * lt.MEMOIRE_MO + lt.MARGE_RAM_MO, 1000)
        code, sortie = lancer(
            self.maison, "--dry-run", "--paralleles", "5", capacite=capacite
        )
        self.assertEqual(0, code, sortie)
        self.assertIn("2 course(s) à la fois au lieu de 5", sortie)
        self.assertIn("2 à la fois", sortie)

    def test_refusals(self):
        for args, motif in (
            (("--courses", "debian:dev", "--distro", "arch"), "remplace"),
            (("--courses", "arch:odoo"), "debian"),
            (("--paralleles", "0"), "1 au moins"),
            (("--garder", "--courses", "debian:dev,arch:dev"), "UNE course"),
        ):
            with self.subTest(args=args):
                code, sortie = lancer(self.maison, *args, mener_un=AssertionError)
                self.assertEqual(1, code)
                self.assertIn(motif, sortie)

    def test_keeping_one_run_of_a_list(self):
        menees = []
        code, _s = lancer(
            self.maison,
            "--garder",
            "--courses",
            "debian:dev",
            mener_un=lambda c, d, s, v=None: (
                menees.append((d, s, v)) or ligne_verte(d, s, v)
            ),
        )
        self.assertEqual(0, code)
        self.assertEqual([("debian", "dev", None)], menees)

    def test_another_long_test_refuses_the_run(self):
        code, sortie = lancer(
            self.maison,
            "--courses",
            "debian:dev",
            descentes=(4242,),
            mener_un=AssertionError,
        )
        self.assertEqual(1, code)
        self.assertIn("4242", sortie)

    def test_a_vm_left_by_a_previous_run_refuses_the_run(self):
        os.makedirs(self.dossier)
        with open(
            os.path.join(self.dossier, "long-call-infra-19990101-000000.json"),
            "w",
            encoding="utf-8",
        ) as fh:
            json.dump(
                {
                    "outil": "call_infra",
                    "dry_run": False,
                    "pid": 1,
                    "etages": [
                        {
                            "niveau": 1,
                            "nom": "long-call-infra-debian-dev",
                            "uuid": "aaaa",
                            "alias": "long-call-infra-debian-dev",
                            "cree": True,
                        }
                    ],
                },
                fh,
            )
        code, sortie = lancer(
            self.maison, "--courses", "arch:dev", mener_un=AssertionError
        )
        self.assertEqual(1, code)
        self.assertIn("long-call-infra-debian-dev", sortie)
        self.assertIn("--detruire", sortie)

    def test_parallel_runs_write_one_report(self):
        verrou = threading.Lock()
        fils = set()

        def mener_un(course, d, s, v=None):
            with verrou:
                fils.add(threading.get_ident())
            return ligne_verte(d, s, v)

        code, sortie = lancer(self.maison, "--paralleles", "3", mener_un=mener_un)
        self.assertEqual(0, code, sortie)
        (chemin,) = self._rapports()
        with open(chemin, encoding="utf-8") as fh:
            rapport = json.load(fh)
        self.assertEqual(3, rapport["paralleles"])
        self.assertEqual(
            sorted(lt.courses(), key=str),
            sorted(
                (
                    (li["distro"], li["scenario"], li["variante"])
                    for li in rapport["systemes"]
                ),
                key=str,
            ),
        )
        self.assertTrue(all("duree_s" in li for li in rapport["systemes"]))
        self.assertNotIn(threading.get_ident(), fils)

    def test_each_run_records_its_duration(self):
        horloge = iter([0, 120, 1000, 1600])
        with mock.patch.object(lt.time, "monotonic", lambda: next(horloge)):
            code, _s = lancer(
                self.maison,
                "--courses",
                "debian:dev,arch:dev",
                mener_un=lambda c, d, s, v=None: ligne_verte(d, s, v),
            )
        self.assertEqual(0, code)
        (chemin,) = self._rapports()
        with open(chemin, encoding="utf-8") as fh:
            lignes = json.load(fh)["systemes"]
        self.assertEqual([120, 600], [li["duree_s"] for li in lignes])
        # La mesure sert l'estimation suivante.
        mesurees = lt.durees_mesurees(self.dossier)
        self.assertEqual(600, mesurees[("arch", "dev", None)])

    def test_ctrl_c_names_every_vm_left_and_the_undo(self):
        def mener_un(course, d, s, v=None):
            nom = lt.nom_vm(d, s, v)
            course.inscrire({"niveau": 1, "nom": nom, "uuid": "u", "alias": nom})
            if s == "prod":
                raise KeyboardInterrupt
            return ligne_verte(d, s, v)

        with (
            mock.patch.object(lt, "detruire_etage1", return_value=True),
            mock.patch.object(lt, "retirer_alias"),
        ):
            code, sortie = lancer(
                self.maison,
                "--courses",
                "debian:dev,debian:prod,arch:dev",
                mener_un=mener_un,
            )
        self.assertEqual(130, code)
        self.assertIn("long-call-infra-debian-prod", sortie)
        self.assertIn("--detruire", sortie)
        (chemin,) = self._rapports()
        with open(chemin, encoding="utf-8") as fh:
            rapport = json.load(fh)
        # La VM de la course finie est défaite, celle de l'interrompue
        # reste au rapport pour `--detruire` ; la suivante n'est pas partie.
        self.assertEqual(
            ["long-call-infra-debian-prod"],
            [e["nom"] for e in rapport["etages"]],
        )

    def test_the_old_options_still_work(self):
        menees = []
        code, _s = lancer(
            self.maison,
            "--scenario",
            "conteneur",
            "--moteur",
            "podman",
            mener_un=lambda c, d, s, v=None: (
                menees.append((d, s, v)) or ligne_verte(d, s, v)
            ),
        )
        self.assertEqual(0, code)
        self.assertEqual([("debian", "conteneur", "podman")], menees)


class LeSudoPartage(unittest.TestCase):
    """Les courses parallèles partagent une autorisation sudo, demandée une
    fois avant leur départ. `lancer` est un faux : sudo ne part jamais."""

    def setUp(self):
        self.journal = os.path.join(tempfile.mkdtemp(prefix="sudo-"), "j.log")
        self.addCleanup(
            shutil.rmtree, os.path.dirname(self.journal), ignore_errors=True
        )
        self.appels = []

    def faux(self, codes):
        """Un lancer qui note chaque argv et rend le code que `codes`
        associe à « -n » ou « -v », ou lève l'exception qu'il y range."""

        def lancer(argv, **_kwargs):
            self.appels.append(argv)
            code = codes["-n" if "-n" in argv else "-v"]
            if isinstance(code, BaseException):
                raise code
            return mock.Mock(returncode=code)

        return lancer

    def autoriser(self, paralleles, codes, euid=1000, sudo="/usr/bin/sudo"):
        with contextlib.redirect_stdout(io.StringIO()) as sortie:
            rendu = lt.autoriser_sudo(
                paralleles,
                self.journal,
                lancer=self.faux(codes),
                euid=lambda: euid,
                trouver=lambda _nom: sudo,
            )
        return rendu, sortie.getvalue()

    def test_a_valid_token_asks_no_password(self):
        rendu, sortie = self.autoriser(3, {"-n": 0, "-v": 1})
        self.assertEqual((3, True), rendu)
        self.assertEqual([["sudo", "-n", "true"]], self.appels)
        self.assertEqual("", sortie)

    def test_the_password_is_asked_once_then_kept(self):
        rendu, sortie = self.autoriser(3, {"-n": 1, "-v": 0})
        self.assertEqual((3, True), rendu)
        self.assertEqual([["sudo", "-n", "true"], ["sudo", "-v"]], self.appels)
        self.assertIn("une fois pour les 3 courses", sortie)

    def test_a_refusal_runs_the_courses_one_at_a_time(self):
        for refus in (1, KeyboardInterrupt(), OSError("sans terminal")):
            with self.subTest(refus=refus):
                self.appels.clear()
                rendu, sortie = self.autoriser(3, {"-n": 1, "-v": refus})
                self.assertEqual((1, False), rendu)
                self.assertIn("une à la fois", sortie)

    def test_root_no_sudo_or_one_place_ask_nothing(self):
        for paralleles, euid, sudo in ((3, 0, "/usr/bin/sudo"), (3, 1000, None)):
            with self.subTest(euid=euid, sudo=sudo):
                rendu, _s = self.autoriser(
                    paralleles, {"-n": 1, "-v": 1}, euid=euid, sudo=sudo
                )
                self.assertEqual((3, False), rendu)
        rendu, _s = self.autoriser(1, {"-n": 1, "-v": 1})
        self.assertEqual((1, False), rendu)
        self.assertEqual([], self.appels)

    def test_the_token_is_renewed_until_stopped(self):
        deux = threading.Event()

        def renouveler(argv, **_kwargs):
            self.appels.append(argv)
            if len(self.appels) >= 2:
                deux.set()
            raise OSError("un échec ne dit rien")

        arret = lt.garder_sudo(lancer=renouveler, intervalle=0.001)
        self.assertTrue(deux.wait(5))
        arret.set()
        threading.Event().wait(0.05)
        vus = len(self.appels)
        threading.Event().wait(0.05)
        self.assertEqual(vus, len(self.appels))
        self.assertTrue(all(a == ["sudo", "-n", "-v"] for a in self.appels))


class LeSudoDuLancement(unittest.TestCase):
    def setUp(self):
        self.maison = tempfile.mkdtemp(prefix="longtest-call-infra-")
        self.addCleanup(shutil.rmtree, self.maison, ignore_errors=True)
        self.arrets = []

    def garder(self):
        arret = threading.Event()
        self.arrets.append(arret)
        return arret

    def _rapport(self):
        dossier = os.path.join(self.maison, ".erplibre/longtest")
        (nom,) = [f for f in os.listdir(dossier) if f.endswith(".json")]
        with open(os.path.join(dossier, nom), encoding="utf-8") as fh:
            return json.load(fh)

    def test_the_plan_asks_no_sudo(self):
        sudo = mock.Mock(side_effect=AssertionError("sudo au plan"))
        code, _s = lancer(self.maison, "--dry-run", "--paralleles", "3", sudo=sudo)
        self.assertEqual(0, code)
        sudo.assert_not_called()

    def test_the_token_is_kept_while_the_courses_run(self):
        code, _s = lancer(
            self.maison,
            "--courses",
            "debian:dev,arch:dev",
            "--paralleles",
            "2",
            mener_un=lambda c, d, s, v=None: ligne_verte(d, s, v),
            sudo=lambda paralleles, journal: (paralleles, True),
            garder_sudo=self.garder,
        )
        self.assertEqual(0, code)
        self.assertEqual(1, len(self.arrets))
        self.assertTrue(self.arrets[0].is_set())
        self.assertEqual(2, self._rapport()["paralleles"])

    def test_ctrl_c_stops_the_renewal(self):
        def mener_un(course, d, s, v=None):
            raise KeyboardInterrupt

        code, _s = lancer(
            self.maison,
            "--courses",
            "debian:dev",
            mener_un=mener_un,
            sudo=lambda paralleles, journal: (paralleles, True),
            garder_sudo=self.garder,
        )
        self.assertEqual(130, code)
        self.assertTrue(self.arrets[0].is_set())

    def test_a_refused_sudo_runs_one_at_a_time(self):
        fils = set()

        def mener_un(course, d, s, v=None):
            fils.add(threading.get_ident())
            return ligne_verte(d, s, v)

        code, sortie = lancer(
            self.maison,
            "--courses",
            "debian:dev,arch:dev",
            "--paralleles",
            "2",
            mener_un=mener_un,
            sudo=lambda paralleles, journal: (1, False),
            garder_sudo=self.garder,
        )
        self.assertEqual(0, code)
        self.assertEqual([], self.arrets)
        self.assertEqual({threading.get_ident()}, fils)
        self.assertEqual(1, self._rapport()["paralleles"])
        self.assertIn("l'une après l'autre", sortie)


if __name__ == "__main__":
    unittest.main()
