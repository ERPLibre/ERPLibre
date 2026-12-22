# © 2026 TechnoLibre (http://www.technolibre.ca)
# License AGPL-3.0 or later (http://www.gnu.org/licenses/agpl)
"""Briques d'un installateur natif qui pose uv, nvm et une unité --user.

Un installateur d'ERP sans Odoo (Tryton, ERPNext) tourne sous le python3 du
système de l'invité : ce module ne dépend que de la bibliothèque standard
et du moteur d'étapes de script/erp_common/steps.py. Chaque fonction qui
agit passe par le Runner reçu, si bien qu'un essai à blanc ou un Runner
factice de test voient tout ce qui serait lancé.

Ce qui s'y trouve :
- le système accepté : lecture de /etc/os-release et jugement d'un couple
  (ID, VERSION_ID) et d'une architecture contre des bornes reçues ;
- les téléchargements vérifiés par sha256, uv extrait de son archive, Node
  par nvm ;
- les paquets apt, constatés par dpkg-query avant d'être demandés ;
- la sonde des versions installées dans un venv, et la langue par défaut
  des installateurs ;
- l'unité systemd --user : linger, attente du gestionnaire du compte, puis
  daemon-reload, enable et l'action demandée ; l'argv de systemctl --user
  qui porte XDG_RUNTIME_DIR quand la session n'en a pas.
"""

import hashlib
import json
import os
import shlex
import shutil
import tarfile
import time

from script.erp_common.steps import StepError, t, tail

# Faisceau de certificats du système Debian et Ubuntu, où le déploiement
# QEMU dépose l'autorité du cache de téléchargement.
SYSTEM_CA_BUNDLE = "/etc/ssl/certs/ca-certificates.crt"

# Architectures acceptées, telles que platform.machine() les nomme.
SUPPORTED_MACHINES = ("x86_64", "amd64")

# Secondes d'attente du gestionnaire systemd du compte, que logind démarre
# de façon asynchrone après enable-linger.
USER_MANAGER_WAIT = 10

# Gabarits des téléchargements d'uv et de nvm.sh, remplis par la version
# épinglée de chaque outil.
UV_URL = (
    "https://github.com/astral-sh/uv/releases/download/{version}/"
    "uv-x86_64-unknown-linux-gnu.tar.gz"
)
NVM_URL = "https://raw.githubusercontent.com/nvm-sh/nvm/{version}/nvm.sh"

# bash -c qui charge nvm sans activer de version (--no-use) : sur une
# machine sans Node, l'activation automatique échoue et ferait échouer la
# ligne. Le premier argument est la version majeure de Node.
NVM_INSTALL = '. "$NVM_DIR/nvm.sh" --no-use; nvm install "$1"'
NVM_WHICH = '. "$NVM_DIR/nvm.sh" --no-use; nvm which "$1"'

# Versions installées dans un venv, rendues en JSON par son interpréteur :
# {nom de distribution: version}, les absentes omises.
PROBE_VERSIONS = (
    "import importlib.metadata as m, json, sys\n"
    "out = {}\n"
    "for name in sys.argv[1:]:\n"
    "    try:\n"
    "        out[name] = m.version(name)\n"
    "    except m.PackageNotFoundError:\n"
    "        pass\n"
    "print(json.dumps(out))\n"
)


# ---------------------------------------------------------------------------
# Système accepté
# ---------------------------------------------------------------------------


def version_tuple(text):
    """(24, 4) pour « 24.04 », (13,) pour « 13 », None si illisible."""
    parts = (text or "").strip().split(".")
    if not all(p.isdigit() for p in parts):
        return None
    return tuple(int(p) for p in parts)


def read_os_release(path="/etc/os-release"):
    """(ID, VERSION_ID) de `path`, ("", "") s'il ne se lit pas."""
    values = {}
    try:
        with open(path, encoding="utf-8") as f:
            for line in f:
                if "=" in line:
                    key, value = line.rstrip("\n").split("=", 1)
                    values[key] = value.strip().strip('"')
    except OSError:
        return "", ""
    return values.get("ID", "").lower(), values.get("VERSION_ID", "")


