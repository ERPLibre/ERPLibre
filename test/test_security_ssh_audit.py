#!/usr/bin/env python3
# © 2026 TechnoLibre (http://www.technolibre.ca)
# License AGPL-3.0 or later (http://www.gnu.org/licenses/agpl)

"""ssh-audit de TODO › Execute › Security.

ssh-audit n'est jamais lancé : les commandes se vérifient en listes
d'arguments, et l'audit du menu est simulé par un lanceur qui écrit un JSON
fictif là où ssh-audit l'aurait écrit. Les JSON ci-dessous sont inventés,
dans la forme de ssh-audit 3.x (et 2.x pour l'ancien format) ; les hôtes
portent le domaine réservé `.invalid`.
"""

import datetime
import io
import json
import os
import shutil
import stat
import tempfile
import unittest
from contextlib import redirect_stdout
from unittest.mock import patch

from script.todo import security_ssh_audit as sa
from script.todo import security_tools

HOTE = "serveur-audit-fictif.invalid"

AUDIT = {
    "additional_notes": ["Note supplémentaire inventée."],
    "banner": {
        "comments": "Distribution-fictive",
        "protocol": "2.0",
        "raw": "SSH-2.0-OpenSSH_9.2p1 Distribution-fictive",
        "software": "OpenSSH_9.2p1",
    },
    "compression": ["none", "zlib@openssh.com"],
    "cves": [],
    "enc": [
        {
            "algorithm": "chacha20-poly1305@openssh.com",
            "notes": {
                "info": ["available since OpenSSH 6.5"],
                "warn": ["vulnerable to the Terrapin attack"],
            },
        },
        {
            "algorithm": "aes256-gcm@openssh.com",
            "notes": {"info": ["available since OpenSSH 6.2"]},
        },
        {
            "algorithm": "aes128-cbc",
            "notes": {"fail": ["using broken CBC mode"], "info": [None]},
        },
    ],
    "fingerprints": [
        {"hash": "empreinte-fictive", "hash_alg": "SHA256", "hostkey": "x"}
    ],
    "kex": [
        {"algorithm": "curve25519-sha256", "notes": {"info": ["ok"]}},
        {
            "algorithm": "diffie-hellman-group14-sha1",
            "notes": {"fail": ["using broken SHA-1 hash algorithm"]},
        },
        {"algorithm": "kex-strict-s-v00@openssh.com", "notes": {}},
    ],
    "key": [
        {"algorithm": "ssh-ed25519", "notes": {"info": ["ok"]}},
        {
            "algorithm": "ssh-rsa",
            "keysize": 3072,
            "notes": {"fail": ["using broken SHA-1 hash algorithm"]},
        },
    ],
    "mac": [
        {"algorithm": "hmac-sha2-256-etm@openssh.com", "notes": {}},
        {
            "algorithm": "hmac-sha1",
            "notes": {"warn": ["using weak hashing algorithm"]},
        },
    ],
    "recommendations": {
        "critical": {
            "del": {
                "enc": [{"name": "aes128-cbc", "notes": ""}],
                "kex": [{"name": "diffie-hellman-group14-sha1", "notes": ""}],
                "key": [{"name": "ssh-rsa", "notes": ""}],
            }
        },
        "warning": {
            "del": {"mac": [{"name": "hmac-sha1", "notes": ""}]},
            "chg": {
                "kex": [
                    {
                        "name": "diffie-hellman-group-exchange-sha256",
                        "notes": "increase modulus size to 3072 bits",
                    }
                ]
            },
        },
        "informational": {
            "add": {"kex": [{"name": "mlkem768x25519-sha256", "notes": ""}]}
        },
    },
    "target": f"{HOTE}:22",
}

# Le même serveur, après correction des CBC et de SHA-1, avec un nouveau
# chiffrement en avertissement.
AUDIT_SUIVANT = dict(
    AUDIT,
    enc=[
        AUDIT["enc"][0],
        {
            "algorithm": "aes128-ctr",
            "notes": {"warn": ["note inventée pour le test"]},
        },
    ],
    kex=[AUDIT["kex"][0]],
)

# Forme 2.x : `enc` et `mac` sont des noms, le protocole une liste.
AUDIT_2X = {
    "banner": {"protocol": [2, 0], "raw": "SSH-2.0-dropbear", "software": ""},
    "enc": ["aes128-ctr"],
    "mac": ["hmac-sha1"],
    "kex": [{"algorithm": "curve25519-sha256"}],
    "key": [{"algorithm": "ssh-ed25519"}],
    "target": f"{HOTE}:2222",
}

POLITIQUE = {
    "errors": [
        {
            "actual": ["aes128-cbc", "aes256-gcm@openssh.com"],
            "expected_optional": [""],
            "expected_required": ["aes256-gcm@openssh.com"],
            "mismatched_field": "Ciphers",
        }
    ],
    "host": HOTE,
    "passed": False,
    "policy": "Politique fictive (version 1)",
    "port": 22,
    "warnings": [],
}

