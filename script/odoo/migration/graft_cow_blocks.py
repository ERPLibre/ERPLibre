#!/usr/bin/env python3
# © 2021-2026 TechnoLibre (http://www.technolibre.ca)
# License AGPL-3.0 or later (http://www.gnu.org/licenses/agpl)

"""Les copies de site qui appellent une méthode que la cible a retirée.

Une copie de site (`website_id`, retouchée ou sans fichier) garde l'arch
de la version où on l'a figée. Quand la vue module de même clé change de
méthode — `website._get_alternate_languages(...)` remplacé par
`url_localized(...)` —, la mise à jour réécrit la vue module et laisse la
copie : l'expression QWeb lève une AttributeError, et toute page qui
passe par la copie rend 500.

Détection
---------
Une expression QWeb (`t-value`, `t-if`, `t-att-*`, morceaux `{{ }}` des
`t-attf-*`… : les attributs de `view_field_renames`) qui lit
`<receveur>.<nom>` où le receveur est une variable dont le modèle est
connu sans registre (`RECEIVERS` : `website`, `request.website`,
`res_company`), ou qui APPELLE `<receveur>.<nom>(…)` sur n'importe quel
autre receveur — une variable de boucle comme `submenu` —, hors des
méthodes des types Python (`strftime`, `upper`…). Le nom est
jugé ABSENT quand aucun fichier Python des sources de la cible
(`odoo<cible>.0/`, tous dépôts confondus, hors `tests/` et scripts de
migration) ne le définit — `def nom`, ou `nom =` n'importe où — ET
qu'une version antérieure disponible le définit : un nom défini nulle
part vient d'un code hors de l'arbre, et l'outil ne dit rien de ce
qu'il ne voit pas.
L'analyse statique est volontairement plus large que le registre : un
nom défini sur un autre modèle, ou en variable locale, compte comme
présent. Elle manque donc des cas, jamais n'en invente, et ne demande ni
shell ni registre chargeable.

Jumelles
--------
La jumelle ANCIENNE est la vue de même clé lue dans les sources des
versions antérieures disponibles (`<template id>` ou
`<record model="ir.ui.view">` du module). Les versions sont essayées de
la plus ressemblante à la copie à la moins ressemblante (rapport de
`difflib` sur les éléments canoniques), la plus récente d'abord à
égalité ; la première qui permet la greffe est retenue. La jumelle CIBLE
est la vue module de la base (`website_id` nul), qui porte l'arch de la
cible une fois le palier passé, langue par langue ; à défaut, les
sources de la cible.

Correspondance de bloc
----------------------
Depuis l'élément fautif on remonte d'un parent à la fois. À chaque
niveau, le parent est retrouvé dans chaque jumelle par son chemin de
clés (balise et attributs de chaque ancêtre) ; un chemin qui désigne
plusieurs éléments rend la correspondance ambiguë, un chemin absent fait
monter d'un niveau. Quand les deux parents existent, leurs enfants
(éléments seulement, commentaires écartés) sont alignés par `difflib` :
le bloc ancien est le morceau non égal qui contient l'enfant fautif, son
équivalent est le morceau qui lui correspond dans la cible. La greffe
exige :

  - l'enfant de la copie identique à un seul enfant de l'ancienne ;
  - le bloc entier présent, identique, dans la copie autour de lui ;
  - au moins un enfant égal, avant ou après, qui ancre l'alignement ;
  - un équivalent non vide qui n'appelle aucun nom absent.

Identique veut dire même balise, mêmes attributs (blancs ramenés à un
espace, attributs d'éditeur écartés comme dans `reset_stale_cow_views`),
mêmes textes, mêmes enfants, et même texte entre les éléments du
bloc. Sinon rien n'est touché : « edited » quand
la copie diffère de la vue module à cet endroit — la personne l'a
retouché, la greffe effacerait sa retouche —, « ambiguous » quand
l'alignement ne désigne pas un équivalent unique, « no_equivalent »
quand le module a retiré le bloc sans rien à la place. Ce qui est hors
du bloc reste tel quel.

Une copie dont un bloc reste ainsi non greffé rendrait toujours 500 :
quand une vue module de même clé existe dans la base, la copie est
archivée entière, comme `neutralize_cow_views` le fait — clé préfixée de
`zz_cow_archive.`, désactivée —, et le site rend la vue module à sa
place. `neutralize_cow_views.py --restore` la rend telle quelle ; ses
greffes éventuelles ne sont pas écrites. Une copie sans vue module —
page ou gabarit fait dans l'éditeur — n'est jamais archivée : elle
disparaîtrait du site ; elle reste signalée.

Langues
-------
Depuis la 16, `arch_db` porte une entrée par langue. La langue de
référence (`en_US`, ou l'arch non traduite) est comparée textes compris ;
les autres le sont sur la structure, textes et attributs traduisibles
écartés, puisque les sources ne portent que l'anglais. Chaque langue
reçoit le bloc de la même langue de la jumelle cible ; à défaut de
cette langue dans la jumelle, le bloc de référence, celui qu'Odoo rend
alors pour la vue module. Une vue n'est écrite que si toutes ses
langues donnent les mêmes greffes, et que chaque terme du bloc remplacé
y est vide, identique au terme de référence ou une traduction que la
jumelle cible donne de ce terme : un terme traduit autrement a été
retouché, et la vue passe à « edited ».

Écriture
--------
Lecture seule par défaut. `--apply` sauvegarde l'arch de chaque vue
(toutes langues) dans un fichier JSON, greffe et archive toutes les
vues en une transaction, puis relit et refait l'analyse.

Codes de sortie : 0 rien à greffer ni à signaler, 1 il reste quelque
chose, 2 l'outil a échoué.
"""

