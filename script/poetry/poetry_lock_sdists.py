#!/usr/bin/env python3
# © 2026 TechnoLibre (http://www.technolibre.ca)
# License AGPL-3.0 or later (http://www.gnu.org/licenses/agpl)
"""Les paquets du verrou qui n'ont qu'une archive source pour un
interpréteur donné, en lignes d'exigences que pip installe telles quelles.

Sert avant « poetry install » sous Python 3.7 : pour chaque archive source,
Poetry 1.5 prépare un environnement de construction isolé en RÉSOLVANT
setuptools et wheel avec son propre solveur, écrit en Python pur et ciblé
sur l'interpréteur du venv. Sous 3.7, que les setuptools récents ne
supportent plus, cette résolution remonte un long historique de versions,
et ses ouvriers se partagent un seul cœur sous le GIL : quelques dizaines
d'archives coûtent alors près d'une heure. pip construit les mêmes
archives en quelques secondes. Installées d'abord par pip, à la version et
aux empreintes du verrou, Poetry les trouve en place et n'y touche plus.

Entrées :
  --export FICHIER  la sortie de « poetry export -f requirements.txt » :
                    les paquets que Poetry installerait dans CE venv,
                    marqueurs compris, avec leurs empreintes
  --tags FICHIER    les étiquettes de roues que l'interpréteur cible
                    accepte, une par ligne (packaging.tags.sys_tags())
  poetry.lock       la liste des fichiers publiés de chaque paquet

Sortie : les lignes de l'export, continuation et empreintes comprises, des
paquets dont aucune roue du verrou ne porte une étiquette acceptée et qui
publient une archive source. Rien quand il n'y en a aucun. Un paquet tiré
d'un dépôt git ou d'une URL est laissé à Poetry : pip exige des empreintes
que ces sources n'ont pas.

Python 3.11+ (tomllib) : c'est l'interpréteur d'outillage qui le lance,
jamais celui d'Odoo.
"""

import argparse
import re
import sys
import tomllib

SOURCES = (".tar.gz", ".tar.bz2", ".tar.xz", ".zip", ".tgz")
RE_EXIGENCE = re.compile(r"^\s*([A-Za-z0-9][A-Za-z0-9._-]*)\s*==\s*([^\s;\\]+)")


def normaliser(nom):
    """Nom de distribution comparable (PEP 503)."""
    return re.sub(r"[-_.]+", "-", nom).lower()


def etiquettes_roue(nom_fichier):
    """L'ensemble des étiquettes « py-abi-plateforme » d'un nom de roue ;
    vide pour un autre fichier. Une étiquette composée (« py2.py3 »)
    s'étend à chacune de ses parties (PEP 425)."""
    if not nom_fichier.endswith(".whl"):
        return set()
    morceaux = nom_fichier[: -len(".whl")].split("-")
    if len(morceaux) < 5:
        return set()
    pys, abis, plateformes = (m.split(".") for m in morceaux[-3:])
    return {
        f"{py}-{abi}-{plateforme}"
        for py in pys
        for abi in abis
        for plateforme in plateformes
    }


def fichiers_du_verrou(verrou):
    """{nom normalisé: [noms de fichiers]} des paquets publiés sur un index ;
    un paquet tiré d'une autre source (git, url, fichier) n'y est pas."""
    fichiers = {}
    for paquet in verrou.get("package", []):
        source = paquet.get("source") or {}
        if source.get("type") not in (None, "legacy"):
            continue
        noms = [f.get("file", "") for f in paquet.get("files", [])]
        fichiers.setdefault(normaliser(paquet["name"]), []).extend(noms)
    return fichiers


def sources_seules(fichiers, acceptees):
    """Les noms normalisés dont aucune roue n'a d'étiquette acceptée et qui
    publient une archive source."""
    resultat = set()
    for nom, noms in fichiers.items():
        if not any(n.endswith(SOURCES) for n in noms):
            continue
        if any(etiquettes_roue(n) & acceptees for n in noms):
            continue
        resultat.add(nom)
    return resultat


def lignes_logiques(texte):
    """Les exigences d'un fichier requirements.txt, chacune avec ses lignes
    de continuation (« \\ » en fin de ligne), telles qu'écrites."""
    courante = []
    for ligne in texte.splitlines():
        if not courante and (not ligne.strip() or ligne.lstrip().startswith("#")):
            continue
        courante.append(ligne)
        if not ligne.rstrip().endswith("\\"):
            yield "\n".join(courante)
            courante = []
    if courante:
        yield "\n".join(courante)


def selection(export, verrou, acceptees):
    """Les exigences de l'export qui désignent un paquet à source seule et
    portent au moins une empreinte."""
    seules = sources_seules(fichiers_du_verrou(verrou), acceptees)
    gardees = []
    for exigence in lignes_logiques(export):
        m = RE_EXIGENCE.match(exigence)
        if not m or "--hash=" not in exigence:
            continue
        if normaliser(m.group(1)) in seules:
            gardees.append(exigence)
    return gardees


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--export", required=True)
    parser.add_argument("--tags", required=True)
    parser.add_argument("verrou")
    args = parser.parse_args(argv)
    with open(args.verrou, "rb") as fichier:
        verrou = tomllib.load(fichier)
    with open(args.export, encoding="utf-8") as fichier:
        export = fichier.read()
    with open(args.tags, encoding="utf-8") as fichier:
        acceptees = {ligne.strip() for ligne in fichier if ligne.strip()}
    if not acceptees:
        print("Aucune étiquette de roue lue.", file=sys.stderr)
        return 2
    for exigence in selection(export, verrou, acceptees):
        print(exigence)
    return 0


if __name__ == "__main__":
    sys.exit(main())
