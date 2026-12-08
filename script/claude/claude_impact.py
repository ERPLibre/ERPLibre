#!/usr/bin/env python3
# © 2026 TechnoLibre (http://www.technolibre.ca)
# License AGPL-3.0 or later (http://www.gnu.org/licenses/agpl)
"""Ce qu'une branche rend périmé dans la documentation des agents.

La documentation des agents — le CORPUS — est l'ensemble des fichiers
SUIVIS à HEAD parmi :

- tout ``.claude/**`` : skills, ``ERPLIBRE.md`` des skills d'Odoo, règles,
  agents, commandes, rappel de session, et ``settings.json``, dont les
  hooks lancent des scripts du dépôt ;
- ``CLAUDE.md`` ;
- ``conf/template_claude_commands_*.md``.

Un fichier non suivi n'est jamais lu : le texte des skills ``odoo-*`` est
une copie amont que git ignore. Le corpus se lit dans l'objet git de HEAD,
pas dans l'arbre de travail.

La comparaison porte sur ``base..HEAD``, les commits seuls. La base vaut
``git merge-base HEAD <ref>``, où ``<ref>`` est ``--base``, à défaut
``origin/master``, à défaut ``master`` : le travail fusionné sur ``<ref>``
après la fourche n'est jamais attribué à la branche.
Les changements retenus sont ceux du dépôt hors corpus, moins ``test/``,
``long_test/``, ``tasks/``, ``private/``, ``CHANGELOG*`` et les paires
générées ``X.md`` / ``X.fr.md`` d'un ``X.base.md``. Le rapport a cinq
sections :

a. PÉRIMÉ — un chemin supprimé ou renommé que le corpus cite encore ;
b. MODIFIÉ ET CITÉ — un chemin modifié que le corpus cite ;
c. NOUVEAU, CITÉ NULLE PART — un point d'entrée ajouté qu'aucun fichier
   du corpus ne nomme, avec les fichiers du corpus qui citent son
   répertoire, les passages qui le nomment en mots et ceux qui citent les
   scripts qu'il appelle. Un ``.py`` en est un s'il porte une garde
   ``__main__``, ou un shebang sans qu'un autre fichier l'importe ; un
   ``.sh``, shebang ou non, si aucun script ni Makefile suivi ne le source ;
d. CIBLES MAKE — retirées mais citées, ajoutées mais citées nulle part ;
e. CORPUS DÉJÀ TOUCHÉ par la branche.

Une citation est le chemin complet, précédé ou non de ``./`` ou d'une
variable shell qui nomme la racine (``$CLAUDE_PROJECT_DIR/`` des hooks),
le nom nu d'un ``.py`` ou d'un ``.sh`` quand aucun autre fichier suivi ne
le porte, ou le module pointé d'un ``.py`` (``script.todo.todo_i18n``). Un
``X.base.md`` vaut aussi pour ses ``X.md`` et ``X.fr.md``. Un ``Makefile``
se juge comme tout chemin dans a et b, et par ses cibles dans d : une
cible retirée est citée par ``make <cible>`` en position de commande ou
par son nom seul entre accents graves ; une cible ajoutée l'est par son nom
n'importe où.

Codes de sortie : 0 rien à relire dans a à d, 1 des passages à relire,
2 usage ou échec de git. Le script ne modifie rien.

    python3 script/claude/claude_impact.py [--base REF] [-C CHEMIN] [--json]
"""

import argparse
import json
import os
import posixpath
import re
import subprocess
import sys

RACINE = os.path.normpath(
    os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "..")
)
sys.path.insert(0, RACINE)

try:
    from script.todo.todo_i18n import t
except Exception:  # pragma: no cover - repli si i18n indisponible

    def t(key: str) -> str:
        return key


COMMANDE = "python3 script/claude/claude_impact.py"

EXIT_RIEN = 0
EXIT_A_RELIRE = 1
EXIT_USAGE = 2

# Citations affichées par constat en mode texte ; --json les rend toutes.
LIMITE_DEFAUT = 10
# Largeur d'une ligne citée en mode texte.
LARGEUR_CITATION = 110

