#!/usr/bin/env python3
# © 2021-2026 TechnoLibre (http://www.technolibre.ca)
# License AGPL-3.0 or later (http://www.gnu.org/licenses/agpl)

"""Les vues personnalisées qui nomment un champ que le palier a renommé.

OpenUpgrade renomme les colonnes et les champs ; il ne réécrit pas l'arch
d'une vue qu'aucun module ne recharge. Une copie de site (`website_id`),
une vue retouchée (`arch_updated`) ou une vue sans xmlid modifiable reste
figée sur la version où on l'a écrite, et l'expression QWeb qui lit
`product_variant.image_variant` lève une AttributeError au rendu de la
cible : la page rend 500.

Ce que l'outil cherche dans ces vues :

  expression QWeb    t-value, t-field, t-esc, t-out, t-raw, t-if, t-elif,
                     t-foreach, t-options, t-att-* et les morceaux
                     {{ }} / #{ } des t-attf-* — chaque segment d'une
                     chaîne pointée est un champ possible
  image_url()        `website.image_url(record, 'image_medium')`
  preview_image      le champ nommé dans le t-options d'un t-field
  /web/image         `/web/image/<modèle>/<id>/<champ>`, la même sous
                     `/website/image/` (suivie ou non de `/<l>x<h>`) et
                     la forme `?model=…&field=…` : le modèle y est
                     littéral
  kanban_image()     `kanban_image('res.partner', 'image_small', …)`
  <field name>       dans une vue non QWeb, sur le modèle de la vue

Les renommages viennent de six sources, par ordre de préséance quand
plusieurs nomment le même (modèle, champ) (`all_renames`) :

  openupgrade           les tuples (modèle, table, ancien, nouveau) des
                        scripts de migration du fork OpenUpgrade de la
                        version cible, lus par analyse syntaxique
  curated               une table tenue ici (`CURATED`) pour ceux
                        qu'OpenUpgrade fait autrement qu'en renommant —
                        les champs image d'Odoo 13, recopiés par pièce
                        jointe
  registry              en 13, tout modèle du registre de la cible qui
                        porte `image.mixin` (`registry_renames`)
  openupgrade_legacy    un script qui recopie une colonne mise de côté
                        (`get_legacy_name("ancien")`) dans un champ que
                        l'analyse du même dossier note NEW, l'ancien y
                        étant DEL (`legacy_renames`)
  openupgrade_analysis  une paire DEL/NEW de l'analyse du fork, sur un
                        même modèle, aux noms apparentés et aux types
                        compatibles, seule de chacun (`pair_analysis`)
  registry_suffix       un `X_date` devenu `X_datetime` que seul le
                        registre de la cible révèle — un champ calculé
                        non stocké n'est ni dans les scripts ni dans
                        l'analyse (`suffix_renames`)

Les paires de l'analyse recoupent le plus souvent un tuple du fork :
elles servent de repli là où une source supérieure se trompe de champ.

Un renommage ne s'applique que si le registre de la cible le confirme :
le modèle existe, porte le nouveau champ et n'a plus l'ancien. La
préséance ne départage que des renommages confirmés : celui qu'une
source supérieure propose et que le registre refuse cède la place au
suivant. Le registre est lu par un `odoo-bin shell` de la version
active.

Une expression ne dit pas le modèle de son objet. Une variable posée
dans l'arch le donne : `t-set="v" t-value="a.b"` et `t-foreach="a.b"
t-as="v"` donnent à `v` le comodèle de `b`, suivi dans les relations du
registre (`infer_types`). À défaut, le nom de la variable départage (`product_variant`, `partner_id`) ; sans indice, le
renommage ne s'applique que s'il est le même pour tous les modèles et
qu'aucun modèle de la cible ne garde l'ancien nom. Le reste est rendu
sans être touché, avec les `t-field` qui nomment un champ qu'aucun
modèle de la cible ne porte.

Lecture seule par défaut. `--apply` écrit toutes les langues de l'arch
en une transaction, puis relit et refait l'analyse pour vérifier.

Codes de sortie : 0 rien à réécrire, 1 il reste à réécrire, 2 l'outil a
échoué.
"""

import argparse
import ast
import glob
import json
import os
import re
import sys

sys.path.append(
    os.path.normpath(os.path.join(os.path.dirname(__file__), "..", "..", ".."))
)

from script import lib_processus  # noqa: E402
from script.odoo.migration import database_cleanup  # noqa: E402
from script.odoo.migration import fix_cow_render as fcr  # noqa: E402

try:
    from script.todo.todo_i18n import t
except Exception:  # pragma: no cover - repli si i18n indisponible

    def t(key: str) -> str:
        return key


# Les modèles qui adoptent `image.mixin` en 13 : le triple image /
# image_medium / image_small devient image_1920 / image_128 / image_128.
# image_medium mesurait 128 px et image_small 64 px ; la 13 n'a pas de
# taille plus petite que 128. Le registre de la cible écarte un modèle de
# la liste qui n'existe pas ou n'a pas suivi.
IMAGE_MIXIN_13 = (
    "fleet.vehicle",
    "fleet.vehicle.model",
    "fleet.vehicle.model.brand",
    "hr.employee",
    "im_livechat.channel",
    "lunch.product",
    "mail.channel",
    "payment.acquirer",
    "pos.category",
    "product.product",
    "product.public.category",
    "product.template",
    "res.partner",
    "res.users",
    "slide.channel",
)

# Les champs que pose `image.mixin` en 13 : un modèle de la cible qui les
# porte tous a adopté le mixin, et ses anciens champs image suivent la
# même table que IMAGE_MIXIN_13.
IMAGE_MIXIN_FIELDS_13 = ("image_1920", "image_1024", "image_512", "image_128")

# {version cible: [(modèles, ancien, nouveau)]}
CURATED = {
    13: [
        (IMAGE_MIXIN_13, "image", "image_1920"),
        (IMAGE_MIXIN_13, "image_medium", "image_128"),
        (IMAGE_MIXIN_13, "image_small", "image_128"),
        (("product.product",), "image_variant", "image_variant_1920"),
    ],
}

# Des segments de nom de modèle qui ne désignent rien à eux seuls.
GENERIC_SEGMENT = {"res", "ir", "public", "model", "base"}

# Les noms de variable usuels d'un modèle, que son nom technique ne donne
# pas.
MODEL_ALIASES = {
    "res.partner": ("partner", "contact", "author", "customer"),
    "res.users": ("user",),
    "product.product": ("variant",),
    "product.public.category": ("categ",),
    "hr.employee": ("employee",),
}

