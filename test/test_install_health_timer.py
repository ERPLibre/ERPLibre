#!/usr/bin/env python3
# © 2026 TechnoLibre (http://www.technolibre.ca)
# License AGPL-3.0 or later (http://www.gnu.org/licenses/agpl)

"""script/systemd/install_health_timer.py : unités écrites, refus, retrait.

Tout chemin écrit passe sous `--root`, un dossier temporaire. systemctl,
systemd-analyze et `runuser … test` sont joués par le `FauxSysteme` de
test_install_backup_timer, qui note chaque appel ; passwd, group et le
propriétaire des fichiers de l'audit (`stat`) sont remplacés. Aucun
systemctl réel n'est lancé, aucun fichier n'est écrit sous /etc.

Les profils de production se lisent dans un dossier temporaire
(`profil_isole`) : le vrai `private/production` n'est jamais touché. Les
messages attendus sont composés par `t()` : les tests passent dans les deux
langues.

Données inventées : base `demo_db`, compte `demo`, unité
`erplibre_demo.service`, URL `odoo.example.org`.
"""

import contextlib
import io
import json
import os
import stat
import sys
import tempfile
import types
import unittest

sys.path.append(os.path.normpath(os.path.join(os.path.dirname(__file__), "..")))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from test_install_backup_timer import FauxSysteme, ecrire  # noqa: E402

from script.lib_ops import report  # noqa: E402
from script.systemd import install_health_timer as iht  # noqa: E402

PROFILS = None
SERVICE = "erplibre-health-erplibre_demo.service"
MINUTERIE = "erplibre-health-erplibre_demo.timer"
URL = "https://odoo.example.org"


def setUpModule():
    global PROFILS
    from profil_isole import profil_isole

    PROFILS = profil_isole()


def tearDownModule():
    from profil_isole import tearDownModule as defaire

    defaire()


class FauxSystemeSante(FauxSysteme):
    """`stat` rend root propriétaire en 0755, sauf pour les chemins de
    `etrangers` (un autre compte) et de `ouverts` (inscriptibles par le
    groupe)."""

    def __init__(self, bac, racine):
        super().__init__(bac, racine)
        self.etrangers = set()
        self.ouverts = set()

    def stat(self, chemin):
        return types.SimpleNamespace(
            st_uid=1000 if chemin in self.etrangers else 0,
            st_mode=stat.S_IFDIR | (0o775 if chemin in self.ouverts else 0o755),
        )


class Base(unittest.TestCase):
    def setUp(self):
        d = tempfile.TemporaryDirectory()
        self.addCleanup(d.cleanup)
        self.bac = os.path.realpath(d.name)
        self.racine = os.path.join(self.bac, "racine")
        self.unites = os.path.join(self.racine, "etc", "systemd", "system")
        os.makedirs(self.unites)
        self.systeme = FauxSystemeSante(self.bac, self.racine)
        self.wd = self.systeme.wd
        ecrire(os.path.join(self.wd, "run.sh"), "#!/bin/bash\n")
        ecrire(
            os.path.join(self.wd, iht.OUTIL_SANTE),
            f"parser.add_argument(\n    {iht.MARQUE_OUTIL},\n)\n",
        )
        ecrire(os.path.join(self.wd, ".venv.erplibre", "bin", "python"), "")
        self.service = os.path.join(self.unites, SERVICE)
        self.minuterie = os.path.join(self.unites, MINUTERIE)
        self.reponses = []
        self.questions = []
        self.systeme.uid = lambda compte: 0 if compte == "root" else 1000

    def demander(self, question):
        self.questions.append(question)
        if not self.reponses:
            raise EOFError
        return self.reponses.pop(0)

    def lancer(self, *options, service="erplibre_demo"):
        self.questions = []
        argv = ["--root", self.racine]
        if service:
            argv += ["--service", service]
        argv += list(options)
        sortie, erreurs = io.StringIO(), io.StringIO()
        rapport = report.Rapport(flux=sortie, erreurs=erreurs, couleur=False)
        with (
            contextlib.redirect_stdout(sortie),
            contextlib.redirect_stderr(erreurs),
        ):
            try:
                code = iht.main(argv, self.systeme, rapport, self.demander)
            except SystemExit as fin:
                code = fin.code
        self.sortie, self.erreurs = sortie.getvalue(), erreurs.getvalue()
        return code

    def lire(self, chemin):
        with open(chemin) as f:
            return f.read()

    def execstart(self, texte):
        for ligne in texte.splitlines():
            if ligne.strip().startswith("ExecStart="):
                return ligne.strip()
        self.fail("no ExecStart")

    def profil(self, doc):
        chemin = os.path.join(PROFILS, "erplibre_demo.service.json")
        complet = {"version": 1, "service": "erplibre_demo.service"}
        complet.update(doc)
        with open(chemin, "w") as f:
            json.dump(complet, f)
        os.chmod(chemin, 0o644)
        self.addCleanup(os.remove, chemin)
        return chemin


