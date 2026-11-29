#!/usr/bin/env python3
# © 2026 TechnoLibre (http://www.technolibre.ca)
# License AGPL-3.0 or later (http://www.gnu.org/licenses/agpl)

"""Trivy de TODO › Execute › Security.

Trivy n'est jamais lancé ni téléchargé : les commandes se vérifient en
listes d'arguments, et les scans du menu sont simulés par un lanceur qui
écrit un JSON fictif là où l'outil l'aurait écrit. Le JSON ci-dessous suit
la forme de la sortie `--format json` ; ses images, paquets, identifiants,
chemins et secrets sont inventés.
"""

import copy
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

from script.todo import container_runtime as cr
from script.todo import security_tools as st
from script.todo import security_trivy as trivy

IMAGE_FICTIVE = "depot-trivy-fictif/odoo-fictif:9.9"
SECRET_FICTIF = "jeton-fictif-trivy-0000"
MOT_DE_PASSE_FICTIF = "MOT_DE_PASSE_FICTIF_TRIVY=abc"
CODE_CITE_FICTIF = "ligne-citee-fictive-trivy"

ANALYSE = {
    "SchemaVersion": 2,
    "ArtifactName": IMAGE_FICTIVE,
    "ArtifactType": "container_image",
    "Metadata": {
        "OS": {"Family": "debian", "Name": "99.1"},
        "ImageID": "sha256:0000fictif",
        "RepoTags": [IMAGE_FICTIVE],
        "ImageConfig": {"config": {"Env": [MOT_DE_PASSE_FICTIF]}},
    },
    "Results": [
        {
            "Target": f"{IMAGE_FICTIVE} (debian 99.1)",
            "Class": "os-pkgs",
            "Type": "debian",
            "Packages": [{"Name": "libfictive"}, {"Name": "outil-fictif"}],
            "Vulnerabilities": [
                {
                    "VulnerabilityID": "CVE-0000-97101",
                    "PkgName": "libfictive",
                    "InstalledVersion": "1.0",
                    "FixedVersion": "1.1",
                    "Severity": "CRITICAL",
                    "Title": "Débordement fictif",
                    "Description": "Texte de détail inventé.",
                    "PrimaryURL": "https://exemple-trivy-fictif.invalid/cve",
                    "CVSS": {"nvd": {"V3Score": 9.8, "V3Vector": "AV:N"}},
                    "References": ["https://exemple-trivy-fictif.invalid/a"],
                },
                {
                    "VulnerabilityID": "CVE-0000-97102",
                    "PkgName": "outil-fictif",
                    "InstalledVersion": "2.0",
                    "Severity": "LOW",
                    "Title": "Fuite fictive",
                },
            ],
        },
        {
            "Target": "usr/lib/python3/fictif/requirements.txt",
            "Class": "lang-pkgs",
            "Type": "pip",
            "Vulnerabilities": [
                {
                    "VulnerabilityID": "GHSA-fict-ive0-trv1",
                    "PkgName": "paquet-py-fictif",
                    "InstalledVersion": "3.0",
                    "FixedVersion": "3.1",
                    "Severity": "HIGH",
                }
            ],
        },
        {
            "Target": "Dockerfile",
            "Class": "config",
            "Type": "dockerfile",
            "Misconfigurations": [
                {
                    "Type": "Dockerfile Security Check",
                    "ID": "DS-FICTIF-1",
                    "AVDID": "AVD-DS-FICTIF-1",
                    "Title": "Utilisateur root fictif",
                    "Message": "Message inventé",
                    "Resolution": "Ajouter USER",
                    "Severity": "MEDIUM",
                    "Status": "FAIL",
                    "CauseMetadata": {
                        "Provider": "Dockerfile",
                        "StartLine": 3,
                        "EndLine": 4,
                        "Code": {"Lines": [{"Content": CODE_CITE_FICTIF}]},
                    },
                    "Traces": ["trace inventée"],
                },
                {
                    "ID": "DS-FICTIF-2",
                    "Title": "Règle réussie",
                    "Severity": "HIGH",
                    "Status": "PASS",
                },
            ],
        },
        {
            "Target": "/srv/trivy-fictif/.env",
            "Class": "secret",
            "Secrets": [
                {
                    "RuleID": "regle-fictive",
                    "Category": "Fictif",
                    "Severity": "HIGH",
                    "Title": "Jeton fictif",
                    "StartLine": 7,
                    "EndLine": 7,
                    "Match": f"TOKEN={SECRET_FICTIF}",
                    "Code": {"Lines": [{"Content": SECRET_FICTIF}]},
                    "Layer": {"DiffID": "sha256:couche", "CreatedBy": "x"},
                    "Offset": 12,
                }
            ],
        },
    ],
}

