#!/usr/bin/env python3
# © 2026 TechnoLibre (http://www.technolibre.ca)
# License AGPL-3.0 or later (http://www.gnu.org/licenses/agpl)
"""L'installateur du géocodeur : ce qu'il refuse et ce qu'il écrit.

Le script entier exige root, télécharge des gigaoctets et lance Docker : on
en extrait les décisions, des fonctions shell qui ne dépendent que de leur
environnement, et on les joue dans un bac à sable. Rien n'est téléchargé ni
installé ici.
"""

import fcntl
import hashlib
import os
import re
import shutil
import subprocess
import sys
import tempfile
import unittest

RACINE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SCRIPT = os.path.join(RACINE, "script/install/install_geocoder.sh")

ENTETE = 'set -e\nlog() { echo "$*"; }\ndie() { echo "ERREUR: $*" >&2; exit 1; }\n'


def extraire_fonction(nom):
    """Rend la fonction shell demandée, seule, exécutable dans un bac à sable."""
    with open(SCRIPT, encoding="utf-8") as flux:
        texte = flux.read()
    debut = texte.index("\n%s() {" % nom) + 1
    fin = texte.index("\n}\n", debut) + 3
    return texte[debut:fin]


def jouer(fonctions, appel, environnement=None):
    """Joue `appel` après avoir défini `fonctions`, sous l'env donné.

    Les variables GEO_, MAP_ et OSRM_ héritées sont retirées : seules celles
    que le test passe comptent.
    """
    enveloppe = ENTETE + "".join(extraire_fonction(f) for f in fonctions) + appel
    env = dict(os.environ)
    for cle in list(env):
        if cle.startswith(("GEO_", "MAP_", "OSRM_")):
            del env[cle]
    env.update(environnement or {})
    return subprocess.run(
        ["bash", "-c", enveloppe],
        capture_output=True,
        text=True,
        env=env,
        timeout=30,
    )


class TestValidateInputs(unittest.TestCase):
    FONCTIONS = ["map_server_port", "normalize_networks", "resolve_pbf"]

    def setUp(self):
        self._dossier = tempfile.TemporaryDirectory()
        self.dossier = self._dossier.name
        self.cert = os.path.join(self.dossier, "geo.crt")
        self.cle = os.path.join(self.dossier, "geo.key")
        for chemin in (self.cert, self.cle):
            with open(chemin, "w") as flux:
                flux.write("factice\n")
        self.conf_carte = os.path.join(self.dossier, "erplibre-map.conf")
        self._ecrire_conf_carte("listen 8443 ssl;")
        self.racine_carte = os.path.join(self.dossier, "carte")
        self.extrait_carte = os.path.join(self.racine_carte, "region", "region.osm.pbf")
        os.makedirs(os.path.dirname(self.extrait_carte))
        with open(self.extrait_carte, "wb") as flux:
            flux.write(b"extrait factice")
        self.racine_geo = os.path.join(self.dossier, "geocodeur")

    def tearDown(self):
        self._dossier.cleanup()

    def _ecrire_conf_carte(self, ecoute):
        with open(self.conf_carte, "w") as flux:
            flux.write(
                "server {\n    %s\n    server_name cartes.example.org;\n" % ecoute
            )
            flux.write("    ssl_certificate /etc/ssl/cartes.crt;\n}\n")

    def _valide(self, **changements):
        env = {
            "GEO_PBF_URL": "https://download.example.org/region-latest.osm.pbf",
            "GEO_NAME": "region",
            "GEO_BASE_URL": "https://geo.example.org:8444",
            "GEO_PORT": "8444",
            "GEO_CERT_FILE": self.cert,
            "GEO_KEY_FILE": self.cle,
            "GEO_BEHIND_PROXY": "0",
            "GEO_PROXY_FROM": "127.0.0.1",
            "GEO_ACCESS": "open",
            "GEO_SECRET": "",
            "GEO_ALLOW": "",
            "MAP_NGINX_CONF": self.conf_carte,
            "MAP_DATA_ROOT": self.racine_carte,
            "GEO_DATA_ROOT": self.racine_geo,
        }
        env.update(changements)
        appel = (
            "validate_inputs\n"
            'echo "allow=${GEO_ALLOW}"\n'
            'echo "proxy=${GEO_PROXY_FROM}"\n'
        )
        return jouer(self.FONCTIONS + ["validate_inputs"], appel, env)

    def test_un_jeu_valide_passe(self):
        fait = self._valide()
        self.assertEqual(fait.returncode, 0, fait.stderr)

    def test_derriere_un_proxy_sans_certificat_passe(self):
        fait = self._valide(
            GEO_CERT_FILE="",
            GEO_KEY_FILE="",
            GEO_BEHIND_PROXY="1",
            GEO_PROXY_FROM="192.0.2.1,2001:db8::1",
        )
        self.assertEqual(fait.returncode, 0, fait.stderr)
        self.assertIn("proxy=192.0.2.1/32 2001:db8::1/128", fait.stdout)

    def test_sans_extrait_reutilise_celui_de_la_carte(self):
        fait = self._valide(GEO_PBF_URL="")
        self.assertEqual(fait.returncode, 0, fait.stderr)

    def test_sans_url_ni_extrait_de_carte_est_refuse(self):
        os.remove(self.extrait_carte)
        fait = self._valide(GEO_PBF_URL="")
        self.assertNotEqual(fait.returncode, 0)
        self.assertIn("GEO_PBF_URL", fait.stderr)

    def test_un_extrait_de_carte_vide_ne_compte_pas(self):
        open(self.extrait_carte, "w").close()
        fait = self._valide(GEO_PBF_URL="")
        self.assertNotEqual(fait.returncode, 0)
        self.assertIn("GEO_PBF_URL", fait.stderr)

    def test_un_extrait_http_est_refuse(self):
        """Un extrait en clair se remplace en route, et l'import le lit en root."""
        fait = self._valide(GEO_PBF_URL="http://download.example.org/region.osm.pbf")
        self.assertNotEqual(fait.returncode, 0)
        self.assertIn("GEO_PBF_URL", fait.stderr)
        self.assertIn("https://", fait.stderr)

    def test_un_nom_qui_remonte_l_arborescence_est_refuse(self):
        """Le nom entre dans des chemins : « ../x » écrirait hors du dossier."""
        for nom in ("../x", "a/b", "Region", ""):
            fait = self._valide(GEO_NAME=nom)
            self.assertNotEqual(fait.returncode, 0, nom)
            self.assertIn("GEO_NAME", fait.stderr)

    def test_le_port_de_la_carte_est_refuse(self):
        self._ecrire_conf_carte("listen 9443 ssl;")
        fait = self._valide(GEO_PORT="9443")
        self.assertNotEqual(fait.returncode, 0)
        self.assertIn("9443", fait.stderr)
        os.remove(self.conf_carte)
        for port in ("8443", "8088"):
            fait = self._valide(GEO_PORT=port)
            self.assertNotEqual(fait.returncode, 0, port)
            self.assertIn("GEO_PORT", fait.stderr)

    def test_un_port_hors_plage_est_refuse(self):
        for port in ("0", "65536", "08444", "84a", ""):
            fait = self._valide(GEO_PORT=port)
            self.assertNotEqual(fait.returncode, 0, port)
            self.assertIn("GEO_PORT", fait.stderr)

    def test_une_base_qui_injecte_dans_nginx_est_refusee(self):
        for base in (
            "http://geo.example.org",
            "https://geo.example.org/a;b",
            "https://geo.example.org/{x}",
            "https://geo.example.org/a\nb",
            "https://geo.example.org/a'b",
        ):
            fait = self._valide(GEO_BASE_URL=base)
            self.assertNotEqual(fait.returncode, 0, base)
            self.assertIn("GEO_BASE_URL", fait.stderr)

    def test_une_base_a_prefixe_de_chemin_passe(self):
        fait = self._valide(GEO_BASE_URL="https://example.org/geo/")
        self.assertEqual(fait.returncode, 0, fait.stderr)

    def test_ni_certificat_ni_proxy_est_refuse(self):
        fait = self._valide(GEO_CERT_FILE="", GEO_KEY_FILE="")
        self.assertNotEqual(fait.returncode, 0)
        self.assertIn("GEO_BEHIND_PROXY", fait.stderr)

    def test_un_certificat_qui_injecte_dans_nginx_est_refuse(self):
        """Le fichier existe : seul son nom, qui entre dans le site, le refuse."""
        for nom in ("geo;x.crt", "geo x.crt", "geo{x}.crt", "geo$x.crt"):
            chemin = os.path.join(self.dossier, nom)
            with open(chemin, "w") as flux:
                flux.write("factice\n")
            for cle in ("GEO_CERT_FILE", "GEO_KEY_FILE"):
                fait = self._valide(**{cle: chemin})
                self.assertNotEqual(fait.returncode, 0, (cle, nom))
                self.assertIn(cle, fait.stderr, nom)

    def test_un_mode_d_acces_inconnu_est_refuse(self):
        fait = self._valide(GEO_ACCESS="ferme")
        self.assertNotEqual(fait.returncode, 0)
        self.assertIn("GEO_ACCESS", fait.stderr)

    def test_liste_d_adresses_vide_ou_invalide_refusee(self):
        for liste in ("", "example.org", "192.0.2.0/24;deny"):
            fait = self._valide(GEO_ACCESS="allowlist", GEO_ALLOW=liste)
            self.assertNotEqual(fait.returncode, 0, liste)
            self.assertIn("GEO_ALLOW", fait.stderr)

    def test_la_liste_autorisee_est_reecrite_normalisee(self):
        fait = self._valide(
            GEO_ACCESS="allowlist", GEO_ALLOW="192.0.2.0/24, 2001:DB8::1"
        )
        self.assertEqual(fait.returncode, 0, fait.stderr)
        self.assertIn("allow=192.0.2.0/24 2001:db8::1/128", fait.stdout)

    def test_un_secret_mal_forme_est_refuse_sans_etre_repete(self):
        valeur = "court;" + "x" * 40
        fait = self._valide(GEO_ACCESS="secret", GEO_SECRET=valeur)
        self.assertNotEqual(fait.returncode, 0)
        self.assertIn("GEO_SECRET", fait.stderr)
        self.assertNotIn(valeur, fait.stderr + fait.stdout)

    def test_un_secret_bien_forme_passe(self):
        fait = self._valide(GEO_ACCESS="secret", GEO_SECRET="Ab0_-" * 7)
        self.assertEqual(fait.returncode, 0, fait.stderr)

    def test_sans_python_une_liste_ne_se_verifie_pas(self):
        """Sans python3, la liste ne se normalise pas : le script s'arrête."""
        with tempfile.TemporaryDirectory() as outils:
            for outil in ("bash", "sed", "head"):
                os.symlink(shutil.which(outil), os.path.join(outils, outil))
            fait = self._valide(
                GEO_ACCESS="allowlist", GEO_ALLOW="192.0.2.0/24", PATH=outils
            )
        self.assertNotEqual(fait.returncode, 0)
        self.assertIn("python3 est requis", fait.stderr)