class TestTextes(unittest.TestCase):
    """Le texte des unités, généré pour des valeurs inventées."""

    def test_service_de_l_instance(self):
        argv = ["/opt/exemple/python", "/opt/exemple/health_check.py"]
        texte = iht.contenu_service(
            "Exemple",
            argv,
            utilisateur="demo",
            groupe="demo",
            checkout="/opt/exemple",
            apres="odoo-exemple.service",
            sur_echec="notification-exemple@%n.service",
        )
        lignes = texte.splitlines()
        self.assertEqual(lignes[0], iht.MARQUE)
        for attendue in (
            "After=odoo-exemple.service",
            "OnFailure=notification-exemple@%n.service",
            "Type=oneshot",
            "User=demo",
            "Group=demo",
            "WorkingDirectory=/opt/exemple",
            f"TimeoutStartSec={iht.DUREE_MAX_S}",
            "SyslogIdentifier=erplibre-health",
            "ExecStart=" + " ".join(argv),
        ):
            self.assertIn(attendue, lignes)
        self.assertNotIn("[Install]", lignes)
        self.assertFalse(any(x.startswith("SuccessExit") for x in lignes))

    def test_service_de_l_hote(self):
        texte = iht.contenu_service("Exemple", ["/usr/bin/python3"], succes=(1,))
        self.assertIn("SuccessExitStatus=1", texte.splitlines())
        self.assertNotIn("User=", texte)
        self.assertNotIn("OnFailure=", texte)

    def test_minuterie_sans_rattrapage(self):
        texte = iht.contenu_minuterie("Exemple", "exemple.service", "hourly", "5min")
        lignes = texte.splitlines()
        for attendue in (
            "OnCalendar=hourly",
            "RandomizedDelaySec=5min",
            "Unit=exemple.service",
            "WantedBy=timers.target",
        ):
            self.assertIn(attendue, lignes)
        self.assertNotIn("Persistent", texte)

    def test_noms(self):
        self.assertEqual(
            iht.noms_unites("odoo@exemple.service"),
            (
                "erplibre-health-odoo-exemple.service",
                "erplibre-health-odoo-exemple.timer",
            ),
        )
        self.assertEqual(
            iht.type_unite_echec("notification-exemple@%n"),
            "notification-exemple@%n.service",
        )
        for invalide in (
            "a b",
            "x;y",
            "a%",
            "",
            "poweroff.target",
            "reboot.target",
            "notification-exemple.socket",
        ):
            with self.subTest(valeur=invalide):
                with self.assertRaises(iht.argparse.ArgumentTypeError):
                    iht.type_unite_echec(invalide)