TEMPLATES = re.compile(r"^conf/template_claude_commands_[^/]+\.md$")
MAKEFILE = re.compile(r"^(?:Makefile|conf/make\.[^/]+\.Makefile)$")
# Une ligne « cible: » d'un Makefile ; « VAR := x » n'en est pas une.
CIBLE_DEFINIE = re.compile(r"^([A-Za-z_][\w.-]*)\s*:(?!=)", re.MULTILINE)
GARDE_MAIN = re.compile(r"^if\s+__name__\s*==\s*[\"']__main__[\"']", re.MULTILINE)
# Avant une citation : ni lettre, ni chemin plus long dont elle serait la fin.
AVANT = r"(?<![\w/.-])"
# Après : ni suite du nom, ni extension ; un point final de phrase passe.
APRES = r"(?![\w/-]|\.\w)"
# Devant un chemin relatif à la racine : « ./ » ou une variable shell,
# « $CLAUDE_PROJECT_DIR/ » ou « ${CLAUDE_PROJECT_DIR}/ » dans un hook.
PREFIXE = r"(?:\./|\$\{?[A-Za-z_]\w*\}?/)?"
# « . chemin » ou « source chemin » en tête de commande : le fichier sourcé.
SOURCE = re.compile(
    r"(?:^|[;&|])\s*(?:\.|source)\s+[\"']?([^\s\"';&|)]+)", re.MULTILINE
)


class ErreurGit(Exception):
    """Un appel à git a échoué ; le message dit quoi taper."""


def git(depot, *args, entree=None):
    """La sortie texte de ``git -C depot args`` ; lève ErreurGit sinon."""
    try:
        fait = subprocess.run(
            ["git", "-C", depot, *args],
            input=entree,
            capture_output=True,
            text=True,
        )
    except OSError as erreur:
        raise ErreurGit(str(erreur)) from None
    if fait.returncode != 0:
        raise ErreurGit(
            "git %s: %s" % (" ".join(args), fait.stderr.strip() or fait.returncode)
        )
    return fait.stdout


def existe(depot, ref):
    """Vrai si ``ref`` désigne un commit de ``depot``."""
    try:
        git(depot, "rev-parse", "--verify", "--quiet", ref + "^{commit}")
    except ErreurGit:
        return False
    return True


def resoudre_base(depot, base):
    """``(commit, source)`` de la base : la fourche de HEAD d'avec --base,
    ou d'avec origin/master, ou d'avec master. Lève ErreurGit sans aucune
    des trois."""
    if base:
        if not existe(depot, base):
            raise ErreurGit(
                t(
                    "Unknown revision: {ref}. Check it with: git rev-parse --verify {ref}"
                ).format(ref=base)
            )
        refs = (base,)
    else:
        refs = ("origin/master", "master")
    for ref in refs:
        if existe(depot, ref):
            commit = git(depot, "merge-base", "HEAD", ref).strip()
            return commit, t("merge-base of HEAD and {ref}").format(ref=ref)
    raise ErreurGit(
        t("Neither origin/master nor master exists. Name the base: {command}").format(
            command=COMMANDE + " --base <ref>"
        )
    )


def fichiers_suivis(depot, rev):
    """Les chemins suivis à ``rev``."""
    sortie = git(depot, "ls-tree", "-r", "-z", "--name-only", rev)
    return [chemin for chemin in sortie.split("\0") if chemin]


def lire_blobs(depot, rev, chemins):
    """``{chemin: texte}`` des fichiers de ``rev``, en un seul appel à git.

    ``git cat-file --batch`` rend pour chaque objet un en-tête
    « <sha> <type> <taille> » puis ``taille`` octets ; le flux se lit donc
    en octets, et chaque contenu se décode ensuite, les octets invalides
    remplacés.
    """
    if not chemins:
        return {}
    entree = "".join("%s:%s\n" % (rev, chemin) for chemin in chemins).encode()
    try:
        fait = subprocess.run(
            ["git", "-C", depot, "cat-file", "--batch"],
            input=entree,
            capture_output=True,
        )
    except OSError as erreur:
        raise ErreurGit(str(erreur)) from None
    if fait.returncode != 0:
        raise ErreurGit("git cat-file --batch: %s" % fait.stderr.decode().strip())
    flux, position, textes = fait.stdout, 0, {}
    for chemin in chemins:
        fin_entete = flux.index(b"\n", position)
        entete = flux[position:fin_entete].split()
        position = fin_entete + 1
        if len(entete) < 3 or entete[1] == b"missing":
            continue
        taille = int(entete[2])
        textes[chemin] = flux[position : position + taille].decode("utf-8", "replace")
        position += taille + 1
    return textes


