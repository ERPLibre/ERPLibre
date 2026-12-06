#!/usr/bin/env python3
# © 2021-2026 TechnoLibre (http://www.technolibre.ca)
# License AGPL-3.0 or later (http://www.gnu.org/licenses/agpl)

"""Les paquets Python que déclarent les modules installés et que le venv
de la version cible n'a pas.

Un module déclare ses dépendances dans `external_dependencies.python` de
son manifeste. Quand le venv de la cible n'en a pas une, la mise à jour
du palier importe le module, lève ModuleNotFoundError, et la base reste à
moitié migrée. Le relevé lit les manifestes de la CIBLE (sources
`odoo<N>.0/`) des modules que la base porte — installés, à mettre à jour,
à installer —, puis demande au Python du venv de la cible si chaque nom
se trouve : comme Odoo, un nom de distribution installée
(importlib.metadata) ou un module importable (importlib.util.find_spec)
suffit.

Un nom manquant s'installe par `pip install` dans ce venv. Le nom donné à
pip est celui du manifeste, sauf pour les modules dont la distribution
porte un autre nom (PIP_NAMES : `ldap` → `python-ldap`…).

Lecture seule par défaut ; `--apply` installe puis relit. Codes de sortie :
0 rien ne manque, 1 il en manque, 2 l'outil a échoué.
"""

import argparse
import ast
import glob
import json
import os
import re
import subprocess
import sys

sys.path.append(
    os.path.normpath(os.path.join(os.path.dirname(__file__), "..", "..", ".."))
)

try:
    from script.todo.todo_i18n import t
except Exception:  # pragma: no cover - repli si i18n indisponible

    def t(key: str) -> str:
        return key


MANIFESTS = ("__manifest__.py", "__openerp__.py")
EXCLUDED_DIRS = {
    "static",
    "tests",
    "migrations",
    "upgrades",
    "node_modules",
    "OCA_OpenUpgrade",
}
# Un module Python dont la distribution pip porte un autre nom.
PIP_NAMES = {
    "Crypto": "pycryptodome",
    "OpenSSL": "pyOpenSSL",
    "PIL": "Pillow",
    "bs4": "beautifulsoup4",
    "cv2": "opencv-python",
    "dateutil": "python-dateutil",
    "docx": "python-docx",
    "git": "GitPython",
    "jose": "python-jose",
    "jwt": "PyJWT",
    "ldap": "python-ldap",
    "magic": "python-magic",
    "pptx": "python-pptx",
    "serial": "pyserial",
    "sklearn": "scikit-learn",
    "slugify": "python-slugify",
    "stdnum": "python-stdnum",
    "usb": "pyusb",
    "yaml": "PyYAML",
}
# Ce que le Python du venv exécute : une exigence par argument — un nom,
# suivi ou non d'une contrainte de version (`paramiko<4.0.0`, admis par
# les manifestes depuis la 17) —, les absentes sur la sortie en JSON. Une
# distribution installée se lit par importlib.metadata, ou pkg_resources
# sous Python 3.7 ; sa version doit satisfaire la contrainte. Sans
# distribution, un module importable de ce nom suffit, comme dans Odoo.
PROBE = """
import importlib.util, json, re, sys

def version_of(nom):
    try:
        import importlib.metadata as md
    except ImportError:
        md = None
    if md is not None:
        try:
            return md.version(nom)
        except Exception:
            return None
    try:
        import pkg_resources
        return pkg_resources.get_distribution(nom).version
    except Exception:
        return None

def satisfies(contrainte, version):
    if not contrainte:
        return True
    try:
        from packaging.specifiers import SpecifierSet
        return SpecifierSet(contrainte).contains(version, prereleases=True)
    except ImportError:
        pass
    try:
        import pkg_resources
        return version in pkg_resources.Requirement.parse("x" + contrainte)
    except Exception:
        return True

manque = []
for exigence in sys.argv[1:]:
    m = re.match(r"\\s*([A-Za-z0-9][A-Za-z0-9._-]*)\\s*(.*)$", exigence)
    if not m:
        continue
    nom, contrainte = m.group(1), m.group(2).strip()
    version = version_of(nom)
    if version is not None:
        if not satisfies(contrainte, version):
            manque.append(exigence)
        continue
    trouve = False
    if not contrainte:
        try:
            trouve = importlib.util.find_spec(nom) is not None
        except Exception:
            trouve = False
    if not trouve:
        manque.append(exigence)
print(json.dumps(manque))
"""
RE_REQUIREMENT = re.compile(r"\s*([A-Za-z0-9][A-Za-z0-9._-]*)\s*(.*)$")


def major(version):
    """16 pour « 16.0 », 16 ou « 16 »."""
    return int(str(version).split(".")[0])


def pip_name(exigence):
    """L'exigence pour pip : le nom de distribution (PIP_NAMES), suivi de
    la contrainte de version du manifeste."""
    m = RE_REQUIREMENT.match(exigence)
    if not m:
        return exigence
    return PIP_NAMES.get(m.group(1), m.group(1)) + m.group(2).strip()


