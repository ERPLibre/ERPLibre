#!/usr/bin/env python3
# © 2026 TechnoLibre (http://www.technolibre.ca)
# License AGPL-3.0 or later (http://www.gnu.org/licenses/agpl)
"""L'écran du banc d'essai mobile local (Textual).

    mobile_bench_tui.py

Une ligne d'en-tête, toujours visible, résume le banc : serveur, adresse
LAN, téléphone en usage (lu dans la liste adb), autorité de certification
et gabarit, chacun en vert, en jaune ou en rouge avec un mot qui dit
pourquoi. Sous elle, un bandeau
nomme ce qui demande une action (gabarit périmé, adresse LAN changée,
fichier illisible). Les panneaux sont des onglets, touches 1 à 5 :

    1  Serveur     c créer  r remettre à zéro  d supprimer  D tout supprimer
                   s démarrer/arrêter  h schéma  k certificat  m module
                   u utilisateurs  l suivre l'adresse LAN
    2  Téléphone   w USB → Wi-Fi  p appairer  x déconnecter  b compiler et
                   installer l'APK du banc  a bench_setup  n prérequis des
                   notifications  i installer l'autorité
    3  Tests       cible, scénarios cochés (espace), entrée lance, g ouvre
                   le journal du dernier run
    4  Émulateurs  e démarrer  q arrêter ; b, a, n et i visent l'émulateur
                   choisi
    5  Journal     filtre par source, o source suivante, f suivre

L'écran ne fait rien lui-même : il appelle un `bench` à l'interface de
mobile_bench_control.Bench, que les tests remplacent par un faux. Chaque
action et la lecture de l'état tournent dans un fil de travail : l'écran
ne gèle pas pendant la construction d'un gabarit ou d'un APK. Une seule
action tourne à la fois ; une autre touche d'action pendant ce temps est
refusée par un avis qui nomme celle en cours. Toutes les `tick_seconds`
secondes, un fil fait un pas de reconnexion du téléphone (sauf pendant une
action), relit l'état du banc et celui des appareils.

La ligne de suivi, sous l'en-tête, montre l'action en cours (une Tache) :
un indicateur qui tourne, son libellé, le temps écoulé, son étape et la
dernière ligne qu'elle a écrite au journal, redessinés deux fois par
seconde. L'étape vient des lignes du journal : les marqueurs de
compile_and_run.sh et les tâches de Gradle pour la compilation, les blocs
et les vérifications de run.py pour les scénarios. À la fin, la ligne
garde l'issue (✅, ❌ avec sa raison, ⏹ annulée) jusqu'à l'action
suivante. Échap annule la compilation ou un run de scénarios : la tâche
tourne dans un bloc Bench.cancellable sous son propre jeton, que
Bench.cancel exige, si bien qu'une annulation tardive n'arrête jamais
l'action suivante. ⏹ ne s'affiche que quand le banc confirme avoir arrêté
quelque chose ; sinon l'action finit sur son issue réelle. Les autres
actions vont à leur terme.

Pendant un run, le tableau des résultats du panneau Tests gagne une ligne
dès que run.py annonce une vérification (⏳ et son temps qui court), close
à son statut (✅, ❌, ⏭, avec sa durée et son détail) ; le résumé final de
run.py répète les vérifications sans ajouter de ligne. Une vérification
encore ouverte à la fin du run se clôt ⏹ « annulé » quand le banc a
confirmé l'annulation, ⚠ « interrompue » pour toute autre fin (échéance,
plantage, sortie prématurée). Chaque run laisse son journal
(mobile_bench_phone.RunLog) : le panneau Tests en donne le chemin, la
ligne de suivi le nomme à la fin, et `g` l'ouvre. Au lancement de l'écran
et à chaque retour au panneau Tests, le dernier journal est le plus récent
de `cache/mobile_bench/runs/` : `g` ouvre celui d'une session précédente.

Une touche qui ne s'applique pas est grisée et le panneau dit pourquoi :
`a` tant que le checkout des tests ne connaît pas bench_setup, `e` sans
KVM ; chat_push reste décoché tant que ntfy ne tourne pas ; aucun scénario
ne part sur une cible dont la WebView est trop ancienne.

Le journal reçoit les lignes du banc par `bench.log`, que l'écran pose à
son montage, depuis n'importe quel fil ; il est affiché en
`rich.text.Text` brut, jamais en balisage : une ligne de journal porte
des crochets que le balisage prendrait pour les siens.

Quitter (q, ou Ctrl+Q sur l'onglet Émulateurs, où q arrête l'émulateur)
demande, quand un serveur tourne, de les arrêter (par défaut) ou de les
laisser tourner : ils vivent dans leur propre session et survivent à
l'écran. Pendant une action, quitter demande d'abord s'il faut attendre sa
fin, ou l'annuler quand elle s'annule.
"""

import argparse
import collections
import contextlib
import dataclasses
import functools
import os
import re
import shutil
import subprocess
import sys
import threading
import time
from pathlib import Path

RACINE = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
if RACINE not in sys.path:
    # APPEND : lancé comme script, sys.path[0] est script/todo, qui doit
    # garder la priorité sur la racine.
    sys.path.append(RACINE)

from script.todo import mobile_bench as mb  # noqa: E402
from script.todo import mobile_bench_control as ctl  # noqa: E402
from script.todo import mobile_bench_phone as ph  # noqa: E402
from script.todo.todo_i18n import t  # noqa: E402

TICK_SECONDS = 5.0

#: Les lignes que le journal garde, toutes sources confondues.
LOG_MAX = 5000

#: Les onglets, dans l'ordre des touches 1 à 5.
TABS = ("server", "phone", "tests", "emulators", "log")

#: Les états du serveur qui ont au moins un service lancé : « s » les
#: arrête, et quitter demande quoi en faire.
_EN_MARCHE = ("running", "degraded", "starting")

_STYLE_SERVEUR = {
    "running": "green",
    "degraded": "yellow",
    "starting": "yellow",
    "building template": "yellow",
    "stopped": "yellow",
    "no db": "yellow",
    "error": "red",
}

#: Les actions du panneau Serveur et du panneau Journal : check_action ne
#: les permet que sur leur onglet.
_ACTIONS_SERVEUR = (
    "create",
    "reset",
    "drop",
    "drop_all",
    "start_stop",
    "scheme",
    "cert",
    "module",
    "users",
)
_ACTIONS_JOURNAL = ("follow", "next_source")

#: Les actions du seul panneau Téléphone, et celles qu'il partage avec le
#: panneau Émulateurs, où elles visent l'émulateur choisi.
_ACTIONS_TELEPHONE = ("wifi", "pair", "disconnect")
_ACTIONS_CIBLE = ("build", "build_normal", "bench_setup", "prerequisites", "install_ca")
_ACTIONS_EMULATEURS = ("start_avd", "stop_avd")

#: Le délai, en secondes, pendant lequel « y » confirme « D ».
DROP_ALL_SECONDS = 10.0

#: L'intervalle, en secondes, auquel la ligne de suivi se redessine.
JOB_REFRESH_SECONDS = 0.5

#: Le pas, en secondes, auquel l'écran redemande Bench.cancel tant que
#: l'action à annuler n'a pas lancé son processus.
CANCEL_RETRY_SECONDS = 0.2

#: Le temps, en secondes, qu'une action finie attend la réponse de
#: Bench.cancel avant de rendre son issue : SIGTERM, la grâce, SIGKILL.
CANCEL_WAIT_SECONDS = 2 * ctl.CANCEL_GRACE + 10

#: Les images de l'indicateur qui tourne pendant une action.
SPINNER = "⠋⠙⠹⠸⠼⠴⠦⠧⠇⠏"

#: Les sources du journal qu'écrit l'action elle-même : la dernière ligne
#: de la ligne de suivi n'en vient que d'elles, pas des journaux d'Odoo, de
#: ntfy ou des mandataires que chaque tick relit.
_SOURCES_TACHE = ("bench", "adb", "build", "run.py")

#: Le libellé de chaque action, par le nom que lui donne _lancer ; clés de
#: todo_i18n.
JOB_LABELS = {
    "create": "Create the database",
    "reset": "Reset the database",
    "drop": "Drop the database",
    "drop all": "Drop the database and the template",
    "start": "Start the servers",
    "stop": "Stop the servers",
    "scheme": "Switch the scheme",
    "certificate": "Re-issue the certificate",
    "fetch module": "Fetch the module",
    "users": "Read the users",
    "follow LAN": "Follow the LAN address",
    "wifi": "Move the phone to Wi-Fi",
    "pair": "Pair the phone",
    "disconnect": "Disconnect the phone",
    "build": "Build and install the bench APK",
    "build_normal": "Build and install the normal APK",
    "bench_setup": "Run bench_setup",
    "list prerequisites": "Read the push prerequisites",
    "prerequisites": "Apply the push prerequisites",
    "install CA": "Install the CA",
    "run": "Run the scenarios",
    "start emulator": "Start the emulator",
    "stop emulator": "Stop the emulator",
}

#: Les étapes de compile_and_run.sh par leur numéro (voir
#: mobile_bench_phone.build_step) ; clés de todo_i18n.
BUILD_STEPS = {
    1: "web bundle (npm, vite)",
    2: "Capacitor sync",
    3: "Gradle assembleDebug",
    4: "adb install -r",
}

# La tâche que Gradle commence : « > Task :app:… ». Sa sortie passe par
# un tube, Gradle écrit donc en console simple, sans pourcentage : la
# tâche en cours est le seul avancement qu'il donne.
_RE_TACHE_GRADLE = re.compile(r"^> Task (?P<tache>:\S+)")
# Les lignes de run.py : le bloc d'un scénario, une vérification qui
# commence, son statut (« ✅ [OK] vérification — détail »), puis le résumé
# final ; les deux derniers dans l'une ou l'autre langue, comme les lit
# mobile_bench.parse_run_summary.
_RE_SCENARIO = re.compile(r"^== (?P<scenario>\S+) — ")
_RE_VERIFICATION = re.compile(r"^  ▸ (?P<verification>.+)$")
_RE_STATUT = mb.RE_RUN_STATUS
_RE_RESUME = mb.RE_RUN_SUMMARY

#: L'icône de chaque statut de vérification au tableau des résultats :
#: None tant qu'elle tourne ; quand le run a fini sans lui donner de
#: statut, « stopped » si le banc a confirmé l'avoir arrêté (annulation),
#: « interrupted » sinon (échéance, plantage, sortie prématurée).
CHECK_ICONS = {
    None: "⏳",
    "ok": "✅",
    "fail": "❌",
    "skip": "⏭",
    "stopped": "⏹",
    "interrupted": "⚠",
}

#: La clé todo_i18n que le détail d'une vérification close sans statut
#: montre quand run.py ne lui en a donné aucun.
CHECK_LABELS = {
    "stopped": "cancelled",
    "interrupted": "interrupted",
}


