#!/usr/bin/env python3
# © 2026 TechnoLibre (http://www.technolibre.ca)
# License AGPL-3.0 or later (http://www.gnu.org/licenses/agpl)

"""Lire le journal d'une instance Odoo et dire ce qui est à revoir.

La source
---------
`--service UNITE`, ou l'unité détectée comme le fait `update_module.py`
(celle dont WorkingDirectory est ce checkout, sinon la seule active).
Quand la configuration de l'unité pose un `logfile`, Odoo y écrit et le
journal de systemd ne porte que les lignes de systemd : c'est ce fichier
qui est lu. Sinon, `journalctl -u UNITE -o short-iso --show-cursor`,
dont la sortie est lue au fil de l'eau, avec un délai total
(`--timeout`). `--file CHEMIN` lit un fichier donné, sans unité.

Une unité qui pose `LogNamespace=` écrit dans le journal de ce namespace,
que `journalctl -u` seul ne voit pas : la propriété est lue par `systemctl
show` et passe à journalctl (`--namespace=NOM`). `--namespace NOM` la
remplace.

Une configuration que le compte ne peut pas lire laisse `logfile`
inconnu : un `--logfile` d'ExecStart est lu s'il y en a un, sinon le
journal, et une lecture du journal qui ne rend aucun enregistrement
d'Odoo refuse (code 2, conseil sudo) au lieu de dire « rien à revoir ».
Les notes du rapport passent aussi dans `source.notes` de `--json`.

La fenêtre
----------
- `--since-last` : depuis la dernière lecture. Le journal reprend après
  le curseur retenu (`--after-cursor`) ; un fichier reprend à l'octet
  retenu s'il garde le même inode et n'a pas raccourci, sinon il est relu
  depuis le début (rotation) et le rapport le dit. La première fois :
  les dernières 24 h.
- `--last HEURES` ; `--since "AAAA-MM-JJ[ hh:mm[:ss]]"` avec `--until`
  facultatif, en heure locale (une date ancienne lit tout l'historique
  que garde le journal) ; `--by-hour [--days N]` (7 par défaut), qui
  ajoute la matrice des erreurs par heure.
- Sans option de fenêtre : les dernières 24 h.

Le délai total de la lecture est `--timeout` (DELAI_LECTURE). Pour
`--by-hour`, la lecture grandit avec le nombre de jours : sauf `--timeout`
tapé sur la ligne de commande, le délai vaut DELAI_PAR_JOUR secondes par
jour, jamais moins que celui du profil ou du défaut. Sur un terminal,
l'avancée (lignes lues, secondes) s'écrit sur stderr toutes les
PAS_PROGRESSION lignes.

Les bornes passent à journalctl en secondes Unix (`--since @E`) ; pour un
fichier, elles filtrent les enregistrements par leur heure. Seul
`--since-last` lit et écrit l'état.

L'état
------
`<--state-dir>/<unité>.json` (`/var/lib/erplibre-logcheck` par défaut),
`<unité>+<namespace>.json` pour le journal d'un namespace :
`{"unit", "namespace", "cursor", "updated"}` pour le journal, `{"path",
"inode", "offset", "updated"}` pour un fichier. Un curseur ne vaut que
dans le journal qui l'a donné : un état dont le namespace diffère de
celui lu n'en donne pas. Il n'est écrit qu'après une
lecture complète et réussie : une lecture refusée ne fait jamais perdre
une fenêtre. L'écriture passe par un fichier temporaire du même dossier
puis un renommage ; un état qui est un lien symbolique n'est ni lu ni
remplacé. Un dossier où le compte ne peut pas écrire n'empêche pas le
rapport : la position n'est pas retenue et le rapport le dit.

Le rapport
----------
Un résumé d'une ligne par catégorie, puis les sections : [1] traces
Python groupées par leur dernière ligne d'exception, avec l'indication
de leur classe d'exception ; [2] autres erreurs ; [3] requêtes SQL
refusées ; [4] échecs d'envoi de courriel classés
(`lib_ops.mail_diagnostic`, cause passagère ou PERMANENTE, réglage à
regarder, bases, paire From / expéditeur d'enveloppe que cite le
serveur) ; [5] bruit connu et motifs `--ignore` comptés à part, puis les
avertissements connus ; [6] la matrice horaire de `--by-hour` ; [7]
requêtes hors protocole HTTP refusées par gevent ou werkzeug, groupées
par adresse source ; [8] refus d'ACL (INFO, jamais à revoir) ; [9] l'état
des courriels lu dans la base (`--with-db`). Seuls ERROR et CRITICAL
sont « à revoir », plus un échec d'envoi PERMANENT journalisé en WARNING.
Un groupe dont la dernière occurrence précède le dernier démarrage de
l'unité (`ActiveEnterTimestamp`) le dit : sa cause a pu cesser.
`--errors-only` ne garde que ce qui compte au verdict ([1] à [4], [6],
[7]) et [9] : ni résumé, ni bruit, ni refus d'ACL. `--json` rend le
résumé de `lib_ops.journal.resume_json`, aux clés anglaises jamais
traduites.

Les adresses de courriel du rapport, en texte comme en JSON (paire From
/ expéditeur, filtre « De » d'un serveur, titres et échantillons des
traces et des erreurs), restent masquées (`j***@example.org`) ; seul
`--details` les montre, et il ne vient jamais d'un profil.

Une ligne brute hors du format d'Odoo (sortie de `traceback.print_exc`,
`print` sur stderr) n'a pas d'en-tête : elle s'ajoute à l'enregistrement
précédent et ne compte jamais seule (`lib_ops.journal`).

La base, en option
------------------
`--with-db` lit la base de l'instance (`--db`, sinon celle de l'unité)
par psql, sous le compte de l'unité, en transaction en lecture seule :
les courriels par état, `mail.session.batch.size` et les serveurs
sortants (hôte, port, chiffrement, filtre « De », actif). Le nom et le
compte d'un serveur ne sont lus qu'avec `--details`. Une lecture
impossible (compte, droits, psql) ne change pas le verdict : le rapport
le dit, et la clé JSON `database` porte l'erreur.

Le profil
---------
Les réglages du groupe `log_check` d'un profil de production
(`lib_ops.profil`) servent de valeurs par défaut : `--namespace`,
`--days`, `--ignore`, `--state-dir`, `--full-trace`, `--top`,
`--timeout`, `--verbose`, `--with-db`, et `--db` par la base de
l'instance. Le profil est `--profile FICHIER`, sinon celui
de l'unité (`--service` ou unité devinée) ; `--file` ne cherche aucun
profil d'unité et écarte le `namespace` du profil. La ligne de commande
gagne toujours, `--no-profile` coupe le profil. Le rapport texte nomme
le profil et liste chaque valeur reprise ; `--json` ajoute la clé
`profile` et écrit les avertissements sur stderr.

Codes de sortie : 0 rien à revoir ; 1 quelque chose à revoir ; 2 lecture
impossible (droits, unité, fichier, options) ; 130 interrompu.

Lecture seule : rien n'est écrit hors du fichier d'état, aucune base
n'est lue sans `--with-db`. Root n'est pas exigé : un compte du groupe
`systemd-journal` (ou `adm`) lit le journal de l'unité ; sans ce droit,
journalctl ne montre que les messages du compte, et le programme le
détecte et conseille sudo au lieu de dire « rien à revoir ».

Bibliothèque standard seulement, sans syntaxe postérieure à Python 3.7 :
le programme se lance aussi par le python3 d'un serveur de production.
"""

from __future__ import annotations

