#!/usr/bin/env python3
# © 2026 TechnoLibre (http://www.technolibre.ca)
# License AGPL-3.0 or later (http://www.gnu.org/licenses/agpl)
"""Les hooks de télémétrie : ce qu'ils écrivent, et ce qu'ils ne cassent pas.

Le hook tourne à CHAQUE appel d'outil, et Claude Code lit son code de sortie :
un code non nul sur un `PreToolUse` BLOQUE l'appel. Une télémétrie qui lève
empêcherait donc le travail qu'elle prétend mesurer. Le premier groupe de
tests ne vérifie rien d'autre que ça, sur toutes les entrées qui peuvent
arriver — vide, tronquée, du JSON qui n'est pas un objet.

Le second groupe défend ce qui N'EST PAS écrit. L'événement porte
`tool_input` — la ligne bash, le contenu d'une édition — et `tool_response`.
Le journal compte des appels ; il ne recopie pas ce qu'ils disent. C'est un
choix de conception, et il tient même là où la frontière a été levée pour
l'AFFICHAGE : ce qui n'est pas écrit n'a pas à être protégé plus tard.

Le troisième défend la FUSION des réglages. Un fichier de réglages porte
volontiers d'autres hooks, et les remplacer retirerait le travail de quelqu'un
d'autre en silence.

Les valeurs sont inventées, et le marqueur qui joue le rôle d'un secret est un
témoin : sa présence dans l'entrée est ce qui prouve qu'il ne ressort pas.
"""

import json
import os
import shlex
import shutil
import subprocess
import sys
import tempfile
import unittest
import unittest.mock

from script.todo.assistant.agents import journal, pose
from script.todo.assistant.agents.hooks import evenement

HOOK = os.path.join(
    os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
    "script",
    "todo",
    "assistant",
    "agents",
    "hooks",
    "evenement.py",
)

# Un témoin planté dans les champs que le journal ne doit PAS recopier.
TEMOIN = "marqueur-de-commande-qui-ne-doit-pas-sortir"


def _pre(**extra):
    charge = {
        "hook_event_name": "PreToolUse",
        "session_id": "aaaa-bbbb-cccc",
        "cwd": "/un/chemin",
        "tool_name": "Bash",
        "tool_use_id": "toolu_01",
        "tool_input": {"command": f"echo {TEMOIN}"},
    }
    charge.update(extra)
    return charge


class TestLeHookNeCassePasLAppel(unittest.TestCase):
    """Zéro, quoi qu'il arrive. Un code non nul bloquerait l'appel d'outil."""

    def _lancer(self, charge, maison):
        return subprocess.run(
            [sys.executable, HOOK],
            input=charge,
            text=True,
            capture_output=True,
            env=dict(os.environ, HOME=maison),
        )

    def setUp(self):
        self.maison = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.maison, ignore_errors=True)

    def test_a_normal_event_exits_zero(self):
        fini = self._lancer(json.dumps(_pre()), self.maison)
        self.assertEqual(fini.returncode, 0, fini.stderr)

    def test_empty_input_exits_zero(self):
        self.assertEqual(self._lancer("", self.maison).returncode, 0)

    def test_broken_json_exits_zero(self):
        self.assertEqual(
            self._lancer("{ ceci n'est pas du json", self.maison).returncode, 0
        )

    def test_json_that_is_not_an_object_exits_zero(self):
        self.assertEqual(self._lancer("[1, 2, 3]", self.maison).returncode, 0)

    def test_an_unwritable_home_exits_zero(self):
        """Disque plein, répertoire interdit : le travail continue quand même."""
        fini = self._lancer(json.dumps(_pre()), "/proc/introuvable")
        self.assertEqual(fini.returncode, 0)

    def test_the_hook_prints_nothing_on_stdout(self):
        """Ce qu'un hook imprime peut être interprété : il se tait."""
        fini = self._lancer(json.dumps(_pre()), self.maison)
        self.assertEqual(fini.stdout, "")


