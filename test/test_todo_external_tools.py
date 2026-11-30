#!/usr/bin/env python3
# © 2026 TechnoLibre (http://www.technolibre.ca)
# License AGPL-3.0 or later (http://www.gnu.org/licenses/agpl)
"""La logique des outils externes : ce qui se valide avant de rien lancer.

Une interface, un port, une URL et un chemin de rapport viennent tous d'une
saisie. Chacun est vérifié ici sans moteur ni réseau : le port occupé l'est
par un socket du test, le dossier privé est un dossier temporaire, et les
adresses sont celles que les RFC réservent à la documentation.

Les gabarits compose ne sont lus par un vrai « compose config » que là où un
moteur sait composer ; ailleurs, le test se saute plutôt que de passer.
"""

import asyncio
import datetime
import io
import os
import shutil
import socket
import stat
import subprocess
import tempfile
import unittest
from unittest import mock

from script.todo import external_tools as et

RACINE_DEPOT = et.RACINE


class AvecRacine(unittest.TestCase):
    """Une racine temporaire tient lieu de dépôt : private/ y naît."""

    def setUp(self):
        self.racine = tempfile.mkdtemp(prefix="ext_tools_")
        self.addCleanup(shutil.rmtree, self.racine, True)


class TestInterface(unittest.TestCase):
    def test_les_adresses_ipv4_sont_admises(self):
        for texte, attendu in (
            ("127.0.0.1", "127.0.0.1"),
            ("0.0.0.0", "0.0.0.0"),
            (" 192.0.2.10 ", "192.0.2.10"),
        ):
            self.assertEqual(et.valider_interface(texte), attendu)

    def test_une_interface_invalide_est_refusee(self):
        for texte in (
            "",
            None,
            "localhost",
            "999.1.1.1",
            "192.0.2",
            "127.0.0.1:80",
            "::1",
            "2001:db8::1",
        ):
            self.assertIsNone(et.valider_interface(texte), texte)

    def test_une_adresse_etrangere_a_la_machine_est_dite(self):
        # 192.0.2.0/24 est réservé à la documentation : aucune interface ne
        # le porte.
        self.assertEqual(et.port_libre("192.0.2.1", 0), "adresse_absente")


class TestPort(unittest.TestCase):
    def test_valider_port(self):
        self.assertEqual(et.valider_port("3000"), 3000)
        self.assertEqual(et.valider_port(65535), 65535)
        for texte in ("0", "65536", "-1", "abc", "", None, "３０００"):
            self.assertIsNone(et.valider_port(texte), texte)

    def test_un_port_occupe_est_refuse(self):
        ecoute = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        self.addCleanup(ecoute.close)
        ecoute.bind(("127.0.0.1", 0))
        ecoute.listen(1)
        port = ecoute.getsockname()[1]
        self.assertEqual(et.port_libre("127.0.0.1", port), "occupe")
        # Toutes les interfaces recouvrent la boucle locale.
        self.assertEqual(et.port_libre("0.0.0.0", port), "occupe")

    def test_un_port_libre_est_admis(self):
        sonde = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        sonde.bind(("127.0.0.1", 0))
        port = sonde.getsockname()[1]
        sonde.close()
        self.assertEqual(et.port_libre("127.0.0.1", port), "")

    def test_le_port_suivant_saute_l_occupe_et_l_exclu(self):
        ecoute = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        self.addCleanup(ecoute.close)
        ecoute.bind(("127.0.0.1", 0))
        ecoute.listen(1)
        port = ecoute.getsockname()[1]
        suivant = et.port_suivant("127.0.0.1", port, exclus={port + 1})
        self.assertIsNotNone(suivant)
        self.assertNotIn(suivant, (port, port + 1))
        self.assertEqual(et.port_libre("127.0.0.1", suivant), "")


class TestPortsReserves(AvecRacine):
    def test_le_port_d_un_autre_outil_est_reserve(self):
        et.ecrire_env(
            et.chemin_env("web_check", self.racine),
            {"WEB_CHECK_BIND": "127.0.0.1", "WEB_CHECK_PORT": "3000"},
        )
        pris = et.ports_reserves(sauf="asqatasun", racine=self.racine)
        self.assertEqual(pris[3000], ("web_check", "WEB_CHECK_PORT"))
        # Ses propres ports ne le gênent pas au redéploiement.
        self.assertNotIn(
            3000, et.ports_reserves(sauf="web_check", racine=self.racine)
        )


