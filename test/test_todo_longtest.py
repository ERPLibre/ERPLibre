#!/usr/bin/env python3
# © 2026 TechnoLibre (http://www.technolibre.ca)
# License AGPL-3.0 or later (http://www.gnu.org/licenses/agpl)
"""Les tests LONGS : qu'ils existent, qu'ils annoncent, et qu'ils ne
polluent pas la suite unitaire.

Un test qui crée dix VM n'a rien à faire dans `test/` : le lanceur unitaire
doit rester lançable en quelques secondes, partout, y compris sur une machine
sans virtualisation. Ce fichier-ci vérifie la frontière, et que l'essai à
blanc du test long dit quelque chose sans rien créer.
"""

import contextlib
import io
import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
import unittest
from unittest import mock

sys.argv = ["todo.py"]
from script.todo.todo import TODO  # noqa: E402

RACINE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
PYTHON = os.path.join(RACINE, ".venv.erplibre/bin/python")

# Le moteur vit dans son propre module depuis qu'il est partagé entre
# deep_proxmox et deep_qemu. Bouchonner « deep_proxmox.dernier_rapport » ne
# ferait plus rien : c'est descente.detruire qui appelle descente.dernier_rapport.
sys.path.insert(0, os.path.join(RACINE, "long_test"))
import descente as moteur  # noqa: E402


class TestLaFrontiere(unittest.TestCase):
    """long_test est hors de portée du lanceur unitaire, et ce n'est pas un
    rangement de confort."""

    def test_the_unit_runner_does_not_sweep_long_test(self):
        with open(
            os.path.join(RACINE, "script/test/run_unit_test.sh"),
            encoding="utf-8",
        ) as fh:
            lanceur = fh.read()
        # Le lanceur ne liste que des fichiers de test/ : rien qui parte de
        # long_test, sinon la suite unitaire créerait des VM.
        self.assertNotIn("long_test", lanceur)

    def test_the_runner_only_looks_under_test(self):
        """Le lanceur balaie TOUT test/test_*.py depuis qu'une liste de
        préfixes a laissé 2400 tests hors de la suite.

        La frontière n'est donc plus un nom mais un RÉPERTOIRE : ce qui doit
        rester hors de la suite doit vivre ailleurs que dans test/. C'est
        exactement pourquoi long_test est à la racine."""
        with open(
            os.path.join(RACINE, "script/test/run_unit_test.sh"),
            encoding="utf-8",
        ) as fh:
            lanceur = fh.read()
        self.assertIn("test/test_*.py", lanceur)
        # Aucun chemin du lanceur ne sort de test/ : sinon long_test y
        # entrerait par la porte de service.
        self.assertNotIn("long_test", lanceur)

    def test_the_script_is_executable_and_documented(self):
        script = os.path.join(RACINE, "long_test/deep_proxmox.py")
        self.assertTrue(os.access(script, os.X_OK), "doit être exécutable")
        # La doc est un .base.md : un .md généré se perd au prochain
        # « make doc_markdown ».
        self.assertTrue(
            os.path.exists(os.path.join(RACINE, "long_test/README.base.md"))
        )


class TestLEssaiABlanc(unittest.TestCase):
    """L'essai à blanc annonce le plan et n'exécute RIEN.

    C'est ce qui rend un test de plusieurs heures relisable avant de le
    lancer : on voit les ressources de chaque étage et les commandes, sans
    créer une machine."""

    # La profondeur VOULUE. Elle n'est pas garantie : le plan rétrécit avec
    # les ressources de la machine, et c'est le comportement à respecter.
    PROFONDEUR = 4

    @classmethod
    def _plan(cls, profondeur):
        return subprocess.run(
            [
                PYTHON,
                os.path.join(RACINE, "long_test/deep_proxmox.py"),
                "--depth",
                str(profondeur),
                "--dry-run",
            ],
            capture_output=True,
            text=True,
            timeout=180,
            cwd=RACINE,
            env=dict(os.environ, PYTHONPATH=RACINE, HOME=cls.maison),
        )

    @classmethod
    def setUpClass(cls):
        import re
        import tempfile

        # HOME temporaire : la suite unitaire tourne souvent, et elle n'a pas
        # à semer un rapport dans ~/.erplibre à chaque passage.
        cls.maison = tempfile.mkdtemp()
        cls.res = cls._plan(cls.PROFONDEUR)

        # La profondeur demandée n'est pas toujours atteignable : la RAM, le
        # disque ou les cœurs de la machine qui exécute la suite la bornent, et
        # le script REFUSE alors de planifier — ce qui est juste. Exiger quatre
        # étages ferait de ce contrôle une mesure du disque de l'hôte plutôt
        # que du code : il a échoué le jour où un cache de dépôts git a occupé
        # quinze gigaoctets, sans qu'une ligne du programme ait changé.
        #
        # On retombe donc sur ce que la machine permet, et l'invariant se
        # vérifie là. Sous deux étages il n'y a plus d'invariant à vérifier —
        # aucun parent, aucun rétrécissement — et le contrôle se saute.
        borne = re.search(r"atteignable (\d+)", cls.res.stdout or "")
        cls.profondeur = cls.PROFONDEUR
        if borne:
            cls.profondeur = int(borne.group(1))
            if cls.profondeur >= 2:
                cls.res = cls._plan(cls.profondeur)

    @classmethod
    def tearDownClass(cls):
        import shutil

        shutil.rmtree(cls.maison, ignore_errors=True)

    def setUp(self):
        if self.profondeur < 2:
            self.skipTest(
                f"cette machine ne planifie pas deux étages : {self.res.stdout[-200:]}"
            )

    def test_it_exits_cleanly(self):
        self.assertEqual(self.res.returncode, 0, self.res.stderr[-800:])

    def test_it_announces_the_plan_before_anything(self):
        """Les LIGNES du plan, pas les chiffres.

        La version d'avant cherchait « 1 », « 2 », « 3 », « 4 » dans la
        sortie : l'en-tête « 28 cœurs, 29128 Mo, 138 Go » et l'horodatage du
        journal les fournissent tous. Elle passait même à --depth 1, avec une
        seule ligne de plan — elle ne prouvait rien."""
        import re

        plan = re.findall(
            r"^\s+(\d+)\s+(\d+)\s+(\d+) Mo\s+(\d+) Go\s*$",
            self.res.stdout,
            re.M,
        )
        self.assertEqual([int(p[0]) for p in plan], list(range(1, self.profondeur + 1)))
        self.assertIn("dry-run", self.res.stdout)

    def test_it_shows_the_commands_it_would_send(self):
        # Une étape affichée est une étape rejouable à la main : c'est ainsi
        # que les pannes de ce module ont été diagnostiquées.
        self.assertIn("qm create", self.res.stdout)
        self.assertIn("install_proxmox.sh", self.res.stdout)

    def test_the_installer_is_run_by_bash_not_sh(self):
        """Le script porte « set -euo pipefail » et un shebang bash.

        Sur Debian /bin/sh est dash, qui répond « set: Illegal option -o
        pipefail » et sort à la PREMIÈRE ligne — vérifié. Lancé par sh, chaque
        étage aurait échoué sur l'installation, à tous les coups."""
        # Sur la LIGNE, pas dans le texte : « bash /tmp/… » contient
        # « sh /tmp/… », donc un assertNotIn naïf échouait sur lui-même.
        lignes = [
            ligne.strip()
            for ligne in self.res.stdout.splitlines()
            if "install_proxmox.sh" in ligne and not ligne.strip().startswith("scp")
        ]
        self.assertTrue(lignes)
        for ligne in lignes:
            self.assertTrue(
                ligne.startswith("bash "), f"lancé par autre chose : {ligne}"
            )

    def test_the_first_level_gets_an_ssh_entry(self):
        """La CLI QEMU/KVM n'écrit PAS d'entrée ~/.ssh/config.

        Sans elle, « ssh deep-pve-1 » rend « Name or service not known » et la
        descente attendait son plein délai avant de conclure « jamais
        joignable » — sur une VM qui répondait parfaitement à son adresse.
        Trouvé au premier lancement réel, pas par l'attaque."""
        import inspect
        import sys as _sys

        _sys.path.insert(0, os.path.join(RACINE, "long_test"))
        import deep_proxmox

        src = inspect.getsource(deep_proxmox.Descente.creer_etage1)
        self.assertIn("_write_ssh_config_entry", src)
        self.assertIn("_qemu_vm_ip_now", src)
        # Et une VM sans adresse n'est pas déclarée prête.
        self.assertIn("créée mais sans adresse", src)

    def test_the_dry_run_claims_nothing_reached(self):
        """Le rapport d'un essai à blanc était indiscernable d'une réussite —
        JSON compris — et « --detruire » s'en servait."""
        import glob
        import json

        fichiers = glob.glob(os.path.join(self.maison, ".erplibre/longtest/*.json"))
        self.assertTrue(fichiers, "aucun rapport écrit")
        # Ce qui compte est qu'AUCUN rapport de vraie descente n'ait été
        # écrit, non leur nombre : la mise en place planifie deux fois — la
        # profondeur demandée, puis celle que la machine permet — et le nom
        # d'un rapport porte la seconde où il est écrit. Deux essais de part
        # et d'autre d'une seconde laissent donc deux fichiers, un seul
        # sinon, et compter mesurait l'horloge.
        for chemin in fichiers:
            self.assertIn("dryrun", chemin, fichiers)
        recent = max(fichiers, key=os.path.getmtime)
        with open(recent, encoding="utf-8") as fh:
            rapport = json.load(fh)
        self.assertTrue(rapport["dry_run"])
        self.assertEqual(rapport["atteinte"], 0)
        self.assertTrue(all(not e["ok"] for e in rapport["etages"]))

    def test_the_plan_shrinks_towards_the_bottom(self):
        """Chaque étage annoncé est plus étroit que son parent, sur les trois
        ressources.

        Deux vCPU à chaque étage imbriqué donnent un parent aussi étroit que
        son enfant : cent pour cent de surengagement, l'hyperviseur à servir
        par-dessus, et une installation plusieurs fois plus longue que celle
        de l'étage précédent."""
        # Par expression exacte : la ligne « machine : … Mo … Go » du haut
        # contient les mêmes unités et décalait l'index d'un cran.
        import re

        plan = re.findall(
            r"^\s+(\d+)\s+(\d+)\s+(\d+) Mo\s+(\d+) Go\s*$",
            self.res.stdout,
            re.M,
        )
        self.assertEqual(len(plan), self.profondeur, plan)
        etages = sorted((int(n), int(v), int(r), int(d)) for n, v, r, d in plan)
        for parent, enfant in zip(etages, etages[1:]):
            # Mémoire et disque : STRICTEMENT décroissants, chaque parent
            # portant son enfant en plus de lui-même.
            for i, quoi in ((2, "RAM"), (3, "disque")):
                self.assertGreater(parent[i], enfant[i], f"étage {parent[0]} : {quoi}")
            # Le processeur : jamais plus étroit, mais pas toujours plus
            # large. Deux étages imbriqués peu profonds ont la même largeur —
            # au quatrième étage, un vCPU de plus multiplie l'amorçage par
            # 9,4, alors qu'aux étages 2 et 3 il ne coûte rien.
            self.assertGreaterEqual(parent[1], enfant[1], f"étage {parent[0]} : vCPU")
        # Et le plus profond reçoit ce qu'un Proxmox de test DEMANDE, pas ce
        # qui reste : deux cœurs au minimum, jamais moins, sur un plan quelle
        # que soit sa hauteur. Le chiffre exact dépend de la profondeur — au
        # quatrième étage on descend à deux — et l'exiger ferait de ce contrôle
        # une mesure des ressources de la machine.
        self.assertGreaterEqual(etages[-1][1], 2, "vCPU du plus profond")


class TestLaProfondeurParDefaut(unittest.TestCase):
    """Trois, et c'est une MESURE, pas une prudence.

    Sur la machine où ce test a été écrit, les trois premiers étages coûtent
    280, 495 et 1 064 secondes — une demi-heure en tout. Le quatrième a demandé
    7 h 18 d'installation et 4 h 20 d'amorçage, et les suivants se comptent en
    jours. Un défaut à dix promettait ce qu'aucune machine ne peut tenir : la
    profondeur reste un paramètre, mais le défaut doit marcher."""

    def test_the_script_defaults_to_three(self):
        import inspect
        import sys as _sys

        _sys.path.insert(0, os.path.join(RACINE, "long_test"))
        import deep_proxmox

        src = inspect.getsource(moteur.mener)
        self.assertIn('"--depth", type=int, default=3', src)
        # Et les deux piles passent bien par là.
        self.assertIn("mener(", inspect.getsource(deep_proxmox.principal))

    def test_the_menu_defaults_to_three(self):
        import inspect

        from script.todo.todo import TODO

        src = inspect.getsource(TODO._longtest_depth)
        self.assertIn("else 3", src)
        # Et l'invite le DIT : un défaut caché se subit, il ne se choisit pas.
        self.assertIn("Depth (default 3): ", src)

    def test_the_prompt_is_translated(self):
        from script.todo.todo_i18n import TRANSLATIONS

        entree = TRANSLATIONS.get("Depth (default 3): ")
        self.assertIsNotNone(entree, "invite non traduite")
        self.assertIn("3", entree["fr"])

    def test_the_default_depth_fits_a_modest_machine(self):
        """Le défaut doit tenir là où le test sera lancé, pas seulement sur la
        machine de celui qui l'a écrit."""
        from script.proxmox import nesting

        plan = nesting.nesting_plan(
            3, cpu_hote=8, ram_dispo_mo=24000, disque_libre_go=120
        )
        self.assertEqual(plan["atteignable"], 3)
        self.assertEqual(plan["arret"], "")


class TestDefaireSansEffacerAutreChose(unittest.TestCase):
    """« --detruire » effaçait par SOUS-CHAÎNE de nom, dans le mauvais ordre,
    sans confirmation et sans honorer --dry-run.

    Quatre défauts trouvés en attaquant le code écrit, chacun capable
    d'emporter une machine qui n'appartient pas au test. « qm destroy --purge »
    emporte les disques ET les entrées de sauvegarde."""

    def setUp(self):
        sys.path.insert(0, os.path.join(RACINE, "long_test"))
        import deep_proxmox

        self.dp = deep_proxmox

    def test_the_deepest_level_goes_first(self):
        """Le tri comptait les « + » de l'alias — or alias_etage remplace le
        « + » du parent par un « - », donc chaque alias en portait
        exactement UN. Le tri ne triait rien, et la destruction partait du
        plus HAUT : « qm destroy --purge » sur l'étage 2 emportait le disque
        contenant les étages 3 et suivants."""
        rapport = {
            "etages": [
                {"niveau": 2, "vmid": 100, "parent_alias": "a"},
                {"niveau": 4, "vmid": 100, "parent_alias": "c"},
                {"niveau": 3, "vmid": 100, "parent_alias": "b"},
            ]
        }
        niveaux = [
            n for n, _p, _v, _nom in self.dp.a_defaire(rapport, self.dp.NOM_BASE)
        ]
        self.assertEqual(niveaux, [4, 3, 2])

    def test_a_level_without_a_vmid_is_not_guessed(self):
        # Un étage abandonné avant « qm create » n'a rien créé : ne rien
        # inventer à sa place.
        rapport = {"etages": [{"niveau": 2}, {"niveau": 3, "vmid": 101}]}
        self.assertEqual(len(self.dp.a_defaire(rapport, self.dp.NOM_BASE)), 0)

    def test_the_alias_chain_really_flattens_the_plus(self):
        # La cause du tri mort, énoncée pour qu'on ne la réintroduise pas.
        alias, precedent = "deep-pve-1", "deep-pve-1"
        for niveau in (2, 3, 4):
            alias = self.dp.alias_etage(niveau, precedent)
            precedent = alias
        self.assertEqual(alias.count("+"), 1, alias)

    def test_an_exact_name_is_required(self):
        """Le filtre était « NOM_BASE in name » : une VM de labo appelée
        « deep-pve-lab » sur un hyperviseur de production tombait dedans."""
        import inspect

        src = inspect.getsource(self.dp.detruire_une)
        self.assertIn("!= nom", src)
        self.assertNotIn("in presentes[vmid]", src)

    def test_dry_run_reports_are_never_used_to_destroy(self):
        """Un rapport d'essai à blanc n'a rien créé : s'en servir ferait
        détruire d'après un plan."""
        import inspect

        src = inspect.getsource(self.dp.descente.rapport_defaisable)
        self.assertIn('rapport.get("dry_run")', src)
        self.assertIn("rapport_defaisable(", inspect.getsource(self.dp.dernier_rapport))

    def test_destruction_honours_dry_run_and_asks(self):
        import inspect

        src = inspect.getsource(self.dp.detruire)
        self.assertIn("dry_run", src)
        # Une confirmation explicite, pas un « o/N » : le menu lançait cette
        # option d'une seule touche.
        self.assertIn("OUI", src)
        # La ligne de commande vit dans le moteur depuis qu'elle est
        # identique d'une pile à l'autre.
        self.assertIn("dry_run=args.dry_run", inspect.getsource(moteur.mener))


