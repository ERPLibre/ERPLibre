#!/usr/bin/env python3
# © 2021-2026 TechnoLibre (http://www.technolibre.ca)
# License AGPL-3.0 or later (http://www.gnu.org/licenses/agpl)

"""Les clés étrangères qu'Odoo déclare et que PostgreSQL n'a pas.

Une clé étrangère absente laisse s'accumuler des lignes orphelines : des
références vers des enregistrements supprimés. Odoo jusqu'à 16 tente de
recréer la clé à chaque mise à jour, échoue sur ces orphelines, écrit
« bad query ALTER TABLE ... ADD FOREIGN KEY » et continue. Odoo 17
(`Registry.check_foreign_keys`) lève `ForeignKeyViolation` : le registre
ne se charge plus et le palier meurt.

Ce que l'outil compare, sans registre Odoo, par psql seul :

  déclarées   les many2one de `ir_model_fields` (colonne présente dans
              la table du modèle, table cible ordinaire avec un `id`),
              et les deux colonnes des many2many dont la table de
              relation est connue ; les noms de type « f » de
              `ir_model_constraint` y sont rapprochés. Ce dernier est
              incomplet sur les vieilles versions : il confirme, il ne
              suffit pas.
  présentes   toute clé de `pg_constraint` sur cette colonne vers la
              bonne table, quel que soit son nom.

Pour chaque clé absente, les orphelines sont traitées selon le
`ondelete` déclaré, comme Odoo l'aurait fait au moment de la
suppression :

  cascade               les lignes orphelines sont supprimées
  set null              la référence est vidée ; colonne NOT NULL :
                        signalé seulement
  restrict / no action  signalé seulement, et la clé n'est pas créée
  table d'assistant     (modèle transitoire) les orphelines sont
                        supprimées, quel que soit le `ondelete`

Puis la clé est créée avec le bon ON DELETE, sans nom imposé : PostgreSQL
la nomme comme Odoo l'aurait fait, et Odoo la trouve à la mise à jour
suivante. Une table dont la clé est présente n'est jamais touchée par
l'outil ; une suppression peut toutefois se propager par une clé présente
« ON DELETE CASCADE », comme dans Odoo.

Les chaînes : supprimer des lignes d'une table B rend orphelines les
lignes de A qui pointaient vers elles. Les clés sont donc traitées dans
l'ordre des dépendances — celle dont la table source est la cible d'une
autre passe d'abord —, chaque clé recompte ses orphelines au moment de
la traiter, et une clé qui se référence elle-même (`parent_id`) répète
sa suppression jusqu'à n'en plus trouver. En lecture seule, les comptes
sont ceux du premier niveau.

Limite : la table d'un modèle se déduit de son nom (`a.b` → `a_b`). Un
modèle à `_table` personnalisé n'est pas retrouvé et ses champs sont
ignorés, jamais devinés.

Lecture seule par défaut. `--apply` répare, puis RELIT pour vérifier.
Codes de sortie : 0 rien d'absent, 1 il en reste, 2 l'outil a échoué.
"""

import argparse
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


ONDELETE = {
    "cascade": "CASCADE",
    "set null": "SET NULL",
    "restrict": "RESTRICT",
    "no action": "NO ACTION",
}

# `confdeltype` de pg_constraint, pour dire comment une clé présente
# se comporte. Même table que `_CONFDELTYPES` d'Odoo, inversée.
CONFDELTYPE = {
    "c": "cascade",
    "n": "set null",
    "r": "restrict",
    "a": "no action",
    "d": "set default",
}

# Une clé qui se référence elle-même supprime un niveau d'arbre par
# passe. La borne protège d'une boucle sans fin si une suppression
# recréait sans cesse des orphelines, ce qu'aucun schéma sain ne fait.
MAX_PASSES = 1000

# `ir_actions` est hérité par chaque type d'action : Odoo n'y pose
# jamais de clé (`update_db_foreign_key`), l'outil non plus.
TABLES_SANS_CLE = {"ir_actions"}

