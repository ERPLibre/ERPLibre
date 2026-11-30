#!/usr/bin/env python3
# © 2026 TechnoLibre (http://www.technolibre.ca)
# License AGPL-3.0 or later (http://www.gnu.org/licenses/agpl)
"""Catégorie « Accessibilité ».

Ports par défaut : 4100 à 4199 (PLAGES_PORTS["accessibilite"]). Les ports
d'Asqatasun (8080, 8081) précèdent les plages et restent dans
PORTS_HERITES.

Asqatasun garde son menu sur mesure : mot de passe administrateur posé par
SQL, audits suivis par l'API.
"""

from script.todo import external_tools as et
from script.todo.external_tools_spec import Outil, Port, Service, Texte

ASQATASUN = Outil(
    cle="asqatasun",
    libelle="Asqatasun",
    icone="♿",
    resume=Texte(en="RGAA accessibility", fr="Accessibilité RGAA"),
    categorie="accessibilite",
    rang=10,
    genre="service",
    licence="AGPL-3.0-or-later",
    service=Service(
        projet="erplibre_asqatasun",
        images=(
            et.IMAGE_ASQATASUN_SERVEUR,
            et.IMAGE_ASQATASUN_WEB,
            et.IMAGE_SELENIUM,
            et.IMAGE_MARIADB,
        ),
        bind="ASQATASUN_BIND",
        ports=(
            Port("ASQATASUN_WEB_PORT", 8080, "Host port of the web interface"),
            Port("ASQATASUN_API_PORT", 8081, "Host port of the REST API"),
        ),
        port_web="ASQATASUN_WEB_PORT",
        sonde="/login",
        delai_pret=900,
    ),
    licences_images={
        et.IMAGE_SELENIUM: "Apache-2.0 AND MPL-2.0",
        et.IMAGE_MARIADB: "GPL-2.0-only",
    },
    menu="_ext_menu_asqatasun",
    depot="https://gitlab.com/asqatasun/Asqatasun",
)

OUTILS_CATEGORIE = [ASQATASUN]
