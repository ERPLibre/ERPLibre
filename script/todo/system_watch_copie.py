#!/usr/bin/env python3
# © 2026 TechnoLibre (http://www.technolibre.ca)
# License AGPL-3.0 or later (http://www.gnu.org/licenses/agpl)
"""La copie figée de la surveillance : un programme Python autonome, généré
depuis le dépôt, que le minuteur systemd utilisateur lance sans le venv ni
le dépôt.

generer() assemble, dans l'ordre : une en-tête de commentaires (version,
date, sha256 du code, langue), les imports de la bibliothèque standard, les
textes i18n figés dans les deux langues (TEXTES), le code des noms de COPIE
— fonctions par inspect.getsource, constantes par leur texte dans le module
—, le dictionnaire GENERATION (langue, terminal, checkout), puis l'appel de
main().

Le sha256 porte sur tout ce que le code du dépôt détermine : imports,
textes, sources de COPIE et appel final. Il ignore ce qui dépend de la
génération (version, date, langue, terminal, checkout) : sha_source()
le recalcule sur le dépôt actuel sans générer, et perimee() compare les
deux, plus la langue de l'en-tête à celle de TODO, et vérifie que le
checkout et le terminal de GENERATION existent encore.

main() fait partie de la copie : il n'emploie que des noms que la copie
définit, importés ici sous leur nom nu pour qu'il tourne aussi depuis le
dépôt.
"""

import argparse
import ast
import hashlib
import inspect
import os
import re
import shutil
import subprocess
import sys
import time
from datetime import date

from script.todo import (  # noqa: F401
    system_crash,
    system_fd,
    system_io,
    system_watch,
    todo_i18n,
)
from script.todo.system_fd import _lire
from script.todo.system_watch import (
    action,
    executer,
    lire_reglages,
    normaliser_reglages,
    notifier_bureau,
)

ENTETE = "# ERPLibre system watch — généré, ne pas éditer"
LICENCE = (
    "# © 2026 TechnoLibre (http://www.technolibre.ca)",
    "# License AGPL-3.0 or later (http://www.gnu.org/licenses/agpl)",
)

# Les imports de la copie : la bibliothèque standard seulement.
IMPORTS = (
    "import argparse",
    "import errno",
    "import html",
    "import json",
    "import os",
    "import re",
    "import shlex",
    "import shutil",
    "import signal",
    "import subprocess",
    "import sys",
    "import tempfile",
    "import time",
    "from datetime import datetime",
    "from email.message import EmailMessage",
)

# Les terminaux du bouton « Ouvrir TODO », par préférence : le nom à
# chercher sur PATH, puis ce qui précède la commande à lancer.
TERMINAUX = (
    ("xdg-terminal-exec", ()),
    ("kgx", ("--",)),
    ("ptyxis", ("--",)),
    ("gnome-terminal", ("--",)),
    ("konsole", ("-e",)),
    ("xterm", ("-e",)),
)

# Le checkout qui génère la copie : la racine du dépôt.
RACINE = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

# Les noms que system_watch emprunte au dépôt (REPRIS) et ceux dont ils
# dépendent dans leur module, dans un ordre où chaque constante ne lit que
# des noms déjà définis. Un nom ne se recopie qu'une fois : _entier vient
# de system_crash, dont lister() l'appelle avec une seule valeur.
DEPENDANCES = (
    ("system_fd", "lire_stat"),
    ("system_fd", "lire_limites"),
    ("system_fd", "_lire"),
    ("system_fd", "compter_stdlib"),
    ("system_fd", "_uid"),
    ("system_fd", "tendance"),
    ("system_fd", "soft_minimale"),
    ("system_fd", "soft_suggeree"),
    ("system_io", "pression"),
    ("system_crash", "_DELAI_LECTURE"),
    ("system_crash", "_MICRO"),
    ("system_crash", "_UNITES"),
    ("system_crash", "_RE_TAILLE"),
    ("system_crash", "nom_signal"),
    ("system_crash", "_numero_signal"),
    ("system_crash", "_entier"),
    ("system_crash", "_entree"),
    ("system_crash", "_depuis_json"),
    ("system_crash", "_octets"),
    ("system_crash", "_depuis_texte"),
    ("system_crash", "_lancer"),
    ("system_crash", "_option_refusee"),
    ("system_crash", "_aucun"),
    ("system_crash", "lister"),
)

