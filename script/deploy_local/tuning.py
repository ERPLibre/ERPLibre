#!/usr/bin/env python3
# © 2026 TechnoLibre (http://www.technolibre.ca)
# License AGPL-3.0 or later (http://www.gnu.org/licenses/agpl)
"""Réglage d'Odoo : workers, limites et queue_job d'un workspace.

Deux entrées rendent le même `Tuning` : `compute` à partir d'un
questionnaire (utilisateurs, CPU, RAM, base sur le même hôte…) et
`validate_free` à partir d'une saisie libre. `Tuning` se rend ensuite en
clés de la section [options] (`options`) ou en drapeaux de ligne de
commande (`cli_flags`) ; les deux méthodes de configuration d'un
workspace Docker en dépendent.

Sources des règles appliquées :

- documentation d'Odoo, *Administration › On-premise › Deploying Odoo ›
  Builtin server*, sections *Worker number calculation* et *Memory size
  calculation* : `workers = 2 × CPU + 1` (les threads cron comptent
  dedans), un worker sert environ 6 utilisateurs concurrents, et la
  mémoire s'estime à 80 % de requêtes légères d'environ 150 Mo et 20 % de
  requêtes lourdes d'environ 1 Go par worker ;
- valeurs par défaut d'Odoo 18 (`odoo/tools/config.py`) :
  `max_cron_threads=2`, `limit_memory_soft=2048 MiB`,
  `limit_memory_hard=2560 MiB`, `limit_time_cpu=60`,
  `limit_time_real=120`, `limit_request=65536` (8192 jusqu'à Odoo 16) ;
- README du module OCA `queue_job`, *Job Runner Configuration
  Parameters* : `server_wide_modules` doit contenir `queue_job` ; la
  section [queue_job] porte `channels`, `host`, `port`, `scheme`, et les
  variables `ODOO_QUEUE_JOB_CHANNELS/HOST/PORT/SCHEME` en sont
  l'équivalent ; l'hôte vaut par défaut `http_interface` puis
  `localhost`, le port `http_port`. Le jobrunner fonctionne avec
  `workers > 1` ; le mode threadé (`workers = 0`) fonctionne aussi mais
  ne vise pas la production. Il surveille toutes les bases de son
  PostgreSQL, quel que soit `dbfilter` : seul `db_name` le restreint.

Le module n'emploie que la bibliothèque standard et reste compatible
Python 3.8.
"""

from __future__ import annotations

import math
import re
from dataclasses import dataclass, field
from typing import Dict, List, Optional

from .common import (
    Message,
    ValidationError,
    check_ip,
    is_valid_domain,
    is_valid_port,
    odoo_major,
)

LIGHT_WORKER_MB = 150
HEAVY_WORKER_MB = 1024
USERS_PER_WORKER = 6
OS_RESERVE_MB = 512
DB_RESERVE_MIN_MB = 1024
DB_RESERVE_RATIO = 0.25
SOFT_MIN_MB, SOFT_MAX_MB = 1024, 2048
HARD_RATIO, HARD_MAX_MB = 1.25, 2560
MIB = 1024 * 1024
GIB = 1024 * MIB

# Au-delà, une saisie libre est une faute de frappe plutôt qu'un réglage.
MAX_WORKERS = 256

# Les clés de [options] que porte un Tuning, dans l'ordre d'écriture.
OPTION_KEYS = (
    "workers",
    "max_cron_threads",
    "limit_memory_soft",
    "limit_memory_hard",
    "limit_time_cpu",
    "limit_time_real",
    "limit_request",
)
SIZE_KEYS = ("limit_memory_soft", "limit_memory_hard")

# Les modules que queue_job exige au chargement du serveur.
QUEUE_JOB_MODULES = ("base", "web", "queue_job")

QUEUE_JOB_SCHEMES = ("http", "https")

