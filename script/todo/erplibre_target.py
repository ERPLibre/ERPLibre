#!/usr/bin/env python3
# © 2026 TechnoLibre (http://www.technolibre.ca)
# License AGPL-3.0 or later (http://www.gnu.org/licenses/agpl)
"""Où poser un ERPLibre, et ce qui l'en empêche.

Le module DÉCIDE et FABRIQUE : il rend un verdict sur un chemin et le bloc
shell qui poserait l'installation. Il n'exécute rien et n'ouvre aucune
socket — c'est le menu `Exécution › Déployer › ERPLibre`
(`erplibre_target_menu.py`) qui lance, après avoir montré la commande.

Il ne dépend ni du CLI ni du paquet assistant : la pose d'un ERPLibre n'a
rien d'une IA, et le transfert de la configuration IA
(`assistant/transfert.py`) l'importe, jamais l'inverse.

**Une installation déjà là n'est jamais écrasée.** Le chemin est sondé AVANT
toute écriture, et ce qui n'a pas été lu compte pour OCCUPÉ : une sonde muette
ne prouve pas qu'un chemin est libre, et se tromper dans ce sens détruit le
travail de quelqu'un. Un répertoire non vide suffit à refuser, même sans
marqueur : ce qui s'y trouve appartient à quelqu'un, ERPLibre ou non. Un
répertoire que `ls` ne peut pas lister compte pour non vide.

**Un seul marqueur ne suffit pas.** Un arbre poussé par rsync n'a pas de
`.git` — l'exclusion est dans le Makefile —, une installation interrompue n'a
pas encore ses fichiers de version, qui s'écrivent en dernier, et un clone
frais n'a que son dépôt. `MARQUEURS` en lit six, et un seul trouvé nomme
l'occupant.

**La même sonde juge une installation à qui écrire.** Le transfert de la
configuration IA vise au contraire un ERPLibre DÉJÀ là, et la sonde y lit en
plus l'environnement Python et l'écrivain de configuration : un marqueur
seul ne dit pas qu'une installation sait recevoir quoi que ce soit.

**Un alias peut revenir ici.** Une entrée de `~/.ssh/config` qui mène à
cette machine et à ce checkout fait de « l'autre installation » celle d'où
part la configuration, et le transfert la fusionnerait en elle-même. La
sonde imprime donc aussi une identité — machine, démarrage en cours,
périphérique et inode du chemin — que `meme_identite` compare à celle d'ici.
Une pièce manquante d'un côté ou de l'autre ne prouve rien et ne refuse rien.

**Les poses ne posent pas la même chose.** Le clone donne à la cible son
propre dépôt, à la branche demandée ; la copie lui donne l'arbre d'ici. Le
clone seul s'arrête au dépôt, sans aucun `make` : l'installation reste à
lancer là-bas, à la main ou plus tard. La copie EMPORTE `.git`,
contrairement à `make ssh_push` : l'installation lance
`update_manifest_local_dev.sh`, qui sert le dépôt local par `git daemon` et
résout sa révision par `git symbolic-ref`. Un arbre sans dépôt s'y arrête sur
« impossible de déterminer une branche pour repo init ». Elle exige donc un
`.git` RÉPERTOIRE (`depot_copiable`) : celui d'un worktree lié est un
fichier qui désigne un dépôt d'ici. Ce qu'elle laisse est dans `EXCLUS`,
ancré à la racine de l'arbre — mais `.git` porte tout son historique, et ce
qui a été commité sous `private/` part avec lui (`prive_en_historique`).

**Une pose ratée se reprend.** L'installation lance sudo, et peut échouer
après que l'arbre est posé ; une copie peut se couper en route. Le témoin
`TEMOIN_POSE`, écrit avant la copie ou dès le clone fini et retiré par le
dernier `make`, distingue cet arbre de l'installation d'un autre : la sonde
l'annonce avec sa méthode, et le menu propose de reprendre au lieu de
refuser le chemin pour toujours (`bloc_reprise`). La reprise rejoue chez la
cible sa propre garde : sans témoin, elle n'écrit rien.

**Un bloc distant passe par `sh -c`.** sshd le ferait lire par
l'interpréteur de connexion du compte, qui n'est pas toujours un shell
POSIX (`commande_sh`).

**Les blocs n'ont pas de phrase à eux.** Ce que la garde imprime avant de
renoncer arrive par argument (`avis_garde`), traduit par le menu ; les
constantes `GARDE` et `GARDE_REPRISE` en sont la clé et la valeur par défaut.

Rien ici n'entre dans une invite : les chemins et les alias désignent des
machines qui ne s'annoncent nulle part ailleurs. `lieu` est ce qu'une cible
affiche à l'écran, et rien d'elle ne sort de l'écran.
"""

from __future__ import annotations

import fnmatch
import os
import re
import shlex
from dataclasses import dataclass

# Les verdicts d'un chemin. MUET se traite comme occupé par l'appelant.
LIBRE = "libre"
ERPLIBRE = "erplibre"
OCCUPE = "occupe"
MUET = "muet"

# Les verdicts d'une installation à qui écrire, rendus par
# `lire_installation`. MUET y garde son sens : rien n'a été lu.
PRETE = "prete"
INCOMPLETE = "incomplete"
TROP_ANCIENNE = "trop_ancienne"
ABSENTE = "absente"

# Le jeton qui prouve que la sonde elle-même a tourné. Sans lui, un lien
# mort, une clé refusée et un hôte injoignable rendent tous une sortie vide,
# qui se lirait comme un chemin libre — c'est-à-dire comme l'autorisation
# d'écraser.
JETON = "EL_SONDE_OK"