class TestUnRapportQuiSurvitAuProcessus(unittest.TestCase):
    """Le rapport s'écrit VM par VM, et non à la FIN de la descente.

    Écrit à la fin seulement, une descente arrêtée pendant l'installation
    d'un étage laisse des machines réelles, et « --detruire » répond
    « aucun rapport de descente : rien à défaire ». Le seul enregistrement du
    couple (alias du parent, VMID) meurt avec le processus — il faut alors
    retrouver ces VM à la main, c'est-à-dire par leur nom, ce que tout le
    reste de ce fichier s'applique à ne pas faire.
    """

    def setUp(self):
        sys.path.insert(0, os.path.join(RACINE, "long_test"))
        import deep_proxmox

        self.dp = deep_proxmox
        self.dossier = tempfile.mkdtemp(prefix="longtest-rapport-")
        self.addCleanup(shutil.rmtree, self.dossier, ignore_errors=True)

    def _descente_tuee(self, a_l_etage):
        """Une descente dont l'installation MEURT à l'étage donné.

        Rien de réel n'est touché : aucune des méthodes qui créent une machine
        ou écrivent dans ~/.ssh/config n'est appelée pour de vrai.
        """
        niveaux = [
            {"niveau": n, "vcpu": 2, "ram": 4096, "disque": 25} for n in (1, 2, 3)
        ]
        plan = {"demandee": 3, "atteignable": 3, "niveaux": niveaux}
        chemin = os.path.join(self.dossier, "rapport.json")
        d = self.dp.Descente(plan, None, False, chemin)

        appels = []
        d.creer_etage1 = lambda res: "deep-pve-1"
        # L'UUID se lit par virsh : sans ce bouchon, un poste qui porte un
        # domaine de ce nom glisserait son UUID réel dans le rapport.
        d.uuid_libvirt = lambda nom: "UUID-ESSAI"
        d.preparer_parent = lambda parent: {"stockage": "local-lvm"}

        def creer_enfant(parent, niveau, res, prep, noter=None):
            # Le VRAI ordre : le VMID est annoncé AVANT que la VM existe.
            if noter:
                noter(100 + niveau)
            return 100 + niveau, f"10.10.10.{niveau}"

        d.creer_enfant = creer_enfant
        d.ecrire_alias = lambda *a, **k: None
        d.attendre_ssh = lambda cible, delai, parent=None: 1
        d.redemarrer_et_verifier = lambda cible, parent=None, nom="": True
        d.remettre_debout = lambda cible: True
        d.preparer_systeme = lambda cible: True
        d.controler = lambda cible: True

        def installer(cible):
            appels.append(cible)
            if len(appels) >= a_l_etage:
                raise KeyboardInterrupt("descente tuée")
            return True

        d.installer = installer
        with contextlib.redirect_stdout(io.StringIO()):
            with self.assertRaises(KeyboardInterrupt):
                d.parcourir()
        with open(chemin, encoding="utf-8") as fh:
            return json.load(fh)

    def test_a_killed_descent_still_names_what_it_created(self):
        rapport = self._descente_tuee(a_l_etage=3)
        # Le couple (parent, VMID) des étages imbriqués créés : c'est de lui
        # seul que « --detruire » se sert.
        self.assertEqual(
            self.dp.a_defaire(rapport, self.dp.NOM_BASE),
            [
                (3, "deep-pve-1+deep-pve-2", "103", self.dp.nom_etage(3)),
                (2, "deep-pve-1", "102", self.dp.nom_etage(2)),
            ],
        )

    def test_the_report_exists_as_soon_as_the_first_vm_does(self):
        """Tuée pendant l'installation de l'étage 1, il n'y a aucun VMID à
        noter — mais le domaine libvirt existe, et sans rapport « --detruire »
        ne le regardait même pas."""
        rapport = self._descente_tuee(a_l_etage=1)
        self.assertTrue(rapport["etages"])
        self.assertEqual(self.dp.a_defaire(rapport, self.dp.NOM_BASE), [])

    def test_a_partial_report_never_reads_as_a_finished_descent(self):
        rapport = self._descente_tuee(a_l_etage=3)
        self.assertTrue(rapport["interrompu"])
        self.assertLess(rapport["atteinte"], rapport["demandee"])
        # Et il n'est pas écarté comme un essai à blanc : c'est bien de VRAIES
        # machines qu'il parle.
        self.assertFalse(rapport["dry_run"])

    def test_a_dry_run_writes_no_partial_report(self):
        """Un plan n'a rien créé : lui laisser écrire un rapport ferait
        détruire d'après un plan."""
        plan = {
            "demandee": 1,
            "atteignable": 1,
            "niveaux": [{"niveau": 1, "vcpu": 2, "ram": 4096, "disque": 25}],
        }
        chemin = os.path.join(self.dossier, "blanc.json")
        d = self.dp.Descente(plan, None, True, chemin)
        with contextlib.redirect_stdout(io.StringIO()):
            d._sauver({"niveau": 1, "vmid": 101, "parent_alias": "x"})
        self.assertFalse(os.path.exists(chemin))


class TestNeJamaisDetruireSousUneDescenteVivante(unittest.TestCase):
    """Le correctif du rapport partiel a CRÉÉ ce danger.

    Avant, la descente en cours n'avait aucun rapport sur le disque et
    « --detruire » retombait sur la précédente, terminée. Depuis qu'il s'écrit
    VM par VM, le rapport de la descente VIVANTE est le plus récent : détruire
    aurait emporté l'arbre sous le processus qui installait encore."""

    def setUp(self):
        sys.path.insert(0, os.path.join(RACINE, "long_test"))
        import deep_proxmox

        self.dp = deep_proxmox
        self.maison = tempfile.mkdtemp(prefix="longtest-maison-")
        self.dossier = os.path.join(self.maison, ".erplibre/longtest")
        os.makedirs(self.dossier)
        self._vrai = os.environ.get("HOME")
        os.environ["HOME"] = self.maison
        self.addCleanup(shutil.rmtree, self.maison, ignore_errors=True)
        # Un bouchon posé par un test et non repris fausse les SUIVANTS : la
        # première version de ce fichier remplaçait dernier_rapport et le
        # laissait en place, et le test d'après lisait le bouchon.
        self._vrais = {
            nom: getattr(deep_proxmox, nom)
            for nom in ("autre_descente", "dernier_rapport")
        }

    def tearDown(self):
        if self._vrai is not None:
            os.environ["HOME"] = self._vrai
        # Les tests bouchonnent le moteur ou le module : les deux sont repris.
        for nom, vrai in self._vrais.items():
            setattr(self.dp, nom, vrai)
            setattr(moteur, nom, vrai)

    def _ecrire(self, nom, rapport):
        with open(os.path.join(self.dossier, nom), "w", encoding="utf-8") as fh:
            json.dump(rapport, fh)

    def test_a_living_descent_is_recognised_by_its_pid(self):
        # Ce processus-ci exécute bien un test, pas deep_proxmox.py : c'est
        # justement ce que le contrôle doit savoir distinguer.
        self.assertFalse(self.dp.descente_vivante(os.getpid()))
        self.assertFalse(self.dp.descente_vivante(None))
        self.assertFalse(self.dp.descente_vivante(999999999))

    def test_a_shell_that_merely_names_the_script_is_not_a_descent(self):
        """Un « pgrep -f deep_proxmox.py » posé dans une boucle de
        surveillance trouve aussi le shell dont la ligne de commande contient
        le motif : un faux positif, qu'il ne faut pas prendre pour une
        descente vivante."""
        import subprocess

        faux = subprocess.Popen(
            [
                "sh",
                "-c",
                "echo deep_proxmox.py --depth 10 >/dev/null; sleep 30",
            ]
        )
        self.addCleanup(faux.kill)
        self.assertFalse(self.dp._lance_une_descente(faux.pid))
        self.assertNotIn(faux.pid, self.dp.autre_descente())

    def _argv0(self, nom):
        """Un processus vivant dont argv[0] est `nom`, sans rien exécuter de
        vrai.

        `executable` sépare le binaire RÉELLEMENT lancé de ce que la ligne de
        commande annonce : c'est elle que /proc publie, et donc elle que le
        contrôle lit. Le faire par « sh -c 'exec -a …' » n'éprouvait rien — la
        ligne de commande restait celle du shell, et le test passait à vide.
        """
        import subprocess

        faux = subprocess.Popen([nom, "30"], executable=shutil.which("sleep"))
        self.addCleanup(faux.kill)
        # Le noyau publie la nouvelle ligne de commande à l'exec, pas au fork.
        for _ in range(100):
            try:
                with open(f"/proc/{faux.pid}/cmdline", "rb") as fh:
                    if fh.read().startswith(nom.encode()):
                        break
            except OSError:
                pass
            time.sleep(0.02)
        return faux

    def test_a_file_whose_name_merely_ends_like_one_is_not_a_descent(self):
        """« endswith » prenait « test_longtest_install_nixos.py » pour
        « install_nixos.py » : le fichier de tests se déclarait descente en
        cours, et « --detruire » refusait de travailler tant qu'il tournait.

        Le piège n'est pas propre à ce nom-là : tout script dont le nom
        termine celui d'un test long y tombait."""
        faux = self._argv0("/tmp/test_longtest_install_nixos.py")
        self.assertFalse(self.dp._lance_une_descente(faux.pid))

    def _fausse_descente(self):
        """Un processus qui exécute VRAIMENT un « deep_proxmox.py ».

        Un PID inventé ne prouverait rien : le contrôle lit /proc, et la seule
        façon honnête de l'éprouver est de lui donner un processus à voir."""
        faux = os.path.join(self.maison, "deep_proxmox.py")
        with open(faux, "w", encoding="utf-8") as fh:
            fh.write("import time\ntime.sleep(60)\n")
        proc = subprocess.Popen([sys.executable, faux])
        self.addCleanup(proc.kill)
        for _ in range(60):
            if self.dp._lance_une_descente(proc.pid):
                return proc.pid
            time.sleep(0.05)
        self.skipTest("le processus témoin n'a pas démarré")

    def test_a_living_descent_is_seen_in_proc(self):
        pid = self._fausse_descente()
        self.assertTrue(self.dp.descente_vivante(pid))
        self.assertIn(pid, self.dp.autre_descente())

    def test_the_report_of_a_living_descent_is_skipped(self):
        """Sans ce filtre, « --detruire » choisissait le rapport de la
        descente EN COURS — le plus récent — et détruisait l'arbre sous le
        processus qui installait encore."""
        pid = self._fausse_descente()
        self._ecrire(
            "deep-pve-20260101-000000.json",
            {
                "dry_run": False,
                "etages": [{"niveau": 2, "vmid": 102, "parent_alias": "a"}],
            },
        )
        self._ecrire(
            "deep-pve-20260102-000000.json",
            {
                "dry_run": False,
                "pid": pid,
                "etages": [{"niveau": 5, "vmid": 105, "parent_alias": "vif"}],
            },
        )
        with contextlib.redirect_stdout(io.StringIO()) as sortie:
            rapport = self.dp.dernier_rapport()
        # Celui de la descente vivante est écarté, et on le DIT.
        self.assertIn("descente EN COURS", sortie.getvalue())
        self.assertEqual(rapport["etages"][0]["vmid"], 102)

    def test_an_empty_etages_list_never_masks_one_that_names_vms(self):
        """Un rapport plus récent dont la liste d'étages est VIDE ne masque
        pas celui qui nomme des VM. Retenu, il ferait annoncer « 0 VM
        imbriquée(s) » puis viser l'étage 1 par son nom, emportant les étages
        2 et suivants sans les arrêter ni les nommer.

        parcourir n'écrit jamais une liste vide : une course qui n'a rien créé
        inscrit son étage 1 avec son seul niveau. Cette forme réelle est
        éprouvée par TestUnRapportQuiNaRienCreeNeMasquePas."""
        self._ecrire(
            "deep-pve-20260101-000000.json",
            {
                "dry_run": False,
                "etages": [
                    {"niveau": 3, "vmid": 103, "parent_alias": "a+b"},
                    {"niveau": 2, "vmid": 102, "parent_alias": "a"},
                ],
            },
        )
        self._ecrire("deep-pve-20260102-000000.json", {"dry_run": False, "etages": []})
        with contextlib.redirect_stdout(io.StringIO()):
            rapport = self.dp.dernier_rapport()
        self.assertEqual(len(self.dp.a_defaire(rapport, self.dp.NOM_BASE)), 2)
        self.assertTrue(rapport["fichier"].endswith("20260101-000000.json"))

    def test_a_dry_run_report_still_never_wins(self):
        self._ecrire(
            "deep-pve-20260101-000000.json",
            {
                "dry_run": False,
                "etages": [{"niveau": 2, "vmid": 102, "parent_alias": "a"}],
            },
        )
        self._ecrire(
            "deep-pve-20260103-000000.json",
            {
                "dry_run": True,
                "etages": [{"niveau": 9, "vmid": 900, "parent_alias": "z"}],
            },
        )
        with contextlib.redirect_stdout(io.StringIO()):
            rapport = self.dp.dernier_rapport()
        self.assertEqual(rapport["etages"][0]["vmid"], 102)

    def test_destroying_refuses_while_a_descent_runs(self):
        appels = []
        with (
            mock.patch.object(moteur, "autre_descente", lambda: [4242]),
            mock.patch.object(
                moteur,
                "dernier_rapport",
                lambda outil="": appels.append("lu") or {},
            ),
            contextlib.redirect_stdout(io.StringIO()) as sortie,
        ):
            code = self.dp.detruire(self.dp.FAMILLE, None, dry_run=False)
        self.assertEqual(code, 1)
        # Le rapport n'est même pas LU : on ne demande rien, on ne propose
        # rien, et surtout on n'attend pas un « OUI » sur un arbre vivant.
        self.assertEqual(appels, [])
        self.assertIn("descente tourne", sortie.getvalue())


