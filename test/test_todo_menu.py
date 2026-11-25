#!/usr/bin/env python3
# © 2021-2026 TechnoLibre (http://www.technolibre.ca)
# License AGPL-3.0 or later (http://www.gnu.org/licenses/agpl)

"""Les menus de TODO : les numéros affichés mènent-ils où ils le disent ?

Un menu déclaré au registre n'a qu'une liste, dont la place fait le
numéro : `RegistryCoherence` vérifie où mène chaque entrée, par le début
de son libellé.

Ces tests ne jugent pas le contenu des menus : ajouter, retirer ou
réordonner reste libre, tant que l'affichage et le dispatch racontent la
même histoire.
"""

import ast
import contextlib
import io
import json
import os
import re
import tempfile
import unicodedata
import unittest
from contextlib import ExitStack, redirect_stdout
from pathlib import Path
from unittest.mock import Mock, call, patch

from script.todo.ui.port import ScriptedPort
from script.todo.ui.registry import Entry, FromConfig

TODO_DIR = Path(__file__).resolve().parent.parent / "script" / "todo"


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

    def test_a_clean_shutdown_comes_before_pulling_the_plug(self):
        # « shutdown » laisse Odoo fermer ses connexions PostgreSQL ; « stop »
        # coupe le courant. L'ordre des choix est la seule chose qui le dit.
        self.assertLess(
            self.src.index("shutdown (clean)"),
            self.src.index("stop (pulls the plug)"),
        )


class TestLesIconesDuMenuProxmox(unittest.TestCase):
    """L'icône vit DANS la chaîne traduite, et les deux langues la portent.

    Une entrée sans icône se perd dans une liste de dix-huit : l'œil s'y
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
        entrée renommée le laisserait figer une icône que personne ne voit.
        Le menu se lit dans sa déclaration, entrées et sections."""
        from script.todo.menus import proxmox

        cles = {getattr(item, "key", None) for item in proxmox.PROXMOX.entries}
        for cle in self.ICONES:
            self.assertIn(cle, cles, f"« {cle} » n'est plus dans le menu")


class TestLArbreDesMenus(unittest.TestCase):
    """L'arbre de télémétrie se lit dans les DÉCLARATIONS, sans rien importer.

    `build_code_tree()` lit les menus du registre (`menus/*.py`), le module
    du registre et todo.json : un menu déclaré garde sa colonne, où que
    vive sa méthode. Chaque feuille porte la méthode et les kwargs que la
    TUI de télémétrie lui passe.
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

    def test_the_tree_reads_only_the_declared_menus(self):
        # Les fichiers de menus, le module du registre et todo.json
        # suffisent : sans todo.py ni ses mixins, l'arbre est le même,
        # nœud pour nœud.
        import shutil

        from script.todo.todo_telemetry import build_code_tree

        with tempfile.TemporaryDirectory() as tmp:
            copy = Path(tmp)
            shutil.copytree(TODO_DIR / "menus", copy / "menus")
            (copy / "ui").mkdir()
            shutil.copy(TODO_DIR / "ui" / "registry.py", copy / "ui")
            shutil.copy(TODO_DIR / "todo.json", copy)
            self.assertEqual(build_code_tree(copy / "todo.py"), self.arbre)

    def test_each_menu_of_the_tree_is_declared(self):
        # Le segment de chaque menu de l'arbre est déclaré : le `crumb`
        # d'un menu du registre, ou celui d'une entrée dont l'action
        # dessine son propre écran. Un segment que seul le code donnait
        # manquerait à l'arbre qui ne lit que les déclarations.
        from script.todo.todo_telemetry import _declared_menus

        declared = set()
        for menu in _declared_menus(TODO_DIR).values():
            declared.add(menu["crumb"])
            declared |= {item.get("crumb") for item in menu["entries"]}

        def segments(node):
            yield node["label"]
            for child in node["children"]:
                if child["is_menu"]:
                    yield from segments(child)

        self.assertEqual(set(segments(self.arbre)) - declared, set())

    def test_the_qemu_column_carries_its_commands(self):
        noeud = self._noeud("QEMU/KVM")
        self.assertIsNotNone(noeud, "colonne QEMU/KVM absente de l'arbre")
        self.assertGreaterEqual(len(noeud.get("children") or []), 15)

    def test_the_proxmox_column_too(self):
        noeud = self._noeud("Proxmox VE")
        self.assertIsNotNone(noeud, "colonne Proxmox VE absente de l'arbre")
        self.assertGreaterEqual(len(noeud.get("children") or []), 15)

    def test_the_system_column_carries_its_eleven_entries(self):
        # Execute › System montre ses huit entrées, et Containers, l'une
        # d'elles, les trois nettoyages de son menu.
        system = self._noeud("System", self._noeud("Execute"))
        self.assertIsNotNone(system, "colonne System absente de l'arbre")
        self.assertEqual(
            [enfant["label"] for enfant in system["children"]],
            [
                "System diagnostic",
                "Space to reclaim",
                "Heavy directories next to the repository",
                "System caches (sudo)",
                "QEMU download cache - size and cleanup",
                "Containers",
                "CPU memory per process",
                "GPU memory per process",
            ],
        )
        conteneurs = system["children"][5]
        self.assertTrue(conteneurs["is_menu"])
        self.assertEqual(
            [(f["label"], f["method"]) for f in conteneurs["children"]],
            [
                (
                    "Remove unused images, containers and volumes",
                    "_container_nettoyage",
                ),
                (
                    "By workspace - a compose project and what it holds",
                    "_container_nettoyer_projets",
                ),
                ("Images one by one", "_container_nettoyer_images"),
            ],
        )

    def test_the_seal_column_carries_its_three_entries(self):
        # Execute › Security › PAdES seal montre ses trois entrées, avec
        # leur méthode, dans l'ordre que citent les ENTREE_* de
        # seal_menu.py.
        sceau = self._noeud("PAdES seal", self._noeud("Security"))
        self.assertIsNotNone(sceau, "colonne PAdES seal absente de l'arbre")
        self.assertTrue(sceau["is_menu"])
        self.assertEqual(
            [(f["label"], f["method"]) for f in sceau["children"]],
            [
                ("Status of the generated seals", "execute_seal_status"),
                ("Internal or external key?", "execute_seal_guide"),
                (
                    "Generate an internal PAdES seal (self-signed)",
                    "execute_generate_seal",
                ),
            ],
        )

    def test_the_repository_settings_column_carries_its_three_entries(self):
        # GPT code › Claude configs › Repository settings montre ses deux
        # bascules et l'aperçu, sous leur libellé fixe, avec leur méthode.
        reglages = self._noeud("Repository settings", self._noeud("GPT code"))
        self.assertIsNotNone(reglages, "Repository settings absent de l'arbre")
        self.assertTrue(reglages["is_menu"])
        self.assertEqual(
            [(f["label"], f["method"]) for f in reglages["children"]],
            [
                ("Ultracode by default", "_claude_basculer_ultracode"),
                ("Session message", "_claude_basculer_hook"),
                ("Preview the session message", "_claude_apercu_hook"),
            ],
        )

    def test_the_telemetry_entry_is_a_menu_of_four_leaves(self):
        # [5] du menu principal est un sous-menu de quatre feuilles ; les
        # autres entrées gardent leur numéro.
        noeud = self._noeud("Navigation telemetry")
        self.assertIsNotNone(noeud, "menu Navigation telemetry absent")
        self.assertTrue(noeud["is_menu"])
        self.assertEqual(
            [(f["label"], f["method"]) for f in noeud["children"]],
            [
                ("Navigation telemetry (TUI)", "_todo_telemetry_tui"),
                ("Navigation telemetry (WEB)", "_todo_telemetry_web"),
                ("Stop the web interface", "_todo_web_stop"),
                ("Desktop window", "_todo_desktop_window"),
            ],
        )
        racine = [enfant["label"] for enfant in self.arbre["children"]]
        self.assertEqual(
            racine,
            [
                "Execute",
                "Install",
                "Assistant",
                "Healthcheck",
                "Navigation telemetry",
                "Configuration",
            ],
        )

    def test_install_lists_what_it_installs_by_a_key(self):
        # Les trois installations par touche sont des feuilles sans
        # entrée, la question d'Install n'étant pas un message `menu`, et
        # dangereuses : elles posent des paquets. Ni la TUI ni la page web
        # ne les lancent. Les versions d'Odoo, que rend une méthode, ne se
        # lisent pas sans l'appeler.
        noeud = self._noeud("Install")
        self.assertEqual(
            [
                (
                    f["label"],
                    f["method"],
                    f["kwargs"],
                    f.get("entry"),
                    f.get("danger"),
                )
                for f in noeud["children"]
            ],
            [
                (
                    "ERPLibre only, without Odoo, with the required Python",
                    "_install_choisir",
                    {
                        "cible": "q",
                        "cmd": "./script/install/install_erplibre.sh",
                    },
                    "",
                    True,
                ),
                (
                    "All Odoo versions with ERPLibre",
                    "_install_choisir",
                    {"cible": "w", "cmd": "make install_odoo_all_version"},
                    "",
                    True,
                ),
                (
                    "ERPLibre with the mobile home application",
                    "_install_choisir",
                    {"cible": "m", "cmd": "./mobile/install_and_run.sh"},
                    "",
                    True,
                ),
            ],
        )

    def test_update_lists_each_configured_update(self):
        # Chaque entrée d'`update_from_makefile` est une feuille d'Update,
        # que lance execute_from_configuration avec l'entrée elle-même.
        config = json.loads((TODO_DIR / "todo.json").read_text())
        expected = [
            ("execute_from_configuration", {"instance": entry})
            for entry in config["update_from_makefile"]
        ]
        [update] = [
            n
            for n in self._noeud("Code")["children"]
            if n["label"] == "Update"
        ]
        leaves = [
            (f.get("method"), f.get("kwargs")) for f in update["children"]
        ]
        self.assertTrue(expected)
        self.assertEqual(leaves[: len(expected)], expected)

    def test_configuration_and_update_come_from_the_registry(self):
        # Le registre donne chaque entrée : Fork et Reset, les kwargs de
        # _pref_edit, la méthode d'Upgrade Odoo. Un libellé qui finit par
        # un suffixe calculé n'a pas d'entrée fixe.
        [configuration] = [
            n for n in self.arbre["children"] if n["label"] == "Configuration"
        ]
        self.assertEqual(
            [
                (f["label"], f["method"], f["kwargs"], f["section"])
                + ((f["entry"],) if "entry" in f else ())
                for f in configuration["children"]
            ],
            [
                ("Language / Langue", "_change_language", {}, "Interface", ""),
                (
                    "QEMU deployment interface",
                    "_pref_edit",
                    {"key": "qemu_deploy_ui"},
                    "Interface",
                    "",
                ),
                (
                    "Display while deploying",
                    "_pref_edit",
                    {"key": "qemu_deploy_progress"},
                    "Interface",
                    "",
                ),
                (
                    "Odoo migration interface",
                    "_pref_edit",
                    {"key": "migration_ui"},
                    "Interface",
                    "",
                ),
                (
                    "Fork - Open TODO in a new tab",
                    "_fork_todo",
                    {},
                    "Interface",
                ),
                (
                    "Reset all preferences",
                    "_reset_preferences",
                    {},
                    "Maintenance",
                ),
            ],
        )
        [update] = [
            n
            for n in self._noeud("Code")["children"]
            if n["label"] == "Update"
        ]
        config = json.loads((TODO_DIR / "todo.json").read_text())
        # La mise à jour des dépôts git vit dans Git repository.
        self.assertEqual(
            [
                (f["label"], f.get("method"), f.get("kwargs"))
                for f in update["children"]
            ],
            [
                (
                    e.get("prompt_description_key") or e["prompt_description"],
                    "execute_from_configuration",
                    {"instance": e},
                )
                for e in config["update_from_makefile"]
            ]
            + [
                ("Upgrade Odoo - Migration Database", "_upgrade_odoo", {}),
                ("Upgrade Poetry - Dependency of Odoo", "upgrade_poetry", {}),
            ],
        )

    def test_the_dangerous_nodes_are_the_declared_ones(self):
        # Seul un nœud qui porte "danger" ne se lance ni de la TUI ni de
        # la page web : l'effacement d'une base, le retrait d'un dépôt d'un
        # manifeste, la suppression de branches et l'archivage de forks, les
        # actions du serveur git de production, qui tournent en root, les
        # installateurs de shell, ceux de Python, qui posent ou remplacent
        # des venvs et des outils, et la mise à jour de Poetry, qui réécrit
        # des fichiers suivis,
        # chaque entrée des familles QEMU et Proxmox qui efface ce que la
        # TUI ne rend pas par elle-même, pose des paquets ou un service, ici
        # ou sur un hôte distant, agit en root sur un hôte, écrit la
        # configuration SSH du compte ou crée de vraies machines, la
        # suppression d'un serveur de modèles connu, les deux recherches qui
        # sondent sans confirmation les VM de la machine ou les hôtes de
        # ~/.ssh/config, le retrait d'une version d'Odoo, la restauration
        # par-dessus et l'effacement d'une base ou des volumes du conteneur
        # ERPLibre, dans System, l'espace à récupérer, les caches vidés par
        # sudo, le cache des VM qui ouvre ses nettoyages, ceux des
        # conteneurs et l'outil de mémoire que sudo installe, la
        # synchronisation et la reconfiguration des dépôts de
        # Repo, ce qui, dans la démonstration de la passerelle et le
        # modem, installe, agit en root, écrit une règle ou un service
        # système, envoie un SMS ou passe un vrai appel, et la remise à
        # zéro des préférences. S'y ajoute ce qui crée de vraies machines,
        # même après confirmation : déployer des VM QEMU, lancer les tests
        # du cache. Puis ce qui agit sans rien demander : arrêter ou
        # relancer Odoo ou lancer une cible make sur un hôte distant,
        # démarrer une composition, restaurer par-dessus la base de même
        # nom, synchroniser ou geler un dépôt, avancer des forks sur
        # GitHub, ajouter les remotes du serveur git local, y pousser ou
        # le servir, réécrire todo.json, les manifestes d'addons ou les
        # images d'Odoo. Puis les gestes en root : les gestes systemd du
        # service du cache des VM et de celui du moteur de conteneurs,
        # télécharger une image cloud par sudo,
        # écrire un réglage du nettoyage automatique. Puis ce qui installe
        # ou retire : RTK et son crochet global, les plugins et les
        # marketplaces de Claude Code, l'environnement de lecture de
        # Transform data, et l'anonymisation, qui réécrit une base en
        # place. La mise à jour de Poetry porte `danger` sous Update comme
        # sous Python. Enfin les éléments de todo.json qui portent
        # "danger": true : les trois instances de Run, qui, pour une
        # nouvelle instance, effacent leur base, Format modified code, qui
        # réécrit des fichiers suivis, Stash all code, qui remise chaque
        # dépôt, et l'éditeur de la configuration git globale ; leurs
        # `kwargs` portent l'élément. Les `kwargs` distinguent les actions
        # de production de celles du serveur local, au même chemin.
        config = json.loads((TODO_DIR / "todo.json").read_text())

        def configured(key, label):
            [element] = [
                e
                for e in config[key]
                if e.get("prompt_description_key") == label
            ]
            return {"instance": element}

        dangerous = []

        def walk(node, path):
            for child in node["children"]:
                here = f"{path} › {child['label']}"
                if child.get("danger"):
                    dangerous.append((here, child.get("kwargs")))
                walk(child, here)

        walk(self.arbre, "TODO")
        longtest = "TODO › Execute › Test › Long test"
        python = "TODO › Execute › Python"
        git = "TODO › Execute › Git repository"
        actions = f"{git} › Git local server › Actions"
        shell = "TODO › Execute › Shell"
        deploy = "TODO › Execute › Deploy"
        cache = f"{deploy} › QEMU cache"
        network = "TODO › Execute › Network"
        docker = "TODO › Execute › Docker / Podman"
        system = "TODO › Execute › System"
        modem = "TODO › Assistant › Modem"
        # Les trois entrées de Repo qui lancent `repo sync` ou
        # `make repo_configure_all` sans confirmation.
        repo = [
            ("🔄 Synchronize the repositories", {}),
            (
                "🔁 Switch to development: each repository follows its branch",
                {},
            ),
            (
                "📌 Switch to production: each repository on its frozen commit",
                {"freeze": True},
            ),
        ]
        self.assertEqual(
            dangerous,
            [
                (
                    "TODO › Execute › Code › Format modified code",
                    configured("code_from_makefile", "Format modified code"),
                ),
                (
                    "TODO › Execute › Code › Update › Upgrade Poetry -"
                    " Dependency of Odoo",
                    {},
                ),
                *[
                    (
                        f"TODO › Execute › Run › {label}",
                        configured("instance", label),
                    )
                    for label in (
                        "Test - Minimal base instance",
                        "Open RobotLibre 🤖 minimal",
                        "Open RobotLibre 🤖 with search enabled",
                    )
                ],
                *[
                    (f"{longtest} › {label}", kwargs)
                    for label, kwargs in (
                        (
                            "Nested Proxmox depth: run it",
                            {"script": "deep_proxmox.py"},
                        ),
                        (
                            "Nested QEMU depth: run it",
                            {"script": "deep_qemu.py"},
                        ),
                        (
                            "Download cache: two VMs, measure",
                            {"nom": "qemu_cache.py", "args": ""},
                        ),
                        (
                            "Download cache: measure, then cut the upstream",
                            {"nom": "qemu_cache.py", "args": "--hors-ligne"},
                        ),
                        ("ERPLibre on NixOS: run it", {}),
                        ("Undo what the descent created", {}),
                    )
                ],
                ("TODO › Execute › Uninstall › Remove an Odoo version", {}),
                (
                    "TODO › Execute › Uninstall › Remove every Odoo version",
                    {"tout": True},
                ),
                (
                    "TODO › Execute › Image Odoo › Regenerate every image of"
                    " an Odoo version",
                    {"tout": True},
                ),
                (
                    "TODO › Execute › Image Odoo › Regenerate one image",
                    {"tout": False},
                ),
                (
                    "TODO › Execute › Analyse module › 🚫 Disable"
                    " auto_install in repositories of the manifest",
                    {},
                ),
                *[
                    (f"{python} › {label}", {})
                    for label in (
                        "Python versions - Install or update the venvs,"
                        " without the git repos",
                        "Upgrade Poetry - Dependency of Odoo",
                        "Install mise - Precompiled Python",
                        "Install uv - Faster pip",
                    )
                ],
                *[(f"{git} › Repo › {label}", kw) for label, kw in repo],
                (
                    f"{git} › Stash all code",
                    configured("git_from_makefile", "Stash all code"),
                ),
                (f"{git} › 🔄 Synchronise one repository", {}),
                (f"{git} › 🧊 Freeze one repository on a commit", {}),
                (f"{git} › ➖ Remove a repository from a manifest", {}),
                (f"{git} › ⏩ Update forks from their upstream on GitHub", {}),
                (f"{git} › 🪦 List the orphan forks of an organisation", {}),
                (f"{git} › 🧹 Clean the merged branches of a repository", {}),
                (
                    f"{git} › Configure git local editor to vim",
                    configured(
                        "git_from_makefile",
                        "Configure git local editor to vim",
                    ),
                ),
                *[
                    (
                        f"{actions} › {label}",
                        {"production_ready": False, "action": action},
                    )
                    for label, action in (
                        ("Run all (init + remote + push + serve)", "all"),
                        ("Remote - Add local remotes", "remote"),
                        ("Push - Push to local server", "push"),
                        ("Serve - Start git daemon", "serve"),
                    )
                ],
                *[
                    (
                        f"{actions} › {label}",
                        {"production_ready": True, "action": action},
                    )
                    for label, action in (
                        ("Run all (init + remote + push + serve)", "all"),
                        ("Init - Create bare repos", "init"),
                        ("Remote - Add local remotes", "remote"),
                        ("Push - Push to local server", "push"),
                        ("Serve - Start git daemon", "serve"),
                    )
                ],
                ("TODO › Execute › Database › Restore from backup (.zip)", {}),
                ("TODO › Execute › Database › Erase databases", {}),
                *[
                    (f"TODO › Execute › Transform data › {label}", {})
                    for label in (
                        "Anonymise an Odoo database or a backup",
                        "Install the reading environment",
                    )
                ],
                (f"{shell} › Install Starship on Shell", {}),
                (f"{shell} › Install Claude Code", {}),
                (f"{shell} › Install opencode", {}),
                (
                    "TODO › Execute › GPT code › Add an automation with"
                    " Claude in todo.py",
                    {},
                ),
                *[
                    (f"TODO › Execute › GPT code › RTK › {label}", {})
                    for label in (
                        "Install RTK",
                        "Initialize global auto-rewrite hook",
                    )
                ],
                *[
                    (f"TODO › Execute › GPT code › Plugins › {label}", {})
                    for label in (
                        "Install the ERPLibre preferred list",
                        "Install a plugin by name",
                        "Add a marketplace",
                        "Update the marketplaces and the plugins",
                        "Uninstall a plugin",
                    )
                ],
                *[
                    (f"{deploy} › SSH › SSH - {label}", {})
                    for label in (
                        "Sync files (rsync)",
                        "Install ERPLibre",
                        "Stop Odoo",
                        "Restart Odoo",
                        "Run make target",
                        "Install systemd service",
                        "Configure nginx + SSL",
                    )
                ],
                (
                    f"{deploy} › QEMU/KVM › Deploy VM(s) (one or many)",
                    {"dry_run": False},
                ),
                *[
                    (f"{deploy} › QEMU/KVM › {label}", {})
                    for label in (
                        "Download a cloud image only",
                        "Resize a VM disk",
                        "Delete VM(s)",
                        "SSH configuration (~/.ssh/config, ProxyJump)",
                        "Recreate the VM subnet (stop, redefine, restart)",
                        "Clean up QEMU (orphan files)",
                    )
                ],
                *[
                    (f"{deploy} › Proxmox VE › {label}", {})
                    for label in (
                        "Deploy a VM on the Proxmox host",
                        "Download a cloud image on the host",
                        "Resize a VM disk",
                        "Delete VM(s)",
                        "Clean up (orphan disks)",
                        "SSH configuration (~/.ssh/config, ProxyJump)",
                    )
                ],
                (f"{deploy} › Deploy - Install NTFY notification server", {}),
                (f"{cache} › Cache - Install or reinstall", {}),
                *[
                    (
                        f"{cache} › Service › Service - {label}",
                        {"verbe": verbe},
                    )
                    for label, verbe in (
                        ("Start (start)", "start"),
                        ("Start at boot (enable)", "enable"),
                        ("Do not start at boot (disable)", "disable"),
                        ("Stop (stop)", "stop"),
                    )
                ],
                *[
                    (f"{cache} › {label}", {})
                    for label in (
                        "Exceptions › Exceptions - Remove the stale ones",
                        "Exceptions › Exceptions - Remove one by its MAC",
                        "Git mirrors › Mirrors - Remove one",
                    )
                ],
                *[
                    (f"{cache} › Age and cleanup › Clean - {label}", {})
                    for label in (
                        "What has not served for a while",
                        "Everything",
                        "Forget one URL",
                    )
                ],
                (f"{cache} › Tests › Test - Choose and run", {}),
                (
                    f"{cache} › Tests › Test - Undo the machines created",
                    {"nom": "qemu_cache.py", "args": "--detruire"},
                ),
                *[
                    (f"{cache} › Automatic cleanup › Cleanup - {label}", kw)
                    for label, kw in (
                        ("Set the age limit", {"cle": "EL_PURGE_AGE"}),
                        ("Set the size ceiling", {"cle": "EL_MAX_SIZE"}),
                        ("Run now", {"a_blanc": False}),
                    )
                ],
                (
                    f"{deploy} › Deploy - Install Asterisk VoIP server"
                    " (hardened)",
                    {},
                ),
                *[
                    (f"{vpn} › VPN - {label}", {})
                    for vpn in (f"{deploy} › VPN", f"{network} › VPN")
                    for label in (
                        "Connect a profile",
                        "Disconnect a profile",
                        "Delete a profile",
                        "Install the client packages",
                    )
                ],
                *[
                    (f"{docker} › Service › {label}", {"geste": geste})
                    for label, geste in (
                        ("Start", "start"),
                        ("Stop", "stop"),
                        ("Restart", "restart"),
                        ("Enable at boot", "enable"),
                        ("Disable at boot", "disable"),
                    )
                ],
                (f"{docker} › Install Docker", {"moteur": "docker"}),
                (f"{docker} › Install Podman", {"moteur": "podman"}),
                *[
                    (f"{docker} › {label}", {})
                    for label in (
                        "Remove unused images, containers and volumes",
                        "By workspace - a compose project and what it holds",
                        "Images one by one",
                    )
                ],
                (
                    f"{docker} › Compose › Start in the background",
                    {"args": ["up", "-d"]},
                ),
                (f"{docker} › Compose › Stop", {"args": ["down"]}),
                (
                    f"{docker} › ERPLibre container › Delete the volumes:"
                    " databases, filestore, configuration",
                    {"script": "./script/docker/docker_volume_clean.sh"},
                ),
                (f"{docker} › Restore a .zip backup into the container", {}),
                (f"{docker} › Delete a database of the container", {}),
                (f"{system} › Space to reclaim", {}),
                (f"{system} › System caches (sudo)", {}),
                (f"{system} › QEMU download cache - size and cleanup", {}),
                *[
                    (f"{system} › Containers › {label}", {})
                    for label in (
                        "Remove unused images, containers and volumes",
                        "By workspace - a compose project and what it holds",
                        "Images one by one",
                    )
                ],
                (f"{system} › CPU memory per process", {}),
                *[
                    (f"TODO › Install › {label}", {"cible": cible, "cmd": cmd})
                    for label, cible, cmd in (
                        (
                            "ERPLibre only, without Odoo, with the required"
                            " Python",
                            "q",
                            "./script/install/install_erplibre.sh",
                        ),
                        (
                            "All Odoo versions with ERPLibre",
                            "w",
                            "make install_odoo_all_version",
                        ),
                        (
                            "ERPLibre with the mobile home application",
                            "m",
                            "./mobile/install_and_run.sh",
                        ),
                    )
                ],
                (
                    "TODO › Assistant › LLM › Servers › Delete a server",
                    {},
                ),
                *[
                    (f"TODO › Assistant › LLM › Search › {label}", {})
                    for label in (
                        "The QEMU VMs of this machine (virsh)",
                        "The hosts of ~/.ssh/config",
                    )
                ],
                *[
                    (f"TODO › Assistant › Gateway › {label}", {})
                    for label in (
                        "sms_run_all",
                        "sms_call_menu",
                        "sms_reset_local",
                        "sms_reset",
                    )
                ],
                *[
                    (f"{modem} › {label}", {})
                    for label in (
                        "State › modem_diag",
                        "Calls › modem_call",
                        "Calls › modem_hangup",
                        "Calls › modem_calls_list",
                        "Calls › voip_call",
                        "SMS › modem_sms_send",
                        "Answering machine › modem_ans_fetch",
                        "Sound › modem_probe_audio",
                        "Sound › modem_uac_toggle",
                        "Sound › modem_audio_rule",
                        "Sound › modem_udev",
                        "VoIP › voip_install",
                        "Service › modem_service_env",
                        "Service › modem_service_install",
                    )
                ],
                *[
                    (f"{modem} › Service › {label}", {"action": action})
                    for label, action in (
                        ("modem_service_start", "start"),
                        ("modem_service_stop", "stop"),
                        ("modem_service_enable", "enable"),
                        ("modem_service_disable", "disable"),
                    )
                ],
                (f"{modem} › Service › modem_service_remove", {}),
                ("TODO › Configuration › Reset all preferences", {}),
            ],
        )

    def test_the_dangerous_elements_of_todo_json(self):
        # Les éléments de todo.json qui portent "danger" : les instances
        # qui, pour une nouvelle instance, effacent leur base, le formatage
        # qui réécrit des fichiers suivis, la remise de tous les dépôts, et
        # chaque élément dont la commande écrit la configuration git
        # globale ; la clé vaut true là où elle est. Ce test ne lit que
        # todo.json : les `Entry` des menus déclarés n'y passent pas.
        config = json.loads((TODO_DIR / "todo.json").read_text())
        marked, global_git = [], []
        for key, elements in config.items():
            for element in elements if isinstance(elements, list) else []:
                label = element.get("prompt_description_key")
                if "danger" in element:
                    marked.append((key, label, element["danger"]))
                if "git config --global" in element.get("bash_command", ""):
                    global_git.append((key, label, element.get("danger")))
        self.assertEqual(
            marked,
            [
                ("instance", "Test - Minimal base instance", True),
                ("instance", "Open RobotLibre 🤖 minimal", True),
                ("instance", "Open RobotLibre 🤖 with search enabled", True),
                ("code_from_makefile", "Format modified code", True),
                ("git_from_makefile", "Stash all code", True),
                (
                    "git_from_makefile",
                    "Configure git local editor to vim",
                    True,
                ),
            ],
        )
        self.assertTrue(global_git)
        self.assertEqual(
            [d for _, _, d in global_git], [True] * len(global_git)
        )

    def test_a_submenu_carries_the_entry_its_parent_shows(self):
        # Le fil d'Ariane dit « Code », le menu Exécution montre « Code -
        # Developer tools » : la page web cherche celle-ci pour y entrer,
        # la clé de l'entrée déclarée qui ouvre le sous-menu.
        code = self._noeud("Code")
        self.assertEqual(code["entry"], "Code - Developer tools")
        deploy = self._noeud("Deploy")
        [ssh] = [n for n in deploy["children"] if n["label"] == "SSH"]
        self.assertEqual(ssh["entry"], "SSH (remote host)...")
        [update] = [n for n in code["children"] if n["label"] == "Update"]
        self.assertEqual(
            update["entry"],
            "Update - Update all developed staging source code",
        )
        # Deux menus « Actions » : leurs entrées les distinguent.
        server = self._noeud("Git local server")
        self.assertEqual(
            [n["entry"] for n in server["children"]],
            [
                "Deploy a local git server (~/.git-server)",
                "Deploy a production git server (/srv/git, root required)",
            ],
        )
        # Une feuille n'en porte pas : son libellé est celui de son entrée.
        self.assertNotIn("entry", self._noeud("Show code status"))
        # Le menu LLM : Search garde son entrée, et une feuille dont le
        # libellé finit par un suffixe calculé a une entrée vide.
        llm = self._noeud("LLM")
        self.assertEqual(
            self._noeud("Search", llm)["entry"], "Search for a server…"
        )
        [gpt] = [
            n
            for n in llm["children"]
            if n.get("method") == "_llm_gpt_catalogue"
        ]
        self.assertEqual((gpt["label"], gpt["entry"]), ("gpt tools", ""))

    def test_assistant_opens_llm_mail_gateway_and_modem(self):
        # Le courriel, dont les menus sans segment restent hors de
        # l'arbre, y est une feuille : la TUI l'ouvre par la méthode de
        # TODO qui passe la main à mail/menu.py. La démonstration de la
        # passerelle et le modem sont des menus déclarés, sous leur segment.
        assistant = self._noeud("Assistant")
        self.assertEqual(
            [
                (node["label"], node["is_menu"], node.get("method"))
                for node in assistant["children"]
            ],
            [
                ("LLM", True, None),
                ("mail_menu", False, "_assistant_mail"),
                ("Gateway", True, None),
                ("Modem", True, None),
            ],
        )

    def test_the_modem_opens_the_gateway_of_the_modem_as_a_leaf(self):
        # La démonstration du modem est celle de la passerelle, sur un autre
        # matériel : une feuille du modem, que la TUI lance par la méthode
        # qui l'ouvre sur le modem, et non le nœud Gateway, dont les
        # feuilles se lancent sur le téléphone.
        modem = self._noeud("Modem")
        self.assertEqual(
            [
                (node["label"], node.get("method"))
                for node in modem["children"]
                if not node["is_menu"]
            ],
            [
                ("modem_dialer", "_modem_dialer"),
                ("modem_gateway_agent", "_modem_gateway"),
            ],
        )

    def test_a_submenu_its_parent_does_not_name_has_an_empty_entry(self):
        # Le menu LLM calcule le libellé de l'entrée qui ouvre Servers : son
        # `entry` est vide, comme celui d'une feuille que son menu ne nomme
        # pas, et la page ne donne de ▶ ni à lui ni à ses feuilles.
        servers = self._noeud("Servers", self._noeud("LLM"))
        self.assertTrue(servers["is_menu"])
        self.assertEqual(servers["entry"], "")

    def test_no_submenu_entry_is_a_sibling_leaf_label(self):
        # La page répond à un menu l'entrée d'un sous-menu par ses lettres
        # et ses chiffres : une feuille voisine qui s'y réduit lancerait sa
        # commande au lieu d'ouvrir le sous-menu.
        def reduit(libelle):
            texte = unicodedata.normalize("NFD", libelle).lower()
            return "".join(
                c for c in texte if unicodedata.category(c)[0] in "LN"
            )

        def parcours(noeud):
            feuilles = {
                reduit(n["label"])
                for n in noeud["children"]
                if not n["is_menu"]
            }
            for enfant in noeud["children"]:
                if enfant["is_menu"]:
                    cle = reduit(enfant.get("entry", enfant["label"]))
                    if cle:
                        self.assertNotIn(cle, feuilles, enfant["label"])
                    parcours(enfant)

        parcours(self.arbre)

    def test_the_unit_test_entry_runs_the_whole_suite(self):
        # [5] › [1] lance une feuille par sa méthode et ses kwargs : la
        # suite unitaire part entière, par le lanceur, sans motif.
        kwargs = {
            n["label"]: n.get("kwargs")
            for n in self._noeud("Test")["children"]
        }
        self.assertEqual(kwargs["ERPLibre unit tests"], {})
        self.assertNotIn("Mail unit tests", kwargs)
        self.assertNotIn("Analyse unit tests", kwargs)

    def test_each_leaf_of_the_tree_binds_its_arguments(self):
        # [5] › [1] appelle une feuille avec ses kwargs : une méthode qui
        # attend un argument que l'arbre ne donne pas lève dans la TUI au
        # lieu de lancer sa commande. Chaque feuille de l'arbre, toutes
        # familles, lie les siens ; seules les feuilles gardées (`when`),
        # Mobile et celles de Gateway qui n'existent que pour un matériel
        # ou un mode, n'ont pas de méthode, et la TUI ne les lance pas.
        import inspect

        from script.todo.todo import TODO

        def leaves(node):
            for child in node["children"]:
                if child["is_menu"]:
                    yield from leaves(child)
                else:
                    yield child

        found = list(leaves(self.arbre))
        bound = [leaf for leaf in found if leaf.get("method")]
        self.assertGreater(len(bound), 250)
        self.assertEqual(
            [leaf["label"] for leaf in found if not leaf.get("method")],
            [
                "Mobile - Compile and run software",
                "sms_phone_menu",
                "modem_sms_list",
                "sms_pair_menu",
                "sms_reset_local",
                "sms_reset",
            ],
        )
        for leaf in bound:
            with self.subTest(leaf=leaf["label"]):
                method = getattr(TODO, leaf["method"])
                inspect.signature(method).bind(None, **leaf["kwargs"])

    def test_the_session_listing_keeps_its_key(self):
        # Le libellé de [1] finit par le compte des sessions, calculé au
        # dessin : sa feuille garde la clé de l'entrée, et une entrée vide.
        sessions = self._noeud("Claude Code")
        self.assertEqual(
            [
                (n["label"], n["method"], n.get("entry"))
                for n in sessions["children"]
            ],
            [
                ("List local sessions", "_claude_lister", ""),
                ("Ask a question to a session", "_claude_questionner", None),
                (
                    "Resume a session in a new terminal",
                    "_claude_reprendre",
                    None,
                ),
            ],
        )

    def test_git_lists_its_configured_entries(self):
        # Repo, que Git repository ouvre et qui dessine son menu lui-même,
        # est un menu sans feuille ; les éléments de `git_from_makefile`
        # suivent les entrées fixes de leur section, Repositories pour le
        # groupe « repositories », Settings pour « configuration », Tools
        # pour les autres, chacun lancé par `_git_from_configuration`. Les
        # outils de shell vivent dans Shell.
        config = json.loads((TODO_DIR / "todo.json").read_text())
        git = self._noeud("Git repository")
        groups = ("repositories", "configuration")

        def configured(group, section):
            return [
                (
                    e["prompt_description_key"],
                    "_git_from_configuration",
                    {"instance": e},
                    section,
                )
                for e in config["git_from_makefile"]
                if (
                    e.get("menu_group")
                    if e.get("menu_group") in groups
                    else None
                )
                == group
            ]

        def fixed(section, *entries):
            return [(label, method, {}, section) for label, method in entries]

        self.assertEqual(
            [n["label"] for n in git["children"] if n["is_menu"]],
            ["Repo", "Git local server"],
        )
        self.assertEqual(
            [
                (n["label"], n["method"], n["kwargs"], n["section"])
                for n in git["children"]
                if not n["is_menu"]
            ],
            [
                *configured("repositories", "Repositories"),
                *fixed(
                    "Repositories",
                    (
                        "🔄 Synchronise one repository",
                        "_git_synchroniser_depot",
                    ),
                    (
                        "🧊 Freeze one repository on a commit",
                        "_git_regeler_depot",
                    ),
                ),
                *fixed(
                    "Manifest",
                    (
                        "➕ Add a repository to a manifest",
                        "_git_ajouter_depot",
                    ),
                    (
                        "📁 Add a repository from an existing directory",
                        "_git_ajouter_existant",
                    ),
                    (
                        "➖ Remove a repository from a manifest",
                        "_git_retirer_depot",
                    ),
                ),
                *fixed(
                    "Forks",
                    (
                        "🍴 Fork a repository for an organisation",
                        "_git_fork_organisation",
                    ),
                    (
                        "🔭 Add the upstream remote of a repository",
                        "_git_ajouter_amont",
                    ),
                    (
                        "⏩ Update forks from their upstream on GitHub",
                        "_git_mettre_forks_a_jour",
                    ),
                    (
                        "🪦 List the orphan forks of an organisation",
                        "_git_forks_orphelins",
                    ),
                    (
                        "🔑 Check the GitHub token (scopes, organisation)",
                        "_git_verifier_jeton",
                    ),
                ),
                *fixed(
                    "Branches",
                    (
                        "🌿 Create a branch in a repository",
                        "_git_creer_branche",
                    ),
                    (
                        "🌳 Create the same branch in several repositories",
                        "_git_creer_branche_plusieurs",
                    ),
                    (
                        "🧹 Clean the merged branches of a repository",
                        "_git_nettoyer_branches",
                    ),
                ),
                *fixed(
                    "Pull requests",
                    (
                        "📋 List the pull requests of an organisation",
                        "_git_lister_pull_requests",
                    ),
                    (
                        "📬 Open a pull request from the current branch",
                        "_git_creer_pull_request",
                    ),
                    (
                        "🚦 Status of my pull requests (review, CI, merged)",
                        "_git_statut_mes_pull_requests",
                    ),
                ),
                *fixed(
                    "Settings",
                    (
                        "Install git hooks (commit-msg, pre-commit)",
                        "_git_install_hooks",
                    ),
                    (
                        "Set merge.conflictStyle to zdiff3 (global)",
                        "_git_set_conflict_style",
                    ),
                ),
                *configured("configuration", "Settings"),
                *fixed(
                    "Tools",
                    ("Add a remote to a local repository", "_git_add_remote"),
                ),
                *configured(None, "Tools"),
                *fixed(
                    "Server",
                    (
                        "Kill git daemon server process",
                        "process_kill_git_daemon",
                    ),
                ),
            ],
        )
        for group in (*groups, None):
            self.assertTrue(configured(group, ""), group)

    def test_shell_lists_the_three_installers(self):
        shell = self._noeud("Shell")
        self.assertEqual(
            [
                (n["label"], n["method"], n["section"], n.get("danger"))
                for n in shell["children"]
            ],
            [
                (
                    "Install Starship on Shell",
                    "_shell_install_starship",
                    "Installation",
                    True,
                ),
                (
                    "Install Claude Code",
                    "_shell_install_claude_code",
                    "Installation",
                    True,
                ),
                (
                    "Install opencode",
                    "_shell_install_opencode",
                    "Installation",
                    True,
                ),
            ],
        )

    def test_each_actions_menu_passes_its_mode(self):
        # [5] › [1] lance une feuille par sa méthode et ses kwargs : sans
        # `production_ready`, une action du serveur de production se
        # lancerait en mode local.
        server = self._noeud("Git local server")
        self.assertEqual(
            [
                {n["kwargs"].get("production_ready") for n in m["children"]}
                for m in server["children"]
            ],
            [{False}, {True}],
        )

    def test_changing_the_proxmox_host_from_the_tui_picks_another(self):
        # La TUI lance une feuille par sa méthode et ses kwargs : celle de
        # « Change the Proxmox host » oublie l'hôte retenu PUIS en fait
        # choisir un autre, comme le menu ; oublier seul laisserait Proxmox
        # VE sans hôte.
        from script.todo.todo import TODO

        [leaf] = [
            child
            for child in self._noeud("Proxmox VE")["children"]
            if child["label"] == "Change the Proxmox host"
        ]
        calls = []
        with (
            patch.object(
                TODO, "_pve_forget_host", lambda todo: calls.append("forget")
            ),
            patch.object(
                TODO, "_pve_pick_host", lambda todo: calls.append("pick")
            ),
        ):
            getattr(TODO.__new__(TODO), leaf["method"])(**leaf["kwargs"])
        self.assertEqual(calls, ["forget", "pick"])


class TestQemuMenu(unittest.TestCase):
    """QEMU/KVM : vingt entrées fixes, puis celles de `qemu_from_makefile`,
    dont une section, qui ne prend pas de numéro.

    Les commandes sont des doubles, aucune ne part ; virsh est tenu pour
    présent, HOME est temporaire, la langue fixée et la télémétrie de
    navigation neutralisée.
    """

    ENTRIES = [
        {"prompt_description": "Forged one", "bash_command": "forged_one"},
        {"section": "Forged section"},
        {"prompt_description": "Forged two", "bash_command": "forged_two"},
    ]

    def setUp(self):
        from script.todo import todo_i18n
        from script.todo.todo import TODO

        saved = todo_i18n._current_lang
        self.addCleanup(setattr, todo_i18n, "_current_lang", saved)
        todo_i18n.use_lang("en")
        home = tempfile.TemporaryDirectory()
        self.addCleanup(home.cleanup)
        for patcher in (
            patch.dict(os.environ, {"HOME": home.name}),
            patch("script.todo.todo_telemetry.record"),
            patch.object(TODO, "_qemu_ensure_tools", return_value=True),
        ):
            patcher.start()
            self.addCleanup(patcher.stop)
        self.todo = TODO()
        self.todo.config_file.get_config = lambda key: [
            dict(entry) for entry in self.ENTRIES
        ]

    def answer(self, answers):
        """(configurations lancées, appels de [1] et de [20], texte
        affiché) quand QEMU/KVM reçoit `answers`, puis « 0 »."""
        from script.todo.todo import TODO

        ran = []

        def run(todo, instance, **options):
            ran.append(instance.get("bash_command"))

        with (
            patch.object(TODO, "execute_from_configuration", run),
            patch.object(TODO, "_qemu_deploy") as deploy,
            patch.object(TODO, "_qemu_list_images") as images,
            patch("click.prompt", side_effect=[*answers, "0"]),
            redirect_stdout(io.StringIO()) as out,
        ):
            self.assertIs(self.todo.prompt_execute_qemu(), False)
        return ran, [deploy.call_count, images.call_count], out.getvalue()

    def test_each_number_runs_the_entry_it_shows(self):
        # [21] et [22] lancent les deux entrées de la configuration, que
        # sépare une section. « 23 » n'est pas affiché ; « 01 », « 1 »
        # entouré de blancs, « +21 », « ٢١ » (vingt et un en écriture arabe)
        # et « 021 » ne sont pas un numéro affiché.
        answers = ["1", "20", "21", "22", "23"]
        answers += ["01", " 1 ", "+21", "٢١", "021"]
        ran, fixed, out = self.answer(answers)
        self.assertEqual(ran, ["forged_one", "forged_two"])
        self.assertEqual(fixed, [1, 1])
        self.assertEqual(out.count("Command not found !"), 6)


class TestQemuStatistics(unittest.TestCase):
    """Statistics : [r] remet l'historique à zéro, après sa question o/N ;
    une réponse vide, [0], « tout » ou un numéro reviennent sans rien
    effacer. L'historique et libvirt sont des doubles."""

    SUMMARY = {"total": 2, "ok": 2, "failed": 0, "first_ts": 0}
    SUMMARY.update(last_ts=0, median=60, min=60, max=60, total_secs=120)

    def test_only_r_then_yes_erases_the_history(self):
        from script.todo import qemu_install_monitor as mon
        from script.todo import todo_i18n
        from script.todo.todo import TODO

        saved = todo_i18n._current_lang
        self.addCleanup(setattr, todo_i18n, "_current_lang", saved)
        todo_i18n.use_lang("en")
        todo = TODO.__new__(TODO)
        cases = [([""], 0), (["0"], 0), (["tout", "0"], 0), (["1", ""], 0)]
        cases += [(["r", "n", "0"], 0), (["R", "y", "0"], 1)]
        refused = []
        for answers, erased in cases:
            with (
                self.subTest(answers=answers),
                patch.object(mon, "stats_summary", return_value=self.SUMMARY),
                patch.object(mon, "stats_by", return_value=[]),
                patch.object(mon, "virsh_domstates", return_value={}),
                patch.object(mon, "reset_stats", return_value=2) as reset,
                patch("builtins.input", side_effect=answers),
                redirect_stdout(io.StringIO()) as out,
            ):
                todo._qemu_stats()
            self.assertEqual(reset.call_count, erased)
            refused += re.findall(r"Invalid choice: (.*)", out.getvalue())
        question = "\nQEMU statistics\n[r] Reset the statistics\n[0] 🔙 Back"
        self.assertIn(question, out.getvalue())
        # « tout » et « 1 » sont dits invalides, puis la question revient.
        self.assertEqual(refused, ["tout", "1"])