class TestMapServerPort(unittest.TestCase):
    def test_premier_listen_de_la_carte(self):
        with tempfile.TemporaryDirectory() as dossier:
            conf = os.path.join(dossier, "erplibre-map.conf")
            with open(conf, "w") as flux:
                flux.write("server {\n    listen 9443 ssl;\n    listen 9444;\n}\n")
            fait = jouer(
                ["map_server_port"], "map_server_port\n", {"MAP_NGINX_CONF": conf}
            )
            self.assertEqual(fait.returncode, 0, fait.stderr)
            self.assertEqual(fait.stdout.strip(), "9443")
            absente = os.path.join(dossier, "absente.conf")
            fait = jouer(
                ["map_server_port"], "map_server_port\n", {"MAP_NGINX_CONF": absente}
            )
            self.assertEqual(fait.returncode, 0, fait.stderr)
            self.assertEqual(fait.stdout, "")


class TestResolvePbf(unittest.TestCase):
    def test_l_url_donne_le_chemin_du_geocodeur(self):
        env = {
            "GEO_PBF_URL": "https://download.example.org/zone.osm.pbf",
            "GEO_NAME": "zone",
            "GEO_DATA_ROOT": "/srv/geo",
            "MAP_DATA_ROOT": "/srv/carte",
        }
        fait = jouer(["resolve_pbf"], "resolve_pbf\n", env)
        self.assertEqual(fait.returncode, 0, fait.stderr)
        self.assertEqual(fait.stdout.strip(), "/srv/geo/zone/zone.osm.pbf")


class TestNormalizeNetworks(unittest.TestCase):
    def _normalise(self, liste):
        return jouer(
            ["normalize_networks"], 'normalize_networks "$LISTE"\n', {"LISTE": liste}
        )

    def test_adresses_et_plages_normalisees(self):
        fait = self._normalise("192.0.2.10 198.51.100.0/24,2001:db8::/32")
        self.assertEqual(fait.returncode, 0, fait.stderr)
        self.assertEqual(
            fait.stdout.strip(), "192.0.2.10/32 198.51.100.0/24 2001:db8::/32"
        )

    def test_l_entree_fautive_est_nommee(self):
        fait = self._normalise("192.0.2.10 example.org")
        self.assertNotEqual(fait.returncode, 0)
        self.assertIn("example.org", fait.stderr)
        self.assertEqual(fait.stdout, "")

    def test_une_liste_vide_est_refusee(self):
        for liste in ("", " , "):
            fait = self._normalise(liste)
            self.assertNotEqual(fait.returncode, 0, repr(liste))

    def test_une_zone_ipv6_est_refusee(self):
        """ipaddress garde la zone telle quelle : elle entrerait dans nginx."""
        fait = self._normalise("2001:db8::1%x;deny")
        self.assertNotEqual(fait.returncode, 0)
        self.assertEqual(fait.stdout, "")

    def test_aucun_joker_n_est_developpe(self):
        with tempfile.TemporaryDirectory() as dossier:
            open(os.path.join(dossier, "192.0.2.1"), "w").close()
            fait = jouer(
                ["normalize_networks"],
                'cd "$DOSSIER"\nnormalize_networks "*"\n',
                {"DOSSIER": dossier},
            )
        self.assertNotEqual(fait.returncode, 0)


class TestCheckSizing(unittest.TestCase):
    MIO, GIO_KO = 1024 * 1024, 1024 * 1024
    ENV = {"GEO_MIN_RAM_KB": "1945600", "GEO_DISK_RATIO": "20"}

    def _dimensionne(self, pbf, memoire_ko, libre_ko):
        appel = "check_sizing %d %d %d\n" % (pbf, memoire_ko, libre_ko)
        return jouer(["check_sizing"], appel, self.ENV)

    def test_les_constantes_du_script(self):
        with open(SCRIPT, encoding="utf-8") as flux:
            texte = flux.read()
        for cle, valeur in self.ENV.items():
            self.assertRegex(texte, r"(?m)^%s=\"?%s\"?$" % (cle, valeur))

    def test_assez_de_memoire_et_de_disque_passe(self):
        fait = self._dimensionne(100 * self.MIO, 2 * self.GIO_KO, 3 * self.GIO_KO)
        self.assertEqual(fait.returncode, 0, fait.stderr)

    def test_un_hote_de_2_go_nominal_passe(self):
        """2 Go annoncés en font un peu moins une fois le noyau servi."""
        fait = self._dimensionne(100 * self.MIO, 1950000, 3 * self.GIO_KO)
        self.assertEqual(fait.returncode, 0, fait.stderr)

    def test_disque_court_est_refuse(self):
        fait = self._dimensionne(
            100 * self.MIO, 2 * self.GIO_KO, int(1.5 * self.GIO_KO)
        )
        self.assertNotEqual(fait.returncode, 0)
        self.assertIn("disque", fait.stderr)
        self.assertIn("2000", fait.stderr)
        self.assertIn("1536", fait.stderr)

    def test_memoire_courte_est_refusee(self):
        fait = self._dimensionne(100 * self.MIO, self.GIO_KO, 3 * self.GIO_KO)
        self.assertNotEqual(fait.returncode, 0)
        self.assertIn("mémoire", fait.stderr)
        self.assertIn("1900", fait.stderr)
        self.assertIn("1024", fait.stderr)

    def test_un_gros_extrait_avertit(self):
        petit = self._dimensionne(100 * self.MIO, 2 * self.GIO_KO, 30 * self.GIO_KO)
        gros = self._dimensionne(1100 * self.MIO, 2 * self.GIO_KO, 30 * self.GIO_KO)
        self.assertEqual(gros.returncode, 0, gros.stderr)
        self.assertNotIn("1 Go", petit.stdout + petit.stderr)
        self.assertIn("1 Go", gros.stdout + gros.stderr)

    def test_un_gros_extrait_refuse_avertit_aussi(self):
        """L'avertissement éclaire justement un refus sur un gros extrait."""
        fait = self._dimensionne(1100 * self.MIO, 2 * self.GIO_KO, 10 * self.GIO_KO)
        self.assertNotEqual(fait.returncode, 0)
        self.assertIn("disque", fait.stderr)
        self.assertIn("1 Go", fait.stdout)


SECRET = "A" * 43


def _site(**changements):
    """Rend le site nginx sous un jeu d'entrées valide, modifié au besoin."""
    env = {
        "GEO_BASE_URL": "https://geo.example.org:8444",
        "GEO_PORT": "8444",
        "GEO_CERT_FILE": "/etc/ssl/geo.crt",
        "GEO_KEY_FILE": "/etc/ssl/geo.key",
        "GEO_BEHIND_PROXY": "0",
        "GEO_PROXY_FROM": "127.0.0.1/32",
        "GEO_ACCESS": "open",
        "GEO_SECRET": "",
        "GEO_ALLOW": "",
    }
    env.update(changements)
    return jouer(
        ["public_host", "public_path", "render_nginx_conf"],
        "render_nginx_conf\n",
        env,
    )


class TestRenderNginxConf(unittest.TestCase):
    def _conf(self, **changements):
        fait = _site(**changements)
        self.assertEqual(fait.returncode, 0, fait.stderr)
        return fait.stdout

    def test_ouvert_limite_par_adresse_sans_secret(self):
        conf = self._conf(GEO_ACCESS="open")
        self.assertIn(
            "limit_req_zone $binary_remote_addr zone=erplibre_geocoder:10m rate=5r/s;",
            conf,
        )
        self.assertIn("limit_req zone=erplibre_geocoder burst=10 nodelay;", conf)
        self.assertIn("limit_req_status 429;", conf)
        self.assertNotIn("$http_x_geocoder_key", conf)
        self.assertNotIn("return 403;", conf)
        self.assertNotIn("deny all;", conf)

    def test_secret_refuse_sans_l_entete_et_garde_la_limite(self):
        conf = self._conf(GEO_ACCESS="secret", GEO_SECRET=SECRET)
        self.assertIn("map $http_x_geocoder_key $erplibre_geocoder_refus", conf)
        self.assertIn("default 1;", conf)
        self.assertIn('"~^%s$" 0;' % SECRET, conf)
        self.assertIn("if ($erplibre_geocoder_refus) {", conf)
        self.assertIn("return 403;", conf)
        self.assertIn("limit_req zone=erplibre_geocoder", conf)
        self.assertNotIn("deny all;", conf)

    def test_un_long_secret_est_une_expression_ancree_sensible_a_la_casse(self):
        """Une clé en chaîne simple passerait par une table de hachage dont les
        cases refusent plus de 46 caractères, et ignorerait la casse."""
        long = "aB3_-" * 25 + "xyz"
        conf = self._conf(GEO_ACCESS="secret", GEO_SECRET=long)
        cles = re.findall(r'(?m)^\s*"([^"]*)" 0;$', conf)
        self.assertEqual(cles, ["~^%s$" % long])
        self.assertNotIn("~*", conf)

    def test_le_map_precede_le_server(self):
        """map et limit_req_zone ne valent qu'au niveau http, hors du server."""
        conf = self._conf(GEO_ACCESS="secret", GEO_SECRET=SECRET)
        serveur = conf.index("server {")
        self.assertLess(conf.index("limit_req_zone "), serveur)
        self.assertLess(conf.index("map $http_x_geocoder_key"), serveur)

    def test_liste_d_adresses_puis_deny_all(self):
        conf = self._conf(
            GEO_ACCESS="allowlist", GEO_ALLOW="192.0.2.0/24 2001:db8::/32"
        )
        allow = conf.index("allow 192.0.2.0/24;")
        self.assertLess(allow, conf.index("allow 2001:db8::/32;"))
        self.assertLess(conf.index("allow 2001:db8::/32;"), conf.index("deny all;"))
        self.assertIn("limit_req zone=erplibre_geocoder", conf)
        self.assertNotIn("$http_x_geocoder_key", conf)

    def test_seules_search_reverse_status_sont_servies(self):
        conf = self._conf(GEO_BASE_URL="https://example.org/geo/")
        self.assertEqual(
            re.findall(r"(?m)^\s*location (.+?) \{", conf),
            ["/", "= /geo/search", "= /geo/reverse", "= /geo/status"],
        )
        for nom in ("search", "reverse", "status"):
            bloc = conf[conf.index("location = /geo/%s {" % nom) :]
            bloc = bloc[: bloc.index("}")]
            self.assertIn("proxy_pass http://127.0.0.1:8088/%s;" % nom, bloc)
        racine = conf[conf.index("location / {") :]
        self.assertIn("return 404;", racine[: racine.index("}")])

    def test_sans_prefixe_les_locations_partent_de_la_racine(self):
        conf = self._conf()
        self.assertIn("location = /search {", conf)
        self.assertIn("server_name geo.example.org;", conf)

    def test_tls_direct_ou_derriere_un_proxy(self):
        direct = self._conf()
        self.assertIn("listen 8444 ssl;", direct)
        self.assertIn("ssl_certificate /etc/ssl/geo.crt;", direct)
        self.assertIn("ssl_certificate_key /etc/ssl/geo.key;", direct)
        self.assertNotIn("set_real_ip_from", direct)
        proxy = self._conf(
            GEO_BEHIND_PROXY="1", GEO_PROXY_FROM="127.0.0.1/32 198.51.100.7/32"
        )
        self.assertIn("listen 8444;", proxy)
        self.assertIn("set_real_ip_from 127.0.0.1/32;", proxy)
        self.assertIn("set_real_ip_from 198.51.100.7/32;", proxy)
        self.assertIn("real_ip_header X-Forwarded-For;", proxy)
        self.assertIn("real_ip_recursive on;", proxy)
        self.assertNotIn("ssl_certificate", proxy)

    def test_derriere_un_proxy_local_n_ecoute_que_le_bouclage(self):
        """Le port en clair ne s'ouvre au réseau que pour un mandataire distant."""
        ipv4 = self._conf(GEO_BEHIND_PROXY="1", GEO_PROXY_FROM="127.0.0.1/32")
        self.assertEqual(
            re.findall(r"(?m)^\s*listen .*$", ipv4), ["    listen 127.0.0.1:8444;"]
        )
        double = self._conf(GEO_BEHIND_PROXY="1", GEO_PROXY_FROM="127.0.0.0/8 ::1/128")
        self.assertEqual(
            re.findall(r"(?m)^\s*listen .*$", double),
            ["    listen 127.0.0.1:8444;", "    listen [::1]:8444;"],
        )
        for distant in ("127.0.0.1/32 198.51.100.7/32", "0.0.0.0/0", "::/0"):
            conf = self._conf(GEO_BEHIND_PROXY="1", GEO_PROXY_FROM=distant)
            self.assertEqual(
                re.findall(r"(?m)^\s*listen .*$", conf),
                ["    listen 8444;"],
                distant,
            )

    def test_pas_d_en_tete_cors(self):
        """L'application appelle en natif : aucun en-tête CORS n'est posé."""
        self.assertNotIn("Access-Control", self._conf())


