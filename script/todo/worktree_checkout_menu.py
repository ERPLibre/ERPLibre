#!/usr/bin/env python3
# © 2021-2026 TechnoLibre (http://www.technolibre.ca)
# License AGPL-3.0 or later (http://www.gnu.org/licenses/agpl)
"""Répertoire git › Checkouts de travail : un ERPLibre par migration.

Ce fichier pose les questions ; le travail se fait dans
script/git/worktree_checkout.py, qui répond aussi seul en ligne de commande.
L'emplacement et la source des objets git se règlent dans TODO ›
Configuration.

Retirer un checkout de travail ne touche ni à ses bases ni à leur
filestore, et refuse un checkout dont une migration tient le verrou.

Mixin de la classe TODO : ses méthodes vivent sur la même instance que
celles des autres fichiers, elles s'appellent donc par « self. ».
"""

import os
import subprocess
import sys

new_path = os.path.normpath(
    os.path.join(os.path.dirname(__file__), "..", "..")
)
sys.path.append(new_path)

from script.git import worktree_checkout as wt  # noqa: E402
from script.todo.container_runtime import lire_selection  # noqa: E402
from script.todo.todo_i18n import t  # noqa: E402


class WorktreeCheckoutMenuMixin:
    def _wt_checkout_lister(self):
        """Affiche les checkouts de travail ; 🔒 marque une migration en
        cours. Rend la liste."""
        lst = wt.list_worktrees()
        print(f"🧳 {t('Working checkouts')}")
        if not lst:
            print(f"  {t('None yet.')}")
        for rang, ckt in enumerate(lst, 1):
            verrou = "🔒" if ckt["busy"] else "  "
            print(
                f"  [{rang}] {verrou} {ckt['name']}  {ckt['path']}"
                f"  [{', '.join(ckt['versions']) or '-'}]"
                f"  venv={ckt['venv']}"
            )
        return lst

    def _wt_checkout_choisir(self):
        lst = self._wt_checkout_lister()
        if not lst:
            return None
        rang = input(t("Number (Enter to cancel): ")).strip()
        if rang.isdigit() and 1 <= int(rang) <= len(lst):
            return lst[int(rang) - 1]
        return None

    def _wt_checkout_venv(self):
        reponse = (
            input(
                f"{t('Odoo venvs: Enter = link those of the main checkout, c = create its own')} : "
            )
            .strip()
            .lower()
        )
        return "create" if reponse == "c" else "link"

    def _wt_checkout_creer(self):
        """Crée un checkout de travail, sans version d'Odoo : la migration
        les ajoute à la demande. Rend son chemin, ou None."""
        nom = input(t("Name of the working checkout (Enter to cancel): "))
        nom = nom.strip()
        if not nom:
            return None
        try:
            chemin = wt.create(nom, venv=self._wt_checkout_venv())
        except wt.Refused as exc:
            print(f"⛔ {exc.args[0]}")
            return None
        except subprocess.CalledProcessError as exc:
            print(f"❌ {exc}")
            return None
        print(f"✅ {t('Working checkout created:')} {chemin}")
        print(f"   cd {chemin} && ./todo.sh migration")
        return chemin

    def _wt_checkout_ajouter_version(self):
        """Synchronise une version d'Odoo de plus dans un checkout choisi,
        avec son venv lié ou créé."""
        ckt = self._wt_checkout_choisir()
        if not ckt:
            return None
        version = input(t("Odoo version to add, e.g. 18: ")).strip()
        if not version:
            return None
        venv = self._wt_checkout_venv()
        argv = [
            os.path.join(new_path, ".venv.erplibre", "bin", "python"),
            os.path.join(new_path, "script", "git", "worktree_checkout.py"),
            "add-version",
            version,
            "--venv",
            venv,
        ]
        return subprocess.call(argv, cwd=ckt["path"])

    def _wt_checkout_choisir_plusieurs(self):
        """Les checkouts désignés par « 1 3 », « 1,3 », « 2-5 » ou « a »
        (tous) ; [] si la saisie est vide. Une saisie fautive est redemandée
        plutôt que réduite à la partie lisible : la suite efface."""
        lst = self._wt_checkout_lister()
        if not lst:
            return []
        while True:
            saisie = input(
                t("Numbers (1 3, 2-5, a = all; Enter to cancel): ")
            ).strip()
            if not saisie:
                return []
            if saisie.lower() == "a":
                saisie = "all"
            rangs = lire_selection(saisie, len(lst))
            if rangs is not None:
                return [lst[rang] for rang in rangs]
            print(f"⚠ {t('Invalid selection:')} {saisie}")

    def _wt_checkout_retirer(self):
        """Retire un ou plusieurs checkouts de travail après UN oui ; leurs
        bases restent. Un checkout qu'une migration tient est refusé seul,
        les autres partent. Rend les chemins retirés."""
        lst = self._wt_checkout_choisir_plusieurs()
        if not lst:
            return []
        for ckt in lst:
            print(f"  🗑  {ckt['path']}")
        reponse = input(
            f"{t('Remove these working checkouts?')} ({len(lst)})"
            f" {t('Their databases stay.')} (y/N) : "
        )
        if reponse.strip().lower() not in ("y", "o", "yes", "oui"):
            return []
        retires = []
        for ckt in lst:
            try:
                wt.remove(ckt["path"])
            except (wt.Refused, subprocess.CalledProcessError) as exc:
                print(f"⛔ {exc}")
                continue
            print(f"✅ {t('Working checkout removed:')} {ckt['path']}")
            retires.append(ckt["path"])
        return retires

    def _wt_checkout_miroir(self):
        """Crée ou met à jour le miroir dédié ; le choisir comme source des
        objets git se fait dans TODO › Configuration."""
        chemin = os.path.expanduser(wt.prefs()["mirror"])
        print(
            f"🪞 {t('Dedicated mirror')} : {chemin}\n"
            f"   {t('It holds every repository once, about 10 GB, and only fetches.')}"
        )
        reponse = input(f"{t('Create or update it?')} (y/N) : ")
        if reponse.strip().lower() not in ("y", "o", "yes", "oui"):
            return None
        try:
            return wt.mirror(chemin=chemin)
        except subprocess.CalledProcessError as exc:
            print(f"❌ {exc}")
            return None