# Les fonctions de ce module qui entrent dans la copie.
PROGRAMME = (
    ("system_watch_copie", "chemins_surveillance"),
    ("system_watch_copie", "main"),
)

# Les clés de todo_i18n.TRANSLATIONS que la surveillance affiche : titres
# et corps des notifications, libellé du bouton, lignes de stdout.
CLES_I18N = tuple(dict.fromkeys(system_watch.CLES))

# L'appel final de la copie.
APPEL = (
    'if __name__ == "__main__":\n'
    "    sys.exit(\n"
    "        main(sys.argv[1:], os.path.abspath(__file__), GENERATION,"
    " TEXTES)\n"
    "    )\n"
)

_RE_SHA = re.compile(r"[0-9a-f]{64}")


def _module(nom):
    return sys.modules["script.todo." + nom]


def _index(module):
    """(arbre, lignes) du source du module : son AST et ses lignes, fin de
    ligne comprise."""
    source = inspect.getsource(module)
    return ast.parse(source), source.splitlines(keepends=True)


def _noms_de_premier_niveau(module):
    """Les noms que le module définit au premier niveau, dans l'ordre :
    fonctions et assignations d'un seul nom. Docstring et imports sont
    sautés ; toute autre instruction lève ValueError, pour qu'une forme
    que la copie ne sait pas recopier ne passe pas inaperçue."""
    arbre, _ = _index(module)
    noms = []
    for noeud in arbre.body:
        if isinstance(noeud, (ast.Import, ast.ImportFrom)):
            continue
        if isinstance(noeud, ast.Expr) and isinstance(noeud.value, ast.Constant):
            continue
        if isinstance(noeud, ast.FunctionDef):
            noms.append(noeud.name)
            continue
        if (
            isinstance(noeud, ast.Assign)
            and len(noeud.targets) == 1
            and isinstance(noeud.targets[0], ast.Name)
        ):
            noms.append(noeud.targets[0].id)
            continue
        raise ValueError(
            "%s:%d: instruction non recopiable" % (module.__name__, noeud.lineno)
        )
    return noms


# Les noms recopiés, dans l'ordre de la copie : les emprunts au dépôt, tout
# system_watch, puis le programme lui-même.
COPIE = (
    DEPENDANCES
    + tuple(("system_watch", nom) for nom in _noms_de_premier_niveau(system_watch))
    + PROGRAMME
)


def _source(index, module_nom, nom):
    """Le code du nom `nom` du module : inspect.getsource pour une
    fonction, lu sur l'objet actuel du module ; pour une constante, les
    lignes de son assignation, avec les lignes de commentaire qui la
    précèdent immédiatement."""
    module = _module(module_nom)
    if module_nom not in index:
        index[module_nom] = _index(module)
    arbre, lignes = index[module_nom]
    for noeud in arbre.body:
        if isinstance(noeud, ast.FunctionDef) and noeud.name == nom:
            return inspect.getsource(getattr(module, nom))
        if (
            isinstance(noeud, ast.Assign)
            and len(noeud.targets) == 1
            and isinstance(noeud.targets[0], ast.Name)
            and noeud.targets[0].id == nom
        ):
            debut = noeud.lineno - 1
            while debut > 0 and lignes[debut - 1].lstrip().startswith("#"):
                debut -= 1
            return "".join(lignes[debut : noeud.end_lineno])
    raise KeyError("%s.%s" % (module_nom, nom))


def _textes():
    """L'assignation TEXTES : {clé: {fr, en}} pour chaque clé de CLES_I18N
    présente dans TRANSLATIONS. Une clé absente n'y est pas : la copie
    affiche alors la clé, qui est le texte anglais."""
    lignes = ["TEXTES = {"]
    for cle in CLES_I18N:
        entree = todo_i18n.TRANSLATIONS.get(cle)
        if not isinstance(entree, dict):
            continue
        lignes.append(
            "    %r: {'fr': %r, 'en': %r},"
            % (cle, entree.get("fr") or cle, entree.get("en") or cle)
        )
    lignes.append("}")
    return "\n".join(lignes)


