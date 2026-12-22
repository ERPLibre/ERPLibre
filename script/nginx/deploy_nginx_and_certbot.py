#!/usr/bin/env python3
# © 2021-2026 TechnoLibre (http://www.technolibre.ca)
# License AGPL-3.0 or later (http://www.gnu.org/licenses/agpl)
import argparse
import logging
import os
import re
import shlex
import subprocess
import sys
import time

logging.basicConfig()
logging.getLogger().setLevel(logging.INFO)
_logger = logging.getLogger(__name__)


def get_config():
    """Parse command line arguments, extracting the config file name,
    returning the union of config file and command line arguments

    :return: dict of config file settings and command line arguments
    """

    # TODO update description
    parser = argparse.ArgumentParser(
        formatter_class=argparse.RawDescriptionHelpFormatter,
        description="""\
        Specify argument to create nginx services and run certbot.
""",
        epilog="""\
""",
    )
    parser.add_argument(
        "--generate_nginx",
        action="store_true",
        help="Will configure odoo reverse-proxy with domain on nginx.",
    )
    parser.add_argument(
        "--run_certbot",
        action="store_true",
        help="Will run certbot with domain on nginx.",
    )
    parser.add_argument(
        "--ssl_exist",
        action="store_true",
        help="The certificate is already created, not supported with --run_certbot.",
    )
    parser.add_argument(
        "--force_ssl_dir",
        help="Change the dir of certificate for this dir. Will contain fullchain.pem and privkey.pem.",
    )
    parser.add_argument(
        "--nginx_conf",
        help="Path of the nginx file to write, instead of"
        " /etc/nginx/sites-available/<main domain>. A file under a"
        " sites-available directory is linked from its sites-enabled.",
    )
    parser.add_argument(
        "--default_server",
        action="store_true",
        help="Mark the listen directives default_server: the site answers"
        " any host name, the VM address or a tunnel included.",
    )
    parser.add_argument(
        "--no_certbot_options",
        action="store_true",
        help="Drop the certbot include and ssl_dhparam lines of the ssl"
        " template, for a certificate given by --force_ssl_dir on a host"
        " without certbot.",
    )
    parser.add_argument(
        "--behind_tls_proxy",
        action="store_true",
        help="The site sits behind a proxy that terminates TLS: forward the"
        " X-Forwarded-Proto it sends, $scheme without it, and the Host header"
        " with its port as X-Forwarded-Host.",
    )
    parser.add_argument(
        "--redirect_any_host",
        action="store_true",
        help="With --ssl_exist, the port 80 server redirects every host name"
        " to https, the address of the machine included, instead of answering"
        " 404 to any name but the domain.",
    )
    parser.add_argument(
        "--domain",
        required=True,
        help="Separate by ; for multiple domains. Main domain is first on the list.",
    )
    parser.add_argument(
        "--admin_email",
        help="Will configure certbot with admin email to receive information about the certificate.",
    )
    parser.add_argument(
        "--erp",
        choices=tuple(DEFAULT_PORT_HTTP),
        default="odoo",
        help="The ERP behind nginx: odoo reads"
        " template_nginx[_ssl]_odoo_<odoo_version>.txt, another ERP"
        " template_nginx[_ssl]_<erp>.txt.",
    )
    parser.add_argument(
        "--odoo_version",
        default="18.0",
        help="Specify only one version, 12.0 to 18.0",
    )
    parser.add_argument(
        "--default_port_http",
        default=None,
        help="The default port for http: 8069 for odoo, 8000 for tryton"
        " and erpnext.",
    )
    parser.add_argument(
        "--default_port_websocket",
        default=None,
        help="The default port for websocket (or longpolling): 8072 for"
        " odoo, 9000 (socketio) for erpnext.",
    )
    parser.add_argument(
        "--sites_path",
        default=None,
        help="erpnext: the sites directory of the bench, from which nginx"
        " serves /assets and the public files of the site.",
    )
    parser.add_argument(
        "--frappe_site",
        default=None,
        help="erpnext: the frappe site that nginx names to gunicorn and to"
        " socketio (X-Frappe-Site-Name).",
    )

    args = parser.parse_args()
    return args


