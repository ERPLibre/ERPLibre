#!/usr/bin/env python3
# © 2026 TechnoLibre (http://www.technolibre.ca)
# License AGPL-3.0 or later (http://www.gnu.org/licenses/agpl)

"""script/lib_ops/odoo_conf.py et script/odoo/odoo_conf_check.py.

Chaque refus est confronté à configparser STRICT et aux convertisseurs
d'optparse, les deux briques qu'Odoo emploie : une erreur annoncée doit
être une erreur que ces briques lèvent, et un fichier qu'elles acceptent
ne doit pas être refusé. Les fichiers de configuration sont inventés, un
par version d'Odoo de 12 à 18 ; l'outil en ligne de commande est appelé en
processus, avec un systemctl de théâtre.
"""

import ast
import configparser
import contextlib
import io
import json
import optparse
import os
import sys
import tempfile
import types
import unittest

sys.path.append(os.path.normpath(os.path.join(os.path.dirname(__file__), "..")))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from profil_isole import profil_isole, tearDownModule  # noqa: E402,F401

from script.lib_ops import odoo_conf  # noqa: E402
from script.odoo import odoo_conf_check as occ  # noqa: E402

MO = 1024 * 1024


def setUpModule():
    profil_isole()


def codes(verification, niveau=None):
    return [
        c.code for c in verification.constats if niveau is None or c.niveau == niveau
    ]


def refuse_par_odoo(texte, version):
    """True si configparser strict ou une conversion d'optparse lève,
    comme dans `odoo/tools/config.py`."""
    parser = configparser.RawConfigParser()
    try:
        parser.read_string(texte)
    except configparser.Error:
        return True
    if not parser.has_section("options"):
        return False
    types = odoo_conf.types_options(version)
    for cle, valeur in parser.items("options"):
        cle = odoo_conf.ANCIENS_NOMS.get(cle, cle)
        if cle not in types or valeur in odoo_conf.BOOLEENS:
            continue
        if types[cle] == "choice":
            option = optparse.Option(
                "--x", type="choice", choices=list(odoo_conf.CHOIX[cle])
            )
        else:
            option = optparse.Option("--x", type=types[cle])
        try:
            optparse.Option.TYPE_CHECKER[types[cle]](option, "x", valeur)
        except optparse.OptionValueError:
            return True
    return False


# Un fichier valide par version, aux valeurs inventées : ce que chaque
# version lit sans erreur.
VALIDES = {
    12: (
        "[options]\naddons_path = /srv/exemple/addons\nxmlrpc_port = 8069\n"
        "longpolling_port = 8072\nworkers = 2\nosv_memory_age_limit = 1.0\n"
        "db_name = exemple_db\n"
    ),
    14: (
        "[options]\nhttp_port = 8069\nlongpolling_port = 8072\n"
        "transient_age_limit = 1.5\nworkers = 3\n"
    ),
    16: (
        "[options]\nhttp_port = 8069\ngevent_port = 8072\nworkers = 2\n"
        "limit_memory_soft = 2147483648\nlimit_memory_hard = 2684354560\n"
    ),
    17: (
        "[options]\nhttp_port = 8069\ngevent_port = 8072\n"
        "osv_memory_age_limit = 1.0\nmax_cron_threads = 1\n"
    ),
    18: (
        "[options]\nhttp_port = 8069\ngevent_port = 8072\nworkers = 4\n"
        "limit_memory_soft = 2147483648\nlimit_memory_hard = 2684354560\n"
        "limit_memory_soft_gevent = 2147483648\n"
        "limit_memory_hard_gevent = 2684354560\n"
        "transient_age_limit = 1.0\nlimit_time_worker_cron = 0\n"
        "addons_path = /srv/exemple/addons,\n    /srv/exemple/autres\n"
        "list_db = False\n"
    ),
}


class TestStructure(unittest.TestCase):
    def test_fichiers_valides_par_version(self):
        for version, texte in VALIDES.items():
            with self.subTest(version=version):
                self.assertFalse(refuse_par_odoo(texte, version))
                verification = odoo_conf.verifier_texte(texte, version)
                self.assertEqual(verification.erreurs(), [])
                self.assertFalse(verification.refuse)

    def test_cle_repetee_toutes_relevees(self):
        texte = (
            "[options]\nworkers = 2\nhttp_port = 8069\nworkers = 3\nhttp_port = 8070\n"
        )
        self.assertTrue(refuse_par_odoo(texte, 18))
        verification = odoo_conf.verifier_texte(texte, 18)
        doublons = [c for c in verification.erreurs() if c.code == "duplicate"]
        self.assertEqual(
            [(c.ligne, c.cle, c.valeurs["first"]) for c in doublons],
            [(4, "workers", 2), (5, "http_port", 3)],
        )
        # configparser ne voit que la première : pas de second constat.
        self.assertNotIn("syntax_other", codes(verification))

    def test_cle_repetee_casse_differente(self):
        texte = "[options]\nWorkers = 2\nworkers = 3\n"
        self.assertTrue(refuse_par_odoo(texte, 18))
        self.assertIn("duplicate", codes(odoo_conf.verifier_texte(texte, 18), "error"))

    def test_meme_cle_dans_deux_sections_admise(self):
        texte = "[options]\nchannels = a\n[queue_job]\nchannels = b\n"
        self.assertFalse(refuse_par_odoo(texte, 18))
        self.assertEqual(odoo_conf.verifier_texte(texte, 18).erreurs(), [])

    def test_section_repetee(self):
        texte = "[options]\nworkers = 2\n\n[options]\nhttp_port = 8069\n"
        self.assertTrue(refuse_par_odoo(texte, 18))
        (erreur,) = odoo_conf.verifier_texte(texte, 18).erreurs()
        self.assertEqual(erreur.code, "duplicate_section")
        self.assertEqual(erreur.ligne, 4)

    def test_ligne_hors_section(self):
        texte = "workers = 2\n[options]\nhttp_port = 8069\n"
        self.assertTrue(refuse_par_odoo(texte, 18))
        (erreur,) = odoo_conf.verifier_texte(texte, 18).erreurs()
        self.assertEqual((erreur.code, erreur.ligne), ("outside", 1))

    def test_ligne_sans_egal(self):
        texte = "[options]\nworkers\nhttp_port = 8069\n"
        self.assertTrue(refuse_par_odoo(texte, 18))
        (erreur,) = odoo_conf.verifier_texte(texte, 18).erreurs()
        self.assertEqual((erreur.code, erreur.ligne), ("syntax", 2))

    def test_continuation_et_commentaires_admis(self):
        texte = (
            "; en-tête\n[options]\n# workers = 9\naddons_path = /a,\n"
            "    /b,\n\n    /c\nworkers = 2\n"
        )
        self.assertFalse(refuse_par_odoo(texte, 18))
        verification = odoo_conf.verifier_texte(texte, 18)
        self.assertEqual(verification.erreurs(), [])
        self.assertEqual(verification.valeurs["addons_path"], "/a,\n/b,\n\n/c")

    def test_sans_section_options(self):
        """Odoo démarre avec ses valeurs par défaut : un avertissement, pas
        un refus."""
        texte = "[queue_job]\na = 1\n"
        self.assertFalse(refuse_par_odoo(texte, 18))
        verification = odoo_conf.verifier_texte(texte, 18)
        self.assertEqual(codes(verification, "warning"), ["no_options"])
        self.assertFalse(verification.refuse)
        self.assertEqual(verification.valeurs, {})

    def test_fichier_vide(self):
        for texte in ("", "# seulement un commentaire\n"):
            with self.subTest(texte=texte):
                self.assertFalse(refuse_par_odoo(texte, 18))
                verification = odoo_conf.verifier_texte(texte, 18)
                self.assertEqual(codes(verification, "warning"), ["no_options"])
                self.assertFalse(verification.refuse)


