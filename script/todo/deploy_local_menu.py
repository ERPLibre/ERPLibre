#!/usr/bin/env python3
# © 2026 TechnoLibre (http://www.technolibre.ca)
# License AGPL-3.0 or later (http://www.gnu.org/licenses/agpl)
"""Menu du déploiement automatique : TODO › Execute › Deploy › Automatic
deployment.

Chaque entrée pose ses seules questions, avec un défaut, construit un plan
par le moteur (script/deploy_local), l'affiche caviardé, demande une
confirmation, puis le fait appliquer par l'exécuteur de la cible :
LocalRunner pour cette machine, SshRunner pour un hôte SSH. Ce menu ne
compose aucune commande : il recueille des réponses et choisit le
constructeur de plan. Les étapes, les validations et les conflits sont
ceux du moteur, les mêmes que la CLI `python3 -m script.deploy_local`.

La cible vaut pour la session (`_deploy_local_target`) et se demande en
entrant dans le menu, avant ses entrées : cette machine ou un hôte distant,
et la cible SSH courante quand la session en a une. Le choix d'un hôte SSH
prend un alias de ~/.ssh/config ou reprend les questions du sous-menu SSH
(`_get_ssh_params`), et ouvre la connexion maîtresse tout de suite, dans le
terminal, pour qu'un mot de passe se tape une fois. L'entrée « Changer de
cible » repose la même question sans quitter le menu. Quitter le menu ferme
cette connexion ; y revenir redemande la cible.

L'assistant reprend la cible de la session ; tout ce qui demande un mot de
passe se fait DANS LE TERMINAL, avant d'ouvrir Textual : une invite de mot
de passe SSH ou sudo casserait l'écran. Les sondes
(`probe.probe_host`, `probe.probe_local`) tournent ensuite dans le terminal,
progression affichée, et leur rapport entre dans le contexte de l'écran.
« Relancer les sondes » et « Changer de cible » ferment l'écran, refont la
sonde ou la cible ici, puis le rouvrent avec les seules réponses saisies.

Les secrets — jeton Cloudflare, mot de passe maître — se lisent par
`getpass` ou dans le coffre KeePass déjà ouvert par TODO, voyagent dans un
`Secret` et n'atteignent l'exécuteur que par `runner.apply(secrets=…)` ou
le contenu d'une écriture : jamais un argv, un affichage ni un journal.
Une sonde ne pose aucune question : elle prend le jeton en mémoire, la
variable d'environnement, ou le coffre s'il s'ouvre sans saisie.

Le moteur s'importe au premier usage (`_moteur`) : TODO crée ce mixin à
chaque démarrage, et le plan tire nginx, certbot et urllib dans son
sillage.

Mixin de la classe TODO : ses méthodes vivent sur la même instance que celles
des autres fichiers, elles s'appellent donc par « self. » sans rien importer.
"""

import functools
import getpass
import importlib.util
import json
import os
import shlex
import subprocess
from types import SimpleNamespace

import click

from script.todo.todo_i18n import t

# Le nombre d'étiquettes Docker Hub montrées : les plus récentes d'abord,
# une saisie libre reste possible pour une plus ancienne.
TAGS_SHOWN = 30

# Les actions de service, dans l'ordre des entrées 17 à 21.
SERVICE_ACTIONS = ("start", "stop", "restart", "status", "logs")

# Les actions qui changent l'état : elles demandent une confirmation.
# Lire l'état ou les journaux ne touche à rien.
SERVICE_CONFIRM = ("start", "stop", "restart")

# Les identifiants d'étapes que l'installation du service systemd reprend
# du plan d'un workspace git : le marqueur (il retient le mode de
# lancement), puis l'unité, son rechargement et son démarrage.
SYSTEMD_STEPS = ("marker-write", "unit-write", "unit-reload", "unit-enable")

# Les avertissements par lesquels le pare-feu et fail2ban disent garder la
# règle d'un workspace que la recherche ne voit pas ; leur `params["path"]`
# est le chemin ENREGISTRÉ, celui que `forget` reçoit.
CARRY_KEYS = (
    "Odoo ports {ports} stay closed for {path}, which this search does not"
    " see",
    "fail2ban jail {jail} is kept for {path}, which this search does not see",
)

# Les issues d'une question de cible (`_dl_ask_target`) : la cible est
# prise ; la réponse n'a pas abouti (connexion refusée, hôte SSH non donné)
# et la question se repose ; l'opérateur abandonne (Ctrl+C, Ctrl+D).
TARGET_OK = "ok"
TARGET_ERROR = "error"
TARGET_ABORTED = "aborted"

# « Argument non donné », distinct de None (« lecture échouée ») : un état
# de sécurité None se passe tel quel et ne se relit jamais.
_UNSET = object()


def _moteur():
    """Les modules du moteur, importés au premier appel puis en cache."""
    from script.deploy_local import (
        certificate,
        common,
        dns_record,
        dockerhub,
        fail2ban,
        firewall,
        probe,
        runner,
        tuning,
        workspace,
    )
    from script.deploy_local import plan as plan_mod

    return SimpleNamespace(
        certificate=certificate,
        common=common,
        dns_record=dns_record,
        dockerhub=dockerhub,
        fail2ban=fail2ban,
        firewall=firewall,
        plan=plan_mod,
        probe=probe,
        runner=runner,
        tuning=tuning,
        workspace=workspace,
    )


def _sans_trace(methode):
    """Une entrée de menu qui affiche l'erreur du moteur au lieu d'une trace.

    `DeployLocalError` porte une clé anglaise et ses paramètres : `render(t)`
    la traduit. Ctrl+C, Ctrl+D et l'abandon d'une invite click reviennent au
    menu. Une erreur système (binaire absent, fichier illisible) s'affiche
    par son message. Rend None dans tous ces cas.
    """

    @functools.wraps(methode)
    def enveloppe(self, *args, **kwargs):
        from script.deploy_local.common import DeployLocalError

        try:
            return methode(self, *args, **kwargs)
        except DeployLocalError as err:
            print(f"❌ {err.render(t)}")
        except (KeyboardInterrupt, EOFError, click.exceptions.Abort):
            print()
            print(t("Cancelled."))
        except OSError as err:
            print(f"❌ {t('Error: {error}').format(error=err)}")
        return None

    return enveloppe


# --------------------------------------------------------------------------- #
# Fonctions pures d'affichage
# --------------------------------------------------------------------------- #
def jours_certificat(record):
    """Le plus petit nombre de jours restant parmi les certificats lus, ou
    None quand aucun n'a pu être lu."""
    jours = [
        c.get("days_left")
        for c in record.certificates or []
        if c.get("days_left") is not None
    ]
    return min(jours) if jours else None


def etat_workspace(record):
    """« running », « stopped » ou « ? » selon l'état réel sondé.

    Un port déclaré qui écoute, ou un conteneur « running », dit que le
    workspace tourne. Des ports sondés tous muets, ou un service systemd
    inactif, disent qu'il est arrêté. Sans sonde (`live=False`), l'état
    reste inconnu.
    """
    live = record.live or {}
    listening = live.get("listening") or {}
    if any(listening.values()):
        return "running"
    containers = live.get("containers") or []
    if any((c or {}).get("state") == "running" for c in containers):
        return "running"
    if listening or live.get("service_active") is False:
        return "stopped"
    return "?"


def ligne_workspace(numero, record):
    """Une ligne du tableau des workspaces (colonnes de `entete_tableau`)."""
    ports = record.ports or {}
    jours = jours_certificat(record)
    etat = etat_workspace(record)
    return "%-3s %-22s %-7s %-6s %-11s %-7s %-28s %-5s %s" % (
        numero,
        record.name[:22],
        record.mode,
        record.odoo_version or "?",
        "%s/%s" % (ports.get("http") or "-", ports.get("longpolling") or "-"),
        "-" if record.workers is None else record.workers,
        (",".join(record.domains or []) or "-")[:28],
        "-" if jours is None else jours,
        libelle_etat(etat),
    )


def libelle_etat(etat):
    """Le libellé traduit d'un état de `etat_workspace`."""
    if etat == "running":
        return t("Running")
    if etat == "stopped":
        return t("Stopped")
    return "?"


def entete_tableau():
    return "%-3s %-22s %-7s %-6s %-11s %-7s %-28s %-5s %s" % (
        "#",
        t("Name"),
        t("Mode"),
        "Odoo",
        "http/lp",
        t("Workers"),
        t("Domains"),
        t("Cert"),
        t("State"),
    )


def premier_port_libre(depart, pris):
    """Le premier port à partir de `depart` qui n'est pas dans `pris`."""
    port = depart
    while port in pris and port < 65535:
        port += 1
    return port


def lire_domaines(texte):
    """Les domaines d'une saisie séparée par des virgules ou des espaces,
    en minuscules, sans doublon, dans l'ordre."""
    domaines = []
    for morceau in (texte or "").replace(",", " ").split():
        nom = morceau.strip().lower().rstrip(".")
        if nom and nom not in domaines:
            domaines.append(nom)
    return domaines


def lire_liste(texte):
    """Les éléments d'une saisie séparée par des virgules ou des espaces,
    sans doublon, dans l'ordre ; une saisie vide rend []."""
    elements = []
    for morceau in (texte or "").replace(",", " ").split():
        if morceau not in elements:
            elements.append(morceau)
    return elements


def lire_ports(texte):
    """Les ports d'une saisie en liste ; un élément qui n'est pas un
    entier lève l'erreur de port du moteur (rôle ssh)."""
    from script.deploy_local.common import ValidationError

    ports = []
    for morceau in lire_liste(texte):
        if not morceau.isdigit():
            raise ValidationError(
                "Invalid port for {role}: {port}", role="ssh", port=morceau
            )
        ports.append(int(morceau))
    return ports


def _afficher_evenement(event):
    """L'affichage d'un événement de `runner.apply`, déjà caviardé par lui."""
    from script.deploy_local.common import Message

    kind = event.get("type")
    if kind == "start":
        print(f"▶ {event.get('display')}")
    elif kind == "output":
        print(f"   {event.get('line')}")
    elif kind == "message":
        try:
            texte = Message.from_dict(event.get("message") or {}).render(t)
        except (KeyError, TypeError):
            texte = str(event.get("message"))
        print(f"ℹ️  {texte}")
    elif kind == "end":
        if event.get("skipped"):
            print(f"   {t('(skipped)')}")
        elif event.get("rc"):
            print(f"   ❌ rc {event.get('rc')}")


