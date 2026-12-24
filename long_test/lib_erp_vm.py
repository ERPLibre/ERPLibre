#!/usr/bin/env python3
# © 2026 TechnoLibre (http://www.technolibre.ca)
# License AGPL-3.0 or later (http://www.gnu.org/licenses/agpl)
"""Le tronc commun des tests longs qui installent un ERP en VM.

install_tryton.py et install_erpnext.py créent des VM par le chemin du
menu, les jugent depuis l'hôte, puis les défont. Ce module tient ce qui ne
dépend pas de l'ERP : la spec à la forme de la CLI, la ligne de création et
la commande d'installation du menu, le nom d'une VM, la disposition des VM
sur l'hôte, le refus des systèmes sans VM, les prérequis d'une course
réelle, le défaire et la course entière (mener). Chaque test lui passe ce
qui le distingue : son gabarit de VM (Gabarit), ses cibles, son
descripteur d'ERP, ses classes de course et de VM (Banc).

Les fonctions reçoivent ce qu'elles jugent au lieu de le lire dans un
module : un test qui remplace port_libre ou autre_descente dans le module
de l'ERP le voit, son enveloppe les passant au moment de l'appel.

Il n'est pas lancé seul : il vit dans long_test/ à côté des tests qu'il
sert, qui l'importent par son nom.
"""

import argparse
import contextlib
import io
import os
import re
import shlex
import shutil
import socket
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from typing import Callable, NamedTuple

RACINE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, RACINE)
sys.path.insert(0, os.path.join(RACINE, "long_test"))

from descente import (  # noqa: E402
    Famille,
    autre_descente,
    capacite_hote,
    cle_publique,
    detruire,
    detruire_etage1,
    dire,
    retirer_alias,
)
from qemu_web_access import (  # noqa: E402
    branche_par_defaut,
    rafraichir_sudo,
    todo_menu,
    utilisateur_vm,
)


class Gabarit(NamedTuple):
    """La VM d'une course et ce qu'elle demande à l'hôte : vCPU, RAM en Mo
    et disque virtuel de chaque VM ; disque_ecrit_go, ce qu'une
    installation écrit, à comparer à l'espace libre de l'hôte (un qcow2 ne
    prend que ce qu'on y écrit) ; les marges de RAM et de disque que l'hôte
    garde pour lui."""

    vcpus: int
    memoire_mo: int
    disque: str
    disque_ecrit_go: int
    marge_ram_mo: int = 1024
    marge_disque_go: int = 8


def _rien(*_args):
    """Aucune ligne de plus au bilan d'une VM."""
    return None


class Banc(NamedTuple):
    """Ce qu'un test long d'ERP passe à mener.

    `outil` nomme le test (son script sans « .py », la clé « outil » de ses
    rapports), `nom_base` le préfixe de ses VM et de ses dossiers,
    `description` la ligne d'aide de son parseur. `cibles` sont ses VM,
    des NamedTuple à « cle » et « mode », `production` la case Production
    de chaque mode. `course` et `vm` sont ses classes de rapport et de VM ;
    `app()` rend son descripteur d'ERP. `commandes(cibles)` dit si le
    registre offre la commande de chaque cible, `absent` la phrase qui le
    nie. `annoncer(course, cibles, journal, disposition)` écrit le plan,
    `refus(journal, branche)` rend le verdict des systèmes refusés,
    `prerequis(journal, tunnel)` les manques d'une course réelle.
    `bilan_vm(etat, journal)` ajoute ses lignes au bilan d'une VM."""

    outil: str
    nom_base: str
    description: str
    cibles: tuple
    production: dict
    course: type
    vm: type
    app: Callable
    commandes: Callable
    absent: str
    gabarit: Gabarit
    annoncer: Callable
    refus: Callable
    prerequis: Callable
    bilan_vm: Callable = _rien


# ── La spec et les commandes du menu ──────────────────────────────────────


def _erp():
    from script.todo import qemu_erp

    return qemu_erp


