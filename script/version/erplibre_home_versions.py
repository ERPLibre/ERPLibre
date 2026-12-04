#!/usr/bin/env python3
# © 2026 TechnoLibre (http://www.technolibre.ca)
# License AGPL-3.0 or later (http://www.gnu.org/licenses/agpl)

"""Les versions des composants d'ERPLibre Home clonés dans le checkout.

`make version` (update_env_version.py) rend une ligne par composant :
l'extension GNOME, le programme du Stream Deck, ses jeux et l'application
mobile. Une ligne porte « vX.Y.HASH », le format du sous-menu Versions de
l'extension : X.Y est la version du contrat (la ligne
« **Contract version: X.Y** » de CONTRACT.md, ou « version » de
package.json pour le mobile), HASH les 7 premiers caractères du HEAD du
clone. Suivent, entre parenthèses, la version que le checkout exige
(`*_contract`), la position du clone par rapport au « freeze-revision » de
son manifeste, et pour l'extension sa présence dans GNOME Shell.

`pins_off_freeze` compare chaque épingle `*_contract` au contrat du
commit gelé, pour le Healthcheck.

Rien n'est écrit. Seuls « git rev-parse », « git cat-file », « git
merge-base » et « git show » sont lancés, chacun borné par DELAI. Le
module tourne sur le Python du système, comme update_env_version.py :
bibliothèque standard seulement.
"""

import json
import logging
import os
import re
import subprocess
import xml.etree.ElementTree as ET

DELAI = 5
GNOME_EXTENSIONS_DIR = os.path.join(
    ".local", "share", "gnome-shell", "extensions"
)

# Les clones de git-repo n'ont pas de branche (HEAD détachée) : la version se
# lit dans leurs fichiers, le commit dans git.
COMPONENTS = (
    {
        "label": "GNOME extension",
        "path": "script/gnome-extension/erplibre_home",
        "contract": "CONTRACT.md",
        "required": "script/gnome-extension/erplibre_home_contract",
        "manifest": "manifest/git_manifest_erplibre_home_gnome_extension.xml",
        "gnome_uuid": "erplibre-home@technolibre.ca",
    },
    {
        "label": "Stream Deck program",
        "path": "script/stream_deck/deck",
        "contract": "CONTRACT.md",
        "required": "script/stream_deck/deck_contract",
        "manifest": "manifest/git_manifest_erplibre_streamdeck_deck.xml",
    },
    {
        "label": "Stream Deck games",
        "path": "script/stream_deck/games",
        "contract": "CONTRACT.md",
        "required": "script/stream_deck/games_contract",
        "manifest": "manifest/git_manifest_streamdeck_game.xml",
    },
    {
        "label": "Mobile",
        "path": "mobile/erplibre_home_mobile",
        "package_json": "package.json",
        "manifest": "manifest/git_manifest_mobile_home.xml",
    },
)

_CONTRAT = re.compile(r"^\*\*Contract version: (\d+\.\d+)\*\*$", re.M)
_VERSION = re.compile(r"\d+\.\d+")
_SHA = re.compile(r"[0-9a-f]{40}")


def _lire(chemin):
    try:
        with open(chemin, encoding="utf-8") as fichier:
            return fichier.read()
    except (OSError, UnicodeDecodeError):
        return None


def read_contract(chemin):
    """La version « X.Y » de la ligne « **Contract version: X.Y** » de
    `chemin`, ou None quand le fichier manque ou n'en porte pas exactement
    une — la règle de deck_contract_cloned dans erplibre_home_settings.sh."""
    texte = _lire(chemin)
    trouvees = _CONTRAT.findall(texte or "")
    return trouvees[0] if len(trouvees) == 1 else None


def read_required(chemin):
    """La version « X.Y » qu'un fichier `*_contract` du checkout exige, ou
    None quand il manque ou porte autre chose."""
    texte = (_lire(chemin) or "").strip()
    return texte if _VERSION.fullmatch(texte) else None


def read_package_version(chemin):
    """Le champ « version » d'un package.json, ou None."""
    try:
        version = json.loads(_lire(chemin) or "").get("version")
    except (ValueError, AttributeError):
        return None
    return version if isinstance(version, str) and version else None


def read_freeze(manifeste, chemin_projet):
    """Le « freeze-revision » du projet de `manifeste` posé à
    `chemin_projet`, ou None sans gel, sans projet ou sans manifeste
    lisible."""
    try:
        racine = ET.parse(manifeste).getroot()
    except (OSError, ET.ParseError):
        return None
    for projet in racine.iter("project"):
        if projet.get("path") == chemin_projet:
            gel = projet.get("freeze-revision") or ""
            return gel if _SHA.fullmatch(gel) else None
    return None


