#!/usr/bin/env python3
# © 2026 TechnoLibre (http://www.technolibre.ca)
# License AGPL-3.0 or later (http://www.gnu.org/licenses/agpl)

"""Installer ou retirer le préchauffage profond lancé après chaque démarrage
d'une instance Odoo.

Une unité, `erplibre-warmup-<unité Odoo>.service` dans
/etc/systemd/system (`Type=oneshot`), lance `script/odoo/warmup_http.py
--deep --local --service <unité Odoo>` SOUS LE COMPTE de l'unité Odoo
(`User=`, `Group=` son groupe principal). Elle est voulue par l'unité Odoo
(`WantedBy=`, donc démarrée à chaque démarrage ou relance d'Odoo), ordonnée
après elle (`After=`), ne la démarre jamais (`Requisite=`) et s'arrête
avec elle (`PartOf=`). Une unité séparée plutôt qu'un `ExecStartPost=` :
le démarrage d'Odoo n'attend pas la fin du préchauffage. `ExecStartPre=`
attend `--delay` secondes (DELAI par défaut, 0 pour aucune attente) ; le
préchauffage attend ensuite lui-même la première réponse de chaque
worker. Le nom `@` d'une unité modèle devient `-` : le nom de l'unité de
préchauffage n'est pas lui-même celui d'une instance de modèle. Deux unités
Odoo peuvent ainsi donner le même nom (`odoo@prod`, `odoo-prod`) : une
unité marquée dont `WantedBy=` nomme une autre unité Odoo n'est ni
remplacée ni retirée.

Le préchauffage ne tourne jamais sous root (uid 0) : un simple client HTTP
n'en a pas besoin, et le checkout lancé appartient souvent au compte
d'Odoo. Une unité Odoo sans `User=` tourne sous root, comme systemd la
lance : elle demande `--user COMPTE`, en simulation comme à l'exécution
réelle.

Le checkout lancé est le dossier de travail de l'unité Odoo si son
`warmup_http.py` connaît les options de ce déployeur (`MARQUE_OUTIL`,
lecture statique), sinon celui de ce script ; l'interpréteur est son
`.venv.erplibre/bin/python` s'il existe, sinon /usr/bin/python3. Sous
root, l'installation vérifie SOUS LE COMPTE (`runuser -u COMPTE -- test`)
qu'il peut exécuter l'interpréteur et lire l'outil ; un manque refuse
avant d'écrire.

`ExecStart` prend l'une de deux formes, comme la sauvegarde planifiée
(`install_backup_timer.py`) :

- mode profil, quand un profil est retenu et que le compte de l'unité peut
  le lire : l'identité (`--service`, `--database`), les réglages du
  préchauffage tapés sur la ligne de commande, puis `--profile <chemin
  absolu> --profile-required`. Le préchauffage relit le groupe `warmup`
  du profil à chaque démarrage ;
- mode figé sinon : toutes les valeurs retenues sont écrites, puis
  `--no-profile`. Une édition du profil demande alors de réinstaller.

`--login` n'est écrit que si l'unité reçoit la clé d'API : le
préchauffage refuse l'un sans l'autre.

La clé d'API (`warmup.api_key`, `profil.SECRETS`) ne paraît jamais dans
le texte de l'unité : `--credential warmup.api_key=CHEMIN`, ou le chemin
absolu `warmup.api_key_file` du profil, est lu par root sans suivre de
lien et devient un credential systemd de l'unité (`lib_ops/credentials`)
: `LoadCredentialEncrypted=` à partir de systemd 250, sinon
`LoadCredential=` depuis `/etc/credstore` en 0600 root, avec un
avertissement ; avant 247, refus. Une clé que le profil range dans
KeePass, sans `--credential`, garde le fichier déjà rangé, et refuse s'il
n'y en a pas. Le préchauffage lit `$CREDENTIALS_DIRECTORY/warmup.api_key`
avant toute autre source.

Sans `--apply`, rien n'est écrit : la simulation montre l'unité, les
credentials et les commandes, sans lire de secret. `--apply` exige root
et demande confirmation au terminal ; `--yes` la saute. Chaque fichier
écrit commence par une ligne de marque ; un fichier qui existe sans elle
n'est ni remplacé ni retiré (code 2). L'installation active l'unité
(`systemctl enable`) sans la lancer : elle part au prochain démarrage
d'Odoo, ou par `systemctl start`.

`--remove` arrête et désactive l'unité, retire son fichier et ses
credentials, et recharge systemd ; même simulation, même confirmation.

Codes de sortie : 0 réussi (ou simulé) ; 1 systemctl ou systemd-creds en
échec ; 2 refusé avant tout changement, confirmation refusée comprise.

Bibliothèque standard seulement, sans syntaxe postérieure à Python 3.7.
"""