def spec_de(gabarit, vms_def, install, cle_pub=""):
    """La spec d'un déploiement des VM `vms_def` [(nom, distro, version,
    arch)] au `gabarit`, à la forme de _qemu_collect_options_cli : aucune
    VM existante, pas de bureau, compte par défaut, suivi décoché."""
    todo_cls = type(todo_menu())
    vms = [
        todo_cls._qemu_make_vm(
            distro,
            version,
            arch,
            gabarit.memoire_mo,
            gabarit.disque,
            gabarit.vcpus,
            nom,
        )
        for nom, distro, version, arch in vms_def
    ]
    return {
        "res_label": "",
        "vms": vms,
        "existing": [],
        "ssh_key": cle_pub,
        "timezone": None,
        "locale": None,
        "desktop": "",
        "vm_tools": (),
        "python_provider": "",
        "app_store": "deb",
        "install": install,
        "monitor": False,
        "gpu3d": False,
        "usb_hostdev": [],
        "spice_usbredir": False,
        "cache_bypass": False,
        "ai_agent": "",
        "git_name": "",
        "git_email": "",
        "add_ssh_config": True,
        "parallelism": len(vms) or 1,
        "user": utilisateur_vm(),
        "login_default": True,
        "keep_login_in_vm": False,
    }


def argv_creation(todo, spec, dry_run=False):
    """La ligne deploy_qemu.py de la première VM de `spec`, celle du menu :
    « sudo -n » en tête hors essai à blanc, « --dry-run » en fin sinon."""
    return todo._qemu_deploy_parts_for(
        spec["vms"][0], spec, dry_run=dry_run, sudo_n=not dry_run
    )


def commande_installation(todo, spec):
    """La commande distante de la première VM de `spec`, composée comme
    _qemu_install_erplibre_monitored la compose pour une entrée du suivi :
    sans bureau ni outil, accès web de la VM ou, à défaut, du bloc."""
    erp = _erp()
    install = spec["install"]
    vm = spec["vms"][0]
    acces = erp.vm_access_map([vm], install).get(vm["name"], install)
    return todo._qemu_erplibre_remote_cmd(
        install["branch"],
        install["cmd"],
        install["prod"],
        "",
        spec["python_provider"],
        spec["app_store"],
        todo._qemu_tools_for((), vm["arch"], "", vm["distro"]),
        spec["ai_agent"],
        distro=vm["distro"],
        keep_login=False,
        web_access=acces,
    )


# ── Règles pures ───────────────────────────────────────────────────────────


def nom_vm(nom_base, cle, horodatage):
    """Le domaine libvirt d'une cible : `nom_base`, la cible `cle`,
    l'horodatage de la course. Réduit à [a-z0-9-] : il sert aussi de nom
    d'hôte et d'alias ssh."""
    brut = f"{nom_base}-{cle}-{horodatage}".lower()
    return re.sub(r"[^a-z0-9-]+", "-", brut)


def disposition(gabarit, coeurs, ram_mo, disque_go, n, memoire=None):
    """« parallele », « sequentiel » ou "" pour `n` VM du `gabarit` sur un
    hôte de `coeurs`, `ram_mo` disponibles et `disque_go` libres ;
    `memoire` remplace la RAM du gabarit.

    En parallèle quand les `n` VM tiennent ensemble en RAM et en disque,
    et que leurs vCPU ne dépassent pas les cœurs. En série quand une seule
    tient ; "" quand aucune."""
    memoire = memoire or gabarit.memoire_mo
    ecrit, marge_ram = gabarit.disque_ecrit_go, gabarit.marge_ram_mo
    marge_disque = gabarit.marge_disque_go
    if ram_mo < memoire + marge_ram or disque_go < ecrit + marge_disque:
        return ""
    if (
        n > 1
        and ram_mo >= n * memoire + marge_ram
        and disque_go >= n * ecrit + marge_disque
        and coeurs >= n * gabarit.vcpus
    ):
        return "parallele"
    return "sequentiel"


def port_libre(port):
    """Vrai si 127.0.0.1:`port` peut être écouté. SO_REUSEADDR comme ssh :
    seul un auditeur vivant rend le port pris."""
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        try:
            s.bind(("127.0.0.1", port))
        except OSError:
            return False
    return True


