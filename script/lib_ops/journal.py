# © 2026 TechnoLibre (http://www.technolibre.ca)
# License AGPL-3.0 or later (http://www.gnu.org/licenses/agpl)

"""Lire le journal d'Odoo : enregistrements multi-lignes, groupes, bruit.

Un ENREGISTREMENT est une ligne d'en-tête au format d'Odoo suivie de ses
lignes de continuation — une trace Python, la raison PostgreSQL d'une
requête refusée, un message sur plusieurs lignes :

    2026-01-15 03:00:00,123 4242 ERROR base odoo.http: message [perf]

Le format est `%(asctime)s %(pid)s %(levelname)s %(dbname)s %(name)s:
%(message)s`, suivi en 13+ de `%(perf_info)s` (vide hors requête HTTP,
d'où une espace finale, retirée ici). La base vaut `?` hors requête.
L'heure de l'en-tête est en UTC : Odoo pose `TZ=UTC` au démarrage.

Trois formes d'entrée sont lues ligne à ligne, sans les distinguer
d'avance :

- un fichier de journal d'Odoo, ou `journalctl -o cat` : la ligne d'Odoo
  telle quelle ;
- `journalctl -o short-iso` (ou `short-iso-precise`) : chaque ligne
  préfixée de `date hôte identifiant[pid]: `. L'heure de ce préfixe est
  LOCALE et l'emporte sur celle de l'en-tête. Une ligne de systemd lui-même
  (identifiant `systemd` ou `systemd-…`) clôt l'enregistrement en cours :
  « Stopping… » ne se colle pas à la trace qui précède ;
- les lignes de journalctl qui commencent par `-- ` (début de démarrage,
  « No entries », `-- cursor: …` de `--show-cursor`) sont sautées ; le
  dernier curseur est retenu dans `Decoupeur.curseur`.

Toutes les heures rendues sont locales et portent leur décalage. Les
codes de couleur ANSI (`ODOO_PY_COLORS`, sortie vers un terminal) sont
retirés. Une ligne est coupée à `LIGNE_MAX` avant toute expression
régulière.

Limites connues :

- journald attribue une ligne au processus qui tient le flux, si bien que
  les lignes de plusieurs workers peuvent s'entrelacer quand l'un écrit
  plus que `PIPE_BUF` d'un coup. Un nouvel en-tête clôt toujours
  l'enregistrement précédent, et une ligne de continuation va au dernier
  en-tête lu ;
- une ligne brute hors du format d'Odoo écrite par le même processus
  (`traceback.print_exc` de gevent pour une erreur de client qui n'est pas
  une ValueError, un `print` sur stderr) n'a pas d'en-tête : elle s'ajoute
  à l'enregistrement précédent, dont elle prend le niveau, et ne forme
  jamais un enregistrement à elle seule.

`Analyse` range les enregistrements : traces groupées par leur dernière
ligne d'exception, autres erreurs par logger et message normalisés,
requêtes SQL refusées par table et raison, requêtes hors protocole HTTP
(gevent, werkzeug) par adresse source, échecs d'envoi de courriel par
classe (`mail_diagnostic`), bruit connu et motifs `ignorer` à part, refus
d'ACL (niveau INFO) par base, opération, uid et modèle, et le nombre
d'erreurs par heure. Seuls ERROR et CRITICAL sont « à revoir », et un
échec d'envoi PERMANENT journalisé en WARNING (`courriels_avertis`).
`resume_json` en donne la forme JSON stable, aux clés anglaises jamais
traduites, que rend `log_check.py --json`. `update_module.py` partage le
découpage et le regroupement (`enregistrements`, `analyser`), pas le
JSON : son compte `a_revoir` ne porte que des ERROR et des CRITICAL.

Ce module ne lit ni n'écrit aucun fichier, ne lance rien et ne traduit
rien. Bibliothèque standard seulement, sans syntaxe postérieure à
Python 3.7.
"""

from __future__ import annotations

import collections
import datetime
import re

from script.lib_ops import mail_diagnostic

# Longueur lue d'une ligne : au-delà, le reste est ignoré. Une ligne de
# plusieurs centaines de kilo-octets (image en base64 dans une trace) ne
# coûte ainsi jamais plus qu'une ligne de cette taille aux expressions.
LIGNE_MAX = 65536

NIVEAUX_REVUS = ("ERROR", "CRITICAL")
# Un échec d'envoi se lit dès WARNING : certaines versions journalisent
# l'échec d'un lot à ce niveau.
NIVEAUX_COURRIEL = ("WARNING", "ERROR", "CRITICAL")

# Lignes d'un échantillon dans le JSON.
ECHANTILLON_JSON = 40
LONGUEUR_CLE = 200
LONGUEUR_AFFICHEE = 200

RE_ANSI = re.compile(r"\x1b\[[0-9;]*m")

# Préfixe de `journalctl -o short-iso[-precise]` : date, fraction, décalage
# (`-0400`, `-04:00` ou `Z` selon la version de systemd), hôte,
# identifiant, pid.
RE_PREFIXE = re.compile(
    r"^(\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d)(\.\d+)?([+-]\d\d:?\d\d|Z)? "
    r"(\S+) ([^\s\[:]+)(?:\[(\d+)\])?: ?(.*)$"
)