# `to_jsonb(ligne)` lit une colonne qui peut ne pas exister selon la
# version — `transient` n'existe pas en 8, qui écrit `osv_memory` ;
# `relation_table` n'existe pas partout — sans échouer : la clé absente
# rend NULL. Les colonnes candidates se limitent aux entiers.
#
# `live` écarte un champ dont TOUS les identifiants appartiennent à des
# modules désinstallés : ses lignes de `ir_model_fields` survivent au
# module, la colonne aussi, mais Odoo ne déclare plus la clé. Un champ
# sans identifiant (champ personnalisé) reste vivant.
CATALOGUE = """
SELECT json_build_object(
 'models', (
   SELECT coalesce(json_agg(json_build_array(
            j->>'model',
            coalesce((j->>'transient')::boolean,
                     (j->>'osv_memory')::boolean, false))), '[]')
   FROM (SELECT to_jsonb(m) AS j FROM ir_model m) s),
 'fields', (
   SELECT coalesce(json_agg(json_build_object(
            'model', j->>'model', 'name', j->>'name',
            'ttype', j->>'ttype', 'relation', j->>'relation',
            'on_delete', j->>'on_delete',
            'relation_table', j->>'relation_table',
            'column1', j->>'column1', 'column2', j->>'column2',
            'store', j->>'store', 'live', live)), '[]')
   FROM (SELECT to_jsonb(f) AS j,
                NOT EXISTS (
                  SELECT 1 FROM ir_model_data d
                  WHERE d.model = 'ir.model.fields' AND d.res_id = f.id)
                OR EXISTS (
                  SELECT 1 FROM ir_model_data d
                  JOIN ir_module_module mm ON mm.name = d.module
                  WHERE d.model = 'ir.model.fields' AND d.res_id = f.id
                    AND mm.state IN ('installed', 'to upgrade',
                                     'to install')) AS live
         FROM ir_model_fields f
         WHERE f.ttype IN ('many2one', 'many2many')) s),
 'columns', (
   SELECT coalesce(json_agg(json_build_array(
            c.relname, a.attname, a.attnotnull)), '[]')
   FROM pg_attribute a
   JOIN pg_class c ON c.oid = a.attrelid
   JOIN pg_namespace n ON n.oid = c.relnamespace
   WHERE n.nspname = 'public' AND c.relkind = 'r'
     AND a.attnum > 0 AND NOT a.attisdropped
     AND a.atttypid IN ('int2'::regtype, 'int4'::regtype,
                        'int8'::regtype)),
 'constraints', (
   SELECT coalesce(json_agg(json_build_array(m.model, k.name)), '[]')
   FROM ir_model_constraint k
   JOIN ir_model m ON m.id = k.model
   WHERE k.type = 'f'),
 'present', (
   SELECT coalesce(json_agg(json_build_array(
            c1.relname, a1.attname, c2.relname, fk.confdeltype,
            fk.conname)), '[]')
   FROM pg_constraint fk
   JOIN pg_class c1 ON c1.oid = fk.conrelid
   JOIN pg_class c2 ON c2.oid = fk.confrelid
   JOIN pg_namespace n ON n.oid = c1.relnamespace
   JOIN pg_attribute a1
     ON a1.attrelid = c1.oid AND a1.attnum = fk.conkey[1]
   WHERE fk.contype = 'f' AND n.nspname = 'public')
)
"""


def ident(nom):
    """Un identifiant SQL entre guillemets, guillemets internes doublés."""
    return '"' + str(nom).replace('"', '""') + '"'


def literal(texte):
    """Une chaîne SQL entre apostrophes, apostrophes internes doublées."""
    return "'" + str(texte).replace("'", "''") + "'"


def table_of(model):
    """La table d'un modèle par la convention d'Odoo : `a.b` → `a_b`."""
    return (model or "").replace(".", "_")


def key_of(fk):
    return (fk["table"], fk["column"])


