#!/usr/bin/env python3
# © 2026 TechnoLibre (http://www.technolibre.ca)
# License AGPL-3.0 or later (http://www.gnu.org/licenses/agpl)
"""L'entrée Deploy du géocodeur Nominatim (install_geocoder.sh).

Frontière : ce fichier pose les questions, compose la commande et la lance.
Des fichiers du serveur de cartes, il ne fait que LIRE deux choses, pour
proposer de les reprendre : l'extrait de la région de même nom et les
chemins du certificat de son site nginx. Il n'écrit rien lui-même ; la
validation des réponses appartient au script, qui refuse avant d'écrire.

Un secret saisi voyage par l'environnement (sudo --preserve-env=GEO_SECRET),
jamais dans la commande : elle est affichée, journalisée, et visible dans la
liste des processus le temps de l'import.
"""

import os
import re
import shlex

from script.todo.todo_i18n import t

# Ce que pose install_map_server.sh, lu seulement. Constantes du module : les
# tests les remplacent par un dossier temporaire.
MAP_DATA_ROOT = "/var/lib/erplibre-map"
MAP_NGINX_CONF = "/etc/nginx/conf.d/erplibre-map.conf"

# Où install_geocoder.sh garde le secret partagé, réservé à root.
GEO_SECRET_FILE = "/etc/erplibre-geocoder/secret"

ACCESS_MODES = ("open", "secret", "allowlist")

_NOM = re.compile(r"[a-z0-9_-]+")
_CERT = re.compile(r"^\s*ssl_certificate\s+([^\s;]+)\s*;", re.MULTILINE)
_CLE = re.compile(r"^\s*ssl_certificate_key\s+([^\s;]+)\s*;", re.MULTILINE)


def map_extract_path(name: str, data_root: str = MAP_DATA_ROOT) -> str | None:
    """Le chemin de l'extrait du serveur de cartes nommé `name`.

    Rend None quand le nom sort de [a-z0-9_-]+ (aucun chemin n'est composé
    avec « .. » ou « / »), quand le fichier manque, est vide ou illisible.
    """
    if not _NOM.fullmatch(name):
        return None
    chemin = os.path.join(data_root, name, f"{name}.osm.pbf")
    try:
        if os.path.isfile(chemin) and os.path.getsize(chemin) > 0:
            return chemin
    except OSError:
        pass
    return None


def map_server_tls_paths(
    conf_path: str = MAP_NGINX_CONF,
) -> tuple[str, str] | None:
    """(ssl_certificate, ssl_certificate_key) du site nginx de la carte.

    Rend None quand l'une des deux lignes manque (serveur de cartes derrière
    un mandataire TLS) ou que le fichier ne se lit pas.
    """
    try:
        with open(conf_path, encoding="utf-8") as f:
            texte = f.read()
    except OSError:
        return None
    cert = _CERT.search(texte)
    cle = _CLE.search(texte)
    if not cert or not cle:
        return None
    return cert.group(1), cle.group(1)


def _oui(reponse: str) -> bool:
    """Vrai pour une réponse vide ou affirmative (défaut : oui)."""
    return reponse.strip().lower() in ("", "y", "o", "yes", "oui")


class GeocoderMenuMixin:
    def _deploy_geocoder(self):
        """Installe le géocodeur Nominatim d'une région.

        Les réponses deviennent les variables GEO_* que lit
        install_geocoder.sh. Une URL d'extrait vide reprend l'extrait du
        serveur de cartes de même nom, et seulement s'il existe ; un
        certificat trouvé dans le site nginx de la carte est proposé avant
        toute saisie. Le secret se lit par getpass : il ne reste ni à l'écran
        ni dans l'historique du terminal.
        """
        import getpass

        print(f"\n{t('Deploy a geocoder (Nominatim address search)')}")
        name = input(t("Geocoder name (default: region): ")).strip() or "region"
        env = {"GEO_NAME": name}
        pbf_url = input(
            t("Region extract URL (.osm.pbf, blank: the map server's extract): ")
        ).strip()
        if pbf_url:
            env["GEO_PBF_URL"] = pbf_url
        elif not map_extract_path(name, MAP_DATA_ROOT):
            print(t("An extract URL is required."))
            return
        env["GEO_BASE_URL"] = input(t("Public https base URL: ")).strip()
        env["GEO_PORT"] = input(t("Geocoder port (default: 8444): ")).strip() or "8444"

        tls = map_server_tls_paths(MAP_NGINX_CONF)
        if tls and _oui(
            input(t("Reuse the map server's certificate %s (Y/n): ") % tls[0])
        ):
            env["GEO_CERT_FILE"], env["GEO_KEY_FILE"] = tls
        else:
            cert = input(
                t("TLS certificate file (empty: behind a TLS reverse proxy): ")
            ).strip()
            if cert:
                env["GEO_CERT_FILE"] = cert
                env["GEO_KEY_FILE"] = input(t("TLS private key file: ")).strip()
            else:
                env["GEO_BEHIND_PROXY"] = "1"
                env["GEO_PROXY_FROM"] = (
                    input(t("TLS reverse proxy address (default: 127.0.0.1): ")).strip()
                    or "127.0.0.1"
                )

        mode = (
            input(t("Access mode: open, secret or allowlist (default: open): "))
            .strip()
            .lower()
            or "open"
        )
        if mode not in ACCESS_MODES:
            print(t("Unknown access mode: %s") % mode)
            return
        env["GEO_ACCESS"] = mode
        secret = ""
        if mode == "secret":
            secret = getpass.getpass(
                t("Shared secret (blank: keep the current one or generate one): ")
            ).strip()
        elif mode == "allowlist":
            allow = " ".join(
                input(t("Allowed addresses or ranges, space separated: ")).split()
            )
            if not allow:
                print(t("An address list is required."))
                return
            env["GEO_ALLOW"] = allow

        script_path = os.path.realpath(
            os.path.join(
                os.path.dirname(os.path.abspath(__file__)),
                "..",
                "install",
                "install_geocoder.sh",
            )
        )
        if not os.path.isfile(script_path):
            print(f"{t('Geocoder install script not found: ')}{script_path}")
            return

        # sudo vide l'environnement : --preserve-env ne laisse passer que
        # GEO_SECRET, et seulement quand un secret a été saisi.
        garder = "--preserve-env=GEO_SECRET " if secret else ""
        variables = " ".join(f"{k}={shlex.quote(v)}" for k, v in env.items())
        cmd = f"sudo {garder}{variables} bash {shlex.quote(script_path)}"
        print(f"\n{t('Installing geocoder (requires sudo)...')}")
        print(f"{t('Will execute:')} {cmd}\n")
        precedent = os.environ.get("GEO_SECRET")
        try:
            if secret:
                os.environ["GEO_SECRET"] = secret
            code = self.execute.exec_command_live(cmd, source_erplibre=False)
        except Exception as e:
            print(f"{t('Error installing geocoder: ')}{e}")
            return
        finally:
            if precedent is None:
                os.environ.pop("GEO_SECRET", None)
            else:
                os.environ["GEO_SECRET"] = precedent
        # Le code de sortie, et pas seulement l'absence d'exception : un
        # script qui meurt rend un code non nul sans rien lever.
        if code:
            print(f"\n{t('Error installing geocoder: ')}{code}")
            return
        print(f"\n{t('Geocoder installed successfully!')}")
        if mode == "secret":
            print(t("Read the shared secret with: %s") % f"sudo cat {GEO_SECRET_FILE}")
