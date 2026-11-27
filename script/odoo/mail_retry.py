#!/usr/bin/env python3
# © 2026 TechnoLibre (http://www.technolibre.ca)
# License AGPL-3.0 or later (http://www.gnu.org/licenses/agpl)

"""Lister les courriels d'Odoo en échec d'envoi, et les remettre en file.

Le déroulé
----------
1. Détection, comme `update_module.py` : l'unité (`--service`, sinon celle
   dont WorkingDirectory est ce checkout, sinon la seule active), son
   compte, son dossier, sa configuration et la base (`--db`, sinon `-d`
   de l'unité, sinon `db_name`). Avec `--all-databases`, une base
   introuvable n'arrête rien : seule la liste par base se fait.
2. Liste, en LECTURE SEULE : une requête psql sous le compte de l'unité
   (`runuser` sous root ; hors root, `sudo -n -u COMPTE --` quand une
   règle NOPASSWD le permet, voir `preparer_lecture`), avec les
   paramètres de connexion de sa configuration et `PGOPTIONS` qui force
   une transaction en lecture seule. Elle rend les `mail.mail` à l'état
   `exception` créés dans les `--days` derniers jours (30 par défaut), du
   plus ancien au plus récent : id, date, sujet (dans `mail_message`,
   dont mail.mail hérite), destinataires, `failure_reason`,
   `failure_type` quand la colonne existe, et le document lié (`model`,
   `res_id`) ; plus le compte par état, le paramètre
   `mail.session.batch.size`, la version du module `base`, les serveurs
   sortants (hôte, port, chiffrement, filtre « De », actif) et, avec
   `--sent N`, les N derniers courriels envoyés encore présents.
   `create_date` est un horodatage UTC sans fuseau : la fenêtre se
   compare à `now() AT TIME ZONE 'UTC'`, quel que soit le fuseau de la
   session.
3. Affichage : chaque courriel avec ses destinataires MASQUÉS
   (`j***@example.org`, nom affiché réduit à son initiale ; `--details`
   montre tout) et sa cause classée par `lib_ops.mail_diagnostic`,
   passagère ou PERMANENTE. Une adresse invalide ou au domaine
   probablement mal tapé (`lib_ops.email_check`) fait passer la cause à
   « adresse invalide », avec la correction proposée, masquée elle
   aussi, et le document lié où la corriger. Puis les totaux par sujet,
   par cause et par jour, et les avertissements : une cause permanente
   échouera de nouveau au renvoi tant que le réglage nommé n'est pas
   corrigé ; un refus par la limite de messages par session du serveur
   SMTP donne le plus grand groupe de destinataires de ces courriels et
   la valeur de `mail.session.batch.size` : une session porte jusqu'à
   autant de courriels (1000 sans le paramètre), un message par
   destinataire de chacun, et le serveur compte la somme ; un renvoi
   avant de baisser le lot ou de relever la limite échoue de nouveau et
   peut doubler l'envoi aux premiers destinataires. Plus de 10 courriels
   SÉLECTIONNÉS avec `mail.session.batch.size` absent ou au-dessus de 20
   risquent la même limite. Aucun serveur sortant actif : Odoo envoie
   par les options smtp_* de son fichier de configuration.
   `--all-databases` ajoute, en lecture seule, le compte des courriels
   en échec et en file de chaque base qui a une table `mail_mail`.
4. Sélection : `--resend all | oldest N | ids 1,2,3`, avec `--yes` hors
   terminal ; sur un terminal sans `--resend`, un menu ([a] tous,
   [o] les plus anciens, [i] des ids, [c] un par un, [n] aucun — le
   défaut ; [c] demande un dernier accord, Ctrl-C y annule tout). Le
   menu n'est offert que si le shell d'Odoo se construit et que son
   programme existe ; `--list` et `--all-databases` n'affichent
   que la liste.
5. Renvoi par l'ORM, jamais par SQL : le shell d'Odoo construit à partir
   de l'ExecStart de l'unité (`service.commande_shell` : `odoo_bin.sh
   shell` derrière run.sh, les options de l'unité comme `--addons-path`
   gardées), lancé sous son compte dans son dossier de travail, reçoit
   sur son entrée un court script qui relit les courriels encore en
   `exception` et rend son bilan en JSON entre deux sentinelles (`odoo
   shell` annule à sa sortie ce qui n'est pas validé). Trois façons :
   - par défaut, `action_retry()` quand la méthode existe, sinon
     `write({'state': 'outgoing'})`, puis la validation : l'action
     planifiée « Mail: Email Queue Manager » envoie la file à son
     prochain passage, toutes les heures par défaut en Odoo 18 ;
   - `--send-now` appelle ensuite `process_email_queue(ids=…)` sur les
     courriels remis en file, et rapporte l'état de chacun ;
   - `--interval S` traite les courriels un par un : `mark_outgoing()`
     SANS validation, puis `send(auto_commit=True)`, qui ouvre sa propre
     session SMTP et valide lui-même chaque courriel, puis S secondes
     d'attente avant le suivant. L'état `outgoing` n'est donc jamais
     visible de l'action planifiée avant l'envoi, et l'espacement ne
     dépend pas de sa période.
   Avec `--send-now` ou `--interval`, chaque courriel est rapporté
   envoyé, supprimé par Odoo après traitement (`auto_delete` : envoyé,
   ou écarté pour une adresse invalide), de nouveau en échec, ou encore
   en file, lu par SQL en lecture seule après la validation. Le délai du
   shell grandit de `--interval` plus 60 s (le délai SMTP d'Odoo) par
   courriel. `--send-now` avec `--interval` au-dessus de 0 est refusé ;
   un intervalle du profil est écarté par `--send-now`.
6. Trace : chaque renvoi lancé est noté par `logger -t
   erplibre-mail-retry` (qui, base, unité, méthode, ids, issue ; jamais
   d'adresse ni de sujet), sinon dans `/var/lib/erplibre-mail-retry/
   resend.log` ; quand ni l'un ni l'autre ne s'écrit, un avertissement le
   dit.

Codes de sortie : 0 aucun échec, ou tous les courriels choisis remis en
file (ou envoyés) ; 1 des échecs listés et non renvoyés, une partie de la
sélection ignorée (déjà renvoyée, supprimée, ou absente de la liste), ou
un courriel de nouveau en échec ; 2 refusé ou impossible (détection,
droits, psql, shell sans réponse) ; 130 interrompu.

Profil : `--days`, `--timeout`, `--interval`, `--verbose` et la base
(`instance.db`) se lisent aussi dans le profil JSON de l'instance
(`lib_ops.profil`, groupe `mail_retry`) ; la ligne de commande gagne
toujours, et `--no-profile` l'ignore. `--details`, `--resend`, `--yes`,
`--list`, `--send-now`, `--sent`, `--all-databases`, `--dry-run` et
`--json` ne s'y persistent jamais : ils se choisissent à chaque
lancement.

Root n'est nécessaire que pour devenir le compte de l'unité : lancé sous
ce compte, ou par un compte qu'une règle sudo NOPASSWD laisse devenir ce
compte, le programme n'en demande pas. Le mot de passe de la base ne
passe jamais par une ligne de commande : avec sudo, psql n'est lancé que
si la configuration n'en porte pas. `--dry-run` montre la sélection et
les commandes exactes sans rien écrire ; sans accès à la base, il montre
les commandes prévues et sort en 0.

Bibliothèque standard seulement, sans syntaxe postérieure à Python 3.7 :
le programme se lance aussi par le python3 d'un serveur de production.
"""

from __future__ import annotations

import argparse
import collections
import datetime
import io
import json
import os
import re
import sys
import types

sys.path.append(os.path.normpath(os.path.join(os.path.dirname(__file__), "..", "..")))

