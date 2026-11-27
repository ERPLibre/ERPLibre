#!/usr/bin/env python3
# © 2026 TechnoLibre (http://www.technolibre.ca)
# License AGPL-3.0 or later (http://www.gnu.org/licenses/agpl)

"""Installer ou retirer la vérification de santé périodique d'une instance
Odoo, ou celle de l'hôte Proxmox VE.

Deux paires d'unités, dans /etc/systemd/system :

- l'instance (par défaut) : `erplibre-health-<unité Odoo>.service`
  (`Type=oneshot`) lance `script/odoo/health_check.py --local --service
  <unité Odoo>` SOUS LE COMPTE de l'unité Odoo (`User=`, `Group=` son
  groupe principal), et `erplibre-health-<unité Odoo>.timer` le déclenche
  (`OnCalendar`, CALENDRIER par défaut, `RandomizedDelaySec`). Les règles
  sont celles du préchauffage, dont les aides sont reprises : le `@` d'une
  unité modèle devient `-`, le compte n'est jamais root (une unité Odoo
  sans `User=` demande `--user`), et une unité marquée dont `After=` nomme
  une autre unité Odoo n'est ni remplacée ni retirée.
  Le checkout lancé est le dossier de travail de l'unité Odoo si son
  `health_check.py` connaît les options écrites ici (`MARQUE_OUTIL`,
  lecture statique), sinon celui de ce script ; sous root, l'accès du
  compte à l'interpréteur et à l'outil est vérifié avant d'écrire.
- l'hôte (`--host`) : `erplibre-host-health.service` lance
  `script/proxmox/host_perf_audit.py --health` sous root, que SMART et le
  fichier d'état de l'audit exigent, par `PYTHON_SYSTEME -I` (l'audit est
  un fichier seul, sans import local), et `erplibre-host-health.timer` le
  déclenche. Seulement sur un hôte Proxmox VE (`/etc/pve` est un
  dossier). Root exécute ce fichier, par son chemin résolu : lui et chacun
  de ses dossiers parents doivent appartenir à root et n'être
  inscriptibles ni par leur groupe ni par les autres, sinon refus. Le code
  1 de l'audit (« à surveiller ») est un succès de l'unité
  (`SuccessExitStatus=1`) ; 3 (problème) et 2 (impossible) la font
  échouer.

Un programme à part plutôt qu'une option d'`install_warmup_unit.py` :
l'unité de préchauffage est voulue par l'unité Odoo et n'a pas de
minuterie, celle-ci est une paire service et minuterie, comme la
sauvegarde planifiée, et sa variante d'hôte tourne sous root sans
instance.

La minuterie n'a pas `Persistent=` : une vérification manquée machine
éteinte ne se rattrape pas au démarrage, où Odoo n'est pas encore prêt.

Le résultat va au journal : le rapport texte de l'outil est la sortie de
l'unité (`journalctl -u <unité>`, ou `-t` et son `SyslogIdentifier=`). Un
échec — un FAIL de la santé, un problème de l'hôte, une vérification
impossible, ou `TimeoutStartSec` (DUREE_MAX_S) dépassé — laisse le
service en état `failed`, que liste `systemctl --failed` jusqu'au passage
réussi suivant. `--on-failure UNITÉ` ajoute `OnFailure=UNITÉ` au service :
systemd démarre cette unité à chaque échec (un envoi de courriel, par
exemple ; un `%n` dans son nom y devient le nom du service en échec). Seul
un `.service` est accepté. Une unité sans `%` qui n'est pas chargée donne
un avertissement.

Aucun secret : ni la santé ni l'audit n'en lisent, et le type de `--url`
refuse une URL qui porte un identifiant. Le texte des unités ne porte que
des options.

`ExecStart` de l'instance prend l'une des deux formes du préchauffage :
mode profil (`--profile <chemin absolu> --profile-required`, précédé des
seules options de la santé tapées ici) quand un profil est retenu et que
le compte de l'unité peut le lire ; mode figé sinon (toutes les valeurs
retenues, puis `--no-profile`). Les réglages de la santé (`OPTIONS`) se
lisent dans le groupe `health_check` du profil ; le calendrier, le délai
aléatoire et `--on-failure` dans `health_timer`, fixés à l'installation,
pour l'une ou l'autre paire. L'audit de l'hôte ne lit aucun profil : son
`ExecStart` ne porte que `--health`, et les options de la santé tapées
avec `--host` sont refusées.

Sans `--apply`, rien n'est écrit : la simulation montre les deux unités et
les commandes. `--apply` exige root et demande confirmation au terminal ;
`--yes` la saute. Chaque fichier écrit commence par une ligne de marque ;
un fichier qui existe sans elle n'est ni remplacé ni retiré (code 2).
L'installation active la minuterie (`systemctl enable --now`) : la
première vérification part à la prochaine échéance.

`--remove` désactive et arrête la minuterie, arrête le service, retire
leurs fichiers et recharge systemd ; même simulation, même confirmation.

Codes de sortie : 0 réussi (ou simulé) ; 1 systemctl en échec ; 2 refusé
avant tout changement, confirmation refusée comprise.

Bibliothèque standard seulement, sans syntaxe postérieure à Python 3.7.
"""

