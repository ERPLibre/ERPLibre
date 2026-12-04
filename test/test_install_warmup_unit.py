#!/usr/bin/env python3
# © 2026 TechnoLibre (http://www.technolibre.ca)
# License AGPL-3.0 or later (http://www.gnu.org/licenses/agpl)

"""script/systemd/install_warmup_unit.py : unité écrite, refus, retrait.

Tout chemin écrit passe sous `--root`, un dossier temporaire. systemctl,
`runuser … test` et `systemd-creds` sont joués par le `FauxSysteme` de
test_install_backup_timer, qui note chaque appel ; passwd et group sont
remplacés. Aucun systemctl réel n'est lancé, aucun fichier n'est écrit
sous /etc.

Les profils de production se lisent dans un dossier temporaire
(`profil_isole`) : le vrai `private/production` n'est jamais touché. Les
messages attendus sont composés par `t()` : les tests passent dans les deux
langues.

Données inventées : base `demo_db`, compte `demo`, unité
`erplibre_demo.service`.
"""

import contextlib
import io
import json
import os
import stat
import sys
import tempfile
import unittest

sys.path.append(os.path.normpath(os.path.join(os.path.dirname(__file__), "..")))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from test_install_backup_timer import FauxSysteme, ecrire  # noqa: E402

from script.lib_ops import report  # noqa: E402
from script.systemd import install_warmup_unit as iwu  # noqa: E402

PROFILS = None
UNITE = "erplibre-warmup-erplibre_demo.service"
CLE = "cle-api-inventee-4321"


def setUpModule():
    global PROFILS
    from profil_isole import profil_isole

    PROFILS = profil_isole()


def tearDownModule():
    from profil_isole import tearDownModule as defaire

    defaire()


class Base(unittest.TestCase):
    def setUp(self):
        d = tempfile.TemporaryDirectory()
        self.addCleanup(d.cleanup)
        self.bac = os.path.realpath(d.name)
        self.racine = os.path.join(self.bac, "racine")
        self.unites = os.path.join(self.racine, "etc", "systemd", "system")
        os.makedirs(self.unites)
        self.systeme = FauxSysteme(self.bac, self.racine)
        self.wd = self.systeme.wd
        ecrire(os.path.join(self.wd, "run.sh"), "#!/bin/bash\n")
        ecrire(os.path.join(self.wd, "config.conf"), "[options]\n")
        ecrire(
            os.path.join(self.wd, iwu.OUTIL),
            f"parser.add_argument({iwu.MARQUE_OUTIL})\n",
        )
        ecrire(os.path.join(self.wd, ".venv.erplibre", "bin", "python"), "")
        self.unite = os.path.join(self.unites, UNITE)
        self.reponses = []
        self.systeme.uid = lambda compte: 0 if compte == "root" else 1000

    def demander(self, question):
        self.questions.append(question)
        if not self.reponses:
            raise EOFError
        return self.reponses.pop(0)

    def lancer(self, *options):
        self.questions = []
        argv = ["--service", "erplibre_demo", "--root", self.racine]
        argv += list(options)
        sortie, erreurs = io.StringIO(), io.StringIO()
        rapport = report.Rapport(flux=sortie, erreurs=erreurs, couleur=False)
        with (
            contextlib.redirect_stdout(sortie),
            contextlib.redirect_stderr(erreurs),
        ):
            try:
                code = iwu.main(argv, self.systeme, rapport, self.demander)
            except SystemExit as fin:
                code = fin.code
        self.sortie, self.erreurs = sortie.getvalue(), erreurs.getvalue()
        return code

    def lire(self, chemin=None):
        with open(chemin or self.unite) as f:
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