_SIZE_RE = re.compile(
    r"^\s*(?P<num>\d+(?:\.\d+)?)\s*(?P<unit>[kmgt]?)(?:i?b)?\s*$",
    re.IGNORECASE,
)
_SIZE_FACTORS = {"": 1, "k": 1024, "m": MIB, "g": GIB, "t": 1024 * GIB}

# Un canal queue_job : « root » ou « root.sous.canal », sa capacité, puis
# des options facultatives (« throttle=2 », « sequential »).
_CHANNEL_RE = re.compile(r"^root(\.[A-Za-z0-9_-]+)*:\d+(:[a-z_=0-9]+)*$")


# --------------------------------------------------------------------------- #
# Conversion des saisies
# --------------------------------------------------------------------------- #
def _as_int(name: str, value, minimum: int = 0) -> int:
    """`value` en entier ≥ `minimum`, sinon ValidationError.

    Une chaîne de chiffres est acceptée (saisie d'un formulaire), un booléen
    ou un nombre à virgule non entier non.
    """
    if isinstance(value, bool):
        raise ValidationError(
            "Invalid value for {name}: {value}", name=name, value=value
        )
    if isinstance(value, float):
        if value != int(value):
            raise ValidationError(
                "Invalid value for {name}: {value}", name=name, value=value
            )
        value = int(value)
    try:
        number = int(str(value).strip())
    except (TypeError, ValueError):
        raise ValidationError(
            "Invalid value for {name}: {value}", name=name, value=value
        ) from None
    if number < minimum:
        raise ValidationError(
            "{name} must be at least {minimum}",
            name=name,
            minimum=minimum,
        )
    return number


def _as_bool(name: str, value) -> bool:
    """Un booléen, ou sa forme texte (true/false, yes/no, 1/0, on/off)."""
    if isinstance(value, bool):
        return value
    if isinstance(value, int) and value in (0, 1):
        return bool(value)
    text = str(value).strip().lower()
    if text in ("1", "true", "yes", "on", "y"):
        return True
    if text in ("0", "false", "no", "off", "n", ""):
        return False
    raise ValidationError(
        "Invalid value for {name}: {value}", name=name, value=value
    )


def parse_size(text) -> int:
    """Une taille en octets : « 2G », « 2048M », « 1.5GiB », « 2147483648 ».

    Les unités sont binaires (K = 1024) ; « B », « iB » et la casse sont
    indifférents. Un nombre sans unité est un nombre d'octets entier. Un
    entier Python passe tel quel s'il est positif.
    """
    if isinstance(text, bool):
        raise ValidationError("Invalid size: {value}", value=text)
    if isinstance(text, int):
        if text < 0:
            raise ValidationError("Invalid size: {value}", value=text)
        return text
    match = _SIZE_RE.match(str(text or ""))
    if not match:
        raise ValidationError("Invalid size: {value}", value=text)
    number, unit = match.group("num"), match.group("unit").lower()
    if not unit and "." in number:
        raise ValidationError("Invalid size: {value}", value=text)
    return int(round(float(number) * _SIZE_FACTORS[unit]))


def format_size(nbytes: int) -> str:
    """Une taille lisible : « 2.0 GiB », « 640 MiB », « 512 KiB », « 7 B ».

    Le GiB n'est employé qu'à un dixième exact près : 1280 MiB reste
    « 1280 MiB » plutôt qu'un « 1.2 GiB » arrondi qui ne se relit pas.
    """
    nbytes = int(nbytes)
    if nbytes >= GIB:
        tenths = round(nbytes / GIB, 1)
        if int(round(tenths * GIB)) == nbytes:
            return f"{tenths:.1f} GiB"
    for factor, unit in ((MIB, "MiB"), (1024, "KiB")):
        if nbytes >= factor:
            if nbytes % factor == 0:
                return f"{nbytes // factor} {unit}"
            return f"{nbytes / factor:.1f} {unit}"
    return f"{nbytes} B"