class TestProxmoxMenu(unittest.TestCase):
    """Proxmox VE : dix-huit entrées fixes, puis celles de
    `proxmox_from_makefile`, dont une section, qui ne prend pas de numéro.

    Les commandes sont des doubles, aucune ne part ; l'hôte est tenu pour
    retenu, HOME est temporaire, la langue fixée et la télémétrie de
    navigation neutralisée.
    """

    ENTRIES = [
        {"prompt_description": "Forged one", "bash_command": "forged_one"},
        {"section": "Forged section"},
        {"prompt_description": "Forged two", "bash_command": "forged_two"},
    ]

    def setUp(self):
        from script.todo import todo_i18n
        from script.todo.todo import TODO

        saved = todo_i18n._current_lang
        self.addCleanup(setattr, todo_i18n, "_current_lang", saved)
        todo_i18n.use_lang("en")
        home = tempfile.TemporaryDirectory()
        self.addCleanup(home.cleanup)
        host = {"target": "root@forged-pve", "jump": ""}
        for patcher in (
            patch.dict(os.environ, {"HOME": home.name}),
            patch("script.todo.todo_telemetry.record"),
            patch.object(TODO, "_pve_host", return_value=host),
        ):
            patcher.start()
            self.addCleanup(patcher.stop)
        self.todo = TODO()
        self.todo.config_file.get_config = lambda key: [
            dict(entry) for entry in self.ENTRIES
        ]

    def answer(self, answers):
        """(configurations lancées, appels de [1] et de [17], texte
        affiché) quand Proxmox VE reçoit `answers`, puis « 0 »."""
        from script.todo.todo import TODO

        ran = []

        def run(todo, instance, **options):
            ran.append(instance.get("bash_command"))

        with (
            patch.object(TODO, "execute_from_configuration", run),
            patch.object(TODO, "_pve_deploy") as deploy,
            patch.object(TODO, "_pve_example") as example,
            patch("click.prompt", side_effect=[*answers, "0"]),
            redirect_stdout(io.StringIO()) as out,
        ):
            self.assertIs(self.todo.prompt_execute_proxmox(), False)
        return ran, [deploy.call_count, example.call_count], out.getvalue()

    def test_each_number_runs_the_entry_it_shows(self):
        # [19] et [20] lancent les deux entrées de la configuration, que
        # sépare une section. « 21 » n'est pas affiché ; « 01 », « 1 »
        # entouré de blancs, « +19 », « ١٩ » (dix-neuf en écriture arabe)
        # et « 019 » ne sont pas un numéro affiché.
        answers = ["1", "17", "19", "20", "21"]
        answers += ["01", " 1 ", "+19", "١٩", "019"]
        ran, fixed, out = self.answer(answers)
        self.assertEqual(ran, ["forged_one", "forged_two"])
        self.assertEqual(fixed, [1, 1])
        self.assertEqual(out.count("Command not found !"), 6)

    def test_without_a_host_it_neither_draws_nor_asks(self):
        # Sans hôte retenu ni choisi, Proxmox VE rend False sans dessiner
        # son menu ni poser sa question.
        from script.todo.todo import TODO

        with (
            patch.object(TODO, "_pve_host", return_value=None),
            patch("click.prompt", side_effect=AssertionError("prompt")),
            redirect_stdout(io.StringIO()) as out,
        ):
            self.assertIs(self.todo.prompt_execute_proxmox(), False)
        self.assertEqual(
            out.getvalue(), "🤖 Deploy a virtual machine on Proxmox VE!\n"
        )