import argparse
import datetime
import hashlib
import io
import json
import os
import re
import sys
import time
import types

sys.path.append(os.path.normpath(os.path.join(os.path.dirname(__file__), "..", "..")))

from script.database import odoo_backup  # noqa: E402
from script.lib_ops import (  # noqa: E402
    journal,
    mail_diagnostic,
    odoo_instance,
    profil,
    report,
    service,
    systemd,
)

try:
    from script.todo.todo_i18n import t
except Exception:  # pragma: no cover - repli si i18n indisponible

    def t(key: str) -> str:
        return key


RACINE = os.path.normpath(
    os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "..")
)

CODE_RIEN = 0
CODE_A_REVOIR = 1
CODE_REFUS = 2
CODE_INTERROMPU = 130

# Groupe des réglages de cet outil dans un profil (`lib_ops.profil`).
GROUPE = "log_check"

ETAT_PAR_DEFAUT = "/var/lib/erplibre-logcheck"
FENETRE_PAR_DEFAUT = 24
JOURS_PAR_DEFAUT = 7
JOURS_MAX = 3650
DELAI_LECTURE = 300
# Délai d'une lecture `--by-hour`, par jour lu : de quoi lire le journal
# d'une journée chargée, plusieurs centaines de milliers de lignes.
DELAI_PAR_JOUR = 120
# Lignes lues entre deux lignes d'avancée sur un terminal.
PAS_PROGRESSION = 500000
TOP_PAR_DEFAUT = 15
LIGNES_ECHANTILLON = 15
IDS_MONTRES = 10
MODE_ETAT = 0o644
BLOC = 1024 * 1024

# Ce que journalctl écrit sur stderr quand le compte ne voit pas le
# journal du système : le code de sortie reste souvent 0, et la sortie
# vide passerait pour « rien à revoir ».
INDICES_DROITS = (
    "not seeing messages from other users",
    "insufficient permissions",
    "No journal files were",
)

N_ = service.N_
Refus = service.Refus

# Libellés du bruit connu, par identifiant de `journal.BRUIT_CONNU`.
LIBELLES_BRUIT = {
    "sourcemap": N_("Source map (.map) of an outdated asset bundle"),
    "serialization_retry": N_(
        "Concurrent update conflict, retried by Odoo (bad query)"
    ),
    "vapid": N_("Push subscription with an outdated VAPID key"),
    "oauth_invalid_request": N_(
        "OAuth sign-in refused: missing, expired or forged token (invalid_request)"
    ),
    "web_editor_access": N_(
        "Editor channel subscription refused on the websocket (Odoo 18"
        " web_editor: update the Odoo 18 sources)"
    ),
    "push_device_duplicate": N_(
        "Push subscription already registered (unique endpoint)"
    ),
    "dbfilter": N_("Session of a database that dbfilter rejects, closed"),
    "ignored_args": N_(
        "Request argument this Odoo version ignores (web client kept in the"
        " browser cache)"
    ),
    "csrf": N_(
        "Form posted without a valid CSRF token (robot, or a page left open too long)"
    ),
}

# Indication par classe d'exception, par identifiant de
# `journal.INDICES_TRACE`.
INDICES = {
    "access": N_(
        "A user lacks a right on a record (group or record rule); usual"
        " when a visitor follows an outdated link."
    ),
    "missing_record": N_(
        "The record was deleted while a page, link, mail or scheduled"
        " action still points to it."
    ),
    "validation": N_(
        "A check of a module refused the data entered: a message for the"
        " user rather than a bug."
    ),
    "concurrency": N_(
        "Concurrent updates of the same rows: Odoo retries; repeated final"
        " failures point to a scheduled action and users writing the same"
        " records."
    ),
    "database_connection": N_(
        "PostgreSQL connection lost or refused: the server, its"
        " max_connections and db_maxconn of the Odoo configuration."
    ),
    "memory": N_(
        "A worker ran out of memory: limit_memory_soft and"
        " limit_memory_hard of the Odoo configuration, or a heavy report or"
        " export."
    ),
    "time_limit": N_(
        "A request or query ran past its time limit: find the slow page;"
        " raise limit_time_real only for a page that is long by nature."
    ),
    "http_client": N_(
        "A client asked for a page that does not exist or is not allowed:"
        " nothing to fix unless the address is a page of the site."
    ),
    "programming": N_(
        "A programming error in a module: update the module of the last"
        " frame, or report the bug to its author with the traceback."
    ),
}


class Systeme(odoo_backup.Systeme):
    """Les effets de bord : systemctl (`lanceur`), journalctl en flux,
    l'horloge. Un test en dérive une classe et rien de réel n'est lancé."""

    def lire_journal(self, argv, recevoir, delai):
        """Lance `argv` et passe chaque ligne de sa sortie à `recevoir` :
        (code, stderr, tué). Un binaire absent rend 127."""
        env = os.environ.copy()
        env["SYSTEMD_COLORS"] = "0"
        env["SYSTEMD_PAGER"] = ""
        decoupe = Morceleur(recevoir)
        try:
            code, erreurs, tue = self.flux(argv, env, decoupe, delai)
        except OSError as err:
            return 127, str(err), False
        decoupe.finir()
        return code, erreurs, tue

    def flux_progression(self):
        """Le flux où écrire l'avancée d'une lecture : stderr quand c'est
        un terminal, sinon None (minuterie, redirection, test)."""
        try:
            return sys.stderr if sys.stderr.isatty() else None
        except (AttributeError, ValueError):
            return None


class Progression:
    """Compte les lignes lues ; sur `flux`, écrit toutes les
    PAS_PROGRESSION lignes `N lines read, S s` en réécrivant la même
    ligne, puis le total à `finir()`. Sans `flux`, ne fait que compter."""

    def __init__(self, flux, horloge):
        self.flux = flux
        self.horloge = horloge
        self.debut = horloge()
        self.lignes = 0
        self.montree = False

    def _secondes(self):
        return int(self.horloge() - self.debut)

    def ligne(self):
        self.lignes += 1
        if self.flux is None or self.lignes % PAS_PROGRESSION:
            return
        self.flux.write(
            "\r"
            + t("{count} lines read, {seconds} s").format(
                count=self.lignes, seconds=self._secondes()
            )
        )
        self.flux.flush()
        self.montree = True

    def finir(self):
        if not self.montree:
            return
        self.flux.write(
            "\r"
            + t("{count} lines read in {seconds} s.").format(
                count=self.lignes, seconds=self._secondes()
            )
            + "\n"
        )
        self.flux.flush()


class Morceleur:
    """Découpe des blocs d'octets en lignes de texte pour `recevoir`.

    Une ligne de plus de `journal.LIGNE_MAX` octets est rendue coupée, et
    sa suite jusqu'au saut de ligne est perdue : la mémoire ne grossit pas
    avec une ligne démesurée. `reste` porte la fin d'une ligne non encore
    terminée ; `finir()` la rend telle quelle.
    """

    def __init__(self, recevoir):
        self.recevoir = recevoir
        self.reste = b""
        self.coupe = False

    def __call__(self, bloc):
        morceaux = (self.reste + bloc).split(b"\n")
        self.reste = morceaux.pop()
        for brut in morceaux:
            if self.coupe:
                self.coupe = False
                continue
            self.recevoir(brut.decode("utf-8", "replace"))
        if len(self.reste) > journal.LIGNE_MAX:
            if not self.coupe:
                self.recevoir(
                    self.reste[: journal.LIGNE_MAX].decode("utf-8", "replace")
                )
                self.coupe = True
            self.reste = b""

    def finir(self):
        if self.reste and not self.coupe:
            self.recevoir(self.reste.decode("utf-8", "replace"))
        self.reste = b""


