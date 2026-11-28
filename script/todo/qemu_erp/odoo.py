#!/usr/bin/env python3
# © 2026 TechnoLibre (http://www.technolibre.ca)
# License AGPL-3.0 or later (http://www.gnu.org/licenses/agpl)
"""Odoo dans le registre des ERP installés en VM.

Odoo est l'ERP par défaut : ses versions viennent de
conf/supported_version_erplibre.json (clés « odoo_version »), la plus
récente d'abord, plus « toutes les versions » ; chacune a sa commande, et
aucune commande unique ne reconnaît Odoo. Il accepte la production, tous
les systèmes du catalogue, et le hors-ligne que le cache de téléchargement
gère ailleurs. Le suivi le sonde par une connexion TCP sur 8069 et le
relance par le service ERPLibre. En production, il sert les quatre modes
d'accès web : nginx devant 8069, ou 8069 directement.
"""

import functools
import json
import sys
from pathlib import Path

from script.todo.qemu_erp import APP_ODOO, ErpApp, ErpVersion, access, t

# La table des versions d'ERPLibre, lue depuis la racine du dépôt quel que
# soit le répertoire courant.
RACINE = Path(__file__).resolve().parents[3]
CATALOGUE = RACINE / "conf" / "supported_version_erplibre.json"
# Valeur de « version » du profil qui installe toutes les versions.
ALL_VERSIONS = "all"
ALL_VERSIONS_CMD = "make install_os && make install_odoo_all_version"


# La version offerte seule, et par défaut, quand le catalogue est illisible :
# celle que la cible ERPLIBRE_ODOO_TARGET (install_odoo_18) installe.
FALLBACK_VERSION = "18.0"


@functools.lru_cache(maxsize=1)
def _catalogue():
    """Les entrées du catalogue, lues une fois.

    Un catalogue illisible, ou sans aucune entrée « odoo_version », rend
    la seule FALLBACK_VERSION marquée « default », et le dit une fois sur
    stderr : sans elle, aucune version n'est le défaut et le sélecteur
    retomberait sur « toutes les versions »."""
    try:
        data = json.loads(CATALOGUE.read_text(encoding="utf-8"))
        entrees = tuple(
            e
            for e in data.values()
            if isinstance(e, dict) and e.get("odoo_version")
        )
    except (OSError, ValueError, AttributeError) as e:
        raison = str(e) or type(e).__name__
        entrees = ()
    else:
        raison = t("no odoo_version entry")
    if entrees:
        return entrees
    nom = (
        CATALOGUE.relative_to(RACINE)
        if CATALOGUE.is_relative_to(RACINE)
        else CATALOGUE
    )
    print(
        t("%s unreadable (%s): only Odoo %s is offered.")
        % (nom, raison, FALLBACK_VERSION),
        file=sys.stderr,
    )
    return ({"odoo_version": FALLBACK_VERSION, "default": True},)


def _rang(version):
    """Clé de tri numérique de « 18.0 » ; une forme inattendue va en fin."""
    try:
        return tuple(int(p) for p in version.split("."))
    except ValueError:
        return ()


def install_cmd(version):
    """La commande du profil de `version` : la cible make porte la version
    majeure, « 18.0 » s'installe par install_odoo_18."""
    if version == ALL_VERSIONS:
        return ALL_VERSIONS_CMD
    return f"make install_os && make install_odoo_{version.split('.')[0]}"


def versions():
    """Les versions offertes, de la plus récente à la plus ancienne, puis
    toutes les versions. Une version « is_deprecated » le dit dans son
    libellé ; celle marquée « default » est le défaut du sélecteur."""
    entrees = sorted(
        _catalogue(), key=lambda e: _rang(e["odoo_version"]), reverse=True
    )
    out = []
    for e in entrees:
        v = e["odoo_version"]
        majeure = v.split(".")[0]
        obsolete = bool(e.get("is_deprecated"))
        out.append(
            ErpVersion(
                key=v,
                label=t("%s (deprecated)") % v if obsolete else v,
                cmd=install_cmd(v),
                profile_label=f"ERPLibre + Odoo {majeure}",
                deprecated=obsolete,
                default=bool(e.get("default")),
            )
        )
    out.append(
        ErpVersion(
            key=ALL_VERSIONS,
            label=t("All versions"),
            cmd=ALL_VERSIONS_CMD,
            profile_label=t("ERPLibre + all Odoo versions"),
        )
    )
    return tuple(out)


def web_hint(_ssh, _el_dir):
    """La ligne traduite affichée quand le navigateur sort en erreur sur
    une VM Odoo."""
    return [
        t(
            "Page may not have loaded: Odoo not started on :8069, or"
            " network/firewall. Check that the Odoo service runs in the VM"
            " (make run / systemd)."
        )
    ]


APP = ErpApp(
    key=APP_ODOO,
    name="Odoo",
    port=8069,
    tunnel_port=18069,
    restart_button="Restart Odoo",
    restart_title="Restarting Odoo",
    web_hint=web_hint,
    versions=versions,
    access_modes=access.ALL_KEYS,
)
