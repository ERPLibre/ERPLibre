#!/usr/bin/env python3
# © 2026 TechnoLibre (http://www.technolibre.ca)
# License AGPL-3.0 or later (http://www.gnu.org/licenses/agpl)
"""Les tests uiautomator de l'application mobile, vus du TODO : leur
lanceur, leur ligne de commande et leur fichier de configuration.

Le lanceur, `test-uiautomator/run.py`, vit dans le dépôt de l'application
(APP_MOBILE sous la racine) et pilote le téléphone par adb depuis le PC :

    python3 run.py [scénario ...] [--serial S] [--list]

Sans nom de scénario, il les lance tous sauf les semi-automatiques
(SEMI_AUTO), qui ne partent que nommés. Il sort en 0 quand rien n'a
échoué, en 1 quand une vérification a échoué, en 2 quand il n'a pas pu
démarrer. Sa configuration est un fichier
`CLÉ=VALEUR`, `private/mobile/uiautomator.env` à la racine du dépôt ou
celui que nomme UIA_CONFIG ; une variable d'environnement UIA_* l'emporte
sur la même clé du fichier. Ce module en lit et en écrit les mêmes règles.

Le module ne contient aucune phrase affichée ni aucune invite : le menu
(mobile_menu) traduit et affiche.
"""

import contextlib
import os
import tempfile
from pathlib import Path

from script.todo import mobile_adb

#: Le dépôt de l'application mobile, relatif à la racine du dépôt.
APP_MOBILE = Path("mobile") / "erplibre_home_mobile"

#: Le lanceur des tests, relatif au dépôt de l'application.
RUN_PY = Path("test-uiautomator") / "run.py"

#: Le scénario en lecture seule ; ceux qui créent des notes sur le
#: téléphone et les synchronisent vers le serveur de synchro ; celui des
#: notifications du clavardage, qui poste sur le serveur du clavardage ;
#: celui du banc d'essai, qui ajoute une application sur le téléphone ;
#: celui des écrans NFC, qui crée un modèle de carte puis le supprime ;
#: ceux de la carte NFC, qui réécrivent une carte physique tenue par une
#: personne : l'un crée une note qu'il supprime, l'autre y écrit un réseau
#: Wi-Fi et en fait un QR code ; celui du générateur QR, qui ajoute des
#: lignes à l'historique NFC ; celui du partage d'une note, qui crée une
#: note puis la supprime ; celui des écrans Cartes, qui change la source
#: active (remise à la fin), télécharge une zone hors ligne qu'il
#: supprime et enregistre deux traces dans des notes qu'il supprime.
LECTURE_SEULE = "migration_history"
CREE_ET_SYNCHRONISE = "create_and_sync"
ETOILES = "sync_stars"
CLAVARDAGE = "chat_push"
BANC = "bench_setup"
NFC_UI = "nfc_ui"
NFC_CARD = "nfc_card"
NFC_LECTURE = "nfc_read_actions"
QR = "qr_generate"
PARTAGE_NOTE = "note_share"
CARTES = "maps"
ECRIVENT = (
    CREE_ET_SYNCHRONISE,
    ETOILES,
    CLAVARDAGE,
    BANC,
    NFC_UI,
    NFC_CARD,
    NFC_LECTURE,
    QR,
    PARTAGE_NOTE,
    CARTES,
)

#: Les scénarios semi-automatiques : une personne agit pendant le run.
#: run.py ne les lance que nommés, jamais dans un run sans nom de
#: scénario ; writers([]) les exclut de même.
SEMI_AUTO = (NFC_CARD, NFC_LECTURE)

#: Ce qu'écrit chaque scénario de ECRIVENT, clé du menu : "sync" des
#: notes synchronisées vers le serveur de synchro, "chat" des messages
#: postés sur le serveur du clavardage, "phone" ce qui est ajouté ou
#: changé sur le téléphone (une application, un modèle, une note, une
#: ligne d'historique, une zone hors ligne), "card" une carte NFC
#: physique réécrite.
ECRIT = {
    CREE_ET_SYNCHRONISE: "sync",
    ETOILES: "sync",
    CLAVARDAGE: "chat",
    BANC: "phone",
    NFC_UI: "phone",
    NFC_CARD: "card",
    NFC_LECTURE: "card",
    QR: "phone",
    PARTAGE_NOTE: "phone",
    CARTES: "phone",
}