# Ce que la sonde imprime devant le nom d'un marqueur trouvé.
MARQUE = "EL_MARQUEUR"

# Ce que la sonde imprime quand le répertoire porte quelque chose qu'aucun
# marqueur ne nomme.
PLEIN = "EL_PLEIN"

# Ce que la sonde imprime quand l'environnement Python d'ERPLibre est là et
# exécutable : c'est lui qui écrit la configuration chez la cible.
VENV = "EL_VENV"
VENV_PYTHON = ".venv.erplibre/bin/python"

# Ce que la sonde imprime quand le module de configuration de la cible porte
# l'écrivain `set_config_value`, absent des versions antérieures à 1.8.0.
ECRIVAIN = "EL_ECRIVAIN"
ECRIVAIN_FICHIER = "script/config/config_file.py"
ECRIVAIN_MOTIF = "def set_config_value"

# Ce que la sonde imprime devant chaque pièce de l'identité de ce qu'elle a
# lu : la machine, le démarrage en cours, puis le périphérique et l'inode du
# chemin. `identite` les relit, `identite_locale` les calcule ici.
IDENTITE = {
    "machine": "EL_MACHINE",
    "amorce": "EL_AMORCE",
    "inode": "EL_INODE",
}
MACHINE_ID = ("/etc/machine-id", "/var/lib/dbus/machine-id")
BOOT_ID = "/proc/sys/kernel/random/boot_id"

# Ce qui prouve qu'un ERPLibre occupe déjà un chemin. Six marqueurs parce
# qu'aucun n'est présent dans tous les cas : un arbre poussé par rsync n'a pas
# de dépôt, un clone frais n'a pas les fichiers de version — ils se génèrent à
# l'installation et ne suivent pas le dépôt —, et une pose interrompue n'a ni
# `.repo` ni état.
MARQUEURS = (
    ".git",
    ".repo",
    ".erplibre-version",
    ".odoo-version",
    ".erplibre-state.json",
    "script/todo/todo.py",
)

# Ce que la garde imprime avant de renoncer, suivi du chemin : la clé de
# traduction que le menu passe traduite aux blocs, et leur texte par défaut.
# C'est celle que le dépôt emploie déjà quand un checkout est trouvé en place.
GARDE = "Existing checkout kept, not updated:"

BRANCHE_DEFAUT = "master"

# Le chemin proposé quand l'utilisateur n'en donne pas. Il vit sous le compte
# de la cible, jamais sous un chemin absolu qui porterait un nom de compte.
CHEMIN_DEFAUT = "~/erplibre"

# Ce que la copie laisse derrière elle, en motifs de `--exclude` de rsync.
# Un motif qui s'ouvre sur « / » est ANCRÉ à la racine du transfert : sans
# ancre, rsync l'applique à toute profondeur, et « addons/ » emporterait
# aussi `script/addons/`, que le dépôt suit et que le Makefile appelle.
# Seuls les caches de Python et les journaux restent sans ancre : ils sont
# partout.
#
# Les environnements virtuels et les sources d'Odoo se reconstruisent à
# l'installation et pèsent des gigaoctets. `private/` porte le coffre et les
# identifiants ; `image_db/` des sauvegardes de bases, qui peuvent être celles
# d'un client ; `tasks/` les notes non versionnées ; `.repo/` les objets de
# Google Repo, que l'installation de la cible refait. `config.conf` et
# `.erplibre-state.json` décrivent CETTE machine — ses chemins, ses mots de
# passe, ce qui y est installé — et la cible les écrit en s'installant.
# `docker-compose.override.yml`, les journaux `*.log`, les captures
# (`screenshots/`, `screencasts/`), les produits de build (`artifacts/`) et
# `.erplibre-mise-refus` sont propres à cette machine, ignorés par git, et un
# journal ou une surcharge de compose peut porter un secret. Aucun fichier
# suivi n'a l'extension `.log`, d'où `*.log` sans ancre : un journal se
# trouve à toute profondeur.
# `.git`, lui, PART — voir l'en-tête du module.
EXCLUS = (
    "/.venv*",
    "/addons/",
    "/odoo[0-9]*/",
    "/private/",
    "/image_db/",
    "/tasks/",
    "/.repo/",
    "/node_modules/",
    "/cache/",
    "/.aider*",
    "/.claude/settings.local.json",
    "/.erplibre.error.txt",
    "/config.conf",
    "/.erplibre-state.json",
    "/docker-compose.override.yml",
    "/screenshots/",
    "/screencasts/",
    "/artifacts/",
    "/.erplibre-mise-refus",
    "__pycache__/",
    "*.pyc",
    "*.log",
)

# La liste des checkouts de Google Repo, un chemin relatif par ligne. Leur
# `.git` est un lien vers `.repo/`, qui ne part pas : copiés, ils
# arriveraient avec un dépôt mort que `repo sync` refuserait ensuite de
# remplacer. `exclusions` les ajoute donc à `EXCLUS`.
LISTE_REPO = ".repo/project.list"

# Le témoin d'une pose dont l'installation n'a pas fini, posé dans le `.git`
# de la cible — invisible à `git status` — avant la copie ou dès le clone
# fini, et retiré par le dernier `make` réussi. Il porte la méthode de la
# pose, `COPIE` ou `CLONE`. La sonde l'annonce par `EN_ATTENTE` suivi de la
# méthode, et le menu propose alors de REPRENDRE au lieu de refuser le
# chemin pour toujours : une copie reprise repousse l'arbre, que rsync
# complète sans rien effacer, un clone repris relance seulement les `make`.
TEMOIN_POSE = ".git/erplibre-deploy-pending"
EN_ATTENTE = "EL_EN_ATTENTE"
COPIE = "copie"
CLONE = "clone"