def default_ondelete(not_null, transient, target_transient):
    """Le `ondelete` qu'Odoo prend quand le champ n'en déclare pas.

    Même règle que `Many2one.setup_nonrelated` : un assistant qui pointe
    vers un modèle ordinaire passe en cascade s'il est requis ; sinon
    requis donne restrict, et facultatif set null.
    """
    if transient and not target_transient:
        return "cascade" if not_null else "set null"
    return "restrict" if not_null else "set null"


def resoudre(candidats):
    """La cible d'une colonne que plusieurs champs déclarent.

    `candidats` : [{target, ondelete, transient}], dans un ordre
    quelconque — `json_agg` n'en garantit aucun ; le résultat n'en
    dépend pas. Une seule cible : elle est prise. Plusieurs : celle des
    déclarants ordinaires (non transitoires) si elle est unique ; sinon
    la colonne est « ambiguous » — signalée, jamais réparée : poser une
    clé vers la mauvaise table rendrait orphelines toutes ses lignes.
    Le déclarant retenu est le premier ordinaire, par ordre de cible
    puis de `ondelete`. `transient` n'est vrai que si TOUS les
    déclarants sont des assistants : une table de relation partagée
    avec un modèle ordinaire porte des données à garder.
    """
    lst = sorted(
        candidats,
        key=lambda c: (bool(c["transient"]), c["target"], c["ondelete"]),
    )
    cibles = sorted({c["target"] for c in lst})
    ordinaires = sorted({c["target"] for c in lst if not c["transient"]})
    ambigu = len(cibles) > 1 and len(ordinaires) != 1
    if len(cibles) > 1 and not ambigu:
        lst = [c for c in lst if c["target"] == ordinaires[0]]
    return {
        "target": lst[0]["target"],
        "targets": cibles,
        "ambiguous": ambigu,
        "ondelete": lst[0]["ondelete"],
        "transient": all(c["transient"] for c in candidats),
    }


def declared(catalogue):
    """Les clés étrangères qu'Odoo déclare, une par (table, colonne).

    Chaque entrée : table, column, target, targets (toutes les cibles
    déclarées pour cette colonne), ambiguous, ondelete, transient,
    not_null, declared_by (liste parmi « fields », « constraint »),
    name (le nom de `ir_model_constraint` s'il a été rapproché).
    Rend aussi la liste des noms de `ir_model_constraint` qu'aucun champ
    n'explique — rapportés, jamais traités : sans champ, ni la cible ni
    le `ondelete` ne sont connus.

    Plusieurs champs peuvent déclarer la même colonne : un modèle qui
    recopie un many2many sous un autre `_name` — souvent un assistant —
    déclare la même table de relation, sa propre table en source. Voir
    `resoudre` pour le choix de la cible.
    """
    colonnes = {}
    for table, colonne, not_null in catalogue.get("columns") or []:
        colonnes.setdefault(table, {})[colonne] = bool(not_null)
    transitoire = {
        table_of(modele): bool(flag)
        for modele, flag in catalogue.get("models") or []
    }

    def utilisable(table, colonne, cible):
        return (
            table in colonnes
            and colonne in colonnes[table]
            and cible in colonnes
            and "id" in colonnes[cible]
            and cible not in TABLES_SANS_CLE
        )

    candidats = {}

    def inscrire(table, colonne, cible, ondelete, transient):
        if not utilisable(table, colonne, cible):
            return
        candidats.setdefault((table, colonne), []).append(
            {"target": cible, "ondelete": ondelete, "transient": transient}
        )

    for champ in catalogue.get("fields") or []:
        # Un champ calculé non stocké laisse parfois sa colonne derrière
        # lui ; Odoo n'y déclare plus de clé.
        if str(champ.get("store")).lower() == "false":
            continue
        if champ.get("live") is False:
            continue
        modele = champ.get("model") or ""
        source = table_of(modele)
        cible = table_of(champ.get("relation"))
        transient = transitoire.get(source, False)
        if champ.get("ttype") == "many2one":
            colonne = champ.get("name") or ""
            not_null = colonnes.get(source, {}).get(colonne, False)
            ondelete = (champ.get("on_delete") or "").strip().lower()
            if ondelete not in ONDELETE:
                ondelete = default_ondelete(
                    not_null, transient, transitoire.get(cible, False)
                )
            if ondelete == "set null" and not_null and transient:
                ondelete = "cascade"
            inscrire(source, colonne, cible, ondelete, transient)
        elif champ.get("ttype") == "many2many":
            relation = champ.get("relation_table") or ""
            col1 = champ.get("column1") or ""
            col2 = champ.get("column2") or ""
            if not (relation and col1 and col2):
                continue
            # Les deux colonnes d'une table de relation sont en cascade
            # (`Many2many.update_db_foreign_keys`) : un lien vers un
            # enregistrement disparu n'a plus de sens.
            inscrire(relation, col1, source, "cascade", transient)
            inscrire(relation, col2, cible, "cascade", transient)

    dct = {
        (table, colonne): dict(
            resoudre(lst),
            table=table,
            column=colonne,
            not_null=colonnes[table][colonne],
            declared_by=["fields"],
            name="",
        )
        for (table, colonne), lst in candidats.items()
    }
    par_nom = {
        f"{table}_{colonne}_fkey": (table, colonne) for table, colonne in dct
    }
    inexpliquees = []
    for modele, nom in catalogue.get("constraints") or []:
        cle = par_nom.get(nom)
        if cle is None:
            inexpliquees.append(nom)
            continue
        dct[cle]["name"] = nom
        if "constraint" not in dct[cle]["declared_by"]:
            dct[cle]["declared_by"].append("constraint")
    return sorted(dct.values(), key=key_of), sorted(set(inexpliquees))


