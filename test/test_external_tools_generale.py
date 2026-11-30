#!/usr/bin/env python3
# © 2026 TechnoLibre (http://www.technolibre.ca)
# License AGPL-3.0 or later (http://www.gnu.org/licenses/agpl)
"""Les fiches de la catégorie « Analyse générale » : SSLyze et WhatWeb.

Chaque crochet est appelé sur un Contexte construit par le moteur
(mo.contexte) dans un dossier temporaire, en mode local et en conteneur :
arguments exacts, options plafonnées, commande de lancement complète,
étapes d'installation du mode source de WhatWeb (une gem par commande,
GEM_HOME privé), Dockerfile de l'image locale accordé à la fiche, et
résumés tirés de rapports d'exemple inventés, lisibles ou abîmés.

Les cibles sont des noms et adresses réservés à la documentation et aux
essais (exemple.test, 192.0.2.0/24, 2001:db8::/32).
"""

import json
import os
import re
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from script.todo import external_tools as et
from script.todo import external_tools_moteur as mo
from script.todo import external_tools_spec as spec
from script.todo.external_tools_specs import REGISTRE, generale

RACINE = Path(et.RACINE)
DOCKERFILE_WHATWEB = (
    RACINE / "conf" / "external_tools" / "whatweb" / "Dockerfile"
)
NOM = "exemple.test_20260101-000000"
MOTEUR = {"moteur": "podman", "sans_sudo": True}


def _contexte(fiche, nom_mode, dossier, cible, options=None, **kw):
    """(ctx, montages) du mode `nom_mode`, les options plafonnées comme le
    fait le menu ; la souche vit dans `dossier`/reports/."""
    mode = mo.mode_par_nom(fiche, nom_mode)
    valeurs = spec.plafonner(fiche, {**spec.defauts(fiche), **(options or {})})
    souche = os.path.join(dossier, "reports", NOM)
    return mo.contexte(
        fiche, mode, cible, valeurs, souche, racine=dossier, **kw
    )


def _ecrire(ctx, extension, contenu):
    """Écrit `contenu` (texte, ou objet sérialisé en JSON) à la souche."""
    os.makedirs(os.path.dirname(ctx.souche), exist_ok=True)
    if not isinstance(contenu, str):
        contenu = json.dumps(contenu)
    with open(ctx.souche + extension, "w", encoding="utf-8") as fichier:
        fichier.write(contenu)


class TestFichesGenerale(unittest.TestCase):
    def test_les_fiches_sont_au_registre_et_valides(self):
        self.assertEqual(
            generale.OUTILS_CATEGORIE,
            [
                generale.WEB_CHECK,
                generale.TESTSSL,
                generale.SSLYZE,
                generale.WHATWEB,
            ],
        )
        for fiche in (generale.SSLYZE, generale.WHATWEB):
            with self.subTest(cle=fiche.cle):
                self.assertIs(REGISTRE[fiche.cle], fiche)
                self.assertEqual(spec.valider_outil(fiche), [])
                self.assertEqual(fiche.categorie, "generale")
                self.assertEqual(fiche.genre, "cli")
                self.assertIsNone(fiche.menu)
                self.assertFalse(fiche.intrusif)
                self.assertFalse(fiche.navigateur)

    def test_les_modes_vont_du_local_au_conteneur(self):
        self.assertEqual(
            [m.nom for m in generale.SSLYZE.modes], ["venv", "container"]
        )
        self.assertEqual(
            [m.nom for m in generale.WHATWEB.modes],
            ["source", "package", "local-image"],
        )

    def test_les_versions_sont_epinglees_et_accordees(self):
        venv, conteneur = generale.SSLYZE.modes
        self.assertEqual(venv.exigences, ("sslyze==7.0.0",))
        self.assertTrue(venv.binaires_seuls)
        self.assertEqual(venv.python_min, (3, 11))
        self.assertEqual(conteneur.image, "docker.io/nablac0d3/sslyze:7.0.0")
        source, _, locale = generale.WHATWEB.modes
        self.assertEqual(source.reference, generale.WHATWEB_COMMIT)
        self.assertRegex(source.reference, r"^[0-9a-f]{40}$")
        self.assertEqual(locale.version, "0.6.4")
        self.assertEqual(
            spec.etiquette_locale("whatweb", locale), "erplibre/whatweb:0.6.4"
        )