class TestUneDescenteEstUnInterpreteQuiExecuteLeScript(unittest.TestCase):
    """Une descente est un interpréteur Python dont un argument nomme un
    test long. Un shell, un « timeout » ou un éditeur qui nomme le script
    n'en est pas une, et ni ce processus ni ses ancêtres ne comptent : le
    shell qui lance « --detruire » porte le nom du script dans sa ligne de
    commande."""

    def setUp(self):
        self.proc = tempfile.mkdtemp(prefix="longtest-proc-")
        self.addCleanup(shutil.rmtree, self.proc, ignore_errors=True)

    def _processus(self, pid, ppid, argv, comm="x"):
        """Un faux /proc/<pid> : cmdline à arguments séparés par NUL, et un
        stat dont le 4e champ est le parent."""
        dossier = os.path.join(self.proc, str(pid))
        os.makedirs(dossier)
        with open(os.path.join(dossier, "cmdline"), "wb") as fh:
            fh.write(b"\0".join(a.encode() for a in argv) + b"\0")
        with open(os.path.join(dossier, "stat"), "w") as fh:
            fh.write(f"{pid} ({comm}) S {ppid} {pid} {pid} 0 -1 4194560\n")
        return pid

    def _lance(self, argv):
        pid = self._processus(4000 + len(os.listdir(self.proc)), 1, argv)
        return moteur._lance_une_descente(pid, proc=self.proc)

    def test_a_python_interpreter_running_a_script_is_a_descent(self):
        for argv in (
            ["python3", "long_test/install_erplibre_home.py", "--detruire"],
            ["/opt/v/.venv.erplibre/bin/python", "-u", "/a/deep_qemu.py"],
            ["python3.12", "-X", "dev", "-W", "ignore", "./deep_proxmox.py"],
            ["python", "-Wignore", "-I", "install_nixos.py"],
            ["python3", "-m", "long_test.qemu_cache", "--depth", "3"],
            ["python3", "-Im", "long_test.deep_qemu"],
            ["python3", "-mlong_test.deep_qemu"],
        ):
            with self.subTest(argv=argv):
                self.assertTrue(self._lance(argv))

    def test_a_script_run_under_a_python_wrapper_is_a_descent(self):
        """Un débogueur, un profileur ou une mesure de couverture occupent
        la place du script : le test long n'arrive qu'en argument. Le verrou
        protège une destruction, et une descente qu'il ne voit pas se fait
        détruire l'arbre sous elle ; un refus de trop ne coûte qu'un
        message. Tout argument d'un interpréteur Python compte donc, et
        aucune liste d'enveloppes connues n'est tenue."""
        for argv in (
            [
                "/v/bin/python",
                "/opt/ide/plugins/pydev/pydevd.py",
                "--multiprocess",
                "--client",
                "127.0.0.1",
                "--port",
                "40001",
                "--file",
                "/r/long_test/deep_qemu.py",
                "--depth",
                "3",
            ],
            [
                "python3",
                "-m",
                "debugpy",
                "--listen",
                "5678",
                "/r/long_test/deep_qemu.py",
            ],
            ["/v/bin/python", "/v/bin/coverage", "run", "deep_qemu.py"],
            ["python3", "-m", "pdb", "long_test/install_nixos.py"],
            ["python3", "-m", "cProfile", "-o", "p", "deep_proxmox.py"],
            ["python3", "-m", "pdb", "-m", "long_test.qemu_cache"],
            ["python3", "-c", "import runpy", "deep_qemu.py"],
            ["python3", "-", "deep_qemu.py"],
            ["python3.13t", "long_test/deep_qemu.py"],
            ["/usr/bin/pypy3", "long_test/deep_qemu.py"],
        ):
            with self.subTest(argv=argv):
                self.assertTrue(self._lance(argv))

    def test_a_command_that_merely_names_the_script_is_not_one(self):
        for argv in (
            [
                "bash",
                "-c",
                "cd /a && python3 long_test/install_erplibre_home.py",
            ],
            ["bash", "-c", "x long_test/install_erplibre_home.py --detruire"],
            ["timeout", "60", "python3", "long_test/deep_qemu.py"],
            ["less", "long_test/install_erplibre_home.py"],
            ["long_test/install_nixos.py"],
            ["python3", "-c", "print('install_nixos.py')"],
            ["python3", "-m", "unittest", "test.deep_qemu"],
            ["python3", "test/test_longtest_install_nixos.py"],
            ["python3", "-Wignore", "script/todo/todo.py"],
            ["python3-config", "long_test/deep_qemu.py"],
            [],
        ):
            with self.subTest(argv=argv):
                self.assertFalse(self._lance(argv))

    def test_this_process_and_its_ancestors_are_never_another_one(self):
        """Le shell qui a lancé « --detruire » et un lanceur Python plus
        haut nomment le script : exclus, comme ce processus. Une descente
        sans lien de parenté reste vue."""
        script = "long_test/install_erplibre_home.py"
        self._processus(300, 1, ["python3", script])
        self._processus(400, 300, ["bash", "-c", f"python3 {script} --detruire"])
        moi = self._processus(500, 400, ["python3", script, "--detruire"], comm="a) (b")
        self._processus(600, 1, ["python3", "long_test/deep_qemu.py"])
        self._processus(700, 1, ["bash", "-c", f"python3 {script}"])
        self.assertEqual(moteur.autre_descente(proc=self.proc, moi=moi), [600])

    def test_a_parent_loop_or_an_unreadable_stat_ends_the_walk(self):
        self._processus(10, 11, ["sh"])
        self._processus(11, 10, ["sh"])
        self.assertEqual(moteur._ascendance(10, proc=self.proc), {10, 11})
        self.assertEqual(moteur._ascendance(99, proc=self.proc), {99})


class TestLEtage1SIdentifiePasParSonNom(unittest.TestCase):
    """« virsh undefine --remove-all-storage » efface un disque pour de bon.

    Il partait sur le NOM fixe deep-pve-1, quel que soit le domaine qui le
    porte : la VM d'une descente précédente qu'on voulait garder, ou une
    machine sans rapport. C'est la famille de défauts la plus tenace de ce
    travail — une ressource liée à une machine par son nom au lieu de ce qui
    l'identifie vraiment."""

    def setUp(self):
        sys.path.insert(0, os.path.join(RACINE, "long_test"))
        import deep_proxmox

        self.dp = deep_proxmox
        self.vrai_run = deep_proxmox.subprocess.run
        # LE staticmethod, pas la fonction qu'il enveloppe : le rendre nu en
        # ferait une méthode d'instance, et « self.uuid_libvirt(nom) »
        # passerait deux arguments à une fonction qui en prend un. La fuite
        # tombait sur les tests SUIVANTS.
        # Le crochet vit sur la classe de BASE, dans descente.py : c'est
        # elle qu'il faut détourner, pas la sous-classe Proxmox.
        self.moteur = moteur
        self.vrai_uuid = moteur.Descente.__dict__["uuid_libvirt"]
        self.addCleanup(setattr, deep_proxmox.subprocess, "run", self.vrai_run)
        self.addCleanup(setattr, moteur.Descente, "uuid_libvirt", self.vrai_uuid)
        # La socket répond sans sudo : la forme d'argv ne dépend plus du
        # poste qui lance le test.
        patch = mock.patch.object(
            moteur.qemu_privilege, "needs_sudo", return_value=False
        )
        patch.start()
        self.addCleanup(patch.stop)
        self.lances = []
        self.argvs = []

    def _virsh(self, dominfo=0, erreur="error: failed to get domain 'x'"):
        import types

        def faux(argv, **kw):
            self.argvs.append(list(argv))
            self.lances.append(" ".join(argv[2:]))
            code = dominfo if "dominfo" in argv else 0
            return types.SimpleNamespace(
                returncode=code,
                stdout="default\niso\n" if "pool-list" in argv else "",
                stderr=erreur if code else "",
            )

        self.dp.subprocess.run = faux

    def _verbes(self):
        # Le « sh -c » du retrait des réservations DHCP n'est pas un virsh.
        return [
            (argv[argv.index("qemu:///system") + 1], argv)
            for argv in self.argvs
            if argv[:2] != ["sh", "-c"]
        ]

    def test_destroy_and_undefine_target_the_checked_uuid(self):
        """Entre la vérification et le geste, le nom peut changer de
        machine : viser l'UUID vérifié ferme cette fenêtre."""
        self._virsh()
        self.moteur.Descente.uuid_libvirt = staticmethod(lambda nom: "LE-NOTRE")
        with contextlib.redirect_stdout(io.StringIO()):
            self.dp.detruire_etage1(None, "deep-pve-1", attendu="LE-NOTRE")
        gestes = {v: a for v, a in self._verbes() if v in ("destroy", "undefine")}
        self.assertEqual({"destroy", "undefine"}, set(gestes))
        for argv in gestes.values():
            self.assertIn("LE-NOTRE", argv)
            self.assertNotIn("deep-pve-1", argv)

    def test_an_old_report_still_targets_the_name(self):
        self._virsh()
        with contextlib.redirect_stdout(io.StringIO()):
            self.dp.detruire_etage1(None, "deep-pve-1")
        gestes = [a for v, a in self._verbes() if v == "undefine"]
        self.assertIn("deep-pve-1", gestes[0])

    def test_pools_are_refreshed_before_the_undefine(self):
        """Un disque posé hors libvirt (sous root) n'est un volume qu'après
        relecture de son pool : sans elle, --remove-all-storage le laisse,
        en root 0600, hors de portée de l'utilisateur."""
        self._virsh()
        self.moteur.Descente.uuid_libvirt = staticmethod(lambda nom: "LE-NOTRE")
        with contextlib.redirect_stdout(io.StringIO()):
            self.dp.detruire_etage1(None, "deep-pve-1", attendu="LE-NOTRE")
        verbes = [(v, a[-1]) if v == "pool-refresh" else v for v, a in self._verbes()]
        self.assertIn(("pool-refresh", "default"), verbes)
        self.assertIn(("pool-refresh", "iso"), verbes)
        self.assertLess(verbes.index(("pool-refresh", "iso")), verbes.index("undefine"))

    def test_a_homonym_with_another_uuid_is_left_alone(self):
        self._virsh()
        self.moteur.Descente.uuid_libvirt = staticmethod(lambda nom: "AUTRE-UUID")
        with contextlib.redirect_stdout(io.StringIO()) as sortie:
            res = self.dp.detruire_etage1(None, "deep-pve-1", attendu="LE-NOTRE")
        self.assertFalse(res)
        self.assertIn("PAS notre machine", sortie.getvalue())
        # Aucun undefine, aucun destroy : seule la lecture a eu lieu.
        self.assertTrue(all("dominfo" in c for c in self.lances), self.lances)

    def test_our_own_machine_is_destroyed(self):
        self._virsh()
        self.moteur.Descente.uuid_libvirt = staticmethod(lambda nom: "LE-NOTRE")
        with contextlib.redirect_stdout(io.StringIO()):
            res = self.dp.detruire_etage1(None, "deep-pve-1", attendu="LE-NOTRE")
        self.assertTrue(res)
        self.assertTrue(
            any("undefine" in c and "remove-all-storage" in c for c in self.lances),
            self.lances,
        )

    def test_the_logs_go_after_a_successful_undefine(self):
        self._virsh()
        self.moteur.Descente.uuid_libvirt = staticmethod(lambda nom: "LE-NOTRE")
        with contextlib.redirect_stdout(io.StringIO()):
            self.dp.detruire_etage1(None, "deep-pve-1", attendu="LE-NOTRE")
        undefine = [i for i, c in enumerate(self.lances) if "undefine" in c]
        journaux = [
            i
            for i, c in enumerate(self.lances)
            if "/var/log/libvirt/qemu deep-pve-1" in c
        ]
        self.assertTrue(undefine and journaux, self.lances)
        self.assertLess(max(undefine), min(journaux))

    def test_a_failed_undefine_keeps_the_logs(self):
        import types

        def faux(argv, **kw):
            self.lances.append(" ".join(argv[2:]))
            code = 1 if "undefine" in argv else 0
            return types.SimpleNamespace(returncode=code, stdout="", stderr="")

        self.dp.subprocess.run = faux
        self.moteur.Descente.uuid_libvirt = staticmethod(lambda nom: "LE-NOTRE")
        with contextlib.redirect_stdout(io.StringIO()):
            res = self.dp.detruire_etage1(None, "deep-pve-1", attendu="LE-NOTRE")
        self.assertFalse(res)
        self.assertFalse([c for c in self.lances if "/var/log/libvirt" in c])

    def test_no_sudo_when_the_socket_answers(self):
        """Le groupe libvirt actif suffit à lire, détruire et retirer : aucun
        argv ne porte sudo, et chacun vise qemu:///system explicitement —
        implicite, l'utilisateur interrogerait qemu:///session, vide."""
        self._virsh()
        self.moteur.Descente.uuid_libvirt = staticmethod(lambda nom: "LE-NOTRE")
        with contextlib.redirect_stdout(io.StringIO()):
            self.dp.detruire_etage1(None, "deep-pve-1", attendu="LE-NOTRE")
        self.assertTrue(self.argvs)
        # Le retrait des réservations DHCP passe par un « sh -c » : son
        # script porte les mêmes virsh, sans sudo non plus.
        for argv in self.argvs:
            if argv[:2] == ["sh", "-c"] and "domiflist" in argv[2]:
                self.assertNotIn("sudo", argv[2])
                self.assertIn("virsh --connect qemu:///system domiflist", argv[2])
                continue
            if argv[:2] == ["sh", "-c"]:
                # L'effacement des journaux : sa lecture des domaines se
                # passe de sudo ; seul l'effacement, dans un dossier de root,
                # le garde.
                self.assertIn("virsh --connect qemu:///system list", argv[2])
                self.assertNotIn("sudo virsh", argv[2])
                continue
            self.assertNotIn("sudo", argv)
            self.assertEqual(argv[:3], ["virsh", "--connect", "qemu:///system"])

    def test_sudo_only_when_the_socket_refuses(self):
        """Sans la socket, sudo revient — « -n » sur la lecture, qui ne doit
        jamais attendre de mot de passe, et sur tout geste sans terminal."""
        self._virsh()
        self.moteur.Descente.uuid_libvirt = staticmethod(lambda nom: "LE-NOTRE")
        with (
            mock.patch.object(moteur.qemu_privilege, "needs_sudo", return_value=True),
            mock.patch.object(moteur.sys, "stdin", mock.Mock(isatty=lambda: True)),
            contextlib.redirect_stdout(io.StringIO()),
        ):
            self.dp.detruire_etage1(None, "deep-pve-1", attendu="LE-NOTRE")
        par_verbe = {
            argv[argv.index("qemu:///system") + 1]: argv[:2]
            for argv in self.argvs
            if argv[:2] != ["sh", "-c"]
        }
        (script,) = [
            argv[2]
            for argv in self.argvs
            if argv[:2] == ["sh", "-c"] and "domiflist" in argv[2]
        ]
        self.assertTrue(script.startswith("for r in $(sudo virsh --connect"), script)
        self.assertEqual(par_verbe["dominfo"], ["sudo", "-n"])
        self.assertEqual(par_verbe["destroy"], ["sudo", "virsh"])
        self.assertEqual(par_verbe["undefine"], ["sudo", "virsh"])

    def test_an_old_report_without_a_uuid_says_so(self):
        """On procède alors par le nom, faute de mieux — mais on le DIT,
        plutôt que de laisser croire qu'on a vérifié."""
        self._virsh()
        with contextlib.redirect_stdout(io.StringIO()) as sortie:
            res = self.dp.detruire_etage1(None, "deep-pve-1")
        self.assertTrue(res)
        self.assertIn("identifié par son NOM", sortie.getvalue())

    def test_an_absent_domain_is_not_an_error(self):
        self._virsh(dominfo=1)
        with contextlib.redirect_stdout(io.StringIO()):
            self.assertTrue(self.dp.detruire_etage1(None, "deep-pve-1", attendu="X"))

    def test_an_unreachable_libvirt_is_not_an_absent_domain(self):
        """sudo qui refuse ou libvirtd arrêté : l'état est inconnu, la
        machine est comptée debout et rien n'est détruit."""
        for erreur in (
            "sudo: a password is required",
            "error: failed to connect to the hypervisor",
        ):
            self.lances = []
            self._virsh(dominfo=1, erreur=erreur)
            with contextlib.redirect_stdout(io.StringIO()) as sortie:
                res = self.dp.detruire_etage1(None, "deep-pve-1", attendu="X")
            self.assertFalse(res)
            self.assertIn(erreur, sortie.getvalue())
            self.assertTrue(all("dominfo" in c for c in self.lances))

    def test_the_name_comes_from_the_report_not_from_the_level(self):
        """Le déduire du numéro d'étage supposait que nom_etage ne changera
        jamais : un rapport ancien nommerait alors d'autres machines."""
        rapport = {
            "etages": [
                {
                    "niveau": 2,
                    "vmid": 102,
                    "parent_alias": "a",
                    "nom": "nom-ecrit-a-la-creation",
                }
            ]
        }
        self.assertEqual(
            self.dp.a_defaire(rapport, self.dp.NOM_BASE),
            [(2, "a", "102", "nom-ecrit-a-la-creation")],
        )

    def test_a_report_without_a_name_falls_back_on_the_level(self):
        rapport = {"etages": [{"niveau": 3, "vmid": 103, "parent_alias": "b"}]}
        self.assertEqual(
            self.dp.a_defaire(rapport, self.dp.NOM_BASE),
            [(3, "b", "103", self.dp.nom_etage(3))],
        )


class TestLaCauseDUnMontageAbsent(unittest.TestCase):
    """« pve_unit_cmd » joint le journal de l'unité à un échec — « la seule
    façon de dire la cause à quelqu'un dont le seul accès à l'hôte est cet
    outil », dit son propre commentaire dans proxmox_deploy.py.

    reparer_pmxcfs le jetait. Quand le montage échouait ensuite, il ne restait
    qu'un « /etc/pve : ABSENT » sans cause, et il fallait retourner sur la
    machine pour la chercher — sur un hyperviseur imbriqué mesuré 36 fois plus
    lent que son hôte."""

    def setUp(self):
        sys.path.insert(0, os.path.join(RACINE, "long_test"))
        import deep_proxmox

        self.dp = deep_proxmox
        self.d = deep_proxmox.Descente.__new__(deep_proxmox.Descente)
        self.d.dry_run = False
        self.d.journal = None
        self.d.niveau_courant = 3
        self.vrai_run = deep_proxmox.pve.run
        self.addCleanup(setattr, deep_proxmox.pve, "run", self.vrai_run)
        deep_proxmox.pve.run = lambda h, c, t=None: (
            0,
            "10.0.0.2 22 10.0.0.1 22",
        )

    def _monter(self, verdict, unite_ko=None):
        def executer(hote, cmd, delai, etiquette=""):
            if etiquette == "montage":
                return 0, f"MOUNT-{verdict}"
            if unite_ko and etiquette == unite_ko:
                return 1, "pmxcfs-KO\nquorum_initialize failed: 2"
            return 0, "OK"

        self.d.executer = executer
        vrai = self.dp.pve.parse_mount_wait
        self.dp.pve.parse_mount_wait = lambda out: {
            "verdict": "MONTE" if "MONTE" in out else "ABSENT"
        }
        self.addCleanup(setattr, self.dp.pve, "parse_mount_wait", vrai)
        with contextlib.redirect_stdout(io.StringIO()) as sortie:
            res = self.d.remettre_debout({"target": "h", "sudo": "sudo "})
        return res, sortie.getvalue()

    def test_a_failing_unit_is_named_with_its_journal(self):
        unite = self.dp.pve.PVE_UNITS[0]
        res, texte = self._monter("ABSENT", unite_ko=unite)
        self.assertFalse(res)
        self.assertIn(unite, texte)
        self.assertIn("quorum_initialize failed", texte)

    def test_all_units_up_and_still_no_mount_is_said_so(self):
        # Le silence ici se lisait « on n'a pas regardé ».
        res, texte = self._monter("ABSENT")
        self.assertFalse(res)
        self.assertIn("toutes les unités PVE sont debout", texte)

    def test_a_successful_mount_stays_quiet(self):
        """Le contrôle NÉGATIF : ne pas déverser un journal quand tout va
        bien. Un diagnostic qui sort toujours ne se lit plus."""
        res, texte = self._monter("MONTE", unite_ko=self.dp.pve.PVE_UNITS[0])
        self.assertTrue(res)
        self.assertNotIn("↳", texte)


