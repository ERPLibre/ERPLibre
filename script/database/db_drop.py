#!/usr/bin/env python3
# © 2021-2026 TechnoLibre (http://www.technolibre.ca)
# License AGPL-3.0 or later (http://www.gnu.org/licenses/agpl)
"""Supprimer une ou plusieurs bases Odoo nommées, avec leur filestore.

    db_drop.py NOM [NOM...] [--if-exists] [--yes] [--force]

Chaque nom passe trois contrôles, et TOUS les noms les passent avant
qu'une seule base ne soit supprimée :

- l'existence, lue dans « pg_database » par « base_existe » de
  db_restore : un nom absent est une erreur, sauf avec --if-exists ;
- les connexions ouvertes, lues dans « pg_stat_activity » : la commande
  « db drop » d'Odoo TERMINE les connexions d'une base avant de la
  supprimer, et couperait donc l'instance qui la sert. --force passe
  outre ;
- la confirmation : une question au terminal, ou --yes. Sans terminal et
  sans --yes, le refus imprime la commande à taper.

Un « admin_passwd » autre que « admin » se lit dans MASTER_PWD quand il y
est exporté et qu'Odoo l'accepte ; sinon il est demandé au terminal, et
sans terminal le refus imprime les commandes à taper.

La suppression passe par « ./odoo_bin.sh db drop », qui retire aussi le
filestore, que PostgreSQL ne connaît pas ; le traducteur
odoo_db_legacy.py la porte vers les anciens cœurs d'Odoo. « base_existe »
vérifie ensuite que la base a disparu : la commande d'Odoo sort en zéro
sans rien faire sur une base que son rôle ne liste pas.

Codes de sortie : 0 fait, ou rien à faire avec --if-exists ; 1 échec
(PostgreSQL ne répond pas, nom absent, suppression échouée ou sans
effet, mot de passe maître abandonné) ; 2 refus (connexions ouvertes,
confirmation refusée ou impossible, mot de passe maître impossible à
demander), et alors rien n'est supprimé.
"""

import argparse
import logging
import os
import shlex
import sys

RACINE = os.path.normpath(os.path.join(os.path.dirname(__file__), "..", ".."))
sys.path.append(RACINE)

from script.database import db_restore  # noqa: E402
from script.todo import auto_ask  # noqa: E402

try:
    from script.todo.todo_i18n import t
except Exception:  # pragma: no cover - repli si i18n indisponible

    def t(key: str) -> str:
        return key


ARG_BASE = "./odoo_bin.sh db"
COMMANDE = "./script/database/db_drop.py"

EXIT_OK = 0
EXIT_ECHEC = 1
EXIT_REFUS = 2

# Les connexions des AUTRES sessions sur la base nommée. « psql » se
# connecte à « postgres » et ne compte donc pas ; « pg_backend_pid() »
# l'écarte de toute façon. Tout rôle voit « datname » de chaque session,
# même quand PostgreSQL lui en masque la requête.
SQL_CONNEXIONS = (
    "select count(*) from pg_stat_activity"
    " where datname = :'nom' and pid <> pg_backend_pid()"
)

# Les réponses qui valent « oui » à la confirmation, dans les deux langues.
OUI = ("y", "yes", "o", "oui")


def get_config(argv=None):
    parser = argparse.ArgumentParser(
        formatter_class=argparse.RawDescriptionHelpFormatter,
        description="""\
Drop one or several named Odoo databases, filestore included, through
./odoo_bin.sh db drop. Every name is checked before any is dropped: it
exists, no session is connected to it, and the drop is confirmed.

Exit code: 0 done, 1 failure, 2 refused (nothing dropped).
""",
        epilog="""\
Example:
    ./script/database/db_drop.py test_my_module --if-exists --yes
""",
    )
    parser.add_argument("names", nargs="+", metavar="NAME", help="Database to drop.")
    parser.add_argument(
        "--if-exists",
        action="store_true",
        help="A missing database is not an error: nothing to do for it.",
    )
    parser.add_argument(
        "--yes",
        action="store_true",
        help=(
            "Do not ask for confirmation. Required without a terminal, where a"
            " master password other than admin must also be exported in"
            " MASTER_PWD."
        ),
    )
    parser.add_argument(
        "--force",
        action="store_true",
        help=(
            "Drop even when sessions are connected: Odoo terminates them,"
            " which cuts the instance serving the database."
        ),
    )
    return parser.parse_args(argv)


def connexions_ouvertes(nom):
    """Le nombre de sessions connectées à `nom`, ou None sans réponse.

    Le nom passe en variable de « psql » par « interroger », jamais collé
    dans la requête.
    """
    reponse = db_restore.interroger("postgres", SQL_CONNEXIONS, nom=nom)
    if reponse is None:
        return None
    try:
        return int(reponse)
    except ValueError:
        return None


def commande_confirmee(config):
    """La commande à taper pour supprimer sans question : les mêmes noms
    et les mêmes options, plus --yes."""
    argv = [COMMANDE, *config.names]
    if config.if_exists:
        argv.append("--if-exists")
    if config.force:
        argv.append("--force")
    argv.append("--yes")
    return shlex.join(argv)


