#!/usr/bin/env python3
# © 2026 TechnoLibre (http://www.technolibre.ca)
# License AGPL-3.0 or later (http://www.gnu.org/licenses/agpl)
"""Relever l'épinglage de Tryton : trytond et sao d'une série.

    python3 script/tryton/pin.py show   [--series 8.0]
    python3 script/tryton/pin.py update [--series 8.0] [--apply]

show dit l'épinglage de la série et les dernières versions publiées de
trytond (PyPI, versions retirées écartées) et de sao
(downloads.tryton.org). update vise ces dernières versions : il vérifie
que chaque module et proteus ont une version dans la série, télécharge
l'archive de sao pour en calculer la somme sha256, et montre ce qui
changerait ; --apply l'écrit dans conf/supported_version_tryton.json.
Les outils partagés (uv, nvm) ne bougent pas ici : leur version et leur
somme se changent à la main.

Codes de sortie : 0 rien à faire ou écrit, 1 refus, 2 épinglage
illisible, 3 (PENDING) des changements montrés et non écrits.
"""

import argparse
import hashlib
import json
import os
import re
import sys
import urllib.error
import urllib.request

new_path = os.path.normpath(
    os.path.join(os.path.dirname(__file__), "..", "..")
)
if new_path not in sys.path:
    sys.path.append(new_path)

from script.tryton import lib_tryton  # noqa: E402

ROOT = new_path
PYPI = "https://pypi.org/pypi/{name}/json"
DOWNLOADS = "https://downloads.tryton.org/{series}/"

# Code de sortie d'un essai à blanc qui a trouvé quoi changer.
PENDING = 3


def t(key):
    """Traduction si l'outillage TODO est là ; la clé sinon."""
    try:
        from script.todo.todo_i18n import t as _t
    except Exception:
        return key
    return _t(key)


def _patch(version):
    return int(version.rsplit(".", 1)[1])


def latest_in_series(versions, series):
    """La plus haute version « <série>.N » de `versions`, ou None.

    Les préversions et toute forme autre que x.y.z sont écartées.
    """
    pattern = re.compile(r"^%s\.[0-9]+$" % re.escape(series))
    found = [v for v in versions if pattern.match(v)]
    return max(found, key=_patch) if found else None


def installable_versions(releases):
    """Les versions de `releases` ({version: [fichiers]} du JSON de PyPI)
    qui ont au moins un fichier non retiré (« yanked »)."""
    return [
        version
        for version, files in releases.items()
        if any(not (f or {}).get("yanked") for f in files or ())
    ]


def sao_versions(listing, series):
    """Versions de sao que nomme la page d'index de downloads.tryton.org."""
    pattern = r"tryton-sao-(%s\.[0-9]+)\.tgz(?![.\w])" % re.escape(series)
    return sorted(set(re.findall(pattern, listing or "")), key=_patch)


class Network:
    """PyPI et downloads.tryton.org ; les tests passent un objet aux
    mêmes méthodes."""

    def _get(self, url):
        with urllib.request.urlopen(url, timeout=60) as resp:
            return resp.read()

    def releases(self, name):
        """Versions installables de la distribution `name`, ou None.

        Une version retirée (« yanked », PEP 592 : tous ses fichiers le
        sont) ou sans aucun fichier est écartée : pip ne la choisit pas
        pour une contrainte « <série>.* », l'épingler la rendrait
        introuvable."""
        try:
            data = json.loads(self._get(PYPI.format(name=name)))
        except (urllib.error.URLError, OSError, ValueError):
            return None
        return installable_versions(data.get("releases") or {})

    def listing(self, series):
        """Page d'index des téléchargements de `series`, ou None."""
        try:
            return self._get(DOWNLOADS.format(series=series)).decode(
                "utf-8", "replace"
            )
        except (urllib.error.URLError, OSError):
            return None

    def sha256(self, url):
        """Empreinte sha256 du fichier à `url`, ou None."""
        h = hashlib.sha256()
        try:
            with urllib.request.urlopen(url, timeout=120) as resp:
                for block in iter(lambda: resp.read(1 << 20), b""):
                    h.update(block)
        except (urllib.error.URLError, OSError):
            return None
        return h.hexdigest()


def upstream(net, pin):
    """(trytond, sao) les plus récents de la série, chacun ou None."""
    series = pin["series"]
    trytond = latest_in_series(net.releases("trytond") or (), series)
    found = sao_versions(net.listing(series), series)
    return trytond, (found[-1] if found else None)


def cmd_show(pin, net):
    trytond, sao = upstream(net, pin)
    print(
        t("Pinned: Tryton %s, trytond %s, sao %s, Python %s, Node %s")
        % (
            pin["series"],
            pin["trytond"],
            pin["sao_version"],
            pin["python"],
            pin["node"],
        )
    )
    unknown = t("unreachable")
    print(
        t("Latest trytond %s upstream: %s")
        % (pin["series"], trytond or unknown)
    )
    print(t("Latest sao %s upstream: %s") % (pin["series"], sao or unknown))
    return 0


def missing_in_series(net, pin):
    """Distributions sans aucune version dans la série : proteus et les
    modules épinglés. Une distribution que PyPI ne rend pas compte comme
    manquante."""
    names = ["proteus"] + [f"trytond_{m}" for m in pin["modules"]]
    return [
        n
        for n in names
        if not latest_in_series(net.releases(n) or (), pin["series"])
    ]


def cmd_update(root, pin, net, apply):
    series = pin["series"]
    trytond, sao = upstream(net, pin)
    if not trytond or not sao:
        print(t("Cannot read the latest versions of series %s.") % series)
        return 1
    missing = missing_in_series(net, pin)
    if missing:
        print(t("No %s release for: %s") % (series, ", ".join(missing)))
        return 1
    if trytond == pin["trytond"] and sao == pin["sao_version"]:
        print(t("Already pinned on trytond %s, sao %s.") % (trytond, sao))
        return 0
    sha = pin["sao_sha256"]
    if sao != pin["sao_version"]:
        sha = net.sha256(lib_tryton.SAO_URL.format(series=series, version=sao))
        if not sha:
            print(t("Cannot download sao %s.") % sao)
            return 1
    print(
        t("trytond %s -> %s, sao %s -> %s")
        % (pin["trytond"], trytond, pin["sao_version"], sao)
    )
    if not apply:
        print(t("Nothing written: add --apply."))
        return PENDING
    path = os.path.join(root, lib_tryton.PIN_JSON)
    with open(path, encoding="utf-8") as f:
        data = json.load(f)
    entry = data["series"][series]
    entry["trytond"] = trytond
    entry["sao"] = {"version": sao, "sha256": sha}
    # Relire avant d'écrire : un épinglage que read_pin refuserait ne
    # remplace jamais celui qui marche.
    lib_tryton.parse_pin(data, series)
    with open(path, "w", encoding="utf-8") as f:
        f.write(json.dumps(data, indent=4, ensure_ascii=False) + "\n")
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
    p.add_argument("--apply", action="store_true")
    return parser


def main(argv=None, root=None, net=None):
    args = build_parser().parse_args(argv)
    root = root or ROOT
    net = net or Network()
    try:
        pin = lib_tryton.read_pin(root, args.series)
    except lib_tryton.PinError as e:
        print(t("Tryton pin unreadable: %s") % e)
        return 2
    if args.action == "show":
        return cmd_show(pin, net)
    return cmd_update(root, pin, net, args.apply)


if __name__ == "__main__":
    sys.exit(main())
