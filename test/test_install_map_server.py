#!/usr/bin/env python3
# © 2026 TechnoLibre (http://www.technolibre.ca)
# License AGPL-3.0 or later (http://www.gnu.org/licenses/agpl)
"""L'installateur du serveur de cartes : ce qu'il refuse et ce qu'il ecrit.

Le script entier exige root, telecharge des gigaoctets et installe des
services : on en extrait les decisions, des fonctions shell qui ne dependent
que de leur environnement, et on les joue dans un bac a sable. Rien n'est
telecharge ni installe ici.
"""

import hashlib
import json
import os
import re
import subprocess
import sys
import tempfile
import unittest

RACINE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SCRIPT = os.path.join(RACINE, "script/install/install_map_server.sh")

ENTETE = 'set -e\nlog() { echo "$*"; }\ndie() { echo "ERREUR: $*" >&2; exit 1; }\n'


def extraire_fonction(nom):
    """Rend la fonction shell demandee, seule, executable dans un bac a sable."""
    with open(SCRIPT, encoding="utf-8") as flux:
        texte = flux.read()
    debut = texte.index("\n%s() {" % nom) + 1
    fin = texte.index("\n}\n", debut) + 3
    return texte[debut:fin]


def jouer(fonctions, appel, environnement=None):
    """Joue `appel` apres avoir defini `fonctions`, sous l'env donne."""
    enveloppe = ENTETE + "".join(extraire_fonction(f) for f in fonctions) + appel
    env = dict(os.environ)
    for cle in list(env):
        if cle.startswith(("MAP_", "OSRM_")):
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
    def setUp(self):
        self._dossier = tempfile.TemporaryDirectory()
        self.dossier = self._dossier.name
        self.cert = os.path.join(self.dossier, "cartes.crt")
        self.cle = os.path.join(self.dossier, "cartes.key")
        for chemin in (self.cert, self.cle):
            with open(chemin, "w") as flux:
                flux.write("factice\n")

    def tearDown(self):
        self._dossier.cleanup()

    def _valide(self, **changements):
        env = {
            "MAP_PBF_URL": "https://download.example.org/region-latest.osm.pbf",
            "MAP_NAME": "region",
            "MAP_BASE_URL": "https://cartes.example.org:8443",
            "MAP_PORT": "8443",
            "MAP_WITH_OSRM": "0",
            "OSRM_PROFILES": "car foot",
            "MAP_CERT_FILE": self.cert,
            "MAP_KEY_FILE": self.cle,
            "MAP_BEHIND_PROXY": "0",
        }
        env.update(changements)
        return jouer(["osrm_port", "validate_inputs"], "validate_inputs\n", env)

    def test_un_jeu_valide_passe(self):
        fait = self._valide()
        self.assertEqual(fait.returncode, 0, fait.stderr)

    def test_derriere_un_proxy_sans_certificat_passe(self):
        fait = self._valide(MAP_CERT_FILE="", MAP_KEY_FILE="", MAP_BEHIND_PROXY="1")
        self.assertEqual(fait.returncode, 0, fait.stderr)

    def test_un_nom_qui_remonte_l_arborescence_est_refuse(self):
        """Le nom entre dans des chemins : « ../x » ecrirait hors du dossier."""
        for nom in ("../x", "a/b", "..", "Region", ""):
            fait = self._valide(MAP_NAME=nom)
            self.assertNotEqual(fait.returncode, 0, nom)
            self.assertIn("MAP_NAME", fait.stderr)

    def test_une_base_http_est_refusee(self):
        """L'application n'accepte que des sources https, certificat ou non."""
        fait = self._valide(MAP_BASE_URL="http://cartes.example.org:8443")
        self.assertNotEqual(fait.returncode, 0)
        self.assertIn("https://", fait.stderr)

    def test_un_extrait_http_est_refuse(self):
        """Un extrait en clair se remplace en route, et Planetiler le lit en root."""
        fait = self._valide(MAP_PBF_URL="http://download.example.org/region.osm.pbf")
        self.assertNotEqual(fait.returncode, 0)
        self.assertIn("MAP_PBF_URL", fait.stderr)
        self.assertIn("https://", fait.stderr)

    def test_ni_certificat_ni_proxy_est_refuse(self):
        fait = self._valide(MAP_CERT_FILE="", MAP_KEY_FILE="")
        self.assertNotEqual(fait.returncode, 0)
        self.assertIn("MAP_BEHIND_PROXY", fait.stderr)

    def test_un_certificat_introuvable_est_refuse(self):
        fait = self._valide(MAP_CERT_FILE=os.path.join(self.dossier, "absent.crt"))
        self.assertNotEqual(fait.returncode, 0)
        self.assertIn("absent.crt", fait.stderr)

    def test_un_profil_osrm_inconnu_est_refuse(self):
        fait = self._valide(MAP_WITH_OSRM="1", OSRM_PROFILES="car avion")
        self.assertNotEqual(fait.returncode, 0)
        self.assertIn("avion", fait.stderr)