class TestSslyze(unittest.TestCase):
    fiche = generale.SSLYZE

    def test_le_code_1_est_un_constat_et_la_console_un_rapport(self):
        """Le verdict TLSRef, écrit sur la sortie standard seulement, se
        garde en <souche>.txt et s'affiche ; le code 1 dit un constat."""
        self.assertEqual(self.fiche.codes_constat, (1,))
        self.assertEqual(self.fiche.sortie_standard, ".txt")
        self.assertTrue(self.fiche.sortie_ecran)
        self.assertIn(".txt", self.fiche.rapports)

    def test_la_console_seule_ne_prouve_aucun_rapport(self):
        """Une trace Python ou une cible injoignable sort aussi en code 1
        et remplit la console : seul le .json prouve l'analyse."""
        souche = os.path.join("/r", NOM)
        self.assertEqual(
            mo.captures_console(self.fiche, souche), [souche + ".txt"]
        )

    def test_arguments_en_venv(self):
        with tempfile.TemporaryDirectory() as dossier:
            ctx, montages = _contexte(
                self.fiche, "venv", dossier, "exemple.test:443"
            )
            args, env = self.fiche.arguments(ctx)
        self.assertEqual(
            args,
            [
                f"--json_out={ctx.souche}.json",
                "--tls_config=intermediate",
                "exemple.test:443",
            ],
        )
        self.assertEqual(env, {})
        self.assertEqual(montages, [])

    def test_arguments_en_conteneur_et_connexion_lente(self):
        with tempfile.TemporaryDirectory() as dossier:
            ctx, montages = _contexte(
                self.fiche,
                "container",
                dossier,
                "[2001:db8::1]:8443",
                {"tls_config": "modern", "lent": True},
            )
            args, _ = self.fiche.arguments(ctx)
        self.assertEqual(
            args,
            [
                f"--json_out=/reports/{NOM}.json",
                "--tls_config=modern",
                "--slow_connection",
                "[2001:db8::1]:8443",
            ],
        )
        self.assertEqual(montages[0][1], "/reports")

    def test_une_configuration_inconnue_reprend_le_defaut(self):
        with tempfile.TemporaryDirectory() as dossier:
            ctx, _ = _contexte(
                self.fiche,
                "venv",
                dossier,
                "192.0.2.10:443",
                {"tls_config": "old", "lent": "peut-être"},
            )
            args, _ = self.fiche.arguments(ctx)
        self.assertIn("--tls_config=intermediate", args)
        self.assertNotIn("--slow_connection", args)

    def test_commande_de_lancement_locale(self):
        with tempfile.TemporaryDirectory() as dossier:
            mode = mo.mode_par_nom(self.fiche, "venv")
            programme = os.path.join(
                mo.dossier_mode("sslyze", mode, dossier), "bin", "sslyze"
            )
            os.makedirs(os.path.dirname(programme))
            Path(programme).touch()
            ctx, montages = _contexte(
                self.fiche, "venv", dossier, "exemple.test:443"
            )
            cmd, env, cwd = mo.commande_lancement(
                self.fiche, mode, ctx, montages, racine=dossier
            )
            self.assertEqual(cmd[0], programme)
            self.assertEqual(cmd[-1], "exemple.test:443")
            self.assertEqual(cwd, et.chemin_rapports("sslyze", dossier))
            self.assertTrue(env["PATH"].startswith(os.path.dirname(programme)))

    def test_commande_de_lancement_en_conteneur(self):
        with tempfile.TemporaryDirectory() as dossier:
            mode = mo.mode_par_nom(self.fiche, "container")
            ctx, montages = _contexte(
                self.fiche, "container", dossier, "exemple.test:443"
            )
            cmd, env, cwd = mo.commande_lancement(
                self.fiche, mode, ctx, montages, MOTEUR, racine=dossier
            )
        self.assertEqual(
            cmd[:4], ["podman", "run", "--rm", "--userns=keep-id"]
        )
        image = cmd.index("docker.io/nablac0d3/sslyze:7.0.0")
        self.assertEqual(
            cmd[image + 1 :],
            [
                f"--json_out=/reports/{NOM}.json",
                "--tls_config=intermediate",
                "exemple.test:443",
            ],
        )
        self.assertIsNone(env)
        self.assertIsNone(cwd)

    def test_version_lue_dans_l_aide(self):
        version = mo.lire_version(
            "usage: sslyze [-h]\n\nSSLyze version 7.0.0\n",
            self.fiche.version.motif,
        )
        self.assertEqual(version, (7, 0, 0))
        self.assertTrue(mo.version_suffisante(self.fiche, version))
        self.assertFalse(mo.version_suffisante(self.fiche, (6, 3, 1)))

    # ------------------------------------------------------------------
    # Le résumé

    @staticmethod
    def _protocole(accepte):
        return {
            "status": "COMPLETED",
            "result": {
                "is_tls_version_supported": accepte,
                "accepted_cipher_suites": [{}] if accepte else [],
            },
        }

    def _rapport(self):
        """Un rapport inventé : un serveur joint (TLS 1.0 encore accepté,
        TLS 1.1 en échec, un magasin qui refuse la chaîne, Heartbleed et
        ROBOT), un serveur injoignable, une cible illisible."""
        scan = {
            "ssl_2_0_cipher_suites": self._protocole(False),
            "ssl_3_0_cipher_suites": self._protocole(False),
            "tls_1_0_cipher_suites": self._protocole(True),
            "tls_1_1_cipher_suites": {"status": "ERROR", "result": None},
            "tls_1_2_cipher_suites": self._protocole(True),
            "tls_1_3_cipher_suites": self._protocole(True),
            "certificate_info": {
                "status": "COMPLETED",
                "result": {
                    "certificate_deployments": [
                        {
                            "path_validation_results": [
                                {
                                    "trust_store": {"name": "Magasin B"},
                                    "was_validation_successful": False,
                                    "validation_error": "cert expired",
                                },
                                {
                                    "trust_store": {"name": "Magasin A"},
                                    "was_validation_successful": True,
                                    "validation_error": None,
                                },
                            ]
                        }
                    ]
                },
            },
            "heartbleed": {
                "status": "COMPLETED",
                "result": {"is_vulnerable_to_heartbleed": True},
            },
            "openssl_ccs_injection": {
                "status": "COMPLETED",
                "result": {"is_vulnerable_to_ccs_injection": False},
            },
            "robot": {
                "status": "COMPLETED",
                "result": {"robot_result": "VULNERABLE_WEAK_ORACLE"},
            },
        }
        return {
            "server_scan_results": [
                {
                    "server_location": {
                        "hostname": "exemple.test",
                        "port": 443,
                    },
                    "connectivity_status": "COMPLETED",
                    "scan_result": scan,
                },
                {
                    "server_location": {
                        "hostname": "192.0.2.10",
                        "port": 8443,
                    },
                    "connectivity_status": "ERROR",
                    "connectivity_error_trace": (
                        "Traceback (most recent call last):\n"
                        "  ...\n"
                        "errors.ConnectionToServerTimedOut: 192.0.2.10:8443"
                        ' -> "Connection to the server timed out".\n'
                    ),
                    "scan_result": None,
                },
            ],
            "invalid_server_strings": [
                {
                    "server_string": "exemple.test:99999",
                    "error_message": "Not a valid host:port",
                }
            ],
        }

    def _rapport_juge(self):
        """Le serveur joint du rapport seul, chaque commande qu'exige le
        contrôle TLSRef terminée : SSLyze a pu le juger, et son code 1 est
        un verdict de non-conformité."""
        rapport = self._rapport()
        del rapport["server_scan_results"][1:]
        rapport["invalid_server_strings"] = []
        serveur = rapport["server_scan_results"][0]
        serveur["scan_status"] = "COMPLETED"
        scan = serveur["scan_result"]
        scan["tls_1_1_cipher_suites"] = self._protocole(False)
        for commande in generale.SSLYZE_COMMANDES_CONFORMITE:
            scan.setdefault(commande, {"status": "COMPLETED", "result": {}})
        scan["http_headers"] = {"status": "NOT_SCHEDULED", "result": None}
        return rapport

    def _resumer(self, rapport, code, langue="en", **options):
        with tempfile.TemporaryDirectory() as dossier:
            ctx, _ = _contexte(
                self.fiche, "venv", dossier, "exemple.test:443", options
            )
            _ecrire(ctx, ".json", rapport)
            with mock.patch.object(generale, "get_lang", return_value=langue):
                return self.fiche.apres(ctx, code)

    def test_apres_resume_le_rapport(self):
        """Un protocole en échec est marqué « ? » et nommé, jamais tu
        comme refusé ; le code 1 d'un balayage incomplet n'est pas lu
        comme une non-conformité."""
        self.assertEqual(
            self._resumer(self._rapport(), 1),
            [
                "exemple.test:443 — TLS 1.0 ⚠, TLS 1.1 ?, TLS 1.2, TLS 1.3",
                "  ? incomplete scan: tls_1_1_cipher_suites",
                "  certificate: ✗ Magasin B (cert expired)",
                "  ⚠ vulnerable: Heartbleed, ROBOT",
                "192.0.2.10:8443 — ✗ Connection to the server timed out",
                "✗ exemple.test:99999: Not a valid host:port",
                "code 1: TLSRef compliance not checked on 2 server(s),"
                " scan incomplete (see the .txt report)",
            ],
        )

    def test_apres_non_conforme_quand_chaque_serveur_est_juge(self):
        self.assertEqual(
            self._resumer(self._rapport_juge(), 1),
            [
                "exemple.test:443 — TLS 1.0 ⚠, TLS 1.2, TLS 1.3",
                "  certificate: ✗ Magasin B (cert expired)",
                "  ⚠ vulnerable: Heartbleed, ROBOT",
                "code 1: not compliant with the TLSRef « intermediate »"
                " configuration (verdict in the .txt report)",
            ],
        )

    def test_apres_une_commande_exigee_en_echec_suspend_le_verdict(self):
        """Une commande du contrôle TLSRef hors protocoles (ici
        tls_fallback_scsv), ou un balayage du serveur inachevé, suffit à
        retirer le verdict de non-conformité."""
        rapport = self._rapport_juge()
        scan = rapport["server_scan_results"][0]["scan_result"]
        scan["tls_fallback_scsv"] = {"status": "ERROR", "result": None}
        lignes = self._resumer(rapport, 1)
        self.assertIn("  ? incomplete scan: tls_fallback_scsv", lignes)
        self.assertTrue(lignes[-1].startswith("code 1: TLSRef compliance not"))
        rapport = self._rapport_juge()
        rapport["server_scan_results"][0]["scan_status"] = "ERROR"
        lignes = self._resumer(rapport, 1)
        self.assertIn("not checked on 1 server(s)", lignes[-1])

    def test_apres_parle_la_langue_du_cli(self):
        lignes = self._resumer(self._rapport_juge(), 1, "fr")
        self.assertEqual(
            lignes[1], "  certificat : ✗ Magasin B (cert expired)"
        )
        self.assertEqual(lignes[2], "  ⚠ vulnérable : Heartbleed, ROBOT")
        self.assertTrue(lignes[3].startswith("code 1 : non conforme"))
        lignes = self._resumer(self._rapport(), 1, "fr")
        self.assertEqual(
            lignes[1], "  ? balayage incomplet : tls_1_1_cipher_suites"
        )
        self.assertTrue(
            lignes[-1].startswith("code 1 : conformité TLSRef non vérifiée")
        )

    def test_apres_sans_controle_de_conformite_ni_echec(self):
        rapport = self._rapport()
        validations = rapport["server_scan_results"][0]["scan_result"][
            "certificate_info"
        ]["result"]["certificate_deployments"][0]["path_validation_results"]
        validations[0]["was_validation_successful"] = True
        with tempfile.TemporaryDirectory() as dossier:
            ctx, _ = _contexte(
                self.fiche,
                "venv",
                dossier,
                "exemple.test:443",
                {"tls_config": "disable"},
            )
            _ecrire(ctx, ".json", rapport)
            with mock.patch.object(generale, "get_lang", return_value="en"):
                lignes = self.fiche.apres(ctx, 1)
                self.assertEqual(lignes[2], "  certificate: ✓")
                self.assertFalse(any("TLSRef" in ligne for ligne in lignes))
                ctx_ok, _ = _contexte(
                    self.fiche, "venv", dossier, "exemple.test:443"
                )
                lignes = self.fiche.apres(ctx_ok, 0)
        self.assertFalse(any("TLSRef" in ligne for ligne in lignes))

    def test_apres_coupe_un_long_rapport(self):
        rapport = self._rapport()
        rapport["server_scan_results"] = [
            rapport["server_scan_results"][1]
        ] * (generale.LIGNES_MAX + 5)
        with tempfile.TemporaryDirectory() as dossier:
            ctx, _ = _contexte(self.fiche, "venv", dossier, "exemple.test:443")
            _ecrire(ctx, ".json", rapport)
            lignes = self.fiche.apres(ctx, 0)
        self.assertEqual(len(lignes), generale.LIGNES_MAX)

    def test_apres_sans_rapport_lisible_rend_rien(self):
        for contenu in (None, "{tronqué", "[]", '{"autre": 1}', "[1, 2]"):
            with self.subTest(contenu=contenu):
                with tempfile.TemporaryDirectory() as dossier:
                    ctx, _ = _contexte(
                        self.fiche, "venv", dossier, "exemple.test:443"
                    )
                    if contenu is not None:
                        _ecrire(ctx, ".json", contenu)
                    self.assertEqual(self.fiche.apres(ctx, 1), [])

    def test_apres_tolere_un_serveur_abime(self):
        rapport = {
            "server_scan_results": [
                {
                    "connectivity_status": "COMPLETED",
                    "scan_result": {"certificate_info": {"status": "ERROR"}},
                },
                {"connectivity_status": "ERROR"},
            ]
        }
        with tempfile.TemporaryDirectory() as dossier:
            ctx, _ = _contexte(self.fiche, "venv", dossier, "exemple.test:443")
            _ecrire(ctx, ".json", rapport)
            with mock.patch.object(generale, "get_lang", return_value="en"):
                lignes = self.fiche.apres(ctx, 0)
        self.assertEqual(
            lignes,
            [
                "?:? — ?",
                "  ? incomplete scan: certificate_info",
                "?:? — ✗ ERROR",
            ],
        )