# Port HTTP de l'ERP derrière nginx, quand --default_port_http manque.
DEFAULT_PORT_HTTP = {"odoo": 8069, "tryton": 8000, "erpnext": 8000}
# Port du websocket, quand --default_port_websocket manque : le longpolling
# d'Odoo, le serveur socketio du premier bench de frappe-bench. Tryton n'en
# a pas, et 8072 n'apparaît dans aucun de ses gabarits.
DEFAULT_PORT_WEBSOCKET = {"erpnext": 9000}
PORT_WEBSOCKET_FALLBACK = 8072

# Valeurs reçues par --sites_path et --frappe_site, écrites telles quelles
# dans le site nginx : un chemin absolu et un nom de site frappe, sans
# espace, point-virgule ni accolade qui y ouvriraient une directive.
_SITES_PATH_RE = re.compile(r"^/[A-Za-z0-9._/-]+$")
_FRAPPE_SITE_RE = re.compile(r"^[A-Za-z0-9._-]+$")


def erp_values(template, sites_path, frappe_site):
    """{marque: valeur} des marques SITES_PATH et FRAPPE_SITE que porte le
    gabarit `template` (celui d'ERPNext). Lève ValueError pour une marque
    sans valeur ou une valeur que _SITES_PATH_RE ou _FRAPPE_SITE_RE
    refuse ; {} pour un gabarit sans ces marques."""
    values = {}
    for mark, value, pattern, option in (
        ("SITES_PATH", sites_path, _SITES_PATH_RE, "--sites_path"),
        ("FRAPPE_SITE", frappe_site, _FRAPPE_SITE_RE, "--frappe_site"),
    ):
        if mark not in template:
            continue
        if not value:
            raise ValueError(f"This template needs {option}.")
        if not pattern.match(value):
            raise ValueError(f"Invalid {option}: {value!r}")
        values[mark] = value
    return values


def template_path(erp, odoo_version, ssl):
    """Le gabarit du site de `erp` : par version pour Odoo, unique pour un
    autre ERP ; `ssl` choisit le gabarit à certificat."""
    prefix = "./script/nginx/template_nginx" + ("_ssl" if ssl else "")
    if erp == "odoo":
        return f"{prefix}_odoo_{odoo_version}.txt"
    return f"{prefix}_{erp}.txt"


def enabled_link(site_path):
    """Le lien sites-enabled du fichier `site_path`, ou None.

    Seul un fichier rangé dans un répertoire « sites-available » (Debian,
    Ubuntu) a un lien à poser, dans le « sites-enabled » voisin. Ailleurs,
    conf.d par exemple, nginx lit le fichier lui-même."""
    dossier, nom = os.path.split(os.path.normpath(site_path))
    if os.path.basename(dossier) != "sites-available":
        return None
    return os.path.join(os.path.dirname(dossier), "sites-enabled", nom)


# Variable du site --behind_tls_proxy : le X-Forwarded-Proto reçu de l'amont,
# $scheme quand la requête n'en porte pas. Le nom est préfixé « erplibre_ » :
# deux « map » d'une même variable font échouer nginx -t.
FORWARDED_PROTO_MAP = (
    "map $http_x_forwarded_proto $erplibre_forwarded_proto {\n"
    "    default $http_x_forwarded_proto;\n"
    "    ''      $scheme;\n"
    "}\n\n"
)


# Ligne des gabarits d'ERPNext : frappe prend l'adresse du client dans la
# PREMIÈRE entrée de X-Forwarded-For (frappe.auth.HTTPRequest), que nginx,
# en bordure, remplace donc par $remote_addr.
FORWARDED_FOR_REMOTE = "proxy_set_header X-Forwarded-For $remote_addr;"