class TestRenderNginxConf(unittest.TestCase):
    FONCTIONS = ["public_host", "public_path", "osrm_port", "render_nginx_conf"]

    def _conf(self, **changements):
        env = {
            "MAP_BASE_URL": "https://cartes.example.org:8443",
            "MAP_PORT": "8443",
            "MAP_WITH_OSRM": "0",
            "OSRM_PROFILES": "car foot",
            "MAP_CERT_FILE": "/etc/ssl/cartes.crt",
            "MAP_KEY_FILE": "/etc/ssl/cartes.key",
            "MAP_BEHIND_PROXY": "0",
            "WEB_ROOT": "/var/www/erplibre-map",
        }
        env.update(changements)
        fait = jouer(self.FONCTIONS, "render_nginx_conf\n", env)
        self.assertEqual(fait.returncode, 0, fait.stderr)
        return fait.stdout

    def test_sans_osrm_aucune_route(self):
        conf = self._conf()
        self.assertNotIn("/route/", conf)
        self.assertIn("Access-Control-Allow-Origin", conf)
        self.assertIn("Range", conf)
        self.assertIn("location /tiles/", conf)
        self.assertIn("proxy_pass http://127.0.0.1:3000/;", conf)
        for chemin in ("/styles/", "/fonts/", "/sprites/"):
            self.assertIn("location %s" % chemin, conf)

    def test_avec_osrm_une_route_par_profil(self):
        conf = self._conf(MAP_WITH_OSRM="1")
        self.assertIn("Access-Control-Allow-Origin", conf)
        voiture = conf.index("location /route/car/")
        pied = conf.index("location /route/foot/")
        self.assertIn(
            "proxy_pass http://127.0.0.1:5000/;",
            conf[voiture : conf.index("}", voiture)],
        )
        self.assertIn(
            "proxy_pass http://127.0.0.1:5001/;", conf[pied : conf.index("}", pied)]
        )

    def test_tls_direct_ou_derriere_un_proxy(self):
        direct = self._conf()
        self.assertIn("listen 8443 ssl;", direct)
        self.assertIn("ssl_certificate /etc/ssl/cartes.crt;", direct)
        proxy = self._conf(MAP_CERT_FILE="", MAP_KEY_FILE="", MAP_BEHIND_PROXY="1")
        self.assertIn("listen 8443;", proxy)
        self.assertNotIn("ssl_certificate", proxy)

    def test_une_seule_entete_cors_par_reponse(self):
        """Martin et OSRM posent la leur : nginx doit les masquer."""
        conf = self._conf(MAP_WITH_OSRM="1")
        self.assertEqual(
            conf.count("proxy_hide_header Access-Control-Allow-Origin;"),
            conf.count("proxy_pass "),
        )


