#!/usr/bin/env python3
# © 2026 TechnoLibre (http://www.technolibre.ca)
# License AGPL-3.0 or later (http://www.gnu.org/licenses/agpl)
"""Registre des ERP que les formulaires QEMU et Proxmox installent en VM.

Chaque ERP est un descripteur ErpApp, déclaré dans son propre module
(odoo.py, dolibarr.py, erpnext.py, tryton.py) ; REGISTRY les range dans
l'ordre d'affichage, Odoo en tête. Les appelants lisent le descripteur au
lieu de comparer une clé : un ERP de plus est un module de plus, pas une
branche de plus chez eux.

Une VM est identifiée par la commande d'installation EXACTE de son profil,
et une entrée de manifeste par sa clé « app ». Une commande qu'aucun
descripteur ne reconnaît, une entrée sans clé ou une clé inconnue désignent
Odoo : c'est ce qu'étaient les VM écrites avant le registre.

Les formulaires choisissent un ERP puis une de ses versions (ErpVersion) ;
la commande s'en déduit par ErpApp.install_cmd_for, et la spec porte le
couple dans « app » et « version » à côté de la commande. Un ERP qui
déclare des applications optionnelles (app_options) les ajoute à la
commande par options_cmd ; la spec en porte le choix dans « options »,
{clé: vrai ou faux}, déduit de la commande comme la version : une commande
seule suffit à rejouer une VM. Le choix APP_NONE
désigne les profils qui n'installent aucun ERP du registre (ERPLibre seul,
Home, hyperviseur…) : ses valeurs sont les commandes elles-mêmes.

En production, le bloc d'installation porte aussi l'accès web (« access »,
et « domain », « email » pour Let's Encrypt), qu'une VM surcharge par ses
propres VM_ACCESS_KEYS ; les modes sont ceux de access.py, et chaque ErpApp
déclare ceux qu'il sert (access_modes). vm_access et vm_access_fields
disent ce qu'une VM reçoit vraiment, access_refusals ce qui en est refusé.
Un ERP qui pose lui-même ses services de production déclare prod_cmd, la
commande qui remplace celle de sa version, et nginx_site_args, le site
que deploy_nginx_and_certbot.py écrit pour lui ; Odoo n'en déclare aucun.

Un ERP déclare aussi ce que la VM doit lui donner et ce qu'elle reçoit de
plus : min_ram_mb, la RAM sous laquelle son installation manque de mémoire
(raise_app_ram la relève) ; erplibre_venv, faux quand l'installation ne
pose pas .venv.erplibre, ce qui écarte de la VM les outils qui en
dépendent (VENV_TOOLS) et refuse la mise à jour « git » du suivi ;
clones_addons, faux quand aucun dépôt d'addons Odoo n'est cloné, ce qui
tait l'avertissement hors ligne sur les miroirs git des addons ;
offline_repos, les dépôts git que l'ERP clone lui-même, dont le pré-vol
hors ligne nomme les miroirs absents ; extra_disk_gb, le disque que son
installation ajoute à la marge d'ERPLibre.
"""

import itertools
import shlex
from dataclasses import dataclass
from typing import Callable, Optional

from script.todo.qemu_erp import access

try:
    from script.todo.todo_i18n import t
except Exception:  # pragma: no cover - i18n absent hors du TUI

    def t(key):
        return key


APP_ODOO = "odoo"
APP_DOLIBARR = "dolibarr"
APP_TRYTON = "tryton"
APP_ERPNEXT = "erpnext"
# Clé du choix « aucun ERP » : un profil hors registre. get() la ramène au
# défaut, comme toute clé inconnue, ce que valait déjà une telle commande
# pour app_for_cmd.
APP_NONE = "none"


def no_refusal(*_args):
    """Refus vide : ce que rend un ERP qui accepte tout."""
    return ""


def no_hint(_ssh, _el_dir):
    """Aucune ligne d'aide après l'échec du navigateur."""
    return []


def no_note(_ip, _prod=False, _extra=True):
    """Aucune ligne avant l'ouverture de la page par le tunnel du suivi."""
    return []


def no_versions():
    """Aucune version installable : l'ERP n'est pas offert au sélecteur."""
    return ()


def no_files(_version=""):
    """Aucun fichier que le cache doive détenir pour un déploiement hors
    ligne."""
    return ()


def no_repos(_version="", _options=()):
    """Aucun dépôt git que l'ERP clone lui-même."""
    return ()


# Outils de la VM (qemu_install._QEMU_VM_TOOLS) dont la commande distante
# exige .venv.erplibre dans le clone : la compilation mobile et l'émulateur
# Android passent par _qemu_android_sdk_steps, qui le teste et synchronise
# le dépôt mobile par le « repo » de ce venv.
VENV_TOOLS = ("mobile", "avd")

