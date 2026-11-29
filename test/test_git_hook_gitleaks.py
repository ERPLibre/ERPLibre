#!/usr/bin/env python3
# © 2026 TechnoLibre (http://www.technolibre.ca)
# License AGPL-3.0 or later (http://www.gnu.org/licenses/agpl)
"""script/git/hooks/pre-commit : l'étape Gitleaks sur ce qui est indexé.

Chaque test pose un dépôt git jetable, une copie du hook à l'endroit où il
se cherche, et un FAUX gitleaks : un petit script qui répond à `version`,
note ses arguments, puis écrit le rapport JSON et sort avec le code que le
test demande. Le vrai Gitleaks n'est jamais lancé : PATH et HOME pointent
sur des dossiers du test.

La copie du hook n'a pas `script.todo` à côté d'elle : elle prend la copie
locale du choix de commande. Le hook du dépôt, chargé en module, prend
security_gitleaks ; les deux choix sont comparés version par version.

Ce que ces tests gardent :

- des secrets indexés refusent le commit (code 1), affichés par règle,
  fichier, ligne et empreinte, sans la valeur ni le courriel ;
- un index propre, un Gitleaks absent, en erreur, trop lent ou au rapport
  illisible laissent passer le commit (code 0), avec un avis sauf le
  propre ; une exception du hook aussi ;
- `git commit -a` transmet son index temporaire à Gitleaks ;
- la commande suit la version : `protect --staged` avant 8.20,
  `git --staged` ensuite, `--no-banner` à partir de 8.13 ;
- le rapport temporaire est supprimé après le scan.
"""

import importlib.machinery
import importlib.util
import json
import os
import shutil
import stat
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

RACINE = Path(__file__).resolve().parents[1]
HOOK = RACINE / "script" / "git" / "hooks" / "pre-commit"
IDENTITE = ["-c", "user.name=Test", "-c", "user.email=test@example.invalid"]

# Valeurs inventées : le faux rapport les porte, l'affichage ne doit pas.
SECRET = "jeton-invente-4242"
COURRIEL = "auteur-fictif@exemple.invalid"
REGLE = "generic-api-key"
FICHIER = "config/reglages.py"
EMPREINTE = f"{FICHIER}:{REGLE}:7"

FAUX_GITLEAKS = """#!{python}
import json, os, sys, time
trace = os.environ.get("FAUX_TRACE")
index = os.environ.get("FAUX_INDEX")
if index and sys.argv[1:] != ["version"]:
    with open(index, "w") as fh:
        fh.write(os.environ.get("GIT_INDEX_FILE", ""))
if trace:
    with open(trace, "a") as fh:
        fh.write(json.dumps(sys.argv[1:]) + "\\n")
if sys.argv[1:] == ["version"]:
    print(os.environ.get("FAUX_VERSION", "8.24.0"))
    sys.exit(0)
issue = os.environ.get("FAUX_ISSUE", "propre")
rapport = sys.argv[sys.argv.index("--report-path") + 1]
if issue == "dort":
    time.sleep(30)
if issue in ("fuites", "partiel"):
    with open(rapport, "w") as fh:
        json.dump(json.loads(os.environ["FAUX_RAPPORT"]), fh)
    sys.exit(3 if issue == "fuites" else 1)
if issue == "fuites_sans_rapport":
    sys.exit(3)
if issue == "illisible":
    with open(rapport, "w") as fh:
        fh.write("{{pas du json")
    sys.exit(0)
if issue == "erreur":
    print("ERR impossible de lire l'index", file=sys.stderr)
    sys.exit(1)
if issue == "journal_erreur":
    print("ERR un fichier n'a pas pu être lu", file=sys.stderr)
with open(rapport, "w") as fh:
    fh.write("[]")
sys.exit(0)
"""

UN_CONSTAT = {
    "RuleID": REGLE,
    "Description": "Generic API Key",
    "File": FICHIER,
    "StartLine": 7,
    "EndLine": 7,
    "Secret": SECRET,
    "Match": f"cle = '{SECRET}'",
    "Line": f"cle = '{SECRET}'",
    "Email": COURRIEL,
    "Author": "Auteur Fictif",
    "Fingerprint": EMPREINTE,
}


def charger(chemin, nom):
    """Le hook `chemin`, sans suffixe .py, chargé comme module `nom`."""
    chargeur = importlib.machinery.SourceFileLoader(nom, str(chemin))
    spec = importlib.util.spec_from_loader(nom, chargeur)
    module = importlib.util.module_from_spec(spec)
    chargeur.exec_module(module)
    return module


