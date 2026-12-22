#!/usr/bin/env python3
# © 2026 TechnoLibre (http://www.technolibre.ca)
# License AGPL-3.0 or later (http://www.gnu.org/licenses/agpl)
"""Trouver les installations Tryton d'une machine, locale ou par SSH.

    python3 script/tryton/detect.py --local
    python3 script/tryton/detect.py --ssh hote-a --ssh hote-b [--depth 9]

La sonde (detect_probe.sh, POSIX sh) part sur stdin : un aller-retour par
hôte, rien à installer de l'autre côté, aucun privilège demandé. Elle rend
les trytond.conf (adresse d'écoute, dossier de données, hôte de la base),
les venvs où trytond est installé (sa version) et les conteneurs Tryton,
jamais un mot de passe. Chaque hôte finit dans un état qui dit quoi
faire : ok, auth (clé refusée), hostkey (clé d'hôte inconnue ou changée),
net (injoignable) ou error (la sonde n'a pas répondu).

Avec --local, chaque trouvaille se compare au registre
private/tryton/instances.json : celle dont le chemin est le trytond.conf
ou le venv d'une instance inscrite la nomme, les autres sont dites « hors
du registre ». Le registre ne décrit que cette machine : un hôte joint par
SSH n'est pas comparé.

Le rapport de chaque hôte est écrit dans private/tryton/inventory/
<hôte>.json (0600) : il nomme des machines et des chemins, il ne quitte pas
private/.
"""

import argparse
import os
import sys

new_path = os.path.normpath(
    os.path.join(os.path.dirname(__file__), "..", "..")
)
if new_path not in sys.path:
    sys.path.append(new_path)

from script.erp_common import detect as common_detect  # noqa: E402
from script.erp_common.detect import remote_argv  # noqa: E402
from script.tryton import lib_tryton  # noqa: E402

ROOT = new_path
PROBE = os.path.join(os.path.dirname(__file__), "detect_probe.sh")
INVENTORY = common_detect.inventory_dir(lib_tryton.ERP)
# Première ligne de la sortie de detect_probe.sh : « TRYTON\t<statut> ».
HEADER = "TRYTON"
# Un venv d'instance est à huit niveaux d'un dossier personnel
# (~/.local/share/ERPLibre/tryton/<instance>/venv/pyvenv.cfg).
DEFAULT_DEPTH = 9

_INSTALL_FIELDS = ("kind", "path", "version", "listen", "data", "db_host")

_STATE_LABELS = common_detect.STATE_LABELS

_STATUS_LABELS = {
    "yes": "Tryton found",
    "no": "no Tryton found",
    "denied": "no Tryton found, some directories are unreadable",
}


def t(key):
    """Traduction si l'outillage TODO est là ; la clé sinon."""
    try:
        from script.todo.todo_i18n import t as _t
    except Exception:
        return key
    return _t(key)


def parse_probe(text):
    """{status, installs, containers} de la sortie de detect_probe.sh, ou
    None ; voir erp_common.detect.parse_probe."""
    return common_detect.parse_probe(HEADER, _INSTALL_FIELDS, text)


def classify(code, output):
    """ok, auth, hostkey, net ou error ; voir erp_common.detect.classify."""
    return common_detect.classify(HEADER, code, output)


def run_probe(argv, timeout=300):
    """(code, sortie) de detect_probe.sh envoyée sur stdin à `argv`."""
    return common_detect.run_probe(PROBE, argv, timeout)


def save(root, host, state, report, now=None):
    """Écrit le rapport de `host` en 0600 sous private/tryton/inventory/ ;
    rend son chemin."""
    return common_detect.save(lib_tryton.ERP, root, host, state, report, now)


def match_registry(report, known):
    """Ajoute à chaque trouvaille de `report` la clé « instance » : le nom
    de l'instance inscrite dont elle est le trytond.conf ou le venv, ""
    sinon. Rend les trouvailles hors du registre."""
    owners = {}
    for name, entry in known.items():
        for key in ("config", "venv"):
            if entry.get(key):
                owners[os.path.normpath(entry[key])] = name
    outside = []
    for item in report["installs"]:
        item["instance"] = owners.get(os.path.normpath(item["path"]), "")
        if not item["instance"]:
            outside.append(item)
    return outside


def show(host, state, report, compared):
    print(f"== {host}: {t(_STATE_LABELS[state])}")
    if report is None:
        return
    print(f"   {t(_STATUS_LABELS.get(report['status'], report['status']))}")
    for i in report["installs"]:
        if i["kind"] == "unreadable":
            detail = t("unreadable by this account")
        elif i["kind"] == "venv":
            detail = f"trytond {i['version'] or '?'}"
        else:
            detail = " ".join(
                x for x in (i["listen"], i["data"], i["db_host"]) if x
            )
        print(f"   {i['path']}  {detail}")
        if compared:
            if i.get("instance"):
                print("      " + t("registered: %s") % i["instance"])
            else:
                print("      " + t("not in the registry"))
    for c in report["containers"]:
        print(f"   [{c['engine']}] {c['name']}  {c['image']}  {c['state']}")


def build_parser():
    parser = argparse.ArgumentParser(
        formatter_class=argparse.RawDescriptionHelpFormatter,
        description=__doc__,
    )
    parser.add_argument("--local", action="store_true")
    parser.add_argument("--ssh", action="append", default=[], metavar="HOST")
    parser.add_argument("--depth", type=int, default=DEFAULT_DEPTH)
    parser.add_argument("--root", action="append", default=[], metavar="DIR")
    return parser


def main(argv=None, root=None, probe=None):
    args = build_parser().parse_args(argv)
    if not args.local and not args.ssh:
        print(t("Name a host with --ssh, or use --local."))
        return 2
    root = root or ROOT
    probe = probe or run_probe
    known = None
    if args.local:
        try:
            known = lib_tryton.load_registry(root)
        except lib_tryton.RegistryError as e:
            print(t("Tryton registry unreadable: %s") % e)
            return 2
    targets = []
    if args.local:
        targets.append(
            ("local", ["sh", "-s", "--", str(args.depth), *args.root], True)
        )
    for host in args.ssh:
        targets.append(
            (
                host,
                remote_argv({"target": host}, args.root, args.depth),
                False,
            )
        )
    worst = 0
    for name, argv, local in targets:
        code, output = probe(argv)
        state = classify(code, output)
        report = parse_probe(output)
        compared = local and report is not None
        if compared:
            match_registry(report, known)
        show(name, state, report, compared)
        path = save(root, name, state, report)
        print(f"   {t('Report:')} {os.path.relpath(path, root)}")
        if state != "ok":
            worst = 1
    return worst


if __name__ == "__main__":
    sys.exit(main())