from __future__ import annotations

import argparse
import os
import shutil
import sys
import types

sys.path.append(os.path.normpath(os.path.join(os.path.dirname(__file__), "..", "..")))

from script.lib_ops import (  # noqa: E402
    credentials,
    profil,
    report,
    service,
    systemd,
)
from script.odoo import warmup_http  # noqa: E402
from script.systemd import install_backup_timer as minuterie  # noqa: E402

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

# Groupe des réglages de ce déployeur dans un profil de production, et
# groupe de l'outil lancé, dont le secret devient un credential de l'unité.
GROUPE = "warmup_unit"
GROUPE_OUTIL = "warmup"
SECRET = "warmup.api_key"

DOSSIER_UNITES = "/etc/systemd/system"
MARQUE = (
    "# Managed by script/systemd/install_warmup_unit.py:"
    " rerun it instead of editing this file."
)
OUTIL = os.path.join("script", "odoo", "warmup_http.py")
# Texte que porte un outil qui connaît toutes les options écrites ici.
MARQUE_OUTIL = '"--connect-to"'
PYTHON_SYSTEME = "/usr/bin/python3"
SLEEP_PAR_DEFAUT = "/bin/sleep"
DELAI = 120
DELAI_MAX = 3600
# Au-delà de l'attente et de la première réponse : le préchauffage lui-même,
# dont chaque requête est bornée par DELAI_REQUETE_PROFOND.
MARGE_S = 3600

# Les réglages du préchauffage, écrits dans ExecStart : (dest, option).
OPTIONS = (
    ("timeout", "--timeout"),
    ("max_pages", "--max-pages"),
    ("repeat", "--repeat"),
    ("models", "--models"),
    ("page", "--page"),
    ("strict", "--strict"),
)


def nom_unite(unite_odoo):
    """L'unité de préchauffage de l'unité Odoo `unite_odoo`."""
    tige = (
        unite_odoo[: -len(".service")]
        if unite_odoo.endswith(".service")
        else unite_odoo
    )
    return systemd.nom_unite("erplibre-warmup-" + tige.replace("@", "-") + ".service")


def compte_par_defaut(args, plan):
    """Le compte du préchauffage dans `plan.utilisateur` : `--user`, sinon
    le `User=` de l'unité Odoo, sinon root, celui sous lequel systemd lance
    une unité sans `User=` — jamais le compte qui lance ce script."""
    if not getattr(args, "user", None) and not getattr(plan, "user_unite", None):
        plan.utilisateur = "root"


def refuser_root(plan, systeme, modele=None):
    """Refus si le compte de l'unité est root (uid 0) ou inconnu. `modele`
    (marqué par `N_`, paramètre `{user}`) remplace le message du refus
    root, celui du préchauffage par défaut."""
    try:
        uid = systeme.uid(plan.utilisateur)
    except KeyError:
        raise service.Refus(
            service.N_("Unknown account: {user}"), user=plan.utilisateur
        )
    if uid == 0:
        raise service.Refus(
            modele
            or service.N_(
                "The warm-up never runs as root ({user}): give --user with"
                " an unprivileged account, such as the Odoo account."
            ),
            user=plan.utilisateur,
        )


def directive(texte, nom):
    """La valeur de la première directive `nom` d'un texte d'unité, "" sans
    elle."""
    for ligne in texte.splitlines():
        cle, egal, valeur = ligne.strip().partition("=")
        if egal and cle.strip() == nom:
            return valeur.strip()
    return ""


