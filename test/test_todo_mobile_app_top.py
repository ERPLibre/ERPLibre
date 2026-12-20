#!/usr/bin/env python3
# © 2026 TechnoLibre (http://www.technolibre.ca)
# License AGPL-3.0 or later (http://www.gnu.org/licenses/agpl)
"""TODO › Exécution › Mobile › Classement RAM et CPU des applis du téléphone.

Aucun adb ne part : chaque sortie de `dumpsys meminfo`, de `top` et de
`dumpsys cpuinfo` est un texte écrit ici, l'exécuteur et l'horloge sont
doublés. Les paquets, numéros de série et chiffres sont inventés.

Ce que ces tests gardent :

- le repli d'un processus sur son paquet, au premier « : » ;
- meminfo sous ses deux formes : `123,456K:` (forme à virgules, PSS
  et RSS, le PSS d'abord ; RSS seul) et `123456 kB:` (antérieure), la
  section finie à la ligne qui n'est pas un processus, Total RAM et Used
  RAM ;
- top : l'en-tête aux crochets de tri collés, la capacité `800%cpu`, un
  refus de `-o` sans en-tête ;
- dumpsys cpuinfo : `+` et `-`, un nom qui porte un « : », la ligne TOTAL
  écartée ;
- le classement par paquet : sommes, nombre de processus, ordre, limite ;
- la lecture : top avant meminfo, cpuinfo en repli seulement, un appareil
  non autorisé sans meminfo, les durées par l'horloge ;
- l'entrée : aucun appareil prêt, les deux tableaux et ce qu'ils mesurent,
  Entrée qui relit, 0 qui revient, une réponse inconnue qui repose la
  question.
"""

import contextlib
import io
import sys
import unittest
from pathlib import Path
from unittest import mock

RACINE = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(RACINE))
sys.argv = ["todo.py"]

from script.todo import mobile_adb, mobile_menu, todo_i18n  # noqa: E402
from script.todo import mobile_app_top as top  # noqa: E402
from script.todo.todo import TODO  # noqa: E402

ADB = "/opt/inventé/platform-tools/adb"
SERIE = "TOPFAKE0001"
SERIE2 = "TOPFAKE0002"

DEVICES = f"""List of devices attached
{SERIE}            device usb:1-1 product:fauxprod model:PHONE_FAUX device:fauxdev transport_id:1
{SERIE2}           unauthorized usb:1-2 transport_id:2
"""

# Forme à virgules : RSS puis PSS, milliers séparés par des virgules.
MEMINFO_11 = """Applications Memory Usage (in Kilobytes):
Uptime: 1234567 Realtime: 2345678

Total RSS by process:
    412,000K: system (pid 1500)
    300,000K: com.exemple.notes (pid 4100 / activities)
    120,000K: com.exemple.notes:sync (pid 4120)

Total RSS by OOM adjustment:
    900,000K: Native

Total PSS by process:
    250,880K: system (pid 1500)
    204,800K: com.exemple.notes (pid 4100 / activities)
     51,200K: com.exemple.notes:sync (pid 4120)
    102,400K: org.exemple.cartes (pid 4200 / activities)
      1,024K: surfaceflinger (pid 600)

Total PSS by OOM adjustment:
    500,000K: Native
        250,880K: system (pid 1500)

Total RAM: 3,145,728K (status normal)
 Free RAM: 1,048,576K (  524,288K cached pss +   262,144K cached kernel +   262,144K free)
 Used RAM: 2,097,152K (1,572,864K used pss +   524,288K kernel)
 Lost RAM:    10,000K
"""

# Forme à virgules, RSS seul.
MEMINFO_RSS = """Applications Memory Usage (in Kilobytes):

Total RSS by process:
    307,200K: com.exemple.notes (pid 4100 / activities)
    204,800K: system (pid 1500)

Total RAM: 2,097,152K (status normal)
"""

# Forme antérieure : `kB`, sans virgule.
MEMINFO_ANCIEN = """Applications Memory Usage (kB):
Uptime: 1234567 Realtime: 2345678

Total PSS by process:
    153600 kB: com.exemple.notes (pid 3100 / activities)
     51200 kB: com.exemple.notes:remote (pid 3120)
    102400 kB: system (pid 900)

Total PSS by OOM adjustment:
    300000 kB: Native

Total RAM: 1048576 kB (status moderate)
 Used RAM: 524288 kB (400000 kB used pss + 124288 kB kernel)
"""

