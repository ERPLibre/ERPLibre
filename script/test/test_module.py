#!/usr/bin/env python3
# © 2021-2026 TechnoLibre (http://www.technolibre.ca)
# License AGPL-3.0 or later (http://www.gnu.org/licenses/agpl)
"""Lancer les tests d'UN module Odoo sur une base jetable.

    test_module.py MODULE [--db BASE] [--extra m1,m2] [--keep] [--coverage]
                   [--mode update|install] [--test-tags SPEC] [--test-file F]
                   [--log-level NIVEAU] [--log-handler PREFIXE:NIVEAU ...]
                   [--without-demo all|m1,m2] [--screenshots DOSSIER]
                   [--screencasts DOSSIER] [--failure-retries N]
                   [--max-failed-tests N] [--browser-bin CHEMIN]
                   [--http-port PORT] [-- OPTIONS_ODOO ...]

Sans MODULE, au terminal, un formulaire Textual (test_module_tui.py) pose
chaque option, préremplie de celles de la ligne de commande ; hors
terminal, l'usage et un exemple complet s'impriment, et le code de sortie
vaut 2.

La chaîne, dans l'ordre, chaque sortie à l'écran au fil de l'eau :

1. db_restore.py --database BASE : la base, supprimée d'abord si elle
   existe ;
2. install_addons.sh BASE MODULE[,extra] : en mode « update », le module
   et les extras ; en mode « install », les extras seulement, et l'étape
   saute sans extra ;
3. test.sh -d BASE -u MODULE (ou -i en mode « install ») et les options de
   test ; test.sh ajoute --test-enable, --stop-after-init et --workers 0.
   --http-port vaut un port libre quand il n'est pas donné : Odoo ouvre
   HTTP pour ses tests malgré --no-http ;
4. sauf --keep, db_drop.py --yes --if-exists BASE, même après un échec
   ou un Ctrl+C, dès que l'étape 1 a commencé.

Avant l'étape 1, un mot de passe maître autre que « admin » est lu dans
MASTER_PWD, ou demandé une fois au terminal, puis exporté : la
restauration et la suppression le reprennent sans question.

Le code de sortie est celui de l'étape qui a échoué, sinon celui des
tests ; 2 pour un refus avant toute étape (base servie par une instance,
PostgreSQL muet, mot de passe maître impossible à demander, argument
invalide), 130 pour un formulaire annulé ou un Ctrl+C. Une étape
interrompue arrête la chaîne même quand l'enfant sort en 0 : Odoo 18
sort en 0 sur un second Ctrl+C (« Forced shutdown »).

Les options passent telles quelles à Odoo 18 (odoo/tools/config.py),
sauf --test-file : test.sh ajoute --test-enable, qui ferait tourner
toute la suite du module en plus du fichier ; sans --test-tags,
« --test-tags=-* » n'en sélectionne aucun autre, comme « odoo-bin
--test-file » seul. Trois options passent par l'environnement, où Odoo
les lit (odoo/tests/common.py et result.py) : --failure-retries
(ODOO_TEST_FAILURE_RETRIES), --max-failed-tests
(ODOO_TEST_MAX_FAILED_TESTS) et --browser-bin (ODOO_BROWSER_BIN).
"""

import argparse
import os
import re
import shlex
import socket
import sys

RACINE = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
if RACINE not in sys.path:
    # APPEND : lancé comme script, sys.path[0] est script/test, qui doit
    # garder la priorité sur la racine.
    sys.path.append(RACINE)

try:
    from script.todo.todo_i18n import t
except Exception:  # pragma: no cover - repli si i18n indisponible

    def t(key: str) -> str:
        return key


COMMANDE = "script/test/test_module.py"
PYTHON_ERPLIBRE = ".venv.erplibre/bin/python"

EXIT_REFUS = 2
EXIT_ANNULE = 130

# Les niveaux qu'accepte « --log-level » d'Odoo 18, dans son ordre.
NIVEAUX_LOG = (
    "info",
    "debug_rpc",
    "warn",
    "test",
    "critical",
    "runbot",
    "debug_sql",
    "error",
    "debug",
    "debug_rpc_answer",
    "notset",
)
NIVEAU_DEFAUT = "test"