SORTIE_L = """\x1b[0;36m
Server policies:
\x1b[0m
  * "Politique fictive (version 1)"
  * "Autre politique fictive (version 4)"

Client policies:

  * "Politique cliente fictive (version 2)"

Hint: Use -P and provide the full name of a policy to run a policy scan.
"""

AIDE = """usage: ssh-audit [-h] [-4] [-6] [-j] [-p N] [host]

# ssh-audit v3.9.0, https://github.com/jtesta/ssh-audit
"""


class TestInstallation(unittest.TestCase):
    def test_le_paquet_porte_le_nom_du_binaire_partout(self):
        for famille in sa.todo_install.FAMILIES:
            self.assertEqual(sa.INSTALLATION.paquets[famille], ["ssh-audit"])
        self.assertEqual(sa.INSTALLATION.brew, "ssh-audit")
        self.assertEqual(sa.INSTALLATION.pip, "ssh-audit")
        self.assertIsNone(sa.INSTALLATION.release)

    def test_epel_sur_une_derivee_de_rhel_seulement(self):
        (etape,) = sa.plan_epel(famille="dnf", os_id="rocky")
        self.assertEqual(etape[-1], "epel-release")
        self.assertEqual(sa.plan_epel(famille="dnf", os_id="fedora"), [])
        self.assertEqual(sa.plan_epel(famille="apt-get", os_id="rocky"), [])

    def test_version_lue_dans_l_aide(self):
        self.assertEqual(sa.version_depuis_aide(AIDE), (3, 9, 0))
        self.assertEqual(
            sa.version_depuis_aide("# ssh-audit.py v2.5.0, https://x\n"),
            (2, 5, 0),
        )
        self.assertIsNone(sa.version_depuis_aide("rien ici 1.2.3"))

    def test_version_lue_dans_une_aide_en_couleur(self):
        aide = "\x1b[0;36m# ssh-audit v3.3.0, https://x\x1b[0m\n"
        self.assertEqual(sa.version_depuis_aide(aide), (3, 3, 0))

    def test_le_venv_dedie_passe_avant_le_path(self):
        tmp = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, tmp)
        dossier = os.path.join(tmp, security_tools.NOM_VENV, "bin")
        os.makedirs(dossier)
        chemin = os.path.join(dossier, "ssh-audit")
        with open(chemin, "w") as f:
            f.write("#!/bin/sh\n")
        os.chmod(chemin, 0o755)
        trouve = sa.trouver_binaire(
            base=tmp, which=lambda nom: "/usr/bin/" + nom
        )
        self.assertEqual(trouve, chemin)
        self.assertTrue(sa.dans_le_venv(trouve, base=tmp))
        self.assertFalse(sa.dans_le_venv("/usr/bin/ssh-audit", base=tmp))


class TestCible(unittest.TestCase):
    def test_formes_acceptees(self):
        self.assertEqual(sa.analyser_cible(HOTE), (HOTE, 22))
        self.assertEqual(sa.analyser_cible(f"{HOTE}:2222"), (HOTE, 2222))
        self.assertEqual(sa.analyser_cible("[a:b:c]:2200"), ("a:b:c", 2200))
        self.assertEqual(sa.analyser_cible("a:b:c%zone"), ("a:b:c%zone", 22))

    def test_formes_refusees(self):
        for texte in (
            "",
            "-oProxyCommand=x",
            "--help",
            f"{HOTE} -p 1",
            f"{HOTE}:0",
            f"{HOTE}:65536",
            f"{HOTE}:abc",
            "hote;id",
            "a/b",
            "[a:b:c]:99999",
        ):
            with self.assertRaises(ValueError, msg=texte):
                sa.analyser_cible(texte)

    def test_port(self):
        self.assertEqual(sa.port_valide(""), 22)
        self.assertEqual(sa.port_valide("2222"), 2222)
        for texte in ("0", "65536", "-1", "22a"):
            self.assertIsNone(sa.port_valide(texte), texte)

    def test_hote_port_met_l_ipv6_entre_crochets(self):
        self.assertEqual(sa.hote_port("a:b:c", 22), "[a:b:c]:22")
        self.assertEqual(sa.hote_port(HOTE, 22), f"{HOTE}:22")

    def test_alias_lus_dans_la_configuration(self):
        tmp = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, tmp)
        chemin = os.path.join(tmp, "config")
        with open(chemin, "w") as f:
            f.write(
                "Host alias-fictif autre-fictif\n  HostName x\n"
                "host\talias-fictif\nHost * !nie-fictif\n"
            )
        self.assertEqual(
            sa.alias_ssh(chemin), ["alias-fictif", "autre-fictif"]
        )
        self.assertEqual(sa.alias_ssh(os.path.join(tmp, "absent")), [])

    def test_ssh_g_et_rebond(self):
        directives = sa.lire_ssh_g(
            f"user moi\nhostname {HOTE}\nport 2201\nproxyjump none\n"
        )
        self.assertEqual(sa.rebond(directives), "")
        self.assertEqual(
            sa.cible_depuis_ssh_g(directives, "alias-fictif"), (HOTE, 2201)
        )
        avec_rebond = sa.lire_ssh_g(
            "hostname cible-fictive.invalid\nproxyjump bastion-fictif\n"
        )
        self.assertEqual(sa.rebond(avec_rebond), "bastion-fictif")
        self.assertEqual(
            sa.rebond(sa.lire_ssh_g("proxycommand nc %h %p\n")), "nc %h %p"
        )

    def test_ssh_g_illisible(self):
        with self.assertRaises(ValueError):
            sa.cible_depuis_ssh_g({"hostname": "-x", "port": "22"}, "a")
        with self.assertRaises(ValueError):
            sa.cible_depuis_ssh_g({"hostname": HOTE, "port": "0"}, "a")