from __future__ import annotations

import argparse
import os
import re
import sys
import types

sys.path.append(os.path.normpath(os.path.join(os.path.dirname(__file__), "..", "..")))

from script.lib_ops import profil, report, service, systemd  # noqa: E402
from script.odoo import health_check  # noqa: E402
from script.systemd import install_backup_timer as minuterie  # noqa: E402
from script.systemd import install_warmup_unit as prechauffage  # noqa: E402

try:
    from script.todo.todo_i18n import t
except Exception:  # pragma: no cover - repli si i18n indisponible

    def t(key: str) -> str:
        return key


RACINE = os.path.normpath(
    os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "..")
)

CODE_OK = 0
CODE_ECHEC = 1
CODE_REFUS = 2

# Groupe des réglages de ce déployeur dans un profil de production.
GROUPE = "health_timer"

DOSSIER_UNITES = "/etc/systemd/system"
MARQUE = (
    "# Managed by script/systemd/install_health_timer.py:"
    " rerun it instead of editing this file."
)
OUTIL_SANTE = os.path.join("script", "odoo", "health_check.py")
OUTIL_HOTE = os.path.join("script", "proxmox", "host_perf_audit.py")
# Texte que porte une santé qui connaît toutes les options écrites ici.
MARQUE_OUTIL = '"--assets"'
PYTHON_SYSTEME = "/usr/bin/python3"
# Présent sur un hôte Proxmox VE seulement (le système de fichiers du
# cluster).
DOSSIER_PVE = "/etc/pve"
CALENDRIER = "hourly"
DELAI_ALEATOIRE = "5min"
# Au-delà, le service est arrêté et marqué en échec : une vérification qui
# ne finit pas se voit comme une vérification qui échoue.
DUREE_MAX_S = 1800
UNITES_HOTE = ("erplibre-host-health.service", "erplibre-host-health.timer")

# Les réglages de la santé, écrits dans ExecStart : (dest, option). Ce sont
# les options de `health_check.py`, reprises telles quelles dans le parser.
OPTIONS = (
    ("url", "--url"),
    ("connect_to", "--connect-to"),
    ("mail_domain", "--mail-domain"),
    ("dkim_selector", "--dkim-selector"),
    ("mail_days", "--mail-days"),
    ("assets", "--assets"),
    ("timeout", "--timeout"),
)

# Un nom d'unité, où `%` n'introduit qu'un spécificateur systemd (`%n`,
# `%i`…) ou `%%`.
RE_UNITE_ECHEC = re.compile(r"(?:[A-Za-z0-9@_.:-]|%[A-Za-z%])+")


def noms_unites(unite_odoo):
    """(service, minuterie) de la santé de l'unité Odoo `unite_odoo`."""
    tige = (
        unite_odoo[: -len(".service")]
        if unite_odoo.endswith(".service")
        else unite_odoo
    )
    tige = "erplibre-health-" + tige.replace("@", "-")
    return (
        systemd.nom_unite(tige + ".service"),
        systemd.nom_unite(tige + ".timer"),
    )