VERSION_AVEC_BASE = json.dumps(
    {
        "Version": "9.8.7",
        "VulnerabilityDB": {
            "Version": 2,
            "UpdatedAt": "2099-01-01T06:00:00.123456789Z",
            "NextUpdate": "2099-01-02T06:00:00Z",
            "DownloadedAt": "2099-01-01T07:00:00Z",
        },
    }
)
VERSION_PERIMEE = json.dumps(
    {
        "Version": "9.8.7",
        "VulnerabilityDB": {
            "Version": 2,
            "UpdatedAt": "2000-01-01T06:00:00Z",
            "NextUpdate": "2000-01-02T06:00:00Z",
        },
    }
)
VERSION_SANS_BASE = json.dumps({"Version": "9.8.7"})
VERSION_PERIMEE_AVEC_JAVA = json.dumps(
    {
        "Version": "9.8.7",
        "VulnerabilityDB": {
            "UpdatedAt": "2000-01-01T06:00:00Z",
            "NextUpdate": "2000-01-02T06:00:00Z",
        },
        "JavaDB": {
            "UpdatedAt": "2099-01-01T06:00:00Z",
            "NextUpdate": "2099-01-04T06:00:00Z",
        },
    }
)

ANNONCE_JAVA = trivy.t(
    "The Java database (about 1 GB) is downloaded or refreshed from"
    " mirror.gcr.io only when the scan meets Java archives (JAR, WAR)."
)
ANNONCE_REGLES = trivy.t(
    "The misconfiguration checks bundle is downloaded from mirror.gcr.io;"
    " the checks embedded in Trivy are the fallback."
)

FICHE_DOCKER = {
    "moteur": "docker",
    "binaire": "/usr/bin/docker",
    "sans_sudo": True,
    "avec_sudo": False,
    "docker_host": None,
}
FICHE_PODMAN = {
    "moteur": "podman",
    "binaire": "/usr/bin/podman",
    "sans_sudo": True,
    "avec_sudo": False,
    "docker_host": None,
}
IMAGES = [
    {
        "id": "7f1c7f1c7f1c",
        "depot": "depot-trivy-fictif/odoo-fictif",
        "etiquette": "9.9",
        "taille": "1GB",
        "age": "2 days ago",
    }
]


class TestInstallation(unittest.TestCase):
    ASSETS = [
        "trivy_9.8.7_checksums.txt",
        "trivy_9.8.7_checksums.txt.sigstore.json",
        "trivy_9.8.7_Linux-64bit.tar.gz",
        "trivy_9.8.7_Linux-64bit.tar.gz.sigstore.json",
        "trivy_9.8.7_Linux-64bit.deb",
        "trivy_9.8.7_Linux-ARM.tar.gz",
        "trivy_9.8.7_Linux-ARM64.tar.gz",
        "trivy_9.8.7_Linux-32bit.tar.gz",
        "trivy_9.8.7_macOS-64bit.tar.gz",
        "trivy_9.8.7_macOS-ARM64.tar.gz",
        "trivy_9.8.7_windows-64bit.zip",
    ]

    def test_un_seul_asset_par_plateforme(self):
        release = {"assets": [{"name": n} for n in self.ASSETS]}
        for systeme, arch, attendu in (
            ("linux", "amd64", "trivy_9.8.7_Linux-64bit.tar.gz"),
            ("linux", "arm64", "trivy_9.8.7_Linux-ARM64.tar.gz"),
            ("darwin", "amd64", "trivy_9.8.7_macOS-64bit.tar.gz"),
            ("darwin", "arm64", "trivy_9.8.7_macOS-ARM64.tar.gz"),
        ):
            asset, sommes = st.choisir_assets(
                release, *trivy.motifs_release(systeme, arch)
            )
            self.assertEqual(asset["name"], attendu)
            self.assertEqual(sommes["name"], "trivy_9.8.7_checksums.txt")

    def test_paquet_disponible(self):
        vus = []

        def executer(commande):
            vus.append(commande)
            return 0, ""

        self.assertTrue(
            trivy.paquet_disponible(
                famille="apt-get", plateforme="linux", executer=executer
            )
        )
        self.assertEqual(vus, [["apt-cache", "show", "trivy"]])
        self.assertFalse(
            trivy.paquet_disponible(
                famille="dnf",
                plateforme="linux",
                executer=lambda c: (100, ""),
            )
        )
        self.assertFalse(
            trivy.paquet_disponible(famille="inconnue", plateforme="linux")
        )
        self.assertTrue(trivy.paquet_disponible(plateforme="darwin"))

    def test_plan_mise_a_jour(self):
        self.assertEqual(
            trivy.plan_mise_a_jour(famille="dnf", plateforme="linux"),
            [["sudo", "dnf", "upgrade", "-y", "trivy"]],
        )
        self.assertEqual(
            trivy.plan_mise_a_jour(
                plateforme="darwin", which=lambda n: "/opt/brew"
            ),
            [["brew", "upgrade", "trivy"]],
        )
        self.assertEqual(
            trivy.plan_mise_a_jour(plateforme="darwin", which=lambda n: None),
            [],
        )
        plan = trivy.plan_mise_a_jour(famille="pacman", plateforme="linux")
        self.assertIn("trivy", plan[-1])

    def test_installation_sans_paquet_mene_a_la_release(self):
        self.assertEqual(trivy.INSTALLATION_SANS_PAQUET.paquets, {})
        self.assertEqual(trivy.INSTALLATION.release[0], "aquasecurity/trivy")