class TestUnitText(unittest.TestCase):
    """Le texte de l'unité, généré pour une unité Odoo inventée."""

    def test_unit_text_for_a_fake_service(self):
        import types

        plan = types.SimpleNamespace(utilisateur="demo")
        argv = ["/opt/exemple/python", "/opt/exemple/warmup_http.py", "--deep"]
        texte = iwu.contenu_service(
            plan,
            "odoo-exemple.service",
            "demo",
            "/opt/exemple",
            argv,
            90,
            120,
            ["LoadCredentialEncrypted=warmup.api_key:/etc/x"],
            "/bin/sleep",
        )
        lignes = texte.splitlines()
        self.assertEqual(lignes[0], iwu.MARQUE)
        for attendue in (
            "After=odoo-exemple.service",
            "Requisite=odoo-exemple.service",
            "PartOf=odoo-exemple.service",
            "Type=oneshot",
            "User=demo",
            "Group=demo",
            "WorkingDirectory=/opt/exemple",
            "ExecStartPre=/bin/sleep 90",
            "LoadCredentialEncrypted=warmup.api_key:/etc/x",
            "ExecStart=" + " ".join(argv),
            "WantedBy=odoo-exemple.service",
            f"TimeoutStartSec={90 + 120 + iwu.MARGE_S}",
        ):
            self.assertIn(attendue, lignes)
        self.assertLess(
            lignes.index("ExecStartPre=/bin/sleep 90"),
            lignes.index("ExecStart=" + " ".join(argv)),
        )
        sans_attente = iwu.contenu_service(
            plan, "odoo-exemple.service", "demo", "/opt/exemple", argv, 0, 120
        )
        self.assertNotIn("ExecStartPre", sans_attente)

    def test_unit_name(self):
        self.assertEqual(
            iwu.nom_unite("odoo-exemple.service"),
            "erplibre-warmup-odoo-exemple.service",
        )
        self.assertEqual(
            iwu.nom_unite("odoo@exemple.service"),
            "erplibre-warmup-odoo-exemple.service",
        )


class TestSimulation(Base):
    def test_simulation_by_default_writes_nothing(self):
        self.assertEqual(self.lancer(), iwu.CODE_OK, self.erreurs)
        self.assertEqual(os.listdir(self.unites), [])
        self.assertIn("[Unit]", self.sortie)
        self.assertIn("WantedBy=erplibre_demo.service", self.sortie)
        self.assertIn(
            iwu.t("Simulation finished: nothing was written. Add --apply to install."),
            self.sortie,
        )
        ligne = self.execstart(self.sortie)
        for morceau in (
            os.path.join(self.wd, iwu.OUTIL),
            "--deep --local --service erplibre_demo.service",
            "--database demo_db",
            "--no-profile",
        ):
            self.assertIn(morceau, ligne)
        self.assertNotIn("--repeat", ligne)
        self.assertFalse(
            any(a.startswith("systemctl daemon") for a in self.systeme.appels)
        )

    def test_values_typed_are_written(self):
        code = self.lancer(
            "--repeat", "3", "--page", "/lourde", "--delay", "0", "--strict"
        )
        self.assertEqual(code, iwu.CODE_OK, self.erreurs)
        ligne = self.execstart(self.sortie)
        self.assertIn("--repeat 3", ligne)
        self.assertIn("--page /lourde", ligne)
        self.assertIn("--strict", ligne)
        self.assertNotIn("ExecStartPre", self.sortie)

    def test_old_checkout_falls_back_on_this_one(self):
        ecrire(os.path.join(self.wd, iwu.OUTIL), "ancien\n")
        self.assertEqual(self.lancer(), iwu.CODE_OK, self.erreurs)
        self.assertIn(os.path.join(iwu.RACINE, iwu.OUTIL), self.execstart(self.sortie))
        self.assertIn(
            iwu.t(
                "The unit's working directory has no {tool} that knows these"
                " options: this checkout is used, {path}."
            ).format(tool=iwu.OUTIL, path=iwu.RACINE),
            self.sortie,
        )

    def test_yes_needs_apply(self):
        self.assertEqual(self.lancer("--yes"), iwu.CODE_REFUS)
        self.assertIn(iwu.t("--yes goes with --apply."), self.erreurs)


