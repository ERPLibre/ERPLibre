#!/usr/bin/env python3
# © 2026 TechnoLibre (http://www.technolibre.ca)
# License AGPL-3.0 or later (http://www.gnu.org/licenses/agpl)
"""Un passage de la surveillance en arrière-plan : l'arbre /proc, les
sorties de coredumpctl et de journalctl sont fabriqués, et aucune commande
réelle ne se lance, hormis un faux sendmail écrit dans un dossier
temporaire."""

import ast
import errno
import inspect
import json
import os
import shutil
import stat as stat_mod
import string
import subprocess
import sys
import tempfile
import unittest
from unittest import mock

sys.argv = ["todo.py"]
from script.todo import (  # noqa: E402
    system_crash,
    system_fd,
    system_io,
    system_journal,
    todo_i18n,  # noqa: E402
)
from script.todo import system_watch as sw  # noqa: E402

T0 = 1800000000.0
US = 1000000
REG = json.loads(json.dumps(sw.REGLAGES_DEFAUT))
ADRESSE = "alerte@exemple.org"


def proc(pid, ouverts, soft=1000, nom="appli", starttime=500, hard=4096):
    return {
        "pid": pid,
        "nom": nom,
        "starttime": starttime,
        "ouverts": ouverts,
        "soft": soft,
        "hard": hard,
    }


def base(obs_fd=(), t=T0, boot="b1", **obs):
    """Un état après un premier passage silencieux à l'instant t."""
    donnees = {"fd": list(obs_fd)}
    donnees.update(obs)
    etat, notif, _ = sw.passage(None, donnees, t, REG, boot)
    assert notif is None
    return etat


def codes(lignes):
    return [code for code, _ in lignes]


def paliers_notifies(notif):
    """Les pourcentages des processus nommés par la notification."""
    if notif is None:
        return []
    return [c["pourcentage"] for k, c in notif["corps"] if k == sw.C_FD]


def corps_cles(notif):
    return [cle for cle, _ in notif["corps"]]


class Res:
    def __init__(self, returncode=0, stdout="", stderr=""):
        self.returncode = returncode
        self.stdout = stdout
        self.stderr = stderr


class FauxLancer:
    """Répond à coredumpctl, journalctl, notify-send et systemd-run sans
    rien lancer. journal porte une liste d'entrées par portée (kernel,
    systemd-oomd, systemd) ; None fait échouer la portée. La sonde de
    lisibilité (journalctl sans -q ni -o) rend `sonde` : un (code, sortie,
    erreur), un compte qui lit tout le journal par défaut."""

    def __init__(self, plantages=(), journal=None, systemd_run=0, sonde=None):
        self.appels = []
        self.plantages = plantages
        self.journal = journal or {}
        self.systemd_run = systemd_run
        self.sonde = sonde or (0, "", "")

    def __call__(self, argv, **kw):
        self.appels.append((list(argv), kw))
        if argv[0] == "coredumpctl":
            if self.plantages is None:
                return Res(1, "", "Failed to access journal")
            if not self.plantages:
                return Res(1, "", "")
            return Res(0, json.dumps(list(self.plantages)), "")
        if argv[0] == "journalctl" and "-o" not in argv:
            return Res(*self.sonde)
        if argv[0] == "journalctl":
            if "_TRANSPORT=kernel" in argv:
                portee = "kernel"
            elif "_SYSTEMD_UNIT=systemd-oomd.service" in argv:
                portee = "systemd-oomd"
            else:
                portee = "systemd"
            entrees = self.journal.get(portee, [])
            if entrees is None:
                return Res(1, "", "Failed to open journal")
            if not entrees:
                return Res(1 if portee == "systemd" else 0, "", "")
            texte = "".join(json.dumps(e) + "\n" for e in entrees)
            return Res(0, texte, "")
        if argv[0] == "systemd-run":
            return Res(self.systemd_run, "", "")
        return Res(0, "", "")

    def argv(self, nom):
        return [a for a, _ in self.appels if a[0] == nom]

    def lectures(self):
        """Les lectures du journal par portée, sans la sonde."""
        return [a for a in self.argv("journalctl") if "-o" in a]


def entree_journal(message, t_us, **champs):
    e = {
        "MESSAGE": message,
        "__REALTIME_TIMESTAMP": str(t_us),
        "_TRANSPORT": "kernel",
        "SYSLOG_IDENTIFIER": "kernel",
    }
    e.update(champs)
    return e


def faux_proc(racine, processus, uid=1000):
    """<racine>/<pid>/{stat,status,limits,fd/} ; fd/ porte « ouverts »
    fichiers vides, que seul un listdir compte."""
    for p in processus:
        b = os.path.join(racine, str(p["pid"]))
        os.makedirs(os.path.join(b, "fd"), exist_ok=True)
        milieu = " ".join(["0"] * 17)
        with open(os.path.join(b, "stat"), "w") as fh:
            fh.write(
                "%d (%s) S 1 %s %d 0 0\n" % (p["pid"], p["nom"], milieu, p["starttime"])
            )
        with open(os.path.join(b, "status"), "w") as fh:
            u = p.get("uid", uid)
            fh.write("Name:\tx\nUid:\t%d\t%d\t%d\t%d\n" % ((u,) * 4))
        soft = "unlimited" if p["soft"] is None else str(p["soft"])
        with open(os.path.join(b, "limits"), "w") as fh:
            fh.write(
                "Limit                     Soft Limit           Hard Limit"
                "           Units\n"
                "Max open files            %-21s%-21sfiles\n"
                % (soft, p.get("hard") or "unlimited")
            )
        fd = os.path.join(b, "fd")
        for nom in os.listdir(fd):
            os.unlink(os.path.join(fd, nom))
        for i in range(p["ouverts"]):
            open(os.path.join(fd, str(i)), "w").close()


