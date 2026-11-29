#!/usr/bin/env python3
# © 2026 TechnoLibre (http://www.technolibre.ca)
# License AGPL-3.0 or later (http://www.gnu.org/licenses/agpl)

"""OSV-Scanner de TODO › Execute › Security.

OSV-Scanner n'est jamais lancé ni téléchargé : les commandes se vérifient
en listes d'arguments, et l'analyse du menu est simulée par un lanceur qui
écrit un JSON fictif là où l'outil l'aurait écrit. Le JSON ci-dessous suit
la forme documentée de la sortie `--format json` ; ses paquets, ses
identifiants de vulnérabilité et ses chemins sont inventés.
"""

import copy
import datetime
import io
import json
import os
import shutil
import stat
import subprocess
import tempfile
import unittest
from contextlib import redirect_stdout
from unittest.mock import patch

from script.todo import security_osv as osv
from script.todo import security_tools as st

SOURCE_POETRY = "/projet-osv-fictif/poetry.lock"
SOURCE_NPM = "/projet-osv-fictif/package-lock.json"

ANALYSE = {
    "results": [
        {
            "source": {"path": SOURCE_POETRY, "type": "lockfile"},
            "packages": [
                {
                    "package": {
                        "name": "paquet_fictif",
                        "version": "1.0.0",
                        "ecosystem": "PyPI",
                    },
                    "vulnerabilities": [
                        {
                            "id": "GHSA-fict-ive0-0001",
                            "aliases": ["CVE-0000-90001", "PYSEC-0000-91"],
                            "summary": "Injection fictive dans paquet-fictif",
                            "details": "Texte de détail inventé.",
                            "published": "2026-01-02T03:04:05Z",
                            "severity": [
                                {
                                    "type": "CVSS_V3",
                                    "score": "CVSS:3.1/AV:N/AC:L/PR:N/UI:N/"
                                    "S:U/C:H/I:H/A:H",
                                }
                            ],
                            "affected": [
                                {
                                    "package": {
                                        "name": "paquet-fictif",
                                        "ecosystem": "PyPI",
                                    },
                                    "ranges": [
                                        {
                                            "type": "ECOSYSTEM",
                                            "events": [
                                                {"introduced": "0"},
                                                {"fixed": "1.0.1"},
                                            ],
                                        }
                                    ],
                                },
                                {
                                    "package": {
                                        "name": "autre-paquet-fictif",
                                        "ecosystem": "PyPI",
                                    },
                                    "ranges": [
                                        {"events": [{"fixed": "9.9.9"}]}
                                    ],
                                },
                            ],
                            "references": [
                                {"url": "https://exemple-fictif.invalid/a"}
                            ],
                        },
                        {
                            "id": "PYSEC-0000-91",
                            "aliases": ["GHSA-fict-ive0-0001"],
                            "details": "Première ligne inventée.\nSuite.",
                            "affected": [
                                {
                                    "package": {"name": "paquet-fictif"},
                                    "ranges": [
                                        {
                                            "events": [
                                                {"introduced": "0"},
                                                {"fixed": "1.0.1"},
                                                {"fixed": "2.0.0"},
                                            ]
                                        }
                                    ],
                                }
                            ],
                        },
                        {
                            "id": "GHSA-fict-ive0-0002",
                            "summary": "Fuite fictive",
                        },
                    ],
                    "groups": [
                        {
                            "ids": ["GHSA-fict-ive0-0001", "PYSEC-0000-91"],
                            "aliases": [
                                "CVE-0000-90001",
                                "GHSA-fict-ive0-0001",
                                "PYSEC-0000-91",
                            ],
                            "max_severity": "9.8",
                        },
                        {
                            "ids": ["GHSA-fict-ive0-0002"],
                            "aliases": ["GHSA-fict-ive0-0002"],
                            "max_severity": "5.3",
                        },
                    ],
                },
                {
                    "package": {
                        "name": "paquet-sain-fictif",
                        "version": "3.0.0",
                        "ecosystem": "PyPI",
                    }
                },
            ],
        },
        {
            "source": {"path": SOURCE_NPM, "type": "lockfile"},
            "packages": [
                {
                    "package": {
                        "name": "module-fictif",
                        "version": "0.1.0",
                        "ecosystem": "npm",
                    },
                    "vulnerabilities": [
                        {
                            "id": "GHSA-fict-ive0-0003",
                            "summary": "Déni de service fictif",
                            "database_specific": {"severity": "MODERATE"},
                        }
                    ],
                },
                {
                    "package": {
                        "name": "module-sans-score-fictif",
                        "version": "0.2.0",
                        "ecosystem": "npm",
                    },
                    "vulnerabilities": [{"id": "GHSA-fict-ive0-0004"}],
                    "groups": [
                        {"ids": ["GHSA-fict-ive0-0004"], "max_severity": ""}
                    ],
                },
            ],
        },
    ]
}

META = {"cible": "root", "hors_ligne": False, "tous_paquets": True}

# Les noms d'assets de la release, tels que l'API les liste.
ASSETS_RELEASE = (
    "multiple.intoto.jsonl",
    "osv-scanner_darwin_amd64",
    "osv-scanner_darwin_arm64",
    "osv-scanner_linux_amd64",
    "osv-scanner_linux_arm64",
    "osv-scanner_SHA256SUMS",
    "osv-scanner_windows_amd64.exe",
    "osv-scanner_windows_arm64.exe",
)

