#!/usr/bin/env python3
# © 2026 TechnoLibre (http://www.technolibre.ca)
# License AGPL-3.0 or later (http://www.gnu.org/licenses/agpl)
"""Les unités systemd de la surveillance, le choix de l'interpréteur, son
état et ses plans. Aucune commande ne tourne : `lancer` est un faux qui rend
des sorties fabriquées, et les fichiers vivent dans un dossier temporaire."""

import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from unittest import mock

sys.argv = ["todo.py"]
from script.todo import system_watch_copie as swc  # noqa: E402
from script.todo import system_watch_service as sws  # noqa: E402

PYTHON = "/usr/bin/python3.12"
COPIE = "/srv/exemple/.local/share/erplibre/system_watch.py"

SERVICE = (
    "[Unit]\n"
    "Description=ERPLibre system watch\n"
    "\n"
    "[Service]\n"
    "Type=oneshot\n"
    "ExecStart=/usr/bin/python3.12 -I"
    " /srv/exemple/.local/share/erplibre/system_watch.py --once\n"
    "SyslogIdentifier=erplibre-system-watch\n"
    "Nice=19\n"
    "IOSchedulingClass=best-effort\n"
    "IOSchedulingPriority=7\n"
    "CPUSchedulingPolicy=idle\n"
    "MemoryMax=100M\n"
    "TimeoutStartSec=60s\n"
)

TIMER = (
    "[Unit]\n"
    "Description=ERPLibre system watch timer\n"
    "\n"
    "[Timer]\n"
    "OnStartupSec=2min\n"
    "OnUnitInactiveSec=60s\n"
    "AccuracySec=10s\n"
    "\n"
    "[Install]\n"
    "WantedBy=timers.target\n"
)

ENTREE_JOURNAL = {
    "__REALTIME_TIMESTAMP": "1793669803549392",
    "MESSAGE": "appli (pid 4242): 91% of its open file limit",
    "SYSLOG_IDENTIFIER": "erplibre-system-watch",
}


def faux(sorties, vus=None, exc=None):
    """Un `lancer` qui note chaque appel dans `vus` et rend, pour un argv,
    la sortie (stdout, code) de `sorties` dont la clé est le début de cet
    argv, la plus longue d'abord ; code 1 et stdout vide sinon."""

    def lancer(cmd, **kw):
        if vus is not None:
            vus.append((list(cmd), kw))
        if exc is not None:
            raise exc
        for cle in sorted(sorties, key=len, reverse=True):
            if tuple(cmd[: len(cle)]) == cle:
                out, rc = sorties[cle]
                return subprocess.CompletedProcess(cmd, rc, out, "")
        return subprocess.CompletedProcess(cmd, 1, "", "")

    return lancer


class TestTextes(unittest.TestCase):
    def test_service_text_is_exact(self):
        self.assertEqual(sws.texte_service(PYTHON, COPIE), SERVICE)

    def test_timer_text_is_exact(self):
        self.assertEqual(sws.texte_timer(), TIMER)

    def test_service_quotes_a_path_with_a_space_and_escapes(self):
        texte = sws.texte_service(PYTHON, "/srv/un dossier/50%/$x/w.py")
        ligne = [x for x in texte.splitlines() if x.startswith("ExecStart=")]
        self.assertEqual(
            ligne,
            ['ExecStart=/usr/bin/python3.12 -I "/srv/un dossier/50%%/$$x/w.py" --once'],
        )

    def test_executable_keeps_its_dollar(self):
        # systemd ne substitue aucune variable dans le chemin de
        # l'exécutable : « $$ » y resterait tel quel.
        texte = sws.texte_service("/opt/a b/50%/$x/python3", COPIE)
        ligne = [x for x in texte.splitlines() if x.startswith("ExecStart=")]
        self.assertEqual(
            ligne,
            ['ExecStart="/opt/a b/50%%/$x/python3" -I ' + COPIE + " --once"],
        )

    def test_service_refuses_a_control_character(self):
        with self.assertRaises(ValueError):
            sws.texte_service(PYTHON, "/srv/exemple\n[Service]/w.py")
        with self.assertRaises(ValueError):
            sws.texte_service("/opt/py\nthon3", COPIE)

    def test_exec_start_round_trip(self):
        for python, copie in (
            (PYTHON, COPIE),
            ("/opt/a b/$y%/python3", '/srv/un dossier/50%/$x/a"b\\c.py'),
        ):
            texte = sws.texte_service(python, copie)
            valeur = sws.lire_exec_start(texte)
            self.assertEqual(
                sws.mots_exec_start(valeur), [python, "-I", copie, "--once"]
            )

    def test_read_exec_start_absent(self):
        self.assertIsNone(sws.lire_exec_start("[Unit]\nDescription=x\n"))
        self.assertIsNone(sws.lire_exec_start(None))