# Parties de la mise à jour du suivi qui exigent .venv.erplibre : « git »
# finit par install_git_repo.sh, qui pose « repo » dans ce venv.
VENV_UPDATE_PARTS = ("git",)


@dataclass(frozen=True)
class ErpVersion:
    """Une version qu'un ERP sait installer en VM.

    `key` est la valeur écrite dans la spec (« version ») ; `label` le texte
    de la liste Version, et `profile_label` celui du profil (liste plate,
    « install_label »), tous deux déjà traduits : versions() est appelée au
    moment de l'affichage. `cmd` est la commande lancée depuis le clone
    ERPLibre de l'invité.
    """

    key: str
    label: str
    cmd: str
    profile_label: str
    deprecated: bool = False
    default: bool = False


@dataclass(frozen=True)
class AppOption:
    """Une application optionnelle qu'un ERP ajoute à son installation.

    `key` est la clé écrite dans « options » de la spec et passée à
    l'installateur ; `name` le nom affiché tel quel, en libellé de la case et
    à la suite du libellé du profil ; `hint` la clé i18n de ce qu'elle
    apporte, que l'appelant traduit par t().
    """

    key: str
    name: str
    hint: str


def option_subsets(keys):
    """Les sous-ensembles non vides de `keys`, chacun un tuple dans l'ordre
    de `keys` : 2**n - 1 tuples, du plus court au plus long."""
    keys = tuple(keys)
    return [
        combi
        for taille in range(1, len(keys) + 1)
        for combi in itertools.combinations(keys, taille)
    ]