# « update » : le module s'installe à l'étape 2, ses tests tournent à sa
# mise à jour (-u), qui met aussi à jour, et teste, les modules installés
# qui en dépendent. « install » : ses tests tournent pendant son
# installation (-i), sur une base qui ne l'a jamais eu.
MODES = ("update", "install")

# Les options lues par Odoo dans l'environnement : (attribut, variable).
VARIABLES_ODOO = (
    ("failure_retries", "ODOO_TEST_FAILURE_RETRIES"),
    ("max_failed_tests", "ODOO_TEST_MAX_FAILED_TESTS"),
    ("browser_bin", "ODOO_BROWSER_BIN"),
)

# Les options à une valeur, dans l'ordre où « argv_de » les écrit, et
# celles dont la valeur par défaut ne s'écrit pas.
OPTIONS_TEXTE = (
    "db",
    "extra",
    "mode",
    "test_tags",
    "test_file",
    "log_level",
    "without_demo",
    "screenshots",
    "screencasts",
    "failure_retries",
    "max_failed_tests",
    "browser_bin",
    "http_port",
)
DEFAUTS = {"mode": "update", "log_level": NIVEAU_DEFAUT}

# Un nom de module Odoo est un identifiant Python ; un nom de base suit la
# règle de « db_name » d'Odoo (odoo/service/db.py).
MOTIF_MODULE = re.compile(r"^[A-Za-z0-9_]+$")
MOTIF_BASE = re.compile(r"^[a-zA-Z0-9][a-zA-Z0-9_.-]+$")

# La syntaxe d'un filtre de « --test-tags », pour l'aide de la ligne de
# commande et du formulaire.
AIDE_TAGS = (
    "[-][tag][/module][:class][.method], comma-separated. '-' excludes; a"
    " missing tag means 'standard' (include) or '*' (exclude). Example:"
    " /my_module,:TestSale.test_confirm,-slow. Empty: the standard tests of"
    " every updated module, those that depend on the module included."
)

# Ce que fait « --test-file », pour l'aide de la ligne de commande et du
# formulaire.
AIDE_FICHIER = (
    "Python test file: only its tests run, as with odoo-bin --test-file."
    " With --test-tags, the selected tests run too, and those of the file"
    " may run twice."
)

# Le filtre qui ne sélectionne aucun test : « * » exclu, rien d'inclus
# que « standard », que l'exclusion retire aussi (odoo/tests/tag_selector.py).
AUCUN_TAG = "-*"
# Le manifeste d'un module : « __openerp__.py » jusqu'à Odoo 9.
MANIFESTES = ("__manifest__.py", "__openerp__.py")

EXEMPLE = (
    f"{PYTHON_ERPLIBRE} {COMMANDE} my_module --db test_my_module"
    " --test-tags /my_module --log-level test --keep"
)


def _module(valeur):
    if not MOTIF_MODULE.match(valeur):
        raise argparse.ArgumentTypeError(f"invalid module name: {valeur!r}")
    return valeur


def _liste_modules(valeur):
    noms = [nom.strip() for nom in valeur.split(",") if nom.strip()]
    for nom in noms:
        _module(nom)
    return ",".join(noms)


def _base(valeur):
    if not MOTIF_BASE.match(valeur):
        raise argparse.ArgumentTypeError(f"invalid database name: {valeur!r}")
    return valeur


def _entier_positif(valeur):
    try:
        nombre = int(valeur)
    except ValueError:
        raise argparse.ArgumentTypeError(f"not an integer: {valeur!r}") from None
    if nombre < 0:
        raise argparse.ArgumentTypeError(f"negative: {valeur!r}")
    return nombre