# toybox top : la colonne de tri entre crochets, collée à ses voisines.
TOP = """Tasks: 412 total,   1 running, 411 sleeping,   0 stopped,   0 zombie
  Mem:  3145728K total,  2097152K used,  1048576K free,    40960K buffers
 Swap:  1048576K total,        0K used,  1048576K free,  1048576K cached
800%cpu  20%user   0%nice  15%sys 765%idle   0%iow   0%irq   0%sirq   0%host
  PID USER        [%CPU]%MEM  RES NAME
 4100 u0_a201       25.0  6.5 300M com.exemple.notes
 4120 u0_a201        5.0  3.8 120M com.exemple.notes:sync
 1500 system        12.5 13.1 412M system_server
 4200 u0_a202        0.0  2.1  64M org.exemple.cartes
"""

TOP_REFUSE = "top: Unknown option 'o' (see \"top --help\")\n"

CPUINFO = """Load: 2.5 / 2.1 / 1.9
CPU usage from 60000ms to 0ms ago (2026-01-01 10:00:00.000 to 2026-01-01 10:01:00.000):
  18% 4100/com.exemple.notes: 12% user + 6% kernel / faults: 1200 minor
  9.5% 1500/system_server: 6% user + 3.5% kernel
  +2% 4130/com.exemple.notes:remote: 1% user + 1% kernel
  -0.5% 4300/org.exemple.cartes: 0.3% user + 0.2% kernel
31% TOTAL: 20% user + 10% kernel + 1% iowait
"""

NON_AUTORISE = (
    "error: device unauthorized.\nThis adb server's $ADB_VENDOR_KEYS is not set\n"
)


class Resultat:
    def __init__(self, code, sortie, erreur=""):
        self.returncode = code
        self.stdout = sortie
        self.stderr = erreur


class FauxRun:
    """Double de subprocess.run : `reponses` associe les arguments après
    l'exécutable à (code, sortie[, erreur]). Retient chaque argv."""

    def __init__(self, reponses):
        self.reponses = dict(reponses)
        self.appels = []

    def __call__(self, argv, **_kw):
        self.appels.append(list(argv))
        cle = " ".join(argv[1:])
        if cle not in self.reponses:
            raise AssertionError(f"commande imprévue : {cle}")
        return Resultat(*self.reponses[cle])

    def commandes(self):
        return [" ".join(a[1:]) for a in self.appels]


def cle(serie, args):
    return " ".join(["-s", serie] + args)


CLE_TOP = cle(SERIE, top.TOP_ARGS)
CLE_CPUINFO = cle(SERIE, top.CPUINFO_ARGS)
CLE_MEMINFO = cle(SERIE, top.MEMINFO_ARGS)


class Horloge:
    """time.monotonic doublé : chaque appel avance de `pas` secondes."""

    def __init__(self, pas=0.5):
        self.t = 0.0
        self.pas = pas

    def __call__(self):
        self.t += self.pas
        return self.t


class LePaquet(unittest.TestCase):
    def test_process_names_fold_into_their_package(self):
        self.assertEqual("com.exemple.notes", top.package_of("com.exemple.notes:sync"))
        self.assertEqual(
            "com.exemple.web",
            top.package_of("com.exemple.web:sandboxed_process0:org.exemple.Service0:0"),
        )
        self.assertEqual("surfaceflinger", top.package_of("surfaceflinger"))


