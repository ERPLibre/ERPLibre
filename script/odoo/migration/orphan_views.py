#!/usr/bin/env python3
# © 2021-2026 TechnoLibre (http://www.technolibre.ca)
# License AGPL-3.0 or later (http://www.gnu.org/licenses/agpl)

"""Les vues héritées qu'un module installé ne déclare plus, désactivées
AVANT une mise à jour de tous les modules.

À la fin du chargement d'un module, Odoo supprime les enregistrements
de ses xmlid non `noupdate` que le chargement n'a pas rencontrés : une
vue retirée du code disparaît donc d'elle-même. Mais la validation
passe avant : le parent rechargé depuis le nouveau code est contrôlé
avec ses vues héritées encore actives, et une vue retirée qui vise une
ancre que le parent n'a plus (« ne peut être localisé dans la vue
parente ») fait échouer la mise à jour entière.

Une vue est orpheline quand son xmlid appartient à un module installé
présent dans les sources de la version, n'est pas `noupdate`, n'est
déclaré par aucun fichier XML ou CSV de ces sources — un `id` nu dans
le module, ou qualifié `module.nom` dans n'importe lequel —, et qu'elle
hérite d'une autre vue. Elle est désactivée, jamais supprimée : une
vue inactive n'entre pas dans l'arch combinée du parent, et la
suppression reste celle qu'Odoo fait à la fin du chargement. Un
module qui n'a pas de source dans la version est laissé de côté.

Avant un « -u » de quelques modules, le relevé se borne aux vues de ces
modules et de leurs dépendants installés, que le « -u » recharge aussi :
une vue qui hérite d'un parent rechargé appartient forcément à l'un
d'eux, et les autres attendent la mise à jour de tous les modules.

Le relevé ne lit que ir_model_data, ir_module_module, ses dépendances et
les colonnes active / inherit_id d'ir_ui_view, jamais une arch ni une
donnée.

Codes de sortie de la ligne de commande : 0 rien à désactiver, 1 il en
reste, 2 l'outil a échoué.
"""

import argparse
import json
import os
import subprocess
import sys
import xml.etree.ElementTree as ET

sys.path.append(
    os.path.normpath(os.path.join(os.path.dirname(__file__), "..", "..", ".."))
)

MANIFESTS = ("__manifest__.py", "__openerp__.py")
# Les éléments XML qui créent un xmlid par leur attribut `id`.
ELEMENTS = (
    "record",
    "template",
    "menuitem",
    "report",
    "act_window",
    "url",
)


def major(version):
    """12 pour « 12.0 », 12 ou « 12 »."""
    return int(str(version).split(".")[0])


def _qualify(ident, module):
    """(module, nom) d'un id XML, nu ou qualifié."""
    if "." in ident:
        mod, nom = ident.split(".", 1)
        return mod, nom
    return module, ident


def ids_in_xml(texte, module):
    """{(module, nom)} des id que déclare un fichier XML ; vide s'il ne
    s'analyse pas."""
    try:
        racine = ET.fromstring(texte)
    except ET.ParseError:
        return set()
    trouves = set()
    for e in racine.iter():
        if e.tag in ELEMENTS and e.get("id"):
            trouves.add(_qualify(e.get("id"), module))
    return trouves


def ids_in_csv(texte, module):
    """{(module, nom)} de la colonne id d'un fichier CSV de données."""
    lignes = texte.splitlines()
    if not lignes:
        return set()
    entete = [c.strip().strip('"') for c in lignes[0].split(",")]
    if "id" not in entete:
        return set()
    rang = entete.index("id")
    trouves = set()
    for ligne in lignes[1:]:
        cellules = ligne.split(",")
        if len(cellules) > rang and cellules[rang].strip().strip('"'):
            trouves.add(_qualify(cellules[rang].strip().strip('"'), module))
    return trouves


def declared(version, racine="."):
    """(modules, ids) des sources de la version : les modules qui ont un
    manifeste, et {(module, nom)} de tous leurs fichiers XML et CSV, hors
    static/, tests/ et migrations/."""
    dossier = os.path.join(racine, f"odoo{major(version)}.0")
    modules, ids = set(), set()
    for base, sous, fichiers in os.walk(dossier):
        sous[:] = [
            s
            for s in sous
            if not s.startswith(".")
            and s
            not in ("static", "tests", "migrations", "upgrades", "node_modules")
        ]
        if any(m in fichiers for m in MANIFESTS):
            modules.add(os.path.basename(base))
        module = _module_of(base, dossier)
        if not module:
            continue
        for nom in fichiers:
            if not nom.endswith((".xml", ".csv")):
                continue
            try:
                with open(
                    os.path.join(base, nom), encoding="utf-8", errors="replace"
                ) as f:
                    texte = f.read()
            except OSError:
                continue
            if nom.endswith(".xml"):
                ids |= ids_in_xml(texte, module)
            else:
                ids |= ids_in_csv(texte, module)
    return modules, ids