@dataclass(frozen=True)
class ErpApp:
    """Ce que les formulaires et le suivi savent d'un ERP installé en VM.

    Les champs `label`, `prod_note`, `offline_refusal`, « *_button » et
    « *_title » sont des clés i18n : l'appelant les traduit par t(). Les
    champs appelables sont des fonctions simples, et non des méthodes : le
    descripteur est une donnée figée.
    """

    # Clé écrite dans le manifeste du suivi (« app ») et passée à
    # deploy_qemu.py par --app ; Odoo ne l'écrit jamais.
    key: str
    # Nom affiché tel quel, en titre du groupe de l'ERP dans les actions.
    name: str
    # Port de l'instance dans l'invité, et port local du tunnel qui y mène.
    port: int
    tunnel_port: int
    # Libellé du bouton de relance du suivi, et titre de son terminal.
    restart_button: str
    restart_title: str
    # Une commande reconnue en plus de celles de versions(), par égalité
    # après strip(), et la clé i18n qui la nomme ; None pour Odoo, dont
    # chaque commande est celle d'une version. La liste des profils et le
    # sélecteur se bâtissent sur versions() : ces deux champs ne servent
    # qu'à reconnaître et à nommer cette commande.
    install_cmd: Optional[str] = None
    label: Optional[str] = None
    # Vrai quand le profil s'installe en développement quelle que soit la
    # case « Production » ; prod_note dit pourquoi la case se grise.
    dev_only: bool = False
    prod_note: Optional[str] = None
    # Raison du refus d'une spec hors ligne ; None quand l'ERP s'y déploie.
    offline_refusal: Optional[str] = None
    # (version) -> fragments d'URL que le journal du cache doit montrer en
    # réserve pour qu'une VM hors ligne installe cette version de l'ERP,
    # la version par défaut quand elle est vide ; le pré-vol hors ligne
    # nomme ceux qui manquent (deploy_form_lib.motifs_hors_ligne).
    offline_files: Callable[..., tuple] = no_files
    # (distro, version, arch) -> raison traduite du refus de ce système, ou
    # "". distro et version sont des clés du catalogue DISTROS, arch
    # l'architecture générique (amd64, arm64, s390x) ; version et arch
    # peuvent manquer, vides, à un appelant qui ne les connaît pas.
    distro_refusal: Callable[..., str] = no_refusal
    # Vrai quand le suivi sonde l'instance par ssh + curl DANS la VM, sur
    # sa boucle locale, et l'ouvre toujours par un tunnel ssh de
    # tunnel_port vers port, que l'instance écoute ou non au-delà. Faux :
    # la sonde est celle d'Odoo, une connexion TCP directe sur 8069 ; la
    # page web se joint sur port, ou de tunnel_port vers port par le rebond
    # d'un hôte Proxmox.
    guest_probe: bool = False
    # el_dir -> commande de relance dans l'invité ; None laisse le suivi
    # relancer le service ERPLibre.
    restart_cmd: Optional[Callable[[str], str]] = None
    # Commande de l'invité qui affiche l'identifiant et le mot de passe
    # admin ; None : l'action n'est pas offerte.
    credentials_cmd: Optional[Callable[[], str]] = None
    credentials_button: Optional[str] = None
    credentials_title: Optional[str] = None
    # (kind, parts) -> raison traduite de refuser l'action du suivi, ou "".
    action_refusal: Callable[[str, object], str] = no_refusal
    # (préfixe ssh de la VM, clone de l'invité) -> lignes affichées quand
    # le navigateur sort en erreur.
    web_hint: Callable[[str, str], list] = no_hint
    # (adresse de la VM, VM de production, tunnel_extra_ports menés) ->
    # lignes affichées avant d'ouvrir la page par le tunnel d'une VM
    # guest_probe sans accès nginx : ce que la page y gagne ou y perd.
    web_note: Callable[[str, bool, bool], list] = no_note
    # () -> les ErpVersion offertes, dans l'ordre d'affichage ; vide, l'ERP
    # n'apparaît pas au sélecteur ERP / Version.
    versions: Callable[[], tuple] = no_versions
    # Clés des modes d'accès web (access.MODES) que l'ERP sert en
    # production ; vide, aucun champ « Accès web » n'est offert et la VM
    # reste en accès direct.
    access_modes: tuple = ()
    # (commande, mode d'accès) -> la commande de production qui remplace
    # celle d'une version, lancée depuis /opt/erplibre ; None : la commande
    # de la version sert telle quelle, et qemu_deploy y ajoute le service
    # erplibre et nginx (Odoo).
    prod_cmd: Optional[Callable[[str, str], str]] = None
    # Fragment que porte la commande de production de prod_cmd et jamais
    # celle de développement : entry_prod lit dans la commande qu'une
    # entrée du suivi a lancée si la VM est de production.
    prod_flag: Optional[str] = None
    # Options de script/nginx/deploy_nginx_and_certbot.py qui désignent le
    # site de l'ERP ; None : celles d'Odoo, lues dans $SVC_DIR (version
    # d'Odoo, port du websocket), suivies de proxy_mode dans config.conf.
    nginx_site_args: Optional[str] = None
    # Chemin que demande la sonde de la page servie par nginx.
    nginx_probe_path: str = "/web/login"
    # RAM, en Mo, sous laquelle l'installation de l'ERP manque de mémoire ;
    # raise_app_ram y relève une VM. 0 n'impose rien.
    min_ram_mb: int = 0
    # Vrai quand l'installation pose .venv.erplibre dans le clone ; faux,
    # les outils de VENV_TOOLS sont écartés de la VM, et dits
    # (venv_tools_skipped, tools_notes), et les parties VENV_UPDATE_PARTS
    # du suivi refusées (action_refusal).
    erplibre_venv: bool = True
    # Vrai quand l'installation clone les dépôts d'addons Odoo des
    # manifestes ; faux, le pré-vol hors ligne ne nomme pas leurs miroirs
    # absents.
    clones_addons: bool = True
    # Applications optionnelles (AppOption) que les formulaires offrent en
    # cases et l'invite texte en questions, toutes décochées par défaut ;
    # vide, aucune n'est offerte.
    app_options: tuple = ()
    # (version, options) -> la commande de `version` qui installe aussi
    # `options`, un tuple non vide de clés d'app_options dans leur ordre
    # déclaré ; None, les options ne changent pas la commande.
    options_cmd: Optional[Callable[[str, tuple], str]] = None
    # (version, options) -> URL des dépôts git que l'installation de
    # `version` avec `options` clone elle-même ; le pré-vol hors ligne nomme
    # ceux qui n'ont pas de miroir dans le cache.
    offline_repos: Callable[..., tuple] = no_repos
    # Disque, en Go, que l'installation ajoute à la marge d'ERPLibre
    # (ERPLIBRE_EXTRA_DISK_GB de todo.py) ; 0 n'ajoute rien.
    extra_disk_gb: int = 0
    # Ports de la boucle locale de l'invité que le tunnel d'une VM
    # guest_probe de développement mène aussi, chacun depuis le MÊME port
    # de l'hôte : la page les joint sur son propre nom d'hôte, à un port
    # qu'elle ne tient pas du tunnel. Vide : le tunnel ne mène qu'à `port`.
    tunnel_extra_ports: tuple = ()

    def matches(self, cmd):
        """Vrai si `cmd`, comparée après strip(), est install_cmd ou la
        commande de l'une des versions() de cet ERP : un ERP à plusieurs
        versions est reconnu sur chacune."""
        cmd = (cmd or "").strip()
        if self.install_cmd is not None and cmd == self.install_cmd:
            return True
        return self.version_for_cmd(cmd) is not None

    def tunnel_ports(self, prod=False):
        """Les ports locaux du tunnel d'une VM guest_probe : tunnel_port,
        celui de la page, puis, hors production (`prod` faux),
        tunnel_extra_ports."""
        return (self.tunnel_port, *(() if prod else self.tunnel_extra_ports))

    def default_version(self):
        """La clé de la version marquée « default », sinon la première ; ""
        sans version."""
        offertes = tuple(self.versions())
        return next(
            (v.key for v in offertes if v.default),
            offertes[0].key if offertes else "",
        )

    def find_version(self, key):
        """L'ErpVersion de clé `key`, ou None."""
        return next((v for v in self.versions() if v.key == key), None)

    def option_keys(self):
        """Les clés d'app_options, dans leur ordre déclaré."""
        return tuple(o.key for o in self.app_options)

    def chosen_options(self, options):
        """Le tuple des clés d'app_options que `options` choisit, dans leur
        ordre déclaré. `options` est un dict {clé: booléen} ou une suite de
        clés ; une clé que l'ERP ne déclare pas est ignorée."""
        if isinstance(options, dict):
            voulues = {k for k, v in options.items() if v}
        else:
            voulues = set(options or ())
        return tuple(k for k in self.option_keys() if k in voulues)

    def options_dict(self, chosen=()):
        """{clé: vrai si choisie} de chaque option déclarée ; {} pour un ERP
        sans option."""
        choisies = self.chosen_options(chosen)
        return {k: k in choisies for k in self.option_keys()}

    def install_cmd_for(self, version="", options=()):
        """La commande qui installe `version` avec `options` (chosen_options) ;
        une version vide vaut la version par défaut, une version inconnue
        rend ""."""
        trouvee = self.find_version(version or self.default_version())
        if not trouvee:
            return ""
        choisies = self.chosen_options(options)
        if choisies and self.options_cmd is not None:
            return self.options_cmd(trouvee.key, choisies)
        return trouvee.cmd

    def parse_cmd(self, cmd):
        """(clé de version, options choisies) dont `cmd`, comparée après
        strip(), est la commande, ou None.

        Chaque version est essayée sans option, puis avec chaque
        sous-ensemble d'app_options par options_cmd (option_subsets) : la
        reconnaissance reste une égalité, jamais une sous-chaîne."""
        cmd = (cmd or "").strip()
        if not cmd:
            return None
        combis = option_subsets(self.option_keys()) if self.options_cmd else ()
        for v in self.versions():
            if v.cmd == cmd:
                return v.key, ()
            for combi in combis:
                if self.options_cmd(v.key, combi) == cmd:
                    return v.key, combi
        return None

    def version_for_cmd(self, cmd):
        """La clé de la version dont `cmd` est la commande, options
        comprises (parse_cmd), ou None."""
        trouve = self.parse_cmd(cmd)
        return trouve[0] if trouve else None


