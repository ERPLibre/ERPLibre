#!/usr/bin/env python3
# © 2026 TechnoLibre (http://www.technolibre.ca)
# License AGPL-3.0 or later (http://www.gnu.org/licenses/agpl)
"""Ce que la configuration IA d'ici devient chez une autre installation.

Le module FABRIQUE : la charge des serveurs connus et les blocs shell qui
l'écrivent chez la cible. Il n'exécute rien — c'est le menu qui lance, par
l'exécuteur de `erplibre_target_menu.py`, ici par `bash` ou là-bas par ssh.

**La cible est une installation EXISTANTE, et rien de ce qu'elle porte n'est
perdu.** Chaque article FUSIONNE au lieu d'écraser :

- les serveurs se fusionnent CHEZ la cible, dans un seul programme qui lit,
  compare et écrit : les entrées de là-bas restent telles quelles et en tête,
  et un arrivant n'est ajouté que si son identité (hôte sans casse, port,
  logiciel, modèle) n'y est pas déjà. Aucune adresse de la cible ne revient
  ici, et le programme ne dépend pas de la version de `servers.py` là-bas ;
- la liste des noms interdits devient l'UNION des lignes des deux listes ;
- une commande Claude Code n'est posée que si elle est absente : une
  commande présente est celle que son propriétaire a réglée, et `/commit`
  y porte son identité. Un `/commit` posé reçoit l'identité git du compte
  de la cible, lue là-bas.

Chaque bloc imprime ce qu'il a fait sur des lignes marquées, que le menu
relit pour le dire à l'écran : des comptes et des noms de gabarits, jamais
une adresse. Le chemin de la cible passe par `erplibre_target.chemin_shell`,
le même que la pose : un tilde cité désignerait un répertoire NOMMÉ « ~ », et
l'écriture atterrirait hors de l'arbre visé.
"""

from __future__ import annotations

import base64
import ipaddress
import re
import shlex

from script.todo.erplibre_target import VENV_PYTHON, chemin_shell

# Les lignes que le programme de fusion des serveurs imprime : le nombre
# d'entrées ajoutées, le nombre d'arrivants déjà connus, puis le jeton qui
# prouve que l'écriture a abouti.
AJOUTES = "EL_AJOUTES"
DEJA = "EL_DEJA"
FUSION_OK = "EL_FUSION_OK"

# Ce que le programme de fusion écrit sur l'erreur, seul, quand le fichier
# privé de la cible ne porte pas la section attendue sous forme de liste.
FORME = "EL_FORME"

# Les lignes du bloc des noms interdits : les lignes neuves, puis le jeton.
NOMS_AJOUTES = "EL_NOMS_AJOUTES"
NOMS_OK = "EL_NOMS_OK"

# Les lignes du bloc des commandes Claude Code, une par gabarit, suivies de
# son nom : posée, gardée parce que présente, ou absente du checkout de la
# cible.
POSE = "EL_POSE"
GARDE = "EL_GARDE"
ABSENT = "EL_ABSENT"

# Les lignes qui suivent la pose de `/commit` : l'identité git de la cible a
# remplacé celle du gabarit, ou la cible n'en a pas et le gabarit garde son
# exemple.
IDENTITE = "EL_IDENTITE"
SANS_IDENTITE = "EL_SANS_IDENTITE"

# La commande dont le gabarit porte une identité git d'exemple, et ce que
# l'identité de la cible y remplace : (texte du gabarit, clé git).
COMMANDE_IDENTITE = "commit"
MARQUES_IDENTITE = (
    ("Your Name", "user.name"),
    ("your@email.com", "user.email"),
)

# Le programme qui substitue l'identité git de la cible dans la commande
# posée, exécuté CHEZ la cible avec le chemin de la commande en argument.
# Les deux valeurs sont exigées : une identité à moitié remplacée commiterait
# sous un nom réel et un courriel d'exemple. Le gabarit place chaque marque
# entre guillemets doubles dans une ligne de shell, d'où l'échappement de ce
# que ces guillemets interpréteraient.
_PROGRAMME_IDENTITE = r"""
import pathlib, subprocess, sys


def lire(cle):
    try:
        fini = subprocess.run(
            ["git", "config", "--global", "--get", cle],
            capture_output=True, text=True, timeout=10,
        )
    except (OSError, subprocess.SubprocessError):
        return ""
    return fini.stdout.strip()


def echapper(valeur):
    for brut in ("\\", '"', "$", "`"):
        valeur = valeur.replace(brut, "\\" + brut)
    return valeur


valeurs = [(marque, lire(cle)) for marque, cle in MARQUES]
if not all(valeur for _, valeur in valeurs):
    print(SANS_IDENTITE, NOM)
    sys.exit(0)
chemin = pathlib.Path(sys.argv[1])
texte = chemin.read_text(encoding="utf-8")
for marque, valeur in valeurs:
    texte = texte.replace(marque, echapper(valeur))
chemin.write_text(texte, encoding="utf-8")
print(IDENTITE, NOM)
"""