def _module_of(dossier, racine_version):
    """Le module d'un dossier : lui-même ou le premier parent qui porte un
    manifeste, sans remonter au-delà de la version."""
    while dossier.startswith(racine_version) and dossier != racine_version:
        if any(os.path.isfile(os.path.join(dossier, m)) for m in MANIFESTS):
            return os.path.basename(dossier)
        dossier = os.path.dirname(dossier)
    return ""


def _psql(database, sql, read_only=True):
    """(sortie, erreur) d'une requête psql ; la lecture seule est tenue
    par le serveur. L'erreur est réduite à sa première ligne."""
    env = os.environ.copy()
    if read_only:
        env["PGOPTIONS"] = "-c default_transaction_read_only=on"
    env["PSQLRC"] = ""
    resultat = subprocess.run(
        ["psql", "-X", "-w", "-d", database, "-tA", "-c", sql],
        capture_output=True,
        text=True,
        env=env,
    )
    if resultat.returncode:
        erreur = (resultat.stderr or resultat.stdout).strip().splitlines()
        return None, erreur[0] if erreur else "psql"
    return resultat.stdout, ""


READ_SQL = """
SELECT coalesce(json_agg(json_build_object(
    'id', v.id, 'module', d.module, 'name', d.name,
    'parent', v.inherit_id) ORDER BY d.module, d.name), '[]')
FROM ir_model_data d
JOIN ir_ui_view v ON v.id = d.res_id
JOIN ir_module_module m ON m.name = d.module
WHERE d.model = 'ir.ui.view'
  AND NOT coalesce(d.noupdate, false)
  AND m.state IN ('installed', 'to upgrade')
  AND v.active
  AND v.inherit_id IS NOT NULL
"""


# [module, dépendance] des modules installés ou en attente de mise à jour.
DEPENDS_SQL = """
SELECT coalesce(json_agg(json_build_array(m.name, d.name)), '[]')
FROM ir_module_module_dependency d
JOIN ir_module_module m ON m.id = d.module_id
WHERE m.state IN ('installed', 'to upgrade')
"""


def reloaded(modules, aretes):
    """Les modules que recharge un « -u » de `modules` : eux et, de proche
    en proche, ceux qui dépendent de l'un d'eux. `aretes` est une suite de
    [module, dépendance]."""
    rendu = set(modules)
    while True:
        ajout = {m for m, dep in aretes if dep in rendu and m not in rendu}
        if not ajout:
            return rendu
        rendu |= ajout


def _read_json(database, sql):
    """(valeur, erreur) d'une requête qui rend un seul JSON."""
    sortie, erreur = _psql(database, sql)
    if erreur:
        return None, erreur
    try:
        return json.loads(sortie.strip() or "[]"), ""
    except ValueError as exc:
        return None, str(exc)


def scan(database, version, racine=".", modules=None):
    """{rows, error} : les vues héritées actives dont le xmlid n'est plus
    déclaré par les sources de la version. Chaque ligne porte id,
    module, name et parent. Avec `modules`, seules les vues des modules
    que recharge un « -u » de ceux-là sont relevées."""
    sources, ids = declared(version, racine)
    if not sources:
        return {"rows": [], "error": ""}
    lignes, erreur = _read_json(database, READ_SQL)
    if erreur:
        return {"rows": [], "error": erreur}
    if modules is not None:
        aretes, erreur = _read_json(database, DEPENDS_SQL)
        if erreur:
            return {"rows": [], "error": erreur}
        sources = sources & reloaded(modules, aretes)
    return {
        "rows": [
            r
            for r in lignes
            if r["module"] in sources and (r["module"], r["name"]) not in ids
        ],
        "error": "",
    }


def apply_sql(lignes):
    """Une seule instruction : désactiver, jamais supprimer."""
    ids = ", ".join(str(int(r["id"])) for r in lignes)
    return f"UPDATE ir_ui_view SET active = false WHERE id IN ({ids});"


def apply(database, lignes):
    """{deactivated: [xmlid], error} ; tout ou rien."""
    if not lignes:
        return {"deactivated": [], "error": ""}
    _sortie, erreur = _psql(database, apply_sql(lignes), read_only=False)
    if erreur:
        return {"deactivated": [], "error": erreur}
    return {
        "deactivated": [f"{r['module']}.{r['name']}" for r in lignes],
        "error": "",
    }


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("-d", "--database", required=True)
    parser.add_argument("-t", "--target", required=True, help="12.0")
    parser.add_argument("--apply", action="store_true")
    args = parser.parse_args(argv)
    rapport = scan(args.database, args.target)
    if rapport["error"]:
        print(f"❌ {rapport['error']}")
        return 2
    for r in rapport["rows"]:
        print(f"👻 {r['module']}.{r['name']} (#{r['id']} → #{r['parent']})")
    if not rapport["rows"]:
        return 0
    if not args.apply:
        return 1
    fait = apply(args.database, rapport["rows"])
    if fait["error"]:
        print(f"❌ {fait['error']}")
        return 2
    return 0


if __name__ == "__main__":
    sys.exit(main())