def poser_faux(dossier):
    """Écrit le faux gitleaks dans `dossier`, exécutable ; rend son chemin."""
    dossier.mkdir(parents=True, exist_ok=True)
    chemin = dossier / "gitleaks"
    chemin.write_text(FAUX_GITLEAKS.format(python=sys.executable))
    chemin.chmod(chemin.stat().st_mode | stat.S_IXUSR)
    return chemin


@unittest.skipUnless(shutil.which("git"), "git absent")
class Fixture(unittest.TestCase):
    def setUp(self):
        dossier = tempfile.TemporaryDirectory()
        self.addCleanup(dossier.cleanup)
        self.tmp = Path(dossier.name)
        self.depot = self.tmp / "depot"
        hooks = self.depot / "script" / "git" / "hooks"
        hooks.mkdir(parents=True)
        shutil.copy(HOOK, hooks)
        self.hook = hooks / "pre-commit"
        subprocess.run(
            ["git", "init", "-q", str(self.depot)],
            check=True,
            capture_output=True,
        )
        (self.depot / "a.txt").write_text("contenu\n")
        subprocess.run(
            ["git", "-C", str(self.depot), "add", "a.txt"],
            check=True,
            capture_output=True,
        )
        self.home = self.tmp / "home"
        self.home.mkdir()
        self.vide = self.tmp / "vide"
        self.vide.mkdir()
        self.bin = self.tmp / "bin"
        self.trace = self.tmp / "trace.jsonl"

    def env(self, path=None, **faux):
        env = dict(os.environ)
        env.update(
            PATH=str(path or self.bin),
            HOME=str(self.home),
            FAUX_TRACE=str(self.trace),
            FAUX_RAPPORT=json.dumps([UN_CONSTAT]),
        )
        env.update(faux)
        return env

    def lancer(self, env):
        return subprocess.run(
            [sys.executable, str(self.hook)],
            capture_output=True,
            text=True,
            cwd=str(self.depot),
            env=env,
            timeout=60,
        )

    def appels(self):
        """Les listes d'arguments reçues par le faux, hors `version`."""
        if not self.trace.exists():
            return []
        lignes = self.trace.read_text().splitlines()
        return [a for a in map(json.loads, lignes) if a != ["version"]]