# Le programme qui fusionne les serveurs, exécuté CHEZ la cible depuis sa
# racine. Il lit les arrivants sur l'entrée standard et SEULEMENT le fichier
# privé de la cible ; la vue fusionnée (base, privé, override) ne sert qu'à
# reconnaître un serveur déjà déclaré ailleurs, que l'ajouter au privé
# ferait paraître deux fois. Un fichier privé illisible, ou dont la section
# n'est pas une liste, fait sortir en non nul SANS rien écrire.
_PROGRAMME_FUSION = """
import json, os, sys
from script.config.config_file import CONFIG_OVERRIDE_PRIVATE_FILE, ConfigFile


def identite(entree):
    if not isinstance(entree, dict):
        return None
    hote = entree.get("host")
    hote = hote.strip().lower() if isinstance(hote, str) else ""
    try:
        port = int(entree.get("port"))
    except (TypeError, ValueError):
        return None
    if not hote:
        return None

    def texte(cle):
        valeur = entree.get(cle)
        return valeur.strip() if isinstance(valeur, str) else ""

    return (hote, port, texte("software"), texte("model"))


arrivants = json.load(sys.stdin)
prive = {}
if os.path.exists(CONFIG_OVERRIDE_PRIVATE_FILE):
    with open(CONFIG_OVERRIDE_PRIVATE_FILE) as fh:
        prive = json.load(fh)
noeud = prive
for cle in CLES[:-1]:
    noeud = noeud.get(cle, {}) if isinstance(noeud, dict) else None
existants = noeud.get(CLES[-1], []) if isinstance(noeud, dict) else None
if not isinstance(existants, list):
    sys.exit(FORME)
try:
    vue = ConfigFile().get_config_value(CLES)
except Exception:
    vue = []
if not isinstance(vue, list):
    vue = []
connus = {identite(e) for e in existants + vue} - {None}
ajoutes = []
deja = 0
for entree in arrivants if isinstance(arrivants, list) else []:
    cle = identite(entree)
    if cle is None:
        continue
    if cle in connus:
        deja += 1
        continue
    connus.add(cle)
    ajoutes.append(entree)
if ajoutes:
    ConfigFile().set_config_value(CLES, existants + ajoutes)
print("%s %d" % (AJOUTES, len(ajoutes)))
print("%s %d" % (DEJA, deja))
print(FUSION_OK)
"""


def payload_serveurs(serveurs) -> list:
    """Les serveurs à écrire chez la cible, sous la forme que `servers` lit.

    La poignée n'y est pas : elle se rattribue au chargement, et un rang figé
    survivrait à la suppression d'un voisin.
    """
    return [
        {
            "label": s.label,
            "host": s.host,
            "port": s.port,
            "software": s.software,
            "model": s.model,
            "hosting": s.hosting,
            "secret_ref": s.secret_ref,
        }
        for s in serveurs
    ]


def programme_fusion(keys) -> str:
    """Le programme Python de la fusion, ses constantes en tête.

    Rendu seul pour qu'un test l'exécute dans un répertoire temporaire, sans
    passer par le shell ni par l'environnement de la cible.
    """
    entete = (
        f"CLES = {list(keys)!r}\n"
        f"AJOUTES = {AJOUTES!r}\n"
        f"DEJA = {DEJA!r}\n"
        f"FUSION_OK = {FUSION_OK!r}\n"
        f"FORME = {FORME!r}\n"
    )
    return entete + _PROGRAMME_FUSION


def bloc_fusion_serveurs(path, keys) -> str:
    """Le shell qui fusionne les serveurs reçus dans la configuration de la
    cible.

    La charge arrive par l'ENTRÉE STANDARD et jamais par la ligne de
    commande : elle porte des adresses, et une ligne de commande se lit dans
    un journal comme dans la table des processus de la machine.

    L'écriture passe par `set_config_value` de la cible, et par lui seul : il
    vise le seul des trois fichiers fusionnés qui soit gitignored, crée son
    répertoire en 0700 et son fichier en 0600, et écrit atomiquement. Il
    REMPLACE la feuille qu'on lui donne, d'où la liste complète — celle de
    la cible, puis les ajouts — qu'il reçoit.

    Le programme voyage encodé sur une seule ligne (`_lanceur`) : le bloc
    ne porte ni saut de ligne ni barre oblique inverse.
    """
    lanceur = _lanceur(programme_fusion(keys))
    return f"cd {chemin_shell(path)} && {VENV_PYTHON} -c {lanceur}"


