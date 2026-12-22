#!/usr/bin/env python3
# © 2026 TechnoLibre (http://www.technolibre.ca)
# License AGPL-3.0 or later (http://www.gnu.org/licenses/agpl)
"""Relever l'épinglage d'ERPNext : les étiquettes d'une série, ensemble.

    python3 script/erpnext/pin.py show   [--series 16]
    python3 script/erpnext/pin.py update [--series 16] [--dry-run | --apply]

show dit l'épinglage de la série et la dernière étiquette v<série>.x.y de
frappe, d'erpnext et de chaque application optionnelle épinglée, lue par
« git ls-remote --tags » sur GitHub. Les préversions (-beta, -rc) ne
comptent pas ; une étiquette annotée se résout par sa forme pelée ^{}, qui
nomme le commit.

update vise un ensemble compatible, jamais plus ancien que l'épinglage :
la dernière étiquette de frappe ; puis, d'erpnext et de chaque application
optionnelle, la plus récente dont [tool.bench.frappe-dependencies] de
pyproject.toml (la contrainte que bench vérifie à bench get-app) admet les
versions de frappe et d'erpnext retenues, MAX_TRIES étiquettes au plus. Il
relit aussi, dans les manifestes de DEPENDENCY_FILES à ces étiquettes, les
dépôts que l'installation clone en plus des applications
(git_dependencies : « git+https://github.com/… » de package.json et
« @ git+https://github.com/…@ » de pyproject.toml) et les archives que
yarn télécharge (tarball_dependencies : « github:<org>/<nom>#<commit> »).
Les dépendances git d'une application optionnelle que nul manifeste ne
déclare (frappe/whatsapp, que la construction du frontal de crm clone)
restent celles du fichier.

Sans --apply (ou avec --dry-run), update montre le diff de
conf/supported_version_erpnext.json et n'écrit rien ; --apply l'écrit,
au format du fichier, après l'avoir relu par lib_erpnext.parse_pin. Les
versions de bench, de Python, de Node, de yarn, de MariaDB et les outils
partagés (uv, nvm) ne bougent pas ici : ils se changent à la main, une
fois éprouvés.

Codes de sortie : 0 rien à faire ou écrit, 1 refus, 2 épinglage
illisible, 3 (PENDING) des changements montrés et non écrits.
"""

import argparse
import copy
import difflib
import json
import os
import re
import subprocess
import sys
import urllib.error
import urllib.request

new_path = os.path.normpath(
    os.path.join(os.path.dirname(__file__), "..", "..")
)
if new_path not in sys.path:
    sys.path.append(new_path)

from script.erp_common.steps import t  # noqa: E402
from script.erpnext import lib_erpnext  # noqa: E402

ROOT = new_path
RAW = "https://raw.githubusercontent.com/frappe/{app}/{tag}/{path}"

# Code de sortie d'un essai à blanc qui a trouvé quoi changer.
PENDING = 3

# Étiquettes essayées au plus pour une application, de la plus récente à
# la plus ancienne, avant de dire qu'aucune ne s'accorde.
MAX_TRIES = 10

# Largeur des lignes du fichier d'épinglage, celle de prettier : une liste
# courte tient sur une ligne, une liste plus longue en prend une par valeur.
WIDTH = 80

# Les manifestes de chaque application où se déclarent ses dépendances
# git et ses archives yarn, chemins relatifs à la racine de son dépôt.
DEPENDENCY_FILES = {
    "frappe": (
        "pyproject.toml",
        "package.json",
        "island-toolchain/package.json",
        "ui/package.json",
        "studio/frontend/package.json",
        "flow/package.json",
        "flow/harness/pyproject.toml",
        "flow/harness/ui/package.json",
        "flow/harness/ui/app/package.json",
        "flow/harness/ui/core/package.json",
    ),
    "erpnext": (
        "pyproject.toml",
        "package.json",
        "islands/package.json",
        "banking/package.json",
    ),
    "hrms": (
        "pyproject.toml",
        "package.json",
        "frontend/package.json",
        "islands/package.json",
        "roster/package.json",
    ),
    "crm": ("pyproject.toml", "package.json", "frontend/package.json"),
    "payments": ("pyproject.toml", "package.json"),
}

# Sections de package.json dont les valeurs nomment des paquets.
_NPM_SECTIONS = (
    "dependencies",
    "devDependencies",
    "optionalDependencies",
    "peerDependencies",
)
_GIT_NPM = re.compile(
    r"^git\+https://github\.com/([A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+?)"
    r"(?:\.git)?(?:#.*)?$"
)
_TARBALL_NPM = re.compile(
    r"^github:([A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+)#([0-9a-f]{40})$"
)
_GIT_PY = re.compile(
    r"@\s*git\+https://github\.com/([A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+?)"
    r"(?:\.git)?@"
)
_DEP_LINE = re.compile(r'^([A-Za-z0-9_.-]+)\s*=\s*"([^"]*)"$')
_SPEC = re.compile(r"^\s*(>=|<=|==|!=|>|<)\s*v?([0-9]+(?:\.[0-9]+)*)\s*$")


