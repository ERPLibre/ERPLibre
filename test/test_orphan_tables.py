#!/usr/bin/env python3
# © 2026 TechnoLibre (http://www.technolibre.ca)
# License AGPL-3.0 or later (http://www.gnu.org/licenses/agpl)

"""script/database/orphan_tables.py : liste, export puis suppression.

Aucun PostgreSQL réel : un faux `psql` et un faux `pg_dump`, deux scripts
Python posés dans un dossier temporaire que la configuration Odoo nomme
par `pg_path`, sont lancés par les VRAIES méthodes `requete`, `flux` et
`alimenter` de l'outil. Le faux psql répond aux deux requêtes de lecture
par un schéma tiré d'un fichier JSON, et tient la transaction de
suppression comme PostgreSQL : le `DROP` n'a lieu que si le script lu
porte le contrôle (`MARQUE_CHANGEE`) et que le nombre de lignes annoncé
est celui de la table, sans écriture depuis l'export (`FAUX_ECRITE`). Le
contrôle ne vaut que sous ON_ERROR_STOP : sans lui, psql continue, la
transaction annulée se termine en code 0 et rien n'est supprimé, comme le
ferait le vrai psql. Le refus s'écrit en français : la marque se
reconnaît quelle que soit la langue du serveur. Chaque appel est noté
dans un journal (argv, entrée, PGOPTIONS). Seul systemctl est simulé
(`FauxSysteme.lanceur`). Ce qui demande un vrai serveur va dans
`long_test/`.

Données inventées : unité `odoo-exemple.service`, compte `exemple`, base
`exemple_db`, tables `x_*`. Les messages attendus passent par `t()` : le
module tourne en français, et rien ne compare une phrase anglaise brute.
"""

import contextlib
import gzip
import io
import json
import os
import stat
import sys
import tempfile
import unittest
from unittest import mock

sys.path.append(os.path.normpath(os.path.join(os.path.dirname(__file__), "..")))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from profil_isole import a_defaire, profil_isole, tearDownModule  # noqa: E402,F401

from script.database import orphan_tables as ot  # noqa: E402
from script.lib_ops import lock, report  # noqa: E402
from script.todo import todo_i18n  # noqa: E402

t = ot.t
SERVICE = "odoo-exemple.service"
COMPTE = "exemple"
BASE = "exemple_db"
SECRET = "secret-exemple-7f3a"

# `since` : le `xmin` du cliché de la lecture, transmis au DROP.
DEPUIS = 4242

SCHEMA = {
    "since": DEPUIS,
    "tables": [
        {"name": "x_ancien_rapport", "total_bytes": 5242880, "est_rows": 3},
        {"name": "res_partner", "total_bytes": 4194304, "est_rows": 40},
        {"name": "x_ancienne_ligne", "total_bytes": 2048, "est_rows": 2},
        {"name": "x_ancien_entete", "total_bytes": 1024, "est_rows": 1},
        {"name": "x_vieille_config", "total_bytes": 1024, "est_rows": 1},
        {"name": "res_vieux_reglage", "total_bytes": 1024, "est_rows": 1},
        {"name": "x_relation_champ", "total_bytes": 1024, "est_rows": 1},
        {"name": "x_table_contrainte", "total_bytes": 1024, "est_rows": 1},
        {"name": "x_jamais_analysee", "total_bytes": 512, "est_rows": -1},
        {"name": "ir_act_window", "total_bytes": 512, "est_rows": 9},
        {"name": "res_partner_categ_rel", "total_bytes": 512, "est_rows": 1},
        {"name": "spatial_ref_sys", "total_bytes": 512, "est_rows": 0},
    ],
    "models": ["ir.actions.act_window", "res.partner", "x.abstrait"],
    "relations": ["res_partner_categ_rel"],
    "m2m_fields": ["x_relation_champ"],
    "constraints": ["x_table_contrainte", "res_partner"],
    "references": [
        {"table": "x_ancien_entete", "by": "x_ancienne_ligne"},
        {"table": "x_vieille_config", "by": "res_partner"},
    ],
}

