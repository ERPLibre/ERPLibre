#!/usr/bin/env python3
# © 2026 TechnoLibre (http://www.technolibre.ca)
# License AGPL-3.0 or later (http://www.gnu.org/licenses/agpl)

"""Audit de la configuration Odoo et PostgreSQL de TODO › Execute › Security.

Rien du système réel n'est lu : les fichiers de configuration, les tables
de /proc, les fichiers nginx et PostgreSQL sont des textes inventés, et
`sudo` est remplacé par une fonction qui rend un texte fictif. Les mots de
passe ci-dessous sont inventés, et le test vérifie qu'aucun ne ressort de
l'audit, ni à l'écran ni dans le rapport.
"""

import io
import json
import os
import shutil
import stat
import tempfile
import unittest
from contextlib import redirect_stdout
from unittest.mock import patch

from script.todo import security_odoo_config as oc
from script.todo import security_tools as st

MOT_DE_PASSE_LONG = "Brume-Fictive-Odoocfg-7731"
MOT_DE_PASSE_COURT = "Fict-Oc-9"
MOT_DE_PASSE_BASE = "Rosee-Fictive-Odoocfg-5520"
SECRET_LDAP = "Givre-Fictif-Odoocfg-4417"  # gitleaks:allow

CONFIG_RISQUEE = f"""[options]
admin_passwd = {MOT_DE_PASSE_COURT}
db_host = False
db_user = postgres
db_password = {MOT_DE_PASSE_BASE}
xmlrpc_port = 8169
xmlrpc_interface =
longpolling_port = 8172
list_db = True
dbfilter =
proxy_mode = True
log_level = debug_sql
workers = 0
"""

CONFIG_SAINE = f"""[options]
admin_passwd = {MOT_DE_PASSE_LONG}
db_user = role_fictif
db_password = False
http_port = 8069
gevent_port = 8072
http_interface = localhost
proxy_mode = True
list_db = False
dbfilter = ^base_fictive$
log_level = info
workers = 3
without_demo = all
"""

# /proc/net/tcp sur une machine petit-boutiste : 8169 en écoute partout,
# 8172 sur la boucle locale, 5432 partout, et une connexion établie.
PROC_TCP = """  sl  local_address rem_address   st tx_queue rx_queue tr tm->when
   0: 00000000:1FE9 00000000:0000 0A 00000000:00000000 00:00000000 00000000
   1: 0100007F:1FEC 00000000:0000 0A 00000000:00000000 00:00000000 00000000
   2: 00000000:1538 00000000:0000 0A 00000000:00000000 00:00000000 00000000
   3: 0100007F:1FEC 0100007F:9C40 01 00000000:00000000 00:00000000 00000000
"""
# /proc/net/tcp6 : 8172 sur l'adresse non spécifiée, 8069 sur la boucle
# locale IPv6 et sur la boucle locale IPv4 projetée en IPv6.
PROC_TCP6 = """  sl  local_address                         remote_address     st
   0: 00000000000000000000000000000000:1FEC 00000000000000000000000000000000:0000 0A
   1: 00000000000000000000000001000000:1F85 00000000000000000000000000000000:0000 0A
   2: 0000000000000000FFFF00000100007F:1F85 00000000000000000000000000000000:0000 0A
"""

NGINX = """
upstream odoo_fictif {
    server serveur-fictif.invalid:8169;
}
server {
    listen 443 ssl;
    server_name odoo-fictif.invalid;
    location / { proxy_pass http://odoo_fictif; }
    # proxy_pass http://serveur-fictif.invalid:9999;
}
"""

POSTGRESQL_CONF = """# listen_addresses = 'localhost'
listen_addresses = 'localhost'
listen_addresses = '*'          # dernière valeur, celle qui compte
port = 5432
"""

PG_HBA = """# TYPE  DATABASE USER ADDRESS METHOD
local   all      postgres         peer
local   all      all              trust
host    all      all  samehost    trust
host    all      all  serveur-fictif.invalid  trust
host    all      all  0.0.0.0/0   scram-sha-256
host    all      all  ::/0        reject
hostssl all      all  all         scram-sha-256
host    all      all  0.0.0.0 0.0.0.0 md5
include_dir conf.d
"""


def codes(constats):
    return [c.code for c in constats]


