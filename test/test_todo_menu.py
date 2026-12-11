#!/usr/bin/env python3
# © 2021-2026 TechnoLibre (http://www.technolibre.ca)
# License AGPL-3.0 or later (http://www.gnu.org/licenses/agpl)

"""Le menu Execute : les numéros affichés mènent-ils où ils le disent ?

Le menu est écrit deux fois — une f-string qui affiche « [7] … », et une
chaîne d'`elif status == "7"` qui dispatche. Rien ne les reliait : insérer une
entrée au milieu oblige à décaler les deux à la main, et une seule erreur
envoie l'utilisateur dans le mauvais écran sans que rien ne proteste.

Ce test relit les deux et les apparie. Il ne juge pas le contenu du menu :
ajouter, retirer ou réordonner reste libre, tant que l'affichage et le
dispatch racontent la même histoire.
"""

import ast
import contextlib
import json
import re
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.append(str(Path(__file__).resolve().parent.parent))

from script.setops import console, engine, state  # noqa: E402
from script.setops import runbooks as registre  # noqa: E402

TODO_DIR = Path(__file__).resolve().parent.parent / "script" / "todo"
TODO_PY = TODO_DIR / "todo.py"

# « [12] {t("Deploy - …")} » en début de ligne, dans la f-string du menu.
RE_SHOWN = re.compile(r'^\[(\d+)\] \{t\("([^"]+)"\)\}', re.M)
# « elif status == "12": » suivi de « status = self.prompt_execute_deploy() »
RE_DISPATCH = re.compile(r'elif status == "(\d+)":\s*\n\s*status = self\.(\w+)\(\)')


def t_introuvable():
    """Le « commande introuvable » du menu, dans la langue du processus.

    Lu par t() plutôt qu'écrit en dur : la chaîne porte sa traduction et son
    icône, et régler la langue ici réécrirait EL_LANG dans env_var.sh.
    """
    from script.todo import todo_i18n

    return todo_i18n.t("Command not found !")


def prompt_execute_source():
    """Le corps de prompt_execute(), affichage et dispatch compris."""
    source = TODO_PY.read_text(encoding="utf-8")
    start = source.index("def prompt_execute(self):")
    # Jusqu'à la méthode SUIVANTE, quelle qu'elle soit : une méthode insérée
    # après prompt_execute ne doit pas entrer dans le corps analysé.
    end = source.index("\n    def ", start)
    return source[start:end]


class TestExecuteMenuNumbering(unittest.TestCase):
    def setUp(self):
        self.body = prompt_execute_source()
        # [0] Retour est traité par le « if status == "0" » qui précède la
        # chaîne d'elif : il s'affiche mais n'a pas de branche de dispatch.
        self.shown = [
            (int(num), label)
            for num, label in RE_SHOWN.findall(self.body)
            if num != "0"
        ]
        self.dispatch = [
            (int(num), method) for num, method in RE_DISPATCH.findall(self.body)
        ]

    def test_the_menu_was_actually_parsed(self):
        # Si la forme du menu change, ce test doit tomber ici plutôt que de
        # déclarer « tout va bien » sur une liste vide.
        self.assertGreater(len(self.shown), 5)
        self.assertEqual(len(self.shown), len(self.dispatch))

    def test_zero_is_handled_before_the_elif_chain(self):
        self.assertIn('if status == "0":', self.body)

    def test_numbering_is_contiguous_from_one(self):
        numbers = [num for num, _ in self.shown]
        self.assertEqual(numbers, list(range(1, len(numbers) + 1)))

    def test_every_shown_entry_has_the_matching_dispatch(self):
        self.assertEqual(
            [num for num, _ in self.shown],
            [num for num, _ in self.dispatch],
        )

    def test_no_dispatch_branch_is_unreachable(self):
        shown = {num for num, _ in self.shown}
        for num, method in self.dispatch:
            self.assertIn(
                num,
                shown,
                f"la branche [{num}] -> {method} n'est affichée nulle part",
            )

    # Chaque entrée du menu et la méthode qu'elle DOIT atteindre, par le début
    # de son libellé. Sans cette table, le test ne vérifie que l'alignement des
    # numéros — et laisse passer le défaut même qu'une renumérotation produit :
    # une entrée qui garde son rang mais atterrit dans le mauvais écran.
    #
    # Une renumérotation, l'opération risquée, ne touche PAS cette table. Ajouter
    # ou retirer une entrée demande d'y toucher, et c'est voulu : c'est le seul
    # moment où quelqu'un doit dire où mène la nouvelle entrée.
    EXPECTED = {
        "Code": "prompt_execute_code",
        "Config": "prompt_execute_config",
        "Run": "prompt_execute_instance",
        "Test": "prompt_execute_test",
        "Process": "prompt_execute_process",
        "Uninstall": "prompt_execute_uninstall",
        "Image Odoo": "prompt_execute_image_db",
        "Analyse module": "prompt_execute_module_analysis",
        "Python": "prompt_execute_python",
        "Git repository": "prompt_execute_git",
        "Coverage": "prompt_execute_coverage",
        "Database": "prompt_execute_database",
        "Analyse": "prompt_execute_analyse",
        "Transform data": "prompt_execute_transform",
        "Shell": "prompt_execute_shell",
        "Doc": "prompt_execute_doc",
        "GPT code": "prompt_execute_gpt_code",
        "Automation": "prompt_execute_function",
        "Deploy": "prompt_execute_deploy",
        "Devstack": "prompt_execute_devstack",
        "Network": "prompt_execute_network",
        "Security": "prompt_execute_security",
        "Docker / Podman": "prompt_execute_container",
        "System": "prompt_execute_system",
        "Mobile": "prompt_execute_mobile",
        "ERPLibre Home": "prompt_execute_streamdeck",
    }

    def _entry_key(self, label):
        """« Doc - Documentation search » -> « Doc »."""
        return label.split(" - ", 1)[0].strip()

    def test_every_entry_reaches_the_method_it_names(self):
        dct_dispatch = dict(self.dispatch)
        for num, label in self.shown:
            key = self._entry_key(label)
            self.assertIn(
                key,
                self.EXPECTED,
                f"entrée [{num}] « {label} » absente de EXPECTED :"
                " déclarez où elle mène",
            )
            self.assertEqual(
                dct_dispatch.get(num),
                self.EXPECTED[key],
                f"[{num}] « {label} » mène à"
                f" {dct_dispatch.get(num)} au lieu de {self.EXPECTED[key]}",
            )

    def test_expected_table_has_no_stale_entry(self):
        # Une entrée retirée du menu doit sortir d'EXPECTED, sinon la table
        # devient un cimetière qui ne protège plus rien.
        shown_keys = {self._entry_key(label) for _, label in self.shown}
        self.assertEqual(set(self.EXPECTED) - shown_keys, set())


class MenuCoherence:
    """Socle : un menu écrit en liste de dictionnaires est-il cohérent ?

    Ce piège-là ne dépend pas du menu : seules les entrées
    « prompt_description » consomment un numéro (les « section » sont des
    titres), et le dispatch les renumérote à la main. Insérer une entrée avant
    la dernière décale tout ce qui suit sans que rien ne proteste — c'est
    arrivé en ajoutant l'émulateur Android avant « List available images ».

    Depuis que les menus vivent dans leurs propres fichiers (le refactor de
    todo.py), ce socle sert DEUX menus : QEMU/KVM et Proxmox. Un troisième
    n'aura qu'à déclarer ses quatre attributs.

    Une entrée peut aussi porter sa destination dans « method » plutôt que
    dans un « elif status » numéroté. Elle échappe alors à la renumérotation
    par construction, et EXPECTED la vérifie contre cette clé.

    À déclarer par la sous-classe : SOURCE (le fichier), ENTRY (la ligne
    « def prompt_execute_… »), END (le membre suivant, qui borne la lecture) et
    EXPECTED (où mène chaque entrée, par le début de son libellé).
    """

    SOURCE = None
    ENTRY = ""
    END = ""
    EXPECTED = {}
    MINIMUM = 10

    RE_ENTRY = re.compile(r'"(section|prompt_description)": t\(\s*\n?\s*"([^"]+)"')
    # Une entrée dont le libellé vient d'une CONSTANTE, et non d'un littéral.
    # Sans cette forme, `RE_ENTRY` ne la voyait pas : elle n'était ni
    # numérotée, ni exigée dans EXPECTED — le contrôle la sautait en silence.
    RE_ENTRY_CONSTANTE = re.compile(
        r'"(section|prompt_description)": t\(\s*\n?\s*'
        r"([A-Za-z_][\w]*\.[A-Z][\w]*)\s*\)"
    )
    # Toute occurrence, quelle que soit la forme du libellé : c'est ELLE qui
    # dit combien d'entrées le menu porte, et donc combien les deux formes
    # ci-dessus doivent en retrouver.
    RE_ENTRY_BRUTE = re.compile(r'"(section|prompt_description)":')
    # Un titre de section en LITTÉRAL nu : un nom propre — « Python » — se
    # lit pareil dans les deux langues et ne passe pas par t(). Seule une
    # section le peut ; une entrée nue reste une forme que la lecture refuse.
    RE_SECTION_NUE = re.compile(r'"(section)": "([^"]+)"')
    # Les constantes qu'un menu peut nommer. Une constante absente d'ici fait
    # ÉCHOUER la lecture plutôt que de disparaître du compte.
    CONSTANTES = {}
    # Les lignes de COMMENTAIRE entre le « elif » et l'appel sont sautées :
    # une entrée expliquée devenait invisible pour ce test, qui annonçait alors
    # « 18 affichées, 17 dispatchées » sans qu'aucune entrée ne manque. Un test
    # ne doit pas dépendre de l'endroit où quelqu'un met un commentaire.
    RE_DISPATCH_CALL = re.compile(
        r'(?:el)?if status == "(\d+)":\s*\n(?:\s*#.*\n)*'
        r"\s*(?:status = )?self\.(\w+)\("
    )
    # Une entrée qui porte sa destination dans « method » se dispatche seule,
    # par le repli générique. Elle n'a pas de numéro dans le code, donc aucune
    # renumérotation ne peut la désaligner : c'est le seul moyen de placer une
    # entrée codée en dur APRÈS des entrées venues de la configuration, dont
    # le nombre n'est pas connu à la lecture du source.
    RE_SELF_DISPATCH = re.compile(
        r'"prompt_description": t\(\s*\n?\s*"([^"]+)"\s*\)?,?\s*\n'
        r'\s*"method": "(\w+)"'
    )
    # La même chose, libellé porté par une constante. Sans elle, l'entrée
    # passait pour numérotée alors qu'aucun numéro ne la dispatche.
    RE_SELF_DISPATCH_CONSTANTE = re.compile(
        r'"prompt_description": t\(\s*\n?\s*'
        r"([A-Za-z_][\w]*\.[A-Z][\w]*)\s*\)\s*,?\s*\n"
        r'\s*"method": "(\w+)"'
    )
    # Le point où les entrées de todo.json entrent dans la liste. C'est LUI
    # qui coupe, et non le premier « get_config » venu : un menu peut lire une
    # préférence avant de bâtir ses choix, sans que le rang de rien ne bouge.
    RE_CONFIG_GRAFT = re.compile(
        r"choices\.extend\(|choices = self\.config_file\.get_config\("
    )

    def setUp(self):
        source = self.SOURCE.read_text(encoding="utf-8")
        start = source.index(self.ENTRY)
        end = source.index(self.END, start)
        self.body = source[start:end]
        self.self_dispatch = dict(self.RE_SELF_DISPATCH.findall(self.body))
        for nom, methode in self.RE_SELF_DISPATCH_CONSTANTE.findall(self.body):
            self.assertIn(nom, self.CONSTANTES, nom)
            self.self_dispatch[self.CONSTANTES[nom]] = methode
        num = 0
        self.shown = []
        for kind, label in self._entrees():
            if kind == "prompt_description":
                num += 1
                self.shown.append((num, label))
        self.numbered = [
            (n, label) for n, label in self.shown if label not in self.self_dispatch
        ]
        self.dispatch = [
            (int(n), m) for n, m in self.RE_DISPATCH_CALL.findall(self.body)
        ]

    def _entrees(self):
        """(genre, libellé) de chaque entrée du menu, dans l'ordre du source.

        Les deux formes de libellé — un littéral, une constante nommée — sont
        lues à leur position. Une TROISIÈME forme ferait ÉCHOUER la lecture :
        un contrôle qui saute ce qu'il ne comprend pas est vert le jour où il
        devrait être rouge, et c'est ainsi qu'une entrée est restée hors du
        compte pendant toute une livraison.
        """
        vues = []
        for prise in self.RE_ENTRY.finditer(self.body):
            vues.append((prise.start(), prise.group(1), prise.group(2)))
        for prise in self.RE_SECTION_NUE.finditer(self.body):
            vues.append((prise.start(), prise.group(1), prise.group(2)))
        for prise in self.RE_ENTRY_CONSTANTE.finditer(self.body):
            nom = prise.group(2)
            self.assertIn(
                nom,
                self.CONSTANTES,
                f"« {nom} » nomme un libellé que ce contrôle ne sait pas"
                " résoudre : déclarez-le dans CONSTANTES",
            )
            vues.append((prise.start(), prise.group(1), self.CONSTANTES[nom]))
        attendues = len(self.RE_ENTRY_BRUTE.findall(self.body))
        self.assertEqual(
            attendues,
            len(vues),
            f"{attendues} entrées dans le menu, {len(vues)} lues : une forme"
            " de libellé échappe à ce contrôle",
        )
        return [(genre, label) for _pos, genre, label in sorted(vues)]

    def test_the_menu_was_actually_parsed(self):
        """Sur une liste vide, tout test passe : mieux vaut tomber ici."""
        self.assertGreater(len(self.shown), self.MINIMUM)
        self.assertEqual(len(self.numbered), len(self.dispatch))

    def test_numbering_is_contiguous_from_one(self):
        self.assertEqual(
            [n for n, _ in self.shown],
            list(range(1, len(self.shown) + 1)),
        )

    def test_every_shown_entry_has_the_matching_dispatch(self):
        self.assertEqual([n for n, _ in self.numbered], [n for n, _ in self.dispatch])

    def _key(self, label):
        for key in self.EXPECTED:
            if label.startswith(key):
                return key
        return label

    def test_every_entry_reaches_the_method_it_names(self):
        dct = dict(self.dispatch)
        for num, label in self.shown:
            key = self._key(label)
            self.assertIn(
                key,
                self.EXPECTED,
                f"entrée [{num}] « {label} » absente d'EXPECTED :"
                " déclarez où elle mène",
            )
            atteint = self.self_dispatch.get(label, dct.get(num))
            self.assertEqual(
                atteint,
                self.EXPECTED[key],
                f"[{num}] « {label} » mène à {atteint} au lieu de {self.EXPECTED[key]}",
            )

    def test_expected_table_has_no_stale_entry(self):
        keys = {self._key(label) for _, label in self.shown}
        self.assertEqual(set(self.EXPECTED) - keys, set())

    # Un numéro d'entrée écrit EN DUR dans un message d'aide. Rien ne le
    # relie à la liste : insérer une entrée au-dessus décale la cible, le
    # message continue de s'afficher, et il envoie désormais ailleurs.
    # La table est déclarative comme EXPECTED — un renvoi non déclaré est
    # un échec, sans quoi le prochain échapperait au contrôle.
    RENVOIS = {}
    # « \bt( » et non « t( » : sans la frontière, le motif attrape la fin
    # de « print( » et prend tout message imprimé pour un texte traduit.
    RE_RENVOI = re.compile(
        r"""\bt\(\s*\n?\s*["']([^"']*\[(\d+)\][^"']*)["']"""
    )
    # « Select [2]: » n'est PAS un renvoi : c'est le défaut de la question
    # même qui l'affiche, tenu par le « or "2" » qui la suit. Il ne désigne
    # l'entrée d'aucun autre écran, donc aucune table n'a à le déclarer.
    # « Choice [1]: » et « Filter [1]: » sont la même invite sous un autre
    # mot : un mot seul, puis le défaut entre crochets.
    RE_DEFAUT = re.compile(r"^\w+ \[\d+\]: $")

    def _renvois(self, source):
        return [
            (message, int(numero))
            for message, numero in self.RE_RENVOI.findall(source)
            if not self.RE_DEFAUT.match(message)
        ]

    def _entrees_par_numero(self):
        return {n: label for n, label in self.shown}

    def test_every_hardcoded_entry_number_points_where_it_means(self):
        source = self.SOURCE.read_text(encoding="utf-8")
        par_numero = self._entrees_par_numero()
        vus = set()
        for message, numero in self._renvois(source):
            vus.add((message, numero))
            self.assertIn(
                (message, numero),
                set(self.RENVOIS),
                f"« {message} » renvoie à [{numero}] et n'est pas déclaré :"
                " dire vers quelle entrée il pointe",
            )
            vise = par_numero.get(numero, "")
            self.assertTrue(
                vise.startswith(self.RENVOIS[(message, numero)]),
                f"« {message} » renvoie à [{numero}], qui est désormais"
                f" « {vise} » et non « {self.RENVOIS[(message, numero)]} »",
            )

    def test_no_stale_hardcoded_reference_is_declared(self):
        """Un renvoi déclaré que le code n'écrit plus laisse croire qu'un
        message est tenu alors qu'il a disparu."""
        source = self.SOURCE.read_text(encoding="utf-8")
        vus = set(self._renvois(source))
        self.assertEqual(set(), set(self.RENVOIS) - vus)

    def test_self_dispatched_entries_name_a_real_method(self):
        """« method » est une chaîne : rien ne la relie au code sans ceci."""
        from script.todo.todo import TODO

        for label, method in self.self_dispatch.items():
            self.assertTrue(
                hasattr(TODO, method),
                f"« {label} » mène à {method}, qui n'existe pas",
            )

    def test_no_numbered_entry_follows_the_config_entries(self):
        """Une entrée codée en dur posée APRÈS les entrées de todo.json
        décale son propre rang du nombre d'entrées de configuration, que ce
        fichier ne peut pas connaître : son « elif status » atteint alors le
        voisin, et l'alignement numéro/dispatch reste vert. Le garde exige
        donc que tout ce qui suit la configuration porte « method », la seule
        forme dont le rang n'entre pas dans le calcul.
        """
        greffe = self.RE_CONFIG_GRAFT.search(self.body)
        coupe = greffe.start() if greffe else -1
        if coupe < 0:
            # Menu sans greffe de configuration : rien à contraindre. Le
            # contrôle positif plus bas prouve que la règle mord ailleurs.
            return
        for found in self.RE_ENTRY.finditer(self.body):
            if found.start() < coupe or found.group(1) != "prompt_description":
                continue
            self.assertIn(
                found.group(2),
                self.self_dispatch,
                f"« {found.group(2)} » suit les entrées de todo.json :"
                ' déclarez-la par "method", son numéro affiché n\'est pas'
                " celui que compte ce fichier",
            )