# En-tête d'Odoo. Tout jeton de niveau en capitales est admis.
RE_ENTETE = re.compile(
    r"^(\d{4}-\d\d-\d\d) (\d\d:\d\d:\d\d)(?:,(\d+))? (\d+) ([A-Z_]+) "
    r"(\S+) ([^\s:]+): ?(.*)$"
)

DEBUT_TRACE = "Traceback (most recent call last):"
# Lignes à la colonne 0 qui enchaînent deux traces sans être une
# exception.
CHAINAGES = (
    "Traceback ",
    "During handling of the above exception",
    "The above exception was the direct cause",
)
# Une ligne d'exception : un nom (pointé ou non), puis « : » ou rien
# (`KeyboardInterrupt`).
RE_EXCEPTION = re.compile(r"[A-Za-z_][\w.]*(?::|$)")

# Suite sans espace de 60 caractères ou plus : données en base64, jeton.
RE_BLOB = re.compile(r"[A-Za-z0-9+/=_-]{60,}")
RE_UUID = re.compile(
    r"\b[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-"
    r"[0-9a-fA-F]{12}\b"
)
RE_HEX = re.compile(r"\b[0-9a-f]{7,}\b")
RE_CHIFFRES = re.compile(r"\d+")

# Table d'une requête refusée : celle qu'elle modifie d'abord, sinon la
# première du FROM. `UPDATE SET` est la clause d'un `ON CONFLICT`.
RE_TABLE_ECRITE = re.compile(
    r'(?:INSERT\s+INTO|UPDATE|DELETE\s+FROM)\s+(?!SET\b)"?(\w+)', re.I
)
RE_TABLE_LUE = re.compile(r'\bFROM\s+"?(\w+)', re.I)

# Le texte d'Odoo 12 à 18 qui nomme le courriel en échec.
RE_ID_COURRIEL = re.compile(
    r"failed sending mail \(id: (\d+)\)|processing mail with ID (\d+)"
)

RAISON_ABSENTE = "reason missing"

# Requête que gevent refuse avant tout traitement (octets d'une poignée de
# main TLS, scanner) : `log_error` la passe au logger `longpolling` qu'Odoo
# donne à son serveur gevent, au niveau ERROR, sous la forme
# `<socket>: (from ('ADRESSE', PORT)) Invalid HTTP method: '<octets>'` ou
# `<socket>: Invalid request (from ('ADRESSE', PORT)): <raison>`. Les
# octets reçus varient d'une requête à l'autre : seuls le genre et
# l'adresse servent de clé.
LOGGERS_GEVENT = ("longpolling",)
RE_GENRE_GEVENT = re.compile(
    r"Invalid HTTP method|Invalid http version|Expected GET method"
    r"|Invalid headers status|Invalid Content-Length|Invalid request",
    re.I,
)
RE_ADRESSE_GEVENT = re.compile(r"\(from \('([^']*)'")
# La même requête sur le port HTTP : `send_error` de `http.server`, journalisé
# par werkzeug au niveau ERROR, `ADRESSE - - [date] code 400, message Bad
# request version ('<octets>')`.
RE_PROTOCOLE_WERKZEUG = re.compile(
    r"^(\S+) - - \[[^\]]*\] code 400, message (Bad request version|Bad"
    r" request syntax|Bad HTTP/0\.9 request type|Bad request)"
)

# Refus d'un droit d'accès par les ACL, journalisé au niveau INFO par
# `ir.model.access` (`check`) et par `models` (`check_field_access_rights`,
# suivi de `, fields: …`) : le plus souvent une page qui vérifie si
# l'utilisateur peut la modifier, servie normalement ensuite.
RE_ACL = re.compile(
    r"^Access Denied by ACLs for operation: (\w+), uid: (\d+),"
    r" model: ([\w.]+)"
)


def _date_odoo(jour, heure, millis):
    """L'heure UTC d'un en-tête d'Odoo, en heure locale avec décalage."""
    moment = datetime.datetime.strptime(f"{jour} {heure}", "%Y-%m-%d %H:%M:%S")
    micro = int((millis or "0").ljust(6, "0")[:6])
    moment = moment.replace(microsecond=micro, tzinfo=datetime.timezone.utc)
    return moment.astimezone()


def _date_journal(base, decalage):
    """L'heure du préfixe de journalctl, en heure locale avec décalage.
    Sans décalage, l'heure est déjà locale."""
    if not decalage:
        return datetime.datetime.strptime(base, "%Y-%m-%dT%H:%M:%S").astimezone()
    if decalage == "Z":
        decalage = "+0000"
    decalage = decalage.replace(":", "")
    return datetime.datetime.strptime(
        base + decalage, "%Y-%m-%dT%H:%M:%S%z"
    ).astimezone()


def iso(moment):
    """Une heure en ISO 8601 à la seconde, avec son décalage, ou ""."""
    return moment.isoformat(timespec="seconds") if moment else ""


def abreger(ligne):
    """Une ligne pour l'affichage : chaque suite de 60 caractères sans
    espace devient `[data: N chars]`, puis la ligne est coupée à 200."""
    ligne = RE_BLOB.sub(lambda m: f"[data: {len(m.group(0))} chars]", ligne)
    if len(ligne) > LONGUEUR_AFFICHEE:
        ligne = ligne[: LONGUEUR_AFFICHEE - 1] + "…"
    return ligne


