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

Le relevé ne lit que le schéma, ir_module_module, ir_model_fields et
des comptes, jamais les valeurs ; une erreur de PostgreSQL est réduite à
sa première ligne, sans le DETAIL qui citerait une clé. Dans chaque
groupe, la ligne d'id le plus petit garde sa valeur ; les suivantes sont
réparées selon une stratégie nommée :

- `suffix` : une seule colonne de la contrainte est textuelle et assez
  longue ; chaque ligne reçoit « [2] », « [3] »… comme
  `utm.mixin._get_unique_names`, le premier numéro qu'aucune ligne de la
  table ne porte déjà dans cette colonne.
- `short_code` : la colonne est un code court que l'utilisateur choisit
  (RULES) ; chaque ligne reçoit le premier code libre parmi les lignes
  qui partagent les autres colonnes, son préfixe sans ses chiffres finaux
  suivi d'un numéro, raccourci pour tenir dans la longueur de la colonne,
  comme `account.journal.get_next_bank_cash_default_code` : BNK1, BNK2.
- `unlink` : la colonne est un many2one qu'Odoo ne permet que sur un
  enregistrement (RULES), un utilisateur lié à deux employés d'une même
  société ; elle passe à NULL sur les lignes suivantes, que la contrainte
  UNIQUE ignore, et la colonne liée qu'elle reflète aussi (le user_id de
  la ressource de l'employé). Seule une colonne qui accepte NULL et
  qu'ir_model_fields déclare many2one est touchée.

Les codes courts ne se renomment que dans les tables de RULES : ailleurs,
une colonne textuelle courte porte souvent un code normalisé (pays,
devise, langue) qu'une valeur inventée fausserait sans bruit, alors
qu'une contrainte absente est signalée. Un groupe sans stratégie est
seulement signalé. Le tout tient en une transaction, revérifiée à la
fin : un doublon restant annule tout. La réparation rend, pour chaque
groupe, les ids et les valeurs d'avant et d'après ; `members` lit les
mêmes pour un groupe qui n'est pas réparé. Ces valeurs ne vont qu'au
fichier de `values_path`, sous private/, que lit le rapport : la console
ne montre que des comptes.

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
    "has duplicates that no repair rule of the tool covers: the constraint"
    " will be missing after the update"
)

# Les réparations qui ne passent pas par le suffixe, par table et par
# ensemble de colonnes de la contrainte : l'ordre des colonnes ne compte
# pas, Odoo 16 écrit (company_id, code) ce que 15 écrit (code, company_id).
# Une table n'y entre que si changer la colonne en SQL suffit : le code
# d'un entrepôt, qu'Odoo recopie dans ses emplacements et ses séquences
# quand il change, n'y est pas.
# `column` est la colonne que la stratégie change. Pour « unlink »,
# `model` est le modèle qu'ir_model_fields doit déclarer, et `related`
# la colonne qu'elle reflète, atteinte par le many2one `through` : Odoo
# écrit l'une quand on écrit l'autre.
RULES = {
    ("account_journal", frozenset(("code", "company_id"))): {
        "strategy": "short_code",
        "column": "code",
    },
    ("hr_employee", frozenset(("user_id", "company_id"))): {
        "strategy": "unlink",
        "column": "user_id",
        "model": "hr.employee",
        "related": {
            "through": "resource_id",
            "table": "resource_resource",
            "column": "user_id",
            "model": "resource.resource",
        },
    },
}

