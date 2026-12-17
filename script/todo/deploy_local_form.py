#!/usr/bin/env python3
# © 2026 TechnoLibre (http://www.technolibre.ca)
# License AGPL-3.0 or later (http://www.gnu.org/licenses/agpl)
"""Assistant Textual « tout en un » du déploiement automatique.

Un seul écran à onglets pose toutes les questions d'un déploiement — cible
et mode, image Docker ou clone git, ports, workers et queue_job, nginx,
SSL et DNS, pare-feu et fail2ban — puis montre le plan que le moteur
(`script.deploy_local`) construit à partir des réponses, avant d'exécuter
quoi que ce soit.

Le formulaire ne sonde rien et ne demande aucun mot de passe : l'appelant
(`DeployLocalMixin._deploy_local_assistant`) prépare `ctx` AVANT d'ouvrir
Textual — faits de l'hôte, workspaces découverts, étiquettes Docker Hub,
IP publique, état de sécurité de l'hôte (lu sans sudo), constructeur de
plan, exécuteur. Une invite sudo ou SSH pendant que Textual tient le
terminal le casserait.

Deux chemins d'exécution :

- le plan n'a ni étape interactive ni sudo à demander (aucune étape sudo,
  ou un sudo qui ne passe pas par le terminal) et la connexion maîtresse
  d'une cible SSH répond : il tourne DANS ce processus, dans un fil
  de travail Textual, étape après étape, et l'écran de progression en
  affiche les événements. Le formulaire rend `("done", cfg)` ;
- sinon le formulaire rend `("terminal", cfg)` : l'appelant lance
  `sudo -v` et `runner.apply` dans le vrai terminal, seul capable de
  répondre à une invite sudo, à `ssh -t` ou à `make install`.

Une vue d'ensemble reste visible à côté des onglets (en bandeau sous
NARROW_WIDTH colonnes) : la liste de contrôle de `probe.assess`, recalculée
à chaque saisie sur les sondes de `ctx["report"]`, donne à chaque section
son état (✅ complet, 📝 à remplir, 🔶 avertissement, ❌ bloquant) et ce qui
reste à faire. Tant qu'un ❌ subsiste, le plan n'est pas construit. Un
onglet « Sondes » montre le rapport brut. « Relancer les sondes » et
« Changer de cible » ferment Textual et rendent les seules réponses
modifiées : le terminal refait la sonde ou la cible, puis rouvre
l'assistant, qui les remet par-dessus les valeurs recalculées.

Les secrets ne passent que par des `Secret` : le mot de passe maître tapé
dans un champ masqué en devient un dès la lecture du formulaire, le jeton
Cloudflare n'est résolu (`ctx["resolve_secrets"]`) qu'au lancement, et
chaque ligne du plan affiché passe par `redact`.

La logique (lecture des champs, configuration, réglage des workers, choix
du chemin d'exécution) est faite de fonctions pures, vérifiables sans
terminal ; la classe Textual ne fait que lire les widgets et afficher.
"""

import inspect
import json
import os
import posixpath
import re
import time

from script.deploy_local import (
    certificate,
    dockerhub,
    fail2ban,
    firewall,
    tuning,
)
from script.deploy_local import plan as dl_plan
from script.deploy_local.common import (
    DEFAULT_GIT_URL,
    DEFAULT_ODOO_VERSION,
    DeployLocalError,
    Message,
    Ports,
    Secret,
    ValidationError,
    is_wildcard,
    json_safe,
    redact,
    slug,
    strip_registry,
)
from script.deploy_local.workspace import collect_ports
from script.todo.deploy_form_lib import CSS_BASE, FREE, fmt_dur, parse_ram, t

# Les choix des groupes de boutons radio, dans l'ordre de leurs boutons.
MODES = ("docker", "git")
CONFIG_METHODS = ("compose", "conf")
RUN_MODES = ("systemd", "foreground")
CF_SOURCES = certificate.CRED_SOURCES

# Les modes SSL dans l'ordre du menu : le joker (DNS Cloudflare) d'abord,
# comme dans le menu click.
SSL_CHOICES = (
    ("none", "No certificate (HTTP only)"),
    ("certbot_dns", "certbot DNS Cloudflare (wildcard)"),
    ("certbot_nginx", "certbot nginx (HTTP-01)"),
    ("existing", "Existing certificate"),
    ("selfsigned", "Self-signed certificate"),
    ("internal_ca", "Internal certificate authority"),
)

# Le filtre de bases qu'un joker appelle : une base par sous-domaine.
WILDCARD_DBFILTER = "^%d$"

# Écart entre deux paires de ports proposées quand 8069/8072 sont pris :
# les deux ports d'un workspace avancent ensemble et restent lisibles.
PORT_STEP = 10
PORT_TRIES = 200

# Les onglets ; Précédent/Suivant suivent cet ordre, sans l'onglet des
# sondes, qui se consulte et ne se remplit pas.
TABS = (
    "tab_target",
    "tab_docker",
    "tab_git",
    "tab_ports",
    "tab_workers",
    "tab_web",
    "tab_ssl",
    "tab_security",
    "tab_plan",
    "tab_probes",
)

FREE_KEYS = tuning.OPTION_KEYS

# Réponses jamais gardées d'un tour de l'assistant au suivant : le mot de
# passe maître ne survit pas à la fermeture de Textual.
KEPT_EXCLUDED = ("admin_passwd", "cf_token")
# Réponses qui décrivent l'hôte visé : gardées seulement si la cible n'a
# pas changé, sinon recalculées depuis les faits de la nouvelle cible.
TARGET_BOUND_KEYS = ("q_cpu", "q_ram", "dns_ipv4", "dns_ipv6", "install_os")
# L'onglet de chaque section de la vue d'ensemble ; None pour le mode, qui
# vit dans l'onglet Docker ou git selon le mode choisi.
OVERVIEW_TABS = {
    "target": "tab_target",
    "mode": None,
    "branch": "tab_git",
    "ports": "tab_ports",
    "workers": "tab_workers",
    "web": "tab_web",
    "ssl_dns": "tab_ssl",
    "security": "tab_security",
    "plan": "tab_plan",
}
# Clés de widget qui ne se gardent pas telles quelles : la branche se
# garde sous "git_branch", résolue.
BRANCH_WIDGET_KEYS = ("git_branch_choice", "git_branch_free")
# En dessous de cette largeur, la vue d'ensemble devient un bandeau au-dessus
# des onglets, qui gardent toute la largeur.
NARROW_WIDTH = 120
# Les Select et groupes radio dont la valeur doit être l'une des options.
RADIO_KEYS = {
    "mode": MODES,
    "config_method": CONFIG_METHODS,
    "run_mode": RUN_MODES,
    "cf_source": CF_SOURCES,
}


# --------------------------------------------------------------------------- #
# Logique pure
# --------------------------------------------------------------------------- #
def tr(key, **params) -> str:
    """La clé traduite puis remplie ; un champ manquant rend la clé brute."""
    return Message(key, params).render(t)


def target_text(target) -> str:
    """La cible telle que l'utilisateur la lit : « this machine » pour la
    valeur « local » du moteur (ou une cible absente), sinon
    « ssh:user@hôte » tel quel."""
    target = target or "local"
    return tr("this machine") if target == "local" else target


def _probe():
    """Le module des sondes, importé à l'appel : le formulaire se charge
    sans lui, et un test le remplace par `mock.patch.object`."""
    from script.deploy_local import probe

    return probe


def odoo_versions(root=dl_plan.ENGINE_ROOT):
    """Les versions d'Odoo que le dépôt supporte, de la plus récente à la
    plus ancienne, lues dans les clés de conf/supported_version_erplibre.json
    (« odoo18.0_python3.12.16 »). Le défaut seul si le fichier manque."""
    path = os.path.join(root, "conf", "supported_version_erplibre.json")
    try:
        with open(path, encoding="utf-8") as handle:
            keys = list(json.load(handle))
    except (OSError, ValueError, TypeError):
        return [DEFAULT_ODOO_VERSION]
    found = []
    for key in keys:
        match = re.match(r"^odoo(\d+\.\d+)_", str(key))
        if match and match.group(1) not in found:
            found.append(match.group(1))
    found.sort(key=lambda v: tuple(int(p) for p in v.split(".")), reverse=True)
    return found or [DEFAULT_ODOO_VERSION]


def expand_home(path: str, home: str) -> str:
    """« ~ » et « ~/x » développés avec le HOME de la cible, s'il est connu."""
    path = (path or "").strip()
    if home and (path == "~" or path.startswith("~/")):
        return home.rstrip("/") + path[1:]
    return path


def default_workspace(home: str, records) -> str:
    """« ~/erplibre_<n> », le premier n qu'aucun workspace découvert ne
    porte déjà."""
    taken = {posixpath.normpath(r.path) for r in records or []}
    number = 1
    while (
        posixpath.normpath(expand_home("~/erplibre_%d" % number, home))
        in taken
    ):
        number += 1
    return "~/erplibre_%d" % number


def is_local_target(ctx) -> bool:
    return (ctx.get("target") or "local") == "local"


def checkout_root_of(v, ctx):
    """Le checkout ERPLibre d'où construire l'image : celui du moteur en
    local (`ctx["checkout_root"]`) ; sur SSH, le champ « Checkout sur
    l'hôte », « ~ » développé par le HOME de l'hôte, None s'il est vide.
    Un chemin relatif passe tel quel : le plan le refuse."""
    if is_local_target(ctx):
        return ctx.get("checkout_root") or None
    home = getattr(ctx.get("facts"), "home", "") or ""
    return expand_home(str(v.get("checkout_root") or ""), home) or None


def free_ports(facts, others, own=None) -> Ports:
    """La première paire http/longpolling sans conflit, à partir de
    8069/8072 et par pas de PORT_STEP. La paire par défaut si aucune."""
    base = Ports(xmlrpcs=None)
    for index in range(PORT_TRIES):
        candidate = Ports(
            http=base.http + index * PORT_STEP,
            longpolling=base.longpolling + index * PORT_STEP,
            xmlrpcs=None,
        )
        if candidate.longpolling > 65535:
            break
        if not dl_plan.check_ports(candidate, facts, others, own):
            return candidate
    return base


def own_ports(record):
    """Les ports actuels du workspace prérempli : ils ne se signalent pas
    comme un conflit avec lui-même."""
    if record is None:
        return None
    values = dict(getattr(record, "ports", None) or {})
    try:
        return Ports.from_dict({"xmlrpcs": None, **values})
    except (TypeError, ValueError):
        return None


def tag_label(tag, arch_ok) -> str:
    """« nom  date  taille », suivi de « autre arch » quand l'image ne
    convient pas à l'architecture de la cible."""
    parts = [tag.name]
    if tag.last_updated:
        parts.append(str(tag.last_updated)[:10])
    if tag.size:
        parts.append(tuning.format_size(tag.size))
    if arch_ok is False:
        parts.append(tr("other arch"))
    return "  ".join(parts)


def image_choices(tags, odoo_version: str, default_image):
    """Les choix de la liste d'images : l'image par défaut du checkout si
    son étiquette convient à cette version d'Odoo, puis chaque étiquette de
    cette version (ou sans version, une étiquette de version seule), dans
    l'ordre reçu, puis la saisie libre."""
    choices = []
    seen = set()
    if default_image and dockerhub.image_matches(default_image, odoo_version):
        choices.append(
            (
                tr(
                    "Default image: {image}",
                    image=strip_registry(default_image),
                ),
                default_image,
            )
        )
        seen.add(default_image)
    for tag, arch_ok in tags or []:
        parsed = tag.parsed() or {}
        odoo = parsed.get("odoo")
        if odoo and odoo != odoo_version:
            continue
        ref = dockerhub.image_ref(tag.name)
        if ref in seen:
            continue
        seen.add(ref)
        choices.append((tag_label(tag, arch_ok), ref))
    choices.append((tr("Free input…"), FREE))
    return choices


def dl_default_image(default_image, odoo_version):
    """L'image par défaut du checkout si elle convient à `odoo_version`,
    sinon None : la liste d'images ne la propose pas non plus."""
    if default_image and dockerhub.image_matches(default_image, odoo_version):
        return default_image
    return None


def parse_domains(text: str):
    """« a.example.test, *.example.test » → liste, en minuscules, sans
    doublon ; virgules et espaces séparent."""
    out = []
    for item in re.split(r"[,\s]+", text or ""):
        item = item.strip().lower().rstrip(".")
        if item and item not in out:
            out.append(item)
    return out


def _int_field(raw, key, **params) -> int:
    try:
        return int(str(raw).strip())
    except (TypeError, ValueError):
        raise ValidationError(key, **params) from None


def ports_from_form(v) -> Ports:
    """Les ports saisis ; xmlrpcs seulement sous « avancé » et non vide."""
    values = {}
    for role in ("http", "longpolling"):
        values[role] = _int_field(
            v.get(role),
            "Invalid port for {role}: {port}",
            role=role,
            port=v.get(role),
        )
    xmlrpcs = str(v.get("xmlrpcs") or "").strip()
    if v.get("advanced_ports") and xmlrpcs:
        values["xmlrpcs"] = _int_field(
            xmlrpcs,
            "Invalid port for {role}: {port}",
            role="xmlrpcs",
            port=xmlrpcs,
        )
    else:
        values["xmlrpcs"] = None
    return Ports(**values).validate()


def _ratio(value) -> object:
    """« 0.2 », « 0,2 » ou « 20% » → 0.2 ; le texte brut sinon, que
    Questionnaire.validate refuse avec son propre message."""
    text = str(value or "").strip().replace(",", ".")
    try:
        if text.endswith("%"):
            return float(text[:-1]) / 100
        return float(text)
    except ValueError:
        return text


def questionnaire_from_form(v, odoo_version: str) -> tuning.Questionnaire:
    ram = parse_ram(v.get("q_ram"))
    return tuning.Questionnaire(
        concurrent_users=v.get("q_users"),
        cpu_count=v.get("q_cpu"),
        ram_mb=ram or v.get("q_ram"),
        db_on_same_host=bool(v.get("q_db_same")),
        other_instances=v.get("q_others") or 0,
        heavy_ratio=_ratio(v.get("q_heavy")),
        long_requests=bool(v.get("q_long")),
        queue_job=bool(v.get("queue_job")),
        odoo_version=odoo_version,
    ).validate()