# Les lignes de x_ancien_rapport dans le faux serveur et dans son dump.
LIGNES = ["1\tun", "2\tdeux", "3\ttrois"]


def dump(table, lignes=LIGNES, fin=True):
    texte = (
        "--\n-- PostgreSQL database dump\n--\n"
        f"CREATE TABLE public.{table} (\n    id integer,\n    nom text\n);\n"
        f"COPY public.{table} (id, nom) FROM stdin;\n"
        + "".join(ligne + "\n" for ligne in lignes)
        + "\\.\n\n"
    )
    if fin:
        texte += "--\n-- PostgreSQL database dump complete\n--\n"
    return texte


FAUX_PSQL = r"""#!{python}
import json, os, sys
journal = os.environ["FAUX_JOURNAL"]
argv = sys.argv[1:]
variables = dict(
    argv[i + 1].split("=", 1) for i, a in enumerate(argv) if a == "-v"
)
entree = "" if "-c" in argv else sys.stdin.read()
with open(journal, "a") as f:
    f.write(json.dumps({{"outil": "psql", "argv": argv, "entree": entree,
        "pgoptions": os.environ.get("PGOPTIONS", "")}}) + "\n")
if "-c" in argv:
    sql = argv[argv.index("-c") + 1]
    if "'odoo'" in sql:
        print(json.dumps({{"odoo": os.environ.get("FAUX_ODOO", "1") == "1"}}))
    elif "'tables'" in sql:
        print(open(os.environ["FAUX_SCHEMA"]).read().strip())
    else:
        sys.exit(9)
    sys.exit(0)
if os.environ.get("FAUX_DROP") == "refus":
    sys.stderr.write("ERROR:  cannot drop table because other objects"
        " depend on it\n")
    sys.exit(3)
verrou = entree.find('LOCK TABLE public.:"table" IN ACCESS EXCLUSIVE MODE;')
controle = entree.find("RAISE EXCEPTION '{marque}'")
drop = entree.find('DROP TABLE public.:"table";')
garde = (
    0 <= verrou < controle < drop
    and "count(*)" in entree
    and "age(xmin)" in entree
    and ":'since'" in entree
    and variables.get("since") == "{depuis}"
)
change = (
    variables.get("rows") != os.environ["FAUX_LIGNES"]
    or os.environ.get("FAUX_ECRITE") == "1"
)
if garde and change:
    sys.stderr.write("ERREUR:  {marque}\n")
    sys.stderr.write("CONTEXTE : fonction PL/pgSQL inline_code_block\n")
    sys.exit(3 if variables.get("ON_ERROR_STOP") == "1" else 0)
open(os.environ["FAUX_SUPPRIMEE"], "w").write(variables["table"])
"""

FAUX_PG_DUMP = r"""#!{python}
import json, os, sys
with open(os.environ["FAUX_JOURNAL"], "a") as f:
    f.write(json.dumps({{"outil": "pg_dump", "argv": sys.argv[1:]}}) + "\n")
sys.stdout.write(open(os.environ["FAUX_DUMP"]).read())
sys.exit(int(os.environ.get("FAUX_DUMP_CODE", "0")))
"""


def setUpModule():
    profil_isole()
    ancienne = todo_i18n._current_lang
    todo_i18n._current_lang = "fr"
    a_defaire(setattr, todo_i18n, "_current_lang", ancienne)


