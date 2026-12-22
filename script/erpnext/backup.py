#!/usr/bin/env python3
# © 2026 TechnoLibre (http://www.technolibre.ca)
# License AGPL-3.0 or later (http://www.gnu.org/licenses/agpl)
"""Sauvegarder une instance ERPNext : base, fichiers du site, site_config.

    python3 script/erpnext/backup.py create --instance erpnext \\
        [--dest DOSSIER] [--with-secrets] [--keep N]
    python3 script/erpnext/backup.py list [--instance erpnext]
    python3 script/erpnext/backup.py restore --instance erpnext \\
        --archive CHEMIN --confirm erpnext [--force] [--with-encryption-key]

La restauration écrase l'instance : voir restore.py.

La sauvegarde est celle de frappe : « bench --site <site> backup
--with-files --ignore-backup-conf », chaque fichier nommé par
--backup-path-db, --backup-path-files, --backup-path-private-files et
--backup-path-conf dans un dossier de travail. --ignore-backup-conf écarte
les inclusions et exclusions de doctypes que site_config.json pourrait
poser : une sauvegarde partielle ne se restaure pas par bench restore.

Une archive <instance>-<AAAAMMJJ-HHMMSS>.tar.gz porte manifest.json,
database.sql.gz (le vidage de frappe, en-tête de version compris),
public-files.tar et private-files.tar (les dossiers public/files et
private/files du site, tels que bench restore les extrait) et
site_config.json. Le manifeste donne la série, les étiquettes de frappe et
d'erpnext, les applications et le commit de chaque clone, et l'empreinte
sha256 de chaque membre, que la restauration vérifie avant d'écrire quoi
que ce soit.

Les deux archives de fichiers se vérifient avant que l'archive s'écrive,
comme la restauration les vérifiera (check_files_tar) : une sauvegarde
qu'elle refuserait ne s'écrit pas. C'est le cas d'un site dont les
Paramètres système chiffrent les sauvegardes : frappe passe alors le
vidage et les deux archives de fichiers par gpg, que ces outils ne
déchiffrent pas ; le message demande de couper le réglage.

Sans --with-secrets, l'archive ne porte aucun secret : site_config.json
perd toute clé dont le nom dit un mot de passe, un secret, un jeton ou une
clé (db_password, encryption_key…), et secrets.env n'y est pas. La
restauration n'en a pas besoin : l'instance cible garde sa configuration
et ses secrets. --with-secrets y met site_config.json tel quel et
secrets.env, pour reconstruire une instance perdue : encryption_key
déchiffre les mots de passe que frappe garde chiffrés dans la base, et
restore --with-encryption-key la pose sur la cible.

Par défaut sous private/erpnext/backups/<instance>/ : elle porte les
données d'un client. Archive 0600, dossier 0700 ; un morceau qui échoue ne
laisse ni archive ni fichier partiel, et create refuse tout dossier où git
pourrait commiter l'archive. --keep N ne garde ensuite que les N archives
ordinaires les plus récentes de l'instance ; les sauvegardes de sûreté
(pre-upgrade, pre-restore) restent.

En production, bench tourne sous le compte de l'instance : son dossier de
travail est un sous-dossier 0700 du dossier personnel de ce compte, et
chaque fichier s'en lit sous sudo. Il part dans tous les cas.

L'écriture atomique, le refus d'un dossier commitable, le classement et la
rétention des archives viennent de script/erp_common/archive ; ce module
fournit le plan des membres propre à ERPNext.
"""

import argparse
import datetime
import os
import shutil
import sys
import tarfile

new_path = os.path.normpath(
    os.path.join(os.path.dirname(__file__), "..", "..")
)
if new_path not in sys.path:
    sys.path.append(new_path)

from script.erp_common import archive as common_archive  # noqa: E402
from script.erp_common.steps import t  # noqa: E402
from script.erpnext import lib_erpnext, ops  # noqa: E402

ROOT = new_path
ERP = lib_erpnext.ERP
BACKUPS = common_archive.backups_dir(ERP)

# Version du format de l'archive, dans le manifeste.
FORMAT = 1

# Membres que bench backup écrit, sous leur nom dans l'archive, et
# l'option qui en fixe le chemin.
BENCH_FILES = (
    ("database.sql.gz", "--backup-path-db"),
    ("public-files.tar", "--backup-path-files"),
    ("private-files.tar", "--backup-path-private-files"),
    ("site_config.json", "--backup-path-conf"),
)