class TestUneLectureRateeNeConclutRien(unittest.TestCase):
    """De l'absence de pont, preparer_parent RECONFIGURE le réseau du parent.

    Les codes de retour des lectures étaient jetés. Un « ip link show » qui
    échoue — hoquet ssh, sudo pas encore prêt — se lisait « pas de pont », et
    on posait un pont et un NAT sur une machine qui en avait déjà un."""

    def setUp(self):
        sys.path.insert(0, os.path.join(RACINE, "long_test"))
        import deep_proxmox

        self.dp = deep_proxmox
        self.d = deep_proxmox.Descente.__new__(deep_proxmox.Descente)
        self.d.dry_run = False
        self.d.journal = None
        self.d.niveau_courant = 2

    def _descente_qui_lit(self, reponses):
        """`reponses` : [(code, sortie)] rendus dans l'ordre des lectures."""
        faites = []

        def executer(hote, cmd, delai, etiquette=""):
            faites.append(etiquette or cmd[:20])
            return reponses[len(faites) - 1] if reponses else (0, "")

        self.d.executer = executer
        return faites

    def test_an_unreadable_bridge_list_touches_nothing(self):
        faites = self._descente_qui_lit(
            [
                (0, "local-lvm  lvmthin  active  1  1  1  1.00%"),
                (255, ""),  # « ip link show » : échec de transport
            ]
        )
        with contextlib.redirect_stdout(io.StringIO()) as sortie:
            self.assertIsNone(self.d.preparer_parent({"target": "p"}))
        # Rien après la lecture ratée : pas de USED_NETS_CMD, pas de « pont ».
        self.assertEqual(faites, ["pvesm", "ponts"])
        self.assertIn("on ne touche PAS au réseau", sortie.getvalue())

    def test_an_empty_but_successful_read_does_create_the_bridge(self):
        """Le contrôle NÉGATIF. Sans lui, ce garde-fou interdirait la seule
        chose que preparer_parent est là pour faire."""
        faites = self._descente_qui_lit(
            [
                (0, "local-lvm  lvmthin  active  1  1  1  1.00%"),
                (0, ""),  # lu, et il n'y a vraiment aucun pont
                (0, ""),  # USED_NETS_CMD
                (0, "default via 10.0.0.1 dev eth0"),
            ]
            + [(0, "")] * 12
        )
        with contextlib.redirect_stdout(io.StringIO()):
            self.d.preparer_parent({"target": "p"})
        self.assertIn("réseaux", faites)
        self.assertIn("pont", faites)

    def test_an_unreadable_storage_list_is_named_as_such(self):
        faites = self._descente_qui_lit([(255, "")])
        with contextlib.redirect_stdout(io.StringIO()) as sortie:
            self.assertIsNone(self.d.preparer_parent({"target": "p"}))
        self.assertEqual(faites, ["pvesm"])
        texte = sortie.getvalue()
        self.assertIn("a échoué", texte)
        # Et NON « aucun stockage » : ce serait imputer au parent un défaut
        # qu'on n'a pas constaté.
        self.assertNotIn("aucun stockage", texte)


class TestUneVmCreeeEstToujoursNommee(unittest.TestCase):
    """Le VMID ne remontait qu'au RETOUR de creer_enfant.

    Or celle-ci enchaîne six commandes sur le parent. Un échec à la quatrième
    — « qm resize » sur un stockage plein — laissait une VM allumée et un
    disque alloué que le rapport ne nommait nulle part : « --detruire » ne
    pouvait pas la défaire, et il fallait la retrouver par son NOM."""

    def setUp(self):
        sys.path.insert(0, os.path.join(RACINE, "long_test"))
        import deep_proxmox

        self.dp = deep_proxmox
        self.dossier = tempfile.mkdtemp(prefix="longtest-vmid-")
        self.addCleanup(shutil.rmtree, self.dossier, ignore_errors=True)

    def test_a_creation_that_dies_midway_still_names_the_vm(self):
        niveaux = [{"niveau": n, "vcpu": 2, "ram": 4096, "disque": 25} for n in (1, 2)]
        chemin = os.path.join(self.dossier, "rapport.json")
        d = self.dp.Descente(
            {"demandee": 2, "atteignable": 2, "niveaux": niveaux},
            None,
            False,
            chemin,
        )
        d.creer_etage1 = lambda res: "deep-pve-1"
        # L'UUID se lit par virsh : sans ce bouchon, un poste qui porte un
        # domaine de ce nom glisserait son UUID réel dans le rapport.
        d.uuid_libvirt = lambda nom: "UUID-ESSAI"
        d.preparer_parent = lambda parent: (
            "local-lvm",
            "vmbr1",
            {},
            "1.1.1.1",
        )
        d.ecrire_alias = lambda *a, **k: None
        d.attendre_ssh = lambda cible, delai, parent=None: 1
        d.installer = lambda cible: True
        d.redemarrer_et_verifier = lambda cible, parent=None, nom="": True
        d.remettre_debout = lambda cible: True
        d.preparer_systeme = lambda cible: True
        d.controler = lambda cible: True

        # La création note son VMID, puis MEURT — comme « qm resize » sur un
        # stockage plein.
        def creer_enfant(parent, niveau, res, prep, noter=None):
            noter(142)
            return None, None

        d.creer_enfant = creer_enfant
        with contextlib.redirect_stdout(io.StringIO()):
            d.parcourir()
        with open(chemin, encoding="utf-8") as fh:
            rapport = json.load(fh)
        self.assertEqual(
            self.dp.a_defaire(rapport, self.dp.NOM_BASE),
            [(2, "deep-pve-1", "142", self.dp.nom_etage(2))],
        )

    def test_the_vmid_is_announced_before_the_creating_commands(self):
        """Par l'ORDRE, pas par le résultat : noter après la première commande
        laisserait déjà passer un « qm create » réussi suivi d'un échec."""
        import inspect

        src = inspect.getsource(self.dp.Descente.creer_enfant)
        i_noter = src.index("noter(vmid)")
        i_boucle = src.index("for cmd in [pve.image_fetch_cmd")
        self.assertLess(i_noter, i_boucle)


class TestNePasAttendreUneMaisonDisparue(unittest.TestCase):
    """L'étage 1 a redémarré pendant l'installation de l'étage 4, éteignant
    les étages 2, 3 et 4 d'un coup.

    La descente a attendu son délai entier — quarante minutes — un ssh qui ne
    pouvait plus aboutir, puis a conclu « jamais joignable en ssh ». Le
    diagnostic était faux : la machine n'était pas lente, sa MAISON n'existait
    plus."""

    def setUp(self):
        sys.path.insert(0, os.path.join(RACINE, "long_test"))
        import deep_proxmox

        self.dp = deep_proxmox
        self.vrai_run = deep_proxmox.pve.run
        self.addCleanup(setattr, deep_proxmox.pve, "run", self.vrai_run)
        self.d = deep_proxmox.Descente.__new__(deep_proxmox.Descente)
        self.d.dry_run = False
        self.d.journal = None

    def _cibles(self):
        return (
            {"target": "enfant", "sudo": "sudo ", "jump": ""},
            {"target": "parent", "sudo": "sudo ", "jump": ""},
        )

    def test_it_gives_up_as_soon_as_the_parent_stops_answering(self):
        appels = []

        def faux(hote, cmd, timeout=None):
            appels.append(hote["target"])
            # Une borne DURE : si le garde-fou disparaissait, la boucle
            # sonderait l'enfant jusqu'à l'expiration du délai. On la fait
            # éclater au troisième tour plutôt que de laisser le test tourner
            # — et ce test-ci doit échouer vite quand le code régresse.
            if appels.count("enfant") > 2:
                raise AssertionError(f"sondé sans fin : {appels[:6]}")
            return 255, ""

        self.dp.pve.run = faux
        enfant, parent = self._cibles()
        vrai_sleep = time.sleep
        time.sleep = lambda _s: None
        self.addCleanup(setattr, time, "sleep", vrai_sleep)
        with contextlib.redirect_stdout(io.StringIO()) as sortie:
            res = self.d.attendre_ssh(enfant, 45, parent)
        self.assertIsNone(res)
        # DEUX sondes, et c'est tout : l'enfant, puis sa maison. Sans le
        # garde-fou la liste comptait autant d'« enfant » que le délai le
        # permet, et la descente attendait pour rien.
        self.assertEqual(appels, ["enfant", "parent"])
        self.assertIn("ne répond plus", sortie.getvalue())

    def test_a_slow_child_with_a_living_parent_is_still_waited_for(self):
        """Le contrôle NÉGATIF : un étage lent n'est pas un étage mort. Sans
        lui, ce garde-fou abandonnerait toute descente profonde."""
        etat = {"tours": 0}

        def faux(hote, cmd, timeout=None):
            if hote["target"] == "parent":
                return 0, ""  # la maison tient
            etat["tours"] += 1
            return (0, "") if etat["tours"] >= 3 else (255, "")

        self.dp.pve.run = faux
        self.dp.time = time  # même horloge
        enfant, parent = self._cibles()
        vrai_sleep = time.sleep
        time.sleep = lambda _s: None
        self.addCleanup(setattr, time, "sleep", vrai_sleep)
        with contextlib.redirect_stdout(io.StringIO()):
            res = self.d.attendre_ssh(enfant, 3600, parent)
        self.assertIsNotNone(res)
        self.assertEqual(etat["tours"], 3)

    def test_without_a_parent_the_behaviour_is_unchanged(self):
        # L'étage 1 n'a pas de parent : il tourne sur du métal.
        self.dp.pve.run = lambda hote, cmd, timeout=None: (0, "")
        enfant, _ = self._cibles()
        with contextlib.redirect_stdout(io.StringIO()):
            self.assertEqual(self.d.attendre_ssh(enfant, 60), 0)


class TestLeMenuDesDeuxTests(unittest.TestCase):
    """La liste des choix et le dispatch sont couplés PAR POSITION, sans
    garde : ajouter une entrée sans son branchement donne un menu qui affiche
    une option et répond « commande inconnue »."""

    def setUp(self):
        sys.argv = ["todo.py"]
        from script.todo.todo import TODO

        self.todo = TODO.__new__(TODO)

    def test_every_listed_choice_has_a_branch(self):
        """fill_help_info numérote à partir de 1 : le choix n° i doit être
        traité, sinon le menu affiche une option et répond « commande
        inconnue »."""
        import inspect

        src = inspect.getsource(self.todo.prompt_execute_longtest)
        entrees = src.count('"prompt_description"')
        self.assertGreaterEqual(entrees, 5, "le menu a perdu des entrées")
        for i in range(1, entrees + 1):
            self.assertIn(f'"{i}"', src, f"le choix {i} est affiché mais pas traité")
        # Et rien au-delà : un branchement sans entrée est un choix caché.
        self.assertNotIn(f'"{entrees + 1}"', src)

    def test_both_stacks_are_offered(self):
        import inspect

        src = inspect.getsource(self.todo.prompt_execute_longtest)
        self.assertIn("deep_proxmox.py", src)
        self.assertIn("deep_qemu.py", src)

    def test_undoing_asks_each_stack_separately(self):
        """Chacun ne connaît que ses rapports : lancer les trois ne peut pas
        faire détruire à l'un ce que l'autre a créé."""
        import inspect

        from script.todo.longtest_menu import SCRIPTS_DEFAISABLES

        src = inspect.getsource(self.todo._longtest_defaire)
        self.assertIn("SCRIPTS_DEFAISABLES", src)
        for script in ("deep_proxmox.py", "deep_qemu.py", "install_nixos.py"):
            with self.subTest(script=script):
                self.assertIn(script, SCRIPTS_DEFAISABLES)
        # À BLANC d'abord, toujours : un choix d'une touche ne doit pas mener
        # droit à « qm destroy --purge ».
        self.assertLess(src.index("--detruire --dry-run"), src.index('"--detruire"'))

    def test_the_two_copies_of_the_list_agree(self):
        """Le verrou (long_test/descente.py) et le défaire (le menu) portent
        chacun la liste des tests longs, faute de pouvoir la partager : le
        menu lance ces scripts en sous-processus et n'importe jamais
        long_test/ à son chargement, parce qu'un test long traîne avec lui
        le module Proxmox. Il ne charge un test long qu'à l'appel, pour le
        catalogue d'une question, et la liste du défaire ne doit coûter aucun
        chargement.

        L'égalité, dans les deux sens, et chacun de ses sens couvre une
        panne : un test long absent du VERROU laisse une autre descente
        détruire ses machines pendant qu'il tourne ; absent du DÉFAIRE, il
        laisse ses VM derrière lui, sans rien pour les reprendre."""
        from script.todo.longtest_menu import (
            SCRIPTS_DEFAISABLES,
            SCRIPTS_DESCENTE,
        )

        self.assertEqual(set(moteur.SCRIPTS), set(SCRIPTS_DESCENTE))
        self.assertLessEqual(set(SCRIPTS_DESCENTE), set(SCRIPTS_DEFAISABLES))
        self.assertIn("install_nixos.py", moteur.SCRIPTS)

    def test_the_call_infra_question_counts_its_vms(self):
        """Le test de l'infrastructure d'appel crée une VM par course :
        son avertissement en dit le nombre et nomme chaque scénario, et
        l'option qui ne lance qu'un moteur, dans les deux langues."""
        from script.todo import todo_i18n

        avertissement, _q = self.todo._longtest_question("", "call_infra.py")
        textes = todo_i18n.TRANSLATIONS[avertissement]
        for langue, nombre in (("en", "nine VMs"), ("fr", "neuf VM")):
            with self.subTest(langue=langue):
                texte = textes[langue]
                self.assertIn(nombre, texte)
                for mot in (
                    "Docker",
                    "Podman",
                    "migration",
                    "conteneur",
                    "--moteur",
                ):
                    self.assertIn(mot, texte)

    def test_the_host_options_are_built_from_the_host_dict(self):
        self.assertEqual(
            self.todo._longtest_args_hote({"target": "pve9", "jump": ""}),
            " --hote pve9",
        )
        self.assertEqual(
            self.todo._longtest_args_hote({"target": "vm", "jump": "porte"}),
            " --hote vm --jump porte",
        )

    def test_a_fresh_vm_is_the_default_answer(self):
        """Toute réponse hors plage retombe sur l'option 1 : le menu ne doit
        jamais partir d'un hôte qu'on n'a pas désigné."""
        import builtins

        vrai = builtins.input
        self.addCleanup(setattr, builtins, "input", vrai)
        self.todo._pve_host = lambda ask=True: None
        for reponse in ("", "1", "n'importe quoi", "9"):
            with self.subTest(reponse=reponse):
                builtins.input = lambda _p="", r=reponse: r
                with contextlib.redirect_stdout(io.StringIO()):
                    self.assertEqual(self.todo._longtest_depart("deep_proxmox.py"), "")

    def test_the_known_host_is_offered_without_being_searched(self):
        import builtins

        vrai = builtins.input
        self.addCleanup(setattr, builtins, "input", vrai)
        demande = []
        self.todo._pve_host = lambda ask=True: (
            demande.append(ask)
            or {
                "target": "root@10.0.0.5",
                "jump": "",
                "version": "9.2.11",
            }
        )
        builtins.input = lambda _p="": "2"
        with contextlib.redirect_stdout(io.StringIO()) as sortie:
            args = self.todo._longtest_depart("deep_proxmox.py")
        self.assertEqual(args, " --hote root@10.0.0.5")
        # Sans rien demander : c'est tout l'intérêt de _pve_host(ask=False).
        self.assertEqual(demande, [False])
        self.assertIn("9.2.11", sortie.getvalue())

    def test_a_qemu_descent_does_not_ask_for_a_proxmox(self):
        """Le sélecteur Proxmox VÉRIFIE « pveversion » : le proposer pour une
        descente QEMU refuserait un hôte libvirt parfaitement bon."""
        import builtins

        vrai = builtins.input
        self.addCleanup(setattr, builtins, "input", vrai)
        reponses = iter(["3", "erplibre@10.0.0.7", ""])
        builtins.input = lambda _p="": next(reponses)
        self.todo._pve_pick_host = lambda: self.fail("sélecteur Proxmox appelé")
        with contextlib.redirect_stdout(io.StringIO()):
            args = self.todo._longtest_depart("deep_qemu.py")
        self.assertEqual(args, " --hote erplibre@10.0.0.7")