class TestTypes(unittest.TestCase):
    def test_commentaire_apres_une_valeur_typee(self):
        texte = "[options]\nlimit_memory_soft_gevent = 2147483648 # 2048 Mo\n"
        self.assertTrue(refuse_par_odoo(texte, 18))
        (erreur,) = odoo_conf.verifier_texte(texte, 18).erreurs()
        self.assertEqual(erreur.code, "inline_typed")
        self.assertEqual(erreur.valeurs["clean"], "2147483648")
        self.assertIn("limit_memory_soft_gevent = 2147483648", erreur.message())

    def test_commentaire_apres_une_valeur_texte_avertit(self):
        texte = "[options]\nlist_db = False # cache le gestionnaire\n"
        self.assertFalse(refuse_par_odoo(texte, 18))
        verification = odoo_conf.verifier_texte(texte, 18)
        self.assertEqual(verification.erreurs(), [])
        self.assertEqual(codes(verification, "warning"), ["inline_text"])

    def test_option_a_choix(self):
        """log_level et db_sslmode passent par le convertisseur « choice »
        d'optparse : une valeur hors de la liste, casse comprise, ou suivie
        d'un commentaire arrête Odoo."""
        for ligne, code in (
            ("log_level = warn", None),
            ("log_level = debug_rpc_answer", None),
            ("log_level = False", None),
            ("db_sslmode = verify-full", None),
            ("log_level = warning", "choice"),
            ("log_level = INFO", "choice"),
            ("log_level = warn # plus calme", "inline_choice"),
            ("db_sslmode = required", "choice"),
        ):
            texte = f"[options]\n{ligne}\n"
            for version in (12, 16, 18, None):
                with self.subTest(ligne=ligne, version=version):
                    self.assertEqual(refuse_par_odoo(texte, version), code is not None)
                    verification = odoo_conf.verifier_texte(texte, version)
                    self.assertEqual(
                        codes(verification, "error"), [code] if code else []
                    )
        (erreur,) = odoo_conf.verifier_texte(
            "[options]\nlog_level = warn # plus calme\n", 18
        ).erreurs()
        self.assertIn("log_level = warn'", erreur.message())
        self.assertIn("debug_rpc_answer", erreur.message())

    def test_choix_ceux_d_odoo_18(self):
        """CHOIX reprend les listes du config.py d'Odoo 18 du checkout,
        quand il est là."""
        chemin = os.path.join(
            os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
            "odoo18.0",
            "odoo",
            "odoo",
            "tools",
            "config.py",
        )
        if not os.path.isfile(chemin):
            self.skipTest("odoo18.0 absent")
        with open(chemin, encoding="utf-8") as fichier:
            arbre = ast.parse(fichier.read())
        trouves = {}
        for noeud in ast.walk(arbre):
            if (
                isinstance(noeud, ast.Assign)
                and len(noeud.targets) == 1
                and getattr(noeud.targets[0], "id", "") == "levels"
            ):
                trouves["log_level"] = tuple(ast.literal_eval(noeud.value))
            if isinstance(noeud, ast.Call):
                mots = {k.arg: k.value for k in noeud.keywords}
                if "choices" in mots and "dest" in mots:
                    dest = ast.literal_eval(mots["dest"])
                    if dest in odoo_conf.CHOIX and isinstance(
                        mots["choices"], ast.List
                    ):
                        trouves[dest] = tuple(ast.literal_eval(mots["choices"]))
        self.assertEqual(trouves, odoo_conf.CHOIX)

    def test_commentaire_apres_une_cle_de_connexion(self):
        """Odoo lit le fichier, mais passe la valeur telle quelle à
        PostgreSQL ou au socket : une erreur. db_password reste un
        avertissement, un mot de passe pouvant contenir « # »."""
        for ligne, niveau in (
            ("db_host = localhost # socket local", "error"),
            ("db_user = exemple ; compte", "error"),
            ("db_name = exemple_db # base", "error"),
            ("http_interface = 192.0.2.10 ; local", "error"),
            ("xmlrpc_interface = 192.0.2.10 ; local", "error"),
            ("db_password = mdp-invente # note", "warning"),
            ("dbfilter = ^exemple$ # filtre", "warning"),
        ):
            texte = f"[options]\n{ligne}\n"
            with self.subTest(ligne=ligne):
                self.assertFalse(refuse_par_odoo(texte, 18))
                verification = odoo_conf.verifier_texte(texte, 18)
                self.assertEqual(len(verification.de_niveau(niveau)), 1)
                (constat,) = verification.de_niveau(niveau)
                self.assertEqual(
                    constat.code,
                    "inline_connection" if niveau == "error" else "inline_text",
                )

    def test_secret_jamais_cite(self):
        texte = (
            "[options]\nadmin_passwd = mdp-invente-4f2a # note\n"
            "db_password = autre-mdp-invente-9b1c # note\n"
        )
        verification = odoo_conf.verifier_texte(texte, 18)
        tout = json.dumps(verification.json()) + "".join(
            c.decrire() for c in verification.constats
        )
        self.assertNotIn("mdp-invente-4f2a", tout)
        self.assertNotIn("autre-mdp-invente-9b1c", tout)
        self.assertEqual(len(verification.avertissements()), 2)

    def test_compte_d_une_adresse_jamais_cite(self):
        """Une clé au nom de secret (`sentry_dsn`) est masquée ; le compte
        et le mot de passe d'une adresse le sont quelle que soit la clé."""
        texte = (
            "[options]\n"
            "sentry_dsn = https://cle-inventee:mdp-invente-7d3e"
            "@sentry.example.org/1  # note\n"
            "proxy_url = https://compte:mdp-invente-2c8f"
            "@proxy.example.org/  # note\n"
        )
        verification = odoo_conf.verifier_texte(texte, 18)
        tout = json.dumps(verification.json()) + "".join(
            c.decrire() for c in verification.constats
        )
        for secret in ("mdp-invente-7d3e", "mdp-invente-2c8f", "cle-inventee"):
            self.assertNotIn(secret, tout)
        self.assertIn("https://***@proxy.example.org/", tout)
        self.assertEqual(len(verification.avertissements()), 2)

    def test_conversions_d_optparse(self):
        """Ce qu'optparse accepte passe ; « 08 » (octal) et « 2048MB »
        non, comme dans Odoo."""
        for valeur, refuse in (
            ("4", False),
            ("-1", False),
            ("0x10", False),
            ("1_000", False),
            ("True", False),
            ("false", False),
            ("TRUE", True),
            ("08", True),
            ("2048MB", True),
            ("", True),
            ("4.0", True),
        ):
            texte = f"[options]\nworkers = {valeur}\n"
            with self.subTest(valeur=valeur):
                self.assertEqual(refuse_par_odoo(texte, 18), refuse)
                verification = odoo_conf.verifier_texte(texte, 18)
                self.assertEqual(verification.refuse, refuse)

    def test_decimal(self):
        texte = "[options]\ntransient_age_limit = une heure\n"
        verification = odoo_conf.verifier_texte(texte, 18)
        self.assertEqual(codes(verification, "error"), ["float"])
        self.assertFalse(
            odoo_conf.verifier_texte(
                "[options]\ntransient_age_limit = 1e1\n", 18
            ).refuse
        )

    def test_types_selon_la_version(self):
        """Une option typée dans une version, texte ou inconnue dans une
        autre : refusée seulement là où Odoo la convertit."""
        for cle, valeur, refusee_dans in (
            ("longpolling_port", "x", (12, 13, 14, 15, 16)),
            ("gevent_port", "x", (16, 17, 18)),
            ("limit_memory_soft_gevent", "x", (18,)),
            ("db_replica_port", "x", (18,)),
            ("osv_memory_age_limit", "x", (12, 13, 14, 15, 16, 17)),
            ("transient_age_limit", "x", (14, 15, 16, 17, 18)),
            ("xmlrpc_port", "x", (12, 13, 14, 15, 16, 17, 18)),
        ):
            texte = f"[options]\n{cle} = {valeur}\n"
            for version in range(12, 19):
                with self.subTest(cle=cle, version=version):
                    attendu = version in refusee_dans
                    self.assertEqual(refuse_par_odoo(texte, version), attendu)
                    self.assertEqual(
                        odoo_conf.verifier_texte(texte, version).refuse,
                        attendu,
                    )

    def test_version_inconnue_types_communs(self):
        verification = odoo_conf.verifier_texte(
            "[options]\ngevent_port = x\nworkers = x\n"
        )
        self.assertEqual([c.cle for c in verification.erreurs()], ["workers"])
        self.assertIn("version_unknown", codes(verification, "info"))

    def test_default_s_applique_a_options(self):
        texte = "[DEFAULT]\nworkers = deux\n[options]\nhttp_port = 8069\n"
        self.assertTrue(refuse_par_odoo(texte, 18))
        self.assertEqual(codes(odoo_conf.verifier_texte(texte, 18), "error"), ["int"])


