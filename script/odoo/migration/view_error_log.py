#!/usr/bin/env python3
# © 2026 TechnoLibre (http://www.technolibre.ca)
# License AGPL-3.0 or later (http://www.gnu.org/licenses/agpl)

"""Les problèmes de vues que journalise Odoo pendant les paliers
d'OpenUpgrade, comptés et regroupés par palier.

Ces messages n'arrêtent pas la migration : une vue héritée qui ne trouve
plus son point d'ancrage, un champ disparu, un bouton qui appelle une
méthode privée. Ils se lisent dans la sortie brute d'Odoo, que l'étape
« migrer la base » ajoute à
private/odoo/migration/<base>/step_log/4.<i>.<lettre>_migrate-database.log.

Format lu
---------
Chaque ouverture du journal écrit une ligne de section
« ===== <date> — <étape> ===== ». Chaque message d'Odoo commence par
« <AAAA-MM-JJ HH:MM:SS,mmm> <pid> <NIVEAU> <base> <logger>: <message> »,
suivi de lignes de continuation sans horodatage. Le palier se lit dans la
colonne de la base, « <base>_upgrade_<N> » : une ligne d'une autre base
(le palier précédent, « ? ») ne compte pour aucun palier.

Trois formes de messages de vues :

- le cadre d'OpenUpgrade 15 à 19 : « Can't render custom view <xmlid> for
  model <modèle>. Assuming ... », puis « Error: <message> » ;
- OpenUpgrade 12 et 13 : le message sur la ligne d'en-tête, puis
  « [view_id: N, xml_id: X, model: M, parent_id: P] » ;
- Odoo 16 et plus (`_log_view_warning`) : le message, puis
  « View error context: » et un dictionnaire où se lisent `xmlid` et
  `view.model`.

OpenUpgrade 14 tait les avertissements de validation des vues et ne
journalise que la vue personnalisée qu'il désactive, sans la cause : un
palier 14 sans enregistrement est « non journalisé », pas « sans
problème », et ses enregistrements tombent dans « other ».

Le fichier d'un palier porte aussi des lignes de la base du palier
précédent : seules comptent celles de la base du palier du fichier.

Bibliothèque standard seulement ; les fichiers, qui dépassent 10 Mo, sont
lus ligne à ligne.
"""

import collections
import glob
import os
import re

STEP_LOG_GLOB = "4.*_migrate-database.log"
# Versions dont OpenUpgrade ne journalise pas les problèmes de vues.
MUTED_VERSIONS = {14}
MAX_ROWS = 300
MAX_MESSAGE = 300
# Lignes de continuation gardées par enregistrement : une requête SQL ou
# une trace de pile n'apporte rien au classement.
MAX_CONTINUATION = 40

RE_ANSI = re.compile(r"\x1b\[[0-9;]*m")
RE_HEADER = re.compile(
    r"^(\d{4}-\d\d-\d\d \d\d:\d\d:\d\d,\d{3}) (\d+) ([A-Z]+) (\S+) "
    r"([^\s:]+): ?(.*)$"
)
RE_HOP_DB = re.compile(r"_upgrade_(\d+)$")
RE_CUSTOM_VIEW = re.compile(
    r"Can't render custom view\s+(?:(\S+)\s+)?for model (\S+?)\.(?:\s|$)"
)
RE_ERROR_LINE = re.compile(r"^\s*(?:Error|Erreur)\s?:\s*(.*)$")
RE_BRACKET = re.compile(
    r"\[view_id: [^,\]]*, xml_id: ([^,\]]*), model: ([^,\]]*),"
    r" parent_id: [^\]]*\]"
)
RE_DICT_XMLID = re.compile(r"'xmlid': '([^']*)'")
RE_DICT_MODEL = re.compile(r"'view\.model': '([^']*)'")
RE_PLAIN_XMLID = re.compile(r"^\s+xmlid: (\S+)\s*$")
RE_PLAIN_MODEL = re.compile(r"^\s+view\.model: (\S+)\s*$")
# « View: <nom> (<xmlid>) in <fichier> » ; l'xmlid peut manquer.
RE_VIEW_LINE = re.compile(
    r"^\s*(?:View|Vue)\s?: (.+?)(?: \(([\w.]+)\))?(?: (?:in|dans) (\S+))?\s*$"
)
# Lignes qui ouvrent le contexte d'un message : le message s'arrête là.
RE_CONTEXT = re.compile(
    r"^\s*(?:Error context:|View error context:|Contexte de l'erreur"
    r"|\[view_id:|(?:View|Vue)\s?:)"
)
NO_VALUE = {"", "n/a", "False", "None"}
# En-tête de la ValidationError de `_check_xml` (Odoo 15 et plus) : la
# cause suit, après les lignes XML qui entourent l'erreur.
RE_VALIDATING = re.compile(
    r"^(?:Error while validating view|Erreur lors de la validation de la vue)"
)
# « 4.<i>. » : le rang du palier dans le nom du fichier de l'étape.
RE_HOP_FILE = re.compile(r"^4\.(\d+)\.")