def system_support(
    os_id,
    version_id,
    machine,
    systems,
    refuse_machine,
    refuse_system,
    machines=SUPPORTED_MACHINES,
):
    """(True, "") si ce système est reçu, sinon (False, (clé, valeur)).

    `systems` associe un ID de /etc/os-release à (plus petite VERSION_ID
    admise, plus grande ou None sans borne), chacune en tuple de
    version_tuple ; la borne haute se compare sur sa propre longueur, si
    bien que (13,) admet « 13 » comme « 13.1 ». `refuse_machine` et
    `refuse_system` sont les clés i18n à %s des deux refus ; la valeur est
    l'architecture, ou le système suivi de sa version.
    """
    if (machine or "").lower() not in machines:
        return False, (refuse_machine, machine or "?")
    shown = f"{os_id or '?'} {version_id or ''}".strip()
    bounds = systems.get((os_id or "").lower())
    version = version_tuple(version_id)
    if bounds is None or version is None:
        return False, (refuse_system, shown)
    low, high = bounds
    if version < low or (high is not None and version[: len(high)] > high):
        return False, (refuse_system, shown)
    return True, ""


def refusal_text(reason, translate=lambda key: key):
    """Le texte d'un refus de system_support, traduit par `translate`."""
    key, value = reason
    return translate(key) % value


def default_lang():
    """« en » si l'outillage TODO est réglé en anglais, « fr » sinon,
    « fr » aussi quand script/todo ne s'importe pas."""
    try:
        from script.todo.todo_i18n import get_lang

        return "en" if get_lang() == "en" else "fr"
    except Exception:
        return "fr"


def probe_versions(runner, python, names):
    """{distribution: version} des distributions `names` installées pour
    l'interpréteur `python` (PROBE_VERSIONS) ; {} s'il manque ou si la
    sonde ne rend pas de JSON."""
    if not os.path.exists(python):
        return {}
    res = runner.probe([python, "-c", PROBE_VERSIONS, *names])
    if not res or res[0]:
        return {}
    try:
        return json.loads(res[1].strip().splitlines()[-1])
    except (ValueError, IndexError):
        return {}


def valid_email(email):
    """Vrai pour une adresse qui passe telle quelle dans argv : ASCII
    imprimable sans espace, une arobase entre deux parties non vides, et
    rien qui ressemble à une option."""
    email = email or ""
    local, at, domain = email.partition("@")
    return (
        bool(at and local and "." in domain)
        and not email.startswith("-")
        and all(33 <= ord(c) < 127 for c in email)
    )


# ---------------------------------------------------------------------------
# Fichiers et téléchargements
# ---------------------------------------------------------------------------


def mkdirs(runner, *paths, mode=0o700):
    """Crée chaque dossier absent de `paths` au mode `mode` ; à blanc,
    l'annonce. Un dossier qui existe garde ses droits : ~/.config/systemd/user
    appartient au compte, pas à l'instance."""
    for path in paths:
        if os.path.isdir(path):
            continue
        if runner.dry_run:
            runner.out(f"      [dry-run] mkdir {path} ({oct(mode)})")
            continue
        os.makedirs(path, mode=mode, exist_ok=True)
        os.chmod(path, mode)


def sha256_of(path):
    """Empreinte sha256 hexadécimale du fichier `path`, None s'il manque."""
    h = hashlib.sha256()
    try:
        with open(path, "rb") as f:
            for block in iter(lambda: f.read(1 << 20), b""):
                h.update(block)
    except OSError:
        return None
    return h.hexdigest()


def download(runner, url, dest, sha256):
    """Pose `url` en `dest`, vérifié par `sha256` ; vrai s'il a fallu tirer.

    Un fichier déjà là et conforme n'est pas retéléchargé. Le
    téléchargement va dans « <dest>.part » et ne prend son nom qu'une fois
    la somme vérifiée : un fichier à son nom est toujours le bon. Une somme
    fausse lève StepError et efface la copie.
    """
    if sha256_of(dest) == sha256:
        return False
    part = dest + ".part"
    code, out = runner.run(["curl", "-fsSL", "--retry", "3", "-o", part, url])
    if code:
        raise StepError(t("Cannot download %s.") % url, tail(out))
    if runner.dry_run:
        return True
    got = sha256_of(part)
    if got != sha256:
        try:
            os.remove(part)
        except OSError:
            pass
        raise StepError(
            t("Checksum mismatch for %s: expected %s, got %s.")
            % (url, sha256, got),
            resumable=False,
        )
    os.replace(part, dest)
    return True