class TestVersion(unittest.TestCase):
    def test_json_avec_base(self):
        infos = trivy.lire_infos_version(VERSION_AVEC_BASE)
        self.assertEqual(infos["version"], (9, 8, 7))
        self.assertEqual(infos["base"]["mise_a_jour"].year, 2099)
        self.assertFalse(trivy.base_perimee(infos["base"]))

    def test_base_absente_ou_perimee(self):
        self.assertIsNone(trivy.lire_infos_version(VERSION_SANS_BASE)["base"])
        self.assertTrue(trivy.base_perimee(None))
        perimee = trivy.lire_infos_version(VERSION_PERIMEE)["base"]
        self.assertTrue(trivy.base_perimee(perimee))

    def test_base_java_et_options_sans_mise_a_jour(self):
        sans_java = trivy.lire_infos_version(VERSION_PERIMEE)
        self.assertIsNone(sans_java["java"])
        # Trivy refuse --skip-java-db-update tant que la base Java manque.
        self.assertEqual(
            trivy.options_sans_mise_a_jour(sans_java),
            ["--skip-db-update", "--skip-check-update"],
        )
        avec_java = trivy.lire_infos_version(VERSION_PERIMEE_AVEC_JAVA)
        self.assertFalse(trivy.base_perimee(avec_java["java"]))
        self.assertEqual(
            trivy.options_sans_mise_a_jour(avec_java),
            list(trivy.SAUTER_MISE_A_JOUR),
        )

    def test_texte_ou_vide(self):
        texte = trivy.lire_infos_version("Version: 9.8.7\n")
        self.assertEqual(texte["version"], (9, 8, 7))
        self.assertIsNone(texte["base"])
        self.assertIsNone(trivy.lire_infos_version("")["version"])
        self.assertIsNone(trivy.lire_infos_version("[1]")["version"])
        self.assertIsNone(trivy.lire_infos_version("[1]")["java"])

    def test_date_go(self):
        self.assertIsNone(trivy._date_go("pas une date"))
        moment = trivy._date_go("2099-01-01T06:00:00.5Z")
        self.assertEqual(moment.tzinfo, datetime.timezone.utc)

    def test_dossier_cache(self):
        self.assertEqual(
            trivy.dossier_cache({"TRIVY_CACHE_DIR": "/cache-fictif"}),
            "/cache-fictif",
        )
        self.assertEqual(
            trivy.dossier_cache(
                {"XDG_CACHE_HOME": "/xdg-fictif"}, plateforme="linux"
            ),
            "/xdg-fictif/trivy",
        )
        self.assertTrue(
            trivy.dossier_cache({}, plateforme="darwin").endswith(
                os.path.join("Library", "Caches", "trivy")
            )
        )


class TestCommandes(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.tmp)

    def test_prefixe_coupe_telemetrie_et_version(self):
        commande = trivy.commande_version("/bin/trivy")
        self.assertEqual(commande[0], "env")
        self.assertIn("TRIVY_DISABLE_TELEMETRY=true", commande)
        self.assertIn("TRIVY_SKIP_VERSION_CHECK=true", commande)
        self.assertEqual(
            commande[-4:], ["/bin/trivy", "version", "--format", "json"]
        )
        hote = trivy.prefixe_env("unix:///run/fictif.sock")
        self.assertEqual(hote[-1], "DOCKER_HOST=unix:///run/fictif.sock")

    def test_image_directe(self):
        commande = trivy.commande_image("/bin/trivy", image=IMAGE_FICTIVE)
        self.assertEqual(
            commande[-3:], ["--image-src", "docker", IMAGE_FICTIVE]
        )
        self.assertIn("--offline-scan", commande)
        i = commande.index("--exit-code")
        self.assertEqual(commande[i + 1], str(trivy.CODE_CONSTATS))
        i = commande.index("--scanners")
        self.assertEqual(commande[i + 1], "vuln,misconfig,secret")
        self.assertNotIn("--skip-db-update", commande)
        self.assertNotIn("remote", commande)

    def test_image_par_archive_et_options(self):
        commande = trivy.commande_image(
            "/bin/trivy",
            archive="/tmp-fictif/image.tar",
            severites=("high", "critical"),
            sauter=trivy.SAUTER_MISE_A_JOUR + ("--rm-fictif",),
        )
        self.assertEqual(commande[-2:], ["--input", "/tmp-fictif/image.tar"])
        self.assertNotIn("--image-src", commande)
        i = commande.index("--severity")
        self.assertEqual(commande[i + 1], "HIGH,CRITICAL")
        for option in trivy.SAUTER_MISE_A_JOUR:
            self.assertIn(option, commande)
        self.assertNotIn("--rm-fictif", commande)

    def test_image_refusee(self):
        for mauvaise in ("-x", "a b", "", "--input=/x"):
            with self.assertRaises(ValueError, msg=mauvaise):
                trivy.commande_image(image=mauvaise)
        with self.assertRaises(ValueError):
            trivy.commande_image()
        with self.assertRaises(ValueError):
            trivy.commande_image(image="a", archive="b")

    def test_config_fs_sbom(self):
        config = trivy.commande_config(
            "/bin/trivy", self.tmp, sauter=trivy.SAUTER_MISE_A_JOUR
        )
        self.assertEqual(config[config.index("/bin/trivy") + 1], "config")
        self.assertIn(trivy.MOTIF_DOCKERFILE, config)
        self.assertIn("--skip-check-update", config)
        # `trivy config` ne connaît pas les options des bases.
        self.assertNotIn("--skip-db-update", config)
        self.assertEqual(config[-1], self.tmp)
        fs = trivy.commande_fs("/bin/trivy", self.tmp)
        self.assertEqual(fs[fs.index("/bin/trivy") + 1], "fs")
        self.assertEqual(fs[-1], self.tmp)
        sbom = trivy.commande_sbom("/bin/trivy", image=IMAGE_FICTIVE)
        i = sbom.index("--format")
        self.assertEqual(sbom[i + 1], "cyclonedx")
        self.assertNotIn("--exit-code", sbom)

    def test_chemin_valide(self):
        with self.assertRaises(ValueError):
            trivy.commande_fs(chemin=os.path.join(self.tmp, "absent"))
        with self.assertRaises(ValueError):
            trivy.valider_chemin("-r")
        self.assertEqual(trivy.valider_chemin(f" {self.tmp} "), self.tmp)

    def test_lecture_directe(self):
        self.assertTrue(trivy.lecture_directe(FICHE_DOCKER))
        self.assertFalse(trivy.lecture_directe(FICHE_PODMAN))
        sudo = dict(FICHE_DOCKER, sans_sudo=False, avec_sudo=True)
        self.assertFalse(trivy.lecture_directe(sudo))


