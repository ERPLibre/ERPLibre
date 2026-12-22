#!/usr/bin/env python3
# © 2026 TechnoLibre (http://www.technolibre.ca)
# License AGPL-3.0 or later (http://www.gnu.org/licenses/agpl)
"""Les aides des profils d'ERP qu'un installateur natif pose dans la VM.

Tryton et ERPNext s'installent par un script/<erp>/install_native.py que
le python3 du système lance depuis le clone ERPLibre de l'invité, sur des
séries que fixe un épinglage conf/supported_version_<erp>.json, et se
pilotent par un script/<erp>/run.py. Ce qui ne dépend que de ces deux
scripts et de leur bibliothèque pure (lib_<erp> : PIN_JSON, parse_pin,
PinError, SUPPORTED_SYSTEMS, system_support, refusal_text) se tient ici :
la lecture de l'épinglage, les versions offertes, le refus d'un système, le
clone de l'invité, la relance et la ligne qui dit où vérifier l'instance.

Chaque fonction reçoit ce qui distingue l'ERP ; le texte rendu est celui
que chaque profil rendait par lui-même.
"""

import json
import sys

from script.todo.qemu_erp import ErpVersion, t

# Clone ERPLibre d'une VM de production, où vivent les scripts de l'ERP et
# le registre des instances.
PROD_EL_DIR = "/opt/erplibre"


def read_series(root, lib, unreadable, refused):
    """({série: épinglage à plat (lib.parse_pin)} des séries valides,
    série par défaut) de l'épinglage lib.PIN_JSON sous `root`.

    Un fichier illisible rend ({}, "") et le dit sur stderr par la clé
    i18n `unreadable` (le fichier, la raison) : sans lui, l'ERP
    disparaîtrait du sélecteur sans raison visible. Une série que
    lib.parse_pin refuse est écartée de même, et nommée par la clé
    `refused`."""
    chemin = root / lib.PIN_JSON
    try:
        data = json.loads(chemin.read_text(encoding="utf-8"))
        series = list((data.get("series") or {}).keys())
        defaut = data.get("default") or ""
    except (OSError, ValueError, AttributeError) as e:
        print(
            t(unreadable) % (lib.PIN_JSON, str(e) or type(e).__name__),
            file=sys.stderr,
        )
        return {}, ""
    pins = {}
    for serie in series:
        try:
            pins[serie] = lib.parse_pin(data, serie)
        except lib.PinError as e:
            print(t(refused) % e, file=sys.stderr)
    return pins, defaut


def series_versions(pins, defaut, install_cmd, profile_label):
    """Une ErpVersion par série de `pins`, dans leur ordre ; celle de
    `defaut` est le défaut du sélecteur. `install_cmd(série)` en donne la
    commande, la clé i18n `profile_label` (un %s, la série) le libellé du
    profil."""
    return tuple(
        ErpVersion(
            key=serie,
            label=serie,
            cmd=install_cmd(serie),
            profile_label=t(profile_label) % serie,
            default=serie == defaut,
        )
        for serie in pins
    )


def distro_refusal(lib, distro, version="", arch=""):
    """La raison traduite du refus de `distro`, `version`, `arch` (clés du
    catalogue DISTROS et architecture générique amd64, arm64, s390x) par
    lib.system_support, ou une chaîne vide.

    Une version vide n'est pas jugée : seul le système et l'architecture le
    sont, l'installateur jugeant la version dans l'invité avant toute
    action ; la première borne de lib.SUPPORTED_SYSTEMS la remplace. Une
    architecture vide vaut amd64, celle du catalogue par défaut."""
    bornes = lib.SUPPORTED_SYSTEMS.get(distro or "")
    if not version and bornes:
        version = ".".join(str(p) for p in bornes[0])
    ok, raison = lib.system_support(distro or "", version, arch or "amd64")
    return "" if ok else lib.refusal_text(raison, t)


def cd_clone(el_dir, prod_dir=PROD_EL_DIR):
    """Shell qui se place dans le clone ERPLibre de l'invité : `el_dir`,
    celui du développement, sinon `prod_dir`, celui de la production ;
    sort en 1 sans l'un ni l'autre. Le tilde d'`el_dir` s'étend : il n'est
    pas cité."""
    return f"cd {el_dir} 2>/dev/null || cd {prod_dir} || exit 1; "


def run_cmd(python, erp, verb, instance):
    """La commande « run.py `verb` » de l'ERP `erp` (le dossier
    script/<erp>/) pour l'instance `instance`, lancée par `python`."""
    return f"{python} script/{erp}/run.py {verb} --instance {instance}"


def status_hint(message, python, erp, ssh, el_dir, prod_dir=PROD_EL_DIR):
    """Les lignes qui disent où vérifier l'instance quand le navigateur
    sort en erreur : la clé i18n `message`, puis run.py status de
    script/<erp>/, que `ssh` lance dans le clone de la VM (cd_clone de
    `el_dir` et `prod_dir`)."""
    cd = cd_clone(el_dir, prod_dir)
    return [
        t(message),
        f"   {ssh} '{cd}{python} script/{erp}/run.py status'",
    ]