class TestCommande(unittest.TestCase):
    def test_audit_simple_en_liste(self):
        self.assertEqual(
            sa.commande_audit("/x/ssh-audit", HOTE, 2222),
            ["/x/ssh-audit", "-j", "-p", "2222", "--", HOTE],
        )

    def test_saut_du_debit_et_politique(self):
        commande = sa.commande_audit(
            "ssh-audit",
            "a:b:c",
            22,
            sauter_debit=True,
            politique="Politique fictive (version 1)",
        )
        self.assertIn("--skip-rate-test", commande)
        self.assertEqual(
            commande[commande.index("-P") + 1],
            "Politique fictive (version 1)",
        )
        self.assertEqual(commande[-2:], ["--", "a:b:c"])

    def test_arguments_lus_comme_options_refuses(self):
        with self.assertRaises(ValueError):
            sa.commande_audit("ssh-audit", "-oX", 22)
        with self.assertRaises(ValueError):
            sa.commande_audit("ssh-audit", HOTE, 0)
        with self.assertRaises(ValueError):
            sa.commande_audit("ssh-audit", HOTE, 22, politique="-L")

    def test_politiques_serveur_seulement(self):
        self.assertEqual(
            sa.politiques_depuis_sortie(SORTIE_L),
            [
                "Politique fictive (version 1)",
                "Autre politique fictive (version 4)",
            ],
        )

    def test_json_extrait_malgre_une_ligne_de_diagnostic(self):
        texte = "diagnostic inventé\n" + json.dumps(AUDIT) + "\n"
        self.assertEqual(sa.extraire_json(texte)["target"], f"{HOTE}:22")
        self.assertEqual(
            sa.extraire_json(json.dumps([POLITIQUE]))["host"], HOTE
        )
        with self.assertRaises(ValueError):
            sa.extraire_json("-- connexion refusée --")

    def test_codes_de_sortie(self):
        attendus = {
            0: "nothing to report",
            1: "connection error, or crash of ssh-audit",
            2: "warnings found",
            3: "failures found, or policy not met",
            127: "ssh-audit could not be started",
            255: "usage error or crash of ssh-audit",
        }
        for code, texte in attendus.items():
            self.assertEqual(sa.libelle_code(code), sa.t(texte), code)

    def test_un_audit_incomplet_n_est_pas_garde(self):
        sans_kex = {"banner": {}, "target": f"{HOTE}:22"}
        self.assertFalse(sa.audit_complet(AUDIT, sa.NOM_JSON, 1))
        self.assertFalse(sa.audit_complet(AUDIT, sa.NOM_JSON, 255))
        self.assertFalse(sa.audit_complet(sans_kex, sa.NOM_JSON, 0))
        self.assertTrue(sa.audit_complet(AUDIT, sa.NOM_JSON, 3))
        self.assertFalse(sa.audit_complet(AUDIT, sa.NOM_POLITIQUE, 3))
        self.assertTrue(sa.audit_complet(POLITIQUE, sa.NOM_POLITIQUE, 3))

    def test_le_diagnostic_ecarte_le_json(self):
        texte = json.dumps(AUDIT) + "\n[exception] erreur inventée\n"
        self.assertEqual(sa.diagnostic(texte), "[exception] erreur inventée")


