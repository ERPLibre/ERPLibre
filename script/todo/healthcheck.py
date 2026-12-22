#!/usr/bin/env python3
# © 2026 TechnoLibre (http://www.technolibre.ca)
# License AGPL-3.0 or later (http://www.gnu.org/licenses/agpl)
"""Le healthcheck du TODO : des vérifications à sec du checkout.

Aucune vérification n'écrit dans le checkout ni ne touche au réseau : elles
lisent git, lancent ruff, format_addon.py et mmg en mode vérification, et
sondent des ports locaux. Chacune note les commandes qu'elle lance, que le
rapport affiche au-dessus de son verdict ; un sommaire ferme le rapport.

Deux portées règlent ce qui est examiné :

- les FICHIERS (formatage, hygiène des commentaires, docs) : ceux qui ne sont
  pas commités, ceux qui diffèrent de la branche de base depuis leur point
  de divergence, commités ou non, ou tous les fichiers suivis ;
- les DÉPÔTS (conflits, non commités, non poussés, formatage) : le checkout
  ERPLibre seul, ou avec chaque dépôt d'addons du manifeste local.

La branche de base est « master » pour ERPLibre ; pour un dépôt d'addons,
c'est la cible que le manifeste local lui donne (voir
`repo_state.ref_cible`), car ces dépôts n'ont pas de « master » commun.

Une vérification qui lève rend un échec à son nom et laisse passer les
suivantes.

Une vérification peut joindre des résolutions à son verdict : le rapport les
explique après le sommaire, et le menu les offre comme entrées. Elles seules
écrivent ou touchent au réseau, et seulement une fois lancées et confirmées
(voir `executer_resolution`).
"""

import copy
import json
import os
import re
import shlex
import shutil
import socket
import subprocess
import sys
import tempfile
import threading
import time
from collections import OrderedDict
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field

from script.database import pg_state
from script.git import freeze_resolution
from script.poetry import poetry_venv_drift as drift
from script.todo import (
    container_runtime,
    onglets_terminal,
    system_watch_service,
    todo_couleur,
    todo_etat,
    todo_journal,
)
from script.todo.todo_i18n import get_lang, t
from script.version import erplibre_home_versions as versions

OK = "ok"
INFO = "info"
ALERTE = "alerte"
ECHEC = "echec"
SAUTE = "saute"
ICONES = {
    OK: "✅",
    INFO: "ℹ️ ",
    ALERTE: "⚠️ ",
    ECHEC: "❌",
    SAUTE: "⏭️ ",
}
# Ordre du décompte du sommaire.
ORDRE_STATUTS = (OK, INFO, ALERTE, ECHEC, SAUTE)

FICHIERS_NON_COMMITES = "non_commites"
FICHIERS_DEPUIS_BASE = "depuis_base"
FICHIERS_TOUS = "tous"
PORTEES_FICHIERS = (
    FICHIERS_NON_COMMITES,
    FICHIERS_DEPUIS_BASE,
    FICHIERS_TOUS,
)
DEPOTS_ERPLIBRE = "erplibre"
DEPOTS_TOUS = "tous"
PORTEES_DEPOTS = (DEPOTS_ERPLIBRE, DEPOTS_TOUS)

BRANCHE_BASE_ERPLIBRE = "master"
VENV_ERPLIBRE = ".venv.erplibre"
# Le nombre de fichiers passés à un formateur par appel : une liste entière
# du cœur d'Odoo dépasse la longueur de ligne de commande permise.
LOT_FICHIERS = 200
# Les lignes de détail qu'une vérification affiche au plus ; le compte, lui,
# porte sur tout.
MAX_DETAILS = 15
DELAI_GIT = 30
DELAI_OUTIL = 600
# Sous ces seuils d'espace libre sur la partition du checkout, l'alerte puis
# l'échec : une installation d'Odoo et ses venvs demandent plusieurs Gio.
DISQUE_ALERTE = 5 * 1024**3
DISQUE_ECHEC = 1024**3
# Les traces qu'une opération git interrompue laisse dans le dossier .git.
OPERATIONS_GIT = (
    ("MERGE_HEAD", "merge"),
    ("rebase-merge", "rebase"),
    ("rebase-apply", "rebase"),
    ("CHERRY_PICK_HEAD", "cherry-pick"),
    ("REVERT_HEAD", "revert"),
)
RE_SUIVI = re.compile(r"ahead (\d+)")
# Au-delà, les journaux de session pèsent assez pour qu'on le dise : une
# installation d'Odoo journalisée en entier en fait des dizaines de Mio.
JOURNAUX_ALERTE = 1024**3


@dataclass
class Resolution:
    """Ce qu'on peut faire d'un écart qu'une vérification a trouvé.

    `cle` nomme l'action d'`executer_resolution` (une constante de
    `freeze_resolution`) ; None pour une résolution qui ne fait qu'expliquer
    ce qui reste à faire à la main. `libelle` est l'entrée du menu,
    `lignes` l'explication du rapport, `depots` les entrées de
    `repo_state` visées. Une résolution `permanente` a sa propre entrée
    dans le menu, hors de la section « Résolution » : le menu ne l'y
    ajoute pas. `decrire(dépôt)`, quand il est donné, rend la ligne d'un
    dépôt dans la liste où on le choisit."""

    cle: object
    libelle: str
    lignes: list
    depots: list = field(default_factory=list)
    permanente: bool = False
    decrire: object = None

    @property
    def actionnable(self):
        return self.cle is not None


@dataclass
class Resultat:
    """Le verdict d'une vérification, les commandes qui l'ont produit et
    les résolutions qu'il propose."""

    titre: str
    statut: str
    resume: str
    details: list = field(default_factory=list)
    commandes: list = field(default_factory=list)
    resolutions: list = field(default_factory=list)


# Le titre de chaque vérification, clé de traduction, par nom de fonction :
# le rapport et le menu le lisent au même endroit.
TITRES = {
    "verifier_conflits": "Git conflict in progress",
    "verifier_non_commites": "Uncommitted files",
    "verifier_non_pousses": "Unpushed commits",
    "verifier_formatage": "Python formatting",
    "verifier_hygiene": "Comment hygiene",
    "verifier_docs": "Docs to regenerate (mmg)",
    "verifier_manifeste": "Addons against the manifest",
    "verifier_branches": "Repo branches",
    "verifier_hooks": "Git hooks",
    "verifier_hooks_mobile": "Mobile app git hooks",
    "verifier_venv": "Odoo venv",
    "verifier_dependances_venvs": "Venv dependencies",
    "verifier_deps_mobile": "Mobile app npm dependencies",
    "verifier_disque": "Free disk space",
    "verifier_postgresql": "PostgreSQL",
    "verifier_odoo": "Odoo HTTP port",
    "verifier_cache_qemu": "QEMU cache version",
    "verifier_commandes_claude": "Claude commands",
    "verifier_skills_odoo": "Odoo skills for Claude",
    "verifier_hooks_telemetrie": "Agent telemetry hooks",
    "verifier_journaux": "TODO session logs",
    "verifier_surveillance": "Background watch service",
}


# L'icône de chaque vérification, devant son titre dans le menu, le rapport
# et le sommaire. Un seul point de code par icône, sans sélecteur de
# variante : le sommaire aligne les titres par leur longueur en caractères,
# et une icône à deux points de code y décalerait sa ligne.
ICONES_VERIFICATIONS = {
    "verifier_conflits": "💥",
    "verifier_non_commites": "📝",
    "verifier_non_pousses": "📤",
    "verifier_formatage": "🐍",
    "verifier_hygiene": "🧼",
    "verifier_docs": "📚",
    "verifier_manifeste": "🧩",
    "verifier_branches": "🌿",
    "verifier_hooks": "🪝",
    "verifier_hooks_mobile": "📱",
    "verifier_venv": "🧪",
    "verifier_dependances_venvs": "📦",
    "verifier_deps_mobile": "🧱",
    "verifier_disque": "💾",
    "verifier_postgresql": "🐘",
    "verifier_odoo": "🌐",
    "verifier_cache_qemu": "📀",
    "verifier_commandes_claude": "🤖",
    "verifier_skills_odoo": "🧠",
    "verifier_hooks_telemetrie": "📡",
    "verifier_journaux": "📜",
    "verifier_surveillance": "🔭",
}


def titre(verification):
    """Le titre traduit d'une vérification, précédé de son icône."""
    nom = verification.__name__
    return f"{ICONES_VERIFICATIONS[nom]} {t(TITRES[nom])}"


class _Caches:
    """Ce que les vérifications d'une même passe calculent une fois et se
    partagent : la liste des dépôts, le `git status` de chacun, le relevé
    de `repo_state`. Le verrou sérialise chaque calcul, si bien que deux
    vérifications parallèles qui demandent la même chose n'en lancent
    qu'un."""

    def __init__(self):
        self.verrou = threading.RLock()
        self.depots = None
        self.status = {}
        self.snapshot = None


class Contexte:
    """Ce que les vérifications partagent : racine, portées, commandes.

    `etat_commande_claude(deploye, gabarit)` rend l'état d'une commande
    Claude déployée, tel que le TODO le calcule ; `commandes_claude` est
    {nom: fichier du gabarit dans conf/}. Les deux viennent du TODO, qui
    sait comparer en ignorant les lignes d'identité git.
    """

    def __init__(
        self,
        racine,
        fichiers=FICHIERS_NON_COMMITES,
        depots=DEPOTS_ERPLIBRE,
        etat_commande_claude=None,
        commandes_claude=None,
    ):
        self.racine = os.path.abspath(racine)
        self.portee_fichiers = fichiers
        self.portee_depots = depots
        self.etat_commande_claude = etat_commande_claude
        self.commandes_claude = commandes_claude or {}
        self._verrou = threading.Lock()
        self._commandes = None
        self._depots_notes = False
        self._caches = _Caches()
        # Le tampon de commandes d'un fil lancé par `en_parallele`.
        self._fil = threading.local()

    def pour_verification(self):
        """Un contexte pour une vérification lancée en parallèle des
        autres : son propre relevé de commandes, les caches de la passe
        partagés. Une commande dont le résultat vient du cache est notée
        quand même : le rapport de chaque vérification ne dépend pas de
        celle qui a calculé la première."""
        sous = copy.copy(self)
        sous._verrou = threading.Lock()
        sous._commandes = None
        return sous

    # ── commandes ──────────────────────────────────────────────────────

    def commencer(self):
        """Ouvre le relevé des commandes d'une nouvelle vérification."""
        self._commandes = OrderedDict()
        self._depots_notes = False

    def commandes(self):
        """Les commandes notées, « (×N) » quand une forme s'est répétée."""
        return [
            texte if n == 1 else f"{texte}   (×{n})"
            for texte, n in (self._commandes or {}).items()
        ]

    def noter(self, texte):
        tampon = getattr(self._fil, "tampon", None)
        if tampon is not None:
            tampon.append(texte)
            return
        if self._commandes is None:
            return
        with self._verrou:
            self._commandes[texte] = self._commandes.get(texte, 0) + 1

    def en_parallele(self, fonction, elements, max_workers=8):
        """[fonction(élément)] dans l'ordre des `elements`, calculés en
        parallèle. Les commandes que chaque appel note sont tamponnées dans
        son fil, puis versées au relevé dans l'ordre des éléments : le
        rapport ne dépend pas de l'appel qui finit le premier."""

        def appeler(element):
            self._fil.tampon = []
            try:
                return fonction(element), self._fil.tampon
            finally:
                self._fil.tampon = None

        with ThreadPoolExecutor(max_workers=max_workers) as pool:
            paires = list(pool.map(appeler, elements))
        for _rendu, notees in paires:
            for texte in notees:
                self.noter(texte)
        return [rendu for rendu, _notees in paires]

    def lancer(self, args, cwd=None, forme=None, delai=DELAI_GIT, env=None):
        """Lance `args` et note la commande ; ne lève jamais.

        `forme` remplace le texte noté : un appel répété sur chaque dépôt se
        note une fois, avec « <dépôt> » à la place du chemin. Rend le
        CompletedProcess, avec le code 127 si le programme manque et 124 si
        le délai expire.
        """
        if forme is None:
            forme = shlex.join(args)
            if cwd and os.path.abspath(cwd) != self.racine:
                forme = f"cd {shlex.quote(self.relatif(cwd))} && {forme}"
        self.noter(forme)
        try:
            return subprocess.run(
                args,
                cwd=cwd or self.racine,
                capture_output=True,
                text=True,
                timeout=delai,
                env=env,
            )
        except subprocess.TimeoutExpired:
            return subprocess.CompletedProcess(args, 124, "", "timeout")
        except OSError as exc:
            return subprocess.CompletedProcess(args, 127, "", str(exc))

    @staticmethod
    def afficher(args):
        """Une commande lisible : les marqueurs « <…> » restent nus."""
        return re.sub(r"'(<[^'>]*>)'", r"\1", shlex.join(args))

    def relatif(self, chemin):
        rel = os.path.relpath(os.path.abspath(chemin), self.racine)
        return "." if rel == "." else rel

    # ── dépôts ─────────────────────────────────────────────────────────

    def depots(self):
        """[(chemin relatif, attributs du manifeste ou None)] à examiner.

        ERPLibre (« . ») d'abord ; avec la portée « tous », chaque projet du
        manifeste local dont le clone existe, dans l'ordre du manifeste.
        """
        caches = self._caches
        if self.portee_depots == DEPOTS_TOUS:
            from script.git import repo_state

            # Une fois par vérification, qu'elle lise ou trouve en cache ;
            # sous verrou, ses fils parallèles ne la notent pas deux fois.
            with caches.verrou:
                premiere = not self._depots_notes
                self._depots_notes = True
            if premiere:
                self.noter(f"cat {repo_state.MANIFESTE_LOCAL}")
        with caches.verrou:
            if caches.depots is None:
                caches.depots = self._lire_depots()
            return caches.depots

    def _lire_depots(self):
        depots = [(".", None)]
        if self.portee_depots == DEPOTS_TOUS:
            from script.git import repo_state

            try:
                local = repo_state.lire_manifeste_local(self.racine)
            except Exception:
                local = None
            if local:
                remotes, defaut, projets = local
                for attrs in projets:
                    complet = dict(attrs)
                    for cle in ("remote", "revision"):
                        if cle in defaut:
                            complet.setdefault(cle, defaut[cle])
                    chemin = repo_state.chemin_projet(complet)
                    if os.path.exists(os.path.join(self.racine, chemin, ".git")):
                        depots.append((chemin, complet))
        return depots

    def plusieurs_depots(self):
        return len(self.depots()) > 1

    def git(self, depot, *args, delai=DELAI_GIT, forme=None):
        """`git -C <dépôt> args`, noté une fois par forme sur plusieurs
        dépôts. `forme` remplace les arguments notés quand l'un d'eux varie
        d'un dépôt à l'autre."""
        cmd = ["git", "-C", depot, *args]
        return self.lancer(cmd, forme=self._forme_git(depot, args, forme), delai=delai)

    def _forme_git(self, depot, args, forme=None):
        """Le texte noté pour `git -C depot args` (voir `git`)."""
        if forme is not None:
            return f"git -C {self.depot_note(depot)} {forme}"
        if self.marqueur(depot):
            return self.afficher(["git", "-C", "<dépôt>", *args])
        return shlex.join(["git", "-C", depot, *args])

    def marqueur(self, depot):
        """Le chemin d'un dépôt d'addons s'affiche « <dépôt> » quand
        plusieurs dépôts passent : leurs commandes se notent alors une seule
        fois. ERPLibre garde son chemin, « . »."""
        return depot != "." and self.plusieurs_depots()

    def depot_note(self, depot):
        return "<dépôt>" if self.marqueur(depot) else shlex.quote(depot)

    def chaque_depot(self, fonction):
        """[(dépôt, fonction(dépôt, attributs))] dans l'ordre des dépôts,
        calculés en parallèle : chaque appel à git attend surtout le
        disque."""
        depots = self.depots()
        rendus = self.en_parallele(lambda d: fonction(*d), depots)
        return [(d[0], r) for d, r in zip(depots, rendus)]

    def status(self, depot):
        """Les lignes de `git status --porcelain=v2`, en cache par dépôt."""
        args = ("status", "--porcelain=v2", "--untracked-files=normal")
        caches = self._caches
        with caches.verrou:
            if depot in caches.status:
                self.noter(self._forme_git(depot, args))
                return caches.status[depot]
        sortie = self.git(depot, *args)
        lignes = (
            None
            if sortie.returncode
            else [ligne for ligne in sortie.stdout.splitlines() if ligne]
        )
        with caches.verrou:
            return caches.status.setdefault(depot, lignes)

    # ── fichiers ───────────────────────────────────────────────────────

    def base_de(self, depot, attrs):
        """La ref de base d'un dépôt pour la portée « depuis la base »."""
        if attrs is None:
            return BRANCHE_BASE_ERPLIBRE
        from script.git import repo_state

        return repo_state.ref_cible(attrs)

    def fichiers(self, depot, attrs):
        """(fichiers relatifs au dépôt, raison si la liste manque).

        Les fichiers effacés n'en font pas partie : il n'y a rien à
        vérifier dans un fichier qui n'existe plus.
        """
        if self.portee_fichiers == FICHIERS_TOUS:
            sortie = self.git(depot, "ls-files")
            if sortie.returncode:
                return None, sortie.stderr.strip()
            noms = sortie.stdout.splitlines()
        else:
            if self.portee_fichiers == FICHIERS_DEPUIS_BASE:
                base = self.base_de(depot, attrs)
                if not base:
                    return None, t("no base branch")
                sortie = self.git(
                    depot,
                    "merge-base",
                    base,
                    "HEAD",
                    forme=(
                        "merge-base <base> HEAD"
                        if self.marqueur(depot)
                        else f"merge-base {shlex.quote(base)} HEAD"
                    ),
                )
                if sortie.returncode:
                    return None, f"{t('base not found:')} {base}"
                reference = sortie.stdout.strip()
                if self.marqueur(depot):
                    reference_affichee = "<base>"
                else:
                    reference_affichee = reference[:12]
            else:
                reference = reference_affichee = "HEAD"
            cmd = ["diff", "--name-only", "--diff-filter=d", reference]
            forme = self.afficher(
                [
                    "git",
                    "-C",
                    "<dépôt>" if self.marqueur(depot) else depot,
                    "diff",
                    "--name-only",
                    "--diff-filter=d",
                    reference_affichee,
                ]
            )
            sortie = self.lancer(["git", "-C", depot, *cmd], forme=forme)
            if sortie.returncode:
                return None, sortie.stderr.strip()
            noms = sortie.stdout.splitlines()
            nouveaux = self.git(depot, "ls-files", "--others", "--exclude-standard")
            noms += nouveaux.stdout.splitlines()
        absolu = os.path.join(self.racine, depot)
        vus, rendus = set(), []
        for nom in noms:
            if nom and nom not in vus and os.path.isfile(os.path.join(absolu, nom)):
                vus.add(nom)
                rendus.append(nom)
        return rendus, None

    def snapshot(self):
        """(données, stderr) de `repo_state.py snapshot`, lu une fois par
        contexte : le manifeste et les branches des dépôts le partagent.
        `données` vaut None quand la sortie n'est pas du JSON."""
        python = self.outil("python3") or "python3"
        script = os.path.join("script", "git", "repo_state.py")
        forme = f"{self.relatif(python)} {script} snapshot"
        caches = self._caches
        with caches.verrou:
            if caches.snapshot is not None:
                self.noter(forme)
                return caches.snapshot
            sortie = self.lancer(
                [python, script, "snapshot"], forme=forme, delai=DELAI_OUTIL
            )
            try:
                donnees = json.loads(sortie.stdout)
            except ValueError:
                donnees = None
            caches.snapshot = (donnees, sortie.stderr)
            return caches.snapshot

    def outil(self, nom):
        """Le chemin d'un outil du venv d'ERPLibre, ou du PATH, ou None."""
        chemin = os.path.join(self.racine, VENV_ERPLIBRE, "bin", nom)
        if os.access(chemin, os.X_OK):
            return chemin
        return shutil.which(nom)


