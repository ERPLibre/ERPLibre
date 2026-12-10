#!/usr/bin/env python3
# © 2026 TechnoLibre (http://www.technolibre.ca)
# License AGPL-3.0 or later (http://www.gnu.org/licenses/agpl)
"""Les menus génériques des outils externes, pilotés par leurs fiches.

Une fiche (external_tools_spec.Outil) sans menu sur mesure s'ouvre sur le
menu de son genre (MENUS_PAR_GENRE) :

- « cli » : _ext_menu_cli — installer ou choisir le mode, analyser, lister
  les rapports, version, effacer ;
- « service » : _ext_compose_menu (external_tools_menu.py), le menu des
  services compose ;
- « cli+service » : _ext_menu_cli_service — la ligne de commande, plus
  l'interface web déployée par compose.

Chaque action lit la fiche : l'installation passe par un installateur par
type de mode, l'analyse par la cible, les options, le scénario, le
navigateur, puis la garde des outils intrusifs, appelée juste avant le
lancement pour qu'aucun rejeu (télémétrie, todo.json) ne la contourne. Les
commandes viennent de external_tools_moteur.py, sans une question ; ce
fichier les affiche, demande, puis les lance.

Mixin de la classe TODO : ses méthodes vivent sur la même instance que celles
des autres fichiers, elles s'appellent donc par « self. » sans rien importer.
"""

import os
import platform
import shlex
import shutil
import sys
import tarfile
import zipfile

import click

from script.todo import external_tools as et
from script.todo import external_tools_moteur as mo
from script.todo import todo_install, todo_journal
from script.todo.external_tools_spec import (
    CODE_DUREE_MAX,
    MENUS_PAR_GENRE,
    TYPES_CONTENEUR,
    Ailleurs,
    duree_secondes,
    valider_option,
)
from script.todo.system_menu import octets
from script.todo.todo_i18n import get_lang, t

# Le nom de chaque type de mode, clé de todo_i18n.
LIBELLES_TYPE = {
    "paquet": "system package",
    "binaire": "static binary, checked by sha256",
    "venv": "Python virtual environment",
    "npm": "local npm",
    "git": "sources (git clone)",
    "gem": "Ruby gems in a private GEM_HOME",
    "conteneur": "container",
    "image_locale": "image built here",
}

# Ce que chaque type de mode touche, dit avant le choix.
EFFETS_TYPE = {
    "paquet": "sudo, the distribution's version",
    "binaire": "a pinned release checked by sha256, in its private folder",
    "venv": "a Python environment in its private folder, no sudo",
    "npm": "an npm project in its private folder, nothing global",
    "git": "a shallow clone of a pinned reference, in its private folder",
    "gem": "Ruby gems in its private folder, nothing global",
    "conteneur": "the published image, pinned",
    "image_locale": "an image built here from its versioned Dockerfile",
    "perso": "steps of its own, each shown before it runs, in its private"
    " folder",
}

# Le message de chaque refus de valider_option.
REFUS_OPTION = {
    "nombre": "Not a number:",
    "petit": "Too small:",
    "grand": "Above the cap:",
    "duree": "Not a duration (e.g. 30s, 5m, 1h):",
    "choix": "Not one of the choices:",
    "texte": "Unsupported character:",
    "tiret": "Cannot start with '-' (read as an option of the tool):",
    "bool": "Answer y or n:",
}

# Les rapports listés par « Rapports ».
RAPPORTS_LISTES = 10


def _version_texte(version):
    """(1, 2, 3) -> « 1.2.3 » ; « ? » sans version."""
    return ".".join(map(str, version)) if version else "?"


