#!/usr/bin/env python3
# © 2026 TechnoLibre (http://www.technolibre.ca)
# License AGPL-3.0 or later (http://www.gnu.org/licenses/agpl)
"""Les fiches de la catégorie « audience » et leurs crochets.

Le registre (test_external_tools_specs) contrôle déjà la forme commune de
chaque fiche ; ce fichier vérifie ce qui est propre à la catégorie :

- GoAccess : les arguments exacts en paquet et en conteneur (journal vu du
  processus, rapports HTML et JSON, options), le bilan lu dans le JSON ;
- les crochets `env` des services : l'URL de base calculée ou gardée, la
  clé hexadécimale d'Umami tirée une fois ;
- les gabarits compose : interface et ports publiés, aucun secret écrit,
  bases jamais publiées, rendu par « compose config » quand un moteur
  répond.

Les adresses et les noms sont ceux que les RFC réservent à la
documentation ou aux essais (192.0.2.0/24, 2001:db8::/32, .test).
"""

import json
import os
import re
import shutil
import string
import subprocess
import tempfile
import unittest
from pathlib import Path

from script.todo import external_tools as et
from script.todo import external_tools_moteur as mo
from script.todo import external_tools_spec as spec
from script.todo.external_tools_specs import REGISTRE, audience

CONF = Path(et.RACINE) / "conf" / "external_tools"
SERVICES = ("matomo", "plausible", "umami", "uptime_kuma", "changedetection")


def _compose():
    """La commande compose qui sait lire un fichier ici, ou None."""
    for cmd in (["docker", "compose"], ["podman", "compose"]):
        if not shutil.which(cmd[0]):
            continue
        try:
            code = subprocess.run(
                cmd + ["version"],
                capture_output=True,
                timeout=30,
                check=False,
            ).returncode
        except (OSError, subprocess.TimeoutExpired):
            continue
        if code == 0:
            return cmd
    return None


class TestFiches(unittest.TestCase):
    def test_la_categorie_porte_ses_six_outils_dans_l_ordre(self):
        cles = [o.cle for o in audience.OUTILS_CATEGORIE]
        self.assertEqual(
            cles,
            [
                "matomo",
                "plausible",
                "umami",
                "goaccess",
                "uptime_kuma",
                "changedetection",
            ],
        )
        for fiche in audience.OUTILS_CATEGORIE:
            with self.subTest(cle=fiche.cle):
                self.assertIs(REGISTRE[fiche.cle], fiche)
                self.assertEqual(spec.valider_outil(fiche), [])
                self.assertFalse(fiche.intrusif)

    def test_plausible_jamais_sous_la_correction_de_securite(self):
        etiquette = audience.IMAGE_PLAUSIBLE.rsplit(":", 1)[1]
        version = tuple(int(n) for n in etiquette.lstrip("v").split("."))
        self.assertGreaterEqual(version, audience.PLAUSIBLE_MINIMUM)
        self.assertGreaterEqual(audience.PLAUSIBLE_MINIMUM, (3, 2, 2))

    def test_licence_de_plausible(self):
        # « AGPLv3 or any later version » selon le README du projet.
        self.assertEqual(REGISTRE["plausible"].licence, "AGPL-3.0-or-later")

    def test_les_interfaces_ouvertes_avant_le_premier_compte_se_confirment(
        self,
    ):
        """Chaque service garde une interface sans compte tant qu'un
        premier compte n'existe pas : l'exposer se confirme, et le danger
        propre se dit."""
        for cle in SERVICES:
            service = REGISTRE[cle].service
            with self.subTest(cle=cle):
                self.assertTrue(service.exposition_confirmee)
                self.assertIsInstance(service.exposition, spec.Texte)
                self.assertIsNotNone(service.admin)
                self.assertTrue(service.projet.startswith("erplibre_"))

    def test_umami_annonce_le_compte_par_defaut(self):
        admin = REGISTRE["umami"].service.admin
        self.assertEqual(admin.compte, "admin")
        self.assertIn("umami", admin.indice.en)
        self.assertIn("umami", admin.indice.fr)

    def test_les_sondes(self):
        attendues = {
            "matomo": "/",
            "plausible": "/api/health",
            "umami": "/api/heartbeat",
            "uptime_kuma": "/api/entry-page",
            "changedetection": "/",
        }
        for cle, sonde in attendues.items():
            with self.subTest(cle=cle):
                self.assertEqual(REGISTRE[cle].service.sonde, sonde)

    def test_les_secrets_tires(self):
        attendus = {
            "matomo": {"MATOMO_DB_PASSWORD", "MATOMO_DB_ROOT_PASSWORD"},
            "plausible": {
                "PLAUSIBLE_SECRET_KEY_BASE",
                "PLAUSIBLE_DB_PASSWORD",
            },
            "umami": {
                "UMAMI_DB_PASSWORD",
                "UMAMI_APP_SECRET",
                "UMAMI_2FA_KEY",
            },
            "uptime_kuma": set(),
            "changedetection": set(),
        }
        for cle, noms in attendus.items():
            with self.subTest(cle=cle):
                secrets = REGISTRE[cle].service.secrets
                self.assertEqual({s.variable for s in secrets}, noms)
        cle_plausible = {
            s.variable: s.longueur
            for s in REGISTRE["plausible"].service.secrets
        }
        # SECRET_KEY_BASE : 64 octets au moins, exigés par Phoenix.
        self.assertGreaterEqual(cle_plausible["PLAUSIBLE_SECRET_KEY_BASE"], 64)