class TestChemins(unittest.TestCase):
    def test_defaults_under_home(self):
        c = sws.chemins({"HOME": "/srv/exemple"})
        self.assertEqual(
            c,
            {
                "copie": "/srv/exemple/.local/share/erplibre/system_watch.py",
                "service": "/srv/exemple/.config/systemd/user/"
                "erplibre-system-watch.service",
                "timer": "/srv/exemple/.config/systemd/user/"
                "erplibre-system-watch.timer",
                "etat": "/srv/exemple/.local/state/erplibre/system_watch.json",
                "reglages": "/srv/exemple/.config/erplibre/system_watch.conf",
            },
        )

    def test_xdg_variables_are_respected(self):
        c = sws.chemins(
            {
                "HOME": "/srv/exemple",
                "XDG_DATA_HOME": "/srv/donnees",
                "XDG_CONFIG_HOME": "/srv/conf",
                "XDG_STATE_HOME": "/srv/etat",
            }
        )
        self.assertEqual(c["copie"], "/srv/donnees/erplibre/system_watch.py")
        self.assertEqual(
            c["service"],
            "/srv/conf/systemd/user/erplibre-system-watch.service",
        )
        self.assertEqual(
            c["timer"], "/srv/conf/systemd/user/erplibre-system-watch.timer"
        )
        self.assertEqual(c["etat"], "/srv/etat/erplibre/system_watch.json")
        self.assertEqual(c["reglages"], "/srv/conf/erplibre/system_watch.conf")

    def test_relative_xdg_values_are_ignored(self):
        c = sws.chemins({"HOME": "/srv/exemple", "XDG_DATA_HOME": "relatif"})
        self.assertEqual(
            c["copie"], "/srv/exemple/.local/share/erplibre/system_watch.py"
        )

    def test_state_and_settings_agree_with_the_copy(self):
        environ = {"HOME": "/srv/exemple", "XDG_STATE_HOME": "/srv/etat"}
        c = sws.chemins(environ)
        self.assertEqual(
            {k: c[k] for k in ("etat", "reglages")},
            swc.chemins_surveillance(environ),
        )


