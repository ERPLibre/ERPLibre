#!/usr/bin/env python3
# © 2026 TechnoLibre (http://www.technolibre.ca)
# License AGPL-3.0 or later (http://www.gnu.org/licenses/agpl)
"""Catégorie « Analyse générale » : le bilan d'un domaine et de son TLS.

Ports par défaut : 3000 à 3099 (PLAGES_PORTS["generale"]).

web-check et testssl.sh gardent leurs menus sur mesure (`menu`) : leurs
fiches les placent au menu généré et dans les contrôles du registre.
"""

from script.todo import external_tools as et
from script.todo.external_tools_spec import (
    Conteneur,
    Git,
    Outil,
    Paquet,
    Port,
    Service,
    Texte,
)

WEB_CHECK = Outil(
    cle="web_check",
    libelle="web-check",
    icone="🔎",
    resume=Texte(
        en="Domain overview (DNS, TLS, headers, ports...)",
        fr="Bilan d'un domaine (DNS, TLS, en-têtes, ports…)",
    ),
    categorie="generale",
    rang=10,
    genre="service",
    licence="MIT",
    service=Service(
        projet="erplibre_web_check",
        images=(et.IMAGE_WEB_CHECK,),
        bind="WEB_CHECK_BIND",
        ports=(
            Port("WEB_CHECK_PORT", 3000, "Host port of the web interface"),
        ),
        port_web="WEB_CHECK_PORT",
        sonde="/healthz",
        delai_pret=180,
    ),
    menu="_ext_menu_web_check",
    depot="https://github.com/Lissy93/web-check",
)

TESTSSL = Outil(
    cle="testssl",
    libelle="testssl.sh",
    icone="🔐",
    resume=Texte(
        en="TLS/SSL configuration of a server",
        fr="Configuration TLS/SSL d'un serveur",
    ),
    categorie="generale",
    rang=20,
    genre="cli",
    licence="GPL-2.0-only",
    cible="tls",
    modes=(
        Paquet(
            binaires=et.TESTSSL_BINAIRES,
            commun=et.TESTSSL_PAQUETS,
            par_famille=et.TESTSSL_PAQUETS_FAMILLE,
            darwin="brew install testssl",
        ),
        Git(
            depot=et.TESTSSL_DEPOT,
            reference=et.TESTSSL_BRANCHE,
            executable="testssl.sh",
        ),
        Conteneur(image=et.IMAGE_TESTSSL),
    ),
    rapports=(".json", ".html"),
    menu="_ext_menu_testssl",
    depot="https://github.com/testssl/testssl.sh",
)

OUTILS_CATEGORIE = [WEB_CHECK, TESTSSL]