import argparse
import copy
import datetime
import difflib
import glob
import json
import os
import re
import subprocess
import sys

sys.path.append(
    os.path.normpath(os.path.join(os.path.dirname(__file__), "..", "..", ".."))
)

from script.odoo.migration import fix_cow_render as fcr  # noqa: E402
from script.odoo.migration import neutralize_cow_views as ncv  # noqa: E402
from script.odoo.migration import reset_stale_cow_views as rscv  # noqa: E402
from script.odoo.migration import view_field_renames as vfr  # noqa: E402

try:
    from script.todo.todo_i18n import t
except Exception:  # pragma: no cover - repli si i18n indisponible

    def t(key: str) -> str:
        return key


# {receveur: modèle} — les variables QWeb dont le modèle se sait sans
# registre. Le modèle n'est rapporté qu'à titre d'information : la
# présence d'un nom se juge sur toutes les sources de la cible.
RECEIVERS = {
    "request.website": "website",
    "website": "website",
    "res_company": "res.company",
}
RE_RECEIVER = re.compile(
    r"(?<![\w.])(request\s*\.\s*website|website|res_company)"
    r"\s*\.\s*([A-Za-z_]\w*)"
)
# Un APPEL de méthode sur n'importe quel receveur — variable de boucle,
# `t-set`, chaîne d'attributs : `submenu.clean_url()`. Le modèle du
# receveur reste inconnu ; seul l'appel, parenthèse comprise, est lu, et
# le nom ne compte que s'il a disparu de TOUT le Python de la cible.
RE_CALL = re.compile(
    r"(?<![\w.])((?:[A-Za-z_]\w*\s*\.\s*)+)([A-Za-z_]\w*)\s*\("
)


def _builtin_methods():
    """Les méthodes des types Python qu'une expression QWeb manipule —
    texte, date, nombre, conteneur. Sur un receveur inconnu, `x.strftime()`
    ou `x.upper()` est l'un d'eux plus souvent qu'une méthode de modèle,
    et une affectation `strftime = …` d'un vieil addon ne doit pas en
    faire une méthode « retirée »."""
    import datetime as _dt
    import decimal as _dec

    noms = set()
    for type_ in (
        str,
        bytes,
        dict,
        list,
        set,
        tuple,
        int,
        float,
        _dt.date,
        _dt.datetime,
        _dt.time,
        _dt.timedelta,
        _dec.Decimal,
    ):
        noms |= {n for n in dir(type_) if not n.startswith("__")}
    return frozenset(noms)


BUILTIN_METHODS = _builtin_methods()
# Les attributs qu'une traduction réécrit : écartés hors de la langue de
# référence, comme les textes.
TRANSLATABLE_ATTRS = {
    "alt",
    "aria-label",
    "content",
    "label",
    "placeholder",
    "title",
    "value",
}
REFERENCE_LANGS = ("en_US", "")
# Les dossiers dont le Python ne définit rien que le registre charge.
EXCLUDED_DIRS = ("tests", "migrations", "upgrades", "node_modules")
# Les statuts d'un bloc fautif.
GRAFT = "graft"
EDITED = "edited"
AMBIGUOUS = "ambiguous"
NO_EQUIVALENT = "no_equivalent"


# ---------------------------------------------------------------------------
# Expressions


def expressions(el):
    """[(attribut, code)] des expressions Python d'un élément QWeb.

    Les chaînes littérales sont remplacées par des blancs de même
    longueur : `website.x` écrit dans une chaîne n'est pas un appel.
    """
    lst = []
    for nom, valeur in el.attrib.items():
        if nom.startswith("t-attf-"):
            morceaux = [
                a or b for a, b in vfr.RE_FORMAT_CHUNK.findall(valeur)
            ]
        elif nom in vfr.EXPR_ATTRS or nom.startswith(vfr.EXPR_PREFIXES):
            morceaux = [valeur]
        else:
            continue
        for code in morceaux:
            code = vfr.RE_STRING.sub(lambda m: " " * len(m.group()), code)
            lst.append((nom, code))
    return lst


