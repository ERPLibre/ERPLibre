#!/usr/bin/env python3
# © 2026 TechnoLibre (http://www.technolibre.ca)
# License AGPL-3.0 or later (http://www.gnu.org/licenses/agpl)
"""Tryton et ERPNext dans TODO, sur l'hôte : le socle commun aux deux menus.

Les deux ERP ont la même forme d'outillage — script/<erp>/ porte
install_native.py, run.py, backup.py, upgrade.py, doctor.py, integrity.py,
fleet.py, detect.py et pin.py, aux mêmes sous-commandes, et un registre
private/<erp>/instances.json — et un fichier compose épinglé par empreinte
sous docker/. Une ErpSpec décrit ce qui les distingue ; ErpHostMenuMixin
porte chaque geste une fois, l'ErpSpec en premier argument.

Le menu DEMANDE et AFFICHE ; les scripts de script/<erp>/ décident et
exécutent. Ce qui est une décision sans sortie — la commande à lancer, le
libellé d'une entrée — vit dans les fonctions de ce module et se teste
sans TODO. Les faits de l'hôte (système, systemd, moteur de conteneurs,
ports libres, navigateur) passent par des méthodes que les tests
remplacent.

Aucun import tiers au niveau du module : prompt_install sert aussi de repli
quand TODO démarre mal, et ces entrées doivent s'y afficher.
"""

import os
import platform
import shlex
from dataclasses import dataclass
from types import ModuleType
from typing import Callable

from script.erp_common.steps import parse_secrets
from script.todo.todo_i18n import t

ROOT = os.path.normpath(os.path.join(os.path.dirname(__file__), "..", ".."))


def env_path(spec):
    """Le chemin absolu du .env du compose de `spec`, sous ROOT."""
    return os.path.join(ROOT, spec.env_file)


# Code de pin.py quand un essai à blanc a trouvé quoi changer, le même pour
# les deux ERP (sa valeur ici évite d'importer pin.py).
PIN_PENDING = 3

# Le script qui écrit le .env d'un compose depuis son modèle, sans jamais
# réécrire un .env présent.
COMPOSE_ENV = "script/docker/compose_env.py"

# Le script qui écrit un site nginx devant un ERP, lancé depuis la racine
# du dépôt, où vivent ses gabarits.
NGINX_SCRIPT = "script/nginx/deploy_nginx_and_certbot.py"


@dataclass(frozen=True)
class ErpSpec:
    """Ce qui distingue un ERP natif dans les menus de l'hôte.

    `key` nomme le dossier script/<key>/, le registre et les fichiers
    docker/ ; `lib` est son module lib_<key> (read_pin, load_registry,
    valid_instance_name, system_support…). Les champs en `*_key` sont des
    clés i18n à un %s. `ports_free(port, is_free)` dit si l'instance peut
    écouter sur `port`, `is_free` jugeant un seul port ; `nginx_args(entry)`
    rend les options de NGINX_SCRIPT qui désignent l'instance `entry`.
    """

    key: str
    name: str
    lib: ModuleType
    profile_label: str
    pin_error_key: str
    registry_error_key: str
    no_instance_key: str
    compose_port_var: str
    compose_bind_var: str
    compose_default_port: int
    compose_password_var: str
    ports_free: Callable
    nginx_args: Callable
    optional_apps: bool = False
    encryption_key: bool = False
    integrity_files: bool = False

    @property
    def default_instance(self):
        return self.key

    def cli(self, script):
        """Début de la commande qui lance script/<key>/<script>.py."""
        return f"{self.lib.PYTHON} -u script/{self.key}/{script}.py"

    def compose_file(self, series):
        """Le fichier compose de la série `series`, relatif à la racine."""
        return f"docker/docker-compose_{self.key}_{series}.yml"

    @property
    def env_example(self):
        return f"docker/{self.key}.env.example"

    @property
    def env_file(self):
        return f"docker/{self.key}.env"


def install_label(spec, key, pin, installed):
    """Libellé de l'entrée du menu d'installation, comme ses voisines Odoo :
    la série épinglée, et « Installé » quand le registre a une instance."""
    label = f"{key}: {t(spec.profile_label) % pin['series']}"
    if installed:
        label += f" - {t('odoo_version_installed')}"
    return label