class TestLireOptions(unittest.TestCase):
    def test_noms_perimes_et_booleens(self):
        options = oc.lire_options(CONFIG_RISQUEE)
        self.assertEqual(options["http_port"], "8169")
        self.assertEqual(options["http_interface"], "")
        self.assertNotIn("xmlrpc_port", options)
        self.assertIs(options["list_db"], True)
        self.assertIs(options["db_host"], False)

    def test_sans_section_options(self):
        self.assertEqual(oc.lire_options("[autre]\nx = 1\n"), {})

    def test_cle_repetee_garde_la_derniere(self):
        options = oc.lire_options("[options]\nworkers = 0\nworkers = 4\n")
        self.assertEqual(options["workers"], "4")

    def test_texte_qui_n_est_pas_ini(self):
        with self.assertRaises(ValueError):
            oc.lire_options("pas une section\n")

    def test_erreur_ini_sans_la_ligne_fautive(self):
        """configparser recopie la ligne fautive dans son message : elle
        n'en sort pas."""
        for texte in (
            f"admin_passwd = {MOT_DE_PASSE_COURT}\n",
            f"[options]\nworkers = 2\n=x{MOT_DE_PASSE_COURT}\n",
        ):
            with self.assertRaises(ValueError) as erreur:
                oc.lire_options(texte)
            self.assertNotIn(MOT_DE_PASSE_COURT, str(erreur.exception))
            self.assertIsNone(erreur.exception.__cause__)


class TestMotDePasse(unittest.TestCase):
    def _verdict(self, **options):
        constats = oc.constats_mot_de_passe(options)
        return [(c.code, c.severite) for c in constats]

    def test_absent_vaut_admin_par_defaut(self):
        self.assertEqual(
            self._verdict(), [("admin_passwd_absent", oc.CRITIQUE)]
        )

    def test_vide_ferme_le_gestionnaire(self):
        for valeur in ("", False):
            self.assertEqual(
                self._verdict(admin_passwd=valeur),
                [("admin_passwd_empty", oc.INFO)],
            )

    def test_triviaux(self):
        for valeur in ("admin", "ADMIN", "erplibre", "aaaaaaaaaaaaaaa"):
            self.assertEqual(
                self._verdict(admin_passwd=valeur),
                [("admin_passwd_trivial", oc.CRITIQUE)],
                valeur,
            )
        self.assertEqual(
            self._verdict(
                admin_passwd="role_fictif_long", db_user="role_fictif_long"
            ),
            [("admin_passwd_trivial", oc.CRITIQUE)],
        )

    def test_court_puis_long(self):
        self.assertEqual(
            self._verdict(admin_passwd=MOT_DE_PASSE_COURT),
            [("admin_passwd_short", oc.ATTENTION)],
        )
        self.assertEqual(self._verdict(admin_passwd=MOT_DE_PASSE_LONG), [])

    def test_hache(self):
        self.assertEqual(
            self._verdict(admin_passwd="$pbkdf2-sha512$600000$c2Vs$aGFjaGU"),
            [("admin_passwd_hashed", oc.INFO)],
        )

    def test_dollar_seul_ne_fait_pas_un_hachage(self):
        """Un mot de passe en clair ouvert par `$` se juge comme tel."""
        self.assertEqual(
            self._verdict(admin_passwd="$a$b"),
            [("admin_passwd_short", oc.ATTENTION)],
        )

    def test_la_valeur_ne_sort_jamais(self):
        options = oc.lire_options(CONFIG_RISQUEE)
        constats = oc.constats_options(options, mode=0o100644)
        texte = json.dumps(oc.donnees_rapport("/x", constats))
        for secret in (MOT_DE_PASSE_COURT, MOT_DE_PASSE_BASE):
            self.assertNotIn(secret, texte)