def chemin_status(ligne):
    """(marque XY, chemin) d'une ligne de `git status --porcelain=v2`.

    Le chemin est le dernier champ et peut contenir des espaces : le nombre
    de champs qui le précèdent dépend du type de ligne. Un renommage porte
    « nouveau<TAB>ancien » ; seul le nouveau chemin est rendu.
    """
    if ligne.startswith("? ") or ligne.startswith("! "):
        return ligne[0] * 2, ligne[2:]
    champs = {"1": 8, "2": 9, "u": 10}.get(ligne[:1])
    if champs is None:
        return "", ligne
    chemin = ligne.split(" ", champs)[-1]
    return ligne[2:4], chemin.split("\t")[0]


def _limiter(lignes):
    if len(lignes) <= MAX_DETAILS:
        return lignes
    reste = len(lignes) - MAX_DETAILS
    return lignes[:MAX_DETAILS] + [f"… {reste} {t('more')}"]


def _nom_depot(depot):
    return "ERPLibre" if depot == "." else depot


def _accord(n, singulier, pluriel):
    """Le nom accordé au nombre `n`, traduit ; `singulier` et `pluriel` sont
    des clés de traduction. Le singulier vaut pour 1, et pour 0 en français
    qui l'y met aussi ; l'anglais dit « 0 commits »."""
    seul = n == 1 or (n == 0 and get_lang() == "fr")
    return t(singulier if seul else pluriel)


def _compte(n, singulier, pluriel):
    """« n <nom> », le nom accordé au nombre (`_accord`)."""
    return f"{n} {_accord(n, singulier, pluriel)}"


def _depots(n):
    """« n dépôt(s) », accordé au nombre."""
    return _compte(n, "repository", "repositories")


def _decompte_depots(ctx):
    return _depots(len(ctx.depots()))


# ── Code ────────────────────────────────────────────────────────────────


def verifier_conflits(ctx):
    """Une fusion, un rebase, un cherry-pick ou un revert interrompu, ou
    des fichiers encore en conflit, dans un des dépôts."""

    def examiner(depot, _attrs):
        sortie = ctx.git(depot, "rev-parse", "--absolute-git-dir")
        if sortie.returncode:
            return None
        dossier = sortie.stdout.strip()
        operations = [
            nom
            for trace, nom in OPERATIONS_GIT
            if os.path.exists(os.path.join(dossier, trace))
        ]
        lignes = ctx.status(depot) or []
        conflits = [chemin_status(ligne)[1] for ligne in lignes if ligne[:2] == "u "]
        return sorted(set(operations)), conflits

    rendus = ctx.chaque_depot(examiner)
    # Noté après coup : l'ordre affiché suit celui de l'examen.
    ctx.noter("ls <git-dir>/{" + ",".join(trace for trace, _ in OPERATIONS_GIT) + "}")
    details = []
    for depot, rendu in rendus:
        if rendu is None:
            details.append(f"{_nom_depot(depot)} : {t('unreadable by git')}")
            continue
        operations, conflits = rendu
        if operations or conflits:
            texte = ", ".join(operations) or t("conflicted files")
            details.append(
                f"{_nom_depot(depot)} : {texte}"
                + (
                    " — "
                    + _compte(len(conflits), "conflicted file", "conflicted files")
                    if conflits
                    else ""
                )
            )
            details += [f"   {c}" for c in conflits[:5]]
    if details:
        return Resultat(
            titre(verifier_conflits),
            ECHEC,
            f"{len([d for d in details if not d.startswith('   ')])}"
            f" / {_decompte_depots(ctx)}",
            _limiter(details),
        )
    return Resultat(
        titre(verifier_conflits),
        OK,
        f"{t('none')} ({_decompte_depots(ctx)})",
    )


def verifier_non_commites(ctx):
    """Les fichiers modifiés, indexés ou non suivis de chaque dépôt."""

    def examiner(depot, _attrs):
        return ctx.status(depot)

    details, sales = [], 0
    for depot, lignes in ctx.chaque_depot(examiner):
        if lignes is None:
            details.append(f"{_nom_depot(depot)} : {t('unreadable by git')}")
            continue
        if not lignes:
            continue
        sales += 1
        details.append(f"{_nom_depot(depot)} : {_compte(len(lignes), 'file', 'files')}")
        if not ctx.plusieurs_depots() or len(lignes) <= 5:
            for ligne in lignes[:10]:
                marque, chemin = chemin_status(ligne)
                details.append(f"   {marque} {chemin}")
    if not details:
        return Resultat(
            titre(verifier_non_commites),
            OK,
            f"{t('none')} ({_decompte_depots(ctx)})",
        )
    return Resultat(
        titre(verifier_non_commites),
        ALERTE,
        f"{sales} / {_decompte_depots(ctx)}",
        _limiter(details),
    )


def verifier_non_pousses(ctx):
    """Les branches locales qui portent des commits qu'aucune branche
    distante connue n'a.

    La comparaison se fait contre les refs distantes que le clone connaît
    déjà, sans « git fetch » : un push fait d'ailleurs ne se voit qu'après
    la prochaine récupération.
    """

    def examiner(depot, _attrs):
        sortie = ctx.git(
            depot,
            "for-each-ref",
            "refs/heads",
            "--format=%(refname:short)%09%(upstream:short)",
        )
        if sortie.returncode:
            return None
        branches = []
        for ligne in sortie.stdout.splitlines():
            nom, _, amont = ligne.partition("\t")
            compte = ctx.git(
                depot,
                "rev-list",
                "--count",
                nom,
                "--not",
                "--remotes",
                forme="rev-list --count <branche> --not --remotes",
            )
            try:
                n = int(compte.stdout.strip() or 0)
            except ValueError:
                n = 0
            if n:
                branches.append((nom, n, amont))
        return branches

    details, total = [], 0
    for depot, branches in ctx.chaque_depot(examiner):
        if branches is None:
            details.append(f"{_nom_depot(depot)} : {t('unreadable by git')}")
            continue
        for nom, n, amont in branches:
            total += 1
            sans = "" if amont else f" — {t('no upstream')}"
            commits = _compte(n, "commit", "commits")
            details.append(f"{_nom_depot(depot)} : {nom} +{commits}{sans}")
    note = t("compared with the known remote refs, without git fetch")
    if not total:
        return Resultat(
            titre(verifier_non_pousses),
            OK,
            f"{t('none')} ({_decompte_depots(ctx)})",
            [note],
        )
    return Resultat(
        titre(verifier_non_pousses),
        ALERTE,
        _compte(total, "branch", "branches"),
        _limiter(details) + [note],
    )


def _par_lots(liste):
    for i in range(0, len(liste), LOT_FICHIERS):
        yield liste[i : i + LOT_FICHIERS]


# Ce que format_addon.py juge, comme dans format_python.sh : les addons, le
# cœur odoo<v>/odoo, qu'il ne formate jamais, et tout dépôt séparé de la
# portée « tous dépôts ». À l'outillage, ruff appliquerait au cœur son
# ruff.toml de lint, plus proche que .ruff.toml, et écarterait en silence
# les dépôts séparés que .ruff.toml exclut : comptés vérifiés sans l'être.
RE_MODULE_ODOO = re.compile(r"^(?:addons|odoo[^/]*/(?:addons|odoo))/")
# Les vérifications de formatage, comme les applique
# script/maintenance/format_python.sh. L'outillage suit ruff réglé par
# .ruff.toml : (outil, arguments). Un module Odoo suit la norme que son
# dépôt déclare, que format_addon.py lit ; --sans-installation : un outil
# absent de son cache n'est pas téléchargé, sa zone est signalée.
# « concise » : une ligne par fichier fautif, « chemin:l:c: I001 » ou
# « chemin:l:c: unformatted » ; le format par défaut la répartit sur
# plusieurs lignes, sans le code près du chemin.
FORMATEURS_OUTILLAGE = (
    (
        "ruff",
        [
            "check",
            "--select",
            "I",
            "--output-format",
            "concise",
            "--force-exclude",
            "--quiet",
        ],
    ),
    (
        "ruff",
        [
            "format",
            "--check",
            "--output-format",
            "concise",
            "--force-exclude",
            "--quiet",
        ],
    ),
)
FORMAT_ADDON = os.path.join("script", "maintenance", "format_addon.py")
OPTIONS_FORMAT_ADDON = ["--check", "--sans-installation"]
# La ligne que format_addon.py --check écrit par fichier à reprendre :
# « <unité> : <fichier> à reformater (<outil> <version>, <rôle>) ».
RE_A_REFORMATER = re.compile(
    r"^(?P<unite>.+?) : (?P<fichier>.+) à reformater \((?P<outil>\S+) "
)
# Le compte, par cause, des fichiers que format_addon.py --check n'a pas
# vus : « <unité> : N fichier(s) non examiné(s) : <cause> ».
RE_NON_EXAMINES = re.compile(r"^.+? : (?P<nombre>\d+) fichier\(s\) non examiné\(s\) : ")
# Une ligne « concise » de ruff : un import à trier ou un fichier à
# reformater. « Would reformat: » est l'écriture des ruff antérieurs.
RE_FAUTIF_RUFF = re.compile(
    r"^(?:Would reformat: (?P<ancien>.+)"
    r"|(?P<chemin>.+?):\d+:\d+: (?:I001|unformatted)\b)"
)


def fichiers_fautifs(outil, sortie, racine):
    """Les fichiers que ruff en mode vérification déclare à reprendre,
    relatifs à la racine."""
    texte = sortie.stdout + "\n" + sortie.stderr
    fautifs = []
    for ligne in texte.splitlines():
        trouve = RE_FAUTIF_RUFF.match(ligne) if outil == "ruff" else None
        chemin = trouve and (trouve["ancien"] or trouve["chemin"])
        if chemin:
            if os.path.isabs(chemin):
                chemin = os.path.relpath(chemin, racine)
            fautifs.append(chemin)
    return fautifs


def addons_fautifs(sortie, racine):
    """{fichier relatif à la racine: {outil}} d'après la sortie de
    format_addon.py --check, lancé depuis la racine."""
    fautifs = {}
    for ligne in sortie.stdout.splitlines():
        trouve = RE_A_REFORMATER.match(ligne)
        if not trouve:
            continue
        chemin = os.path.normpath(os.path.join(trouve["unite"], trouve["fichier"]))
        if os.path.isabs(chemin):
            chemin = os.path.relpath(chemin, racine)
        fautifs.setdefault(chemin, set()).add(trouve["outil"])
    return fautifs


def _verifier_addons(ctx, fichiers, fautifs, absents, problemes, non_examines):
    """format_addon.py --check sur les fichiers des addons, du cœur et des
    dépôts séparés ; complète FAUTIFS, ABSENTS, PROBLEMES (ce que l'outil
    écrit sur sa sortie d'erreur quand il rend 2 : zone ignorée, outil en
    échec) et NON_EXAMINES, (nombre, ligne) des fichiers qu'il n'a pas vus,
    comme ceux d'un dépôt sans norme déclarée qui n'ont aucune ligne
    modifiée."""
    python = ctx.outil("python")
    if not python:
        absents.add("python")
        return
    forme = shlex.join([ctx.relatif(python), FORMAT_ADDON, *OPTIONS_FORMAT_ADDON])
    for lot in _par_lots(fichiers):
        sortie = ctx.lancer(
            [
                python,
                os.path.join(ctx.racine, FORMAT_ADDON),
                *OPTIONS_FORMAT_ADDON,
                *lot,
            ],
            forme=f"{forme} <{_compte(len(fichiers), 'Python file', 'Python files')}>",
            delai=DELAI_OUTIL,
        )
        for chemin, outils in addons_fautifs(sortie, ctx.racine).items():
            fautifs.setdefault(chemin, set()).update(outils)
        for ligne in sortie.stdout.splitlines():
            trouve = RE_NON_EXAMINES.match(ligne)
            if trouve:
                non_examines.append((int(trouve["nombre"]), ligne.strip()))
        if sortie.returncode not in (0, 1):
            for ligne in (sortie.stderr or sortie.stdout).splitlines():
                ligne = ligne.strip()
                if ligne and ligne not in problemes:
                    problemes.append(ligne)


def verifier_formatage(ctx):
    """Le formatage Python de la portée, vérifié sans rien écrire, par les
    outils et les réglages de `make format` (voir FORMATEURS_OUTILLAGE et
    format_addon.py).

    Les fichiers XML, JS, CSS et shell, que `make format` passe à prettier
    et à shfmt, ne sont pas vérifiés.
    """
    par_contexte = {"format_addon": [], "outillage": []}
    manques = []
    # Deux commandes git par dépôt : en parallèle, dans l'ordre des dépôts.
    for depot, (fichiers, raison) in ctx.chaque_depot(ctx.fichiers):
        if fichiers is None:
            manques.append(f"{_nom_depot(depot)} : {raison}")
            continue
        for fichier in fichiers:
            if not fichier.endswith(".py"):
                continue
            chemin = os.path.normpath(os.path.join(depot, fichier))
            juge = depot != "." or RE_MODULE_ODOO.match(chemin)
            par_contexte["format_addon" if juge else "outillage"].append(chemin)
    examines = sum(len(f) for f in par_contexte.values())
    note = t("XML, JS, CSS and shell files are not checked")
    if not examines:
        if manques:
            return Resultat(
                titre(verifier_formatage),
                ALERTE,
                t("no Python file in scope"),
                manques,
            )
        return Resultat(
            titre(verifier_formatage), OK, t("no Python file in scope"), [note]
        )
    fautifs, absents, problemes, non_examines = {}, set(), [], []
    if par_contexte["format_addon"]:
        _verifier_addons(
            ctx, par_contexte["format_addon"], fautifs, absents, problemes, non_examines
        )
    # Un fichier passé à format_addon.py sans qu'aucun outil le voie n'est
    # pas compté vérifié : il est dit non examiné, avec sa cause.
    ecartes = sum(nombre for nombre, _ in non_examines)
    examines -= ecartes
    ecartes = (
        f", {_compte(ecartes, 'not examined (one)', 'not examined')}" if ecartes else ""
    )
    fichiers = par_contexte["outillage"]
    for outil, options in FORMATEURS_OUTILLAGE if fichiers else ():
        binaire = ctx.outil(outil)
        if not binaire:
            absents.add(outil)
            continue
        forme = shlex.join([ctx.relatif(binaire), *options])
        compte = _compte(len(fichiers), "Python file", "Python files")
        for lot in _par_lots(fichiers):
            sortie = ctx.lancer(
                [binaire, *options, *lot],
                forme=f"{forme} <{compte}>",
                delai=DELAI_OUTIL,
            )
            for chemin in fichiers_fautifs(outil, sortie, ctx.racine):
                fautifs.setdefault(chemin, set()).add(outil)
    details = [
        f"{', '.join(sorted(outils))} : {chemin}"
        for chemin, outils in sorted(fautifs.items())
    ]
    details = (
        _limiter(details)
        + _limiter(problemes)
        + _limiter([ligne for _, ligne in non_examines])
        + manques
    )
    if absents:
        details.append(f"{t('missing tools:')} {', '.join(sorted(absents))}")
    details.append(note)
    if fautifs:
        details.insert(len(details) - 1, t("Fix: make format"))
        return Resultat(
            titre(verifier_formatage),
            ALERTE,
            f"{len(fautifs)} / {examines} "
            + _accord(len(fautifs), "file to reformat", "files to reformat")
            + ecartes,
            details,
        )
    return Resultat(
        titre(verifier_formatage),
        ALERTE if manques or absents or problemes else OK,
        _compte(examines, "file checked", "files checked") + ecartes,
        details,
    )