def type_unite_echec(valeur):
    """Type argparse de `--on-failure` : un nom de service, `.service`
    ajouté à un nom sans point. Tout autre suffixe est refusé : PID 1
    démarre l'unité à chaque échec, et une cible comme `poweroff.target`
    éteindrait la machine au lieu de prévenir quelqu'un. Le profil passe
    par ce même type."""
    valeur = (valeur or "").strip()
    if not RE_UNITE_ECHEC.fullmatch(valeur):
        raise argparse.ArgumentTypeError(
            t("invalid service name: {name}").format(name=minuterie._montrer(valeur))
        )
    if "." not in valeur:
        valeur += ".service"
    if not valeur.endswith(".service"):
        raise argparse.ArgumentTypeError(
            t(
                "--on-failure takes a .service unit, such as a mail sender: {name}"
            ).format(name=valeur)
        )
    return valeur


class Systeme(minuterie.Systeme):
    """Les effets de bord de l'installation ; `stat` lit le propriétaire et
    le mode d'un chemin de l'audit lancé sous root."""

    def stat(self, chemin):
        return os.stat(chemin)


def contenu_service(
    description,
    argv,
    utilisateur=None,
    groupe=None,
    checkout=None,
    apres=None,
    sur_echec=None,
    identifiant="erplibre-health",
    succes=(),
):
    """Le texte du service. Sans `utilisateur`, il tourne sous root ;
    `apres` l'ordonne après l'unité Odoo et la désigne ; `succes` liste les
    codes de sortie comptés comme réussis."""
    unite = [MARQUE, "[Unit]", f"Description={description}"]
    if apres:
        unite.append(f"After={apres}")
    if sur_echec:
        unite.append(f"OnFailure={sur_echec}")
    corps = ["", "[Service]", "Type=oneshot"]
    if utilisateur:
        corps += [f"User={utilisateur}", f"Group={groupe}"]
    if checkout:
        corps.append("WorkingDirectory=" + checkout.replace("%", "%%"))
    corps += [
        "Nice=10",
        "IOSchedulingClass=idle",
        "NoNewPrivileges=yes",
        "PrivateTmp=yes",
        "ProtectSystem=full",
        f"TimeoutStartSec={DUREE_MAX_S}",
        f"SyslogIdentifier={identifiant}",
    ]
    if succes:
        corps.append("SuccessExitStatus=" + " ".join(str(c) for c in succes))
    corps += ["ExecStart=" + minuterie.ligne_execstart(argv), ""]
    return "\n".join(unite + corps)


def contenu_minuterie(description, unite_service, calendrier, delai):
    """Le texte de la minuterie, sans `Persistent=` (voir l'en-tête)."""
    return "\n".join(
        [
            MARQUE,
            "[Unit]",
            f"Description={description}",
            "",
            "[Timer]",
            f"OnCalendar={calendrier}",
            f"RandomizedDelaySec={delai}",
            f"Unit={unite_service}",
            "",
            "[Install]",
            "WantedBy=timers.target",
            "",
        ]
    )


def argv_sante(args, plan, checkout, python, profil_abs=None):
    """La commande de la santé. En mode profil (`profil_abs`), seuls les
    réglages tapés sont écrits, puis `--profile … --profile-required` ; en
    mode figé, tous ceux qui ne valent pas leur défaut, puis
    `--no-profile`."""
    argv = [
        python,
        os.path.join(checkout, OUTIL_SANTE),
        "--local",
        "--service",
        plan.unite,
    ]
    application = getattr(args, "profil", None)
    for dest, option in OPTIONS:
        valeur = getattr(args, dest, None)
        # Par identité : `0 == False`, et `--mail-days 0` (contrôle
        # désactivé) s'écrit.
        if valeur is None or valeur is False or valeur == []:
            continue
        origine = application.origine(dest) if application else "cli"
        if (profil_abs is not None and origine != "cli") or (
            profil_abs is None and origine == "defaut"
        ):
            continue
        if dest == "assets":
            argv.append(option)
        elif dest == "url":
            for cible in valeur:
                argv += [option, cible.url]
        else:
            argv += [option, prechauffage._texte(valeur)]
    if profil_abs is not None:
        argv += ["--profile", profil_abs, "--profile-required"]
    else:
        argv.append("--no-profile")
    return argv