def classify(lst_declared, present_rows):
    """(absentes, mal dirigées, nombre de présentes).

    Présente : une clé sur cette colonne vers la bonne table, quel que
    soit son nom ou son ON DELETE. Mal dirigée : la colonne porte une
    clé vers une AUTRE table ; Odoo 17 la supprimera pour recréer la
    sienne, mais l'outil ne retire pas une contrainte qu'il n'a pas
    posée.
    """
    existantes = {}
    for table, colonne, cible, deltype, nom in present_rows or []:
        existantes.setdefault((table, colonne), []).append(
            (cible, CONFDELTYPE.get(deltype, deltype), nom)
        )
    absentes, mal_dirigees, presentes = [], [], 0
    for fk in lst_declared:
        trouvees = existantes.get(key_of(fk), [])
        # Une clé vers n'importe quelle cible déclarée compte : quand
        # deux modèles déclarent la colonne, celle que PostgreSQL porte
        # est celle de l'un d'eux.
        cibles = fk.get("targets") or [fk["target"]]
        if any(cible in cibles for cible, _d, _n in trouvees):
            presentes += 1
        elif trouvees:
            entree = dict(fk)
            entree["existing"] = [
                {"target": c, "ondelete": d, "name": n} for c, d, n in trouvees
            ]
            mal_dirigees.append(entree)
        else:
            absentes.append(dict(fk))
    return absentes, mal_dirigees, presentes


def plan(fk, orphans):
    """Ce que la réparation fera de cette clé, vu ses orphelines.

    « create » : aucune orpheline, la clé est posée telle quelle.
    « delete » / « set_null » : les orphelines sont traitées, puis la
    clé est posée. « report » : rien n'est touché et la clé n'est pas
    créée — restrict, set null sur une colonne NOT NULL, ou cible
    ambiguë, même sans orpheline : la table visée n'est pas connue.
    """
    if fk.get("ambiguous"):
        return "report"
    if not orphans:
        return "create"
    if fk.get("transient") or fk["ondelete"] == "cascade":
        return "delete"
    if fk["ondelete"] == "set null":
        return "report" if fk.get("not_null") else "set_null"
    return "report"