class TestCeQuiNEstPasEcrit(unittest.TestCase):
    def _ligne(self, charge, racine):
        self.assertTrue(evenement.ecrire(json.dumps(charge), racine=racine))
        chemin = journal.chemin_du_jour(racine=racine)
        with open(chemin, encoding="utf-8") as fh:
            return fh.read()

    def setUp(self):
        self.racine = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.racine, ignore_errors=True)

    def test_the_command_never_reaches_the_log(self):
        """`tool_input` porte la ligne bash. Elle n'est pas écrite."""
        texte = self._ligne(_pre(), self.racine)
        self.assertNotIn(TEMOIN, texte)

    def test_the_tool_response_never_reaches_the_log_either(self):
        texte = self._ligne(
            _pre(hook_event_name="PostToolUse", tool_response=TEMOIN),
            self.racine,
        )
        self.assertNotIn(TEMOIN, texte)

    def test_what_is_written_is_the_structure(self):
        texte = self._ligne(_pre(), self.racine)
        ligne = json.loads(texte.strip())
        self.assertEqual(ligne["hook_event_name"], "PreToolUse")
        self.assertEqual(ligne["tool_name"], "Bash")
        self.assertEqual(ligne["tool_use_id"], "toolu_01")
        self.assertIn("ts", ligne)

    def test_an_event_without_a_name_is_not_written(self):
        """Sans nom d'événement, la ligne ne s'apparie à rien."""
        self.assertFalse(
            evenement.ecrire(json.dumps({"tool_name": "Bash"}), racine=self.racine)
        )

    def test_the_fields_match_the_journal(self):
        """Le hook recopie ces constantes faute de pouvoir importer.

        Importer le paquet coûterait une seconde par appel d'outil ; le prix
        de la duplication est ce test."""
        self.assertEqual(evenement.CHAMPS, journal.CHAMPS)
        self.assertEqual(evenement.RACINE, journal.RACINE)


class TestLaFusionDesReglages(unittest.TestCase):
    ETRANGER = {
        "matcher": "*",
        "hooks": [{"type": "command", "command": "un-formateur-a-nous"}],
    }

    def test_a_foreign_hook_survives(self):
        avant = {"hooks": {"PreToolUse": [self.ETRANGER]}}
        apres = pose.fusionner(avant, pose.bloc())
        commandes = [
            h["command"] for e in apres["hooks"]["PreToolUse"] for h in e["hooks"]
        ]
        self.assertIn("un-formateur-a-nous", commandes)
        self.assertEqual(len(apres["hooks"]["PreToolUse"]), 2)

    def test_everything_else_in_the_file_survives(self):
        avant = {"env": {"UNE": "1"}, "theme": "dark"}
        apres = pose.fusionner(avant, pose.bloc())
        self.assertEqual(apres["env"], {"UNE": "1"})
        self.assertEqual(apres["theme"], "dark")

    def test_installing_twice_does_not_duplicate_us(self):
        """Le chemin de l'interpréteur change quand le venv est refait."""
        une = pose.fusionner({}, pose.bloc())
        deux = pose.fusionner(une, pose.bloc())
        self.assertEqual(len(deux["hooks"]["PreToolUse"]), 1)

    def test_removing_takes_only_ours(self):
        avant = {"hooks": {"PreToolUse": [self.ETRANGER]}}
        apres = pose.retirer_de(pose.fusionner(avant, pose.bloc()))
        self.assertEqual(apres["hooks"]["PreToolUse"], [self.ETRANGER])

    def test_removing_leaves_no_empty_shell(self):
        """Une clé `hooks` vide ferait croire à une pose partielle."""
        apres = pose.retirer_de(pose.fusionner({}, pose.bloc()))
        self.assertNotIn("hooks", apres)

    def test_every_journal_event_is_installed(self):
        installes = set(pose.bloc())
        self.assertEqual(installes, set(journal.EVENEMENTS))

    def test_the_tool_events_carry_a_matcher(self):
        """Sans matcher, l'entrée ne s'applique à aucun outil."""
        for evt in ("PreToolUse", "PostToolUse"):
            self.assertEqual(pose.bloc()[evt][0]["matcher"], "*")

    def test_the_interpreter_is_named_in_full(self):
        """« python3 » du PATH ferait dépendre la télémétrie du shell."""
        interprete = shlex.split(pose.commande())[5]
        self.assertTrue(interprete.startswith("/"), interprete)