def changements(depot, base, head):
    """``[(statut, ancien, nouveau)]`` de ``git diff --name-status -M``.

    Le statut est réduit à sa lettre : A, M, D ou R. Un changement de type
    compte comme une modification. Pour A et M, ``ancien`` vaut ``nouveau``.
    """
    sortie = git(depot, "diff", "--name-status", "-M", "-z", base, head)
    champs = [champ for champ in sortie.split("\0") if champ]
    resultat, i = [], 0
    while i < len(champs):
        lettre = champs[i][0]
        if lettre in "RC":
            ancien, nouveau = champs[i + 1], champs[i + 2]
            i += 3
            resultat.append(
                ("R", ancien, nouveau) if lettre == "R" else ("A", nouveau, nouveau)
            )
            continue
        chemin = champs[i + 1]
        i += 2
        resultat.append(("M" if lettre == "T" else lettre, chemin, chemin))
    return resultat


def est_corpus(chemin):
    """Vrai si ``chemin`` appartient à la documentation des agents."""
    return (
        chemin == "CLAUDE.md"
        or chemin.startswith(".claude/")
        or bool(TEMPLATES.match(chemin))
    )


def paire_generee(chemin, suivis):
    """Vrai si ``chemin`` est ``X.md`` ou ``X.fr.md`` d'un ``X.base.md``
    suivi : mmg l'écrit, c'est la source qui compte."""
    for suffixe in (".fr.md", ".md"):
        if chemin.endswith(suffixe) and not chemin.endswith(".base.md"):
            return chemin[: -len(suffixe)] + ".base.md" in suivis
    return False


def hors_perimetre(chemin, suivis):
    """Vrai si le changement de ``chemin`` ne peut rien périmer dans le
    corpus : un test, le corpus lui-même, une sortie générée, l'historique
    ou ce qui ne se versionne pas."""
    premier = chemin.split("/", 1)[0]
    return (
        premier in ("test", "long_test", "tasks", "private", ".claude")
        or est_corpus(chemin)
        or posixpath.basename(chemin).startswith("CHANGELOG")
        or paire_generee(chemin, suivis)
    )


def noms_nus(suivis):
    """``{nom: nombre}`` des noms de fichier parmi ``suivis``."""
    compte = {}
    for chemin in suivis:
        nom = posixpath.basename(chemin)
        compte[nom] = compte.get(nom, 0) + 1
    return compte


def formes(chemin, noms, nom_nu=True):
    """Les motifs qui citent ``chemin`` : chemin complet, PREFIXE admis ; nom
    nu d'un ``.py`` ou ``.sh`` que ``noms`` dit unique ; module pointé d'un
    ``.py``. Un ``X.base.md`` vaut aussi pour sa paire générée."""
    textes = [chemin]
    if chemin.endswith(".base.md"):
        racine = chemin[: -len(".base.md")]
        textes += [racine + ".md", racine + ".fr.md"]
    nom = posixpath.basename(chemin)
    if nom_nu and nom != chemin and nom.endswith((".py", ".sh")) and noms.get(nom) == 1:
        textes.append(nom)
    if chemin.endswith(".py") and "/" in chemin:
        textes.append(chemin[:-3].replace("/", "."))
    return [re.compile(AVANT + PREFIXE + re.escape(texte) + APRES) for texte in textes]