def cle_message(texte):
    """La clé de regroupement d'un message : UUID → `<uuid>`, nombre
    hexadécimal de 7 chiffres ou plus → `…`, nombre → `N`, coupée à 200.
    `MissingError … res.partner(11,)` et `(12,)` partagent ainsi leur
    clé."""
    texte = RE_UUID.sub("<uuid>", texte or "")
    texte = RE_HEX.sub("…", texte)
    texte = RE_CHIFFRES.sub("N", texte)
    return " ".join(texte.split())[:LONGUEUR_CLE]


def titre_trace(lignes):
    """La ligne d'exception finale d'une trace, abrégée, ou None sans
    trace.

    Après le DERNIER `Traceback (most recent call last):`, les cadres
    (`  File …` et leur code) sont indentés ; la première ligne à la
    colonne 0 qui a la forme d'une exception (`nom.pointé: message`, ou
    un nom seul qui n'est pas un bloc de données) est l'exception la plus
    externe d'une chaîne. Ce qui la
    suit (`DETAIL:`, message sur plusieurs lignes, données en base64) est
    la suite de son message, jamais le titre. Sans ligne de cette forme :
    la dernière ligne non vide qui n'est pas un bloc de données.
    """
    debut = None
    for rang, ligne in enumerate(lignes):
        if ligne.startswith(DEBUT_TRACE):
            debut = rang
    if debut is None:
        return None
    suite = lignes[debut + 1 :]
    for ligne in suite:
        if not ligne or ligne[0].isspace() or ligne.startswith(CHAINAGES):
            continue
        if RE_EXCEPTION.match(ligne) and not RE_BLOB.fullmatch(ligne):
            return abreger(ligne.strip())
    for ligne in reversed(suite):
        propre = ligne.strip()
        if propre and not RE_BLOB.fullmatch(propre):
            return abreger(propre)
    return abreger(lignes[0].strip())


class Enregistrement:
    """Un enregistrement du journal : en-tête analysé et toutes ses lignes.

    `quand` : heure locale avec décalage ; `lignes` : l'en-tête (préfixe
    de journalctl et couleurs retirés) puis ses continuations.
    """

    __slots__ = (
        "quand",
        "pid",
        "niveau",
        "base",
        "logger",
        "message",
        "lignes",
        "_titre",
    )

    def __init__(self, quand, pid, niveau, base, logger, message, ligne):
        self.quand = quand
        self.pid = pid
        self.niveau = niveau
        self.base = base
        self.logger = logger
        self.message = message
        self.lignes = [ligne]
        self._titre = False

    @property
    def entete(self):
        return self.lignes[0]

    @property
    def titre(self):
        """La ligne d'exception finale (`titre_trace`), ou None."""
        if self._titre is False:
            self._titre = titre_trace(self.lignes)
        return self._titre

    @property
    def trace(self):
        return self.titre is not None

    def texte(self):
        return "\n".join(self.lignes)


def raison_sql(enregistrement):
    """La raison PostgreSQL d'un `bad query` : la première ligne de
    continuation qui commence par `ERROR:`, sans ce mot ; "" sinon."""
    for ligne in enregistrement.lignes[1:]:
        propre = ligne.strip()
        if propre.startswith("ERROR:"):
            return propre[len("ERROR:") :].strip()
    return ""


def table_sql(message):
    """La table d'une requête refusée : écrite d'abord, sinon lue ; "?"."""
    trouve = RE_TABLE_ECRITE.search(message) or RE_TABLE_LUE.search(message)
    return trouve.group(1) if trouve else "?"


def est_requete_refusee(enregistrement):
    return enregistrement.logger == "odoo.sql_db" and (
        enregistrement.message.startswith("bad query")
    )


def protocole(enregistrement):
    """(adresse, genre) d'une requête qu'un serveur d'Odoo refuse avant de
    la traiter, lue dans l'en-tête seul, ou None. `genre` est la raison en
    minuscules (`invalid http method`, `bad request version`…) ;
    `adresse` vaut "?" quand le message n'en porte pas."""
    message = enregistrement.message
    if enregistrement.logger in LOGGERS_GEVENT:
        genre = RE_GENRE_GEVENT.search(message)
        if genre is None:
            return None
        adresse = RE_ADRESSE_GEVENT.search(message)
        return (
            (adresse.group(1) if adresse else "") or "?",
            genre.group(0).lower(),
        )
    if enregistrement.logger == "werkzeug":
        trouve = RE_PROTOCOLE_WERKZEUG.match(message)
        if trouve:
            return trouve.group(1), trouve.group(2).lower()
    return None


def refus_acl(enregistrement):
    """(opération, uid, modèle) d'un refus d'ACL lu dans l'en-tête, ou
    None."""
    if not enregistrement.message.startswith("Access Denied by ACLs"):
        return None
    trouve = RE_ACL.match(enregistrement.message)
    if trouve is None:
        return None
    return trouve.group(1), int(trouve.group(2)), trouve.group(3)