def chemins_de_course(nom_base):
    """(journal, dossier) d'une course de `nom_base` : le dossier porte le
    nom du journal sans extension et reçoit un « .log » par VM."""
    base = os.path.expanduser(
        f"~/.erplibre/longtest/{nom_base}-{time.strftime('%Y%m%d-%H%M%S')}"
    )
    os.makedirs(os.path.dirname(base), exist_ok=True)
    return base + ".log", base


def refus_systemes(journal, systemes, app, spec_pour, nom_pour):
    """{« refus-<distro>-<version>-<arch> »: bool} : chaque système de
    `systemes` [(distro, version, arch, refusé ?)] que l'ERP `app` refuse
    l'est avant toute création, avec la raison du descripteur ; chaque
    système reçu ne l'est pas. `nom_pour(cle)` nomme la VM d'essai,
    `spec_pour(nom, distro, version, arch)` en rend la spec.

    Un système refusé passe deux épreuves : install_refusals nomme la
    raison de distro_refusal, et _qemu_run_spec rend None sans atteindre la
    clé ssh, première étape qui mène à une création. Une garde remplace
    cette étape et rend False : même un refus manqué ne crée rien. Un
    système reçu n'est jugé que par install_refusals et n'est jamais
    lancé."""
    erp = _erp()
    resultats = {}
    for distro, version, arch, refuse in systemes:
        cle = f"refus-{distro}-{version}-{arch}"
        spec = spec_pour(nom_pour(cle), distro, version, arch)
        refus = erp.install_refusals(spec)
        raison = app.distro_refusal(distro, version, arch)
        if not refuse:
            ok = refus == [] and not raison
            dire(
                f"    {'✓' if ok else '✗'} {distro} {version} {arch} : "
                + ("reçu" if ok else f"refusé à tort : {refus}"),
                journal,
            )
            resultats[cle] = ok
            continue
        todo = todo_menu()
        atteinte = []

        def garde(_spec, atteinte=atteinte):
            atteinte.append(True)
            return False

        todo._qemu_ensure_spec_ssh_key = garde
        with contextlib.redirect_stdout(io.StringIO()):
            rendu = todo._qemu_run_spec(spec)
        nomme = bool(raison) and any(raison in ligne for ligne in refus)
        ok = nomme and rendu is None and not atteinte
        detail = "; ".join(refus) or "aucun refus"
        dire(
            f"    {'✓' if ok else '✗'} {distro} {version} {arch} : {detail}",
            journal,
        )
        if atteinte:
            dire("      ✗ _qemu_run_spec a passé le refus", journal)
        resultats[cle] = ok
    return resultats


# ── Prérequis et défaire ───────────────────────────────────────────────────


def prerequis(
    journal,
    ports,
    tunnel=True,
    port_libre=port_libre,
    autre_descente=autre_descente,
):
    """Les manques qui empêchent une course réelle, nommés avant toute
    création ; vrai quand il n'y en a aucun. `tunnel` : une VM de
    développement passe par les ports locaux `ports` du tunnel du suivi,
    qui doivent être libres. `port_libre` et `autre_descente` sont ceux du
    test appelant."""
    manque = []
    if not os.path.exists("/dev/kvm"):
        manque.append("/dev/kvm absent")
    for outil in ("ssh", "virsh"):
        if not shutil.which(outil):
            manque.append(f"{outil} introuvable")
    if not cle_publique():
        manque.append("aucune clé ssh publique dans ~/.ssh")
    for port in ports if tunnel else ():
        if not port_libre(port):
            manque.append(
                f"port local {port} pris : le tunnel du suivi ne"
                " s'ouvrirait pas"
            )
    autres = autre_descente()
    if autres:
        manque.append(
            "un autre test long tourne (" + ", ".join(map(str, autres)) + ")"
        )
    for ligne in manque:
        dire(f"  ✗ {ligne}", journal)
    return not manque


def defaire_la_course(course, journal, nom_base, noms=None):
    """Défait chaque VM du rapport de `course`, par UUID, sans question :
    la course vient de les créer ; `noms` borne aux VM nommées. Rend les
    noms encore debout."""
    rafraichir_sudo(journal)
    for etage in list(course.rapport["etages"]):
        if noms is not None and etage["nom"] not in noms:
            continue
        if detruire_etage1(
            journal, etage["nom"], attendu=etage["uuid"] or None
        ):
            retirer_alias({"etages": [etage]}, journal, nom_base)
            course.retirer(etage)
    return [e["nom"] for e in course.rapport["etages"]]