class FauxSysteme(ot.Systeme):
    """systemctl simulé ; psql et pg_dump sont les faux du dossier
    `pg_path`, lancés par les vraies méthodes."""

    def __init__(self, bac, verrous):
        super().__init__(interactif=False, dossier_verrou=verrous)
        self.bac = bac
        self.courant = COMPTE
        self.reponses = []
        self.reponse = ""
        self.proprietes = {
            "LoadState": "loaded",
            "ActiveState": "active",
            "User": COMPTE,
            "WorkingDirectory": os.path.join(bac, "odoo"),
            "ExecStart": (
                "{ path=/bin/bash ; argv[]=/bin/bash "
                + os.path.join(bac, "odoo", "run.sh")
                + f" -d {BASE} ; ignore_errors=no }}"
            ),
            "Environment": "",
        }

    def lanceur(self, argv, timeout=60):
        if argv[:2] == ["systemctl", "show"] and argv[-1] == SERVICE:
            noms = [argv[i + 1] for i, a in enumerate(argv) if a == "-p"]
            return 0, "".join(f"{n}={self.proprietes.get(n, '')}\n" for n in noms)
        return 0, "LoadState=not-found\n"

    def utilisateur_courant(self):
        return self.courant

    def home(self, utilisateur):
        return os.path.join(self.bac, "home")

    def maintenant(self):
        return 1930000000.0

    def saisir(self, question):
        self.reponses.append(question)
        return self.reponse


class Base(unittest.TestCase):
    def setUp(self):
        d = tempfile.TemporaryDirectory()
        self.addCleanup(d.cleanup)
        self.bac = os.path.realpath(d.name)
        wd = os.path.join(self.bac, "odoo")
        bin_ = os.path.join(self.bac, "bin")
        self.verrous = os.path.join(self.bac, "verrous")
        for dossier in (
            wd,
            bin_,
            self.verrous,
            os.path.join(self.bac, "home"),
        ):
            os.makedirs(dossier)
        with open(os.path.join(wd, "run.sh"), "w") as f:
            f.write("#!/bin/bash\n")
        self.config = os.path.join(wd, "config.conf")
        with open(self.config, "w") as f:
            f.write(f"[options]\npg_path = {bin_}\ndb_password = {SECRET}\n")
        for nom, source in (("psql", FAUX_PSQL), ("pg_dump", FAUX_PG_DUMP)):
            chemin = os.path.join(bin_, nom)
            with open(chemin, "w") as f:
                f.write(
                    source.format(
                        python=sys.executable,
                        marque=ot.MARQUE_CHANGEE,
                        depuis=DEPUIS,
                    )
                )
            os.chmod(chemin, 0o755)
        self.journal = os.path.join(self.bac, "journal.jsonl")
        self.supprimee = os.path.join(self.bac, "supprimee")
        schema = os.path.join(self.bac, "schema.json")
        with open(schema, "w") as f:
            json.dump(SCHEMA, f)
        self.fichier_dump = os.path.join(self.bac, "dump.sql")
        self.ecrire_dump(dump("x_ancien_rapport"))
        self.exports = os.path.join(self.bac, "exports")
        self.schema = schema
        # Un PG* hérité du shell (PGOPTIONS, PGHOST…) changerait ce que
        # reçoivent les faux outils : l'environnement des tests n'en a
        # aucun.
        environ = {
            cle: valeur
            for cle, valeur in os.environ.items()
            if not cle.startswith("PG")
        }
        environ.update(
            {
                "FAUX_JOURNAL": self.journal,
                "FAUX_SCHEMA": schema,
                "FAUX_DUMP": self.fichier_dump,
                "FAUX_LIGNES": str(len(LIGNES)),
                "FAUX_SUPPRIMEE": self.supprimee,
            }
        )
        patch = mock.patch.dict(os.environ, environ, clear=True)
        patch.start()
        self.addCleanup(patch.stop)
        self.systeme = FauxSysteme(self.bac, self.verrous)

    def ecrire_dump(self, texte):
        with open(self.fichier_dump, "w") as f:
            f.write(texte)

    def lancer(self, *options):
        argv = ["--service", SERVICE, "--export-dir", self.exports]
        argv += list(options)
        sortie, erreurs = io.StringIO(), io.StringIO()
        rapport = report.Rapport(flux=sortie, erreurs=erreurs, couleur=False)
        with (
            contextlib.redirect_stdout(sortie),
            contextlib.redirect_stderr(erreurs),
        ):
            code = ot.main(argv, self.systeme, rapport)
        self.sortie, self.erreurs = sortie.getvalue(), erreurs.getvalue()
        return code

    def appels(self, outil=None):
        if not os.path.exists(self.journal):
            return []
        with open(self.journal) as f:
            lus = [json.loads(ligne) for ligne in f]
        return [a for a in lus if outil is None or a["outil"] == outil]

    def suppressions(self):
        return [a for a in self.appels("psql") if "-c" not in a["argv"]]

    def fichiers_export(self):
        dossier = os.path.join(self.exports, BASE)
        return sorted(os.listdir(dossier)) if os.path.isdir(dossier) else []