class DeployLocalMixin:
    # ------------------------------------------------------------------ #
    # Menu
    # ------------------------------------------------------------------ #
    def prompt_execute_deploy_local(self):
        """Sous-menu : déployer et configurer un workspace, ici ou en SSH.

        La cible se demande d'abord (`_deploy_local_choose_target`) ; un
        abandon revient au menu parent sans afficher les entrées.
        """
        print(
            "🤖 "
            + t(
                "Deploy ERPLibre automatically on this machine or an SSH host!"
            )
        )
        if not self._deploy_local_choose_target():
            self._dl_close_runner()
            return False
        choices = [
            {"section": t("Workspaces")},
            {
                "prompt_description": t(
                    "Deploy - Assistant (all-in-one, plan before running)"
                )
            },
            {"prompt_description": t("Deploy - View workspaces")},
            {
                "prompt_description": t(
                    "Deploy - Change target (this machine or SSH host)"
                )
            },
            {"section": t("Deploy")},
            {"prompt_description": t("Deploy - New workspace with Docker")},
            {"prompt_description": t("Deploy - New workspace with git clone")},
            {
                "prompt_description": t(
                    "Deploy - Docker image (Docker Hub tag history)"
                )
            },
            {"section": t("Configure")},
            {"prompt_description": t("Deploy - Ports")},
            {"prompt_description": t("Deploy - Workers and queue_job")},
            {
                "prompt_description": t(
                    "Deploy - Database filter and database manager"
                )
            },
            {"prompt_description": t("Deploy - Firewall")},
            {"prompt_description": t("Deploy - fail2ban")},
            {"section": t("Web & SSL")},
            {"prompt_description": t("Deploy - nginx vhost")},
            {"prompt_description": t("Deploy - SSL certificate")},
            {"prompt_description": t("Deploy - Cloudflare API key")},
            {"prompt_description": t("Deploy - Cloudflare DNS record")},
            {"prompt_description": t("Deploy - Renew certificates")},
            {"section": t("Service")},
            {"prompt_description": t("Deploy - Start")},
            {"prompt_description": t("Deploy - Stop")},
            {"prompt_description": t("Deploy - Restart")},
            {"prompt_description": t("Deploy - Status")},
            {"prompt_description": t("Deploy - Logs")},
            {
                "prompt_description": t(
                    "Deploy - Install systemd service (git clone)"
                )
            },
            {"section": t("Checks")},
            {"prompt_description": t("Deploy - Inspect host (probes)")},
            {"prompt_description": t("Deploy - Check external access")},
        ]
        help_info = self.fill_help_info(choices)

        while True:
            print(t("Target: {target}").format(target=self._dl_target_text()))
            status = click.prompt(help_info)
            print()
            if status == "0":
                self._dl_close_runner()
                return False
            elif status == "1":
                self._deploy_local_assistant()
            elif status == "2":
                self._deploy_local_view()
            elif status == "3":
                self._deploy_local_choose_target()
            elif status == "4":
                self._deploy_local_new_docker()
            elif status == "5":
                self._deploy_local_new_git()
            elif status == "6":
                self._deploy_local_image()
            elif status == "7":
                self._deploy_local_ports()
            elif status == "8":
                self._deploy_local_workers()
            elif status == "9":
                self._deploy_local_dbfilter()
            elif status == "10":
                self._deploy_local_firewall()
            elif status == "11":
                self._deploy_local_fail2ban()
            elif status == "12":
                self._deploy_local_nginx()
            elif status == "13":
                self._deploy_local_ssl()
            elif status == "14":
                self._deploy_local_cloudflare_key()
            elif status == "15":
                self._deploy_local_dns()
            elif status == "16":
                self._deploy_local_renew()
            elif status == "17":
                self._deploy_local_service("start")
            elif status == "18":
                self._deploy_local_service("stop")
            elif status == "19":
                self._deploy_local_service("restart")
            elif status == "20":
                self._deploy_local_service("status")
            elif status == "21":
                self._deploy_local_service("logs")
            elif status == "22":
                self._deploy_local_systemd()
            elif status == "23":
                self._deploy_local_inspect()
            elif status == "24":
                self._deploy_local_check_external()
            else:
                print(t("Command not found !"))

    def _deploy_local_workspace_menu(self, record):
        """Détail d'un workspace puis ses actions ; « j » montre le JSON."""
        m = _moteur()
        choices = [
            {"prompt_description": t("Deploy - Start")},
            {"prompt_description": t("Deploy - Stop")},
            {"prompt_description": t("Deploy - Restart")},
            {"prompt_description": t("Deploy - Status")},
            {"prompt_description": t("Deploy - Logs")},
            {"prompt_description": t("Deploy - Ports")},
            {"prompt_description": t("Deploy - Workers and queue_job")},
            {
                "prompt_description": t(
                    "Deploy - Database filter and database manager"
                )
            },
            {"prompt_description": t("Deploy - nginx vhost")},
            {"prompt_description": t("Deploy - SSL certificate")},
            {"prompt_description": t("Deploy - Renew certificates")},
            {"prompt_description": t("Deploy - Reconfigure in the assistant")},
            {"prompt_description": t("Deploy - Firewall")},
            {"prompt_description": t("Deploy - fail2ban")},
            {"prompt_description": t("Deploy - Check external access")},
        ]
        help_info = self.fill_help_info(choices)
        help_info += f"[j] {t('JSON of the workspace record')}\n"
        self._dl_print_detail(record)
        while True:
            status = click.prompt(help_info).strip().lower()
            print()
            if status == "0":
                return False
            elif status == "j":
                print(
                    json.dumps(
                        record.to_dict(),
                        indent=2,
                        sort_keys=True,
                        ensure_ascii=False,
                    )
                )
                continue
            elif status == "1":
                self._deploy_local_service("start", record)
            elif status == "2":
                self._deploy_local_service("stop", record)
            elif status == "3":
                self._deploy_local_service("restart", record)
            elif status == "4":
                self._deploy_local_service("status", record)
            elif status == "5":
                self._deploy_local_service("logs", record)
            elif status == "6":
                self._deploy_local_ports(record)
            elif status == "7":
                self._deploy_local_workers(record)
            elif status == "8":
                self._deploy_local_dbfilter(record)
            elif status == "9":
                self._deploy_local_nginx(record)
            elif status == "10":
                self._deploy_local_ssl(record)
            elif status == "11":
                self._deploy_local_renew(record)
            elif status == "12":
                self._deploy_local_assistant(record)
            elif status == "13":
                self._deploy_local_firewall(record)
            elif status == "14":
                self._deploy_local_fail2ban(record)
            elif status == "15":
                self._deploy_local_check_external(record)
            else:
                print(t("Command not found !"))
                continue
            # Relu après chaque action : ports, workers ou état ont pu
            # changer, et le détail affiché doit dire ce qui est.
            record = m.workspace.inspect(record.path, self._dl_probe())
            self._dl_print_detail(record)

    # ------------------------------------------------------------------ #
    # Cible, exécuteur, sonde
    # ------------------------------------------------------------------ #
    def _dl_target_text(self, target=None):
        """« this machine » ou « ssh:user@hôte » : `target`, sinon la cible
        de la session, telle que l'utilisateur la lit. La valeur brute
        « local » du moteur ne s'affiche jamais."""
        if target is None:
            target = getattr(self, "_deploy_local_target", None)
        target = target or "local"
        return t("this machine") if target == "local" else target

    def _dl_make_runner(self):
        """L'exécuteur de la cible ; la connexion SSH s'ouvre ici, dans le
        terminal, pour qu'un mot de passe ou une phrase de passe se tape."""
        m = _moteur()
        params = getattr(self, "_deploy_local_ssh_params", None)
        if not params:
            return m.runner.LocalRunner()
        runner = m.runner.SshRunner.from_params(params)
        try:
            runner.open()
        except BaseException:
            # Le constructeur a créé le répertoire de contrôle : il part
            # avec l'échec, l'exécuteur n'étant gardé par personne.
            runner.close()
            raise
        return runner

    def _dl_runner(self):
        runner = getattr(self, "_deploy_local_runner", None)
        if runner is None:
            runner = self._dl_make_runner()
            self._deploy_local_runner = runner
            self._deploy_local_target = runner.target
        return runner

    def _dl_close_runner(self):
        """Ferme la connexion SSH maîtresse ; la cible, elle, est gardée."""
        runner = getattr(self, "_deploy_local_runner", None)
        self._deploy_local_runner = None
        if runner is not None:
            try:
                runner.close()
            except OSError:
                pass

    def _dl_facts(self, refresh=False):
        return self._dl_runner().facts(refresh=refresh)

    def _dl_probe(self):
        return _moteur().workspace.Probe.from_runner(self._dl_runner())

    def _dl_is_local(self):
        return getattr(self._dl_runner(), "target", "local") == "local"

    def _dl_sudo_ticket(self):
        """`sudo -v` dans le terminal quand la cible est cette machine et
        qu'aucun ticket n'est en cours. Sur SSH, le mode « tty » de
        l'exécuteur demande le mot de passe sur l'hôte. Sans sudo installé
        (OSError), rien ne lève : chaque étape sudo rapporte ensuite son
        propre échec."""
        runner = self._dl_runner()
        if not self._dl_is_local() or getattr(runner, "dry_run", False):
            return
        if not runner.sudo_ready():
            try:
                subprocess.call(["sudo", "-v"])
            except OSError:
                pass

    def _dl_set_target(self, params):
        """La cible de la session : None pour cette machine, sinon les
        paramètres SSH de `_dl_ask_ssh_params`.

        La connexion maîtresse du nouvel hôte s'ouvre dans le terminal
        AVANT que l'ancienne ne se ferme : un hôte ou une clé refusés lèvent
        l'erreur du moteur et laissent la cible précédente en place. Une
        cible qui change vide les répertoires de recherche ajoutés : ce
        sont des chemins de l'ancien hôte. Le cache des étiquettes Docker
        Hub, lui, n'est pas filtré par architecture et reste ; un jeton
        Cloudflare lu dans un .ini de l'ancien hôte est oublié.
        """
        m = _moteur()
        ancienne = getattr(self, "_deploy_local_target", None) or "local"
        if not params:
            self._dl_close_runner()
            self._deploy_local_ssh_params = None
            self._deploy_local_target = "local"
        else:
            runner = m.runner.SshRunner.from_params(params)
            try:
                runner.open()
            except BaseException:
                # Ctrl+C ou EOF à l'invite du mot de passe compris : le
                # répertoire de contrôle créé par le constructeur part.
                runner.close()
                raise
            self._dl_close_runner()
            self._deploy_local_ssh_params = params
            self._deploy_local_runner = runner
            self._deploy_local_target = runner.target
        if self._deploy_local_target != ancienne:
            # Un jeton lu dans le .ini de l'ancien hôte n'est pas celui du
            # nouveau ; un jeton d'environnement ou de coffre, si.
            cache = getattr(self, "_deploy_local_cf_token", None)
            if cache is not None and cache[0][0] == "ini":
                self._deploy_local_cf_token = None
            if getattr(self, "_deploy_local_roots", None):
                print(
                    t("Search roots reset for {target}").format(
                        target=self._dl_target_text()
                    )
                )
            self._deploy_local_roots = []

    def _dl_open_connection(self):
        """(Ré)ouvre la connexion de la cible dans le terminal : la
        connexion maîtresse SSH se ferme d'elle-même après quelques minutes
        sans usage, et un mot de passe ne peut se taper qu'ici. Faux, après
        l'erreur affichée, quand la cible ne répond pas."""
        m = _moteur()
        try:
            runner = self._dl_runner()
            ouvrir = getattr(runner, "open", None)
            if ouvrir is not None:
                ouvrir()
        except m.common.DeployLocalError as err:
            print(f"❌ {err.render(t)}")
            return False
        return True

    def _dl_ask_target(self):
        """Une question de cible, dans le terminal : TARGET_OK,
        TARGET_ERROR ou TARGET_ABORTED.

        Options : garder la cible SSH courante (seulement quand la session
        en a une), cette machine, ou un hôte distant (`_dl_ask_ssh_params` :
        saisie manuelle ou alias de ~/.ssh/config). Le défaut est la
        première. La connexion maîtresse s'ouvre ici, par `_dl_set_target`,
        ou se vérifie quand la cible SSH est gardée : un mot de passe se
        tape dans le terminal. TARGET_ERROR, après le message affiché, pour
        une connexion refusée, une erreur système ou un hôte SSH non donné ;
        TARGET_ABORTED pour Ctrl+C, Ctrl+D ou l'abandon d'une invite click.
        Dans ces deux cas la cible précédente reste.
        """
        m = _moteur()
        courante = getattr(self, "_deploy_local_target", None) or "local"
        options = []
        if courante != "local":
            options.append(
                t("Keep the current target: {target}").format(
                    target=self._dl_target_text()
                )
            )
        options += [t("This machine"), t("A remote host (SSH)")]
        try:
            choix = self._dl_choice(t("Which machine to run on?"), options, 1)
            # 1 : cette machine, 2 : un hôte distant, 0 : garder.
            choix -= len(options) - 2
            if choix == 0:
                if not self._dl_open_connection():
                    return TARGET_ERROR
            elif choix == 1:
                self._dl_set_target(None)
            else:
                params = self._dl_ask_ssh_params()
                if not params:
                    return TARGET_ERROR
                self._dl_set_target(params)
        except m.common.DeployLocalError as err:
            print(f"❌ {err.render(t)}")
            return TARGET_ERROR
        except OSError as err:
            print(f"❌ {t('Error: {error}').format(error=err)}")
            return TARGET_ERROR
        except (KeyboardInterrupt, EOFError, click.exceptions.Abort):
            print()
            print(t("Cancelled."))
            return TARGET_ABORTED
        return TARGET_OK

    def _deploy_local_choose_target(self):
        """La cible de la session, redemandée tant que la réponse n'aboutit
        pas (`_dl_ask_target`). Vrai quand une cible est prise ou gardée,
        faux sur abandon. Sert à l'entrée du menu, à son entrée « Changer
        de cible » et au changement de cible de l'assistant."""
        while True:
            issue = self._dl_ask_target()
            if issue != TARGET_ERROR:
                return issue == TARGET_OK

    def _dl_ask_ssh_params(self):
        """Les paramètres SSH de la cible, au format de `_get_ssh_params`.

        Deux méthodes, comme `_ask_ssh_target` : la saisie manuelle du
        sous-menu SSH (hôte, utilisateur, port, clé, chemin), ou un alias de
        ~/.ssh/config — le choix par défaut dès que le fichier déclare un
        hôte. L'alias passe SEUL à ssh (SSH_FROM_CONFIG) : son User, son
        Port, son IdentityFile et son ProxyJump s'appliquent. Sans hôte
        déclaré, la question n'a qu'une réponse et n'est pas posée.

        Aucun chemin n'est demandé ici : SSH_PATH reste vide. Le seul
        chemin que le déploiement lit sur l'hôte, un checkout ERPLibre d'où
        construire l'image, se demande au choix de la construction locale
        (`_dl_checkout_root`), et ne se confond pas avec le répertoire du
        workspace.

        Rend None si l'on renonce.
        """
        entries = self._ssh_config_entries(os.path.expanduser("~/.ssh/config"))
        if not entries:
            print(f"\n{t('No SSH hosts found in ~/.ssh/config')}")
            return self._get_ssh_params(ask_path=False)
        print(f"\n{t('SSH address input method')}")
        print(f"[1] {t('Manual entry')}")
        print(f"[2] {t('From ~/.ssh/config')}")
        choix = input(t("Your choice (1/2, default 2): ")).strip()
        if choix == "1":
            return self._get_ssh_params(ask_path=False)
        if choix not in ("", "2"):
            print(t("Invalid selection!"))
            return None
        picked = self._pick_ssh_config_host(entries)
        if not picked:
            return None
        alias, _info = picked
        return {
            "SSH_HOST": alias,
            "SSH_USER": "",
            "SSH_PORT": "",
            "SSH_KEY": "",
            "SSH_PATH": "",
            "SSH_FROM_CONFIG": "1",
        }

    # ------------------------------------------------------------------ #
    # Questions
    # ------------------------------------------------------------------ #
    @staticmethod
    def _dl_choice(title, options, default=1):
        """Le numéro (à partir de 1) d'une option ; redemande hors bornes."""
        print(title)
        for numero, libelle in enumerate(options, 1):
            print(f"  [{numero}] {libelle}")
        while True:
            reponse = str(
                click.prompt(t("Choice"), default=str(default))
            ).strip()
            if reponse.isdigit() and 1 <= int(reponse) <= len(options):
                return int(reponse)
            print(t("Command not found !"))

    @staticmethod
    def _dl_ask(label, default=None):
        """Une réponse texte, sans espaces de bord ; `default` sur Entrée."""
        reponse = click.prompt(
            label,
            default="" if default is None else str(default),
            show_default=default not in (None, ""),
        )
        return str(reponse).strip()

    @staticmethod
    def _dl_ask_int(label, default, minimum=0):
        while True:
            reponse = str(click.prompt(label, default=str(default))).strip()
            try:
                valeur = int(reponse)
            except ValueError:
                print(t("A whole number is expected."))
                continue
            if valeur < minimum:
                print(t("At least {minimum}.").format(minimum=minimum))
                continue
            return valeur

    @staticmethod
    def _dl_ask_float(label, default):
        while True:
            reponse = str(click.prompt(label, default=str(default))).strip()
            try:
                return float(reponse.replace(",", "."))
            except ValueError:
                print(t("A number is expected."))

    @staticmethod
    def _dl_confirm(label, default):
        return bool(click.confirm(label, default=default))

    def _dl_ask_password(self, label):
        """Un mot de passe tapé deux fois, sans écho ; None si laissé vide."""
        m = _moteur()
        premier = getpass.getpass(label)
        if not premier:
            return None
        second = getpass.getpass(t("Type it again: "))
        if premier != second:
            raise m.common.ValidationError("The two entries differ")
        return m.common.Secret(premier, label="admin_passwd")

    # ------------------------------------------------------------------ #
    # Découverte des workspaces
    # ------------------------------------------------------------------ #
    def _dl_roots(self):
        """None (les racines par défaut, DEFAULT_ROOT_GLOBS) ou celles-ci
        plus les répertoires ajoutés pendant la session."""
        extra = list(getattr(self, "_deploy_local_roots", None) or [])
        if not extra:
            return None
        return list(_moteur().workspace.DEFAULT_ROOT_GLOBS) + extra

    def _dl_roots_text(self):
        roots = self._dl_roots() or _moteur().workspace.DEFAULT_ROOT_GLOBS
        return ", ".join(roots)

    def _dl_records(self, live=True):
        """Les workspaces des racines de la session, gérés ou non.

        Sur cette machine, le checkout qui fait tourner TODO n'en est
        jamais un : son chemin physique est exclu de la découverte.
        """
        m = _moteur()
        texte = t("Searching for workspaces in {roots}…")
        print("🔎 " + texte.format(roots=self._dl_roots_text()))
        exclude = []
        if self._dl_is_local():
            exclude.append(os.path.realpath(m.plan.ENGINE_ROOT))
        # Les racines ajoutées complètent les défauts sans les rendre
        # explicites : un clone de ~/git/erplibre* sans marqueur reste non
        # géré, qu'une racine ait été ajoutée ou non.
        return m.workspace.discover(
            probe=self._dl_probe(),
            live=live,
            exclude=exclude,
            extra_roots=list(getattr(self, "_deploy_local_roots", None) or []),
        )

    def _dl_add_root(self):
        """Ajoute un répertoire de recherche pour la session."""
        probe = self._dl_probe()
        chemin = self._dl_ask(t("Directory to search"), "~")
        if not chemin:
            return
        if not probe.is_dir(probe.expand(chemin)):
            print(t("Not a directory: {path}").format(path=chemin))
            return
        roots = list(getattr(self, "_deploy_local_roots", None) or [])
        if chemin not in roots:
            roots.append(chemin)
        self._deploy_local_roots = roots

    def _dl_print_table(self, records):
        print(entete_tableau())
        for numero, record in enumerate(records, 1):
            print(ligne_workspace(numero, record))
            for warning in record.warnings:
                print(f"    ⚠️  {warning.render(t)}")

    def _deploy_local_pick_workspace(self, modes=None, after_table=None):
        """Le WorkspaceRecord choisi par numéro ou par chemin, ou None.

        « r » ajoute un répertoire de recherche (gardé pour la session) puis
        relance la découverte ; « 0 » revient. `modes` restreint la liste
        (("docker",) pour l'image Docker, ("git",) pour systemd).
        `after_table(records)` s'affiche sous le tableau, avant la question.
        Un workspace non géré (sous `~/git`, sans marqueur) se liste sous
        le tableau, sans numéro : il ne se choisit pas.
        """
        m = _moteur()
        while True:
            trouves = self._dl_records()
            records = [
                r
                for r in m.workspace.managed(trouves)
                if r.mode in (modes or m.workspace.MODES)
            ]
            if records:
                self._dl_print_table(records)
            else:
                print(t("No workspace found."))
            for record in trouves:
                if not getattr(record, "managed", True):
                    print(f"-   {record.path}  {t('(unmanaged)')}")
            if after_table is not None:
                after_table(records)
            reponse = self._dl_ask(
                t(
                    "Workspace number or path, r = search another directory,"
                    " 0 = back"
                ),
                "1" if len(records) == 1 else "0",
            )
            if reponse in ("", "0"):
                return None
            if reponse.lower() == "r":
                self._dl_add_root()
                continue
            if reponse.isdigit():
                numero = int(reponse)
                if 1 <= numero <= len(records):
                    return records[numero - 1]
                print(t("Command not found !"))
                continue
            probe = self._dl_probe()
            record = m.workspace.inspect(reponse, probe)
            if record.mode in (modes or m.workspace.MODES):
                return record
            print(
                t("Not an ERPLibre workspace: {path}").format(path=record.path)
            )

    def _dl_print_detail(self, record):
        """Tous les champs de l'enregistrement, puis ses avertissements."""
        print(f"📦 {record.path}")
        data = record.to_dict()
        data.pop("warnings", None)
        for key, value in data.items():
            if isinstance(value, (dict, list)):
                value = json.dumps(value, sort_keys=True, ensure_ascii=False)
            print(f"   {key}: {value}")
        for warning in record.warnings:
            print(f"   ⚠️  {warning.render(t)}")
        sec = self._dl_security_quiet([record])
        for alert in sec.alerts if sec is not None else []:
            if alert.params.get("path") == record.path:
                print(f"   ⚠️  {alert.render(t)}")

    @_sans_trace
    def _deploy_local_view(self):
        """Le tableau des workspaces et l'état de sécurité de l'hôte, puis
        le détail et les actions de l'un."""
        while True:
            record = self._deploy_local_pick_workspace(
                after_table=self._dl_print_host_security
            )
            if record is None:
                return
            self._deploy_local_workspace_menu(record)

    def _dl_context(self, exclude=None):
        """(faits, sonde, enregistrements sans sonde d'état, ports des
        autres workspaces, noms des autres workspaces)."""
        m = _moteur()
        facts = self._dl_facts()
        probe = self._dl_probe()
        records = self._dl_records(live=False)
        others = m.workspace.collect_ports(records, exclude=exclude)
        names = m.workspace.collect_names(records, exclude=exclude)
        return facts, probe, records, others, names

    # ------------------------------------------------------------------ #
    # Plan : affichage, confirmation, application
    # ------------------------------------------------------------------ #
    def _dl_show_plan(self, built):
        runner = self._dl_runner()
        print()
        print(f"📋 {t(built.title)} — {self._dl_target_text(runner.target)}")
        for line in built.display_lines(t):
            print(f"   {line}")
        for warning in built.warnings:
            print(f"⚠️  {warning.render(t)}")

    def _dl_run_plan(self, built, secrets=None, confirm=True):
        """Affiche le plan, le confirme, puis l'applique avec la cible.

        Un plan vide (rien ne change) s'arrête après son affichage. En
        local, un plan qui a besoin de sudo passe par `sudo -v` dans le
        terminal avant de démarrer : les étapes partagent ensuite ce
        ticket (`sudo -n`). `runner.confirm` reçoit la question qu'une
        étape pose en cours de route (l'accès SSH confirmé à la main) ;
        le défaut est non. Rend None sans exécution, sinon vrai quand
        aucune étape vérifiée n'a échoué.
        """
        runner = self._dl_runner()
        self._dl_show_plan(built)
        if not built.steps:
            print(t("Nothing to run."))
            return None
        if confirm and not self._dl_confirm(t("Run this plan?"), True):
            print(t("Cancelled."))
            return None
        if built.needs_sudo():
            self._dl_sudo_ticket()
        runner.confirm = lambda message: bool(
            click.confirm(message.render(t), default=False)
        )
        results = runner.apply(
            built, secrets=secrets or {}, on_event=_afficher_evenement
        )
        checks = {s.id: s.check for s in built.all_steps()}
        failed = [
            r
            for r in results
            if r.rc != 0 and not r.skipped and checks.get(r.step_id, True)
        ]
        if failed:
            print(
                "❌ "
                + t("The plan stopped at step {step} (rc {rc}).").format(
                    step=failed[0].step_id, rc=failed[0].rc
                )
            )
        else:
            print(f"✅ {t('Plan applied.')}")
        return not failed

    # ------------------------------------------------------------------ #
    # Cloudflare
    # ------------------------------------------------------------------ #
    def _dl_cloudflare_credential(self, ask=False, offer=True):
        """La source du jeton Cloudflare : celle de la session, sinon
        demandée. L'ordre du menu met le fichier .ini en premier : certbot
        le relit seul à chaque renouvellement. `offer` : un .ini absent se
        crée sur-le-champ (`_dl_offer_cloudflare_ini`), au lieu d'arrêter
        plus tard le plan qui en a besoin."""
        m = _moteur()
        cred = getattr(self, "_deploy_local_cf", None)
        if cred is not None and not ask:
            return cred
        choix = self._dl_choice(
            t("Where does the Cloudflare API token come from?"),
            [
                t(".ini file, root 600 (read again at each renewal)"),
                t("KeePass entry"),
                t("Environment variable CLOUDFLARE_API_TOKEN"),
            ],
            default=1,
        )
        cred = m.certificate.CloudflareCredential(
            source=m.certificate.CRED_SOURCES[choix - 1]
        )
        if cred.source == "ini":
            cred.ini_path = self._dl_ask(
                t("Path of the .ini file"), cred.ini_path
            )
        elif cred.source == "kdbx":
            cred.kdbx_entry = self._dl_ask(
                t("Title of the KeePass entry"), cred.kdbx_entry
            )
        else:
            cred.env_var = self._dl_ask(
                t("Name of the environment variable"), cred.env_var
            )
        cred.validate()
        self._deploy_local_cf = cred
        if offer and cred.source == "ini":
            self._dl_offer_cloudflare_ini(cred)
        return cred

    def _dl_offer_cloudflare_ini(self, cred):
        """Le .ini de `cred` lu sur la cible ; absent, le menu propose de
        taper le jeton pour l'écrire (root, 600) avant d'aller plus loin."""
        m = _moteur()
        runner = self._dl_runner()
        self._dl_sudo_ticket()
        if runner.exists(cred.ini_path, sudo=True):
            return
        print(
            "⚠️  " + t("{path} does not exist yet.").format(path=cred.ini_path)
        )
        print(
            t("certbot rereads this file at each renewal. It holds one line:")
        )
        print("  %s = <%s>" % (m.certificate.INI_KEY, t("token")))
        print(
            t(
                "The token is a Cloudflare API token with the Zone > DNS >"
                " Edit permission (dash.cloudflare.com > My Profile > API"
                " Tokens)."
            )
        )
        if not self._dl_confirm(
            t("Type the Cloudflare API token now to create it?"), True
        ):
            return
        valeur = getpass.getpass(t("Cloudflare API token (hidden): "))
        if not valeur:
            print(t("Cancelled."))
            return
        token = m.common.Secret(valeur.strip(), label="cloudflare")
        if self._dl_run_plan(m.plan.plan_cloudflare_ini(cred, token)):
            self._deploy_local_cf_token = (self._dl_cf_key(cred), token)

    @staticmethod
    def _dl_cf_key(cred):
        """La clé du cache du jeton : (source, variable | entrée | chemin).

        Seul ce qui désigne LE jeton y entre : changer le chemin du .ini
        ne perd pas un jeton déjà retiré de l'environnement.
        """
        detail = {"env": cred.env_var, "kdbx": cred.kdbx_entry}.get(
            cred.source, cred.ini_path
        )
        return (cred.source, detail)

    def _dl_config_text(self, keys):
        """La valeur texte de la configuration de TODO sous `keys`, ou None.

        `get_config_value` rend le dict parent quand la dernière clé
        manque : seul un texte non vide compte.
        """
        try:
            value = self.config_file.get_config_value(list(keys))
        except (AttributeError, KeyError, TypeError):
            return None
        return value if isinstance(value, str) and value.strip() else None

    def _dl_kdbx_quiet(self):
        """Le coffre KeePass ouvert sans rien demander, ou None.

        Celui que TODO a déjà ouvert ; sinon, quand la configuration donne
        le chemin ET le mot de passe, ouvert ici et gardé pour la session
        (là où `get_kdbx` le garderait). Jamais `get_kdbx` : sans chemin il
        ouvre un sélecteur de fichier graphique, sans mot de passe il le
        demande par getpass.
        """
        manager = getattr(self, "kdbx_manager", None)
        if manager is None:
            return None
        ouvert = getattr(manager, "_kdbx", None)
        if ouvert is not None:
            return ouvert
        path = self._dl_config_text(["kdbx", "path"])
        password = self._dl_config_text(["kdbx", "password"])
        if not (path and password):
            return None
        try:
            from pykeepass import PyKeePass
            from pykeepass.exceptions import CredentialsError
        except ModuleNotFoundError:
            return None
        try:
            ouvert = PyKeePass(os.path.expanduser(path), password=password)
        except (CredentialsError, OSError):
            return None
        except Exception:  # noqa: BLE001 - une sonde ne lève jamais
            # Fichier abîmé ou qui n'est pas un coffre : pykeepass lève
            # ses propres erreurs (somme de contrôle, analyse).
            return None
        manager._kdbx = ouvert
        return ouvert

    def _dl_kdbx_probe_lookup(self, entry):
        """Le mot de passe de l'entrée `entry` pour une sonde : LOCKED
        quand le coffre ne s'ouvre pas sans question, None quand l'entrée
        manque. La valeur n'est ni gardée ni affichée ici."""
        kp = self._dl_kdbx_quiet()
        if kp is None:
            return _moteur().probe.LOCKED
        found = kp.find_entries_by_title(entry, first=True)
        return getattr(found, "password", None) or None

    def _dl_kdbx_lookup(self, title, interactive=True):
        """Le mot de passe de l'entrée `title` du coffre que TODO a déjà
        ouvert (ou ouvre une fois pour la session), None sinon.

        `interactive` False n'ouvre qu'un coffre qui s'ouvre sans question
        (`_dl_kdbx_quiet`) : une saisie passerait par getpass, sous un
        écran Textual."""
        if interactive:
            kp = self.kdbx_manager.get_kdbx()
        else:
            kp = self._dl_kdbx_quiet()
        if not kp:
            return None
        entry = kp.find_entries_by_title(title, first=True)
        return getattr(entry, "password", None) or None

    def _dl_cloudflare_token(self, cred, interactive=True):
        """Le jeton de la source `cred`, gardé en mémoire pour la session.

        Le .ini est root 0600 : il se lit avec sudo, par l'exécuteur de la
        cible. La variable d'environnement est RETIRÉE de l'environnement
        à la lecture (`pop_env_secret`) ; le cache (`_dl_cf_key`) évite de
        la redemander. `interactive` False ne demande rien au terminal (ni
        `sudo -v`, ni coffre KeePass) : un jeton qu'il faudrait saisir lève
        alors l'erreur « introuvable » du moteur. Un .ini dont la lecture
        sudo passerait par le terminal (`sudo_needs_terminal`) lève cette
        erreur AVANT de lancer quoi que ce soit.
        """
        m = _moteur()
        cache = getattr(self, "_deploy_local_cf_token", None)
        if cache is not None and cache[0] == self._dl_cf_key(cred):
            return cache[1]
        runner = self._dl_runner()
        if cred.source == "ini" and interactive:
            self._dl_sudo_ticket()
        if cred.source == "ini" and not interactive:
            besoin = getattr(runner, "sudo_needs_terminal", None)
            if besoin is not None:
                terminal = besoin()
            else:
                terminal = not runner.sudo_ready()
            if terminal:
                raise m.common.ValidationError(
                    "Cloudflare token not found in {source}",
                    source=cred.ini_path,
                )
        token = m.certificate.resolve_token(
            cred,
            environ=os.environ,
            kdbx_lookup=lambda title: self._dl_kdbx_lookup(title, interactive),
            read_file=lambda path: runner.read_file(path, sudo=True),
        )
        self._deploy_local_cf_token = (self._dl_cf_key(cred), token)
        return token

    @staticmethod
    def _dl_needs_plan_token(cfg):
        """Vrai quand le plan écrit lui-même le .ini : sources kdbx et env
        d'un certificat DNS. La source ini n'a besoin d'aucun jeton."""
        cred = cfg.cloudflare
        return (
            cfg.ssl_mode == "certbot_dns"
            and cred is not None
            and cred.source in ("kdbx", "env")
        )

    def _dl_plan_token(self, cfg, resolve=True):
        """Le jeton que le plan écrit dans le .ini, ou None. `resolve`
        False ne rend que le jeton déjà en mémoire : un aperçu de plan ne
        demande rien, et le moteur y met une vérification du .ini."""
        if not self._dl_needs_plan_token(cfg):
            return None
        if resolve:
            return self._dl_cloudflare_token(cfg.cloudflare)
        cache = getattr(self, "_deploy_local_cf_token", None)
        if cache is not None and cache[0] == self._dl_cf_key(cfg.cloudflare):
            return cache[1]
        return None

    def _dl_apply_secrets(self, built, cfg):
        """Les secrets de `runner.apply` : le jeton Cloudflare quand le plan
        met à jour un enregistrement DNS (l'action tourne dans ce
        processus, le jeton ne quitte jamais la mémoire)."""
        if not any(s.action == "dns.upsert" for s in built.all_steps()):
            return {}
        if getattr(cfg, "cloudflare_token", None) is not None:
            return {"cloudflare": cfg.cloudflare_token}
        cred = cfg.cloudflare or self._dl_cloudflare_credential()
        return {"cloudflare": self._dl_cloudflare_token(cred)}

    # ------------------------------------------------------------------ #
    # Installations proposées
    # ------------------------------------------------------------------ #
    def _dl_offer_commands(self, argvs, title):
        """Montre les argv (sudo) d'une installation et propose de les
        lancer par l'exécuteur ; les faits sont relus ensuite."""
        m = _moteur()
        if not argvs:
            return
        print(f"🧩 {title}")
        for argv in argvs:
            print("   $ sudo " + " ".join(shlex.quote(a) for a in argv))
        if not self._dl_confirm(t("Run these commands now (sudo)?"), False):
            return
        steps = [
            m.plan.Step(
                id="install-%d" % numero,
                description="Install the missing packages",
                argv=list(argv),
                needs_sudo=True,
                timeout=None,
            )
            for numero, argv in enumerate(argvs, 1)
        ]
        built = m.plan.Plan(
            title="Install the missing packages",
            target=self._dl_runner().target,
            steps=steps,
        ).validate()
        self._dl_run_plan(built, confirm=False)
        self._dl_facts(refresh=True)

    def _dl_offer_certbot(self, facts, ssl_mode):
        """Le minuteur de renouvellement d'un certbot déjà installé. nginx,
        certbot et son greffon manquants ne se proposent pas ici : le plan
        web les installe (`plan.web_install_steps`), et le montre avant de
        rien lancer."""
        certificate = _moteur().certificate
        if ssl_mode not in ("certbot_nginx", "certbot_dns"):
            return
        timer = certificate.timer_hint(facts)
        if timer:
            self._dl_offer_commands(
                [timer], t("No certbot renewal timer is active.")
            )

    # ------------------------------------------------------------------ #
    # Réponses partagées
    # ------------------------------------------------------------------ #
    def _dl_ask_domains(self, current):
        """Les domaines servis ; un joker propose aussi son apex."""
        m = _moteur()
        defaut = ",".join(m.plan.suggest_domains(list(current or [])))
        while True:
            domaines = lire_domaines(
                self._dl_ask(
                    t("Domains (comma separated, e.g. *.example.test)"),
                    defaut,
                )
            )
            if domaines:
                break
            print(t("At least one domain is required."))
        for domaine in domaines:
            if not m.common.is_valid_domain(domaine):
                raise m.common.ValidationError(
                    "Invalid domain: {domain}", domain=domaine
                )
        suggestion = m.plan.suggest_domains(domaines)
        if suggestion != domaines:
            apex = [d for d in suggestion if d not in domaines]
            if self._dl_confirm(
                t(
                    "A wildcard does not cover its apex: also serve {apex}?"
                ).format(apex=", ".join(apex)),
                True,
            ):
                domaines = suggestion
        return domaines

    def _dl_ask_ssl(self, cfg, facts):
        """Mode SSL et ses réponses, écrits dans `cfg` (nginx imposé)."""
        m = _moteur()
        modes = (
            "certbot_dns",
            "certbot_nginx",
            "existing",
            "selfsigned",
            "internal_ca",
            "none",
        )
        actuel = cfg.ssl_mode if cfg.ssl_mode in modes else "certbot_dns"
        choix = self._dl_choice(
            t("Which certificate?"),
            [
                t("certbot DNS Cloudflare (wildcard supported)"),
                t("certbot nginx (HTTP-01, tested with nginx -t)"),
                t("Existing certificate (fullchain and private key)"),
                t("Self-signed certificate"),
                t("Internal certificate authority"),
                t("No certificate (HTTP only)"),
            ],
            default=modes.index(actuel) + 1,
        )
        cfg.nginx = True
        cfg.ssl_mode = modes[choix - 1]
        if cfg.ssl_mode in ("certbot_dns", "certbot_nginx"):
            cfg.cert_email = (
                self._dl_ask(
                    t("Email for the certificate notices"),
                    cfg.cert_email or "",
                )
                or None
            )
            cfg.cert_staging = self._dl_confirm(
                t("Use the Let's Encrypt staging server (test)?"),
                bool(cfg.cert_staging),
            )
        if cfg.ssl_mode == "certbot_dns":
            cfg.dns_propagation_seconds = self._dl_ask_int(
                t("DNS propagation delay (seconds)"),
                cfg.dns_propagation_seconds
                or m.certificate.PROPAGATION_SECONDS,
                minimum=1,
            )
            cfg.cloudflare = self._dl_cloudflare_credential()
        if cfg.ssl_mode == "existing":
            cfg.cert_path = m.common.check_abs_path(
                self._dl_ask(
                    t("Path of the certificate (fullchain)"),
                    cfg.cert_path or "",
                )
            )
            cfg.key_path = m.common.check_abs_path(
                self._dl_ask(t("Path of the private key"), cfg.key_path or "")
            )
        self._dl_offer_certbot(facts, cfg.ssl_mode)

    def _dl_ask_queue_job_advanced(self, settings):
        """Hôte et port du jobrunner, seulement sur demande : laissés vides,
        queue_job vise l'Odoo qui le porte, même après un changement de
        ports."""
        if not self._dl_confirm(
            t("Advanced: set the queue_job host and port?"), False
        ):
            return
        settings.host = self._dl_ask(t("queue_job host"), settings.host or "")
        port = self._dl_ask(
            t("queue_job port"), "" if settings.port is None else settings.port
        )
        settings.port = port or None

    def _dl_ask_tuning(self, facts, odoo_version, record=None, others=0):
        """Un Tuning : questionnaire (CPU et RAM préremplis par les faits
        de la cible) ou saisie libre (valeurs actuelles du workspace en
        défaut). Le résultat et ses notes s'affichent avant de revenir."""
        m = _moteur()
        tuning = m.tuning
        choix = self._dl_choice(
            t("How to set the workers?"),
            [t("Questionnaire (recommended)"), t("Free input")],
            default=1,
        )
        if choix == 1:
            questionnaire = tuning.Questionnaire(
                concurrent_users=self._dl_ask_int(
                    t("Concurrent users"), 10, minimum=1
                ),
                cpu_count=self._dl_ask_int(
                    t("CPU cores"), facts.cpu_count or 2, minimum=1
                ),
                ram_mb=self._dl_ask_int(
                    t("RAM (MB)"), facts.ram_mb or 4096, minimum=1
                ),
                db_on_same_host=self._dl_confirm(
                    t("Is PostgreSQL on the same host?"), True
                ),
                other_instances=self._dl_ask_int(
                    t("Other Odoo instances on this host"), others, minimum=0
                ),
                heavy_ratio=self._dl_ask_float(
                    t("Share of heavy requests (0 to 1)"), 0.2
                ),
                long_requests=self._dl_confirm(
                    t("Long requests (big reports, imports)?"), False
                ),
                queue_job=self._dl_confirm(t("Use queue_job?"), True),
                odoo_version=odoo_version,
            ).validate()
            result = tuning.compute(questionnaire)
            if result.queue_job_enabled:
                result.queue_job.channels = tuning.validate_channels(
                    self._dl_ask(
                        t("queue_job channels"), result.queue_job.channels
                    )
                )
                self._dl_ask_queue_job_advanced(result.queue_job)
                result.queue_job.validate()
        else:
            defaults = tuning.defaults_for(odoo_version)
            defaults["workers"] = 2
            if record is not None:
                if record.workers is not None:
                    defaults["workers"] = record.workers
                if record.max_cron_threads is not None:
                    defaults["max_cron_threads"] = record.max_cron_threads
                for key, value in (record.limits or {}).items():
                    if value is not None and key in defaults:
                        defaults[key] = value
            values = {}
            for key in tuning.OPTION_KEYS:
                defaut = defaults[key]
                if key in tuning.SIZE_KEYS:
                    defaut = tuning.format_size(defaut)
                values[key] = self._dl_ask(key, defaut)
            # Une première validation sans queue_job : une saisie fautive
            # lève ici, et le nombre de workers donne le canal par défaut.
            workers = tuning.validate_free(
                values, odoo_version=odoo_version
            ).workers
            current_qj = dict((record.queue_job if record else None) or {})
            queue_job = None
            if self._dl_confirm(
                t("Use queue_job?"), bool(current_qj.get("enabled", True))
            ):
                channels = current_qj.get("channels") or (
                    tuning.default_queue_job(max(workers, 2)).channels
                )
                queue_job = tuning.QueueJobSettings(
                    enabled=True,
                    channels=self._dl_ask(t("queue_job channels"), channels),
                    host=current_qj.get("host"),
                    port=current_qj.get("port"),
                )
                self._dl_ask_queue_job_advanced(queue_job)
            result = tuning.validate_free(
                values, odoo_version=odoo_version, queue_job=queue_job
            )
        print(f"⚙️  {t('Computed settings:')}")
        for key, value in result.options().items():
            print(f"   {key} = {value}")
        if result.queue_job_enabled:
            print(f"   queue_job channels = {result.queue_job.channels}")
        for note in result.notes:
            print(f"   ℹ️  {note.render(t)}")
        return result

    def _dl_ask_ports(self, facts, others, current=None, own=None):
        """Ports HTTP et longpolling ; défaut = l'actuel, sinon le premier
        libre (ni écouté sur la cible, ni déclaré par un autre workspace).
        Les conflits s'affichent ici ; le constructeur de plan les refuse."""
        m = _moteur()
        current = dict(current or {})
        mine = set(own.values()) if own is not None else set()
        pris = (set(facts.listening or []) - mine) | set(others or {})
        http = current.get("http") or premier_port_libre(8069, pris)
        longpolling = current.get("longpolling") or premier_port_libre(
            max(8072, http + 3), pris | {http}
        )
        ports = m.common.Ports(
            http=self._dl_ask_int(t("HTTP port"), http, minimum=1),
            longpolling=self._dl_ask_int(
                t("Longpolling / websocket port"), longpolling, minimum=1
            ),
            xmlrpcs=current.get("xmlrpcs"),
        ).validate()
        for message in m.plan.check_ports(ports, facts, others, own):
            print(f"⚠️  {message.render(t)}")
        return ports

    def _dl_free_workspace(self, records, probe):
        """`~/erplibre_<n>`, le premier n ni découvert ni existant."""
        pris = {r.path for r in records}
        for numero in range(1, 1000):
            chemin = "~/erplibre_%d" % numero
            complet = probe.expand(chemin)
            if complet not in pris and not probe.is_dir(complet):
                return chemin
        return "~/erplibre_deploy"

    def _dl_own_ports(self, record):
        m = _moteur()
        return m.common.Ports.from_dict(
            {"xmlrpcs": None, **(record.ports or {})}
        )

    @staticmethod
    def _dl_config(record):
        """`config_from_record` : elle reprend aussi les réglages
        structurels du .env (`record.compose_settings`)."""
        return _moteur().plan.config_from_record(record)

    def _dl_checkout_root(self, ask=False):
        """Le checkout ERPLibre de la cible, pour une construction locale.

        En local, celui du moteur. Sur SSH, SSH_PATH des paramètres de la
        cible, vide tant qu'on ne l'a pas donné, « ~ » développé par le
        HOME de l'hôte ; `ask` le demande, et la réponse reste dans les
        paramètres pour la construction suivante. Rend None sans chemin
        absolu : le plan refuse alors la construction locale.
        """
        m = _moteur()
        if self._dl_is_local():
            return m.plan.ENGINE_ROOT
        params = getattr(self, "_deploy_local_ssh_params", None) or {}
        chemin = (params.get("SSH_PATH") or "").strip()
        if ask:
            chemin = self._dl_ask(
                t("ERPLibre checkout on the host to build the image from"),
                chemin,
            )
            if isinstance(
                getattr(self, "_deploy_local_ssh_params", None), dict
            ):
                self._deploy_local_ssh_params["SSH_PATH"] = chemin
        if chemin == "~" or chemin.startswith("~/"):
            home = (self._dl_facts().home or "").rstrip("/")
            chemin = home + chemin[1:] if home else chemin
        if not chemin.startswith("/"):
            return None
        return m.common.check_workspace_path(chemin)

    # ------------------------------------------------------------------ #
    # Déployer
    # ------------------------------------------------------------------ #
    def _dl_build_deploy(
        self,
        cfg,
        facts,
        probe,
        records,
        token=None,
        resolve=True,
        security=None,
        interactive=None,
        defer_security=False,
    ):
        """Le plan de `plan_deploy` pour `cfg`, avec les conflits de ports
        et de noms des autres workspaces, le workspace existant au même
        chemin (redéploiement) et les avertissements queue_job. `token`
        donné l'emporte ; sinon `_dl_plan_token(…, resolve)`.

        Un pare-feu ou fail2ban demandé reçoit l'état de l'hôte de
        `_dl_deploy_security` ; `interactive` vaut `resolve` par défaut.
        `defer_security` : voir `plan.plan_deploy`.
        """
        m = _moteur()
        if interactive is None:
            interactive = resolve
        security = self._dl_deploy_security(
            cfg, records, security, interactive
        )
        norm = cfg.normalized(facts)
        ws = norm.workspace
        names = m.workspace.collect_names(records, exclude=ws)
        m.plan.check_names(norm, names)
        existing = None
        if probe.is_dir(ws) and m.workspace.is_workspace(ws, probe):
            existing = m.workspace.inspect(ws, probe, live=False)
        built = m.plan.plan_deploy(
            cfg,
            facts,
            others=m.workspace.collect_ports(records, exclude=ws),
            names=names,
            token=token
            if token is not None
            else self._dl_plan_token(norm, resolve),
            record=existing,
            nginx_index=m.workspace.index_nginx(probe) if cfg.nginx else None,
            security=security,
            records=records,
            defer_security=defer_security,
        )
        built.warnings.extend(m.plan.queue_job_warnings(norm, records))
        return built

    def _dl_deploy_security(self, cfg, records, security, interactive):
        """L'état de sécurité que `plan_deploy` reçoit pour `cfg`.

        None quand `cfg` ne demande ni pare-feu ni fail2ban. Sinon
        `security` s'il a été lu avec sudo, ou relu avec sudo. Sans
        `interactive`, rien ne se demande au terminal : un sudo qui
        exigerait un mot de passe laisse l'état non privilégié, et le
        moteur refuse alors le plan du pare-feu avec sa raison.
        """
        if not (cfg.firewall or cfg.fail2ban):
            return None
        if security is not None and (
            security.firewall.privileged is True or not interactive
        ):
            return security
        return self._dl_security(
            privileged=True, records=records, interactive=interactive
        )

    def _dl_new(self, mode):
        """Les questions d'un nouveau workspace, puis `plan_deploy`."""
        m = _moteur()
        facts, probe, records, others, _names = self._dl_context()
        cfg = m.plan.DeployConfig(
            workspace=self._dl_ask(
                t("Workspace directory"),
                self._dl_free_workspace(records, probe),
            ),
            mode=mode,
            odoo_version=self._dl_ask(
                t("Odoo version"), m.common.DEFAULT_ODOO_VERSION
            ),
        )
        m.common.odoo_major(cfg.odoo_version)
        if mode == "docker":
            # L'image du docker-compose.yml du checkout ne vaut que pour SA
            # version d'Odoo : une autre version se choisit parmi les
            # étiquettes, ou se construit.
            defaut = m.dockerhub.default_image_for(
                m.plan.ENGINE_ROOT, cfg.odoo_version
            )
            options = [
                t("A tag from Docker Hub"),
                t("Build locally (docker/Dockerfile of the checkout)"),
            ]
            if defaut:
                options.insert(
                    0, t("Default image: {image}").format(image=defaut)
                )
            choix = self._dl_choice(t("Which Docker image?"), options, 1)
            choix += 0 if defaut else 1
            if choix == 1:
                cfg.image = defaut
            elif choix == 2:
                cfg.image = self._dl_pick_tag(facts, cfg.odoo_version, defaut)
            else:
                cfg.build_local = True
                cfg.checkout_root = self._dl_checkout_root(
                    ask=not self._dl_is_local()
                )
            methode = self._dl_choice(
                t("Where do the Odoo settings live?"),
                [
                    t("docker-compose flags (.env)"),
                    t("odoo.conf mounted in the container"),
                ],
                default=1,
            )
            cfg.config_method = m.plan.CONFIG_METHODS[methode - 1]
        else:
            cfg.git_url = self._dl_ask(t("Git URL"), cfg.git_url)
            cfg.git_branch = self._dl_ask_branch(
                cfg.git_url, facts.arch, cfg.odoo_version
            )
            lancement = self._dl_choice(
                t("How does Odoo run?"),
                [
                    t("systemd service (starts at boot)"),
                    t("Foreground (started from this menu)"),
                ],
                default=1,
            )
            cfg.run_mode = m.plan.RUN_MODES[lancement - 1]
            if cfg.run_mode == "systemd":
                nom = os.path.basename(cfg.workspace.rstrip("/"))
                cfg.service_name = self._dl_ask(
                    t("systemd service name"),
                    "erplibre_" + m.common.slug(nom),
                )
            cfg.install = self._dl_confirm(
                t("Install Odoo after the clone (make install)?"), True
            )
            if cfg.install:
                cfg.install_os = self._dl_confirm(
                    t(
                        "Install the system build dependencies (make"
                        " install_os)?"
                    ),
                    self._dl_install_os_default(),
                )
        cfg.ports = self._dl_ask_ports(facts, others)
        if self._dl_confirm(t("Compute the workers now?"), True):
            cfg.tuning = self._dl_ask_tuning(
                facts,
                cfg.odoo_version,
                others=len(m.workspace.managed(records)),
            )
        if self._dl_confirm(t("Put nginx in front (domain, SSL)?"), False):
            cfg.nginx = True
            cfg.domains = self._dl_ask_domains([])
            self._dl_ask_ssl(cfg, facts)
            if self._dl_confirm(
                t("Create the Cloudflare DNS records (A/AAAA)?"), False
            ):
                cfg.dns_record = True
                cfg.cloudflare = (
                    cfg.cloudflare or self._dl_cloudflare_credential()
                )
        self._dl_ask_database(cfg)
        built = self._dl_build_deploy(cfg, facts, probe, records)
        self._dl_run_plan(built, self._dl_apply_secrets(built, cfg))

    def _dl_install_os_default(self):
        """Le défaut de la question « make install_os » : les outils de
        compilation de la cible, lus par `probe.probe_build_tools` (un
        aller-retour court), passés à `probe.install_os_default` — oui
        quand l'un manque ou que la cible ne répond pas, non quand tous
        sont présents."""
        m = _moteur()
        item = m.probe.probe_build_tools(self._dl_runner())
        return m.probe.install_os_default(item.value)

    def _dl_ask_branch(self, git_url, arch, odoo_version):
        """La branche d'un clone git, ou None pour celle par défaut.

        Les branches de `git_url` se lisent d'ici, sans invite
        (`probe.list_branches`) ; la suggestion pour l'arch de la cible
        est la réponse par défaut. Une branche absente d'une liste lue se
        redemande. Une branche qui ne nomme pas une arch sans image
        publiée s'avertit, comme dans l'assistant. Liste illisible :
        saisie libre, la raison affichée.
        """
        m = _moteur()
        shown = m.probe.mask_url(git_url)
        print("🔎 " + t("Listing the branches of {url}…").format(url=shown))
        names, reason = m.probe.list_branches(git_url)
        if names is None:
            message = m.probe.branch_list_message(shown, reason)
            print("⚠️  " + message.render(t))
        suggested = m.probe.suggest_branch(names, arch, odoo_version)
        while True:
            branch = (
                self._dl_ask(t("Branch (empty = default)"), suggested or "")
                or None
            )
            if branch is None or names is None or branch in names:
                break
            print(
                "❌ "
                + t("Branch {branch} does not exist in {url}").format(
                    branch=branch, url=shown
                )
            )
        if m.probe.needs_arch_branch(arch):
            if branch and arch.lower() not in branch.lower():
                texte = t("Branch {branch} does not mention {arch}")
                print("⚠️  " + texte.format(branch=branch, arch=arch))
            elif not branch:
                texte = t("The default branch does not mention {arch}")
                print("⚠️  " + texte.format(arch=arch))
        return branch

    def _dl_ask_database(self, cfg):
        """dbfilter, list_db et mot de passe maître d'une config neuve.

        Un joker propose `^%d$` : chaque sous-domaine ouvre la base de son
        nom. En Docker méthode compose, le gestionnaire de bases garderait
        le mot de passe maître de l'image : le menu l'explique et propose
        la méthode odoo.conf. Ailleurs, un gestionnaire exposé exige un mot
        de passe maître à soi ; sans lui, la liste des bases reste cachée.
        """
        wildcard = any(d.startswith("*.") for d in cfg.domains or [])
        cfg.dbfilter = (
            self._dl_ask(
                t("Database filter (dbfilter, empty = none)"),
                "^%d$" if wildcard else (cfg.dbfilter or ""),
            )
            or None
        )
        cfg.list_db = self._dl_confirm(
            t("Show the database manager (list_db)?"),
            cfg.mode == "git" or cfg.config_method == "conf",
        )
        if not cfg.list_db:
            return
        if cfg.mode == "docker" and cfg.config_method == "compose":
            print(
                "⚠️  "
                + t(
                    "With the docker-compose method, the database manager"
                    " keeps the master password of the image."
                )
            )
            if not self._dl_confirm(
                t("Switch this workspace to the odoo.conf method"), True
            ):
                cfg.list_db = False
                return
            cfg.config_method = "conf"
        cfg.admin_passwd = self._dl_ask_password(
            t("Master password of the database manager (hidden): ")
        )
        if cfg.admin_passwd is None and cfg.exposed():
            print(
                "⚠️  "
                + t(
                    "Without a master password of your own, the database"
                    " manager stays hidden."
                )
            )
            cfg.list_db = False

    @_sans_trace
    def _deploy_local_new_docker(self):
        self._dl_new("docker")

    @_sans_trace
    def _deploy_local_new_git(self):
        self._dl_new("git")

    def _dl_pick_tag(self, facts, odoo_version, defaut):
        """Une image choisie dans l'historique Docker Hub, ou saisie.

        Hors ligne, le message d'erreur s'affiche et seules restent l'image
        par défaut et la saisie libre. Une étiquette d'une autre
        architecture que la cible est marquée, et se confirme."""
        m = _moteur()
        print(f"⏳ {t('Reading Docker Hub…')}")
        tags, err = m.dockerhub.list_tags_safe(limit=100)
        paires = m.dockerhub.filter_tags(
            tags, odoo_version=odoo_version, arch=facts.arch
        )[:TAGS_SHOWN]
        if err is not None:
            print(f"⚠️  {err.render(t)}")
            print(
                t(
                    "Docker Hub is unreachable: keep the default or type"
                    " an image."
                )
            )
        for numero, (tag, ok) in enumerate(paires, 1):
            taille = (
                "%d MiB" % (tag.size // (1024 * 1024)) if tag.size else "-"
            )
            marque = f"  ({t('other arch')})" if ok is False else ""
            print(
                "  [%d] %-45s %-19s %10s%s"
                % (
                    numero,
                    tag.name,
                    (tag.last_updated or "-")[:19],
                    taille,
                    marque,
                )
            )
        if defaut:
            question = t(
                "Tag number or image reference (empty = {image})"
            ).format(image=defaut)
        else:
            question = t("Tag number or image reference")
        reponse = ""
        while not reponse:
            reponse = self._dl_ask(question, "")
            if not reponse and defaut:
                return defaut
        if reponse.isdigit() and 1 <= int(reponse) <= len(paires):
            tag, ok = paires[int(reponse) - 1]
            if ok is False and not self._dl_confirm(
                t("This tag is built for another architecture: use it?"),
                False,
            ):
                return self._dl_pick_tag(facts, odoo_version, defaut)
            return m.dockerhub.image_ref(tag.name)
        return reponse

    @_sans_trace
    def _deploy_local_image(self, record=None):
        """Change l'image d'un workspace Docker (`plan_configure(image=…)`)."""
        m = _moteur()
        record = record or self._deploy_local_pick_workspace(("docker",))
        if record is None:
            return
        if record.mode != "docker":
            print(t("Not available in git mode."))
            return
        facts, probe, _records, others, _names = self._dl_context(record.path)
        print(t("Current image: {image}").format(image=record.image or "?"))
        image = self._dl_pick_tag(
            facts,
            record.odoo_version,
            record.image
            or m.dockerhub.default_image_for(
                m.plan.ENGINE_ROOT, record.odoo_version
            ),
        )
        built = m.plan.plan_configure(
            self._dl_config(record),
            facts,
            record,
            image=image,
            nginx_index=m.workspace.index_nginx(probe),
            others=others,
        )
        self._dl_run_plan(built)

    @_sans_trace
    def _deploy_local_assistant(self, record=None):
        """L'assistant Textual « tout en un ».

        La cible est celle de la session, prise à l'entrée du menu : rien
        ne la redemande avant les sondes. Tout ce qui peut demander un mot
        de passe ou le réseau se fait AVANT d'ouvrir l'écran, dans le
        terminal : la connexion, puis les sondes. L'écran rend None,
        ("done", cfg), ("terminal", cfg), ("reprobe", gardées) ou
        ("retarget", gardées) ; les deux derniers referment l'écran, refont
        la sonde ou la cible ici (`_dl_retarget`), et le rouvrent avec les
        réponses gardées (`kept`) et la cible pour laquelle elles ont été
        tapées. Un workspace reconfiguré (`record`) garde son hôte.
        """
        if importlib.util.find_spec("script.todo.deploy_local_form") is None:
            print(
                t(
                    "The assistant is not available: use the other entries"
                    " of this menu."
                )
            )
            return
        from script.todo import deploy_local_form, textual_setup

        if not textual_setup.ensure():
            return
        kept, kept_target = None, None
        while True:
            vu = self._dl_assistant_probes(record, kept)
            if vu is None:
                action = self._dl_choice(
                    t("The probes failed"),
                    [t("Retry"), t("Change target"), t("Cancel")],
                    1,
                )
                if action == 3:
                    return
                if action == 2:
                    record = self._dl_retarget(record)
                continue
            report, records, security, facts = vu
            ctx = self._dl_form_ctx(
                record, report, kept, kept_target, records, security, facts
            )
            result = deploy_local_form.run_deploy_local_form(ctx)
            if not result:
                return
            how, payload = result
            if how in ("reprobe", "retarget"):
                kept, kept_target = payload, ctx["target"]
                if how == "retarget":
                    record = self._dl_retarget(record)
                continue
            break
        cfg = payload
        if how == "done":
            # Le plan a tourné dans l'écran : ses résultats restent dans
            # ctx["results"], le terminal n'en garde que le verdict.
            # ctx["error"] : le moteur a levé avant ou pendant le plan.
            results = ctx.get("results") or []
            failed = bool(ctx.get("error")) or any(
                r.rc != 0 and not r.skipped for r in results
            )
            print(
                t("Deployment failed") if failed else t("Deployment finished")
            )
            if not failed:
                self._dl_after_deploy_check(cfg, report)
        elif how == "terminal":
            # L'écran a montré le plan et reçu « Run ». Le terminal sert à
            # sudo, à ssh -t et à make, et c'est ici seulement qu'un jeton
            # peut se demander. La connexion maîtresse a pu se fermer
            # pendant l'écran : l'aperçu, construit en BatchMode sur une
            # connexion morte, a pu lire un workspace existant comme neuf.
            alive = getattr(self._dl_runner(), "alive", None)
            reopened = alive is not None and not alive()
            if not self._dl_open_connection():
                print(t("Cancelled."))
                return
            secrets = dict(ctx.get("secrets") or {})
            if not secrets:
                secrets = self._dl_form_secrets(cfg, ctx["facts"], True)
            built = ctx["build_plan"](
                cfg, token=secrets.get("cloudflare"), interactive=True
            )
            # Le plan se confirme de nouveau quand il n'est pas celui que
            # l'écran a montré (ctx["shown"]) : sécurité remise au terminal,
            # connexion rouverte, ou plan reconstruit différent.
            deferred = bool((ctx.get("preview") or {}).get("deferred"))
            shown = ctx.get("shown")
            confirm = (
                deferred
                or reopened
                or shown is None
                or list(built.display_lines()) != list(shown)
            )
            if self._dl_run_plan(built, secrets, confirm=confirm):
                self._dl_after_deploy_check(cfg, report)

    def _dl_assistant_probes(self, record, kept):
        """Un tour de sondes de l'assistant : (rapport, workspaces, état de
        sécurité, faits), ou None après l'erreur affichée.

        La connexion se rouvre d'abord, les faits se relisent (un outil
        installé ou un port libéré depuis le tour précédent compte), puis
        les sondes reçoivent ces faits, ces workspaces et cet état : rien
        n'est lu deux fois. Ctrl+C pendant les sondes vaut un échec. Le
        jeton se prend avant tout : une variable d'environnement retirée
        ne passe à aucun sous-processus de cette machine.
        """
        m = _moteur()
        values = self._dl_probe_values(record, kept)
        try:
            self._dl_probe_token(values)
            if not self._dl_open_connection():
                return None
            facts = self._dl_runner().facts(refresh=True)
            records = self._dl_records(live=False)
            security = self._dl_security_quiet(records)
            report = self._dl_run_probes(values, records, security, facts)
        except m.common.DeployLocalError as err:
            print(f"❌ {err.render(t)}")
            return None
        except KeyboardInterrupt:
            print()
            print(t("Cancelled."))
            return None
        return report, records, security, facts

    def _dl_retarget(self, record):
        """La cible redemandée dans le terminal, par la question de l'entrée
        du menu (`_deploy_local_choose_target`) ; rend `record`, ou None
        quand la cible a changé (un workspace de l'ancien hôte n'a plus
        de sens). Un abandon garde la cible et `record`."""
        avant = getattr(self, "_deploy_local_target", None)
        self._deploy_local_choose_target()
        if getattr(self, "_deploy_local_target", None) != avant:
            return None
        return record

    @staticmethod
    def _dl_probe_values(record, kept):
        """Les réponses que les sondes regardent : celles du workspace
        reconfiguré, puis les réponses gardées par l'écran par-dessus."""
        values = {}
        if record is not None:
            values.update(
                workspace=record.path,
                odoo_version=record.odoo_version,
                git_branch=getattr(record, "git_branch", None),
                domains=list(record.domains or []),
            )
        values.update(kept or {})
        return values

    def _dl_after_deploy_check(self, cfg, report):
        """Après un déploiement réussi derrière nginx, propose de vérifier
        l'accès de l'extérieur : HTTPS des domaines, ports Odoo fermés,
        SSH ouvert. Le rapport des sondes donne l'adresse publique et les
        enregistrements mandatés par Cloudflare."""
        domains = list(getattr(cfg, "domains", None) or [])
        if not (getattr(cfg, "nginx", False) and domains):
            return
        if not self._dl_confirm(t("Check the external access now?"), True):
            return
        ports = getattr(cfg, "ports", None)
        if isinstance(ports, dict):
            valeurs = [
                ports.get(k) for k in ("http", "longpolling", "xmlrpcs")
            ]
        else:
            valeurs = [
                getattr(ports, k, None)
                for k in ("http", "longpolling", "xmlrpcs")
            ]
        ports = [int(p) for p in valeurs if p]
        self._dl_print_report(self._dl_check_external(domains, ports, report))

    def _dl_form_secrets(self, cfg, facts, interactive):
        """{"cloudflare": jeton} quand la config met à jour le DNS ou fait
        écrire le .ini par le plan ; {} sinon."""
        norm = cfg.normalized(facts)
        if not (norm.dns_record or self._dl_needs_plan_token(norm)):
            return {}
        if norm.cloudflare_token is not None:
            return {"cloudflare": norm.cloudflare_token}
        cred = norm.cloudflare or getattr(self, "_deploy_local_cf", None)
        if cred is None:
            cred = _moteur().certificate.CloudflareCredential()
        return {"cloudflare": self._dl_cloudflare_token(cred, interactive)}

    def _dl_form_ctx(
        self,
        record=None,
        report=None,
        kept=None,
        kept_target=None,
        records=None,
        security=_UNSET,
        facts=None,
    ):
        """Le contexte préchargé de l'assistant (`run_deploy_local_form`).

        La boucle de l'assistant donne les faits, les workspaces et l'état
        de sécurité qu'elle vient de lire : aucune redécouverte, aucun
        second aller-retour SSH. Appelé seul, il les lit. L'adresse
        publique, les branches et la branche suggérée viennent du rapport
        des sondes ; les étiquettes Docker Hub, du cache de la session.
        """
        m = _moteur()
        runner = self._dl_runner()
        if facts is None:
            facts = self._dl_facts()
        if records is None:
            records = self._dl_records(live=False)
        if security is _UNSET:
            security = self._dl_security_quiet(records)
        probe = self._dl_probe()
        tags = self._dl_hub_tags(facts.arch)
        err = (getattr(self, "_deploy_local_hub_tags", None) or ([], None))[1]
        suggested = None
        if report is not None:
            suggested = (report.value("branch.suggested") or {}).get("branch")

        # Appelés PENDANT l'écran Textual : rien n'y lit le terminal. Un
        # aperçu sans jeton en mémoire vérifie le .ini au lieu de l'écrire.
        # L'état de sécurité lu avec sudo se garde d'un aperçu à l'autre ;
        # `interactive` (le chemin du terminal, écran fermé) peut demander
        # le mot de passe sudo pour le relire. Un aperçu sans cet état
        # remet le pare-feu et fail2ban au terminal (`defer_security`) ;
        # « deferred » dit alors au terminal de montrer le plan complet et
        # de le faire confirmer.
        lu = {}

        def build_plan(cfg, token=None, interactive=False):
            sec = self._dl_deploy_security(
                cfg, records, lu.get("security"), interactive
            )
            if sec is not None:
                lu["security"] = sec
            built = self._dl_build_deploy(
                cfg,
                facts,
                probe,
                records,
                token=token,
                resolve=False,
                security=sec,
                interactive=interactive,
                defer_security=not interactive,
            )
            if not interactive:
                lu["deferred"] = any(
                    s.id == "security-deferred" for s in built.steps
                )
            return built

        def resolve_secrets(cfg):
            return self._dl_form_secrets(cfg, facts, False)

        return {
            "target": runner.target,
            "facts": facts,
            "records": records,
            "tags": tags,
            "tags_error": err.render(t) if err is not None else None,
            "default_image": m.dockerhub.default_image(m.plan.ENGINE_ROOT),
            "public_ipv4": report.value("dns.public_ipv4") if report else None,
            "public_ipv6": report.value("dns.public_ipv6") if report else None,
            "checkout_root": self._dl_checkout_root(),
            "kdbx_available": bool(self._dl_config_text(["kdbx", "path"])),
            "record": record,
            "build_plan": build_plan,
            "runner": runner,
            "resolve_secrets": resolve_secrets,
            "security": security,
            "preview": lu,
            "report": report,
            "branches": report.value("branch.list") if report else None,
            "suggested_branch": suggested,
            "kept_values": kept,
            "kept_target": kept_target,
            # La source du jeton que les sondes ont prise : le formulaire
            # part d'elle, sinon il jugerait périmé un rapport à jour.
            "cloudflare": self._dl_cf_values(None),
            "can_retarget": record is None,
            "roots": self._dl_roots() or list(m.workspace.DEFAULT_ROOT_GLOBS),
        }

    # ------------------------------------------------------------------ #
    # Sondes et vérification de l'extérieur
    # ------------------------------------------------------------------ #
    def _dl_cf_values(self, values):
        """La source du jeton Cloudflare des réponses (cf_source, cf_ini,
        cf_kdbx, cf_env) : celle de la session, puis chaque réponse donnée
        par-dessus."""
        m = _moteur()
        cred = getattr(self, "_deploy_local_cf", None)
        cred = cred or m.certificate.CloudflareCredential()
        cf = {
            "cf_source": cred.source,
            "cf_ini": cred.ini_path,
            "cf_kdbx": cred.kdbx_entry,
            "cf_env": cred.env_var,
        }
        for key in cf:
            if (values or {}).get(key):
                cf[key] = values[key]
        return cf

    def _dl_probe_token(self, values):
        """(jeton ou None, source « type:détail ») pour les sondes.

        Ne demande jamais rien : le cache de la session, sinon la variable
        d'environnement (retirée, puis gardée en cache), sinon l'entrée
        d'un coffre qui s'ouvre sans question. Un .ini n'est jamais lu par
        une sonde : sa source rend None. Appelé AVANT tout sous-processus
        qui hériterait de l'environnement.
        """
        m = _moteur()
        source = m.probe.cf_token_source(self._dl_cf_values(values))
        kind, _sep, detail = source.partition(":")
        key = (kind, detail)
        cache = getattr(self, "_deploy_local_cf_token", None)
        if cache is not None and cache[0] == key:
            return cache[1], source
        token = None
        if kind == "env":
            token = m.common.pop_env_secret(detail, label="cloudflare")
        elif kind == "kdbx":
            value = self._dl_kdbx_probe_lookup(detail)
            if isinstance(value, str) and value.strip():
                token = m.common.Secret(value.strip(), label="cloudflare")
        if token is not None:
            self._deploy_local_cf_token = (key, token)
        return token, source

    def _dl_hub_tags(self, arch):
        """Les étiquettes Docker Hub (Tag, arch_ok) pour `arch`.

        Lues une fois par session, sans filtre (une autre cible n'a pas la
        même architecture) ; ni une nouvelle sonde ni une autre cible ne
        les relisent. Une erreur reste en cache avec la liste vide.
        """
        m = _moteur()
        cache = getattr(self, "_deploy_local_hub_tags", None)
        if cache is None:
            print(f"⏳ {t('Reading Docker Hub…')}")
            tags, err = m.dockerhub.list_tags_safe(limit=100)
            cache = (list(tags or []), err)
            self._deploy_local_hub_tags = cache
        return m.dockerhub.filter_tags(cache[0], arch=arch)

    def _dl_run_probes(
        self, values=None, records=None, security=_UNSET, facts=None
    ):
        """Les sondes de la cible puis de cette machine, dans le terminal.

        `values` : les réponses qui orientent les sondes (workspace,
        version d'Odoo, dépôt et branche git, domaines, source du jeton) ;
        absentes, les défauts de l'assistant. Le jeton se prend D'ABORD :
        une variable d'environnement est retirée avant le `sh -s` local ou
        le `git ls-remote` qui l'hériteraient. Une ProbeError (faits
        illisibles) remonte ; tout le reste devient « inconnu ».
        """
        m = _moteur()
        from script.todo import deploy_local_form

        values = dict(values or {})
        runner = self._dl_runner()
        texte = t("Probing {target}…")
        print("🔎 " + texte.format(target=self._dl_target_text(runner.target)))
        token, source = self._dl_probe_token(values)

        def progress(message):
            print("   ⏳ " + message.render(t))

        if facts is None:
            facts = runner.facts(refresh=True)
        if records is None:
            records = self._dl_records(live=False)
        cf = self._dl_cf_values(values)
        workspace = values.get("workspace") or (
            deploy_local_form.default_workspace(facts.home, records)
        )
        kw = {}
        if security is not _UNSET:
            kw["security"] = security
        report = m.probe.probe_host(
            runner,
            workspace=workspace,
            cf_ini=cf["cf_ini"] if cf["cf_source"] == "ini" else None,
            records=records,
            facts=facts,
            progress=progress,
            **kw,
        )
        domains = m.probe.split_domains(values.get("domains") or [])
        if not domains:
            for record in m.workspace.managed(records):
                for name in record.domains or []:
                    if name not in domains:
                        domains.append(name)
        m.probe.probe_local(
            report,
            git_url=values.get("git_url") or m.common.DEFAULT_GIT_URL,
            branch=values.get("git_branch") or None,
            arch=facts.arch,
            odoo_version=values.get("odoo_version")
            or m.common.DEFAULT_ODOO_VERSION,
            token=token,
            token_source=source,
            domains=domains,
            kdbx_path=self._dl_config_text(["kdbx", "path"]),
            kdbx_lookup=self._dl_kdbx_probe_lookup,
            kdbx_entry=cf["cf_kdbx"] or "cloudflare_api_token",
            progress=progress,
        )
        counts = report.counts()
        print(
            "✅ "
            + t(
                "Probes done: {blocks} blocking, {warnings} warning(s)"
            ).format(
                blocks=counts.get(m.probe.BLOCK, 0),
                warnings=counts.get(m.probe.WARN, 0),
            )
        )
        return report

    def _dl_print_report(self, report, checklist=None):
        """Le rapport par catégorie (en-tête 🔬 puis une ligne par item),
        puis la liste de suivi quand elle est donnée."""
        m = _moteur()
        for category, _items in report.by_category():
            label = m.probe.CATEGORY_LABELS.get(category, category)
            print(f"🔬 {t(label)}")
            for line in report.lines(t, category=category):
                print(f"   {line}")
        if checklist is not None:
            for line in checklist.lines(t):
                print(line)

    @_sans_trace
    def _deploy_local_inspect(self):
        """Les sondes de la cible, affichées ; aucune question. Le rapport
        est celui que l'assistant lit avant d'ouvrir son écran."""
        self._dl_probe_token(None)
        if not self._dl_open_connection():
            return
        records = self._dl_records(live=False)
        security = self._dl_security_quiet(records)
        report = self._dl_run_probes(None, records, security)
        self._dl_print_report(report)

    def _dl_host_public_ip(self):
        """L'adresse IPv4 publique de l'hôte, lue PAR l'hôte (curl, sinon
        wget), ou None : une cible SSH sans rapport de sondes."""
        m = _moteur()
        runner = self._dl_runner()
        facts = self._dl_facts()
        for argv in m.probe.public_ip_argvs(4):
            if (facts.commands or {}).get(argv[0]) is False:
                continue
            rc, out = runner.capture(argv, timeout=m.probe.PUBLIC_IP_TIMEOUT)
            if rc != 0:
                continue
            try:
                return m.common.check_ip((out or "").strip(), 4)
            except m.common.ValidationError:
                continue
        return None

    def _dl_external_address(self, report=None):
        """(adresse à tester, port SSH, vu de la cible, items de l'adresse).

        Sur SSH : où mène vraiment l'alias (`ssh -G`, sans connexion), et
        l'adresse publique de l'hôte quand l'adresse SSH n'est pas joignable
        de l'extérieur. Sur cette machine : son adresse publique, le port
        de `probe.local_ssh_port` (None : SSH non vérifié), et la
        vérification se fait depuis la cible elle-même.
        """
        m = _moteur()
        runner = self._dl_runner()
        public = report.value("dns.public_ipv4") if report else None
        if isinstance(runner, m.runner.SshRunner):
            if report is None:
                public = self._dl_host_public_ip()
            endpoint = m.probe.ssh_endpoint(
                runner.host, runner.port, runner.user
            )
            address, items = m.probe.external_address(
                endpoint,
                public,
                local_public_ipv4=m.dns_record.public_ip(4),
            )
            return address, endpoint.port, False, items
        port = m.probe.local_ssh_port(self._dl_facts())
        return public or m.dns_record.public_ip(4), port, True, []

    def _dl_check_external(self, domains, odoo_ports, report=None):
        """L'accès à la cible vu de cette machine (`probe.check_external`).

        Un domaine dont l'enregistrement est mandaté par Cloudflare (lu
        dans le rapport) se vérifie aussi par Cloudflare ; l'IPv6 publique
        du rapport fait vérifier les ports Odoo en IPv6.
        """
        m = _moteur()
        address, ssh_port, from_target, items = self._dl_external_address(
            report
        )
        proxied = []
        for name in domains:
            value = report.value("dns.record." + name) if report else None
            if isinstance(value, dict) and value.get("proxied"):
                proxied.append(name)
        texte = t("Checking the external access of {target}…")
        print("🌐 " + texte.format(target=self._dl_target_text()))
        return m.probe.check_external(
            address,
            domains=list(domains),
            odoo_ports=list(odoo_ports),
            ssh_port=ssh_port,
            from_target=from_target,
            address_items=items,
            public_ipv6=report.value("dns.public_ipv6") if report else None,
            proxied=proxied,
            progress=lambda message: print("   ⏳ " + message.render(t)),
        )

    @_sans_trace
    def _deploy_local_check_external(self, record=None):
        """HTTPS des domaines, ports Odoo fermés (derrière nginx) et SSH
        ouvert, vus de cette machine, pour un workspace ; ses domaines,
        sinon demandés."""
        record = record or self._deploy_local_pick_workspace()
        if record is None:
            return
        domains = list(record.domains or [])
        if not domains:
            domains = lire_domaines(
                self._dl_ask(t("Domains to check (comma separated)"))
            )
        if not domains:
            return
        # Ports Odoo attendus fermés seulement derrière nginx : sans nginx,
        # le pare-feu les ouvre exprès.
        ports = record.declared_ports() if record.nginx else []
        report = self._dl_check_external(domains, ports)
        self._dl_print_report(report)

    # ------------------------------------------------------------------ #
    # Configurer
    # ------------------------------------------------------------------ #
    @_sans_trace
    def _deploy_local_ports(self, record=None):
        m = _moteur()
        record = record or self._deploy_local_pick_workspace()
        if record is None:
            return
        facts, probe, _records, others, _names = self._dl_context(record.path)
        ports = self._dl_ask_ports(
            facts, others, record.ports, self._dl_own_ports(record)
        )
        built = m.plan.plan_configure(
            self._dl_config(record),
            facts,
            record,
            ports=ports,
            nginx_index=m.workspace.index_nginx(probe),
            others=others,
        )
        self._dl_run_plan(built)

    @_sans_trace
    def _deploy_local_workers(self, record=None):
        m = _moteur()
        record = record or self._deploy_local_pick_workspace()
        if record is None:
            return
        facts, probe, records, others, _names = self._dl_context(record.path)
        cfg = self._dl_config(record)
        tuning = self._dl_ask_tuning(
            facts,
            record.odoo_version or m.common.DEFAULT_ODOO_VERSION,
            record,
            others=len(
                [
                    r
                    for r in m.workspace.managed(records)
                    if r.path != record.path
                ]
            ),
        )
        built = m.plan.plan_configure(
            cfg,
            facts,
            record,
            tuning=tuning,
            nginx_index=m.workspace.index_nginx(probe),
            others=others,
        )
        cfg.tuning = tuning
        built.warnings.extend(m.plan.queue_job_warnings(cfg, records))
        self._dl_run_plan(built)

    @_sans_trace
    def _deploy_local_dbfilter(self, record=None):
        """dbfilter, list_db et mot de passe maître d'un workspace.

        En Docker méthode compose, le gestionnaire de bases garderait le
        mot de passe maître de l'image : le menu l'explique et propose de
        passer à la méthode odoo.conf (un redéploiement par-dessus, qui
        garde .env et les données) ou de cacher la liste des bases.
        """
        m = _moteur()
        record = record or self._deploy_local_pick_workspace()
        if record is None:
            return
        facts, probe, records, others, _names = self._dl_context(record.path)
        cfg = self._dl_config(record)
        wildcard = any(m.common.is_wildcard(d) for d in record.domains or [])
        dbfilter = self._dl_ask(
            t("Database filter (dbfilter, empty = none)"),
            "^%d$" if wildcard and not record.dbfilter else record.dbfilter,
        )
        compose = record.mode == "docker" and cfg.config_method == "compose"
        list_db = self._dl_confirm(
            t("Show the database manager (list_db)?"),
            record.list_db is True or (record.list_db is None and not compose),
        )
        switch = False
        if list_db and compose:
            print(
                "⚠️  "
                + t(
                    "With the docker-compose method, the database manager"
                    " keeps the master password of the image."
                )
            )
            choix = self._dl_choice(
                t("What to do?"),
                [
                    t("Switch this workspace to the odoo.conf method"),
                    t("Hide the database manager"),
                ],
                default=1,
            )
            switch = choix == 1
            list_db = switch
        if list_db:
            cfg.admin_passwd = self._dl_ask_password(
                t(
                    "Master password of the database manager"
                    " (hidden, empty = keep): "
                )
            )
        if switch:
            cfg.config_method = "conf"
            cfg.list_db = True
            cfg.dbfilter = dbfilter or None
            built = self._dl_build_deploy(cfg, facts, probe, records)
        else:
            built = m.plan.plan_configure(
                cfg,
                facts,
                record,
                dbfilter=dbfilter,
                list_db=list_db,
                nginx_index=m.workspace.index_nginx(probe),
                others=others,
            )
        self._dl_run_plan(built)

    # ------------------------------------------------------------------ #
    # Sécurité : pare-feu et fail2ban
    # ------------------------------------------------------------------ #
    def _dl_sudo_silent(self):
        """Vrai quand sudo passe sans rien demander au terminal.

        En local : un ticket en cours ou NOPASSWD (`sudo -n true`). En
        SSH : un mode sudo autre que « tty », qui, lui, tape le mot de
        passe dans le terminal hérité.
        """
        runner = self._dl_runner()
        if getattr(runner, "dry_run", False):
            return True
        if self._dl_is_local():
            return bool(runner.sudo_ready())
        mode = getattr(runner, "effective_sudo_mode", None)
        return mode is None or mode() != "tty"

    def _dl_security(self, privileged=False, records=None, interactive=True):
        """Le HostSecurity de la cible (`workspace.host_security`).

        `privileged` lance les sondes sous sudo ; en local, le ticket se
        prend d'abord dans le terminal. Sans `interactive`, un sudo qui
        demanderait un mot de passe ramène la lecture au non privilégié.
        `records` None : les workspaces découverts, sans sonde d'état.
        """
        m = _moteur()
        runner = self._dl_runner()
        facts = self._dl_facts()
        if privileged and not interactive and not self._dl_sudo_silent():
            privileged = False
        if privileged and interactive:
            self._dl_sudo_ticket()
        if records is None:
            records = self._dl_records(live=False)
        return m.workspace.host_security(
            runner, records, facts, privileged=privileged
        )

    def _dl_security_quiet(self, records):
        """`_dl_security` non privilégié, ou None quand la cible ne se lit
        pas : un affichage d'état n'arrête pas la vue qui le porte."""
        from script.deploy_local.common import DeployLocalError

        try:
            return self._dl_security(privileged=False, records=records)
        except (DeployLocalError, OSError):
            return None

    @staticmethod
    def _dl_print_messages(messages, indent=""):
        for message in messages:
            print(f"{indent}{message.render(t)}")

    def _dl_print_host_security(self, records):
        """Le bloc « Sécurité de l'hôte » de la vue : l'état du pare-feu et
        de fail2ban, puis chaque alerte d'exposition marquée ⚠️."""
        sec = self._dl_security_quiet(records)
        print()
        print(f"🛡️  {t('Host security')}")
        if sec is None:
            print(f"   {t('Host security state unavailable')}")
            return
        for line in sec.lines():
            alerte = any(line is alert for alert in sec.alerts)
            marque = "⚠️  " if alerte else ""
            print(f"   {marque}{line.render(t)}")

    # -- pare-feu ------------------------------------------------------- #
    def _deploy_local_firewall(self, record=None):
        """Sous-menu du pare-feu de la cible. Le pare-feu est celui de
        l'hôte : `record` (menu d'un workspace) ne restreint rien.
        L'entrée [4] reste toujours listée, pour une numérotation stable."""
        choices = [
            {"prompt_description": t("Deploy - Firewall - Configure")},
            {"prompt_description": t("Deploy - Firewall - Status")},
            {
                "prompt_description": t(
                    "Deploy - Firewall - Remove the ERPLibre rules"
                )
            },
            {"prompt_description": t("Deploy - Firewall - Roll back now")},
        ]
        help_info = self.fill_help_info(choices)
        while True:
            texte = t("Firewall of {target}")
            print("🧱 " + texte.format(target=self._dl_target_text()))
            status = str(click.prompt(help_info)).strip()
            print()
            if status == "0":
                return False
            elif status == "1":
                self._dl_firewall_configure()
            elif status == "2":
                self._dl_firewall_status()
            elif status == "3":
                self._dl_firewall_remove()
            elif status == "4":
                self._dl_firewall_rollback()
            else:
                print(t("Command not found !"))

    def _dl_firewall_plan(self, sec, build):
        """Le plan de `build()`, ou None après l'erreur du moteur.

        Faits non privilégiés, garde en attente, conflit ufw : le moteur
        refuse, le message s'affiche et le sous-menu reprend. Une garde en
        attente renvoie en plus à l'entrée « Annuler maintenant ».
        """
        m = _moteur()
        try:
            return build()
        except m.common.ValidationError as err:
            print(f"❌ {err.render(t)}")
            if sec.firewall.rollback_armed is True:
                print(
                    "   "
                    + t(
                        "Use entry [4] (Roll back now) to undo the"
                        " unconfirmed change, or wait for the timer."
                    )
                )
            return None

    def _dl_print_searched(self):
        """Les racines de la recherche, avant un plan du pare-feu ou de
        fail2ban : un workspace hors de ces racines n'y est pas vu."""
        texte = t("Workspaces searched in {roots}")
        print("🔎 " + texte.format(roots=self._dl_roots_text()))

    def _dl_offer_forget(self, built, cfg, rebuild):
        """Le plan, après avoir proposé d'oublier chaque workspace que la
        recherche ne voit pas et dont une règle est gardée.

        Les chemins viennent des avertissements de report (CARRY_KEYS),
        tels qu'enregistrés. Oublier rouvre ses ports Odoo ou retire sa
        prison : le défaut est oui quand son répertoire n'existe plus, non
        sinon. Un chemin oublié entre dans `cfg.forget`, et `rebuild()`
        refait le plan (None : le moteur a refusé, rien ne tourne).
        """
        chemins = []
        for warning in built.warnings:
            if warning.key not in CARRY_KEYS:
                continue
            chemin = warning.params.get("path")
            if chemin and chemin not in chemins:
                chemins.append(chemin)
                print(f"⚠️  {warning.render(t)}")
        if not chemins:
            return built
        probe = self._dl_probe()
        oublies = list(getattr(cfg, "forget", None) or [])
        for chemin in chemins:
            question = t(
                "Forget {path}? Its Odoo ports reopen / its jail is removed"
            ).format(path=chemin)
            if self._dl_confirm(question, not probe.is_dir(chemin)):
                if chemin not in oublies:
                    oublies.append(chemin)
        if oublies == list(getattr(cfg, "forget", None) or []):
            return built
        cfg.forget = oublies
        cfg.validate()
        return rebuild()

    @staticmethod
    def _dl_firewall_ready(fw):
        """Vrai, ou l'erreur du moteur : faits lus sans sudo, garde SSH
        encore en attente."""
        m = _moteur()
        m.firewall.require_privileged(fw)
        m.firewall.require_no_pending_guard(fw)
        return True

    @_sans_trace
    def _dl_firewall_configure(self):
        """Les questions du pare-feu, puis `plan_firewall`.

        Outil (automatique ou forcé), ports SSH détectés et modifiables,
        restriction SSH (désactivée par défaut, rappel du risque),
        fermeture des ports Odoo derrière nginx, publication Docker sur
        127.0.0.1, délai de la garde quand une garde s'applique.
        """
        m = _moteur()
        fw_mod = m.firewall
        runner = self._dl_runner()
        facts = self._dl_facts()
        records = self._dl_records(live=False)
        sec = self._dl_security(privileged=True, records=records)
        fw = sec.firewall
        self._dl_print_messages(fw_mod.status_lines(fw), "   ")
        # Les refus qui ne dépendent d'aucune réponse tombent avant la
        # première question.
        if not self._dl_firewall_plan(
            sec, lambda: self._dl_firewall_ready(fw)
        ):
            return
        choix = self._dl_choice(
            t("Firewall tool"),
            [
                t("automatic: {backend}").format(backend=sec.backend or "?"),
                "ufw",
                "firewalld",
                "nftables",
            ],
            default=1,
        )
        cfg = fw_mod.FirewallConfig(backend=fw_mod.BACKEND_CHOICES[choix - 1])

        detectes, notes = fw_mod.ssh_ports(fw)
        self._dl_print_messages(notes, "⚠️  ")
        liste = ", ".join(str(p) for p in detectes)
        print(t("SSH port(s): {ports}").format(ports=liste))
        ports = lire_ports(
            self._dl_ask(
                t("SSH ports to keep open (comma separated)"),
                ",".join(str(p) for p in detectes),
            )
        )
        # Les ports détectés restent « détectés » ([]) : relus à
        # l'application, ils suivent un sshd reconfiguré entre-temps.
        if ports and sorted(set(ports)) != sorted(detectes):
            cfg.ssh_ports = ports

        if self._dl_confirm(
            t("Restrict SSH to some addresses? (lockout risk)"), False
        ):
            print(
                click.style(
                    t(
                        "Only these addresses will reach SSH: keep the"
                        " current one in the list."
                    ),
                    fg="red",
                )
            )
            client = fw_mod.operator_ip(fw)
            sources = lire_liste(
                self._dl_ask(
                    t("Addresses or networks allowed to reach SSH (comma)"),
                    client or "",
                )
            )
            cfg.ssh_allow = [fw_mod.check_cidr(x) for x in sources]
            if not cfg.ssh_allow:
                print(t("No address given: SSH stays open to everyone."))

        cfg.close_odoo_ports = self._dl_confirm(
            t("Close the Odoo ports of the workspaces behind nginx?"), True
        )
        exposures = [
            fw_mod.WorkspaceExposure.from_record(r, facts)
            for r in m.workspace.managed(records)
            if r.mode in m.workspace.MODES
        ]
        cibles = fw_mod.docker_bind_targets(exposures)
        if cibles:
            cfg.docker_bind_loopback = self._dl_confirm(
                t(
                    "Publish Odoo on 127.0.0.1 for {count} Docker"
                    " workspace(s) behind nginx (restarts them)?"
                ).format(count=len(cibles)),
                True,
            )

        mode = fw_mod.guard_mode(runner.target, fw)
        if mode != "none":
            defaut = fw_mod.guard_delay(cfg, facts, mode)
            minutes = self._dl_ask_int(
                t("Rollback delay of the SSH guard (minutes)"),
                defaut,
                minimum=fw_mod.GUARD_MIN,
            )
            if minutes != defaut:
                cfg.guard_minutes = minutes
        cfg.validate()
        self._dl_print_searched()
        built = self._dl_firewall_plan(
            sec, lambda: m.plan.plan_firewall(cfg, facts, sec, records)
        )
        if built is not None:
            built = self._dl_offer_forget(
                built,
                cfg,
                lambda: self._dl_firewall_plan(
                    sec, lambda: m.plan.plan_firewall(cfg, facts, sec, records)
                ),
            )
        if built is not None:
            self._dl_run_plan(built)

    @_sans_trace
    def _dl_firewall_status(self):
        """L'état lu avec sudo, puis la sortie brute de l'outil actif."""
        m = _moteur()
        sec = self._dl_security(privileged=True)
        self._dl_print_messages(m.firewall.status_lines(sec.firewall), "   ")
        for line in sec.firewall.raw_status:
            print(f"   {line}")

    @_sans_trace
    def _dl_firewall_remove(self):
        m = _moteur()
        facts = self._dl_facts()
        sec = self._dl_security(privileged=True)
        built = self._dl_firewall_plan(
            sec, lambda: m.plan.plan_firewall_remove(facts, sec)
        )
        if built is not None:
            self._dl_run_plan(built)

    @_sans_trace
    def _dl_firewall_rollback(self):
        """La remise en état d'une garde en attente, tout de suite.

        Des faits lus avec sudo et sans garde en attente (ni minuteur
        armé, ni marqueur `pending`) : rien à annuler, le dit et revient.
        Des faits non privilégiés passent au moteur, qui le refuse.
        """
        m = _moteur()
        facts = self._dl_facts()
        sec = self._dl_security(privileged=True)
        fw = sec.firewall
        if (
            fw.privileged is True
            and fw.rollback_armed is not True
            and fw.guard_pending is not True
        ):
            print(t("No SSH guard is pending."))
            return
        built = self._dl_firewall_plan(
            sec, lambda: m.plan.plan_firewall_rollback(facts, sec)
        )
        if built is not None:
            self._dl_run_plan(built)

    # -- fail2ban ------------------------------------------------------- #
    def _deploy_local_fail2ban(self, record=None):
        """Sous-menu fail2ban de la cible ; comme le pare-feu, il vaut pour
        l'hôte et `record` ne restreint rien."""
        choices = [
            {"prompt_description": t("Deploy - fail2ban - Configure")},
            {
                "prompt_description": t(
                    "Deploy - fail2ban - Status and banned IPs"
                )
            },
            {"prompt_description": t("Deploy - fail2ban - Unban an IP")},
            {
                "prompt_description": t(
                    "Deploy - fail2ban - Remove the ERPLibre jails"
                )
            },
        ]
        help_info = self.fill_help_info(choices)
        while True:
            texte = t("fail2ban of {target}")
            print("🚨 " + texte.format(target=self._dl_target_text()))
            status = str(click.prompt(help_info)).strip()
            print()
            if status == "0":
                return False
            elif status == "1":
                self._dl_fail2ban_configure()
            elif status == "2":
                self._dl_fail2ban_status()
            elif status == "3":
                self._dl_fail2ban_unban()
            elif status == "4":
                self._dl_fail2ban_remove()
            else:
                print(t("Command not found !"))

    @staticmethod
    def _dl_odoo_targets(records, facts, sec):
        """Les OdooTarget des workspaces, vus par fail2ban.

        `ports_closed` suit la règle du plan (`plan.odoo_ports_closed`)
        sans pare-feu dans le même plan : Odoo n'écoute qu'en boucle
        locale, ou chacun de ses ports est fermé par nos règles actives,
        sauf une publication Docker rootful, que le pare-feu ne ferme pas.
        """
        m = _moteur()
        cibles = []
        for record in m.workspace.managed(records):
            if record.mode not in m.workspace.MODES:
                continue
            cible = m.fail2ban.OdooTarget.from_record(
                record, facts, [c.name for c in cibles]
            )
            cible.ports_closed = m.plan.odoo_ports_closed(cible, sec.firewall)
            cibles.append(cible)
        return cibles

    @staticmethod
    def _dl_log_source_text(source):
        """La source d'une prison Odoo, telle que la vue la nomme."""
        if source.kind == "journal":
            return source.journalmatch or "?"
        if source.kind == "file":
            return source.logpath or "?"
        return t("none")

    @_sans_trace
    def _dl_fail2ban_configure(self):
        """Les questions de fail2ban, puis `plan_fail2ban`.

        L'état et la source de journal de chaque workspace s'affichent
        d'abord ; puis les prisons, le proxy de CDN quand nginx sert un
        workspace, les workspaces dont la prison Odoo est sautée et
        pourquoi, les réglages de bannissement, les adresses jamais
        bannies et les corrections (proxy_mode, source du journal), qui
        redémarrent les workspaces listés.
        """
        m = _moteur()
        f2b_mod = m.fail2ban
        facts = self._dl_facts()
        records = self._dl_records(live=False)
        sec = self._dl_security(privileged=True, records=records)
        f2b = sec.fail2ban
        self._dl_print_messages(f2b_mod.status_lines(f2b), "   ")
        cfg = f2b_mod.Fail2banConfig()
        cibles = self._dl_odoo_targets(records, facts, sec)
        for cible in cibles:
            source = f2b_mod.odoo_source(cfg, cible, f2b)
            print(
                "   "
                + t("{path}: Odoo log from {source}").format(
                    path=cible.path, source=self._dl_log_source_text(source)
                )
            )

        cfg.sshd = self._dl_confirm(t("Jail sshd?"), True)
        cfg.odoo = self._dl_confirm(
            t("Jail Odoo login (one per workspace)?"), True
        )
        cfg.nginx = self._dl_confirm(t("Jails nginx?"), facts.has("nginx"))
        cfg.recidive = self._dl_confirm(
            t("Jail recidive (long ban of repeat offenders)?"), True
        )
        if any(c.behind_nginx for c in cibles):
            cfg.behind_cdn = self._dl_confirm(
                t(
                    "Do the sites go through a CDN proxy such as Cloudflare"
                    " (proxied DNS)?"
                ),
                False,
            )
        if cfg.odoo:
            for cible in cibles:
                source = f2b_mod.odoo_source(cfg, cible, f2b)
                if source.kind == "none":
                    self._dl_print_messages(source.warnings, "⚠️  ")

        if self._dl_confirm(
            t(
                "Change the ban settings? (5 tries in 10 min, 1 h ban,"
                " 1 week for recidive)"
            ),
            False,
        ):
            cfg.maxretry = self._dl_ask_int(
                t("Failed attempts before a ban (maxretry)"),
                cfg.maxretry,
                minimum=1,
            )
            cfg.findtime = self._dl_ask_int(
                t("Window in seconds (findtime)"), cfg.findtime, minimum=60
            )
            cfg.bantime = self._dl_ask_int(
                t("Ban duration in seconds (bantime)"),
                cfg.bantime,
                minimum=60,
            )
            if cfg.recidive:
                cfg.recidive_bantime = self._dl_ask_int(
                    t("Ban duration of recidive in seconds"),
                    cfg.recidive_bantime,
                    minimum=60,
                )

        controleur = m.firewall.operator_ip(sec.firewall)
        print(
            t("Always ignored: {addresses}").format(
                addresses=" ".join(f2b_mod.ignore_ips(cfg, controleur))
            )
        )
        cfg.ignore_ips = lire_liste(
            self._dl_ask(
                t("Other addresses never banned (comma, empty = none)"), ""
            )
        )
        cfg.validate()

        a_corriger = []
        if cfg.odoo:
            for cible in cibles:
                source = f2b_mod.odoo_source(cfg, cible, f2b)
                if source.kind != "none" and source.fixes:
                    a_corriger.append((cible.path, source.fixes))
        if a_corriger:
            for chemin, fixes in a_corriger:
                print(f"   {chemin}: {', '.join(fixes)}")
            if not self._dl_confirm(
                t(
                    "Turn proxy_mode on and set the log source (restarts"
                    " the listed workspaces)?"
                ),
                True,
            ):
                cfg.fix_proxy_mode = False
                cfg.fix_log_source = False
        self._dl_print_searched()
        built = m.plan.plan_fail2ban(cfg, facts, sec, records)
        built = self._dl_offer_forget(
            built, cfg, lambda: m.plan.plan_fail2ban(cfg, facts, sec, records)
        )
        self._dl_run_plan(built)

    @_sans_trace
    def _dl_fail2ban_status(self):
        """L'état du service et, par prison, les adresses bannies."""
        m = _moteur()
        sec = self._dl_security(privileged=True)
        self._dl_print_messages(m.fail2ban.status_lines(sec.fail2ban), "   ")

    @_sans_trace
    def _dl_fail2ban_unban(self):
        """L'état d'abord (les adresses bannies), puis l'adresse et la
        prison ; vide = toutes les prisons."""
        m = _moteur()
        self._dl_fail2ban_status()
        ip = m.common.check_ip(self._dl_ask(t("IP address to unban"), ""))
        jail = self._dl_ask(t("Jail (empty = all)"), "") or None
        built = m.plan.plan_unban(self._dl_facts(), ip, jail)
        self._dl_run_plan(built)

    @_sans_trace
    def _dl_fail2ban_remove(self):
        m = _moteur()
        facts = self._dl_facts()
        sec = self._dl_security(privileged=True)
        self._dl_run_plan(m.plan.plan_fail2ban_remove(facts, sec))

    # ------------------------------------------------------------------ #
    # Web et SSL
    # ------------------------------------------------------------------ #
    @_sans_trace
    def _deploy_local_nginx(self, record=None):
        """Le vhost nginx du workspace, sur ses ports actuels.

        Le mode SSL déjà en place est gardé : changer de certificat passe
        par l'entrée SSL. Une fois le vhost en place, `_dl_after_web`
        propose ce qu'Odoo doit changer derrière nginx."""
        m = _moteur()
        record = record or self._deploy_local_pick_workspace()
        if record is None:
            return
        facts, probe, _records, _others, _names = self._dl_context(record.path)
        cfg = self._dl_config(record)
        cfg.nginx = True
        cfg.domains = self._dl_ask_domains(record.domains)
        cfg.proxy_mode = True
        built = m.plan.plan_nginx(
            cfg, facts, nginx_index=m.workspace.index_nginx(probe)
        )
        if self._dl_run_plan(built):
            self._dl_after_web(record, cfg.domains)

    def _dl_after_web(self, record, domains):
        """Ce qu'un vhost ajouté après coup demande à Odoo, proposé puis
        appliqué par `plan_configure` : proxy_mode et l'écoute sur
        127.0.0.1 seulement (Odoo ne se joint plus que par nginx), et, pour
        un joker, dbfilter = ^%d$ (une base par sous-domaine).

        En git, l'interface d'écoute ne se relit pas : la question vient
        avec proxy_mode. En Docker, ERPLIBRE_BIND se compare à 127.0.0.1.
        """
        m = _moteur()
        changes = {}
        proxy = record.proxy_mode is not True
        if record.mode == "docker":
            local = (record.bind or "0.0.0.0") == "127.0.0.1"
        else:
            local = not proxy
        if (proxy or not local) and self._dl_confirm(
            t(
                "Behind nginx: turn on proxy_mode and make Odoo listen on"
                " 127.0.0.1 only (Odoo restarts)?"
            ),
            True,
        ):
            changes.update(proxy_mode=True, bind="127.0.0.1")
        wildcard = any(m.common.is_wildcard(d) for d in domains or [])
        if (
            wildcard
            and record.dbfilter != "^%d$"
            and self._dl_confirm(
                t(
                    "A wildcard serves one database per subdomain: set"
                    " dbfilter to ^%d$?"
                ),
                True,
            )
        ):
            changes["dbfilter"] = "^%d$"
        if not changes:
            return
        facts, probe, _records, others, _names = self._dl_context(record.path)
        built = m.plan.plan_configure(
            self._dl_config(record),
            facts,
            record,
            nginx_index=m.workspace.index_nginx(probe),
            others=others,
            **changes,
        )
        self._dl_run_plan(built)

    @_sans_trace
    def _deploy_local_ssl(self, record=None):
        m = _moteur()
        record = record or self._deploy_local_pick_workspace()
        if record is None:
            return
        facts, probe, _records, _others, _names = self._dl_context(record.path)
        cfg = self._dl_config(record)
        cfg.domains = self._dl_ask_domains(record.domains)
        self._dl_ask_ssl(cfg, facts)
        facts = self._dl_facts()
        built = m.plan.plan_ssl(
            cfg,
            facts,
            token=self._dl_plan_token(cfg),
            nginx_index=m.workspace.index_nginx(probe),
        )
        if self._dl_run_plan(built, self._dl_apply_secrets(built, cfg)):
            self._dl_after_web(record, cfg.domains)

    @_sans_trace
    def _deploy_local_cloudflare_key(self):
        """Choisit la source du jeton Cloudflare, l'enregistre au besoin,
        puis le fait vérifier par l'API (hors ligne : un avertissement)."""
        m = _moteur()
        cred = self._dl_cloudflare_credential(ask=True, offer=False)
        if cred.source == "ini":
            valeur = getpass.getpass(t("Cloudflare API token (hidden): "))
            if not valeur:
                print(t("Cancelled."))
                return
            token = m.common.Secret(valeur.strip(), label="cloudflare")
            built = m.plan.plan_cloudflare_ini(cred, token)
            if not self._dl_run_plan(built):
                return
            self._deploy_local_cf_token = (self._dl_cf_key(cred), token)
        else:
            self._deploy_local_cf_token = None
            token = self._dl_cloudflare_token(cred)
        try:
            ok = m.dns_record.verify_token(token)
        except m.dns_record.CloudflareUnreachable as err:
            print(f"⚠️  {err.render(t)}")
            return
        if ok:
            print(f"✅ {t('Cloudflare accepts this token.')}")
        else:
            print(f"❌ {t('Cloudflare refuses this token.')}")

    @_sans_trace
    def _deploy_local_dns(self, record=None):
        """Les enregistrements A (et AAAA au choix) des domaines du
        workspace, vers l'adresse publique de la cible."""
        m = _moteur()
        record = record or self._deploy_local_pick_workspace()
        if record is None:
            return
        facts = self._dl_facts()
        cfg = self._dl_config(record)
        cfg.domains = self._dl_ask_domains(record.domains)
        cfg.cloudflare = self._dl_cloudflare_credential()
        print(t("A record: the public IPv4 address of the target."))
        choix = self._dl_choice(
            t("AAAA record (IPv6)?"),
            [t("No"), t("Detect it on the target"), t("Type an address")],
            default=1,
        )
        if choix == 2:
            cfg.dns_ipv6 = "auto"
        elif choix == 3:
            cfg.dns_ipv6 = m.common.check_ip(
                self._dl_ask(t("IPv6 address"), ""), 6
            )
        cfg.dns_proxied = self._dl_confirm(
            t("Proxied by Cloudflare (orange cloud)?"), False
        )
        built = m.plan.plan_dns(cfg, facts)
        self._dl_run_plan(built, self._dl_apply_secrets(built, cfg))

    @_sans_trace
    def _deploy_local_renew(self, record=None):
        m = _moteur()
        if record is None:
            choix = self._dl_choice(
                t("Which certificates?"),
                [
                    t("Every certificate (certbot renew)"),
                    t("The certificate of one workspace"),
                ],
                default=1,
            )
            if choix == 2:
                record = self._deploy_local_pick_workspace()
                if record is None:
                    return
        # Seul certbot a un mode d'essai : un certificat auto-signé ou
        # d'autorité interne se réémet, et un certificat fourni se
        # renouvelle là où il a été émis (`plan_renew` le refuse).
        mode = getattr(record, "ssl_mode", None) if record else None
        dry_run = False
        if mode not in ("selfsigned", "internal_ca", "existing", "none"):
            dry_run = self._dl_confirm(t("Test only (--dry-run)?"), False)
        built = m.plan.plan_renew(
            self._dl_facts(), dry_run=dry_run, record=record
        )
        self._dl_run_plan(built)

    # ------------------------------------------------------------------ #
    # Service
    # ------------------------------------------------------------------ #
    @_sans_trace
    def _deploy_local_service(self, action, record=None):
        """Démarrer, arrêter, redémarrer, état, journaux d'un workspace."""
        m = _moteur()
        record = record or self._deploy_local_pick_workspace()
        if record is None:
            return
        built = m.plan.plan_service(record, action, self._dl_facts())
        self._dl_run_plan(built, confirm=action in SERVICE_CONFIRM)

    @_sans_trace
    def _deploy_local_systemd(self, record=None):
        """Passe un workspace git du premier plan à une unité systemd.

        Les étapes sont celles du déploiement git (marqueur, unité,
        rechargement, démarrage), prises dans `plan_workspace_git` : l'unité
        est la même qu'un déploiement neuf aurait écrite."""
        m = _moteur()
        record = record or self._deploy_local_pick_workspace(("git",))
        if record is None:
            return
        if record.mode != "git":
            print(t("Not available in docker mode."))
            return
        facts, _probe, _records, _others, names = self._dl_context(record.path)
        cfg = self._dl_config(record)
        cfg.run_mode = "systemd"
        cfg.install = False
        cfg.service_name = self._dl_ask(
            t("systemd service name"),
            cfg.service_name or "erplibre_" + m.common.slug(record.name),
        )
        cfg = cfg.normalized(facts)
        warnings = cfg.validate(facts)
        m.plan.check_names(cfg, names)
        steps = [
            s
            for s in m.plan.plan_workspace_git(cfg, facts)
            if s.id in SYSTEMD_STEPS
        ]
        if etat_workspace(record) == "running":
            warnings.append(
                m.common.Message(
                    "Odoo already listens on port {port}: stop it first,"
                    " or the service cannot start",
                    {"port": (record.ports or {}).get("http")},
                )
            )
        built = m.plan.Plan(
            title="Install the systemd service",
            target=facts.target,
            steps=steps,
            warnings=warnings,
            config=cfg.to_dict(),
        ).validate()
        self._dl_run_plan(built)