class TestEnv(AvecRacine):
    def test_aller_retour_cles_inconnues_gardees(self):
        chemin = et.chemin_env("asqatasun", self.racine)
        et.ecrire_env(chemin, {"INCONNUE": "garde-moi", "ASQATASUN_BIND": "x"})
        fusion = et.fusionner_env(
            et.lire_env(chemin),
            {"ASQATASUN_BIND": "127.0.0.1", "ASQATASUN_WEB_PORT": 8080},
        )
        et.ecrire_env(chemin, fusion, entete=("en-tête",))
        relu = et.lire_env(chemin)
        self.assertEqual(
            relu,
            {
                "INCONNUE": "garde-moi",
                "ASQATASUN_BIND": "127.0.0.1",
                "ASQATASUN_WEB_PORT": "8080",
            },
        )
        self.assertEqual(list(relu)[0], "INCONNUE")

    def test_le_fichier_nait_en_0600_meme_sous_un_umask_ouvert(self):
        ancien = os.umask(0)
        try:
            chemin = et.ecrire_env(
                et.chemin_env("web_check", self.racine), {"A": "b"}
            )
        finally:
            os.umask(ancien)
        self.assertEqual(stat.S_IMODE(os.stat(chemin).st_mode), 0o600)
        dossier = os.path.dirname(chemin)
        self.assertEqual(stat.S_IMODE(os.stat(dossier).st_mode), 0o700)
        self.assertFalse(os.path.exists(chemin + ".tmp"))

    def test_une_valeur_speciale_est_citee_et_relue_telle_quelle(self):
        chemin = et.chemin_env("web_check", self.racine)
        valeur = "a b $HOME #x"
        et.ecrire_env(chemin, {"CLE": valeur})
        with open(chemin, encoding="utf-8") as fichier:
            self.assertIn("CLE='a b $HOME #x'", fichier.read())
        self.assertEqual(et.lire_env(chemin)["CLE"], valeur)

    def test_saut_de_ligne_et_apostrophe_refuses(self):
        for valeur in ("a\nB=c", "a'b", "a\rb"):
            with self.assertRaises(ValueError):
                et.rendre_valeur(valeur)
        with self.assertRaises(ValueError):
            et.rendre_env({"1MAUVAIS": "x"})

    def test_none_retire_une_cle(self):
        self.assertEqual(
            et.fusionner_env({"A": "1", "B": "2"}, {"A": None, "C": 3}),
            {"B": "2", "C": "3"},
        )

    def test_lecture_tolerante(self):
        chemin = os.path.join(self.racine, "x.env")
        with open(chemin, "w", encoding="utf-8") as fichier:
            fichier.write(
                '# commentaire\n\nexport A=1\nB = "deux"\nsans_egal\n'
                "9X=refusee\n"
            )
        self.assertEqual(et.lire_env(chemin), {"A": "1", "B": "deux"})
        self.assertEqual(et.lire_env(os.path.join(self.racine, "absent")), {})


class TestCibles(unittest.TestCase):
    def test_valider_url(self):
        self.assertEqual(et.valider_url("example.com"), "https://example.com")
        self.assertEqual(
            et.valider_url("http://example.com:8080/a?b=c"),
            "http://example.com:8080/a?b=c",
        )
        for texte in (
            "",
            "ftp://example.com/",
            "javascript:alert(1)",
            "file:///etc/passwd",
            "https://exa mple.com/",
            "https://-rf.example.com/",
            "https://example.com:99999/",
            "https://example.com/\x00",
            "https:///chemin",
        ):
            self.assertIsNone(et.valider_url(texte), texte)

    def test_valider_cible_tls(self):
        self.assertEqual(
            et.valider_cible_tls("example.com"), "example.com:443"
        )
        self.assertEqual(
            et.valider_cible_tls("https://example.com:8443/x"),
            "example.com:8443",
        )
        self.assertEqual(
            et.valider_cible_tls("192.0.2.10:993"), "192.0.2.10:993"
        )
        self.assertEqual(
            et.valider_cible_tls("[2001:db8::1]:443"), "[2001:db8::1]:443"
        )
        for texte in (
            "",
            "-oProxyCommand=x",
            "example.com:0",
            "a b",
            "ftp://x",
        ):
            self.assertIsNone(et.valider_cible_tls(texte), texte)

    def test_la_zone_ipv6_n_admet_aucun_caractere_du_shell(self):
        self.assertEqual(
            et.valider_cible_tls("[fe80::1%eth0]:443"), "[fe80::1%eth0]:443"
        )
        for texte in (
            "[fe80::1%$(touch x)]:443",
            "[fe80::1%;true]:443",
            "https://[fe80::1%25;true]/",
        ):
            self.assertIsNone(et.valider_cible_tls(texte), texte)
            self.assertIsNone(et.valider_url(texte), texte)

    def test_nom_de_domaine_assaini(self):
        for cible, attendu in (
            ("https://Example.COM/page", "example.com"),
            ("https://user:secret@example.com:8443/", "example.com"),
            ("https://../../x", "site"),
            ("https://a/b?c=../", "a"),
            ("https://exämple.example/", "xn--exmple-cua.example"),
            ("example.com:443", "example.com"),
            ("", "site"),
            ("https://%2e%2e%2fx/", "2e_2e_2fx"),
        ):
            self.assertEqual(et.nom_de_domaine(cible), attendu, cible)


class TestRapports(AvecRacine):
    HOSTILES = (
        "https://../../x",
        "https://a/b?c=../",
        "//../../../etc/passwd",
        "https://exämple.example/",
        "https://%2e%2e/",
        "https://example.com/../../..",
        "‮..",
        "",
    )

    def test_le_chemin_reste_sous_reports(self):
        dossier = os.path.realpath(
            et.chemin_rapports("web_check", self.racine)
        )
        quand = datetime.datetime(2001, 2, 3, 4, 5, 6)
        for cible in self.HOSTILES:
            souche = et.souche_rapport("web_check", cible, quand, self.racine)
            self.assertEqual(
                os.path.dirname(os.path.realpath(souche + ".json")),
                dossier,
                cible,
            )
            self.assertTrue(
                os.path.basename(souche).endswith("_20010203-040506"), cible
            )

    def test_deux_rapports_de_la_meme_seconde_ne_se_chevauchent_pas(self):
        quand = datetime.datetime(2001, 2, 3, 4, 5, 6)
        premier = et.souche_rapport(
            "testssl", "example.com", quand, self.racine
        )
        open(premier + ".json", "w").close()
        second = et.souche_rapport(
            "testssl", "example.com", quand, self.racine
        )
        self.assertEqual(second, premier + "-2")

    def test_les_rapports_plus_vieux_que_n_jours(self):
        dossier = et.creer_dossier_prive(
            et.chemin_rapports("wec", self.racine)
        )
        maintenant = 2_000_000_000
        for nom, jours in (("vieux.json", 120), ("recent.json", 10)):
            chemin = os.path.join(dossier, nom)
            with open(chemin, "w") as fichier:
                fichier.write("{}")
            date = maintenant - jours * 86400
            os.utime(chemin, (date, date))
        vieux = et.rapports_plus_vieux("wec", 90, maintenant, self.racine)
        self.assertEqual([r["nom"] for r in vieux], ["vieux.json"])
        self.assertEqual(vieux[0]["taille"], 2)
        self.assertEqual(
            [r["nom"] for r in et.rapports("wec", self.racine)],
            ["vieux.json", "recent.json"],
        )