class TestFichiersDuDepot(unittest.TestCase):
    def test_images_des_fichiers_compose(self):
        tmp = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, tmp)
        os.makedirs(os.path.join(tmp, "docker"))
        racine = os.path.join(tmp, "docker-compose.yml")
        with open(racine, "w") as f:
            f.write(
                "services:\n  odoo:\n    image: depot-trivy-fictif/a:1\n"
                "  db:\n    image: 'depot-trivy-fictif/b:2'  # commentaire\n"
            )
        autre = os.path.join(tmp, "docker", "docker-compose_fictif.yml")
        with open(autre, "w") as f:
            f.write("services:\n  x:\n    image: depot-trivy-fictif/a:1\n")
        with open(os.path.join(tmp, "docker", "Dockerfile"), "w") as f:
            f.write("FROM scratch\n")
        fichiers = trivy.fichiers_compose(tmp)
        self.assertEqual(fichiers, [racine, autre])
        self.assertEqual(
            trivy.images_compose(fichiers),
            [
                (racine, "depot-trivy-fictif/a:1"),
                (racine, "depot-trivy-fictif/b:2"),
            ],
        )


class TestRapport(unittest.TestCase):
    def setUp(self):
        self.rapport = trivy.Rapport(trivy.assainir(copy.deepcopy(ANALYSE)))

    def test_assainir_retire_secret_code_et_environnement(self):
        texte = json.dumps(self.rapport.donnees)
        for interdit in (
            SECRET_FICTIF,
            MOT_DE_PASSE_FICTIF,
            CODE_CITE_FICTIF,
            "trace inventée",
            "CreatedBy",
        ):
            self.assertNotIn(interdit, texte)
        secret = self.rapport.resultats[3]["Secrets"][0]
        self.assertEqual(secret["RuleID"], "regle-fictive")
        self.assertEqual(secret["Layer"], {"DiffID": "sha256:couche"})
        cause = self.rapport.resultats[2]["Misconfigurations"][0]
        self.assertEqual(cause["CauseMetadata"]["StartLine"], 3)
        self.assertEqual(
            self.rapport.donnees["Metadata"]["OS"]["Family"], "debian"
        )
        self.assertEqual(trivy.assainir("pas un dict"), {})

    def test_constats_tries_et_pass_ignore(self):
        constats = self.rapport.constats
        self.assertEqual(len(constats), 5)
        self.assertEqual(constats[0].ident, "CVE-0000-97101")
        self.assertEqual(constats[0].niveau, "critical")
        self.assertNotIn("DS-FICTIF-2", [c.ident for c in constats])
        config = next(c for c in constats if c.genre == trivy.CONFIGURATION)
        self.assertEqual(config.ligne, "3-4")
        secret = next(c for c in constats if c.genre == trivy.SECRET)
        self.assertEqual(secret.ligne, "7")
        self.assertEqual(self.rapport.paquets, 2)

    def test_comptes(self):
        constats = self.rapport.constats
        self.assertEqual(
            trivy.par_niveau(constats),
            [
                ("critical", 1),
                ("high", 2),
                ("medium", 1),
                ("low", 1),
                ("unknown", 0),
            ],
        )
        self.assertEqual(
            trivy.par_genre(constats),
            [
                (trivy.VULNERABILITE, 3),
                (trivy.CONFIGURATION, 1),
                (trivy.SECRET, 1),
            ],
        )
        self.assertEqual(dict(trivy.par_classe(constats))["os-pkgs"], 2)
        self.assertEqual(
            trivy.par_niveau(constats, trivy.SECRET)[1], ("high", 1)
        )

    def test_filtrer(self):
        constats = self.rapport.constats
        self.assertEqual(len(trivy.filtrer(constats, niveau_min="high")), 3)
        self.assertEqual(
            [c.ident for c in trivy.filtrer(constats, paquet="LIBFICT")],
            ["CVE-0000-97101"],
        )
        self.assertEqual(
            len(trivy.filtrer(constats, ident="cve-0000", genre="")), 2
        )
        self.assertEqual(len(trivy.filtrer(constats, genre="secret")), 1)
        self.assertEqual(len(trivy.filtrer(constats, paquet="dockerfile")), 1)
        for mauvais in ({"niveau_min": "unknown"}, {"genre": "autre"}):
            with self.assertRaises(ValueError):
                trivy.filtrer(constats, **mauvais)

    def test_entrees(self):
        trouvees = self.rapport.entrees("ghsa-FICT-ive0-TRV1")
        self.assertEqual(len(trouvees), 1)
        self.assertEqual(trouvees[0][1], trivy.VULNERABILITE)
        self.assertEqual(
            self.rapport.entrees("avd-ds-fictif-1")[0][1], trivy.CONFIGURATION
        )
        self.assertEqual(self.rapport.entrees("regle-fictive")[0][1], "secret")
        self.assertEqual(self.rapport.entrees(""), [])

    def test_comparer(self):
        nouveau_json = copy.deepcopy(ANALYSE)
        os_pkgs = nouveau_json["Results"][0]
        # La distribution change de version : la cible change, pas le
        # constat.
        os_pkgs["Target"] = f"{IMAGE_FICTIVE} (debian 99.2)"
        os_pkgs["Vulnerabilities"].pop(1)
        os_pkgs["Vulnerabilities"].append(
            {
                "VulnerabilityID": "CVE-0000-97103",
                "PkgName": "libfictive",
                "InstalledVersion": "1.0",
                "Severity": "MEDIUM",
            }
        )
        nouveau_json["Results"][3]["Secrets"][0]["StartLine"] = 99
        nouveau = trivy.Rapport(trivy.assainir(nouveau_json))
        ecart = trivy.comparer(self.rapport, nouveau)
        self.assertEqual(
            [c.ident for c in ecart["apparus"]], ["CVE-0000-97103"]
        )
        self.assertEqual(
            [c.ident for c in ecart["resolus"]], ["CVE-0000-97102"]
        )

    def test_donnees_inattendues_ne_cassent_rien(self):
        bizarre = {
            "Metadata": "pas un dict",
            "Results": [
                None,
                "texte",
                {
                    "Target": None,
                    "Vulnerabilities": [
                        None,
                        {"VulnerabilityID": "CVE-0000-97104", "PkgName": None},
                    ],
                    "Misconfigurations": {"ID": "pas une liste"},
                    "Secrets": ["pas un dict"],
                    "Packages": "rien",
                },
                {"Target": "b", "Vulnerabilities": [{"PkgName": "z"}]},
            ],
        }
        rapport = trivy.Rapport(trivy.assainir(bizarre))
        constats = rapport.constats
        self.assertEqual(
            sorted(c.ident for c in constats), ["", "CVE-0000-97104"]
        )
        self.assertEqual(rapport.paquets, 0)
        self.assertEqual(len(rapport.entrees("cve-0000-97104")), 1)
        self.assertIn("CVE-0000-97104", trivy.en_markdown(rapport))
        brut = trivy.Rapport(bizarre)
        self.assertEqual(len(brut.constats), 2)
        self.assertEqual(brut.cibles[0], ("", "", ""))

    def test_url_publique(self):
        self.assertEqual(
            trivy.url_publique("cve-0000-97101"),
            "https://nvd.nist.gov/vuln/detail/CVE-0000-97101",
        )
        self.assertEqual(
            trivy.url_publique("GHSA-fict-ive0-trv1"),
            "https://github.com/advisories/GHSA-fict-ive0-trv1",
        )
        self.assertEqual(trivy.url_publique("DS-FICTIF-1"), "")
        self.assertEqual(
            trivy.url_publique("x", "https://y.invalid"), "https://y.invalid"
        )

    def test_markdown(self):
        rapport = trivy.Rapport(
            self.rapport.donnees,
            dossier="/x/20990101-000000_image",
            meta={"genre": "image", "cible": IMAGE_FICTIVE, "partiel": True},
        )
        texte = trivy.en_markdown(rapport)
        self.assertIn("# Trivy — 20990101-000000_image", texte)
        self.assertIn(
            "[CVE-0000-97101](https://exemple-trivy-fictif.invalid/cve)", texte
        )
        self.assertIn("/srv/trivy-fictif/.env:7", texte)
        self.assertIn(trivy._texte_partiel(), texte)
        self.assertNotIn(SECRET_FICTIF, texte)
        self.assertEqual(texte.count("|---" * 8 + "|"), 1)
        vide = trivy.en_markdown(trivy.Rapport({"Results": []}))
        self.assertIn(trivy.t("None."), vide)