# Les attributs QWeb dont la valeur est une expression Python.
EXPR_ATTRS = (
    "t-value",
    "t-field",
    "t-esc",
    "t-out",
    "t-raw",
    "t-if",
    "t-elif",
    "t-foreach",
)
EXPR_PREFIXES = ("t-att-", "t-options")

RE_STRING = re.compile(r"'(?:\\.|[^'\\])*'|\"(?:\\.|[^\"\\])*\"")
# Une chaîne pointée : un nom suivi d'au moins un « .nom », ou une
# parenthèse fermante suivie de « .nom » (`x.sudo().image`).
RE_CHAIN = re.compile(
    r"(?:(?<![\w.])[A-Za-z_]\w*|\))(?:\s*\.\s*[A-Za-z_]\w*)+"
)
RE_NAME = re.compile(r"[A-Za-z_]\w*")
RE_FORMAT_CHUNK = re.compile(r"\{\{(.*?)\}\}|#\{(.*?)\}", re.S)
RE_IMAGE_URL = re.compile(
    r"image_url\(\s*(?P<recv>[A-Za-z_][\w.]*)\s*,\s*(?P<q>['\"])"
    r"(?P<field>[A-Za-z_]\w*)(?P=q)"
)
RE_PREVIEW = re.compile(
    r"(?P<k>['\"])preview_image(?P=k)\s*:\s*(?P<q>['\"])"
    r"(?P<field>[A-Za-z_]\w*)(?P=q)"
)
RE_WEB_IMAGE = re.compile(
    r"/web(?:site)?/image/(?P<model>[a-z_]\w*(?:\.\w+)+)/[^/'\"\s?]+/"
    r"(?P<field>[A-Za-z_]\w*)"
)
RE_WEB_IMAGE_QUERY = re.compile(
    r"/web(?:site)?/image\?[^'\"\s]*?model=(?P<model>[\w.]+)[^'\"\s]*?"
    r"field=(?P<field>[A-Za-z_]\w*)"
)
RE_KANBAN_IMAGE = re.compile(
    r"kanban_image\(\s*['\"](?P<model>[\w.]+)['\"]\s*,\s*['\"]"
    r"(?P<field>[A-Za-z_]\w*)['\"]"
)


# ---------------------------------------------------------------------------
# Sources des renommages


def openupgrade_root(version, root="."):
    """Le fork OpenUpgrade de la version, tel que le checkout le range."""
    return os.path.join(root, f"odoo{version}.0", "OCA_OpenUpgrade")


def openupgrade_scripts(version, root="."):
    """Les scripts de migration d'OpenUpgrade VERS cette version.

    Jusqu'à la 13, le fork est un Odoo complet et les scripts vivent sous
    `migrations/<version>.*` de chaque module ; depuis la 14, sous
    `openupgrade_scripts/scripts/<module>/<version>.*`.
    """
    base = openupgrade_root(version, root)
    motifs = (
        f"addons/*/migrations/{version}.0*/*.py",
        f"odoo/addons/*/migrations/{version}.0*/*.py",
        f"openupgrade_scripts/scripts/*/{version}.0*/*.py",
    )
    return sorted(
        {f for m in motifs for f in glob.glob(os.path.join(base, m))}
    )


def renames_in_source(texte):
    """Les (modèle, ancien, nouveau) des tuples de renommage d'un script.

    La forme d'`openupgrade.rename_fields` : quatre chaînes, (modèle,
    table, ancien, nouveau), la table étant le modèle aux points près.
    Ce second critère écarte les autres quadruplets de chaînes qu'un
    script peut porter. Un script illisible ne rend rien.
    """
    try:
        arbre = ast.parse(texte)
    except (SyntaxError, ValueError):
        return []
    trouves = []
    for noeud in ast.walk(arbre):
        if not isinstance(noeud, (ast.Tuple, ast.List)):
            continue
        if len(noeud.elts) != 4:
            continue
        valeurs = [
            e.value
            for e in noeud.elts
            if isinstance(e, ast.Constant) and isinstance(e.value, str)
        ]
        if len(valeurs) != 4:
            continue
        modele, table, ancien, nouveau = valeurs
        if "." not in modele or table != modele.replace(".", "_"):
            continue
        if not ancien or not nouveau or ancien == nouveau:
            continue
        if (modele, ancien, nouveau) not in trouves:
            trouves.append((modele, ancien, nouveau))
    return trouves


def openupgrade_renames(version, root="."):
    """[{model, old, new, source}] des scripts du fork de cette version."""
    lst = []
    vus = set()
    for chemin in openupgrade_scripts(version, root):
        try:
            with open(chemin, encoding="utf-8") as fichier:
                texte = fichier.read()
        except (OSError, UnicodeDecodeError):
            continue
        for modele, ancien, nouveau in renames_in_source(texte):
            if (modele, ancien) in vus:
                continue
            vus.add((modele, ancien))
            lst.append(
                {
                    "model": modele,
                    "old": ancien,
                    "new": nouveau,
                    "source": "openupgrade",
                }
            )
    return lst


def curated_renames(version):
    """[{model, old, new, source}] de la table tenue ici."""
    lst = []
    for modeles, ancien, nouveau in CURATED.get(int(version), []):
        for modele in modeles:
            lst.append(
                {
                    "model": modele,
                    "old": ancien,
                    "new": nouveau,
                    "source": "curated",
                }
            )
    return lst


def registry_renames(version, models, known=()):
    """[{model, old, new, source}] que le registre de la cible déduit.

    En 13, un modèle qui porte tous les champs d'`image.mixin` et plus
    `image` reçoit les renommages image de `CURATED` — ce qui couvre les
    modèles qu'aucune table ne nomme (`product.image`, un modèle d'un
    module tiers passé au mixin). `known` : les (modèle, ancien) déjà
    fournis par une autre source, qui l'emportent.
    """
    if int(version) != 13:
        return []
    connus = set(known)
    lst = []
    for modele in sorted(models or {}):
        champs = set(models[modele] or ())
        if "image" in champs or not champs.issuperset(IMAGE_MIXIN_FIELDS_13):
            continue
        for modeles, ancien, nouveau in CURATED[13]:
            if modeles is not IMAGE_MIXIN_13 or (modele, ancien) in connus:
                continue
            lst.append(
                {
                    "model": modele,
                    "old": ancien,
                    "new": nouveau,
                    "source": "registry",
                }
            )
    return lst


