#!/usr/bin/env python3
# © 2026 TechnoLibre (http://www.technolibre.ca)
# License AGPL-3.0 or later (http://www.gnu.org/licenses/agpl)

"""Mises à jour de sécurité du système, de TODO › Execute › Security.

Aucun gestionnaire de paquets n'est lancé : les commandes se vérifient en
listes d'arguments, et le relevé du menu passe par un `capturer` simulé qui
rend des sorties fictives. Les sorties ci-dessous suivent la forme que
documente chaque source — le JSON d'arch-audit, le format `detail` de
debsecan, les lignes `Inst` d'apt, les colonnes de dnf4, le JSON de dnf5,
le XML de zypper — avec des paquets, des versions, des avis et des CVE
inventés.
"""

import io
import json
import os
import shutil
import stat
import tempfile
import unittest
from contextlib import redirect_stdout
from unittest.mock import Mock, patch

from script.todo import security_tools as st
from script.todo import security_updates as maj

CVE_A = "CVE-0000-71001"
CVE_B = "CVE-0000-71002"
CVE_C = "CVE-0000-71003"

ARCH_JSON = json.dumps(
    [
        {
            "name": "AVG-0000001",
            "packages": ["paquet-maj-fictif", "bibliotheque-fictive"],
            "status": "Fixed",
            "type": "arbitrary code execution",
            "severity": "Critical",
            "fixed": "2.0.1-1",
            "issues": [CVE_A, CVE_B],
        },
        {
            "name": "AVG-0000002",
            "packages": ["outil-fictif"],
            "status": "Vulnerable",
            "type": "denial of service",
            "severity": "Low",
            "fixed": None,
            "issues": [CVE_C],
        },
    ]
)
PACMAN_Q = """paquet-maj-fictif 2.0.0-1
bibliotheque-fictive 1.9-3
outil-fictif 0.1-1
"""

APT_SIMULATION = """NOTE: This is only a simulation!
Reading package lists...
Inst paquet-maj-fictif [2.0.0-1] (2.0.1-1fictif1 Fictif:0.0/fictif-security [amd64])
Inst outil-fictif [0.1-1] (0.2-1 Fictif:0.0/fictif-updates [amd64])
Inst bibliotheque-fictive [1.9-3] (1.9-4 Fictif:0.0/fictif-updates, Fictif-Security:0.0/fictif-security [all])
Inst nouveau-fictif (1.0-1 Fictif:0.0/fictif [amd64])
Conf paquet-maj-fictif (2.0.1-1fictif1 Fictif:0.0/fictif-security [amd64])
"""

DEBSECAN_DETAIL = f"""{CVE_A} (fixed, remotely exploitable, high urgency)
  Débordement fictif dans paquet-maj-fictif
  installed: paquet-maj-fictif 2.0.0-1
             (built from paquet-maj-fictif 2.0.0-1)
  fixed in unstable: paquet-maj-fictif 2.0.2-1 (source package)
  fix is available for the selected suite (fictive)

{CVE_C} (low urgency)
  Déni de service fictif
  installed: outil-fictif 0.1-1
             (built from outil-fictif 0.1-1)

TEMP-0000000-FICTIF
  Problème fictif sans identifiant
  installed: bibliotheque-fictive 1.9-3
             (built from bibliotheque-fictive 1.9-3)

"""

DNF4_LISTE = """Last metadata expiration check: 0:00:01 ago.
FICTIF-0000-aa01 Important/Sec. paquet-maj-fictif-1:2.0.1-1.fc00.x86_64
FICTIF-0000-aa02 Low/Sec.       outil-fictif-0.2-1.fc00.noarch
FICTIF-0000-aa03 bugfix         bibliotheque-fictive-1.9-4.fc00.x86_64
"""
DNF4_CVE = f"""{CVE_A} Important/Sec. paquet-maj-fictif-1:2.0.1-1.fc00.x86_64
{CVE_B} Important/Sec. paquet-maj-fictif-1:2.0.1-1.fc00.x86_64
"""
RPM_QA = """paquet-maj-fictif\t1:2.0.0-1.fc00
outil-fictif\t(none):0.1-1.fc00
noyau-fictif\t(none):6.0-1.fc00
noyau-fictif\t(none):6.1-1.fc00
"""

DNF5_JSON = json.dumps(
    [
        {
            "name": "FICTIF-0000-bb01",
            "type": "security",
            "severity": "Critical",
            "nevra": "paquet-maj-fictif-2.0.1-1.fc00.x86_64",
            "buildtime": 0,
        },
        {
            "name": "FICTIF-0000-bb02",
            "type": "security",
            "severity": "None",
            "nevra": "outil-fictif-0.2-1.fc00.noarch",
            "buildtime": 0,
        },
    ]
)
DNF5_JSON_CVE = json.dumps(
    [
        {
            "advisory_name": "FICTIF-0000-bb01",
            "advisory_type": "security",
            "advisory_severity": "Critical",
            "nevra": "paquet-maj-fictif-2.0.1-1.fc00.x86_64",
            "references": [
                {"reference_id": CVE_A, "reference_type": "cve"},
                {"reference_id": "0000001", "reference_type": "bugzilla"},
            ],
        }
    ]
)

ZYPPER_XML = f"""<?xml version='1.0'?>
<stream>
<update-status version="0.6">
<update-list>
 <update name="SUSE-FICTIF-0000-1" edition="1" arch="noarch" kind="patch"
   status="needed" category="security" severity="important"
   pkgmanager="false" restart="false" interactive="false">
  <summary>Correctif fictif de paquet-maj-fictif</summary>
  <description>Texte inventé.</description>
  <license/>
  <source url="https://depot-fictif.invalid/maj" alias="maj-fictif"/>
  <issue-date time_t="0"/>
  <issue-list>
   <issue type="cve" id="{CVE_A}"><title>fictif</title></issue>
   <issue type="bugzilla" id="0000001"/>
  </issue-list>
 </update>
 <update name="SUSE-FICTIF-0000-2" edition="1" arch="noarch" kind="patch"
   status="needed" category="recommended" severity="moderate"
   pkgmanager="false" restart="false" interactive="false">
  <summary>Correctif fictif non lié à la sécurité</summary>
  <issue-list/>
 </update>
 <update name="SUSE-FICTIF-0000-3" edition="2" arch="noarch" kind="patch"
   status="applied" category="security" severity="low"
   pkgmanager="false" restart="false" interactive="false">
  <summary>Correctif fictif déjà appliqué</summary>
  <issue-list/>
 </update>
</update-list>
<blocked-update-list>
 <update name="SUSE-FICTIF-0000-4" edition="1" arch="noarch" kind="patch"
   status="needed" category="security" severity="low"
   pkgmanager="false" restart="false" interactive="false">
  <summary>Correctif fictif bloqué</summary>
  <issue-list><issue type="cve" id="{CVE_C}"/></issue-list>
 </update>
</blocked-update-list>
</update-status>
</stream>
"""