class TestSecret(unittest.TestCase):
    def setUp(self):
        self._dossier = tempfile.TemporaryDirectory()
        self.fichier = os.path.join(self._dossier.name, "conf", "secret")

    def tearDown(self):
        self._dossier.cleanup()

    def _resolu(self, secret):
        appel = 'resolve_secret\necho "$GEO_SECRET $SECRET_ETAT"\n'
        env = {"GEO_SECRET": secret, "GEO_SECRET_FILE": self.fichier}
        return jouer(["generate_secret", "resolve_secret"], appel, env)

    def _enregistre(self, valeur):
        os.makedirs(os.path.dirname(self.fichier), exist_ok=True)
        with open(self.fichier, "w") as flux:
            flux.write(valeur + "\n")

    def test_un_secret_genere_est_base64url_de_32_octets(self):
        valeurs = []
        for _ in range(2):
            fait = jouer(["generate_secret"], "generate_secret\n")
            self.assertEqual(fait.returncode, 0, fait.stderr)
            self.assertRegex(fait.stdout, r"^[A-Za-z0-9_-]{43}\n$")
            valeurs.append(fait.stdout)
        self.assertNotEqual(valeurs[0], valeurs[1])

    def test_une_relance_sans_secret_garde_celui_enregistre(self):
        self._enregistre("B" * 43)
        fait = self._resolu("")
        self.assertEqual(fait.returncode, 0, fait.stderr)
        self.assertEqual(fait.stdout, "B" * 43 + " conserve\n")

    def test_un_secret_fourni_remplace_celui_enregistre(self):
        self._enregistre("B" * 43)
        fait = self._resolu("C" * 43)
        self.assertEqual(fait.returncode, 0, fait.stderr)
        self.assertEqual(fait.stdout, "C" * 43 + " fourni\n")

    def test_sans_secret_enregistre_un_secret_est_tire(self):
        fait = self._resolu("")
        self.assertRegex(fait.stdout, r"^[A-Za-z0-9_-]{43} genere\n$")

    def test_un_secret_enregistre_mal_forme_est_remplace(self):
        self._enregistre("court")
        fait = self._resolu("")
        self.assertRegex(fait.stdout, r"^[A-Za-z0-9_-]{43} genere\n$")

    def test_le_fichier_du_secret_est_reserve_a_root(self):
        fait = jouer(
            ["save_secret"],
            "save_secret\n",
            {"GEO_SECRET": "D" * 43, "GEO_SECRET_FILE": self.fichier},
        )
        self.assertEqual(fait.returncode, 0, fait.stderr)
        self.assertEqual(os.stat(self.fichier).st_mode & 0o777, 0o600)
        dossier = os.path.dirname(self.fichier)
        self.assertEqual(os.stat(dossier).st_mode & 0o777, 0o700)
        with open(self.fichier) as flux:
            self.assertEqual(flux.read(), "D" * 43 + "\n")
        self.assertEqual(os.listdir(dossier), ["secret"])
        self.assertNotIn("D" * 43, fait.stdout + fait.stderr)

    def test_le_fichier_ne_change_qu_apres_le_site_accepte(self):
        """Un site refusé rend le précédent : son secret doit rester lisible."""
        corps = extraire_fonction("main")
        site = corps.index("configure_nginx")
        self.assertLess(corps.index("resolve_secret"), site)
        self.assertGreater(corps.index("save_secret"), site)
        self.assertGreater(corps.index("forget_secret"), site)
        self.assertLess(corps.index("save_secret"), corps.index("print_summary"))

    def test_hors_du_mode_secret_le_fichier_est_oublie(self):
        self._enregistre("B" * 43)
        fait = jouer(
            ["forget_secret"], "forget_secret\n", {"GEO_SECRET_FILE": self.fichier}
        )
        self.assertEqual(fait.returncode, 0, fait.stderr)
        self.assertFalse(os.path.exists(self.fichier))