class ExternalToolsGenericMenuMixin:
    """Les menus génériques des outils externes.

    Voir l'en-tête du fichier pour la frontière de ce mixin.
    """

    def _ext_outil(self, cle):
        """Ouvre le menu de l'outil : le sien s'il en a un, sinon celui de
        son genre, qui reçoit la clé."""
        fiche = mo.outil(cle)
        if fiche.menu:
            return getattr(self, fiche.menu)()
        return getattr(self, MENUS_PAR_GENRE[fiche.genre])(cle=cle)

    @staticmethod
    def _ext_libelle_fil(cle):
        """Le libellé de l'outil `cle` pour le fil d'Ariane, ou None."""
        fiche = et.registre().get(cle)
        return fiche.libelle if fiche else None

    def _ext_menu_cli(self, cle):
        choices = [
            {"section": t("Installation")},
            {"prompt_description": t("Install / choose the mode")},
            {"section": t("Analysis")},
            {"prompt_description": t("Run an analysis - report in reports/")},
            {"prompt_description": t("Reports - the latest ones")},
            {"section": t("Information")},
            {"prompt_description": t("Version and current mode")},
            {"section": t("Removal")},
            {
                "prompt_description": t(
                    "Delete data - image, local installation, reports"
                )
            },
        ]
        help_info = self.fill_help_info(choices)
        while True:
            print(self._ext_resume_cli(cle))
            status = click.prompt(help_info)
            print()
            if status == "0":
                return False
            elif status == "1":
                self._ext_installer(cle=cle)
            elif status == "2":
                self._ext_cli_analyser(cle=cle)
            elif status == "3":
                self._ext_rapports(cle=cle)
            elif status == "4":
                self._ext_version(cle=cle)
            elif status == "5":
                self._ext_supprimer_donnees(cle=cle)
            else:
                print(t("Command not found !"))

    def _ext_menu_cli_service(self, cle):
        choices = [
            {"section": t("Installation")},
            {"prompt_description": t("Install / choose the mode")},
            {"section": t("Analysis")},
            {"prompt_description": t("Run an analysis - report in reports/")},
            {"prompt_description": t("Reports - the latest ones")},
            {"section": t("Web interface")},
            {
                "prompt_description": t(
                    "Web interface - deploy / redeploy (interface, ports)"
                )
            },
            {"prompt_description": t("Web interface - start")},
            {"prompt_description": t("Web interface - stop")},
            {"prompt_description": t("Web interface - open in the browser")},
            {"prompt_description": t("Web interface - status and logs")},
            {
                "prompt_description": t(
                    "Web interface - remove the containers, keep the data"
                )
            },
            {"section": t("Information")},
            {"prompt_description": t("Version and current mode")},
            {"section": t("Removal")},
            {
                "prompt_description": t(
                    "Delete data - image, local installation, configuration,"
                    " reports"
                )
            },
        ]
        help_info = self.fill_help_info(choices)
        while True:
            print(self._ext_resume_cli(cle))
            status = click.prompt(help_info)
            print()
            if status == "0":
                return False
            elif status == "1":
                self._ext_installer(cle=cle)
            elif status == "2":
                self._ext_cli_analyser(cle=cle)
            elif status == "3":
                self._ext_rapports(cle=cle)
            elif status == "4":
                self._ext_deployer(cle=cle)
            elif status == "5":
                self._ext_demarrer(cle=cle)
            elif status == "6":
                self._ext_arreter(cle=cle)
            elif status == "7":
                self._ext_ouvrir(cle=cle)
            elif status == "8":
                self._ext_etat(cle=cle)
            elif status == "9":
                self._ext_retirer(cle=cle)
            elif status == "10":
                self._ext_version(cle=cle)
            elif status == "11":
                self._ext_supprimer_donnees(cle=cle)
            else:
                print(t("Command not found !"))

    # ------------------------------------------------------------------
    # Les petits outils

    def _ext_libelle_mode(self, mode):
        """Le nom affiché d'un mode : son libellé s'il en porte un."""
        if mode.TYPE == "perso":
            return self._ext_tr(mode.libelle)
        return t(LIBELLES_TYPE[mode.TYPE])

    def _ext_resume_cli(self, cle):
        """Une ligne d'état pour l'en-tête d'un menu générique."""
        fiche = mo.outil(cle)
        nom = et.mode_retenu(cle)
        mode = mo.mode_par_nom(fiche, nom) if nom else None
        etat = self._ext_libelle_mode(mode) if mode else t("none chosen")
        ligne = f"\n{fiche.libelle} : {t('Current mode:')} {etat}"
        if fiche.intrusif:
            ligne += f" — ⚠ {t('intrusive: authorised targets only')}"
        return ligne

    def _ext_lancer_etapes(self, etapes):
        """Lance chaque (commande, variables, répertoire) ; s'arrête au
        premier échec. Rend True si toutes ont réussi."""
        for cmd, env, cwd in etapes:
            if self._ext_lancer(list(cmd), env=env or None, cwd=cwd) != 0:
                print(f"❌ {t('The installation failed.')}")
                return False
        return True

    # ------------------------------------------------------------------
    # L'installation

    def _ext_etat_mode(self, fiche, mode, moteur):
        """(utilisable, description) du mode, sans rien installer."""
        if mode.TYPE in TYPES_CONTENEUR:
            if moteur is None:
                return False, t("no container engine answers")
            image = mo.image_du_mode(fiche, mode)
            if et.image_presente(moteur, image):
                return True, f"{moteur['moteur']} — {image}"
            if mode.TYPE == "image_locale":
                attente = t("image built on first use")
            else:
                attente = t("image pulled on first use")
            return True, f"{moteur['moteur']} — {attente}"
        if mode.TYPE == "binaire" and not mo.arch_binaire(mode):
            return False, t("no published build for this architecture")
        chemin = mo.executable(fiche.cle, mode)
        if not chemin:
            if mode.TYPE == "paquet":
                return False, t("absent")
            return False, t("not installed yet")
        version = mo.version_locale(fiche, chemin)
        if not mo.version_suffisante(fiche, version):
            minimum = _version_texte(fiche.version.minimum)
            return (
                False,
                f"{chemin} {_version_texte(version)} — "
                + t("{min} or later is needed").format(min=minimum),
            )
        detail = mo.version_declaree(fiche, mode) or _version_texte(version)
        return True, f"{chemin} {detail}"

    @staticmethod
    def _ext_effet_mode(cle, mode):
        """Ce que le mode touche, dit avant le choix ; « » pour un mode
        Perso sans étape, qui n'installe rien."""
        if mode.TYPE == "perso" and not mode.commandes(et.chemin_prive(cle)):
            return ""
        return t(EFFETS_TYPE[mode.TYPE]) if mode.TYPE in EFFETS_TYPE else ""

    def _ext_installer(self, cle):
        """Le mode, choisi parmi ceux de la fiche, puis son installation ;
        il n'est retenu que si l'installation a abouti."""
        fiche = mo.outil(cle)
        moteur = self._ext_fiche_silencieuse(cle)
        actuel = et.mode_retenu(cle)
        if fiche.note:
            print(f"ℹ {self._ext_tr(fiche.note)}")
        libelles = []
        for mode in fiche.modes:
            ok, detail = self._ext_etat_mode(fiche, mode, moteur)
            marque = " ◀" if mode.nom == actuel else ""
            effet = self._ext_effet_mode(cle, mode)
            libelles.append(
                f"{self._ext_libelle_mode(mode)}"
                f"{f' ({effet})' if effet else ''} —"
                f" {'✅' if ok else '·'} {detail}{marque}"
            )
        noms = [m.nom for m in fiche.modes]
        defaut = noms.index(actuel) + 1 if actuel in noms else 1
        rang = self._container_choix_numerote(
            t("Mode:"), libelles, defaut=str(defaut)
        )
        if rang is None:
            return False
        mode = fiche.modes[rang]
        if not self._ext_installer_mode(fiche, mode):
            return False
        et.retenir(cle, mode=mode.nom)
        print(f"✅ {t('Mode remembered:')} {self._ext_libelle_mode(mode)}")
        return True

    def _ext_installer_mode(self, fiche, mode):
        """L'installateur du type du mode ; rend True s'il a abouti."""
        return getattr(self, f"_ext_installer_{mode.TYPE}")(fiche, mode)

    def _ext_installe(self, fiche, mode):
        """Dit le programme installé, et rend True ; ou dit qu'il manque."""
        chemin = mo.executable(fiche.cle, mode)
        if not chemin:
            print(
                "❌ "
                + t("{outil} is missing after the installation.").format(
                    outil=fiche.libelle
                )
            )
            return False
        version = mo.version_locale(fiche, chemin)
        if not mo.version_suffisante(fiche, version):
            print(
                f"⚠ {chemin} {_version_texte(version)} — "
                + t("{min} or later is needed").format(
                    min=_version_texte(fiche.version.minimum)
                )
            )
            return False
        print(f"✅ {chemin} {mo.version_declaree(fiche, mode)}".rstrip())
        return True

    def _ext_installer_paquet(self, fiche, mode):
        chemin = mo.executable(fiche.cle, mode)
        version = mo.version_locale(fiche, chemin)
        if chemin and mo.version_suffisante(fiche, version):
            print(f"✅ {chemin} {_version_texte(version)}")
            return True
        if sys.platform == "darwin":
            if mode.darwin:
                print(f"macOS : {mode.darwin}")
            else:
                print(t("No package for macOS: choose another mode."))
            return False
        famille = todo_install.family()
        resolu = mo.paquets_mode(mode, famille)
        if resolu is None or not resolu[0]:
            print(
                "⚠ "
                + t(
                    "This distribution does not package {outil}: choose"
                    " another mode."
                ).format(outil=fiche.libelle)
            )
            return False
        note = mode.notes.get(famille)
        if note:
            print(f"ℹ {self._ext_tr(note)}")
        code = todo_install.ask_and_install(
            self.execute,
            todo_install.install_steps(resolu[0], famille=famille),
            t("Install the package of {outil}? (y/N): ").format(
                outil=fiche.libelle
            ),
            self._is_yes,
        )
        if code is None:
            return False
        if code:
            self._ext_echec_paquet(code, famille)
            return False
        return self._ext_installe(fiche, mode)

    def _ext_installer_binaire(self, fiche, mode):
        """Télécharge l'archive, la vérifie contre la somme de la fiche, puis
        pose le binaire ; une somme qui diffère efface tout."""
        arch = mo.arch_binaire(mode)
        if not arch:
            print(
                "❌ "
                + t(
                    "No published build for this architecture: {arch}."
                ).format(arch=platform.machine())
            )
            return False
        url = mo.url_binaire(mode, arch)
        bin_ = et.creer_dossier_prive(mo.dossier(fiche.cle, "bin"))
        print(f"  {t('Download:')} {url}")
        print(f"  sha256 : {mode.sha256[arch]}")
        if not self._ext_oui(t("Download it now? (Y/n): "), True):
            return False
        archive = os.path.join(bin_, ".telechargement")
        try:
            mo.telecharger(url, archive)
        except (OSError, ValueError) as err:
            print(f"❌ {t('The download failed:')} {err}")
            et.effacer(archive)
            et.effacer(archive + ".part")
            return False
        try:
            somme = mo.somme_sha256(archive)
            if somme != mode.sha256[arch]:
                print(f"❌ {t('Checksum mismatch: the file is deleted.')}")
                print(f"  {t('expected')} {mode.sha256[arch]}")
                print(f"  {t('received')} {somme}")
                return False
            mo.poser_binaire(
                archive, mode, arch, os.path.join(bin_, mode.executable)
            )
        except (KeyError, OSError, tarfile.TarError, zipfile.BadZipFile) as e:
            print(f"❌ {t('The binary could not be extracted:')} {e}")
            return False
        finally:
            et.effacer(archive)
        mo.noter_version_binaire(fiche.cle, mode.version)
        return self._ext_installe(fiche, mode)

    def _ext_installer_venv(self, fiche, mode):
        """Le venv par uv s'il est là, sinon par le Python le plus récent
        du PATH dans les bornes du mode, sinon par mise ; un Python hors
        des bornes se dit."""
        bornes = self._ext_bornes(mode.python_min, mode.python_max)
        choix, valeur = mo.choix_python(
            mode,
            mo.interpretes_python(),
            shutil.which("uv"),
            shutil.which("mise"),
        )
        if choix is None:
            print(
                "❌ "
                + t(
                    "Python {min} is needed; the newest here is {version}."
                ).format(min=bornes, version=_version_texte(valeur))
            )
            print(
                "  "
                + t(
                    "Install a suitable Python, or uv or mise (they provide"
                    " one under your account), or choose the container mode."
                )
            )
            return False
        if choix == "uv":
            print(
                "ℹ "
                + t(
                    "uv creates the environment; it may download Python"
                    " {min} under your account."
                ).format(min=bornes)
            )
        elif choix == "mise":
            print(
                "⚠ "
                + t(
                    "No Python {min} on the PATH: mise exec {spec} will"
                    " install it under your account."
                ).format(min=bornes, spec=mo.python_mise(mode))
            )
            if not self._ext_oui(t("Use mise? (Y/n): "), True):
                return False
        et.creer_dossier_prive(et.chemin_prive(fiche.cle))
        etapes = [
            (cmd, None, None)
            for cmd in mo.commandes_venv(fiche.cle, mode, choix, valeur)
        ]
        return self._ext_lancer_etapes(etapes) and self._ext_installe(
            fiche, mode
        )

    @staticmethod
    def _ext_bornes(minimum, maximum=None):
        """« 3.12 or later », ou « 3.12 to before 3.15 » avec un maximum."""
        if maximum:
            return t("{min} to before {max}").format(
                min=_version_texte(minimum), max=_version_texte(maximum)
            )
        return t("{min} or later").format(min=_version_texte(minimum))

    def _ext_choix_node(self, fiche, node_min, node_max=None):
        """« systeme », « mise » (accepté), ou None, dit."""
        bornes = self._ext_bornes(node_min, node_max)
        node = et.version_node()
        choix = mo.choix_node(
            node_min,
            node,
            bool(shutil.which("npm")),
            bool(shutil.which("mise")),
            node_max,
        )
        if choix == "systeme":
            print(f"  Node {_version_texte(node)} : {bornes} ✅")
            return choix
        if choix == "mise":
            print(
                "⚠ "
                + t(
                    "Node {min} is missing here: mise exec {spec} will"
                    " install it under your account."
                ).format(min=bornes, spec=mo.mise_node(node_min))
            )
            return (
                choix if self._ext_oui(t("Use mise? (Y/n): "), True) else None
            )
        conteneur = any(m.TYPE in TYPES_CONTENEUR for m in fiche.modes)
        if conteneur and self._ext_fiche_silencieuse(fiche.cle) is not None:
            print(
                t(
                    "Node does not fit and mise is missing: choose the"
                    " container mode, an engine answers here."
                )
            )
        else:
            print(
                t(
                    "Install Node.js {min} (with npm), or mise, or Docker or"
                    " Podman."
                ).format(min=bornes)
            )
        return None

    def _ext_installer_npm(self, fiche, mode):
        """Le projet npm isolé ; aucun navigateur n'est téléchargé."""
        choix = self._ext_choix_node(fiche, mode.node_min, mode.node_max)
        if not choix:
            return False
        base = et.creer_dossier_prive(mo.dossier_mode(fiche.cle, mode))
        if mode.npmrc:
            with open(
                os.path.join(base, ".npmrc"), "w", encoding="utf-8"
            ) as fichier:
                fichier.write(mode.npmrc)
        if self._ext_lancer(
            mo.commande_npm(fiche.cle, mode, choix),
            env=mo.environnement_mode(fiche.cle, mode),
            cwd=base,
        ):
            print(f"❌ {t('npm install failed.')}")
            return False
        et.retenir(fiche.cle, node=choix)
        return self._ext_installe(fiche, mode)

    def _ext_installer_git(self, fiche, mode):
        if not shutil.which("git"):
            print(f"❌ {t('git is missing.')}")
            return False
        choix = None
        if mode.node_min:
            choix = self._ext_choix_node(fiche, mode.node_min, mode.node_max)
            if not choix:
                return False
        et.creer_dossier_prive(et.chemin_prive(fiche.cle))
        env = mo.environnement_mode(fiche.cle, mode)
        etapes = [
            (cmd, env, cwd)
            for cmd, cwd in mo.commandes_git(fiche.cle, mode, choix)
        ]
        if not self._ext_lancer_etapes(etapes):
            return False
        if choix:
            et.retenir(fiche.cle, node=choix)
        return self._ext_installe(fiche, mode)

    def _ext_installer_gem(self, fiche, mode):
        if not shutil.which("gem"):
            print(f"❌ {t('Ruby (gem) is missing: install Ruby first.')}")
            return False
        et.creer_dossier_prive(mo.dossier_mode(fiche.cle, mode))
        env = mo.environnement_mode(fiche.cle, mode)
        etapes = [(c, env, None) for c in mo.commandes_gem(fiche.cle, mode)]
        return self._ext_lancer_etapes(etapes) and self._ext_installe(
            fiche, mode
        )

    def _ext_installer_conteneur(self, fiche, mode):
        moteur = self._ext_fiche(fiche.cle)
        if moteur is None:
            return False
        return self._ext_lancer(mo.commande_pull(moteur, mode.image)) == 0

    def _ext_installer_image_locale(self, fiche, mode):
        """Construit l'image depuis le Dockerfile versionné de l'outil."""
        moteur = self._ext_fiche(fiche.cle)
        if moteur is None:
            return False
        if not os.path.isfile(
            os.path.join(et.chemin_conf(fiche.cle), "Dockerfile")
        ):
            print(f"❌ {t('The Dockerfile of this tool is missing.')}")
            return False
        print(
            t("Builds {image}: a few minutes, once.").format(
                image=mo.image_du_mode(fiche, mode)
            )
        )
        return (
            self._ext_lancer(mo.commande_build(moteur, fiche.cle, mode)) == 0
        )

    def _ext_installer_perso(self, fiche, mode):
        base = et.creer_dossier_prive(et.chemin_prive(fiche.cle))
        etapes = list(mode.commandes(base))
        return self._ext_lancer_etapes(etapes) and self._ext_installe(
            fiche, mode
        )

    # ------------------------------------------------------------------
    # Le navigateur

    def _ext_navigateur(self):
        """Le chemin du Chromium de la distribution, installé au besoin ;
        None si l'opérateur refuse ou si rien ne s'installe.

        Google Chrome n'est jamais employé. Le Chromium du snap (Ubuntu) se
        confirme : son confinement bloque souvent un navigateur piloté.
        """
        chemin, snap = mo.chromium_distribution()
        if not chemin:
            print(
                "⚠ "
                + t(
                    "No Chromium of the distribution on the PATH (chromium,"
                    " chromium-browser); Google Chrome is never used."
                )
            )
            if sys.platform == "darwin":
                print(t("macOS: brew install --cask chromium"))
                return None
            distribution = todo_install.os_id()
            famille = todo_install.family()
            if distribution == "ubuntu":
                print(
                    "⚠ "
                    + t(
                        "On Ubuntu this package installs the snap: the"
                        " container mode avoids it."
                    )
                )
            code = todo_install.ask_and_install(
                self.execute,
                todo_install.install_steps(
                    [mo.paquet_chromium(distribution)], famille=famille
                ),
                t("Install Chromium from the distribution? (y/N): "),
                self._is_yes,
            )
            if code:
                self._ext_echec_paquet(code, famille)
            if code is None or code:
                return None
            chemin, snap = mo.chromium_distribution()
            if not chemin:
                print(f"❌ {t('Chromium is still not on the PATH.')}")
                return None
        if snap:
            print(
                "⚠ "
                + t(
                    "This Chromium is the snap: its confinement often blocks"
                    " a driven browser; the container mode avoids it."
                )
            )
            if not self._ext_oui(t("Use it anyway? (y/N): "), False):
                return None
        print(f"  Chromium : {chemin}")
        return chemin

    # ------------------------------------------------------------------
    # Les questions de l'analyse

    def _ext_demander_cible(self, fiche):
        """La cible validée selon fiche.cible ; « » sans cible, None si on
        annule ou si la saisie ne tient pas."""
        if fiche.cible == "aucune":
            return ""
        questions = {
            "url": t("URL to analyse (https://..., 0 to cancel)"),
            "hote": t("Host to analyse (name or IP address; 0 to cancel)"),
            "tls": t(
                "Host to analyse (host, host:port or https URL; 0 to cancel)"
            ),
            "fichier": t("File to analyse (path; 0 to cancel)"),
            "domaine": t("Domain to analyse (example.org; 0 to cancel)"),
        }
        texte = click.prompt(questions[fiche.cible]).strip()
        if texte == "0":
            return None
        if fiche.cible == "fichier":
            chemin = os.path.abspath(os.path.expanduser(texte))
            if os.path.isfile(chemin) and os.access(chemin, os.R_OK):
                return chemin
            print(f"❌ {t('Not a readable file:')} {texte}")
            return None
        valideur = {
            "url": et.valider_url,
            "hote": et.valider_hote,
            "tls": et.valider_cible_tls,
            "domaine": et.valider_domaine,
        }[fiche.cible]
        cible = valideur(texte)
        if not cible:
            if fiche.cible == "url":
                print(f"❌ {t('Not an http or https URL:')} {texte}")
            elif fiche.cible == "domaine":
                print(f"❌ {t('Not a domain name:')} {texte}")
            else:
                print(f"❌ {t('Not a host:')} {texte}")
        return cible

    def _ext_demander_options(self, fiche):
        """{variable: valeur} des options de la fiche, chacune validée ;
        None sur Ctrl+C."""
        valeurs = {}
        if fiche.options:
            print(t("Options (Enter keeps the default, Ctrl+C cancels):"))
        try:
            for question in fiche.options:
                valeurs[question.variable] = self._ext_demander_option(
                    question
                )
        except click.exceptions.Abort:
            print()
            return None
        return valeurs

    def _ext_demander_option(self, question):
        """La valeur d'une Question, redemandée tant qu'elle ne tient pas."""
        defaut = "" if question.defaut is None else question.defaut
        if question.type == "bool":
            defaut = "y" if defaut else "n"
        bornes = ""
        if question.minimum is not None or question.maximum is not None:
            bas = "" if question.minimum is None else question.minimum
            haut = "" if question.maximum is None else question.maximum
            bornes = f" [{bas}..{haut}]"
        if question.type == "choix":
            bornes = f" [{', '.join(question.choix)}]"
        while True:
            texte = click.prompt(
                f"  {self._ext_tr(question.texte)}{bornes}",
                default=str(defaut),
                show_default=str(defaut) != "",
            )
            valeur, erreur = valider_option(question, texte)
            if not erreur:
                return valeur
            print(f"  ❌ {t(REFUS_OPTION[erreur])} {texte}")

    def _ext_choisir_scenario(self, fiche):
        """(True, None) pour le scénario généré, (True, chemin) pour un
        script de l'opérateur, (False, None) si on annule."""
        base = et.creer_dossier_prive(mo.dossier_scenarios(fiche.cle))
        scripts = mo.scenarios(fiche)
        print(
            t("Your own scripts ({ext}) go in:").format(
                ext=", ".join(fiche.scenarios)
            )
            + f" {base}"
        )
        if not scripts:
            return True, None
        libelles = [t("Generated scenario (from the questions)")] + [
            os.path.basename(s) for s in scripts
        ]
        rang = self._container_choix_numerote(
            t("Scenario:"), libelles, defaut="1"
        )
        if rang is None:
            return False, None
        return True, None if rang == 0 else scripts[rang - 1]

    # ------------------------------------------------------------------
    # La garde des outils intrusifs

    def _ext_garde_intrusive(self, fiche, cible, options, souche, version=""):
        """True si l'opérateur confirme, en retapant l'hôte, un lancement
        intrusif ; la confirmation s'écrit en <souche>.consent.json.

        Refusée sans terminal : la saisie doit venir d'une personne, et
        rien n'est retenu d'un lancement à l'autre.
        """
        print(
            "⚠ "
            + t("{outil} is intrusive: it loads or probes its target.").format(
                outil=fiche.libelle
            )
        )
        print(
            "  " + t("Only systems you own or have written authorisation for.")
        )
        if not sys.stdin.isatty():
            print(
                "❌ "
                + t(
                    "Refused without a terminal: the confirmation is typed by"
                    " hand, each time."
                )
            )
            return False
        hote = et.hote_canonique(cible)
        if not hote:
            print(f"❌ {t('No host to confirm in the target.')}")
            return False
        adresses = et.adresses_resolues(hote)
        print(f"  {t('Target:')} {cible}")
        print(f"  {t('Host:')} {hote}")
        print(
            f"  {t('Resolved addresses:')} {', '.join(adresses) or t('none')}"
        )
        for question in fiche.options:
            plafond = ""
            if question.maximum is not None:
                plafond = f" ({t('cap')} {question.maximum})"
            print(
                f"  {self._ext_tr(question.texte)} :"
                f" {options.get(question.variable)}{plafond}"
            )
        saisie = input(f"💬 {t('Retype the host exactly to confirm:')} ")
        refus = et.refus_intrusif(cible, saisie)
        if refus:
            message = {
                "vide": t("Nothing typed: not launched."),
                "different": t("Not the same host: not launched."),
            }[refus]
            print(f"❌ {message}")
            return False
        chemin = et.ecrire_consentement(
            souche, fiche.cle, cible, adresses, options, version
        )
        print(f"ℹ {t('Confirmation recorded:')} {chemin}")
        return True

    # ------------------------------------------------------------------
    # L'analyse

    def _ext_cli_analyser(self, cle):
        """Cible, options, scénario, navigateur, réseau, garde, puis le
        lancement ; rend True si un rapport est sorti d'un code admis (0,
        ou l'un des codes_constat de la fiche)."""
        fiche = mo.outil(cle)
        nom = self._ext_mode_ou_installer(
            cle, lambda: self._ext_installer(cle)
        )
        mode = mo.mode_par_nom(fiche, nom) if nom else None
        if mode is None:
            return False
        cible = self._ext_demander_cible(fiche)
        if cible is None:
            return False
        options = self._ext_demander_options(fiche)
        if options is None:
            return False
        options = et.plafonner(fiche, options)
        scenario = None
        if fiche.scenarios:
            ok, scenario = self._ext_choisir_scenario(fiche)
            if not ok:
                return False
        moteur, navigateur, node, reseau = None, None, None, ()
        if mo.en_conteneur(mode):
            moteur = self._ext_fiche(cle)
            if moteur is None:
                return False
            image = mo.image_du_mode(fiche, mode)
            if mode.TYPE == "image_locale" and not et.image_presente(
                moteur, image
            ):
                print(t("The local image is not built yet."))
                if not self._ext_installer_image_locale(fiche, mode):
                    return False
            reseau = self._ext_reseau_boucle(fiche, mode, moteur, cible)
            if reseau is None:
                return False
        else:
            if not mo.executable(cle, mode):
                print(
                    "❌ "
                    + t(
                        "{outil} of the remembered mode is missing: choose"
                        " Install."
                    ).format(outil=fiche.libelle)
                )
                return False
            if fiche.navigateur:
                navigateur = self._ext_navigateur()
                if not navigateur:
                    return False
            node = self._ext_node_lancement(fiche, mode)
            if node is None:
                return False
        nom_souche = cible or cle
        if fiche.cible == "fichier":
            nom_souche = os.path.basename(cible)
        souche = et.souche_rapport(cle, nom_souche)
        ctx, montages = mo.contexte(
            fiche,
            mode,
            cible,
            options,
            souche,
            en_root=bool(moteur) and et.conteneur_en_root(moteur),
            navigateur=navigateur,
            scenario=scenario,
            langue=get_lang(),
        )
        try:
            a_ecrire = mo.fichiers_a_ecrire(fiche, ctx)
            cmd, env, cwd = mo.commande_lancement(
                fiche, mode, ctx, montages, moteur, node, options=reseau
            )
        except (ValueError, KeyError, TypeError) as err:
            print(
                f"❌ {t('The tool sheet could not build the command:')} {err}"
            )
            return False
        if fiche.intrusif and not self._ext_garde_intrusive(
            fiche, cible, options, souche, mo.version_declaree(fiche, mode)
        ):
            return False
        for hote, _ in mo.volumes_mode(fiche, mode):
            et.creer_dossier_prive(hote)
        for chemin, contenu in a_ecrire.items():
            with open(chemin, "wb") as fichier:
                fichier.write(mo.octets_lisibles(contenu))
        entree = mo.entree_a_copier(fiche, mode, cible, souche)
        if entree and not self._ext_copier_entree(*entree):
            return False
        try:
            code = self._ext_lancer_outil(
                fiche, options, souche, cmd, env, cwd
            )
        finally:
            if entree:
                self._ext_retirer_entree(entree[1])
        return self._ext_bilan(fiche, ctx, code, souche, a_ecrire, entree)

    def _ext_lancer_outil(self, fiche, options, souche, cmd, env, cwd):
        """Lance l'analyse ; rend son code.

        La sortie standard va dans <souche><sortie_standard> quand la fiche
        le demande (la sortie d'erreur dans <souche><erreurs_standard>), et
        un fichier resté vide s'efface : ce n'est pas un rapport. La durée
        de la Question `duree_max` arrête l'outil à l'échéance.
        """
        delai = None
        if fiche.duree_max:
            delai = duree_secondes(options.get(fiche.duree_max))
        if not fiche.sortie_standard:
            if delai:
                return self._ext_lancer(cmd, env=env, cwd=cwd, delai=delai)
            return self._ext_lancer(cmd, env=env, cwd=cwd)
        sortie = souche + fiche.sortie_standard
        erreurs = (
            souche + fiche.erreurs_standard if fiche.erreurs_standard else None
        )
        print(f"  {t('Will execute:')} {shlex.join(cmd)}")
        print(f"  {t('Standard output to:')} {sortie}")
        sys.stdout.flush()
        code = todo_journal.lancer_capture(
            cmd,
            sortie,
            erreurs,
            ecran=fiche.sortie_ecran,
            delai=delai,
            env={**os.environ, **env} if env else None,
            cwd=cwd,
        )
        for chemin in (sortie, erreurs):
            if chemin and os.path.isfile(chemin) and not et.taille(chemin):
                et.effacer(chemin)
        return code

    def _ext_bilan(self, fiche, ctx, code, souche, a_ecrire, entree):
        """Le sens du code, les lignes de `apres`, puis les rapports ; rend
        True si un code admis a produit un rapport ou un résultat parti
        ailleurs (Ailleurs).

        Un fichier de mo.captures_console s'affiche sans compter : la
        console d'un outil qui plante ne prouve aucun rapport. Le sens d'un
        code non nul ne se dit qu'à côté d'un résultat ; sans résultat,
        « aucun rapport écrit » le dit seul.
        """
        lignes = (fiche.apres(ctx, code) if fiche.apres else None) or []
        ailleurs = [ligne for ligne in lignes if isinstance(ligne, Ailleurs)]
        trouves = [
            c
            for c in mo.produits(souche)
            if c not in a_ecrire and (not entree or c != entree[1])
        ]
        console = set(mo.captures_console(fiche, souche))
        rapports = [c for c in trouves if c not in console]
        if code == CODE_DUREE_MAX and fiche.duree_max:
            print(
                "⚠ "
                + t(
                    "{outil} reached its maximum duration ({duree}) and was"
                    " stopped: the report may be truncated."
                ).format(
                    outil=fiche.libelle,
                    duree=ctx.options.get(fiche.duree_max),
                )
            )
        elif code != 0 and (rapports or ailleurs):
            if code in fiche.codes_constat:
                message = t(
                    "{outil} ended with code {code}: it reports findings,"
                    " see the summary."
                )
            else:
                message = t(
                    "{outil} ended with code {code}: the report may be"
                    " incomplete."
                )
            print(
                ("ℹ " if code in fiche.codes_constat else "⚠ ")
                + message.format(outil=fiche.libelle, code=code)
            )
        for ligne in lignes:
            if not isinstance(ligne, Ailleurs):
                print(f"  {ligne}")
        for ligne in ailleurs:
            print(f"✅ {ligne.texte}")
        for chemin in trouves:
            if chemin in console:
                print(f"ℹ {t('Tool console:')} {chemin}")
            else:
                print(f"✅ {t('Report:')} {chemin}")
        if not rapports and not ailleurs:
            print(
                f"❌ {t('No report written (code {code}).').format(code=code)}"
            )
        admis = code == 0 or code in fiche.codes_constat
        return admis and bool(rapports or ailleurs)

    def _ext_node_lancement(self, fiche, mode):
        """Le Node du lancement d'un mode npm ou git à Node, revérifié
        (mo.node_au_lancement) ; « systeme » pour les autres modes, None
        quand aucun Node ne convient, dit."""
        if mode.TYPE not in ("npm", "git") or not mode.node_min:
            return et.lu(fiche.cle, "node") or "systeme"
        retenu = et.lu(fiche.cle, "node") or "systeme"
        node = et.version_node()
        choix = mo.node_au_lancement(
            mode, retenu, node, bool(shutil.which("mise"))
        )
        bornes = self._ext_bornes(mode.node_min, mode.node_max)
        if choix is None:
            print(
                "❌ "
                + t(
                    "The Node on the PATH ({version}) is not {bornes}, and"
                    " mise is missing: install one, or choose the container"
                    " mode."
                ).format(version=_version_texte(node), bornes=bornes)
            )
        elif choix != retenu:
            print(
                "ℹ "
                + t(
                    "The Node on the PATH ({version}) is not {bornes}: mise"
                    " exec {spec} provides it."
                ).format(
                    version=_version_texte(node),
                    bornes=bornes,
                    spec=mo.mise_node(mode.node_min),
                )
            )
        return choix

    def _ext_reseau_boucle(self, fiche, mode, moteur, cible):
        """Les options de réseau d'un lancement en conteneur, () le plus
        souvent ; None si l'opérateur renonce.

        Une cible sur la boucle locale (mo.cible_boucle_locale) désigne,
        dans le réseau propre du conteneur, le conteneur lui-même. Quand le
        mode ne choisit pas déjà son réseau : sous un moteur où le réseau
        de l'hôte est celui de cette machine, « --network=host » se
        propose, sauf pour un mode qui le refuse (reseau_hote=False) ;
        ailleurs, le mode local se conseille. Une cible « domaine » est une
        clé de recherche que l'outil ne contacte jamais : aucune option de
        réseau ne s'y rattache.
        """
        if (
            fiche.cible == "domaine"
            or not mo.cible_boucle_locale(cible)
            or mo.reseau_choisi(mode.options)
        ):
            return ()
        print(
            "⚠ "
            + t(
                "The target is on the loopback: inside the container, it is"
                " the container itself, not this machine."
            )
        )
        if not mode.reseau_hote:
            print(
                "  "
                + t(
                    "{outil} never runs on the host network: choose a local"
                    " mode, or a target address reachable from the"
                    " container."
                ).format(outil=fiche.libelle)
            )
        elif mo.reseau_hote_possible(moteur):
            if self._ext_oui(
                t("Share this machine's network (--network=host)? (Y/n): "),
                True,
            ):
                return (mo.OPTION_RESEAU_HOTE,)
            return ()
        else:
            print(
                "  "
                + t(
                    "This engine's host network is not this machine's: choose"
                    " a local mode, or a target address reachable from the"
                    " container."
                )
            )
        return (
            () if self._ext_oui(t("Continue anyway? (y/N): "), False) else None
        )

    def _ext_copier_entree(self, source, copie):
        """Copie la cible « fichier » à côté du rapport, 0600, pour le
        conteneur ; True si la copie est posée."""
        try:
            descripteur = os.open(
                copie, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600
            )
            with (
                os.fdopen(descripteur, "wb") as ecrit,
                open(source, "rb") as lu,
            ):
                shutil.copyfileobj(lu, ecrit, 1 << 20)
        except OSError as err:
            print(
                f"❌ {t('The file could not be copied for the container:')}"
                f" {err}"
            )
            self._ext_retirer_entree(copie)
            return False
        print(f"ℹ {t('Copy of the file for the container:')} {copie}")
        return True

    def _ext_retirer_entree(self, copie):
        """Retire la copie de la cible ; une copie déjà absente suffit."""
        try:
            os.remove(copie)
        except FileNotFoundError:
            pass
        except OSError as err:
            print(f"⚠ {t('Could not remove the copy:')} {copie} ({err})")

    def _ext_rapports(self, cle):
        """Les rapports les plus récents de l'outil, et leur dossier."""
        trouves = et.rapports(cle)
        print(f"{t('Reports:')} {et.chemin_rapports(cle)}")
        if not trouves:
            print(f"  {t('No report yet.')}")
            return
        for rapport in trouves[-RAPPORTS_LISTES:]:
            print(f"  {octets(rapport['taille']):>10}  {rapport['nom']}")

    def _ext_version(self, cle):
        """Le mode retenu, l'état de chaque mode, la licence et le dépôt."""
        fiche = mo.outil(cle)
        nom = et.mode_retenu(cle)
        mode = mo.mode_par_nom(fiche, nom) if nom else None
        print(
            t("Current mode:")
            + f" {self._ext_libelle_mode(mode) if mode else t('none chosen')}"
        )
        moteur = self._ext_fiche_silencieuse(cle)
        for autre in fiche.modes:
            ok, detail = self._ext_etat_mode(fiche, autre, moteur)
            print(
                f"  {'✅' if ok else '·'} {self._ext_libelle_mode(autre)} :"
                f" {detail}"
            )
        print(f"  {t('Licence:')} {fiche.licence}")
        if fiche.depot:
            print(f"  {t('Project:')} {fiche.depot}")

    # ------------------------------------------------------------------
    # Les services

    def _ext_exposer(self, cle):
        """La mise en garde d'une interface web sans garde exposée au
        réseau ; True si l'opérateur l'expose quand même."""
        fiche = mo.outil(cle)
        print(
            "⚠ "
            + t(
                "The web interface of {outil} has no account and no guard:"
                " anyone who reaches it uses it from this machine."
            ).format(outil=fiche.libelle)
        )
        if fiche.service and fiche.service.exposition:
            print(f"  {self._ext_tr(fiche.service.exposition)}")
        print(
            "  "
            + t("Prefer 127.0.0.1, behind a reverse proxy that authenticates.")
        )
        return self._ext_oui(t("Expose it anyway? (y/N): "), False)

    def _ext_service_analyser(self, cle):
        """L'analyse d'un service générique : par sa ligne de commande s'il
        en déclare une, sinon son interface web."""
        fiche = mo.outil(cle)
        if fiche.modes and fiche.arguments:
            return self._ext_cli_analyser(cle)
        print(
            t(
                "{outil} has no analysis from TODO: open its web interface."
            ).format(outil=fiche.libelle)
        )
        return False
