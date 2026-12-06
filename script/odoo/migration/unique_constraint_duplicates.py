#!/usr/bin/env python3
# © 2021-2026 TechnoLibre (http://www.technolibre.ca)
# License AGPL-3.0 or later (http://www.gnu.org/licenses/agpl)

"""Les doublons qu'une contrainte UNIQUE de la version cible rencontre,
rendus uniques AVANT le palier.

Une version qui ajoute `UNIQUE(name)` à un modèle trouve, dans une base
ancienne, des lignes qui partagent la valeur : copies d'un même
enregistrement (« X (copie) ») ou saisies répétées. Odoo journalise
l'échec de la contrainte et continue, la base reste sans elle ; mais si
la colonne change ensuite de type dans le même chargement — un champ
traduit en 15 et non traduit en 16 passe par jsonb puis revient en
varchar —, PostgreSQL reconstruit l'index et le palier tombe
(« could not create unique index »). Ni Odoo ni OpenUpgrade ne
dédoublonnent.

Les contraintes viennent du code de la version cible : chaque
`_sql_constraints` des sources `odoo<N>.0/`, et, à partir de 19,
`models.Constraint(...)` et `models.UniqueIndex(...)`. Comme Odoo, une
contrainte suit l'héritage : celle d'un mixin vaut pour chaque modèle qui
l'hérite, et une clé redéfinie par un module qui dépend du premier
remplace la définition d'origine — élargie à d'autres colonnes, ou
neutralisée par un CHECK. Seule la définition qui l'emporte parmi les
modules installés est retenue ; quand aucun module installé ne dépend de
tous les autres qui la définissent différemment, la clé est écartée
plutôt que devinée. Une contrainte que la base tient déjà, ou un index
unique sur les mêmes colonnes, n'est pas relevée ; une table que les
scripts de pré-migration d'OpenUpgrade renomment ou mettent de côté
non plus : ses lignes ne restent pas sous la contrainte.

Le relevé ne lit que le schéma, ir_module_module et des comptes, jamais
les valeurs ; une erreur de PostgreSQL est réduite à sa première ligne,
sans le DETAIL qui citerait une clé. Un groupe se répare quand une seule
colonne de la contrainte est textuelle et assez longue pour un suffixe :
la ligne d'id le plus petit garde sa valeur, chacune des suivantes reçoit
« [2] », « [3] »… comme `utm.mixin._get_unique_names`, le premier
numéro qu'aucune ligne de la table ne porte déjà dans cette colonne. Une
autre forme est seulement signalée. Le tout tient en une transaction,
revérifiée à la fin : un doublon restant annule tout.

Codes de sortie de la ligne de commande : 0 rien à dédoublonner, 1 il en
reste, 2 l'outil a échoué.
"""

import argparse
import ast
import json
import os
import re
import subprocess
import sys
import warnings

sys.path.append(
    os.path.normpath(os.path.join(os.path.dirname(__file__), "..", "..", ".."))
)

try:
    from script.todo.todo_i18n import t
except Exception:  # pragma: no cover - repli si i18n indisponible

    def t(key: str) -> str:
        return key


MANIFESTS = ("__manifest__.py", "__openerp__.py")
TEXT_TYPES = ("character varying", "text")
# Longueur minimale d'une colonne bornée pour recevoir un suffixe : en
# deçà, « [10] » ne laisserait presque rien de la valeur.
MIN_LENGTH = 16

_UNIQUE_RE = re.compile(r"^\s*unique\s*\((?P<cols>[^()]*)\)\s*$", re.I)
_INDEX_RE = re.compile(r"^\s*\((?P<cols>[^()]*)\)\s*$")
_COL_RE = re.compile(r'^"?([a-z_][a-z0-9_]*)"?$')
_KEY_RE = re.compile(r"(?i)\bkey\s*\(.*")

# Une contrainte dont la forme ne se répare pas : signalée, jamais touchée.
MSG_MANUAL = (
    "has duplicates the tool does not rename (no single text column, or one"
    " too short for a suffix): the constraint will be missing after the"
    " update"
)


def major(version):
    """16 pour « 16.0 », 16 ou « 16 »."""
    return int(str(version).split(".")[0])