# Ce que fait chaque stratégie aux lignes après la première d'un groupe :
# la console et le rapport le disent.
STRATEGY_LABEL = {
    "suffix": "[2], [3] suffix on the later rows",
    "short_code": "next free short code on the later rows",
    "unlink": "link removed from the later rows",
}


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
    transaction : une erreur annule tout. -q tait les étiquettes des
    commandes (CREATE TABLE, DO…) que psql écrit pour chaque instruction :
    la sortie ne porte que le résultat des SELECT. L'erreur rendue est
    nettoyée par _clean_error."""
    env = os.environ.copy()
    if read_only:
        env["PGOPTIONS"] = "-c default_transaction_read_only=on"
    env["PSQLRC"] = ""
    resultat = subprocess.run(
        ["psql", "-X", "-q", "-w", "-d", database, "-tA", "-c", sql],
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
    `i`), l'état de la base : colonnes trouvées avec leur type, leur
    longueur et si elles acceptent NULL, `id` entier, et `covered` quand
    un index unique porte déjà exactement ces colonnes. Ne lit que le
    schéma."""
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
            'length', k.character_maximum_length,
            'nullable', k.is_nullable = 'YES')), '[]')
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


def choose(table, colonnes, trouvees, has_id):
    """La stratégie d'une contrainte d'après le schéma de sa table :
    {strategy, column, length}, plus `model` et `related` pour « unlink »,
    ou None quand aucune ne s'applique. Le suffixe passe d'abord ; sinon
    la règle de RULES pour (table, colonnes). trouvees donne, par colonne,
    son type, sa longueur et si elle accepte NULL. Le many2one d'« unlink »
    reste à confirmer dans ir_model_fields (many2one_sql)."""
    if not has_id or any(c not in trouvees for c in colonnes):
        return None
    textes = [c for c in colonnes if trouvees[c]["type"] in TEXT_TYPES]
    if len(textes) == 1:
        longueur = trouvees[textes[0]]["length"]
        if longueur is None or longueur >= MIN_LENGTH:
            return {
                "strategy": "suffix",
                "column": textes[0],
                "length": longueur,
            }
    regle = RULES.get((table, frozenset(colonnes)))
    if not regle or regle["column"] not in colonnes:
        return None
    col = trouvees[regle["column"]]
    if regle["strategy"] == "short_code":
        if col["type"] in TEXT_TYPES and col["length"]:
            return {
                "strategy": "short_code",
                "column": regle["column"],
                "length": col["length"],
            }
        return None
    if regle["strategy"] == "unlink" and col.get("nullable"):
        return {
            "strategy": "unlink",
            "column": regle["column"],
            "length": None,
            "model": regle["model"],
            "related": regle.get("related"),
        }
    return None


def many2one_sql(champs):
    """Pour chaque champ (i, modèle, table, colonne, nul_requis), `ok`
    quand ir_model_fields le déclare many2one sur le modèle et que la
    colonne existe dans la table — et accepte NULL si nul_requis. Ne lit
    que le schéma et ir_model_fields."""
    valeurs = ", ".join(
        f"({i}, {_litteral(modele)}, {_litteral(tbl)}, {_litteral(col)},"
        f" {'true' if nul else 'false'})"
        for i, modele, tbl, col, nul in champs
    )
    return f"""
WITH c(i, model, tbl, col, nul) AS (VALUES {valeurs})
SELECT coalesce(json_agg(json_build_object('i', c.i, 'ok',
    EXISTS (
        SELECT 1 FROM ir_model_fields f
        WHERE f.model = c.model AND f.name = c.col
          AND f.ttype = 'many2one')
    AND EXISTS (
        SELECT 1 FROM information_schema.columns k
        WHERE k.table_schema = current_schema()
          AND k.table_name = c.tbl AND k.column_name = c.col
          AND (NOT c.nul OR k.is_nullable = 'YES'))
    ) ORDER BY c.i), '[]')
FROM c
"""


