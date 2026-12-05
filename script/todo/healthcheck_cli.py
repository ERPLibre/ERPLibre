#!/usr/bin/env python3
# © 2026 TechnoLibre (http://www.technolibre.ca)
# License AGPL-3.0 or later (http://www.gnu.org/licenses/agpl)
"""Le healthcheck du TODO hors du menu, en JSON, sans jamais rien réparer.

Quatre sous-commandes, chacune rend un objet JSON qui porte « format » (la
version du contrat, `FORMAT`) et « command » :

- « run » (par défaut) : lance les vérifications de `healthcheck.lancer`,
  rend le verdict de chacune et les résolutions qu'elle propose, SANS en
  lancer aucune ; garde le résultat sous `dossier_etat()` quand la passe
  est complète (sans « --checks ») ;
- « last » : le dernier résultat gardé et son âge en secondes, sans rien
  relancer ; « result » vaut null quand aucune passe complète n'a été
  gardée ;
- « history » : les `HISTORIQUE_MAX` dernières passes, réduites à leur
  horodatage et au verdict de chaque vérification ;
- « list » : les vérifications connues, leur section et leur titre.

Le verdict d'une vérification ramène ses cinq statuts à quatre : « ok »
(ok et info), « alerte », « echec », et « unknown » pour une vérification
sautée. Une vérification se nomme par son identifiant, le nom de sa fonction
sans « verifier_ » (« disque » pour `verifier_disque`).

Seules les vérifications tournent : elles lisent git et lancent les outils
en mode vérification (voir la docstring de `healthcheck`). Le module
n'appelle ni `executer_resolution` ni aucune fonction qui écrit une
résolution ; il n'écrit que ses deux fichiers d'état, et « --no-save » les
épargne aussi. Le contexte des commandes Claude vient de `claude_commandes`,
partagé avec le TODO : le menu interactif n'est pas importé.
"""

import argparse
import datetime
import functools
import json
import os
import sys
import tempfile
import time
import traceback

if __name__ == "__main__":
    sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.dirname(__file__))))

from script.todo import claude_commandes  # noqa: E402
from script.todo import healthcheck as h  # noqa: E402
from script.todo.todo_i18n import t  # noqa: E402

FORMAT = 1
RACINE = os.path.normpath(
    os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "..")
)
PREFIXE = "verifier_"
HISTORIQUE_MAX = 20
FICHIER_DERNIER = "last.json"
FICHIER_HISTORIQUE = "history.json"
# Au-delà, une ligne de détail est tronquée : le deck l'affiche dans une
# boîte de dialogue, pas dans un rapport.
DETAIL_MAX = 200

VERDICTS = {
    h.OK: "ok",
    h.INFO: "ok",
    h.ALERTE: "alerte",
    h.ECHEC: "echec",
    h.SAUTE: "unknown",
}
# Du meilleur au pire : « worst » est le dernier présent.
ORDRE_VERDICTS = ("ok", "unknown", "alerte", "echec")
COMMANDES = ("run", "last", "history", "list")


def identifiant(verification):
    """« disque » pour `verifier_disque`."""
    return verification.__name__[len(PREFIXE) :]


def par_identifiant():
    """{identifiant: (section, fonction)} dans l'ordre du rapport."""
    return {identifiant(f): (s, f) for s, f in h.VERIFICATIONS}


def choisir(noms):
    """Les (section, fonction) nommées, dans l'ordre du rapport ; toutes
    quand `noms` est vide. Lève ValueError sur un nom inconnu. Un nom se
    donne avec ou sans « verifier_ »."""
    connues = par_identifiant()
    if not noms:
        return list(connues.values())
    voulus = set()
    for nom in noms:
        court = nom[len(PREFIXE) :] if nom.startswith(PREFIXE) else nom
        if court not in connues:
            raise ValueError(f"unknown check: {nom}")
        voulus.add(court)
    return [v for k, v in connues.items() if k in voulus]


def _ligne(texte):
    texte = str(texte)
    return texte if len(texte) <= DETAIL_MAX else texte[: DETAIL_MAX - 1] + "…"


def _horodatage(instant):
    return datetime.datetime.fromtimestamp(instant, datetime.timezone.utc).isoformat(
        timespec="seconds"
    )


def contexte(racine, fichiers, depots):
    """Le Contexte que le menu du TODO bâtit, aux mêmes portées."""
    return h.Contexte(
        racine,
        fichiers=fichiers,
        depots=depots,
        etat_commande_claude=claude_commandes.etat,
        commandes_claude=claude_commandes.GABARITS,
    )