class Decoupeur:
    """Découpe des lignes en enregistrements, une ligne à la fois.

    `ajouter(ligne)` rend l'enregistrement que cette ligne CLÔT, ou None ;
    `finir()` rend le dernier. Les lignes qui précèdent le premier
    en-tête sont perdues : leur en-tête est hors de la fenêtre lue.
    `curseur` porte le dernier `-- cursor:` de journalctl.
    """

    def __init__(self):
        self.courant = None
        self.curseur = None
        self.lignes = 0

    def _clore(self):
        fini, self.courant = self.courant, None
        return fini

    def ajouter(self, ligne):
        ligne = ligne[:LIGNE_MAX].rstrip("\r\n")
        self.lignes += 1
        if ligne.startswith("-- "):
            if ligne.startswith("-- cursor: "):
                self.curseur = ligne[len("-- cursor: ") :].strip() or None
            return None
        ligne = RE_ANSI.sub("", ligne)
        quand = None
        prefixe = RE_PREFIXE.match(ligne)
        if prefixe:
            try:
                quand = _date_journal(prefixe.group(1), prefixe.group(3))
            except ValueError:
                # Date impossible : ce n'est pas un préfixe de journalctl,
                # la ligne est lue telle quelle.
                prefixe = None
        if prefixe:
            identifiant = prefixe.group(5)
            if identifiant == "systemd" or identifiant.startswith("systemd-"):
                return self._clore()
            ligne = prefixe.group(7)
        entete = RE_ENTETE.match(ligne)
        if entete and quand is None:
            jour, heure, millis = entete.group(1, 2, 3)
            try:
                quand = _date_odoo(jour, heure, millis)
            except ValueError:
                # Date impossible (30 février) : la ligne n'est pas un
                # en-tête, mais la suite de l'enregistrement en cours.
                entete = None
        if entete:
            fini = self._clore()
            _jour, _heure, _millis, pid, niveau, base, logger, message = entete.groups()
            self.courant = Enregistrement(
                quand,
                int(pid),
                niveau,
                base,
                logger,
                message.rstrip(),
                ligne.rstrip(),
            )
            return fini
        if self.courant is not None:
            self.courant.lignes.append(ligne)
        return None

    def finir(self):
        return self._clore()


def enregistrements(lignes, decoupeur=None):
    """Les enregistrements de `lignes` (itérable de chaînes), au fil de la
    lecture. `decoupeur` : celui à employer, pour en lire ensuite le
    curseur."""
    decoupeur = decoupeur or Decoupeur()
    for ligne in lignes:
        fini = decoupeur.ajouter(ligne)
        if fini is not None:
            yield fini
    fini = decoupeur.finir()
    if fini is not None:
        yield fini


# --- Bruit connu -----------------------------------------------------------
#
# Chaque entrée : (identifiant stable, test sur un enregistrement WARNING,
# ERROR ou CRITICAL). Un test lit l'en-tête (logger et message) ou le titre
# de la trace, jamais les cadres : un chemin de module dans un cadre ne
# doit pas cacher une erreur sans rapport. Un ERROR reconnu sort des
# erreurs à revoir et compte dans `Analyse.ignores` ; un WARNING reconnu
# compte dans `Analyse.avertissements_connus`. La liste reste courte ;
# `ignorer` ajoute les motifs propres à une installation.

RE_CARTE_SOURCE = re.compile(r"\.map should have been generated through debug")
RE_REPRISE = re.compile(
    r"could not serialize access due to concurrent update|deadlock detected"
)
RE_VAPID = re.compile(r"InvalidVapidError")
RE_OAUTH_REQUETE = re.compile(r"\binvalid_request\b")
RE_ACCES_REFUSE = re.compile(r"\bAccessDenied\b")
RE_ABONNEMENT_PUSH = re.compile(r"mail_push_device_endpoint_unique")
RE_DBFILTER = re.compile(r"but dbfilter rejects it")
RE_ARGUMENTS_IGNORES = re.compile(r" called ignoring args ")
RE_CSRF = re.compile(
    r"^No CSRF validation token provided|^CSRF validation failed on path"
)


def _carte_source(rec):
    """Le contrôleur binaire de `web` refuse la carte source (`.map`)
    d'un paquet d'assets d'une version disparue et rend 404 : un
    navigateur aux outils de développement ouverts sur une page antérieure
    à la régénération des assets."""
    return RE_CARTE_SOURCE.search(rec.message) is not None


def _reprise_serialisation(rec):
    """`odoo.sql_db` journalise la requête qu'un conflit de mise à jour
    concurrente ou un interblocage a fait échouer ; la boucle de reprise
    du service HTTP rejoue alors la transaction. Seule la requête est du
    bruit : une trace dont le titre est `SerializationFailure` est
    l'échec final, après les reprises, et reste à revoir."""
    return est_requete_refusee(rec) and bool(RE_REPRISE.search(raison_sql(rec)))


def _vapid(rec):
    """Un navigateur renouvelle son abonnement aux notifications push avec
    la clé VAPID publique d'avant une régénération ; Odoo la compare à la
    sienne et refuse. Le navigateur se réabonne avec la bonne clé."""
    return bool(
        RE_VAPID.search(rec.message) or (rec.titre and RE_VAPID.search(rec.titre))
    )


def _oauth_requete_invalide(rec):
    """Le fournisseur OAuth refuse un jeton absent, expiré ou forgé (URL de
    retour rechargée, robot sur `/auth_oauth/signin`) : `auth_oauth`
    journalise l'exception au niveau ERROR et renvoie à la page de
    connexion."""
    return rec.logger == "odoo.addons.auth_oauth.controllers.main" and bool(
        rec.titre and RE_OAUTH_REQUETE.search(rec.titre)
    )