# Ordre significatif : le groupe manquant se dit aussi « does not exist ».
KINDS = (
    (
        "not_located",
        re.compile(
            r"cannot be located in parent view"
            r"|ne peut être localisé dans la vue parente"
            r"|ne peut pas être situé dans la vue parent"
        ),
    ),
    (
        "group_missing",
        re.compile(
            r"The group .* does not exist|Le groupe .* n'existe pas",
            re.S,
        ),
    ),
    (
        "field_missing",
        re.compile(
            r"does not exist in model|n'existe pas dans le modèle"
            r"|Field `[^`]*` does not exist|Le champ `[^`]*` n'existe pas"
        ),
    ),
    ("attrs_states", re.compile(r'"attrs" (?:and|et) "states"')),
    ("private_action", re.compile(r"is private|est privée?\b")),
    (
        "invalid_action",
        re.compile(r"is not a valid action on|n'est pas une action valide sur"),
    ),
    (
        "deprecated_active_id",
        re.compile(r"active_id, active_ids and active_model"),
    ),
)
KIND_ORDER = [nom for nom, _motif in KINDS] + ["other"]


def iter_records(lines):
    """Les messages d'Odoo d'un flux de lignes, un dict par message.

    Prend un itérable de lignes (un fichier ouvert suffit) et rend, au fil
    de la lecture, {section, level, db, logger, message, lines} : `message`
    est le texte de la ligne d'en-tête, `lines` ses lignes de continuation,
    bornées à MAX_CONTINUATION. `section` compte les lignes « ===== » vues
    avant le message, à partir de 0. Les lignes qui précèdent le premier
    en-tête n'appartiennent à aucun message et sont ignorées.
    """
    section = 0
    courant = None
    for brute in lines:
        ligne = RE_ANSI.sub("", brute.rstrip("\r\n"))
        if ligne.startswith("====="):
            if courant is not None:
                yield courant
                courant = None
            section += 1
            continue
        m = RE_HEADER.match(ligne)
        if m:
            if courant is not None:
                yield courant
            courant = {
                "section": section,
                "level": m.group(3),
                "db": m.group(4),
                "logger": m.group(5),
                "message": m.group(6).rstrip(),
                "lines": [],
            }
        elif courant is not None and len(courant["lines"]) < MAX_CONTINUATION:
            courant["lines"].append(ligne.rstrip())
    if courant is not None:
        yield courant


def is_view_logger(logger):
    """Vrai pour le logger des vues d'Odoo et pour celui du cadre
    d'OpenUpgrade, qui en reprend le nom en suffixe."""
    return logger == "ir_ui_view" or logger.endswith(".ir_ui_view")


def _value(texte):
    """Une valeur du contexte, None quand Odoo dit qu'il n'y en a pas."""
    texte = (texte or "").strip().strip("'\"")
    return None if texte in NO_VALUE else texte


def _kind(message):
    for nom, motif in KINDS:
        if motif.search(message):
            return nom
    return "other"