class TestPrefixeDeChemin(unittest.TestCase):
    """Une base a prefixe de chemin : nginx sert les URLs que le style publie."""

    BASE = "https://example.org/cartes/"

    def _conf(self, **changements):
        env = {
            "MAP_BASE_URL": self.BASE,
            "MAP_PORT": "8443",
            "MAP_WITH_OSRM": "1",
            "OSRM_PROFILES": "car foot",
            "MAP_CERT_FILE": "/etc/ssl/cartes.crt",
            "MAP_KEY_FILE": "/etc/ssl/cartes.key",
            "MAP_BEHIND_PROXY": "0",
            "WEB_ROOT": "/var/www/erplibre-map",
        }
        env.update(changements)
        fait = jouer(
            ["public_host", "public_path", "osrm_port", "render_nginx_conf"],
            "render_nginx_conf\n",
            env,
        )
        self.assertEqual(fait.returncode, 0, fait.stderr)
        return fait.stdout

    def _locations(self, conf):
        return [
            ligne.split()[1]
            for ligne in conf.splitlines()
            if ligne.strip().startswith("location ")
        ]

    def test_les_locations_portent_le_prefixe(self):
        conf = self._conf()
        attendues = ["/"] + [
            "/cartes/%s/" % chemin
            for chemin in (
                "tiles",
                "styles",
                "fonts",
                "sprites",
                "route/car",
                "route/foot",
            )
        ]
        self.assertEqual(sorted(self._locations(conf)), sorted(attendues))
        # Le proxy_pass finit par « / » : Martin et OSRM recoivent le chemin
        # sans le prefixe.
        tuiles = conf.index("location /cartes/tiles/")
        self.assertIn(
            "proxy_pass http://127.0.0.1:3000/;",
            conf[tuiles : conf.index("}", tuiles)],
        )
        styles = conf.index("location /cartes/styles/")
        self.assertIn(
            "alias /var/www/erplibre-map/styles/;",
            conf[styles : conf.index("}", styles)],
        )

    def test_derriere_un_proxy_le_prefixe_est_servi_aussi(self):
        conf = self._conf(MAP_CERT_FILE="", MAP_KEY_FILE="", MAP_BEHIND_PROXY="1")
        self.assertIn("location /cartes/tiles/", conf)
        self.assertNotIn("location /tiles/", conf)

    def test_chaque_url_du_style_tombe_dans_une_location(self):
        fait = jouer(
            ["public_host", "public_path", "public_base"],
            "public_base\n",
            {"MAP_BASE_URL": "https://example.org//cartes//"},
        )
        self.assertEqual(fait.returncode, 0, fait.stderr)
        base = fait.stdout.strip()
        self.assertEqual(base, "https://example.org/cartes")
        sys.path.insert(0, os.path.join(RACINE, "script/install"))
        try:
            from map_style_rewrite import rewrite_style
        finally:
            sys.path.pop(0)
        style = rewrite_style(
            {
                "version": 8,
                "sources": {"openmaptiles": {"type": "vector", "url": "x"}},
                "glyphs": "x",
                "sprite": "x",
                "layers": [],
            },
            base,
            "region",
        )
        # « / » ne sert qu'un 404 : elle ne compte pas.
        locations = [
            lieu
            for lieu in self._locations(self._conf(MAP_BASE_URL=base))
            if lieu != "/"
        ]
        for url in (
            style["sources"]["openmaptiles"]["url"],
            style["glyphs"],
            style["sprite"] + ".json",
            base + "/styles/region.json",
        ):
            chemin = url[len("https://example.org") :]
            self.assertTrue(
                any(chemin.startswith(lieu) for lieu in locations),
                "%s ne tombe dans aucune location %s" % (chemin, locations),
            )


