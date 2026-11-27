#!/usr/bin/env python3
# © 2026 TechnoLibre (http://www.technolibre.ca)
# License AGPL-3.0 or later (http://www.gnu.org/licenses/agpl)

"""Les tables orphelines d'une base Odoo servie par systemd : les lister,
puis en exporter une et la supprimer.

Une table orpheline est une table du schéma `public` qu'aucun modèle
installé ne réclame : le reste d'un module désinstallé sans `DROP
TABLE`, ou une copie faite à la main. Chaque sauvegarde la recopie, chaque
montée de version la transporte. La décision est celle
d'`analyse_schema_size.py` (`table_owners`, `table_origin`) : la table d'un
modèle d'`ir_model`, `_table` surchargé compris, une table m2m
d'`ir_model_relation` ou une table d'extension n'est jamais orpheline.
Deux propriétaires de plus sont reconnus ici, par prudence avant de
supprimer : une table nommée par `relation_table` d'`ir_model_fields`, et
une table qui porte une contrainte enregistrée par Odoo dans
`ir_model_constraint`.

Les modes
---------
- (défaut) lister les orphelines, les plus lourdes d'abord, avec leur
  poids, leurs lignes estimées (`reltuples`, « ? » sans ANALYZE) et ce
  qu'il est permis d'en faire. Lecture seule.
- `--drop TABLE` : exporter la table, vérifier l'export, puis la
  supprimer. Le plan s'affiche d'abord (la table, le fichier d'export, les
  commandes exactes, mot de passe masqué) ; puis, au terminal, il faut
  TAPER le nom de la table pour continuer ; `--yes` saute la question,
  `--dry-run` s'arrête au plan, et sans terminal rien n'est supprimé sans
  `--yes`.

Ce qui n'est jamais supprimé
----------------------------
- une table qui n'est pas orpheline ;
- une table de l'espace de noms des modèles du module `base` (`ir_`,
  `res_`, `base_`), même orpheline : une erreur de classement y coûterait
  la base entière ;
- une table qu'une clé étrangère d'une table non orpheline, ou d'un autre
  schéma, référence. Référencée par des orphelines seulement, elle est
  supprimable une fois celles-ci supprimées : la liste le dit.

`DROP TABLE` est lancé sans `CASCADE` : PostgreSQL refuse lui-même ce qui
dépend encore de la table (vue, clé étrangère ajoutée entre-temps).

L'export puis la suppression
----------------------------
pg_dump (`--table`, sans propriétaires ni droits) écrit la table, gzip,
dans `<export-dir>/<base>/<base>_<table>_<AAAA-MM-JJ>_<HH>h<MM>m<SS>s
.sql.gz`, fichier 0600 dans un dossier 0700 au compte courant. Il s'écrit
sous `.partial`, se relit en entier (gzip intact, `CREATE TABLE` et
`COPY` de la table, marque de fin de pg_dump), puis prend son nom
définitif. Le dossier s'ouvre sans suivre de lien et doit appartenir au
compte courant : un dossier posé par un autre compte n'est pas suivi. La
relecture passe par le descripteur du dossier, jamais par le chemin.

La suppression tient en une transaction : verrou exclusif sur la table
(`lock_timeout` de 10 s), puis deux contrôles — le nombre de lignes est
celui de l'export, et aucune ligne n'a été écrite par une transaction
plus récente que le `xmin` du cliché lu juste avant pg_dump (`since`) —,
puis `DROP TABLE`. Un INSERT, un UPDATE ou un DELETE fait depuis l'export
fait donc échouer la transaction, et rien n'est supprimé ; une écriture
validée entre ce cliché et celui de pg_dump le fait aussi, par prudence.
L'échec porte une marque à nous (`MARQUE_CHANGEE`), lisible quelle que
soit la langue des messages du serveur. Les noms passent par les
variables de psql (`:"table"`) ou par `format('%I')`, jamais par le texte
du SQL. Un export qui échoue ne supprime rien ; une suppression qui
échoue garde l'export. La commande de restauration s'affiche à la fin,
avec les variables PostgreSQL de la configuration, mot de passe masqué.

PostgreSQL et les comptes
-------------------------
psql et pg_dump tournent sous le compte de l'unité, avec la connexion de
sa configuration Odoo, comme dans `odoo_backup.py` : directement si c'est
le compte courant, par `runuser -u COMPTE --` sous root. Un autre compte
est refusé (code 2), même pour la liste : la lecture demande de se
connecter à la base. Les lectures passent en transaction en lecture
seule.

Le verrou
---------
`--drop` sans `--dry-run` prend le verrou de la base,
`erplibre-db-<base>`, le même qu'`update_module` et `odoo_backup` : une
suppression ne court jamais pendant une mise à jour ni une sauvegarde. Le
verrou se prend APRÈS l'accord tapé au terminal, pour qu'une question
laissée ouverte ne bloque pas une sauvegarde planifiée ; le classement se
relit alors sous le verrou, et une table qui n'est plus supprimable est
refusée (code 3).

Le profil
---------
`--export-dir`, `--timeout`, `--verbose` et `db` du groupe `instance` se
lisent du groupe `orphan_tables` du profil de l'instance
(`lib_ops/profil.py`). `--drop`, `--yes` et `--dry-run` n'en viennent
jamais.

Codes de sortie : 0 réussi, ou rien supprimé faute d'accord ; 1 échec de
l'export ou de la suppression ; 2 refusé avant de commencer (usage,
détection, compte, base illisible, pas de terminal sans `--yes`) ; 3
table refusée (absente, non orpheline, espace de noms de `base`,
référencée) : sudo n'y change rien ; 75 verrou pris ; 130 interrompu.

Bibliothèque standard seulement, sans syntaxe postérieure à Python 3.7 :
le programme se lance aussi par le python3 d'un serveur de production.
"""