class TestCategories(AvecRacine):
    def test_installation_configuration_rapports(self):
        prive = et.creer_dossier_prive(et.chemin_prive("wec", self.racine))
        os.makedirs(os.path.join(prive, "npm", "node_modules"))
        with open(os.path.join(prive, "npm", "package.json"), "w") as f:
            f.write("{}")
        et.ecrire_env(os.path.join(prive, ".env"), {"WEC_PORT": "8080"})
        os.makedirs(os.path.join(prive, "reports"))
        categories = {
            c["categorie"]: c
            for c in et.categories_fichiers("wec", self.racine)
        }
        # Un dossier de rapports vide n'est rien à effacer.
        self.assertEqual(set(categories), {"install", "config"})
        with open(os.path.join(prive, "reports", "a.json"), "w") as f:
            f.write("x")
        categories = {
            c["categorie"]: c
            for c in et.categories_fichiers("wec", self.racine)
        }
        self.assertEqual(categories["rapports"]["taille"], 1)
        self.assertEqual(categories["install"]["taille"], 2)
        self.assertTrue(et.effacer(categories["install"]["chemins"][0]))
        self.assertFalse(os.path.exists(os.path.join(prive, "npm")))


class TestEtat(AvecRacine):
    def test_aller_retour_du_mode(self):
        self.assertIsNone(et.mode_retenu("testssl", self.racine))
        et.retenir("testssl", self.racine, mode="container")
        et.retenir("wec", self.racine, mode="npm", node="mise")
        self.assertEqual(et.mode_retenu("testssl", self.racine), "container")
        self.assertEqual(et.lu("wec", "node", self.racine), "mise")
        et.retenir("wec", self.racine, mode=None, node=None)
        self.assertIsNone(et.mode_retenu("wec", self.racine))
        self.assertEqual(et.mode_retenu("testssl", self.racine), "container")

    def test_un_mode_inconnu_est_refuse(self):
        with self.assertRaises(ValueError):
            et.retenir("testssl", self.racine, mode="npm")

    def test_un_fichier_abime_vaut_vide(self):
        chemin = et.chemin_etat(self.racine)
        et.creer_dossier_prive(os.path.dirname(chemin))
        with open(chemin, "w") as fichier:
            fichier.write("[1, 2")
        self.assertEqual(et.lire_etat(self.racine), {})
        with open(chemin, "w") as fichier:
            fichier.write('{"testssl": {"mode": "inconnu"}}')
        self.assertIsNone(et.mode_retenu("testssl", self.racine))