class TestRenderMartin(unittest.TestCase):
    def test_l_unite_lit_la_configuration(self):
        fait = jouer(
            ["render_martin_unit"],
            "render_martin_unit\n",
            {"MARTIN_BIN": "/usr/local/bin/martin", "CONFIG_DIR": "/etc/erplibre-map"},
        )
        self.assertEqual(fait.returncode, 0, fait.stderr)
        self.assertIn(
            "ExecStart=/usr/local/bin/martin --config /etc/erplibre-map/martin.yaml",
            fait.stdout,
        )
        self.assertIn("WantedBy=multi-user.target", fait.stdout)

    def test_la_configuration_liste_les_cartes_publiees_seulement(self):
        """Une construction en cours, dans build/, n'est pas servie."""
        with tempfile.TemporaryDirectory() as racine:
            for chemin in ("region/region.pmtiles", "autre/autre.pmtiles"):
                os.makedirs(
                    os.path.dirname(os.path.join(racine, chemin)), exist_ok=True
                )
                open(os.path.join(racine, chemin), "w").close()
            os.makedirs(os.path.join(racine, "neuve/build"))
            open(os.path.join(racine, "neuve/build/neuve.pmtiles"), "w").close()
            fait = jouer(
                ["public_path", "render_martin_config"],
                "render_martin_config\n",
                {
                    "MAP_DATA_ROOT": racine,
                    "MAP_BASE_URL": "https://example.org/cartes/",
                },
            )
        self.assertEqual(fait.returncode, 0, fait.stderr)
        self.assertIn("listen_addresses: 127.0.0.1:3000", fait.stdout)
        self.assertIn("base_path: /cartes/tiles", fait.stdout)
        self.assertIn('"region": %s/region/region.pmtiles' % racine, fait.stdout)
        self.assertIn('"autre": %s/autre/autre.pmtiles' % racine, fait.stdout)
        # La racine temporaire est retirée avant la recherche : son nom
        # aléatoire peut contenir « neuve », ce qui ferait échouer le test au
        # hasard, alors que toute autre mention de la carte en construction,
        # entrée ou chemin, reste refusée.
        self.assertNotIn("neuve", fait.stdout.replace(racine, "<racine>"))


class TestPublishPmtiles(unittest.TestCase):
    def _jouer(self, contenu_tmp):
        with tempfile.TemporaryDirectory() as dossier:
            tmp = os.path.join(dossier, "build", "region.pmtiles")
            final = os.path.join(dossier, "region.pmtiles")
            os.makedirs(os.path.dirname(tmp))
            with open(final, "w") as flux:
                flux.write("ancienne carte")
            if contenu_tmp is not None:
                with open(tmp, "w") as flux:
                    flux.write(contenu_tmp)
            fait = jouer(
                ["publish_pmtiles"], 'publish_pmtiles "%s" "%s"\n' % (tmp, final)
            )
            with open(final) as flux:
                return fait, flux.read(), os.path.exists(tmp)

    def test_une_construction_vide_laisse_l_ancienne_carte(self):
        """Elle continue d'etre servie tant que la nouvelle n'est pas complete."""
        fait, servie, _ = self._jouer("")
        self.assertNotEqual(fait.returncode, 0)
        self.assertEqual(servie, "ancienne carte")

    def test_une_construction_absente_laisse_l_ancienne_carte(self):
        fait, servie, _ = self._jouer(None)
        self.assertNotEqual(fait.returncode, 0)
        self.assertEqual(servie, "ancienne carte")

    def test_une_construction_complete_remplace_l_ancienne(self):
        fait, servie, reste = self._jouer("nouvelle carte")
        self.assertEqual(fait.returncode, 0, fait.stderr)
        self.assertEqual(servie, "nouvelle carte")
        self.assertFalse(reste)