def construire_parser():
    parser = argparse.ArgumentParser(
        prog=COMMANDE,
        formatter_class=argparse.RawDescriptionHelpFormatter,
        description="""\
Run the tests of ONE Odoo module on a disposable database: db_restore.py,
install_addons.sh, test.sh, then db_drop.py unless --keep. Without MODULE,
on a terminal, a form asks for every option. Options after -- go to Odoo
as is. A master password other than admin is read from MASTER_PWD, or
asked once. Exit code: the failed step's, else the tests'; 2 refused, 130
cancelled (Ctrl+C).
""",
        epilog=f"Example:\n    {EXEMPLE}\n",
    )
    parser.add_argument("module", nargs="?", type=_module, help="Module to test.")
    parser.add_argument(
        "--db",
        type=_base,
        help="Disposable database, dropped first if it exists. Default: test_MODULE.",
    )
    parser.add_argument(
        "--extra", type=_liste_modules, default="", help="Extra modules: m1,m2."
    )
    parser.add_argument(
        "--keep", action="store_true", help="Keep the database after the tests."
    )
    parser.add_argument(
        "--coverage", action="store_true", help="Run Odoo under coverage."
    )
    parser.add_argument(
        "--mode",
        choices=MODES,
        default="update",
        help=(
            "update: install the module, then test it with -u (default)."
            " install: test it while it installs, with -i."
        ),
    )
    parser.add_argument(
        "-t",
        "--test-tags",
        default="",
        help=AIDE_TAGS + " A value that starts with '-' is written --test-tags=-tag.",
    )
    parser.add_argument("--test-file", default="", help=AIDE_FICHIER)
    parser.add_argument(
        "--log-level",
        choices=NIVEAUX_LOG,
        default=NIVEAU_DEFAUT,
        help="Odoo log level.",
    )
    parser.add_argument(
        "--log-handler",
        action="append",
        default=[],
        metavar="PREFIX:LEVEL",
        help="Repeatable, e.g. odoo.sql_db:DEBUG.",
    )
    parser.add_argument(
        "--without-demo",
        default="",
        help="No demo data for these modules (m1,m2 or all), installed by the run.",
    )
    parser.add_argument(
        "--screenshots", default="", metavar="DIR", help="Browser test screenshots."
    )
    parser.add_argument(
        "--screencasts", default="", metavar="DIR", help="Browser test screencasts."
    )
    parser.add_argument(
        "--failure-retries",
        type=_entier_positif,
        default=0,
        metavar="N",
        help="Run a failed test again, up to N times.",
    )
    parser.add_argument(
        "--max-failed-tests",
        type=_entier_positif,
        default=0,
        metavar="N",
        help="Stop after N failed tests (0: never).",
    )
    parser.add_argument(
        "--browser-bin", default="", metavar="PATH", help="Chrome for browser tests."
    )
    parser.add_argument(
        "--http-port",
        type=_entier_positif,
        default=0,
        metavar="PORT",
        help="HTTP port of the test run. Default: a free port, drawn at launch.",
    )
    return parser


def separer(argv):
    """(options du script, options d'Odoo) : ce qui suit « -- » va à Odoo."""
    argv = list(argv)
    if "--" in argv:
        rang = argv.index("--")
        return argv[:rang], argv[rang + 1 :]
    return argv, []


def lire(argv, parser=None):
    """La configuration de `argv` ; `odoo_args` porte ce qui suit « -- ».

    Les chemins deviennent absolus : la chaîne tourne depuis la racine du
    dépôt, et un chemin relatif se lit depuis le dossier de l'appelant.
    """
    parser = parser or construire_parser()
    propres, odoo_args = separer(argv)
    config = parser.parse_args(propres)
    config.odoo_args = odoo_args
    for champ in ("test_file", "screenshots", "screencasts", "browser_bin"):
        valeur = getattr(config, champ)
        if valeur:
            setattr(config, champ, os.path.abspath(os.path.expanduser(valeur)))
    return config


def base_de(config):
    return config.db or f"test_{config.module}"


def modules_a_installer(config):
    """Ce qu'installe l'étape 2, ou None quand elle n'a rien à faire."""
    if config.mode == "install":
        return config.extra or None
    return ",".join(filter(None, (config.module, config.extra)))