class LesIssues(Fixture):
    def test_des_secrets_refusent_le_commit(self):
        poser_faux(self.bin)
        r = self.lancer(self.env(FAUX_ISSUE="fuites"))
        self.assertEqual(1, r.returncode, r.stderr)
        self.assertIn(REGLE, r.stderr)
        self.assertIn(f"{FICHIER}:7", r.stderr)
        self.assertIn(EMPREINTE, r.stderr)
        self.assertIn(".gitleaksignore", r.stderr)
        self.assertIn("git commit --no-verify", r.stderr)
        self.assertIn("REFUSÉ", r.stderr)
        for absent in (SECRET, COURRIEL, "Auteur Fictif"):
            self.assertNotIn(absent, r.stderr + r.stdout)

    def test_un_scan_partiel_qui_trouve_refuse_aussi(self):
        poser_faux(self.bin)
        r = self.lancer(self.env(FAUX_ISSUE="partiel"))
        self.assertEqual(1, r.returncode, r.stderr)
        self.assertIn(EMPREINTE, r.stderr)

    def test_des_fuites_sans_rapport_avertissent_sans_bloquer(self):
        poser_faux(self.bin)
        r = self.lancer(self.env(FAUX_ISSUE="fuites_sans_rapport"))
        self.assertEqual(0, r.returncode, r.stderr)
        self.assertIn("sans rapport lisible", r.stderr)
        self.assertIn("TODO › Execute › Security › Gitleaks", r.stderr)

    def test_avant_8_17_le_gitleaksignore_n_est_pas_lu(self):
        poser_faux(self.bin)
        r = self.lancer(self.env(FAUX_ISSUE="fuites", FAUX_VERSION="8.16.1"))
        self.assertEqual(1, r.returncode, r.stderr)
        self.assertIn("Gitleaks 8.16.1 ne lit pas ce fichier", r.stderr)
        r = self.lancer(self.env(FAUX_ISSUE="fuites", FAUX_VERSION="8.17.0"))
        self.assertNotIn("ne lit pas ce fichier", r.stderr)

    def test_un_index_propre_passe_en_silence(self):
        poser_faux(self.bin)
        r = self.lancer(self.env(FAUX_ISSUE="propre"))
        self.assertEqual(0, r.returncode, r.stderr)
        self.assertEqual("", r.stderr.strip())
        self.assertEqual(1, len(self.appels()))

    def test_sans_gitleaks_une_ligne_nomme_le_menu(self):
        r = self.lancer(self.env(path=self.vide))
        self.assertEqual(0, r.returncode, r.stderr)
        self.assertIn("Gitleaks absent", r.stderr)
        self.assertIn("TODO › Execute › Security › Gitleaks", r.stderr)

    def test_une_erreur_ne_bloque_pas(self):
        poser_faux(self.bin)
        r = self.lancer(self.env(FAUX_ISSUE="erreur"))
        self.assertEqual(0, r.returncode, r.stderr)
        self.assertIn("Gitleaks a échoué (1)", r.stderr)
        self.assertIn("impossible de lire l'index", r.stderr)
        self.assertIn("PAS bloqué", r.stderr)

    def test_un_rapport_illisible_ne_bloque_pas(self):
        poser_faux(self.bin)
        r = self.lancer(self.env(FAUX_ISSUE="illisible"))
        self.assertEqual(0, r.returncode, r.stderr)
        self.assertIn("illisible", r.stderr)

    def test_une_erreur_journalisee_par_une_vieille_version_avertit(self):
        poser_faux(self.bin)
        r = self.lancer(
            self.env(FAUX_ISSUE="journal_erreur", FAUX_VERSION="8.18.1")
        )
        self.assertEqual(0, r.returncode, r.stderr)
        self.assertIn("peut-être incomplet", r.stderr)

    def test_une_version_recente_ne_lit_pas_le_journal(self):
        poser_faux(self.bin)
        r = self.lancer(
            self.env(FAUX_ISSUE="journal_erreur", FAUX_VERSION="8.24.0")
        )
        self.assertEqual(0, r.returncode, r.stderr)
        self.assertEqual("", r.stderr.strip())

    def test_une_version_hors_serie_8_ne_scanne_pas(self):
        poser_faux(self.bin)
        r = self.lancer(self.env(FAUX_VERSION="7.6.1", FAUX_ISSUE="fuites"))
        self.assertEqual(0, r.returncode, r.stderr)
        self.assertIn("précède la série 8", r.stderr)
        self.assertEqual([], self.appels())

    def test_le_rapport_temporaire_est_supprime(self):
        poser_faux(self.bin)
        self.lancer(self.env(FAUX_ISSUE="fuites"))
        (appel,) = self.appels()
        rapport = Path(appel[appel.index("--report-path") + 1])
        self.assertTrue(rapport.is_absolute())
        self.assertFalse(rapport.exists())
        self.assertFalse(rapport.parent.exists())


class OuIlCherche(Fixture):
    def test_local_bin_quand_le_path_ne_l_a_pas(self):
        poser_faux(self.home / ".local" / "bin")
        r = self.lancer(self.env(path=self.vide, FAUX_ISSUE="fuites"))
        self.assertEqual(1, r.returncode, r.stderr)

    def test_le_venv_des_outils_de_securite(self):
        poser_faux(self.depot / ".venv.todo.security" / "bin")
        r = self.lancer(self.env(path=self.vide, FAUX_ISSUE="fuites"))
        self.assertEqual(1, r.returncode, r.stderr)

    def test_un_fichier_non_executable_ne_compte_pas(self):
        chemin = poser_faux(self.home / ".local" / "bin")
        chemin.chmod(0o600)
        r = self.lancer(self.env(path=self.vide))
        self.assertEqual(0, r.returncode, r.stderr)
        self.assertIn("Gitleaks absent", r.stderr)