class TestSimulation(Base):
    def test_simulation_par_defaut_n_ecrit_rien(self):
        self.assertEqual(self.lancer(), iht.CODE_OK, self.erreurs)
        self.assertEqual(os.listdir(self.unites), [])
        for attendue in (
            "After=erplibre_demo.service",
            "User=demo",
            "OnCalendar=hourly",
            f"Unit={SERVICE}",
            f"systemctl enable --now {MINUTERIE}",
        ):
            self.assertIn(attendue, self.sortie)
        self.assertNotIn("Persistent", self.sortie)
        self.assertIn(
            iht.t("Simulation finished: nothing was written. Add --apply to install."),
            self.sortie,
        )
        ligne = self.execstart(self.sortie)
        for morceau in (
            os.path.join(self.wd, ".venv.erplibre", "bin", "python"),
            os.path.join(self.wd, iht.OUTIL_SANTE),
            "--local --service erplibre_demo.service",
            "--no-profile",
        ):
            self.assertIn(morceau, ligne)
        for absente in ("--url", "--mail-days", "--timeout", "--assets"):
            self.assertNotIn(absente, ligne)
        self.assertFalse(
            any(a.startswith("systemctl daemon") for a in self.systeme.appels)
        )

    def test_valeurs_tapees_ecrites(self):
        code = self.lancer(
            "--url",
            URL,
            "--assets",
            "--mail-days",
            "3",
            "--on-calendar",
            "*-*-* *:20:00",
            "--randomized-delay",
            "2min",
            "--on-failure",
            "notification-exemple@%n",
        )
        self.assertEqual(code, iht.CODE_OK, self.erreurs)
        ligne = self.execstart(self.sortie)
        for morceau in (f"--url {URL}", "--assets", "--mail-days 3"):
            self.assertIn(morceau, ligne)
        self.assertIn("OnCalendar=*-*-* *:20:00", self.sortie)
        self.assertIn("RandomizedDelaySec=2min", self.sortie)
        self.assertIn("OnFailure=notification-exemple@%n.service", self.sortie)
        self.assertNotIn("OnFailure=", self.execstart(self.sortie))
        # Un nom à spécificateur n'est pas cherché : systemctl le dirait
        # absent, et l'avertissement serait faux.
        self.assertNotIn(
            iht.t("{unit} is not loaded: OnFailure= would start nothing.").format(
                unit="notification-exemple@%n.service"
            ),
            self.sortie,
        )
        self.assertFalse(any("%n" in a for a in self.systeme.appels if "show" in a))

    def test_zero_jour_de_courriels_ecrit(self):
        # 0 désactive le contrôle : il s'écrit, il ne vaut pas « absent ».
        self.assertEqual(self.lancer("--mail-days", "0"), iht.CODE_OK, self.erreurs)
        ligne = self.execstart(self.sortie)
        self.assertIn("--mail-days 0", ligne)
        self.assertIn("--no-profile", ligne)

    def test_cible_refusee_pour_on_failure(self):
        for cible in ("poweroff.target", "reboot.target"):
            with self.subTest(cible=cible):
                code = self.lancer("--on-failure", cible)
                self.assertEqual(code, iht.CODE_REFUS)
                self.assertIn(
                    iht.t(
                        "--on-failure takes a .service unit, such as a mail"
                        " sender: {name}"
                    ).format(name=cible),
                    self.erreurs,
                )
                self.assertNotIn("OnFailure=", self.sortie)

    def test_unite_d_echec_chargee_sans_avertissement(self):
        code = self.lancer("--on-failure", "erplibre_demo")
        self.assertEqual(code, iht.CODE_OK, self.erreurs)
        self.assertIn("OnFailure=erplibre_demo.service", self.sortie)
        self.assertNotIn(
            iht.t("{unit} is not loaded: OnFailure= would start nothing.").format(
                unit="erplibre_demo.service"
            ),
            self.sortie,
        )

    def test_hors_root_l_acces_n_est_pas_verifie(self):
        self.systeme.euid_valeur = 1000
        self.assertEqual(self.lancer(), iht.CODE_OK, self.erreurs)
        self.assertIn(
            iht.t(
                "Access of {user} to the health check: not checked (requires sudo)."
            ).format(user="demo"),
            self.sortie,
        )
        self.assertFalse(any(a.startswith("runuser") for a in self.systeme.appels))

    def test_unite_d_echec_inconnue_avertit(self):
        self.assertEqual(self.lancer("--on-failure", "inconnue-exemple"), iht.CODE_OK)
        self.assertIn(
            iht.t("{unit} is not loaded: OnFailure= would start nothing.").format(
                unit="inconnue-exemple.service"
            ),
            self.sortie,
        )

    def test_ancien_checkout_remplace_par_celui_ci(self):
        ecrire(os.path.join(self.wd, iht.OUTIL_SANTE), "ancien\n")
        self.assertEqual(self.lancer(), iht.CODE_OK, self.erreurs)
        self.assertIn(
            os.path.join(iht.RACINE, iht.OUTIL_SANTE),
            self.execstart(self.sortie),
        )
        self.assertIn(
            iht.t(
                "The unit's working directory has no {tool} that knows these"
                " options: this checkout is used, {path}."
            ).format(tool=iht.OUTIL_SANTE, path=iht.RACINE),
            self.sortie,
        )

    def test_refus_d_analyse(self):
        for options, message in (
            (("--yes",), iht.t("--yes goes with --apply.")),
            (
                ("--dkim-selector", "exemple"),
                iht.t("--dkim-selector requires --mail-domain."),
            ),
            (
                ("--connect-to", "127.0.0.1"),
                iht.t("--connect-to requires --url."),
            ),
        ):
            with self.subTest(options=options):
                self.assertEqual(self.lancer(*options), iht.CODE_REFUS)
                self.assertIn(message, self.erreurs)
        # Une URL qui porte un identifiant ne s'écrit jamais dans l'unité.
        code = self.lancer("--url", "https://compte:mdp@odoo.example.org")
        self.assertEqual(code, iht.CODE_REFUS)
        self.assertEqual(os.listdir(self.unites), [])

    def test_calendrier_refuse(self):
        self.systeme.calendrier_code = 1
        self.assertEqual(self.lancer(), iht.CODE_REFUS)
        self.assertIn(
            iht.t("Invalid OnCalendar value: {value}").format(value="hourly"),
            self.erreurs,
        )