def verifier_horaire(args, systeme, rapport):
    """Refus si le calendrier ou le délai aléatoire est invalide ; un
    avertissement quand l'unité de `--on-failure` n'est pas chargée."""
    minuterie.verifier_calendrier(args.on_calendar, systeme, rapport)
    if not minuterie.RE_DUREE.fullmatch(args.randomized_delay or ""):
        raise service.Refus(
            service.N_("Invalid RandomizedDelaySec value: {value}"),
            value=args.randomized_delay,
        )
    if not args.on_failure or "%" in args.on_failure:
        return
    try:
        etat = systemd.lire_proprietes(
            args.on_failure, ("LoadState",), systeme.lanceur
        )["LoadState"]
    except systemd.ErreurUnite:
        return
    if etat == "not-found":
        rapport.attn(
            t("{unit} is not loaded: OnFailure= would start nothing.").format(
                unit=args.on_failure
            )
        )


def verifier_racine_seule(chemin, systeme):
    """Refus si `chemin` ou l'un de ses dossiers parents n'appartient pas à
    root ou s'écrit par son groupe ou par les autres : root exécuterait un
    code qu'un autre compte peut changer."""
    courant = os.path.realpath(chemin)
    while True:
        try:
            info = systeme.stat(courant)
        except OSError as err:
            raise service.Refus(
                service.N_("Cannot read {path}: {error}"),
                path=courant,
                error=err,
            )
        if info.st_uid != 0 or info.st_mode & 0o022:
            raise service.Refus(
                service.N_(
                    "{path} can be changed by an account other than root,"
                    " and root would run it: install from a checkout owned"
                    " by root and writable by root only."
                ),
                path=courant,
            )
        parent = os.path.dirname(courant)
        if parent == courant:
            return
        courant = parent


def chemins_unites(unites, systeme):
    return [systeme.chemin(os.path.join(DOSSIER_UNITES, nom)) for nom in unites]


def preparer_instance(args, plan, systeme, rapport):
    """Les deux unités de la santé de l'instance, vérifiées avant d'écrire.
    Lève service.Refus."""
    unites = noms_unites(plan.unite)
    chemins = chemins_unites(unites, systeme)
    minuterie._refuser_unites_etrangeres(chemins, MARQUE)
    prechauffage.refuser_autre_instance(chemins[0], plan.unite, MARQUE, "After")
    prechauffage.refuser_root(
        plan,
        systeme,
        service.N_(
            "The health check never runs as root ({user}): give --user with"
            " an unprivileged account, such as the Odoo account."
        ),
    )
    verifier_horaire(args, systeme, rapport)
    checkout, python = prechauffage.choisir_checkout(plan.wd, OUTIL_SANTE, MARQUE_OUTIL)
    if checkout != plan.wd:
        rapport.attn(
            t(
                "The unit's working directory has no {tool} that knows these"
                " options: this checkout is used, {path}."
            ).format(tool=OUTIL_SANTE, path=checkout)
        )
    try:
        groupe = systeme.groupe(plan.utilisateur)
    except KeyError:
        raise service.Refus(
            service.N_("Unknown account: {user}"), user=plan.utilisateur
        )
    profil_abs = prechauffage.choisir_mode(args, plan, systeme, rapport)
    argv = argv_sante(args, plan, checkout, python, profil_abs)
    _refuser_controle(argv)
    prechauffage.verifier_acces(
        plan,
        checkout,
        python,
        systeme,
        rapport,
        outil=OUTIL_SANTE,
        avertissement=t(
            "Access of {user} to the health check: not checked (requires sudo)."
        ),
        refus=service.N_(
            "{user} cannot use {path}: every scheduled health check would"
            " fail. Give it access, or install from a checkout it can read."
        ),
    )
    textes = [
        contenu_service(
            f"ERPLibre scheduled health check of {plan.unite}",
            argv,
            utilisateur=plan.utilisateur,
            groupe=groupe,
            checkout=checkout,
            apres=plan.unite,
            sur_echec=args.on_failure,
        ),
        contenu_minuterie(
            f"Schedule of the ERPLibre health check of {plan.unite}",
            unites[0],
            args.on_calendar,
            args.randomized_delay,
        ),
    ]
    return types.SimpleNamespace(
        unites=unites, chemins=chemins, textes=textes, profil=profil_abs
    )