def wanted_by(texte):
    """La valeur de `WantedBy=` d'un texte d'unité, "" sans elle."""
    return directive(texte, "WantedBy")


def refuser_autre_instance(chemin, unite_odoo, marque=MARQUE, nom="WantedBy"):
    """Refus si l'unité marquée `marque` en `chemin` sert une autre unité
    Odoo que `unite_odoo`, lue dans sa directive `nom` : deux unités Odoo
    peuvent donner le même nom (`nom_unite`)."""
    autre = directive(minuterie.texte_unite(chemin, marque), nom)
    if autre and autre != unite_odoo:
        raise service.Refus(
            service.N_("{path} serves another Odoo unit, {unit}: nothing was changed."),
            path=chemin,
            unit=autre,
        )


def choisir_checkout(wd, outil=OUTIL, marque=MARQUE_OUTIL):
    """(checkout, interpréteur) : le dossier de travail de l'unité si son
    `outil` (chemin relatif) porte `marque`, sinon le checkout de ce
    script."""
    chemin = os.path.join(wd or "", outil)
    checkout = wd if wd and minuterie._contient(chemin, marque) else RACINE
    python = os.path.join(checkout, ".venv.erplibre", "bin", "python")
    if not os.path.isfile(python):
        python = PYTHON_SYSTEME
    return checkout, python


def _texte(valeur):
    """Une valeur d'option telle qu'ExecStart la porte."""
    if isinstance(valeur, float) and valeur.is_integer():
        return str(int(valeur))
    if isinstance(valeur, (list, tuple)):
        return ",".join(valeur)
    return str(valeur)


def argv_outil(args, plan, checkout, python, profil_abs=None, avec_cle=False):
    """La commande du préchauffage. En mode profil (`profil_abs`), seuls les
    réglages tapés sont écrits, puis `--profile … --profile-required` ;
    en mode figé, tous ceux qui ne valent pas leur défaut, puis
    `--no-profile`. `--login` seulement `avec_cle`."""
    argv = [
        python,
        os.path.join(checkout, OUTIL),
        "--deep",
        "--local",
        "--service",
        plan.unite,
    ]
    if plan.base:
        argv += ["--database", plan.base]
    application = getattr(args, "profil", None)

    def retenue(dest):
        origine = application.origine(dest) if application else "cli"
        if profil_abs is not None:
            return origine == "cli"
        return origine != "defaut"

    for dest, option in OPTIONS:
        valeur = getattr(args, dest, None)
        if valeur in (None, False, []) or not retenue(dest):
            continue
        if dest == "strict":
            argv.append(option)
        elif dest == "page":
            for chemin in valeur:
                argv += [option, chemin]
        else:
            argv += [option, _texte(valeur)]
    if avec_cle and args.login and (profil_abs is None or retenue("login")):
        argv += ["--login", args.login]
    if profil_abs is not None:
        argv += ["--profile", profil_abs, "--profile-required"]
    else:
        argv.append("--no-profile")
    return argv


def contenu_service(
    plan,
    unite_odoo,
    groupe,
    checkout,
    argv,
    delai,
    timeout,
    lignes=(),
    sleep=SLEEP_PAR_DEFAUT,
):
    """Le texte de l'unité ; `lignes` sont les `LoadCredential*=`."""
    attente = (
        ["ExecStartPre=" + minuterie.ligne_execstart([sleep, str(delai)])]
        if delai
        else []
    )
    return "\n".join(
        [
            MARQUE,
            "[Unit]",
            f"Description=ERPLibre deep cache warm-up after each start of {unite_odoo}",
            f"After={unite_odoo}",
            f"Requisite={unite_odoo}",
            f"PartOf={unite_odoo}",
            "",
            "[Service]",
            "Type=oneshot",
            f"User={plan.utilisateur}",
            f"Group={groupe}",
            "WorkingDirectory=" + checkout.replace("%", "%%"),
            "Nice=10",
            "NoNewPrivileges=yes",
            "PrivateTmp=yes",
            "ProtectSystem=full",
            f"TimeoutStartSec={delai + int(timeout) + MARGE_S}",
        ]
        + attente
        + list(lignes)
        + [
            "ExecStart=" + minuterie.ligne_execstart(argv),
            "",
            "[Install]",
            f"WantedBy={unite_odoo}",
            "",
        ]
    )


