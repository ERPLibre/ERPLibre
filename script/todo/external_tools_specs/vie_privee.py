#!/usr/bin/env python3
# © 2026 TechnoLibre (http://www.technolibre.ca)
# License AGPL-3.0 or later (http://www.gnu.org/licenses/agpl)
"""Catégorie « Vie privée » : cookies, traceurs et tiers d'une page.

Ports par défaut : 4400 à 4499 (PLAGES_PORTS["vie_privee"]). Le port de
l'interface du collecteur (8080) précède les plages et reste dans
PORTS_HERITES.

Le Website Evidence Collector garde son menu sur mesure : son mode npm
s'installe sans télécharger de navigateur et pilote le Chromium de la
distribution (PUPPETEER_EXECUTABLE_PATH), et son interface web tourne en
conteneur même quand la collecte passe par npm.
"""

from script.todo import external_tools as et
from script.todo.external_tools_spec import (
    Conteneur,
    Npm,
    Outil,
    Port,
    Service,
    Texte,
)

WEC = Outil(
    cle="wec",
    libelle="Website Evidence Collector",
    icone="🍪",
    resume=Texte(
        en="Cookies, trackers, third parties (GDPR)",
        fr="Cookies, traceurs, tiers (RGPD)",
    ),
    categorie="vie_privee",
    rang=10,
    genre="cli+service",
    licence="EUPL-1.2",
    modes=(
        Npm(
            paquet=et.WEC_PAQUET,
            version=et.WEC_VERSION,
            executable="website-evidence-collector",
            node_min=et.NODE_MINIMUM,
            npmrc=et.npmrc_wec(),
        ),
        Conteneur(image=et.IMAGE_WEC, rapports="/output"),
    ),
    service=Service(
        projet="erplibre_wec",
        images=(et.IMAGE_WEC,),
        bind="WEC_BIND",
        ports=(Port("WEC_PORT", 8080, "Host port of the web interface"),),
        port_web="WEC_PORT",
        sonde="/health",
        delai_pret=120,
        exposition_confirmee=True,
    ),
    menu="_ext_menu_wec",
    depot="https://code.europa.eu/edps/website-evidence-collector",
)

OUTILS_CATEGORIE = [WEC]