def verifier_hygiene(ctx):
    """`check_comment_hygiene.py` sur les fichiers d'ERPLibre de la portée.

    Les dépôts d'addons n'en font pas partie : la règle est celle
    d'ERPLibre, pas celle des projets amont dont viennent ces dépôts.
    """
    nom = titre(verifier_hygiene)
    fichiers, raison = ctx.fichiers(".", None)
    if fichiers is None:
        return Resultat(nom, SAUTE, raison)
    if not fichiers:
        return Resultat(nom, OK, t("no file in scope"))
    script = os.path.join("script", "analyse", "check_comment_hygiene.py")
    python = ctx.outil("python3") or "python3"
    sortie = ctx.lancer(
        [python, script, "--json", "--no-color", *fichiers],
        forme=f"{ctx.relatif(python)} {script} --json --no-color"
        f" <{_compte(len(fichiers), 'file', 'files')}>",
        delai=DELAI_OUTIL,
    )
    try:
        donnees = json.loads(sortie.stdout)
    except ValueError:
        return Resultat(
            nom,
            ECHEC,
            t("unreadable output"),
            _limiter(sortie.stderr.strip().splitlines()),
        )
    trouvailles = donnees.get("findings") or []
    if not trouvailles:
        return Resultat(
            nom,
            OK,
            _compte(donnees.get("scanned", 0), "file checked", "files checked"),
        )
    identifiants = [f for f in trouvailles if f.get("kind") == "identifiant"]
    details = [
        f"{'🔴' if f.get('kind') == 'identifiant' else '🟡'}"
        f" {ctx.relatif(f.get('file', ''))}:{f.get('line')}"
        f" {f.get('kind')} « {f.get('excerpt')} »"
        for f in trouvailles
    ]
    return Resultat(
        nom,
        ECHEC if identifiants else ALERTE,
        f"{len(identifiants)} 🔴 · {len(trouvailles) - len(identifiants)} 🟡",
        _limiter(details),
    )


def _generes(base):
    """Les fichiers que mmg tire de « X.base.md » : « X.md », « X.fr.md »."""
    racine = base[: -len(".base.md")]
    return [f"{racine}.md", f"{racine}.fr.md"]


def verifier_docs(ctx):
    """Les « .md » et « .fr.md » qui ne suivent plus leur « .base.md ».

    mmg régénère une copie des sources dans un dossier temporaire ; le
    checkout n'est pas touché. Dans la portée des fichiers modifiés, une
    source compte dès qu'elle ou l'un de ses fichiers générés a changé.
    """
    nom = titre(verifier_docs)
    mmg = ctx.outil("mmg")
    if not mmg:
        return Resultat(nom, SAUTE, t("mmg is missing"))
    fichiers, raison = ctx.fichiers(".", None)
    if fichiers is None:
        return Resultat(nom, SAUTE, raison)
    bases = set()
    for fichier in fichiers:
        if fichier.endswith(".base.md"):
            bases.add(fichier)
        elif fichier.endswith(".md"):
            souche = (
                fichier[: -len(".fr.md")]
                if fichier.endswith(".fr.md")
                else fichier[:-3]
            )
            candidat = f"{souche}.base.md"
            if os.path.isfile(os.path.join(ctx.racine, candidat)):
                bases.add(candidat)
    bases = sorted(bases)
    if not bases:
        return Resultat(nom, OK, t("no doc in scope"))
    with tempfile.TemporaryDirectory(prefix="healthcheck_mmg_") as tmp:
        for base in bases:
            cible = os.path.join(tmp, base)
            os.makedirs(os.path.dirname(cible), exist_ok=True)
            shutil.copyfile(os.path.join(ctx.racine, base), cible)
        ctx.noter(f"cp <{len(bases)} .base.md> <tmp>/")
        sortie = ctx.lancer(
            [mmg, "--yes", *bases],
            cwd=tmp,
            forme=f"cd <tmp> && {ctx.relatif(mmg)} --yes <{len(bases)} .base.md>",
            delai=DELAI_OUTIL,
        )
        if sortie.returncode:
            return Resultat(
                nom,
                ECHEC,
                t("mmg failed"),
                _limiter((sortie.stdout + sortie.stderr).strip().splitlines()),
            )
        ctx.noter(f"cmp <tmp>/X.md X.md   (×{2 * len(bases)})")
        ecarts = []
        for base in bases:
            for genere in _generes(base):
                neuf = os.path.join(tmp, genere)
                if not os.path.isfile(neuf):
                    continue
                actuel = os.path.join(ctx.racine, genere)
                try:
                    with open(neuf, "rb") as a, open(actuel, "rb") as b:
                        pareil = a.read() == b.read()
                except OSError:
                    pareil = False
                if not pareil:
                    ecarts.append(genere)
    if ecarts:
        return Resultat(
            nom,
            ALERTE,
            _compte(len(ecarts), "file to regenerate", "files to regenerate")
            + " — make doc_markdown",
            _limiter(ecarts),
        )
    return Resultat(nom, OK, _compte(len(bases), "doc up to date", "docs up to date"))


# Le libellé, clé de traduction, de chaque « freeze.alignment » de
# `repo_state` qui n'est pas « conforme ».
ECARTS_GEL = {
    "en_avance": "ahead of the freeze",
    freeze_resolution.SANS_GEL: "no freeze yet",
    "en_retard": "behind the freeze",
    "decale": "diverged from the freeze",
    "introuvable": "frozen commit missing from the clone",
    "indetermine": "shallow clone, gap to the freeze unknown",
    "erreur": "git could not measure the gap to the freeze",
}
# Les états de `repo_state` que « Addons face au manifeste » détaille : tout
# écart à la cible du manifeste local, en avance compris — des commits que la
# branche du manifeste n'a pas encore.
ETATS_SIGNALES = ("decale", "en_avance", "absent", "erreur")
# Les états signalés qui mesurent HEAD contre la cible. Quand la cible est
# le commit gelé, l'écart est un écart au gel : l'état prend le suffixe
# SUFFIXE_GEL et sa ligne nomme le commit gelé.
ETATS_MESURES = ("decale", "en_avance")
SUFFIXE_GEL = "_du_gel"


def _cible_est_le_gel(depot):
    """Vrai quand la cible du manifeste local est le « freeze-revision » de
    `manifest/` : en checkout gelé, l'écart de HEAD à sa cible est alors
    son écart au gel."""
    cible = (depot.get("target") or "").lower()
    return bool(cible) and cible == (depot.get("freeze_revision") or "").lower()


def _etat_affiche(depot):
    """L'état du dépôt tel que la vérification le compte et l'affiche :
    celui de `repo_state`, suffixé de SUFFIXE_GEL pour un état de
    ETATS_MESURES dont la cible est le commit gelé — « en_avance_du_gel »
    dit que le gel est à refaire, là où « en_avance » laisserait croire à
    une avance sur la branche."""
    etat = depot.get("state")
    if etat in ETATS_MESURES and _cible_est_le_gel(depot):
        return etat + SUFFIXE_GEL
    return etat


def _ecart_gel(depot):
    """La ligne de détail d'un dépôt dont HEAD n'est pas le commit gelé
    (« freeze » de `repo_state`), ou None s'il l'est, n'a pas de gel, ou si
    sa ligne d'état dit déjà le même écart : un dépôt signalé dont la cible
    du manifeste local EST le commit gelé."""
    gel = depot.get("freeze") or {}
    alignement = gel.get("alignment")
    if alignement in (None, "conforme"):
        return None
    if depot.get("state") in ETATS_SIGNALES and _cible_est_le_gel(depot):
        return None
    head = (depot.get("head") or "")[:10]
    commit = (depot.get("freeze_revision") or "")[:10]
    libelle = ECARTS_GEL.get(alignement, alignement)
    ligne = f"{t(libelle)} : {depot.get('path')} — HEAD {head}, {t('freeze')} {commit}"
    if gel.get("ahead") is not None:
        ligne += f" (+{gel['ahead']} −{gel['behind']})"
    return ligne + _branche_extraite(depot)


def _branche_extraite(depot):
    """« · HEAD <branche> », la branche extraite du dépôt en bleu poudre, à
    la suite d'une ligne qui la décrit ; "" sur un HEAD détaché. La teinte
    distingue la branche qui tourne des branches seulement nommées."""
    branche = depot.get("branch")
    if not branche:
        return ""
    return f" · {todo_couleur.bleu_poudre(f'HEAD {branche}')}"


def _compter_non_pousses(ctx, depot, sha):
    """Les commits de `sha` qu'aucune ref distante connue de `depot` n'a,
    sans « git fetch » — la mesure de « Commits non poussés » ; 0 quand git
    ne répond pas."""
    sortie = ctx.lancer(
        [
            "git",
            "-C",
            depot["path"],
            "rev-list",
            "--count",
            sha,
            "--not",
            "--remotes",
        ],
        forme="git -C <dépôt> rev-list --count <branche> --not --remotes",
    )
    try:
        return int(sortie.stdout.strip() or 0)
    except ValueError:
        return 0


def _marque_non_pousses(nombre):
    """« · <n> commits non poussés » en orange, qui ferme la ligne d'une
    branche dont `nombre` commits n'ont aucune ref distante connue ; "" à 0.
    Placée en dernier, après « · HEAD <branche> », elle se repère au bout
    de la ligne sans déplacer ce qui la précède."""
    if not nombre:
        return ""
    texte = _compte(nombre, "unpushed commit", "unpushed commits")
    return f" · {todo_couleur.orange(texte)}"


def verifier_manifeste(ctx):
    """L'écart de chaque dépôt d'addons à ce que le manifeste local demande,
    et de son HEAD au « freeze-revision » de `manifest/`, lus par
    `repo_state.py snapshot`.

    Le manifeste local suit une branche hors d'un checkout gelé : un dépôt
    peut y être conforme et rester loin de son gel, que seul « freeze »
    voit."""
    nom = titre(verifier_manifeste)
    donnees, erreur = ctx.snapshot()
    if donnees is None:
        return Resultat(
            nom,
            ECHEC,
            t("unreadable output"),
            _limiter(erreur.strip().splitlines()),
        )
    depots = donnees.get("repos") or []
    if not donnees.get("local_manifest") and not depots:
        return Resultat(nom, SAUTE, t("no local manifest"))
    comptes = {}
    details = []
    hors_gel = []
    perimes = manifeste_perime(donnees)
    for depot in depots:
        if depot in perimes:
            continue
        etat = depot.get("state")
        affiche = _etat_affiche(depot)
        comptes[affiche] = comptes.get(affiche, 0) + 1
        if etat in ETATS_SIGNALES:
            ligne = f"{affiche} : {depot.get('path')}"
            if depot.get("ahead") is not None:
                ligne += f" (+{depot['ahead']} −{depot['behind']})"
            if affiche != etat:
                ligne += f" · {t('freeze')} {depot['freeze_revision'][:10]}"
            ligne += _branche_extraite(depot)
            if etat in ETATS_MESURES and depot.get("ahead") and depot.get("head"):
                n = _compter_non_pousses(ctx, depot, depot["head"])
                ligne += _marque_non_pousses(n)
            if depot.get("error"):
                ligne += f" — {depot['error']}"
            details.append(ligne)
        ligne = _ecart_gel(depot)
        if ligne:
            hors_gel.append(ligne)
    resume = " · ".join(f"{n} {etat}" for etat, n in sorted(comptes.items()))
    if perimes:
        resume += " · " + _compte(
            len(perimes), "stale local manifest", "stale local manifests"
        )
        details += [
            f"{t('stale local manifest')} : {d.get('path')} —"
            f" {t('local target')} {d['revision'][:10]},"
            f" {t('freeze')} {d['freeze_revision'][:10]}"
            for d in perimes
        ]
    if hors_gel:
        resume += f" · {len(hors_gel)} {t('off the freeze')}"
        details += hors_gel
    epingles = versions.pins_off_freeze(ctx.racine)
    if epingles:
        resume += " · " + _compte(
            len(epingles),
            "contract pin off its freeze",
            "contract pins off their freeze",
        )
        # En tête : _limiter coupe la fin, et PIN_ABOVE ou PIN_MAJOR n'ont
        # aucune résolution qui les nommerait ailleurs.
        details[:0] = [_ligne_epingle(e) for e in epingles]
    resolutions = resolutions_gel(ctx, depots, donnees.get("mode") == "frozen")
    resolution = resolution_epingles(epingles)
    if resolution:
        resolutions.append(resolution)
    # Régénérer passe avant « Mettre à jour le gel avec HEAD », que
    # `resolutions_gel` propose aussi pour un dépôt en avance : en checkout
    # gelé, c'est le dépôt qui revient au gel, pas le gel qui avance.
    a_epingler = non_epingles(donnees)
    if perimes or a_epingler:
        lignes = []
        if perimes:
            lignes.append(
                t(
                    "In a frozen checkout, the local manifest still targets an older freeze than manifest/: it was generated before the last freeze. The same command as Git repository › Repo › Switch to production writes it again from manifest/, then repo sync puts each repository of the checkout on its frozen commit, not only those below; a repository with modified files makes the sync fail without being overwritten."
                )
            )
        if a_epingler:
            lignes.append(
                t(
                    "In a frozen checkout, the local manifest lets repositories frozen in manifest/ follow their branch, and they are off their freeze: it was generated without that freeze. Git repository › Repo › Switch to production writes it again from manifest/ and puts them back on their frozen commit, without changing the freeze; a repository with modified files makes the sync fail without being overwritten."
                )
            )
        vises = perimes + a_epingler
        resolutions.insert(
            0,
            Resolution(
                REGENERER,
                f"{t('📌 Switch to production: each repository on its frozen commit')}"
                f" ({COMMANDE_REGENERER})",
                lignes + [f"   {d.get('path')}" for d in vises],
                vises,
            ),
        )
    en_avance = [
        d for d in depots if _porte_des_commits(d, verifier_cible=d not in perimes)
    ]
    if en_avance:
        resolutions.append(
            resolution_terminaux(
                verifier_manifeste,
                en_avance,
                t(
                    "HEAD carries commits its freeze or its manifest target lacks: a terminal tab opens on each of these repositories."
                ),
            )
        )
    if details:
        return Resultat(nom, ALERTE, resume, _limiter(details), resolutions=resolutions)
    return Resultat(nom, OK, resume, resolutions=resolutions)


def _porte_des_commits(depot, verifier_cible=True):
    """Vrai quand HEAD de `depot` porte des commits que son gel n'a pas
    (en avance ou décalé du gel), ou, si `verifier_cible`, que sa cible du
    manifeste local n'a pas. La cible d'un manifeste local périmé ne dit
    rien de vrai : l'appelant ne la fait pas compter."""
    gel = depot.get("freeze") or {}
    if gel.get("ahead") or gel.get("alignment") in ("en_avance", "decale"):
        return True
    return bool(
        verifier_cible and depot.get("state") in ETATS_MESURES and depot.get("ahead")
    )


OUVRIR_TERMINAUX = "ouvrir_terminaux"


# L'icône des entrées « Ouvrir terminaux sur (…) ».
ICONE_TERMINAUX = "💻"


def libelle_terminaux(verification):
    """« 💻 Ouvrir terminaux sur (<icône> <titre>) » : l'entrée du menu
    qui ouvre les onglets des dépôts que `verification` trouve en avance."""
    return f"{ICONE_TERMINAUX} {t('Open terminals on')} ({titre(verification)})"


def resolution_terminaux(verification, depots, explication, decrire=None):
    """La résolution permanente OUVRIR_TERMINAUX sur `depots`, expliquée
    par `explication` suivie d'une ligne par dépôt : `decrire(dépôt)`, son
    chemin par défaut. La même ligne le décrit dans la liste du choix."""
    decrire = decrire or (lambda d: d["path"])
    return Resolution(
        OUVRIR_TERMINAUX,
        libelle_terminaux(verification),
        [explication] + [f"   {decrire(d)}" for d in depots],
        depots,
        permanente=True,
        decrire=decrire,
    )


REGENERER = "regenerer"
VOIR_MODIFS = "voir_modifs"
COMMANDE_REGENERER = "make repo_configure_all FREEZE=1"
MESSAGE_COMMITS_EN_DANGER = "Local commits nothing else holds would be discarded by the sync. Put them on a branch of your own first:"


EPINGLES = "epingles"
# Le libellé, clé de traduction, de chaque verdict de
# `erplibre_home_versions.pins_off_freeze`.
ECARTS_EPINGLE = {
    versions.PIN_BELOW: "contract pin behind its freeze",
    versions.PIN_ABOVE: "freeze below its contract pin",
    versions.PIN_MAJOR: "contract major differs from its freeze",
}


def _ligne_epingle(ecart):
    """« <verdict> : <épingle> X.Y, contrat gelé X.Z (<clone> <gel>) »."""
    libelle = ECARTS_EPINGLE.get(ecart["verdict"], ecart["verdict"])
    return (
        f"{t(libelle)} : {ecart['required']} {ecart['pin']},"
        f" {t('frozen contract')} {ecart['frozen']}"
        f" ({ecart['path']} {ecart['freeze'][:10]})"
    )


def resolution_epingles(ecarts):
    """La résolution EPINGLES sur les écarts PIN_BELOW de `ecarts`, ou None
    quand il n'y en a pas : monter l'épingle au contrat gelé est sûr, la
    MAJEURE étant la même. PIN_ABOVE et PIN_MAJOR restent des lignes du
    rapport : la réponse est de déplacer le gel ou d'adapter ERPLibre."""
    a_monter = [e for e in ecarts if e["verdict"] == versions.PIN_BELOW]
    if not a_monter:
        return None
    return Resolution(
        EPINGLES,
        t("📌 Raise the contract pins to their frozen contracts"),
        [
            t(
                "These contract pins require less than the frozen commit delivers, with the same MAJOR: the pin is raised to the frozen contract, so a clone older than the freeze is refused again."
            )
        ]
        + [f"   {_ligne_epingle(e)}" for e in a_monter],
        a_monter,
    )


def manifeste_perime(donnees):
    """Les dépôts dont le manifeste local, en checkout gelé, vise un autre
    commit que le « freeze-revision » de `manifest/` : le manifeste local a
    été généré avant le dernier gel. Leur écart à sa cible (« en_avance »,
    « decale ») ne dit alors rien de vrai, et la réponse est de le
    régénérer. Hors d'un checkout gelé, la cible est une branche : rien
    n'est périmé de cette façon."""
    from script.git import manifest_freeze

    if donnees.get("mode") != "frozen":
        return []
    return [
        d
        for d in donnees.get("repos") or []
        if d.get("freeze_revision")
        and manifest_freeze.is_sha((d.get("revision") or "").lower())
        and d["revision"].lower() != d["freeze_revision"].lower()
    ]