def dependency_order(lst_fk):
    """Les clés dans l'ordre où leurs suppressions ne se rattrapent pas.

    Une clé dont la table SOURCE est la cible d'une autre passe avant
    celle-ci : ses suppressions y créent des orphelines, que la seconde
    comptera en son temps. Tri topologique stable ; un cycle se rompt
    sur la première clé restante dans l'ordre d'entrée.
    """
    restantes = list(lst_fk)
    ordre = []
    while restantes:

        def attend(fk):
            # Une autre clé restante écrit encore dans sa cible.
            return any(
                autre is not fk and autre["table"] == fk["target"]
                for autre in restantes
            )

        pretes = [fk for fk in restantes if not attend(fk)] or restantes[:1]
        ordre.extend(pretes)
        restantes = [
            fk for fk in restantes if all(fk is not p for p in pretes)
        ]
    return ordre


def orphan_predicate(fk, alias="s"):
    """La condition SQL d'une ligne orpheline, sur l'alias donné."""
    colonne = f"{alias}.{ident(fk['column'])}"
    return (
        f"{colonne} IS NOT NULL AND NOT EXISTS (SELECT 1 FROM"
        f" {ident(fk['target'])} t WHERE t.id = {colonne})"
    )


def count_sql(lst_fk):
    """Une seule requête : [[table, colonne, orphelines], ...] en JSON.

    UNION ALL plutôt que `json_build_object` : ce dernier plafonne à cent
    arguments, et une vieille base peut avoir perdu plus de cinquante
    clés.
    """
    parties = [
        f"SELECT {literal(fk['table'])} AS tbl,"
        f" {literal(fk['column'])} AS col,"
        f" (SELECT count(*) FROM {ident(fk['table'])} s"
        f" WHERE {orphan_predicate(fk)}) AS n"
        for fk in lst_fk
    ]
    return (
        "SELECT coalesce(json_agg(json_build_array(tbl, col, n)), '[]') FROM ("
        + " UNION ALL ".join(parties)
        + ") x"
    )


def delete_sql(fk):
    return (
        f"WITH d AS (DELETE FROM {ident(fk['table'])} s"
        f" WHERE {orphan_predicate(fk)} RETURNING 1) SELECT count(*) FROM d"
    )


def null_sql(fk):
    return (
        f"WITH d AS (UPDATE {ident(fk['table'])} s SET {ident(fk['column'])}"
        f" = NULL WHERE {orphan_predicate(fk)} RETURNING 1)"
        " SELECT count(*) FROM d"
    )


def add_sql(fk):
    """La clé, telle qu'Odoo l'écrit (`sql.add_foreign_key`) : sans nom,
    PostgreSQL la nomme `{table}_{colonne}_fkey`."""
    return (
        f"ALTER TABLE {ident(fk['table'])} ADD FOREIGN KEY"
        f" ({ident(fk['column'])}) REFERENCES {ident(fk['target'])}(id)"
        f" ON DELETE {ONDELETE[fk['ondelete']]}"
    )


class PsqlDatabase:
    """La base, par psql. Les tests la remplacent par une base en mémoire.

    Les lectures passent en transaction lecture seule IMPOSÉE PAR LE
    SERVEUR : une écriture qui se glisserait dans un mode sans --apply
    serait refusée par PostgreSQL, pas par une relecture du code.
    """

    def __init__(self, database):
        self.database = database
        self.last_error = ""

    def _psql(self, sql, read_only):
        env = os.environ.copy()
        env["PSQLRC"] = ""
        if read_only:
            env["PGOPTIONS"] = "-c default_transaction_read_only=on"
        try:
            fait = subprocess.run(
                [
                    "psql",
                    "-X",
                    "-w",
                    "-v",
                    "ON_ERROR_STOP=1",
                    "-d",
                    self.database,
                    "-tA",
                    "-c",
                    sql,
                ],
                capture_output=True,
                text=True,
                env=env,
            )
        except OSError as erreur:
            self.last_error = str(erreur)
            return None
        if fait.returncode:
            self.last_error = (fait.stderr or "").strip()
            return None
        return fait.stdout

    def _json(self, sql):
        sortie = self._psql(sql, read_only=True)
        if sortie is None:
            return None
        try:
            return json.loads(sortie.strip() or "null")
        except ValueError:
            self.last_error = sortie[:200]
            return None

    def catalogue(self):
        return self._json(CATALOGUE)

    def orphans(self, lst_fk):
        """{(table, colonne): nombre}, ou None si la base ne répond pas."""
        if not lst_fk:
            return {}
        lignes = self._json(count_sql(lst_fk))
        if lignes is None:
            return None
        return {(tbl, col): int(n) for tbl, col, n in lignes}

    def _count(self, sql):
        sortie = self._psql(sql, read_only=False)
        if sortie is None:
            return None
        return int((sortie.strip() or "0").splitlines()[-1])

    def delete_orphans(self, fk):
        """Lignes supprimées, ou None en échec (voir `last_error`)."""
        return self._count(delete_sql(fk))

    def null_orphans(self, fk):
        return self._count(null_sql(fk))

    def add_foreign_key(self, fk):
        return self._psql(add_sql(fk), read_only=False) is not None