def lire_fichier(chemin, depuis, recevoir, garder_fin=True):
    """Lit `chemin` à partir de l'octet `depuis` et passe chaque ligne à
    `recevoir` : (inode, fin), `fin` étant l'octet où reprendre.

    Une dernière ligne sans saut de ligne est une écriture en cours :
    `garder_fin` faux ne la lit pas, et `fin` s'arrête devant elle pour
    que la lecture suivante la prenne entière. Lève OSError.
    """
    with open(chemin, "rb") as fichier:
        info = os.fstat(fichier.fileno())
        fichier.seek(depuis)
        decoupe = Morceleur(recevoir)
        lus = 0
        while True:
            bloc = fichier.read(BLOC)
            if not bloc:
                break
            lus += len(bloc)
            decoupe(bloc)
        fin = depuis + lus
        if garder_fin:
            decoupe.finir()
        elif not decoupe.coupe:
            fin -= len(decoupe.reste)
        return info.st_ino, fin


# --- État ------------------------------------------------------------------


def nom_etat(source):
    """Le nom du fichier d'état : l'unité, suivie de `+<namespace>` pour le
    journal d'un namespace, sinon `file-<nom>-<empreinte>` du chemin lu ;
    il ne contient que des caractères sûrs. « + » n'entre ni dans un nom
    d'unité ni dans un namespace : deux sources ne partagent jamais un
    fichier, et leurs positions ne se mêlent pas."""
    if source.unite:
        if source.kind == "journal" and source.namespace:
            return f"{source.unite}+{source.namespace}.json"
        return source.unite + ".json"
    nom = re.sub(r"[^A-Za-z0-9_.-]", "_", os.path.basename(source.chemin))
    empreinte = hashlib.sha256(source.chemin.encode("utf-8")).hexdigest()
    return f"file-{nom}-{empreinte[:12]}.json"


def lire_etat(chemin):
    """(état, raison) : le dict d'état, {} s'il manque ou ne se lit pas ;
    `raison` dit pourquoi il est ignoré, "" sinon. Un lien symbolique
    n'est pas suivi."""
    if os.path.islink(chemin):
        return {}, t("{path} is a symbolic link: refused.").format(path=chemin)
    try:
        return odoo_backup.lire_etat(chemin), ""
    except OSError as err:
        return {}, str(err.strerror or err)


def ecrire_etat(chemin, donnees):
    """Écrit l'état ; rend "" s'il est écrit, sinon la raison.

    Le dossier manquant est créé (0755). Un lien symbolique à la place du
    fichier refuse : `os.replace` le remplacerait sans le suivre, mais il
    dit qu'un autre compte a la main sur ce nom."""
    dossier = os.path.dirname(chemin)
    try:
        if not os.path.isdir(dossier):
            os.makedirs(dossier, 0o755)
        if os.path.islink(chemin):
            return t("{path} is a symbolic link: refused.").format(path=chemin)
        texte = json.dumps(donnees, indent=2, sort_keys=True) + "\n"
        odoo_backup._ecrire_atomique(
            chemin,
            ".logcheck.",
            texte,
            MODE_ETAT,
            types.SimpleNamespace(root=False),
            None,
        )
    except OSError as err:
        return f"{dossier}: {err.strerror or err}"
    return ""


# --- Source et fenêtre -----------------------------------------------------


def version_odoo(plan, config):
    """La version majeure d'Odoo de l'instance, ou None : `.odoo-version`
    du dossier de travail, sinon `odooNN.0` dans ExecStart ou
    l'addons_path."""
    try:
        with open(os.path.join(plan.wd, ".odoo-version")) as fichier:
            version = mail_diagnostic.version_majeure(fichier.read())
            if version:
                return version
    except (OSError, TypeError):
        pass
    textes = list(getattr(plan, "execstart", []) or []) + [
        str((config or {}).get("addons_path", ""))
    ]
    for texte in textes:
        trouve = re.search(r"odoo(\d+)\.0", texte)
        if trouve:
            return int(trouve.group(1))
    return None


def determiner_source(args, systeme):
    """La source à lire : `kind` (journal ou file), `unite`, `namespace`
    (`--namespace`, sinon LogNamespace= de l'unité), `chemin`, `version`,
    `notes` (lignes à afficher), `config_illisible` (le message du refus
    de lire la configuration, "" sinon), `actif_depuis` (secondes Unix du
    dernier démarrage de l'unité, ou None), `plan` et `config` (l'unité
    détectée et sa configuration lue, None sans elles). Refus sur ce qui
    manque."""
    source = types.SimpleNamespace(
        kind="journal",
        unite="",
        namespace="",
        chemin="",
        version=None,
        notes=[],
        meme_compte=False,
        config_illisible="",
        actif_depuis=None,
        plan=None,
        config=None,
    )
    if args.file:
        source.kind = "file"
        source.chemin = os.path.abspath(args.file)
        return source
    plan = types.SimpleNamespace()
    props = service.detecter_unite(
        args.service,
        systeme,
        RACINE,
        plan,
        devinee=getattr(_application(args), "unite_devinee", None),
    )
    source.unite = plan.unite
    source.actif_depuis = systemd.actif_depuis(plan.unite, systeme.lanceur)
    if args.namespace:
        source.namespace = args.namespace
    else:
        service.detecter_namespace(plan, props)
        source.namespace = plan.namespace
    try:
        service.detecter_compte_et_dossier(None, systeme, plan, props)
        source.meme_compte = plan.utilisateur == plan.courant
        config = service.detecter_config(None, plan)
    except Refus as err:
        # Sans configuration lisible, seul `--logfile` d'ExecStart dit
        # encore où Odoo écrit ; un chemin relatif sans dossier de travail
        # connu ne se résout pas. Sinon le journal est lu, mais un
        # `logfile` de la configuration le laisserait sans ligne d'Odoo :
        # `config_illisible` fait refuser une lecture qui n'en rend
        # aucune (`lire_le_journal`).
        wd = getattr(plan, "wd", None) or ""
        logfile = odoo_instance.fichier_journal(
            getattr(plan, "execstart", None) or [], {}, wd
        )
        if logfile and os.path.isabs(logfile):
            source.kind = "file"
            source.chemin = logfile
            source.version = version_odoo(plan, {})
            return source
        source.config_illisible = err.message(t)
        source.notes.append(
            t("Odoo configuration not read ({error}): the journal is read.").format(
                error=source.config_illisible
            )
        )
        return source
    source.version = version_odoo(plan, config)
    source.plan, source.config = plan, config
    logfile = odoo_instance.fichier_journal(plan.execstart, config, plan.wd)
    if logfile:
        source.kind = "file"
        source.chemin = logfile
    return source


def epoque_locale(texte):
    """Les secondes Unix d'une date locale `AAAA-MM-JJ[ hh:mm[:ss]]`.
    Lève ValueError."""
    texte = " ".join((texte or "").split())
    for forme in ("%Y-%m-%d %H:%M:%S", "%Y-%m-%d %H:%M", "%Y-%m-%d"):
        try:
            return time.mktime(time.strptime(texte, forme))
        except ValueError:
            continue
    raise ValueError(texte)