class TestLaParitéProxmox(unittest.TestCase):
    """Le menu Proxmox tient deux capacités que son vis-à-vis porte.

    Changer l'état d'une VM, que QEMU/KVM offre dans « Lister les VM », et
    accepter les commandes ajoutées par todo.json. Deux menus qui gèrent des
    machines et divergent sur ce point obligent à savoir lequel on a ouvert
    avant de savoir ce qu'on peut y faire.
    """

    @classmethod
    def setUpClass(cls):
        cls.src = (TODO_DIR / "proxmox_menu.py").read_text(encoding="utf-8")

    def test_the_list_offers_to_change_the_state(self):
        self.assertIn("_pve_change_state", self.src)
        import sys

        sys.argv = ["todo.py"]
        from script.todo.todo import TODO as CLASSE

        self.assertTrue(callable(CLASSE._pve_change_state))

    def test_the_list_offers_the_detail_of_one_vm(self):
        """La liste rend cinq colonnes ; « qm status --verbose » en rend
        bien plus, et c'est le seul endroit du dépôt qui le demande.

        Le bâtisseur existait sans appelant : écrit, jamais câblé, donc
        invisible à l'usage — un écran ne dit pas ce qu'il ne montre pas.
        """
        import sys

        sys.argv = ["todo.py"]
        from script.proxmox import proxmox_deploy as pve
        from script.todo.todo import TODO as CLASSE

        self.assertIn("_pve_detail", self.src)
        self.assertTrue(callable(CLASSE._pve_detail))
        self.assertIn("status_cmd", self.src)
        self.assertIn("--verbose", pve.status_cmd(1))

    def test_typing_2_in_the_list_really_runs_the_detail(self):
        """L'entrée est IMPRIMÉE : la garde structurelle ne voit pas qu'elle
        mène nulle part.

        Une entrée affichée dont la répartition ne reconnaît pas le numéro
        rend la main sans un mot — l'écran promet alors une action qui
        n'existe pas. Chercher la méthode dans le source ne voit rien de
        cela : le numéro peut ne plus lui mener.
        """
        import builtins
        import io as _io
        import sys
        from contextlib import redirect_stdout

        sys.argv = ["todo.py"]
        from script.todo.todo import TODO as CLASSE

        todo = CLASSE.__new__(CLASSE)
        vms = [
            {
                "vmid": 142,
                "name": "vm-essai",
                "status": "running",
                "mem": "2048",
                "disk": "12G",
            }
        ]
        jouees = []
        todo._pve_vms = lambda: list(vms)
        todo._pve_show = lambda cmd, timeout=120, quiet=False: (
            jouees.append(cmd) or (0, "")
        )
        saisies = iter(["2", "1"])
        vrai = builtins.input
        builtins.input = lambda *_a, **_k: next(saisies)
        try:
            with redirect_stdout(_io.StringIO()):
                todo._pve_list()
        finally:
            builtins.input = vrai
        self.assertEqual(["qm status 142 --verbose"], jouees)

    def test_the_detail_reuses_the_list_it_was_called_from(self):
        """Redemander « qm list » renumérote sur une liste qui peut avoir
        changé, et le numéro tapé porte alors sur la voisine.

        L'épreuve APPELLE le détail avec une liste et regarde ce que le
        choisisseur reçoit : lire « vms=vms » dans le source rougirait sur
        un argument renommé et resterait vert sur un passage qui n'arrive
        pas jusqu'au choisisseur.
        """
        import sys

        sys.argv = ["todo.py"]
        from script.todo.todo import TODO as CLASSE

        liste = [{"vmid": "701", "name": "banc-fictif", "status": "running"}]
        recus = []
        todo = CLASSE()
        # Rendre None arrête le détail avant l'affichage : seul le passage
        # de la liste est en jeu ici, et rien ne part vers l'hôte.
        # Tout ce que reçoit le choisisseur, positionnel ou nommé : la
        # liste doit ARRIVER, et le nom du paramètre peut changer sans que
        # cette épreuve ait son mot à dire.
        todo._pve_pick_vm = lambda *a, **kw: (
            recus.append(list(a) + list(kw.values())) or None
        )
        todo._pve_detail(vms=liste)
        self.assertEqual(1, len(recus), "le choisisseur n'est pas appelé")
        self.assertIn(liste, recus[0])

    def test_a_clean_shutdown_comes_before_pulling_the_plug(self):
        # « shutdown » laisse Odoo fermer ses connexions PostgreSQL ; « stop »
        # coupe le courant. L'ordre des choix est la seule chose qui le dit.
        self.assertLess(
            self.src.index("shutdown (clean)"),
            self.src.index("stop (pulls the plug)"),
        )

    def test_the_menu_reads_its_extra_commands_from_todo_json(self):
        # Que le menu les JOUE, numéro tapé, est prouvé par
        # TestLaGreffeEstJouable, qui balaie tous les menus greffés.
        self.assertIn('get_config("proxmox_from_makefile")', self.src)


class TestLesIconesDuMenuProxmox(unittest.TestCase):
    """L'icône vit DANS la chaîne traduite, et les deux langues la portent.

    Une entrée sans icône se perd dans une liste de dix-neuf : l'œil s'y
    repère par le pictogramme avant de lire. Le même pictogramme dit la même
    chose partout dans l'outil — 📋 liste, 🧹 nettoie, 📊 mesure — et ce
    tableau est ce qui l'empêche de dériver d'un menu à l'autre.
    """

    ICONES = {
        "Deploy a VM on the Proxmox host": "🚀",
        "Preview a deployment (dry-run, nothing sent)": "🔍",
        "Download a cloud image on the host": "📥",
        "Reopen install monitoring (last run / history)": "📈",
        "List VMs (qm list)": "📋",
        "Show a VM IP address": "🌐",
        "Open the console on a VM": "🖥",
        "Resize a VM disk": "📐",
        "Delete VM(s)": "🗑",
        "Clean up (orphan disks)": "🧹",
        "Test a VM (open Odoo in a CLI browser)": "🧪",
        "Statistics (host and VMs)": "📊",
        "SSH configuration (~/.ssh/config, ProxyJump)": "🔑",
        "Remote desktop tunnel (VNC/RDP over SSH)": "🖥",
        "Android emulator (start, tunnel, scrcpy)": "📱",
        "USB devices (Stream Deck)": "🔌",
        "List available images and their specs": "🗂",
        "Proxmox - example sequence (dry-run)": "🎬",
        "Change the Proxmox host": "🔀",
        "Host": "🏠",
    }

    def test_chaque_entree_porte_son_icone(self):
        from script.todo import todo_i18n

        for cle, icone in self.ICONES.items():
            entree = todo_i18n.TRANSLATIONS[cle]
            for langue in ("fr", "en"):
                self.assertTrue(
                    entree[langue].startswith(icone),
                    f"« {cle} » ({langue}) ne commence pas par {icone} :"
                    f" {entree[langue]}",
                )

    def test_le_menu_affiche_bien_ces_entrees(self):
        """Le tableau ci-dessus ne vaut que s'il décrit le menu RÉEL : une
        entrée renommée le laisserait figer une icône que personne ne voit."""
        src = (TODO_DIR / "proxmox_menu.py").read_text(encoding="utf-8")
        for cle in self.ICONES:
            # La chaîne SEULE : une entrée longue s'écrit « t( » sur une
            # ligne et sa chaîne sur la suivante, et chercher l'appel entier
            # ne trouverait que les courtes.
            self.assertIn(f'"{cle}"', src, f"« {cle} » n'est plus dans le menu")


class TestLArbreDesMenus(unittest.TestCase):
    """L'écran de télémétrie lit le CODE, pas la classe assemblée.

    `build_code_tree()` parse un fichier et n'y prend que la première classe.
    Depuis le découpage, les menus QEMU/KVM et Proxmox vivent dans des mixins :
    leur colonne avait disparu de cet écran — les commandes s'exécutaient
    toujours, mais on ne pouvait plus les lancer de là ni les lire. C'est ce
    que « il manque plein d'informations qu'il y avait avant » désignait.
    """

    @classmethod
    def setUpClass(cls):
        from script.todo.todo_telemetry import build_code_tree

        cls.arbre = build_code_tree()

    def _noeud(self, libelle, noeud=None):
        noeud = noeud if noeud is not None else self.arbre
        if noeud.get("label") == libelle:
            return noeud
        for enfant in noeud.get("children") or []:
            trouve = self._noeud(libelle, enfant)
            if trouve:
                return trouve
        return None

    def test_the_tree_is_built_at_all(self):
        self.assertIsNotNone(self.arbre)

    def test_the_mixin_files_come_from_the_imports(self):
        # Lus dans les imports de todo.py : un mixin ajouté demain apparaît
        # sans qu'on pense à l'inscrire ici.
        from script.todo.todo_telemetry import _mixin_files

        noms = {f.name for f in _mixin_files(TODO_DIR / "todo.py")}
        self.assertIn("qemu_menu.py", noms)
        self.assertIn("proxmox_menu.py", noms)

    def test_the_qemu_column_carries_its_commands(self):
        noeud = self._noeud("QEMU/KVM")
        self.assertIsNotNone(noeud, "colonne QEMU/KVM absente de l'arbre")
        self.assertGreaterEqual(len(noeud.get("children") or []), 15)

    def test_the_proxmox_column_too(self):
        noeud = self._noeud("Proxmox VE")
        self.assertIsNotNone(noeud, "colonne Proxmox VE absente de l'arbre")
        self.assertGreaterEqual(len(noeud.get("children") or []), 15)

    def test_the_breadcrumb_names_the_proxmox_menu(self):
        # Sans étiquette, le fil d'Ariane sautait le menu Proxmox : on lisait
        # « TODO › Execute › Deploy » en étant deux niveaux plus bas.
        import sys

        sys.argv = ["todo.py"]
        from script.todo.todo import TODO as CLASSE

        self.assertIn("prompt_execute_proxmox", CLASSE._MENU_LABELS)


class TestQemuMenuNumbering(MenuCoherence, unittest.TestCase):
    """Le menu QEMU/KVM, désormais dans script/todo/qemu_menu.py."""

    SOURCE = TODO_DIR / "qemu_menu.py"
    ENTRY = "def prompt_execute_qemu(self):"
    END = "def _qemu_stats(self):"

    # Où mène chaque entrée, par le début de son libellé. Une renumérotation ne
    # touche PAS cette table ; ajouter une entrée l'exige, et c'est le seul
    # moment où quelqu'un doit dire où elle mène.
    EXPECTED = {
        "Deploy VM(s)": "_qemu_deploy",
        "Preview a deployment": "_qemu_deploy",
        "Download a cloud image only": "_qemu_download_image",
        "Reopen": "_qemu_reopen_monitor",
        "List VMs": "_qemu_list_vms",
        "Show a VM IP address": "_qemu_show_ip",
        "Open the console on a VM": "_qemu_console",
        "Resize a VM disk": "_qemu_resize_disk",
        "Delete VM(s)": "_qemu_delete_vm",
        "Reinstall QEMU/libvirt": "_qemu_reinstall_host",
        "Clean up QEMU": "_qemu_cleanup",
        "Remove orphan DHCP reservations": "_qemu_ip_reservation_cleanup",
        "Test": "_qemu_test_vm",
        "Statistics": "_qemu_stats",
        "SSH configuration": "_qemu_ssh_config_menu",
        "Remote desktop tunnel": "_qemu_tunnel_menu",
        "Android emulator": "_qemu_emulator_menu",
        "List available images": "_qemu_list_images",
        "Recover files from a VM disk (libguestfs)": "_qemu_recover_files",
        "Diagnostics (report to share)": "_qemu_diagnostics",
        "Show the libvirt network state": "_qemu_network_status",
        "Recreate the VM subnet": "_qemu_network_recreate",
        "USB devices": "_qemu_usb_menu",
        "KSM memory sharing": "_qemu_ksm_menu",
    }


class TestQemuUsbMenuNumbering(MenuCoherence, unittest.TestCase):
    """Le sous-menu USB de QEMU/KVM, dans script/todo/qemu_usb_menu.py :
    trois sections, neuf entrées."""

    SOURCE = TODO_DIR / "qemu_usb_menu.py"
    ENTRY = "def _qemu_usb_menu(self):"
    END = "def _qemu_usb_capture("
    MINIMUM = 6

    EXPECTED = {
        "List the USB devices": "_qemu_usb_list",
        "Attach a USB device": "_qemu_usb_attach",
        "Detach a USB device": "_qemu_usb_detach",
        "Show the USB devices of a VM": "_qemu_usb_show",
        "Open virt-viewer": "_qemu_usb_viewer",
        "Enable SPICE USB redirection": "_qemu_usb_enable_spice",
        "Disable SPICE USB redirection": "_qemu_usb_disable_spice",
        "Auto-reattach on replug": "_qemu_usb_autoreattach",
        "Restart a USB device": "_qemu_usb_restart",
    }


class TestContainerMenuNumbering(MenuCoherence, unittest.TestCase):
    """Le menu Docker / Podman, dont les sections ne consomment pas de
    numéro : la section des bases, ajoutée en fin, ne doit rien décaler."""

    SOURCE = TODO_DIR / "container_menu.py"
    ENTRY = "def prompt_execute_container(self):"
    END = "def _container_libelle_moteur(self, nom):"

    # Les messages d'aide qui nomment une entrée de ce menu par son numéro.
    RENVOIS = {
        # Le motif retient le DERNIER numéro d'un message qui en porte
        # plusieurs : c'est celui-là que la table déclare.
        (
            "See [1] Diagnostic, then [3] or [4] to install.",
            4,
        ): "Install Podman",
        ("See [1] Diagnostic, then [2] Service.", 2): "Service",
        ("See [12] Compose to start it.", 12): "Compose",
        (
            "then its uncompressed content: see [15] instead.",
            15,
        ): "Restore a .zip backup",
    }

    EXPECTED = {
        "Diagnostic": "_container_diagnostic",
        "Service": "_container_service",
        "Install Docker": "_container_install",
        "Install Podman": "_container_install",
        "Images one by one": "_container_nettoyer_images",
        "Images": "_container_inventaire",
        "Containers": "_container_inventaire",
        "Networks": "_container_reseaux",
        "Remove unused": "_container_nettoyage",
        "By workspace": "_container_nettoyer_projets",
        "Build an image": "_container_build_odoo",
        "Compose": "_container_compose",
        "ERPLibre container": "_container_erplibre",
        "Disk space": "_container_espace_disque",
        "Restore a .zip backup": "_container_restaurer_base",
        "Delete a database": "_container_supprimer_base",
    }


class TestStreamDeckMenuNumbering(MenuCoherence, unittest.TestCase):
    """Le menu ERPLibre Home, dans script/todo/streamdeck_menu.py :
    extension GNOME, Stream Deck, réglages du deck, état, jeux, réunis sous
    une entrée d'Exécution."""

    SOURCE = TODO_DIR / "streamdeck_menu.py"
    ENTRY = "def prompt_execute_streamdeck(self):"
    END = "def _streamdeck_probe(argv):"
    MINIMUM = 9

    # « Games on/off » avant « Games » : _key prend le premier préfixe.
    EXPECTED = {
        "Games on/off": "_streamdeck_games_setting",
        "Plugins on/off": "_streamdeck_plugins_setting",
        "Session refresh": "_streamdeck_session_refresh_setting",
        "Games": "prompt_execute_streamdeck_games",
        "Status": "_streamdeck_status",
        "Service": "_streamdeck_service",
        "Deck program": "_streamdeck_program",
        "Autostart": "_streamdeck_autostart",
        "Diagnosis": "_streamdeck_diagnosis",
        "Install the GNOME extension": "_erplibre_home_install_local",
        "Install the Stream Deck": "_erplibre_home_streamdeck_install_local",
        "Uninstall everything": "_erplibre_home_uninstall_all",
        "Uninstall the Stream Deck level": "_streamdeck_uninstall",
        "Suggested GNOME extensions": "_erplibre_home_suggested_extensions",
        "Extension": "_streamdeck_extension",
    }


class TestMobileMenuNumbering(MenuCoherence, unittest.TestCase):
    """Le menu Mobile, dans script/todo/mobile_menu.py : appareils, adb
    par Wi-Fi, journaux, compilation de l'application, tests uiautomator,
    diagnostic Gradle, banc d'essai, émulateurs, application sur un
    émulateur, instantanés et simulation, en dix sections."""

    SOURCE = TODO_DIR / "mobile_menu.py"
    ENTRY = "def prompt_execute_mobile(self):"
    END = "def _mobile_adb(self):"
    MINIMUM = 4

    EXPECTED = {
        "Connected devices": "_mobile_devices",
        "Set up adb over Wi-Fi": "_mobile_wifi_auto",
        "Pair without a cable": "_mobile_pair",
        "Disconnect the Wi-Fi devices": "_mobile_disconnect",
        "Show the phone logs": "_mobile_logs",
        "Mobile - Compile and run software": "_mobile_compile_and_run",
        "Run the migration history test": "_mobile_uia_history",
        "Run create and sync": "_mobile_uia_create_and_sync",
        "Run the sync star checks": "_mobile_uia_stars",
        "Run the chat notifications": "_mobile_uia_chat",
        "Run the bench application": "_mobile_uia_bench",
        "Run every scenario": "_mobile_uia_all",
        "Semi-automatic tests": "_mobile_uia_semi_auto",
        "Configure the tests": "_mobile_uia_configure",
        "List the scenarios": "_mobile_uia_list",
        "Gradle deprecation warnings": "_mobile_gradle_warnings",
        "Mobile test bench": "_mobile_bench_tui",
        "Emulator status": "_mobile_emulators_status",
        "Start an emulator": "_mobile_emulator_start",
        "Stop an emulator": "_mobile_emulator_stop",
        "Restart an emulator": "_mobile_emulator_restart",
        "Stop all emulators": "_mobile_emulators_stop_all",
        "Create an emulator": "_mobile_emulator_create",
        "Download a system image": "_mobile_emulator_download_image",
        "Delete an emulator": "_mobile_emulator_delete",
        "Wipe the data of an emulator": "_mobile_emulator_wipe",
        "Install the app on an emulator": "_mobile_emulator_install_app",
        "Launch the app on an emulator": "_mobile_emulator_launch_app",
        "Screenshot of an emulator": "_mobile_emulator_screenshot",
        "WebView of an emulator": "_mobile_emulator_webview",
        "Snapshots of an emulator": "_mobile_emulator_snapshots",
        "Simulate network and battery": "_mobile_emulator_simulate",
    }