from __future__ import annotations

import argparse
import datetime
import gzip
import os
import re
import stat
import sys
import types

sys.path.append(os.path.normpath(os.path.join(os.path.dirname(__file__), "..", "..")))

from script.analyse import analyse_schema_size  # noqa: E402
from script.database import odoo_backup  # noqa: E402
from script.lib_ops import (  # noqa: E402
    profil,
    report,
    service,
    systemd,
)

try:
    from script.todo.todo_i18n import t
except Exception:  # pragma: no cover - repli si i18n indisponible

    def t(key: str) -> str:
        return key


RACINE = os.path.normpath(
    os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "..")
)

# Groupe du profil de production (voir lib_ops/profil.py).
GROUPE = "orphan_tables"

CODE_OK = 0
CODE_ECHEC = 1
CODE_REFUS = 2
# Une table refusée pour ce qu'elle est : sudo n'y change rien.
CODE_REFUS_TABLE = 3
CODE_VERROU = 75
CODE_INTERROMPU = 130

EXPORT_PAR_DEFAUT = "/var/backups/erplibre-tables"
DELAI_EXPORT = 3600
DELAI_SUPPRESSION = 600
MODE_FICHIER = 0o600
MODE_DOSSIER = 0o700

# Un nom de table admis : celui que pg_dump et psql reçoivent sans
# ambiguïté, 63 octets au plus comme tout identifiant PostgreSQL.
RE_TABLE = re.compile(r"[a-z_][a-z0-9_]{0,62}")

# Les espaces de noms des modèles du module `base` (ir.*, res.*, base.*) :
# une table qui y tombe n'est jamais supprimée, orpheline ou non.
PREFIXES_NOYAU = ("ir_", "res_", "base_")

# Ce qu'il faut à la base pour que le classement ait un sens.
REQUETE_ODOO = (
    "SELECT json_build_object('odoo',"
    " to_regclass('public.ir_model') IS NOT NULL"
    " AND to_regclass('public.ir_model_relation') IS NOT NULL"
    " AND to_regclass('public.ir_model_fields') IS NOT NULL"
    " AND to_regclass('public.ir_model_constraint') IS NOT NULL)"
)

# Tout ce que le classement lit, en une requête et un objet JSON :
# `tables` (nom, poids, lignes estimées, la plus lourde d'abord), `models`,
# `relations` (ir_model_relation), `m2m_fields` (relation_table
# d'ir_model_fields), `constraints` (tables qui portent une contrainte
# d'ir_model_constraint) et `references` (clés étrangères vers une table
# de `public` : table visée, table qui la vise, préfixée de son schéma
# hors de `public`), plus `since`, le `xmin` du cliché de la lecture :
# toute transaction d'identifiant inférieur est terminée, et ses lignes
# sont dans un pg_dump lancé ensuite. Aucun nom n'y est interpolé.
REQUETE_SCHEMA = (
    "SELECT json_build_object("
    "'since', txid_snapshot_xmin(txid_current_snapshot()),"
    "'tables', (SELECT json_agg(json_build_object('name', c.relname,"
    " 'total_bytes', pg_total_relation_size(c.oid),"
    " 'est_rows', c.reltuples::bigint)"
    " ORDER BY pg_total_relation_size(c.oid) DESC, c.relname)"
    " FROM pg_class c JOIN pg_namespace n ON n.oid = c.relnamespace"
    " WHERE n.nspname = 'public' AND c.relkind IN ('r', 'p')),"
    "'models', (SELECT json_agg(model ORDER BY model) FROM ir_model),"
    "'relations', (SELECT json_agg(DISTINCT name) FROM ir_model_relation"
    " WHERE name IS NOT NULL),"
    "'m2m_fields', (SELECT json_agg(DISTINCT relation_table)"
    " FROM ir_model_fields WHERE relation_table IS NOT NULL),"
    "'constraints', (SELECT json_agg(DISTINCT c.relname)"
    " FROM pg_constraint k JOIN pg_class c ON c.oid = k.conrelid"
    " JOIN pg_namespace n ON n.oid = c.relnamespace"
    " JOIN ir_model_constraint m ON m.name = k.conname"
    " WHERE n.nspname = 'public'),"
    "'references', (SELECT json_agg(json_build_object('table', ct.relname,"
    " 'by', CASE WHEN ns.nspname = 'public' THEN cs.relname"
    " ELSE ns.nspname || '.' || cs.relname END))"
    " FROM pg_constraint k JOIN pg_class ct ON ct.oid = k.confrelid"
    " JOIN pg_namespace nt ON nt.oid = ct.relnamespace"
    " JOIN pg_class cs ON cs.oid = k.conrelid"
    " JOIN pg_namespace ns ON ns.oid = cs.relnamespace"
    " WHERE k.contype = 'f' AND nt.nspname = 'public'"
    " AND k.conrelid <> k.confrelid))"
)