def _acces_editeur(rec):
    """En 18, `web_editor` lève AccessDenied quand un visiteur public
    s'abonne par le websocket au canal de collaboration d'un
    enregistrement, au lieu d'ignorer ce canal : le navigateur ne reçoit
    alors plus aucune notification en temps réel jusqu'au rechargement de
    la page. Le correctif vit dans les sources d'Odoo 18 ; l'entrée ne
    vaut que pour cette version (`BRUIT_VERSIONS`)."""
    return rec.logger == "odoo.addons.bus.websocket" and bool(
        rec.titre and RE_ACCES_REFUSE.search(rec.titre)
    )


def _abonnement_push_double(rec):
    """Un navigateur se réabonne aux notifications push avec un point de
    terminaison qu'Odoo connaît déjà : la contrainte d'unicité refuse la
    copie, l'abonnement existant reste valide. Lu dans la raison de la
    requête refusée ou dans le titre de la trace."""
    if est_requete_refusee(rec):
        return bool(RE_ABONNEMENT_PUSH.search(raison_sql(rec)))
    return bool(rec.titre and RE_ABONNEMENT_PUSH.search(rec.titre))


def _dbfilter(rec):
    """Un navigateur revient avec la session d'une base que `dbfilter`
    écarte (copie, base d'essai) : Odoo ferme cette session."""
    return rec.logger == "odoo.http" and bool(RE_DBFILTER.search(rec.message))


def _arguments_ignores(rec):
    """Un client web resté en cache envoie un argument que la route de
    cette version n'attend plus ; Odoo l'ignore et sert la requête."""
    return rec.logger == "odoo.http" and bool(RE_ARGUMENTS_IGNORES.search(rec.message))


def _csrf(rec):
    """Un formulaire arrive sans jeton CSRF valide : un robot qui poste
    sur le site, ou une page restée ouverte au-delà de la vie du jeton.
    Odoo refuse la requête."""
    return rec.logger == "odoo.http" and bool(RE_CSRF.search(rec.message))


BRUIT_CONNU = (
    ("sourcemap", _carte_source),
    ("serialization_retry", _reprise_serialisation),
    ("vapid", _vapid),
    ("oauth_invalid_request", _oauth_requete_invalide),
    ("web_editor_access", _acces_editeur),
    ("push_device_duplicate", _abonnement_push_double),
    ("dbfilter", _dbfilter),
    ("ignored_args", _arguments_ignores),
    ("csrf", _csrf),
)

# Versions majeures d'Odoo où une entrée de BRUIT_CONNU s'applique ; une
# entrée absente vaut pour toutes. Une version inconnue les applique
# toutes.
BRUIT_VERSIONS = {"web_editor_access": (18,)}


# --- Indications par exception ---------------------------------------------
#
# (identifiant stable, motif cherché dans le titre d'une trace, jamais
# dans les cadres). La première qui répond l'emporte : les exceptions
# propres à Odoo et à psycopg2 passent avant les exceptions génériques de
# Python, qu'un titre d'Odoo peut citer dans son message. Le texte de
# chaque indication vit dans `log_check.INDICES`.

INDICES_TRACE = (
    ("access", re.compile(r"\b(?:AccessError|AccessDenied)\b")),
    ("missing_record", re.compile(r"\bMissingError\b")),
    (
        "validation",
        re.compile(r"\b(?:ValidationError|UserError|RedirectWarning)\b"),
    ),
    (
        "concurrency",
        re.compile(
            r"SerializationFailure|LockNotAvailable|could not serialize"
            r"|deadlock detected"
        ),
    ),
    (
        "database_connection",
        re.compile(
            r"psycopg2\.(?:errors\.)?(?:OperationalError|InterfaceError)"
            r"|connection already closed|too many clients|\bPoolError\b"
        ),
    ),
    ("memory", re.compile(r"\bMemoryError\b")),
    (
        "time_limit",
        re.compile(r"\bTimeoutError\b|\bQueryCanceled\b|limit_time"),
    ),
    (
        "http_client",
        re.compile(
            r"werkzeug\.exceptions\.(?:NotFound|BadRequest|Forbidden"
            r"|MethodNotAllowed)\b"
        ),
    ),
    (
        "programming",
        re.compile(
            r"^(?:[\w]+\.)*(?:KeyError|AttributeError|TypeError|IndexError"
            r"|ValueError|NameError)\b"
        ),
    ),
)


def indice_trace(titre):
    """L'identifiant de l'indication qui répond au titre d'une trace, ou
    None."""
    for identifiant, motif in INDICES_TRACE:
        if titre and motif.search(titre):
            return identifiant
    return None


# --- Analyse ---------------------------------------------------------------


class Groupe:
    """Les enregistrements qui partagent une clé : nombre, première et
    dernière heure, logger et base du premier, titre et échantillon du
    premier (lignes abrégées)."""

    __slots__ = (
        "cle",
        "titre",
        "nombre",
        "premier",
        "dernier",
        "logger",
        "base",
        "echantillon",
        "sql",
        "table",
        "raison",
    )

    def __init__(self, cle, titre, rec):
        self.cle = cle
        self.titre = titre
        self.nombre = 0
        self.premier = rec.quand
        self.dernier = rec.quand
        self.logger = rec.logger
        self.base = rec.base
        self.echantillon = [abreger(ligne) for ligne in rec.lignes]
        self.sql = False
        self.table = ""
        self.raison = ""

    def compter(self, rec):
        self.nombre += 1
        if rec.quand < self.premier:
            self.premier = rec.quand
        if rec.quand > self.dernier:
            self.dernier = rec.quand