class TestAudit(unittest.TestCase):
    def setUp(self):
        self.audit = sa.Audit(AUDIT, dossier="/x/20260102-030405_cible")

    def test_en_tete(self):
        self.assertEqual(self.audit.cible, f"{HOTE}:22")
        self.assertEqual(self.audit.logiciel, "OpenSSH_9.2p1")
        self.assertEqual(self.audit.protocole, "2.0")
        self.assertEqual(self.audit.version_openssh, (9, 2))
        self.assertEqual(self.audit.nom, "20260102-030405_cible")
        self.assertTrue(self.audit.a_des_notes)

    def test_comptes_par_categorie(self):
        self.assertEqual(
            self.audit.comptes(),
            [
                ("kex", 3, 1, 0),
                ("key", 2, 1, 0),
                ("enc", 3, 1, 1),
                ("mac", 2, 0, 1),
            ],
        )

    def test_les_notes_vides_sont_ecartees(self):
        textes = [n.texte for n in self.audit.notes]
        self.assertNotIn(None, textes)
        self.assertEqual(len(self.audit.problemes), 5)

    def test_recommandations_du_plus_grave_au_plus_leger(self):
        recos = self.audit.recommandations
        self.assertEqual(
            [(r.niveau, r.action, r.categorie) for r in recos],
            [
                ("critical", "del", "kex"),
                ("critical", "del", "key"),
                ("critical", "del", "enc"),
                ("warning", "del", "mac"),
                ("warning", "chg", "kex"),
                ("informational", "add", "kex"),
            ],
        )

    def test_ancien_format(self):
        audit = sa.Audit(AUDIT_2X)
        self.assertEqual(audit.protocole, "2.0")
        self.assertEqual(audit.algorithmes("enc"), [("aes128-ctr", {})])
        self.assertFalse(audit.a_des_notes)
        self.assertEqual(audit.recommandations, [])
        self.assertFalse(audit.a_des_recommandations)
        self.assertIsNone(audit.version_openssh)

    def test_valeurs_d_un_mauvais_type_ignorees(self):
        self.assertFalse(sa.Audit({"kex": 5}).a_des_notes)
        corrompu = {
            "recommendations": {"critical": {"del": {"enc": "aes128-cbc"}}}
        }
        self.assertEqual(sa.Audit(corrompu).recommandations, [])
        self.assertTrue(sa.Audit(corrompu).a_des_recommandations)

    def test_pas_de_sshd_config_hors_openssh(self):
        autre = json.loads(json.dumps(AUDIT))
        autre["banner"] = {"raw": "SSH-2.0-dropbear_2099.1", "software": ""}
        audit = sa.Audit(autre)
        self.assertIsNone(audit.version_openssh)
        self.assertEqual(sa.lignes_sshd(audit), [])
        texte = sa.en_markdown(audit)
        self.assertIn(sa.message_hors_openssh(), texte)
        self.assertNotIn("sshd -t", texte)

    def test_lignes_sshd_par_retrait_sur_openssh_recent(self):
        lignes = sa.lignes_sshd(self.audit)
        self.assertIn("KexAlgorithms -diffie-hellman-group14-sha1", lignes)
        self.assertIn("Ciphers -aes128-cbc", lignes)
        self.assertIn("MACs -hmac-sha1", lignes)
        # HostKeyAlgorithms : jamais de « - », la liste explicite.
        self.assertIn("HostKeyAlgorithms ssh-ed25519", lignes)
        self.assertTrue(
            any(
                l.startswith("# KexAlgorithms: diffie-hellman-group-ex")
                for l in lignes
            )
        )
        # L'ajout informatif ne produit aucune ligne.
        self.assertFalse(any("mlkem768x25519" in l for l in lignes))

    def test_lignes_sshd_explicites_avant_openssh_7_5(self):
        ancien = json.loads(json.dumps(AUDIT))
        ancien["banner"]["software"] = "OpenSSH_7.4p1"
        ancien["banner"]["raw"] = "SSH-2.0-OpenSSH_7.4p1"
        lignes = sa.lignes_sshd(sa.Audit(ancien))
        # La liste explicite écarte le pseudo-algorithme kex-strict.
        self.assertIn("KexAlgorithms curve25519-sha256", lignes)
        self.assertIn(
            "Ciphers chacha20-poly1305@openssh.com,aes256-gcm@openssh.com",
            lignes,
        )
        self.assertFalse(any(" -" in l for l in lignes if l[0] != "#"))

    def test_comparaison(self):
        ecart = sa.comparer(self.audit, sa.Audit(AUDIT_SUIVANT))
        self.assertEqual(
            [(n.algorithme, n.niveau) for n in ecart["apparus"]],
            [("aes128-ctr", "warn")],
        )
        self.assertEqual(
            sorted(n.algorithme for n in ecart["resolus"]),
            ["aes128-cbc", "diffie-hellman-group14-sha1"],
        )

    def test_markdown(self):
        texte = sa.en_markdown(self.audit)
        self.assertIn(f"{HOTE}:22", texte)
        self.assertIn("Ciphers -aes128-cbc", texte)
        self.assertIn("sshd -t", texte)
        self.assertEqual(texte.count("|---|---|---|---|---|"), 1)
        for avertissement in sa.avertissements_sshd(["Ciphers -x"]):
            self.assertIn(avertissement, texte)

    def test_la_mise_en_garde_du_retrait_suit_la_forme(self):
        self.assertEqual(len(sa.avertissements_sshd(["Ciphers -x"])), 3)
        self.assertEqual(len(sa.avertissements_sshd(["Ciphers a,b"])), 2)

    def test_markdown_d_un_audit_trop_ancien(self):
        texte = sa.en_markdown(sa.Audit(AUDIT_2X))
        self.assertIn(sa.message_sans_recommandations(), texte)

    def test_politique(self):
        politique = sa.AuditPolitique(POLITIQUE)
        self.assertFalse(politique.reussi)
        self.assertEqual(politique.cible, f"{HOTE}:22")
        (ecart,) = politique.ecarts
        self.assertEqual(ecart[0], "Ciphers")
        self.assertEqual(ecart[2], "")
        self.assertIn("aes128-cbc", ecart[3])


