#!/usr/bin/env python3
# © 2026 TechnoLibre (http://www.technolibre.ca)
# License AGPL-3.0 or later (http://www.gnu.org/licenses/agpl)
"""Intégrité d'une instance Tryton contre son épinglage.

    python3 script/tryton/integrity.py --instance tryton [--files]
    python3 script/tryton/integrity.py --all

Tryton vient de PyPI et d'une archive de sao, pas d'un commit : la
référence est donc conf/supported_version_tryton.json. Trois vérifications,
chacune ok, warn ou fail :

- versions : dans le venv de l'instance, trytond à la version exacte de
  l'épinglage, proteus et chaque module épinglé dans la série, gunicorn à
  sa version exacte en production ;
- sao : la version que déclare son package.json, et l'empreinte sha256 de
  l'archive téléchargée, gardée dans le dossier des outils, contre celle de
  l'épinglage ;
- files (--files) : chaque fichier de trytond, de proteus et des modules
  contre l'empreinte que porte le RECORD de sa distribution. Les scripts de
  bin/, que l'installateur réécrit, et les entrées sans empreinte ne se
  vérifient pas.

Rien n'est modifié, rien ne demande sudo : le venv et sao se lisent par le
compte qui installe, en production comme en développement.
"""

import argparse
import json
import os
import subprocess
import sys

new_path = os.path.normpath(
    os.path.join(os.path.dirname(__file__), "..", "..")
)
if new_path not in sys.path:
    sys.path.append(new_path)

from script.erp_common import report  # noqa: E402
from script.erp_common.archive import sha256_file  # noqa: E402
from script.erp_common.native import PROBE_VERSIONS  # noqa: E402
from script.erp_common.report import Result  # noqa: E402
from script.tryton import lib_tryton  # noqa: E402

ROOT = new_path

LABELS = {
    "versions": "Installed versions",
    "sao": "sao web client",
    "files": "Installed files",
}

# Fichier que sao porte après npm install (install_native.SAO_MARKER).
SAO_MARKER = os.path.join("node_modules", "jquery", "dist", "jquery.js")

# Au-delà, une liste d'écarts se résume.
SHOWN = 5

# Sonde lancée par l'interpréteur du venv : pour chaque distribution
# nommée sur argv (après le dossier site-packages, vide pour celui de
# l'interpréteur), {"version", "modified", "missing"} d'après son RECORD,
# en JSON. Le RECORD se lit lui-même : Distribution.files écarte les
# fichiers absents, qu'il faut justement voir. Les chemins hors du
# site-packages (« ../../bin/… ») et les entrées sans empreinte sont
# sautés.
PROBE_FILES = r"""
import base64, csv, hashlib, importlib.metadata as m, json, os, sys, sysconfig
site = sys.argv[1] or sysconfig.get_paths()["purelib"]
wanted = {n.replace("_", "-").lower() for n in sys.argv[2:]}
out = {}
for dist in m.distributions(path=[site]):
    name = (dist.metadata["Name"] or "").replace("_", "-").lower()
    if name not in wanted:
        continue
    modified, missing = [], []
    for row in csv.reader((dist.read_text("RECORD") or "").splitlines()):
        if len(row) < 2 or not row[1].startswith("sha256="):
            continue
        rel = row[0]
        if rel.startswith("/") or ".." in rel.split("/"):
            continue
        try:
            with open(os.path.join(site, rel), "rb") as fh:
                digest = hashlib.sha256(fh.read()).digest()
        except FileNotFoundError:
            missing.append(rel)
            continue
        except OSError:
            modified.append(rel)
            continue
        b64 = base64.urlsafe_b64encode(digest).rstrip(b"=").decode()
        if b64 != row[1][len("sha256="):]:
            modified.append(rel)
    out[name] = {
        "version": dist.version,
        "modified": sorted(modified),
        "missing": sorted(missing),
    }
print(json.dumps(out))
"""