def verifier_acces(
    plan,
    checkout,
    python,
    systeme,
    rapport,
    outil=OUTIL,
    avertissement=None,
    refus=None,
):
    """Refus si le compte de l'unité ne peut pas exécuter `python` ou lire
    `outil` (chemin relatif au checkout) par `runuser -u COMPTE -- test`.
    Hors root, rien n'est vérifié et un avertissement le dit.
    `avertissement` (déjà traduit, paramètre `{user}`) et `refus` (marqué
    par `N_`, paramètres `{user}` et `{path}`) remplacent les messages du
    préchauffage."""
    if systeme.euid() != 0:
        rapport.attn(
            (
                avertissement
                or t(
                    "Access of {user} to the warm-up tool: not checked (requires sudo)."
                )
            ).format(user=plan.utilisateur)
        )
        return
    for option, chemin in (
        ("-x", python),
        ("-r", os.path.join(checkout, outil)),
    ):
        code, _sortie = systeme.lanceur(
            ["runuser", "-u", plan.utilisateur, "--", "test", option, chemin],
            30,
        )
        if code != 0:
            raise service.Refus(
                refus
                or service.N_(
                    "{user} cannot use {path}: every warm-up would fail."
                    " Give it access, or install from a checkout it can"
                    " read."
                ),
                user=plan.utilisateur,
                path=chemin,
            )


def choisir_mode(args, plan, systeme, rapport):
    """Le chemin absolu du profil pour le mode profil, ou None pour le mode
    figé ; un ATTN dit pourquoi un profil présent n'est pas relu."""
    application = getattr(args, "profil", None)
    if application is None or not application.actif:
        return None
    chemin = os.path.abspath(application.chemin)
    if minuterie.compte_lit(plan, chemin, systeme) is False:
        rapport.attn(
            t(
                "{user} cannot read the profile {path}: ExecStart holds every"
                " value, and an edit of the profile needs a reinstall."
            ).format(user=plan.utilisateur, path=chemin)
        )
        return None
    return chemin


def _credential_du_profil(args):
    """Ajoute à `args.credential` le chemin absolu `warmup.api_key_file` du
    profil, quand `--credential` ne donne pas déjà la clé."""
    if any(nom == SECRET for nom, _chemin in args.credential or ()):
        return
    application = getattr(args, "profil", None)
    document = getattr(application, "document", None) or {}
    brut = (document.get(GROUPE_OUTIL) or {}).get("api_key_file")
    if isinstance(brut, str) and os.path.isabs(brut):
        args.credential = list(args.credential or ()) + [(SECRET, brut)]