class TestStyleAssets(unittest.TestCase):
    def test_polices_et_sprites_viennent_des_urls_du_style(self):
        style = {
            "version": 8,
            "glyphs": "https://tiles.example.net/fonts/{fontstack}/{range}.pbf",
            "sprite": "https://tiles.example.net/sprites/v1/liberty",
            "sources": {},
            "layers": [
                {
                    "id": "a",
                    "type": "symbol",
                    "layout": {"text-font": ["Noto Sans Bold"]},
                },
                {
                    "id": "b",
                    "type": "symbol",
                    "layout": {"text-font": ["Noto Sans Bold"]},
                },
            ],
        }
        with tempfile.TemporaryDirectory() as dossier:
            chemin = os.path.join(dossier, "style.json")
            with open(chemin, "w") as flux:
                json.dump(style, flux)
            fait = jouer(
                ["list_style_assets"],
                'list_style_assets "%s"\n' % chemin,
                {
                    "SCRIPT_DIR": os.path.join(RACINE, "script/install"),
                    "MAP_NAME": "region",
                    "STYLE_SOURCE_URL": "https://tiles.example.net/styles/liberty",
                },
            )
        self.assertEqual(fait.returncode, 0, fait.stderr)
        lignes = fait.stdout.splitlines()
        base = "https://tiles.example.net"
        self.assertEqual(
            lignes,
            [
                "fonts/Noto Sans Bold/0-255.pbf\t%s/fonts/Noto%%20Sans%%20Bold/0-255.pbf"
                % base,
                "fonts/Noto Sans Bold/256-511.pbf\t%s/fonts/Noto%%20Sans%%20Bold/256-511.pbf"
                % base,
                "sprites/region.json\t%s/sprites/v1/liberty.json" % base,
                "sprites/region.png\t%s/sprites/v1/liberty.png" % base,
                "sprites/region@2x.json\t%s/sprites/v1/liberty@2x.json" % base,
                "sprites/region@2x.png\t%s/sprites/v1/liberty@2x.png" % base,
            ],
        )


class TestStyleAssetsRefuses(unittest.TestCase):
    """Le style vient du réseau : ses URLs ne choisissent ni l'hôte ni le chemin."""

    GLYPHS = "https://tiles.example.net/fonts/{fontstack}/{range}.pbf"
    SPRITE = "https://tiles.example.net/sprites/v1/liberty"

    def _lister(self, glyphs=GLYPHS, sprite=SPRITE, pile="Noto Sans Bold"):
        style = {
            "version": 8,
            "glyphs": glyphs,
            "sprite": sprite,
            "sources": {},
            "layers": [{"id": "a", "type": "symbol", "layout": {"text-font": [pile]}}],
        }
        with tempfile.TemporaryDirectory() as dossier:
            chemin = os.path.join(dossier, "style.json")
            with open(chemin, "w") as flux:
                json.dump(style, flux)
            return jouer(
                ["list_style_assets"],
                'list_style_assets "%s"\n' % chemin,
                {
                    "SCRIPT_DIR": os.path.join(RACINE, "script/install"),
                    "MAP_NAME": "region",
                    "STYLE_SOURCE_URL": "https://tiles.example.net/styles/liberty",
                },
            )

    def _refuse(self, fait, *attendus):
        self.assertNotEqual(fait.returncode, 0, fait.stdout)
        self.assertEqual(fait.stdout, "", "rien ne doit etre liste")
        for attendu in attendus:
            self.assertIn(attendu, fait.stderr)

    def test_un_saut_de_ligne_dans_sprite_ou_glyphs_est_refuse(self):
        """Un \n ou un \t fabriquerait une ligne « <chemin>\t<url> » de plus."""
        injecte = (
            "https://tiles.example.net/sprites/x\n"
            "../../../etc/cron.d/piege\thttps://piege.example.com/p#"
        )
        self._refuse(self._lister(sprite=injecte), "sprite")
        self._refuse(self._lister(glyphs=injecte + "{fontstack}/{range}.pbf"), "glyphs")
        self._refuse(self._lister(sprite=self.SPRITE + "\tx"), "sprite")

    def test_une_pile_portant_un_caractere_de_controle_est_refusee(self):
        for pile in ("Noto\tSans", "Noto\nSans", "Noto\x7fSans"):
            self._refuse(self._lister(pile=pile), "pile")

    def test_un_schema_autre_que_https_est_refuse(self):
        for url in (
            "file:///etc/shadow#",
            "http://tiles.example.net/sprites/v1/liberty",
            "gopher://tiles.example.net:6379/_x",
            "ftp://tiles.example.net/x",
        ):
            self._refuse(
                self._lister(sprite=url), "sprite", "https://tiles.example.net/"
            )
        self._refuse(
            self._lister(glyphs="file:///etc/shadow#{fontstack}/{range}.pbf"),
            "glyphs",
        )

    def test_un_hote_etranger_est_refuse(self):
        for url in (
            "https://piege.example.com/sprites/x",
            "https://169.254.169.254/latest/meta-data/x",
            "https://tiles.example.net.piege.example.com/x",
            "https://tiles.example.net@piege.example.com/x",
            "https://tiles.example.net:8443/x",
            "//tiles.example.net/x",
        ):
            self._refuse(self._lister(sprite=url), "sprite")
        self._refuse(
            self._lister(glyphs="https://piege.example.com/{fontstack}/{range}.pbf"),
            "glyphs",
        )