def citations(corpus, motifs):
    """``[{file, line, text}]`` des lignes du corpus où un motif répond, une
    entrée par ligne même quand plusieurs motifs y répondent."""
    trouvees = []
    for fichier in sorted(corpus):
        for numero, ligne in enumerate(corpus[fichier].splitlines(), 1):
            if any(motif.search(ligne) for motif in motifs):
                trouvees.append(
                    {"file": fichier, "line": numero, "text": ligne.strip()}
                )
    return trouvees


def point_d_entree(chemin, texte, importes, sources):
    """Vrai si ``chemin`` se lance : ``.sh`` qu'aucun fichier ne source,
    ``.py`` à garde ``__main__``, ou à shebang sans qu'un autre fichier
    l'importe. ``importes`` et ``sources`` sont des noms de module et de
    fichier, sans répertoire."""
    shebang = texte.startswith("#!")
    if chemin.endswith(".sh"):
        return posixpath.basename(chemin) not in sources
    if not chemin.endswith(".py"):
        return False
    if GARDE_MAIN.search(texte):
        return True
    return shebang and posixpath.basename(chemin)[:-3] not in importes


def modules_importes(textes):
    """Les noms de module qu'un ``import`` ou un ``from … import`` nomme dans
    ``textes`` : le dernier segment de chaque nom pointé, et chaque nom
    importé d'un paquet."""
    noms = set()
    for texte in textes:
        for ligne in texte.splitlines():
            ligne = ligne.strip()
            trouve = re.match(r"from\s+([\w.]+)\s+import\s+(.+)", ligne)
            if trouve:
                noms.add(trouve.group(1).rsplit(".", 1)[-1])
                noms.update(re.findall(r"\w+", trouve.group(2)))
                continue
            trouve = re.match(r"import\s+(.+)", ligne)
            if trouve:
                for partie in trouve.group(1).split(","):
                    mots = partie.split()
                    if mots:
                        noms.add(mots[0].rsplit(".", 1)[-1])
    return noms


def fichiers_sources(textes):
    """Les noms de fichier, sans répertoire, que ``textes`` sourcent par
    ``. chemin`` ou ``source chemin`` : des bibliothèques shell, pas des
    points d'entrée."""
    return {
        posixpath.basename(chemin)
        for texte in textes
        for chemin in SOURCE.findall(texte)
    }


def voisins(corpus, chemin):
    """``[{file, count}]`` des fichiers du corpus qui citent le répertoire de
    ``chemin`` ou un fichier qu'il contient, du plus au moins cité."""
    dossier = posixpath.dirname(chemin)
    if not dossier:
        return []
    motif = re.compile(AVANT + PREFIXE + re.escape(dossier) + "/")
    compte = {}
    for fichier, texte in corpus.items():
        n = len(motif.findall(texte))
        if n:
            compte[fichier] = n
    return [
        {"file": fichier, "count": n}
        for fichier, n in sorted(compte.items(), key=lambda kv: (-kv[1], kv[0]))
    ]


def appels(texte, suivis, soi):
    """Les scripts suivis (``.py``, ``.sh``) que nomme ``texte``, hors
    ``soi`` : ce qu'un nouvel outil enchaîne, et que le corpus fait
    peut-être encore enchaîner à la main."""
    noms = {
        nom[2:] if nom.startswith("./") else nom
        for nom in re.findall(r"[\w./-]+\.(?:py|sh)\b", texte)
    }
    return sorted(nom for nom in noms if nom in suivis and nom != soi)


def parentes(corpus, chemin):
    """Les lignes du corpus qui nomment l'outil en mots : « db drop »,
    « db-drop » ou « db_drop » pour ``db_drop.py``. Seulement pour un nom
    d'au moins deux mots, un mot seul répondant partout."""
    racine = posixpath.basename(chemin).rsplit(".", 1)[0]
    mots = [mot for mot in re.split(r"[_-]+", racine) if mot]
    if len(mots) < 2:
        return []
    motif = re.compile(
        r"(?<![\w-])" + r"[ _-]".join(re.escape(m) for m in mots) + r"(?![\w-])",
        re.IGNORECASE,
    )
    return citations(corpus, [motif])