# Une ligne de champ d'une analyse d'OpenUpgrade :
# `module / modèle / champ (type) : DEL|NEW suite`.
RE_ANALYSIS = re.compile(
    r"^\s*(?P<module>[\w.]+)\s*/\s*(?P<model>[\w.]+)\s*/\s*"
    r"(?P<field>[A-Za-z_]\w*)\s*\((?P<type>\w+)\)\s*:\s*"
    r"(?P<kind>DEL|NEW)\b(?P<rest>.*)$"
)
RE_RELATION = re.compile(r"relation:\s*([\w.]+)")
RE_IDENT = re.compile(r"[a-z_][a-z0-9_]*")


def openupgrade_dirs(version, root="."):
    """Les dossiers `<module>/<version>.*` du fork : scripts et analyses
    d'un même module, dans les deux dispositions d'`openupgrade_scripts`."""
    base = openupgrade_root(version, root)
    motifs = (
        f"addons/*/migrations/{version}.0*",
        f"odoo/addons/*/migrations/{version}.0*",
        f"openupgrade_scripts/scripts/*/{version}.0*",
    )
    return sorted(
        {
            d
            for m in motifs
            for d in glob.glob(os.path.join(base, m))
            if os.path.isdir(d)
        }
    )


def read_text(chemin):
    try:
        with open(chemin, encoding="utf-8") as fichier:
            return fichier.read()
    except (OSError, UnicodeDecodeError):
        return ""


def analysis_text(dossier):
    """Le texte des analyses d'un dossier : `upgrade_analysis*.txt`
    depuis la 14, `openupgrade_analysis*.txt` avant."""
    chemins = sorted(
        glob.glob(os.path.join(dossier, "upgrade_analysis*.txt"))
        + glob.glob(os.path.join(dossier, "openupgrade_analysis*.txt"))
    )
    return "\n".join(read_text(c) for c in chemins)


def analysis_fields(texte):
    """{(modèle, champ): (DEL|NEW, type, relation)} d'une analyse.

    Une même ligne lue dans l'analyse et sa copie `_work` ne compte
    qu'une fois ; un champ à la fois DEL et NEW sur un modèle (deux
    modules) n'est ni l'un ni l'autre et est écarté.
    """
    vus = {}
    doubles = set()
    for ligne in (texte or "").splitlines():
        m = RE_ANALYSIS.match(ligne)
        if not m:
            continue
        cle = (m.group("model"), m.group("field"))
        relation = RE_RELATION.search(m.group("rest"))
        valeur = (
            m.group("kind"),
            m.group("type"),
            relation.group(1) if relation else None,
        )
        if cle in vus and vus[cle][0] != valeur[0]:
            doubles.add(cle)
        vus.setdefault(cle, valeur)
    return {c: v for c, v in vus.items() if c not in doubles}


def compatible_types(ancien, nouveau):
    """Même type, même comodèle quand les deux en nomment un ; ou une
    date devenue datetime."""
    if (ancien[1], nouveau[1]) == ("date", "datetime"):
        return True
    if ancien[1] != nouveau[1]:
        return False
    return not (ancien[2] and nouveau[2] and ancien[2] != nouveau[2])


def related_names(ancien, nouveau, modele):
    """Le nouveau nom dérive-t-il de l'ancien ?

    Trois formes : `X_date` → `X_datetime` ; l'ancien nom suffixé
    (`amount` → `amount_total`) ; l'ancien nom préfixé d'un mot qui est
    un segment du nom du modèle (`type` → `alarm_type` sur
    `x.alarm`). Un préfixe étranger au modèle (`state` → `kanban_state`,
    `account_id` → `other_account_id`) nomme le plus souvent un AUTRE
    champ, ajouté au palier où l'ancien disparaît : il ne s'apparie pas.
    """
    if ancien == nouveau:
        return False
    if ancien.endswith("date") and nouveau == ancien + "time":
        return True
    if nouveau.startswith(ancien + "_"):
        return True
    if not nouveau.endswith("_" + ancien):
        return False
    prefixe = nouveau[: -len(ancien) - 1]
    return bool(set(prefixe.split("_")) & set(re.split(r"[._]", modele)))


def pair_analysis(champs):
    """[(modèle, ancien, nouveau)] des paires DEL/NEW d'une analyse.

    Sur un même modèle, un champ DEL et un champ NEW forment une paire
    quand le nouveau nom dérive de l'ancien (`related_names`) et que
    leurs types sont compatibles (`compatible_types`). La paire doit
    être la seule de chacun des deux : un DEL à deux NEW possibles, ou
    un NEW que deux DEL revendiquent, ne donne rien. Deux noms sans
    rapport ne s'apparient jamais, même seuls de leur type sur le
    modèle : un champ supprimé et un champ ajouté au même palier ne sont
    pas pour autant le même.
    """
    supprimes = {}
    ajoutes = {}
    for (modele, champ), valeur in champs.items():
        cible = supprimes if valeur[0] == "DEL" else ajoutes
        cible.setdefault(modele, {})[champ] = valeur
    paires = []
    for modele in sorted(supprimes):
        candidats = {}
        for ancien, va in supprimes[modele].items():
            for nouveau, vn in ajoutes.get(modele, {}).items():
                lies = related_names(ancien, nouveau, modele)
                if lies and compatible_types(va, vn):
                    candidats.setdefault(ancien, []).append(nouveau)
        revendiques = {}
        for ancien, nouveaux in candidats.items():
            for nouveau in nouveaux:
                revendiques[nouveau] = revendiques.get(nouveau, 0) + 1
        for ancien in sorted(candidats):
            nouveaux = candidats[ancien]
            if len(nouveaux) == 1 and revendiques[nouveaux[0]] == 1:
                paires.append((modele, ancien, nouveaux[0]))
    return paires


def legacy_pairs_in_source(texte):
    """[(ancien, [chaînes])] des appels qui lisent une colonne mise de
    côté.

    Un script met une colonne de côté (`rename_columns` vers None, ou
    vers `get_legacy_name(ancien)`) puis en recopie la valeur par un
    appel qui porte `get_legacy_name("ancien")` en argument : les autres
    chaînes de l'appel, des noms possibles du champ qui reçoit la
    valeur, sont rendues sans être départagées. Un script illisible ne
    rend rien.
    """
    try:
        arbre = ast.parse(texte)
    except (SyntaxError, ValueError):
        return []
    trouves = []
    for noeud in ast.walk(arbre):
        if not isinstance(noeud, ast.Call):
            continue
        anciens = []
        chaines = []
        for arg in list(noeud.args) + [k.value for k in noeud.keywords]:
            ancien = legacy_argument(arg)
            if ancien:
                anciens.append(ancien)
            elif isinstance(arg, ast.Constant) and isinstance(
                arg.value, str
            ):
                if RE_IDENT.fullmatch(arg.value):
                    chaines.append(arg.value)
        for ancien in anciens:
            autres = [c for c in chaines if c != ancien]
            if autres and (ancien, autres) not in trouves:
                trouves.append((ancien, autres))
    return trouves