from script.database import odoo_backup  # noqa: E402
from script.lib_ops import (  # noqa: E402
    email_check,
    mail_diagnostic,
    postgres,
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
# Groupe du profil de l'instance que lit cet outil.
GROUPE = "mail_retry"

CODE_OK = 0
CODE_RESTE = 1
CODE_REFUS = 2
CODE_INTERROMPU = 130

JOURS_PAR_DEFAUT = 30
JOURS_MAX = 3650
LOT_PAR_DEFAUT = 10
DELAI_SHELL = 300
# Délai d'une connexion SMTP d'Odoo (`SMTP_TIMEOUT` d'ir.mail_server) :
# la part du délai du shell que reçoit chaque courriel envoyé.
DELAI_SMTP = 60
INTERVALLE_MAX = 3600
ENVOYES_PAR_DEFAUT = 20
ENVOYES_MAX = 500
# Au plus autant de bases lues par `--all-databases` : deux requêtes par
# base, chacune bornée par le délai de psql.
BASES_MAX = 100
# Au-delà de ce nombre de courriels, un `mail.session.batch.size` absent
# ou plus grand que `LOT_SUR` fait envoyer tout le lot sur une seule
# connexion SMTP.
SEUIL_LOT = 10
LOT_SUR = 20
TOP = 10
# Longueur à laquelle `requete_liste` coupe les destinataires : une liste
# qui l'atteint en compte au moins autant qu'elle en montre.
LONGUEUR_DESTINATAIRES = 300

# La trace des renvois : l'étiquette syslog, et le fichier de repli quand
# `logger` échoue. Au plus `IDS_TRACE` ids par liste dans une ligne, que
# syslog coupe vers 1 Kio.
ETIQUETTE_TRACE = "erplibre-mail-retry"
DOSSIER_TRACE = "/var/lib/erplibre-mail-retry"
FICHIER_TRACE = "resend.log"
IDS_TRACE = 60

DEBUT_JSON = "MAIL_RETRY_JSON_BEGIN"
FIN_JSON = "MAIL_RETRY_JSON_END"

# Le script donné à `odoo shell` sur son entrée. Seuls la liste d'ids
# (entiers validés rendus par repr()), l'intervalle (entier validé) et
# SEND_NOW (booléen) y sont insérés, par `script_renvoi`. `exists()`
# écarte un courriel supprimé entre la liste et le renvoi ; le filtre sur
# l'état en écarte un déjà renvoyé. `action_retry` et `mark_outgoing`
# n'existent pas dans toutes les versions : `write` les remplace, au même
# effet. `etats` relit les états par SQL après la validation : le cache
# de l'ORM ne voit pas une ligne supprimée par `auto_delete`.
#
# L'envoi espacé termine la transaction (`rollback`, rien n'y reste à
# valider) avant chaque attente : la session ne dort pas « idle in
# transaction », ne retient aucun instantané, et l'état du courriel
# suivant est relu par SQL APRÈS l'attente. Un courriel renvoyé depuis
# Odoo pendant l'attente est alors ignoré, et non rapporté en erreur de
# sérialisation.
SCRIPT_COMMUN = """
import json
import time


def etats(ids):
    if not ids:
        return {}
    env.cr.execute(
        'SELECT id, state FROM mail_mail WHERE id IN %s', (tuple(ids),)
    )
    lus = dict(env.cr.fetchall())
    return {str(i): lus.get(i) or 'deleted' for i in ids}


def remettre(mails):
    if hasattr(mails, 'mark_outgoing'):
        mails.mark_outgoing()
    else:
        mails.write({'state': 'outgoing'})


outcomes = {}
errors = {}
"""

SCRIPT_FILE = """
mails = env['mail.mail'].sudo().browse(IDS).exists()
mails = mails.filtered(lambda m: m.state == 'exception')
if hasattr(mails, 'action_retry'):
    mails.action_retry()
    methode = 'action_retry'
else:
    mails.write({'state': 'outgoing'})
    methode = 'write'
env.cr.commit()
requeued = sorted(mails.filtered(lambda m: m.state == 'outgoing').ids)
skipped = sorted(set(IDS) - set(requeued))
if SEND_NOW and requeued:
    env['mail.mail'].sudo().process_email_queue(ids=requeued)
    env.cr.commit()
    methode += '+process_email_queue'
    outcomes = etats(requeued)
"""

SCRIPT_ESPACE = """
methode = 'send'
requeued = []
skipped = []
for mid in IDS:
    mail = env['mail.mail'].sudo().browse(mid).exists()
    if not mail or mail.state != 'exception':
        skipped.append(mid)
        continue
    if requeued:
        env.cr.rollback()
        time.sleep(INTERVAL)
        if etats([mid]).get(str(mid)) != 'exception':
            skipped.append(mid)
            continue
    requeued.append(mid)
    try:
        remettre(mail)
        mail.send(auto_commit=True)
        env.cr.commit()
    except Exception as err:
        env.cr.rollback()
        outcomes[str(mid)] = 'error'
        errors[str(mid)] = type(err).__name__
        continue
    outcomes.update(etats([mid]))
skipped = sorted(skipped)
"""

SCRIPT_BILAN = """
print('%s')
print(json.dumps({'requested': IDS, 'requeued': requeued,
                  'skipped': skipped, 'method': methode,
                  'outcomes': outcomes, 'errors': errors}))
print('%s')
""" % (DEBUT_JSON, FIN_JSON)

# La liste des bases du serveur où se connecter : ni modèle ni base
# fermée aux connexions.
REQUETE_BASES = (
    "SELECT json_build_object('databases', (SELECT json_agg(datname"
    " ORDER BY datname) FROM pg_database WHERE datallowconn"
    " AND NOT datistemplate))"
)
# Une base d'Odoo a la table `mail_mail` ; `to_regclass` rend NULL sans
# erreur quand elle manque.
REQUETE_ODOO = (
    "SELECT json_build_object('odoo', to_regclass('public.mail_mail') IS NOT NULL)"
)


def _fenetre(jours):
    return f"m.create_date > (now() AT TIME ZONE 'UTC') - interval '{int(jours)} days'"


def _destinataires():
    """L'expression des destinataires d'un `mail_mail m` : `email_to`,
    sinon les adresses de ses partenaires, coupée à
    `LONGUEUR_DESTINATAIRES`."""
    return (
        "left(COALESCE(NULLIF(m.email_to, ''),"
        " (SELECT string_agg(p.email, ', ')"
        " FROM mail_mail_res_partner_rel r"
        " JOIN res_partner p ON p.id = r.res_partner_id"
        f" WHERE r.mail_mail_id = m.id), ''), {LONGUEUR_DESTINATAIRES})"
    )


def requete_liste(jours, details=False, envoyes=0):
    """La requête de lecture, en un seul objet JSON. `jours` et `envoyes`
    sont des entiers validés : ce sont les seules valeurs insérées.
    `to_jsonb(m)->>'failure_type'` rend NULL quand la colonne n'existe pas
    dans la version lue, sans requête de plus. `details` ajoute le nom et
    le compte des serveurs sortants ; `envoyes` > 0, la clé `sent` : les
    derniers courriels à l'état `sent`, du plus récent au plus ancien."""
    fenetre = _fenetre(jours)
    envoyes_sql = ""
    if int(envoyes) > 0:
        envoyes_sql = (
            ",'sent', (SELECT json_agg(e ORDER BY e.date DESC, e.id DESC)"
            " FROM (SELECT m.id,"
            " floor(extract(epoch FROM m.write_date))::bigint AS date,"
            " left(COALESCE(g.subject, ''), 160) AS subject,"
            f" {_destinataires()} AS recipients"
            " FROM mail_mail m"
            " LEFT JOIN mail_message g ON g.id = m.mail_message_id"
            " WHERE m.state = 'sent'"
            f" ORDER BY m.write_date DESC, m.id DESC LIMIT {int(envoyes)}) e)"
        )
    return (
        "SELECT json_build_object("
        "'version', (SELECT latest_version FROM ir_module_module"
        " WHERE name = 'base'),"
        "'batch_size', (SELECT value FROM ir_config_parameter"
        " WHERE key = 'mail.session.batch.size'),"
        "'counts', (SELECT json_object_agg(c.state, c.n) FROM"
        " (SELECT m.state, count(*) AS n FROM mail_mail m"
        f" WHERE {fenetre} GROUP BY m.state) c),"
        f"{mail_diagnostic.sql_serveurs(details)},"
        "'failures', (SELECT json_agg(f ORDER BY f.date, f.id) FROM"
        " (SELECT m.id,"
        " floor(extract(epoch FROM m.create_date))::bigint AS date,"
        " left(COALESCE(g.subject, ''), 160) AS subject,"
        f" {_destinataires()} AS recipients,"
        " left(COALESCE(m.failure_reason, ''), 1000) AS reason,"
        " to_jsonb(m)->>'failure_type' AS failure_type,"
        " g.model AS model, g.res_id AS res_id"
        " FROM mail_mail m"
        " LEFT JOIN mail_message g ON g.id = m.mail_message_id"
        f" WHERE m.state = 'exception' AND {fenetre}) f)"
        f"{envoyes_sql})"
    )


def requete_compte(jours):
    """Le compte, sur une base, des courriels en échec dans la fenêtre de
    `jours` (entier validé) et des courriels en file, en JSON."""
    return (
        "SELECT json_build_object("
        "'failed', count(*) FILTER (WHERE m.state = 'exception'"
        f" AND {_fenetre(jours)}),"
        "'queued', count(*) FILTER (WHERE m.state = 'outgoing'))"
        " FROM mail_mail m"
    )


# --- Masquage --------------------------------------------------------------

RE_ADRESSE = re.compile(r"([^<>@\s,;\"']+)@([^<>\s,;\"']+)")
RE_NOM_ADRESSE = re.compile(r"^(.*?)<([^<>]*)>\s*$")


def decouper(destinataires):
    """Les destinataires coupés à chaque `,` ou `;` hors guillemets et
    hors chevrons, chaque morceau sans ses espaces de bord, les vides
    omis : un nom affiché cité qui contient une virgule
    (`"Exemple, Inc." <v***@example.org>`, que produit `formataddr`)
    reste entier. Une barre oblique inverse protège le caractère qui la
    suit dans des guillemets."""
    morceaux, courant = [], []
    guillemets = chevrons = protege = False
    for caractere in destinataires or "":
        if protege:
            protege = False
        elif guillemets and caractere == "\\":
            protege = True
        elif caractere == '"' and not chevrons:
            guillemets = not guillemets
        elif caractere == "<" and not guillemets:
            chevrons = True
        elif caractere == ">" and not guillemets:
            chevrons = False
        elif caractere in ",;" and not (guillemets or chevrons):
            morceaux.append("".join(courant))
            courant = []
            continue
        courant.append(caractere)
    morceaux.append("".join(courant))
    return [m.strip() for m in morceaux if m.strip()]


def _masquer_adresse(adresse):
    trouve = RE_ADRESSE.search(adresse)
    if not trouve:
        adresse = adresse.strip()
        return adresse[:1] + "***" if adresse else ""
    return f"{trouve.group(1)[:1]}***@{trouve.group(2)}"


def masquer(destinataires):
    """Les destinataires, chaque adresse réduite à son initiale et à son
    domaine (`j***@example.org`), un nom affiché à son initiale
    (`J*** <j***@example.org>`). Séparateurs `,` et `;` (`decouper`)."""
    parties = []
    for partie in decouper(destinataires):
        nomme = RE_NOM_ADRESSE.match(partie)
        if nomme:
            nom = nomme.group(1).strip().strip("\"'").strip()
            adresse = _masquer_adresse(nomme.group(2))
            parties.append(f"{nom[:1]}*** <{adresse}>" if nom else f"<{adresse}>")
        else:
            parties.append(_masquer_adresse(partie))
    return ", ".join(parties)


def masquer_texte(texte):
    """`texte` où chaque adresse est réduite à son initiale et à son
    domaine (`j***@example.org`), le reste intact. La raison d'un échec
    peut nommer les destinataires (`SMTPRecipientsRefused: {'adresse':
    (552, …)}`, rejet 5.1.1) : sa cause passe par ici quand les
    destinataires sont masqués."""
    return RE_ADRESSE.sub(lambda m: _masquer_adresse(m.group(0)), texte or "")


# --- Données ---------------------------------------------------------------


def masquer_suspecte(adresse):
    """Une adresse invalide masquée : l'initiale de sa partie locale, puis
    tout ce qui suit sa dernière « @ », gardé tel quel pour que la faute
    de domaine reste visible (`j***@exemple'org`). Sans « @ », l'initiale
    seule."""
    adresse = (adresse or "").strip()
    if "@" not in adresse:
        return adresse[:1] + "***" if adresse else ""
    locale, domaine = adresse.rsplit("@", 1)
    return f"{locale[:1]}***@{domaine}"


def adresses_de(destinataires, coupees=False):
    """Les adresses d'une liste de destinataires (`,` ou `;` hors
    guillemets, `decouper`), chacune tirée de ses chevrons quand un nom
    l'accompagne. `coupees` : la liste a atteint la coupe de la requête,
    et sa dernière adresse, peut-être tronquée, est écartée."""
    adresses = []
    for partie in decouper(destinataires):
        nomme = RE_NOM_ADRESSE.match(partie)
        adresses.append(nomme.group(2).strip() if nomme else partie)
    if coupees and adresses:
        adresses.pop()
    return adresses


class Suspecte:
    """Une adresse de destinataire invalide ou au domaine probablement mal
    tapé : l'adresse, la raison (modèle anglais d'`email_check`) et la
    correction proposée, ou None."""

    def __init__(self, adresse, raison, suggestion):
        self.adresse = adresse
        self.raison = raison
        self.suggestion = suggestion

    def montree(self, details):
        """(adresse, suggestion) telles qu'elles sortent : entières avec
        `details`, masquées sinon."""
        if details:
            return self.adresse, self.suggestion
        suggestion = self.suggestion and _masquer_adresse(self.suggestion)
        return masquer_suspecte(self.adresse), suggestion

    def json(self, details):
        adresse, suggestion = self.montree(details)
        return collections.OrderedDict(
            (
                ("address", adresse),
                ("reason", self.raison),
                ("suggestion", suggestion),
            )
        )


# Les classes qu'une adresse suspecte remplace : un refus du destinataire
# par le serveur distant, une adresse déjà jugée invalide par Odoo, ou
# aucune cause lue. Une autre cause (limite de session, authentification…)
# reste la vraie raison de l'échec.
CLASSES_REMPLACEES = ("recipient", "invalid_address")


class Echec:
    """Un courriel en échec : id, date (secondes Unix), sujet,
    destinataires, raison, type d'échec, document lié (`modele`,
    `res_id`), adresses suspectes, classe et cause courte."""

    def __init__(self, donnees):
        self.id = int(donnees.get("id"))
        self.date = int(donnees.get("date") or 0)
        self.sujet = donnees.get("subject") or ""
        self.destinataires = donnees.get("recipients") or ""
        self.raison = donnees.get("reason") or ""
        self.type = donnees.get("failure_type") or None
        self.modele = donnees.get("model") or None
        try:
            self.res_id = int(donnees.get("res_id") or 0) or None
        except (TypeError, ValueError):
            self.res_id = None
        self.classe = mail_diagnostic.classer_echec(self.raison, self.type)
        self.cause = mail_diagnostic.cause_courte(self.raison)
        _nombre, coupees = self.nombre_destinataires()
        self.suspectes = []
        for adresse in adresses_de(self.destinataires, coupees):
            raison, suggestion = email_check.verifier(adresse)
            if raison is not None:
                self.suspectes.append(Suspecte(adresse, raison, suggestion))
        if self.suspectes and (
            self.classe is None or self.classe.id in CLASSES_REMPLACEES
        ):
            self.classe = mail_diagnostic.ADRESSE_INVALIDE

    def jour(self):
        return datetime.datetime.fromtimestamp(self.date).strftime("%Y-%m-%d")

    def nombre_destinataires(self):
        """(nombre, au_moins) : les adresses lues dans les destinataires,
        et vrai quand la liste atteint la coupe de la requête — il y en a
        alors au moins autant. Une adresse coupée en son milieu compte
        encore si son « @ » reste."""
        nombre = len(RE_ADRESSE.findall(self.destinataires))
        return nombre, len(self.destinataires) >= LONGUEUR_DESTINATAIRES

    def heure(self):
        return datetime.datetime.fromtimestamp(self.date).strftime("%Y-%m-%d %H:%M")

    def document(self):
        """Le document lié au format `modèle #id`, ou ""."""
        if not self.modele:
            return ""
        if self.res_id:
            return f"{self.modele} #{self.res_id}"
        return self.modele


def plus_grand_groupe(echecs):
    """(nombre, au_moins) : le plus grand groupe de destinataires de
    `echecs`, et vrai dès qu'une liste a été coupée par la requête (elle
    en cache peut-être plus que le plus long groupe entier)."""
    comptes = [e.nombre_destinataires() for e in echecs]
    if not comptes:
        return 0, False
    return max(n for n, _c in comptes), any(c for _n, c in comptes)


def texte_groupe(nombre, au_moins):
    """Le plus grand groupe tel qu'il s'affiche : « au moins N », N, ou
    « inconnu »."""
    if au_moins:
        return t("at least {count}").format(count=nombre)
    if nombre:
        return str(nombre)
    return t("unknown")


def limites_de_session(echecs):
    """Les échecs refusés par la limite de messages par session."""
    return [e for e in echecs if e.classe and e.classe.id == "session_limit"]


def cause_montree(echec, details):
    """La cause courte telle qu'elle sort, au texte comme en JSON :
    entière avec `details`, adresses masquées sinon."""
    return echec.cause if details else masquer_texte(echec.cause)


def libelle_cause(echec, details=False):
    """La cause affichée : le libellé de la classe, sinon la cause
    courte (`cause_montree`), sinon « cause inconnue »."""
    if echec.classe is not None:
        return t(echec.classe.libelle)
    return cause_montree(echec, details) or t("unknown cause")


class Systeme(odoo_backup.Systeme):
    """Les effets de bord : systemctl, psql (`requete`), le shell d'Odoo
    (`shell_odoo`, hérité d'`odoo_backup.Systeme`), le terminal, la trace
    des renvois (`ecrire_trace`). Un test en dérive une classe et rien de
    réel n'est lancé ; `dossier_trace` remplace le dossier de repli de la
    trace."""

    def __init__(
        self, verbeux=False, interactif=None, demander=None, dossier_trace=None
    ):
        super().__init__(verbeux=verbeux)
        self.interactif = (
            sys.stdin.isatty() and sys.stdout.isatty()
            if interactif is None
            else interactif
        )
        self.demander = demander or input
        self.dossier_trace = dossier_trace or DOSSIER_TRACE

    def existe(self, chemin):
        return os.path.isfile(chemin)

    def accessible(self, dossier):
        """Vrai quand le compte courant peut traverser `dossier` et tout
        son chemin, condition pour y lancer un processus."""
        return os.access(dossier, os.X_OK)

    def qui(self):
        """Le compte qui lance le renvoi : celui qui a appelé sudo
        (`SUDO_USER`) quand l'outil tourne sous root, sinon le compte
        courant. Hors root, `SUDO_USER` n'est qu'une variable que
        l'appelant a pu poser : la trace ne la croit pas."""
        if self.euid() == 0 and os.environ.get("SUDO_USER"):
            return os.environ["SUDO_USER"]
        return self.utilisateur_courant()

    def ecrire_trace(self, message):
        """Note `message` (une ligne, sans donnée personnelle) : dans le
        journal système par `logger -t erplibre-mail-retry`, sinon à la
        fin du fichier de repli (`dossier_trace/resend.log`, dossier créé
        en 0750), daté. Rend "journal", le chemin du fichier, ou None
        quand rien n'a pu s'écrire ; ne lève pas."""
        code, _sortie = self.lanceur(
            ["logger", "-t", ETIQUETTE_TRACE, "--", message], timeout=15
        )
        if code == 0:
            return "journal"
        chemin = os.path.join(self.dossier_trace, FICHIER_TRACE)
        moment = datetime.datetime.fromtimestamp(self.maintenant())
        try:
            os.makedirs(self.dossier_trace, 0o750, exist_ok=True)
            with open(chemin, "a", encoding="utf-8") as fichier:
                fichier.write(
                    "{} {}: {}\n".format(
                        moment.astimezone().isoformat(timespec="seconds"),
                        ETIQUETTE_TRACE,
                        message,
                    )
                )
        except OSError:
            return None
        return chemin


def commande_shell(plan):
    """La commande du shell d'Odoo de l'unité, sous son compte, construite
    à partir de son ExecStart (`service.commande_shell`). Lève
    service.Refus quand l'ExecStart ne nomme aucun lanceur d'Odoo."""
    return service.commande_shell(plan)


def preparer_lecture(plan, config, systeme):
    """La cible psql de l'instance (`odoo_backup.preparer_cible`), avec le
    repli sur sudo : hors root et hors du compte de l'unité, quand
    `sudo -n -u COMPTE -- true` réussit sans terminal
    (`service.essayer_sudo`),
    `plan.par_sudo` devient vrai — le shell d'Odoo passe alors aussi par
    sudo (`service.envelopper`). sudo remet l'environnement à zéro : les
    variables PostgreSQL passent par `env K=V…` sur la ligne de commande,
    donc psql n'est lancé ainsi que si la configuration ne porte aucun mot
    de passe de base ; sinon `cible.mot_de_passe_sudo` est vrai et la cible
    reste non interrogeable. Les variables sont celles de la lecture
    seule : cette cible ne sert qu'à lire."""
    cible = odoo_backup.preparer_cible(plan, config, None, None, systeme)
    plan.par_sudo = False
    cible.mot_de_passe_sudo = False
    if cible.interrogeable or not service.essayer_sudo(plan, systeme):
        return cible
    plan.par_sudo = True
    variables = odoo_backup.variables_pg(cible, True)
    if any(variables.get(nom) for nom in postgres.SECRETS):
        cible.mot_de_passe_sudo = True
        return cible
    cible.prefixe = (
        service.prefixe_sudo(plan.utilisateur)
        + ["env"]
        + [f"{cle}={valeur}" for cle, valeur in sorted(variables.items())]
    )
    cible.interrogeable = True
    return cible


def script_renvoi(ids, intervalle=0, envoyer=False):
    """Le script du shell pour ces ids (entiers) : la remise en file, suivie
    de `process_email_queue` avec `envoyer`, ou l'envoi un par un espacé
    de `intervalle` secondes (entier > 0)."""
    ids = [int(i) for i in ids]
    intervalle = int(intervalle or 0)
    tete = "IDS = {}\nINTERVAL = {}\nSEND_NOW = {}\n".format(
        repr(ids), intervalle, bool(envoyer)
    )
    corps = SCRIPT_ESPACE if intervalle > 0 else SCRIPT_FILE
    return tete + SCRIPT_COMMUN + corps + SCRIPT_BILAN


def lire_bilan(sortie):
    """Le JSON entre les sentinelles de la sortie du shell, ou None."""
    return service.lire_bilan(sortie, DEBUT_JSON, FIN_JSON)


def delai_shell(args, nombre):
    """Le délai du shell pour `nombre` courriels : `--timeout`, plus, quand
    le shell envoie lui-même (`--send-now`, `--interval`), le délai SMTP
    d'Odoo et l'intervalle par courriel."""
    intervalle = args.interval or 0
    if intervalle or args.send_now:
        return args.timeout + nombre * (intervalle + DELAI_SMTP)
    return args.timeout


# --- Affichage -------------------------------------------------------------


def _liste_ids(ids):
    return ", ".join(f"#{i}" for i in ids)


def afficher_serveurs(rapport, donnees, details):
    """Les serveurs sortants lus (`mail_diagnostic.sql_serveurs`), et
    l'avertissement quand aucun n'est actif."""
    serveurs = donnees.get("servers") or []
    rapport.champ(t("Outgoing mail servers"), str(len(serveurs)))
    for serveur in serveurs:
        rapport.texte("    " + mail_diagnostic.ligne_serveur(serveur, details, t))
    if mail_diagnostic.sans_serveur_actif(serveurs):
        rapport.attn(t(mail_diagnostic.REGLAGE_SANS_SERVEUR))


def afficher_echec(rapport, echec, details):
    """Un courriel en échec : id, heure, sujet, destinataires et cause,
    puis ses adresses suspectes et, pour une adresse invalide, le document
    lié où la corriger."""
    rapport.texte(f"  #{echec.id}  {echec.heure()}  « {echec.sujet} »")
    destinataires = (
        echec.destinataires if details else masquer(echec.destinataires)
    ) or t("(no recipient recorded)")
    ligne = "      {} {} — {} {}".format(
        t("To:"),
        destinataires,
        t("cause:"),
        libelle_cause(echec, details),
    )
    if echec.classe is not None:
        ligne += " — " + (t("PERMANENT") if echec.classe.permanent else t("transient"))
    rapport.texte(ligne)
    if details and echec.cause:
        rapport.texte(f"      {echec.cause}")
    for suspecte in echec.suspectes:
        adresse, suggestion = suspecte.montree(details)
        texte = t("Suspicious address: {address} — {reason}").format(
            address=adresse, reason=t(suspecte.raison)
        )
        if suggestion:
            texte += "; " + t("suggestion: {address}").format(address=suggestion)
        rapport.texte(f"      {texte}")
    if echec.classe is mail_diagnostic.ADRESSE_INVALIDE and echec.document():
        rapport.texte(
            "      "
            + t(
                "Linked document: {document} — correct the address there"
                " or on its contact, then resend."
            ).format(document=echec.document())
        )


def afficher_liste(rapport, args, echecs, donnees, version, nombre_choisi):
    """La liste et ses avertissements. `nombre_choisi` est le nombre de
    courriels que vise le renvoi pour l'avertissement de lot : la sélection
    de `--resend`, toute la liste quand aucun renvoi n'est possible, None
    quand le menu choisira (l'avertissement suit alors le choix)."""
    comptes = donnees.get("counts") or {}
    if comptes:
        rapport.champ(
            t("Mail states"),
            ", ".join(f"{etat}: {n}" for etat, n in sorted(comptes.items())),
        )
    afficher_serveurs(rapport, donnees, args.details)
    if not echecs:
        rapport.ok(
            t("No failed mail in the last {days} day(s).").format(days=args.days)
        )
        return
    rapport.texte("")
    rapport.texte(
        t("{count} failed mail(s) in the last {days} day(s):").format(
            count=len(echecs), days=args.days
        )
    )
    for echec in echecs:
        afficher_echec(rapport, echec, args.details)
    for titre, cles in (
        (t("By subject"), [e.sujet or "-" for e in echecs]),
        (t("By cause"), [libelle_cause(e, args.details) for e in echecs]),
        (t("By day"), [e.jour() for e in echecs]),
    ):
        compte = collections.Counter(cles)
        rapport.texte("")
        rapport.texte(titre)
        for cle, n in sorted(compte.items(), key=lambda e: (-e[1], e[0]))[:TOP]:
            rapport.texte(f"  {n:>5}  {cle}")
    rapport.texte("")
    permanents = [e for e in echecs if e.classe and e.classe.permanent]
    if permanents:
        rapport.attn(
            t(
                "{count} mail(s) failed for a PERMANENT cause: a resend fails"
                " again until the setting is fixed."
            ).format(count=len(permanents))
        )
        for identifiant in sorted({e.classe.id for e in permanents}):
            classe = mail_diagnostic.PAR_ID[identifiant]
            rapport.detail(
                "{} : {}".format(
                    t(classe.libelle),
                    t(mail_diagnostic.reglage(identifiant, version)),
                )
            )
    suspects = [e for e in echecs if e.suspectes]
    if suspects:
        rapport.attn(
            t(
                "{count} mail(s) have a recipient address that is invalid or"
                " probably misspelled: correct it in Odoo, on the linked"
                " document or the contact, then resend."
            ).format(count=len(suspects))
        )
    lot = donnees.get("batch_size")
    limites = limites_de_session(echecs)
    if limites:
        avertir_limite_de_session(rapport, limites, lot)
    if nombre_choisi is not None and not args.interval:
        avertir_lot(rapport, nombre_choisi, lot)


def avertir_lot(rapport, nombre, lot):
    """Plus de `SEUIL_LOT` courriels à renvoyer avec un
    `mail.session.batch.size` absent ou au-dessus de `LOT_SUR` : la
    limite de messages par connexion du serveur peut refuser une partie du
    renvoi. Le renvoi espacé (`--interval`), une session par courriel, ne
    passe pas ici."""
    if nombre > SEUIL_LOT and not _lot_sur(lot):
        rapport.attn(
            t(
                "{count} mails and mail.session.batch.size is {value}: a"
                " server limit of messages per connection may refuse part"
                " of the resend; set it to 10 or 20 first."
            ).format(count=nombre, value=lot if lot else t("unset"))
        )


def avertir_limite_de_session(rapport, limites, lot):
    """L'avertissement des refus par la limite de messages par session :
    leur plus grand groupe de destinataires (`plus_grand_groupe`) et la
    valeur `lot` de `mail.session.batch.size`. Odoo ouvre une session par
    lot de ce nombre de courriels (1000 sans le paramètre) et y envoie un
    message par destinataire de chacun : le serveur compte la somme des
    groupes du lot. Baisser le lot suffit quand le lot multiplié par le
    plus grand groupe passe sous la limite ; un groupe qui la dépasse seul
    exige de relever la limite. Un renvoi avant l'un ou l'autre rouvre une
    session qui refuse de nouveau au même rang : les premiers
    destinataires, déjà servis, reçoivent le courriel une seconde fois."""
    groupe = texte_groupe(*plus_grand_groupe(limites))
    rapport.attn(
        t(
            "{count} mail(s) refused by the per-session message limit of the"
            " SMTP server; largest recipient group: {recipients};"
            " mail.session.batch.size: {value}. One session carries up to"
            " that many mails (1000 when unset) and one message per"
            " recipient of each: the server counts the sum. Before any"
            " resend, lower mail.session.batch.size so that it times the"
            " largest group stays under the limit, or raise the server limit"
            " when one mail's group alone exceeds it: a resend before that"
            " fails again and may deliver twice to the first recipients."
        ).format(
            count=len(limites),
            recipients=groupe,
            value=lot if lot else t("unset"),
        )
    )


def _lot_sur(valeur):
    try:
        return 0 < int(str(valeur).strip()) <= LOT_SUR
    except (TypeError, ValueError):
        return False


def afficher_envoyes(rapport, envoyes, details, nombre):
    """`--sent` : les derniers courriels envoyés encore présents, du plus
    récent au plus ancien, destinataires masqués et sujet seulement avec
    `details`."""
    rapport.texte("")
    rapport.texte(
        t(
            "Last {count} sent mail(s), most recent first (mails deleted"
            " once sent, auto_delete, do not appear):"
        ).format(count=nombre)
    )
    if not envoyes:
        rapport.texte("  " + t("no sent mail found"))
        return
    for envoye in envoyes:
        moment = datetime.datetime.fromtimestamp(int(envoye.get("date") or 0)).strftime(
            "%Y-%m-%d %H:%M"
        )
        destinataires = envoye.get("recipients") or ""
        if not details:
            destinataires = masquer(destinataires)
        ligne = "  #{}  {}  {} {}".format(
            envoye.get("id"),
            moment,
            t("To:"),
            destinataires or t("(no recipient recorded)"),
        )
        if details and envoye.get("subject"):
            ligne += f"  « {envoye['subject']} »"
        rapport.texte(ligne)


def envoyes_json(envoyes, details):
    """`--sent` pour le JSON : sujet seulement avec `details`."""
    sortie = []
    for envoye in envoyes or []:
        entree = collections.OrderedDict(
            (
                ("id", envoye.get("id")),
                (
                    "date",
                    datetime.datetime.fromtimestamp(int(envoye.get("date") or 0))
                    .astimezone()
                    .isoformat(timespec="seconds"),
                ),
                (
                    "recipients",
                    envoye.get("recipients") or ""
                    if details
                    else masquer(envoye.get("recipients") or ""),
                ),
            )
        )
        if details:
            entree["subject"] = envoye.get("subject") or ""
        sortie.append(entree)
    return sortie


# --- Sélection -------------------------------------------------------------


def lire_selection(valeurs):
    """`--resend` en (mode, valeur) : ("all", None), ("oldest", N) ou
    ("ids", [entiers]). Lève ValueError."""
    if not valeurs:
        raise ValueError("")
    mode, reste = valeurs[0].lower(), valeurs[1:]
    if mode == "all" and not reste:
        return "all", None
    if mode == "oldest" and len(reste) == 1:
        nombre = int(reste[0])
        if nombre < 1:
            raise ValueError(reste[0])
        return "oldest", nombre
    if mode == "ids" and reste:
        ids = []
        for morceau in re.split(r"[,\s]+", " ".join(reste)):
            if morceau:
                ids.append(int(morceau))
        if not ids or any(i < 1 for i in ids):
            raise ValueError(" ".join(reste))
        return "ids", ids
    raise ValueError(" ".join(valeurs))


def choisir(echecs, mode, valeur):
    """(ids choisis, ids demandés absents de la liste), dans l'ordre de la
    liste (du plus ancien au plus récent)."""
    listes = [e.id for e in echecs]
    if mode == "all":
        return listes, []
    if mode == "oldest":
        return listes[:valeur], []
    voulus = list(dict.fromkeys(valeur))
    return [i for i in listes if i in voulus], [i for i in voulus if i not in listes]


def menu(systeme, echecs, details=False):
    """Le choix au terminal : (mode, valeur), ou None pour aucun. Entrée
    vide, réponse inconnue, fin de l'entrée et Ctrl-C valent « aucun ».
    `[c]` passe les courriels un par un (`choisir_un_par_un`)."""
    try:
        reponse = (
            systeme.demander(
                t(
                    "Resend: [a]ll ({count})  [o]ldest batch  [i]ds"
                    "  [c]hoose one by one  [n]one [n]: "
                ).format(count=len(echecs))
            )
            .strip()
            .lower()
        )
        if reponse in ("a", "all", "t", "tous"):
            return "all", None
        if reponse in ("o", "oldest"):
            texte = systeme.demander(
                t("How many of the oldest? [{count}]: ").format(count=LOT_PAR_DEFAUT)
            ).strip()
            return lire_selection(["oldest", texte or str(LOT_PAR_DEFAUT)])
        if reponse in ("i", "ids"):
            texte = systeme.demander(t("Mail ids (comma list): ")).strip()
            return lire_selection(["ids", texte])
        if reponse in ("c", "choose", "choisir"):
            ids = choisir_un_par_un(systeme, echecs, details)
            return ("ids", ids) if ids else None
    except (EOFError, KeyboardInterrupt, ValueError):
        return None
    return None


def choisir_un_par_un(systeme, echecs, details=False):
    """Les ids choisis en passant chaque courriel au terminal : id, heure,
    destinataires masqués (entiers avec `details`, qui montre aussi le
    sujet) et cause, puis `[y/N/q]`. `q` arrête et garde ce qui est déjà
    choisi ; la fin de l'entrée et Ctrl-C annulent tout, comme au menu.
    Une sélection non vide n'est rendue qu'après un dernier accord
    (`demander_oui`) : sinon, rien."""
    choisis = []
    for echec in echecs:
        destinataires = (
            echec.destinataires if details else masquer(echec.destinataires)
        ) or t("(no recipient recorded)")
        description = "#{} {} — {} {} — {}".format(
            echec.id,
            echec.heure(),
            t("To:"),
            destinataires,
            libelle_cause(echec, details),
        )
        if details and echec.sujet:
            description += f" — « {echec.sujet} »"
        try:
            reponse = (
                systeme.demander(
                    t("{mail} — resend? [y/N/q] ").format(mail=description)
                )
                .strip()
                .lower()
            )
        except (EOFError, KeyboardInterrupt):
            return []
        if reponse in ("q", "quit", "quitter"):
            break
        if reponse in ("y", "yes", "o", "oui"):
            choisis.append(echec.id)
    if choisis and not demander_oui(
        systeme, t("Resend {count} mail(s)? [y/N] ").format(count=len(choisis))
    ):
        return []
    return choisis


# --- Renvoi ----------------------------------------------------------------


def _compter_issues(bilan):
    """{issue: [ids]} des courriels envoyés par le shell, ids triés."""
    issues = collections.OrderedDict()
    for cle, issue in sorted(
        (bilan.get("outcomes") or {}).items(), key=lambda e: int(e[0])
    ):
        issues.setdefault(issue, []).append(int(cle))
    return issues


def afficher_issues(rapport, issues):
    """L'état de chaque courriel envoyé par le shell. Rend vrai quand un
    courriel est de nouveau en échec ou a levé une erreur."""
    libelles = {
        "sent": (rapport.ok, t("{count} mail(s) sent ({ids}).")),
        "deleted": (
            rapport.ok,
            t(
                "{count} mail(s) handled then deleted by Odoo (auto_delete:"
                " sent, or dropped for an invalid address) ({ids})."
            ),
        ),
        "exception": (
            rapport.fail,
            t("{count} mail(s) failed again ({ids}): list them again."),
        ),
        "outgoing": (
            rapport.attn,
            t("{count} mail(s) still queued ({ids})."),
        ),
        "cancel": (rapport.attn, t("{count} mail(s) cancelled ({ids}).")),
        "error": (
            rapport.fail,
            t(
                "{count} mail(s) raised an error in the Odoo shell and stay"
                " failed ({ids})."
            ),
        ),
    }
    for issue, ids in issues.items():
        ecrire, modele = libelles.get(
            issue,
            (rapport.attn, t("{count} mail(s) in state {state} ({ids}).")),
        )
        ecrire(modele.format(count=len(ids), ids=_liste_ids(ids), state=issue))
    return bool(set(issues) & {"exception", "error"})


def renvoyer(plan, systeme, rapport, args, ids):
    """Le shell d'Odoo remet `ids` en file, ou les envoie (`--send-now`,
    `--interval`) : (code, bilan ou None). Le délai suit le nombre de
    courriels (`delai_shell`)."""
    if plan.shell is None:
        rapport.fail(plan.refus_shell)
        return CODE_REFUS, None
    argv = plan.shell
    delai = delai_shell(args, len(ids))
    code, sortie, erreurs = systeme.shell_odoo(
        argv,
        plan.wd,
        script_renvoi(ids, args.interval, args.send_now),
        delai,
    )
    if code == 124:
        rapport.fail(
            t(
                "The Odoo shell exceeded {seconds} s and was stopped: whether"
                " the mails were requeued is unknown; list them again."
            ).format(seconds=delai)
        )
        return CODE_REFUS, None
    bilan = lire_bilan(sortie)
    if bilan is None:
        rapport.fail(
            t("The Odoo shell returned no result (code {code}).").format(code=code)
        )
        rapport.extrait((erreurs or sortie).strip().splitlines()[-5:], 5)
        return CODE_REFUS, None
    remis = [int(i) for i in bilan.get("requeued") or []]
    ignores = [int(i) for i in bilan.get("skipped") or []]
    issues = _compter_issues(bilan)
    if remis and not issues:
        rapport.ok(
            t("{count} mail(s) requeued ({ids}).").format(
                count=len(remis), ids=_liste_ids(remis)
            )
        )
    if ignores:
        rapport.attn(
            t("{count} mail(s) skipped: no longer failed or deleted ({ids}).").format(
                count=len(ignores), ids=_liste_ids(ignores)
            )
        )
    nouveaux_echecs = afficher_issues(rapport, issues)
    if remis and not issues:
        rapport.texte(
            "  "
            + t(
                "The scheduled action 'Mail: Email Queue Manager' sends them"
                " at its next run, every hour by default in Odoo 18. To send"
                " now: --send-now, or in Odoo, Settings > Technical >"
                " Scheduled Actions > Mail: Email Queue Manager > Run"
                " Manually. Run this tool again to see what failed again."
            )
        )
    return (CODE_RESTE if ignores or nouveaux_echecs else CODE_OK), bilan


def _ids_trace(ids):
    """Une liste d'ids pour la trace : `IDS_TRACE` au plus, puis `+N`."""
    ids = [int(i) for i in ids or []]
    texte = ",".join(str(i) for i in ids[:IDS_TRACE]) or "-"
    if len(ids) > IDS_TRACE:
        texte += f",+{len(ids) - IDS_TRACE}"
    return texte


def message_trace(plan, systeme, args, ids, code, bilan):
    """La ligne de trace d'un renvoi lancé : qui, compte et unité, base,
    méthode, ids demandés, remis, ignorés et issues, code de sortie
    (`unknown` sans bilan). Jamais d'adresse, de sujet ni de corps."""
    if args.interval:
        mode = f"interval={int(args.interval)}"
    elif args.send_now:
        mode = "send-now"
    else:
        mode = "queue"
    parties = [
        f"user={systeme.qui()}",
        f"account={plan.utilisateur}",
        f"unit={plan.unite}",
        f"database={plan.base}",
        f"mode={mode}",
        f"requested={_ids_trace(ids)}",
    ]
    if bilan is None:
        parties.append("result=unknown")
    else:
        parties += [
            f"method={bilan.get('method') or '-'}",
            f"requeued={_ids_trace(bilan.get('requeued'))}",
            f"skipped={_ids_trace(bilan.get('skipped'))}",
        ]
        for issue, liste in _compter_issues(bilan).items():
            parties.append(f"{issue}={_ids_trace(liste)}")
    parties.append(f"exit={code}")
    return " ".join(parties)


def tracer(plan, systeme, rapport, args, ids, code, bilan):
    """Note le renvoi (`Systeme.ecrire_trace`) et dit où ; un
    avertissement quand la trace n'a pas pu s'écrire. Rend le lieu de la
    trace, ou None."""
    lieu = systeme.ecrire_trace(message_trace(plan, systeme, args, ids, code, bilan))
    if lieu is None:
        rapport.attn(
            t(
                "The resend trace could not be written: logger failed and"
                " {path} is not writable; note the resend yourself."
            ).format(path=os.path.join(systeme.dossier_trace, FICHIER_TRACE))
        )
    elif lieu == "journal":
        rapport.detail(
            t("Resend traced in the system journal ({tag}).").format(
                tag=ETIQUETTE_TRACE
            )
        )
    else:
        rapport.detail(t("Resend traced in {path}.").format(path=lieu))
    return lieu


def _shell_affiche(plan):
    """`cd WD && COMMANDE` du shell, ou la raison pour laquelle il ne se
    construit pas."""
    if plan.shell is None:
        return plan.refus_shell
    return f"cd {service.joindre([plan.wd])} && " + service.joindre(plan.shell)


def simuler(plan, rapport, args, ids):
    rapport.sim(
        t("Would resend {count} mail(s): {ids}").format(
            count=len(ids), ids=_liste_ids(ids)
        )
    )
    rapport.sim(
        t("Odoo shell time limit: {seconds} s").format(
            seconds=delai_shell(args, len(ids))
        )
    )
    rapport.sim(_shell_affiche(plan) + " <<'EOF'")
    script = script_renvoi(ids, args.interval, args.send_now)
    for ligne in script.strip("\n").splitlines():
        rapport.texte(f"      {ligne}")
    rapport.texte("      EOF")


# --- Programme -------------------------------------------------------------

TYPES = service.types_argparse(t)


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


def _type_intervalle(valeur):
    try:
        nombre = int(valeur)
    except (TypeError, ValueError):
        nombre = -1
    if not 0 <= nombre <= INTERVALLE_MAX:
        raise argparse.ArgumentTypeError(
            t("expected seconds from 0 (no spacing) to {maximum}: {value}").format(
                maximum=INTERVALLE_MAX, value=valeur
            )
        )
    return nombre


def _type_envoyes(valeur):
    try:
        nombre = int(valeur)
    except (TypeError, ValueError):
        nombre = 0
    if not 1 <= nombre <= ENVOYES_MAX:
        raise argparse.ArgumentTypeError(
            t("expected a number of mails from 1 to {maximum}: {value}").format(
                maximum=ENVOYES_MAX, value=valeur
            )
        )
    return nombre


def construire_parseur():
    """Le parser de l'outil, sans rien analyser ni lancer : todo le lit
    pour le catalogue des réglages, aides dans la langue courante."""
    parser = argparse.ArgumentParser(
        description=t(
            "List the failed outgoing mails of an Odoo instance (read-only),"
            " then requeue the chosen ones through the Odoo shell."
        )
    )
    parser.add_argument(
        "--service",
        type=TYPES.unite,
        help=t(
            "systemd unit; default: the unit whose WorkingDirectory is this"
            " checkout, else the only active one."
        ),
    )
    parser.add_argument(
        "--db",
        type=TYPES.base,
        help=t("Database; default: -d of the unit, else db_name."),
    )
    parser.add_argument(
        "--odoo-conf",
        help=t("Odoo configuration file; default: the one the unit reads."),
    )
    parser.add_argument(
        "--user",
        type=TYPES.utilisateur,
        help=t("Account of the instance; default: User= of the unit."),
    )
    parser.add_argument(
        "--days",
        type=_type_jours,
        default=JOURS_PAR_DEFAUT,
        help=t("Failed mails of the last DAYS days; default: {days}.").format(
            days=JOURS_PAR_DEFAUT
        ),
    )
    parser.add_argument(
        "--details",
        action="store_true",
        help=t("Show full recipient addresses and failure reasons."),
    )
    parser.add_argument(
        "--resend",
        nargs="+",
        metavar="MODE",
        help=t(
            "Mails to requeue: all, the N oldest, or ids (comma list);"
            " requires --yes without a terminal."
        ),
    )
    parser.add_argument(
        "--yes",
        action="store_true",
        help=t("Confirm --resend without asking."),
    )
    parser.add_argument(
        "--interval",
        type=_type_intervalle,
        default=0,
        metavar="SECONDS",
        help=t(
            "Send the chosen mails one by one, each in its own SMTP session,"
            " SECONDS apart; 0 (default) requeues them for the scheduled"
            " action. Setting mail.session.batch.size in Odoo is the native"
            " way to split the sending."
        ),
    )
    parser.add_argument(
        "--send-now",
        action="store_true",
        help=t(
            "After the requeue, send the chosen mails right away"
            " (process_email_queue) and report each one, instead of waiting"
            " for the scheduled action."
        ),
    )
    parser.add_argument(
        "--sent",
        type=_type_envoyes,
        metavar="N",
        help=t(
            "Also list the N latest sent mails, read-only; mails deleted"
            " once sent (auto_delete) do not appear."
        ),
    )
    parser.add_argument(
        "--all-databases",
        action="store_true",
        help=t(
            "Also count, read-only, the failed and queued mails of every"
            " database of the server that has a mail_mail table; no resend."
        ),
    )
    parser.add_argument(
        "--list",
        action="store_true",
        help=t("List only: no question, no resend."),
    )
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help=t("Show the selection and the exact commands; write nothing."),
    )
    parser.add_argument(
        "--json",
        action="store_true",
        help=t("Print the result as JSON (untranslated keys)."),
    )
    parser.add_argument(
        "--timeout",
        type=TYPES.secondes,
        default=DELAI_SHELL,
        help=t(
            "Maximum seconds for the Odoo shell; default: {seconds}."
            " Sending mails adds the interval and 60 s per mail."
        ).format(seconds=DELAI_SHELL),
    )
    parser.add_argument(
        "-v",
        "--verbose",
        action="store_true",
        help=t("Show each system command on stderr."),
    )
    return parser