def place_pour_une(gabarit, disque_go):
    """Vrai si `disque_go` libres tiennent encore une VM du `gabarit`."""
    return disque_go >= gabarit.disque_ecrit_go + gabarit.marge_disque_go


def en_serie(banc, course, vms, journal, garder):
    """Mène les `vms` l'une après l'autre ; rend leurs états, dans l'ordre.

    La disposition en série ne promet de la place que pour UNE VM : une VM
    réussie est donc défaite avant la suivante, sauf `garder`, et la place
    libre est relue avant chaque création. Une VM qui ne tient plus échoue
    sans être créée, au lieu de remplir le disque de l'hôte ; une VM en
    échec reste pour l'inspection."""
    etats = []
    for i, vm in enumerate(vms):
        libre = capacite_hote()[2]
        if i and not place_pour_une(banc.gabarit, libre):
            besoin = (
                banc.gabarit.disque_ecrit_go + banc.gabarit.marge_disque_go
            )
            vm.dire(
                f"✗ disque de l'hôte : {libre} Go libres, {besoin} Go"
                " demandés ; VM non créée"
            )
            vm.echouer("disque insuffisant")
            etats.append(vm.etat)
            continue
        etat = vm.mener()
        etats.append(etat)
        reussie = not etat["echec"] and all(etat["controles"].values())
        if reussie and not garder and i < len(vms) - 1:
            defaire_la_course(course, journal, banc.nom_base, {etat["nom"]})
    return etats


# ── La course ─────────────────────────────────────────────────────────────


def _parseur(banc):
    cles = [c.cle for c in banc.cibles]
    parseur = argparse.ArgumentParser(description=banc.description)
    parseur.add_argument("--dry-run", action="store_true")
    parseur.add_argument("--detruire", action="store_true")
    parseur.add_argument(
        "--branche",
        default=None,
        help="branche publiée que l'invité clone (défaut : la branche"
        " courante si origin la porte, sinon develop)",
    )
    parseur.add_argument(
        "--cibles",
        default=",".join(cles),
        help=f"VM à créer, parmi {','.join(cles)}",
    )
    parseur.add_argument(
        "--sequentiel",
        action="store_true",
        help="une VM après l'autre, même si l'hôte les tient ensemble",
    )
    parseur.add_argument(
        "--garder",
        action="store_true",
        help="garder les VM d'une course réussie",
    )
    return parseur


def _essai_a_blanc(banc, course, cibles, journal, besoin_tunnel, ok_refus):
    """Le plan de chaque VM, la relance et les prérequis, sans rien
    créer ; rend le code de sortie de la course."""
    todo = todo_menu()
    for cible in cibles:
        vm = banc.vm(course, cible)
        dire(f"  [{cible.cle}] {vm.nom}", journal)
        argv_vm = argv_creation(todo, vm.spec, dry_run=True)
        dire("      " + " ".join(shlex.quote(a) for a in argv_vm), journal)
        commande = commande_installation(todo, vm.spec)
        dire(
            f"      installation : {len(commande)} caractères de"
            " commande distante, celle du menu",
            journal,
        )
    from script.todo import qemu_install_monitor

    dire(
        "  relance : "
        + qemu_install_monitor.restart_cmd_for({"app": banc.app().key}),
        journal,
    )
    banc.prerequis(journal, tunnel=besoin_tunnel)
    course.ecrire()
    dire(f"  rapport : {course.chemin}", journal)
    dire("  --dry-run : rien n'a été créé.", journal)
    return 0 if ok_refus else 1