class TestConfigureNginx(unittest.TestCase):
    # nginx, systemctl et ss simulés. $ECOUTES tient les adresses locales en
    # écoute sur le port. FAUX_AUTRE_SITE donne celles d'un autre site du
    # même nginx ; une écoute générale y couvre l'adresse de bouclage de sa
    # famille, que nginx n'ouvre alors pas. restart ferme tout puis ouvre les
    # adresses des sites ; un rechargement n'applique les siennes que si le
    # port était libre ou qu'il n'en ajoute aucune, sinon il garde les
    # anciennes, comme nginx dont un bind échoue (EADDRINUSE).
    # FAUX_RECHARGE=sans_effet : nginx n'ouvre rien (restart laisse le port
    # vide, un rechargement le laisse tel quel). FAUX_RESTART=echec : chaque
    # restart échoue et laisse nginx arrêté ; echec_une_fois : le premier
    # seulement.
    BOUCHONS = r"""
nginx() { [ "$1" = -t ] && return "${FAUX_NGINX_T:-0}"; return 0; }
_adresses_du_site() {
  [ -f "$GEO_NGINX_CONF" ] || return 0
  sed -nE 's/^ *listen ([^ ;]+).*/\1/p' "$GEO_NGINX_CONF" |
    sed -E 's/^([0-9]+)$/0.0.0.0:\1/'
}
_adresses_nginx() {
  local liste a
  liste="$({ _adresses_du_site; printf '%s\n' ${FAUX_AUTRE_SITE:-}; } |
    awk 'NF && !vu[$0]++')"
  while read -r a; do
    [ -n "$a" ] || continue
    case "$a" in
      127.0.0.1:*) grep -qxF "0.0.0.0:${a##*:}" <<<"$liste" && continue ;;
      "[::1]:"*) grep -qxF "[::]:${a##*:}" <<<"$liste" && continue ;;
    esac
    echo "$a"
  done <<<"$liste"
}
systemctl() {
  echo "systemctl $*"
  local nouvelles a
  touch "$ECOUTES"
  case "$1" in
    restart)
      if [ "${FAUX_RESTART:-ok}" = echec ] ||
        { [ "${FAUX_RESTART:-ok}" = echec_une_fois ] && [ ! -e "$ECOUTES.echec" ]; }; then
        touch "$ECOUTES.echec"
        : >"$ECOUTES"
        return 1
      fi
      if [ "${FAUX_RECHARGE:-}" = sans_effet ]; then
        : >"$ECOUTES"
      else
        _adresses_nginx >"$ECOUTES"
      fi
      ;;
    reload-or-restart)
      [ "${FAUX_RECHARGE:-}" = sans_effet ] && return 0
      nouvelles="$(_adresses_nginx)"
      if [ -s "$ECOUTES" ]; then
        while read -r a; do
          [ -z "$a" ] || grep -qxF "$a" "$ECOUTES" || return 0
        done <<<"$nouvelles"
      fi
      printf '%s\n' "$nouvelles" | awk NF >"$ECOUTES"
      ;;
  esac
  return 0
}
ss() {
  local adresse
  [ -f "$ECOUTES" ] || return 0
  while read -r adresse; do
    echo "LISTEN 0 511 ${adresse} 0.0.0.0:*"
  done <"$ECOUTES"
}
sleep() { :; }
"""
    FONCTIONS = [
        "public_host",
        "public_path",
        "render_nginx_conf",
        "listen_lines",
        "site_listening",
        "configure_nginx",
    ]

    def setUp(self):
        self._dossier = tempfile.TemporaryDirectory()
        self._etat = tempfile.TemporaryDirectory()
        self.conf = os.path.join(self._dossier.name, "erplibre-geocoder.conf")
        self.ecoutes = os.path.join(self._etat.name, "ecoutes")

    def tearDown(self):
        self._dossier.cleanup()
        self._etat.cleanup()

    def _configure(self, **changements):
        env = {
            "GEO_NGINX_CONF": self.conf,
            "ECOUTES": self.ecoutes,
            "GEO_BASE_URL": "https://geo.example.org:8444",
            "GEO_PORT": "8444",
            "GEO_CERT_FILE": "/etc/ssl/geo.crt",
            "GEO_KEY_FILE": "/etc/ssl/geo.key",
            "GEO_BEHIND_PROXY": "0",
            "GEO_PROXY_FROM": "127.0.0.1/32",
            "GEO_ACCESS": "secret",
            "GEO_SECRET": SECRET,
            "GEO_ALLOW": "",
        }
        env.update(changements)
        return jouer(self.FONCTIONS, self.BOUCHONS + "configure_nginx\n", env)

    def _ecoutes(self):
        with open(self.ecoutes) as flux:
            return flux.read().split()

    def _site(self):
        with open(self.conf) as flux:
            return flux.read()

    def test_le_site_est_ecrit_en_0600(self):
        fait = self._configure()
        self.assertEqual(fait.returncode, 0, fait.stderr)
        self.assertEqual(os.stat(self.conf).st_mode & 0o777, 0o600)
        self.assertIn('"~^%s$" 0;' % SECRET, self._site())
        self.assertEqual(os.listdir(self._dossier.name), ["erplibre-geocoder.conf"])
        # Premier site, port libre : aucun bind ne peut échouer, nginx est
        # rechargé, sans couper les connexions de ses autres sites.
        self.assertIn("systemctl reload-or-restart nginx", fait.stdout)
        self.assertNotIn("systemctl restart nginx", fait.stdout)
        self.assertEqual(self._ecoutes(), ["0.0.0.0:8444"])
        self.assertNotIn(SECRET, fait.stdout + fait.stderr)

    def test_un_site_refuse_par_nginx_rend_le_precedent(self):
        with open(self.conf, "w") as flux:
            flux.write("ancien\n")
        fait = self._configure(FAUX_NGINX_T="1")
        self.assertNotEqual(fait.returncode, 0)
        self.assertEqual(self._site(), "ancien\n")
        self.assertEqual(os.listdir(self._dossier.name), ["erplibre-geocoder.conf"])
        self.assertNotIn("restart", fait.stdout)
        self.assertNotIn(SECRET, fait.stdout + fait.stderr)

    def test_un_premier_site_refuse_par_nginx_est_retire(self):
        fait = self._configure(FAUX_NGINX_T="1")
        self.assertNotEqual(fait.returncode, 0)
        self.assertEqual(os.listdir(self._dossier.name), [])

    def test_des_ecoutes_inchangees_rechargent_nginx(self):
        self.assertEqual(self._configure().returncode, 0)
        fait = self._configure(GEO_ACCESS="open")
        self.assertEqual(fait.returncode, 0, fait.stderr)
        self.assertIn("systemctl reload-or-restart nginx", fait.stdout)
        self.assertNotIn("systemctl restart nginx", fait.stdout)

    def test_un_changement_d_ecoute_redemarre_nginx(self):
        """Un rechargement ne peut pas passer d'une écoute générale à une
        écoute de bouclage sur le même port, ni l'inverse : nginx garde
        l'ancien site sans erreur. Un redémarrage ferme l'ancienne écoute."""
        local = {"GEO_BEHIND_PROXY": "1", "GEO_PROXY_FROM": "127.0.0.1/32"}
        double = {"GEO_BEHIND_PROXY": "1", "GEO_PROXY_FROM": "127.0.0.1/32 ::1/128"}
        parcours = [
            ({}, ["0.0.0.0:8444"]),
            (local, ["127.0.0.1:8444"]),
            ({}, ["0.0.0.0:8444"]),
            (double, ["127.0.0.1:8444", "[::1]:8444"]),
        ]
        for etape, (mode, attendu) in enumerate(parcours):
            fait = self._configure(**mode)
            self.assertEqual(fait.returncode, 0, (etape, fait.stderr))
            if etape:
                self.assertIn("systemctl restart nginx", fait.stdout, etape)
                self.assertNotIn("reload-or-restart", fait.stdout, etape)
            self.assertEqual(self._ecoutes(), attendu, etape)

    def test_une_ecoute_absente_apres_redemarrage_rend_le_precedent(self):
        self.assertEqual(self._configure(GEO_ACCESS="open").returncode, 0)
        precedent = self._site()
        fait = self._configure(
            GEO_BEHIND_PROXY="1",
            GEO_PROXY_FROM="127.0.0.1/32",
            FAUX_RECHARGE="sans_effet",
        )
        self.assertNotEqual(fait.returncode, 0)
        self.assertEqual(self._site(), precedent)
        self.assertEqual(os.listdir(self._dossier.name), ["erplibre-geocoder.conf"])
        # Le site rétabli est rechargé de la même façon que le nouveau.
        self.assertEqual(fait.stdout.count("systemctl restart nginx"), 2)
        self.assertIn("8444", fait.stderr)
        self.assertIn("rétabli", fait.stderr)
        self.assertNotIn(SECRET, fait.stdout + fait.stderr)

    def test_un_premier_site_sans_ecoute_est_retire(self):
        fait = self._configure(FAUX_RECHARGE="sans_effet")
        self.assertNotEqual(fait.returncode, 0)
        self.assertEqual(os.listdir(self._dossier.name), [])
        self.assertIn("retiré", fait.stderr)

    def test_un_redemarrage_en_echec_rend_le_precedent(self):
        self.assertEqual(self._configure(GEO_ACCESS="open").returncode, 0)
        precedent = self._site()
        fait = self._configure(
            GEO_BEHIND_PROXY="1",
            GEO_PROXY_FROM="127.0.0.1/32",
            FAUX_RESTART="echec_une_fois",
        )
        self.assertNotEqual(fait.returncode, 0)
        self.assertEqual(self._site(), precedent)
        self.assertEqual(fait.stdout.count("systemctl restart nginx"), 2)
        self.assertIn("rétabli", fait.stderr)
        self.assertNotIn("arrêté", fait.stderr)
        self.assertEqual(self._ecoutes(), ["0.0.0.0:8444"])

    def test_un_site_rendu_que_nginx_ne_relance_pas_le_dit_arrete(self):
        """Un autre service a pris GEO_PORT : le site précédent, qui y écoute
        aussi, ne redémarre pas plus que le nouveau. nginx reste arrêté, avec
        tous ses sites, et le message le dit au lieu de le croire rétabli."""
        self.assertEqual(self._configure(GEO_ACCESS="open").returncode, 0)
        precedent = self._site()
        fait = self._configure(
            GEO_BEHIND_PROXY="1", GEO_PROXY_FROM="127.0.0.1/32", FAUX_RESTART="echec"
        )
        self.assertNotEqual(fait.returncode, 0)
        self.assertEqual(self._site(), precedent)
        self.assertEqual(fait.stdout.count("systemctl restart nginx"), 2)
        self.assertIn("arrêté", fait.stderr)
        self.assertIn("systemctl start nginx", fait.stderr)
        self.assertNotIn("le précédent est rétabli.", fait.stderr)
        self.assertNotIn(SECRET, fait.stdout + fait.stderr)

    def test_un_premier_site_que_nginx_ne_relance_pas_le_dit_arrete(self):
        with open(self.ecoutes, "w") as flux:
            flux.write("0.0.0.0:8444\n")
        fait = self._configure(FAUX_AUTRE_SITE="0.0.0.0:8444", FAUX_RESTART="echec")
        self.assertNotEqual(fait.returncode, 0)
        self.assertEqual(os.listdir(self._dossier.name), [])
        self.assertIn("retiré", fait.stderr)
        self.assertIn("arrêté", fait.stderr)

    def test_un_premier_site_sur_un_port_partage_redemarre_nginx(self):
        """GEO_PORT est déjà tenu par un autre site du même nginx : un
        rechargement pourrait buter sur son écoute, nginx redémarre."""
        with open(self.ecoutes, "w") as flux:
            flux.write("0.0.0.0:8444\n")
        fait = self._configure(FAUX_AUTRE_SITE="0.0.0.0:8444")
        self.assertEqual(fait.returncode, 0, fait.stderr)
        self.assertIn("systemctl restart nginx", fait.stdout)
        self.assertNotIn("reload-or-restart", fait.stdout)

    def test_un_bouclage_servi_par_l_ecoute_generale_d_un_autre_site(self):
        """Un autre site écoute « listen 8444 » : nginx n'ouvre pas
        127.0.0.1:8444 et sert le site de bouclage par 0.0.0.0:8444. Le site
        est accepté, à la première exécution comme à la relance."""
        with open(self.ecoutes, "w") as flux:
            flux.write("0.0.0.0:8444\n")
        local = {
            "GEO_BEHIND_PROXY": "1",
            "GEO_PROXY_FROM": "127.0.0.1/32",
            "FAUX_AUTRE_SITE": "0.0.0.0:8444",
        }
        for execution in range(3):
            fait = self._configure(**local)
            self.assertEqual(fait.returncode, 0, (execution, fait.stderr))
            self.assertIn("listen 127.0.0.1:8444;", self._site())
            self.assertEqual(self._ecoutes(), ["0.0.0.0:8444"], execution)
            # Les écoutes inchangées ne tenant pas leur adresse exacte, un
            # rechargement ne se vérifierait pas : nginx redémarre.
            self.assertIn("systemctl restart nginx", fait.stdout, execution)


class TestEcouteNginx(unittest.TestCase):
    """site_listening lit ss -ltnH : chaque « listen » du site doit écouter."""

    def setUp(self):
        self._dossier = tempfile.TemporaryDirectory()
        self.site = os.path.join(self._dossier.name, "site.conf")
        self.journal = os.path.join(self._dossier.name, "journal")
        open(self.journal, "w").close()

    def tearDown(self):
        self._dossier.cleanup()

    def _ecoute(self, ecoutes, *listen, apres=""):
        with open(self.site, "w") as flux:
            flux.write("server {\n")
            for ligne in listen:
                flux.write("    listen %s;\n" % ligne)
            flux.write("    server_name geo.example.org;\n")
            flux.write("    }\n")
        bouchons = (
            'ss() { echo "ss $*" >>"$JOURNAL"; local a;'
            " for a in ${FAUX_SS}; do"
            ' echo "LISTEN 0 511 $a 0.0.0.0:*"; done; }\n'
            "sleep() { :; }\n"
        )
        return jouer(
            ["listen_lines", "site_listening"],
            bouchons + 'site_listening "%s" %s\n' % (self.site, apres),
            {
                "GEO_PORT": "8444",
                "GEO_LISTEN_TRIES": "3",
                "JOURNAL": self.journal,
                "FAUX_SS": ecoutes,
            },
        )

    def test_une_ecoute_generale(self):
        for ecoutes in ("0.0.0.0:8444", "*:8444"):
            self.assertEqual(self._ecoute(ecoutes, "8444 ssl").returncode, 0, ecoutes)
        for ecoutes in ("127.0.0.1:8444", "", "[::]:8444"):
            self.assertNotEqual(self._ecoute(ecoutes, "8444").returncode, 0, ecoutes)

    def test_une_ecoute_de_bouclage_est_exacte(self):
        self.assertEqual(self._ecoute("127.0.0.1:8444", "127.0.0.1:8444").returncode, 0)
        for ecoutes in ("0.0.0.0:8444", "*:8444", "[::1]:8444"):
            fait = self._ecoute(ecoutes, "127.0.0.1:8444")
            self.assertNotEqual(fait.returncode, 0, ecoutes)
        double = ("127.0.0.1:8444", "[::1]:8444")
        self.assertEqual(
            self._ecoute("127.0.0.1:8444 [::1]:8444", *double).returncode, 0
        )
        self.assertNotEqual(self._ecoute("127.0.0.1:8444", *double).returncode, 0)

    def test_apres_un_rechargement_le_bouclage_reste_exact(self):
        for ecoutes in ("0.0.0.0:8444", "*:8444", "[::]:8444"):
            fait = self._ecoute(ecoutes, "127.0.0.1:8444", apres="reload-or-restart")
            self.assertNotEqual(fait.returncode, 0, ecoutes)
            fait = self._ecoute(ecoutes, "[::1]:8444", apres="reload-or-restart")
            self.assertNotEqual(fait.returncode, 0, ecoutes)

    def test_apres_un_redemarrage_une_ecoute_generale_de_la_famille_sert(self):
        """Un autre site du même nginx écoute « listen 8444 » : nginx n'ouvre
        alors que 0.0.0.0:8444, et sert le site de bouclage par ce port. Après
        un redémarrage, aucune ancienne écoute ne survit : elle est à jour."""
        for ecoutes, listen in (
            ("0.0.0.0:8444", "127.0.0.1:8444"),
            ("[::]:8444", "[::1]:8444"),
            ("*:8444", "[::1]:8444"),
        ):
            fait = self._ecoute(ecoutes, listen, apres="restart")
            self.assertEqual(fait.returncode, 0, (ecoutes, listen))
        # Une écoute générale de l'autre famille ne sert pas.
        for ecoutes, listen in (
            ("[::]:8444", "127.0.0.1:8444"),
            ("*:8444", "127.0.0.1:8444"),
            ("0.0.0.0:8444", "[::1]:8444"),
        ):
            fait = self._ecoute(ecoutes, listen, apres="restart")
            self.assertNotEqual(fait.returncode, 0, (ecoutes, listen))
        double = ("127.0.0.1:8444", "[::1]:8444")
        fait = self._ecoute("0.0.0.0:8444 [::1]:8444", *double, apres="restart")
        self.assertEqual(fait.returncode, 0)
        fait = self._ecoute("0.0.0.0:8444", *double, apres="restart")
        self.assertNotEqual(fait.returncode, 0)

    def test_une_ecoute_absente_est_reessayee(self):
        self.assertNotEqual(self._ecoute("", "8444").returncode, 0)
        with open(self.journal) as flux:
            self.assertEqual(flux.read().splitlines(), ["ss -ltnH sport = :8444"] * 3)