def install_argv(spec, choice):
    """(argv, env) d'install_native.py pour `choice`.

    `choice` porte instance, port, mode (dev ou prod), web pour la
    production, apps (liste, ERPNext seul), demo (booléen) et
    admin_password. Un mot de passe vide n'est pas transmis, l'installateur
    en génère un ; un mot de passe saisi voyage par l'environnement,
    jamais par argv.
    """
    argv = [
        spec.lib.PYTHON,
        "-u",
        f"script/{spec.key}/install_native.py",
        "--instance",
        choice["instance"],
        "--port",
        str(choice["port"]),
        "--mode",
        choice["mode"],
    ]
    if choice["mode"] == "prod":
        argv += ["--web", choice["web"]]
    if choice.get("apps"):
        argv += ["--apps", ",".join(choice["apps"])]
    if not choice.get("demo", True):
        argv.append("--no-demo")
    env = {}
    if choice.get("admin_password"):
        env[spec.lib.ENV_ADMIN_PASSWORD] = choice["admin_password"]
    return argv, env


def compose_argv(spec, base, series, action):
    """La commande compose `action` (liste) sur le fichier de `series`, son
    .env en --env-file : options globales avant la sous-commande, forme que
    docker compose et podman-compose lisent tous deux."""
    return (
        list(base)
        + ["--env-file", spec.env_file, "-f", spec.compose_file(series)]
        + list(action)
    )


def nginx_command(spec, entry):
    """La commande qui écrit le site nginx devant l'instance de production
    `entry`, le domaine laissé à remplir (« <domain> »)."""
    argv = ["sudo", "python3", NGINX_SCRIPT, "--generate_nginx"]
    argv += ["--erp", spec.key] + spec.nginx_args(entry)
    return shlex.join(argv) + " --nginx_conf <conf> --domain <domain>"


def secrets_file(entry):
    """Le chemin de secrets.env que nomme la fiche `entry`, ou ""."""
    value = entry.get("secrets") or ""
    return value[len("file:") :] if value.startswith("file:") else ""


# Les ERP dont les instances natives partagent les ports de l'hôte : le port
# par défaut d'une installation évite ceux de leurs deux registres.
HOST_ERPS = ("tryton", "erpnext")


def registered_ports(registry):
    """Les ports que réservent les fiches de `registry` {nom: fiche} : le
    port web de chacune et les valeurs de son « ports » (les cinq ports
    d'un bench ERPNext). Une valeur qui n'est pas un nombre est ignorée."""
    taken = set()
    for entry in registry.values():
        ports = entry.get("ports")
        values = [entry.get("port")]
        values += list(ports.values()) if isinstance(ports, dict) else []
        for value in values:
            try:
                taken.add(int(value))
            except (TypeError, ValueError):
                pass
    return taken


# La dernière version publiée de podman-compose qui refuse les secrets
# « environment: » au démarrage d'un conteneur : jusqu'à la 1.5.0, elle les
# dit illisibles ; la 1.6.0 les refuse en toutes lettres. Les deux fichiers
# compose de docker/ déclarent ainsi leurs mots de passe.
PODMAN_COMPOSE_NO_ENV_SECRETS = (1, 6, 0)


def compose_tool(base):
    """La commande compose de `base`, sans son préfixe « sudo » ni
    « env VAR=valeur »."""
    i = 1 if base[:1] == ["sudo"] else 0
    if base[i : i + 1] == ["env"]:
        i += 1
        while i < len(base) and "=" in base[i]:
            i += 1
    return list(base[i:])


def podman_compose_version(text):
    """(majeur, mineur, correctif) de podman-compose lu dans la sortie de
    « <compose> version », ou None quand un autre outil répond — un
    « podman compose » qui délègue à docker-compose s'annonce « Docker
    Compose version »."""
    import re

    match = re.search(r"podman-compose version (\d+)\.(\d+)(?:\.(\d+))?", text)
    if not match:
        return None
    return tuple(int(n or 0) for n in match.groups())


def compose_secrets_refusal(spec, base, version):
    """Le texte qui refuse « up » quand l'outil ne peut pas remettre ses
    mots de passe aux conteneurs de `spec`, ou "".

    `version` est celle de podman-compose (podman_compose_version), None
    pour un autre outil. podman-compose lit un secret « environment: » dans
    son propre environnement, jamais dans --env-file : il le reçoit du
    menu, sauf sous sudo, qui vide l'environnement. Docker Compose le lit
    dans --env-file et n'est jamais refusé.
    """
    if version is None:
        return ""
    if version <= PODMAN_COMPOSE_NO_ENV_SECRETS:
        return t(
            "podman-compose %s cannot hand %s its passwords: the compose file"
            " declares them as environment secrets, which podman-compose"
            " supports only after 1.6.0. Install docker-compose (podman"
            " compose then uses it) or use Docker."
        ) % (".".join(map(str, version)), spec.name)
    if base[:1] == ["sudo"]:
        return t(
            "podman-compose under sudo cannot hand %s its passwords: sudo"
            " clears the environment that carries them. Install"
            " docker-compose (podman compose then uses it) or use Docker."
        ) % (spec.name)
    return ""