def calculer_fenetre(args, maintenant):
    """La fenêtre : `mode`, `depuis`, `jusqu` (secondes Unix ou None),
    `incremental`. Lève ValueError sur une date illisible."""
    fenetre = types.SimpleNamespace(
        mode="last-hours",
        depuis=None,
        jusqu=None,
        incremental=False,
        maintenant=maintenant,
    )
    if args.since_last:
        fenetre.mode = "since-last"
        fenetre.incremental = True
    elif args.by_hour:
        fenetre.mode = "by-hour"
        fenetre.depuis = maintenant - args.days * 86400
    elif args.since:
        fenetre.mode = "range"
        fenetre.depuis = epoque_locale(args.since)
        if args.until:
            fenetre.jusqu = epoque_locale(args.until)
    else:
        heures = args.last or FENETRE_PAR_DEFAUT
        fenetre.depuis = maintenant - heures * 3600
    return fenetre


def _iso_epoque(epoque):
    if epoque is None:
        return ""
    return journal.iso(
        datetime.datetime.fromtimestamp(epoque).astimezone().replace(microsecond=0)
    )


# --- Lecture ---------------------------------------------------------------


class Lecture:
    """Le résultat d'une lecture : l'Analyse, l'état à écrire (ou None),
    les notes à afficher. `erreur` non vide : la lecture a échoué."""

    def __init__(self, analyse):
        self.analyse = analyse
        self.etat = None
        self.notes = []
        self.erreur = ""


def conseil_droits():
    return t("run with sudo, or add the user to the systemd-journal group.")


def _entier(valeur):
    """`valeur` en entier positif ou nul, sinon None. Un état modifié à
    la main ou tronqué ne fait pas échouer la lecture : la valeur
    illisible vaut une valeur absente."""
    if isinstance(valeur, bool):
        return None
    try:
        nombre = int(valeur)
    except (TypeError, ValueError, OverflowError):
        return None
    return nombre if nombre >= 0 else None


def _reprise_du_journal(systeme, source, fenetre, etat, lecture):
    """Le curseur où reprendre (`--since-last`), ou None. Un curseur
    retenu pour un autre namespace que celui de `source` est écarté : il
    désigne une position d'un autre journal. Sans curseur lisible,
    `fenetre.depuis` devient l'heure `updated` de l'état, sinon les
    dernières 24 h (première lecture, notée dans `lecture`)."""
    if not fenetre.incremental:
        return None
    curseur = etat.get("cursor")
    if (etat.get("namespace") or "") != source.namespace:
        if isinstance(curseur, str) and curseur:
            lecture.notes.append(
                t("The journal namespace changed: the saved position is not used.")
            )
        curseur = None
    if isinstance(curseur, str) and curseur:
        return curseur
    depuis = _entier(etat.get("updated"))
    if depuis:
        fenetre.depuis = depuis
    else:
        fenetre.depuis = systeme.maintenant() - FENETRE_PAR_DEFAUT * 3600
        lecture.notes.append(t("First run: last 24 h."))
    return None


def delai_horaire(jours, delai=DELAI_LECTURE):
    """Le délai total (secondes) d'une lecture `--by-hour` de `jours`
    jours : DELAI_PAR_JOUR par jour, jamais moins que `delai`."""
    return max(int(delai), DELAI_PAR_JOUR * int(jours))


def delai_lecture(args):
    """Le délai total de la lecture : `--timeout`, sauf pour `--by-hour`
    sans `--timeout` tapé, où il grandit avec `--days`
    (`delai_horaire`)."""
    if not args.by_hour:
        return args.timeout
    application = _application(args)
    if application is not None and application.origine("timeout") == "cli":
        return args.timeout
    return delai_horaire(args.days, args.timeout)


def _recepteur(decoupeur, analyse, progression):
    """La fonction qui reçoit chaque ligne lue : compte, découpe, analyse
    l'enregistrement que la ligne clôt."""

    def recevoir(ligne):
        progression.ligne()
        fini = decoupeur.ajouter(ligne)
        if fini is not None:
            analyse.ajouter(fini)

    return recevoir


def lire_le_journal(args, systeme, source, fenetre, etat, analyse):
    lecture = Lecture(analyse)
    curseur = _reprise_du_journal(systeme, source, fenetre, etat, lecture)
    argv = systemd.commande_journal(
        source.unite,
        fenetre.depuis,
        fenetre.jusqu,
        curseur,
        namespace=source.namespace,
    )
    if args.verbose:
        print(f"+ {service.joindre(argv)}", file=sys.stderr, flush=True)
    decoupeur = journal.Decoupeur()
    debut = systeme.maintenant()
    progression = Progression(systeme.flux_progression(), systeme.maintenant)
    delai = delai_lecture(args)
    code, erreurs, tue = systeme.lire_journal(
        argv, _recepteur(decoupeur, analyse, progression), delai
    )
    progression.finir()
    fini = decoupeur.finir()
    if fini is not None:
        analyse.ajouter(fini)
    if code == 127:
        lecture.erreur = t("journalctl not found: {error}").format(
            error=erreurs.strip()
        )
    elif tue:
        lecture.erreur = t("The journal read exceeded {seconds} s (--timeout).").format(
            seconds=delai
        )
    elif any(indice in erreurs for indice in INDICES_DROITS):
        # Un compte ordinaire voit, malgré l'avertissement, les messages de
        # ses propres processus : sous le compte de l'unité, ceux de
        # l'unité. La lecture n'est admise que si elle a rendu au moins un
        # enregistrement ; une sortie vide ne distingue pas « rien de
        # neuf » de « rien de visible », et dirait à tort « rien à revoir ».
        if source.meme_compte and code == 0 and analyse.enregistrements:
            lecture.notes.append(
                t(
                    "Only the messages of this account are visible: those of"
                    " the unit, which runs under it."
                )
            )
        else:
            lecture.erreur = t(
                "This account cannot read the journal of {unit}: {advice}"
            ).format(unit=source.unite, advice=conseil_droits())
    if lecture.erreur:
        return lecture
    if code != 0:
        lecture.erreur = t("journalctl failed (code {code}): {error}").format(
            code=code, error=" ".join(erreurs.split())[:300]
        )
    elif source.config_illisible and not analyse.enregistrements:
        # Aucune ligne d'Odoo : rien de neuf, ou un `logfile` posé dans la
        # configuration non lue. « Rien à revoir » serait un faux
        # négatif.
        lecture.erreur = t(
            "{error} The journal holds no Odoo record in this window: Odoo"
            " may write to a logfile set in that configuration."
        ).format(error=source.config_illisible)
    if lecture.erreur:
        return lecture
    if fenetre.incremental:
        lecture.etat = {
            "unit": source.unite,
            "namespace": source.namespace,
            "cursor": decoupeur.curseur or curseur,
            "updated": int(debut),
        }
    return lecture


def lire_le_fichier(args, systeme, source, fenetre, etat, analyse):
    lecture = Lecture(analyse)
    depart = 0
    if fenetre.incremental:
        try:
            info = os.stat(source.chemin)
        except OSError as err:
            lecture.erreur = t("Cannot read {path}: {error}").format(
                path=source.chemin, error=err.strerror or err
            )
            return lecture
        offset = _entier(etat.get("offset"))
        if etat.get("path") == source.chemin and offset is not None:
            if _entier(etat.get("inode")) == info.st_ino and offset <= info.st_size:
                depart = offset
            else:
                lecture.notes.append(
                    t("{path} was rotated or truncated: read from the start.").format(
                        path=source.chemin
                    )
                )
        else:
            analyse.depuis = systeme.maintenant() - FENETRE_PAR_DEFAUT * 3600
            lecture.notes.append(t("First run: last 24 h."))
    else:
        analyse.depuis, analyse.jusqu = fenetre.depuis, fenetre.jusqu
    decoupeur = journal.Decoupeur()
    progression = Progression(systeme.flux_progression(), systeme.maintenant)
    try:
        inode, fin = lire_fichier(
            source.chemin,
            depart,
            _recepteur(decoupeur, analyse, progression),
            not fenetre.incremental,
        )
    except OSError as err:
        progression.finir()
        lecture.erreur = t("Cannot read {path}: {error}").format(
            path=source.chemin, error=err.strerror or err
        )
        if isinstance(err, PermissionError):
            lecture.erreur += " " + t("Run with sudo.")
        return lecture
    progression.finir()
    fini = decoupeur.finir()
    if fini is not None:
        analyse.ajouter(fini)
    if fenetre.incremental:
        lecture.etat = {
            "path": source.chemin,
            "inode": inode,
            "offset": fin,
            "updated": int(systeme.maintenant()),
        }
    return lecture