def t(key):
    """Traduction si l'outillage TODO est là ; la clé sinon."""
    try:
        from script.todo.todo_i18n import t as _t
    except Exception:
        return key
    return _t(key)


class System:
    """Commandes réelles ; les tests en passent un factice."""

    def run(self, argv):
        try:
            r = subprocess.run(
                argv, capture_output=True, text=True, timeout=600
            )
        except (OSError, subprocess.SubprocessError) as e:
            return 127, str(e)
        return r.returncode, (r.stdout or "") + (r.stderr or "")


def _listed(items):
    shown = ", ".join(items[:SHOWN])
    more = len(items) - SHOWN
    return shown + (f" (+{more})" if more > 0 else "")


def normalize(name):
    return name.replace("_", "-").lower()


def distributions(pin, prod):
    """Les distributions que l'épinglage pose dans le venv : trytond,
    proteus, chaque module, et gunicorn en production."""
    names = ["trytond", "proteus"] + [f"trytond_{m}" for m in pin["modules"]]
    return names + (["gunicorn"] if prod else [])


def python_of(entry):
    return os.path.join(entry["venv"], "bin", "python")


def _json_probe(system, argv):
    """Le JSON de la dernière ligne de la sortie de `argv`, ou None."""
    code, out = system.run(argv)
    if code:
        return None
    try:
        return json.loads(out.strip().splitlines()[-1])
    except (ValueError, IndexError):
        return None


def installed_versions(entry, pin, system):
    """{distribution normalisée: version} du venv, None quand
    l'interpréteur ne répond pas."""
    names = distributions(pin, entry.get("mode") == "prod")
    found = _json_probe(
        system, [python_of(entry), "-c", PROBE_VERSIONS, *names]
    )
    if found is None:
        return None
    return {normalize(k): v for k, v in found.items()}


def version_gaps(found, pin, prod):
    """(manquantes, hors série, en retard) du venv contre l'épinglage.

    « En retard » : trytond ou gunicorn à une autre version que leur
    version exacte épinglée, dans la série pour trytond ; une montée
    (upgrade.py) les y amène. « Hors série » : une distribution de Tryton
    d'une autre série, ce qu'aucune montée en place ne corrige."""
    series = pin["series"] + "."
    exact = {"trytond": pin["trytond"]}
    if prod:
        exact["gunicorn"] = pin["gunicorn"]
    missing, foreign, behind = [], [], []
    for name in distributions(pin, prod):
        key = normalize(name)
        version = found.get(key)
        if not version:
            missing.append(key)
        elif key != "gunicorn" and not version.startswith(series):
            foreign.append(f"{key} {version}")
        elif key in exact and version != exact[key]:
            behind.append(f"{key} {version} ≠ {exact[key]}")
    return missing, foreign, behind


def check_versions(entry, pin, system):
    found = installed_versions(entry, pin, system)
    if found is None:
        return Result(
            "versions",
            "fail",
            t("the venv does not answer: %s") % entry["venv"],
        )
    missing, foreign, behind = version_gaps(
        found, pin, entry.get("mode") == "prod"
    )
    if missing:
        return Result("versions", "fail", t("missing: %s") % _listed(missing))
    if foreign:
        return Result(
            "versions",
            "fail",
            t("outside series %s: %s") % (pin["series"], _listed(foreign)),
        )
    if behind:
        return Result(
            "versions",
            "warn",
            t("%s: upgrade it (upgrade.py)") % _listed(behind),
        )
    return Result(
        "versions",
        "ok",
        t("trytond %s and %d modules of series %s")
        % (pin["trytond"], len(pin["modules"]), pin["series"]),
    )


def sao_dir(name, entry):
    """Le dossier de sao : à côté du venv, dans les deux modes."""
    return os.path.join(os.path.dirname(entry["venv"]), "sao")


def sao_version(path):
    """La version que déclare package.json de sao, None sans fichier."""
    try:
        with open(os.path.join(path, "package.json"), encoding="utf-8") as f:
            return json.load(f).get("version")
    except (OSError, ValueError, AttributeError):
        return None