def used_names(el):
    """[(receveur, nom, attribut)] que lit un élément : tout nom lu sur un
    receveur connu (RECEIVERS), et toute méthode appelée sur un autre
    (RE_CALL). Receveur normalisé, sans blancs (`request.website`)."""
    lst = []
    for attribut, code in expressions(el):
        for m in RE_RECEIVER.finditer(code):
            receveur = re.sub(r"\s+", "", m.group(1))
            lst.append((receveur, m.group(2), attribut))
        for m in RE_CALL.finditer(code):
            receveur = re.sub(r"\s+", "", m.group(1)).rstrip(".")
            if m.group(2) in BUILTIN_METHODS:
                continue
            if (receveur, m.group(2), attribut) not in lst:
                lst.append((receveur, m.group(2), attribut))
    return lst


def elements(racine):
    return [e for e in racine.iter() if isinstance(e.tag, str)]


def names_in(racine):
    """{nom} que lit used_names, partout dans l'arbre."""
    return {nom for el in elements(racine) for _r, nom, _a in used_names(el)}


def faulty(racine, absents):
    """[élément] dont une expression lit un nom absent, dans l'ordre du
    document."""
    return [
        el
        for el in elements(racine)
        if any(nom in absents for _r, nom, _a in used_names(el))
    ]


def describe(el, absents):
    """« receveur.nom » lus par l'élément, et l'attribut qui les porte."""
    vus = []
    for receveur, nom, attribut in used_names(el):
        if nom in absents and (receveur, nom, attribut) not in vus:
            vus.append((receveur, nom, attribut))
    return {
        "names": [f"{r}.{n}" for r, n, _a in vus],
        "where": ", ".join(
            f'{a}="{" ".join((el.get(a) or "").split())[:160]}"'
            for a in dict.fromkeys(a for _r, _n, a in vus)
        ),
    }


# ---------------------------------------------------------------------------
# Sources


def available_versions(root="."):
    """[n] des checkouts `odoo<n>.0/` présents, du plus ancien au plus
    récent."""
    lst = []
    for chemin in glob.glob(os.path.join(root, "odoo*.0")):
        m = re.fullmatch(r"odoo(\d+)\.0", os.path.basename(chemin))
        if m and os.path.isdir(chemin):
            lst.append(int(m.group(1)))
    return sorted(lst)


def source_tree(version, root="."):
    return os.path.join(root, f"odoo{int(version)}.0")


def defined_names(noms, arbre):
    """{nom} de `noms` que définit un fichier Python de l'arbre, ou None
    si l'arbre manque ou que la recherche échoue.

    `def nom` ou `nom =` (et non `==`) n'importe où : une affectation de
    variable locale compte comme définition, ce qui rend l'outil plus
    prudent, jamais moins.
    """
    noms = sorted({n for n in noms if re.fullmatch(r"[A-Za-z_]\w*", n)})
    if not noms:
        return set()
    if not os.path.isdir(arbre):
        return None
    alternance = "|".join(noms)
    motif = (
        rf"def[[:space:]]+({alternance})\b"
        rf"|\b({alternance})[[:space:]]*=([^=]|$)"
    )
    # Les tests et les scripts de migration ne sont pas du code chargé :
    # `def clean_url` d'un test de la cible n'en fait pas une méthode.
    exclus = [f"--exclude-dir={d}" for d in EXCLUDED_DIRS]
    resultat = subprocess.run(
        ["grep", "-rhoE", "--include=*.py", *exclus, motif, arbre],
        capture_output=True,
        text=True,
    )
    if resultat.returncode not in (0, 1):
        return None
    trouves = set()
    for ligne in resultat.stdout.splitlines():
        m = re.search(rf"\b({alternance})\b", ligne)
        if m:
            trouves.add(m.group(1))
    return trouves


def absent_names(noms, version, root="."):
    """{nom: dernière version qui le définit} des noms que la cible ne
    définit plus. None quand les sources de la cible manquent.

    Un nom défini par aucune version antérieure disponible n'est pas
    rendu : il vient d'un code que l'arbre ne contient pas.
    """
    presents = defined_names(noms, source_tree(version, root))
    if presents is None:
        return None
    restants = set(noms) - presents
    absents = {}
    for v in reversed(available_versions(root)):
        if not restants or v >= int(version):
            continue
        trouves = defined_names(restants, source_tree(v, root)) or set()
        for nom in trouves:
            absents[nom] = f"{v}.0"
        restants -= trouves
    return absents