# --- Base, en option -------------------------------------------------------


def requete_courriels(details=False):
    """La requête en lecture seule de `--with-db`, en un seul objet JSON :
    `version`, `batch_size` (`mail.session.batch.size`), `states`
    ({état: nombre} des mail.mail) et `servers` (serveurs sortants). Aucune
    valeur n'y est insérée. `to_jsonb(s)->>'from_filter'` rend NULL où la
    colonne manque (avant 15). Le nom et le compte d'un serveur ne sont
    lus qu'avec `details` ; le mot de passe jamais."""
    colonnes = (
        "'id', s.id, 'host', s.smtp_host, 'port', s.smtp_port,"
        " 'encryption', s.smtp_encryption,"
        " 'from_filter', to_jsonb(s)->>'from_filter',"
        " 'active', s.active, 'sequence', s.sequence"
    )
    if details:
        colonnes += ", 'name', s.name, 'user', s.smtp_user"
    return (
        "SELECT json_build_object("
        "'version', (SELECT latest_version FROM ir_module_module"
        " WHERE name = 'base'),"
        "'batch_size', (SELECT value FROM ir_config_parameter"
        " WHERE key = 'mail.session.batch.size'),"
        "'states', (SELECT json_object_agg(c.state, c.n) FROM"
        " (SELECT m.state, count(*) AS n FROM mail_mail m"
        " GROUP BY m.state) c),"
        f"'servers', (SELECT json_agg(json_build_object({colonnes})"
        " ORDER BY s.sequence, s.id) FROM ir_mail_server s))"
    )


def lire_base(args, systeme, source):
    """L'état des courriels de la base (`--with-db`) : `base` (son nom, ""
    s'il n'est pas connu), `donnees` (le JSON de `requete_courriels`, ou
    None) et `erreur` ("" sans erreur). psql tourne sous le compte de
    l'unité (`odoo_backup.interroger`) : root ou ce compte seulement. Ne
    lève pas : une lecture impossible est une `erreur`."""
    lu = types.SimpleNamespace(base="", donnees=None, erreur="")
    if source.plan is None or source.config is None:
        lu.erreur = t(
            "the configuration of the instance is not read: the database is unknown."
        )
        return lu
    plan = source.plan
    try:
        service.detecter_base(args.db, plan, source.config)
    except Refus as err:
        lu.erreur = err.message(t)
        return lu
    lu.base = plan.base
    cible = odoo_backup.preparer_cible(plan, source.config, None, None, systeme)
    if not cible.interrogeable:
        lu.erreur = t(
            "Reading the database requires sudo or the account {user}."
        ).format(user=plan.utilisateur)
        return lu
    try:
        lu.donnees = odoo_backup.interroger(
            cible, systeme, plan.base, requete_courriels(args.details)
        )
    except odoo_backup.ErreurPg as err:
        lu.erreur = str(err)
    return lu


def _serveur_json(serveur, details):
    """Un serveur sortant pour le JSON : filtre « De » masqué sans
    `details`."""
    entree = dict(serveur or {})
    if not details and entree.get("from_filter"):
        entree["from_filter"] = mail_diagnostic.masquer_adresse(entree["from_filter"])
    return entree


def base_json(lu, details):
    """La clé `database` du JSON, ou None sans `--with-db`."""
    if lu is None:
        return None
    donnees = lu.donnees or {}
    return {
        "name": lu.base,
        "error": lu.erreur,
        "mail_states": donnees.get("states") or {},
        "batch_size": donnees.get("batch_size"),
        "servers": [_serveur_json(s, details) for s in donnees.get("servers") or []],
    }


# --- Rapport texte ---------------------------------------------------------


def _heure(moment):
    return moment.strftime("%Y-%m-%d %H:%M:%S") if moment else ""


def _groupes(rapport, modele, groupes, top, detail, details=False):
    """Une section de groupes : titre (`modele` avec le nombre
    d'enregistrements et de groupes), puis au plus `top` groupes, chacun
    `[Nx] titre` suivi des lignes que rend `detail(groupe)`. Le titre d'un
    groupe garde ses adresses de courriel en clair avec `details`, sinon
    elles sont masquées (`_adresse`)."""
    if not groupes:
        return
    rapport.texte("")
    rapport.texte(
        t(modele).format(count=sum(g.nombre for g in groupes), groups=len(groupes))
    )
    for g in groupes[:top]:
        rapport.texte(f"  [{g.nombre}x] {_adresse(g.titre, details)}")
        for ligne in detail(g):
            rapport.texte("        " + ligne)
    if len(groupes) > top:
        rapport.texte(
            "  " + t("+{count} more group(s) (--top).").format(count=len(groupes) - top)
        )


def _adresse(texte, details):
    """Une adresse de courriel à afficher : en clair avec `--details`,
    sinon masquée."""
    return texte if details else mail_diagnostic.masquer_adresse(texte)


def _section_courriels(rapport, courriels, version, details=False):
    """[4] : une entrée par classe de cause, avec ses heures, les ids des
    courriels, les bases, la paire From / expéditeur d'enveloppe que cite
    un refus d'expéditeur, et le réglage à regarder."""
    if not courriels:
        return
    rapport.texte("")
    rapport.texte(t("[4] Mail sending failures"))
    for g in courriels:
        nature = t("PERMANENT") if g.classe.permanent else t("transient")
        rapport.texte(f"  [{g.nombre}x] {t(g.classe.libelle)} — {nature}")
        rapport.texte(f"        {_heure(g.premier)} – {_heure(g.dernier)}")
        if g.ids:
            ids = sorted(g.ids)
            texte = ", ".join(f"#{i}" for i in ids[:IDS_MONTRES])
            if len(ids) > IDS_MONTRES:
                texte += f" +{len(ids) - IDS_MONTRES}"
            rapport.texte("        " + t("Mails: {ids}").format(ids=texte))
        if g.bases:
            bases = ", ".join(
                f"{base} ({nombre})"
                for base, nombre in sorted(g.bases.items(), key=lambda e: (-e[1], e[0]))
            )
            rapport.texte("        " + t("Databases: {names}").format(names=bases))
        for (de, enveloppe), nombre in sorted(
            g.expediteurs.items(), key=lambda e: (-e[1], e[0])
        ):
            rapport.texte(
                "        "
                + t(
                    "Seen: From {sender}, envelope sender {envelope} ({count}x)"
                ).format(
                    sender=_adresse(de, details),
                    envelope=_adresse(enveloppe, details),
                    count=nombre,
                )
            )
        reglage = t(mail_diagnostic.reglage(g.classe.id, version))
        rapport.texte("        " + t("Check: {setting}").format(setting=reglage))
    rapport.texte(
        "  "
        + t("List and resend the failed mails: {command}").format(
            command="script/odoo/mail_retry.py"
        )
    )


