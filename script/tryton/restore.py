#!/usr/bin/env python3
# © 2026 TechnoLibre (http://www.technolibre.ca)
# License AGPL-3.0 or later (http://www.gnu.org/licenses/agpl)
"""Restaurer une sauvegarde sur une instance Tryton inscrite.

    python3 script/tryton/backup.py restore --instance tryton \\
        --archive private/tryton/backups/tryton/tryton-….tar.gz \\
        --confirm tryton [--force]

Rien ne s'écrase sans --confirm égal au nom de l'instance, et une base qui
existe déjà ne se remplace qu'avec --force, après une sauvegarde de sûreté
de l'état courant (pre-restore-<date>) : si elle échoue, rien n'est
touché ; si la restauration échoue ensuite, le message la nomme. Seule la
base est protégée ainsi : quand elle est absente, le dossier de données
est vidé sans copie, avec ce qu'une base supprimée y aurait laissé.

L'archive se vérifie avant toute écriture : ses membres, l'empreinte
sha256 de chacun (manifeste), et un membre de data.tar qui sortirait de
son dossier (chemin absolu, « .. », lien vers l'extérieur). Une sauvegarde
d'une autre série que l'instance est refusée, comme une sauvegarde plus
récente que son code : ses tables attendraient des modules absents. Le nom
de base du manifeste devient un chemin sous le dossier de données : un nom
qui n'est pas un simple identifiant (« / », « .. ») est refusé.

La cible est une instance inscrite, la même ou une autre : sa
configuration, ses secrets et son code restent les siens. Les services de
l'instance s'arrêtent ; la base est recréée sous le compte de l'instance
et chargée par pg_restore en une transaction ; le dossier de données est
vidé puis extrait, et le sous-dossier du magasin de fichiers prend le nom
de la base cible quand l'archive vient d'une autre instance. trytond-admin
--all remet ensuite le schéma au code installé, et -p pose le mot de passe
d'administrateur de secrets.env de la cible : celui que les outils
affichent. Les services repartent, et la page de sao doit répondre. Toute
erreur, prévue ou non, relance les services arrêtés et nomme la sauvegarde
de sûreté ; le retour arrière d'une montée les laisse arrêtés
(restart_on_error).

L'existence de la base se lit sur une ligne marquée de la réponse de psql
(erp_common.db.exists_answer) : une réponse qui ne la porte pas arrête la
restauration, au lieu de passer pour une base absente qui sauterait
--force et la sauvegarde de sûreté.
"""

import os
import re
import shutil
import tarfile
import tempfile
import time

from script.erp_common import archive as common_archive
from script.erp_common.db import EXISTS_MARK, exists_answer, psql
from script.erp_common.native import version_tuple
from script.erp_common.steps import read_secrets
from script.tryton import backup, lib_tryton, run

MEMBERS = {"manifest.json", "db.dump", "data.tar", "trytond.conf"}
# Présent seulement dans une archive écrite avec --with-secrets.
OPTIONAL = {"secrets.env"}

t = backup.t

# La restauration s'arrête sur cette erreur, qu'elle vienne de la lecture
# de l'archive (erp_common.archive) ou d'une étape d'ici.
RestoreError = common_archive.ArchiveError

# Un nom de base tel que install_native le forme (« tryton_<instance> ») :
# un identifiant simple, qui ne sort pas du dossier de données une fois
# joint à son chemin.
_DB_NAME = re.compile(r"[a-z][a-z0-9_]{0,62}")


def read_archive(path, work):
    """Extrait l'archive dans `work`, en vérifie les membres et leurs
    empreintes ; rend le manifeste."""
    manifest = common_archive.read_archive(
        path,
        work,
        MEMBERS,
        ("data.tar",),
        "Not a Tryton backup: %s",
        optional=OPTIONAL,
    )
    common_archive.verify_digests(work, manifest, complete=True)
    return manifest


def check_compatible(manifest, entry):
    """Lève RestoreError quand la sauvegarde ne va pas sur l'instance :
    une autre série, une version de trytond illisible ou plus récente que
    la sienne, ou un nom de base qui n'est pas un identifiant simple."""
    have, want = manifest.get("series"), entry.get("series")
    if have != want:
        raise RestoreError(
            t(
                "The backup comes from Tryton %s, the instance runs %s:"
                " a series change is not a restore."
            )
            % (have, want)
        )
    source_db = manifest.get("db_name")
    if source_db is not None and not (
        isinstance(source_db, str) and _DB_NAME.fullmatch(source_db)
    ):
        raise RestoreError(
            t("The backup names the database %r: not a plain name.")
            % (source_db,)
        )
    versions = []
    for version in (manifest.get("version"), entry.get("version")):
        parsed = version_tuple(version)
        if parsed is None:
            raise RestoreError(
                t("Version %s unreadable: it cannot be compared.") % version
            )
        versions.append(parsed)
    if versions[0] > versions[1]:
        raise RestoreError(
            t("The backup comes from %s, newer than the instance (%s).")
            % (manifest.get("version"), entry.get("version"))
        )