def sao_archive(pin, tools):
    """L'archive de sao de l'épinglage dans le dossier des outils."""
    return os.path.join(
        tools, "downloads", f"tryton-sao-{pin['sao_version']}.tgz"
    )


def check_sao(name, entry, pin, tools):
    path = sao_dir(name, entry)
    if not os.path.isfile(os.path.join(path, "index.html")):
        return Result("sao", "fail", t("absent: %s") % path)
    if not os.path.isfile(os.path.join(path, SAO_MARKER)):
        return Result(
            "sao", "fail", t("no %s: npm install is incomplete") % SAO_MARKER
        )
    version = sao_version(path)
    if version != pin["sao_version"]:
        return Result(
            "sao",
            "warn",
            t("sao %s, pinned %s: upgrade it (upgrade.py)")
            % (version or "?", pin["sao_version"]),
        )
    archive = sao_archive(pin, tools)
    try:
        digest = sha256_file(archive)
    except OSError:
        return Result(
            "sao",
            "warn",
            t("sao %s; its archive is not kept, its sha256 is not checked")
            % version,
        )
    if digest != pin["sao_sha256"]:
        return Result(
            "sao",
            "fail",
            t("the sha256 of %s differs from the pin") % archive,
        )
    return Result("sao", "ok", t("sao %s, archive sha256 checked") % version)


def check_files(entry, pin, system):
    names = distributions(pin, False)
    found = _json_probe(
        system, [python_of(entry), "-c", PROBE_FILES, "", *names]
    )
    if found is None:
        return Result(
            "files", "fail", t("the venv does not answer: %s") % entry["venv"]
        )
    modified, missing = [], []
    for dist in sorted(found):
        modified += found[dist]["modified"]
        missing += found[dist]["missing"]
    if modified:
        return Result("files", "fail", f"{t('modified')}: {_listed(modified)}")
    if missing:
        return Result("files", "fail", f"{t('missing')}: {_listed(missing)}")
    return Result(
        "files",
        "ok",
        t("%d distributions identical to their RECORD") % len(found),
    )


def check_instance(name, entry, pin, system, tools, files=False):
    """Les vérifications de l'instance `name`, dans l'ordre d'affichage."""
    results = [
        check_versions(entry, pin, system),
        check_sao(name, entry, pin, tools),
    ]
    if files:
        results.append(check_files(entry, pin, system))
    return results


def tools_dir():
    """Le dossier des outils partagés (install_native.tools_dir)."""
    from script.tryton import install_native

    return install_native.tools_dir()


def build_parser():
    parser = argparse.ArgumentParser(
        formatter_class=argparse.RawDescriptionHelpFormatter,
        description=__doc__,
    )
    which = parser.add_mutually_exclusive_group(required=True)
    which.add_argument("--instance")
    which.add_argument("--all", action="store_true")
    parser.add_argument("--files", action="store_true")
    return parser


def main(argv=None, root=None, system=None, tools=None):
    args = build_parser().parse_args(argv)
    root = root or ROOT
    system = system or System()
    try:
        known = lib_tryton.load_registry(root)
    except lib_tryton.RegistryError as e:
        print(t("Tryton registry unreadable: %s") % e)
        return 2
    if args.instance and args.instance not in known:
        print(t("No Tryton instance named %s.") % args.instance)
        return 2
    names = [args.instance] if args.instance else sorted(known)
    if not names:
        print(t("No Tryton instance."))
    tools = tools or tools_dir()
    failed = False
    for name in names:
        entry = known[name]
        print(f"== {name}")
        try:
            pin = lib_tryton.read_pin(root, entry.get("series"))
        except lib_tryton.PinError as e:
            print(t("Tryton pin unreadable: %s") % e)
            failed = True
            continue
        results = check_instance(name, entry, pin, system, tools, args.files)
        failed = report.show(results, LABELS) or failed
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