def _libelle_bruit(etiquette):
    libelle = LIBELLES_BRUIT.get(etiquette)
    return t(libelle) if libelle else etiquette


def _section_bruit(rapport, ignores, avertissements):
    """[5] : les ERROR ignorés, bruit connu ou `--ignore`, puis les
    WARNING du bruit connu, jamais à revoir."""
    if not ignores and not avertissements:
        return
    rapport.texte("")
    rapport.texte(t("[5] Ignored as known noise"))
    for etiquette, nombre in sorted(ignores.items(), key=lambda e: (-e[1], e[0])):
        rapport.texte(f"  [{nombre}x] {_libelle_bruit(etiquette)}")
    if avertissements:
        rapport.texte("  " + t("Known warnings, not to review:"))
        for etiquette, nombre in sorted(
            avertissements.items(), key=lambda e: (-e[1], e[0])
        ):
            rapport.texte(f"    [{nombre}x] {_libelle_bruit(etiquette)}")


def _section_horaire(rapport, analyse, fenetre):
    rapport.texte("")
    rapport.texte(t("[6] Errors per hour (local time)"))
    jours = jours_de(fenetre.depuis, fenetre.jusqu or fenetre.maintenant)
    lignes = journal.tableau_horaire(analyse.par_heure, jours, t("hour"), t("total"))
    if not lignes:
        rapport.texte("  " + t("No error in this window."))
        return
    for ligne in lignes:
        rapport.texte("  " + ligne)
    heures = {h for (j, h), n in analyse.par_heure.items() if n and j in jours}
    if len(heures) < 24:
        rapport.texte(
            "  "
            + t("Hours without errors: {ranges}").format(
                ranges=journal.plages_sans(heures)
            )
        )


def _section_acl(rapport, analyse, top):
    """[8] : les refus d'ACL (INFO) par base, opération, uid et modèle."""
    refus = analyse.refus_acl()
    if not refus:
        return
    rapport.texte("")
    rapport.texte(
        t("[8] Access refused by ACLs (INFO, not to review): {count}").format(
            count=sum(nombre for _cle, nombre in refus)
        )
    )
    for (base, operation, uid, modele), nombre in refus[:top]:
        rapport.texte(f"  [{nombre}x] {base} · {operation} · uid {uid} · {modele}")
    if len(refus) > top:
        rapport.texte(
            "  " + t("+{count} more group(s) (--top).").format(count=len(refus) - top)
        )
    rapport.texte(
        "  "
        + t(
            "Usually a page that checks whether the user may edit it, then"
            " served normally: look only when a user should hold this right."
        )
    )


def _ligne_serveur(serveur, details):
    """Un serveur sortant en une ligne : `#id hôte:port · chiffrement ·
    filtre « De » · inactif`, nom et compte en tête avec `details`."""
    parties = [
        "#{} {}:{}".format(serveur.get("id"), serveur.get("host"), serveur.get("port")),
        str(serveur.get("encryption") or "none"),
    ]
    filtre = serveur.get("from_filter")
    if filtre:
        parties.append(
            t("From filter: {value}").format(
                value=filtre if details else mail_diagnostic.masquer_adresse(filtre)
            )
        )
    else:
        parties.append(t("no From filter"))
    if not serveur.get("active", True):
        parties.append(t("inactive"))
    if details:
        parties.insert(1, str(serveur.get("name") or ""))
        if serveur.get("user"):
            parties.insert(2, str(serveur["user"]))
    return " · ".join(parties)


def _section_base(rapport, lu, courriels, details):
    """[9] : l'état des courriels lu dans la base par `--with-db`."""
    rapport.texte("")
    rapport.texte(
        t("[9] Mail state in the database {database} (read-only)").format(
            database=lu.base or "?"
        )
    )
    if lu.erreur:
        rapport.attn(t("Database not read: {error}").format(error=lu.erreur))
        return
    donnees = lu.donnees or {}
    etats = donnees.get("states") or {}
    rapport.champ(
        t("Mails by state"),
        " · ".join(f"{etat} {nombre}" for etat, nombre in sorted(etats.items()))
        or t("none"),
    )
    rapport.champ(
        "mail.session.batch.size",
        str(donnees.get("batch_size") or t("unset")),
    )
    serveurs = donnees.get("servers") or []
    rapport.champ(t("Outgoing mail servers"), str(len(serveurs)))
    for serveur in serveurs:
        rapport.texte("    " + _ligne_serveur(serveur, details))
    # Odoo ne cherche un serveur que parmi les actifs : des serveurs tous
    # archivés le laissent aux options smtp_* du fichier de configuration.
    actifs = [s for s in serveurs if s.get("active", True)]
    if not actifs:
        rapport.attn(t(mail_diagnostic.REGLAGE_SANS_SERVEUR))
    elif any(g.classe.id == "sender" for g in courriels) and any(
        not s.get("from_filter") for s in actifs
    ):
        rapport.attn(
            t(
                "An active outgoing server without From filter takes every"
                " From address: set its From filter to the domain or the"
                " address the SMTP account may send as."
            )
        )
    if etats.get("exception"):
        rapport.texte(
            "  "
            + t("List and resend the failed mails: {command}").format(
                command="script/odoo/mail_retry.py"
            )
        )


def _section_resume(rapport, analyse):
    """Le résumé en tête : une ligne par catégorie, `[!]` à revoir,
    `[ok]` rien, `[i]` information, avec la section qui détaille."""
    entrees = []

    def revue(libelle, groupes, renvoi):
        nombre = sum(g.nombre for g in groupes)
        if nombre:
            texte = t("{count} in {groups} group(s)").format(
                count=nombre, groups=len(groupes)
            )
            entrees.append(("[!]", libelle, f"{texte} → {renvoi}"))
        else:
            entrees.append(("[ok]", libelle, t("none")))

    revue(t("Tracebacks"), analyse.groupes_tracebacks(), "[1]")
    revue(t("Errors"), analyse.groupes_erreurs(), "[2]")
    revue(t("Refused SQL queries"), analyse.groupes_sql(), "[3]")
    courriels = analyse.groupes_courriels()
    echecs = sum(g.nombre for g in courriels)
    if echecs:
        ids = set()
        for g in courriels:
            ids |= g.ids
        texte = t("{count} failure(s), {mails} mail(s) named").format(
            count=echecs, mails=len(ids)
        )
        entrees.append(("[!]", t("Mail sending"), f"{texte} → [4]"))
    else:
        entrees.append(("[ok]", t("Mail sending"), t("none")))
    revue(t("Outside HTTP"), analyse.groupes_protocole(), "[7]")
    bruit = sum(analyse.ignores.values()) + sum(analyse.avertissements_connus.values())
    if bruit:
        entrees.append(("[i]", t("Known noise"), f"{bruit} → [5]"))
    acl = sum(analyse.acl.values())
    if acl:
        entrees.append(("[i]", t("ACL refusals"), f"{acl} → [8]"))
    largeur = max(len(libelle) for _marque, libelle, _texte in entrees)
    rapport.texte("")
    rapport.texte(t("Summary"))
    for marque, libelle, texte in entrees:
        rapport.texte(f"  {marque:<4} {libelle:<{largeur}}  {texte}")