class TestChoisirPython(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.tmp)
        self.home = os.path.join(self.tmp, "home")
        os.makedirs(self.home)

    def executable(self, chemin):
        chemin = os.path.join(self.tmp, chemin)
        os.makedirs(os.path.dirname(chemin), exist_ok=True)
        with open(chemin, "w") as fh:
            fh.write("#!/bin/sh\n")
        os.chmod(chemin, 0o755)
        return chemin

    def lien(self, chemin, cible):
        chemin = os.path.join(self.tmp, chemin)
        os.makedirs(os.path.dirname(chemin), exist_ok=True)
        os.symlink(cible, chemin)
        return chemin

    def choisir(self, candidats, versions=None, vus=None):
        versions = versions or {}

        def lancer(cmd, **kw):
            if vus is not None:
                vus.append((list(cmd), kw))
            out = versions.get(cmd[0], "(3, 12)\n")
            return subprocess.CompletedProcess(cmd, 0, out, "")

        return sws.choisir_python(candidats, home=self.home, lancer=lancer)

    def test_checks_the_realpath_and_returns_the_candidate(self):
        # Le lien stable est rendu : ExecStart ne fige jamais une version
        # mineure, qu'une mise à jour de la distribution efface.
        reel = self.executable("usr/bin/python3.14")
        lien = self.lien("usr/bin/python3", "python3.14")
        vus = []
        self.assertEqual(self.choisir((lien,), vus=vus), lien)
        self.assertEqual(
            vus[0][0],
            [reel, "-I", "-c", "import sys; print(sys.version_info[:2])"],
        )
        self.assertEqual(vus[0][1]["timeout"], 5)

    def test_refuses_a_path_under_home(self):
        sous_home = self.executable("home/bin/python3")
        self.assertIsNone(self.choisir((sous_home,)))

    def test_refuses_a_link_that_resolves_under_home(self):
        reel = self.executable(
            "home/.local/share/mise/installs/python/3.12/bin/python3"
        )
        lien = self.lien("usr/local/bin/python3", reel)
        self.assertIsNone(self.choisir((lien,)))

    def test_refuses_mise_and_shims_outside_home(self):
        mise = self.executable("opt/mise/installs/python/3.12/bin/python3")
        shim = self.executable("opt/pyenv/shims/python3")
        self.assertIsNone(self.choisir((mise, shim)))

    def test_refuses_a_venv(self):
        venv = self.executable("opt/venv/bin/python3")
        cache = self.executable("opt/.venv/bin/python3")
        nomme = self.executable("opt/appli/bin/python3")
        with open(os.path.join(self.tmp, "opt/appli/pyvenv.cfg"), "w") as f:
            f.write("home = /usr/bin\n")
        self.assertIsNone(self.choisir((venv, cache, nomme)))

    def test_refuses_an_old_version_then_takes_the_next(self):
        vieux = self.executable("usr/bin/python3")
        neuf = self.executable("usr/local/bin/python3")
        self.assertEqual(
            self.choisir((vieux, neuf), versions={vieux: "(3, 6)\n"}), neuf
        )

    def test_accepts_exactly_3_8(self):
        p = self.executable("usr/bin/python3")
        self.assertEqual(self.choisir((p,), versions={p: "(3, 8)\n"}), p)

    def test_refuses_a_missing_file_and_a_non_executable(self):
        absent = os.path.join(self.tmp, "usr/bin/python3")
        texte = self.executable("usr/local/bin/python3")
        os.chmod(texte, 0o644)
        self.assertIsNone(self.choisir((absent, texte)))

    def test_refuses_an_interpreter_that_fails_or_hangs(self):
        p = self.executable("usr/bin/python3")
        for exc in (
            OSError("x"),
            subprocess.TimeoutExpired(["python3"], 5),
        ):

            def lancer(cmd, exc=exc, **kw):
                raise exc

            self.assertIsNone(sws.choisir_python((p,), home=self.home, lancer=lancer))
        self.assertIsNone(self.choisir((p,), versions={p: "bonjour\n"}))


class EtatBase(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.tmp)
        self.home = os.path.join(self.tmp, "home")
        self.racine = os.path.join(self.tmp, "racine")
        os.makedirs(os.path.join(self.racine, "etc"))
        self.environ = {"HOME": self.home}
        self.c = sws.chemins(self.environ)
        self.python = os.path.join(self.tmp, "usr/bin/python3")
        os.makedirs(os.path.dirname(self.python))
        with open(self.python, "w") as fh:
            fh.write("#!/bin/sh\n")
        os.chmod(self.python, 0o755)

    def ecrire(self, chemin, texte):
        os.makedirs(os.path.dirname(chemin), exist_ok=True)
        with open(chemin, "w", encoding="utf-8") as fh:
            fh.write(texte)

    def installer(self, copie=None):
        self.ecrire(self.c["service"], sws.texte_service(self.python, self.c["copie"]))
        self.ecrire(self.c["timer"], sws.texte_timer())
        self.ecrire(self.c["copie"], copie if copie is not None else "x")

    def etat(self, sorties=None, vus=None, exc=None):
        if sorties is None:
            sorties = {}
        return sws.etat(
            faux(sorties, vus=vus, exc=exc),
            self.environ,
            racine=self.racine,
        )