class TestChoixDeLaSource(unittest.TestCase):
    def test_os_release_et_nom_de_code(self):
        valeurs = maj.lire_os_release(
            'ID=debian\nVERSION_CODENAME="fictive"\n# commentaire\n'
        )
        self.assertEqual(valeurs["ID"], "debian")
        self.assertEqual(maj.suite_debian(valeurs), "fictive")

    def test_nom_de_code_douteux_refuse(self):
        for nom in ("", "-x", "deux mots", "a/b"):
            self.assertEqual(
                maj.suite_debian({"VERSION_CODENAME": nom}), "", nom
            )

    def test_os_release_illisible(self):
        self.assertEqual(maj.os_release("/chemin/inexistant-fictif"), {})

    def test_une_source_par_famille(self):
        cas = {
            ("pacman", "arch"): maj.SOURCE_ARCH,
            ("apt-get", "debian"): maj.SOURCE_DEBSECAN,
            ("apt-get", "raspbian"): maj.SOURCE_DEBSECAN,
            ("apt-get", "ubuntu"): maj.SOURCE_APT,
            ("apt-get", "linuxmint"): maj.SOURCE_APT,
            ("dnf", "fedora"): "dnf",
            ("zypper", "opensuse-leap"): maj.SOURCE_ZYPPER,
            (None, ""): None,
        }
        for (famille, os_id), attendue in cas.items():
            self.assertEqual(
                maj.source_pour(famille, os_id, plateforme="linux"),
                attendue,
                (famille, os_id),
            )

    def test_macos_non_couvert(self):
        self.assertIsNone(
            maj.source_pour("pacman", "arch", plateforme="darwin")
        )

    def test_dnf4_ou_dnf5(self):
        self.assertEqual(
            maj.syntaxe_dnf("4.19.0\n  Installed: dnf-0:4.19.0"),
            maj.SOURCE_DNF4,
        )
        self.assertEqual(
            maj.syntaxe_dnf("dnf5 version 5.2.0.0"), maj.SOURCE_DNF5
        )
        self.assertEqual(maj.syntaxe_dnf("", "/usr/bin/dnf5"), maj.SOURCE_DNF5)
        self.assertEqual(maj.syntaxe_dnf(""), maj.SOURCE_DNF4)


class TestCommandes(unittest.TestCase):
    def test_aucun_releve_ne_demande_sudo(self):
        for source in (
            maj.SOURCE_ARCH,
            maj.SOURCE_DEBSECAN,
            maj.SOURCE_APT,
            maj.SOURCE_DNF4,
            maj.SOURCE_DNF5,
            maj.SOURCE_ZYPPER,
        ):
            commandes = maj.commandes_releve(source, suite="fictive")
            self.assertTrue(commandes, source)
            for commande in commandes:
                self.assertIsInstance(commande, list)
                self.assertNotIn("sudo", commande, source)

    def test_formes_des_releves(self):
        self.assertEqual(
            maj.commandes_releve(maj.SOURCE_ARCH, binaire="/x/arch-audit")[0],
            ["/x/arch-audit", "--json"],
        )
        debsecan = maj.commandes_releve(maj.SOURCE_DEBSECAN, suite="fictive")
        self.assertEqual(
            debsecan[0],
            ["debsecan", "--suite", "fictive", "--format", "detail"],
        )
        self.assertEqual(
            maj.commandes_releve(maj.SOURCE_DEBSECAN)[0],
            ["debsecan", "--format", "detail"],
        )
        dnf4 = maj.commandes_releve(maj.SOURCE_DNF4)
        self.assertEqual(dnf4[0][2:], ["updateinfo", "list", "--security"])
        self.assertIn("--with-cve", dnf4[1])
        dnf5 = maj.commandes_releve(maj.SOURCE_DNF5)
        self.assertEqual(
            dnf5[0], ["dnf", "advisory", "list", "--security", "--json"]
        )
        self.assertIn("--with-cve", dnf5[1])
        self.assertEqual(dnf5[2][:3], ["rpm", "-qa", "--qf"])
        zypper = maj.commandes_releve(maj.SOURCE_ZYPPER)[0]
        self.assertLess(zypper.index("--xmlout"), zypper.index("list-patches"))
        self.assertEqual(zypper[-2:], ["--category", "security"])
        with self.assertRaises(ValueError):
            maj.commandes_releve("inconnue")

    def test_application_par_famille(self):
        self.assertEqual(
            maj.commandes_application(maj.SOURCE_DNF5, binaire_dnf="/x/dnf"),
            [["sudo", "dnf", "upgrade", "--security"]],
        )
        self.assertEqual(
            maj.commandes_application(maj.SOURCE_ZYPPER),
            [["sudo", "zypper", "patch", "--category", "security"]],
        )
        self.assertEqual(
            maj.commandes_application(maj.SOURCE_ARCH),
            [["sudo", "pacman", "-Syu"]],
        )
        apt = maj.commandes_application(
            maj.SOURCE_APT, ["paquet-maj-fictif", "-y", "a b", "lib:amd64"]
        )
        self.assertEqual(apt[0], ["sudo", "apt-get", "update"])
        self.assertEqual(
            apt[1],
            [
                "sudo",
                "apt-get",
                "install",
                "--only-upgrade",
                "lib:amd64",
                "paquet-maj-fictif",
            ],
        )
        self.assertEqual(maj.commandes_application(maj.SOURCE_APT, []), [])
        self.assertEqual(maj.commandes_application("inconnue"), [])

    def test_aucune_application_non_interactive(self):
        for source in (maj.SOURCE_ARCH, maj.SOURCE_DNF4, maj.SOURCE_ZYPPER):
            for etape in maj.commandes_application(source):
                for drapeau in ("-y", "--noconfirm", "--non-interactive"):
                    self.assertNotIn(drapeau, etape)