def typed_yes(answer):
    """Un oui tapé, rien d'autre : une réponse vide vaut non."""
    return (answer or "").strip().lower() in ("y", "yes", "o", "oui")


# ---------------------------------------------------------------------------
# Paquets apt
# ---------------------------------------------------------------------------


def installed_packages(runner, names):
    """Les paquets apt de `names` déjà installés (sondes sans sudo)."""
    found = []
    for name in names:
        res = runner.probe(["dpkg-query", "-W", "-f=${Status}", name])
        if res and res[0] == 0 and "install ok installed" in res[1]:
            found.append(name)
    return found


def install_packages(runner, packages, yes, ask=input):
    """Installe par apt-get les paquets absents de `packages`.

    Rend « already done » sans paquet manquant, « ok » après installation.
    Les commandes s'affichent avant de tourner ; sans `yes`, `ask` pose la
    question et seul un oui tapé les lance. Lève StepError sur un refus ou
    un échec d'apt-get.
    """
    from script.todo import todo_install

    present = installed_packages(runner, packages)
    missing = [p for p in packages if p not in present]
    if not missing:
        return t("already done")
    commands = [
        todo_install.refresh_command("apt-get"),
        todo_install.install_command(missing, "apt-get"),
    ]
    for cmd in commands:
        runner.out(f"      {t('Will execute:')} {shlex.join(cmd)}")
    if not yes and not runner.dry_run:
        if not typed_yes(ask(f"      {t('Install these packages? (y/N): ')}")):
            raise StepError(t("Packages refused, nothing installed."))
    for cmd in commands:
        code, out = runner.run(cmd)
        if code:
            raise StepError(t("Package installation failed."), tail(out))
    return t("ok")


# ---------------------------------------------------------------------------
# uv et Node
# ---------------------------------------------------------------------------


def install_uv(runner, uv, version, url, sha256, downloads):
    """Pose le binaire `uv` de la version `version`, tiré de l'archive
    `url` vérifiée par `sha256` et gardée sous `downloads`.

    Un binaire déjà là qui se dit de cette version n'est pas touché. Le
    binaire s'écrit à côté puis prend sa place, exécutable. Rend le texte
    de l'étape ; lève StepError sans binaire dans l'archive.
    """
    if os.path.exists(uv):
        res = runner.probe([uv, "--version"])
        if res and res[0] == 0 and version in res[1].split():
            return t("already done")
    mkdirs(runner, os.path.dirname(downloads), downloads, os.path.dirname(uv))
    archive = os.path.join(downloads, f"uv-{version}.tar.gz")
    download(runner, url, archive, sha256)
    if runner.dry_run:
        runner.out(f"      [dry-run] extract uv from {archive}")
        return t("ok")
    with tarfile.open(archive) as tar:
        member = next(
            (m for m in tar.getmembers() if m.name.endswith("/uv")), None
        )
        if member is None or not member.isfile():
            raise StepError(t("No uv binary in %s.") % archive)
        src = tar.extractfile(member)
        part = uv + ".part"
        with open(part, "wb") as f:
            shutil.copyfileobj(src, f)
    os.chmod(part, 0o755)
    os.replace(part, uv)
    return f"uv {version}"


def install_node(runner, nvm_dir, nvm_url, nvm_sha256, node, env):
    """Pose nvm.sh dans `nvm_dir`, vérifié par `nvm_sha256`, puis Node de
    la version majeure `node` par nvm, sous l'environnement `env`.

    Un Node que « nvm which » trouve déjà n'est pas réinstallé. Rend le
    texte de l'étape ; lève StepError quand nvm échoue.
    """
    mkdirs(runner, os.path.dirname(nvm_dir), nvm_dir)
    download(runner, nvm_url, os.path.join(nvm_dir, "nvm.sh"), nvm_sha256)
    # Une sonde ne reçoit pas d'environnement : NVM_DIR passe par env.
    res = runner.probe(
        ["env", f"NVM_DIR={nvm_dir}", "bash", "-c", NVM_WHICH, "bash", node]
    )
    if res and res[0] == 0:
        return t("already done")
    code, out = runner.run(["bash", "-c", NVM_INSTALL, "bash", node], env=env)
    if code:
        raise StepError(t("nvm cannot install Node %s.") % node, tail(out))
    return f"Node {node}"