# L'erreur que lève le contrôle de SCRIPT_SUPPRESSION : un texte à nous,
# que le serveur ne traduit pas.
MARQUE_CHANGEE = "erplibre-orphan-table-changed"

# La suppression, lue par psql sur son entrée avec les variables `table`,
# `rows` (lignes de l'export) et `since` (`since` de REQUETE_SCHEMA, lu
# avant pg_dump). psql ne substitue pas ses variables entre `$$` : le bloc
# DO les relit par `current_setting`, posées pour la seule transaction.
# Une ligne plus récente que `since` a `age(xmin)` au plus égal à l'écart
# entre la transaction courante et `since` ; une ligne gelée a un âge
# maximal. Le contrôle lève MARQUE_CHANGEE ; ON_ERROR_STOP arrête psql
# avant le DROP, et la transaction non validée est annulée.
SCRIPT_SUPPRESSION = (
    "BEGIN;\n"
    "SET LOCAL lock_timeout = '10s';\n"
    'LOCK TABLE public.:"table" IN ACCESS EXCLUSIVE MODE;\n'
    "SELECT set_config('erplibre.orphan_table', :'table', true),"
    " set_config('erplibre.orphan_rows', :'rows', true),"
    " set_config('erplibre.orphan_since', :'since', true);\n"
    "DO $$\n"
    "DECLARE\n"
    "    lignes bigint;\n"
    "    recentes bigint;\n"
    "BEGIN\n"
    "    EXECUTE format(\n"
    "        'SELECT count(*), count(*) FILTER (WHERE age(xmin) <= $1)'\n"
    "        ' FROM public.%I',\n"
    "        current_setting('erplibre.orphan_table')\n"
    "    )\n"
    "    INTO lignes, recentes\n"
    "    USING txid_current()\n"
    "        - current_setting('erplibre.orphan_since')::bigint;\n"
    "    IF lignes <> current_setting('erplibre.orphan_rows')::bigint\n"
    "            OR recentes > 0 THEN\n"
    f"        RAISE EXCEPTION '{MARQUE_CHANGEE}';\n"
    "    END IF;\n"
    "END\n"
    "$$;\n"
    'DROP TABLE public.:"table";\n'
    "COMMIT;\n"
)

# La dernière ligne qu'écrit un pg_dump complet.
FIN_DUMP = "-- PostgreSQL database dump complete"

Refus = service.Refus
Interruption = service.Interruption
N_ = service.N_


class RefusTable(Refus):
    """La table visée ne se supprime pas : code CODE_REFUS_TABLE."""


class Systeme(odoo_backup.Systeme):
    """Les effets de bord : systemctl (`lanceur`), psql (`requete`,
    `alimenter`), pg_dump (`flux`), le terminal (`interactif`, `saisir`).
    Un test en dérive une classe."""

    def __init__(self, verbeux=False, interactif=None, dossier_verrou=None):
        super().__init__(verbeux=verbeux, dossier_verrou=dossier_verrou)
        self.interactif = (
            sys.stdin.isatty() and sys.stdout.isatty()
            if interactif is None
            else interactif
        )

    def saisir(self, question):
        """La réponse tapée, sans espaces autour ; "" sur la fin de
        l'entrée ou sur Ctrl-C."""
        try:
            return input(question).strip()
        except (EOFError, KeyboardInterrupt):
            return ""


def nom_table_valide(nom):
    return bool(nom) and RE_TABLE.fullmatch(nom) is not None