class TestAnalyseMenuNumbering(MenuCoherence, unittest.TestCase):
    """Le menu Analyse, qui n'avait aucun garde.

    Il en a pourtant besoin plus que les autres : ses entrées sont
    regroupées en cinq sections, et une section ne consomme pas de numéro.
    Ajouter « Instance » avant la dernière entrée décalait tout ce qui
    suivait sans que rien ne proteste.
    """

    SOURCE = TODO_DIR / "todo.py"
    ENTRY = "def prompt_execute_analyse(self):"
    END = "def execute_analyse_module_package(self):"
    MINIMUM = 5

    EXPECTED = {
        "Tables and database size": "execute_analyse_schema_size",
        "Customised views": "execute_analyse_view_custom",
        "Studio and hand-made": "execute_analyse_custom_field",
        "Quality of a migration": "execute_analyse_migration_quality",
        "Modules missing": "execute_analyse_module_package",
        "Dependencies between": "execute_analyse_module_dependency",
        "Attachment files missing": "execute_analyse_filestore",
        "Monitoring - a backup": "execute_analyse_monitoring",
    }


class TestPythonMenuNumbering(MenuCoherence, unittest.TestCase):
    """Le menu Python regroupe des outils qui vivent AUSSI ailleurs.

    « Upgrade Poetry » est dans Code › Update et pip-audit dans Security :
    les deux chemins doivent mener à la MÊME méthode. Une copie ici
    divergerait en silence de l'original au premier correctif.
    """

    SOURCE = TODO_DIR / "python_menu.py"
    ENTRY = "def prompt_execute_python(self):"
    END = "def _python_versions_etat(self):"

    RENVOIS = {
        ("For the dependencies of the lock, see [1].", 1): "Lock drift",
    }
    MINIMUM = 5

    EXPECTED = {
        "Lock drift": "execute_poetry_drift",
        "Python versions": "execute_python_versions",
        "Upgrade Poetry": "upgrade_poetry",
        "pip-audit": "execute_pip_audit",
        "Install mise": "execute_install_mise",
        "Install uv": "execute_install_uv",
    }

    def test_les_deux_chemins_menent_a_la_meme_methode(self):
        todo_py = (TODO_DIR / "todo.py").read_text(encoding="utf-8")
        debut = todo_py.index("def prompt_execute_update(self):")
        update = todo_py[debut : todo_py.index("help_info =", debut)]
        self.assertIn('"method": "upgrade_poetry"', update)
        debut = todo_py.index("def prompt_execute_security(self):")
        fin = todo_py.index("def prompt_execute_test", debut)
        securite = todo_py[debut:fin]
        self.assertIn("self.execute_pip_audit()", securite)


class TestSecurityMenuNumbering(MenuCoherence, unittest.TestCase):
    """Le menu Security : l'audit des dépendances, puis la génération de
    clé, sceau PAdES (sous-menu) et clé SSH."""

    SOURCE = TODO_PY
    ENTRY = "def prompt_execute_security(self):"
    END = "def prompt_execute_test(self):"
    MINIMUM = 2

    EXPECTED = {
        "pip-audit": "execute_pip_audit",
        "Seal for PAdES signature": "prompt_execute_seal",
        "SSH key": "execute_generate_ssh_key",
    }


class TestSealMenuNumbering(MenuCoherence, unittest.TestCase):
    """Le sous-menu du sceau PAdES, dans script/todo/seal_menu.py."""

    SOURCE = TODO_DIR / "seal_menu.py"
    ENTRY = "def prompt_execute_seal(self):"
    END = "def execute_seal_status(self):"
    MINIMUM = 2

    EXPECTED = {
        "Status of the generated seals": "execute_seal_status",
        "Internal or external key?": "execute_seal_guide",
        "Generate an internal PAdES seal": "execute_generate_seal",
    }

    def test_the_texts_cite_the_entries_they_name(self):
        """seal_menu.py renvoie à « l'entrée 1 » : ses ENTREE_* doivent
        suivre la numérotation du sous-menu."""
        from script.todo import seal_menu

        rangs = {label: str(num) for num, label in self.shown}
        self.assertEqual(seal_menu.ENTREE_ETAT, rangs["Status of the generated seals"])
        self.assertEqual(seal_menu.ENTREE_GUIDE, rangs["Internal or external key?"])
        self.assertEqual(
            seal_menu.ENTREE_GENERER,
            rangs["Generate an internal PAdES seal (self-signed)"],
        )


class TestInstallUpdateMenuNumbering(MenuCoherence, unittest.TestCase):
    """Le menu Installation › Mise à jour, dans install_update_menu.py :
    chaque entrée mène à la méthode du menu Python ou des dépôts qui fait
    déjà le travail."""

    SOURCE = TODO_DIR / "install_update_menu.py"
    ENTRY = "def prompt_install_update(self):"
    END = "def execute_update_repos("
    MINIMUM = 3

    EXPECTED = {
        "Python versions": "execute_python_versions",
        "Lock drift": "execute_poetry_drift",
        "Resynchronize the repositories": "execute_update_repos",
        "⬇️ Pull the repositories": "_git_repo_tirer",
    }


class TestDropDatabaseMenuNumbering(MenuCoherence, unittest.TestCase):
    """Le sous-menu « Effacer une base », qui n'avait aucune table.

    LE TROU N'ÉTAIT PAS DANS UNE TABLE, IL ÉTAIT DANS LEUR LISTE. Chacune
    couvre exactement son écran, et les gardes du fichier rendent une
    entrée manquante impossible à laisser passer — mais seulement sur les
    écrans déclarés ici. Celui-ci ne l'était pas, et c'est le plus cher de
    tous : ses DEUX entrées effacent, et les intervertir efface tout là où
    l'on voulait effacer une seule base.
    """

    SOURCE = TODO_DIR / "database_manager.py"
    ENTRY = "def drop_database(self) -> None:"
    END = "def _drop_all_databases(self) -> None:"
    # Le plancher se FRANCHIT, il ne s'atteint pas : deux entrées demandent
    # donc 1. Le poser à 2 rendrait ce garde rouge sur un menu correct.
    MINIMUM = 1

    EXPECTED = {
        "Erase ALL databases": "_drop_all_databases",
        "Erase one or more databases": "_drop_selected_databases",
    }


class TestDatabaseMenuNumbering(MenuCoherence, unittest.TestCase):
    """Le menu Database, qui manie des bases entières.

    Il n'avait aucun garde, et c'est celui où une renumérotation coûte le
    plus cher : sa dernière entrée EFFACE une base. Insérer « Dupliquer »
    avant elle décale « Effacer » de [4] à [5] — si le dispatch ne suit
    pas, taper [4] efface au lieu de copier.
    """

    SOURCE = TODO_DIR / "todo.py"
    ENTRY = "def prompt_execute_database(self):"
    END = "def prompt_execute_analyse(self):"
    MINIMUM = 4

    # Ce menu délègue à `self.db_manager.methode()`, pas à `self.methode()`.
    # Le motif du socle ne voit que la forme courte : sans cette surcharge
    # il lit ZÉRO dispatch et ne compare plus rien — un garde qui passe au
    # vert sans rien garder.
    RE_DISPATCH_CALL = re.compile(
        r'(?:el)?if status == "(\d+)":\s*\n(?:\s*#.*\n)*'
        r"\s*(?:status = )?self\.(?:\w+\.)*(\w+)\("
    )

    EXPECTED = {
        "Create backup": "create_backup_from_database",
        "Download database": "download_database_backup_cli",
        "Restore from backup": "restore_from_database",
        "Duplicate a database": "duplicate_database",
        "Erase databases": "drop_database",
    }


class TestProxmoxMenuNumbering(MenuCoherence, unittest.TestCase):
    """Le menu Proxmox : dix-neuf entrées numérotées, le même piège.

    Quatre d'entre elles mènent VOLONTAIREMENT à des méthodes du menu QEMU —
    c'est le même travail, et le refactor n'a pas dupliqué ce code. La table
    le dit noir sur blanc : si quelqu'un les recopiait un jour, ce test
    montrerait que la cible a changé.
    """

    SOURCE = TODO_DIR / "proxmox_menu.py"
    ENTRY = "def prompt_execute_proxmox(self):"
    END = "def _pve_fetch_image(self):"
    MINIMUM = 15

    # Deux messages nomment une entrée par son NUMÉRO. Ils visent juste
    # aujourd'hui ; ils le resteront tant que ceci tient.
    RENVOIS = {
        ("No address yet. Try [6] later.", 6): "Show a VM IP address",
        (
            "Use [13] to add a ProxyJump entry, then a tunnel.",
            13,
        ): "SSH configuration",
    }

    EXPECTED = {
        "Deploy a VM on the Proxmox host": "_pve_deploy",
        "Preview a deployment": "_pve_deploy",
        "Download a cloud image on the host": "_pve_fetch_image",
        "Reopen": "_qemu_reopen_monitor",
        "List VMs (qm list)": "_pve_list",
        "Show a VM IP address": "_pve_vm_ip",
        "Open the console on a VM": "_pve_console",
        "Resize a VM disk": "_pve_resize",
        "Delete VM(s)": "_pve_delete",
        "Clean up (orphan disks)": "_pve_cleanup",
        "Test a VM": "_pve_test_vm",
        "Statistics (host and VMs)": "_pve_stats",
        "SSH configuration": "_pve_ssh_config",
        "Remote desktop tunnel": "_qemu_tunnel_menu",
        "Android emulator": "_qemu_emulator_menu",
        "USB devices (Stream Deck)": "_pve_usb",
        "List available images": "_qemu_list_images",
        "Proxmox - example sequence": "_pve_example",
        "Change the Proxmox host": "_pve_forget_host",
        # DÉCLARÉE PAR « method » et posée en fin de liste : son numéro
        # dépasse la chaîne d'elif, donc le repli lit la clé. C'est ce qui
        # permet d'ajouter une entrée sans décaler les dix-neuf autres.
        "Verify a VM's egress posture": "_pve_verify_egress",
        "VMID collisions between the cluster": "_pve_collisions",
    }


class TestGitMenuNumbering(MenuCoherence, unittest.TestCase):
    """Le menu Git, où les entrées de todo.json s'insèrent entre sections.

    Les entrées de `git_from_makefile` vont dans la section que nomme leur
    « menu_group » : leur nombre n'est pas connu à la lecture du source, donc
    chaque entrée codée en dur porte « method » et aucune n'a de numéro
    dans un « elif ». Une entrée codée en dur sans « method » lancerait la
    commande de configuration du même rang sous son libellé.
    """

    SOURCE = TODO_DIR / "todo.py"
    ENTRY = "def prompt_execute_git(self):"
    END = "def _git_install_hooks(self):"
    MINIMUM = 2

    EXPECTED = {
        "Local git server": "prompt_execute_git_local_server",
        "Add a remote to a local repository": "_git_add_remote",
        "Install git hooks": "_git_install_hooks",
        "Set merge.conflictStyle": "_git_set_conflict_style",
        "Forge (Forgejo/Gitea)": "prompt_execute_forge",
        "Install Starship on Shell": "_shell_install_starship",
        "Install Claude Code": "_shell_install_claude_code",
        "Install opencode": "_shell_install_opencode",
        "🔃 Update git repo": "prompt_execute_git_repo",
        "🍴 Fork a repository for an organisation": "_git_fork_organisation",
        "➕ Add a repository to a manifest": "_git_ajouter_depot",
        "📁 Add a repository from an existing directory": "_git_ajouter_existant",
        "🌿 Create a branch in a repository": "_git_creer_branche",
        "🌳 Create the same branch in several repositories": "_git_creer_branche_plusieurs",
        "🔭 Add the upstream remote of a repository": "_git_ajouter_amont",
        "⏩ Update forks from their upstream on GitHub": "_git_mettre_forks_a_jour",
        "🪦 List the orphan forks of an organisation": "_git_forks_orphelins",
        "➖ Remove a repository from a manifest": "_git_retirer_depot",
        "🔄 Synchronise one repository": "_git_synchroniser_depot",
        "🧊 Freeze one repository on a commit": "_git_regeler_depot",
        "🧹 Clean the merged branches of a repository": "_git_nettoyer_branches",
        "🗂  List the worktrees with their path": "_git_worktree_lister",
        "➕ Create a worktree on a branch": "_git_worktree_creer",
        "🗑  Delete a worktree": "_git_worktree_supprimer",
        "🧽 Forget the worktrees whose directory is gone": "_git_worktree_nettoyer",
        "📍 Find the worktree that holds a branch": "_git_worktree_branche",
        "📋 List the pull requests of an organisation": "_git_lister_pull_requests",
        "📬 Open a pull request from the current branch": "_git_creer_pull_request",
        "🚦 Status of my pull requests (review, CI, merged)": "_git_statut_mes_pull_requests",
        "🔑 Check the GitHub token (scopes, organisation)": "_git_verifier_jeton",
        "Kill git daemon server process": "process_kill_git_daemon",
    }


class TestShellMenu(unittest.TestCase):
    """Le menu Shell garde ce que le menu Git avait d'étranger à git."""

    def test_shell_lists_the_three_installations(self):
        import sys
        from unittest import mock

        sys.argv = ["todo.py"]
        from script.todo.todo import TODO
        from script.todo.todo_i18n import t

        obj = TODO.__new__(TODO)
        appels = []
        with (
            mock.patch.object(TODO, "fill_help_info", return_value="") as aide,
            mock.patch("script.todo.todo.click.prompt", side_effect=["2", "0"]),
            mock.patch.object(
                TODO,
                "_shell_install_claude_code",
                lambda _self: appels.append("claude"),
            ),
            mock.patch("builtins.print"),
        ):
            self.assertIs(obj.prompt_execute_shell(), False)
        self.assertEqual(appels, ["claude"])
        libelles = [c.get("prompt_description") for c in aide.call_args.args[0]]
        self.assertEqual(
            libelles,
            [
                None,
                t("Install Starship on Shell"),
                t("Install Claude Code"),
                t("Install opencode"),
            ],
        )


class TestGitMenuSections(unittest.TestCase):
    """Le menu Git tel qu'il s'affiche, entrées de todo.json comprises."""

    @classmethod
    def setUpClass(cls):
        import json
        import sys

        sys.argv = ["todo.py"]
        from script.todo.todo import TODO

        cls.TODO = TODO
        with open(TODO_DIR / "todo.json", encoding="utf-8") as fh:
            cls.config = json.load(fh)["git_from_makefile"]

    def setUp(self):
        self.obj = self.TODO.__new__(self.TODO)

    def libelles(self, choices):
        """(section, libellé de l'entrée) dans l'ordre affiché."""
        rangs, section = [], None
        for c in choices:
            if c.get("section"):
                section = c["section"]
                continue
            libelle = c.get("prompt_description_key") or c.get("prompt_description")
            rangs.append((section, libelle))
        return rangs

    def test_sections_and_order(self):
        from script.todo.todo_i18n import t

        rangs = self.libelles(self.obj._git_menu_choices(self.config))
        self.assertEqual(
            rangs,
            [
                (t("Repositories"), t("🔃 Update git repo")),
                (t("Repositories"), "Show code status"),
                (t("Repositories"), "Stash all code"),
                (t("Repositories"), t("🔄 Synchronise one repository")),
                (t("Repositories"), t("🧊 Freeze one repository on a commit")),
                (t("Manifest"), t("➕ Add a repository to a manifest")),
                (
                    t("Manifest"),
                    t("📁 Add a repository from an existing directory"),
                ),
                (t("Manifest"), t("➖ Remove a repository from a manifest")),
                (t("Forks"), t("🍴 Fork a repository for an organisation")),
                (t("Forks"), t("🔭 Add the upstream remote of a repository")),
                (
                    t("Forks"),
                    t("⏩ Update forks from their upstream on GitHub"),
                ),
                (t("Forks"), t("🪦 List the orphan forks of an organisation")),
                (
                    t("Forks"),
                    t("🔑 Check the GitHub token (scopes, organisation)"),
                ),
                (t("Branches"), t("🌿 Create a branch in a repository")),
                (
                    t("Branches"),
                    t("🌳 Create the same branch in several repositories"),
                ),
                (
                    t("Branches"),
                    t("🧹 Clean the merged branches of a repository"),
                ),
                (t("Worktrees"), t("🗂  List the worktrees with their path")),
                (t("Worktrees"), t("➕ Create a worktree on a branch")),
                (t("Worktrees"), t("🗑  Delete a worktree")),
                (
                    t("Worktrees"),
                    t("🧽 Forget the worktrees whose directory is gone"),
                ),
                (
                    t("Worktrees"),
                    t("📍 Find the worktree that holds a branch"),
                ),
                (
                    t("Pull requests"),
                    t("📋 List the pull requests of an organisation"),
                ),
                (
                    t("Pull requests"),
                    t("📬 Open a pull request from the current branch"),
                ),
                (
                    t("Pull requests"),
                    t("🚦 Status of my pull requests (review, CI, merged)"),
                ),
                (
                    t("Settings"),
                    t("Install git hooks (commit-msg, pre-commit)"),
                ),
                (
                    t("Settings"),
                    t("Set merge.conflictStyle to zdiff3 (global)"),
                ),
                (t("Settings"), "Configure git local editor to vim"),
                (t("Tools"), t("Add a remote to a local repository")),
                (t("Tools"), "Generate git patch to /tmp"),
                (t("Server"), t("Forge (Forgejo/Gitea)")),
                (t("Server"), t("Local git server")),
                (t("Server"), t("Kill git daemon server process")),
            ],
        )

    def test_no_section_holds_more_than_five_entries(self):
        """Au-delà de cinq entrées, une section se lit mal : on la coupe."""
        from collections import Counter

        rangs = self.libelles(self.obj._git_menu_choices(self.config))
        trop = {
            section: nombre
            for section, nombre in Counter(s for s, _l in rangs).items()
            if nombre > 5
        }
        self.assertEqual(trop, {})

    def test_an_entry_without_group_lands_in_tools(self):
        """« Ajouter une automatisation » écrit une entrée sans groupe."""
        from script.todo.todo_i18n import t

        ajout = {"prompt_description": "X", "bash_command": "true"}
        inconnu = dict(ajout, prompt_description="Y", menu_group="zzz")
        rangs = self.libelles(self.obj._git_menu_choices([ajout, inconnu]))
        self.assertIn((t("Tools"), "X"), rangs)
        self.assertIn((t("Tools"), "Y"), rangs)

    def test_the_typed_number_skips_the_sections(self):
        """[27] est l'éditeur vim, après vingt-six entrées et sept sections."""
        from unittest import mock

        self.obj.config_file = mock.Mock()
        self.obj.config_file.get_config.return_value = self.config
        appels = []
        with (
            mock.patch.object(self.TODO, "fill_help_info", return_value=""),
            mock.patch("script.todo.todo.click.prompt", side_effect=["27", "1", "0"]),
            mock.patch.object(
                self.TODO,
                "execute_from_configuration",
                lambda _self, inst: appels.append(inst["bash_command"]),
                create=True,
            ),
            mock.patch.object(
                self.TODO,
                "prompt_execute_git_repo",
                lambda _self: appels.append("repo"),
            ),
        ):
            self.assertIs(self.obj.prompt_execute_git(), False)
        self.assertEqual(appels, ['git config --global core.editor "vim"', "repo"])