class TestNoms(unittest.TestCase):
    def test_longpolling_selon_la_version(self):
        texte = "[options]\nlongpolling_port = 8073\n"
        self.assertEqual(
            codes(odoo_conf.verifier_texte(texte, 18), "warning"),
            ["longpolling_ignored"],
        )
        self.assertIn("longpolling_alias", codes(odoo_conf.verifier_texte(texte, 16)))
        self.assertNotIn(
            "longpolling_alias", codes(odoo_conf.verifier_texte(texte, 15))
        )

    def test_ancien_nom_et_conflit(self):
        verification = odoo_conf.verifier_texte("[options]\nxmlrpc_port = 8069\n", 18)
        self.assertEqual(codes(verification, "info")[:1], ["old_name"])
        verification = odoo_conf.verifier_texte(
            "[options]\nhttp_port = 8069\nxmlrpc_port = 8070\n", 18
        )
        (avertissement,) = verification.avertissements()
        self.assertEqual(avertissement.code, "old_name_conflict")
        self.assertEqual(avertissement.valeurs["kept"], "xmlrpc_port")


class TestMemoire(unittest.TestCase):
    def test_limite_ecrite_en_mo(self):
        texte = "[options]\nworkers = 2\nlimit_memory_hard = 2560\n"
        verification = odoo_conf.verifier_texte(texte, 18)
        (erreur,) = verification.erreurs()
        self.assertEqual(erreur.code, "bytes")
        self.assertEqual(erreur.valeurs["bytes"], 2560 * MO)

    def test_zero_admis(self):
        texte = "[options]\nlimit_memory_hard = 0\n"
        self.assertEqual(odoo_conf.verifier_texte(texte, 18).erreurs(), [])

    def test_douce_au_dessus_de_la_dure(self):
        texte = (
            "[options]\nlimit_memory_soft = 3221225472\n"
            "limit_memory_hard = 2147483648\n"
        )
        self.assertEqual(
            codes(odoo_conf.verifier_texte(texte, 18), "warning"),
            ["soft_hard"],
        )

    def test_douce_trop_basse_avec_workers(self):
        texte = "[options]\nworkers = 2\nlimit_memory_soft = 671088640\n"
        self.assertIn("soft_low", codes(odoo_conf.verifier_texte(texte, 18), "warning"))
        sans_workers = texte.replace("workers = 2", "workers = 0")
        self.assertNotIn("soft_low", codes(odoo_conf.verifier_texte(sans_workers, 18)))

    def test_limites_gevent_en_18_seulement(self):
        texte = "[options]\nworkers = 2\n"
        constats = [
            c
            for c in odoo_conf.verifier_texte(texte, 18).infos()
            if c.code == "gevent_unset"
        ]
        self.assertEqual(len(constats), 1)
        self.assertIn("limit_memory_hard_gevent", constats[0].cle)
        self.assertNotIn("gevent_unset", codes(odoo_conf.verifier_texte(texte, 16)))