# Ce que la garde d'une reprise imprime avant de renoncer, suivi du chemin :
# le témoin n'est plus là, et l'arbre n'est donc plus celui d'une pose
# inachevée. Clé de traduction et texte par défaut, comme `GARDE`.
GARDE_REPRISE = "No unfinished deploy there anymore, nothing was sent:"

# La commande qui liste tout fichier qu'un commit a ajouté un jour sous
# `private/`, dans toutes les références : la copie emporte `.git`, donc tout
# ce que son historique porte, même ce que `EXCLUS` retire de l'arbre de
# travail.
HISTORIQUE_PRIVE = (
    "git",
    "log",
    "--all",
    "--format=",
    "--name-only",
    "--diff-filter=A",
    "--",
    "private/",
)

# Les fichiers de `private/` que le dépôt public versionne lui-même : ils ne
# portent rien d'une installation. Un `.gitkeep` n'en porte pas davantage.
PRIVE_GENERIQUES = (
    "private/.gitignore",
    "private/__init__.py",
    "private/TODO.md",
)


@dataclass
class Cible:
    """Où poser un ERPLibre.

    `alias` vide désigne cette machine ; sinon c'est une entrée de
    `~/.ssh/config`, et c'est ssh qui y lit l'utilisateur, le port et le
    ProxyJump — on ne les redemande pas, et on ne les réinvente pas.

    `handle` est ce qui a le droit de circuler hors de l'écran : « cible-1 »
    ne désigne personne, là où l'alias et le chemin désignent une machine et
    un compte.
    """

    handle: str
    alias: str
    path: str


def lieu(cible) -> str:
    """Où se trouve la cible, pour l'ÉCRAN : « alias:chemin » chez un hôte
    de `~/.ssh/config`, le chemin seul sur cette machine.

    La forme est celle qu'écrivent scp et rsync, et le chemin y reste tel
    qu'il a été tapé, tilde compris. Elle nomme une machine et un compte :
    elle ne sort jamais de l'affichage. Le détecteur du dépôt reconnaît les
    adresses, les courriels et les chemins de compte, et ne voit passer ni un
    alias SSH ni un nom d'hôte nu : rien ne l'écrit donc dans un journal, une
    télémétrie ou un message de commit.
    """
    return f"{cible.alias}:{cible.path}" if cible.alias else cible.path


def chemin_shell(path) -> str:
    """Le chemin cité pour un interpréteur, son tilde de tête rendu à `$HOME`.

    `shlex.quote` protège TOUT, tilde compris, et le tilde y perd son sens :
    « '~/erplibre' » désigne un répertoire NOMMÉ « ~ » dans le répertoire
    courant, et non le compte de la cible. Le tilde de tête devient donc
    `"$HOME"`, que l'interpréteur de là-bas développe, et le reste est cité.

    Une spécification distante de rsync, elle, développe déjà le tilde chez la
    cible : les deux formes désignent alors le même répertoire, ce qui est la
    condition pour que la sonde et l'écriture jugent le même chemin.

    `~autrui` n'est PAS traité : personne ici ne connaît le compte d'autrui
    sur la cible, et deviner tomberait juste une fois sur deux. L'appelant le
    refuse — `tilde_etranger` le reconnaît.
    """
    if path == "~":
        return '"$HOME"'
    if path.startswith("~/"):
        return '"$HOME"/' + shlex.quote(path[2:])
    return shlex.quote(path)


def tilde_etranger(path) -> bool:
    """Vrai quand le chemin s'ouvre sur le compte de QUELQU'UN D'AUTRE.

    « ~autrui/x » se développe chez la cible sans que rien ici ne sache où :
    la sonde et l'écriture cesseraient de juger le même répertoire, ce qui est
    exactement ce que la garde existe pour empêcher.
    """
    return path.startswith("~") and path not in ("~",) and not path.startswith("~/")


# Le test shell, sur `$p`, d'un chemin qui porte quelque chose : `ls -A`
# imprime ce qu'il contient, et « x » quand il échoue. Un répertoire que
# `ls` ne peut pas lister — droit d'écriture et de traversée sans droit de
# lecture — compte ainsi pour plein, comme `etat_local`, qui le rend MUET :
# ne pas avoir pu lire n'est pas avoir lu que c'était vide.
_NON_VIDE = '[ -n "$(ls -A "$p" 2>/dev/null || echo x)" ]'


def _avis_shell(avis) -> str:
    """`echo` de l'avis cité, suivi du chemin `$p` tel que le shell le voit.

    Les blancs de l'avis se réduisent à des espaces : un saut de ligne dans
    un bloc distant romprait `sh -c` chez tcsh (voir `commande_sh`).
    """
    return f'echo {shlex.quote(" ".join(avis.split()))} "$p"'


def _garde_shell(path, avis=GARDE) -> str:
    """Le fragment qui renonce quand le chemin porte déjà quelque chose.

    Rejoué là où l'écriture a lieu, sur les TROIS méthodes : entre la sonde du
    menu et la pose, il y a le temps de lire une commande et de retaper un
    chemin, et le shell est le seul des deux à tourner là où l'on écrit.

    Le critère est celui de la sonde — un répertoire VIDE n'est pas un
    occupant, un répertoire illisible en est un (`_NON_VIDE`). Tester la
    seule existence refuserait un répertoire que l'on vient de créer pour y
    installer, là où la sonde vient de dire « libre ». Avant de sortir en 3,
    il imprime `avis` suivi du chemin.
    """
    return (
        f"p={chemin_shell(path)}; "
        f'if [ -e "$p" ] && {_NON_VIDE}; then '
        f"{_avis_shell(avis)}; exit 3; fi"
    )