class TestGitRepoMenuNumbering(MenuCoherence, unittest.TestCase):
    """Le menu de mise à jour et de mise à niveau des dépôts git.

    Ses entrées sont séparées par des titres de section, qui ne consomment
    aucun numéro : une section ajoutée entre deux entrées ne doit décaler
    aucun dispatch, et c'est précisément ce que ce socle vérifie.
    """

    SOURCE = TODO_DIR / "git_repo_menu.py"
    ENTRY = "def prompt_execute_git_repo(self):"
    END = "def _git_repo_sync(self):"
    MINIMUM = 9

    EXPECTED = {
        "🔄 Synchronize the repositories": "_git_repo_sync",
        "🔁 Switch to development: each repository follows its branch": "_git_repo_reconfigurer",
        "⬇️ Pull the repositories": "_git_repo_tirer",
        "🌐 Add the upstream remotes": "_git_repo_ajouter_remotes",
        "🔍 Upgrade — dry run": "_git_repo_a_sec",
        "⬆️ Apply the upgrade": "_git_repo_appliquer",
        "🧩 Conflict queue": "_git_repo_file_conflits",
        "📤 Publish the updated forks": "_git_repo_publier",
        "📊 Report of the last pass": "_git_repo_rapport",
        "🖥️ Browse the upgrade on screen": "_git_repo_ecran",
        "🔗 Fork and upstream status": "_git_repo_etat_forks",
        "🧊 Freeze the versions": "_git_repo_geler",
        "📌 Switch to production: each repository on its frozen commit": "_git_repo_reconfigurer",
        "🫗 Unfreeze the versions": "_git_repo_geler",
        "🔀 Compare two freezes": "_git_repo_comparer",
    }

    def test_the_upstream_remotes_come_before_the_dry_run(self):
        """« Tirer les dépôts » ferme la section de la mise à jour en [3] ;
        « Ajouter les remotes amont » ouvre celle de la mise à niveau en
        [4], la passe à sec suit en [5], la comparaison en [15]."""
        rangs = {label: num for num, label in self.shown}
        self.assertEqual(rangs["⬇️ Pull the repositories"], 3)
        self.assertEqual(rangs["🌐 Add the upstream remotes"], 4)
        self.assertEqual(rangs["🔍 Upgrade — dry run"], 5)
        self.assertEqual(rangs["🔀 Compare two freezes"], 15)

    def test_the_upstream_remotes_entry_reports_without_diagnosing(self):
        from unittest import mock

        from script.todo import git_repo_menu

        lst = [
            {"chemin": "x/a", "cible": "U/18.0"},
            {"chemin": "x/b", "cible": None},
        ]

        class Menu(git_repo_menu.GitRepoMenuMixin):
            pass

        ru = git_repo_menu.repo_upgrade
        with (
            mock.patch.object(ru, "versions_installees", return_value=["18.0"]),
            mock.patch.object(ru, "ajouter_remotes", return_value=lst) as ajouter,
            mock.patch.object(ru, "render_remotes", return_value="") as rendu,
            mock.patch.object(ru, "passe_diagnostic") as diagnostic,
            mock.patch("builtins.print"),
        ):
            self.assertEqual(Menu()._git_repo_choix("4"), None)
        ajouter.assert_called_once()
        rendu.assert_called_once()
        diagnostic.assert_not_called()

    def test_the_upstream_remotes_entry_covers_every_installed_version(self):
        """Chaque version d'Odoo du checkout, dans l'ordre, et non la
        seule active : synchroniser une autre version en a besoin."""
        from unittest import mock

        from script.todo import git_repo_menu

        class Menu(git_repo_menu.GitRepoMenuMixin):
            pass

        ru = git_repo_menu.repo_upgrade
        with (
            mock.patch.object(
                ru, "versions_installees", return_value=["16.0", "17.0", "18.0"]
            ),
            mock.patch.object(
                ru, "ajouter_remotes", return_value=[{"cible": "U/x"}]
            ) as ajouter,
            mock.patch.object(ru, "render_remotes", return_value="") as rendu,
            mock.patch("builtins.print"),
        ):
            recuperes = Menu()._git_repo_ajouter_remotes()
        self.assertEqual(
            ["16.0", "17.0", "18.0"],
            [appel.args[0] for appel in ajouter.call_args_list],
        )
        self.assertEqual(3, rendu.call_count)
        self.assertEqual(3, recuperes)


class TestGitRepoApprofondir(unittest.TestCase):
    """Les clones superficiels du diagnostic : une question, non par défaut,
    puis le diagnostic refait sur les clones complétés. `repo_upgrade` est
    simulé."""

    CANDIDAT = {
        "chemin": "odooX.0/odoo",
        "revision": "ERPLibre/X.0",
        "amont": {"remote": "OCA", "branche": "X.0"},
        "verdict": "non_comparable",
    }

    def _lancer(self, reponse, issue="complet"):
        from unittest import mock

        from script.todo import git_repo_menu

        class Menu(git_repo_menu.GitRepoMenuMixin):
            pass

        ru = git_repo_menu.repo_upgrade
        refait = [dict(self.CANDIDAT, verdict="a_rebaser")]
        res = {"issue": issue, "erreur": None, "commandes": ["git fetch"]}
        with (
            mock.patch.object(
                ru, "a_approfondir", side_effect=lambda x, _r: "amont" in x
            ),
            mock.patch.object(ru, "approfondir", return_value=res) as approfondir,
            mock.patch.object(
                ru, "passe_diagnostic", return_value=refait
            ) as diagnostic,
            mock.patch.object(ru, "render_diagnostic", return_value=""),
            mock.patch("builtins.input", return_value=reponse),
            mock.patch("builtins.print"),
        ):
            lst = [self.CANDIDAT, {"chemin": "autre"}]
            rendu = Menu()._git_repo_approfondir(lst, "X.0")
        return lst, rendu, approfondir, diagnostic, refait

    def test_sans_oui_rien_n_est_lance(self):
        lst, rendu, approfondir, diagnostic, _refait = self._lancer("")
        self.assertIs(rendu, lst)
        approfondir.assert_not_called()
        diagnostic.assert_not_called()

    def test_oui_complete_puis_refait_le_diagnostic(self):
        _lst, rendu, approfondir, diagnostic, refait = self._lancer("o")
        approfondir.assert_called_once()
        self.assertEqual(approfondir.call_args.args[0], self.CANDIDAT)
        diagnostic.assert_called_once()
        self.assertIs(rendu, refait)

    def test_le_poids_du_coeur_odoo_est_annonce(self):
        """Le cœur d'Odoo, et lui seul, annonce ses Gio avant la question."""
        import io
        from contextlib import redirect_stdout
        from unittest import mock

        from script.todo import git_repo_menu
        from script.todo.todo_i18n import t

        class Menu(git_repo_menu.GitRepoMenuMixin):
            pass

        module = dict(
            self.CANDIDAT,
            chemin="odooX.0/addons/R_web",
            amont={"remote": "U", "branche": "X.0"},
        )
        sortie = io.StringIO()
        with (
            mock.patch.object(
                git_repo_menu.repo_upgrade, "a_approfondir", return_value=True
            ),
            mock.patch("builtins.input", return_value=""),
            redirect_stdout(sortie),
        ):
            Menu()._git_repo_approfondir([self.CANDIDAT, module], "X.0")
        lignes = sortie.getvalue().splitlines()
        poids = t("Odoo core: about 4 GiB to download")
        coeur = [x for x in lignes if "odooX.0/odoo " in x]
        autre = [x for x in lignes if "R_web" in x]
        self.assertEqual(len(coeur), 1, lignes)
        self.assertIn(poids, coeur[0])
        self.assertNotIn(poids, autre[0])

    def test_un_echec_ne_refait_pas_le_diagnostic(self):
        lst, rendu, approfondir, diagnostic, _r = self._lancer("y", issue="fork_echoue")
        approfondir.assert_called_once()
        diagnostic.assert_not_called()
        self.assertIs(rendu, lst)


class TestGitRepoPull(unittest.TestCase):
    """« Tirer les dépôts » : l'essai à sec d'abord, chaque question à part,
    et la passe seulement sur un oui. `repo_pull` est simulé."""

    SHA_C = "c" * 40
    SHA_H = "d" * 40

    def setUp(self):
        from unittest import mock

        from script.git import repo_pull
        from script.todo import git_repo_menu

        self.mock = mock
        self.rp = repo_pull
        self.menu = git_repo_menu

        class Menu(git_repo_menu.GitRepoMenuMixin):
            pass

        self.obj = Menu()

    def donnees(self, plan=(), superficiel=(), nouveaux=(), sale=False):
        depots = [
            {
                "chemin": p,
                "sale": sale,
                "sauvegarde_prefixe": "X.0_avant_pull_",
            }
            for p in list(plan) + list(superficiel)
        ]
        return {
            "plan": list(plan),
            "plan_superficiel": list(superficiel),
            "plan_nouveaux": list(nouveaux),
            "attendus": [f"{p}={self.SHA_C}:{self.SHA_H}" for p in plan],
            "attendus_superficiel": [
                f"{p}={self.SHA_C}:{self.SHA_H}" for p in superficiel
            ],
            "depots": depots,
        }

    def tirer(
        self,
        donnees,
        reponses,
        charge=None,
        code=0,
        installe=({}, 0),
        verrou=None,
    ):
        """Lance l'entrée, `repo_pull` simulé ; `verrou` remplace celui du
        checkout. Rend (passe, installer, input) ; les lignes affichées
        sont dans `self.affiche`."""
        charge = charge or {
            "horodatage": "20990101T0800",
            "dossier": "tasks/git_repo_pull/20990101T0800",
            "resultats": [],
            "dependances": {"a_installer": False},
        }
        m = self.mock
        verrou = verrou or (lambda racine: contextlib.nullcontext())
        with (
            m.patch.object(self.rp, "verrou", side_effect=verrou),
            m.patch.object(
                self.rp, "diagnostic", return_value=(donnees, 0)
            ) as self.diagnostic,
            m.patch.object(self.rp, "render_diagnostic", return_value=""),
            m.patch.object(self.rp, "render_passe", return_value=""),
            m.patch.object(self.rp, "passe", return_value=(charge, code)) as passe,
            m.patch.object(
                self.rp, "installer_dependances", return_value=installe
            ) as installer,
            m.patch.object(
                self.menu.click, "prompt", side_effect=["1", "rebase"]
            ) as self.prompt,
            m.patch.object(
                self.menu.repo_upgrade, "version_active", return_value="X.0"
            ),
            m.patch("builtins.input", side_effect=list(reponses)) as entree,
            m.patch("builtins.print") as affiche,
        ):
            self.obj._git_repo_tirer()
        self.affiche = "\n".join(
            " ".join(str(x) for x in c.args) for c in affiche.call_args_list
        )
        return passe, installer, entree

    def test_plan_vide_ne_demande_rien(self):
        passe, _i, entree = self.tirer(self.donnees(), [])
        passe.assert_not_called()
        entree.assert_not_called()

    def test_non_n_ecrit_rien(self):
        passe, _i, entree = self.tirer(self.donnees(["x/a"]), ["n"])
        passe.assert_not_called()
        self.assertEqual(entree.call_count, 1)

    def test_oui_passe_les_attendus_de_l_essai(self):
        donnees = self.donnees(["x/a"])
        passe, _i, _e = self.tirer(donnees, ["y"])
        passe.assert_called_once()
        kw = passe.call_args.kwargs
        self.assertEqual(kw["attendus"], ["x/a"])
        self.assertEqual(
            kw["epingles"],
            {"x/a": {"cible_sha": self.SHA_C, "head": self.SHA_H}},
        )
        self.assertFalse(kw["approfondir"])
        self.assertFalse(kw["cloner"])
        self.assertEqual(passe.call_args.args[2:4], ("manifeste", "rebase"))

    def test_superficiel_et_nouveaux_demandes_a_part(self):
        donnees = self.donnees(["x/a"], ["x/s"], ["x/n"])
        passe, _i, entree = self.tirer(donnees, ["o", "oui", "yes"])
        self.assertEqual(entree.call_count, 3)
        kw = passe.call_args.kwargs
        self.assertEqual(kw["attendus"], ["x/a", "x/s"])
        self.assertTrue(kw["approfondir"])
        self.assertTrue(kw["cloner"])
        self.assertEqual(kw["attendus_clone"], ["x/n"])

    def test_dependances_demandees_seulement_a_installer(self):
        charge = {
            "horodatage": "20990101T0800",
            "dossier": None,
            "resultats": [],
            "dependances": {"a_installer": True, "commande": "poetry"},
        }
        _p, installer, entree = self.tirer(self.donnees(["x/a"]), ["y", "y"], charge)
        self.assertEqual(entree.call_count, 2)
        installer.assert_called_once_with(
            self.menu.RACINE, "X.0", "20990101T0800", en_direct=True
        )
        _p, installer, entree = self.tirer(self.donnees(["x/a"]), ["y"])
        self.assertEqual(entree.call_count, 1)
        installer.assert_not_called()

    def charge_a_installer(self):
        return {
            "horodatage": "20990101T0800",
            "dossier": "tasks/git_repo_pull/20990101T0800",
            "resultats": [],
            "dependances": {"a_installer": True, "commande": "poetry"},
        }

    def test_installation_refusee_donne_la_commande_gardee(self):
        self.tirer(self.donnees(["x/a"]), ["y", "n"], self.charge_a_installer())
        self.assertIn(
            "script/git/repo_pull.py --install-deps --confirm X.0 --pass 20990101T0800",
            self.affiche,
        )
        self.assertNotIn("bin/poetry install", self.affiche)

    def test_installation_echouee_le_dit(self):
        dossier = "tasks/git_repo_pull/20990101T0800"
        absent = (
            {
                "error": "poetry not found: .venv.x/bin/poetry",
                "code": None,
                "dossier": dossier,
            },
            self.rp.EXIT_DEPS,
        )
        self.tirer(
            self.donnees(["x/a"]),
            ["y", "y"],
            self.charge_a_installer(),
            installe=absent,
        )
        self.assertIn(".venv.x/bin/poetry", self.affiche)
        self.assertIn(str(self.rp.EXIT_DEPS), self.affiche)
        self.assertNotIn("deps.log", self.affiche)
        self.assertIn("--install-deps", self.affiche)
        echec = (
            {"error": "poetry install failed", "code": 1, "dossier": dossier},
            self.rp.EXIT_DEPS,
        )
        self.tirer(
            self.donnees(["x/a"]),
            ["y", "y"],
            self.charge_a_installer(),
            installe=echec,
        )
        self.assertIn(f"{dossier}/deps.log", self.affiche)
        self.assertIn("--install-deps", self.affiche)

    def test_installation_reussie_le_dit(self):
        self.tirer(
            self.donnees(["x/a"]),
            ["y", "y"],
            self.charge_a_installer(),
            installe=({"code": 0}, 0),
        )
        self.assertIn(
            self.menu.t("The Python dependencies are installed."), self.affiche
        )

    def test_rien_a_tirer_apres_les_refus(self):
        donnees = self.donnees([], ["x/s"], ["x/n"])
        passe, _i, entree = self.tirer(donnees, ["n", "n"])
        self.assertEqual(entree.call_count, 2)
        passe.assert_not_called()

    def test_clonage_seul_annonce(self):
        donnees = self.donnees([], [], ["x/n"])
        donnees["manifeste"] = {"changements": [{"chemin": "x/n"}]}
        passe, _i, entree = self.tirer(donnees, ["y", "y"])
        self.assertEqual(entree.call_count, 2)
        passe.assert_called_once()
        self.assertIn("x/n", self.affiche)
        self.assertIn("erplibre_manifest.xml", self.affiche)

    def test_essai_sous_le_verrou(self):
        tenus = []

        @contextlib.contextmanager
        def verrou(racine):
            tenus.append(racine)
            yield

        self.tirer(self.donnees(), [], verrou=verrou)
        self.assertEqual(tenus, [self.menu.RACINE])
        self.diagnostic.assert_called_once()

    def test_verrou_pris_n_interroge_rien(self):
        def verrou(racine):
            raise self.rp.Occupe("pris")

        passe, _i, entree = self.tirer(self.donnees(["x/a"]), [], verrou=verrou)
        self.diagnostic.assert_not_called()
        passe.assert_not_called()
        self.assertIn(
            self.menu.t("Another pull is running on this checkout."),
            self.affiche,
        )

    def test_le_mode_est_un_choix(self):
        self.tirer(self.donnees(), [])
        _args, kw = self.prompt.call_args_list[0]
        self.assertEqual(list(kw["type"].choices), ["1", "2"])


