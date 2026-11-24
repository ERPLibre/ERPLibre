#!/usr/bin/env python3
# © 2026 TechnoLibre (http://www.technolibre.ca)
# License AGPL-3.0 or later (http://www.gnu.org/licenses/agpl)
"""La démonstration officielle de Dolibarr, chargée dans une instance.

setup.py l'appelle pour « demo: official ». Elle refait, sans l'appeler,
ce que fait dev/initdemo/initdemo.sh, qui demande ses réponses par dialog,
passe le mot de passe de MariaDB en argv et efface documents/ jusqu'à
install.lock :

1. une sauvegarde de l'instance (backup.create), dont l'échec arrête tout ;
2. llx_accounting_account et llx_accounting_system ôtées, puis le vidage
   dev/initdemo/mysqldump_dolibarr_<x.y.z>.sql le plus récent chargé ;
3. updatedemo.php confirm, qui ramène les dates de la démonstration vers
   l'année courante ;
4. documents_demo/ copié dans le dossier de données, les modèles de
   htdocs/install/doctemplates/ dans doctemplates/, les images de
   htdocs/install/medias/ dans medias/image/ : rien n'est effacé, et
   install.lock et dolibarr.log de l'instance restent les siens ;
5. la base migrée de la version du vidage à celle de l'épinglage
   (upgrade.migrate_native) ;
6. les comptes : l'administrateur reprend le mot de passe de l'instance,
   tout autre compte est désactivé, aucune clé d'API ne reste, et la
   marque ERPLIBRE_SETUP_DEMO vaut « official ».

Le site est arrêté de l'étape 2 à la fin : personne n'ouvre une base à
moitié chargée, ni les scripts d'installation pendant la migration.
Les mots de passe voyagent par l'environnement (MYSQL_PWD) et par stdin,
jamais par argv. conf.php n'est pas touché : l'instance garde sa clé
dolibarr_main_instance_unique_id, et les valeurs que la démonstration a
chiffrées avec la sienne restent illisibles.

Seule une instance native de développement sur MariaDB la reçoit : le
vidage est un vidage MariaDB, et dev/initdemo n'existe que dans le
checkout de développement.
"""

import os
import re
import shlex
import shutil
import sys

new_path = os.path.normpath(
    os.path.join(os.path.dirname(__file__), "..", "..")
)
if new_path not in sys.path:
    sys.path.append(new_path)

from script.dolibarr import backup, debug, setup, upgrade  # noqa: E402

t = backup.t

_DUMP = re.compile(r"^mysqldump_dolibarr_(\d+)\.(\d+)\.(\d+)\.sql$")
# Le seul administrateur du vidage : un autre login n'y a pas de compte.
DEMO_ADMIN = "admin"
# Fichiers du dossier de données qui restent ceux de l'instance.
KEPT = ("install.lock", "dolibarr.log")
_DROP = (
    "DROP TABLE IF EXISTS llx_accounting_account;"
    " DROP TABLE IF EXISTS llx_accounting_system;"
)

