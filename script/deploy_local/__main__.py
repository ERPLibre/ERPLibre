#!/usr/bin/env python3
# © 2026 TechnoLibre (http://www.technolibre.ca)
# License AGPL-3.0 or later (http://www.gnu.org/licenses/agpl)
"""Ligne de commande du moteur : `python3 -m script.deploy_local`.

Options globales : `--ssh-host H [--ssh-user U] [--ssh-port P]
[--ssh-key K] [--ssh-config]` (sinon cette machine ; `--ssh-config` lit
utilisateur, port et clé dans le bloc Host de l'alias H de ~/.ssh/config),
`--dry-run`, `--json`, `--yes`,
`--sudo-mode {nopasswd,cached,tty}`.

Les secrets ne viennent QUE de l'environnement et en sont retirés au
démarrage, avant le premier processus enfant : `EL_DEPLOY_CF_TOKEN` (ou la
variable que nomme la source « env » de la config), `EL_DEPLOY_ADMIN_PASSWD`,
et les `EL_DEPLOY_SECRET_<n>` d'un fichier `--plan`.

Codes de sortie : 0 succès, 1 étape en échec, 2 usage ou validation, 3
dépendance manquante, 4 réseau injoignable (Docker Hub, Cloudflare).
Avec `--json`, une erreur s'imprime en `err.to_dict()` et `apply` émet un
événement JSON par ligne.
"""

from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
from typing import Dict, List, Optional

from . import (
    certificate,
    dns_record,
    dockerhub,
    fail2ban,
    firewall,
    tuning,
    workspace,
)
from . import plan as plan_mod
from .common import (
    DeployLocalError,
    Message,
    MissingDependency,
    Ports,
    Secret,
    ValidationError,
    json_safe,
    pop_env_secret,
)
from .runner import SUDO_MODES, LocalRunner, Runner, SshRunner

KINDS = (
    "deploy",
    "configure",
    "nginx",
    "ssl",
    "dns",
    "service",
    "renew",
    "firewall",
    "fail2ban",
)
FIREWALL_ACTIONS = ("plan", "apply", "status", "remove", "rollback")
FAIL2BAN_ACTIONS = ("plan", "apply", "status", "unban", "remove")
CF_TOKEN_ENV = "EL_DEPLOY_CF_TOKEN"
ADMIN_PASSWD_ENV = "EL_DEPLOY_ADMIN_PASSWD"