def legacy_argument(noeud):
    """`ancien` quand le nœud est `….get_legacy_name("ancien")`."""
    if not isinstance(noeud, ast.Call) or len(noeud.args) != 1:
        return None
    fonction = noeud.func
    nom = getattr(fonction, "attr", None) or getattr(fonction, "id", None)
    arg = noeud.args[0]
    if nom != "get_legacy_name":
        return None
    if isinstance(arg, ast.Constant) and isinstance(arg.value, str):
        return arg.value
    return None


def legacy_renames(dossier, champs):
    """[(modèle, ancien, nouveau)] des recopies d'une colonne mise de
    côté, dans un dossier de scripts du fork.

    L'appel ne dit pas le modèle : l'analyse du même dossier le donne.
    La recopie n'est retenue que si l'analyse note, sur un même modèle,
    l'ancien champ DEL et une seule des chaînes de l'appel NEW, d'un type
    compatible (`compatible_types`) — ce qui écarte la table, le modèle
    ou le nom de colonne qu'un appel porte aussi, et le champ qui change
    de nature (un many2one recopié dans un many2many, un booléen dans
    une sélection) : l'expression qui lisait l'ancien n'y lirait pas la
    même chose.
    """
    paires = []
    for chemin in sorted(glob.glob(os.path.join(dossier, "*.py"))):
        for ancien, chaines in legacy_pairs_in_source(read_text(chemin)):
            modeles = {
                m
                for (m, f), v in champs.items()
                if f == ancien and v[0] == "DEL"
            }
            for modele in sorted(modeles):
                nouveaux = {
                    c
                    for c in chaines
                    if champs.get((modele, c), ("",))[0] == "NEW"
                    and compatible_types(
                        champs[(modele, ancien)], champs[(modele, c)]
                    )
                }
                if len(nouveaux) != 1:
                    continue
                paire = (modele, ancien, nouveaux.pop())
                if paire not in paires:
                    paires.append(paire)
    return paires


def analysis_renames(version, root="."):
    """[{model, old, new, source}] que les dossiers du fork laissent
    déduire sans tuple de renommage : les recopies d'une colonne mise de
    côté (`openupgrade_legacy`), puis les paires DEL/NEW de l'analyse
    (`openupgrade_analysis`). La première l'emporte sur un même
    (modèle, champ)."""
    legacy, paires = [], []
    for dossier in openupgrade_dirs(version, root):
        champs = analysis_fields(analysis_text(dossier))
        if not champs:
            continue
        legacy.extend(legacy_renames(dossier, champs))
        paires.extend(pair_analysis(champs))
    lst = []
    vus = set()
    for source, triplets in (
        ("openupgrade_legacy", legacy),
        ("openupgrade_analysis", paires),
    ):
        for modele, ancien, nouveau in triplets:
            if (modele, ancien) in vus:
                continue
            vus.add((modele, ancien))
            lst.append(
                {
                    "model": modele,
                    "old": ancien,
                    "new": nouveau,
                    "source": source,
                }
            )
    return lst


def suffix_renames(models, known=(), mentioned=None):
    """[{model, old, new, source}] des `X_date` devenus `X_datetime`.

    Un champ calculé non stocké n'a ni colonne ni ligne d'analyse : son
    renommage n'est écrit nulle part dans le fork. Le registre de la
    cible le laisse déduire pour la seule forme date → datetime : un
    modèle qui porte `X_datetime` sans `X_date` reçoit le renommage,
    pourvu qu'AUCUN modèle de la cible ne porte encore `X_date` — sinon
    une vue qui le nomme peut viser ce modèle-là. `mentioned`, quand il
    est donné, est le texte des vues : un ancien nom qui n'y paraît pas
    comme identifiant entier n'est pas proposé — `X_datetime` ne compte
    pas pour `X_date`. `known` : les (modèle, ancien) d'une autre
    source, qui l'emportent.
    """
    connus = set(known)
    noms = None if mentioned is None else names_in(mentioned)
    gardes = set()
    for champs in (models or {}).values():
        gardes.update(champs or ())
    lst = []
    for modele in sorted(models or {}):
        champs = set(models[modele] or ())
        for nouveau in sorted(champs):
            if not nouveau.endswith("_datetime"):
                continue
            ancien = nouveau[: -len("time")]
            if ancien in gardes or (modele, ancien) in connus:
                continue
            if noms is not None and ancien not in noms:
                continue
            lst.append(
                {
                    "model": modele,
                    "old": ancien,
                    "new": nouveau,
                    "source": "registry_suffix",
                }
            )
    return lst


def names_in(text):
    """L'ensemble des identifiants entiers d'un texte."""
    if isinstance(text, (set, frozenset)):
        return text
    return set(RE_NAME.findall(text or ""))


def confirmed(rename, models):
    """Le registre `models` confirme-t-il ce renommage : le modèle
    existe, porte le nouveau champ et n'a plus l'ancien ? C'est la
    règle d'`Index`."""
    champs = models.get(rename["model"])
    return (
        champs is not None
        and rename["new"] in champs
        and rename["old"] not in champs
    )


def merge(*sources, accepts=None):
    """Les renommages des sources, un seul par (modèle, champ).

    La première source qui nomme un (modèle, champ) l'emporte. Avec
    `accepts`, un renommage qu'il refuse cède la place au premier d'une
    source suivante qu'il accepte, à la même position ; si aucun n'est
    accepté, le premier reste, pour que le refus soit rapporté.
    """
    retenus = {}
    for source in sources:
        for r in source:
            cle = (r["model"], r["old"])
            if cle not in retenus:
                retenus[cle] = r
            elif (
                accepts is not None
                and not accepts(retenus[cle])
                and accepts(r)
            ):
                retenus[cle] = r
    return list(retenus.values())