class TestGitRepoFreezeEntries(unittest.TestCase):
    """Les entrées du gel : ce qu'elles lancent, et dans quel ordre.

    Le gel et le dégel écrivent des fichiers suivis par git ; la passe à sec
    tourne donc toujours avant, et rien ne s'écrit sans confirmation. Le
    mode affiché se lit dans le manifeste local, jamais dans un état
    enregistré.
    """

    SHA = "0123456789abcdef0123456789abcdef01234567"

    def setUp(self):
        from unittest import mock

        from script.todo import git_repo_menu

        self.mock = mock
        self.menu = git_repo_menu
        self.cmds = []
        self.status = []

        class Execute:
            def exec_command_live(inner, cmd, source_erplibre=True):
                self.cmds.append(cmd)
                return self.status.pop(0) if self.status else 0

        class Menu(git_repo_menu.GitRepoMenuMixin):
            execute = Execute()

        self.obj = Menu()
        # La garde de la synchronisation lit les vrais clones : chaque test
        # dit ce qu'elle trouve.
        self.en_danger = []
        garde = mock.patch.object(
            git_repo_menu.freeze_resolution,
            "depots_en_danger",
            side_effect=lambda racine, gel: list(self.en_danger),
        )
        self.garde = garde.start()
        self.addCleanup(garde.stop)
        # L'avertissement des branches datées lit lui aussi les vrais
        # clones : chaque appel note les commandes déjà lancées.
        self.avertis = []
        avertir = mock.patch.object(
            git_repo_menu.repo_sync_guard,
            "avertir",
            side_effect=lambda *a, **k: self.avertis.append((a, list(self.cmds))),
        )
        avertir.start()
        self.addCleanup(avertir.stop)

    def _manifeste(self, dossier, texte):
        import os

        chemin = os.path.join(dossier, self.menu.MANIFESTE_LOCAL)
        os.makedirs(os.path.dirname(chemin))
        with open(chemin, "w") as fh:
            fh.write(texte)

    def test_mode_is_read_from_the_local_manifest(self):
        import tempfile

        with tempfile.TemporaryDirectory() as dossier:
            self.assertIsNone(self.menu.etat_manifeste_local(dossier))
            self._manifeste(
                dossier,
                "<manifest>\n"
                f'  <project name="a" path="x/a" revision="{self.SHA}"/>\n'
                '  <project name="b" path="x/b" revision="18.0"/>\n'
                f'  <!-- <project name="c" path="x/c"'
                f' revision="{self.SHA}"/> -->\n'
                "</manifest>\n",
            )
            etat = self.menu.etat_manifeste_local(dossier)
        self.assertEqual(etat, (1, 2))
        self.assertTrue(self.menu.libelle_mode(etat).startswith("1/2 "))
        self.assertEqual(
            self.menu.libelle_mode((0, 2)),
            self.menu.t("follows the branches"),
        )

    def test_the_setops_engine_pin_does_not_freeze_the_checkout(self):
        """Le manifeste du moteur Set-OPS l'épingle toujours sur un commit :
        compté, il ferait passer pour gelé un checkout en mode branches. Il
        sort des épinglés ET du total ; un vrai gel reste « frozen »."""
        import tempfile

        from script.git import repo_state

        moteur = (
            f'  <project name="m" path="private/repo/Moteur-Invente"'
            f' revision="{self.SHA}" groups="setops"/>\n'
        )
        branches = (
            "<manifest>\n"
            '  <project name="a" path="x/a" revision="18.0"/>\n'
            '  <project name="b" path="x/b" revision="18.0"/>\n'
            f"{moteur}</manifest>\n"
        )
        gele = (
            "<manifest>\n"
            f'  <project name="a" path="x/a" revision="{self.SHA}"/>\n'
            '  <project name="b" path="x/b" revision="18.0"/>\n'
            f"{moteur}</manifest>\n"
        )
        with tempfile.TemporaryDirectory() as dossier:
            self._manifeste(dossier, branches)
            etat = self.menu.etat_manifeste_local(dossier)
            mode, _detail = repo_state.mode_du_checkout(dossier)
        self.assertEqual(etat, (0, 2))
        self.assertEqual(
            self.menu.libelle_mode(etat), self.menu.t("follows the branches")
        )
        self.assertEqual(mode, "branches")
        with tempfile.TemporaryDirectory() as dossier:
            self._manifeste(dossier, gele)
            self.assertEqual(self.menu.etat_manifeste_local(dossier), (1, 2))
            mode, _detail = repo_state.mode_du_checkout(dossier)
        self.assertEqual(mode, "frozen")

    def test_header_counts_the_active_version_files_only(self):
        import os
        import tempfile

        gel = 'freeze-revision="' + self.SHA + '"'
        with tempfile.TemporaryDirectory() as dossier:
            os.mkdir(os.path.join(dossier, "manifest"))
            with open(os.path.join(dossier, ".odoo-version"), "w") as fh:
                fh.write("X.0\n")
            for fichier, projets in (
                (
                    "git_manifest_odooX.0.xml",
                    f'<project name="a" path="x/a"'
                    f' revision="X.0" {gel}/><project name="b" path="x/b"'
                    ' revision="X.0"/>',
                ),
                (
                    "git_manifest_erplibre_odoo.xml",
                    f'<project name="c" path="x/c" revision="X.0" {gel}/>',
                ),
            ):
                with open(os.path.join(dossier, "manifest", fichier), "w") as fh:
                    fh.write(f"<manifest>{projets}</manifest>\n")
            self.assertEqual(self.menu.gel_des_sources(dossier), (1, 2))
            self.assertEqual(
                self.menu.gel_des_sources(dossier, odoo_version="X.0"), (1, 2)
            )
            self.assertEqual(
                self.menu.gel_des_sources(dossier, odoo_version="Y.0"), (0, 0)
            )

    def _geler(
        self,
        confirme,
        amont=False,
        branches=False,
        installees=(),
        toutes=False,
        **kw,
    ):
        """Lance le gel. `amont` et `branches` répondent aux questions de la
        base amont et des branches, posées avant la passe à sec ;
        `confirme`, à celle de l'écriture. `installees` sont les versions
        installées à côté de X.0, l'active : seules, elles font poser la
        question des versions, à laquelle `toutes` répond. La publication
        des branches est remplacée : ses tests sont à part."""
        if kw.get("unfreeze"):
            reponses = [confirme]
        else:
            reponses = [amont] + ([toutes] if installees else [])
            reponses += [branches, confirme]
        with (
            self.mock.patch.object(
                self.menu.click, "confirm", side_effect=reponses
            ) as confirm,
            self.mock.patch.object(
                type(self.obj), "_git_repo_publier_branches", return_value=0
            ) as publier,
            self.mock.patch.object(
                self.menu.git_freeze_manifest,
                "honored_versions",
                return_value=["X.0", *installees],
            ),
        ):
            code = self.obj._git_repo_geler(**kw)
        self.publier_branches = publier
        return code, confirm

    def test_a_single_version_asks_nothing_about_the_installed_ones(self):
        _code, confirm = self._geler(True)
        self.assertEqual(confirm.call_count, 3)
        self.assertNotIn("--all-versions", " ".join(self.cmds))

    def test_installed_versions_are_off_by_default(self):
        _code, confirm = self._geler(True, installees=("Y.0",))
        question = confirm.call_args_list[1]
        self.assertIn("Y.0", question.args[0])
        self.assertIs(question.kwargs["default"], False)
        self.assertNotIn("--all-versions", " ".join(self.cmds))

    def test_installed_versions_pass_their_flag_to_both_runs(self):
        self._geler(True, installees=("Y.0",), toutes=True, branches=True)
        self.assertIn("--all-versions --branches --dry-run", self.cmds[0])
        self.assertTrue(self.cmds[1].endswith("--all-versions --branches"))
        self.publier_branches.assert_called_once_with(toutes_versions=True)

    def test_freeze_runs_the_dry_run_and_stops_without_consent(self):
        code, confirm = self._geler(False)
        self.assertEqual(code, 0)
        self.assertEqual(len(self.cmds), 1)
        self.assertIn("git_freeze_manifest.py --dry-run", self.cmds[0])
        self.assertEqual(confirm.call_count, 3)

    def test_freeze_writes_after_consent(self):
        code, _ = self._geler(True)
        self.assertEqual(code, 0)
        self.assertEqual(len(self.cmds), 2)
        self.assertTrue(self.cmds[1].endswith("git_freeze_manifest.py"))

    def test_upstream_base_is_off_by_default(self):
        _code, confirm = self._geler(True)
        self.assertIs(confirm.call_args_list[0].kwargs["default"], False)
        self.assertNotIn("--upstream", " ".join(self.cmds))

    def test_upstream_base_passes_its_flag_to_both_runs(self):
        self._geler(True, amont=True)
        self.assertIn("--upstream --dry-run", self.cmds[0])
        self.assertTrue(self.cmds[1].endswith("--upstream"))

    def test_branches_are_off_by_default(self):
        _code, confirm = self._geler(True)
        self.assertIs(confirm.call_args_list[1].kwargs["default"], False)
        self.assertNotIn("--branches", " ".join(self.cmds))
        self.publier_branches.assert_not_called()

    def test_branches_pass_their_flag_to_both_runs_after_publishing(self):
        self._geler(True, branches=True)
        self.assertIn("--branches --dry-run", self.cmds[0])
        self.assertTrue(self.cmds[1].endswith("--branches"))
        self.publier_branches.assert_called_once()

    def test_unfreeze_asks_nothing_about_the_branches(self):
        self._geler(True, unfreeze=True)
        self.assertNotIn("--branches", " ".join(self.cmds))
        self.publier_branches.assert_not_called()

    def _publier_branches(self, choix, confirms=(), codes=None):
        """Lance la publication des branches sur deux branches factices.
        Rend (nombre poussé, appels de push)."""
        gfm = self.menu.git_freeze_manifest
        lst = [
            {
                "chemin": "odooX.0/a",
                "remote": "R",
                "branche": "X_maj_1",
                "motif": gfm.BRANCHE_ABSENTE,
            },
            {
                "chemin": "odooX.0/b",
                "remote": "R",
                "branche": "X_maj_1",
                "motif": gfm.BRANCHE_EN_AVANCE,
            },
        ]
        codes = list(codes or [(0, ""), (0, "")])
        with (
            self.mock.patch.object(gfm, "branches_a_publier", return_value=lst),
            self.mock.patch.object(gfm, "publier_branche", side_effect=codes) as push,
            self.mock.patch.object(self.menu.click, "prompt", return_value=choix),
            self.mock.patch.object(
                self.menu.click, "confirm", side_effect=list(confirms)
            ),
        ):
            n = self.obj._git_repo_publier_branches()
        return n, push

    def test_publishing_branches_defaults_to_none(self):
        n, push = self._publier_branches("none")
        self.assertEqual(n, 0)
        push.assert_not_called()

    def test_publishing_all_branches_pushes_each_once(self):
        n, push = self._publier_branches("all")
        self.assertEqual(n, 2)
        self.assertEqual(push.call_count, 2)
        chemin, remote, branche = push.call_args_list[0].args
        self.assertTrue(chemin.endswith("odooX.0/a"))
        self.assertEqual((remote, branche), ("R", "X_maj_1"))

    def test_publishing_each_branch_asks_one_by_one(self):
        n, push = self._publier_branches("each", confirms=[False, True])
        self.assertEqual(n, 1)
        push.assert_called_once()
        self.assertTrue(push.call_args.args[0].endswith("odooX.0/b"))

    def test_a_refused_push_is_not_counted(self):
        with self.mock.patch("builtins.print") as imprime:
            n, _ = self._publier_branches("all", codes=[(1, "rejected"), (0, "")])
        self.assertEqual(n, 1)
        sortie = " ".join(str(a) for c in imprime.mock_calls for a in c.args)
        self.assertIn(
            self.menu.t(
                "If the remote already has this branch, fetch it, then freeze again."
            ),
            sortie,
        )

    def test_nothing_to_publish_asks_nothing(self):
        gfm = self.menu.git_freeze_manifest
        with (
            self.mock.patch.object(gfm, "branches_a_publier", return_value=[]),
            self.mock.patch.object(self.menu.click, "prompt") as prompt,
        ):
            self.assertEqual(self.obj._git_repo_publier_branches(), 0)
        prompt.assert_not_called()

    def test_unfreeze_asks_nothing_about_the_upstream_base(self):
        _code, confirm = self._geler(True, unfreeze=True)
        confirm.assert_called_once()
        self.assertNotIn("--upstream", " ".join(self.cmds))

    def test_header_counts_the_forks_with_an_upstream_base(self):
        forks = [{"base_gelee": "1" * 40}, {"base_gelee": None}, {}]
        ligne = self.menu.ligne_du_gel((4, 9), forks)
        self.assertIn("4/9", ligne)
        self.assertIn(f"1/3 {self.menu.t('forks with upstream base')}", ligne)
        self.assertNotIn(
            self.menu.t("forks with upstream base"),
            self.menu.ligne_du_gel((4, 9), []),
        )
        self.assertIsNone(self.menu.ligne_du_gel(None, forks))

    def test_header_names_the_versions_only_when_several(self):
        self.assertNotIn("Odoo", self.menu.ligne_du_gel((4, 9), [], ["X.0"]))
        self.assertIn(
            "(Odoo X.0, Y.0)",
            self.menu.ligne_du_gel((4, 9), [], ["X.0", "Y.0"]),
        )

    def test_unfreeze_passes_its_flag_to_both_runs(self):
        self._geler(True, unfreeze=True)
        self.assertIn("--unfreeze --dry-run", self.cmds[0])
        self.assertTrue(self.cmds[1].endswith("--unfreeze"))

    def test_a_failed_dry_run_asks_nothing(self):
        """Seules les questions de la base amont et des branches, qui
        précèdent la passe à sec, ont été posées : l'écriture n'est pas
        proposée."""
        self.status = [1]
        code, confirm = self._geler(True)
        self.assertEqual(code, 1)
        self.assertEqual(len(self.cmds), 1)
        self.assertEqual(confirm.call_count, 2)
        self.status = [1]
        code, confirm = self._geler(True, unfreeze=True)
        self.assertEqual(code, 1)
        confirm.assert_not_called()

    def test_reconfigure_follows_branches_without_the_argument(self):
        self.obj._git_repo_reconfigurer()
        self.assertTrue(self.cmds[0].endswith("make repo_configure_all"))

    def test_reconfigure_on_frozen_commits_passes_freeze(self):
        with self.mock.patch.object(self.menu, "gel_des_sources", return_value=(3, 5)):
            self.obj._git_repo_reconfigurer(freeze=True)
        self.assertTrue(self.cmds[0].endswith("make repo_configure_all FREEZE=1"))

    def test_a_sync_that_would_discard_commits_runs_nothing(self):
        """Une HEAD détachée ou une branche de suivi dont la synchronisation
        abandonnerait des commits : rien n'est lancé, et la commande qui
        les garde est donnée."""
        self.en_danger = [{"path": "odooX.0/addons/R_local"}]
        with (
            self.mock.patch.object(self.menu, "gel_des_sources", return_value=(3, 5)),
            self.mock.patch("builtins.print") as imprime,
        ):
            codes = [
                self.obj._git_repo_sync(),
                self.obj._git_repo_reconfigurer(),
                self.obj._git_repo_reconfigurer(freeze=True),
            ]
        self.assertEqual(codes, [1, 1, 1])
        self.assertEqual(self.cmds, [])
        lignes = [" ".join(map(str, a.args)) for a in imprime.mock_calls]
        self.assertIn("   git -C odooX.0/addons/R_local switch -c <branch>", lignes)
        self.assertEqual(
            [c.kwargs["gel"] for c in self.garde.call_args_list],
            [False, False, True],
        )

    def test_the_sync_names_dated_branches_before_it_runs(self):
        """L'entrée « Synchroniser » lance « repo sync » elle-même : elle
        avertit avant. La reconfiguration laisse ce soin à son script."""
        self.assertEqual(self.obj._git_repo_sync(), 0)
        self.assertEqual(self.avertis, [((self.menu.RACINE,), [])])
        self.assertIn(" sync -c ", self.cmds[0])
        self.obj._git_repo_reconfigurer()
        self.assertEqual(len(self.avertis), 1)

    def test_a_refused_sync_warns_of_nothing(self):
        self.en_danger = [{"path": "odooX.0/addons/R_local"}]
        with self.mock.patch("builtins.print"):
            self.assertEqual(self.obj._git_repo_sync(), 1)
        self.assertEqual(self.avertis, [])

    def test_reconfigure_on_frozen_commits_refuses_an_empty_freeze(self):
        with self.mock.patch.object(self.menu, "gel_des_sources", return_value=(0, 5)):
            code = self.obj._git_repo_reconfigurer(freeze=True)
        self.assertEqual(code, 1)
        self.assertEqual(self.cmds, [])


class TestGitRepoPublish(unittest.TestCase):
    """La publication des forks et la file des conflits, côté menu.

    `repo_apply` est remplacé : ces tests vérifient qu'aucun push ne part
    sans confirmation, et que la passe enregistre l'issue de chaque geste.
    """

    SHA_A = "a" * 40
    SHA_B = "b" * 40

    def setUp(self):
        from unittest import mock

        from script.todo import git_repo_menu

        self.mock = mock
        self.menu = git_repo_menu
        self.ra = git_repo_menu.repo_apply

        class Menu(git_repo_menu.GitRepoMenuMixin):
            execute = None

        self.obj = Menu()
        self.res = {
            "chemin": "x/a",
            "etat": "rebase",
            "branche": "X.0_maj_20990101",
            "remote": "fork_origin_amont",
            "revision": "X.0",
        }
        self.passe = {
            "horodatage": "20990101T0800",
            "version": "X.0",
            "resultats": [self.res],
        }

    def _plan(self, force=False, a_retenir=()):
        return {
            "remote": "fork_origin_amont",
            "revision": "X.0",
            "branche": "X.0_maj_20990101",
            "ancien": self.SHA_A,
            "nouveau": self.SHA_B,
            "gel": None,
            "force": force,
            "a_retenir": list(a_retenir),
        }

    def _publier(self, plan, confirms, prompts=(), saisie="1", **remplaces):
        """Lance la publication, `repo_apply` et les questions remplacés.

        `saisie` répond au choix des numéros ; `remplaces` remplace d'autres
        fonctions de `repo_apply` (nom=mock). Rend (code, publier, retenir,
        mettre_a_jour_passe, geler)."""
        from contextlib import ExitStack

        mock = self.mock
        with ExitStack() as pile:

            def remplacer(nom, **kw):
                return pile.enter_context(mock.patch.object(self.ra, nom, **kw))

            remplacer("lire_passe", return_value=self.passe)
            remplacer("plan_publication", return_value=plan)
            publier = remplacer("publier", return_value=("", "", 0))
            retenir = remplacer("retenir", return_value=("", "", 0))
            remplacer("a_retenir", return_value=[])
            maj = remplacer("mettre_a_jour_passe")
            remplacer("version_erplibre", return_value="9.9.9")
            remplacer("tags", return_value=set())
            for nom, faux in remplaces.items():
                pile.enter_context(mock.patch.object(self.ra, nom, faux))
            pile.enter_context(mock.patch("builtins.input", return_value=saisie))
            pile.enter_context(
                mock.patch.object(
                    self.menu.click, "confirm", side_effect=list(confirms)
                )
            )
            pile.enter_context(
                mock.patch.object(self.menu.click, "prompt", side_effect=list(prompts))
            )
            geler = pile.enter_context(
                mock.patch.object(type(self.obj), "_git_repo_geler")
            )
            code = self.obj._git_repo_publier()
        return code, publier, retenir, maj, geler

    def test_no_push_without_confirmation(self):
        code, publier, _r, maj, _g = self._publier(self._plan(), [False])
        self.assertEqual(code, 0)
        publier.assert_not_called()
        maj.assert_not_called()

    def test_confirmed_push_is_recorded_then_refreeze_offered(self):
        code, publier, _r, maj, geler = self._publier(self._plan(), [True, True])
        self.assertEqual(code, 1)
        publier.assert_called_once()
        champs = maj.call_args[0][2]
        self.assertEqual(champs, {"etat": "publie", "publie": self.SHA_B})
        geler.assert_called_once_with()

    def test_retention_ref_needs_its_own_confirmation(self):
        plan = self._plan(force=True, a_retenir=[self.SHA_A])
        code, publier, retenir, _m, _g = self._publier(
            plan, [False], prompts=["tag", "ERPLibre/v9.9.9_odooX.0"]
        )
        self.assertEqual(code, 0)
        retenir.assert_not_called()
        publier.assert_not_called()

    def test_retention_ref_pushed_before_the_forced_push(self):
        plan = self._plan(force=True, a_retenir=[self.SHA_A])
        _c, publier, retenir, _m, _g = self._publier(
            plan, [True, True, False], prompts=["branch", "X.0_avant"]
        )
        retenir.assert_called_once_with(
            self.mock.ANY,
            self.SHA_A,
            "fork_origin_amont",
            "branche",
            "X.0_avant",
        )
        publier.assert_called_once()

    def test_selection_out_of_range_is_refused(self):
        """« 0 » et les négatifs indexeraient la liste par la fin."""
        for saisie in ("0", "-1", "2", "1,0", "x"):
            with (
                self.subTest(saisie=saisie),
                self.mock.patch("builtins.print") as affiche,
            ):
                code, publier, _r, _m, _g = self._publier(
                    self._plan(), [], saisie=saisie
                )
                self.assertEqual(code, 0)
                publier.assert_not_called()
                affiche.assert_any_call(self.menu.t("Command not found !"))

    def test_numbers_pick_their_repositories(self):
        lst = [{"n": 1}, {"n": 2}, {"n": 3}]
        self.assertEqual(self.menu.choix_numeros("3,1", lst), [{"n": 3}, {"n": 1}])
        self.assertEqual(self.menu.choix_numeros("all", lst), lst)
        self.assertIsNone(self.menu.choix_numeros("4", lst))

    def test_a_refused_plan_pushes_nothing_and_asks_nothing(self):
        plan = dict(self._plan(), refus="remote moved")
        code, publier, retenir, maj, _g = self._publier(plan, [])
        self.assertEqual(code, 0)
        publier.assert_not_called()
        retenir.assert_not_called()
        maj.assert_not_called()

    def test_a_rebase_finished_outside_the_menu_becomes_publishable(self):
        self.res["etat"] = "conflit"

        def reconcilier(passe, racine=None):
            self.res["etat"] = "rebase"
            return [(self.res, "conflit", "rebase")]

        faux = self.mock.Mock(side_effect=reconcilier)
        code, publier, _r, _m, _g = self._publier(
            self._plan(), [True, False], reconcilier_passe=faux
        )
        faux.assert_called_once()
        self.assertEqual(code, 1)
        publier.assert_called_once()

    def test_a_single_repository_reads_in_the_singular(self):
        from script.todo import todo_i18n

        for etat, cle in (
            ("publie", "published (one)"),
            ("avance", "fast-forwarded (one)"),
            ("rebase", "rebased (one)"),
        ):
            self.assertEqual(self.menu.ETATS[etat], cle)
            self.assertIn(cle, todo_i18n.TRANSLATIONS)
        self.assertEqual(todo_i18n.TRANSLATIONS["published (one)"]["fr"], "publié")
        with self.mock.patch.object(self.menu, "t", side_effect=lambda c: c):
            self.assertEqual(self.menu.decompte(1, "publie"), "1 published (one)")
            self.assertEqual(self.menu.decompte(2, "publie"), "2 published")

    def test_the_report_and_the_queue_reconcile_first(self):
        passe = dict(self.passe, resultats=[])
        for methode in ("_git_repo_rapport", "_git_repo_file_conflits"):
            with (
                self.subTest(methode=methode),
                self.mock.patch.object(self.ra, "lire_passe", return_value=passe),
                self.mock.patch.object(
                    self.ra, "reconcilier_passe", return_value=[]
                ) as faux,
            ):
                getattr(self.obj, methode)()
                faux.assert_called_once_with(passe, racine=self.menu.RACINE)

    def test_abort_in_the_conflict_queue_is_recorded(self):
        patch = self.mock.patch.object
        with (
            patch(self.ra, "fichiers_en_conflit", return_value=[]),
            patch(self.ra, "abandonner_rebase"),
            patch(self.ra, "noter_resolution") as noter,
            self.mock.patch("builtins.input", return_value="7"),
        ):
            self.obj._git_repo_resoudre(self.res, "20990101T0800")
        self.assertEqual(
            noter.call_args[0][:3], ("20990101T0800", self.res, "abandonne")
        )

    def test_continue_that_finishes_records_the_rebase(self):
        patch = self.mock.patch.object
        with (
            patch(self.ra, "fichiers_en_conflit", return_value=[]),
            patch(self.ra, "continuer_rebase", return_value=("", "", 0)),
            patch(self.ra, "rebase_en_cours", return_value=False),
            patch(self.ra, "noter_resolution") as noter,
            self.mock.patch("builtins.input", return_value="5"),
        ):
            self.obj._git_repo_resoudre(self.res, "20990101T0800")
        self.assertEqual(noter.call_args[0][2], "rebase")