def sonde_shell(path) -> str:
    """Le shell qui dit si un chemin porte déjà quelque chose.

    Imprime un marqueur par ligne, puis `PLEIN` si le répertoire n'est pas
    vide ou ne se laisse pas lister (`_NON_VIDE`), puis `VENV` et `ECRIVAIN`
    quand l'installation sait recevoir une configuration, puis `EN_ATTENTE`
    quand une pose n'a pas fini son installation, puis les pièces de
    `IDENTITE` qu'elle a pu lire, puis le jeton — et rien d'autre. La même
    chaîne sert ici et par-dessus ssh, pour la pose comme pour le transfert :
    un seul texte à relire, et un seul à éprouver par `bash -n`.

    Le jeton s'imprime en TOUTE fin, et inconditionnellement : c'est sa
    présence qui distingue « la sonde a tourné et n'a rien vu » de « la sonde
    n'a pas tourné ».
    """
    cible = chemin_shell(path)
    marqueurs = " ".join(shlex.quote(m) for m in MARQUEURS)
    return (
        f"p={cible}; "
        f'if [ -e "$p" ]; then '
        f"for m in {marqueurs}; do "
        f'if [ -e "$p/$m" ]; then echo "{MARQUE} $m"; fi; '
        f"done; "
        f"if {_NON_VIDE}; then echo {PLEIN}; fi; "
        f'if [ -x "$p/{VENV_PYTHON}" ]; then echo {VENV}; fi; '
        f"if grep -q {shlex.quote(ECRIVAIN_MOTIF)} "
        f'"$p/{ECRIVAIN_FICHIER}" 2>/dev/null; then echo {ECRIVAIN}; fi; '
        f'if [ -e "$p/{TEMOIN_POSE}" ]; then '
        f'echo "{EN_ATTENTE} $(head -n 1 "$p/{TEMOIN_POSE}" 2>/dev/null)"; fi; '
        f"{_identite_shell()}"
        f"fi; "
        f"echo {JETON}"
    )


def _identite_shell() -> str:
    """Le fragment de la sonde qui imprime l'identité du chemin `$p`.

    Une ligne par pièce lue, aucune pour une pièce absente : le
    `machine-id` (`/etc` d'abord, puis l'emplacement de dbus), le
    `boot_id` du noyau, et « périphérique:inode » du répertoire, lu sur
    `$p/.` : le point final traverse un lien vers le répertoire lui-même,
    sans `cd`, que `CDPATH` détournerait vers un autre répertoire pour un
    chemin relatif. `stat -c` est la forme GNU et busybox,
    `stat -f` celle des BSD ; les deux impriment `st_dev` et `st_ino` en
    décimal, comme `os.stat` les rend ici.
    """
    machine, dbus = (shlex.quote(f) for f in MACHINE_ID)
    return (
        f"m=$(cat {machine} 2>/dev/null); "
        f'if [ -z "$m" ]; then m=$(cat {dbus} 2>/dev/null); fi; '
        f'if [ -n "$m" ]; then echo "{IDENTITE["machine"]} $m"; fi; '
        f"b=$(cat {shlex.quote(BOOT_ID)} 2>/dev/null); "
        f'if [ -n "$b" ]; then echo "{IDENTITE["amorce"]} $b"; fi; '
        f'i=$(stat -c %d:%i "$p/." 2>/dev/null || '
        f'stat -f %d:%i "$p/." 2>/dev/null); '
        f'if [ -n "$i" ]; then echo "{IDENTITE["inode"]} $i"; fi; '
    )


def identite(sortie) -> dict:
    """Les pièces d'identité que la sonde a imprimées, par clé de `IDENTITE`.

    Rend un dictionnaire vide sans le jeton : une sortie que la sonde n'a
    pas finie ne prouve l'identité de rien. Une pièce absente manque au
    dictionnaire, et `meme_identite` ne conclut alors pas.
    """
    texte = sortie if isinstance(sortie, str) else ""
    if JETON not in texte.split():
        return {}
    marques = {marque: cle for cle, marque in IDENTITE.items()}
    vues = {}
    for ligne in texte.split("\n"):
        morceaux = ligne.strip().split(None, 1)
        if len(morceaux) == 2 and morceaux[0] in marques:
            vues.setdefault(marques[morceaux[0]], morceaux[1].strip())
    return vues


def identite_locale(racine, *, lire=None, stat=None) -> dict:
    """Les mêmes pièces que `_identite_shell`, lues sur cette machine.

    `lire` rend le texte d'un fichier, ou lève `OSError` ; `stat` vaut
    `os.stat`. Les deux s'injectent pour qu'un test ne lise aucun fichier
    de la machine. Une pièce illisible manque au dictionnaire.
    """

    def lire_defaut(chemin):
        with open(chemin, encoding="utf-8") as fh:
            return fh.read()

    lire = lire_defaut if lire is None else lire
    stat = os.stat if stat is None else stat
    vues = {}
    for chemin in MACHINE_ID:
        try:
            texte = lire(chemin).strip()
        except OSError:
            continue
        if texte:
            vues["machine"] = texte
            break
    try:
        texte = lire(BOOT_ID).strip()
    except OSError:
        texte = ""
    if texte:
        vues["amorce"] = texte
    try:
        st = stat(os.path.expanduser(racine))
    except OSError:
        st = None
    if st is not None:
        vues["inode"] = f"{st.st_dev}:{st.st_ino}"
    return vues