VERSION_V2 = (
    "osv-scanner version: 2.7.1\n"
    "osv-scalibr version: 0.3.4\n"
    "commit: 0000000\n"
    "built at: 2026-01-02T03:04:05Z\n"
)


class TestInstallation(unittest.TestCase):
    def test_seuls_arch_et_tumbleweed_ont_un_paquet(self):
        self.assertEqual(
            osv.paquets(os_id="debian"), {"pacman": [osv.BINAIRE]}
        )
        self.assertEqual(
            osv.paquets(os_id="opensuse-tumbleweed")["zypper"], [osv.BINAIRE]
        )
        self.assertNotIn("zypper", osv.paquets(os_id="opensuse-leap"))

    def test_debian_et_fedora_passent_par_la_release(self):
        for famille in ("apt-get", "dnf"):
            self.assertEqual(
                st.plan_paquets(
                    osv.paquets(os_id=""), famille=famille, plateforme="linux"
                ),
                [],
                famille,
            )
        etapes = st.plan_paquets(
            osv.paquets(os_id="arch"), famille="pacman", plateforme="linux"
        )
        self.assertEqual(etapes[-1][-1], "osv-scanner")

    def test_les_motifs_designent_un_seul_asset_chacun(self):
        release = {
            "assets": [
                {"name": nom, "browser_download_url": nom}
                for nom in ASSETS_RELEASE
            ]
        }
        for systeme, arch in (
            ("linux", "amd64"),
            ("linux", "arm64"),
            ("darwin", "arm64"),
        ):
            asset, sommes = st.choisir_assets(
                release, *osv.motifs_release(systeme, arch)
            )
            self.assertEqual(asset["name"], f"osv-scanner_{systeme}_{arch}")
            self.assertEqual(sommes["name"], "osv-scanner_SHA256SUMS")

    def test_la_somme_se_lit_dans_le_format_de_la_release(self):
        sommes = (
            f"{'a' * 64}  osv-scanner_linux_amd64\n"
            f"{'b' * 64}  osv-scanner_linux_arm64\n"
        )
        self.assertEqual(
            st.somme_attendue(sommes, "osv-scanner_linux_arm64"), "b" * 64
        )

    def test_installation(self):
        inst = osv.installation(os_id="")
        self.assertEqual(inst.binaire, "osv-scanner")
        self.assertEqual(inst.brew, "osv-scanner")
        self.assertEqual(inst.release[0], "google/osv-scanner")
        self.assertIsNone(inst.pip)


class TestVersion(unittest.TestCase):
    def test_version_de_l_outil_et_non_de_scalibr(self):
        texte = "osv-scalibr version: 0.3.4\nosv-scanner version: 2.7.1\n"
        self.assertEqual(osv.version_outil(texte), (2, 7, 1))
        self.assertEqual(osv.version_outil(VERSION_V2), (2, 7, 1))

    def test_version_v1_et_repli(self):
        self.assertEqual(
            osv.version_outil("osv-scanner version: 1.9.2\ncommit: n/a\n"),
            (1, 9, 2),
        )
        self.assertEqual(osv.version_outil("v1.4"), (1, 4))
        self.assertIsNone(osv.version_outil("rien"))

    def test_syntaxe(self):
        self.assertEqual(osv.syntaxe((1, 9, 2)), osv.SYNTAXE_V1)
        self.assertEqual(osv.syntaxe((2, 0, 0)), osv.SYNTAXE_V2)
        self.assertEqual(osv.syntaxe((3, 1)), osv.SYNTAXE_V2)
        self.assertEqual(osv.syntaxe(None), osv.SYNTAXE_V2)


class TestCommande(unittest.TestCase):
    def test_v2_sans_descendre(self):
        commande = osv.commande_scan(osv.SYNTAXE_V2, dossiers=["/d"])
        self.assertEqual(
            commande,
            [
                "osv-scanner",
                "scan",
                "source",
                "--format",
                "json",
                "--all-packages",
                "/d",
            ],
        )

    def test_v2_recursif_hors_ligne_et_fichier(self):
        commande = osv.commande_scan(
            osv.SYNTAXE_V2,
            fichiers=["/d/poetry.lock"],
            recursif=True,
            hors_ligne=True,
            osv="/opt/osv-scanner",
        )
        self.assertEqual(commande[0], "/opt/osv-scanner")
        self.assertIn("-r", commande)
        self.assertIn("--offline", commande)
        self.assertIn("--download-offline-databases", commande)
        self.assertEqual(
            commande[commande.index("--lockfile") + 1], "/d/poetry.lock"
        )
        self.assertFalse(any("experimental" in a for a in commande))

    def test_v1_sans_sous_commande(self):
        commande = osv.commande_scan(
            osv.SYNTAXE_V1, dossiers=["/d"], recursif=True, hors_ligne=True
        )
        self.assertEqual(commande[:3], ["osv-scanner", "--format", "json"])
        self.assertNotIn("scan", commande)
        self.assertNotIn("--all-packages", commande)
        self.assertIn("--experimental-offline", commande)
        self.assertIn("--experimental-download-offline-databases", commande)
        self.assertEqual(commande[-2:], ["-r", "/d"])

    def test_requirements_au_nom_libre(self):
        chemin = "/d/requirements.dev.txt"
        self.assertEqual(
            osv.argument_lockfile(chemin, osv.SYNTAXE_V1),
            f"requirements.txt:{chemin}",
        )
        self.assertEqual(osv.argument_lockfile(chemin, osv.SYNTAXE_V2), chemin)
        self.assertEqual(
            osv.argument_lockfile("/d/requirements.txt", osv.SYNTAXE_V1),
            "/d/requirements.txt",
        )

    def test_deux_points_et_cible_vide(self):
        # Les deux syntaxes lisent « :chemin » comme « déduire l'analyseur
        # du nom ».
        for syntaxe_cli in (osv.SYNTAXE_V1, osv.SYNTAXE_V2):
            commande = osv.commande_scan(syntaxe_cli, fichiers=["/d/a:b.lock"])
            self.assertEqual(commande[-1], ":/d/a:b.lock", syntaxe_cli)
        with self.assertRaises(ValueError):
            osv.commande_scan(osv.SYNTAXE_V2)

    def test_sans_ignore(self):
        for syntaxe_cli in (osv.SYNTAXE_V1, osv.SYNTAXE_V2):
            commande = osv.commande_scan(
                syntaxe_cli, dossiers=["/d"], recursif=True, sans_ignore=True
            )
            self.assertEqual(commande[-3:], ["-r", "--no-ignore", "/d"])

    def test_seule_la_v2_liste_tous_les_paquets(self):
        self.assertTrue(osv.tous_paquets_listes(osv.SYNTAXE_V2))
        self.assertFalse(osv.tous_paquets_listes(osv.SYNTAXE_V1))