def contract_ok(clone, exigee):
    """True quand la version `clone` remplit `exigee` : même MAJEURE,
    MINEURE au moins égale (deck_contract_ok)."""
    maj_c, min_c = (int(x) for x in clone.split("."))
    maj_e, min_e = (int(x) for x in exigee.split("."))
    return maj_c == maj_e and min_c >= min_e


def _git(args, cwd):
    """(sortie, code) d'une commande git en lecture seule ; code 124 sur un
    délai dépassé, 127 sans git. Ne lève jamais. safe.directory=* lit aussi
    un clone dont le compte n'est pas le propriétaire, comme
    repo_state.OPTIONS_GIT."""
    env = dict(os.environ, GIT_OPTIONAL_LOCKS="0", GIT_TERMINAL_PROMPT="0")
    try:
        fait = subprocess.run(
            ["git", *args],
            cwd=cwd,
            capture_output=True,
            text=True,
            errors="replace",
            timeout=DELAI,
            env=env,
        )
    except subprocess.TimeoutExpired:
        return "", 124
    except (OSError, subprocess.SubprocessError):
        return "", 127
    return fait.stdout, fait.returncode


def git_head(chemin):
    """Le commit complet du HEAD du clone `chemin`, ou None.

    La racine que git rend doit être `chemin` lui-même : un dossier sans
    dépôt propre répondrait sinon par le HEAD d'ERPLibre, son parent. Le
    « .git » d'un clone de git-repo est un lien vers .repo/projects ; git
    le suit."""
    if not os.path.isdir(chemin):
        return None
    sortie, code = _git(["rev-parse", "--show-toplevel", "HEAD"], chemin)
    lignes = sortie.splitlines()
    if code or len(lignes) < 2:
        return None
    if os.path.realpath(lignes[0]) != os.path.realpath(chemin):
        return None
    head = lignes[1].strip()
    return head if _SHA.fullmatch(head) else None


def freeze_state(chemin, head, gel):
    """La position de `head` par rapport au commit gelé `gel` : « frozen »,
    « ahead of freeze » (le gel est un ancêtre de HEAD), « behind freeze »,
    « diverged from freeze », « freeze commit not in clone », ou « freeze
    state unknown » quand git échoue (délai, git absent, refus).

    Dans un clone tronqué, l'ancêtre commun peut être sous la coupe : deux
    commits qui semblent divergents s'y lisent « freeze state unknown »,
    comme l'alignement « indetermine » de repo_state.ecart_gel."""
    if head == gel:
        return "frozen"
    # 124 et 127 sont ceux de _git : un délai ou git absent ne dit rien du
    # commit. Tout autre refus de « cat-file -e » dit qu'il manque.
    _sortie, code = _git(["cat-file", "-e", f"{gel}^{{commit}}"], chemin)
    if code in (124, 127):
        return "freeze state unknown"
    if code:
        return "freeze commit not in clone"
    _sortie, code = _git(["merge-base", "--is-ancestor", gel, head], chemin)
    if code == 0:
        return "ahead of freeze"
    if code != 1:
        return "freeze state unknown"
    _sortie, code = _git(["merge-base", "--is-ancestor", head, gel], chemin)
    if code == 0:
        return "behind freeze"
    if code != 1:
        return "freeze state unknown"
    sortie, code = _git(["rev-parse", "--is-shallow-repository"], chemin)
    if code or sortie.strip() != "false":
        return "freeze state unknown"
    return "diverged from freeze"


def contract_at(chemin, sha, fichier="CONTRACT.md"):
    """La version « X.Y » du `fichier` du clone `chemin` au commit `sha`
    (read_contract sur « git show sha:fichier »), ou None quand git ne le
    rend pas ou qu'il n'en porte pas exactement une. L'arbre de travail
    n'est pas lu : c'est la version que le gel livre."""
    sortie, code = _git(["show", f"{sha}:{fichier}"], chemin)
    if code:
        return None
    trouvees = _CONTRAT.findall(sortie)
    return trouvees[0] if len(trouvees) == 1 else None


# Les verdicts de pins_off_freeze.
PIN_BELOW = "below"  # même MAJEURE, MINEURE gelée plus haute : à monter
PIN_ABOVE = "above"  # le gel livre moins que ce que l'épingle exige
PIN_MAJOR = "major"  # MAJEURE différente : ERPLibre doit être adapté