def module_dirs(version, module, root="."):
    """Les dossiers du module dans le checkout, le cœur d'abord."""
    arbre = source_tree(version, root)
    motifs = (
        os.path.join(arbre, "odoo", "addons", module),
        os.path.join(arbre, "odoo", "odoo", "addons", module),
        os.path.join(arbre, "odoo", "openerp", "addons", module),
        os.path.join(arbre, "addons", "*", module),
    )
    lst = []
    for motif in motifs:
        for chemin in sorted(glob.glob(motif)):
            if any(
                os.path.isfile(os.path.join(chemin, m))
                for m in ("__manifest__.py", "__openerp__.py")
            ):
                lst.append(chemin)
    return lst


_SOURCE_CACHE = {}


def source_arch(version, key, root="."):
    """L'arch, en texte, de la vue `key` dans les sources de la version.

    `<template id>` ou `<record model="ir.ui.view">` dont l'id est
    `key` ou sa partie après le module. None si le module manque ou que
    la clé y est définie zéro ou plusieurs fois.
    """
    cle = (int(version), key, root)
    if cle in _SOURCE_CACHE:
        return _SOURCE_CACHE[cle]
    from lxml import etree

    module, _, ident = (key or "").partition(".")
    trouves = []
    dossiers = module_dirs(version, module, root) if ident else []
    for dossier in dossiers[:1]:
        for chemin, sous, fichiers in os.walk(dossier):
            sous[:] = [s for s in sous if s not in ("static", "i18n")]
            for nom in sorted(fichiers):
                if not nom.endswith(".xml"):
                    continue
                try:
                    arbre = etree.parse(os.path.join(chemin, nom)).getroot()
                except Exception:
                    continue
                for el in arbre.iter("template", "record"):
                    if el.get("id") not in (ident, key):
                        continue
                    if el.tag == "template":
                        trouves.append(el)
                    elif el.get("model") == "ir.ui.view":
                        champ = el.find("field[@name='arch']")
                        if champ is not None and len(champ):
                            trouves.append(champ[0])
    arch = None
    if len(trouves) == 1:
        arch = etree.tostring(trouves[0], encoding="unicode")
    _SOURCE_CACHE[cle] = arch
    return arch


# ---------------------------------------------------------------------------
# Comparaison


def _blanc(texte):
    return " ".join((texte or "").split())


def _attrs(el, with_text):
    return sorted(
        (nom, _blanc(valeur))
        for nom, valeur in el.attrib.items()
        if nom not in rscv.ATTR_IGNORED
        and not nom.startswith(rscv.ATTR_IGNORED_PREFIX)
        and (with_text or nom not in TRANSLATABLE_ATTRS)
    )


def key_of(el, with_text=True):
    """La clé d'un élément seul : balise et attributs."""
    return repr((el.tag, _attrs(el, with_text)))


def canon(el, with_text=True):
    """La forme canonique d'un élément et de tout ce qu'il contient.

    Commentaires écartés (leur texte, pas la queue qui les suit) ; blancs
    ramenés à un espace ; textes et attributs traduisibles écartés quand
    `with_text` est faux.
    """
    parts = [el.tag, _attrs(el, with_text)]
    if with_text:
        parts.append(_blanc(el.text))
    for enfant in el:
        if isinstance(enfant.tag, str):
            parts.append(canon(enfant, with_text))
        if with_text:
            parts.append(_blanc(enfant.tail))
    return repr(parts)


def kids(el):
    return [e for e in el if isinstance(e.tag, str)]


def _between(parent, run):
    """Les nœuds de `parent` du premier au dernier de `run`, commentaires
    compris."""
    noeuds = list(parent)
    return noeuds[noeuds.index(run[0]) : noeuds.index(run[-1]) + 1]


def inner_text(parent, run):
    """Le texte qui sépare les éléments de `run` dans `parent` : les
    queues de tous ses nœuds sauf le dernier, blancs ramenés à un espace.
    `canon` ne voit pas ces queues, la greffe les remplace."""
    return " ".join(
        filter(None, (_blanc(n.tail) for n in _between(parent, run)[:-1]))
    )


def terms(el):
    """[texte] traduisible d'un élément dans l'ordre du document : son
    texte, ses attributs traduisibles, puis pour chaque enfant ses
    termes et sa queue. Deux éléments de même structure rendent des
    listes de même longueur, alignées terme à terme."""
    lst = [_blanc(el.text)]
    traduisibles = sorted(TRANSLATABLE_ATTRS & set(el.attrib))
    lst += [_blanc(el.get(a)) for a in traduisibles]
    for enfant in el:
        if isinstance(enfant.tag, str):
            lst += terms(enfant)
        lst.append(_blanc(enfant.tail))
    return lst


def run_terms(parent, run):
    """`terms` de chaque élément de `run` et des queues qui les
    séparent."""
    lst = []
    noeuds = _between(parent, run)
    for i, n in enumerate(noeuds):
        if isinstance(n.tag, str):
            lst += terms(n)
        if i < len(noeuds) - 1:
            lst.append(_blanc(n.tail))
    return lst