def option_connue(option, racine=RACINE):
    """Vrai si l'Odoo actif de `racine` déclare `option`, lu dans son
    tools/config.py comme le fait odoo_bin.sh (« --test-tags » n'existe que
    depuis Odoo 12). Vrai aussi quand ce fichier est illisible : rien ne
    permet alors de refuser l'option."""
    try:
        with open(os.path.join(racine, ".odoo-version"), encoding="utf-8") as f:
            coeur = os.path.join(racine, f"odoo{f.read().strip()}", "odoo")
    except OSError:
        return True
    for paquet in ("openerp", "odoo"):
        chemin = os.path.join(coeur, paquet, "tools", "config.py")
        try:
            with open(chemin, encoding="utf-8", errors="replace") as f:
                texte = f.read()
        except OSError:
            continue
        return re.search(rf"[\"']{re.escape(option)}[\"']", texte) is not None
    return True


def options_odoo(config, racine=RACINE):
    """Les options de test passées à test.sh, après -d et -u/-i.

    Sur un Odoo sans « --test-tags » (avant 12), le filtre qui écarte la
    suite du module devant --test-file n'est pas ajouté : l'option y est
    refusée, et test.sh y lance alors toute la suite au chargement."""
    options = [f"--log-level={config.log_level}"]
    if config.test_tags:
        options += ["--test-tags", config.test_tags]
    if config.test_file:
        options += ["--test-file", config.test_file]
        if not config.test_tags and option_connue("--test-tags", racine):
            # --test-enable, qu'ajoute test.sh, vaut « +standard » : toute
            # la suite du module tournerait au chargement, puis celle du
            # fichier, que « load_test_file_py » lance sans filtre.
            options.append(f"--test-tags={AUCUN_TAG}")
    for handler in config.log_handler:
        options += ["--log-handler", handler]
    if config.without_demo:
        options += ["--without-demo", config.without_demo]
    if config.screenshots:
        options += ["--screenshots", config.screenshots]
    if config.screencasts:
        options += ["--screencasts", config.screencasts]
    if config.http_port:
        options.append(f"--http-port={config.http_port}")
    return options + list(config.odoo_args)


def environnement_tests(config):
    """Les variables ajoutées à l'environnement de test.sh."""
    env = {}
    if config.coverage:
        env["ODOO_MODE_COVERAGE"] = "true"
    for champ, variable in VARIABLES_ODOO:
        valeur = getattr(config, champ)
        if valeur:
            env[variable] = str(valeur)
    return env


def etapes(config, python=None):
    """[(titre, argv, env ajouté)] de la chaîne, sans la suppression finale.

    `python` lance les scripts Python du dépôt : l'interpréteur courant,
    et non le « python3 » du PATH, qui peut ne pas être celui du venv.
    """
    python = python or sys.executable
    base = base_de(config)
    lst = [
        (
            f"{t('Creating temporary database')} {base!r}",
            [python, "script/database/db_restore.py", "--database", base],
            {},
        )
    ]
    modules = modules_a_installer(config)
    if modules:
        lst.append(
            (
                f"{t('Installing modules')}: {modules}",
                ["./script/addons/install_addons.sh", base, modules],
                {},
            )
        )
    drapeau = "-i" if config.mode == "install" else "-u"
    lst.append(
        (
            f"{t('Running tests')}: {config.module}",
            ["./test.sh", "-d", base, drapeau, config.module, *options_odoo(config)],
            environnement_tests(config),
        )
    )
    return lst


def commande_suppression(config, python=None):
    python = python or sys.executable
    return [
        python,
        "script/database/db_drop.py",
        "--yes",
        "--if-exists",
        base_de(config),
    ]


def argv_de(config):
    """La ligne de commande qui redonne `config` : ce que le formulaire
    imprime avant de lancer, pour qu'on puisse la rejouer sans lui.

    Chaque valeur s'écrit « --option=valeur » : un filtre de tags commence
    souvent par « - », qu'argparse lirait sinon comme une option.
    """
    argv = [config.module]
    for option in OPTIONS_TEXTE:
        valeur = getattr(config, option)
        if valeur and valeur != DEFAUTS.get(option):
            argv.append(f"--{option.replace('_', '-')}={valeur}")
    for handler in config.log_handler:
        argv.append(f"--log-handler={handler}")
    for drapeau in ("coverage", "keep"):
        if getattr(config, drapeau):
            argv.append(f"--{drapeau}")
    if config.odoo_args:
        argv += ["--", *config.odoo_args]
    return argv


