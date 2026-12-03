#!/usr/bin/env python3
# © 2026 TechnoLibre (http://www.technolibre.ca)
# License AGPL-3.0 or later (http://www.gnu.org/licenses/agpl)
"""Liste les renvois des ERPLIBRE.md qui n'ont plus de cible chez Odoo.

    odoo_skills_renvois.py <skills d'Odoo> <.claude/skills> <skill>...

Chaque ERPLIBRE.md surcharge une section d'Odoo par un lien relatif à sa
skill : « [Imports](guidelines/python.md#imports) ». Un lien vise un fichier
de <skills d'Odoo>/<skill>/ et, s'il porte une ancre, un titre de ce fichier,
au sens où GitHub forme ses ancres ; « #ancre » seule vise un titre de
l'ERPLIBRE.md lui-même. Une section renommée ou retirée en amont laisse la
surcharge sans objet : la mise à niveau doit le savoir avant de committer.

<skills d'Odoo> est le répertoire skills/ d'un commit d'Odoo, ou la copie
installée elle-même, dont chaque skill garde ses fichiers d'Odoo. Les liens
absolus (« https: », « mailto: ») et ceux des blocs de code sont ignorés.

Sort une ligne par renvoi sans cible, « <skill>/ERPLIBRE.md:<ligne> :
<lien> : <cause> ». Code 0 si tous ont leur cible, 1 sinon, 2 pour un
usage invalide.
"""

import os
import re
import sys

LIEN = re.compile(r"\]\(([^)\s]+)\)")
TITRE = re.compile(r"^#{1,6}\s+(.*?)\s*#*\s*$")
LIEN_MARKDOWN = re.compile(r"!?\[([^\]]*)\]\([^)]*\)")


def ancre(titre):
    """L'ancre que GitHub donne à un titre : le texte rendu, en minuscules,
    sans ponctuation hors « - » et « _ », les espaces en tirets."""
    texte = LIEN_MARKDOWN.sub(r"\1", titre).replace("`", "").strip().lower()
    texte = re.sub(r"[^\w\- ]", "", texte)
    return texte.replace(" ", "-")


def _hors_code(lignes):
    """(numéro, ligne) des lignes hors des blocs ``` ou ~~~."""
    clotures = None
    for numero, ligne in enumerate(lignes, 1):
        tete = ligne.lstrip()
        if tete.startswith(("```", "~~~")):
            marque = tete[:3]
            if clotures is None:
                clotures = marque
            elif marque == clotures:
                clotures = None
            continue
        if clotures is None:
            yield numero, ligne


def ancres(chemin):
    """Les ancres des titres du fichier markdown <chemin> ; un titre répété
    prend « -1 », « -2 »… comme chez GitHub."""
    with open(chemin, encoding="utf-8") as fichier:
        lignes = fichier.read().split("\n")
    vues, rendu = {}, set()
    for _, ligne in _hors_code(lignes):
        trouve = TITRE.match(ligne)
        if not trouve:
            continue
        base = ancre(trouve.group(1))
        rang = vues.get(base, 0)
        vues[base] = rang + 1
        rendu.add(base if not rang else f"{base}-{rang}")
    return rendu


def renvois_sans_cible(amont, installe, skill):
    """[(ligne, lien, cause)] des liens de <installe>/<skill>/ERPLIBRE.md
    dont le fichier ou la section manque."""
    surcharge = os.path.join(installe, skill, "ERPLIBRE.md")
    if not os.path.isfile(surcharge):
        return []
    with open(surcharge, encoding="utf-8") as fichier:
        lignes = fichier.read().split("\n")
    fautifs = []
    for numero, ligne in _hors_code(lignes):
        for lien in LIEN.findall(ligne):
            if re.match(r"^[a-z][a-z0-9+.-]*:", lien, re.I):
                continue
            chemin, _, section = lien.partition("#")
            if not chemin or chemin == "ERPLIBRE.md":
                cible = surcharge
            else:
                cible = os.path.normpath(os.path.join(amont, skill, chemin))
            if not os.path.isfile(cible):
                fautifs.append((numero, lien, "fichier absent"))
            elif section and cible.endswith(".md"):
                if section not in ancres(cible):
                    fautifs.append((numero, lien, "section absente"))
    return fautifs


def main(argv):
    if len(argv) < 4:
        print(__doc__.strip().split("\n\n")[1], file=sys.stderr)
        return 2
    amont, installe, skills = argv[1], argv[2], argv[3:]
    sans_cible = 0
    for skill in skills:
        for numero, lien, cause in renvois_sans_cible(amont, installe, skill):
            print(f"{skill}/ERPLIBRE.md:{numero} : {lien} : {cause}")
            sans_cible += 1
    return 1 if sans_cible else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