def translations(ref_arch, lang_arch):
    """{terme de référence: {traductions}} lus en alignant terme à terme
    deux langues d'une même vue ; {} quand leurs structures diffèrent."""
    a, b = fcr.parse(ref_arch), fcr.parse(lang_arch)
    if a is None or b is None or canon(a, False) != canon(b, False):
        return {}
    dct = {}
    for x, y in zip(terms(a), terms(b)):
        if x:
            dct.setdefault(x, set()).add(y)
    return dct


def translation_kept(ref_terms, lang_terms, connues):
    """Vrai quand chaque terme d'une langue est vide, identique à celui
    de la référence, ou une traduction que le module connaît : sinon la
    personne l'a retouché, et la greffe l'effacerait."""
    if len(ref_terms) != len(lang_terms):
        return False
    return all(
        y == x or y in connues.get(x, ())
        for x, y in zip(ref_terms, lang_terms)
        if x or y
    )


def path_of(el):
    """[élément] de la racine (exclue) jusqu'à `el` (inclus)."""
    lst = []
    while el is not None and el.getparent() is not None:
        lst.append(el)
        el = el.getparent()
    return list(reversed(lst))


def locate(racine, chemin, with_text=True):
    """L'élément de `racine` au bout du chemin de clés.

    Rend (élément, "") quand chaque pas désigne un seul enfant,
    (None, "absent") quand un pas n'en désigne aucun, (None,
    "ambiguous") quand il en désigne plusieurs.
    """
    noeud = racine
    for pas in chemin:
        cle = key_of(pas, with_text)
        candidats = [e for e in kids(noeud) if key_of(e, with_text) == cle]
        if not candidats:
            return None, "absent"
        if len(candidats) > 1:
            return None, AMBIGUOUS
        noeud = candidats[0]
    return noeud, ""


def block_of(el, ancienne, cible, absents, with_text=True):
    """Ce que l'on peut faire de l'élément fautif `el` d'une copie.

    Rend {"status", "parent", "run", "graft", "detail"} : `run` les
    enfants de `parent` (dans la copie) à remplacer, `graft` leurs
    équivalents dans la cible, quand `status` vaut GRAFT.
    """
    x = el
    while x.getparent() is not None:
        parent = x.getparent()
        chemin = path_of(parent)
        p_old, pourquoi = locate(ancienne, chemin, with_text)
        if pourquoi == AMBIGUOUS:
            return {"status": AMBIGUOUS, "detail": "old parent"}
        if p_old is None:
            x = parent
            continue
        p_tgt, pourquoi = locate(cible, chemin, with_text)
        if pourquoi == AMBIGUOUS:
            return {"status": AMBIGUOUS, "detail": "target parent"}
        if p_tgt is None:
            x = parent
            continue
        anciens, cibles, copies = kids(p_old), kids(p_tgt), kids(parent)
        co = [canon(e, with_text) for e in anciens]
        ct = [canon(e, with_text) for e in cibles]
        cc = [canon(e, with_text) for e in copies]
        rangs = [i for i, c in enumerate(co) if c == canon(x, with_text)]
        if not rangs:
            return {"status": EDITED, "detail": "block"}
        if len(rangs) > 1:
            return {"status": AMBIGUOUS, "detail": "repeated block"}
        k = rangs[0]
        opcodes = difflib.SequenceMatcher(
            None, co, ct, autojunk=False
        ).get_opcodes()
        rang = next(i for i, op in enumerate(opcodes) if op[1] <= k < op[2])
        genre, i1, i2, j1, j2 = opcodes[rang]
        if genre == "equal":
            return {"status": AMBIGUOUS, "detail": "target keeps the block"}
        voisins = [
            op
            for op in (opcodes[rang - 1 : rang] + opcodes[rang + 1 : rang + 2])
            if op[0] == "equal"
        ]
        if not voisins:
            return {"status": AMBIGUOUS, "detail": "no anchor"}
        debut = copies.index(x) - (k - i1)
        if debut < 0 or cc[debut : debut + i2 - i1] != co[i1:i2]:
            return {"status": EDITED, "detail": "neighbours"}
        run = copies[debut : debut + i2 - i1]
        if with_text and inner_text(parent, run) != inner_text(
            p_old, anciens[i1:i2]
        ):
            return {"status": EDITED, "detail": "block text"}
        if j1 == j2:
            return {"status": NO_EQUIVALENT, "detail": ""}
        greffe = cibles[j1:j2]
        if any(faulty(e, absents) for e in greffe):
            return {"status": NO_EQUIVALENT, "detail": "target block"}
        return {
            "status": GRAFT,
            "parent": parent,
            "run": run,
            "graft": greffe,
            "detail": "",
        }
    return {"status": NO_EQUIVALENT, "detail": "root"}


