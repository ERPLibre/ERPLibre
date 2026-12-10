#!/usr/bin/env python3
# © 2026 TechnoLibre (http://www.technolibre.ca)
# License AGPL-3.0 or later (http://www.gnu.org/licenses/agpl)
"""Catégorie « Renseignement passif » : ce que des sources publiques disent
d'un domaine, sans jamais contacter le domaine lui-même.

Ports par défaut : 4900 à 4999 (PLAGES_PORTS["renseignement"]). Aucun
outil de la catégorie ne sert d'interface web : le bloc reste libre.

- crt.sh : les certificats émis pour un domaine et ses sous-domaines,
  d'après les journaux de transparence des certificats. Le pilote
  conf/external_tools/crtsh/crtsh.py, bibliothèque standard seule,
  interroge l'API JSON en HTTPS puis, quand elle échoue, la base
  PostgreSQL publique de crt.sh par psql. Il écrit lui-même <souche>.json,
  .csv et .txt ; `_crtsh_apres` ne fait que relire le JSON. Le repli
  PostgreSQL chiffre sans authentifier le serveur : ses rapports le
  disent. En local, le
  Python qui fait tourner TODO lance le pilote depuis conf/, sans rien
  installer ; en conteneur, l'image construite ici le porte en entrée, avec
  psql.

La licence de la fiche est celle du pilote ; le service crt.sh, lui, fait
tourner un logiciel sous GPL-3.0-or-later (dépôt de la fiche).
"""

import json
import os
import re
import sys

from script.todo import external_tools as et
from script.todo.external_tools_spec import (
    ImageLocale,
    Outil,
    Perso,
    Question,
    Texte,
    Version,
)

# La version de l'image construite : égale à VERSION dans crtsh.py, que
# test_external_tools_renseignement compare. Une image déjà construite à
# cette étiquette n'est jamais reconstruite : changer le pilote sans monter
# les deux garderait l'ancien pilote en conteneur.
CRTSH_VERSION = "1.0.0"
CRTSH_PILOTE = os.path.join(et.chemin_conf("crtsh"), "crtsh.py")
CRTSH_SOURCES = ("auto", "https", "postgresql")
# Les échéances listées dans le résumé affiché ; le .txt les porte toutes.
LIGNES_EXPIRATION = 10
LIGNES_EMETTEURS = 5

_RESUME = {
    "bilan": Texte(
        en="{source}: {noms} names, {valides} valid certificates,"
        " {expirent} expiring within {jours} days.",
        fr="{source} : {noms} noms, {valides} certificats valides,"
        " {expirent} expirent d'ici {jours} jours.",
    ),
    "expire": Texte(
        en="⚠ {fin} ({reste} d)  {nom}  [{emetteur}]",
        fr="⚠ {fin} ({reste} j)  {nom}  [{emetteur}]",
    ),
    "plus": Texte(
        en="… and {n} more in the .txt report.",
        fr="… et {n} autres dans le rapport .txt.",
    ),
    "emetteurs": Texte(en="Issuers: {liste}", fr="Émetteurs : {liste}"),
    "non_authentifie": Texte(
        en="⚠ PostgreSQL: encrypted, server not authenticated.",
        fr="⚠ PostgreSQL : chiffré, serveur non authentifié.",
    ),
    "limite": Texte(
        en="crt.sh capped the search: the list may be incomplete.",
        fr="crt.sh a plafonné la recherche : la liste peut être incomplète.",
    ),
}


_CN = re.compile(r"(?:^|,\s*)CN=([^,]+)")


def _nom_court(emetteur):
    """Le CN du nom distinctif d'un émetteur, ou le nom entier faute de
    CN (« Issuer Not Found »). Le .txt garde le nom complet."""
    trouve = _CN.search(str(emetteur))
    return trouve.group(1).strip() if trouve else str(emetteur)


def _crtsh_executable(dossier):
    """Le Python de TODO, tant que le pilote versionné est là ; None
    sinon, ce qui laisse le mode « à installer »."""
    return sys.executable if os.path.isfile(CRTSH_PILOTE) else None


def _crtsh_arguments(ctx):
    """Le pilote reçoit la souche du rapport et écrit ses trois fichiers.
    En local, l'interpréteur le lance isolé (-I : ni site-packages du
    compte ni variables PYTHON*) ; en conteneur, il est l'entrée de
    l'image."""
    options = ctx.options
    args = [
        ctx.cible,
        "--sortie",
        ctx.sortie(""),
        "--jours",
        str(options.get("jours", 30)),
        "--source",
        str(options.get("source", "auto")),
        "--langue",
        ctx.langue,
    ]
    if options.get("historique"):
        args.append("--historique")
    if not ctx.conteneur:
        args = ["-I", CRTSH_PILOTE] + args
    return args, {}