class TestOptions(unittest.TestCase):
    def test_configuration_risquee(self):
        options = oc.lire_options(CONFIG_RISQUEE)
        constats = oc.constats_options(options, mode=0o100644)
        severites = {c.code: c.severite for c in constats}
        self.assertEqual(
            severites,
            {
                "admin_passwd_short": oc.ATTENTION,
                "list_db_enabled": oc.ATTENTION,
                # proxy_mode suffit à dire « production ».
                "dbfilter_empty": oc.ATTENTION,
                "proxy_mode_direct": oc.ATTENTION,
                "http_interface_all": oc.ATTENTION,
                "db_user_postgres": oc.CRITIQUE,
                "secret_readable_others": oc.CRITIQUE,
                "log_level_debug": oc.ATTENTION,
                "workers_zero": oc.ATTENTION,
                "demo_enabled": oc.ATTENTION,
            },
        )

    def test_configuration_saine(self):
        options = oc.lire_options(CONFIG_SAINE)
        self.assertEqual(
            oc.constats_options(options, mode=0o100600, derriere_nginx=True),
            [],
        )

    def test_poste_de_developpement(self):
        """Sans indice de production, dbfilter, workers et démo restent
        des informations."""
        options = {"admin_passwd": MOT_DE_PASSE_LONG, "http_interface": "::"}
        severites = {c.code: c.severite for c in oc.constats_options(options)}
        self.assertEqual(severites["dbfilter_empty"], oc.INFO)
        self.assertEqual(severites["workers_zero"], oc.INFO)
        self.assertEqual(severites["demo_enabled"], oc.INFO)
        self.assertIn("http_interface_all", severites)
        self.assertNotIn("proxy_mode_direct", severites)

    def test_proxy_absent_derriere_nginx(self):
        options = {"http_interface": "localhost"}
        self.assertIn(
            "proxy_mode_missing",
            codes(oc.constats_options(options, derriere_nginx=True)),
        )
        self.assertNotIn(
            "proxy_mode_missing", codes(oc.constats_options(options))
        )

    def test_http_coupe_saute_les_controles_http(self):
        trouves = codes(
            oc.constats_options({"http_enable": False, "proxy_mode": True})
        )
        self.assertNotIn("http_interface_all", trouves)
        self.assertNotIn("proxy_mode_direct", trouves)

    def test_db_name_restreint_les_bases(self):
        """Sans dbfilter, db_name borne déjà les bases exposées."""
        self.assertNotIn(
            "dbfilter_empty",
            codes(oc.constats_options({"db_name": "base_fictive"})),
        )

    def test_veracite_au_sens_d_odoo(self):
        """« 0 » est une chaîne non vide : Odoo la tient pour vraie."""
        self.assertIn(
            "list_db_enabled", codes(oc.constats_options({"list_db": "0"}))
        )
        self.assertNotIn(
            "list_db_enabled", codes(oc.constats_options({"list_db": ""}))
        )

    def test_droits_du_fichier(self):
        avec_secret = {"db_password": MOT_DE_PASSE_BASE}
        self.assertEqual(
            codes(oc.constats_mode(avec_secret, 0o100640)),
            ["secret_readable_group"],
        )
        self.assertEqual(oc.constats_mode(avec_secret, 0o100600), [])
        # Sans secret dans le fichier, ses droits ne révèlent rien.
        self.assertEqual(
            oc.constats_mode({"db_password": False}, 0o100644), []
        )

    def test_ports(self):
        self.assertEqual(oc.ports_odoo({}), (8069, {8072}))
        self.assertEqual(oc.ports_odoo({"http_port": "x"})[0], 8069)
        risquee = oc.lire_options(CONFIG_RISQUEE)
        # Sans version : chaque port possible.
        self.assertEqual(oc.ports_odoo(risquee), (8169, {8072, 8172}))
        self.assertEqual(
            oc.ports_odoo(risquee, version="15.0"), (8169, {8172})
        )
        # Odoo 18 ignore longpolling_port : le port gevent reste 8072.
        self.assertEqual(
            oc.ports_odoo(risquee, version="18.0"), (8169, {8072})
        )
        deux = {"gevent_port": "8073", "longpolling_port": "8172"}
        self.assertEqual(oc.ports_odoo(deux), (8069, {8073, 8172}))
        self.assertEqual(oc.ports_odoo(deux, version="16.0")[1], {8172})
        self.assertEqual(oc.ports_odoo(deux, version="17.0")[1], {8172})
        self.assertEqual(oc.ports_odoo(deux, version="18.0")[1], {8073})
        self.assertEqual(oc.ports_odoo(deux, version="12.0")[1], {8172})
        self.assertEqual(
            oc.ports_odoo({"gevent_port": "8073"}, version="14.0")[1], {8072}
        )
        self.assertIsNone(oc.majeure(""))
        self.assertEqual(oc.majeure("18.0"), 18)


class TestSockets(unittest.TestCase):
    def test_portee(self):
        self.assertEqual(oc.portee_adresse("00000000", "little"), "all")
        self.assertEqual(oc.portee_adresse("0100007F", "little"), "loopback")
        self.assertEqual(oc.portee_adresse("7F000001", "big"), "loopback")
        self.assertEqual(oc.portee_adresse("0100007F", "big"), "other")
        self.assertEqual(oc.portee_adresse("zz", "little"), "other")

    def test_tables(self):
        sockets = oc.sockets_en_ecoute(
            PROC_TCP, ordre="little"
        ) + oc.sockets_en_ecoute(PROC_TCP6, ordre="little")
        self.assertEqual(
            sockets,
            [
                ("all", 8169),
                ("loopback", 8172),
                ("all", 5432),
                ("all", 8172),
                ("loopback", 8069),
                ("loopback", 8069),
            ],
        )
        constats = oc.constats_sockets(sockets, {8069, 8169, 8172})
        self.assertEqual(
            [(c.code, c.contexte) for c in constats],
            [
                ("port_odoo_all", "8169"),
                ("port_odoo_all", "8172"),
                ("port_postgresql_all", "5432"),
            ],
        )

    def test_proc_illisible(self):
        self.assertEqual(oc.lire_sockets(("/chemin/fictif/absent",)), [])