def modules_disponibles(racine=RACINE):
    """Les modules de l'addons_path de la configuration d'Odoo, triés : un
    dossier qui porte un manifeste (MANIFESTES). Vide quand la configuration
    manque ; un chemin relatif se lit depuis `racine`, comme Odoo le lit
    depuis la racine où run.sh le lance."""
    from script.database import pg_connexion

    options = pg_connexion.options(pg_connexion.chemin_config(racine))
    noms = set()
    for chemin in str(options.get("addons_path", "")).split(","):
        chemin = os.path.join(racine, chemin.strip()) if chemin.strip() else ""
        if not os.path.isdir(chemin):
            continue
        for nom in os.listdir(chemin):
            if any(os.path.isfile(os.path.join(chemin, nom, m)) for m in MANIFESTES):
                noms.add(nom)
    return sorted(noms)


def port_libre():
    """Un port TCP libre sur 127.0.0.1 au moment du tirage.

    Odoo ouvre son serveur HTTP dès que les tests sont actifs, même avec
    --no-http, pour les HttpCase : sur le port de config.conf, il
    échouerait à côté d'une instance qui l'écoute déjà. Le système ne
    rend qu'un port que personne n'écoute.
    """
    with socket.socket() as sonde:
        sonde.bind(("127.0.0.1", 0))
        return sonde.getsockname()[1]


def base_servie(base):
    """Le nombre de sessions connectées à `base` quand elle existe, 0
    quand elle n'existe pas, None quand PostgreSQL ne répond pas.

    L'étape 1 supprime une base existante par « db drop » d'Odoo, qui
    termine ses connexions : une base qu'une instance sert serait coupée.
    """
    from script.database import db_drop, db_restore

    existe = db_restore.base_existe(base)
    if not existe:
        return None if existe is None else 0
    return db_drop.connexions_ouvertes(base)


def lancer(argv, env_ajoute=None, run=None):
    """Lancer `argv` sur le terminal, sortie à l'écran ; rend son code.

    Par « attendre_jusqu_au_bout » : le Ctrl+C du terminal atteint aussi
    Odoo, qui s'arrête lui-même, là où subprocess.run le tuerait par
    SIGKILL un quart de seconde plus tard, connexions ouvertes. La
    suppression de la base suit alors un Odoo déjà sorti. `run` remplace
    le lanceur dans les tests.

    Lève KeyboardInterrupt, une fois l'enfant sorti, quand un Ctrl+C est
    tombé pendant l'attente : son code ne le dit pas (-2 tué par le
    signal, 0 après le second Ctrl+C d'Odoo).
    """
    if run is None:
        from script.todo.todo_journal import attendre_jusqu_au_bout as run
    env = dict(os.environ)
    env.update(env_ajoute or {})
    fini = run(argv, env=env)
    if getattr(fini, "interrompu", False):
        raise KeyboardInterrupt
    return fini.returncode


def mot_de_passe(config):
    """None quand MASTER_PWD est posé pour les étapes, ou inutile ; sinon
    le code de sortie. Voir « mot_de_passe_maitre » de db_drop."""
    from script.database import db_drop

    if config.keep:
        annonce = t(
            "Odoo's master password (admin_passwd) is needed to restore {name}."
        )
    else:
        annonce = t(
            "Odoo's master password (admin_passwd) is needed to restore, then"
            " drop, {name}."
        )
    commande = shlex.join([PYTHON_ERPLIBRE, COMMANDE, *argv_de(config)])
    return db_drop.mot_de_passe_maitre(annonce.format(name=base_de(config)), commande)