def non_epingles(donnees):
    """Les dépôts gelés dans `manifest/` que le manifeste local, en checkout
    gelé, laisse suivre leur branche (sa cible n'est pas un commit) et qui
    ne sont pas sur leur gel. Le manifeste local a été généré sans ce gel :
    le régénérer les y pose. Hors d'un checkout gelé, suivre sa branche est
    la règle : aucun n'est rendu."""
    from script.git import manifest_freeze

    if donnees.get("mode") != "frozen":
        return []
    return [
        d
        for d in donnees.get("repos") or []
        if d.get("freeze_revision")
        and not manifest_freeze.is_sha((d.get("revision") or "").lower())
        and freeze_resolution.hors_gel(d)
    ]


def _ligne_gel(depot):
    alignement = freeze_resolution.hors_gel(depot)
    return f"   {depot['path']} — {t(ECARTS_GEL.get(alignement, alignement))}"


def _a_resoudre(depot, gele):
    """L'écart de `depot` à son gel quand une résolution s'y applique,
    sinon None. SANS_GEL ne compte que dans un checkout gelé (`gele`) : un
    dépôt sans gel y fait exception. En mode branches, chaque dépôt suit
    sa branche, et les gels des fragments communs aux versions ne font pas
    de chaque autre dépôt une exception à geler."""
    alignement = freeze_resolution.hors_gel(depot)
    if alignement == freeze_resolution.SANS_GEL and not gele:
        return None
    return alignement


def resolutions_gel(ctx, depots, gele):
    """Les résolutions des dépôts hors de leur gel, classés par
    `freeze_resolution.classer`, `gele` vrai dans un checkout gelé (mode
    « frozen » de `repo_state`). Un `git status` par dépôt hors du gel, et
    pour eux seuls, dit lesquels ont des fichiers modifiés."""
    candidats = [d for d in depots if _a_resoudre(d, gele)]
    if not candidats:
        return []

    def est_sale(depot):
        fait = ctx.lancer(
            ["git", "-C", depot["path"], "status", "--porcelain"],
            forme="git -C <dépôt> status --porcelain",
        )
        return fait.returncode != 0 or bool(fait.stdout.strip())

    classes = freeze_resolution.classer(candidats, est_sale)
    resolutions = []
    # En checkout gelé, un dépôt en avance sur son gel ou divergé revient
    # d'abord à son gel, comme en production ; avancer le gel reste proposé
    # ensuite au dépôt en avance, et le divergé garde sa commande de
    # comparaison. Une HEAD détachée dont rien d'autre ne tient les commits
    # est refusée au moment d'agir (`freeze_resolution.remettre_au_gel`),
    # dépôt par dépôt.
    en_avance = [
        d
        for d in classes[freeze_resolution.MAJ_GEL]
        if gele and d.get("freeze_revision")
    ]
    decales = [
        d
        for d in classes[freeze_resolution.MANUELS]
        if gele
        and d.get("freeze_revision")
        and freeze_resolution.hors_gel(d) == "decale"
    ]
    remettre = classes[freeze_resolution.REMETTRE] + en_avance + decales
    if remettre:
        lignes = [
            t(
                "Moves these clones only: the local manifest is not updated, so the next sync puts them back on what it targets; Switch to production updates it."
            ),
            t(
                "Behind their freeze, or missing the frozen commit: HEAD is detached on the frozen commit, fetched first from the manifest URL when the clone lacks it."
            ),
        ]
        if en_avance or decales:
            lignes.append(
                t(
                    "In a frozen checkout, a repository ahead of or diverged from its freeze comes back to it the same way, as in production; its branch keeps its commits, and a detached HEAD whose commits nothing else holds is refused."
                )
            )
        resolutions.append(
            Resolution(
                freeze_resolution.REMETTRE,
                f"📍 {t('Put back on the freeze:')} {len(remettre)}"
                f" {t('repositories')}",
                lignes + [_ligne_gel(d) for d in remettre],
                remettre,
            )
        )
    maj = classes[freeze_resolution.MAJ_GEL]
    if maj:
        resolutions.append(
            Resolution(
                freeze_resolution.MAJ_GEL,
                f"🧊 {t('Update the freeze to HEAD:')} {len(maj)} {t('repositories')}",
                [
                    t(
                        "HEAD carries commits the freeze lacks, or the repository has no freeze yet: the freeze moves to HEAD in the manifest that declares the repository, manifest/ or private/manifest/, for each HEAD already pushed; the others are named with the push to make first."
                    )
                ]
                + [_ligne_gel(d) for d in maj],
                maj,
            )
        )
    sales = classes[freeze_resolution.SALES]
    if sales:
        resolutions.append(
            Resolution(
                VOIR_MODIFS,
                f"📝 {t('Show the modified files:')} {len(sales)} {t('repositories')}",
                [
                    t(
                        "Skipped, modified files: commit or stash them, then run the check again."
                    )
                ]
                + [_ligne_gel(d) for d in sales],
                sales,
            )
        )

    def comparer(depots):
        return [
            f"   git -C {d['path']} log --oneline --left-right"
            f" HEAD...{(d.get('freeze_revision') or '')[:10]}"
            for d in depots
        ]

    if decales:
        resolutions.append(
            Resolution(
                None,
                "",
                [
                    t(
                        "Diverged from their freeze, also offered in Put back on the freeze: HEAD and the freeze both carry commits, or the shallow clone hides the gap. Compare first with:"
                    )
                ]
                + comparer(decales),
            )
        )
    a_la_main = [d for d in classes[freeze_resolution.MANUELS] if d not in decales]
    if a_la_main:
        resolutions.append(
            Resolution(
                None,
                "",
                [
                    t(
                        "To settle by hand: HEAD and the freeze both carry commits, or the shallow clone hides the gap. Compare with:"
                    )
                ]
                + comparer(a_la_main),
            )
        )
    return resolutions


# Les alignements de « freeze » (repo_state.ecart_gel) dont le commit gelé
# est résolu dans le clone et son historique lisible : l'écart d'une branche
# au gel s'y mesure. « introuvable », « indetermine » (clone tronqué) et
# « erreur » ne donneraient qu'un compte faux.
GEL_MESURABLE = ("conforme", "en_avance", "en_retard", "decale")


def _mesure_head(plus, moins):
    """« (+plus −moins) », l'écart d'une branche à HEAD, en vert quand la
    branche porte des commits que HEAD n'a pas."""
    texte = f"(+{plus} −{moins})"
    return todo_couleur.vert(texte) if plus else texte


def _mesure_gel(plus, moins):
    """« · gel +plus −moins » en magenta, l'écart au commit gelé d'une
    pointe qui porte `plus` commits qu'il n'a pas ; "" sans avance."""
    if not plus:
        return ""
    texte = f"{t('freeze')} +{plus} −{moins}"
    return f" · {todo_couleur.magenta(texte)}"


def legende_branches():
    """La ligne qui dit ce que mesure chaque teinte de « Branches des
    dépôts » : « (+n −m) » l'écart à HEAD, vert seulement quand la branche
    porte des commits que HEAD n'a pas, comme `_mesure_head` ; le magenta
    l'écart au commit gelé de `manifest/`."""
    vert_si_avance = t(
        "branch against HEAD, in green when it carries commits HEAD lacks"
    )
    return (
        f"{t('Legend')} : (+n −m) {vert_si_avance} · "
        f"{todo_couleur.magenta(t('freeze') + ' +n −m')}"
        f" {t('against the freeze commit of manifest/')}"
    )


def _decrire_en_avance(sur_head, sur_gel):
    """Le `decrire` du choix des onglets : le chemin du dépôt suivi de ce
    qu'il porte en avance, chaque sorte dans la teinte de sa mesure."""

    def decrire(depot):
        marques = []
        if depot["path"] in sur_head:
            marques.append(todo_couleur.vert(t("ahead of HEAD")))
        if depot["path"] in sur_gel:
            marques.append(todo_couleur.magenta(t("ahead of freeze")))
        return " · ".join([depot["path"]] + marques)

    return decrire


def verifier_branches(ctx):
    """Les branches locales des dépôts d'addons dont la pointe n'est pas
    HEAD, et ce que HEAD ou ces branches portent de plus que le
    « freeze-revision » de `manifest/`. git-repo laisse HEAD détaché : une
    branche ouverte par « repo start », ou un travail commité sur une
    branche puis quitté par une synchronisation, reste en dehors de ce que
    le checkout exécute.

    Deux mesures, deux teintes. Contre HEAD, en vert : une branche qui
    porte des commits absents de HEAD est signalée ; une branche seulement
    en retard sur HEAD est une information. Contre le commit gelé, en
    magenta : HEAD ou une branche en avance sur lui porte du travail qu'un
    gel n'a pas encore retenu, une information. Une branche ne reçoit cette
    mesure que si elle porte des commits que ni HEAD ni le gel n'ont : sans
    eux, son écart au gel ne répète que l'avance de HEAD, déjà sur sa
    propre ligne. Une ligne de légende ouvre
    le détail quand la seconde mesure y paraît. Chaque ligne nomme la
    branche extraite et se termine en orange sur le nombre de commits de la
    branche qu'aucune ref distante connue n'a, quand il y en a."""
    nom = titre(verifier_branches)
    donnees, erreur = ctx.snapshot()
    if donnees is None:
        return Resultat(
            nom,
            ECHEC,
            t("unreadable output"),
            _limiter(erreur.strip().splitlines()),
        )
    depots = [d for d in donnees.get("repos") or [] if d.get("head")]
    if not depots:
        return Resultat(nom, SAUTE, t("no local manifest"))

    def compter(depot, gauche, droite, forme):
        """(commits de `gauche` seuls, de `droite` seuls), ou (None, None)
        quand git ne répond pas."""
        compte = ctx.lancer(
            [
                "git",
                "-C",
                depot["path"],
                "rev-list",
                "--left-right",
                "--count",
                f"{gauche}...{droite}",
            ],
            forme=f"git -C <dépôt> rev-list --left-right --count {forme}",
        )
        try:
            seul_gauche, seul_droite = map(int, compte.stdout.split())
        except ValueError:
            return None, None
        return seul_gauche, seul_droite

    def avance_propre(depot, sha, gel):
        """Le nombre de commits de `sha` que n'ont ni HEAD ni `gel`, 0
        quand git ne répond pas."""
        compte = ctx.lancer(
            [
                "git",
                "-C",
                depot["path"],
                "rev-list",
                "--count",
                sha,
                "--not",
                "HEAD",
                gel,
            ],
            forme="git -C <dépôt> rev-list --count <branche> --not HEAD <gel>",
        )
        try:
            return int(compte.stdout.strip())
        except ValueError:
            return 0

    def gel_mesurable(depot):
        gel = depot.get("freeze") or {}
        if gel.get("alignment") in GEL_MESURABLE:
            return depot.get("freeze_revision")
        return None

    def examiner(depot):
        refs = ctx.lancer(
            [
                "git",
                "-C",
                depot["path"],
                "for-each-ref",
                "--format=%(refname:short) %(objectname)",
                "refs/heads",
            ],
            forme="git -C <dépôt> for-each-ref refs/heads",
        )
        gel = gel_mesurable(depot)
        ecarts = []
        for ligne in refs.stdout.splitlines():
            branche, _, sha = ligne.rpartition(" ")
            if not sha or sha == depot["head"]:
                continue
            seul_head, seul_branche = compter(depot, "HEAD", sha, "HEAD...<branche>")
            hors_gel = (None, None)
            if gel and seul_branche and avance_propre(depot, sha, gel):
                retard_gel, avance_gel = compter(depot, gel, sha, "<gel>...<branche>")
                hors_gel = (avance_gel, retard_gel)
            non_pousses = _compter_non_pousses(ctx, depot, sha)
            ecarts.append((branche, seul_branche, seul_head, hors_gel, non_pousses))
        return ecarts

    rendus = ctx.en_parallele(examiner, depots)
    avec_travail, head_hors_gel, en_retard = [], [], []
    sur_head, sur_gel = set(), set()
    a_ouvrir = []
    for depot, ecarts in zip(depots, rendus):
        extraite = _branche_extraite(depot)
        gel = depot.get("freeze") or {}
        if gel_mesurable(depot) and gel.get("ahead"):
            sur_gel.add(depot["path"])
            head_hors_gel.append(
                f"{depot['path']} : HEAD"
                f"{_mesure_gel(gel['ahead'], gel.get('behind') or 0)}"
                f"{extraite}"
            )
        for branche, plus, moins, (
            avance_gel,
            retard_gel,
        ), non_pousses in ecarts:
            fin = (
                _mesure_gel(avance_gel, retard_gel)
                + extraite
                + _marque_non_pousses(non_pousses)
            )
            if avance_gel:
                sur_gel.add(depot["path"])
            if plus is None or plus:
                sur_head.add(depot["path"])
            if plus is None:
                avec_travail.append(f"{depot['path']} : {branche}{fin}")
            elif plus:
                avec_travail.append(
                    f"{depot['path']} : {branche} {_mesure_head(plus, moins)}{fin}"
                )
            else:
                en_retard.append(
                    f"{depot['path']} : {branche} {_mesure_head(0, moins)}{fin}"
                )
        if depot["path"] in sur_head | sur_gel:
            a_ouvrir.append(depot)
    if not avec_travail and not en_retard and not head_hors_gel:
        return Resultat(
            nom,
            OK,
            f"{_depots(len(depots))}, {t('no local branch off HEAD')}",
        )
    morceaux = []
    if avec_travail:
        morceaux.append(f"{len(avec_travail)} {t('with commits HEAD lacks')}")
    if en_retard:
        morceaux.append(f"{len(en_retard)} {t('behind HEAD')}")
    if sur_gel:
        morceaux.append(f"{_depots(len(sur_gel))} {t('ahead of freeze')}")
    resolutions = []
    if a_ouvrir:
        resolutions.append(
            resolution_terminaux(
                verifier_branches,
                a_ouvrir,
                t(
                    "A local branch carries commits HEAD lacks, or HEAD or a branch carries commits the freeze lacks: a terminal tab opens on each of these repositories."
                ),
                decrire=_decrire_en_avance(sur_head, sur_gel),
            )
        )
    details = _limiter(avec_travail + head_hors_gel + en_retard)
    if sur_gel:
        details.insert(0, legende_branches())
    return Resultat(
        nom,
        ALERTE if avec_travail else INFO,
        " · ".join(morceaux),
        details,
        resolutions=resolutions,
    )


def _resultat_hooks(nom, ligne, resolution):
    """Le Resultat d'une ligne d'état de todo_etat (hooks, dépendances npm
    de l'application), non vide : OK sous la coche, sinon une alerte qui
    offre `resolution`."""
    icone, _, texte = ligne.partition(" ")
    if icone == todo_etat.OK:
        return Resultat(nom, OK, texte.strip())
    return Resultat(nom, ALERTE, texte.strip(), resolutions=[resolution])


def verifier_hooks(ctx):
    nom = titre(verifier_hooks)
    ctx.noter("git -C . config --get core.hooksPath")
    ctx.noter(
        "test -x "
        + os.path.join(
            todo_etat.CHEMIN_HOOKS_GIT,
            "{" + ",".join(todo_etat.HOOKS_GIT) + "}",
        )
    )
    ligne = todo_etat.ligne_hooks_git(ctx.racine)
    if not ligne:
        return Resultat(nom, SAUTE, t("not a git checkout"))
    return _resultat_hooks(
        nom,
        ligne,
        Resolution(
            HOOKS_GIT,
            f"🪝 {t('Install the git hooks')}",
            [
                t(
                    "core.hooksPath points at script/git/hooks and each hook gets its execution bit, as Execute › Git repository › Settings does."
                )
            ],
        ),
    )


HOOKS_GIT = "hooks_git"


def verifier_hooks_mobile(ctx):
    """Les hooks git de l'application mobile, lus dans SON dépôt : sautée
    quand l'application est absente ou que sa branche extraite n'a pas de
    dossier de hooks, une alerte qui offre de les installer sinon."""
    nom = titre(verifier_hooks_mobile)
    app = todo_etat.APP_MOBILE
    ctx.noter(f"git -C {app} config --get core.hooksPath")
    ctx.noter(f"test -x {os.path.join(app, todo_etat.CHEMIN_HOOKS_MOBILE, '*')}")
    ligne = todo_etat.ligne_hooks_mobile(ctx.racine)
    if not ligne:
        return Resultat(nom, SAUTE, t("no mobile app, or its branch has no git hooks"))
    return _resultat_hooks(
        nom,
        ligne,
        Resolution(
            HOOKS_MOBILE,
            f"📱 {t('Install the mobile app git hooks')}",
            [
                t(
                    "core.hooksPath of the mobile app's repository points at its .githooks, and each hook gets its execution bit; ERPLibre's own settings are not touched."
                )
            ],
        ),
    )


HOOKS_MOBILE = "hooks_mobile"


# ── Environnement ───────────────────────────────────────────────────────


def verifier_venv(ctx):
    """Le venv d'Odoo de la version active, et la version de son Python."""
    nom = titre(verifier_venv)
    cle = todo_etat._lire(os.path.join(ctx.racine, ".erplibre-version"))
    attendu = todo_etat._lire(os.path.join(ctx.racine, ".python-odoo-version"))
    if not cle:
        return Resultat(nom, SAUTE, t("no .erplibre-version"))
    venv = f".venv.{cle}"
    python = os.path.join(venv, "bin", "python")
    sortie = ctx.lancer(
        [os.path.join(ctx.racine, python), "--version"],
        forme=f"{python} --version",
    )
    if sortie.returncode:
        return Resultat(nom, ECHEC, f"{venv} {t('missing or broken')}")
    obtenu = (sortie.stdout or sortie.stderr).strip()
    if attendu and obtenu != f"Python {attendu}":
        return Resultat(nom, ALERTE, f"{venv} : {obtenu}, {t('expected')} {attendu}")
    return Resultat(nom, OK, f"{venv} · {obtenu}")