def _validation_cause(lignes):
    """Les lignes de la cause d'une erreur de validation de vue.

    Prend les lignes qui suivent « Error while validating view... » et rend
    celles qui précèdent le contexte, sans les lignes vides ni les lignes
    XML citées autour de l'erreur ; [] quand il n'en reste aucune.
    """
    cause = []
    for ligne in lignes:
        if RE_CONTEXT.match(ligne):
            break
        texte = ligne.strip()
        if texte and not texte.startswith("<"):
            cause.append(texte)
    return cause


def classify(record):
    """{kind, view, model, message} d'un message de vue, None sinon.

    Ne retient que les loggers de vues, hors DEBUG. `message` est le texte
    du problème, espaces resserrés : la ligne « Error: » pour le cadre
    d'OpenUpgrade, ou la cause qui suit quand cette ligne n'annonce
    qu'une erreur de validation de vue ; sinon l'en-tête et ses lignes
    jusqu'au contexte ou à la première ligne vide. `view` et `model`
    viennent de l'en-tête ou du contexte, None quand le journal ne les
    donne pas.
    """
    if record.get("level") == "DEBUG":
        return None
    if not is_view_logger(record.get("logger") or ""):
        return None
    tete = record.get("message") or ""
    suite = record.get("lines") or []
    vue = modele = None
    morceaux = [tete]
    m = RE_CUSTOM_VIEW.search(tete)
    if m:
        vue, modele = _value(m.group(1)), _value(m.group(2))
        for rang, ligne in enumerate(suite):
            erreur = RE_ERROR_LINE.match(ligne)
            if erreur:
                morceaux = [erreur.group(1)]
                if RE_VALIDATING.match(erreur.group(1).strip()):
                    morceaux = _validation_cause(suite[rang + 1 :]) or morceaux
                break
    else:
        for ligne in suite:
            if not ligne.strip() or RE_CONTEXT.match(ligne):
                break
            morceaux.append(ligne)
    for ligne in suite:
        trouve = RE_BRACKET.search(ligne)
        if trouve:
            vue = vue or _value(trouve.group(1))
            modele = modele or _value(trouve.group(2))
            continue
        trouve = RE_VIEW_LINE.match(ligne)
        if trouve:
            # Sans xmlid, le nom de la vue et son fichier la désignent.
            nom, xmlid, fichier = trouve.groups()
            if not xmlid and fichier:
                nom = f"{nom} ({fichier})"
            vue = vue or _value(xmlid or nom)
            continue
        for motif, cle in (
            (RE_DICT_XMLID, "vue"),
            (RE_PLAIN_XMLID, "vue"),
            (RE_DICT_MODEL, "modele"),
            (RE_PLAIN_MODEL, "modele"),
        ):
            trouve = motif.search(ligne)
            if not trouve:
                continue
            if cle == "vue":
                vue = vue or _value(trouve.group(1))
            else:
                modele = modele or _value(trouve.group(1))
    message = " ".join(" ".join(morceaux).split())
    return {
        "kind": _kind(message),
        "view": vue,
        "model": modele,
        "message": message,
    }


def hop_version(db):
    """« 13.0 » pour « <base>_upgrade_13 », None pour une autre base."""
    m = RE_HOP_DB.search(db or "")
    if not m:
        return None
    return f"{int(m.group(1))}.0"


def scan_file(path):
    """{(section, version): Counter((kind, view, model, message))}, et
    l'ensemble des versions dont la base apparaît dans le fichier.

    Une section vide de problème de vues n'a pas d'entrée. Les sections
    sont numérotées dans le fichier ; scan_step_logs les distingue entre
    fichiers. Un fichier illisible rend ({}, set()).
    """
    par_section = {}
    vues = set()
    try:
        with open(path, encoding="utf-8", errors="replace") as fichier:
            for record in iter_records(fichier):
                version = hop_version(record["db"])
                if not version:
                    continue
                vues.add(version)
                item = classify(record)
                if item is None:
                    continue
                cle = (
                    item["kind"],
                    item["view"],
                    item["model"],
                    item["message"],
                )
                par_section.setdefault(
                    (record["section"], version), collections.Counter()
                )[cle] += 1
    except OSError:
        return {}, set()
    return par_section, vues