def defaults_for(odoo_version: str) -> Dict[str, int]:
    """Les valeurs par défaut d'Odoo pour les clés de OPTION_KEYS.

    `workers` vaut 0, le défaut d'Odoo (mode threadé) ; `validate_free`
    en retient un autre pour une saisie qui l'omet.
    """
    major = odoo_major(odoo_version)
    return {
        "workers": 0,
        "max_cron_threads": 2,
        "limit_memory_soft": 2048 * MIB,
        "limit_memory_hard": 2560 * MIB,
        "limit_time_cpu": 60,
        "limit_time_real": 120,
        "limit_request": 65536 if major >= 17 else 8192,
    }


# --------------------------------------------------------------------------- #
# queue_job
# --------------------------------------------------------------------------- #
def _channel_name(name: str) -> str:
    """Le nom complet que queue_job donne à un canal : « foo » → root.foo."""
    name = name.strip()
    if name != "root" and not name.startswith("root."):
        name = f"root.{name}"
    return name


def validate_channels(text: str) -> str:
    """Les canaux queue_job normalisés, séparés par des virgules.

    Le texte se découpe aux virgules et aux sauts de ligne. Chaque entrée
    `nom:capacité[:option…]` voit les espaces retirés autour de ses
    parties et un nom court préfixé de « root. », comme queue_job le lit.
    """
    items = []
    for raw in re.split(r"[,\n]", str(text or "")):
        if not raw.strip():
            continue
        parts = [part.strip() for part in raw.split(":")]
        parts[0] = _channel_name(parts[0])
        item = ":".join(parts)
        if not _CHANNEL_RE.match(item):
            raise ValidationError(
                "Invalid queue_job channel: {value}", value=raw.strip()
            )
        items.append(item)
    if not items:
        raise ValidationError("Invalid queue_job channel: {value}", value="")
    return ",".join(items)


def _check_queue_job_host(host: str) -> str:
    """Une adresse IP, « localhost » ou un nom DNS sans joker."""
    host = str(host).strip()
    if host == "localhost" or is_valid_domain(host, allow_wildcard=False):
        return host
    try:
        return check_ip(host)
    except ValidationError:
        raise ValidationError(
            "Invalid queue_job host: {value}", value=host
        ) from None


@dataclass
class QueueJobSettings:
    """Les réglages du jobrunner de queue_job.

    `host`, `port` et `scheme` restent None tant que l'opérateur ne les
    donne pas : queue_job vise alors l'interface et le port HTTP de
    l'Odoo qui le porte, ce qui reste juste quand les ports changent.
    """

    enabled: bool = True
    channels: str = "root:1"
    host: Optional[str] = None
    port: Optional[int] = None
    scheme: Optional[str] = None

    def validate(self) -> "QueueJobSettings":
        """Normalise les champs en place et rend self, sinon lève."""
        self.enabled = _as_bool("queue_job", self.enabled)
        self.channels = validate_channels(self.channels)
        if self.host in ("", None):
            self.host = None
        else:
            self.host = _check_queue_job_host(self.host)
        if self.port in ("", None):
            self.port = None
        elif not is_valid_port(self.port):
            raise ValidationError(
                "Invalid port for {role}: {port}",
                role="queue_job",
                port=self.port,
            )
        else:
            self.port = int(self.port)
        if self.scheme in ("", None):
            self.scheme = None
        elif self.scheme not in QUEUE_JOB_SCHEMES:
            raise ValidationError(
                "Invalid queue_job scheme: {value}", value=self.scheme
            )
        return self

    def conf_section(self) -> Dict[str, str]:
        """Les clés de la section [queue_job], seulement celles fixées."""
        section = {"channels": self.channels}
        if self.host:
            section["host"] = self.host
        if self.port:
            section["port"] = str(self.port)
        if self.scheme:
            section["scheme"] = self.scheme
        return section

    def env(self) -> Dict[str, str]:
        """Les variables ODOO_QUEUE_JOB_*, seulement celles fixées."""
        return {
            f"ODOO_QUEUE_JOB_{key.upper()}": value
            for key, value in self.conf_section().items()
        }

    def to_dict(self) -> dict:
        return {
            "enabled": self.enabled,
            "channels": self.channels,
            "host": self.host,
            "port": self.port,
            "scheme": self.scheme,
        }

    @classmethod
    def from_dict(cls, data: Optional[dict]) -> "QueueJobSettings":
        data = data or {}
        known = ("enabled", "channels", "host", "port", "scheme")
        return cls(**{k: data[k] for k in known if k in data})


