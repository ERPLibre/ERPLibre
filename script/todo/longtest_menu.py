#!/usr/bin/env python3
# © 2026 TechnoLibre (http://www.technolibre.ca)
# License AGPL-3.0 or later (http://www.gnu.org/licenses/agpl)
"""Les tests LONGS : de vraies machines, des heures.

Ils vivent dans `long_test/` et non dans `test/`, et ce n'est pas un rangement
de confort : le lanceur unitaire balaie `test/test_*.py` et doit rester
lançable en quelques secondes, partout. Un test qui crée dix VM n'a rien à y
faire — il le ferait échouer sur toute machine sans virtualisation, et
personne ne l'attendrait.

Ce menu ne fait que les lancer, en montrant leur sortie en direct : ces
scripts durent des heures, et une sortie capturée jusqu'à la fin ne dirait
rien pendant tout ce temps.
"""

import importlib.util
import os
import sys

import click

from script.todo.todo_couleur import retour
from script.todo.todo_i18n import t

# Les tests longs qui lancent une descente de VM.
#
# Seconde copie de `long_test/descente.py::SCRIPTS`, et elle l'est faute de
# mieux : ce module-ci vit dans script/todo/ et lance les tests longs en
# sous-processus. Il n'importe jamais long_test/ à son CHARGEMENT — un test
# long traîne avec lui le module Proxmox. Il ne charge un test long qu'à
# l'appel, quand une question a besoin de son catalogue (`_longtest_module`),
# et cette liste-ci ne doit coûter aucun chargement. Là-bas la liste sert au
# VERROU, ici au défaire.
SCRIPTS_DESCENTE = (
    "deep_proxmox.py",
    "deep_qemu.py",
    "qemu_cache.py",
    "install_nixos.py",
    "install_erplibre_home.py",
    "usb_passthrough.py",
    "qemu_memory.py",
    "pve_memory.py",
    "call_infra.py",
)

# Les tests longs qui CRÉENT quelque chose, donc qui savent le défaire : les
# descentes, la synchro mobile, qui crée des bases et des serveurs Odoo, et
# l'installation d'Apertus, qui pose un moteur, son service et un modèle. Les
# deux derniers ne créent aucune VM et ne prennent donc pas le verrou. Chacun
# lit son rapport, liste à blanc ce qu'il défera, et demande « OUI ».
SCRIPTS_DEFAISABLES = SCRIPTS_DESCENTE + ("mobile_sync.py", "apertus_install.py")

# Le répertoire des tests longs, à la racine du dépôt.
LONGTEST_DIR = "long_test"