class RegistryCoherence:
    """Socle : un menu déclaré au registre mène-t-il où il le dit ?

    Le numéro d'une entrée est sa place dans la déclaration : affichage et
    dispatch ne peuvent pas se désaligner. Reste à dire où mène chaque
    entrée, par le début de sa clé, et c'est EXPECTED, qu'ajouter une
    entrée oblige à compléter. À déclarer par la sous-classe : MENU (la
    méthode qui ouvre le menu, de TODO sauf si `_owner` rend une autre
    classe), EXPECTED et BACK (ce que rend [0]).
    """

    MENU = ""
    EXPECTED = {}
    BACK = False

    def _owner(self):
        """La classe dont MENU est une méthode."""
        from script.todo.todo import TODO

        return TODO

    def setUp(self):
        # `navigate` se remplace dans le module qui définit la méthode :
        # todo.py, un mixin ou database_manager.py.
        method = getattr(self._owner(), self.MENU)
        opened = []
        with patch(
            f"{method.__module__}.navigate",
            lambda todo, menu: opened.append(menu),
        ):
            self._open(method)
        [self.menu] = opened
        self.entries = [e for e in self.menu.entries if isinstance(e, Entry)]

    def _open(self, method):
        """Appelle `method`, qui ouvre le menu : sans objet, quand elle ne
        lit rien de lui avant `navigate`."""
        method(None)

    def _key(self, label):
        for key in self.EXPECTED:
            if label.startswith(key):
                return key
        return label

    def test_its_method_opens_the_menu_it_names(self):
        self.assertEqual(self.menu.name, self.MENU)

    def test_every_entry_reaches_the_method_it_names(self):
        for entry in self.entries:
            key = self._key(entry.key)
            self.assertIn(
                key,
                self.EXPECTED,
                f"« {entry.key} » absente d'EXPECTED : déclarez où elle mène",
            )
            self.assertEqual(entry.action, self.EXPECTED[key], entry.key)

    def test_expected_table_has_no_stale_entry(self):
        keys = {self._key(entry.key) for entry in self.entries}
        self.assertEqual(set(self.EXPECTED) - keys, set())

    def test_zero_goes_back(self):
        self.assertIs(self.menu.back, self.BACK)


class TestDeployMenuNumbering(RegistryCoherence, unittest.TestCase):
    """Deploy : cloner, monter et joindre ERPLibre en local, puis les hôtes
    distants, les VM et le cache de leurs téléchargements, et les VPN.
    Une entrée se reconnaît au début de son libellé."""

    MENU = "prompt_execute_deploy"
    EXPECTED = {
        "Clone ERPLibre locally": "_deploy_clone_erplibre",
        "Configure sshfs": "_configure_sshfs",
        "SSH port forwarding": "_deploy_port_forward",
        "Configure a SOCKS proxy": "_deploy_socks_proxy",
        "SSH (remote host)": "prompt_execute_deploy_ssh",
        "QEMU/KVM": "prompt_execute_qemu",
        "Proxmox VE": "prompt_execute_proxmox",
        "Deploy - Install NTFY": "_deploy_ntfy_server",
        "QEMU cache": "prompt_execute_qemu_cache",
        "Deploy - Install Asterisk": "_deploy_asterisk_server",
        "VPN": "prompt_execute_vpn",
    }


class TestSshMenuNumbering(RegistryCoherence, unittest.TestCase):
    """Deploy › SSH : les opérations sur un hôte distant, dont démarrer,
    arrêter et redémarrer Odoo, trois entrées voisines qu'un décalage
    confondrait."""

    MENU = "prompt_execute_deploy_ssh"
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
    }


class TestQemuMenuNumbering(RegistryCoherence, unittest.TestCase):
    """Le menu QEMU/KVM (QEMU, `menus/deploy.py`), qu'ouvre `qemu_menu.py` :
    vingt entrées, puis celles de `qemu_from_makefile`."""

    MENU = "prompt_execute_qemu"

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
        "Clean up QEMU": "_qemu_cleanup",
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
    }

    def test_the_configured_entries_follow_the_catalog(self):
        last = self.menu.entries[-1]
        self.assertEqual(
            (last.config_key, last.action, last.kwarg),
            ("qemu_from_makefile", "execute_from_configuration", "instance"),
        )

    def test_the_download_is_dangerous_as_on_proxmox(self):
        # Le téléchargement seul lance le script de déploiement par sudo,
        # comme son jumeau de Proxmox VE télécharge sur l'hôte : ni la TUI
        # ni la page web ne le lancent.
        from script.todo.menus import proxmox

        [entry] = [
            e for e in self.entries if e.action == "_qemu_download_image"
        ]
        [twin] = [
            e
            for e in proxmox.PROXMOX.entries
            if isinstance(e, Entry) and e.action == "_pve_fetch_image"
        ]
        self.assertTrue(entry.danger)
        self.assertEqual(entry.danger, twin.danger)


class TestProxmoxMenuNumbering(RegistryCoherence, unittest.TestCase):
    """Le menu Proxmox VE (PROXMOX, `menus/proxmox.py`), qu'ouvre
    `proxmox_menu.py` : dix-huit entrées, puis celles de
    `proxmox_from_makefile`.

    Quatre d'entre elles mènent VOLONTAIREMENT à des méthodes du menu QEMU :
    c'est le même travail, fait par le même code. La table le dit noir sur
    blanc : si quelqu'un les recopiait un jour, ce test montrerait que la
    cible a changé.
    """

    MENU = "prompt_execute_proxmox"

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
        "List available images": "_qemu_list_images",
        "Proxmox - example sequence": "_pve_example",
        "Change the Proxmox host": "_pve_change_host",
    }

    def test_the_configured_entries_follow_the_catalog(self):
        last = self.menu.entries[-1]
        self.assertEqual(
            (last.config_key, last.action, last.kwarg),
            (
                "proxmox_from_makefile",
                "execute_from_configuration",
                "instance",
            ),
        )


class TestVpnMenuNumbering(RegistryCoherence, unittest.TestCase):
    """Le menu VPN (VPN, `menus/proxmox.py`), qu'ouvre `vpn_menu.py`
    depuis Deploy et depuis Network : se connecter, tenir ses profils et
    leurs secrets, équiper la machine."""

    MENU = "prompt_execute_vpn"
    EXPECTED = {
        "VPN - Connect a profile": "_vpn_connect",
        "VPN - Disconnect a profile": "_vpn_disconnect",
        "VPN - Status and diagnosis": "_vpn_diagnose",
        "VPN - Create a profile from a site preset": "_vpn_from_preset",
        "VPN - Import an AnyConnect profile": "_vpn_import_anyconnect",
        "VPN - Add or edit a profile": "_vpn_edit_profile",
        "VPN - Store secrets in the vault": "_vpn_store_secrets",
        "VPN - Show the rendered configuration": "_vpn_show_config",
        "VPN - Delete a profile": "_vpn_delete_profile",
        "VPN - Install the client packages": "_vpn_install",
        "VPN - What can this machine do?": "_vpn_check",
    }


class TestLongTestMenuNumbering(RegistryCoherence, unittest.TestCase):
    """Le menu des tests longs (LONGTEST, `menus/proxmox.py`), qu'ouvre
    `longtest_menu.py` depuis Test : deux descentes imbriquées, le cache de
    téléchargement, ERPLibre sur NixOS, chacun à blanc puis pour de vrai,
    et le défaire."""

    MENU = "prompt_execute_longtest"
    EXPECTED = {
        "Nested Proxmox depth": "_longtest_descente",
        "Nested QEMU depth": "_longtest_descente",
        "Download cache": "_longtest_run",
        "ERPLibre on NixOS": "_longtest_nixos",
        "Undo what the descent created": "_longtest_defaire",
    }


class TestInstallMenuNumbering(RegistryCoherence, unittest.TestCase):
    """Install (INSTALL, `menus/proxmox.py`), qu'ouvre le menu principal :
    trois installations par leur touche, puis une par version d'Odoo, que
    rend `_install_versions` ; [0] quitte, et Install se referme sur le
    choix d'une entrée, que `prompt_install` installe ensuite."""

    MENU = "prompt_install"
    BACK = None
    EXPECTED = {
        "ERPLibre only, without Odoo": "_install_choisir",
        "All Odoo versions": "_install_choisir",
        "ERPLibre with the mobile home": "_install_choisir",
    }

    def _open(self, method):
        # Sans version installée sur disque, prompt_install ouvre le menu
        # sans demander s'il faut mettre à jour.
        from script.todo.todo import TODO

        todo = TODO.__new__(TODO)
        with patch.object(
            TODO, "_versions_installees_presentes", return_value=[]
        ):
            method(todo)

    def test_each_installation_answers_its_key(self):
        self.assertEqual(
            [
                (entry.hotkey, entry.kwargs["cible"], entry.kwargs["cmd"])
                for entry in self.entries
            ],
            [
                ("q", "q", "./script/install/install_erplibre.sh"),
                ("w", "w", "make install_odoo_all_version"),
                ("m", "m", "./mobile/install_and_run.sh"),
            ],
        )
        last = self.menu.entries[-1]
        self.assertEqual(
            (last.method, last.action, last.kwarg),
            ("_install_versions", "_install_choisir", "version"),
        )
        self.assertTrue(self.menu.closes_on_result)
        self.assertFalse(self.menu.closes)


class TestNetworkMenuNumbering(RegistryCoherence, unittest.TestCase):
    """Network : tunnels SSH, mesure de débit, VPN, mandataire inverse
    d'Odoo et certificats locaux."""

    MENU = "prompt_execute_network"
    EXPECTED = {
        "SSH port-forwarding": "generate_network_port_forwarding",
        "Network performance": "generate_network_performance_test",
        "VPN": "prompt_execute_vpn",
        "Odoo reverse proxy": "network_reverse_proxy",
        "Local TLS certificates": "network_local_certificates",
    }


class TestSecurityMenuNumbering(RegistryCoherence, unittest.TestCase):
    """Security : l'audit des dépendances, puis la génération de clé,
    sceau PAdES (sous-menu) et clé SSH."""

    MENU = "prompt_execute_security"
    EXPECTED = {
        "pip-audit": "execute_pip_audit",
        "Seal for PAdES signature": "prompt_execute_seal",
        "SSH key": "execute_generate_ssh_key",
    }


class TestPythonMenuNumbering(RegistryCoherence, unittest.TestCase):
    """Execute › Python (PYTHON, `menus/execute.py`) regroupe des outils
    qui vivent AUSSI ailleurs.

    « Upgrade Poetry » est dans Code › Update et pip-audit dans Security :
    les deux chemins doivent mener à la MÊME méthode. Une copie ici
    divergerait en silence de l'original au premier correctif.
    """

    MENU = "prompt_execute_python"
    EXPECTED = {
        "Lock drift": "execute_poetry_drift",
        "Python versions": "execute_python_versions",
        "Upgrade Poetry": "upgrade_poetry",
        "pip-audit": "execute_pip_audit",
        "Install mise": "execute_install_mise",
        "Install uv": "execute_install_uv",
    }

    def test_les_deux_chemins_menent_a_la_meme_methode(self):
        from script.todo.menus import deploy, execute

        def actions(menu):
            return {e.action for e in menu.entries if isinstance(e, Entry)}

        self.assertIn("upgrade_poetry", actions(execute.UPDATE))
        self.assertIn("execute_pip_audit", actions(deploy.SECURITY))

    def test_each_number_reaches_its_tool(self):
        # L'ordre est fixe : « see [1] » de Python versions renvoie à Lock
        # drift, la première entrée.
        self.assertEqual(
            [entry.action for entry in self.entries],
            [
                "execute_poetry_drift",
                "execute_python_versions",
                "upgrade_poetry",
                "execute_pip_audit",
                "execute_install_mise",
                "execute_install_uv",
            ],
        )
        self.assertEqual(
            (self.menu.crumb, self.menu.intro, self.menu.render),
            ("Python", "Python and Poetry tools!", "once"),
        )

    def test_the_installers_are_dangerous(self):
        # Python versions installe ou remplace des venvs, Upgrade Poetry
        # réécrit les fichiers de dépendances suivis, mise et uv posent un
        # outil : ni la TUI ni la page web ne les lancent. Lock drift et
        # pip-audit lisent, et Lock drift demande avant d'installer.
        self.assertEqual(
            [entry.action for entry in self.entries if entry.danger],
            [
                "execute_python_versions",
                "upgrade_poetry",
                "execute_install_mise",
                "execute_install_uv",
            ],
        )


class TestSystemMenuNumbering(RegistryCoherence, unittest.TestCase):
    """Execute › System (SYSTEM, `menus/execute.py`) : le diagnostic du
    poste, l'espace à récupérer et ce qui l'occupe, les caches du système,
    celui des VM et celui des conteneurs, puis la mémoire par processus."""

    MENU = "prompt_execute_system"
    EXPECTED = {
        "System diagnostic": "_system_diagnostic",
        "Space to reclaim": "_system_espace",
        "Heavy directories": "_system_depots_lourds",
        "System caches": "_system_caches_sudo",
        "QEMU download cache": "_system_cache_qemu",
        "Containers": "_system_conteneurs",
        "CPU memory": "_system_cpu",
        "GPU memory": "_system_gpu",
    }

    def test_each_number_reaches_its_tool(self):
        self.assertEqual(
            [entry.action for entry in self.entries],
            [
                "_system_diagnostic",
                "_system_espace",
                "_system_depots_lourds",
                "_system_caches_sudo",
                "_system_cache_qemu",
                "_system_conteneurs",
                "_system_cpu",
                "_system_gpu",
            ],
        )
        self.assertEqual(
            (self.menu.crumb, self.menu.intro, self.menu.render),
            ("System", "System and disk space!", "once"),
        )

    def test_what_deletes_or_runs_sudo_is_dangerous(self):
        # L'espace à récupérer efface, les caches du système passent par
        # sudo, le cache des VM ouvre les nettoyages de CACHE_AGE, et la
        # mémoire par processus installe son outil par sudo quand il
        # manque : ni la TUI ni la page web ne les lancent.
        self.assertEqual(
            [entry.action for entry in self.entries if entry.danger],
            [
                "_system_espace",
                "_system_caches_sudo",
                "_system_cache_qemu",
                "_system_cpu",
            ],
        )

    def test_the_vm_cache_opens_cleanups_declared_dangerous(self):
        # La feuille du cache des VM mène aux nettoyages de CACHE_AGE : elle
        # porte `danger` tant que l'un d'eux le porte.
        from script.todo.menus import deploy

        self.assertTrue(
            any(
                e.danger
                for e in deploy.CACHE_AGE.entries
                if isinstance(e, Entry)
            )
        )
        cache = next(
            e for e in self.entries if e.action == "_system_cache_qemu"
        )
        self.assertTrue(cache.danger)


class TestSystemContainersMenuNumbering(RegistryCoherence, unittest.TestCase):
    """Execute › System › Containers (CONTAINERS, `menus/execute.py`) :
    trois nettoyages de Docker / Podman, derrière le poids que rend
    « system df » à l'ouverture."""

    MENU = "_system_conteneurs"
    EXPECTED = {
        "Remove unused": "_container_nettoyage",
        "By workspace": "_container_nettoyer_projets",
        "Images one by one": "_container_nettoyer_images",
    }

    def test_each_number_reaches_its_cleanup(self):
        self.assertEqual(
            [entry.action for entry in self.entries],
            [
                "_container_nettoyage",
                "_container_nettoyer_projets",
                "_container_nettoyer_images",
            ],
        )
        self.assertEqual(
            (self.menu.crumb, self.menu.opens, self.menu.render),
            ("Containers", "_system_conteneurs_ouvre", "once"),
        )

    def test_each_cleanup_is_the_one_of_docker_podman(self):
        # Même clé, même méthode et même `danger` que sous Docker / Podman :
        # chaque nettoyage efface pour de bon.
        from script.todo.menus import deploy

        twins = {
            e.key: e for e in deploy.CONTAINER.entries if isinstance(e, Entry)
        }
        for entry in self.entries:
            twin = twins[entry.key]
            self.assertEqual(
                (entry.action, entry.kwargs, entry.danger),
                (twin.action, twin.kwargs, twin.danger),
                entry.key,
            )
            self.assertTrue(entry.danger, entry.key)


class TestSealMenuNumbering(RegistryCoherence, unittest.TestCase):
    """Execute › Security › PAdES seal (SEAL, `menus/deploy.py`) : l'état
    des sceaux générés, le guide de la clé interne ou externe, puis la
    génération."""

    MENU = "prompt_execute_seal"
    EXPECTED = {
        "Status of the generated seals": "execute_seal_status",
        "Internal or external key?": "execute_seal_guide",
        "Generate an internal PAdES seal": "execute_generate_seal",
    }

    def test_each_number_reaches_its_step(self):
        self.assertEqual(
            [entry.action for entry in self.entries],
            [
                "execute_seal_status",
                "execute_seal_guide",
                "execute_generate_seal",
            ],
        )
        self.assertEqual(
            (
                self.menu.crumb,
                self.menu.intro,
                self.menu.mark,
                self.menu.render,
            ),
            ("PAdES seal", "PAdES signature seal", "🔏", "once"),
        )

    def test_the_texts_cite_the_entries_they_name(self):
        """seal_menu.py renvoie à « l'entrée 1 » : ses ENTREE_* sont les
        numéros que le menu affiche, la place de l'entrée dans SEAL."""
        from script.todo import seal_menu

        rangs = {
            entry.action: str(rang)
            for rang, entry in enumerate(self.entries, start=1)
        }
        self.assertEqual(
            (
                seal_menu.ENTREE_ETAT,
                seal_menu.ENTREE_GUIDE,
                seal_menu.ENTREE_GENERER,
            ),
            (
                rangs["execute_seal_status"],
                rangs["execute_seal_guide"],
                rangs["execute_generate_seal"],
            ),
        )

    def test_no_entry_is_dangerous(self):
        # L'état demande avant de retirer un dossier du registre, le guide
        # n'écrit rien, et la génération demande le dossier, l'identité et
        # le mot de passe avant d'écrire la clé : la TUI et la page web
        # lancent les trois.
        self.assertEqual([e.action for e in self.entries if e.danger], [])


class TestInstallUpdateMenuNumbering(RegistryCoherence, unittest.TestCase):
    """Install › Update (INSTALL_UPDATE, `menus/proxmox.py`) : chaque
    entrée mène à la méthode du menu Python ou du menu des dépôts qui fait
    déjà le travail, sous deux sections, Python puis les dépôts."""

    MENU = "prompt_install_update"
    EXPECTED = {
        "Python versions": "execute_python_versions",
        "Lock drift": "execute_poetry_drift",
        "Resynchronize the repositories": "execute_update_repos",
        "⬇️ Pull the repositories": "_git_repo_tirer",
    }

    def test_each_number_reaches_its_tool(self):
        from script.todo.ui.registry import Section

        self.assertEqual(
            [
                ("section", item.key)
                if isinstance(item, Section)
                else ("entry", item.action)
                for item in self.menu.entries
            ],
            [
                ("section", "Python"),
                ("entry", "execute_python_versions"),
                ("entry", "execute_poetry_drift"),
                ("section", "Repositories"),
                ("entry", "execute_update_repos"),
                ("entry", "_git_repo_tirer"),
            ],
        )
        self.assertEqual(
            (self.menu.crumb, self.menu.intro, self.menu.render),
            ("Update", "Update what is installed!", "once"),
        )

    def test_the_installer_and_the_resync_are_dangerous(self):
        # Python versions installe ou remplace des venvs ; la
        # resynchronisation déplace les clones faits à la main, puis
        # régénère le manifeste local et lance `repo sync`, comme les
        # entrées de Repo qui portent `danger`. Lock drift demande avant
        # d'installer, et Pull ne fait que tirer, comme sous Repo.
        self.assertEqual(
            [entry.action for entry in self.entries if entry.danger],
            ["execute_python_versions", "execute_update_repos"],
        )

    def test_each_entry_is_its_twin_elsewhere(self):
        # Même clé, même méthode et même `danger` que sous Execute › Python
        # et sous Repo : un seul geste, où qu'on l'ouvre.
        from script.todo.menus import execute, git

        twins = {
            e.key: e
            for menu in (execute.PYTHON, git.REPO)
            for e in menu.entries
            if isinstance(e, Entry)
        }
        for entry in self.entries:
            if entry.action == "execute_update_repos":
                continue
            twin = twins[entry.key]
            self.assertEqual(
                (entry.action, entry.kwargs, entry.danger),
                (twin.action, twin.kwargs, twin.danger),
                entry.key,
            )


class TestContainerMenuNumbering(RegistryCoherence, unittest.TestCase):
    """Docker / Podman : le moteur, l'inventaire, les nettoyages, qui
    effacent, les images ERPLibre et les bases du conteneur ERPLibre ;
    Install Docker et Install Podman lancent le même installateur, chacun
    pour son moteur."""

    MENU = "prompt_execute_container"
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

    def test_each_install_names_its_engine(self):
        installs = [
            e for e in self.entries if e.action == "_container_install"
        ]
        self.assertEqual(
            [(e.key, e.kwargs) for e in installs],
            [
                ("Install Docker", {"moteur": "docker"}),
                ("Install Podman", {"moteur": "podman"}),
            ],
        )


class TestRootGesturesAreDangerous(unittest.TestCase):
    """Les gestes systemd, par sudo hors de la portée du compte, et les
    réglages écrits par sudo : ni la TUI ni la page web ne les lancent, le
    menu oui. Ce qui lit l'état, le journal ou un aperçu à blanc reste
    lançable de partout."""

    def dangerous(self, menu):
        return [
            (e.action, e.kwargs)
            for e in menu.entries
            if isinstance(e, Entry) and e.danger
        ]

    def test_the_vm_cache_service_gestures(self):
        # Arrêter le service retire ses règles : plus aucune VM n'est
        # détournée ; le démarrer les repose.
        from script.todo.menus import deploy

        self.assertEqual(
            self.dangerous(deploy.CACHE_SERVICE),
            [
                ("_cache_systemctl", {"verbe": verbe})
                for verbe in ("start", "enable", "disable", "stop")
            ],
        )

    def test_the_vm_cache_cleanup_settings(self):
        # Chaque réglage s'écrit par sudo dans le fichier du service, et
        # le lancer tout de suite efface ; l'aperçu à blanc n'écrit rien.
        from script.todo.menus import deploy

        self.assertEqual(
            self.dangerous(deploy.CACHE_CLEANUP),
            [
                ("_cache_nettoyage_regler", {"cle": "EL_PURGE_AGE"}),
                ("_cache_nettoyage_regler", {"cle": "EL_MAX_SIZE"}),
                ("_cache_nettoyage_lancer", {"a_blanc": False}),
            ],
        )

    def test_the_container_engine_service_gestures(self):
        # Hors de la portée du compte, chaque geste passe par sudo
        # systemctl ; l'état et le journal se lisent.
        from script.todo.menus import deploy

        self.assertEqual(
            self.dangerous(deploy.CONTAINER_SERVICE),
            [
                ("_container_geste", {"geste": geste})
                for geste in ("start", "stop", "restart", "enable", "disable")
            ],
        )


class TestTelemetryMenuNumbering(RegistryCoherence, unittest.TestCase):
    """L'entrée [5] du menu principal : TUI, WEB, arrêt de l'interface web,
    fenêtre bureautique.

    [3] arrête un serveur que d'autres onglets peuvent employer : un
    décalage entre l'affichage et le dispatch arrêterait au lieu d'ouvrir.
    """

    MENU = "prompt_telemetry"
    EXPECTED = {
        "Navigation telemetry (TUI)": "_todo_telemetry_tui",
        "Navigation telemetry (WEB)": "_todo_telemetry_web",
        "Stop the web interface": "_todo_web_stop",
        "Desktop window": "_todo_desktop_window",
    }


class TestConfigurationMenuNumbering(RegistryCoherence, unittest.TestCase):
    """Configuration : la langue, trois préférences, Fork, et la remise à
    zéro de toutes les préférences, qui ne se défait pas."""

    MENU = "prompt_configuration"
    BACK = None
    EXPECTED = {
        "Language / Langue": "_change_language",
        "QEMU deployment interface": "_pref_edit",
        "Display while deploying": "_pref_edit",
        "Odoo migration interface": "_pref_edit",
        "Fork - Open TODO in a new tab": "_fork_todo",
        "Reset all preferences": "_reset_preferences",
    }

    def test_each_preference_is_the_one_its_entry_names(self):
        from script.todo.todo import TODO

        for entry in self.entries:
            if entry.action == "_pref_edit":
                title = TODO._PREF_CHOICES[entry.kwargs["key"]][0]
                self.assertEqual(title, entry.key)


class TestHealthcheckMenuNumbering(RegistryCoherence, unittest.TestCase):
    """L'entrée [4] du menu principal : tout vérifier, la liste des
    vérifications, les deux portées, puis une résolution par élément que
    rend `_healthcheck_resolutions`."""

    MENU = "prompt_healthcheck"
    BACK = None
    EXPECTED = {
        "Run every check": "_healthcheck_run",
        "🔎 One check": "_healthcheck_one_check",
        "Files": "_healthcheck_scope",
        "Repositories": "_healthcheck_scope",
    }

    def test_each_scope_entry_cycles_its_own_axis(self):
        from script.todo.todo import TODO

        axes = [e.kwargs["axe"] for e in self.entries if e.kwargs]
        self.assertEqual(axes, list(TODO._HEALTHCHECK_AXES))

    def test_resolutions_follow_the_scopes(self):
        from script.todo.ui.registry import FromMethod

        [offertes] = [
            e for e in self.menu.entries if isinstance(e, FromMethod)
        ]
        self.assertEqual(
            (offertes.method, offertes.action, offertes.kwarg),
            ("_healthcheck_resolutions", "_healthcheck_resolve", "resolution"),
        )
        self.assertIs(self.menu.entries[-1], offertes)
        self.assertEqual(self.menu.opens, "_healthcheck_open")