MAJ_VENVS = "maj_venvs"


def cles_du_catalogue(racine):
    """Les clés de version (« odoo18.0_python3.12.16 ») du catalogue
    conf/supported_version_erplibre.json, ou un ensemble vide s'il est
    illisible : rien n'est alors déclaré obsolète."""
    try:
        with open(os.path.join(racine, todo_etat.CATALOGUE)) as fh:
            return set(json.load(fh))
    except (OSError, ValueError):
        return set()


def remplacant(version, cles):
    """La clé du catalogue pour la même version d'Odoo que `version`, ou
    None : « odoo18.0_python3.12.10 » donne « odoo18.0_python3.12.16 »."""
    odoo = version.split("_python", 1)[0]

    def python(cle):
        return tuple(
            int(n) if n.isdigit() else 0 for n in cle.split("_python", 1)[-1].split(".")
        )

    candidates = [c for c in cles if c.split("_python", 1)[0] == odoo]
    return max(candidates, key=python) if candidates else None


def _ecarts_venv(ctx, choix):
    """L'écart d'un venv (une entrée de `drift.venvs`) à ce qu'il doit
    porter : {"venv", "ecarts": [lignes], "info": [lignes], "erreur"}.
    Un venv d'Odoo passe par la simulation de Poetry, contre le lock de la
    racine pour la version active et contre son propre lock, depuis un
    dossier temporaire, pour une autre ; le venv de l'outillage par
    venv_requirements_drift.py. Rien n'est installé."""
    rendu = {
        "venv": choix["venv"],
        "ecarts": [],
        "info": [],
        "erreur": None,
        "de_trop": [],
        "obsolete": False,
        "remplacant": None,
    }

    def noter_et_lancer(commande, **options):
        ctx.noter(f"{ctx.relatif(commande[0])} {shlex.join(commande[1:])}")
        return subprocess.run(commande, **options)

    if choix["genre"] == "outillage":
        sortie = ctx.lancer(
            [
                os.path.join(choix["venv"], "bin", "python"),
                os.path.join("script", "poetry", "venv_requirements_drift.py"),
                drift.EXIGENCES_OUTILLAGE,
            ],
            forme=(
                f"{choix['venv']}/bin/python"
                " script/poetry/venv_requirements_drift.py"
                f" {drift.EXIGENCES_OUTILLAGE}"
            ),
            delai=DELAI_OUTIL,
        )
        try:
            etat = json.loads(sortie.stdout)
        except ValueError:
            etat = {"erreur": (sortie.stderr or sortie.stdout).strip()}
        if "erreur" in etat:
            rendu["erreur"] = etat["erreur"]
            return rendu
        rendu["ecarts"] += [f"{t('Missing')} {e}" for e in etat["manquantes"]]
        rendu["ecarts"] += [
            f"{t('Out of bounds')} {e['exigence']} ({t('installed')} {e['installee']})"
            for e in etat["hors_bornes"]
        ]
        rendu["de_trop"] = [tuple(paire) for paire in etat["de_trop"]]
        if etat["de_trop"]:
            rendu["info"].append(
                f"{len(etat['de_trop'])} {t('installed but required by nothing')}"
            )
        return rendu

    version = choix["version"]
    cles = cles_du_catalogue(ctx.racine)
    if cles and version not in cles:
        # Un venv bâti avec un Python que le catalogue ne nomme plus n'a
        # pas de lock : il se remplace, il ne se compare pas.
        rendu["obsolete"] = True
        rendu["remplacant"] = remplacant(version, cles)
        rendu["erreur"] = t("obsolete, not in the catalogue") + (
            f" — {t('Odoo uses')} {rendu['remplacant']}" if rendu["remplacant"] else ""
        )
        return rendu
    c = drift.chemins(version)
    for fichier in (c["poetry"], c["lock"]):
        if not os.path.isfile(os.path.join(ctx.racine, fichier)):
            rendu["erreur"] = f"{t('missing:')} {fichier}"
            return rendu
    if choix["active"]:
        simulation = drift.simuler(ctx.racine, version, executer=noter_et_lancer)
    else:
        with drift.projet_temporaire(ctx.racine, version) as projet:
            simulation = drift.simuler(
                ctx.racine, version, executer=noter_et_lancer, projet=projet
            )
    if not simulation["ok"]:
        derniere = (simulation["sortie"].strip().splitlines() or [""])[-1]
        rendu["erreur"] = f"{t('Poetry refuses to compare:')} {derniere}"
        return rendu
    classes = drift.classer(simulation["operations"])
    for action in drift.ECARTS:
        for op in classes.get(action, []):
            versions = (
                op["apres"]
                if action == "Installing"
                else f"{op['avant']} → {op['apres']}"
            )
            rendu["ecarts"].append(f"{op['nom']} {versions}")
    hors_lock = classes.get("Removing", [])
    if hors_lock:
        rendu["info"].append(f"{len(hors_lock)} {t('outside the lock')}")
    return rendu


def verifier_dependances_venvs(ctx):
    """Chaque venv du checkout face à ce qu'il doit porter : un venv
    d'Odoo face à son poetry.lock, le venv de l'outillage face à ses
    exigences. Un venv qui s'en écarte est offert à la résolution « Mettre
    à jour les venvs », qui ne retire rien. Un venv d'Odoo dont la clé n'est
    plus au catalogue est obsolète : sans lock, il est offert au
    remplacement. Un paquet de l'outillage que rien ne demande est offert au
    retrait ; un paquet hors du lock d'un venv d'Odoo reste une
    information."""
    nom = titre(verifier_dependances_venvs)
    active = todo_etat._lire(os.path.join(ctx.racine, ".erplibre-version"))
    candidats = drift.venvs(ctx.racine, active=active)
    if not candidats:
        return Resultat(nom, SAUTE, t("no venv"))
    rendus = ctx.en_parallele(lambda c: _ecarts_venv(ctx, c), candidats, max_workers=4)
    details, a_jour, obsoletes, de_trop = [], [], [], []
    for choix, rendu in zip(candidats, rendus):
        if rendu["erreur"]:
            details.append(f"{choix['venv']} : ❌ {rendu['erreur']}")
            if rendu["obsolete"]:
                obsoletes.append(dict(choix, remplacant=rendu["remplacant"]))
            continue
        de_trop += [
            {"venv": choix["venv"], "paquet": paquet, "version": numero}
            for paquet, numero in rendu["de_trop"]
        ]
        if rendu["ecarts"]:
            details.append(
                f"{choix['venv']} : "
                + _compte(len(rendu["ecarts"]), "difference", "differences")
                + f" — {', '.join(rendu['ecarts'][:6])}"
                + (" …" if len(rendu["ecarts"]) > 6 else "")
            )
            choix = dict(choix, resume=details[-1].split(" : ", 1)[1])
            a_jour.append(choix)
        for info in rendu["info"]:
            details.append(f"{choix['venv']} : ℹ️  {info}")
    erreurs = sum(1 for r in rendus if r["erreur"]) - len(obsoletes)
    resume = f"{len(candidats)} venvs"
    if a_jour:
        resume += f" · {len(a_jour)} {t('to update')}"
    if obsoletes:
        resume += " · " + _compte(len(obsoletes), "obsolete (one)", "obsolete")
    if erreurs:
        resume += " · " + _compte(erreurs, "unreadable (one)", "unreadable")
    resolutions = []
    if a_jour:
        resolutions.append(
            Resolution(
                MAJ_VENVS,
                f"📦 {t('Update the venvs:')} {len(a_jour)}",
                [
                    t(
                        "An Odoo venv gets its lock installed, the active one by the installation, another one from its own lock; the tooling venv gets its missing requirements. A package outside the lock, or required by nothing, stays."
                    )
                ]
                + [f"   {c['venv']} — {c['resume']}" for c in a_jour],
                a_jour,
            )
        )
    if obsoletes:
        resolutions.append(
            Resolution(
                VENVS_OBSOLETES,
                f"🐍 {t('Replace the obsolete Odoo venvs:')} {len(obsoletes)}",
                [
                    t(
                        "A venv built with a Python the catalogue no longer names has no lock. The catalogue's version is installed if its venv is missing, which makes it the active one, then the obsolete venv is deleted, each step on a yes."
                    )
                ]
                + [
                    (
                        f"   {c['venv']} → .venv.{c['remplacant']}"
                        if c["remplacant"]
                        else f"   {c['venv']} → {t('no Odoo version left in the catalogue')}"
                    )
                    for c in obsoletes
                ],
                obsoletes,
            )
        )
    if de_trop:
        resolutions.append(
            Resolution(
                PAQUETS_DE_TROP,
                f"🧹 {t('Remove the packages nothing requires:')} {len(de_trop)}",
                [
                    t(
                        "Installed in the tooling venv, required by no requirement nor by their dependencies: an installation never removes them. The chosen ones are uninstalled with pip."
                    ),
                    "   " + ", ".join(f"{p['paquet']} {p['version']}" for p in de_trop),
                ],
                de_trop,
            )
        )
    if a_jour or erreurs or obsoletes:
        statut = ALERTE
    else:
        statut = INFO if de_trop else OK
    return Resultat(nom, statut, resume, details, resolutions=resolutions)


VENVS_OBSOLETES = "venvs_obsoletes"
PAQUETS_DE_TROP = "paquets_de_trop"


def _mettre_a_jour_venvs(venvs, demander, sortie, mettre_a_jour_venv):
    sortie(t("Venvs to update:"))
    choisis = choisir_depots(
        venvs,
        demander,
        sortie,
        decrire=lambda c: f"{c['venv']} — {c['resume']}",
        tous=t("All venvs"),
    )
    if not choisis or mettre_a_jour_venv is None:
        sortie(t("Nothing changed."))
        return False
    for choix in choisis:
        sortie(f"── {choix['venv']} ──")
        mettre_a_jour_venv(choix)
    return True


def verifier_deps_mobile(ctx):
    """Les dépendances npm de l'application mobile face au package-lock.json
    de sa branche extraite, lues dans les fichiers par
    todo_etat.ligne_deps_mobile : sautée sans l'application ou sans son
    verrou, une alerte qui offre `npm ci` sinon."""
    nom = titre(verifier_deps_mobile)
    app = todo_etat.APP_MOBILE
    ctx.noter(f"cat {os.path.join(app, todo_etat.LOCK_NPM)}")
    ctx.noter(
        "cat "
        + os.path.join(
            app, todo_etat.NODE_MODULES, f"<{t('name')}>", todo_etat.PACKAGE_JSON
        )
    )
    ligne = todo_etat.ligne_deps_mobile(ctx.racine)
    if not ligne:
        return Resultat(nom, SAUTE, t("no mobile app, or no package-lock.json in it"))
    return _resultat_hooks(
        nom,
        ligne,
        Resolution(
            DEPS_MOBILE,
            "🧱 " + t("Install the mobile app's npm dependencies"),
            [
                t(
                    "npm ci, in the mobile app, rebuilds node_modules exactly from the package-lock.json of the branch checked out; it runs after a yes."
                )
            ],
        ),
    )


DEPS_MOBILE = "deps_mobile"


def verifier_disque(ctx):
    nom = titre(verifier_disque)
    sortie = ctx.lancer(["df", "-Pk", ctx.racine], forme="df -Pk .")
    try:
        champs = sortie.stdout.strip().splitlines()[-1].split()
        libre = int(champs[3]) * 1024
    except (IndexError, ValueError):
        return Resultat(nom, SAUTE, t("unreadable output"))
    texte = f"{libre / 1024**3:.1f} Gio {t('free on')} {champs[-1]}"
    if libre < DISQUE_ECHEC:
        return Resultat(nom, ECHEC, texte)
    if libre < DISQUE_ALERTE:
        return Resultat(nom, ALERTE, texte)
    return Resultat(nom, OK, texte)


def _config_odoo(ctx):
    """{clé: valeur} de config.conf, sans les valeurs « False »."""
    valeurs = {}
    texte = todo_etat._lire(os.path.join(ctx.racine, "config.conf"))
    for ligne in texte.splitlines():
        cle, sep, valeur = ligne.partition("=")
        valeur = valeur.strip()
        if sep and valeur and valeur != "False":
            valeurs[cle.strip()] = valeur
    return valeurs


def _port_ouvert(hote, port, delai=1.0):
    try:
        with socket.create_connection((hote, int(port)), timeout=delai):
            return True
    except (OSError, ValueError):
        return False


def verifier_postgresql(ctx):
    """PostgreSQL accepte-t-il les connexions, là où config.conf l'attend ?

    Sans « db_host », Odoo passe par le socket Unix local, et pg_isready
    aussi.
    """
    nom = titre(verifier_postgresql)
    config = _config_odoo(ctx)
    hote = config.get("db_host")
    port = config.get("db_port", "5432")
    pg_isready = shutil.which("pg_isready")
    if pg_isready:
        args = ["pg_isready", "-p", port]
        if hote:
            args += ["-h", hote]
        sortie = ctx.lancer(args)
        texte = sortie.stdout.strip() or sortie.stderr.strip()
        if sortie.returncode == 0:
            return _version_postgresql(ctx, nom, texte, hote, port)
        return Resultat(nom, ECHEC, texte or t("no answer"))
    hote = hote or "localhost"
    ctx.noter(f"python3 -c 'socket.create_connection((\"{hote}\", {port}))'")
    if _port_ouvert(hote, port):
        return Resultat(nom, OK, f"{hote}:{port} {t('accepts connections')}")
    return Resultat(nom, ECHEC, f"{hote}:{port} {t('no answer')}")


def _version_postgresql(ctx, nom, texte, hote, port):
    """Le verdict d'un serveur qui accepte les connexions : ALERTE quand
    il n'est plus le binaire installé (pg_state.DECALAGE), puisque le
    premier chargement d'une bibliothèque, plpgsql par exemple, échouera
    jusqu'à son redémarrage. Les autres défauts de pg_state ne
    concernent qu'une migration."""
    env = dict(os.environ, PGPORT=str(port))
    if hote:
        env["PGHOST"] = hote
    defauts = pg_state.verifier(
        env, lancer=lambda args, **kw: ctx.lancer(args, env=kw.get("env"))
    )
    for _gravite, cle, valeurs in defauts:
        if cle == pg_state.DECALAGE:
            serveur, installee = valeurs
            return Resultat(
                nom,
                ALERTE,
                f"{texte} · {t('running version')} {serveur},"
                f" {t('installed version')} {installee}",
                [t(cle), f"$ {pg_state.COMMANDE_REDEMARRER}"],
                resolutions=[
                    Resolution(
                        REDEMARRER_POSTGRESQL,
                        f"🐘 {t('Restart PostgreSQL')}",
                        [
                            t(
                                "The running server is restarted on its installed binary, with sudo, after a yes. Its open connections close: an Odoo or a migration running on it stops."
                            ),
                            f"   $ {pg_state.COMMANDE_REDEMARRER}",
                        ],
                    )
                ],
            )
    return Resultat(nom, OK, texte)


REDEMARRER_POSTGRESQL = "redemarrer_postgresql"


def verifier_odoo(ctx):
    """Un Odoo écoute-t-il sur le port de config.conf ? Une information :
    un Odoo arrêté n'est pas un défaut."""
    port = _config_odoo(ctx).get("http_port", "8069")
    nom = f"{titre(verifier_odoo)} ({port})"
    ctx.noter(f"python3 -c 'socket.create_connection((\"localhost\", {port}))'")
    if _port_ouvert("localhost", port):
        return Resultat(nom, INFO, t("listening"))
    return Resultat(nom, INFO, t("not running"))


# Le binaire du cache de téléchargement des VM QEMU, là où
# script/install/install_qemu_cache.sh le pose, et le fichier de son code qui
# porte sa version. Chaque correctif du cache incrémente cette constante : un
# binaire qui annonce moins tourne sans les correctifs qui ont suivi.
CACHE_QEMU_BINAIRE = "/usr/local/bin/erplibre_go_qemu_cache"
CACHE_QEMU_SOURCE = os.path.join("script", "qemu_cache", "main.go")
# La clé de sa résolution : rebâtir le cache par la même entrée de TODO que
# Déployer › Cache QEMU › Installer ou réinstaller.
CACHE_QEMU = "cache_qemu"
_VERSION_GO = re.compile(r'^const version = "(\d+(?:\.\d+)*)"', re.MULTILINE)
_VERSION_ANNONCEE = re.compile(r"(\d+(?:\.\d+)+)")


def _version(texte):
    return tuple(int(partie) for partie in texte.split("."))


def verifier_cache_qemu(ctx):
    """Le cache QEMU installé est-il à la version de son code ?

    Absent, il n'est pas un défaut : le cache ne sert qu'à qui déploie des
    VM locales. Installé, `--version` le dit sans réseau ni service ; plus
    ancien que le code, il est une alerte qui nomme l'entrée de TODO qui le
    rebâtit, avec sudo. Plus récent, la branche du checkout est en retard
    sur celle qui l'a bâti : une information.
    """
    nom = titre(verifier_cache_qemu)
    source = todo_etat._lire(os.path.join(ctx.racine, CACHE_QEMU_SOURCE))
    trouvee = _VERSION_GO.search(source)
    if not trouvee:
        return Resultat(nom, SAUTE, t("no version in the cache code"))
    code = trouvee.group(1)
    if not os.path.exists(CACHE_QEMU_BINAIRE):
        return Resultat(
            nom, INFO, t("not installed, {code} in the code").format(code=code)
        )
    sortie = ctx.lancer([CACHE_QEMU_BINAIRE, "--version"], delai=10)
    annoncee = _VERSION_ANNONCEE.search(sortie.stdout)
    if sortie.returncode != 0 or not annoncee:
        return Resultat(nom, ALERTE, t("unreadable output"))
    installee = annoncee.group(1)
    if _version(installee) == _version(code):
        return Resultat(nom, OK, installee)
    texte = t("{installed} installed, {code} in the code").format(
        installed=installee, code=code
    )
    if _version(installee) > _version(code):
        return Resultat(nom, INFO, texte)
    return Resultat(
        nom,
        ALERTE,
        texte,
        resolutions=[
            Resolution(
                CACHE_QEMU,
                t("📥 Rebuild the QEMU cache: {installed} → {code}").format(
                    installed=installee, code=code
                ),
                [
                    t(
                        "Execute › Deploy › QEMU cache › Cache - Install or reinstall builds the binary from the code of this checkout and puts it in place, with sudo; the service then runs the version of the code."
                    )
                ],
            )
        ],
    )