class TestConseils(unittest.TestCase):
    def conseils(self, texte, cpus, memoire):
        valeurs, _ = odoo_conf._valeurs_options(texte)
        return odoo_conf.conseiller(valeurs, cpus, memoire)

    def test_sans_ressources_aucun_conseil(self):
        self.assertEqual(self.conseils("[options]\n", None, 8192), [])
        self.assertEqual(self.conseils("[options]\n", 4, None), [])

    def test_workers_zero(self):
        (constat,) = self.conseils("[options]\n", 4, 16384)
        self.assertEqual(constat.code, "workers0")
        self.assertEqual(constat.niveau, "info")
        self.assertLessEqual(constat.valeurs["suggested"], 9)

    def test_trop_de_workers(self):
        codes_ = [c.code for c in self.conseils("[options]\nworkers = 12\n", 2, 65536)]
        self.assertIn("too_many", codes_)

    def test_memoire_trop_courte(self):
        constats = self.conseils("[options]\nworkers = 12\n", 8, 4096)
        codes_ = {c.code: c for c in constats}
        self.assertIn("memory_short", codes_)
        self.assertIn("memory_need", codes_)
        self.assertGreater(codes_["memory_short"].valeurs["ram_needed"], 4096)

    def test_limites_conseillees(self):
        constats = self.conseils("[options]\nworkers = 4\n", 4, 8192)
        (limites,) = [c for c in constats if c.code == "limits"]
        self.assertLess(limites.valeurs["soft"], limites.valeurs["hard"])
        self.assertEqual(limites.valeurs["hard_bytes"], limites.valeurs["hard"] * MO)

    def test_plan_memoire(self):
        plan = odoo_conf.plan_memoire(16384, 4, 2)
        self.assertFalse(plan.trop)
        self.assertGreaterEqual(plan.souple, plan.plancher)
        self.assertLess(plan.souple, plan.dure)
        plan = odoo_conf.plan_memoire(2048, 8, 2)
        self.assertTrue(plan.trop)
        self.assertEqual(plan.souple, plan.plancher)
        self.assertGreater(plan.ram_necessaire, 2048)

    def test_memoire_necessaire(self):
        self.assertEqual(odoo_conf.memoire_necessaire(100, 8192), 8192)
        self.assertGreater(odoo_conf.memoire_necessaire(20000, 8192), 20000)


class TestVersionsEtRessources(unittest.TestCase):
    def test_version_majeure(self):
        for texte, attendu in (
            ("18.0", 18),
            ("12.0\n", 12),
            (16, 16),
            ("11.0", None),
            ("19.0", None),
            ("", None),
            ("abc", None),
        ):
            with self.subTest(texte=texte):
                self.assertEqual(odoo_conf.version_majeure(texte), attendu)

    def test_version_instance(self):
        with tempfile.TemporaryDirectory() as dossier:
            self.assertIsNone(odoo_conf.version_instance(dossier))
            self.assertEqual(
                odoo_conf.version_instance(
                    dossier, ["/srv/exemple/odoo16.0/odoo/odoo-bin"]
                ),
                16,
            )
            with open(os.path.join(dossier, ".odoo-version"), "w") as f:
                f.write("17.0\n")
            self.assertEqual(
                odoo_conf.version_instance(
                    dossier, ["/srv/exemple/odoo16.0/odoo/odoo-bin"]
                ),
                17,
            )

    def test_ressources_hote(self):
        with tempfile.TemporaryDirectory() as dossier:
            chemin = os.path.join(dossier, "meminfo")
            with open(chemin, "w") as f:
                f.write("MemTotal:        8388608 kB\nMemFree: 1 kB\n")
            cpus, memoire = odoo_conf.ressources_hote(chemin)
            self.assertEqual(memoire, 8192)
            self.assertGreaterEqual(cpus, 1)
            self.assertIsNone(
                odoo_conf.ressources_hote(os.path.join(dossier, "absent"))[1]
            )

    def test_verifier_laisse_remonter_oserror(self):
        with self.assertRaises(OSError):
            odoo_conf.verifier("/nonexistent/exemple.conf", 18)