def detecter(args, systeme):
    """La Cible de l'instance (voir `odoo_backup.preparer_cible`). Lève
    Refus sur ce qui manque."""
    plan = types.SimpleNamespace()
    props = service.detecter_unite(
        args.service,
        systeme,
        RACINE,
        plan,
        devinee=getattr(getattr(args, "profil", None), "unite_devinee", None),
    )
    service.detecter_compte_et_dossier(args.user, systeme, plan, props)
    config = service.detecter_config(args.odoo_conf, plan)
    service.detecter_base(args.db, plan, config)
    return odoo_backup.preparer_cible(plan, config, None, None, systeme)


def lire_schema(cible, systeme):
    """Le JSON de REQUETE_SCHEMA, en lecture seule. Refus quand la base
    n'est pas une base Odoo ; odoo_backup.ErreurPg quand psql échoue."""
    odoo = odoo_backup.interroger(cible, systeme, sql=REQUETE_ODOO)
    if not odoo.get("odoo"):
        raise Refus(N_("{database} is not an Odoo database."), database=cible.base)
    return odoo_backup.interroger(cible, systeme, sql=REQUETE_SCHEMA)


def classer(schema):
    """{table: info} pour chaque table de `schema` (le JSON de
    REQUETE_SCHEMA), dans son ordre, la plus lourde d'abord.

    `info` porte `name`, `total_bytes`, `est_rows`, `origin` (celle
    d'`analyse_schema_size.table_origin`, puis « m2m_field » ou
    « constraint » pour une orpheline réclamée autrement), `model`,
    `referenced_by` (tables qui la visent par une clé étrangère) et, pour
    une orpheline, `verdict` : « droppable », « core » (espace de noms de
    `base`), « referenced » (visée par une table non orpheline ou d'un
    autre schéma) ou « referenced_orphan » (visée par des orphelines
    seulement)."""
    lignes = schema.get("tables") or []
    noms = {ligne["name"] for ligne in lignes}
    proprietaires, _sans_table = analyse_schema_size.table_owners(
        schema.get("models") or [], noms
    )
    relations = set(schema.get("relations") or [])
    champs_m2m = set(schema.get("m2m_fields") or [])
    contraintes = set(schema.get("constraints") or [])
    visees = {}
    for reference in schema.get("references") or []:
        visees.setdefault(reference["table"], set()).add(reference["by"])
    tables = {}
    for ligne in lignes:
        nom = ligne["name"]
        origine = analyse_schema_size.table_origin(nom, proprietaires, relations)
        if origine == "orphan" and nom in champs_m2m:
            origine = "m2m_field"
        elif origine == "orphan" and nom in contraintes:
            origine = "constraint"
        tables[nom] = {
            "name": nom,
            "total_bytes": ligne.get("total_bytes"),
            "est_rows": ligne.get("est_rows"),
            "origin": origine,
            "model": proprietaires.get(nom),
            "referenced_by": sorted(visees.get(nom, ())),
            "verdict": None,
        }
    for info in tables.values():
        if info["origin"] != "orphan":
            continue
        autres = [
            nom
            for nom in info["referenced_by"]
            if tables.get(nom, {}).get("origin") != "orphan"
        ]
        if info["name"].startswith(PREFIXES_NOYAU):
            info["verdict"] = "core"
        elif autres:
            info["verdict"] = "referenced"
        elif info["referenced_by"]:
            info["verdict"] = "referenced_orphan"
        else:
            info["verdict"] = "droppable"
    return tables


def orphelines(tables):
    return [info for info in tables.values() if info["origin"] == "orphan"]


def lignes_estimees(valeur):
    """Les lignes estimées, ou « ? » quand la table n'a jamais été
    analysée (`reltuples` à -1, ou absent)."""
    return analyse_schema_size.fmt_rows(valeur)


def texte_verdict(info):
    verdict = info["verdict"]
    if verdict == "droppable":
        return t("can be exported then dropped")
    if verdict == "core":
        return t("namespace of the base module: never dropped")
    autres = ", ".join(info["referenced_by"])
    if verdict == "referenced":
        return t("referenced by {tables}: never dropped").format(tables=autres)
    return t("referenced by the orphan table(s) {tables}: drop them first").format(
        tables=autres
    )