def mener(argv, banc):
    """La course du test `banc` sur la ligne de commande `argv` : le plan,
    le refus des systèmes, puis les VM, en parallèle quand l'hôte les tient
    ensemble ; une course réussie les défait, sauf --garder. Rend 0 quand
    chaque VM et chaque refus passe, 1 sinon."""
    cles = [c.cle for c in banc.cibles]
    args = _parseur(banc).parse_args(argv)
    args.branche = args.branche or branche_par_defaut()

    journal, dossier = chemins_de_course(banc.nom_base)

    # `detruire_une` défait une VM IMBRIQUÉE ; ces tests n'en créent
    # aucune, et le défaire partagé ne l'appelle donc jamais. Elle le dit
    # plutôt que d'être None.
    def pas_d_imbrique(parent_alias, identite, nom, log=None):
        dire(f"      ✗ {nom} : ce test ne crée pas de VM imbriquée", log)
        return False

    if args.detruire:
        famille = Famille(banc.outil, banc.nom_base, pas_d_imbrique)
        return detruire(famille, journal, dry_run=args.dry_run)

    demandees = [c.strip() for c in args.cibles.split(",") if c.strip()]
    inconnues = [c for c in demandees if c not in cles]
    if inconnues or not demandees:
        dire(f"  ✗ cibles inconnues : {', '.join(inconnues) or '—'}", journal)
        return 1
    cibles = [c for c in banc.cibles if c.cle in demandees]
    besoin_tunnel = any(not banc.production[c.mode] for c in cibles)

    dire(f"  journal : {journal}", journal)
    course = banc.course(args, journal, dossier)
    if not banc.commandes(cibles):
        dire(f"  ✗ {banc.absent}", journal)
        return 1
    coeurs, ram, disque = capacite_hote()
    dire(
        f"  machine locale : {coeurs} cœurs, {ram} Mo disponibles,"
        f" {disque} Go de disque",
        journal,
    )
    mode_course = disposition(banc.gabarit, coeurs, ram, disque, len(cibles))
    if args.sequentiel and mode_course:
        mode_course = "sequentiel"
    banc.annoncer(course, cibles, journal, mode_course)

    dire("  systèmes, refus sans VM :", journal)
    course.rapport["refus"] = banc.refus(journal, args.branche)
    course.ecrire()
    ok_refus = all(course.rapport["refus"].values())

    if args.dry_run:
        return _essai_a_blanc(
            banc, course, cibles, journal, besoin_tunnel, ok_refus
        )

    if not course.rapport["commit_publie"]:
        dire(
            f"  ✗ origin/{args.branche} inconnue du dernier fetch : l'invité"
            " ne pourrait pas la cloner",
            journal,
        )
        return 1
    if not mode_course:
        dire("  ✗ l'hôte ne tient pas une VM", journal)
        return 1
    if not banc.prerequis(journal, besoin_tunnel) or not rafraichir_sudo(
        journal
    ):
        return 1
    os.makedirs(dossier, exist_ok=True)
    course.ecrire()
    dire(f"  rapport : {course.chemin}", journal)

    vms = [banc.vm(course, cible) for cible in cibles]
    if mode_course == "parallele":
        with ThreadPoolExecutor(max_workers=len(vms)) as pool:
            etats = list(pool.map(lambda vm: vm.mener(), vms))
    else:
        etats = en_serie(banc, course, vms, journal, args.garder)

    ok_vms = True
    for vm, etat in zip(vms, etats):
        rates = [n for n, ok in etat["controles"].items() if not ok]
        ok = not etat["echec"] and not rates
        ok_vms = ok_vms and ok
        marque = "✅" if ok else f"❌ ({etat['echec']})"
        dire(f"  {marque} {vm.cle} : {etat['nom']} {etat['ip']}", journal)
        if rates:
            dire(f"      contrôles en échec : {', '.join(rates)}", journal)
        banc.bilan_vm(etat, journal)
    dire(f"  {'✅' if ok_refus else '❌'} refus des systèmes", journal)

    if ok_vms and not args.garder:
        debout = defaire_la_course(course, journal, banc.nom_base)
        if debout:
            dire(f"  ✗ toujours en vie : {', '.join(debout)}", journal)
    if course.rapport["etages"]:
        dire(
            f"  {len(course.rapport['etages'])} VM gardée(s) pour inspection"
            f" ; pour les défaire : ./long_test/{banc.outil}.py --detruire",
            journal,
        )
    return 0 if ok_vms and ok_refus else 1