class TestCibles(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.tmp)

    def test_addons_de_la_version_active_puis_racine(self):
        self.assertIsNone(osv.dossier_addons(self.tmp, version=""))
        os.makedirs(os.path.join(self.tmp, "addons"))
        self.assertEqual(
            osv.dossier_addons(self.tmp, version="18.0"),
            os.path.join(self.tmp, "addons"),
        )
        os.makedirs(os.path.join(self.tmp, "odoo18.0", "addons"))
        with open(os.path.join(self.tmp, ".odoo-version"), "w") as f:
            f.write("18.0\n")
        self.assertEqual(
            osv.dossier_addons(self.tmp),
            os.path.join(self.tmp, "odoo18.0", "addons"),
        )

    def _fichier(self, *parties):
        chemin = os.path.join(self.tmp, *parties)
        os.makedirs(os.path.dirname(chemin), exist_ok=True)
        with open(chemin, "w") as f:
            f.write("")
        return chemin

    def test_fichiers_de_verrouillage(self):
        lock = self._fichier("requirement", "poetry.fictif.lock")
        lien = os.path.join(self.tmp, "poetry.lock")
        os.symlink(lock, lien)
        os.symlink(os.path.join(self.tmp, "absent"), self._chemin("yarn.lock"))
        paquet = self._fichier("package-lock.json")
        self._fichier("README.md")
        exigences = self._fichier("app", "requirements.dev.txt")
        gradle = self._fichier("app", "android", "gradle.lockfile")
        for saute in ("node_modules", ".git", "venv", "build"):
            self._fichier("app", saute, "package-lock.json")
        self.assertEqual(osv.fichiers_verrouillage(self.tmp), [paquet, lien])
        self.assertEqual(
            osv.fichiers_verrouillage(self.tmp, recursif=True),
            [paquet, lien, exigences, gradle],
        )
        self.assertEqual(osv.fichiers_verrouillage(self._chemin("vide")), [])

    def _chemin(self, nom):
        return os.path.join(self.tmp, nom)

    def test_formes_reconnues_a_part(self):
        for nom in ("pom.xml", "mix.lock", "gems.locked", "renv.lock"):
            self.assertTrue(osv.est_verrouillage(nom), nom)
        self.assertTrue(osv.est_verrouillage("App.Fictive.deps.json"))
        self.assertFalse(osv.est_verrouillage("deps.json.bak"))
        verification = "verification-metadata.xml"
        self.assertTrue(osv.est_verrouillage(verification, "/d/gradle"))
        self.assertFalse(osv.est_verrouillage(verification, "/d/autre"))
        self.assertFalse(osv.est_verrouillage(verification))
        attendu = self._fichier("app", "gradle", verification)
        self._fichier("app", verification)
        self.assertEqual(
            osv.fichiers_verrouillage(self.tmp, recursif=True), [attendu]
        )

    def test_mobile(self):
        self.assertIsNone(osv.dossier_mobile(self.tmp))
        os.makedirs(os.path.join(self.tmp, "mobile"))
        self.assertEqual(
            osv.dossier_mobile(self.tmp), os.path.join(self.tmp, "mobile")
        )


class TestSeverite(unittest.TestCase):
    def test_paliers(self):
        for score, niveau in (
            (10.0, "critical"),
            (9.0, "critical"),
            (8.9, "high"),
            (7.0, "high"),
            (4.0, "medium"),
            (3.9, "low"),
            (0.1, "low"),
            (0.0, "unknown"),
            (None, "unknown"),
        ):
            self.assertEqual(osv.niveau_depuis_score(score), niveau, score)

    def test_lecture_du_score_et_des_libelles(self):
        self.assertEqual(osv.lire_score("7.5"), 7.5)
        for brut in ("", None, "HIGH", "12"):
            self.assertIsNone(osv.lire_score(brut), brut)
        self.assertEqual(osv.niveau_depuis_texte("MODERATE"), "medium")
        self.assertEqual(osv.niveau_depuis_texte("bizarre"), "unknown")