def meme_identite(distante, locale) -> bool:
    """Vrai quand les deux identités désignent le même répertoire, ici.

    Les trois pièces doivent être là des deux côtés, et égales. Le
    `machine-id` seul ne suffit pas : une VM clonée sans le régénérer porte
    celui de son modèle, et le même chemin sur le même disque copié a le
    même inode. Le `boot_id`, tiré au hasard à chaque démarrage, les
    sépare. Un conteneur partage le `boot_id` de son hôte mais a son propre
    `machine-id`, ou aucun. Une pièce absente rend faux : ne pas pouvoir
    prouver n'autorise pas à refuser.
    """
    return all(
        distante.get(cle) and distante.get(cle) == locale.get(cle) for cle in IDENTITE
    )


def lire_sonde(code, sortie) -> str:
    """LIBRE, ERPLIBRE, OCCUPE ou MUET, d'après ce que la sonde a rendu.

    Le jeton absent vaut MUET, QUEL QUE SOIT le code de retour : un hôte
    injoignable, une clé refusée et un chemin illisible rendent tous une
    sortie vide, et aucun ne prouve qu'il n'y a rien là-bas.

    Un marqueur l'emporte sur « plein » : savoir que l'occupant est un
    ERPLibre est ce qui permet de le dire à l'utilisateur.
    """
    texte = sortie if isinstance(sortie, str) else ""
    if JETON not in texte.split():
        return MUET
    lignes = texte.split("\n")
    if any(ligne.startswith(f"{MARQUE} ") for ligne in lignes):
        return ERPLIBRE
    if PLEIN in [ligne.strip() for ligne in lignes]:
        return OCCUPE
    return LIBRE


def lire_installation(code, sortie) -> str:
    """PRETE, INCOMPLETE, TROP_ANCIENNE, ABSENTE ou MUET : l'installation
    d'un chemin peut-elle recevoir une configuration ?

    Le jeton absent vaut MUET, comme pour `lire_sonde`. Aucun marqueur vaut
    ABSENTE, que le chemin soit vide, absent ou occupé par autre chose. Un
    marqueur sans l'environnement Python vaut INCOMPLETE : une pose
    interrompue ou un clone jamais installé, que finir son installation
    suffit à rendre prêt. Un marqueur et l'environnement sans l'écrivain
    valent TROP_ANCIENNE : l'installation est finie, mais sa version ne sait
    pas écrire sa configuration privée, et seule une mise à jour y remédie.
    Seuls les trois ensemble valent PRETE. Le témoin d'une pose en attente
    vaut INCOMPLETE quoi qu'il y ait d'autre : l'installation s'est arrêtée
    avant son dernier `make`, et l'environnement peut n'être qu'à moitié
    construit.
    """
    texte = sortie if isinstance(sortie, str) else ""
    if JETON not in texte.split():
        return MUET
    lignes = [ligne.strip() for ligne in texte.split("\n")]
    if not any(ligne.startswith(f"{MARQUE} ") for ligne in lignes):
        return ABSENTE
    en_attente = any(ligne.split()[:1] == [EN_ATTENTE] for ligne in lignes)
    if en_attente or VENV not in lignes:
        return INCOMPLETE
    if ECRIVAIN not in lignes:
        return TROP_ANCIENNE
    return PRETE


def meme_installation(path, racine) -> bool:
    """Vrai quand `path`, sur CETTE machine, désigne l'arbre `racine`.

    Les deux côtés passent par `expanduser` puis `realpath` : un lien
    symbolique, un tilde ou un chemin relatif ne déguisent pas l'arbre
    d'ici. Ne vaut que pour une cible locale et se décide sans sonde ; un
    alias SSH qui revient sur cette machine se reconnaît après la sonde, par
    `meme_identite`.
    """

    def net(chemin):
        return os.path.realpath(os.path.expanduser(chemin))

    return net(path) == net(racine)


def dans_la_source(path, racine) -> bool:
    """Vrai quand `path`, sur CETTE machine, est l'arbre `racine` ou un
    chemin sous lui.

    Une copie locale y pousserait l'arbre en lui-même : un chemin relatif se
    résout sous le répertoire courant, qui est la racine du checkout, et
    « rsync -a ./ sous-chemin/ » recopie l'arbre dans l'arbre. Les deux côtés
    passent par `expanduser` puis `realpath`, comme pour `meme_installation`.
    Ne vaut que pour une cible locale.
    """

    def net(chemin):
        return os.path.realpath(os.path.expanduser(chemin))

    source = net(racine)
    return os.path.commonpath([net(path), source]) == source


def marqueurs_vus(sortie) -> list:
    """Les marqueurs que la sonde a nommés, dans l'ordre où elle les imprime.

    Sert à DIRE ce qui occupe le chemin. Une liste vide n'est pas une
    absence : elle veut dire qu'aucun marqueur n'a été nommé, ce que
    `lire_sonde` traduit déjà.
    """
    vus = []
    for ligne in (sortie or "").split("\n"):
        ligne = ligne.strip()
        if ligne.startswith(f"{MARQUE} "):
            nom = ligne[len(MARQUE) + 1 :].strip()
            if nom and nom not in vus:
                vus.append(nom)
    return vus


