#!/usr/bin/env python3
# © 2021-2026 TechnoLibre (http://www.technolibre.ca)
# License AGPL-3.0 or later (http://www.gnu.org/licenses/agpl)

"""Les colonnes laissées par un champ devenu company_dependent, écartées
AVANT le palier vers Odoo 18.

Jusqu'à 17, un champ company_dependent n'a pas de colonne : ses valeurs
vivent dans `ir_property`. Un champ qui l'est devenu en cours de route
laisse la colonne de l'époque où il était stocké, que l'ORM ignore. En 18,
ces champs ont une colonne jsonb : l'ORM convertit la colonne existante,
et une colonne integer ne se convertit pas en jsonb (« cannot cast type
integer to jsonb »), le palier tombe avant que le script du module
(`openupgrade_180.convert_company_dependent`, dont `ADD COLUMN IF NOT
EXISTS` ne voit pas la vieille colonne) ne la remplisse depuis
`ir_property`.

Les champs viennent du code de la version cible : chaque déclaration
`fields.X(..., company_dependent=True)` des sources `odoo<N>.0/`, rattachée
au `_name` ou aux `_inherit` de sa classe. Une colonne de même nom, de
type autre que jsonb, d'un champ que la base déclare non stocké, est
renommée `openupgrade_legacy_<N>_0_<colonne>`,
le nom que donne `openupgrade.rename_columns(..., None)` : ce que le
script `stock` d'OpenUpgrade fait pour `responsible_id`, pour chaque champ.
Rien n'est supprimé. Le tout tient en une transaction ; rejoué, le relevé
ne trouve plus rien.

Codes de sortie de la ligne de commande : 0 rien à écarter, 1 il en
reste, 2 l'outil a échoué.
"""

import argparse
import ast
import json
import os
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


# Première version où un champ company_dependent a une colonne.
FIRST_VERSION = 18
MARK = "company_dependent"


def major(version):
    """18 pour « 18.0 », 18 ou « 18 »."""
    return int(str(version).split(".")[0])


def _strings(noeud):
    """Les chaînes d'une constante ou d'une liste de constantes."""
    if isinstance(noeud, ast.Constant) and isinstance(noeud.value, str):
        return [noeud.value]
    if isinstance(noeud, (ast.List, ast.Tuple)):
        return [
            e.value
            for e in noeud.elts
            if isinstance(e, ast.Constant) and isinstance(e.value, str)
        ]
    return []


def _company_dependent(appel):
    """Vrai pour un appel `fields.X(...)` qui porte company_dependent=True."""
    if not isinstance(appel, ast.Call):
        return False
    return any(
        k.arg == MARK
        and isinstance(k.value, ast.Constant)
        and k.value.value is True
        for k in appel.keywords
    )


def declared_in_source(texte):
    """{(modèle, champ)} des champs company_dependent d'un fichier Python ;
    vide si le fichier ne s'analyse pas."""
    try:
        arbre = ast.parse(texte)
    except (SyntaxError, ValueError):
        return set()
    trouves = set()
    for classe in ast.walk(arbre):
        if not isinstance(classe, ast.ClassDef):
            continue
        nom, herites, champs = [], [], []
        for instr in classe.body:
            if not isinstance(instr, ast.Assign):
                continue
            for cible in instr.targets:
                if not isinstance(cible, ast.Name):
                    continue
                if cible.id == "_name":
                    nom = _strings(instr.value)
                elif cible.id == "_inherit":
                    herites = _strings(instr.value)
                elif _company_dependent(instr.value):
                    champs.append(cible.id)
        for modele in nom or herites:
            trouves.update((modele, champ) for champ in champs)
    return trouves


def declared(version, racine="."):
    """{(modèle, champ)} déclarés company_dependent par les sources de la
    version cible sous racine ; seuls les fichiers qui nomment la marque
    sont analysés."""
    dossier = os.path.join(racine, f"odoo{major(version)}.0")
    trouves = set()
    for base, sous, fichiers in os.walk(dossier):
        sous[:] = [s for s in sous if not s.startswith(".")]
        for nom in fichiers:
            if not nom.endswith(".py"):
                continue
            chemin = os.path.join(base, nom)
            try:
                with open(chemin, encoding="utf-8", errors="replace") as f:
                    texte = f.read()
            except OSError:
                continue
            if MARK in texte:
                trouves |= declared_in_source(texte)
    return trouves


# Une colonne d'un champ encore stocké : signalée, jamais touchée.
MSG_STORED = (
    "is still stored at the source: left to its module's migration script,"
    " without which the jsonb conversion fails"
)