class GroupeProtocole(Groupe):
    """Les requêtes hors protocole d'une même adresse source : `adresse`
    et les `genres` vus (`protocole`)."""

    __slots__ = ("adresse", "genres")

    def __init__(self, adresse, rec):
        super().__init__(f"protocol: {adresse}", adresse, rec)
        self.adresse = adresse
        self.genres = set()


class GroupeCourriel:
    """Les échecs d'envoi d'une même classe : nombre, heures, ids des
    courriels nommés par le journal, `bases` ({base: nombre})
    et `expediteurs` ({(From, expéditeur d'enveloppe): nombre}, tels que le
    serveur SMTP les cite)."""

    __slots__ = (
        "classe",
        "nombre",
        "premier",
        "dernier",
        "ids",
        "bases",
        "expediteurs",
    )

    def __init__(self, classe, rec):
        self.classe = classe
        self.nombre = 0
        self.premier = rec.quand
        self.dernier = rec.quand
        self.ids = set()
        self.bases = collections.Counter()
        self.expediteurs = collections.Counter()

    def compter(self, rec):
        self.nombre += 1
        self.premier = min(self.premier, rec.quand)
        self.dernier = max(self.dernier, rec.quand)
        texte = rec.texte()
        for trouve in RE_ID_COURRIEL.finditer(texte):
            self.ids.add(int(trouve.group(1) or trouve.group(2)))
        self.bases[rec.base] += 1
        paire = mail_diagnostic.expediteurs(texte)
        if paire:
            self.expediteurs[paire] += 1


def _trier(groupes):
    """Les groupes par nombre décroissant, puis par clé."""
    return sorted(groupes, key=lambda g: (-g.nombre, g.cle))


class Analyse:
    """Le bilan d'une suite d'enregistrements.

    `ignorer` : motifs compilés, cherchés dans l'en-tête et dans le titre
    de la trace, jamais dans les cadres. `builtin` : appliquer aussi
    `BRUIT_CONNU`. `depuis` / `jusqu` : bornes en secondes Unix ; un
    enregistrement hors de la fenêtre n'est pas compté du tout.
    `version` : version majeure d'Odoo, qui écarte les entrées de bruit
    d'une autre version (`BRUIT_VERSIONS`) ; None les garde toutes.

    `a_revoir` ne compte que des ERROR et des CRITICAL ;
    `courriels_avertis` compte les WARNING qui portent un échec d'envoi
    PERMANENT, et `total_a_revoir()` les deux.
    """

    def __init__(self, ignorer=(), builtin=True, depuis=None, jusqu=None, version=None):
        self.ignorer = list(ignorer)
        self.builtin = builtin
        self.depuis = depuis
        self.jusqu = jusqu
        self.version = version
        self.enregistrements = 0
        self.a_revoir = 0
        self.courriels_avertis = 0
        self.premier = None
        self.dernier = None
        self.tracebacks = {}
        self.erreurs = {}
        self.sql = {}
        self.protocole = {}
        self.courriels = {}
        self.ignores = collections.OrderedDict()
        self.avertissements_connus = collections.Counter()
        self.acl = collections.Counter()
        self.par_heure = collections.Counter()

    def total_a_revoir(self):
        """Les ERROR et CRITICAL à revoir, plus les échecs d'envoi
        PERMANENTS journalisés en WARNING."""
        return self.a_revoir + self.courriels_avertis

    def _ignore(self, rec):
        """L'étiquette qui fait ignorer `rec`, ou None : identifiant du
        bruit connu, ou `--ignore MOTIF`."""
        if self.builtin:
            for identifiant, test in BRUIT_CONNU:
                versions = BRUIT_VERSIONS.get(identifiant)
                if (
                    versions
                    and self.version is not None
                    and self.version not in versions
                ):
                    continue
                if test(rec):
                    return identifiant
        for motif in self.ignorer:
            if motif.search(rec.entete) or (rec.titre and motif.search(rec.titre)):
                return "--ignore " + motif.pattern
        return None

    def _dans_la_fenetre(self, rec):
        moment = rec.quand.timestamp()
        if self.depuis is not None and moment < self.depuis:
            return False
        return self.jusqu is None or moment < self.jusqu

    def ajouter(self, rec):
        if not self._dans_la_fenetre(rec):
            return
        self.enregistrements += 1
        if self.premier is None or rec.quand < self.premier:
            self.premier = rec.quand
        if self.dernier is None or rec.quand > self.dernier:
            self.dernier = rec.quand
        if rec.niveau == "INFO":
            refus = refus_acl(rec)
            if refus:
                self.acl[(rec.base,) + refus] += 1
            return
        if rec.niveau not in NIVEAUX_COURRIEL:
            return
        etiquette = self._ignore(rec)
        if etiquette:
            if rec.niveau in NIVEAUX_REVUS:
                self.ignores[etiquette] = self.ignores.get(etiquette, 0) + 1
            elif not etiquette.startswith("--ignore "):
                self.avertissements_connus[etiquette] += 1
            return
        classe = mail_diagnostic.classer(rec.texte())
        if classe is not None:
            groupe = self.courriels.get(classe.id)
            if groupe is None:
                groupe = self.courriels[classe.id] = GroupeCourriel(classe, rec)
            groupe.compter(rec)
            if classe.permanent and rec.niveau not in NIVEAUX_REVUS:
                # Un renvoi échoue de nouveau tant que le réglage n'est pas
                # corrigé : l'échec compte au verdict de log_check, à part
                # des ERROR que lit update_module.
                self.courriels_avertis += 1
        if rec.niveau in NIVEAUX_REVUS:
            self.a_revoir += 1
            jour = rec.quand.strftime("%Y-%m-%d")
            self.par_heure[(jour, rec.quand.hour)] += 1
            self._grouper(rec).compter(rec)

    def _grouper(self, rec):
        """Le groupe d'un enregistrement à revoir, créé au besoin : requête
        hors protocole par adresse source, trace par exception finale,
        requête refusée par table et raison, autre erreur par logger et
        message."""
        refus = protocole(rec)
        if refus:
            adresse, genre = refus
            groupe = self.protocole.get(adresse)
            if groupe is None:
                groupe = self.protocole[adresse] = GroupeProtocole(adresse, rec)
            groupe.genres.add(genre)
            groupe.titre = f"{adresse}: {', '.join(sorted(groupe.genres))}"
            return groupe
        if rec.trace:
            cle = cle_message(rec.titre)
            groupe = self.tracebacks.get(cle)
            if groupe is None:
                groupe = self.tracebacks[cle] = Groupe(cle, rec.titre, rec)
                groupe.sql = rec.titre.startswith("psycopg2")
            return groupe
        if est_requete_refusee(rec):
            table = table_sql(rec.message)
            raison = raison_sql(rec)
            cle = f"{table}: {cle_message(raison) or RAISON_ABSENTE}"
            groupe = self.sql.get(cle)
            if groupe is None:
                groupe = self.sql[cle] = Groupe(
                    cle, f"{table}: {raison or RAISON_ABSENTE}", rec
                )
                groupe.table = table
                groupe.raison = raison
            return groupe
        cle = f"{rec.logger}: {cle_message(rec.message)}"
        groupe = self.erreurs.get(cle)
        if groupe is None:
            groupe = self.erreurs[cle] = Groupe(
                cle, abreger(f"{rec.logger}: {rec.message}"), rec
            )
        return groupe

    def groupes_tracebacks(self):
        return _trier(self.tracebacks.values())

    def groupes_erreurs(self):
        return _trier(self.erreurs.values())

    def groupes_sql(self):
        return _trier(self.sql.values())

    def groupes_protocole(self):
        return _trier(self.protocole.values())

    def groupes_a_revoir(self):
        """Traces, erreurs, requêtes refusées et requêtes hors protocole,
        ensemble, par nombre."""
        return _trier(
            list(self.tracebacks.values())
            + list(self.erreurs.values())
            + list(self.sql.values())
            + list(self.protocole.values())
        )

    def groupes_courriels(self):
        return sorted(self.courriels.values(), key=lambda g: (-g.nombre, g.classe.id))

    def refus_acl(self):
        """[((base, opération, uid, modèle), nombre)], par nombre
        décroissant puis par clé."""
        return sorted(self.acl.items(), key=lambda e: (-e[1], e[0]))