SERVEUR = "UIA_SYNC_SERVER"
PROJET = "UIA_SYNC_PROJECT"
SERIE = "UIA_SERIAL"

SERVEUR_CLAVARDAGE = "UIA_CHAT_SERVER"
CANAL = "UIA_CHAT_CHANNEL"
SOI = "UIA_SELF_LOGIN"
PAIR = "UIA_PEER_LOGIN"
LIEN_NTFY = "UIA_NTFY_LINK"
BANC_ACTIF = "UIA_BENCH_SETUP"

#: L'interrupteur des scénarios de SEMI_AUTO, lu comme les autres
#: (ALLUME) : allumé, le scénario réécrit la carte qu'une personne lui
#: présente ; éteint, il ignore chacune de ses vérifications sans toucher
#: au téléphone.
CARTE_NFC_ACTIVE = "UIA_NFC_CARD"

#: Les secondes qu'un scénario de SEMI_AUTO attend le geste de la
#: personne à chaque étape : le CARD_TIMEOUT de nfc_card, que
#: nfc_read_actions reprend.
DELAI_CARTE = 60

#: Les clés de chat_push et de bench_setup, dans l'ordre où le menu les
#: demande ; leur sens est celui de uia/config.py de l'application.
CLES_CLAVARDAGE = (
    SERVEUR_CLAVARDAGE,
    "UIA_CHAT_DB",
    "UIA_CHAT_LABEL",
    CANAL,
    SOI,
    "UIA_SELF_PASSWORD",
    PAIR,
    "UIA_PEER_PASSWORD",
    LIEN_NTFY,
    "UIA_CHAT_WAIT_HOURLY",
    BANC_ACTIF,
    "UIA_ALLOW_HTTP",
)

#: Les clés sans lesquelles chat_push ignore chacune de ses vérifications,
#: dans l'ordre où l'application les nomme (CHAT_REQUIRED).
CLAVARDAGE_REQUIS = (
    SERVEUR_CLAVARDAGE,
    "UIA_CHAT_DB",
    SOI,
    "UIA_SELF_PASSWORD",
    PAIR,
    "UIA_PEER_PASSWORD",
)

#: Les clés sans lesquelles application_du_banc, la première
#: vérification de bench_setup, n'ajoute pas l'application : il lit
#: UIA_CHAT_SERVER lui-même, sans le repli sur UIA_SYNC_SERVER. Les
#: vérifications qui le suivent lisent chat_config, repli compris
#: (bench_fallback).
BANC_REQUIS = (SERVEUR_CLAVARDAGE, SOI)

#: Les clés dont la valeur est un secret, masquée par MASQUE partout où
#: elle serait montrée : les SECRET_KEYS de l'application.
SECRETS = ("UIA_SELF_PASSWORD", "UIA_PEER_PASSWORD", LIEN_NTFY)
MASQUE = "***"

#: Les clés lues comme un interrupteur. ALLUME : les valeurs que
#: l'application lit comme allumé ; elle lit toute autre valeur comme
#: éteint. Le menu n'accepte qu'une valeur d'ALLUME ou d'ETEINT, pour
#: qu'une faute de frappe ne passe pas en silence pour éteint.
DRAPEAUX = ("UIA_CHAT_WAIT_HOURLY", BANC_ACTIF, "UIA_ALLOW_HTTP", CARTE_NFC_ACTIVE)
ALLUME = ("1", "true", "yes", "oui")
ETEINT = ("", "0", "false", "no", "non")

#: Le début du lien que bench_setup colle dans les options de l'application :
#: son LINK_PREFIX, hors duquel il refuse le lien.
PREFIXE_NTFY = "erplibre-ntfy:setup?"