# stdin : {"login", "password", "demo"}. Chaque compte actif autre que
# `login` est désactivé par User::setstatus(0), sous l'administrateur comme
# utilisateur courant (les déclencheurs le lisent). Les clés d'API sont
# vidées pour tous : celle de la démonstration est publique. Un login
# absent laisse tous les comptes désactivés et échoue : aucun compte au mot
# de passe public ne reste ouvert. Puis User::setPassword pose le mot de
# passe de l'instance, le compte est réactivé s'il ne l'était pas, et la
# marque de démonstration est posée.
_PHP_ACCOUNTS = (
    'require_once DOL_DOCUMENT_ROOT."/user/class/user.class.php";'
    + setup._PHP_FUNCTIONS
    + r"""
$in = erplibre_input();
foreach (array("login", "password", "demo") as $k) {
    if (!isset($in[$k]) || !is_string($in[$k]) || $in[$k] === "") {
        erplibre_fail(array("missing ".$k));
    }
}
$admin = new User($db);
$found = $admin->fetch(0, $in["login"]) > 0;
$keep = $found ? (int) $admin->id : 0;
if ($found) $user = $admin;
$r = $db->query("SELECT rowid FROM ".MAIN_DB_PREFIX."user"
    ." WHERE statut <> 0 AND rowid <> ".$keep);
if (!$r) erplibre_fail(array($db->lasterror()));
$ids = array();
while ($o = $db->fetch_object($r)) $ids[] = (int) $o->rowid;
$err = array();
foreach ($ids as $id) {
    $u = new User($db);
    if ($u->fetch($id) <= 0 || $u->setstatus(0) < 0) $err[] = "disable user ".$id;
}
if (!$db->query("UPDATE ".MAIN_DB_PREFIX."user SET api_key = NULL")) {
    $err[] = "api keys: ".$db->lasterror();
}
if (!$found) erplibre_fail(array_merge(array("no user ".$in["login"]), $err));
$p = $admin->setPassword($user, $in["password"]);
if (is_int($p) && $p <= 0) $err[] = "password: ".$admin->error;
if ((int) $admin->status !== 1 && $admin->setstatus(1) < 0) {
    $err[] = "enable ".$in["login"];
}
if ($err) erplibre_fail($err);
if (!erplibre_set("ERPLIBRE_SETUP_DEMO", $in["demo"])) {
    erplibre_fail(array("ERPLIBRE_SETUP_DEMO"));
}
echo "ERPLIBRE_SETUP_OK\n";
"""
)


def _initdemo(code_root):
    return os.path.join(code_root or "", "dev", "initdemo")


def dump_of(code_root):
    """(chemin, « x.y.z ») du vidage mysqldump_dolibarr_<x.y.z>.sql de
    dev/initdemo dont la version est la plus haute, comparée nombre par
    nombre ; None s'il n'y en a pas."""
    folder = _initdemo(code_root)
    try:
        names = os.listdir(folder)
    except OSError:
        return None
    found = []
    for n in names:
        m = _DUMP.match(n)
        if m:
            found.append((tuple(int(x) for x in m.groups()), n))
    if not found:
        return None
    version, n = max(found)
    return os.path.join(folder, n), ".".join(str(x) for x in version)


def refusal(entry, code_root):
    """Pourquoi la démonstration officielle est impossible sur `entry`,
    dont le code est à `code_root` ; "" si elle est possible."""
    db = entry.get("db", "mariadb")
    if db != "mariadb":
        return (
            t("The official demo needs MariaDB; this instance uses %s.") % db
        )
    if entry.get("runtime") == "container":
        return t("The official demo needs a native instance, not a container.")
    if entry.get("mode") != "dev":
        return t(
            "The official demo needs a development instance: dev/initdemo"
            " only comes with the development checkout."
        )
    if dump_of(code_root) is None:
        return t("No official demo dump in %s.") % _initdemo(code_root)
    login = entry.get("admin_login", DEMO_ADMIN)
    if login != DEMO_ADMIN:
        return t(
            'The official demo has no administrator but "%s"; this'
            " instance uses %s."
        ) % (DEMO_ADMIN, login)
    return ""


def copy_demo(entry):
    """Copie les fichiers de la démonstration dans le dossier de données,
    sans rien effacer ; un dossier source absent est sauté. Lève OSError."""
    code, data = entry["code_root"], entry["data_root"]
    install = os.path.join(code, "htdocs", "install")
    pairs = (
        (os.path.join(_initdemo(code), "documents_demo"), data),
        (
            os.path.join(install, "doctemplates"),
            os.path.join(data, "doctemplates"),
        ),
        (
            os.path.join(install, "medias"),
            os.path.join(data, "medias", "image"),
        ),
    )
    for src, dst in pairs:
        if os.path.isdir(src):
            shutil.copytree(
                src,
                dst,
                dirs_exist_ok=True,
                ignore=shutil.ignore_patterns(*KEPT),
            )