class TestCommandes(unittest.TestCase):
    PODMAN = {
        "moteur": "podman",
        "sans_sudo": True,
        "rootless": True,
        "compose": ["podman", "compose"],
        "docker_host": None,
    }
    DOCKER_ROOT = {
        "moteur": "docker",
        "sans_sudo": False,
        "rootless": False,
        "compose": ["docker", "compose"],
        "docker_host": None,
    }

    def test_compose_nomme_son_projet_et_son_fichier(self):
        cmd = et.commande_compose(
            self.PODMAN, "web_check", ["up", "-d"], environ={}
        )
        self.assertEqual(cmd[:2], ["podman", "compose"])
        i = cmd.index("-p")
        self.assertEqual(cmd[i + 1], "erplibre_web_check")
        self.assertEqual(
            cmd[cmd.index("-f") + 1], et.chemin_compose("web_check")
        )
        self.assertEqual(cmd[-2:], ["up", "-d"])

    def test_podman_compose_direct_n_exige_pas_de_socket(self):
        fiche = dict(self.PODMAN, compose=["podman-compose"])
        self.assertIsNone(et.socket_requise(fiche, "linux"))
        self.assertEqual(
            et.commande_compose(fiche, "wec", [], environ={})[0],
            "podman-compose",
        )

    def test_la_socket_n_est_exigee_que_sous_linux_sans_sudo(self):
        def lanceur(cmd, timeout=10):
            return 0, "/run/user/4242/podman/podman.sock\n"

        self.assertEqual(
            et.socket_requise(self.PODMAN, "linux", lanceur=lanceur),
            "/run/user/4242/podman/podman.sock",
        )
        self.assertIsNone(
            et.socket_requise(self.PODMAN, "darwin", lanceur=lanceur)
        )
        par_sudo = dict(self.PODMAN, sans_sudo=False)
        self.assertIsNone(et.socket_requise(par_sudo, "linux", lanceur))

    def test_un_fichier_de_socket_orphelin_ne_repond_pas(self):
        """Le fichier d'une socket dont le service s'est arrêté reste sur
        le disque : seule une connexion acceptée prouve le service."""
        with tempfile.TemporaryDirectory() as dossier:
            chemin = os.path.join(dossier, "api.sock")
            self.assertFalse(et.socket_repond(chemin))
            serveur = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
            serveur.bind(chemin)
            serveur.listen(1)
            try:
                self.assertTrue(et.socket_repond(chemin))
            finally:
                serveur.close()
            self.assertTrue(os.path.exists(chemin))
            self.assertFalse(et.socket_repond(chemin))

    def test_podman_retire_un_docker_host_herite(self):
        """« podman compose » pose lui-même la socket de sa connexion ; un
        DOCKER_HOST hérité l'enverrait vers un démon Docker."""
        cmd = et.commande_compose(
            self.PODMAN, "wec", ["ps"], environ={"DOCKER_HOST": "unix:///d"}
        )
        self.assertEqual(cmd[:4], ["env", "-u", "DOCKER_HOST", "podman"])

    def test_docker_par_sudo(self):
        cmd = et.commande_compose(
            self.DOCKER_ROOT, "asqatasun", ["ps"], environ={}
        )
        self.assertEqual(cmd[:3], ["sudo", "docker", "compose"])
        fiche = dict(self.DOCKER_ROOT, sans_sudo=True, docker_host="unix:///x")
        cmd = et.commande_compose(fiche, "asqatasun", ["ps"], environ={})
        self.assertEqual(cmd[:2], ["env", "DOCKER_HOST=unix:///x"])

    def test_un_moteur_joint_par_sudo_compose_quand_meme(self):
        fiche = dict(self.DOCKER_ROOT, compose=None)
        cmd = et.commande_compose(fiche, "web_check", ["ps"], environ={})
        self.assertEqual(cmd[:3], ["sudo", "docker", "compose"])

    def test_l_environnement_ne_passe_pas_devant_le_env(self):
        """Un jeton ou un port exporté dans le shell passerait devant le
        .env : compose préfère l'environnement."""
        environ = {
            "GITHUB_TOKEN": "jeton-invente",
            "WEB_CHECK_PORT": "9999",
            "PATH": "/usr/bin",
        }
        cmd = et.commande_compose(
            self.DOCKER_ROOT, "web_check", ["config"], environ=environ
        )
        self.assertEqual(
            cmd[:6],
            ["sudo", "env", "-u", "GITHUB_TOKEN", "-u", "WEB_CHECK_PORT"],
        )
        self.assertNotIn("PATH", cmd)
        self.assertIn("API_BLOCKED_HOSTS", et.variables_compose("web_check"))

    def test_les_fichiers_ecrits_reviennent_a_l_appelant(self):
        self.assertEqual(
            et.options_utilisateur(self.PODMAN), ["--userns=keep-id"]
        )
        rootless = dict(self.DOCKER_ROOT, sans_sudo=True, rootless=True)
        self.assertEqual(et.options_utilisateur(rootless), ["--user", "0:0"])
        # Joint par la socket de session : un démon sans privilège, même
        # quand « info » n'a pas su le dire.
        session = dict(
            self.DOCKER_ROOT,
            sans_sudo=True,
            rootless=None,
            docker_host="unix:///x/docker.sock",
        )
        self.assertEqual(et.options_utilisateur(session), ["--user", "0:0"])
        self.assertTrue(et.conteneur_en_root(session))
        self.assertFalse(et.conteneur_en_root(self.PODMAN))
        self.assertEqual(
            et.options_utilisateur(self.DOCKER_ROOT),
            ["--user", f"{os.getuid()}:{os.getgid()}"],
        )

    def test_conteneur_cli(self):
        cmd = et.commande_conteneur(
            self.DOCKER_ROOT,
            et.IMAGE_TESTSSL,
            ["--version"],
            montages=[("/hote/rapports", "/reports")],
        )
        self.assertEqual(cmd[:4], ["sudo", "docker", "run", "--rm"])
        self.assertIn("/hote/rapports:/reports:z", cmd)
        self.assertIn("HOME=/tmp", cmd)
        self.assertEqual(cmd[-2:], [et.IMAGE_TESTSSL, "--version"])
        # Sous keep-id aussi : le HOME de l'image n'appartient au compte de
        # l'hôte que si leurs uid coïncident.
        cmd = et.commande_conteneur(self.PODMAN, et.IMAGE_WEC, ["collect"])
        self.assertIn("HOME=/tmp", cmd)
        cmd = et.commande_conteneur(
            self.PODMAN,
            et.IMAGE_WEC,
            ["collect"],
            environnement={"HOME": "/h"},
        )
        self.assertIn("HOME=/h", cmd)
        self.assertNotIn("HOME=/tmp", cmd)

    def test_arguments_testssl(self):
        args = et.arguments_testssl(
            "example.com:443", "a.json", "a.html", "HIGH"
        )
        self.assertEqual(args[-1], "example.com:443")
        self.assertIn("--jsonfile-pretty", args)
        self.assertIn("--htmlfile", args)
        self.assertEqual(args[args.index("--severity") + 1], "HIGH")
        with self.assertRaises(ValueError):
            et.arguments_testssl("example.com:443", "a", "b", "; rm")

    def test_un_port_privilegie_depend_du_moteur(self):
        self.assertTrue(et.publie_en_root(self.DOCKER_ROOT))
        groupe = dict(self.DOCKER_ROOT, sans_sudo=True)
        self.assertTrue(et.publie_en_root(groupe))
        self.assertFalse(et.publie_en_root(dict(groupe, rootless=True)))
        self.assertFalse(et.publie_en_root(self.PODMAN))
        self.assertTrue(et.publie_en_root(dict(self.PODMAN, sans_sudo=False)))
        self.assertFalse(et.publie_en_root(None))

    def test_les_hotes_ajoutes_a_la_main_restent(self):
        fusion = et.fusionner_hotes("intranet.invalid, 10.0.0.0/8")
        self.assertTrue(fusion.startswith("intranet.invalid,10.0.0.0/8,"))
        self.assertEqual(fusion.count("10.0.0.0/8"), 1)
        self.assertEqual(et.fusionner_hotes(None), et.HOTES_PRIVES)
        self.assertEqual(et.fusionner_hotes(et.HOTES_PRIVES), et.HOTES_PRIVES)

    def test_sudo_silencieux_ne_demande_rien(self):
        vu = []
        with mock.patch.object(
            et.container_runtime,
            "lancer",
            lambda cmd, timeout=10: vu.append(cmd) or (0, ""),
        ):
            et.lancer_silencieux(["sudo", "docker", "info"])
            et.lancer_silencieux(["docker", "info"])
        self.assertEqual(
            vu, [["sudo", "-n", "docker", "info"], ["docker", "info"]]
        )

    def test_arguments_collecte(self):
        self.assertEqual(
            et.arguments_collecte("https://example.com", "/output"),
            ["collect", "-q", "-o", "/output", "https://example.com"],
        )
        args = et.arguments_collecte("https://example.com", "/o", 5, -1)
        self.assertEqual(
            args[4:], ["--max", "5", "--depth", "-1", "https://example.com"]
        )
        # D'un seul tenant : séparé, « --no-sandbox » serait lu comme la
        # négation d'une option « sandbox » et Chrome ne le recevrait pas.
        args = et.arguments_collecte(
            "https://example.com", "/o", sans_bac_a_sable=True
        )
        self.assertIn("--browser-options=--no-sandbox", args)
        self.assertNotIn("--no-sandbox", args)

    def test_le_collecteur_npm_ne_telecharge_aucun_navigateur(self):
        """npm s'installe sans navigateur, et le collecteur reçoit le
        Chromium de la distribution par PUPPETEER_EXECUTABLE_PATH."""
        installation = et.environnement_npm()
        self.assertEqual(installation["PUPPETEER_SKIP_DOWNLOAD"], "true")
        self.assertNotIn("PUPPETEER_EXECUTABLE_PATH", installation)
        self.assertNotIn("PUPPETEER_CACHE_DIR", installation)
        lancement = et.environnement_npm("/usr/bin/chromium")
        self.assertEqual(
            lancement["PUPPETEER_EXECUTABLE_PATH"], "/usr/bin/chromium"
        )
        self.assertEqual(lancement["PUPPETEER_SKIP_DOWNLOAD"], "true")
        commande = et.commande_installation_npm("systeme")
        self.assertNotIn("browsers", commande)


