#!/usr/bin/env python3
# © 2026 TechnoLibre (http://www.technolibre.ca)
# License AGPL-3.0 or later (http://www.gnu.org/licenses/agpl)
"""La copie figée de la surveillance : un programme autonome généré depuis
le dépôt. Il se lit, se lance pour de vrai sous `python -I` dans un dossier
temporaire, avec de faux coredumpctl, journalctl, notify-send et terminal
écrits en shell sur PATH, et ne doit rien écrire de son état en passe à
blanc."""

import ast
import builtins
import contextlib
import io
import json
import os
import subprocess
import symtable
import sys
import tempfile
import time
import unittest
from unittest import mock

sys.argv = ["todo.py"]
from script.todo import system_crash, todo_i18n  # noqa: E402
from script.todo import system_watch as sw  # noqa: E402
from script.todo import system_watch_copie as swc  # noqa: E402

VERSION = "9.9.9"
DATE = "2030-01-02"
TERMINAL = ["/opt/exemple/bin/kgx", "--"]


def faux_which(present):
    """Un shutil.which qui ne trouve que les noms de `present`, sous
    /opt/exemple/bin."""

    def which(nom):
        return "/opt/exemple/bin/" + nom if nom in present else None

    return which


def generer(langue="fr", which=None, checkout="/srv/exemple"):
    return swc.generer(
        VERSION,
        langue,
        which=which or faux_which(("kgx",)),
        checkout=checkout,
        date=DATE,
    )


def assignation(texte, nom):
    """La valeur littérale de l'assignation de premier niveau `nom`."""
    for noeud in ast.parse(texte).body:
        if (
            isinstance(noeud, ast.Assign)
            and len(noeud.targets) == 1
            and isinstance(noeud.targets[0], ast.Name)
            and noeud.targets[0].id == nom
        ):
            return ast.literal_eval(noeud.value)
    raise KeyError(nom)


def definis(arbre):
    """Les noms définis au premier niveau du module : def, class,
    assignation, import."""
    noms = []
    for noeud in arbre.body:
        if isinstance(noeud, (ast.FunctionDef, ast.ClassDef)):
            noms.append(noeud.name)
        elif isinstance(noeud, ast.Assign):
            for cible in noeud.targets:
                if isinstance(cible, ast.Name):
                    noms.append(cible.id)
        elif isinstance(noeud, (ast.Import, ast.ImportFrom)):
            for alias in noeud.names:
                noms.append(alias.asname or alias.name.split(".")[0])
    return noms