def odoo_actions_refusal(name):
    """L'action_refusal d'un ERP sans Odoo dans la VM, nommé `name`.

    La fonction rendue refuse la restauration d'une base Odoo et la mise à
    jour des dépendances Python d'Odoo, et laisse passer le reste."""

    def refus(kind, parts):
        if kind == "dbrestore":
            return t("%s VM: no Odoo database to restore.") % name
        if kind == "update" and "python" in (parts or ()):
            return (
                t(
                    "%s VM: the Python dependencies update is Odoo's; untick it."
                )
                % name
            )
        return ""

    return refus


def secrets_credentials_cmd(name, secrets_file, login):
    """La credentials_cmd d'un ERP dont l'installateur garde le mot de passe
    admin dans `secrets_file` de l'invité, ligne « ADMIN_PASSWORD= ».

    La commande rendue affiche `login` et ce mot de passe ; sans le
    fichier, elle dit que l'installation de `name` n'est pas finie et sort
    en 1. Le mot de passe n'apparaît qu'à l'écran de l'invité, jamais sur
    l'hôte."""

    def cmd():
        login_ligne = shlex.quote(f"{t('Login:')} {login}")
        mdp = shlex.quote(t("Password:"))
        absent = shlex.quote(
            t("No %s: the %s install has not finished.") % (secrets_file, name)
        )
        return (
            f'f="{secrets_file}"; '
            f'if [ ! -r "$f" ]; then echo {absent}; exit 1; fi; '
            f"echo {login_ligne}; "
            f"printf '%s ' {mdp}; "
            "sed -n 's/^ADMIN_PASSWORD=//p' \"$f\""
        )

    return cmd


def action_refusal(app, kind, parts):
    """La raison traduite de refuser l'action `kind` du suivi à une VM de
    l'ERP `app`, ou "".

    Le action_refusal du descripteur d'abord ; puis, pour un ERP sans
    .venv.erplibre, une mise à jour qui coche une partie de
    VENV_UPDATE_PARTS."""
    raison = app.action_refusal(kind, parts)
    if raison or app.erplibre_venv or kind != "update":
        return raison
    sans_venv = [p for p in parts or () if p in VENV_UPDATE_PARTS]
    if sans_venv:
        return t(
            "%s VM: the %s update needs ERPLibre's venv, which this VM does"
            " not have; untick it."
        ) % (app.name, ", ".join(sans_venv))
    return ""