class TestApply(Base):
    def test_apply_requires_root(self):
        self.systeme.euid_valeur = 1000
        self.assertEqual(self.lancer("--apply", "--yes"), iwu.CODE_REFUS)
        self.assertIn(iwu.t("Root is required (sudo) with --apply."), self.erreurs)
        self.assertFalse(os.path.exists(self.unite))

    def test_apply_with_yes(self):
        self.assertEqual(self.lancer("--apply", "--yes"), iwu.CODE_OK, self.erreurs)
        texte = self.lire()
        self.assertTrue(texte.startswith(iwu.MARQUE + "\n"))
        self.assertEqual(stat.S_IMODE(os.stat(self.unite).st_mode), 0o644)
        self.assertIn("systemctl daemon-reload", self.systeme.appels)
        self.assertIn(f"systemctl enable {UNITE}", self.systeme.appels)
        self.assertFalse(
            any(a.startswith("systemctl start") for a in self.systeme.appels)
        )
        self.assertEqual(self.questions, [])

    def test_apply_asks_first(self):
        self.reponses = ["n"]
        self.assertEqual(self.lancer("--apply"), iwu.CODE_REFUS)
        self.assertEqual(len(self.questions), 1)
        self.assertFalse(os.path.exists(self.unite))
        self.assertIn(iwu.t("Not confirmed: nothing was written."), self.erreurs)
        # Une entrée fermée vaut non.
        self.assertEqual(self.lancer("--apply"), iwu.CODE_REFUS)
        self.reponses = ["y"]
        self.assertEqual(self.lancer("--apply"), iwu.CODE_OK, self.erreurs)
        self.assertTrue(os.path.exists(self.unite))

    def test_a_foreign_unit_is_never_replaced(self):
        ecrire(self.unite, "[Unit]\n")
        self.assertEqual(self.lancer("--apply", "--yes"), iwu.CODE_REFUS)
        self.assertEqual(self.lire(), "[Unit]\n")
        self.assertEqual(self.lancer("--remove", "--apply", "--yes"), 2)
        self.assertTrue(os.path.exists(self.unite))

    def test_another_instance_is_never_replaced(self):
        # Même nom d'unité de préchauffage pour une autre unité Odoo.
        autre = iwu.MARQUE + "\n[Install]\nWantedBy=erplibre@demo.service\n"
        ecrire(self.unite, autre)
        refus = iwu.t(
            "{path} serves another Odoo unit, {unit}: nothing was changed."
        ).format(path=self.unite, unit="erplibre@demo.service")
        self.assertEqual(self.lancer("--apply", "--yes"), iwu.CODE_REFUS)
        self.assertIn(refus, self.erreurs)
        self.assertEqual(self.lire(), autre)
        self.assertEqual(self.lancer("--remove", "--apply", "--yes"), iwu.CODE_REFUS)
        self.assertIn(refus, self.erreurs)
        self.assertTrue(os.path.exists(self.unite))

    def test_root_is_refused(self):
        refus = iwu.t(
            "The warm-up never runs as root ({user}): give --user with an"
            " unprivileged account, such as the Odoo account."
        ).format(user="root")
        for options in (("--user", "root"), ("--user", "root", "--apply")):
            self.assertEqual(self.lancer(*options), iwu.CODE_REFUS, options)
            self.assertIn(refus, self.erreurs)
        self.assertFalse(os.path.exists(self.unite))

    def test_unit_without_user_runs_as_root(self):
        # Sans User=, systemd lance l'unité Odoo sous root : la simulation
        # le dit comme l'exécution réelle, jamais le compte courant.
        self.systeme.proprietes["User"] = ""
        self.systeme.utilisateur_courant = lambda: "operateur"
        refus = iwu.t(
            "The warm-up never runs as root ({user}): give --user with an"
            " unprivileged account, such as the Odoo account."
        ).format(user="root")
        self.assertEqual(self.lancer(), iwu.CODE_REFUS)
        self.assertIn(refus, self.erreurs)
        self.assertNotIn("User=operateur", self.sortie)
        self.assertEqual(self.lancer("--user", "demo"), iwu.CODE_OK)
        self.assertIn("User=demo", self.sortie)

    def test_remove(self):
        self.assertEqual(self.lancer("--apply", "--yes"), iwu.CODE_OK)
        self.assertEqual(self.lancer("--remove"), iwu.CODE_OK)
        self.assertTrue(os.path.exists(self.unite))
        self.assertIn(f"systemctl disable --now {UNITE}", self.sortie)
        code = self.lancer("--remove", "--apply", "--yes")
        self.assertEqual(code, iwu.CODE_OK, self.erreurs)
        self.assertFalse(os.path.exists(self.unite))
        self.assertIn(f"systemctl disable --now {UNITE}", self.systeme.appels)
        self.assertEqual(self.lancer("--remove"), iwu.CODE_OK)
        self.assertIn(
            iwu.t("Nothing to remove for {unit}.").format(unit=UNITE),
            self.sortie,
        )