class TestGitRepoCompareFreezes(unittest.TestCase):
    """L'entrée qui compare deux gels : le choix des côtés, puis les gestes.

    Le rapport et l'historique viennent de `git_freeze_diff`, remplacé ici :
    ces tests vérifient seulement ce que le menu en demande.
    """

    def setUp(self):
        from unittest import mock

        from script.todo import git_repo_menu

        self.mock = mock
        self.menu = git_repo_menu
        self.fd = git_repo_menu.git_freeze_diff

        class Menu(git_repo_menu.GitRepoMenuMixin):
            execute = None

        self.obj = Menu()

    def choisir(self, *saisies):
        with self.mock.patch("builtins.input", side_effect=saisies):
            return self.obj._git_repo_choisir_comparaison()

    def test_les_cas_courants(self):
        self.assertEqual(self.choisir("1"), ("HEAD", self.fd.CLONES))
        self.assertEqual(self.choisir("2"), (self.fd.WORKTREE, self.fd.CLONES))
        self.assertEqual(self.choisir("3"), ("HEAD", self.fd.WORKTREE))
        self.assertIsNone(self.choisir("0"))
        self.assertIsNone(self.choisir(""))

    def test_gel_precedent(self):
        with self.mock.patch.object(
            self.fd, "previous_freeze", return_value=("a", "b")
        ):
            self.assertEqual(self.choisir("4"), ("a", "b"))
        with self.mock.patch.object(self.fd, "previous_freeze", return_value=None):
            self.assertIsNone(self.choisir("4"))

    def test_deux_revisions_dont_un_numero_de_la_liste(self):
        gels = [
            ("f" * 40, "2026-01-02", "gel 2"),
            ("e" * 40, "2026-01-01", "x"),
        ]
        refs = [("release, origin/release", "d" * 40)]
        with (
            self.mock.patch.object(self.fd, "freeze_commits", return_value=gels),
            self.mock.patch.object(self.fd, "frozen_refs", return_value=(refs, 0)),
            self.mock.patch.object(self.menu.click, "prompt", side_effect=["2", "3"]),
        ):
            self.assertEqual(self.choisir("5"), ("e" * 40, "d" * 40))

    def test_la_matrice(self):
        with (
            self.mock.patch.object(
                self.fd, "default_matrix_sides", return_value=["v1", "clones"]
            ),
            self.mock.patch.object(
                self.menu.click, "prompt", return_value="v1, clones"
            ),
            self.mock.patch.object(
                self.fd, "matrix", return_value={"columns": [], "rows": []}
            ) as matrice,
            self.mock.patch.object(self.fd, "render_matrix", return_value=["ok"]),
        ):
            self.assertIsNone(self.choisir("6"))
        self.assertEqual(matrice.call_args[0][1], ["v1", "clones"])
        with (
            self.mock.patch.object(self.fd, "default_matrix_sides", return_value=[]),
            self.mock.patch.object(self.menu.click, "prompt", return_value="nulle"),
            self.mock.patch.object(
                self.fd, "matrix", side_effect=ValueError("unknown revision")
            ),
        ):
            self.assertEqual(self.obj._git_repo_matrice(), 2)

    def rapport(self, manquant=False):
        stats = {"missing": ["new"] if manquant else [], "files": []}
        ligne = {
            "status": self.fd.STATUS_CHANGED,
            "path": "x/a",
            "stats": stats,
        }
        return {"rows": [ligne, dict(ligne, path="x/b")]}

    def parcourir(self, rapport, *saisies):
        with (
            self.mock.patch("builtins.input", side_effect=list(saisies) + [""]),
            self.mock.patch.object(self.fd, "open_history", return_value=0) as tig,
            self.mock.patch("builtins.print") as sortie,
        ):
            self.obj._git_repo_parcourir_comparaison(rapport)
        return tig, sortie

    def test_tig_sur_un_numero_puis_sur_chacun(self):
        rapport = self.rapport()
        tig, _ = self.parcourir(rapport, "2", "a")
        chemins = [appel.args[1]["path"] for appel in tig.call_args_list]
        self.assertEqual(chemins, ["x/b", "x/a", "x/b"])

    def test_un_commit_absent_offre_la_recherche(self):
        rapport = self.rapport(manquant=True)
        with (
            self.mock.patch.object(
                self.fd, "fetch_missing", return_value={}
            ) as recherche,
            self.mock.patch.object(self.fd, "render_summary", return_value=[]),
        ):
            tig, sortie = self.parcourir(rapport, "1", "f")
        tig.assert_not_called()
        recherche.assert_called_once()
        texte = " ".join(str(a) for c in sortie.call_args_list for a in c.args)
        self.assertIn(self.menu.t("Refresh: branches, tags and missing commits"), texte)

    def test_le_graphe_d_un_projet(self):
        rapport = self.rapport()
        with self.mock.patch.object(self.fd, "open_graph", return_value=0) as graphe:
            tig, _ = self.parcourir(rapport, "b 2", "b9")
        tig.assert_not_called()
        self.assertEqual([c.args[1]["path"] for c in graphe.call_args_list], ["x/b"])

    def test_le_regroupement_tourne(self):
        rapport = self.rapport()
        with self.mock.patch.object(
            self.fd, "render_details", return_value=[]
        ) as details:
            self.parcourir(rapport, "g", "d", "g", "g", "d", "s2")
        groupes = [c.kwargs["group_by"] for c in details.call_args_list]
        self.assertEqual(groupes, ["module", "ext", "ext"])
        self.assertEqual(details.call_args_list[-1].kwargs["numeros"], {2})
        self.assertEqual(details.call_args_list[-1].kwargs["stat_count"], 0)

    def test_tig_a_la_suite_s_arrete_sur_une_sortie_en_erreur(self):
        rapport = self.rapport()
        with (
            self.mock.patch("builtins.input", side_effect=["a", ""]),
            self.mock.patch.object(self.fd, "open_history", return_value=-2) as tig,
            self.mock.patch("builtins.print"),
        ):
            self.obj._git_repo_parcourir_comparaison(rapport)
        self.assertEqual(tig.call_count, 1)

    def test_saisies_hors_limites(self):
        rapport = self.rapport()
        with self.mock.patch.object(
            self.fd, "render_details", return_value=[]
        ) as details:
            tig, sortie = self.parcourir(rapport, "s 9", "s", "²", "S x", "9")
        details.assert_not_called()
        tig.assert_not_called()
        texte = " ".join(str(a) for c in sortie.call_args_list for a in c.args)
        self.assertIn(self.menu.t("No changed project with both commits here."), texte)

    def test_une_revision_inconnue_rend_2(self):
        with (
            self.mock.patch.object(
                self.obj, "_git_repo_choisir_comparaison", return_value=("x", "y")
            ),
            self.mock.patch.object(
                self.fd, "build", side_effect=ValueError("unknown revision: x")
            ),
        ):
            self.assertEqual(self.obj._git_repo_comparer(), 2)


class TestGitRepoForkCommits(unittest.TestCase):
    """Les gestes qui suivent l'état des forks : tig sur « base..gel ».

    La table vient de `repo_upgrade.nos_commits_geles`, et l'ouverture de
    `git_freeze_diff.open_range`, remplacées ici : aucun terminal ni clone.
    """

    def setUp(self):
        from unittest import mock

        from script.todo import git_repo_menu

        self.mock = mock
        self.menu = git_repo_menu

        class Menu(git_repo_menu.GitRepoMenuMixin):
            execute = None

        self.obj = Menu()

    def ligne(self, chemin, motif=None):
        return {
            "chemin": chemin,
            "dossier": f"/racine/{chemin}",
            "base": "b" * 40,
            "gel": "9" * 40,
            "nos": None if motif else 2,
            "motif": motif,
        }

    def parcourir(self, lignes, *saisies, code=0):
        with (
            self.mock.patch.object(
                self.menu.repo_upgrade, "nos_commits_geles", return_value=lignes
            ),
            self.mock.patch(
                "builtins.input", side_effect=list(saisies) + [""]
            ) as saisie,
            self.mock.patch.object(
                self.menu.git_freeze_diff, "open_range", return_value=code
            ) as tig,
            self.mock.patch("builtins.print") as sortie,
        ):
            self.obj._git_repo_parcourir_forks([])
        texte = " ".join(str(a) for c in sortie.call_args_list for a in c.args)
        return tig, saisie, texte

    def lignes(self):
        return [
            self.ligne("x/a"),
            self.ligne("x/b", motif="not cloned"),
            self.ligne("x/c"),
        ]

    def test_un_numero_ouvre_sa_plage(self):
        tig, _, texte = self.parcourir(self.lignes(), "3")
        tig.assert_called_once_with("/racine/x/c", f"{'b' * 40}..{'9' * 40}")
        self.assertIn(f"{'b' * 12}..{'9' * 12}", texte)
        self.assertIn(f"+2 {self.menu.t('ours')}", texte)
        self.assertIn("not cloned", texte)

    def test_a_ouvre_chacune_et_s_arrete_sur_une_erreur(self):
        tig, _, _ = self.parcourir(self.lignes(), "a")
        self.assertEqual(
            [c.args[0] for c in tig.call_args_list],
            ["/racine/x/a", "/racine/x/c"],
        )
        tig, _, _ = self.parcourir(self.lignes(), "a", code=-2)
        self.assertEqual(tig.call_count, 1)

    def test_une_ligne_sans_plage_dit_sa_raison(self):
        tig, _, texte = self.parcourir(self.lignes(), "2")
        tig.assert_not_called()
        self.assertIn("x/b — not cloned", texte)

    def test_saisies_refusees(self):
        tig, saisie, texte = self.parcourir(
            self.lignes(), "-1", "4", "x", "all", "1,", "0"
        )
        tig.assert_not_called()
        self.assertEqual(texte.count(self.menu.t("Command not found !")), 5)
        # « 0 » revient : la saisie vide ajoutée derrière n'est pas lue.
        self.assertEqual(saisie.call_count, 6)

    def test_rien_a_offrir(self):
        tig, saisie, _ = self.parcourir([])
        saisie.assert_not_called()
        tig, saisie, texte = self.parcourir([self.ligne("x/b", motif="not cloned")])
        saisie.assert_not_called()
        self.assertIn("not cloned", texte)

    def test_l_etat_des_forks_mene_aux_gestes(self):
        with (
            self.mock.patch.object(
                self.menu.repo_upgrade, "version_active", return_value="X"
            ),
            self.mock.patch.object(
                self.menu.repo_upgrade, "etat_forks", return_value=[]
            ) as etat,
            self.mock.patch.object(self.menu.repo_upgrade, "render", return_value=""),
            self.mock.patch.object(self.obj, "_git_repo_parcourir_forks") as gestes,
            self.mock.patch("builtins.print"),
        ):
            self.assertEqual(self.obj._git_repo_etat_forks(), 0)
        etat.assert_called_once_with("X", verifier=True)
        gestes.assert_called_once_with([])


class TestUpdateMenuNumbering(MenuCoherence, unittest.TestCase):
    """Le menu Update, dont le repli générique soustrayait deux fois.

    Ses entrées codées en dur suivent celles de todo.json, donc leur rang
    n'est pas connu à la lecture du source : elles portent « method ». Le
    repli calculait « int(status) - 1 » puis indexait encore à « - 1 »,
    ce qui rendait la PREMIÈRE entrée injoignable.
    """

    SOURCE = TODO_DIR / "todo.py"
    ENTRY = "def prompt_execute_update(self):"
    END = "def _update_odoo_migration(self):"
    MINIMUM = 1

    EXPECTED = {
        "Upgrade Odoo - Migration Database": "_update_odoo_migration",
        "Upgrade Poetry - Dependency of Odoo": "upgrade_poetry",
    }


class TestCodeMenuNumbering(MenuCoherence, unittest.TestCase):
    """Le menu Code, dont la queue s'adressait par arithmétique.

    « str(len(choices) - 2) » tient tant que rien ne s'insère, et désigne
    le voisin le jour où quelque chose s'insère. Les entrées codées en dur
    portent donc leur destination.
    """

    SOURCE = TODO_DIR / "todo.py"
    ENTRY = "def prompt_execute_code(self):"
    END = "_GIT_HOOKS = ("
    MINIMUM = 3

    EXPECTED = {
        "Format whole repositories of the local manifest": "_code_format_depots",
        "Open SHELL": "open_shell_on_database",
        "Upgrade Module": "upgrade_module",
        "Debug": "debug_ide",
        "Update - Update all developed staging source code": ("prompt_execute_update"),
    }


class TestCoverageMenuNumbering(MenuCoherence, unittest.TestCase):
    """Le menu Couverture, entrée [11] du menu Développement."""

    SOURCE = TODO_DIR / "todo.py"
    ENTRY = "def prompt_execute_coverage(self):"
    END = "def _coverage_tui(self):"
    MINIMUM = 4

    EXPECTED = {
        "Open the coverage screen": "_coverage_tui",
        "Run the unit tests with coverage": "_coverage_run_unit",
        "Run ERPLibre studio with coverage": "_studio_run_coverage",
        "Open the HTML coverage report": "_coverage_html",
        "Erase the coverage data of a set": "_coverage_erase",
    }


class TestPremiereEntreeJoignable(unittest.TestCase):
    """Non-régression : l'entrée [1] d'un menu doit être atteignable.

    Un repli qui soustrait deux fois laisse « 0 < 0 » faux pour le premier
    rang, et le menu répond « Command not found » sur une entrée qu'il
    vient d'afficher. Le défaut est muet : rien ne casse, une commande
    n'existe simplement plus.
    """

    def _repli(self, nom, fin):
        source = (TODO_DIR / "todo.py").read_text(encoding="utf-8")
        start = source.index(f"def {nom}(self):")
        return source[start : source.index(fin, start)]

    def test_update_ne_soustrait_pas_deux_fois(self):
        """Le menu Update joue ses entrées par le repli partagé, et ce repli
        joue le rang 1 : c'est lui que la double soustraction perdait."""
        corps = self._repli("prompt_execute_update", "def _update_odoo_migration")
        self.assertIn("_menu_dispatch_extra(", corps)

        import sys

        sys.argv = ["todo.py"]
        from script.todo.todo import TODO

        todo = TODO()
        joues = []
        todo.execute_from_configuration = joues.append
        premiere = {"prompt_description": "Banc - premiere"}
        self.assertTrue(todo._menu_dispatch_extra([premiere], "1"))
        self.assertEqual(joues, [premiere])

    def test_code_ne_soustrait_pas_deux_fois(self):
        corps = self._repli("prompt_execute_code", "_GIT_HOOKS = (")
        self.assertIn("int_cmd = int(status)\n", corps)
        self.assertNotIn("int_cmd = int(status) - 1", corps)

    def lancer_update(self, saisies):
        """Fait tourner le menu Mise à jour sur ``saisies`` ; rend le menu,
        sa valeur de retour et ce qu'il a imprimé."""
        import io
        import sys
        from contextlib import redirect_stdout
        from unittest import mock

        # todo.py lit ses arguments à l'import.
        with mock.patch.object(sys, "argv", ["todo.py"]):
            from script.todo import todo as module

        menu = module.TODO.__new__(module.TODO)
        menu.premiere = {"prompt_description": "première", "makefile_cmd": "x"}
        menu.config_file = mock.Mock()
        menu.config_file.get_config.return_value = [menu.premiere]
        menu.fill_help_info = lambda choices: ""
        menu.execute_from_configuration = mock.Mock()
        menu._update_odoo_migration = mock.Mock()
        menu.upgrade_poetry = mock.Mock()
        with (
            mock.patch.object(module.click, "prompt", side_effect=saisies),
            redirect_stdout(io.StringIO()) as sortie,
        ):
            rendu = menu.prompt_execute_update()
        introuvable = module.t("Command not found !") in sortie.getvalue()
        return menu, rendu, introuvable

    def test_update_atteint_chaque_entree_en_vrai(self):
        """Le menu tourne pour de bon, une entrée par passe : chaque rang
        mène à SA destination, et « 0 » rend la main."""
        attendus = {
            "1": "execute_from_configuration",
            "2": "_update_odoo_migration",
            "3": "upgrade_poetry",
        }
        for rang, methode in attendus.items():
            with self.subTest(rang=rang):
                menu, rendu, introuvable = self.lancer_update([rang, "0"])
                self.assertIs(rendu, False)
                self.assertFalse(introuvable)
                for nom in attendus.values():
                    appels = getattr(menu, nom).call_count
                    self.assertEqual(appels, 1 if nom == methode else 0, nom)
                if methode == "execute_from_configuration":
                    menu.execute_from_configuration.assert_called_once_with(
                        menu.premiere
                    )

    def test_update_refuse_le_rang_au_dela_de_la_liste(self):
        menu, rendu, introuvable = self.lancer_update(["4", "0"])
        self.assertIs(rendu, False)
        self.assertTrue(introuvable)


