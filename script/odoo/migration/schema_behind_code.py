#!/usr/bin/env python3
# © 2021-2026 TechnoLibre (http://www.technolibre.ca)
# License AGPL-3.0 or later (http://www.gnu.org/licenses/agpl)

"""Les champs stockés que le code déclare et que la base n'a pas.

Un module peut gagner un champ stocké sans que la version de son
manifeste change : une base restaurée depuis un Odoo plus ancien de la
même série n'a pas la colonne, Odoo ne l'ajoute qu'à la mise à jour du
module, et d'ici là chaque requête qui lit le modèle échoue sur
« column … does not exist ». Comparer les versions de manifeste ne le
voit pas ; seul le registre chargé le sait.

Le relevé passe par le shell Odoo de la version, sans mise à jour : le
registre se charge sans toucher au schéma. Pour chaque modèle stocké
(`_auto`, non abstrait), chaque champ qui porte une colonne
(`store` et `column_type`) est cherché dans information_schema ; une
table absente entière compte aussi. Le module retenu est celui qui
déclare le champ (`field._module`), à défaut celui du modèle. Rien n'est
écrit : le shell se termine sans commit.

Avant Odoo 10, un champ ne porte pas encore `column_type` (Odoo 8 n'a
pas même de commande `shell`) : le relevé y est sauté.

Codes de sortie de la ligne de commande : 0 rien ne manque, 1 il manque
des colonnes, 2 l'outil a échoué.
"""

import argparse
import json
import os
import subprocess
import sys

sys.path.append(
    os.path.normpath(os.path.join(os.path.dirname(__file__), "..", "..", ".."))
)

from script.odoo.migration import report_migration as rm  # noqa: E402

try:
    from script.todo.todo_i18n import t
except Exception:  # pragma: no cover - repli si i18n indisponible

    def t(key: str) -> str:
        return key


MARKER = "ERPLIBRE_SCHEMA "
# Le shell lit stdin : ce script y passe tel quel. Il ne commit rien.
SHELL_SCRIPT = """
import json
cr = env.cr
cr.execute(
    "SELECT table_name, column_name FROM information_schema.columns"
    " WHERE table_schema = current_schema()"
)
colonnes = {}
for table, colonne in cr.fetchall():
    colonnes.setdefault(table, set()).add(colonne)
manque = []
for nom in sorted(env.registry):
    Model = env.registry[nom]
    if Model._abstract or not getattr(Model, "_auto", False):
        continue
    table = Model._table
    module_modele = getattr(Model, "_original_module", None) or ""
    if table not in colonnes:
        manque.append({"model": nom, "table": table, "column": "",
                       "module": module_modele})
        continue
    for fname, field in Model._fields.items():
        if not field.store or not getattr(field, "column_type", None):
            continue
        if fname in colonnes[table]:
            continue
        manque.append({"model": nom, "table": table, "column": fname,
                       "module": getattr(field, "_module", None)
                       or module_modele})
print(%(marker)r + json.dumps(manque))
"""


def major(version):
    """12 pour « 12.0 », 12 ou « 12 »."""
    return int(str(version).split(".")[0])


def parse_output(sortie):
    """La liste que le shell a imprimée après MARKER, ou None."""
    for ligne in (sortie or "").splitlines():
        if ligne.startswith(MARKER):
            try:
                valeur = json.loads(ligne[len(MARKER) :])
            except ValueError:
                return None
            return valeur if isinstance(valeur, list) else None
    return None


def by_module(lignes):
    """{module: [« table.colonne » ou « table »]}, dans l'ordre reçu ; une
    ligne sans module est écartée : rien ne saurait la mettre à jour."""
    dct = {}
    for r in lignes:
        if not isinstance(r, dict) or not r.get("module"):
            continue
        cible = r["table"] + (f".{r['column']}" if r.get("column") else "")
        dct.setdefault(r["module"], [])
        if cible not in dct[r["module"]]:
            dct[r["module"]].append(cible)
    return dct


def scan(database, version, racine=".", config_path="./config.conf"):
    """{rows, error} : les colonnes que le code de `version` déclare et
    que `database` n'a pas. `rows` vide et `error` vide avant Odoo 10."""
    if major(version) < 10:
        return {"rows": [], "error": ""}
    settings = rm.read_settings(config_path)
    try:
        argv = rm.shell_argv(
            f"{major(version)}.0", database, settings, racine
        )
        fait = subprocess.run(
            argv,
            input=SHELL_SCRIPT % {"marker": MARKER},
            capture_output=True,
            text=True,
            timeout=900,
        )
    except (OSError, RuntimeError, subprocess.TimeoutExpired) as exc:
        return {"rows": [], "error": str(exc).splitlines()[0][:300]}
    lignes = parse_output(fait.stdout)
    if lignes is None:
        erreur = (fait.stderr or fait.stdout or "shell").strip().splitlines()
        return {"rows": [], "error": (erreur[-1] if erreur else "shell")[:300]}
    return {"rows": lignes, "error": ""}


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("-d", "--database", required=True)
    parser.add_argument("-t", "--version", required=True, help="12.0")
    parser.add_argument("-c", "--config", default="./config.conf")
    args = parser.parse_args(argv)
    rapport = scan(args.database, args.version, config_path=args.config)
    if rapport["error"]:
        print(f"❌ {rapport['error']}")
        return 2
    dct = by_module(rapport["rows"])
    for module, lst in sorted(dct.items()):
        print(f"🧱 {module} : {', '.join(lst)}")
    if not dct:
        print(f"✅ {t('Every stored field has its column')}")
        return 0
    return 1


if __name__ == "__main__":
    sys.exit(main())