def _summary(version, compteur, tentatives):
    """Le résumé d'un palier à partir des messages regroupés."""
    by_kind = collections.Counter()
    for (kind, _vue, _modele, _message), nombre in compteur.items():
        by_kind[kind] += nombre
    lignes = sorted(
        compteur.items(),
        key=lambda kv: (-kv[1], kv[0][0], kv[0][1] or "", kv[0][3]),
    )
    total = sum(compteur.values())
    majeure = int(float(version))
    return {
        "total": total,
        "distinct": len(compteur),
        "by_kind": {k: by_kind[k] for k in KIND_ORDER if by_kind[k]},
        "attempts": tentatives,
        "rows": [
            {
                "kind": kind,
                "view": vue,
                "model": modele,
                "message": message[:MAX_MESSAGE],
                "count": nombre,
            }
            for (kind, vue, modele, message), nombre in lignes[:MAX_ROWS]
        ],
        "dropped": max(0, len(lignes) - MAX_ROWS),
        "logged": bool(total) or majeure not in MUTED_VERSIONS,
    }


def scan_step_logs(step_dir):
    """{version: résumé} des journaux de paliers de <step_dir>.

    Lit chaque fichier « 4.*_migrate-database.log », quelle que soit la
    lettre de l'étape. Les fichiers d'un même rang « 4.<i>. » forment un
    palier, dont la version est la plus haute que nomment leurs bases : la
    base du palier précédent, qu'ils nomment aussi, ne compte pas. Un rang
    dont la version appartient déjà à un rang inférieur — le palier n'a pas
    encore créé sa base — ne compte pour aucun palier. Une même version
    peut avoir plusieurs sections — reprises, nouvelles tentatives — qui
    répètent les mêmes messages : le
    résumé est celui de la section qui en porte le PLUS, jamais leur
    somme, et `attempts` compte les sections qui en portent. Une version
    dont la base apparaît sans problème de vues a un résumé à zéro. {}
    quand le répertoire manque.

    Résumé : {total, distinct, by_kind, attempts, rows, dropped, logged}.
    `rows` regroupe les messages identiques (type, vue, modèle, message)
    avec leur nombre, au plus MAX_ROWS ; `dropped` compte les lignes
    écartées au-delà. `logged` est faux pour une version dont OpenUpgrade
    tait ces messages et qui n'en porte aucun.
    """
    if not step_dir or not os.path.isdir(step_dir):
        return {}
    paliers = {}
    for chemin in sorted(glob.glob(os.path.join(step_dir, STEP_LOG_GLOB))):
        rang = RE_HOP_FILE.match(os.path.basename(chemin))
        # Un nom hors du motif « 4.<i>. » forme son propre palier.
        cle = (0, int(rang.group(1))) if rang else (1, chemin)
        paliers.setdefault(cle, []).append(scan_file(chemin))
    meilleur = {}
    tentatives = collections.Counter()
    vues = set()
    for cle in sorted(paliers):
        lus = paliers[cle]
        versions = set().union(*(versions for _sections, versions in lus))
        if not versions:
            continue
        propre = max(versions, key=float)
        if propre in vues:
            continue
        vues.add(propre)
        for par_section, _versions in lus:
            for (_section, version), compteur in par_section.items():
                if version != propre:
                    continue
                tentatives[version] += 1
                actuel = meilleur.get(version)
                if actuel is None or sum(compteur.values()) > sum(actuel.values()):
                    meilleur[version] = compteur
    return {
        version: _summary(
            version,
            meilleur.get(version) or collections.Counter(),
            tentatives[version],
        )
        for version in sorted(vues, key=float)
    }


if __name__ == "__main__":  # pragma: no cover - lecture à la main
    import json
    import sys

    for dossier in sys.argv[1:]:
        print(json.dumps(scan_step_logs(dossier), indent=1, ensure_ascii=False))