class TestVersions(unittest.TestCase):
    def test_version_de_testssl(self):
        for sortie, attendu, suffisante in (
            (
                "    testssl.sh version 3.2.5 from https://testssl.sh/",
                "3.2.5",
                True,
            ),
            (
                "testssl.sh       3.0.8 from https://testssl.sh/",
                "3.0.8",
                False,
            ),
            (
                "testssl.sh       3.2rc3 from https://testssl.sh/dev/",
                "3.2rc3",
                False,
            ),
            ("testssl.sh version 3.3dev from", "3.3dev", False),
            ("rien", None, False),
            (
                "\x1b[1mtestssl.sh\x1b[m version \x1b[1m3.2.5\x1b[m from",
                "3.2.5",
                True,
            ),
        ):
            version = et.lire_version_testssl(sortie)
            self.assertEqual(version, attendu, sortie)
            self.assertEqual(
                et.version_suffisante(version), suffisante, sortie
            )

    def test_version_de_node(self):
        self.assertEqual(et.lire_version_node("v26.13.1\n"), (26, 13, 1))
        self.assertIsNone(et.lire_version_node("node"))
        self.assertLess((24, 22, 0), et.NODE_MINIMUM)
        self.assertEqual(et.prefixe_node("systeme"), [])
        self.assertEqual(
            et.prefixe_node("mise")[1:], ["exec", "node@24", "--"]
        )


class TestAsqatasun(unittest.TestCase):
    def test_la_requete_du_mot_de_passe_refuse_toute_ponctuation(self):
        self.assertIn(
            "MD5('Abc123def')", et.sql_mot_de_passe_admin("Abc123def")
        )
        for mauvais in ("court", "a'); DROP TABLE USERS; --", "", None):
            with self.assertRaises(ValueError):
                et.sql_mot_de_passe_admin(mauvais)

    def test_corps_audit(self):
        corps = et.corps_audit("https://example.com/")
        self.assertEqual(corps["urls"], ["https://example.com/"])
        self.assertEqual(
            (corps["referential"], corps["level"]), ("RGAA_4_1_2", "AA")
        )
        with self.assertRaises(ValueError):
            et.corps_audit("https://example.com/", referentiel="RGAA_4_1")

    def test_mot_de_passe(self):
        secret = et.mot_de_passe(40)
        self.assertEqual(len(secret), 40)
        self.assertTrue(secret.isascii() and secret.isalnum())
        et.sql_mot_de_passe_admin(et.mot_de_passe(24))

    def test_mot_de_passe_hexadecimal(self):
        secret = et.mot_de_passe(64, "hex")
        self.assertRegex(secret, r"^[0-9a-f]{64}$")
        with self.assertRaises(KeyError):
            et.mot_de_passe(16, "base64")