def _etat_serveur(etat):
    return {
        "no db": t("Bench server: no db"),
        "building template": t("Bench server: building template"),
        "stopped": t("Bench server: stopped"),
        "starting": t("Bench server: starting"),
        "running": t("Bench server: running"),
        "degraded": t("Bench server: degraded"),
        "error": t("Bench server: error"),
    }.get(etat, etat)


def _etat_gabarit(etat):
    return {
        "ok": t("Bench template: ok"),
        "stale": t("Bench template: stale"),
        "missing": t("Bench template: missing"),
    }.get(etat, etat)


def _schema(scheme):
    """Le libellé d'un schéma ; http dit qu'il circule en clair."""
    return t("http (cleartext)") if scheme == "http" else scheme


def header_segments(s, a=None, target=None):
    """[(texte, style)] de l'en-tête pour le BenchStatus `s`, dans l'ordre
    serveur, LAN, téléphone, autorité, gabarit. Le style est `green`,
    `yellow` ou `red` ; un élément jaune ou rouge porte dans son texte le
    mot qui dit pourquoi. `a` (Appareils) et `target` (le serial de la
    cible des scénarios) donnent le téléphone : voir phone_segment."""
    serveur = t("Server ● {state} {scheme}").format(
        state=_etat_serveur(s.server), scheme=s.scheme
    )
    if s.server == "degraded" and s.degraded:
        serveur += " " + t("({services} down)").format(services=", ".join(s.degraded))
    segments = [(serveur, _STYLE_SERVEUR.get(s.server, "red"))]

    if s.lan_ip is None:
        segments.append((t("LAN none"), "red"))
    elif s.lan_changed:
        segments.append((t("LAN {ip} changed").format(ip=s.lan_ip), "yellow"))
    else:
        segments.append((t("LAN {ip}").format(ip=s.lan_ip), "green"))

    segments.append(phone_segment(s, a, target))

    segments.append(
        {
            "confirmed": ("CA ✓", "green"),
            "not installed": ("CA ✗", "red"),
        }.get(s.ca, ("CA ?", "yellow"))
    )

    sha = s.module.sha[:7] if s.module else ""
    if s.template == "ok":
        segments.append((t("Template ✓ {sha}").format(sha=sha).rstrip(), "green"))
    else:
        segments.append(
            (
                t("Template {state} {sha}")
                .format(state=_etat_gabarit(s.template), sha=sha)
                .rstrip(),
                "yellow",
            )
        )
    return segments


def server_lines(s):
    """[(texte, style ou None)] du panneau Serveur pour `s` : état, schéma,
    URL, ports, source du module, fin de validité du certificat, gabarit,
    puis l'aide des touches."""
    lignes = []
    etat = _etat_serveur(s.server)
    if s.server == "degraded" and s.degraded:
        etat += " " + t("({services} down)").format(services=", ".join(s.degraded))
    lignes.append((f"{t('State'):12} {etat}", _STYLE_SERVEUR.get(s.server, "red")))
    lignes.append((f"{t('Scheme'):12} {_schema(s.scheme)}", None))
    if s.urls:
        for cle in ("http", "https", "ntfy_http", "ntfy_https"):
            if cle in s.urls:
                lignes.append(
                    (
                        f"{'URL' if cle == 'http' else '':12} {cle:11} {s.urls[cle]}",
                        None,
                    )
                )
    else:
        lignes.append((f"{'URL':12} {t('none: no LAN address')}", "red"))
    if s.ports:
        ports = "  ".join(f"{cle} {numero}" for cle, numero in s.ports.items())
        lignes.append((f"{t('Ports'):12} {ports}", None))
    if s.module:
        module = f"{s.module.sha[:7]} {s.module.version}".rstrip()
        lignes.append((f"{t('Module'):12} {module}  {s.module.subject}", None))
        if s.module_newer:
            lignes.append(
                (f"{'':12} {t('newer commit available: c or r exports it')}", "yellow")
            )
    else:
        lignes.append(
            (f"{t('Module'):12} {t('not exported yet: c exports it')}", "yellow")
        )
    if s.cert_expiry:
        expiration = s.cert_expiry.strftime("%Y-%m-%d")
        lignes.append(
            (
                f"{t('Certificate'):12} {t('expires {date}').format(date=expiration)}",
                None,
            )
        )
    else:
        lignes.append((f"{t('Certificate'):12} {t('none yet: s issues it')}", None))
    lignes.append((f"{t('Template'):12} {_etat_gabarit(s.template)}", None))
    lignes.append(("", None))
    lignes.append(
        (
            t(
                "Keys: c create · r reset · d drop · D drop all · s start/stop · h scheme · k certificate · m fetch module · u users · l follow LAN"
            ),
            "dim",
        )
    )
    return lignes


def banner_lines(s):
    """Les phrases du bandeau pour `s` : ce qui demande une action, puis
    les problèmes tels que le banc les rapporte. [] quand tout va."""
    lignes = []
    if s.template == "stale":
        lignes.append(t("Template stale: c or r rebuilds it."))
    if s.lan_changed and s.lan_ip:
        lignes.append(
            t(
                "LAN address changed to {ip}: l re-issues the certificate, restarts the proxies and ntfy and rewrites the base URL."
            ).format(ip=s.lan_ip)
        )
    lignes.extend(s.problems)
    return lignes


@dataclasses.dataclass
class Appareils:
    """Ce que les panneaux Téléphone, Tests et Émulateurs affichent, lu
    par read_devices à chaque tick : les appareils adb, ce que
    `state.json` retient du téléphone, les AVD [(avd, état, serial)], le
    problème de KVM, la présence de bench_setup, le lien ntfy et
    {serial: (version, problème)} de la WebView de chaque appareil prêt."""

    devices: list = dataclasses.field(default_factory=list)
    settings: dict = dataclasses.field(default_factory=dict)
    avds: list = dataclasses.field(default_factory=list)
    kvm: str | None = None
    bench_setup: bool = False
    setup_link: str | None = None
    webviews: dict = dataclasses.field(default_factory=dict)


def _sur(fonction, defaut):
    """`fonction()`, ou `defaut` quand elle lève : une sonde d'appareil
    qui échoue ne fait pas tomber la lecture des autres."""
    try:
        return fonction()
    except Exception:  # noqa: BLE001 - l'écran ne tombe jamais
        return defaut


def read_devices(bench):
    """L'Appareils de `bench` ; ne lève jamais."""
    a = Appareils(
        devices=_sur(bench.devices, []),
        settings=_sur(bench.phone_settings, {}),
        avds=_sur(bench.avds, []),
        kvm=_sur(bench.kvm_problem, None),
        bench_setup=_sur(bench.bench_setup_available, False),
        setup_link=_sur(bench.setup_link, None),
    )
    for appareil in a.devices:
        if appareil.pret:
            a.webviews[appareil.serial] = _sur(
                functools.partial(bench.webview, appareil.serial),
                (None, ph.WEBVIEW_UNKNOWN),
            )
    return a


def phone_serial(a):
    """Le numéro de série du téléphone que visent les touches du panneau
    Téléphone : l'adresse retenue quand elle est prête, sinon le premier
    appareil prêt qui n'est pas un émulateur ; None sans téléphone."""
    prets = [d for d in a.devices if d.pret and d.transport != "emulator"]
    adresse = a.settings.get("address")
    for d in prets:
        if d.serial == adresse:
            return d.serial
    return prets[0].serial if prets else None


def _nom_appareil(d, a):
    """Le nom que l'en-tête donne à l'appareil adb `d` : son modèle, celui
    que `state.json` retient quand `d` est l'adresse retenue, sinon son
    numéro de série."""
    if d.model:
        return d.model
    if d.serial == a.settings.get("address") and a.settings.get("model"):
        return a.settings["model"]
    return d.serial


def phone_segment(s, a=None, target=None):
    """(texte, style) du téléphone dans l'en-tête : l'appareil que
    servent les scénarios, lu dans la liste adb de l'Appareils `a` (None :
    aucun appareil lu). Les émulateurs n'y comptent pas, ils ont leur
    onglet.

    Le téléphone prêt `target` d'abord, sinon le seul téléphone prêt, en
    vert avec son transport (« (USB) », « (Wi-Fi hôte:port) »). Un même
    modèle prêt en USB et par Wi-Fi compte pour un téléphone, l'adresse
    retenue servant alors ; plusieurs modèles prêts sans cible téléphone
    donnent leur nombre, en jaune. Sans téléphone prêt, un téléphone
    qu'adb liste dans un autre état (unauthorized, offline) se montre en
    rouge avec son serial et cet état, l'adresse retenue d'abord ; puis le
    téléphone que retient `state.json` (ou `s.phone`), en jaune, « mémorisé,
    déconnecté » ; « aucun » en jaune sinon."""
    a = a or Appareils()
    adresse = a.settings.get("address")
    telephones = [d for d in a.devices if d.transport != "emulator"]
    prets = [d for d in telephones if d.pret]
    choisi = next((d for d in prets if d.serial == target), None)
    if choisi is None and prets:
        modeles = {d.model or d.serial for d in prets}
        if len(modeles) > 1:
            return t("Phone ● {n} phones").format(n=len(modeles)), "yellow"
        choisi = next((d for d in prets if d.serial == adresse), prets[0])
    if choisi is not None:
        nom = _nom_appareil(choisi, a)
        if choisi.transport == "usb":
            return t("Phone ● {model} (USB)").format(model=nom), "green"
        return (
            t("Phone ● {model} (Wi-Fi {address})").format(
                model=nom, address=choisi.serial
            ),
            "green",
        )
    if telephones:
        d = min(telephones, key=lambda d: d.serial != adresse)
        return (
            t("Phone ● {label} {state}").format(label=d.serial, state=d.state),
            "red",
        )
    retenu = a.settings.get("model") or adresse or s.phone
    if retenu:
        return (
            t("Phone ● {model} remembered, disconnected").format(model=retenu),
            "yellow",
        )
    return t("Phone ● none"), "yellow"


def targets(a):
    """[(libellé, serial)] des cibles des scénarios : les téléphones prêts,
    puis les émulateurs qui ont fini de démarrer."""
    cibles = [
        (f"{d.model or d.serial} ({d.transport}) {d.serial}", d.serial)
        for d in a.devices
        if d.pret and d.transport != "emulator"
    ]
    cibles += [
        (f"{avd} {serial}", serial)
        for avd, etat, serial in a.avds
        if etat == "ready" and serial
    ]
    return cibles


def _webview(a, serial):
    """Le texte de la WebView de `serial` et son style."""
    version, probleme = a.webviews.get(serial, (None, None))
    if probleme:
        return f"WebView {version or '?'}: {t(probleme)}", "red"
    if version:
        return f"WebView {version}", None
    return "", None