EXIT_OK, EXIT_FAILED, EXIT_USAGE, EXIT_MISSING, EXIT_NETWORK = 0, 1, 2, 3, 4


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="python3 -m script.deploy_local",
        description="ERPLibre local deployment engine (Docker or git clone,"
        " nginx, SSL), on this machine or an SSH host.",
    )
    parser.add_argument("--ssh-host", help="SSH host (else this machine)")
    parser.add_argument("--ssh-user", help="default: erplibre")
    parser.add_argument("--ssh-port", type=int, help="default: 22")
    parser.add_argument(
        "--ssh-config",
        action="store_true",
        help="--ssh-host is a ~/.ssh/config alias: user, port and key"
        " come from its Host block unless given",
    )
    parser.add_argument("--ssh-key")
    parser.add_argument("--dry-run", action="store_true")
    parser.add_argument("--json", action="store_true")
    parser.add_argument("--yes", action="store_true")
    parser.add_argument("--sudo-mode", choices=SUDO_MODES)
    # Les mêmes drapeaux, acceptés aussi APRÈS la commande
    # (`tune --json`). SUPPRESS : une sous-commande qui ne les reçoit pas
    # ne remet pas à False ce que l'analyseur principal a lu.
    flags = argparse.ArgumentParser(add_help=False)
    for name in ("--dry-run", "--json", "--yes"):
        flags.add_argument(
            name, action="store_true", default=argparse.SUPPRESS
        )
    flags.add_argument(
        "--sudo-mode", choices=SUDO_MODES, default=argparse.SUPPRESS
    )
    sub = parser.add_subparsers(dest="command")
    sub.required = True
    _add_parser = sub.add_parser

    def add_parser(name, **kwargs):
        return _add_parser(name, parents=[flags], **kwargs)

    sub.add_parser = add_parser

    sub.add_parser("facts", help="facts of the target host")

    p = sub.add_parser("workspaces", help="discover the workspaces")
    p.add_argument("--root", action="append", default=[])
    p.add_argument("--depth", type=int, default=1)
    p.add_argument("--no-live", action="store_true")
    p.add_argument(
        "--security",
        action="store_true",
        help="also read the firewall and fail2ban state (without sudo)",
    )

    p = sub.add_parser("workspace", help="inspect one workspace")
    p.add_argument("path")
    p.add_argument("--no-live", action="store_true")

    p = sub.add_parser("tags", help="Docker Hub tags of the image")
    p.add_argument("--limit", type=int, default=100)
    p.add_argument("--odoo")
    p.add_argument("--arch")
    p.add_argument("--all", action="store_true", help="keep any tag name")

    p = sub.add_parser("tune", help="workers from the questionnaire")
    p.add_argument("--users", type=int, default=10)
    p.add_argument("--cpu", type=int)
    p.add_argument("--ram-mb", type=int)
    p.add_argument("--db-remote", action="store_true")
    p.add_argument("--instances", type=int, default=0)
    p.add_argument("--heavy-ratio", type=float, default=0.2)
    p.add_argument("--long-requests", action="store_true")
    p.add_argument("--no-queue-job", action="store_true")
    p.add_argument("--odoo", default="18.0")

    for name in ("plan", "apply"):
        p = sub.add_parser(name, help="%s a plan" % name)
        p.add_argument(
            "kind", nargs="?" if name == "apply" else None, choices=KINDS
        )
        if name == "apply":
            p.add_argument("--plan", dest="plan_file")
        p.add_argument("--config")
        p.add_argument("--action", choices=plan_mod.SERVICE_ACTIONS)
        p.add_argument("--workspace")
        p.add_argument("--cert-name")
        p.add_argument("--dry-run-cert", action="store_true")

    p = sub.add_parser("service", help="start/stop/... a workspace")
    p.add_argument("action", choices=plan_mod.SERVICE_ACTIONS)
    p.add_argument("path")

    p = sub.add_parser("renew", help="renew the certificates")
    p.add_argument("--cert-name")
    p.add_argument("--dry-run-cert", action="store_true")
    p.add_argument("--workspace")

    p = sub.add_parser("ports", help="change the ports of a workspace")
    p.add_argument("path")
    p.add_argument("--http", type=int, required=True)
    p.add_argument("--longpolling", type=int, required=True)
    p.add_argument("--xmlrpcs", type=int)

    p = sub.add_parser("firewall", help="firewall of the host")
    p.add_argument("action", choices=FIREWALL_ACTIONS)
    p.add_argument("--backend", choices=firewall.BACKEND_CHOICES)
    p.add_argument(
        "--ssh-port", dest="fw_ssh_ports", type=int, action="append"
    )
    p.add_argument("--ssh-allow", action="append", metavar="CIDR")
    p.add_argument("--web", choices=("auto", "yes", "no"))
    p.add_argument("--no-close-odoo", action="store_true")
    p.add_argument("--no-direct-odoo", action="store_true")
    p.add_argument("--no-docker-bind", action="store_true")
    p.add_argument("--no-guard", action="store_true")
    p.add_argument("--guard-minutes", type=int)
    p.add_argument("--no-install", action="store_true")
    p.add_argument("--config")

    p = sub.add_parser("fail2ban", help="fail2ban jails of the host")
    p.add_argument("action", choices=FAIL2BAN_ACTIONS)
    p.add_argument("ip", nargs="?")
    p.add_argument("--jail")
    for name in ("sshd", "odoo", "nginx", "recidive"):
        p.add_argument("--no-" + name, action="store_true")
    for name in ("maxretry", "findtime", "bantime", "recidive-bantime"):
        p.add_argument("--" + name, type=int)
    p.add_argument("--ignore-ip", action="append", metavar="CIDR")
    p.add_argument("--no-fix-proxy-mode", action="store_true")
    p.add_argument("--no-fix-log", action="store_true")
    p.add_argument("--behind-cdn", action="store_true")
    p.add_argument("--no-install", action="store_true")
    p.add_argument("--banaction")
    p.add_argument("--config")
    return parser