def scan(db):
    """L'état sans rien toucher : un rapport, ou None si base muette."""
    catalogue = db.catalogue()
    if not isinstance(catalogue, dict):
        return None
    lst_declared, inexpliquees = declared(catalogue)
    absentes, mal_dirigees, presentes = classify(
        lst_declared, catalogue.get("present")
    )
    comptes = db.orphans(absentes + mal_dirigees)
    if comptes is None:
        return None
    for fk in absentes + mal_dirigees:
        fk["orphans"] = comptes.get(key_of(fk), 0)
        fk["removed"] = 0
        fk["applied"] = False
        fk["error"] = ""
    for fk in absentes:
        fk["action"] = plan(fk, fk["orphans"])
    for fk in mal_dirigees:
        fk["action"] = "mismatch"
    return {
        "database": getattr(db, "database", ""),
        "applied": False,
        "declared": len(lst_declared),
        "present": presentes,
        "missing": absentes,
        "mismatch": mal_dirigees,
        "unresolved_constraints": inexpliquees,
    }


def repair(db, apply=False):
    """Le rapport, après réparation si `apply`. None si base muette.

    Chaque clé recompte ses orphelines au moment où elle passe : une
    suppression faite plus tôt dans la chaîne a pu en créer. Une clé qui
    échoue n'arrête pas les suivantes ; son erreur est gardée.
    """
    rapport = scan(db)
    if rapport is None or not apply:
        return rapport
    rapport["applied"] = True
    for fk in dependency_order(rapport["missing"]):
        comptes = db.orphans([fk])
        if comptes is None:
            fk["action"] = "failed"
            fk["error"] = getattr(db, "last_error", "")
            continue
        fk["orphans"] = comptes.get(key_of(fk), 0)
        fk["action"] = plan(fk, fk["orphans"])
        if fk["action"] == "report":
            continue
        retires = 0
        if fk["action"] == "delete":
            for _passe in range(MAX_PASSES):
                n = db.delete_orphans(fk)
                if n is None:
                    retires = None
                    break
                retires += n
                # Une seule passe suffit sauf quand la clé se référence
                # elle-même : chaque passe en libère un niveau.
                if not n or fk["target"] != fk["table"]:
                    break
        elif fk["action"] == "set_null":
            retires = db.null_orphans(fk)
        if retires is None:
            fk["action"] = "failed"
            fk["error"] = getattr(db, "last_error", "")
            continue
        fk["removed"] = retires
        if db.add_foreign_key(fk):
            fk["applied"] = True
        else:
            fk["action"] = "failed"
            fk["error"] = getattr(db, "last_error", "")
    return rapport


def remaining(rapport):
    """Les clés toujours absentes après le passage."""
    return [fk for fk in rapport["missing"] if not fk.get("applied")]