def claude_code_present():
    """Vrai si Claude Code est installé pour ce compte : son exécutable sur
    le PATH, ou son dossier ~/.claude, que sa première ouverture crée."""
    return bool(shutil.which("claude")) or os.path.isdir(
        os.path.expanduser("~/.claude")
    )


def verifier_commandes_claude(ctx):
    """Les commandes Claude déployées suivent-elles leur gabarit ?

    Une commande manquante ou périmée est offerte à la résolution « Déployer
    les commandes Claude ». Quand Claude Code est installé sans
    ~/.claude/commands, chaque commande est manquante ; sans Claude Code, la
    vérification est sautée."""
    nom = titre(verifier_commandes_claude)
    if not ctx.etat_commande_claude or not ctx.commandes_claude:
        return Resultat(nom, SAUTE, t("not available"))
    dossier = os.path.expanduser("~/.claude/commands")
    if not os.path.isdir(dossier) and not claude_code_present():
        return Resultat(nom, SAUTE, t("Claude Code is not set up"))
    a_jour = t("up to date")
    hors_depot = t("not in the repository")
    details, a_deployer, fautives = [], [], 0
    ctx.noter(f"diff ~/.claude/commands/<{t('name')}>.md conf/<{t('template')}>")
    for commande, gabarit in sorted(ctx.commandes_claude.items()):
        deploye = os.path.join(dossier, f"{commande}.md")
        source = os.path.join(ctx.racine, "conf", gabarit)
        etat = ctx.etat_commande_claude(deploye, source)
        if etat == a_jour:
            continue
        fautives += 1
        details.append(f"/{commande} : {etat}")
        if etat != hors_depot:
            a_deployer.append({"commande": commande, "gabarit": gabarit, "etat": etat})
    if not fautives:
        return Resultat(nom, OK, f"{len(ctx.commandes_claude)} {t('up to date')}")
    resolutions = []
    if a_deployer:
        resolutions.append(
            Resolution(
                CLAUDE,
                f"🤖 {t('Deploy the Claude commands:')} {len(a_deployer)}",
                [
                    t(
                        "Each chosen command is copied from its template in conf/ to ~/.claude/commands: a stale copy keeps its git identity, a missing /commit asks for one."
                    )
                ]
                + [f"   /{c['commande']} — {c['etat']}" for c in a_deployer],
                a_deployer,
            )
        )
    return Resultat(
        nom,
        ALERTE,
        f"{fautives} / {len(ctx.commandes_claude)}",
        details,
        resolutions=resolutions,
    )


CLAUDE = "commandes_claude"

SKILLS_ODOO = "skills_odoo"
SCRIPT_SKILLS_ODOO = "script/claude/sync_odoo_skills.sh"
# L'installation rapatrie skills/ d'Odoo : le script se borne lui-même à 45 s
# par accès réseau, ce délai le couvre.
DELAI_SKILLS_ODOO = 150


def verifier_skills_odoo(ctx):
    """Les skills d'agent d'Odoo sont-elles installées au commit que note
    conf/odoo_skills/UPSTREAM, et chaque renvoi des ERPLIBRE.md a-t-il sa
    cible ?

    Lit la copie installée par `sync_odoo_skills.sh --status`, sans réseau.
    Une skill manquante ou d'un autre commit est offerte à la résolution
    « Installer les skills Odoo » ; un renvoi sans cible se corrige à la
    main, dans l'ERPLIBRE.md. Sautée sur une branche sans le script, ou
    sans Claude Code."""
    nom = titre(verifier_skills_odoo)
    if not os.path.isfile(os.path.join(ctx.racine, SCRIPT_SKILLS_ODOO)):
        return Resultat(nom, SAUTE, t("not available"))
    if not claude_code_present():
        return Resultat(nom, SAUTE, t("Claude Code is not set up"))
    sortie = ctx.lancer(
        ["bash", SCRIPT_SKILLS_ODOO, "--status"],
        forme=f"{SCRIPT_SKILLS_ODOO} --status",
    )
    lignes = [ligne for ligne in (sortie.stdout + sortie.stderr).splitlines() if ligne]
    if sortie.returncode == 0:
        return Resultat(nom, OK, lignes[-1] if lignes else t("installed"))
    if sortie.returncode == 3:
        return Resultat(
            nom, ALERTE, t("references without target in ERPLIBRE.md"), lignes
        )
    if sortie.returncode != 1:
        return Resultat(nom, ECHEC, lignes[-1] if lignes else "?", lignes)
    return Resultat(
        nom,
        ALERTE,
        t("missing or out of date"),
        lignes,
        resolutions=[
            Resolution(
                SKILLS_ODOO,
                f"🧠 {t('Install the Odoo skills')}",
                [
                    t(
                        "Fetches skills/ from Odoo's repository at the commit noted in conf/odoo_skills/UPSTREAM, about 8 MB, and installs it under .claude/skills: the ERPLIBRE.md files stay as they are."
                    )
                ],
            )
        ],
    )


def _installer_skills_odoo(ctx, sortie, lancer=None):
    """Lance l'installation au commit noté et en recopie la sortie. Rend
    True si elle a réussi."""
    lancer = lancer or subprocess.run
    sortie(f"   $ {SCRIPT_SKILLS_ODOO}")
    try:
        fait = lancer(
            ["bash", SCRIPT_SKILLS_ODOO],
            cwd=ctx.racine,
            capture_output=True,
            text=True,
            timeout=DELAI_SKILLS_ODOO,
        )
    except (OSError, subprocess.TimeoutExpired) as exc:
        sortie(f"❌ {t('Odoo skills not installed.')} {exc}")
        return False
    for ligne in (fait.stdout + fait.stderr).splitlines():
        if ligne.strip():
            sortie(f"   {ligne}")
    sortie(
        f"✅ {t('Odoo skills installed!')}"
        if fait.returncode == 0
        else f"❌ {t('Odoo skills not installed.')}"
    )
    return fait.returncode == 0


TELEMETRIE = "hooks_telemetrie"

# Le nom d'un endroit de pose, clé de traduction, par sa clé dans `pose`.
_LIBELLES_ENDROITS = {"global": "global", "depot": "repository"}


def verifier_hooks_telemetrie(ctx):
    """Les hooks de télémétrie des agents, aux deux endroits où ils se posent.

    Chaque endroit est lu par `script.todo.assistant.agents.pose`, sans rien
    écrire. Un endroit qui porte la forme antérieure, une pose partielle ou,
    pour le global, un interpréteur ou un script introuvable est offert à la
    résolution « Réécrire les hooks de télémétrie », qui repose au même
    endroit. La forme antérieure sort en 2 quand son script manque, ce qui
    bloque chaque appel d'outil et chaque requête des sessions qui lisent le
    fichier : la forme antérieure au script introuvable est un échec, et non
    un avertissement. Sous la forme sûre, un fichier introuvable fait
    seulement taire la télémétrie. Un fichier illisible n'est jamais réécrit,
    et ce qui manque au hook du dépôt s'installe à la main. Des hooks posés
    aux deux endroits écrivent deux fois chaque événement de ce dépôt et
    lancent deux processus, sans fausser le décompte, qui apparie les
    événements par `tool_use_id` : c'est une information. Aucun hook posé
    en est une aussi, la télémétrie étant facultative. Sautée sans Claude
    Code."""
    from script.todo.assistant.agents import journal, pose

    nom = titre(verifier_hooks_telemetrie)
    if not claude_code_present():
        return Resultat(nom, SAUTE, t("Claude Code is not set up"))
    ctx.noter(
        f"grep {pose.SIGNATURE} {pose.CHEMINS[pose.GLOBAL]} {pose.CHEMINS[pose.DEPOT]}"
    )
    etat = pose.etat(racine_depot=ctx.racine)
    anciennes = pose.anciennes_formes(racine_depot=ctx.racine)
    manquants = pose.introuvables(racine_depot=ctx.racine)
    total = len(journal.EVENEMENTS)
    details, a_reposer, illisibles, bloquants = [], [], [], []
    for endroit in (pose.GLOBAL, pose.DEPOT):
        chemin, actifs = etat[endroit]
        if actifs is None:
            illisibles.append(chemin)
            details.append(f"{chemin} : {t('unreadable settings')}")
            continue
        if not actifs:
            continue
        details.append(f"{chemin} : {len(actifs)}/{total}")
        if endroit in anciennes:
            details.append(
                f"   {t('older form, which blocks Claude Code once its script goes missing')}"
            )
        if len(actifs) < total:
            details.append(f"   {t('some events have no hook')}")
        for absent in manquants.get(endroit, ()):
            # Seul le script manquant fait sortir la forme antérieure en 2 ;
            # un interpréteur introuvable sort en 127, qui ne bloque rien.
            if endroit in anciennes and pose.SIGNATURE in absent:
                bloquants.append(endroit)
                texte = t(
                    "older form with its script missing: Claude Code refuses every tool call and prompt now:"
                )
            else:
                texte = t("names a missing file, nothing is recorded:")
            details.append(f"   {texte} {absent}")
        # Reposer le global y écrit les chemins de ce checkout, ce qui répare
        # un fichier introuvable ; celui du dépôt les nomme déjà depuis ce
        # checkout, et le reposer n'y changerait rien.
        if (
            endroit in anciennes
            or len(actifs) < total
            or (endroit == pose.GLOBAL and endroit in manquants)
        ):
            a_reposer.append(endroit)
    poses = [e for e in (pose.GLOBAL, pose.DEPOT) if etat[e][1]]
    resolutions = []
    if a_reposer:
        endroits = ", ".join(t(_LIBELLES_ENDROITS[e]) for e in a_reposer)
        resolutions.append(
            Resolution(
                TELEMETRIE,
                f"📡 {t('Rewrite the telemetry hooks:')} {endroits}",
                [
                    t(
                        "The hooks are installed again where they are, in the safe form that never blocks Claude Code: only our entries are replaced, the other hooks of the file stay."
                    )
                ],
                list(a_reposer),
            )
        )
    if len(poses) == 2:
        details.append(
            t(
                "installed in both places: each event of this repository is written twice and starts two hook processes"
            )
        )
        resolutions.append(
            Resolution(
                None,
                "",
                [t("Remove one of the two from Assistant › IA › Telemetry hooks.")],
            )
        )
    # Le hook du dépôt nomme `python3` du PATH et le script depuis ce
    # checkout : ce qui y manque s'installe, aucune pose ne le remplace.
    absents_depot = [] if pose.DEPOT in a_reposer else manquants.get(pose.DEPOT, ())
    if absents_depot:
        resolutions.append(
            Resolution(
                None,
                "",
                [
                    t(
                        "The repository's hooks name python3 from the PATH and their script from this checkout: install what is missing, or remove those hooks from Assistant › IA › Telemetry hooks."
                    )
                ]
                + [f"   {chemin}" for chemin in absents_depot],
            )
        )
    if illisibles:
        resolutions.append(
            Resolution(
                None,
                "",
                [t("Unreadable settings are never rewritten: fix the file by hand.")]
                + [f"   {chemin}" for chemin in illisibles],
            )
        )
    if bloquants:
        return Resultat(
            nom, ECHEC, t("Claude Code blocked"), details, resolutions=resolutions
        )
    if a_reposer or absents_depot or illisibles:
        return Resultat(
            nom,
            ALERTE,
            t("to repair") if a_reposer else t("to check by hand"),
            details,
            resolutions=resolutions,
        )
    if not poses:
        return Resultat(nom, INFO, t("none installed"))
    if len(poses) == 2:
        return Resultat(nom, INFO, t("both"), details, resolutions=resolutions)
    return Resultat(
        nom, OK, f"{t(_LIBELLES_ENDROITS[poses[0]])} {total}/{total}", details
    )


def _reposer_hooks_telemetrie(ctx, endroits, sortie, poser=None):
    """Repose les hooks de télémétrie à chacun des `endroits`, par
    `pose.poser` par défaut. Rend True si au moins un fichier a été écrit ;
    un refus de `poser` (fichier devenu illisible) est affiché, et les
    autres endroits passent quand même."""
    from script.todo.assistant.agents import pose

    poser = poser or pose.poser
    change = False
    for endroit in endroits:
        try:
            chemin = poser(endroit, racine_depot=ctx.racine)
        except OSError as souci:
            sortie(f"❌ {souci}")
            continue
        change = True
        sortie(f"✅ {t('Telemetry hooks rewritten:')} {chemin}")
        if endroit == pose.DEPOT:
            sortie(f"   {t('That file is tracked by git.')}")
    return change


def _poids(octets):
    """Une taille lisible, à l'unité du disque : « 3.2 Mio »."""
    for unite, facteur in (("Gio", 1024**3), ("Mio", 1024**2), ("Kio", 1024)):
        if octets >= facteur:
            return f"{octets / facteur:.1f} {unite}"
    return f"{octets} o"


def verifier_journaux(ctx):
    """Les journaux de session du TODO : combien, quel poids, privés ?

    Ils vivent dans le home, communs à tous les checkouts du compte (voir
    todo_journal). Le caviardage n'étant qu'un dernier rempart, un fichier
    ou un dossier lisible par d'autres comptes est une alerte.
    """
    nom = titre(verifier_journaux)
    dossier = todo_journal.dossier_journaux()
    affiche = dossier.replace(os.path.expanduser("~"), "~", 1)
    ctx.noter(f"ls -l {affiche}/{todo_journal.PREFIXE}*{todo_journal.SUFFIXE}")
    if os.environ.get("ERPLIBRE_TODO_LOG", "").strip() == "0":
        return Resultat(nom, SAUTE, t("disabled (ERPLIBRE_TODO_LOG=0)"))
    if not os.path.isdir(dossier):
        return Resultat(nom, INFO, f"{t('no log yet')} · {affiche}")
    journaux = []
    for entree in os.scandir(dossier):
        if (
            entree.name.startswith(todo_journal.PREFIXE)
            and entree.name.endswith(todo_journal.SUFFIXE)
            and entree.is_file(follow_symlinks=False)
        ):
            fiche = entree.stat(follow_symlinks=False)
            journaux.append((fiche.st_mtime, entree.name, fiche))
    if not journaux:
        return Resultat(nom, INFO, f"{t('no log yet')} · {affiche}")
    journaux.sort()
    poids = sum(fiche.st_size for _, _, fiche in journaux)
    resume = f"{_compte(len(journaux), 'log', 'logs')}, {_poids(poids)} · {affiche}"
    details = [
        f"{t('newest:')} {journaux[-1][1]} ({_poids(journaux[-1][2].st_size)})",
        f"{t('oldest:')} {journaux[0][1]}",
    ]
    # La session en cours : un TODO lancé avec ERPLIBRE_TODO_LOG=0, ou dont
    # le journal n'a pas pu s'ouvrir, n'en a pas ; la copie de l'affichage
    # dit si ce que le TODO montre y arrive aussi.
    courant = todo_journal.session_en_cours()
    if courant:
        copie = t("display copied") if courant["affichage"] else t("display not copied")
        details.append(f"{t('current session:')} {courant['nom']} ({copie})")
    # Les bits « groupe » et « autres » : ni le dossier ni un journal ne
    # doivent en porter.
    ouverts = [n for _, n, fiche in journaux if fiche.st_mode & 0o077]
    if os.stat(dossier).st_mode & 0o077:
        ouverts.insert(0, f"{affiche}/")
    # Le contenu : ce que le caviardage a laissé passer, par fichier et
    # numéro de ligne, sans jamais la valeur.
    ctx.noter("todo_journal.secrets_suspects(<journal>)")
    suspects = []
    for _date, nom_journal, _fiche in journaux:
        for numero, nature in todo_journal.analyser(os.path.join(dossier, nom_journal)):
            suspects.append(f"{nom_journal}:{numero} — {t(nature)}")
    if suspects:
        details.append(f"{t('Possible secrets:')} {len(suspects)}")
        details += _limiter(suspects)
        details.append(t("Delete these logs, or teach redact_secrets the missing form"))
    if ouverts:
        details.append(f"{t('readable by others:')} {', '.join(_limiter(ouverts))}")
    if ouverts or suspects:
        return Resultat(nom, ALERTE, resume, details)
    if poids >= JOURNAUX_ALERTE:
        return Resultat(nom, ALERTE, resume, details)
    return Resultat(nom, OK, resume, details)


def _imprimable(texte):
    """`texte` sans caractère de contrôle, chacun remplacé par « ? » : un
    chemin lu dans une unité systemd peut en porter."""
    return "".join(c if c.isprintable() else "?" for c in str(texte))