class FauxSysteme(occ.Systeme):
    """Un systemctl de théâtre pour l'unité `erplibre_exemple.service`
    dont le dossier de travail est `wd` ; ressources fixées."""

    def __init__(self, wd):
        super().__init__()
        self.wd = wd
        self.appels = []

    def lanceur(self, argv, timeout=60):
        self.appels.append(list(argv))
        if argv[:2] == ["systemctl", "show"]:
            return 0, (
                "LoadState=loaded\nActiveState=active\nUser=exemple\n"
                f"WorkingDirectory={self.wd}\n"
                "ExecStart={ path=/bin/bash ; argv[]=/bin/bash"
                f" {self.wd}/run.sh ; ignore_errors=no }}\n"
                "Environment=\n"
            )
        return 1, "commande inattendue"

    def ressources(self):
        return 4, 8192


class TestOutil(unittest.TestCase):
    def setUp(self):
        d = tempfile.TemporaryDirectory()
        self.addCleanup(d.cleanup)
        self.wd = d.name
        with open(os.path.join(self.wd, "run.sh"), "w") as f:
            f.write("#!/bin/bash\n")
        with open(os.path.join(self.wd, ".odoo-version"), "w") as f:
            f.write("18.0\n")

    def ecrire(self, texte, nom="config.conf"):
        chemin = os.path.join(self.wd, nom)
        with open(chemin, "w") as f:
            f.write(texte)
        return chemin

    def lancer(self, *argv):
        sortie, erreurs = io.StringIO(), io.StringIO()
        with contextlib.redirect_stderr(erreurs):
            code = occ.main(list(argv), FauxSysteme(self.wd), sortie)
        return code, sortie.getvalue(), erreurs.getvalue()

    def test_unite_et_fichier_valides(self):
        self.ecrire(VALIDES[18])
        code, sortie, _ = self.lancer("--service", "erplibre_exemple")
        self.assertEqual(code, occ.CODE_OK, sortie)
        self.assertIn(os.path.join(self.wd, "config.conf"), sortie)
        self.assertIn("erplibre_exemple.service", sortie)

    def test_doublon_rend_1(self):
        self.ecrire("[options]\nworkers = 2\nworkers = 3\n")
        code, sortie, _ = self.lancer("--service", "erplibre_exemple")
        self.assertEqual(code, occ.CODE_ERREUR)
        self.assertIn("workers", sortie)

    def test_json_anglais_et_stable(self):
        chemin = self.ecrire(
            "[options]\nworkers = 2\nlimit_memory_hard = 2560\n", "autre.conf"
        )
        code, sortie, _ = self.lancer("--file", chemin, "--json")
        self.assertEqual(code, occ.CODE_ERREUR)
        resume = json.loads(sortie)
        self.assertEqual(resume["tool"], "odoo_conf_check")
        self.assertEqual(resume["odoo_version"], 18)
        self.assertEqual(resume["host"], {"cpus": 4, "memory_mb": 8192})
        self.assertEqual(resume["summary"]["error"], 1)
        (erreur,) = [f for f in resume["findings"] if f["level"] == "error"]
        self.assertEqual(
            (erreur["code"], erreur["line"], erreur["key"]),
            ("bytes", 3, "limit_memory_hard"),
        )
        self.assertIn("bytes", erreur["message"])

    def test_version_et_ressources_de_la_ligne_de_commande(self):
        chemin = self.ecrire(
            "[options]\nlongpolling_port = 8072\nworkers = 2\n", "v16.conf"
        )
        code, sortie, _ = self.lancer(
            "--file",
            chemin,
            "--odoo-version",
            "16.0",
            "--cpus",
            "2",
            "--memory-mb",
            "4096",
            "--json",
        )
        self.assertEqual(code, occ.CODE_OK)
        resume = json.loads(sortie)
        self.assertEqual(resume["odoo_version"], 16)
        self.assertEqual(resume["host"], {"cpus": 2, "memory_mb": 4096})
        self.assertIn("longpolling_alias", [f["code"] for f in resume["findings"]])

    def test_fichier_absent_rend_2(self):
        code, _sortie, erreurs = self.lancer(
            "--file", os.path.join(self.wd, "absent.conf")
        )
        self.assertEqual(code, occ.CODE_REFUS)
        self.assertIn("absent.conf", erreurs)

    def test_fichier_illisible_conseille_sudo(self):
        if os.geteuid() == 0:
            self.skipTest("root lit tout")
        chemin = self.ecrire(VALIDES[18])
        os.chmod(chemin, 0)
        self.addCleanup(os.chmod, chemin, 0o600)
        code, _sortie, erreurs = self.lancer("--file", chemin)
        self.assertEqual(code, occ.CODE_REFUS)
        self.assertIn("sudo", erreurs)

    def test_sans_configuration_rend_2(self):
        code, _sortie, erreurs = self.lancer("--service", "erplibre_exemple")
        self.assertEqual(code, occ.CODE_REFUS)
        self.assertIn("--file", erreurs)

    def test_file_et_service_exclusifs(self):
        with (
            contextlib.redirect_stderr(io.StringIO()),
            self.assertRaises(SystemExit) as fin,
        ):
            occ.analyser(["--file", "/var/tmp/e.conf", "--service", "x"])
        self.assertEqual(fin.exception.code, 2)

    def test_lecture_seule(self):
        chemin = self.ecrire("[options]\nworkers = 2 # deux\n")
        avant = os.stat(chemin)
        listing = sorted(os.listdir(self.wd))
        self.assertEqual(self.lancer("--file", chemin)[0], occ.CODE_ERREUR)
        apres = os.stat(chemin)
        self.assertEqual(
            (apres.st_mtime_ns, apres.st_size),
            (avant.st_mtime_ns, avant.st_size),
        )
        self.assertEqual(sorted(os.listdir(self.wd)), listing)