class TestUrlPublique(unittest.TestCase):
    def _contexte(self, ancien=None, interface="127.0.0.1"):
        return {
            "interface": interface,
            "ports": {"X_PORT": 4810},
            "ancien": ancien or {},
            "url": "http://127.0.0.1:4810/",
        }

    def _url(self, contexte):
        return audience.url_publique(contexte, "X_URL", "X_BIND", "X_PORT")

    def test_l_url_calculee_par_l_ancienne_interface_ne_se_garde_pas(self):
        ancien = {
            "X_BIND": "192.0.2.10",
            "X_PORT": "4810",
            "X_URL": "http://192.0.2.10:4810",
        }
        contexte = self._contexte(ancien)
        contexte["ports"] = {"X_PORT": 4811}
        contexte["url"] = "http://127.0.0.1:4811/"
        self.assertEqual(self._url(contexte), "http://127.0.0.1:4811")
        contexte = self._contexte(ancien, interface="192.0.2.20")
        contexte["url"] = "http://192.0.2.20:4810/"
        self.assertEqual(self._url(contexte), "http://192.0.2.20:4810")

    def test_une_adresse_posee_a_la_main_survit_au_changement(self):
        # Même hôte que l'ancienne interface, autre port : l'opérateur
        # l'a posée (un mandataire inverse sur la machine).
        ancien = {
            "X_BIND": "192.0.2.10",
            "X_PORT": "4810",
            "X_URL": "http://192.0.2.10:8443/",
        }
        self.assertEqual(
            self._url(self._contexte(ancien)), "http://192.0.2.10:8443"
        )
        ancien["X_URL"] = "https://stats.exemple.test"
        self.assertEqual(
            self._url(self._contexte(ancien)), "https://stats.exemple.test"
        )

    def test_les_crochets_suivent_le_changement_d_interface(self):
        for cle, prefixe in (
            ("plausible", "PLAUSIBLE"),
            ("changedetection", "CHANGEDETECTION"),
        ):
            with self.subTest(cle=cle):
                contexte = self._contexte(
                    {
                        f"{prefixe}_BIND": "192.0.2.10",
                        f"{prefixe}_PORT": "4810",
                        f"{prefixe}_BASE_URL": "http://192.0.2.10:4810",
                    }
                )
                self.assertEqual(
                    REGISTRE[cle].service.env(contexte),
                    {f"{prefixe}_BASE_URL": "http://127.0.0.1:4810"},
                )

    def test_calculee_sans_barre_finale(self):
        self.assertEqual(
            self._url(self._contexte()),
            "http://127.0.0.1:4810",
        )

    def test_une_ancienne_boucle_locale_suit_le_nouveau_port(self):
        contexte = self._contexte({"X_URL": "http://127.0.0.1:4899"})
        self.assertEqual(self._url(contexte), "http://127.0.0.1:4810")
        contexte = self._contexte({"X_URL": "http://localhost:4899/"})
        self.assertEqual(self._url(contexte), "http://127.0.0.1:4810")

    def test_l_interface_liee_n_est_pas_un_choix_de_l_operateur(self):
        contexte = self._contexte(
            {"X_URL": "http://192.0.2.10:4899"}, interface="192.0.2.10"
        )
        contexte["url"] = "http://192.0.2.10:4810/"
        self.assertEqual(self._url(contexte), "http://192.0.2.10:4810")

    def test_un_nom_public_pose_par_l_operateur_se_garde(self):
        contexte = self._contexte(
            {"X_URL": "https://stats.exemple.test/"}, interface="0.0.0.0"
        )
        self.assertEqual(
            self._url(contexte),
            "https://stats.exemple.test",
        )

    def test_une_valeur_illisible_est_remplacee(self):
        for ancienne in ("http://[2001:db8::1", "pas une url", "  "):
            with self.subTest(ancienne=ancienne):
                contexte = self._contexte({"X_URL": ancienne})
                self.assertEqual(
                    self._url(contexte),
                    "http://127.0.0.1:4810",
                )

    def test_les_crochets_env_des_services(self):
        contexte = self._contexte()
        self.assertEqual(
            REGISTRE["plausible"].service.env(contexte),
            {"PLAUSIBLE_BASE_URL": "http://127.0.0.1:4810"},
        )
        self.assertEqual(
            REGISTRE["changedetection"].service.env(contexte),
            {"CHANGEDETECTION_BASE_URL": "http://127.0.0.1:4810"},
        )
        self.assertIsNone(REGISTRE["matomo"].service.env)
        self.assertIsNone(REGISTRE["uptime_kuma"].service.env)
        self.assertIsNone(REGISTRE["umami"].service.env)