def verifier_surveillance(ctx):
    """La surveillance en arrière-plan (system_watch_service).

    Non installée au sens de system_watch_service.installe (aucune unité),
    elle est neutre : deux tests d'existence, rien d'autre. Sinon son état
    se lit par system_watch_service.etat, dont chaque commande (systemctl,
    journalctl) est notée, et l'en-tête de la copie se compare au sha256
    du code actuel. Une copie à régénérer (system_watch_service.perimee),
    des unités incomplètes, un interpréteur disparu ou un dernier passage
    en échec donnent une alerte, avec la résolution qui régénère la
    surveillance. Un systemctl muet ne compte pas comme un échec. Rien ne
    s'écrit."""
    nom = titre(verifier_surveillance)
    chemins = system_watch_service.chemins()
    pieces = (chemins["service"], chemins["timer"])
    ctx.noter("test -f " + " ".join(shlex.quote(p) for p in pieces))
    if not system_watch_service.installe(
        {
            "service_present": os.path.isfile(chemins["service"]),
            "timer_present": os.path.isfile(chemins["timer"]),
        }
    ):
        return Resultat(nom, SAUTE, t("watch not installed"))

    def lancer(commande, **options):
        ctx.noter(shlex.join(commande))
        return subprocess.run(commande, **options)

    ctx.noter(f"head -n 5 {shlex.quote(chemins['copie'])}")
    etat = system_watch_service.etat(lancer=lancer)
    ecarts = []
    if not etat["copie_presente"]:
        ecarts.append(t("copy missing"))
    elif system_watch_service.perimee(etat):
        ecarts.append(t("copy out of date (code or language changed)"))
    if not (etat["service_present"] and etat["timer_present"]):
        ecarts.append(t("units incomplete"))
    if etat["python_present"] is False:
        ecarts.append(
            t("interpreter missing: {python}").format(
                python=_imprimable(etat["python"] or "?")
            )
        )
    dernier = etat["dernier"] or {}
    if dernier.get("resultat") not in (None, "success"):
        ecarts.append(
            t("last pass failed: {resultat}, exit code {code}").format(
                resultat=_imprimable(dernier["resultat"]),
                code="?" if dernier.get("code") is None else dernier["code"],
            )
        )
    if not ecarts:
        return Resultat(
            nom,
            OK,
            t("up to date, timer active")
            if etat["actif"]
            else t("up to date, timer not active"),
        )
    return Resultat(
        nom,
        ALERTE,
        " · ".join(ecarts),
        resolutions=[
            Resolution(
                SURVEILLANCE,
                f"🔭 {t('Regenerate the watch')}",
                [
                    t(
                        "The copy and the units are generated again from this checkout, in the language of TODO: the plan is shown, then runs after a yes, as in Execute › System › Background watch."
                    )
                ],
            )
        ],
    )


SURVEILLANCE = "regenerer_surveillance"


# Les vérifications, dans l'ordre du rapport : (section, fonction).
VERIFICATIONS = (
    ("code", verifier_conflits),
    ("code", verifier_non_commites),
    ("code", verifier_non_pousses),
    ("code", verifier_formatage),
    ("code", verifier_hygiene),
    ("code", verifier_docs),
    ("code", verifier_manifeste),
    ("code", verifier_branches),
    ("code", verifier_hooks),
    ("code", verifier_hooks_mobile),
    ("environnement", verifier_venv),
    ("environnement", verifier_dependances_venvs),
    ("environnement", verifier_deps_mobile),
    ("environnement", verifier_disque),
    ("environnement", verifier_postgresql),
    ("environnement", verifier_odoo),
    ("environnement", verifier_cache_qemu),
    ("environnement", verifier_commandes_claude),
    ("environnement", verifier_skills_odoo),
    ("environnement", verifier_hooks_telemetrie),
    ("environnement", verifier_journaux),
    ("environnement", verifier_surveillance),
)

# Les vérifications que le menu du bilan passe à son ouverture, sans rien
# afficher, pour offrir leurs résolutions avant toute passe. Chacune lit un
# réglage git ou des fichiers locaux, sans réseau ni outil lent : l'ouverture
# du menu n'attend pas. Une vérification qui lance un outil (poetry, ruff) ou
# balaie les dépôts n'a pas sa place ici.
VERIFICATIONS_IMMEDIATES = (
    verifier_hooks,
    verifier_hooks_mobile,
    verifier_deps_mobile,
    verifier_commandes_claude,
    verifier_skills_odoo,
    verifier_hooks_telemetrie,
)


def executer(ctx, verification):
    """Le Resultat d'une vérification, commandes comprises ; ne lève pas."""
    ctx.commencer()
    try:
        resultat = verification(ctx)
    except Exception as exc:
        resultat = Resultat(titre(verification), ECHEC, f"{type(exc).__name__}: {exc}")
    resultat.commandes = ctx.commandes()
    return resultat


def verifier_en_silence(ctx, verifications=VERIFICATIONS_IMMEDIATES):
    """Les Resultat des `verifications`, sans rien afficher ; ne lève pas.
    Une vérification qui lève rend un échec sans résolution, comme dans
    `executer`."""
    return [executer(ctx.pour_verification(), v) for v in verifications]


def rendre(resultat):
    """Le bloc d'une vérification : titre, commandes, verdict, détails."""
    lignes = [f"── {resultat.titre} ──"]
    lignes += [f"   $ {c}" for c in resultat.commandes]
    lignes.append(f"   {ICONES[resultat.statut]} {resultat.resume}")
    lignes += [f"      {d}" for d in resultat.details]
    return "\n".join(lignes)


def rendre_attention(resultats):
    """Le bloc « Attention », juste avant le sommaire : le bloc complet de
    chaque vérification en échec, puis de chaque avertissement, dans
    l'ordre du rapport. Le détail est répété exprès : il se lit au-dessus
    du sommaire sans remonter un long rapport. "" quand tout va."""
    retenus = [r for statut in (ECHEC, ALERTE) for r in resultats if r.statut == statut]
    if not retenus:
        return ""
    lignes = [f"── ⚠️  {t('Attention')} ──"]
    lignes += [rendre(r) for r in retenus]
    return "\n".join(lignes)


def sommaire(resultats, duree):
    """Le sommaire : une ligne par vérification, puis le décompte."""
    largeur = max((len(r.titre) for r in resultats), default=0)
    lignes = [f"── {t('Summary')} ──"]
    for r in resultats:
        lignes.append(f"   {ICONES[r.statut]} {r.titre:<{largeur}}  {r.resume}")
    comptes = [
        f"{sum(1 for r in resultats if r.statut == s)} {ICONES[s].strip()}"
        for s in ORDRE_STATUTS
        if any(r.statut == s for r in resultats)
    ]
    lignes.append(f"   {' · '.join(comptes)}   ({duree:.1f} s)")
    return "\n".join(lignes)


def libelle_portee(ctx):
    return (
        f"{t('Files:')} {t(LIBELLES_FICHIERS[ctx.portee_fichiers])}"
        f" · {t('Repositories:')} {t(LIBELLES_DEPOTS[ctx.portee_depots])}"
    )


LIBELLES_FICHIERS = {
    FICHIERS_NON_COMMITES: "uncommitted",
    FICHIERS_DEPUIS_BASE: "changed since master",
    FICHIERS_TOUS: "every tracked file",
}
LIBELLES_DEPOTS = {
    DEPOTS_ERPLIBRE: "ERPLibre only",
    DEPOTS_TOUS: "ERPLibre and addons",
}


def lancer(ctx, verifications=None, sortie=print):
    """Lance les vérifications, affiche chaque bloc dès qu'il est prêt,
    puis le sommaire. Rend la liste des Resultat."""
    debut = time.monotonic()
    sortie(f"{t('Healthcheck')} — {libelle_portee(ctx)}")
    liste = list(verifications or VERIFICATIONS)
    resultats = []
    section = None
    # Toutes en parallèle, chacune avec son contexte ; l'affichage suit
    # l'ordre de la liste, un bloc dès que lui et ceux qui le précèdent sont
    # finis : le rapport est le même d'une passe à l'autre.
    with ThreadPoolExecutor(max_workers=max(1, len(liste))) as pool:
        futurs = [
            pool.submit(executer, ctx.pour_verification(), verification)
            for _nom_section, verification in liste
        ]
        for (nom_section, _verification), futur in zip(liste, futurs):
            if nom_section != section:
                section = nom_section
                sortie(f"\n━━ {t(SECTIONS[section])} ━━")
            resultat = futur.result()
            resultats.append(resultat)
            sortie(rendre(resultat))
    attention = rendre_attention(resultats)
    if attention:
        sortie("")
        sortie(attention)
    sortie("")
    sortie(sommaire(resultats, time.monotonic() - debut))
    resolutions = [r for x in resultats for r in x.resolutions]
    if resolutions:
        sortie("")
        sortie(rendre_resolutions(resolutions))
    return resultats


def rendre_resolutions(resolutions):
    """Le bloc « Résolution » : l'explication de chaque résolution, et pour
    celles qui agissent, l'entrée apparue dans le menu."""
    lignes = [f"── {t('Resolution')} ──"]
    for resolution in resolutions:
        lignes += [f"   {ligne}" for ligne in resolution.lignes]
        if resolution.actionnable:
            lignes.append(f"   → {t('Menu entry:')} {resolution.libelle}")
    if any(r.actionnable and not r.permanente for r in resolutions):
        lignes.append(
            f"   {t('These entries now appear in the menu, under Resolution.')}"
        )
    return "\n".join(lignes)


def choisir_depots(depots, demander, sortie, decrire=None, tous=None):
    """Les dépôts que l'utilisateur choisit parmi `depots`, numérotés :
    plusieurs numéros séparés par des espaces ou des virgules, des plages
    (« 2-3 »), « a » pour tous, 0 ou Entrée pour revenir sans rien choisir.
    Une saisie dont une partie est fautive est refusée en entier, puis
    redemandée : une faute ne retient jamais en silence une partie de la
    sélection. Une fin d'entrée (Ctrl+D) vaut retour. `decrire(élément)`
    rend la ligne d'un élément, l'écart au gel d'un dépôt par défaut ;
    `tous` est le libellé de « a »."""
    decrire = decrire or (lambda depot: _ligne_gel(depot).strip())
    while True:
        for numero, depot in enumerate(depots, 1):
            sortie(f"   [{numero}] {decrire(depot)}")
        sortie(f"   [a] {tous or t('All repositories')}")
        sortie(f"   {todo_couleur.retour()}")
        try:
            reponse = demander(
                f"💬 {t('Repositories, numbers separated by spaces (a = all): ')}"
            )
        except EOFError:
            print()
            return []
        reponse = reponse.strip().lower()
        if reponse in ("", "0"):
            return []
        rangs = container_runtime.lire_selection(
            "all" if reponse == "a" else reponse, len(depots)
        )
        if rangs is not None:
            return [depots[rang] for rang in rangs]
        sortie(f"{t('Error, cannot understand value')} '{reponse}'")


def _afficher_commande(sortie):
    """Le `noter` de `freeze_resolution` : chaque commande s'affiche au
    moment où elle tourne, comme celles des vérifications."""
    return lambda commande: sortie(f"   $ {commande}")


def executer_resolution(
    ctx,
    resolution,
    demander=None,
    sortie=print,
    mettre_a_jour_venv=None,
    deployer_commande_claude=None,
    rebatir_cache_qemu=None,
    regenerer_surveillance=None,
):
    """Lance `resolution` sur les dépôts que l'utilisateur choisit. Rend
    True si quelque chose a changé. `demander` vaut `input` par défaut, lu
    à l'appel. `mettre_a_jour_venv(choix)` met à jour un venv : celle du
    TODO, qui sait installer un lock et faire le rapport.
    `deployer_commande_claude(commande, gabarit)` déploie une commande
    Claude : celle du TODO, qui sait garder ou demander l'identité git.
    `rebatir_cache_qemu()` est l'installation du cache de TODO, avec ses
    questions et sa confirmation. `regenerer_surveillance()` est la
    régénération de la surveillance du menu Système, qui montre son plan
    et ne le lance qu'après un oui."""
    demander = demander or input
    if resolution.cle == OUVRIR_TERMINAUX:
        return _ouvrir_terminaux(
            ctx,
            resolution.depots,
            demander,
            sortie,
            decrire=resolution.decrire,
        )
    if resolution.cle == CACHE_QEMU:
        return _rebatir_cache_qemu(sortie, rebatir_cache_qemu)
    if resolution.cle == SURVEILLANCE:
        return _regenerer_surveillance(sortie, regenerer_surveillance)
    if resolution.cle == HOOKS_GIT:
        return _installer_hooks(ctx, demander, sortie)
    if resolution.cle == HOOKS_MOBILE:
        return _installer_hooks_mobile(ctx, demander, sortie)
    if resolution.cle == DEPS_MOBILE:
        return _installer_deps_mobile(ctx, demander, sortie)
    if resolution.cle == SKILLS_ODOO:
        return _installer_skills_odoo(ctx, sortie)
    if resolution.cle == TELEMETRIE:
        return _reposer_hooks_telemetrie(ctx, resolution.depots, sortie)
    if resolution.cle == REDEMARRER_POSTGRESQL:
        return _redemarrer_postgresql(ctx, demander, sortie)
    if resolution.cle == CLAUDE:
        return _deployer_commandes_claude(
            resolution.depots, demander, sortie, deployer_commande_claude
        )
    if resolution.cle == VENVS_OBSOLETES:
        return _remplacer_venvs_obsoletes(ctx, resolution.depots, demander, sortie)
    if resolution.cle == PAQUETS_DE_TROP:
        return _retirer_paquets(ctx, resolution.depots, demander, sortie)
    if resolution.cle == REGENERER:
        return _regenerer_manifeste(ctx, resolution.depots, demander, sortie)
    if resolution.cle == VOIR_MODIFS:
        return _voir_modifications(ctx, resolution.depots, demander, sortie)
    if resolution.cle == MAJ_VENVS:
        return _mettre_a_jour_venvs(
            resolution.depots, demander, sortie, mettre_a_jour_venv
        )
    if resolution.cle == freeze_resolution.REMETTRE:
        return _remettre_au_gel(ctx, resolution.depots, demander, sortie)
    if resolution.cle == freeze_resolution.MAJ_GEL:
        return _mettre_a_jour_gel(ctx, resolution.depots, demander, sortie)
    if resolution.cle == EPINGLES:
        return _monter_epingles(ctx, resolution.depots, demander, sortie)
    return False


def _ouvrir_terminaux(ctx, depots, demander, sortie, ouvrir=None, decrire=None):
    """Ouvre un onglet du terminal courant sur chacun des dépôts choisis
    parmi `depots`, son dossier pour dossier courant. Sans terminal qui
    sache ouvrir d'onglet ici, ou pour un onglet qui n'a pas démarré,
    affiche le `cd` à taper. `ouvrir(chemins, noter=…)` est
    `onglets_terminal.ouvrir_onglets` par défaut ; `decrire(dépôt)` rend
    sa ligne dans la liste, son chemin par défaut. Rend toujours False :
    rien ne change dans les dépôts."""
    sortie(t("Repositories to open in a terminal tab:"))
    choisis = choisir_depots(
        depots, demander, sortie, decrire=decrire or (lambda d: d["path"])
    )
    if not choisis:
        sortie(t("Nothing changed."))
        return False
    ouvrir = ouvrir or onglets_terminal.ouvrir_onglets
    chemins = [os.path.join(ctx.racine, d["path"]) for d in choisis]
    terminal, rates = ouvrir(
        chemins, noter=lambda argv: sortie(f"   $ {shlex.join(argv)}")
    )
    if terminal and len(rates) < len(chemins):
        sortie(f"✅ {t('Tabs opened in')} {terminal} : {len(chemins) - len(rates)}")
    if rates:
        sortie(
            t("No terminal tab can be opened here. Go there with:")
            if terminal is None
            else t("These tabs did not open. Go there with:")
        )
        for chemin in rates:
            sortie(f"   cd {shlex.quote(chemin)}")
    return False


# Les vérifications qui ont une entrée « Ouvrir terminaux sur (…) » dans le
# menu, une fois passées, dans l'ordre de leurs entrées.
VERIFICATIONS_TERMINAUX = (verifier_manifeste, verifier_branches)


def ouvrir_terminaux(ctx, verification, demander=None, sortie=print):
    """L'entrée « Ouvrir terminaux sur (…) » de `verification` :
    passe la vérification sans afficher son rapport, puis lance sa
    résolution OUVRIR_TERMINAUX ; sans dépôt en avance, le dit. Rend le
    Resultat, que le menu retient comme celui d'une passe."""
    sortie(f"{titre(verification)}…")
    resultat = executer(ctx.pour_verification(), verification)
    if resultat.statut == ECHEC:
        sortie(f"❌ {resultat.titre} : {resultat.resume}")
        return resultat
    resolution = next(
        (r for r in resultat.resolutions if r.cle == OUVRIR_TERMINAUX), None
    )
    if resolution is None:
        sortie(t("No repository carries commits ahead: no tab to open."))
        return resultat
    executer_resolution(ctx, resolution, demander=demander, sortie=sortie)
    return resultat


def _rebatir_cache_qemu(sortie, rebatir):
    """Lance l'installation du cache QEMU de TODO, qui demande ses ports et
    son dossier puis confirme avant sudo. Rend True : la vérification qui
    repasse ensuite dit si la version a changé."""
    if rebatir is None:
        sortie(t("Nothing changed."))
        return False
    rebatir()
    return True


def _regenerer_surveillance(sortie, regenerer):
    """Lance la régénération de la surveillance de TODO
    (system_watch_service.plan_regenerer passé à
    system_plan_menu.appliquer), qui pose sa propre question. Rend vrai si
    son plan a tourné jusqu'au bout."""
    if regenerer is None:
        sortie(t("Nothing changed."))
        return False
    return bool(regenerer())


def _oui(demander, question):
    """Vrai sur un oui explicite à `question` ; Entrée et Ctrl+D valent
    non."""
    try:
        reponse = demander(question)
    except EOFError:
        return False
    return reponse.strip().lower() in ("y", "yes", "o", "oui")


def _redemarrer_postgresql(ctx, demander, sortie, lancer=None):
    """Redémarre le serveur PostgreSQL du système par
    pg_state.COMMANDE_REDEMARRER, sur un oui : ses connexions ouvertes
    tombent. Rend True quand la commande a réussi ; la vérification qui
    repasse ensuite dit si le serveur est devenu le binaire installé."""
    if not _oui(
        demander,
        f"💬 {t('Restart PostgreSQL now? Its open connections close (y/N): ')}",
    ):
        sortie(t("Nothing changed."))
        return False
    lancer = lancer or _lancer_dans_le_terminal(ctx)
    sortie(f"   $ {pg_state.COMMANDE_REDEMARRER}")
    code = lancer(shlex.split(pg_state.COMMANDE_REDEMARRER))
    if code:
        sortie(f"❌ {pg_state.COMMANDE_REDEMARRER} : {t('failure, code')} {code}")
        return False
    sortie(f"✅ {t('PostgreSQL restarted.')}")
    return True


