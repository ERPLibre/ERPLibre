#!/usr/bin/env python3
# © 2026 TechnoLibre (http://www.technolibre.ca)
# License AGPL-3.0 or later (http://www.gnu.org/licenses/agpl)
"""Les étapes de l'installation native de PRODUCTION d'ERPNext.

install_native.py les joue quand --mode prod ; les étapes communes
(paquets, MariaDB, uv, Python, Node, yarn, frappe-bench, bench, apps,
ports, Chromium, site, démonstration, contrôle, registre) sont les
siennes, qui lisent ctx.prod pour leurs chemins et le compte sous lequel
bench tourne.

Disposition d'une instance <i> (lib_erpnext.prod_layout) :
- compte système erpnext_<i>, sans shell, chez lui dans
  /var/lib/erplibre-erpnext/<i> (0700), où uv, yarn et Chromium gardent
  leurs caches ;
- bench : /opt/erplibre-erpnext/<i>/frappe-bench, à ce compte, sous qui
  chaque commande bench tourne : frappe écrit dans sites/, logs/ et
  config/ ; nginx y lit sites/assets et les fichiers publics du site, les
  dossiers privés du site et les journaux restant au compte seul ;
- outils partagés, au compte qui installe et lisibles de tous :
  /opt/erplibre-erpnext/.tools (uv, nvm et Node, yarn, frappe-bench,
  archives) et /opt/erplibre-erpnext/.python (le Python d'uv) ;
- secrets.env et le témoin du site restent dans le dossier d'état du
  compte qui installe (0600), comme en développement ;
- sept unités du système (units.render_prod_units), activées au
  démarrage : gunicorn, socketio, deux ouvriers, le planificateur et les
  deux redis du bench, qui démarrent avant le site : bench new-site les
  demande.
"""

import json
import os

from script.erp_common import prod as common_prod
from script.erp_common import steps as common_steps
from script.erp_common.steps import StepError, t, tail
from script.erpnext import install_native as base
from script.erpnext import units

_run = common_steps.run_or_fail

# Dossier des unités du système.
SYSTEMD_DIR = "/etc/systemd/system"

# Fichier que frappe écrit à la fin de « bench build », sous sites/ :
# sans lui, le bureau n'a aucune ressource à charger.
ASSETS_MANIFEST = os.path.join("assets", "assets.json")

# Programme lancé par le Python du bench depuis sites/, le site en premier
# argument : 1 si System Settings active le planificateur, 0 sinon
# (frappe.utils.scheduler.is_scheduler_disabled).
SCHEDULER_STATE = (
    "import sys\n"
    "import frappe\n"
    "frappe.init(site=sys.argv[1], sites_path='.')\n"
    "frappe.connect()\n"
    "print(int(bool(frappe.db.get_single_value("
    "'System Settings', 'enable_scheduler'))))\n"
    "frappe.destroy()\n"
)


def step_user(ctx, runner):
    return common_prod.ensure_system_user(runner, ctx.user, ctx.home)


def step_dirs(ctx, runner):
    """Les dossiers de l'instance, à leurs propriétaires et modes : la
    racine du code et les outils au compte qui installe, le dossier du
    bench et le dossier personnel au compte de l'instance.

    install -d remet propriétaire et mode sur un dossier qui existe déjà :
    l'étape se rejoue sans rien casser."""
    installer = ctx.facts["user"]
    for argv in (
        ["sudo", "install", "-d", "-o", installer, "-m", "755"]
        + [os.path.dirname(ctx.tools), ctx.tools],
        ["sudo", "install", "-d", "-o", ctx.user, "-g", ctx.user]
        + ["-m", "755", ctx.code],
        ["sudo", "install", "-d", "-o", ctx.user, "-g", ctx.user]
        + ["-m", "700", ctx.home],
    ):
        _run(runner, argv, t("Cannot create %s.") % argv[-1])
    return t("ok")


def step_permissions(ctx, runner):
    """Les outils et le Python d'uv, lisibles et traversables par le
    compte de l'instance, modifiables par le seul compte qui installe.

    Les dossiers des outils naissent en 0700 : l'étape les réaligne à
    chaque passage."""
    _run(
        runner,
        ["chmod", "-R", "u+rwX,go+rX,go-w", ctx.tools, ctx.python_dir],
        t("Cannot set the permissions of %s.") % ctx.tools,
    )
    return t("ok")


def step_redis(ctx, runner):
    """Les deux redis du bench, en unités du système, démarrés (relancés
    quand leur unité ou les ports ont changé) : bench new-site et les
    services de frappe les demandent. Quand l'un ne répond pas, l'aide
    nomme le journal de chaque unité dont le port reste libre."""
    texts = units.render_redis_units(ctx.instance, ctx.user, ctx.bench)
    common_prod.install_system_units(runner, SYSTEMD_DIR, texts, ctx.restart)
    if not runner.dry_run and not base.wait_redis(ctx):
        # redis_unit_names rend (cache, file), l'ordre d'units.REDIS_CONFS.
        ports = (ctx.ports["redis_cache"], ctx.ports["redis_queue"])
        muettes = [
            unit
            for unit, port in zip(texts, ports)
            if ctx.facts["port_free"](port)
        ] or list(texts)
        raise StepError(
            t("The redis of the bench do not answer on ports %s and %s.")
            % (ctx.ports["redis_queue"], ctx.ports["redis_cache"]),
            "\n".join(
                t("See: %s") % f"sudo journalctl -u {unit} -n 40"
                for unit in muettes
            ),
        )
    return ", ".join(texts)