def graft(parent, run, greffe):
    """Remplacer `run` (enfants contigus de `parent`, commentaires entre
    eux compris) par des copies de `greffe` et de ce qui les sépare dans
    la cible. La queue du dernier remplacé passe au dernier greffé, pour
    que l'indentation qui suit le bloc reste."""
    noeuds = list(parent)
    a, b = noeuds.index(run[0]), noeuds.index(run[-1])
    queue = run[-1].tail
    source = list(greffe[0].getparent())
    sa, sb = source.index(greffe[0]), source.index(greffe[-1])
    neufs = [copy.deepcopy(n) for n in source[sa : sb + 1]]
    for n in noeuds[a : b + 1]:
        parent.remove(n)
    for i, n in enumerate(neufs):
        parent.insert(a + i, n)
    neufs[-1].tail = queue


def serialize(el):
    from lxml import etree

    return etree.tostring(el, encoding="unicode", with_tail=False)


def similarity(copie, ancienne, with_text=True):
    a = [key_of(e, with_text) for e in elements(copie)]
    b = [key_of(e, with_text) for e in elements(ancienne)]
    return difflib.SequenceMatcher(None, a, b, autojunk=False).ratio()


def plan_arch(arch, olds, target_arch, absents, with_text=True):
    """Greffer ce qui peut l'être dans une arch de copie.

    `olds` : [(version, arch)] des jumelles anciennes ; `target_arch` :
    la jumelle cible. Rend (nouvelle arch ou None, [item]) ; chaque item
    porte names, where, status, detail, version, old, new.
    """
    from lxml import etree

    copie = fcr.parse(arch)
    cible = fcr.parse(target_arch)
    if copie is None:
        return None, []
    anciennes = [(v, fcr.parse(a)) for v, a in olds]
    anciennes = [(v, r) for v, r in anciennes if r is not None]
    anciennes.sort(
        key=lambda p: (similarity(copie, p[1], with_text), p[0]),
        reverse=True,
    )
    items = []
    # Les éléments eux-mêmes et non leur id() : lxml recrée ses objets
    # Python à chaque accès, et un id() libéré peut être réattribué.
    vus = []
    change = False
    while True:
        restants = [e for e in faulty(copie, absents) if e not in vus]
        if not restants:
            break
        el = restants[0]
        item = describe(el, absents)
        if cible is None or not anciennes:
            vus.append(el)
            item.update(status=NO_EQUIVALENT, detail="no twin", version="")
            items.append(item)
            continue
        premier = None
        for version, ancienne in anciennes:
            r = block_of(el, ancienne, cible, absents, with_text)
            premier = premier or dict(r, version=version)
            if r["status"] == GRAFT:
                premier = dict(r, version=version)
                break
        if premier["status"] != GRAFT:
            vus.append(el)
            item.update(
                status=premier["status"],
                detail=premier["detail"],
                version=premier["version"],
            )
            items.append(item)
            continue
        # Le bloc emporte souvent d'autres lectures fautives que la
        # première : toutes sont nommées, la greffe les règle ensemble.
        noms = [
            n
            for e in premier["run"]
            for f in faulty(e, absents)
            for n in describe(f, absents)["names"]
        ]
        item["names"] = list(dict.fromkeys(item["names"] + noms))
        item.update(
            status=GRAFT,
            detail="",
            version=premier["version"],
            old="\n".join(serialize(e) for e in premier["run"]),
            new="\n".join(serialize(e) for e in premier["graft"]),
            terms=run_terms(premier["parent"], premier["run"]),
        )
        graft(premier["parent"], premier["run"], premier["graft"])
        change = True
        items.append(item)
    neuve = etree.tostring(copie, encoding="unicode") if change else None
    return neuve, items


def plan_view(langs, olds, target_langs, absents):
    """{"langs": {langue: arch} à écrire ou {}, "items": [...]} d'une
    copie, langue par langue.

    Les items sont ceux de la langue de référence. Une langue dont les
    greffes diffèrent de la référence empêche toute écriture : ses items
    greffables passent à EDITED.
    """
    ref = next((lg for lg in REFERENCE_LANGS if lg in langs), None)
    if ref is None:
        ref = sorted(langs)[0] if langs else None
    if ref is None:
        return {"langs": {}, "items": []}
    defaut = target_langs.get("en_US") or next(
        iter(target_langs.values()), None
    )
    neuves = {}
    items_ref = []
    coherent = True
    for langue in [ref] + sorted(lg for lg in langs if lg != ref):
        cible = target_langs.get(langue, defaut)
        neuve, items = plan_arch(
            langs[langue],
            olds,
            cible,
            absents,
            with_text=langue in REFERENCE_LANGS,
        )
        if langue == ref:
            items_ref = items
        elif [i["status"] for i in items] != [
            i["status"] for i in items_ref
        ]:
            coherent = False
        else:
            connues = translations(defaut, cible)
            coherent = coherent and all(
                translation_kept(r["terms"], i["terms"], connues)
                for r, i in zip(items_ref, items)
                if i["status"] == GRAFT
            )
        neuves[langue] = neuve if neuve is not None else langs[langue]
    for i in items_ref:
        i.pop("terms", None)
    if not any(i["status"] == GRAFT for i in items_ref):
        return {"langs": {}, "items": items_ref}
    if not coherent:
        for i in items_ref:
            if i["status"] == GRAFT:
                i.update(status=EDITED, detail="translation")
                i.pop("old", None)
                i.pop("new", None)
        return {"langs": {}, "items": items_ref}
    return {"langs": neuves, "items": items_ref}