def vm_version(vm, install=None):
    """La clé de la version de l'ERP que reçoit la VM `vm` d'une spec, ""
    quand sa commande n'est celle d'aucune version (vm_app en juge l'ERP).

    Lue sur la commande que la VM exécute : la sienne, sinon celle du bloc
    `install`."""
    vm, install = vm or {}, install or {}
    cmd = vm.get("install_cmd") or install.get("cmd")
    return vm_app(vm, install).version_for_cmd(cmd) or ""


def vm_options(vm, install=None):
    """Le tuple des applications optionnelles que reçoit la VM `vm` d'une
    spec, dans l'ordre déclaré par son ERP ; () quand sa commande n'en
    ajoute aucune ou n'est celle d'aucune version.

    Lu sur la commande que la VM exécute, comme vm_version."""
    vm, install = vm or {}, install or {}
    cmd = vm.get("install_cmd") or install.get("cmd")
    trouve = vm_app(vm, install).parse_cmd(cmd)
    return trouve[1] if trouve else ()


def extra_disk_gb(cmd):
    """Le disque, en Go, que l'ERP de la commande `cmd` ajoute à la marge
    d'ERPLibre (ErpApp.extra_disk_gb) ; 0 pour une commande qu'aucun ERP
    du registre ne reconnaît."""
    if choice_for_cmd(cmd)[0] == APP_NONE:
        return 0
    return app_for_cmd(cmd).extra_disk_gb


def raise_app_ram(spec):
    """Relève EN PLACE la RAM de chaque VM de `spec` sous le min_ram_mb de
    son ERP ; rend [(nom, avant, après, ERP)] des VM relevées, pour que
    l'appelant dise ce qu'il a changé.

    Sans installation, rien n'est relevé. Une RAM illisible est laissée :
    le déploiement la refuse ailleurs."""
    install = spec.get("install")
    if not install:
        return []
    relevees = []
    for vm in spec.get("vms") or []:
        app = vm_app(vm, install)
        try:
            ram = int(vm.get("ram"))
        except (TypeError, ValueError):
            continue
        if app.min_ram_mb and ram < app.min_ram_mb:
            vm["ram"] = app.min_ram_mb
            relevees.append((vm["name"], ram, app.min_ram_mb, app.name))
    return relevees


def venv_tools_skipped(tools, app):
    """Les outils de `tools` qui sont dans VENV_TOOLS, dans leur ordre,
    quand l'ERP `app` (ErpApp) ne pose pas .venv.erplibre (erplibre_venv)
    ; [] sinon. La VM s'installe sans eux."""
    if app.erplibre_venv:
        return []
    return [k for k in tools or () if k in VENV_TOOLS]


def venv_tools_note(app, skipped):
    """La phrase traduite qui dit que l'ERP `app` écarte les outils
    `skipped` (venv_tools_skipped) de la VM."""
    return t("%s does not install ERPLibre's venv; tools skipped: %s") % (
        app.name,
        ", ".join(skipped),
    )


def tools_notes(spec):
    """« <nom>: <phrase> » par VM de `spec` dont l'ERP (vm_app) écarte des
    outils cochés (« vm_tools ») faute de .venv.erplibre, dans l'ordre des
    VM ; [] sans installation. Les autres VM du parc reçoivent ces
    outils."""
    install = spec.get("install")
    if not install:
        return []
    notes = []
    for vm in spec.get("vms") or []:
        app = vm_app(vm, install)
        sautes = venv_tools_skipped(spec.get("vm_tools"), app)
        if sautes:
            notes.append(f"{vm['name']}: {venv_tools_note(app, sautes)}")
    return notes


def ram_notes(relevees):
    """Une phrase traduite par VM de raise_app_ram."""
    return [
        t("%s: RAM raised from %s to %s MB, the minimum %s needs.")
        % (nom, avant, apres, app)
        for nom, avant, apres, app in relevees
    ]


def get(key):
    """Le descripteur de `key` ; Odoo pour une clé vide ou inconnue."""
    return next((a for a in REGISTRY if a.key == key), DEFAULT)


def app_for_cmd(cmd):
    """Le premier descripteur du registre qui reconnaît `cmd` (matches),
    sinon Odoo."""
    return next((a for a in REGISTRY if a.matches(cmd)), DEFAULT)


def profile_app(cmd):
    """La clé de l'ERP que la commande `cmd` installe, APP_ODOO par défaut."""
    return app_for_cmd(cmd).key


def app_of(entry):
    """L'application d'une entrée de manifeste ; sans clé « app », Odoo."""
    return (entry or {}).get("app") or APP_ODOO


def app_for_entry(entry):
    """Le descripteur d'une entrée de manifeste, par app_of puis get."""
    return get(app_of(entry))