def bloc_noms_union(path) -> str:
    """Le shell qui ajoute à la liste des noms interdits de la cible les
    lignes reçues sur l'entrée standard.

    Rend l'UNION : les lignes de la cible d'abord, dans leur ordre, puis les
    lignes reçues qu'elle n'a pas, sans ligne vide ni doublon. Le `echo` entre
    les deux sources sépare une dernière ligne sans fin de ligne de la
    première ligne reçue.

    Le fichier porte des noms de clients : il s'écrit sous `umask 077` dans un
    fichier temporaire, passe en 0600, puis remplace l'ancien par `mv`, qui
    est atomique dans un même répertoire. `private/` passe en 0700. Le umask
    du compte de la cible ne les protège pas de lui-même.
    """
    racine = chemin_shell(path)
    return (
        f'r={racine}; d="$r/private"; f="$d/noms_interdits.txt"; '
        f'mkdir -p "$d" && chmod 700 "$d" && '
        f"avant=$(awk 'NF && !vu[$0]++' \"$f\" 2>/dev/null | wc -l) && "
        f'( umask 077; {{ cat "$f" 2>/dev/null; echo; cat; }} '
        f"| awk 'NF && !vu[$0]++' > \"$f.tmp\" ) && "
        f'chmod 600 "$f.tmp" && mv "$f.tmp" "$f" && '
        f'apres=$(wc -l < "$f") && '
        f'echo "{NOMS_AJOUTES} $((apres - avant))" && echo {NOMS_OK}'
    )


def programme_identite() -> str:
    """Le programme Python de la substitution d'identité, ses constantes en
    tête.

    Rendu seul pour qu'un test l'exécute sur un fichier temporaire, avec un
    `HOME` détourné qui porte la configuration git d'essai.
    """
    entete = (
        f"MARQUES = {list(MARQUES_IDENTITE)!r}\n"
        f"IDENTITE = {IDENTITE!r}\n"
        f"SANS_IDENTITE = {SANS_IDENTITE!r}\n"
        f"NOM = {COMMANDE_IDENTITE!r}\n"
    )
    return entete + _PROGRAMME_IDENTITE


def bloc_identite(cible) -> str:
    """Le shell qui substitue l'identité git de la cible dans `cible`.

    Imprime `IDENTITE commit` quand l'identité est posée, `SANS_IDENTITE
    commit` sinon — compte sans identité, python3 absent ou fichier
    illisible. Ne sort jamais en non nul : la commande est posée, et
    l'identité qui lui manque se dit sans faire échouer la copie.

    Le programme voyage encodé comme celui de la fusion (`_lanceur`) ;
    `cible` le suit sur la ligne de commande, et le programme le lit dans
    `sys.argv[1]`, que `exec` laisse intact.
    """
    return (
        f"{{ command -v python3 >/dev/null 2>&1 && "
        f"python3 -c {_lanceur(programme_identite())} {cible}; }} "
        f"|| echo {SANS_IDENTITE} {COMMANDE_IDENTITE}"
    )


def bloc_commandes_claude(path, gabarits) -> str:
    """Le shell qui pose les commandes Claude Code absentes du compte de la
    cible, depuis le checkout de la CIBLE.

    Rien de `~/.claude` d'ici ne part : les gabarits viennent du dépôt de la
    cible, donc à la version qu'elle exécute, et sans le nom ni le courriel
    de l'opérateur d'ici, que les gabarits d'ici portent déjà substitués.
    Un `/commit` POSÉ reçoit ensuite l'identité git du compte de la cible
    (`bloc_identite`) : le gabarit porte une identité d'exemple, sous
    laquelle Claude commiterait sinon.

    Une commande PRÉSENTE est gardée et se dit `GARDE` ; un gabarit absent
    du checkout se dit `ABSENT` sans arrêter les autres ; une commande posée
    se dit `POSE`. Seul un `cp` réellement raté fait sortir le bloc en non
    nul : il se note dans `rc`, que la dernière commande rend, et ne se
    rapporte donc jamais comme un succès.

    `gabarits` est la table (nom, fichier) que le CLI porte déjà. Un nom qui
    ne serait pas un identifiant nu est ÉCARTÉ : il entre non cité dans un
    chemin et dans une ligne relue par le menu.
    """
    racine = chemin_shell(path)
    lignes = [
        f'r={racine}; c="$HOME/.claude/commands"; mkdir -p "$c"; rc=0',
    ]
    for nom, fichier in gabarits:
        if not _nu(nom):
            continue
        source = f'"$r"/{shlex.quote(f"conf/{fichier}")}'
        cible = f'"$c/{nom}.md"'
        apres = f"; {bloc_identite(cible)}" if nom == COMMANDE_IDENTITE else ""
        lignes.append(
            f"if [ ! -f {source} ]; then echo {ABSENT} {nom}; "
            f"elif [ -e {cible} ]; then echo {GARDE} {nom}; "
            f"elif cp {source} {cible}; then echo {POSE} {nom}{apres}; "
            f"else rc=1; fi"
        )
    lignes.append('[ "$rc" = 0 ]')
    return "; ".join(lignes)