def phone_lines(s, a):
    """[(texte, style ou None)] du panneau Téléphone pour le BenchStatus
    `s` et l'Appareils `a` : le téléphone retenu, la reconnexion
    automatique, la variante installée, les appareils, la raison qui grise
    `a`, puis l'aide des touches."""
    lignes = []
    adresse = a.settings.get("address")
    if adresse:
        modele = a.settings.get("model") or ""
        etat = s.phone_state or ""
        lignes.append((f"{t('Phone'):16} {adresse} {modele} {etat}".rstrip(), None))
    else:
        lignes.append(
            (f"{t('Phone'):16} {t('none remembered: w (USB) or p (pair)')}", "yellow")
        )
    auto = t("on") if a.settings.get("auto_reconnect", True) else t("off")
    lignes.append((f"{t('Auto-reconnect'):16} {auto}", None))
    variante = a.settings.get("variant") or t("not installed by the bench")
    lignes.append((f"{t('Bench APK'):16} {variante}", None))
    lignes.append(("", None))
    if not a.devices:
        lignes.append((t("No device seen by adb."), "yellow"))
    for d in a.devices:
        texte, style = _webview(a, d.serial)
        ligne = f"  {d.serial:24} {d.transport:9} {d.state:12} {d.model:14} {texte}"
        lignes.append((ligne.rstrip(), style if d.pret else "dim"))
    lignes.append(("", None))
    if not a.bench_setup:
        lignes.append((t(BENCH_SETUP_MISSING), "yellow"))
    lignes.append(
        (
            t(
                "Keys: w USB to Wi-Fi · p pair · x disconnect · b build and install the bench APK · B install the normal build · a bench_setup · n push prerequisites · i install the CA"
            ),
            "dim",
        )
    )
    return lignes


#: Pourquoi `a` est grisé ; clé de todo_i18n.
BENCH_SETUP_MISSING = "bench_setup is not in the tests checkout yet"


def scenario_reasons(s, a):
    """{scénario: raison ou None} des scénarios de mobile_bench.SCENARIOS
    pour le BenchStatus `s` et l'Appareils `a` : chat_push porte une
    raison tant que ntfy ne tourne pas ou que le lien ntfy manque."""
    raisons = dict.fromkeys(mb.SCENARIOS)
    ntfy = s.server in ("running", "degraded") and "ntfy" not in s.degraded
    if not ntfy:
        raisons[ctl.CHAT_PUSH] = t("ntfy is not running")
    elif not a.setup_link:
        raisons[ctl.CHAT_PUSH] = t("no ntfy setup link yet: s starts the servers")
    return raisons


@dataclasses.dataclass
class Verification:
    """Une vérification de run.py telle que le tableau des résultats la
    montre : son scénario, son nom, `debut` et `fin` (time.monotonic, fin
    None tant qu'elle tourne), son statut (« ok », « fail » ou « skip »
    de CheckResult ; « stopped » ou « interrupted » quand le run a fini
    sans lui en donner, voir CHECK_ICONS ; None tant qu'elle tourne) et
    son détail."""

    scenario: str
    check: str
    debut: float
    statut: str | None = None
    fin: float | None = None
    detail: str = ""


def _premiere_ligne(texte):
    return texte.splitlines()[0] if texte else ""


def check_row(v, maintenant):
    """(icône, scénario, vérification, durée, détail) de la Verification
    `v` à l'instant `maintenant` : une vérification qui tourne montre son
    temps écoulé, une vérification close sa durée ; "" sans l'un ni
    l'autre. Le détail se limite à sa première ligne ; sans détail, une
    vérification close sans statut de run.py dit pourquoi (CHECK_LABELS)."""
    fin = v.fin if v.fin is not None else maintenant
    duree = duration(fin - v.debut) if fin is not None else ""
    detail = _premiere_ligne(v.detail)
    if not detail and v.statut in CHECK_LABELS:
        detail = t(CHECK_LABELS[v.statut])
    return (
        CHECK_ICONS.get(v.statut, "?"),
        v.scenario,
        v.check,
        duree,
        detail,
    )


def close_checks(tache, maintenant):
    """Clôt à `maintenant` les vérifications de `tache` que le run a
    laissées sans statut : « stopped » quand le banc a confirmé l'arrêt
    (`tache.arretee`), « interrupted » pour toute autre fin."""
    statut = "stopped" if tache.arretee else "interrupted"
    for v in tache.verifications:
        if v.statut is None:
            v.statut = statut
            v.fin = maintenant


def result_rows(outcome, verifications=()):
    """Les lignes (voir check_row) du tableau des résultats d'un RunOutcome.

    Le résumé de run.py donne les vérifications, leur statut et leur
    détail ; chacune reprend la durée de la Verification vivante du même
    scénario et du même nom, une seule fois, si bien que le résumé
    n'ajoute aucune ligne à celles du run. Une Verification que le résumé
    ne nomme pas (run interrompu) garde sa ligne. Une dernière ligne dit
    la signification d'un run arrêté à son échéance ou sorti sans
    résumé."""
    restantes = list(verifications)
    lignes = []
    for r in outcome.results:
        v = next(
            (v for v in restantes if (v.scenario, v.check) == (r.scenario, r.check)),
            None,
        )
        if v is not None:
            restantes.remove(v)
        duree = duration(v.fin - v.debut) if v is not None and v.fin is not None else ""
        detail = r.detail or (v.detail if v is not None else "")
        lignes.append(
            (
                CHECK_ICONS.get(r.status, "?"),
                r.scenario,
                r.check,
                duree,
                _premiere_ligne(detail),
            )
        )
    lignes += [check_row(v, None) for v in restantes]
    if outcome.meaning == ph.TIMEOUT or not outcome.results:
        sens = outcome.meaning
        if outcome.code is not None:
            sens += f", code {outcome.code}"
        icone = CHECK_ICONS["ok" if outcome.meaning == "ok" else "fail"]
        lignes.append((icone, "run.py", "—", "", sens))
    return lignes


def reachability_line(joignable):
    """Une ligne « port ✓/✗/? » par port de {port: joignable}."""
    marques = {True: "✓", False: "✗", None: "?"}
    return "  ".join(f"{port} {marques[v]}" for port, v in joignable.items())


@dataclasses.dataclass
class Tache:
    """L'action en cours, telle que la ligne de suivi la montre : `nom`
    (celui de _lancer), `libelle`, `debut` (time.monotonic), `genre`
    (« build », « run » ou ""), `annulable` par Échap. feed tient le reste
    à jour depuis les lignes du journal.

    `jeton` est propre à la tâche : Bench.cancellable l'ouvre, Bench.cancel
    l'exige. `annulee` dit qu'Échap a demandé l'annulation, `arretee` que
    le banc l'a confirmée ; `finie` se lève quand l'action rend la main,
    `annulation_close` quand l'écran a cessé de rappeler Bench.cancel."""

    nom: str
    libelle: str
    debut: float
    genre: str = ""
    annulable: bool = False
    annulee: bool = False
    arretee: bool = False
    jeton: object = dataclasses.field(default_factory=object)
    finie: threading.Event = dataclasses.field(default_factory=threading.Event)
    annulation_close: threading.Event = dataclasses.field(
        default_factory=threading.Event
    )
    derniere: str = ""
    phase: tuple | None = None
    gradle: str = ""
    scenario: str = ""
    verification: str = ""
    verifications: list = dataclasses.field(default_factory=list)
    ok: int = 0
    echecs: int = 0
    resume: bool = False


def job_label(nom):
    """Le libellé traduit de l'action `nom` ; `nom` lui-même hors de
    JOB_LABELS."""
    return t(JOB_LABELS[nom]) if nom in JOB_LABELS else nom


def _suivre_build(tache, ligne):
    etape = ph.build_step(ligne)
    if etape:
        tache.phase = etape
        tache.gradle = ""
        return
    trouve = _RE_TACHE_GRADLE.match(ligne)
    if trouve:
        tache.gradle = trouve.group("tache")


def _clore_verification(tache, statut, reste, maintenant):
    """Donne `statut` à la dernière Verification ouverte de `tache` que
    nomme `reste` (« vérification » ou « vérification — détail ») ; une
    ligne de statut sans vérification annoncée en ouvre une."""
    for v in reversed(tache.verifications):
        if v.statut is None and (reste == v.check or reste.startswith(v.check + " — ")):
            break
    else:
        v = Verification(tache.scenario, reste.split(" — ", 1)[0], maintenant)
        tache.verifications.append(v)
    v.statut = statut
    v.fin = maintenant
    v.detail = reste[len(v.check) + 3 :] if reste != v.check else ""


def _suivre_run(tache, ligne, maintenant):
    if _RE_RESUME.match(ligne):
        tache.resume = True
        return
    if tache.resume:
        return
    trouve = _RE_SCENARIO.match(ligne)
    if trouve:
        tache.scenario = trouve.group("scenario")
        tache.verification = ""
        return
    trouve = _RE_VERIFICATION.match(ligne)
    if trouve:
        tache.verification = trouve.group("verification").strip()
        tache.verifications.append(
            Verification(tache.scenario, tache.verification, maintenant)
        )
        return
    trouve = _RE_STATUT.match(ligne)
    if trouve:
        statut = mb.RUN_STATUSES.get(trouve.group("statut"))
        if statut is None:
            return
        if statut == "ok":
            tache.ok += 1
        elif statut == "fail":
            tache.echecs += 1
        _clore_verification(tache, statut, trouve.group("reste"), maintenant)


def feed(tache, source, ligne, maintenant=None):
    """Tient `tache` à jour pour la `ligne` du journal venue de `source`.

    Une ligne non vide d'une source de _SOURCES_TACHE devient la dernière
    ligne. Pour une compilation, les lignes « build » donnent l'étape de
    compile_and_run.sh et la tâche de Gradle ; pour un run,
    les lignes « run.py » donnent le scénario, la vérification en cours,
    une Verification par vérification annoncée, close à son statut à
    `maintenant` (time.monotonic par défaut), et le compte des OK et des
    échecs, jusqu'au résumé, qui ne recompte ni n'ajoute rien."""
    if source not in _SOURCES_TACHE:
        return
    propre = ligne.strip()
    if propre:
        tache.derniere = propre
    if tache.genre == "build" and source == "build":
        _suivre_build(tache, ligne)
    elif tache.genre == "run" and source == "run.py":
        maintenant = time.monotonic() if maintenant is None else maintenant
        _suivre_run(tache, ligne.rstrip(), maintenant)


def step_text(tache):
    """L'étape de `tache` en une phrase, "" quand elle n'en a pas."""
    if tache.genre == "build" and tache.phase:
        n, total = tache.phase
        texte = t("step {n}/{total}: {label}").format(
            n=n, total=total, label=t(BUILD_STEPS.get(n, "?"))
        )
        if tache.gradle:
            texte += f" {tache.gradle}"
        return texte
    if tache.genre == "run" and (tache.scenario or tache.ok or tache.echecs):
        morceaux = []
        if tache.scenario:
            courant = tache.scenario
            if tache.verification:
                courant += f" › {tache.verification}"
            morceaux.append(courant)
        morceaux.append(
            t("{ok} OK · {fail} FAIL").format(ok=tache.ok, fail=tache.echecs)
        )
        return " · ".join(morceaux)
    return ""