class TestEtat(EtatBase):
    def test_not_installed(self):
        e = self.etat()
        self.assertNotIn("installe", e)
        self.assertFalse(sws.installe(e))
        self.assertFalse(e["service_present"])
        self.assertFalse(e["copie_presente"])
        self.assertIsNone(e["copie_perimee"])
        self.assertIsNone(e["exec_start"])
        self.assertIsNone(e["python"])
        self.assertIsNone(e["python_present"])
        self.assertFalse(e["actif"])
        self.assertIsNone(e["dernier"])
        self.assertFalse(e["systemd_utilisateur"])
        self.assertFalse(e["nix"])
        self.assertEqual(e["alertes"], [])
        self.assertEqual(e["chemins"], self.c)

    def test_installed_active_and_running(self):
        self.installer()
        vus = []
        sorties = {
            ("systemctl", "--user", "is-active"): ("active\n", 0),
            ("systemctl", "--user", "is-system-running"): ("degraded\n", 1),
            ("systemctl", "--user", "show"): (
                "ExecMainExitTimestamp=Sun 2026-11-29 10:00:00 EST\n"
                "ExecMainStatus=1\n"
                "Result=exit-code\n"
                "ExecMainStartTimestampMonotonic=5000000000\n"
                "ExecMainExitTimestampMonotonic=5012345678\n",
                0,
            ),
            ("journalctl",): (
                json.dumps(ENTREE_JOURNAL)
                + "\npas du json\n"
                + json.dumps(
                    {
                        "__REALTIME_TIMESTAMP": "1793669863549392",
                        "MESSAGE": [104, 105, 255],
                    }
                )
                + "\n",
                0,
            ),
        }
        e = self.etat(sorties, vus=vus)
        self.assertTrue(sws.installe(e))
        self.assertTrue(e["actif"])
        self.assertTrue(e["systemd_utilisateur"])
        self.assertEqual(
            e["dernier"],
            {
                "fin": "Sun 2026-11-29 10:00:00 EST",
                "code": 1,
                "resultat": "exit-code",
                "duree_s": 12.345678,
            },
        )
        self.assertTrue(e["copie_presente"])
        self.assertTrue(e["copie_perimee"])
        self.assertTrue(sws.perimee(e))
        self.assertEqual(e["python"], self.python)
        self.assertTrue(e["python_present"])
        self.assertEqual(
            e["exec_start"], "%s -I %s --once" % (self.python, self.c["copie"])
        )
        self.assertEqual(
            e["alertes"],
            [
                {
                    "temps_us": 1793669803549392,
                    "message": ENTREE_JOURNAL["MESSAGE"],
                },
                {"temps_us": 1793669863549392, "message": "hi�"},
            ],
        )
        argvs = [cmd for cmd, _ in vus]
        self.assertIn(
            [
                "systemctl",
                "--user",
                "is-active",
                "erplibre-system-watch.timer",
            ],
            argvs,
        )
        self.assertIn(
            [
                "systemctl",
                "--user",
                "show",
                "erplibre-system-watch.service",
                "-p",
                "ExecMainExitTimestamp",
                "-p",
                "ExecMainStatus",
                "-p",
                "Result",
                "-p",
                "ExecMainStartTimestampMonotonic",
                "-p",
                "ExecMainExitTimestampMonotonic",
            ],
            argvs,
        )
        self.assertIn(["systemctl", "--user", "is-system-running"], argvs)
        self.assertIn(
            [
                "journalctl",
                "--user",
                "-t",
                "erplibre-system-watch",
                "-n",
                "10",
                "-o",
                "json",
                "--no-pager",
            ],
            argvs,
        )
        for cmd, kw in vus:
            self.assertEqual(kw["env"]["LC_ALL"], "C")
            self.assertEqual(kw["timeout"], 30 if cmd[0] == "journalctl" else 5)

    def test_never_ran_has_no_end(self):
        self.installer()
        e = self.etat(
            {
                ("systemctl", "--user", "show"): (
                    "ExecMainExitTimestamp=\nExecMainStatus=0\nResult=success\n",
                    0,
                )
            }
        )
        self.assertEqual(
            e["dernier"],
            {"fin": None, "code": 0, "resultat": "success", "duree_s": None},
        )

    def test_duration_only_from_a_finished_pass(self):
        # Une valeur nulle ou absente, ou une fin antérieure au début (le
        # passage en cours a commencé après la fin du précédent), ne donne
        # pas de durée.
        for start, exit_, attendu in (
            ("1000000", "1500000", 0.5),
            ("0", "1500000", None),
            ("2000000", "1500000", None),
            ("", "1500000", None),
            ("x", "1500000", None),
        ):
            with self.subTest(start=start, exit=exit_):
                sortie = (
                    "ExecMainStatus=0\nResult=success\n"
                    f"ExecMainStartTimestampMonotonic={start}\n"
                    f"ExecMainExitTimestampMonotonic={exit_}\n"
                )
                self.assertEqual(sws._dernier(sortie)["duree_s"], attendu)

    def test_current_copy_is_not_stale(self):
        self.installer()
        with mock.patch.object(swc, "perimee", return_value=False) as p:
            e = self.etat()
        self.assertFalse(e["copie_perimee"])
        self.assertFalse(sws.perimee(e))
        p.assert_called_once_with("x")

    def test_missing_interpreter(self):
        self.installer()
        os.unlink(self.python)
        self.assertFalse(self.etat()["python_present"])

    def test_linger_and_nixos(self):
        import pwd

        nom = pwd.getpwuid(os.getuid()).pw_name
        self.ecrire(os.path.join(self.racine, "var/lib/systemd/linger", nom), "")
        self.ecrire(os.path.join(self.racine, "etc/os-release"), "ID=nixos\n")
        e = self.etat()
        self.assertTrue(e["linger"])
        self.assertTrue(e["nix"])

    def test_commands_that_cannot_start_leave_defaults(self):
        self.installer()
        e = self.etat(exc=OSError("absent"))
        self.assertFalse(e["actif"])
        self.assertIsNone(e["dernier"])
        self.assertFalse(e["systemd_utilisateur"])
        self.assertEqual(e["alertes"], [])