class TestNginx(unittest.TestCase):
    def test_ports_vises(self):
        self.assertEqual(oc.ports_nginx([NGINX]), {8169})
        self.assertEqual(
            oc.ports_nginx(["location / { proxy_pass http://[::1]:8069; }"]),
            {8069},
        )

    def test_lecture_des_dossiers(self):
        tmp = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, tmp)
        with open(os.path.join(tmp, "odoo.conf"), "w") as f:
            f.write(NGINX)
        self.assertEqual(
            oc.lire_nginx(fichiers=("/chemin/fictif",), dossiers=(tmp,)),
            [NGINX],
        )


class TestPostgresql(unittest.TestCase):
    def test_listen_addresses(self):
        self.assertEqual(oc.listen_addresses(POSTGRESQL_CONF), "*")
        self.assertIsNone(oc.listen_addresses("# listen_addresses = '*'\n"))
        self.assertEqual(oc.listen_addresses("LISTEN_ADDRESSES = '*'\n"), "*")
        self.assertEqual(
            codes(oc.constats_postgresql_conf(POSTGRESQL_CONF, "/p.conf")),
            ["pg_listen_all"],
        )
        self.assertEqual(
            oc.constats_postgresql_conf("listen_addresses = 'localhost'", ""),
            [],
        )

    def test_pg_hba(self):
        constats = oc.constats_pg_hba(PG_HBA, "/fictif/pg_hba.conf")
        self.assertEqual(
            [(c.code, c.severite, c.contexte.split()[0]) for c in constats],
            [
                ("pg_hba_trust_local", oc.ATTENTION, "/fictif/pg_hba.conf:3"),
                ("pg_hba_trust_local", oc.ATTENTION, "/fictif/pg_hba.conf:4"),
                ("pg_hba_trust_host", oc.CRITIQUE, "/fictif/pg_hba.conf:5"),
                ("pg_hba_open_address", oc.ATTENTION, "/fictif/pg_hba.conf:6"),
                ("pg_hba_open_address", oc.ATTENTION, "/fictif/pg_hba.conf:8"),
                ("pg_hba_open_address", oc.ATTENTION, "/fictif/pg_hba.conf:9"),
            ],
        )

    def test_pg_hba_sans_secret_et_continuation(self):
        """Les options après la méthode ne sortent jamais ; une ligne
        continuée par une barre oblique inverse est un seul
        enregistrement, numéroté à sa première ligne."""
        texte = (
            "host all all 10.0.0.0/8 ldap ldapserver=serveur-fictif.invalid"
            f" ldapbinddn=uid=role_fictif ldapbindpasswd={SECRET_LDAP}\n"
            "host all all \\\n"
            "    ::0/0 md5 # commentaire\n"
            'host all all "all" md5\n'
        )
        lignes = oc.lignes_hba(texte)
        self.assertEqual(
            [(n, a, m, ligne) for n, _, a, m, ligne in lignes],
            [
                (1, "10.0.0.0/8", "ldap", "host all all 10.0.0.0/8 ldap"),
                (2, "::0/0", "md5", "host all all ::0/0 md5"),
                (4, '"all"', "md5", 'host all all "all" md5'),
            ],
        )
        constats = oc.constats_pg_hba(texte, "/d/pg_hba.conf")
        self.assertEqual(
            [(c.code, c.contexte.split()[0]) for c in constats],
            [("pg_hba_open_address", "/d/pg_hba.conf:2")],
        )
        self.assertNotIn(
            SECRET_LDAP, json.dumps(oc.donnees_rapport("/x", constats))
        )

    def test_fichier_par_nom(self):
        self.assertEqual(
            codes(oc.constats_fichier_postgresql("/d/pg_hba.conf", PG_HBA))[0],
            "pg_hba_trust_local",
        )
        self.assertEqual(
            codes(
                oc.constats_fichier_postgresql(
                    "/d/postgresql.conf", POSTGRESQL_CONF
                )
            ),
            ["pg_listen_all"],
        )

    def test_emplacements(self):
        def globber(motif):
            if motif.startswith("/etc/"):
                return ["/etc/postgresql/16/main", "/etc/postgresql/15/main"]
            return ["/var/lib/postgresql/16/main"]

        self.assertEqual(
            oc.fichiers_postgresql("apt-get", globber=globber),
            [
                "/etc/postgresql/15/main/postgresql.conf",
                "/etc/postgresql/15/main/pg_hba.conf",
                "/etc/postgresql/16/main/postgresql.conf",
                "/etc/postgresql/16/main/pg_hba.conf",
                "/var/lib/postgresql/16/main/postgresql.auto.conf",
            ],
        )
        self.assertEqual(
            oc.fichiers_postgresql("pacman"),
            [
                "/var/lib/postgres/data/postgresql.conf",
                "/var/lib/postgres/data/postgresql.auto.conf",
                "/var/lib/postgres/data/pg_hba.conf",
            ],
        )
        inconnue = oc.fichiers_postgresql(None, globber=lambda m: [])
        self.assertIn("/var/lib/pgsql/data/pg_hba.conf", inconnue)
        self.assertIn("/var/lib/postgres/data/postgresql.conf", inconnue)
        self.assertEqual(len(inconnue), len(set(inconnue)))
        self.assertEqual(
            codes(
                oc.constats_fichier_postgresql(
                    "/d/postgresql.auto.conf", "listen_addresses = '*'\n"
                )
            ),
            ["pg_listen_all"],
        )

    def test_etat_fichier(self):
        tmp = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, tmp)
        chemin = os.path.join(tmp, "pg_hba.conf")
        self.assertEqual(oc.etat_fichier(chemin), "absent")
        with open(chemin, "w") as f:
            f.write("")
        self.assertEqual(oc.etat_fichier(chemin), "lisible")

    def test_commande_sudo(self):
        self.assertEqual(
            oc.commande_sudo_cat("/d/pg_hba.conf"),
            ["sudo", "cat", "--", "/d/pg_hba.conf"],
        )