class TestAucuneEtapeNeRepondNone(unittest.TestCase):
    """Une étape qui rend None dit « non » à l'appelant, sans dire pourquoi.

    Une étape coupée sur le « return False » de sa boucle, sans son
    « return True » final, rend None : la descente affiche « ✗ étage 1
    systeme » sans une ligne de cause, et l'essai à blanc ne peut pas le voir,
    puisqu'il sort avant. Chaque crochet de chaque pile est donc vérifié ici."""

    CROCHETS = (
        "preparer_parent",
        "creer_enfant",
        "installer",
        "noyau_convient",
        "remettre_debout",
        "controler",
        "preparer_systeme",
        "redemarrer_et_verifier",
    )

    def test_no_step_can_fall_through_to_none(self):
        """Par l'AST, sur les trois fichiers : le dernier énoncé du corps d'une
        étape doit être un return ou un raise, jamais une boucle ou un if dont
        on peut sortir."""
        import ast

        chutes = []
        for chemin in (
            "long_test/descente.py",
            "long_test/deep_proxmox.py",
            "long_test/deep_qemu.py",
        ):
            arbre = ast.parse(
                open(os.path.join(RACINE, chemin), encoding="utf-8").read()
            )
            for noeud in ast.walk(arbre):
                if isinstance(noeud, ast.FunctionDef) and noeud.name in self.CROCHETS:
                    dernier = noeud.body[-1]
                    if isinstance(dernier, (ast.For, ast.While, ast.If, ast.Try)):
                        chutes.append(f"{chemin}:{noeud.lineno} {noeud.name}")
        self.assertEqual(chutes, [])

    def test_the_real_path_of_preparer_systeme_answers_true(self):
        """Éprouvé sur le vrai chemin, pas seulement à blanc : c'est l'essai à
        blanc qui masquait le défaut, en sortant avant."""
        d = moteur.Descente.__new__(moteur.Descente)
        d.dry_run = False
        d.journal = None
        d.niveau_courant = 1
        d.executer = lambda h, c, delai, etiquette="", **k: (0, "OK")
        vrai = moteur.pve.run
        moteur.pve.run = lambda h, r, t=120: (0, "10.0.0.2 22 10.0.0.1 22")
        self.addCleanup(setattr, moteur.pve, "run", vrai)
        with contextlib.redirect_stdout(io.StringIO()):
            self.assertIs(d.preparer_systeme({"target": "h"}), True)

    def test_a_failing_repair_answers_false_and_says_which(self):
        d = moteur.Descente.__new__(moteur.Descente)
        d.dry_run = False
        d.journal = None
        d.niveau_courant = 1
        d.executer = lambda h, c, delai, etiquette="", **k: (0, "hosts-KO")
        vrai = moteur.pve.run
        moteur.pve.run = lambda h, r, t=120: (0, "10.0.0.2 22 10.0.0.1 22")
        self.addCleanup(setattr, moteur.pve, "run", vrai)
        with contextlib.redirect_stdout(io.StringIO()) as sortie:
            self.assertIs(d.preparer_systeme({"target": "h"}), False)
        # Et il DIT laquelle : un « ✗ » sans cause envoie chercher partout.
        self.assertIn("gel cloud-init", sortie.getvalue())

    def test_an_unknown_access_address_is_named(self):
        d = moteur.Descente.__new__(moteur.Descente)
        d.dry_run = False
        d.journal = None
        d.niveau_courant = 1
        vrai = moteur.pve.run
        moteur.pve.run = lambda h, r, t=120: (0, "")
        self.addCleanup(setattr, moteur.pve, "run", vrai)
        with contextlib.redirect_stdout(io.StringIO()) as sortie:
            self.assertFalse(d.preparer_systeme({"target": "h"}))
        self.assertIn("adresse d'accès inconnue", sortie.getvalue())


class TestPartirDunHoteExistant(unittest.TestCase):
    """Créer une VM de tête pour héberger un hyperviseur qu'on possède déjà
    coûte cinq minutes ET un étage d'imbrication — donc de la lenteur."""

    def test_the_remote_capacity_is_read_as_the_machine_writes_it(self):
        # Sortie RÉELLE, prise sur un hôte du parc.
        vrai = "COEURS=8\nMEM=MemAvailable:    7056288 kB\nDISQUE=   7G\n"
        self.assertEqual(moteur.parse_capacite(vrai), (8, 6890, 7))

    def test_a_missing_line_reads_as_zero_not_as_a_guess(self):
        """Un plan dimensionné sur une capacité SUPPOSÉE annoncerait des
        étages qui ne tiennent pas."""
        self.assertEqual(moteur.parse_capacite(""), (0, 0, 0))
        self.assertEqual(moteur.parse_capacite("COEURS=4\n"), (4, 0, 0))

    def test_the_capacity_probe_is_written_for_dash(self):
        for interdit in ("[[", "pipefail", "$("):
            self.assertNotIn(interdit, moteur.CAPACITE_CMD, interdit)

    def test_sudo_is_deduced_not_assumed(self):
        """Sur un hôte joint en root, préfixer de « sudo » échoue là où
        l'image n'en a pas ; en utilisateur, ne pas le mettre échoue
        partout."""
        reponses = {}
        moteur.pve.run = lambda h, r, t=120: reponses.get(r, (0, ""))
        self.addCleanup(setattr, moteur.pve, "run", moteur.pve.run)
        vrai = moteur.pve.run

        reponses["id -u"] = (0, "0\n")
        self.assertEqual(moteur.joindre_racine("h")["sudo"], "")
        reponses["id -u"] = (0, "1000\n")
        self.assertEqual(moteur.joindre_racine("h")["sudo"], "sudo ")
        moteur.pve.run = vrai

    def test_an_unreachable_root_is_refused_not_guessed(self):
        vrai = moteur.pve.run
        moteur.pve.run = lambda h, r, t=120: (255, "")
        self.addCleanup(setattr, moteur.pve, "run", vrai)
        with contextlib.redirect_stdout(io.StringIO()) as sortie:
            self.assertIsNone(moteur.joindre_racine("nulle-part"))
        self.assertIn("injoignable", sortie.getvalue())

    def test_the_delays_count_the_absolute_depth(self):
        """Un enfant de niveau 1 posé dans une racine DÉJÀ au troisième étage
        est en réalité au quatrième. Sans cela il héritait des délais du
        premier : quatre fois trop courts."""
        d = moteur.Descente.__new__(moteur.Descente)
        d.niveau_courant = 1
        d.profondeur_racine = 0
        seul = d.delai("ssh")
        d.profondeur_racine = 3
        self.assertEqual(d.delai("ssh"), seul * 16)

    def test_a_borrowed_root_is_never_a_level_that_was_reached(self):
        """L'y compter décalerait de un le total ET le code de sortie."""
        d = moteur.Descente.__new__(moteur.Descente)
        d.plan = {"demandee": 2, "atteignable": 2}
        d.etages = [{"niveau": 1, "ok": True}]
        d.dry_run = False
        d.OUTIL = "deep_proxmox"
        d.racine = {"target": "mon-proxmox"}
        d.profondeur_racine = 2
        etat = d._etat(interrompu=False)
        self.assertEqual(etat["atteinte"], 1)
        self.assertEqual(len(etat["etages"]), 1)
        # Elle est dite, mais à part — et jamais « cree ».
        self.assertEqual(etat["racine"]["alias"], "mon-proxmox")
        self.assertEqual(etat["racine"]["profondeur"], 2)
        self.assertFalse(etat["racine"]["cree"])

    def test_without_a_root_the_report_says_so(self):
        d = moteur.Descente.__new__(moteur.Descente)
        d.plan = {"demandee": 1, "atteignable": 1}
        d.etages = []
        d.dry_run = False
        d.OUTIL = "deep_proxmox"
        self.assertIsNone(d._etat(interrompu=False)["racine"])

    def test_the_first_level_is_local_only_without_a_root(self):
        """Avec une racine, TOUS les étages sont des enfants — le premier
        compris. Sans elle, le premier est une VM créée en local."""
        import inspect

        src = inspect.getsource(moteur.Descente.parcourir)
        self.assertIn("if parent is None:", src)
        self.assertNotIn("if niveau == 1:", src)


class TestDeuxPilesNeSeMelangentPas(unittest.TestCase):
    """Le dossier des rapports et le motif « *.json » sont PARTAGÉS.

    Depuis qu'il y a deux tests longs, « deep_qemu --detruire » prendrait le
    rapport le plus récent — pouvant être celui d'une descente Proxmox — et
    lancerait « virsh undefine » d'après des VMID de Proxmox."""

    def setUp(self):
        self.maison = tempfile.mkdtemp(prefix="longtest-piles-")
        self.dossier = os.path.join(self.maison, ".erplibre/longtest")
        os.makedirs(self.dossier)
        self._vrai = os.environ.get("HOME")
        os.environ["HOME"] = self.maison
        self.addCleanup(shutil.rmtree, self.maison, ignore_errors=True)

    def tearDown(self):
        if self._vrai is not None:
            os.environ["HOME"] = self._vrai

    def _ecrire(self, nom, rapport):
        with open(os.path.join(self.dossier, nom), "w", encoding="utf-8") as fh:
            json.dump(rapport, fh)

    def _etage(self):
        return [{"niveau": 2, "identite": "102", "parent_alias": "a"}]

    def test_each_tool_only_sees_its_own_reports(self):
        self._ecrire(
            "deep-pve-20260101-000000.json",
            {
                "dry_run": False,
                "outil": "deep_proxmox",
                "etages": self._etage(),
            },
        )
        self._ecrire(
            "deep-qemu-20260102-000000.json",
            {"dry_run": False, "outil": "deep_qemu", "etages": self._etage()},
        )
        with contextlib.redirect_stdout(io.StringIO()):
            pve = moteur.dernier_rapport("deep_proxmox", "deep-pve")
            qemu = moteur.dernier_rapport("deep_qemu", "deep-qemu")
        self.assertTrue(pve["fichier"].endswith("deep-pve-20260101-000000.json"))
        self.assertTrue(qemu["fichier"].endswith("deep-qemu-20260102-000000.json"))

    def test_an_older_report_without_a_tool_is_placed_by_its_filename(self):
        """Les rapports écrits avant que ce champ existe n'ont pas d'outil.
        Les refuser les rendrait indéfaisables ; les accepter sans regarder
        ramènerait le danger. Le nom de fichier tranche."""
        self._ecrire(
            "deep-pve-20260101-000000.json",
            {"dry_run": False, "etages": self._etage()},
        )
        with contextlib.redirect_stdout(io.StringIO()):
            self.assertTrue(moteur.dernier_rapport("deep_proxmox", "deep-pve"))
            self.assertFalse(moteur.dernier_rapport("deep_qemu", "deep-qemu"))

    def test_a_report_is_never_handed_to_the_wrong_tool(self):
        self._ecrire(
            "deep-pve-20260103-000000.json",
            {
                "dry_run": False,
                "outil": "deep_proxmox",
                "etages": self._etage(),
            },
        )
        with contextlib.redirect_stdout(io.StringIO()):
            self.assertFalse(moteur.dernier_rapport("deep_qemu", "deep-qemu"))

    def test_the_lock_looks_for_every_descent_script(self):
        """Deux descentes de piles différentes se disputent la RAM, le disque
        et ~/.ssh/config aussi sûrement que deux de la même."""
        for script in moteur.SCRIPTS:
            with self.subTest(script=script):
                self.assertTrue(moteur._execute_un_script(["python3", f"a/{script}"]))
        self.assertIn("deep_proxmox.py", moteur.SCRIPTS)
        self.assertIn("deep_qemu.py", moteur.SCRIPTS)


class TestNeDetruirePasCeQuOnNaPasCree(unittest.TestCase):
    """Un étage marqué « cree: False » n'est ni détruit ni désaliasé.

    « cree » est le seul champ qui dise qu'une machine est à la descente :
    a_defaire, detruire_etage1 et retirer_alias le lisent, et non la
    présence des clés qu'une descente écrit. Ces tests éprouvent chaque
    fonction en unitaire ; une racine empruntée réelle (--hote) est portée
    par rapport["racine"], hors des étages, et c'est
    TestDefaireUneDescentePartieDUnHote qui la défait de bout en bout."""

    def setUp(self):
        sys.path.insert(0, os.path.join(RACINE, "long_test"))
        import deep_proxmox

        self.dp = deep_proxmox

    def test_a_borrowed_level_is_never_in_the_destroy_list(self):
        rapport = {
            "etages": [
                {
                    "niveau": 1,
                    "identite": "9",
                    "parent_alias": "x",
                    "cree": False,
                },
                {
                    "niveau": 2,
                    "identite": "102",
                    "parent_alias": "a",
                    "cree": True,
                },
            ]
        }
        niveaux = [n for n, _p, _i, _nom in moteur.a_defaire(rapport, "deep-pve")]
        self.assertEqual(niveaux, [2])

    def test_a_level_one_not_created_is_not_undefined_by_name(self):
        """Sans UUID ni « cree », detruire_etage1 ne touche à rien : le repli
        par le nom effacerait un homonyme, disques compris."""
        lances = []

        def faux(argv, **kw):
            import types

            lances.append(" ".join(argv))
            return types.SimpleNamespace(returncode=0, stdout="", stderr="")

        vrai = moteur.subprocess.run
        moteur.subprocess.run = faux
        self.addCleanup(setattr, moteur.subprocess, "run", vrai)
        with contextlib.redirect_stdout(io.StringIO()) as sortie:
            res = moteur.detruire_etage1(None, "machine-a-moi", cree=False)
        self.assertTrue(res)
        self.assertIn("pas créé par cette descente", sortie.getvalue())
        self.assertFalse(
            [c for c in lances if "undefine" in c or "destroy" in c], lances
        )

    def test_an_entry_marked_not_created_keeps_its_alias(self):
        """retirer_alias ne retire que les alias des étages créés : l'entrée
        ssh d'une machine qui n'est pas à la descente reste à l'utilisateur."""
        vus = {}
        import script.todo.todo as module_todo

        vrai = module_todo.TODO._write_ssh_config_entry
        module_todo.TODO._write_ssh_config_entry = lambda self, host, user, ip, **kw: (
            vus.update(drop=kw.get("also_drop"))
        )
        self.addCleanup(setattr, module_todo.TODO, "_write_ssh_config_entry", vrai)
        with contextlib.redirect_stdout(io.StringIO()):
            moteur.retirer_alias(
                {
                    "etages": [
                        {"niveau": 1, "alias": "mon-proxmox", "cree": False},
                        {"niveau": 2, "alias": "mon-proxmox+deep-pve-2"},
                    ]
                },
                nom_base="deep-pve",
            )
        self.assertEqual(vus["drop"], ("mon-proxmox+deep-pve-2",))

    def test_destroying_the_level_one_requires_a_name(self):
        """« virsh undefine --remove-all-storage » ne devine pas sa cible. Le
        repli nom_etage(1) désignait la machine numéro 1 de la pile, quelle
        que soit celle dont parlait le rapport."""
        import inspect

        signature = inspect.signature(moteur.detruire_etage1)
        self.assertIs(signature.parameters["nom"].default, inspect.Parameter.empty)