def cibles_make(depot, rev, suivis):
    """Les cibles que définissent ``Makefile`` et ``conf/make.*.Makefile`` à
    ``rev``."""
    textes = lire_blobs(depot, rev, [c for c in suivis if MAKEFILE.match(c)])
    cibles = set()
    for texte in textes.values():
        cibles.update(CIBLE_DEFINIE.findall(texte))
    return cibles


def motifs_cible_retiree(cible):
    """Les motifs qui citent une cible make : ``make <cible>`` en position
    de commande (début de ligne, après un accent grave, ``&&``, ``;`` ou un
    invite ``$``), ou le nom seul entre accents graves. Un nom nu en prose
    n'en est pas une citation : « make » et la plupart des cibles sont
    aussi des mots."""
    nom = re.escape(cible)
    return [
        re.compile(
            r"(?:^\s*|`|&&\s*|;\s*|\$\s+)make\s+(?:-n\s+)?" + nom + r"(?![\w-])"
        ),
        re.compile("`" + nom + "`"),
    ]


def analyser(depot, base=None):
    """Le rapport, en dictionnaire prêt pour ``json.dumps``."""
    commit_base, source = resoudre_base(depot, base)
    head = git(depot, "rev-parse", "HEAD").strip()
    nb_commits = int(git(depot, "rev-list", "--count", commit_base + "..HEAD"))
    suivis_head = fichiers_suivis(depot, "HEAD")
    suivis_base = fichiers_suivis(depot, commit_base)
    ensemble_head = set(suivis_head)
    suivis = ensemble_head | set(suivis_base)
    noms_head, noms_base = noms_nus(suivis_head), noms_nus(suivis_base)
    corpus = lire_blobs(depot, "HEAD", [c for c in suivis_head if est_corpus(c)])
    liste = changements(depot, commit_base, "HEAD")

    perimes, cites, nouveaux, touche = [], [], [], []
    ajoutes = [n for s, _a, n in liste if s == "A" and not hors_perimetre(n, suivis)]
    textes_ajoutes = lire_blobs(depot, "HEAD", ajoutes)
    importes = sources = None
    for statut, ancien, nouveau in liste:
        if est_corpus(ancien) or est_corpus(nouveau):
            touche.append({"status": statut, "path": nouveau, "old": ancien})
            continue
        # Un renommage se juge à son ancien chemin, celui que le corpus cite.
        chemin = ancien if statut in "DR" else nouveau
        if hors_perimetre(chemin, suivis):
            continue
        if statut in "DR":
            # Le nom nu reste juste quand un renommage ne change que le
            # répertoire ; il est périmé s'il n'existe plus nulle part.
            nom = posixpath.basename(ancien)
            nu = noms_base.get(nom) == 1 and nom not in noms_head
            trouvees = citations(corpus, formes(ancien, noms_base, nom_nu=nu))
            if trouvees:
                perimes.append(
                    {
                        "path": ancien,
                        "renamed_to": nouveau if statut == "R" else None,
                        "citations": trouvees,
                    }
                )
        elif statut == "M":
            trouvees = citations(corpus, formes(nouveau, noms_head))
            if trouvees:
                cites.append({"path": nouveau, "citations": trouvees})
        elif statut == "A" and nouveau in textes_ajoutes:
            if importes is None:
                importes = modules_importes(
                    lire_blobs(
                        depot, "HEAD", [c for c in suivis_head if c.endswith(".py")]
                    ).values()
                )
                sources = fichiers_sources(
                    lire_blobs(
                        depot,
                        "HEAD",
                        [
                            c
                            for c in suivis_head
                            if c.endswith(".sh") or MAKEFILE.match(c)
                        ],
                    ).values()
                )
            if not point_d_entree(nouveau, textes_ajoutes[nouveau], importes, sources):
                continue
            if citations(corpus, formes(nouveau, noms_head)):
                continue
            appeles = appels(textes_ajoutes[nouveau], ensemble_head, nouveau)
            motifs = [m for appele in appeles for m in formes(appele, noms_head)]
            nouveaux.append(
                {
                    "path": nouveau,
                    "siblings": voisins(corpus, nouveau),
                    "related": parentes(corpus, nouveau),
                    "calls": appeles,
                    "call_passages": citations(corpus, motifs) if motifs else [],
                }
            )

    avant = cibles_make(depot, commit_base, suivis_base)
    apres = cibles_make(depot, "HEAD", suivis_head)
    retirees = []
    for cible in sorted(avant - apres):
        trouvees = citations(corpus, motifs_cible_retiree(cible))
        if trouvees:
            retirees.append({"target": cible, "citations": trouvees})
    texte_corpus = "\n".join(corpus.values())
    ajoutees = [
        cible
        for cible in sorted(apres - avant)
        if not re.search(r"(?<![\w-])" + re.escape(cible) + r"(?![\w-])", texte_corpus)
    ]

    constats = len(perimes) + len(cites) + len(nouveaux) + len(retirees) + len(ajoutees)
    return {
        "base": {"commit": commit_base, "source": source},
        "head": head,
        "commits": nb_commits,
        "files_changed": len(liste),
        "corpus_files": len(corpus),
        "stale": perimes,
        "changed_cited": cites,
        "new_uncited": nouveaux,
        "make_targets": {"removed_cited": retirees, "added_uncited": ajoutees},
        "corpus_touched": touche,
        "findings": constats,
    }