def python_dependencies(texte):
    """La liste `external_dependencies.python` d'un manifeste, [] s'il ne
    s'analyse pas."""
    try:
        manifeste = ast.literal_eval(texte)
    except (ValueError, SyntaxError):
        return []
    if not isinstance(manifeste, dict):
        return []
    deps = (manifeste.get("external_dependencies") or {}).get("python") or []
    return [d for d in deps if isinstance(d, str) and d.strip()]


def declared(version, modules, racine="."):
    """{module: [noms]} des modules de `modules` dont un manifeste des
    sources de la version déclare des dépendances Python. Le premier
    manifeste trouvé d'un module l'emporte."""
    dossier = os.path.join(racine, f"odoo{major(version)}.0")
    voulus = set(modules)
    dct = {}
    for base, sous, fichiers in os.walk(dossier):
        sous[:] = sorted(
            s for s in sous if not s.startswith(".") and s not in EXCLUDED_DIRS
        )
        nom = os.path.basename(base)
        if nom not in voulus or nom in dct:
            continue
        for manifeste in MANIFESTS:
            if manifeste in fichiers:
                try:
                    with open(
                        os.path.join(base, manifeste), encoding="utf-8"
                    ) as f:
                        deps = python_dependencies(f.read())
                except OSError:
                    deps = []
                if deps:
                    dct[nom] = deps
                sous[:] = []
                break
    return dct


def venv_python(version, racine="."):
    """Le Python du venv de la version, ou "" s'il n'y en a pas."""
    lst = sorted(
        glob.glob(os.path.join(racine, f".venv.odoo{major(version)}.0_*"))
    )
    if not lst:
        return ""
    return os.path.join(lst[-1], "bin", "python")


def missing(python, noms):
    """(absents, erreur) : les noms que le Python du venv ne trouve pas."""
    noms = sorted(set(noms))
    if not noms:
        return [], ""
    try:
        fait = subprocess.run(
            [python, "-c", PROBE, *noms],
            capture_output=True,
            text=True,
            timeout=300,
        )
    except (OSError, subprocess.TimeoutExpired) as exc:
        return [], str(exc).splitlines()[0][:300]
    try:
        return json.loads(fait.stdout.strip().splitlines()[-1]), ""
    except (ValueError, IndexError):
        erreur = (fait.stderr or fait.stdout or "python").strip().splitlines()
        return [], (erreur[-1] if erreur else "python")[:300]


INSTALLED_SQL = (
    "SELECT coalesce(json_agg(name ORDER BY name), '[]') FROM ir_module_module"
    " WHERE state IN ('installed', 'to upgrade', 'to install')"
)


def installed_modules(database):
    """(modules, erreur) que la base porte, lus en lecture seule."""
    env = os.environ.copy()
    env["PGOPTIONS"] = "-c default_transaction_read_only=on"
    env["PSQLRC"] = ""
    fait = subprocess.run(
        ["psql", "-X", "-w", "-d", database, "-tA", "-c", INSTALLED_SQL],
        capture_output=True,
        text=True,
        env=env,
    )
    if fait.returncode:
        erreur = (fait.stderr or fait.stdout).strip().splitlines()
        return [], erreur[0] if erreur else "psql"
    return json.loads(fait.stdout.strip() or "[]"), ""


def scan(database, version, racine="."):
    """{rows, venv, error} : une ligne par (module, nom) absent du venv de
    la version, {module, name, pip}."""
    python = venv_python(version, racine)
    if not python:
        return {
            "rows": [],
            "venv": "",
            "error": f"{t('No virtual environment for Odoo')} {major(version)}.0",
        }
    modules, erreur = installed_modules(database)
    if erreur:
        return {"rows": [], "venv": python, "error": erreur}
    dct = declared(version, modules, racine)
    absents, erreur = missing(python, [n for lst in dct.values() for n in lst])
    if erreur:
        return {"rows": [], "venv": python, "error": erreur}
    lignes = [
        {"module": module, "name": nom, "pip": pip_name(nom)}
        for module, lst in sorted(dct.items())
        for nom in lst
        if nom in absents
    ]
    return {"rows": lignes, "venv": python, "error": ""}


def install_argv(python, lignes):
    """La commande pip qui installe les paquets des lignes, sans doublon."""
    paquets = sorted({r["pip"] for r in lignes})
    return [python, "-m", "pip", "install", *paquets]


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("-d", "--database", required=True)
    parser.add_argument("-t", "--target", required=True, help="16.0")
    parser.add_argument("--apply", action="store_true")
    args = parser.parse_args(argv)
    rapport = scan(args.database, args.target)
    if rapport["error"]:
        print(f"❌ {rapport['error']}")
        return 2
    for r in rapport["rows"]:
        print(f"📦 {r['module']} : {r['name']} (pip {r['pip']})")
    if not rapport["rows"]:
        print(f"✅ {t('Every declared Python package is in the venv')}")
        return 0
    if not args.apply:
        return 1
    if subprocess.run(install_argv(rapport["venv"], rapport["rows"])).returncode:
        return 2
    relu = scan(args.database, args.target)
    return 2 if relu["error"] else (1 if relu["rows"] else 0)


if __name__ == "__main__":
    sys.exit(main())