#: La langue de tout ce que run.py affiche, son UIA_LANG : une de
#: LANGUES, "fr" par défaut comme dans uia/lang.py de l'application.
#: Le TODO la passe dans l'environnement de chaque lancement (lang_env),
#: où elle l'emporte sur la même clé du fichier.
LANGUE = "UIA_LANG"
LANGUES = ("fr", "en")

#: Le code de sortie de run.py -> sa signification, clé du menu.
CODES = {0: "ok", 1: "failed", 2: "not_started"}


def app_dir(racine):
    """Le dépôt de l'application mobile sous `racine`."""
    return Path(racine) / APP_MOBILE


def run_py(racine):
    """Le chemin de run.py, ou None quand le dépôt de l'application ne le
    porte pas (absent, ou sur une branche qui ne l'a pas)."""
    chemin = app_dir(racine) / RUN_PY
    return chemin if chemin.is_file() else None


def config_path(racine, environ=None):
    """Le fichier de configuration que run.py lira : UIA_CONFIG s'il est
    posé, sinon `<racine>/private/mobile/uiautomator.env`.

    run.py part du dépôt de l'application (le menu y fait `cd`) et lit un
    UIA_CONFIG relatif depuis ce dossier : le même chemin relatif est donc
    résolu ici contre app_dir(racine), et non contre le dossier courant du
    TODO, pour que les deux lisent le même fichier."""
    env = os.environ if environ is None else environ
    if env.get("UIA_CONFIG"):
        chemin = Path(env["UIA_CONFIG"])
        return chemin if chemin.is_absolute() else app_dir(racine) / chemin
    return Path(racine) / "private" / "mobile" / "uiautomator.env"


def _sans_export(ligne):
    """La ligne nettoyée, préfixe `export ` retiré ; "" pour une ligne vide
    ou un commentaire, que run.py saute."""
    ligne = ligne.strip()
    if not ligne or ligne.startswith("#"):
        return ""
    if ligne.startswith("export "):
        ligne = ligne[len("export ") :].lstrip()
    return ligne


def _cle_valeur(ligne):
    """(clé, valeur) d'une ligne `CLÉ=VALEUR`, ou None pour une ligne vide,
    un commentaire ou une ligne sans `=`. Préfixe `export ` accepté, une
    paire de guillemets identiques autour de la valeur retirée : la lecture
    de run.py. Une ligne sans `=`, que run.py refuse, est ignorée ici ;
    lines_without_equals la signale."""
    ligne = _sans_export(ligne)
    if "=" not in ligne:
        return None
    cle, valeur = ligne.split("=", 1)
    cle, valeur = cle.strip(), valeur.strip()
    if len(valeur) >= 2 and valeur[0] == valeur[-1] and valeur[0] in "\"'":
        valeur = valeur[1:-1]
    return cle, valeur


def read_file(chemin):
    """Les valeurs du fichier, {} s'il n'existe pas."""
    chemin = Path(chemin)
    if not chemin.is_file():
        return {}
    valeurs = {}
    for ligne in chemin.read_text(encoding="utf-8").splitlines():
        paire = _cle_valeur(ligne)
        if paire:
            valeurs[paire[0]] = paire[1]
    return valeurs


def lines_without_equals(chemin):
    """Les numéros (à partir de 1) des lignes du fichier qui ne sont ni
    vides, ni un commentaire, ni `CLÉ=VALEUR` : run.py refuse un fichier
    qui en porte une. [] quand le fichier n'existe pas."""
    chemin = Path(chemin)
    if not chemin.is_file():
        return []
    return [
        numero
        for numero, ligne in enumerate(
            chemin.read_text(encoding="utf-8").splitlines(), start=1
        )
        if _sans_export(ligne) and "=" not in _sans_export(ligne)
    ]


def effective(fichier, environ=None):
    """Les valeurs que run.py verra : celles du fichier, puis chaque UIA_*
    non vide de l'environnement par-dessus (UIA_CONFIG excepté)."""
    env = os.environ if environ is None else environ
    valeurs = dict(fichier)
    for cle, valeur in env.items():
        if cle.startswith("UIA_") and cle != "UIA_CONFIG" and valeur != "":
            valeurs[cle] = valeur
    return valeurs