class TestTelecharger(unittest.TestCase):
    """Tout téléchargement passe par telecharger, qui n'accepte que https."""

    def test_un_schema_autre_que_https_est_refuse_par_curl(self):
        for url in (
            "file:///etc/hostname",
            "http://127.0.0.1:9/",
            "gopher://127.0.0.1:9/",
        ):
            fait = jouer(["telecharger"], 'telecharger -fsS -o /dev/null "%s"\n' % url)
            self.assertNotEqual(fait.returncode, 0, url)
            self.assertIn("disabled", fait.stderr.lower() + fait.stdout.lower(), url)

    def test_aucun_curl_hors_de_telecharger(self):
        """La sonde de disponibilité lance curl DANS le conteneur : exclue."""
        with open(SCRIPT, encoding="utf-8") as flux:
            texte = flux.read()
        fonction = extraire_fonction("telecharger")
        self.assertIn("--proto '=https' --proto-redir '=https'", fonction)
        reste = texte.replace(fonction, "")
        appels = [
            ligne
            for ligne in reste.splitlines()
            if re.search(r"\bcurl\s+[-\"$]", ligne)
            and not ligne.lstrip().startswith("#")
            and "docker exec" not in ligne
        ]
        self.assertEqual(appels, [])


# Docker simulé : chaque appel est noté dans $JOURNAL, et les réponses
# viennent de l'environnement. FAUX_IMPORT=ok|echec|interrompu : le marqueur
# de fin d'import existe, ou le conteneur d'import s'arrête avant, ou le
# script reçoit TERM pendant l'attente. FAUX_PRET=ok|echec|interrompu : le
# serveur répond sur /status, ou jamais, ou répond après un TERM au script.
# FAUX_ANCIEN : volume du géocodeur en place ; vide, aucun géocodeur n'est en
# place. FAUX_EN_MARCHE (défaut true) : ce qu'en dit .State.Running.
# FAUX_PRECEDENT non vide : erplibre-geocoder-precedent existe.
# FAUX_START=echec : docker start échoue. FAUX_RUN=echec : docker run échoue.
# FAUX_STOP=interrompu : le script reçoit TERM pendant docker stop.
# FAUX_ORPHELINS : volumes rendus par docker volume ls.
FAUX_DOCKER = r"""
docker() {
  echo "docker $*" >>"$JOURNAL"
  case "$1 $2" in
    "exec "*)
      case "$*" in
        *" test -f "*)
          [ "${FAUX_IMPORT:-ok}" = interrompu ] && kill -TERM $$
          [ "${FAUX_IMPORT:-ok}" = ok ] ;;
        *" curl "*)
          [ "${FAUX_PRET:-ok}" = interrompu ] && kill -TERM $$
          [ "${FAUX_PRET:-ok}" != echec ] ;;
      esac
      return
      ;;
    "start "*)
      [ "${FAUX_START:-ok}" = ok ]
      return
      ;;
    "run "*)
      [ "${FAUX_RUN:-ok}" = ok ]
      return
      ;;
    "stop "*)
      [ "${FAUX_STOP:-ok}" = interrompu ] && kill -TERM $$
      return 0
      ;;
    "volume ls")
      [ -z "${FAUX_ORPHELINS:-}" ] || printf '%s\n' ${FAUX_ORPHELINS}
      return 0
      ;;
  esac
  if [ "$1" = inspect ]; then
    case "${!#}" in
      erplibre-geocoder-import)
        if [ "${FAUX_IMPORT:-ok}" = ok ]; then echo true; else echo false; fi
        ;;
      erplibre-geocoder-precedent)
        [ -n "${FAUX_PRECEDENT:-}" ] || return 1
        ;;
      erplibre-geocoder)
        [ -n "${FAUX_ANCIEN:-}" ] || return 1
        case "$*" in
          *State.Running*) echo "${FAUX_EN_MARCHE:-true}" ;;
          *) echo "${FAUX_ANCIEN}" ;;
        esac
        ;;
    esac
  fi
  return 0
}
sleep() { :; }
"""

IMAGE_FACTICE = "nominatim.example.org/nominatim:1@sha256:" + "0" * 64


class _AvecDocker(unittest.TestCase):
    FONCTIONS = []

    def setUp(self):
        self._dossier = tempfile.TemporaryDirectory()
        self.journal = os.path.join(self._dossier.name, "journal")
        open(self.journal, "w").close()

    def tearDown(self):
        self._dossier.cleanup()

    def _joue(self, appel, **changements):
        env = {
            "JOURNAL": self.journal,
            "NOMINATIM_IMAGE": IMAGE_FACTICE,
            "NOMINATIM_PG_DIR": "/var/lib/postgresql/16/main",
            "GEO_PG_PASSWORD": "motdepasse-exemple",
            "GEO_READY_TRIES": "2",
        }
        env.update(changements)
        return jouer(self.FONCTIONS, FAUX_DOCKER + appel, env)

    def _lignes(self):
        with open(self.journal) as flux:
            return flux.read().splitlines()


class TestImport(_AvecDocker):
    FONCTIONS = ["wait_import", "abandon_import", "import_geocoder"]

    def test_l_extrait_de_la_carte_est_monte_en_lecture_seule(self):
        pbf = os.path.join(self._dossier.name, "carte", "region", "region.osm.pbf")
        fait = self._joue('import_geocoder "%s" vol\n' % pbf)
        self.assertEqual(fait.returncode, 0, fait.stderr)
        lancements = [ligne for ligne in self._lignes() if " run " in ligne]
        self.assertEqual(len(lancements), 1, self._lignes())
        self.assertIn("-v %s:/nominatim/data.osm.pbf:ro" % pbf, lancements[0])
        self.assertIn("-v vol:/var/lib/postgresql/16/main", lancements[0])
        self.assertIn("--name erplibre-geocoder-import", lancements[0])
        self.assertTrue(lancements[0].endswith(" " + IMAGE_FACTICE), lancements[0])
        # PostgreSQL écrit son point de reprise : pas d'arrêt forcé à 10 s.
        self.assertIn("docker stop -t 300 erplibre-geocoder-import", self._lignes())
        self.assertIn("docker rm erplibre-geocoder-import", self._lignes())
        self.assertIn(
            "docker volume create --label erplibre-geocoder vol", self._lignes()
        )

    def test_le_mot_de_passe_postgres_n_est_pas_dans_la_commande(self):
        fait = self._joue("import_geocoder /srv/zone.osm.pbf vol\n")
        self.assertEqual(fait.returncode, 0, fait.stderr)
        journal = "\n".join(self._lignes())
        self.assertIn("-e NOMINATIM_PASSWORD ", journal)
        self.assertNotIn("motdepasse-exemple", journal + fait.stdout + fait.stderr)

    def test_un_import_echoue_laisse_le_geocodeur_en_place(self):
        fait = self._joue(
            "import_geocoder /srv/zone.osm.pbf vol\n", FAUX_IMPORT="echec"
        )
        self.assertNotEqual(fait.returncode, 0)
        lignes = self._lignes()
        lancement = next(i for i, ligne in enumerate(lignes) if " run " in ligne)
        nettoyage = lignes.index("docker rm -f erplibre-geocoder-import", lancement)
        self.assertGreater(nettoyage, lancement)
        self.assertIn("docker volume rm vol", lignes)
        self.assertFalse(any(ligne.startswith("docker stop ") for ligne in lignes))
        self.assertFalse(
            any(ligne.startswith("docker rename erplibre-geocoder") for ligne in lignes)
        )
        self.assertIn("reste servi", fait.stderr)

    def test_un_lancement_d_import_en_echec_retire_son_volume(self):
        fait = self._joue("import_geocoder /srv/zone.osm.pbf vol\n", FAUX_RUN="echec")
        self.assertNotEqual(fait.returncode, 0)
        lignes = self._lignes()
        lancement = next(i for i, ligne in enumerate(lignes) if " run " in ligne)
        self.assertEqual(
            lignes[-2:],
            ["docker rm -f erplibre-geocoder-import", "docker volume rm vol"],
        )
        self.assertGreater(len(lignes) - 2, lancement)
        self.assertFalse(any(ligne.startswith("docker exec ") for ligne in lignes))
        self.assertFalse(any(ligne.startswith("docker stop ") for ligne in lignes))
        self.assertIn("reste servi", fait.stderr)

    def test_un_import_interrompu_retire_son_conteneur_et_son_volume(self):
        fait = self._joue(
            "import_geocoder /srv/zone.osm.pbf vol\necho apres\n",
            FAUX_IMPORT="interrompu",
        )
        self.assertEqual(fait.returncode, 130, fait.stderr)
        self.assertNotIn("apres", fait.stdout)
        lignes = self._lignes()
        attente = self._position_exec(lignes)
        self.assertEqual(
            lignes[attente + 1 :],
            ["docker rm -f erplibre-geocoder-import", "docker volume rm vol"],
        )

    def test_un_import_complet_leve_le_piege(self):
        fait = self._joue("import_geocoder /srv/zone.osm.pbf vol\ntrap -p\n")
        self.assertEqual(fait.returncode, 0, fait.stderr)
        self.assertNotIn("trap --", fait.stdout)

    def test_une_interruption_pendant_l_arret_garde_l_import_complet(self):
        """Le marqueur import-finished existe : une interruption pendant le
        long docker stop ne retire ni le conteneur ni le volume, que
        reconcile_leftovers reprend à l'exécution suivante."""
        fait = self._joue(
            "import_geocoder /srv/zone.osm.pbf vol\necho apres\n",
            FAUX_STOP="interrompu",
        )
        self.assertNotEqual(fait.returncode, 0)
        self.assertNotIn("apres", fait.stdout)
        lignes = self._lignes()
        self.assertEqual(lignes[-1], "docker stop -t 300 erplibre-geocoder-import")
        self.assertNotIn("docker volume rm vol", lignes)
        self.assertNotIn("docker rm -f erplibre-geocoder-import", lignes[1:])

    def _position_exec(self, lignes):
        return next(
            i for i, ligne in enumerate(lignes) if ligne.startswith("docker exec ")
        )