def valider(parser, args):
    """Les contrôles d'après analyse, profil posé : `args.selection`
    reçoit la sélection lue de `--resend`, ou None. Un refus sort par
    `parser.error`, code 2."""
    args.selection = None
    if args.resend:
        try:
            args.selection = lire_selection(args.resend)
        except ValueError:
            parser.error(
                t("invalid --resend: {value}").format(value=" ".join(args.resend))
            )
    if args.list and args.resend:
        parser.error(t("--list cannot be combined with --resend."))
    if args.all_databases and args.resend:
        parser.error(
            t("--all-databases is read-only: it cannot be combined with --resend.")
        )
    # Une valeur du profil est déjà écartée par `--send-now`
    # (`profil.CONFLITS`) : un intervalle ici a été tapé avec lui.
    if args.send_now and args.interval:
        parser.error(
            t(
                "--send-now sends in one batch: it cannot be combined with"
                " --interval greater than 0."
            )
        )
    if args.send_now and (args.list or args.all_databases):
        parser.error(
            t("--send-now goes with a resend, not with --list or --all-databases.")
        )


def analyser(argv=None, lanceur=None):
    """`argv` analysé avec le profil de l'instance, puis validé. Sans
    `lanceur`, aucune unité n'est devinée pour trouver le profil : seuls
    `--service` et `--profile` le nomment."""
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