def _code():
    """Les morceaux du code de la copie, sans en-tête ni GENERATION :
    imports, textes, puis chaque nom de COPIE."""
    index = {}
    morceaux = ["\n".join(IMPORTS), _textes()]
    for module_nom, nom in COPIE:
        morceaux.append(_source(index, module_nom, nom).rstrip("\n"))
    return morceaux


def _sha(morceaux):
    texte = "\n\n\n".join(morceaux) + "\n\n\n" + APPEL
    return hashlib.sha256(texte.encode("utf-8")).hexdigest()


def sha_source():
    """Le sha256 du code qu'une copie générée maintenant porterait."""
    return _sha(_code())


def choisir_terminal(which=shutil.which):
    """L'argv qui précède la commande à lancer dans un terminal : le
    premier de TERMINAUX trouvé par `which`, en chemin absolu, suivi de son
    séparateur. None si aucun n'est présent."""
    for nom, suite in TERMINAUX:
        chemin = which(nom)
        if chemin:
            return [chemin] + list(suite)
    return None


def _une_ligne(valeur):
    return "".join(c for c in str(valeur) if c.isprintable())


def generer(version, langue, which=shutil.which, checkout=RACINE, date=None):
    """Le texte de la copie autonome. `langue` (fr ou en) est la langue de
    ses textes ; le terminal du bouton se choisit maintenant, par
    choisir_terminal(which), et `checkout` est le dépôt qu'il ouvre.
    `date` vaut par défaut la date du jour, en AAAA-MM-JJ."""
    if langue not in ("fr", "en"):
        raise ValueError(langue)
    morceaux = _code()
    entete = [
        ENTETE,
        "# version: %s" % _une_ligne(version),
        "# date: %s" % _une_ligne(date or _aujourdhui()),
        "# source-sha256: %s" % _sha(morceaux),
        "# langue: %s" % langue,
    ] + list(LICENCE)
    generation = {
        "langue": langue,
        "terminal": choisir_terminal(which),
        "checkout": checkout,
    }
    return (
        "\n".join(entete)
        + "\n\n"
        + "\n\n\n".join(morceaux)
        + "\n\n\nGENERATION = %r\n\n\n" % (generation,)
        + APPEL
    )


def _aujourdhui():
    return date.today().isoformat()


def lire_entete(texte):
    """{version, date, sha, langue} de l'en-tête d'une copie, ou None si
    le texte n'en est pas une : première ligne ENTETE, puis des lignes
    « # clé: valeur » dont source-sha256 (64 chiffres hexadécimaux) et
    langue."""
    if not isinstance(texte, str):
        return None
    lignes = texte.splitlines()
    if not lignes or lignes[0] != ENTETE:
        return None
    champs = {}
    for ligne in lignes[1:20]:
        if not ligne.startswith("# "):
            break
        cle, sep, valeur = ligne[2:].partition(": ")
        if sep:
            champs.setdefault(cle, valeur.strip())
    sha = champs.get("source-sha256", "")
    if not _RE_SHA.fullmatch(sha) or not champs.get("langue"):
        return None
    return {
        "version": champs.get("version"),
        "date": champs.get("date"),
        "sha": sha,
        "langue": champs["langue"],
    }


def lire_generation(texte):
    """Le dict GENERATION d'une copie, lu par ast.literal_eval sur sa
    ligne « GENERATION = … », ou None s'il manque ou ne se lit pas."""
    for ligne in (texte or "").splitlines():
        if not ligne.startswith("GENERATION = "):
            continue
        try:
            valeur = ast.literal_eval(ligne[len("GENERATION = ") :])
        except (ValueError, SyntaxError, MemoryError, RecursionError):
            return None
        return valeur if isinstance(valeur, dict) else None
    return None


def _executable(chemin):
    return (
        isinstance(chemin, str)
        and os.path.isfile(chemin)
        and os.access(chemin, os.X_OK)
    )