def findings(rapport):
    """Ce qui reste à signaler : les clés absentes, et les clés mal
    dirigées qui portent des orphelines — sans orpheline, une clé vers
    une autre table ne bloque rien (table de relation partagée par deux
    many2many, par exemple)."""
    return remaining(rapport) + [
        fk for fk in rapport["mismatch"] if fk.get("orphans")
    ]


def render(rapport):
    """Le rapport lisible, une ligne par clé absente ou mal dirigée."""
    absentes = rapport["missing"]
    compte = f"({rapport['present']}/{rapport['declared']} {t('present')})"
    if absentes:
        lignes = [
            f"🔗 {len(absentes)}"
            f" {t('foreign key(s) declared by Odoo missing')}"
            f" {t('in PostgreSQL')} {compte}"
        ]
    else:
        lignes = [f"✅ {t('No declared foreign key is missing')} {compte}"]
    for fk in absentes:
        if fk.get("applied"):
            etat = "✅"
        elif fk["action"] in ("failed", "report"):
            etat = "❌"
        else:
            etat = "·"
        genre = fk["ondelete"]
        if fk["transient"]:
            genre += ", " + t("wizard")
        if fk.get("ambiguous"):
            genre += ", " + t("ambiguous target") + " ("
            genre += ", ".join(fk.get("targets") or []) + ")"
        ligne = (
            f"   {etat} {fk['table']}.{fk['column']} → {fk['target']}"
            f" [{genre}] : {fk['orphans']} {t('orphan row(s)')},"
            f" {fk['action']}"
        )
        if fk.get("removed"):
            ligne += f" ({fk['removed']} {t('row(s) changed')})"
        if fk.get("error"):
            ligne += f" — {fk['error'][:200]}"
        lignes.append(ligne)
    for fk in rapport["mismatch"]:
        cibles = ", ".join(e["target"] for e in fk["existing"])
        lignes.append(
            f"   ⚠ {fk['table']}.{fk['column']} → {fk['target']} :"
            f" {t('the column references another table')} ({cibles}),"
            f" {fk['orphans']} {t('orphan row(s)')}"
        )
    if not rapport["applied"] and absentes:
        lignes.append("")
        lignes.append(f"   {t('Use --apply to repair them.')}")
    return lignes


def main(argv=None):
    parser = argparse.ArgumentParser(
        description=(
            "Compare the foreign keys Odoo declares with those present in"
            " PostgreSQL, handle the orphan rows of each missing one per its"
            " ondelete, then create it. Report only by default."
        )
    )
    parser.add_argument("-d", "--database", required=True)
    parser.add_argument(
        "--apply",
        action="store_true",
        help="repair the orphans and create the keys (default: report only)",
    )
    parser.add_argument(
        "--json",
        metavar="PATH",
        help="also write the report as JSON to PATH ('-' = stdout only)",
    )
    config = parser.parse_args(argv)

    db = PsqlDatabase(config.database)
    rapport = repair(db, apply=config.apply)
    if rapport is None:
        print(f"❌ {t('Cannot read the database: ')}{config.database}")
        if db.last_error:
            print(f"   {db.last_error[:500]}")
        return 2
    if config.apply and rapport["missing"]:
        # RELIRE : annoncer « créée » sans regarder ferait croire le
        # problème réglé alors qu'un verrou a pu refuser la clé.
        relu = scan(db)
        if relu is not None:
            encore = {key_of(fk) for fk in relu["missing"]}
            for fk in rapport["missing"]:
                if fk.get("applied") and key_of(fk) in encore:
                    fk["applied"] = False
                    fk["action"] = "failed"
                    fk["error"] = t("still missing after the repair")
    texte = json.dumps(rapport, indent=2, sort_keys=True, ensure_ascii=False)
    if config.json == "-":
        print(texte)
    else:
        if config.json:
            dossier = os.path.dirname(config.json)
            if dossier:
                os.makedirs(dossier, exist_ok=True)
            with open(config.json, "w", encoding="utf-8") as fichier:
                fichier.write(texte + "\n")
        print("\n".join(render(rapport)))
    return 1 if findings(rapport) else 0


if __name__ == "__main__":
    sys.exit(main())