# Les gestes qu'un sous-menu Exécution lance par leur nom, la méthode
# _erp_<nom> d'ErpHostMenuMixin : _erp_step n'appelle que ceux-là.
ERP_STEPS = (
    "run",
    "open_web",
    "credentials",
    "pin",
    "upgrade",
    "doctor",
    "integrity",
    "backup",
    "restore",
    "fleet_list",
    "remove",
    "detect",
    "compose",
)


def has_graphical_session(environ, system):
    """Vrai si un navigateur graphique peut s'ouvrir : macOS, Windows, ou
    une session X11 ou Wayland (DISPLAY, WAYLAND_DISPLAY dans `environ`).

    Sans session graphique, webbrowser se rabat sur un navigateur texte
    (lynx, w3m…) qui prend le terminal jusqu'à sa sortie et n'exécute pas
    le JavaScript des interfaces web de Tryton et d'ERPNext.
    """
    if system in ("Darwin", "Windows"):
        return True
    return bool(environ.get("DISPLAY") or environ.get("WAYLAND_DISPLAY"))


class ErpHostMenuMixin:
    # -- Entrée du menu Installation -----------------------------------

    def _erp_install_entry(self, spec, key):
        """(clé, libellé, None) pour prompt_install, ou None si l'épinglage
        est illisible — la raison est alors affichée, l'entrée absente. Un
        registre illisible n'ôte pas l'entrée : il ne dit seulement pas
        « Installé »."""
        try:
            pin = spec.lib.read_pin(ROOT)
        except spec.lib.PinError as e:
            print(t(spec.pin_error_key) % e)
            return None
        try:
            installed = bool(spec.lib.load_registry(ROOT))
        except spec.lib.RegistryError:
            installed = False
        return key, install_label(spec, key, pin, installed), None

    # -- Registre et choix d'une instance ------------------------------

    def _erp_choose(self, question, options):
        """Liste numérotée de `options` [(valeur, libellé)] plus « 0: Back » ;
        la valeur choisie, ou None pour Retour (celle du menu Dolibarr)."""
        return self._dolibarr_choose(question, options)

    def _erp_registry(self, spec):
        """{nom: fiche} du registre, ou None s'il est illisible (dit)."""
        try:
            return spec.lib.load_registry(ROOT)
        except spec.lib.RegistryError as e:
            print(t(spec.registry_error_key) % e)
            return None

    def _erp_instance(self, spec, names=None):
        """(nom, registre) d'une instance inscrite, prise d'office si elle
        est seule ; None si aucune, sur Retour ou registre illisible.
        `names` restreint le choix, toutes les instances par défaut."""
        known = self._erp_registry(spec)
        if known is None:
            return None
        names = sorted(known if names is None else names(known))
        if not names:
            print(t(spec.no_instance_key))
            return None
        name = (
            names[0]
            if len(names) == 1
            else self._erp_choose(t("Instance:"), [(n, n) for n in names])
        )
        return None if name is None else (name, known)

    # -- Exécution ------------------------------------------------------

    def _erp_step(self, spec, step, action=None):
        """Le geste _erp_<`step`> sur `spec`, `action` en second argument
        quand elle est donnée (« start », « logs »… pour « run »).

        Les sous-menus Tryton et ERPNext y passent par une méthode propre à
        chaque ERP, en mots-clés littéraux : l'écran de télémétrie relit le
        source, ne retient que les littéraux et rejoue l'appel tel quel, ce
        qu'une ErpSpec en argument rendrait impossible. ValueError sur un
        geste hors d'ERP_STEPS.
        """
        if step not in ERP_STEPS:
            raise ValueError(step)
        method = getattr(self, f"_erp_{step}")
        if action is None:
            return method(spec)
        return method(spec, action)

    def _erp_run(self, spec, action):
        """run.py `action` sur l'instance choisie, développement comme
        production ; « status » les couvre toutes, sans choix."""
        command = f"{spec.cli('run')} {action}"
        if action != "status":
            chosen = self._erp_instance(spec)
            if chosen is None:
                return
            command += f" --instance {shlex.quote(chosen[0])}"
        self.execute.exec_command_live(command, source_erplibre=False)

    def _erp_targets(self, spec):
        """[(valeur, libellé)] de ce qui sert une page : chaque instance du
        registre, puis « compose » quand le .env du compose existe."""
        known = self._erp_registry(spec) or {}
        options = [
            (n, f"{n} — {known[n].get('url', '')}") for n in sorted(known)
        ]
        if os.path.exists(env_path(spec)):
            options.append(
                ("compose", t("Docker / Podman (%s)") % spec.env_file)
            )
        return options, known

    def _erp_target(self, spec):
        """(valeur, registre) de la cible choisie par _erp_targets, prise
        d'office si elle est seule ; None si aucune ou sur Retour."""
        options, known = self._erp_targets(spec)
        if not options:
            print(t(spec.no_instance_key))
            return None
        if len(options) == 1:
            return options[0][0], known
        value = self._erp_choose(t("Instance:"), options)
        return None if value is None else (value, known)

    def _erp_compose_values(self, spec):
        """{NOM: valeur} du .env du compose, {} s'il ne se lit pas."""
        try:
            with open(env_path(spec), encoding="utf-8") as f:
                return parse_secrets(f.read())
        except OSError:
            return {}

    def _erp_compose_url(self, spec, values):
        """L'adresse où le compose répond, selon son .env."""
        bind = values.get(spec.compose_bind_var) or "127.0.0.1"
        port = values.get(spec.compose_port_var) or spec.compose_default_port
        host = "127.0.0.1" if bind in ("0.0.0.0", "") else bind
        return f"http://{host}:{port}"

    def _erp_open_web(self, spec):
        """L'adresse de la cible choisie, affichée puis ouverte dans le
        navigateur de la session quand il y en a un."""
        chosen = self._erp_target(spec)
        if chosen is None:
            return
        value, known = chosen
        if value == "compose":
            url = self._erp_compose_url(spec, self._erp_compose_values(spec))
        else:
            url = known[value].get("url") or ""
        if not url:
            print(t("No address recorded for %s.") % value)
            return
        print(t("Web page: %s") % url)
        if not self._erp_open_url(url):
            print(t("No browser opens here: copy the address."))

    def _erp_credentials(self, spec):
        """L'identifiant et le mot de passe d'administration de la cible
        choisie, lus dans son secrets.env (ou le .env du compose)."""
        chosen = self._erp_target(spec)
        if chosen is None:
            return
        value, known = chosen
        if value == "compose":
            path = spec.env_file
            values = self._erp_compose_values(spec)
            login = spec.lib.ADMIN_LOGIN
            password = values.get(spec.compose_password_var, "")
        else:
            entry = known[value]
            path = secrets_file(entry)
            login = entry.get("admin_login") or spec.lib.ADMIN_LOGIN
            try:
                with open(path, encoding="utf-8") as f:
                    password = parse_secrets(f.read()).get(
                        "ADMIN_PASSWORD", ""
                    )
            except OSError:
                password = ""
        print(f"{t('Login:')} {login}")
        if password:
            self._erp_show_secret(f"{t('Password:')} {password}")
        else:
            print(t("No password readable in %s.") % (path or value))

    # -- Maintenance ----------------------------------------------------

    def _erp_pin(self, spec):
        """pin.py update à blanc ; s'il trouve quoi changer, l'appliquer sur
        confirmation. Une instance installée se monte ensuite par
        upgrade.py, à part."""
        if (
            self.execute.exec_command_live(
                f"{spec.cli('pin')} update", source_erplibre=False
            )
            != PIN_PENDING
        ):
            return
        if not self._is_yes(input(t("Apply this pin? (y/N): ")).strip()):
            return
        self.execute.exec_command_live(
            f"{spec.cli('pin')} update --apply", source_erplibre=False
        )

    def _erp_upgrade(self, spec):
        """upgrade.py sur l'instance choisie, après un oui : il sauvegarde
        d'abord et revient en arrière seul en cas d'échec."""
        chosen = self._erp_instance(spec)
        if chosen is None:
            return
        name = chosen[0]
        print(
            t(
                "The instance stops during the upgrade; a backup comes"
                " first and a failure rolls back."
            )
        )
        if not self._is_yes(
            input(t("Upgrade %s to the pinned version? (y/N): ") % name)
            .strip()
            .lower()
        ):
            print(t("Cancelled."))
            return
        self.execute.exec_command_live(
            f"{spec.cli('upgrade')} --instance {shlex.quote(name)}",
            source_erplibre=False,
        )

    def _erp_doctor(self, spec):
        """doctor.py sur toutes les instances ; il dit lui-même ce qui va."""
        self.execute.exec_command_live(
            f"{spec.cli('doctor')} --all", source_erplibre=False
        )

    def _erp_integrity(self, spec):
        """integrity.py sur toutes les instances ; Tryton offre en plus le
        contrôle de chaque fichier installé contre son RECORD."""
        command = f"{spec.cli('integrity')} --all"
        if spec.integrity_files and self._is_yes(
            input(
                t("Also check every installed file (slower)? (y/N): ")
            ).strip()
        ):
            command += " --files"
        self.execute.exec_command_live(command, source_erplibre=False)

    def _erp_backup(self, spec):
        """backup.py create sur l'instance choisie, production comprise."""
        chosen = self._erp_instance(spec)
        if chosen is None:
            return
        self.execute.exec_command_live(
            f"{spec.cli('backup')} create --instance {shlex.quote(chosen[0])}",
            source_erplibre=False,
        )

    def _erp_archives(self, spec, name):
        """Les archives de `name`, la plus récente d'abord (backup.py)."""
        import importlib

        backup = importlib.import_module(f"script.{spec.key}.backup")
        return backup.archives(ROOT, name)

    def _erp_restore(self, spec):
        """Destructif : l'instance, son archive (la plus récente d'abord),
        puis son nom retapé en entier. restore.py le vérifie encore, et
        --force, qui remplace la base présente, passe après une sauvegarde
        de sûreté qu'il prend lui-même."""
        known = self._erp_registry(spec)
        if known is None:
            return
        saved = {n: self._erp_archives(spec, n) for n in sorted(known)}
        names = [n for n, found in saved.items() if found]
        if not names:
            print(t("No backup to restore."))
            return
        name = (
            names[0]
            if len(names) == 1
            else self._erp_choose(t("Instance:"), [(n, n) for n in names])
        )
        if name is None:
            return
        archive = self._erp_choose(
            t("Backup to restore:"),
            [(p, os.path.basename(p)) for p in saved[name]],
        )
        if archive is None:
            return
        print(
            t(
                "This overwrites the database and files of %s;"
                " a safety backup comes first."
            )
            % name
        )
        extra = ""
        if spec.encryption_key and self._is_yes(
            input(
                t(
                    "Set the encryption key of the archive too (an archive"
                    " made with --with-secrets)? (y/N): "
                )
            ).strip()
        ):
            extra = " --with-encryption-key"
        if input(t("Retype %s to confirm: ") % name).strip() != name:
            print(t("Cancelled."))
            return
        quoted = shlex.quote(name)
        relative = os.path.relpath(archive, ROOT)
        self.execute.exec_command_live(
            f"{spec.cli('backup')} restore --instance {quoted}"
            f" --archive {shlex.quote(relative)} --confirm {quoted}"
            f" --force{extra}",
            source_erplibre=False,
        )

    # -- Inventaire -----------------------------------------------------

    def _erp_fleet_list(self, spec):
        """fleet.py list : chaque instance, son exécution, ce qu'elle sert."""
        self.execute.exec_command_live(
            f"{spec.cli('fleet')} list", source_erplibre=False
        )

    def _erp_remove(self, spec):
        """Destructif : le plan à blanc, une sauvegarde proposée (son échec
        arrête tout), puis le nom retapé en entier."""
        chosen = self._erp_instance(spec)
        if chosen is None:
            return
        name = chosen[0]
        quoted = shlex.quote(name)
        self.execute.exec_command_live(
            f"{spec.cli('fleet')} remove --instance {quoted} --dry-run",
            source_erplibre=False,
        )
        if self._is_yes(
            input(t("Back up the instance first? (Y/n): ")).strip().lower()
            or "y"
        ):
            if self.execute.exec_command_live(
                f"{spec.cli('backup')} create --instance {quoted}",
                source_erplibre=False,
            ):
                print(t("The backup failed: nothing was removed."))
                return
        if input(t("Retype %s to confirm: ") % name).strip() != name:
            print(t("Cancelled."))
            return
        self.execute.exec_command_live(
            f"{spec.cli('fleet')} remove --instance {quoted} --confirm {quoted}",
            source_erplibre=False,
        )

    def _erp_detect(self, spec):
        """Ce poste, un hôte de ~/.ssh/config ou tous : detect.py sonde et
        range son rapport sous private/<erp>/inventory/."""
        aliases = self._ssh_config_hosts()
        options = [("local", t("This machine"))]
        if aliases:
            options.append(("all", t("Every host of ~/.ssh/config")))
            options += [(a, a) for a in aliases]
        target = self._erp_choose(
            t("Where to look for %s?") % spec.name, options
        )
        if target is None:
            return
        if target == "local":
            args = ["--local"]
        else:
            hosts = aliases if target == "all" else [target]
            args = [x for h in hosts for x in ("--ssh", h)]
        self.execute.exec_command_live(
            f"{spec.cli('detect')} {shlex.join(args)}", source_erplibre=False
        )

    # -- Conteneurs (compose) -------------------------------------------

    def _erp_compose_series(self, spec):
        """La série épinglée par défaut, si son fichier compose existe ;
        None sinon, la raison dite."""
        try:
            pin = spec.lib.read_pin(ROOT)
        except spec.lib.PinError as e:
            print(t(spec.pin_error_key) % e)
            return None
        path = spec.compose_file(pin["series"])
        if not os.path.exists(os.path.join(ROOT, path)):
            print(
                t("No compose file for %s %s: %s")
                % (spec.name, pin["series"], path)
            )
            return None
        return pin["series"]

    def _erp_compose(self, spec):
        """Démarrer, arrêter, l'état et le journal du compose de la série
        épinglée ; le démarrage écrit d'abord le .env qui manque."""
        series = self._erp_compose_series(spec)
        if series is None:
            return
        action = self._erp_choose(
            t("%s with Docker / Podman:") % spec.name,
            [
                ("up", t("Start in the background")),
                ("down", t("Stop (volumes kept)")),
                ("ps", t("Status of the containers")),
                ("logs", t("Last log lines")),
            ],
        )
        if action is None:
            return
        base = self._erp_compose_base()
        if base is None:
            return
        env = None
        if action == "up":
            podman = self._erp_compose_podman(base)
            refusal = compose_secrets_refusal(spec, base, podman)
            if refusal:
                print(refusal)
                return
            if self._erp_compose_env(spec):
                return
            env = self._erp_compose_secret_env(spec, podman)
            args = ["up", "-d"]
        elif action == "logs":
            args = ["logs", "--tail", "200"]
        else:
            args = [action]
        self.execute.exec_command_live(
            shlex.join(compose_argv(spec, base, series, args)),
            source_erplibre=False,
            new_env=env,
        )

    def _erp_compose_podman(self, base):
        """La version de podman-compose qui sert `base`, None quand c'est
        un autre outil ; seul un outil de Podman est interrogé."""
        tool = compose_tool(base)
        if tool[:1] not in (["podman"], ["podman-compose"]):
            return None
        return podman_compose_version(self._erp_compose_version_text(tool))

    def _erp_compose_secret_env(self, spec, podman):
        """L'environnement du « up » : les valeurs du .env du compose pour
        podman-compose (`podman` non None), qui n'y lit pas ses secrets ;
        None pour Docker Compose, qui les lit par --env-file."""
        if podman is None:
            return None
        return self._erp_compose_values(spec) or None

    def _erp_compose_env(self, spec):
        """Écrit le .env du compose depuis son modèle quand il manque ; rend
        le code de compose_env.py, 0 si le .env était déjà là."""
        if os.path.exists(env_path(spec)):
            return 0
        return self.execute.exec_command_live(
            f"{spec.lib.PYTHON} {COMPOSE_ENV} {spec.env_example}",
            source_erplibre=False,
        )

    def _erp_compose_base(self):
        """La commande compose du moteur qui répond, en liste, préfixée de
        sudo quand il ne répond que par lui ; None (dit) sans moteur ou
        sans outil compose."""
        from script.todo import container_runtime

        fiches = container_runtime.etats()
        moteur = container_runtime.moteur_par_defaut(fiches)
        fiche = next((f for f in fiches if f["moteur"] == moteur), None)
        if fiche is None:
            print(t("No container engine answers on this host."))
            return None
        prefix = [] if fiche["sans_sudo"] else ["sudo"]
        if fiche.get("docker_host"):
            prefix += ["env", f"DOCKER_HOST={fiche['docker_host']}"]
        compose = fiche["compose"]
        if compose is None and fiche["sans_sudo"]:
            print(
                t(
                    "No compose tool answers for %s: install docker-compose"
                    " (podman compose uses it too)."
                )
                % moteur
            )
            return None
        return prefix + (compose or [moteur, "compose"])

    def _erp_install_container(self, spec):
        """Le compose de la série épinglée : moteur prêt, .env écrit s'il
        manque, puis « up -d » après confirmation. Rend None sur un retour
        ou une annulation, sinon le code de la dernière commande lancée."""
        series = self._erp_compose_series(spec)
        if series is None:
            return 1
        if not self._dolibarr_engine_ready():
            return None
        base = self._erp_compose_base()
        if base is None:
            return 1
        podman = self._erp_compose_podman(base)
        refusal = compose_secrets_refusal(spec, base, podman)
        if refusal:
            print(refusal)
            return 1
        up = shlex.join(compose_argv(spec, base, series, ["up", "-d"]))
        print()
        print(
            t("%s %s will start with Docker / Podman:") % (spec.name, series)
        )
        print(f"  {t('Compose file: %s') % spec.compose_file(series)}")
        print(f"  {t('Settings and passwords: %s') % spec.env_file}")
        print(f"{t('Will execute:')}\n{up}")
        if not self._is_yes(input(t("Confirm? (y/N): ")).strip().lower()):
            print(t("Cancelled."))
            return None
        status = self._erp_compose_env(spec)
        if status:
            print(t("Installation failed, see the output above."))
            return status
        status = self.execute.exec_command_live(
            up,
            source_erplibre=False,
            new_env=self._erp_compose_secret_env(spec, podman),
        )
        if status:
            print(t("Installation failed, see the output above."))
            return status
        values = self._erp_compose_values(spec)
        print(t("Web page: %s") % self._erp_compose_url(spec, values))
        print(
            t("Login: %s — password in %s")
            % (spec.lib.ADMIN_LOGIN, spec.env_file)
        )
        return 0

    # -- Parcours d'installation native ---------------------------------

    def _erp_install(self, spec):
        """Voie, nom, port, accès web, options, mot de passe, puis le script.

        Chaque question offre « 0: Back », ou se refuse sans rien lancer.
        Rien n'est installé avant la confirmation du récapitulatif.

        Rend None sur un retour ou une annulation, ce qui comprend un nom
        déjà inscrit (l'installation finie l'a enregistré) et un registre
        illisible. Rend 0 si l'installation réussit, sinon un code non nul :
        celui de l'installateur qui échoue, 1 quand rien ne peut partir
        (épinglage illisible, système refusé). prompt_install le rend tel
        quel ; « ./todo.sh install » en fait son code de sortie.
        """
        try:
            pin = spec.lib.read_pin(ROOT)
        except spec.lib.PinError as e:
            print(t(spec.pin_error_key) % e)
            return 1
        route = self._erp_choose(
            t("%s installation:") % spec.name,
            [
                (
                    "dev",
                    t("Development - native, your user, a systemd user unit"),
                ),
                (
                    "prod",
                    t(
                        "Production - native, system services under their"
                        " own account"
                    ),
                ),
                (
                    "container",
                    t(
                        "Docker / Podman - official images, compose file"
                        " pinned by digest"
                    ),
                ),
            ],
        )
        if route is None:
            return None
        if route == "container":
            return self._erp_install_container(spec)
        refusal = self._erp_native_refusal(spec)
        if refusal:
            print(refusal)
            return 1
        choice = self._erp_ask_instance(spec, route)
        if choice is None:
            return None
        if route == "prod":
            web = self._erp_choose(
                t("Web access:"),
                [
                    (
                        spec.lib.WEB_PROXY,
                        t(
                            "Behind a reverse proxy - the server listens on"
                            " 127.0.0.1 only (recommended)"
                        ),
                    ),
                    (
                        spec.lib.WEB_DIRECT,
                        t(
                            "Direct - the server listens on every interface,"
                            " without a proxy"
                        ),
                    ),
                ],
            )
            if web is None:
                return None
            choice["web"] = web
        if spec.optional_apps:
            apps = self._erp_ask_apps(spec, pin)
            if apps is None:
                return None
            choice["apps"] = apps
        # La démo (société, plan comptable, taxes) se charge par défaut en
        # développement seulement : en production, Entrée la refuse.
        if choice["mode"] == "prod":
            choice["demo"] = self._is_yes(
                input(t("Load the demonstration data? (y/N): "))
            )
        else:
            choice["demo"] = self._is_yes_default_yes(
                input(t("Load the demonstration data? (Y/n): "))
            )
        password = self._dolibarr_ask_admin_password()
        if password is None:
            return None
        choice["admin_password"] = password
        argv, env = install_argv(spec, choice)
        command = shlex.join(argv)

        print()
        print(t(spec.profile_label) % pin["series"])
        print(f"  {t('Instance: %s') % choice['instance']}")
        print(f"  {t('Web port: %s') % choice['port']}")
        print(f"{t('Will execute:')}\n{command}")
        if not self._is_yes(input(t("Confirm? (y/N): ")).strip().lower()):
            print(t("Cancelled."))
            return None
        status = self.execute.exec_command_live(
            command, source_erplibre=False, new_env=env or None
        )
        if status:
            print(t("Installation failed, see the output above."))
            return status
        if route == "prod" and choice["web"] == spec.lib.WEB_PROXY:
            entry = (self._erp_registry(spec) or {}).get(choice["instance"])
            if entry:
                print(
                    t(
                        "The server answers on 127.0.0.1 only: put nginx in"
                        " front of it, for instance with:"
                    )
                )
                print(nginx_command(spec, entry))
        return 0

    def _erp_native_refusal(self, spec):
        """Le texte qui refuse l'installation native sur cet hôte, ou ""."""
        facts = self._erp_host_facts()
        ok, why = spec.lib.system_support(
            facts["os_id"], facts["version_id"], facts["machine"]
        )
        if not ok:
            return spec.lib.refusal_text(why, t)
        if not facts["has_systemd"]:
            return t("%s needs systemd: its services are systemd units.") % (
                spec.name
            )
        return ""

    def _erp_ask_instance(self, spec, mode):
        """{instance, port, mode} saisis ; None si on ne peut continuer."""
        known = self._erp_registry(spec)
        if known is None:
            return None
        while True:
            name = (
                input(
                    t("Instance name (default: %s): ") % spec.default_instance
                )
                .strip()
                .lower()
                or spec.default_instance
            )
            if spec.lib.valid_instance_name(name):
                break
            print(
                t(
                    "Invalid name: lowercase letters, digits and _, starting"
                    " with a letter."
                )
            )
        if name in known:
            print(t("This instance already exists: %s") % name)
            return None
        start = spec.lib.DEFAULT_PORT
        taken = self._erp_taken_ports(spec, known)

        def usable(port):
            return spec.ports_free(
                port, lambda p: p not in taken and self._erp_port_is_free(p)
            )

        default = spec.lib.free_port(start, usable)
        if default is None:
            print(t("No free web port from %s.") % start)
            return None
        while True:
            port = spec.lib.parse_port(
                input(t("Web port (default: %s): ") % default), default
            )
            if port is not None and spec.ports_free(port, lambda _p: True):
                break
            print(t("Invalid port: a number from 1024 to 65535."))
        return {"instance": name, "port": port, "mode": mode}

    def _erp_taken_ports(self, spec, known):
        """Les ports que réservent les instances inscrites, arrêtées
        comprises : celles de `known`, le registre de `spec`, et celles des
        autres ERP de HOST_ERPS, dont un registre illisible ne réserve
        rien. Une instance arrêtée n'écoute pas, la sonde de port la croit
        libre ; l'installateur refuse pourtant un port de son registre, et
        deux ERP sur le même port se heurtent au démarrage."""
        import importlib

        taken = registered_ports(known)
        for key in HOST_ERPS:
            if key == spec.key:
                continue
            lib = importlib.import_module(f"script.{key}.lib_{key}")
            try:
                taken |= registered_ports(lib.load_registry(ROOT))
            except lib.RegistryError:
                pass
        return taken

    def _erp_ask_apps(self, spec, pin):
        """Les applications optionnelles saisies, dans l'ordre de
        l'installateur ; [] pour aucune. Redemandé tant qu'un nom est
        inconnu de la série."""
        offered = [a for a in spec.lib.OPTIONAL_APPS if a in pin["apps"]]
        if not offered:
            return []
        while True:
            text = input(
                t("Optional apps, separated by commas (%s; Enter for none): ")
                % ", ".join(offered)
            ).strip()
            try:
                return spec.lib.parse_apps(text, pin)
            except ValueError as e:
                print(
                    t("Unknown app: %s (choose among %s).")
                    % (e, ", ".join(offered))
                )

    # -- Faits de l'hôte (remplacés en test) ---------------------------

    def _erp_host_facts(self):
        """ID et VERSION_ID de /etc/os-release, machine, systemd."""
        from script.erp_common.native import read_os_release

        os_id, version_id = read_os_release()
        return {
            "os_id": os_id,
            "version_id": version_id,
            "machine": platform.machine(),
            "has_systemd": os.path.isdir("/run/systemd/system"),
        }

    def _erp_port_is_free(self, port):
        """Vrai si un serveur peut écouter sur 127.0.0.1:`port`."""
        from script.erp_common.process import port_is_free

        return port_is_free(port)

    def _erp_compose_version_text(self, tool):
        """La sortie de « `tool` version », "" s'il ne répond pas."""
        from script.todo import container_runtime

        code, output = container_runtime.lancer(list(tool) + ["version"])
        return output if code == 0 else ""

    def _erp_show_secret(self, line):
        """Affiche `line` au terminal sans la recopier au journal de
        session : redact_secrets ne reconnaît pas un mot de passe sous son
        libellé traduit (« Mot de passe : »)."""
        from script.todo import todo_journal

        todo_journal.afficher_hors_journal(line)

    def _erp_open_url(self, url):
        """Vrai si un navigateur graphique de la session a reçu `url` ;
        faux sans session graphique, sans rien lancer."""
        if not has_graphical_session(os.environ, platform.system()):
            return False
        import webbrowser

        try:
            return bool(webbrowser.open(url))
        except Exception:
            return False