class TestGenerer(unittest.TestCase):
    def setUp(self):
        self.texte = generer()
        self.arbre = ast.parse(self.texte)

    def test_syntaxe_python_38(self):
        ast.parse(self.texte, feature_version=(3, 8))

    def test_moins_de_128_kio(self):
        self.assertLess(len(self.texte.encode("utf-8")), 128 * 1024)

    def test_ni_depot_ni_click(self):
        self.assertNotIn("script.todo", self.texte)
        self.assertNotIn("click", self.texte)

    def test_imports_de_la_stdlib_seulement(self):
        """Tout import est de la bibliothèque standard, au premier niveau,
        et aucun nom ne désigne psutil : le mot ne reste que dans la
        docstring et le paramètre inutilisé de compter_stdlib."""
        for noeud in ast.walk(self.arbre):
            if isinstance(noeud, ast.Import):
                self.assertIn(noeud, self.arbre.body)
                for alias in noeud.names:
                    racine = alias.name.split(".")[0]
                    self.assertIn(racine, sys.stdlib_module_names)
            elif isinstance(noeud, ast.ImportFrom):
                self.assertIn(noeud, self.arbre.body)
                racine = noeud.module.split(".")[0]
                self.assertIn(racine, sys.stdlib_module_names)
            elif isinstance(noeud, ast.Name):
                self.assertNotIn(noeud.id, ("psutil", "click"))
            elif isinstance(noeud, ast.Attribute):
                self.assertNotIn(noeud.attr, ("psutil", "click"))

    def test_tout_nom_se_resout(self):
        """Chaque nom global lu par une fonction de la copie y est défini,
        ou est un nom intégré : COPIE ne manque d'aucune dépendance."""
        connus = set(definis(self.arbre)) | set(dir(builtins))
        connus |= {"__file__", "__name__"}
        manquants = set()

        def parcourir(table):
            for enfant in table.get_children():
                if enfant.get_type() == "function":
                    manquants.update(n for n in enfant.get_globals() if n not in connus)
                parcourir(enfant)

        parcourir(symtable.symtable(self.texte, "copie", "exec"))
        self.assertEqual(manquants, set())

    def test_aucun_nom_defini_deux_fois(self):
        noms = definis(self.arbre)
        doublons = {n for n in noms if noms.count(n) > 1}
        self.assertEqual(doublons, set())

    def test_copie_contient_les_fonctions_reprises(self):
        for module, nom in sw.REPRIS:
            self.assertIn((module, nom), swc.COPIE)
        noms = set(definis(self.arbre))
        for _, nom in swc.COPIE:
            self.assertIn(nom, noms)
        self.assertIn(("system_crash", "lister"), swc.COPIE)
        self.assertIn(("system_watch_copie", "main"), swc.COPIE)

    def test_cles_i18n_de_la_surveillance(self):
        """Chaque texte que la surveillance affiche (titres, corps, lignes
        stdout, bouton) est une clé de CLES_I18N, traduite en fr et en."""
        utilises = set(sw.LIGNES.values())
        for nom in dir(sw):
            if nom.startswith(("TITRE", "C_")):
                utilises.add(getattr(sw, nom))
        self.assertEqual(utilises - set(swc.CLES_I18N), set())
        for cle in swc.CLES_I18N:
            self.assertIn(cle, todo_i18n.TRANSLATIONS)
            self.assertTrue(todo_i18n.TRANSLATIONS[cle].get("fr"))
            self.assertTrue(todo_i18n.TRANSLATIONS[cle].get("en"))

    def test_textes_figes_dans_les_deux_langues(self):
        textes = assignation(self.texte, "TEXTES")
        self.assertEqual(set(textes), set(swc.CLES_I18N))
        for cle, entree in textes.items():
            self.assertEqual(entree["fr"], todo_i18n.TRANSLATIONS[cle]["fr"])
            self.assertEqual(entree["en"], todo_i18n.TRANSLATIONS[cle]["en"])

    def test_entete(self):
        lignes = self.texte.splitlines()
        self.assertEqual(lignes[0], "# ERPLibre system watch — généré, ne pas éditer")
        self.assertEqual(
            swc.lire_entete(self.texte),
            {
                "version": VERSION,
                "date": DATE,
                "sha": swc.sha_source(),
                "langue": "fr",
            },
        )
        self.assertIn("# source-sha256: " + swc.sha_source(), lignes)
        self.assertEqual(len(swc.sha_source()), 64)

    def test_lire_entete_refuse_un_autre_texte(self):
        self.assertIsNone(swc.lire_entete("print(1)\n"))
        self.assertIsNone(swc.lire_entete(""))
        self.assertIsNone(swc.lire_entete(None))
        sans_sha = self.texte.replace("# source-sha256: ", "# autre: ")
        self.assertIsNone(swc.lire_entete(sans_sha))

    def test_terminal_et_checkout_choisis_a_la_generation(self):
        generation = assignation(self.texte, "GENERATION")
        self.assertEqual(
            generation,
            {"langue": "fr", "terminal": TERMINAL, "checkout": "/srv/exemple"},
        )
        texte = generer(which=faux_which(("xterm", "ptyxis", "konsole")))
        self.assertEqual(
            assignation(texte, "GENERATION")["terminal"],
            ["/opt/exemple/bin/ptyxis", "--"],
        )
        texte = generer(which=faux_which(("xdg-terminal-exec", "kgx")))
        self.assertEqual(
            assignation(texte, "GENERATION")["terminal"],
            ["/opt/exemple/bin/xdg-terminal-exec"],
        )
        texte = generer(which=faux_which(()))
        self.assertIsNone(assignation(texte, "GENERATION")["terminal"])

    def test_choisir_terminal_dans_l_ordre(self):
        ordre = [
            ("xdg-terminal-exec", []),
            ("kgx", ["--"]),
            ("ptyxis", ["--"]),
            ("gnome-terminal", ["--"]),
            ("konsole", ["-e"]),
            ("xterm", ["-e"]),
        ]
        for i, (nom, suite) in enumerate(ordre):
            presents = [n for n, _ in ordre[i:]]
            self.assertEqual(
                swc.choisir_terminal(faux_which(presents)),
                ["/opt/exemple/bin/" + nom] + suite,
            )

    def test_sha_independant_de_la_generation(self):
        """Ni la langue, ni le terminal, ni le checkout, ni la date ne
        changent le sha : il ne porte que le code et les textes."""
        autre = swc.generer(
            "1.0", "en", which=faux_which(()), checkout="/x", date="2031-01-01"
        )
        self.assertEqual(swc.lire_entete(autre)["sha"], swc.sha_source())
        self.assertEqual(generer(), self.texte)