class TestSwap(_AvecDocker):
    FONCTIONS = ["wait_ready", "restore_precedent", "swap_geocoder"]

    def _position(self, lignes, debut):
        return next(i for i, ligne in enumerate(lignes) if ligne.startswith(debut))

    def test_premiere_installation(self):
        fait = self._joue("swap_geocoder neuf\n", FAUX_ANCIEN="")
        self.assertEqual(fait.returncode, 0, fait.stderr)
        lignes = self._lignes()
        lancement = lignes[self._position(lignes, "docker run ")]
        self.assertIn("--name erplibre-geocoder ", lancement)
        self.assertIn("--restart unless-stopped", lancement)
        self.assertIn("-p 127.0.0.1:8088:8080", lancement)
        self.assertIn("-v neuf:/var/lib/postgresql/16/main", lancement)
        self.assertIn("-e NOMINATIM_PASSWORD ", lancement)
        self.assertNotIn("motdepasse-exemple", "\n".join(lignes))
        self.assertFalse(any(" rename " in ligne for ligne in lignes))
        self.assertFalse(any(" volume rm " in ligne for ligne in lignes))

    def test_relance_remplace_puis_retire_l_ancien(self):
        fait = self._joue("swap_geocoder neuf\n", FAUX_ANCIEN="vieux", FAUX_PRET="ok")
        self.assertEqual(fait.returncode, 0, fait.stderr)
        lignes = self._lignes()
        ordre = [
            lignes.index("docker stop -t 120 erplibre-geocoder"),
            lignes.index("docker rename erplibre-geocoder erplibre-geocoder-precedent"),
            self._position(lignes, "docker run -d --name erplibre-geocoder "),
            lignes.index("docker rm erplibre-geocoder-precedent"),
            lignes.index("docker volume rm vieux"),
        ]
        self.assertEqual(ordre, sorted(ordre))
        self.assertNotIn("docker volume rm neuf", lignes)

    def test_un_nouveau_conteneur_muet_rend_l_ancien(self):
        fait = self._joue(
            "swap_geocoder neuf\n", FAUX_ANCIEN="vieux", FAUX_PRET="echec"
        )
        self.assertNotEqual(fait.returncode, 0)
        lignes = self._lignes()
        self.assertEqual(
            lignes[-3:],
            [
                "docker rename erplibre-geocoder-precedent erplibre-geocoder",
                "docker start erplibre-geocoder",
                "docker volume rm neuf",
            ],
        )
        self.assertIn("docker rm -f erplibre-geocoder", lignes)
        self.assertNotIn("docker volume rm vieux", lignes)
        self.assertIn("le précédent est rétabli", fait.stderr)

    def test_une_premiere_installation_muette_est_retiree(self):
        """Sans précédent, rien à renommer ni à redémarrer : tout est retiré."""
        for panne in ({"FAUX_PRET": "echec"}, {"FAUX_RUN": "echec"}):
            open(self.journal, "w").close()
            fait = self._joue("swap_geocoder neuf\n", FAUX_ANCIEN="", **panne)
            self.assertNotEqual(fait.returncode, 0, panne)
            lignes = self._lignes()
            self.assertEqual(
                lignes[-2:],
                ["docker rm -f erplibre-geocoder", "docker volume rm neuf"],
                panne,
            )
            self.assertFalse(any(" rename " in ligne for ligne in lignes), panne)
            self.assertFalse(any(" start " in ligne for ligne in lignes), panne)
            self.assertIn("il est retiré", fait.stderr, panne)

    def test_un_lancement_en_echec_rend_l_ancien(self):
        fait = self._joue("swap_geocoder neuf\n", FAUX_ANCIEN="vieux", FAUX_RUN="echec")
        self.assertNotEqual(fait.returncode, 0)
        lignes = self._lignes()
        self.assertEqual(
            lignes[-3:],
            [
                "docker rename erplibre-geocoder-precedent erplibre-geocoder",
                "docker start erplibre-geocoder",
                "docker volume rm neuf",
            ],
        )
        self.assertFalse(any(" curl " in ligne for ligne in lignes))
        self.assertNotIn("docker volume rm vieux", lignes)
        self.assertIn("le précédent est rétabli", fait.stderr)

    def test_un_precedent_qui_ne_redemarre_pas_laisse_retirer_le_volume(self):
        fait = self._joue(
            "swap_geocoder neuf\n",
            FAUX_ANCIEN="vieux",
            FAUX_PRET="echec",
            FAUX_START="echec",
        )
        self.assertNotEqual(fait.returncode, 0)
        lignes = self._lignes()
        self.assertEqual(
            lignes[-2:], ["docker start erplibre-geocoder", "docker volume rm neuf"]
        )
        self.assertIn("ne redémarre pas", fait.stderr)
        self.assertIn("8088", fait.stderr)
        self.assertNotIn("rétabli", fait.stderr)

    def test_un_echange_ignore_l_interruption_et_va_a_son_terme(self):
        fait = self._joue(
            "swap_geocoder neuf\ntrap -p\necho apres\n",
            FAUX_ANCIEN="vieux",
            FAUX_PRET="interrompu",
        )
        self.assertEqual(fait.returncode, 0, fait.stderr)
        self.assertIn("apres", fait.stdout)
        self.assertNotIn("trap --", fait.stdout)
        lignes = self._lignes()
        self.assertIn("docker rm erplibre-geocoder-precedent", lignes)
        self.assertIn("docker volume rm vieux", lignes)


class TestPortLocal(_AvecDocker):
    FONCTIONS = ["local_port_free"]
    SS = 'ss() { [ -n "${FAUX_SS:-}" ] && echo "${FAUX_SS}"; return 0; }\n'
    OCCUPE = "LISTEN 0 4096 127.0.0.1:8088 0.0.0.0:*"

    def test_8088_libre_passe(self):
        fait = self._joue(self.SS + "local_port_free\n", FAUX_ANCIEN="")
        self.assertEqual(fait.returncode, 0, fait.stderr)

    def test_8088_tenu_par_un_autre_service_est_refuse(self):
        fait = self._joue(
            self.SS + "local_port_free\n", FAUX_SS=self.OCCUPE, FAUX_ANCIEN=""
        )
        self.assertNotEqual(fait.returncode, 0)
        self.assertIn("8088", fait.stderr)

    def test_8088_tenu_par_le_geocodeur_passe(self):
        fait = self._joue(
            self.SS + "local_port_free\n", FAUX_SS=self.OCCUPE, FAUX_ANCIEN="vieux"
        )
        self.assertEqual(fait.returncode, 0, fait.stderr)

    def test_sans_ss_le_port_n_est_pas_cru_libre(self):
        """Sans ss, la sortie vide ferait passer le port pour libre."""
        vide = os.path.join(self._dossier.name, "vide")
        os.mkdir(vide)
        fait = self._joue('PATH="%s"\nlocal_port_free\n' % vide, FAUX_ANCIEN="")
        self.assertNotEqual(fait.returncode, 0)
        self.assertIn("iproute2", fait.stderr)

    def test_8088_tenu_alors_que_le_geocodeur_est_arrete_est_refuse(self):
        fait = self._joue(
            self.SS + "local_port_free\n",
            FAUX_SS=self.OCCUPE,
            FAUX_ANCIEN="vieux",
            FAUX_EN_MARCHE="false",
        )
        self.assertNotEqual(fait.returncode, 0)
        self.assertIn("8088", fait.stderr)


class TestPortPublic(unittest.TestCase):
    """GEO_PORT : libre, ou tenu par nginx seul ; nginx -t ne le vérifie pas."""

    SS = (
        'ss() { echo "ss $*" >>"$JOURNAL";'
        ' [ -n "${FAUX_SS:-}" ] && printf "%s\\n" "${FAUX_SS}"; return 0; }\n'
    )
    NGINX = (
        "LISTEN 0 511 0.0.0.0:8444 0.0.0.0:*"
        ' users:(("nginx",pid=101,fd=6),("nginx",pid=100,fd=6))'
    )
    AUTRE = 'LISTEN 0 4096 127.0.0.1:8444 0.0.0.0:* users:(("serveur",pid=200,fd=3))'

    def setUp(self):
        self._dossier = tempfile.TemporaryDirectory()
        self.journal = os.path.join(self._dossier.name, "journal")
        open(self.journal, "w").close()

    def tearDown(self):
        self._dossier.cleanup()

    def _joue(self, ecoutes, prefixe=None):
        env = {"JOURNAL": self.journal, "GEO_PORT": "8444", "FAUX_SS": ecoutes}
        appel = (prefixe if prefixe is not None else self.SS) + "public_port_free\n"
        return jouer(["public_port_free"], appel, env)

    def test_un_port_libre_passe(self):
        fait = self._joue("")
        self.assertEqual(fait.returncode, 0, fait.stderr)
        with open(self.journal) as flux:
            self.assertEqual(flux.read(), "ss -ltnpH sport = :8444\n")

    def test_un_port_tenu_par_nginx_passe(self):
        fait = self._joue(self.NGINX)
        self.assertEqual(fait.returncode, 0, fait.stderr)

    def test_un_port_tenu_par_un_autre_service_est_refuse(self):
        for ecoutes in (self.AUTRE, self.NGINX + "\n" + self.AUTRE):
            fait = self._joue(ecoutes)
            self.assertNotEqual(fait.returncode, 0, ecoutes)
            self.assertIn("8444", fait.stderr)

    def test_une_ecoute_sans_processus_nomme_est_refusee(self):
        fait = self._joue("LISTEN 0 4096 0.0.0.0:8444 0.0.0.0:*")
        self.assertNotEqual(fait.returncode, 0)

    def test_sans_ss_le_port_n_est_pas_cru_libre(self):
        vide = os.path.join(self._dossier.name, "vide")
        os.mkdir(vide)
        fait = self._joue("", prefixe='PATH="%s"\n' % vide)
        self.assertNotEqual(fait.returncode, 0)
        self.assertIn("iproute2", fait.stderr)