class TestTableauDeBord(unittest.TestCase):
    def setUp(self):
        self.base = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.base)

    def _ranger(self, donnees, suffixe, meta=None, nom=trivy.NOM_JSON):
        dossier = st.creer_dossier(trivy.OUTIL, suffixe, base=self.base)
        st.ecrire_prive(os.path.join(dossier, nom), json.dumps(donnees))
        if meta is not None:
            st.ecrire_prive(
                os.path.join(dossier, trivy.NOM_META), json.dumps(meta)
            )
        return dossier

    def test_jamais(self):
        ligne = trivy.resume_tableau_de_bord(base=self.base)
        self.assertEqual(ligne["etat"], st.ETAT_JAMAIS)
        self.assertEqual(ligne["cle"], "trivy")
        # Une nomenclature seule n'est pas une analyse.
        self._ranger({"bomFormat": "CycloneDX"}, "sbom", nom=trivy.NOM_SBOM)
        ligne = trivy.resume_tableau_de_bord(base=self.base)
        self.assertEqual(ligne["etat"], st.ETAT_JAMAIS)

    def test_critique_avec_details(self):
        dossier = self._ranger(
            trivy.assainir(ANALYSE),
            "image_x",
            meta={"genre": "image", "cible": IMAGE_FICTIVE},
        )
        ligne = trivy.resume_tableau_de_bord(base=self.base)
        self.assertEqual(ligne["etat"], st.ETAT_CRITIQUE)
        self.assertEqual(ligne["dossier"], dossier)
        self.assertIn("5", ligne["titre"])
        self.assertIn("critical 1", ligne["titre"])
        self.assertTrue(any(IMAGE_FICTIVE in d for d in ligne["details"]))
        self.assertNotIn(SECRET_FICTIF, json.dumps(ligne))

    def test_un_secret_seul_est_critique(self):
        donnees = {
            "Results": [
                {
                    "Target": "f",
                    "Secrets": [{"RuleID": "r", "Severity": "LOW"}],
                }
            ]
        }
        self._ranger(donnees, "fs")
        ligne = trivy.resume_tableau_de_bord(base=self.base)
        self.assertEqual(ligne["etat"], st.ETAT_CRITIQUE)

    def test_attention_puis_ok(self):
        moyen = {
            "Results": [
                {
                    "Target": "Dockerfile",
                    "Misconfigurations": [
                        {"ID": "DS-FICTIF-1", "Severity": "MEDIUM"}
                    ],
                }
            ]
        }
        self._ranger(moyen, "a_config")
        ligne = trivy.resume_tableau_de_bord(base=self.base)
        self.assertEqual(ligne["etat"], st.ETAT_ATTENTION)
        self._ranger({"Results": []}, "b_config")
        ligne = trivy.resume_tableau_de_bord(base=self.base)
        self.assertEqual(ligne["etat"], st.ETAT_OK)
        self._ranger({}, "c_config", meta={"partiel": True})
        ligne = trivy.resume_tableau_de_bord(base=self.base)
        self.assertEqual(ligne["etat"], st.ETAT_ATTENTION)

    def test_illisible_ne_leve_pas(self):
        dossier = st.creer_dossier(trivy.OUTIL, "image", base=self.base)
        st.ecrire_prive(os.path.join(dossier, trivy.NOM_JSON), "pas du JSON")
        ligne = trivy.resume_tableau_de_bord(base=self.base)
        self.assertEqual(ligne["etat"], st.ETAT_INCONNU)
        self.assertEqual(ligne["dossier"], dossier)
        with patch.object(
            st, "executions_connues", side_effect=RuntimeError("boum")
        ):
            ligne = trivy.resume_tableau_de_bord(base=self.base)
        self.assertEqual(ligne["etat"], st.ETAT_INCONNU)