class TestHealthcheckOneCheckMenuNumbering(
    RegistryCoherence, unittest.TestCase
):
    """La liste qu'ouvre « One check » de Healthcheck : une vérification
    par élément que rend `_healthcheck_checks`, lancée par la même action
    que « Run every check » ; la liste se referme après elle."""

    MENU = "_healthcheck_one_check"
    BACK = None
    EXPECTED = {}

    def test_one_check_runs_through_the_same_action(self):
        from script.todo.ui.registry import FromMethod

        [checks] = self.menu.entries
        self.assertIsInstance(checks, FromMethod)
        self.assertEqual(
            (checks.method, checks.action, checks.kwarg),
            ("_healthcheck_checks", "_healthcheck_run", "check"),
        )
        self.assertTrue(self.menu.closes)


class TestUpdateMenuNumbering(RegistryCoherence, unittest.TestCase):
    """Update : les mises à jour de todo.json, puis la migration d'Odoo et
    celle de Poetry, toujours les deux dernières ; celle des dépôts git vit
    dans Git repository."""

    MENU = "prompt_execute_update"
    EXPECTED = {
        "Upgrade Odoo": "_upgrade_odoo",
        "Upgrade Poetry": "upgrade_poetry",
    }

    def test_the_configured_updates_come_first(self):
        first = self.menu.entries[0]
        self.assertEqual(
            (first.config_key, first.action, first.kwarg),
            ("update_from_makefile", "execute_from_configuration", "instance"),
        )

    def test_upgrade_poetry_is_dangerous_as_under_python(self):
        # La même méthode réécrit les fichiers de dépendances suivis, d'où
        # qu'on l'ouvre : ni la TUI ni la page web ne la lancent.
        from script.todo.menus import execute

        [entry] = [e for e in self.entries if e.action == "upgrade_poetry"]
        [twin] = [
            e for e in execute.PYTHON.entries if e.action == "upgrade_poetry"
        ]
        self.assertTrue(entry.danger)
        self.assertEqual(entry.danger, twin.danger)


class TestExecuteMenuNumbering(RegistryCoherence, unittest.TestCase):
    """Le menu Execute : vingt-deux sous-menus, en six sections.

    Une entrée se reconnaît au début de son libellé, avant « - » : « Doc »
    et « Docker / Podman » commencent de même.
    """

    MENU = "prompt_execute"
    BACK = None
    # Chaque entrée du menu et la méthode qu'elle DOIT atteindre. Sans cette
    # table, le test ne vérifie que l'alignement des numéros — et laisse
    # passer le défaut même qu'une renumérotation produit : une entrée qui
    # garde son rang mais atterrit dans le mauvais écran.
    #
    # Une renumérotation, l'opération risquée, ne touche PAS cette table.
    # Ajouter ou retirer une entrée demande d'y toucher, et c'est voulu :
    # c'est le seul moment où quelqu'un doit dire où mène la nouvelle entrée.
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
        "Database": "prompt_execute_database",
        "Analyse": "prompt_execute_analyse",
        "Transform data": "prompt_execute_transform",
        "Shell": "prompt_execute_shell",
        "Doc": "prompt_execute_doc",
        "GPT code": "prompt_execute_gpt_code",
        "Automation": "prompt_execute_function",
        "Deploy": "prompt_execute_deploy",
        "Network": "prompt_execute_network",
        "Security": "prompt_execute_security",
        "Docker / Podman": "prompt_execute_container",
        "System": "prompt_execute_system",
    }

    def _key(self, label):
        """« Doc - Documentation search » -> « Doc »."""
        return label.split(" - ", 1)[0].strip()

    def test_each_submenu_gives_back_false(self):
        # Le navigateur ne lit pas ce que rend une action : un sous-menu qui
        # rendrait autre chose que False pour refermer Execute ne le
        # refermerait plus. Écrit à la main, il ne rend que False ; déclaré,
        # il rend navigate(self, menus_<famille>.<MENU>), dont le menu a
        # `back=False`. Un `return` nu compte pour None, et rien ne tombe de
        # la fin de la méthode, qui rendrait None aussi : sa dernière
        # instruction est un `return`, ou un `while True` sans aucun `break`.
        import inspect
        import textwrap

        from script.todo import menus
        from script.todo.todo import TODO

        for entry in self.entries:
            source = textwrap.dedent(
                inspect.getsource(getattr(TODO, entry.action))
            )
            [method] = ast.parse(source).body
            last = method.body[-1]
            if isinstance(last, ast.While):
                self.assertIsInstance(last.test, ast.Constant, entry.action)
                self.assertIs(last.test.value, True, entry.action)
                breaks = [
                    n for n in ast.walk(last) if isinstance(n, ast.Break)
                ]
                self.assertFalse(breaks, entry.action)
            else:
                self.assertIsInstance(last, ast.Return, entry.action)
            returns = [
                r.value or ast.Constant(None)
                for r in ast.walk(method)
                if isinstance(r, ast.Return)
            ]
            self.assertTrue(returns, entry.action)
            for value in returns:
                if isinstance(value, ast.Constant):
                    self.assertIs(value.value, False, entry.action)
                    continue
                self.assertIsInstance(value, ast.Call, entry.action)
                func = ast.unparse(value.func)
                self.assertEqual(func, "navigate", entry.action)
                self.assertEqual(len(value.args), 2, entry.action)
                menu = value.args[1]
                self.assertIsInstance(menu, ast.Attribute, entry.action)
                self.assertIsInstance(menu.value, ast.Name, entry.action)
                family = menu.value.id.removeprefix("menus_")
                module = getattr(menus, family)
                self.assertIs(
                    getattr(module, menu.attr).back, False, entry.action
                )


class TestCodeMenuNumbering(RegistryCoherence, unittest.TestCase):
    """Code : les entrées de todo.json, puis Open SHELL, Upgrade Module,
    Debug et Update, toujours les quatre dernières."""

    MENU = "prompt_execute_code"
    EXPECTED = {
        "Open SHELL": "open_shell_on_database",
        "Upgrade Module": "upgrade_module",
        "Debug": "debug_ide",
        "Update": "prompt_execute_update",
    }

    def test_the_configured_entries_come_first(self):
        first = self.menu.entries[0]
        self.assertEqual(
            (first.config_key, first.action, first.kwarg),
            ("code_from_makefile", "execute_from_configuration", "instance"),
        )


class TestDebugMenuNumbering(RegistryCoherence, unittest.TestCase):
    """Debug : une entrée, qui ouvre todo.py dans l'IDE."""

    MENU = "debug_ide"
    EXPECTED = {"Debug todo.py": "_debug_todo_py"}

    def test_its_entry_opens_todo_py_in_the_ide(self):
        from script.todo.todo import TODO

        opened = []
        todo = TODO.__new__(TODO)
        todo.open_pycharm_file = lambda *paths: opened.append(paths)
        getattr(todo, self.entries[0].action)()
        folder = os.getcwd()
        self.assertEqual(
            opened, [(folder, os.path.join(folder, "script/todo/todo.py"))]
        )
        self.assertEqual(
            (self.menu.crumb, self.menu.render), ("Debug", "once")
        )


class TestConfigMenuNumbering(RegistryCoherence, unittest.TestCase):
    """Config : quatre générations de la configuration, puis la file
    d'attente des tâches."""

    MENU = "prompt_execute_config"
    EXPECTED = {
        "Generate all configuration": "generate_config",
        "Generate from pre-configuration": (
            "generate_config_from_preconfiguration"
        ),
        "Generate from backup file": "generate_config_from_backup",
        "Generate from database": "generate_config_from_database",
        "Setup queue job": "generate_config_queue_job",
    }


class TestPreconfigurationMenuNumbering(RegistryCoherence, unittest.TestCase):
    """Generate from pre-configuration : trois groupes préréglés, puis
    tout ; chaque entrée génère la configuration de son groupe."""

    MENU = "generate_config_from_preconfiguration"
    EXPECTED = {"base": "generate_config", "all": "generate_config"}

    def test_each_entry_generates_its_group(self):
        self.assertEqual(
            [(entry.key, entry.kwargs) for entry in self.entries],
            [
                ("base", {"add_arg": "--group base"}),
                (
                    "base + code_generator",
                    {"add_arg": "--group base,code_generator"},
                ),
                ("base + image_db", {"add_arg": "--group base,image_db"}),
                ("all", None),
            ],
        )
        self.assertEqual(
            (self.menu.crumb, self.menu.render),
            ("Generate from pre-configuration", "once"),
        )


class TestProcessMenuNumbering(RegistryCoherence, unittest.TestCase):
    """Process : arrêter Odoo sur son port, ou le serveur git daemon."""

    MENU = "prompt_execute_process"
    EXPECTED = {
        "Kill Odoo process": "process_kill_from_port",
        "Kill git daemon": "process_kill_git_daemon",
    }


class TestUninstallMenuNumbering(RegistryCoherence, unittest.TestCase):
    """Uninstall : retirer une version d'Odoo, ou toutes ; le script de
    retrait demande lui-même la confirmation, et ce qu'il retire ne revient
    pas."""

    MENU = "prompt_execute_uninstall"
    EXPECTED = {
        "Remove an Odoo version": "uninstall_odoo_version",
        "Remove every Odoo version": "uninstall_odoo_version",
    }

    def test_every_removal_is_dangerous_and_names_its_scope(self):
        self.assertEqual(
            [(e.kwargs, e.danger) for e in self.entries],
            [(None, True), ({"tout": True}, True)],
        )


class TestImageDbMenuNumbering(RegistryCoherence, unittest.TestCase):
    """Image Odoo : lister les images d'une version, les regénérer toutes,
    ou une seule."""

    MENU = "prompt_execute_image_db"
    EXPECTED = {
        "List the images": "image_db_list",
        "Regenerate every image": "image_db_regenerate",
        "Regenerate one image": "image_db_regenerate",
    }

    def test_each_regeneration_names_its_scope(self):
        self.assertEqual(
            [e.kwargs for e in self.entries],
            [None, {"tout": True}, {"tout": False}],
        )


class TestTestMenuNumbering(RegistryCoherence, unittest.TestCase):
    """Test : un module, avec ou sans couverture, la suite unitaire
    entière, et les tests longs, qui créent de vraies machines."""

    MENU = "prompt_execute_test"
    EXPECTED = {
        "Test a module": "execute_test_module",
        "ERPLibre unit tests": "execute_unit_tests",
        "Long tests": "prompt_execute_longtest",
    }

    def test_each_entry_passes_the_arguments_its_label_names(self):
        self.assertEqual(
            [(e.key, e.kwargs) for e in self.entries if e.kwargs],
            [
                ("Test a module", {"coverage": False}),
                ("Test a module with code coverage", {"coverage": True}),
            ],
        )


class TestRunMenuNumbering(RegistryCoherence, unittest.TestCase):
    """Run : « Choose your database », les instances de todo.json, puis
    Mobile, montré seulement quand son répertoire existe."""

    MENU = "prompt_execute_instance"
    EXPECTED = {
        "Choose your database": "callback_execute_custom_database",
        "Mobile": "callback_make_mobile_home",
    }

    def test_each_instance_asks_before_it_runs_and_mobile_is_guarded(self):
        [database, instances, mobile] = self.menu.entries
        self.assertEqual(
            (instances.config_key, instances.action, instances.kwarg),
            ("instance", "_run_instance", "instance"),
        )
        self.assertEqual(
            (database.when, mobile.when), (None, "_mobile_exists")
        )

    def test_the_tui_runs_each_instance_through_its_question(self):
        # La TUI de télémétrie lance une feuille par sa méthode : chaque
        # instance de todo.json passe par _run_instance, qui pose la
        # question et ouvre sa base, comme depuis le menu.
        from script.todo.todo_telemetry import _config_list, build_code_tree

        [execute] = [
            n for n in build_code_tree()["children"] if n["label"] == "Execute"
        ]
        [run] = [n for n in execute["children"] if n["label"] == "Run"]
        instances = _config_list("instance", TODO_DIR)
        self.assertTrue(instances)
        self.assertEqual(
            [
                (n["method"], n["kwargs"]["instance"])
                for n in run["children"]
                if "instance" in n["kwargs"]
            ],
            [("_run_instance", instance) for instance in instances],
        )


class TestModuleAnalysisMenuNumbering(RegistryCoherence, unittest.TestCase):
    """Execute › Analyse module : les modules qui diffèrent de la branche
    de la version, puis ceux qu'une comparaison de gels a changés ; la
    statistique de leur évolution, son graphique et son export ; enfin
    l'auto_install des dépôts du manifeste."""

    MENU = "prompt_execute_module_analysis"
    EXPECTED = {
        "🔀 Modules that differ from the version branch": (
            "_module_analysis_diff"
        ),
        "🔁 Modules a freeze comparison changed": "_module_analysis_diff",
        "📈 Module evolution per year, every repository": (
            "_module_statistique"
        ),
        "📈 Module evolution per year, OCA repositories": (
            "_module_statistique"
        ),
        "📊 Chart of the module evolution": "_module_graphique",
        "📄 Export the module statistics to CSV": "_module_export_csv",
        "🚫 Disable auto_install": "_module_auto_install",
    }

    def test_each_entry_compares_by_its_mode(self):
        from script.git import git_module_diff as gmd

        self.assertEqual(
            [e.kwargs for e in self.entries[:2]],
            [{"mode": gmd.MODE_BRANCHE}, {"mode": gmd.MODE_GEL}],
        )

    def test_the_statistic_filters_oca_on_entry_4_only(self):
        """3 compte tous les dépôts, 4 ceux de l'OCA : 5 et 6, qui lisent
        leurs données, les nomment par ces numéros."""
        self.assertEqual(
            [e.kwargs for e in self.entries[2:4]],
            [None, {"filtre": "/OCA/"}],
        )

    def test_only_disable_auto_install_is_dangerous(self):
        # Il réécrit les __manifest__.py des dépôts cochés sans les
        # confirmer ; les comparaisons et les statistiques lisent, ou
        # demandent avant de cloner.
        self.assertEqual(
            [e.action for e in self.entries if e.danger],
            ["_module_auto_install"],
        )


class TestDatabaseMenuNumbering(RegistryCoherence, unittest.TestCase):
    """Le menu Database, qui manie des bases entières.

    C'est celui où une renumérotation coûte le plus cher : sa dernière
    entrée EFFACE une base. Chaque entrée nomme la méthode de TODO qui
    passe la main à celle de même nom de `db_manager`.
    """

    MENU = "prompt_execute_database"
    EXPECTED = {
        "Create backup": "create_backup_from_database",
        "Download database": "download_database_backup_cli",
        "Restore from backup": "restore_from_database",
        "Duplicate a database": "duplicate_database",
        "Erase databases": "drop_database",
    }

    def test_each_entry_hands_over_to_the_database_manager(self):
        from script.todo.todo import TODO

        for entry in self.entries:
            todo = Mock()
            getattr(TODO, entry.action)(todo)
            called = getattr(todo.db_manager, entry.action)
            self.assertEqual(called.call_args_list, [call()], entry.action)


class TestEraseMenuNumbering(RegistryCoherence, unittest.TestCase):
    """Database › Erase databases, que DatabaseManager ouvre : toutes les
    bases, ou celles qu'on choisit, puis le menu se referme."""

    MENU = "drop_database"
    BACK = None
    EXPECTED = {
        "Erase ALL databases": "_drop_all_databases",
        "Erase one or more databases": "_drop_selected_databases",
    }

    def _owner(self):
        from script.todo.database_manager import DatabaseManager

        return DatabaseManager

    def test_it_closes_once_an_entry_has_run(self):
        self.assertIs(self.menu.closes, True)

    def test_each_entry_is_dangerous(self):
        # Sans segment, ce menu n'a pas de nœud dans l'arbre, où Database
        # le montre comme une feuille. Qu'il en gagne un, et ni la TUI ni
        # la page web ne lancent un effacement.
        self.assertEqual({e.danger for e in self.entries}, {True})


class TestAnalyseMenuNumbering(RegistryCoherence, unittest.TestCase):
    """Le menu Analyse : huit analyses en six sections, qui ne prennent
    pas de numéro."""

    MENU = "prompt_execute_analyse"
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


class TestTransformMenuNumbering(RegistryCoherence, unittest.TestCase):
    """Transform data : lire un fichier ou anonymiser une base, puis
    l'environnement de lecture et ce qu'il a produit."""

    MENU = "prompt_execute_transform"
    EXPECTED = {
        "Open a file and read its report": "_transform_open_and_report",
        "Anonymise an Odoo database": "_transform_anonymise_base",
        "Install the reading environment": "_transform_install_env",
        "What can this machine read?": "_transform_capabilities",
        "Copies produced": "_transform_copies",
        "Databases produced": "_transform_bases_produites",
    }

    def test_anonymise_and_install_are_dangerous(self):
        # L'anonymisation réécrit une base locale en place, sans copie ;
        # l'environnement de lecture pose un venv et des paquets système
        # par sudo. Lire un fichier ou lister ce qui a été produit, non.
        self.assertEqual(
            [e.action for e in self.entries if e.danger],
            ["_transform_anonymise_base", "_transform_install_env"],
        )


class TestDocMenuNumbering(RegistryCoherence, unittest.TestCase):
    """Doc : deux adresses qui dépendent d'une version tapée, puis deux
    pages de l'OCA."""

    MENU = "prompt_execute_doc"
    EXPECTED = {
        "Migration module coverage": "_doc_migration_coverage",
        "What change between version": "_doc_version_changes",
        "OCA guidelines": "_doc_link",
        "OCA migration Odoo 19 milestone": "_doc_link",
    }

    def test_each_link_is_the_page_its_label_names(self):
        self.assertEqual(
            [(e.key, e.kwargs) for e in self.entries if e.kwargs],
            [
                (
                    "OCA guidelines",
                    {
                        "url": "https://github.com/OCA/odoo-community.org"
                        "/blob/master/website/Contribution/CONTRIBUTING.rst"
                    },
                ),
                (
                    "OCA migration Odoo 19 milestone",
                    {
                        "url": "https://github.com/OCA/maintainer-tools/issues/658"
                    },
                ),
            ],
        )


class TestGitMenuNumbering(RegistryCoherence, unittest.TestCase):
    """Le menu Git repository : huit sections, de Repositories à Server ;
    les éléments de `git_from_makefile` vont dans Repositories, Settings ou
    Tools selon leur « menu_group », et la déclaration numérote tout ce
    qui suit."""

    MENU = "prompt_execute_git"
    EXPECTED = {
        "🔃 Update git repo": "prompt_execute_git_repo",
        "🔄 Synchronise one repository": "_git_synchroniser_depot",
        "🧊 Freeze one repository on a commit": "_git_regeler_depot",
        "➕ Add a repository to a manifest": "_git_ajouter_depot",
        "📁 Add a repository from an existing directory": (
            "_git_ajouter_existant"
        ),
        "➖ Remove a repository from a manifest": "_git_retirer_depot",
        "🍴 Fork a repository for an organisation": "_git_fork_organisation",
        "🔭 Add the upstream remote of a repository": "_git_ajouter_amont",
        "⏩ Update forks from their upstream on GitHub": (
            "_git_mettre_forks_a_jour"
        ),
        "🪦 List the orphan forks of an organisation": "_git_forks_orphelins",
        "🔑 Check the GitHub token (scopes, organisation)": (
            "_git_verifier_jeton"
        ),
        "🌿 Create a branch in a repository": "_git_creer_branche",
        "🌳 Create the same branch in several repositories": (
            "_git_creer_branche_plusieurs"
        ),
        "🧹 Clean the merged branches of a repository": (
            "_git_nettoyer_branches"
        ),
        "📋 List the pull requests of an organisation": (
            "_git_lister_pull_requests"
        ),
        "📬 Open a pull request from the current branch": (
            "_git_creer_pull_request"
        ),
        "🚦 Status of my pull requests (review, CI, merged)": (
            "_git_statut_mes_pull_requests"
        ),
        "Install git hooks": "_git_install_hooks",
        "Set merge.conflictStyle": "_git_set_conflict_style",
        "Add a remote to a local repository": "_git_add_remote",
        "Local git server": "prompt_execute_git_local_server",
        "Kill git daemon server process": "process_kill_git_daemon",
    }

    def test_the_configured_entries_go_to_their_section(self):
        # Repositories prend le groupe « repositories », Settings le groupe
        # « configuration », Tools tout le reste : un élément sans groupe
        # ou au groupe inconnu ne se perd pas.
        from script.todo.ui.registry import Section

        sections, section = [], None
        for item in self.menu.entries:
            if isinstance(item, Section):
                section = item.key
            elif isinstance(item, FromConfig):
                sections.append(
                    (
                        section,
                        item.config_key,
                        item.action,
                        item.kwarg,
                        item.only,
                        item.without,
                    )
                )
        configured = ("git_from_makefile", "_git_from_configuration")
        self.assertEqual(
            sections,
            [
                (
                    "Repositories",
                    *configured,
                    "instance",
                    ["repositories"],
                    None,
                ),
                ("Settings", *configured, "instance", ["configuration"], None),
                (
                    "Tools",
                    *configured,
                    "instance",
                    None,
                    ["repositories", "configuration"],
                ),
            ],
        )

    def test_the_destructive_entries_are_dangerous(self):
        # Retirer un dépôt d'un manifeste, supprimer des branches ou
        # archiver des forks, et ce qui agit sans rien demander après le
        # choix : synchroniser un clone par `repo sync`, geler un dépôt
        # dans un manifeste suivi, avancer des forks sur GitHub. Ni la TUI
        # ni la page web ne les lancent.
        self.assertEqual(
            [entry.action for entry in self.entries if entry.danger],
            [
                "_git_synchroniser_depot",
                "_git_regeler_depot",
                "_git_retirer_depot",
                "_git_mettre_forks_a_jour",
                "_git_forks_orphelins",
                "_git_nettoyer_branches",
            ],
        )


class TestShellMenuNumbering(RegistryCoherence, unittest.TestCase):
    """Le menu Shell : les trois installateurs, que le menu Git portait."""

    MENU = "prompt_execute_shell"
    EXPECTED = {
        "Install Starship on Shell": "_shell_install_starship",
        "Install Claude Code": "_shell_install_claude_code",
        "Install opencode": "_shell_install_opencode",
    }

    def test_only_the_shell_installers_are_dangerous(self):
        # Ils lancent un installateur, du paquet ou de l'amont, et
        # écrivent dans le fichier du shell : ni la TUI ni la page web ne
        # les lancent.
        self.assertEqual({entry.danger for entry in self.entries}, {True})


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
            mock.patch(
                "script.todo.todo.click.prompt", side_effect=["2", "0"]
            ),
            mock.patch.object(
                TODO,
                "_shell_install_claude_code",
                lambda _self: appels.append("claude"),
            ),
            mock.patch("builtins.print"),
        ):
            self.assertIs(obj.prompt_execute_shell(), False)
        self.assertEqual(appels, ["claude"])
        libelles = [
            c.get("prompt_description") for c in aide.call_args.args[0]
        ]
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
        import sys

        sys.argv = ["todo.py"]
        from script.todo.todo import TODO

        cls.TODO = TODO
        with open(TODO_DIR / "todo.json", encoding="utf-8") as fh:
            cls.config = json.load(fh)["git_from_makefile"]

    def dessin(self, config):
        """((section, libellé) dans l'ordre affiché, {numéro: action})."""
        from script.todo.menus import git as menus_git
        from script.todo.ui import navigator

        obj = self.TODO.__new__(self.TODO)
        obj.config_file = Mock()
        obj.config_file.get_config.return_value = config
        vus = []
        with patch.object(
            self.TODO,
            "fill_help_info",
            lambda _self, choices, state=None: vus.extend(choices) or "",
        ):
            _drawn, actions = navigator._draw(obj, menus_git.GIT)
        rangs, section = [], None
        for c in vus:
            if c.get("section"):
                section = c["section"]
                continue
            libelle = c.get("prompt_description_key") or c.get(
                "prompt_description"
            )
            rangs.append((section, libelle))
        return rangs, actions

    def test_sections_and_order(self):
        from script.todo.todo_i18n import t

        rangs, _actions = self.dessin(self.config)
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
                (t("Server"), t("Local git server")),
                (t("Server"), t("Kill git daemon server process")),
            ],
        )

    def test_no_section_holds_more_than_five_entries(self):
        """Au-delà de cinq entrées, une section se lit mal : on la coupe."""
        from collections import Counter

        rangs, _actions = self.dessin(self.config)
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
        rangs, _actions = self.dessin([ajout, inconnu])
        self.assertIn((t("Tools"), "X"), rangs)
        self.assertIn((t("Tools"), "Y"), rangs)

    def test_the_typed_number_skips_the_sections(self):
        """[22] est l'éditeur vim, après vingt et une entrées et six sections."""
        _rangs, actions = self.dessin(self.config)
        action, kwargs, _crumb = actions["22"]
        self.assertEqual(action, "_git_from_configuration")
        self.assertEqual(
            kwargs["instance"]["bash_command"],
            'git config --global core.editor "vim"',
        )
        self.assertEqual(actions["1"][0], "prompt_execute_git_repo")


class TestGitLocalServerMenuNumbering(RegistryCoherence, unittest.TestCase):
    """Git local server : les actions du serveur local, puis celles du
    serveur de production, chacune son menu."""

    MENU = "prompt_execute_git_local_server"
    EXPECTED = {
        "Deploy a local git server": "_prompt_git_server_local",
        "Deploy a production git server": "_prompt_git_server_production",
    }


