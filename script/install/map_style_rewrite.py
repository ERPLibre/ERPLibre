#!/usr/bin/env python3
# © 2026 TechnoLibre (http://www.technolibre.ca)
# License AGPL-3.0 or later (http://www.gnu.org/licenses/agpl)
"""Réécrit un style MapLibre pour qu'il ne pointe que vers le serveur local.

Usage :
    map_style_rewrite.py <in.json> <out.json> <base_url> <name> [--fonts-dir DIR]

La source vectorielle `openmaptiles`, les glyphes et le sprite sont
redirigés vers `<base_url>`. Toute autre source est retirée avec les
couches qui la lisent. Avec `--fonts-dir`, le script sort en code 2 sans rien
écrire si une pile de polices du style n'a pas de sous-dossier dans DIR : un
style publié ainsi s'afficherait sans étiquettes.
"""

import argparse
import copy
import json
import os
import sys

SOURCE_LOCALE = "openmaptiles"


def _joindre(base_url, *morceaux):
    """Joint base et morceaux avec exactement une barre entre chacun."""
    parties = [base_url.rstrip("/")] + [m.strip("/") for m in morceaux]
    return "/".join(parties)


def rewrite_style(style, base_url, name):
    """Rend une copie du style dont les URLs visent `base_url`.

    Seule la source `openmaptiles` survit ; les couches qui lisent une autre
    source sont retirées, celles sans source (fond) restent.
    """
    sortie = copy.deepcopy(style)
    sources = sortie.get("sources", {})
    sortie["sources"] = {
        cle: val for cle, val in sources.items() if cle == SOURCE_LOCALE
    }
    if SOURCE_LOCALE in sortie["sources"]:
        sortie["sources"][SOURCE_LOCALE]["url"] = _joindre(base_url, "tiles", name)
        sortie["sources"][SOURCE_LOCALE].pop("tiles", None)
    sortie["glyphs"] = _joindre(base_url, "fonts") + "/{fontstack}/{range}.pbf"
    sortie["sprite"] = _joindre(base_url, "sprites", name)
    sortie["layers"] = [
        couche
        for couche in sortie.get("layers", [])
        if "source" not in couche or couche["source"] in sortie["sources"]
    ]
    return sortie


def font_stacks(style):
    """Rend les piles `text-font` distinctes des couches, triées.

    Une pile est la liste de noms jointe par une virgule, comme dans l'URL
    des glyphes. Les expressions (valeurs non liste) sont ignorées.
    """
    piles = set()
    for couche in style.get("layers", []):
        police = couche.get("layout", {}).get("text-font")
        if isinstance(police, list) and all(isinstance(n, str) for n in police):
            piles.add(",".join(police))
    return sorted(piles)


def main(argv=None):
    parseur = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parseur.add_argument("entree")
    parseur.add_argument("sortie")
    parseur.add_argument("base_url")
    parseur.add_argument("name")
    parseur.add_argument("--fonts-dir")
    args = parseur.parse_args(argv)
    with open(args.entree, encoding="utf-8") as flux:
        style = json.load(flux)
    resultat = rewrite_style(style, args.base_url, args.name)
    if args.fonts_dir:
        manquantes = [
            pile
            for pile in font_stacks(resultat)
            if not os.path.isdir(os.path.join(args.fonts_dir, pile))
        ]
        if manquantes:
            sys.stderr.write(
                "Piles de polices absentes de %s : %s\n"
                % (args.fonts_dir, ", ".join(manquantes))
            )
            return 2
    with open(args.sortie, "w", encoding="utf-8") as flux:
        json.dump(resultat, flux, indent=2, ensure_ascii=False)
    return 0


if __name__ == "__main__":
    sys.exit(main())
