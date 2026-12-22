#!/usr/bin/env python3
# © 2026 TechnoLibre (http://www.technolibre.ca)
# License AGPL-3.0 or later (http://www.gnu.org/licenses/agpl)
"""Restaurer une sauvegarde sur une instance ERPNext inscrite.

    python3 script/erpnext/backup.py restore --instance erpnext \\
        --archive private/erpnext/backups/erpnext/erpnext-….tar.gz \\
        --confirm erpnext [--force] [--with-encryption-key]

Rien ne s'écrase sans --confirm égal au nom de l'instance, et une base qui
existe déjà ne se remplace qu'avec --force, après une sauvegarde de sûreté
de l'état courant (pre-restore-<date>) : si elle échoue, rien n'est
touché ; si la restauration échoue ensuite, le message la nomme.

L'archive se vérifie avant toute écriture : ses membres, l'empreinte
sha256 de chacun (manifeste), puis chaque archive de fichiers là où frappe
l'extrait, deux composants ôtés dans le dossier du site
(backup.check_files_tar) : un membre qui ne tombe pas sous public/files ou
private/files, un lien ou un fichier spécial la fait refuser. L'empreinte
ne prouve que l'intégrité : une archive forgée porte les siennes.
Une sauvegarde d'une autre série que l'instance est refusée, comme une
sauvegarde plus récente que son code (frappe ou erpnext) et une sauvegarde
qui porte une application que le bench n'a pas : remove_missing_apps de
frappe la retirerait du site en laissant ses tables.

La cible est une instance inscrite, la même ou une autre : son
site_config.json, ses secrets et son code restent les siens. frappe
chiffre les champs Password (comptes de courriel, clés d'API,
intégrations) dans la table __Auth par l'encryption_key de
site_config.json : sous une autre clé, leur lecture lève « Encryption key
is invalid ». Une archive d'une autre instance s'annonce donc par un
avertissement. --with-encryption-key pose sur la cible l'encryption_key du
site_config.json de l'archive, qui doit venir de --with-secrets : c'est le
cas d'une instance perdue puis réinstallée, même sous son ancien nom, dont
la nouvelle clé ne lit pas la base sauvegardée. La sauvegarde de sûreté
porte alors ses secrets, l'ancienne clé de la cible comprise. Les services
de frappe s'arrêtent, les deux redis du bench restent servis (ops.
Services) ; les dossiers public/files et private/files du site se vident ;
« bench --site <site> restore <base> --with-public-files
--with-private-files --non-interactive » recrée la base (frappe la
supprime et la recrée sous le compte de site_config.json) et extrait les
fichiers, --install-app y ajoutant chaque application du bench que la
sauvegarde n'a pas. Le compte d'administration MariaDB de l'instance et
son mot de passe de secrets.env passent par common_site_config.json
(root_login, root_password) le temps de la commande, jamais par argv.
« bench migrate » remet ensuite le schéma au code installé, le mot de
passe d'Administrator de secrets.env de la cible est reposé (celui que les
outils affichent, lu sur l'entrée standard), et les services repartent :
le ping de frappe doit répondre. Toute erreur, prévue ou non, relance les
services arrêtés et nomme la sauvegarde de sûreté ; le retour arrière
d'une montée les laisse arrêtés (restart_on_error).

bench restore lance « file » pour reconnaître une sauvegarde chiffrée :
sans cette commande, la restauration est refusée avant toute écriture.
"""

import base64
import binascii
import contextlib
import json
import os
import shutil
import tempfile
import time

from script.erp_common import archive as common_archive
from script.erp_common.steps import t
from script.erpnext import backup, install_native, lib_erpnext, ops

MEMBERS = {
    "manifest.json",
    "database.sql.gz",
    "public-files.tar",
    "private-files.tar",
    "site_config.json",
}
# Présent seulement dans une archive écrite avec --with-secrets.
OPTIONAL = {"secrets.env"}
# Fichiers de l'archive que bench restore lit.
BENCH_INPUTS = ("database.sql.gz", "public-files.tar", "private-files.tar")
# Longueur, une fois décodée, d'une clé Fernet (Fernet.generate_key), la
# seule forme d'encryption_key que frappe accepte.
FERNET_KEY_BYTES = 32