class LaCommandeSuitLaVersion(Fixture):
    def commande(self, version):
        poser_faux(self.bin)
        self.trace.unlink(missing_ok=True)
        r = self.lancer(self.env(FAUX_VERSION=version))
        self.assertEqual(0, r.returncode, r.stderr)
        (appel,) = self.appels()
        return appel

    def test_protect_avant_8_20(self):
        for version in ("8.12.0", "8.18.4", "8.19.1", "8.19.3"):
            appel = self.commande(version)
            self.assertEqual(
                ["protect", "--staged", "--source", "."], appel[:4], version
            )

    def test_git_staged_a_partir_de_8_20(self):
        for version in ("v8.20.0", "8.30.1"):
            appel = self.commande(version)
            self.assertEqual(["git", "--staged"], appel[:2], version)
            self.assertEqual(".", appel[-1], version)

    def test_une_version_illisible_prend_la_syntaxe_ancienne(self):
        appel = self.commande("dev")
        self.assertEqual("protect", appel[0])
        self.assertNotIn("--no-banner", appel)

    def test_redact_toujours_no_banner_a_partir_de_8_13(self):
        self.assertNotIn("--no-banner", self.commande("8.12.0"))
        for version in ("8.12.0", "8.13.0", "8.24.0"):
            appel = self.commande(version)
            self.assertIn("--redact", appel)
            self.assertIn("--exit-code", appel)
            self.assertEqual("json", appel[appel.index("--report-format") + 1])
        self.assertIn("--no-banner", self.commande("8.13.0"))


class LaVersionDuPaquet(Fixture):
    """Un binaire construit sans version prend celle du paquet installé."""

    def test_repli_sur_le_paquet(self):
        hook = charger(self.hook, "hook_pre_commit_version")

        class Outils:
            @staticmethod
            def version_paquet(nom):
                return (8, 30, 1) if nom == "gitleaks" else None

        with mock.patch.object(hook, "_OUTILS", Outils):
            self.assertEqual((8, 30, 1), hook.version_du_paquet())
        with mock.patch.object(hook, "_OUTILS", None):
            self.assertIsNone(hook.version_du_paquet())

    def test_un_socle_qui_leve_ne_bloque_pas(self):
        hook = charger(self.hook, "hook_pre_commit_version_leve")

        class Outils:
            @staticmethod
            def version_paquet(nom):
                raise RuntimeError("cassé")

        with mock.patch.object(hook, "_OUTILS", Outils):
            self.assertIsNone(hook.version_du_paquet())


class LeDelai(Fixture):
    def test_un_scan_trop_long_est_interrompu_sans_bloquer(self):
        hook = charger(self.hook, "hook_pre_commit_copie")
        poser_faux(self.bin)
        debut = time.monotonic()
        with mock.patch.dict(os.environ, self.env(FAUX_ISSUE="dort")):
            with mock.patch("sys.stderr") as erreur:
                code = hook.secrets(str(self.depot), delai=1)
        self.assertEqual(0, code)
        self.assertLess(time.monotonic() - debut, 20)
        ecrit = "".join(c.args[0] for c in erreur.write.call_args_list)
        self.assertIn("n'a pas fini en 1 s", ecrit)

    def test_le_delai_par_defaut_est_de_60_secondes(self):
        hook = charger(self.hook, "hook_pre_commit_copie")
        self.assertEqual(60, hook.DELAI_GITLEAKS)
        poser_faux(self.bin)
        with mock.patch.dict(os.environ, self.env()), mock.patch.object(
            hook.subprocess, "run", wraps=subprocess.run
        ) as run, mock.patch("sys.stderr"):
            hook.secrets(str(self.depot))
        self.assertEqual(60, run.call_args_list[-1].kwargs["timeout"])


class LeFilet(Fixture):
    """Une panne du hook lui-même ne refuse pas le commit."""

    def test_une_exception_imprevue_devient_un_avis(self):
        hook = charger(self.hook, "hook_pre_commit_copie")
        poser_faux(self.bin)
        with mock.patch.dict(os.environ, self.env()), mock.patch.object(
            hook.tempfile, "mkdtemp", side_effect=PermissionError("tmp")
        ), mock.patch("sys.stderr") as erreur:
            code = hook.main()
        self.assertEqual(0, code)
        ecrit = "".join(c.args[0] for c in erreur.write.call_args_list)
        self.assertIn("l'étape secrets du hook a échoué", ecrit)
        self.assertIn("PAS bloqué", ecrit)

    def test_des_fuites_gardent_le_code_1(self):
        hook = charger(self.hook, "hook_pre_commit_copie")
        with mock.patch.object(hook, "secrets", return_value=1), mock.patch(
            "sys.stderr"
        ):
            self.assertEqual(1, hook.main())