def analyser(recs, ignorer=(), builtin=True, depuis=None, jusqu=None):
    """L'Analyse des enregistrements `recs`."""
    analyse = Analyse(ignorer, builtin, depuis, jusqu)
    for rec in recs:
        analyse.ajouter(rec)
    return analyse


def _compter(compteur):
    """Un Counter en liste `[{"label", "count"}]`, par nombre décroissant
    puis par étiquette."""
    return [
        {"label": etiquette, "count": nombre}
        for etiquette, nombre in sorted(compteur.items(), key=lambda e: (-e[1], e[0]))
    ]


def resume_json(
    analyse,
    source=None,
    fenetre=None,
    etat=None,
    code=0,
    version=None,
    redemarrage=None,
    details=False,
    base=None,
):
    """Le bilan en dict sérialisable, aux clés stables et anglaises.

    `source` : {"kind", "unit", "path"} ; `fenetre` : {"mode", "since",
    "until"} ; `etat` : {"saved", "path", "reason"} ; `version` : version
    majeure d'Odoo, qui choisit le réglage conseillé pour un échec
    d'envoi. Les textes de réglage restent en anglais. `redemarrage` :
    l'heure (secondes Unix) du dernier démarrage de l'unité ; chaque
    groupe à revoir porte alors `before_restart`, vrai quand sa dernière
    occurrence le précède, et None sans cette heure. `details` : les
    adresses de courriel en clair (expéditeurs des échecs d'envoi, clés,
    titres et échantillons des traces et des erreurs), sinon masquées
    (`mail_diagnostic.masquer_adresse`). `base` : la clé `database`,
    l'état lu dans la base par `log_check.py --with-db`, None sans lui.
    """

    def commun(groupe):
        return {
            "count": groupe.nombre,
            "first": iso(groupe.premier),
            "last": iso(groupe.dernier),
        }

    def avant(groupe):
        if redemarrage is None:
            return None
        return groupe.dernier.timestamp() < redemarrage

    def adresse(texte):
        return texte if details else mail_diagnostic.masquer_adresse(texte)

    tracebacks = []
    for g in analyse.groupes_tracebacks():
        entree = {
            "key": adresse(g.cle),
            "headline": adresse(g.titre),
            "logger": g.logger,
            "db": g.base,
        }
        entree.update(commun(g))
        entree["sample"] = [
            adresse(ligne) for ligne in g.echantillon[:ECHANTILLON_JSON]
        ]
        entree["sql"] = g.sql
        entree["hint"] = indice_trace(g.titre)
        entree["before_restart"] = avant(g)
        tracebacks.append(entree)
    erreurs = []
    for g in analyse.groupes_erreurs():
        entree = {"key": adresse(g.cle), "logger": g.logger, "db": g.base}
        entree.update(commun(g))
        entree["sample"] = [
            adresse(ligne) for ligne in g.echantillon[:ECHANTILLON_JSON]
        ]
        entree["before_restart"] = avant(g)
        erreurs.append(entree)
    sql = []
    for g in analyse.groupes_sql():
        entree = {"table": g.table, "reason": g.raison or RAISON_ABSENTE}
        entree.update(commun(g))
        entree["before_restart"] = avant(g)
        sql.append(entree)
    protocole_ = []
    for g in analyse.groupes_protocole():
        entree = {"address": g.adresse, "kinds": sorted(g.genres)}
        entree.update(commun(g))
        entree["logger"] = g.logger
        entree["before_restart"] = avant(g)
        protocole_.append(entree)
    courriels = []
    for g in analyse.groupes_courriels():
        entree = {"class": g.classe.id, "permanent": g.classe.permanent}
        entree.update(commun(g))
        entree["mail_ids"] = sorted(g.ids)
        entree["setting"] = mail_diagnostic.reglage(g.classe.id, version)
        entree["databases"] = dict(sorted(g.bases.items()))
        entree["senders"] = [
            {
                "from": adresse(de),
                "envelope": adresse(enveloppe),
                "count": nombre,
            }
            for (de, enveloppe), nombre in sorted(
                g.expediteurs.items(), key=lambda e: (-e[1], e[0])
            )
        ]
        courriels.append(entree)
    par_heure = {}
    for (jour, heure), nombre in sorted(analyse.par_heure.items()):
        par_heure.setdefault(jour, {})[f"{heure:02d}"] = nombre
    acl = [
        {
            "db": base,
            "operation": operation,
            "uid": uid,
            "model": modele,
            "count": nombre,
        }
        for (base, operation, uid, modele), nombre in analyse.refus_acl()
    ]
    return collections.OrderedDict(
        (
            ("version", 1),
            ("source", source or {}),
            ("window", fenetre or {}),
            ("records", analyse.enregistrements),
            ("to_review", analyse.total_a_revoir()),
            ("tracebacks", tracebacks),
            ("errors", erreurs),
            ("sql", sql),
            ("protocol", protocole_),
            ("mail", courriels),
            ("ignored", _compter(analyse.ignores)),
            ("known_warnings", _compter(analyse.avertissements_connus)),
            ("acl_denied", acl),
            ("database", base),
            ("by_hour", par_heure),
            ("state", etat or {}),
            ("exit_code", code),
        )
    )