def lire_comptes(sortie) -> dict:
    """{marque: entier} des lignes « MARQUE n » d'une sortie de bloc.

    Une ligne dont le nombre ne se lit pas est ignorée : un compte absent se
    distingue d'un zéro mesuré.
    """
    comptes = {}
    for ligne in (sortie or "").split("\n"):
        morceaux = ligne.split()
        if len(morceaux) == 2:
            try:
                comptes[morceaux[0]] = int(morceaux[1])
            except ValueError:
                continue
    return comptes


def lire_noms(sortie, marque) -> list:
    """Les noms qui suivent `marque` dans une sortie de bloc, dans l'ordre."""
    noms = []
    for ligne in (sortie or "").split("\n"):
        morceaux = ligne.split()
        if len(morceaux) == 2 and morceaux[0] == marque:
            noms.append(morceaux[1])
    return noms


def derniere_ligne(erreur) -> str:
    """La dernière ligne non vide de l'erreur d'un bloc, ou "".

    C'est elle qui porte la raison : une trace Python s'ouvre sur son
    en-tête et finit sur l'exception, et ssh comme bash finissent sur le
    message de la commande qui a échoué.
    """
    lignes = [ligne.strip() for ligne in (erreur or "").split("\n")]
    lignes = [ligne for ligne in lignes if ligne]
    return lignes[-1] if lignes else ""


# Les candidats à une adresse : des groupes hexadécimaux qui portent au moins
# deux deux-points, ou quatre nombres pointés, sans lettre, chiffre ni point
# collé de part et d'autre. `ipaddress` tranche ensuite : une heure
# « 12:34:56 », un « Foo::bar » ou un octet de 999 n'en sont pas.
_CANDIDAT_IPV6 = re.compile(
    r"(?<![\w.:])[0-9A-Fa-f]*:[0-9A-Fa-f.:]*:[0-9A-Fa-f.:]*(?:%[\w.-]+)?"
)
_CANDIDAT_IPV4 = re.compile(r"(?<![\w.])(?:\d{1,3}\.){3}\d{1,3}(?!\w|\.\d)")


def masquer_adresses(texte, masque="<adresse>") -> str:
    """`texte`, chaque adresse IPv4 ou IPv6 remplacée par `masque`.

    Un candidat se termine parfois sur la ponctuation de la phrase (« :22 »
    d'un port, point final) : elle est rendue telle quelle après le masque.
    L'IPv6 passe d'abord, pour qu'une IPv4 qu'elle embarque
    (« ::ffff:a.b.c.d ») disparaisse avec elle. Un nom d'hôte n'est pas une
    adresse et reste.
    """

    def remplacer(trouve):
        brut = trouve.group(0)
        for coeur in (brut, brut.rstrip(":.")):
            try:
                ipaddress.ip_address(coeur.split("%")[0])
            except ValueError:
                continue
            return masque + brut[len(coeur) :]
        return brut

    texte = _CANDIDAT_IPV6.sub(remplacer, texte or "")
    return _CANDIDAT_IPV4.sub(remplacer, texte)


def jeton_vu(sortie, jeton) -> bool:
    """Vrai quand le bloc a imprimé son jeton, sur une ligne à lui."""
    return jeton in [ligne.strip() for ligne in (sortie or "").split("\n")]


def _lanceur(programme) -> str:
    """L'argument de `python -c`, cité, qui exécute `programme`.

    Le programme voyage encodé en base64 sur une seule ligne, que Python
    décode et exécute : l'argument ne porte ainsi ni saut de ligne ni barre
    oblique inverse, que l'interpréteur de connexion d'un compte en tcsh ou
    en fish relirait avant `sh -c` (voir `erplibre_target.commande_sh`).
    `exec` s'exécute dans l'espace du module `__main__` : les fonctions que
    le programme définit s'y appellent entre elles, et `sys.argv` est celui
    de la ligne de commande.
    """
    code = base64.b64encode(programme.encode("utf-8")).decode("ascii")
    return shlex.quote(
        f'import base64; exec(base64.b64decode("{code}").decode("utf-8"))'
    )


def _nu(nom) -> bool:
    """Vrai quand ce nom ne porte que des lettres, des chiffres et des
    soulignés, et peut donc entrer non cité dans un chemin."""
    return bool(nom) and all(c.isalnum() or c == "_" for c in str(nom))