class TestGitServerLocalMenuNumbering(RegistryCoherence, unittest.TestCase):
    """Actions du serveur git local : les cinq étapes du déploiement, en
    mode local ; toutes sont dangereuses sauf Init, qui n'écrit que sous
    ~/.git-server."""

    MENU = "_prompt_git_server_local"
    PRODUCTION = False
    DANGEROUS = ["all", "remote", "push", "serve"]
    EXPECTED = {
        "Run all": "_deploy_git_server",
        "Init": "_deploy_git_server",
        "Remote": "_deploy_git_server",
        "Push": "_deploy_git_server",
        "Serve": "_deploy_git_server",
    }

    def test_each_entry_passes_its_step_and_mode(self):
        self.assertEqual(
            [entry.kwargs for entry in self.entries],
            [
                {"production_ready": self.PRODUCTION, "action": action}
                for action in ("all", "init", "remote", "push", "serve")
            ],
        )

    def test_the_dangerous_steps_are_the_declared_ones(self):
        # En local, Remote et Push ajoutent un remote à chaque dépôt ou y
        # poussent, Serve ouvre les dépôts nus au push anonyme sur le
        # réseau, chacun sans rien demander ; Init n'écrit que sous
        # ~/.git-server. En production, chaque action tourne en root, sous
        # /srv/git. Ni la TUI ni la page web ne lancent une action
        # dangereuse.
        self.assertEqual(
            [e.kwargs["action"] for e in self.entries if e.danger],
            self.DANGEROUS,
        )


class TestGitServerProductionMenuNumbering(TestGitServerLocalMenuNumbering):
    """Actions du serveur git de production : les mêmes cinq étapes, en
    mode production, chacune dangereuse."""

    MENU = "_prompt_git_server_production"
    PRODUCTION = True
    DANGEROUS = ["all", "init", "remote", "push", "serve"]


class TestGptCodeMenuNumbering(RegistryCoherence, unittest.TestCase):
    """GPT code : Claude configs, l'ajout d'une automatisation, RTK, le
    contexte donné à Claude, Plugins et les sessions de Claude Code."""

    MENU = "prompt_execute_gpt_code"
    EXPECTED = {
        "Configure Claude Code configurations": "_prompt_claude_configs",
        "Add an automation with Claude": "_claude_add_automation",
        "RTK": "prompt_execute_rtk",
        "Show the context given to Claude": "_show_claude_context",
        "Claude Code plugins": "prompt_execute_claude_plugins",
        "Claude Code - local sessions": "prompt_claude_sessions",
    }


class TestClaudeConfigsMenuNumbering(RegistryCoherence, unittest.TestCase):
    """Claude configs : quatre déploiements de commandes `/…`, dont un de
    deux commandes, la liste de celles qui sont installées, puis les
    réglages du dépôt."""

    MENU = "_prompt_claude_configs"
    EXPECTED = {
        "Commit": "_setup_claude_command",
        "Git prepare merge": "_setup_claude_command",
        "Todo Add Command + Plan Max": "_setup_claude_todo_commands",
        "Todo Generate Code": "_setup_claude_command",
        "Show installed custom commands": "_list_claude_commands",
        "⚙️ Repository settings": "_claude_reglages_depot",
    }

    def test_each_deployment_names_its_command_and_template(self):
        # Le gabarit que nomme une entrée est celui de sa commande dans la
        # table que lisent la liste et l'écran de contexte.
        from script.todo.todo import TODO

        deployed = [
            entry.kwargs
            for entry in self.entries
            if entry.action == "_setup_claude_command"
        ]
        self.assertEqual(len(deployed), 3)
        for kwargs in deployed:
            with self.subTest(command=kwargs["command_name"]):
                self.assertEqual(
                    TODO._CLAUDE_COMMAND_TEMPLATES[kwargs["command_name"]],
                    kwargs["template_filename"],
                )
        self.assertEqual(
            [k.get("personalize", False) for k in deployed],
            [True, False, False],
        )


class TestRepositorySettingsMenuNumbering(
    RegistryCoherence, unittest.TestCase
):
    """Claude configs › Repository settings (REPOSITORY_SETTINGS,
    `menus/git.py`) : les deux bascules de .claude/settings.json, chacune
    sous un libellé fixe suivi de son état, puis l'aperçu du message de
    session."""

    MENU = "_claude_reglages_depot"
    EXPECTED = {
        "Ultracode by default": "_claude_basculer_ultracode",
        "Session message": "_claude_basculer_hook",
        "Preview the session message": "_claude_apercu_hook",
    }

    def test_each_number_reaches_its_setting(self):
        self.assertEqual(
            [(e.action, e.suffix) for e in self.entries],
            [
                ("_claude_basculer_ultracode", "_claude_ultracode_etat"),
                ("_claude_basculer_hook", "_claude_hook_etat"),
                ("_claude_apercu_hook", None),
            ],
        )
        self.assertEqual(
            (
                self.menu.crumb,
                self.menu.state,
                self.menu.opens,
                self.menu.render,
            ),
            (
                "Repository settings",
                "_claude_reglages_etat",
                "_claude_reglages_ouvre",
                "each",
            ),
        )

    def test_no_entry_is_dangerous(self):
        # Chaque bascule montre le fichier qu'elle écrirait et demande un
        # oui avant de l'écrire, et l'aperçu n'écrit rien : la TUI et la
        # page web lancent les trois.
        self.assertEqual([e.action for e in self.entries if e.danger], [])


class TestPluginsMenuNumbering(RegistryCoherence, unittest.TestCase):
    """Plugins : l'inventaire, l'installation, puis la maintenance des
    plugins et des marketplaces de Claude Code."""

    MENU = "prompt_execute_claude_plugins"
    EXPECTED = {
        "List installed plugins": "_claude_plugin_exec",
        "List configured marketplaces": "_claude_plugin_exec",
        "Search a plugin": "_claude_plugin_search",
        "Show a plugin detail": "_claude_plugin_details",
        "Install the ERPLibre preferred list": (
            "_claude_install_preferred_plugins"
        ),
        "Install a plugin by name": "_claude_plugin_install_by_name",
        "Add a marketplace": "_claude_marketplace_add",
        "Update the marketplaces": "_claude_plugin_update",
        "Uninstall a plugin": "_claude_plugin_uninstall",
    }

    def test_each_listing_passes_its_subcommand(self):
        self.assertEqual(
            [e.kwargs for e in self.entries if e.kwargs],
            [{"args": "list"}, {"args": "marketplace list"}],
        )

    def test_what_installs_or_removes_is_dangerous(self):
        # Poser, mettre à jour ou retirer un plugin, ajouter un
        # marketplace : la CLI de Claude Code change ce que chaque session
        # charge. L'inventaire, la recherche et le détail lisent.
        self.assertEqual(
            [e.action for e in self.entries if e.danger],
            [
                "_claude_install_preferred_plugins",
                "_claude_plugin_install_by_name",
                "_claude_marketplace_add",
                "_claude_plugin_update",
                "_claude_plugin_uninstall",
            ],
        )


class TestRtkMenuNumbering(RegistryCoherence, unittest.TestCase):
    """RTK : l'installation et le crochet global, l'état, puis les
    occasions d'économiser des jetons."""

    MENU = "prompt_execute_rtk"
    EXPECTED = {
        "Install RTK": "rtk_install",
        "Initialize global auto-rewrite hook": "rtk_init_global",
        "Check RTK version": "rtk_check_version",
        "Check RTK status": "rtk_check_status",
        "Show cumulative token savings": "rtk_show_gain",
        "Discover optimization opportunities": "rtk_discover",
    }

    def test_only_the_setup_is_dangerous(self):
        # Installer RTK lance un installateur ; le crochet global réécrit
        # la configuration de Claude Code du compte. L'état et les
        # économies se lisent.
        self.assertEqual(
            [e.action for e in self.entries if e.danger],
            ["rtk_install", "rtk_init_global"],
        )


class TestClaudeCodeMenuNumbering(RegistryCoherence, unittest.TestCase):
    """Claude Code, dans `assistant_menu.py` : lister les sessions de la
    machine, en interroger une, ou la reprendre. Ctrl+C à sa question
    ramène à GPT code."""

    MENU = "prompt_claude_sessions"
    BACK = None
    EXPECTED = {
        "List local sessions": "_claude_lister",
        "Ask a question to a session": "_claude_questionner",
        "Resume a session": "_claude_reprendre",
    }

    def test_the_listing_counts_and_ctrl_c_goes_back(self):
        self.assertEqual(
            [entry.suffix for entry in self.entries],
            ["_claude_sessions_count", None, None],
        )
        self.assertEqual(
            (self.menu.render, self.menu.abort_closes), ("each", True)
        )


class TestAutomationMenuNumbering(RegistryCoherence, unittest.TestCase):
    """Automation : une entrée par élément de `function`, et aucune
    autre."""

    MENU = "prompt_execute_function"
    EXPECTED = {}

    def test_each_element_of_function_is_an_entry(self):
        [configured] = self.menu.entries
        self.assertEqual(
            (configured.config_key, configured.action, configured.kwarg),
            ("function", "execute_from_configuration", "instance"),
        )
        self.assertEqual(self.menu.render, "once")


class TestMainMenuNumbering(RegistryCoherence, unittest.TestCase):
    """Le menu principal : ses six entrées, dessinées une fois après le
    logo, la langue et le rapport d'ouverture ; [0] quitte TODO."""

    MENU = "run"
    BACK = None
    EXPECTED = {
        "Execute": "prompt_execute",
        "Install": "prompt_install",
        "Assistant": "prompt_assistant",
        "Navigation telemetry": "prompt_telemetry",
        "Configuration": "prompt_configuration",
        "Healthcheck": "prompt_healthcheck",
    }

    def setUp(self):
        # `run` écrit le logo et demande la langue avant d'ouvrir le menu :
        # le logo est un fichier vide, la langue ne se demande pas.
        from script.todo.todo import TODO

        todo = TODO.__new__(TODO)
        todo.config_file = Mock()
        todo.config_file.get_logo_ascii_file_path.return_value = os.devnull
        opened = []
        with (
            patch(
                "script.todo.todo.navigate",
                lambda todo, menu: opened.append(menu),
            ),
            patch.object(TODO, "_ask_language"),
            patch.object(TODO, "_claude_context_root", return_value="."),
            patch("script.todo.todo.todo_etat.afficher"),
            redirect_stdout(io.StringIO()),
        ):
            todo.run()
        [self.menu] = opened
        self.entries = [e for e in self.menu.entries if isinstance(e, Entry)]

    def test_it_quits_todo_and_is_drawn_once(self):
        self.assertIs(self.menu.quits, True)
        self.assertEqual(self.menu.render, "once")
        self.assertEqual(
            self.menu.intro, "=> Enter your choice by number and press Enter!"
        )


class TestAssistantMenuNumbering(RegistryCoherence, unittest.TestCase):
    """L'entrée [3] du menu principal : une question à un modèle, le
    courriel, que TODO ouvre par une méthode qui passe la main à son
    paquet, la démonstration de la passerelle et le modem."""

    MENU = "prompt_assistant"
    BACK = None
    EXPECTED = {
        "AI question - Ask a model, local or remote": "prompt_assistant_llm",
        "mail_menu": "_assistant_mail",
        "sms_menu": "prompt_execute_sms",
        "modem_menu": "prompt_execute_modem",
    }


class TestModemMenuNumbering(RegistryCoherence, unittest.TestCase):
    """Assistant › Modem : le clavier, les sept sous-menus, puis la
    démonstration de la passerelle du modem, sous la ligne d'état du
    modem et des services VoIP."""

    MENU = "prompt_execute_modem"
    BACK = None
    EXPECTED = {
        "modem_dialer": "_modem_dialer",
        "modem_menu_state": "_modem_state_menu",
        "modem_menu_calls": "_modem_calls_menu",
        "modem_menu_sms": "_modem_sms_menu",
        "modem_answering": "_modem_answering_menu",
        "modem_menu_audio": "_modem_audio_menu",
        "modem_menu_voip": "_modem_voip_menu",
        "modem_menu_service": "_modem_service_menu",
        "modem_gateway_agent": "_modem_gateway",
    }

    def test_its_state_is_the_banner(self):
        self.assertEqual(self.menu.state, "_modem_banner")


class TestModemAnsweringMenuNumbering(RegistryCoherence, unittest.TestCase):
    """Assistant › Modem › Answering machine : écouter, l'annonce, les
    sonneries, l'interrupteur, le code de la messagerie et sa remise au
    service, chacun avec son état entre parenthèses, puis la récupération
    chez l'opérateur, qui appelle et peut effacer."""

    MENU = "_modem_answering_menu"
    BACK = None
    EXPECTED = {
        "modem_ans_list": "_modem_answering_messages",
        "modem_ans_greeting_play": "_modem_greeting_play",
        "modem_ans_greeting": "_modem_greeting_record",
        "modem_ans_rings": "_modem_rings",
        "modem_ans_toggle": "_modem_answering_toggle",
        "modem_ans_pin_hand": "_modem_pin_hand",
        "modem_ans_pin": "_modem_pin",
        "modem_ans_fetch": "_modem_fetch",
    }

    def test_its_state_and_suffixes(self):
        self.assertEqual(self.menu.state, "_modem_answering_state")
        self.assertEqual(
            [(e.key, e.suffix) for e in self.entries if e.suffix],
            [
                ("modem_ans_pin", "_modem_pin_state"),
                ("modem_ans_pin_hand", "_modem_pin_service_state"),
            ],
        )
        self.assertEqual(
            [e.key for e in self.entries if e.danger], ["modem_ans_fetch"]
        )


class TestGatewayMenuNumbering(RegistryCoherence, unittest.TestCase):
    """Assistant › Gateway : enchaîner, une entrée par étape (FromMethod),
    puis ce qui suit les étapes ; une entrée propre à un matériel ou à un
    mode est gardée (`when`), et passer à l'autre matériel referme le menu
    sur son nom (`closes_on_result`)."""

    MENU = "prompt_execute_sms"
    BACK = None
    EXPECTED = {
        "sms_run_all": "_sms_run_all",
        "sms_phone_menu": "_sms_read_phone",
        "modem_sms_list": "_sms_list_modem",
        "sms_call_menu": "_sms_test_call",
        "sms_open_tui": "_sms_open_tui",
        "sms_test_number_menu": "_sms_test_number",
        "sms_mode_menu": "_sms_mode",
        "sms_pair_menu": "_sms_pair",
        "sms_switch_materiel": "_sms_switch",
        "sms_reset_local": "_sms_reset",
        "sms_reset": "_sms_reset",
    }

    def test_the_guards_and_the_switch(self):
        self.assertTrue(self.menu.closes_on_result)
        self.assertEqual(
            [(e.key, e.when) for e in self.entries if e.when],
            [
                ("sms_phone_menu", "_sms_on_mobile"),
                ("modem_sms_list", "_sms_on_modem"),
                ("sms_pair_menu", "_sms_on_mobile"),
                ("sms_reset_local", "_sms_local"),
                ("sms_reset", "_sms_in_vm"),
            ],
        )


class TestLlmMenuNumbering(RegistryCoherence, unittest.TestCase):
    """Assistant › LLM : parler, un outil gpt, les serveurs connus, la
    recherche, la fiche du serveur, chacun avec ce que son libellé dit
    entre parenthèses ; Ctrl+C ou Ctrl+D ramènent à Assistant."""

    MENU = "prompt_assistant_llm"
    BACK = None
    EXPECTED = {
        "Free question": "_llm_conversation",
        "gpt tools": "_llm_gpt_catalogue",
        "Known servers": "_llm_servers",
        "Search for a server…": "_llm_search",
        "Server card": "_llm_server_card",
    }

    def test_each_computed_label_names_its_method(self):
        self.assertEqual(
            [entry.suffix for entry in self.entries],
            [
                "_llm_talks_to",
                "_llm_gpt_count",
                "_llm_servers_count",
                None,
                "_llm_card_hint",
            ],
        )
        self.assertIs(self.menu.abort_closes, True)


class TestServersMenuNumbering(RegistryCoherence, unittest.TestCase):
    """Assistant › LLM › Servers : les serveurs connus, puis l'ajout à la
    main et la suppression, qui efface un serveur."""

    MENU = "_llm_servers"
    BACK = None
    EXPECTED = {
        "Add a server by hand": "_llm_add_server",
        "Delete a server": "_llm_delete_server",
    }

    def test_the_known_servers_come_first_and_delete_is_dangerous(self):
        from script.todo.ui.registry import FromMethod

        known = self.menu.entries[0]
        self.assertIsInstance(known, FromMethod)
        self.assertEqual(
            (known.method, known.action, known.kwarg),
            ("_llm_known_servers", "_llm_use_server", "server"),
        )
        self.assertEqual(
            [entry.danger for entry in self.entries], [None, True]
        )
        self.assertEqual(self.menu.opens, "_llm_servers_open")


class TestSearchMenuNumbering(RegistryCoherence, unittest.TestCase):
    """Assistant › LLM › Search : cette machine, ses VM, ses hôtes SSH, les
    réseaux qu'elle porte, puis ce qu'on tape ; la question est redite
    avant chaque réponse."""

    MENU = "_llm_search"
    BACK = None
    EXPECTED = {
        "Here (127.0.0.1)": "_llm_search_here",
        "The QEMU VMs of this machine (virsh)": "_llm_search_qemu",
        "The hosts of ~/.ssh/config": "_llm_search_ssh",
        "An address I type": "_llm_add_server",
        "A network I type (CIDR)": "_llm_search_cidr",
        "The networks of a machine over SSH": "_llm_search_remote",
    }

    def test_the_probes_that_do_not_confirm_are_dangerous(self):
        # Les VM de la machine et les hôtes de ~/.ssh/config se sondent dès
        # l'entrée choisie ; le reste de Search confirme, demande l'hôte ou
        # ne joint que cette machine.
        self.assertEqual(
            [entry.danger for entry in self.entries],
            [None, True, True, None, None, None],
        )

    def test_the_networks_come_after_the_hosts_of_the_machine(self):
        from script.todo.ui.registry import FromMethod

        networks = self.menu.entries[3]
        self.assertIsInstance(networks, FromMethod)
        self.assertEqual(
            (networks.method, networks.action, networks.kwarg),
            ("_llm_networks", "_llm_search_network", "network"),
        )
        self.assertEqual(self.menu.before, "_llm_search_where")


class MailCoherence(RegistryCoherence):
    """Socle des menus du courriel : ils s'ouvrent par une fonction de
    mail/menu.py, sur MailMenus, sans segment de fil d'Ariane, et rendent
    None sur [0]. Le journal du paquet n'est pas branché."""

    BACK = None

    def _owner(self):
        from script.todo.mail import menu

        return menu

    def setUp(self):
        with patch("script.todo.mail.menu._configure_mail_logging"):
            super().setUp()

    def test_it_has_no_crumb(self):
        self.assertIsNone(self.menu.crumb)


class TestMailMenuNumbering(MailCoherence, unittest.TestCase):
    """Assistant › Mail : le client, les comptes, une synchronisation, le
    cache, les statistiques."""

    MENU = "prompt_execute_mail"
    EXPECTED = {
        "mail_open_tui": "_open_tui",
        "mail_accounts_menu": "prompt_mail_accounts",
        "mail_sync_now": "_sync_now",
        "mail_cache_menu": "prompt_mail_cache",
        "mail_stats_menu": "_show_stats",
    }


class TestMailAccountsMenuNumbering(MailCoherence, unittest.TestCase):
    """Assistant › Mail › Accounts : la suppression d'un compte efface le
    compte et son secret."""

    MENU = "prompt_mail_accounts"
    EXPECTED = {
        "mail_account_list": "_list_accounts",
        "mail_account_add": "_add_account",
        "mail_account_delete": "_delete_account",
        "mail_account_template": "_write_template",
        "mail_account_test": "_test_account",
        "mail_account_token": "_set_oauth_token",
        "mail_account_signature": "_set_signature",
    }

    def test_only_delete_is_dangerous(self):
        dangerous = [entry.key for entry in self.entries if entry.danger]
        self.assertEqual(dangerous, ["mail_account_delete"])


class TestMailCacheMenuNumbering(MailCoherence, unittest.TestCase):
    """Assistant › Mail › Cache : le mode par défaut, montré entre
    parenthèses, celui d'un compte, et la purge, qui efface un cache."""

    MENU = "prompt_mail_cache"
    EXPECTED = {
        "mail_cache_default_mode": "_set_cache_mode",
        "mail_cache_account_mode": "_set_account_cache_mode",
        "mail_cache_size_purge": "_cache_size_and_purge",
    }

    def test_the_default_mode_shows_and_purge_is_dangerous(self):
        self.assertEqual(
            [(entry.suffix, entry.danger) for entry in self.entries],
            [("_cache_mode", None), (None, None), (None, True)],
        )


class TestGitRepoMenuNumbering(RegistryCoherence, unittest.TestCase):
    """Repo : la mise à jour et la mise à niveau des dépôts git, en
    quatre sections, qui ne prennent aucun numéro."""

    MENU = "prompt_execute_git_repo"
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
        rangs = {e.key: n for n, e in enumerate(self.entries, 1)}
        self.assertEqual(rangs["⬇️ Pull the repositories"], 3)
        self.assertEqual(rangs["🌐 Add the upstream remotes"], 4)
        self.assertEqual(rangs["🔍 Upgrade — dry run"], 5)
        self.assertEqual(rangs["🔀 Compare two freezes"], 15)

    def test_the_freeze_entries_pass_their_flag(self):
        """Les commits gelés et le dégel passent leur drapeau à la même
        action que la reconfiguration et le gel ; le menu dit son état sous
        le fil d'Ariane."""
        drapeaux = {e.key: e.kwargs for e in self.entries if e.kwargs}
        self.assertEqual(
            drapeaux,
            {
                "📌 Switch to production: each repository on its frozen commit": {
                    "freeze": True
                },
                "🫗 Unfreeze the versions": {"unfreeze": True},
            },
        )
        self.assertEqual(self.menu.state, "_git_repo_etat")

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
            mock.patch.object(
                ru, "versions_installees", return_value=["18.0"]
            ),
            mock.patch.object(
                ru, "ajouter_remotes", return_value=lst
            ) as ajouter,
            mock.patch.object(ru, "render_remotes", return_value="") as rendu,
            mock.patch.object(ru, "passe_diagnostic") as diagnostic,
            mock.patch("builtins.print"),
        ):
            self.assertEqual(Menu()._git_repo_ajouter_remotes(), 1)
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
                ru,
                "versions_installees",
                return_value=["16.0", "17.0", "18.0"],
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


# Les refus d'une question oui/non du menu Repo qui écrit, pousse ou
# télécharge : Entrée (défaut non), une faute puis Ctrl+D, Ctrl+D seul.
REFUS_REPO = ([""], ["peut-être", EOFError()], [EOFError()])


def confirmations_repo(port):
    """(texte sans indice, défaut, `back`) de chaque question oui/non
    posée à `port`, un `ScriptedPort`, dans l'ordre."""
    return [
        (e["prompt"], e["default"], e.get("back", False))
        for e in port.events
        if e.get("kind") == "confirm"
    ]


def fautes_repo(port):
    """Les avis de `port` : une faute à une question y est dite."""
    return [e["text"] for e in port.events if e.get("t") == "notice"]