def columns_of(definition, index=False):
    """Les colonnes d'une définition `UNIQUE(a, b)` — ou `(a, b)` pour un
    UniqueIndex —, None pour toute autre forme : CHECK, expression,
    WHERE, NULLS NOT DISTINCT."""
    if not isinstance(definition, str):
        return None
    m = (_INDEX_RE if index else _UNIQUE_RE).match(definition)
    if not m:
        return None
    colonnes = []
    for morceau in m.group("cols").split(","):
        c = _COL_RE.match(morceau.strip().lower())
        if not c:
            return None
        colonnes.append(c.group(1))
    return colonnes or None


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


def _constant(noeud):
    if isinstance(noeud, ast.Constant) and isinstance(noeud.value, str):
        return noeud.value
    return None


def _call_name(appel):
    """« Constraint » pour `models.Constraint(...)` ou `Constraint(...)`."""
    if not isinstance(appel, ast.Call):
        return None
    f = appel.func
    if isinstance(f, ast.Attribute):
        return f.attr
    if isinstance(f, ast.Name):
        return f.id
    return None


def classes_in_source(texte, module=""):
    """Les classes de modèle d'un fichier Python : {module, name,
    inherit, table, constraints}, où constraints est une liste de
    (clé, colonnes) — colonnes None pour une définition qui n'est pas
    un UNIQUE simple, qui remplace pourtant la clé. Vide si le fichier
    ne s'analyse pas."""
    try:
        # Les sources d'Odoo portent des échappements que Python 3.12
        # signale ; ils ne changent rien à l'arbre.
        with warnings.catch_warnings():
            warnings.simplefilter("ignore", SyntaxWarning)
            arbre = ast.parse(texte)
    except (SyntaxError, ValueError):
        return []
    classes = []
    for classe in ast.walk(arbre):
        if not isinstance(classe, ast.ClassDef):
            continue
        fiche = {
            "module": module,
            "name": [],
            "inherit": [],
            "table": None,
            "constraints": [],
        }
        for instr in classe.body:
            if not isinstance(instr, ast.Assign):
                continue
            for cible in instr.targets:
                if not isinstance(cible, ast.Name):
                    continue
                if cible.id == "_name":
                    fiche["name"] = _strings(instr.value)
                elif cible.id == "_inherit":
                    fiche["inherit"] = _strings(instr.value)
                elif cible.id == "_table":
                    fiche["table"] = _constant(instr.value)
                elif cible.id == "_sql_constraints":
                    if not isinstance(instr.value, (ast.List, ast.Tuple)):
                        continue
                    for e in instr.value.elts:
                        if not isinstance(e, ast.Tuple) or len(e.elts) < 2:
                            continue
                        cle = _constant(e.elts[0])
                        if cle:
                            fiche["constraints"].append(
                                (cle, columns_of(_constant(e.elts[1])))
                            )
                elif _call_name(instr.value) in (
                    "Constraint",
                    "UniqueIndex",
                    "Index",
                ):
                    appel = instr.value
                    arg = _constant(appel.args[0]) if appel.args else None
                    cols = (
                        None
                        if _call_name(appel) == "Index"
                        else columns_of(
                            arg, index=_call_name(appel) == "UniqueIndex"
                        )
                    )
                    fiche["constraints"].append((cible.id.lstrip("_"), cols))
        if fiche["name"] or fiche["inherit"]:
            classes.append(fiche)
    return classes


def _models_of(fiche):
    """Le modèle qu'une classe définit ou étend : son `_name`, sinon le
    premier `_inherit`, comme Odoo ; les autres sont ses parents."""
    return fiche["name"][:1] or fiche["inherit"][:1]


def resolve(classes):
    """[{module, via, table, constraint, columns}] : chaque contrainte
    posée sur la table de chaque modèle qui la reçoit, directement ou
    par héritage d'un modèle parent (un mixin). `module` déclare la
    contrainte et décide de sa préséance ; `via` est le module qui
    ajoute l'héritage, lui aussi requis. L'héritage se propage jusqu'à
    stabilité."""
    tables = {}
    for f in classes:
        if f["table"]:
            for m in _models_of(f):
                tables[m] = f["table"]
    # Contraintes portées par un modèle : celles de toutes les classes
    # qui le définissent ou l'étendent, puis celles de ses parents.
    propres, parents = {}, {}
    for f in classes:
        for m in _models_of(f):
            propres.setdefault(m, set()).update(
                (f["module"], cle, tuple(c) if c else None, f["module"])
                for cle, c in f["constraints"]
            )
            for p in f["inherit"]:
                if p != m:
                    parents.setdefault(m, set()).add((f["module"], p))
    portees = {m: set(v) for m, v in propres.items()}
    for _tour in range(20):
        change = False
        for m, lst in parents.items():
            for module, p in lst:
                for mod, cle, cols, _via in list(portees.get(p, ())):
                    # La contrainte héritée vaut quand le module qui
                    # ajoute l'héritage est installé.
                    entree = (mod, cle, cols, module)
                    if entree not in portees.setdefault(m, set()):
                        portees[m].add(entree)
                        change = True
        if not change:
            break
    trouves = []
    for m, lst in sorted(portees.items()):
        table = tables.get(m) or m.replace(".", "_")
        for module, cle, cols, via in sorted(lst, key=repr):
            trouves.append(
                {
                    "module": module,
                    "via": via,
                    "table": table,
                    "constraint": cle,
                    "columns": list(cols) if cols else None,
                }
            )
    return trouves