def _methode_du_temoin(texte) -> str:
    """`COPIE` quand le témoin le dit, `CLONE` pour tout autre contenu : à
    défaut de savoir, la reprise ne relance que les `make`, sans rien
    pousser."""
    return COPIE if texte.strip() == COPIE else CLONE


def pose_en_attente(sortie) -> str:
    """La méthode d'une pose inachevée que la sonde a vue, ou "".

    Sans le jeton, "" : une sortie que la sonde n'a pas finie ne prouve
    rien, et le chemin reste alors refusé comme MUET.
    """
    texte = sortie if isinstance(sortie, str) else ""
    if JETON not in texte.split():
        return ""
    for ligne in texte.split("\n"):
        morceaux = ligne.strip().split(None, 1)
        if morceaux[:1] == [EN_ATTENTE]:
            return _methode_du_temoin(morceaux[1] if len(morceaux) == 2 else "")
    return ""


def pose_en_attente_locale(path, *, lire=None) -> str:
    """La même lecture du témoin, pour un chemin de cette machine.

    `lire` rend le texte d'un fichier, ou lève `OSError` ; un témoin absent
    ou illisible rend "".
    """

    def lire_defaut(chemin):
        with open(chemin, encoding="utf-8") as fh:
            return fh.read()

    lire = lire_defaut if lire is None else lire
    try:
        texte = lire(os.path.join(os.path.expanduser(path), TEMOIN_POSE))
    except OSError:
        return ""
    return _methode_du_temoin(texte.split("\n", 1)[0])


def exclusions(source=".", *, lire=None) -> tuple:
    """`EXCLUS`, plus un motif ancré par checkout de Google Repo de `source`.

    Les chemins viennent de `LISTE_REPO`. Ceux qu'un motif de `EXCLUS` couvre
    déjà — tout ce qui vit sous `odoo18.0/` — n'y sont pas répétés : la
    commande affichée reste lisible. Sans liste lisible, rend `EXCLUS` seul.
    `lire` rend le texte d'un fichier, ou lève `OSError` ; il s'injecte pour
    qu'un test ne lise aucun fichier de la machine.
    """

    def lire_defaut(chemin):
        with open(chemin, encoding="utf-8") as fh:
            return fh.read()

    lire = lire_defaut if lire is None else lire
    try:
        texte = lire(os.path.join(source, LISTE_REPO))
    except OSError:
        return EXCLUS
    racines = [m[1:].rstrip("/") for m in EXCLUS if m.startswith("/")]
    en_plus = []
    for ligne in texte.splitlines():
        chemin = ligne.strip().strip("/")
        if not chemin or ".." in chemin.split("/"):
            continue
        tete = chemin.split("/", 1)[0]
        if any(fnmatch.fnmatchcase(tete, r) for r in racines):
            continue
        motif = f"/{chemin}/"
        if motif not in en_plus:
            en_plus.append(motif)
    return EXCLUS + tuple(en_plus)


def prive_en_historique(sortie) -> list:
    """Les fichiers de `private/` que l'historique de `.git` porte, hors de
    `PRIVE_GENERIQUES` et des `.gitkeep`, triés et sans doublon.

    `sortie` est ce que rend `HISTORIQUE_PRIVE` : un chemin par ligne, des
    lignes vides entre les commits. Une liste vide dit que l'historique ne
    porte que ce que le dépôt public versionne déjà.
    """
    vus = set()
    for ligne in (sortie or "").split("\n"):
        chemin = ligne.strip()
        if not chemin.startswith("private/") or chemin in PRIVE_GENERIQUES:
            continue
        if os.path.basename(chemin) == ".gitkeep":
            continue
        vus.add(chemin)
    return sorted(vus)


def depot_copiable(source=".", *, isdir=None, islink=None) -> bool:
    """Vrai quand le `.git` de `source` est un vrai répertoire.

    Dans un worktree lié, `.git` est un FICHIER « gitdir: <chemin absolu> »
    qui désigne le dépôt d'ICI : copié, il ne mène à rien chez une cible
    distante, et une copie locale partagerait l'index et le HEAD du worktree
    source. Un `.git` lien symbolique, celui d'un checkout de Google Repo,
    mène de même hors de l'arbre. Dans les deux cas, l'installation n'aurait
    pas de dépôt pour résoudre sa branche.
    """
    isdir = os.path.isdir if isdir is None else isdir
    islink = os.path.islink if islink is None else islink
    depot = os.path.join(source, ".git")
    return isdir(depot) and not islink(depot)


def etat_local(path, *, exists=None, listdir=None) -> str:
    """Le même verdict sans passer par un interpréteur, pour cette machine.

    `exists` et `listdir` valent `os.path.exists` et `os.listdir` quand rien
    n'est injecté, résolus ici pour qu'un test n'ait aucun fichier réel à
    toucher.

    Un répertoire illisible rend MUET et non LIBRE : ne pas avoir pu lire
    n'est pas avoir lu que c'était vide.
    """
    exists = os.path.exists if exists is None else exists
    listdir = os.listdir if listdir is None else listdir
    cible = os.path.expanduser(path)
    if not exists(cible):
        return LIBRE
    if any(exists(os.path.join(cible, m)) for m in MARQUEURS):
        return ERPLIBRE
    try:
        contenu = listdir(cible)
    except OSError:
        return MUET
    return OCCUPE if contenu else LIBRE