def tuning_from_form(v, odoo_version: str) -> tuning.Tuning:
    """Le Tuning des réponses : questionnaire calculé par `tuning.compute`,
    ou saisie libre vérifiée par `tuning.validate_free`. Les canaux de
    queue_job saisis remplacent ceux du calcul ; vides, le calcul reste."""
    channels = str(v.get("qj_channels") or "").strip()
    if v.get("free_tuning"):
        queue_job = None
        if v.get("queue_job"):
            queue_job = tuning.QueueJobSettings(
                enabled=True, channels=channels or "root:1"
            )
        values = {key: v.get("free_" + key) for key in FREE_KEYS}
        return tuning.validate_free(
            values, odoo_version=odoo_version, queue_job=queue_job
        )
    result = tuning.compute(questionnaire_from_form(v, odoo_version))
    if result.queue_job is not None and channels:
        result.queue_job = tuning.QueueJobSettings(
            enabled=True, channels=channels
        ).validate()
    return result


def free_values(tun: tuning.Tuning):
    """Les sept champs de la saisie libre, préremplis d'un Tuning ; les
    tailles en Mio (« 1024M »), que `parse_size` relit."""
    values = {}
    for key in FREE_KEYS:
        value = int(getattr(tun, key))
        if key in tuning.SIZE_KEYS:
            values[key] = "%dM" % (value // tuning.MIB)
        else:
            values[key] = str(value)
    return values


def tuning_lines(tun: tuning.Tuning):
    """Le panneau du réglage calculé : valeurs puis notes traduites."""
    lines = [
        "workers = %d · max_cron_threads = %d"
        % (tun.workers, tun.max_cron_threads),
        "limit_memory_soft = %s · limit_memory_hard = %s"
        % (
            tuning.format_size(tun.limit_memory_soft),
            tuning.format_size(tun.limit_memory_hard),
        ),
        "limit_time_cpu = %d · limit_time_real = %d · limit_request = %d"
        % (tun.limit_time_cpu, tun.limit_time_real, tun.limit_request),
    ]
    if tun.queue_job_enabled:
        lines.append(
            tr(
                "queue_job: channels {channels}",
                channels=tun.queue_job.channels,
            )
        )
    else:
        lines.append(tr("queue_job: disabled"))
    lines.extend("• " + note.render(t) for note in tun.notes)
    return lines


def needs_cloudflare(v) -> bool:
    return bool(v.get("nginx")) and (
        v.get("ssl_mode") == "certbot_dns" or bool(v.get("dns_record"))
    )


# --------------------------------------------------------------------------- #
# Sécurité : pare-feu et fail2ban
# --------------------------------------------------------------------------- #
# Les réglages numériques de fail2ban que l'onglet Sécurité montre ; les
# autres (recidive_findtime, recidive_maxretry) gardent leur défaut.
F2B_NUMBERS = ("maxretry", "findtime", "bantime", "recidive_bantime")


def parse_addresses(text: str):
    """« 203.0.113.0/24, 192.0.2.10 » → liste sans doublon ; virgules et
    espaces séparent. La validation (check_cidr) vient après."""
    out = []
    for item in re.split(r"[,\s]+", text or ""):
        item = item.strip()
        if item and item not in out:
            out.append(item)
    return out


def guard_mode_of(ctx) -> str:
    """Le mode de la garde SSH (`firewall.guard_mode`) de cette cible.

    Sans état de sécurité, seule la cible compte : « ssh » pour une cible
    SSH, « none » sinon (le client SSH de la session locale est inconnu).
    """
    facts = ctx.get("facts")
    target = getattr(facts, "target", None) or "local"
    security = ctx.get("security")
    if security is None:
        return "ssh" if target.startswith("ssh:") else "none"
    return firewall.guard_mode(target, security.firewall)


def default_guard_minutes(ctx) -> int:
    """Le délai que `firewall.guard_delay` choisirait : 5 minutes, 10
    quand sudo demande un mot de passe à chaque étape SSH."""
    return firewall.guard_delay(
        firewall.FirewallConfig(), ctx.get("facts"), guard_mode_of(ctx)
    )


def backend_choices(ctx):
    """Les choix de l'outil de pare-feu, (libellé, valeur) : « auto »
    d'abord, qui nomme l'outil que la détection a retenu, puis chacun."""
    security = ctx.get("security")
    backend = getattr(security, "backend", None)
    if backend:
        auto = tr("Automatic: {backend}", backend=backend)
    else:
        auto = tr("Automatic detection")
    return [(auto, "auto")] + [(name, name) for name in firewall.BACKENDS]


def ssh_note_lines(ctx):
    """Les ports SSH que le pare-feu garde ouverts, puis ce que la garde
    fera sur cette cible. Rien sans état de sécurité."""
    security = ctx.get("security")
    if security is None:
        return []
    ports, _notes = firewall.ssh_ports(security.firewall)
    lines = [
        tr("SSH port(s): {ports}", ports=", ".join(str(p) for p in ports))
    ]
    mode = guard_mode_of(ctx)
    if mode == "ssh":
        lines.append(
            tr(
                "A rollback is armed and a new SSH connection confirms the"
                " access"
            )
        )
    elif mode == "prompt":
        lines.append(tr("You will confirm the access from a new SSH session"))
    return lines


def security_values(ctx, nginx: bool):
    """Les réponses de départ de l'onglet Sécurité : pare-feu et fail2ban
    désactivés. La liste SSH est préremplie de l'adresse du client SSH qui
    pilote, celle qu'une restriction ne doit pas exclure."""
    security = ctx.get("security")
    facts = ctx.get("facts")
    client = None
    if security is not None:
        client = firewall.operator_ip(security.firewall)
    defaults = fail2ban.Fail2banConfig()
    values = {
        "fw": False,
        "fw_backend": "auto",
        "fw_close_odoo": True,
        "fw_ssh_restrict": False,
        "fw_ssh_allow": client or "",
        "fw_guard_minutes": str(default_guard_minutes(ctx)),
        "f2b": False,
        "f2b_sshd": defaults.sshd,
        "f2b_odoo": defaults.odoo,
        "f2b_nginx": bool(nginx)
        or bool(getattr(facts, "nginx_version", None)),
        "f2b_recidive": defaults.recidive,
        "f2b_ignore": "",
        "f2b_behind_cdn": False,
    }
    for name in F2B_NUMBERS:
        values["f2b_" + name] = str(getattr(defaults, name))
    return values


def firewall_from_form(v, ctx):
    """Le FirewallConfig des réponses, validé ; None quand la case est
    décochée (le pare-feu n'est pas touché).

    Une restriction SSH sans adresse est refusée : une liste vide
    ouvrirait SSH à tous, le contraire de ce que la case demande. Le délai
    de la garde ne compte que là où une garde s'applique.
    """
    if not v.get("fw"):
        return None
    allow = []
    if v.get("fw_ssh_restrict"):
        allow = parse_addresses(v.get("fw_ssh_allow"))
        if not allow:
            raise ValidationError("Restrict SSH: type at least one address")
    minutes = None
    raw = str(v.get("fw_guard_minutes") or "").strip()
    if raw and guard_mode_of(ctx) != "none":
        minutes = _int_field(
            raw, "Invalid guard delay: {value} minutes (2 to 60)", value=raw
        )
    return firewall.FirewallConfig(
        backend=v.get("fw_backend") or "auto",
        ssh_allow=allow,
        close_odoo_ports=bool(v.get("fw_close_odoo", True)),
        guard_minutes=minutes,
    ).validate()


def fail2ban_from_form(v):
    """Le Fail2banConfig des réponses, validé ; None quand la case est
    décochée. Un nombre vide reprend son défaut ; illisible ou hors bornes,
    il lève la ValidationError de `Fail2banConfig.validate`."""
    if not v.get("f2b"):
        return None
    numbers = {}
    for name in F2B_NUMBERS:
        raw = str(v.get("f2b_" + name) or "").strip()
        if not raw:
            numbers[name] = fail2ban.DEFAULTS[name]
            continue
        numbers[name] = _int_field(
            raw,
            "Invalid fail2ban setting {name}: {value}",
            name=name,
            value=raw,
        )
    return fail2ban.Fail2banConfig(
        sshd=bool(v.get("f2b_sshd")),
        odoo=bool(v.get("f2b_odoo")),
        nginx=bool(v.get("f2b_nginx")),
        recidive=bool(v.get("f2b_recidive")),
        ignore_ips=parse_addresses(v.get("f2b_ignore")),
        behind_cdn=bool(v.get("f2b_behind_cdn")),
        **numbers,
    ).validate()


def _exposures(cfg, records, facts):
    """Les workspaces vus par le pare-feu, choisis par la fonction même du
    plan (`plan._security_items`) : chaque enregistrement docker ou git
    GÉRÉ, la config déployée `cfg` à la place de celui de même chemin (ou
    ajoutée à la fin). Un clone de travail (`managed=False`) n'y entre
    pas : l'aperçu ne l'avertit pas d'un port que le plan n'ouvre pas."""
    return [
        firewall.WorkspaceExposure.from_record(record, facts)
        if record is not None
        else firewall.WorkspaceExposure.from_config(conf, facts)
        for record, conf in dl_plan._security_items(records, cfg)
    ]


def _ports_closed(target, fw, ruleset) -> bool:
    """Les ports Odoo de `target` sont-ils injoignables sans nginx ? La
    décision du plan, `plan.odoo_ports_closed`."""
    return dl_plan.odoo_ports_closed(target, fw, ruleset)


def security_messages(v, ctx):
    """(erreurs, avertissements) de l'onglet Sécurité, en Message.

    Calculés sur l'état de sécurité de `ctx` et les réponses du moment :
    les avertissements de `firewall.build_rules` (publication directe d'un
    conteneur, ports fermés par le refus par défaut…) et la source de
    journal de la prison Odoo du workspace déployé
    (`fail2ban.odoo_source` : journal du conteneur, logfile du premier
    plan, prison sautée et pourquoi). Un état lu sans sudo ajoute que le
    plan le relira. Rien quand les deux cases sont décochées.
    """
    security = ctx.get("security")
    if security is None or not (v.get("fw") or v.get("f2b")):
        return [], []
    facts = ctx.get("facts")
    fw = security.firewall
    errors, warnings = [], []
    if v.get("fw") and fw.privileged is not True:
        warnings.append(
            Message(
                "The firewall plan needs sudo: the host state is read again"
                " when the plan is built"
            )
        )
    try:
        cfg = config_from_form(v, ctx).normalized(facts)
    except DeployLocalError as err:
        return [Message(err.key, err.params)], warnings
    ruleset = None
    if cfg.firewall is not None:
        try:
            backend, notes = firewall.detect_backend(
                fw, facts, cfg.firewall.backend
            )
            ssh, more = firewall.ssh_ports(fw, cfg.firewall.ssh_ports or None)
            ruleset, rules_notes = firewall.build_rules(
                cfg.firewall,
                fw,
                backend,
                _exposures(cfg, ctx.get("records"), facts),
                ssh,
            )
            warnings += notes + more + rules_notes
        except DeployLocalError as err:
            errors.append(Message(err.key, err.params))
    if cfg.fail2ban is not None and cfg.fail2ban.odoo:
        target = fail2ban.OdooTarget.from_config(cfg, facts)
        target.ports_closed = _ports_closed(target, fw, ruleset)
        source = fail2ban.odoo_source(cfg.fail2ban, target, security.fail2ban)
        warnings += source.warnings
    unique = []
    for message in warnings:
        if message not in unique:
            unique.append(message)
    return errors, unique


def nginx_install_note(v, ctx) -> str:
    """La ligne de l'onglet Web sous « Install nginx » : comment le plan
    installe nginx, ou ce qui l'en empêche. Vide quand le vhost n'est pas
    demandé ou que nginx n'est pas sondé absent
    (`certificate.nginx_missing`)."""
    facts = ctx.get("facts")
    if not v.get("nginx") or not certificate.nginx_missing(facts):
        return ""
    if not v.get("install_nginx", True):
        return tr(
            "nginx is not installed on the host: enable Install nginx"
            " in the Web tab"
        )
    manager = firewall.package_manager(facts)
    if manager is None:
        return tr(
            "{tool} is missing and no known package manager can install"
            " it: install it on the host, then re-run probes",
            tool="nginx",
        )
    return tr(
        "The plan installs nginx with {manager} before writing the vhost",
        manager=manager,
    )


def install_os_start(ctx) -> bool:
    """La case « make install_os » au départ : `probe.install_os_default`
    sur la valeur host.build du rapport `ctx["report"]`. Cochée quand un
    outil de compilation est sondé absent ou que rien n'est sondé,
    décochée quand tous sont présents."""
    report = ctx.get("report")
    build = report.value("host.build") if report is not None else None
    return _probe().install_os_default(build)


def build_install_note(v, ctx) -> str:
    """La ligne de l'onglet Git clone sous « make install_os » : les
    outils de compilation sondés absents que le plan pose, ou qu'il
    faudrait poser. Vide sans installation, hors du mode git, ou quand
    aucun outil n'est sondé absent."""
    if v.get("mode") != "git" or not v.get("install", True):
        return ""
    report = ctx.get("report")
    build = report.value("host.build") if report is not None else None
    missing = _probe().missing_build_tools(build)
    if not missing:
        return ""
    tools = ", ".join(missing)
    if v.get("install_os"):
        return tr(
            "{tools} will be installed by the plan (make install_os)",
            tools=tools,
        )
    return tr(
        "The install compiles, and needs {tools}: enable Install the"
        " system build dependencies in the Git clone tab",
        tools=tools,
    )


def certbot_install_note(v, ctx) -> str:
    """La ligne de l'onglet SSL : certbot ou le greffon du mode choisi
    que le plan installe (`certificate.certbot_install`), ou ce qui l'en
    empêche. Vide quand rien ne manque."""
    plugin = certificate.SSL_PLUGINS.get(v.get("ssl_mode") or "none")
    facts = ctx.get("facts")
    if not v.get("nginx") or plugin is None:
        return ""
    missing = certificate.certbot_missing(facts, (plugin,))
    if not missing:
        return ""
    try:
        argvs, _packages = certificate.certbot_install(facts, (plugin,))
    except DeployLocalError:
        return tr(
            "{tool} is missing and no known package manager can install"
            " it: install it on the host, then re-run probes",
            tool=" ".join(
                p if p == "certbot" else "certbot-" + p for p in missing
            ),
        )
    if not argvs:
        return ""
    if "certbot" in missing:
        return tr(
            "certbot and its {plugin} plugin will be installed by the plan",
            plugin=plugin,
        )
    return tr(
        "The certbot {plugin} plugin will be installed by the plan",
        plugin=plugin,
    )


def security_install_notes(v, ctx):
    """(note du pare-feu, note de fail2ban) de l'onglet Sécurité : l'outil
    que le plan installe et active, case cochée, ou que la case
    installerait, case décochée. L'outil du pare-feu est celui que
    `firewall.detect_backend` retient pour le choix du moment ; une
    détection qui échoue ne donne aucune note (l'erreur est celle de
    `security_messages`). Rien sans état de sécurité."""
    security = ctx.get("security")
    if security is None:
        return "", ""
    facts = ctx.get("facts")
    fw = security.firewall
    fw_note = ""
    try:
        backend, _notes = firewall.detect_backend(
            fw, facts, v.get("fw_backend") or "auto"
        )
    except DeployLocalError:
        backend = None
    if backend is not None and not firewall.installed(fw, backend):
        fw_note = (
            tr(
                "{backend} will be installed and enabled by the plan",
                backend=backend,
            )
            if v.get("fw")
            else tr(
                "{backend} is not installed: tick the box to install and"
                " enable it",
                backend=backend,
            )
        )
    elif backend is not None and v.get("fw") and security.active is False:
        fw_note = tr("{backend} will be enabled by the plan", backend=backend)
    f2b = security.fail2ban
    f2b_note = ""
    if not getattr(f2b, "installed", False):
        if firewall.package_manager(facts) is None:
            f2b_note = tr(
                "{tool} is missing and no known package manager can install"
                " it: install it on the host, then re-run probes",
                tool="fail2ban",
            )
        elif v.get("f2b"):
            f2b_note = tr("fail2ban will be installed and enabled by the plan")
        else:
            f2b_note = tr(
                "fail2ban is not installed: tick the box to install and"
                " enable it"
            )
    elif v.get("f2b") and getattr(f2b, "running", None) is False:
        f2b_note = tr("fail2ban will be enabled by the plan")
    return fw_note, f2b_note


def config_from_form(v, ctx) -> dl_plan.DeployConfig:
    """La DeployConfig des réponses `v` (valeurs brutes des widgets).

    Lève ValidationError sur une saisie illisible (port, nombre) ; le reste
    est vérifié par `DeployConfig.validate` quand le plan se construit. Le
    mot de passe maître devient un `Secret` ici, et nulle part ailleurs il
    n'existe en clair hors de son champ masqué. Sans nginx, ni certificat
    ni enregistrement DNS : le plan web n'a rien à servir. `firewall` et
    `fail2ban` ne sont posés que si leur case est cochée : None laisse
    l'outil de l'hôte tel quel.
    """
    mode = v.get("mode") or "docker"
    version = v.get("odoo_version") or DEFAULT_ODOO_VERSION
    cfg = dl_plan.DeployConfig(
        workspace=str(v.get("workspace") or "").strip(),
        mode=mode,
        odoo_version=version,
    )
    _keep_record_settings(cfg, ctx.get("record"))
    if mode == "docker":
        cfg.build_local = bool(v.get("build_local"))
        if not cfg.build_local:
            choice = v.get("image_choice")
            image = (
                str(v.get("image_free") or "").strip()
                if choice in (FREE, None)
                else choice
            )
            cfg.image = image or None
        cfg.config_method = v.get("config_method") or "compose"
        cfg.checkout_root = checkout_root_of(v, ctx)
    else:
        cfg.git_url = str(v.get("git_url") or "").strip() or DEFAULT_GIT_URL
        cfg.git_branch = str(v.get("git_branch") or "").strip() or None
        cfg.run_mode = v.get("run_mode") or "systemd"
        cfg.service_name = str(v.get("service_name") or "").strip() or None
        cfg.install = bool(v.get("install", True))
        cfg.install_os = cfg.install and bool(v.get("install_os"))
    cfg.db_name = str(v.get("db_name") or "").strip() or None
    cfg.ports = ports_from_form(v)
    cfg.tuning = tuning_from_form(v, version)
    cfg.dbfilter = str(v.get("dbfilter") or "").strip() or None
    cfg.list_db = bool(v.get("list_db"))
    password = v.get("admin_passwd") or ""
    if cfg.list_db and password:
        cfg.admin_passwd = Secret(password, label="admin_passwd")
    cfg.firewall = firewall_from_form(v, ctx)
    cfg.fail2ban = fail2ban_from_form(v)
    cfg.nginx = bool(v.get("nginx"))
    cfg.install_nginx = bool(v.get("install_nginx", True))
    record = ctx.get("record")
    if record is not None and cfg.nginx != bool(
        getattr(record, "nginx", None)
    ):
        cfg.bind = None
    if not cfg.nginx:
        return cfg
    cfg.domains = parse_domains(v.get("domains"))
    cfg.ssl_mode = v.get("ssl_mode") or "none"
    cfg.cert_email = str(v.get("cert_email") or "").strip() or None
    cfg.cert_staging = bool(v.get("cert_staging"))
    if cfg.ssl_mode == "existing":
        cfg.cert_path = str(v.get("cert_path") or "").strip() or None
        cfg.key_path = str(v.get("key_path") or "").strip() or None
    propagation = str(v.get("propagation") or "").strip()
    if propagation:
        cfg.dns_propagation_seconds = _int_field(
            propagation,
            "Invalid propagation delay: {value}",
            value=propagation,
        )
    cfg.dns_record = bool(v.get("dns_record"))
    if cfg.dns_record:
        cfg.dns_ipv4 = str(v.get("dns_ipv4") or "").strip() or None
        cfg.dns_ipv6 = str(v.get("dns_ipv6") or "").strip().lower() or None
        cfg.dns_proxied = bool(v.get("dns_proxied"))
    if needs_cloudflare(v):
        defaults = certificate.CloudflareCredential()
        cfg.cloudflare = certificate.CloudflareCredential(
            source=v.get("cf_source") or "ini",
            ini_path=str(v.get("cf_ini") or "").strip() or defaults.ini_path,
            kdbx_entry=str(v.get("cf_kdbx") or "").strip()
            or defaults.kdbx_entry,
            env_var=str(v.get("cf_env") or "").strip() or defaults.env_var,
        )
        token = str(v.get("cf_token") or "").strip()
        if cfg.cloudflare.source == "ini" and token:
            cfg.cloudflare_token = Secret(token, label="cloudflare")
    return cfg


# Les choix d'un workspace Docker que l'assistant ne montre pas : repris
# du workspace reconfiguré, sans quoi le redéploiement les remettrait à
# leur défaut (image de la base sur un volume existant, extras pip…).
RECORD_FIELDS = (
    "compose_project",
    "db_image",
    "pip_extra_odoo",
    "pip_extra_erplibre",
    "init_cmd",
    "mount_addons",
)


def _keep_record_settings(cfg, record) -> None:
    """Copie dans `cfg` les RECORD_FIELDS du workspace `record` quand la
    réponse vise ce même workspace Docker. `bind` suit aussi, tant que la
    présence de nginx ne change pas : sinon `normalized` le recalcule."""
    if record is None or cfg.mode != "docker":
        return
    if getattr(record, "mode", None) != "docker":
        return
    if str(getattr(record, "path", "")).rstrip("/") != cfg.workspace.rstrip(
        "/"
    ):
        return
    try:
        old = dl_plan.config_from_record(record)
    except DeployLocalError:
        return
    for name in RECORD_FIELDS:
        setattr(cfg, name, getattr(old, name))
    cfg.bind = old.bind


def _computed_values(ctx):
    """Les réponses calculées de `ctx` seul : celles du workspace prérempli
    (`ctx["record"]`, via `plan.config_from_record`) ou les défauts d'un
    nouveau workspace sur cette cible. Aucune réponse gardée n'y entre.

    La source du jeton Cloudflare part de `ctx["cloudflare"]` (cf_source,
    cf_ini, cf_kdbx, cf_env), celle que les sondes ont prise ; chaque
    valeur absente prend le défaut du moteur."""
    cf = ctx.get("cloudflare") or {}
    facts = ctx.get("facts")
    records = list(ctx.get("records") or [])
    record = ctx.get("record")
    home = getattr(facts, "home", "") or ""
    cfg = None
    if record is not None:
        try:
            cfg = dl_plan.config_from_record(record)
        except DeployLocalError:
            cfg = None
    others = collect_ports(
        records, exclude=record.path if record is not None else None
    )
    if cfg is None:
        cfg = dl_plan.DeployConfig(
            workspace=default_workspace(home, records),
            odoo_version=ctx.get("odoo_version") or DEFAULT_ODOO_VERSION,
            ports=free_ports(facts, others),
        )
    others_count = len(
        [r for r in records if record is None or r is not record]
    )
    v = {
        "workspace": cfg.workspace,
        "mode": cfg.mode,
        "odoo_version": cfg.odoo_version,
        "image_choice": cfg.image
        or dl_default_image(ctx.get("default_image"), cfg.odoo_version)
        or FREE,
        "image_free": "",
        "build_local": cfg.build_local,
        "checkout_root": (
            ""
            if is_local_target(ctx)
            else cfg.checkout_root or ctx.get("checkout_root") or ""
        ),
        "config_method": cfg.config_method,
        "git_url": cfg.git_url,
        "git_branch": cfg.git_branch or "",
        "run_mode": cfg.run_mode,
        "service_name": cfg.service_name or "",
        "install": cfg.install,
        "install_os": install_os_start(ctx),
        "db_name": cfg.db_name or "",
        "http": str(cfg.ports.http),
        "longpolling": str(cfg.ports.longpolling),
        "advanced_ports": cfg.ports.xmlrpcs is not None,
        "xmlrpcs": str(cfg.ports.xmlrpcs or ""),
        "q_users": "10",
        "q_cpu": str(getattr(facts, "cpu_count", 0) or 2),
        "q_ram": str(getattr(facts, "ram_mb", 0) or 4096),
        "q_db_same": True,
        "q_others": str(others_count),
        "q_heavy": "0.2",
        "q_long": False,
        "free_tuning": cfg.tuning is not None and record is not None,
        "queue_job": True,
        "qj_channels": "",
        "nginx": cfg.nginx,
        "install_nginx": cfg.install_nginx,
        "domains": ", ".join(dl_plan.suggest_domains(cfg.domains)),
        "dbfilter": cfg.dbfilter or "",
        "list_db": cfg.database_list(),
        "admin_passwd": "",
        "cf_token": "",
        "ssl_mode": cfg.ssl_mode,
        "cert_email": "",
        "cert_staging": False,
        "propagation": str(cfg.dns_propagation_seconds),
        "cf_source": cf.get("cf_source") or "ini",
        "cf_ini": cf.get("cf_ini") or certificate.DEFAULT_CF_INI,
        "cf_kdbx": cf.get("cf_kdbx") or "cloudflare_api_token",
        "cf_env": cf.get("cf_env") or "CLOUDFLARE_API_TOKEN",
        "cert_path": cfg.cert_path or "",
        "key_path": cfg.key_path or "",
        "dns_record": False,
        "dns_ipv4": ctx.get("public_ipv4") or "",
        "dns_ipv6": "",
        "dns_proxied": False,
    }
    v.update(security_values(ctx, cfg.nginx))
    if cfg.tuning is not None:
        v.update({"free_" + k: x for k, x in free_values(cfg.tuning).items()})
        v["queue_job"] = cfg.tuning.queue_job_enabled
        if cfg.tuning.queue_job_enabled:
            v["qj_channels"] = cfg.tuning.queue_job.channels
    return v


def target_arch(ctx):
    """L'architecture de la cible : celle des faits, sinon celle des
    sondes, sinon None."""
    arch = getattr(ctx.get("facts"), "arch", None)
    report = ctx.get("report")
    if not arch and report is not None:
        arch = report.value("host.arch")
    return arch or None


def suggested_branch(ctx, odoo_version):
    """La branche à proposer pour l'arch de la cible et `odoo_version`,
    recalculée sur la liste `ctx["branches"]` ; None hors d'une arch sans
    image publiée ou sans branche qui la nomme."""
    return _probe().suggest_branch(
        ctx.get("branches"), target_arch(ctx), odoo_version
    )


def version_options(ctx):
    """Les versions d'Odoo du Select : celles du dépôt, précédées de celle
    du workspace prérempli ou de `ctx["odoo_version"]` si elles y manquent."""
    versions = list(ctx.get("odoo_versions") or odoo_versions())
    wanted = [ctx.get("odoo_version")]
    record = ctx.get("record")
    if record is not None:
        wanted.append(getattr(record, "odoo_version", None))
    for version in wanted:
        if version and version not in versions:
            versions.insert(0, version)
    return versions


def applied_kept(ctx):
    """Les réponses gardées que `initial_values` remet : `kept_values` de
    `ctx` sans KEPT_EXCLUDED ni les clés des widgets de branche, et sans
    TARGET_BOUND_KEYS quand elles ont été saisies pour une autre cible."""
    kept = dict(ctx.get("kept_values") or {})
    for name in KEPT_EXCLUDED + BRANCH_WIDGET_KEYS:
        kept.pop(name, None)
    if kept and ctx.get("kept_target") != (ctx.get("target") or "local"):
        for name in TARGET_BOUND_KEYS:
            kept.pop(name, None)
    return kept


def _hub_start_image(v, ctx) -> bool:
    """L'image de départ vient-elle de Docker Hub ? Le choix de la liste,
    sinon l'image par défaut du checkout ; sans image, la liste ne propose
    que des étiquettes de Docker Hub."""
    image = v.get("image_choice")
    if image in (FREE, None):
        image = ctx.get("default_image")
    return not image or _probe().is_hub_image(image)


def initial_values(ctx):
    """Les réponses de départ de l'assistant.

    1. calculées de `ctx` (`_computed_values`) ;
    2. mode git pour un nouveau workspace quand Docker Hub n'a aucune
       image de cette version pour l'arch de la cible, ou ne répond pas
       pour une arch sans image publiée, sauf mode gardé ;
    3. les réponses gardées (`applied_kept`) par-dessus : seules les
       réponses MODIFIÉES le sont, tout le reste suit la nouvelle `ctx` ;
    4. la branche : gardée, sinon celle du workspace prérempli, sinon la
       suggestion pour l'arch, sinon `ctx["suggested_branch"]`, sinon
       vide (branche par défaut du dépôt) ;
    5. les deux widgets de branche, toujours dérivés de la branche ;
    6. chaque Select ramené à l'une de ses options : une valeur gardée
       périmée ferait lever le Select (allow_blank=False).
    """
    probe = _probe()
    computed = _computed_values(ctx)
    kept = applied_kept(ctx)
    record = ctx.get("record")
    v = dict(computed)
    version = kept.get("odoo_version") or v["odoo_version"]
    available = probe.image_available(ctx.get("tags"), version)
    if available is None and probe.needs_arch_branch(target_arch(ctx)):
        # Docker Hub muet : une arch hors des images publiées n'en a pas.
        available = False
    if (
        record is None
        and "mode" not in kept
        and available is False
        and _hub_start_image(v, ctx)
    ):
        v["mode"] = computed["mode"] = "git"
    v.update(kept)
    if "git_branch" in kept:
        branch = kept["git_branch"]
    elif record is not None:
        # Un workspace existant garde sa branche ; inconnue (HEAD
        # détachée), rien n'est proposé : une suggestion la changerait.
        branch = getattr(record, "git_branch", None) or computed["git_branch"]
    else:
        branch = suggested_branch(ctx, v["odoo_version"]) or ctx.get(
            "suggested_branch"
        )
    v["git_branch"] = str(branch or "").strip()
    choice, free = branch_start(ctx.get("branches"), v["git_branch"])
    v["git_branch_choice"], v["git_branch_free"] = choice, free
    options = select_options(ctx, v)
    image = v.get("image_choice")
    if image not in options["image_choice"] and image not in (FREE, None):
        # Une image absente de la liste (hors ligne, ancienne, construite
        # ici) passe en saisie libre : jamais remplacée par une autre.
        v["image_free"] = v.get("image_free") or image
        v["image_choice"] = FREE
    return sanitize_selects(v, options, computed)


def select_options(ctx, values):
    """Les valeurs permises de chaque Select et groupe radio, telles que
    les widgets les construisent pour `ctx` et les réponses `values`."""
    version = values.get("odoo_version") or DEFAULT_ODOO_VERSION
    options = {
        "odoo_version": version_options(ctx),
        "image_choice": [
            value
            for _label, value in image_choices(
                ctx.get("tags"), version, ctx.get("default_image")
            )
        ],
        "git_branch_choice": [
            value
            for _label, value in branch_options(
                ctx.get("branches"),
                suggested_branch(ctx, version),
                target_arch(ctx),
            )
        ],
        "ssl_mode": [name for name, _label in SSL_CHOICES],
        "fw_backend": [value for _label, value in backend_choices(ctx)],
    }
    options.update({name: list(keys) for name, keys in RADIO_KEYS.items()})
    return options


def sanitize_selects(values, options, defaults=None):
    """Une copie de `values` où chaque valeur hors de ses `options` est
    remplacée par celle de `defaults` si elle y est permise, sinon par la
    première option."""
    out = dict(values)
    for name, allowed in options.items():
        if name not in out or not allowed or out[name] in allowed:
            continue
        fallback = (defaults or {}).get(name)
        out[name] = fallback if fallback in allowed else allowed[0]
    return out


def edited_keys(values, initial, kept_before=()):
    """Les réponses modifiées depuis l'ouverture (`initial`), plus celles
    déjà gardées au tour précédent. Les widgets de branche comptent pour
    "git_branch" ; KEPT_EXCLUDED n'y est jamais. Liste triée."""
    missing = object()
    edited = set(kept_before or ())
    for name, value in values.items():
        if initial.get(name, missing) != value:
            edited.add(name)
    if edited & set(BRANCH_WIDGET_KEYS):
        edited.add("git_branch")
    edited -= set(BRANCH_WIDGET_KEYS) | set(KEPT_EXCLUDED)
    return sorted(edited)


def kept_values(values, edited):
    """Les réponses `edited` à rendre au prochain tour ; la branche résolue
    depuis ses widgets."""
    out = {}
    for name in edited:
        if name in KEPT_EXCLUDED or name in BRANCH_WIDGET_KEYS:
            continue
        if name == "git_branch":
            out[name] = resolve_branch(values)
        elif name in values:
            out[name] = values[name]
    return out


def branch_options(branches, suggested, arch):
    """Les choix (libellé, valeur) de la branche : la suggestion pour
    l'arch d'abord, puis les autres branches triées, puis la saisie
    libre. Branches inconnues : la saisie libre seule."""
    options = []
    known = list(branches or [])
    if suggested and suggested in known:
        options.append(
            (
                tr(
                    "{branch} (suggested for {arch})",
                    branch=suggested,
                    arch=arch or "?",
                ),
                suggested,
            )
        )
    options.extend((name, name) for name in sorted(known) if name != suggested)
    options.append((tr("Other branch (type it)"), FREE))
    return options


def listed_branches(ctx, git_url):
    """`ctx["branches"]` quand la liste a été lue pour `git_url` (vide :
    l'URL par défaut), sinon None : liste inconnue, ou lue pour un autre
    dépôt. L'URL de la liste est celle, masquée, du message de l'item
    branch.list ; sans elle, la liste vaut pour toute URL."""
    branches = ctx.get("branches")
    if branches is None:
        return None
    report = ctx.get("report")
    item = report.get("branch.list") if report is not None else None
    message = getattr(item, "message", None)
    listed_for = (message.params or {}).get("url") if message else None
    if listed_for is None:
        return branches
    url = str(git_url or "").strip() or DEFAULT_GIT_URL
    return branches if _probe().mask_url(url) == listed_for else None


def branch_start(branches, value):
    """(valeur du Select, texte libre) d'une branche : une branche de la
    liste se choisit, toute autre (ou vide) se tape."""
    value = str(value or "").strip()
    if value and value in (branches or []):
        return value, ""
    return FREE, value


def resolve_branch(v) -> str:
    """La branche des réponses : le choix du Select, ou le texte libre
    quand le choix est la saisie libre ; `v["git_branch"]` sans widgets."""
    if "git_branch_choice" in v or "git_branch_free" in v:
        choice = v.get("git_branch_choice")
        text = v.get("git_branch_free") if choice in (FREE, None) else choice
    else:
        text = v.get("git_branch")
    return str(text or "").strip()


def _image_of(v):
    """L'image des réponses, lue comme `config_from_form` la lit."""
    if (v.get("mode") or "docker") != "docker" or v.get("build_local"):
        return None
    choice = v.get("image_choice")
    if choice in (FREE, None):
        return str(v.get("image_free") or "").strip() or None
    return choice


def assess_values(v, ctx):
    """Le dict ASSESS_KEYS de `probe.assess` pour les réponses `v`.

    Lu comme `config_from_form` lit les mêmes champs (défauts compris),
    sans jamais lever : une saisie illisible passe telle quelle et c'est
    `assess` qui la signale. Le réglage des workers est calculé ici ; son
    erreur devient `tuning_error`. Le mot de passe maître n'y entre pas :
    seul `admin_passwd_set` dit s'il est saisi.
    """
    version = v.get("odoo_version") or DEFAULT_ODOO_VERSION
    tuning_error, tuning_notes = None, []
    try:
        tuning_notes = list(tuning_from_form(v, version).notes)
    except DeployLocalError as err:
        tuning_error = Message(err.key, err.params)
    except Exception as exc:  # noqa: BLE001 — la liste ne lève jamais
        tuning_error = Message(
            "Cannot check the answers: {error}", {"error": str(exc)}
        )

    def text(name):
        return str(v.get(name) or "").strip()

    return {
        "workspace": text("workspace"),
        "mode": v.get("mode") or "docker",
        "odoo_version": version,
        "image": _image_of(v),
        "build_local": bool(v.get("build_local")),
        "git_url": text("git_url") or DEFAULT_GIT_URL,
        "git_branch": resolve_branch(v),
        "install": bool(v.get("install", True)),
        "install_os": bool(v.get("install_os")),
        "http": v.get("http"),
        "longpolling": v.get("longpolling"),
        "xmlrpcs": v.get("xmlrpcs") if v.get("advanced_ports") else None,
        "nginx": bool(v.get("nginx")),
        "domains": v.get("domains") or "",
        "list_db": bool(v.get("list_db")),
        "admin_passwd_set": bool(v.get("admin_passwd")),
        "cf_token_set": bool(
            (v.get("cf_source") or "ini") == "ini"
            and str(v.get("cf_token") or "").strip()
        ),
        "ssl_mode": v.get("ssl_mode") or "none",
        "cert_email": text("cert_email"),
        "cert_path": text("cert_path"),
        "key_path": text("key_path"),
        "cf_source": v.get("cf_source") or "ini",
        "cf_ini": text("cf_ini"),
        "cf_kdbx": text("cf_kdbx"),
        "cf_env": text("cf_env"),
        "dns_record": bool(v.get("dns_record")),
        "dns_ipv4": text("dns_ipv4"),
        "dns_ipv6": text("dns_ipv6").lower(),
        "fw": bool(v.get("fw")),
        "fw_backend": v.get("fw_backend") or "auto",
        "fw_ssh_restrict": bool(v.get("fw_ssh_restrict")),
        "fw_ssh_allow": v.get("fw_ssh_allow") or "",
        "f2b": bool(v.get("f2b")),
        "install_nginx": bool(v.get("install_nginx", True)),
        "tuning_error": tuning_error,
        "tuning_notes": tuning_notes,
    }


def checklist_of(v, ctx):
    """La liste de contrôle (`probe.Checklist`) des réponses `v` : les
    règles de `probe.assess` sur les sondes et les workspaces de `ctx`."""
    return _probe().assess(
        assess_values(v, ctx),
        ctx.get("report"),
        list(ctx.get("records") or []),
        facts=ctx.get("facts"),
        tags=ctx.get("tags"),
        record=ctx.get("record"),
        roots=ctx.get("roots"),
    )


def overview_lines(checklist, limit=3):
    """La vue d'ensemble : « <icône> <section> » par section, suivie d'au
    plus `limit` éléments (bloquants, manquants, avertissements, puis ce
    que le plan fera de lui-même sous ✅) et de « … » s'il en reste ;
    `limit` None les montre tous. Une section qui ne s'applique pas :
    « ➖ <section> », sans détail."""
    probe = _probe()
    out = []
    for state in checklist.sections:
        label = t(probe.SECTION_LABELS.get(state.section, state.section))
        if not state.applicable:
            out.append("%s %s" % (probe.NOT_APPLICABLE_ICON, label))
            continue
        out.append("%s %s" % (probe.STATE_ICONS[state.state], label))
        items = (
            [(probe.STATE_ICONS[probe.BLOCK], m) for m in state.blocks]
            + [(probe.STATE_ICONS[probe.MISSING], m) for m in state.missing]
            + [(probe.STATE_ICONS[probe.WARN], m) for m in state.warnings]
            + [(probe.STATE_ICONS[probe.COMPLETE], m) for m in state.infos]
        )
        shown = items if limit is None else items[:limit]
        for icon, message in shown:
            out.append("   %s %s" % (icon, message.render(t)))
        if len(shown) < len(items):
            out.append("   …")
    return out


def overview_strip(checklist) -> str:
    """La vue d'ensemble en une ligne : « <icône> <section> » par
    section, séparés de deux espaces."""
    probe = _probe()
    parts = []
    for state in checklist.sections:
        icon = (
            probe.STATE_ICONS[state.state]
            if state.applicable
            else probe.NOT_APPLICABLE_ICON
        )
        label = t(probe.SECTION_LABELS.get(state.section, state.section))
        parts.append("%s %s" % (icon, label))
    return "  ".join(parts)


def report_rows(report):
    """Les rangées de l'onglet des sondes : (icône, catégorie, item,
    valeur, message), dans l'ordre des catégories. Aucune valeur d'item ne
    porte de secret (contrat de `probe.ProbeItem`)."""
    if report is None:
        return []
    probe = _probe()
    rows = []
    for category, items in report.by_category():
        label = t(probe.CATEGORY_LABELS.get(category, category))
        for item in items:
            rows.append(
                (
                    probe.STATUS_ICONS.get(item.status, "?"),
                    label,
                    item.key,
                    probe.render_value(item.value),
                    item.message.render(t) if item.message else "",
                )
            )
    return rows


def port_messages(v, facts, records, record=None):
    """Les conflits des ports saisis, en Message : port invalide, déjà
    écouté sur la cible, ou déclaré par un autre workspace (nommé)."""
    try:
        ports = ports_from_form(v)
    except DeployLocalError as err:
        return [Message(err.key, err.params)]
    workspace = expand_home(v.get("workspace"), getattr(facts, "home", ""))
    others = collect_ports(records or [], exclude=workspace or None)
    own = None
    if record is not None and posixpath.normpath(
        record.path
    ) == posixpath.normpath(workspace or "/"):
        own = own_ports(record)
    return dl_plan.check_ports(ports, facts, others, own)


def cloudflare_ini_help(typed_token):
    """Les lignes sous la source « .ini » : ce que le fichier contient,
    puis ce que le plan en fait, selon qu'un jeton est tapé ou non."""
    lines = [
        tr(
            "certbot rereads this file at each renewal. It holds one line:"
        ),
        "  %s = <%s>" % (certificate.INI_KEY, tr("token")),
        tr(
            "The token is a Cloudflare API token with the Zone > DNS > Edit"
            " permission (dash.cloudflare.com > My Profile > API Tokens)."
        ),
    ]
    if str(typed_token or "").strip():
        lines.append(
            tr(
                "The plan writes the file (root, 600) with the typed token;"
                " an existing file is replaced."
            )
        )
    else:
        lines.append(
            tr(
                "Type the token to have the plan create the file (root,"
                " 600); empty, the plan checks that it exists before"
                " deploying anything."
            )
        )
    return lines


def accepts_token(build_plan) -> bool:
    """Le constructeur de plan prend-il `token=` ? Le jeton Cloudflare des
    sources kdbx et env n'entre dans le plan (écriture du .ini) que par
    lui ; sans ce paramètre, le plan garde la vérification du .ini."""
    try:
        params = inspect.signature(build_plan).parameters
    except (TypeError, ValueError):
        return False
    return "token" in params or any(
        p.kind == inspect.Parameter.VAR_KEYWORD for p in params.values()
    )


def run_path(plan, runner) -> str:
    """« inprocess » : le plan peut tourner dans le formulaire ; sinon
    « terminal ».

    Le terminal pour une étape interactive ; pour une étape sudo quand
    `runner.sudo_needs_terminal()` (en mode SSH « tty », chaque sudo est
    un `ssh -t`, ticket valide ou non) ; et quand la connexion maîtresse
    ne répond plus (`runner.alive()` faux : chaque appel en BatchMode
    échouerait). Un exécuteur sans ces méthodes : `not sudo_ready()` et
    connexion vivante.
    """
    if plan.interactive():
        return "terminal"
    if plan.needs_sudo():
        needs_terminal = getattr(runner, "sudo_needs_terminal", None)
        if needs_terminal is not None:
            terminal = needs_terminal()
        else:
            terminal = not runner.sudo_ready()
        if terminal:
            return "terminal"
    alive = getattr(runner, "alive", None)
    if alive is not None and not alive():
        return "terminal"
    return "inprocess"


def plan_rows(plan, extra_secrets=()):
    """Les rangées du tableau du plan : (n°, drapeaux, description,
    commande). Les étapes de repli suivent la leur, marquées « ↳ ». Tout
    passe par `redact` avec les secrets du plan et `extra_secrets`."""
    hidden = plan.secrets() + [s for s in extra_secrets if s]
    rows = []

    def flags(step):
        out = []
        if step.uses_sudo():
            out.append("sudo")
        if step.interactive:
            out.append(tr("terminal"))
        return ", ".join(out)

    def describe(step):
        return Message(step.description, dict(step.params)).render(t)

    for index, step in enumerate(plan.steps, 1):
        rows.append((str(index), flags(step), describe(step), step.display()))
        for sub in step.on_failure:
            rows.append(("↳", flags(sub), describe(sub), sub.display()))
    return [tuple(redact(str(cell), hidden) for cell in row) for row in rows]


def default_config_path(cfg, root=dl_plan.ENGINE_ROOT) -> str:
    """private/deploy_local/<workspace>.json : `private/` est le seul
    répertoire du dépôt fait pour une donnée propre à une installation."""
    name = slug(posixpath.basename((cfg.workspace or "").rstrip("/")))
    return os.path.join(root, "private", "deploy_local", name + ".json")


def save_config(cfg, path: str) -> str:
    """Écrit `cfg.to_dict()` en JSON, fichier 0600 dès sa création.

    Aucun secret n'y figure : `admin_passwd` s'écrit en référence
    (`{"secret": "admin_passwd"}`), relue par la CLI depuis
    EL_DEPLOY_ADMIN_PASSWD. Le 0600 tient quand même : le fichier décrit
    une installation."""
    directory = os.path.dirname(path)
    if directory:
        os.makedirs(directory, mode=0o700, exist_ok=True)
    text = json.dumps(json_safe(cfg.to_dict()), indent=2, sort_keys=True)
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    try:
        os.fchmod(fd, 0o600)
        os.write(fd, (text + "\n").encode("utf-8"))
    finally:
        os.close(fd)
    return path


# --------------------------------------------------------------------------- #
# L'application Textual
# --------------------------------------------------------------------------- #
def run_deploy_local_form(ctx: dict, run_app: bool = True):
    """L'assistant. Cinq retours possibles :

    - None : annulé ;
    - `("done", cfg)` : le plan a tourné dans le formulaire ;
    - `("terminal", cfg)` : l'appelant exécute dans le terminal (sudo à
      saisir, étape interactive, connexion maîtresse perdue) ;
    - `("reprobe", kept)` : relancer les sondes dans le terminal puis
      rouvrir l'assistant avec les réponses modifiées `kept` ;
    - `("retarget", kept)` : changer de cible dans le terminal, même
      chose ensuite.

    `run_app=False` rend l'App sans la lancer (tests headless). Les
    résultats d'une exécution dans le formulaire sont laissés dans
    `ctx["results"]` ; des secrets résolus avant un renvoi vers le
    terminal, dans `ctx["secrets"]`."""
    from rich.text import Text
    from textual.app import App, ComposeResult
    from textual.containers import (
        Container,
        Horizontal,
        Vertical,
        VerticalScroll,
    )
    from textual.screen import Screen
    from textual.widgets import (
        Button,
        Checkbox,
        DataTable,
        Footer,
        Header,
        Input,
        RadioButton,
        RadioSet,
        RichLog,
        Select,
        Static,
        TabbedContent,
        TabPane,
    )

    facts = ctx.get("facts")
    records = list(ctx.get("records") or [])
    record = ctx.get("record")
    tags = list(ctx.get("tags") or [])
    default_image = ctx.get("default_image")
    branches = ctx.get("branches")
    arch = target_arch(ctx)
    start = initial_values(ctx)
    kept_before = list(applied_kept(ctx))
    versions = version_options(ctx)
    if start["odoo_version"] not in versions:
        versions.insert(0, start["odoo_version"])

    radios = {
        "f_mode": MODES,
        "f_method": CONFIG_METHODS,
        "f_runmode": RUN_MODES,
        "f_cfsource": CF_SOURCES,
    }
    radio_keys = {
        "f_mode": "mode",
        "f_method": "config_method",
        "f_runmode": "run_mode",
        "f_cfsource": "cf_source",
    }
    # Champs texte : id du widget → clé des réponses.
    inputs = {
        "f_workspace": "workspace",
        "f_image_free": "image_free",
        "f_checkout_root": "checkout_root",
        "f_git_url": "git_url",
        "f_git_branch_free": "git_branch_free",
        "f_service": "service_name",
        "f_db_name": "db_name",
        "f_http": "http",
        "f_longpolling": "longpolling",
        "f_xmlrpcs": "xmlrpcs",
        "f_q_users": "q_users",
        "f_q_cpu": "q_cpu",
        "f_q_ram": "q_ram",
        "f_q_others": "q_others",
        "f_q_heavy": "q_heavy",
        "f_qj_channels": "qj_channels",
        "f_domains": "domains",
        "f_dbfilter": "dbfilter",
        "f_admin_passwd": "admin_passwd",
        "f_cert_email": "cert_email",
        "f_propagation": "propagation",
        "f_cf_ini": "cf_ini",
        "f_cf_token": "cf_token",
        "f_cf_kdbx": "cf_kdbx",
        "f_cf_env": "cf_env",
        "f_cert_path": "cert_path",
        "f_key_path": "key_path",
        "f_dns_ipv4": "dns_ipv4",
        "f_dns_ipv6": "dns_ipv6",
        "f_fw_ssh_allow": "fw_ssh_allow",
        "f_fw_guard_minutes": "fw_guard_minutes",
        "f_f2b_ignore": "f2b_ignore",
    }
    inputs.update({"f_free_" + k: "free_" + k for k in FREE_KEYS})
    inputs.update({"f_f2b_" + k: "f2b_" + k for k in F2B_NUMBERS})
    checks = {
        "f_build_local": "build_local",
        "f_install": "install",
        "f_install_os": "install_os",
        "f_advanced_ports": "advanced_ports",
        "f_q_db_same": "q_db_same",
        "f_q_long": "q_long",
        "f_free_tuning": "free_tuning",
        "f_queue_job": "queue_job",
        "f_nginx": "nginx",
        "f_install_nginx": "install_nginx",
        "f_list_db": "list_db",
        "f_cert_staging": "cert_staging",
        "f_dns_record": "dns_record",
        "f_dns_proxied": "dns_proxied",
        "f_fw": "fw",
        "f_fw_close_odoo": "fw_close_odoo",
        "f_fw_ssh_restrict": "fw_ssh_restrict",
        "f_f2b": "f2b",
        "f_f2b_sshd": "f2b_sshd",
        "f_f2b_odoo": "f2b_odoo",
        "f_f2b_nginx": "f2b_nginx",
        "f_f2b_recidive": "f2b_recidive",
        "f_f2b_behind_cdn": "f2b_behind_cdn",
    }
    selects = {
        "f_version": "odoo_version",
        "f_image": "image_choice",
        "f_ssl": "ssl_mode",
        "f_fw_backend": "fw_backend",
        "f_git_branch_choice": "git_branch_choice",
    }

    class ProgressScreen(Screen):
        """L'exécution du plan, une étape après l'autre, dans un fil de
        travail : `runner.apply` est bloquant, la boucle Textual reste
        libre. Chaque événement du runner revient par `call_from_thread`,
        déjà expurgé par le runner."""

        BINDINGS = [("escape", "noop", "")]

        def __init__(self, plan, secrets, cfg):
            super().__init__()
            self.plan = plan
            self.secrets = secrets
            self.cfg = cfg
            self.total = len(plan.steps)
            self.done = 0
            self.failed = False
            self.finished = False
            self.t0 = time.time()

        def compose(self) -> ComposeResult:
            yield Header()
            yield Static(tr("Deploying…"), id="prog_summary")
            yield RichLog(
                id="prog_log", highlight=False, markup=False, wrap=True
            )
            with Horizontal(id="prog_bar"):
                yield Button(
                    tr("Close"),
                    id="prog_close",
                    variant="primary",
                    disabled=True,
                )
            yield Footer()

        def on_mount(self) -> None:
            self.app.running = True
            self.run_worker(
                self._work, thread=True, exclusive=True, group="deploy"
            )

        def _work(self) -> None:
            runner = ctx["runner"]
            hidden = self.plan.secrets() + [
                s for s in (self.secrets or {}).values() if s
            ]
            try:
                results = runner.apply(
                    self.plan,
                    secrets=self.secrets,
                    on_event=lambda e: self.app.call_from_thread(
                        self.event, e
                    ),
                )
            except DeployLocalError as err:
                text = redact(err.render(t), hidden)
                self.app.call_from_thread(self.finish, None, text)
                return
            except Exception as exc:  # noqa: BLE001 - affiché, jamais levé
                text = redact("%s: %s" % (type(exc).__name__, exc), hidden)
                self.app.call_from_thread(self.finish, None, text)
                return
            self.app.call_from_thread(self.finish, results, None)

        def _log(self) -> RichLog:
            return self.query_one("#prog_log", RichLog)

        def event(self, event) -> None:
            kind = event.get("type")
            if kind == "start":
                self._log().write(
                    "▶ [%s] %s" % (event.get("step"), event.get("display", ""))
                )
            elif kind == "output":
                self._log().write("  " + str(event.get("line", "")))
            elif kind == "message":
                data = event.get("message") or {}
                try:
                    text = Message.from_dict(data).render(t)
                except (KeyError, TypeError):
                    text = str(data)
                self._log().write("ℹ " + text)
            elif kind == "end":
                rc = event.get("rc", 0)
                mark = (
                    "⏭"
                    if event.get("skipped")
                    else ("✅" if rc == 0 else "❌")
                )
                self._log().write(
                    "%s [%s] %s%s"
                    % (
                        mark,
                        event.get("step"),
                        fmt_dur(event.get("seconds") or 0),
                        "" if rc == 0 else " · rc=%s" % rc,
                    )
                )
                if rc != 0 and not event.get("skipped"):
                    self.failed = True
                self.done += 1
                self._summary()

        def _summary(self, extra="") -> None:
            self.query_one("#prog_summary", Static).update(
                "%s — %s%s"
                % (
                    tr(
                        "{done} step(s) of {total}",
                        done=self.done,
                        total=self.total,
                    ),
                    fmt_dur(time.time() - self.t0),
                    extra,
                )
            )

        def finish(self, results, error) -> None:
            self.finished = True
            self.app.running = False
            ctx["results"] = results or []
            # L'erreur du moteur (déjà masquée) : sans elle, une liste de
            # résultats vide passerait pour un déploiement réussi.
            ctx["error"] = error or None
            if error:
                self.failed = True
                self._log().write("❌ " + error)
            failed = self.failed or any(
                r.rc != 0 and not r.skipped for r in results or []
            )
            self._summary(
                " — "
                + (
                    tr("Deployment failed")
                    if failed
                    else tr("Deployment finished")
                )
            )
            close = self.query_one("#prog_close", Button)
            close.disabled = False
            close.focus()

        def action_noop(self) -> None:
            if not self.finished:
                self.app.notify(
                    tr("A deployment is running: wait for its end."),
                    severity="warning",
                )
            else:
                self.app.exit(("done", self.cfg))

        def on_button_pressed(self, event) -> None:
            if event.button.id == "prog_close" and self.finished:
                self.app.exit(("done", self.cfg))

    class DeployLocalForm(App):
        TITLE = t("Deploy - Assistant")
        BINDINGS = [
            ("f5", "show_plan", t("Plan")),
            ("ctrl+s", "save", t("Save config JSON")),
            ("escape", "cancel", t("Cancel")),
            ("o", "toggle_overview", t("Overview")),
        ]
        CSS = (
            CSS_BASE
            + """
        #targetline { height: 1; color: $accent; padding: 0 1; }
        #main { height: 1fr; layout: horizontal; }
        #overview_pane {
            width: 38; height: 1fr; padding: 0 1;
            border-right: solid $panel;
        }
        #overview_scroll { height: 1fr; }
        #overview_strip { display: none; width: 1fr; height: 3; }
        #overview_buttons { height: auto; layout: vertical; }
        #overview_buttons Button { width: 1fr; margin: 0; min-width: 14; }
        #overview_full { display: none; height: 1fr; width: 1fr; }
        #main.narrow { layout: vertical; }
        #main.narrow #overview_pane {
            width: 1fr; height: 3; layout: horizontal; padding: 0;
            border-right: none;
        }
        #main.narrow #overview_title { display: none; }
        #main.narrow #overview_scroll { display: none; }
        #main.narrow #overview_strip { display: block; }
        #main.narrow #overview_buttons { width: auto; layout: horizontal; }
        #main.narrow #overview_buttons Button {
            width: auto; margin: 0 1 0 0;
        }
        #main.detail #tabs { display: none; }
        #main.detail #overview_pane { display: none; }
        #main.detail.narrow #overview_pane { display: block; }
        #main.detail #overview_full { display: block; }
        #branch_row Select, #branch_row Input { width: 1fr; }
        #probe_table { height: 1fr; }
        #tabs { height: 1fr; width: 1fr; }
        TabPane { padding: 0 1; }
        .pane { height: 1fr; }
        .note { color: $text-muted; height: auto; }
        .error { color: $error; height: auto; }
        .ok { color: $success; height: auto; }
        RadioSet { height: auto; layout: horizontal; }
        .row { height: auto; }
        #questionnaire, #free_tuning, #cf_box { height: auto; }
        #fw_box, #f2b_box { height: auto; }
        .row Input { width: 1fr; }
        .lbl { width: 28; padding: 1 1 0 0; }
        #plan_table { height: 1fr; }
        #plan_notes { height: auto; max-height: 12; overflow-y: auto; }
        #plan_buttons, #navbar { height: auto; }
        #plan_buttons Button, #navbar Button { margin: 0 1 0 0; }
        #prog_log { height: 1fr; border: solid $panel; }
        #prog_summary { height: auto; color: $accent; padding: 0 1; }
        #prog_bar { height: auto; }
        """
        )

        def __init__(self):
            super().__init__()
            self.running = False
            self.plan = None
            self.cfg = None
            # Le filtre de bases posé automatiquement par un joker : effacé
            # si le joker disparaît, gardé si l'utilisateur l'a changé.
            self._auto_dbfilter = None
            # list_db suit son défaut (méthode compose → non) tant que
            # l'utilisateur n'a pas coché ou décoché la case lui-même.
            self._listdb_auto = record is None
            self._listdb_default = start["list_db"]
            # « Proxy de CDN » suit la case Cloudflare proxy de l'onglet
            # DNS tant que l'utilisateur ne l'a pas changée lui-même.
            self._cdn_auto = True
            # Les réponses à l'ouverture, relues après le premier calcul
            # des champs dérivés (on_mount) : seules celles qui en
            # diffèrent se gardent pour le tour suivant.
            self.initial = dict(start)
            self.checklist = None

        # -- construction ---------------------------------------------- #
        def _row(self, label, widget):
            return Horizontal(
                Static(label, classes="lbl"), widget, classes="row"
            )

        def _input(self, wid, label, placeholder="", password=False):
            return self._row(
                label,
                Input(
                    value=str(start.get(inputs[wid], "") or ""),
                    placeholder=placeholder,
                    password=password,
                    id=wid,
                ),
            )

        def _check(self, wid, label):
            return Checkbox(label, value=bool(start.get(checks[wid])), id=wid)

        def _radios(self, wid, labels):
            current = start.get(radio_keys[wid])
            return RadioSet(
                *[
                    RadioButton(label, value=value == current)
                    for value, label in zip(radios[wid], labels)
                ],
                id=wid,
            )

        def compose(self) -> ComposeResult:
            yield Header()
            yield Static(
                tr("Target: {target}", target=target_text(ctx.get("target"))),
                id="targetline",
            )
            with Container(id="main"):
                yield from self._overview_widgets()
                yield from self._tabs()
                with VerticalScroll(id="overview_full"):
                    yield Static("", id="overview_detail", markup=False)
            with Horizontal(id="navbar"):
                yield Button(tr("Back"), id="nav_back")
                yield Button(tr("Next"), id="nav_next", variant="primary")
            yield Footer()

        def _overview_widgets(self):
            """La vue d'ensemble : titre, détail par section, bandeau d'une
            ligne (mise en page étroite) et les deux boutons qui rendent la
            main au terminal."""
            with Vertical(id="overview_pane"):
                yield Static(
                    tr("Overview"), id="overview_title", classes="grouptitle"
                )
                yield Static("", id="overview_strip", markup=False)
                with VerticalScroll(id="overview_scroll"):
                    yield Static("", id="overview", markup=False)
                with Horizontal(id="overview_buttons"):
                    yield Button(tr("Re-run probes"), id="btn_reprobe")
                    yield Button(
                        tr("Change target"),
                        id="btn_retarget",
                        disabled=ctx.get("can_retarget") is False,
                    )

        def _tabs(self):
            with TabbedContent(id="tabs", initial="tab_target"):
                with TabPane(tr("Target & mode"), id="tab_target"):
                    with VerticalScroll(classes="pane"):
                        yield self._input(
                            "f_workspace",
                            tr("Workspace directory"),
                            "~/erplibre_1",
                        )
                        yield Static(
                            tr("Deployment mode"), classes="grouptitle"
                        )
                        yield self._radios(
                            "f_mode", (tr("Docker"), tr("git clone"))
                        )
                        yield self._row(
                            tr("Odoo version"),
                            Select(
                                [(v, v) for v in versions],
                                value=start["odoo_version"],
                                allow_blank=False,
                                id="f_version",
                            ),
                        )
                        yield self._input(
                            "f_db_name",
                            tr("Database name (optional)"),
                            tr("empty = every database; Docker without the manager: the directory name"),
                        )
                        yield Static("", id="ws_note", classes="note")
                with TabPane(tr("Docker"), id="tab_docker"):
                    with VerticalScroll(classes="pane"):
                        yield Static(tr("Image"), classes="grouptitle")
                        yield Select(
                            self._image_options(start["odoo_version"]),
                            value=self._image_value(start["odoo_version"]),
                            allow_blank=False,
                            id="f_image",
                        )
                        yield Input(
                            value=self._image_free_start(),
                            placeholder="docker.io/technolibre/erplibre:<tag>",
                            id="f_image_free",
                        )
                        yield Static(
                            self._tags_note(), id="tags_note", classes="note"
                        )
                        yield self._check(
                            "f_build_local",
                            tr("Build the image locally (docker/Dockerfile)"),
                        )
                        yield self._input(
                            "f_checkout_root",
                            tr("Checkout on the host"),
                            tr("existing ERPLibre checkout, e.g. ~/erplibre"),
                        )
                        yield Static(
                            tr("Configuration method"), classes="grouptitle"
                        )
                        yield self._radios(
                            "f_method",
                            (
                                tr("docker-compose flags (.env)"),
                                tr("odoo.conf mounted"),
                            ),
                        )
                        yield Static("", id="method_note", classes="note")
                with TabPane(tr("Git clone"), id="tab_git"):
                    with VerticalScroll(classes="pane"):
                        yield self._input("f_git_url", tr("Git URL"))
                        yield Horizontal(
                            Static(tr("Branch"), classes="lbl"),
                            Select(
                                branch_options(
                                    branches,
                                    suggested_branch(
                                        ctx, start["odoo_version"]
                                    ),
                                    arch,
                                ),
                                value=start["git_branch_choice"],
                                allow_blank=False,
                                id="f_git_branch_choice",
                            ),
                            Input(
                                value=start["git_branch_free"],
                                placeholder=tr("empty = default branch"),
                                id="f_git_branch_free",
                            ),
                            id="branch_row",
                            classes="row",
                        )
                        yield Static(
                            "", id="branch_note", classes="note", markup=False
                        )
                        yield self._check(
                            "f_install", tr("Install ERPLibre after the clone")
                        )
                        yield self._check(
                            "f_install_os",
                            tr(
                                "Install the system build dependencies"
                                " (make install_os)"
                            ),
                        )
                        yield Static(
                            "", id="build_install_note", classes="note"
                        )
                        yield Static(tr("Run mode"), classes="grouptitle")
                        yield self._radios(
                            "f_runmode",
                            (tr("systemd service"), tr("foreground")),
                        )
                        yield self._input(
                            "f_service", tr("Service name"), "erplibre_<name>"
                        )
                with TabPane(tr("Ports"), id="tab_ports"):
                    with VerticalScroll(classes="pane"):
                        yield self._input("f_http", tr("HTTP port"))
                        yield self._input(
                            "f_longpolling", tr("Longpolling/websocket port")
                        )
                        yield self._check(
                            "f_advanced_ports", tr("Advanced (xmlrpcs)")
                        )
                        yield self._input(
                            "f_xmlrpcs",
                            tr("xmlrpcs port"),
                            tr("empty = not published"),
                        )
                        yield Static("", id="ports_note", classes="note")
                with TabPane(tr("Workers"), id="tab_workers"):
                    with VerticalScroll(classes="pane"):
                        yield self._check(
                            "f_free_tuning",
                            tr("Free input (no questionnaire)"),
                        )
                        with Vertical(id="questionnaire"):
                            yield self._input(
                                "f_q_users", tr("Concurrent users")
                            )
                            yield self._input("f_q_cpu", tr("CPU"))
                            yield self._input(
                                "f_q_ram", tr("RAM (MiB, or 8G)")
                            )
                            yield self._check(
                                "f_q_db_same",
                                tr("Database on the same host"),
                            )
                            yield self._input(
                                "f_q_others",
                                tr("Other Odoo instances on this host"),
                            )
                            yield self._input(
                                "f_q_heavy",
                                tr("Share of heavy requests (0-1)"),
                            )
                            yield self._check(
                                "f_q_long",
                                tr("Long requests (big imports, reports)"),
                            )
                        with Vertical(id="free_tuning"):
                            for key in FREE_KEYS:
                                yield self._input("f_free_" + key, key)
                        yield Static("queue_job", classes="grouptitle")
                        yield self._check(
                            "f_queue_job", tr("Enable queue_job")
                        )
                        yield self._input(
                            "f_qj_channels",
                            tr("queue_job channels"),
                            tr("empty = computed"),
                        )
                        yield Static("", id="tuning_panel", classes="note")
                with TabPane(tr("Web"), id="tab_web"):
                    with VerticalScroll(classes="pane"):
                        yield self._check("f_nginx", tr("nginx vhost"))
                        yield self._check(
                            "f_install_nginx",
                            tr("Install nginx (missing on the host)"),
                        )
                        yield Static(
                            "", id="nginx_install_note", classes="note"
                        )
                        yield self._input(
                            "f_domains",
                            tr("Domains (comma)"),
                            "*.example.test, example.test",
                        )
                        yield Static("", id="domains_note", classes="note")
                        yield self._input(
                            "f_dbfilter", "dbfilter", tr("empty = none")
                        )
                        yield self._check(
                            "f_list_db", tr("Database manager (list_db)")
                        )
                        yield self._input(
                            "f_admin_passwd",
                            tr("Master password"),
                            tr("empty = unchanged"),
                            password=True,
                        )
                        yield Static("", id="web_note", classes="note")
                with TabPane(tr("SSL & DNS"), id="tab_ssl"):
                    with VerticalScroll(classes="pane"):
                        yield Static("", id="ssl_off", classes="note")
                        yield self._row(
                            tr("SSL mode"),
                            Select(
                                [
                                    (tr(label), key)
                                    for key, label in SSL_CHOICES
                                ],
                                value=start["ssl_mode"],
                                allow_blank=False,
                                id="f_ssl",
                            ),
                        )
                        yield Static(
                            "", id="certbot_install_note", classes="note"
                        )
                        yield self._input(
                            "f_cert_email",
                            tr("Email (certbot)"),
                            tr("empty = no email"),
                        )
                        yield self._check(
                            "f_cert_staging", tr("certbot staging (test)")
                        )
                        yield self._input(
                            "f_propagation",
                            tr("DNS propagation seconds"),
                        )
                        yield self._input(
                            "f_cert_path", tr("Certificate (fullchain)")
                        )
                        yield self._input("f_key_path", tr("Private key"))
                        with Vertical(id="cf_box"):
                            yield Static(
                                tr("Cloudflare API key"), classes="grouptitle"
                            )
                            yield self._radios(
                                "f_cfsource",
                                (
                                    tr(".ini file root 600"),
                                    tr("KeePass"),
                                    tr("Environment variable"),
                                ),
                            )
                            yield self._input("f_cf_ini", tr(".ini file"))
                            yield self._input(
                                "f_cf_token",
                                tr("API token"),
                                tr("empty = the .ini file already exists"),
                                password=True,
                            )
                            yield self._input(
                                "f_cf_kdbx", tr("KeePass entry title")
                            )
                            yield self._input(
                                "f_cf_env", tr("Environment variable")
                            )
                            yield Static("", id="cf_note", classes="note")
                        yield Static(tr("DNS record"), classes="grouptitle")
                        yield self._check(
                            "f_dns_record",
                            tr("Create or update the Cloudflare DNS record"),
                        )
                        yield self._input(
                            "f_dns_ipv4",
                            "IPv4 (A)",
                            tr("empty = detect on the target"),
                        )
                        yield self._input(
                            "f_dns_ipv6",
                            "IPv6 (AAAA)",
                            tr("empty = none, auto, or an address"),
                        )
                        yield self._check(
                            "f_dns_proxied", tr("Cloudflare proxy (orange)")
                        )
                with TabPane(tr("Security"), id="tab_security"):
                    with VerticalScroll(classes="pane"):
                        yield from self._security_widgets()
                with TabPane(tr("Plan"), id="tab_plan"):
                    with Vertical(classes="pane"):
                        yield DataTable(id="plan_table", zebra_stripes=True)
                        yield Static("", id="plan_notes", markup=False)
                        with Horizontal(id="plan_buttons"):
                            yield Button(
                                tr("Run"), id="btn_run", variant="success"
                            )
                            yield Button(tr("Save config JSON"), id="btn_save")
                            yield Button(
                                tr("Cancel"), id="btn_cancel", variant="error"
                            )
                with TabPane(tr("Probes"), id="tab_probes"):
                    with Vertical(classes="pane"):
                        yield Static(
                            "", id="probes_note", classes="note", markup=False
                        )
                        yield DataTable(id="probe_table", zebra_stripes=True)

        def _security_widgets(self):
            """L'onglet Sécurité : pare-feu puis fail2ban, chacun derrière
            sa case ; leurs réglages ne s'affichent que case cochée."""
            yield Static("", id="security_off", classes="error")
            yield Static(tr("Firewall"), classes="grouptitle")
            yield self._check("f_fw", tr("Configure the firewall"))
            yield Static("", id="fw_install_note", classes="note")
            with Vertical(id="fw_box"):
                yield self._row(
                    tr("Firewall tool"),
                    Select(
                        backend_choices(ctx),
                        value=start["fw_backend"],
                        allow_blank=False,
                        id="f_fw_backend",
                    ),
                )
                yield Static("", id="fw_ssh_note", classes="note")
                yield self._check(
                    "f_fw_close_odoo", tr("Close the Odoo ports behind nginx")
                )
                yield self._check(
                    "f_fw_ssh_restrict", tr("Restrict SSH to some addresses")
                )
                yield self._input(
                    "f_fw_ssh_allow",
                    tr("Allowed addresses (comma)"),
                    "203.0.113.0/24, 2001:db8::7",
                )
                yield Static(
                    tr(
                        "Only these addresses will reach SSH: keep the"
                        " current one in the list."
                    ),
                    id="fw_lockout_note",
                    classes="error",
                )
                yield self._input(
                    "f_fw_guard_minutes", tr("Guard delay (minutes)")
                )
            yield Static("fail2ban", classes="grouptitle")
            yield self._check("f_f2b", tr("Configure fail2ban"))
            yield Static("", id="f2b_install_note", classes="note")
            with Vertical(id="f2b_box"):
                yield self._check("f_f2b_sshd", tr("sshd jail"))
                yield self._check("f_f2b_odoo", tr("Odoo login jail"))
                yield self._check("f_f2b_nginx", tr("nginx jails"))
                yield self._check(
                    "f_f2b_recidive", tr("recidive jail (long ban)")
                )
                yield self._input("f_f2b_maxretry", tr("Max retries"))
                yield self._input("f_f2b_findtime", tr("Find time (seconds)"))
                yield self._input("f_f2b_bantime", tr("Ban time (seconds)"))
                yield self._input(
                    "f_f2b_recidive_bantime",
                    tr("recidive ban time (seconds)"),
                )
                yield self._input(
                    "f_f2b_ignore",
                    tr("Other addresses never banned (comma)"),
                    "198.51.100.0/24",
                )
                yield self._check(
                    "f_f2b_behind_cdn",
                    tr(
                        "The sites go through a CDN proxy (Cloudflare proxied)"
                    ),
                )
            yield Static("", id="security_note", classes="note")

        # -- images ---------------------------------------------------- #
        def _image_options(self, version):
            return image_choices(tags, version, default_image)

        def _image_value(self, version):
            # `initial_values` a déjà mis en saisie libre une image absente
            # de la liste : le choix de départ en est toujours une option.
            values = [v for _l, v in self._image_options(version)]
            wanted = start.get("image_choice")
            if wanted in values:
                return wanted
            return values[0] if values else FREE

        def _image_free_start(self):
            return str(start.get("image_free") or "")

        def _tags_note(self):
            if ctx.get("tags_error"):
                return tr(
                    "Docker Hub unavailable: {reason}",
                    reason=ctx["tags_error"],
                )
            return tr("{count} tag(s) on Docker Hub", count=len(tags))

        # -- lecture --------------------------------------------------- #
        def values(self):
            v = {}
            for wid, key in inputs.items():
                v[key] = self.query_one("#" + wid, Input).value
            for wid, key in checks.items():
                v[key] = self.query_one("#" + wid, Checkbox).value
            for wid, key in selects.items():
                value = self.query_one("#" + wid, Select).value
                v[key] = None if value is Select.BLANK else value
            for wid, key in radio_keys.items():
                index = self.query_one("#" + wid, RadioSet).pressed_index
                choices = radios[wid]
                v[key] = choices[index] if 0 <= index < len(choices) else None
            v["git_branch"] = resolve_branch(v)
            return v

        # -- mise à jour ----------------------------------------------- #
        def on_mount(self) -> None:
            table = self.query_one("#plan_table", DataTable)
            table.add_columns(
                "#", tr("Flags"), tr("Description"), tr("Command")
            )
            self._fill_probes()
            self._layout(self.size.width)
            self.refresh_all()
            self.initial = {**start, **self.values()}

        def on_resize(self, event) -> None:
            self._layout(event.size.width)

        def _layout(self, width) -> None:
            """Étroit sous NARROW_WIDTH : la vue d'ensemble passe en
            bandeau au-dessus des onglets ; large : en colonne à gauche."""
            main = self.query_one("#main", Container)
            main.set_class(width < NARROW_WIDTH, "narrow")

        def _fill_probes(self) -> None:
            """L'onglet des sondes : une rangée par item du rapport, en
            texte brut (une valeur peut contenir des crochets)."""
            table = self.query_one("#probe_table", DataTable)
            table.add_columns(
                "", tr("Category"), tr("Item"), tr("Value"), tr("Message")
            )
            report = ctx.get("report")
            note = self.query_one("#probes_note", Static)
            if report is None:
                note.update(tr("No probe report"))
                return
            for row in report_rows(report):
                table.add_row(*[Text(cell) for cell in row])
            note.update(
                tr("Probes of {target}", target=target_text(report.target))
            )

        def refresh_all(self) -> None:
            self._sync_mode()
            self._sync_docker()
            self._sync_branch()
            self._sync_build()
            self._sync_ports()
            self._sync_tuning()
            self._sync_web()
            self._sync_ssl()
            self._sync_security()
            self._sync_nav()
            self._sync_overview()

        def _sync_overview(self) -> None:
            """Recalcule la liste de contrôle des réponses du moment et
            l'affiche : colonne, bandeau et panneau détaillé (touche o)."""
            checklist = checklist_of(self.values(), ctx)
            self.checklist = checklist
            self.query_one("#overview", Static).update(
                "\n".join(overview_lines(checklist))
            )
            self.query_one("#overview_strip", Static).update(
                overview_strip(checklist)
            )
            self.query_one("#overview_detail", Static).update(
                "\n".join(overview_lines(checklist, limit=None))
            )

        def _branches(self):
            """La liste des branches si elle vaut pour l'URL du champ
            Git (`listed_branches`), sinon None."""
            url = self.query_one("#f_git_url", Input).value
            return listed_branches(ctx, url)

        def _sync_branch(self) -> None:
            """Liste connue : le Select, et le champ libre seulement pour
            « autre branche ». Liste inconnue, ou lue pour un autre dépôt
            que celui du champ Git : le champ libre seul, et la raison
            sous la ligne."""
            select = self.query_one("#f_git_branch_choice", Select)
            free = self.query_one("#f_git_branch_free", Input)
            known = self._branches() is not None
            select.display = known
            free.display = (not known) or select.value == FREE
            note = ""
            report = ctx.get("report")
            item = report.get("branch.list") if report is not None else None
            if not known:
                if branches is not None:
                    note = tr(
                        "Branch list read for another repository: type the"
                        " branch name, or re-run the probes"
                    )
                elif item is not None and item.message is not None:
                    note = item.message.render(t)
                else:
                    note = tr("Branch list unknown: type the branch name")
            self.query_one("#branch_note", Static).update(note)

        def _sync_branch_options(self, version) -> None:
            """La suggestion suit la version d'Odoo choisie et la liste
            suit le dépôt du champ Git ; la branche choisie reste choisie.
            Une branche qui sort de la liste (autre dépôt) passe dans la
            saisie libre : jamais remplacée en silence par une autre."""
            select = self.query_one("#f_git_branch_choice", Select)
            free = self.query_one("#f_git_branch_free", Input)
            current = select.value
            listed = self._branches()
            suggested = suggested_branch(ctx, version) if listed else None
            options = branch_options(listed, suggested, arch)
            values = [v for _l, v in options]
            if current not in values and current not in (FREE, None):
                if not free.value.strip():
                    free.value = str(current)
                current = FREE
            select.set_options(options)
            select.value = current if current in values else values[0]

        def _show(self, selector, visible) -> None:
            for widget in self.query(selector):
                widget.display = bool(visible)

        def _row_of(self, wid):
            widget = self.query_one("#" + wid)
            parent = widget.parent
            return parent if "row" in parent.classes else widget

        def _show_field(self, wid, visible) -> None:
            self._row_of(wid).display = bool(visible)

        def _sync_mode(self) -> None:
            v = self.values()
            tabs = self.query_one("#tabs", TabbedContent)
            if v["mode"] == "git":
                tabs.show_tab("tab_git")
                tabs.hide_tab("tab_docker")
            else:
                tabs.show_tab("tab_docker")
                tabs.hide_tab("tab_git")
            name = posixpath.basename(v["workspace"].strip().rstrip("/"))
            self.query_one("#f_service", Input).placeholder = (
                "erplibre_" + slug(name)
            )

        def _sync_build(self) -> None:
            """La case « make install_os » et sa ligne : en mode git,
            installation cochée seulement."""
            v = self.values()
            shown = v["mode"] == "git" and bool(v["install"])
            self.query_one("#f_install_os").display = shown
            note = self.query_one("#build_install_note", Static)
            text = build_install_note(v, ctx) if shown else ""
            note.update(text)
            note.display = bool(text)

        def _sync_docker(self) -> None:
            v = self.values()
            build = bool(v["build_local"])
            self.query_one("#f_image", Select).disabled = build
            self._show_field(
                "f_checkout_root", build and not is_local_target(ctx)
            )
            self.query_one("#f_image_free", Input).display = (
                not build and v["image_choice"] == FREE
            )
            note = tr(
                "Odoo options go to ERPLIBRE_ODOO_ARGS in .env; the master"
                " password needs the odoo.conf method."
            )
            if v["config_method"] == "conf":
                note = tr(
                    "The workspace odoo.conf is mounted read-only at"
                    " /etc/odoo/odoo.conf."
                )
            self.query_one("#method_note", Static).update(note)
            default = dl_plan.DeployConfig(
                workspace="/", mode=v["mode"], config_method=v["config_method"]
            ).database_list()
            if self._listdb_auto and default != self._listdb_default:
                self._listdb_default = default
                self.query_one("#f_list_db", Checkbox).value = default

        def _sync_ports(self) -> None:
            v = self.values()
            self._show_field("f_xmlrpcs", v["advanced_ports"])
            messages = port_messages(v, facts, records, record)
            widget = self.query_one("#ports_note", Static)
            if messages:
                widget.set_classes("error")
                widget.update("\n".join(m.render(t) for m in messages))
            else:
                widget.set_classes("ok")
                widget.update(tr("No port conflict"))

        def _sync_tuning(self) -> None:
            v = self.values()
            free = bool(v["free_tuning"])
            self.query_one("#questionnaire").display = not free
            self.query_one("#free_tuning").display = free
            self._show_field("f_qj_channels", v["queue_job"])
            panel = self.query_one("#tuning_panel", Static)
            try:
                tun = tuning_from_form(v, v["odoo_version"] or "18.0")
            except DeployLocalError as err:
                panel.set_classes("error")
                panel.update(err.render(t))
                return
            panel.set_classes("note")
            panel.update("\n".join(tuning_lines(tun)))
            if not free:
                # La saisie libre part du dernier calcul : basculer ne
                # remet pas des valeurs d'Odoo sans rapport avec l'hôte.
                for key, value in free_values(tun).items():
                    field = self.query_one("#f_free_" + key, Input)
                    if field.value != value:
                        field.value = value
                channels = self.query_one("#f_qj_channels", Input)
                if tun.queue_job is not None:
                    channels.placeholder = tun.queue_job.channels

        def _sync_web(self) -> None:
            v = self.values()
            nginx = bool(v["nginx"])
            for wid in ("f_domains",):
                self._show_field(wid, nginx)
            missing = nginx and certificate.nginx_missing(ctx.get("facts"))
            self.query_one("#f_install_nginx").display = missing
            install_note = self.query_one("#nginx_install_note", Static)
            install_note.update(nginx_install_note(v, ctx))
            install_note.display = missing
            domains = parse_domains(v["domains"])
            wildcard = any(is_wildcard(d) for d in domains)
            dbfilter = self.query_one("#f_dbfilter", Input)
            if (
                nginx
                and wildcard
                and dbfilter.value in ("", self._auto_dbfilter)
            ):
                self._auto_dbfilter = WILDCARD_DBFILTER
                if dbfilter.value != WILDCARD_DBFILTER:
                    dbfilter.value = WILDCARD_DBFILTER
            elif (
                not (nginx and wildcard)
                and self._auto_dbfilter
                and dbfilter.value == self._auto_dbfilter
            ):
                self._auto_dbfilter = None
                dbfilter.value = ""
            note = self.query_one("#domains_note", Static)
            suggested = dl_plan.suggest_domains(domains)
            if nginx and suggested != domains:
                note.update(
                    tr(
                        "Suggestion (Enter to apply): {domains}",
                        domains=", ".join(suggested),
                    )
                )
            elif nginx and wildcard:
                note.update(
                    tr("Wildcard: one database per subdomain (dbfilter ^%d$)")
                )
            else:
                note.update("")
            self._show_field("f_admin_passwd", v["list_db"])
            web_note = self.query_one("#web_note", Static)
            if (
                v["mode"] == "docker"
                and v["config_method"] == "compose"
                and v["list_db"]
            ):
                web_note.set_classes("error")
                web_note.update(
                    tr(
                        "With the docker-compose method the database manager"
                        " keeps the image's master password: choose the"
                        " odoo.conf method or disable list_db."
                    )
                )
            elif v["list_db"] and not v["admin_passwd"]:
                web_note.set_classes("error")
                web_note.update(
                    tr(
                        "An exposed database manager needs a master password"
                        " of your own: type one or disable list_db."
                    )
                )
            else:
                web_note.set_classes("note")
                web_note.update("")

        def _sync_ssl(self) -> None:
            v = self.values()
            nginx = bool(v["nginx"])
            mode = v["ssl_mode"] or "none"
            self.query_one("#ssl_off", Static).update(
                ""
                if nginx
                else tr("Enable the nginx vhost in the Web tab first.")
            )
            self.query_one("#f_ssl", Select).disabled = not nginx
            self.query_one("#certbot_install_note", Static).update(
                certbot_install_note(v, ctx)
            )
            certbot = nginx and mode in ("certbot_dns", "certbot_nginx")
            self._show_field("f_cert_email", certbot)
            self.query_one("#f_cert_staging").display = certbot
            self._show_field("f_propagation", nginx and mode == "certbot_dns")
            self._show_field("f_cert_path", nginx and mode == "existing")
            self._show_field("f_key_path", nginx and mode == "existing")
            for wid in ("f_dns_record", "f_dns_proxied"):
                self.query_one("#" + wid).disabled = not nginx
            dns = nginx and bool(v["dns_record"])
            for wid in ("f_dns_ipv4", "f_dns_ipv6"):
                self._show_field(wid, dns)
            self.query_one("#f_dns_proxied").display = dns
            cloudflare = needs_cloudflare(v)
            self.query_one("#cf_box").display = cloudflare
            source = v["cf_source"] or "ini"
            self._show_field("f_cf_ini", cloudflare)
            self._show_field("f_cf_token", cloudflare and source == "ini")
            self._show_field("f_cf_kdbx", cloudflare and source == "kdbx")
            self._show_field("f_cf_env", cloudflare and source == "env")
            note = ""
            if source == "kdbx" and not ctx.get("kdbx_available"):
                note = tr(
                    "KeePass is not unlocked: open it from the menu first."
                )
            elif source == "ini":
                note = "\n".join(cloudflare_ini_help(v["cf_token"]))
            else:
                note = tr("The token is written to the .ini file (root, 600).")
            self.query_one("#cf_note", Static).update(note)

        def _sync_security(self) -> None:
            """Cases désactivées sans état de sécurité ; réglages montrés
            selon les cases ; ports SSH, garde et avertissements recalculés
            sur les réponses du moment."""
            v = self.values()
            security = ctx.get("security")
            available = security is not None
            off = self.query_one("#security_off", Static)
            off.update(
                "" if available else tr("Host security state unavailable")
            )
            off.display = not available
            for wid in ("f_fw", "f_f2b"):
                self.query_one("#" + wid, Checkbox).disabled = not available
            self.query_one("#fw_box").display = available and bool(v["fw"])
            self.query_one("#f2b_box").display = available and bool(v["f2b"])
            restrict = bool(v["fw_ssh_restrict"])
            self._show_field("f_fw_ssh_allow", restrict)
            self.query_one("#fw_lockout_note").display = restrict
            self._show_field(
                "f_fw_guard_minutes", guard_mode_of(ctx) != "none"
            )
            self._show_field("f_f2b_recidive_bantime", v["f2b_recidive"])
            self.query_one("#fw_ssh_note", Static).update(
                "\n".join(ssh_note_lines(ctx))
            )
            fw_note, f2b_note = security_install_notes(v, ctx)
            self.query_one("#fw_install_note", Static).update(fw_note)
            self.query_one("#f2b_install_note", Static).update(f2b_note)
            errors, warnings = security_messages(v, ctx)
            note = self.query_one("#security_note", Static)
            if errors:
                note.set_classes("error")
                note.update("\n".join(m.render(t) for m in errors))
            else:
                note.set_classes("note")
                note.update("\n".join("⚠ " + m.render(t) for m in warnings))

        def _visible_tabs(self):
            mode = self.values()["mode"]
            hidden = (
                "tab_git" if mode != "git" else "tab_docker",
                "tab_probes",
            )
            return [tab for tab in TABS if tab not in hidden]

        def _sync_nav(self) -> None:
            tabs = self.query_one("#tabs", TabbedContent)
            order = self._visible_tabs()
            active = tabs.active
            index = order.index(active) if active in order else 0
            self.query_one("#nav_back", Button).disabled = index == 0
            self.query_one("#nav_next", Button).display = (
                index < len(order) - 1
            )

        # -- plan ------------------------------------------------------ #
        def build_plan(self) -> None:
            """Construit la config puis le plan, et les affiche. Une erreur
            de saisie ou du moteur s'affiche en rouge et désactive Run.

            Tant que la liste de contrôle porte un bloquant, le plan n'est
            pas construit : la note énumère les bloquants et Run reste
            désactivé."""
            table = self.query_one("#plan_table", DataTable)
            notes = self.query_one("#plan_notes", Static)
            run = self.query_one("#btn_run", Button)
            table.clear()
            self.plan = None
            self.cfg = None
            self._sync_overview()
            if self.checklist.blocked:
                notes.set_classes("error")
                notes.update(
                    "\n".join(
                        "❌ " + m.render(t) for m in self.checklist.blocking()
                    )
                )
                run.disabled = True
                return
            v = self.values()
            try:
                cfg = config_from_form(v, ctx)
                self.cfg = cfg
                plan = ctx["build_plan"](cfg)
            except DeployLocalError as err:
                notes.set_classes("error")
                notes.update(err.render(t))
                run.disabled = True
                return
            self.plan = plan
            secret = [cfg.admin_passwd] if cfg.admin_passwd else []
            for row in plan_rows(plan, secret):
                table.add_row(*row)
            lines = [w.render(t) for w in plan.warnings]
            try:
                normalized = cfg.normalized(facts)
                for warning in dl_plan.queue_job_warnings(normalized, records):
                    if warning not in plan.warnings:
                        lines.append(warning.render(t))
            except DeployLocalError:
                pass
            if run_path(plan, ctx["runner"]) == "terminal":
                lines.append(
                    tr(
                        "This plan runs in the terminal (sudo password or"
                        " interactive step)."
                    )
                )
            notes.set_classes("note")
            notes.update(
                "\n".join("⚠ " + line for line in lines)
                if lines
                else tr("No warning")
            )
            run.disabled = False

        def run_plan(self) -> None:
            """Run : le terminal si le plan l'exige, sinon l'exécution dans
            le formulaire, secrets résolus seulement maintenant.

            `resolve_secrets` ne demande rien : un jeton qu'il faudrait
            saisir (coffre KeePass fermé, .ini lisible seulement après
            `sudo -v`) le fait lever. Le formulaire rend alors la main au
            terminal, où l'appelant peut poser la question ; un échec du
            plan reconstruit avec le jeton reste affiché ici."""
            if self.plan is None or self.cfg is None or self.running:
                return
            self._sync_overview()
            if self.checklist.blocked:
                self.build_plan()
                return
            runner = ctx["runner"]
            cfg, plan = self.cfg, self.plan
            # Le plan montré : le terminal le reconfirme s'il en diffère.
            ctx["shown"] = plan.display_lines()
            if run_path(plan, runner) == "terminal":
                self.exit(("terminal", cfg))
                return
            try:
                secrets = dict(ctx["resolve_secrets"](cfg) or {})
            except DeployLocalError:
                self.exit(("terminal", cfg))
                return
            try:
                token = secrets.get("cloudflare")
                if token is not None and accepts_token(ctx["build_plan"]):
                    plan = ctx["build_plan"](cfg, token=token)
            except DeployLocalError as err:
                notes = self.query_one("#plan_notes", Static)
                notes.set_classes("error")
                notes.update(err.render(t))
                return
            if run_path(plan, runner) == "terminal":
                ctx["secrets"] = secrets
                self.exit(("terminal", cfg))
                return
            self.push_screen(ProgressScreen(plan, secrets, cfg))

        def save(self) -> None:
            """Enregistre la config en JSON, sans secret (`save_config`)."""
            try:
                cfg = config_from_form(self.values(), ctx)
            except DeployLocalError as err:
                self.notify(err.render(t), severity="error")
                return
            path = ctx.get("config_path") or default_config_path(cfg)
            try:
                save_config(cfg, path)
            except OSError as err:
                self.notify(
                    tr(
                        "Cannot write {path}: {reason}",
                        path=path,
                        reason=err.strerror or err,
                    ),
                    severity="error",
                )
                return
            self.notify(tr("Configuration saved: {path}", path=path))

        # -- événements ------------------------------------------------ #
        def on_tabbed_content_tab_activated(self, event) -> None:
            if event.pane is not None and event.pane.id == "tab_plan":
                self.build_plan()
            elif event.pane is not None and event.pane.id == "tab_security":
                self._sync_security()
            self._sync_nav()

        def on_radio_set_changed(self, event) -> None:
            wid = event.radio_set.id
            if wid == "f_mode":
                self._sync_mode()
                self._sync_docker()
                self._sync_build()
                self._sync_web()
            elif wid == "f_method":
                self._sync_docker()
                self._sync_web()
            elif wid == "f_cfsource":
                self._sync_ssl()
            self._sync_nav()
            self._sync_overview()

        def on_checkbox_changed(self, event) -> None:
            wid = event.checkbox.id
            if wid == "f_list_db" and event.value != self._listdb_default:
                self._listdb_auto = False
            if wid == "f_dns_proxied" and self._cdn_auto:
                cdn = self.query_one("#f_f2b_behind_cdn", Checkbox)
                if cdn.value != event.value:
                    cdn.value = event.value
            elif wid == "f_f2b_behind_cdn":
                proxied = self.query_one("#f_dns_proxied", Checkbox).value
                if event.value != proxied:
                    self._cdn_auto = False
            if wid == "f_build_local":
                self._sync_docker()
            elif wid == "f_advanced_ports":
                self._sync_ports()
            elif wid in (
                "f_free_tuning",
                "f_queue_job",
                "f_q_db_same",
                "f_q_long",
            ):
                self._sync_tuning()
            elif wid in ("f_install", "f_install_os"):
                self._sync_build()
            elif wid in ("f_nginx", "f_list_db", "f_install_nginx"):
                self._sync_web()
                self._sync_ssl()
            elif wid in ("f_dns_record",):
                self._sync_ssl()
            elif wid.startswith(("f_fw", "f_f2b")):
                self._sync_security()
            self._sync_overview()

        def on_select_changed(self, event) -> None:
            wid = event.select.id
            if wid == "f_version":
                image = self.query_one("#f_image", Select)
                current = image.value
                options = self._image_options(event.value)
                image.set_options(options)
                values = [v for _l, v in options]
                image.value = current if current in values else values[0]
                self._sync_branch_options(event.value)
                self._sync_tuning()
            elif wid == "f_image":
                self._sync_docker()
            elif wid == "f_ssl":
                self._sync_ssl()
            elif wid == "f_fw_backend":
                self._sync_security()
            elif wid == "f_git_branch_choice":
                self._sync_branch()
            self._sync_overview()

        def on_input_changed(self, event) -> None:
            wid = event.input.id or ""
            if wid == "f_workspace":
                self._sync_mode()
                self._sync_ports()
            elif wid in ("f_http", "f_longpolling", "f_xmlrpcs"):
                self._sync_ports()
            elif wid.startswith("f_q_") or wid.startswith("f_free_"):
                self._sync_tuning()
            elif wid == "f_qj_channels":
                self._sync_tuning()
            elif wid in ("f_domains", "f_admin_passwd", "f_cf_token"):
                self._sync_web()
            elif wid == "f_git_url":
                self._sync_branch_options(self.values()["odoo_version"])
                self._sync_branch()
            elif wid == "f_dbfilter":
                if event.value != self._auto_dbfilter:
                    self._auto_dbfilter = None
            elif wid.startswith(("f_fw_", "f_f2b_")):
                self._sync_security()
            self._sync_overview()

        def on_input_submitted(self, event) -> None:
            if event.input.id == "f_domains":
                suggested = dl_plan.suggest_domains(parse_domains(event.value))
                event.input.value = ", ".join(suggested)

        def on_button_pressed(self, event) -> None:
            bid = event.button.id
            if bid == "nav_back":
                self._step(-1)
            elif bid == "nav_next":
                self._step(1)
            elif bid == "btn_run":
                self.run_plan()
            elif bid == "btn_save":
                self.save()
            elif bid == "btn_cancel":
                self.action_cancel()
            elif bid == "btn_reprobe":
                self._leave("reprobe")
            elif bid == "btn_retarget":
                self._leave("retarget")

        def _leave(self, kind) -> None:
            """Ferme Textual pour que le terminal relance les sondes
            (« reprobe ») ou change de cible (« retarget »), en rendant
            les seules réponses modifiées. Refusé pendant une exécution ;
            « retarget » aussi quand un workspace est reconfiguré."""
            if self.running:
                self.notify(
                    tr("A deployment is running: wait for its end."),
                    severity="warning",
                )
                return
            if kind == "retarget" and ctx.get("can_retarget") is False:
                return
            v = self.values()
            edited = edited_keys(v, self.initial, kept_before)
            self.exit((kind, kept_values(v, edited)))

        def _step(self, delta) -> None:
            tabs = self.query_one("#tabs", TabbedContent)
            order = self._visible_tabs()
            index = order.index(tabs.active) if tabs.active in order else 0
            index = max(0, min(len(order) - 1, index + delta))
            tabs.active = order[index]

        # -- actions --------------------------------------------------- #
        def action_show_plan(self) -> None:
            tabs = self.query_one("#tabs", TabbedContent)
            if tabs.active == "tab_plan":
                self.build_plan()
            else:
                tabs.active = "tab_plan"

        def action_save(self) -> None:
            self.save()

        def action_toggle_overview(self) -> None:
            """Touche o : la vue d'ensemble détaillée, pleine largeur, à la
            place des onglets, puis retour aux onglets."""
            self.query_one("#main", Container).toggle_class("detail")

        def action_cancel(self) -> None:
            if self.running:
                self.notify(
                    tr("A deployment is running: wait for its end."),
                    severity="warning",
                )
                return
            self.exit(None)

    app = DeployLocalForm()
    if not run_app:
        return app
    return app.run()