class TestRapport(unittest.TestCase):
    def setUp(self):
        self.rapport = osv.Rapport(
            ANALYSE, dossier="/x/20260102-030405_root", meta=META
        )

    def test_comptes(self):
        self.assertEqual(self.rapport.nom, "20260102-030405_root")
        self.assertEqual(
            self.rapport.sources,
            [(SOURCE_POETRY, "lockfile"), (SOURCE_NPM, "lockfile")],
        )
        self.assertEqual(self.rapport.paquets, 4)
        self.assertEqual(self.rapport.paquets_vulnerables, 3)
        self.assertEqual(len(self.rapport.constats), 4)
        self.assertIsNone(osv.Rapport(ANALYSE).paquets)

    def test_un_constat_par_groupe(self):
        premier = self.rapport.constats[0]
        self.assertEqual(premier.niveau, "critical")
        self.assertEqual(premier.score, 9.8)
        self.assertEqual(premier.ids, ("GHSA-fict-ive0-0001", "PYSEC-0000-91"))
        self.assertEqual(premier.alias, ("CVE-0000-90001",))
        # Seule l'entrée `affected` au nom du paquet compte, `_` et `-`
        # confondus.
        self.assertEqual(premier.corrections, ("1.0.1", "2.0.0"))
        self.assertEqual(
            premier.resume, "Injection fictive dans paquet-fictif"
        )
        self.assertEqual(premier.source, SOURCE_POETRY)

    def test_une_vulnerabilite_hors_groupe_forme_le_sien(self):
        entree = copy.deepcopy(ANALYSE["results"][1]["packages"][1])
        entree["vulnerabilities"].append({"id": "GHSA-fict-ive0-0005"})
        self.assertEqual(
            [c.ids for c in osv.constats_du_paquet(entree)],
            [("GHSA-fict-ive0-0004",), ("GHSA-fict-ive0-0005",)],
        )

    def test_replis_de_severite(self):
        par_paquet = {c.paquet: c for c in self.rapport.constats}
        sans_groupe = par_paquet["module-fictif"]
        self.assertEqual(sans_groupe.niveau, "medium")
        self.assertIsNone(sans_groupe.score)
        self.assertEqual(
            par_paquet["module-sans-score-fictif"].niveau, "unknown"
        )
        self.assertEqual(
            [c.niveau for c in self.rapport.constats],
            ["critical", "medium", "medium", "unknown"],
        )

    def test_repartitions(self):
        constats = self.rapport.constats
        self.assertEqual(osv.par_ecosysteme(constats)[0], ("PyPI", 2))
        self.assertEqual(
            osv.par_niveau(constats),
            [
                ("critical", 1),
                ("high", 0),
                ("medium", 2),
                ("low", 0),
                ("unknown", 1),
            ],
        )

    def test_filtres(self):
        constats = self.rapport.constats
        self.assertEqual(len(osv.filtrer(constats, ecosysteme="npm")), 2)
        self.assertEqual(len(osv.filtrer(constats, paquet="SANS-SCORE")), 1)
        self.assertEqual(len(osv.filtrer(constats, ident="cve-0000-9")), 1)
        self.assertEqual(len(osv.filtrer(constats, niveau_min="high")), 1)
        self.assertEqual(len(osv.filtrer(constats, niveau_min="low")), 3)
        self.assertEqual(len(osv.filtrer(constats)), 4)
        for invalide in ("grave", "unknown"):
            with self.assertRaises(ValueError):
                osv.filtrer(constats, niveau_min=invalide)

    def test_vulnerabilite_par_id_ou_alias(self):
        (trouvee,) = self.rapport.vulnerabilites("cve-0000-90001")
        paquet, vuln = trouvee
        self.assertEqual(paquet["name"], "paquet_fictif")
        self.assertEqual(vuln["id"], "GHSA-fict-ive0-0001")
        self.assertEqual(len(self.rapport.vulnerabilites("PYSEC-0000-91")), 2)
        self.assertEqual(self.rapport.vulnerabilites(""), [])

    def test_comparaison(self):
        suivante = copy.deepcopy(ANALYSE)
        npm = suivante["results"][1]["packages"]
        npm[0]["package"]["version"] = "0.1.1"
        npm[0]["vulnerabilities"] = []
        npm[1]["vulnerabilities"].append({"id": "GHSA-fict-ive0-0005"})
        ecart = osv.comparer(self.rapport, osv.Rapport(suivante))
        self.assertEqual(
            [(c.paquet, c.version, c.ids) for c in ecart["apparus"]],
            [
                (
                    "module-sans-score-fictif",
                    "0.2.0",
                    ("GHSA-fict-ive0-0005",),
                )
            ],
        )
        self.assertEqual(
            [(c.paquet, c.version, c.ids) for c in ecart["resolus"]],
            [("module-fictif", "0.1.0", ("GHSA-fict-ive0-0003",))],
        )

    def test_comparaison_par_groupe_d_alias(self):
        # Un groupe à deux identifiants compte une fois, comme au résumé.
        ecart = osv.comparer(self.rapport, osv.Rapport({"results": []}))
        self.assertEqual(len(ecart["resolus"]), len(self.rapport.constats))
        self.assertEqual(ecart["apparus"], [])
        # Un alias publié après coup ne fait rien apparaître.
        suivante = copy.deepcopy(ANALYSE)
        npm = suivante["results"][1]["packages"][1]
        npm["vulnerabilities"].append(
            {"id": "PYSEC-0000-94", "aliases": ["GHSA-fict-ive0-0004"]}
        )
        npm["groups"][0]["ids"].append("PYSEC-0000-94")
        ecart = osv.comparer(self.rapport, osv.Rapport(suivante))
        self.assertEqual(ecart, {"apparus": [], "resolus": []})

    def test_lien_public_dans_la_casse_donnee(self):
        self.assertEqual(
            osv.url_vulnerabilite(" GHSA-fict-ive0-0001 "),
            "https://osv.dev/vulnerability/GHSA-fict-ive0-0001",
        )

    def test_json_exploitable(self):
        tmp = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, tmp)
        chemin = os.path.join(tmp, osv.NOM_JSON)
        self.assertFalse(osv.json_exploitable(chemin))
        for texte, attendu in (
            ("", False),
            ("pas du JSON", False),
            ('{"results": []}', False),
            ("[1]", False),
            (json.dumps(ANALYSE), True),
        ):
            st.ecrire_prive(chemin, texte)
            self.assertEqual(osv.json_exploitable(chemin), attendu, texte)

    def test_markdown(self):
        texte = osv.en_markdown(self.rapport)
        self.assertIn(
            "[GHSA-fict-ive0-0001]"
            "(https://osv.dev/vulnerability/GHSA-fict-ive0-0001)",
            texte,
        )
        self.assertIn("CRITICAL 9.8", texte)
        self.assertEqual(texte.count("|---" * 8 + "|"), 1)
        vide = osv.en_markdown(osv.Rapport({"results": []}))
        self.assertIn(osv.t("None."), vide)