def default_queue_job(workers: int) -> QueueJobSettings:
    """queue_job à « root:N », N = la moitié des workers, au moins 1.

    N reste sous `workers` : un canal qui occupe tous les workers laisse
    les utilisateurs sans réponse pendant une file de travaux.
    """
    workers = int(workers)
    capacity = max(1, min(workers - 1, math.ceil(workers / 2)))
    return QueueJobSettings(enabled=True, channels=f"root:{capacity}")


# --------------------------------------------------------------------------- #
# Tuning
# --------------------------------------------------------------------------- #
@dataclass
class Tuning:
    """Le réglage d'Odoo d'un workspace ; tailles mémoire en octets."""

    workers: int
    max_cron_threads: int
    limit_memory_soft: int
    limit_memory_hard: int
    limit_time_cpu: int
    limit_time_real: int
    limit_request: int
    queue_job: Optional[QueueJobSettings] = None
    notes: List[Message] = field(default_factory=list)

    @property
    def queue_job_enabled(self) -> bool:
        return bool(self.queue_job and self.queue_job.enabled)

    def options(self) -> Dict[str, str]:
        """Les clés de [options], en texte.

        `server_wide_modules` n'en fait pas partie : odoo_conf le fusionne
        avec la valeur existante au lieu de l'écraser.
        """
        return {key: str(int(getattr(self, key))) for key in OPTION_KEYS}

    def cli_flags(self) -> List[str]:
        """Les mêmes réglages en drapeaux d'odoo-bin (« --workers=4 »…).

        `--load` s'y ajoute quand queue_job est actif : sur la ligne de
        commande, il n'y a pas de valeur existante à fusionner.
        """
        flags = [
            f"--{key.replace('_', '-')}={value}"
            for key, value in self.options().items()
        ]
        if self.queue_job_enabled:
            flags.append("--load=" + ",".join(QUEUE_JOB_MODULES))
        return flags

    def to_dict(self) -> dict:
        data = {key: getattr(self, key) for key in OPTION_KEYS}
        data["queue_job"] = (
            self.queue_job.to_dict() if self.queue_job else None
        )
        data["notes"] = [note.to_dict() for note in self.notes]
        return data

    @classmethod
    def from_dict(cls, data: dict) -> "Tuning":
        kwargs = {
            key: _as_int(key, data[key]) for key in OPTION_KEYS if key in data
        }
        missing = [key for key in OPTION_KEYS if key not in kwargs]
        if missing:
            raise ValidationError(
                "Missing tuning option: {name}", name=", ".join(missing)
            )
        queue_job = data.get("queue_job")
        return cls(
            queue_job=(
                QueueJobSettings.from_dict(queue_job) if queue_job else None
            ),
            notes=[Message.from_dict(n) for n in data.get("notes") or ()],
            **kwargs,
        )