class TestCeQuiEntreDansUnFichierSuivi(unittest.TestCase):
    """Le `.claude/settings.json` du dépôt est SUIVI par git.

    Deux règles s'y appliquent que le fichier du compte ignore : rien
    d'identifiant n'entre dans un fichier que le dépôt emporte, et ce qui y
    est écrit doit valoir pour TOUT clone. Un chemin absolu manque les deux à
    la fois — il porte le nom du compte qui a posé les hooks, et il désigne un
    répertoire qu'aucun autre clone n'a.
    """

    def _ligne(self, endroit):
        (entree,) = pose.bloc(endroit)["SessionEnd"]
        return entree["hooks"][0]["command"]

    def test_the_repository_command_carries_no_absolute_path(self):
        ligne = self._ligne(pose.DEPOT)
        for mot in ligne.split():
            self.assertFalse(mot.startswith("/"), ligne)

    def test_the_repository_command_carries_no_home(self):
        """Un chemin de compte est exactement ce que les conventions
        refusent."""
        self.assertNotIn(os.path.expanduser("~"), self._ligne(pose.DEPOT))

    def test_the_global_command_stays_absolute(self):
        """Le fichier du compte ne suit pas le dépôt et ne vaut que pour cette
        machine : l'interpréteur et le script y restent nommés en entier."""
        mots = shlex.split(self._ligne(pose.GLOBAL))
        for chemin in (sys.executable, pose._script()):
            self.assertTrue(chemin.startswith("/"), chemin)
            self.assertIn(chemin, mots)

    def test_both_places_stay_recognisable(self):
        """La signature reconnaît NOS entrées : sans elle, le retrait ne
        saurait plus lesquelles enlever, aux deux endroits."""
        for endroit in (pose.GLOBAL, pose.DEPOT):
            pose_faite = pose.fusionner({}, pose.bloc(endroit))
            self.assertEqual(set(pose.actifs(pose_faite)), set(journal.EVENEMENTS))

    def test_the_repository_command_starts_from_the_project_dir(self):
        """Le répertoire courant d'un hook est celui de la session : seul
        $CLAUDE_PROJECT_DIR désigne la racine depuis n'importe où."""
        self.assertIn(
            '"$CLAUDE_PROJECT_DIR/' + pose.RELATIF + '"', self._ligne(pose.DEPOT)
        )

    def test_the_repository_hook_really_runs(self):
        """Le chemin relatif désigne bien le hook, depuis la racine."""
        racine = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
        self.assertTrue(os.path.isfile(os.path.join(racine, pose.RELATIF)))