class _Menu(trivy.TrivyMenuMixin):
    def __init__(self, lanceur):
        self.lanceur = lanceur
        self.execute = None

    def _trivy_lancer_vers(self, commande, chemin):
        return self.lanceur(commande, chemin)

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
        self.racine = os.path.join(self.tmp, "depot")
        os.makedirs(os.path.join(self.racine, "docker"))
        with open(os.path.join(self.racine, "docker-compose.yml"), "w") as f:
            f.write(f"services:\n  odoo:\n    image: {IMAGE_FICTIVE}\n")
        self.commandes = []
        self.version = VERSION_AVEC_BASE
        self.fiches = [FICHE_DOCKER]
        for module, cible, valeur in (
            (
                st,
                "dossier_rapports",
                lambda outil, base=None: os.path.join(self.tmp, outil),
            ),
            (st, "racine", lambda: self.racine),
            (st, "binaire", lambda nom, **_: f"/usr/bin/{nom}"),
            (st, "sortie", lambda c, timeout=60: (0, self.version)),
            (cr, "etats", lambda lanceur=None: self.fiches),
            (cr, "lister_images", lambda fiche, lanceur=None: IMAGES),
        ):
            patcher = patch.object(module, cible, valeur)
            patcher.start()
            self.addCleanup(patcher.stop)

    def _lanceur(self, code=trivy.CODE_CONSTATS, donnees=ANALYSE):
        def lancer(commande, chemin):
            self.commandes.append(commande)
            if os.path.basename(chemin) == trivy.NOM_ARCHIVE:
                with open(chemin, "w") as f:
                    f.write("archive fictive")
                return 0
            st.ecrire_prive(chemin, json.dumps(donnees))
            return code

        return lancer

    def _lancer(self, *methodes, reponses=(), lanceur=None):
        menu = _Menu(lanceur or self._lanceur())
        sortie = io.StringIO()
        with patch(
            "builtins.input", side_effect=list(reponses)
        ), redirect_stdout(sortie):
            for nom, *args in methodes:
                getattr(menu, nom)(*args)
        return menu, sortie.getvalue()

    def _executions(self):
        return st.executions_connues(trivy.OUTIL, trivy.NOM_JSON)

    def test_scan_image_directe_garde_un_rapport_assaini(self):
        _, texte = self._lancer(("execute_trivy_scan_image",), reponses=[""])
        (dossier,) = self._executions()
        self.assertEqual(stat.S_IMODE(os.stat(dossier).st_mode), 0o700)
        for nom in (trivy.NOM_JSON, trivy.NOM_META):
            mode = os.stat(os.path.join(dossier, nom)).st_mode
            self.assertEqual(stat.S_IMODE(mode), 0o600, nom)
        (commande,) = self.commandes
        self.assertEqual(
            commande[-3:], ["--image-src", "docker", IMAGE_FICTIVE]
        )
        self.assertNotIn("--skip-db-update", commande)
        with open(os.path.join(dossier, trivy.NOM_JSON)) as f:
            brut = f.read()
        self.assertNotIn(SECRET_FICTIF, brut)
        self.assertNotIn(MOT_DE_PASSE_FICTIF, brut)
        meta = st.lire_json(os.path.join(dossier, trivy.NOM_META))
        self.assertEqual(meta["cible"], IMAGE_FICTIVE)
        self.assertEqual(meta["version"], "9.8.7")
        self.assertEqual(meta["code"], trivy.CODE_CONSTATS)
        self.assertFalse(meta["partiel"])
        self.assertIn("check.trivy.dev", texte)
        self.assertIn("[CRITICAL] CVE-0000-97101", texte)
        self.assertNotIn(SECRET_FICTIF, texte)
        self.assertNotIn(trivy.NOM_BRUT, os.listdir(dossier))
        # La base Java absente du cache s'annonce ; les règles aussi.
        self.assertIn(ANNONCE_JAVA, texte)
        self.assertIn(ANNONCE_REGLES, texte)

    def test_podman_passe_par_une_archive_effacee(self):
        self.fiches = [FICHE_PODMAN]
        self._lancer(("execute_trivy_scan_image",), reponses=["1"])
        export, scan = self.commandes
        self.assertEqual(
            export, ["podman", "save", "depot-trivy-fictif/odoo-fictif:9.9"]
        )
        self.assertEqual(scan[-2], "--input")
        self.assertTrue(scan[-1].endswith(trivy.NOM_ARCHIVE))
        (dossier,) = self._executions()
        self.assertNotIn(trivy.NOM_ARCHIVE, os.listdir(dossier))

    def test_export_rate_ne_laisse_rien(self):
        self.fiches = [FICHE_PODMAN]

        def lancer(commande, chemin):
            self.commandes.append(commande)
            return 125

        _, texte = self._lancer(
            ("execute_trivy_scan_image",), reponses=[""], lanceur=lancer
        )
        self.assertEqual(len(self.commandes), 1)
        self.assertEqual(os.listdir(os.path.join(self.tmp, "trivy")), [])
        self.assertIn(trivy.t("The image export failed."), texte)

    def test_premiere_base_annoncee_et_refusable(self):
        self.version = VERSION_SANS_BASE
        _, texte = self._lancer(
            ("execute_trivy_scan_image",), reponses=["", "n"]
        )
        self.assertIn("mirror.gcr.io", texte)
        self.assertIn(trivy.dossier_cache(), texte)
        self.assertEqual(self.commandes, [])
        self.assertFalse(os.path.isdir(os.path.join(self.tmp, "trivy")))

    def test_base_perimee_garde_le_cache_sur_refus(self):
        self.version = VERSION_PERIMEE
        self._lancer(("execute_trivy_scan_image",), reponses=["", "n"])
        (commande,) = self.commandes
        self.assertIn("--skip-db-update", commande)
        self.assertIn("--skip-check-update", commande)
        self.assertNotIn("--skip-java-db-update", commande)
        self.version = VERSION_PERIMEE_AVEC_JAVA
        _, texte = self._lancer(
            ("execute_trivy_scan_fs",), reponses=[self.racine, "n"]
        )
        for option in trivy.SAUTER_MISE_A_JOUR:
            self.assertIn(option, self.commandes[-1])
        self.assertNotIn(ANNONCE_JAVA, texte)

    def test_aucun_moteur(self):
        self.fiches = [dict(FICHE_DOCKER, sans_sudo=False)]
        _, texte = self._lancer(("execute_trivy_scan_image",))
        self.assertIn("docker, podman", texte)
        self.assertEqual(self.commandes, [])

    def test_echec_ne_laisse_pas_de_dossier(self):
        for code in (1, 0, trivy.CODE_CONSTATS):

            def lancer(commande, chemin, code=code):
                st.ecrire_prive(chemin, "Erreur fictive")
                return code

            self._lancer(
                ("execute_trivy_scan_image",), reponses=[""], lanceur=lancer
            )
            self.assertEqual(os.listdir(os.path.join(self.tmp, "trivy")), [])

    def test_interruption_ne_laisse_ni_brut_ni_analyse(self):
        def lancer(commande, chemin):
            st.ecrire_prive(chemin, json.dumps(ANALYSE))
            raise KeyboardInterrupt

        with self.assertRaises(KeyboardInterrupt):
            self._lancer(
                ("execute_trivy_scan_image",), reponses=[""], lanceur=lancer
            )
        (dossier,) = os.listdir(os.path.join(self.tmp, "trivy"))
        self.assertEqual(
            os.listdir(os.path.join(self.tmp, "trivy", dossier)), []
        )
        self.assertEqual(self._executions(), [])

    def test_code_inattendu_avec_json_est_partiel(self):
        self._lancer(
            ("execute_trivy_scan_image",),
            reponses=[""],
            lanceur=self._lanceur(code=1),
        )
        (dossier,) = self._executions()
        meta = st.lire_json(os.path.join(dossier, trivy.NOM_META))
        self.assertTrue(meta["partiel"])

    def test_scan_config_et_images_compose(self):
        _, texte = self._lancer(("execute_trivy_scan_config",))
        (commande,) = self.commandes
        self.assertEqual(
            commande[commande.index("/usr/bin/trivy") + 1], "config"
        )
        self.assertEqual(commande[-1], os.path.join(self.racine, "docker"))
        self.assertIn(IMAGE_FICTIVE, texte)
        self.assertIn("mirror.gcr.io", texte)
        (dossier,) = self._executions()
        self.assertTrue(dossier.endswith("_config_docker"))

    def test_scan_fs_valide_le_chemin(self):
        _, texte = self._lancer(("execute_trivy_scan_fs",), reponses=["-rf"])
        self.assertEqual(self.commandes, [])
        self.assertIn(trivy.t("Path not found:"), texte)
        self._lancer(("execute_trivy_scan_fs",), reponses=[self.racine])
        (commande,) = self.commandes
        self.assertEqual(commande[-1], self.racine)

    def test_sbom_hors_des_analyses(self):
        cyclonedx = {"bomFormat": "CycloneDX", "components": []}
        _, texte = self._lancer(
            ("execute_trivy_sbom",),
            reponses=[""],
            lanceur=self._lanceur(code=0, donnees=cyclonedx),
        )
        (commande,) = self.commandes
        self.assertIn("cyclonedx", commande)
        self.assertNotIn("--scanners", commande)
        self.assertIn(ANNONCE_JAVA, texte)
        self.assertEqual(self._executions(), [])
        (dossier,) = os.listdir(os.path.join(self.tmp, "trivy"))
        chemin = os.path.join(self.tmp, "trivy", dossier, trivy.NOM_SBOM)
        self.assertEqual(stat.S_IMODE(os.stat(chemin).st_mode), 0o600)
        self.assertIn(trivy.t("SBOM written:"), texte)

    def _deux_scans(self):
        self._lancer(("execute_trivy_scan_image",), reponses=[""])
        premier = self._executions()[0]
        os.rename(premier, premier.replace("_image_", "_a_image_"))
        plus_tard = copy.deepcopy(ANALYSE)
        plus_tard["Results"][0]["Vulnerabilities"].pop(0)
        self._lancer(
            ("execute_trivy_scan_image",),
            reponses=[""],
            lanceur=self._lanceur(donnees=plus_tard),
        )

    def test_analyse_des_rapports(self):
        self._deux_scans()
        _, texte = self._lancer(
            ("execute_trivy_summary",),
            ("execute_trivy_list",),
            ("execute_trivy_details",),
            ("execute_trivy_compare",),
            ("execute_trivy_export",),
            reponses=[
                "2",
                "2",
                "",
                "high",
                "",
                "",
                "2",
                "cve-0000-97101",
                "",
                "",
                "",
            ],
        )
        self.assertIn(trivy.t("By class:"), texte)
        self.assertIn("os-pkgs", texte)
        self.assertIn("GHSA-fict-ive0-trv1", texte)
        self.assertIn("Texte de détail inventé.", texte)
        self.assertIn("https://exemple-trivy-fictif.invalid/cve", texte)
        self.assertIn(" - [CRITICAL] CVE-0000-97101", texte)
        self.assertNotIn(SECRET_FICTIF, texte)
        markdown = os.path.join(self._executions()[0], trivy.NOM_MARKDOWN)
        self.assertEqual(stat.S_IMODE(os.stat(markdown).st_mode), 0o600)

    def test_filtre_incompris(self):
        self._lancer(("execute_trivy_scan_image",), reponses=[""])
        _, texte = self._lancer(
            ("execute_trivy_list",), reponses=["", "x", "", "", ""]
        )
        self.assertIn(trivy.t("Error, cannot understand value"), texte)

    def test_details_absent_donne_la_fiche(self):
        self._lancer(("execute_trivy_scan_image",), reponses=[""])
        _, texte = self._lancer(
            ("execute_trivy_details",), reponses=["", "CVE-0000-97199"]
        )
        self.assertIn("nvd.nist.gov/vuln/detail/CVE-0000-97199", texte)

    def test_sans_rapport(self):
        _, texte = self._lancer(
            ("execute_trivy_summary",), ("execute_trivy_compare",)
        )
        self.assertIn(trivy.t("Two scans are needed to compare."), texte)

    def test_statut(self):
        self._lancer(("execute_trivy_scan_image",), reponses=[""])
        _, texte = self._lancer(("execute_trivy_status",))
        self.assertIn("/usr/bin/trivy", texte)
        self.assertIn("9.8.7", texte)
        self.assertIn("2099-01-01 06:00 UTC", texte)
        self.assertIn("docker:", texte)
        self.assertIn(trivy.t("finding(s)"), texte)


if __name__ == "__main__":
    unittest.main()