def duration(secondes):
    """« 42 s », « 3 min 05 s » ou « 1 h 02 min » pour `secondes`."""
    secondes = max(0, int(secondes))
    if secondes < 60:
        return f"{secondes} s"
    minutes, secondes = divmod(secondes, 60)
    if minutes < 60:
        return f"{minutes} min {secondes:02d} s"
    heures, minutes = divmod(minutes, 60)
    return f"{heures} h {minutes:02d} min"


def _tronquer(texte, largeur):
    if largeur > 0 and len(texte) > largeur:
        return texte[: max(0, largeur - 1)] + "…"
    return texte


def running_line(tache, maintenant, largeur, image=0):
    """La ligne de suivi de `tache` à l'instant `maintenant` (même horloge
    que `debut`) : l'image `image` de SPINNER, le libellé, le temps
    écoulé, l'étape, puis la dernière ligne, le tout coupé à `largeur`
    caractères (0 : sans coupe)."""
    morceaux = [
        f"{SPINNER[image % len(SPINNER)]} {tache.libelle} — "
        f"{duration(maintenant - tache.debut)}"
    ]
    if tache.annulee:
        morceaux.append(t("cancelling…"))
    else:
        etape = step_text(tache)
        if etape:
            morceaux.append(etape)
    if tache.derniere:
        morceaux.append(tache.derniere)
    return _tronquer(" · ".join(morceaux), largeur)


def end_line(tache, maintenant, raison=None, journal=None):
    """(texte, style) de la ligne de suivi une fois `tache` finie à
    `maintenant` : ⏹ quand le banc a confirmé l'avoir arrêtée, ❌ avec
    `raison` quand elle a échoué, sinon ✅ avec sa durée. Une annulation
    demandée mais pas confirmée ne change pas l'issue. `journal`, le
    journal d'un run, se nomme au bout de la ligne."""
    duree = duration(maintenant - tache.debut)
    if tache.arretee:
        texte, style = f"⏹ {tache.libelle} — {t('cancelled')} — {duree}", "yellow"
    elif raison:
        texte, style = (
            f"❌ {tache.libelle} — "
            + t("{message} (see the Log tab)").format(message=raison),
            "red",
        )
    else:
        texte, style = f"✅ {tache.libelle} — {duree}", "green"
    if journal:
        texte += " — " + t("log: {file}").format(file=Path(journal).name)
    return texte, style


def install_failure(issue):
    """La raison d'échec d'une issue de Bench.build_install, None pour
    « ok »."""
    if issue == "ok":
        return None
    if issue == "incompatible_signature":
        return t(ph.REFUSAL)
    return t("the build or the installation failed")


def run_failure(resultat):
    """La raison d'échec d'un run de scénarios, (serial, RunOutcome,
    joignabilité), None pour un run « ok »."""
    _serial, issue, _joignable = resultat
    if issue.meaning == "ok":
        return None
    return t("run.py: {meaning}").format(meaning=issue.meaning)


def fetch_failure(resultat):
    """La raison d'échec de Bench.fetch_module, None quand le fetch a
    réussi."""
    ok, _sortie = resultat
    return None if ok else t("git fetch failed")


def ouvrir(chemin):
    """Ouvre `chemin` dans l'application par défaut du bureau, détachée
    dans sa propre session ; rend faux sans programme d'ouverture."""
    programme = "open" if sys.platform == "darwin" else "xdg-open"
    if shutil.which(programme) is None:
        return False
    subprocess.Popen(
        [programme, str(chemin)],
        stdin=subprocess.DEVNULL,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        start_new_session=True,
    )
    return True


def _image_widget():
    """La classe Image de `textual-image` quand il s'importe, sinon None."""
    try:
        from textual_image.widget import Image
    except ImportError:
        return None
    return Image