class SystemeEcriture(FauxSysteme):
    """L'unité de `FauxSysteme` (ExecStart remplaçable), lue sous root ;
    psql de théâtre (`installes` : {base: noms}, None pour une base qui ne
    se lit pas) ; terminal et réponses fixés ; horodatage figé."""

    def __init__(self, wd, installes=None, interactif=False, reponses=()):
        super().__init__(wd)
        self.installes = installes or {}
        self.interactif = interactif
        self.reponses = list(reponses)
        self.questions = []
        self.requetes = []
        self.execstart = f"/bin/bash {wd}/run.sh"

    def lanceur(self, argv, timeout=60):
        self.appels.append(list(argv))
        if argv[:2] == ["systemctl", "show"]:
            return 0, (
                "LoadState=loaded\nActiveState=active\nUser=exemple\n"
                f"WorkingDirectory={self.wd}\n"
                f"ExecStart={{ path=/bin/bash ; argv[]={self.execstart} ;"
                " ignore_errors=no }\nEnvironment=\n"
            )
        return 1, "commande inattendue"

    def euid(self):
        return 0

    def requete(self, argv, env, delai=0):
        self.requetes.append(list(argv))
        base = argv[argv.index("-d") + 1]
        if argv[-1] == odoo_conf_check_postgres().REQUETE_BASES:
            return 0, "".join(f"{nom}\n" for nom in self.installes), ""
        noms = self.installes.get(base)
        if noms is None:
            return 2, "", "connexion refusée"
        modules = {nom: "18.0.1.0" for nom in noms}
        return 0, json.dumps({"modules": modules}) + "\n", ""

    def confirmer(self, question):
        self.questions.append(question)
        return self.reponses.pop(0) if self.reponses else False

    def horodatage(self):
        return "20990101-000000"


def odoo_conf_check_postgres():
    from script.lib_ops import postgres

    return postgres