def avec_profil(sortie, args, code):
    """`sortie` (OrderedDict) complétée de la clé `"profile"`, présente
    seulement quand un profil est lu, puis de `"exit_code"`, en dernier."""
    application = getattr(args, "profil", None)
    cle = application.json() if application is not None else None
    if cle is not None:
        sortie["profile"] = cle
    sortie["exit_code"] = code
    return sortie


def echec_json(echec, details):
    """Un courriel en échec pour le JSON : adresses masquées sans
    `details`."""
    return collections.OrderedDict(
        (
            ("id", echec.id),
            (
                "date",
                datetime.datetime.fromtimestamp(echec.date)
                .astimezone()
                .isoformat(timespec="seconds"),
            ),
            ("subject", echec.sujet),
            (
                "recipients",
                echec.destinataires if details else masquer(echec.destinataires),
            ),
            ("cause", cause_montree(echec, details)),
            ("class", echec.classe.id if echec.classe else None),
            (
                "permanent",
                echec.classe.permanent if echec.classe else None,
            ),
            (
                "document",
                {"model": echec.modele, "res_id": echec.res_id}
                if echec.modele
                else None,
            ),
            (
                "suspicious_addresses",
                [s.json(details) for s in echec.suspectes],
            ),
        )
    )


def resume_json(args, etat, code):
    """La sortie `--json` : la liste, les serveurs, les envoyés
    (`--sent`), les bases (`--all-databases`), le renvoi, la clé
    `"profile"` quand un profil est lu, puis le code de sortie."""
    donnees = etat.donnees or {}
    resume = collections.OrderedDict(
        (
            ("database", etat.plan.base),
            ("days", args.days),
            ("failures", [echec_json(e, args.details) for e in etat.echecs]),
            ("counts", donnees.get("counts") or {}),
            ("batch_size", donnees.get("batch_size")),
            (
                "servers",
                [
                    mail_diagnostic.serveur_json(s, args.details)
                    for s in donnees.get("servers") or []
                ],
            ),
        )
    )
    if args.sent:
        resume["sent"] = envoyes_json(donnees.get("sent"), args.details)
    if args.all_databases:
        resume["databases"] = etat.bases
    resume["resend"] = etat.renvoi
    return avec_profil(resume, args, code)


