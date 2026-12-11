#!/usr/bin/env python3
# © 2021-2026 TechnoLibre (http://www.technolibre.ca)
# License AGPL-3.0 or later (http://www.gnu.org/licenses/agpl)
"""Les problèmes d'une migration, lus dans le journal de sa session.

Le journal d'une session du lot (private/migration/batch/<session>.log)
porte tout : la sortie de chaque commande et les messages du pilote. On y
relève :

  error    une trace Python (signature : la ligne de l'exception), une
           ligne ERROR ou CRITICAL d'Odoo, une ligne « ❌ » de l'outil
  warning  une ligne WARNING d'Odoo, une ligne « ⚠ » de l'outil

Une trace qui suit une ligne INFO ou DEBUG d'Odoo « Unable to delete … »
est une exception qu'Odoo intercepte et journalise pendant une
désinstallation : elle ne compte pas. Toute autre trace compte, même sous
une ligne INFO : un plantage non intercepté y suit souvent la dernière
ligne de progression. Une ligne « ❌ » qui n'est qu'un morceau de trace se
rattache à l'exception qui termine cette trace.

Chaque problème est regroupé par SIGNATURE — le message sans date, sans
numéro de processus, chiffres et nom de base remplacés — et porte l'étape
où il est apparu la première fois, les autres étapes où il revient, son
nombre et un exemple de ligne.

L'étape se lit dans les repères du journal : « 🔷 <n> - … » des grandes
étapes, « 🔹 <n>.<i>.<X> - … » des sous-étapes, et, dans les anciens
journaux, l'invite « Press to continue <étape> ». Une nouvelle tentative
(« ➤ Migration of the database », ou son repère ATTEMPT_MARK) repart
d'une liste vide ; une reprise (RESUME_MARK) continue la même.

Le journal grossit pendant la migration et pèse jusqu'à 100 Mo : la
lecture est INCRÉMENTALE. L'état — position, étape, trace en cours,
problèmes — se garde à côté du journal (<log>.problems.json), et chaque
appel ne lit que la suite.

Les signatures connues et bénignes (KNOWN_FILE) restent listées, marquées
« known », et n'allument pas le statut.
"""

import json
import os
import re

# Les repères que le pilote écrit dans le journal de session.
ATTEMPT_MARK = "⟦erplibre:attempt⟧"
RESUME_MARK = "⟦erplibre:resume⟧"
SUBSTEP_PREFIX = "🔹 "

KNOWN_FILE = os.path.join(
    os.path.dirname(os.path.abspath(__file__)), "migration_problems_known.txt"
)

# Les anciens journaux n'ont pas les repères : les phrases du pilote, dans
# les deux langues, en tiennent lieu.
RE_ATTEMPT = re.compile(
    r"^(?:%s|➤ (?:Migration of the database|Migration de la base) )"
    % re.escape(ATTEMPT_MARK)
)
RE_RESUME = re.compile(
    r"^(?:%s|➤ (?:Resuming the migration of|Reprise de la migration de) )"
    % re.escape(RESUME_MARK)
)
RE_STEP = re.compile(r"^(?:🔷|🔹) (\d+(?:\.\d+)*(?:\.[A-Z])?(?: - .*)?)$")
RE_PROMPT_STEP = re.compile(
    r"(?:Press to continue|Appuyez pour continuer) "
    r"(\d+\.\d+\.[A-Z](?:\.option)? - [^(]+)"
)
RE_ANSI = re.compile(r"\x1b\[[0-9;?]*[A-Za-z]")
RE_ODOO = re.compile(
    r"^\d{4}-\d\d-\d\d \d\d:\d\d:\d\d,\d+ \d+ "
    r"(ERROR|CRITICAL|WARNING|INFO|DEBUG) \S+ (.*)$"
)
RE_NOMBRE = re.compile(r"\d+")
# Une ligne « ❌ » qui n'est qu'un morceau de trace : la sortie d'une
# commande tronquée au milieu d'une ligne « File "…", line N, in f ».
RE_TOOL_FRAGMENT = re.compile(r"^❌ \S*(?: line)? \d+, in [\w<>.]+$")
# Le nom de table d'une requête refusée, gardé dans la signature : un
# DELETE refusé sur deux tables différentes n'est pas le même problème.
RE_SQL_TABLE = re.compile(
    r"\b(FROM|INTO|UPDATE|TABLE|JOIN)\s+\"?(\w+)\"?", re.IGNORECASE
)
# L'état de la trace en cours, quand elle ne compte pas comme erreur : une
# trace écrite par Odoo sous une ligne INFO ou DEBUG qui annonce une
# exception interceptée (RE_CAUGHT), pas une erreur.
TRACE_QUIET = "quiet"
# Les messages INFO ou DEBUG d'Odoo qu'une trace interceptée suit.
RE_CAUGHT = re.compile(r"\bUnable to delete\b")