def _rapport(*constats, cible="/fictif/config.conf", dossier=""):
    return oc.Rapport(
        oc.donnees_rapport(cible, list(constats), date="2026-01-02T03:04:05"),
        dossier=dossier,
    )


class TestRapport(unittest.TestCase):
    A = oc.Constat("list_db_enabled", oc.ATTENTION, "")
    C = oc.Constat("db_user_postgres", oc.CRITIQUE, "")
    N = oc.Constat("workers_zero", oc.INFO, "")
    P = oc.Constat("port_odoo_all", oc.ATTENTION, "8069")

    def test_tri_et_entrees_mal_formees(self):
        rapport = oc.Rapport(
            {
                "constats": [
                    self.N._asdict(),
                    "pas un dict",
                    {"severite": "critical"},
                    {"code": "inconnu_fictif", "severite": "énorme"},
                    self.C._asdict(),
                ]
            }
        )
        self.assertEqual(
            [(c.code, c.severite) for c in rapport.constats],
            [
                ("db_user_postgres", oc.CRITIQUE),
                ("workers_zero", oc.INFO),
                ("inconnu_fictif", oc.INFO),
            ],
        )
        self.assertEqual(
            oc.textes("inconnu_fictif"), ("inconnu_fictif", "", "")
        )

    def test_listes_qui_n_en_sont_pas(self):
        rapport = oc.Rapport({"constats": 5, "postgresql_lus": "abc"})
        self.assertEqual(rapport.constats, [])
        self.assertEqual(rapport.postgresql_lus, [])

    def test_filtrer(self):
        constats = [self.C, self.A, self.N]
        self.assertEqual(oc.filtrer(constats, ""), constats)
        self.assertEqual(oc.filtrer(constats, "Warning"), [self.C, self.A])
        self.assertEqual(oc.filtrer(constats, "critical"), [self.C])
        with self.assertRaises(ValueError):
            oc.filtrer(constats, "high")

    def test_comparer(self):
        ancien = _rapport(self.C, self.A, self.P)
        autre_port = self.P._replace(contexte="8072")
        nouveau = _rapport(self.A._replace(severite=oc.INFO), autre_port)
        ecart = oc.comparer(ancien, nouveau)
        self.assertEqual(ecart["apparus"], [autre_port])
        self.assertEqual(ecart["resolus"], [self.C, self.P])

    def test_markdown(self):
        texte = oc.en_markdown(_rapport(self.C, self.P))
        self.assertIn("| CRITICAL |", texte)
        self.assertIn("| 8069 |", texte)
        self.assertIn("db_user", texte)
        self.assertIn(oc.t("None."), oc.en_markdown(_rapport()))

    def test_chaque_code_produit_a_son_texte(self):
        """Tout code que les fonctions d'analyse rendent est au catalogue."""
        produits = {
            c.code
            for c in oc.constats_options(oc.lire_options(CONFIG_RISQUEE))
            + oc.constats_pg_hba(PG_HBA, "/d/pg_hba.conf")
            + oc.constats_postgresql_conf(POSTGRESQL_CONF, "/d/p.conf")
        } | {
            "admin_passwd_absent",
            "admin_passwd_trivial",
            "admin_passwd_empty",
            "admin_passwd_hashed",
            "proxy_mode_missing",
            "secret_readable_group",
            "port_odoo_all",
            "port_postgresql_all",
            "pg_files_absent",
            "pg_file_not_read",
        }
        self.assertEqual(produits - set(oc.catalogue()), set())
        for titre, explication, correctif in oc.catalogue().values():
            self.assertTrue(titre and explication and correctif)