def fork_renames(version, root="."):
    """(écrits, déduits) : les renommages que le fork ou la table
    ÉCRIVENT — tuples du fork, puis table —, et ceux qui se DÉDUISENT
    du fork — recopies d'une colonne mise de côté, paires de
    l'analyse. Ni l'un ni l'autre ne lit le registre."""
    ecrits = merge(
        openupgrade_renames(version, root), curated_renames(version)
    )
    return ecrits, analysis_renames(version, root)


def all_renames(version, root=".", models=None, mentioned=None, fork=None):
    """Toutes les sources, par ordre de préséance sur un même (modèle,
    champ) : ce que le fork ou la table écrivent, puis l'image.mixin du
    registre en 13, puis ce qui se déduit du fork, enfin le suffixe
    date → datetime du registre.

    `models` : {modèle: [champs]} de la cible ; sans lui, les deux
    sources du registre sont omises. Avec lui, la préséance ne vaut
    qu'entre renommages que le registre confirme : celui d'une source
    supérieure que le registre refuse cède la place au suivant.
    `mentioned` : voir `suffix_renames`. `fork` : le rendu de
    `fork_renames`, s'il est déjà lu.
    """
    ecrits, deduits = fork or fork_renames(version, root)
    if models is None:
        return merge(ecrits, deduits)
    return merge(
        ecrits,
        registry_renames(version, models),
        deduits,
        suffix_renames(models, mentioned=mentioned),
        accepts=lambda r: confirmed(r, models),
    )


# ---------------------------------------------------------------------------
# Index validé par le registre


def hints(model):
    """Les morceaux de nom qui désignent ce modèle dans une variable."""
    segments = re.split(r"[._]", model)
    lst = {s for s in segments if len(s) >= 3 and s not in GENERIC_SEGMENT}
    lst.update(MODEL_ALIASES.get(model, ()))
    return lst


def names_model(nom, model):
    """Le nom de variable `nom` désigne-t-il ce modèle ?"""
    nom = (nom or "").lower()
    return bool(nom) and any(h in nom for h in hints(model))


class Index:
    """Les renommages que le registre de la cible confirme.

    `registry` : {modèle: [champs]} de la cible ; `relations` :
    {modèle: {champ: comodèle}}. Un renommage est retenu quand le modèle
    existe, porte le nouveau champ et n'a plus l'ancien ; les autres sont
    rendus par `rejected`.
    """

    def __init__(self, renames, registry, relations=None):
        self.fields = {m: set(f) for m, f in (registry or {}).items()}
        self.relations = relations or {}
        self.owners = {}
        for modele, champs in self.fields.items():
            for champ in champs:
                self.owners.setdefault(champ, set()).add(modele)
        self.by_old = {}
        self.by_model = {}
        self.rejected = []
        for r in renames:
            champs = self.fields.get(r["model"])
            if champs is None or r["new"] not in champs or r["old"] in champs:
                self.rejected.append(r)
                continue
            self.by_old.setdefault(r["old"], []).append(r)
            self.by_model[(r["model"], r["old"])] = r

    def known(self, field):
        """Un modèle au moins de la cible porte-t-il ce champ ?"""
        return field in self.owners

    def has(self, model, field):
        return field in self.fields.get(model, ())

    def follow(self, model, segments):
        """Le comodèle atteint par `model.s1.s2…`, ou None.

        Un segment que le modèle ne porte plus est lu sous son nouveau
        nom quand un renommage le confirme ; un segment non relationnel
        ou inconnu rend None.
        """
        for segment in segments:
            if not model:
                return None
            champ = segment
            if not self.has(model, champ):
                r = self.by_model.get((model, champ))
                if not r:
                    return None
                champ = r["new"]
            model = self.relations.get(model, {}).get(champ)
        return model

    def expression_model(self, expr, types):
        """Le modèle que rend une chaîne pointée `a.b.c`, ou None.

        `a` est une variable de `types` ({nom: modèle ou None}) ; sinon
        les modèles qui portent `b` (sous son ancien ou son nouveau nom),
        restreints à ceux que le nom `a` désigne quand il en désigne un.
        Le résultat n'est rendu que s'il est unique.
        """
        expr = (expr or "").strip()
        if not re.fullmatch(r"[A-Za-z_]\w*(?:\s*\.\s*[A-Za-z_]\w*)*", expr):
            return None
        noms = RE_NAME.findall(expr)
        base, suite = noms[0], noms[1:]
        if base in types:
            return self.follow(types[base], suite)
        if not suite:
            return None
        racines = set(self.owners.get(suite[0], set()))
        racines.update(r["model"] for r in self.by_old.get(suite[0], []))
        nommees = {m for m in racines if names_model(base, m)}
        atteints = {self.follow(m, suite) for m in (nommees or racines)}
        if len(atteints) == 1:
            return atteints.pop()
        return None

    def resolve(self, field, receiver=None, model=None):
        """Ce que devient `receiver.field` à la cible.

        Rend ("rename", renommage), ("ambiguous", [modèles]) ou None
        quand le champ n'est pas à renommer. `model`, quand il est connu,
        tranche seul ; sinon le dernier segment de `receiver`.
        """
        candidats = self.by_old.get(field)
        if not candidats:
            return None
        if model:
            r = self.by_model.get((model, field))
            return ("rename", r) if r else None
        gardiens = self.owners.get(field, set())
        dernier = (receiver or "").split(".")[-1]
        vises = [c for c in candidats if names_model(dernier, c["model"])]
        retenus = [m for m in gardiens if names_model(dernier, m)]
        if retenus:
            if not vises:
                # La variable désigne un modèle qui garde ce champ.
                return None
            return ("ambiguous", sorted({c["model"] for c in candidats}))
        if vises:
            if len({c["new"] for c in vises}) == 1:
                return ("rename", groupe(vises))
            return ("ambiguous", sorted({c["model"] for c in vises}))
        if not gardiens and len({c["new"] for c in candidats}) == 1:
            return ("rename", groupe(candidats))
        return ("ambiguous", sorted({c["model"] for c in candidats}))


