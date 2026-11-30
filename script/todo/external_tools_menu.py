#!/usr/bin/env python3
# © 2026 TechnoLibre (http://www.technolibre.ca)
# License AGPL-3.0 or later (http://www.gnu.org/licenses/agpl)
"""Menu des outils externes : analyser un site avec des outils tiers.

Quatre outils, deux façons de tourner :

- les SERVICES compose — web-check, Asqatasun, et l'interface web du Website
  Evidence Collector — se déploient depuis un gabarit de
  conf/external_tools/<outil>/, copié dans private/external_tools/<outil>/
  avec un .env qui porte l'interface, les ports et les secrets. Chaque
  commande compose nomme son projet (« erplibre_<outil> ») et son fichier :
  elle vise toujours le même déploiement, quel que soit le répertoire
  courant ;
- les outils en LIGNE DE COMMANDE — testssl.sh, la collecte du Website
  Evidence Collector — tournent au choix depuis une installation locale ou
  une image, mode retenu dans state.json.

L'interface web du collecteur tourne TOUJOURS en conteneur, même quand la
collecte passe par npm : « serve » installé par npm ne sait écouter que sur
localhost ou sur toutes les interfaces, alors que la question posée au
déploiement est l'interface précise, et un processus d'arrière-plan
demanderait son propre suivi de PID là où compose le tient déjà.

Ces quatre outils gardent leurs menus sur mesure ; leurs fiches, comme
celles de tous les autres, vivent dans external_tools_specs/, d'où le menu
« Outils externes » se génère (choix_menu). Les menus génériques des autres
outils sont dans external_tools_generique.py ; le déploiement compose, la
vie d'un service et l'effacement des données, ici, servent tous les outils
et lisent leur fiche là où ils n'ont pas de branche propre.

La logique — chemins, .env, validation des ports et des URL — vit dans
external_tools.py, sans une question ; ce fichier pose les questions et
lance les commandes. Le moteur (Docker ou Podman) est celui que choisit
ContainerMenuMixin, relu à chaque action.

Mixin de la classe TODO : ses méthodes vivent sur la même instance que celles
des autres fichiers, elles s'appellent donc par « self. » sans rien importer.
"""

import getpass
import os
import shlex
import shutil
import subprocess
import sys
import time
import urllib.parse

import click

from script.todo import container_runtime, todo_install, todo_journal
from script.todo import external_tools as et
from script.todo import external_tools_moteur as mo
from script.todo.external_tools_spec import TYPES_LOCAUX, tr
from script.todo.external_tools_specs import choix_menu
from script.todo.system_menu import octets
from script.todo.todo_i18n import get_lang, t

# La question de chaque port, par variable du .env : une clé de todo_i18n
# ou un Texte, tirés des fiches.
LIBELLES_PORT = et._Vue(
    lambda fiches: {
        port.variable: port.question
        for fiche in fiches.values()
        if fiche.service
        for port in fiche.service.ports
    }
)

# Les clés facultatives de web-check, et le contrôle que chacune ouvre.
CLES_API_WEB_CHECK = (
    (
        "GOOGLE_CLOUD_API_KEY",
        "quality (PageSpeed, Lighthouse) and Google Safe Browsing in threats",
    ),
    ("CLOUDMERSIVE_API_KEY", "threats: URL reputation by Cloudmersive"),
    ("SHODAN_API_KEY", "shodan: ports and services seen by Shodan"),
    ("TRANCO_USERNAME", "rank: authenticated Tranco calls"),
    ("TRANCO_API_KEY", "rank: authenticated Tranco calls"),
    ("CERTSPOTTER_TOKEN", "subdomains: higher CertSpotter quota"),
    ("GITHUB_TOKEN", "social-presence: higher GitHub rate limit"),
)

# Le nom de chaque catégorie de données dans les formulaires d'effacement.
LIBELLES_CATEGORIE = {
    "volumes": "volumes",
    "images": "images",
    "install": "local installation",
    "config": "private configuration",
    "rapports": "reports",
    "scenarios": "your scripts (scenarios)",
}

# Le nom de chaque mode d'installation.
LIBELLES_MODE = {
    "package": "system package",
    "source": "sources (git clone)",
    "container": "container",
    "npm": "local npm",
}

# Le Node qui fait tourner le collecteur npm, par valeur retenue (prefixe_node).
LIBELLES_NODE = {
    "systeme": "from the PATH",
    "mise": "through mise exec node@24",
}

# L'attente du premier démarrage, en secondes, tirée du Service de chaque
# fiche. Asqatasun tire ses migrations et lance deux JVM ; une machine pauvre
# en entropie peut prendre bien plus.
DELAIS_PRET = et._Vue(
    lambda fiches: {
        cle: fiche.service.delai_pret
        for cle, fiche in fiches.items()
        if fiche.service
    }
)

# L'attente d'un audit Asqatasun, et le rythme de son suivi.
DELAI_AUDIT = 1800
PAS_AUDIT = 5

# L'âge par défaut des rapports proposés à la purge.
JOURS_PURGE = 90


def formulaire_cases(titre, libelles, coches):
    """Les rangs cochés dans un formulaire Textual ; None si on annule,
    « sans-tui » si Textual manque. Même forme que l'espace à récupérer de
    system_menu."""
    app = formulaire(titre, libelles, coches)
    return "sans-tui" if app is None else app.run()


def formulaire(titre, libelles, coches):
    """L'application Textual du choix, ou None si Textual manque. À part
    de son lancement pour qu'un test la pilote."""
    try:
        from rich.text import Text
        from textual.app import App
        from textual.containers import Horizontal
        from textual.widgets import (
            Button,
            Footer,
            Header,
            SelectionList,
            Static,
        )
        from textual.widgets.selection_list import Selection
    except ImportError:
        return None

    class Formulaire(App):
        TITLE = titre
        CSS = """
        SelectionList { height: 1fr; }
        #boutons { height: auto; padding: 1 0 0 0; }
        Button { margin: 0 2 0 0; }
        """
        BINDINGS = [("escape", "annuler", t("Cancel"))]

        def compose(self):
            yield Header()
            # Du texte brut : un chemin ou une image porte parfois des
            # crochets, que le balisage de Textual prendrait pour les siens.
            yield Static(Text(t("Check what to delete, then choose Delete.")))
            yield SelectionList(
                *(
                    Selection(Text(libelle), i, coche)
                    for i, (libelle, coche) in enumerate(zip(libelles, coches))
                )
            )
            with Horizontal(id="boutons"):
                yield Button(t("Delete"), id="effacer", variant="error")
                yield Button(t("Cancel"), id="annuler")
            yield Footer()

        def on_button_pressed(self, event):
            if event.button.id == "effacer":
                self.exit(sorted(self.query_one(SelectionList).selected))
            else:
                self.exit(None)

        def action_annuler(self):
            self.exit(None)

    return Formulaire()