def database_exists(system, db):
    """Vrai si la base `db` existe, vu par le compte postgres ; lève
    RestoreError quand PostgreSQL ne répond pas, ou que sa réponse ne se
    lit pas (common_db.exists_answer). Un doute ne vaut jamais « absente » :
    il sauterait --force et la sauvegarde de sûreté, puis dropdb remplacerait
    une base vivante."""
    code, out = system.run(
        psql(
            [
                "--no-password",
                "-Atc",
                f"SELECT '{EXISTS_MARK}' || count(*) FROM pg_database"
                f" WHERE datname = '{db}'",
            ]
        )
    )
    if code:
        raise RestoreError(
            t("PostgreSQL does not answer: %s") % out.strip()[-300:]
        )
    answer = exists_answer(out)
    if answer is None:
        raise RestoreError(
            t("No readable answer on whether the database %s exists: %s")
            % (db, out.strip()[-300:])
        )
    return answer


def _write_private(path, text):
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as f:
        f.write(text)


def _replace_dir(directory, tar_path):
    """Vide `directory` puis y extrait `tar_path`, membre par membre
    vérifié (erp_common.archive.extract)."""
    os.makedirs(directory, mode=0o700, exist_ok=True)
    for name in os.listdir(directory):
        full = os.path.join(directory, name)
        if os.path.isdir(full) and not os.path.islink(full):
            shutil.rmtree(full)
        else:
            os.remove(full)
    with tarfile.open(tar_path) as tar:
        common_archive.extract(tar, directory)


class Steps:
    """Les opérations, dans l'ordre, pour une instance et une archive."""

    def __init__(self, name, entry, work, system):
        self.name, self.entry, self.work, self.system = (
            name,
            entry,
            work,
            system,
        )
        self.prod = entry.get("mode") == "prod"
        self.done = []

    def run(self, label, argv, env=None, stdin=None):
        code, out = self.system.run(
            argv,
            env=env,
            stdin_path=os.path.join(self.work, stdin) if stdin else None,
        )
        if code:
            raise RestoreError(f"{t(label)} — {out.strip()[-500:]}")
        self.done.append(label)

    def local(self, label, action, *args):
        try:
            action(*args)
        except (OSError, tarfile.TarError) as e:
            raise RestoreError(f"{t(label)} — {e}")
        self.done.append(label)

    def database(self):
        """La base recréée vide sous le compte de l'instance, puis chargée
        en une transaction : une erreur n'y laisse rien de partiel. Les
        objets appartiennent au compte de l'instance (--role), sous qui
        trytond tourne."""
        db, user = self.entry["db_name"], self.entry["db_name"]
        pg = ["sudo", "-u", "postgres"]
        self.run(
            "Database recreated",
            pg + ["dropdb", "--if-exists", "--force", db],
        )
        self.run(
            "Database recreated",
            psql(
                [
                    "-c",
                    f"CREATE DATABASE {db} OWNER {user}"
                    " ENCODING 'UTF8' TEMPLATE template0",
                ]
            ),
        )
        self.run(
            "Database loaded",
            pg
            + [
                "pg_restore",
                "--no-password",
                "--single-transaction",
                "--no-owner",
                "--no-privileges",
                f"--role={user}",
                "-d",
                db,
            ],
            stdin="db.dump",
        )

    def data(self, source_db):
        """Le dossier de données vidé puis extrait ; le sous-dossier du
        magasin de fichiers, nommé d'après la base, prend le nom de la base
        cible quand l'archive vient d'une autre."""
        data = backup.data_dir(self.entry)
        db = self.entry["db_name"]
        old = os.path.join(data, source_db) if source_db else None
        new = os.path.join(data, db)
        if not self.prod:
            self.local(
                "Data replaced",
                _replace_dir,
                data,
                os.path.join(self.work, "data.tar"),
            )
            if old and old != new and os.path.isdir(old):
                self.local("Data replaced", os.replace, old, new)
            return
        user = self.entry["user"]
        self.run(
            "Data replaced",
            ["sudo", "find", data, "-mindepth", "1", "-delete"],
        )
        self.run(
            "Data replaced",
            ["sudo", "tar", "-x", "-C", data, "-f", "-"],
            stdin="data.tar",
        )
        if old and old != new:
            # Sans sous-dossier de l'ancienne base, rien à renommer.
            code, _out = self.system.run(["sudo", "test", "-d", old])
            if not code:
                self.run("Data replaced", ["sudo", "mv", "-T", old, new])
        self.run(
            "Data replaced", ["sudo", "chown", "-R", f"{user}:{user}", data]
        )

    def admin(self):
        """trytond-admin --all sur la base restaurée. Quand secrets.env de
        la cible porte un mot de passe d'administrateur, -p le pose, lu par
        TRYTONPASSFILE dans un fichier 0600 retiré même après un échec."""
        e = self.entry
        password = read_secrets(backup.secrets_path(e)).get("ADMIN_PASSWORD")
        argv = [
            os.path.join(e["venv"], "bin", "trytond-admin"),
            "-c",
            e["config"],
            "-d",
            e["db_name"],
            "--all",
        ]
        if password:
            argv.append("-p")
            self.local(
                "Database updated",
                _write_private,
                os.path.join(self.work, "admin.pass"),
                lib_tryton.render_passfile(password),
            )
        if not self.prod:
            env = None
            if password:
                env = {"TRYTONPASSFILE": os.path.join(self.work, "admin.pass")}
            self.run("Database updated", argv, env=env)
            return
        user = e["user"]
        # trytond-admin tourne sous le compte de l'instance, depuis /
        # (env -C) : le dossier courant de l'appelant lui est fermé.
        as_user = ["sudo", "-u", user, "env", "-C", "/"]
        if not password:
            self.run("Database updated", as_user + argv)
            return
        passfile = lib_tryton.prod_layout(self.name)["passfile"]
        try:
            self.run(
                "Database updated",
                ["sudo", "install", "-m", "600", "-o", user, "-g", user]
                + ["/dev/stdin", passfile],
                stdin="admin.pass",
            )
            self.run(
                "Database updated",
                as_user + [f"TRYTONPASSFILE={passfile}", *argv],
            )
        finally:
            self.system.run(["sudo", "rm", "-f", passfile])