def assets_stamp(ctx):
    return os.path.join(ctx.state, "assets.json")


def assets_wanted(ctx):
    """Ce que les ressources construites doivent couvrir : l'étiquette de
    chaque application du bench, frappe compris."""
    return {
        app: base.lib_erpnext.app_ref(ctx.pin, app)["tag"]
        for app in ("frappe", *ctx.apps)
    }


def step_assets(ctx, runner):
    """Les ressources JavaScript et CSS, construites en mode production
    par « bench build --production --force » : --force construit sur
    place au lieu de télécharger celles de frappe depuis GitHub, que le
    cache hors ligne ne rejoue pas. Le témoin assets.json, dans le
    dossier d'état, garde les applications et étiquettes couvertes ; une
    construction ne se refait que quand elles changent ou que sites/
    a perdu son manifeste."""
    wanted = assets_wanted(ctx)
    stamp = base.read_conf(assets_stamp(ctx))
    built = os.path.exists(os.path.join(ctx.sites, ASSETS_MANIFEST))
    if stamp == wanted and built:
        return t("already done")
    code, out = ctx.run_bench(runner, "build", "--production", "--force")
    if code:
        raise StepError(t("bench build failed."), tail(out))
    runner.write(
        assets_stamp(ctx), json.dumps(wanted, indent=2, sort_keys=True) + "\n"
    )
    ctx.restart = True
    return ", ".join(sorted(wanted))


def step_scheduler(ctx, runner):
    """Le planificateur du site, qu'un site neuf a coupé : sans lui, les
    tâches planifiées de frappe et d'erpnext ne partent jamais, même avec
    le service du planificateur actif."""
    if runner.dry_run:
        runner.run(
            ctx.as_account(
                ctx.bench_argv("--site", ctx.site, "enable-scheduler")
            )
        )
        return t("ok")
    code, out = base.site_python(ctx, runner, SCHEDULER_STATE)
    if code == 0 and out.strip().splitlines()[-1:] == ["1"]:
        return t("already done")
    code, out = ctx.run_bench(runner, "--site", ctx.site, "enable-scheduler")
    if code:
        raise StepError(t("bench enable-scheduler failed."), tail(out))
    return t("ok")


def wsgi_path(ctx):
    return os.path.join(ctx.bench, "config", units.WSGI_MODULE + ".py")


def step_units(ctx, runner):
    """Le module WSGI de gunicorn et les sept unités du système, écrits
    quand ils diffèrent, activés au démarrage ; les services de frappe
    démarrent, ou repartent quand une étape a changé ce qu'ils ont chargé
    (ctx.restart), le module ou une unité. Les redis tournent déjà
    (step_redis)."""
    direct = ctx.args.web == base.lib_erpnext.WEB_DIRECT
    text = units.render_wsgi(ctx.site, statics=direct)
    if common_steps.sudo_read(runner, wsgi_path(ctx)) != text:
        runner.write(
            wsgi_path(ctx),
            text,
            mode=0o644,
            sudo=True,
            owner="root",
            group="root",
        )
        ctx.restart = True
    texts = units.render_prod_units(
        ctx.instance,
        ctx.user,
        ctx.bench,
        os.path.join(ctx.node_bin_dir(), "node"),
        ctx.path(),
        ctx.home,
        ctx.host,
        ctx.port,
    )
    redis = set(units.redis_unit_names(ctx.instance))
    frappe = [u for u in ctx.units if u not in redis]
    common_prod.install_system_units(
        runner, SYSTEMD_DIR, texts, ctx.restart, start=frappe
    )
    ctx.restart = False
    return ", ".join(frappe)


STEPS = (
    ("Checks", base.step_preflight),
    ("System packages", base.step_packages),
    ("Database server", base.step_db_service),
    ("MariaDB for Frappe", base.step_mariadb),
    ("System account", step_user),
    ("Production directories", step_dirs),
    ("uv", base.step_uv),
    ("Python", base.step_python),
    ("Node through nvm", base.step_node),
    ("yarn", base.step_yarn),
    ("frappe-bench", base.step_bench_cli),
    ("Tool permissions", step_permissions),
    ("Bench and frappe", base.step_bench),
    ("ERPNext and apps", base.step_get_apps),
    ("Bench ports", base.step_ports),
    ("Chromium for PDF", base.step_chromium),
    ("redis services", step_redis),
    ("Site", base.step_site),
    ("Apps on the site", base.step_site_apps),
    ("Default site", base.step_default_site),
    ("Admin password", base.step_admin_password),
    ("Demo data", base.step_demo),
    ("Production assets", step_assets),
    ("Scheduler", step_scheduler),
    ("systemd services", step_units),
    ("Check", base.step_check),
    ("Instance record", base.step_record),
)