# La restauration s'arrête sur cette erreur, qu'elle vienne de la lecture
# de l'archive (erp_common.archive) ou d'une étape d'ici.
RestoreError = common_archive.ArchiveError


def read_archive(path, work):
    """Extrait l'archive dans `work`, en vérifie les membres, leurs
    empreintes et les archives de fichiers ; rend le manifeste."""
    manifest = common_archive.read_archive(
        path,
        work,
        MEMBERS,
        (),
        "Not an ERPNext backup: %s",
        optional=OPTIONAL,
    )
    common_archive.verify_digests(work, manifest, complete=True)
    backup.check_files(work)
    for member, _folder in backup.FILE_TARS:
        common_archive.check_tar(os.path.join(work, member))
    return manifest


def _newer(have, want, what):
    """Lève RestoreError quand l'étiquette `have` de la sauvegarde ne se
    lit pas ou dépasse `want`, celle de l'instance."""
    parsed = [ops.tag_tuple(v) for v in (have, want)]
    if None in parsed:
        bad = have if parsed[0] is None else want
        raise RestoreError(
            t("Version %s unreadable: it cannot be compared.") % bad
        )
    if parsed[0] > parsed[1]:
        raise RestoreError(
            t("The backup comes from %s %s, newer than the instance (%s).")
            % (what, have, want)
        )


def check_compatible(manifest, entry):
    """Lève RestoreError quand la sauvegarde ne va pas sur l'instance :
    une autre série, frappe ou erpnext plus récent que les siens ou
    illisible, une application que le bench n'a pas."""
    have, want = manifest.get("series"), entry.get("series")
    if have != want:
        raise RestoreError(
            t(
                "The backup comes from ERPNext %s, the instance runs %s:"
                " a series change is not a restore."
            )
            % (have, want)
        )
    _newer(
        manifest.get("frappe_version"), entry.get("frappe_version"), "frappe"
    )
    _newer(manifest.get("version"), entry.get("version"), "erpnext")
    apps = manifest.get("apps")
    if not isinstance(apps, list) or not all(isinstance(a, str) for a in apps):
        raise RestoreError(t("The backup names no apps."))
    missing = sorted(set(apps) - set(ops.app_names(entry)))
    if missing:
        raise RestoreError(
            t("The backup holds %s, which the instance does not have.")
            % ", ".join(missing)
        )


def archived_key(work, manifest):
    """L'encryption_key du site_config.json de l'archive extraite dans
    `work` ; lève RestoreError quand l'archive vient d'une sauvegarde sans
    --with-secrets ou que la clé manque ou n'a pas la forme Fernet."""
    if manifest.get("secrets") is not True:
        raise RestoreError(
            t("--with-encryption-key needs a backup made with --with-secrets.")
        )
    try:
        with open(
            os.path.join(work, "site_config.json"), encoding="utf-8"
        ) as f:
            conf = json.load(f)
    except (OSError, ValueError) as e:
        raise RestoreError(f"site_config.json — {e}") from e
    key = conf.get("encryption_key") if isinstance(conf, dict) else None
    try:
        raw = base64.urlsafe_b64decode(key.encode("ascii"))
    except (AttributeError, UnicodeError, binascii.Error):
        raw = b""
    if len(raw) != FERNET_KEY_BYTES:
        raise RestoreError(
            t(
                "The site_config.json of the backup holds no valid"
                " encryption_key."
            )
        )
    return key


def has_file_command(system):
    """Vrai si la commande « file », que bench restore lance, répond."""
    code, _out = system.run(["file", "--version"])
    return code == 0