class TestPerimee(unittest.TestCase):
    """Le checkout et le terminal gravés dans GENERATION existent : un
    dossier temporaire porte todo.sh et un terminal exécutable."""

    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.checkout = os.path.join(self._tmp.name, "erplibre")
        os.mkdir(self.checkout)
        open(os.path.join(self.checkout, "todo.sh"), "w").close()
        self.bin = os.path.join(self._tmp.name, "bin")
        os.mkdir(self.bin)
        self.kgx = os.path.join(self.bin, "kgx")
        with open(self.kgx, "w") as fh:
            fh.write("#!/bin/sh\n")
        os.chmod(self.kgx, 0o755)

    def which(self, nom):
        chemin = os.path.join(self.bin, nom)
        return chemin if os.path.exists(chemin) else None

    def generer(self, langue="fr", which=None):
        return swc.generer(
            VERSION,
            langue,
            which=which or self.which,
            checkout=self.checkout,
            date=DATE,
        )

    def test_a_jour(self):
        with mock.patch.object(todo_i18n, "get_lang", return_value="fr"):
            self.assertFalse(swc.perimee(self.generer("fr")))

    def test_fonction_de_copie_changee(self):
        texte = self.generer("fr")

        def _duree(secondes):
            return "%d s" % secondes

        with (
            mock.patch.object(todo_i18n, "get_lang", return_value="fr"),
            mock.patch.object(sw, "_duree", _duree),
        ):
            self.assertTrue(swc.perimee(texte))
        with mock.patch.object(todo_i18n, "get_lang", return_value="fr"):
            self.assertFalse(swc.perimee(texte))

    def test_fonction_d_un_autre_module_changee(self):
        texte = self.generer("fr")

        def _aucun(stderr):
            return True

        with (
            mock.patch.object(todo_i18n, "get_lang", return_value="fr"),
            mock.patch.object(system_crash, "_aucun", _aucun),
        ):
            self.assertTrue(swc.perimee(texte))

    def test_langue_changee(self):
        with mock.patch.object(todo_i18n, "get_lang", return_value="en"):
            self.assertTrue(swc.perimee(self.generer("fr")))
            self.assertFalse(swc.perimee(self.generer("en")))

    def test_texte_sans_entete(self):
        with mock.patch.object(todo_i18n, "get_lang", return_value="fr"):
            self.assertTrue(swc.perimee("print(1)\n"))
            self.assertTrue(swc.perimee(""))

    def test_checkout_disparu(self):
        """Un checkout déplacé ou effacé (plus de todo.sh) : le bouton
        ouvrirait un terminal sur un dossier absent."""
        texte = self.generer("fr")
        os.unlink(os.path.join(self.checkout, "todo.sh"))
        with mock.patch.object(todo_i18n, "get_lang", return_value="fr"):
            self.assertTrue(swc.perimee(texte))

    def test_terminal_disparu_ou_non_executable(self):
        texte = self.generer("fr")
        with mock.patch.object(todo_i18n, "get_lang", return_value="fr"):
            os.chmod(self.kgx, 0o644)
            self.assertTrue(swc.perimee(texte))
            os.unlink(self.kgx)
            self.assertTrue(swc.perimee(texte))

    def test_sans_terminal_ni_generation(self):
        """Sans terminal à la génération, pas de bouton : rien à
        périmer. Sans GENERATION lisible, la copie est cassée."""
        texte = self.generer("fr", which=lambda nom: None)
        with mock.patch.object(todo_i18n, "get_lang", return_value="fr"):
            self.assertFalse(swc.perimee(texte))
            sans = "\n".join(
                ligne
                for ligne in texte.splitlines()
                if not ligne.startswith("GENERATION = ")
            )
            self.assertTrue(swc.perimee(sans))