def declared_in_source(texte, module=""):
    """Les contraintes d'un seul fichier, héritage compris."""
    return resolve(classes_in_source(texte, module))


def _module_of(chemin, racine_version):
    """Le module d'un fichier : le premier dossier parent qui porte un
    manifeste, sans remonter au-delà de la version."""
    dossier = os.path.dirname(chemin)
    while dossier.startswith(racine_version) and dossier != racine_version:
        if any(os.path.isfile(os.path.join(dossier, m)) for m in MANIFESTS):
            return os.path.basename(dossier)
        dossier = os.path.dirname(dossier)
    return ""


def _walk(dossier):
    """Les fichiers de la version, sans les tests ni les scripts de
    migration, qui ne déclarent pas de modèle installé."""
    for base, sous, fichiers in os.walk(dossier):
        sous[:] = [
            s
            for s in sous
            if not s.startswith(".")
            and s not in ("tests", "migrations", "upgrades", "node_modules")
        ]
        for nom in fichiers:
            yield base, nom


def _read(chemin):
    try:
        with open(chemin, encoding="utf-8", errors="replace") as f:
            return f.read()
    except OSError:
        return None


def declared(version, racine="."):
    """Les contraintes des sources de la version cible sous racine,
    héritage compris. Seuls les fichiers qui portent une classe de
    modèle ET une contrainte sont analysés, plus ceux qui déclarent
    un `_inherit`, pour suivre les mixins."""
    dossier = os.path.join(racine, f"odoo{major(version)}.0")
    classes = []
    for base, nom in _walk(dossier):
        if not nom.endswith(".py"):
            continue
        chemin = os.path.join(base, nom)
        texte = _read(chemin)
        if not texte or "_inherit" not in texte and "_name" not in texte:
            continue
        module = _module_of(chemin, dossier)
        if module:
            classes.extend(classes_in_source(texte, module))
    return resolve(classes)


def dependencies(version, racine="."):
    """{module: {dépendances directes}} d'après les manifestes de la
    version cible."""
    dossier = os.path.join(racine, f"odoo{major(version)}.0")
    graphe = {}
    for base, nom in _walk(dossier):
        if nom not in MANIFESTS:
            continue
        texte = _read(os.path.join(base, nom))
        try:
            manifeste = ast.literal_eval(texte or "")
        except (SyntaxError, ValueError):
            continue
        if isinstance(manifeste, dict):
            graphe[os.path.basename(base)] = set(
                manifeste.get("depends") or []
            )
    return graphe


# Les appels d'openupgradelib qui emportent une table ailleurs avant le
# chargement : ses lignes ne restent pas sous la contrainte de la cible.
MOVERS = ("rename_tables", "rename_models")


def _first_names(noeud, module_vars):
    """Les premiers éléments des paires (ancien, nouveau) d'un argument
    de rename_tables ou rename_models, une liste écrite en place ou
    nommée au niveau du module."""
    if isinstance(noeud, ast.Name):
        noeud = module_vars.get(noeud.id)
    if not isinstance(noeud, (ast.List, ast.Tuple)):
        return []
    noms = []
    for paire in noeud.elts:
        if isinstance(paire, (ast.List, ast.Tuple)) and paire.elts:
            nom = _constant(paire.elts[0])
            if nom:
                noms.append(nom)
    return noms