class TestEcriture(unittest.TestCase):
    """`--preload` et `--trim` : simulation par défaut, question au
    terminal, `--yes`, copie `.bak` d'abord, refus sans rien écrire.
    Arbre d'addons, bases et noms de modules inventés."""

    PRECHARGEMENT = occ.addons_path.PRECHARGEMENT

    def setUp(self):
        d = tempfile.TemporaryDirectory()
        self.addCleanup(d.cleanup)
        self.wd = d.name
        with open(os.path.join(self.wd, "run.sh"), "w") as f:
            f.write("#!/bin/bash\n")
        with open(os.path.join(self.wd, ".odoo-version"), "w") as f:
            f.write("18.0\n")
        self.chemins = {}
        for dossier, modules in (
            ("noyau", ("web",)),
            ("depot_a", ("module_a1",)),
            ("depot_b", ("module_b1",)),
            ("erplibre_addons", (self.PRECHARGEMENT,)),
        ):
            chemin = os.path.join(self.wd, dossier)
            for module in modules:
                os.makedirs(os.path.join(chemin, module))
                with open(os.path.join(chemin, module, "__manifest__.py"), "w") as f:
                    f.write("{}")
            self.chemins[dossier] = chemin
        valeur = ",".join(
            self.chemins[n] for n in ("noyau", "depot_a", "depot_b", "erplibre_addons")
        )
        self.texte = (
            "[options]\n; commentaire gardé\nhttp_port = 8069\n"
            f"addons_path = {valeur}\ndb_name = exemple_db\n"
        )
        self.conf = os.path.join(self.wd, "config.conf")
        with open(self.conf, "w") as f:
            f.write(self.texte)
        os.chmod(self.conf, 0o640)
        self.installes = {"exemple_db": ["base", "web", "module_a1"]}

    def lancer(self, *argv, systeme=None):
        self.systeme = systeme or SystemeEcriture(self.wd, self.installes)
        if "--file" not in argv:
            argv += ("--service", "erplibre_exemple")
        sortie, erreurs = io.StringIO(), io.StringIO()
        with contextlib.redirect_stderr(erreurs):
            code = occ.main(list(argv), self.systeme, sortie)
        return code, sortie.getvalue(), erreurs.getvalue()

    def lu(self):
        with open(self.conf) as f:
            return f.read()

    def copies(self):
        return sorted(n for n in os.listdir(self.wd) if ".bak-" in n)

    def test_sans_terminal_rien_n_est_ecrit(self):
        code, sortie, _ = self.lancer("--preload", "--trim")
        self.assertEqual(code, occ.CODE_OK, sortie)
        self.assertEqual(self.lu(), self.texte)
        self.assertEqual(self.copies(), [])
        self.assertIn(self.chemins["depot_b"], sortie)
        self.assertIn(
            occ.t("Not written: confirm on a terminal, or give --yes."),
            sortie,
        )

    def test_simulation_au_terminal_sans_question(self):
        systeme = SystemeEcriture(self.wd, self.installes, interactif=True)
        code, sortie, _ = self.lancer("--trim", "--dry-run", systeme=systeme)
        self.assertEqual(code, occ.CODE_OK)
        self.assertEqual(systeme.questions, [])
        self.assertEqual(self.lu(), self.texte)
        self.assertIn(occ.t("Simulation: nothing was written."), sortie)

    def test_yes_ecrit_apres_une_copie(self):
        code, sortie, _ = self.lancer("--preload", "--trim", "--yes")
        self.assertEqual(code, occ.CODE_OK, sortie)
        (copie,) = self.copies()
        self.assertEqual(copie, "config.conf.bak-20990101-000000")
        with open(os.path.join(self.wd, copie)) as f:
            self.assertEqual(f.read(), self.texte)
        valeurs = options_strictes(self.lu())
        self.assertEqual(
            valeurs["addons_path"].split(","),
            [self.chemins[n] for n in ("noyau", "depot_a", "erplibre_addons")],
        )
        self.assertEqual(
            valeurs["server_wide_modules"], f"base,web,{self.PRECHARGEMENT}"
        )
        self.assertIn("; commentaire gardé\n", self.lu())
        self.assertEqual(os.stat(self.conf).st_mode & 0o777, 0o640)
        self.assertEqual(os.stat(os.path.join(self.wd, copie)).st_mode & 0o777, 0o640)
        self.assertNotIn(".odoo_conf_check-", " ".join(os.listdir(self.wd)))
        # Déjà à jour : rien de plus, aucune nouvelle copie.
        code, sortie, _ = self.lancer("--preload", "--trim", "--yes")
        self.assertEqual(code, occ.CODE_OK)
        self.assertEqual(len(self.copies()), 1)
        self.assertIn(
            occ.t("{path} is already up to date: nothing to write.").format(
                path=self.conf
            ),
            sortie,
        )

    def test_question_au_terminal(self):
        for reponse, ecrit in ((False, False), (True, True)):
            with self.subTest(reponse=reponse):
                systeme = SystemeEcriture(self.wd, self.installes, True, [reponse])
                code, _sortie, _ = self.lancer("--preload", systeme=systeme)
                self.assertEqual(code, occ.CODE_OK)
                self.assertEqual(len(systeme.questions), 1)
                self.assertEqual(self.lu() != self.texte, ecrit)
                self.assertEqual(bool(self.copies()), ecrit)
                # --preload seul ne lit aucune base.
                self.assertEqual(systeme.requetes, [])

    def test_trim_ne_touche_ni_noyau_ni_server_wide_ni_absent(self):
        absent = os.path.join(self.wd, "absent")
        texte = self.texte.replace(
            "addons_path = ",
            f"server_wide_modules = base,web,module_b1\naddons_path = {absent},",
        )
        with open(self.conf, "w") as f:
            f.write(texte)
        self.installes = {"exemple_db": ["base"]}
        code, sortie, _ = self.lancer("--trim", "--yes")
        self.assertEqual(code, occ.CODE_OK, sortie)
        self.assertEqual(
            options_strictes(self.lu())["addons_path"].split(","),
            [
                absent,
                self.chemins["noyau"],
                self.chemins["depot_b"],
                self.chemins["erplibre_addons"],
            ],
        )

    def test_trim_refuse_a_l_aveugle(self):
        # Une base illisible peut se lire sous sudo (code 2) ; un module
        # installé hors de tout dossier, aucun compte n'y change rien.
        for installes, attendu in (
            ({"exemple_db": None}, occ.CODE_REFUS),
            (
                {"exemple_db": ["base", "web", "module_disparu"]},
                occ.CODE_REFUS_ECRITURE,
            ),
        ):
            with self.subTest(installes=installes):
                self.installes = installes
                code, _sortie, erreurs = self.lancer("--trim", "--yes")
                self.assertEqual(code, attendu)
                self.assertEqual(self.lu(), self.texte)
                self.assertEqual(self.copies(), [])
                self.assertIn(occ.t("Nothing was written.").rstrip("."), erreurs)

    def test_refus_de_la_ligne_de_commande_de_l_unite(self):
        for option, argv in (
            ("--preload", "--load=base,web"),
            ("--trim", f"--addons-path={self.chemins['noyau']}"),
        ):
            with self.subTest(option=option):
                systeme = SystemeEcriture(self.wd, self.installes)
                systeme.execstart += " " + argv
                code, _sortie, erreurs = self.lancer(option, "--yes", systeme=systeme)
                self.assertEqual(code, occ.CODE_REFUS_ECRITURE)
                self.assertIn(argv.split("=")[0], erreurs)
                self.assertEqual(self.lu(), self.texte)

    def test_preload_refuse_avant_odoo_16_ou_sans_le_module(self):
        code, _sortie, erreurs = self.lancer(
            "--preload", "--yes", "--odoo-version", "15"
        )
        self.assertEqual(code, occ.CODE_REFUS_ECRITURE)
        self.assertIn("15", erreurs)
        texte = self.texte.replace("," + self.chemins["erplibre_addons"], "")
        with open(self.conf, "w") as f:
            f.write(texte)
        code, _sortie, erreurs = self.lancer("--preload", "--yes")
        self.assertEqual(code, occ.CODE_REFUS_ECRITURE)
        self.assertIn(self.PRECHARGEMENT, erreurs)
        self.assertEqual(self.lu(), texte)

    def test_fichier_en_erreur_jamais_ecrit(self):
        texte = self.texte + "workers = 2\nworkers = 3\n"
        with open(self.conf, "w") as f:
            f.write(texte)
        code, sortie, _ = self.lancer("--preload", "--yes")
        self.assertEqual(code, occ.CODE_ERREUR)
        self.assertEqual(self.lu(), texte)
        self.assertEqual(self.copies(), [])
        self.assertIn(
            occ.t(
                "--preload and --trim write a file without error only: fix"
                " it first. Nothing was written."
            ),
            sortie,
        )

    def test_fichier_modifie_depuis_la_lecture(self):
        modification = occ.preparer_modification(
            types.SimpleNamespace(preload=True, trim=False),
            self.conf,
            18,
            None,
            None,
        )
        with open(self.conf, "a") as f:
            f.write("workers = 2\n")
        with self.assertRaises(occ.Refus):
            occ.ecrire(modification, 18, SystemeEcriture(self.wd))
        self.assertEqual(self.copies(), [])
        self.assertIn("workers = 2", self.lu())

    def test_cles_indentees_gardees(self):
        """Des clés indentées, que configparser lit comme des clés : la
        clé ajoutée prend leur retrait, et chaque autre clé garde sa
        valeur."""
        texte = "".join(
            "  " + ligne if ligne and not ligne.startswith(("[", ";")) else ligne
            for ligne in self.texte.splitlines(True)
        )
        with open(self.conf, "w") as f:
            f.write(texte)
        code, sortie, _ = self.lancer("--preload", "--trim", "--yes")
        self.assertEqual(code, occ.CODE_OK, sortie)
        avant, apres = options_strictes(texte), options_strictes(self.lu())
        self.assertEqual(
            apres.pop("server_wide_modules"), f"base,web,{self.PRECHARGEMENT}"
        )
        self.assertEqual(
            apres.pop("addons_path").split(","),
            [self.chemins[n] for n in ("noyau", "depot_a", "erplibre_addons")],
        )
        avant.pop("addons_path")
        self.assertEqual(apres, avant)

    def test_texte_qui_changerait_une_autre_cle_refuse(self):
        modification = occ.preparer_modification(
            types.SimpleNamespace(preload=True, trim=False),
            self.conf,
            18,
            None,
            None,
        )
        for nouveau in (
            modification.nouveau.replace("exemple_db", "autre_db"),
            modification.nouveau + "workers = deux\n",
        ):
            with self.subTest(nouveau=nouveau):
                modification.nouveau = nouveau
                with self.assertRaises(occ.RefusEcriture):
                    occ.ecrire(modification, 18, SystemeEcriture(self.wd))
                self.assertEqual(self.lu(), self.texte)
                self.assertEqual(self.copies(), [])

    def test_fichier_hors_utf8_jamais_reecrit(self):
        brut = self.texte.replace("commentaire gardé", "mot de passe é")
        brut = brut.encode("latin-1")
        with open(self.conf, "wb") as f:
            f.write(brut)
        code, _sortie, erreurs = self.lancer("--preload", "--yes")
        self.assertEqual(code, occ.CODE_REFUS_ECRITURE)
        with open(self.conf, "rb") as f:
            self.assertEqual(f.read(), brut)
        self.assertEqual(self.copies(), [])
        self.assertIn(
            occ.t(
                "{path} is not valid UTF-8: rewriting it would change the"
                " bytes that do not decode. Nothing was written."
            ).format(path=self.conf),
            erreurs,
        )

    def test_lien_au_nom_de_la_copie_jamais_suivi(self):
        """Un lien posé d'avance au nom prévisible de la copie : refus,
        la cible du lien et le fichier restent tels quels."""
        cible = os.path.join(self.wd, "cible_exemple")
        with open(cible, "w") as f:
            f.write("intact\n")
        os.chmod(cible, 0o600)
        lien = self.conf + ".bak-20990101-000000"
        os.symlink(cible, lien)
        code, sortie, _ = self.lancer("--preload", "--yes")
        self.assertEqual(code, occ.CODE_REFUS_ECRITURE)
        with open(cible) as f:
            self.assertEqual(f.read(), "intact\n")
        self.assertEqual(os.stat(cible).st_mode & 0o777, 0o600)
        self.assertTrue(os.path.islink(lien))
        self.assertEqual(self.lu(), self.texte)
        self.assertNotIn(".odoo_conf_check-", " ".join(os.listdir(self.wd)))
        self.assertIn(
            occ.t(
                "{backup} already exists: the copy is never written over"
                " an existing name. Nothing was written."
            ).format(backup=lien),
            sortie,
        )

    def test_fichier_en_lien_ecrit_a_sa_cible(self):
        """Le fichier que lit l'unité est un lien : sa cible est écrite et
        copiée à côté d'elle, le lien reste un lien."""
        reel = os.path.join(self.wd, "reel")
        os.makedirs(reel)
        cible = os.path.join(reel, "config.conf")
        os.replace(self.conf, cible)
        os.symlink(cible, self.conf)
        code, sortie, _ = self.lancer("--preload", "--yes")
        self.assertEqual(code, occ.CODE_OK, sortie)
        self.assertTrue(os.path.islink(self.conf))
        self.assertEqual(
            options_strictes(self.lu())["server_wide_modules"],
            f"base,web,{self.PRECHARGEMENT}",
        )
        self.assertEqual(self.copies(), [])
        self.assertEqual(
            sorted(os.listdir(reel)),
            ["config.conf", "config.conf.bak-20990101-000000"],
        )
        with open(cible + ".bak-20990101-000000") as f:
            self.assertEqual(f.read(), self.texte)

    def test_trim_qui_viderait_l_addons_path_refuse(self):
        texte = self.texte.replace(
            "addons_path = " + options_strictes(self.texte)["addons_path"],
            "addons_path = " + self.chemins["depot_b"],
        )
        with open(self.conf, "w") as f:
            f.write(texte)
        self.installes = {"exemple_db": ["base"]}
        code, _sortie, erreurs = self.lancer("--trim", "--yes")
        self.assertEqual(code, occ.CODE_REFUS_ECRITURE)
        self.assertEqual(self.lu(), texte)
        self.assertEqual(self.copies(), [])
        self.assertIn(
            occ.t(
                "--trim would leave addons_path empty in {path}. Nothing was written."
            ).format(path=self.conf),
            erreurs,
        )

    def test_file_avec_preload(self):
        code, _sortie, _ = self.lancer("--file", self.conf, "--preload", "--yes")
        self.assertEqual(code, occ.CODE_OK)
        self.assertEqual(
            options_strictes(self.lu())["server_wide_modules"],
            f"base,web,{self.PRECHARGEMENT}",
        )

    def test_json_changes_en_anglais(self):
        code, sortie, _ = self.lancer("--trim", "--json")
        self.assertEqual(code, occ.CODE_OK)
        changes = json.loads(sortie)["changes"]
        self.assertEqual(changes["removed_paths"], [self.chemins["depot_b"]])
        self.assertTrue(changes["changed"])
        self.assertFalse(changes["written"])
        self.assertEqual(changes["addons_path"]["databases"], ["exemple_db"])
        self.assertEqual(self.lu(), self.texte)
        code, sortie, _ = self.lancer("--trim", "--json", "--yes")
        changes = json.loads(sortie)["changes"]
        self.assertTrue(changes["written"])
        self.assertTrue(changes["backup"].endswith(".bak-20990101-000000"))

    def test_options_refusees_par_le_parseur(self):
        for argv in (
            ["--file", self.conf, "--trim"],
            ["--yes"],
        ):
            with (
                self.subTest(argv=argv),
                contextlib.redirect_stderr(io.StringIO()),
                self.assertRaises(SystemExit) as fin,
            ):
                occ.analyser(argv)
            self.assertEqual(fin.exception.code, 2)


def options_strictes(texte):
    parser = configparser.RawConfigParser()
    parser.read_string(texte)
    return dict(parser.items("options"))


if __name__ == "__main__":
    unittest.main()