class ExternalToolsMenuMixin:
    """Menu des outils externes d'analyse de sites.

    Voir l'en-tête du fichier pour la frontière de ce mixin.
    """

    def prompt_execute_external_tools(self):
        """Le menu généré depuis les fiches : un intertitre par catégorie,
        une entrée par outil, numérotation continue (choix_menu)."""
        choices = choix_menu(et.registre())
        self._lancer_par_methodes(choices, self.fill_help_info(choices))
        return False

    # Une méthode par outil, pour que le fil d'Ariane nomme l'outil : il se
    # tire du nom des méthodes de la pile, et le menu compose est commun.
    def _ext_menu_web_check(self):
        return self._ext_compose_menu(cle="web_check")

    def _ext_menu_asqatasun(self):
        return self._ext_compose_menu(cle="asqatasun")

    def _ext_compose_menu(self, cle):
        choices = [
            {"section": t("Service")},
            {
                "prompt_description": t(
                    "Deploy / redeploy - interface, ports, then start"
                )
            },
            {"prompt_description": t("Start")},
            {"prompt_description": t("Stop")},
            {"prompt_description": t("Status and logs")},
            {"prompt_description": t("Open in the browser")},
            {"section": t("Analysis")},
            {"prompt_description": t("Analyse a URL - report in reports/")},
            {"section": t("Removal")},
            {
                "prompt_description": t(
                    "Remove - stop and delete the containers, keep the data"
                )
            },
            {
                "prompt_description": t(
                    "Delete data - volumes, images, configuration, reports"
                )
            },
        ]
        help_info = self.fill_help_info(choices)
        while True:
            print(self._ext_resume(cle))
            status = click.prompt(help_info)
            print()
            if status == "0":
                return False
            elif status == "1":
                self._ext_deployer(cle=cle)
            elif status == "2":
                self._ext_demarrer(cle=cle)
            elif status == "3":
                self._ext_arreter(cle=cle)
            elif status == "4":
                self._ext_etat(cle=cle)
            elif status == "5":
                self._ext_ouvrir(cle=cle)
            elif status == "6":
                self._ext_analyser(cle=cle)
            elif status == "7":
                self._ext_retirer(cle=cle)
            elif status == "8":
                self._ext_supprimer_donnees(cle=cle)
            else:
                print(t("Command not found !"))

    def _ext_menu_testssl(self):
        choices = [
            {"section": t("Installation")},
            {
                "prompt_description": t(
                    "Install / choose the mode - package, sources or container"
                )
            },
            {"section": t("Analysis")},
            {
                "prompt_description": t(
                    "Analyse a host - JSON and HTML report in reports/"
                )
            },
            {"section": t("Information")},
            {"prompt_description": t("Version and current mode")},
            {"section": t("Removal")},
            {"prompt_description": t("Delete data - image, sources, reports")},
        ]
        help_info = self.fill_help_info(choices)
        while True:
            status = click.prompt(help_info)
            print()
            if status == "0":
                return False
            elif status == "1":
                self._ext_testssl_installer()
            elif status == "2":
                self._ext_testssl_analyser()
            elif status == "3":
                self._ext_testssl_version()
            elif status == "4":
                self._ext_supprimer_donnees(cle="testssl")
            else:
                print(t("Command not found !"))

    def _ext_menu_wec(self):
        choices = [
            {"section": t("Installation")},
            {
                "prompt_description": t(
                    "Install / choose the mode - local npm or container"
                )
            },
            {"section": t("Collection")},
            {"prompt_description": t("Collect a URL - evidence in reports/")},
            {"section": t("Web interface")},
            {
                "prompt_description": t(
                    "Web interface - deploy / redeploy (serve, container)"
                )
            },
            {"prompt_description": t("Web interface - stop")},
            {"prompt_description": t("Web interface - open in the browser")},
            {"prompt_description": t("Web interface - status and logs")},
            {"section": t("Information")},
            {"prompt_description": t("Version and current mode")},
            {"section": t("Removal")},
            {
                "prompt_description": t(
                    "Delete data - image, npm project, configuration, reports"
                )
            },
        ]
        help_info = self.fill_help_info(choices)
        while True:
            status = click.prompt(help_info)
            print()
            if status == "0":
                return False
            elif status == "1":
                self._ext_wec_installer()
            elif status == "2":
                self._ext_wec_collecter()
            elif status == "3":
                self._ext_deployer(cle="wec")
            elif status == "4":
                self._ext_arreter(cle="wec")
            elif status == "5":
                self._ext_ouvrir(cle="wec")
            elif status == "6":
                self._ext_etat(cle="wec")
            elif status == "7":
                self._ext_wec_version()
            elif status == "8":
                self._ext_supprimer_donnees(cle="wec")
            else:
                print(t("Command not found !"))

    # ------------------------------------------------------------------
    # Les outils communs

    @staticmethod
    def _ext_libelle(cle):
        return et.OUTILS[cle]["libelle"]

    @staticmethod
    def _ext_tr(texte):
        """Un Texte de fiche dans la langue du CLI ; une str passe par t()."""
        if isinstance(texte, str):
            return t(texte)
        return tr(texte, get_lang())

    def _ext_oui(self, question, defaut=False):
        """La réponse à une question fermée ; `question` porte son suffixe
        « (y/N) » ou « (Y/n) », qui doit dire le même défaut."""
        reponse = input(f"💬 {question}")
        if defaut:
            return self._is_yes_default_yes(reponse)
        return self._is_yes(reponse)

    def _ext_lancer(
        self, cmd, env=None, cwd=None, stdin=None, sortie=None, delai=None
    ):
        """Affiche `cmd`, la lance sortie au terminal et au journal ; rend
        son code.

        `env` ne porte que les variables à AJOUTER à l'environnement ;
        `sortie`, une liste, reçoit les lignes de la commande ; `delai`, en
        secondes, l'arrête à l'échéance (todo_journal.CODE_DELAI).
        """
        print(f"  {t('Will execute:')} {shlex.join(cmd)}")
        sys.stdout.flush()
        options = {}
        if env:
            options["env"] = {**os.environ, **env}
        if cwd:
            options["cwd"] = cwd
        if stdin is not None:
            options["stdin"] = stdin
        if sortie is not None:
            options["sortie"] = sortie
        if delai:
            options["delai"] = delai
        return todo_journal.lancer_journalise(cmd, **options)

    def _ext_fiche_silencieuse(self, cle=None):
        """Le moteur à employer sans rien afficher ni demander, ou None.

        Pour un ÉTAT à montrer : le choix entre deux moteurs, quand il faut
        le poser, attend une action. Le moteur retenu pour l'outil `cle`
        l'emporte ; s'il ne répond plus, None plutôt qu'un autre moteur, qui
        montrerait des données qui ne sont pas les siennes.
        """
        fiches = container_runtime.etats()
        nom = et.lu(cle, "moteur") if cle else None
        nom = nom or getattr(self, "_container_choix", None)
        nom = nom or container_runtime.moteur_par_defaut(fiches)
        for fiche in fiches:
            if fiche["moteur"] == nom and container_runtime.utilisable(fiche):
                return fiche
        return None

    def _ext_fiches_outil(self, cle, etats=None):
        """Les moteurs où chercher les données de l'outil, sans rien demander.

        Le moteur retenu au déploiement s'il y en a un — [] s'il ne répond
        plus —, sinon chaque moteur qui répond : une image tirée sous l'un
        ou l'autre reste à effacer.
        """
        fiches = container_runtime.etats() if etats is None else etats
        retenu = et.lu(cle, "moteur")
        return [
            f
            for f in fiches
            if container_runtime.utilisable(f)
            and (not retenu or f["moteur"] == retenu)
        ]

    def _ext_fiche(self, cle=None):
        """Le moteur de l'outil `cle`, ou celui que choisit
        ContainerMenuMixin ; None, dit.

        Un outil qui a retenu son moteur au déploiement le garde : un autre
        moteur ne verrait pas ses conteneurs, et en démarrerait une seconde
        copie sur les mêmes ports.
        """
        retenu = et.lu(cle, "moteur") if cle else None
        if retenu:
            for fiche in container_runtime.etats():
                if fiche["moteur"] == retenu and container_runtime.utilisable(
                    fiche
                ):
                    return fiche
            message = t(
                "{outil} was deployed with {moteur}, which does not answer:"
                " start that engine, or delete the configuration (Delete"
                " data) to choose another."
            ).format(outil=self._ext_libelle(cle), moteur=retenu)
            print(f"⚠ {message}")
            print(
                f"  {t('Engines are set up in TODO › Execute › Docker / Podman.')}"
            )
            return None
        fiche = self._container_fiche()
        if fiche is None:
            print(
                f"  {t('Engines are set up in TODO › Execute › Docker / Podman.')}"
            )
        return fiche

    def _ext_fiche_compose(self, cle=None):
        """Le moteur de l'outil `cle`, s'il sait composer (_ext_composable)."""
        return self._ext_composable(self._ext_fiche(cle))

    def _ext_composable(self, fiche):
        """`fiche` si son moteur sait composer et si la socket d'API que
        compose exigera existe, sinon None ; ce qui manque est dit."""
        if fiche is None:
            return None
        if not fiche.get("compose"):
            message = t(
                "{moteur} has no compose command: install docker compose or"
                " podman-compose."
            ).format(moteur=fiche["moteur"])
            print(f"⚠ {message}")
            return None
        socket_api = et.socket_requise(fiche)
        if not socket_api or et.socket_repond(socket_api):
            return fiche
        message = t(
            "podman compose needs the Podman API socket, which is not running:"
        )
        print(f"⚠ {message} {socket_api}")
        if not shutil.which("systemctl"):
            # Sans systemd, pas d'unité à démarrer : podman-compose s'en
            # passe, docker-compose dira lui-même qu'il ne joint rien.
            print(
                "  "
                + t(
                    "Without systemd, start it by hand: podman system service"
                    " --time=0 &"
                )
            )
            return fiche
        cmd = ["systemctl", "--user", "start", "podman.socket"]
        print(f"  {t('Will execute:')} {shlex.join(cmd)}")
        if not self._ext_oui(t("Start the socket now? (Y/n): "), True):
            return None
        todo_journal.lancer_journalise(cmd)
        for _ in range(10):
            if et.socket_repond(socket_api):
                break
            time.sleep(0.5)
        if not et.socket_repond(socket_api):
            print(f"❌ {t('The Podman API socket is still missing.')}")
            return None
        return fiche

    def _ext_compose(self, fiche, cle, args, stdin=None, sortie=None):
        """compose sur le projet de l'outil ; `sortie` (une liste) reçoit
        ses lignes, pour lire la cause d'un échec."""
        return self._ext_lancer(
            et.commande_compose(fiche, cle, args), stdin=stdin, sortie=sortie
        )

    def _ext_up(self, fiche, cle):
        """« up -d » ; True s'il a réussi, l'échec dit sinon."""
        sortie = []
        if self._ext_compose(fiche, cle, ["up", "-d"], sortie=sortie) == 0:
            return True
        self._ext_echec_demarrage(sortie)
        return False

    def _ext_noyau_pret(self):
        """True si le réseau compose peut se créer, ou si l'opérateur
        continue malgré l'avertissement.

        Posé AVANT pull et up : sur un noyau qui ne charge plus veth, le
        téléchargement puis chaque démarrage échoueraient l'un après
        l'autre, et la cause ne se dirait qu'à la fin.
        """
        if not et.reseau_pont_impossible():
            return True
        print(
            "⚠ "
            + t(
                "The running kernel lost its module tree and veth is not"
                " loaded: the compose network cannot be created. Reboot"
                " first."
            )
        )
        return self._ext_oui(t("Continue anyway? (y/N): "), False)

    def _ext_conteneurs(self, fiche, cle):
        """Les conteneurs du projet compose de l'outil, arrêtés compris."""
        projet = et.OUTILS[cle]["projet"]
        if not fiche or not projet:
            return []
        projets = container_runtime.lister_projets(
            fiche, lanceur=et.lancer_silencieux
        )
        return (projets.get(projet) or {}).get("conteneurs", [])

    def _ext_auth(self, cle, env):
        """Le compte de l'API, pour Asqatasun ; None ailleurs."""
        if cle != "asqatasun":
            return None
        return (
            et.ASQATASUN_ADMIN,
            env.get("ASQATASUN_ADMIN_PASSWORD") or et.ASQATASUN_ADMIN_DEFAUT,
        )

    def _ext_resume(self, cle):
        """Une ligne d'état pour l'en-tête du sous-menu d'un service."""
        libelle = self._ext_libelle(cle)
        if not et.deploye(cle):
            return f"\n{libelle} : {t('not deployed')}"
        env = et.lire_env(et.chemin_env(cle))
        url = et.url_service(cle, env) or "?"
        if not et.pret(cle, env, auth=self._ext_auth(cle, env), delai=2):
            return f"\n{libelle} : {url} — {t('does not answer')}"
        etat = t("answers")
        if cle == "asqatasun" and et.admin_asqatasun(env, 2) == "defaut":
            etat += f" — ⚠ {t('the public default admin password is active')}"
        return f"\n{libelle} : {url} — {etat}"

    def _ext_demander_url(self):
        """Une URL http(s) validée, ou None."""
        texte = click.prompt(
            t("URL to analyse (https://..., 0 to cancel)")
        ).strip()
        if texte == "0":
            return None
        url = et.valider_url(texte)
        if not url:
            print(f"❌ {t('Not an http or https URL:')} {texte}")
        return url

    def _ext_demander_entier(self, question, defaut, minimum=None):
        """Un entier saisi, `defaut` sur Entrée, ou None si fautif."""
        texte = click.prompt(question, default=str(defaut)).strip()
        try:
            valeur = int(texte)
        except ValueError:
            print(f"❌ {t('Not a number:')} {texte}")
            return None
        if minimum is not None and valeur < minimum:
            print(f"❌ {t('Too small:')} {valeur}")
            return None
        return valeur

    # ------------------------------------------------------------------
    # Le déploiement d'un service compose

    def _ext_deployer(self, cle):
        """Questions, gabarit et .env, image construite ici s'il y en a
        une, puis pull et up -d.

        La note de la fiche se dit d'abord, puis, pour un outil intrusif,
        la mise en garde de son interface (_ext_service_intrusif).
        """
        outil = et.OUTILS[cle]
        fiche_outil = et.registre().get(cle)
        if fiche_outil and fiche_outil.note and not fiche_outil.menu:
            print(f"ℹ {self._ext_tr(fiche_outil.note)}")
        if not self._ext_service_intrusif(cle):
            print(t("Nothing to do."))
            return False
        deja = et.deploye(cle)
        # Un redéploiement reste sur le moteur du déploiement ; un premier
        # déploiement le choisit, et le retient.
        fiche = self._ext_fiche_compose(cle if deja else None)
        if fiche is None:
            return False
        if not self._ext_noyau_pret():
            print(t("Nothing to do."))
            return False
        if cle == "asqatasun" and not self._ext_avertir_asqatasun():
            print(t("Nothing to do."))
            return False
        ancien = et.lire_env(et.chemin_env(cle))
        if deja:
            print(t("Redeployment: the current values are proposed."))
        interface = self._ext_demander_interface(
            ancien.get(outil["bind"]), cle
        )
        if interface is None:
            return False
        ports = self._ext_demander_ports(cle, interface, ancien, deja, fiche)
        if ports is None:
            return False
        nouvelles = {outil["bind"]: interface, **ports}
        if cle == "web_check":
            nouvelles.update(self._ext_options_web_check(interface, ancien))
        elif cle == "asqatasun":
            options = self._ext_options_asqatasun(
                fiche, interface, ports, ancien
            )
            if options is None:
                return False
            nouvelles.update(options)
        else:
            options = self._ext_options_service(
                fiche, cle, interface, ports, ancien
            )
            if options is None:
                return False
            nouvelles.update(options)
        valeurs = et.fusionner_env(ancien, nouvelles)
        et.copier_gabarit(cle)
        chemin = et.ecrire_env(
            et.chemin_env(cle),
            valeurs,
            entete=(
                "Written by TODO › Execute › External tools.",
                "Keys it does not know are kept; secrets live here (0600).",
            ),
        )
        print(f"✅ {t('Configuration written:')} {chemin}")
        et.retenir(cle, moteur=fiche["moteur"])
        if not self._ext_images_service(fiche, cle):
            return False
        if not self._ext_up(fiche, cle):
            return False
        return self._ext_apres_demarrage(fiche, cle, valeurs)

    def _ext_images_service(self, fiche, cle):
        """Les images du service, prêtes avant « up » ; True si tout est là.

        Sans image construite ici, « compose pull ». Avec une
        (Service.image_locale) : la construction par le moteur lui-même
        (« build », sans buildx ni bake, aucune image d'outil de
        construction tirée en plus), puis le tirage des seules images
        publiées ; le gabarit porte « pull_policy: never » pour la locale.
        """
        fiche_outil = et.registre().get(cle)
        locale = mo.image_service_locale(fiche_outil) if fiche_outil else None
        if not locale:
            if self._ext_compose(fiche, cle, ["pull"]) != 0:
                print(f"❌ {t('Pulling the images failed.')}")
                return False
            return True
        if not os.path.isfile(os.path.join(et.chemin_conf(cle), "Dockerfile")):
            print(f"❌ {t('The Dockerfile of this tool is missing.')}")
            return False
        print(t("Builds {image}: a few minutes, once.").format(image=locale))
        commande = mo.commande_build(
            fiche, cle, fiche_outil.service.image_locale
        )
        if self._ext_lancer(commande) != 0:
            print(f"❌ {t('Building the image failed.')}")
            return False
        for image in mo.images_service_a_tirer(fiche_outil):
            if self._ext_lancer(mo.commande_pull(fiche, image)) != 0:
                print(f"❌ {t('Pulling the images failed.')}")
                return False
        return True

    def _ext_service_intrusif(self, cle):
        """True si l'interface web peut se déployer ou démarrer.

        Pour un outil intrusif dont l'interface lance elle-même ses tests :
        ce qui part d'elle échappe à la garde et aux plafonds de la ligne
        de commande. La mise en garde des cibles autorisées se redit à
        chaque déploiement et à chaque démarrage, et l'opérateur la
        confirme.
        """
        fiche = et.registre().get(cle)
        if not fiche or not fiche.intrusif or not fiche.service:
            return True
        print(
            "⚠ "
            + t("{outil} is intrusive: it loads or probes its target.").format(
                outil=fiche.libelle
            )
        )
        print(
            "  "
            + t(
                "Tests started from its web interface skip the guard and the"
                " caps of Run an analysis."
            )
        )
        print(
            "  " + t("Only systems you own or have written authorisation for.")
        )
        return self._ext_oui(t("Continue? (y/N): "), False)

    def _ext_echec_demarrage(self, sortie=()):
        """Dit l'échec d'un « up -d », et la cause qu'on ne devine pas.

        compose crée un réseau en pont, dont la paire veth exige un module
        du noyau : un noyau mis à jour sans redémarrage ne peut plus en
        charger aucun, et le moteur ne le dit que par une erreur Netlink.
        L'indice du redémarrage ne s'affiche que si `sortie`, les lignes du
        « up », montre cet échec ET que l'arbre de modules manque : une
        autre cause garde son propre message. Le renvoi vaut pour chaque
        service : le sous-menu du collecteur a lui aussi son entrée « État
        et journaux ».
        """
        print(f"❌ {t('Starting the service failed: see Status and logs.')}")
        if et.echec_veth(sortie) and container_runtime.noyau_sans_modules():
            print(
                "  "
                + t(
                    "The running kernel lost its module tree: reboot to load"
                    " any module, the compose network needs one."
                )
            )

    def _ext_demander_interface(self, precedent, cle=None):
        """L'interface IPv4 choisie, adresse de cette machine, ou None.

        L'interface web du collecteur n'a ni compte ni garde contre les
        adresses privées : l'exposer au réseau se confirme.
        """
        defaut = et.valider_interface(precedent) or et.INTERFACE_DEFAUT
        print(t("Interface the service listens on:"))
        print(f"  127.0.0.1 - {t('this machine only (recommended)')}")
        print(f"  0.0.0.0   - {t('every network of this machine')}")
        print(f"  {t('or the IPv4 address of one interface of this machine')}")
        while True:
            texte = click.prompt(
                t("Interface (0 to cancel)"), default=defaut
            ).strip()
            if texte == "0":
                return None
            interface = et.valider_interface(texte)
            if not interface:
                print(f"❌ {t('Not an IPv4 address:')} {texte}")
                continue
            # Le port 0 laisse le système en choisir un : seul compte que
            # l'adresse soit celle d'une interface d'ici.
            if et.port_libre(interface, 0) == "adresse_absente":
                print(
                    "❌ "
                    + t(
                        "{interface} is not an address of this machine."
                    ).format(interface=interface)
                )
                continue
            if interface != et.INTERFACE_DEFAUT:
                print(
                    f"⚠ {t('The service will be reachable from other machines.')}"
                )
                if not self._ext_exposition_confirmee(cle):
                    continue
            return interface

    def _ext_exposition_confirmee(self, cle):
        """True si l'interface du service peut s'exposer : sans garde
        (exposition_confirmee), l'opérateur le confirme."""
        if cle == "wec":
            return self._ext_wec_exposer()
        fiche = et.registre().get(cle)
        if fiche and fiche.service and fiche.service.exposition_confirmee:
            return self._ext_exposer(cle)
        return True

    def _ext_wec_exposer(self):
        """La mise en garde de l'interface web du collecteur exposée."""
        print(
            f"⚠ {t('The collector web interface has no account and no guard:')}"
        )
        print(
            "  "
            + t(
                "anyone who reaches it drives a browser from this machine,"
                " private networks and other services included."
            )
        )
        print(
            "  "
            + t("Prefer 127.0.0.1, behind a reverse proxy that authenticates.")
        )
        return self._ext_oui(t("Expose it anyway? (y/N): "), False)

    def _ext_refus_port(
        self, cle, interface, port, precedent, deja, reserves, choisis, fiche
    ):
        """« » si `port` convient, sinon la raison, traduite.

        Un port occupé n'est admis que s'il est celui du déploiement et
        qu'un conteneur de son projet tourne : c'est alors lui qui le tient.
        Un port sous 1024 n'est refusé que si le moteur publie sans
        privilège ; un moteur root le publie, et le bind de test, lancé sous
        le compte, ne prouve rien.
        """
        if port in reserves:
            autre, variable = reserves[port]
            return t(
                "Port {port} is recorded for {outil} ({variable})."
            ).format(
                port=port, outil=self._ext_libelle(autre), variable=variable
            )
        if port in choisis.values():
            return t("Port {port} is already chosen above.").format(port=port)
        code = et.port_libre(interface, port)
        if (
            code == "occupe"
            and deja
            and port == precedent
            and any(
                c["etat"] == "running"
                for c in self._ext_conteneurs(fiche, cle)
            )
        ):
            # Le port de ce déploiement-ci, tenu par lui-même : compose le
            # rendra en recréant le conteneur.
            return ""
        if code == "privilegie" and et.publie_en_root(fiche):
            return ""
        return {
            "": "",
            "occupe": t("Port {port} is already in use on {interface}."),
            "adresse_absente": t(
                "{interface} is not an address of this machine."
            ),
            "privilegie": t(
                "Port {port} needs root privileges: choose 1024 or above."
            ),
        }.get(code, t("Port {port} cannot be bound on {interface}.")).format(
            port=port, interface=interface
        )

    def _ext_demander_ports(self, cle, interface, ancien, deja, fiche=None):
        """{variable: port} pour chaque port de l'outil, ou None."""
        reserves = et.ports_reserves(sauf=cle)
        choisis = {}
        for variable, defaut in et.OUTILS[cle]["ports"]:
            precedent = et.valider_port(ancien.get(variable))
            propose = precedent or defaut
            exclus = set(reserves) | set(choisis.values())
            refus = self._ext_refus_port(
                cle,
                interface,
                propose,
                precedent,
                deja,
                reserves,
                choisis,
                fiche,
            )
            if refus:
                print(f"⚠ {refus}")
                propose = (
                    et.port_suivant(interface, propose + 1, exclus) or propose
                )
            while True:
                texte = click.prompt(
                    f"{self._ext_tr(LIBELLES_PORT[variable])}"
                    f" ({t('0 to cancel')})",
                    default=str(propose),
                ).strip()
                if texte == "0":
                    return None
                port = et.valider_port(texte)
                if not port:
                    print(f"❌ {t('Not a port (1 to 65535):')} {texte}")
                    continue
                refus = self._ext_refus_port(
                    cle,
                    interface,
                    port,
                    precedent,
                    deja,
                    reserves,
                    choisis,
                    fiche,
                )
                if not refus:
                    if et.port_libre(interface, port) == "privilegie":
                        message = t(
                            "Port {port} is below 1024: the engine publishes"
                            " it as root, and whether it is free is not"
                            " checked."
                        ).format(port=port)
                        print(f"ℹ {message}")
                    choisis[variable] = port
                    break
                print(f"❌ {refus}")
                suivant = et.port_suivant(interface, port + 1, exclus)
                if suivant:
                    print(t("Next free port: {port}").format(port=suivant))
                    propose = suivant
        return choisis

    def _ext_options_web_check(self, interface, ancien):
        """Les clés d'API facultatives et la liste des hôtes refusés."""
        nouvelles = {}
        if self._ext_oui(t("Configure API keys? (y/N): "), False):
            print(
                t(
                    "Each key unlocks one check. Enter keeps the current value"
                    " or skips, - clears it; nothing is shown as you type."
                )
            )
            for variable, effet in CLES_API_WEB_CHECK:
                etat = t("set") if ancien.get(variable) else t("not set")
                print(f"  {variable} ({etat}) - {t(effet)}")
                valeur = getpass.getpass(f"  {variable}: ").strip()
                if valeur == "-":
                    nouvelles[variable] = None
                elif valeur:
                    try:
                        et.rendre_valeur(valeur)
                    except ValueError:
                        print(
                            f"  ❌ {t('Unsupported character: key left as it was.')}"
                        )
                        continue
                    nouvelles[variable] = valeur
        if interface != et.INTERFACE_DEFAUT:
            # Une liste complétée à la main garde ses entrées : les réseaux
            # privés s'y ajoutent, rien ne s'y retire.
            nouvelles["API_BLOCKED_HOSTS"] = et.fusionner_hotes(
                ancien.get("API_BLOCKED_HOSTS")
            )
            print(
                f"ℹ {t('API_BLOCKED_HOSTS refuses the private networks:')}"
                f" {nouvelles['API_BLOCKED_HOSTS']}"
            )
            print(
                "  "
                + t(
                    "web-check compares the NAME typed, not the address it"
                    " resolves to, and ignores IPv6 ranges: the guard is"
                    " partial."
                )
            )
        elif ancien.get("API_BLOCKED_HOSTS") == et.HOTES_PRIVES:
            # La liste que ce menu avait posée pour une exposition au
            # réseau ; une liste écrite à la main reste.
            nouvelles["API_BLOCKED_HOSTS"] = None
        return nouvelles

    def _ext_options_service(self, fiche, cle, interface, ports, ancien):
        """Les secrets tirés une fois et les variables calculées d'un
        service générique ; None si l'opérateur renonce.

        Un secret absent du .env alors qu'un volume du projet existe ne se
        tire pas sans confirmation : le volume garde le secret de son
        premier démarrage, que le nouveau ne rouvrirait pas.
        """
        service = et.registre()[cle].service
        nouvelles = {}
        manquants = [s for s in service.secrets if not ancien.get(s.variable)]
        if manquants:
            volumes = container_runtime.ressources_projet(
                fiche, service.projet, lanceur=et.lancer_silencieux
            ).get("volume", [])
            if volumes:
                print(
                    "⚠ "
                    + t(
                        "A volume of an earlier deployment exists, and the"
                        " secrets it was created with left with the"
                        " configuration:"
                    )
                    + f" {', '.join(volumes)}"
                )
                print(
                    "  "
                    + t(
                        "Delete the volumes first (Delete data), or the"
                        " service may not start."
                    )
                )
                if not self._ext_oui(t("Deploy anyway? (y/N): "), False):
                    return None
            for secret in manquants:
                nouvelles[secret.variable] = et.mot_de_passe(
                    secret.longueur, secret.alphabet
                )
        if service.env:
            hote = et.adresse_cliente(interface)
            nouvelles.update(
                service.env(
                    {
                        "interface": interface,
                        "ports": dict(ports),
                        "ancien": dict(ancien),
                        "url": f"http://{hote}:{ports[service.port_web]}/",
                    }
                )
                or {}
            )
        return nouvelles

    def _ext_avertir_asqatasun(self):
        """Les trois mises en garde d'Asqatasun, puis la confirmation."""
        print(
            f"⚠ {t('Asqatasun 6 is a release candidate (6.0.0-rc.10 pinned).')}"
        )
        if et.architecture_amd64():
            print(
                f"ℹ {t('Its images exist for amd64 only, which this machine is.')}"
            )
        else:
            print(
                "⚠ "
                + t(
                    "Its images exist for amd64 only; this machine would run"
                    " them under emulation, if at all."
                )
            )
        disponible = et.memoire()
        besoin = octets(et.ASQATASUN_RAM)
        if disponible is None:
            print(
                "ℹ "
                + t(
                    "Available memory unknown; about {besoin} is needed."
                ).format(besoin=besoin)
            )
        else:
            signe = "⚠" if disponible < et.ASQATASUN_RAM else "ℹ"
            print(
                f"{signe} "
                + t(
                    "Available memory: {dispo}, for about {besoin} needed."
                ).format(dispo=octets(disponible), besoin=besoin)
            )
        print(f"ℹ {t('Download: about 1.7 GB compressed, 3.3 GB on disk.')}")
        return self._ext_oui(t("Deploy Asqatasun anyway? (y/N): "), False)

    def _ext_options_asqatasun(self, fiche, interface, ports, ancien):
        """Les secrets, tirés une seule fois, et l'URL publique."""
        nouvelles = {}
        if not ancien.get("ASQATASUN_DB_PASSWORD"):
            volumes = container_runtime.ressources_projet(
                fiche,
                et.OUTILS["asqatasun"]["projet"],
                lanceur=et.lancer_silencieux,
            ).get("volume", [])
            if volumes:
                # Le volume garde le mot de passe de son premier démarrage :
                # un nouveau tirage ne s'y connecterait pas.
                print(
                    "⚠ "
                    + t(
                        "A database volume of an earlier deployment exists,"
                        " and its password left with the configuration:"
                    )
                    + f" {', '.join(volumes)}"
                )
                print(
                    "  "
                    + t(
                        "Delete the volumes first (Delete data), or the server"
                        " will not connect."
                    )
                )
                if not self._ext_oui(t("Deploy anyway? (y/N): "), False):
                    return None
            nouvelles["ASQATASUN_DB_PASSWORD"] = et.mot_de_passe()
        if not ancien.get("ASQATASUN_ADMIN_PASSWORD"):
            nouvelles["ASQATASUN_ADMIN_PASSWORD"] = et.mot_de_passe(24)
        hote = et.adresse_cliente(interface)
        nouvelles["ASQATASUN_WEB_URL"] = (
            f"http://{hote}:{ports['ASQATASUN_WEB_PORT']}/"
        )
        return nouvelles

    def _ext_attendre(self, cle, env):
        """Attend que le service réponde ; rend True s'il répond."""
        delai = DELAIS_PRET.get(cle, 120)
        auth = self._ext_auth(cle, env)
        print(
            t(
                "Waiting for {outil} to answer (up to {n} s, Ctrl+C stops waiting)"
            ).format(outil=self._ext_libelle(cle), n=delai),
            end="",
            flush=True,
        )
        debut = time.monotonic()
        try:
            while time.monotonic() - debut < delai:
                if et.pret(cle, env, auth=auth):
                    print(
                        "\n✅ "
                        + t("Ready after {n} s.").format(
                            n=int(time.monotonic() - debut)
                        )
                    )
                    return True
                time.sleep(3)
                print(".", end="", flush=True)
        except KeyboardInterrupt:
            print(f"\n{t('No longer waiting; the service keeps starting.')}")
            return False
        print(f"\n⚠ {t('No answer within the delay: see Status and logs.')}")
        return False

    def _ext_apres_demarrage(self, fiche, cle, env):
        """Attente, mot de passe d'Asqatasun, puis les adresses.

        Le compte d'Asqatasun n'est annoncé avec le mot de passe du .env que
        si ce dernier a pris : tant que le remplacement n'a pas eu lieu —
        service lent, attente interrompue, requête en échec —, c'est le mot
        de passe public de la documentation qui ouvre le compte, et cela se
        dit.
        """
        pret = self._ext_attendre(cle, env)
        remplace = (
            pret
            and cle == "asqatasun"
            and self._ext_asqatasun_mot_de_passe(fiche, env)
        )
        url = et.url_service(cle, env)
        print(f"🌐 {url}")
        if cle == "asqatasun":
            api = et.url_service(cle, env, "ASQATASUN_API_PORT")
            print(f"  API : {api}")
            if remplace:
                print(
                    f"  {t('Account:')} {et.ASQATASUN_ADMIN} —"
                    f" {t('password: ASQATASUN_ADMIN_PASSWORD in')}"
                    f" {et.chemin_env(cle)}"
                )
            else:
                self._ext_avertir_admin_defaut()
        fiche = et.registre().get(cle)
        service = fiche.service if fiche else None
        if service and service.indice_demarrage:
            print(f"  {self._ext_tr(service.indice_demarrage)}")
        admin = service.admin if service else None
        if admin:
            print(f"  {self._ext_tr(admin.indice)}")
            if admin.variable:
                print(
                    f"  {t('Account:')} {admin.compte or '?'} —"
                    f" {t('password:')} {admin.variable}"
                    f" ({et.chemin_env(cle)})"
                )
        return pret

    def _ext_avertir_admin_defaut(self):
        message = t(
            "The admin account may still accept the public default"
            " password ({compte} / {mdp}): choose Start or Analyse once the"
            " service answers, to replace it."
        ).format(compte=et.ASQATASUN_ADMIN, mdp=et.ASQATASUN_ADMIN_DEFAUT)
        print(f"⚠ {message}")

    def _ext_asqatasun_mot_de_passe(self, fiche, env):
        """Remplace le mot de passe administrateur documenté par celui du
        .env, s'il ne l'est pas déjà.

        La requête passe par l'entrée standard du client MariaDB du
        conteneur, et le mot de passe de la base par MYSQL_PWD : ni l'un ni
        l'autre n'apparaît sur une ligne de commande.
        """
        nouveau = env.get("ASQATASUN_ADMIN_PASSWORD")
        if not nouveau:
            return False
        compte = et.admin_asqatasun(env)
        if compte == "genere":
            return True
        if compte != "defaut":
            message = t(
                "The admin account accepts neither the generated nor the"
                " default password: left as it is."
            )
            print(f"⚠ {message}")
            return False
        fiche = fiche or self._ext_fiche_compose("asqatasun")
        if fiche is None:
            return False
        print(
            t(
                "Replacing the publicly documented admin password by the"
                " generated one..."
            )
        )
        lecture, ecriture = os.pipe()
        try:
            os.write(ecriture, et.sql_mot_de_passe_admin(nouveau).encode())
        finally:
            os.close(ecriture)
        try:
            self._ext_compose(
                fiche,
                "asqatasun",
                [
                    "exec",
                    "-T",
                    "db",
                    "sh",
                    "-c",
                    'MYSQL_PWD="$MARIADB_PASSWORD" exec mariadb -uasqatasun asqatasun',
                ],
                stdin=lecture,
            )
        finally:
            os.close(lecture)
        if et.admin_asqatasun(env) == "genere":
            print(f"✅ {t('Admin password replaced.')}")
            return True
        print(f"⚠ {t('The admin password could not be replaced.')}")
        return False

    # ------------------------------------------------------------------
    # La vie d'un service compose

    def _ext_demarrer(self, cle):
        """up -d du déploiement existant, puis l'attente."""
        if not et.deploye(cle):
            print(
                t("{outil} is not deployed: choose Deploy first.").format(
                    outil=self._ext_libelle(cle)
                )
            )
            return False
        if not self._ext_service_intrusif(cle):
            print(t("Nothing to do."))
            return False
        fiche = self._ext_fiche_compose(cle)
        if fiche is None:
            return False
        if not self._ext_noyau_pret():
            print(t("Nothing to do."))
            return False
        if not self._ext_up(fiche, cle):
            return False
        return self._ext_apres_demarrage(
            fiche, cle, et.lire_env(et.chemin_env(cle))
        )

    def _ext_arreter(self, cle):
        if not et.deploye(cle):
            print(
                t("{outil} is not deployed: choose Deploy first.").format(
                    outil=self._ext_libelle(cle)
                )
            )
            return
        fiche = self._ext_fiche_compose(cle)
        if fiche is not None:
            self._ext_compose(fiche, cle, ["stop"])

    def _ext_etat(self, cle):
        """Le .env sans ses secrets, les conteneurs, puis les journaux."""
        if not et.deploye(cle):
            print(
                t("{outil} is not deployed: choose Deploy first.").format(
                    outil=self._ext_libelle(cle)
                )
            )
            return
        env = et.lire_env(et.chemin_env(cle))
        outil = et.OUTILS[cle]
        print(f"{t('Configuration:')} {et.chemin_env(cle)}")
        for variable in [outil["bind"]] + [v for v, _ in outil["ports"]]:
            print(f"  {variable}={env.get(variable, '?')}")
        fiche = self._ext_fiche_compose(cle)
        if fiche is None:
            return
        # Les conteneurs par le moteur et non par « compose ps » : le « ps »
        # de podman-compose refuse « -a », et sans lui docker compose tait
        # les conteneurs arrêtés. Les deux outils posent l'étiquette.
        projet = et.OUTILS[cle]["projet"]
        self._ext_lancer(
            container_runtime.commande(
                fiche,
                [
                    "ps",
                    "-a",
                    "--filter",
                    f"label={container_runtime.ETIQ_PROJET}={projet}",
                ],
            )
        )
        self._ext_compose(fiche, cle, ["logs", "--tail", "40"])

    def _ext_ouvrir(self, cle):
        """L'adresse du service, ouverte au navigateur quand il y en a un."""
        if not et.deploye(cle):
            print(
                t("{outil} is not deployed: choose Deploy first.").format(
                    outil=self._ext_libelle(cle)
                )
            )
            return
        env = et.lire_env(et.chemin_env(cle))
        url = et.url_service(cle, env)
        if not et.pret(cle, env, auth=self._ext_auth(cle, env), delai=2):
            print(
                t("{outil} does not answer.").format(
                    outil=self._ext_libelle(cle)
                )
            )
            if self._ext_oui(t("Start it now? (Y/n): "), True):
                self._ext_demarrer(cle)
        print(f"🌐 {url}")
        ouvreur = "open" if sys.platform == "darwin" else "xdg-open"
        graphique = sys.platform == "darwin" or bool(
            os.environ.get("DISPLAY") or os.environ.get("WAYLAND_DISPLAY")
        )
        if graphique and shutil.which(ouvreur):
            subprocess.Popen(
                [ouvreur, url],
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                start_new_session=True,
            )
        else:
            print(
                t("No graphical browser here: open the address above by hand.")
            )

    def _ext_service_pret(self, cle):
        """Le .env d'un service qui répond — démarré au besoin —, ou None."""
        libelle = self._ext_libelle(cle)
        if not et.deploye(cle):
            print(
                t("{outil} is not deployed: choose Deploy first.").format(
                    outil=libelle
                )
            )
            return None
        env = et.lire_env(et.chemin_env(cle))
        if et.pret(cle, env, auth=self._ext_auth(cle, env)):
            if cle == "asqatasun" and not self._ext_asqatasun_mot_de_passe(
                None, env
            ):
                self._ext_avertir_admin_defaut()
                return None
            return env
        print(t("{outil} does not answer.").format(outil=libelle))
        if not self._ext_oui(t("Start it now? (Y/n): "), True):
            return None
        return env if self._ext_demarrer(cle) else None

    def _ext_analyser(self, cle):
        if cle not in ("web_check", "asqatasun"):
            return self._ext_service_analyser(cle)
        env = self._ext_service_pret(cle)
        if env is None:
            return
        url = self._ext_demander_url()
        if not url:
            return
        if cle == "web_check":
            self._ext_analyse_web_check(env, url)
        else:
            self._ext_analyse_asqatasun(env, url)

    def _ext_analyse_web_check(self, env, url):
        """Tous les contrôles de web-check, en un rapport JSON."""
        api = (
            et.url_service("web_check", env)
            + "api?"
            + urllib.parse.urlencode({"url": url})
        )
        print(
            t(
                "Running every web-check check on {url}; this can take a few minutes."
            ).format(url=url)
        )
        code, corps = et.requete(api, delai=600)
        donnees = et.json_ou_none(corps)
        if code != 200 or not isinstance(donnees, dict):
            print(f"❌ {t('web-check answered with code')} {code}")
            print(corps[:300].decode("utf-8", "replace"))
            return
        chemin = et.ecrire_json(
            et.souche_rapport("web_check", url) + ".json", donnees
        )
        sautes = sum(
            1
            for v in donnees.values()
            if isinstance(v, dict) and "skipped" in v
        )
        erreurs = sum(
            1 for v in donnees.values() if isinstance(v, dict) and "error" in v
        )
        print(
            t("{n} checks, {s} skipped, {e} in error.").format(
                n=len(donnees), s=sautes, e=erreurs
            )
        )
        print(f"✅ {t('Report:')} {chemin}")

    def _ext_analyse_asqatasun(self, env, url):
        """Un audit de page, suivi jusqu'au bout ; JSON et CSV."""
        rang = self._container_choix_numerote(
            t("Referential:"), list(et.REFERENTIELS), defaut="1"
        )
        if rang is None:
            return
        referentiel = et.REFERENTIELS[rang]
        rang = self._container_choix_numerote(
            t("Level:"), list(et.NIVEAUX), defaut="2"
        )
        if rang is None:
            return
        niveau = et.NIVEAUX[rang]
        auth = self._ext_auth("asqatasun", env)
        api = (
            et.url_service("asqatasun", env, "ASQATASUN_API_PORT") + "api/v0/"
        )
        code, corps = et.requete(
            api + "audit/page/run",
            auth=auth,
            methode="POST",
            corps=et.corps_audit(url, referentiel, niveau),
            delai=60,
        )
        ident = et.json_ou_none(corps)
        if code not in (200, 201) or not isinstance(ident, int):
            print(f"❌ {t('Asqatasun answered with code')} {code}")
            print(corps[:300].decode("utf-8", "replace"))
            if code == 400:
                print(
                    "  "
                    + t(
                        "A private or local address needs"
                        " ASQATASUN_ALLOW_PRIVATE_IPS=true in the .env, then"
                        " Start."
                    )
                )
            return
        print(
            t(
                "Audit {id} launched; following it (Ctrl+C stops following,"
                " not the audit)."
            ).format(id=ident)
        )
        debut, statut, donnees = time.monotonic(), None, None
        try:
            while time.monotonic() - debut < DELAI_AUDIT:
                code, corps = et.requete(f"{api}audit/{ident}", auth=auth)
                donnees = et.json_ou_none(corps)
                # Une erreur Spring porte aussi un « status », numérique :
                # seul l'état d'un audit est une chaîne.
                nouveau = (
                    donnees.get("status")
                    if isinstance(donnees, dict)
                    and isinstance(donnees.get("status"), str)
                    else None
                )
                if nouveau != statut:
                    statut = nouveau
                    print(f"  {int(time.monotonic() - debut):>4} s  {statut}")
                if statut in et.STATUTS_FINAUX:
                    break
                time.sleep(PAS_AUDIT)
        except KeyboardInterrupt:
            print(
                "\n"
                + t(
                    "No longer following. Audit {id} keeps running in"
                    " Asqatasun."
                ).format(id=ident)
            )
            return
        if statut not in et.STATUTS_FINAUX:
            print(f"⚠ {t('The audit did not finish within the delay.')}")
            return
        souche = et.souche_rapport("asqatasun", url)
        print(f"✅ {t('Report:')} {et.ecrire_json(souche + '.json', donnees)}")
        if statut == "COMPLETED":
            code, corps = et.requete(
                f"{api}audit/{ident}/tests", auth=auth, delai=60
            )
            if code == 200:
                with open(souche + ".csv", "wb") as fichier:
                    fichier.write(corps)
                print(f"✅ {t('Report:')} {souche}.csv")
            sujet = donnees.get("subject") or {}
            print(
                "  "
                + t("Grade:")
                + f" {sujet.get('grade', '?')} — {sujet.get('mark', '?')} %"
            )

    def _ext_retirer(self, cle):
        """compose down, données gardées, puis la question de les effacer."""
        if not et.deploye(cle):
            print(
                t("{outil} is not deployed: choose Deploy first.").format(
                    outil=self._ext_libelle(cle)
                )
            )
            return
        fiche = self._ext_fiche_compose(cle)
        if fiche is None:
            return
        print(
            t(
                "Stops and deletes the containers; volumes, images,"
                " configuration and reports are kept."
            )
        )
        if self._ext_compose(fiche, cle, ["down"]) != 0:
            print(f"❌ {t('compose down failed.')}")
            return
        print(f"✅ {t('Containers removed.')}")
        if self._ext_oui(
            t(
                "Delete data too (volumes, images, configuration, reports)? (y/N): "
            ),
            False,
        ):
            self._ext_supprimer_donnees(cle, fiche=fiche)

    # ------------------------------------------------------------------
    # L'effacement des données

    def _ext_elements(self, cles, fiches, coches=True):
        """Les données des outils `cles`, une entrée par catégorie.

        `fiches` donne, par outil, les moteurs où chercher ses volumes et
        ses images (_ext_fiches_outil). Chaque entrée : {"cle",
        "categorie", "cibles", "taille", "coche", "fiche"}. `cibles` sont
        des chemins, des noms de volume ou des images selon la catégorie ;
        une taille None reste inconnue ; « fiche » est le moteur qui porte
        un volume ou une image, None pour un fichier.

        Les rapports et les scripts de l'opérateur ne sont jamais
        pré-cochés. La configuration d'un
        service déployé ne l'est pas quand aucun moteur ne répond : ses
        conteneurs ne se vérifient pas.
        """
        elements = []
        for cle in cles:
            outil = et.OUTILS[cle]
            for fiche in fiches.get(cle) or []:
                if outil["projet"]:
                    volumes = container_runtime.ressources_projet(
                        fiche, outil["projet"], lanceur=et.lancer_silencieux
                    ).get("volume", [])
                    if volumes:
                        tailles = [et.taille_volume(fiche, v) for v in volumes]
                        elements.append(
                            {
                                "cle": cle,
                                "categorie": "volumes",
                                "cibles": volumes,
                                "taille": None
                                if None in tailles
                                else sum(tailles),
                                "fiche": fiche,
                            }
                        )
                images = [
                    i for i in outil["images"] if et.image_presente(fiche, i)
                ]
                if images:
                    tailles = [et.taille_image(fiche, i) for i in images]
                    elements.append(
                        {
                            "cle": cle,
                            "categorie": "images",
                            "cibles": images,
                            "taille": None
                            if None in tailles
                            else sum(tailles),
                            "fiche": fiche,
                        }
                    )
            for groupe in et.categories_fichiers(cle):
                elements.append(
                    {
                        "cle": cle,
                        "categorie": groupe["categorie"],
                        "cibles": groupe["chemins"],
                        "taille": groupe["taille"],
                        "fiche": None,
                    }
                )
        for element in elements:
            cle = element["cle"]
            aveugle = (
                element["categorie"] == "config"
                and et.OUTILS[cle]["projet"]
                and not fiches.get(cle)
                and et.deploye(cle)
            )
            element["coche"] = bool(
                coches
                and element["categorie"] not in ("rapports", "scenarios")
                and not aveugle
            )
        return elements

    def _ext_libelle_element(self, element):
        taille = (
            octets(element["taille"]) if element["taille"] is not None else "?"
        )
        # Un chemin se reconnaît à son nom ; un volume et une image se
        # désignent en entier.
        cibles = [
            c
            if element["categorie"] in ("volumes", "images")
            else os.path.basename(c)
            for c in element["cibles"]
        ]
        detail = ", ".join(cibles[:4]) + (" …" if len(cibles) > 4 else "")
        categorie = t(LIBELLES_CATEGORIE[element["categorie"]])
        if element.get("fiche"):
            categorie += f" ({element['fiche']['moteur']})"
        return (
            f"{taille:>10}  {self._ext_libelle(element['cle'])} — "
            f"{categorie} : {detail}"
        )

    def _ext_cocher(self, titre, elements):
        """Les rangs cochés, au formulaire plein écran ou en ligne ; None
        si on annule."""
        libelles = [self._ext_libelle_element(e) for e in elements]
        coches = [e["coche"] for e in elements]
        if sys.stdin.isatty() and sys.stdout.isatty():
            choix = formulaire_cases(titre, libelles, coches)
            if choix != "sans-tui":
                return choix
        for rang, (libelle, coche) in enumerate(zip(libelles, coches), 1):
            print(f"  [{rang}] {'☑' if coche else '☐'} {libelle}")
        reponse = input(
            t(
                "Numbers to delete (e.g. 1,3), Enter for the checked ones,"
                " c to cancel: "
            )
        ).strip()
        if reponse.lower() == "c":
            return None
        if not reponse:
            return [i for i, coche in enumerate(coches) if coche]
        rangs = container_runtime.lire_selection(reponse, len(elements))
        if rangs is None:
            print(t("Command not found !"))
        return rangs

    def _ext_sans_moteur(self, cles):
        """Dit pourquoi des volumes et des images manquent au formulaire."""
        for cle in cles:
            retenu = et.lu(cle, "moteur")
            if retenu:
                message = t(
                    "{outil} was deployed with {moteur}, which does not"
                    " answer: its volumes and images are not listed."
                ).format(outil=self._ext_libelle(cle), moteur=retenu)
                print(f"⚠ {message}")
        if not any(et.lu(cle, "moteur") for cle in cles):
            message = t(
                "No container engine answers: volumes and images are not"
                " listed."
            )
            print(f"ℹ {message}")

    def _ext_supprimer_donnees(self, cle, fiche=None):
        """Le formulaire d'effacement d'un outil, puis la purge par âge."""
        fiches = {
            cle: [fiche] if fiche is not None else self._ext_fiches_outil(cle)
        }
        if not fiches[cle]:
            self._ext_sans_moteur([cle])
        self._ext_effacer(
            t("Delete data"), [cle], self._ext_elements([cle], fiches), fiches
        )

    def _ext_nettoyer(self):
        """La vue d'ensemble : les données de tous les outils, rien de coché."""
        cles = list(et.OUTILS)
        etats = container_runtime.etats()
        fiches = {cle: self._ext_fiches_outil(cle, etats) for cle in cles}
        muets = [cle for cle in cles if not fiches[cle]]
        if muets:
            self._ext_sans_moteur(muets)
        self._ext_effacer(
            t("Clean up"),
            cles,
            self._ext_elements(cles, fiches, coches=False),
            fiches,
        )

    def _ext_effacer(self, titre, cles, elements, fiches):
        """Le formulaire, les gardes, l'effacement, puis la purge par âge.

        Annuler le formulaire annule tout l'écran, purge comprise.
        """
        if not elements:
            print(t("No data to delete."))
            return
        choisis = self._ext_cocher(titre, elements)
        if choisis is None:
            return
        if choisis:
            retenus = [elements[i] for i in choisis]
            retenus = self._ext_gardes(retenus, fiches)
            if retenus and self._ext_oui(
                t("Delete the {n} checked item(s)? (y/N): ").format(
                    n=len(retenus)
                ),
                False,
            ):
                for element in retenus:
                    self._ext_effacer_element(element)
            elif not retenus:
                print(t("Nothing to do."))
        self._ext_purger(cles)

    def _ext_gardes(self, retenus, fiches):
        """Écarte ce qui ne s'efface pas sans danger ; rend le reste.

        Les volumes, les images et la configuration d'un service dont des
        conteneurs existent, sur l'un des moteurs de `fiches`, attendent un
        « down », proposé ici : un volume ou une image tenus par un
        conteneur, même arrêté, refusent de partir, et effacer le fichier
        compose laisserait des conteneurs qu'aucune commande ne viserait
        plus. Quand aucun moteur ne répond, ces conteneurs ne se voient
        pas : effacer la configuration d'un service déployé se confirme. La
        configuration d'Asqatasun sans ses volumes perd le mot de passe de
        la base qu'ils gardent : cela se confirme aussi.
        """
        gardes = []
        par_outil = {}
        for element in retenus:
            par_outil.setdefault(element["cle"], []).append(element)
        sensibles = ("volumes", "config", "images")
        for cle, elements in par_outil.items():
            libelle = self._ext_libelle(cle)
            projet = et.OUTILS[cle]["projet"]
            moteurs = fiches.get(cle) or []
            categories = {e["categorie"] for e in elements}
            if projet and not moteurs and "config" in categories:
                if et.deploye(cle):
                    message = t(
                        "No engine answers without a password: whether"
                        " containers of {outil} still run cannot be checked."
                        " Without its configuration, Stop and Remove would"
                        " no longer reach them."
                    ).format(outil=libelle)
                    print(f"⚠ {message}")
                    if not self._ext_oui(
                        t("Delete the configuration anyway? (y/N): "), False
                    ):
                        elements = [
                            e for e in elements if e["categorie"] != "config"
                        ]
                        categories = {e["categorie"] for e in elements}
            for fiche in moteurs if projet else []:
                if not categories & set(sensibles):
                    break
                if not self._ext_conteneurs(fiche, cle):
                    continue
                message = t("Containers of {outil} exist.").format(
                    outil=libelle
                )
                print(f"⚠ {message} ({fiche['moteur']})")
                if not (
                    et.deploye(cle)
                    and self._ext_oui(
                        t("Remove them first (compose down)? (Y/n): "),
                        True,
                    )
                    and self._ext_composable(fiche) is not None
                    and self._ext_compose(fiche, cle, ["down"]) == 0
                ):
                    print(
                        t(
                            "Volumes, images and configuration of {outil}"
                            " kept."
                        ).format(outil=libelle)
                    )
                    elements = [
                        e for e in elements if e["categorie"] not in sensibles
                    ]
                    categories = {e["categorie"] for e in elements}
            if (
                cle == "asqatasun"
                and "config" in categories
                and "volumes" not in categories
                and any(
                    container_runtime.ressources_projet(
                        fiche, projet, lanceur=et.lancer_silencieux
                    ).get("volume")
                    for fiche in moteurs
                )
            ):
                message = t(
                    "The database volume keeps a password that only the"
                    " configuration knows: without it, the next deployment"
                    " will not connect."
                )
                print(f"⚠ {message}")
                if not self._ext_oui(
                    t("Delete the configuration anyway? (y/N): "), False
                ):
                    elements = [
                        e for e in elements if e["categorie"] != "config"
                    ]
            gardes.extend(elements)
        return gardes

    def _ext_effacer_element(self, element):
        cle, categorie = element["cle"], element["categorie"]
        fiche = element.get("fiche")
        if categorie == "volumes":
            self._ext_lancer(
                container_runtime.commande(
                    fiche, ["volume", "rm", *element["cibles"]]
                )
            )
        elif categorie == "images":
            self._ext_lancer(
                container_runtime.commande(fiche, ["rmi", *element["cibles"]])
            )
        else:
            for chemin in element["cibles"]:
                ok = et.effacer(chemin)
                print(f"  {'🗑' if ok else '❌'} {chemin}")
            if categorie == "install":
                # Le mode qui reposait sur cette installation n'a plus de
                # sens : il se redemandera.
                fiche = et.registre()[cle]
                locaux = [m.nom for m in fiche.modes if m.TYPE in TYPES_LOCAUX]
                if et.mode_retenu(cle) in locaux:
                    et.retenir(cle, mode=None, node=None)
            elif categorie == "config" and et.lu(cle, "moteur"):
                # Sans configuration, plus de déploiement : le prochain
                # choisira son moteur.
                et.retenir(cle, moteur=None)

    def _ext_purger(self, cles):
        """Propose d'effacer les rapports plus vieux que N jours."""
        if not any(et.rapports(cle) for cle in cles):
            return
        if not self._ext_oui(
            t("Delete the reports older than a number of days? (y/N): "), False
        ):
            return
        jours = self._ext_demander_entier(t("Days"), JOURS_PURGE, minimum=0)
        if jours is None:
            return
        vieux = [r for cle in cles for r in et.rapports_plus_vieux(cle, jours)]
        if not vieux:
            print(t("No report older than {n} days.").format(n=jours))
            return
        total = sum(r["taille"] for r in vieux)
        for rapport in vieux:
            print(f"  {octets(rapport['taille']):>10}  {rapport['chemin']}")
        if self._ext_oui(
            t("Delete these {n} report(s), {taille}? (y/N): ").format(
                n=len(vieux), taille=octets(total)
            ),
            False,
        ):
            for rapport in vieux:
                et.effacer(rapport["chemin"])
            print(f"✅ {t('Reports deleted.')}")

    # ------------------------------------------------------------------
    # testssl.sh

    def _ext_testssl_etats(self, fiche):
        """{mode: (utilisable, description)} des trois modes."""
        systeme = et.binaire_testssl_systeme()
        version = et.version_testssl(systeme)
        if not systeme:
            paquet = (False, t("absent"))
        elif et.version_suffisante(version):
            paquet = (True, f"{systeme} {version}")
        else:
            paquet = (
                False,
                f"{systeme} {version or '?'} — {t('3.2 or later is needed')}",
            )
        source = et.binaire_testssl_sources()
        if not source:
            sources = (False, t("not cloned"))
        elif not et.outil_dns():
            sources = (
                False,
                f"{source} — {t('no DNS tool (dig, host, drill, nslookup)')}",
            )
        else:
            sources = (True, f"{source} {et.version_testssl(source) or '?'}")
        if fiche is None:
            conteneur = (False, t("no container engine answers"))
        elif et.image_presente(fiche, et.IMAGE_TESTSSL):
            conteneur = (True, f"{fiche['moteur']} — {et.IMAGE_TESTSSL}")
        else:
            conteneur = (
                True,
                f"{fiche['moteur']} — {t('image pulled on first use')}",
            )
        return {"package": paquet, "source": sources, "container": conteneur}

    def _ext_testssl_installer(self):
        fiche = self._ext_fiche_silencieuse()
        etats = self._ext_testssl_etats(fiche)
        actuel = et.mode_retenu("testssl")
        libelles = []
        for mode in et.MODES["testssl"]:
            ok, detail = etats[mode]
            marque = " ◀" if mode == actuel else ""
            libelles.append(
                f"{t(LIBELLES_MODE[mode])} — {'✅' if ok else '·'} {detail}{marque}"
            )
        print(
            t(
                "system package: sudo, the distribution's version; sources: a"
                " shallow clone of branch 3.2 in"
                " private/external_tools/testssl/, no sudo; container: the"
                " published image."
            )
        )
        defaut = et.MODES["testssl"].index(actuel) + 1 if actuel else 1
        rang = self._container_choix_numerote(
            t("Mode:"), libelles, defaut=str(defaut)
        )
        if rang is None:
            return
        mode = et.MODES["testssl"][rang]
        installer = {
            "package": self._ext_testssl_paquet,
            "source": self._ext_testssl_sources,
            "container": self._ext_testssl_conteneur,
        }[mode]
        if installer():
            et.retenir("testssl", mode=mode)
            print(f"✅ {t('Mode remembered:')} {t(LIBELLES_MODE[mode])}")

    def _ext_testssl_paquet(self):
        systeme = et.binaire_testssl_systeme()
        version = et.version_testssl(systeme)
        if systeme and et.version_suffisante(version):
            print(f"✅ {systeme} {version}")
            return True
        if systeme:
            print(
                f"⚠ {systeme} {version or '?'} — "
                + t(
                    "3.2 or later is needed; the package of this distribution"
                    " may be too old: sources or container then."
                )
            )
        if sys.platform == "darwin":
            print(t("macOS: brew install testssl"))
            return False
        famille = todo_install.family()
        paquets, _ = todo_install.resolve(
            ["testssl"],
            commun=et.TESTSSL_PAQUETS,
            par_famille=et.TESTSSL_PAQUETS_FAMILLE,
            famille=famille,
        )
        if famille == "dnf":
            print(
                f"ℹ {t('On RHEL and its derivatives, the package comes from EPEL.')}"
            )
        code = todo_install.ask_and_install(
            self.execute,
            todo_install.install_steps(paquets, famille=famille),
            t("Install the testssl.sh package? (y/N): "),
            self._is_yes,
        )
        if code is None:
            print(t("Sources or container work without a package manager."))
            return False
        if code:
            self._ext_echec_paquet(code, famille)
            return False
        systeme = et.binaire_testssl_systeme()
        version = et.version_testssl(systeme)
        if not systeme:
            print(f"❌ {t('testssl is still not on the PATH.')}")
            return False
        if not et.version_suffisante(version):
            print(
                f"⚠ {systeme} {version or '?'} — "
                + t("3.2 or later is needed: choose sources or container.")
            )
            return False
        print(f"✅ {systeme} {version}")
        return True

    def _ext_testssl_sources(self):
        if not shutil.which("git"):
            print(f"❌ {t('git is missing.')}")
            return False
        src = et.sources_testssl()
        if os.path.isdir(os.path.join(src, ".git")):
            cmd = ["git", "-C", src, "pull", "--ff-only"]
        else:
            et.creer_dossier_prive(et.chemin_prive("testssl"))
            cmd = [
                "git",
                "clone",
                "--depth",
                "1",
                "--branch",
                et.TESTSSL_BRANCHE,
                et.TESTSSL_DEPOT,
                src,
            ]
        if self._ext_lancer(cmd) != 0:
            print(f"❌ {t('The clone failed.')}")
            return False
        binaire = et.binaire_testssl_sources()
        if not binaire:
            print(f"❌ {t('testssl.sh is missing from the clone.')}")
            return False
        print(f"✅ {binaire} {et.version_testssl(binaire) or '?'}")
        if not self._ext_testssl_dns():
            print(
                "❌ "
                + t(
                    "Without a DNS tool the sources mode cannot analyse:"
                    " mode not remembered."
                )
            )
            return False
        return True

    def _ext_testssl_dns(self):
        """Propose l'outil DNS sans lequel testssl.sh lancé depuis ses
        sources s'arrête ; rend True s'il est là.

        Le paquet de la distribution le tire en dépendance ; le clone, non.
        """
        if et.outil_dns():
            return True
        print(
            "⚠ "
            + t(
                "testssl.sh needs dig, host, drill or nslookup, and none is on"
                " the PATH."
            )
        )
        famille = todo_install.family()
        paquets, _ = todo_install.resolve(
            ["dig"],
            commun=et.DNS_PAQUETS,
            par_famille=et.DNS_PAQUETS_FAMILLE,
            famille=famille,
        )
        code = todo_install.ask_and_install(
            self.execute,
            todo_install.install_steps(paquets, famille=famille),
            t("Install the DNS tools package? (y/N): "),
            self._is_yes,
        )
        if code:
            self._ext_echec_paquet(code, famille)
        return bool(et.outil_dns())

    def _ext_echec_paquet(self, code, famille):
        """Dit l'échec d'une installation par paquet et sa cause probable.

        Le gestionnaire a déjà écrit son erreur ; cette ligne la rattache à
        l'étape et, sous pacman, nomme le cas courant : des index périmés
        (mise à jour complète refusée) donnent un 404 au téléchargement.
        """
        print(
            "❌ "
            + t("The package installation failed (code {code}).").format(
                code=code
            )
        )
        if famille == "pacman":
            print(
                "  "
                + t(
                    "pacman: a 404 on download means stale package indexes;"
                    " accept the system upgrade, or choose sources or"
                    " container."
                )
            )

    def _ext_testssl_conteneur(self):
        fiche = self._ext_fiche()
        if fiche is None:
            return False
        return (
            self._ext_lancer(
                container_runtime.commande(fiche, ["pull", et.IMAGE_TESTSSL])
            )
            == 0
        )

    def _ext_mode_ou_installer(self, cle, installer):
        """Le mode retenu, ou celui que l'installation propose de choisir."""
        mode = et.mode_retenu(cle)
        if mode:
            return mode
        print(t("No mode chosen yet."))
        if self._ext_oui(t("Choose it now? (Y/n): "), True):
            installer()
        return et.mode_retenu(cle)

    def _ext_testssl_analyser(self):
        mode = self._ext_mode_ou_installer(
            "testssl", self._ext_testssl_installer
        )
        if not mode:
            return
        texte = click.prompt(
            t("Host to analyse (host, host:port or https URL; 0 to cancel)")
        ).strip()
        if texte == "0":
            return
        cible = et.valider_cible_tls(texte)
        if not cible:
            print(f"❌ {t('Not a host:')} {texte}")
            return
        severite = (
            click.prompt(
                t(
                    "Minimum severity in the JSON (LOW, MEDIUM, HIGH,"
                    " CRITICAL; Enter for all)"
                ),
                default="",
                show_default=False,
            )
            .strip()
            .upper()
        )
        if severite and severite not in et.SEVERITES:
            print(f"❌ {t('Unknown severity:')} {severite}")
            return
        souche = et.souche_rapport("testssl", cible)
        if mode == "container":
            fiche = self._ext_fiche()
            if fiche is None:
                return
            nom = os.path.basename(souche)
            cmd = et.commande_conteneur(
                fiche,
                et.IMAGE_TESTSSL,
                et.arguments_testssl(
                    cible,
                    f"/reports/{nom}.json",
                    f"/reports/{nom}.html",
                    severite or None,
                ),
                montages=[(et.chemin_rapports("testssl"), "/reports")],
            )
        else:
            binaire = (
                et.binaire_testssl_systeme()
                if mode == "package"
                else et.binaire_testssl_sources()
            )
            if not binaire:
                print(
                    "❌ "
                    + t(
                        "testssl.sh of the remembered mode is missing: choose"
                        " Install."
                    )
                )
                return
            cmd = [binaire] + et.arguments_testssl(
                cible, souche + ".json", souche + ".html", severite or None
            )
        if mode == "source" and not self._ext_testssl_dns():
            return
        print(t("The analysis takes one to a few minutes."))
        code = self._ext_lancer(cmd)
        if code != 0:
            print(
                "⚠ "
                + t(
                    "testssl.sh ended with code {code}: the report may be"
                    " incomplete."
                ).format(code=code)
            )
        produits = [
            souche + e
            for e in (".json", ".html")
            if os.path.exists(souche + e)
        ]
        for chemin in produits:
            print(f"✅ {t('Report:')} {chemin}")
        if not produits:
            print(
                f"❌ {t('No report written (code {code}).').format(code=code)}"
            )

    def _ext_testssl_version(self):
        mode = et.mode_retenu("testssl")
        print(
            t("Current mode:")
            + f" {t(LIBELLES_MODE[mode]) if mode else t('none chosen')}"
        )
        fiche = self._ext_fiche_silencieuse()
        for nom, (ok, detail) in self._ext_testssl_etats(fiche).items():
            print(
                f"  {'✅' if ok else '·'} {t(LIBELLES_MODE[nom])} : {detail}"
            )
        if (
            mode == "container"
            and fiche
            and et.image_presente(fiche, et.IMAGE_TESTSSL)
        ):
            code, sortie = et.lancer_silencieux(
                et.commande_conteneur(fiche, et.IMAGE_TESTSSL, ["--version"]),
                timeout=60,
            )
            print(
                f"  {et.IMAGE_TESTSSL} : {et.lire_version_testssl(sortie) or '?'}"
            )

    # ------------------------------------------------------------------
    # Website Evidence Collector

    def _ext_wec_installer(self):
        """Le mode, demandé à chaque fois, conséquences dites."""
        node = et.version_node()
        fiche = self._ext_fiche_silencieuse("wec")
        minimum = ".".join(map(str, et.NODE_MINIMUM))
        print(f"[1] {t(LIBELLES_MODE['npm'])}")
        print(
            "    - "
            + t(
                "installs into private/external_tools/wec/npm: nothing in"
                " ~/.npmrc, nothing global"
            )
        )
        print(
            "    - "
            + t(
                "about 165 MB of packages; the browser is the distribution's"
                " Chromium, never a downloaded Chrome"
            )
        )
        if node and node >= et.NODE_MINIMUM:
            print(f"    - Node {'.'.join(map(str, node))} ≥ {minimum} ✅")
        elif shutil.which("mise"):
            print(
                "    - "
                + t(
                    "Node {min} or later is missing: mise exec node@24 will"
                    " install Node 24 under your account"
                    " (~/.local/share/mise)."
                ).format(min=minimum)
            )
        else:
            print(
                "    - "
                + t(
                    "Node {min} or later is missing, and mise too: install one"
                    " of them first."
                ).format(min=minimum)
            )
        installe = et.binaire_wec()
        print(
            "    - "
            + (
                t("npm project installed")
                if installe
                else t("npm project not installed")
            )
        )
        print(f"[2] {t(LIBELLES_MODE['container'])}")
        print(
            "    - "
            + t(
                "an image of about 530 MB compressed, 1.35 GB on disk,"
                " testssl.sh included"
            )
        )
        if fiche is None:
            print(f"    - {t('no container engine answers')}")
        elif et.image_presente(fiche, et.IMAGE_WEC):
            print(f"    - {fiche['moteur']} — {t('image present')}")
        else:
            print(f"    - {fiche['moteur']} — {t('image not pulled yet')}")
        actuel = et.mode_retenu("wec")
        defaut = et.MODES["wec"].index(actuel) + 1 if actuel else 1
        rang = self._container_choix_numerote(
            t("Mode:"),
            [t(LIBELLES_MODE[m]) for m in et.MODES["wec"]],
            defaut=str(defaut),
        )
        if rang is None:
            return
        mode = et.MODES["wec"][rang]
        ok = (
            self._ext_wec_npm() if mode == "npm" else self._ext_wec_conteneur()
        )
        if ok:
            et.retenir("wec", mode=mode)
            print(f"✅ {t('Mode remembered:')} {t(LIBELLES_MODE[mode])}")

    def _ext_wec_npm(self):
        """Le projet npm isolé, sans navigateur téléchargé : le collecteur
        pilote le Chromium de la distribution (environnement_npm), et un
        Chrome for Testing resté dans et.cache_navigateur_npm s'efface."""
        node = et.version_node()
        if node and node >= et.NODE_MINIMUM and shutil.which("npm"):
            choix = "systeme"
        elif shutil.which("mise"):
            print(
                "⚠ "
                + t(
                    "mise exec node@24 will provide Node: it installs Node 24"
                    " under your account on first use."
                )
            )
            if not self._ext_oui(t("Use mise? (Y/n): "), True):
                return False
            choix = "mise"
        elif self._ext_fiche_silencieuse("wec") is not None:
            print(
                t(
                    "Node is too old and mise is missing: choose the container"
                    " mode, an engine answers here."
                )
            )
            return False
        else:
            print(
                t(
                    "Install Node.js {min} or later (with npm), or mise, or"
                    " Docker or Podman."
                ).format(min=".".join(map(str, et.NODE_MINIMUM)))
            )
            return False
        dossier = et.creer_dossier_prive(et.dossier_npm())
        cache = et.cache_navigateur_npm()
        if os.path.lexists(cache):
            if et.effacer(cache):
                texte = t("Downloaded browser removed, Chromium is used:")
                print(f"ℹ {texte} {cache}")
            else:
                texte = t("Downloaded browser could not be removed:")
                print(f"⚠ {texte} {cache}")
        with open(
            os.path.join(dossier, ".npmrc"), "w", encoding="utf-8"
        ) as fichier:
            fichier.write(et.npmrc_wec())
        if self._ext_lancer(
            et.commande_installation_npm(choix),
            env=et.environnement_npm(),
            cwd=dossier,
        ):
            print(f"❌ {t('npm install failed.')}")
            return False
        if not self._ext_navigateur():
            return False
        et.retenir("wec", node=choix)
        return et.binaire_wec() is not None

    def _ext_wec_conteneur(self):
        fiche = self._ext_fiche("wec")
        if fiche is None:
            return False
        return (
            self._ext_lancer(
                container_runtime.commande(fiche, ["pull", et.IMAGE_WEC])
            )
            == 0
        )

    def _ext_wec_collecter(self):
        """collect d'une URL vers un dossier neuf de reports/."""
        mode = self._ext_mode_ou_installer("wec", self._ext_wec_installer)
        if not mode:
            return
        url = self._ext_demander_url()
        if not url:
            return
        maximum = self._ext_demander_entier(
            t("Additional pages to visit (0 for the landing page only)"),
            0,
            minimum=0,
        )
        if maximum is None:
            return
        texte = click.prompt(
            t("Link depth (-1 for no limit, Enter to leave it unset)"),
            default="",
            show_default=False,
        ).strip()
        profondeur = None
        if texte:
            try:
                profondeur = int(texte)
            except ValueError:
                print(f"❌ {t('Not a number:')} {texte}")
                return
        sortie = et.creer_dossier_prive(et.souche_rapport("wec", url))
        env = None
        if mode == "container":
            fiche = self._ext_fiche("wec")
            if fiche is None:
                et.effacer(sortie)
                return
            cmd = et.commande_conteneur(
                fiche,
                et.IMAGE_WEC,
                et.arguments_collecte(
                    url,
                    "/output",
                    maximum,
                    profondeur,
                    sans_bac_a_sable=et.conteneur_en_root(fiche),
                ),
                montages=[(sortie, "/output")],
            )
        else:
            binaire = et.binaire_wec()
            if not binaire:
                print(
                    f"❌ {t('The npm installation is missing: choose Install.')}"
                )
                et.effacer(sortie)
                return
            navigateur = self._ext_navigateur()
            if not navigateur:
                et.effacer(sortie)
                return
            cmd = (
                et.prefixe_node(et.lu("wec", "node") or "systeme")
                + [binaire]
                + et.arguments_collecte(url, sortie, maximum, profondeur)
            )
            env = et.environnement_npm(navigateur)
        code = self._ext_lancer(cmd, env=env)
        fichiers = sorted(os.listdir(sortie)) if os.path.isdir(sortie) else []
        if not fichiers:
            et.effacer(sortie)
            print(
                f"❌ {t('No evidence written (code {code}).').format(code=code)}"
            )
            return
        erreur = None
        if "error.json" in fichiers:
            with open(os.path.join(sortie, "error.json"), "rb") as fichier:
                erreur = et.json_ou_none(fichier.read())
        if isinstance(erreur, dict):
            print(
                "⚠ "
                + t("The collector reports an error:")
                + f" {erreur.get('reason', erreur)}"
            )
        print(f"✅ {t('Evidence:')} {sortie}")
        print(f"   {', '.join(fichiers)}")

    def _ext_wec_version(self):
        mode = et.mode_retenu("wec")
        print(
            t("Current mode:")
            + f" {t(LIBELLES_MODE[mode]) if mode else t('none chosen')}"
        )
        paquet = os.path.join(et.dossier_paquet_wec(), "package.json")
        donnees = None
        if os.path.exists(paquet):
            with open(paquet, "rb") as fichier:
                donnees = et.json_ou_none(fichier.read())
        version = donnees.get("version") if isinstance(donnees, dict) else None
        # « node » retient une valeur interne, qui ne s'affiche pas telle quelle.
        node = et.lu("wec", "node")
        node = t(LIBELLES_NODE[node]) if node in LIBELLES_NODE else "-"
        print(
            f"  {t(LIBELLES_MODE['npm'])} : {version or t('npm project not installed')}"
            f" — Node {node}"
        )
        fiche = self._ext_fiche_silencieuse("wec")
        if fiche is None:
            print(
                f"  {t(LIBELLES_MODE['container'])} : "
                + t("no container engine answers")
            )
        else:
            present = et.image_presente(fiche, et.IMAGE_WEC)
            print(
                f"  {t(LIBELLES_MODE['container'])} : {et.IMAGE_WEC}"
                f" — {t('image present') if present else t('image not pulled yet')}"
            )