def infer_types(racine, index, passes=3):
    """{variable: modèle} des variables qu'une arch QWeb pose.

    `t-set` + `t-value` et `t-foreach` + `t-as` donnent à la variable le
    modèle de l'expression (`Index.expression_model`). Une variable posée
    deux fois vers des modèles différents vaut None : elle ne départage
    plus rien. Quelques passes laissent une variable dépendre d'une
    autre posée plus loin.
    """
    types = {}
    for _ in range(passes):
        avant = dict(types)
        vus = {}
        for el in racine.iter():
            if not isinstance(el.tag, str):
                continue
            if el.get("t-foreach") and el.get("t-as"):
                nom, expr = el.get("t-as"), el.get("t-foreach")
            elif el.get("t-set") and el.get("t-value"):
                nom, expr = el.get("t-set"), el.get("t-value")
            else:
                continue
            modele = index.expression_model(expr, avant)
            if nom in vus and vus[nom] != modele:
                vus[nom] = None
            else:
                vus[nom] = modele
        types = vus
        if types == avant:
            break
    return types


def groupe(renommages):
    """Un renommage qui vaut pour plusieurs modèles, au même nouveau nom :
    `model` les nomme tous, `source` dit d'où vient chacun."""
    return {
        "model": ", ".join(sorted({r["model"] for r in renommages})),
        "old": renommages[0]["old"],
        "new": renommages[0]["new"],
        "source": ", ".join(sorted({r["source"] for r in renommages})),
    }


# ---------------------------------------------------------------------------
# Réécriture d'une arch


def string_spans(texte):
    return [m.span() for m in RE_STRING.finditer(texte)]


def inside(position, spans):
    return any(a <= position < b for a, b in spans)


class Rewriter:
    """Réécrit une arch et note ce qu'elle a fait et ce qu'elle laisse.

    `changes` : [{field, new, model, source, where}] ; `unmapped` :
    [{field, reason, models, where}], `reason` valant « ambiguous » ou
    « unknown ». Un même couple n'est noté qu'une fois par vue.
    """

    def __init__(self, index, view_model=None):
        self.index = index
        self.view_model = view_model
        self.changes = []
        self.unmapped = []
        self.types = {}

    def receiver_model(self, receiver):
        """Le modèle de `receiver` quand une variable de l'arch le donne."""
        noms = RE_NAME.findall(receiver or "")
        if not noms or noms[0] not in self.types:
            return None
        return self.index.follow(self.types[noms[0]], noms[1:])

    def note_change(self, rename, where):
        entree = {
            "field": rename["old"],
            "new": rename["new"],
            "model": rename["model"],
            "source": rename["source"],
            "where": where,
        }
        if entree not in self.changes:
            self.changes.append(entree)

    def note_unmapped(self, field, reason, models, where):
        if not any(
            (u["field"], u["reason"], u["where"]) == (field, reason, where)
            for u in self.unmapped
        ):
            self.unmapped.append(
                {
                    "field": field,
                    "reason": reason,
                    "models": list(models or []),
                    "where": where,
                }
            )

    def decide(self, field, where, receiver=None, model=None):
        """Le nouveau nom, ou None. Note l'ambiguïté au passage."""
        if receiver == "record" and self.view_model and not model:
            model = self.view_model
        if not model and receiver:
            model = self.receiver_model(receiver)
        verdict = self.index.resolve(field, receiver=receiver, model=model)
        if verdict is None:
            if model and model in self.index.fields:
                if not self.index.has(model, field):
                    self.note_unmapped(field, "unknown", [model], where)
            return None
        if verdict[0] == "ambiguous":
            self.note_unmapped(field, "ambiguous", verdict[1], where)
            return None
        self.note_change(verdict[1], where)
        return verdict[1]["new"]

    def expression(self, texte, where):
        """Réécrire une expression Python de QWeb.

        Un renommage date → datetime d'une chaîne qui part d'une variable
        remplace la chaîne par `as_date` : le reste de l'expression lit une
        date, comme avant. Un t-field garde le chemin nu, que le widget
        lit ; une chaîne dont un segment précédent est aussi renommé, ou
        qui part d'une parenthèse, ne prend que le nouveau nom."""
        remplacements = []
        chaines = string_spans(texte)
        for m in RE_IMAGE_URL.finditer(texte):
            nouveau = self.decide(
                m.group("field"), where, receiver=m.group("recv")
            )
            if nouveau:
                remplacements.append(
                    (m.start("field"), m.end("field"), nouveau)
                )
        for m in RE_PREVIEW.finditer(texte):
            recepteur = getattr(self, "field_receiver", None)
            nouveau = self.decide(m.group("field"), where, receiver=recepteur)
            if nouveau:
                remplacements.append(
                    (m.start("field"), m.end("field"), nouveau)
                )
        for m in RE_CHAIN.finditer(texte):
            if inside(m.start(), chaines):
                continue
            noms = list(RE_NAME.finditer(m.group(0)))
            if m.group(0).startswith(")"):
                base, debut = None, 0
            else:
                base, debut = noms[0].group(0), 1
            suite = texte[m.end() :].lstrip()
            renomme = False
            for i in range(debut, len(noms)):
                if i == len(noms) - 1 and suite.startswith("("):
                    break
                precedents = [n.group(0) for n in noms[:i]]
                recepteur = ".".join(precedents) if precedents else base
                nouveau = self.decide(
                    noms[i].group(0), where, receiver=recepteur
                )
                if (
                    nouveau
                    and base
                    and not renomme
                    and where != "t-field"
                    and date_to_datetime(noms[i].group(0), nouveau)
                ):
                    chemin = (
                        texte[m.start() : m.start() + noms[i].start()]
                        + nouveau
                    )
                    remplacements.append(
                        (
                            m.start(),
                            m.start() + noms[i].end(),
                            as_date(re.sub(r"\s+", "", chemin)),
                        )
                    )
                    break
                if nouveau:
                    renomme = True
                    remplacements.append(
                        (
                            m.start() + noms[i].start(),
                            m.start() + noms[i].end(),
                            nouveau,
                        )
                    )
        return self.literal_models(apply_spans(texte, remplacements), where)

    def literal_models(self, texte, where):
        """Les formes où le modèle est écrit en toutes lettres."""
        remplacements = []
        for motif in (RE_WEB_IMAGE, RE_WEB_IMAGE_QUERY, RE_KANBAN_IMAGE):
            for m in motif.finditer(texte):
                nouveau = self.decide(
                    m.group("field"), where, model=m.group("model")
                )
                if nouveau:
                    remplacements.append(
                        (m.start("field"), m.end("field"), nouveau)
                    )
        return apply_spans(texte, remplacements)

    def format_string(self, texte, where):
        """Un t-attf-* : seuls les morceaux {{ }} et #{ } sont du code."""
        morceaux = []
        dernier = 0
        for m in RE_FORMAT_CHUNK.finditer(texte):
            groupe = 1 if m.group(1) is not None else 2
            morceaux.append(texte[dernier : m.start(groupe)])
            morceaux.append(self.expression(m.group(groupe), where))
            dernier = m.end(groupe)
        morceaux.append(texte[dernier:])
        return self.literal_models("".join(morceaux), where)

    def attribute(self, nom, valeur):
        if nom.startswith("t-attf-"):
            return self.format_string(valeur, nom)
        if nom in EXPR_ATTRS or nom.startswith(EXPR_PREFIXES):
            return self.expression(valeur, nom)
        return self.literal_models(valeur, nom)

    def check_t_field(self, valeur):
        """Un t-field nomme un champ : qu'aucun modèle ne le porte, c'est
        une page qui casse."""
        noms = RE_NAME.findall(valeur or "")
        if len(noms) < 2:
            return
        champ = noms[-1]
        if not self.index.known(champ) and not self.index.by_old.get(champ):
            self.note_unmapped(champ, "unknown", [], "t-field")

    def element(self, el, qweb):
        t_field = el.get("t-field")
        self.field_receiver = (
            ".".join(RE_NAME.findall(t_field)[:-1]) if t_field else None
        )
        for nom, valeur in list(el.attrib.items()):
            nouveau = self.attribute(nom, valeur)
            if nouveau != valeur:
                el.set(nom, nouveau)
        if el.get("t-field"):
            self.check_t_field(el.get("t-field"))
        self.field_receiver = None
        if qweb or el.tag != "field" or not self.view_model:
            return
        nom = el.get("name")
        if not nom or "." in nom:
            return
        # Sous un <field>, la sous-vue est celle du comodèle.
        if any(p.tag == "field" for p in el.iterancestors()):
            return
        nouveau = self.decide(nom, "field", model=self.view_model)
        if nouveau:
            el.set("name", nouveau)