class _Menu(osv.OsvMenuMixin):
    def __init__(self, lanceur):
        self.lanceur = lanceur
        self.execute = None

    def _osv_lancer_vers(self, commande, chemin_json):
        return self.lanceur(commande, chemin_json)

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
        os.makedirs(self.racine)
        self.poetry = os.path.join(self.racine, "poetry.lock")
        with open(self.poetry, "w") as f:
            f.write("")
        self.commandes = []
        for module, cible, valeur in (
            (
                st,
                "dossier_rapports",
                lambda outil, base=None: os.path.join(self.tmp, outil),
            ),
            (st, "racine", lambda: self.racine),
            (st, "binaire", lambda nom, **_: f"/usr/bin/{nom}"),
            (osv, "sortie_complete", lambda c, timeout=60: VERSION_V2),
        ):
            patcher = patch.object(module, cible, valeur)
            patcher.start()
            self.addCleanup(patcher.stop)

    def _lanceur(self, code=1, donnees=ANALYSE):
        def lancer(commande, chemin_json):
            self.commandes.append(commande)
            st.ecrire_prive(chemin_json, json.dumps(donnees))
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
        return st.executions_connues(osv.OUTIL, osv.NOM_JSON)

    def test_la_premiere_analyse_avertit_puis_garde_le_rapport(self):
        menu = _Menu(self._lanceur())
        sortie = io.StringIO()
        # Une seule réponse : la seconde analyse ne redemande pas le mode.
        with patch("builtins.input", side_effect=["n"]), redirect_stdout(
            sortie
        ):
            menu.execute_osv_scan(osv.CIBLE_RACINE)
            # Deux analyses dans la même seconde partageraient un nom.
            premier = self._executions()[0]
            os.rename(premier, premier.replace("_root", "_a_root"))
            menu.execute_osv_scan(osv.CIBLE_RACINE)
        texte = sortie.getvalue()
        self.assertIn("osv.dev", texte)
        self.assertFalse(menu._osv_hors_ligne)
        self.assertEqual(len(self.commandes), 2)
        self.assertEqual(self.commandes[0][1:3], ["scan", "source"])
        self.assertEqual(self.commandes[0][-2:], ["--lockfile", self.poetry])
        self.assertNotIn("-r", self.commandes[0])
        self.assertNotIn("--offline", self.commandes[0])
        dossier = self._executions()[0]
        self.assertEqual(stat.S_IMODE(os.stat(dossier).st_mode), 0o700)
        for nom in (osv.NOM_JSON, osv.NOM_META):
            mode = os.stat(os.path.join(dossier, nom)).st_mode
            self.assertEqual(stat.S_IMODE(mode), 0o600, nom)
        meta = st.lire_json(os.path.join(dossier, osv.NOM_META))
        self.assertEqual(meta["version"], "2.7.1")
        self.assertEqual(meta["syntaxe"], osv.SYNTAXE_V2)
        self.assertTrue(meta["tous_paquets"])
        self.assertIn("CRITICAL 9.8", texte)

    def test_mode_hors_ligne(self):
        menu, _ = self._lancer(
            ("execute_osv_mode",),
            ("execute_osv_scan", osv.CIBLE_RACINE),
            reponses=["y"],
        )
        self.assertTrue(menu._osv_hors_ligne)
        self.assertIn("--offline", self.commandes[0])

    def test_aucun_paquet_ou_erreur_ne_laisse_pas_de_dossier(self):
        vide = {"results": []}
        for code, donnees in (
            (osv.CODE_AUCUN_PAQUET, ANALYSE),
            (2, ANALYSE),
            (osv.CODE_ERREUR_JOURNAL, vide),
        ):
            self._lancer(
                ("execute_osv_scan", osv.CIBLE_RACINE),
                reponses=["n"],
                lanceur=self._lanceur(code=code, donnees=donnees),
            )
            self.assertEqual(self._executions(), [], code)
            self.assertEqual(
                os.listdir(os.path.join(self.tmp, osv.OUTIL)), [], code
            )

    def test_127_avec_un_json_complet_est_garde_partiel(self):
        _, texte = self._lancer(
            ("execute_osv_scan", osv.CIBLE_RACINE),
            ("execute_osv_export",),
            reponses=["n", ""],
            lanceur=self._lanceur(code=osv.CODE_ERREUR_JOURNAL),
        )
        (dossier,) = self._executions()
        meta = st.lire_json(os.path.join(dossier, osv.NOM_META))
        self.assertTrue(meta["partiel"])
        self.assertEqual(meta["code"], osv.CODE_ERREUR_JOURNAL)
        self.assertIn(osv._texte_partiel(), texte)
        self.assertNotIn(osv.t("OSV-Scanner failed, exit code"), texte)
        with open(os.path.join(dossier, osv.NOM_MARKDOWN)) as f:
            self.assertIn(osv._texte_partiel(), f.read())

    def test_analyse_complete_n_est_pas_partielle(self):
        self._lancer(("execute_osv_scan", osv.CIBLE_RACINE), reponses=["n"])
        (dossier,) = self._executions()
        meta = st.lire_json(os.path.join(dossier, osv.NOM_META))
        self.assertFalse(meta["partiel"])

    def test_avertissement_en_ligne(self):
        _, texte = self._lancer(("execute_osv_mode",), reponses=["n"])
        self.assertIn("osv.dev", texte)
        self.assertIn("MD5", texte)
        self.assertIn(
            osv.t(
                "A folder scan may also send the MD5 hash and relative path"
                " of C/C++ files under vendored folders (vendor, third_party,"
                " deps, libs…) and the commit hashes of git submodules."
            ),
            texte,
        )

    def test_json_illisible_ne_laisse_pas_de_dossier(self):
        def lancer(commande, chemin_json):
            st.ecrire_prive(chemin_json, "pas du JSON")
            return 0

        _, texte = self._lancer(
            ("execute_osv_scan", osv.CIBLE_RACINE),
            reponses=["n"],
            lanceur=lancer,
        )
        self.assertEqual(os.listdir(os.path.join(self.tmp, osv.OUTIL)), [])

    def test_cibles_absentes_ou_refusees(self):
        _, texte = self._lancer(
            ("execute_osv_scan", osv.CIBLE_MOBILE),
            ("execute_osv_scan", osv.CIBLE_ADDONS),
            ("execute_osv_scan", osv.CIBLE_CHEMIN),
            reponses=[os.path.join(self.tmp, "absent-fictif")],
        )
        self.assertEqual(self.commandes, [])
        self.assertIn(osv.t("Path not found:"), texte)

    def test_addons_recursif_apres_confirmation(self):
        addons = os.path.join(self.racine, "addons")
        os.makedirs(addons)
        self._lancer(
            ("execute_osv_scan", osv.CIBLE_ADDONS),
            ("execute_osv_scan", osv.CIBLE_ADDONS),
            reponses=["n", "", "n"],
        )
        self.assertEqual(len(self.commandes), 1)
        self.assertEqual(self.commandes[0][-3:], ["-r", "--no-ignore", addons])

    def test_mobile_par_ses_fichiers(self):
        app = os.path.join(self.racine, "mobile", "app-fictive")
        os.makedirs(os.path.join(app, "node_modules", "x"))
        for chemin in (
            os.path.join(app, "package-lock.json"),
            os.path.join(app, "node_modules", "x", "package-lock.json"),
        ):
            with open(chemin, "w") as f:
                f.write("")
        self._lancer(("execute_osv_scan", osv.CIBLE_MOBILE), reponses=["n"])
        (commande,) = self.commandes
        self.assertNotIn("-r", commande)
        self.assertEqual(
            commande[-2:],
            ["--lockfile", os.path.join(app, "package-lock.json")],
        )

    def test_racine_sans_fichier_de_verrouillage(self):
        os.remove(self.poetry)
        _, texte = self._lancer(("execute_osv_scan", osv.CIBLE_RACINE))
        self.assertEqual(self.commandes, [])
        self.assertIn(osv.t("No lockfile found in %s.") % self.racine, texte)

    def test_un_fichier_donne_passe_par_lockfile(self):
        fichier = os.path.join(self.tmp, "poetry.lock")
        with open(fichier, "w") as f:
            f.write("")
        self._lancer(
            ("execute_osv_scan", osv.CIBLE_CHEMIN),
            reponses=[fichier, "n"],
        )
        commande = self.commandes[0]
        self.assertEqual(commande[commande.index("--lockfile") + 1], fichier)
        self.assertTrue(self._executions()[0].endswith("_poetry.lock"))

    def test_un_dossier_donne_inclut_les_fichiers_ignores(self):
        dossier = os.path.join(self.tmp, "projet-fictif")
        autre = os.path.join(self.tmp, "projet-fictif-b")
        os.makedirs(dossier)
        os.makedirs(autre)
        # Le cadre se demande avant le mode, que seule la première pose.
        self._lancer(
            ("execute_osv_scan", osv.CIBLE_CHEMIN),
            ("execute_osv_scan", osv.CIBLE_CHEMIN),
            reponses=[dossier, "y", "", "n", autre, "", "n"],
        )
        premiere, seconde = self.commandes
        self.assertEqual(premiere[-3:], ["-r", "--no-ignore", dossier])
        self.assertEqual(seconde[-1], autre)
        self.assertNotIn("--no-ignore", seconde)
        self.assertNotIn("-r", seconde)

    def test_aucun_paquet_dans_un_dossier_evoque_gitignore(self):
        dossier = os.path.join(self.tmp, "projet-fictif")
        os.makedirs(dossier)
        indice = osv.t(
            "Files excluded by .gitignore were skipped; scanning"
            " them too may find packages."
        )
        _, texte = self._lancer(
            ("execute_osv_scan", osv.CIBLE_CHEMIN),
            ("execute_osv_scan", osv.CIBLE_CHEMIN),
            reponses=[dossier, "", "", "n", dossier, "", "n"],
            lanceur=self._lanceur(code=osv.CODE_AUCUN_PAQUET),
        )
        self.assertEqual(texte.count(indice), 1)

    def test_liste_filtree_detail_et_export(self):
        _, texte = self._lancer(
            ("execute_osv_scan", osv.CIBLE_RACINE),
            ("execute_osv_list",),
            ("execute_osv_details",),
            ("execute_osv_export",),
            reponses=[
                "n",
                "",
                "pypi",
                "",
                "",
                "medium",
                "",
                "cve-0000-90001",
                "",
            ],
        )
        self.assertIn("1.0.1, 2.0.0", texte)
        self.assertIn("GHSA-fict-ive0-0002", texte)
        self.assertIn(
            "https://osv.dev/vulnerability/GHSA-fict-ive0-0001", texte
        )
        self.assertIn("https://exemple-fictif.invalid/a", texte)
        markdown = os.path.join(self._executions()[0], osv.NOM_MARKDOWN)
        self.assertEqual(stat.S_IMODE(os.stat(markdown).st_mode), 0o600)

    def test_niveau_illisible(self):
        _, texte = self._lancer(
            ("execute_osv_scan", osv.CIBLE_RACINE),
            ("execute_osv_list",),
            reponses=["n", "", "", "", "", "grave"],
        )
        self.assertIn("'grave'", texte)

    def test_comparer_demande_deux_analyses(self):
        _, texte = self._lancer(("execute_osv_compare",))
        self.assertIn(osv.t("Two scans are needed to compare."), texte)

    def test_comparer_deux_analyses(self):
        suivante = copy.deepcopy(ANALYSE)
        suivante["results"].pop()
        menu = _Menu(self._lanceur())
        sortie = io.StringIO()
        with patch(
            "builtins.input", side_effect=["n", "", ""]
        ), redirect_stdout(sortie):
            menu.execute_osv_scan(osv.CIBLE_RACINE)
            premier = self._executions()[0]
            os.rename(premier, premier.replace("_root", "_a_root"))
            menu.lanceur = self._lanceur(donnees=suivante)
            menu.execute_osv_scan(osv.CIBLE_RACINE)
            menu.execute_osv_compare()
        texte = sortie.getvalue()
        self.assertIn(osv.t("Resolved vulnerabilities") + " (2)", texte)
        self.assertIn(
            " - module-fictif 0.1.0 (npm) GHSA-fict-ive0-0003", texte
        )

    def test_etat(self):
        _, texte = self._lancer(("execute_osv_status",))
        self.assertIn("2.7.1", texte)
        self.assertIn("v2", texte)

    def test_detail_absent_garde_la_casse_du_lien(self):
        _, texte = self._lancer(
            ("execute_osv_scan", osv.CIBLE_RACINE),
            ("execute_osv_details",),
            reponses=["n", "", "GHSA-abse-nte0-0009"],
        )
        self.assertIn(
            "https://osv.dev/vulnerability/GHSA-abse-nte0-0009", texte
        )

    def test_mise_a_jour_d_un_outil_present(self):
        vus = []

        def installer(menu, installation, mise_a_jour=False):
            vus.append((installation.binaire, mise_a_jour))

        with patch.object(_Menu, "_secu_installer", installer):
            _, texte = self._lancer(("execute_osv_install",))
        self.assertEqual(vus, [("osv-scanner", True)])
        self.assertIn("/usr/bin/osv-scanner", texte)
        self.assertIn("2.7.1", texte)

    def test_installation_d_un_outil_absent(self):
        vus = []

        def installer(menu, installation, mise_a_jour=False):
            vus.append(mise_a_jour)

        with patch.object(_Menu, "_secu_installer", installer), patch.object(
            st, "binaire", lambda nom, **_: None
        ):
            self._lancer(("execute_osv_install",))
        self.assertEqual(vus, [False])

    def test_le_sous_menu_aiguille_chaque_cible(self):
        cibles = []
        menu = _Menu(self._lanceur())
        menu.fill_help_info = lambda choices: "aide"
        with patch.object(
            _Menu, "execute_osv_scan", lambda m, cible: cibles.append(cible)
        ), patch(
            "click.prompt", side_effect=["4", "5", "6", "7", "99", "0"]
        ), redirect_stdout(
            io.StringIO()
        ) as sortie:
            self.assertFalse(menu.prompt_execute_osv())
        self.assertEqual(
            cibles,
            [
                osv.CIBLE_RACINE,
                osv.CIBLE_MOBILE,
                osv.CIBLE_ADDONS,
                osv.CIBLE_CHEMIN,
            ],
        )
        self.assertIn(osv.t("Command not found !"), sortie.getvalue())