def bloc_clone(
    path, *, git_url, branche=BRANCHE_DEFAUT, cible_make=None, avis_garde=GARDE
) -> str:
    """Le bloc shell qui clone puis installe, et qui refuse un chemin occupé.

    `git_url` et `cible_make` arrivent par argument : leurs valeurs vivent sur
    la classe TODO, que ce module n'importe pas. Sans `cible_make`, le bloc
    s'arrête au clone et ne lance aucun `make` — la méthode « cloner
    seulement ».

    La garde est REJOUÉE ici, après l'avoir été à l'écran. Entre les deux, le
    temps de lire une commande et de retaper un chemin, et le shell est le
    seul des deux à s'exécuter là où l'écriture aura lieu.

    Le témoin de pose s'écrit dès le clone fini, avant le premier `make` :
    une installation qui échoue laisse un chemin que la sonde sait REPRENDRE.
    Un clone échoué, lui, ne laisse rien — git retire ce qu'il a créé.

    Les suites sont groupées par accolades : « cmd && a; b » ne lie que le
    premier maillon, et b tournerait quand même après un clone échoué.

    `avis_garde` est ce que la garde imprime avant de renoncer, déjà traduit.
    """
    clone = (
        f"{_garde_shell(path, avis_garde)}; "
        f'mkdir -p "$(dirname "$p")" && '
        f"git clone --branch {shlex.quote(branche)} "
        f'{shlex.quote(git_url)} "$p"'
    )
    if not cible_make:
        return clone
    return (
        f"{clone} && "
        f'{{ echo {CLONE} > "$p/{TEMOIN_POSE}" && '
        f'cd "$p" && {_installer(cible_make)}; }}'
    )


def bloc_copie(
    cible, *, source=".", cible_make, exclus=EXCLUS, avis_garde=GARDE
) -> str:
    """Le bloc shell qui recopie cet arbre chez la cible, puis y installe.

    La copie emporte `.git`, à la différence de `make ssh_push` : sans dépôt,
    l'installation s'arrête sur la résolution de la branche du manifeste.
    Elle laisse en revanche ce que nomme `exclus` — `EXCLUS`, ou ce que rend
    `exclusions` —, qui se reconstruit ou ne sort pas d'ici.

    `--delete` n'y est pas : le chemin a déjà été jugé libre, et un
    effacement récursif n'a rien à faire dans une pose neuve.

    Trois temps, et non un seul : la garde est rejouée CHEZ la cible et y crée
    le répertoire et le témoin de pose, puis rsync pousse, puis
    l'installation tourne là-bas, avec un terminal (voir `bloc_distant`).
    rsync seul ne crée que le dernier segment du chemin, et ne vérifie rien.
    Les deux derniers temps sont ceux de `bloc_reprise`, sans sa garde : le
    témoin vient de s'écrire. `avis_garde` est celui de `bloc_clone`.
    """
    prepare = _prepare_copie(cible.path, avis_garde)
    return (
        f"{bloc_distant(cible.alias, prepare)} && "
        f"{_pousser_installer(cible, cible_make, source, exclus)}"
    )


def bloc_local_copie(
    path, *, source=".", cible_make, exclus=EXCLUS, avis_garde=GARDE
) -> str:
    """La même copie, mais vers un chemin de CETTE machine.

    rsync sert aussi en local : il honore les mêmes exclusions, là où `cp -a`
    emporterait les environnements virtuels et les sources d'Odoo.
    """
    locale = Cible(handle="", alias="", path=path)
    return (
        f"{_prepare_copie(path, avis_garde)} && "
        f"{_pousser_installer(locale, cible_make, source, exclus)}"
    )


def bloc_reprise(
    cible,
    *,
    cible_make,
    methode=CLONE,
    source=".",
    exclus=EXCLUS,
    avis_garde=GARDE_REPRISE,
) -> str:
    """Le bloc qui REPREND une pose dont le témoin est resté : il repousse
    l'arbre d'une copie puis installe, ou installe seulement dans l'arbre
    d'un clone.

    Une copie reprise repousse l'arbre — rsync, sans `--delete`, complète ce
    qui manque et n'efface rien —, un clone repris ne fait que les `make`.
    Le témoin ne part qu'avec le dernier `make` réussi.

    La garde de reprise est REJOUÉE chez la cible, avant toute écriture :
    entre la sonde du menu et l'exécution, l'installation a pu finir
    ailleurs, ou l'alias mener à une autre machine. Sans témoin, le bloc
    imprime `avis_garde` — `GARDE_REPRISE` traduit — suivi du chemin, et
    sort en 3 sans rien pousser ni installer. Pour un clone, garde et
    installation partagent une seule connexion.
    """
    garde = _garde_reprise(cible.path, avis_garde)
    if methode != COPIE:
        bloc = f'{garde}; cd "$p" && {_installer(cible_make)}'
        if cible.alias:
            return bloc_distant(cible.alias, bloc, terminal=True)
        return bloc
    if cible.alias:
        garde = bloc_distant(cible.alias, garde)
    return f"{garde} && {_pousser_installer(cible, cible_make, source, exclus)}"


def _garde_reprise(path, avis=GARDE_REPRISE) -> str:
    """Le fragment qui renonce quand le témoin de pose n'est plus là.

    Pose `p` comme `_garde_shell`, et rend 0 quand le témoin est présent :
    il s'enchaîne par `&&` comme par `;`. Avant de sortir en 3, il imprime
    `avis` suivi du chemin.
    """
    return (
        f"p={chemin_shell(path)}; "
        f'if [ -e "$p/{TEMOIN_POSE}" ]; then :; else '
        f"{_avis_shell(avis)}; exit 3; fi"
    )