def _simuler_sans_acces(plan, cible, rapport, sql):
    """Ce que ferait un compte qui peut lire la base : la requête psql
    (mot de passe masqué) et la commande du shell."""
    rapport.attn(
        t(
            "Reading the database requires sudo or the account {user}:"
            " planned commands only."
        ).format(user=plan.utilisateur)
    )
    argv = odoo_backup.argv_psql(cible, plan.base or "postgres", sql)
    rapport.sim(odoo_backup.decrire(argv, odoo_backup.variables_pg(cible, True)))
    if plan.base:
        rapport.sim(_shell_affiche(plan) + " <<'EOF' … EOF")


def menu_possible(args, systeme):
    """Vrai quand la sélection se fera au menu du terminal : ni
    `--resend`, ni liste seule (`--list`, `--all-databases`), ni JSON, et
    un terminal."""
    return not (
        args.selection
        or args.list
        or args.all_databases
        or args.json
        or not systeme.interactif
    )


def detecter(args, systeme, plan):
    """La détection de `service.detecter_instance`, à ceci près qu'avec
    `--all-databases` une base introuvable laisse `plan.base` à "" au lieu
    de refuser. Rend la configuration lue ; lève service.Refus."""
    application = getattr(args, "profil", None)
    props = service.detecter_unite(
        args.service,
        systeme,
        RACINE,
        plan,
        devinee=getattr(application, "unite_devinee", None),
    )
    service.detecter_compte_et_dossier(args.user, systeme, plan, props)
    config = service.detecter_config(args.odoo_conf, plan)
    try:
        service.detecter_base(args.db, plan, config)
    except service.Refus:
        if args.db or not args.all_databases:
            raise
        plan.base, plan.origine_base = "", ""
    return config