class TestApply(Base):
    def test_apply_exige_root(self):
        self.systeme.euid_valeur = 1000
        self.assertEqual(self.lancer("--apply", "--yes"), iht.CODE_REFUS)
        self.assertIn(iht.t("Root is required (sudo) with --apply."), self.erreurs)
        self.assertEqual(os.listdir(self.unites), [])

    def test_apply_avec_yes(self):
        self.assertEqual(self.lancer("--apply", "--yes"), iht.CODE_OK, self.erreurs)
        for chemin in (self.service, self.minuterie):
            self.assertTrue(self.lire(chemin).startswith(iht.MARQUE + "\n"))
            self.assertEqual(stat.S_IMODE(os.stat(chemin).st_mode), 0o644)
        self.assertIn("systemctl daemon-reload", self.systeme.appels)
        self.assertIn(f"systemctl enable --now {MINUTERIE}", self.systeme.appels)
        self.assertEqual(self.questions, [])
        self.assertIn(
            iht.t("Health check scheduled: {timer} ({calendar}).").format(
                timer=MINUTERIE, calendar="hourly"
            ),
            self.sortie,
        )
        self.assertIn("systemctl --failed", self.sortie)

    def test_apply_demande_d_abord(self):
        self.reponses = ["n"]
        self.assertEqual(self.lancer("--apply"), iht.CODE_REFUS)
        self.assertEqual(len(self.questions), 1)
        self.assertEqual(os.listdir(self.unites), [])
        self.assertIn(iht.t("Not confirmed: nothing was written."), self.erreurs)
        # Une entrée fermée vaut non.
        self.assertEqual(self.lancer("--apply"), iht.CODE_REFUS)
        self.reponses = ["y"]
        self.assertEqual(self.lancer("--apply"), iht.CODE_OK, self.erreurs)
        self.assertTrue(os.path.exists(self.minuterie))

    def test_echec_de_systemctl(self):
        self.systeme.codes_systemctl["enable"] = 1
        self.assertEqual(self.lancer("--apply", "--yes"), iht.CODE_ECHEC)

    def test_unite_etrangere_jamais_remplacee(self):
        ecrire(self.minuterie, "[Timer]\n")
        self.assertEqual(self.lancer("--apply", "--yes"), iht.CODE_REFUS)
        self.assertEqual(self.lire(self.minuterie), "[Timer]\n")
        self.assertFalse(os.path.exists(self.service))
        self.assertEqual(self.lancer("--remove", "--apply", "--yes"), iht.CODE_REFUS)
        self.assertTrue(os.path.exists(self.minuterie))

    def test_autre_instance_jamais_remplacee(self):
        # Même nom de service pour une autre unité Odoo.
        autre = iht.MARQUE + "\n[Unit]\nAfter=erplibre@demo.service\n"
        ecrire(self.service, autre)
        refus = iht.t(
            "{path} serves another Odoo unit, {unit}: nothing was changed."
        ).format(path=self.service, unit="erplibre@demo.service")
        self.assertEqual(self.lancer("--apply", "--yes"), iht.CODE_REFUS)
        self.assertIn(refus, self.erreurs)
        self.assertEqual(self.lire(self.service), autre)
        self.assertEqual(self.lancer("--remove", "--apply", "--yes"), iht.CODE_REFUS)
        self.assertIn(refus, self.erreurs)
        self.assertTrue(os.path.exists(self.service))

    def test_root_refuse(self):
        refus = iht.t(
            "The health check never runs as root ({user}): give --user with"
            " an unprivileged account, such as the Odoo account."
        ).format(user="root")
        self.assertEqual(self.lancer("--user", "root"), iht.CODE_REFUS)
        self.assertIn(refus, self.erreurs)
        # Sans User=, l'unité Odoo tourne sous root.
        self.systeme.proprietes["User"] = ""
        self.systeme.utilisateur_courant = lambda: "operateur"
        self.assertEqual(self.lancer(), iht.CODE_REFUS)
        self.assertIn(refus, self.erreurs)
        self.assertEqual(self.lancer("--user", "demo"), iht.CODE_OK)
        self.assertIn("User=demo", self.sortie)

    def test_compte_sans_acces(self):
        self.systeme.inaccessibles.add(os.path.join(self.wd, iht.OUTIL_SANTE))
        self.assertEqual(self.lancer(), iht.CODE_REFUS)
        self.assertIn(
            iht.t(
                "{user} cannot use {path}: every scheduled health check would"
                " fail. Give it access, or install from a checkout it can"
                " read."
            ).format(user="demo", path=os.path.join(self.wd, iht.OUTIL_SANTE)),
            self.erreurs,
        )

    def test_retrait(self):
        self.assertEqual(self.lancer("--apply", "--yes"), iht.CODE_OK)
        self.assertEqual(self.lancer("--remove"), iht.CODE_OK)
        self.assertTrue(os.path.exists(self.minuterie))
        self.assertIn(f"systemctl disable --now {MINUTERIE}", self.sortie)
        self.assertIn(f"systemctl stop {SERVICE}", self.sortie)
        code = self.lancer("--remove", "--apply", "--yes")
        self.assertEqual(code, iht.CODE_OK, self.erreurs)
        self.assertEqual(os.listdir(self.unites), [])
        self.assertIn(f"systemctl disable --now {MINUTERIE}", self.systeme.appels)
        self.assertEqual(self.lancer("--remove"), iht.CODE_OK)
        self.assertIn(
            iht.t("Nothing to remove for {unit}.").format(unit=MINUTERIE),
            self.sortie,
        )

    def test_retrait_sans_service_trouve_l_unite(self):
        self.systeme.liste_unites = "erplibre_demo.service loaded active running Odoo\n"
        self.assertEqual(self.lancer("--apply", "--yes"), iht.CODE_OK)
        code = self.lancer("--remove", "--apply", "--yes", service=None)
        self.assertEqual(code, iht.CODE_OK, self.erreurs)
        self.assertEqual(os.listdir(self.unites), [])
        self.assertIn(f"systemctl disable --now {MINUTERIE}", self.systeme.appels)

    def test_retrait_sans_service_garde_l_autre_instance(self):
        self.systeme.liste_unites = "erplibre_demo.service loaded active running Odoo\n"
        autre = iht.MARQUE + "\n[Unit]\nAfter=erplibre@demo.service\n"
        ecrire(self.service, autre)
        code = self.lancer("--remove", "--apply", "--yes", service=None)
        self.assertEqual(code, iht.CODE_REFUS)
        self.assertIn(
            iht.t(
                "{path} serves another Odoo unit, {unit}: nothing was changed."
            ).format(path=self.service, unit="erplibre@demo.service"),
            self.erreurs,
        )
        self.assertEqual(self.lire(self.service), autre)

    def test_retrait_demande_d_abord(self):
        self.assertEqual(self.lancer("--apply", "--yes"), iht.CODE_OK)
        self.reponses = ["n"]
        self.assertEqual(self.lancer("--remove", "--apply"), iht.CODE_REFUS)
        self.assertTrue(os.path.exists(self.minuterie))