def date_to_datetime(ancien, nouveau):
    """Vrai pour un renommage `X_date` → `X_datetime` : Odoo y fait d'un
    champ Date un champ Datetime, et une expression qui comparait la valeur
    à une date lève TypeError sous le nouveau nom."""
    return ancien.endswith("_date") and nouveau == ancien + "time"


def as_date(chemin):
    """L'expression qui rend ce que rendait le champ Date d'avant : la
    date du Datetime, ou False quand il est vide."""
    return f"({chemin} and {chemin}.date())"


def apply_spans(texte, remplacements):
    """Remplacer des intervalles disjoints, de la fin vers le début."""
    for debut, fin, nouveau in sorted(set(remplacements), reverse=True):
        texte = texte[:debut] + nouveau + texte[fin:]
    return texte


def rewrite_arch(arch, index, view_model=None, view_type="qweb"):
    """(nouvelle arch ou None, changes, unmapped) pour une arch.

    None quand rien ne change, ou que l'arch ne s'analyse pas.
    """
    from lxml import etree

    racine = fcr.parse(arch)
    if racine is None:
        return None, [], []
    qweb = (view_type or "qweb") == "qweb"
    ecrivain = Rewriter(index, view_model=None if qweb else view_model)
    if qweb:
        ecrivain.types = infer_types(racine, index)
    for el in racine.iter():
        if not isinstance(el.tag, str):
            continue
        ecrivain.element(el, qweb)
    if not ecrivain.changes:
        return None, [], ecrivain.unmapped
    return (
        etree.tostring(racine, encoding="unicode"),
        ecrivain.changes,
        ecrivain.unmapped,
    )


# ---------------------------------------------------------------------------
# Base


SHELL_REGISTRY = """from __future__ import print_function
import json

rapport = {}
try:
    modeles = {}
    relations = {}
    for nom in sorted(env.registry.models):
        try:
            champs = env[nom]._fields
            modeles[nom] = sorted(champs)
            liens = {}
            for champ in champs:
                comodele = getattr(champs[champ], "comodel_name", None)
                if comodele:
                    liens[champ] = comodele
            if liens:
                relations[nom] = liens
        except Exception:
            pass
    rapport = {"models": modeles, "relations": relations}
except Exception as exc:
    rapport = {"error": u"%%s: %%s" %% (type(exc).__name__, exc)}
print(%(debut)r)
print(json.dumps(rapport))
print(%(fin)r)
"""


def build_registry_script():
    return SHELL_REGISTRY % {
        "debut": database_cleanup.START,
        "fin": database_cleanup.END,
    }


def read_registry(database, config_path="config.conf"):
    """{"models": {modèle: [champs]}, "relations": {modèle: {champ:
    comodèle}}} du registre de la version active.

    Lève RuntimeError quand le shell ne rend rien ou que le script y
    échoue.
    """
    rapport = database_cleanup.run_shell(
        database, config_path, build_registry_script(), timeout=1800
    )
    if rapport.get("error"):
        raise RuntimeError(rapport["error"])
    return {
        "models": rapport.get("models") or {},
        "relations": rapport.get("relations") or {},
    }


def split_registry(registry):
    """(modèles, relations) d'un registre, qu'il soit la forme de
    `read_registry` ou un simple {modèle: [champs]}."""
    registry = registry or {}
    if isinstance(registry.get("models"), dict):
        return registry["models"], registry.get("relations") or {}
    return registry, {}


def columns(database):
    """Les colonnes d'ir_ui_view, qui varient de la 8 à la 18."""
    sortie = fcr.run_psql(
        database,
        "SELECT column_name FROM information_schema.columns"
        " WHERE table_name='ir_ui_view'",
    )
    return {c.strip() for c in (sortie or "").splitlines() if c.strip()}


def customized_views(database, jsonb, cols=None):
    """Les vues qu'aucune mise à jour de module ne réécrit.

    Une copie de site, une vue retouchée par l'éditeur, et toute vue
    sans xmlid modifiable — sans xmlid, ou d'xmlid `noupdate`. Actives ou
    non : une option de site désactivée se réactive d'un clic.
    """
    cols = columns(database) if cols is None else cols
    figee = [
        "NOT EXISTS (SELECT 1 FROM ir_model_data d"
        " WHERE d.model = 'ir.ui.view' AND d.res_id = v.id"
        " AND NOT coalesce(d.noupdate, false))"
    ]
    if "website_id" in cols:
        figee.append("v.website_id IS NOT NULL")
    if "arch_updated" in cols:
        figee.append("coalesce(v.arch_updated, false)")
    cle = "v.key" if "key" in cols else "NULL"
    return fcr.fetch(
        database,
        f"SELECT v.id, {cle} AS key, v.name, v.type, v.model, v.active,"
        f" {fcr.arch_expr(jsonb).replace('arch_db', 'v.arch_db')} AS arch"
        f" FROM ir_ui_view v WHERE ({' OR '.join(figee)}) ORDER BY v.id",
    )