def _installer_hooks(ctx, demander, sortie):
    """Pose les hooks git par todo_etat.installer_hooks_git. Une autre
    valeur de core.hooksPath n'est remplacée que sur un oui."""
    return _installer_jeu_de_hooks(
        ctx,
        ctx.racine,
        todo_etat.CHEMIN_HOOKS_GIT,
        todo_etat.installer_hooks_git,
        demander,
        sortie,
        (t("Git hooks installed!"), t("Git hooks not installed.")),
    )


def _installer_hooks_mobile(ctx, demander, sortie):
    """Pose les hooks de l'application mobile par
    todo_etat.installer_hooks_mobile, dans le dépôt de l'application. Une
    autre valeur de son core.hooksPath n'est remplacée que sur un oui."""
    return _installer_jeu_de_hooks(
        ctx,
        todo_etat.depot_app_mobile(ctx.racine),
        todo_etat.CHEMIN_HOOKS_MOBILE,
        todo_etat.installer_hooks_mobile,
        demander,
        sortie,
        (
            t("Mobile app git hooks installed!"),
            t("Mobile app git hooks not installed."),
        ),
    )


def _installer_deps_mobile(ctx, demander, sortie, lancer=None):
    """Lance `npm ci` dans le dépôt de l'application mobile, sur un oui :
    npm supprime node_modules puis le rebâtit exactement depuis le
    package-lock.json de la branche extraite. Un processus qui lit
    node_modules à ce moment, un vite ou un vitest lancé, peut en être
    perturbé ; la question le dit. `lancer(argv)` rend le code de sortie,
    la commande tournant depuis l'application par défaut. Rend True quand
    npm ci a réussi ; la vérification qui repasse ensuite relit l'état."""
    app = os.path.join(ctx.racine, todo_etat.APP_MOBILE)
    sortie(
        t(
            "npm ci deletes node_modules and rebuilds it from the package-lock.json of the branch checked out in the mobile app: a process using it at that moment, a running vite or vitest, can be disturbed."
        )
    )
    if not _oui(demander, f"💬 {t('Run npm ci in the mobile app now? (y/N): ')}"):
        sortie(t("Nothing changed."))
        return False
    lancer = lancer or _lancer_dans(app)
    commande = ["npm", "ci"]
    sortie(f"   $ cd {todo_etat.APP_MOBILE} && {shlex.join(commande)}")
    code = lancer(commande)
    if code:
        sortie(f"❌ {shlex.join(commande)} : {t('failure, code')} {code}")
        return False
    sortie(f"✅ {t('Mobile app npm dependencies installed!')}")
    return True


def _lancer_dans(dossier):
    """`lancer(commande)` qui fait tourner la commande depuis `dossier`,
    dans le terminal, et rend son code de sortie ; 127, comme le shell,
    quand le programme est introuvable."""

    def lancer(commande):
        try:
            return subprocess.run(commande, cwd=dossier).returncode
        except OSError:
            return 127

    return lancer


def _installer_jeu_de_hooks(ctx, depot, dossier, installer, demander, sortie, bilans):
    """Lance `installer(ctx.racine, noter)` après avoir demandé, si le
    core.hooksPath du dépôt `depot` pointe déjà ailleurs que sur `dossier`,
    s'il faut le remplacer ; un non ne change rien. `depot` None saute la
    question et laisse l'installateur dire ce qui manque. `bilans` donne la
    ligne finale d'une réussite et celle d'un échec. Rend la réussite."""
    actuel = depot and todo_etat._git(depot, "config", "--get", "core.hooksPath")
    if actuel and not todo_etat.chemin_hooks_du_depot(depot, actuel, dossier):
        sortie(f"{t('Another hooks path is already set: ')}{actuel}")
        if not _oui(demander, f"💬 {t('Replace it? (y/N): ')}"):
            sortie(t("Nothing changed."))
            return False
    reussi, lignes = installer(
        ctx.racine,
        noter=lambda commande: sortie(f"   $ {commande.replace(ctx.racine, '.')}"),
    )
    for ligne in lignes:
        sortie(f"   {ligne}")
    sortie(f"✅ {bilans[0]}" if reussi else f"❌ {bilans[1]}")
    return reussi


def _deployer_commandes_claude(commandes, demander, sortie, deployer):
    sortie(t("Claude commands to deploy:"))
    choisies = choisir_depots(
        commandes,
        demander,
        sortie,
        decrire=lambda c: f"/{c['commande']} — {c['etat']}",
        tous=t("All commands"),
    )
    if not choisies or deployer is None:
        sortie(t("Nothing changed."))
        return False
    change = False
    for commande in choisies:
        sortie(
            f"   $ cp conf/{commande['gabarit']}"
            f" ~/.claude/commands/{commande['commande']}.md"
        )
        change = bool(deployer(commande["commande"], commande["gabarit"])) or change
    return change


def _lancer_dans_le_terminal(ctx):
    """`lancer(commande)` par défaut des résolutions : la commande tourne
    depuis la racine, dans le terminal, et rend son code de sortie."""
    return lambda commande: subprocess.run(commande, cwd=ctx.racine).returncode


def _remplacer_venvs_obsoletes(ctx, venvs, demander, sortie, lancer=None):
    """Installe la version du catalogue qui remplace chaque venv choisi si
    son venv manque, puis supprime le venv obsolète : chaque étape sur un
    oui. L'installation rend sa version active ; une installation ratée
    garde le venv obsolète."""
    lancer = lancer or _lancer_dans_le_terminal(ctx)
    sortie(t("Obsolete Odoo venvs:"))
    choisis = choisir_depots(
        venvs,
        demander,
        sortie,
        decrire=lambda c: f"{c['venv']} → {c['remplacant'] or '—'}",
        tous=t("All venvs"),
    )
    if not choisis:
        sortie(t("Nothing changed."))
        return False
    change = False
    for choix in choisis:
        sortie(f"── {choix['venv']} ──")
        cle = choix["remplacant"]
        if cle and not os.path.isdir(os.path.join(ctx.racine, f".venv.{cle}")):
            commande = [
                "./script/version/update_env_version.py",
                "--erplibre_version",
                cle,
                "--install_dev",
            ]
            question = (
                t(
                    "Install %s? It becomes the active version, and takes a while (y/N): "
                )
                % cle
            )
            if not _oui(demander, f"💬 {question}"):
                sortie(t("Nothing changed."))
                continue
            sortie(f"   $ {shlex.join(commande)}")
            code = lancer(commande)
            if code:
                sortie(f"❌ {shlex.join(commande)} : {t('failure, code')} {code}")
                continue
            change = True
        chemin = os.path.join(ctx.racine, choix["venv"])
        question = t("Delete the obsolete venv %s? (y/N): ") % choix["venv"]
        if not _oui(demander, f"💬 {question}"):
            continue
        sortie(f"   $ rm -rf {choix['venv']}")
        shutil.rmtree(chemin, ignore_errors=True)
        if os.path.isdir(chemin):
            sortie(f"❌ {t('Could not delete')} {choix['venv']}")
            continue
        sortie(f"✅ {t('Deleted:')} {choix['venv']}")
        change = True
    return change


def _retirer_paquets(ctx, paquets, demander, sortie, lancer=None):
    """Désinstalle de leur venv les paquets choisis, d'un seul pip."""
    lancer = lancer or _lancer_dans_le_terminal(ctx)
    sortie(t("Packages nothing requires:"))
    choisis = choisir_depots(
        paquets,
        demander,
        sortie,
        decrire=lambda p: f"{p['paquet']} {p['version']} — {p['venv']}",
        tous=t("All packages"),
    )
    if not choisis:
        sortie(t("Nothing changed."))
        return False
    change = False
    for venv in dict.fromkeys(p["venv"] for p in choisis):
        noms = [p["paquet"] for p in choisis if p["venv"] == venv]
        commande = [
            os.path.join(venv, "bin", "python"),
            "-m",
            "pip",
            "uninstall",
            "-y",
            *noms,
        ]
        sortie(f"   $ {shlex.join(commande)}")
        code = lancer(commande)
        if code:
            sortie(f"❌ pip uninstall : {t('failure, code')} {code}")
        else:
            sortie(f"✅ {t('Uninstalled:')} {', '.join(noms)}")
            change = True
    return change


def _regenerer_manifeste(ctx, depots, demander, sortie, lancer=None, en_danger=None):
    """Régénère le manifeste local et synchronise, après confirmation.
    Agit sur tout le checkout : aucun choix de dépôt. `lancer(commande)`
    rend le code de sortie, `subprocess.run` dans le terminal par
    défaut.

    Refuse, avant de rien demander, quand la synchronisation ferait perdre
    des commits à un dépôt du checkout, visé ou non
    (`freeze_resolution.depots_en_danger`, sur un instantané lu à l'instant
    et non sur celui du bilan) ; la commande qui les met sur une branche à
    soi est donnée. `en_danger()` remplace cette lecture."""
    sortie(t("Checking that the sync discards no local commit…"))
    perdus = (
        en_danger()
        if en_danger
        else freeze_resolution.depots_en_danger(ctx.racine, gel=True)
    )
    if perdus:
        sortie(f"❌ {t(MESSAGE_COMMITS_EN_DANGER)}")
        for d in perdus:
            sortie(f"   git -C {d['path']} switch -c <branch>")
        sortie(t("Nothing changed."))
        return False
    sortie(
        _compte(
            len(depots),
            "repository is not on its freeze in the local manifest.",
            "repositories are not on their freeze in the local manifest.",
        )
    )
    try:
        reponse = demander(
            f"💬 {t('Switch to production: regenerate the local manifest and sync? (y/N): ')}"
        )
    except EOFError:
        reponse = ""
    if reponse.strip().lower() not in ("y", "yes", "o", "oui"):
        sortie(t("Nothing changed."))
        return False
    sortie(f"   $ {COMMANDE_REGENERER}")
    lancer = lancer or (
        lambda commande: (
            subprocess.run(shlex.split(commande), cwd=ctx.racine).returncode
        )
    )
    code = lancer(COMMANDE_REGENERER)
    sortie(
        f"✅ {t('Local manifest regenerated.')}"
        if code == 0
        else f"❌ {COMMANDE_REGENERER} : {t('failure, code')} {code}"
    )
    return code == 0


# Les dépôts qu'une résolution du gel traite à la fois : chacun attend son
# serveur (ls-remote, fetch), pas le processeur. Sous les 10 connexions en
# attente où un serveur OpenSSH par défaut (MaxStartups) commence à en couper.
PARALLELE_RESEAU = 8


def _par_depot(depots, fonction, sortie):
    """Les couples (dépôt, fonction(dépôt, noter)), dans l'ordre des
    `depots`, calculés PARALLELE_RESEAU à la fois.

    Les commandes que chaque appel passe à `noter` s'affichent juste avant
    que son couple soit rendu : l'appelant affiche le verdict d'un dépôt
    sous ses commandes, et le rapport suit l'ordre des dépôts quel que soit
    celui qui finit le premier."""
    afficher = _afficher_commande(sortie)

    def appeler(depot):
        notees = []
        return fonction(depot, notees.append), notees

    with ThreadPoolExecutor(max_workers=PARALLELE_RESEAU) as pool:
        futurs = [pool.submit(appeler, depot) for depot in depots]
        for depot, futur in zip(depots, futurs):
            rendu, notees = futur.result()
            for commande in notees:
                afficher(commande)
            yield depot, rendu


def _voir_modifications(ctx, depots, demander, sortie, lancer=None):
    """Montre les fichiers modifiés des dépôts choisis, sans rien changer :
    `git status --short`, qui nomme aussi les fichiers non suivis, puis
    `git diff HEAD`, modifications indexées ou non, chacun affiché avant de
    tourner. Un dépôt seul s'affiche sans question ; parmi plusieurs,
    `choisir_depots` demande lesquels. Rend toujours False.

    `lancer(argv)` rend le code de sortie ; par défaut `subprocess.run`
    dans le terminal, où git ouvre son pager quand le diff dépasse
    l'écran."""
    if len(depots) > 1:
        sortie(t("Repositories whose modified files to show:"))
        depots = choisir_depots(depots, demander, sortie)
        if not depots:
            sortie(t("Nothing changed."))
            return False
    if lancer is None:

        def lancer(argv):
            # La ligne « $ … » déjà écrite passe avant la sortie de git.
            sys.stdout.flush()
            return subprocess.run(argv, cwd=ctx.racine).returncode

    for depot in depots:
        for action in (["status", "--short"], ["diff", "HEAD"]):
            argv = ["git", "-C", depot["path"], *action]
            sortie(f"   $ {shlex.join(argv)}")
            lancer(argv)
    return False


def _remettre_au_gel(ctx, depots, demander, sortie):
    sortie(t("Repositories to put back on their freeze:"))
    depots = choisir_depots(depots, demander, sortie)
    if not depots:
        sortie(t("Nothing changed."))
        return False
    change = False
    for depot, (reussi, message) in _par_depot(
        depots,
        lambda d, noter: freeze_resolution.remettre_au_gel(ctx.racine, d, noter=noter),
        sortie,
    ):
        change = change or reussi
        sortie(f"   {'✅' if reussi else '❌'} {depot['path']} — {message}")
    return change


def _mettre_a_jour_gel(ctx, depots, demander, sortie):
    sortie(t("Repositories whose freeze moves to HEAD:"))
    depots = choisir_depots(depots, demander, sortie)
    if not depots:
        sortie(t("Nothing changed."))
        return False
    sortie(t("Checking that each HEAD is pushed…"))
    publies = []
    for depot, (publie, detail) in _par_depot(
        depots,
        lambda d, noter: freeze_resolution.publication(ctx.racine, d, noter=noter),
        sortie,
    ):
        if publie:
            publies.append(depot)
            sortie(f"   ✅ {depot['path']} — {t('pushed on')} {detail}")
        elif publie is False:
            sortie(
                f"   ⚠️  {depot['path']} — {t('not pushed, push it first:')} {detail}"
            )
        else:
            sortie(f"   ❌ {depot['path']} — {detail}")
    if not publies:
        sortie(t("Nothing changed."))
        return False
    changes, sans_base = freeze_resolution.mettre_a_jour_gel(ctx.racine, publies)
    orphelins = freeze_resolution.sans_fichier(changes, publies)
    if orphelins:
        sortie(t("No manifest file carries the current freeze of:"))
        for depot in orphelins:
            sortie(f"   ⚠️  {depot['path']}")
    if not changes:
        sortie(t("Nothing changed."))
        return False
    sortie(f"✅ {t('Freeze updated in:')} {', '.join(changes)}")
    if sans_base:
        sortie(
            f"{t('Their fork-upstream-freeze-revision is removed; this computes it again:')}"
            f" {commande_base_amont(ctx.racine, changes, sans_base)}"
        )
    sortie(t("Commit these manifests to share the new freeze."))
    _epingles_du_nouveau_gel(ctx, publies, demander, sortie)
    return True


def _epingles_du_nouveau_gel(ctx, depots, demander, sortie):
    """Après un gel déplacé sur `depots` : les épingles de contrat qui ne
    disent plus le contrat gelé. Celles à monter (PIN_BELOW) passent par
    `_monter_epingles` ; les autres sont nommées, sans rien changer."""
    chemins = {d["path"] for d in depots}
    ecarts = [e for e in versions.pins_off_freeze(ctx.racine) if e["path"] in chemins]
    for ecart in ecarts:
        if ecart["verdict"] != versions.PIN_BELOW:
            sortie(f"   ⚠️  {_ligne_epingle(ecart)}")
    a_monter = [e for e in ecarts if e["verdict"] == versions.PIN_BELOW]
    if a_monter:
        sortie(t("The new freeze delivers a higher contract than these pins require:"))
        _monter_epingles(ctx, a_monter, demander, sortie)


def _monter_epingles(ctx, ecarts, demander, sortie):
    """Écrit « X.Y » du contrat gelé dans le fichier d'épingle de chacun
    des écarts choisis parmi `ecarts` (PIN_BELOW de
    `erplibre_home_versions.pins_off_freeze`). Rend True quand un fichier
    a changé."""
    sortie(t("Contract pins to raise:"))
    choisis = choisir_depots(
        ecarts,
        demander,
        sortie,
        decrire=lambda e: f"{e['required']} {e['pin']} → {e['frozen']}",
        tous=t("All pins"),
    )
    if not choisis:
        sortie(t("Nothing changed."))
        return False
    ecrits = []
    for ecart in choisis:
        chemin = os.path.join(ctx.racine, ecart["required"])
        try:
            with open(chemin, "w", encoding="utf-8") as fh:
                fh.write(f"{ecart['frozen']}\n")
        except OSError as erreur:
            sortie(f"   ❌ {ecart['required']} — {erreur}")
            continue
        ecrits.append(ecart["required"])
        sortie(f"   ✅ {ecart['required']} {ecart['pin']} → {ecart['frozen']}")
    if not ecrits:
        return False
    sortie(t("Commit these pins with the manifests of their freeze."))
    return True


_VERSION_DU_FICHIER = re.compile(r"odoo(\d+\.\d+)")


def commande_base_amont(racine, changes, sans_base):
    """La commande qui recalcule la base amont que `mettre_a_jour_gel` a
    retirée. `changes` est {fichier: [clés]} et `sans_base` les clés sans
    base : quand l'un de leurs fichiers est celui d'une version d'Odoo
    installée autre que l'active, « make repo_freeze UPSTREAM=1 » ne
    l'écrirait pas, et la commande porte « ALL_VERSIONS=1 »."""
    from script.git import git_freeze_manifest

    active = git_freeze_manifest.active_version(racine)
    perdues = set(sans_base)
    autres = False
    for fichier, cles in changes.items():
        if not perdues & set(cles):
            continue
        trouve = _VERSION_DU_FICHIER.search(os.path.basename(fichier))
        if trouve and trouve.group(1) != active:
            autres = True
    cmd = "make repo_freeze UPSTREAM=1"
    return f"{cmd} ALL_VERSIONS=1" if autres else cmd


SECTIONS = {"code": "Code checks", "environnement": "Environment checks"}