class TestUmamiCle(unittest.TestCase):
    """UMAMI_2FA_KEY : un Secret hexadécimal, tiré par le moteur au premier
    déploiement et gardé ensuite comme tout secret du .env."""

    def test_un_secret_de_64_hexadecimaux(self):
        secrets = {s.variable: s for s in REGISTRE["umami"].service.secrets}
        cle = secrets["UMAMI_2FA_KEY"]
        self.assertEqual((cle.longueur, cle.alphabet), (64, "hex"))
        tiree = et.mot_de_passe(cle.longueur, cle.alphabet)
        self.assertEqual(len(tiree), 64)
        self.assertTrue(all(c in string.hexdigits for c in tiree))


class AvecDossier(unittest.TestCase):
    def setUp(self):
        self.dossier = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.dossier)
        self.souche = os.path.join(self.dossier, "reports", "acces_1")
        os.makedirs(os.path.dirname(self.souche))
        self.journal = os.path.join(self.dossier, "access.log")
        self.fiche = REGISTRE["goaccess"]

    def _ctx(self, nom_mode, options=None, langue="fr"):
        mode = mo.mode_par_nom(self.fiche, nom_mode)
        options = spec.plafonner(
            self.fiche, {**spec.defauts(self.fiche), **(options or {})}
        )
        ctx, _ = mo.contexte(
            self.fiche,
            mode,
            self.journal,
            options,
            self.souche,
            racine=self.dossier,
            langue=langue,
        )
        return ctx


class TestGoAccessArguments(AvecDossier):
    def test_paquet_lit_le_journal_en_place(self):
        args, env = self.fiche.arguments(self._ctx("package"))
        self.assertEqual(
            args,
            [
                self.journal,
                "--log-format=COMBINED",
                "--no-global-config",
                "--json-pretty-print",
                "-o",
                self.souche + ".html",
                "-o",
                self.souche + ".json",
                "--anonymize-ip",
            ],
        )
        self.assertEqual(env, {})

    def test_conteneur_lit_la_copie_dans_reports(self):
        args, _ = self.fiche.arguments(self._ctx("container"))
        self.assertEqual(args[0], "/reports/acces_1.input.log")
        self.assertIn("/reports/acces_1.html", args)
        self.assertIn("/reports/acces_1.json", args)
        self.assertNotIn(self.journal, args)

    def test_options(self):
        args, _ = self.fiche.arguments(
            self._ctx(
                "package",
                {"format": "VCOMBINED", "anonymiser": False, "robots": True},
            )
        )
        self.assertIn("--log-format=VCOMBINED", args)
        self.assertNotIn("--anonymize-ip", args)
        self.assertIn("--ignore-crawlers", args)

    def test_un_format_inconnu_reprend_le_defaut(self):
        args, _ = self.fiche.arguments(
            self._ctx("package", {"format": "--output=/tmp/x"})
        )
        self.assertIn("--log-format=COMBINED", args)

    def test_chaque_format_est_un_choix(self):
        question = self.fiche.options[0]
        self.assertEqual(question.variable, "format")
        for nom in audience.FORMATS_GOACCESS:
            with self.subTest(format=nom):
                self.assertEqual(spec.valider_option(question, nom), (nom, ""))
        self.assertEqual(
            spec.valider_option(question, "%h %^"), (None, "choix")
        )

    def test_la_copie_de_l_entree_garde_l_extension(self):
        mode = mo.mode_par_nom(self.fiche, "container")
        source, copie = mo.entree_a_copier(
            self.fiche, mode, self.journal, self.souche
        )
        self.assertEqual(source, self.journal)
        self.assertEqual(copie, self.souche + ".input.log")
        paquet = mo.mode_par_nom(self.fiche, "package")
        self.assertIsNone(
            mo.entree_a_copier(self.fiche, paquet, self.journal, self.souche)
        )

    def test_version_lue_et_minimum(self):
        lue = mo.lire_version(
            "GoAccess - 1.12.\nFor more details visit",
            self.fiche.version.motif,
        )
        self.assertEqual(lue, (1, 12))
        self.assertTrue(mo.version_suffisante(self.fiche, lue))
        self.assertFalse(mo.version_suffisante(self.fiche, (1, 4)))

    def test_les_formats_proposes_existent_des_le_minimum(self):
        # TRAEFIKCLF n'existe qu'à partir de GoAccess 1.9 : le proposer
        # sous un minimum plus bas ferait échouer un paquet 1.5 à 1.8.
        self.assertEqual(self.fiche.version.minimum, (1, 5))
        self.assertNotIn("TRAEFIKCLF", audience.FORMATS_GOACCESS)