# Remplace telecharger : note ses arguments et écrit « contenu » dans -o.
FAUX_TELECHARGER = """
telecharger() {
    echo "$*" >>"$JOURNAL"
    local sortie=""
    while [ $# -gt 0 ]; do
        [ "$1" = "-o" ] && sortie="$2"
        shift
    done
    [ -n "$sortie" ] && printf contenu >"$sortie"
    return 0
}
"""


class TestDownloadStyleAssets(unittest.TestCase):
    """Le garde shell : chaque chemin reste sous WEB_ROOT, rien sans lui."""

    def setUp(self):
        self._dossier = tempfile.TemporaryDirectory()
        self.dossier = self._dossier.name
        self.web = os.path.join(self.dossier, "www")
        os.makedirs(self.web)
        self.journal = os.path.join(self.dossier, "journal")
        open(self.journal, "w").close()

    def tearDown(self):
        self._dossier.cleanup()

    def _jouer(self, lignes):
        tsv = os.path.join(self.dossier, "assets.tsv")
        with open(tsv, "w", encoding="utf-8") as flux:
            flux.write("".join("%s\t%s\n" % ligne for ligne in lignes))
        enveloppe = ENTETE + extraire_fonction("download_style_assets")
        enveloppe += FAUX_TELECHARGER + 'download_style_assets "%s"\n' % tsv
        env = dict(os.environ, WEB_ROOT=self.web, JOURNAL=self.journal)
        fait = subprocess.run(
            ["bash", "-c", enveloppe], capture_output=True, text=True, env=env
        )
        with open(self.journal) as flux:
            return fait, flux.read().splitlines()

    def test_les_chemins_attendus_sont_ecrits_sans_redirection(self):
        fait, appels = self._jouer(
            [
                ("fonts/Noto Sans Bold/0-255.pbf", "https://tiles.example.net/a"),
                ("sprites/region@2x.png", "https://tiles.example.net/b"),
            ]
        )
        self.assertEqual(fait.returncode, 0, fait.stderr)
        self.assertEqual(len(appels), 2)
        for appel in appels:
            self.assertIn("--max-redirs 0", appel)
        for chemin in ("fonts/Noto Sans Bold/0-255.pbf", "sprites/region@2x.png"):
            with open(os.path.join(self.web, chemin)) as flux:
                self.assertEqual(flux.read(), "contenu")

    def test_un_chemin_hors_de_web_root_arrete_tout_avant_le_moindre_telechargement(
        self,
    ):
        for dest in (
            "../../../etc/cron.d/piege",
            "fonts/../../piege/0-255.pbf",
            "fonts/../0-255.pbf",
            "fonts/.cache/0-255.pbf",
            "/etc/cron.d/piege",
            "sprites/../piege.json",
            "styles/region.json",
            "fonts/a/b/0-255.pbf",
        ):
            fait, appels = self._jouer(
                [
                    ("sprites/region.json", "https://tiles.example.net/b"),
                    (dest, "https://tiles.example.net/a"),
                ]
            )
            self.assertNotEqual(fait.returncode, 0, dest)
            self.assertIn(dest, fait.stderr)
            self.assertEqual(appels, [], dest)
            self.assertEqual(os.listdir(self.web), [], dest)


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
        ]
        self.assertEqual(appels, [])