class PinUpdateError(Exception):
    """Le relevé ne peut pas aboutir ; le message dit pourquoi."""


def _tuple(tag):
    return tuple(int(p) for p in tag.lstrip("v").split("."))


def series_tags(ls_remote, series):
    """{étiquette: commit} des étiquettes v<série>.x.y de la sortie de
    « git ls-remote --tags » : la forme pelée ^{} d'une étiquette annotée
    prime, elle nomme le commit."""
    pattern = re.compile(
        r"^refs/tags/(v%s\.[0-9]+\.[0-9]+)(\^\{\})?$" % series
    )
    found, peeled = {}, {}
    for line in (ls_remote or "").splitlines():
        sha, _tab, ref = line.partition("\t")
        m = pattern.match(ref.strip())
        if not m or not re.fullmatch(r"[0-9a-f]{40}", sha.strip()):
            continue
        (peeled if m.group(2) else found)[m.group(1)] = sha.strip()
    found.update(peeled)
    return found


def newest_first(tags, floor=None):
    """Les étiquettes de `tags`, la plus récente d'abord, aucune plus
    ancienne que `floor`."""
    out = sorted(tags, key=_tuple, reverse=True)
    if floor:
        out = [tag for tag in out if _tuple(tag) >= _tuple(floor)]
    return out


def frappe_dependencies(text):
    """{application: contrainte} de la section
    [tool.bench.frappe-dependencies] du pyproject.toml `text`, {} sans la
    section. Seules ses lignes « nom = "contrainte" » se lisent : la
    section n'en porte pas d'autres, et la bibliothèque TOML du Python
    n'existe qu'à partir de 3.11."""
    deps, inside = {}, False
    for line in (text or "").splitlines():
        stripped = line.split("#", 1)[0].strip()
        if stripped.startswith("["):
            inside = stripped == "[tool.bench.frappe-dependencies]"
            continue
        m = _DEP_LINE.match(stripped) if inside else None
        if m:
            deps[m.group(1)] = m.group(2)
    return deps


def satisfies(tag, spec):
    """Vrai si la version de l'étiquette `tag` tient dans `spec`
    (« >=16.60.0,<17.0.0 ») ; lève PinUpdateError pour une contrainte que
    ces opérateurs ne lisent pas."""
    have = _tuple(tag)
    ops = {
        ">=": lambda a, b: a >= b,
        "<=": lambda a, b: a <= b,
        ">": lambda a, b: a > b,
        "<": lambda a, b: a < b,
        "==": lambda a, b: a == b,
        "!=": lambda a, b: a != b,
    }
    for part in (spec or "").split(","):
        if not part.strip():
            continue
        m = _SPEC.match(part)
        if not m:
            raise PinUpdateError(t("Constraint %r unreadable.") % spec)
        want = tuple(int(p) for p in m.group(2).split("."))
        width = max(len(have), len(want))
        a = have + (0,) * (width - len(have))
        b = want + (0,) * (width - len(want))
        if not ops[m.group(1)](a, b):
            return False
    return True


def manifest_dependencies(path, text):
    """(dépôts git, archives yarn) que déclare le manifeste `text` de
    chemin `path` : « org/nom » en minuscules, « org/nom#commit »."""
    git, tarballs = set(), set()
    if text is None:
        return git, tarballs
    if path.endswith("pyproject.toml"):
        git.update(m.lower() for m in _GIT_PY.findall(text))
        return git, tarballs
    try:
        data = json.loads(text)
    except ValueError as e:
        raise PinUpdateError(f"{path}: {e}") from e
    for section in _NPM_SECTIONS:
        values = data.get(section) if isinstance(data, dict) else None
        for value in (values or {}).values():
            if not isinstance(value, str):
                continue
            m = _GIT_NPM.match(value)
            if m:
                git.add(m.group(1).lower())
            m = _TARBALL_NPM.match(value)
            if m:
                tarballs.add(f"{m.group(1).lower()}#{m.group(2)}")
    return git, tarballs