class TestModeProfil(Base):
    def test_le_profil_est_relu_a_chaque_passage(self):
        chemin = self.profil({"health_check": {"url": [URL], "mail_days": 5}})
        self.assertEqual(self.lancer("--mail-days", "2"), iht.CODE_OK)
        ligne = self.execstart(self.sortie)
        self.assertIn(f"--profile {chemin} --profile-required", ligne)
        self.assertIn("--mail-days 2", ligne)
        self.assertNotIn("--url", ligne)
        self.assertNotIn("--no-profile", ligne)

    def test_profil_illisible_fige_les_valeurs(self):
        chemin = self.profil({"health_check": {"url": [URL]}})
        self.systeme.inaccessibles.add(chemin)
        self.assertEqual(self.lancer(), iht.CODE_OK, self.erreurs)
        ligne = self.execstart(self.sortie)
        self.assertIn(f"--url {URL}", ligne)
        self.assertIn("--no-profile", ligne)
        self.assertIn(
            iht.t(
                "{user} cannot read the profile {path}: ExecStart holds every"
                " value, and an edit of the profile needs a reinstall."
            ).format(user="demo", path=chemin),
            self.sortie,
        )

    def test_zero_jour_de_courriels_tape_devant_le_profil(self):
        chemin = self.profil({"health_check": {"mail_days": 5}})
        self.assertEqual(self.lancer("--mail-days", "0"), iht.CODE_OK)
        ligne = self.execstart(self.sortie)
        self.assertIn("--mail-days 0", ligne)
        self.assertIn(f"--profile {chemin} --profile-required", ligne)

    def test_zero_jour_de_courriels_du_profil_fige(self):
        chemin = self.profil({"health_check": {"mail_days": 0}})
        self.systeme.inaccessibles.add(chemin)
        self.assertEqual(self.lancer(), iht.CODE_OK, self.erreurs)
        ligne = self.execstart(self.sortie)
        self.assertIn("--mail-days 0", ligne)
        self.assertIn("--no-profile", ligne)

    def test_cible_du_profil_refusee(self):
        chemin = self.profil({"health_timer": {"on_failure": "poweroff.target"}})
        self.assertEqual(self.lancer(), iht.CODE_REFUS)
        self.assertIn(chemin, self.erreurs)
        self.assertIn("on_failure", self.erreurs)
        self.assertNotIn("OnFailure=", self.sortie)

    def test_calendrier_du_profil(self):
        self.profil(
            {
                "health_timer": {
                    "on_calendar": "*-*-* *:40:00",
                    "on_failure": "notification-exemple@%n.service",
                }
            }
        )
        self.assertEqual(self.lancer(), iht.CODE_OK, self.erreurs)
        self.assertIn("OnCalendar=*-*-* *:40:00", self.sortie)
        self.assertIn("OnFailure=notification-exemple@%n.service", self.sortie)