class TestSortieComplete(unittest.TestCase):
    def test_stdout_et_stderr_reunis(self):
        vus = {}

        def run(commande, **kwargs):
            vus.update(kwargs)
            return subprocess.CompletedProcess(commande, 0, stdout="v 2.7.1")

        with patch.object(subprocess, "run", run):
            self.assertEqual(osv.sortie_complete(["osv", "-v"]), "v 2.7.1")
        self.assertIs(vus["stderr"], subprocess.STDOUT)

    def test_une_commande_absente_rend_vide(self):
        def run(commande, **_):
            raise FileNotFoundError(commande[0])

        with patch.object(subprocess, "run", run):
            self.assertEqual(osv.sortie_complete(["osv", "-v"]), "")


class TestLancementVersFichier(unittest.TestCase):
    def test_le_json_va_dans_un_fichier_prive(self):
        tmp = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, tmp)
        cible = os.path.join(tmp, osv.NOM_JSON)
        vus = []

        def lancer(commande, stdout=None):
            vus.append(commande)
            stdout.write(b'{"results": []}')
            return subprocess.CompletedProcess(commande, 1)

        from script.todo import todo_journal

        with patch.object(todo_journal, "lancer_au_terminal", lancer):
            code = osv.OsvMenuMixin._osv_lancer_vers(None, ["osv"], cible)
        self.assertEqual(code, 1)
        self.assertEqual(vus, [["osv"]])
        self.assertEqual(stat.S_IMODE(os.stat(cible).st_mode), 0o600)
        self.assertEqual(st.lire_json(cible), {"results": []})

    def test_une_commande_qui_ne_se_lance_pas_rend_127(self):
        tmp = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, tmp)
        from script.todo import todo_journal

        def echoue(commande, stdout=None):
            raise FileNotFoundError(commande[0])

        with patch.object(
            todo_journal, "lancer_au_terminal", echoue
        ), redirect_stdout(io.StringIO()):
            code = osv.OsvMenuMixin._osv_lancer_vers(
                None, ["osv"], os.path.join(tmp, "x.json")
            )
        self.assertEqual(code, 127)