def preparer_shell(plan, systeme):
    """`plan.shell` (argv) et `plan.refus_shell` ("" ou la raison pour
    laquelle le renvoi est impossible) : le shell se construit à partir de
    l'ExecStart de l'unité — les options qu'elle passe à Odoo,
    `--addons-path` compris, sont celles du serveur — et son programme
    doit exister. Sans base, le shell n'a pas de cible."""
    plan.shell, plan.refus_shell = None, ""
    if not plan.base:
        plan.refus_shell = t("No database: give --db to resend.")
        return
    try:
        argv = commande_shell(plan)
        programme = service.programme_shell(plan)
    except service.Refus as err:
        plan.refus_shell = err.message(t)
        return
    if getattr(plan, "par_sudo", False) and not systeme.accessible(plan.wd):
        # Le shell part de ce dossier, dont le chemin est traversé par le
        # compte courant avant sudo : un dossier qu'il ne peut atteindre
        # ferait aussi prendre un programme présent pour absent.
        plan.refus_shell = t(
            "{path} cannot be reached by the current account: run as root"
            " (sudo) to resend."
        ).format(path=plan.wd)
        return
    if not systeme.existe(programme):
        plan.refus_shell = t("{path} is missing: the Odoo shell cannot be run.").format(
            path=programme
        )
        return
    plan.shell = argv


