#!/usr/bin/env python3
# © 2026 TechnoLibre (http://www.technolibre.ca)
# License AGPL-3.0 or later (http://www.gnu.org/licenses/agpl)
"""Sauvegarder une instance Tryton : base, dossier de données, trytond.conf.

    python3 script/tryton/backup.py create --instance tryton \\
        [--dest DOSSIER] [--with-secrets] [--keep N]
    python3 script/tryton/backup.py list [--instance tryton]
    python3 script/tryton/backup.py restore --instance tryton \\
        --archive CHEMIN --confirm tryton [--force]

La restauration écrase l'instance : voir restore.py.

Une archive <instance>-<AAAAMMJJ-HHMMSS>.tar.gz porte manifest.json,
db.dump (pg_dump au format personnalisé, que pg_restore relit), data.tar
(le dossier [database] path : le magasin de fichiers de trytond, un
sous-dossier par base) et trytond.conf. Le manifeste donne la série et les
versions de l'instance, et l'empreinte sha256 de chaque membre, que la
restauration vérifie avant d'écrire quoi que ce soit.

Sans --with-secrets, l'archive ne porte aucun secret : le mot de passe de
la base est ôté de l'URI de trytond.conf, et secrets.env n'y est pas. La
restauration n'en a pas besoin : l'instance cible garde sa configuration
et ses secrets. --with-secrets y met trytond.conf tel quel et secrets.env,
pour reconstruire une instance perdue.

Par défaut sous private/tryton/backups/<instance>/ : elle porte les
données d'un client. Archive 0600, dossier 0700 ; un morceau qui échoue ne
laisse ni archive ni fichier partiel, et create refuse tout dossier où git
pourrait commiter l'archive. --keep N ne garde ensuite que les N archives
ordinaires les plus récentes de l'instance ; les sauvegardes de sûreté
(pre-upgrade, pre-restore) restent.

La base se vide avec le compte de l'instance, par TCP sur 127.0.0.1 et le
mot de passe de secrets.env passé par l'environnement, jamais sur argv,
dans les deux modes. Sans DB_PASSWORD dans secrets.env, la sauvegarde est
refusée avant toute commande, et aucun client PostgreSQL ne demande de mot
de passe (--no-password) : il échoue au lieu d'attendre une saisie. En
production, le dossier de données et trytond.conf ne se lisent que sous
sudo.

L'écriture atomique, le refus d'un dossier commitable, le classement et la
rétention des archives viennent de script/erp_common/archive ; ce module
fournit le plan des membres propre à Tryton.
"""

import argparse
import datetime
import os
import sys

new_path = os.path.normpath(
    os.path.join(os.path.dirname(__file__), "..", "..")
)
if new_path not in sys.path:
    sys.path.append(new_path)

from script.erp_common import archive as common_archive  # noqa: E402
from script.erp_common import process as common_process  # noqa: E402
from script.erp_common.archive import PG_DUMP  # noqa: E402
from script.erp_common.steps import read_secrets  # noqa: E402
from script.tryton import lib_tryton  # noqa: E402

ROOT = new_path
ERP = lib_tryton.ERP
BACKUPS = common_archive.backups_dir(ERP)

# Version du format de l'archive, dans le manifeste.
FORMAT = 1

# Ôte le mot de passe de l'URI d'une ligne « uri = <schéma>://<compte>:
# <mot de passe>@<hôte> » : il reste « <schéma>://<compte>@<hôte> », une URI
# encore valide.
REDACT = r"s#^(uri[[:space:]]*=[[:space:]]*[a-z0-9+]+://[^:/@]*):[^@]*@#\1@#"


def t(key):
    """Traduction si l'outillage TODO est là ; la clé sinon."""
    try:
        from script.todo.todo_i18n import t as _t
    except Exception:
        return key
    return _t(key)


class System(common_archive.System):
    """Commandes et HTTP réels ; les tests en passent un factice.

    call et http_get sont ceux qu'attend run.py : la restauration et la
    montée arrêtent et relancent l'instance par lui."""

    def call(self, argv):
        return self.run(argv)

    def http_get(self, url):
        return common_process.System().http_get(url)


def secrets_path(entry):
    """Le chemin de secrets.env, que la fiche note « file:<chemin> »."""
    return entry.get("secrets", "").removeprefix("file:")


def data_dir(entry):
    """Le dossier [database] path de l'instance : « data » de la fiche en
    production, le sous-dossier data/ du dossier d'état en développement,
    dont la fiche ne le note pas."""
    return entry.get("data") or os.path.join(entry["state_dir"], "data")


def db_password(entry):
    """DB_PASSWORD de secrets.env de l'instance, None quand le fichier est
    absent ou ne le porte pas."""
    return read_secrets(secrets_path(entry)).get("DB_PASSWORD") or None


def missing_password(entry):
    """Le message qui dit que secrets.env ne porte pas DB_PASSWORD."""
    return t("%s holds no DB_PASSWORD: the database cannot be read.") % (
        secrets_path(entry) or "secrets.env"
    )


def db_env(entry):
    """L'environnement de psql, pg_dump et pg_restore sous le compte de
    l'instance : le mot de passe de secrets.env, jamais sur argv."""
    return {"PGPASSWORD": db_password(entry) or ""}


def db_argv(tool, entry):
    """argv de `tool` (psql, pg_dump) sous le compte de l'instance, par TCP
    sur 127.0.0.1 : la voie et le compte de trytond.conf. --no-password
    interdit à libpq de demander le mot de passe sur /dev/tty : un mot de
    passe absent ou refusé échoue aussitôt, au lieu d'attendre une saisie
    dans une session interactive."""
    return [tool, "-h", "127.0.0.1", "-U", entry["db_name"], "--no-password"]