def moved_in_source(texte):
    """Les tables qu'un script de migration renomme ou met de côté :
    l'ancien nom de chaque paire de rename_tables, la table de l'ancien
    modèle de chaque paire de rename_models."""
    try:
        with warnings.catch_warnings():
            warnings.simplefilter("ignore", SyntaxWarning)
            arbre = ast.parse(texte)
    except (SyntaxError, ValueError):
        return set()
    module_vars = {
        cible.id: instr.value
        for instr in arbre.body
        if isinstance(instr, ast.Assign)
        for cible in instr.targets
        if isinstance(cible, ast.Name)
    }
    tables = set()
    for appel in ast.walk(arbre):
        nom = _call_name(appel)
        if nom not in MOVERS:
            continue
        for arg in appel.args[1:2]:
            for ancien in _first_names(arg, module_vars):
                tables.add(
                    ancien.replace(".", "_") if nom == "rename_models" else ancien
                )
    return tables


def moved(version, racine="."):
    """Les tables que les scripts de pré-migration d'OpenUpgrade pour la
    version cible renomment ou mettent de côté."""
    dossier = os.path.join(racine, f"odoo{major(version)}.0", "OCA_OpenUpgrade")
    prefixe = f"{major(version)}.0"
    tables = set()
    for base, sous, fichiers in os.walk(dossier):
        sous[:] = [x for x in sous if not x.startswith(".")]
        if not os.path.basename(base).startswith(prefixe):
            continue
        for nom in fichiers:
            if nom.startswith("pre-") and nom.endswith(".py"):
                texte = _read(os.path.join(base, nom))
                if texte and any(m in texte for m in MOVERS):
                    tables |= moved_in_source(texte)
    return tables


def _ancestors(module, graphe, memo):
    """Les dépendances transitives d'un module."""
    if module in memo:
        return memo[module]
    memo[module] = set()
    vus, pile = set(), list(graphe.get(module, ()))
    while pile:
        d = pile.pop()
        if d in vus:
            continue
        vus.add(d)
        pile.extend(graphe.get(d, ()))
    memo[module] = vus
    return vus


def effective(entrees, installes, graphe):
    """Les contraintes UNIQUE qu'Odoo pose vraiment : par (table, clé),
    la définition du module installé qui dépend de tous les autres
    modules installés qui la définissent autrement. Rend (retenues,
    ambiguës) ; une clé ambiguë n'est ni retenue ni devinée."""
    groupes = {}
    for e in entrees:
        if e["module"] in installes and e.get("via", e["module"]) in installes:
            groupes.setdefault((e["table"], e["constraint"]), []).append(e)
    retenues, ambigues, memo = [], [], {}
    for (table, cle), lst in sorted(groupes.items()):
        formes = {tuple(e["columns"]) if e["columns"] else None for e in lst}
        if len(formes) == 1:
            gagnante = lst[0]
        else:
            gagnantes = [
                e
                for e in lst
                if all(
                    autre["module"] == e["module"]
                    or autre["module"] in _ancestors(e["module"], graphe, memo)
                    for autre in lst
                    if (tuple(autre["columns"]) if autre["columns"] else None)
                    != (tuple(e["columns"]) if e["columns"] else None)
                )
            ]
            formes_g = {
                tuple(e["columns"]) if e["columns"] else None
                for e in gagnantes
            }
            if len(formes_g) != 1:
                ambigues.append({"table": table, "constraint": cle})
                continue
            gagnante = gagnantes[0]
        if gagnante["columns"]:
            retenues.append(gagnante)
    return retenues, ambigues


def _clean_error(texte):
    """La première ligne d'une erreur psql, sans clé ni valeur citée :
    le DETAIL et le CONTEXT de PostgreSQL peuvent reproduire des
    données."""
    premiere = (texte or "").strip().splitlines()[:1]
    return _KEY_RE.sub("", premiere[0]).strip() if premiere else ""


def _psql(database, sql, read_only=True):
    """(sortie, erreur) d'une requête psql ; la lecture seule est tenue
    par le serveur. Plusieurs instructions d'un même -c forment une seule
    transaction : une erreur annule tout. L'erreur rendue est nettoyée
    par _clean_error."""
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
        return None, _clean_error(resultat.stderr or resultat.stdout)
    return resultat.stdout, ""


def _litteral(texte):
    return "'" + texte.replace("'", "''") + "'"


def _ident(nom):
    return '"' + nom.replace('"', '""') + '"'