def lire_bases(cible, systeme, jours, courante):
    """`--all-databases` : pour chaque base du serveur où se connecter
    (`BASES_MAX` au plus), le compte des courriels en échec dans la
    fenêtre et en file, en lecture seule. Une base sans table `mail_mail`
    est omise ; une base illisible porte son erreur. Rend la liste des
    entrées (`name`, `failed`, `queued`, `current`, `error`). Lève
    odoo_backup.ErreurPg quand la liste des bases ne se lit pas."""
    donnees = odoo_backup.interroger(cible, systeme, "postgres", REQUETE_BASES)
    bases = [b for b in donnees.get("databases") or [] if b]
    entrees = []
    for base in bases[:BASES_MAX]:
        entree = collections.OrderedDict(
            (
                ("name", base),
                ("failed", None),
                ("queued", None),
                ("current", base == courante),
                ("error", ""),
            )
        )
        try:
            if not odoo_backup.interroger(cible, systeme, base, REQUETE_ODOO).get(
                "odoo"
            ):
                continue
            compte = odoo_backup.interroger(cible, systeme, base, requete_compte(jours))
            entree["failed"] = int(compte.get("failed") or 0)
            entree["queued"] = int(compte.get("queued") or 0)
        except odoo_backup.ErreurPg as err:
            entree["error"] = str(err)
        entrees.append(entree)
    return entrees, len(bases) > BASES_MAX


def afficher_bases(rapport, entrees, tronque, jours):
    rapport.texte("")
    rapport.texte(
        t(
            "Failed (last {days} day(s)) and queued mails per database, read-only:"
        ).format(days=jours)
    )
    if not entrees:
        rapport.texte("  " + t("none"))
    for entree in entrees:
        if entree["error"]:
            ligne = t("{database}: not read ({error})").format(
                database=entree["name"], error=entree["error"]
            )
        else:
            ligne = t("{database}: {failed} failed, {queued} queued").format(
                database=entree["name"],
                failed=entree["failed"],
                queued=entree["queued"],
            )
        if entree["current"]:
            ligne += " " + t("(this instance)")
        rapport.texte("  " + ligne)
    if tronque:
        rapport.attn(
            t("Only the first {count} databases are read.").format(count=BASES_MAX)
        )
    if any(e["failed"] for e in entrees if not e["current"]):
        rapport.texte("  " + t("Resend in one database at a time: --db DATABASE."))