class TestLeDecompteDeLaDestruction(unittest.TestCase):
    """« if not detruire_etage1(…) : faits -= 1 » — un succès de l'étage 1
    n'ajoutait RIEN, alors que le total est len(liste) + 1.

    Le décompte était décalé de un dans TOUS les cas : une destruction
    complète annonçait « il reste des machines » et sortait 1. Le seul
    avertissement censé prévenir qu'un disque de plusieurs dizaines de Go
    reste alloué s'affichait toujours — on apprend à ne plus le lire."""

    def setUp(self):
        sys.path.insert(0, os.path.join(RACINE, "long_test"))
        import deep_proxmox

        self.dp = deep_proxmox
        # Pris ET rendus sur le MOTEUR. La première version les prenait sur
        # deep_proxmox et les rendait là aussi, alors qu'elle les posait sur
        # descente : les bouchons fuyaient sur tous les tests suivants, qui
        # inspectaient une lambda au lieu de la vraie fonction.
        self._vrais = {
            nom: getattr(moteur, nom)
            for nom in (
                "autre_descente",
                "dernier_rapport",
                "detruire_etage1",
                "etat_racine",
                "retirer_alias",
                "marquer_defait",
            )
        }
        self._vraie_detruire_une = self.dp.FAMILLE.detruire_une
        self.addCleanup(
            setattr, self.dp.FAMILLE, "detruire_une", self._vraie_detruire_une
        )
        moteur.autre_descente = lambda: []
        moteur.retirer_alias = lambda *a, **k: None
        # La racine se lit par virsh avant tout défaire : sa lecture répond
        # « nôtre » sans lancer de processus, l'hôte n'est pas interrogé.
        moteur.etat_racine = lambda *a, **k: "nôtre"
        # Le rapport n'existe pas sur le disque : sa marque « défait » non plus.
        moteur.marquer_defait = lambda chemin: True
        moteur.dernier_rapport = lambda outil="", prefixe="": {
            "fichier": "/x.json",
            "etages": [
                {"niveau": 3, "vmid": 103, "parent_alias": "a+b"},
                {"niveau": 2, "vmid": 102, "parent_alias": "a"},
            ],
        }
        self._entree = (
            __builtins__["input"]
            if isinstance(__builtins__, dict)
            else __builtins__.input
        )

    def tearDown(self):
        for nom, vrai in self._vrais.items():
            setattr(moteur, nom, vrai)
        import builtins

        builtins.input = self._entree

    def _lancer(self, etage1_ok, une=True):
        import builtins

        builtins.input = lambda _prompt="": "OUI"
        self.dp.FAMILLE.detruire_une = lambda *a, **k: une
        moteur.detruire_etage1 = lambda *a, **k: etage1_ok
        with contextlib.redirect_stdout(io.StringIO()) as sortie:
            code = self.dp.detruire(self.dp.FAMILLE, None, dry_run=False)
        return code, sortie.getvalue()

    def test_a_complete_destruction_reports_success(self):
        code, texte = self._lancer(etage1_ok=True)
        self.assertEqual(code, 0)
        self.assertIn("3 / 3", texte)
        self.assertNotIn("⚠", texte)

    def test_unreachable_levels_go_with_the_root_disk(self):
        """Des étages injoignables — leur parent est éteint — vivent dans le
        disque de l'étage 1, que « virsh undefine --remove-all-storage »
        efface. Défaite en local, la racine les emporte : ils comptent
        défaits, et les annoncer debout serait un avertissement faux."""
        self.dp.FAMILLE.detruire_une = lambda *a, **k: False
        code, texte = self._lancer(etage1_ok=True, une=False)
        self.assertEqual(code, 0)
        self.assertIn("3 / 3", texte)
        self.assertIn("emporté(s) avec le disque de l'étage 1", texte)

    def test_a_surviving_level_one_is_the_only_real_warning(self):
        # Là, et là seulement, quelque chose vit encore : le disque est
        # debout, et tout ce qu'il contient avec lui.
        code, texte = self._lancer(etage1_ok=False)
        self.assertEqual(code, 1)
        self.assertIn("l'étage 1 est DEBOUT", texte)

    def test_the_ssh_aliases_of_a_destroyed_descent_are_removed(self):
        """Elles survivaient aux machines : des entrées mortes dont le
        ProxyJump désigne un hôte qui n'existe plus."""
        retires = []
        moteur.retirer_alias = lambda rapport, journal=None, nom_base="": (
            retires.append([e.get("alias") for e in rapport["etages"]])
        )
        self._lancer(etage1_ok=True)
        self.assertEqual(len(retires), 1)

    def test_the_aliases_are_computed_when_the_report_lacks_them(self):
        """Un étage abandonné avant l'écriture de son alias en a tout de même
        un : il est déterminé par (niveau, alias du parent)."""
        vus = {}
        import script.todo.todo as module_todo

        vrai = module_todo.TODO._write_ssh_config_entry

        def espion(self, host, user, ip, **kw):
            vus["drop"] = kw.get("also_drop")

        module_todo.TODO._write_ssh_config_entry = espion
        self.addCleanup(setattr, module_todo.TODO, "_write_ssh_config_entry", vrai)
        with contextlib.redirect_stdout(io.StringIO()):
            # La VRAIE fonction : setUp en a posé un bouchon pour les autres
            # tests de cette classe.
            self._vrais["retirer_alias"](
                nom_base=self.dp.NOM_BASE,
                rapport={
                    "etages": [
                        {"niveau": 1, "alias": "deep-pve-1"},
                        {"niveau": 2, "parent_alias": "deep-pve-1"},
                    ]
                },
            )
        self.assertEqual(
            vus["drop"],
            ("deep-pve-1", self.dp.alias_etage(2, "deep-pve-1")),
        )


class TestDetruireChaqueEtage1(unittest.TestCase):
    """detruire défait CHAQUE machine de niveau 1 que le rapport nomme.

    Un test long qui crée une VM par système en laisse plusieurs au rapport,
    gardées par --garder ou laissées par un arrêt en route : chacune est une
    racine, identifiée par son UUID, et une seule confirmation les couvre
    toutes. Un rapport deep_* n'en porte qu'une, défaite seule et sous le nom
    que le rapport lui donne.
    """

    ALPHA = {
        "niveau": 1,
        "nom": "essai-sd-alpha",
        "uuid": "uuid-alpha",
        "alias": "essai-sd-alpha",
        "cree": True,
    }
    BETA = {
        "niveau": 1,
        "nom": "essai-sd-beta",
        "uuid": "uuid-beta",
        "alias": "essai-sd-beta",
        "cree": True,
    }
    IMBRIQUE = {
        "niveau": 2,
        "identite": "uuid-imbrique",
        "parent_alias": "essai-sd-alpha",
        "nom": "essai-sd-2",
    }

    def setUp(self):
        import builtins

        # Tout bouchon est posé sur le MOTEUR et rendu par addCleanup : un
        # bouchon qui fuit fausse les classes suivantes, qui inspectent la
        # vraie fonction.
        for nom in (
            "autre_descente",
            "dernier_rapport",
            "detruire_etage1",
            "etat_racine",
            "retirer_alias",
        ):
            self.addCleanup(setattr, moteur, nom, getattr(moteur, nom))
        self.addCleanup(setattr, builtins, "input", builtins.input)
        self.addCleanup(setattr, moteur.subprocess, "run", moteur.subprocess.run)
        # Le staticmethod lui-même, pas la fonction qu'il enveloppe.
        self.addCleanup(
            setattr,
            moteur.Descente,
            "uuid_libvirt",
            moteur.Descente.__dict__["uuid_libvirt"],
        )
        moteur.autre_descente = lambda: []
        moteur.retirer_alias = lambda *a, **k: None
        self.questions = []
        builtins.input = lambda prompt="": self.questions.append(prompt) or "OUI"
        self.imbriques = []
        self.famille = moteur.Famille(
            "essai_multi",
            "essai-sd",
            lambda parent, identite, nom, journal: self.imbriques.append(nom) or True,
        )

    def _rapport(self, *etages):
        moteur.dernier_rapport = lambda outil="", prefixe="": {
            "fichier": "/essai.json",
            "outil": "essai_multi",
            "etages": list(etages),
        }

    def _espionner_etage1(self, debout=()):
        """Remplace detruire_etage1 et la lecture préalable des racines
        (etat_racine, qui répond « nôtre » sans lancer virsh) ; rend la
        liste (nom, attendu, cree).

        Les tests qui mènent la VRAIE detruire_etage1 n'y passent pas :
        ils bouchonnent subprocess.run, et etat_racine lit ce bouchon."""
        appels = []
        moteur.etat_racine = lambda *a, **k: "nôtre"

        def espion(journal, nom, dry_run=False, attendu=None, cree=True):
            appels.append((nom, attendu, cree))
            return nom not in debout

        moteur.detruire_etage1 = espion
        return appels

    def _lancer(self, dry_run=False, avant=None):
        with contextlib.redirect_stdout(io.StringIO()) as sortie:
            code = moteur.detruire(
                self.famille, None, dry_run=dry_run, avant=avant
            )
        return code, sortie.getvalue()

    def test_the_caller_undoes_its_own_after_the_yes_before_any_vm(self):
        self._rapport(self.ALPHA)
        appels = self._espionner_etage1()
        vu = []
        code, _ = self._lancer(
            avant=lambda a_blanc: vu.append(
                (a_blanc, len(self.questions), len(appels))
            )
        )
        self.assertEqual(code, 0)
        # Après l'unique confirmation, avant la première VM.
        self.assertEqual(vu, [(False, 1, 0)])

    def test_a_refused_confirmation_lets_the_caller_undo_nothing(self):
        self._rapport(self.ALPHA)
        self._espionner_etage1()
        import builtins

        builtins.input = lambda prompt="": "non"
        vu = []
        code, _ = self._lancer(avant=vu.append)
        self.assertEqual(code, 1)
        self.assertEqual(vu, [])

    def test_a_running_descent_lets_the_caller_undo_nothing(self):
        self._rapport(self.ALPHA)
        self._espionner_etage1()
        moteur.autre_descente = lambda: [4242]
        vu = []
        code, _ = self._lancer(avant=vu.append)
        self.assertEqual(code, 1)
        self.assertEqual(vu, [])
        self.assertEqual(self.questions, [])

    def test_a_dry_run_lets_the_caller_list_without_asking(self):
        self._rapport(self.ALPHA)
        appels = self._espionner_etage1()
        vu = []
        code, _ = self._lancer(dry_run=True, avant=vu.append)
        self.assertEqual(code, 0)
        self.assertEqual(vu, [True])
        self.assertEqual(self.questions, [])
        self.assertEqual(appels, [])

    def test_every_level_one_entry_is_destroyed_by_its_uuid(self):
        self._rapport(self.ALPHA, self.BETA)
        appels = self._espionner_etage1()
        code, texte = self._lancer()
        self.assertEqual(
            appels,
            [
                ("essai-sd-alpha", "uuid-alpha", True),
                ("essai-sd-beta", "uuid-beta", True),
            ],
        )
        self.assertEqual(code, 0)
        self.assertIn("2 / 2 défait(s)", texte)
        self.assertEqual(len(self.questions), 1)

    def test_a_surviving_root_is_named_and_the_others_still_go(self):
        self._rapport(self.ALPHA, self.BETA)
        appels = self._espionner_etage1(debout=("essai-sd-alpha",))
        code, texte = self._lancer()
        # L'échec de la première n'arrête pas la seconde.
        self.assertEqual(len(appels), 2)
        self.assertEqual(code, 1)
        self.assertIn("1 / 2 défait(s)", texte)
        self.assertIn("l'étage 1 est DEBOUT", texte)
        self.assertIn("essai-sd-alpha", texte.split("DEBOUT")[1])

    def test_the_dry_run_lists_every_root_and_touches_nothing(self):
        self._rapport(self.ALPHA, self.BETA)
        appels = self._espionner_etage1()
        code, texte = self._lancer(dry_run=True)
        self.assertEqual(code, 0)
        self.assertEqual(appels, [])
        self.assertEqual(self.questions, [])
        self.assertIn("0 VM imbriquée(s) + 2 VM d'étage 1 :", texte)
        self.assertIn("étage  1  essai-sd-alpha (libvirt)", texte)
        self.assertIn("étage  1  essai-sd-beta (libvirt)", texte)

    def test_virsh_undefines_each_root_after_checking_its_uuid(self):
        """La vraie detruire_etage1, virsh bouchonné : chaque racine est
        lue (dominfo, UUID) puis effacée par l'UUID vérifié : son nom a pu
        passer à un autre domaine entre-temps."""
        import types

        lances = []

        def faux(argv, **kw):
            lances.append(list(argv))
            return types.SimpleNamespace(returncode=0, stdout="", stderr="")

        moteur.subprocess.run = faux
        moteur.Descente.uuid_libvirt = staticmethod(
            lambda nom: {
                "essai-sd-alpha": "uuid-alpha",
                "essai-sd-beta": "uuid-beta",
            }.get(nom, "")
        )
        self._rapport(self.ALPHA, self.BETA)
        with mock.patch.object(moteur.qemu_privilege, "needs_sudo", return_value=False):
            code, texte = self._lancer()
        undefine = ["virsh", "--connect", "qemu:///system", "undefine"]
        effaces = [argv[4] for argv in lances if argv[:4] == undefine]
        self.assertEqual(effaces, ["uuid-alpha", "uuid-beta"])
        self.assertEqual(code, 0)
        self.assertIn("2 / 2 défait(s)", texte)

    def test_a_failed_root_keeps_its_ssh_alias(self):
        self._rapport(self.ALPHA, self.BETA)
        self._espionner_etage1(debout=("essai-sd-alpha",))
        retires = []
        moteur.retirer_alias = lambda rapport, *a, **k: retires.append(
            [e["alias"] for e in rapport["etages"]]
        )
        code, _texte = self._lancer()
        self.assertEqual(code, 1)
        self.assertEqual(retires, [["essai-sd-beta"]])

    def test_a_root_already_gone_does_not_hide_a_live_one(self):
        """Un domaine absent compte défait ; un libvirt muet pour l'autre
        racine la laisse debout, exit 1."""
        import types

        def faux(argv, **kw):
            if "dominfo" in argv:
                if argv[-1] == "essai-sd-alpha":
                    return types.SimpleNamespace(
                        returncode=1,
                        stdout="",
                        stderr="error: failed to get domain 'x'",
                    )
                return types.SimpleNamespace(
                    returncode=1, stdout="", stderr="sudo: a password"
                )
            return types.SimpleNamespace(returncode=0, stdout="", stderr="")

        moteur.subprocess.run = faux
        self._rapport(self.ALPHA, self.BETA)
        code, texte = self._lancer()
        self.assertEqual(code, 1)
        self.assertIn("1 / 2 défait(s)", texte)
        self.assertIn("essai-sd-beta", texte.split("DEBOUT")[1])

    def test_a_single_root_report_is_undone_alone(self):
        """La forme d'un rapport deep_* : un étage imbriqué, une racine."""
        self._rapport(self.IMBRIQUE, self.ALPHA)
        appels = self._espionner_etage1()
        code, texte = self._lancer()
        self.assertEqual(appels, [("essai-sd-alpha", "uuid-alpha", True)])
        self.assertEqual(self.imbriques, ["essai-sd-2"])
        self.assertIn("1 VM imbriquée(s) + l'étage 1 :", texte)
        self.assertIn("2 / 2 défait(s)", texte)
        self.assertEqual(code, 0)

    def test_without_a_level_one_entry_the_root_is_the_base_name(self):
        self._rapport(self.IMBRIQUE)
        appels = self._espionner_etage1()
        code, _texte = self._lancer()
        self.assertEqual(appels, [("essai-sd-1", None, True)])
        self.assertEqual(code, 0)

    def test_a_level_one_marked_not_created_is_passed_as_such(self):
        """racines_du_rapport transmet « cree » à detruire_etage1, qui refuse
        alors le repli par le nom. Aucun outil n'écrit aujourd'hui un étage 1
        non créé ; une racine empruntée (--hote) est dans rapport["racine"]
        et n'atteint jamais detruire_etage1."""
        self._rapport(dict(self.ALPHA, uuid=None, cree=False))
        appels = self._espionner_etage1()
        self._lancer()
        self.assertEqual(appels, [("essai-sd-alpha", None, False)])


class TestLeMenu(unittest.TestCase):
    def test_the_mixin_is_wired_into_TODO(self):
        todo = TODO.__new__(TODO)
        self.assertTrue(hasattr(todo, "prompt_execute_longtest"))

    def test_the_script_is_found_from_the_repository_root(self):
        todo = TODO.__new__(TODO)
        ancien = os.getcwd()
        try:
            os.chdir(RACINE)
            self.assertTrue(todo._longtest_script("deep_proxmox.py"))
            self.assertFalse(todo._longtest_script("nexiste-pas.py"))
        finally:
            os.chdir(ancien)

    def test_the_test_menu_offers_it(self):
        import inspect

        src = inspect.getsource(TODO.prompt_execute_test)
        self.assertIn("prompt_execute_longtest", src)
        self.assertIn("Long tests", src)