def executer(config, run=None, python=None):
    """Toute la chaîne ; rend le code de sortie du script. Sans
    --http-port, un port libre est tiré ici, juste avant de lancer.

    Un Ctrl+C arrête la chaîne : les étapes suivantes ne partent pas, la
    suppression a lieu sauf --keep, et le code vaut 130.
    """
    base = base_de(config)
    servie = base_servie(base)
    if servie is None:
        # L'étape 1 supprimerait la base par Odoo, qui n'a pas besoin de
        # psql : une base servie serait coupée sans que rien ne l'ait vu.
        print(
            "⛔ "
            + t(
                "PostgreSQL does not answer: cannot check whether an instance"
                " serves {name}. Check that psql is installed and that"
                " PostgreSQL answers with the settings of config.conf."
            ).format(name=base)
        )
        return EXIT_REFUS
    if servie:
        print(
            "⛔ "
            + t(
                "{name}: {count} session(s) connected. Restoring drops it and"
                " terminates them: stop the instance that serves it, or choose"
                " another --db."
            ).format(name=base, count=servie)
        )
        return EXIT_REFUS
    try:
        refus = mot_de_passe(config)
    except KeyboardInterrupt:
        print(f"\n{t('Cancelled.')}")
        return EXIT_ANNULE
    if refus is not None:
        return refus
    if not config.http_port:
        config.http_port = port_libre()
    code = 0
    try:
        for titre, argv, env_ajoute in etapes(config, python):
            print(f"\n--- {titre} ---", flush=True)
            code = lancer(argv, env_ajoute, run)
            if code:
                break
    except KeyboardInterrupt:
        code = EXIT_ANNULE
    finally:
        if nettoyer(config, run, python):
            code = EXIT_ANNULE
    if code == 0:
        print(f"\n✅ {t('Tests completed successfully!')}")
    elif code == EXIT_ANNULE:
        print(f"\n⛔ {t('Cancelled.')}")
    else:
        print(f"\n❌ {t('Tests failed with return code')} {code}")
    return code


def nettoyer(config, run=None, python=None):
    """Supprimer la base, sauf --keep ; True quand un Ctrl+C a interrompu
    la suppression. Un échec est dit, il ne change pas le code de sortie
    des tests."""
    base = base_de(config)
    if config.keep:
        print(f"\n{t('Database kept')}: {base}")
        return False
    print(f"\n--- {t('Cleaning up temporary database')} {base!r} ---", flush=True)
    commande = commande_suppression(config, python)
    interrompu = False
    try:
        echec = lancer(commande, run=run)
    except KeyboardInterrupt:
        echec = interrompu = True
    if echec:
        print(
            "⚠️ "
            + t("The database was not dropped. To drop it, type:")
            + f"\n  {shlex.join(commande)}",
            file=sys.stderr,
        )
    return interrompu


def est_terminal():
    return sys.stdin.isatty() and sys.stdout.isatty()


def sans_terminal(parser):
    """L'usage et un exemple complet : sans terminal, personne ne remplit
    le formulaire, et rien n'est demandé."""
    print(t("No module given and no terminal for the form."), file=sys.stderr)
    parser.print_usage(sys.stderr)
    print(f"{t('Example:')}\n  {EXEMPLE}", file=sys.stderr)
    return EXIT_REFUS


def formulaire(config):
    """La configuration remplie au formulaire, ou None sur annulation.

    L'écran est importé ici, après le test du terminal : la ligne de
    commande n'a pas besoin de Textual, que seul .venv.erplibre porte.
    """
    from script.todo import textual_setup

    if not textual_setup.ensure():
        return None
    from script.test import test_module_tui

    argv = test_module_tui.run_tui(config)
    if argv is None:
        return None
    return lire(argv)


def main(argv=None, terminal=None, remplir=None):
    parser = construire_parser()
    argv = sys.argv[1:] if argv is None else argv
    config = lire(argv, parser)
    if not config.module:
        if not (est_terminal() if terminal is None else terminal):
            return sans_terminal(parser)
        config = (remplir or formulaire)(config)
        if config is None:
            print(t("Cancelled."))
            return EXIT_ANNULE
        print(f"{t('Command:')} {shlex.join([COMMANDE, *argv_de(config)])}")
    if config.test_tags and not option_connue("--test-tags"):
        print(f"❌ {t('--test-tags needs Odoo 12 or later.')}", file=sys.stderr)
        return EXIT_REFUS
    # Depuis la racine : test.sh, run.sh et config.conf s'y trouvent.
    os.chdir(RACINE)
    return executer(config)


if __name__ == "__main__":
    sys.exit(main())