class LaMemoire(unittest.TestCase):
    def test_android_11_prefers_pss_over_rss(self):
        genre, processus = top.parse_meminfo(MEMINFO_11)
        self.assertEqual("PSS", genre)
        self.assertEqual(
            [
                ("system", 1500, 250880),
                ("com.exemple.notes", 4100, 204800),
                ("com.exemple.notes:sync", 4120, 51200),
                ("org.exemple.cartes", 4200, 102400),
                ("surfaceflinger", 600, 1024),
            ],
            processus,
        )

    def test_rss_alone_is_read(self):
        genre, processus = top.parse_meminfo(MEMINFO_RSS)
        self.assertEqual("RSS", genre)
        self.assertEqual(
            [("com.exemple.notes", 4100, 307200), ("system", 1500, 204800)],
            processus,
        )

    def test_older_kb_form(self):
        genre, processus = top.parse_meminfo(MEMINFO_ANCIEN)
        self.assertEqual("PSS", genre)
        self.assertEqual(3, len(processus))
        self.assertEqual(("com.exemple.notes:remote", 3120, 51200), processus[1])

    def test_total_and_used_ram(self):
        self.assertEqual((3145728, 2097152), top.parse_total_ram(MEMINFO_11))
        self.assertEqual((1048576, 524288), top.parse_total_ram(MEMINFO_ANCIEN))
        self.assertEqual((2097152, None), top.parse_total_ram(MEMINFO_RSS))

    def test_empty_or_refused_output_reads_nothing(self):
        for texte in ("", None, NON_AUTORISE):
            with self.subTest(texte=texte):
                self.assertEqual((None, []), top.parse_meminfo(texte))
                self.assertEqual((None, None), top.parse_total_ram(texte))


class LeProcesseur(unittest.TestCase):
    def test_top_reads_its_columns_and_capacity(self):
        lignes, capacite = top.parse_top(TOP)
        self.assertEqual(800, capacite)
        self.assertEqual(
            [
                ("com.exemple.notes", 4100, 25.0),
                ("com.exemple.notes:sync", 4120, 5.0),
                ("system_server", 1500, 12.5),
                ("org.exemple.cartes", 4200, 0.0),
            ],
            lignes,
        )

    def test_top_refusing_its_options_has_no_header(self):
        self.assertEqual((None, None), top.parse_top(TOP_REFUSE))
        self.assertEqual((None, None), top.parse_top(""))

    def test_values_over_one_core_are_kept(self):
        """100 % vaut un cœur : un processus sur plusieurs cœurs dépasse 100."""
        sortie = TOP.replace(" 4200 u0_a202        0.0", " 4200 u0_a202      212.5")
        lignes, _capacite = top.parse_top(sortie)
        self.assertIn(212.5, [e[2] for e in lignes])
        cpuinfo = CPUINFO.replace("  18% 4100/", "  105% 4100/")
        self.assertIn(105.0, [e[2] for e in top.parse_cpuinfo(cpuinfo)])

    def test_cpuinfo_lines_and_total(self):
        self.assertEqual(
            [
                ("com.exemple.notes", 4100, 18.0),
                ("system_server", 1500, 9.5),
                ("com.exemple.notes:remote", 4130, 2.0),
                ("org.exemple.cartes", 4300, 0.5),
            ],
            top.parse_cpuinfo(CPUINFO),
        )
        self.assertEqual([], top.parse_cpuinfo(NON_AUTORISE))


class LeClassement(unittest.TestCase):
    def test_processes_fold_sum_and_sort(self):
        _genre, processus = top.parse_meminfo(MEMINFO_11)
        rangs = top.by_package(processus)
        self.assertEqual(
            [
                top.Rang("com.exemple.notes", 256000, 2),
                top.Rang("system", 250880, 1),
                top.Rang("org.exemple.cartes", 102400, 1),
                top.Rang("surfaceflinger", 1024, 1),
            ],
            rangs,
        )

    def test_limit_and_ties_by_name(self):
        entrees = [(f"com.exemple.app{i:02d}", i, 10) for i in range(20, 0, -1)]
        rangs = top.by_package(entrees, limite=15)
        self.assertEqual(15, len(rangs))
        self.assertEqual("com.exemple.app01", rangs[0].package)