def schema_sql(contraintes):
    """La requête qui rend, en json et par contrainte candidate (indice
    `i`), l'état de la base : colonnes trouvées avec leur type et leur
    longueur, `id` entier, et `covered` quand un index unique porte déjà
    exactement ces colonnes. Ne lit que le schéma."""
    valeurs = ", ".join(
        f"({i}, {_litteral(c['table'])},"
        f" ARRAY[{', '.join(_litteral(x) for x in c['columns'])}]::text[])"
        for i, c in enumerate(contraintes)
    )
    return f"""
WITH c(i, tbl, cols) AS (VALUES {valeurs})
SELECT coalesce(json_agg(json_build_object(
    'i', c.i,
    'has_id', EXISTS (
        SELECT 1 FROM information_schema.columns k
        WHERE k.table_schema = current_schema()
          AND k.table_name = c.tbl AND k.column_name = 'id'
          AND k.data_type IN ('integer', 'bigint')),
    'columns', (
        SELECT coalesce(json_agg(json_build_object(
            'name', k.column_name, 'type', k.data_type,
            'length', k.character_maximum_length)), '[]')
        FROM information_schema.columns k
        WHERE k.table_schema = current_schema()
          AND k.table_name = c.tbl AND k.column_name = ANY (c.cols)),
    'covered', EXISTS (
        SELECT 1 FROM pg_index x
        JOIN pg_class r ON r.oid = x.indrelid
        JOIN pg_namespace n ON n.oid = r.relnamespace
        WHERE n.nspname = current_schema() AND r.relname = c.tbl
          AND x.indisunique AND x.indpred IS NULL AND x.indexprs IS NULL
          AND (SELECT array_agg(a.attname::text ORDER BY a.attname)
               FROM pg_attribute a
               WHERE a.attrelid = r.oid
                 AND a.attnum = ANY (x.indkey::int2[]))
              = (SELECT array_agg(v ORDER BY v) FROM unnest(c.cols) v))
    ) ORDER BY c.i), '[]')
FROM c
"""


INSTALLED_SQL = (
    "SELECT coalesce(json_agg(name), '[]') FROM ir_module_module"
    " WHERE state IN ('installed', 'to upgrade', 'to install')"
)


def _not_null(colonnes, alias=""):
    return " AND ".join(f"{alias}{_ident(c)} IS NOT NULL" for c in colonnes)


def _group_by(colonnes, alias=""):
    return ", ".join(f"{alias}{_ident(c)}" for c in colonnes)


def count_sql(candidats):
    """Pour chaque candidat (i, table, colonnes), le nombre de groupes en
    double et de lignes qu'ils portent. Une ligne dont une colonne est
    NULL n'entre dans aucun groupe : PostgreSQL ne la compare pas."""
    morceaux = [
        f"SELECT {i} AS i, count(*) AS groups,"
        f" coalesce(sum(n), 0) AS rows FROM ("
        f"SELECT count(*) AS n FROM {_ident(tbl)}"
        f" WHERE {_not_null(cols)} GROUP BY {_group_by(cols)}"
        f" HAVING count(*) > 1) s"
        for i, tbl, cols in candidats
    ]
    return (
        "SELECT coalesce(json_agg(json_build_object("
        "'i', i, 'groups', groups, 'rows', rows) ORDER BY i), '[]') FROM ("
        + " UNION ALL ".join(morceaux)
        + ") t"
    )


def _json(sortie):
    return json.loads((sortie or "").strip() or "[]")


def scan(database, version, racine="."):
    """{rows, manual, ambiguous, error} : rows, les contraintes dont les
    doublons se renomment avant le palier vers version ; manual, celles
    dont les doublons ne se réparent pas, seulement signalées ;
    ambiguous, les clés dont la définition retenue ne se décide pas.
    Chaque ligne porte table, constraint (le nom PostgreSQL), columns,
    column (la colonne textuelle renommée), length, groups et rows."""
    vide = {"rows": [], "manual": [], "ambiguous": [], "error": ""}
    entrees = declared(version, racine)
    if not entrees:
        return vide
    sortie, erreur = _psql(database, INSTALLED_SQL)
    if erreur:
        return dict(vide, error=erreur)
    try:
        installes = set(_json(sortie))
    except ValueError as exc:
        return dict(vide, error=str(exc))
    contraintes, ambigues = effective(
        entrees, installes, dependencies(version, racine)
    )
    emportees = moved(version, racine)
    contraintes = [c for c in contraintes if c["table"] not in emportees]
    vide["ambiguous"] = ambigues
    if not contraintes:
        return vide
    sortie, erreur = _psql(database, schema_sql(contraintes))
    if erreur:
        return dict(vide, error=erreur)
    try:
        etats = _json(sortie)
    except ValueError as exc:
        return dict(vide, error=str(exc))
    candidats, fiches = [], {}
    for e in etats:
        c = contraintes[e["i"]]
        trouvees = {k["name"]: k for k in e.get("columns") or []}
        if e.get("covered"):
            continue
        if any(col not in trouvees for col in c["columns"]):
            continue
        textes = [
            col for col in c["columns"] if trouvees[col]["type"] in TEXT_TYPES
        ]
        longueur = trouvees[textes[0]]["length"] if len(textes) == 1 else None
        reparable = (
            len(textes) == 1
            and e.get("has_id")
            and (longueur is None or longueur >= MIN_LENGTH)
        )
        fiches[e["i"]] = dict(
            c,
            constraint=f"{c['table']}_{c['constraint']}",
            types=[trouvees[col]["type"] for col in c["columns"]],
            column=textes[0] if reparable else "",
            length=longueur,
        )
        candidats.append((e["i"], c["table"], c["columns"]))
    if not candidats:
        return vide
    sortie, erreur = _psql(database, count_sql(candidats))
    if erreur:
        return dict(vide, error=erreur)
    try:
        comptes = _json(sortie)
    except ValueError as exc:
        return dict(vide, error=str(exc))
    rows, manual, vus = [], [], set()
    for k in comptes:
        if not k["groups"]:
            continue
        fiche = dict(fiches[k["i"]], groups=k["groups"], rows=k["rows"])
        cle = (fiche["table"], tuple(fiche["columns"]))
        if cle in vus:
            continue
        vus.add(cle)
        (rows if fiche["column"] else manual).append(fiche)
    return dict(vide, rows=rows, manual=manual)