# Variable du site --behind_tls_proxy d'un gabarit qui porte
# FORWARDED_FOR_REMOTE : la DERNIÈRE entrée du X-Forwarded-For reçu,
# l'adresse que le proxy TLS a vue et ajoutée, $remote_addr quand la
# requête n'en porte pas. Les entrées qui la précèdent viennent du client
# et ne sont pas transmises. La forme suppose, comme tout ce mode, que le
# port 80 ne se joint que par ce proxy.
FORWARDED_FOR_MAP = (
    "map $http_x_forwarded_for $erplibre_forwarded_for {\n"
    "    default $remote_addr;\n"
    '    "~(?<erplibre_last_for>[^, ]+) *$" $erplibre_last_for;\n'
    "}\n\n"
)


def link_site(site_path, link_path):
    """Pose le lien `link_path` vers le site `site_path`.

    Le répertoire du lien est créé s'il manque. Un lien qui ne mène plus
    nulle part est remplacé ; un lien valide ou un fichier en place est
    laissé tel quel. Sans ces deux gardes, os.symlink lève sur un
    répertoire absent comme sur un lien mort, le site déjà écrit."""
    os.makedirs(os.path.dirname(link_path) or ".", exist_ok=True)
    if os.path.islink(link_path) and not os.path.exists(link_path):
        os.remove(link_path)
    if not os.path.lexists(link_path):
        os.symlink(site_path, link_path)


def adapt_template(
    content,
    default_server=False,
    no_certbot_options=False,
    behind_tls_proxy=False,
    redirect_any_host=False,
):
    """Le gabarit `content` déjà rempli, ajusté par quatre options.

    `default_server` ajoute « default_server » aux directives « listen 80 »
    et « listen 443 ssl » : le site répond alors à tout nom d'hôte.
    `no_certbot_options` retire les lignes qui lisent les fichiers de
    certbot (options-ssl-nginx.conf, ssl-dhparams.pem), absents d'un hôte
    où certbot n'est pas installé : nginx -t échouerait sur elles.
    `behind_tls_proxy` transmet le X-Forwarded-Proto de l'amont
    (FORWARDED_PROTO_MAP) au lieu de l'écraser par $scheme, qui vaut http
    derrière un proxy TLS, et passe $http_host en X-Forwarded-Host : $host
    perd le port, et Odoo redirigerait vers le port 80 un navigateur venu
    par un tunnel. Dans un gabarit qui porte FORWARDED_FOR_REMOTE, il
    transmet aussi l'adresse du client que le proxy a vue
    (FORWARDED_FOR_MAP) au lieu de celle du proxy ; un gabarit qui ajoute
    déjà $remote_addr à l'en-tête reçu ($proxy_add_x_forwarded_for) est
    laissé tel quel. `redirect_any_host` fait rediriger vers https tout nom
    reçu sur le port 80 du gabarit ssl, qui ne redirige sinon que le
    domaine et répond 404 à l'adresse de la machine."""
    if behind_tls_proxy and FORWARDED_FOR_REMOTE in content:
        content = FORWARDED_FOR_MAP + content.replace(
            FORWARDED_FOR_REMOTE,
            "proxy_set_header X-Forwarded-For $erplibre_forwarded_for;",
        )
    if behind_tls_proxy:
        content = FORWARDED_PROTO_MAP + content.replace(
            "proxy_set_header X-Forwarded-Proto $scheme;",
            "proxy_set_header X-Forwarded-Proto $erplibre_forwarded_proto;",
        ).replace(
            "proxy_set_header X-Forwarded-Host $host;",
            "proxy_set_header X-Forwarded-Host $http_host;",
        )
    if redirect_any_host:
        content = content.replace(
            "return 404; # managed by Certbot",
            "return 301 https://$host$request_uri;",
        )
    if default_server:
        content = content.replace(
            "listen 80;", "listen 80 default_server;"
        ).replace("listen 443 ssl;", "listen 443 ssl default_server;")
    if no_certbot_options:
        content = "".join(
            ligne
            for ligne in content.splitlines(keepends=True)
            if "/etc/letsencrypt/options-ssl-nginx.conf" not in ligne
            and "/etc/letsencrypt/ssl-dhparams.pem" not in ligne
        )
    return content