def lister(args, systeme, rapport):
    """Détection et liste : (code, état). `état` porte `plan`, `echecs`,
    `donnees`, `bases`, `renvoi`, `trace` ; il vaut None quand rien n'a pu
    être lu."""
    plan = types.SimpleNamespace()
    try:
        config = detecter(args, systeme, plan)
    except service.Refus as err:
        rapport.erreur(err.message(t))
        return CODE_REFUS, None
    cible = preparer_lecture(plan, config, systeme)
    rapport.champ(t("Service"), plan.unite)
    rapport.champ(t("Account"), plan.utilisateur)
    application = getattr(args, "profil", None)
    if plan.base:
        origine_base = profil.origine_affichee(application, "db", plan.origine_base, t)
        rapport.champ(t("Database"), f"{plan.base} ({origine_base})")
    else:
        rapport.champ(t("Database"), t("none found: every database only"))
    if plan.par_sudo:
        rapport.champ(t("Through"), "sudo -n -u " + plan.utilisateur)
    if application is not None:
        profil.afficher(application, rapport, t)
    sql = requete_liste(args.days, args.details, args.sent or 0)
    # Le renvoi n'est offert que si le shell se lance : `--resend` refuse
    # avant toute lecture, le menu ne s'affiche pas.
    preparer_shell(plan, systeme)
    if args.selection and plan.shell is None:
        rapport.erreur(plan.refus_shell)
        return CODE_REFUS, None
    if menu_possible(args, systeme) and plan.shell is None:
        rapport.attn(t("No resend offered: {reason}").format(reason=plan.refus_shell))
    if not cible.interrogeable:
        if args.dry_run:
            _simuler_sans_acces(plan, cible, rapport, sql)
            return CODE_OK, None
        if cible.mot_de_passe_sudo:
            rapport.erreur(
                t(
                    "The configuration has a database password, which sudo"
                    " cannot pass without showing it: run as root (sudo) or"
                    " as {user}."
                ).format(user=plan.utilisateur)
            )
        else:
            rapport.erreur(
                t(
                    "Run as root (sudo) or as {user}; other accounts only"
                    " with --dry-run."
                ).format(user=plan.utilisateur)
            )
        return CODE_REFUS, None
    etat = types.SimpleNamespace(
        echecs=[], donnees={}, bases=None, renvoi=None, trace=None, plan=plan
    )
    if plan.base:
        try:
            etat.donnees = odoo_backup.interroger(cible, systeme, plan.base, sql)
        except odoo_backup.ErreurPg as err:
            rapport.erreur(
                t("Cannot read the failed mails of {database}: {error}").format(
                    database=plan.base, error=err
                )
            )
            return CODE_REFUS, None
        etat.echecs = [Echec(d) for d in etat.donnees.get("failures") or []]
        version = mail_diagnostic.version_majeure(etat.donnees.get("version"))
        if args.selection:
            nombre = len(choisir(etat.echecs, *args.selection)[0])
        elif menu_possible(args, systeme) and plan.shell is not None:
            nombre = None
        else:
            nombre = len(etat.echecs)
        afficher_liste(rapport, args, etat.echecs, etat.donnees, version, nombre)
        if args.sent:
            afficher_envoyes(rapport, etat.donnees.get("sent"), args.details, args.sent)
    code = CODE_RESTE if etat.echecs else CODE_OK
    if args.all_databases:
        try:
            entrees, tronque = lire_bases(cible, systeme, args.days, plan.base)
        except odoo_backup.ErreurPg as err:
            rapport.erreur(t("Cannot list the databases: {error}").format(error=err))
            return CODE_REFUS, etat
        etat.bases = entrees
        afficher_bases(rapport, entrees, tronque, args.days)
        if any(e["failed"] for e in entrees):
            code = CODE_RESTE
    return code, etat


def selection_voulue(args, systeme, rapport, etat):
    """La sélection à renvoyer, (mode, valeur), ou None : `--resend`
    confirmé par `--yes` ou au terminal, sinon le menu au terminal quand
    le shell se lance. Hors terminal, sans `--yes`, rien n'est renvoyé et
    le rapport le dit. Après un choix au menu, l'avertissement de lot suit
    le nombre choisi."""
    echecs = etat.echecs
    if args.selection:
        if args.yes:
            return args.selection
        if not systeme.interactif or args.json:
            rapport.attn(t("Nothing resent: re-run with --yes to confirm --resend."))
            return None
        ids, _absents = choisir(echecs, *args.selection)
        if demander_oui(
            systeme, t("Resend {count} mail(s)? [y/N] ").format(count=len(ids))
        ):
            return args.selection
    elif menu_possible(args, systeme) and etat.plan.shell is not None:
        selection = menu(systeme, echecs, args.details)
        if selection is not None:
            if not args.interval:
                avertir_lot(
                    rapport,
                    len(choisir(echecs, *selection)[0]),
                    etat.donnees.get("batch_size"),
                )
            return selection
    else:
        return None
    rapport.texte(t("No mail resent."))
    return None


def _renvoi(args, ids, absents, bilan=None, simulation=False, trace=None):
    bilan = bilan or {}
    return collections.OrderedDict(
        (
            ("requested", ids),
            ("requeued", bilan.get("requeued") or []),
            ("skipped", bilan.get("skipped") or []),
            ("not_listed", absents),
            ("method", bilan.get("method")),
            ("interval", args.interval or 0),
            ("send_now", bool(args.send_now)),
            ("outcomes", bilan.get("outcomes") or {}),
            ("dry_run", simulation),
            ("trace", trace),
        )
    )


def executer(args, systeme, rapport):
    """Liste, sélection, renvoi, trace : (code de sortie, état ou None)."""
    code, etat = lister(args, systeme, rapport)
    if etat is None or not etat.echecs or code == CODE_REFUS:
        return code, etat
    selection = selection_voulue(args, systeme, rapport, etat)
    if selection is None:
        return CODE_RESTE, etat
    ids, absents = choisir(etat.echecs, *selection)
    if absents:
        rapport.attn(
            t("Not in the list, not resent: {ids}").format(ids=_liste_ids(absents))
        )
    if not ids:
        rapport.texte(t("No mail resent."))
        return CODE_RESTE, etat
    if args.dry_run:
        simuler(etat.plan, rapport, args, ids)
        etat.renvoi = _renvoi(args, ids, absents, simulation=True)
        return CODE_RESTE, etat
    rapport.texte("")
    if args.interval:
        annonce = t(
            "Send {count} mail(s) one by one through the Odoo shell, {seconds} s apart…"
        ).format(count=len(ids), seconds=args.interval)
    elif args.send_now:
        annonce = t("Requeue and send {count} mail(s) through the Odoo shell…").format(
            count=len(ids)
        )
    else:
        annonce = t("Requeue {count} mail(s) through the Odoo shell…").format(
            count=len(ids)
        )
    rapport.texte(annonce)
    code, bilan = renvoyer(etat.plan, systeme, rapport, args, ids)
    if code == CODE_OK and absents:
        code = CODE_RESTE
    lieu = tracer(etat.plan, systeme, rapport, args, ids, code, bilan)
    if bilan is not None:
        etat.renvoi = _renvoi(args, ids, absents, bilan, trace=lieu)
    return code, etat


def demander_oui(systeme, question):
    """True sur y/yes/o/oui ; non sur tout le reste, fin de l'entrée et
    Ctrl-C compris."""
    try:
        reponse = systeme.demander(question).strip().lower()
    except (EOFError, KeyboardInterrupt):
        return False
    return reponse in ("y", "yes", "o", "oui")


def main(argv=None, systeme=None, rapport=None, flux=None):
    args = analyser(argv, lanceur=systeme.lanceur if systeme else systemd.lancer)
    flux = flux or sys.stdout
    systeme = systeme or Systeme(verbeux=args.verbose)
    if rapport is None:
        rapport = report.Rapport(flux=io.StringIO() if args.json else flux)
    if args.json:
        # En JSON, le rapport texte est jeté : les avertissements du
        # profil vont sur stderr, le profil lui-même dans la clé "profile".
        sur_stderr = report.Rapport(flux=sys.stderr)
        for ligne in args.profil.avertissements(t):
            sur_stderr.attn(ligne)
    try:
        code, etat = executer(args, systeme, rapport)
    except KeyboardInterrupt:
        rapport.erreur(t("Interrupted."))
        return CODE_INTERROMPU
    except Exception as err:
        # Python sortirait en 1, « échecs non renvoyés » : une erreur
        # imprévue est un refus, code 2.
        rapport.erreur(t("Unexpected error: {error}").format(error=err))
        if args.json:
            print(json.dumps({"exit_code": CODE_REFUS}), file=flux)
        return CODE_REFUS
    if args.json:
        if etat is None:
            sortie = avec_profil(collections.OrderedDict(), args, code)
            print(json.dumps(sortie, ensure_ascii=False), file=flux)
        else:
            print(
                json.dumps(
                    resume_json(args, etat, code),
                    ensure_ascii=False,
                    indent=2,
                ),
                file=flux,
            )
    return code


if __name__ == "__main__":
    sys.exit(main())
