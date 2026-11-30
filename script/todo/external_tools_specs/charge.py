#!/usr/bin/env python3
# © 2026 TechnoLibre (http://www.technolibre.ca)
# License AGPL-3.0 or later (http://www.gnu.org/licenses/agpl)
"""Catégorie « Test de charge (cibles autorisées) ».

Ports par défaut : 4700 à 4799 (PLAGES_PORTS["charge"]).

Chaque fiche porte intrusif=True : la garde (hôte retapé, plafonds,
consentement écrit) précède chaque lancement.

Les deux outils partagent la forme de la charge, réglée par trois questions
plafonnées :

- `vus` ou `utilisateurs` : la concurrence, au plus CONCURRENCE_MAX ;
- `duree` : au plus DUREE_MAX, passée à l'outil en secondes entières ;
- `debit` : 0 laisse chaque utilisateur à une requête par seconde (le débit
  total vaut donc au plus la concurrence) ; au-delà, le débit total visé en
  requêtes par seconde, au plus DEBIT_MAX.

Le scénario généré (`fichiers`) porte la cible et ces valeurs en clair : le
fichier posé à côté du rapport redit ce qui a tourné. Un script de
l'opérateur (scenarios/) reçoit la cible par TARGET_URL ; les plafonds
s'imposent à lui par la ligne de commande. Pour k6, --vus et --duration
remplacent ses scénarios et --rps borne toujours le débit total (`debit`,
ou la concurrence quand `debit` est nul). Pour Locust, -u et -t valent
sauf si le locustfile déclare une classe LoadTestShape ; Locust n'a aucun
plafond global de débit, et le rythme d'un locustfile de l'opérateur est
celui de son wait_time : `debit` ne vaut que pour le scénario généré.

En conteneur, l'outil partage le réseau de l'hôte du moteur
(« --network=host ») : aucun réseau en pont n'est créé, et une cible en
127.0.0.1 est cette machine avec Docker en root ou Podman sous Linux. Avec
Docker sans privilège (RootlessKit), un moteur joint par DOCKER_HOST ou un
moteur dans une machine virtuelle, ce réseau est celui de l'espace de noms
ou de la machine du moteur : 127.0.0.1 n'y est pas cette machine.
L'interface web de Locust publie au contraire son port depuis un réseau en
pont, ce qui vaut pour tous les moteurs. Ce qu'elle lance échappe à la
garde et aux plafonds : le moteur redit la mise en garde des cibles
autorisées à chaque déploiement et à chaque démarrage, et l'indice de
démarrage (indice_demarrage) dit ce qu'elle lance.

k6 rend K6_CODE_SEUILS quand un seuil (threshold) d'un scénario est
franchi : un constat, rapport complet (codes_constat).
"""

import csv
import dataclasses
import json
import math
import urllib.parse

from script.todo.external_tools_spec import (
    Binaire,
    Conteneur,
    Outil,
    Paquet,
    Port,
    Question,
    Service,
    Texte,
    Venv,
    Version,
    duree_secondes,
)

# Les plafonds durs, communs aux deux outils.
CONCURRENCE_MAX = 200
DUREE_MAX = "10m"
DEBIT_MAX = 500

K6_VERSION = "2.4.0"
IMAGE_K6 = f"docker.io/grafana/k6:{K6_VERSION}"
LOCUST_VERSION = "2.47.0"
IMAGE_LOCUST = f"docker.io/locustio/locust:{LOCUST_VERSION}"

# Le code de sortie de k6 quand un seuil (threshold) est franchi.
K6_CODE_SEUILS = 99

# L'option de « run » des deux modes conteneur : le réseau de l'hôte.
RESEAU_HOTE = ("--network=host",)

# Le délai laissé aux requêtes en vol après la durée, en secondes.
ARRET_SECONDES = 5


# ----------------------------------------------------------------------
# Les questions communes


def _question_concurrence(variable, texte):
    """La concurrence : 10 par défaut, CONCURRENCE_MAX au plus."""
    return Question(variable, texte, "int", 10, 1, CONCURRENCE_MAX)