def _ligne_citee(citation):
    texte = citation["text"]
    if len(texte) > LARGEUR_CITATION:
        texte = texte[: LARGEUR_CITATION - 1] + "…"
    return "    %s:%d: %s" % (citation["file"], citation["line"], texte)


def _citations_texte(trouvees, limite):
    lignes = [_ligne_citee(c) for c in (trouvees[:limite] if limite else trouvees)]
    reste = len(trouvees) - len(lignes)
    if reste > 0:
        lignes.append(
            "    " + t("… {count} more (--json lists them all)").format(count=reste)
        )
    return lignes


def rendre_texte(rapport, limite=LIMITE_DEFAUT):
    """Le rapport en texte, une section par constat, vide ou non."""
    aucun = "  " + t("no finding")
    lignes = [
        t("Base {commit} ({source}): {commits} commits, {files} files changed.").format(
            commit=rapport["base"]["commit"][:10],
            source=rapport["base"]["source"],
            commits=rapport["commits"],
            files=rapport["files_changed"],
        ),
        "",
        "a. " + t("STALE: deleted or renamed, still cited. Fix these passages."),
    ]
    for constat in rapport["stale"]:
        suite = (
            t("renamed to {path}").format(path=constat["renamed_to"])
            if constat["renamed_to"]
            else t("deleted at HEAD")
        )
        lignes.append("  %s (%s)" % (constat["path"], suite))
        lignes += _citations_texte(constat["citations"], limite)
    if not rapport["stale"]:
        lignes.append(aucun)

    lignes += [
        "",
        "b. " + t("CHANGED AND CITED: reread these passages against the diff."),
    ]
    for constat in rapport["changed_cited"]:
        lignes.append("  " + constat["path"])
        lignes += _citations_texte(constat["citations"], limite)
    if not rapport["changed_cited"]:
        lignes.append(aucun)

    lignes += [
        "",
        "c. " + t("NEW, CITED NOWHERE: does the skill of its area need to name it?"),
    ]
    for constat in rapport["new_uncited"]:
        lignes.append("  " + constat["path"])
        if constat["siblings"]:
            lignes.append(
                "    "
                + t("its directory is cited by: {files}").format(
                    files=", ".join(
                        "%s (%d)" % (v["file"], v["count"])
                        for v in constat["siblings"][:4]
                    )
                )
            )
        if constat["related"]:
            lignes.append("    " + t("passages naming it in words:"))
            lignes += _citations_texte(constat["related"], limite)
        if constat["call_passages"]:
            lignes.append(
                "    "
                + t("passages citing what it calls ({calls}):").format(
                    calls=", ".join(constat["calls"])
                )
            )
            lignes += _citations_texte(constat["call_passages"], limite)
    if not rapport["new_uncited"]:
        lignes.append(aucun)

    cibles = rapport["make_targets"]
    lignes += ["", "d. " + t("MAKE TARGETS")]
    lignes.append("  " + t("removed, still cited:"))
    for constat in cibles["removed_cited"]:
        lignes.append("    make " + constat["target"])
        lignes += [
            "  " + ligne for ligne in _citations_texte(constat["citations"], limite)
        ]
    if not cibles["removed_cited"]:
        lignes.append("  " + aucun)
    lignes.append("  " + t("added, cited nowhere:"))
    lignes.append(
        "    " + ", ".join(cibles["added_uncited"])
        if cibles["added_uncited"]
        else "  " + aucun
    )

    lignes += ["", "e. " + t("AGENT DOCUMENTATION ALREADY TOUCHED by the branch")]
    for fichier in rapport["corpus_touched"]:
        if fichier["status"] == "R":
            lignes.append("  R %s -> %s" % (fichier["old"], fichier["path"]))
        else:
            lignes.append("  %s %s" % (fichier["status"], fichier["path"]))
    if not rapport["corpus_touched"]:
        lignes.append(aucun)

    lignes.append("")
    if rapport["findings"]:
        lignes.append(
            t("{count} findings to review (a to d).").format(count=rapport["findings"])
        )
    else:
        lignes.append(t("Nothing to review in a to d."))
    return "\n".join(lignes)