class TestNiveaux(unittest.TestCase):
    def test_libelles_des_quatre_familles(self):
        cas = {
            "Critical": "critical",
            "Important/Sec.": "high",
            "high urgency": "high",
            "High risk": "high",
            "Moderate": "medium",
            "medium urgency": "medium",
            "low": "low",
            "None": "unknown",
            "unspecified": "unknown",
            "": "unknown",
        }
        for texte, niveau in cas.items():
            self.assertEqual(maj.niveau_depuis_texte(texte), niveau, texte)


class TestAnalyse(unittest.TestCase):
    def test_arch_audit(self):
        entrees = maj.analyser_arch(ARCH_JSON, PACMAN_Q)
        self.assertEqual(len(entrees), 3)
        premiere = entrees[0]
        self.assertEqual(premiere.paquet, "paquet-maj-fictif")
        self.assertEqual(premiere.installe, "2.0.0-1")
        self.assertEqual(premiere.corrige, "2.0.1-1")
        self.assertEqual(premiere.avis, ["AVG-0000001"])
        self.assertEqual(premiere.cves, [CVE_A, CVE_B])
        self.assertEqual(premiere.niveau, "critical")
        self.assertTrue(premiere.correctif)
        sans_fix = entrees[2]
        self.assertEqual(sans_fix.paquet, "outil-fictif")
        self.assertFalse(sans_fix.correctif)
        self.assertEqual(sans_fix.corrige, "")

    def test_arch_audit_json_invalide(self):
        for texte in ("", "{}", "pas du json"):
            with self.assertRaises(ValueError):
                maj.analyser_arch(texte)

    def test_apt_garde_les_poches_de_securite(self):
        entrees = maj.analyser_apt(APT_SIMULATION)
        self.assertEqual(
            [e.paquet for e in entrees],
            ["paquet-maj-fictif", "bibliotheque-fictive"],
        )
        self.assertEqual(entrees[0].installe, "2.0.0-1")
        self.assertEqual(entrees[0].corrige, "2.0.1-1fictif1")
        self.assertTrue(all(e.correctif for e in entrees))
        self.assertEqual(entrees[0].avis, [])
        tous = maj.candidates_apt(APT_SIMULATION)
        self.assertEqual(tous["outil-fictif"], "0.2-1")
        self.assertEqual(tous["nouveau-fictif"], "1.0-1")

    def test_apt_note_de_conflit_apres_la_parenthese(self):
        ligne = (
            "Inst paquet-conflit-fictif [1.0-1] (1.0-2 Fictif:0.0/"
            "fictif-security [amd64]) [autre-fictif on paquet-conflit-fictif]"
        )
        entrees = maj.analyser_apt(ligne)
        self.assertEqual(
            [e.paquet for e in entrees], ["paquet-conflit-fictif"]
        )
        self.assertEqual(entrees[0].corrige, "1.0-2")
        self.assertEqual(entrees[0].note, "Fictif:0.0/fictif-security")

    def test_debsecan_description_vide_et_paquet_obsolete(self):
        texte = (
            f"{CVE_B} (fixed, medium urgency)\n"
            "  \n"
            "  installed: paquet-maj-fictif 2.0.0-1\n"
            "             (built from paquet-maj-fictif 2.0.0-1)\n"
            "             package is obsolete\n"
            "\n"
        )
        entrees = maj.analyser_debsecan(texte, suite="fictive")
        self.assertEqual(len(entrees), 1)
        self.assertEqual(entrees[0].paquet, "paquet-maj-fictif")
        self.assertEqual(entrees[0].niveau, "medium")
        self.assertTrue(entrees[0].correctif)
        self.assertNotIn("obsolete", entrees[0].note)

    def test_debsecan_avec_suite(self):
        entrees = maj.analyser_debsecan(
            DEBSECAN_DETAIL, suite="fictive", texte_apt=APT_SIMULATION
        )
        self.assertEqual(len(entrees), 3)
        premiere = entrees[0]
        self.assertEqual(premiere.paquet, "paquet-maj-fictif")
        self.assertEqual(premiere.installe, "2.0.0-1")
        self.assertEqual(premiere.cves, [CVE_A])
        self.assertEqual(premiere.niveau, "high")
        self.assertTrue(premiere.correctif)
        self.assertEqual(premiere.corrige, "2.0.1-1fictif1")
        self.assertIn("remotely exploitable", premiere.note)
        self.assertIn("Débordement fictif", premiere.note)
        self.assertFalse(entrees[1].correctif)
        self.assertEqual(entrees[1].niveau, "low")
        temp = entrees[2]
        self.assertEqual(temp.avis, ["TEMP-0000000-FICTIF"])
        self.assertEqual(temp.cves, [])
        self.assertEqual(temp.niveau, "unknown")

    def test_debsecan_sans_suite_suit_la_simulation(self):
        entrees = maj.analyser_debsecan(
            DEBSECAN_DETAIL, suite="", texte_apt=APT_SIMULATION
        )
        par_paquet = {e.paquet: e for e in entrees}
        self.assertTrue(par_paquet["outil-fictif"].correctif)
        self.assertEqual(par_paquet["outil-fictif"].corrige, "0.2-1")
        self.assertTrue(par_paquet["paquet-maj-fictif"].correctif)

    def test_nevra(self):
        self.assertEqual(
            maj.decouper_nevra("paquet-maj-fictif-1:2.0.1-1.fc00.x86_64"),
            ("paquet-maj-fictif", "1:2.0.1-1.fc00", "x86_64"),
        )
        self.assertEqual(maj.decouper_nevra("sans-forme"), ("", "", ""))
        self.assertEqual(maj.decouper_nevra(""), ("", "", ""))

    def test_versions_rpm(self):
        versions = maj.versions_rpm(RPM_QA)
        self.assertEqual(versions["paquet-maj-fictif"], "1:2.0.0-1.fc00")
        self.assertEqual(versions["outil-fictif"], "0.1-1.fc00")
        self.assertEqual(versions["noyau-fictif"], "6.0-1.fc00, 6.1-1.fc00")

    def test_dnf4(self):
        entrees = maj.analyser_dnf4(DNF4_LISTE, DNF4_CVE, RPM_QA)
        self.assertEqual(
            [e.avis for e in entrees],
            [["FICTIF-0000-aa01"], ["FICTIF-0000-aa02"]],
        )
        premiere = entrees[0]
        self.assertEqual(premiere.paquet, "paquet-maj-fictif")
        self.assertEqual(premiere.corrige, "1:2.0.1-1.fc00")
        self.assertEqual(premiere.installe, "1:2.0.0-1.fc00")
        self.assertEqual(premiere.cves, [CVE_A, CVE_B])
        self.assertEqual(premiere.niveau, "high")
        self.assertEqual(entrees[1].niveau, "low")
        self.assertEqual(entrees[1].cves, [])

    def test_dnf5(self):
        entrees = maj.analyser_dnf5(DNF5_JSON, DNF5_JSON_CVE, RPM_QA)
        self.assertEqual(len(entrees), 2)
        self.assertEqual(entrees[0].niveau, "critical")
        self.assertEqual(entrees[0].cves, [CVE_A])
        self.assertEqual(entrees[0].corrige, "2.0.1-1.fc00")
        self.assertEqual(entrees[1].niveau, "unknown")
        enveloppe = json.dumps({"advisories": json.loads(DNF5_JSON)})
        self.assertEqual(len(maj.analyser_dnf5(enveloppe)), 2)
        with self.assertRaises(ValueError):
            maj.analyser_dnf5("pas du json")

    def test_dnf5_cve_illisible_ignore(self):
        entrees = maj.analyser_dnf5(DNF5_JSON, "pas du json")
        self.assertEqual(entrees[0].cves, [])

    def test_zypper(self):
        entrees = maj.analyser_zypper(ZYPPER_XML)
        self.assertEqual(
            [e.paquet for e in entrees],
            ["SUSE-FICTIF-0000-1", "SUSE-FICTIF-0000-4"],
        )
        premiere = entrees[0]
        self.assertEqual(premiere.cves, [CVE_A])
        self.assertEqual(premiere.niveau, "high")
        self.assertTrue(premiere.correctif)
        self.assertIn("Correctif fictif", premiere.note)
        bloquee = entrees[1]
        self.assertFalse(bloquee.correctif)
        self.assertEqual(bloquee.cves, [CVE_C])

    def test_zypper_xml_invalide(self):
        with self.assertRaises(ValueError):
            maj.analyser_zypper("<pas-ferme>")

    def test_zypper_sans_update_status_n_est_pas_vide(self):
        erreur = (
            "<?xml version='1.0'?><stream>"
            '<message type="error">Erreur fictive</message></stream>'
        )
        with self.assertRaises(ValueError):
            maj.analyser_zypper(erreur)
        vide = (
            "<?xml version='1.0'?><stream><update-status version='0.6'>"
            "<update-list/></update-status></stream>"
        )
        self.assertEqual(maj.analyser_zypper(vide), [])

    def test_codes_de_zypper(self):
        self.assertIn(106, maj.codes_acceptes(maj.SOURCE_ZYPPER))
        self.assertEqual(maj.codes_partiels(maj.SOURCE_ZYPPER), (106,))
        self.assertEqual(maj.codes_acceptes(maj.SOURCE_DNF5), (0,))
        self.assertEqual(maj.codes_partiels(maj.SOURCE_DNF5), ())
        self.assertEqual(
            maj.issue_application(maj.SOURCE_ZYPPER, 102), "redemarrage"
        )
        self.assertEqual(
            maj.issue_application(maj.SOURCE_ZYPPER, 103), "relancer"
        )
        self.assertEqual(maj.issue_application(maj.SOURCE_DNF4, 103), "echec")
        self.assertEqual(maj.issue_application(maj.SOURCE_ARCH, 0), "ok")

    def test_analyser_aiguille_chaque_source(self):
        self.assertEqual(
            len(maj.analyser(maj.SOURCE_ARCH, [ARCH_JSON, PACMAN_Q])), 3
        )
        self.assertEqual(
            len(maj.analyser(maj.SOURCE_APT, [APT_SIMULATION])), 2
        )
        self.assertEqual(len(maj.analyser(maj.SOURCE_ZYPPER, [ZYPPER_XML])), 2)
        with self.assertRaises(ValueError):
            maj.analyser("inconnue", [])