class Dossier(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.tmp = self._tmp.name
        self.addCleanup(self._tmp.cleanup)


class TestReglages(Dossier):
    def test_absent_rend_le_defaut(self):
        r = sw.charger_reglages(os.path.join(self.tmp, "absent.conf"))
        self.assertEqual(r, sw.REGLAGES_DEFAUT)
        self.assertEqual(r["courriel"], "")
        r["paliers"].append(50)
        self.assertEqual(sw.REGLAGES_DEFAUT["paliers"], [80, 90, 95])

    def test_cle_invalide_garde_le_defaut(self):
        chemin = os.path.join(self.tmp, "w.conf")
        with open(chemin, "w") as fh:
            json.dump(
                {
                    "fd": "oui",
                    "crash": False,
                    "paliers": [95, 70, 95],
                    "seuil_io": -3,
                    "langue": "de",
                    "courriel": "pas une adresse\nBcc: x@y",
                },
                fh,
            )
        r = sw.charger_reglages(chemin)
        self.assertTrue(r["fd"])
        self.assertFalse(r["crash"])
        self.assertEqual(r["paliers"], [70, 95])
        self.assertEqual(r["seuil_io"], 20.0)
        self.assertEqual(r["langue"], "fr")
        self.assertEqual(r["courriel"], "")

    def test_valeurs_valides(self):
        chemin = os.path.join(self.tmp, "w.conf")
        with open(chemin, "w") as fh:
            json.dump({"seuil_io": 35, "langue": "en", "courriel": ADRESSE}, fh)
        r = sw.charger_reglages(chemin)
        self.assertEqual(r["seuil_io"], 35.0)
        self.assertEqual(r["langue"], "en")
        self.assertEqual(r["courriel"], ADRESSE)

    def test_ne_leve_jamais(self):
        for contenu in ("{pas du json", "[1, 2]", '"texte"', "null"):
            chemin = os.path.join(self.tmp, "w.conf")
            with open(chemin, "w") as fh:
                fh.write(contenu)
            self.assertEqual(sw.charger_reglages(chemin), sw.REGLAGES_DEFAUT)
        self.assertEqual(sw.charger_reglages(self.tmp), sw.REGLAGES_DEFAUT)

    def test_lire_reglages_distingue_absent_et_illisible(self):
        absent = os.path.join(self.tmp, "absent.conf")
        self.assertEqual(sw.lire_reglages(absent), (sw.REGLAGES_DEFAUT, True))
        chemin = os.path.join(self.tmp, "w.conf")
        for contenu in ('{"fd": false, "oom": false,', "[1, 2]", "null"):
            with open(chemin, "w") as fh:
                fh.write(contenu)
            self.assertEqual(sw.lire_reglages(chemin), (None, False))
        self.assertEqual(sw.lire_reglages(self.tmp), (None, False))
        with open(chemin, "w") as fh:
            json.dump({"fd": False}, fh)
        reglages, lisibles = sw.lire_reglages(chemin)
        self.assertTrue(lisibles)
        self.assertFalse(reglages["fd"])


class TestEcrireJson(Dossier):
    def test_atomique_et_0600(self):
        chemin = os.path.join(self.tmp, "etat", "w.json")
        sw.ecrire_json_atomique(chemin, {"a": 1})
        with open(chemin) as fh:
            self.assertEqual(json.load(fh), {"a": 1})
        self.assertEqual(stat_mod.S_IMODE(os.stat(chemin).st_mode), 0o600)
        self.assertEqual(os.listdir(os.path.dirname(chemin)), ["w.json"])

    def test_echec_leve_oserror_sans_reste(self):
        fichier = os.path.join(self.tmp, "fichier")
        open(fichier, "w").close()
        with self.assertRaises(OSError):
            sw.ecrire_json_atomique(os.path.join(fichier, "w.json"), {})
        chemin = os.path.join(self.tmp, "w.json")
        with mock.patch.object(
            sw.os, "replace", side_effect=OSError(errno.ENOSPC, "plein")
        ):
            with self.assertRaises(OSError):
                sw.ecrire_json_atomique(chemin, {"a": 1})
        self.assertEqual(sorted(os.listdir(self.tmp)), ["fichier"])


class TestObservations(Dossier):
    def test_observer_fd(self):
        faux_proc(
            self.tmp,
            [
                proc(10, 3, soft=20, nom="appli", starttime=77),
                proc(11, 2, soft=None, nom="sans"),
                dict(proc(12, 4, soft=20, nom="demon"), uid=0),
            ],
        )
        os.makedirs(os.path.join(self.tmp, "self"))
        tous = sw.observer_fd(self.tmp)
        self.assertEqual([p["pid"] for p in tous], [10, 12])
        p = sw.observer_fd(self.tmp, uid=1000)
        self.assertEqual(len(p), 1)
        self.assertEqual(
            {k: p[0][k] for k in ("pid", "nom", "starttime", "ouverts")},
            {"pid": 10, "nom": "appli", "starttime": 77, "ouverts": 3},
        )
        self.assertEqual(p[0]["soft"], 20)

    def test_observer_fd_illisible_ignore(self):
        faux_proc(self.tmp, [proc(10, 3, soft=20)])
        fd = os.path.join(self.tmp, "10", "fd")
        os.chmod(fd, 0)
        self.addCleanup(os.chmod, fd, 0o700)
        if os.access(fd, os.R_OK):  # pragma: no cover - lancé en root
            self.skipTest("root lit tout")
        self.assertEqual(sw.observer_fd(self.tmp), [])

    def test_observer_plantages(self):
        lancer = FauxLancer(
            plantages=[{"time": int(T0 * US), "pid": 4242, "exe": "/usr/bin/kgx"}]
        )
        res = sw.observer_plantages(int(T0 * US) + 500, lancer)
        self.assertEqual(res[0]["pid"], 4242)
        argv = lancer.argv("coredumpctl")[0]
        self.assertEqual(
            argv,
            [
                "coredumpctl",
                "list",
                "--json=short",
                "--no-pager",
                "-q",
                "--since=@%d" % int(T0),
            ],
        )
        self.assertIsNone(
            sw.observer_plantages(int(T0 * US), FauxLancer(plantages=None))
        )
        self.assertEqual(
            sw.observer_plantages(int(T0 * US), FauxLancer(plantages=())), []
        )

    def test_observer_oom_trois_portees(self):
        t = int(T0 * US)
        lancer = FauxLancer(
            journal={
                "kernel": [
                    entree_journal("appli invoked oom-killer: gfp_mask=0xcc0", t + 1),
                    entree_journal(
                        "oom-kill:constraint=CONSTRAINT_NONE,task=appli,"
                        "pid=777,uid=1000",
                        t + 2,
                    ),
                    entree_journal(
                        "Out of memory: Killed process 777 (appli) total-vm:1kB",
                        t + 3,
                    ),
                ],
                "systemd-oomd": [
                    entree_journal(
                        "Killed /user.slice/app.slice/app-demon.scope due to"
                        " memory pressure for /user.slice being 90% > 80%",
                        t + 4,
                        SYSLOG_IDENTIFIER="systemd-oomd",
                        _TRANSPORT="journal",
                        _SYSTEMD_UNIT="systemd-oomd.service",
                    )
                ],
                "systemd": [
                    entree_journal(
                        "app-demon.scope: The kernel OOM killer killed some"
                        " processes in this unit.",
                        t + 5,
                        SYSLOG_IDENTIFIER="systemd",
                        _TRANSPORT="journal",
                        USER_UNIT="app-demon.scope",
                        _PID="1",
                        _UID="0",
                    )
                ],
            }
        )
        res = sw.observer_oom(t, lancer)
        argvs = lancer.lectures()
        self.assertEqual(len(argvs), 3)
        # Une sonde, sans -q pour voir l'indice d'un journal partiel.
        sonde = [a for a in lancer.argv("journalctl") if "-o" not in a]
        self.assertEqual(sonde, [["journalctl", "-n1", "--no-pager"]])
        debut = [
            "journalctl",
            "-o",
            "json",
            "--no-pager",
            "-q",
            "--since=@%d" % int(T0),
        ]
        self.assertEqual(argvs[0], debut + ["_TRANSPORT=kernel"])
        self.assertEqual(argvs[1], debut + ["_SYSTEMD_UNIT=systemd-oomd.service"])
        self.assertEqual(
            argvs[2],
            debut
            + [
                "_COMM=systemd",
                "--grep=OOM killer",
                "--case-sensitive=no",
            ],
        )
        noyau = [o for o in res if o["source"] == "kernel"]
        self.assertEqual({o["pid_tue"] for o in noyau}, {777})
        self.assertTrue(all(o["nom"] == "appli" for o in noyau))
        oomd = [o for o in res if o["source"] == "systemd-oomd"]
        self.assertEqual(oomd[0]["nom"], "app-demon.scope")
        self.assertIsNone(oomd[0]["pid_tue"])
        unite = [o for o in res if o["source"] == "systemd"]
        self.assertEqual(unite[0]["nom"], "app-demon.scope")
        self.assertTrue(all("MESSAGE" not in o for o in res))

    def test_observer_oom_exclut_le_service(self):
        t = int(T0 * US)
        propre = entree_journal(
            "Out of memory: Killed process 4242 (appli)",
            t + 1,
            SYSLOG_IDENTIFIER=sw.IDENT,
            _TRANSPORT="stdout",
        )
        lancer = FauxLancer(
            journal={
                "kernel": [propre],
                "systemd-oomd": [propre],
                "systemd": [propre],
            }
        )
        self.assertEqual(sw.observer_oom(t, lancer), [])

    def test_observer_oom_champs_de_confiance(self):
        """Une portée ne retient que les entrées dont les champs posés par
        journald (préfixe « _ ») désignent la bonne source : un compte qui
        écrit SYSLOG_IDENTIFIER=systemd-oomd ou nomme son processus
        « systemd » ne fabrique pas de manque de mémoire."""
        t = int(T0 * US)
        oomd = (
            "Killed /user.slice/app-demon.scope due to memory pressure"
            " for /user.slice being 90% > 80%"
        )
        unite = "demon.service: The kernel OOM killer killed some processes"
        gestionnaire = {
            "_UID": "1000",
            "_SYSTEMD_UNIT": "user@1000.service",
            "_SYSTEMD_USER_UNIT": "init.scope",
            "_TRANSPORT": "journal",
            "USER_UNIT": "demon.service",
        }
        lancer = FauxLancer(
            journal={
                "kernel": [
                    entree_journal(
                        "Killed process 31 (faux)", t + 1, _TRANSPORT="syslog"
                    )
                ],
                "systemd-oomd": [
                    entree_journal(
                        oomd,
                        t + 2,
                        SYSLOG_IDENTIFIER="systemd-oomd",
                        _TRANSPORT="syslog",
                    )
                ],
                "systemd": [
                    # Un processus d'un autre compte nommé « systemd ».
                    entree_journal(unite, t + 3, **dict(gestionnaire, _UID="1001")),
                    entree_journal(
                        unite,
                        t + 4,
                        **dict(gestionnaire, _SYSTEMD_USER_UNIT="app.scope"),
                    ),
                    entree_journal(
                        unite, t + 5, _PID="4321", _UID="0", UNIT="x.service"
                    ),
                    # Le gestionnaire du compte, puis celui du système.
                    entree_journal(unite, t + 6, **gestionnaire),
                    entree_journal(unite, t + 7, _PID="1", _UID="0", UNIT="y.service"),
                ],
            }
        )
        res = sw.observer_oom(t, lancer, uid=1000)
        self.assertEqual(
            [(o["source"], o["nom"]) for o in res],
            [("systemd", "demon.service"), ("systemd", "y.service")],
        )

    def test_observer_oom_journal_partiel(self):
        """Hors des groupes qui lisent le journal système, journalctl sort
        en 0 mais ne lit que les entrées du compte : la sonde sans -q voit
        l'indice, et les portées noyau et oomd valent illisibles au lieu
        d'un faux « aucun manque ». La portée systemd se lit quand même :
        le gestionnaire du compte y reste visible."""
        indice = (
            "Hint: You are currently not seeing messages from other users"
            " and the system.\n"
        )
        for sonde in ((0, "", indice), (0, indice, "")):
            lancer = FauxLancer(sonde=sonde)
            res = sw.observer_oom(int(T0 * US), lancer)
            self.assertEqual(
                res,
                [
                    {"illisible": True, "source": "kernel"},
                    {"illisible": True, "source": "systemd-oomd"},
                ],
            )
            lectures = lancer.lectures()
            self.assertEqual(len(lectures), 1)
            self.assertIn("_COMM=systemd", lectures[0])
            kw = lancer.appels[0][1]
            self.assertEqual(kw["env"]["LC_ALL"], "C")
        # Une sonde en échec ne décide rien : chaque portée dit la sienne.
        lancer = FauxLancer(sonde=(1, "", "Failed"))
        self.assertEqual(sw.observer_oom(int(T0 * US), lancer), [])
        self.assertEqual(len(lancer.lectures()), 3)

    def test_observer_oom_portee_illisible(self):
        lancer = FauxLancer(journal={"kernel": None})
        res = sw.observer_oom(int(T0 * US), lancer)
        self.assertIn({"illisible": True, "source": "kernel"}, res)

    def test_observer_io(self):
        os.makedirs(os.path.join(self.tmp, "pressure"))
        self.assertIsNone(sw.observer_io(self.tmp))
        with open(os.path.join(self.tmp, "pressure", "io"), "w") as fh:
            fh.write(
                "some avg10=1.00 avg60=2.00 avg300=3.00 total=10\n"
                "full avg10=4.00 avg60=25.50 avg300=6.00 total=20\n"
            )
        self.assertEqual(sw.observer_io(self.tmp), 25.5)


class TestPassage(unittest.TestCase):
    def test_premier_passage_silencieux(self):
        plantage = {"time": int(T0 * US) - 10, "pid": 1, "exe": "/bin/x"}
        oom = {"pid_tue": 3, "nom": "x", "source": "kernel", "time": 1}
        etat, notif, lignes = sw.passage(
            None,
            {
                "fd": [proc(4242, 960)],
                "plantages": [plantage],
                "oom": [oom],
                "io": 90.0,
            },
            T0,
            REG,
            "b1",
        )
        self.assertIsNone(notif)
        self.assertTrue(etat["base_faite"])
        self.assertEqual(etat["boot_id"], "b1")
        self.assertEqual(etat["fd"]["4242:500"]["palier_max"], 95)
        self.assertIn("base", codes(lignes))
        self.assertNotIn("fd-tier", codes(lignes))
        self.assertEqual(etat["dernier_us"], int(T0 * US))
        # Un état vide sert de base lui aussi.
        _, notif, _ = sw.passage({}, {"fd": [proc(1, 990)]}, T0, REG, "b1")
        self.assertIsNone(notif)

    def test_paliers_et_hysteresis(self):
        # La hausse rapide a sa propre clé : seuls les paliers comptent ici.
        e = base([proc(4242, 500)])
        e, n, lignes = sw.passage(e, {"fd": [proc(4242, 820)]}, T0 + 60, REG, "b1")
        self.assertEqual(n["urgence"], "normal")
        self.assertEqual(paliers_notifies(n), [82])
        tier = [c for k, c in lignes if k == "fd-tier"]
        self.assertEqual(tier[0]["palier"], 80)
        e, n, _ = sw.passage(e, {"fd": [proc(4242, 850)]}, T0 + 120, REG, "b1")
        self.assertEqual(paliers_notifies(n), [])
        e, n, _ = sw.passage(e, {"fd": [proc(4242, 910)]}, T0 + 180, REG, "b1")
        self.assertEqual(paliers_notifies(n), [91])
        self.assertEqual(e["fd"]["4242:500"]["palier_max"], 90)
        # Sous 90 - 10 : le palier 90 se réarme, 80 reste franchi.
        e, n, _ = sw.passage(e, {"fd": [proc(4242, 750)]}, T0 + 240, REG, "b1")
        self.assertEqual(paliers_notifies(n), [])
        self.assertEqual(e["fd"]["4242:500"]["palier_max"], 80)
        e, n, _ = sw.passage(e, {"fd": [proc(4242, 790)]}, T0 + 300, REG, "b1")
        self.assertEqual(paliers_notifies(n), [])
        e, n, lignes = sw.passage(e, {"fd": [proc(4242, 910)]}, T0 + 2000, REG, "b1")
        self.assertEqual(paliers_notifies(n), [91])
        self.assertEqual([c["palier"] for k, c in lignes if k == "fd-tier"], [90])
        e, n, _ = sw.passage(e, {"fd": [proc(4242, 650)]}, T0 + 2060, REG, "b1")
        self.assertEqual(e["fd"]["4242:500"]["palier_max"], 0)

    def test_processus_disparu_sort_de_l_etat(self):
        e = base([proc(1, 10), proc(2, 10)])
        e, _, _ = sw.passage(e, {"fd": [proc(2, 10)]}, T0 + 60, REG, "b1")
        self.assertEqual(list(e["fd"]), ["2:500"])

    def test_une_notification_pour_30_processus(self):
        procs = [proc(100 + i, 100, nom="p%d" % i) for i in range(30)]
        e = base(procs)
        haut = [proc(100 + i, 850 + i, nom="p%d" % i) for i in range(30)]
        e, n, lignes = sw.passage(e, {"fd": haut}, T0 + 60, REG, "b1")
        self.assertEqual(codes(lignes).count("fd-tier"), 30)
        cles = corps_cles(n)
        self.assertEqual(cles.count(sw.C_FD), sw.MAX_CORPS)
        self.assertEqual(n["corps"][-1], (sw.C_PLUS, {"nombre": 25}))
        # Les plus hauts d'abord.
        self.assertEqual(n["corps"][0][1]["nom"], "p29")

    def test_critique_a_95(self):
        e = base([proc(4242, 500)])
        _, n, _ = sw.passage(e, {"fd": [proc(4242, 960)]}, T0 + 60, REG, "b1")
        self.assertEqual(n["urgence"], "critical")
        self.assertEqual(n["titre_cle"], sw.TITRE_CRITIQUE)
        self.assertIn(sw.C_MENU, corps_cles(n))
        cmd = dict(n["corps"])[sw.C_COMMANDE]["commande"]
        self.assertEqual(cmd, "prlimit --pid 4242 --nofile=2000:")
        # La commande suit system_fd.soft_suggeree : sans soft possible
        # sous la hard, le menu reste nommé, mais aucune commande.
        for p in (
            proc(7, 97, soft=100, hard=100),
            proc(8, 96, soft=100, hard=150),
        ):
            e = base([dict(p, ouverts=50)])
            _, n, _ = sw.passage(e, {"fd": [p]}, T0 + 60, REG, "b1")
            self.assertEqual(n["urgence"], "critical")
            self.assertIn(sw.C_MENU, corps_cles(n))
            self.assertNotIn(sw.C_COMMANDE, corps_cles(n))
        # fs.nr_open, lu par observer(), borne la soft proposée.
        p = proc(5, 960, soft=1000, hard=None)
        e = base([dict(p, ouverts=500)])
        _, n, _ = sw.passage(e, {"fd": [p], "nr_open": 1300}, T0 + 60, REG, "b1")
        cmd = dict(n["corps"])[sw.C_COMMANDE]["commande"]
        self.assertEqual(cmd, "prlimit --pid 5 --nofile=1300:")
        e = base([proc(9, 50, soft=100)])
        _, n, _ = sw.passage(e, {"fd": [proc(9, 91, soft=100)]}, T0 + 60, REG, "b1")
        self.assertEqual(n["urgence"], "normal")
        self.assertNotIn(sw.C_MENU, corps_cles(n))

    def test_le_chemin_du_menu_suit_ses_libelles(self):
        """Chaque étape du chemin de la notification, dans chaque langue,
        ouvre le libellé du menu qu'elle nomme, sans son emoji."""
        from script.todo.todo_i18n import TRANSLATIONS

        menus = (
            "Execute",
            "System - Diagnostic and disk space",
            "File descriptors",
            "Limit of a process",
        )
        for langue in ("fr", "en"):
            etapes = TRANSLATIONS[sw.C_MENU][langue].split(" › ")
            self.assertEqual(etapes[0], "TODO")
            self.assertEqual(len(etapes), 1 + len(menus))
            for etape, cle in zip(etapes[1:], menus):
                libelle = TRANSLATIONS[cle][langue].split(" ", 1)[1]
                self.assertTrue(libelle.startswith(etape), (langue, etape))

    def test_critique_au_plus_haut_palier_regle(self):
        """Des paliers sans 95 : franchir le plus haut rend la
        notification critique, avec son titre, le menu et la commande ;
        un palier plus bas reste normal."""
        reg = dict(REG, paliers=[60, 70, 80])
        e, n, _ = sw.passage(None, {"fd": [proc(4242, 500)]}, T0, reg, "b1")
        e, n, _ = sw.passage(e, {"fd": [proc(4242, 650)]}, T0 + 60, reg, "b1")
        self.assertEqual(n["urgence"], "normal")
        self.assertEqual(n["titre_cle"], sw.TITRE)
        _, n, _ = sw.passage(e, {"fd": [proc(4242, 990)]}, T0 + 120, reg, "b1")
        self.assertEqual(n["urgence"], "critical")
        self.assertEqual(n["titre_cle"], sw.TITRE_CRITIQUE)
        self.assertIn(sw.C_MENU, corps_cles(n))
        self.assertIn(sw.C_COMMANDE, corps_cles(n))
        # Des paliers plus hauts que 95 : 96 % n'est pas encore critique.
        reg = dict(REG, paliers=[90, 95, 98])
        e = sw.passage(None, {"fd": [proc(7, 500)]}, T0, reg, "b1")[0]
        _, n, _ = sw.passage(e, {"fd": [proc(7, 960)]}, T0 + 60, reg, "b1")
        self.assertEqual(n["urgence"], "normal")

    def test_hausse_rapide(self):
        e = base([proc(4242, 100)])
        e, n, _ = sw.passage(e, {"fd": [proc(4242, 200)]}, T0 + 60, REG, "b1")
        self.assertIsNone(n)
        e, n, lignes = sw.passage(e, {"fd": [proc(4242, 300)]}, T0 + 120, REG, "b1")
        self.assertEqual(corps_cles(n), [sw.C_RAPIDE])
        self.assertEqual(n["corps"][0][1]["pid"], 4242)
        self.assertIn("fd-rapid", codes(lignes))
        self.assertIn("rapide:4242:500", e["grace"])
        # Une fois par vie du processus.
        e, n, _ = sw.passage(e, {"fd": [proc(4242, 400)]}, T0 + 180, REG, "b1")
        self.assertIsNone(n)
        e, n, _ = sw.passage(e, {"fd": [proc(4242, 500)]}, T0 + 2000, REG, "b1")
        self.assertIsNone(n)
        # Une montée lente ne dit rien.
        e = base([proc(5, 100)])
        for i in range(1, 6):
            e, n, _ = sw.passage(e, {"fd": [proc(5, 100 + i)]}, T0 + 60 * i, REG, "b1")
            self.assertIsNone(n)

    def test_delai_de_grace(self):
        e = base()
        t = int(T0 * US)
        e, n, _ = sw.passage(
            e,
            {"plantages": [{"time": t + 30 * US, "pid": 1, "exe": "/bin/a"}]},
            T0 + 60,
            REG,
            "b1",
        )
        self.assertEqual(corps_cles(n), [sw.C_PLANTAGES])
        e, n, lignes = sw.passage(
            e,
            {"plantages": [{"time": t + 250 * US, "pid": 2, "exe": "/bin/b"}]},
            T0 + 300,
            REG,
            "b1",
        )
        self.assertIsNone(n)
        self.assertIn("crash", codes(lignes))
        grace = [c for k, c in lignes if k == "grace"]
        self.assertEqual(grace[0]["categories"], "crash")
        e, n, _ = sw.passage(
            e,
            {"plantages": [{"time": t + 990 * US, "pid": 3, "exe": "/bin/c"}]},
            T0 + 1000,
            REG,
            "b1",
        )
        self.assertIsNotNone(n)

    def test_grace_d_un_palier_ne_tait_pas_le_suivant(self):
        e = base([proc(1, 500), proc(2, 500)])
        e, n, _ = sw.passage(
            e, {"fd": [proc(1, 810), proc(2, 500)]}, T0 + 60, REG, "b1"
        )
        self.assertEqual(paliers_notifies(n), [81])
        e, n, lignes = sw.passage(
            e, {"fd": [proc(1, 810), proc(2, 820)]}, T0 + 120, REG, "b1"
        )
        self.assertEqual(paliers_notifies(n), [])
        self.assertIn("fd-tier", codes(lignes))
        grace = [c["categories"] for k, c in lignes if k == "grace"]
        self.assertEqual(grace, ["fd:80"])
        e, n, _ = sw.passage(
            e, {"fd": [proc(1, 960), proc(2, 820)]}, T0 + 180, REG, "b1"
        )
        self.assertEqual(n["urgence"], "critical")
        self.assertEqual(paliers_notifies(n), [96])

    def test_changement_de_boot_id(self):
        e = base([proc(4242, 960)])
        e2, n, lignes = sw.passage(e, {"fd": [proc(4242, 990)]}, T0 + 60, REG, "b2")
        self.assertIsNone(n)
        self.assertEqual(codes(lignes)[:2], ["boot", "base"])
        self.assertEqual(e2["boot_id"], "b2")
        self.assertEqual(e2["grace"], {})

    def test_plantage_en_boucle_regroupe(self):
        e = base()
        t = int(T0 * US)
        plantages = [
            {"time": t + i * US, "pid": 10 + i, "exe": "/usr/bin/kgx"}
            for i in range(1, 6)
        ]
        plantages.append(
            {"time": t + 7 * US, "pid": 30, "exe": "/srv/exemple/bin/demon"}
        )
        plantages.append({"time": t - 5 * US, "pid": 31, "exe": "/bin/vieux"})
        e, n, lignes = sw.passage(e, {"plantages": plantages}, T0 + 60, REG, "b1")
        self.assertEqual(n["corps"], [(sw.C_PLANTAGES, {"liste": "kgx ×5, demon ×1"})])
        self.assertEqual(
            [c for k, c in lignes if k == "crash"],
            [{"exe": "kgx", "nombre": 5}, {"exe": "demon", "nombre": 1}],
        )
        self.assertNotIn("/", json.dumps(n))
        self.assertEqual(e["dernier_us"], int((T0 + 60) * US))

    def test_plantages_illisibles(self):
        e = base()
        _, n, lignes = sw.passage(e, {"plantages": None}, T0 + 60, REG, "b1")
        self.assertIsNone(n)
        self.assertIn("crash-unreadable", codes(lignes))

    def test_oom_multiligne_dedoublonne(self):
        e = base()
        t = int(T0 * US)
        oom = [
            {
                "pid_tue": 777,
                "nom": "appli",
                "source": "kernel",
                "time": t + 1,
            },
            {
                "pid_tue": 777,
                "nom": "appli",
                "source": "kernel",
                "time": t + 2,
            },
            {
                "pid_tue": None,
                "nom": "app-demon.scope",
                "source": "systemd",
                "time": t + 3,
            },
            {"illisible": True, "source": "systemd-oomd"},
        ]
        e, n, lignes = sw.passage(e, {"oom": oom}, T0 + 60, REG, "b1")
        self.assertEqual(n["corps"], [(sw.C_OOM, {"liste": "appli (pid 777)"})])
        self.assertEqual(codes(lignes).count("oom"), 1)
        self.assertIn("oom-unreadable", codes(lignes))
        # Sans tué lisible côté noyau, les unités de systemd comptent,
        # chacune une fois.
        e = base()
        oom = [
            {
                "pid_tue": None,
                "nom": "u.scope",
                "source": "systemd",
                "time": t + 1,
            },
            {
                "pid_tue": None,
                "nom": "u.scope",
                "source": "systemd",
                "time": t + 2,
            },
        ]
        _, n, _ = sw.passage(e, {"oom": oom}, T0 + 60, REG, "b1")
        self.assertEqual(n["corps"], [(sw.C_OOM, {"liste": "u.scope"})])

    def test_fenetre_bornee_apres_veille(self):
        e = base(t=T0 - 3 * 3600)
        self.assertEqual(
            sw.fenetre(e, T0, "b1"),
            (int(T0 * US) - sw.FENETRE_MAX_S * US, 3 * 3600),
        )
        t = int(T0 * US)
        plantages = [
            {"time": t - 7200 * US, "pid": 1, "exe": "/bin/ancien"},
            {"time": t - 100 * US, "pid": 2, "exe": "/bin/recent"},
        ]
        _, n, lignes = sw.passage(e, {"plantages": plantages}, T0, REG, "b1")
        self.assertEqual(
            [c for k, c in lignes if k == "gap"],
            [{"duree": "3 h 00 min", "fenetre": 15}],
        )
        self.assertEqual(n["corps"], [(sw.C_PLANTAGES, {"liste": "recent ×1"})])
        self.assertEqual(sw.fenetre(base(), T0 + 60, "b1"), (int(T0 * US), None))
        self.assertEqual(sw.fenetre(None, T0, "b1"), (None, None))
        self.assertEqual(sw.fenetre(base(), T0, "b2"), (None, None))

    def test_io_soutenue(self):
        e = base(io=30.0)
        self.assertEqual(e["io_depuis"], T0)
        e, n, _ = sw.passage(e, {"io": 30.0}, T0 + 60, REG, "b1")
        self.assertIsNone(n)
        e, n, lignes = sw.passage(e, {"io": 31.0}, T0 + 180, REG, "b1")
        self.assertEqual(n["corps"], [(sw.C_IO, {"pourcentage": 31, "minutes": 3})])
        self.assertIn("io", codes(lignes))
        e, n, _ = sw.passage(e, {"io": 5.0}, T0 + 240, REG, "b1")
        self.assertIsNone(e["io_depuis"])
        e, n, _ = sw.passage(e, {"io": 30.0}, T0 + 2000, REG, "b1")
        e, n, _ = sw.passage(e, {"io": 30.0}, T0 + 2060, REG, "b1")
        # Plus de DUREE_IO_S sans passage : la continuité est rompue.
        e, n, _ = sw.passage(e, {"io": 30.0}, T0 + 2400, REG, "b1")
        self.assertIsNone(n)
        self.assertEqual(e["io_depuis"], T0 + 2400)
        # Le seuil vient des réglages.
        reg = dict(REG, seuil_io=50.0)
        e = base(io=30.0)
        e, _, _ = sw.passage(e, {"io": 30.0}, T0 + 60, reg, "b1")
        self.assertIsNone(e["io_depuis"])

    def test_contenu_sans_ligne_de_commande_ni_chemin(self):
        e = base([proc(4242, 500, nom="ap\npli")])
        _, n, _ = sw.passage(
            e, {"fd": [proc(4242, 850, nom="ap\npli")]}, T0 + 60, REG, "b1"
        )
        self.assertEqual(n["corps"][0][1]["nom"], "ap?pli")


class Executer(Dossier):
    def setUp(self):
        super().setUp()
        self.proc = os.path.join(self.tmp, "proc")
        os.makedirs(self.proc)
        self.chemins = {"etat": os.path.join(self.tmp, "state", "erplibre", "w.json")}
        self.sortie = []
        self.notifs = []

    def notifier(self, urgence, titre, corps):
        self.notifs.append((urgence, titre, corps))
        return True

    def lancer(self, lancer=None, reglages=REG, t=T0, dry_run=False, **kw):
        kw.setdefault("notifier", self.notifier)
        return sw.executer(
            self.chemins,
            reglages,
            lancer or FauxLancer(),
            kw.pop("notifier"),
            t,
            "b1",
            dry_run=dry_run,
            ecrire=self.sortie.append,
            proc=self.proc,
            uid=1000,
            **kw,
        )

    def etat(self):
        with open(self.chemins["etat"]) as fh:
            return json.load(fh)


class TestExecuter(Executer):
    def test_notifie_et_ecrit_l_etat(self):
        faux_proc(self.proc, [proc(4242, 10, soft=20)])
        self.assertEqual(self.lancer(), 0)
        self.assertEqual(self.notifs, [])
        self.assertTrue(self.etat()["base_faite"])
        faux_proc(self.proc, [proc(4242, 17, soft=20)])
        self.assertEqual(self.lancer(t=T0 + 60), 0)
        self.assertEqual(len(self.notifs), 1)
        urgence, titre, corps = self.notifs[0]
        self.assertEqual((urgence, titre), ("normal", sw.TITRE))
        self.assertIn("appli (pid 4242)", corps)
        mode = stat_mod.S_IMODE(os.stat(self.chemins["etat"]).st_mode)
        self.assertEqual(mode, 0o600)
        self.assertTrue(any("appli" in s for s in self.sortie))

    def test_textes_traduits(self):
        faux_proc(self.proc, [proc(4242, 10, soft=20)])
        reg = dict(REG, langue="fr")
        self.lancer(reglages=reg, textes=todo_i18n.TRANSLATIONS)
        faux_proc(self.proc, [proc(4242, 17, soft=20)])
        self.lancer(reglages=reg, t=T0 + 60, textes=todo_i18n.TRANSLATIONS)
        self.assertEqual(self.notifs[0][1], todo_i18n.TRANSLATIONS[sw.TITRE]["fr"])

    def test_etat_illisible_repart_de_la_base(self):
        os.makedirs(os.path.dirname(self.chemins["etat"]))
        with open(self.chemins["etat"], "w") as fh:
            fh.write("{pas du json")
        faux_proc(self.proc, [proc(4242, 19, soft=20)])
        self.assertEqual(self.lancer(), 0)
        self.assertEqual(self.notifs, [])
        self.assertEqual(self.sortie[0], sw.LIGNES["state-unreadable"])
        self.assertTrue(self.etat()["base_faite"])
        # Un JSON lisible de forme fausse vaut illisible.
        with open(self.chemins["etat"], "w") as fh:
            json.dump({"fd": [], "base_faite": True, "boot_id": "b1"}, fh)
        self.sortie.clear()
        self.assertEqual(self.lancer(t=T0 + 60), 0)
        self.assertEqual(self.sortie[0], sw.LIGNES["state-unreadable"])

    def test_etat_impossible_a_ecrire_ne_notifie_pas(self):
        faux_proc(self.proc, [proc(4242, 10, soft=20)])
        self.lancer()
        faux_proc(self.proc, [proc(4242, 19, soft=20)])
        with mock.patch.object(
            sw.os, "replace", side_effect=OSError(errno.ENOSPC, "plein")
        ):
            self.assertEqual(self.lancer(t=T0 + 60), 1)
        self.assertEqual(self.notifs, [])
        self.assertIn(
            sw.LIGNES["state-unwritable"].format(erreur="ENOSPC"), self.sortie
        )
        bloque = os.path.join(self.tmp, "fichier")
        open(bloque, "w").close()
        self.chemins["etat"] = os.path.join(bloque, "w.json")
        self.assertEqual(self.lancer(t=T0 + 120), 1)
        self.assertEqual(self.notifs, [])

    def test_dry_run_n_ecrit_ni_ne_notifie(self):
        faux_proc(self.proc, [proc(4242, 10, soft=20)])
        self.lancer()
        avant = self.etat()
        faux_proc(self.proc, [proc(4242, 17, soft=20)])
        self.sortie.clear()
        self.assertEqual(self.lancer(t=T0 + 60, dry_run=True), 0)
        self.assertEqual(self.notifs, [])
        self.assertEqual(self.etat(), avant)
        self.assertIn(
            sw.LIGNES["would-notify"].format(urgence="normal", titre=sw.TITRE),
            self.sortie,
        )
        self.assertTrue(any("pid 4242" in s for s in self.sortie))
        os.unlink(self.chemins["etat"])
        self.lancer(dry_run=True)
        self.assertFalse(os.path.exists(self.chemins["etat"]))

    def test_silence_sans_verbeux(self):
        faux_proc(self.proc, [proc(4242, 1, soft=20)])
        self.lancer()
        self.sortie.clear()
        self.lancer(t=T0 + 60)
        self.assertEqual(self.sortie, [])
        self.lancer(t=T0 + 120, verbeux=True)
        self.assertEqual(
            self.sortie,
            [sw.LIGNES["summary"].format(processus=1, alertes=0)],
        )

    def test_resume_compte_les_alertes(self):
        faux_proc(self.proc, [proc(4242, 10, soft=20)])
        self.lancer()
        faux_proc(self.proc, [proc(4242, 17, soft=20)])
        self.lancer(t=T0 + 60, verbeux=True)
        self.assertEqual(
            self.sortie[-1],
            sw.LIGNES["summary-one"].format(processus=1, alertes=1),
        )

    def test_resume_accorde_alerte_au_nombre(self):
        """« 1 alerte », « 0 alerte », « 2 alertes » ; en anglais, le
        singulier ne vaut que pour 1."""
        textes = todo_i18n.TRANSLATIONS
        attendu = {
            ("fr", 0): "Surveillance : 0 processus vérifiés, 0 alerte.",
            ("fr", 1): "Surveillance : 0 processus vérifiés, 1 alerte.",
            ("fr", 2): "Surveillance : 0 processus vérifiés, 2 alertes.",
            ("en", 0): "Watch: 0 processes checked, 0 alerts.",
            ("en", 1): "Watch: 0 processes checked, 1 alert.",
            ("en", 2): "Watch: 0 processes checked, 2 alerts.",
        }
        for (langue, n), texte in attendu.items():
            code = sw.code_resume(n, langue)
            self.assertEqual(
                sw.rendre_texte(
                    sw.LIGNES[code],
                    {"processus": 0, "alertes": n},
                    textes,
                    langue,
                ),
                texte,
            )

    def test_lignes_d_alerte_ecrites_avant_tout_envoi(self):
        """Un passage tué pendant les envois (SIGTERM du délai de l'unité,
        simulé par un notificateur qui lève) laisse ses lignes d'alerte
        dans le journal : elles s'écrivent avant le premier envoi."""
        faux_proc(self.proc, [proc(4242, 10, soft=20)])
        self.lancer()
        faux_proc(self.proc, [proc(4242, 17, soft=20)])
        vues = []

        def tue(urgence, titre, corps):
            vues.append(list(self.sortie))
            raise SystemExit(143)

        with self.assertRaises(SystemExit):
            self.lancer(t=T0 + 60, notifier=tue)
        alerte = [s for s in self.sortie if "pid 4242" in s]
        self.assertEqual(len(alerte), 1)
        self.assertIn(alerte[0], vues[0])

    def test_notify_send_absent(self):
        faux_proc(self.proc, [proc(4242, 10, soft=20)])
        self.lancer()
        faux_proc(self.proc, [proc(4242, 17, soft=20)])
        self.assertEqual(self.lancer(t=T0 + 60, notifier=lambda u, t, c: False), 0)
        self.assertIn(sw.LIGNES["notify-failed"], self.sortie)

    def test_une_ligne_du_service_ne_produit_aucune_alerte(self):
        self.lancer()
        t = int(T0 * US)
        ligne = entree_journal(
            "Out of memory: Killed process 4242 (appli), OOM killer",
            t + 10 * US,
            SYSLOG_IDENTIFIER=sw.IDENT,
            _TRANSPORT="stdout",
        )
        lancer = FauxLancer(
            journal={
                "kernel": [ligne],
                "systemd-oomd": [ligne],
                "systemd": [ligne],
            }
        )
        self.assertEqual(self.lancer(lancer, t=T0 + 60), 0)
        self.assertEqual(self.notifs, [])
        self.assertEqual(self.sortie, [sw.LIGNES["base"]])

    def test_fenetre_bornee_dans_les_commandes(self):
        self.lancer(t=T0 - 3 * 3600)
        lancer = FauxLancer()
        self.lancer(lancer, t=T0)
        borne = "--since=@%d" % int(T0 - sw.FENETRE_MAX_S)
        self.assertIn(borne, lancer.argv("coredumpctl")[0])
        for argv in lancer.lectures():
            self.assertIn(borne, argv)
        self.assertIn(
            sw.LIGNES["gap"].format(duree="3 h 00 min", fenetre=15),
            self.sortie,
        )

    def test_nr_open_lu_borne_la_commande(self):
        os.makedirs(os.path.join(self.proc, "sys", "fs"))
        nr_open = os.path.join(self.proc, "sys", "fs", "nr_open")
        for valeur, attendu in (("1300\n", "--nofile=83:"), ("80\n", None)):
            with open(nr_open, "w") as fh:
                fh.write(valeur)
            self.chemins["etat"] = os.path.join(self.tmp, valeur.strip(), "w.json")
            self.notifs.clear()
            faux_proc(self.proc, [proc(4242, 10, soft=20, hard=None)])
            self.lancer()
            faux_proc(self.proc, [proc(4242, 19, soft=20, hard=None)])
            self.lancer(t=T0 + 60)
            corps = self.notifs[0][2]
            if attendu:
                self.assertIn("prlimit --pid 4242 " + attendu, corps)
            else:
                self.assertNotIn("prlimit", corps)

    def test_sortie_non_utf8_ne_fait_pas_tomber_le_passage(self):
        """Le faux lancer décode ses octets comme subprocess en mode
        texte : avec l'`errors` reçu, strict par défaut."""
        self.lancer()
        t = int(T0 * US)
        brut = (
            json.dumps(entree_journal("Killed process 12 (aXb)", t + US))
            .replace("aXb", "a\\u00ffb")
            .encode("utf-8")
            .replace(b"a\\u00ffb", b"a\xffb")
            + b"\n"
        )

        def lancer(argv, **kw):
            sortie = b""
            if argv[0] == "journalctl" and "_TRANSPORT=kernel" in argv:
                sortie = brut
            texte = sortie.decode("utf-8", kw.get("errors") or "strict")
            return Res(0 if sortie or argv[0] != "coredumpctl" else 1, texte)

        self.assertEqual(self.lancer(lancer, t=T0 + 60), 0)
        self.assertEqual(len(self.notifs), 1)
        self.assertIn("pid 12", self.notifs[0][2])

    def test_passe_a_blanc_sans_etat_observe_la_derniere_fenetre(self):
        """Sans état, la passe à blanc lit quand même plantages et manques
        de mémoire sur les FENETRE_MAX_S dernières secondes et en dit le
        compte ; elle n'écrit ni état ni notification, et ne prétend pas
        avoir enregistré de référence."""
        t = int(T0 * US)
        lancer = FauxLancer(
            plantages=[
                {"time": t - 60 * US, "pid": 5, "exe": "/opt/x/demon"},
                {"time": t - 2000 * US, "pid": 6, "exe": "/opt/x/vieux"},
            ],
            journal={
                "kernel": [entree_journal("Killed process 77 (appli)", t - 30 * US)]
            },
        )
        self.assertEqual(self.lancer(lancer, dry_run=True), 0)
        borne = "--since=@%d" % int(T0 - sw.FENETRE_MAX_S)
        self.assertIn(borne, lancer.argv("coredumpctl")[0])
        for argv in lancer.lectures():
            self.assertIn(borne, argv)
        self.assertEqual(self.notifs, [])
        self.assertFalse(os.path.exists(self.chemins["etat"]))
        self.assertNotIn(sw.LIGNES["base"], self.sortie)
        self.assertEqual(
            self.sortie,
            [
                sw.LIGNES["would-base"],
                sw.LIGNES["dry-run-seen"].format(
                    plantages=1, oom=1, fenetre=sw.FENETRE_MAX_S // 60
                ),
            ],
        )
        # Une lecture illisible se dit, et son compte vaut « ? ».
        self.sortie.clear()
        lancer = FauxLancer(plantages=None, journal={"kernel": None})
        self.lancer(lancer, dry_run=True)
        self.assertIn(sw.LIGNES["crash-unreadable"], self.sortie)
        self.assertIn(sw.LIGNES["oom-unreadable"].format(source="kernel"), self.sortie)
        self.assertIn(
            sw.LIGNES["dry-run-seen"].format(
                plantages="?", oom=0, fenetre=sw.FENETRE_MAX_S // 60
            ),
            self.sortie,
        )

    def test_base_ne_lit_ni_plantages_ni_journal(self):
        lancer = FauxLancer()
        self.lancer(lancer)
        self.assertEqual(lancer.appels, [])

    def test_verifications_desactivees(self):
        self.lancer()
        lancer = FauxLancer()
        reg = dict(REG, crash=False, oom=False)
        self.lancer(lancer, reglages=reg, t=T0 + 60)
        self.assertEqual(lancer.appels, [])

    def test_lectures_lentes_dans_l_echeance(self):
        """Des lectures qui épuisent chacune leur délai : elles partagent
        BUDGET_LECTURES_S, chacune reçoit le temps restant (au moins
        DELAI_MIN_S), et l'alerte de descripteurs, observée d'abord, part
        quand même ; chaque lecture expirée vaut illisible."""
        horloge = [100.0]
        delais = []

        def lent(argv, **kw):
            if argv[0] in ("coredumpctl", "journalctl"):
                delais.append(kw["timeout"])
                horloge[0] += kw["timeout"]
                raise subprocess.TimeoutExpired(argv, kw["timeout"])
            return FauxLancer()(argv, **kw)

        faux_proc(self.proc, [proc(4242, 10, soft=20)])
        self.lancer()
        faux_proc(self.proc, [proc(4242, 17, soft=20)])
        code = self.lancer(lent, t=T0 + 60, horloge=lambda: horloge[0])
        self.assertEqual(code, 0)
        self.assertEqual(len(self.notifs), 1)
        self.assertIn("appli (pid 4242)", self.notifs[0][2])
        # coredumpctl, la sonde, puis les trois portées.
        self.assertEqual(len(delais), 5)
        self.assertTrue(all(d >= sw.DELAI_MIN_S for d in delais), delais)
        depasse = sum(delais) - sw.BUDGET_LECTURES_S
        self.assertLessEqual(depasse, sw.DELAI_MIN_S * len(delais))
        self.assertLessEqual(delais[0], sw.BUDGET_LECTURES_S)
        self.assertIn(sw.LIGNES["crash-unreadable"], self.sortie)
        self.assertIn(sw.LIGNES["oom-unreadable"].format(source="kernel"), self.sortie)

    def test_reglages_illisibles_gardent_la_derniere_lecture(self):
        """Des réglages illisibles reprennent la dernière lecture réussie,
        gardée dans l'état, et l'écrivent sur une ligne à chaque passage ;
        à défaut, les valeurs par défaut."""
        faux_proc(self.proc, [proc(4242, 10, soft=20)])
        bons = dict(REG, fd=False, courriel=ADRESSE)
        self.lancer(reglages=bons)
        self.assertEqual(self.etat()["reglages"], bons)
        self.sortie.clear()
        defaut = json.loads(json.dumps(REG))
        for i in (1, 2):
            self.lancer(
                reglages=defaut,
                t=T0 + 60 * i,
                verbeux=True,
                reglages_lisibles=False,
            )
        illisibles = sw.LIGNES["settings-unreadable"]
        self.assertEqual(self.sortie.count(illisibles), 2)
        # fd reste coupé : aucun processus vérifié.
        self.assertIn(sw.LIGNES["summary"].format(processus=0, alertes=0), self.sortie)
        self.assertEqual(self.etat()["reglages"], bons)
        # Sans dernière lecture, les valeurs par défaut.
        os.unlink(self.chemins["etat"])
        self.sortie.clear()
        self.lancer(reglages=defaut, t=T0 + 180, verbeux=True, reglages_lisibles=False)
        self.assertIn(illisibles, self.sortie)
        self.assertIn(sw.LIGNES["summary"].format(processus=1, alertes=0), self.sortie)
        self.assertNotIn("reglages", self.etat())

    def test_lignes_d_etat_au_changement_seulement(self):
        """Dix passages aux plantages et au noyau illisibles écrivent une
        seule ligne de chaque ; un passage lisible les réarme."""
        illisible = FauxLancer(plantages=None, journal={"kernel": None})
        self.lancer()
        for i in range(10):
            self.lancer(illisible, t=T0 + 60 * (i + 1))
        self.assertEqual(self.sortie.count(sw.LIGNES["crash-unreadable"]), 1)
        oom = sw.LIGNES["oom-unreadable"].format(source="kernel")
        self.assertEqual(self.sortie.count(oom), 1)
        self.lancer(FauxLancer(), t=T0 + 700)
        self.lancer(illisible, t=T0 + 760)
        self.assertEqual(self.sortie.count(sw.LIGNES["crash-unreadable"]), 2)
        self.assertEqual(self.sortie.count(oom), 2)

    def test_coredumpctl_absent(self):
        """Sans coredumpctl, une ligne le dit, une seule fois ; la passe à
        blanc la répète, puisqu'elle sert à voir l'état."""

        def lancer(argv, **kw):
            if argv[0] == "coredumpctl":
                raise FileNotFoundError(argv[0])
            return FauxLancer()(argv, **kw)

        self.lancer()
        for i in range(3):
            self.lancer(lancer, t=T0 + 60 * (i + 1))
        self.assertEqual(self.sortie.count(sw.LIGNES["crash-missing"]), 1)
        self.assertNotIn(sw.LIGNES["crash-unreadable"], self.sortie)
        self.sortie.clear()
        self.lancer(lancer, t=T0 + 240, dry_run=True)
        self.assertIn(sw.LIGNES["crash-missing"], self.sortie)


class TestCourriel(Executer):
    def critique(self, lancer, reglages=REG, **kw):
        faux_proc(self.proc, [proc(4242, 10, soft=20)])
        self.lancer(reglages=reglages)
        faux_proc(self.proc, [proc(4242, 20, soft=20)])
        return self.lancer(lancer, reglages=reglages, t=T0 + 60, **kw)

    def test_envoyer_courriel_sendmail(self):
        lancer = FauxLancer()
        fichier = os.path.join(self.tmp, "sendmail")
        with open(fichier, "w") as fh:
            fh.write("#!/bin/sh\n")
        os.chmod(fichier, 0o755)
        ok = sw.envoyer_courriel(
            ADRESSE, "Titre", "Corps", lancer, candidats=(fichier,)
        )
        self.assertTrue(ok)
        argv, kw = lancer.appels[0]
        self.assertEqual(argv, [fichier, "-t", "-oi"])
        self.assertEqual(kw["timeout"], 10)
        self.assertIn("To: " + ADRESSE, kw["input"])
        self.assertIn("Subject: [ERPLibre] Titre", kw["input"])
        self.assertIn("Corps", kw["input"])

    def test_envoyer_courriel_msmtp_puis_rien(self):
        lancer = FauxLancer()
        chemins = {"msmtp": "/usr/bin/msmtp"}
        ok = sw.envoyer_courriel(
            ADRESSE, "T", "C", lancer, candidats=(), which=chemins.get
        )
        self.assertTrue(ok)
        self.assertEqual(lancer.appels[0][0], ["/usr/bin/msmtp", "-t"])
        self.assertFalse(
            sw.envoyer_courriel(ADRESSE, "T", "C", lancer, candidats=(), which={}.get)
        )

    def test_faux_sendmail_sur_path(self):
        dossier = os.path.join(self.tmp, "bin")
        os.makedirs(dossier)
        sortie = os.path.join(self.tmp, "message.txt")
        faux = os.path.join(dossier, "sendmail")
        with open(faux, "w") as fh:
            fh.write('#!/bin/sh\necho "$@" > "$SORTIE.argv"\ncat > "$SORTIE"\n')
        os.chmod(faux, 0o755)
        env = {"PATH": dossier + ":/usr/bin:/bin", "SORTIE": sortie}

        def lancer(argv, **kw):
            return subprocess.run(argv, env=env, **kw)

        ok = sw.envoyer_courriel(
            ADRESSE,
            "Un processus",
            "appli (pid 4242) : 96 %",
            lancer,
            candidats=(),
            which=lambda nom: shutil.which(nom, path=env["PATH"]),
        )
        self.assertTrue(ok)
        with open(sortie) as fh:
            message = fh.read()
        with open(sortie + ".argv") as fh:
            self.assertEqual(fh.read().split(), ["-t", "-oi"])
        self.assertIn("To: " + ADRESSE, message)
        self.assertIn("Subject: [ERPLibre] Un processus", message)

    def test_courriel_en_plus_et_echec_sans_adresse(self):
        reg = dict(REG, courriel=ADRESSE)
        with mock.patch.object(sw, "envoyer_courriel", return_value=False) as m:
            self.assertEqual(self.critique(FauxLancer(), reglages=reg), 0)
        self.assertEqual(len(self.notifs), 1)
        self.assertEqual(m.call_args[0][0], ADRESSE)
        self.assertIn(sw.LIGNES["mail-failed"], self.sortie)
        self.assertFalse(any(ADRESSE in s for s in self.sortie))
        self.assertFalse(any(ADRESSE in n[2] for n in self.notifs))

    def test_sans_adresse_pas_de_courriel(self):
        with mock.patch.object(sw, "envoyer_courriel") as m:
            self.critique(FauxLancer())
        m.assert_not_called()


class TestAction(Executer):
    def action(self):
        return {
            "python": "/usr/bin/python3",
            "copie": "/srv/exemple/system_watch.py",
            "terminal": ["kgx", "--"],
            "checkout": "/srv/exemple/erplibre",
        }

    def critique(self, lancer, **kw):
        faux_proc(self.proc, [proc(4242, 10, soft=20)])
        self.lancer()
        faux_proc(self.proc, [proc(4242, 20, soft=20)])
        return self.lancer(lancer, t=T0 + 60, **kw)

    def test_critique_lance_l_action_detachee(self):
        self.chemins["action"] = self.action()
        lancer = FauxLancer()
        self.assertEqual(self.critique(lancer), 0)
        self.assertEqual(self.notifs, [])
        argv = lancer.argv("systemd-run")[0]
        # L'unité écrit sous l'identifiant du service : son journal se lit
        # par `journalctl --user -t IDENT` avec les autres lignes.
        self.assertEqual(
            argv[:8],
            [
                "systemd-run",
                "--user",
                "--collect",
                "--quiet",
                "--unit=%s-action-%d" % (sw.IDENT, int(T0 + 60)),
                "-p",
                "SyslogIdentifier=%s" % sw.IDENT,
                "--",
            ],
        )
        argv = argv[:5] + argv[7:]
        self.assertEqual(
            argv[6:10],
            [
                "/usr/bin/python3",
                "-I",
                "/srv/exemple/system_watch.py",
                "--action",
            ],
        )
        fichier = argv[10]
        self.assertEqual(stat_mod.S_IMODE(os.stat(fichier).st_mode), 0o600)
        with open(fichier) as fh:
            d = json.load(fh)
        self.assertEqual(d["titre"], sw.TITRE_CRITIQUE)
        self.assertEqual(d["libelle"], sw.C_BOUTON)
        self.assertEqual(d["terminal"], ["kgx", "--"])
        self.assertIn("prlimit --pid 4242", d["corps"])
        kw = lancer.appels[-1][1]
        self.assertEqual(kw["timeout"], 5)

    def test_systemd_run_en_echec_notification_simple(self):
        self.chemins["action"] = self.action()
        lancer = FauxLancer(systemd_run=1)
        self.assertEqual(self.critique(lancer), 0)
        self.assertEqual(len(self.notifs), 1)
        self.assertEqual(self.notifs[0][0], "critical")
        self.assertIn(sw.LIGNES["action-failed"], self.sortie)
        dossier = os.path.dirname(self.chemins["etat"])
        self.assertEqual(os.listdir(dossier), ["w.json"])

    def test_sans_terminal_pas_de_bouton(self):
        self.chemins["action"] = dict(self.action(), terminal=[])
        lancer = FauxLancer()
        self.critique(lancer)
        self.assertEqual(lancer.argv("systemd-run"), [])
        self.assertEqual(len(self.notifs), 1)

    def ecrire_action(self):
        fichier = os.path.join(self.tmp, "action.json")
        with open(fichier, "w") as fh:
            json.dump(
                {
                    "titre": "T",
                    "corps": "a & <b>",
                    "libelle": "Ouvrir TODO",
                    "terminal": ["kgx", "--"],
                    "checkout": "/srv/exemple/erp libre",
                },
                fh,
            )
        return fichier

    def test_mode_action_ouvre_todo(self):
        fichier = self.ecrire_action()
        appels = []

        def lancer(argv, **kw):
            appels.append((argv, kw))
            return Res(0, "open\n" if argv[0] == "notify-send" else "", "")

        self.assertEqual(sw.action(fichier, lancer), 0)
        self.assertFalse(os.path.exists(fichier))
        self.assertEqual(
            appels[0][0],
            [
                "notify-send",
                "--app-name=ERPLibre",
                "--urgency=critical",
                "--action=open=Ouvrir TODO",
                "--wait",
                "--expire-time=600000",
                "T",
                "a &amp; &lt;b&gt;",
            ],
        )
        self.assertEqual(
            appels[1][0],
            [
                "kgx",
                "--",
                "sh",
                "-c",
                "cd '/srv/exemple/erp libre' && exec ./todo.sh",
            ],
        )

    def test_mode_action_ferme_sans_clic(self):
        fichier = self.ecrire_action()
        appels = []

        def lancer(argv, **kw):
            appels.append(argv)
            return Res(0, "", "")

        self.assertEqual(sw.action(fichier, lancer), 0)
        self.assertEqual(len(appels), 1)
        self.assertEqual(sw.action(fichier, lancer), 1)

    def test_mode_action_sans_bouton_retombe_sur_une_notification(self):
        """Un notify-send qui refuse --action (code non nul) ou manque :
        la notification critique repart sans bouton, et la ligne
        action-failed part dans le journal de l'unité ; si la simple
        échoue aussi, notify-failed suit et le code vaut 1."""
        for simple_ok in (True, False):
            for refus in ("code", "absent"):
                fichier = self.ecrire_action()
                appels = []
                lignes = []

                def lancer(argv, **kw):
                    appels.append(argv)
                    if any(a.startswith("--action=") for a in argv):
                        if refus == "absent":
                            raise FileNotFoundError(argv[0])
                        return Res(1, "", "Unknown option --action")
                    return Res(0 if simple_ok else 1)

                code = sw.action(fichier, lancer, ecrire=lignes.append)
                self.assertEqual(code, 0 if simple_ok else 1)
                self.assertEqual(len(appels), 2)
                self.assertEqual(
                    appels[1],
                    [
                        "notify-send",
                        "--app-name=ERPLibre",
                        "--urgency=critical",
                        "T",
                        "a &amp; &lt;b&gt;",
                    ],
                )
                attendu = [sw.LIGNES["action-failed"]]
                if not simple_ok:
                    attendu.append(sw.LIGNES["notify-failed"])
                self.assertEqual(lignes, attendu)
                self.assertFalse(os.path.exists(fichier))


class TestNotifierBureau(unittest.TestCase):
    def test_argv_et_delai(self):
        appels = []

        def lancer(argv, **kw):
            appels.append((argv, kw))
            return Res(0)

        self.assertTrue(sw.notifier_bureau("critical", "T", "a<b", lancer))
        argv, kw = appels[0]
        self.assertEqual(
            argv,
            [
                "notify-send",
                "--app-name=ERPLibre",
                "--urgency=critical",
                "T",
                "a&lt;b",
            ],
        )
        self.assertEqual(kw["timeout"], 5)

    def test_absent_ou_en_echec(self):
        def absent(argv, **kw):
            raise FileNotFoundError(argv[0])

        def lent(argv, **kw):
            raise subprocess.TimeoutExpired(argv, 5)

        self.assertFalse(sw.notifier_bureau("normal", "T", "C", absent))
        self.assertFalse(sw.notifier_bureau("normal", "T", "C", lent))
        self.assertFalse(sw.notifier_bureau("normal", "T", "C", lambda a, **k: Res(1)))


class TestModule(unittest.TestCase):
    def setUp(self):
        self.source = inspect.getsource(sw)
        self.arbre = ast.parse(self.source)

    def test_syntaxe_python_38(self):
        ast.parse(self.source, feature_version=(3, 8))
        for module, nom in sw.REPRIS:
            fonction = getattr(sys.modules["script.todo." + module], nom)
            ast.parse(inspect.getsource(fonction), feature_version=(3, 8))

    def test_aucun_import_hors_stdlib(self):
        permis = {"script.todo." + m for m, _ in sw.REPRIS}
        repris = {}
        for module, nom in sw.REPRIS:
            repris.setdefault("script.todo." + module, set()).add(nom)
        for noeud in ast.walk(self.arbre):
            if isinstance(noeud, ast.Import):
                for alias in noeud.names:
                    racine = alias.name.split(".")[0]
                    self.assertIn(racine, sys.stdlib_module_names, alias.name)
            elif isinstance(noeud, ast.ImportFrom):
                racine = noeud.module.split(".")[0]
                if racine in sys.stdlib_module_names:
                    continue
                self.assertIn(noeud.module, permis)
                self.assertIn(noeud, self.arbre.body)
                for alias in noeud.names:
                    self.assertIsNone(alias.asname)
                    self.assertIn(alias.name, repris[noeud.module])
        for module, nom in sw.REPRIS:
            fonction = getattr(sys.modules["script.todo." + module], nom)
            code = inspect.getsource(fonction)
            self.assertNotIn("import psutil", code)
            self.assertNotIn("click", code)
            for noeud in ast.walk(ast.parse(code)):
                if isinstance(noeud, ast.Call):
                    if isinstance(noeud.func, ast.Name):
                        self.assertNotEqual(noeud.func.id, "t")

    def test_aucun_t_ni_click_ni_psutil(self):
        for noeud in ast.walk(self.arbre):
            if isinstance(noeud, ast.Call) and isinstance(noeud.func, ast.Name):
                self.assertNotEqual(noeud.func.id, "t")
        self.assertNotIn("psutil", self.source)
        self.assertNotIn("click", self.source)

    def test_noms_sans_collision_avec_les_modules_repris(self):
        definis = set()
        for noeud in self.arbre.body:
            if isinstance(noeud, (ast.FunctionDef, ast.ClassDef)):
                definis.add(noeud.name)
            elif isinstance(noeud, ast.Assign):
                for cible in noeud.targets:
                    if isinstance(cible, ast.Name):
                        definis.add(cible.id)
        for module in (system_fd, system_crash, system_io):
            communs = definis & set(vars(module))
            self.assertEqual(communs, set(), module.__name__)

    def test_un_seul_identifiant(self):
        """L'identifiant du service ne s'écrit en toutes lettres que dans
        system_watch : les autres modules le lisent par import."""
        dossier = os.path.dirname(inspect.getfile(sw))
        for nom in sorted(os.listdir(dossier)):
            if not nom.endswith(".py") or nom == "system_watch.py":
                continue
            with open(os.path.join(dossier, nom), encoding="utf-8") as fh:
                arbre = ast.parse(fh.read())
            for noeud in ast.walk(arbre):
                if isinstance(noeud, ast.Constant) and isinstance(noeud.value, str):
                    self.assertNotIn(sw.IDENT, noeud.value, nom)
        with mock.patch.object(sw, "IDENT", "autre-ident"):
            entrees = [
                {"SYSLOG_IDENTIFIER": "autre-ident", "MESSAGE": "a"},
                {"SYSLOG_IDENTIFIER": "demon", "MESSAGE": "b"},
            ]
            garde = list(system_journal.filtrer(entrees, ""))
        self.assertEqual([e["MESSAGE"] for e in garde], ["b"])
        from script.todo import system_aide, system_watch_service

        self.assertEqual(system_watch_service.UNITE, sw.IDENT)
        commandes = [c for lignes in system_aide.THEMES.values() for c, _ in lignes]
        self.assertIn("journalctl --user -t %s -n 10" % sw.IDENT, commandes)

    def test_toute_lecture_de_texte_remplace_les_octets_invalides(self):
        """Tout appel qui lit un sous-processus en texte le décode avec
        errors="replace" : un octet non UTF-8 ne fait pas tomber le
        passage par UnicodeDecodeError."""
        for module in (sw, system_crash, system_io, system_journal):
            arbre = ast.parse(inspect.getsource(module))
            for noeud in ast.walk(arbre):
                if not isinstance(noeud, ast.Call):
                    continue
                mots = {k.arg: k.value for k in noeud.keywords if k.arg}
                texte = mots.get("text")
                if not (isinstance(texte, ast.Constant) and texte.value is True):
                    continue
                erreurs = mots.get("errors")
                self.assertTrue(
                    isinstance(erreurs, ast.Constant) and erreurs.value == "replace",
                    "%s:%d" % (module.__name__, noeud.lineno),
                )

    def test_cles_traduites(self):
        formateur = string.Formatter()

        def champs(texte):
            return {n for _, n, _, _ in formateur.parse(texte) if n}

        self.assertEqual(len(sw.CLES), len(set(sw.CLES)))
        for cle in sw.CLES:
            self.assertIn(cle, todo_i18n.TRANSLATIONS, cle)
            entree = todo_i18n.TRANSLATIONS[cle]
            self.assertEqual(entree["en"], cle)
            self.assertEqual(champs(entree["fr"]), champs(cle), cle)
        for valeur in sw.LIGNES.values():
            self.assertIn(valeur, sw.CLES)


if __name__ == "__main__":
    unittest.main()