class TestGoAccessApres(AvecDossier):
    def _ecrire(self, contenu):
        with open(self.souche + ".json", "w", encoding="utf-8") as fichier:
            fichier.write(contenu)

    def _apres(self, langue="fr", options=None):
        """Le résumé dans la langue du Contexte, que le moteur pose."""
        return self.fiche.apres(self._ctx("package", options, langue), 0)

    def test_bilan_en_francais_et_en_anglais(self):
        self._ecrire(
            json.dumps(
                {
                    "general": {
                        "total_requests": 60,
                        "valid_requests": 51,
                        "unique_visitors": 18,
                        "start_date": "01/Nov/2026",
                        "end_date": "29/Nov/2026",
                    }
                }
            )
        )
        self.assertEqual(
            self._apres("fr"),
            [
                "Requêtes : 51 valides sur 60, visiteurs uniques : 18",
                "Période : 01/Nov/2026 au 29/Nov/2026",
            ],
        )
        self.assertEqual(
            self._apres("en"),
            [
                "Requests: 51 valid of 60, unique visitors: 18",
                "Period: 01/Nov/2026 to 29/Nov/2026",
            ],
        )

    def test_un_echec_sans_rapport_designe_le_format(self):
        # GoAccess, au mauvais format : code 1 et aucun rapport écrit.
        ctx = self._ctx("package", {"format": "W3C"})
        lignes = self.fiche.apres(ctx, 1)
        self.assertEqual(
            lignes,
            [
                "Aucune requête valide : le journal n'est sans doute pas"
                " au format W3C."
            ],
        )

    def test_aucune_requete_valide_designe_le_format(self):
        self._ecrire(
            json.dumps(
                {"general": {"total_requests": 12, "valid_requests": 0}}
            )
        )
        lignes = self._apres("en", {"format": "W3C"})
        self.assertEqual(len(lignes), 2)
        self.assertIn("W3C", lignes[1])

    def test_un_rapport_absent_ou_abime_ne_leve_pas(self):
        self.assertEqual(self._apres(), [])
        for contenu in ("{", "[]", '{"general": null}', '{"autre": {}}'):
            with self.subTest(contenu=contenu):
                self._ecrire(contenu)
                self.assertEqual(self._apres(), [])
        self._ecrire('{"general": {"total_requests": "beaucoup"}}')
        self.assertEqual(self._apres(), [])