def _confirm_unlink(database, fiches):
    """Confirme dans ir_model_fields les many2one des fiches « unlink » :
    une colonne qui n'en est pas un renvoie sa fiche au signalement
    (column vidée) ; une colonne liée non confirmée retire `related`.
    Rend l'erreur de psql, vide sinon."""
    champs, renvois = [], []
    for f in fiches:
        if f.get("strategy") != "unlink":
            continue
        champs.append((len(champs), f["model"], f["table"], f["column"], True))
        renvois.append((f, "column"))
        rel = f.get("related")
        if rel:
            champs.append(
                (len(champs), f["model"], f["table"], rel["through"], False)
            )
            renvois.append((f, "through"))
            champs.append(
                (len(champs), rel["model"], rel["table"], rel["column"], True)
            )
            renvois.append((f, "related"))
    if not champs:
        return ""
    sortie, erreur = _psql(database, many2one_sql(champs))
    if erreur:
        return erreur
    try:
        oks = {k["i"]: k["ok"] for k in _json(sortie)}
    except ValueError as exc:
        return str(exc)
    for i, (f, quoi) in enumerate(renvois):
        if oks.get(i):
            continue
        if quoi == "column":
            f.update(column="", strategy="", related=None)
        else:
            f["related"] = None
    return ""