# ---------------------------------------------------------------------------
# Base


def scan(database, version, root="."):
    """Le relevé de `database` pour la cible `version`.

    Rend {database, version, jsonb, error, absent, views} ; chaque vue
    porte id, key, items et, quand une greffe s'écrit, `langs`.
    """
    rapport = {
        "database": database,
        "version": "",
        "jsonb": False,
        "error": "",
        "absent": {},
        "views": [],
    }
    try:
        cible = int(str(version).split(".")[0])
    except ValueError:
        rapport["error"] = f"version: {version}"
        return rapport
    rapport["version"] = f"{cible}.0"
    jsonb = fcr.arch_is_jsonb(database)
    rapport["jsonb"] = jsonb
    copies = fcr.cow_copies(database, jsonb)
    if copies is None:
        rapport["error"] = f"{t('Cannot read the database: ')}{database}"
        return rapport
    racines = {}
    noms = set()
    for c in copies:
        racine = fcr.parse(fcr.any_lang(c["arch"]))
        if racine is not None:
            racines[c["id"]] = racine
            noms |= names_in(racine)
    if not noms:
        return rapport
    absents = absent_names(noms, cible, root)
    if absents is None:
        rapport["error"] = (
            f"{t('No sources for the target version:')}"
            f" {source_tree(cible, root)}"
        )
        return rapport
    rapport["absent"] = absents
    if not absents:
        return rapport
    fautives = [
        c
        for c in copies
        if c["id"] in racines and faulty(racines[c["id"]], absents)
    ]
    if not fautives:
        return rapport
    jumelles = fcr.module_twins(database, jsonb, [c["key"] for c in fautives])
    if jumelles is None:
        rapport["error"] = f"{t('Cannot read the database: ')}{database}"
        return rapport
    versions = [v for v in available_versions(root) if v < cible]
    for c in fautives:
        olds = [
            (v, a)
            for v in versions
            for a in [source_arch(v, c["key"], root)]
            if a
        ]
        target_langs = fcr.langs_of(jumelles.get(c["key"]))
        if not target_langs:
            source = source_arch(cible, c["key"], root)
            target_langs = {"": source} if source else {}
        vue = plan_view(fcr.langs_of(c["arch"]), olds, target_langs, absents)
        # Un bloc qui ne se greffe pas laisse la copie en 500 : elle est
        # archivée entière, et ses éventuelles greffes avec elle — mais
        # seulement quand une vue module de même clé prend sa place. Une
        # page ou un gabarit fait dans l'éditeur n'en a pas : archivé, il
        # disparaîtrait du site (une page inactive rend 404) ; il reste
        # signalé, à reprendre à la main.
        archive = bool(c["key"] and jumelles.get(c["key"])) and any(
            i["status"] != GRAFT for i in vue["items"]
        )
        rapport["views"].append(
            {
                "id": c["id"],
                "key": c["key"] or "",
                "langs": None if archive else vue["langs"],
                "archive": archive,
                "arch_all": fcr.langs_of(c["arch"]),
                "items": vue["items"],
            }
        )
    return rapport


def to_graft(rapport):
    return [
        v
        for v in rapport.get("views") or []
        if v.get("langs") and not v.get("archive")
    ]


def to_archive(rapport):
    """Les copies dont un bloc ne se greffe pas : mises de côté comme
    neutralize_cow_views le fait — clé préfixée, désactivées —, le site
    rend alors la vue module, et `neutralize_cow_views.py --restore` les
    rend telles quelles."""
    return [v for v in rapport.get("views") or [] if v.get("archive")]


def archive_sql(vues):
    """Préfixer la clé et désactiver, une fois : une copie déjà préfixée
    n'est pas reprise."""
    ids = ", ".join(str(int(v["id"])) for v in vues)
    prefixe = ncv.DEFAULT_PREFIX
    return (
        f"UPDATE ir_ui_view SET key = '{prefixe}.' || key, active = false"
        f" WHERE id IN ({ids}) AND key NOT LIKE '{prefixe}.%';"
    )