# Chaque archive de fichiers et le dossier du site où ses fichiers se
# posent. frappe l'extrait par « tar xf <archive> --strip 2 » lancé dans
# le dossier du site (installer.extract_files) : un membre
# « ./<site>/public/files/a », tel que bench backup l'écrit, y perd ses
# deux premiers composants, « . » compris, et devient public/files/a.
FILE_TARS = (
    ("public-files.tar", "public/files"),
    ("private-files.tar", "private/files"),
)
# Types de membres qu'une archive de fichiers porte : le magasin de
# fichiers de frappe ne tient ni lien ni fichier spécial.
_FILE_TYPES = (tarfile.REGTYPE, tarfile.AREGTYPE, tarfile.DIRTYPE)

# Programme du python3 du système : le JSON de argv[1] sans aucune clé,
# à toute profondeur, dont le nom dit un mot de passe, un secret, un jeton
# ou une clé, au format de bench (indentation 1, clés triées).
REDACT = (
    "import json, re, sys\n"
    "SECRET = re.compile(r'password|secret|token|(^|_)key$')\n"
    "def clean(value):\n"
    "    if isinstance(value, dict):\n"
    "        return {k: clean(v) for k, v in value.items()\n"
    "                if not SECRET.search(k.lower())}\n"
    "    if isinstance(value, list):\n"
    "        return [clean(v) for v in value]\n"
    "    return value\n"
    "with open(sys.argv[1], encoding='utf-8') as f:\n"
    "    data = json.load(f)\n"
    "print(json.dumps(clean(data), indent=1, sort_keys=True))\n"
)


class System(ops.System):
    """Commandes et HTTP réels ; les tests en passent un factice."""


def stage_dir(name, entry, dest, stamp):
    """Le dossier de travail où bench backup écrit : dans `dest` en
    développement, dans le dossier personnel du compte de l'instance en
    production, où ce compte écrit."""
    if entry.get("mode") == "prod":
        home = lib_erpnext.prod_layout(name)["data"]
        return os.path.join(home, f".erplibre-backup-{stamp}")
    return os.path.join(dest, f".bench-{stamp}")


def plan(entry, stage, with_secrets):
    """[(membre, argv, env)] : chaque fichier de `stage`, copié tel quel
    (un chemin) en développement, lu par « sudo cat » en production ;
    site_config.json passé par REDACT sans `with_secrets`."""
    prod = entry.get("mode") == "prod"
    sudo = ["sudo"] if prod else []
    members = []
    for member, _option in BENCH_FILES:
        path = os.path.join(stage, member)
        if member == "site_config.json" and not with_secrets:
            argv = sudo + [lib_erpnext.PYTHON, "-I", "-c", REDACT, path]
        else:
            argv = sudo + ["cat", path] if prod else path
        members.append((member, argv, None))
    if with_secrets:
        members.append(("secrets.env", ops.secrets_path(entry), None))
    return members


def landing(name):
    """Le chemin, relatif au dossier du site, où « tar --strip 2 » pose le
    membre `name` ; "" quand tar n'en pose rien (deux composants ou
    moins), None pour un nom que tar et ce calcul pourraient compter
    autrement : absolu, composant vide, « . » ailleurs qu'en tête, « .. »."""
    parts = name.rstrip("/").split("/")
    if any(p in ("", "..") for p in parts) or "." in parts[1:]:
        return None
    return "/".join(parts[2:])


def check_files_tar(path, folder):
    """Lève ArchiveError quand l'archive de fichiers `path` ne se pose pas
    tout entière sous `folder` du dossier du site une fois extraite par
    frappe (FILE_TARS) : un membre qui atterrit ailleurs (site_config.json
    du site, par exemple), un lien symbolique ou physique (sous /files,
    nginx servirait ce qu'il désigne), un type autre que fichier ou
    dossier. Un dossier vers `folder` (public, public/files) est admis.
    Un fichier qui n'est pas un tar est le cas d'une sauvegarde que frappe
    chiffre (Paramètres système › Chiffrer les sauvegardes) : le message le
    dit. N'extrait rien."""
    member = os.path.basename(path)
    try:
        readable = tarfile.is_tarfile(path)
    except OSError:
        readable = False
    if not readable:
        raise common_archive.ArchiveError(
            t(
                "%s is not a tar archive: frappe encrypts its backups when"
                " Encrypt Backups is on in System Settings, and these tools"
                " take no encrypted backup. Turn the setting off."
            )
            % member
        )
    prefix = folder.split("/")

    def refuse(entry, why):
        raise common_archive.ArchiveError(
            t("Unsafe or unreadable archive: %s")
            % f"{member}: {entry.name}: {why}"
        )

    try:
        with tarfile.open(path) as tar:
            for entry in tar:
                if entry.type not in _FILE_TYPES:
                    refuse(entry, "link or special file refused")
                where = landing(entry.name)
                if where is None:
                    refuse(entry, "ambiguous path")
                if not where:
                    continue
                parts = where.split("/")
                if entry.isdir() and parts == prefix[: len(parts)]:
                    continue
                if len(parts) <= len(prefix) or parts[: len(prefix)] != prefix:
                    refuse(entry, f"lands at {where}, outside {folder}")
    except (tarfile.TarError, OSError) as e:
        raise common_archive.ArchiveError(
            t("Unsafe or unreadable archive: %s") % e
        ) from e