class Steps:
    """Les opérations, dans l'ordre, pour une instance et une archive."""

    def __init__(self, name, entry, ctx, work, system):
        self.name, self.entry, self.ctx = name, entry, ctx
        self.work, self.system = work, system
        self.prod = ctx.prod
        self.stage = work
        if self.prod:
            self.stage = os.path.join(
                ctx.home, f".erplibre-restore-{os.path.basename(work)}"
            )
        self.done = []
        self.staged = False

    def run(self, label, argv, stdin=None):
        """Lance `argv`, l'entrée standard lue dans le fichier `stdin` du
        dossier de travail ; lève RestoreError sur un code non nul."""
        code, out = self.system.run(
            argv,
            stdin_path=os.path.join(self.work, stdin) if stdin else None,
        )
        if code:
            raise RestoreError(f"{t(label)} — {out.strip()[-500:]}")
        self.done.append(label)
        return out

    def output(self, label, argv):
        """La sortie de `argv`, une lecture qui ne change rien : à la
        différence de run, rien ne s'ajoute aux étapes faites. Lève
        RestoreError, `label` en tête, sur un code non nul."""
        code, out = self.system.run(argv)
        if code:
            raise RestoreError(f"{t(label)} — {out.strip()[-500:]}")
        return out

    def stage_inputs(self):
        """En production, les fichiers que lit bench restore vont dans un
        dossier 0700 du compte de l'instance : il ne traverse pas le
        dossier de travail."""
        if not self.prod:
            return
        user = self.ctx.user
        owner = ["-o", user, "-g", user]
        label = "Archive staged"
        self.staged = True
        self.run(
            label, ["sudo", "install", "-d", "-m", "700", *owner, self.stage]
        )
        for member in BENCH_INPUTS:
            self.run(
                label,
                ["sudo", "install", "-m", "600", *owner, "/dev/stdin"]
                + [os.path.join(self.stage, member)],
                stdin=member,
            )

    def unstage(self):
        if self.staged:
            self.system.run(["sudo", "rm", "-rf", self.stage])

    def empty_files(self):
        """Les dossiers public/files et private/files du site vidés : bench
        restore extrait par-dessus, sans retirer ce que la sauvegarde n'a
        pas. private/backups reste."""
        site = os.path.dirname(self.ctx.site_config)
        for folder in ("public", "private"):
            path = os.path.join(site, folder, "files")
            if not self.prod:
                if os.path.isdir(path):
                    for child in os.listdir(path):
                        full = os.path.join(path, child)
                        if os.path.isdir(full) and not os.path.islink(full):
                            shutil.rmtree(full)
                        else:
                            os.remove(full)
                self.done.append("Site files emptied")
                continue
            code, _out = self.system.run(["sudo", "test", "-d", path])
            if not code:
                self.run(
                    "Site files emptied",
                    ["sudo", "-u", self.ctx.user, "find", path]
                    + ["-mindepth", "1", "-delete"],
                )

    def read_conf(self, path=None, label="Root account for restore"):
        """Le fichier JSON `path` (common_site_config.json par défaut) lu,
        et son mode ; lève RestoreError, `label` en tête, quand il ne se lit
        pas ou n'est pas un objet JSON : le réécrire effacerait la
        configuration du bench (redis, ports, default_site) ou du site."""
        path = path or self.ctx.common_conf
        if not self.prod:
            try:
                mode = os.stat(path).st_mode & 0o777
                with open(path, encoding="utf-8") as f:
                    text = f.read()
            except OSError as e:
                raise RestoreError(f"{path} — {e}") from e
        else:
            text = self.output(label, ["sudo", "cat", path])
            stat = self.output(label, ["sudo", "stat", "-c", "%a", path])
            try:
                mode = int(stat.strip(), 8)
            except ValueError as e:
                raise RestoreError(f"{path} — {e}") from e
        try:
            data = json.loads(text)
        except ValueError as e:
            raise RestoreError(f"{path} — {e}") from e
        if not isinstance(data, dict):
            raise RestoreError(f"{path} — not a JSON object")
        return data, mode

    def write_conf(
        self, conf, mode, path=None, label="Root account for restore"
    ):
        """Écrit le fichier JSON `path` (common_site_config.json par
        défaut) au format de bench, au mode `mode` ; en production sous
        sudo, au compte de l'instance, par un fichier 0600 du dossier de
        travail."""
        path = path or self.ctx.common_conf
        if not self.prod:
            install_native.write_conf(path, conf, mode)
            return
        scratch = os.path.basename(path) + ".new"
        ops.write_private(
            os.path.join(self.work, scratch), lib_erpnext.dump_conf(conf)
        )
        user = self.ctx.user
        self.run(
            label,
            ["sudo", "install", "-m", f"{mode:o}", "-o", user, "-g", user]
            + ["/dev/stdin", path],
            stdin=scratch,
        )

    @contextlib.contextmanager
    def root_account(self):
        """Pose dans common_site_config.json, le temps du bloc, le compte
        d'administration MariaDB de l'instance et son mot de passe, que
        bench restore lit faute d'options (get_root_connection) ; le
        fichier passe à 0600 pendant ce temps, puis perd ces clés et
        reprend son mode, même quand le bloc lève. Un fichier qui ne se
        relit pas ensuite reprend le contenu lu avant le bloc, gardé en
        mémoire : le mot de passe d'administration n'y reste pas parce que
        la relecture a échoué. Une réécriture refusée lève RestoreError,
        qui nomme le fichier et les clés à retirer à la main."""
        password = self.ctx.secrets.get("DB_ROOT_PASSWORD")
        if not password:
            raise RestoreError(t("secrets.env holds no DB_ROOT_PASSWORD."))
        conf, mode = self.read_conf()
        self.write_conf(
            lib_erpnext.with_temp_conf(
                conf,
                {
                    "root_login": lib_erpnext.mariadb_admin(self.name),
                    "root_password": password,
                },
            ),
            0o600,
        )
        try:
            yield
        finally:
            path = self.ctx.common_conf
            try:
                current, _mode = self.read_conf()
            except RestoreError as e:
                print(
                    t(
                        "%s does not read back (%s): the content read"
                        " before the restore is written back."
                    )
                    % (path, e)
                )
                current = conf
            try:
                self.write_conf(lib_erpnext.without_temp_conf(current), mode)
            except (RestoreError, OSError) as e:
                raise RestoreError(
                    t(
                        "root_login and root_password stay in %s: remove"
                        " them by hand. %s"
                    )
                    % (path, e)
                ) from e

    def bench_restore(self, manifest):
        """bench restore de la base et des deux archives de fichiers, plus
        --install-app pour chaque application du bench absente de la
        sauvegarde."""
        args = ["restore", os.path.join(self.stage, "database.sql.gz")]
        args += [
            "--with-public-files",
            os.path.join(self.stage, "public-files.tar"),
            "--with-private-files",
            os.path.join(self.stage, "private-files.tar"),
            "--non-interactive",
        ]
        for app in ops.app_names(self.entry):
            if app not in manifest.get("apps", []):
                args += ["--install-app", app]
        with self.root_account():
            self.run("Database restored", ops.site_argv(self.ctx, *args))

    def encryption_key(self, key):
        """Pose `key` en encryption_key du site_config.json de la cible,
        à son mode, les autres clés intactes ; rien quand elle y est déjà."""
        label = "Encryption key restored"
        path = self.ctx.site_config
        conf, mode = self.read_conf(path, label)
        if conf.get("encryption_key") == key:
            return
        conf["encryption_key"] = key
        self.write_conf(conf, mode, path, label)
        self.done.append(label)

    def migrate(self):
        self.run("Database migrated", ops.site_argv(self.ctx, "migrate"))

    def admin(self):
        """Le mot de passe d'Administrator de secrets.env de la cible,
        reposé par install_native.SET_PASSWORD, lu sur l'entrée standard
        depuis un fichier 0600 du dossier de travail."""
        password = self.ctx.secrets.get("ADMIN_PASSWORD")
        if not password:
            return
        ops.write_private(
            os.path.join(self.work, "admin.pass"), password + "\n"
        )
        self.run(
            "Admin password set",
            ops.bench_python_argv(self.ctx, install_native.SET_PASSWORD),
            stdin="admin.pass",
        )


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
    with_encryption_key=False,
):
    """Restaure `archive` sur `name` ; 0, 1 (échec) ou 2 (non confirmé,
    ou base existante sans `force`). `restart_on_error` faux laisse les
    services de frappe arrêtés sur un échec, redis transitoires compris :
    le retour arrière d'une montée ne relance pas l'ancien code sur une
    base que le nouveau a migrée. `with_encryption_key` pose sur la cible
    l'encryption_key de l'archive (archived_key)."""
    if confirm != name:
        print(
            t("Restoring overwrites %s: retype its name with --confirm.")
            % name
        )
        return 2
    dest = os.path.join(root, backup.BACKUPS, name)
    common_archive.private_dir(dest)
    work = tempfile.mkdtemp(prefix=".restore-", dir=dest)
    services = ops.Services(name, entry, system, sleep or time.sleep)
    safety = None
    steps = None
    try:
        manifest = read_archive(archive, work)
        check_compatible(manifest, entry)
        key = archived_key(work, manifest) if with_encryption_key else None
        if not key and manifest.get("instance") != name:
            print(
                t(
                    "The backup comes from instance %s: on %s, the passwords"
                    " Frappe keeps encrypted (email accounts, API keys) only"
                    " decrypt with its encryption_key, which"
                    " --with-encryption-key sets from a backup made with"
                    " --with-secrets."
                )
                % (manifest.get("instance"), name)
            )
        try:
            pin = lib_erpnext.read_pin(root, entry.get("series"))
        except lib_erpnext.PinError as e:
            raise RestoreError(t("ERPNext pin unreadable: %s") % e) from e
        ctx = ops.context(name, entry, pin)
        steps = Steps(name, entry, ctx, work, system)
        # common_site_config.json se relit avant tout arrêt : illisible, il
        # arrêterait la restauration après le vidage des fichiers du site.
        steps.read_conf()
        if not has_file_command(system):
            raise RestoreError(
                t(
                    "bench restore needs the file command: install it"
                    " (sudo apt install file)."
                )
            )
        if ops.database_exists(name, entry, system):
            if not force:
                print(
                    t(
                        "The database %s exists: --force replaces it, after"
                        " a safety backup."
                    )
                    % entry["db_name"]
                )
                return 2
            # Une clé posée remplace celle de la cible : la sauvegarde de
            # sûreté la garde, avec ses autres secrets.
            safety = backup.create(
                name,
                entry,
                system,
                dest,
                f"pre-restore-{stamp}",
                with_secrets=bool(key),
                root=root,
            )
            if not safety:
                raise RestoreError(
                    t("The safety backup failed: nothing was restored.")
                )
            print(t("Safety backup: %s") % safety)
        steps.stage_inputs()
        services.stop()
        steps.done.append("Services stopped")
        steps.empty_files()
        steps.bench_restore(manifest)
        if key:
            steps.encryption_key(key)
        steps.migrate()
        steps.admin()
        for label in dict.fromkeys(steps.done):
            print(f"  ✓ {t(label)}")
        services.start()
        print(t("Restored from %s.") % os.path.basename(archive))
        return 0
    except Exception as e:
        # Toute erreur, prévue ou non, relance ce qu'elle a arrêté.
        reason = (
            e
            if isinstance(e, (RestoreError, ops.OpsError))
            else f"{type(e).__name__}: {e}"
        )
        print(t("Restore stopped: %s") % reason)
        if restart_on_error:
            services.recover()
        else:
            services.release()
        if safety:
            print(t("The state before the restore is in %s.") % safety)
        return 1
    finally:
        if steps:
            steps.unstage()
        shutil.rmtree(work, ignore_errors=True)