def write_file(racine, chemin, valeurs):
    """Pose `valeurs` dans le fichier `chemin`, en gardant ses autres
    lignes — clés, commentaires — à leur place ; une clé absente s'ajoute
    à la fin. Le fichier est écrit en 0600 : il nomme un serveur, et
    peut porter les mots de passe et le lien ntfy de SECRETS.

    L'écriture passe par un fichier temporaire du même dossier, créé en
    0600, qui remplace l'ancien par os.replace : une interruption laisse
    l'ancien fichier entier, jamais un fichier à moitié écrit.

    Sous `<racine>/private/mobile`, le dossier est créé ou remis en 0700
    par mobile_adb.private_dir ; ailleurs (UIA_CONFIG), seul un dossier
    manquant est créé, en 0700, et un dossier existant garde ses droits.
    ValueError, sans rien écrire : une valeur porte une fin de ligne, ou
    le fichier porte une ligne sans `=` (lines_without_equals)."""
    chemin = Path(chemin)
    for cle, valeur in valeurs.items():
        if "\n" in valeur or "\r" in valeur:
            raise ValueError(cle)
    if lines_without_equals(chemin):
        raise ValueError(str(chemin))
    prive = Path(racine) / "private" / "mobile"
    if chemin.parent.resolve() == prive.resolve():
        mobile_adb.private_dir(racine)
    else:
        chemin.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    lignes = []
    if chemin.is_file():
        lignes = chemin.read_text(encoding="utf-8").splitlines()
    restantes = dict(valeurs)
    for i, ligne in enumerate(lignes):
        paire = _cle_valeur(ligne)
        if paire and paire[0] in restantes:
            lignes[i] = f"{paire[0]}={restantes.pop(paire[0])}"
    lignes += [f"{cle}={valeur}" for cle, valeur in restantes.items()]
    # mkstemp crée le fichier en 0600, exclusif à ce processus.
    fd, temporaire = tempfile.mkstemp(
        dir=chemin.parent, prefix=f".{chemin.name}.", suffix=".tmp"
    )
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            f.write("\n".join(lignes) + "\n")
            f.flush()
            os.fsync(f.fileno())
        os.replace(temporaire, chemin)
    except BaseException:
        with contextlib.suppress(FileNotFoundError):
            os.unlink(temporaire)
        raise


def argv(python, run, scenarios=(), serial=None, lister=False):
    """L'argv de run.py : `python run [scénario ...] [--serial S]`, ou
    `python run --list`. Sans scénario, run.py les lance tous, SEMI_AUTO
    excepté."""
    if lister:
        return [str(python), str(run), "--list"]
    commande = [str(python), str(run), *scenarios]
    if serial:
        commande += ["--serial", serial]
    return commande


def writers(scenarios):
    """Les scénarios de `scenarios` qui écrivent, sur un serveur, sur le
    téléphone ou sur une carte, dans l'ordre de ECRIVENT ; la liste vide
    les lance tous sauf SEMI_AUTO, comme run.py, donc rend ECRIVENT sans
    eux."""
    if not scenarios:
        return [s for s in ECRIVENT if s not in SEMI_AUTO]
    return [s for s in ECRIVENT if s in scenarios]


def writes(scenarios):
    """Vrai quand l'un des `scenarios` écrit (writers)."""
    return bool(writers(scenarios))


def semi_auto_env(allumer):
    """Les variables ajoutées à l'environnement de run.py pour un scénario
    de SEMI_AUTO : PYTHONUNBUFFERED, pour que chaque invite s'affiche dès
    qu'elle est écrite, et, quand `allumer`, CARTE_NFC_ACTIVE=1. Une
    variable UIA_* l'emporte sur le fichier de configuration : elle allume
    le scénario pour ce seul lancement, sans réécrire le fichier."""
    env = {"PYTHONUNBUFFERED": "1"}
    if allumer:
        env[CARTE_NFC_ACTIVE] = "1"
    return env