# --- Matrice horaire -------------------------------------------------------

BARRE_MAX = 20


def plages_sans(heures):
    """Les plages d'heures (0 à 23) absentes de `heures`, en texte :
    `00 h–02 h, 04 h–18 h` ; une heure seule s'écrit `05 h`."""
    plages = []
    debut = None
    for heure in range(25):
        libre = heure < 24 and heure not in heures
        if libre and debut is None:
            debut = heure
        elif not libre and debut is not None:
            fin = heure - 1
            plages.append(
                f"{debut:02d} h" if debut == fin else f"{debut:02d} h–{fin:02d} h"
            )
            debut = None
    return ", ".join(plages)


def tableau_horaire(par_heure, jours, titre_heure="h", titre_total="total"):
    """La matrice heure × jour en lignes de texte.

    `par_heure` : {(jour, heure): nombre} ; `jours` : les jours en
    colonnes, dans l'ordre (les 14 derniers seulement). Seules les heures
    qui ont un compte forment une ligne ; chaque ligne finit par son total
    et une barre d'au plus 20 caractères. Les nombres sont bruts, sans
    séparateur de milliers. Rend [] sans aucun compte.
    """
    jours = list(jours)[-14:]
    heures = sorted({h for (j, h), n in par_heure.items() if n and j in jours})
    if not heures:
        return []
    totaux = {h: sum(par_heure.get((j, h), 0) for j in jours) for h in heures}
    plus_grand = max(totaux.values()) or 1
    largeur = max([5] + [len(str(n)) for n in par_heure.values()] + [len(titre_total)])
    lignes = [
        f"{titre_heure:<5} "
        + " ".join(f"{j[5:]:>{largeur}}" for j in jours)
        + f" {titre_total:>{largeur}}"
    ]
    for h in heures:
        cellules = " ".join(
            f"{par_heure.get((j, h), 0) or '.':>{largeur}}" for j in jours
        )
        barre = "█" * max(1, round(totaux[h] * BARRE_MAX / plus_grand))
        lignes.append(f"{h:02d} h  {cellules} {totaux[h]:>{largeur}} {barre}")
    par_jour = " ".join(
        f"{sum(par_heure.get((j, h), 0) for h in heures):>{largeur}}" for j in jours
    )
    lignes.append(f"{titre_total:<5} {par_jour} {sum(totaux.values()):>{largeur}}")
    return lignes