def _rapport(source, entrees, nom="20260101-000000_x"):
    return maj.Rapport(
        maj.contenu_rapport(source, entrees, {"date": "", "os_id": "x"}),
        dossier=os.path.join("/rapports-fictifs", nom),
    )


class TestRapport(unittest.TestCase):
    def test_tri_en_attente_et_sans_correctif(self):
        rapport = _rapport(
            maj.SOURCE_ARCH, maj.analyser_arch(ARCH_JSON, PACMAN_Q)
        )
        self.assertEqual(len(rapport.en_attente), 2)
        self.assertEqual(len(rapport.sans_correctif), 1)
        self.assertEqual(
            rapport.paquets_en_attente,
            ["bibliotheque-fictive", "paquet-maj-fictif"],
        )
        self.assertTrue(rapport.entrees[0].correctif)

    def test_rapport_invalide(self):
        for donnees in (None, [], {"entrees": "x"}):
            with self.assertRaises(ValueError):
                maj.Rapport(donnees)

    def test_aller_retour_json(self):
        entrees = maj.analyser_zypper(ZYPPER_XML)
        contenu = json.loads(
            json.dumps(maj.contenu_rapport(maj.SOURCE_ZYPPER, entrees))
        )
        relu = maj.Rapport(contenu)
        self.assertEqual(
            sorted(relu.entrees), sorted(maj.Rapport(contenu).entrees)
        )
        self.assertEqual(relu.source, maj.SOURCE_ZYPPER)
        self.assertEqual(
            {e.paquet for e in relu.entrees}, {e.paquet for e in entrees}
        )

    def test_entree_tolere_les_champs_manquants(self):
        entree = maj.entree_depuis_dict({"paquet": "x", "niveau": "pire"})
        self.assertEqual(entree.niveau, "unknown")
        self.assertEqual(entree.avis, [])
        self.assertFalse(entree.correctif)

    def test_chercher(self):
        rapport = _rapport(
            maj.SOURCE_ARCH, maj.analyser_arch(ARCH_JSON, PACMAN_Q)
        )
        self.assertEqual(len(rapport.chercher(CVE_A.lower())), 2)
        self.assertEqual(len(rapport.chercher("AVG-0000002")), 1)
        self.assertEqual(
            [e.paquet for e in rapport.chercher("bibliotheque")],
            ["bibliotheque-fictive"],
        )
        self.assertEqual(rapport.chercher(""), [])

    def test_par_niveau(self):
        entrees = maj.analyser_arch(ARCH_JSON, PACMAN_Q)
        self.assertEqual(
            maj.par_niveau(entrees),
            [
                ("critical", 2),
                ("high", 0),
                ("medium", 0),
                ("low", 1),
                ("unknown", 0),
            ],
        )

    def test_comparer(self):
        ancien = _rapport(
            maj.SOURCE_ARCH, maj.analyser_arch(ARCH_JSON, PACMAN_Q)
        )
        suivant = json.loads(ARCH_JSON)
        suivant[0]["packages"] = ["paquet-maj-fictif"]
        suivant[1]["status"] = "Fixed"
        suivant[1]["fixed"] = "0.2-1"
        nouveau = _rapport(
            maj.SOURCE_ARCH,
            maj.analyser_arch(json.dumps(suivant), PACMAN_Q),
        )
        ecart = maj.comparer(ancien, nouveau)
        self.assertEqual(
            [e.paquet for e in ecart["apparues"]], ["outil-fictif"]
        )
        self.assertEqual(
            [e.paquet for e in ecart["reglees"]], ["bibliotheque-fictive"]
        )

    def test_comparer_apt_sans_identifiant(self):
        ancien = _rapport(maj.SOURCE_APT, maj.analyser_apt(APT_SIMULATION))
        nouveau = _rapport(
            maj.SOURCE_APT,
            maj.analyser_apt(
                APT_SIMULATION.replace("2.0.1-1fictif1", "2.0.1-1fictif2")
            ),
        )
        ecart = maj.comparer(ancien, nouveau)
        self.assertEqual(len(ecart["apparues"]), 1)
        self.assertEqual(len(ecart["reglees"]), 1)

    def test_urls(self):
        arch = maj.analyser_arch(ARCH_JSON)[0]
        liens = maj.urls(arch, maj.SOURCE_ARCH)
        self.assertIn("https://security.archlinux.org/AVG-0000001", liens)
        debian = maj.analyser_debsecan(DEBSECAN_DETAIL, suite="fictive")[0]
        self.assertEqual(
            maj.urls(debian, maj.SOURCE_DEBSECAN),
            [f"https://security-tracker.debian.org/tracker/{CVE_A}"],
        )
        dnf = maj.analyser_dnf4(DNF4_LISTE, DNF4_CVE)[0]
        self.assertEqual(
            maj.urls(dnf, maj.SOURCE_DNF4),
            [
                f"https://www.cve.org/CVERecord?id={CVE_A}",
                f"https://www.cve.org/CVERecord?id={CVE_B}",
            ],
        )

    def test_markdown(self):
        rapport = _rapport(
            maj.SOURCE_ARCH, maj.analyser_arch(ARCH_JSON, PACMAN_Q)
        )
        texte = maj.en_markdown(rapport)
        self.assertIn("| paquet-maj-fictif |", texte)
        self.assertIn(CVE_C, texte)
        self.assertIn("- critical: 2", texte)
        vide = maj.en_markdown(_rapport(maj.SOURCE_APT, []))
        self.assertIn(maj.t("None."), vide)

    def test_lignes_brutes(self):
        self.assertEqual(
            maj.lignes_brutes(APT_SIMULATION, "OUTIL-fictif"),
            [
                "Inst outil-fictif [0.1-1] (0.2-1 Fictif:0.0/fictif-updates"
                " [amd64])"
            ],
        )
        self.assertEqual(maj.lignes_brutes(APT_SIMULATION, " "), [])

    def test_texte_brut(self):
        texte = maj.texte_brut(
            [["outil", "--json"]], [(0, "sortie\n", "erreur\n")]
        )
        self.assertIn("$ outil --json", texte)
        self.assertIn("[code 0]", texte)
        self.assertIn("[stderr]", texte)

    def test_texte_brut_caviarde_les_identifiants_de_depot(self):
        url = (
            "https://compte-fictif-maj:motdepasse-fictif@depot-fictif.invalid"
        )
        texte = maj.texte_brut(
            [["outil"]], [(1, f"<source url='{url}/x'/>", f"échec {url}/y")]
        )
        self.assertNotIn("motdepasse-fictif", texte)
        self.assertIn("depot-fictif.invalid", texte)

    def test_capturer_ferme_l_entree_et_force_la_locale(self):
        from script.todo import todo_journal

        vus = {}

        def lancer(commande, **kwargs):
            vus.update(kwargs)
            return Mock(returncode=0, stdout="o", stderr="")

        with patch.object(todo_journal, "lancer_au_terminal", lancer):
            self.assertEqual(maj.capturer(["outil"]), (0, "o", ""))
        self.assertIs(vus["stdin"], maj.subprocess.DEVNULL)
        self.assertEqual(vus["env"]["LC_ALL"], "C")
        self.assertTrue(vus["capture_output"])

    def test_capturer_commande_absente(self):
        from script.todo import todo_journal

        def lancer(commande, **kwargs):
            raise FileNotFoundError("absent")

        with patch.object(todo_journal, "lancer_au_terminal", lancer):
            code, sortie_std, erreur = maj.capturer(["outil"])
        self.assertEqual((code, sortie_std), (127, ""))
        self.assertIn("absent", erreur)