MAX_SAMPLE = 300
# Une limite PAR gravité : des centaines d'avertissements distincts ne
# doivent jamais évincer une erreur arrivée après eux. Ce qui dépasse est
# compté dans `dropped`.
MAX_PROBLEMS = {"error": 500, "warning": 1000}


def clean(ligne):
    """La ligne sans séquences ANSI ni retour de chariot."""
    return RE_ANSI.sub("", ligne).replace("\r", "").rstrip("\n")


# Ce qui varie d'une ligne à l'autre d'une même famille : chaînes entre
# guillemets, listes, et mots porteurs de « _ » ou de « . » — noms de
# modules, de vues, de tables, de colonnes, chemins.
RE_CHAINE = re.compile(r"'[^']*'|\"[^\"]*\"|`[^`]*`|\[[^\]]*\]")
RE_IDENTIFIANT = re.compile(r"[\w./-]*[_./][\w./-]*\w")
# Un nom sans séparateur (« date », « name ») ne se reconnaît qu'à sa
# place : le mot qui suit « field », « model », « column »… Les mots de
# liaison qui peuvent suivre ces noms (« column of field ») restent.
RE_NOMME = re.compile(
    r"\b((?:field|model|column|table|module|view|record|group|theme)s?) "
    r"(?!(?:of|in|for|is|are|on|with|from|and|or|the|a|an|not|has|have"
    r"|was|were|by|as|at|that|which)\b)(\w[\w-]*)\b",
    re.IGNORECASE,
)


def signature(texte, database=""):
    """Le message regroupable : la base, les chaînes, les listes, les
    identifiants et les chiffres remplacés ; le nom du logger d'une ligne
    d'Odoo (avant le premier « : ») gardé tel quel, comme les noms de
    table d'un « bad query » d'odoo.sql_db. Espaces réduits, tronqué."""
    if database:
        texte = re.sub(re.escape(database) + r"\w*", "<db>", texte)
    logger, sep, message = texte.partition(": ")
    if not sep or " " in logger:
        logger, sep, message = "", "", texte
    if logger == "odoo.sql_db" and message.startswith("bad query"):
        # Les morceaux entre les noms de table se normalisent seuls ; les
        # noms, sans leurs guillemets, restent.
        morceaux, debut = [], 0
        for table in RE_SQL_TABLE.finditer(message):
            morceaux.append(_normalize(message[debut : table.start()]))
            morceaux.append("%s %s" % table.groups())
            debut = table.end()
        morceaux.append(_normalize(message[debut:]))
        message = "".join(morceaux)
    else:
        message = _normalize(message)
    texte = f"{RE_NOMBRE.sub('N', logger)}{sep}{message}"
    return " ".join(texte.split())[:200]


def _normalize(message):
    """Le message, chaînes, identifiants, noms et chiffres remplacés."""
    message = RE_CHAINE.sub("…", message)
    message = RE_IDENTIFIANT.sub("…", message)
    message = RE_NOMME.sub(r"\1 …", message)
    return RE_NOMBRE.sub("N", message)