class TestLaCommandeLaissePasserSansSonScript(unittest.TestCase):
    """Un hook qui sort en 2 bloque l'appel d'outil et la requête.

    La commande est LANCÉE ici, par le shell, comme Claude Code la lance :
    lire sa forme ne prouve pas ce que le shell en fait. Un script absent,
    un interpréteur absent ou une espace dans un chemin doivent tous rendre
    zéro, et le script présent doit toujours tourner.
    """

    FAUX_HOOK = (
        "import pathlib, sys\n"
        "pathlib.Path(sys.argv[0]).with_suffix('.vu').write_text(sys.stdin.read())\n"
    )

    def setUp(self):
        self.dossier = tempfile.mkdtemp(prefix="pose ")
        self.addCleanup(shutil.rmtree, self.dossier, True)

    def _lancer(self, ligne, env=None):
        fini = subprocess.run(
            ["/bin/sh", "-c", ligne],
            input='{"hook_event_name": "PreToolUse"}',
            text=True,
            capture_output=True,
            timeout=30,
            env={**os.environ, **(env or {})},
        )
        return fini.returncode

    def _faux_hook(self, chemin):
        os.makedirs(os.path.dirname(chemin), exist_ok=True)
        with open(chemin, "w", encoding="utf-8") as fh:
            fh.write(self.FAUX_HOOK)
        return chemin[: -len(".py")] + ".vu"

    def test_a_missing_global_script_exits_zero(self):
        absent = os.path.join(self.dossier, "a b", "evenement.py")
        ligne = pose.commande(pose.GLOBAL, python=sys.executable, script=absent)
        self.assertEqual(self._lancer(ligne), 0, ligne)

    def test_a_missing_interpreter_exits_zero(self):
        script = os.path.join(self.dossier, "a b", "evenement.py")
        self._faux_hook(script)
        ligne = pose.commande(
            pose.GLOBAL, python=os.path.join(self.dossier, "rien"), script=script
        )
        self.assertEqual(self._lancer(ligne), 0, ligne)

    def test_a_present_global_script_with_a_space_still_runs(self):
        script = os.path.join(self.dossier, "a b", "evenement.py")
        vu = self._faux_hook(script)
        ligne = pose.commande(pose.GLOBAL, python=sys.executable, script=script)
        self.assertEqual(self._lancer(ligne), 0, ligne)
        with open(vu, encoding="utf-8") as fh:
            self.assertIn("PreToolUse", fh.read())

    def test_a_missing_repository_script_exits_zero(self):
        """La forme du dépôt passe par $CLAUDE_PROJECT_DIR, espace comprise."""
        projet = os.path.join(self.dossier, "un projet")
        os.makedirs(projet)
        ligne = pose.commande(pose.DEPOT, python=sys.executable)
        self.assertEqual(self._lancer(ligne, {"CLAUDE_PROJECT_DIR": projet}), 0)

    def test_a_present_repository_script_still_runs(self):
        projet = os.path.join(self.dossier, "un projet")
        vu = self._faux_hook(os.path.join(projet, pose.RELATIF))
        ligne = pose.commande(pose.DEPOT, python=sys.executable)
        self.assertEqual(self._lancer(ligne, {"CLAUDE_PROJECT_DIR": projet}), 0)
        self.assertTrue(os.path.isfile(vu), ligne)

    def test_every_installed_command_has_the_safe_form(self):
        for endroit in (pose.GLOBAL, pose.DEPOT):
            for entrees in pose.bloc(endroit).values():
                for entree in entrees:
                    for hook in entree["hooks"]:
                        self.assertTrue(pose.forme_sure(hook["command"]))


class TestUneFormeAnterieureSeReecrit(unittest.TestCase):
    """Une pose antérieure a laissé `PY SCRIPT`, sans garde ni citation.

    Elle reste reconnue comme nôtre, l'écran la signale, et reposer au même
    endroit la remplace par la forme sûre sans la doubler.
    """

    ANCIENNE = "/opt/venv/bin/python /opt/depot/" + pose.RELATIF

    def _ancienne_pose(self):
        entree = {"hooks": [{"type": "command", "command": self.ANCIENNE}]}
        return {
            "hooks": {
                "PreToolUse": [{"matcher": "*", **entree}],
                "SessionEnd": [entree],
            }
        }

    def test_the_old_form_is_not_safe(self):
        self.assertFalse(pose.forme_sure(self.ANCIENNE))
        self.assertEqual(
            set(pose.a_reecrire(self._ancienne_pose())), {"PreToolUse", "SessionEnd"}
        )

    def test_installing_again_rewrites_it(self):
        apres = pose.fusionner(self._ancienne_pose(), pose.bloc(pose.GLOBAL))
        self.assertEqual(pose.a_reecrire(apres), ())
        self.assertEqual(len(apres["hooks"]["PreToolUse"]), 1)
        self.assertEqual(len(apres["hooks"]["SessionEnd"]), 1)

    def test_the_screen_learns_where_to_rewrite(self):
        reglages = {
            "/g/settings.json": self._ancienne_pose(),
            "/un/depot/.claude/settings.json": pose.fusionner(
                {}, pose.bloc(pose.DEPOT)
            ),
        }
        with unittest.mock.patch.object(
            pose,
            "chemin_de",
            lambda e, racine_depot=None: (
                "/g/settings.json"
                if e == pose.GLOBAL
                else "/un/depot/.claude/settings.json"
            ),
        ):
            rapport = pose.anciennes_formes(charger=reglages.get)
        self.assertEqual(set(rapport), {pose.GLOBAL})