class _Base(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.tmp)
        patcher = patch.object(st, "racine", lambda: self.tmp)
        patcher.start()
        self.addCleanup(patcher.stop)

    def _ranger(self, source, entrees, maintenant=None):
        dossier = st.creer_dossier(
            maj.OUTIL, source, base=self.tmp, maintenant=maintenant
        )
        st.ecrire_prive(
            os.path.join(dossier, maj.NOM_JSON),
            json.dumps(maj.contenu_rapport(source, entrees)),
        )
        return dossier


class TestTableauDeBord(_Base):
    def test_jamais(self):
        ligne = maj.resume_tableau_de_bord(base=self.tmp)
        self.assertEqual(ligne["etat"], st.ETAT_JAMAIS)
        self.assertEqual(ligne["cle"], maj.OUTIL)

    def test_critique(self):
        self._ranger(maj.SOURCE_ARCH, maj.analyser_arch(ARCH_JSON, PACMAN_Q))
        ligne = maj.resume_tableau_de_bord(base=self.tmp)
        self.assertEqual(ligne["etat"], st.ETAT_CRITIQUE)
        self.assertIn("2", ligne["titre"])
        self.assertTrue(ligne["date"])
        self.assertTrue(
            any("arch-audit" in d for d in ligne["details"]), ligne
        )

    def test_attention_sans_severite(self):
        self._ranger(maj.SOURCE_APT, maj.analyser_apt(APT_SIMULATION))
        ligne = maj.resume_tableau_de_bord(base=self.tmp)
        self.assertEqual(ligne["etat"], st.ETAT_ATTENTION)
        self.assertIn(maj._texte_sans_identifiants(), ligne["details"])

    def test_ok_meme_avec_vulnerabilite_sans_correctif(self):
        entrees = [e for e in maj.analyser_arch(ARCH_JSON) if not e.correctif]
        self._ranger(maj.SOURCE_ARCH, entrees)
        ligne = maj.resume_tableau_de_bord(base=self.tmp)
        self.assertEqual(ligne["etat"], st.ETAT_OK)
        self.assertEqual(len(ligne["details"]), 2)

    def test_seul_le_plus_recent_compte(self):
        import datetime

        self._ranger(
            maj.SOURCE_ARCH,
            maj.analyser_arch(ARCH_JSON),
            maintenant=datetime.datetime(2026, 1, 1),
        )
        self._ranger(
            maj.SOURCE_APT, [], maintenant=datetime.datetime(2026, 1, 2)
        )
        ligne = maj.resume_tableau_de_bord(base=self.tmp)
        self.assertEqual(ligne["etat"], st.ETAT_OK)
        self.assertEqual(ligne["date"], "2026-01-02 00:00")

    def test_illisible_rend_inconnu(self):
        dossier = self._ranger(maj.SOURCE_APT, [])
        st.ecrire_prive(os.path.join(dossier, maj.NOM_JSON), "{pas du json")
        ligne = maj.resume_tableau_de_bord(base=self.tmp)
        self.assertEqual(ligne["etat"], st.ETAT_INCONNU)
        self.assertNotIn(self.tmp, ligne["titre"])

    def test_ne_leve_jamais(self):
        def casse(*_, **__):
            raise RuntimeError("panne fictive")

        with patch.object(st, "executions_connues", casse):
            ligne = maj.resume_tableau_de_bord(base=self.tmp)
        self.assertEqual(ligne["etat"], st.ETAT_INCONNU)

    def test_ne_lance_rien(self):
        self._ranger(maj.SOURCE_APT, maj.analyser_apt(APT_SIMULATION))
        with patch.object(maj, "capturer") as capturer, patch(
            "subprocess.run"
        ) as run:
            maj.resume_tableau_de_bord(base=self.tmp)
        capturer.assert_not_called()
        run.assert_not_called()