class TestGabarits(unittest.TestCase):
    """Les gabarits versionnés : variables présentes, aucun secret."""

    SERVICES = ("web_check", "asqatasun", "wec")

    def test_chaque_service_a_son_gabarit(self):
        for cle in self.SERVICES:
            self.assertTrue(os.path.isfile(et.chemin_gabarit(cle)), cle)
        # Les services aux menus sur mesure ; les gabarits des autres fiches
        # sont contrôlés par test_external_tools_specs.
        self.assertLessEqual(
            set(self.SERVICES),
            {c for c, o in et.OUTILS.items() if o["projet"]},
        )

    def test_interface_et_ports_sont_des_variables(self):
        for cle in self.SERVICES:
            outil = et.OUTILS[cle]
            with open(et.chemin_gabarit(cle), encoding="utf-8") as fichier:
                texte = fichier.read()
            self.assertIn("${" + outil["bind"], texte, cle)
            for variable, _ in outil["ports"]:
                self.assertIn("${" + variable, texte, cle)
            for image in outil["images"]:
                self.assertIn(f"image: {image}", texte, cle)

    def test_aucun_secret_dans_le_gabarit(self):
        with open(et.chemin_gabarit("asqatasun"), encoding="utf-8") as fichier:
            texte = fichier.read()
        for ligne in texte.splitlines():
            if "PASSWORD:" in ligne and "RANDOM_ROOT" not in ligne:
                self.assertIn("${ASQATASUN_DB_PASSWORD", ligne)
        # L'Actuator reste sur le réseau compose.
        self.assertNotIn(':8090"', texte)

    def test_le_dossier_prive_est_ignore_par_git(self):
        if not shutil.which("git"):
            self.skipTest("git absent")
        for chemin in (
            "private/external_tools/web_check/.env",
            "private/external_tools/state.json",
        ):
            code = subprocess.run(
                ["git", "check-ignore", "-q", chemin],
                cwd=RACINE_DEPOT,
                check=False,
            ).returncode
            self.assertEqual(code, 0, chemin)

    @staticmethod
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

    def test_compose_config_lit_chaque_gabarit(self):
        cmd = self._compose()
        if cmd is None:
            self.skipTest("no compose command answers here")
        env = {k: v for k, v in os.environ.items() if k != "DOCKER_HOST"}
        for cle in self.SERVICES:
            outil = et.OUTILS[cle]
            with tempfile.TemporaryDirectory() as dossier:
                shutil.copyfile(
                    et.chemin_gabarit(cle), os.path.join(dossier, et.GABARIT)
                )
                valeurs = {outil["bind"]: "127.0.0.1"}
                for rang, (variable, _) in enumerate(outil["ports"]):
                    valeurs[variable] = str(40000 + rang)
                if cle == "asqatasun":
                    valeurs["ASQATASUN_DB_PASSWORD"] = et.mot_de_passe()
                et.ecrire_env(os.path.join(dossier, et.ENV), valeurs)
                fin = subprocess.run(
                    cmd
                    + [
                        "-p",
                        "test_" + cle,
                        "-f",
                        os.path.join(dossier, et.GABARIT),
                    ]
                    + ["config"],
                    capture_output=True,
                    text=True,
                    timeout=120,
                    env=env,
                    check=False,
                )
                self.assertEqual(fin.returncode, 0, f"{cle}: {fin.stderr}")
                self.assertIn("127.0.0.1", fin.stdout, cle)
                self.assertIn("40000", fin.stdout, cle)

    def test_le_env_seul_decide_malgre_l_environnement(self):
        """La commande rendue par commande_compose, lancée dans un
        environnement qui exporte un jeton et un port : le rendu suit le
        .env."""
        cmd = self._compose()
        if cmd is None:
            self.skipTest("no compose command answers here")
        fiche = {
            "moteur": cmd[0],
            "sans_sudo": True,
            "compose": cmd,
            "docker_host": None,
        }
        pollue = {k: v for k, v in os.environ.items() if k != "DOCKER_HOST"}
        pollue.update({"GITHUB_TOKEN": "jeton-invente", "WEB_CHECK_PORT": "9"})
        with tempfile.TemporaryDirectory() as racine:
            et.creer_dossier_prive(et.chemin_prive("web_check", racine))
            shutil.copyfile(
                et.chemin_gabarit("web_check"),
                et.chemin_compose("web_check", racine),
            )
            et.ecrire_env(
                et.chemin_env("web_check", racine),
                {"WEB_CHECK_BIND": "127.0.0.1", "WEB_CHECK_PORT": "40000"},
            )
            commande = et.commande_compose(
                fiche, "web_check", ["config"], racine, environ=pollue
            )
            fin = subprocess.run(
                commande,
                capture_output=True,
                text=True,
                timeout=120,
                env=pollue,
                check=False,
            )
        self.assertEqual(fin.returncode, 0, fin.stderr)
        self.assertNotIn("jeton-invente", fin.stdout)
        self.assertIn("40000", fin.stdout)
        self.assertNotIn('published: "9"', fin.stdout)


class TestEffacement(unittest.TestCase):
    """Le formulaire d'effacement : les rapports ne sont jamais pré-cochés."""

    def _elements(self, coches=True, deploye=False):
        from script.todo import external_tools_menu as menu
        from script.todo.todo import TODO

        todo = TODO.__new__(TODO)
        groupes = [
            {"categorie": "config", "chemins": ["/x/.env"], "taille": 10},
            {"categorie": "rapports", "chemins": ["/x/reports"], "taille": 99},
        ]
        with (
            mock.patch.object(
                menu.et, "categories_fichiers", return_value=groupes
            ),
            mock.patch.object(menu.et, "deploye", return_value=deploye),
        ):
            return todo, todo._ext_elements(["web_check"], {}, coches)

    def test_les_rapports_ne_sont_jamais_coches(self):
        _, elements = self._elements()
        self.assertEqual(
            {e["categorie"]: e["coche"] for e in elements},
            {"config": True, "rapports": False},
        )
        _, elements = self._elements(coches=False)
        self.assertFalse(any(e["coche"] for e in elements))

    def test_sans_moteur_la_configuration_deployee_n_est_pas_cochee(self):
        """Aucun moteur ne répond : les conteneurs ne se vérifient pas, et
        effacer leur configuration les laisserait hors d'atteinte."""
        _, elements = self._elements(deploye=True)
        self.assertFalse(any(e["coche"] for e in elements))

    def test_sans_moteur_la_configuration_deployee_se_confirme(self):
        from script.todo import external_tools_menu as menu
        from script.todo.todo import TODO

        todo = TODO.__new__(TODO)
        config = {"cle": "web_check", "categorie": "config", "fiche": None}
        with (
            mock.patch.object(menu.et, "deploye", return_value=True),
            mock.patch.object(TODO, "_ext_oui", return_value=False) as oui,
        ):
            gardes = todo._ext_gardes([config], {"web_check": []})
        self.assertEqual(gardes, [])
        oui.assert_called_once()

    def test_annuler_le_formulaire_annule_la_purge(self):
        from script.todo.todo import TODO

        todo = TODO.__new__(TODO)
        element = {"cle": "testssl", "categorie": "rapports", "coche": False}
        with (
            mock.patch.object(TODO, "_ext_cocher", return_value=None),
            mock.patch.object(TODO, "_ext_purger") as purger,
        ):
            todo._ext_effacer("titre", ["testssl"], [element], {})
        purger.assert_not_called()

    def test_le_libelle_dit_la_taille_et_la_categorie(self):
        todo, elements = self._elements()
        libelle = todo._ext_libelle_element(elements[0])
        self.assertIn("web-check", libelle)
        self.assertIn(".env", libelle)
        self.assertNotIn("/x/", libelle)

    def test_le_formulaire_rend_les_cases_cochees(self):
        from script.todo import external_tools_menu as menu

        app = menu.formulaire("titre", ["a", "b", "c"], [True, False, False])
        if app is None:
            self.skipTest("Textual absent")
        vu = {}

        async def scenario():
            from textual.widgets import SelectionList

            async with app.run_test(size=(120, 20)) as pilote:
                await pilote.pause()
                liste = app.query_one(SelectionList)
                vu["avant"] = list(liste.selected)
                liste.select(2)
                await pilote.click("#effacer")
                await pilote.pause()
            vu["rendu"] = app.return_value

        asyncio.run(scenario())
        self.assertEqual(vu["avant"], [0])
        self.assertEqual(vu["rendu"], [0, 2])