def preparer_hote(args, systeme, rapport):
    """Les deux unités de la santé de l'hôte, vérifiées avant d'écrire.
    Lève service.Refus."""
    pve = systeme.chemin(DOSSIER_PVE)
    if not os.path.isdir(pve):
        raise service.Refus(
            service.N_(
                "{path} is missing: this is not a Proxmox VE host, and"
                " --host schedules the health of one."
            ),
            path=pve,
        )
    chemins = chemins_unites(UNITES_HOTE, systeme)
    minuterie._refuser_unites_etrangeres(chemins, MARQUE)
    verifier_horaire(args, systeme, rapport)
    # Le chemin résolu : celui que lance l'unité est celui qui est vérifié,
    # sans lien qu'un autre compte pourrait faire pointer ailleurs.
    outil = os.path.realpath(os.path.join(RACINE, OUTIL_HOTE))
    verifier_racine_seule(outil, systeme)
    argv = [PYTHON_SYSTEME, "-I", outil, "--health"]
    _refuser_controle(argv)
    textes = [
        contenu_service(
            "ERPLibre scheduled health of this host: disks, pools, RAID,"
            " kernel, space, backups",
            argv,
            sur_echec=args.on_failure,
            identifiant="erplibre-host-health",
            succes=(1,),
        ),
        contenu_minuterie(
            "Schedule of the ERPLibre health of this host",
            UNITES_HOTE[0],
            args.on_calendar,
            args.randomized_delay,
        ),
    ]
    return types.SimpleNamespace(
        unites=UNITES_HOTE, chemins=chemins, textes=textes, profil=None
    )


def _refuser_controle(argv):
    try:
        minuterie.ligne_execstart(argv)
    except ValueError as err:
        raise service.Refus(
            service.N_("Control character in an argument: {value}"),
            value=repr(str(err)),
        )


def simuler(installation, rapport):
    for chemin, texte in zip(installation.chemins, installation.textes):
        rapport.sim(chemin)
        for ligne in texte.splitlines():
            rapport.texte("      " + ligne)
    rapport.sim("systemctl daemon-reload")
    rapport.sim(f"systemctl enable --now {installation.unites[1]}")
    rapport.ok(t("Simulation finished: nothing was written. Add --apply to install."))
    return CODE_OK


def installer(args, preparer, systeme, rapport, demander):
    """Installe (ou simule) les unités que rend `preparer(args, systeme,
    rapport)` ; rend le code de sortie."""
    try:
        installation = preparer(args, systeme, rapport)
    except service.Refus as err:
        rapport.erreur(err.message(t))
        return CODE_REFUS
    if not args.apply:
        return simuler(installation, rapport)
    unite_service, unite_minuterie = installation.unites
    if not prechauffage.confirmer(
        args,
        t("Write {service} and {timer}, and start the timer?").format(
            service=unite_service, timer=unite_minuterie
        ),
        demander,
    ):
        rapport.erreur(t("Not confirmed: nothing was written."))
        return CODE_REFUS
    for chemin, texte in zip(installation.chemins, installation.textes):
        try:
            minuterie.ecrire_unite(chemin, texte)
        except OSError as err:
            rapport.erreur(
                t("Cannot write {path}: {error}").format(path=chemin, error=err)
            )
            return CODE_ECHEC
        rapport.ok(t("Written: {path}").format(path=chemin))
    if not minuterie._systemctl(systeme, rapport, "daemon-reload"):
        return CODE_ECHEC
    if not minuterie._systemctl(systeme, rapport, "enable", "--now", unite_minuterie):
        return CODE_ECHEC
    rapport.ok(
        t("Health check scheduled: {timer} ({calendar}).").format(
            timer=unite_minuterie, calendar=args.on_calendar
        )
    )
    rapport.detail(f"systemctl list-timers {unite_minuterie}")
    rapport.detail(f"systemctl start {unite_service}")
    rapport.detail(f"journalctl -u {unite_service}")
    rapport.detail(
        t(
            "A failed check leaves {unit} failed until the next success:"
            " systemctl --failed lists it."
        ).format(unit=unite_service)
    )
    return CODE_OK