class TestWhatweb(unittest.TestCase):
    fiche = generale.WHATWEB

    def _attendus(self, base):
        return [
            "--colour=never",
            "--aggression=1",
            f"--log-json={base}.json",
            f"--log-verbose={base}.txt",
            f"--log-xml={base}.xml",
            "https://exemple.test/",
        ]

    def test_arguments_en_local(self):
        for nom_mode in ("source", "package"):
            with self.subTest(mode=nom_mode):
                with tempfile.TemporaryDirectory() as dossier:
                    ctx, _ = _contexte(
                        self.fiche, nom_mode, dossier, "https://exemple.test/"
                    )
                    args, env = self.fiche.arguments(ctx)
                self.assertEqual(args, self._attendus(ctx.souche))
                self.assertEqual(env, {})

    def test_arguments_en_image_locale(self):
        with tempfile.TemporaryDirectory() as dossier:
            ctx, _ = _contexte(
                self.fiche, "local-image", dossier, "https://exemple.test/"
            )
            args, _ = self.fiche.arguments(ctx)
            mode = mo.mode_par_nom(self.fiche, "local-image")
            ctx, montages = _contexte(
                self.fiche, "local-image", dossier, "https://exemple.test/"
            )
            cmd, _, _ = mo.commande_lancement(
                self.fiche, mode, ctx, montages, MOTEUR, racine=dossier
            )
        self.assertEqual(args, self._attendus(f"/reports/{NOM}"))
        image = cmd.index("erplibre/whatweb:0.6.4")
        self.assertEqual(cmd[image + 1 :], args)

    def test_aucune_agression_au_dela_du_niveau_un(self):
        """La fiche n'est pas intrusive : aucune option ne relève le
        niveau d'agression."""
        self.assertEqual(self.fiche.options, ())
        with tempfile.TemporaryDirectory() as dossier:
            ctx, _ = _contexte(
                self.fiche, "source", dossier, "https://exemple.test/"
            )
            args, _ = self.fiche.arguments(ctx)
        niveaux = [a for a in args if a.startswith(("-a", "--aggression"))]
        self.assertEqual(niveaux, ["--aggression=1"])

    def test_etapes_du_mode_source(self):
        """Le clone au commit épinglé, puis une commande « gem install » par
        gem, épinglée, sans résolution de dépendance, dans le GEM_HOME
        privé, que l'exécution reprend."""
        with tempfile.TemporaryDirectory() as dossier:
            mode = mo.mode_par_nom(self.fiche, "source")
            commandes = mo.commandes_git("whatweb", mode, racine=dossier)
            env = mo.environnement_mode("whatweb", mode, racine=dossier)
            gems = os.path.join(et.chemin_prive("whatweb", dossier), "gems")
            clone = mo.dossier_mode("whatweb", mode, dossier)
        self.assertIn(
            [
                *("git", "-C", clone, "fetch", "--depth", "1", "origin"),
                generale.WHATWEB_COMMIT,
            ],
            [c for c, _ in commandes],
        )
        installations = [(c, cwd) for c, cwd in commandes if c[0] == "gem"]
        self.assertEqual(
            len(installations), len(generale.GEMS_WHATWEB_EPINGLEES)
        )
        for (cmd, cwd), (nom, version) in zip(
            installations, generale.GEMS_WHATWEB_EPINGLEES
        ):
            self.assertEqual(
                cmd,
                [
                    "gem",
                    "install",
                    "--no-document",
                    "--ignore-dependencies",
                    "--install-dir",
                    gems,
                    nom,
                    "-v",
                    version,
                ],
            )
            self.assertEqual(cwd, clone)
            self.assertRegex(version, r"^\d+\.\d+\.\d+$")
        self.assertEqual(env["GEM_HOME"], gems)
        self.assertEqual(env["GEM_PATH"], gems)

    def test_les_gems_couvrent_ce_que_whatweb_charge(self):
        """addressable et sa dépendance, ipaddr, et les deux gems sorties
        des gems par défaut de Ruby 3.4 ; json reste celle de Ruby."""
        noms = [nom for nom, _ in generale.GEMS_WHATWEB_EPINGLEES]
        self.assertEqual(
            noms,
            [
                "public_suffix",
                "addressable",
                "ipaddr",
                "getoptlong",
                "resolv-replace",
            ],
        )
        self.assertLess(noms.index("public_suffix"), noms.index("addressable"))

    def test_lancement_du_mode_source(self):
        with tempfile.TemporaryDirectory() as dossier:
            mode = mo.mode_par_nom(self.fiche, "source")
            programme = os.path.join(
                mo.dossier_mode("whatweb", mode, dossier), "whatweb"
            )
            os.makedirs(os.path.dirname(programme))
            Path(programme).touch()
            ctx, montages = _contexte(
                self.fiche, "source", dossier, "https://exemple.test/"
            )
            cmd, env, cwd = mo.commande_lancement(
                self.fiche, mode, ctx, montages, racine=dossier
            )
            gems = os.path.join(et.chemin_prive("whatweb", dossier), "gems")
            self.assertEqual(cmd[0], programme)
            self.assertEqual(env["GEM_HOME"], gems)
            self.assertEqual(cwd, et.chemin_rapports("whatweb", dossier))

    def test_paquet_des_seules_familles_officielles(self):
        mode = mo.mode_par_nom(self.fiche, "package")
        self.assertEqual(mo.paquets_mode(mode, "apt-get"), (["whatweb"], []))
        self.assertEqual(mo.paquets_mode(mode, "dnf"), (["whatweb"], []))
        self.assertIsNone(mo.paquets_mode(mode, "pacman"))
        self.assertIsNone(mo.paquets_mode(mode, "zypper"))
        self.assertIsNone(mode.darwin)

    def test_version_lue_sans_minimum(self):
        sortie = (
            "WhatWeb version 0.6.4"
            " ( https://morningstarsecurity.com/research/whatweb/ )\n"
        )
        version = mo.lire_version(sortie, self.fiche.version.motif)
        self.assertEqual(version, (0, 6, 4))
        self.assertIsNone(self.fiche.version.minimum)
        # Le mode source sans son GEM_HOME ne répond pas : rien n'est
        # refusé pour autant.
        self.assertTrue(mo.version_suffisante(self.fiche, None))

    def test_le_dockerfile_suit_la_fiche(self):
        texte = DOCKERFILE_WHATWEB.read_text(encoding="utf-8")
        for base in re.findall(r"^FROM\s+(\S+)", texte, re.M):
            self.assertTrue(spec.image_epinglee(base), base)
        self.assertIn(
            f"ARG WHATWEB_VERSION={generale.WHATWEB_VERSION}\n", texte
        )
        # Le mode source et l'image locale tiennent le même commit.
        self.assertIn(f"ARG WHATWEB_COMMIT={generale.WHATWEB_COMMIT}\n", texte)
        self.assertIn(generale.WHATWEB_DEPOT, texte)
        self.assertIn('= "${WHATWEB_COMMIT}"', texte)
        self.assertIn("--ignore-dependencies", texte)
        boucle = re.search(r"for gem in (.*?); do", texte, re.S).group(1)
        self.assertEqual(
            boucle.replace("\\", " ").split(),
            [f"{n}:{v}" for n, v in generale.GEMS_WHATWEB_EPINGLEES],
        )
        self.assertIn('ENTRYPOINT ["/opt/whatweb/whatweb"]', texte)

    # ------------------------------------------------------------------
    # Le résumé

    def _entree(self, cible, statut, greffons):
        return {
            "target": cible,
            "http_status": statut,
            "request_config": {},
            "plugins": greffons,
        }

    def test_apres_une_ligne_par_url_visitee(self):
        rapport = [
            self._entree(
                "http://exemple.test/",
                301,
                {
                    "HTTPServer": {"string": ["nginx"]},
                    "RedirectLocation": {"string": ["https://exemple.test/"]},
                    "IP": {"string": ["192.0.2.10"]},
                },
            ),
            self._entree(
                "https://exemple.test/",
                200,
                {
                    "WordPress": {"version": ["6.4.2"]},
                    "PHP": {"version": ["8.2.1", "8.2"]},
                    "Title": {"string": ["Exemple"]},
                    "Country": {"string": ["RESERVED"], "module": ["ZZ"]},
                    "JQuery": {},
                    "MetaGenerator": {"string": ["x" * 60]},
                },
            ),
        ]
        with tempfile.TemporaryDirectory() as dossier:
            ctx, _ = _contexte(
                self.fiche, "source", dossier, "http://exemple.test/"
            )
            _ecrire(ctx, ".json", rapport)
            lignes = self.fiche.apres(ctx, 0)
        coupe = "x" * (generale.DETAIL_MAX - 1) + "…"
        self.assertEqual(
            lignes,
            [
                "http://exemple.test/ [301] HTTPServer[nginx]",
                "https://exemple.test/ [200] JQuery,"
                f" MetaGenerator[{coupe}], PHP[8.2.1,8.2],"
                " WordPress[6.4.2]",
            ],
        )

    def test_apres_borne_les_technologies(self):
        greffons = {f"Techno{n:02d}": {} for n in range(15)}
        with tempfile.TemporaryDirectory() as dossier:
            ctx, _ = _contexte(
                self.fiche, "source", dossier, "https://exemple.test/"
            )
            _ecrire(
                ctx,
                ".json",
                [self._entree("https://exemple.test/", 200, greffons)],
            )
            (ligne,) = self.fiche.apres(ctx, 0)
        reste = 15 - generale.TECHNOLOGIES_MAX
        self.assertTrue(ligne.endswith(f"Techno11, +{reste}"), ligne)

    def test_apres_sans_rapport_lisible_rend_rien(self):
        abimes = (
            None,
            '[\n{"target":"https://exemple.test/"}',
            '{"target": "https://exemple.test/"}',
            '["texte"]',
        )
        for contenu in abimes:
            with self.subTest(contenu=contenu):
                with tempfile.TemporaryDirectory() as dossier:
                    ctx, _ = _contexte(
                        self.fiche, "source", dossier, "https://exemple.test/"
                    )
                    if contenu is not None:
                        _ecrire(ctx, ".json", contenu)
                    self.assertEqual(self.fiche.apres(ctx, 1), [])

    def test_apres_d_un_rapport_vide(self):
        with tempfile.TemporaryDirectory() as dossier:
            ctx, _ = _contexte(
                self.fiche, "source", dossier, "https://exemple.test/"
            )
            _ecrire(ctx, ".json", "[\n]\n")
            self.assertEqual(self.fiche.apres(ctx, 0), [])


if __name__ == "__main__":
    unittest.main()