class TestBuildTiles(unittest.TestCase):
    """Planetiler est figé à une version, vérifiée par son empreinte."""

    FAUX_JAVA = 'java() { echo "java $*" >>"$JOURNAL"; }\n'

    def _jouer(self, empreinte):
        with tempfile.TemporaryDirectory() as dossier:
            journal = os.path.join(dossier, "journal")
            open(journal, "w").close()
            cache = os.path.join(dossier, "cache")
            enveloppe = (
                ENTETE
                + extraire_fonction("build_tiles")
                + FAUX_TELECHARGER
                + self.FAUX_JAVA
                + 'build_tiles "%s/region.osm.pbf" "%s/build/region.pmtiles"\n'
                % (dossier, dossier)
            )
            env = dict(
                os.environ,
                JOURNAL=journal,
                PLANETILER_DIR=cache,
                PLANETILER_VERSION="v0.0.1",
                PLANETILER_SHA256=empreinte,
            )
            fait = subprocess.run(
                ["bash", "-c", enveloppe], capture_output=True, text=True, env=env
            )
            with open(journal) as flux:
                appels = flux.read().splitlines()
            jars = sorted(f for f in os.listdir(cache) if f.endswith(".jar"))
            return fait, appels, jars

    def test_un_jar_dont_l_empreinte_differe_n_est_ni_garde_ni_lance(self):
        fait, appels, jars = self._jouer("0" * 64)
        self.assertNotEqual(fait.returncode, 0)
        self.assertIn("empreinte", fait.stderr.lower())
        self.assertEqual([a for a in appels if a.startswith("java")], [])
        self.assertEqual(jars, [])

    def test_un_jar_conforme_est_lance_depuis_sa_version(self):
        import hashlib

        empreinte = hashlib.sha256(b"contenu").hexdigest()
        fait, appels, jars = self._jouer(empreinte)
        self.assertEqual(fait.returncode, 0, fait.stderr)
        self.assertIn("releases/download/v0.0.1/planetiler.jar", appels[0])
        self.assertEqual(jars, ["planetiler-v0.0.1.jar"])
        self.assertTrue(appels[-1].startswith("java -jar "), appels)
        self.assertIn("planetiler-v0.0.1.jar", appels[-1])

    def test_la_version_figee_est_celle_que_java_21_execute(self):
        """Planetiler 0.11 et suivants exigent Java 25 ; le script installe 21."""
        with open(SCRIPT, encoding="utf-8") as flux:
            texte = flux.read()
        self.assertNotIn("releases/latest", texte)
        self.assertIn('PLANETILER_VERSION="v0.10.2"', texte)
        self.assertIn("openjdk-21-jre-headless", texte)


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
            "MAP_PBF_URL": self.URL,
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

    def test_le_flux_principal_passe_par_download_pbf(self):
        corps = extraire_fonction("main")
        self.assertIn('download_pbf "$pbf"', corps)
        self.assertNotIn("telecharger", corps)
        self.assertNotIn("MAP_PBF_URL", corps)
        # download_pbf télécharge par telecharger, restreint à https, jamais
        # par curl directement.
        for ligne in extraire_fonction("download_pbf").splitlines():
            self.assertNotIn("curl", ligne)


class TestSyntaxe(unittest.TestCase):
    def test_bash_n(self):
        fait = subprocess.run(["bash", "-n", SCRIPT], capture_output=True, text=True)
        self.assertEqual(fait.returncode, 0, fait.stderr)


if __name__ == "__main__":
    sys.exit(not unittest.main(exit=False).result.wasSuccessful())