class LaLecture(unittest.TestCase):
    def test_top_then_meminfo(self):
        run = FauxRun({CLE_TOP: (0, TOP), CLE_MEMINFO: (0, MEMINFO_11)})
        lecture = top.read(SERIE, adb=ADB, run=run, horloge=Horloge())
        self.assertEqual([CLE_TOP, CLE_MEMINFO], run.commandes())
        self.assertEqual("top", lecture.cpu_source)
        self.assertEqual(800, lecture.cpu_capacity)
        # Le processus à 0 % ne figure pas au classement du processeur.
        self.assertEqual(
            [
                top.Rang("com.exemple.notes", 30.0, 2),
                top.Rang("system_server", 12.5, 1),
            ],
            lecture.cpu,
        )
        self.assertEqual("PSS", lecture.ram_kind)
        self.assertEqual(250880 + 204800 + 51200 + 102400 + 1024, lecture.ram_sum_kb)
        self.assertEqual(3145728, lecture.total_ram_kb)
        self.assertEqual(0.5, lecture.cpu_s)
        self.assertEqual(0.5, lecture.ram_s)
        self.assertEqual("", lecture.error)

    def test_cpuinfo_when_top_refuses_its_options(self):
        run = FauxRun(
            {
                CLE_TOP: (1, "", TOP_REFUSE),
                CLE_CPUINFO: (0, CPUINFO),
                CLE_MEMINFO: (0, MEMINFO_ANCIEN),
            }
        )
        lecture = top.read(SERIE, adb=ADB, run=run, horloge=Horloge())
        self.assertEqual([CLE_TOP, CLE_CPUINFO, CLE_MEMINFO], run.commandes())
        self.assertEqual("cpuinfo", lecture.cpu_source)
        self.assertIsNone(lecture.cpu_capacity)
        self.assertEqual(top.Rang("com.exemple.notes", 20.0, 2), lecture.cpu[0])
        self.assertEqual("PSS", lecture.ram_kind)

    def test_cpuinfo_when_top_lists_no_process(self):
        run = FauxRun(
            {
                CLE_TOP: (0, TOP_REFUSE),
                CLE_CPUINFO: (0, CPUINFO),
                CLE_MEMINFO: (0, MEMINFO_RSS),
            }
        )
        lecture = top.read(SERIE, adb=ADB, run=run, horloge=Horloge())
        self.assertEqual("cpuinfo", lecture.cpu_source)
        self.assertEqual("RSS", lecture.ram_kind)

    def test_meminfo_read_when_top_answers_and_cpuinfo_fails(self):
        """Un top qui répond sans ligne de processus prouve que le shell
        répond : un cpuinfo en échec n'empêche pas de lire la RAM."""
        en_tete = TOP.split("  PID")[0] + "  PID USER        [%CPU]%MEM  RES NAME\n"
        run = FauxRun(
            {
                CLE_TOP: (0, en_tete),
                CLE_CPUINFO: (1, "", "Can't find service: cpuinfo\n"),
                CLE_MEMINFO: (0, MEMINFO_RSS),
            }
        )
        lecture = top.read(SERIE, adb=ADB, run=run, horloge=Horloge())
        self.assertEqual([CLE_TOP, CLE_CPUINFO, CLE_MEMINFO], run.commandes())
        self.assertIsNone(lecture.cpu_source)
        self.assertEqual("RSS", lecture.ram_kind)

    def test_unauthorized_device_skips_meminfo(self):
        run = FauxRun(
            {CLE_TOP: (1, "", NON_AUTORISE), CLE_CPUINFO: (1, "", NON_AUTORISE)}
        )
        lecture = top.read(SERIE, adb=ADB, run=run, horloge=Horloge())
        self.assertEqual([CLE_TOP, CLE_CPUINFO], run.commandes())
        self.assertIsNone(lecture.cpu_source)
        self.assertIsNone(lecture.ram_kind)
        self.assertEqual([], lecture.cpu)
        self.assertEqual([], lecture.ram)
        self.assertTrue(lecture.error.startswith("error: device unauthorized."))

    def test_meminfo_runs_with_a_longer_timeout(self):
        delais = {}

        def run(argv, **kw):
            delais[" ".join(argv[1:])] = kw.get("timeout")
            return Resultat(0, TOP if argv[-1].endswith("NAME") else MEMINFO_11)

        top.read(SERIE, adb=ADB, run=run, horloge=Horloge())
        self.assertEqual(top.MEMINFO_TIMEOUT, delais[CLE_MEMINFO])


class Base(unittest.TestCase):
    def setUp(self):
        self.addCleanup(setattr, todo_i18n, "_current_lang", todo_i18n._current_lang)
        todo_i18n._current_lang = "en"
        self.todo = TODO.__new__(TODO)

    def jouer(self, reponses, run):
        """(sortie, run, rendu) de l'entrée, `reponses` servant input()."""
        with (
            mock.patch.object(mobile_adb, "adb_path", return_value=ADB),
            mock.patch.object(mobile_adb.subprocess, "run", run),
            mock.patch("builtins.input", side_effect=list(reponses)),
            contextlib.redirect_stdout(io.StringIO()) as sortie,
        ):
            rendu = self.todo._mobile_app_top()
        return sortie.getvalue(), run, rendu