def apply_sql(lignes):
    """Un bloc par contrainte, dans une seule transaction.

    Chaque ligne d'un groupe en double, après celle d'id le plus petit,
    reçoit « valeur [n] » : n part de son rang dans le groupe et avance
    jusqu'au premier numéro dont la valeur n'existe nulle part dans la
    colonne — ni une valeur d'origine, ni une déjà donnée, ni une que
    tient une autre contrainte de la table. La valeur est tronquée pour
    que le tout tienne dans une colonne bornée. Le bloc recompte à la
    fin et lève une exception s'il reste un doublon : la transaction
    entière est alors annulée."""
    blocs = []
    for r in lignes:
        tbl, cols, col = _ident(r["table"]), r["columns"], _ident(r["column"])
        if r.get("length"):
            valeur = (
                f"left(ligne.orig, {int(r['length'])}"
                " - length(' [' || n || ']')) || ' [' || n || ']'"
            )
        else:
            valeur = "ligne.orig || ' [' || n || ']'"
        message = _litteral(f"duplicates remain in {r['constraint']}")
        blocs.append(
            f"""DO $$
DECLARE ligne record; n int; candidate text; reste int;
BEGIN
  FOR ligne IN
    SELECT id, orig, rang FROM (
      SELECT x.id, x.{col}::text AS orig, row_number() OVER (
        PARTITION BY {_group_by(cols, "x.")} ORDER BY x.id) AS rang
      FROM {tbl} x WHERE {_not_null(cols, "x.")}) d
    WHERE rang > 1 ORDER BY id
  LOOP
    n := ligne.rang;
    LOOP
      candidate := {valeur};
      EXIT WHEN NOT EXISTS (
        SELECT 1 FROM {tbl} WHERE {col}::text = candidate);
      n := n + 1;
    END LOOP;
    UPDATE {tbl} SET {col} = candidate WHERE id = ligne.id;
  END LOOP;
  SELECT count(*) INTO reste FROM (SELECT 1 FROM {tbl}
    WHERE {_not_null(cols)} GROUP BY {_group_by(cols)}
    HAVING count(*) > 1) s;
  IF reste > 0 THEN
    RAISE EXCEPTION {message};
  END IF;
END $$;"""
        )
    return "\n".join(blocs)


def apply(database, lignes):
    """{renamed: [contrainte], error} ; tout ou rien."""
    if not lignes:
        return {"renamed": [], "error": ""}
    _sortie, erreur = _psql(database, apply_sql(lignes), read_only=False)
    if erreur:
        return {"renamed": [], "error": erreur}
    return {"renamed": [r["constraint"] for r in lignes], "error": ""}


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
        print(
            f"🔁 {r['constraint']} ({', '.join(r['columns'])}):"
            f" {r['groups']} / {r['rows']} → {r['column']} [n]"
        )
    for r in rapport["manual"]:
        print(
            f"⚠️ {r['constraint']} ({', '.join(r['columns'])}):"
            f" {r['groups']} / {r['rows']} {t(MSG_MANUAL)}"
        )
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