def _chronometrer(verification, durees):
    """`verification` qui note sa durée dans `durees` sous son nom. Le nom
    est gardé : `healthcheck.titre` en dérive le titre d'un échec."""

    @functools.wraps(verification)
    def mesuree(ctx):
        debut = time.monotonic()
        try:
            return verification(ctx)
        finally:
            durees[verification.__name__] = round(time.monotonic() - debut, 3)

    return mesuree


def decrire(section, verification, resultat, duree):
    """L'entrée JSON d'une vérification."""
    nom = verification.__name__
    return {
        "id": identifiant(verification),
        "section": section,
        "title": t(h.TITRES[nom]),
        "icon": h.ICONES_VERIFICATIONS[nom],
        "verdict": VERDICTS.get(resultat.statut, "unknown"),
        "status": resultat.statut,
        "summary": _ligne(resultat.resume),
        "details": [_ligne(d) for d in resultat.details],
        "commands": [_ligne(c) for c in resultat.commandes],
        "resolutions": [
            {
                "id": None if r.cle is None else str(r.cle),
                "label": _ligne(r.libelle),
            }
            for r in resultat.resolutions
        ],
        "duration_s": duree,
    }


def compter(checks):
    """({verdict: nombre}, pire verdict) ; « ok » sans vérification."""
    comptes = {v: 0 for v in ORDRE_VERDICTS}
    for c in checks:
        comptes[c["verdict"]] += 1
    pire = "ok"
    for v in ORDRE_VERDICTS:
        if comptes[v]:
            pire = v
    return comptes, pire


def executer(racine, fichiers, depots, noms=()):
    """Le résultat JSON d'une passe (sans « saved »). Ne lance aucune
    résolution : `healthcheck.lancer` ne fait que rendre les Resultat."""
    liste = choisir(noms)
    durees = {}
    chronometrees = [(s, _chronometrer(f, durees)) for s, f in liste]
    debut = time.time()
    debut_mono = time.monotonic()
    resultats = h.lancer(
        contexte(racine, fichiers, depots),
        chronometrees,
        sortie=lambda *_args, **_kw: None,
    )
    duree = round(time.monotonic() - debut_mono, 3)
    checks = [
        decrire(s, f, r, durees.get(f.__name__)) for (s, f), r in zip(liste, resultats)
    ]
    comptes, pire = compter(checks)
    return {
        "format": FORMAT,
        "command": "run",
        "started_at": _horodatage(debut),
        "finished_at": _horodatage(debut + duree),
        "finished_epoch": round(debut + duree, 3),
        "duration_s": duree,
        "scope": {"files": fichiers, "repos": depots},
        "partial": len(liste) != len(h.VERIFICATIONS),
        "checks": checks,
        "counts": comptes,
        "worst": pire,
    }


# ── état gardé ─────────────────────────────────────────────────────────


def dossier_etat(environ=None):
    """$XDG_STATE_HOME/erplibre/healthcheck, ou ~/.local/state/… quand la
    variable est vide ou absente."""
    environ = os.environ if environ is None else environ
    base = environ.get("XDG_STATE_HOME") or os.path.join(
        os.path.expanduser("~"), ".local", "state"
    )
    return os.path.join(base, "erplibre", "healthcheck")


def _ecrire(chemin, donnees):
    """Écrit `donnees` en JSON par un fichier temporaire renommé : un
    lecteur ne voit jamais un fichier à moitié écrit."""
    dossier = os.path.dirname(chemin)
    os.makedirs(dossier, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=dossier, prefix=".tmp-", suffix=".json")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            json.dump(donnees, fh, ensure_ascii=False)
        os.replace(tmp, chemin)
    except BaseException:
        if os.path.exists(tmp):
            os.unlink(tmp)
        raise


def _lire(chemin):
    """Le JSON de `chemin`, None s'il manque ou ne se lit pas."""
    try:
        with open(chemin, encoding="utf-8") as fh:
            return json.load(fh)
    except (OSError, ValueError):
        return None


def garder(resultat, dossier):
    """Garde `resultat` comme dernier, et ajoute à l'historique son
    horodatage et le verdict de chaque vérification, rien d'autre : ni
    détail ni commande, qui peuvent porter des chemins."""
    _ecrire(os.path.join(dossier, FICHIER_DERNIER), resultat)
    chemin = os.path.join(dossier, FICHIER_HISTORIQUE)
    historique = _lire(chemin)
    if not isinstance(historique, list):
        historique = []
    historique.append(
        {
            "at": resultat["finished_at"],
            "checks": {c["id"]: c["verdict"] for c in resultat["checks"]},
        }
    )
    _ecrire(chemin, historique[-HISTORIQUE_MAX:])