class TestCapture(unittest.TestCase):
    def test_la_sortie_standard_va_au_fichier_en_0600(self):
        tmp = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, tmp)
        fichier = os.path.join(tmp, sa.NOM_JSON)
        vus = []

        def lanceur(commande, stdout=None):
            vus.append(commande)
            stdout.write("{}")

            class _Fini:
                returncode = 2

            return _Fini()

        from script.todo import todo_journal

        with patch.object(todo_journal, "lancer_au_terminal", lanceur):
            code = sa.SshAuditMenuMixin()._ssh_audit_lancer_vers(
                ["ssh-audit", "-j", "--", HOTE], fichier
            )
        self.assertEqual(code, 2)
        self.assertEqual(vus, [["ssh-audit", "-j", "--", HOTE]])
        self.assertEqual(stat.S_IMODE(os.stat(fichier).st_mode), 0o600)
        with open(fichier) as f:
            self.assertEqual(f.read(), "{}")

    def test_un_lanceur_qui_echoue_rend_127(self):
        tmp = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, tmp)
        from script.todo import todo_journal

        def lanceur(commande, stdout=None):
            raise OSError("binaire absent")

        sortie = io.StringIO()
        with patch.object(
            todo_journal, "lancer_au_terminal", lanceur
        ), redirect_stdout(sortie):
            code = sa.SshAuditMenuMixin()._ssh_audit_lancer_vers(
                ["ssh-audit"], os.path.join(tmp, "x.json")
            )
        self.assertEqual(code, 127)


class _Menu(sa.SshAuditMenuMixin):
    def __init__(self, ecrit, sorties):
        self.ecrit = ecrit
        self.sorties = sorties
        self.commandes = []
        self.execute = None

    def _ssh_audit_lancer_vers(self, commande, fichier):
        self.commandes.append(commande)
        texte, code = self.ecrit
        with open(fichier, "w") as f:
            f.write(texte)
        return code

    def _ssh_audit_sortie(self, commande):
        self.commandes.append(commande)
        for cle, valeur in self.sorties.items():
            if cle in commande:
                return 0, valeur
        return 0, AIDE

    @staticmethod
    def _is_yes(reponse):
        return reponse.strip().lower() in ("y", "o")

    @staticmethod
    def _is_yes_default_yes(reponse):
        return reponse.strip().lower() in ("", "y", "o")