QUESTION_DUREE = Question(
    "duree",
    Texte(en="Duration", fr="Durée"),
    "duree",
    "30s",
    "1s",
    DUREE_MAX,
)

QUESTION_DEBIT = Question(
    "debit",
    Texte(
        en="Total rate in requests/s (0: one request per second per user)",
        fr="Débit total en requêtes/s (0 : une requête par seconde par"
        " utilisateur)",
    ),
    "int",
    0,
    0,
    DEBIT_MAX,
)

# Locust ne borne le débit que du scénario généré : la question le dit.
QUESTION_DEBIT_LOCUST = dataclasses.replace(
    QUESTION_DEBIT,
    texte=Texte(
        en="Total rate in requests/s, generated scenario only (0: one"
        " request per second per user)",
        fr="Débit total en requêtes/s, scénario généré seulement (0 : une"
        " requête par seconde par utilisateur)",
    ),
)


def secondes(duree):
    """La durée « 30s », « 5m », « 1500ms »… en secondes entières, arrondie
    au-dessus et jamais nulle : les deux outils la reçoivent ainsi."""
    return max(1, math.ceil(duree_secondes(duree) or 1))


# ----------------------------------------------------------------------
# k6


def k6_periode(duree_s):
    """La période du tableau de bord, en secondes : le rapport HTML ne
    trace ses courbes qu'au-delà de trois périodes, d'où une période d'un
    trentième de la durée, entre 1 et 10 s."""
    return min(10, max(1, duree_s // 30))


def k6_scenario(vus, duree_s, debit):
    """La forme de charge du scénario généré (options.scenarios.charge).

    `debit` nul : `vus` utilisateurs en boucle fermée, chacun marquant une
    pause d'une seconde après sa requête. Sinon un débit d'arrivée constant
    de `debit` itérations par seconde, servi par `vus` utilisateurs au plus.
    """
    commun = {"duration": f"{duree_s}s", "gracefulStop": f"{ARRET_SECONDES}s"}
    if debit <= 0:
        return {"executor": "constant-vus", "vus": vus, **commun}
    return {
        "executor": "constant-arrival-rate",
        "rate": debit,
        "timeUnit": "1s",
        "preAllocatedVUs": vus,
        "maxVUs": vus,
        **commun,
    }


def k6_script(cible, vus, duree_s, debit):
    """Le scénario k6 généré : une requête GET de `cible` par itération.

    Les redirections ne sont pas suivies (maxRedirects 0) : une itération
    est exactement une requête, et le débit d'arrivée plafonne donc les
    requêtes. Les corps de réponse sont jetés à la lecture.
    """
    options = {
        "discardResponseBodies": True,
        "maxRedirects": 0,
        "scenarios": {"charge": k6_scenario(vus, duree_s, debit)},
    }
    pause = "  sleep(1);\n" if debit <= 0 else ""
    return (
        "// Generated by ERPLibre TODO > External tools > k6.\n"
        'import http from "k6/http";\n'
        'import { check, sleep } from "k6";\n'
        "\n"
        f"const TARGET = {json.dumps(cible)};\n"
        "\n"
        f"export const options = {json.dumps(options, indent=2)};\n"
        "\n"
        "export default function () {\n"
        "  const reponse = http.get(TARGET);\n"
        '  check(reponse, { "status < 400": (r) => r.status > 0'
        " && r.status < 400 });\n"
        f"{pause}"
        "}\n"
    )


def _k6_fichiers(ctx):
    return {
        "scenario.js": k6_script(
            ctx.cible,
            ctx.options["vus"],
            secondes(ctx.options["duree"]),
            ctx.options["debit"],
        )
    }


def k6_plafond_rps(vus, debit):
    """Le plafond --rps : `debit` s'il est non nul, sinon `vus`, soit une
    requête par seconde et par utilisateur, ce que promet la question."""
    return debit if debit > 0 else vus


def _k6_arguments(ctx):
    """`k6 run` : résumé JSON par --summary-export, rapport HTML par le
    tableau de bord exporté, sans port HTTP ouvert (PORT -1) ni rapport
    d'usage envoyé à l'éditeur.

    Le scénario généré porte sa forme de charge. Un script de l'opérateur
    reçoit --vus et --duration, qui remplacent ses propres scénarios : les
    plafonds valent pour lui aussi. --rps, plafond global des requêtes par
    seconde, accompagne tout lancement (k6_plafond_rps) : sans lui, un
    script sans pause enchaîne ses requêtes aussi vite que la cible répond.
    """
    duree_s = secondes(ctx.options["duree"])
    args = [
        "run",
        "--quiet",
        "--no-usage-report",
        "--summary-export",
        ctx.sortie(".json"),
        "-e",
        f"TARGET_URL={ctx.cible}",
    ]
    if ctx.scenario:
        args += ["--vus", str(ctx.options["vus"]), "--duration", f"{duree_s}s"]
    args += [
        "--rps",
        str(k6_plafond_rps(ctx.options["vus"], ctx.options["debit"])),
    ]
    args.append(ctx.scenario or ctx.fichier("scenario.js"))
    env = {
        "K6_NO_USAGE_REPORT": "true",
        "K6_WEB_DASHBOARD": "true",
        "K6_WEB_DASHBOARD_PORT": "-1",
        "K6_WEB_DASHBOARD_PERIOD": f"{k6_periode(duree_s)}s",
        "K6_WEB_DASHBOARD_EXPORT": ctx.sortie(".html"),
    }
    return args, env


def _nombre(valeur, decimales=2):
    """`valeur` arrondie pour l'affichage ; « ? » si ce n'est pas un
    nombre."""
    if isinstance(valeur, bool) or not isinstance(valeur, (int, float)):
        return "?"
    return f"{round(valeur, decimales):g}"


def k6_resume(donnees):
    """Les lignes tirées du résumé de --summary-export, sous les noms des
    métriques de k6 ; [] si elles manquent."""
    metriques = donnees.get("metrics") if isinstance(donnees, dict) else None
    if not isinstance(metriques, dict):
        return []
    lignes = []
    requetes = metriques.get("http_reqs")
    if isinstance(requetes, dict):
        lignes.append(
            f"http_reqs = {_nombre(requetes.get('count'), 0)}"
            f" ({_nombre(requetes.get('rate'))}/s)"
        )
    echecs = metriques.get("http_req_failed")
    if isinstance(echecs, dict):
        taux = echecs.get("value")
        if isinstance(taux, (int, float)) and not isinstance(taux, bool):
            lignes.append(f"http_req_failed = {_nombre(taux * 100)} %")
    durees = metriques.get("http_req_duration")
    if isinstance(durees, dict):
        lignes.append(
            f"http_req_duration avg = {_nombre(durees.get('avg'))} ms,"
            f" p(95) = {_nombre(durees.get('p(95)'))} ms"
        )
    return lignes


def _k6_apres(ctx, code):
    try:
        with open(ctx.souche + ".json", encoding="utf-8") as fichier:
            return k6_resume(json.load(fichier))
    except (OSError, ValueError):
        return []


K6 = Outil(
    cle="k6",
    libelle="k6",
    icone="📈",
    resume=Texte(
        en="Load test of a URL, scripted in JavaScript",
        fr="Test de charge d'une URL, scripté en JavaScript",
    ),
    categorie="charge",
    rang=10,
    genre="cli",
    licence="AGPL-3.0-only",
    modes=(
        Binaire(
            url="https://github.com/grafana/k6/releases/download/v{v}/"
            "k6-v{v}-linux-{arch}.tar.gz",
            version=K6_VERSION,
            sha256={
                "amd64": "5a5ecf23529ccf93135bc7e5b0c1cd51"
                "26ecf5f2672e22eed1556a0ab74abb87",
                "arm64": "7bb415f59d81ad649a86f6da6b3e1bd2"
                "e4e64e84909deef13e9bca70608abccb",
            },
            executable="k6",
            membre="k6-v{v}-linux-{arch}/k6",
        ),
        Paquet(
            binaires=("k6",),
            commun={},
            par_famille={
                "zypper": {"k6": "k6"},
                "apt-get": None,
                "dnf": None,
                "pacman": None,
            },
            darwin="brew install k6",
            notes={
                "zypper": Texte(
                    en="Packaged by openSUSE Tumbleweed, not by Leap.",
                    fr="Empaqueté par openSUSE Tumbleweed, pas par Leap.",
                )
            },
        ),
        Conteneur(image=IMAGE_K6, options=RESEAU_HOTE),
    ),
    version=Version(("version",), r"k6 v(\d+)\.(\d+)\.(\d+)", (2, 4, 0)),
    options=(
        _question_concurrence(
            "vus", Texte(en="Virtual users", fr="Utilisateurs virtuels")
        ),
        QUESTION_DUREE,
        QUESTION_DEBIT,
    ),
    arguments=_k6_arguments,
    fichiers=_k6_fichiers,
    apres=_k6_apres,
    rapports=(".json", ".html"),
    codes_constat=(K6_CODE_SEUILS,),
    intrusif=True,
    scenarios=(".js",),
    note=Texte(
        en="Your own scripts read the target from __ENV.TARGET_URL; the"
        " user and duration caps replace their own load shape, and --rps"
        " holds them to the rate (0: one request per second per user). In"
        " a container, 127.0.0.1 is this machine only with rootful Docker"
        " or Podman on Linux.",
        fr="Vos scripts lisent la cible dans __ENV.TARGET_URL ; les plafonds"
        " d'utilisateurs et de durée remplacent leur propre forme de charge,"
        " et --rps les tient au débit (0 : une requête par seconde par"
        " utilisateur). En conteneur, 127.0.0.1 n'est cette machine qu'avec"
        " Docker en root ou Podman sous Linux.",
    ),
    depot="https://github.com/grafana/k6",
)


# ----------------------------------------------------------------------
# Locust


def locust_hote_chemin(cible):
    """(hôte, chemin) d'une URL : « schéma://hôte[:port] » pour -H, et le
    chemin suivi de sa requête, « / » au moins, pour la tâche."""
    morceaux = urllib.parse.urlsplit(cible)
    hote = f"{morceaux.scheme}://{morceaux.netloc}"
    chemin = morceaux.path or "/"
    if morceaux.query:
        chemin += "?" + morceaux.query
    return hote, chemin


def locust_utilisateurs(utilisateurs, debit):
    """Les utilisateurs démarrés par le scénario généré : `utilisateurs`,
    ramenés à `debit` quand le débit est non nul et plus petit.

    Chaque utilisateur lance sa première requête dès son démarrage, avant
    toute attente : plus d'utilisateurs que de requêtes par seconde
    dépasseraient le débit pendant la montée, quel que soit leur rythme.
    Ramenés à `debit`, ils lancent ensemble au plus `debit` premières
    requêtes, puis chacun en tient debit / utilisateurs par seconde.
    """
    utilisateurs = max(1, utilisateurs)
    if debit <= 0:
        return utilisateurs
    return max(1, min(utilisateurs, math.ceil(debit)))


def locust_debit_utilisateur(utilisateurs, debit):
    """Les requêtes par seconde de chaque utilisateur démarré : 1 si
    `debit` est nul, sinon le débit total partagé entre les utilisateurs
    que démarre locust_utilisateurs()."""
    if debit <= 0:
        return 1.0
    return debit / locust_utilisateurs(utilisateurs, debit)


def locust_montee(utilisateurs):
    """Les utilisateurs démarrés par seconde : tous en cinq secondes."""
    return max(1, math.ceil(utilisateurs / 5))


def locust_script(chemin, debit_utilisateur):
    """Le locustfile généré : chaque utilisateur demande `chemin` (relatif
    à -H) au rythme de `debit_utilisateur` requêtes par seconde.

    Les valeurs passent par repr() : le fichier reste du Python valide,
    quelle que soit la requête de l'URL.
    """
    return (
        '"""Generated by ERPLibre TODO > External tools > Locust."""\n'
        "\n"
        "from locust import FastHttpUser, constant_throughput, task\n"
        "\n"
        f"TARGET_PATH = {chemin!r}\n"
        f"RATE_PER_USER = {float(debit_utilisateur)!r}\n"
        "\n"
        "\n"
        "class Target(FastHttpUser):\n"
        "    wait_time = constant_throughput(RATE_PER_USER)\n"
        "\n"
        "    @task\n"
        "    def get_target(self):\n"
        "        self.client.get(TARGET_PATH, name=TARGET_PATH or '(host URL)')\n"
    )


def _locust_fichiers(ctx):
    _, chemin = locust_hote_chemin(ctx.cible)
    debit = locust_debit_utilisateur(
        ctx.options["utilisateurs"], ctx.options["debit"]
    )
    return {"locustfile.py": locust_script(chemin, debit)}


def _locust_arguments(ctx):
    """`locust --headless` borné par -u, -r et -t, avec les rapports CSV
    (« <souche>.locust_*.csv »), HTML et JSON (--json-file ajoute .json).

    Le scénario généré démarre locust_utilisateurs() utilisateurs, que son
    débit soit tenu dès la montée ; un locustfile de l'opérateur en démarre
    `utilisateurs`, à son propre rythme.

    --exit-code-on-error 0 : des requêtes en échec ne font pas un code non
    nul, le résumé les compte ; un code non nul dit un échec de l'outil.
    PYTHONDONTWRITEBYTECODE garde reports/ sans __pycache__.
    """
    hote, _ = locust_hote_chemin(ctx.cible)
    utilisateurs = ctx.options["utilisateurs"]
    if not ctx.scenario:
        utilisateurs = locust_utilisateurs(utilisateurs, ctx.options["debit"])
    args = [
        "-f",
        ctx.scenario or ctx.fichier("locustfile.py"),
        "--headless",
        "-H",
        hote,
        "-u",
        str(utilisateurs),
        "-r",
        str(locust_montee(utilisateurs)),
        "-t",
        f"{secondes(ctx.options['duree'])}s",
        "--stop-timeout",
        str(ARRET_SECONDES),
        "--only-summary",
        "--exit-code-on-error",
        "0",
        "--csv",
        ctx.sortie(".locust"),
        "--html",
        ctx.sortie(".html"),
        "--json-file",
        ctx.sortie(""),
    ]
    env = {"TARGET_URL": ctx.cible, "PYTHONDONTWRITEBYTECODE": "1"}
    return args, env


# Les colonnes de la ligne « Aggregated » de <souche>.locust_stats.csv,
# et leur unité.
COLONNES_LOCUST = (
    ("Request Count", ""),
    ("Failure Count", ""),
    ("Requests/s", "/s"),
    ("Average Response Time", " ms"),
    ("95%", " ms"),
)


def locust_resume(lignes_csv):
    """La ligne « Aggregated » des statistiques CSV, sous les noms des
    colonnes de Locust ; [] si elle manque."""
    for ligne in lignes_csv:
        if ligne.get("Name") != "Aggregated":
            continue
        morceaux = []
        for colonne, unite in COLONNES_LOCUST:
            valeur = ligne.get(colonne)
            try:
                nombre = float(valeur)
            except (TypeError, ValueError):
                continue
            morceaux.append(f"{colonne} = {_nombre(nombre)}{unite}")
        return [", ".join(morceaux)] if morceaux else []
    return []


def _locust_apres(ctx, code):
    chemin = ctx.souche + ".locust_stats.csv"
    try:
        with open(chemin, encoding="utf-8", newline="") as fichier:
            return locust_resume(list(csv.DictReader(fichier)))
    except (OSError, ValueError, csv.Error):
        return []


# Le scénario de l'interface web, dans le gabarit : une requête GET de l'URL
# saisie comme hôte, par utilisateur et par seconde. Le test le compare au
# gabarit, qui le porte en clair.
SCENARIO_WEB_LOCUST = locust_script("", 1)

LOCUST = Outil(
    cle="locust",
    libelle="Locust",
    icone="🦗",
    resume=Texte(
        en="Load test scripted in Python, with a web interface",
        fr="Test de charge scripté en Python, avec interface web",
    ),
    categorie="charge",
    rang=20,
    genre="cli+service",
    licence="MIT",
    modes=(
        Venv(
            exigences=(f"locust=={LOCUST_VERSION}",),
            executable="locust",
            python_min=(3, 11),
            binaires_seuls=True,
        ),
        Paquet(
            binaires=("locust",),
            commun={},
            par_famille={
                "apt-get": {"locust": "python3-locust"},
                "dnf": None,
                "pacman": None,
                "zypper": None,
            },
            notes={
                "apt-get": Texte(
                    en="Debian packages 2.47 from forky on; older Debian and"
                    " Ubuntu releases fail the version check.",
                    fr="Debian empaquette la 2.47 à partir de forky ; les"
                    " Debian et Ubuntu antérieures échouent au contrôle de"
                    " version.",
                )
            },
        ),
        Conteneur(image=IMAGE_LOCUST, options=RESEAU_HOTE),
    ),
    version=Version(("--version",), r"locust (\d+)\.(\d+)\.(\d+)", (2, 47, 0)),
    options=(
        _question_concurrence(
            "utilisateurs", Texte(en="Users", fr="Utilisateurs")
        ),
        QUESTION_DUREE,
        QUESTION_DEBIT_LOCUST,
    ),
    arguments=_locust_arguments,
    fichiers=_locust_fichiers,
    apres=_locust_apres,
    rapports=(".html", ".json", ".locust_stats.csv"),
    intrusif=True,
    scenarios=(".py",),
    note=Texte(
        en="Your own locustfiles get the host by -H and the URL by"
        " TARGET_URL; their wait_time sets their rate, which no cap bounds,"
        " and a LoadTestShape class in them overrides the user and duration"
        " caps. In a container, 127.0.0.1 is this machine only with rootful"
        " Docker or Podman on Linux.",
        fr="Vos locustfiles reçoivent l'hôte par -H et l'URL par TARGET_URL ;"
        " leur wait_time fixe leur débit, qu'aucun plafond ne borne, et une"
        " classe LoadTestShape y remplace les plafonds d'utilisateurs et de"
        " durée. En conteneur, 127.0.0.1 n'est cette machine qu'avec Docker"
        " en root ou Podman sous Linux.",
    ),
    service=Service(
        projet="erplibre_locust",
        images=(IMAGE_LOCUST,),
        bind="LOCUST_BIND",
        ports=(
            Port(
                "LOCUST_PORT",
                4710,
                Texte(
                    en="Host port of the web interface",
                    fr="Port de l'interface web sur l'hôte",
                ),
            ),
        ),
        port_web="LOCUST_PORT",
        sonde="/",
        delai_pret=90,
        indice_demarrage=Texte(
            en="No account. The web interface runs the built-in scenario"
            " (one GET of the host URL per user per second), without the"
            " guard: authorised targets only. It runs in its own"
            " network: 127.0.0.1 there is the container, so reach this"
            " machine by its network address. Your own locustfiles run"
            " from Run an analysis.",
            fr="Aucun compte. L'interface web lance le scénario intégré"
            " (un GET de l'URL de l'hôte par utilisateur et par seconde),"
            " sans la garde : cibles autorisées seulement. Elle tourne"
            " dans son propre réseau : 127.0.0.1 y est le conteneur, et"
            " cette machine se joint par son adresse réseau. Vos"
            " locustfiles passent par Lancer une analyse.",
        ),
        exposition_confirmee=True,
        exposition=Texte(
            en="Anyone who reaches it starts a load test from this machine,"
            " against any target and with no cap on users.",
            fr="Quiconque la joint lance un test de charge depuis cette"
            " machine, contre n'importe quelle cible et sans plafond"
            " d'utilisateurs.",
        ),
    ),
    depot="https://github.com/locustio/locust",
)

OUTILS_CATEGORIE = [K6, LOCUST]