def refus_de(tables, table, base):
    """Le RefusTable qui interdit de supprimer `table`, ou None."""
    info = tables.get(table)
    if info is None:
        return RefusTable(
            N_("{table} is not a table of the public schema of {database}."),
            table=table,
            database=base,
        )
    origine = info["origin"]
    if origine == "model":
        return RefusTable(
            N_("{table} is the table of the installed model {model}."),
            table=table,
            model=info["model"],
        )
    if origine in ("m2m", "m2m_field"):
        return RefusTable(N_("{table} is a many2many table of Odoo."), table=table)
    if origine == "system":
        return RefusTable(N_("{table} belongs to a PostgreSQL extension."), table=table)
    if origine == "constraint":
        return RefusTable(
            N_("{table} carries a constraint registered by Odoo."),
            table=table,
        )
    if info["verdict"] == "core":
        return RefusTable(
            N_(
                "{table} is in the namespace of the base module (ir_, res_,"
                " base_): never dropped."
            ),
            table=table,
        )
    if info["verdict"] == "referenced":
        return RefusTable(
            N_("{table} is referenced by {tables}: never dropped."),
            table=table,
            tables=", ".join(info["referenced_by"]),
        )
    if info["verdict"] == "referenced_orphan":
        return RefusTable(
            N_(
                "{table} is referenced by the orphan table(s) {tables}: drop"
                " them first."
            ),
            table=table,
            tables=", ".join(info["referenced_by"]),
        )
    return None


# --- Commandes ----------------------------------------------------------------


def argv_export(cible, table):
    return odoo_backup.argv_pg(
        cible,
        "pg_dump",
        "--no-owner",
        "--no-privileges",
        "--table",
        f'public."{table}"',
        cible.base,
    )


def argv_suppression(cible, table, lignes, depuis):
    return odoo_backup.argv_pg(
        cible,
        "psql",
        "-X",
        "-w",
        "-q",
        "-v",
        "ON_ERROR_STOP=1",
        "-v",
        f"table={table}",
        "-v",
        f"rows={int(lignes)}",
        "-v",
        f"since={int(depuis)}",
        "-d",
        cible.base,
    )


def commande_restauration(cible, chemin):
    """La commande qui recharge l'export dans la base, telle qu'à taper :
    psql précédé des variables PostgreSQL de la configuration (hôte, port,
    rôle, mot de passe masqué), les mêmes que pour l'export et le DROP."""
    return "{} | {}".format(
        service.joindre(["gzip", "-dc", chemin]),
        odoo_backup.decrire(
            odoo_backup.argv_pg(
                cible, "psql", "-X", "-v", "ON_ERROR_STOP=1", "-d", cible.base
            ),
            odoo_backup.variables_pg(cible),
        ),
    )


def horodatage_nom(epoque):
    """`epoque` en heure locale, sous la forme des noms d'archives."""
    return datetime.datetime.fromtimestamp(epoque).strftime("%Y-%m-%d_%Hh%Mm%Ss")


def nom_export(base, table, epoque):
    return f"{base}_{table}_{horodatage_nom(epoque)}.sql.gz"


# --- Export -------------------------------------------------------------------