class TestTableauDeBord(unittest.TestCase):
    def setUp(self):
        self.base = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.base)

    def _ranger(self, nom, contenu):
        dossier = os.path.join(st.dossier_rapports(oc.OUTIL, self.base), nom)
        os.makedirs(dossier)
        with open(os.path.join(dossier, oc.NOM_JSON), "w") as f:
            f.write(contenu)
        return dossier

    def test_jamais(self):
        ligne = oc.resume_tableau_de_bord(base=self.base)
        self.assertEqual(ligne["etat"], st.ETAT_JAMAIS)
        self.assertEqual(ligne["cle"], oc.OUTIL)

    def test_lit_le_plus_recent_seulement(self):
        self._ranger(
            "20260101-000000_repo",
            json.dumps(_rapport(TestRapport.C).donnees),
        )
        self._ranger(
            "20260102-000000_repo",
            json.dumps(_rapport(TestRapport.A, TestRapport.N).donnees),
        )
        ligne = oc.resume_tableau_de_bord(base=self.base)
        self.assertEqual(ligne["etat"], st.ETAT_ATTENTION)
        self.assertEqual(ligne["date"], "2026-01-02 00:00")
        self.assertEqual(len(ligne["details"]), 1)
        self.assertEqual(
            ligne["titre"],
            oc.libelle_compte({oc.CRITIQUE: 0, oc.ATTENTION: 1, oc.INFO: 1}),
        )

    def test_etats(self):
        for constats, etat in (
            ((TestRapport.C,), st.ETAT_CRITIQUE),
            ((TestRapport.N,), st.ETAT_OK),
            ((), st.ETAT_OK),
        ):
            base = tempfile.mkdtemp()
            self.addCleanup(shutil.rmtree, base)
            dossier = os.path.join(
                st.dossier_rapports(oc.OUTIL, base), "20260101-000000_repo"
            )
            os.makedirs(dossier)
            with open(os.path.join(dossier, oc.NOM_JSON), "w") as f:
                f.write(json.dumps(_rapport(*constats).donnees))
            self.assertEqual(
                oc.resume_tableau_de_bord(base=base)["etat"], etat
            )

    def test_rapport_illisible(self):
        self._ranger("20260101-000000_repo", "{ pas du json")
        ligne = oc.resume_tableau_de_bord(base=self.base)
        self.assertEqual(ligne["etat"], st.ETAT_INCONNU)
        self.assertTrue(ligne["dossier"])

    def test_ne_leve_jamais(self):
        with patch.object(
            st, "executions_connues", side_effect=RuntimeError("panne")
        ):
            ligne = oc.resume_tableau_de_bord(base=self.base)
        self.assertEqual(ligne["etat"], st.ETAT_INCONNU)
        self.assertEqual(ligne["titre"], "panne")


class TestCheminSaisi(unittest.TestCase):
    def test_validation(self):
        tmp = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, tmp)
        chemin = os.path.join(tmp, "odoo.conf")
        with open(chemin, "w") as f:
            f.write("")
        self.assertEqual(oc.chemin_saisi_valide(f"  {chemin} "), chemin)
        self.assertIsNone(oc.chemin_saisi_valide(""))
        self.assertIsNone(oc.chemin_saisi_valide("-c"))
        self.assertIsNone(oc.chemin_saisi_valide(tmp))
        self.assertIsNone(oc.chemin_saisi_valide(chemin + ".absent"))


class _Menu(oc.OdooConfigMenuMixin):
    execute = None

    @staticmethod
    def _is_yes(reponse):
        return reponse.strip().lower() in ("y", "o")

    @staticmethod
    def _is_yes_default_yes(reponse):
        return reponse.strip().lower() in ("", "y", "o")

    @staticmethod
    def fill_help_info(choices):
        return "aide"