class TestGabarits(unittest.TestCase):
    def _texte(self, cle):
        return (CONF / cle / "docker-compose.yml").read_text(encoding="utf-8")

    def _yaml(self, cle):
        try:
            import yaml
        except ImportError:
            self.skipTest("PyYAML absent")
        return yaml.safe_load(self._texte(cle))

    def test_seule_l_interface_web_est_publiee_sur_l_interface_choisie(self):
        for cle in SERVICES:
            service = REGISTRE[cle].service
            with self.subTest(cle=cle):
                donnees = self._yaml(cle)
                publies = [
                    (nom, p)
                    for nom, svc in donnees["services"].items()
                    for p in svc.get("ports", [])
                ]
                self.assertEqual(len(publies), 1, publies)
                port = publies[0][1]
                defaut = dict(spec.ports_defaut(REGISTRE[cle]))[
                    service.port_web
                ]
                self.assertTrue(
                    port.startswith(
                        f"${{{service.bind}:-127.0.0.1}}:"
                        f"${{{service.port_web}:-{defaut}}}:"
                    ),
                    port,
                )

    def test_aucun_secret_ni_etiquette_flottante(self):
        for cle in SERVICES:
            texte = self._texte(cle)
            fiche = REGISTRE[cle]
            with self.subTest(cle=cle):
                self.assertNotRegex(texte, r"image: [^\n]*:latest\b")
                for secret in fiche.service.secrets:
                    self.assertIn("${" + secret.variable + ":?", texte)
                self.assertNotRegex(
                    texte, re.compile(r"PASSWORD: *[\"']?[A-Za-z0-9]{8,}")
                )
                self.assertNotIn("container_name", texte)

    def test_umami_et_plausible_lisent_leurs_variables_calculees(self):
        self.assertIn("${UMAMI_2FA_KEY:?", self._texte("umami"))
        self.assertIn("${PLAUSIBLE_BASE_URL:?", self._texte("plausible"))
        self.assertIn(
            "${CHANGEDETECTION_BASE_URL:?", self._texte("changedetection")
        )

    def test_plausible_ecrit_les_reglages_de_clickhouse_au_demarrage(self):
        # Ni « configs » ni montage voisin : podman-compose ignore le
        # premier, et le moteur ne copie que docker-compose.yml.
        import xml.etree.ElementTree as ET

        donnees = self._yaml("plausible")
        self.assertNotIn("configs", donnees)
        events_db = donnees["services"]["events_db"]
        self.assertNotIn("configs", events_db)
        sh, option, script = events_db["entrypoint"]
        self.assertEqual((sh, option), ("/bin/sh", "-c"))
        self.assertNotIn("$", script)
        self.assertEqual(
            script.strip().splitlines()[-1], "exec /entrypoint.sh"
        )
        fichiers = dict(
            re.findall(r"cat > (\S+) <<'XML'\n(.*?)\nXML\n", script, re.S)
        )
        self.assertEqual(
            set(fichiers),
            {
                "/etc/clickhouse-server/config.d/logs.xml",
                "/etc/clickhouse-server/config.d/ipv4-only.xml",
                "/etc/clickhouse-server/config.d/low-resources.xml",
                "/etc/clickhouse-server/users.d/"
                "default-profile-low-resources-overrides.xml",
            },
        )
        for chemin, contenu in fichiers.items():
            with self.subTest(fichier=chemin):
                self.assertEqual(ET.fromstring(contenu).tag, "clickhouse")
        journaux = ET.fromstring(
            fichiers["/etc/clickhouse-server/config.d/logs.xml"]
        )
        self.assertEqual(journaux.find("trace_log").get("remove"), "remove")

    def test_compose_config_rend_chaque_gabarit(self):
        cmd = _compose()
        if cmd is None:
            self.skipTest("no compose command answers here")
        env = {k: v for k, v in os.environ.items() if k != "DOCKER_HOST"}
        for cle in SERVICES:
            service = REGISTRE[cle].service
            with self.subTest(cle=cle), tempfile.TemporaryDirectory() as d:
                shutil.copyfile(
                    et.chemin_gabarit(cle), os.path.join(d, et.GABARIT)
                )
                valeurs = {service.bind: "127.0.0.1"}
                for rang, port in enumerate(service.ports):
                    valeurs[port.variable] = str(40000 + rang)
                for secret in service.secrets:
                    valeurs[secret.variable] = et.mot_de_passe(
                        secret.longueur, secret.alphabet
                    )
                if service.env:
                    valeurs.update(
                        service.env(
                            {
                                "interface": "127.0.0.1",
                                "ports": {},
                                "ancien": {},
                                "url": "http://127.0.0.1:40000/",
                            }
                        )
                    )
                et.ecrire_env(os.path.join(d, et.ENV), valeurs)
                fin = subprocess.run(
                    cmd
                    + ["-p", "test_" + cle, "-f", os.path.join(d, et.GABARIT)]
                    + ["config"],
                    capture_output=True,
                    text=True,
                    timeout=120,
                    env=env,
                    check=False,
                )
                self.assertEqual(fin.returncode, 0, f"{cle}: {fin.stderr}")
                self.assertIn("127.0.0.1", fin.stdout)
                self.assertIn("40000", fin.stdout)
                for secret in service.secrets:
                    self.assertIn(valeurs[secret.variable], fin.stdout)


if __name__ == "__main__":
    unittest.main()