def dump_pin(value, indent=0, key_len=0):
    """Le texte JSON de `value` au format du fichier d'épinglage :
    indentation 4, une liste de valeurs simples sur une ligne quand elle
    tient dans WIDTH colonnes."""
    pad = " " * indent
    if isinstance(value, dict):
        if not value:
            return "{}"
        inner = []
        for key, item in value.items():
            prefix = " " * (indent + 4) + json.dumps(key) + ": "
            inner.append(prefix + dump_pin(item, indent + 4, len(prefix)))
        return "{\n" + ",\n".join(inner) + "\n" + pad + "}"
    if isinstance(value, list):
        if not value:
            return "[]"
        flat = "[" + ", ".join(json.dumps(v) for v in value) + "]"
        simple = all(not isinstance(v, (dict, list)) for v in value)
        if simple and key_len + len(flat) + 1 <= WIDTH:
            return flat
        lines = [
            " " * (indent + 4) + dump_pin(v, indent + 4, indent + 4)
            for v in value
        ]
        return "[\n" + ",\n".join(lines) + "\n" + pad + "]"
    return json.dumps(value, ensure_ascii=False)


class Network:
    """git ls-remote et raw.githubusercontent.com ; les tests passent un
    objet aux mêmes méthodes."""

    def tags(self, app):
        """La sortie de « git ls-remote --tags » du dépôt de `app`, ou
        None."""
        try:
            r = subprocess.run(
                ["git", "ls-remote", "--tags", lib_erpnext.app_url(app)],
                capture_output=True,
                text=True,
                timeout=120,
            )
        except (OSError, subprocess.SubprocessError):
            return None
        return r.stdout if r.returncode == 0 else None

    def raw(self, app, tag, path):
        """Le texte de `path` du dépôt de `app` à `tag`, None quand le
        fichier n'existe pas (404) ; lève OSError pour toute autre
        erreur."""
        url = RAW.format(app=app, tag=tag, path=path)
        try:
            with urllib.request.urlopen(url, timeout=60) as resp:
                return resp.read().decode("utf-8", "replace")
        except urllib.error.HTTPError as e:
            if e.code == 404:
                return None
            raise


class Reader:
    """Les lectures d'un relevé, chacune faite une fois."""

    def __init__(self, net, series):
        self.net, self.series = net, series
        self.files = {}

    def tags(self, app):
        found = series_tags(self.net.tags(app), self.series)
        if not found:
            raise PinUpdateError(
                t("Cannot read the %s tags of series %s.") % (app, self.series)
            )
        return found

    def raw(self, app, tag, path):
        key = (app, tag, path)
        if key not in self.files:
            try:
                self.files[key] = self.net.raw(app, tag, path)
            except OSError as e:
                raise PinUpdateError(
                    t("Cannot read %s: %s") % (f"{app} {tag} {path}", e)
                ) from e
        return self.files[key]


def choose(reader, app, floor, chosen):
    """{"tag", "commit"} de la plus récente étiquette de `app`, pas plus
    ancienne que `floor`, dont les contraintes admettent `chosen`
    ({application: étiquette} déjà retenues) ; MAX_TRIES essais."""
    tags = reader.tags(app)
    for tag in newest_first(tags, floor)[:MAX_TRIES]:
        deps = frappe_dependencies(reader.raw(app, tag, "pyproject.toml"))
        if all(
            satisfies(chosen[dep], spec)
            for dep, spec in deps.items()
            if dep in chosen
        ):
            return {"tag": tag, "commit": tags[tag]}
    raise PinUpdateError(
        t("No %s release of series %s fits %s.")
        % (
            app,
            reader.series,
            ", ".join(f"{a} {v}" for a, v in sorted(chosen.items())),
        )
    )


def target(reader, pin):
    """{application: {"tag", "commit"}} de l'ensemble visé : frappe à sa
    dernière étiquette, erpnext et chaque optionnelle épinglée à la plus
    récente qui s'y accorde."""
    tags = reader.tags("frappe")
    latest = newest_first(tags, pin["frappe"]["tag"])
    if not latest:
        raise PinUpdateError(
            t("Cannot read the %s tags of series %s.")
            % ("frappe", pin["series"])
        )
    refs = {"frappe": {"tag": latest[0], "commit": tags[latest[0]]}}
    chosen = {"frappe": latest[0]}
    for app in (
        "erpnext",
        *sorted(pin["apps"], key=lib_erpnext.OPTIONAL_APPS.index),
    ):
        refs[app] = choose(
            reader, app, lib_erpnext.app_ref(pin, app)["tag"], chosen
        )
        if app == "erpnext":
            chosen["erpnext"] = refs[app]["tag"]
    return refs


def dependencies(reader, refs):
    """(dépôts git par application, archives yarn) des manifestes de
    DEPENDENCY_FILES aux étiquettes de `refs`."""
    git, tarballs = {}, set()
    for app, ref in refs.items():
        git[app] = set()
        for path in DEPENDENCY_FILES.get(app, ()):
            g, tb = manifest_dependencies(
                path, reader.raw(app, ref["tag"], path)
            )
            git[app] |= g
            tarballs |= tb
    return git, tarballs