def plan_views(vues, index):
    """[{id, key, name, type, active, langs, changes, unmapped}] des vues
    qui ont quelque chose à réécrire ou à signaler.

    `langs` porte la nouvelle arch de chaque langue quand une réécriture
    a lieu ; les notes sont celles de la première langue qui change.
    """
    lst = []
    for vue in vues or []:
        langues = fcr.langs_of(vue.get("arch"))
        neuves = {}
        changes, unmapped = [], []
        for langue in sorted(langues):
            neuve, ch, un = rewrite_arch(
                langues[langue],
                index,
                view_model=vue.get("model"),
                view_type=vue.get("type"),
            )
            if not changes and ch:
                changes = ch
            if not unmapped and un:
                unmapped = un
            neuves[langue] = neuve if neuve is not None else langues[langue]
        if not changes and not unmapped:
            continue
        lst.append(
            {
                "id": vue.get("id"),
                "key": vue.get("key") or "",
                "name": vue.get("name") or "",
                "type": vue.get("type") or "",
                "active": bool(vue.get("active")),
                "langs": neuves if changes else {},
                "changes": changes,
                "unmapped": unmapped,
            }
        )
    return lst


def scan(
    database, version, registry=None, root=".", config_path="config.conf"
):
    """Le relevé de `database` pour le palier vers `version`.

    Rend {version, renames, rejected, views, error, registry} ;
    `registry` est rendu pour que la vérification qui suit l'écriture
    ne relance pas le shell.
    """
    rapport = {
        "version": str(version),
        "renames": 0,
        "rejected": 0,
        "views": [],
        "error": "",
        "registry": registry,
    }
    try:
        version = int(str(version).split(".")[0])
    except ValueError:
        rapport["error"] = f"version: {version}"
        return rapport
    rapport["version"] = f"{version}.0"
    jsonb = fcr.arch_is_jsonb(database)
    vues = customized_views(database, jsonb)
    if vues is None:
        rapport["error"] = f"{t('Cannot read the database: ')}{database}"
        return rapport
    if not vues:
        return rapport
    fork = fork_renames(version, root)
    noms = names_in("\n".join(str(v.get("arch") or "") for v in vues))
    # Sans renommage du fork ni de la table, seul le suffixe date →
    # datetime peut encore proposer : sans `X_date` dans les vues, le
    # shell du registre n'apprendrait rien.
    if (
        registry is None
        and not any(fork)
        and not any(n.endswith("_date") for n in noms)
    ):
        return rapport
    if registry is None:
        try:
            registry = read_registry(database, config_path)
        except RuntimeError as exc:
            rapport["error"] = str(exc)[-500:]
            return rapport
    modeles, relations = split_registry(registry)
    renommages = all_renames(
        version, root, models=modeles, mentioned=noms, fork=fork
    )
    index = Index(renommages, modeles, relations)
    rapport["registry"] = registry
    rapport["renames"] = sum(len(v) for v in index.by_old.values())
    rapport["rejected"] = len(index.rejected)
    rapport["views"] = plan_views(vues, index)
    rapport["jsonb"] = jsonb
    return rapport


def to_rewrite(rapport):
    return [v for v in rapport.get("views") or [] if v.get("changes")]


def apply(database, rapport):
    """Écrire les vues à réécrire, en une transaction. True si écrit."""
    vues = to_rewrite(rapport)
    if not vues:
        return True
    jsonb = rapport.get("jsonb", False)
    sql = "\n".join(
        fcr.write_arch_sql(v["id"], v["langs"], jsonb) for v in vues
    )
    return fcr.run_psql(database, sql, read_only=False) is not None


def public(rapport):
    """Le relevé sans le registre ni les arch : ce que l'on garde."""
    return {
        "version": rapport.get("version") or "",
        "renames": rapport.get("renames") or 0,
        "rejected": rapport.get("rejected") or 0,
        "error": rapport.get("error") or "",
        "views": [
            {k: v for k, v in vue.items() if k != "langs"}
            for vue in rapport.get("views") or []
        ],
    }


def render(rapport):
    lignes = []
    vues = rapport.get("views") or []
    a_ecrire = to_rewrite(rapport)
    if not vues:
        return [f"✅ {t('No customized view names a renamed field')}"]
    lignes.append(
        f"🔤 {len(a_ecrire)} {t('customized view(s) name a field the version renamed')}"
    )
    for vue in vues:
        lignes.append(
            f"   [{vue['id']}] {vue['key'] or vue['name']}"
            + ("" if vue["active"] else f" ({t('inactive')})")
        )
        for c in vue["changes"]:
            lignes.append(
                f"      {c['field']} → {c['new']} ({c['model']}, {c['where']})"
            )
        for u in vue["unmapped"]:
            raison = (
                t("several models, cannot choose")
                if u["reason"] == "ambiguous"
                else t("no model of the version has it")
            )
            lignes.append(f"      ⚠ {u['field']} : {raison}")
    return lignes


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    parser.add_argument("-d", "--database", required=True)
    parser.add_argument(
        "-t", "--version", required=True, help="target version, e.g. 13"
    )
    parser.add_argument("-c", "--config", default="config.conf")
    parser.add_argument(
        "--apply", action="store_true", help="rewrite (default: report)"
    )
    parser.add_argument("--json", action="store_true", help="machine output")
    args = parser.parse_args(argv)
    rapport = scan(args.database, args.version, config_path=args.config)
    if not rapport["error"] and args.apply and to_rewrite(rapport):
        if not apply(args.database, rapport):
            print(f"❌ {t('The correction failed.')}")
            return 2
        rapport = scan(
            args.database, args.version, registry=rapport["registry"]
        )
    if args.json:
        print(json.dumps(public(rapport), indent=2, ensure_ascii=False))
    elif rapport["error"]:
        print(f"❌ {rapport['error']}")
    else:
        print("\n".join(render(rapport)))
    if rapport["error"]:
        return 2
    return 1 if to_rewrite(rapport) else 0


if __name__ == "__main__":
    # Ici et non dans main() : main() sert aussi de bibliothèque. Un
    # SIGTERM ou un SIGHUP déroule ainsi le finally qui arrête odoo-bin.
    lib_processus.sortir_sur_signal()
    sys.exit(main())