def desinstaller(args, unites, systeme, rapport, demander, unite_odoo=None):
    """Retire les deux unités `unites` ; rend le code de sortie. Avec
    `unite_odoo`, refuse un service marqué qui en sert une autre."""
    unite_service, unite_minuterie = unites
    chemins = chemins_unites(unites, systeme)
    try:
        minuterie._refuser_unites_etrangeres(chemins, MARQUE)
        if unite_odoo:
            prechauffage.refuser_autre_instance(chemins[0], unite_odoo, MARQUE, "After")
    except service.Refus as err:
        rapport.erreur(err.message(t))
        return CODE_REFUS
    service_present, minuterie_presente = (
        os.path.lexists(chemin) for chemin in chemins
    )
    if not service_present and not minuterie_presente:
        rapport.ok(t("Nothing to remove for {unit}.").format(unit=unite_minuterie))
        return CODE_OK
    commandes = []
    if minuterie_presente:
        commandes.append(("disable", "--now", unite_minuterie))
    if service_present:
        commandes.append(("stop", unite_service))
    presents = [c for c in chemins if os.path.lexists(c)]
    if not args.apply:
        for commande in commandes:
            rapport.sim("systemctl " + " ".join(commande))
        for chemin in presents:
            rapport.sim(service.joindre(["rm", "--", chemin]))
        rapport.sim("systemctl daemon-reload")
        rapport.ok(
            t("Simulation finished: nothing was written. Add --apply to remove.")
        )
        return CODE_OK
    if not prechauffage.confirmer(
        args,
        t("Remove {timer} and {service}?").format(
            timer=unite_minuterie, service=unite_service
        ),
        demander,
    ):
        rapport.erreur(t("Not confirmed: nothing was written."))
        return CODE_REFUS
    code = CODE_OK
    for commande in commandes:
        if not minuterie._systemctl(systeme, rapport, *commande):
            code = CODE_ECHEC
    if not minuterie._retirer(presents, rapport):
        code = CODE_ECHEC
    if not minuterie._systemctl(systeme, rapport, "daemon-reload"):
        code = CODE_ECHEC
    return code


def _reprendre(parser, source, dests):
    """Ajoute à `parser` les options `dests` du parser `source`, avec leur
    type, leur défaut et leur aide : celles de la santé ne sont décrites
    qu'une fois, dans `health_check.py`."""
    actions = {action.dest: action for action in source._actions}
    for dest in dests:
        action = actions[dest]
        reglages = {"dest": dest, "help": action.help}
        if isinstance(action, argparse._StoreTrueAction):
            reglages["action"] = "store_true"
        else:
            reglages.update(
                type=action.type,
                default=action.default,
                metavar=action.metavar,
            )
            if isinstance(action, argparse._AppendAction):
                reglages["action"] = "append"
        parser.add_argument(*action.option_strings, **reglages)


def construire_parseur():
    """Le parser de la ligne de commande, sans rien analyser ni lancer : le
    catalogue des réglages en tire les métadonnées des options."""
    types_ = service.types_argparse(t)
    parser = argparse.ArgumentParser(
        description=t(
            "Install or remove the scheduled health check of an Odoo unit"
            " (health_check.py --local, as the unit's account) or, with"
            " --host, of this Proxmox VE host (host_perf_audit.py --health,"
            " as root): a systemd service and timer. Simulation unless"
            " --apply."
        )
    )
    parser.add_argument(
        "--apply",
        action="store_true",
        help=t("Write both units (requires sudo), after a confirmation."),
    )
    parser.add_argument(
        "--yes",
        action="store_true",
        help=t("With --apply: do not ask for confirmation."),
    )
    parser.add_argument(
        "--remove",
        action="store_true",
        help=t("Stop and remove the timer and its service."),
    )
    parser.add_argument(
        "--host",
        action="store_true",
        help=t(
            "Schedule host_perf_audit.py --health on this Proxmox VE host,"
            " as root, instead of the health check of an Odoo unit."
        ),
    )
    parser.add_argument(
        "--service",
        type=types_.unite,
        help=t(
            "systemd unit; default: the unit whose WorkingDirectory is this"
            " checkout, else the only active one."
        ),
    )
    parser.add_argument(
        "--user",
        type=types_.utilisateur,
        help=t("Account running the health check; default: User= of the unit."),
    )
    parser.add_argument(
        "--on-calendar",
        type=minuterie.type_calendrier,
        default=CALENDRIER,
        help=t("When the health check runs (OnCalendar); default: {value}.").format(
            value=CALENDRIER
        ),
    )
    parser.add_argument(
        "--randomized-delay",
        type=minuterie.type_delai,
        default=DELAI_ALEATOIRE,
        help=t("RandomizedDelaySec of the timer; default: {value}.").format(
            value=DELAI_ALEATOIRE
        ),
    )
    parser.add_argument(
        "--on-failure",
        type=type_unite_echec,
        metavar="UNIT",
        help=t(
            "Unit started by systemd at each failure (OnFailure=), such as"
            " a mail sender; its name may hold systemd specifiers."
        ),
    )
    _reprendre(
        parser,
        health_check.construire_parseur(),
        [dest for dest, _option in OPTIONS],
    )
    parser.add_argument(
        "--root",
        default="/",
        help=t("Prefix of every path written (tests); default: /."),
    )
    parser.add_argument(
        "-v",
        "--verbose",
        action="store_true",
        help=t("Show each system command on stderr."),
    )
    return parser