def get_config(argv=None):
    parser = argparse.ArgumentParser(
        formatter_class=argparse.RawDescriptionHelpFormatter,
        description="""\
Report what a branch makes stale in the agent documentation: the tracked
files of .claude/ (settings.json and its hooks included), CLAUDE.md and
conf/template_claude_commands_*.md, read at HEAD.

Only COMMITTED work is compared, base..HEAD: uncommitted changes are not
part of the report. The base is the merge-base of HEAD and --base REF, or
of HEAD and origin/master, or of HEAD and master when origin/master is
absent.

Sections: a. stale (deleted or renamed, still cited), b. changed and
cited, c. new entry points cited nowhere, d. make targets, e. agent
documentation already touched by the branch.

Exit code: 0 nothing to review in a to d, 1 findings to review, 2 usage
error or git failure. Nothing is modified.
""",
        epilog="""\
Example:
    python3 script/claude/claude_impact.py
    python3 script/claude/claude_impact.py --base master --json
""",
    )
    parser.add_argument(
        "-C",
        "--repo",
        default=".",
        metavar="PATH",
        help="Repository to analyse (default: the current directory).",
    )
    parser.add_argument(
        "--base",
        metavar="REF",
        help="Take the merge-base of HEAD and REF as the base, instead of"
        " the merge-base with origin/master.",
    )
    parser.add_argument(
        "--json", action="store_true", help="Print the report as JSON, unabridged."
    )
    parser.add_argument(
        "--limit",
        type=int,
        default=LIMITE_DEFAUT,
        metavar="N",
        help="Citations shown per finding in text mode (0: all; default %(default)s).",
    )
    return parser.parse_args(argv)


def main(argv=None):
    config = get_config(argv)
    try:
        depot = git(config.repo, "rev-parse", "--show-toplevel").strip()
    except ErreurGit:
        print(
            t("Not a git repository: {path}. Type: {command}").format(
                path=config.repo, command=COMMANDE + " -C <ERPLibre root>"
            ),
            file=sys.stderr,
        )
        return EXIT_USAGE
    try:
        rapport = analyser(depot, config.base)
        sale = git(depot, "status", "--porcelain", "--untracked-files=no").strip()
    except ErreurGit as erreur:
        print(str(erreur), file=sys.stderr)
        return EXIT_USAGE
    rapport["uncommitted_changes"] = bool(sale)
    if sale:
        print(
            t(
                "Warning: tracked files carry uncommitted changes; only the"
                " commits up to HEAD are compared."
            ),
            file=sys.stderr,
        )
    if config.json:
        print(json.dumps(rapport, ensure_ascii=False, indent=2))
    else:
        print(rendre_texte(rapport, config.limit))
    return EXIT_A_RELIRE if rapport["findings"] else EXIT_RIEN


if __name__ == "__main__":
    sys.exit(main())