class TestClassement(unittest.TestCase):
    """Le classement, fonction pure du schéma lu."""

    def setUp(self):
        self.tables = ot.classer(SCHEMA)

    def test_origines(self):
        origines = {nom: i["origin"] for nom, i in self.tables.items()}
        self.assertEqual(origines["res_partner"], "model")
        # `_table` surchargé : reconnu par analyse_schema_size.
        self.assertEqual(origines["ir_act_window"], "model")
        self.assertEqual(origines["res_partner_categ_rel"], "m2m")
        self.assertEqual(origines["spatial_ref_sys"], "system")
        self.assertEqual(origines["x_relation_champ"], "m2m_field")
        self.assertEqual(origines["x_table_contrainte"], "constraint")
        self.assertEqual(origines["x_ancien_rapport"], "orphan")

    def test_verdicts_des_orphelines(self):
        verdicts = {i["name"]: i["verdict"] for i in ot.orphelines(self.tables)}
        self.assertEqual(
            verdicts,
            {
                "x_ancien_rapport": "droppable",
                "x_ancienne_ligne": "droppable",
                "x_ancien_entete": "referenced_orphan",
                "x_vieille_config": "referenced",
                "res_vieux_reglage": "core",
                "x_jamais_analysee": "droppable",
            },
        )

    def test_ordre_le_plus_lourd_d_abord(self):
        noms = [i["name"] for i in ot.orphelines(self.tables)]
        self.assertEqual(noms[0], "x_ancien_rapport")

    def test_reference_d_un_autre_schema(self):
        schema = dict(SCHEMA)
        schema["references"] = [{"table": "x_ancien_rapport", "by": "audit.x_journal"}]
        tables = ot.classer(schema)
        self.assertEqual(tables["x_ancien_rapport"]["verdict"], "referenced")

    def test_refus_de_chaque_table_non_supprimable(self):
        for table in (
            "res_partner",
            "ir_act_window",
            "res_partner_categ_rel",
            "spatial_ref_sys",
            "x_relation_champ",
            "x_table_contrainte",
            "res_vieux_reglage",
            "x_vieille_config",
            "x_ancien_entete",
            "x_absente",
        ):
            with self.subTest(table=table):
                self.assertIsInstance(
                    ot.refus_de(self.tables, table, BASE), ot.RefusTable
                )
        self.assertIsNone(ot.refus_de(self.tables, "x_ancien_rapport", BASE))