class TestUnFichierQuOnNaPasSuRelire(unittest.TestCase):
    """Écrire par-dessus des réglages illisibles les remplacerait tous.

    Une virgule en trop dans un `settings.json` suffit à le rendre illisible,
    et le fichier porte volontiers des permissions, des variables et les hooks
    de quelqu'un d'autre. « Absent » et « illisible » se ressemblent à la
    lecture et disent le contraire : le premier se complète, le second se
    refuse.
    """

    @staticmethod
    def _illisible(chemin):
        return None

    def test_installing_over_unreadable_settings_writes_nothing(self):
        ecrits = {}
        with self.assertRaises(OSError):
            pose.poser(
                pose.GLOBAL,
                charger=self._illisible,
                ecrire=lambda c, d: ecrits.__setitem__(c, d),
            )
        self.assertEqual(ecrits, {})

    def test_removing_from_unreadable_settings_writes_nothing(self):
        ecrits = {}
        with self.assertRaises(OSError):
            pose.retirer(
                pose.GLOBAL,
                charger=self._illisible,
                ecrire=lambda c, d: ecrits.__setitem__(c, d),
            )
        self.assertEqual(ecrits, {})

    def test_the_screen_is_told_rather_than_shown_zero(self):
        """None et « aucun hook posé » ne se confondent pas à l'écran."""
        etat = pose.etat(racine_depot="/un/depot", charger=self._illisible)
        for _, (_, actifs) in etat.items():
            self.assertIsNone(actifs)

    def test_a_malformed_hooks_block_is_refused_not_rewritten(self):
        """Un objet seul à la place d'une liste : la fusion en garderait les
        CLÉS comme entrées, et réécrirait le fichier ainsi abîmé."""
        for reglages in (
            {"hooks": {"PreToolUse": {"matcher": "*"}}},
            {"hooks": "x"},
        ):
            for geste in (pose.poser, pose.retirer):
                ecrits = {}
                with self.assertRaises(OSError):
                    geste(
                        pose.GLOBAL,
                        charger=lambda c, r=reglages: r,
                        ecrire=lambda c, d: ecrits.__setitem__(c, d),
                    )
                self.assertEqual(ecrits, {}, reglages)

    def test_the_refusal_speaks_the_language_of_the_menu(self):
        """L'écran de pose imprime le refus tel quel : il suit la langue
        choisie, pour les deux refus."""
        from script.todo import todo_i18n

        self.addCleanup(setattr, todo_i18n, "_current_lang", todo_i18n._current_lang)
        cas = (
            (lambda c: None, "Unreadable settings", "Réglages illisibles"),
            (lambda c: {"hooks": "x"}, "unexpected shape", "forme inattendue"),
        )
        for charger, anglais, francais in cas:
            for langue, attendu, absent in (
                ("en", anglais, francais),
                ("fr", francais, anglais),
            ):
                todo_i18n._current_lang = langue
                with self.assertRaises(OSError) as refus:
                    pose.poser(pose.GLOBAL, charger=charger, ecrire=lambda c, d: None)
                self.assertIn(attendu, str(refus.exception))
                self.assertNotIn(absent, str(refus.exception))

    def test_a_malformed_hooks_block_reads_as_unknown(self):
        etat = pose.etat(
            racine_depot="/un/depot", charger=lambda c: {"hooks": {"Stop": {}}}
        )
        for _, (_, actifs) in etat.items():
            self.assertIsNone(actifs)
        self.assertEqual(pose.anciennes_formes(charger=lambda c: {"hooks": "x"}), {})

    def test_a_missing_file_is_still_installable(self):
        """Refuser l'illisible ne doit pas refuser l'absent : la première pose
        se fait sur un fichier qui n'existe pas."""
        ecrits = {}
        chemin = pose.poser(
            pose.GLOBAL,
            charger=lambda c: {},
            ecrire=lambda c, d: ecrits.__setitem__(c, d),
        )
        self.assertIn("hooks", ecrits[chemin])

    def test_a_real_broken_file_reads_as_unreadable(self):
        """Le vrai lecteur, sur un vrai fichier : c'est lui qui tranche."""
        with tempfile.TemporaryDirectory() as dossier:
            casse = os.path.join(dossier, "settings.json")
            with open(casse, "w", encoding="utf-8") as fh:
                fh.write('{"hooks": {},}\n')
            self.assertIsNone(pose._charger(casse))
            absent = os.path.join(dossier, "rien.json")
            self.assertEqual(pose._charger(absent), {})

    def test_a_symlink_keeps_being_a_symlink(self):
        """Un `settings.json` est volontiers un lien vers un dépôt de
        configuration : `os.replace` sur le lien l'en détacherait en
        silence."""
        with tempfile.TemporaryDirectory() as dossier:
            vrai = os.path.join(dossier, "vrai.json")
            with open(vrai, "w", encoding="utf-8") as fh:
                fh.write("{}\n")
            lien = os.path.join(dossier, "settings.json")
            os.symlink(vrai, lien)
            pose._ecrire(lien, {"hooks": {}})
            self.assertTrue(os.path.islink(lien))

    def test_the_active_events_are_reported(self):
        pose_faite = pose.fusionner({}, pose.bloc())
        self.assertEqual(set(pose.actifs(pose_faite)), set(journal.EVENEMENTS))
        self.assertEqual(pose.actifs({}), ())