# --------------------------------------------------------------------------- #
# Questionnaire
# --------------------------------------------------------------------------- #
@dataclass
class Questionnaire:
    """Ce que l'opérateur sait de la charge et de l'hôte.

    Les menus préremplissent `cpu_count` et `ram_mb` depuis HostFacts.
    `other_instances` compte les AUTRES Odoo qui partagent l'hôte : CPU et
    RAM disponibles se divisent entre 1 + other_instances.
    """

    concurrent_users: int = 10
    cpu_count: int = 2
    ram_mb: int = 4096
    db_on_same_host: bool = True
    other_instances: int = 0
    heavy_ratio: float = 0.2
    long_requests: bool = False
    queue_job: bool = True
    odoo_version: str = "18.0"

    def validate(self) -> "Questionnaire":
        """Normalise les champs en place et rend self, sinon lève."""
        self.concurrent_users = _as_int(
            "concurrent_users", self.concurrent_users, 1
        )
        self.cpu_count = _as_int("cpu_count", self.cpu_count, 1)
        self.ram_mb = _as_int("ram_mb", self.ram_mb, 1)
        self.other_instances = _as_int(
            "other_instances", self.other_instances, 0
        )
        self.db_on_same_host = _as_bool(
            "db_on_same_host", self.db_on_same_host
        )
        self.long_requests = _as_bool("long_requests", self.long_requests)
        self.queue_job = _as_bool("queue_job", self.queue_job)
        try:
            ratio = float(self.heavy_ratio)
        except (TypeError, ValueError):
            ratio = -1.0
        if isinstance(self.heavy_ratio, bool) or not 0.0 <= ratio <= 1.0:
            raise ValidationError(
                "Invalid value for {name}: {value}",
                name="heavy_ratio",
                value=self.heavy_ratio,
            )
        self.heavy_ratio = ratio
        self.odoo_version = str(self.odoo_version).strip()
        odoo_major(self.odoo_version)
        return self

    def to_dict(self) -> dict:
        return {
            "concurrent_users": self.concurrent_users,
            "cpu_count": self.cpu_count,
            "ram_mb": self.ram_mb,
            "db_on_same_host": self.db_on_same_host,
            "other_instances": self.other_instances,
            "heavy_ratio": self.heavy_ratio,
            "long_requests": self.long_requests,
            "queue_job": self.queue_job,
            "odoo_version": self.odoo_version,
        }

    @classmethod
    def from_dict(cls, data: Optional[dict]) -> "Questionnaire":
        data = data or {}
        known = cls.__dataclass_fields__
        return cls(**{k: v for k, v in data.items() if k in known}).validate()