class TestLeMenu(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.tmp)
        self.racine = os.path.join(self.tmp, "depot")
        os.makedirs(self.racine)
        self.config = os.path.join(self.racine, "config.conf")
        with open(self.config, "w") as f:
            f.write(CONFIG_RISQUEE)
        os.chmod(self.config, 0o644)
        with open(os.path.join(self.racine, ".odoo-version"), "w") as f:
            f.write("18.0\n")
        self.pg = os.path.join(self.tmp, "pg")
        os.makedirs(self.pg)
        with open(os.path.join(self.pg, "postgresql.conf"), "w") as f:
            f.write(POSTGRESQL_CONF)
        self.hba = os.path.join(self.pg, "pg_hba.conf")
        self.sudo = []
        self.sudo_code = 0

        def sortie(commande, timeout=60):
            self.sudo.append(commande)
            return self.sudo_code, PG_HBA if self.sudo_code == 0 else ""

        etat_reel = oc.etat_fichier
        for module, cible, valeur in (
            (
                st,
                "dossier_rapports",
                lambda outil, base=None: os.path.join(self.tmp, outil),
            ),
            (st, "racine", lambda: self.racine),
            (st, "sortie", sortie),
            (oc, "lire_nginx", lambda: [NGINX]),
            (
                oc,
                "lire_sockets",
                lambda: oc.sockets_en_ecoute(PROC_TCP, ordre="little"),
            ),
            (
                oc,
                "fichiers_postgresql",
                lambda famille: [
                    os.path.join(self.pg, "postgresql.conf"),
                    self.hba,
                ],
            ),
            (
                oc,
                "etat_fichier",
                lambda c: "illisible" if c == self.hba else etat_reel(c),
            ),
            (oc.todo_install, "family", lambda: "apt-get"),
        ):
            patcher = patch.object(module, cible, valeur)
            patcher.start()
            self.addCleanup(patcher.stop)

    def _lancer(self, *methodes, reponses=()):
        menu = _Menu()
        sortie = io.StringIO()
        with patch(
            "builtins.input", side_effect=list(reponses)
        ), redirect_stdout(sortie):
            for nom, *args in methodes:
                getattr(menu, nom)(*args)
        return sortie.getvalue()

    def _executions(self):
        return st.executions_connues(oc.OUTIL, oc.NOM_JSON)

    def _renommer_dernier(self, nom):
        """Deux audits dans la même seconde partageraient un dossier."""
        dernier = self._executions()[0]
        os.rename(dernier, os.path.join(os.path.dirname(dernier), nom))

    def test_audit_du_depot_avec_sudo_accepte(self):
        texte = self._lancer(
            ("execute_odoocfg_audit", oc.CIBLE_DEPOT), reponses=["y"]
        )
        self.assertEqual(self.sudo, [["sudo", "cat", "--", self.hba]])
        self.assertIn("sudo cat -- ", texte)
        dossier = self._executions()[0]
        self.assertEqual(stat.S_IMODE(os.stat(dossier).st_mode), 0o700)
        rapport_json = os.path.join(dossier, oc.NOM_JSON)
        self.assertEqual(stat.S_IMODE(os.stat(rapport_json).st_mode), 0o600)
        with open(rapport_json) as f:
            brut = f.read()
        for secret in (MOT_DE_PASSE_COURT, MOT_DE_PASSE_BASE):
            self.assertNotIn(secret, brut)
            self.assertNotIn(secret, texte)
        rapport = oc.Rapport.lire(dossier)
        trouves = codes(rapport.constats)
        self.assertEqual(rapport.cible, self.config)
        self.assertEqual(rapport.donnees["odoo"], "18.0")
        for code in (
            "db_user_postgres",
            "secret_readable_others",
            "pg_hba_trust_host",
            "pg_listen_all",
            "port_odoo_all",
            "port_postgresql_all",
        ):
            self.assertIn(code, trouves)
        # nginx vise 8169, le port HTTP configuré, et proxy_mode est actif.
        self.assertNotIn("proxy_mode_missing", trouves)
        self.assertEqual(len(rapport.postgresql_lus), 2)

    def test_sudo_refuse_laisse_non_verifie(self):
        self._lancer(("execute_odoocfg_audit", oc.CIBLE_DEPOT), reponses=["n"])
        self.assertEqual(self.sudo, [])
        rapport = oc.Rapport.lire(self._executions()[0])
        self.assertIn(
            oc.Constat("pg_file_not_read", oc.INFO, self.hba),
            rapport.constats,
        )
        self.assertNotIn("pg_hba_trust_host", codes(rapport.constats))

    def test_sudo_rend_un_texte_indecodable(self):
        def indecodable(commande, timeout=60):
            raise UnicodeDecodeError("utf-8", b"\xff", 0, 1, "fictif")

        with patch.object(st, "sortie", indecodable):
            self._lancer(
                ("execute_odoocfg_audit", oc.CIBLE_DEPOT), reponses=["y"]
            )
        rapport = oc.Rapport.lire(self._executions()[0])
        self.assertIn("pg_file_not_read", codes(rapport.constats))

    def test_chemin_saisi_sans_version_du_depot(self):
        autre = os.path.join(self.tmp, "autre.conf")
        with open(autre, "w") as f:
            f.write(CONFIG_SAINE)
        self._lancer(
            ("execute_odoocfg_audit", oc.CIBLE_CHEMIN), reponses=[autre, "n"]
        )
        self.assertEqual(
            oc.Rapport.lire(self._executions()[0]).donnees["odoo"], ""
        )

    def test_sudo_en_echec(self):
        self.sudo_code = 1
        self._lancer(("execute_odoocfg_audit", oc.CIBLE_DEPOT), reponses=["y"])
        rapport = oc.Rapport.lire(self._executions()[0])
        self.assertIn("pg_file_not_read", codes(rapport.constats))

    def test_aucun_fichier_postgresql(self):
        with patch.object(oc, "etat_fichier", lambda c: "absent"):
            self._lancer(("execute_odoocfg_audit", oc.CIBLE_DEPOT))
        rapport = oc.Rapport.lire(self._executions()[0])
        self.assertIn("pg_files_absent", codes(rapport.constats))

    def test_chemin_saisi(self):
        autre = os.path.join(self.tmp, "autre.conf")
        with open(autre, "w") as f:
            f.write(CONFIG_SAINE)
        os.chmod(autre, 0o600)
        texte = self._lancer(
            ("execute_odoocfg_audit", oc.CIBLE_CHEMIN),
            reponses=[autre, "n"],
        )
        self.assertNotIn(MOT_DE_PASSE_LONG, texte)
        dossier = self._executions()[0]
        self.assertTrue(dossier.endswith("_autre.conf"))
        self.assertEqual(oc.Rapport.lire(dossier).cible, autre)

    def test_chemin_saisi_refuse(self):
        for reponse in ("-c", "", os.path.join(self.tmp, "absent.conf")):
            texte = self._lancer(
                ("execute_odoocfg_audit", oc.CIBLE_CHEMIN), reponses=[reponse]
            )
            self.assertIn(oc.t("Path not found:"), texte)
        self.assertEqual(self._executions(), [])

    def test_fichier_illisible(self):
        with open(self.config, "w") as f:
            f.write(f"admin_passwd = {MOT_DE_PASSE_COURT}\n")
        texte = self._lancer(("execute_odoocfg_audit", oc.CIBLE_DEPOT))
        self.assertIn(oc.t("Configuration file not readable:"), texte)
        self.assertNotIn(MOT_DE_PASSE_COURT, texte)
        self.assertEqual(self._executions(), [])

    def test_analyse(self):
        self._lancer(("execute_odoocfg_audit", oc.CIBLE_DEPOT), reponses=["n"])
        self._renommer_dernier("20000101-000000_repo")
        with open(self.config, "w") as f:
            f.write(CONFIG_SAINE)
        os.chmod(self.config, 0o600)
        self._lancer(("execute_odoocfg_audit", oc.CIBLE_DEPOT), reponses=["n"])
        texte = self._lancer(
            ("execute_odoocfg_status",),
            ("execute_odoocfg_summary",),
            ("execute_odoocfg_findings",),
            ("execute_odoocfg_compare",),
            ("execute_odoocfg_export",),
            ("execute_odoocfg_checks",),
            reponses=["", "", "critical", "", "", "2"],
        )
        self.assertIn(oc.t("Audits kept:") + " 2", texte)
        self.assertIn("[CRITICAL]", texte)
        self.assertIn(oc.t("Resolved findings"), texte)
        self.assertIn(" - [CRITICAL]", texte)
        markdown = os.path.join(
            st.dossier_rapports(oc.OUTIL),
            "20000101-000000_repo",
            oc.NOM_MARKDOWN,
        )
        self.assertEqual(stat.S_IMODE(os.stat(markdown).st_mode), 0o600)

    def test_sans_audit(self):
        texte = self._lancer(
            ("execute_odoocfg_summary",), ("execute_odoocfg_compare",)
        )
        self.assertIn(oc.t("Two audits are needed to compare."), texte)

    def test_filtre_inconnu(self):
        self._lancer(("execute_odoocfg_audit", oc.CIBLE_DEPOT), reponses=["n"])
        texte = self._lancer(
            ("execute_odoocfg_findings",), reponses=["", "high"]
        )
        self.assertIn("'high'", texte)

    def test_boucle_du_sous_menu(self):
        menu = _Menu()
        sortie = io.StringIO()
        with patch.object(
            oc.click, "prompt", side_effect=["8", "99", "0"]
        ), redirect_stdout(sortie):
            self.assertFalse(menu.prompt_execute_odoo_config())
        self.assertIn(oc.t("Command not found !"), sortie.getvalue())
        self.assertIn(oc.textes("db_user_postgres")[0], sortie.getvalue())


if __name__ == "__main__":
    unittest.main()