class TestArbreDesMenus(unittest.TestCase):
    """Le menu commun des services s'ouvre par une méthode par outil :
    l'arbre de la télémétrie lit ses entrées à travers elle."""

    def test_les_entrees_du_menu_commun_portent_leur_outil(self):
        from script.todo import todo_telemetry

        arbre = todo_telemetry.build_code_tree()
        self.assertIsNotNone(arbre)

        def trouver(noeud, libelle):
            if noeud["label"] == libelle:
                return noeud
            for enfant in noeud["children"]:
                trouve = trouver(enfant, libelle)
                if trouve:
                    return trouve
            return None

        outils = trouver(arbre, "External tools")
        web_check = trouver(outils, "web-check")
        self.assertTrue(web_check["children"])
        self.assertTrue(all(not c["is_menu"] for c in web_check["children"]))
        self.assertTrue(
            all(
                c["kwargs"] == {"cle": "web_check"}
                for c in web_check["children"]
            )
        )
        nettoyer = [c for c in outils["children"] if not c["is_menu"]]
        self.assertEqual([c["method"] for c in nettoyer], ["_ext_nettoyer"])


if __name__ == "__main__":
    unittest.main()


class TestNoyauSansVeth(unittest.TestCase):
    """Un noyau qui ne charge plus veth se dit AVANT pull et up, et
    l'indice du redémarrage ne suit que l'échec de la paire veth."""

    def setUp(self):
        self.dossier = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.dossier)
        self.modules = os.path.join(self.dossier, "modules")
        self.sys_module = os.path.join(self.dossier, "sys_module")
        os.makedirs(self.modules)
        os.makedirs(self.sys_module)

    def _impossible(self):
        return et.reseau_pont_impossible(
            release="9.9.9-essai",
            modules=self.modules,
            sys_module=self.sys_module,
        )

    def test_un_arbre_de_modules_present_suffit(self):
        os.makedirs(os.path.join(self.modules, "9.9.9-essai"))
        self.assertFalse(self._impossible())

    def test_sans_arbre_un_veth_deja_charge_suffit(self):
        os.makedirs(os.path.join(self.sys_module, "veth"))
        self.assertFalse(self._impossible())

    def test_sans_arbre_ni_veth_le_reseau_est_impossible(self):
        self.assertTrue(self._impossible())

    def test_l_echec_veth_se_reconnait_sous_les_deux_moteurs(self):
        podman = (
            "Error response from daemon: netavark (exit code 1): create"
            " veth pair: Netlink error: Operation not supported (os error 95)\n"
        )
        docker = (
            "failed to add the host (veth1a2b3c) <=> sandbox (veth4d5e6f)"
            " pair interfaces: operation not supported\n"
        )
        self.assertTrue(et.echec_veth(["ok\n", podman]))
        self.assertTrue(et.echec_veth([docker]))

    def test_une_autre_cause_n_est_pas_un_echec_veth(self):
        self.assertFalse(
            et.echec_veth(
                [
                    'Container x not started: condition "service_healthy"'
                    ' of service "db" not reached\n',
                    "Bind for 127.0.0.1:3000 failed: port is already"
                    " allocated\n",
                ]
            )
        )
        self.assertFalse(et.echec_veth([]))

    def _todo(self):
        from script.todo.todo import TODO

        return TODO, TODO.__new__(TODO)

    def test_l_indice_du_redemarrage_suit_seulement_l_echec_veth(self):
        from script.todo import external_tools_menu as menu

        TODO, todo = self._todo()
        indice = menu.t(
            "The running kernel lost its module tree: reboot to load any"
            " module, the compose network needs one."
        )
        with (
            mock.patch.object(
                menu.container_runtime, "noyau_sans_modules", return_value=True
            ),
            mock.patch("builtins.print") as imprime,
        ):
            todo._ext_echec_demarrage(["unhealthy dependency\n"])
            autre = " ".join(
                str(a) for c in imprime.call_args_list for a in c[0]
            )
            imprime.reset_mock()
            todo._ext_echec_demarrage(["create veth pair: failed\n"])
            veth = " ".join(
                str(a) for c in imprime.call_args_list for a in c[0]
            )
        self.assertNotIn(indice, autre)
        self.assertIn(indice, veth)

    def test_demarrer_s_arrete_avant_up_quand_l_operateur_refuse(self):
        from script.todo import external_tools_menu as menu

        TODO, todo = self._todo()
        with (
            mock.patch.object(menu.et, "deploye", return_value=True),
            mock.patch.object(
                TODO, "_ext_fiche_compose", return_value={"moteur": "podman"}
            ),
            mock.patch.object(
                menu.et, "reseau_pont_impossible", return_value=True
            ),
            mock.patch.object(TODO, "_ext_oui", return_value=False),
            mock.patch.object(TODO, "_ext_compose") as compose,
            mock.patch("builtins.print"),
        ):
            self.assertFalse(todo._ext_demarrer("web_check"))
        compose.assert_not_called()

    def test_deployer_s_arrete_avant_les_questions_quand_l_operateur_refuse(
        self,
    ):
        from script.todo import external_tools_menu as menu

        TODO, todo = self._todo()
        with (
            mock.patch.object(menu.et, "deploye", return_value=False),
            mock.patch.object(
                TODO, "_ext_fiche_compose", return_value={"moteur": "podman"}
            ),
            mock.patch.object(
                menu.et, "reseau_pont_impossible", return_value=True
            ),
            mock.patch.object(TODO, "_ext_oui", return_value=False),
            mock.patch.object(TODO, "_ext_demander_interface") as interface,
            mock.patch.object(TODO, "_ext_compose") as compose,
            mock.patch("builtins.print"),
        ):
            self.assertFalse(todo._ext_deployer("web_check"))
        interface.assert_not_called()
        compose.assert_not_called()