def legacy_name(version, colonne):
    """Le nom que `openupgrade.get_legacy_name` donne à la cible."""
    return f"openupgrade_legacy_{major(version)}_0_{colonne}"


def _psql(database, sql, read_only=True):
    """(sortie, erreur) d'une requête psql ; la lecture seule est tenue
    par le serveur. Plusieurs instructions d'un même -c forment une seule
    transaction : une erreur annule tout."""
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
        return None, (resultat.stderr or resultat.stdout).strip()
    return resultat.stdout, ""


def _litteral(texte):
    return "'" + texte.replace("'", "''") + "'"


def read_sql(paires):
    """La requête qui rend, en json, les colonnes non jsonb des paires
    (modèle, champ) ; la table est le nom du modèle, points en soulignés.
    `stored` est vrai quand la base ne déclare pas le champ non stocké :
    sa colonne porte alors ses vraies valeurs, que le script OpenUpgrade
    du module lit pour les convertir. Ne lit que le schéma et
    ir_model_fields."""
    valeurs = ", ".join(
        f"({_litteral(m)}, {_litteral(c)})" for m, c in sorted(paires)
    )
    return f"""
SELECT coalesce(json_agg(json_build_object(
    'model', p.model, 'field', p.field, 'table', c.table_name,
    'type', c.data_type, 'stored', NOT EXISTS (
        SELECT 1 FROM ir_model_fields f JOIN ir_model m ON m.id = f.model_id
        WHERE m.model = p.model AND f.name = p.field AND NOT f.store))
    ORDER BY p.model, p.field), '[]')
FROM (VALUES {valeurs}) AS p(model, field)
JOIN information_schema.columns c
  ON c.table_schema = current_schema()
 AND c.table_name = replace(p.model, '.', '_')
 AND c.column_name = p.field
WHERE c.data_type <> 'jsonb'
"""


def scan(database, version, racine="."):
    """{rows, stored, error} : rows, les colonnes à écarter avant le palier
    vers version ; stored, celles d'un champ encore stocké, laissées au
    script du module et seulement signalées : sans lui, la conversion
    tombe. Rien avant FIRST_VERSION."""
    vide = {"rows": [], "stored": [], "error": ""}
    if major(version) < FIRST_VERSION:
        return vide
    paires = declared(version, racine)
    if not paires:
        return vide
    sortie, erreur = _psql(database, read_sql(paires))
    if erreur:
        return dict(vide, error=erreur)
    try:
        lignes = json.loads(sortie.strip() or "[]")
    except ValueError as exc:
        return dict(vide, error=str(exc))
    for r in lignes:
        r["legacy"] = legacy_name(version, r["field"])
    return {
        "rows": [r for r in lignes if not r.get("stored")],
        "stored": [r for r in lignes if r.get("stored")],
        "error": "",
    }


def apply_sql(lignes):
    """Une instruction par colonne ; un nom d'arrivée déjà pris arrête
    tout plutôt que d'écraser une colonne gardée."""
    return "\n".join(
        f'ALTER TABLE "{r["table"]}" RENAME COLUMN "{r["field"]}"'
        f' TO "{r["legacy"]}";'
        for r in lignes
    )


def apply(database, lignes):
    """{renamed: [champ], error} ; tout ou rien."""
    if not lignes:
        return {"renamed": [], "error": ""}
    _sortie, erreur = _psql(database, apply_sql(lignes), read_only=False)
    if erreur:
        return {"renamed": [], "error": erreur}
    return {
        "renamed": [f"{r['model']}.{r['field']}" for r in lignes],
        "error": "",
    }


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("-d", "--database", required=True)
    parser.add_argument("-t", "--target", required=True, help="18.0")
    parser.add_argument("--apply", action="store_true")
    args = parser.parse_args(argv)
    rapport = scan(args.database, args.target)
    if rapport["error"]:
        print(f"❌ {rapport['error']}")
        return 2
    for r in rapport["rows"]:
        print(f"🗄️ {r['table']}.{r['field']} ({r['type']}) → {r['legacy']}")
    for r in rapport["stored"]:
        print(
            f"⚠️ {r['table']}.{r['field']} ({r['type']})"
            f" {t(MSG_STORED)}"
        )
    if not rapport["rows"]:
        return 0
    if not args.apply:
        return 1
    fait = apply(args.database, rapport["rows"])
    if fait["error"]:
        print(f"❌ {fait['error'][-500:]}")
        return 2
    return 0


if __name__ == "__main__":
    sys.exit(main())
