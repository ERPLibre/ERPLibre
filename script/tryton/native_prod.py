#!/usr/bin/env python3
# © 2026 TechnoLibre (http://www.technolibre.ca)
# License AGPL-3.0 or later (http://www.gnu.org/licenses/agpl)
"""Les étapes de l'installation native de PRODUCTION de Tryton.

install_native.py les joue quand --mode prod ; les étapes communes
(paquets, PostgreSQL, uv, Python, venv, paquets Tryton, Node, sao,
trytond.conf, base, démonstration, contrôle, registre) sont les siennes,
qui lisent ctx.prod pour leurs chemins et leurs droits.

Disposition d'une instance <i> (lib_tryton.prod_layout) :
- compte système tryton_<i>, sans shell ni dossier personnel créé, du même
  nom que le compte de la base ;
- code : /opt/erplibre-tryton/<i>, le venv et sao, au compte qui installe,
  lisible et non modifiable par tryton_<i> ; le Python d'uv, partagé, sous
  /opt/erplibre-tryton/.python ;
- données : /var/lib/erplibre-tryton/<i>, à tryton_<i> seul (0700) ;
- configuration : /etc/erplibre-tryton/<i>/trytond.conf, root:tryton_<i>
  en 0640 ;
- secrets.env et le témoin de la base restent dans le dossier d'état du
  compte qui installe (0600), comme en développement ;
- trois unités du système (units.render_prod_units) : gunicorn, qui sert
  l'application WSGI de trytond et sao, trytond-cron et trytond-worker,
  activées au démarrage.

trytond-admin et demo_data.py tournent sous tryton_<i>, qui seul lit
trytond.conf et écrit dans les données.
"""

import os

from script.erp_common import steps as common_steps
from script.erp_common.steps import t
from script.tryton import install_native, units

_run = common_steps.run_or_fail

# Dossier des unités du système.
SYSTEMD_DIR = "/etc/systemd/system"


def nologin():
    """Le shell de refus de la distribution."""
    for path in ("/usr/sbin/nologin", "/usr/bin/nologin", "/sbin/nologin"):
        if os.path.exists(path):
            return path
    return "/bin/false"


def step_user(ctx, runner):
    res = runner.probe(["id", "-u", ctx.user])
    if res and res[0] == 0:
        return t("already done")
    _run(
        runner,
        [
            "sudo",
            "useradd",
            "--system",
            "--user-group",
            "--no-create-home",
            "--home-dir",
            ctx.data,
            "--shell",
            nologin(),
            ctx.user,
        ],
        t("Cannot create the system account."),
    )
    return ctx.user


def step_dirs(ctx, runner):
    """Les dossiers de l'instance, à leurs propriétaires et modes.

    install -d remet propriétaire et mode sur un dossier qui existe déjà :
    l'étape se rejoue sans rien casser."""
    installer = ctx.facts["user"]
    for argv in (
        ["sudo", "install", "-d", "-o", installer, "-m", "755"]
        + [os.path.dirname(ctx.code), ctx.code],
        ["sudo", "install", "-d", "-o", ctx.user, "-g", ctx.user]
        + ["-m", "700", ctx.data],
        ["sudo", "install", "-d", "-o", "root", "-g", ctx.user]
        + ["-m", "750", ctx.etc],
    ):
        _run(runner, argv, t("Cannot create %s.") % argv[-1])
    return t("ok")


def step_permissions(ctx, runner):
    """Le code et le Python d'uv, lisibles et traversables par le compte de
    l'instance, modifiables par le seul compte qui installe.

    sao sort de son archive dans un dossier de travail en 0700, et une
    archive peut porter d'autres modes : l'étape les réaligne à chaque
    passage."""
    _run(
        runner,
        ["chmod", "-R", "u+rwX,go+rX,go-w", ctx.code, ctx.python_dir],
        t("Cannot set the permissions of %s.") % ctx.code,
    )
    return t("ok")


def unit_path(name):
    return os.path.join(SYSTEMD_DIR, name)


def step_units(ctx, runner):
    """Les trois unités du système, écrites quand elles diffèrent, activées
    au démarrage, puis démarrées ; relancées quand une étape a changé ce
    que le serveur a chargé (ctx.restart) ou qu'une unité a changé."""
    texts = units.render_prod_units(
        ctx.instance,
        ctx.user,
        ctx.venv,
        ctx.config,
        ctx.data,
        ctx.db_name,
        ctx.host,
        ctx.port,
    )
    changed = False
    for name, text in texts.items():
        path = unit_path(name)
        if common_steps.sudo_read(runner, path) == text:
            continue
        runner.write(
            path, text, mode=0o644, sudo=True, owner="root", group="root"
        )
        changed = True
    verb = "restart" if (changed or ctx.restart) else "start"
    for argv in (
        ["sudo", "systemctl", "daemon-reload"],
        ["sudo", "systemctl", "enable", *ctx.units],
        ["sudo", "systemctl", verb, *ctx.units],
    ):
        _run(
            runner,
            argv,
            t("systemctl does not answer: %s") % " ".join(argv),
        )
    return ", ".join(ctx.units)


STEPS = (
    ("Checks", install_native.step_preflight),
    ("System packages", install_native.step_packages),
    ("Database server", install_native.step_db_service),
    ("System account", step_user),
    ("Production directories", step_dirs),
    ("Database and account", install_native.step_database),
    ("uv", install_native.step_uv),
    ("Python", install_native.step_python),
    ("Virtualenv", install_native.step_venv),
    ("Tryton packages", install_native.step_python_packages),
    ("Node through nvm", install_native.step_node),
    ("sao web client", install_native.step_sao),
    ("Code permissions", step_permissions),
    ("Tryton configuration", install_native.step_config),
    ("Database initialization", install_native.step_init),
    ("Demo data", install_native.step_demo),
    ("systemd services", step_units),
    ("Check", install_native.step_check),
    ("Instance record", install_native.step_record),
)