def preparer(args, plan, systeme, rapport):
    """Tout ce que l'installation écrira, vérifié avant d'écrire."""
    unite = nom_unite(plan.unite)
    chemin = systeme.chemin(os.path.join(DOSSIER_UNITES, unite))
    minuterie._refuser_unites_etrangeres([chemin], MARQUE)
    refuser_autre_instance(chemin, plan.unite)
    refuser_root(plan, systeme)
    checkout, python = choisir_checkout(plan.wd)
    if checkout != plan.wd:
        rapport.attn(
            t(
                "The unit's working directory has no {tool} that knows these"
                " options: this checkout is used, {path}."
            ).format(tool=OUTIL, path=checkout)
        )
    try:
        groupe = systeme.groupe(plan.utilisateur)
    except KeyError:
        raise service.Refus(
            service.N_("Unknown account: {user}"), user=plan.utilisateur
        )
    _credential_du_profil(args)
    lignes, a_ranger, a_retirer = minuterie.preparer_credentials(
        args,
        unite,
        chemin,
        systeme,
        rapport,
        groupe_outil=GROUPE_OUTIL,
        marque=MARQUE,
        simulation=not args.apply,
    )
    avec_cle = any(nom == SECRET for nom, *_reste in a_ranger)
    if args.login and not avec_cle:
        rapport.attn(
            t(
                "--login {login} is not written: the unit receives no API key"
                " (give --credential {name}=PATH)."
            ).format(login=args.login, name=SECRET)
        )
    profil_abs = choisir_mode(args, plan, systeme, rapport)
    argv = argv_outil(args, plan, checkout, python, profil_abs, avec_cle)
    try:
        minuterie.ligne_execstart(argv)
    except ValueError as err:
        raise service.Refus(
            service.N_("Control character in an argument: {value}"),
            value=repr(str(err)),
        )
    verifier_acces(plan, checkout, python, systeme, rapport)
    texte = contenu_service(
        plan,
        plan.unite,
        groupe,
        checkout,
        argv,
        args.delay,
        args.timeout,
        lignes,
        shutil.which("sleep") or SLEEP_PAR_DEFAUT,
    )
    return types.SimpleNamespace(
        unite=unite,
        chemin=chemin,
        texte=texte,
        profil=profil_abs,
        credentials=a_ranger,
        credentials_a_retirer=a_retirer,
    )


def confirmer(args, question, demander):
    """True si l'exécution réelle peut écrire : `--yes`, ou « oui » au
    terminal. Une entrée fermée vaut non."""
    if args.yes:
        return True
    try:
        reponse = demander(question + " [y/N] ")
    except EOFError:
        return False
    return reponse.strip().lower() in ("y", "yes", "o", "oui")


def simuler(installation, rapport):
    for (
        nom,
        _final,
        reel,
        stockage,
        _donnees,
        fourni,
    ) in installation.credentials:
        etat = False if fourni else credentials.present(reel)
        if etat:
            note = t("(stored file kept)")
        elif etat is None:
            note = t("(stored file kept if present)")
        else:
            note = t("(provided at installation)")
        rapport.sim(minuterie._commande_credential(stockage, nom, reel) + "  " + note)
    rapport.sim(installation.chemin)
    for ligne in installation.texte.splitlines():
        rapport.texte("      " + ligne)
    minuterie._simuler_retraits(installation.credentials_a_retirer, rapport)
    rapport.sim("systemctl daemon-reload")
    rapport.sim(f"systemctl enable {installation.unite}")
    rapport.ok(t("Simulation finished: nothing was written. Add --apply to install."))
    return CODE_OK


def installer(args, plan, systeme, rapport, demander):
    """Installe (ou simule) l'unité ; rend le code de sortie."""
    try:
        installation = preparer(args, plan, systeme, rapport)
    except service.Refus as err:
        rapport.erreur(err.message(t))
        return CODE_REFUS
    if not args.apply:
        return simuler(installation, rapport)
    if not confirmer(
        args,
        t("Write {unit} and enable it after each start of {service}?").format(
            unit=installation.unite, service=plan.unite
        ),
        demander,
    ):
        rapport.erreur(t("Not confirmed: nothing was written."))
        return CODE_REFUS
    crees = []
    if not minuterie._ranger_credentials(installation, systeme, rapport, crees):
        minuterie._retirer(crees, rapport)
        return CODE_ECHEC
    try:
        minuterie.ecrire_unite(installation.chemin, installation.texte)
    except OSError as err:
        rapport.erreur(
            t("Cannot write {path}: {error}").format(
                path=installation.chemin, error=err
            )
        )
        minuterie._retirer(crees, rapport)
        return CODE_ECHEC
    rapport.ok(t("Written: {path}").format(path=installation.chemin))
    if not minuterie._retirer(
        [reel for reel, _certain in installation.credentials_a_retirer],
        rapport,
    ):
        return CODE_ECHEC
    if not minuterie._systemctl(systeme, rapport, "daemon-reload"):
        return CODE_ECHEC
    if not minuterie._systemctl(systeme, rapport, "enable", installation.unite):
        return CODE_ECHEC
    rapport.ok(
        t("Warm-up installed: {unit} runs after each start of {service}.").format(
            unit=installation.unite, service=plan.unite
        )
    )
    rapport.detail(f"systemctl start {installation.unite}")
    rapport.detail(f"journalctl -u {installation.unite}")
    return CODE_OK