class LongTestMenuMixin:
    def _longtest_script(self, nom):
        """Chemin d'un test long, ou "" s'il n'est pas là."""
        chemin = os.path.join(os.getcwd(), LONGTEST_DIR, nom)
        return chemin if os.path.exists(chemin) else ""

    def _longtest_module(self, nom):
        """Le test long `nom`, chargé comme module, ou None s'il n'est pas là.

        Le chemin est celui de `_longtest_script`, que `_longtest_run`
        exécute : le catalogue que lit le menu est celui du fichier qui
        tournera. Le chargement se fait à l'appel, jamais au démarrage du
        menu, parce qu'il tire descente et le module Proxmox. Une erreur du
        chargement remonte à l'appelant.

        Un test long ajoute la racine du dépôt et long_test/ en tête de
        sys.path au chargement ; sys.path est rendu tel qu'il était, pour
        qu'une question reposée ne l'allonge pas à chaque passage.
        """
        chemin = self._longtest_script(nom)
        if not chemin:
            return None
        spec = importlib.util.spec_from_file_location(
            f"longtest_{os.path.splitext(nom)[0]}", chemin
        )
        module = importlib.util.module_from_spec(spec)
        avant = list(sys.path)
        try:
            spec.loader.exec_module(module)
        finally:
            sys.path[:] = avant
        return module

    def _longtest_choisir(self, titre, options):
        """Une question numérotée, le premier choix par défaut.

        Rend l'indice choisi, ou None sur « 0 », qui ramène en arrière. Une
        réponse hors de la liste repose la question au lieu de retomber sur
        le premier choix : ce choix lance souvent le lot entier.
        """
        print(f"\n{titre}")
        for i, libelle in enumerate(options, 1):
            print(f"  [{i}] {libelle}")
        print(f"  {retour(t('Back'))}")
        while True:
            reponse = click.prompt(t("Choice"), default="1").strip()
            if reponse == "0":
                return None
            if reponse.isdigit() and 1 <= int(reponse) <= len(options):
                return int(reponse) - 1
            print(t("Command not found !"))

    # Le dernier choix des questions de cible : l'écran de sélection.
    _LONGTEST_ECRAN = "Open the selection screen (TUI)"

    def _longtest_cible(
        self,
        nom,
        options,
        titre,
        tous,
        lister,
        tous_args="",
        garder=True,
        option_liste="",
        extras=None,
    ):
        """Les arguments complets d'un test long : sa cible, puis `options`.

        `lister(module)` rend les cibles du test, [(arguments, libellé)], lues
        dans le script lui-même et jamais recopiées. Le choix [1], par
        défaut, est le lot entier et rend `tous_args`, "" quand le script
        mène tout son lot sans option ; les suivants rendent les arguments
        de leur cible. Pour une seule cible et une vraie course (« --dry-run »
        absent de `options`, les options de l'entrée du menu), « --garder »
        s'ajoute sur un oui explicite, et seulement si `garder` dit que le
        script connaît l'option ; il n'est jamais offert pour le lot entier,
        dont les VM gardées s'empileraient.

        Le dernier choix ouvre l'écran de sélection (`_longtest_ecran`) : un
        sous-ensemble y est joint par `option_liste` (« --only k1,k2 »), le
        mode y est reposé, et `extras(module)`, quand il est donné, y nomme
        la cible qui rend « --extras » utile. Revenir de l'écran, ou un
        écran qui ne peut s'ouvrir, repose la question.

        Rend None quand l'opérateur renonce, ou quand le script manque ou
        ne se charge pas : le menu ne retombe alors jamais sur le lot
        entier, qui créerait toutes les VM à la place d'une.
        """
        module = self._longtest_charger(nom)
        if module is None:
            return None
        cibles = lister(module)
        libelles = (
            [f"{t(tous)} ({len(cibles)})"]
            + [libelle for _a, libelle in cibles]
            + [t(self._LONGTEST_ECRAN)]
        )
        a_blanc = "--dry-run" in options.split()
        while True:
            choix = self._longtest_choisir(titre, libelles)
            if choix is None:
                return None
            if choix == len(libelles) - 1:
                from script.todo import longtest_selection as sel

                args = self._longtest_ecran(
                    sel.contexte(
                        titre,
                        cibles,
                        [a.split(f"{option_liste} ", 1)[-1] for a, _l in cibles],
                        tous_args,
                        option_liste,
                        options,
                        garder=garder,
                        extras=extras(module) if extras else None,
                    )
                )
                if args is None:
                    continue
                return args
            if choix == 0:
                return f"{tous_args} {options}".strip()
            args = cibles[choix - 1][0]
            if (
                garder
                and not a_blanc
                and self._is_yes(input(t("Keep the VM after its verdict? (y/N): ")))
            ):
                args += " --garder"
            return f"{args} {options}".strip()

    def _longtest_charger(self, nom):
        """Le test long `nom` chargé, ou None après avoir dit pourquoi :
        script absent ou illisible."""
        try:
            module = self._longtest_module(nom)
        except Exception as erreur:  # noqa: BLE001 - un script illisible
            print(f"  ✗ {t('Cannot read the long test:')} {erreur}")
            return None
        if module is None:
            print(f"  ✗ {t('Script not found:')} {LONGTEST_DIR}/{nom}")
        return module

    def _longtest_ecran(self, ctx):
        """L'écran de sélection de `ctx` ; rend ses arguments, ou None.

        None quand l'opérateur revient en arrière, et quand l'écran ne peut
        pas s'ouvrir : sans terminal des deux côtés, ou sans Textual. Le
        menu le dit alors et repose la question numérotée, qui mène aux
        mêmes tests. Textual n'est jamais installé d'ici : la question
        numérotée répond déjà.
        """
        if not (sys.stdin.isatty() and sys.stdout.isatty()):
            print(f"  ✗ {t(self._LONGTEST_ECRAN_IMPOSSIBLE)}")
            return None
        try:
            from script.todo import longtest_selection, textual_setup

            if not textual_setup.available():
                raise ImportError("textual")
            return longtest_selection.run_selection(ctx)
        except ImportError:
            print(f"  ✗ {t(self._LONGTEST_ECRAN_IMPOSSIBLE)}")
            return None

    _LONGTEST_ECRAN_IMPOSSIBLE = (
        "The selection screen needs Textual and a terminal: answer by number."
    )

    @staticmethod
    def _longtest_systemes_erplibre_home(module):
        """Les systèmes du test ERPLibre Home, dans l'ordre de sa MATRICE.

        Chaque cible est « --only <distro:version> », la clé que `plan()`
        du script accepte ; le libellé porte la version de GNOME attendue
        et dit si la distribution est roulante.
        """
        cibles = []
        for entree in module.MATRICE:
            cle = module.cle(entree)
            libelle = f"{cle}  GNOME {entree['gnome_attendu']}"
            if entree.get("roulante"):
                libelle += f" · {t('rolling')}"
            cibles.append((f"--only {cle}", libelle))
        return cibles

    def _longtest_systemes_cache(self, module):
        """Les systèmes du test du cache, un « --distro <système> » chacun.

        La liste et les libellés sont ceux de l'assistant du menu Cache
        (`_cache_systemes`), lus dans `module` : les systèmes que le script
        mesure, dans l'ordre alphabétique où « --distro tous » les enchaîne.
        """
        return [
            (f"--distro {d}", libelle) for d, libelle in self._cache_systemes(module)
        ]

    @staticmethod
    def _longtest_courses_call_infra(module, durees=None):
        """Les courses du test de l'infrastructure d'appel, une par VM.

        Lues dans `courses()` du script, dans l'ordre où il les mène.
        Chaque cible nomme sa course par « --distro », « --scenario » et,
        pour une course en conteneurs, « --moteur » : ces options n'en
        retiennent qu'une. Le libellé porte la durée estimée de la course,
        celle de `durees` ({course: secondes}) ou, sans elles, celle que
        le script estime (`durees_estimees`).
        """
        courses = module.courses()
        if durees is None:
            durees, _sources = module.durees_estimees(courses)
        cibles = []
        for course in courses:
            distro, scenario, moteur = course
            args = f"--distro {distro} --scenario {scenario}"
            if moteur:
                args += f" --moteur {moteur}"
            libelle = (
                f"{distro} {module.DISTROS[distro]}"
                f" ({module.libelle(scenario, moteur)})"
                f"  ~{module.duree_lisible(durees[course])}"
            )
            cibles.append((args, libelle))
        return cibles

    def _longtest_cible_call_infra(self, options):
        """Les arguments complets de call_infra.py : toutes les courses, une
        seule, plusieurs choisies par leur numéro, ou l'écran de sélection,
        puis `options`, celles de l'entrée du menu.

        [1], par défaut, rend toutes les courses ; chaque choix suivant,
        une seule, par « --distro », « --scenario » et « --moteur »,
        « --garder » s'ajoutant sur un oui explicite pour une vraie course ;
        l'avant-dernier demande des numéros et rend « --courses
        système:scénario[:moteur],... ». Pour plusieurs courses, la durée
        totale estimée s'affiche pour chaque nombre de courses à la fois,
        et « --paralleles N » s'ajoute pour N au-delà de 1 : le script
        ramène lui-même N à ce que l'hôte porte. Le dernier ouvre l'écran
        de sélection, qui coche les courses, pose le mode, « --garder » et
        le nombre à la fois, et récrit la durée totale estimée à chaque
        changement. Revenir de l'écran, ou répondre « 0 » aux numéros ou
        au nombre à la fois, repose la question des courses. Rend None sur
        « 0 » à cette question, ou quand le script manque ou ne se charge
        pas.
        """
        module = self._longtest_charger("call_infra.py")
        if module is None:
            return None
        toutes = module.courses()
        mesurees = module.durees_mesurees()
        durees, _sources = module.durees_estimees(toutes, mesurees)
        cibles = self._longtest_courses_call_infra(module, durees)
        libelles = (
            [f"{t('All runs')} ({len(cibles)})"]
            + [libelle for _a, libelle in cibles]
            + [t("Several runs, chosen by number"), t(self._LONGTEST_ECRAN)]
        )
        a_blanc = "--dry-run" in options.split()
        while True:
            choix = self._longtest_choisir(t("Which run?"), libelles)
            if choix is None:
                return None
            if choix == len(libelles) - 1:
                args = self._longtest_ecran(
                    self._longtest_contexte_call_infra(
                        module, toutes, cibles, mesurees, options
                    )
                )
                if args is None:
                    continue
                return args
            if 1 <= choix <= len(cibles):
                args = cibles[choix - 1][0]
                if not a_blanc and self._is_yes(
                    input(t("Keep the VM after its verdict? (y/N): "))
                ):
                    args += " --garder"
                return f"{args} {options}".strip()
            if choix == 0:
                retenues, args = toutes, ""
            else:
                rangs = self._longtest_numeros(len(cibles))
                if rangs is None:
                    continue
                retenues = [toutes[r - 2] for r in rangs]
                if len(retenues) == 1:
                    return f"{cibles[rangs[0] - 2][0]} {options}".strip()
                args = "--courses " + ",".join(module.cle_course(*c) for c in retenues)
            paralleles = self._longtest_paralleles(module, retenues, mesurees)
            if paralleles is None:
                continue
            if paralleles > 1:
                args = f"{args} --paralleles {paralleles}".strip()
            return f"{args} {options}".strip()

    @staticmethod
    def _longtest_contexte_call_infra(module, toutes, cibles, mesurees, options):
        """Le contexte de l'écran de sélection des courses : leurs clés de
        « --courses », « --garder », le nombre à la fois et l'estimation,
        celle de `estimation` du script, sur les durées `mesurees` déjà
        lues, pour qu'un changement de case ne relise aucun rapport."""
        from script.todo import longtest_selection as sel

        return sel.contexte(
            t("Which run?"),
            cibles,
            [module.cle_course(*c) for c in toutes],
            "",
            "--courses",
            options,
            garder=True,
            paralleles=True,
            estimer=lambda rangs, n: sel.texte_estimation(
                module, [toutes[r] for r in rangs], n, mesurees
            ),
        )

    def _longtest_numeros(self, nombre):
        """Les numéros des courses retenues, ceux de la question des
        courses (2 à `nombre` + 1), dans l'ordre donné et sans doublon.

        Séparés par des virgules ou des espaces ; une réponse qui en sort
        repose la question, « 0 » rend None."""
        dernier = nombre + 1
        while True:
            reponse = click.prompt(
                t("Run numbers, separated by commas (0 = back)"), default="0"
            ).strip()
            if reponse == "0":
                return None
            morceaux = reponse.replace(",", " ").split()
            if morceaux and all(
                m.isdigit() and 2 <= int(m) <= dernier for m in morceaux
            ):
                return list(dict.fromkeys(int(m) for m in morceaux))
            print(f"  {t('Numbers between 2 and')} {dernier}")

    _LONGTEST_PLAFOND_HOTE = "At launch, the script lowers the number at once to what the host's RAM and disk can hold."

    def _longtest_paralleles(self, module, retenues, mesurees):
        """Combien de courses à la fois : la durée totale estimée pour
        chaque nombre jusqu'à quatre, la source des durées, puis la
        question, 1 par défaut. Rend None sur « 0 ».

        Les totaux supposent que l'hôte porte N VM : le menu ne sonde pas
        l'hôte, c'est le script qui ramène N à ce que la RAM et le disque
        permettent, au lancement ; la ligne qui suit les totaux le dit."""
        plafond = min(len(retenues), 4)
        print(f"\n{t('Estimated total duration:')}")
        for n in range(1, plafond + 1):
            _ordre, _durees, total, _source = module.estimation(retenues, n, mesurees)
            print(f"  {n} {t('at once:')} ~{module.duree_lisible(total)}")
        _durees, sources = module.durees_estimees(retenues, mesurees)
        mesures = sum(1 for s in sources.values() if s == "rapport")
        print(
            f"  {t('Durations measured by previous reports:')} {mesures},"
            f" {t('per-scenario constants:')} {len(sources) - mesures}"
        )
        print(f"  {t(self._LONGTEST_PLAFOND_HOTE)}")
        while True:
            reponse = click.prompt(t("Runs at once (0 = back)"), default="1").strip()
            if reponse == "0":
                return None
            if reponse.isdigit() and int(reponse) >= 1:
                return int(reponse)
            print(t("Command not found !"))

    # Ce qui ne crée aucune machine : un plan, un rapport, une liste. Ces
    # commandes-là ne méritent pas de question — une invite qu'on apprend à
    # confirmer sans lire ne protège plus rien le jour où elle compte.
    _LONGTEST_SANS_EFFET = ("--dry-run", "--rapport")

    @staticmethod
    def _longtest_question(args, nom=""):
        """L'avertissement et la question qui vont avec ces arguments.

        Rend un couple de CLÉS de traduction, jamais du texte : l'invite est
        bilingue comme le reste du menu. La synchro mobile a les siennes :
        elle crée des bases et des serveurs Odoo, pas des VM.
        """
        if nom == "mobile_sync.py":
            if "--detruire" in (args or ""):
                return (
                    "This drops the databases and the cache of the mobile sync test.",
                    "Drop the mobile sync test databases?",
                )
            if "--appareil" in (args or ""):
                return (
                    "This creates throwaway Odoo databases and servers, and installs a test app on the plugged phone.",
                    "Run the mobile sync test, phone included?",
                )
            return (
                "This creates throwaway Odoo databases and servers, for a few minutes.",
                "Run the mobile sync test?",
            )
        if nom == "call_infra.py":
            # Son scénario des serveurs Odoo crée aussi des bases et des
            # serveurs Odoo sur cette machine, que sa destruction supprime.
            if "--detruire" in (args or ""):
                return (
                    "This destroys the machines of this test and their disks, stops its local Odoo servers and drops its call_infra_odoo_* databases.",
                    "Destroy the machines and databases of this test?",
                )
            # « --courses » et « --paralleles » ne viennent du menu qu'avec
            # plusieurs courses.
            if "--courses" in (args or "") or "--paralleles" in (args or ""):
                return (
                    "This creates one VM per chosen run, several at once when asked, and installs coturn and ntfy on each; the odoo and migration runs also create throwaway Odoo databases on this machine.",
                    "Run the call infrastructure test for these runs?",
                )
            # « --scenario » ne vient du menu qu'avec une seule course.
            if "--scenario" in (args or ""):
                if "--garder" in args:
                    return (
                        "This creates one VM for the chosen run, installs coturn and ntfy on it and leaves it running until undone; the odoo and migration runs also create throwaway Odoo databases on this machine.",
                        "Run the call infrastructure test for this run?",
                    )
                return (
                    "This creates one VM for the chosen run and installs coturn and ntfy on it; the odoo and migration runs also create throwaway Odoo databases on this machine.",
                    "Run the call infrastructure test for this run?",
                )
            return (
                "This creates nine VMs one after the other (development, then production with nginx, on Debian and on Arch; then on Debian: Odoo servers on one coturn with three throwaway Odoo 18 databases on this machine, coturn and ntfy in containers under Docker, Podman and rootless Podman, and a migration from packages to containers with one more Odoo database) and installs coturn and ntfy on them. call_infra.py --scenario dev, prod, odoo, conteneur or migration runs only one, --moteur only one engine.",
                "Run the call infrastructure test?",
            )
        if nom == "apertus_install.py":
            # Aucune VM : un paquet, un service système et un modèle, sur
            # CETTE machine ou sur l'hôte --hote, laissés en place ensuite.
            if "--detruire" in (args or ""):
                return (
                    "This removes the Apertus model and stops the engine service, only where the install test report says the test added them.",
                    "Undo what the Apertus install test added?",
                )
            return (
                "This installs an LLM engine package, starts it as a system service and downloads an Apertus model on THIS machine (or on the --hote target), and leaves them in place until undone.",
                "Run the Apertus install test?",
            )
        if nom == "qemu_cache.py" and "--distro" in (args or ""):
            # Le menu des tests longs passe toujours « --distro » : « tous »
            # enchaîne une campagne par système et défait ses VM avant le
            # suivant, une liste fait de même pour les systèmes qu'elle
            # nomme ; un seul système les laisse jusqu'au défaire.
            if "--distro tous" in args:
                return (
                    "This creates two VMs per system, three with the upstream cut, one system after another, destroying each system's VMs before the next, and takes hours.",
                    "Run the download cache test on every system?",
                )
            if "," in LongTestMenuMixin._longtest_valeur(args, "--distro"):
                return (
                    "This creates two VMs per chosen system, three with the upstream cut, one system after another, destroying each system's VMs before the next.",
                    "Run the download cache test on these systems?",
                )
            return (
                "This creates two VMs on the chosen system, three with the upstream cut, and leaves them until undone.",
                "Run the download cache test on this system?",
            )
        if nom == "install_erplibre_home.py" and "--detruire" not in (args or ""):
            # « --only » nomme un système ou une liste : une VM par système
            # nommé, et « --garder » laisse celle d'un seul debout après son
            # verdict.
            if "," in LongTestMenuMixin._longtest_valeur(args, "--only"):
                return (
                    "This creates one desktop VM per chosen system, one after another, and installs ERPLibre Home on each.",
                    "Run the ERPLibre Home test on these systems?",
                )
            if "--only" in (args or ""):
                if "--garder" in args:
                    return (
                        "This creates one desktop VM for the chosen system, installs ERPLibre Home on it and leaves it running until undone.",
                        "Run the ERPLibre Home test on this system?",
                    )
                return (
                    "This creates one desktop VM for the chosen system and installs ERPLibre Home on it.",
                    "Run the ERPLibre Home test on this system?",
                )
            return (
                "This creates one desktop VM per supported system, one after another, installs ERPLibre Home on each and takes hours.",
                "Run the ERPLibre Home test on every system?",
            )
        if "--detruire" in (args or ""):
            return (
                "This destroys the machines of this test and their disks.",
                "Destroy the machines of this test?",
            )
        return (
            "This creates real VMs and takes a while.",
            "Run this long test?",
        )

    @staticmethod
    def _longtest_valeur(args, option):
        """La valeur qui suit `option` dans `args`, ou "" sans elle."""
        morceaux = (args or "").split()
        if option in morceaux[:-1]:
            return morceaux[morceaux.index(option) + 1]
        return ""

    def _longtest_run(self, nom, args="", demander=None):
        """Lance un test long, sortie en DIRECT.

        En direct parce qu'il dure des heures : capturer sa sortie pour
        l'afficher à la fin, c'est ne rien montrer pendant tout ce temps —
        et c'est justement la progression étage par étage qui intéresse.

        `demander` : None laisse la commande décider — on confirme dès qu'elle
        peut créer de vraies machines. Un appelant qui a DÉJÀ posé sa question
        passe False, sans quoi l'opérateur répondrait deux fois à la même.
        """
        chemin = self._longtest_script(nom)
        if not chemin:
            print(f"  ✗ {t('Script not found:')} {LONGTEST_DIR}/{nom}")
            return
        cmd = f"./.venv.erplibre/bin/python {chemin}"
        if args:
            cmd += f" {args}"
        print(f"\n{t('Will execute:')} {cmd}")
        if demander is None:
            demander = not any(d in (args or "") for d in self._LONGTEST_SANS_EFFET)
        if demander:
            # Une frappe ne doit suffire ni à créer de vraies machines, ni à
            # en effacer. La question doit dire LAQUELLE des deux on fait :
            # confirmer « lancer ce test long » devant une destruction fait
            # répondre oui à autre chose que ce qui va arriver.
            avertissement, question = self._longtest_question(args, nom)
            print(f"  {t(avertissement)}")
            if not click.confirm(t(question)):
                return
        self.execute.exec_command_live(cmd, source_erplibre=False)

    def prompt_execute_longtest(self):
        print(f"⏳ {t('Long tests: real VMs, hours. Not the unit suite.')}")
        choices = [
            {"prompt_description": t("Nested Proxmox depth: plan only (dry-run)")},
            {"prompt_description": t("Nested Proxmox depth: run it")},
            {"prompt_description": t("Nested QEMU depth: plan only (dry-run)")},
            {"prompt_description": t("Nested QEMU depth: run it")},
            {
                "prompt_description": t(
                    "Download cache on one or every system: plan only (dry-run)"
                )
            },
            {
                "prompt_description": t(
                    "Download cache on one or every system: two VMs per system, measure"
                )
            },
            {
                "prompt_description": t(
                    "Download cache on one or every system: measure, then cut the upstream"
                )
            },
            {"prompt_description": t("ERPLibre on NixOS: plan only (dry-run)")},
            {"prompt_description": t("ERPLibre on NixOS: run it")},
            {
                "prompt_description": t(
                    "ERPLibre Home on one or every distribution: plan only (dry-run)"
                )
            },
            {
                "prompt_description": t(
                    "ERPLibre Home on one or every distribution: run it"
                )
            },
            {"prompt_description": t("Undo what the descent created")},
            {
                "prompt_description": t(
                    "USB passthrough, emulated deck: plan only (dry-run)"
                )
            },
            {"prompt_description": t("USB passthrough, emulated deck: run it")},
            {
                "prompt_description": t(
                    "Live memory, balloon and virtio-mem: plan only (dry-run)"
                )
            },
            {"prompt_description": t("Live memory, balloon and virtio-mem: run it")},
            {
                "prompt_description": t(
                    "Proxmox memory hotplug, existing node: plan only (dry-run)"
                )
            },
            {"prompt_description": t("Proxmox memory hotplug, existing node: run it")},
            {"prompt_description": t("Mobile sync on Odoo 16-18: plan only (dry-run)")},
            {"prompt_description": t("Mobile sync on Odoo 16-18: run it")},
            {
                "prompt_description": t(
                    "Mobile sync on Odoo 16-18 and the plugged phone: run it"
                )
            },
            {
                "prompt_description": t(
                    "Call infrastructure on throwaway VMs: plan only (dry-run)"
                )
            },
            {"prompt_description": t("Call infrastructure on throwaway VMs: run it")},
            {
                "prompt_description": t(
                    "Apertus install on this machine: plan only (dry-run)"
                )
            },
            {"prompt_description": t("Apertus install on this machine: run it")},
        ]
        # Le cache n'est pas une descente : ni profondeur, ni hôte de départ.
        # Ses entrées sont donc traitées à part plutôt que pliées dans la
        # table des piles imbriquées. Le système est demandé d'abord : tous,
        # par défaut, un seul, ou ceux que l'écran de sélection coche.
        cache = {
            "5": "--dry-run",
            "6": "",
            "7": "--hors-ligne",
        }
        # ERPLibre Home non plus : une VM par système, ni profondeur ni hôte
        # de départ. Sa table est interrogée avant celle des piles, et le
        # système est demandé d'abord : tous, par défaut, un seul, ou ceux
        # que l'écran de sélection coche.
        erplibre_home = {
            "10": "--dry-run",
            "11": "",
        }
        # Le passage USB non plus : un deck simulé, ses domaines et une
        # Debian. 13 et 14, après le défaire, pour ne renuméroter aucune
        # entrée existante.
        usb = {
            "13": "--dry-run",
            "14": "",
        }
        # La mémoire à chaud non plus : une Debian, son ballon et son
        # virtio-mem. 15 et 16, à la suite, pour la même raison.
        memoire = {
            "15": "--dry-run",
            "16": "",
        }
        # La mémoire à chaud de Proxmox non plus : elle EMPRUNTE un nœud
        # existant, qu'il faut donc nommer, et n'y crée qu'une VM jetable.
        memoire_pve = {
            "17": "--dry-run",
            "18": "",
        }
        # La synchro mobile : des bases et des serveurs Odoo, et le téléphone
        # branché avec --appareil ; ni profondeur ni hôte de départ. 19 à 21,
        # après la mémoire à chaud de Proxmox.
        mobile_sync = {
            "19": "--dry-run",
            "20": "",
            "21": "--appareil",
        }
        # L'infrastructure d'appel : des VM Debian et Arch jetables, une par
        # scénario, système et moteur de conteneurs, ni profondeur ni hôte
        # de départ. 22 et 23, après la synchro mobile. Les courses sont
        # demandées d'abord : toutes, par défaut, une seule ou plusieurs,
        # puis combien à la fois, ou tout cela sur l'écran de sélection.
        call_infra = {
            "22": "--dry-run",
            "23": "",
        }
        # L'installation d'Apertus : aucune VM, un moteur, son service et un
        # modèle sur cette machine. 24 et 25, après l'infrastructure d'appel.
        apertus = {
            "24": "--dry-run",
            "25": "",
        }
        # Chaque choix : le script, et s'il faut demander d'où l'on part.
        scripts = {
            "1": ("deep_proxmox.py", True),
            "2": ("deep_proxmox.py", True),
            "3": ("deep_qemu.py", True),
            "4": ("deep_qemu.py", True),
            # 8 et 9, et non 5 et 6 : le cache occupe 5 à 7, et sa table est
            # interrogée AVANT celle-ci. Les y laisser aurait rendu les
            # entrées NixOS inatteignables — le menu aurait lancé le cache.
            "8": ("install_nixos.py", True),
            "9": ("install_nixos.py", True),
        }
        help_info = self.fill_help_info(choices)
        while True:
            status = click.prompt(help_info)
            print()
            if status == "0":
                return False
            if status in cache:
                # Aucun « --garder » : le script n'a pas cette option, et une
                # campagne sur un seul système laisse déjà ses VM jusqu'au
                # défaire.
                cible = self._longtest_cible(
                    "qemu_cache.py",
                    cache[status],
                    t("Which system?"),
                    "Every system, one after another",
                    self._longtest_systemes_cache,
                    tous_args="--distro tous",
                    garder=False,
                    option_liste="--distro",
                )
                if cible is not None:
                    self._longtest_run("qemu_cache.py", cible)
                continue
            if status in mobile_sync:
                self._longtest_run("mobile_sync.py", mobile_sync[status])
                continue
            if status in call_infra:
                cible = self._longtest_cible_call_infra(call_infra[status])
                if cible is not None:
                    self._longtest_run("call_infra.py", cible)
                continue
            if status in apertus:
                self._longtest_run("apertus_install.py", apertus[status])
                continue
            if status in erplibre_home:
                nom = "install_erplibre_home.py"
                cible = self._longtest_cible(
                    nom,
                    erplibre_home[status],
                    t("Which system?"),
                    "Every system, one after another",
                    self._longtest_systemes_erplibre_home,
                    option_liste="--only",
                    extras=lambda module: module.SYSTEME_EXTRAS,
                )
                if cible is not None:
                    self._longtest_run(nom, cible)
                continue
            if status in usb:
                self._longtest_run("usb_passthrough.py", usb[status])
                continue
            if status in memoire:
                self._longtest_run("qemu_memory.py", memoire[status])
                continue
            if status in memoire_pve:
                noeud = self._longtest_noeud_pve()
                if noeud:
                    self._longtest_run(
                        "pve_memory.py", noeud + " " + memoire_pve[status]
                    )
                continue
            if status in scripts:
                script, demander = scripts[status]
                if script == "install_nixos.py":
                    # Pas de profondeur : une seule machine, et la question
                    # est binaire — l'installation aboutit ou non.
                    args = self._longtest_depart_nixos() if demander else ""
                else:
                    # La profondeur est DEMANDÉE : c'est le réglage qui décide
                    # de la durée — au-delà de trois étages, tout est 15 à 30
                    # fois plus lent, et cinq se comptent en heures.
                    args = f"--depth {self._longtest_depth()}"
                    if demander:
                        args += self._longtest_depart(script)
                if status in ("1", "3", "8"):
                    args += " --dry-run"
                self._longtest_run(script, args)
            elif status == "12":
                self._longtest_defaire()
            else:
                print(t("Command not found !"))

    def _longtest_defaire(self):
        """Défaire, chaque pile la sienne.

        Les deux scripts partagent le dossier des rapports mais chacun ne
        connaît que les siens : lancer les deux ne peut pas faire détruire à
        l'un ce que l'autre a créé.

        Le script demande « OUI » avant de détruire, mais il LISTE d'abord :
        on lui fait faire cette liste à blanc pour qu'un choix d'une touche ne
        mène pas directement à un « qm destroy --purge ».
        """
        for script in SCRIPTS_DEFAISABLES:
            self._longtest_run(script, "--detruire --dry-run", demander=False)
            if self._is_yes(input(f"\n{t('Destroy all that? (y/N): ')}")):
                self._longtest_run(script, "--detruire", demander=False)

    def _longtest_depart_nixos(self):
        """D'où part l'installation : une VM neuve, ou une machine NixOS
        qu'on possède déjà.

        La question n'est pas celle des descentes — il n'y a pas d'étage ici,
        et un hôte fourni doit DÉJÀ porter NixOS : le script y installe
        ERPLibre, il n'y installe pas le système.
        """
        print(f"\n{t('Where does the install run?')}")
        print(f"  [1] {t('Create a fresh NixOS VM')} *")
        print(f"  [2] {t('Use a NixOS machine you already have')}")
        if input(t("Choice (1-2, default 1): ")).strip() != "2":
            return ""
        hote = self._longtest_hote_manuel()
        if hote:
            return self._longtest_args_hote(hote)
        print(t("Cancelled."))
        return ""

    def _longtest_depart(self, script):
        """D'où part la descente : une VM neuve, ou un hôte qu'on a déjà.

        Créer une machine de tête pour héberger un hyperviseur qu'on possède
        déjà coûte cinq minutes ET un étage d'imbrication — donc de la
        lenteur, puisque c'est justement elle qu'on mesure.

        L'hôte déjà retenu est proposé sans qu'on ait à le rechercher : c'est
        `_pve_host(ask=False)`, qui ne demande rien et ne dit rien s'il n'y en
        a pas.
        """
        connu = None
        if script == "deep_proxmox.py":
            try:
                connu = self._pve_host(ask=False)
            except Exception:  # noqa: BLE001 - une préférence illisible
                connu = None
        print(f"\n{t('Where does the descent start?')}")
        print(f"  [1] {t('Create a fresh QEMU VM as level one')} *")
        if connu:
            print(f"  [2] {t('Start from:')} {self._pve_label(connu)}")
        print(f"  [3] {t('Start from another existing host')}")
        choix = input(t("Choice (1-3, default 1): ")).strip()
        if choix == "2" and connu:
            return self._longtest_args_hote(connu)
        if choix == "3":
            hote = (
                self._pve_pick_host()
                if script == "deep_proxmox.py"
                else self._longtest_hote_manuel()
            )
            if hote:
                return self._longtest_args_hote(hote)
            print(t("Cancelled."))
        return ""

    def _longtest_noeud_pve(self):
        """Les options du nœud Proxmox que pve_memory.py emprunte, ou "".

        Le test n'a pas de repli : sans nœud, il n'y a rien à lancer, et le
        menu le dit plutôt que de laisser le script refuser. Le nœud retenu
        par le menu Proxmox est proposé d'abord. Un nœud sans pont est refusé
        par le script ; « --creer-pont » n'est ajouté que sur un oui explicite,
        parce qu'il écrit dans la configuration réseau du nœud.
        """
        try:
            connu = self._pve_host(ask=False)
        except Exception:  # noqa: BLE001 - une préférence illisible
            connu = None
        hote = None
        if connu:
            print(f"\n  {t('Node:')} {self._pve_label(connu)}")
            if self._is_yes(input(t("Use this node? (Y/n): ")) or "y"):
                hote = connu
        if not hote:
            hote = self._pve_pick_host()
        if not hote:
            print(t("Cancelled."))
            return ""
        args = self._longtest_args_hote(hote)
        question = t("Create an internal bridge if the node has none? (y/N): ")
        if self._is_yes(input(question)):
            args += " --creer-pont"
        return args

    @staticmethod
    def _longtest_args_hote(hote):
        """Les options que le script attend, à partir d'un dict d'hôte."""
        args = f" --hote {hote['target']}"
        if hote.get("jump"):
            args += f" --jump {hote['jump']}"
        return args

    def _longtest_hote_manuel(self):
        """Un hôte libvirt de départ, saisi à la main.

        Pas de sélecteur vérifié comme pour Proxmox : ce qu'on veut ici, c'est
        un hôte qui porte KVM, et c'est le script qui le CONSTATE au premier
        contrôle — /dev/kvm et l'imbrication — plutôt que le menu qui le
        suppose.
        """
        cible = input(t("Address (user@host, blank = cancel): ")).strip()
        if not cible:
            return None
        return {
            "target": cible,
            "jump": input(t("SSH jump host (blank = none): ")).strip(),
        }

    def _longtest_depth(self):
        """Profondeur demandée, trois par défaut : une réponse vide ou qui
        n'est pas un entier positif vaut trois.

        Les trois premiers étages tiennent en une demi-heure ; au-delà, tout
        est 15 à 30 fois plus lent, le quatrième se compte en heures et les
        suivants en jours. Un défaut plus haut promettrait ce qu'aucune
        machine ne tient.
        """
        brut = input(f"{t('Depth (default 3): ')}").strip()
        return int(brut) if brut.isdigit() and int(brut) > 0 else 3