def dernier(dossier, maintenant=None):
    """La réponse de « last » : le résultat gardé et son âge."""
    resultat = _lire(os.path.join(dossier, FICHIER_DERNIER))
    if not isinstance(resultat, dict):
        return {"format": FORMAT, "command": "last", "age_s": None, "result": None}
    maintenant = time.time() if maintenant is None else maintenant
    fin = resultat.get("finished_epoch")
    age = round(maintenant - fin, 1) if isinstance(fin, (int, float)) else None
    return {"format": FORMAT, "command": "last", "age_s": age, "result": resultat}


def historique(dossier):
    """La réponse de « history », la passe la plus ancienne d'abord."""
    runs = _lire(os.path.join(dossier, FICHIER_HISTORIQUE))
    return {
        "format": FORMAT,
        "command": "history",
        "runs": runs if isinstance(runs, list) else [],
    }


def lister():
    """La réponse de « list »."""
    return {
        "format": FORMAT,
        "command": "list",
        "checks": [
            {
                "id": identifiant(f),
                "section": s,
                "title": t(h.TITRES[f.__name__]),
                "icon": h.ICONES_VERIFICATIONS[f.__name__],
            }
            for s, f in h.VERIFICATIONS
        ],
    }


# ── CLI ────────────────────────────────────────────────────────────────


def analyser(argv):
    """Les arguments ; « run » quand aucune sous-commande n'est en tête."""
    argv = list(argv)
    if not argv or (argv[0] not in COMMANDES and argv[0] not in ("-h", "--help")):
        argv = ["run"] + argv
    commun = argparse.ArgumentParser(add_help=False)
    commun.add_argument("--pretty", action="store_true", help="indent the JSON")
    parser = argparse.ArgumentParser(
        description="The TODO healthcheck as JSON. Runs the read-only checks; "
        "never runs a resolution."
    )
    sous = parser.add_subparsers(dest="commande")
    run = sous.add_parser("run", parents=[commun], help="run the checks")
    run.add_argument("--root", default=RACINE, help="checkout to check")
    run.add_argument(
        "--files",
        choices=h.PORTEES_FICHIERS,
        default=h.FICHIERS_NON_COMMITES,
        help="file scope (default: uncommitted files)",
    )
    run.add_argument(
        "--repos",
        choices=h.PORTEES_DEPOTS,
        default=h.DEPOTS_ERPLIBRE,
        help="repository scope (default: ERPLibre only)",
    )
    run.add_argument(
        "--checks",
        default="",
        metavar="ID,...",
        help="only these checks (see the list command); such a partial "
        "run is never kept",
    )
    run.add_argument("--no-save", action="store_true", help="do not keep the result")
    sous.add_parser("last", parents=[commun], help="the last kept result")
    sous.add_parser("history", parents=[commun], help="the kept verdicts")
    sous.add_parser("list", parents=[commun], help="the known checks")
    return parser, parser.parse_args(argv)


def main(argv=None, environ=None):
    parser, args = analyser(sys.argv[1:] if argv is None else argv)
    dossier = dossier_etat(environ)
    code = 0
    try:
        if args.commande == "last":
            donnees = dernier(dossier)
        elif args.commande == "history":
            donnees = historique(dossier)
        elif args.commande == "list":
            donnees = lister()
        else:
            noms = [n.strip() for n in args.checks.split(",") if n.strip()]
            try:
                choisir(noms)
            except ValueError as exc:
                parser.error(str(exc))
            # git status ne réécrit pas l'index pour y noter ses stats :
            # une passe lancée à côté d'une opération git ne lui prend pas
            # son verrou.
            os.environ.setdefault("GIT_OPTIONAL_LOCKS", "0")
            donnees = executer(
                os.path.realpath(args.root), args.files, args.repos, noms
            )
            # Seule une passe complète est gardée : « last » vaut pour tout
            # le healthcheck, et une vérification absente n'y est pas un
            # succès.
            donnees["saved"] = not (args.no_save or donnees["partial"])
            if donnees["saved"]:
                try:
                    garder(donnees, dossier)
                except OSError as exc:
                    donnees["saved"] = False
                    donnees["save_error"] = f"{type(exc).__name__}: {exc}"
    except Exception as exc:
        traceback.print_exc(file=sys.stderr)
        donnees = {
            "format": FORMAT,
            "command": args.commande,
            "error": f"internal: {type(exc).__name__}: {exc}",
        }
        code = 1
    json.dump(
        donnees,
        sys.stdout,
        ensure_ascii=False,
        indent=2 if args.pretty else None,
    )
    sys.stdout.write("\n")
    return code


if __name__ == "__main__":
    sys.exit(main())
