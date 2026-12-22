#!/usr/bin/env python3
# © 2026 TechnoLibre (http://www.technolibre.ca)
# License AGPL-3.0 or later (http://www.gnu.org/licenses/agpl)
"""Trouver les benchs ERPNext d'une machine, locale ou par SSH.

    python3 script/erpnext/detect.py --local
    python3 script/erpnext/detect.py --ssh hote-a --ssh hote-b [--depth 9]

La sonde (detect_probe.sh, POSIX sh) part sur stdin : un aller-retour par
hôte, rien à installer de l'autre côté, aucun privilège demandé. Elle rend
les benchs frappe (le dossier qui porte sites/common_site_config.json et
apps/frappe : versions de frappe et d'erpnext, site par défaut, port web)
et les conteneurs frappe ou ERPNext, jamais un mot de passe. Chaque hôte
finit dans un état qui dit quoi faire : ok, auth (clé refusée), hostkey
(clé d'hôte inconnue ou changée), net (injoignable) ou error (la sonde n'a
pas répondu).

Avec --local, chaque bench se compare au registre
private/erpnext/instances.json : celui dont le chemin est le bench d'une
instance inscrite la nomme, les autres sont dits « hors du registre ». Le
registre ne décrit que cette machine : un hôte joint par SSH n'est pas
comparé.

Le rapport de chaque hôte est écrit dans private/erpnext/inventory/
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
from script.erp_common.steps import t  # noqa: E402
from script.erpnext import lib_erpnext  # noqa: E402

ROOT = new_path
PROBE = os.path.join(os.path.dirname(__file__), "detect_probe.sh")
INVENTORY = common_detect.inventory_dir(lib_erpnext.ERP)
# Première ligne de la sortie de detect_probe.sh : « ERPNEXT\t<statut> ».
HEADER = "ERPNEXT"
# Le common_site_config.json d'un bench de développement est à neuf
# niveaux d'un dossier personnel (~/.local/share/ERPLibre/erpnext/
# <instance>/frappe-bench/sites/common_site_config.json depuis /home).
DEFAULT_DEPTH = 9

_INSTALL_FIELDS = ("kind", "path", "frappe", "erpnext", "site", "port")

_STATE_LABELS = common_detect.STATE_LABELS

_STATUS_LABELS = {
    "yes": "ERPNext found",
    "no": "no ERPNext found",
    "denied": "no ERPNext found, some directories are unreadable",
}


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
    """Écrit le rapport de `host` en 0600 sous private/erpnext/inventory/ ;
    rend son chemin."""
    return common_detect.save(lib_erpnext.ERP, root, host, state, report, now)


def match_registry(report, known):
    """Ajoute à chaque bench de `report` la clé « instance » : le nom de
    l'instance inscrite dont il est le bench, "" sinon. Rend les benchs
    hors du registre."""
    owners = {
        os.path.normpath(entry["bench"]): name
        for name, entry in known.items()
        if entry.get("bench")
    }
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
        else:
            detail = " ".join(
                x
                for x in (
                    f"frappe {i['frappe'] or '?'}",
                    f"erpnext {i['erpnext']}" if i["erpnext"] else "",
                    i["site"],
                    f":{i['port']}" if i["port"] else "",
                )
                if x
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
            known = lib_erpnext.load_registry(root)
        except lib_erpnext.RegistryError as e:
            print(t("ERPNext registry unreadable: %s") % e)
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