def entry_prod(entry):
    """Vrai quand l'entrée `entry` d'une session du suivi décrit une VM de
    production.

    Un ERP dev_only s'installe en développement quelle que soit la case du
    formulaire. Pour un ERP à prod_flag, la commande que l'entrée a lancée
    (« remote_cmd ») tranche seule : la VM est de production quand elle
    porte ce fragment. La clé « prod » ne la contredit pas : une entrée
    peut ne pas l'avoir écrite, ou y porter la case d'une installation
    restée celle de développement. Sans « remote_cmd », comme pour un ERP
    sans prod_flag, « prod » décide.
    """
    entry = entry or {}
    app = app_for_entry(entry)
    if app.dev_only:
        return False
    lancee = entry.get("remote_cmd")
    if app.prod_flag and isinstance(lancee, str):
        return app.prod_flag in lancee
    return bool(entry.get("prod"))


def replay_spec(spec, entry):
    """La spec de création `spec` de l'entrée `entry` du suivi, telle
    qu'elle se rejoue pour recréer la VM à l'identique.

    La spec porte la case Production du formulaire, la commande lancée
    porte ce que la VM a reçu. Pour un ERP à prod_flag dont la
    « remote_cmd » est connue et qu'entry_prod lit en développement, une
    spec en production rend une copie sans production : rejouée telle
    quelle, elle installerait aujourd'hui en production la VM qui ne
    l'était pas. La copie remet aussi à faux la clé « prod » de premier
    niveau quand la spec en porte une : celle de Proxmox VE la recopie du
    bloc d'installation, et c'est elle que la recréation sur l'hôte passe
    à la commande distante. La spec d'une recréation ne porte que cette VM
    (_qemu_spec_vm). Toute autre spec est rendue telle quelle, sans copie.
    """
    entry = entry or {}
    install = (spec or {}).get("install")
    if (
        not install
        or not install.get("prod")
        or not app_for_entry(entry).prod_flag
        or not isinstance(entry.get("remote_cmd"), str)
        or entry_prod(entry)
    ):
        return spec
    copie = {**spec, "install": {**install, "prod": False}}
    if "prod" in spec:
        copie["prod"] = False
    return copie


def choice_for_cmd(cmd):
    """(clé d'ERP, version) que la commande `cmd` installe.

    Rend (APP_NONE, "") pour une commande qu'aucune version du registre ne
    porte, vide comprise : c'est un profil hors ERP. À distinguer de
    app_for_cmd, qui ramène une telle commande à Odoo pour le suivi.
    """
    for app in REGISTRY:
        version = app.version_for_cmd(cmd)
        if version is not None:
            return app.key, version
    return APP_NONE, ""


def choice_fields(cmd):
    """{"app", "version", "options"} déduits de `cmd`, tels que la spec
    les porte à côté de la commande. « options » est l'options_dict de
    l'ERP : {clé: vrai ou faux} de chacune de ses applications optionnelles,
    {} pour un ERP qui n'en déclare aucune et pour APP_NONE."""
    for app in REGISTRY:
        trouve = app.parse_cmd(cmd)
        if trouve is not None:
            version, choisies = trouve
            return {
                "app": app.key,
                "version": version,
                "options": app.options_dict(choisies),
            }
    return {"app": APP_NONE, "version": "", "options": {}}


def vm_choice_fields(vm):
    """{"app", "app_version", "app_options"} d'une VM de la spec.

    Déduits de sa propre commande « install_cmd » ; vides quand elle n'en a
    pas, la VM suivant alors le bloc d'installation commun. Préfixés : la
    clé « version » d'une VM est déjà celle de son système.
    """
    if not (vm or {}).get("install_cmd"):
        return {"app": "", "app_version": "", "app_options": {}}
    champs = choice_fields(vm["install_cmd"])
    return {
        "app": champs["app"],
        "app_version": champs["version"],
        "app_options": champs["options"],
    }


def vm_app(vm, install=None):
    """Le descripteur de l'ERP que reçoit la VM `vm` d'une spec.

    La VM qui porte sa propre commande est jugée sur sa clé « app », les
    autres sur celle du bloc `install`. Sans clé « app » — une spec écrite
    avant le sélecteur —, la commande décide, par app_for_cmd : la même
    spec rejouée donne le même ERP.
    """
    vm, install = vm or {}, install or {}
    if vm.get("install_cmd"):
        key, cmd = vm.get("app"), vm["install_cmd"]
    else:
        key, cmd = install.get("app"), install.get("cmd")
    return get(key) if key else app_for_cmd(cmd)