class _Menu(maj.SecurityUpdatesMenuMixin):
    def __init__(self):
        self.execute = None

    @staticmethod
    def _is_yes(reponse):
        return reponse.strip().lower() in ("y", "o")

    @staticmethod
    def _is_yes_default_yes(reponse):
        return reponse.strip().lower() in ("", "y", "o")


class TestLeMenu(_Base):
    def setUp(self):
        super().setUp()
        self.captures = []
        self.lances = []
        self.sorties = {}
        for module, cible, valeur in (
            (maj.sys, "platform", "linux"),
            (maj.todo_install, "family", lambda: self.famille),
            (maj.todo_install, "os_id", lambda: self.os_id),
            (st, "binaire", lambda nom, **_: f"/usr/bin/{nom}"),
            (st, "sortie", lambda c, timeout=60: (0, "4.19.0\n")),
            (st, "lancer_au_terminal", self._lancer_terminal),
            (maj, "capturer", self._capturer),
            (maj, "os_release", lambda: {"VERSION_CODENAME": "fictive"}),
        ):
            patcher = patch.object(module, cible, valeur)
            patcher.start()
            self.addCleanup(patcher.stop)
        self.famille, self.os_id = "pacman", "arch"

    def _capturer(self, commande, timeout=None):
        self.captures.append(commande)
        for cle, resultat in self.sorties.items():
            if cle in commande:
                return resultat
        return 0, "", ""

    def _lancer_terminal(self, commande):
        self.lances.append(commande)
        return 0

    def _jouer(self, *methodes, reponses=()):
        menu = _Menu()
        sortie = io.StringIO()
        with patch(
            "builtins.input", side_effect=list(reponses)
        ), redirect_stdout(sortie):
            for nom, *args in methodes:
                getattr(menu, nom)(*args)
        return sortie.getvalue()

    def _executions(self):
        return st.executions_connues(maj.OUTIL, maj.NOM_JSON)

    def test_releve_arch_range_json_et_brut_en_0600(self):
        self.sorties = {
            "--json": (0, ARCH_JSON, ""),
            "-Q": (0, PACMAN_Q, ""),
        }
        texte = self._jouer(("execute_majsecu_list",), reponses=[""])
        self.assertIn("security.archlinux.org/all.json", texte)
        self.assertEqual(
            self.captures,
            [["/usr/bin/arch-audit", "--json"], ["pacman", "-Q"]],
        )
        executions = self._executions()
        self.assertEqual(len(executions), 1)
        for nom in (maj.NOM_JSON, maj.NOM_BRUT):
            mode = os.stat(os.path.join(executions[0], nom)).st_mode
            self.assertEqual(stat.S_IMODE(mode), 0o600, nom)
        self.assertEqual(stat.S_IMODE(os.stat(executions[0]).st_mode), 0o700)
        rapport = maj.Rapport.lire(executions[0])
        self.assertEqual(rapport.source, maj.SOURCE_ARCH)
        self.assertEqual(len(rapport.en_attente), 2)
        self.assertEqual(rapport.donnees["os_id"], "arch")
        self.assertNotIn("sudo", sum(self.captures, []))

    def test_annonce_avant_la_question(self):
        ordre = []

        def demander(question):
            ordre.append("question")
            return "n"

        menu = _Menu()
        with patch("builtins.input", demander), patch(
            "builtins.print",
            lambda *a, **_: ordre.append(" ".join(map(str, a))),
        ):
            menu.execute_majsecu_list()
        annonce = next(i for i, x in enumerate(ordre) if "all.json" in str(x))
        self.assertLess(annonce, ordre.index("question"))
        self.assertEqual(self.captures, [])
        self.assertEqual(self._executions(), [])

    def test_annonce_apt_avant_le_rafraichissement(self):
        self.famille, self.os_id = "apt-get", "ubuntu"
        ordre = []

        def demander(question):
            ordre.append("question")
            return "n"

        menu = _Menu()
        with patch("builtins.input", demander), patch(
            "builtins.print",
            lambda *a, **_: ordre.append(" ".join(map(str, a))),
        ):
            menu.execute_majsecu_list()
        attendue = menu._majsecu_annonce(maj.SOURCE_APT)[0]
        annonce = ordre.index(attendue)
        self.assertLess(annonce, ordre.index("question"))
        self.assertEqual(self.lances, [])

    def test_echec_ne_range_rien(self):
        self.sorties = {"--json": (1, "", "erreur fictive")}
        texte = self._jouer(("execute_majsecu_list",), reponses=[""])
        self.assertIn("erreur fictive", texte)
        self.assertEqual(self._executions(), [])

    def test_echec_caviarde_l_erreur_affichee(self):
        url = (
            "https://compte-fictif-maj:motdepasse-fictif@depot-fictif.invalid"
        )
        self.sorties = {"--json": (1, "", f"échec {url}/all.json")}
        texte = self._jouer(("execute_majsecu_list",), reponses=[""])
        self.assertNotIn("motdepasse-fictif", texte)
        self.assertIn("depot-fictif.invalid", texte)

    def test_zypper_depot_ecarte_releve_partiel(self):
        self.famille, self.os_id = "zypper", "opensuse-leap"
        vide = (
            "<?xml version='1.0'?><stream><update-status version='0.6'>"
            "<update-list/></update-status></stream>"
        )
        self.sorties = {"list-patches": (106, vide, "")}
        texte = self._jouer(("execute_majsecu_list",), reponses=[""])
        self.assertIn(maj._texte_partiel(), texte)
        rapport = maj.Rapport.lire(self._executions()[0])
        self.assertTrue(rapport.donnees["partiel"])
        ligne = maj.resume_tableau_de_bord(base=self.tmp)
        self.assertEqual(ligne["etat"], st.ETAT_ATTENTION)
        self.assertIn(maj._texte_partiel(), ligne["details"])
        self.assertIn(maj._texte_partiel(), maj.en_markdown(rapport))

    def test_sortie_incomprise_ne_range_rien(self):
        self.sorties = {"--json": (0, "pas du json", "")}
        self._jouer(("execute_majsecu_list",), reponses=[""])
        self.assertEqual(self._executions(), [])

    def test_debian_debsecan_avec_suite(self):
        self.famille, self.os_id = "apt-get", "debian"
        self.sorties = {
            "--format": (0, DEBSECAN_DETAIL, ""),
            "--simulate": (0, APT_SIMULATION, ""),
        }
        self._jouer(("execute_majsecu_list",), reponses=[""])
        self.assertEqual(
            self.captures[0],
            [
                "/usr/bin/debsecan",
                "--suite",
                "fictive",
                "--format",
                "detail",
            ],
        )
        rapport = maj.Rapport.lire(self._executions()[0])
        self.assertEqual(rapport.paquets_en_attente, ["paquet-maj-fictif"])

    def test_debian_sans_debsecan_passe_a_la_simulation(self):
        self.famille, self.os_id = "apt-get", "debian"
        self.sorties = {"--simulate": (0, APT_SIMULATION, "")}
        with patch.object(st, "binaire", lambda nom, **_: None), patch.object(
            _Menu, "_secu_installer", lambda m, inst, **_: None
        ):
            texte = self._jouer(("execute_majsecu_list",), reponses=["n", ""])
        self.assertIn("apt", texte)
        rapport = maj.Rapport.lire(self._executions()[0])
        self.assertEqual(rapport.source, maj.SOURCE_APT)

    def test_ubuntu_rafraichissement_propose_defaut_non(self):
        self.famille, self.os_id = "apt-get", "ubuntu"
        self.sorties = {"--simulate": (0, APT_SIMULATION, "")}
        self._jouer(("execute_majsecu_list",), reponses=["", ""])
        self.assertEqual(self.lances, [])
        self.assertEqual(
            self.captures, [["apt-get", "--simulate", "dist-upgrade"]]
        )
        self._jouer(("execute_majsecu_list",), reponses=["y", ""])
        self.assertEqual(self.lances, [["sudo", "apt-get", "update"]])

    def test_fedora_dnf5(self):
        self.famille, self.os_id = "dnf", "fedora"
        self.sorties = {
            "--with-cve": (0, DNF5_JSON_CVE, ""),
            "advisory": (0, DNF5_JSON, ""),
            "rpm": (0, RPM_QA, ""),
        }
        with patch.object(
            st, "sortie", lambda c, timeout=60: (0, "dnf5 version 5.2.0")
        ):
            self._jouer(("execute_majsecu_list",), reponses=[""])
        rapport = maj.Rapport.lire(self._executions()[0])
        self.assertEqual(rapport.source, maj.SOURCE_DNF5)
        self.assertEqual(rapport.en_attente[0].cves, [CVE_A])

    def test_zypper_code_100_accepte(self):
        self.famille, self.os_id = "zypper", "opensuse-leap"
        self.sorties = {"list-patches": (100, ZYPPER_XML, "")}
        self._jouer(("execute_majsecu_list",), reponses=[""])
        rapport = maj.Rapport.lire(self._executions()[0])
        self.assertEqual(len(rapport.en_attente), 1)

    def test_macos_et_systeme_inconnu_non_couverts(self):
        with patch.object(maj.sys, "platform", "darwin"):
            texte = self._jouer(("execute_majsecu_list",))
        self.assertIn("macOS", texte)
        self.famille, self.os_id = None, ""
        self._jouer(("execute_majsecu_list",), ("execute_majsecu_apply",))
        self.assertEqual(self.captures, [])
        self.assertEqual(self.lances, [])

    def test_appliquer_arch_dit_mise_a_jour_complete_defaut_non(self):
        texte = self._jouer(("execute_majsecu_apply",), reponses=[""])
        self.assertIn("sudo pacman -Syu", texte)
        self.assertIn(
            maj.t(
                "Arch Linux does not support partial upgrades: the security fixes come with a full system upgrade."
            ),
            texte,
        )
        self.assertEqual(self.lances, [])
        self._jouer(("execute_majsecu_apply",), reponses=["y"])
        self.assertEqual(self.lances, [["sudo", "pacman", "-Syu"]])

    def test_appliquer_dnf_et_zypper(self):
        self.famille, self.os_id = "dnf", "fedora"
        texte = self._jouer(("execute_majsecu_apply",), reponses=["y"])
        self.assertIn("sudo dnf upgrade --security", texte)
        self.famille, self.os_id = "zypper", "opensuse-leap"
        self._jouer(("execute_majsecu_apply",), reponses=["y"])
        self.assertEqual(
            self.lances,
            [
                ["sudo", "dnf", "upgrade", "--security"],
                ["sudo", "zypper", "patch", "--category", "security"],
            ],
        )

    def test_appliquer_zypper_codes_de_suite(self):
        self.famille, self.os_id = "zypper", "opensuse-leap"
        with patch.object(st, "lancer_au_terminal", lambda c: 102):
            texte = self._jouer(("execute_majsecu_apply",), reponses=["y"])
        self.assertIn(
            maj.t("A reboot is suggested to complete the update."), texte
        )
        self.assertNotIn("❌", texte)
        with patch.object(st, "lancer_au_terminal", lambda c: 103):
            texte = self._jouer(("execute_majsecu_apply",), reponses=["y"])
        self.assertIn(maj.t("Apply the security updates"), texte)
        self.assertNotIn("❌", texte)
        self.famille, self.os_id = "dnf", "fedora"
        with patch.object(st, "lancer_au_terminal", lambda c: 103):
            texte = self._jouer(("execute_majsecu_apply",), reponses=["y"])
        self.assertIn("❌", texte)

    def test_appliquer_apt_reprend_les_paquets_du_releve(self):
        self.famille, self.os_id = "apt-get", "ubuntu"
        texte = self._jouer(("execute_majsecu_apply",))
        self.assertIn(maj.t("List the pending security updates"), texte)
        self._ranger(maj.SOURCE_APT, maj.analyser_apt(APT_SIMULATION))
        self._jouer(("execute_majsecu_apply",), reponses=["y"])
        self.assertEqual(
            self.lances,
            [
                ["sudo", "apt-get", "update"],
                [
                    "sudo",
                    "apt-get",
                    "install",
                    "--only-upgrade",
                    "bibliotheque-fictive",
                    "paquet-maj-fictif",
                ],
            ],
        )

    def test_appliquer_s_arrete_au_premier_echec(self):
        self.famille, self.os_id = "apt-get", "ubuntu"
        self._ranger(maj.SOURCE_APT, maj.analyser_apt(APT_SIMULATION))
        with patch.object(st, "lancer_au_terminal", lambda c: 100):
            texte = self._jouer(("execute_majsecu_apply",), reponses=["y"])
        self.assertIn("100", texte)

    def test_resume_details_comparaison_export(self):
        import datetime

        self._ranger(
            maj.SOURCE_ARCH,
            maj.analyser_arch(ARCH_JSON, PACMAN_Q),
            maintenant=datetime.datetime(2026, 1, 1),
        )
        dossier = self._ranger(
            maj.SOURCE_ARCH,
            [e for e in maj.analyser_arch(ARCH_JSON) if not e.correctif],
            maintenant=datetime.datetime(2026, 1, 2),
        )
        texte = self._jouer(
            ("execute_majsecu_summary",),
            ("execute_majsecu_details",),
            ("execute_majsecu_compare",),
            ("execute_majsecu_export",),
            reponses=["2", "2", CVE_A, "", "", ""],
        )
        self.assertIn("critical 2", texte)
        self.assertIn("https://security.archlinux.org/AVG-0000001", texte)
        self.assertIn("- [critical] paquet-maj-fictif", texte)
        markdown = os.path.join(dossier, maj.NOM_MARKDOWN)
        self.assertEqual(stat.S_IMODE(os.stat(markdown).st_mode), 0o600)

    def test_comparer_demande_deux_releves(self):
        texte = self._jouer(("execute_majsecu_compare",))
        self.assertIn(maj.t("Two scans are needed to compare."), texte)

    def test_statut(self):
        texte = self._jouer(("execute_majsecu_status",))
        self.assertIn("arch-audit", texte)
        self.assertIn(maj.t("Scans kept:"), texte)

    def test_le_sous_menu_aiguille_chaque_entree(self):
        appels = []
        menu = _Menu()
        menu.fill_help_info = lambda choices: "aide"
        noms = (
            "execute_majsecu_status",
            "execute_majsecu_list",
            "execute_majsecu_summary",
            "execute_majsecu_details",
            "execute_majsecu_apply",
            "execute_majsecu_compare",
            "execute_majsecu_export",
        )
        patchers = [
            patch.object(_Menu, nom, lambda m, nom=nom: appels.append(nom))
            for nom in noms
        ]
        for patcher in patchers:
            patcher.start()
            self.addCleanup(patcher.stop)
        with patch(
            "click.prompt",
            side_effect=["1", "2", "3", "4", "5", "6", "7", "99", "0"],
        ), redirect_stdout(io.StringIO()) as sortie:
            self.assertFalse(menu.prompt_execute_security_updates())
        self.assertEqual(appels, list(noms))
        self.assertIn(maj.t("Command not found !"), sortie.getvalue())


class TestPrefixe(unittest.TestCase):
    def test_methodes_du_mixin_prefixees(self):
        propres = set(vars(maj.SecurityUpdatesMenuMixin))
        for nom in propres:
            if nom.startswith("__"):
                continue
            self.assertTrue(
                "majsecu" in nom or nom == "prompt_execute_security_updates",
                nom,
            )


if __name__ == "__main__":
    unittest.main()