@unittest.skipUnless(shutil.which("openssl"), "openssl absent")
class TestPaireTls(unittest.TestCase):
    """La paire TLS est vérifiée avant l'import, et non par nginx -t après."""

    def setUp(self):
        self._dossier = tempfile.TemporaryDirectory()

    def tearDown(self):
        self._dossier.cleanup()

    def _chemin(self, nom):
        return os.path.join(self._dossier.name, nom)

    def _openssl(self, *arguments):
        subprocess.run(["openssl", *arguments], check=True, capture_output=True)

    def _cle(self, nom, phrase=None):
        arguments = ["genpkey", "-algorithm", "EC"]
        arguments += ["-pkeyopt", "ec_paramgen_curve:P-256", "-out", self._chemin(nom)]
        if phrase:
            arguments += ["-aes-128-cbc", "-pass", "pass:" + phrase]
        self._openssl(*arguments)
        return self._chemin(nom)

    def _certificat(self, cle, nom):
        self._openssl(
            "req",
            "-new",
            "-x509",
            "-days",
            "1",
            "-subj",
            "/CN=geo.example.org",
            "-key",
            cle,
            "-out",
            self._chemin(nom),
        )
        return self._chemin(nom)

    def _verifie(self, certificat, cle, mandataire="0"):
        env = {
            "GEO_CERT_FILE": certificat,
            "GEO_KEY_FILE": cle,
            "GEO_BEHIND_PROXY": mandataire,
        }
        return jouer(["check_tls_pair"], "check_tls_pair\n", env)

    def test_une_paire_assortie_passe(self):
        cle = self._cle("geo.key")
        fait = self._verifie(self._certificat(cle, "geo.crt"), cle)
        self.assertEqual(fait.returncode, 0, fait.stderr)

    def test_une_cle_d_un_autre_certificat_est_refusee(self):
        certificat = self._certificat(self._cle("geo.key"), "geo.crt")
        fait = self._verifie(certificat, self._cle("autre.key"))
        self.assertNotEqual(fait.returncode, 0)
        self.assertIn("ne correspond pas", fait.stderr)

    def test_une_cle_a_phrase_de_passe_est_refusee(self):
        cle = self._cle("geo.key", phrase="phrase-exemple")
        fait = self._verifie(self._certificat_chiffre(cle), cle)
        self.assertNotEqual(fait.returncode, 0)
        self.assertIn("phrase de passe", fait.stderr)

    def _certificat_chiffre(self, cle):
        self._openssl(
            "req",
            "-new",
            "-x509",
            "-days",
            "1",
            "-subj",
            "/CN=geo.example.org",
            "-key",
            cle,
            "-passin",
            "pass:phrase-exemple",
            "-out",
            self._chemin("geo.crt"),
        )
        return self._chemin("geo.crt")

    def test_un_certificat_illisible_est_refuse(self):
        cle = self._cle("geo.key")
        with open(self._chemin("geo.crt"), "w") as flux:
            flux.write("pas un certificat\n")
        fait = self._verifie(self._chemin("geo.crt"), cle)
        self.assertNotEqual(fait.returncode, 0)
        self.assertIn("Certificat illisible", fait.stderr)

    def test_derriere_un_mandataire_rien_n_est_verifie(self):
        fait = self._verifie("/absent.crt", "/absent.key", mandataire="1")
        self.assertEqual(fait.returncode, 0, fait.stderr)


class TestVerrou(unittest.TestCase):
    """Deux exécutions ne se chevauchent pas."""

    def setUp(self):
        self._dossier = tempfile.TemporaryDirectory()
        self.verrou = os.path.join(self._dossier.name, "geocoder.lock")

    def tearDown(self):
        self._dossier.cleanup()

    def _prend(self, proprietaire="0"):
        """Prend le verrou ; stat rend `proprietaire` pour le fichier ouvert,
        le test ne tournant pas en root."""
        bouchon = 'stat() { echo "stat $*" >>"%s.stat"; echo %s; }\n' % (
            self.verrou,
            proprietaire,
        )
        return jouer(
            ["take_lock"],
            bouchon + "take_lock\necho tenu\n",
            {"GEO_LOCK_FILE": self.verrou},
        )

    def test_un_verrou_libre_est_pris(self):
        fait = self._prend()
        self.assertEqual(fait.returncode, 0, fait.stderr)
        self.assertIn("tenu", fait.stdout)

    def test_une_seconde_execution_s_arrete(self):
        with open(self.verrou, "w") as flux:
            fcntl.flock(flux, fcntl.LOCK_EX | fcntl.LOCK_NB)
            fait = self._prend()
        self.assertNotEqual(fait.returncode, 0)
        self.assertNotIn("tenu", fait.stdout)
        self.assertIn("déjà en cours", fait.stderr)

    def test_le_verrou_precede_tout_effet(self):
        corps = extraire_fonction("main")
        verrou = corps.index("take_lock")
        self.assertLess(corps.index("check_root"), verrou)
        for suite in ("install_packages", "download_pbf", "reconcile_leftovers"):
            self.assertLess(verrou, corps.index(suite), suite)

    def test_le_verrou_est_sous_run_reserve_a_root(self):
        """/run/lock est ouvert à tous (1777) : un autre compte y créerait le
        fichier et tiendrait le verrou. /run n'est inscriptible que par root."""
        with open(SCRIPT, encoding="utf-8") as flux:
            self.assertIn('GEO_LOCK_FILE="/run/erplibre-geocoder.lock"', flux.read())

    def test_un_verrou_existant_n_est_pas_tronque(self):
        with open(self.verrou, "w") as flux:
            flux.write("contenu\n")
        fait = self._prend()
        self.assertEqual(fait.returncode, 0, fait.stderr)
        with open(self.verrou) as flux:
            self.assertEqual(flux.read(), "contenu\n")

    def test_un_lien_symbolique_est_refuse(self):
        cible = os.path.join(self._dossier.name, "cible")
        with open(cible, "w") as flux:
            flux.write("contenu\n")
        os.symlink(cible, self.verrou)
        fait = self._prend()
        self.assertNotEqual(fait.returncode, 0)
        self.assertNotIn("tenu", fait.stdout)
        self.assertIn("lien symbolique", fait.stderr)
        with open(cible) as flux:
            self.assertEqual(flux.read(), "contenu\n")
        self.assertFalse(os.path.exists(self.verrou + ".stat"))

    def _mode(self):
        return os.stat(self.verrou).st_mode & 0o777

    def test_un_verrou_neuf_est_cree_en_0600(self):
        """flock(2) accepte un descripteur en lecture seule : un fichier
        lisible par tous laisserait un autre compte tenir le verrou. chmod
        neutralisé, seul l'umask de la création compte."""
        fait = jouer(
            ["take_lock"],
            "stat() { echo 0; }\nchmod() { :; }\numask 022\ntake_lock\numask\n",
            {"GEO_LOCK_FILE": self.verrou},
        )
        self.assertEqual(fait.returncode, 0, fait.stderr)
        self.assertEqual(self._mode(), 0o600)
        # L'umask de l'appelant est rendu après l'ouverture.
        self.assertEqual(fait.stdout.split()[-1], "0022")

    def test_un_verrou_laisse_en_0644_passe_en_0600(self):
        with open(self.verrou, "w") as flux:
            flux.write("contenu\n")
        os.chmod(self.verrou, 0o644)
        fait = self._prend()
        self.assertEqual(fait.returncode, 0, fait.stderr)
        self.assertEqual(self._mode(), 0o600)
        with open(self.verrou) as flux:
            self.assertEqual(flux.read(), "contenu\n")

    def test_un_verrou_d_un_autre_proprietaire_est_refuse(self):
        fait = self._prend(proprietaire="1000")
        self.assertNotEqual(fait.returncode, 0)
        self.assertNotIn("tenu", fait.stdout)
        self.assertIn("root", fait.stderr)

    @unittest.skipIf(os.geteuid() == 0, "le test tourne en root")
    def test_le_proprietaire_lu_est_celui_du_fichier_ouvert(self):
        """Sans bouchon, stat lit le fichier ouvert : il est au compte du test."""
        fait = jouer(
            ["take_lock"], "take_lock\necho tenu\n", {"GEO_LOCK_FILE": self.verrou}
        )
        self.assertNotEqual(fait.returncode, 0)
        self.assertNotIn("tenu", fait.stdout)
        self.assertIn("root", fait.stderr)


class TestAvantLImport(unittest.TestCase):
    def test_paire_tls_et_port_verifies_avant_le_telechargement(self):
        corps = extraire_fonction("main")
        for verification in ("check_tls_pair", "public_port_free"):
            self.assertLess(corps.index("install_packages"), corps.index(verification))
            self.assertLess(corps.index(verification), corps.index("download_pbf"))

    def test_le_port_public_est_reverifie_juste_avant_nginx(self):
        """L'import dure des heures : un autre service a pu prendre GEO_PORT.
        Un redémarrage de nginx échouerait alors et l'arrêterait."""
        corps = extraire_fonction("main")
        dernier = corps.rindex("public_port_free")
        self.assertLess(corps.index("swap_geocoder"), dernier)
        self.assertLess(dernier, corps.index("configure_nginx"))
        self.assertNotIn("nginx", corps[dernier : corps.index("configure_nginx")])

    def test_ss_et_openssl_sont_installes(self):
        bouchons = 'apt-get() { echo "apt-get $*"; }\nnginx() { :; }\ndocker() { :; }\n'
        vide = tempfile.mkdtemp()
        try:
            sans_ss = jouer(
                ["install_packages"],
                bouchons + 'PATH="%s"\ninstall_packages\n' % vide,
            )
            avec_ss = jouer(
                ["install_packages"],
                bouchons + 'ss() { :; }\nPATH="%s"\ninstall_packages\n' % vide,
            )
        finally:
            os.rmdir(vide)
        self.assertEqual(sans_ss.returncode, 0, sans_ss.stderr)
        installe = sans_ss.stdout.splitlines()[-1]
        self.assertIn(" iproute2", installe)
        self.assertIn(" openssl", installe)
        self.assertNotIn("iproute2", avec_ss.stdout)