class Choices:
    """Le sélecteur ERP puis Version, bâti sur des profils [(libellé, cmd)].

    Un profil dont la commande est celle d'une version du registre range
    cette version sous son ERP ; les autres profils forment la liste
    d'APP_NONE, dont les valeurs sont leurs commandes. Un ERP n'est offert
    que s'il a au moins une version parmi les profils, APP_NONE que s'il
    reste un profil hors registre. La liste de profils reste la référence :
    le libellé d'un choix est celui de son profil.
    """

    def __init__(self, profiles):
        self.profiles = [tuple(p) for p in profiles or ()]
        par_app = {}
        autres = []
        for label, cmd in self.profiles:
            key, version = choice_for_cmd(cmd)
            if key == APP_NONE:
                autres.append((label, cmd))
            else:
                par_app.setdefault(key, set()).add(version)
        self._options = {}
        self.apps = []
        for app in REGISTRY:
            offertes = par_app.get(app.key)
            if not offertes:
                continue
            self._options[app.key] = [
                (v.label, v.key) for v in app.versions() if v.key in offertes
            ]
            self.apps.append((app.name, app.key))
        if autres:
            self._options[APP_NONE] = autres
            self.apps.append((t("No ERP"), APP_NONE))

    def options(self, app):
        """[(libellé, valeur)] de la liste Version pour `app`."""
        return list(self._options.get(app, ()))

    def default(self, app):
        """La valeur par défaut de la liste Version pour `app` : la version
        « default » de l'ERP quand elle est offerte, sinon la première."""
        valeurs = [v for _l, v in self.options(app)]
        if not valeurs:
            return ""
        if app != APP_NONE:
            prefere = get(app).default_version()
            if prefere in valeurs:
                return prefere
        return valeurs[0]

    def first(self):
        """(ERP, valeur) du choix par défaut : le premier ERP offert et sa
        valeur par défaut ; ("", "") sans profil."""
        if not self.apps:
            return "", ""
        app = self.apps[0][1]
        return app, self.default(app)

    def cmd(self, app, value, options=()):
        """La commande du choix (`app`, `value`) avec les applications
        optionnelles `options` (ErpApp.chosen_options), "" s'il n'est pas
        offert."""
        if value not in [v for _l, v in self.options(app)]:
            return ""
        if app == APP_NONE:
            return value
        return get(app).install_cmd_for(value, options)

    def label_of_cmd(self, cmd):
        """Le libellé du profil de commande `cmd`, "" hors de la liste.

        Une commande qui ajoute des applications optionnelles prend le
        libellé du profil de sa version, suivi de « + » et de leurs noms."""
        libelle = next((lbl for lbl, c in self.profiles if c == cmd), "")
        if libelle:
            return libelle
        for app in REGISTRY:
            trouve = app.parse_cmd(cmd)
            if trouve is None or not trouve[1]:
                continue
            base = self.label_of_cmd(app.install_cmd_for(trouve[0]))
            if not base:
                return ""
            noms = [o.name for o in app.app_options if o.key in trouve[1]]
            return f"{base} + {', '.join(noms)}"
        return ""

    def of_cmd(self, cmd):
        """(ERP, valeur) qui désigne `cmd` dans ce sélecteur ; first() pour
        une commande qu'il n'offre pas."""
        app, version = choice_for_cmd(cmd)
        value = cmd if app == APP_NONE else version
        if self.cmd(app, value):
            return app, value
        return self.first()


# Clés d'une VM de la spec qui surchargent l'accès web du bloc
# d'installation : le mode, puis le domaine et le courriel de Let's Encrypt.
# Vides, la VM suit le bloc. Les deux derniers sont préfixés : pour libvirt,
# le « domaine » d'une VM est la VM elle-même.
VM_ACCESS_KEYS = ("access", "access_domain", "access_email")


def vm_access(vm, install=None):
    """La clé du mode d'accès web que reçoit la VM `vm` d'une spec.

    access.DIRECT sans production, pour un profil hors registre (APP_NONE)
    et pour un ERP dev_only, qui s'installe en développement quelle que
    soit la case. Sinon la clé « access » de la VM quand elle en porte une,
    puis le mode du bloc `install`, DIRECT quand il n'en porte pas : une
    spec écrite avant ce choix se rejoue à l'identique. Le mode rendu n'est
    pas jugé ici : vm_access_refusal le fait.
    """
    vm, install = vm or {}, install or {}
    if not install.get("prod"):
        return access.DIRECT
    cmd = vm.get("install_cmd") or install.get("cmd")
    if choice_for_cmd(cmd)[0] == APP_NONE or vm_app(vm, install).dev_only:
        return access.DIRECT
    return vm.get("access") or access.fields(install)["access"]


def vm_access_fields(vm, install=None):
    """{"access", "domain", "email"} que reçoit la VM `vm` d'une spec.

    Le mode est vm_access ; le domaine et le courriel, sans espaces autour,
    ne valent que pour un mode needs_domain : « access_domain » et
    « access_email » de la VM, sinon ceux du bloc `install`. La forme est
    celle d'access.fields, que la commande distante et le suivi lisent.
    """
    vm, install = vm or {}, install or {}
    mode = vm_access(vm, install)
    m = access.get(mode)
    besoin = bool(m and m.needs_domain)

    def valeur(cle):
        if not besoin:
            return ""
        propre = (vm.get(f"access_{cle}") or "").strip()
        return propre or (install.get(cle) or "").strip()

    return {
        "access": mode,
        "domain": valeur("domain"),
        "email": valeur("email"),
    }