# ---------------------------------------------------------------------------
# Unité systemd --user
# ---------------------------------------------------------------------------


def user_unit_dir():
    """~/.config/systemd/user, XDG_CONFIG_HOME respecté."""
    base = os.environ.get("XDG_CONFIG_HOME") or os.path.join(
        os.path.expanduser("~"), ".config"
    )
    return os.path.join(base, "systemd", "user")


def user_runtime_dir(uid):
    """Dossier d'exécution du compte : XDG_RUNTIME_DIR, /run/user/<uid>
    à défaut."""
    return os.environ.get("XDG_RUNTIME_DIR") or f"/run/user/{uid}"


def wait_user_manager(
    uid, tries=USER_MANAGER_WAIT, exists=os.path.exists, sleep=time.sleep
):
    """Vrai dès que le gestionnaire systemd du compte écoute.

    logind ne fait que mettre en file le démarrage de user@<uid>.service :
    sans session de connexion (sudo -u, cron, cloud-init), enable-linger
    rend la main avant que le gestionnaire n'ouvre ses sockets, et
    systemctl --user échoue faute de bus. La sonde attend, une seconde à
    la fois et `tries` fois au plus, la socket privée de systemd ou le bus
    du compte.
    """
    runtime = user_runtime_dir(uid)
    sockets = (
        os.path.join(runtime, "systemd", "private"),
        os.path.join(runtime, "bus"),
    )
    for attempt in range(tries):
        if any(exists(path) for path in sockets):
            return True
        if attempt + 1 < tries:
            sleep(1)
    return False


def user_bus_env(uid):
    """XDG_RUNTIME_DIR que systemctl --user exige, quand il manque.

    Une session ouverte par sudo ou su n'en hérite pas, et systemctl
    --user ne trouve alors pas le gestionnaire du compte.
    """
    if os.environ.get("XDG_RUNTIME_DIR"):
        return None
    return {"XDG_RUNTIME_DIR": f"/run/user/{uid}"}


def user_systemctl(uid, *args):
    """argv de « systemctl --user `args` » pour le compte `uid`, précédé de
    « env XDG_RUNTIME_DIR=… » quand la session n'en a pas : cet argv se
    lance tel quel, sans environnement à transmettre."""
    env = user_bus_env(uid) or {}
    prefix = ["env", *(f"{k}={v}" for k, v in env.items())] if env else []
    return [*prefix, "systemctl", "--user", *args]


def user_unit_active(runner, uid, unit):
    """Vrai si l'unité systemd --user `unit` tourne ; la sonde passe par
    user_systemctl, une sonde ne recevant pas d'environnement."""
    res = runner.probe(user_systemctl(uid, "is-active", "--quiet", unit))
    return bool(res) and res[0] == 0


def enable_user_unit(runner, user, uid, unit, action=None, wait=None):
    """Active l'unité systemd --user `unit` du compte `user` (`uid`).

    Pose linger s'il manque, pour que le gestionnaire du compte démarre
    avec la machine, attend ce gestionnaire par `wait` (wait_user_manager
    par défaut, sauf à blanc), puis lance daemon-reload, enable et, si
    `action` est donné (« start », « restart », « try-restart »), cette
    action sur l'unité. Lève StepError à la première commande qui échoue.
    """
    wait = wait or wait_user_manager
    res = runner.probe(
        ["loginctl", "show-user", user, "--property=Linger", "--value"]
    )
    if not (res and res[0] == 0 and res[1].strip() == "yes"):
        code, out = runner.run(["sudo", "loginctl", "enable-linger", user])
        if code:
            raise StepError(
                t("Cannot enable linger for %s.") % user, tail(out)
            )
    if not runner.dry_run and not wait(uid):
        raise StepError(
            t("The systemd manager of %s does not start: no socket in %s.")
            % (user, user_runtime_dir(uid))
        )
    env = user_bus_env(uid)
    commands = [
        ["systemctl", "--user", "daemon-reload"],
        ["systemctl", "--user", "enable", unit],
    ]
    if action:
        commands.append(["systemctl", "--user", action, unit])
    for argv in commands:
        code, out = runner.run(argv, env=env)
        if code:
            raise StepError(
                t("systemctl --user does not answer: %s") % shlex.join(argv),
                tail(out),
            )