class TestRestes(_AvecDocker):
    FONCTIONS = ["restore_precedent", "reconcile_leftovers"]

    def test_sans_restes_rien_n_est_renomme_ni_retire(self):
        fait = self._joue("reconcile_leftovers\n", FAUX_ANCIEN="vieux")
        self.assertEqual(fait.returncode, 0, fait.stderr)
        lignes = self._lignes()
        self.assertFalse(any(" rename " in ligne for ligne in lignes))
        self.assertFalse(any(" start " in ligne for ligne in lignes))
        self.assertFalse(any(" volume rm " in ligne for ligne in lignes))
        self.assertNotIn("docker rm -f erplibre-geocoder", lignes)

    def test_un_precedent_seul_reprend_sa_place(self):
        fait = self._joue("reconcile_leftovers\n", FAUX_PRECEDENT="1", FAUX_ANCIEN="")
        self.assertEqual(fait.returncode, 0, fait.stderr)
        lignes = self._lignes()
        renomme = lignes.index(
            "docker rename erplibre-geocoder-precedent erplibre-geocoder"
        )
        self.assertEqual(lignes[renomme + 1], "docker start erplibre-geocoder")

    def test_un_precedent_et_un_non_verifie_rend_le_precedent(self):
        fait = self._joue(
            "reconcile_leftovers\n", FAUX_PRECEDENT="1", FAUX_ANCIEN="neuf"
        )
        self.assertEqual(fait.returncode, 0, fait.stderr)
        lignes = self._lignes()
        ordre = [
            lignes.index("docker rm -f erplibre-geocoder"),
            lignes.index("docker rename erplibre-geocoder-precedent erplibre-geocoder"),
            lignes.index("docker start erplibre-geocoder"),
        ]
        self.assertEqual(ordre, sorted(ordre))
        self.assertFalse(
            any("rm" in ligne and "precedent" in ligne for ligne in lignes), lignes
        )

    def test_un_precedent_qui_ne_redemarre_pas_n_arrete_pas_le_script(self):
        fait = self._joue(
            "reconcile_leftovers\necho apres\n",
            FAUX_PRECEDENT="1",
            FAUX_START="echec",
        )
        self.assertEqual(fait.returncode, 0, fait.stderr)
        self.assertIn("ne redémarre pas", fait.stdout)
        self.assertIn("apres", fait.stdout)

    def test_les_volumes_orphelins_sont_retires_apres_l_import(self):
        orphelins = "erplibre-geocoder-zone-20260101000000 erplibre-geocoder-zone-20260102000000"
        fait = self._joue("reconcile_leftovers\n", FAUX_ORPHELINS=orphelins)
        self.assertEqual(fait.returncode, 0, fait.stderr)
        lignes = self._lignes()
        liste = next(i for i, ligne in enumerate(lignes) if " volume ls " in ligne)
        self.assertIn("--filter label=erplibre-geocoder", lignes[liste])
        self.assertIn("--filter dangling=true", lignes[liste])
        self.assertLess(lignes.index("docker rm -f erplibre-geocoder-import"), liste)
        self.assertEqual(
            [ligne for ligne in lignes if " volume rm " in ligne],
            ["docker volume rm " + nom for nom in orphelins.split()],
        )

    def test_main_reprend_les_restes_avant_le_dimensionnement(self):
        corps = extraire_fonction("main")
        self.assertLess(corps.index("reconcile_leftovers"), corps.index("check_sizing"))
        self.assertLess(
            corps.index("systemctl enable --now docker"),
            corps.index("reconcile_leftovers"),
        )


class TestResume(unittest.TestCase):
    def _resume(self, **changements):
        env = {
            "GEO_NAME": "region",
            "GEO_BASE_URL": "https://geo.example.org:8444",
            "GEO_ACCESS": "open",
            "GEO_SECRET": "",
            "GEO_SECRET_FILE": "/etc/erplibre-geocoder/secret",
            "SECRET_ETAT": "",
        }
        env.update(changements)
        fait = jouer(
            ["public_host", "public_path", "public_base", "print_summary"],
            "print_summary\n",
            env,
        )
        self.assertEqual(fait.returncode, 0, fait.stderr)
        return fait.stdout

    def test_un_secret_genere_est_affiche_une_fois_et_masque_par_todo(self):
        sys.path.insert(0, RACINE)
        from script.execute.execute import redact_secrets

        sortie = self._resume(
            GEO_ACCESS="secret", GEO_SECRET="D" * 43, SECRET_ETAT="genere"
        )
        self.assertEqual(sortie.count("D" * 43), 1)
        self.assertIn("GEO_SECRET=" + "D" * 43, sortie)
        self.assertNotIn("D" * 43, redact_secrets(sortie))
        self.assertIn("sudo cat /etc/erplibre-geocoder/secret", sortie)
        self.assertIn("X-Geocoder-Key", sortie)

    def test_un_secret_conserve_n_est_pas_affiche(self):
        sortie = self._resume(
            GEO_ACCESS="secret", GEO_SECRET="D" * 43, SECRET_ETAT="conserve"
        )
        self.assertNotIn("D" * 43, sortie)
        self.assertIn("sudo cat /etc/erplibre-geocoder/secret", sortie)

    def test_l_url_a_coller_finit_par_une_barre(self):
        """L'application y ajoute « search » et « reverse »."""
        sortie = self._resume(GEO_BASE_URL="https://example.org/geo")
        self.assertIn("https://example.org/geo/\n", sortie)
        self.assertIn("region", sortie)
        self.assertIn("open", sortie)
        self.assertNotIn("X-Geocoder-Key", sortie)


class TestMd5(unittest.TestCase):
    """L'extrait téléchargé est comparé au .md5 publié à côté de lui."""

    URL = "https://download.example.org/zone-latest.osm.pbf"
    PBF = "extrait de zone factice"
    # telecharger simulé : le .md5 rend FAUX_MD5 (absent : échec, comme un
    # 404), puis FAUX_MD5_ENSUITE dès la seconde demande s'il est donné ;
    # l'extrait rend FAUX_PBF ; chaque URL demandée est notée.
    BOUCHON = r"""
telecharger() {
  local sortie="" url=""
  while [ $# -gt 0 ]; do
    case "$1" in
      -o) sortie="$2"; shift 2 ;;
      --retry) shift 2 ;;
      -*) shift ;;
      *) url="$1"; shift ;;
    esac
  done
  echo "$url" >>"$JOURNAL"
  case "$url" in
    *.md5)
      [ -n "${FAUX_MD5+x}" ] || return 22
      if [ -n "${FAUX_MD5_ENSUITE+x}" ] && [ "$(grep -c '[.]md5$' "$JOURNAL")" -ge 2 ]; then
        printf '%s\n' "$FAUX_MD5_ENSUITE" >"$sortie"
      else
        printf '%s\n' "$FAUX_MD5" >"$sortie"
      fi
      ;;
    *) printf '%s' "$FAUX_PBF" >"$sortie" ;;
  esac
}
"""

    def setUp(self):
        self._dossier = tempfile.TemporaryDirectory()
        self.journal = os.path.join(self._dossier.name, "journal")
        self.pbf = os.path.join(self._dossier.name, "zone", "zone.osm.pbf")
        os.makedirs(os.path.dirname(self.pbf))

    def tearDown(self):
        self._dossier.cleanup()

    def _telecharge(self, **changements):
        env = {
            "JOURNAL": self.journal,
            "GEO_PBF_URL": self.URL,
            "FAUX_PBF": self.PBF,
        }
        env.update(changements)
        return jouer(
            ["fetch_md5", "download_pbf"],
            self.BOUCHON + 'download_pbf "$PBF"\n',
            dict(env, PBF=self.pbf),
        )

    def _demandes(self):
        with open(self.journal) as flux:
            return flux.read().splitlines()

    def _reste(self):
        return sorted(os.listdir(os.path.dirname(self.pbf)))

    def test_une_somme_juste_installe_l_extrait(self):
        somme = hashlib.md5(self.PBF.encode()).hexdigest()
        fait = self._telecharge(FAUX_MD5=somme.upper() + "  zone-latest.osm.pbf")
        self.assertEqual(fait.returncode, 0, fait.stderr)
        with open(self.pbf) as flux:
            self.assertEqual(flux.read(), self.PBF)
        self.assertEqual(self._reste(), ["zone.osm.pbf"])
        self.assertEqual(self._demandes(), [self.URL + ".md5", self.URL])
        self.assertNotIn("non vérifiée", fait.stdout + fait.stderr)

    def test_une_somme_fausse_retente_une_fois_puis_refuse(self):
        with open(self.pbf, "w") as flux:
            flux.write("extrait précédent")
        fait = self._telecharge(FAUX_MD5="0" * 32 + "  zone-latest.osm.pbf")
        self.assertNotEqual(fait.returncode, 0)
        self.assertIn("md5", fait.stderr)
        self.assertEqual(self._demandes().count(self.URL), 2)
        self.assertEqual(self._demandes().count(self.URL + ".md5"), 2)
        with open(self.pbf) as flux:
            self.assertEqual(flux.read(), "extrait précédent")
        self.assertEqual(self._reste(), ["zone.osm.pbf"])

    def test_une_somme_fausse_puis_juste_installe_l_extrait(self):
        """Un extrait « -latest » remplacé entre son .md5 et lui : le couple
        retenté, .md5 compris, concorde."""
        with open(self.pbf, "w") as flux:
            flux.write("extrait précédent")
        somme = hashlib.md5(self.PBF.encode()).hexdigest()
        fait = self._telecharge(
            FAUX_MD5="0" * 32 + "  zone-latest.osm.pbf",
            FAUX_MD5_ENSUITE=somme + "  zone-latest.osm.pbf",
        )
        self.assertEqual(fait.returncode, 0, fait.stderr)
        self.assertEqual(
            self._demandes(), [self.URL + ".md5", self.URL, self.URL + ".md5", self.URL]
        )
        self.assertIn("essai 1 sur 2", fait.stdout)
        with open(self.pbf) as flux:
            self.assertEqual(flux.read(), self.PBF)
        self.assertEqual(self._reste(), ["zone.osm.pbf"])

    def test_sans_md5_publie_le_dit_et_continue(self):
        fait = self._telecharge()
        self.assertEqual(fait.returncode, 0, fait.stderr)
        self.assertIn("non vérifiée", fait.stdout + fait.stderr)
        self.assertEqual(self._reste(), ["zone.osm.pbf"])

    def test_un_md5_illisible_compte_comme_absent(self):
        fait = self._telecharge(FAUX_MD5="<html>")
        self.assertEqual(fait.returncode, 0, fait.stderr)
        self.assertIn("non vérifiée", fait.stdout + fait.stderr)
        self.assertEqual(self._reste(), ["zone.osm.pbf"])


class TestCarteIntacte(unittest.TestCase):
    def test_les_fichiers_de_la_carte_ne_sont_que_lus(self):
        with open(SCRIPT, encoding="utf-8") as flux:
            lignes = flux.read().splitlines()
        interdits = (">", "rm ", "mv ", "ln ", "cp ", "chmod", "chown", "sed -i")
        fautives = [
            ligne
            for ligne in lignes
            if re.search(r"\bMAP_(DATA_ROOT|NGINX_CONF)\b", ligne)
            and not ligne.lstrip().startswith("#")
            and not re.match(r"^MAP_(DATA_ROOT|NGINX_CONF)=", ligne)
            and any(mot in ligne for mot in interdits)
        ]
        self.assertEqual(fautives, [])


class TestImage(unittest.TestCase):
    def test_l_image_est_figee_par_empreinte(self):
        with open(SCRIPT, encoding="utf-8") as flux:
            texte = flux.read()
        valeur = re.search(r'(?m)^NOMINATIM_IMAGE="([^"]*)"$', texte).group(1)
        # Empreinte Docker Hub de l'étiquette 5.3.3 : la changer est un choix.
        self.assertEqual(
            valeur,
            "mediagis/nominatim:5.3.3@sha256:"
            "168c30e20fbba0c2e8199fca7a8aa2640e8cc1a62f8b05b1958897796fdb38f1",
        )


class TestSyntaxe(unittest.TestCase):
    def test_bash_n(self):
        fait = subprocess.run(["bash", "-n", SCRIPT], capture_output=True, text=True)
        self.assertEqual(fait.returncode, 0, fait.stderr)


if __name__ == "__main__":
    sys.exit(not unittest.main(exit=False).result.wasSuccessful())