def _pousser_installer(cible, cible_make, source, exclus) -> str:
    """rsync pousse l'arbre de `source`, puis l'installation tourne chez la
    cible, avec un terminal quand elle est distante (voir `bloc_distant`)."""
    installer = f"cd {chemin_shell(cible.path)} && {_installer(cible_make)}"
    if cible.alias:
        installer = bloc_distant(cible.alias, installer, terminal=True)
        vers = shlex.quote(f"{cible.alias}:{_pente(cible.path)}")
        pousser = (
            f"rsync -az {_options_exclus(exclus)} "
            f"-e {shlex.quote('ssh -o BatchMode=yes')} "
            f"{shlex.quote(_pente(source))} {vers}"
        )
    else:
        pousser = (
            f"rsync -a {_options_exclus(exclus)} "
            f"{shlex.quote(_pente(source))} {chemin_shell(cible.path)}/"
        )
    return f"{pousser} && {{ {installer}; }}"


def commande_sh(bloc) -> str:
    """Le bloc enveloppé dans `sh -c`, cité une fois : la commande distante.

    sshd fait lire la commande par l'interpréteur de CONNEXION du compte, qui
    peut être fish ou tcsh : ni l'un ni l'autre ne lit `p=…; if [ … ]; then`.
    Les trois lisent en revanche « sh -c '…' », et c'est alors `sh` qui lit
    le bloc. La citation de `shlex.quote` n'emploie que des apostrophes et
    des guillemets ; fish interprète une barre oblique inverse jusque dans
    les apostrophes, et tcsh refuse un saut de ligne entre elles : les blocs
    de ce module ne portent ni l'une ni l'autre.
    """
    return f"sh -c {shlex.quote(bloc)}"


def bloc_distant(alias, commande, *, terminal=False) -> str:
    """La commande, à exécuter chez `alias`, citée en UN SEUL morceau.

    Sans la citation, l'interpréteur d'ici découperait la commande et ssh
    n'en recevrait que le premier mot ; avec elle, l'interpréteur de
    connexion de là-bas lit « sh -c '…' » (voir `commande_sh`), et `sh`
    relit le bloc une fois, ce que le bloc attend.

    `BatchMode` refuse toute question À SSH : un hôte qui demanderait un mot
    de passe de connexion bloquerait sur une invite que personne ne voit
    venir. `terminal` ajoute `-t` pour l'installation : `make install_os`
    appelle sudo, qui sans terminal ne peut pas demander son mot de passe et
    échoue. Avec `-t`, l'invite de sudo arrive à l'écran de l'opérateur,
    comme pour une pose locale.
    """
    option = " -t" if terminal else ""
    return (
        f"ssh -o BatchMode=yes{option} {shlex.quote(alias)} "
        f"{shlex.quote(commande_sh(commande))}"
    )


def _prepare_copie(path, avis_garde=GARDE) -> str:
    """La garde, puis le répertoire et le témoin de pose, avant tout rsync.

    Le témoin s'écrit AVANT la copie : une copie interrompue laisse elle
    aussi un chemin que la sonde sait reprendre. rsync fusionne ensuite le
    `.git` d'ici dans ce `.git` sans effacer le témoin.
    """
    return (
        f"{_garde_shell(path, avis_garde)}; "
        f'mkdir -p "$p/.git" && echo {COPIE} > "$p/{TEMOIN_POSE}"'
    )


def _options_exclus(exclus) -> str:
    """Les motifs en options `--exclude=`, chacun cité pour l'interpréteur."""
    return " ".join(f"--exclude={shlex.quote(m)}" for m in exclus)


def _install_os(cible_make) -> str:
    """« make install_os », suivi de « PG_VERSION=<n> » quand la version
    d'Odoo que pose `cible_make` (« install_odoo_18 » → « 18.0 ») exige un
    PostgreSQL minimal au catalogue (`version_manager.postgresql_requise`).

    install_os lit sinon son plancher dans le `.odoo-version` de l'arbre
    posé, qui est celui de la SOURCE quand l'arbre arrive par copie : une
    source sur une Odoo plus ancienne ferait poser un PostgreSQL trop vieux
    pour la version que la cible installe ensuite. Une cible qui ne nomme pas
    de version, ou une version sans exigence, garde la commande nue.

    Le catalogue se lit dans le checkout qui porte ce module, quel que soit
    le répertoire courant."""
    trouve = re.fullmatch(r"install_odoo_(\d+)", cible_make)
    if not trouve:
        return "make install_os"
    from script.todo.version_manager import VERSION_DATA_FILE, postgresql_requise

    racine = os.path.dirname(os.path.dirname(os.path.dirname(__file__)))
    catalogue = os.path.join(os.path.abspath(racine), VERSION_DATA_FILE)
    requise = postgresql_requise(f"{trouve.group(1)}.0", catalogue)
    if requise is None:
        return "make install_os"
    return f"make install_os PG_VERSION={requise}"


def _installer(cible_make) -> str:
    """Les deux `make` de l'installation, lancés dans l'arbre posé, puis le
    retrait du témoin de pose, qui n'a lieu qu'après leur succès."""
    return (
        f"{_install_os(cible_make)} && make {shlex.quote(cible_make)} && "
        f"rm -f {shlex.quote(TEMOIN_POSE)}"
    )


def _pente(chemin) -> str:
    """Le chemin avec sa barre oblique finale, que rsync lit comme « le
    CONTENU de », par opposition au répertoire lui-même.

    Sans elle, `rsync src dst/` crée `dst/src/` : l'arbre entier descend d'un
    cran, et l'installation ne trouve plus son Makefile.
    """
    return chemin if chemin.endswith("/") else f"{chemin}/"