def _tar(directory, sudo):
    return (["sudo"] if sudo else []) + [
        "tar",
        "-C",
        directory,
        "-cf",
        "-",
        ".",
    ]


def plan(name, entry, with_secrets):
    """[(membre, argv, env)] : ce que produit chaque morceau de l'archive.

    argv vaut un chemin (str) quand le morceau est un fichier lisible tel
    quel : il est copié, sans commande."""
    prod = entry.get("mode") == "prod"
    sudo = ["sudo"] if prod else []
    config = entry["config"]
    if with_secrets:
        conf = sudo + ["cat", config] if prod else config
    else:
        conf = sudo + ["sed", "-E", REDACT, config]
    members = [
        (
            "db.dump",
            db_argv("pg_dump", entry)
            + PG_DUMP[1:]
            + ["--format=custom", entry["db_name"]],
            db_env(entry),
        ),
        ("data.tar", _tar(data_dir(entry), prod), None),
        ("trytond.conf", conf, None),
    ]
    if with_secrets:
        members.append(("secrets.env", secrets_path(entry), None))
    return members


def exposed(dest, name, stamp):
    """Les chemins que create écrirait dans `dest` et que git pourrait
    commiter ; db.dump représente le dossier de travail, où la base est en
    clair."""
    return common_archive.exposed(dest, name, stamp, "db.dump")


def manifest_of(name, entry, stamp, with_secrets):
    """Le manifeste d'une archive de `name` : ce que la restauration
    compare à l'instance cible."""
    return {
        "erp": ERP,
        "format": FORMAT,
        "instance": name,
        "date": stamp,
        "mode": entry.get("mode"),
        "runtime": entry.get("runtime"),
        "db": "postgresql",
        "db_name": entry.get("db_name"),
        "series": entry.get("series"),
        "version": entry.get("version"),
        "sao_version": entry.get("sao_version"),
        "secrets": bool(with_secrets),
    }


def create(name, entry, system, dest, stamp, with_secrets=False):
    """Écrit l'archive de `name` dans `dest` ; rend son chemin, ou None.
    Un `dest` que git pourrait commiter est refusé avant toute écriture,
    comme une instance dont secrets.env ne porte pas DB_PASSWORD."""
    refused = exposed(dest, name, stamp)
    if refused:
        print(
            t(
                "Git could commit this backup, which holds the database"
                " of the instance:"
            )
        )
        for path in refused:
            print(f"   {path}")
        print(
            t(
                "Choose a folder that git ignores, such as %s, or a"
                " folder outside every repository."
            )
            % os.path.join(BACKUPS, name)
        )
        return None
    if not db_password(entry):
        print(missing_password(entry))
        return None
    return common_archive.write(
        dest,
        name,
        stamp,
        lambda: plan(name, entry, with_secrets),
        manifest_of(name, entry, stamp, with_secrets),
        system,
        digest=True,
    )


def archives(root, name):
    """Les archives de `name`, la plus récente d'abord."""
    return common_archive.archives(ERP, root, name)


def saved_instances(root):
    """Les instances qui ont un dossier de sauvegardes, retirées comprises."""
    return common_archive.saved_instances(ERP, root)


def _keep(text):
    value = int(text)
    if value < 1:
        raise argparse.ArgumentTypeError("--keep must be at least 1")
    return value


def build_parser():
    parser = argparse.ArgumentParser(
        formatter_class=argparse.RawDescriptionHelpFormatter,
        description=__doc__,
    )
    sub = parser.add_subparsers(dest="action", required=True)
    p = sub.add_parser("create")
    p.add_argument("--instance", required=True)
    p.add_argument("--dest")
    p.add_argument("--with-secrets", action="store_true")
    p.add_argument("--keep", type=_keep)
    p = sub.add_parser("list")
    p.add_argument("--instance")
    p = sub.add_parser("restore")
    p.add_argument("--instance", required=True)
    p.add_argument("--archive", required=True)
    p.add_argument("--confirm", default="")
    p.add_argument("--force", action="store_true")
    return parser


def _now():
    return datetime.datetime.now().strftime("%Y%m%d-%H%M%S")


def main(argv=None, root=None, system=None, now=None):
    args = build_parser().parse_args(argv)
    root = root or ROOT
    try:
        known = lib_tryton.load_registry(root)
    except lib_tryton.RegistryError as e:
        print(t("Tryton registry unreadable: %s") % e)
        return 2
    if args.action == "list":
        names = sorted(set(known) | set(saved_instances(root)))
        for name in [args.instance] if args.instance else names:
            print(f"== {name}")
            for path in archives(root, name):
                print(
                    f"   {os.path.relpath(path, root)}  {os.path.getsize(path)}"
                )
        return 0
    if args.instance not in known:
        print(t("No Tryton instance named %s.") % args.instance)
        return 2
    if args.action == "restore":
        from script.tryton import restore

        return restore.restore(
            args.instance,
            known[args.instance],
            args.archive,
            args.confirm,
            system or System(),
            root,
            (now or _now)(),
            force=args.force,
        )
    dest = args.dest or os.path.join(root, BACKUPS, args.instance)
    path = create(
        args.instance,
        known[args.instance],
        system or System(),
        dest,
        (now or _now)(),
        with_secrets=args.with_secrets,
    )
    if not path:
        return 1
    print(t("Backup written: %s") % path)
    if args.keep:
        for old in common_archive.prune(dest, args.instance, args.keep):
            print(t("Old backup removed: %s") % old)
    return 0


if __name__ == "__main__":
    sys.exit(main())