def vm_access_map(vms, install=None):
    """{nom: vm_access_fields} des VM de `vms` qui surchargent l'accès web
    du bloc `install` (VM_ACCESS_KEYS) ; les autres le suivent et n'y
    figurent pas."""
    return {
        vm["name"]: vm_access_fields(vm, install)
        for vm in vms or ()
        if any((vm.get(k) or "") for k in VM_ACCESS_KEYS)
    }


def effective_access(prod, cmd, mode):
    """vm_access d'une VM installée par `cmd`, en production si `prod`,
    pour le mode demandé `mode` : la forme des appelants qui ne tiennent
    pas de spec."""
    return vm_access(
        {"install_cmd": cmd}, {"prod": prod, "cmd": cmd, "access": mode}
    )


def vm_access_refusal(vm, install=None):
    """La raison traduite de refuser l'accès web de `vm`, ou "".

    Un mode inconnu, un mode que l'ERP de la VM ne déclare pas dans
    access_modes, ou un mode nginx sur NixOS, dont /etc est en lecture
    seule. DIRECT n'est jamais refusé ici.
    """
    mode = vm_access(vm, install)
    if mode == access.DIRECT:
        return ""
    m = access.get(mode)
    if m is None:
        return t("Unknown web access: %s") % mode
    app = vm_app(vm, install)
    if mode not in app.access_modes:
        return t("%s does not offer this web access: %s") % (
            app.name,
            access.mode_label(m, app.port),
        )
    if m.nginx and (vm or {}).get("distro") == "nixos":
        return t(access.NIXOS_REFUSAL)
    return ""


def access_refusals(spec):
    """Les raisons de refuser l'accès web de `spec`, dans l'ordre des VM.

    Chaque VM refusée donne « <nom>: <raison> » (vm_access_refusal). Une VM
    en mode needs_domain (Let's Encrypt) donne de même son domaine ou son
    courriel manquant ou invalide (vm_access_fields). Suit, par domaine
    porté par plusieurs VM, un refus qui les nomme : un domaine désigne une
    seule machine, et chaque VM reçoit le sien en propre.
    """
    install = spec.get("install") or {}
    refus = []
    par_domaine = {}
    for vm in spec.get("vms") or []:
        raison = vm_access_refusal(vm, install)
        if raison:
            refus.append(f"{vm['name']}: {raison}")
            continue
        champs = vm_access_fields(vm, install)
        m = access.get(champs["access"])
        if m is None or not m.needs_domain:
            continue
        for erreur in (
            access.domain_error(champs["domain"]),
            access.email_error(champs["email"]),
        ):
            if erreur:
                refus.append(f"{vm['name']}: {erreur}")
        if champs["domain"]:
            par_domaine.setdefault(champs["domain"].lower(), []).append(
                vm["name"]
            )
    for domaine, noms in par_domaine.items():
        if len(noms) > 1:
            refus.append(
                t(
                    "Let's Encrypt: the domain %s names one VM, %d VMs would"
                    " share it (%s); give each VM its own domain."
                )
                % (domaine, len(noms), ", ".join(noms))
            )
    return refus


def install_refusals(spec):
    """Les raisons de refuser `spec` avant de créer quoi que ce soit.

    Une VM sur un système que son ERP refuse donne « <nom>: <raison> », dans
    l'ordre des VM. Un outil de VENV_TOOLS coché pour une VM dont l'ERP ne
    pose pas .venv.erplibre n'est pas un refus : la VM s'installe sans lui
    (tools_notes). Suivent les refus de l'accès web (access_refusals). Une
    spec hors ligne ajoute enfin, une fois par ERP et dans l'ordre de
    première apparition, le offline_refusal traduit de chaque ERP qui ne
    s'y déploie pas. Rend [] sans installation.
    """
    install = spec.get("install")
    if not install:
        return []
    refus = []
    hors_ligne = []
    for vm in spec.get("vms") or []:
        app = vm_app(vm, install)
        if app.offline_refusal and app.offline_refusal not in hors_ligne:
            hors_ligne.append(app.offline_refusal)
        raison = app.distro_refusal(
            vm.get("distro", ""), vm.get("version", ""), vm.get("arch", "")
        )
        if raison:
            refus.append(f"{vm['name']}: {raison}")
    refus += access_refusals(spec)
    if spec.get("offline"):
        refus += [t(r) for r in hors_ligne]
    return refus


# Les descripteurs importent ErpApp, les clés et les aides ci-dessus, qui ne
# lisent REGISTRY qu'à l'appel : le registre se bâtit en dernier, quel que
# soit le module importé en premier.
from script.todo.qemu_erp import dolibarr, erpnext, odoo, tryton  # noqa: E402

REGISTRY = (odoo.APP, dolibarr.APP, erpnext.APP, tryton.APP)
DEFAULT = REGISTRY[0]