def build_app(bench, *, tick_seconds=TICK_SECONDS, confirm_quit=True):
    """L'application Textual qui pilote `bench` (voir
    mobile_bench_control.Bench). `confirm_quit=False` quitte sans
    demander quoi faire des serveurs."""
    from rich.text import Text
    from textual.app import App
    from textual.binding import Binding
    from textual.containers import Horizontal, Vertical, VerticalScroll
    from textual.css.query import NoMatches
    from textual.screen import ModalScreen
    from textual.widgets import (
        Button,
        DataTable,
        Footer,
        Input,
        OptionList,
        RichLog,
        Select,
        SelectionList,
        Static,
        TabbedContent,
        TabPane,
    )
    from textual.widgets.selection_list import Selection

    class MessageScreen(ModalScreen):
        """Un texte à lire : la phrase de refus, les étapes de l'autorité.
        Entrée ou Échap ferme."""

        DEFAULT_CSS = """
        MessageScreen { align: center middle; }
        #message_box { width: 90; height: auto; max-height: 90%;
                       border: thick $accent; padding: 1 2;
                       background: $surface; }
        """
        BINDINGS = [
            Binding("escape", "close", t("Close")),
            Binding("enter", "close", t("Close"), show=False),
        ]

        def __init__(self, titre, lignes):
            super().__init__()
            self.titre = titre
            self.lignes = lignes

        def compose(self):
            texte = Text(self.titre + "\n\n", style="bold")
            for ligne in self.lignes:
                texte.append(ligne + "\n")
            texte.append("\n" + t("Enter or Escape closes."), style="dim")
            with VerticalScroll(id="message_box"):
                yield Static(texte, id="message_text")

        def action_close(self):
            self.dismiss(None)

    class ConfirmScreen(ModalScreen):
        """Montre des commandes avant de les lancer ; rend vrai pour
        « Run » (le bouton par défaut), faux sinon."""

        DEFAULT_CSS = """
        ConfirmScreen { align: center middle; }
        #confirm_box { width: 100; height: auto; border: thick $accent;
                       padding: 1 2; background: $surface; }
        #confirm_buttons { height: auto; margin-top: 1; }
        #confirm_buttons Button { margin-right: 2; }
        """
        BINDINGS = [Binding("escape", "cancel", t("Cancel"))]

        def __init__(self, titre, lignes):
            super().__init__()
            self.titre = titre
            self.lignes = lignes

        def compose(self):
            texte = Text(self.titre + "\n\n", style="bold")
            for ligne in self.lignes:
                texte.append(ligne + "\n")
            with Vertical(id="confirm_box"):
                yield Static(texte, id="confirm_text")
                with Horizontal(id="confirm_buttons"):
                    yield Button(t("Run"), id="run", variant="primary")
                    yield Button(t("Cancel"), id="cancel")

        def on_mount(self):
            self.query_one("#run", Button).focus()

        def on_button_pressed(self, event):
            self.dismiss(event.button.id == "run")

        def action_cancel(self):
            self.dismiss(False)

    class PairScreen(ModalScreen):
        """L'adresse et le code d'appairage ; rend (adresse, code), ou
        None. Une adresse vide laisse le banc la chercher par mDNS."""

        DEFAULT_CSS = """
        PairScreen { align: center middle; }
        #pair_box { width: 80; height: auto; border: thick $accent;
                    padding: 1 2; background: $surface; }
        #pair_buttons { height: auto; margin-top: 1; }
        #pair_buttons Button { margin-right: 2; }
        """
        BINDINGS = [Binding("escape", "cancel", t("Cancel"))]

        def compose(self):
            with Vertical(id="pair_box"):
                yield Static(
                    t(
                        "On the phone: Developer options › Wireless debugging › Pair device with pairing code."
                    )
                )
                yield Input(
                    placeholder=t("Pairing IP:port (empty: found over mDNS)"),
                    id="pair_address",
                )
                yield Input(placeholder=t("Pairing code"), id="pair_code")
                with Horizontal(id="pair_buttons"):
                    yield Button(t("Pair"), id="pair", variant="primary")
                    yield Button(t("Cancel"), id="cancel")

        def on_mount(self):
            self.query_one("#pair_address", Input).focus()

        def _rendre(self):
            self.dismiss(
                (
                    self.query_one("#pair_address", Input).value.strip(),
                    self.query_one("#pair_code", Input).value.strip(),
                )
            )

        def on_input_submitted(self, event):
            if event.input.id == "pair_address":
                self.query_one("#pair_code", Input).focus()
            else:
                self._rendre()

        def on_button_pressed(self, event):
            if event.button.id == "pair":
                self._rendre()
            else:
                self.dismiss(None)

        def action_cancel(self):
            self.dismiss(None)

    class ShotScreen(ModalScreen):
        """Une capture d'échec : l'image quand `textual-image` s'importe,
        et les textes visibles du `.xml` du même nom."""

        DEFAULT_CSS = """
        ShotScreen { align: center middle; }
        #shot_box { width: 90%; height: 90%; border: thick $accent;
                    padding: 1 2; background: $surface; }
        #shot_image { height: 1fr; }
        """
        BINDINGS = [Binding("escape", "close", t("Close"))]

        def __init__(self, chemin, image):
            super().__init__()
            self.chemin = Path(chemin)
            self.image = image

        def compose(self):
            textes = mb.xml_texts(self.chemin.with_suffix(".xml"))
            texte = Text(str(self.chemin) + "\n", style="bold")
            if textes:
                texte.append(t("Visible texts:") + " " + " · ".join(textes) + "\n")
            texte.append(t("Escape closes."), style="dim")
            with Vertical(id="shot_box"):
                yield Static(texte, id="shot_text")
                if self.image is not None:
                    yield self.image(str(self.chemin), id="shot_image")

        def action_close(self):
            self.dismiss(None)

    class QuitScreen(ModalScreen):
        """Rend « stop », « leave » ou None (annulé)."""

        DEFAULT_CSS = """
        QuitScreen { align: center middle; }
        #quit_box { width: 72; height: auto; border: thick $accent;
                    padding: 1 2; background: $surface; }
        #quit_buttons { height: auto; margin-top: 1; }
        #quit_buttons Button { margin-right: 2; }
        """
        BINDINGS = [Binding("escape", "cancel", t("Cancel"))]

        def compose(self):
            with Vertical(id="quit_box"):
                yield Static(t("Bench servers are running. Stop them before quitting?"))
                with Horizontal(id="quit_buttons"):
                    yield Button(t("Stop servers"), id="stop", variant="primary")
                    yield Button(t("Leave running"), id="leave")
                    yield Button(t("Cancel"), id="cancel")

        def on_mount(self):
            self.query_one("#stop", Button).focus()

        def on_button_pressed(self, event):
            self.dismiss({"stop": "stop", "leave": "leave"}.get(event.button.id))

        def action_cancel(self):
            self.dismiss(None)

    class JobQuitScreen(ModalScreen):
        """Quitter pendant une action : rend « after » (quitter à sa fin,
        le bouton par défaut), « cancel » (l'annuler puis quitter, offert
        seulement quand elle s'annule) ou None (rester)."""

        DEFAULT_CSS = """
        JobQuitScreen { align: center middle; }
        #job_quit_box { width: 80; height: auto; border: thick $accent;
                        padding: 1 2; background: $surface; }
        #job_quit_buttons { height: auto; margin-top: 1; }
        #job_quit_buttons Button { margin-right: 2; }
        """
        BINDINGS = [Binding("escape", "stay", t("Stay"))]

        def __init__(self, libelle, annulable):
            super().__init__()
            self.libelle = libelle
            self.annulable = annulable

        def compose(self):
            with Vertical(id="job_quit_box"):
                yield Static(
                    t("A task is still running: {label}.").format(label=self.libelle),
                    id="job_quit_text",
                )
                with Horizontal(id="job_quit_buttons"):
                    yield Button(t("Quit when it ends"), id="after", variant="primary")
                    if self.annulable:
                        yield Button(t("Cancel it and quit"), id="cancel")
                    yield Button(t("Stay"), id="stay")

        def on_mount(self):
            self.query_one("#after", Button).focus()

        def on_button_pressed(self, event):
            self.dismiss({"after": "after", "cancel": "cancel"}.get(event.button.id))

        def action_stay(self):
            self.dismiss(None)

    class UsersScreen(ModalScreen):
        """Les identifiants et mots de passe du banc ; « c » les copie."""

        DEFAULT_CSS = """
        UsersScreen { align: center middle; }
        #users_box { width: 72; height: auto; border: thick $accent;
                     padding: 1 2; background: $surface; }
        """
        BINDINGS = [
            Binding("escape", "close", t("Close")),
            Binding("c", "copy", t("Copy")),
        ]

        def __init__(self, users):
            super().__init__()
            self.users = users

        def compose(self):
            lignes = Text()
            for login, mot_de_passe in self.users.items():
                lignes.append(f"{login:14} {mot_de_passe or '—'}\n")
            lignes.append(t("c copies, Escape closes."), style="dim")
            with Vertical(id="users_box"):
                yield Static(lignes, id="users_text")

        def action_copy(self):
            self.app.copy_to_clipboard(
                "\n".join(f"{l} {m}" for l, m in self.users.items())
            )
            self.app.notify(t("Users and passwords copied."))

        def action_close(self):
            self.dismiss(None)

    class RunLogScreen(ModalScreen):
        """Le journal d'un run : son chemin, puis son contenu en texte
        brut, ses LOG_MAX dernières lignes ; « c » copie le chemin, Échap
        ferme."""

        DEFAULT_CSS = """
        RunLogScreen { align: center middle; }
        #run_log_box { width: 95%; height: 90%; border: thick $accent;
                       padding: 0 1; background: $surface; }
        #run_log_path { height: auto; }
        #run_log_view { height: 1fr; }
        """
        BINDINGS = [
            Binding("escape", "close", t("Close")),
            Binding("c", "copy", t("Copy path")),
        ]

        def __init__(self, chemin):
            super().__init__()
            self.chemin = Path(chemin)

        def compose(self):
            entete = Text(str(self.chemin) + "\n", style="bold")
            entete.append(t("c copies the path, Escape closes."), style="dim")
            with Vertical(id="run_log_box"):
                yield Static(entete, id="run_log_path")
                yield RichLog(
                    id="run_log_view",
                    markup=False,
                    highlight=False,
                    wrap=True,
                    max_lines=LOG_MAX,
                )

        def on_mount(self):
            vue = self.query_one("#run_log_view", RichLog)
            try:
                contenu = self.chemin.read_text(encoding="utf-8", errors="replace")
            except OSError as e:
                vue.write(Text(t("Cannot read the run log: {error}").format(error=e)))
                return
            for ligne in contenu.splitlines()[-LOG_MAX:]:
                vue.write(Text(ligne))

        def action_copy(self):
            self.app.copy_to_clipboard(str(self.chemin))
            self.app.notify(t("Run log path copied: {path}").format(path=self.chemin))

        def action_close(self):
            self.dismiss(None)

    class BenchApp(App):
        TITLE = t("ERPLibre mobile test bench")
        CSS = """
        #header { height: 1; padding: 0 1; background: $panel; }
        #job { height: 1; padding: 0 1; }
        #banner { height: auto; padding: 0 1; color: $warning; }
        /* Les onglets prennent la hauteur que laissent les lignes fixes et
           le pied ; chaque panneau défile seul, quand son contenu dépasse.
           TabbedContent, ContentSwitcher et TabPane sont en height: auto
           par défaut : un enfant 1fr s'y mesure alors sur tout l'écran,
           qui déborde de la hauteur des lignes fixes et défile. */
        #tabs, #tabs > ContentSwitcher { height: 1fr; }
        #tabs TabPane { height: 1fr; overflow-y: auto; }
        #server_info { padding: 0 1; }
        #log_bar { height: auto; }
        #log_source { width: 30; }
        #log_follow { width: auto; padding: 1 2; }
        /* RichLog montre sa barre même vide (overflow-y: scroll). */
        #log_view { height: 1fr; overflow-y: auto; }
        #phone_info, #emulators_info, #tests_info, #run_info { padding: 0 1; }
        #target_bar { height: auto; }
        #target_label { width: auto; padding: 1 1; }
        #target { width: 70; }
        /* Les listes se partagent la hauteur que laisse le reste de leur
           panneau et défilent seules : une liste en height: auto dans un
           panneau qui défile ajoute sa barre à celle du panneau. Les
           minimums gardent une option entre les bords d'une liste, un
           en-tête et trois lignes d'un tableau, et tiennent ensemble dans
           le panneau Tests en 80×24 après un run. Sous leur somme, le
           panneau défile, et Textual donne alors à chaque liste toute la
           hauteur libre. */
        #scenarios { height: 1fr; min-height: 3; }
        #results { height: 1fr; min-height: 4; }
        #shots { height: 1fr; min-height: 3; }
        #avds { height: 1fr; min-height: 4; }
        """
        BINDINGS = [
            Binding("1", "tab('server')", t("Server"), show=False),
            Binding("2", "tab('phone')", t("Phone"), show=False),
            Binding("3", "tab('tests')", t("Tests"), show=False),
            Binding("4", "tab('emulators')", t("Emulators"), show=False),
            Binding("5", "tab('log')", t("Log"), show=False),
            Binding("c", "create", t("Create")),
            Binding("r", "reset", t("Reset")),
            Binding("d", "drop", t("Drop")),
            Binding("D", "drop_all", t("Drop all")),
            Binding("s", "start_stop", t("Start/stop")),
            Binding("h", "scheme", t("Scheme")),
            Binding("k", "cert", t("Certificate")),
            Binding("m", "module", t("Fetch module")),
            Binding("u", "users", t("Users")),
            Binding("y", "confirm", show=False),
            Binding("l", "follow_lan", t("Follow LAN")),
            Binding("f", "follow", t("Follow")),
            Binding("o", "next_source", t("Next source")),
            Binding("w", "wifi", t("USB → Wi-Fi")),
            Binding("p", "pair", t("Pair")),
            Binding("x", "disconnect", t("Disconnect")),
            Binding("b", "build", t("Build APK")),
            Binding("B", "build_normal", t("Normal APK")),
            Binding("a", "bench_setup", "bench_setup"),
            Binding("n", "prerequisites", t("Push prerequisites")),
            Binding("i", "install_ca", t("Install CA")),
            Binding("enter", "run", t("Run"), priority=True),
            Binding("g", "open_run_log", t("Run log")),
            Binding("escape", "cancel_job", t("Cancel task")),
            Binding("e", "start_avd", t("Start emulator")),
            # Avant « quit » : sur l'onglet Émulateurs, q arrête
            # l'émulateur ; ailleurs check_action le refuse et q quitte.
            Binding("q", "stop_avd", t("Stop emulator")),
            Binding("q", "quit", t("Quit")),
        ]

        def __init__(self):
            super().__init__()
            self.bench = bench
            self.statut = None
            self.journal = collections.deque(maxlen=LOG_MAX)
            self.source = "all"
            self.suivre = True
            # L'action en cours (une Tache), et la ligne de suivi de la
            # dernière finie, (texte, style), gardée jusqu'à la suivante.
            self.tache = None
            self._fin_tache = None
            self._image = 0
            # Le journal du dernier run qui en a laissé un, les
            # vérifications du dernier run fini, et les lignes que montre
            # le tableau des résultats, que _remplir_resultats met à jour.
            self.dernier_journal = None
            self._verifications = []
            self._lignes_resultats = []
            self._colonnes_resultats = ()
            self._quitter_apres = False
            self.attente_drop_all = False
            self._lecture = False
            self._fil = None
            self.appareils = Appareils()
            self.cibles = []
            self.raisons = {}
            self.captures = []
            self._lignes_avds = None
            # Le serial sur lequel ouvrir les étapes de l'autorité si la
            # prochaine lecture de l'état la dit « not installed ».
            self._ca_apres = None

        @property
        def occupe(self):
            """Le nom de l'action en cours, ou None."""
            tache = self.tache
            return tache.nom if tache else None

        def compose(self):
            yield Static(Text(""), id="header")
            yield Static(Text(""), id="job")
            yield Static(Text(""), id="banner")
            with TabbedContent(initial="server", id="tabs"):
                with TabPane(f"1 {t('Server')}", id="server"):
                    with VerticalScroll():
                        yield Static(Text(""), id="server_info")
                with TabPane(f"2 {t('Phone')}", id="phone"):
                    with VerticalScroll():
                        yield Static(Text(""), id="phone_info")
                with TabPane(f"3 {t('Tests')}", id="tests"):
                    with Horizontal(id="target_bar"):
                        yield Static(t("Target"), id="target_label")
                        yield Select(
                            [],
                            allow_blank=True,
                            prompt=t("no target ready"),
                            id="target",
                        )
                    yield SelectionList(id="scenarios")
                    yield Static(Text(""), id="tests_info")
                    yield Static(Text(""), id="run_info")
                    yield DataTable(id="results", cursor_type="row")
                    yield OptionList(id="shots")
                with TabPane(f"4 {t('Emulators')}", id="emulators"):
                    yield Static(Text(""), id="emulators_info")
                    yield DataTable(id="avds", cursor_type="row")
                with TabPane(f"5 {t('Log')}", id="log"):
                    with Horizontal(id="log_bar"):
                        yield Select(
                            [(t("all"), "all")] + [(s, s) for s in ctl.LOG_SOURCES],
                            value="all",
                            allow_blank=False,
                            id="log_source",
                        )
                        yield Static(Text(""), id="log_follow")
                    yield RichLog(
                        id="log_view",
                        markup=False,
                        highlight=False,
                        wrap=True,
                        max_lines=LOG_MAX,
                    )
            yield Footer()

        def on_mount(self):
            self._fil = threading.get_ident()
            self.bench.log = self.receive_log
            self.query_one("#banner").display = False
            self._colonnes_resultats = self.query_one(
                "#results", DataTable
            ).add_columns(
                t("Status"), t("Scenario"), t("Check"), t("Duration"), t("Detail")
            )
            self.query_one("#avds", DataTable).add_columns(
                "AVD", t("State"), "Serial", "WebView"
            )
            self.query_one("#shots").display = False
            self._relire_dernier_journal()
            self._afficher_suivi()
            self._afficher_tache()
            self.refresh_status()
            self.set_interval(tick_seconds, self.refresh_status)
            self.set_interval(JOB_REFRESH_SECONDS, self._afficher_tache)

        # Fils de travail.

        def _depuis_fil(self, fonction, *args):
            """Lance `fonction(*args)` dans le fil de l'écran ; depuis un
            fil de travail, par call_from_thread. Une application arrêtée
            entre-temps (RuntimeError) ou dont les widgets sont déjà
            démontés (NoMatches) n'est pas une erreur : le fil finit sans
            rien afficher."""
            if threading.get_ident() == self._fil:
                fonction(*args)
                return
            with contextlib.suppress(RuntimeError, NoMatches):
                self.call_from_thread(fonction, *args)

        def refresh_status(self):
            """Relit l'état du banc dans un fil, sauf si une lecture est
            déjà en cours."""
            if self._lecture:
                return
            self._lecture = True
            self.run_worker(self._lire_etat, thread=True, group="status")

        def _lire_etat(self):
            try:
                with contextlib.suppress(Exception):
                    self.bench.poll_logs()
                if not self.occupe:
                    # Un pas de reconnexion pendant une action (w, une
                    # installation) se mêlerait à ses commandes adb.
                    with contextlib.suppress(Exception):
                        self.bench.reconnect_tick()
                try:
                    s = self.bench.status()
                except Exception as e:  # noqa: BLE001 - l'écran ne tombe jamais
                    s = mb.BenchStatus(server="error", problems=[f"status: {e}"])
                a = read_devices(self.bench)
            finally:
                self._lecture = False
            self._depuis_fil(self._afficher, s, a)

        def _afficher(self, s, a=None):
            if not self.is_running:
                return
            self.statut = s
            if a is not None:
                self.appareils = a
                self._afficher_appareils(s, a)
            if self._ca_apres and s.ca == "not installed":
                cible, self._ca_apres = self._ca_apres, None
                self._installer_ca(cible)
            self._afficher_entete()
            bandeau = banner_lines(s)
            widget = self.query_one("#banner", Static)
            widget.update(Text("\n".join(bandeau)))
            widget.display = bool(bandeau)
            info = Text()
            for texte, style in server_lines(s):
                info.append(texte + "\n", style=style)
            self.query_one("#server_info", Static).update(info)
            self.refresh_bindings()

        def _afficher_entete(self):
            """Récrit l'en-tête d'après le dernier état, les appareils lus
            et la cible choisie au panneau Tests ; rien avant le premier
            état."""
            if self.statut is None:
                return
            entete = Text()
            segments = header_segments(
                self.statut, self.appareils, self.target_serial()
            )
            for i, (texte, style) in enumerate(segments):
                if i:
                    entete.append("  |  ", style="dim")
                entete.append(texte, style=style)
            self.query_one("#header", Static).update(entete)

        def _afficher_appareils(self, s, a):
            """Remplit les panneaux Téléphone, Tests et Émulateurs."""
            info = Text()
            for texte, style in phone_lines(s, a):
                info.append(texte + "\n", style=style)
            self.query_one("#phone_info", Static).update(info)
            self._afficher_cibles(a)
            self._afficher_scenarios(s, a)
            self._afficher_tests_info()
            self._afficher_avds(a)

        def _afficher_cibles(self, a):
            cibles = targets(a)
            if cibles == self.cibles:
                return
            self.cibles = cibles
            selecteur = self.query_one("#target", Select)
            avant = selecteur.value
            selecteur.set_options(cibles)
            valeurs = [serial for _libelle, serial in cibles]
            if avant in valeurs:
                selecteur.value = avant
            elif valeurs:
                selecteur.value = valeurs[0]

        def _afficher_scenarios(self, s, a):
            """Reconstruit la liste des scénarios quand une raison change ;
            un scénario grisé perd sa coche."""
            raisons = scenario_reasons(s, a)
            if raisons == self.raisons:
                return
            self.raisons = raisons
            liste = self.query_one("#scenarios", SelectionList)
            coches = set(liste.selected)
            liste.clear_options()
            for nom in mb.SCENARIOS:
                raison = raisons[nom]
                libelle = f"{nom} — {raison}" if raison else nom
                liste.add_option(
                    Selection(
                        libelle,
                        nom,
                        nom in coches and not raison,
                        id=nom,
                        disabled=bool(raison),
                    )
                )

        def target_serial(self):
            """Le serial de la cible choisie au panneau Tests, ou None."""
            valeur = self.query_one("#target", Select).value
            return valeur if isinstance(valeur, str) else None

        def _afficher_tests_info(self):
            cible = self.target_serial()
            texte = Text()
            if cible is None:
                texte.append(
                    t("No target ready: connect the phone or start an emulator.")
                    + "\n",
                    style="yellow",
                )
            else:
                ligne, style = _webview(self.appareils, cible)
                texte.append(f"{cible}  {ligne}\n", style=style)
            if self.dernier_journal is not None:
                texte.append(
                    t("Last run log: {path} (g opens it)").format(
                        path=self.dernier_journal
                    )
                    + "\n"
                )
            texte.append(
                t("Space ticks a scenario, Enter runs the ticked ones on the target."),
                style="dim",
            )
            self.query_one("#tests_info", Static).update(texte)

        def _afficher_avds(self, a):
            info = Text()
            if a.kvm:
                info.append(t(a.kvm) + "\n", style="red")
            if not a.avds:
                info.append(
                    t("No ERPLibre_* emulator (AVD) found.") + "\n", style="yellow"
                )
            info.append(
                t(
                    "Keys: e start · q stop · b build and install · B install the normal build · a bench_setup · n push prerequisites · i install the CA"
                ),
                style="dim",
            )
            self.query_one("#emulators_info", Static).update(info)
            lignes = [
                (avd, etat, serial or "", _webview(a, serial)[0] if serial else "")
                for avd, etat, serial in a.avds
            ]
            if lignes == self._lignes_avds:
                return
            self._lignes_avds = lignes
            table = self.query_one("#avds", DataTable)
            curseur = table.cursor_row
            table.clear()
            for ligne in lignes:
                table.add_row(*ligne, key=ligne[0])
            if lignes:
                table.move_cursor(row=min(max(curseur, 0), len(lignes) - 1))

        def selected_avd(self):
            """(avd, état, serial) de la ligne choisie au panneau
            Émulateurs, ou None."""
            avds = self.appareils.avds
            ligne = self.query_one("#avds", DataTable).cursor_row
            if 0 <= ligne < len(avds):
                return avds[ligne]
            return None

        # Actions.

        def _refuser_si_occupe(self):
            """Vrai, avec un avis qui nomme l'action en cours, quand une
            action tourne : l'appelant n'en lance pas d'autre."""
            if self.tache is None:
                return False
            self.notify(
                t("A task is already running: {label}").format(
                    label=self.tache.libelle
                ),
                severity="warning",
            )
            return True

        def _lancer(
            self,
            nom,
            fonction,
            *args,
            apres=None,
            echec=None,
            genre="",
            annulable=False,
        ):
            """Lance `fonction(*args)` dans un fil, suivi par une Tache.

            `apres(résultat)` suit une réussite dans le fil de l'écran ;
            `echec(résultat)` rend la raison d'un résultat qui dit un
            échec sans lever, ou None. `genre` choisit la lecture des
            étapes (voir feed) et `annulable` permet Échap. Refusé, avec
            un avis, pendant qu'une autre action tourne."""
            self.attente_drop_all = False
            if self._refuser_si_occupe():
                return
            self.receive_log("bench", f"» {nom}")
            tache = Tache(
                nom,
                job_label(nom),
                time.monotonic(),
                genre=genre,
                annulable=annulable,
            )
            self.tache = tache
            if genre == "run":
                self._vider_resultats()
            self._afficher_tache()
            self.run_worker(
                functools.partial(self._executer, tache, fonction, args, apres, echec),
                thread=True,
                group="action",
            )

        def _executer(self, tache, fonction, args, apres, echec):
            """Lance l'action dans le fil de travail, dans le bloc
            Bench.cancellable de son jeton quand elle s'annule. Une
            annulation demandée attend la réponse de Bench.cancel (au plus
            CANCEL_WAIT_SECONDS) avant l'issue : c'est elle qui dit si
            quelque chose a été arrêté."""
            resultat, erreur = None, None
            bloc = (
                self.bench.cancellable(tache.jeton)
                if tache.annulable
                else contextlib.nullcontext()
            )
            try:
                with bloc:
                    resultat = fonction(*args)
            except mb.BenchError as e:
                erreur = str(e)
                if erreur == ctl.CANCELLED:
                    tache.arretee = True
            except Exception as e:  # noqa: BLE001 - l'écran ne tombe jamais
                erreur = f"{type(e).__name__}: {e}"
            finally:
                tache.finie.set()
            if tache.annulee:
                tache.annulation_close.wait(CANCEL_WAIT_SECONDS)
            if erreur is not None:
                apres = echec = None
            self._depuis_fil(self._terminer, tache, resultat, erreur, apres, echec)

        def _terminer(self, tache, resultat, erreur, apres, echec):
            """Clôt `tache` dans le fil de l'écran : la ligne de suivi
            garde son issue, un avis la dit, puis `apres(résultat)` suit
            une réussite. Une tâche que le banc a arrêtée n'appelle pas
            `apres` ; une annulation qu'il n'a pas confirmée laisse l'issue
            réelle, `apres` compris. `erreur` est le message d'une
            exception, qui passe au journal (voir _echec)."""
            self.tache = None
            maintenant = time.monotonic()
            suite = None
            journal = None
            if tache.genre == "run":
                journal = self._clore_run(tache, maintenant)
            if tache.annulee and not tache.arretee:
                self.receive_log(
                    "bench",
                    t(
                        "cancel: nothing was stopped, {label} ends on its outcome"
                    ).format(label=tache.libelle),
                )
            if tache.arretee:
                texte, style = end_line(tache, maintenant, journal=journal)
                self.notify(texte, severity="warning")
            elif erreur is not None:
                premiere = self._echec(tache, erreur)
                texte, style = end_line(
                    tache, maintenant, premiere or tache.libelle, journal
                )
            else:
                raison = echec(resultat) if echec else None
                texte, style = end_line(tache, maintenant, raison, journal)
                if raison:
                    self.receive_log("bench", f"{tache.nom}: {raison}")
                if apres is not None:
                    suite = functools.partial(apres, resultat)
                else:
                    self.notify(texte, severity="error" if raison else "information")
            self._fin_tache = (texte, style)
            self._afficher_tache()
            if suite is not None:
                suite()
            self.refresh_status()
            if self._quitter_apres:
                self._quitter_apres = False
                self._quitter()

        def _clore_run(self, tache, maintenant):
            """Clôt les vérifications d'un run fini, les montre au tableau
            et retient son journal ; rend le journal que le banc dit avoir
            écrit pour ce run, None sans."""
            close_checks(tache, maintenant)
            self._verifications = tache.verifications
            self._remplir_resultats(
                [check_row(v, maintenant) for v in tache.verifications]
            )
            journal = getattr(self.bench, "last_run_log", None)
            if journal is not None:
                self.dernier_journal = Path(journal)
            with contextlib.suppress(NoMatches):
                self._afficher_tests_info()
            return journal

        def _vider_resultats(self):
            """Vide le tableau des résultats, la ligne d'issue et les
            captures avant un run."""
            with contextlib.suppress(NoMatches):
                self._remplir_resultats([])
                self.query_one("#run_info", Static).update(Text(""))
                self.captures = []
                captures = self.query_one("#shots", OptionList)
                captures.clear_options()
                captures.display = False

        def _remplir_resultats(self, lignes):
            """Met le tableau des résultats à `lignes` : ajoute les lignes
            nouvelles et ne réécrit que les cellules qui changent, pour que
            le curseur et le défilement tiennent pendant un run ; moins de
            lignes qu'avant le reconstruit."""
            table = self.query_one("#results", DataTable)
            if len(lignes) < len(self._lignes_resultats):
                table.clear()
                self._lignes_resultats = []
            for i, ligne in enumerate(lignes):
                if i >= len(self._lignes_resultats):
                    table.add_row(*ligne, key=str(i))
                    continue
                avant = self._lignes_resultats[i]
                for colonne, ancienne, nouvelle in zip(
                    self._colonnes_resultats, avant, ligne
                ):
                    if ancienne != nouvelle:
                        table.update_cell(str(i), colonne, nouvelle)
            self._lignes_resultats = list(lignes)

        def _suivre_resultats(self):
            """Montre au tableau les vérifications du run en cours, le
            temps de celle qui tourne compris."""
            tache = self.tache
            if tache is None or tache.genre != "run":
                return
            maintenant = time.monotonic()
            with contextlib.suppress(NoMatches):
                self._remplir_resultats(
                    [check_row(v, maintenant) for v in tache.verifications]
                )

        def _afficher_tache(self):
            """Redessine la ligne de suivi : l'action en cours, sinon
            l'issue de la dernière, sinon « aucune action ». Pendant un
            run, le temps de la vérification en cours avance aussi au
            tableau des résultats."""
            if not self.is_running:
                return
            self._suivre_resultats()
            with contextlib.suppress(NoMatches):
                widget = self.query_one("#job", Static)
                tache = self.tache
                if tache is not None:
                    self._image += 1
                    # size est la zone de contenu, marges intérieures ôtées.
                    largeur = max(0, widget.size.width)
                    texte = Text(
                        running_line(tache, time.monotonic(), largeur, self._image),
                        style="bold",
                    )
                elif self._fin_tache is not None:
                    texte = Text(self._fin_tache[0], style=self._fin_tache[1])
                else:
                    texte = Text(t("No task running."), style="dim")
                texte.no_wrap = True
                texte.overflow = "ellipsis"
                widget.update(texte)

        def _echec(self, tache, message):
            """Verse `message`, l'échec de `tache`, au journal, l'annonce
            par un avis et rend sa première ligne."""
            # Un message qui est une clé de todo_i18n (REFUSAL, KVM…) se
            # traduit ; un autre revient tel quel.
            message = t(message)
            for ligne in message.splitlines() or [""]:
                self.receive_log("bench", f"{tache.nom}: {ligne}")
            premiere = message.splitlines()[0] if message else tache.libelle
            self.notify(
                t("{message} (see the Log tab)").format(message=premiere),
                title=f"❌ {tache.libelle}",
                severity="error",
                timeout=10,
            )
            if message.startswith("Odoo "):
                self.query_one("#log_source", Select).value = "odoo"
                self.action_tab("log")
            return premiere

        def check_action(self, action, parameters):
            onglet = ""
            with contextlib.suppress(Exception):
                onglet = self.query_one("#tabs", TabbedContent).active
            if action in _ACTIONS_SERVEUR:
                return onglet == "server"
            if action in _ACTIONS_JOURNAL:
                return onglet == "log"
            if action in _ACTIONS_TELEPHONE:
                return onglet == "phone"
            if action in _ACTIONS_CIBLE:
                if onglet not in ("phone", "emulators"):
                    return False
                if action == "bench_setup" and not self.appareils.bench_setup:
                    return None
                return True
            if action == "start_avd":
                if onglet != "emulators":
                    return False
                return None if self.appareils.kvm else True
            if action == "stop_avd":
                return onglet == "emulators"
            if action == "run":
                # Entrée garde son sens dans la liste des captures et dans
                # le sélecteur de cible, fermé (ouvrir) comme déplié
                # (choisir) : sinon le run part sur la cible d'avant.
                f = self.focused
                return (
                    onglet == "tests"
                    and self.screen is self.screen_stack[0]
                    and not (
                        f is not None
                        and (
                            f.id == "shots"
                            or f.id == "target"
                            or any(n.id == "target" for n in f.ancestors)
                        )
                    )
                )
            if action == "follow_lan":
                return bool(self.statut and self.statut.lan_changed)
            if action == "confirm":
                return self.attente_drop_all
            if action == "cancel_job":
                return self.tache is not None
            if action == "open_run_log":
                if onglet != "tests":
                    return False
                return True if self.dernier_journal is not None else None
            return True

        def on_tabbed_content_tab_activated(self, _event):
            if self.query_one("#tabs", TabbedContent).active == "tests":
                self._relire_dernier_journal()
            self.refresh_bindings()

        def _relire_dernier_journal(self):
            """Prend pour dernier journal le plus récent de runs/
            (Bench.newest_run_log), si bien que g l'ouvre dès le
            lancement de l'écran. Pendant un run, le journal reste celui
            d'avant : _clore_run nomme le sien à sa fin. Un banc qui lève
            laisse le journal connu."""
            tache = self.tache
            if tache is not None and tache.genre == "run":
                return
            try:
                journal = self.bench.newest_run_log()
            except Exception:  # noqa: BLE001 - l'écran ne tombe jamais
                return
            self.dernier_journal = Path(journal) if journal is not None else None
            with contextlib.suppress(NoMatches):
                self._afficher_tests_info()
            self.refresh_bindings()

        def action_tab(self, onglet):
            self.query_one("#tabs", TabbedContent).active = onglet
            self.refresh_bindings()

        def action_create(self):
            self._lancer("create", self.bench.create)

        def action_reset(self):
            self._lancer("reset", self.bench.reset)

        def action_drop(self):
            self._lancer("drop", self.bench.drop)

        def action_drop_all(self):
            if self._refuser_si_occupe():
                return
            self.attente_drop_all = True
            self.refresh_bindings()
            self.notify(
                t(
                    "Press y to drop {db} AND the template {template}; any other action cancels."
                ).format(db=mb.DB, template=mb.TEMPLATE),
                severity="warning",
                timeout=DROP_ALL_SECONDS,
            )
            self.set_timer(DROP_ALL_SECONDS, self._annuler_drop_all)

        def _annuler_drop_all(self):
            self.attente_drop_all = False
            self.refresh_bindings()

        def action_confirm(self):
            if self.attente_drop_all:
                self._lancer("drop all", functools.partial(self.bench.drop, all_=True))

        def action_start_stop(self):
            if self.statut and self.statut.server in _EN_MARCHE:
                self._lancer("stop", self.bench.stop_all)
            else:
                self._lancer("start", self.bench.start_all)

        def action_scheme(self):
            actuel = self.statut.scheme if self.statut else mb.DEFAULT_SCHEME
            autre = "http" if actuel == "https" else "https"
            self._lancer("scheme", self.bench.set_scheme, autre)

        def action_cert(self):
            self._lancer("certificate", self.bench.reissue_cert)

        def action_module(self):
            self._lancer(
                "fetch module",
                self.bench.fetch_module,
                apres=self._apres_fetch,
                echec=fetch_failure,
            )

        def _apres_fetch(self, resultat):
            ok, _sortie = resultat
            if ok:
                self.notify(t("Module source fetched."))
            else:
                self.notify(
                    t(
                        "Fetch failed: the last exported commit stays in use (see the Log tab)."
                    ),
                    severity="error",
                )

        def action_users(self):
            self._lancer(
                "users",
                self.bench.users,
                apres=lambda users: self.push_screen(UsersScreen(users)),
            )

        def action_follow_lan(self):
            if self.statut and self.statut.lan_changed:
                self._lancer("follow LAN", self.bench.follow_lan_change)

        # Le téléphone et les émulateurs.

        def _cible(self):
            """Le serial que visent b, a, n et i : le téléphone au panneau
            Téléphone, l'émulateur choisi et démarré au panneau Émulateurs.
            None, avec un avis, quand il n'y en a pas ou qu'une action
            tourne."""
            if self._refuser_si_occupe():
                return None
            onglet = self.query_one("#tabs", TabbedContent).active
            if onglet == "emulators":
                choix = self.selected_avd()
                if choix and choix[1] == "ready" and choix[2]:
                    return choix[2]
                self.notify(t("Select a started emulator first."), severity="warning")
                return None
            serial = phone_serial(self.appareils)
            if serial is None:
                self.notify(
                    t("No phone ready: w (USB) or p (pair) connects it."),
                    severity="warning",
                )
            return serial

        def _connecte(self, hote_port):
            self.notify(t("Connected over Wi-Fi: {address}").format(address=hote_port))

        def action_wifi(self):
            self._lancer("wifi", self.bench.wifi_auto, apres=self._connecte)

        def action_pair(self):
            if self._refuser_si_occupe():
                return

            def appairer(reponse):
                if reponse:
                    self._lancer(
                        "pair", self.bench.pair, *reponse, apres=self._connecte
                    )

            self.push_screen(PairScreen(), appairer)

        def action_disconnect(self):
            self._lancer("disconnect", self.bench.disconnect)

        def action_build(self):
            serial = self._cible()
            if serial:
                self._lancer(
                    "build",
                    self.bench.build_install,
                    serial,
                    apres=self._apres_installation,
                    echec=install_failure,
                    genre="build",
                    annulable=True,
                )

        def action_build_normal(self):
            """Compile et installe le build normal, sans les drapeaux du
            banc (autorités de l'utilisateur, HTTP en clair) : le retour
            de l'appareil à l'APK ordinaire, par le même `install -r`."""
            serial = self._cible()
            if serial:
                self._lancer(
                    "build_normal",
                    functools.partial(self.bench.build_install, bench=False),
                    serial,
                    apres=functools.partial(self._apres_installation, bench=False),
                    echec=install_failure,
                    genre="build",
                    annulable=True,
                )

        def _apres_installation(self, issue, bench=True):
            if issue == "ok":
                self.notify(
                    t("Bench APK installed.") if bench else t("Normal APK installed.")
                )
            elif issue == "incompatible_signature":
                self.push_screen(
                    MessageScreen(t("Installation refused"), [t(ph.REFUSAL)])
                )
            else:
                self.notify(
                    t("The build or the installation failed (see the Log tab)."),
                    severity="error",
                )

        def action_bench_setup(self):
            serial = self._cible()
            if not serial:
                return

            def tache():
                issue = self.bench.run_bench_setup(serial)
                return serial, issue, self._joignabilite(issue, serial)

            self._lancer(
                "bench_setup",
                tache,
                apres=self._apres_setup,
                echec=run_failure,
                genre="run",
                annulable=True,
            )

        def _joignabilite(self, issue, serial):
            """{port: joignable} vu de `serial` après un run qui a échoué,
            None après une réussite ou quand la sonde lève."""
            if issue.meaning == "ok":
                return None
            return _sur(functools.partial(self.bench.reachability, serial), None)

        def _apres_setup(self, resultat):
            serial, issue, joignable = resultat
            self._montrer_issue(issue, joignable)
            if issue.meaning == "ok":
                self._ca_apres = None
                self.notify(t("bench_setup passed."))
            else:
                # La lecture d'état qui suit dit si l'autorité manque ; elle
                # ouvre alors ses étapes (voir _afficher).
                self._ca_apres = serial
                self.notify(
                    t("bench_setup: {meaning} (see the Tests tab)").format(
                        meaning=issue.meaning
                    ),
                    severity="error",
                )

        def action_prerequisites(self):
            serial = self._cible()
            if not serial:
                return

            def montrer(commandes):
                lignes = [" ".join(c) for c in commandes]

                def choix(oui):
                    if oui:
                        self._lancer(
                            "prerequisites",
                            self.bench.apply_prerequisites,
                            serial,
                            apres=lambda _r: self.notify(
                                t("Push prerequisites applied.")
                            ),
                        )

                self.push_screen(
                    ConfirmScreen(t("These commands will run:"), lignes), choix
                )

            self._lancer(
                "list prerequisites",
                self.bench.push_prerequisites,
                serial,
                apres=montrer,
            )

        def action_install_ca(self):
            serial = self._cible()
            if serial:
                self._installer_ca(serial)

        def _installer_ca(self, serial):
            self._lancer(
                "install CA",
                self.bench.install_ca,
                serial,
                apres=lambda etapes: self.push_screen(
                    MessageScreen(
                        t("Install the bench CA on the device"),
                        [f"{i}. {t(e)}" for i, e in enumerate(etapes, 1)],
                    )
                ),
            )

        def action_start_avd(self):
            if self._refuser_si_occupe():
                return
            choix = self.selected_avd()
            if not choix:
                self.notify(t("No emulator selected."), severity="warning")
                return
            avd, etat, _serial = choix
            if etat != "stopped":
                self.notify(t("{avd} is already {state}.").format(avd=avd, state=etat))
                return
            self._lancer("start emulator", self.bench.start_avd, avd)

        def action_stop_avd(self):
            if self._refuser_si_occupe():
                return
            choix = self.selected_avd()
            if not choix or not choix[2]:
                self.notify(t("No running emulator selected."), severity="warning")
                return
            self._lancer("stop emulator", self.bench.stop_emulator, choix[2])

        # Les scénarios.

        def action_run(self):
            if self._refuser_si_occupe():
                return
            serial = self.target_serial()
            if serial is None:
                self.notify(t("No target ready."), severity="warning")
                return
            _version, probleme = self.appareils.webviews.get(
                serial, (None, ph.WEBVIEW_UNKNOWN)
            )
            if probleme:
                self.notify(t(probleme), severity="error")
                return
            choix = list(self.query_one("#scenarios", SelectionList).selected)
            if not choix:
                self.notify(
                    t("Tick at least one scenario (Space)."), severity="warning"
                )
                return

            def tache():
                issue = self.bench.run(choix, serial)
                return serial, issue, self._joignabilite(issue, serial)

            self._lancer(
                "run",
                tache,
                apres=self._apres_run,
                echec=run_failure,
                genre="run",
                annulable=True,
            )

        # L'annulation.

        def action_cancel_job(self):
            """Échap : annule l'action en cours quand elle s'annule (la
            compilation, un run de scénarios), sinon dit qu'elle va à son
            terme."""
            tache = self.tache
            if tache is None:
                return
            if not tache.annulable:
                self.notify(
                    t("{label} cannot be cancelled: it runs to its end.").format(
                        label=tache.libelle
                    ),
                    severity="warning",
                )
                return
            if tache.annulee:
                return
            tache.annulee = True
            self.receive_log("bench", f"⏹ {tache.nom}")
            self._afficher_tache()
            self.run_worker(
                functools.partial(self._annuler, tache), thread=True, group="cancel"
            )

        def _annuler(self, tache):
            """Rappelle Bench.cancel(jeton de `tache`) jusqu'à ce qu'il
            arrête un processus, ce qui marque `tache` arrêtée, ou que
            `tache` rende la main : une action qui prépare encore son
            lancement n'a pas de processus à arrêter, et le banc garde
            l'annulation pour ce lancement. Le jeton ne vaut que dans le
            bloc de `tache` : un rappel qui arrive après lui n'arrête rien.
            Un banc qui lève se journalise."""
            try:
                while not tache.finie.is_set():
                    try:
                        if self.bench.cancel(tache.jeton):
                            tache.arretee = True
                            return
                    except Exception as e:  # noqa: BLE001 - l'écran ne tombe jamais
                        self.receive_log("bench", f"cancel: {type(e).__name__}: {e}")
                        return
                    tache.finie.wait(CANCEL_RETRY_SECONDS)
            finally:
                tache.annulation_close.set()

        def _apres_run(self, resultat):
            _serial, issue, joignable = resultat
            self._montrer_issue(issue, joignable)
            self.notify(
                t("run.py: {meaning}").format(meaning=issue.meaning),
                severity="information" if issue.meaning == "ok" else "error",
            )

        def action_open_run_log(self):
            """g : ouvre le journal du dernier run."""
            if self.dernier_journal is not None:
                self.push_screen(RunLogScreen(self.dernier_journal))

        def _montrer_issue(self, issue, joignable=None):
            """Remplit le tableau des résultats, la ligne d'issue et la
            liste des captures d'un RunOutcome. Le tableau garde les lignes
            du run (voir result_rows) : le résumé n'en ajoute pas."""
            self._remplir_resultats(result_rows(issue, self._verifications))
            info = Text(
                t("run.py: {meaning}").format(meaning=issue.meaning)
                + (f" (code {issue.code})" if issue.code is not None else "")
                + "\n",
                style="green" if issue.meaning == "ok" else "red",
            )
            if joignable:
                info.append(
                    t("Reachable from the device:")
                    + " "
                    + reachability_line(joignable)
                    + "\n",
                    style="yellow" if not all(joignable.values()) else None,
                )
            self.query_one("#run_info", Static).update(info)
            self.captures = list(issue.screenshots)
            captures = self.query_one("#shots", OptionList)
            captures.clear_options()
            captures.add_options([str(c) for c in self.captures])
            captures.display = bool(self.captures)

        def on_option_list_option_selected(self, event):
            if event.option_list.id != "shots":
                return
            chemin = self.captures[event.option_index]
            image = _image_widget()
            if image is None and not ouvrir(chemin):
                self.notify(
                    t("No xdg-open to show the screenshot."), severity="warning"
                )
            self.push_screen(ShotScreen(chemin, image))

        # Le journal.

        def receive_log(self, source, ligne):
            """Ajoute `ligne` au journal sous `source`, depuis n'importe
            quel fil."""
            self._depuis_fil(self._ajouter, source, str(ligne))

        def _ajouter(self, source, ligne):
            if self.tache is not None:
                feed(self.tache, source, ligne)
                if source == "run.py":
                    self._suivre_resultats()
            self.journal.append((source, ligne))
            if self.source in ("all", source):
                self._ecrire(source, ligne)

        def _ecrire(self, source, ligne):
            texte = Text(f"{source:11} ", style="dim")
            texte.append(ligne)
            self.query_one("#log_view", RichLog).write(texte)

        def on_select_changed(self, event):
            if event.select.id == "target":
                # L'en-tête nomme le téléphone de la cible choisie.
                self._afficher_entete()
                return
            if event.select.id != "log_source":
                return
            self.source = event.value
            vue = self.query_one("#log_view", RichLog)
            vue.clear()
            for source, ligne in self.journal:
                if self.source in ("all", source):
                    self._ecrire(source, ligne)

        def action_next_source(self):
            sources = ("all",) + ctl.LOG_SOURCES
            suivante = sources[(sources.index(self.source) + 1) % len(sources)]
            self.query_one("#log_source", Select).value = suivante

        def _afficher_suivi(self):
            etat = t("follow: on") if self.suivre else t("follow: off")
            self.query_one("#log_follow", Static).update(Text(f"f  {etat}"))

        def action_follow(self):
            self.suivre = not self.suivre
            vue = self.query_one("#log_view", RichLog)
            vue.auto_scroll = self.suivre
            if self.suivre:
                vue.scroll_end(animate=False)
            self._afficher_suivi()

        # Quitter.

        async def action_quit(self):
            """Quitte. Pendant une action, demande d'abord : quitter à sa
            fin, l'annuler puis quitter quand elle s'annule, ou rester.
            L'écran ne se ferme jamais sous une action qui tourne : son fil
            de travail retiendrait le processus jusqu'à sa fin, et un
            Ctrl+C l'interromprait à mi-chemin, un gabarit à moitié
            construit par exemple."""
            tache = self.tache
            if tache is None:
                self._quitter()
                return

            def choix(reponse):
                if reponse is None:
                    return
                if self.tache is not tache:
                    # Finie pendant la question : rien n'attend plus.
                    self._quitter()
                    return
                self._quitter_apres = True
                if reponse == "cancel":
                    self.action_cancel_job()
                else:
                    self.notify(
                        t("The bench quits once {label} ends.").format(
                            label=tache.libelle
                        )
                    )

            self.push_screen(JobQuitScreen(tache.libelle, tache.annulable), choix)

        def _quitter(self):
            """Ferme l'écran ; avec des serveurs en marche, demande d'abord
            s'il faut les arrêter."""
            if not confirm_quit or not (
                self.statut and self.statut.server in _EN_MARCHE
            ):
                self.exit()
                return

            def choix(reponse):
                if reponse == "stop":
                    self._lancer(
                        "stop", self.bench.stop_all, apres=lambda _r: self.exit()
                    )
                elif reponse == "leave":
                    self.exit()

            self.push_screen(QuitScreen(), choix)

    return BenchApp()


def run_tui(root=None):
    """Ouvre l'écran sur le banc de `root` (la racine du dépôt par
    défaut) ; rend 1 sans Textual, 0 sinon."""
    from script.todo import textual_setup

    if not textual_setup.ensure():
        return 1
    bench = ctl.Bench(Path(root or RACINE))
    build_app(bench).run()
    return 0


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    parser.parse_args(argv)
    return run_tui()


if __name__ == "__main__":
    sys.exit(main())