class TestApiKey(Base):
    """La clé d'API devient un credential de l'unité, jamais du texte ;
    `--login` ne s'écrit qu'avec elle."""

    def setUp(self):
        super().setUp()
        self.cle = os.path.join(self.bac, "cle")
        ecrire(self.cle, CLE + "\n")
        os.chmod(self.cle, 0o600)

    def test_login_without_key_is_not_written(self):
        self.assertEqual(self.lancer("--login", "lecteur"), iwu.CODE_OK)
        self.assertNotIn("--login", self.execstart(self.sortie))
        self.assertIn(
            iwu.t(
                "--login {login} is not written: the unit receives no API key"
                " (give --credential {name}=PATH)."
            ).format(login="lecteur", name=iwu.SECRET),
            self.sortie,
        )

    def test_the_key_becomes_an_encrypted_credential(self):
        code = self.lancer(
            "--login",
            "lecteur",
            "--credential",
            f"{iwu.SECRET}={self.cle}",
            "--apply",
            "--yes",
        )
        self.assertEqual(code, iwu.CODE_OK, self.erreurs)
        texte = self.lire()
        self.assertNotIn(CLE, texte)
        self.assertNotIn(CLE, self.sortie + self.erreurs)
        self.assertIn("LoadCredentialEncrypted=warmup.api_key:", texte)
        self.assertIn("--login lecteur", self.execstart(texte))
        argv, donnees = self.systeme.entrees[0]
        self.assertEqual(argv[:2], ["systemd-creds", "encrypt"])
        self.assertIn(CLE.encode(), donnees)

    def test_the_profile_path_is_the_credential_source(self):
        self.profil({"warmup": {"api_key_file": self.cle, "login": "bot"}})
        code = self.lancer("--apply", "--yes")
        self.assertEqual(code, iwu.CODE_OK, self.erreurs)
        texte = self.lire()
        self.assertIn("LoadCredentialEncrypted=warmup.api_key:", texte)
        self.assertNotIn(CLE, texte)

    def test_remove_takes_the_credential(self):
        code = self.lancer(
            "--credential", f"{iwu.SECRET}={self.cle}", "--apply", "--yes"
        )
        self.assertEqual(code, iwu.CODE_OK, self.erreurs)
        prefixe = "LoadCredentialEncrypted=warmup.api_key:"
        lignes = [
            ligne for ligne in self.lire().splitlines() if ligne.startswith(prefixe)
        ]
        self.assertEqual(len(lignes), 1)
        credential = self.systeme.chemin(lignes[0][len(prefixe) :])
        self.assertTrue(os.path.exists(credential))
        self.assertEqual(self.lancer("--remove"), iwu.CODE_OK, self.erreurs)
        self.assertIn(credential, self.sortie)
        self.assertTrue(os.path.exists(credential))
        code = self.lancer("--remove", "--apply", "--yes")
        self.assertEqual(code, iwu.CODE_OK, self.erreurs)
        self.assertFalse(os.path.exists(credential))
        self.assertFalse(os.path.exists(self.unite))

    def test_unknown_credential_is_refused(self):
        code = self.lancer("--credential", f"autre.secret={self.cle}")
        self.assertEqual(code, iwu.CODE_REFUS)


class TestProfileMode(Base):
    def test_profile_mode_writes_only_typed_values(self):
        chemin = self.profil({"warmup": {"repeat": 3, "max_pages": 7}})
        self.assertEqual(self.lancer("--max-pages", "5"), iwu.CODE_OK)
        ligne = self.execstart(self.sortie)
        self.assertIn(f"--profile {chemin} --profile-required", ligne)
        self.assertIn("--max-pages 5", ligne)
        self.assertNotIn("--repeat", ligne)
        self.assertNotIn("--no-profile", ligne)

    def test_unreadable_profile_freezes_the_values(self):
        chemin = self.profil({"warmup": {"repeat": 3}})
        self.systeme.inaccessibles.add(chemin)
        self.assertEqual(self.lancer(), iwu.CODE_OK, self.erreurs)
        ligne = self.execstart(self.sortie)
        self.assertIn("--repeat 3", ligne)
        self.assertIn("--no-profile", ligne)
        self.assertIn(
            iwu.t(
                "{user} cannot read the profile {path}: ExecStart holds every"
                " value, and an edit of the profile needs a reinstall."
            ).format(user="demo", path=chemin),
            self.sortie,
        )

    def test_profile_delay(self):
        self.profil({"warmup_unit": {"delay": 30}})
        self.assertEqual(self.lancer(), iwu.CODE_OK, self.erreurs)
        self.assertIn("ExecStartPre=", self.sortie)
        self.assertIn(" 30\n", self.sortie)


if __name__ == "__main__":
    unittest.main()