class TestTableauDeBord(unittest.TestCase):
    """`resume_tableau_de_bord` sur des analyses rangées dans une base
    temporaire : seule la plus récente compte."""

    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.tmp)

    def _ranger(self, donnees, meta, jour):
        dossier = st.creer_dossier(
            osv.OUTIL,
            meta.get("cible", "x"),
            base=self.tmp,
            maintenant=datetime.datetime(2026, 1, jour, 3, 4, 5),
        )
        st.ecrire_prive(
            os.path.join(dossier, osv.NOM_JSON), json.dumps(donnees)
        )
        st.ecrire_prive(os.path.join(dossier, osv.NOM_META), json.dumps(meta))
        return dossier

    def _sans_graves(self):
        """ANALYSE réduite à ses paquets sans constat critical ni high."""
        donnees = copy.deepcopy(ANALYSE)
        for resultat in donnees["results"]:
            resultat["packages"] = [
                p
                for p in resultat["packages"]
                if all(
                    c.niveau not in osv.NIVEAUX_CRITIQUES
                    for c in osv.constats_du_paquet(p)
                )
            ]
        return donnees

    def test_sans_analyse(self):
        ligne = osv.resume_tableau_de_bord(base=self.tmp)
        self.assertEqual(ligne["etat"], st.ETAT_JAMAIS)
        self.assertEqual(ligne["cle"], osv.OUTIL)

    def test_un_constat_critique(self):
        dossier = self._ranger(ANALYSE, META, 2)
        ligne = osv.resume_tableau_de_bord(base=self.tmp)
        self.assertEqual(ligne["etat"], st.ETAT_CRITIQUE)
        self.assertEqual(ligne["dossier"], dossier)
        self.assertEqual(ligne["date"], "2026-01-02 03:04")
        self.assertIn("critical 1", ligne["titre"])
        self.assertIn("  critical: 1", ligne["details"])
        self.assertIn(f"{osv.t('Target:')} root", ligne["details"])

    def test_le_plus_recent_seul_compte(self):
        self._ranger(ANALYSE, META, 2)
        self._ranger(self._sans_graves(), dict(META, cible="mobile"), 3)
        ligne = osv.resume_tableau_de_bord(base=self.tmp)
        self.assertEqual(ligne["etat"], st.ETAT_ATTENTION)
        self.assertNotIn("critical", ligne["titre"])

    def test_aucune_vulnerabilite(self):
        self._ranger({"results": []}, META, 2)
        ligne = osv.resume_tableau_de_bord(base=self.tmp)
        self.assertEqual(ligne["etat"], st.ETAT_OK)

    def test_une_analyse_partielle_sans_constat(self):
        self._ranger({"results": []}, dict(META, partiel=True), 2)
        ligne = osv.resume_tableau_de_bord(base=self.tmp)
        self.assertEqual(ligne["etat"], st.ETAT_ATTENTION)

    def test_des_metadonnees_qui_ne_sont_pas_un_objet(self):
        dossier = self._ranger(ANALYSE, META, 2)
        st.ecrire_prive(os.path.join(dossier, osv.NOM_META), "[1]")
        ligne = osv.resume_tableau_de_bord(base=self.tmp)
        self.assertEqual(ligne["etat"], st.ETAT_CRITIQUE)
        self.assertIn(f"{osv.t('Mode:')} ?", ligne["details"])

    def test_un_json_illisible_ne_leve_pas(self):
        dossier = self._ranger(ANALYSE, META, 2)
        st.ecrire_prive(os.path.join(dossier, osv.NOM_JSON), "{tronqué")
        ligne = osv.resume_tableau_de_bord(base=self.tmp)
        self.assertEqual(ligne["etat"], st.ETAT_INCONNU)
        self.assertEqual(ligne["dossier"], dossier)


if __name__ == "__main__":
    unittest.main()