def read_known(chemin=KNOWN_FILE):
    """[(motif compilé, raison)] des signatures connues : une expression
    régulière par ligne, une raison après « # », lignes vides et
    commentaires de ligne entière ignorés."""
    lst = []
    try:
        with open(chemin, encoding="utf-8") as fh:
            lignes = fh.readlines()
    except OSError:
        return lst
    for ligne in lignes:
        if not ligne.strip() or ligne.lstrip().startswith("#"):
            continue
        motif, _sep, raison = ligne.partition(" # ")
        motif = motif.strip()
        if not motif:
            continue
        try:
            lst.append((re.compile(motif), raison.strip()))
        except re.error:
            continue
    return lst


def known_reason(sig, connues):
    for motif, raison in connues:
        if motif.search(sig):
            return raison or "known"
    return ""


def empty_state():
    return {
        "offset": 0,
        "step": "",
        "traceback": None,
        "problems": {},
        "attempts": 0,
    }


class Scanner(object):
    """Lit un journal par morceaux et tient ses problèmes."""

    def __init__(self, database="", state=None, connues=None):
        self.database = database
        self.state = state or empty_state()
        self.connues = read_known() if connues is None else connues

    def add(self, severity, kind, texte, ligne):
        sig = signature(texte, self.database)
        cle = "%s|%s" % (severity, sig)
        problemes = self.state["problems"]
        etape = self.state["step"]
        item = problemes.get(cle)
        if item is None:
            meme = sum(1 for p in problemes.values() if p["severity"] == severity)
            if meme >= MAX_PROBLEMS[severity]:
                perdus = self.state.setdefault("dropped", {})
                perdus[severity] = perdus.get(severity, 0) + 1
                return
            item = problemes[cle] = {
                "severity": severity,
                "kind": kind,
                "signature": sig,
                "step": etape,
                "steps": [etape],
                "count": 0,
                "sample": ligne[:MAX_SAMPLE],
                "known": known_reason(sig, self.connues),
            }
        item["count"] += 1
        if etape not in item["steps"]:
            item["steps"].append(etape)

    def feed(self, ligne):
        ligne = clean(ligne)
        trace = self.state["traceback"]
        if trace is not None:
            # Une trace se termine à la première ligne non indentée : c'est
            # l'exception, qui fait la signature.
            if (
                ligne.startswith((" ", "\t", "Traceback (most recent"))
                or not ligne.strip()
            ):
                if trace.startswith("❌"):
                    # Le morceau « ❌ » est suivi de la trace : il en fait
                    # partie, et l'exception qui la termine le remplace.
                    self.state["traceback"] = ""
                return
            self.state["traceback"] = None
            if trace.startswith("❌"):
                # Aucune ligne de trace ne suit : le « ❌ » compte seul, et
                # la ligne courante se lit normalement.
                self.add("error", "tool", trace, trace)
            elif trace == TRACE_QUIET:
                # Les traces enchaînées (« During handling… ») d'une trace
                # muette le restent.
                self.state["quiet"] = True
                return
            elif not ligne.startswith(("During handling", "The above exception")):
                self.add("error", "traceback", ligne, ligne)
                return
            else:
                self.state["traceback"] = ""
                return
        # « quiet » : la ligne précédente annonce une exception interceptée
        # (RE_CAUGHT), ou termine une trace muette ; une trace qui commence maintenant
        # ne compte pas. Les lignes vides et les phrases qui enchaînent deux
        # traces le gardent.
        muet = self.state.pop("quiet", False)
        if muet and (
            not ligne.strip()
            or ligne.startswith(("During handling", "The above exception"))
        ):
            self.state["quiet"] = True
            return
        marque = self.state.pop("marked", False)
        if RE_ATTEMPT.match(ligne):
            # Le repère est suivi de la phrase : une seule tentative.
            if not (marque and not ligne.startswith(ATTEMPT_MARK)):
                self.state["problems"] = {}
                self.state["step"] = ""
                self.state["attempts"] += 1
            self.state["marked"] = ligne.startswith(ATTEMPT_MARK)
            return
        if RE_RESUME.match(ligne):
            return
        pas = RE_STEP.match(ligne)
        if pas:
            self.state["step"] = pas.group(1).strip()
            return
        invite = RE_PROMPT_STEP.search(ligne)
        if invite:
            self.state["step"] = invite.group(1).strip()
            return
        if ligne.startswith("Traceback (most recent call last)"):
            self.state["traceback"] = TRACE_QUIET if muet else ""
            return
        odoo = RE_ODOO.match(ligne)
        if odoo:
            niveau, message = odoo.groups()
            if niveau in ("INFO", "DEBUG"):
                if RE_CAUGHT.search(message):
                    self.state["quiet"] = True
                return
            # Le nom du logger fait partie du message utile.
            severite = "warning" if niveau == "WARNING" else "error"
            self.add(severite, "odoo", message, ligne)
            return
        if RE_TOOL_FRAGMENT.match(ligne):
            self.state["traceback"] = ligne
            return
        if ligne.startswith("❌"):
            self.add("error", "tool", ligne, ligne)
        elif ligne.startswith("⚠"):
            self.add("warning", "tool", ligne, ligne)

    def feed_text(self, texte):
        for ligne in texte.splitlines():
            self.feed(ligne)