def _entete(rapport, args, source, fenetre, lecture):
    origine = source.unite or source.chemin
    if source.kind == "file" and source.unite:
        origine = f"{source.unite} ({source.chemin})"
    rapport.texte(t("Odoo journal: {source}").format(source=origine))
    application = _application(args)
    if application is not None:
        profil.afficher(application, rapport, t)
    if source.kind == "journal" and source.namespace:
        rapport.champ(t("Journal namespace"), source.namespace)
    if source.actif_depuis is not None:
        rapport.champ(t("Service active since"), _iso_epoque(source.actif_depuis))
    if fenetre.mode == "since-last":
        texte = t("since the last check")
    elif fenetre.mode == "by-hour":
        texte = t("errors per hour over {days} day(s)").format(days=args.days)
    else:
        debut = _iso_epoque(fenetre.depuis) or "…"
        fin = _iso_epoque(fenetre.jusqu)
        if fin:
            texte = "{} → {}".format(debut, fin)
        else:
            texte = t("{start} → now").format(start=debut)
    rapport.champ(t("Window"), texte)
    for note in source.notes + lecture.notes:
        rapport.texte("  " + note)
    rapport.champ(t("Records"), str(lecture.analyse.enregistrements))


def ecrire_texte(rapport, args, source, fenetre, lecture, etat_ecrit, base=None):
    """Le rapport lisible : en-tête, résumé, sections non vides dans
    l'ordre de leur numéro, verdict. `--errors-only` ne garde que les
    sections à revoir ([1] à [4], [6] et [7]) et [9] ; `base` est l'état
    lu par `lire_base`, None sans `--with-db`."""
    analyse = lecture.analyse
    complet = not args.errors_only
    _entete(rapport, args, source, fenetre, lecture)
    if complet:
        _section_resume(rapport, analyse)

    def temps(g):
        """`premier – dernier`, et la mention d'un groupe fini avant le
        dernier démarrage de l'unité."""
        texte = f"{_heure(g.premier)} – {_heure(g.dernier)}"
        if (
            source.actif_depuis is not None
            and g.dernier.timestamp() < source.actif_depuis
        ):
            texte += " · " + t("ended before the last restart")
        return texte

    def trace(g):
        lignes = [f"{temps(g)} · {g.logger} · {g.base}"]
        indice = journal.indice_trace(g.titre)
        if indice in INDICES:
            lignes.append(t("Hint: {hint}").format(hint=t(INDICES[indice])))
        echantillon = g.echantillon
        if not args.full_trace:
            echantillon = echantillon[: LIGNES_ECHANTILLON + 1]
        return lignes + [f"| {_adresse(ligne, args.details)}" for ligne in echantillon]

    def erreur(g):
        return [
            f"{temps(g)} · {g.base}",
            f"| {_adresse(g.echantillon[0], args.details)}",
        ]

    def requete(g):
        return [f"{temps(g)} · {g.base}"]

    def hors_protocole(g):
        return [f"{temps(g)} · {g.logger}"]

    _groupes(
        rapport,
        N_("[1] Python tracebacks: {count} in {groups} group(s)"),
        analyse.groupes_tracebacks(),
        args.top,
        trace,
        args.details,
    )
    _groupes(
        rapport,
        N_("[2] Errors: {count} in {groups} group(s)"),
        analyse.groupes_erreurs(),
        args.top,
        erreur,
        args.details,
    )
    _groupes(
        rapport,
        N_("[3] Refused SQL queries: {count} in {groups} group(s)"),
        analyse.groupes_sql(),
        args.top,
        requete,
    )
    _section_courriels(
        rapport, analyse.groupes_courriels(), source.version, args.details
    )
    if complet:
        _section_bruit(rapport, analyse.ignores, analyse.avertissements_connus)
    if fenetre.mode == "by-hour":
        _section_horaire(rapport, analyse, fenetre)
    protocole = analyse.groupes_protocole()
    _groupes(
        rapport,
        N_("[7] Requests outside the HTTP protocol: {count} from {groups} address(es)"),
        protocole,
        args.top,
        hors_protocole,
    )
    if protocole:
        rapport.texte(
            "  "
            + t(
                "A client talks to an Odoo port directly instead of through"
                " the reverse proxy (TLS sent to a plain HTTP port, scanner):"
                " the HTTP and gevent ports must be reachable from the proxy"
                " only. See script/odoo/health_check.py and"
                " doc/PRODUCTION.md."
            )
        )
    if complet:
        _section_acl(rapport, analyse, args.top)
    if base is not None:
        _section_base(rapport, base, analyse.groupes_courriels(), args.details)
    rapport.texte("")
    total = analyse.total_a_revoir()
    if total:
        rapport.attn(t("{count} record(s) to review.").format(count=total))
    else:
        rapport.ok(t("Nothing to review."))
    if fenetre.incremental and etat_ecrit:
        rapport.attn(t("Position not saved: {reason}").format(reason=etat_ecrit))


def jours_de(depuis, jusqu):
    """Les jours locaux de la fenêtre, de `depuis` à `jusqu` (secondes
    Unix) compris."""
    fin = datetime.date.fromtimestamp(jusqu)
    jour = datetime.date.fromtimestamp(depuis) if depuis else fin
    jours = []
    while jour <= fin:
        jours.append(jour.strftime("%Y-%m-%d"))
        jour += datetime.timedelta(days=1)
    return jours


# --- Programme -------------------------------------------------------------

TYPES = service.types_argparse(t)


def _type_namespace(valeur):
    if not systemd.namespace_valide(valeur):
        raise argparse.ArgumentTypeError(
            t("invalid journal namespace: {name}").format(name=valeur)
        )
    return valeur


def _type_regex(valeur):
    try:
        return re.compile(valeur)
    except re.error as err:
        raise argparse.ArgumentTypeError(
            t("invalid regular expression: {error}").format(error=err)
        )


def _type_jours(valeur):
    try:
        nombre = int(valeur)
    except ValueError:
        nombre = 0
    if not 1 <= nombre <= JOURS_MAX:
        raise argparse.ArgumentTypeError(
            t("expected a number of days from 1 to {maximum}: {value}").format(
                maximum=JOURS_MAX, value=valeur
            )
        )
    return nombre