# --------------------------------------------------------------------------- #
# Contexte d'une invocation
# --------------------------------------------------------------------------- #
class Cli:
    """L'état d'une invocation : arguments, secrets retirés de
    l'environnement, exécuteur, flux de sortie."""

    def __init__(
        self, args, *, environ, stdin, stdout, stderr, runner_factory, call
    ):
        self.args = args
        self.environ = environ
        self.stdin = stdin
        self.out = stdout
        self.err = stderr
        self.runner_factory = runner_factory
        self.call = call
        self.secrets: Dict[str, Secret] = {}
        self.config_data: Optional[dict] = None
        self.plan_from_file: Optional[plan_mod.Plan] = None
        self._runner: Optional[Runner] = None

    # -- démarrage ------------------------------------------------------- #
    def load_inputs(self) -> None:
        """Lit les fichiers et retire les secrets de l'environnement, avant
        que le moindre processus enfant ne démarre."""
        cf = pop_env_secret(CF_TOKEN_ENV, self.environ, label="cloudflare")
        admin = pop_env_secret(
            ADMIN_PASSWD_ENV, self.environ, label="admin_passwd"
        )
        path = getattr(self.args, "config", None)
        if path:
            self.config_data = _read_json(path)
            cred = self.config_data.get("cloudflare") or {}
            if isinstance(cred, dict) and cred.get("source") == "env":
                name = cred.get("env_var") or "CLOUDFLARE_API_TOKEN"
                from_env = pop_env_secret(
                    name, self.environ, label="cloudflare"
                )
                cf = cf or from_env
        plan_file = getattr(self.args, "plan_file", None)
        if plan_file:
            text = _read_text(plan_file)
            self.plan_from_file = plan_mod.Plan.from_json(text, self.environ)
        if cf:
            self.secrets["cloudflare"] = cf
        if admin:
            self.secrets["admin_passwd"] = admin

    @property
    def runner(self) -> Runner:
        if self._runner is None:
            self._runner = self.runner_factory(self.args)
            if isinstance(self._runner, SshRunner):
                self._runner.open()
        return self._runner

    def close(self) -> None:
        if self._runner is not None:
            self._runner.close()

    # -- sortie ---------------------------------------------------------- #
    def emit(self, obj) -> None:
        self.out.write(json.dumps(json_safe(obj), sort_keys=True) + "\n")

    def say(self, text: str = "") -> None:
        self.out.write(text + "\n")

    def probe(self):
        return workspace.Probe.from_runner(self.runner)


def default_runner(args) -> Runner:
    """SshRunner avec --ssh-host (« user@hôte » accepté, comme le menu
    SSH du TODO), sinon LocalRunner."""
    if args.ssh_host:
        return SshRunner.from_params(
            {
                "SSH_HOST": args.ssh_host,
                "SSH_USER": args.ssh_user,
                "SSH_PORT": args.ssh_port,
                "SSH_KEY": args.ssh_key or "",
                "SSH_FROM_CONFIG": "1" if args.ssh_config else "",
            },
            dry_run=args.dry_run,
            sudo_mode=args.sudo_mode,
        )
    return LocalRunner(
        dry_run=args.dry_run, sudo_mode=args.sudo_mode or "cached"
    )


def _read_text(path: str) -> str:
    try:
        with open(path, encoding="utf-8") as handle:
            return handle.read()
    except OSError:
        raise ValidationError("Cannot read {path}", path=path) from None


def _read_json(path: str) -> dict:
    try:
        data = json.loads(_read_text(path))
    except ValueError:
        raise ValidationError("Invalid JSON in {path}", path=path) from None
    if not isinstance(data, dict):
        raise ValidationError("Invalid JSON in {path}", path=path)
    return data


def _expand(path: str, facts) -> str:
    home = getattr(facts, "home", "") or ""
    if home and (path == "~" or path.startswith("~/")):
        return home.rstrip("/") + path[1:]
    return path


# --------------------------------------------------------------------------- #
# Commandes de lecture
# --------------------------------------------------------------------------- #
def cmd_facts(cli: Cli) -> int:
    facts = cli.runner.facts()
    if cli.args.json:
        cli.emit(facts.to_dict())
    else:
        for key, value in sorted(facts.to_dict().items()):
            cli.say("%s: %s" % (key, value))
    return EXIT_OK


def _record_row(record) -> str:
    ports = record.ports or {}
    certs = [c.get("days_left") for c in record.certificates or []]
    days = min([d for d in certs if d is not None], default=None)
    listening = (record.live or {}).get("listening") or {}
    state = "up" if any(listening.values()) else "down"
    return "%-40s %-7s %-6s %5s/%-5s %-3s %-30s %4s %s" % (
        record.path,
        record.mode,
        record.odoo_version or "?",
        ports.get("http") or "-",
        ports.get("longpolling") or "-",
        "-" if record.workers is None else record.workers,
        ",".join(record.domains or []) or "-",
        "-" if days is None else days,
        state,
    )