class TestLeMenu(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.tmp)
        for module, cible, valeur in (
            (security_tools, "racine", lambda: self.tmp),
            (sa, "trouver_binaire", lambda *a, **k: "/usr/bin/ssh-audit"),
        ):
            patcher = patch.object(module, cible, valeur)
            patcher.start()
            self.addCleanup(patcher.stop)

    def _lancer(self, appel, reponses, ecrit=None, sorties=None):
        menu = _Menu(ecrit or (json.dumps(AUDIT), 3), sorties or {})
        sortie = io.StringIO()
        with patch(
            "builtins.input", side_effect=list(reponses)
        ), redirect_stdout(sortie):
            appel(menu)
        return menu, sortie.getvalue()

    def _dossiers(self):
        return security_tools.executions_connues(sa.OUTIL, sa.NOM_JSON)

    def test_un_audit_local_est_range_et_resume(self):
        menu, texte = self._lancer(
            lambda m: m.execute_ssh_audit_audit(sa.CIBLE_LOCALE),
            ["2222", "y"],
        )
        self.assertEqual(
            menu.commandes[-1],
            [
                "/usr/bin/ssh-audit",
                "-j",
                "-p",
                "2222",
                "--skip-rate-test",
                "--",
                "localhost",
            ],
        )
        (dossier,) = self._dossiers()
        self.assertTrue(dossier.endswith("_localhost_2222"))
        fichier = os.path.join(dossier, sa.NOM_JSON)
        self.assertEqual(stat.S_IMODE(os.stat(fichier).st_mode), 0o600)
        self.assertEqual(stat.S_IMODE(os.stat(dossier).st_mode), 0o700)
        self.assertIn("aes128-cbc", texte)
        self.assertIn(sa.libelle_code(3), texte)

    def test_la_politique_choisie_passe_par_p(self):
        menu, _ = self._lancer(
            lambda m: m.execute_ssh_audit_policy(),
            ["2", "1", "", "n"],
            ecrit=(json.dumps(POLITIQUE), 0),
            sorties={"-L": SORTIE_L},
        )
        commande = menu.commandes[-1]
        self.assertEqual(
            commande[commande.index("-P") + 1],
            "Autre politique fictive (version 4)",
        )

    def test_une_cible_distante_rappelle_la_responsabilite(self):
        _, texte = self._lancer(
            lambda m: m.execute_ssh_audit_audit(sa.CIBLE_SAISIE),
            [f"{HOTE}:2200", "n"],
        )
        self.assertIn(
            sa.t(
                "Audit only servers you are responsible for, or that you are"
                " allowed in writing to test."
            ),
            texte,
        )
        self.assertEqual(self._dossiers(), [])

    def test_une_cible_invalide_ne_lance_rien(self):
        menu, _ = self._lancer(
            lambda m: m.execute_ssh_audit_audit(sa.CIBLE_SAISIE),
            ["-oProxyCommand=x"],
        )
        self.assertFalse(any("-j" in c for c in menu.commandes))

    def test_un_alias_a_rebond_est_saute(self):
        with patch.object(sa, "alias_ssh", return_value=["alias-fictif"]):
            menu, texte = self._lancer(
                lambda m: m.execute_ssh_audit_audit(sa.CIBLE_ALIAS),
                ["1"],
                sorties={
                    "-G": "hostname x.invalid\nproxyjump bastion-fictif\n"
                },
            )
        self.assertIn("bastion-fictif", texte)
        self.assertFalse(any("-j" in c for c in menu.commandes))
        self.assertIn(["ssh", "-G", "alias-fictif"], menu.commandes)

    def test_un_alias_direct_est_audite_sur_son_hote(self):
        with patch.object(sa, "alias_ssh", return_value=["alias-fictif"]):
            menu, _ = self._lancer(
                lambda m: m.execute_ssh_audit_audit(sa.CIBLE_ALIAS),
                ["alias-fictif", "", "n"],
                sorties={"-G": f"hostname {HOTE}\nport 2201\n"},
            )
        self.assertEqual(menu.commandes[-1][-4:], ["-p", "2201", "--", HOTE])

    def test_une_sortie_sans_json_ne_laisse_pas_de_dossier(self):
        _, texte = self._lancer(
            lambda m: m.execute_ssh_audit_audit(sa.CIBLE_LOCALE),
            ["", "n"],
            ecrit=("[exception] connexion refusée inventée\n", 1),
        )
        self.assertIn("connexion refusée inventée", texte)
        self.assertEqual(
            os.listdir(
                os.path.join(self.tmp, "private", "security", "ssh-audit")
            ),
            [],
        )

    def test_audit_de_politique(self):
        _, texte = self._lancer(
            lambda m: m.execute_ssh_audit_policy(),
            ["1", "1", "", "n"],
            ecrit=(json.dumps(POLITIQUE), 3),
            sorties={"-L": SORTIE_L},
        )
        (dossier,) = security_tools.executions_connues(
            sa.OUTIL, sa.NOM_POLITIQUE
        )
        self.assertIn("_policy_localhost_22", dossier)
        self.assertIn("Ciphers", texte)
        self.assertIn(sa.t("Policy not met"), texte)

    def test_analyse_sshd_export_et_comparaison(self):
        noms = iter(["20260101-000000_a", "20260102-000000_a"])
        with patch.object(
            security_tools,
            "nom_dossier",
            side_effect=lambda suffixe, maintenant=None: next(noms),
        ):
            for ecrit in (
                (json.dumps(AUDIT), 3),
                (json.dumps(AUDIT_SUIVANT), 2),
            ):
                self._lancer(
                    lambda m: m.execute_ssh_audit_audit(sa.CIBLE_LOCALE),
                    ["", "n"],
                    ecrit=ecrit,
                )
        self.assertEqual(len(self._dossiers()), 2)
        ancien = self._dossiers()[1]
        _, texte = self._lancer(
            lambda m: (
                m.execute_ssh_audit_sshd_config(),
                m.execute_ssh_audit_export(),
                m.execute_ssh_audit_compare(),
            ),
            ["2", "2", "", ""],
        )
        self.assertIn("Ciphers -aes128-cbc", texte)
        for nom in (sa.NOM_SSHD, sa.NOM_MARKDOWN):
            chemin = os.path.join(ancien, nom)
            self.assertEqual(stat.S_IMODE(os.stat(chemin).st_mode), 0o600)
        self.assertIn("+ [warn]", texte)
        self.assertIn("- [fail]", texte)

    def test_comparer_demande_deux_audits(self):
        _, texte = self._lancer(lambda m: m.execute_ssh_audit_compare(), [])
        self.assertIn(sa.t("Two audits are needed to compare."), texte)

    def test_sortie_1_avec_un_json_partiel_n_est_pas_gardee(self):
        partiel = {
            "banner": {"raw": "SSH-2.0-OpenSSH_9.2p1", "software": ""},
            "cves": [],
            "recommendations": {},
            "target": "localhost:22",
        }
        _, texte = self._lancer(
            lambda m: m.execute_ssh_audit_audit(sa.CIBLE_LOCALE),
            ["", "n"],
            ecrit=(
                json.dumps(partiel)
                + "\n[exception] bannière absente inventée\n",
                1,
            ),
        )
        self.assertIn("bannière absente inventée", texte)
        self.assertIn(sa.t("ssh-audit did not complete the audit."), texte)
        self.assertNotIn(sa.t("Audit kept in:"), texte)
        self.assertEqual(self._dossiers(), [])

    def test_une_politique_sans_resultat_n_est_pas_gardee(self):
        _, texte = self._lancer(
            lambda m: m.execute_ssh_audit_policy(),
            ["1", "1", "", "n"],
            ecrit=(json.dumps(AUDIT), 0),
            sorties={"-L": SORTIE_L},
        )
        self.assertEqual(
            security_tools.executions_connues(sa.OUTIL, sa.NOM_POLITIQUE), []
        )
        self.assertNotIn(sa.t("Audit kept in:"), texte)

    def test_pas_de_saut_du_debit_avant_3_2(self):
        menu, _ = self._lancer(
            lambda m: m.execute_ssh_audit_audit(sa.CIBLE_LOCALE),
            ["", "y"],
            sorties={"-h": "# ssh-audit v3.1.0, https://x\n"},
        )
        self.assertEqual(
            menu.commandes[-1],
            ["/usr/bin/ssh-audit", "-j", "-p", "22", "--", "localhost"],
        )

    def test_une_version_sans_json_est_refusee(self):
        menu, texte = self._lancer(
            lambda m: m.execute_ssh_audit_audit(sa.CIBLE_LOCALE),
            [],
            sorties={"-h": "# ssh-audit v2.0.0, https://x\n"},
        )
        self.assertIn("2.1", texte)
        self.assertFalse(any("-j" in c for c in menu.commandes))

    def test_une_version_sans_politiques_est_refusee(self):
        menu, texte = self._lancer(
            lambda m: m.execute_ssh_audit_policy(),
            [],
            sorties={"-h": "# ssh-audit v2.2.0, https://x\n"},
        )
        self.assertIn(
            sa.t("Policy audits need ssh-audit %s or later.") % "2.3", texte
        )
        self.assertFalse(any("-L" in c for c in menu.commandes))

    def _un_audit(self, donnees):
        self._lancer(
            lambda m: m.execute_ssh_audit_audit(sa.CIBLE_LOCALE),
            ["", "n"],
            ecrit=(json.dumps(donnees), 0),
        )
        self.assertEqual(len(self._dossiers()), 1)

    def test_sshd_config_d_un_audit_trop_ancien(self):
        self._un_audit(AUDIT_2X)
        _, texte = self._lancer(
            lambda m: m.execute_ssh_audit_sshd_config(), [""]
        )
        self.assertIn(sa.message_sans_recommandations(), texte)
        self.assertNotIn(
            sa.t("Nothing to change in sshd_config according to this audit."),
            texte,
        )
        _, texte = self._lancer(lambda m: m.execute_ssh_audit_summary(), [""])
        self.assertIn(sa.message_sans_recommandations(), texte)

    def test_sshd_config_d_un_serveur_qui_n_est_pas_openssh(self):
        autre = json.loads(json.dumps(AUDIT))
        autre["banner"] = {"raw": "SSH-2.0-dropbear_2099.1", "software": ""}
        self._un_audit(autre)
        _, texte = self._lancer(
            lambda m: m.execute_ssh_audit_sshd_config(), [""]
        )
        self.assertIn(sa.message_hors_openssh(), texte)
        self.assertIn("aes128-cbc", texte)
        self.assertNotIn("sshd -t", texte)
        self.assertFalse(
            os.path.exists(os.path.join(self._dossiers()[0], sa.NOM_SSHD))
        )