class TestDefinitions(EtatBase):
    """installe et perimee : la seule définition, partagée par le menu, le
    Bilan de santé, le Diagnostic et la question d'ouverture."""

    def test_installed_means_a_unit_exists(self):
        for service, timer, attendu in (
            (False, False, False),
            (True, False, True),
            (False, True, True),
            (True, True, True),
        ):
            with self.subTest(service=service, timer=timer):
                e = {"service_present": service, "timer_present": timer}
                self.assertIs(sws.installe(e), attendu)

    def test_stale_means_the_copy_is_missing_or_out_of_date(self):
        for presente, copie_perimee, attendu in (
            (False, None, True),
            (True, True, True),
            (True, False, False),
        ):
            with self.subTest(presente=presente, copie=copie_perimee):
                e = {
                    "copie_presente": presente,
                    "copie_perimee": copie_perimee,
                }
                self.assertIs(sws.perimee(e), attendu)

    def test_the_files_state_runs_no_command(self):
        self.installer()
        with (
            mock.patch("subprocess.run", side_effect=AssertionError),
            mock.patch.object(swc, "perimee", return_value=True),
        ):
            f = sws.etat_fichiers(self.environ)
            e = self.etat()
        self.assertTrue(sws.installe(f))
        self.assertTrue(sws.perimee(f))
        self.assertEqual({k: e[k] for k in f}, f)