def valider(parser, args):
    """Contrôles d'après analyse, profil déjà posé ; refus par
    `parser.error` (code 2) : `--yes` sans `--apply`, une option de
    l'instance tapée avec `--host`, et les paires que la santé refuserait
    à chaque passage."""
    if args.yes and not args.apply:
        parser.error(t("--yes goes with --apply."))
    application = getattr(args, "profil", None)
    presents = getattr(application, "presents", frozenset())
    if args.host:
        actions = {action.dest: action for action in parser._actions}
        for dest in ("service", "user") + tuple(d for d, _o in OPTIONS):
            if dest in presents:
                parser.error(
                    t("--host checks this host: {option} does not apply.").format(
                        option=profil.option(actions[dest])
                    )
                )
        return
    if args.dkim_selector and not args.mail_domain:
        parser.error(t("--dkim-selector requires --mail-domain."))
    if args.connect_to and not args.url:
        parser.error(t("--connect-to requires --url."))


def analyser(argv=None, lanceur=None):
    """Analyse `argv` avec le profil de l'instance, puis le valide.
    `args.profil` porte ce que le profil a posé ou écarté."""
    parser = construire_parseur()
    args, _application = profil.analyser(
        parser,
        argv,
        GROUPE,
        t,
        RACINE,
        lanceur=lanceur,
        utilise_service=profil.outil(GROUPE).avec_service,
    )
    valider(parser, args)
    return args


def _instance(args, systeme, rapport):
    """Le plan de l'instance (`unite`, `utilisateur`, `wd`), ou None après
    un refus écrit."""
    plan = types.SimpleNamespace()
    application = getattr(args, "profil", None)
    try:
        props = service.detecter_unite(
            args.service,
            systeme,
            RACINE,
            plan,
            devinee=getattr(application, "unite_devinee", None),
        )
        service.detecter_compte_et_dossier(args.user, systeme, plan, props)
    except service.Refus as err:
        rapport.erreur(err.message(t))
        return None
    prechauffage.compte_par_defaut(args, plan)
    return plan


def main(argv=None, systeme=None, rapport=None, demander=input):
    args = analyser(
        argv,
        lanceur=systeme.lanceur if systeme is not None else systemd.lancer,
    )
    systeme = systeme or Systeme(verbeux=args.verbose, racine=args.root)
    rapport = rapport or report.Rapport()
    if args.apply and systeme.euid() != 0:
        rapport.erreur(t("Root is required (sudo) with --apply."))
        return CODE_REFUS
    if args.host or (args.remove and args.service):
        profil.afficher(args.profil, rapport, t)
    if args.host:
        if args.remove:
            return desinstaller(args, UNITES_HOTE, systeme, rapport, demander)
        return installer(args, preparer_hote, systeme, rapport, demander)
    if args.remove and args.service:
        return desinstaller(
            args,
            noms_unites(args.service),
            systeme,
            rapport,
            demander,
            unite_odoo=args.service,
        )
    plan = _instance(args, systeme, rapport)
    if plan is None:
        return CODE_REFUS
    rapport.champ(t("Service"), plan.unite)
    rapport.champ(t("Account"), plan.utilisateur)
    # Avant les unités simulées : ce qui vient du profil se lit avant ce
    # qu'il produit.
    profil.afficher(args.profil, rapport, t)
    if args.remove:
        return desinstaller(
            args,
            noms_unites(plan.unite),
            systeme,
            rapport,
            demander,
            unite_odoo=plan.unite,
        )
    return installer(
        args,
        lambda a, s, r: preparer_instance(a, plan, s, r),
        systeme,
        rapport,
        demander,
    )


if __name__ == "__main__":
    sys.exit(main())