def restore(
    name,
    entry,
    archive,
    confirm,
    system,
    root,
    stamp,
    force=False,
    sleep=None,
    restart_on_error=True,
):
    """Restaure `archive` sur `name` ; 0, 1 (échec) ou 2 (non confirmé,
    ou base existante sans `force`). `restart_on_error` faux laisse les
    services arrêtés sur un échec, même ceux qu'une relance a démarrés
    sans que sao réponde : le retour arrière d'une montée ne relance pas
    l'ancien code sur une base que le nouveau a migrée."""
    if confirm != name:
        print(
            t("Restoring overwrites %s: retype its name with --confirm.")
            % name
        )
        return 2
    dest = os.path.join(root, backup.BACKUPS, name)
    common_archive.private_dir(dest)
    work = tempfile.mkdtemp(prefix=".restore-", dir=dest)
    inst = run.Instance(name, entry)
    safety = None
    stopped = False
    try:
        manifest = read_archive(archive, work)
        check_compatible(manifest, entry)
        if database_exists(system, entry["db_name"]):
            if not force:
                print(
                    t(
                        "The database %s exists: --force replaces it, after"
                        " a safety backup."
                    )
                    % entry["db_name"]
                )
                return 2
            safety = backup.create(
                name, entry, system, dest, f"pre-restore-{stamp}"
            )
            if not safety:
                raise RestoreError(
                    t("The safety backup failed: nothing was restored.")
                )
            print(t("Safety backup: %s") % safety)
        steps = Steps(name, entry, work, system)
        code, out = system.call(inst.systemctl("stop"))
        if code:
            raise RestoreError(
                f"{t('Services stopped')} — {out.strip()[-300:]}"
            )
        stopped = True
        steps.done.append("Services stopped")
        steps.database()
        steps.data(manifest.get("db_name"))
        steps.admin()
        for label in dict.fromkeys(steps.done):
            print(f"  ✓ {t(label)}")
        stopped = False
        if run.cmd_start(inst, system, sleep or time.sleep):
            raise RestoreError(t("The services do not serve sao."))
        print(t("Restored from %s.") % os.path.basename(archive))
        return 0
    except Exception as e:
        # Toute erreur, prévue ou non, relance ce qu'elle a arrêté.
        reason = (
            e if isinstance(e, RestoreError) else f"{type(e).__name__}: {e}"
        )
        print(t("Restore stopped: %s") % reason)
        if not restart_on_error:
            system.call(inst.systemctl("stop"))
        elif stopped:
            system.call(inst.systemctl("start"))
        if safety:
            print(t("The state before the restore is in %s.") % safety)
        return 1
    finally:
        shutil.rmtree(work, ignore_errors=True)