class TestInstallationDuMenu(unittest.TestCase):
    """Le choix de la voie d'installation, installateurs simulés."""

    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.tmp)
        patcher = patch.object(security_tools, "racine", lambda: self.tmp)
        patcher.start()
        self.addCleanup(patcher.stop)

    def _installer(self, chemins, aide=AIDE, epel=()):
        menu = _Menu(("", 0), {"-h": aide})
        appels = []
        with patch.object(
            sa, "trouver_binaire", side_effect=list(chemins)
        ), patch.object(
            sa, "plan_epel", return_value=list(epel)
        ), patch.object(
            sa.todo_install,
            "ask_and_install",
            side_effect=lambda *a, **k: appels.append(("epel", a[1])),
        ), patch.object(
            _Menu,
            "_secu_installer",
            side_effect=lambda inst, mise_a_jour=False: appels.append(
                ("paquets", mise_a_jour)
            ),
        ), patch.object(
            _Menu,
            "_secu_installer_pip",
            side_effect=lambda inst: appels.append(("pip", inst.pip)),
        ), redirect_stdout(
            io.StringIO()
        ):
            menu.execute_ssh_audit_install()
        return appels

    def test_le_venv_dedie_se_met_a_jour_par_pip(self):
        venv = os.path.join(security_tools.chemin_venv(), "bin", sa.BINAIRE)
        self.assertEqual(self._installer([venv, venv]), [("pip", "ssh-audit")])

    def test_le_paquet_systeme_se_met_a_jour(self):
        self.assertEqual(
            self._installer(["/usr/bin/ssh-audit"] * 2), [("paquets", True)]
        )

    def test_pip_propose_sous_la_3_0(self):
        self.assertEqual(
            self._installer(
                ["/usr/bin/ssh-audit"] * 2,
                aide="# ssh-audit v2.5.0, https://x\n",
            ),
            [("paquets", True), ("pip", "ssh-audit")],
        )

    def test_epel_d_abord_sur_une_derivee_de_rhel(self):
        etape = ["dnf", "install", "-y", "epel-release"]
        self.assertEqual(
            self._installer([None, None, None], epel=[etape]),
            [("epel", [etape]), ("paquets", False)],
        )