def construire_parseur():
    """Le parser de l'outil, sans analyse ni effet de bord : `analyser`
    l'emploie, et todo en tire le catalogue des réglages."""
    parser = argparse.ArgumentParser(
        description=t(
            "Read the journal of an Odoo instance: tracebacks, errors,"
            " refused SQL queries and mail sending failures to review."
        )
    )
    source = parser.add_mutually_exclusive_group()
    source.add_argument(
        "--service",
        type=TYPES.unite,
        help=t(
            "systemd unit; default: the unit whose WorkingDirectory is this"
            " checkout, else the only active one."
        ),
    )
    source.add_argument(
        "--file",
        help=t("Odoo log file to read instead of a unit."),
    )
    parser.add_argument(
        "--namespace",
        type=_type_namespace,
        help=t(
            "systemd journal namespace to read; default: LogNamespace= of the unit."
        ),
    )
    fenetre = parser.add_mutually_exclusive_group()
    fenetre.add_argument(
        "--since-last",
        action="store_true",
        help=t("Since the last check (position kept in --state-dir)."),
    )
    fenetre.add_argument(
        "--last",
        type=TYPES.secondes,
        metavar="HOURS",
        help=t("The last HOURS hours."),
    )
    fenetre.add_argument(
        "--since",
        metavar="DATE",
        help=t("From this local date: YYYY-MM-DD[ HH:MM[:SS]]."),
    )
    fenetre.add_argument(
        "--by-hour",
        action="store_true",
        help=t("Errors per hour over --days days."),
    )
    parser.add_argument(
        "--until",
        metavar="DATE",
        help=t("With --since: up to this local date."),
    )
    parser.add_argument(
        "--days",
        type=_type_jours,
        default=JOURS_PAR_DEFAUT,
        help=t("Days of --by-hour; default: {days}.").format(days=JOURS_PAR_DEFAUT),
    )
    parser.add_argument(
        "--ignore",
        action="append",
        type=_type_regex,
        default=[],
        metavar="REGEX",
        help=t(
            "Records whose header line or final exception matches REGEX"
            " are not to review; repeatable."
        ),
    )
    parser.add_argument(
        "--state-dir",
        default=ETAT_PAR_DEFAUT,
        help=t("State directory; default: {path}.").format(path=ETAT_PAR_DEFAUT),
    )
    parser.add_argument(
        "--json",
        action="store_true",
        help=t("Print the summary as JSON (untranslated keys)."),
    )
    parser.add_argument(
        "--full-trace",
        action="store_true",
        help=t("Show every line of each traceback sample."),
    )
    parser.add_argument(
        "--top",
        type=TYPES.secondes,
        default=TOP_PAR_DEFAUT,
        metavar="N",
        help=t("Groups shown per section; default: {count}.").format(
            count=TOP_PAR_DEFAUT
        ),
    )
    parser.add_argument(
        "--timeout",
        type=TYPES.secondes,
        default=DELAI_LECTURE,
        help=t(
            "Maximum seconds for the journal read; default: {seconds}. With"
            " --by-hour and no --timeout typed: {per_day} s per day, never"
            " less."
        ).format(seconds=DELAI_LECTURE, per_day=DELAI_PAR_JOUR),
    )
    parser.add_argument(
        "--errors-only",
        action="store_true",
        help=t(
            "Only the sections to review: no summary, known noise nor ACL refusals."
        ),
    )
    parser.add_argument(
        "--with-db",
        action="store_true",
        help=t(
            "Also read the database, read-only, under the account of the"
            " unit: mails by state and outgoing mail servers, without"
            " personal data."
        ),
    )
    parser.add_argument(
        "--db",
        type=TYPES.base,
        help=t(
            "Database read by --with-db; default: that of the unit or of"
            " its configuration."
        ),
    )
    parser.add_argument(
        "--details",
        action="store_true",
        help=t(
            "Show personal data: mail addresses in clear, name and login of"
            " the outgoing servers with --with-db."
        ),
    )
    parser.add_argument(
        "-v",
        "--verbose",
        action="store_true",
        help=t("Show each system command on stderr."),
    )
    return parser


def valider(parser, args):
    """Les contrôles d'après analyse, valeurs du profil posées : un refus
    sort par `parser.error` (code 2)."""
    if args.until and not args.since:
        parser.error(t("--until requires --since."))
    if args.namespace and args.file:
        parser.error(t("--namespace cannot be combined with --file."))
    if args.with_db and args.file:
        parser.error(t("--with-db reads the database of a service, not --file."))


def analyser(argv=None, lanceur=None):
    """Les options de `argv`, profil appliqué (`args.profil`).

    `lanceur` permet de deviner l'unité qui nomme le profil quand
    `--service` et `--file` manquent ; sans lui, seul un `--service` ou un
    `--profile` explicite en trouve un."""
    parser = construire_parseur()
    args, _application = profil.analyser(
        parser,
        argv,
        GROUPE,
        t,
        RACINE,
        lanceur=lanceur,
        utilise_service=profil.outil(GROUPE).avec_service,
    )
    valider(parser, args)
    return args


def _application(args):
    """L'`Application` du profil posée par `analyser`, ou None."""
    return getattr(args, "profil", None)


def _profil_json(args):
    """La clé `"profile"` de la sortie JSON, ou None sans profil."""
    application = _application(args)
    return application.json() if application is not None else None


def _avertir_profil(args):
    """En `--json`, les ATTN du profil vont sur stderr : stdout ne porte
    que le JSON."""
    application = _application(args)
    if application is None or not application.actif:
        return
    erreurs = report.Rapport(flux=sys.stderr, couleur=None)
    for ligne in application.avertissements(t):
        erreurs.attn(ligne)


def _json_echec(code, message, profil_json=None):
    donnees = {"version": 1, "exit_code": code, "error": message}
    if profil_json is not None:
        donnees["profile"] = profil_json
    return json.dumps(donnees, ensure_ascii=False)


def executer(args, systeme, flux):
    rapport = report.Rapport(flux=io.StringIO() if args.json else flux, couleur=None)
    if args.json:
        _avertir_profil(args)
    try:
        source = determiner_source(args, systeme)
        fenetre = calculer_fenetre(args, systeme.maintenant())
    except Refus as err:
        return _refuser(args, flux, err.message(t))
    except ValueError as err:
        return _refuser(args, flux, t("Invalid date: {value}").format(value=err))
    analyse = journal.Analyse(args.ignore, True, version=source.version)
    chemin_etat = os.path.join(os.path.abspath(args.state_dir), nom_etat(source))
    etat, raison_etat = {}, ""
    if fenetre.incremental:
        etat, raison_etat = lire_etat(chemin_etat)
    lire = lire_le_journal if source.kind == "journal" else lire_le_fichier
    lecture = lire(args, systeme, source, fenetre, etat, analyse)
    if lecture.erreur:
        return _refuser(args, flux, lecture.erreur)
    etat_ecrit = None
    if lecture.etat is not None:
        etat_ecrit = raison_etat or ecrire_etat(chemin_etat, lecture.etat)
    base = lire_base(args, systeme, source) if args.with_db else None
    code = CODE_A_REVOIR if analyse.total_a_revoir() else CODE_RIEN
    if args.json:
        resume = journal.resume_json(
            analyse,
            source={
                "kind": source.kind,
                "unit": source.unite,
                "namespace": source.namespace,
                "path": source.chemin,
                "notes": source.notes + lecture.notes,
                "active_since": _iso_epoque(source.actif_depuis),
            },
            fenetre={
                "mode": fenetre.mode,
                "since": _iso_epoque(fenetre.depuis),
                "until": _iso_epoque(fenetre.jusqu),
                "timeout": delai_lecture(args),
            },
            etat={
                "saved": etat_ecrit == "",
                "path": chemin_etat if fenetre.incremental else "",
                "reason": etat_ecrit or "",
            },
            code=code,
            version=source.version,
            redemarrage=source.actif_depuis,
            details=args.details,
            base=base_json(base, args.details),
        )
        profil_json = _profil_json(args)
        if profil_json is not None:
            resume["profile"] = profil_json
        print(json.dumps(resume, ensure_ascii=False, indent=2), file=flux)
        return code
    ecrire_texte(rapport, args, source, fenetre, lecture, etat_ecrit, base)
    return code


def _refuser(args, flux, message):
    if args.json:
        print(_json_echec(CODE_REFUS, message, _profil_json(args)), file=flux)
    print(f"❌ {message}", file=sys.stderr)
    return CODE_REFUS


def main(argv=None, systeme=None, flux=None):
    # Le système d'un test sert aussi à deviner l'unité du profil ; sinon il
    # n'est construit qu'après l'analyse, qui donne `--verbose`.
    args = analyser(argv, lanceur=systeme.lanceur if systeme else systemd.lancer)
    systeme = systeme or Systeme(verbeux=args.verbose)
    try:
        return executer(args, systeme, flux or sys.stdout)
    except KeyboardInterrupt:
        print(t("Interrupted."), file=sys.stderr)
        return CODE_INTERROMPU
    except Exception as err:
        # Python sortirait en 1, « à revoir » : une erreur imprévue est
        # une lecture impossible, code 2.
        return _refuser(
            args,
            flux or sys.stdout,
            t("Unexpected error: {error}").format(error=err),
        )


if __name__ == "__main__":
    sys.exit(main())