class TestDeployMenuNumbering(MenuCoherence, unittest.TestCase):
    """Le menu Deploy, porte d'entrée de cinq sous-menus.

    Quatre de ses onze entrées OUVRENT un menu (SSH, QEMU/KVM, Proxmox VE,
    cache QEMU) et une cinquième un menu de mixin (VPN) : une renumérotation
    n'y donne pas une commande de travers, elle envoie dans le mauvais écran.
    """

    SOURCE = TODO_DIR / "todo.py"
    ENTRY = "def prompt_execute_deploy(self):"
    END = "def prompt_execute_deploy_ssh(self):"
    MINIMUM = 5

    EXPECTED = {
        "Clone ERPLibre locally": "_deploy_clone_erplibre",
        "Configure sshfs": "_configure_sshfs",
        "SSH port forwarding": "_deploy_port_forward",
        "Configure a SOCKS proxy over SSH": "_deploy_socks_proxy",
        "SSH (remote host)": "prompt_execute_deploy_ssh",
        "QEMU/KVM - Deploy an Ubuntu VM": "prompt_execute_qemu",
        "Proxmox VE - Deploy a VM": "prompt_execute_proxmox",
        "Deploy - Install NTFY": "_deploy_ntfy_server",
        "QEMU cache - Download mirror for local VMs": "prompt_execute_qemu_cache",
        "Deploy - Install Asterisk VoIP server": "_deploy_asterisk_server",
        "VPN - Tunnels": "prompt_execute_vpn",
        # NEUVIÈME, déclarée par « method » : son rang n'entre pas dans le
        # calcul, et c'est pourquoi les huit qui la précèdent n'ont pas
        # bougé — dont les rangs 6 et 7, qu'une épreuve Proxmox cherche en
        # chaînes littérales.
        "Deploy - VM backends": "_deploy_vm_backends",
        # ONZIÈME, greffée par « method » juste après le choix des
        # backends : c'est là qu'on lit ce qu'une machine atteint.
        "Deploy - Site address book": "prompt_execute_egress_book",
        # DOUZIÈME, même greffe et même raison.
        "Lima - instances": "prompt_execute_lima",
        # DIXIÈME, même greffe et même raison : les rangs codés en dur
        # s'arrêtent à huit, et une entrée posée plus haut les décalerait.
        "Deploy - verify this station, layer by layer": (
            "_qemu_verify_station"
        ),
        "Deploy - verify a deployed VM, layer by layer": "_qemu_verify_vm",
        # Même greffe par « method », après les cinq qui la précèdent et
        # avant la greffe de todo.json : son rang n'entre pas dans le
        # calcul des « elif ». Cette table apparie libellé et méthode ; le
        # rang affiché des entrées « method », lui, est tenu par
        # test_setops_menu.TestDepuisDeploy.
        "Set-OPS - Sovereign ecosystem": "prompt_execute_setops",
    }


class TestDeploySshMenuNumbering(MenuCoherence, unittest.TestCase):
    """Le menu Deploy › SSH : onze entrées, aucune section, aucun garde.

    Ses cinq dernières AGISSENT sur un hôte distant — installer, redémarrer,
    poser une unité systemd, réécrire un vhost nginx. Un décalage d'un rang
    y fait redémarrer Odoo là où on demandait un journal.
    """

    SOURCE = TODO_DIR / "todo.py"
    ENTRY = "def prompt_execute_deploy_ssh(self):"
    END = "def _native_arch():"
    MINIMUM = 8

    EXPECTED = {
        "SSH - Check connection": "_deploy_ssh_check",
        "SSH - Sync files": "_deploy_ssh_push",
        "SSH - Install ERPLibre": "_deploy_ssh_install",
        "SSH - Start Odoo": "_deploy_ssh_run",
        "SSH - Stop Odoo": "_deploy_ssh_stop",
        "SSH - Restart Odoo": "_deploy_ssh_restart",
        "SSH - Service status": "_deploy_ssh_status",
        "SSH - View logs": "_deploy_ssh_logs",
        "SSH - Run make target": "_deploy_ssh_make",
        "SSH - Install systemd service": "_deploy_ssh_install_systemd",
        "SSH - Configure nginx": "_deploy_ssh_install_nginx",
        # Déclarée par « method » : son rang n'entre pas dans le calcul, et
        # c'est pourquoi les onze qui la précèdent n'ont pas bougé.
        "SSH - Choose the target machine": "_deploy_ssh_targets",
        "SSH - Build the offline bundle": "_deploy_ssh_dist",
    }


class TestVpnMenuNumbering(MenuCoherence, unittest.TestCase):
    """Le menu VPN : onze entrées en trois sections, aucun garde.

    Sa neuvième EFFACE un profil et ses secrets ; ses trois sections font
    qu'aucun rang ne se lit à l'œil sur la liste.
    """

    SOURCE = TODO_DIR / "vpn_menu.py"
    ENTRY = "def prompt_execute_vpn(self):"
    END = "def _vpn_cli(self, arguments, secrets_env=None):"
    MINIMUM = 5

    EXPECTED = {
        "VPN - Connect a profile": "_vpn_connect",
        "VPN - Disconnect a profile": "_vpn_disconnect",
        "VPN - Status and diagnosis": "_vpn_diagnose",
        "VPN - Create a profile from a site preset": "_vpn_from_preset",
        "VPN - Import an AnyConnect profile (.xml)": "_vpn_import_anyconnect",
        "VPN - Add or edit a profile": "_vpn_edit_profile",
        "VPN - Store secrets": "_vpn_store_secrets",
        "VPN - Show the rendered configuration": "_vpn_show_config",
        "VPN - Delete a profile": "_vpn_delete_profile",
        "VPN - Install the client packages": "_vpn_install",
        "VPN - What can this machine do?": "_vpn_check",
    }


class TestLimaMenuNumbering(MenuCoherence, unittest.TestCase):
    """Le menu Lima : huit entrées en trois sections, aucun garde.

    Sa sixième DÉTRUIT une instance et son disque ; sa huitième lance une
    installation détachée qui dure une demi-heure. Trois sections font
    qu'aucun rang ne se lit à l'œil sur la liste, et un « elif » oublié
    ferait lancer l'entrée voisine sous le libellé attendu.
    """

    SOURCE = TODO_DIR / "lima_menu.py"
    ENTRY = "def prompt_execute_lima(self):"
    END = "def _lima_tool(self):"
    MINIMUM = 5

    EXPECTED = {
        "Lima - How this host gets the tool": "_lima_tool",
        "Lima - List the instances": "_lima_list",
        "Lima - Create and start an instance": "_lima_create",
        "Lima - Start an instance": "_lima_power",
        "Lima - Stop an instance": "_lima_power",
        "Lima - Delete an instance": "_lima_delete",
        "Lima - Open a shell in an instance": "_lima_shell",
        "Lima - Install ERPLibre in an instance": "_lima_install_erplibre",
        "Lima - Verify an instance's egress posture": "_lima_verify_egress",
    }


class TestSetopsMenuNumbering(MenuCoherence, unittest.TestCase):
    """Le sous-menu Set-OPS : une section, une entrée, par « method ».

    Toute entrée y porte sa destination dans « method », la seule forme
    dont le rang ne dépend pas de ce qui est posé plus haut.
    """

    SOURCE = TODO_DIR / "setops_menu.py"
    ENTRY = "def prompt_execute_setops(self):"
    END = "def _setops_state(self):"
    # Le plancher se FRANCHIT : une seule entrée demande 0.
    MINIMUM = 0

    CONSTANTES = {
        "engine.GESTE_EPINGLE": engine.GESTE_EPINGLE,
        "state.GESTE_ANSIBLE": state.GESTE_ANSIBLE,
        "state.GESTE_VOUTES": state.GESTE_VOUTES,
        "console.GESTE": console.GESTE,
        "registre.PORTE_INSTANCIER": registre.PORTE_INSTANCIER,
        "registre.PORTE_INSTANCIER_APPLIQUER": registre.PORTE_INSTANCIER_APPLIQUER,
        "registre.PORTE_DEPLOYER": registre.PORTE_DEPLOYER,
        "registre.PORTE_DEPLOYER_GROUPE": registre.PORTE_DEPLOYER_GROUPE,
        "registre.PORTE_APPLIQUER": registre.PORTE_APPLIQUER,
        "registre.PORTE_CREER_VM": registre.PORTE_CREER_VM,
        "registre.PORTE_FLOTTE_CREER": registre.PORTE_FLOTTE_CREER,
        "registre.PORTE_FLUX": registre.PORTE_FLUX,
        "registre.PORTE_SITE": registre.PORTE_SITE,
        "registre.PORTE_GENOME_INSCRIRE": registre.PORTE_GENOME_INSCRIRE,
        "registre.PORTE_CONFIG": registre.PORTE_CONFIG,
    }
    EXPECTED = {
        "Set-OPS - State of the integration": "_setops_state",
        "Set-OPS - Ansible environment": "_setops_ansible_env",
        "Set-OPS - Advance the pin": "_setops_epingle",
        "Set-OPS - Ecosystems discovered": "_setops_ecosystems",
        "Set-OPS - Switch the active ecosystem": "_setops_ecosystem_use",
        "Set-OPS - Create an ecosystem": "_setops_ecosystem_create",
        "Set-OPS - Keys and vaults": "_setops_vaults",
        "Set-OPS - Runbooks": "_setops_runbooks",
        "Set-OPS - Web console": "_setops_console",
        registre.PORTE_INSTANCIER: "_setops_geste_instancier",
        registre.PORTE_INSTANCIER_APPLIQUER: "_setops_geste_instancier_appliquer",
        registre.PORTE_DEPLOYER: "_setops_geste_deployer",
        registre.PORTE_DEPLOYER_GROUPE: "_setops_geste_deployer_groupe",
        registre.PORTE_APPLIQUER: "_setops_geste_appliquer",
        registre.PORTE_CREER_VM: "_setops_geste_creer_vm",
        registre.PORTE_FLOTTE_CREER: "_setops_geste_flotte_creer",
        registre.PORTE_FLUX: "_setops_geste_flux",
        registre.PORTE_SITE: "_setops_geste_site",
        registre.PORTE_GENOME_INSCRIRE: "_setops_geste_genome_inscrire",
        registre.PORTE_CONFIG: "_setops_geste_config",
    }


class TestQemuNetworkSection(unittest.TestCase):
    """La section « VM network » du menu QEMU/KVM est un point de greffe.

    Une entrée qui s'y ajoute tombe AU MILIEU de la liste : tout ce qui suit
    se renumérote, et TestQemuMenuNumbering le voit. Ce qu'il ne voit pas,
    c'est une entrée réseau posée sous une AUTRE section — elle s'affiche
    alors sous « VM access » ou « Troubleshoot », où personne ne la cherche.
    Ce test épingle l'appartenance, que le socle ne regarde pas.
    """

    SECTION = "VM network"
    MEMBRES = (
        "Show the libvirt network state",
        "Recreate the VM subnet (stop, redefine, restart)",
    )

    def setUp(self):
        source = (TODO_DIR / "qemu_menu.py").read_text(encoding="utf-8")
        start = source.index("def prompt_execute_qemu(self):")
        end = source.index("def _qemu_stats(self):", start)
        section = None
        self.par_section = {}
        for kind, label in MenuCoherence.RE_ENTRY.findall(source[start:end]):
            if kind == "section":
                section = label
                continue
            self.par_section.setdefault(section, []).append(label)

    def test_the_sections_were_actually_parsed(self):
        self.assertGreater(len(self.par_section), 3)

    def test_the_network_section_holds_exactly_its_entries(self):
        self.assertEqual(
            tuple(self.par_section.get(self.SECTION, ())), self.MEMBRES
        )


# Un menu de banc d'essai : trois entrées, deux sections, aucun rapport avec
# le dépôt. Les noms sont INVENTÉS — un exemple qui illustre un défaut ne se
# prend pas dans le code réel, sinon le contrôle fige un vrai libellé.
BANC_MENU_SAIN = """
    def prompt_execute_banc(self):
        choices = [
            {"section": t("Banc alpha")},
            {"prompt_description": t("Banc - premiere entree")},
            {"prompt_description": t("Banc - deuxieme entree")},
            {"section": t("Banc beta")},
            {"prompt_description": t("Banc - troisieme entree")},
        ]
        help_info = self.fill_help_info(choices)
        while True:
            status = click.prompt(help_info)
            if status == "0":
                return False
            elif status == "1":
                self._banc_une()
            elif status == "2":
                self._banc_deux()
            elif status == "3":
                self._banc_trois()

    def _banc_fin(self):
        pass
"""

BANC_EXPECTED = {
    "Banc - premiere entree": "_banc_une",
    "Banc - deuxieme entree": "_banc_deux",
    "Banc - troisieme entree": "_banc_trois",
}


def _banc_echecs(source, expected=None):
    """Fait tourner le socle sur un menu de banc d'essai et rend le NOM des
    tests qui tombent. Le fichier est écrit dans un répertoire temporaire :
    le socle lit du texte, il n'a besoin d'aucun module importable."""
    with tempfile.TemporaryDirectory() as tmp:
        chemin = Path(tmp) / "banc_menu.py"
        chemin.write_text(source, encoding="utf-8")
        classe = type(
            "BancMenuNumbering",
            (MenuCoherence, unittest.TestCase),
            {
                "SOURCE": chemin,
                "ENTRY": "def prompt_execute_banc(self):",
                "END": "def _banc_fin(self):",
                "MINIMUM": 2,
                "EXPECTED": dict(
                    BANC_EXPECTED if expected is None else expected
                ),
            },
        )
        suite = unittest.defaultTestLoader.loadTestsFromTestCase(classe)
        resultat = unittest.TestResult()
        suite.run(resultat)
        return {
            cas._testMethodName
            for cas, _ in (resultat.failures + resultat.errors)
        }


class TestLeGardeAttrapeUneMauvaiseInsertion(unittest.TestCase):
    """Le contrôle positif du garde lui-même.

    Les sous-classes ci-dessus prouvent que rien n'est cassé AUJOURD'HUI.
    Elles ne prouvent pas que le socle attraperait une faute : un motif qui
    ne correspond à rien lit zéro entrée et passe au vert sur tout. Chaque
    test ci-dessous abîme le banc d'une façon précise et exige que le socle
    tombe, sur le test qu'on croit.
    """

    def test_the_sane_bench_passes(self):
        # Sans celui-ci, un banc cassé pour une raison quelconque ferait
        # passer les cinq autres pour de bonnes nouvelles.
        self.assertEqual(_banc_echecs(BANC_MENU_SAIN), set())

    def test_a_swapped_dispatch_is_caught(self):
        abime = BANC_MENU_SAIN.replace(
            "self._banc_deux()", "self._banc_trois()"
        ).replace(
            'elif status == "3":\n                self._banc_trois()',
            'elif status == "3":\n                self._banc_deux()',
        )
        self.assertIn(
            "test_every_entry_reaches_the_method_it_names",
            _banc_echecs(abime),
        )

    def test_an_entry_without_dispatch_is_caught(self):
        abime = BANC_MENU_SAIN.replace(
            '{"prompt_description": t("Banc - troisieme entree")},',
            '{"prompt_description": t("Banc - troisieme entree")},\n'
            '            {"prompt_description": t("Banc - quatrieme entree")},',
        )
        echecs = _banc_echecs(
            abime,
            dict(BANC_EXPECTED, **{"Banc - quatrieme entree": "_banc_quatre"}),
        )
        self.assertIn("test_the_menu_was_actually_parsed", echecs)
        self.assertIn(
            "test_every_shown_entry_has_the_matching_dispatch", echecs
        )

    def test_an_insertion_in_the_middle_is_caught(self):
        # La faute exacte que ce fichier existe pour attraper : une entrée
        # posée avant la dernière, dispatchée au rang qu'elle occupait avant.
        abime = BANC_MENU_SAIN.replace(
            '{"prompt_description": t("Banc - deuxieme entree")},',
            '{"prompt_description": t("Banc - intercalee")},\n'
            '            {"prompt_description": t("Banc - deuxieme entree")},',
        ).replace(
            'elif status == "1":\n                self._banc_une()',
            'elif status == "1":\n                self._banc_une()\n'
            '            elif status == "4":\n'
            "                self._banc_intercalee()",
        )
        self.assertIn(
            "test_every_entry_reaches_the_method_it_names",
            _banc_echecs(
                abime,
                dict(
                    BANC_EXPECTED,
                    **{"Banc - intercalee": "_banc_intercalee"},
                ),
            ),
        )

    def test_an_entry_missing_from_expected_is_caught(self):
        abime = BANC_MENU_SAIN.replace(
            "Banc - troisieme entree", "Banc - jamais declaree"
        )
        self.assertIn(
            "test_every_entry_reaches_the_method_it_names",
            _banc_echecs(abime),
        )

    def test_a_method_naming_nothing_is_caught(self):
        abime = BANC_MENU_SAIN.replace(
            '{"prompt_description": t("Banc - troisieme entree")},',
            "{\n"
            '                "prompt_description": t('
            '"Banc - troisieme entree"),\n'
            '                "method": "_banc_methode_absente",\n'
            "            },",
        ).replace(
            'elif status == "3":\n                self._banc_trois()', ""
        )
        self.assertIn(
            "test_self_dispatched_entries_name_a_real_method",
            _banc_echecs(
                abime,
                dict(
                    BANC_EXPECTED,
                    **{"Banc - troisieme entree": "_banc_methode_absente"},
                ),
            ),
        )

    def test_a_numbered_entry_after_the_config_entries_is_caught(self):
        # Le trou que ce garde bouche : l'entrée codée en dur posée après
        # la greffe de todo.json garde un alignement numéro/dispatch parfait
        # dans le source, et s'affiche pourtant deux rangs plus loin.
        abime = BANC_MENU_SAIN.replace(
            "        help_info = self.fill_help_info(choices)",
            "        extra = self.config_file.get_config('banc_from_makefile')"
            "\n        if extra:\n            choices.extend(extra)\n"
            "        choices.append(\n"
            '            {"prompt_description": t("Banc - apres config")}\n'
            "        )\n"
            "        help_info = self.fill_help_info(choices)",
        ).replace(
            'elif status == "3":\n                self._banc_trois()',
            'elif status == "3":\n                self._banc_trois()\n'
            '            elif status == "4":\n'
            "                self._banc_apres()",
        )
        self.assertIn(
            "test_no_numbered_entry_follows_the_config_entries",
            _banc_echecs(
                abime,
                dict(BANC_EXPECTED, **{"Banc - apres config": "_banc_apres"}),
            ),
        )