def remaining(rapport):
    """Les items que ni la greffe ni l'archivage ne traitent."""
    return [
        i
        for v in rapport.get("views") or []
        if not v.get("archive")
        for i in v["items"]
        if i["status"] != GRAFT
    ]


def backup(database, vue, directory):
    """Écrire l'arch d'avant la greffe, toutes langues, et rendre le
    chemin. Les blocs greffés y sont listés avec leur remplaçant."""
    os.makedirs(directory, exist_ok=True)
    stamp = datetime.datetime.now().strftime("%Y%m%d_%H%M%S")
    chemin = os.path.join(directory, f"{vue['key']}_{vue['id']}_{stamp}.json")
    with open(chemin, "w", encoding="utf-8") as fh:
        json.dump(
            {
                "database": database,
                "id": vue["id"],
                "key": vue["key"],
                "saved_at": stamp,
                "arch_db_all": vue["arch_all"],
                "grafts": [
                    {k: i.get(k) for k in ("names", "version", "old", "new")}
                    for i in vue["items"]
                    if i["status"] == GRAFT
                ],
            },
            fh,
            indent=2,
            ensure_ascii=False,
        )
    return chemin


def default_backup_dir(database):
    return os.path.join(
        "private", "odoo", "migration", database, "cow_graft"
    )


def apply(database, rapport, directory=None):
    """Sauvegarder puis greffer et archiver, en une transaction.

    Rend [chemins des sauvegardes], ou None quand l'écriture échoue.
    """
    vues = to_graft(rapport)
    archivees = to_archive(rapport)
    if not (vues or archivees):
        return []
    directory = directory or default_backup_dir(database)
    chemins = [backup(database, v, directory) for v in vues + archivees]
    lst_sql = [
        fcr.write_arch_sql(v["id"], v["langs"], rapport["jsonb"])
        for v in vues
    ]
    if archivees:
        lst_sql.append(archive_sql(archivees))
    sql = "BEGIN;\n" + "\n".join(lst_sql) + "\nCOMMIT;"
    if fcr.run_psql(database, sql, read_only=False) is None:
        return None
    return chemins


def public(rapport):
    """Le relevé sans les arch : ce que garde la progression."""
    return {
        "version": rapport.get("version") or "",
        "error": rapport.get("error") or "",
        "views": [
            {
                "id": v["id"],
                "key": v["key"],
                "archive": bool(v.get("archive")),
                "items": [
                    {
                        k: i.get(k) or ""
                        for k in ("names", "where", "status", "detail")
                    }
                    | {"version": str(i.get("version") or "")}
                    for i in v["items"]
                ],
            }
            for v in rapport.get("views") or []
        ],
    }


STATUS_LABEL = {
    GRAFT: "graft from the module twin",
    EDITED: "the block was edited: kept, to redo by hand",
    AMBIGUOUS: "no unambiguous equivalent in the module: kept",
    NO_EQUIVALENT: "the module dropped the block: kept",
}


def render(rapport):
    vues = rapport.get("views") or []
    if not vues:
        return [f"✅ {t('No website copy calls a method the version removed')}"]
    lignes = [
        f"🌿 {len(vues)}"
        f" {t('website copy(ies) call a method the version removed')}"
    ]
    for vue in vues:
        lignes.append(f"   [{vue['id']}] {vue['key']}")
        for i in vue["items"]:
            origine = f" ({i['version']}.0)" if i.get("version") else ""
            statut = t(STATUS_LABEL[i["status"]])
            lignes.append(
                f"      {', '.join(i['names'])} : {statut}"
                + (origine if i["status"] == GRAFT else "")
            )
        if vue.get("archive"):
            lignes.append(
                f"      → {t('archived whole: the site shows the module view')}"
            )
    return lignes


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    parser.add_argument("-d", "--database", required=True)
    parser.add_argument(
        "-t", "--version", required=True, help="target version, e.g. 18"
    )
    parser.add_argument("--root", default=".", help="ERPLibre checkout")
    parser.add_argument(
        "--apply", action="store_true", help="graft (default: report)"
    )
    parser.add_argument("--backup-dir", default=None)
    parser.add_argument("--json", action="store_true", help="machine output")
    args = parser.parse_args(argv)
    rapport = scan(args.database, args.version, args.root)
    if (
        not rapport["error"]
        and args.apply
        and (to_graft(rapport) or to_archive(rapport))
    ):
        if apply(args.database, rapport, args.backup_dir) is None:
            print(f"❌ {t('The correction failed.')}")
            return 2
        rapport = scan(args.database, args.version, args.root)
    if args.json:
        print(json.dumps(public(rapport), indent=2, ensure_ascii=False))
    elif rapport["error"]:
        print(f"❌ {rapport['error']}")
    else:
        print("\n".join(render(rapport)))
    if rapport["error"]:
        return 2
    return 1 if rapport["views"] else 0


if __name__ == "__main__":
    sys.exit(main())