def state_path(log_path):
    return log_path + ".problems.json"


def update(log_path, database="", connues=None):
    """Lit la suite du journal depuis la dernière fois ; rend l'état.

    Un journal plus court que la position gardée a été remplacé : il se
    relit depuis le début. Une ligne incomplète en fin de fichier attend
    l'appel suivant.
    """
    chemin_etat = state_path(log_path)
    etat = None
    try:
        with open(chemin_etat, encoding="utf-8") as fh:
            etat = json.load(fh)
    except (OSError, ValueError):
        etat = None
    try:
        taille = os.path.getsize(log_path)
    except OSError:
        return etat or empty_state()
    if not etat or etat.get("offset", 0) > taille:
        etat = empty_state()
    scanner = Scanner(database, etat, connues)
    if taille > etat["offset"]:
        with open(log_path, "rb") as fh:
            fh.seek(etat["offset"])
            brut = fh.read()
        fin = brut.rfind(b"\n")
        if fin >= 0:
            scanner.feed_text(brut[: fin + 1].decode("utf-8", "replace"))
            etat["offset"] += fin + 1
    # Une signature ajoutée à la liste des connues s'applique aussi à ce
    # qui a déjà été relevé.
    for item in etat["problems"].values():
        item["known"] = known_reason(item["signature"], scanner.connues)
    try:
        with open(chemin_etat, "w", encoding="utf-8") as fh:
            json.dump(etat, fh)
    except OSError:
        pass
    return etat


def problems(etat):
    """La liste des problèmes, dans l'ordre des étapes puis des comptes."""
    return sorted(
        (etat or {}).get("problems", {}).values(),
        key=lambda p: (_step_key(p.get("step", "")), -p.get("count", 0)),
    )


def _step_key(etape):
    numero = etape.split(" - ", 1)[0]
    return [int(p) if p.isdigit() else ord(p[0]) for p in numero.split(".") if p]


def summary(etat):
    """{errors, warnings, known} : les nombres de signatures, connues à
    part ; errors et warnings ne comptent que les inconnues."""
    resume = {"errors": 0, "warnings": 0, "known": 0}
    for item in (etat or {}).get("problems", {}).values():
        if item.get("known"):
            resume["known"] += 1
        elif item["severity"] == "error":
            resume["errors"] += 1
        else:
            resume["warnings"] += 1
    return resume


def detected(etat):
    """Vrai quand une erreur ou un avertissement inconnu a été relevé."""
    resume = summary(etat)
    return bool(resume["errors"] or resume["warnings"])