class TestLaGreffeEstJouable(unittest.TestCase):
    """Une entrée de todo.json affichée mais injouable est décorative.

    Le rang d'une entrée greffée dépasse la chaîne d'« elif » codée en dur du
    menu : sans repli, la taper répond « commande introuvable ». L'épreuve
    TAPE le numéro que le menu affiche devant la greffe et regarde si elle
    part.

    Lire le nom d'un repli dans le texte de la fonction ne le dit pas : un
    menu qui le nomme sans jamais l'atteindre passe pour sain, et un menu qui
    joue sa greffe autrement rougit pour rien.
    """

    # Le libellé de la greffe est inventé et n'apparaît nulle part ailleurs
    # dans le dépôt : il doit se reconnaître seul dans le texte du menu.
    LIBELLE = "greffe-fictive-cassiterite"

    @staticmethod
    def lit_une_greffe(noeud):
        """`noeud` est-il un appel `get_config("…_from_makefile")` ?"""
        return (
            isinstance(noeud, ast.Call)
            and isinstance(noeud.func, ast.Attribute)
            and noeud.func.attr == "get_config"
            and bool(noeud.args)
            and isinstance(noeud.args[0], ast.Constant)
            and isinstance(noeud.args[0].value, str)
            and noeud.args[0].value.endswith("_from_makefile")
        )

    # Les menus qui greffent une clé de todo.json sans suffixe
    # « _from_makefile » (« instance », « function ») se reconnaissent à
    # la forme qui ajoute la greffe à leurs choix.
    GREFFE = re.compile(
        r"choices\.extend\(|choices = self\.config_file\.get_config\("
    )

    def noms_greffes(self, source):
        """Le nom de chaque fonction de `source` qui greffe todo.json à ses
        choix : un prompt_execute_* de forme reconnue par GREFFE, ou toute
        fonction qui lit une clé « …_from_makefile », quelle que soit la
        forme qui ajoute la greffe."""
        trouves = []
        for noeud in ast.walk(ast.parse(source)):
            if not isinstance(noeud, (ast.FunctionDef, ast.AsyncFunctionDef)):
                continue
            corps = ast.get_source_segment(source, noeud) or ""
            reconnue = noeud.name.startswith(
                "prompt_execute"
            ) and self.GREFFE.search(corps)
            if reconnue or any(
                self.lit_une_greffe(n) for n in ast.walk(noeud)
            ):
                trouves.append(noeud.name)
        return trouves

    def menus_greffes(self):
        """« fichier:menu » de chaque menu de script/todo/*.py qui greffe."""
        trouves = []
        for chemin in sorted(TODO_DIR.glob("*.py")):
            source = chemin.read_text(encoding="utf-8")
            trouves += [
                (chemin.name, nom) for nom in self.noms_greffes(source)
            ]
        return trouves

    def joue(self, todo, menu):
        """Ouvre `menu`, tape le numéro affiché devant la greffe, revient.

        Rend (numéro tapé ou None si la greffe ne s'affiche pas, libellés
        joués, texte imprimé). Le menu reçoit UNE greffe : son numéro se lit
        dans le texte affiché, jamais écrit ici, pour qu'une entrée posée
        plus haut par l'amont ne fasse pas rougir l'épreuve.
        """
        import io as _io
        from contextlib import redirect_stdout
        from unittest.mock import patch

        joues = []
        todo.execute_from_configuration = lambda entree, **_k: joues.append(
            entree.get("prompt_description")
        )
        greffe = [{"prompt_description": self.LIBELLE}]
        tapes = []

        def saisie(texte, *_a, **_k):
            if tapes:
                return "0"
            vus = [
                num
                for num, reste in re.findall(r"^\[(\d+)\] (.*)$", texte, re.M)
                if reste == self.LIBELLE
            ]
            tapes.append(vus[0] if len(vus) == 1 else None)
            return tapes[0] or "0"

        vu = _io.StringIO()
        with (
            patch.object(todo.config_file, "get_config", return_value=greffe),
            patch("click.prompt", side_effect=saisie),
            redirect_stdout(vu),
        ):
            getattr(todo, menu)()
        return tapes[0], joues, vu.getvalue()

    @staticmethod
    def _todo():
        import sys

        sys.argv = ["todo.py"]
        from script.todo.todo import TODO

        return TODO()

    def test_every_grafted_menu_plays_its_graft(self):
        """Tout script/todo/*.py est balayé, fonction par fonction : un menu
        neuf qui greffe todo.json entre dans l'épreuve sans qu'on l'y
        inscrive, même posé dans un fichier qui porte déjà d'autres
        greffes."""
        menus = self.menus_greffes()
        self.assertTrue(menus, "aucune greffe trouvée : rien n'est prouvé")
        for fichier, menu in menus:
            with self.subTest(menu=f"{fichier}:{menu}"):
                tape, joues, sortie = self.joue(self._todo(), menu)
                self.assertIsNotNone(
                    tape, f"{menu} n'affiche pas la greffe une seule fois"
                )
                self.assertEqual(
                    [self.LIBELLE],
                    joues,
                    f"{menu} affiche la greffe en [{tape}] et ne la joue pas",
                )
                self.assertNotIn(t_introuvable(), sortie)

    def test_the_drive_would_notice_a_menu_that_cannot_play_its_graft(self):
        """Contrôle positif : la forme qu'avait Update — « int(status) - 1 »
        puis « 0 < int_cmd » — affiche la greffe en [1] et la rend
        injoignable. Le pilote doit la voir. Sans ce contrôle, un pilote qui
        se trompe de numéro ou n'appuie sur rien déclarerait tous les menus
        jouables en n'ayant rien exercé."""
        import click

        todo = self._todo()

        def menu_casse():
            choices = todo.config_file.get_config("banc_from_makefile")
            help_info = todo.fill_help_info(choices)
            while True:
                status = click.prompt(help_info)
                if status == "0":
                    return False
                introuvable = True
                try:
                    rang = int(status) - 1
                    if 0 < rang <= len(choices):
                        introuvable = False
                        todo.execute_from_configuration(choices[rang - 1])
                except ValueError:
                    pass
                if introuvable:
                    print(t_introuvable())

        todo.prompt_execute_banc_staurotide = menu_casse
        tape, joues, sortie = self.joue(todo, "prompt_execute_banc_staurotide")
        self.assertEqual("1", tape, "le pilote n'a pas lu le numéro affiché")
        self.assertEqual([], joues)
        self.assertIn(t_introuvable(), sortie)


class TestLeMenuUpdate(unittest.TestCase):
    """Les quatre rangs du menu Update mènent-ils où ils s'affichent ?

    Ses deux entrées propres suivent les greffes de todo.json : leur rang
    dépend du nombre de greffes, qu'aucune branche ne peut donc coder en dur.
    Elles portent « method » et le repli partagé compte pour elles ; ces
    épreuves tapent les quatre numéros et regardent ce qui part.
    """

    # Libellés inventés : ils n'apparaissent nulle part ailleurs dans le
    # dépôt, et doivent se reconnaître seuls dans le texte du menu.
    GREFFES = (
        {"prompt_description": "greffe-fictive-wollastonite"},
        {"prompt_description": "greffe-fictive-vesuvianite"},
    )

    def setUp(self):
        import sys

        sys.argv = ["todo.py"]
        from script.todo.todo import TODO

        self.todo = TODO()
        self.joues = []
        self.todo.execute_from_configuration = lambda entree, **_k: (
            self.joues.append(entree.get("prompt_description"))
        )
        self.todo._update_odoo_migration = lambda: self.joues.append(
            "migration"
        )
        self.todo.upgrade_poetry = lambda: self.joues.append("poetry")

    def joue(self, tape):
        """Tape `tape` au menu, puis « 0 » ; rend le texte imprimé."""
        import io as _io
        from contextlib import redirect_stdout
        from unittest.mock import patch

        saisies = [tape, "0"]
        vu = _io.StringIO()
        with (
            patch.object(
                self.todo.config_file,
                "get_config",
                return_value=list(self.GREFFES),
            ),
            patch(
                "click.prompt", side_effect=lambda *_a, **_k: saisies.pop(0)
            ),
            redirect_stdout(vu),
        ):
            self.assertFalse(self.todo.prompt_execute_update())
        return vu.getvalue()

    def test_each_rank_reaches_what_it_shows(self):
        attendus = {
            "1": "greffe-fictive-wollastonite",
            "2": "greffe-fictive-vesuvianite",
            "3": "migration",
            "4": "poetry",
        }
        for tape, attendu in attendus.items():
            with self.subTest(rang=tape):
                self.joues = []
                sortie = self.joue(tape)
                self.assertEqual([attendu], self.joues)
                self.assertNotIn(t_introuvable(), sortie)

    def test_a_rank_past_the_last_entry_says_so(self):
        sortie = self.joue("5")
        self.assertEqual([], self.joues)
        self.assertIn(t_introuvable(), sortie)


class TestMenuDispatchExtra(unittest.TestCase):
    """Le repli des menus : le rang tapé désigne-t-il l'entrée affichée ?

    Rien n'exerçait ce chemin. Il porte pourtant deux pièges : les sections,
    qui s'affichent sans consommer de numéro, et la clé « method », que
    execute_from_configuration ne lit pas — une entrée qui la porte
    s'exécuterait en silence sans rien faire si le repli ne la voyait pas.
    """

    def setUp(self):
        import sys

        sys.argv = ["todo.py"]
        from script.todo.todo import TODO

        self.todo = TODO()
        self.joues = []
        self.todo.execute_from_configuration = self.joues.append
        self.todo._banc_greffe = lambda: self.joues.append("_banc_greffe")
        self.choices = [
            {"section": "Banc alpha"},
            {"prompt_description": "Banc - une"},
            {"section": "Banc beta"},
            {"prompt_description": "Banc - deux"},
            {"prompt_description": "Banc - trois", "method": "_banc_greffe"},
        ]

    def test_a_section_does_not_consume_a_number(self):
        self.assertTrue(self.todo._menu_dispatch_extra(self.choices, "2"))
        self.assertEqual(self.joues, [{"prompt_description": "Banc - deux"}])

    def test_a_method_entry_calls_its_method(self):
        self.assertTrue(self.todo._menu_dispatch_extra(self.choices, "3"))
        self.assertEqual(self.joues, ["_banc_greffe"])

    def test_a_rank_past_the_end_plays_nothing(self):
        self.assertFalse(self.todo._menu_dispatch_extra(self.choices, "4"))
        self.assertEqual(self.joues, [])

    def test_zero_plays_nothing(self):
        self.assertFalse(self.todo._menu_dispatch_extra(self.choices, "0"))
        self.assertEqual(self.joues, [])

    def test_a_non_numeric_answer_plays_nothing(self):
        self.assertFalse(self.todo._menu_dispatch_extra(self.choices, "oui"))
        self.assertEqual(self.joues, [])


class TestTodoJsonExtensionPoints(unittest.TestCase):
    """Les points de greffe déclarés dans todo.json.

    get_config rend None sur une clé absente : un menu qui lit une clé jamais
    déclarée se tait, et l'extension n'existe que dans le code. Les déclarer
    VIDES est ce qui les rend trouvables par qui cherche où greffer.
    """

    @classmethod
    def setUpClass(cls):
        cls.conf = json.loads(
            (TODO_DIR / "todo.json").read_text(encoding="utf-8")
        )

    def test_deploy_has_its_extension_key(self):
        self.assertIsInstance(self.conf.get("deploy_from_makefile"), list)

    def test_the_devstack_section_is_a_mapping(self):
        self.assertIsInstance(self.conf.get("devstack"), dict)

    def test_every_key_a_menu_reads_is_declared(self):
        lues = set()
        for fichier in sorted(TODO_DIR.glob("*.py")):
            lues |= set(
                re.findall(
                    r'get_config\("(\w+_from_makefile)"\)',
                    fichier.read_text(encoding="utf-8"),
                )
            )
        # Sur un motif qui ne trouve rien, la comparaison suivante est vraie
        # sans rien prouver.
        self.assertGreater(len(lues), 3)
        self.assertEqual(lues - set(self.conf), set())


class TestMenuLabels(unittest.TestCase):
    """Toute méthode de menu doit avoir son étiquette de fil d'Ariane.

    Sans elle, `_menu_header` n'affiche pas le segment et
    `todo_telemetry.build_code_tree` traite le menu comme une COMMANDE :
    il apparaît en feuille, sous son nom de méthode brut.

    Les menus se trouvent par ce qu'ils APPELLENT — `fill_help_info` ou
    `_menu_header` — dans tout le paquet, et non par la table de répartition
    du menu Exécution. Chercher là ne voyait que les sous-menus atteints
    depuis cette table : un menu ouvert depuis ailleurs, ou défini dans un
    mixin, n'était jamais examiné, et c'est ainsi que le sous-menu VPN a
    passé le contrôle sans étiquette.

    Cinq méthodes sont exemptées, et pour la même raison : ce sont des
    ACTIONS qui posent une question — un choix de méthode d'installation, un
    « aller plus loin » après un rapport — et non des écrans où l'on
    navigue. Leur donner un segment mettrait une miette sur une invite
    passagère.
    """

    # VIDE, et c'est le but : la liste était « figée pour que le nombre ne
    # grandisse pas, pas pour bénir ce qu'elle contient ». Les trois ont
    # leur étiquette.
    ECRANS_EXEMPTES: set = set()

    def setUp(self):
        source = TODO_PY.read_text(encoding="utf-8")
        tree = ast.parse(source)
        cls = next(n for n in ast.walk(tree) if isinstance(n, ast.ClassDef))
        self.labels = set()
        for node in cls.body:
            if not isinstance(node, ast.Assign):
                continue
            if not any(
                isinstance(tg, ast.Name) and tg.id == "_MENU_LABELS"
                for tg in node.targets
            ):
                continue
            self.labels = {
                key.value for key in node.value.keys if isinstance(key, ast.Constant)
            }
        self.dispatched = {
            method for _, method in RE_DISPATCH.findall(prompt_execute_source())
        }

    def test_menu_labels_was_parsed(self):
        self.assertIn("prompt_execute", self.labels)

    def test_analyse_menu_has_a_breadcrumb_label(self):
        self.assertIn("prompt_execute_analyse", self.labels)

    @staticmethod
    def _menus_du_paquet():
        """Toute méthode qui dessine un menu, dans tout script/todo/*.py.

        Une méthode dessine un menu quand elle appelle `fill_help_info` ou
        `_menu_header` : c'est par là que passe l'en-tête, donc c'est là que
        l'étiquette manque ou non. Les deux fonctions elles-mêmes sortent."""
        trouves = set()
        for chemin in sorted(TODO_DIR.glob("*.py")):
            arbre = ast.parse(chemin.read_text(encoding="utf-8"))
            for noeud in ast.walk(arbre):
                if not isinstance(noeud, ast.FunctionDef):
                    continue
                appels = {
                    c.func.attr
                    for c in ast.walk(noeud)
                    if isinstance(c, ast.Call) and isinstance(c.func, ast.Attribute)
                }
                if not {"fill_help_info", "_menu_header"} & appels:
                    continue
                if noeud.name in ("fill_help_info", "_menu_header"):
                    continue
                trouves.add(noeud.name)
        return trouves

    def test_the_package_menus_were_found(self):
        """Le détecteur voit bien des menus : sinon tout passerait."""
        menus = self._menus_du_paquet()
        self.assertIn("prompt_execute_qemu", menus)
        self.assertIn("prompt_execute_vpn", menus)
        self.assertGreater(len(menus), 20)

    def test_no_new_menu_forgets_its_label(self):
        missing = self._menus_du_paquet() - self.labels - self.ECRANS_EXEMPTES
        self.assertEqual(
            missing,
            set(),
            f"menus sans étiquette dans _MENU_LABELS : {sorted(missing)}",
        )

    def test_the_vpn_submenu_leaves_a_crumb(self):
        """Le cas nommé : il était le seul menu invisible au contrôle."""
        self.assertIn("prompt_execute_vpn", self.labels)

    def test_no_stale_exemption(self):
        """Une exemption qui ne nomme plus un menu est à retirer."""
        fantomes = self.ECRANS_EXEMPTES - self._menus_du_paquet()
        self.assertEqual(fantomes, set())

    def test_an_exemption_is_never_also_labelled(self):
        """Exempter ET étiqueter dirait deux choses opposées du même écran."""
        self.assertEqual(self.ECRANS_EXEMPTES & self.labels, set())

    def test_no_menu_anywhere_forgets_its_label(self):
        """La garde ne voyait que les menus atteints depuis « Execute ».

        Elle en connaissait trois sans étiquette ; il y en avait NEUF. Les
        six autres se rejoignent depuis un autre menu — Deploy, Database —
        et leur fil d'Ariane était muet sans que rien ne le dise.

        Ce qui fait un menu, et non une action : il liste des choix et
        boucle sur une saisie. `prompt_uninstall_theme` fait une chose et
        rend la main ; il n'a rien à situer.
        """
        racine = TODO_PY.parent
        manquants = []
        for chemin in sorted(racine.rglob("*.py")):
            arbre = ast.parse(chemin.read_text(encoding="utf-8"))
            lignes = chemin.read_text(encoding="utf-8").splitlines()
            for noeud in ast.walk(arbre):
                if not isinstance(noeud, ast.FunctionDef):
                    continue
                if not noeud.name.startswith("prompt_"):
                    continue
                corps = "\n".join(lignes[noeud.lineno - 1 : noeud.end_lineno])
                if "fill_help_info" not in corps or "while True" not in corps:
                    continue
                if noeud.name not in self.labels:
                    manquants.append(
                        f"{chemin.name}:{noeud.lineno} {noeud.name}"
                    )
        self.assertEqual([], manquants)

    def test_the_menu_scan_actually_finds_menus(self):
        """Sur zéro menu trouvé, la garde passe et ne tient rien."""
        self.assertGreater(len(self.labels), 25)


if __name__ == "__main__":
    unittest.main()