class Dossier(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.tmp = self._tmp.name
        self.addCleanup(self._tmp.cleanup)

    def env(self):
        return {
            "HOME": os.path.join(self.tmp, "home"),
            "XDG_STATE_HOME": os.path.join(self.tmp, "state"),
            "XDG_CONFIG_HOME": os.path.join(self.tmp, "config"),
        }


class TestChemins(Dossier):
    def test_xdg(self):
        env = self.env()
        self.assertEqual(
            swc.chemins_surveillance(env),
            {
                "etat": os.path.join(
                    self.tmp, "state", "erplibre", "system_watch.json"
                ),
                "reglages": os.path.join(
                    self.tmp, "config", "erplibre", "system_watch.conf"
                ),
            },
        )

    def test_defauts_sous_home(self):
        home = os.path.join(self.tmp, "home")
        attendu = {
            "etat": os.path.join(
                home, ".local", "state", "erplibre", "system_watch.json"
            ),
            "reglages": os.path.join(home, ".config", "erplibre", "system_watch.conf"),
        }
        self.assertEqual(swc.chemins_surveillance({"HOME": home}), attendu)
        # Un chemin XDG relatif est ignoré, comme le veut la spécification.
        env = {
            "HOME": home,
            "XDG_STATE_HOME": "relatif",
            "XDG_CONFIG_HOME": "",
        }
        self.assertEqual(swc.chemins_surveillance(env), attendu)


class FauxLancer:
    def __init__(self):
        self.appels = []

    def __call__(self, argv, **kw):
        self.appels.append(list(argv))
        return subprocess.CompletedProcess(argv, 1, "", "")


class TestMain(Dossier):
    """main() appelé dans le processus du test, sur un faux /proc."""

    def setUp(self):
        super().setUp()
        self.proc = os.path.join(self.tmp, "proc")
        os.makedirs(os.path.join(self.proc, "sys", "kernel", "random"))
        with open(
            os.path.join(self.proc, "sys", "kernel", "random", "boot_id"), "w"
        ) as fh:
            fh.write("b0071d-exemple\n")
        self.generation = {
            "langue": "en",
            "terminal": ["/opt/exemple/bin/xterm", "-e"],
            "checkout": "/srv/exemple",
        }

    def main(self, argv, generation=None, **kw):
        sortie = io.StringIO()
        with contextlib.redirect_stdout(sortie):
            code = swc.main(
                argv,
                "/srv/exemple/copie.py",
                generation or self.generation,
                {},
                environ=self.env(),
                lancer=FauxLancer(),
                proc=self.proc,
                **kw,
            )
        return code, sortie.getvalue()

    def test_un_passage_ecrit_l_etat(self):
        code, sortie = self.main(["--once"])
        self.assertEqual(code, 0)
        self.assertIn("baseline recorded", sortie)
        chemin = swc.chemins_surveillance(self.env())["etat"]
        with open(chemin, encoding="utf-8") as fh:
            etat = json.load(fh)
        self.assertEqual(etat["boot_id"], "b0071d-exemple")
        self.assertTrue(etat["base_faite"])

    def test_passe_a_blanc_n_ecrit_rien(self):
        code, sortie = self.main(["--once", "--dry-run", "--verbose"])
        self.assertEqual(code, 0)
        self.assertIn("a baseline would be recorded", sortie)
        self.assertIn("0 processes checked", sortie)
        self.assertEqual(sorted(os.listdir(self.tmp)), ["proc"])

    def test_arguments_de_executer(self):
        with mock.patch.object(swc, "executer", return_value=0) as executer:
            self.main(["--once", "--verbose"], maintenant=1800000000.0)
        args, kw = executer.call_args
        chemins, reglages, _, notifier, maintenant, boot_id = args
        self.assertEqual(
            chemins["action"],
            {
                "python": sys.executable,
                "copie": "/srv/exemple/copie.py",
                "terminal": ["/opt/exemple/bin/xterm", "-e"],
                "checkout": "/srv/exemple",
            },
        )
        self.assertEqual(chemins["etat"], swc.chemins_surveillance(self.env())["etat"])
        # La langue de la copie l'emporte sur celle des réglages.
        self.assertEqual(reglages["langue"], "en")
        self.assertEqual(maintenant, 1800000000.0)
        self.assertEqual(boot_id, "b0071d-exemple")
        self.assertTrue(callable(notifier))
        self.assertTrue(kw["verbeux"])
        self.assertFalse(kw["dry_run"])
        self.assertEqual(kw["proc"], self.proc)

    def test_reglages_illisibles_signales_a_executer(self):
        conf = swc.chemins_surveillance(self.env())["reglages"]
        os.makedirs(os.path.dirname(conf))
        with open(conf, "w", encoding="utf-8") as fh:
            fh.write('{"fd": false, "oom": false,')
        with mock.patch.object(swc, "executer", return_value=0) as executer:
            self.main(["--once"])
        args, kw = executer.call_args
        self.assertFalse(kw["reglages_lisibles"])
        self.assertEqual(args[1]["langue"], "en")
        with open(conf, "w", encoding="utf-8") as fh:
            fh.write('{"fd": false}')
        with mock.patch.object(swc, "executer", return_value=0) as executer:
            self.main(["--once"])
        args, kw = executer.call_args
        self.assertTrue(kw["reglages_lisibles"])
        self.assertFalse(args[1]["fd"])

    def test_sans_terminal_pas_de_bouton(self):
        generation = dict(self.generation, terminal=None)
        with mock.patch.object(swc, "executer", return_value=0) as executer:
            self.main(["--once"], generation=generation)
        self.assertNotIn("action", executer.call_args[0][0])

    def test_action_appelle_le_mode_action(self):
        with mock.patch.object(swc, "action", return_value=0) as action:
            code, _ = self.main(["--action", "/srv/exemple/a.json"])
        self.assertEqual(code, 0)
        self.assertEqual(action.call_args[0][0], "/srv/exemple/a.json")

    def test_sans_option_refuse(self):
        with contextlib.redirect_stderr(io.StringIO()):
            with self.assertRaises(SystemExit) as ctx:
                self.main([])
        self.assertEqual(ctx.exception.code, 2)


FAUX = {
    # coredumpctl rend le plantage de $PLANTAGE, s'il est donné.
    "coredumpctl": (
        'echo "coredumpctl $*" >> "$JOURNAL_APPELS"\n'
        'if [ -n "$PLANTAGE" ]; then printf "%s" "$PLANTAGE"; exit 0; fi\n'
        "exit 1\n"
    ),
    "journalctl": 'echo "journalctl $*" >> "$JOURNAL_APPELS"\nexit 0\n',
    "notify-send": ('echo "notify-send $*" >> "$JOURNAL_APPELS"\necho open\nexit 0\n'),
    "terminal": 'echo "terminal $*" >> "$JOURNAL_APPELS"\nexit 0\n',
}


class TestLancementReel(Dossier):
    """La copie écrite dans un dossier temporaire et lancée par
    `python -I`, comme le service la lance."""

    def setUp(self):
        super().setUp()
        self.bin = os.path.join(self.tmp, "bin")
        os.mkdir(self.bin)
        for nom, corps in FAUX.items():
            chemin = os.path.join(self.bin, nom)
            with open(chemin, "w", encoding="utf-8") as fh:
                fh.write("#!/bin/sh\n" + corps)
            os.chmod(chemin, 0o755)
        self.appels = os.path.join(self.tmp, "appels.log")
        self.copie = os.path.join(self.tmp, "system_watch.py")
        with open(self.copie, "w", encoding="utf-8") as fh:
            fh.write(generer("fr", checkout="/srv/exemple"))

    def lancer(self, *args, **env):
        environ = dict(self.env(), PATH=self.bin, JOURNAL_APPELS=self.appels)
        environ.update(env)
        return subprocess.run(
            [sys.executable, "-I", self.copie] + list(args),
            env=environ,
            capture_output=True,
            text=True,
            timeout=60,
        )

    def fichiers(self):
        res = set()
        for racine, _, noms in os.walk(self.tmp):
            for nom in noms:
                res.add(os.path.relpath(os.path.join(racine, nom), self.tmp))
        return res

    def appels_faits(self):
        try:
            with open(self.appels, encoding="utf-8") as fh:
                return fh.read().splitlines()
        except FileNotFoundError:
            return []

    def test_premier_passage_a_blanc(self):
        avant = self.fichiers()
        r = self.lancer("--once", "--dry-run", "--verbose")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(r.stderr, "")
        lignes = r.stdout.splitlines()
        textes = todo_i18n.TRANSLATIONS
        self.assertEqual(lignes[0], textes[sw.LIGNES["would-base"]]["fr"])
        vu = textes[sw.LIGNES["dry-run-seen"]]["fr"].format(
            plantages=0, oom=0, fenetre=sw.FENETRE_MAX_S // 60
        )
        self.assertEqual(lignes[1], vu)
        self.assertEqual(len(lignes), 3)
        # Sans état, la passe à blanc lit quand même la dernière fenêtre,
        # et n'écrit rien.
        self.assertEqual(
            [a.split()[0] for a in self.appels_faits()],
            ["coredumpctl"] + ["journalctl"] * 4,
        )
        self.assertEqual(self.fichiers(), avant | {"appels.log"})

    def test_passage_a_blanc_sur_un_etat(self):
        """Un état de référence de ce démarrage existe : le plantage
        récent se lit par le faux coredumpctl, la notification qui serait
        partie s'affiche, et l'état reste intact, octet pour octet."""
        with open("/proc/sys/kernel/random/boot_id", encoding="utf-8") as fh:
            boot_id = fh.read().strip()
        maintenant = time.time()
        etat = {
            "boot_id": boot_id,
            "dernier_us": int((maintenant - 60) * 1000000),
            "fd": {},
            "grace": {},
            "io_depuis": None,
            "base_faite": True,
        }
        dossier = os.path.join(self.tmp, "state", "erplibre")
        os.makedirs(dossier)
        chemin_etat = os.path.join(dossier, "system_watch.json")
        with open(chemin_etat, "w", encoding="utf-8") as fh:
            json.dump(etat, fh)
        stat_avant = os.stat(chemin_etat)
        # Les descripteurs et l'IO réels du poste ne doivent pas changer
        # la notification attendue : seuls plantages et OOM sont lus.
        dossier = os.path.join(self.tmp, "config", "erplibre")
        os.makedirs(dossier)
        with open(
            os.path.join(dossier, "system_watch.conf"), "w", encoding="utf-8"
        ) as fh:
            json.dump({"fd": False, "io": False}, fh)
        plantage = json.dumps(
            [
                {
                    "time": int((maintenant - 30) * 1000000),
                    "pid": 4242,
                    "uid": 1000,
                    "gid": 1000,
                    "sig": 6,
                    "corefile": "present",
                    "exe": "/opt/exemple/bin/appli",
                    "size": 1024,
                }
            ]
        )
        avant = self.fichiers()
        r = self.lancer("--once", "--dry-run", "--verbose", PLANTAGE=plantage)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(r.stderr, "")
        textes = todo_i18n.TRANSLATIONS
        crash = textes[sw.LIGNES["crash"]]["fr"].format(exe="appli", nombre=1)
        self.assertIn(crash, r.stdout.splitlines())
        titre = textes[sw.TITRE]["fr"]
        prevu = textes[sw.LIGNES["would-notify"]]["fr"].format(
            urgence="normal", titre=titre
        )
        self.assertIn(prevu, r.stdout.splitlines())
        appels = self.appels_faits()
        self.assertEqual(
            [a.split()[0] for a in appels],
            ["coredumpctl"] + ["journalctl"] * 4,
        )
        # La sonde de lisibilité du journal système passe sans -q.
        self.assertNotIn("-q", appels[1].split())
        self.assertIn("--json=short", appels[0].split())
        with open(chemin_etat, encoding="utf-8") as fh:
            self.assertEqual(json.load(fh), etat)
        stat_apres = os.stat(chemin_etat)
        self.assertEqual(stat_apres.st_mtime_ns, stat_avant.st_mtime_ns)
        self.assertEqual(self.fichiers(), avant | {"appels.log"})

    def test_mode_action(self):
        """--action affiche la notification au bouton et, sur « open »,
        ouvre le terminal sur ./todo.sh du checkout ; le fichier lu est
        effacé."""
        fichier = os.path.join(self.tmp, "action.json")
        with open(fichier, "w", encoding="utf-8") as fh:
            json.dump(
                {
                    "titre": "Titre",
                    "corps": "Corps",
                    "libelle": "Ouvrir TODO",
                    "terminal": [os.path.join(self.bin, "terminal"), "--"],
                    "checkout": "/srv/exemple",
                },
                fh,
            )
        r = self.lancer("--action", fichier)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual((r.stdout, r.stderr), ("", ""))
        self.assertFalse(os.path.exists(fichier))
        appels = self.appels_faits()
        self.assertEqual(len(appels), 2)
        self.assertIn("--action=open=Ouvrir TODO", appels[0])
        self.assertEqual(
            appels[1], "terminal -- sh -c cd /srv/exemple && exec ./todo.sh"
        )

    def test_sans_argument(self):
        r = self.lancer()
        self.assertEqual(r.returncode, 2)
        self.assertEqual(r.stdout, "")
        self.assertIn("--once", r.stderr)


if __name__ == "__main__":
    unittest.main()