class TestHote(Base):
    def setUp(self):
        super().setUp()
        os.makedirs(os.path.join(self.racine, "etc", "pve"))
        self.service = os.path.join(self.unites, iht.UNITES_HOTE[0])
        self.minuterie = os.path.join(self.unites, iht.UNITES_HOTE[1])
        self.outil = os.path.realpath(os.path.join(iht.RACINE, iht.OUTIL_HOTE))

    def hote(self, *options):
        return self.lancer("--host", *options, service=None)

    def test_simulation_sous_root(self):
        self.assertEqual(self.hote(), iht.CODE_OK, self.erreurs)
        self.assertEqual(os.listdir(self.unites), [])
        self.assertEqual(
            self.execstart(self.sortie),
            f"ExecStart={iht.PYTHON_SYSTEME} -I {self.outil} --health",
        )
        self.assertIn("SuccessExitStatus=1", self.sortie)
        self.assertIn("SyslogIdentifier=erplibre-host-health", self.sortie)
        self.assertNotIn("User=", self.sortie)
        self.assertNotIn("--profile", self.sortie)

    def test_apply_puis_retrait(self):
        code = self.hote("--apply", "--yes", "--on-calendar", "daily")
        self.assertEqual(code, iht.CODE_OK, self.erreurs)
        self.assertIn("OnCalendar=daily", self.lire(self.minuterie))
        self.assertIn(
            f"systemctl enable --now {iht.UNITES_HOTE[1]}",
            self.systeme.appels,
        )
        code = self.hote("--remove", "--apply", "--yes")
        self.assertEqual(code, iht.CODE_OK, self.erreurs)
        self.assertEqual(os.listdir(self.unites), [])

    def test_pas_un_hote_proxmox(self):
        os.rmdir(os.path.join(self.racine, "etc", "pve"))
        self.assertEqual(self.hote(), iht.CODE_REFUS)
        self.assertIn(
            iht.t(
                "{path} is missing: this is not a Proxmox VE host, and"
                " --host schedules the health of one."
            ).format(path=os.path.join(self.racine, "etc", "pve")),
            self.erreurs,
        )

    def test_audit_modifiable_par_un_autre_compte(self):
        refus = iht.t(
            "{path} can be changed by an account other than root, and root"
            " would run it: install from a checkout owned by root and"
            " writable by root only."
        )
        parent = os.path.dirname(self.outil)
        # La remontée va jusqu'à « / », pas seulement au premier parent.
        ancetre = os.path.dirname(os.path.realpath(iht.RACINE))
        for ensemble, chemin in (
            (self.systeme.etrangers, self.outil),
            (self.systeme.ouverts, parent),
            (self.systeme.ouverts, ancetre),
            (self.systeme.etrangers, ancetre),
            (self.systeme.etrangers, "/"),
        ):
            with self.subTest(chemin=chemin):
                ensemble.add(chemin)
                self.assertEqual(self.hote(), iht.CODE_REFUS)
                self.assertIn(refus.format(path=chemin), self.erreurs)
                ensemble.discard(chemin)

    def test_options_de_l_instance_refusees(self):
        for options in (("--url", URL), ("--user", "demo"), ("--assets",)):
            with self.subTest(options=options):
                self.assertEqual(self.hote(*options), iht.CODE_REFUS)
                self.assertIn(
                    iht.t("--host checks this host: {option} does not apply.").format(
                        option=options[0]
                    ),
                    self.erreurs,
                )


if __name__ == "__main__":
    unittest.main()