def main():
    config = get_config()

    if " " in config.domain:
        raise ValueError("Cannot support space into domains.")

    lst_domain = config.domain.split(";")
    main_domain = lst_domain[0]
    main_domain_name = main_domain.replace(".", "_")

    # TODO support git, create a commit if exist .git

    template_name = template_path(
        config.erp, config.odoo_version, config.ssl_exist
    )
    port_http = config.default_port_http or DEFAULT_PORT_HTTP[config.erp]
    port_websocket = config.default_port_websocket or (
        DEFAULT_PORT_WEBSOCKET.get(config.erp, PORT_WEBSOCKET_FALLBACK)
    )
    if not os.path.exists(template_name):
        raise ValueError(f"Cannot find template path '{template_name}'")

    if config.generate_nginx:
        # TODO check if exist, overwrite it
        site_available_path = (
            config.nginx_conf or f"/etc/nginx/sites-available/{main_domain}"
        )
        site_enabled_path = enabled_link(site_available_path)

        with open(template_name, "r") as template:
            content = template.read()
        # Les options du gabarit se valident avant d'annoncer le fichier :
        # une valeur refusée ne laisse pas croire qu'il a été écrit.
        erp_marks = erp_values(content, config.sites_path, config.frappe_site)
        print(f"Create file {site_available_path}")
        cmd_lst_domain = " ".join(lst_domain)
        if config.force_ssl_dir:
            content = content.replace(
                "/etc/letsencrypt/live/DOMAIN",
                os.path.normpath(config.force_ssl_dir),
            )
        content = (
            content.replace("DOMAIN", cmd_lst_domain)
            .replace("SERVER_NAME", main_domain_name)
            .replace("8069", str(port_http))
            .replace("8072", str(port_websocket))
            .replace("PORT_HTTP", str(port_http))
            .replace("PORT_WEBSOCKET", str(port_websocket))
        )
        for mark, value in erp_marks.items():
            content = content.replace(mark, value)
        content = adapt_template(
            content,
            config.default_server,
            config.no_certbot_options,
            config.behind_tls_proxy,
            config.redirect_any_host,
        )
        with open(site_available_path, "w") as template:
            template.write(content)
        if site_enabled_path:
            link_site(site_available_path, site_enabled_path)

    # TODO support both ssl_exist and run_certbot
    if config.ssl_exist and config.run_certbot:
        _logger.error(
            "Cannot run certbot with domain on nginx with feature ssl_exist. Please implement it."
        )
    if config.ssl_exist:
        pass
    elif config.run_certbot:
        if config.generate_nginx:
            time.sleep(10)
        cmd_certbot = certbot_argv(lst_domain, config.admin_email)
        print(shlex.join(cmd_certbot))
        return subprocess.run(cmd_certbot).returncode
    return 0


def certbot_argv(lst_domain, admin_email=None):
    """L'argv de « sudo certbot --nginx » pour les domaines `lst_domain`.

    Passé tel quel à subprocess, sans shell : un domaine ou un courriel n'y
    est jamais interprété. `admin_email` ajoute --email et le mode non
    interactif."""
    argv = ["sudo", "certbot"]
    if admin_email:
        argv += ["--email", admin_email, "--non-interactive", "--agree-tos"]
    argv.append("--nginx")
    for domain in lst_domain:
        argv += ["-d", domain]
    return argv


if __name__ == "__main__":
    sys.exit(main())