def _crtsh_apres(ctx, code):
    """Le bilan, les certificats qui expirent bientôt et les principaux
    émetteurs, relus du JSON ; [] sans rapport lisible."""
    try:
        with open(ctx.souche + ".json", encoding="utf-8") as fichier:
            rapport = json.load(fichier)
        valides = {c["id"]: c for c in rapport["valid"]}
        expirent = [valides[i] for i in rapport["expiring"] if i in valides]
        lignes = [
            ctx.dire(
                _RESUME["bilan"],
                source=rapport["source"],
                noms=len(rapport["names"]),
                valides=len(valides),
                expirent=len(expirent),
                jours=rapport["days"],
            )
        ]
        for cert in expirent[:LIGNES_EXPIRATION]:
            lignes.append(
                ctx.dire(
                    _RESUME["expire"],
                    fin=str(cert["not_after"])[:10],
                    reste=cert["days_left"],
                    nom=cert["common_name"],
                    emetteur=_nom_court(cert["issuer_name"]),
                )
            )
        if len(expirent) > LIGNES_EXPIRATION:
            lignes.append(
                ctx.dire(_RESUME["plus"], n=len(expirent) - LIGNES_EXPIRATION)
            )
        emetteurs = rapport["issuers"][:LIGNES_EMETTEURS]
        if emetteurs:
            liste = ", ".join(
                f"{_nom_court(e['issuer_name'])} ({e['valid']})"
                for e in emetteurs
            )
            lignes.append(ctx.dire(_RESUME["emetteurs"], liste=liste))
        if rapport.get("authenticated") is False:
            lignes.append(ctx.dire(_RESUME["non_authentifie"]))
        if rapport.get("capped"):
            lignes.append(ctx.dire(_RESUME["limite"]))
    except (OSError, ValueError, KeyError, TypeError, AttributeError):
        return []
    return lignes


CRTSH = Outil(
    cle="crtsh",
    libelle="crt.sh",
    icone="📜",
    resume=Texte(
        en="Certificate Transparency: subdomains, certificates, expiries",
        fr="Transparence des certificats : sous-domaines, certificats,"
        " échéances",
    ),
    categorie="renseignement",
    rang=10,
    genre="cli",
    licence="AGPL-3.0-or-later",
    cible="domaine",
    modes=(
        Perso(
            nom="python",
            libelle=Texte(
                en="TODO's Python, nothing to install",
                fr="Python de TODO, rien à installer",
            ),
            commandes=lambda dossier: [],
            executable=_crtsh_executable,
        ),
        ImageLocale(version=CRTSH_VERSION),
    ),
    version=Version(("--version",), r"Python (\d+)\.(\d+)", (3, 10)),
    options=(
        Question(
            "jours",
            Texte(
                en="Flag certificates expiring within (days)",
                fr="Signaler les certificats qui expirent d'ici (jours)",
            ),
            "int",
            30,
            1,
            365,
        ),
        Question(
            "historique",
            Texte(
                en="Include expired certificates (full subdomain history)",
                fr="Inclure les certificats expirés (historique complet des"
                " sous-domaines)",
            ),
            "bool",
            False,
        ),
        Question(
            "source",
            Texte(
                en="Source: auto (HTTPS, then PostgreSQL), https or"
                " postgresql",
                fr="Source : auto (HTTPS, puis PostgreSQL), https ou"
                " postgresql",
            ),
            "choix",
            "auto",
            choix=CRTSH_SOURCES,
        ),
        Question(
            "duree",
            Texte(
                en="Maximum duration of the search",
                fr="Durée maximale de la recherche",
            ),
            "duree",
            "5m",
            "1m",
            "15m",
        ),
    ),
    arguments=_crtsh_arguments,
    apres=_crtsh_apres,
    rapports=(".txt", ".csv", ".json"),
    codes_constat=(1,),
    duree_max="duree",
    note=Texte(
        en="Only crt.sh receives the domain: the site itself is never"
        " contacted. The PostgreSQL fallback needs psql (PostgreSQL client)"
        " and outgoing port 5432; it encrypts but cannot authenticate the"
        " server: choose the https source to exclude it.",
        fr="Seul crt.sh reçoit le domaine : le site lui-même n'est jamais"
        " contacté. Le repli PostgreSQL demande psql (client PostgreSQL) et"
        " le port 5432 sortant ; il chiffre sans pouvoir authentifier le"
        " serveur : la source https l'exclut.",
    ),
    depot="https://github.com/crtsh/certwatch_db",
)

OUTILS_CATEGORIE = [CRTSH]