def desinstaller(args, unite_odoo, systeme, rapport, demander):
    """Retire l'unité et ses credentials ; rend le code de sortie."""
    unite = nom_unite(unite_odoo)
    chemin = systeme.chemin(os.path.join(DOSSIER_UNITES, unite))
    try:
        minuterie._refuser_unites_etrangeres([chemin], MARQUE)
        refuser_autre_instance(chemin, systemd.nom_unite(unite_odoo))
    except service.Refus as err:
        rapport.erreur(err.message(t))
        return CODE_REFUS
    a_retirer = minuterie.credentials_de_l_unite(
        unite,
        minuterie.texte_unite(chemin, MARQUE),
        systeme,
        groupe_outil=GROUPE_OUTIL,
    )
    present = os.path.lexists(chemin)
    if not present and not a_retirer:
        rapport.ok(t("Nothing to remove for {unit}.").format(unit=unite))
        return CODE_OK
    if not args.apply:
        if present:
            rapport.sim(f"systemctl disable --now {unite}")
            rapport.sim(service.joindre(["rm", "--", chemin]))
        minuterie._simuler_retraits(a_retirer, rapport)
        if present:
            rapport.sim("systemctl daemon-reload")
        rapport.ok(
            t("Simulation finished: nothing was written. Add --apply to remove.")
        )
        return CODE_OK
    if not confirmer(
        args,
        t("Remove {unit} and its credentials?").format(unit=unite),
        demander,
    ):
        rapport.erreur(t("Not confirmed: nothing was written."))
        return CODE_REFUS
    code = CODE_OK
    if present and not minuterie._systemctl(
        systeme, rapport, "disable", "--now", unite
    ):
        code = CODE_ECHEC
    retirer = ([chemin] if present else []) + [reel for reel, _c in a_retirer]
    if not minuterie._retirer(retirer, rapport):
        code = CODE_ECHEC
    if present and not minuterie._systemctl(systeme, rapport, "daemon-reload"):
        code = CODE_ECHEC
    return code


def _delai(valeur):
    try:
        nombre = int(valeur)
    except ValueError:
        nombre = -1
    if not 0 <= nombre <= DELAI_MAX:
        raise argparse.ArgumentTypeError(
            t("expected an integer from {minimum} to {maximum}: {value}").format(
                minimum=0, maximum=DELAI_MAX, value=valeur
            )
        )
    return nombre