class TestPlans(EtatBase):
    def etat_pret(self, **valeurs):
        e = {
            "chemins": self.c,
            "installe": False,
            "service_present": False,
            "exec_start": None,
            "linger": True,
            "systemd_utilisateur": True,
            "nix": False,
            "dernier": None,
        }
        e.update(valeurs)
        return e

    def test_install_plan_argv_and_order(self):
        res = sws.plan_installer(self.etat_pret(), PYTHON, "COPIE", "/srv/tmp")
        self.assertTrue(res["ok"])
        self.assertIsNone(res["reason"])
        tmp_copie = "/srv/tmp/system_watch.py"
        tmp_service = "/srv/tmp/erplibre-system-watch.service"
        tmp_timer = "/srv/tmp/erplibre-system-watch.timer"
        self.assertEqual(
            res["files"],
            {
                tmp_copie: "COPIE",
                tmp_service: sws.texte_service(PYTHON, self.c["copie"]),
                tmp_timer: TIMER,
            },
        )
        self.assertEqual(
            res["plan"],
            [
                [PYTHON, "-I", tmp_copie, "--once", "--dry-run"],
                ["install", "-D", "-m", "0755", tmp_copie, self.c["copie"]],
                [
                    "install",
                    "-D",
                    "-m",
                    "0644",
                    tmp_service,
                    self.c["service"],
                ],
                ["install", "-D", "-m", "0644", tmp_timer, self.c["timer"]],
                ["systemctl", "--user", "daemon-reload"],
                [
                    "systemctl",
                    "--user",
                    "enable",
                    "--now",
                    "erplibre-system-watch.timer",
                ],
            ],
        )
        self.assertEqual(res["warnings"], [])
        self.assertIsNone(res["nix"])
        self.assertEqual(res["details"]["python"], PYTHON)

    def test_install_refuses_without_python(self):
        res = sws.plan_installer(self.etat_pret(), None, "COPIE", "/srv/tmp")
        self.assertFalse(res["ok"])
        self.assertEqual(res["reason"], "no-python")
        self.assertEqual(res["plan"], [])

    def test_install_refuses_without_user_systemd(self):
        res = sws.plan_installer(
            self.etat_pret(systemd_utilisateur=False),
            PYTHON,
            "COPIE",
            "/srv/tmp",
        )
        self.assertFalse(res["ok"])
        self.assertEqual(res["reason"], "no-user-systemd")
        self.assertEqual(res["files"], {})

    def test_install_refuses_a_path_systemd_cannot_hold(self):
        c = dict(self.c, copie="/srv/exemple\n/w.py")
        res = sws.plan_installer(self.etat_pret(chemins=c), PYTHON, "COPIE", "/srv/tmp")
        self.assertFalse(res["ok"])
        self.assertEqual(res["reason"], "bad-path")

    def test_nixos_writes_the_copy_and_carries_the_snippet(self):
        # Les unités se déclarent dans configuration.nix, mais la copie
        # qu'elles lancent s'écrit sous le compte, sans sudo.
        res = sws.plan_installer(
            self.etat_pret(nix=True, linger=False), PYTHON, "COPIE", "/srv/tmp"
        )
        tmp_copie = "/srv/tmp/system_watch.py"
        self.assertTrue(res["ok"])
        self.assertIsNone(res["reason"])
        self.assertIsNone(res["nix"])
        self.assertEqual(res["files"], {tmp_copie: "COPIE"})
        self.assertEqual(
            res["plan"],
            [
                [PYTHON, "-I", tmp_copie, "--once", "--dry-run"],
                ["install", "-D", "-m", "0755", tmp_copie, self.c["copie"]],
            ],
        )
        self.assertEqual(res["warnings"], [{"code": "no-linger"}])
        nix = res["details"]["extrait_nix"]
        self.assertIn("systemd.user.services.erplibre-system-watch", nix)
        self.assertIn("systemd.user.timers.erplibre-system-watch", nix)
        self.assertIn('OnStartupSec = "2min";', nix)
        self.assertIn(
            '"${pkgs.python3}/bin/python3 -I %s --once"' % self.c["copie"],
            nix,
        )

    def test_nixos_without_python_writes_the_copy_without_dry_run(self):
        res = sws.plan_regenerer(self.etat_pret(nix=True), None, "COPIE", "/srv/tmp")
        self.assertTrue(res["ok"])
        self.assertEqual(
            res["plan"],
            [
                [
                    "install",
                    "-D",
                    "-m",
                    "0755",
                    "/srv/tmp/system_watch.py",
                    self.c["copie"],
                ]
            ],
        )
        self.assertIn("extrait_nix", res["details"])

    def test_nixos_snippet_escapes_the_path(self):
        # argument_unite d'abord (guillemets, « $ » doublé pour systemd),
        # puis l'échappement Nix (« \\ », « " », « ${ »).
        c = dict(self.c, copie='/srv/a"b${x}/w.py')
        res = sws.plan_installer(
            self.etat_pret(nix=True, chemins=c), PYTHON, "C", "/srv/tmp"
        )
        self.assertIn(
            '-I \\"/srv/a\\\\\\"b$\\${x}/w.py\\" --once',
            res["details"]["extrait_nix"],
        )

    def test_nixos_snippet_quotes_a_path_with_a_space(self):
        c = dict(self.c, copie="/srv/un dossier/w.py")
        res = sws.plan_installer(
            self.etat_pret(nix=True, chemins=c), PYTHON, "C", "/srv/tmp"
        )
        self.assertIn(
            '-I \\"/srv/un dossier/w.py\\" --once',
            res["details"]["extrait_nix"],
        )

    def test_nixos_refuses_a_path_systemd_cannot_hold(self):
        c = dict(self.c, copie="/srv/exemple\n/w.py")
        res = sws.plan_installer(
            self.etat_pret(nix=True, chemins=c), PYTHON, "C", "/srv/tmp"
        )
        self.assertFalse(res["ok"])
        self.assertEqual(res["reason"], "bad-path")

    def test_nixos_snippet_has_the_values_of_the_unit(self):
        nix = sws.extrait_nix(COPIE)
        for ligne in (
            'IOSchedulingClass = "best-effort";',
            "IOSchedulingPriority = 7;",
            'CPUSchedulingPolicy = "idle";',
            'TimeoutStartSec = "60s";',
        ):
            self.assertIn(ligne, nix)

    def test_warns_no_linger(self):
        res = sws.plan_installer(
            self.etat_pret(linger=False), PYTHON, "COPIE", "/srv/tmp"
        )
        self.assertEqual(res["warnings"], [{"code": "no-linger"}])

    def test_warns_replace_with_old_and_new_exec_start(self):
        ancien = "/opt/vieux/python3 -I %s --once" % self.c["copie"]
        res = sws.plan_installer(
            self.etat_pret(service_present=True, exec_start=ancien),
            PYTHON,
            "COPIE",
            "/srv/tmp",
        )
        self.assertEqual(
            res["warnings"],
            [
                {
                    "code": "replace",
                    "ancien": ancien,
                    "nouveau": "%s -I %s --once" % (PYTHON, self.c["copie"]),
                }
            ],
        )

    def test_no_replace_warning_when_exec_start_is_unchanged(self):
        meme = "%s -I %s --once" % (PYTHON, self.c["copie"])
        res = sws.plan_regenerer(
            self.etat_pret(service_present=True, exec_start=meme),
            PYTHON,
            "COPIE",
            "/srv/tmp",
        )
        self.assertEqual(res["warnings"], [])

    def test_regenerate_restarts_only_a_running_timer(self):
        res = sws.plan_regenerer(
            self.etat_pret(installe=True), PYTHON, "COPIE", "/srv/tmp"
        )
        self.assertTrue(res["ok"])
        self.assertEqual(
            res["plan"][0],
            [PYTHON, "-I", "/srv/tmp/system_watch.py", "--once", "--dry-run"],
        )
        self.assertEqual(
            res["plan"][-2:],
            [
                ["systemctl", "--user", "daemon-reload"],
                [
                    "systemctl",
                    "--user",
                    "try-restart",
                    "erplibre-system-watch.timer",
                ],
            ],
        )
        # try-restart laisse arrêté un minuteur arrêté : la régénération ne
        # rallume pas une surveillance arrêtée exprès.
        mots = [m for cmd in res["plan"] for m in cmd]
        self.assertNotIn("enable", mots)
        self.assertNotIn("restart", mots)
        self.assertNotIn("start", mots)
        self.assertEqual(len(res["plan"]), 6)

    def test_regenerate_shares_the_refusals(self):
        res = sws.plan_regenerer(self.etat_pret(), None, "COPIE", "/srv/tmp")
        self.assertEqual(res["reason"], "no-python")

    def test_uninstall_installed_and_failed(self):
        e = self.etat_pret(
            installe=True,
            service_present=True,
            timer_present=True,
            dernier={"fin": "x", "code": 1, "resultat": "exit-code"},
        )
        res = sws.plan_desinstaller(e)
        self.assertTrue(res["ok"])
        self.assertEqual(res["files"], {})
        self.assertEqual(
            res["plan"],
            [
                [
                    "systemctl",
                    "--user",
                    "disable",
                    "--now",
                    "erplibre-system-watch.timer",
                ],
                [
                    "rm",
                    "-f",
                    self.c["service"],
                    self.c["timer"],
                    self.c["copie"],
                ],
                ["systemctl", "--user", "daemon-reload"],
                [
                    "systemctl",
                    "--user",
                    "reset-failed",
                    "erplibre-system-watch.service",
                ],
            ],
        )

    def test_uninstall_erases_state_and_settings_on_request(self):
        e = self.etat_pret(
            timer_present=True,
            dernier={"fin": "x", "code": 1, "resultat": "exit-code"},
        )
        res = sws.plan_desinstaller(e, effacer_etat=True)
        self.assertEqual(
            res["plan"][-1],
            ["rm", "-f", self.c["etat"], self.c["reglages"]],
        )
        self.assertEqual(res["plan"][-2][2], "reset-failed")

    def test_uninstall_skips_what_would_fail(self):
        # Sans unité minuteur, disable échoue ; sans échec enregistré, le
        # service déchargé fait échouer reset-failed. Le plan s'arrêtant à
        # la première commande en échec, ni l'une ni l'autre n'y figure.
        e = self.etat_pret(
            timer_present=False,
            dernier={"fin": None, "code": 0, "resultat": "success"},
        )
        res = sws.plan_desinstaller(e)
        self.assertEqual(
            res["plan"],
            [
                [
                    "rm",
                    "-f",
                    self.c["service"],
                    self.c["timer"],
                    self.c["copie"],
                ],
                ["systemctl", "--user", "daemon-reload"],
            ],
        )


class TestReglages(unittest.TestCase):
    def test_writes_settings_atomically_in_0600(self):
        tmp = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, tmp)
        chemin = os.path.join(tmp, "erplibre", "system_watch.conf")
        reglages = {"fd": False, "paliers": [70, 85, 95], "courriel": ""}
        sws.ecrire_reglages(chemin, reglages)
        with open(chemin, encoding="utf-8") as fh:
            self.assertEqual(json.load(fh), reglages)
        self.assertEqual(os.stat(chemin).st_mode & 0o777, 0o600)
        self.assertEqual(os.listdir(os.path.dirname(chemin)), ["system_watch.conf"])


if __name__ == "__main__":
    unittest.main()