def lang_env(langue):
    """La variable ajoutée à l'environnement de chaque run.py :
    {LANGUE: langue}, "fr" pour une langue hors de LANGUES, pour que
    run.py parle la langue du TODO plutôt que celle de son fichier."""
    return {LANGUE: langue if langue in LANGUES else "fr"}


def shown(cle, valeur):
    """La valeur telle qu'elle s'affiche : MASQUE pour un secret non vide,
    la valeur elle-même sinon."""
    return MASQUE if cle in SECRETS and valeur else valeur


def is_on(valeur):
    """Vrai quand l'application lit la valeur comme allumée (ALLUME)."""
    return (valeur or "").strip().lower() in ALLUME


def invalid(cle, valeur):
    """None quand le menu accepte `valeur` pour `cle`, sinon la raison du
    refus : "url" pour un serveur qui n'est pas une URL http(s), "integer"
    pour un canal qui n'est pas un id entier positif (chat_config le
    refuse), "flag" pour un interrupteur dont la valeur n'est ni dans
    ALLUME ni dans ETEINT, "ntfy" pour un lien qui ne commence pas par
    PREFIXE_NTFY (bench_setup le refuse). Une valeur vide est toujours
    acceptée."""
    if not valeur:
        return None
    if cle in (SERVEUR, SERVEUR_CLAVARDAGE):
        return None if valeur.startswith(("http://", "https://")) else "url"
    if cle == CANAL:
        return None if valeur.isdigit() and int(valeur) > 0 else "integer"
    if cle in DRAPEAUX:
        return None if valeur.strip().lower() in ALLUME + ETEINT else "flag"
    if cle == LIEN_NTFY:
        return None if valeur.startswith(PREFIXE_NTFY) else "ntfy"
    return None


def chat_server(config):
    """Le serveur du clavardage : UIA_CHAT_SERVER, sinon UIA_SYNC_SERVER,
    le repli de chat_config dans l'application."""
    return config.get(SERVEUR_CLAVARDAGE) or config.get(SERVEUR, "")


def chat_missing(config):
    """Les clés de CLAVARDAGE_REQUIS restées vides, repli du serveur
    compris : chat_push ignore alors chacune de ses vérifications."""
    valeurs = dict(config, **{SERVEUR_CLAVARDAGE: chat_server(config)})
    return tuple(c for c in CLAVARDAGE_REQUIS if not valeurs.get(c))


def bench_missing(config):
    """Les clés de BANC_REQUIS restées vides, sans repli du serveur :
    application_du_banc n'ajoute alors pas l'application."""
    return tuple(c for c in BANC_REQUIS if not config.get(c))


def bench_fallback(config):
    """Le serveur où bench_setup écrit quand application_du_banc est
    ignorée faute de UIA_CHAT_SERVER seul : UIA_SYNC_SERVER, que
    option_http, serveur_joignable et lien_ntfy lisent par chat_config.
    Un SKIP ne les arrête pas : sur un téléphone qui a déjà l'application
    de ce serveur pour UIA_SELF_LOGIN, ils cochent l'option http et
    collent le lien ntfy sur son compte. Chaîne vide quand
    UIA_CHAT_SERVER est réglé ou qu'il n'y a pas de repli, et sans
    UIA_SELF_LOGIN : aucune ligne d'application ne répond alors à leur
    sonde, qui échoue avant d'écrire."""
    if config.get(SERVEUR_CLAVARDAGE) or not config.get(SOI):
        return ""
    return chat_server(config).strip()


def http_option(config):
    """Vrai quand bench_setup peut cocher l'option globale « Autoriser
    http » : le serveur de chat_config (UIA_CHAT_SERVER, sinon
    UIA_SYNC_SERVER, sans espaces autour) en http:// et UIA_ALLOW_HTTP
    allumé, comme le lit option_http."""
    serveur = chat_server(config).strip()
    return serveur.lower().startswith("http://") and is_on(config.get("UIA_ALLOW_HTTP"))


def meaning(code):
    """La clé de CODES pour le code de sortie de run.py, "other" pour un
    code que run.py ne rend pas (interruption, interpréteur absent)."""
    return CODES.get(code, "other")