def scan(database, version, racine="."):
    """{rows, manual, ambiguous, error} : rows, les contraintes dont les
    doublons se réparent avant le palier vers version ; manual, celles
    dont les doublons ne se réparent pas, seulement signalées ;
    ambiguous, les clés dont la définition retenue ne se décide pas.
    Chaque ligne porte table, constraint (le nom PostgreSQL), columns,
    strategy et column (la colonne que la stratégie change, vides pour
    manual), length, groups et rows ; une ligne « unlink » porte aussi
    model et related."""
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
        choix = choose(c["table"], c["columns"], trouvees, e.get("has_id"))
        fiches[e["i"]] = dict(
            c,
            constraint=f"{c['table']}_{c['constraint']}",
            types=[trouvees[col]["type"] for col in c["columns"]],
            has_id=bool(e.get("has_id")),
            **(choix or {"strategy": "", "column": "", "length": None}),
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
    trouves, vus = [], set()
    for k in comptes:
        if not k["groups"]:
            continue
        fiche = dict(fiches[k["i"]], groups=k["groups"], rows=k["rows"])
        cle = (fiche["table"], tuple(fiche["columns"]))
        if cle in vus:
            continue
        vus.add(cle)
        trouves.append(fiche)
    erreur = _confirm_unlink(database, trouves)
    if erreur:
        return dict(vide, error=erreur)
    rows = [f for f in trouves if f["column"]]
    manual = [f for f in trouves if not f["column"]]
    return dict(vide, rows=rows, manual=manual)


def members_select(r):
    """La requête des lignes des groupes en double d'une contrainte : id,
    grp (l'id le plus petit du groupe, la ligne qui garde sa valeur), rang
    dans le groupe, et old, les valeurs des colonnes de la contrainte en
    jsonb. Une ligne dont une colonne est NULL n'entre dans aucun groupe."""
    cols = r["columns"]
    partition = f"PARTITION BY {_group_by(cols, 'x.')}"
    old = ", ".join(f"{_litteral(c)}, x.{_ident(c)}" for c in cols)
    return (
        f"SELECT id, grp, rang, old FROM ("
        f"SELECT x.id, min(x.id) OVER ({partition}) AS grp,"
        f" count(*) OVER ({partition}) AS taille,"
        f" row_number() OVER ({partition} ORDER BY x.id) AS rang,"
        f" jsonb_build_object({old}) AS old"
        f" FROM {_ident(r['table'])} x WHERE {_not_null(cols, 'x.')}) m"
        f" WHERE taille > 1"
    )


def short_code_value(orig, n, length):
    """Le code court numéro n tiré de orig, tel que le calcule le SQL de
    « short_code » : orig sans ses chiffres finaux (orig entier s'il n'est
    fait que de chiffres), raccourci pour que le numéro tienne dans length
    caractères, puis le numéro. None quand le numéro seul dépasse length."""
    if len(str(n)) > length:
        return None
    base = re.sub(r"[0-9]+$", "", orig) or orig
    return base[: length - len(str(n))] + str(n)


def short_code_sql(orig, n, length):
    """L'expression SQL de short_code_value, sur les expressions orig et n
    et la longueur entière length."""
    base = f"coalesce(nullif(regexp_replace({orig}, '[0-9]+$', ''), ''), {orig})"
    return f"left({base}, {int(length)} - length({n}::text)) || {n}"


def _strategy_body(r):
    """Le corps de boucle d'une stratégie, pour chaque `ligne` (id, grp,
    rang, old) d'un groupe après la première : la nouvelle valeur, la
    mise à jour, et son inscription dans ucd_change. Une ligne sans
    `strategy`, gardée par un passage antérieur, est un « suffix »."""
    tbl, col = _ident(r["table"]), _ident(r["column"])
    nom, cle = _litteral(r["constraint"]), _litteral(r["column"])
    orig = f"(ligne.old->>{cle})"
    noter = (
        f"    UPDATE ucd_change SET new = jsonb_build_object({cle}, {{v}})\n"
        f"      WHERE constraint_name = {nom}"
        f" AND table_name = {_litteral(r['table'])} AND row_id = ligne.id;"
    )
    if r.get("strategy") == "unlink":
        corps = ""
        rel = r.get("related")
        if rel:
            rtbl, rcol = _ident(rel["table"]), _ident(rel["column"])
            through = _ident(rel["through"])
            corps = f"""    INSERT INTO ucd_change
      (constraint_name, table_name, grp, row_id, old, new)
      SELECT {nom}, {_litteral(rel['table'])}, ligne.grp, y.id,
        jsonb_build_object({_litteral(rel['column'])}, y.{rcol}),
        jsonb_build_object({_litteral(rel['column'])}, NULL)
      FROM {tbl} e JOIN {rtbl} y ON y.id = e.{through}
      WHERE e.id = ligne.id AND y.{rcol} = e.{col};
    UPDATE {rtbl} y SET {rcol} = NULL FROM {tbl} e
      WHERE e.id = ligne.id AND y.id = e.{through} AND y.{rcol} = e.{col};
"""
        return (
            corps
            + f"    UPDATE {tbl} SET {col} = NULL WHERE id = ligne.id;\n"
            + noter.format(v="NULL")
        )
    if r.get("strategy") == "short_code":
        longueur = int(r["length"])
        autres = "".join(
            f" AND to_jsonb(y.{_ident(c)}) = ligne.old->{_litteral(c)}"
            for c in r["columns"]
            if c != r["column"]
        )
        message = _litteral(f"no free short code in {r['constraint']}")
        return f"""    n := 1;
    LOOP
      IF length(n::text) > {longueur} THEN
        RAISE EXCEPTION {message};
      END IF;
      candidate := {short_code_sql(orig, "n", longueur)};
      EXIT WHEN NOT EXISTS (
        SELECT 1 FROM {tbl} y WHERE y.{col}::text = candidate{autres});
      n := n + 1;
    END LOOP;
    UPDATE {tbl} SET {col} = candidate WHERE id = ligne.id;
{noter.format(v="candidate")}"""
    if r.get("length"):
        valeur = (
            f"left({orig}, {int(r['length'])}"
            " - length(' [' || n || ']')) || ' [' || n || ']'"
        )
    else:
        valeur = f"{orig} || ' [' || n || ']'"
    return f"""    n := ligne.rang;
    LOOP
      candidate := {valeur};
      EXIT WHEN NOT EXISTS (
        SELECT 1 FROM {tbl} WHERE {col}::text = candidate);
      n := n + 1;
    END LOOP;
    UPDATE {tbl} SET {col} = candidate WHERE id = ligne.id;
{noter.format(v="candidate")}"""


CHANGES_SQL = (
    "SELECT coalesce(json_agg(json_build_object("
    "'constraint', constraint_name, 'table', table_name, 'group', grp,"
    " 'id', row_id, 'old', old, 'new', new) ORDER BY seq), '[]')"
    " FROM ucd_change"
)


def apply_sql(lignes):
    """Un bloc par contrainte, dans une seule transaction, qui finit par
    rendre en json chaque ligne des groupes : contrainte, table, groupe,
    id, valeurs d'avant (old) et d'après (new, null pour une ligne gardée).

    Chaque ligne d'un groupe en double, après celle d'id le plus petit,
    est réparée selon sa stratégie. « suffix » : « valeur [n] », n part de
    son rang dans le groupe et avance jusqu'au premier numéro dont la
    valeur n'existe nulle part dans la colonne — ni une valeur d'origine,
    ni une déjà donnée, ni une que tient une autre contrainte de la
    table ; la valeur est tronquée pour tenir dans une colonne bornée.
    « short_code » : short_code_value pour n = 1, 2…, le premier qu'aucune
    ligne ne porte avec les mêmes autres colonnes ; une exception quand le
    numéro ne tient plus dans la colonne. « unlink » : la colonne passe à
    NULL, et la colonne liée de `related` aussi quand elle porte la même
    valeur. Le bloc recompte à la fin et lève une exception s'il reste un
    doublon ; un dernier bloc recompte toutes les contraintes, qu'un bloc
    suivant aurait pu rompre en changeant une colonne qu'elles partagent.
    Une exception annule la transaction entière."""
    blocs = [
        "CREATE TEMP TABLE ucd_change (seq serial, constraint_name text,"
        " table_name text, grp bigint, row_id bigint, old jsonb, new jsonb)"
        " ON COMMIT DROP;"
    ]
    for r in lignes:
        tbl, cols = _ident(r["table"]), r["columns"]
        membres = members_select(r)
        message = _litteral(f"duplicates remain in {r['constraint']}")
        blocs.append(
            f"""INSERT INTO ucd_change (constraint_name, table_name, grp, row_id, old)
  SELECT {_litteral(r['constraint'])}, {_litteral(r['table'])}, grp, id, old
  FROM ({membres}) d ORDER BY grp, id;
DO $$
DECLARE ligne record; n int; candidate text; reste int;
BEGIN
  FOR ligne IN
    SELECT id, grp, rang, old FROM ({membres}) d
    WHERE rang > 1 ORDER BY id
  LOOP
{_strategy_body(r)}
  END LOOP;
  SELECT count(*) INTO reste FROM (SELECT 1 FROM {tbl}
    WHERE {_not_null(cols)} GROUP BY {_group_by(cols)}
    HAVING count(*) > 1) s;
  IF reste > 0 THEN
    RAISE EXCEPTION {message};
  END IF;
END $$;"""
        )
    verifs = "".join(
        f"""  IF EXISTS (SELECT 1 FROM {_ident(r['table'])}
    WHERE {_not_null(r['columns'])} GROUP BY {_group_by(r['columns'])}
    HAVING count(*) > 1) THEN
    RAISE EXCEPTION {_litteral("duplicates remain in " + r['constraint'])};
  END IF;
"""
        for r in lignes
    )
    blocs.append(f"DO $$\nBEGIN\n{verifs}END $$;")
    blocs.append(CHANGES_SQL + ";")
    return "\n".join(blocs)


def apply(database, lignes):
    """{renamed: [contrainte], members: [ligne de groupe], error} ; tout
    ou rien. members vient de apply_sql et porte les valeurs : il ne va
    qu'au fichier de save_values."""
    if not lignes:
        return {"renamed": [], "members": [], "error": ""}
    sortie, erreur = _psql(database, apply_sql(lignes), read_only=False)
    if erreur:
        return {"renamed": [], "members": [], "error": erreur}
    try:
        membres = _json(sortie)
    except ValueError:
        membres = []
    return {
        "renamed": [r["constraint"] for r in lignes],
        "members": membres,
        "error": "",
    }


def members_sql(lignes):
    """La lecture des lignes des groupes en double de chaque contrainte,
    sans rien changer : le même json que apply_sql, new toujours null."""
    morceaux = [
        f"SELECT {i} AS o, {_litteral(r['constraint'])} AS c,"
        f" {_litteral(r['table'])} AS t, grp, id, old FROM ("
        f"{members_select(r)}) m{i}"
        for i, r in enumerate(lignes)
    ]
    return (
        "SELECT coalesce(json_agg(json_build_object('constraint', c,"
        " 'table', t, 'group', grp, 'id', id, 'old', old, 'new', NULL)"
        " ORDER BY o, grp, id), '[]') FROM ("
        + " UNION ALL ".join(morceaux)
        + ") u"
    )


def members(database, lignes):
    """{members, error} : les lignes des groupes en double des contraintes
    que l'outil ne répare pas ou dont la réparation n'est pas faite, lues
    sans rien changer. Elles portent les valeurs : elles ne vont qu'au
    fichier de save_values. Une table sans `id` entier (has_id faux) n'a
    pas de groupes à lire : elle est passée."""
    lignes = [r for r in lignes if r.get("has_id", True)]
    if not lignes:
        return {"members": [], "error": ""}
    sortie, erreur = _psql(database, members_sql(lignes))
    if erreur:
        return {"members": [], "error": erreur}
    try:
        return {"members": _json(sortie), "error": ""}
    except ValueError as exc:
        return {"members": [], "error": str(exc)}


def values_path(database, version, racine="."):
    """Le fichier des valeurs d'un palier, sous private/ : le seul endroit
    où l'outil écrit les valeurs des groupes."""
    return os.path.join(
        racine,
        "private",
        "odoo",
        "migration",
        database,
        "unique_duplicates",
        f"odoo{major(version)}.0.json",
    )


def group_members(membres):
    """{contrainte: [{kept, rows}]} : les lignes de members regroupées par
    contrainte et par groupe ; kept est l'id qui garde sa valeur, rows
    les lignes {table, id, old, new} dans l'ordre reçu."""
    groupes = {}
    for m in membres or []:
        if not isinstance(m, dict):
            continue
        par_groupe = groupes.setdefault(m.get("constraint"), {})
        groupe = par_groupe.setdefault(
            m.get("group"), {"kept": m.get("group"), "rows": []}
        )
        groupe["rows"].append(
            {
                "table": m.get("table"),
                "id": m.get("id"),
                "old": m.get("old"),
                "new": m.get("new"),
            }
        )
    return {c: list(g.values()) for c, g in groupes.items()}


def save_values(chemin, version, fiches, membres):
    """Écrit dans chemin, pour chaque contrainte de fiches, sa table, ses
    colonnes, sa stratégie, son action et ses groupes avec leurs valeurs.
    Une contrainte qu'un passage précédent du même palier a inscrite et
    que celui-ci ne relève plus garde son entrée. Rend chemin."""
    try:
        with open(chemin, encoding="utf-8") as f:
            avant = json.load(f).get("constraints") or []
    except (OSError, ValueError, AttributeError):
        avant = []
    groupes = group_members(membres)
    nouvelles = [
        {
            "constraint": r.get("constraint"),
            "table": r.get("table"),
            "columns": r.get("columns") or [],
            "strategy": r.get("strategy") or "",
            "action": r.get("action") or "manual",
            "groups": groupes.get(r.get("constraint"), []),
        }
        for r in fiches
    ]
    noms = {c["constraint"] for c in nouvelles}
    gardees = [
        c for c in avant if isinstance(c, dict) and c.get("constraint") not in noms
    ]
    os.makedirs(os.path.dirname(chemin), exist_ok=True)
    with open(chemin, "w", encoding="utf-8") as f:
        json.dump(
            {
                "version": f"{major(version)}.0",
                "constraints": gardees + nouvelles,
            },
            f,
            indent=2,
            ensure_ascii=False,
        )
    return chemin


def console_line(r):
    """La ligne de console d'une contrainte à réparer : son nom, ses
    colonnes, groupes / lignes, la colonne changée et la stratégie ;
    jamais une valeur."""
    return (
        f"{r['constraint']} ({', '.join(r['columns'])}):"
        f" {r['groups']} / {r['rows']} → {r['column']}:"
        f" {t(STRATEGY_LABEL[r.get('strategy') or 'suffix'])}"
    )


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
        print(f"🔁 {console_line(r)}")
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