def check_files(work):
    """check_files_tar de chaque archive de fichiers du dossier `work`."""
    for member, folder in FILE_TARS:
        check_files_tar(os.path.join(work, member), folder)


def exposed(dest, name, stamp):
    """Les chemins que create écrirait dans `dest` et que git pourrait
    commiter ; database.sql.gz représente le dossier de travail, où la
    base est en clair, et celui de bench en développement."""
    found = common_archive.exposed(dest, name, stamp, "database.sql.gz")
    bench = os.path.join(dest, f".bench-{stamp}", "database.sql.gz")
    if common_archive.committable(bench) and bench not in found:
        found.append(bench)
    return found


def commits(entry):
    """{application: commit de son clone} du bench, "" pour un clone
    illisible."""
    return {
        app: ops.head_commit(ops.app_dir(entry, app))
        for app in ops.app_names(entry)
    }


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
        "db": "mariadb",
        "db_name": entry.get("db_name"),
        "site": entry.get("site"),
        "series": entry.get("series"),
        "version": entry.get("version"),
        "frappe_version": entry.get("frappe_version"),
        "apps": ops.app_names(entry),
        "commits": commits(entry),
        "secrets": bool(with_secrets),
    }


def bench_backup(name, entry, system, stage, root):
    """« bench backup » du site dans `stage` ; rend (code, sortie). En
    production, `stage` naît 0700 au compte de l'instance. L'épinglage
    lu sous `root` nomme les outils partagés (bench, Node)."""
    pin = lib_erpnext.read_pin(root, entry.get("series"))
    ctx = ops.context(name, entry, pin)
    if ctx.prod:
        code, out = system.run(
            ["sudo", "install", "-d", "-m", "700"]
            + ["-o", ctx.user, "-g", ctx.user, stage]
        )
        if code:
            return code, out
    else:
        common_archive.private_dir(stage)
    args = ["backup", "--with-files", "--ignore-backup-conf"]
    for member, option in BENCH_FILES:
        args += [option, os.path.join(stage, member)]
    return system.run(ops.site_argv(ctx, *args))


def remove_stage(entry, system, stage):
    """Retire le dossier de travail, sous sudo en production."""
    if entry.get("mode") == "prod":
        system.run(["sudo", "rm", "-rf", stage])
    else:
        shutil.rmtree(stage, ignore_errors=True)


def create(name, entry, system, dest, stamp, with_secrets=False, root=None):
    """Écrit l'archive de `name` dans `dest` ; rend son chemin, ou None.
    Un `dest` que git pourrait commiter est refusé avant toute écriture.
    `root` est la racine du dépôt, où se lit l'épinglage."""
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
    common_archive.private_dir(dest)
    stage = stage_dir(name, entry, dest, stamp)
    try:
        try:
            code, out = bench_backup(name, entry, system, stage, root or ROOT)
        except (lib_erpnext.PinError, OSError) as e:
            code, out = 1, str(e)
        if code:
            print(t("Cannot save %s:") % "bench backup")
            print(out.strip()[-2000:])
            return None
        return common_archive.write(
            dest,
            name,
            stamp,
            lambda: plan(entry, stage, with_secrets),
            manifest_of(name, entry, stamp, with_secrets),
            system,
            digest=True,
            check=check_files,
        )
    finally:
        remove_stage(entry, system, stage)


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
    p.add_argument("--with-encryption-key", action="store_true")
    return parser


def _now():
    return datetime.datetime.now().strftime("%Y%m%d-%H%M%S")


def main(argv=None, root=None, system=None, now=None, sleep=None):
    args = build_parser().parse_args(argv)
    root = root or ROOT
    try:
        known = lib_erpnext.load_registry(root)
    except lib_erpnext.RegistryError as e:
        print(t("ERPNext registry unreadable: %s") % e)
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
        print(t("No ERPNext instance named %s.") % args.instance)
        return 2
    if args.action == "restore":
        from script.erpnext import restore

        return restore.restore(
            args.instance,
            known[args.instance],
            args.archive,
            args.confirm,
            system or System(),
            root,
            (now or _now)(),
            force=args.force,
            sleep=sleep,
            with_encryption_key=args.with_encryption_key,
        )
    dest = args.dest or os.path.join(root, BACKUPS, args.instance)
    path = create(
        args.instance,
        known[args.instance],
        system or System(),
        dest,
        (now or _now)(),
        with_secrets=args.with_secrets,
        root=root,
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