class LeCacheDeLEtage1(unittest.TestCase):
    """L'étage 1 est une VM du pont libvirt local, et le cache détourne tout
    ce pont. Ne rien lui passer ne la laisse pas en direct : elle est
    interceptée sans autorité, et chaque téléchargement HTTPS de l'étage —
    l'image, puis le gestionnaire de paquets — échoue sur « self-signed
    certificate in certificate chain »."""

    def setUp(self):
        self.dossier = tempfile.mkdtemp(prefix="descente-ca-")
        self.addCleanup(shutil.rmtree, self.dossier, ignore_errors=True)
        self.addCleanup(setattr, moteur, "CACHE_CA", moteur.CACHE_CA)

    def test_the_authority_is_trusted_when_the_host_has_one(self):
        ca = os.path.join(self.dossier, "ca.crt")
        with open(ca, "w", encoding="utf-8") as fh:
            fh.write("-----BEGIN CERTIFICATE-----\n")
        moteur.CACHE_CA = ca
        self.assertEqual(["--cache-ca", ca], moteur.drapeaux_cache())

    def test_a_host_without_one_asks_for_an_exception(self):
        """L'exception par MAC, et non le silence : sur un hôte sans cache
        elle ne fait rien et le dit, ce qui ne coûte qu'une ligne ; sur un
        hôte qui en porte un, le silence coûte l'étage."""
        moteur.CACHE_CA = os.path.join(self.dossier, "absent.crt")
        self.assertEqual(["--cache-bypass"], moteur.drapeaux_cache())

    def test_the_first_floor_passes_them(self):
        """Les deux piles héritent de creer_etage1 : le drapeau posé là les
        couvre toutes les deux."""
        import inspect

        src = inspect.getsource(moteur.Descente.creer_etage1)
        self.assertIn("argv += drapeaux_cache()", src)

    def test_the_long_tests_share_one_authority(self):
        """Une seconde définition du chemin dériverait en silence, et poser
        la mauvaise autorité échoue comme n'en poser aucune."""
        import sys as _sys

        _sys.path.insert(0, os.path.join(RACINE, "long_test"))
        import qemu_cache

        self.assertEqual(moteur.CACHE_CA, qemu_cache.CA)


# Valeurs inventées : aucun nœud ni rebond de ce nom n'existe.
NOEUD_EMPRUNTE = "noeud-invente-hote"
REBOND = "rebond-invente-hote"
QM_EN_TETE = "      VMID NAME                 STATUS     MEM(MB)    BOOTDISK(GB) PID\n"


def _ligne_qm(vmid, nom):
    return f"{vmid:>10} {nom:<20} running    2048              20.00 4242\n"


class _RapportParLaVraieDescente(unittest.TestCase):
    """Les rapports sont écrits par le VRAI Descente.parcourir, crochets
    bouchonnés, puis défaits par le VRAI detruire.

    Un rapport écrit à la main peut porter une forme que parcourir n'écrit
    jamais ; le défaire se règle alors sur une fiction. Rien ne sort du
    processus : subprocess.run du moteur et pve.run sont remplacés, HOME est
    un dossier jetable, et ~/.ssh/config n'est jamais écrit.
    """

    def setUp(self):
        import builtins

        sys.path.insert(0, os.path.join(RACINE, "long_test"))
        import deep_proxmox

        self.dp = deep_proxmox
        self.maison = tempfile.mkdtemp(prefix="longtest-hote-")
        self.addCleanup(shutil.rmtree, self.maison, ignore_errors=True)
        self.dossier = os.path.join(self.maison, ".erplibre/longtest")
        os.makedirs(self.dossier)
        environ = mock.patch.dict(os.environ, {"HOME": self.maison})
        environ.start()
        self.addCleanup(environ.stop)
        for nom in ("autre_descente", "retirer_alias"):
            self.addCleanup(setattr, moteur, nom, getattr(moteur, nom))
        self.addCleanup(setattr, moteur.subprocess, "run", moteur.subprocess.run)
        self.addCleanup(setattr, self.dp.pve, "run", self.dp.pve.run)
        self.addCleanup(setattr, builtins, "input", builtins.input)
        moteur.autre_descente = lambda: []
        self.vrai_retirer_alias = moteur.retirer_alias
        self.alias_retires = []
        moteur.retirer_alias = lambda rapport, journal=None, nom_base="": (
            self.alias_retires.append(
                [e.get("alias") for e in rapport.get("etages") or []]
            )
        )
        builtins.input = lambda prompt="": "OUI"
        self.locales = []
        self.distantes = []
        # Un domaine libvirt LOCAL qui porte le nom de l'étage 1, et son UUID.
        self.domaine_local = None
        self.uuid_local = ""
        moteur.subprocess.run = self._faux_local
        self.dp.pve.run = self._faux_distant
        self.injoignables = set()
        self.destroy_refuse = set()
        self.uid = "0"

    def _faux_local(self, argv, *a, **k):
        import types

        self.locales.append(list(argv) if isinstance(argv, list) else [argv])
        if "dominfo" in argv:
            if self.domaine_local and argv[-1] == self.domaine_local:
                return types.SimpleNamespace(
                    returncode=0, stdout=f"Name: {argv[-1]}", stderr=""
                )
            return types.SimpleNamespace(
                returncode=1,
                stdout="",
                stderr=f"error: failed to get domain '{argv[-1]}'",
            )
        if "domuuid" in argv:
            return types.SimpleNamespace(
                returncode=0, stdout=self.uuid_local + "\n", stderr=""
            )
        return types.SimpleNamespace(returncode=0, stdout="", stderr="")

    def _faux_distant(self, hote, remote, timeout=120):
        self.distantes.append(
            (hote["target"], hote.get("sudo"), hote.get("jump"), remote)
        )
        if hote["target"] in self.injoignables:
            return 255, "ssh: connect to host: Connection timed out"
        if remote == "id -u":
            return 0, self.uid + "\n"
        if remote == "true":
            return 0, ""
        if remote == "qm list":
            return 0, QM_EN_TETE + "".join(
                _ligne_qm(v, n) for v, n in self.machines.get(hote["target"], [])
            )
        if remote.startswith("qm status"):
            return 0, "status: stopped"
        if remote.startswith("qm destroy"):
            vmid = int(remote.split()[2])
            if vmid in self.destroy_refuse:
                return 1, "VM is locked"
            return 0, ""
        return 0, ""

    def _parcourir(
        self, racine=None, parent_refuse=False, etage1_rate=False, vmids=(4101, 4201)
    ):
        """Le rapport d'une descente de deux étages, écrit sur le disque.

        Chaque appel prend l'horodatage suivant, « 2099010<n>-000000 » :
        sous une racine empruntée, la course n porte l'étiquette « 010n0000 »."""
        plan = {
            "demandee": 2,
            "atteignable": 2,
            "arret": None,
            "plafonds": {},
            "niveaux": [
                {"niveau": n, "vcpu": 2, "ram": 2048, "disque": 20} for n in (1, 2)
            ],
        }
        horodatage = f"2099010{len(os.listdir(self.dossier)) + 1}-000000"
        chemin = os.path.join(self.dossier, f"deep-pve-{horodatage}.json")
        d = self.dp.Descente(plan, None, False, chemin, racine, 1 if racine else 0)
        vmids = iter(vmids)

        def creer_enfant(parent, niveau, res, prepare, noter=None):
            vmid = next(vmids)
            noter(vmid)
            return vmid, "adresse-inventee"

        d.creer_etage1 = lambda res: None if etage1_rate else "deep-pve-1"
        d.uuid_libvirt = lambda nom: "uuid-invente-local"
        d.preparer_parent = (
            (lambda parent: None)
            if parent_refuse
            else (lambda parent: ("local", "vmbr1", {}, ""))
        )
        d.creer_enfant = creer_enfant
        d.ecrire_alias = lambda *a, **k: None
        d.attendre_ssh = lambda *a, **k: 1
        for crochet in (
            "installer",
            "redemarrer_et_verifier",
            "preparer_systeme",
            "remettre_debout",
            "controler",
        ):
            setattr(d, crochet, lambda *a, **k: True)
        with contextlib.redirect_stdout(io.StringIO()):
            rapport = d.parcourir()
        # Comme mener : le rapport final remplace le partiel.
        with open(chemin, "w", encoding="utf-8") as fh:
            json.dump(rapport, fh)
        # Comme dernier_rapport : le chemin accompagne le rapport relu.
        return dict(json.loads(json.dumps(rapport)), fichier=chemin)

    def _racine(self, cible=NOEUD_EMPRUNTE, jump=REBOND):
        # La forme que rend joindre_racine pour un hôte joint en root.
        return {"target": cible, "sudo": "", "jump": jump}

    def _detruire(self, dry_run=False):
        with contextlib.redirect_stdout(io.StringIO()) as sortie:
            code = moteur.detruire(self.dp.FAMILLE, None, dry_run=dry_run)
        return code, sortie.getvalue()

    def _virsh_locaux(self):
        return [a for a in self.locales if any("virsh" in x for x in a)]

    def _alias(self, rapport, niveau):
        return next(e["alias"] for e in rapport["etages"] if e["niveau"] == niveau)

    def _nom(self, rapport, niveau):
        return next(e["nom"] for e in rapport["etages"] if e["niveau"] == niveau)

    def _machines_hote(self, rapport):
        """Les VM que le faux qm list montre : chacune chez son parent."""
        self.machines = {}
        for e in rapport["etages"]:
            if not e.get("parent_alias"):
                continue  # une racine locale : un domaine libvirt, pas un VMID
            self.machines.setdefault(e["parent_alias"], []).append(
                (int(e["identite"]), e["nom"])
            )


class TestDefaireUneDescentePartieDUnHote(_RapportParLaVraieDescente):
    """Une descente partie d'un hôte EMPRUNTÉ (--hote) n'a aucune racine
    libvirt locale : tout ce qu'elle a créé vit chez le nœud, et c'est là,
    par son VMID, que le défaire doit l'atteindre."""

    def test_the_identity_from_a_defaire_destroys_a_present_vm(self):
        """a_defaire rend l'identité en CHAÎNE ; comparée telle quelle aux
        VMID entiers de « qm list », une VM présente se lirait « déjà
        absente » et resterait debout."""
        rapport = self._parcourir(racine=self._racine())
        self._machines_hote(rapport)
        (niveau, parent, identite, nom), *_r = moteur.a_defaire(
            rapport, self.dp.NOM_BASE
        )[-1:]
        self.assertIsInstance(identite, str)
        with contextlib.redirect_stdout(io.StringIO()) as sortie:
            res = self.dp.detruire_une(parent, identite, nom, None)
        self.assertTrue(res, sortie.getvalue())
        self.assertIn(
            f"qm destroy {identite} --purge 1", [c[3] for c in self.distantes]
        )
        self.assertNotIn("déjà absente", sortie.getvalue())

    def test_a_borrowed_root_report_has_no_local_root(self):
        rapport = self._parcourir(racine=self._racine())
        self.assertEqual(moteur.racines_du_rapport(rapport, self.dp.NOM_BASE), [])

    def test_undoing_a_borrowed_root_runs_no_local_virsh(self):
        """Le cas certain : --hote vers la VM racine d'une descente
        précédente. L'enfant de niveau 1 s'appelle comme elle, et un domaine
        libvirt LOCAL porte ce nom : il ne doit pas être touché."""
        rapport = self._parcourir(racine=self._racine(cible="deep-pve-1", jump=""))
        self._machines_hote(rapport)
        self.domaine_local = "deep-pve-1"
        self.uuid_local = "uuid-invente-homonyme"
        code, texte = self._detruire()
        self.assertEqual(self._virsh_locaux(), [], texte)
        self.assertEqual(code, 0, texte)
        detruites = [c[3] for c in self.distantes if c[3].startswith("qm destroy")]
        self.assertEqual(
            detruites, ["qm destroy 4201 --purge 1", "qm destroy 4101 --purge 1"]
        )
        self.assertIn("2 / 2 défait(s)", texte)

    def test_a_borrowed_run_that_created_nothing_runs_no_local_virsh(self):
        """preparer_parent refusé : l'étage 1 est inscrit sans nom ni
        identité. Il ne désigne aucun domaine local, pas même par défaut."""
        rapport = self._parcourir(
            racine=self._racine(cible="deep-pve-1", jump=""), parent_refuse=True
        )
        self.assertEqual(moteur.racines_du_rapport(rapport, self.dp.NOM_BASE), [])
        self.domaine_local = "deep-pve-1"
        # Le rapport retenu tel quel, sans le tri de dernier_rapport : c'est
        # la garde de racines_du_rapport seule qui est éprouvée.
        with mock.patch.object(
            moteur, "dernier_rapport", lambda o="", p="": dict(rapport, fichier="/x")
        ):
            code, texte = self._detruire()
        self.assertEqual(self._virsh_locaux(), [], texte)
        # Puis par le vrai dernier_rapport.
        code, texte = self._detruire()
        self.assertEqual(self._virsh_locaux(), [], texte)

    def test_a_named_level_one_is_never_taken_by_name_under_a_borrowed_root(self):
        """Défense en profondeur : même si une racine locale venait à être
        listée, un rapport qui porte une racine empruntée n'autorise pas le
        repli par le NOM."""
        rapport = self._parcourir(racine=self._racine(cible="deep-pve-1", jump=""))
        self._machines_hote(rapport)
        self.domaine_local = "deep-pve-1"
        with mock.patch.object(
            moteur,
            "racines_du_rapport",
            lambda r, n="": [("deep-pve-1", None, True)],
        ):
            self._detruire()
        undefine = [a for a in self.locales if "undefine" in a]
        self.assertEqual(undefine, [])

    def test_a_refused_local_root_carries_no_level_away(self):
        """Le refus de toucher une racine locale sous une racine empruntée
        n'est pas une racine défaite : il n'emporte aucun disque. L'étage 1
        refusé chez le nœud reste DEBOUT, et le défaire échoue."""
        rapport = self._parcourir(racine=self._racine(cible="deep-pve-1", jump=""))
        self._machines_hote(rapport)
        self.domaine_local = "deep-pve-1"
        self.destroy_refuse = {4101}
        with mock.patch.object(
            moteur,
            "racines_du_rapport",
            lambda r, n="": [("deep-pve-1", None, True)],
        ):
            code, texte = self._detruire()
        self.assertEqual(code, 1, texte)
        self.assertNotIn("emporté(s) avec le disque", texte)
        self.assertIn("encore debout", texte)
        self.assertIn(f"{self._nom(rapport, 1)} (étage 1)", texte)
        self.assertEqual([a for a in self.locales if "undefine" in a], [])

    def test_the_borrowed_nodes_own_alias_is_never_dropped(self):
        """Le vrai retirer_alias, sur un rapport --hote écrit par parcourir :
        les alias des étages créés partent, celui du nœud emprunté reste à
        l'utilisateur."""
        import script.todo.todo as module_todo

        rapport = self._parcourir(racine=self._racine())
        self._machines_hote(rapport)
        vus = []
        vrai = module_todo.TODO._write_ssh_config_entry
        module_todo.TODO._write_ssh_config_entry = lambda _s, h, u, ip, **kw: (
            vus.append(kw.get("also_drop"))
        )
        self.addCleanup(setattr, module_todo.TODO, "_write_ssh_config_entry", vrai)
        moteur.retirer_alias = self.vrai_retirer_alias
        code, texte = self._detruire()
        self.assertEqual(code, 0, texte)
        self.assertEqual(vus, [(self._alias(rapport, 1), self._alias(rapport, 2))])
        self.assertNotIn(NOEUD_EMPRUNTE, vus[0])

    def test_a_level_one_left_standing_fails_the_undo(self):
        """Aucun disque local n'emporte l'étage 1 d'un hôte emprunté : un
        échec chez le nœud le laisse DEBOUT, et ses alias restent."""
        rapport = self._parcourir(racine=self._racine())
        self._machines_hote(rapport)
        self.destroy_refuse = {4101}
        code, texte = self._detruire()
        self.assertEqual(code, 1, texte)
        self.assertNotIn("2 / 2", texte)
        self.assertNotIn("emporté(s) avec le disque", texte)
        self.assertIn("1 / 2 défait(s)", texte)
        self.assertIn(self._nom(rapport, 1), texte.split("⚠")[-1])
        self.assertEqual(self.alias_retires, [[self._alias(rapport, 2)]])

    def test_an_unreachable_borrowed_node_fails_the_undo(self):
        rapport = self._parcourir(racine=self._racine())
        self.injoignables = {NOEUD_EMPRUNTE, self._alias(rapport, 1)}
        code, texte = self._detruire()
        self.assertEqual(code, 1, texte)
        self.assertIn("0 / 2 défait(s)", texte)
        self.assertNotIn("emporté(s) avec le disque", texte)
        self.assertEqual(self.alias_retires, [[]])

    def test_a_level_under_a_destroyed_parent_goes_with_its_disk(self):
        """L'étage 2 vit dans le disque de l'étage 1 : injoignable, il part
        avec lui quand l'étage 1 est défait."""
        rapport = self._parcourir(racine=self._racine())
        self._machines_hote(rapport)
        self.injoignables = {self._alias(rapport, 1)}
        code, texte = self._detruire()
        self.assertEqual(code, 0, texte)
        self.assertIn("2 / 2 défait(s)", texte)
        self.assertIn("1 injoignable(s), emporté(s) avec le disque", texte)

    def test_the_jump_is_written_and_the_borrowed_node_is_joined_with_it(self):
        """Le nœud se joint comme à la création : par --jump, et sudo déduit
        par joindre_racine, non supposé."""
        rapport = self._parcourir(racine=self._racine())
        self.assertEqual(rapport["racine"]["jump"], REBOND)
        self._machines_hote(rapport)
        self.uid = "1000"
        code, texte = self._detruire()
        self.assertEqual(code, 0, texte)
        vers_noeud = {
            (sudo, jump)
            for cible, sudo, jump, _r in self.distantes
            if cible == NOEUD_EMPRUNTE
        }
        self.assertEqual(vers_noeud, {("", REBOND), ("sudo ", REBOND)})
        qm_noeud = [
            (sudo, jump)
            for cible, sudo, jump, r in self.distantes
            if cible == NOEUD_EMPRUNTE and r.startswith("qm ")
        ]
        self.assertTrue(qm_noeud)
        self.assertEqual(set(qm_noeud), {("sudo ", REBOND)})
        # Un étage imbriqué se joint par son alias, comme à la création.
        vers_etage1 = {
            (sudo, jump)
            for cible, sudo, jump, _r in self.distantes
            if cible == self._alias(rapport, 1)
        }
        self.assertEqual(vers_etage1, {("sudo ", "")})

    def test_a_node_joined_as_root_gets_no_sudo(self):
        rapport = self._parcourir(racine=self._racine())
        self._machines_hote(rapport)
        self.uid = "0"
        code, texte = self._detruire()
        self.assertEqual(code, 0, texte)
        qm_noeud = {
            (sudo, jump)
            for cible, sudo, jump, r in self.distantes
            if cible == NOEUD_EMPRUNTE and r.startswith("qm ")
        }
        self.assertEqual(qm_noeud, {("", REBOND)})


