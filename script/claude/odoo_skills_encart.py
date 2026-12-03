#!/usr/bin/env python3
# © 2026 TechnoLibre (http://www.technolibre.ca)
# License AGPL-3.0 or later (http://www.gnu.org/licenses/agpl)
"""Pose les ajouts d'ERPLibre dans le SKILL.md d'une skill d'Odoo installée.

    odoo_skills_encart.py <dossier de skill> <encart.md> <portee.tsv> <commit>

Deux ajouts, tous deux tirés de fichiers d'ERPLibre, sans jamais citer ni
retirer le texte d'Odoo :

- l'encart de conf/odoo_skills/encart.md, juste après le frontmatter, qui
  renvoie à ERPLIBRE.md ; « {commit} » y devient le commit installé ;
- la phrase de portée que conf/odoo_skills/portee.tsv donne pour cette skill
  (une ligne « nom<TAB>phrase »), ajoutée à la fin de sa description. Claude
  lit la description pour décider de déclencher la skill : c'est là que la
  restriction porte.

La description doit être un scalaire en bloc sans indicateur d'indentation
(« > », « >- », « | »…, un commentaire permis après) ou une valeur simple non
citée, sur une ligne et sans commentaire. Toute autre forme, un frontmatter
absent ou non fermé, ou un SKILL.md déjà complété sortent en erreur (code 1)
sans rien écrire : le script appelant n'installe alors rien.
"""

import os
import re
import sys

# « > », « >- », « |+ »…, suivis au plus d'un commentaire.
EN_TETE_BLOC = re.compile(r"^[|>][+-]?\s*(#.*)?$")
# Premier caractère d'une valeur que l'ajout d'une phrase rendrait invalide ou
# ferait sortir de la valeur : guillemets, bloc, ancre, étiquette, collection.
INDICATEURS_YAML = "\"'|>&!*[{%@`"


class FormatInattendu(Exception):
    """Le SKILL.md n'a pas la forme que cet outil sait compléter."""


def portee_de(chemin_tsv, nom):
    """La phrase de portée de la skill <nom>, ou None si elle n'en a pas."""
    with open(chemin_tsv, encoding="utf-8") as fichier:
        for ligne in fichier:
            ligne = ligne.rstrip("\n")
            if not ligne.strip() or ligne.startswith("#"):
                continue
            cle, _, phrase = ligne.partition("\t")
            if cle == nom and phrase.strip():
                return phrase.strip()
    return None


def _est_continuation(ligne):
    return ligne.startswith((" ", "\t")) or not ligne.strip()


def ajouter_portee(lignes_frontmatter, phrase):
    """Rend les lignes du frontmatter avec <phrase> au bout de description."""
    for i, ligne in enumerate(lignes_frontmatter):
        if not ligne.startswith("description:"):
            continue
        valeur = ligne[len("description:") :].strip()
        fin = i + 1
        while fin < len(lignes_frontmatter) and _est_continuation(
            lignes_frontmatter[fin]
        ):
            fin += 1
        corps = [x for x in lignes_frontmatter[i + 1 : fin] if x.strip()]
        if EN_TETE_BLOC.match(valeur):
            if not corps:
                raise FormatInattendu("description en bloc vide")
            if corps[-1].strip() == phrase:
                raise FormatInattendu("déjà complété (phrase de portée)")
            retrait = corps[0][: len(corps[0]) - len(corps[0].lstrip())]
            # Les lignes vides de fin restent après l'ajout.
            dernier = fin
            while not lignes_frontmatter[dernier - 1].strip():
                dernier -= 1
            return (
                lignes_frontmatter[:dernier]
                + [retrait + phrase]
                + lignes_frontmatter[dernier:]
            )
        if not valeur or valeur[0] in INDICATEURS_YAML:
            raise FormatInattendu(
                "description vide, citée ou de forme spéciale"
            )
        if " #" in valeur or "\t#" in valeur:
            raise FormatInattendu("description suivie d'un commentaire")
        if corps:
            raise FormatInattendu("description simple sur plusieurs lignes")
        if valeur.endswith(phrase):
            raise FormatInattendu("déjà complété (phrase de portée)")
        return (
            lignes_frontmatter[:i]
            + [f"{ligne.rstrip()} {phrase}"]
            + lignes_frontmatter[i + 1 :]
        )
    raise FormatInattendu("pas de description dans le frontmatter")


def completer(texte, nom, encart, phrase):
    """Rend le SKILL.md <texte> avec l'encart, et la portée s'il y en a."""
    lignes = texte.split("\n")
    if not lignes or lignes[0].rstrip() != "---":
        raise FormatInattendu("pas de frontmatter en tête")
    fermeture = next(
        (i for i in range(1, len(lignes)) if lignes[i].rstrip() == "---"), None
    )
    if fermeture is None:
        raise FormatInattendu("frontmatter non fermé")
    frontmatter = lignes[1:fermeture]
    reste = lignes[fermeture + 1 :]
    while reste and not reste[0].strip():
        reste = reste[1:]
    encart = encart.rstrip("\n")
    premiere = encart.split("\n", 1)[0]
    if premiere and reste and reste[0] == premiere:
        raise FormatInattendu("déjà complété (encart)")
    if phrase:
        frontmatter = ajouter_portee(frontmatter, phrase)
    return "\n".join(["---", *frontmatter, "---", "", encart, "", *reste])


def main(argv):
    if len(argv) != 5:
        print(__doc__.strip().split("\n\n")[1], file=sys.stderr)
        return 2
    dossier, chemin_encart, chemin_portee, commit = argv[1:]
    nom = os.path.basename(os.path.normpath(dossier))
    skill_md = os.path.join(dossier, "SKILL.md")
    with open(chemin_encart, encoding="utf-8") as fichier:
        encart = fichier.read().replace("{commit}", commit)
    with open(skill_md, encoding="utf-8") as fichier:
        texte = fichier.read()
    try:
        nouveau = completer(texte, nom, encart, portee_de(chemin_portee, nom))
    except FormatInattendu as erreur:
        print(f"SKILL.md : {erreur}.", file=sys.stderr)
        return 1
    with open(skill_md, "w", encoding="utf-8") as fichier:
        fichier.write(nouveau)
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