def ouvrir_dossier(dossier, euid):
    """Un descripteur sur `dossier`, créé 0700 au besoin, sans suivre de
    lien. Refus quand il appartient à un autre compte que `euid` : celui
    qui le possède pourrait y remplacer un nom pendant l'export."""
    if not os.path.lexists(dossier):
        try:
            os.makedirs(dossier, MODE_DOSSIER)
        except OSError as err:
            raise Refus(N_("Cannot create {path}: {error}"), path=dossier, error=err)
    try:
        fd = os.open(dossier, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    except OSError as err:
        raise Refus(N_("Cannot open {path}: {error}"), path=dossier, error=err)
    info = os.fstat(fd)
    if info.st_uid != euid:
        os.close(fd)
        raise Refus(N_("{path} belongs to another account: refused."), path=dossier)
    if stat.S_IMODE(info.st_mode) & 0o077:
        os.fchmod(fd, MODE_DOSSIER)
    return fd


def verifier_export(source, table):
    """Le nombre de lignes de l'export `source` (gzip d'un pg_dump texte
    de `table` : un chemin, ou un fichier binaire ouvert, laissé ouvert),
    ou Refus quand il est illisible, incomplet ou ne porte pas la table :
    gzip intact, `CREATE TABLE` et `COPY` de la table, marque de fin de
    pg_dump."""
    motif = r'(?:public\.)?"?{}"?'.format(re.escape(table))
    creation = re.compile(r"CREATE TABLE " + motif + r" \(")
    copie = re.compile(r"COPY " + motif + r" .*FROM stdin;$")
    cree = fin = False
    lignes = None
    try:
        with gzip.open(source, "rt", encoding="utf-8", errors="replace") as f:
            dans_copie = False
            for ligne in f:
                ligne = ligne.rstrip("\n")
                if dans_copie:
                    if ligne == "\\.":
                        dans_copie = False
                    else:
                        lignes += 1
                    continue
                if creation.match(ligne):
                    cree = True
                elif copie.match(ligne) and lignes is None:
                    dans_copie = True
                    lignes = 0
                elif ligne.startswith(FIN_DUMP):
                    fin = True
    except (OSError, EOFError, ValueError) as err:
        raise Refus(N_("Unreadable export: {error}"), error=err)
    if not cree or lignes is None or not fin:
        raise Refus(N_("Incomplete export: no CREATE TABLE, COPY or end of dump."))
    return lignes


def exporter(cible, systeme, rapport, table, dossier, nom, delai):
    """Écrit l'export de `table` sous `<dossier>/<nom>.partial`, le relit,
    puis le renomme : (chemin, lignes). Écriture, relecture et renommage
    passent par le descripteur du dossier : un nom remplacé dans le
    chemin entre-temps n'est jamais lu. Lève Refus quand l'export échoue,
    OSError quand le disque refuse ; le fichier provisoire est alors
    retiré."""
    fd_dossier = ouvrir_dossier(dossier, systeme.euid())
    provisoire = nom + ".partial"
    chemin = os.path.join(dossier, nom)
    try:
        fd = os.open(
            provisoire,
            os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW,
            MODE_FICHIER,
            dir_fd=fd_dossier,
        )
        try:
            os.fchmod(fd, MODE_FICHIER)
            with os.fdopen(fd, "wb") as brut:
                fd = None
                with gzip.GzipFile(
                    filename="", mode="wb", fileobj=brut, mtime=0
                ) as archive:
                    code, erreurs, tue = systeme.flux(
                        argv_export(cible, table),
                        odoo_backup.env_pg(cible),
                        archive.write,
                        delai,
                    )
                brut.flush()
                os.fsync(brut.fileno())
        finally:
            if fd is not None:
                os.close(fd)
        if tue:
            raise Refus(N_("pg_dump exceeded {seconds} s."), seconds=delai)
        if code != 0:
            raise Refus(
                N_("pg_dump failed: {error}"),
                error=erreurs.strip()[: odoo_backup.EXTRAIT] or f"code {code}",
            )
        with os.fdopen(
            os.open(provisoire, os.O_RDONLY | os.O_NOFOLLOW, dir_fd=fd_dossier),
            "rb",
        ) as relu:
            taille = os.fstat(relu.fileno()).st_size
            lignes = verifier_export(relu, table)
        os.rename(provisoire, nom, src_dir_fd=fd_dossier, dst_dir_fd=fd_dossier)
        os.fsync(fd_dossier)
    except BaseException:
        try:
            os.unlink(provisoire, dir_fd=fd_dossier)
        except OSError:
            pass
        raise
    finally:
        os.close(fd_dossier)
    rapport.ok(
        t("Export verified: {path} ({size}, {rows} row(s)).").format(
            path=chemin,
            size=odoo_backup.humain(taille),
            rows=lignes,
        )
    )
    return chemin, lignes


def supprimer(cible, systeme, table, lignes, depuis):
    """La transaction de SCRIPT_SUPPRESSION : "" en cas de réussite, sinon
    le message à afficher."""
    code, erreurs, tue = systeme.alimenter(
        argv_suppression(cible, table, lignes, depuis),
        odoo_backup.env_pg(cible),
        [SCRIPT_SUPPRESSION.encode("utf-8")],
        DELAI_SUPPRESSION,
    )
    if code == 0 and not tue:
        return ""
    texte = " ".join(erreurs).strip()
    if MARQUE_CHANGEE in texte:
        return t("The table changed since the export: nothing was dropped.")
    return texte[: odoo_backup.EXTRAIT] or f"code {code}"


# --- Modes --------------------------------------------------------------------


def afficher_cible(cible, rapport, application=None):
    rapport.champ(t("Service"), cible.unite)
    rapport.champ(t("Account"), cible.utilisateur)
    rapport.champ(t("Odoo config"), cible.config_path)
    origine = profil.origine_affichee(application, "db", cible.origine_base, t)
    rapport.champ(t("Database"), f"{cible.base} ({origine})")
    if application is not None:
        profil.afficher(application, rapport, t)


def lister(tables, rapport, base):
    """La liste des orphelines : une ligne chacune, puis le total."""
    rapport.etape(t("Orphan tables of {database}").format(database=base))
    liste = orphelines(tables)
    if not liste:
        rapport.ok(t("No orphan table: every table belongs to Odoo."))
        return CODE_OK
    for info in liste:
        rapport.texte(
            "  {:<40} {:>10} {:>12}  {}".format(
                info["name"],
                odoo_backup.humain(info["total_bytes"]),
                lignes_estimees(info["est_rows"]),
                texte_verdict(info),
            )
        )
    total = sum(info["total_bytes"] or 0 for info in liste)
    rapport.texte(
        t("{count} orphan table(s), {size} in all.").format(
            count=len(liste), size=odoo_backup.humain(total)
        )
    )
    if any(info["verdict"] == "droppable" for info in liste):
        rapport.texte(t("Export then drop one: --drop TABLE (asks on the terminal)."))
    return CODE_OK


def planifier(cible, info, chemin, rapport):
    """Le plan de `--drop` : la table, l'export, les commandes."""
    rapport.champ(t("Table"), info["name"])
    rapport.champ(
        t("Size"),
        t("{size}, {rows} row(s) estimated").format(
            size=odoo_backup.humain(info["total_bytes"]),
            rows=lignes_estimees(info["est_rows"]),
        ),
    )
    rapport.champ(t("Export"), chemin)
    rapport.sim(
        odoo_backup.decrire(
            argv_export(cible, info["name"]),
            odoo_backup.variables_pg(cible),
        )
        + " | gzip → "
        + chemin
    )
    rapport.sim(
        t(
            "then, in one transaction: lock the table, check that no row was"
            " written since the export and that its row count matches it,"
            " DROP TABLE public.{table} (no CASCADE)"
        ).format(table=info["name"])
    )


def confirmer(args, systeme, rapport, table):
    """True quand la suppression est accordée : `--yes`, ou le nom de la
    table tapé au terminal. None sans terminal ni `--yes`."""
    if args.yes:
        return True
    if not systeme.interactif:
        return None
    reponse = systeme.saisir(
        t("Type the table name to export then drop it ({table}): ").format(table=table)
    )
    return reponse == table


def lire_supprimable(cible, systeme, rapport, table):
    """(schéma, tables, None) quand `table` se supprime ; sinon (None,
    None, code de sortie), le refus déjà affiché."""
    try:
        schema = lire_schema(cible, systeme)
    except Refus as err:
        rapport.erreur(err.message(t))
        return None, None, CODE_REFUS
    except odoo_backup.ErreurPg as err:
        rapport.erreur(t("Cannot read the database: {error}").format(error=err))
        return None, None, CODE_REFUS
    tables = classer(schema)
    refus = refus_de(tables, table, cible.base)
    if refus is not None:
        rapport.fail(refus.message(t))
        return None, None, CODE_REFUS_TABLE
    return schema, tables, None


def mode_suppression(cible, systeme, rapport, args):
    """Le plan, l'accord, puis, sous le verrou de la base, la relecture du
    classement, l'export et la suppression. L'accord se demande AVANT le
    verrou : une question laissée ouverte au terminal ne bloque ni
    `odoo_backup` ni `update_module`."""
    table = args.drop
    _schema, tables, code = lire_supprimable(cible, systeme, rapport, table)
    if code is not None:
        return code
    dossier = os.path.join(os.path.abspath(args.export_dir), cible.base)
    nom = nom_export(cible.base, table, systeme.maintenant())
    chemin = os.path.join(dossier, nom)
    rapport.etape(t("Export then drop {table}").format(table=table))
    planifier(cible, tables[table], chemin, rapport)
    if args.dry_run:
        rapport.ok(t("Simulation finished: nothing was exported or dropped."))
        return CODE_OK
    accord = confirmer(args, systeme, rapport, table)
    if accord is None:
        rapport.erreur(t("Not dropped: confirm on a terminal, or give --yes."))
        return CODE_REFUS
    if not accord:
        rapport.texte(t("Nothing was dropped."))
        return CODE_OK
    verrou, code = odoo_backup._prendre_verrou(systeme, rapport, cible.base)
    if verrou is None:
        return code
    try:
        schema, _tables, code = lire_supprimable(cible, systeme, rapport, table)
        if code is not None:
            return code
        depuis = schema.get("since")
        if depuis is None:
            rapport.erreur(t("Cannot read the database: {error}").format(error="since"))
            return CODE_REFUS
        try:
            chemin, lignes = exporter(
                cible, systeme, rapport, table, dossier, nom, args.timeout
            )
        except Refus as err:
            rapport.fail(err.message(t))
            rapport.texte(t("Nothing was dropped."))
            return CODE_ECHEC
        except OSError as err:
            rapport.fail(t("Export failed: {error}").format(error=err))
            rapport.texte(t("Nothing was dropped."))
            return CODE_ECHEC
        erreur = supprimer(cible, systeme, table, lignes, depuis)
        if erreur:
            rapport.fail(t("DROP failed: {error}").format(error=erreur))
            rapport.texte(t("The export is kept: {path}").format(path=chemin))
            return CODE_ECHEC
        rapport.ok(
            t("Dropped {table} from {database}.").format(
                table=table, database=cible.base
            )
        )
        rapport.texte(t("To restore it:"))
        rapport.texte("  " + commande_restauration(cible, chemin))
        if odoo_backup.variables_pg(cible).get("PGPASSWORD"):
            rapport.texte(
                "  "
                + t("PGPASSWORD=*** stands for db_password of {path}.").format(
                    path=cible.config_path
                )
            )
        return CODE_OK
    finally:
        verrou.relacher()


def mode_liste(cible, systeme, rapport):
    try:
        tables = classer(lire_schema(cible, systeme))
    except Refus as err:
        rapport.erreur(err.message(t))
        return CODE_REFUS
    except odoo_backup.ErreurPg as err:
        rapport.erreur(t("Cannot read the database: {error}").format(error=err))
        return CODE_REFUS
    return lister(tables, rapport, cible.base)


# --- Ligne de commande --------------------------------------------------------


def construire_parseur():
    """Le parser de l'outil, sans analyse ni effet de bord ; les aides
    sont traduites dans la langue courante. Les méta-options du profil
    s'ajoutent dans `analyser`."""
    types_ = service.types_argparse(t)

    def table(valeur):
        if not nom_table_valide(valeur):
            raise argparse.ArgumentTypeError(
                t("invalid table name: {name}").format(name=valeur)
            )
        return valeur

    parser = argparse.ArgumentParser(
        description=t(
            "Orphan tables of an Odoo database run by systemd: list the"
            " tables no installed model owns, export one then drop it."
        )
    )
    parser.add_argument(
        "--drop",
        type=table,
        metavar="TABLE",
        help=t(
            "Export this orphan table, verify the export, then drop it;"
            " asks to type its name on the terminal."
        ),
    )
    parser.add_argument(
        "--yes",
        action="store_true",
        help=t("Drop without asking on the terminal (with --drop)."),
    )
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help=t("Show the plan of --drop; export and drop nothing."),
    )
    parser.add_argument(
        "--service",
        type=types_.unite,
        help=t(
            "systemd unit; default: the unit whose WorkingDirectory is this"
            " checkout, else the only active one."
        ),
    )
    parser.add_argument(
        "--db",
        type=types_.base,
        help=t("Database; default: -d of the unit, else db_name."),
    )
    parser.add_argument(
        "--odoo-conf",
        help=t("Odoo configuration file; default: the one the unit reads."),
    )
    parser.add_argument(
        "--user",
        type=types_.utilisateur,
        help=t("Account running PostgreSQL tools; default: User= of the unit."),
    )
    parser.add_argument(
        "--export-dir",
        default=EXPORT_PAR_DEFAUT,
        help=t(
            "Directory of the exports, one subdirectory per database; default: {path}."
        ).format(path=EXPORT_PAR_DEFAUT),
    )
    parser.add_argument(
        "--timeout",
        type=types_.secondes,
        default=DELAI_EXPORT,
        help=t("Maximum seconds for pg_dump; default: {value}.").format(
            value=DELAI_EXPORT
        ),
    )
    parser.add_argument(
        "-v",
        "--verbose",
        action="store_true",
        help=t("Show each system command on stderr."),
    )
    return parser