class TestUnRapportQuiNaRienCreeNeMasquePas(_RapportParLaVraieDescente):
    """Une course qui meurt avant toute création inscrit tout de même son
    étage 1, sans nom ni identité. Retenue parce que plus récente, elle
    masquerait le rapport qui nomme la machine par son UUID, et le défaire
    viserait l'étage 1 par son NOM."""

    def test_a_failed_local_run_does_not_mask_the_one_with_an_uuid(self):
        self._parcourir()
        self._parcourir(etage1_rate=True)
        with contextlib.redirect_stdout(io.StringIO()):
            rapport = moteur.dernier_rapport(self.dp.OUTIL, self.dp.NOM_BASE)
        self.assertTrue(rapport["fichier"].endswith("20990101-000000.json"))
        racines = moteur.racines_du_rapport(rapport, self.dp.NOM_BASE)
        self.assertEqual(racines, [("deep-pve-1", "uuid-invente-local", True)])

    def test_a_failed_borrowed_run_does_not_mask_either(self):
        self._parcourir()
        self._parcourir(racine=self._racine(), parent_refuse=True)
        with contextlib.redirect_stdout(io.StringIO()):
            rapport = moteur.dernier_rapport(self.dp.OUTIL, self.dp.NOM_BASE)
        self.assertTrue(rapport["fichier"].endswith("20990101-000000.json"))

    def test_a_report_alone_that_created_nothing_destroys_nothing(self):
        self._parcourir(etage1_rate=True)
        self.domaine_local = "deep-pve-1"
        code, texte = self._detruire()
        self.assertEqual(code, 0)
        self.assertIn("aucun rapport", texte)
        self.assertEqual(self._virsh_locaux(), [])


class TestLeDefaireLocalNaPasChange(_RapportParLaVraieDescente):
    """Sans hôte emprunté, l'étage 1 est un domaine libvirt local, défait par
    son UUID après les étages imbriqués."""

    def test_the_local_root_is_undone_by_its_uuid(self):
        rapport = self._parcourir()
        self._machines_hote(
            {"etages": [e for e in rapport["etages"] if e.get("parent_alias")]}
        )
        self.domaine_local = "deep-pve-1"
        self.uuid_local = "uuid-invente-local"
        code, texte = self._detruire()
        self.assertEqual(code, 0, texte)
        self.assertIn("2 / 2 défait(s)", texte)
        # L'étage 2 chez son parent, joint comme à la création.
        vmid = next(e["identite"] for e in rapport["etages"] if e["niveau"] == 2)
        self.assertIn(
            ("deep-pve-1", "sudo ", "", f"qm destroy {vmid} --purge 1"),
            self.distantes,
        )
        # Le geste vise l'UUID vérifié, sans sudo quand la socket répond.
        self.assertIn(
            [
                "virsh",
                "--connect",
                "qemu:///system",
                "undefine",
                "uuid-invente-local",
                "--nvram",
                "--remove-all-storage",
            ],
            self.locales,
        )

    def test_another_uuid_under_the_same_name_is_left_alone(self):
        rapport = self._parcourir()
        self._machines_hote(
            {"etages": [e for e in rapport["etages"] if e.get("parent_alias")]}
        )
        self.domaine_local = "deep-pve-1"
        self.uuid_local = "uuid-invente-autre"
        code, _texte = self._detruire()
        self.assertEqual(code, 1)
        self.assertEqual([a for a in self.locales if "undefine" in a], [])


class TestLeDefaireSeSondeEtSeRejoint(_RapportParLaVraieDescente):
    """Ce qui rend le défaire sûr AVANT de détruire : un VMID tiré d'une
    liste lue, un rebond qui se passe en ligne de commande, et un essai à
    blanc qui lit chaque machine chez son parent sans la toucher."""

    def _defaire(self, dry_run=False, jump=""):
        with contextlib.redirect_stdout(io.StringIO()) as sortie:
            code = moteur.detruire(self.dp.FAMILLE, None, dry_run=dry_run, jump=jump)
        return code, sortie.getvalue()

    def _arrets(self):
        return [
            c[3] for c in self.distantes if c[3].startswith(("qm stop", "qm destroy"))
        ]

    def test_an_unreadable_qm_list_creates_nothing_and_notes_nothing(self):
        """Lue vide, la liste rendrait le premier VMID libre, qui peut être
        celui d'une VM existante du même nom : noté, il la ferait détruire."""
        plan = {"demandee": 1, "atteignable": 1, "arret": None, "plafonds": {}}
        d = self.dp.Descente(plan, None, False, os.path.join(self.dossier, "x.json"))
        self.injoignables.add(NOEUD_EMPRUNTE)
        notes = []
        with contextlib.redirect_stdout(io.StringIO()):
            res = d.creer_enfant(
                self._racine(),
                1,
                {"ram": 2048, "vcpu": 2, "disque": 20},
                # Un pont interne : l'adresse fixe se dérive du VMID, et le
                # contrôle de l'adresse ne s'arrête pas avant la liste.
                ("local", "vmbr1", {"address": "192.0.2.1/24"}, ""),
                noter=notes.append,
            )
        self.assertEqual(res, (None, None))
        self.assertEqual(notes, [])
        self.assertFalse([c for c in self.distantes if "qm create" in c[3]])

    def test_the_command_line_jump_replaces_the_reports(self):
        rapport = self._parcourir(racine=self._racine(jump=""))
        self._machines_hote(rapport)
        code, texte = self._defaire(jump=REBOND)
        self.assertEqual(code, 0, texte)
        rebonds = {c[2] for c in self.distantes if c[0] == NOEUD_EMPRUNTE}
        self.assertEqual(rebonds, {REBOND}, texte)

    def test_a_dry_run_reads_every_vm_and_touches_none(self):
        rapport = self._parcourir(racine=self._racine())
        self._machines_hote(rapport)
        code, texte = self._defaire(dry_run=True)
        self.assertEqual(code, 0, texte)
        self.assertEqual(self._arrets(), [], texte)
        self.assertIn((NOEUD_EMPRUNTE, "", REBOND, "qm list"), self.distantes)
        self.assertEqual(texte.count("présente sur"), 2, texte)
        self.assertEqual(self.alias_retires, [])

    def test_a_dry_run_on_an_unreachable_node_fails(self):
        rapport = self._parcourir(racine=self._racine())
        self._machines_hote(rapport)
        self.injoignables.add(NOEUD_EMPRUNTE)
        code, texte = self._defaire(dry_run=True)
        self.assertEqual(code, 1, texte)
        self.assertIn("hors d'atteinte", texte)
        self.assertEqual(self._arrets(), [], texte)

    def test_a_foreign_root_stops_the_undo_before_any_level(self):
        """Une descente locale plus récente a repris le nom de la racine :
        ses étages, joints par les mêmes alias, ne sont pas les nôtres."""
        rapport = self._parcourir()
        self._machines_hote(rapport)
        self.domaine_local = "deep-pve-1"
        self.uuid_local = "uuid-invente-autre"
        code, texte = self._defaire()
        self.assertEqual(code, 1, texte)
        self.assertIn("⛔", texte)
        self.assertIn("ce n'est PAS notre machine", texte)
        self.assertEqual(self._arrets(), [], texte)
        self.assertEqual([a for a in self.locales if "undefine" in a], [])

    def test_a_dry_run_reads_the_local_root(self):
        rapport = self._parcourir()
        self._machines_hote(rapport)
        self.domaine_local = "deep-pve-1"
        self.uuid_local = "uuid-invente-autre"
        code, texte = self._defaire(dry_run=True)
        self.assertEqual(code, 1, texte)
        self.assertIn("ce n'est PAS notre machine", texte)
        self.uuid_local = "uuid-invente-local"
        code, texte = self._defaire(dry_run=True)
        self.assertEqual(code, 0, texte)
        self.assertEqual([a for a in self.locales if "undefine" in a], [])

    def test_a_dry_run_flags_a_vmid_held_by_another_vm(self):
        rapport = self._parcourir(racine=self._racine())
        self._machines_hote(rapport)
        self.machines[NOEUD_EMPRUNTE] = [(4101, "vm-inventee-autre")]
        code, texte = self._defaire(dry_run=True)
        self.assertEqual(code, 1, texte)
        self.assertIn("vm-inventee-autre", texte)
        self.assertEqual(self._arrets(), [], texte)


class TestLesCoursesEtLeursRapports(_RapportParLaVraieDescente):
    """Deux descentes parties du même hôte emprunté ont chacune leurs noms ;
    un rapport défait passe la main au précédent ; --rapport en choisit un."""

    def _deux_courses(self):
        un = self._parcourir(racine=self._racine())
        deux = self._parcourir(racine=self._racine(), vmids=(4102, 4202))
        self.machines = {}
        for rapport in (un, deux):
            for e in rapport["etages"]:
                self.machines.setdefault(e["parent_alias"], []).append(
                    (int(e["identite"]), e["nom"])
                )
        return un, deux

    def _detruites(self):
        return [
            c[3].split()[2] for c in self.distantes if c[3].startswith("qm destroy")
        ]

    def _relire(self, rapport):
        with open(rapport["fichier"], encoding="utf-8") as fh:
            return json.load(fh)

    def test_a_borrowed_run_tags_its_names_and_aliases(self):
        un, deux = self._deux_courses()
        self.assertEqual(self._nom(un, 1), "deep-pve-20990101000000-1")
        self.assertEqual(self._nom(deux, 2), "deep-pve-20990102000000-2")
        self.assertEqual(
            self._alias(un, 1),
            moteur.alias_de(NOEUD_EMPRUNTE, "deep-pve-20990101000000-1"),
        )
        self.assertNotEqual(self._alias(un, 2), self._alias(deux, 2))

    def test_two_runs_of_the_same_minute_have_their_own_tag(self):
        """Lancées dans la même minute, deux courses se distinguent encore :
        l'étiquette garde les secondes et l'année du rapport."""
        etiquettes = {
            moteur.etiquette_de_course(f"deep-pve-{stamp}.json")
            for stamp in ("20990105-123001", "20990105-123059", "21000105-123001")
        }
        self.assertEqual(3, len(etiquettes), etiquettes)

    def test_a_local_run_keeps_the_bare_names(self):
        """La machine de tête d'une descente locale garde son nom : c'est
        celui que l'utilisateur emprunte ensuite comme hôte."""
        rapport = self._parcourir()
        self.assertEqual(self._nom(rapport, 2), "deep-pve-2")

    def test_the_proxmox_vm_is_created_under_the_noted_name(self):
        """Le nom passé à « qm create » est celui que parcourir note : le
        défaire compare les deux, et refuse une VM dont le nom diffère."""
        plan = {"demandee": 1, "atteignable": 1, "arret": None, "plafonds": {}}
        chemin = os.path.join(self.dossier, "deep-pve-20990105-123000.json")
        d = self.dp.Descente(plan, None, False, chemin, self._racine(), 1)
        self.machines = {NOEUD_EMPRUNTE: []}
        with contextlib.redirect_stdout(io.StringIO()):
            d.creer_enfant(
                self._racine(),
                1,
                {"ram": 2048, "vcpu": 2, "disque": 20},
                ("local", "vmbr1", {"address": "192.0.2.1/24"}, ""),
                noter=lambda vmid: None,
            )
        self.assertEqual(d.nom_etage(1), "deep-pve-20990105123000-1")
        creations = [c[3] for c in self.distantes if c[3].startswith("qm create")]
        self.assertTrue(creations, self.distantes)
        self.assertIn(f"--name {d.nom_etage(1)}", creations[0])

    def test_a_complete_undo_marks_its_report_and_the_previous_comes_next(self):
        un, deux = self._deux_courses()
        code, texte = self._detruire()
        self.assertEqual(code, 0, texte)
        self.assertEqual(self._detruites(), ["4202", "4102"])
        self.assertTrue(self._relire(deux).get("defait"))
        self.assertFalse(self._relire(un).get("defait"))
        code, texte = self._detruire()
        self.assertEqual(code, 0, texte)
        self.assertEqual(self._detruites(), ["4202", "4102", "4201", "4101"])
        code, texte = self._detruire()
        self.assertIn("aucun rapport", texte)

    def test_a_partial_undo_does_not_mark_its_report(self):
        rapport = self._parcourir(racine=self._racine())
        self._machines_hote(rapport)
        self.destroy_refuse = {4101}
        code, texte = self._detruire()
        self.assertEqual(code, 1, texte)
        self.assertFalse(self._relire(rapport).get("defait"))

    def test_the_rapport_option_undoes_the_named_report_only(self):
        un, _deux = self._deux_courses()
        with contextlib.redirect_stdout(io.StringIO()) as sortie:
            code = moteur.detruire(
                self.dp.FAMILLE, None, choisi=os.path.basename(un["fichier"])
            )
        self.assertEqual(code, 0, sortie.getvalue())
        self.assertEqual(self._detruites(), ["4201", "4101"])

    def test_the_rapport_option_spares_a_newer_local_run(self):
        """Un vieux rapport local, jamais marqué défait : une descente locale
        plus récente a repris ses noms nus, racine comprise. Les étages que
        désignent ses alias sont ceux de la nouvelle, et rien ne part."""
        ancien = self._parcourir()
        self._machines_hote(ancien)
        self.domaine_local = "deep-pve-1"
        self.uuid_local = "uuid-invente-nouvelle-course"
        with contextlib.redirect_stdout(io.StringIO()) as sortie:
            code = moteur.detruire(self.dp.FAMILLE, None, choisi=ancien["fichier"])
        self.assertEqual(code, 1, sortie.getvalue())
        self.assertIn("ce n'est PAS notre machine", sortie.getvalue())
        self.assertEqual(self._detruites(), [])
        self.assertFalse(self._relire(ancien).get("defait"))

    def test_the_rapport_option_refuses_an_undone_report(self):
        un, _deux = self._deux_courses()
        self.assertTrue(moteur.marquer_defait(un["fichier"]))
        with contextlib.redirect_stdout(io.StringIO()) as sortie:
            code = moteur.detruire(self.dp.FAMILLE, None, choisi=un["fichier"])
        self.assertEqual(code, 1, sortie.getvalue())
        self.assertIn("déjà défait", sortie.getvalue())
        self.assertEqual(self._detruites(), [])

    def test_an_alias_never_written_is_rebuilt_from_the_noted_name(self):
        """L'étage abandonné avant son alias : celui que retirer_alias
        recalcule porte l'étiquette de SA course, jamais l'alias nu qu'une
        autre descente peut porter."""
        import script.todo.todo as module_todo

        vus = []
        vrai = module_todo.TODO._write_ssh_config_entry
        module_todo.TODO._write_ssh_config_entry = lambda _s, h, u, ip, **kw: (
            vus.append(kw.get("also_drop"))
        )
        self.addCleanup(setattr, module_todo.TODO, "_write_ssh_config_entry", vrai)
        etage = {
            "niveau": 1,
            "parent_alias": NOEUD_EMPRUNTE,
            "nom": "deep-pve-20990101000000-1",
        }
        with contextlib.redirect_stdout(io.StringIO()):
            self.vrai_retirer_alias({"etages": [etage]}, None, self.dp.NOM_BASE)
        self.assertEqual(vus, [(moteur.alias_de(NOEUD_EMPRUNTE, etage["nom"]),)])


if __name__ == "__main__":
    unittest.main(verbosity=2)