def pins_off_freeze(racine="."):
    """Les composants de COMPONENTS dont l'épingle `*_contract` ne dit pas
    la version du contrat que leur commit gelé livre, dans leur ordre.

    Chaque élément est un dict : « label », « path » (le clone),
    « required » (le fichier d'épingle, relatif à `racine`), « pin »,
    « frozen » (le contrat au « freeze-revision » du manifeste),
    « freeze » et « verdict » : PIN_BELOW quand l'épingle a la même
    MAJEURE et une MINEURE plus basse, la seule que monter suffit à
    corriger ; PIN_ABOVE quand le gel livre une MINEURE plus basse que
    l'épingle (contract_ok refuserait le clone gelé) ; PIN_MAJOR quand
    les MAJEURES diffèrent. Un composant sans épingle lisible, sans gel ou
    dont le clone ne rend pas le contrat gelé n'est pas jugé."""
    ecarts = []
    for composant in COMPONENTS:
        if not composant.get("required"):
            continue
        epingle = read_required(os.path.join(racine, composant["required"]))
        gel = read_freeze(
            os.path.join(racine, composant["manifest"]), composant["path"]
        )
        chemin = os.path.join(racine, composant["path"])
        if not epingle or not gel or not os.path.isdir(chemin):
            continue
        gelee = contract_at(chemin, gel, composant["contract"])
        if not gelee or gelee == epingle:
            continue
        maj_g, min_g = (int(x) for x in gelee.split("."))
        maj_e, min_e = (int(x) for x in epingle.split("."))
        if maj_g != maj_e:
            verdict = PIN_MAJOR
        elif min_g > min_e:
            verdict = PIN_BELOW
        else:
            verdict = PIN_ABOVE
        ecarts.append(
            {
                "label": composant["label"],
                "path": composant["path"],
                "required": composant["required"],
                "pin": epingle,
                "frozen": gelee,
                "freeze": gel,
                "verdict": verdict,
            }
        )
    return ecarts


def gnome_state(clone, uuid, home):
    """Ce que GNOME Shell voit de l'extension `uuid` sous `home` : posée
    depuis ce clone, depuis un autre chemin, ou absente."""
    pose = os.path.join(home, GNOME_EXTENSIONS_DIR, uuid)
    if not os.path.isdir(pose):
        return "not installed in GNOME Shell"
    if os.path.realpath(pose) == os.path.realpath(clone):
        return "installed in GNOME Shell"
    return f"GNOME Shell loads it from {os.path.realpath(pose)}"


def component_line(racine, composant, home=None):
    """La ligne de `make version` pour `composant`, un élément de
    COMPONENTS, dans le checkout `racine`."""
    relatif = composant["path"]
    chemin = os.path.join(racine, relatif)
    titre = f"{composant['label']} ({relatif}): "

    if composant.get("package_json"):
        version = read_package_version(
            os.path.join(chemin, composant["package_json"])
        )
    else:
        version = read_contract(os.path.join(chemin, composant["contract"]))
    head = git_head(chemin)
    if head is None and version is None:
        return titre + "not installed"

    texte = f"v{version or '?'}"
    texte += f".{head[:7]}" if head else " (not a git clone)"

    details = []
    if composant.get("required"):
        exigee = read_required(os.path.join(racine, composant["required"]))
        if exigee:
            if version and not contract_ok(version, exigee):
                details.append(f"requires {exigee}: incompatible")
            else:
                details.append(f"requires {exigee}")
    gel = read_freeze(os.path.join(racine, composant["manifest"]), relatif)
    if gel and head:
        details.append(freeze_state(chemin, head, gel))
    if composant.get("gnome_uuid"):
        details.append(
            gnome_state(
                chemin,
                composant["gnome_uuid"],
                home if home is not None else os.path.expanduser("~"),
            )
        )
    if details:
        texte += f" ({', '.join(details)})"
    return titre + texte


def component_lines(racine=".", home=None):
    """Les lignes de tous les composants de COMPONENTS, dans l'ordre."""
    return [component_line(racine, c, home) for c in COMPONENTS]


def log_versions(logger=None, racine=".", home=None):
    """Écrit le bloc « ERPLibre Home components: » sur `logger`."""
    logger = logger or logging.getLogger(__name__)
    logger.info("ERPLibre Home components:")
    for ligne in component_lines(racine, home):
        logger.info(f"\t{ligne}")


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO, format="%(message)s")
    log_versions()