def valider(parser, args):
    """Les contrôles d'après analyse ; un refus sort par `parser.error`,
    code 2."""
    if args.yes and not args.drop:
        parser.error(t("--yes is only used with --drop."))


def analyser(argv=None, lanceur=None):
    """`argv` analysé avec le profil de l'instance, puis validé ;
    `args.profil` porte l'`Application`."""
    parser = construire_parseur()
    args, _application = profil.analyser(
        parser,
        argv,
        GROUPE,
        t,
        RACINE,
        lanceur=lanceur,
        utilise_service=profil.outil(GROUPE).avec_service,
    )
    valider(parser, args)
    return args


def main(argv=None, systeme=None, rapport=None):
    args = analyser(argv, lanceur=systeme.lanceur if systeme else systemd.lancer)
    systeme = systeme or Systeme(verbeux=args.verbose)
    rapport = rapport or report.Rapport()
    rapport.texte(
        "{} — {}".format(
            t("Orphan tables"),
            odoo_backup.horodatage(systeme.maintenant()),
        )
    )
    try:
        cible = detecter(args, systeme)
    except Refus as err:
        rapport.erreur(err.message(t))
        return CODE_REFUS
    except KeyboardInterrupt:
        return CODE_INTERROMPU
    afficher_cible(cible, rapport, args.profil)
    if not cible.interrogeable:
        rapport.erreur(
            t(
                "Run as root (sudo) or as {user}: the tables are read by"
                " connecting to the database."
            ).format(user=cible.utilisateur)
        )
        return CODE_REFUS
    restaurer_signaux = odoo_backup._proteger_signaux()
    try:
        if args.drop:
            return mode_suppression(cible, systeme, rapport, args)
        return mode_liste(cible, systeme, rapport)
    except (KeyboardInterrupt, Interruption):
        rapport.fail(t("Interrupted."))
        return CODE_INTERROMPU
    finally:
        restaurer_signaux()


if __name__ == "__main__":
    sys.exit(main())