class AuCommit(Fixture):
    """Le hook passe par `git commit`, comme en vrai."""

    def commit(self, issue, *options, **faux):
        poser_faux(self.bin)
        chemin = os.pathsep.join(
            [
                str(self.bin),
                os.path.dirname(sys.executable),
                os.path.dirname(shutil.which("git")),
            ]
        )
        return subprocess.run(
            [
                "git",
                "-C",
                str(self.depot),
                *IDENTITE,
                "-c",
                f"core.hooksPath={self.hook.parent}",
                "commit",
                "-q",
                *options,
                "-m",
                "essai",
            ],
            capture_output=True,
            text=True,
            env=self.env(path=chemin, FAUX_ISSUE=issue, **faux),
            timeout=60,
        )

    def tete(self):
        return subprocess.run(
            ["git", "-C", str(self.depot), "rev-parse", "-q", "HEAD"],
            capture_output=True,
            text=True,
        ).returncode

    def test_des_secrets_laissent_le_depot_sans_commit(self):
        r = self.commit("fuites")
        self.assertNotEqual(0, r.returncode)
        self.assertIn(EMPREINTE, r.stderr)
        self.assertNotEqual(0, self.tete())

    def test_un_index_propre_commit(self):
        r = self.commit("propre")
        self.assertEqual(0, r.returncode, r.stderr)
        self.assertEqual(0, self.tete())

    def test_commit_a_passe_l_index_temporaire_a_gitleaks(self):
        """`git commit -a` remplit un index temporaire, nommé par
        GIT_INDEX_FILE : Gitleaks le reçoit, et lit donc ce qui part."""
        self.assertEqual(0, self.commit("propre").returncode)
        (self.depot / "a.txt").write_text("modifie\n")
        index = self.tmp / "index.txt"
        r = self.commit("propre", "-a", FAUX_INDEX=str(index))
        self.assertEqual(0, r.returncode, r.stderr)
        self.assertTrue(index.read_text().strip())


class LesDeuxChoixDeCommande(unittest.TestCase):
    """Le hook du dépôt importe security_gitleaks quand il le peut ; sa
    copie locale doit rendre la même commande."""

    VERSIONS = (
        None,
        (8, 0),
        (8, 12, 0),
        (8, 13, 0),
        (8, 18, 1),
        (8, 18, 4),
        (8, 19, 0),
        (8, 19, 1),
        (8, 19, 3),
        (8, 20, 0),
        (8, 30, 1),
    )

    @classmethod
    def setUpClass(cls):
        cls.hook = charger(HOOK, "hook_pre_commit_depot")

    def test_le_hook_du_depot_importe_security_gitleaks(self):
        self.assertIsNotNone(self.hook._GITLEAKS)
        self.assertEqual(
            self.hook._GITLEAKS.CODE_FUITES, self.hook.CODE_FUITES
        )

    def test_les_deux_choix_concordent(self):
        for version in self.VERSIONS:
            self.assertEqual(
                self.hook.commande_indexe("/g", version, "/r.json"),
                self.hook.commande_locale("/g", version, "/r.json"),
                version,
            )

    def test_hors_serie_8_aucune_commande(self):
        self.assertIsNone(self.hook.commande_indexe("/g", (7, 6), "/r"))
        self.assertIsNone(self.hook.commande_locale("/g", (7, 6), "/r"))

    def test_un_module_casse_cede_a_la_copie_locale(self):
        casse = mock.Mock()
        casse.commande_scan.side_effect = AttributeError("renommé")
        self.assertEqual(
            self.hook.commande_locale("/g", (8, 24), "/r"),
            self.hook.commande_indexe("/g", (8, 24), "/r", module=casse),
        )

    def test_la_lecture_de_version(self):
        self.assertEqual((8, 24, 0), self.hook.lire_version("v8.24.0\n"))
        self.assertIsNone(self.hook.lire_version("dev"))


class LaLectureDuRapport(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.hook = charger(HOOK, "hook_pre_commit_depot")

    def test_seuls_regle_fichier_ligne_empreinte(self):
        (constat,) = self.hook.constats([UN_CONSTAT])
        self.assertEqual((REGLE, FICHIER, "7", EMPREINTE), constat)
        self.assertNotIn(SECRET, repr(constat))

    def test_les_caracteres_de_controle_sont_retires(self):
        (constat,) = self.hook.constats(
            [dict(UN_CONSTAT, File="a\x1b[2Jb\x9b2J\x85c.py")]
        )
        self.assertEqual("a[2Jb2Jc.py", constat[1])

    def test_un_rapport_qui_n_est_pas_une_liste_leve(self):
        for donnees in ({"RuleID": REGLE}, ["texte"], 3):
            with self.assertRaises(ValueError):
                self.hook.constats(donnees)
        self.assertEqual([], self.hook.constats(None))
        self.assertEqual([], self.hook.constats([]))


if __name__ == "__main__":
    unittest.main()