def updated(data, series, refs, git, tarballs):
    """Une copie de `data` où la série `series` prend les étiquettes
    `refs` et les dépendances relues : git_dependencies de la série, celles
    de frappe et d'erpnext ; tarball_dependencies, celles de toutes les
    applications ; celles d'une optionnelle, les siennes ajoutées à celles
    du fichier, hors celles de la série."""
    out = copy.deepcopy(data)
    entry = out["series"][series]
    for app in ("frappe", "erpnext"):
        entry[app] = dict(entry[app], **refs[app])
    base = git.get("frappe", set()) | git.get("erpnext", set())
    for app, ref in refs.items():
        if app in ("frappe", "erpnext"):
            continue
        item = dict(entry["apps"][app], **ref)
        own = set(item.get("git_dependencies") or ()) | git.get(app, set())
        own -= base
        if own:
            item["git_dependencies"] = sorted(own)
        else:
            item.pop("git_dependencies", None)
        entry["apps"][app] = item
    entry["git_dependencies"] = sorted(base)
    entry["tarball_dependencies"] = sorted(tarballs)
    return out


def cmd_show(root, series, net):
    try:
        pin = lib_erpnext.read_pin(root, series)
    except lib_erpnext.PinError as e:
        print(t("ERPNext pin unreadable: %s") % e)
        return 2
    print(
        t(
            "Pinned: ERPNext %s, frappe %s, erpnext %s, bench %s, Python %s, Node %s"
        )
        % (
            pin["series"],
            pin["frappe"]["tag"],
            pin["erpnext"]["tag"],
            pin["bench"],
            pin["python"],
            pin["node"],
        )
    )
    for app in ("frappe", "erpnext", *pin["apps"]):
        found = series_tags(net.tags(app), pin["series"])
        latest = newest_first(found)
        print(
            t("Latest %s %s upstream: %s (pinned %s)")
            % (
                app,
                pin["series"],
                latest[0] if latest else t("unreachable"),
                lib_erpnext.app_ref(pin, app)["tag"],
            )
        )
    return 0


def cmd_update(root, series, net, apply):
    """Relève l'épinglage de `series` (la série par défaut si None) ; voir
    les codes de sortie du module."""
    path = os.path.join(root, lib_erpnext.PIN_JSON)
    try:
        with open(path, encoding="utf-8") as f:
            text = f.read()
        data = json.loads(text)
        pin = lib_erpnext.parse_pin(data, series)
    except (OSError, ValueError, lib_erpnext.PinError) as e:
        print(t("ERPNext pin unreadable: %s") % e)
        return 2
    series = pin["series"]
    reader = Reader(net, series)
    try:
        refs = target(reader, pin)
        git, tarballs = dependencies(reader, refs)
        new = updated(data, series, refs, git, tarballs)
        # Relire avant d'écrire : un épinglage que parse_pin refuserait ne
        # remplace jamais celui qui marche.
        lib_erpnext.parse_pin(new, series)
    except (PinUpdateError, lib_erpnext.PinError) as e:
        print(t("Pin not updated: %s") % e)
        return 1
    new_text = dump_pin(new) + "\n"
    if new_text == text:
        print(
            t("Already pinned on frappe %s, erpnext %s.")
            % (refs["frappe"]["tag"], refs["erpnext"]["tag"])
        )
        return 0
    sys.stdout.writelines(
        difflib.unified_diff(
            text.splitlines(True),
            new_text.splitlines(True),
            fromfile=lib_erpnext.PIN_JSON,
            tofile=lib_erpnext.PIN_JSON,
        )
    )
    if not apply:
        print(t("Nothing written: add --apply."))
        return PENDING
    with open(path, "w", encoding="utf-8") as f:
        f.write(new_text)
    print(t("Pin written."))
    return 0


def build_parser():
    parser = argparse.ArgumentParser(
        formatter_class=argparse.RawDescriptionHelpFormatter,
        description=__doc__,
    )
    sub = parser.add_subparsers(dest="action", required=True)
    p = sub.add_parser("show")
    p.add_argument("--series")
    p = sub.add_parser("update")
    p.add_argument("--series")
    which = p.add_mutually_exclusive_group()
    which.add_argument("--apply", action="store_true")
    which.add_argument("--dry-run", action="store_true")
    return parser


def main(argv=None, root=None, net=None):
    args = build_parser().parse_args(argv)
    root = root or ROOT
    net = net or Network()
    if args.action == "show":
        return cmd_show(root, args.series, net)
    return cmd_update(root, args.series, net, args.apply)


if __name__ == "__main__":
    sys.exit(main())