class TestLesDeuxEndroits(unittest.TestCase):
    def test_both_places_are_always_reported(self):
        """Taire celui qui manque empêcherait de dire « posé ici, pas là »."""
        etat = pose.etat(racine_depot="/un/depot", charger=lambda c: {})
        self.assertEqual(set(etat), {pose.GLOBAL, pose.DEPOT})
        for _, (chemin, actifs) in etat.items():
            self.assertTrue(chemin)
            self.assertEqual(actifs, ())

    def test_the_repository_path_follows_the_repository(self):
        chemin, _ = pose.etat(racine_depot="/un/depot", charger=lambda c: {})[
            pose.DEPOT
        ]
        self.assertEqual(chemin, "/un/depot/.claude/settings.json")

    def test_the_global_path_is_expanded(self):
        chemin, _ = pose.etat(charger=lambda c: {})[pose.GLOBAL]
        self.assertNotIn("~", chemin)

    def test_installing_writes_where_it_says(self):
        ecrits = {}
        chemin = pose.poser(
            pose.DEPOT,
            racine_depot="/un/depot",
            charger=lambda c: {},
            ecrire=lambda c, d: ecrits.__setitem__(c, d),
        )
        self.assertEqual(chemin, "/un/depot/.claude/settings.json")
        self.assertIn(chemin, ecrits)
        self.assertIn("hooks", ecrits[chemin])


class TestLeMenage(unittest.TestCase):
    def test_an_old_log_goes_and_a_recent_one_stays(self):
        """La date est dans le NOM : pas besoin de lire, ni de croire l'mtime,
        qu'une copie ou une restauration remet à l'heure de la copie."""
        retires = []
        journaux = [
            "/j/2020-01-01.jsonl",
            "/j/2099-01-01.jsonl",
        ]
        journal.nettoyer(
            racine="/j",
            jours=14,
            lister=lambda motif: journaux,
            retirer=retires.append,
        )
        self.assertEqual(retires, ["/j/2020-01-01.jsonl"])

    def test_a_refused_removal_does_not_raise(self):
        def refuser(chemin):
            raise OSError("interdit")

        journal.nettoyer(
            racine="/j",
            lister=lambda motif: ["/j/2020-01-01.jsonl"],
            retirer=refuser,
        )


if __name__ == "__main__":
    unittest.main()