def cmd_workspaces(cli: Cli) -> int:
    records = workspace.discover(
        roots=cli.args.root or None,
        probe=cli.probe(),
        live=not cli.args.no_live,
        depth=cli.args.depth,
    )
    sec = None
    if cli.args.security:
        sec = workspace.host_security(
            cli.runner, records, cli.runner.facts(), privileged=False
        )
    if cli.args.json:
        rows = [r.to_dict() for r in records]
        if sec is None:
            cli.emit(rows)
        else:
            cli.emit({"workspaces": rows, "security": sec.to_dict()})
        return EXIT_OK
    if not records:
        cli.say(Message("No workspace found").render())
    for record in records:
        cli.say(_record_row(record))
        for warning in record.warnings:
            cli.say("    ! " + warning.render())
    if sec is not None:
        cli.say(Message("Host security").render())
        for line in sec.lines():
            cli.say("    " + line.render())
    return EXIT_OK


def cmd_workspace(cli: Cli) -> int:
    facts = cli.runner.facts()
    record = workspace.inspect(
        _expand(cli.args.path, facts), cli.probe(), live=not cli.args.no_live
    )
    if cli.args.json:
        cli.emit(record.to_dict())
        return EXIT_OK
    data = record.to_dict()
    data.pop("warnings", None)
    for key, value in data.items():
        cli.say("%s: %s" % (key, json.dumps(value, sort_keys=True)))
    for warning in record.warnings:
        cli.say("! " + warning.render())
    return EXIT_OK