def compute(q: Questionnaire) -> Tuning:
    """Le Tuning recommandé pour un questionnaire.

    Les workers sont le besoin des utilisateurs (un worker pour
    USERS_PER_WORKER), borné par le budget de l'hôte : le plus petit de la
    règle CPU (2 × CPU + 1) et de la RAM disponible divisée par la mémoire
    moyenne d'un worker, moins les threads cron qui comptent dans ce
    budget. Deux workers au moins : un seul bloquerait le longpolling.
    La RAM disponible retire une réserve pour le système et, quand la base
    tourne sur le même hôte, une réserve pour PostgreSQL. Les limites
    mémoire partagent cette RAM entre workers et threads cron, bornées par
    les valeurs d'Odoo.
    """
    q.validate()
    notes: List[Message] = []
    share = 1 + q.other_instances
    heavy = q.heavy_ratio
    per_worker_mb = (1 - heavy) * LIGHT_WORKER_MB + heavy * HEAVY_WORKER_MB
    db_reserve = (
        max(DB_RESERVE_MIN_MB, q.ram_mb * DB_RESERVE_RATIO)
        if q.db_on_same_host
        else 0
    )
    available_mb = max(0, q.ram_mb - OS_RESERVE_MB - db_reserve) / share
    cpu_limit = math.floor(2 * (q.cpu_count / share) + 1)
    ram_limit = math.floor(available_mb / per_worker_mb)
    need = math.ceil(q.concurrent_users / USERS_PER_WORKER)
    cron = 1 if q.concurrent_users <= 50 else 2
    budget = min(cpu_limit, ram_limit) - cron
    workers = max(2, min(need, budget))

    notes.append(Message("Users need {need} workers", {"need": need}))
    if budget < 2:
        notes.append(
            Message(
                "Host below the recommended budget: {workers} workers "
                "kept anyway",
                {"workers": workers, "budget": budget},
            )
        )
    elif need > budget:
        if cpu_limit <= ram_limit:
            notes.append(
                Message(
                    "Workers limited by CPU: {limit}", {"limit": cpu_limit}
                )
            )
        else:
            notes.append(
                Message(
                    "Workers limited by RAM: {limit}", {"limit": ram_limit}
                )
            )

    raw_soft_mb = available_mb / (workers + cron)
    soft_mb = min(max(raw_soft_mb, SOFT_MIN_MB), SOFT_MAX_MB)
    if raw_soft_mb < SOFT_MIN_MB:
        notes.append(
            Message(
                "Memory limits exceed the RAM available per worker: "
                "{available} MiB",
                {"available": int(raw_soft_mb)},
            )
        )
    soft_mb = int(round(soft_mb))
    hard_mb = min(int(round(soft_mb * HARD_RATIO)), HARD_MAX_MB)
    time_cpu, time_real = (600, 1200) if q.long_requests else (60, 120)
    limit_request = 65536 if odoo_major(q.odoo_version) >= 17 else 8192

    return Tuning(
        workers=workers,
        max_cron_threads=cron,
        limit_memory_soft=soft_mb * MIB,
        limit_memory_hard=hard_mb * MIB,
        limit_time_cpu=time_cpu,
        limit_time_real=time_real,
        limit_request=limit_request,
        queue_job=default_queue_job(workers) if q.queue_job else None,
        notes=notes,
    )


def validate_free(
    values: Dict[str, object],
    odoo_version: str = "18.0",
    queue_job: Optional[QueueJobSettings] = None,
) -> Tuning:
    """Un Tuning tiré d'une saisie libre, vérifiée.

    Une clé absente, None ou vide prend le défaut d'Odoo, sauf `workers`
    qui vaut 2 : un formulaire qui l'omet vise un serveur multi-processus.
    Les tailles mémoire acceptent les unités de `parse_size`. Une clé
    inconnue est refusée plutôt qu'ignorée en silence.
    """
    values = dict(values or {})
    unknown = sorted(set(values) - set(OPTION_KEYS))
    if unknown:
        raise ValidationError(
            "Unknown tuning option: {name}", name=", ".join(unknown)
        )
    defaults = defaults_for(odoo_version)
    defaults["workers"] = 2
    result = {}
    for key in OPTION_KEYS:
        value = values.get(key)
        if value is None or (isinstance(value, str) and not value.strip()):
            result[key] = defaults[key]
        elif key in SIZE_KEYS:
            result[key] = parse_size(value)
        else:
            result[key] = _as_int(key, value)

    if result["workers"] > MAX_WORKERS:
        raise ValidationError(
            "{name} must be at most {maximum}",
            name="workers",
            maximum=MAX_WORKERS,
        )
    if result["limit_request"] < 1:
        raise ValidationError(
            "{name} must be at least {minimum}",
            name="limit_request",
            minimum=1,
        )
    if result["limit_memory_soft"] > result["limit_memory_hard"]:
        raise ValidationError(
            "limit_memory_soft must not exceed limit_memory_hard"
        )
    if result["limit_time_real"] < result["limit_time_cpu"]:
        raise ValidationError(
            "limit_time_real must be at least limit_time_cpu"
        )
    if queue_job is not None:
        queue_job.validate()

    notes: List[Message] = []
    if result["workers"] == 0 and queue_job and queue_job.enabled:
        notes.append(
            Message("Threaded mode (workers = 0) is not for production")
        )
    if result["workers"] == 1:
        notes.append(Message("A single worker blocks longpolling"))
    return Tuning(queue_job=queue_job, notes=notes, **result)