class LEntree(Base):
    def test_no_ready_device_reads_nothing(self):
        run = FauxRun(
            {"devices -l": (0, f"List of devices attached\n{SERIE2} unauthorized\n")}
        )
        sortie, run, rendu = self.jouer([], run)
        self.assertIsNone(rendu)
        self.assertEqual(["devices -l"], run.commandes())
        self.assertIn("No device ready.", sortie)
        self.assertIn("RSA key", sortie)

    def test_tables_then_enter_reads_again_then_back(self):
        run = FauxRun(
            {
                "devices -l": (0, DEVICES),
                CLE_TOP: (0, TOP),
                CLE_MEMINFO: (0, MEMINFO_11),
            }
        )
        sortie, run, rendu = self.jouer(["", "x", "0"], run)
        self.assertEqual(
            ["devices -l", CLE_TOP, CLE_MEMINFO, CLE_TOP, CLE_MEMINFO],
            run.commandes(),
        )
        self.assertEqual("top", rendu.cpu_source)
        # Le seul appareil prêt est pris d'office ; l'autre est nommé.
        self.assertIn(f"Device: {SERIE} [USB] PHONE FAUX", sortie)
        self.assertIn(f"{SERIE2} (unauthorized)", sortie)
        self.assertIn("RAM by app (PSS, as Android reports it), top 4:", sortie)
        self.assertIn("250.0  com.exemple.notes ×2", sortie)
        self.assertIn(
            "Total RAM: 3072.0 MB, used: 2048.0 MB; the processes Android lists:"
            " 596.0 MB.",
            sortie,
        )
        self.assertIn(
            "CPU by app (one top iteration: an instant sample), top 2:", sortie
        )
        self.assertIn("30.0  com.exemple.notes ×2", sortie)
        self.assertIn("the phone counts 800 % in all.", sortie)
        self.assertIn("Read on the phone in", sortie)
        self.assertIn("Unknown choice: x", sortie)

    def test_fallback_and_missing_ram_are_said(self):
        run = FauxRun(
            {
                "devices -l": (0, DEVICES),
                CLE_TOP: (1, "", TOP_REFUSE),
                CLE_CPUINFO: (0, CPUINFO),
                CLE_MEMINFO: (0, "Applications Memory Usage (in Kilobytes):\n"),
            }
        )
        sortie, _run, _rendu = self.jouer(["0"], run)
        self.assertIn("top refused its options: dumpsys cpuinfo", sortie)
        self.assertIn("100 % is one full core.", sortie)
        self.assertIn("No RAM reading", sortie)

    def test_french_labels(self):
        todo_i18n._current_lang = "fr"
        run = FauxRun(
            {
                "devices -l": (0, DEVICES),
                CLE_TOP: (1, "", NON_AUTORISE),
                CLE_CPUINFO: (1, "", NON_AUTORISE),
            }
        )
        sortie, _run, _rendu = self.jouer(["0"], run)
        self.assertIn("Aucune lecture du CPU", sortie)
        self.assertIn("Aucune lecture de la RAM", sortie)
        self.assertIn("⚠ adb: error: device unauthorized.", sortie)

    def test_menu_entry_18_dispatches(self):
        for langue, libelle in (
            ("fr", "[18] 📊 Mobile - Classement RAM et CPU des applis du téléphone"),
            ("en", "[18] 📊 Mobile - RAM and CPU ranking of the phone's apps"),
        ):
            with self.subTest(langue=langue):
                todo_i18n._current_lang = langue
                with (
                    mock.patch.object(
                        mobile_menu.click, "prompt", side_effect=["18", "0"]
                    ) as invite,
                    mock.patch.object(TODO, "_menu_header", return_value=""),
                    mock.patch.object(TODO, "_mobile_app_top") as entree,
                    contextlib.redirect_stdout(io.StringIO()),
                ):
                    self.assertIs(False, self.todo.prompt_execute_mobile())
                entree.assert_called_once_with()
                self.assertIn(libelle, invite.call_args_list[0][0][0])


if __name__ == "__main__":
    unittest.main()