class TestInstallationTestssl(unittest.TestCase):
    """Le mode n'est retenu que s'il peut analyser, et un échec du
    gestionnaire de paquets se dit avec sa cause probable."""

    def _todo(self):
        from script.todo.todo import TODO

        todo = TODO.__new__(TODO)
        todo.execute = mock.Mock()
        return todo, TODO

    def test_sources_sans_outil_dns_ne_sont_pas_retenues(self):
        from script.todo import external_tools_menu as menu

        todo, TODO = self._todo()
        with (
            mock.patch.object(menu.shutil, "which", return_value="/bin/git"),
            mock.patch.object(menu.os.path, "isdir", return_value=True),
            mock.patch.object(TODO, "_ext_lancer", return_value=0),
            mock.patch.object(
                menu.et, "binaire_testssl_sources", return_value="/s/t.sh"
            ),
            mock.patch.object(menu.et, "version_testssl", return_value="3.2"),
            mock.patch.object(TODO, "_ext_testssl_dns", return_value=False),
        ):
            self.assertFalse(todo._ext_testssl_sources())

    def test_sources_avec_outil_dns_sont_retenues(self):
        from script.todo import external_tools_menu as menu

        todo, TODO = self._todo()
        with (
            mock.patch.object(menu.shutil, "which", return_value="/bin/git"),
            mock.patch.object(menu.os.path, "isdir", return_value=True),
            mock.patch.object(TODO, "_ext_lancer", return_value=0),
            mock.patch.object(
                menu.et, "binaire_testssl_sources", return_value="/s/t.sh"
            ),
            mock.patch.object(menu.et, "version_testssl", return_value="3.2"),
            mock.patch.object(TODO, "_ext_testssl_dns", return_value=True),
        ):
            self.assertTrue(todo._ext_testssl_sources())

    def test_l_etat_des_sources_dit_l_outil_dns_manquant(self):
        from script.todo import external_tools_menu as menu

        todo, _ = self._todo()
        with (
            mock.patch.object(
                menu.et, "binaire_testssl_systeme", return_value=None
            ),
            mock.patch.object(
                menu.et, "binaire_testssl_sources", return_value="/s/t.sh"
            ),
            mock.patch.object(menu.et, "version_testssl", return_value="3.2"),
            mock.patch.object(menu.et, "outil_dns", return_value=None),
        ):
            ok, detail = todo._ext_testssl_etats(None)["source"]
        self.assertFalse(ok)
        self.assertIn("dig", detail)

    def test_un_echec_pacman_dit_sa_cause_et_rend_faux(self):
        from script.todo import external_tools_menu as menu

        todo, _ = self._todo()
        with (
            mock.patch.object(menu.sys, "platform", "linux"),
            mock.patch.object(
                menu.et, "binaire_testssl_systeme", return_value=None
            ),
            mock.patch.object(
                menu.todo_install, "family", return_value="pacman"
            ),
            mock.patch.object(
                menu.todo_install, "ask_and_install", return_value=1
            ),
            mock.patch("builtins.print") as imprime,
        ):
            self.assertFalse(todo._ext_testssl_paquet())
        texte = " ".join(str(a) for c in imprime.call_args_list for a in c[0])
        self.assertIn("404", texte)
        self.assertIn("(code 1)", texte)


class TestInstallationWecNpm(AvecRacine):
    """L'installation npm du collecteur ne garde aucun navigateur
    téléchargé : le cache de Puppeteer s'efface avant npm install."""

    def test_le_cache_du_navigateur_telecharge_s_efface(self):
        from script.todo import external_tools_menu as menu
        from script.todo.todo import TODO

        todo = TODO.__new__(TODO)
        todo.execute = mock.Mock()
        npm = et.dossier_npm(self.racine)
        cache = et.cache_navigateur_npm(self.racine)
        os.makedirs(os.path.join(cache, "chrome", "linux-1"))
        self.assertEqual(os.path.dirname(cache), npm)
        with (
            mock.patch.object(
                menu.et, "version_node", return_value=(26, 0, 0)
            ),
            mock.patch.object(menu.shutil, "which", return_value="/bin/npm"),
            mock.patch.object(menu.et, "dossier_npm", return_value=npm),
            mock.patch.object(
                menu.et, "cache_navigateur_npm", return_value=cache
            ),
            mock.patch.object(TODO, "_ext_lancer", return_value=1) as lancer,
            mock.patch("sys.stdout", new_callable=io.StringIO) as ecran,
        ):
            self.assertFalse(todo._ext_wec_npm())
        self.assertFalse(os.path.lexists(cache))
        self.assertIn(cache, ecran.getvalue())
        env = lancer.call_args.kwargs["env"]
        self.assertEqual(env["PUPPETEER_SKIP_DOWNLOAD"], "true")