class TestGitRepoApprofondir(unittest.TestCase):
    """Les clones superficiels du diagnostic : une question, non par défaut,
    puis le diagnostic refait sur les clones complétés. `repo_upgrade` est
    simulé ; `self.port` répond aux questions."""

    CANDIDAT = {
        "chemin": "odooX.0/odoo",
        "revision": "ERPLibre/X.0",
        "amont": {"remote": "OCA", "branche": "X.0"},
        "verdict": "non_comparable",
    }

    def _lancer(self, reponses, issue="complet"):
        from unittest import mock

        from script.todo import git_repo_menu, ui

        class Menu(git_repo_menu.GitRepoMenuMixin):
            pass

        ru = git_repo_menu.repo_upgrade
        refait = [dict(self.CANDIDAT, verdict="a_rebaser")]
        res = {"issue": issue, "erreur": None, "commandes": ["git fetch"]}
        with (
            mock.patch.object(
                ru, "a_approfondir", side_effect=lambda x, _r: "amont" in x
            ),
            mock.patch.object(
                ru, "approfondir", return_value=res
            ) as approfondir,
            mock.patch.object(
                ru, "passe_diagnostic", return_value=refait
            ) as diagnostic,
            mock.patch.object(ru, "render_diagnostic", return_value=""),
            mock.patch("builtins.input", side_effect=AssertionError),
            mock.patch("builtins.print"),
            ui.bind(ScriptedPort(reponses)) as self.port,
        ):
            lst = [self.CANDIDAT, {"chemin": "autre"}]
            rendu = Menu()._git_repo_approfondir(lst, "X.0")
        return lst, rendu, approfondir, diagnostic, refait

    def test_sans_oui_rien_n_est_lance(self):
        from script.todo.todo_i18n import t

        # Entrée, une faute puis Ctrl+D, Ctrl+D : rien ne se télécharge, et
        # le « o » qui suit n'est pas lu.
        for refus in REFUS_REPO:
            with self.subTest(refus=refus):
                lst, rendu, approfondir, diagnostic, _r = self._lancer(
                    [*refus, "o"]
                )
                self.assertIs(rendu, lst)
                approfondir.assert_not_called()
                diagnostic.assert_not_called()
                self.assertEqual(self.port.answers, ["o"])
        self.assertEqual(
            confirmations_repo(self.port),
            [(t("Deepen the shallow clones (network)?"), "n", False)],
        )

    def test_oui_complete_puis_refait_le_diagnostic(self):
        # Une faute est dite, puis la même question revient.
        _lst, rendu, approfondir, diagnostic, refait = self._lancer(
            ["peut-être", "oui"]
        )
        approfondir.assert_called_once()
        self.assertEqual(approfondir.call_args.args[0], self.CANDIDAT)
        diagnostic.assert_called_once()
        self.assertIs(rendu, refait)
        self.assertEqual(len(fautes_repo(self.port)), 1)

    def test_un_echec_ne_refait_pas_le_diagnostic(self):
        lst, rendu, approfondir, diagnostic, _r = self._lancer(
            ["y"], issue="fork_echoue"
        )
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
        choix=("manifeste", "rebase"),
        port=None,
    ):
        """Lance l'entrée, `repo_pull` simulé ; `verrou` remplace celui du
        checkout. `choix` répond aux choix du mode et de la stratégie, ou,
        None, les laisse à `ui.choose`, que lit alors `input` avant
        `reponses`. `port`, un `ScriptedPort`, répond à la place
        d'`input` aux questions du port. Rend (passe, installer, input) ;
        les lignes affichées sont dans `self.affiche`, les choix doublés
        dans `self.choose`."""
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
            m.patch.object(
                self.rp, "passe", return_value=(charge, code)
            ) as passe,
            m.patch.object(
                self.rp, "installer_dependances", return_value=installe
            ) as installer,
            m.patch.object(
                self.menu.ui,
                "choose",
                **(
                    {"side_effect": list(choix)}
                    if choix
                    else {"wraps": self.menu.ui.choose}
                ),
            ) as self.choose,
            m.patch.object(
                self.menu.repo_upgrade, "version_active", return_value="X.0"
            ),
            m.patch("builtins.input", side_effect=list(reponses)) as entree,
            m.patch("builtins.print") as affiche,
            self.menu.ui.bind(port) if port else contextlib.nullcontext(),
        ):
            self.code = self.obj._git_repo_tirer()
        self.affiche = "\n".join(
            " ".join(str(x) for x in c.args) for c in affiche.call_args_list
        )
        return passe, installer, entree

    def test_plan_vide_ne_demande_rien(self):
        passe, _i, entree = self.tirer(self.donnees(), [])
        passe.assert_not_called()
        entree.assert_not_called()

    def test_aucun_refus_ne_tire(self):
        # Le « o » qui suit chaque refus, s'il était lu, tirerait.
        for refus in REFUS_REPO:
            with self.subTest(refus=refus):
                port = ScriptedPort([*refus, "o"])
                passe, _i, _e = self.tirer(
                    self.donnees(["x/a"]), [], port=port
                )
                passe.assert_not_called()
                self.assertEqual(self.code, 0)
                self.assertEqual(port.answers, ["o"])
                self.assertIn(
                    self.menu.t("Cancelled: nothing was written."),
                    self.affiche,
                )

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
        _p, installer, entree = self.tirer(
            self.donnees(["x/a"]), ["y", "y"], charge
        )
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
        for refus in REFUS_REPO:
            with self.subTest(refus=refus):
                port = ScriptedPort(["o", *refus, "o"])
                _p, installer, _e = self.tirer(
                    self.donnees(["x/a"]),
                    [],
                    self.charge_a_installer(),
                    port=port,
                )
                installer.assert_not_called()
                self.assertEqual(port.answers, ["o"])
                self.assertIn(
                    "script/git/repo_pull.py --install-deps --confirm X.0"
                    " --pass 20990101T0800",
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

    def test_chaque_question_dit_son_defaut_et_redemande(self):
        t = self.menu.t
        port = ScriptedPort(["", "peut-être", "o", "oui"])
        passe, _i, entree = self.tirer(
            self.donnees(["x/a"], ["x/s"], ["x/n"]), [], port=port
        )
        entree.assert_not_called()
        self.assertFalse(passe.call_args.kwargs["approfondir"])
        self.assertTrue(passe.call_args.kwargs["cloner"])
        self.assertEqual(
            confirmations_repo(port),
            [
                (t("Deepen the shallow clones (network)?"), "n", False),
                (t("Clone the new repositories?"), "n", False),
                (t("Clone the new repositories?"), "n", False),
                (t("Pull the repositories?"), "n", False),
            ],
        )
        self.assertEqual(
            fautes_repo(port), [f"{t('Answer yes or no: ')}peut-être"]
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

        passe, _i, entree = self.tirer(
            self.donnees(["x/a"]), [], verrou=verrou
        )
        self.diagnostic.assert_not_called()
        passe.assert_not_called()
        self.assertIn(
            self.menu.t("Another pull is running on this checkout."),
            self.affiche,
        )

    def test_le_mode_et_la_strategie_sont_des_choix(self):
        self.tirer(self.donnees(), [])
        (mode, strategie) = self.choose.call_args_list
        self.assertEqual(mode.args[1], ["manifeste", "branche"])
        self.assertEqual(mode.kwargs["default"], "manifeste")
        self.assertEqual(strategie.args[1], list(self.rp.STRATEGIES))
        self.assertEqual(strategie.kwargs["default"], "rebase")

    def test_un_numero_puis_le_defaut(self):
        # « 2 » choisit les branches ; une réponse vide, « rebase », le
        # défaut marqué ; « 01 » n'est pas un numéro affiché.
        self.tirer(self.donnees(), ["01", "2", ""], choix=None)
        self.assertEqual(
            self.diagnostic.call_args.args[1:], ("branche", "rebase")
        )
        self.assertIn(self.menu.t("Invalid choice: ") + "01", self.affiche)

    def test_retour_au_mode_ou_a_la_strategie_n_interroge_rien(self):
        # [0] ou Ctrl+D, au mode comme à la stratégie : ni essai à sec ni
        # passe, aucune question de plus.
        for reponses in (["0"], [EOFError()], ["1", "0"], ["", EOFError()]):
            with self.subTest(reponses=reponses):
                passe, _i, entree = self.tirer(
                    self.donnees(["x/a"]), reponses, choix=None
                )
                self.assertEqual(self.code, 0)
                self.diagnostic.assert_not_called()
                passe.assert_not_called()
                self.assertEqual(entree.call_count, len(reponses))


class TestGitRepoApplyUpgrade(unittest.TestCase):
    """« Appliquer la mise à niveau » : la passe ne rebase rien sans un oui
    à sa question, non par défaut. `repo_upgrade` et `repo_apply` sont
    simulés ; un `ScriptedPort` répond."""

    def _appliquer(self, reponses):
        from script.todo import git_repo_menu

        class Menu(git_repo_menu.GitRepoMenuMixin):
            pass

        ru = git_repo_menu.repo_upgrade
        ra = git_repo_menu.repo_apply
        lst = [{"chemin": "x/a", "verdict": "a_rebaser", "revision": "X.0"}]
        with (
            patch.object(ru, "version_active", return_value="X.0"),
            patch.object(ru, "passe_diagnostic", return_value=lst),
            patch.object(ru, "render_diagnostic", return_value=""),
            patch.object(
                Menu, "_git_repo_approfondir", lambda _s, lst, _v: lst
            ),
            patch.object(Menu, "_git_repo_resume_passe"),
            patch.object(ra, "passe_appliquer", return_value=[]) as passe,
            patch.object(ra, "ecrire_passe", return_value="x") as ecrire,
            patch("builtins.input", side_effect=AssertionError),
            redirect_stdout(io.StringIO()) as self.sortie,
            git_repo_menu.ui.bind(ScriptedPort(reponses)) as port,
        ):
            code = Menu()._git_repo_appliquer()
        return code, passe, ecrire, port

    def test_only_a_yes_rebases(self):
        # Le « o » qui suit chaque refus, s'il était lu, rebaserait.
        from script.todo.todo_i18n import t

        for refus in REFUS_REPO:
            with self.subTest(refus=refus):
                code, passe, ecrire, port = self._appliquer([*refus, "o"])
                self.assertEqual(code, 0)
                passe.assert_not_called()
                ecrire.assert_not_called()
                self.assertEqual(port.answers, ["o"])
                self.assertIn(
                    t("Cancelled: nothing was written."),
                    self.sortie.getvalue(),
                )
        self.assertEqual(
            confirmations_repo(port), [(t("Apply the upgrade?"), "n", False)]
        )
        _c, passe, ecrire, port = self._appliquer(["peut-être", "oui"])
        passe.assert_called_once()
        ecrire.assert_called_once()
        self.assertEqual(
            fautes_repo(port), [f"{t('Answer yes or no: ')}peut-être"]
        )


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
                with open(
                    os.path.join(dossier, "manifest", fichier), "w"
                ) as fh:
                    fh.write(f"<manifest>{projets}</manifest>\n")
            self.assertEqual(self.menu.gel_des_sources(dossier), (1, 2))
            self.assertEqual(
                self.menu.gel_des_sources(dossier, odoo_version="X.0"), (1, 2)
            )
            self.assertEqual(
                self.menu.gel_des_sources(dossier, odoo_version="Y.0"), (0, 0)
            )

    def _geler(self, reponses, **kw):
        """Lance le gel ; `reponses` répondent, par un `ScriptedPort`, à la
        question de la base amont, posée avant la passe à sec (le gel
        seul), puis à celle de l'écriture. Rend (code, port)."""
        with (
            self.mock.patch("builtins.input", side_effect=AssertionError),
            self.menu.ui.bind(ScriptedPort(reponses)) as port,
        ):
            code = self.obj._git_repo_geler(**kw)
        return code, port

    def test_freeze_runs_the_dry_run_and_stops_without_consent(self):
        # Entrée, une faute puis Ctrl+D, Ctrl+D : seule la passe à sec
        # tourne ; le « o » qui suit, s'il était lu, écrirait.
        for unfreeze in (False, True):
            amont = [] if unfreeze else ["n"]
            for refus in REFUS_REPO:
                with self.subTest(unfreeze=unfreeze, refus=refus):
                    self.cmds.clear()
                    code, port = self._geler(
                        [*amont, *refus, "o"], unfreeze=unfreeze
                    )
                    self.assertEqual(code, 0)
                    self.assertEqual(len(self.cmds), 1)
                    self.assertIn("--dry-run", self.cmds[0])
                    self.assertEqual(port.answers, ["o"])

    def test_freeze_writes_after_consent(self):
        # « oui » écrit.
        code, _port = self._geler(["", "oui"])
        self.assertEqual(code, 0)
        self.assertEqual(len(self.cmds), 2)
        self.assertTrue(self.cmds[1].endswith("git_freeze_manifest.py"))

    def test_upstream_base_is_off_by_default(self):
        t = self.menu.t
        _code, port = self._geler(["", "o"])
        self.assertEqual(
            confirmations_repo(port),
            [
                (
                    t("Also freeze the upstream base of each fork (network)?"),
                    "n",
                    False,
                ),
                (t("Write these changes to the manifest files?"), "n", False),
            ],
        )
        self.assertNotIn("--upstream", " ".join(self.cmds))

    def test_ctrl_d_at_the_upstream_base_answers_no(self):
        code, port = self._geler([EOFError(), "o"])
        self.assertEqual(code, 0)
        self.assertEqual(len(self.cmds), 2)
        self.assertNotIn("--upstream", " ".join(self.cmds))
        self.assertEqual(port.answers, [])

    def test_upstream_base_passes_its_flag_to_both_runs(self):
        self._geler(["o", "o"])
        self.assertIn("--upstream --dry-run", self.cmds[0])
        self.assertTrue(self.cmds[1].endswith("--upstream"))

    def test_unfreeze_asks_nothing_about_the_upstream_base(self):
        t = self.menu.t
        _code, port = self._geler(["o"], unfreeze=True)
        self.assertEqual(
            confirmations_repo(port),
            [(t("Write these changes to the manifest files?"), "n", False)],
        )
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

    def test_unfreeze_passes_its_flag_to_both_runs(self):
        self._geler(["o"], unfreeze=True)
        self.assertIn("--unfreeze --dry-run", self.cmds[0])
        self.assertTrue(self.cmds[1].endswith("--unfreeze"))

    def test_a_failed_dry_run_asks_nothing(self):
        """Seule la question de la base amont, qui précède la passe à sec,
        a été posée : l'écriture n'est pas proposée."""
        self.status = [1]
        code, port = self._geler(["n", "o"])
        self.assertEqual(code, 1)
        self.assertEqual(len(self.cmds), 1)
        self.assertEqual(len(confirmations_repo(port)), 1)
        self.status = [1]
        code, port = self._geler(["o"], unfreeze=True)
        self.assertEqual(code, 1)
        self.assertEqual(confirmations_repo(port), [])

    def test_reconfigure_follows_branches_without_the_argument(self):
        self.obj._git_repo_reconfigurer()
        self.assertTrue(self.cmds[0].endswith("make repo_configure_all"))

    def test_reconfigure_on_frozen_commits_passes_freeze(self):
        with self.mock.patch.object(
            self.menu, "gel_des_sources", return_value=(3, 5)
        ):
            self.obj._git_repo_reconfigurer(freeze=True)
        self.assertTrue(
            self.cmds[0].endswith("make repo_configure_all FREEZE=1")
        )

    def test_reconfigure_on_frozen_commits_refuses_an_empty_freeze(self):
        with self.mock.patch.object(
            self.menu, "gel_des_sources", return_value=(0, 5)
        ):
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

    def _publier(self, plan, saisies=("1",), port=None, **remplaces):
        """Lance la publication, `repo_apply` et les questions remplacés.

        `saisies` répondent, par `input`, dans l'ordre où elles se posent,
        aux choix (`ui.choose`) des dépôts et du genre de la référence qui
        retient, à son nom et aux questions oui/non (`ui.confirm`) ;
        `port`, un `ScriptedPort`, y répond seul. `remplaces` remplace
        d'autres fonctions de `repo_apply` (nom=mock). Rend (code,
        publier, retenir, mettre_a_jour_passe, geler) ; l'affichage est
        dans `self.sortie`."""
        from contextlib import ExitStack

        mock = self.mock
        with ExitStack() as pile:

            def remplacer(nom, **kw):
                return pile.enter_context(
                    mock.patch.object(self.ra, nom, **kw)
                )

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
            pile.enter_context(
                mock.patch(
                    "builtins.input", side_effect=[] if port else saisies
                )
            )
            self.sortie = pile.enter_context(redirect_stdout(io.StringIO()))
            if port:
                pile.enter_context(self.menu.ui.bind(port))
            geler = pile.enter_context(
                mock.patch.object(type(self.obj), "_git_repo_geler")
            )
            code = self.obj._git_repo_publier()
        return code, publier, retenir, maj, geler

    def test_no_push_without_confirmation(self):
        # Le « o » qui suit chaque refus, s'il était lu, pousserait.
        for refus in REFUS_REPO:
            with self.subTest(refus=refus):
                port = ScriptedPort(["1", *refus, "o"])
                code, publier, _r, maj, geler = self._publier(
                    self._plan(), port=port
                )
                self.assertEqual(code, 0)
                publier.assert_not_called()
                maj.assert_not_called()
                geler.assert_not_called()
                self.assertEqual(port.answers, ["o"])

    def test_confirmed_push_is_recorded_then_refreeze_offered(self):
        # « o » et « oui » poussent et gèlent.
        code, publier, _r, maj, geler = self._publier(
            self._plan(), saisies=["1", "o", "oui"]
        )
        self.assertEqual(code, 1)
        publier.assert_called_once()
        champs = maj.call_args[0][2]
        self.assertEqual(champs, {"etat": "publie", "publie": self.SHA_B})
        geler.assert_called_once_with()

    def test_retention_ref_needs_its_own_confirmation(self):
        t = self.menu.t
        plan = self._plan(force=True, a_retenir=[self.SHA_A])
        for refus in REFUS_REPO:
            with self.subTest(refus=refus):
                port = ScriptedPort(
                    ["1", "1", "ERPLibre/v9.9.9_odooX.0", *refus, "o"]
                )
                code, publier, retenir, _m, _g = self._publier(plan, port=port)
                self.assertEqual(code, 0)
                retenir.assert_not_called()
                publier.assert_not_called()
                self.assertEqual(port.answers, ["o"])
        self.assertEqual(
            confirmations_repo(port),
            [
                (
                    f"{t('Push')} tag ERPLibre/v9.9.9_odooX.0"
                    f" ({self.SHA_A[:12]}) → fork_origin_amont?",
                    "n",
                    False,
                )
            ],
        )

    def test_retention_ref_pushed_before_the_forced_push(self):
        plan = self._plan(force=True, a_retenir=[self.SHA_A])
        _c, publier, retenir, _m, _g = self._publier(
            plan,
            saisies=["1", "branch", "X.0_avant", "o", "o", "n"],
        )
        retenir.assert_called_once_with(
            self.mock.ANY,
            self.SHA_A,
            "fork_origin_amont",
            "branche",
            "X.0_avant",
        )
        publier.assert_called_once()

    def test_an_empty_retention_name_takes_the_one_offered(self):
        # Entrée au nom pousse le nom proposé, que la question montre.
        plan = self._plan(force=True, a_retenir=[self.SHA_A])
        port = ScriptedPort(["1", "1", "", "o", "o", "n"])
        _c, publier, retenir, _m, _g = self._publier(plan, port=port)
        nom = self.ra.nom_par_defaut_tag(
            "9.9.9", "X.0", set(), self.passe["horodatage"]
        )
        retenir.assert_called_once_with(
            self.mock.ANY, self.SHA_A, "fork_origin_amont", "tag", nom
        )
        publier.assert_called_once()
        textes = [e for e in port.events if e.get("kind") == "text"]
        self.assertEqual(len(textes), 1)
        self.assertIn(f"[{nom}]", textes[0]["text"])

    def test_ctrl_d_at_the_retention_name_pushes_nothing(self):
        # Le « o » qui suit, s'il était lu, pousserait la référence.
        plan = self._plan(force=True, a_retenir=[self.SHA_A])
        port = ScriptedPort(["1", "1", EOFError(), "o"])
        code, publier, retenir, maj, _g = self._publier(plan, port=port)
        self.assertEqual(code, 0)
        retenir.assert_not_called()
        publier.assert_not_called()
        maj.assert_not_called()
        self.assertEqual(port.answers, ["o"])
        self.assertIn(
            self.menu.t("Cancelled: nothing was pushed."),
            self.sortie.getvalue(),
        )

    def test_retention_kind_back_pushes_nothing(self):
        # [0] ou Ctrl+D au genre de la référence : ni référence ni push,
        # aucune confirmation demandée.
        plan = self._plan(force=True, a_retenir=[self.SHA_A])
        for genre in ("0", EOFError()):
            with self.subTest(genre=genre):
                code, publier, retenir, maj, _g = self._publier(
                    plan, saisies=["1", genre]
                )
                self.assertEqual(code, 0)
                retenir.assert_not_called()
                publier.assert_not_called()
                maj.assert_not_called()

    def test_selection_out_of_range_is_named_then_asked_again(self):
        """« 0 » revient ; « -1 », « 2 », « 01 » et « x » ne sont pas un
        numéro affiché : chacun se dit, et la question revient."""
        code, publier, _r, _m, _g = self._publier(
            self._plan(), saisies=["-1", "2", "01", "x", "0"]
        )
        self.assertEqual(code, 0)
        publier.assert_not_called()
        self.assertEqual(
            self.sortie.getvalue().count(self.menu.t("Invalid choice: ")), 4
        )

    def test_empty_back_or_ctrl_d_pushes_nothing(self):
        # Une réponse vide d'un choix multiple ne choisit rien, jamais tout.
        for saisie in ("", "0", EOFError()):
            with self.subTest(saisie=saisie):
                code, publier, retenir, maj, _g = self._publier(
                    self._plan(), saisies=[saisie]
                )
                self.assertEqual(code, 0)
                publier.assert_not_called()
                retenir.assert_not_called()
                maj.assert_not_called()
                self.assertIn(
                    self.menu.t("Cancelled: nothing was pushed."),
                    self.sortie.getvalue(),
                )

    def test_all_picks_every_publishable_repository(self):
        autre = dict(self.res, chemin="x/b")
        self.passe["resultats"].append(autre)
        for saisie in ("all", "tout", "*", "1-2", "2 1"):
            with self.subTest(saisie=saisie):
                code, publier, _r, _m, _g = self._publier(
                    self._plan(), saisies=[saisie, "o", "o", "n"]
                )
                self.assertEqual(code, 2)
                self.assertEqual(publier.call_count, 2)

    def test_a_refused_plan_pushes_nothing_and_asks_nothing(self):
        plan = dict(self._plan(), refus="remote moved")
        code, publier, retenir, maj, _g = self._publier(plan)
        self.assertEqual(code, 0)
        publier.assert_not_called()
        retenir.assert_not_called()
        maj.assert_not_called()

    def test_the_refreeze_takes_its_default_but_not_on_ctrl_d(self):
        # Entrée au regel prend son défaut, oui ; Ctrl+D y vaut non.
        t = self.menu.t
        for fin, gele in (("", True), (EOFError(), False)):
            with self.subTest(fin=fin):
                port = ScriptedPort(["1", "o", fin])
                code, publier, _r, _m, geler = self._publier(
                    self._plan(), port=port
                )
                self.assertEqual(code, 1)
                publier.assert_called_once()
                self.assertIs(geler.called, gele)
        self.assertEqual(
            confirmations_repo(port),
            [
                (t("Push to the fork?"), "n", False),
                (t("Freeze the versions again now?"), "y", False),
            ],
        )

    def test_a_rebase_finished_outside_the_menu_becomes_publishable(self):
        self.res["etat"] = "conflit"

        def reconcilier(passe, racine=None):
            self.res["etat"] = "rebase"
            return [(self.res, "conflit", "rebase")]

        faux = self.mock.Mock(side_effect=reconcilier)
        code, publier, _r, _m, _g = self._publier(
            self._plan(), saisies=["1", "o", "n"], reconcilier_passe=faux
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
        self.assertEqual(
            todo_i18n.TRANSLATIONS["published (one)"]["fr"], "publié"
        )
        with self.mock.patch.object(self.menu, "t", side_effect=lambda c: c):
            self.assertEqual(
                self.menu.decompte(1, "publie"), "1 published (one)"
            )
            self.assertEqual(self.menu.decompte(2, "publie"), "2 published")

    def test_the_report_and_the_queue_reconcile_first(self):
        passe = dict(self.passe, resultats=[])
        for methode in ("_git_repo_rapport", "_git_repo_file_conflits"):
            with (
                self.subTest(methode=methode),
                self.mock.patch.object(
                    self.ra, "lire_passe", return_value=passe
                ),
                self.mock.patch.object(
                    self.ra, "reconcilier_passe", return_value=[]
                ) as faux,
            ):
                getattr(self.obj, methode)()
                faux.assert_called_once_with(passe, racine=self.menu.RACINE)

    def resoudre(self, *reponses, **remplaces):
        """Ouvre les gestes du dépôt en conflit de la passe, par le
        navigateur : `reponses` répondent à sa question, `remplaces`
        remplacent des fonctions de `repo_apply` (nom=mock), et
        `fichiers_en_conflit` rend une liste vide sauf mention. Rend
        (ce que rend le menu, ses dessins) ; les gestes de shell sont
        dans `self.lances`."""
        from contextlib import ExitStack

        dessins, self.lances = [], []

        class Execute:
            def exec_command_live(inner, cmd, source_erplibre=True):
                self.lances.append(cmd)
                return 0

        self.obj.execute = Execute()
        self.obj.fill_help_info = lambda choices, state=None: (
            dessins.append((state, [c["prompt_description"] for c in choices]))
            or ""
        )
        remplaces.setdefault(
            "fichiers_en_conflit", self.mock.Mock(return_value=[])
        )
        with ExitStack() as pile:
            for nom, faux in remplaces.items():
                pile.enter_context(self.mock.patch.object(self.ra, nom, faux))
            pile.enter_context(
                self.mock.patch("click.prompt", side_effect=list(reponses))
            )
            pile.enter_context(redirect_stdout(io.StringIO()))
            rendu = self.obj._git_repo_resoudre(self.res, "20990101T0800")
        return rendu, dessins

    def test_abort_in_the_conflict_queue_is_recorded(self):
        noter = self.mock.Mock()
        abandon = self.mock.Mock()
        rendu, _d = self.resoudre(
            "7", abandonner_rebase=abandon, noter_resolution=noter
        )
        self.assertIs(rendu, True)
        abandon.assert_called_once()
        self.assertEqual(
            noter.call_args[0][:3], ("20990101T0800", self.res, "abandonne")
        )

    def test_continue_that_finishes_records_the_rebase(self):
        noter = self.mock.Mock()
        self.resoudre(
            "5",
            continuer_rebase=self.mock.Mock(return_value=("", "", 0)),
            rebase_en_cours=self.mock.Mock(return_value=False),
            noter_resolution=noter,
        )
        self.assertEqual(noter.call_args[0][2], "rebase")

    def test_back_or_ctrl_d_leaves_the_repository_as_is(self):
        # [0], Ctrl+C et Ctrl+D referment les gestes sans toucher au dépôt
        # ni à la passe.
        import click

        for reponse in ("0", click.exceptions.Abort(), KeyboardInterrupt()):
            with self.subTest(reponse=reponse):
                gestes = {
                    nom: self.mock.Mock()
                    for nom in (
                        "garder_le_notre",
                        "prendre_l_amont",
                        "marquer_resolus",
                        "continuer_rebase",
                        "sauter_le_commit",
                        "abandonner_rebase",
                        "revenir_a_repo",
                        "noter_resolution",
                    )
                }
                rendu, _d = self.resoudre(reponse, **gestes)
                self.assertFalse(rendu)
                for nom, faux in gestes.items():
                    faux.assert_not_called()
                self.assertEqual(self.lances, [])

    def test_a_gesture_that_keeps_the_rebase_asks_again(self):
        # Garder le nôtre résout les fichiers en conflit, puis la question
        # revient, l'état relu : le dépôt, puis ses fichiers.
        fichiers = self.mock.Mock(side_effect=[["a.py"], ["a.py"], []])
        garder = self.mock.Mock()
        resolus = self.mock.Mock()
        rendu, dessins = self.resoudre(
            "3",
            "0",
            fichiers_en_conflit=fichiers,
            garder_le_notre=garder,
            marquer_resolus=resolus,
        )
        self.assertFalse(rendu)
        chemin = os.path.join(self.menu.RACINE, "x/a")
        garder.assert_called_once_with(chemin, ["a.py"])
        resolus.assert_called_once_with(chemin, ["a.py"])
        etats = [etat for etat, _libelles in dessins]
        self.assertEqual(etats[0], "▸ x/a\n     a.py")
        self.assertEqual(
            etats[1],
            f"▸ x/a\n  {self.menu.t('Nothing left in conflict here.')}",
        )
        self.assertEqual(len(dessins[0][1]), 8)

    def test_the_shell_opens_in_the_repository(self):
        rendu, _d = self.resoudre("1", "2", "0")
        self.assertFalse(rendu)
        chemin = os.path.join(self.menu.RACINE, "x/a")
        self.assertEqual(
            self.lances,
            [
                f"cd {chemin} && $SHELL",
                f"cd {chemin} && git diff --diff-filter=U",
            ],
        )

    def test_the_queue_picks_a_repository_then_comes_back(self):
        # La file : un numéro tel qu'affiché ouvre les gestes du dépôt ;
        # une faute se dit ; une réponse vide revient sur le compte.
        passe = dict(self.passe)
        patch = self.mock.patch.object
        with (
            patch(self.ra, "lire_passe", return_value=passe),
            patch(self.ra, "reconcilier_passe", return_value=[]),
            patch(self.ra, "rebase_en_cours", return_value=True),
            patch(self.ra, "fichiers_en_conflit", return_value=["a.py"]),
            patch(type(self.obj), "_git_repo_resoudre") as resoudre,
            self.mock.patch("builtins.input", side_effect=["2", "1", ""]),
            redirect_stdout(io.StringIO()) as sortie,
        ):
            self.assertEqual(self.obj._git_repo_file_conflits(), 1)
        resoudre.assert_called_once_with(self.res, "20990101T0800")
        self.assertIn(
            f"[1] x/a — 1 {self.menu.t('conflicting files')}",
            sortie.getvalue(),
        )
        self.assertIn(self.menu.t("Invalid choice: ") + "2", sortie.getvalue())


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
        with self.mock.patch.object(
            self.fd, "previous_freeze", return_value=None
        ):
            self.assertIsNone(self.choisir("4"))

    def revisions(self, *saisies):
        """Le choix « deux révisions » ([5]) suivi des `saisies`, deux
        commits de gel et une branche listés."""
        gels = [
            ("f" * 40, "2026-01-02", "gel 2"),
            ("e" * 40, "2026-01-01", "x"),
        ]
        refs = [("release, origin/release", "d" * 40)]
        with (
            self.mock.patch.object(
                self.fd, "freeze_commits", return_value=gels
            ),
            self.mock.patch.object(
                self.fd, "frozen_refs", return_value=(refs, 0)
            ),
            redirect_stdout(io.StringIO()),
        ):
            return self.choisir("5", *saisies)

    def test_deux_revisions_dont_un_numero_de_la_liste(self):
        self.assertEqual(self.revisions("2", "3"), ("e" * 40, "d" * 40))

    def test_une_revision_vide_prend_celle_proposee(self):
        self.assertEqual(self.revisions("", ""), ("HEAD", self.fd.CLONES))

    def test_ctrl_d_a_une_revision_ne_compare_rien(self):
        # Le « 3 » qui suit, s'il était lu, compléterait la paire.
        for saisies in ([EOFError(), "3"], ["2", EOFError(), "3"]):
            with self.subTest(saisies=saisies):
                self.assertIsNone(self.revisions(*saisies))
        with (
            self.mock.patch.object(self.fd, "build") as construire,
            self.mock.patch.object(self.fd, "freeze_commits", return_value=[]),
            self.mock.patch.object(
                self.fd, "frozen_refs", return_value=([], 0)
            ),
            self.mock.patch(
                "builtins.input", side_effect=["5", EOFError(), "3"]
            ) as entree,
            redirect_stdout(io.StringIO()),
        ):
            self.assertEqual(self.obj._git_repo_comparer(), 0)
        construire.assert_not_called()
        self.assertEqual(entree.call_count, 2)

    def test_la_matrice(self):
        with (
            self.mock.patch.object(
                self.fd, "default_matrix_sides", return_value=["v1", "clones"]
            ),
            self.mock.patch.object(
                self.fd, "matrix", return_value={"columns": [], "rows": []}
            ) as matrice,
            self.mock.patch.object(
                self.fd, "render_matrix", return_value=["ok"]
            ),
            redirect_stdout(io.StringIO()),
        ):
            self.assertIsNone(self.choisir("6", "v1, clones"))
            self.assertEqual(matrice.call_args[0][1], ["v1", "clones"])
            self.assertIsNone(self.choisir("6", ""))
            self.assertEqual(matrice.call_args[0][1], ["v1", "clones"])
        with (
            self.mock.patch.object(
                self.fd, "default_matrix_sides", return_value=[]
            ),
            self.mock.patch("builtins.input", return_value="nulle"),
            self.mock.patch.object(
                self.fd, "matrix", side_effect=ValueError("unknown revision")
            ),
            redirect_stdout(io.StringIO()),
        ):
            self.assertEqual(self.obj._git_repo_matrice(), 2)

    def test_ctrl_d_a_la_matrice_n_affiche_rien(self):
        with (
            self.mock.patch.object(
                self.fd, "default_matrix_sides", return_value=["v1", "clones"]
            ),
            self.mock.patch.object(self.fd, "matrix") as matrice,
            redirect_stdout(io.StringIO()),
        ):
            self.assertIsNone(self.choisir("6", EOFError()))
            with self.mock.patch("builtins.input", side_effect=EOFError):
                self.assertEqual(self.obj._git_repo_matrice(), 0)
        matrice.assert_not_called()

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
            self.mock.patch(
                "builtins.input", side_effect=list(saisies) + [""]
            ),
            self.mock.patch.object(
                self.fd, "open_history", return_value=0
            ) as tig,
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
        self.assertIn(
            self.menu.t("Refresh: branches, tags and missing commits"), texte
        )

    def test_le_graphe_d_un_projet(self):
        rapport = self.rapport()
        with self.mock.patch.object(
            self.fd, "open_graph", return_value=0
        ) as graphe:
            tig, _ = self.parcourir(rapport, "b 2", "b9")
        tig.assert_not_called()
        self.assertEqual(
            [c.args[1]["path"] for c in graphe.call_args_list], ["x/b"]
        )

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
            self.mock.patch.object(
                self.fd, "open_history", return_value=-2
            ) as tig,
            self.mock.patch("builtins.print"),
        ):
            self.obj._git_repo_parcourir_comparaison(rapport)
        self.assertEqual(tig.call_count, 1)

    def test_ctrl_d_aux_gestes_revient(self):
        # Le « a » qui suit, s'il était lu, ouvrirait tig sur chacun.
        for saisies in ([EOFError(), "a"], ["2", EOFError(), "a"]):
            with (
                self.subTest(saisies=saisies),
                self.mock.patch(
                    "builtins.input", side_effect=saisies
                ) as entree,
                self.mock.patch.object(
                    self.fd, "open_history", return_value=0
                ) as tig,
                self.mock.patch("builtins.print"),
            ):
                self.obj._git_repo_parcourir_comparaison(self.rapport())
            self.assertEqual(entree.call_count, len(saisies) - 1)
            self.assertEqual(tig.call_count, len(saisies) - 2)

    def test_saisies_hors_limites(self):
        rapport = self.rapport()
        with self.mock.patch.object(
            self.fd, "render_details", return_value=[]
        ) as details:
            tig, sortie = self.parcourir(rapport, "s 9", "s", "²", "S x", "9")
        details.assert_not_called()
        tig.assert_not_called()
        texte = " ".join(str(a) for c in sortie.call_args_list for a in c.args)
        self.assertIn(
            self.menu.t("No changed project with both commits here."), texte
        )

    def test_une_revision_inconnue_rend_2(self):
        with (
            self.mock.patch.object(
                self.obj,
                "_git_repo_choisir_comparaison",
                return_value=("x", "y"),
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
                self.menu.repo_upgrade,
                "nos_commits_geles",
                return_value=lignes,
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

    def test_tout_ouvre_chacune_et_s_arrete_sur_une_erreur(self):
        # « tout », « all », « * » ou une plage : chaque fork qui a une
        # plage l'ouvre, celui qui n'en a pas dit sa raison.
        for saisie in ("tout", "all", "*", "1-3", "3 1"):
            with self.subTest(saisie=saisie):
                tig, _, texte = self.parcourir(self.lignes(), saisie)
                self.assertEqual(
                    sorted(c.args[0] for c in tig.call_args_list),
                    ["/racine/x/a", "/racine/x/c"],
                )
        tig, _, _ = self.parcourir(self.lignes(), "tout", code=-2)
        self.assertEqual(tig.call_count, 1)

    def test_une_ligne_sans_plage_dit_sa_raison(self):
        tig, _, texte = self.parcourir(self.lignes(), "2")
        tig.assert_not_called()
        self.assertIn("x/b — not cloned", texte)

    def test_saisies_refusees(self):
        tig, saisie, texte = self.parcourir(
            self.lignes(), "-1", "4", "x", "01", "a", "0"
        )
        tig.assert_not_called()
        self.assertEqual(texte.count(self.menu.t("Invalid choice: ")), 5)
        # « 0 » revient : la saisie vide ajoutée derrière n'est pas lue.
        self.assertEqual(saisie.call_count, 6)

    def test_vide_ou_ctrl_d_reviennent_sans_rien_ouvrir(self):
        for saisie in ("", EOFError()):
            with self.subTest(saisie=saisie):
                tig, entree, _ = self.parcourir(self.lignes(), saisie)
                tig.assert_not_called()
                self.assertEqual(entree.call_count, 1)

    def test_rien_a_offrir(self):
        tig, saisie, _ = self.parcourir([])
        saisie.assert_not_called()
        tig, saisie, texte = self.parcourir(
            [self.ligne("x/b", motif="not cloned")]
        )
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
            self.mock.patch.object(
                self.menu.repo_upgrade, "render", return_value=""
            ),
            self.mock.patch.object(
                self.obj, "_git_repo_parcourir_forks"
            ) as gestes,
            self.mock.patch("builtins.print"),
        ):
            self.assertEqual(self.obj._git_repo_etat_forks(), 0)
        etat.assert_called_once_with("X", verifier=True)
        gestes.assert_called_once_with([])


class TestUpdateMenu(unittest.TestCase):
    """Mise à jour : chaque numéro lance l'entrée qu'il montre, et aucune
    autre réponse ne lance rien.

    Les entrées de `update_from_makefile` d'abord, puis Upgrade Odoo et
    Upgrade Poetry. Les commandes sont des doubles, aucune ne part ; HOME
    est temporaire, la langue fixée et la télémétrie de navigation
    neutralisée.
    """

    ENTRIES = [
        {"prompt_description": "Forged one", "makefile_cmd": "forged_one"},
        {"prompt_description": "Forged two", "makefile_cmd": "forged_two"},
    ]

    def setUp(self):
        from script.todo import todo_i18n
        from script.todo.todo import TODO

        saved = todo_i18n._current_lang
        self.addCleanup(setattr, todo_i18n, "_current_lang", saved)
        todo_i18n.use_lang("en")
        home = tempfile.TemporaryDirectory()
        self.addCleanup(home.cleanup)
        for patcher in (
            patch.dict(os.environ, {"HOME": home.name}),
            patch("script.todo.todo_telemetry.record"),
        ):
            patcher.start()
            self.addCleanup(patcher.stop)
        self.todo = TODO()
        self.todo.config_file.get_config = lambda key: [
            dict(entry) for entry in self.ENTRIES
        ]

    def answer(self, answers):
        """(configurations lancées, migrations, mises à jour de Poetry,
        texte affiché) quand Mise à jour reçoit `answers`, puis « 0 »."""
        from script.todo.todo import TODO

        ran = []

        def run(todo, instance, **options):
            ran.append(instance.get("makefile_cmd"))

        with (
            patch.object(TODO, "execute_from_configuration", run),
            patch("script.todo.todo.todo_upgrade", create=True) as upgrade,
            patch.object(TODO, "upgrade_poetry") as poetry,
            patch("click.prompt", side_effect=[*answers, "0"]),
            redirect_stdout(io.StringIO()) as out,
        ):
            self.assertIs(self.todo.prompt_execute_update(), False)
        migration = upgrade.TodoUpgrade.return_value.execute_odoo_upgrade
        return ran, migration.call_count, poetry.call_count, out.getvalue()

    def test_each_number_runs_the_entry_it_shows(self):
        # « 5 » n'est pas affiché ; « 01 » et « 1 » entouré de blancs ne
        # sont pas le numéro affiché.
        answers = ["1", "2", "3", "4", "5", "01", " 1"]
        ran, migrations, poetry, out = self.answer(answers)
        self.assertEqual(ran, ["forged_one", "forged_two"])
        self.assertEqual((migrations, poetry), (1, 1))
        self.assertEqual(out.count("Command not found !"), 3)

    def test_a_list_absent_from_the_configuration_adds_no_entry(self):
        self.todo.config_file.get_config = lambda key: None
        ran, migrations, poetry, out = self.answer(["1"])
        self.assertEqual((ran, migrations, poetry), ([], 1, 0))
        self.assertNotIn("Command not found !", out)


class TestCodeMenu(unittest.TestCase):
    """Code : les entrées de `code_from_makefile`, puis Open SHELL, Upgrade
    Module, Debug et Update, toujours les quatre dernières.

    Les commandes sont des doubles, aucune ne part ; HOME est temporaire,
    la langue fixée et la télémétrie de navigation neutralisée.
    """

    ENTRIES = [
        {"prompt_description": "Forged one", "makefile_cmd": "forged_one"},
        {"prompt_description": "Forged two", "makefile_cmd": "forged_two"},
    ]

    def setUp(self):
        from script.todo import todo_i18n
        from script.todo.todo import TODO

        saved = todo_i18n._current_lang
        self.addCleanup(setattr, todo_i18n, "_current_lang", saved)
        todo_i18n.use_lang("en")
        home = tempfile.TemporaryDirectory()
        self.addCleanup(home.cleanup)
        for patcher in (
            patch.dict(os.environ, {"HOME": home.name}),
            patch("script.todo.todo_telemetry.record"),
        ):
            patcher.start()
            self.addCleanup(patcher.stop)
        self.todo = TODO()
        self.todo.config_file.get_config = lambda key: [
            dict(entry) for entry in self.ENTRIES
        ]

    def answer(self, answers):
        """(configurations lancées, appels d'Open SHELL, d'Upgrade Module,
        de Debug et d'Update, texte affiché) quand Code reçoit `answers`,
        puis « 0 »."""
        from script.todo.todo import TODO

        ran = []

        def run(todo, instance, **options):
            ran.append(instance.get("makefile_cmd"))

        with (
            patch.object(TODO, "execute_from_configuration", run),
            patch.object(TODO, "open_shell_on_database") as shell,
            patch.object(TODO, "upgrade_module") as upgrade,
            patch.object(TODO, "debug_ide") as debug,
            patch.object(TODO, "prompt_execute_update") as update,
            patch("click.prompt", side_effect=[*answers, "0"]),
            redirect_stdout(io.StringIO()) as out,
        ):
            update.return_value = False
            self.assertIs(self.todo.prompt_execute_code(), False)
        fixed = [d.call_count for d in (shell, upgrade, debug, update)]
        return ran, fixed, out.getvalue()

    def test_a_list_absent_from_the_configuration_adds_no_entry(self):
        # Sans la liste, Open SHELL est [1] et Update [4].
        self.todo.config_file.get_config = lambda key: None
        ran, fixed, out = self.answer(["1", "4"])
        self.assertEqual((ran, fixed), ([], [1, 0, 0, 1]))
        self.assertNotIn("Command not found !", out)

    def test_each_number_runs_the_entry_it_shows(self):
        # « 7 » n'est pas affiché ; « 01 », « 1 » entouré de blancs, « +2 »,
        # « ١ » (le chiffre un en écriture arabe) et « 05 », qui écrit la
        # place de Debug, ne sont pas le numéro affiché.
        answers = ["1", "2", "3", "4", "5", "6", "7"]
        answers += ["01", " 1", "1 ", "+2", "١", "05"]
        ran, fixed, out = self.answer(answers)
        self.assertEqual(ran, ["forged_one", "forged_two"])
        self.assertEqual(fixed, [1, 1, 1, 1])
        self.assertEqual(out.count("Command not found !"), 7)


class TestRunMenu(unittest.TestCase):
    """Run : « Choose your database », les instances de `instance`, puis
    Mobile, quand son répertoire existe.

    Les commandes sont des doubles, aucune ne part ; HOME est temporaire,
    le répertoire de Mobile absent, la langue fixée et la télémétrie de
    navigation neutralisée.
    """

    ENTRIES = [
        {"prompt_description": "Forged one", "makefile_cmd": "forged_one"},
        {"prompt_description": "Forged two", "makefile_cmd": "forged_two"},
    ]

    def setUp(self):
        from script.todo import todo_i18n
        from script.todo.todo import TODO

        saved = todo_i18n._current_lang
        self.addCleanup(setattr, todo_i18n, "_current_lang", saved)
        todo_i18n.use_lang("en")
        home = tempfile.TemporaryDirectory()
        self.addCleanup(home.cleanup)
        self.mobile = os.path.join(home.name, "mobile")
        for patcher in (
            patch.dict(os.environ, {"HOME": home.name}),
            patch("script.todo.todo_telemetry.record"),
            patch("script.todo.todo.MOBILE_HOME_PATH", self.mobile),
        ):
            patcher.start()
            self.addCleanup(patcher.stop)
        self.todo = TODO()
        self.todo.config_file.get_config = lambda key: [
            dict(entry) for entry in self.ENTRIES
        ]

    def answer(self, answers, new=True):
        """(instances lancées, questions « nouvelle instance ? », appels de
        « Choose your database » et de Mobile, texte affiché) quand Run
        reçoit `answers`, puis « 0 », la question rendant `new` ; chaque
        question posée est « Do you want a new instance? ». Une instance
        lancée est (makefile_cmd, exec_run_db, ignore_makefile)."""
        from script.todo.todo import TODO

        ran = []

        def run(todo, instance, exec_run_db=False, ignore_makefile=False):
            command = instance["makefile_cmd"]
            ran.append((command, exec_run_db, ignore_makefile))

        with (
            patch.object(TODO, "execute_from_configuration", run),
            patch.object(TODO, "callback_execute_custom_database") as db,
            patch.object(TODO, "callback_make_mobile_home") as mobile,
            patch("script.todo.todo.ui.confirm", return_value=new) as confirm,
            patch("click.prompt", side_effect=[*answers, "0"]),
            redirect_stdout(io.StringIO()) as out,
        ):
            self.assertIs(self.todo.prompt_execute_instance(), False)
        self.assertEqual(
            confirm.call_args_list,
            [call("Do you want a new instance?", default=False)]
            * confirm.call_count,
        )
        calls = (confirm.call_count, db.call_count, mobile.call_count)
        return ran, calls, out.getvalue()

    def test_each_instance_asks_for_a_new_one_and_opens_its_database(self):
        # [1] est « Choose your database » : les instances sont [2] et [3].
        ran, calls, out = self.answer(["2", "3"], new=False)
        self.assertEqual(
            ran, [("forged_one", True, True), ("forged_two", True, True)]
        )
        self.assertEqual(calls, (2, 0, 0))

    def test_each_number_runs_the_entry_it_shows(self):
        # Avec Mobile, [4]. « 5 » n'est pas affiché ; « 00 », « -1 »,
        # « 01 », « 2 » entouré de blancs, « +2 », « ٢ » (le chiffre deux
        # en écriture arabe) et « -9 » ne sont pas le numéro affiché.
        os.mkdir(self.mobile)
        answers = ["1", "2", "3", "4", "5", "00", "-1", "01", " 2", "2 "]
        answers += ["+2", "٢", "-9"]
        ran, calls, out = self.answer(answers)
        self.assertEqual(
            ran, [("forged_one", True, False), ("forged_two", True, False)]
        )
        self.assertEqual(calls, (2, 1, 1))
        self.assertEqual(out.count("Command not found !"), 9)

    def test_a_list_absent_from_the_configuration_adds_no_entry(self):
        # Sans la liste, et sans Mobile, Run ne montre que [1].
        self.todo.config_file.get_config = lambda key: None
        ran, calls, out = self.answer(["1", "2"])
        self.assertEqual((ran, calls), ([], (0, 1, 0)))
        self.assertEqual(out.count("Command not found !"), 1)

    def test_choose_your_database_opens_only_a_chosen_database(self):
        # select_database rend False sur [0], une réponse vide, Ctrl+D,
        # sans base, ou quand PostgreSQL ne répond pas.
        from script.todo.todo import TODO

        chosen = [False, "forged"]
        with (
            patch.object(
                self.todo.db_manager, "select_database", side_effect=chosen
            ),
            patch.object(TODO, "prompt_execute_selenium_and_run_db") as run,
            patch("click.prompt", side_effect=["1", "1", "0"]),
            redirect_stdout(io.StringIO()),
        ):
            self.assertIs(self.todo.prompt_execute_instance(), False)
        self.assertEqual([c.args for c in run.call_args_list], [("forged",)])


class TestDocMenu(unittest.TestCase):
    """Doc : ses deux questions de version, puis l'adresse de la page de
    cette version. HOME est temporaire et la télémétrie de navigation
    neutralisée."""

    def test_the_version_questions_are_in_the_chosen_language(self):
        from script.todo import todo_i18n
        from script.todo.todo import TODO

        saved = todo_i18n._current_lang
        self.addCleanup(setattr, todo_i18n, "_current_lang", saved)
        todo_i18n.use_lang("fr")
        home = tempfile.TemporaryDirectory()
        self.addCleanup(home.cleanup)
        with (
            patch.dict(os.environ, {"HOME": home.name}),
            patch("script.todo.todo_telemetry.record"),
            patch("builtins.input", return_value="17") as asked,
            patch("click.prompt", side_effect=["1", "2", "0"]),
            redirect_stdout(io.StringIO()) as out,
        ):
            self.assertIs(TODO().prompt_execute_doc(), False)
        self.assertEqual(
            [c.args for c in asked.call_args_list],
            [
                ("Version d'Odoo CE à migrer (5-17) : ",),
                ("Version d'Odoo CE dont voir les changements (8-18) : ",),
            ],
        )
        self.assertIn("coverage_analysis/modules170-180.html", out.getvalue())
        self.assertIn("wiki/Migration-to-version-17.0", out.getvalue())


class TestEraseMenu(unittest.TestCase):
    """Database › Erase databases, qu'ouvre DatabaseManager : les deux
    effacements sont des doubles, HOME est temporaire, la langue fixée et
    la télémétrie de navigation relevée."""

    def test_it_shows_under_the_crumb_of_database(self):
        # Database › Erase databases › [0] › [0] : le menu d'effacement
        # n'ajoute pas de segment ; son en-tête et sa clé de télémétrie
        # sont ceux de Database.
        from script.todo import todo_i18n
        from script.todo.database_manager import DatabaseManager
        from script.todo.todo import TODO

        saved = todo_i18n._current_lang
        self.addCleanup(setattr, todo_i18n, "_current_lang", saved)
        todo_i18n.use_lang("en")
        home = tempfile.TemporaryDirectory()
        self.addCleanup(home.cleanup)
        keys = []
        with (
            patch.dict(os.environ, {"HOME": home.name}),
            patch.object(DatabaseManager, "_drop_all_databases") as every,
            patch.object(DatabaseManager, "_drop_selected_databases") as one,
            patch("script.todo.todo_telemetry.record", keys.append),
            patch("click.prompt", side_effect=["5", "0", "0"]) as prompt,
            redirect_stdout(io.StringIO()),
        ):
            self.assertIs(TODO().prompt_execute_database(), False)
        erase = prompt.call_args_list[1].args[0]
        self.assertTrue(erase.startswith("📍 Database\nCommand:\n[1] Erase"))
        self.assertEqual(keys, ["Database", "Database"])
        self.assertEqual((every.call_count, one.call_count), (0, 0))


class AnsweredMenu:
    """Socle d'un test qui répond à un menu de TODO : `self.todo` tourne
    sur un HOME temporaire, en anglais, sa télémétrie de navigation
    neutralisée, et `get_config` y rend une copie d'ENTRIES pour toute
    clé. Chaque test pose ses doubles : aucune commande ne part."""

    ENTRIES = []

    def setUp(self):
        from script.todo import todo_i18n
        from script.todo.todo import TODO

        saved = todo_i18n._current_lang
        self.addCleanup(setattr, todo_i18n, "_current_lang", saved)
        todo_i18n.use_lang("en")
        home = tempfile.TemporaryDirectory()
        self.addCleanup(home.cleanup)
        for patcher in (
            patch.dict(os.environ, {"HOME": home.name}),
            patch("script.todo.todo_telemetry.record"),
        ):
            patcher.start()
            self.addCleanup(patcher.stop)
        self.todo = TODO()
        self.todo.config_file.get_config = lambda key: [
            dict(entry) for entry in self.ENTRIES
        ]


class TestAutomationMenu(AnsweredMenu, unittest.TestCase):
    """Automation : une entrée par élément de `function`, que lance
    execute_from_configuration."""

    ENTRIES = [
        {"prompt_description": "Forged one", "command": "forged_one"},
        {"prompt_description": "Forged two", "command": "forged_two"},
    ]

    def answer(self, answers):
        """(configurations lancées, texte affiché) quand Automation reçoit
        `answers`, puis « 0 »."""
        from script.todo.todo import TODO

        ran = []

        def run(todo, instance, **options):
            ran.append(instance.get("command"))

        with (
            patch.object(TODO, "execute_from_configuration", run),
            patch("click.prompt", side_effect=[*answers, "0"]),
            redirect_stdout(io.StringIO()) as out,
        ):
            self.assertIs(self.todo.prompt_execute_function(), False)
        return ran, out.getvalue()

    def test_a_list_absent_from_the_configuration_adds_no_entry(self):
        # Sans la liste, le menu n'a que [0] : « 1 » n'y est pas.
        self.todo.config_file.get_config = lambda key: None
        ran, out = self.answer(["1"])
        self.assertEqual(ran, [])
        self.assertEqual(out.count("Command not found !"), 1)

    def test_each_number_runs_the_entry_it_shows(self):
        # « 3 » n'est pas affiché ; « 01 », « 1 » entouré de blancs, « +1 »
        # et « ١ » (le chiffre un en écriture arabe) ne sont pas le numéro
        # affiché.
        answers = ["1", "2", "3", "01", " 1", "1 ", "+1", "١"]
        ran, out = self.answer(answers)
        self.assertEqual(ran, ["forged_one", "forged_two"])
        self.assertEqual(out.count("Command not found !"), 6)


class TestGitMenu(AnsweredMenu, unittest.TestCase):
    """Git repository : les dépôts, le manifeste, les forks, les branches
    et les pull requests, deux réglages, l'ajout d'un remote suivi des
    éléments de `git_from_makefile` sans groupe, puis le serveur local et
    l'arrêt du démon git, toujours les deux derniers."""

    ENTRIES = [
        {"prompt_description": "Forged one", "bash_command": "forged_one"},
        {"prompt_description": "Forged two", "bash_command": "forged_two"},
    ]
    # Les méthodes des entrées fixes, dans l'ordre du menu.
    FIXED = (
        "prompt_execute_git_repo",
        "_git_synchroniser_depot",
        "_git_regeler_depot",
        "_git_ajouter_depot",
        "_git_ajouter_existant",
        "_git_retirer_depot",
        "_git_fork_organisation",
        "_git_ajouter_amont",
        "_git_mettre_forks_a_jour",
        "_git_forks_orphelins",
        "_git_verifier_jeton",
        "_git_creer_branche",
        "_git_creer_branche_plusieurs",
        "_git_nettoyer_branches",
        "_git_lister_pull_requests",
        "_git_creer_pull_request",
        "_git_statut_mes_pull_requests",
        "_git_install_hooks",
        "_git_set_conflict_style",
        "_git_add_remote",
        "prompt_execute_git_local_server",
        "process_kill_git_daemon",
    )

    def answer(self, answers):
        """(configurations lancées, appels de chaque méthode de FIXED,
        texte affiché) quand Git reçoit `answers`, puis « 0 »."""
        from script.todo.todo import TODO

        ran = []

        def run(todo, instance, **options):
            ran.append(instance.get("bash_command"))

        with ExitStack() as stack:
            doubles = [
                stack.enter_context(
                    patch.object(TODO, name, return_value=False)
                )
                for name in self.FIXED
            ]
            for patcher in (
                patch.object(TODO, "execute_from_configuration", run),
                patch("click.prompt", side_effect=[*answers, "0"]),
            ):
                stack.enter_context(patcher)
            out = stack.enter_context(redirect_stdout(io.StringIO()))
            self.assertIs(self.todo.prompt_execute_git(), False)
        return ran, [d.call_count for d in doubles], out.getvalue()

    def test_each_number_runs_the_entry_it_shows(self):
        # « 25 » n'est pas affiché ; « 01 », « 1 » entouré de blancs, « +5 »,
        # « ١ » (le chiffre un en écriture arabe) et « 021 », qui écrit la
        # place du premier élément de todo.json, ne sont pas le numéro
        # affiché.
        answers = [str(n) for n in range(1, 26)]
        answers += ["01", " 1", "1 ", "+5", "١", "021"]
        ran, fixed, out = self.answer(answers)
        self.assertEqual(ran, ["forged_one", "forged_two"])
        self.assertEqual(fixed, [1] * len(self.FIXED))
        self.assertEqual(out.count("Command not found !"), 7)

    def test_an_element_that_names_a_method_runs_it(self):
        # Un élément de todo.json qui porte « method » lance cette méthode
        # de TODO, sans passer par execute_from_configuration ; sans
        # groupe, il suit « Add a remote », [20], dans Tools.
        self.todo.config_file.get_config = lambda key: [
            {"prompt_description": "Forged", "method": "_git_add_remote"}
        ]
        ran, fixed, _ = self.answer(["21"])
        self.assertEqual(ran, [])
        expected = [0] * len(self.FIXED)
        expected[self.FIXED.index("_git_add_remote")] = 1
        self.assertEqual(fixed, expected)

    def test_a_list_absent_from_the_configuration_adds_no_entry(self):
        # Sans la liste, le serveur local est [21] et l'arrêt du démon
        # [22] ; « 23 » n'est pas affiché.
        self.todo.config_file.get_config = lambda key: None
        ran, fixed, out = self.answer(["21", "22", "23"])
        self.assertEqual(ran, [])
        self.assertEqual(fixed, [0] * (len(self.FIXED) - 2) + [1, 1])
        self.assertEqual(out.count("Command not found !"), 1)


class TestClaudeConfigsMenu(AnsweredMenu, unittest.TestCase):
    """Claude configs : [3] déploie /todo_plan_max, puis
    /todo_add_command, chacune par `_setup_claude_command`, un double."""

    def test_three_deploys_plan_max_then_add_command(self):
        from script.todo.todo import TODO

        with (
            patch.object(TODO, "_setup_claude_command") as deploy,
            patch("click.prompt", side_effect=["3", "0"]),
            redirect_stdout(io.StringIO()),
        ):
            self.assertIs(self.todo._prompt_claude_configs(), False)
        self.assertEqual(
            deploy.call_args_list,
            [
                call(
                    "todo_plan_max",
                    "template_claude_commands_todo_plan_max.md",
                ),
                call(
                    "todo_add_command",
                    "template_claude_commands_todo_add_command.md",
                ),
            ],
        )


class TestInstallMenu(unittest.TestCase):
    """Install : le choix de ce qu'on installe, par sa touche, puis, pour
    une version d'Odoo, l'environnement et le type d'installation, et enfin
    la première installation du système et la suite. Rien ne part :
    PyCharm est tenu pour absent, aucune version n'est installée sur
    disque, rien ne manque au système, l'identité git n'est pas
    demandée, les versions d'Odoo sont inventées, aucun manifeste n'est
    gelé, HOME est temporaire, et chaque réponse vient d'une liste."""

    VERSIONS = (
        [
            {
                "odoo_version": "16.0",
                "erplibre_version": "odoo16.0_forged",
                "is_deprecated": True,
            },
            {"odoo_version": "17.0", "erplibre_version": "odoo17.0_forged"},
            {
                "odoo_version": "18.0",
                "erplibre_version": "odoo18.0_forged",
                "default": True,
            },
        ],
        ["odoo17.0", "odoo18.0"],
        "odoo18.0",
    )

    def setUp(self):
        from script.todo import todo_i18n
        from script.todo.todo import TODO

        saved = todo_i18n._current_lang
        self.addCleanup(setattr, todo_i18n, "_current_lang", saved)
        home = tempfile.TemporaryDirectory()
        self.addCleanup(home.cleanup)
        for patcher in (
            patch.dict(os.environ, {"HOME": home.name}),
            patch(
                "script.todo.todo.get_odoo_version",
                return_value=self.VERSIONS,
            ),
            patch(
                "script.todo.todo.subprocess.run",
                return_value=Mock(returncode=1),
            ),
            patch("script.todo.todo.gel_des_sources", return_value=None),
            patch.object(
                TODO, "_versions_installees_presentes", return_value=[]
            ),
            patch.object(TODO, "_systeme_manquant", return_value=[]),
            patch.object(TODO, "_proposer_identite_git"),
        ):
            patcher.start()
            self.addCleanup(patcher.stop)
        self.todo = TODO()

    def screen(self, lang, answers):
        """Ce qu'Install écrit en `lang`, réponses comprises, quand il
        reçoit `answers`."""
        from script.todo import todo_i18n

        todo_i18n.use_lang(lang)
        shown, answers = io.StringIO(), iter(answers)

        def typed(prompt=""):
            answer = next(answers)
            shown.write(f"{prompt}{answer}\n")
            return answer

        with patch("builtins.input", typed), redirect_stdout(shown):
            self.assertIn(self.todo.prompt_install(), (None, 0))
        return shown.getvalue()

    def test_each_key_runs_what_it_names(self):
        # « w » lance l'installation de toutes les versions ; « 1 », la
        # première version montrée, en développement, puis « 2 », avec ses
        # modules extra ; « 3 », en développement, puis « 0 », rien. La
        # question du système, « n », vient après le choix entier, puis la
        # suite, « 1 », interactive.
        from script.todo import todo

        for answers, command in (
            (["w", "n", "1"], "make install_odoo_all_version"),
            (
                ["1", "1", "2", "n", "1"],
                "EL_FREEZE=0 ./script/version/update_env_version.py"
                " --erplibre_version odoo18.0_forged --install_dev"
                " --with_extra",
            ),
            (["3", "1", "0"], None),
        ):
            with self.subTest(answers=answers):
                todo.subprocess.run.reset_mock()
                self.screen("en", answers)
                ran = [
                    call.args[0]
                    for call in todo.subprocess.run.call_args_list
                    if call.kwargs.get("shell")
                ]
                self.assertEqual(ran, [command] if command else [])

    def test_it_speaks_the_chosen_language(self):
        # En français, aucun texte d'Install ne reste en anglais : la
        # question de la première installation, la suite, les trois
        # installations par touche et l'état de chaque version.
        english = self.screen("en", ["w", "n", "1"])
        french = self.screen("fr", ["w", "n", "1"])
        for text in (
            "First system installation?",
            "Rest of the installation:",
            "[q] ERPLibre only, without Odoo",
            "[w] All Odoo versions",
            "[m] ERPLibre with the mobile home",
            "Odoo 18.0 - Installed - Current - Default",
            "Odoo 16.0 - Deprecated",
        ):
            with self.subTest(text=text):
                self.assertIn(text, english)
                self.assertNotIn(text, french)


class TestMainMenu(AnsweredMenu, unittest.TestCase):
    """Le menu principal, après le logo et « Opening TODO ... », la langue
    tenue pour choisie : chaque réponse vient d'une liste, et [0] quitte
    TODO."""

    def run_todo(self, *answers):
        """(ce que rend `run`, ce qu'il écrit) quand il reçoit `answers`."""
        shown = io.StringIO()
        with (
            patch("script.todo.todo.lang_is_configured", return_value=True),
            patch("click.prompt", side_effect=answers),
            redirect_stdout(shown),
        ):
            back = self.todo.run()
        return back, shown.getvalue()

    def test_quit_writes_nothing_after_its_answer(self):
        # [0] referme le menu sur la ligne vide qui suit toute réponse :
        # rien de la réponse ne s'écrit après elle.
        from script.todo.todo_i18n import t

        back, shown = self.run_todo("0")
        self.assertIsNone(back)
        intro = t("=> Enter your choice by number and press Enter!")
        self.assertTrue(shown.endswith(f"🤖 {intro}\n\n"), shown[-60:])

    def test_each_number_opens_the_menu_it_shows(self):
        # Chaque sous-menu est un double ; le menu se dessine une fois, et
        # « 9 », qu'il ne montre pas, n'est pas trouvé.
        from script.todo.todo import TODO
        from script.todo.todo_i18n import t

        names = (
            "prompt_execute",
            "prompt_install",
            "prompt_assistant",
            "prompt_healthcheck",
            "prompt_telemetry",
            "prompt_configuration",
        )
        opened = Mock()
        with ExitStack() as stack:
            for name in names:
                stack.enter_context(
                    patch.object(TODO, name, getattr(opened, name))
                )
            back, shown = self.run_todo("1", "2", "3", "4", "5", "6", "9", "0")
        self.assertIsNone(back)
        self.assertEqual([c[0] for c in opened.mock_calls], list(names))
        self.assertEqual(shown.count(t("Command not found !")), 1)

    def test_ctrl_c_at_its_question_ends_todo_without_a_word(self):
        # Ctrl+C ou Ctrl+D à la question du menu principal (l'Abort de
        # click) terminent TODO par SystemExit 0, sans ligne vide ; dans un
        # sous-menu, l'Abort remonte au-delà de `run`, que `__main__` ou le
        # worker rattrapent.
        import click

        from script.todo.todo import TODO
        from script.todo.todo_i18n import t

        shown = io.StringIO()
        with (
            patch("script.todo.todo.lang_is_configured", return_value=True),
            patch("click.prompt", side_effect=click.exceptions.Abort),
            redirect_stdout(shown),
            self.assertRaises(SystemExit) as ended,
        ):
            self.todo.run()
        self.assertEqual(ended.exception.code, 0)
        intro = t("=> Enter your choice by number and press Enter!")
        self.assertTrue(shown.getvalue().endswith(f"🤖 {intro}\n"))
        with (
            patch.object(
                TODO, "prompt_execute", side_effect=click.exceptions.Abort
            ),
            self.assertRaises(click.exceptions.Abort),
        ):
            self.run_todo("1")

    def test_its_zero_reads_quit(self):
        # [0] du menu principal quitte TODO : `fill_help_info` l'écrit
        # « 🚪 Quit », et une session web lit ce libellé pour [0].
        from script.todo.todo_i18n import t

        choices = [{"prompt_description": "Forged"}]
        text = self.todo.fill_help_info(choices, quits=True)
        self.assertTrue(text.endswith(f"[1] Forged\n[0] 🚪 {t('Quit')}\n"))


class TestMenuLabels(unittest.TestCase):
    """Tout menu tient son segment de fil d'Ariane de sa déclaration.

    Le navigateur ajoute au fil le `crumb` du menu qu'il ouvre, et celui
    d'une entrée qui en déclare un le temps de son action ; `_menu_header`
    écrit ce fil et en fait la clé de télémétrie. Un écran dessiné hors de
    là s'afficherait sous le fil de son parent, avec sa clé.

    Les écrans se trouvent par ce qu'ils APPELLENT — `navigate`,
    `fill_help_info` ou `_menu_header` — dans tout script/todo/*.py, et non
    par la table d'un menu : un écran ouvert depuis ailleurs, ou défini
    dans un mixin, comme le sous-menu VPN, serait manqué. Chacun est un
    menu déclaré avec son segment, ou l'un des menus déclarés sans segment
    que nomme `MENUS_SANS_SEGMENT`. Une action qui pose une question passe
    par le port (`ui.choose`), qui n'écrit pas d'en-tête : elle n'est pas
    un écran. Le segment d'une entrée (`Entry.crumb`) que le navigateur
    sait poser, la garde le refuse : aucune entrée n'en déclare, un écran
    tient le sien de son `Menu`.
    """

    # Les menus déclarés sans segment : chacun s'affiche sous le fil du
    # menu qui l'ouvre, sans clé de télémétrie à lui, et l'arbre fait une
    # feuille de l'entrée qui l'ouvre. La liste ne fait que rétrécir : un
    # menu neuf déclare son `crumb`.
    MENUS_SANS_SEGMENT = {
        "drop_database",
        "prompt_execute_mail",
        "prompt_mail_accounts",
        "prompt_mail_cache",
    }
    # Le segment de chaque menu déclaré, le dernier de sa clé de
    # télémétrie : un segment renommé change la clé, et les compteurs
    # d'avant ne s'y ajoutent plus.
    SEGMENTS = {
        "prompt_telemetry": "Navigation telemetry",
        "prompt_configuration": "Configuration",
        "prompt_healthcheck": "Healthcheck",
        "_healthcheck_one_check": "One check",
        "prompt_execute": "Execute",
        "prompt_execute_code": "Code",
        "debug_ide": "Debug",
        "prompt_execute_config": "Config",
        "generate_config_from_preconfiguration": (
            "Generate from pre-configuration"
        ),
        "prompt_execute_process": "Process",
        "prompt_execute_test": "Test",
        "prompt_execute_module_analysis": "Analyse module",
        "prompt_execute_python": "Python",
        "prompt_execute_update": "Update",
        "prompt_execute_instance": "Run",
        "prompt_execute_database": "Database",
        "drop_database": None,
        "prompt_execute_analyse": "Analyse",
        "prompt_execute_transform": "Transform data",
        "prompt_execute_doc": "Doc",
        "prompt_execute_git": "Git repository",
        "prompt_execute_git_repo": "Repo",
        "_git_repo_gestes": "Conflict queue",
        "prompt_execute_shell": "Shell",
        "prompt_execute_git_local_server": "Git local server",
        "_prompt_git_server_local": "Actions",
        "_prompt_git_server_production": "Actions",
        "prompt_execute_gpt_code": "GPT code",
        "_prompt_claude_configs": "Claude configs",
        "_claude_reglages_depot": "Repository settings",
        "prompt_execute_claude_plugins": "Plugins",
        "prompt_execute_rtk": "RTK",
        "prompt_claude_sessions": "Claude Code",
        "prompt_execute_function": "Automation",
        "prompt_execute_deploy": "Deploy",
        "prompt_execute_deploy_ssh": "SSH",
        "prompt_execute_network": "Network",
        "prompt_execute_security": "Security",
        "prompt_execute_seal": "PAdES seal",
        "prompt_execute_qemu": "QEMU/KVM",
        "prompt_execute_qemu_cache": "QEMU cache",
        "_cache_service": "Service",
        "_cache_exceptions": "Exceptions",
        "_cache_miroir_git": "Git mirrors",
        "_cache_age": "Age and cleanup",
        "_cache_tests": "Tests",
        "_cache_journaux": "Logs",
        "_cache_nettoyage_auto": "Automatic cleanup",
        "prompt_execute_container": "Docker / Podman",
        "_container_service": "Service",
        "_container_compose": "Compose",
        "_container_erplibre": "ERPLibre container",
        "prompt_execute_system": "System",
        "_system_conteneurs": "Containers",
        "prompt_execute_proxmox": "Proxmox VE",
        "prompt_execute_vpn": "VPN",
        "prompt_execute_longtest": "Long test",
        "prompt_install": "Install",
        "prompt_install_update": "Update",
        "prompt_assistant": "Assistant",
        "prompt_assistant_llm": "LLM",
        "_llm_servers": "Servers",
        "_llm_search": "Search",
        "_llm_search_remote": "Over SSH",
        "prompt_execute_sms": "Gateway",
        "prompt_execute_modem": "Modem",
        "_modem_state_menu": "State",
        "_modem_calls_menu": "Calls",
        "_modem_sms_menu": "SMS",
        "_modem_answering_menu": "Answering machine",
        "_modem_audio_menu": "Sound",
        "_modem_voip_menu": "VoIP",
        "_modem_service_menu": "Service",
        "prompt_execute_mail": None,
        "prompt_mail_accounts": None,
        "prompt_mail_cache": None,
        "run": "TODO",
    }

    @classmethod
    def setUpClass(cls):
        from script.todo.todo_telemetry import _declared_menus

        cls.menus = _declared_menus(TODO_DIR)
        # {action: segment} des entrées qui déclarent le leur.
        cls.ecrans = {
            item["action"]: item["crumb"]
            for menu in cls.menus.values()
            for item in menu["entries"]
            if item.get("crumb")
        }

    @staticmethod
    def _menus_par_fichier():
        """(fichier, méthode) de toute méthode qui dessine un écran, dans
        tout script/todo/*.py.

        Une méthode dessine un écran quand elle appelle `navigate`, qui
        ouvre un menu déclaré, ou `fill_help_info` ou `_menu_header`, qui
        écrivent l'en-tête. Les deux fonctions elles-mêmes sortent."""
        trouves = set()
        for chemin in sorted(TODO_DIR.glob("*.py")):
            arbre = ast.parse(chemin.read_text(encoding="utf-8"))
            for noeud in ast.walk(arbre):
                if not isinstance(noeud, ast.FunctionDef):
                    continue
                appels = {
                    c.func.attr
                    for c in ast.walk(noeud)
                    if isinstance(c, ast.Call)
                    and isinstance(c.func, ast.Attribute)
                } | {
                    c.func.id
                    for c in ast.walk(noeud)
                    if isinstance(c, ast.Call) and isinstance(c.func, ast.Name)
                }
                if not {"fill_help_info", "_menu_header", "navigate"} & appels:
                    continue
                if noeud.name in ("fill_help_info", "_menu_header"):
                    continue
                trouves.add((chemin.name, noeud.name))
        return trouves

    @classmethod
    def _menus_du_paquet(cls):
        """Les noms de méthode de `_menus_par_fichier`."""
        return {nom for _, nom in cls._menus_par_fichier()}

    def test_the_package_menus_were_found(self):
        """Le détecteur voit bien des menus : sinon tout passerait."""
        menus = self._menus_du_paquet()
        self.assertIn("prompt_execute_qemu", menus)
        self.assertIn("prompt_execute_vpn", menus)
        self.assertGreater(len(menus), 20)

    def test_no_screen_forgets_its_crumb(self):
        """Chaque écran est un menu déclaré avec son segment, ou l'un des
        MENUS_SANS_SEGMENT."""
        avec_segment = {n for n, m in self.menus.items() if m["crumb"]}
        missing = (
            self._menus_du_paquet() - avec_segment - self.MENUS_SANS_SEGMENT
        )
        self.assertEqual(missing, set(), "écrans sans segment déclaré")

    def test_no_new_menu_goes_without_a_crumb(self):
        """Un menu déclaré sans segment est l'un des MENUS_SANS_SEGMENT, où
        qu'il soit ouvert : la liste refuse un nom de plus, et un nom qui
        a désormais son segment."""
        sans = {n for n, m in self.menus.items() if m["crumb"] is None}
        self.assertEqual(
            sorted(sans - self.MENUS_SANS_SEGMENT),
            [],
            "donner son segment au menu neuf : Menu(name, crumb, …)",
        )
        self.assertEqual(
            sorted(self.MENUS_SANS_SEGMENT - sans),
            [],
            "ces menus ont leur segment : les retirer de MENUS_SANS_SEGMENT",
        )

    def test_each_declared_menu_keeps_its_crumb(self):
        """Un menu du registre garde son segment, le dernier de sa clé de
        télémétrie, et aucune entrée ne déclare le sien : le navigateur
        empilerait les deux sur un menu déclaré, et l'en-tête s'écarterait
        du chemin de l'arbre, qui ne garde que celui du menu."""
        self.assertEqual(
            {name: self.menus[name]["crumb"] for name in self.SEGMENTS},
            self.SEGMENTS,
        )
        self.assertEqual(self.ecrans, {}, "déclarer le Menu de ces écrans")

    def test_no_second_list_repeats_the_crumbs(self):
        """Les segments ne s'écrivent qu'au registre : un dict de
        script/todo/ qui en répète plusieurs, en clés ou en valeurs, serait
        une seconde liste, que rien ne garderait d'accord avec les
        déclarations."""
        segments = {menu["crumb"] for menu in self.menus.values()} - {None}
        copies = []
        for chemin in sorted(TODO_DIR.rglob("*.py")):
            arbre = ast.parse(chemin.read_text(encoding="utf-8"))
            for noeud in ast.walk(arbre):
                if not isinstance(noeud, ast.Dict):
                    continue
                # Une clé dont la valeur est un dict est une entrée de la
                # table des traductions, qui traduit chaque libellé.
                cles = [
                    k
                    for k, v in zip(noeud.keys, noeud.values)
                    if not isinstance(v, ast.Dict)
                ]
                valeurs = {
                    c.value
                    for c in [*cles, *noeud.values]
                    if isinstance(c, ast.Constant)
                }
                if len(valeurs & segments) >= 3:
                    copies.append(f"{chemin.name}:{noeud.lineno}")
        self.assertEqual(copies, [])


if __name__ == "__main__":
    unittest.main()