class TestTableauDeBord(unittest.TestCase):
    """`resume_tableau_de_bord` sur des audits rangés dans une base
    temporaire : seule l'exécution la plus récente compte, audit de
    serveur ou de politique."""

    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.tmp)

    def _ranger(self, donnees, nom_fichier, suffixe, jour):
        dossier = security_tools.creer_dossier(
            sa.OUTIL,
            suffixe,
            base=self.tmp,
            maintenant=datetime.datetime(2026, 1, jour, 3, 4, 5),
        )
        security_tools.ecrire_prive(
            os.path.join(dossier, nom_fichier), json.dumps(donnees)
        )
        return dossier

    def test_sans_audit(self):
        ligne = sa.resume_tableau_de_bord(base=self.tmp)
        self.assertEqual(ligne["etat"], security_tools.ETAT_JAMAIS)
        self.assertEqual(ligne["cle"], sa.OUTIL)

    def test_un_fail_rend_critique(self):
        dossier = self._ranger(AUDIT, sa.NOM_JSON, HOTE, 2)
        ligne = sa.resume_tableau_de_bord(base=self.tmp)
        self.assertEqual(ligne["etat"], security_tools.ETAT_CRITIQUE)
        self.assertEqual(ligne["dossier"], dossier)
        self.assertEqual(ligne["date"], "2026-01-02 03:04")
        # Trois algorithmes en fail (kex, key, enc), deux en warn.
        self.assertEqual(
            ligne["titre"],
            sa.t("%s: %s algorithm(s) in fail, %s in warn, %s CVE(s)")
            % (f"{HOTE}:22", 3, 2, 0),
        )

    def test_un_warn_seul_rend_attention(self):
        sans_fail = dict(
            AUDIT_SUIVANT,
            key=[AUDIT["key"][0]],
            mac=[AUDIT["mac"][0]],
            recommendations={},
        )
        self._ranger(sans_fail, sa.NOM_JSON, HOTE, 2)
        ligne = sa.resume_tableau_de_bord(base=self.tmp)
        self.assertEqual(ligne["etat"], security_tools.ETAT_ATTENTION)

    def test_rien_a_signaler(self):
        propre = {
            "kex": [{"algorithm": "curve25519-sha256", "notes": {}}],
            "recommendations": {},
            "target": f"{HOTE}:22",
        }
        self._ranger(propre, sa.NOM_JSON, HOTE, 2)
        ligne = sa.resume_tableau_de_bord(base=self.tmp)
        self.assertEqual(ligne["etat"], security_tools.ETAT_OK)

    def test_une_cve_rend_critique(self):
        avec_cve = {
            "kex": [{"algorithm": "curve25519-sha256"}],
            "cves": [{"name": "CVE-0000-90002", "cvssv2": 5.0}],
            "target": f"{HOTE}:22",
        }
        self._ranger(avec_cve, sa.NOM_JSON, HOTE, 2)
        ligne = sa.resume_tableau_de_bord(base=self.tmp)
        self.assertEqual(ligne["etat"], security_tools.ETAT_CRITIQUE)
        self.assertTrue(any("CVE-0000-90002" in d for d in ligne["details"]))

    def test_la_politique_plus_recente_l_emporte(self):
        self._ranger(AUDIT, sa.NOM_JSON, HOTE, 2)
        dossier = self._ranger(
            POLITIQUE, sa.NOM_POLITIQUE, sa.PREFIXE_POLITIQUE + HOTE, 3
        )
        ligne = sa.resume_tableau_de_bord(base=self.tmp)
        self.assertEqual(ligne["dossier"], dossier)
        self.assertEqual(ligne["etat"], security_tools.ETAT_CRITIQUE)
        self.assertIn(sa.t("Policy not met"), ligne["titre"])
        self.assertIn("• Ciphers", ligne["details"])
        reussie = dict(POLITIQUE, passed=True, errors=[])
        self._ranger(reussie, sa.NOM_POLITIQUE, "policy_autre", 4)
        ligne = sa.resume_tableau_de_bord(base=self.tmp)
        self.assertEqual(ligne["etat"], security_tools.ETAT_OK)

    def test_un_audit_plus_recent_que_la_politique(self):
        self._ranger(POLITIQUE, sa.NOM_POLITIQUE, "policy_x", 2)
        self._ranger(AUDIT_2X, sa.NOM_JSON, HOTE, 3)
        ligne = sa.resume_tableau_de_bord(base=self.tmp)
        self.assertIn("2222", ligne["titre"])
        # Forme 2.x : ni notes ni recommandations, rien n'est en fail.
        self.assertEqual(ligne["etat"], security_tools.ETAT_OK)
        self.assertIn(
            f"⚠ {sa.message_sans_recommandations()}", ligne["details"]
        )

    def test_un_json_illisible_ne_leve_pas(self):
        dossier = self._ranger(AUDIT, sa.NOM_JSON, HOTE, 2)
        security_tools.ecrire_prive(
            os.path.join(dossier, sa.NOM_JSON), "{pas du json"
        )
        ligne = sa.resume_tableau_de_bord(base=self.tmp)
        self.assertEqual(ligne["etat"], security_tools.ETAT_INCONNU)
        self.assertEqual(ligne["dossier"], dossier)


if __name__ == "__main__":
    unittest.main()