class TestVerifierExport(unittest.TestCase):
    def ecrire(self, texte):
        d = tempfile.TemporaryDirectory()
        self.addCleanup(d.cleanup)
        chemin = os.path.join(d.name, "e.sql.gz")
        with gzip.open(chemin, "wt") as f:
            f.write(texte)
        return chemin

    def test_compte_les_lignes(self):
        chemin = self.ecrire(dump("x_ancien_rapport"))
        self.assertEqual(ot.verifier_export(chemin, "x_ancien_rapport"), 3)

    def test_nom_cite_par_pg_dump(self):
        texte = dump("x_ancien_rapport").replace(
            "public.x_ancien_rapport", 'public."x_ancien_rapport"'
        )
        chemin = self.ecrire(texte)
        self.assertEqual(ot.verifier_export(chemin, "x_ancien_rapport"), 3)

    def test_fichier_ouvert_laisse_ouvert(self):
        """L'export se relit par un fichier déjà ouvert (le descripteur
        de l'outil), jamais rouvert par son chemin."""
        with open(self.ecrire(dump("x_ancien_rapport")), "rb") as f:
            self.assertEqual(ot.verifier_export(f, "x_ancien_rapport"), 3)
            self.assertFalse(f.closed)

    def test_table_vide(self):
        chemin = self.ecrire(dump("x_ancien_rapport", lignes=[]))
        self.assertEqual(ot.verifier_export(chemin, "x_ancien_rapport"), 0)

    def test_incomplet_ou_autre_table_refuse(self):
        for texte, table in (
            (dump("x_ancien_rapport", fin=False), "x_ancien_rapport"),
            (dump("x_autre"), "x_ancien_rapport"),
        ):
            with self.subTest(table=table):
                with self.assertRaises(ot.Refus):
                    ot.verifier_export(self.ecrire(texte), table)

    def test_gzip_tronque_refuse(self):
        chemin = self.ecrire(dump("x_ancien_rapport") * 50)
        with open(chemin, "r+b") as f:
            f.truncate(os.path.getsize(chemin) // 2)
        with self.assertRaises(ot.Refus):
            ot.verifier_export(chemin, "x_ancien_rapport")


class TestDossierExport(unittest.TestCase):
    def setUp(self):
        d = tempfile.TemporaryDirectory()
        self.addCleanup(d.cleanup)
        self.bac = d.name

    def test_cree_en_0700(self):
        dossier = os.path.join(self.bac, "exports", BASE)
        fd = ot.ouvrir_dossier(dossier, os.geteuid())
        os.close(fd)
        self.assertEqual(stat.S_IMODE(os.stat(dossier).st_mode), 0o700)

    def test_autre_compte_refuse(self):
        with self.assertRaises(ot.Refus):
            ot.ouvrir_dossier(self.bac, os.geteuid() + 1)

    def test_lien_refuse(self):
        lien = os.path.join(self.bac, "lien")
        os.symlink(self.bac, lien)
        with self.assertRaises(ot.Refus):
            ot.ouvrir_dossier(lien, os.geteuid())


class TestListe(Base):
    def test_liste_les_orphelines_en_lecture_seule(self):
        self.assertEqual(self.lancer(), ot.CODE_OK)
        self.assertIn("x_ancien_rapport", self.sortie)
        self.assertNotIn("ir_act_window", self.sortie)
        self.assertNotIn("x_relation_champ", self.sortie)
        self.assertIn(t("can be exported then dropped"), self.sortie)
        self.assertIn(t("namespace of the base module: never dropped"), self.sortie)
        self.assertIn(
            t("referenced by {tables}: never dropped").format(tables="res_partner"),
            self.sortie,
        )
        self.assertIn(
            t("referenced by the orphan table(s) {tables}: drop them first").format(
                tables="x_ancienne_ligne"
            ),
            self.sortie,
        )
        lectures = self.appels("psql")
        self.assertEqual(len(lectures), 2)
        for appel in lectures:
            self.assertIn("default_transaction_read_only=on", appel["pgoptions"])
        self.assertEqual(self.appels("pg_dump"), [])
        self.assertEqual(self.fichiers_export(), [])

    def test_ligne_jamais_analysee_en_point_d_interrogation(self):
        self.lancer()
        (ligne,) = [
            ligne for ligne in self.sortie.splitlines() if "x_jamais_analysee" in ligne
        ]
        self.assertIn(" ? ", ligne)

    def test_base_qui_n_est_pas_odoo(self):
        with mock.patch.dict(os.environ, {"FAUX_ODOO": "0"}):
            self.assertEqual(self.lancer(), ot.CODE_REFUS)
        self.assertIn(
            t("{database} is not an Odoo database.").format(database=BASE),
            self.erreurs,
        )

    def test_autre_compte_refuse_sans_lancer_psql(self):
        self.systeme.courant = "autre"
        self.assertEqual(self.lancer(), ot.CODE_REFUS)
        self.assertEqual(self.appels(), [])


class TestSuppression(Base):
    def test_yes_exporte_verifie_puis_supprime(self):
        code = self.lancer("--drop", "x_ancien_rapport", "--yes")
        self.assertEqual(code, ot.CODE_OK, self.sortie + self.erreurs)
        (nom,) = self.fichiers_export()
        self.assertTrue(nom.startswith(f"{BASE}_x_ancien_rapport_"))
        self.assertTrue(nom.endswith(".sql.gz"))
        chemin = os.path.join(self.exports, BASE, nom)
        self.assertEqual(stat.S_IMODE(os.stat(chemin).st_mode), 0o600)
        self.assertEqual(stat.S_IMODE(os.stat(os.path.dirname(chemin)).st_mode), 0o700)
        with gzip.open(chemin, "rt") as f:
            self.assertEqual(f.read(), dump("x_ancien_rapport"))
        (export,) = self.appels("pg_dump")
        self.assertIn('public."x_ancien_rapport"', export["argv"])
        self.assertEqual(export["argv"][-1], BASE)
        (suppression,) = self.suppressions()
        self.assertIn("table=x_ancien_rapport", suppression["argv"])
        self.assertIn(f"rows={len(LIGNES)}", suppression["argv"])
        self.assertIn(f"since={DEPUIS}", suppression["argv"])
        self.assertIn("ON_ERROR_STOP=1", suppression["argv"])
        entree = suppression["entree"]
        self.assertIn("SET LOCAL lock_timeout = '10s';", entree)
        verrou = entree.index('LOCK TABLE public.:"table" IN ACCESS EXCLUSIVE MODE;')
        controle = entree.index(f"RAISE EXCEPTION '{ot.MARQUE_CHANGEE}'")
        drop = entree.index('DROP TABLE public.:"table";')
        self.assertLess(verrou, controle)
        self.assertLess(controle, drop)
        self.assertNotIn("CASCADE", entree)
        self.assertNotIn("default_transaction_read_only", suppression["pgoptions"])
        with open(self.supprimee) as f:
            self.assertEqual(f.read(), "x_ancien_rapport")
        self.assertIn(
            t("Dropped {table} from {database}.").format(
                table="x_ancien_rapport", database=BASE
            ),
            self.sortie,
        )
        self.assertIn(f"gzip -dc {chemin}", self.sortie)

    def test_nom_tape_au_terminal(self):
        self.systeme.interactif = True
        self.systeme.reponse = "x_ancien_rapport"
        self.assertEqual(self.lancer("--drop", "x_ancien_rapport"), 0)
        self.assertEqual(len(self.systeme.reponses), 1)
        self.assertEqual(len(self.suppressions()), 1)

    def test_autre_reponse_ne_supprime_rien(self):
        self.systeme.interactif = True
        for reponse in ("", "o", "yes", "X_ANCIEN_RAPPORT"):
            with self.subTest(reponse=reponse):
                self.systeme.reponse = reponse
                self.assertEqual(self.lancer("--drop", "x_ancien_rapport"), 0)
                self.assertIn(t("Nothing was dropped."), self.sortie)
        self.assertEqual(self.appels("pg_dump"), [])
        self.assertEqual(self.suppressions(), [])
        self.assertEqual(self.fichiers_export(), [])

    def test_sans_terminal_ni_yes_refuse(self):
        self.assertEqual(self.lancer("--drop", "x_ancien_rapport"), ot.CODE_REFUS)
        self.assertIn(
            t("Not dropped: confirm on a terminal, or give --yes."),
            self.erreurs,
        )
        self.assertEqual(self.appels("pg_dump"), [])
        self.assertEqual(self.suppressions(), [])

    def test_simulation_montre_le_plan_sans_secret(self):
        code = self.lancer("--drop", "x_ancien_rapport", "--dry-run")
        self.assertEqual(code, ot.CODE_OK)
        self.assertIn("pg_dump", self.sortie)
        self.assertIn("PGPASSWORD=***", self.sortie)
        self.assertNotIn(SECRET, self.sortie + self.erreurs)
        self.assertIn(
            t("Simulation finished: nothing was exported or dropped."),
            self.sortie,
        )
        self.assertEqual(self.appels("pg_dump"), [])
        self.assertEqual(self.suppressions(), [])
        self.assertFalse(os.path.exists(self.exports))

    def test_simulation_ne_prend_pas_le_verrou(self):
        with lock.Verrou(f"erplibre-db-{BASE}", self.verrous, True):
            code = self.lancer("--drop", "x_ancien_rapport", "--dry-run")
        self.assertEqual(code, ot.CODE_OK)

    def test_verrou_pris(self):
        with lock.Verrou(f"erplibre-db-{BASE}", self.verrous, True):
            code = self.lancer("--drop", "x_ancien_rapport", "--yes")
        self.assertEqual(code, ot.CODE_VERROU)
        self.assertEqual(self.appels("pg_dump"), [])
        self.assertEqual(self.suppressions(), [])

    def test_question_posee_sans_tenir_le_verrou(self):
        """Une question laissée ouverte au terminal ne bloque pas une
        sauvegarde : le verrou est libre pendant qu'elle attend."""
        libre = []

        def saisir(question):
            with lock.Verrou(f"erplibre-db-{BASE}", self.verrous, True):
                libre.append(True)
            return "x_ancien_rapport"

        self.systeme.interactif = True
        self.systeme.saisir = saisir
        self.assertEqual(self.lancer("--drop", "x_ancien_rapport"), 0)
        self.assertEqual(libre, [True])
        self.assertEqual(len(self.suppressions()), 1)

    def test_table_devenue_non_supprimable_pendant_la_question(self):
        """Le classement se relit sous le verrou : une table réclamée par
        un modèle installé pendant la question est refusée (code 3)."""

        def saisir(question):
            schema = dict(SCHEMA, models=SCHEMA["models"] + ["x.ancien.rapport"])
            with open(self.schema, "w") as f:
                json.dump(schema, f)
            return "x_ancien_rapport"

        self.systeme.interactif = True
        self.systeme.saisir = saisir
        code = self.lancer("--drop", "x_ancien_rapport")
        self.assertEqual(code, ot.CODE_REFUS_TABLE)
        self.assertEqual(self.appels("pg_dump"), [])
        self.assertEqual(self.suppressions(), [])

    def test_tables_refusees_en_code_3(self):
        for table in (
            "res_partner",
            "ir_act_window",
            "x_relation_champ",
            "res_vieux_reglage",
            "x_vieille_config",
            "x_ancien_entete",
            "x_absente",
        ):
            with self.subTest(table=table):
                code = self.lancer("--drop", table, "--yes")
                self.assertEqual(code, ot.CODE_REFUS_TABLE)
        self.assertEqual(self.appels("pg_dump"), [])
        self.assertEqual(self.suppressions(), [])
        self.assertEqual(self.fichiers_export(), [])

    def test_echec_de_pg_dump_ne_supprime_rien(self):
        with mock.patch.dict(os.environ, {"FAUX_DUMP_CODE": "1"}):
            code = self.lancer("--drop", "x_ancien_rapport", "--yes")
        self.assertEqual(code, ot.CODE_ECHEC)
        self.assertEqual(self.suppressions(), [])
        self.assertEqual(self.fichiers_export(), [])

    def test_export_incomplet_ne_supprime_rien(self):
        self.ecrire_dump(dump("x_ancien_rapport", fin=False))
        code = self.lancer("--drop", "x_ancien_rapport", "--yes")
        self.assertEqual(code, ot.CODE_ECHEC)
        self.assertEqual(self.suppressions(), [])
        self.assertEqual(self.fichiers_export(), [])

    def test_table_ecrite_depuis_l_export(self):
        """Le serveur compte une ligne de plus que l'export : la
        transaction échoue, la table reste et l'export est gardé."""
        with mock.patch.dict(os.environ, {"FAUX_LIGNES": "4"}):
            code = self.lancer("--drop", "x_ancien_rapport", "--yes")
        self.assertEqual(code, ot.CODE_ECHEC)
        self.assertFalse(os.path.exists(self.supprimee))
        self.assertIn(
            t("The table changed since the export: nothing was dropped."),
            self.sortie,
        )
        self.assertEqual(len(self.fichiers_export()), 1)

    def test_lignes_ecrites_sans_changer_le_nombre(self):
        """Un UPDATE, ou un DELETE suivi d'un INSERT, depuis l'export :
        même nombre de lignes, mais la transaction échoue aussi."""
        with mock.patch.dict(os.environ, {"FAUX_ECRITE": "1"}):
            code = self.lancer("--drop", "x_ancien_rapport", "--yes")
        self.assertEqual(code, ot.CODE_ECHEC)
        self.assertFalse(os.path.exists(self.supprimee))
        self.assertIn(
            t("The table changed since the export: nothing was dropped."),
            self.sortie,
        )

    def test_disque_plein_pendant_l_export(self):
        erreur = OSError(28, "No space left on device")
        with mock.patch.object(ot.os, "fsync", side_effect=erreur):
            code = self.lancer("--drop", "x_ancien_rapport", "--yes")
        self.assertEqual(code, ot.CODE_ECHEC)
        self.assertIn(t("Export failed: {error}").format(error=erreur), self.sortie)
        self.assertIn(t("Nothing was dropped."), self.sortie)
        self.assertEqual(self.suppressions(), [])
        self.assertEqual(self.fichiers_export(), [])

    def test_restauration_avec_la_connexion_de_la_configuration(self):
        """La commande de restauration porte l'hôte, le port et le rôle de
        la configuration, comme l'export et le DROP ; le mot de passe y
        est masqué."""
        with open(self.config, "a") as f:
            f.write("db_host = 192.0.2.10\ndb_port = 5433\n")
            f.write("db_user = exemple_role\n")
        code = self.lancer("--drop", "x_ancien_rapport", "--yes")
        self.assertEqual(code, ot.CODE_OK, self.sortie + self.erreurs)
        (ligne,) = [ligne for ligne in self.sortie.splitlines() if "gzip -dc" in ligne]
        for attendu in (
            "PGHOST=192.0.2.10",
            "PGPORT=5433",
            "PGUSER=exemple_role",
            "PGPASSWORD=***",
        ):
            self.assertIn(attendu, ligne)
        self.assertIn(
            t("PGPASSWORD=*** stands for db_password of {path}.").format(
                path=self.config
            ),
            self.sortie,
        )
        self.assertNotIn(SECRET, self.sortie + self.erreurs)

    def test_drop_refuse_par_postgresql_garde_l_export(self):
        with mock.patch.dict(os.environ, {"FAUX_DROP": "refus"}):
            code = self.lancer("--drop", "x_ancien_rapport", "--yes")
        self.assertEqual(code, ot.CODE_ECHEC)
        self.assertIn("other objects depend on it", self.sortie)
        (nom,) = self.fichiers_export()
        self.assertIn(
            t("The export is kept: {path}").format(
                path=os.path.join(self.exports, BASE, nom)
            ),
            self.sortie,
        )


class TestLigneDeCommande(Base):
    def test_refus_d_usage(self):
        for argv in (
            ["--drop", "X_Majuscule"],
            ["--drop", "a;b"],
            ["--drop", "-x"],
            ["--yes"],
        ):
            with self.subTest(argv=argv):
                with (
                    contextlib.redirect_stderr(io.StringIO()),
                    self.assertRaises(SystemExit) as fin,
                ):
                    ot.analyser(["--no-profile"] + argv)
                self.assertEqual(fin.exception.code, 2)

    def test_nom_de_table(self):
        self.assertTrue(ot.nom_table_valide("x_" + "a" * 61))
        self.assertFalse(ot.nom_table_valide("x_" + "a" * 62))
        self.assertFalse(ot.nom_table_valide("1abc"))


if __name__ == "__main__":
    unittest.main()