def cmd_tags(cli: Cli) -> int:
    arch = cli.args.arch or getattr(cli.runner.facts(), "arch", None)
    tags = dockerhub.list_tags(limit=cli.args.limit)
    pairs = dockerhub.filter_tags(
        tags,
        odoo_version=cli.args.odoo,
        erplibre_only=not cli.args.all,
        arch=arch,
    )
    if cli.args.json:
        cli.emit([dict(tag.to_dict(), arch_ok=ok) for tag, ok in pairs])
        return EXIT_OK
    for tag, ok in pairs:
        size = "%d MiB" % (tag.size // (1024 * 1024)) if tag.size else "-"
        mark = "" if ok is not False else "  (other arch)"
        cli.say(
            "%-45s %-20s %10s%s"
            % (tag.name, (tag.last_updated or "-")[:19], size, mark)
        )
    return EXIT_OK


def cmd_tune(cli: Cli) -> int:
    args = cli.args
    facts = None
    if args.cpu is None or args.ram_mb is None:
        facts = cli.runner.facts()
    questionnaire = tuning.Questionnaire(
        concurrent_users=args.users,
        cpu_count=args.cpu if args.cpu is not None else facts.cpu_count,
        ram_mb=args.ram_mb if args.ram_mb is not None else facts.ram_mb,
        db_on_same_host=not args.db_remote,
        other_instances=args.instances,
        heavy_ratio=args.heavy_ratio,
        long_requests=args.long_requests,
        queue_job=not args.no_queue_job,
        odoo_version=args.odoo,
    ).validate()
    result = tuning.compute(questionnaire)
    if args.json:
        cli.emit(result.to_dict())
        return EXIT_OK
    for key, value in result.options().items():
        cli.say("%s = %s" % (key, value))
    if result.queue_job_enabled:
        cli.say("queue_job channels = %s" % result.queue_job.channels)
    for note in result.notes:
        cli.say("- " + note.render())
    return EXIT_OK


# --------------------------------------------------------------------------- #
# Construction d'un plan
# --------------------------------------------------------------------------- #
def _records(cli: Cli, probe) -> list:
    try:
        return workspace.discover(probe=probe, live=False)
    except DeployLocalError:
        return []


def _require_workspace(path: str, facts, probe):
    """L'enregistrement du workspace à `path`, pour une commande qui agit
    dessus. Un répertoire absent ou étranger lève au lieu de rendre un
    enregistrement de mode « unknown » qu'aucun plan ne sait traiter."""
    record = workspace.inspect(_expand(path, facts), probe, live=False)
    if record.mode not in ("docker", "git"):
        raise ValidationError(
            "Not an ERPLibre workspace: {path}", path=record.path
        )
    return record


def _inspect_existing(path: str, probe):
    if probe.is_dir(path) and workspace.is_workspace(path, probe):
        return workspace.inspect(path, probe, live=False)
    return None


def _config(cli: Cli, facts, probe, from_record: bool):
    """(DeployConfig, enregistrement du workspace ou None).

    Avec `from_record`, un workspace qui existe déjà fournit la base
    (ports, versions, domaines…) et le fichier --config ne remplace que
    les clés qu'il donne.
    """
    data = dict(cli.config_data or {})
    if cli.args.workspace:
        data["workspace"] = cli.args.workspace
    if not data.get("workspace"):
        raise ValidationError("The workspace path is required")
    data["workspace"] = _expand(data["workspace"], facts)
    record = _inspect_existing(data["workspace"], probe)
    if from_record and record is not None:
        base = plan_mod.config_from_record(record).to_dict()
        base.update(data)
        base["workspace"] = record.path
        data = base
    return plan_mod.DeployConfig.from_dict(data, cli.secrets), record


def _plan_token(cfg) -> Optional[str]:
    cred = cfg.cloudflare
    return cred.source if cred is not None else None


def _sudo_ticket(cli: Cli) -> None:
    """Un ticket sudo avant une sonde privilégiée locale : en mode
    « cached », `sudo -n` échouerait sans lui. Seulement au terminal."""
    runner = cli.runner
    if (
        isinstance(runner, LocalRunner)
        and runner.sudo_mode == "cached"
        and not runner.sudo_ready()
    ):
        isatty = getattr(cli.stdin, "isatty", None)
        if isatty and isatty():
            cli.call(["sudo", "-v"])


def _security(cli: Cli, records, facts, privileged: bool = True):
    if privileged:
        _sudo_ticket(cli)
    return workspace.host_security(
        cli.runner, records, facts, privileged=privileged
    )


def _section(data: dict, name: str) -> dict:
    """L'objet `name` d'un fichier --config, sinon le fichier entier."""
    value = (data or {}).get(name)
    return dict(value) if isinstance(value, dict) else dict(data or {})


def firewall_config(cli: Cli) -> "firewall.FirewallConfig":
    """La config du pare-feu : --config, puis les options qui la
    remplacent."""
    args = cli.args
    cfg = firewall.FirewallConfig.from_dict(
        _section(cli.config_data or {}, "firewall")
    )
    if getattr(args, "backend", None):
        cfg.backend = args.backend
    if getattr(args, "fw_ssh_ports", None):
        cfg.ssh_ports = list(args.fw_ssh_ports)
    if getattr(args, "ssh_allow", None):
        cfg.ssh_allow = list(args.ssh_allow)
    web = getattr(args, "web", None)
    if web:
        cfg.web = {"auto": None, "yes": True, "no": False}[web]
    for flag, name in (
        ("no_close_odoo", "close_odoo_ports"),
        ("no_direct_odoo", "allow_direct_odoo"),
        ("no_docker_bind", "docker_bind_loopback"),
        ("no_guard", "ssh_guard"),
        ("no_install", "install"),
    ):
        if getattr(args, flag, False):
            setattr(cfg, name, False)
    if getattr(args, "guard_minutes", None) is not None:
        cfg.guard_minutes = args.guard_minutes
    return cfg.validate()


def fail2ban_config(cli: Cli) -> "fail2ban.Fail2banConfig":
    """La config de fail2ban : --config, puis les options qui la
    remplacent."""
    args = cli.args
    cfg = fail2ban.Fail2banConfig.from_dict(
        _section(cli.config_data or {}, "fail2ban")
    )
    for name in ("sshd", "odoo", "nginx", "recidive"):
        if getattr(args, "no_" + name, False):
            setattr(cfg, name, False)
    for name in ("maxretry", "findtime", "bantime", "recidive_bantime"):
        value = getattr(args, name, None)
        if value is not None:
            setattr(cfg, name, value)
    if getattr(args, "ignore_ip", None):
        cfg.ignore_ips = list(args.ignore_ip)
    if getattr(args, "no_fix_proxy_mode", False):
        cfg.fix_proxy_mode = False
    if getattr(args, "no_fix_log", False):
        cfg.fix_log_source = False
    if getattr(args, "behind_cdn", False):
        cfg.behind_cdn = True
    if getattr(args, "no_install", False):
        cfg.install = False
    if getattr(args, "banaction", None):
        cfg.banaction = args.banaction
    return cfg.validate()


def build_plan(cli: Cli, kind: str) -> plan_mod.Plan:
    facts = cli.runner.facts()
    probe = cli.probe()
    data = cli.config_data or {}
    token = cli.secrets.get("cloudflare")
    if kind == "deploy":
        cfg, record = _config(cli, facts, probe, from_record=False)
        cfg = cfg.normalized(facts)
        records = _records(cli, probe)
        index = workspace.index_nginx(probe) if cfg.nginx else None
        security = None
        if cfg.firewall is not None or cfg.fail2ban is not None:
            security = _security(cli, records, facts, privileged=True)
        built = plan_mod.plan_deploy(
            cfg,
            facts,
            others=workspace.collect_ports(records, exclude=cfg.workspace),
            names=workspace.collect_names(records, exclude=cfg.workspace),
            token=token if _plan_token(cfg) in ("kdbx", "env") else None,
            record=record,
            nginx_index=index,
            security=security,
            records=records,
        )
        built.warnings.extend(plan_mod.queue_job_warnings(cfg, records))
        return built
    if kind == "configure":
        cfg, record = _config(cli, facts, probe, from_record=True)
        if record is None:
            raise ValidationError("No workspace at {path}", path=cfg.workspace)
        kw = {}
        if "ports" in data:
            kw["ports"] = cfg.ports
        if "tuning" in data:
            kw["tuning"] = cfg.tuning
        if "dbfilter" in data:
            kw["dbfilter"] = data["dbfilter"] or ""
        if "list_db" in data:
            kw["list_db"] = bool(data["list_db"])
        if "image" in data:
            kw["image"] = data["image"]
        records = _records(cli, probe)
        return plan_mod.plan_configure(
            cfg,
            facts,
            record,
            nginx_index=workspace.index_nginx(probe),
            others=workspace.collect_ports(records, exclude=record.path),
            **kw,
        )
    if kind in ("nginx", "ssl"):
        cfg, _record = _config(cli, facts, probe, from_record=True)
        index = workspace.index_nginx(probe)
        if kind == "nginx":
            return plan_mod.plan_nginx(cfg, facts, nginx_index=index)
        return plan_mod.plan_ssl(
            cfg,
            facts,
            token=token if _plan_token(cfg) in ("kdbx", "env") else None,
            nginx_index=index,
        )
    if kind == "dns":
        cfg, _record = _config(cli, facts, probe, from_record=True)
        return plan_mod.plan_dns(cfg, facts)
    if kind == "service":
        action = cli.args.action
        if not action:
            raise ValidationError("The service action is required (--action)")
        if cli.args.workspace or not data:
            path = cli.args.workspace or data.get("workspace")
            if not path:
                raise ValidationError("The workspace path is required")
            record = _require_workspace(path, facts, probe)
            return plan_mod.plan_service(record, action, facts)
        cfg, _record = _config(cli, facts, probe, from_record=False)
        return plan_mod.plan_service(cfg, action, facts)
    if kind == "firewall":
        records = _records(cli, probe)
        sec = _security(cli, records, facts)
        return plan_mod.plan_firewall(
            firewall_config(cli), facts, sec, records
        )
    if kind == "fail2ban":
        records = _records(cli, probe)
        sec = _security(cli, records, facts)
        return plan_mod.plan_fail2ban(
            fail2ban_config(cli), facts, sec, records
        )
    if kind == "renew":
        record = None
        if cli.args.workspace:
            record = _require_workspace(cli.args.workspace, facts, probe)
        return plan_mod.plan_renew(
            facts,
            cert_name=cli.args.cert_name,
            dry_run=cli.args.dry_run_cert,
            record=record,
        )
    raise ValidationError("Unknown plan kind: {kind}", kind=kind)


def apply_secrets(cli: Cli, plan: plan_mod.Plan) -> Dict[str, Secret]:
    """Les secrets que `runner.apply` reçoit : le jeton Cloudflare quand
    le plan met à jour un enregistrement DNS.

    Source ini sans EL_DEPLOY_CF_TOKEN : le jeton se lit dans le .ini, avec
    sudo, au moment d'appliquer (jamais en dry-run, qui ne lance rien).
    """
    if not any(s.action == "dns.upsert" for s in plan.all_steps()):
        return {}
    token = cli.secrets.get("cloudflare")
    if token is None and not cli.runner.dry_run:
        config = plan.config or {}
        cred = certificate.CloudflareCredential.from_dict(
            config.get("cloudflare") or {}
        )
        runner = cli.runner
        token = certificate.resolve_token(
            cred,
            environ=cli.environ,
            read_file=lambda path: runner.read_file(path, sudo=True),
        )
    return {"cloudflare": token} if token else {}


# --------------------------------------------------------------------------- #
# Affichage et application
# --------------------------------------------------------------------------- #
def show_plan(cli: Cli, built: plan_mod.Plan) -> None:
    if cli.args.json:
        text, _values = built.to_json()
        cli.emit(
            {
                "type": "plan",
                "plan": json.loads(text),
                "display": built.display_lines(),
                "warnings": [w.to_dict() for w in built.warnings],
            }
        )
        return
    cli.say(Message(built.title).render())
    for line in built.display_lines():
        cli.say(line)
    for warning in built.warnings:
        cli.say("! " + warning.render())


def _printer(cli: Cli):
    def on_event(event: dict) -> None:
        if cli.args.json:
            cli.emit(event)
            return
        kind = event.get("type")
        if kind == "start":
            cli.say("-> " + str(event.get("display")))
        elif kind == "output":
            cli.say("   " + str(event.get("line")))
        elif kind == "message":
            try:
                text = Message.from_dict(event.get("message") or {}).render()
            except (KeyError, TypeError):
                text = str(event.get("message"))
            cli.say("!! " + text)
        elif kind == "end":
            if event.get("skipped"):
                cli.say("   (skipped)")
            elif event.get("rc"):
                cli.say("   FAILED (rc %s)" % event.get("rc"))

    return on_event


def _operator(cli: Cli):
    """La question qu'une étape pose à l'opérateur (`Runner.confirm`),
    lue sur stdin quand c'est un terminal ; None sinon."""
    isatty = getattr(cli.stdin, "isatty", None)
    if not (isatty and isatty()):
        return None

    def ask(message: Message) -> bool:
        cli.out.write(message.render() + " [y/N] ")
        cli.out.flush()
        answer = (cli.stdin.readline() or "").strip().lower()
        return answer in ("y", "yes", "o", "oui")

    return ask


def _confirm(cli: Cli) -> bool:
    if cli.args.yes or cli.args.dry_run:
        return True
    isatty = getattr(cli.stdin, "isatty", None)
    if not (isatty and isatty()):
        raise ValidationError("Not a terminal: pass --yes to run the plan")
    cli.out.write(Message("Run this plan? [y/N]").render() + " ")
    cli.out.flush()
    answer = (cli.stdin.readline() or "").strip().lower()
    return answer in ("y", "yes", "o", "oui")


def run_plan(cli: Cli, built: plan_mod.Plan, confirm: bool = True) -> int:
    runner = cli.runner
    if built.target != runner.target:
        raise ValidationError(
            "This plan targets {plan}, not {target}",
            plan=built.target,
            target=runner.target,
        )
    secrets = apply_secrets(cli, built)
    show_plan(cli, built)
    if confirm and not _confirm(cli):
        cli.say(Message("Cancelled").render())
        return EXIT_OK
    if (
        isinstance(runner, LocalRunner)
        and not runner.dry_run
        and runner.sudo_mode == "cached"
        and built.needs_sudo()
        and not runner.sudo_ready()
    ):
        isatty = getattr(cli.stdin, "isatty", None)
        if isatty and isatty():
            cli.call(["sudo", "-v"])
    runner.confirm = _operator(cli)
    results = runner.apply(built, secrets=secrets, on_event=_printer(cli))
    checks = {s.id: s.check for s in built.all_steps()}
    failed = [
        r
        for r in results
        if r.rc != 0 and not r.skipped and checks.get(r.step_id, True)
    ]
    return EXIT_FAILED if failed else EXIT_OK


def cmd_plan(cli: Cli) -> int:
    show_plan(cli, build_plan(cli, cli.args.kind))
    return EXIT_OK


def cmd_apply(cli: Cli) -> int:
    if cli.plan_from_file is not None:
        if cli.args.kind:
            raise ValidationError("Give either --plan or a plan kind")
        return run_plan(cli, cli.plan_from_file)
    if not cli.args.kind:
        raise ValidationError("Give either --plan or a plan kind")
    return run_plan(cli, build_plan(cli, cli.args.kind))


def cmd_service(cli: Cli) -> int:
    facts = cli.runner.facts()
    record = _require_workspace(cli.args.path, facts, cli.probe())
    built = plan_mod.plan_service(record, cli.args.action, facts)
    return run_plan(
        cli, built, confirm=cli.args.action not in ("status", "logs")
    )


def cmd_renew(cli: Cli) -> int:
    return run_plan(cli, build_plan(cli, "renew"))


def cmd_ports(cli: Cli) -> int:
    facts = cli.runner.facts()
    probe = cli.probe()
    record = _require_workspace(cli.args.path, facts, probe)
    ports = Ports(
        http=cli.args.http,
        longpolling=cli.args.longpolling,
        xmlrpcs=cli.args.xmlrpcs,
    ).validate()
    records = _records(cli, probe)
    built = plan_mod.plan_configure(
        plan_mod.config_from_record(record),
        facts,
        record,
        ports=ports,
        nginx_index=workspace.index_nginx(probe),
        others=workspace.collect_ports(records, exclude=record.path),
    )
    return run_plan(cli, built)


def _print_status(cli: Cli, name: str, facts_obj, lines, raw) -> int:
    if cli.args.json:
        cli.emit(
            {
                name: facts_obj.to_dict(),
                "lines": [m.to_dict() for m in lines],
                "raw_status": list(raw),
            }
        )
        return EXIT_OK
    for line in lines:
        cli.say(line.render())
    for line in raw:
        cli.say("    " + line)
    return EXIT_OK


def cmd_firewall(cli: Cli) -> int:
    action = cli.args.action
    if action == "status":
        _sudo_ticket(cli)
        fw = firewall.gather(cli.runner, privileged=True)
        return _print_status(
            cli, "firewall", fw, firewall.status_lines(fw), fw.raw_status
        )
    facts = cli.runner.facts()
    probe = cli.probe()
    records = _records(cli, probe)
    sec = _security(cli, records, facts)
    if action in ("plan", "apply"):
        built = plan_mod.plan_firewall(
            firewall_config(cli), facts, sec, records
        )
        if action == "plan":
            show_plan(cli, built)
            return EXIT_OK
    elif action == "remove":
        built = plan_mod.plan_firewall_remove(facts, sec)
    else:
        built = plan_mod.plan_firewall_rollback(facts, sec)
    return run_plan(cli, built)


def cmd_fail2ban(cli: Cli) -> int:
    action = cli.args.action
    if action == "status":
        _sudo_ticket(cli)
        f2b = fail2ban.gather(cli.runner, privileged=True)
        return _print_status(
            cli, "fail2ban", f2b, fail2ban.status_lines(f2b), []
        )
    facts = cli.runner.facts()
    if action == "unban":
        if not cli.args.ip:
            raise ValidationError("The IP address to unban is required")
        return run_plan(
            cli, plan_mod.plan_unban(facts, cli.args.ip, cli.args.jail)
        )
    probe = cli.probe()
    records = _records(cli, probe)
    sec = _security(cli, records, facts)
    if action == "remove":
        return run_plan(cli, plan_mod.plan_fail2ban_remove(facts, sec))
    built = plan_mod.plan_fail2ban(fail2ban_config(cli), facts, sec, records)
    if action == "plan":
        show_plan(cli, built)
        return EXIT_OK
    return run_plan(cli, built)


COMMANDS = {
    "facts": cmd_facts,
    "workspaces": cmd_workspaces,
    "workspace": cmd_workspace,
    "tags": cmd_tags,
    "tune": cmd_tune,
    "plan": cmd_plan,
    "apply": cmd_apply,
    "service": cmd_service,
    "renew": cmd_renew,
    "ports": cmd_ports,
    "firewall": cmd_firewall,
    "fail2ban": cmd_fail2ban,
}


def _exit_code(err: DeployLocalError) -> int:
    if isinstance(err, MissingDependency):
        return EXIT_MISSING
    if isinstance(err, dockerhub.DockerHubError):
        return EXIT_NETWORK
    unreachable = getattr(dns_record, "CloudflareUnreachable", None)
    if unreachable is not None and isinstance(err, unreachable):
        return EXIT_NETWORK
    return EXIT_USAGE


def main(
    argv: Optional[List[str]] = None,
    *,
    environ=None,
    stdin=None,
    stdout=None,
    stderr=None,
    runner_factory=None,
    call=subprocess.call,
) -> int:
    """Point d'entrée ; rend le code de sortie au lieu de quitter."""
    args = build_parser().parse_args(argv)
    cli = Cli(
        args,
        environ=os.environ if environ is None else environ,
        stdin=stdin or sys.stdin,
        stdout=stdout or sys.stdout,
        stderr=stderr or sys.stderr,
        runner_factory=runner_factory or default_runner,
        call=call,
    )
    try:
        cli.load_inputs()
        return COMMANDS[args.command](cli)
    except DeployLocalError as err:
        if args.json:
            cli.emit(err.to_dict())
        else:
            cli.err.write("Error: %s\n" % err.render())
        return _exit_code(err)
    except KeyboardInterrupt:
        return 130
    finally:
        cli.close()


if __name__ == "__main__":
    sys.exit(main())