def controler(config):
    """(noms à supprimer, code) — code None quand tout est accepté.

    S'arrête au premier nom refusé : un refus n'en laisse supprimer aucun.
    """
    a_supprimer = []
    for nom in config.names:
        existe = db_restore.base_existe(nom)
        if existe is None:
            print(
                "❌ "
                + t("PostgreSQL does not answer: cannot check {name}.").format(name=nom)
            )
            return [], EXIT_ECHEC
        if not existe:
            if config.if_exists:
                print(t("{name}: no such database, nothing to do.").format(name=nom))
                continue
            print(
                "❌ "
                + t("{name}: no such database (add --if-exists to accept it).").format(
                    name=nom
                )
            )
            return [], EXIT_ECHEC
        nombre = connexions_ouvertes(nom)
        if nombre is None:
            print(
                "❌ "
                + t("PostgreSQL does not answer: cannot check {name}.").format(name=nom)
            )
            return [], EXIT_ECHEC
        if nombre and not config.force:
            print(
                "⛔ "
                + t(
                    "{name}: {count} session(s) connected. Odoo's drop terminates"
                    " them: stop the instance that serves {name}, then run the command"
                    " again, or add --force."
                ).format(name=nom, count=nombre)
            )
            return [], EXIT_REFUS
        if nombre:
            print(
                "⚠️ "
                + t(
                    "{name}: {count} session(s) connected, terminated by --force."
                ).format(name=nom, count=nombre)
            )
        a_supprimer.append(nom)
    return a_supprimer, None


def est_terminal():
    """Une question n'a de sens que si quelqu'un la lit et peut répondre."""
    return sys.stdin.isatty() and sys.stdout.isatty()


def confirmer(config, noms):
    """True quand la suppression de `noms` est acceptée.

    --yes répond à la place de l'opérateur. Sans terminal, rien ne peut
    répondre : le refus imprime la commande à taper. Au terminal, la
    question vaut « non » par défaut, y compris en mode auto
    (ERPLIBRE_AUTO_EXECUTE) : un compte à rebours ne supprime jamais une
    base.
    """
    if config.yes:
        return True
    if not est_terminal():
        print(
            "⛔ "
            + t("No terminal to confirm the drop. To drop without a question, type:")
        )
        print(f"  {commande_confirmee(config)}")
        return False
    question = t("Drop {names} and the filestore? (y/N): ").format(
        names=", ".join(noms)
    )
    try:
        reponse = auto_ask.ask(question, default="n")
    except EOFError:
        return False
    return reponse.strip().lower() in OUI


def mot_de_passe_maitre(annonce, commande):
    """Poser dans os.environ le MASTER_PWD des commandes « db » d'Odoo ;
    None quand c'est fait ou inutile, sinon le code de sortie.

    Un MASTER_PWD déjà exporté et accepté par Odoo sert sans question. Au
    terminal, `annonce` dit à quoi sert le mot de passe avant l'invite.
    Sans terminal, rien ne peut répondre : getpass lèverait EOFError, et le
    refus imprime plutôt `commande`, précédée de l'exportation de
    MASTER_PWD lu sans écho. Les enfants lancés ensuite en héritent.
    """
    if not db_restore.mot_de_passe_maitre_requis():
        return None
    if db_restore.mot_de_passe_exporte_accepte(ARG_BASE):
        return None
    if not est_terminal():
        print(
            "⛔ "
            + t(
                "Odoo's master password is needed and no terminal can ask for"
                " it. Export it, then run the command again:"
            )
        )
        print("  read -rs MASTER_PWD && export MASTER_PWD")
        print(f"  {commande}")
        return EXIT_REFUS
    print("🔑 " + annonce)
    try:
        mot = db_restore.ask_master_password(ARG_BASE)
    except EOFError:
        mot = None
    if not mot:
        print("❌ " + t("No master password accepted by Odoo."))
        return EXIT_ECHEC
    os.environ["MASTER_PWD"] = mot
    return None


def supprimer(nom):
    """Supprimer `nom` puis vérifier qu'elle a disparu ; True si c'est le cas.

    « --if-exists » (par « supprimer_base ») fait accepter une base partie
    entre le contrôle et la suppression ; « base_existe » tranche ensuite.
    """
    if not db_restore.supprimer_base(ARG_BASE, nom):
        print("❌ " + t("{name}: Odoo's drop failed.").format(name=nom))
        return False
    existe = db_restore.base_existe(nom)
    if existe is None:
        print(
            "❌ "
            + t("{name}: PostgreSQL does not answer, the drop is not verified.").format(
                name=nom
            )
        )
        return False
    if existe:
        print(
            "❌ "
            + t(
                "{name} still exists: Odoo's role does not list it, the role that"
                " owns it must drop it."
            ).format(name=nom)
        )
        return False
    print("✅ " + t("{name} dropped.").format(name=nom))
    return True


def main(argv=None):
    config = get_config(argv)
    # Depuis la racine : « odoo_bin.sh » et « config.conf » s'y trouvent.
    os.chdir(RACINE)
    noms, code = controler(config)
    if code is not None:
        return code
    if not noms:
        return EXIT_OK
    if not confirmer(config, noms):
        print(t("Nothing dropped."))
        return EXIT_REFUS
    code = mot_de_passe_maitre(
        t("Odoo's master password (admin_passwd) is needed to drop {names}.").format(
            names=", ".join(noms)
        ),
        commande_confirmee(config),
    )
    if code is not None:
        return code
    resultats = [supprimer(nom) for nom in noms]
    return EXIT_OK if all(resultats) else EXIT_ECHEC


if __name__ == "__main__":
    # La journalisation se règle ici et non à l'import : un module qui
    # l'importe garde la sienne.
    logging.basicConfig(level=os.environ.get("LOGLEVEL", "INFO"))
    sys.exit(main())