def construire_parseur():
    """Le parser de la ligne de commande, sans rien analyser ni lancer : le
    catalogue des réglages en tire les métadonnées des options."""
    types_ = service.types_argparse(t)
    parser = argparse.ArgumentParser(
        description=t(
            "Install or remove the deep cache warm-up run after each start of"
            " an Odoo unit: a separate systemd unit run as the unit's account."
            " Simulation unless --apply."
        )
    )
    parser.add_argument(
        "--apply",
        action="store_true",
        help=t("Write the unit (requires sudo), after a confirmation."),
    )
    parser.add_argument(
        "--yes",
        action="store_true",
        help=t("With --apply: do not ask for confirmation."),
    )
    parser.add_argument(
        "--remove",
        action="store_true",
        help=t("Stop and remove the warm-up unit and its credentials."),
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
        "--db",
        type=types_.base,
        help=t("Database; default: -d of the unit, else db_name."),
    )
    parser.add_argument(
        "--odoo-conf",
        help=t("Odoo configuration file; default: the one the unit reads."),
    )
    parser.add_argument(
        "--user",
        type=types_.utilisateur,
        help=t("Account running the warm-up; default: User= of the unit."),
    )
    parser.add_argument(
        "--delay",
        type=_delai,
        default=DELAI,
        help=t(
            "Seconds to wait after the start of Odoo before the warm-up;"
            " default: {value}, 0 for none."
        ).format(value=DELAI),
    )
    parser.add_argument(
        "--timeout",
        type=float,
        default=warmup_http.DELAI_TOTAL,
        help=t("Seconds to wait for the first answer; default: {n}.").format(
            n=int(warmup_http.DELAI_TOTAL)
        ),
    )
    parser.add_argument(
        "--max-pages",
        type=warmup_http._entier_entre(1, 1000),
        default=warmup_http.PAGES_MAX,
        help=t("With --deep: pages taken from the sitemap; default: {n}.").format(
            n=warmup_http.PAGES_MAX
        ),
    )
    parser.add_argument(
        "--repeat",
        type=warmup_http._entier_entre(1, warmup_http.REPETITIONS_MAX),
        help=t(
            "With --deep: parallel lanes, each with its own session, to reach"
            " several workers; default: half the workers, at least 2, at most"
            " the workers (1 when threaded or unknown), at most {n}."
        ).format(n=warmup_http.REPETITIONS_MAX),
    )
    parser.add_argument(
        "--models",
        type=warmup_http._modeles,
        default=warmup_http.MODELES_PAR_DEFAUT,
        help=t(
            "With --login: models whose views are loaded, commas; default: {models}."
        ).format(models=",".join(warmup_http.MODELES_PAR_DEFAUT)),
    )
    parser.add_argument(
        "--page",
        action="append",
        type=warmup_http._page,
        metavar="PATH",
        help=t(
            "With --deep: extra page to warm up, after / and before the"
            " sitemap; repeatable."
        ),
    )
    parser.add_argument(
        "--login",
        help=t("With --deep: Odoo login for the read-only view warm-up."),
    )
    parser.add_argument(
        "--strict",
        action="store_true",
        help=t("With --deep: exit 1 when a request failed."),
    )
    parser.add_argument(
        "--credential",
        action="append",
        type=minuterie.type_credential,
        metavar="NAME=PATH",
        help=t(
            "Secret NAME of the warm-up, read by root from the file PATH and"
            " stored as a systemd credential of the unit, never on a command"
            " line; repeatable."
        ),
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
    `parser.error` (code 2) : `--yes` sans `--apply`, un `--credential` qui
    ne nomme pas, une seule fois, le secret du préchauffage."""
    if args.yes and not args.apply:
        parser.error(t("--yes goes with --apply."))
    vus = set()
    connus = minuterie.secrets_outil(GROUPE_OUTIL)
    for nom, _chemin in args.credential or ():
        if nom not in connus:
            parser.error(
                t(
                    "--credential {name}: not a secret of the warm-up (known: {names})."
                ).format(name=nom, names=", ".join(sorted(connus)) or "-")
            )
        if nom in vus:
            parser.error(t("--credential {name} is given twice.").format(name=nom))
        vus.add(nom)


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


def main(argv=None, systeme=None, rapport=None, demander=input):
    args = analyser(
        argv,
        lanceur=systeme.lanceur if systeme is not None else systemd.lancer,
    )
    systeme = systeme or minuterie.Systeme(verbeux=args.verbose, racine=args.root)
    rapport = rapport or report.Rapport()
    if args.apply and systeme.euid() != 0:
        rapport.erreur(t("Root is required (sudo) with --apply."))
        return CODE_REFUS
    if args.remove and args.service:
        profil.afficher(args.profil, rapport, t)
        return desinstaller(args, args.service, systeme, rapport, demander)
    plan = types.SimpleNamespace()
    try:
        service.detecter_instance(args, systeme, RACINE, plan)
    except service.Refus as err:
        rapport.erreur(err.message(t))
        return CODE_REFUS
    compte_par_defaut(args, plan)
    origine_base = profil.origine_affichee(args.profil, "db", plan.origine_base, t)
    rapport.champ(t("Service"), plan.unite)
    rapport.champ(t("Account"), plan.utilisateur)
    rapport.champ(t("Database"), f"{plan.base} ({origine_base})")
    profil.afficher(args.profil, rapport, t)
    if args.remove:
        return desinstaller(args, plan.unite, systeme, rapport, demander)
    return installer(args, plan, systeme, rapport, demander)


if __name__ == "__main__":
    sys.exit(main())