def _step(system, label, argv, env=None, stdin_path=None):
    code, out = system.run(argv, env=env, stdin_path=stdin_path)
    if code:
        raise upgrade.UpgradeError(f"{t(label)} — {upgrade._plain(out)}")


def lock_accounts(entry, system, password):
    """Le PHP de _PHP_ACCOUNTS pour l'administrateur de l'instance ; vrai
    si fait."""
    payload = {
        "login": entry.get("admin_login", DEMO_ADMIN),
        "password": password,
        "demo": "official",
    }
    return setup._write(debug.Target(entry, system), _PHP_ACCOUNTS, payload)


def _replace(name, entry, system, dump, version, pin_version, password):
    """Étapes 2 à 6 du module, site arrêté ; vrai si toutes ont réussi,
    sinon faux après avoir dit laquelle a échoué."""
    db = entry["db_name"]
    env = {"MYSQL_PWD": backup._secrets(entry).get("DB_PASSWORD", "")}
    initdemo = shlex.quote(_initdemo(entry["code_root"]))
    try:
        _step(
            system,
            "Demo tables dropped",
            ["mariadb", "-u", db, db, "-e", _DROP],
            env,
        )
        _step(system, "Demo dump loaded", ["mariadb", "-u", db, db], env, dump)
        _step(
            system,
            "Demo dates moved",
            ["sh", "-c", f"cd {initdemo} && exec php updatedemo.php confirm"],
        )
        try:
            copy_demo(entry)
        except OSError as e:
            raise upgrade.UpgradeError(f"{t('Demo files copied')} — {e}")
        upgrade.migrate_native(entry, system, version, pin_version)
    except upgrade.UpgradeError as e:
        print(e)
        return False
    return lock_accounts(entry, system, password)


def load(name, entry, system, root, pin_version, stamp):
    """Charge la démonstration officielle dans `name` (voir le module), le
    code étant à `pin_version` ; 0 fait, 1 échec. Rien n'est écrit si la
    démonstration est refusée, si son vidage est plus récent que le code,
    si le mot de passe de l'administrateur manque ou si la sauvegarde
    échoue. Le site est relancé même après un échec."""
    code_root = entry.get("code_root") or ""
    reason = refusal(entry, code_root)
    if reason:
        print(reason)
        return 1
    dump, version = dump_of(code_root)
    if upgrade._version(version) > upgrade._version(pin_version):
        print(
            t("The demo dump is %s, newer than the pinned code %s.")
            % (version, pin_version)
        )
        return 1
    password = backup._secrets(entry).get("ADMIN_PASSWORD", "")
    if not password:
        print(t("No administrator password in the secrets of %s.") % name)
        return 1
    archive = backup.create(
        name,
        entry,
        system,
        os.path.join(root, backup.BACKUPS, name),
        f"pre-demo-{stamp}",
    )
    if not archive:
        print(t("The backup failed: the demo is not loaded."))
        return 1
    upgrade.stop_dev(name, root)
    try:
        done = _replace(
            name, entry, system, dump, version, pin_version, password
        )
    finally:
        started = upgrade.start_dev(name, root)
    if not done:
        print(
            t("The demo is not complete; the instance before it is in %s.")
            % archive
        )
        return 1
    if started:
        print(t("%s does not start again: run.py start.") % name)
        return 1
    print(
        t("Official demo %s loaded, database migrated to %s.")
        % (version, pin_version)
    )
    print(
        t("Demo accounts disabled; %s keeps the password of the instance.")
        % entry.get("admin_login", DEMO_ADMIN)
    )
    print(
        t(
            "Encrypted demo values stay unreadable: the instance keeps its"
            " own key."
        )
    )
    return 0