def perimee(texte_installe):
    """Vrai si la copie installée n'est plus ce que le dépôt générerait :
    en-tête illisible, sha différent de sha_source(), ou langue différente
    de la langue actuelle de TODO. Vrai aussi quand l'environnement gravé
    dans GENERATION a changé : GENERATION illisible, checkout sans
    todo.sh (déplacé ou effacé), ou terminal du bouton qui n'est plus un
    fichier exécutable. Sans terminal à la génération, pas de bouton :
    rien à vérifier de ce côté."""
    entete = lire_entete(texte_installe)
    if entete is None:
        return True
    if entete["sha"] != sha_source() or entete["langue"] != todo_i18n.get_lang():
        return True
    generation = lire_generation(texte_installe)
    if generation is None:
        return True
    checkout = generation.get("checkout")
    if not (
        isinstance(checkout, str) and os.path.isfile(os.path.join(checkout, "todo.sh"))
    ):
        return True
    terminal = generation.get("terminal")
    if terminal and not (isinstance(terminal, list) and _executable(terminal[0])):
        return True
    return False


# --- Le programme de la copie ----------------------------------------------


def chemins_surveillance(environ):
    """{etat, reglages} : $XDG_STATE_HOME/erplibre/system_watch.json et
    $XDG_CONFIG_HOME/erplibre/system_watch.conf. Une variable absente,
    vide ou relative prend son défaut sous $HOME, ~/.local/state ou
    ~/.config."""
    home = environ.get("HOME") or os.path.expanduser("~")
    etat = environ.get("XDG_STATE_HOME") or ""
    if not os.path.isabs(etat):
        etat = os.path.join(home, ".local", "state")
    config = environ.get("XDG_CONFIG_HOME") or ""
    if not os.path.isabs(config):
        config = os.path.join(home, ".config")
    return {
        "etat": os.path.join(etat, "erplibre", "system_watch.json"),
        "reglages": os.path.join(config, "erplibre", "system_watch.conf"),
    }


def main(
    argv,
    copie,
    generation,
    textes,
    environ=None,
    lancer=subprocess.run,
    proc="/proc",
    maintenant=None,
):
    """Le point d'entrée de la copie ; rend son code de sortie.

    --once fait un passage par executer(), avec --verbose (résumé) et
    --dry-run (ni état ni notification). --action FICHIER est le mode du
    bouton, lancé par systemd-run. Sans l'un des deux, argparse refuse et
    sort en 2.

    Les chemins viennent de chemins_surveillance(environ), le boot_id de
    <proc>/sys/kernel/random/boot_id. Des réglages illisibles passent à
    executer() le défaut et reglages_lisibles faux : il reprend la
    dernière lecture réussie, gardée dans l'état. La langue de la copie
    (generation["langue"]) l'emporte sur celle des réglages. Le bouton
    « Ouvrir TODO » relance `copie` par l'interpréteur courant ; il
    n'existe que si la génération a trouvé un terminal et un checkout."""
    analyseur = argparse.ArgumentParser(
        prog="system_watch.py", description="ERPLibre system watch"
    )
    mode = analyseur.add_mutually_exclusive_group(required=True)
    mode.add_argument("--once", action="store_true", help="run one pass")
    mode.add_argument("--action", metavar="FILE", help="show the critical notification")
    analyseur.add_argument("--verbose", action="store_true")
    analyseur.add_argument("--dry-run", action="store_true")
    args = analyseur.parse_args(argv)
    if args.action:
        langue = generation.get("langue")
        return action(
            args.action,
            lancer,
            textes=textes,
            langue=langue if langue in ("fr", "en") else "fr",
        )
    environ = os.environ if environ is None else environ
    chemins = chemins_surveillance(environ)
    terminal = generation.get("terminal")
    checkout = generation.get("checkout")
    if terminal and checkout:
        chemins["action"] = {
            "python": sys.executable,
            "copie": copie,
            "terminal": list(terminal),
            "checkout": checkout,
        }
    reglages, lisibles = lire_reglages(chemins["reglages"])
    if reglages is None:
        reglages = normaliser_reglages({})
    if generation.get("langue") in ("fr", "en"):
        reglages["langue"] = generation["langue"]
    boot_id = _lire(os.path.join(proc, "sys", "kernel", "random", "boot_id"))
    return executer(
        chemins,
        reglages,
        lancer,
        lambda urgence, titre, corps: notifier_bureau(urgence, titre, corps, lancer),
        time.time() if maintenant is None else maintenant,
        (boot_id or "").strip(),
        dry_run=args.dry_run,
        reglages_lisibles=lisibles,
        textes=textes,
        verbeux=args.verbose,
        proc=proc,
    )
