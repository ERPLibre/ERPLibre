#!/usr/bin/env python3
# © 2026 TechnoLibre (http://www.technolibre.ca)
# License AGPL-3.0 or later (http://www.gnu.org/licenses/agpl)
"""Exécuteurs d'un plan : cette machine (`LocalRunner`) ou un hôte SSH
(`SshRunner`).

Les deux exécutent les mêmes étapes ; seule change la façon de lancer un
argv. En local, `[sudo -n] [env K=V…] argv` ; en SSH, la même commande,
citée mot à mot par `shlex.quote`, après `ssh … -- user@hôte`, sur une
connexion maîtresse (ControlMaster) ouverte une fois.

Un secret ne voyage que par stdin :

- un fichier au contenu secret part sur le stdin du script d'écriture ;
- une variable d'environnement secrète part en tête de stdin, une ligne
  `NOM=valeur` par variable puis une ligne vide, et `ENV_WRAPPER` les
  exporte avant d'exécuter la commande. L'enveloppe se place APRÈS sudo,
  qui remet l'environnement à zéro.

Aucun secret n'entre dans `os.environ` de ce processus, ni dans le `env=`
d'un enfant, ni dans un argv.

sudo suit `sudo_mode` :

- « nopasswd » : `sudo -n`, tout se capture ;
- « cached » (défaut local) : l'appelant a lancé `sudo -v` dans le
  terminal, les étapes partagent ce ticket par `sudo -n`. Pendant
  `apply`, un fil prolonge ce ticket par `sudo -n -v` toutes les
  SUDO_KEEPALIVE_SECONDS, sans jamais rien demander : une longue étape
  sans sudo (compilation, `docker build`) ne le laisse pas expirer sous
  les étapes suivantes ;
- « tty » (SSH sans sudo sans mot de passe) : chaque étape sudo passe par
  `ssh -t`, terminal hérité, et `sudo` peut demander le mot de passe. Un
  stdin ne traverse pas ce pseudo-terminal : il est d'abord déposé, sans
  sudo, dans un fichier 0600 de `~/.cache/erplibre-deploy` (umask 077),
  que la commande sudo lit par redirection puis efface. Une sortie à
  capturer prend le chemin inverse.

root (euid 0 en local, uid 0 dans les faits ou utilisateur SSH « root »)
lance ses étapes privilégiées sans sudo : un hôte sans le paquet sudo
les exécute quand même.

Compatible Python 3.8, bibliothèque standard seulement.
"""

from __future__ import annotations

import math
import os
import re
import shlex
import shutil
import subprocess
import tempfile
import threading
import time
from dataclasses import dataclass, replace
from typing import Callable, Dict, List, Optional, Tuple

from . import (
    certificate,
    compose,
    dns_record,
    dockerhub,
    firewall,
    odoo_conf,
    probe,
)
from .common import (
    FACTS_SCRIPT,
    DeployLocalError,
    HostFacts,
    Message,
    ProbeError,
    Secret,
    ValidationError,
    check_identifier,
    check_ip,
    check_line_value,
    check_ssh_host,
    check_ssh_user,
    parse_facts,
    redact,
)
from .plan import FileWrite, Plan, Step, quote_argv

SUDO_MODES = ("nopasswd", "cached", "tty")

# Exporte chaque ligne « NOM=valeur » lue sur stdin jusqu'à la première
# ligne vide, puis remplace le shell par la commande : le reste de stdin
# lui revient intact (`read` du shell lit un octet à la fois sur un tube).
ENV_WRAPPER = (
    'while IFS= read -r l && [ -n "$l" ]; do export "$l"; done; exec "$@"'
)

# Écriture d'un fichier d'un bloc, sous sudo ou sur un hôte SSH, contenu
# sur stdin. Arguments : $1 chemin, $2 mode, $3 propriétaire (vide =
# inchangé), $4 mode des répertoires créés, $5 1 = sauvegarde, $6
# horodatage. umask 077 : le fichier temporaire naît 0600 et ne s'élargit
# qu'au chmod final ; `cp -p` garde le mode de l'original. La première
# sauvegarde d'une application l'emporte (pas d'écrasement), et c'est elle
# que « file.restore » remet en place.
WRITE_SCRIPT = (
    "umask 077\n"
    'd=$(dirname "$1")\n'
    '[ -d "$d" ] || mkdir -p -m "$4" "$d" || exit 1\n'
    'if [ "$5" = 1 ] && [ -e "$1" ] && [ ! -e "$1.bak-$6" ]; then\n'
    '  cp -p "$1" "$1.bak-$6" || exit 1\n'
    "fi\n"
    't="$1.tmp.$$"\n'
    'if cat > "$t" && chmod "$2" "$t" && { [ -z "$3" ] || chown "$3" "$t"; }'
    ' && mv -f "$t" "$1"; then exit 0; fi\n'
    'rm -f "$t"\n'
    "exit 1\n"
)

# Dépôt d'un fichier temporaire 0600 dans ~/.cache/erplibre-deploy (0700),
# contenu sur stdin ; imprime son chemin. Un dépôt de plus de STAGE_MAX_AGE
# minutes est d'abord retiré : celui qu'une connexion coupée ou un Ctrl-C
# aurait laissé, contenu secret compris, ne survit pas au passage suivant.
# La borne dépasse la plus longue étape capturée (certbot, CERTBOT_TIMEOUT).
STAGE_MAX_AGE = 60
STAGE_SCRIPT = (
    "umask 077\n"
    'd="$HOME/.cache/erplibre-deploy"\n'
    'mkdir -p "$d" && chmod 700 "$d" || exit 1\n'
    'find "$d" -type f -mmin +%d -exec rm -f -- {} + 2>/dev/null\n'
    % STAGE_MAX_AGE
    + 'f=$(mktemp "$d/XXXXXXXXXX") || exit 1\n'
    'cat > "$f" || { rm -f "$f"; exit 1; }\n'
    'printf "%s\\n" "$f"\n'
)

# Les clés de ctx qu'un « @clé » d'argument peut désigner : une valeur
# qu'une étape précédente a produite sur la cible.
SUBSTITUTABLE = ("image", "public-ip-4", "public-ip-6")

# Intervalle entre deux `sudo -n -v` du fil qui entretient le ticket
# « cached » pendant `apply`. Bien en deçà du timestamp_timeout de sudo
# (5 min par défaut, 15 sur Debian et Ubuntu), comme el_sudo_keepalive de
# script/install/lib_non_interactive.sh.
SUDO_KEEPALIVE_SECONDS = 60.0

# Délai laissé à un processus au terminal pour se terminer sur SIGTERM
# (et remettre le terminal en mode normal) avant SIGKILL.
_TERM_GRACE_SECONDS = 5

# Retour arrière d'un fichier en un seul appel, sous sudo au besoin. $1
# sauvegarde, $2 fichier, $3 lien (facultatif). Le test d'existence et la
# remise en place tournent dans le même shell : un sudo refusé ou une
# connexion perdue n'exécute ni l'un ni l'autre, et n'est jamais lu comme
# « pas de sauvegarde », qui supprimerait le fichier.
RESTORE_SCRIPT = (
    'if [ -e "$1" ]; then exec cp -p "$1" "$2"; fi\n'
    'exec rm -f -- "$2" ${3:+"$3"}\n'
)
# La même remise en place, sans retrait : un fichier neuf reste.
RESTORE_KEEP_SCRIPT = 'if [ -e "$1" ]; then exec cp -p "$1" "$2"; fi\n'

# Une commande sudo en mode tty reçoit TERM à l'échéance de son étape,
# puis KILL après ce délai (`timeout -k`), sur l'hôte.
TTY_KILL_AFTER = 10
# Une connexion SSH qui ne répond plus est fermée après INTERVAL × COUNT
# secondes : ssh se termine au lieu d'attendre sans fin.
SSH_ALIVE_INTERVAL = 15
SSH_ALIVE_COUNT = 4

_STOP_WAIT_SECONDS = 10.0
_STOP_POLL_SECONDS = 0.5


@dataclass
class StepResult:
    step_id: str
    rc: int
    output: str
    seconds: float
    skipped: bool = False

    def to_dict(self) -> dict:
        return {
            "step_id": self.step_id,
            "rc": self.rc,
            "output": self.output,
            "seconds": round(self.seconds, 3),
            "skipped": self.skipped,
        }


def _timestamp() -> str:
    return time.strftime("%Y%m%d-%H%M%S")


def _feed(stream, data: str) -> None:
    try:
        if data:
            stream.write(data)
        stream.close()
    except (BrokenPipeError, OSError, ValueError):
        pass


def _split_env(env) -> Tuple[Dict[str, str], Dict[str, Secret]]:
    """(valeurs ordinaires, secrets) ; chaque nom passe check_identifier."""
    plain: Dict[str, str] = {}
    secret: Dict[str, Secret] = {}
    for key, value in (env or {}).items():
        check_identifier(key)
        if isinstance(value, Secret):
            check_line_value(value.reveal())
            secret[key] = value
        else:
            plain[key] = check_line_value(str(value))
    return plain, secret


def _env_prefix(plain: Dict[str, str]) -> List[str]:
    if not plain:
        return []
    return ["env"] + ["%s=%s" % (k, v) for k, v in plain.items()]


class Runner:
    """Base commune ; `_spawn` (lancer un argv) est propre à chaque cible.

    `confirm` est posé par le menu ou la CLI : il pose une question à
    l'opérateur (un Message, que l'appelant traduit) et rend sa réponse ;
    None, personne ne peut répondre.
    """

    target = "local"
    confirm: Optional[Callable[[Message], bool]] = None

    def __init__(
        self,
        dry_run: bool = False,
        sudo_mode: Optional[str] = "cached",
        popen=subprocess.Popen,
        sleep: Callable[[float], None] = time.sleep,
    ):
        if sudo_mode is not None and sudo_mode not in SUDO_MODES:
            raise ValidationError("Unknown sudo mode: {mode}", mode=sudo_mode)
        self.dry_run = dry_run
        self.sudo_mode = sudo_mode
        self._popen = popen
        self._sleep = sleep
        self._facts: Optional[HostFacts] = None
        self._ts: Optional[str] = None

    # -- à fournir par la cible ---------------------------------------- #
    def _is_local(self) -> bool:
        return False

    def _spawn(
        self,
        argv: List[str],
        *,
        sudo: bool,
        cwd: Optional[str],
        env: Dict[str, str],
        data: Optional[str],
        timeout: Optional[float],
        mode: str,
        on_output=None,
    ) -> Tuple[int, str]:
        raise NotImplementedError

    def effective_sudo_mode(self) -> str:
        return self.sudo_mode or "cached"

    # -- lancement ------------------------------------------------------- #
    def _exec(
        self,
        full: List[str],
        *,
        cwd: Optional[str],
        data: Optional[str],
        timeout: Optional[float],
        mode: str,
        on_output=None,
    ) -> Tuple[int, str]:
        """Lance `full` en local. `mode` : « merge » (stdout+stderr, ligne à
        ligne vers `on_output`), « stdout » (stdout seul ; stderr rendu sur
        échec), « inherit » (terminal hérité, rien de capturé).

        Un délai expiré en « inherit » envoie SIGTERM puis, après
        _TERM_GRACE_SECONDS, SIGKILL : ssh et sudo remettent le terminal
        en mode normal sur SIGTERM, jamais sur SIGKILL."""
        stdin = subprocess.PIPE if data is not None else None
        try:
            if mode == "inherit":
                proc = self._popen(full, cwd=cwd, stdin=stdin, text=True)
                if data is not None:
                    _feed(proc.stdin, data)
                try:
                    return proc.wait(timeout=timeout), ""
                except subprocess.TimeoutExpired:
                    proc.terminate()
                    try:
                        proc.wait(timeout=_TERM_GRACE_SECONDS)
                    except subprocess.TimeoutExpired:
                        proc.kill()
                        proc.wait()
                    return 124, "timeout"
            if mode == "stdout":
                proc = self._popen(
                    full,
                    cwd=cwd,
                    stdin=stdin if data is not None else subprocess.DEVNULL,
                    stdout=subprocess.PIPE,
                    stderr=subprocess.PIPE,
                    text=True,
                )
                try:
                    out, err = proc.communicate(input=data, timeout=timeout)
                except subprocess.TimeoutExpired:
                    proc.kill()
                    proc.communicate()
                    return 124, "timeout"
                rc = proc.returncode
                return rc, (out or "") if rc == 0 else (err or out or "")
            proc = self._popen(
                full,
                cwd=cwd,
                stdin=stdin if data is not None else subprocess.DEVNULL,
                stdout=subprocess.PIPE,
                stderr=subprocess.STDOUT,
                text=True,
            )
        except OSError as err:
            return 127, str(err)
        if data is not None:
            threading.Thread(
                target=_feed, args=(proc.stdin, data), daemon=True
            ).start()
        expired = []
        timer = None
        if timeout:

            def _kill():
                expired.append(True)
                try:
                    proc.kill()
                except OSError:
                    pass

            timer = threading.Timer(timeout, _kill)
            timer.daemon = True
            timer.start()
        lines = []
        try:
            for line in proc.stdout:
                lines.append(line)
                if on_output is not None:
                    on_output(line.rstrip("\n"))
            rc = proc.wait()
        finally:
            if timer is not None:
                timer.cancel()
            try:
                proc.stdout.close()
            except (OSError, AttributeError):
                pass
        if expired:
            return 124, "".join(lines) + "timeout"
        return rc, "".join(lines)

    def _prepare(
        self, argv, env, stdin
    ) -> Tuple[List[str], Dict[str, str], Optional[str]]:
        """(argv, env ordinaire, données de stdin) : les variables secrètes
        passent en tête de stdin et l'argv s'enveloppe d'ENV_WRAPPER."""
        plain, secret = _split_env(env)
        argv = [str(a) for a in argv]
        data = stdin.reveal() if isinstance(stdin, Secret) else stdin
        if secret:
            head = "".join(
                "%s=%s\n" % (k, v.reveal()) for k, v in secret.items()
            )
            data = head + "\n" + (data or "")
            argv = ["sh", "-c", ENV_WRAPPER, "sh"] + argv
        return argv, plain, data

    def run(
        self,
        argv: List[str],
        *,
        sudo: bool = False,
        cwd: Optional[str] = None,
        env: Optional[Dict[str, object]] = None,
        stdin=None,
        timeout: Optional[float] = None,
        tty: bool = False,
        capture: bool = True,
        on_output=None,
    ) -> Tuple[int, str]:
        """(code, sortie) de `argv` sur la cible. `tty` ou `capture=False` :
        le terminal est hérité et la sortie n'est pas rendue."""
        argv, plain, data = self._prepare(argv, env, stdin)
        mode = "inherit" if (tty or not capture) else "merge"
        if mode == "inherit" and data is not None and tty:
            raise ValidationError("An interactive step cannot read stdin")
        return self._spawn(
            argv,
            sudo=sudo,
            cwd=cwd,
            env=plain,
            data=data,
            timeout=timeout,
            mode=mode,
            on_output=on_output,
        )

    def run_stdout(
        self, argv, *, sudo=False, cwd=None, env=None, stdin=None, timeout=60
    ) -> Tuple[int, str]:
        """Comme `run`, stdout seul (stderr n'est rendu que sur échec) :
        pour un contenu de fichier qu'un avertissement de sudo ou de
        l'outil ne doit pas polluer."""
        argv, plain, data = self._prepare(argv, env, stdin)
        return self._spawn(
            argv,
            sudo=sudo,
            cwd=cwd,
            env=plain,
            data=data,
            timeout=timeout,
            mode="stdout",
        )

    def capture(
        self, argv, *, sudo: bool = False, timeout: float = 10, stdin=None
    ) -> Tuple[int, str]:
        """`run` capturé, qui ne lève jamais (127 sur un refus)."""
        try:
            return self.run(argv, sudo=sudo, timeout=timeout, stdin=stdin)
        except (DeployLocalError, OSError) as err:
            return 127, str(err)

    # -- fichiers -------------------------------------------------------- #
    def read_file(self, path: str, sudo: bool = False) -> Optional[str]:
        """Le contenu du fichier, None s'il ne se lit pas. Jamais journalisé."""
        if self._is_local() and not sudo:
            try:
                with open(path, encoding="utf-8") as handle:
                    return handle.read()
            except (OSError, UnicodeDecodeError):
                return None
        rc, out = self.run_stdout(["cat", "--", path], sudo=sudo)
        return out if rc == 0 else None

    def exists(self, path: str, sudo: bool = False) -> bool:
        if self._is_local() and not sudo:
            return os.path.lexists(path)
        return self.capture(["test", "-e", path], sudo=sudo)[0] == 0

    def file_mode(self, path: str, sudo: bool = False) -> Optional[int]:
        if self._is_local() and not sudo:
            try:
                return os.stat(path).st_mode & 0o7777
            except OSError:
                return None
        rc, out = self.run_stdout(["stat", "-c", "%a", "--", path], sudo=sudo)
        text = (out or "").strip()
        if rc != 0 or not re.match(r"^[0-7]{3,4}$", text):
            return None
        return int(text, 8)

    def write_file(self, fw: FileWrite) -> Tuple[int, str]:
        """Écrit `fw` d'un bloc ; le mode final est posé avant le premier
        octet visible sous le nom définitif (fichier temporaire puis
        renommage)."""
        if fw.unless_exists and self.exists(fw.path, sudo=fw.sudo):
            return 0, "exists, kept: %s" % fw.path
        ts = self._ts or _timestamp()
        if self._is_local() and not fw.sudo:
            return self._local_write(fw, ts)
        rc, out = self.run(
            [
                "sh",
                "-c",
                WRITE_SCRIPT,
                "sh",
                fw.path,
                "%04o" % fw.mode,
                fw.owner or "",
                "%04o" % fw.effective_mkdir_mode(),
                "1" if fw.backup else "0",
                ts,
            ],
            sudo=fw.sudo,
            stdin=fw.content if fw.content is not None else "",
        )
        return rc, out if rc else "wrote %s" % fw.path

    def _local_write(self, fw: FileWrite, ts: str) -> Tuple[int, str]:
        content = (
            fw.content.reveal()
            if isinstance(fw.content, Secret)
            else (fw.content or "")
        )
        path = fw.path
        directory = os.path.dirname(path) or "."
        tmp = None
        try:
            self._local_mkdirs(directory, fw.effective_mkdir_mode())
            if fw.backup and os.path.isfile(path):
                backup = "%s.bak-%s" % (path, ts)
                if not os.path.lexists(backup):
                    original = os.stat(path).st_mode & 0o7777
                    with open(path, "rb") as src:
                        raw = src.read()
                    fd = os.open(
                        backup, os.O_CREAT | os.O_EXCL | os.O_WRONLY, original
                    )
                    with os.fdopen(fd, "wb") as dst:
                        os.fchmod(dst.fileno(), original)
                        dst.write(raw)
            tmp = "%s.tmp.%d" % (path, os.getpid())
            fd = os.open(tmp, os.O_CREAT | os.O_EXCL | os.O_WRONLY, fw.mode)
            with os.fdopen(fd, "w", encoding="utf-8") as handle:
                os.fchmod(handle.fileno(), fw.mode)
                handle.write(content)
            if fw.owner:
                user, _sep, group = fw.owner.partition(":")
                shutil.chown(tmp, user or None, group or None)
            os.replace(tmp, path)
            tmp = None
        except (OSError, LookupError) as err:
            return 1, str(err)
        finally:
            if tmp is not None and os.path.lexists(tmp):
                try:
                    os.unlink(tmp)
                except OSError:
                    pass
        return 0, "wrote %s" % path

    @staticmethod
    def _local_mkdirs(directory: str, mode: int) -> None:
        missing = []
        current = directory
        while current and not os.path.isdir(current):
            missing.append(current)
            parent = os.path.dirname(current)
            if parent == current:
                break
            current = parent
        for path in reversed(missing):
            os.mkdir(path, mode)
            os.chmod(path, mode)

    # -- sudo et faits --------------------------------------------------- #
    def sudo_ready(self) -> bool:
        """Vrai si `sudo -n true` passe maintenant (ticket ou NOPASSWD)."""
        return (
            self._spawn(
                ["sudo", "-n", "true"],
                sudo=False,
                cwd=None,
                env={},
                data=None,
                timeout=10,
                mode="merge",
            )[0]
            == 0
        )

    def facts(self, refresh: bool = False) -> HostFacts:
        """Les faits de la cible, en cache ; FACTS_SCRIPT part sur stdin."""
        if self._facts is None or refresh:
            rc, out = self.capture(
                ["sh", "-s"], stdin=FACTS_SCRIPT, timeout=60
            )
            facts = parse_facts(out, target=self.target)
            if not facts.user and rc != 0:
                raise ProbeError(
                    "Cannot read the host facts on {target}: {output}",
                    target=self.target,
                    output=(out or "").strip()[-200:],
                )
            self._facts = facts
        return self._facts

    def close(self) -> None:
        pass

    def alive(self) -> bool:
        """Vrai : une cible locale n'a pas de connexion à perdre."""
        return True

    def sudo_needs_terminal(self) -> bool:
        """Vrai quand une étape sudo demanderait un mot de passe.

        Ici, sans ticket ni NOPASSWD (`sudo -n true` refusé) pour un
        utilisateur qui n'est pas root : la saisie se fait alors dans le
        terminal, jamais dans un écran plein qui l'avalerait.
        """
        if self._is_local() and os.geteuid() == 0:
            return False
        return not self.sudo_ready()

    def refresh_sudo(self) -> bool:
        """Renouvelle le ticket sudo dont les étapes suivantes ont besoin.

        Vrai ici : seul un LocalRunner en mode « cached » dépend d'un
        ticket du terminal ; une cible SSH n'en dépend jamais.
        """
        return True

    # -- application d'un plan ------------------------------------------ #
    def _precheck(self, plan: Plan) -> None:
        """En mode « tty » sur SSH, une étape sudo autre qu'une écriture ne
        peut pas recevoir de secret : refus avant toute exécution."""
        if self._is_local() or not plan.needs_sudo():
            return
        if self.effective_sudo_mode() != "tty":
            return
        for step in plan.all_steps():
            if step.kind == "write" or not step.uses_sudo():
                continue
            secret_env = any(isinstance(v, Secret) for v in step.env.values())
            if isinstance(step.stdin, Secret) or secret_env:
                raise ValidationError(
                    "This step needs passwordless sudo on the host: {id}",
                    id=step.id,
                )

    def apply(
        self,
        plan: Plan,
        *,
        secrets: Optional[Dict[str, Secret]] = None,
        on_event: Optional[Callable[[dict], None]] = None,
    ) -> List[StepResult]:
        """Exécute le plan dans l'ordre ; s'arrête à la première étape
        `check` en échec, après ses étapes `on_failure`.

        Toute sortie passe par `redact` (secrets du plan et `secrets`)
        avant `on_event` et `StepResult.output`. En dry-run, rien ne se
        lance : chaque étape est annoncée puis marquée sautée.
        """
        plan.validate()
        secrets = dict(secrets or {})
        hidden = plan.secrets() + [s for s in secrets.values() if s]

        def emit(event: dict) -> None:
            if on_event is None:
                return
            clean = {}
            for key, value in event.items():
                clean[key] = (
                    redact(value, hidden) if isinstance(value, str) else value
                )
            on_event(clean)

        if not self.dry_run:
            self._precheck(plan)
        self._ts = _timestamp()
        ctx: Dict[str, object] = {
            "ts": self._ts,
            "secrets": secrets,
            "emit": emit,
        }
        results: List[StepResult] = []
        try:
            for step in plan.steps:
                result = self._apply_step(step, ctx, emit, hidden)
                results.append(result)
                if result.rc != 0 and step.check and not result.skipped:
                    for sub in step.on_failure:
                        results.append(
                            self._apply_step(sub, ctx, emit, hidden)
                        )
                    break
        finally:
            self._ts = None
        return results

    def _apply_step(self, step: Step, ctx, emit, hidden) -> StepResult:
        emit({"type": "start", "step": step.id, "display": step.display()})
        started = time.monotonic()
        if self.dry_run:
            emit(
                {
                    "type": "end",
                    "step": step.id,
                    "rc": 0,
                    "seconds": 0.0,
                    "skipped": True,
                }
            )
            return StepResult(step.id, 0, "", 0.0, skipped=True)
        skipped = False
        streamed = []

        def on_output(line: str) -> None:
            streamed.append(True)
            emit({"type": "output", "step": step.id, "line": line})

        if (
            step.skip_if
            and self.capture(
                self._resolve(step.skip_if, ctx), sudo=step.skip_if_sudo
            )[0]
            == 0
        ):
            rc, out, skipped = 0, "", True
        else:
            try:
                rc, out, skipped = self._execute(step, ctx, on_output, emit)
            except DeployLocalError as err:
                rc, out = 1, Message(err.key, dict(err.params))
        if isinstance(out, Message):
            # Une phrase du moteur part en événement « message », que le
            # menu et l'assistant traduisent ; le résultat garde l'anglais.
            emit({"type": "message", "message": out.to_dict()})
            streamed.append(True)
            out = out.render()
        out = redact(out or "", hidden)
        if not streamed and out:
            for line in out.splitlines():
                emit({"type": "output", "step": step.id, "line": line})
        if (
            rc != 0
            and step.uses_sudo()
            and self.effective_sudo_mode() == "cached"
            and "password is required" in out
        ):
            emit(
                {
                    "type": "message",
                    "message": Message(
                        "sudo needs a password: run sudo -v and retry"
                    ).to_dict(),
                }
            )
        seconds = time.monotonic() - started
        emit(
            {
                "type": "end",
                "step": step.id,
                "rc": rc,
                "seconds": round(seconds, 3),
                "skipped": skipped,
            }
        )
        return StepResult(step.id, rc, out, seconds, skipped=skipped)

    @staticmethod
    def _resolve(argv: List[str], ctx) -> List[str]:
        """Chaque mot « @clé » (clé de SUBSTITUTABLE présente dans ctx)
        devient la valeur qu'une étape précédente a produite."""
        out = []
        for word in argv:
            key = (
                word[1:] if isinstance(word, str) and word[:1] == "@" else None
            )
            if key in SUBSTITUTABLE:
                if key not in ctx:
                    raise ValidationError("No value for {name}", name=word)
                out.append(str(ctx[key]))
            else:
                out.append(word)
        return out

    def _execute(
        self, step: Step, ctx, on_output, emit
    ) -> Tuple[int, str, bool]:
        if step.kind == "message":
            data = step.action_args.get("message") or {
                "key": step.description,
                "params": step.params,
            }
            emit({"type": "message", "message": data})
            return 0, "", False
        if step.kind == "write":
            rc, out = self.write_file(step.write)
            return rc, out, out.startswith("exists, kept")
        if step.kind == "action":
            handler = ACTIONS.get(step.action or "")
            if handler is None:
                return (
                    1,
                    Message(
                        "Unknown action: {action}", {"action": step.action}
                    ),
                    False,
                )
            rc, out = handler(self, step, ctx)
            return rc, out, False
        argv = self._resolve(step.argv or [], ctx)
        if (
            step.action_args.get("force_renewal_if_staging")
            and ctx.get("staging_lineage")
            and "--force-renewal" not in argv
        ):
            argv.append("--force-renewal")
        if step.kind == "capture":
            fw = step.write
            if fw.unless_exists and self.exists(fw.path, sudo=fw.sudo):
                return 0, "exists, kept: %s" % fw.path, True
            rc, out = self.run_stdout(
                argv,
                sudo=step.needs_sudo,
                cwd=step.cwd,
                env=step.env,
                stdin=step.stdin,
                timeout=step.timeout or 600,
            )
            if rc != 0:
                return rc, out, False
            rc, out = self.write_file(
                replace(fw, content=out, unless_exists=False)
            )
            return rc, out, False
        rc, out = self.run(
            argv,
            sudo=step.needs_sudo,
            cwd=step.cwd,
            env=step.env,
            stdin=step.stdin,
            timeout=step.timeout,
            tty=step.interactive,
            capture=not step.interactive,
            on_output=on_output,
        )
        return rc, out, False


# --------------------------------------------------------------------------- #
# Cette machine
# --------------------------------------------------------------------------- #
class LocalRunner(Runner):
    """Exécuteur local : `[sudo -n] [env K=V…] argv`."""

    target = "local"

    def __init__(
        self,
        dry_run: bool = False,
        sudo_mode: str = "cached",
        popen=subprocess.Popen,
        which=shutil.which,
        sleep: Callable[[float], None] = time.sleep,
    ):
        super().__init__(
            dry_run=dry_run, sudo_mode=sudo_mode, popen=popen, sleep=sleep
        )
        self._which = which

    def _is_local(self) -> bool:
        return True

    def _sudo_prefix(self) -> List[str]:
        # En local, sudo demande le mot de passe sur /dev/tty, pas sur
        # stdin : le mode « tty » garde donc ses tubes. root n'a pas de
        # préfixe : sudo peut ne pas être installé.
        if os.geteuid() == 0:
            return []
        return ["sudo"] if self.sudo_mode == "tty" else ["sudo", "-n"]

    def sudo_ready(self) -> bool:
        """Vrai pour root sans rien lancer, sinon `sudo -n true`."""
        if os.geteuid() == 0:
            return True
        return super().sudo_ready()

    def refresh_sudo(self) -> bool:
        """`sudo -v` dans le terminal (le mot de passe peut être demandé)
        en mode « cached » pour un utilisateur qui n'est pas root ; vrai
        sans rien lancer en dry-run, pour root ou dans un autre mode."""
        if self.dry_run or self.sudo_mode != "cached" or os.geteuid() == 0:
            return True
        rc, _out = self._exec(
            ["sudo", "-v"], cwd=None, data=None, timeout=120, mode="inherit"
        )
        return rc == 0

    def apply(self, plan: Plan, **kwargs) -> List[StepResult]:
        """`Runner.apply`, ticket sudo entretenu pendant tout le plan
        (`_sudo_keepalive`)."""
        stop = self._sudo_keepalive(plan)
        try:
            return super().apply(plan, **kwargs)
        finally:
            if stop is not None:
                stop.set()

    def _sudo_keepalive(self, plan: Plan) -> Optional[threading.Event]:
        """En mode « cached », hors root et hors dry-run, pour un plan qui
        a besoin de sudo : un fil lance `sudo -n -v` toutes les
        SUDO_KEEPALIVE_SECONDS, sortie capturée, jusqu'à ce que l'Event
        rendu soit levé. Il ne demande jamais de mot de passe (le terminal
        peut appartenir à une étape interactive ou à un écran plein) et
        s'arrête au premier refus : un ticket expiré ne se prolonge pas.
        None quand rien n'est à entretenir."""
        if (
            self.dry_run
            or self.sudo_mode != "cached"
            or os.geteuid() == 0
            or not plan.needs_sudo()
        ):
            return None
        stop = threading.Event()

        def _loop() -> None:
            while not stop.wait(SUDO_KEEPALIVE_SECONDS):
                rc, _out = self._exec(
                    ["sudo", "-n", "-v"],
                    cwd=None,
                    data=None,
                    timeout=10,
                    mode="merge",
                )
                if rc != 0:
                    return

        threading.Thread(target=_loop, daemon=True).start()
        return stop

    def _spawn(
        self, argv, *, sudo, cwd, env, data, timeout, mode, on_output=None
    ):
        full = (self._sudo_prefix() if sudo else []) + _env_prefix(env) + argv
        return self._exec(
            full,
            cwd=cwd,
            data=data,
            timeout=timeout,
            mode=mode,
            on_output=on_output,
        )


# --------------------------------------------------------------------------- #
# Hôte SSH
# --------------------------------------------------------------------------- #
class SshRunner(Runner):
    """Exécuteur SSH sur une connexion maîtresse partagée (ControlMaster).

    `open()` ouvre la maîtresse AVEC le terminal (mot de passe ou
    phrase de passe demandés une fois) ; chaque autre appel passe
    `BatchMode=yes` et échoue vite si elle manque, au lieu d'attendre une
    saisie qui ne viendra pas.
    """

    def __init__(
        self,
        host: str,
        user: Optional[str] = "erplibre",
        port: Optional[int] = 22,
        key: Optional[str] = None,
        dry_run: bool = False,
        sudo_mode: Optional[str] = None,
        control_dir: Optional[str] = None,
        popen=subprocess.Popen,
        sleep: Callable[[float], None] = time.sleep,
    ):
        super().__init__(
            dry_run=dry_run, sudo_mode=sudo_mode, popen=popen, sleep=sleep
        )
        self.host = check_ssh_host(host)
        # user et port à None : ni « user@ » ni « -p » ne sont passés, et ssh
        # prend User, Port, IdentityFile et ProxyJump du bloc Host de
        # ~/.ssh/config. Les écrire, même à leur valeur par défaut, écraserait
        # ceux de l'alias.
        self.user = None if user is None else check_ssh_user(user)
        self.port = None
        if port is not None:
            try:
                self.port = int(port)
            except (TypeError, ValueError):
                raise ValidationError(
                    "Invalid SSH port: {port}", port=port
                ) from None
            if not 1 <= self.port <= 65535:
                raise ValidationError("Invalid SSH port: {port}", port=port)
        self.key = None
        if key:
            path = os.path.abspath(os.path.expanduser(key))
            if not os.path.isfile(path):
                raise ValidationError("SSH key not found: {path}", path=path)
            self.key = path
        self._own_control_dir = control_dir is None
        self.control_dir = control_dir or tempfile.mkdtemp(
            prefix="erplibre-ssh-"
        )
        self.target = "ssh:%s" % self._dest()

    @classmethod
    def from_params(cls, params: Dict[str, str], **kw) -> "SshRunner":
        """Depuis le dict de `TODO._get_ssh_params()` : SSH_HOST
        (« user@hôte » accepté, SSH_USER est alors ignoré), SSH_USER,
        SSH_PORT, SSH_KEY.

        SSH_FROM_CONFIG non vide : SSH_HOST est un alias de ~/.ssh/config,
        et un SSH_USER ou un SSH_PORT vide reste à None pour que ssh les
        lise dans le bloc de l'alias. Sans lui, « erplibre » et 22 par
        défaut."""
        from_config = bool(params.get("SSH_FROM_CONFIG"))
        host = (params.get("SSH_HOST") or "").strip()
        user = (params.get("SSH_USER") or "").strip() or (
            None if from_config else "erplibre"
        )
        if "@" in host:
            user, host = host.rsplit("@", 1)
        return cls(
            host=host,
            user=user,
            port=params.get("SSH_PORT") or (None if from_config else 22),
            key=(params.get("SSH_KEY") or "").strip() or None,
            **kw,
        )

    def _dest(self) -> str:
        host = self.host
        if host.startswith("[") and host.endswith("]"):
            host = host[1:-1]
        return host if self.user is None else "%s@%s" % (self.user, host)

    def _options(self, batch: bool = True) -> List[str]:
        opts = [] if self.port is None else ["-p", str(self.port)]
        opts += [
            "-o",
            "StrictHostKeyChecking=accept-new",
            "-o",
            "ControlMaster=auto",
            "-o",
            "ControlPath=%s/%%C" % self.control_dir,
            "-o",
            "ControlPersist=600",
            "-o",
            "ServerAliveInterval=%d" % SSH_ALIVE_INTERVAL,
            "-o",
            "ServerAliveCountMax=%d" % SSH_ALIVE_COUNT,
        ]
        if batch:
            opts += ["-o", "BatchMode=yes"]
        if self.key:
            opts += ["-i", self.key]
        return opts

    def ssh_base(self, tty: bool = False, batch: bool = True) -> List[str]:
        return (
            ["ssh"]
            + self._options(batch)
            + (["-t"] if tty else ["-T"])
            + ["--", self._dest()]
        )

    def remote_command(
        self, argv, cwd=None, env=None, sudo: bool = False
    ) -> str:
        """« cd -- <cwd> && [sudo [-n]] [env K=V…] argv… », chaque mot cité.

        Pas de sudo pour root (`_as_root`). Un secret n'arrive jamais ici :
        `_prepare` l'a déjà mis sur stdin.
        """
        words: List[str] = []
        if sudo:
            mode = self.effective_sudo_mode()
            if not self._as_root():
                words += ["sudo"] if mode == "tty" else ["sudo", "-n"]
        for value in (env or {}).values():
            if isinstance(value, Secret):
                raise ValidationError("A secret cannot go into a command line")
        words += _env_prefix(dict(env or {}))
        words += [str(a) for a in argv]
        command = " ".join(shlex.quote(w) for w in words)
        if cwd:
            command = "cd -- %s && %s" % (shlex.quote(cwd), command)
        return command

    def _as_root(self) -> bool:
        """Vrai pour l'utilisateur SSH « root », ou quand les faits déjà
        lus disent uid 0 (alias de ~/.ssh/config sans utilisateur)."""
        return self.user == "root" or bool(
            self._facts is not None and self._facts.is_root
        )

    def effective_sudo_mode(self) -> str:
        """Le mode donné, sinon lu des faits : « nopasswd » quand
        `sudo -n true` passe ou pour root, « tty » sinon. root est
        toujours « nopasswd » : aucune étape ne passe par `ssh -t`."""
        if self.sudo_mode is None:
            facts = self.facts()
            self.sudo_mode = (
                "nopasswd" if facts.sudo_nopasswd or facts.is_root else "tty"
            )
        return "nopasswd" if self._as_root() else self.sudo_mode

    def _stage(self, data: str) -> str:
        """Dépose `data` dans un fichier 0600 de l'hôte, sans sudo ; rend
        son chemin."""
        full = self.ssh_base() + [
            " ".join(shlex.quote(w) for w in ["sh", "-c", STAGE_SCRIPT, "sh"])
        ]
        rc, out = self._exec(
            full, cwd=None, data=data, timeout=60, mode="stdout"
        )
        path = (out or "").strip().splitlines()[-1:] if rc == 0 else []
        if not path or not path[0].startswith("/"):
            raise ProbeError(
                "Cannot create a temporary file on {target}",
                target=self.target,
            )
        return path[0]

    def _spawn(
        self, argv, *, sudo, cwd, env, data, timeout, mode, on_output=None
    ):
        if sudo and self.effective_sudo_mode() == "tty":
            return self._spawn_tty_sudo(argv, cwd, env, data, timeout, mode)
        remote = self.remote_command(argv, cwd=cwd, env=env, sudo=sudo)
        full = self.ssh_base(tty=mode == "inherit" and data is None) + [remote]
        return self._exec(
            full,
            cwd=None,
            data=data,
            timeout=timeout,
            mode=mode,
            on_output=on_output,
        )

    def _spawn_tty_sudo(self, argv, cwd, env, data, timeout, mode):
        """sudo par `ssh -t`, terminal hérité. stdin passe par un fichier
        déposé ; une sortie à capturer revient par un autre. En « stdout »,
        stderr va dans un troisième dépôt, comme `_exec` le sépare : la
        lecture rend stdout sur succès, stderr (sinon stdout) sur échec.
        « merge » réunit les deux flux dans le même dépôt.

        `timeout` ne s'applique pas à l'appel `ssh -t` : la saisie du mot
        de passe en fait partie, et un délai de capture (10 s) la couperait.
        Il borne la commande elle-même, sur l'hôte : `sudo timeout -k
        TTY_KILL_AFTER <timeout> argv…` ne compte qu'une fois sudo
        authentifié. Une connexion morte, elle, termine ssh par
        ServerAliveInterval (`_options`).

        Le dépôt d'entrée (un .ini Cloudflare, par exemple) est retiré par
        un `trap` à la sortie du shell distant, Ctrl-C, coupure (HUP) et
        TERM compris. Ceux de sortie le sont aussi sur interruption, et
        sinon par la lecture qui les rapatrie ; une lecture qui échoue
        retente l'effacement, et STAGE_SCRIPT retire tout dépôt périmé.
        """
        source = self._stage(data) if data is not None else None
        target = self._stage("") if mode != "inherit" else None
        errors = self._stage("") if mode == "stdout" else None
        if timeout:
            seconds = max(1, int(math.ceil(timeout)))
            argv = ["timeout", "-k", str(TTY_KILL_AFTER), str(seconds)] + [
                str(a) for a in argv
            ]
        remote = self.remote_command(argv, cwd=cwd, env=env, sudo=True)
        if source:
            remote += " < %s" % shlex.quote(source)
        elif timeout:
            # `timeout` place la commande dans son propre groupe : hors du
            # premier plan du pty, une lecture de stdin l'arrêterait
            # (SIGTTIN). sudo lit le mot de passe sur /dev/tty, pas ici.
            remote += " < /dev/null"
        if errors:
            remote += " > %s 2> %s" % (
                shlex.quote(target),
                shlex.quote(errors),
            )
        elif target:
            remote += " > %s 2>&1" % shlex.quote(target)
        traps = []
        if source:
            traps.append(
                "trap %s EXIT" % shlex.quote("rm -f -- " + shlex.quote(source))
            )
        staged = " ".join(
            shlex.quote(p) for p in (source, target, errors) if p
        )
        if staged:
            traps.append(
                "trap %s HUP INT TERM"
                % shlex.quote("rm -f -- %s; exit 130" % staged)
            )
        if traps:
            remote = "%s; %s" % ("; ".join(traps), remote)
        rc, _out = self._exec(
            self.ssh_base(tty=True) + [remote],
            cwd=None,
            data=None,
            timeout=None,
            mode="inherit",
        )
        if not target:
            return rc, ""
        outputs = " ".join(shlex.quote(p) for p in (target, errors) if p)
        read = "cat -- %s" % shlex.quote(target)
        if errors and rc != 0:
            read = "test -s {0} && cat -- {0} || {1}".format(
                shlex.quote(errors), read
            )
        fetch = "%s; rm -f -- %s" % (read, outputs)
        fetch_rc, out = self._exec(
            self.ssh_base() + [fetch],
            cwd=None,
            data=None,
            timeout=60,
            mode="stdout",
        )
        if fetch_rc != 0:
            self._exec(
                self.ssh_base() + ["rm -f -- %s" % outputs],
                cwd=None,
                data=None,
                timeout=60,
                mode="stdout",
            )
        return rc, out

    def sudo_ready(self) -> bool:
        return (
            self._spawn(
                ["sudo", "-n", "true"],
                sudo=False,
                cwd=None,
                env={},
                data=None,
                timeout=10,
                mode="merge",
            )[0]
            == 0
        )

    def fresh_probe_argv(
        self, timeout: int = 10, family: Optional[int] = None
    ) -> List[str]:
        """Une connexion SSH NEUVE qui lance `true` : jamais la maîtresse
        partagée (elle survivrait au pare-feu qu'on veut éprouver), aucune
        question (mot de passe, tentatives répétées), une seule famille
        d'adresses quand elle est connue. À lancer stdin sur /dev/null."""
        argv = ["ssh"]
        if family == 4:
            argv.append("-4")
        elif family == 6:
            argv.append("-6")
        if self.port is not None:
            argv += ["-p", str(self.port)]
        for option in (
            "ControlMaster=no",
            "ControlPath=none",
            "BatchMode=yes",
            "NumberOfPasswordPrompts=0",
            "ConnectionAttempts=1",
            "LogLevel=ERROR",
            "ConnectTimeout=%d" % int(timeout),
            "StrictHostKeyChecking=accept-new",
        ):
            argv += ["-o", option]
        if self.key:
            argv += ["-i", self.key, "-o", "IdentitiesOnly=yes"]
        return argv + ["-T", "--", self._dest(), "true"]

    def probe_family(self, family: int) -> Optional[int]:
        """`family`, ou None quand -4/-6 ne vise pas que la cible.

        Imposée, la famille fait éprouver celle de la session courante,
        pas une autre que le pare-feu traite autrement. Elle vient de
        SSH_CONNECTION, donc du dernier saut, celui que sshd voit.
        `ssh -G` dit si ssh passe par un ProxyJump (-4/-6 s'y appliquent
        aussi) ou un ProxyCommand ; la famille n'est alors pas imposée. En
        connexion directe, elle ne l'est que si ce poste a une route vers
        une adresse de cette famille de la cible."""
        host = self.host
        if host.startswith("[") and host.endswith("]"):
            host = host[1:-1]

        def capture(argv, timeout=None, input=None):
            return self._exec(
                argv, cwd=None, data=input, timeout=timeout, mode="stdout"
            )

        endpoint = probe.ssh_endpoint(
            host, self.port, self.user, capture=capture
        )
        if endpoint.via or not probe.has_route(endpoint.hostname, family):
            return None
        return family

    def fresh_probe(
        self,
        attempts: int = 3,
        delay: float = 5,
        timeout: int = 10,
        family: Optional[int] = None,
    ) -> Tuple[str, str]:
        """(verdict de firewall.classify_ssh_probe, dernière sortie).

        S'arrête au premier « ok » ou « reachable » ; ne recommence que
        sur « blocked » ou « unknown » : chaque authentification refusée
        compte pour MaxAuthTries de sshd et pour fail2ban.
        """
        if family is not None:
            family = self.probe_family(family)
        argv = self.fresh_probe_argv(timeout=timeout, family=family)
        verdict, out = "unknown", ""
        for attempt in range(max(1, int(attempts))):
            if attempt:
                self._sleep(delay)
            rc, out = self._exec(
                argv,
                cwd=None,
                data=None,
                timeout=int(timeout) + 5,
                mode="merge",
            )
            verdict = firewall.classify_ssh_probe(rc, out)
            if verdict in ("ok", "reachable"):
                break
        return verdict, out

    def open(self) -> None:
        """Ouvre la connexion maîtresse si `ssh -O check` dit qu'elle manque."""
        check = (
            ["ssh"] + self._options(True) + ["-O", "check", "--", self._dest()]
        )
        try:
            proc = self._popen(
                check, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL
            )
            if proc.wait(timeout=10) == 0:
                return
            master = (
                ["ssh"]
                + self._options(batch=False)
                + ["-f", "-N", "-M", "--", self._dest()]
            )
            rc = self._popen(master).wait()
        except (OSError, subprocess.TimeoutExpired) as err:
            raise ProbeError(
                "Cannot open the SSH connection to {target}: {error}",
                target=self.target,
                error=str(err),
            ) from None
        if rc != 0:
            raise ProbeError(
                "Cannot open the SSH connection to {target}: {error}",
                target=self.target,
                error="rc %d" % rc,
            )

    def alive(self) -> bool:
        """La connexion maîtresse répond-elle encore ?

        `ssh -O check` en BatchMode, entrées et sorties sur /dev/null,
        borné à 10 s : rien ne peut poser de question. Toute erreur
        (ssh absent, délai, code non nul) rend False ; un processus qui
        dépasse le délai est tué.
        """
        argv = (
            ["ssh"] + self._options(True) + ["-O", "check", "--", self._dest()]
        )
        try:
            proc = self._popen(
                argv,
                stdin=subprocess.DEVNULL,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
            )
        except (OSError, ValueError):
            return False
        try:
            return proc.wait(timeout=10) == 0
        except subprocess.TimeoutExpired:
            try:
                proc.kill()
            except OSError:
                pass
            return False
        except OSError:
            return False

    def sudo_needs_terminal(self) -> bool:
        """Vrai en mode « tty » : chaque étape sudo passe alors par
        `ssh -t`, même quand le ticket sudo de l'hôte est encore valide."""
        return self.effective_sudo_mode() == "tty"

    def close(self) -> None:
        """Ferme la maîtresse puis retire le répertoire de contrôle."""
        argv = (
            ["ssh"] + self._options(True) + ["-O", "exit", "--", self._dest()]
        )
        try:
            self._popen(
                argv, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL
            ).wait(timeout=10)
        except (OSError, subprocess.TimeoutExpired):
            pass
        if self._own_control_dir:
            shutil.rmtree(self.control_dir, ignore_errors=True)


# --------------------------------------------------------------------------- #
# Actions
# --------------------------------------------------------------------------- #
def _value(value, ctx):
    """« @clé » de SUBSTITUTABLE remplacée par ctx ; le reste intact."""
    if (
        isinstance(value, str)
        and value[:1] == "@"
        and value[1:] in SUBSTITUTABLE
    ):
        if value[1:] not in ctx:
            raise ValidationError("No value for {name}", name=value)
        return str(ctx[value[1:]])
    return value


def _action_conf_edit(runner: Runner, step: Step, ctx) -> Tuple[int, str]:
    """config.conf / odoo.conf relu SUR la cible, modifié ligne à ligne
    (commentaires et clés inconnues gardés), réécrit au même mode."""
    args = step.action_args
    path = args["path"]
    sudo = bool(args.get("sudo"))
    text = runner.read_file(path, sudo=sudo)
    edit = odoo_conf.ConfEdit.from_dict(args.get("edit") or {})
    new = odoo_conf.apply_edit(text or "", edit)
    if text is not None and new == text:
        return 0, "unchanged: %s" % path
    mode = runner.file_mode(path, sudo=sudo) if text is not None else None
    if mode is None:
        mode = int(args.get("mode") or 0o644)
    rc, out = runner.write_file(
        FileWrite(path=path, content=new, mode=mode, sudo=sudo, backup=True)
    )
    if rc == 0:
        out = "\n".join(edit.describe()) or out
    return rc, out


def _action_addons_path(runner: Runner, step: Step, ctx) -> Tuple[int, str]:
    """addons_path de odoo.conf repris du odoo.conf de la nouvelle image.

    `docker_host` (Docker sans root dont seul le socket de l'utilisateur
    répond) part en DOCKER_HOST, comme pour les étapes compose.
    """
    args = step.action_args
    argv = runner._resolve(list(args["argv"]), ctx)
    env = (
        {"DOCKER_HOST": args["docker_host"]}
        if args.get("docker_host")
        else None
    )
    rc, image_conf = runner.run_stdout(
        argv, sudo=bool(args.get("sudo")), env=env, timeout=600
    )
    if rc != 0:
        return rc, image_conf
    path = args["path"]
    text = runner.read_file(path)
    if text is None:
        return 1, Message("Cannot read {path}", {"path": path})
    new = odoo_conf.replace_addons_path(text, image_conf)
    if new == text:
        return 0, "unchanged: %s" % path
    mode = runner.file_mode(path) or 0o644
    return runner.write_file(FileWrite(path=path, content=new, mode=mode))


def _action_env_update(runner: Runner, step: Step, ctx) -> Tuple[int, str]:
    """.env relu sur la cible, clés remplacées en place ; réécrit 0600.

    POSTGRES_PASSWORD n'est jamais réécrit (compose.set_env_values) ; le
    contenu reste un Secret jusqu'à l'écriture.
    """
    args = step.action_args
    path = args["path"]
    values = {k: _value(v, ctx) for k, v in (args.get("values") or {}).items()}
    text = runner.read_file(path)
    new = compose.set_env_values(text or "", values)
    if text is not None and new == text:
        return 0, "unchanged: %s" % path
    rc, out = runner.write_file(
        FileWrite(
            path=path, content=Secret(new, label="compose_env"), mode=0o600
        )
    )
    if rc == 0:
        out = "updated %s: %s" % (path, ", ".join(sorted(values)))
    return rc, out


def _action_image_ref(runner: Runner, step: Step, ctx) -> Tuple[int, str]:
    """Le nom que `make docker_build_odoo_<v>` a donné à l'image : version
    sémantique du checkout et commit court, lus SUR la cible."""
    args = step.action_args
    checkout = args["checkout"]
    semver = runner.read_file(checkout + "/.erplibre-semver-version")
    rc, commit = runner.run_stdout(
        ["git", "-C", checkout, "rev-parse", "--short", "HEAD"]
    )
    if semver is None or rc != 0:
        return 1, Message(
            "Cannot read the version of {path}", {"path": checkout}
        )
    ctx["image"] = dockerhub.local_build_ref(
        semver.strip(), args["odoo_version"], commit.strip()
    )
    return 0, ctx["image"]


def _action_ini_mode(runner: Runner, step: Step, ctx) -> Tuple[int, str]:
    path = step.action_args["path"]
    rc, out = runner.run_stdout(certificate.check_ini_argv(path), sudo=True)
    lines = (out or "").strip().splitlines()
    if rc == 0 and lines and certificate.ini_mode_ok(lines[-1]):
        return 0, "ok: %s" % path
    if rc != 0:
        return rc, Message(
            "Cloudflare credentials not found: {path}. Store the API key"
            " first (menu entry: Cloudflare API key)",
            {"path": path},
        )
    return 1, Message(
        "{path} must be 600 root:root: sudo chmod 600 {path} && sudo chown"
        " root:root {path}",
        {"path": path},
    )


def _action_staging(runner: Runner, step: Step, ctx) -> Tuple[int, str]:
    name = step.action_args["cert_name"]
    rc, _out = runner.capture(
        certificate.renewal_is_staging_argv(name), sudo=True
    )
    ctx["staging_lineage"] = rc == 0
    return 0, "staging" if rc == 0 else ""


def _action_public_ip(runner: Runner, step: Step, ctx) -> Tuple[int, str]:
    version = int(step.action_args.get("version") or 4)
    rc, out = runner.run_stdout(dns_record.public_ip_argv(version), timeout=15)
    lines = (out or "").strip().splitlines()
    if rc != 0 or not lines:
        return rc or 1, out
    try:
        address = check_ip(lines[-1].strip(), version)
    except ValidationError as err:
        return 1, Message(err.key, dict(err.params))
    ctx["public-ip-%d" % version] = address
    return 0, address


def _action_dns_upsert(runner: Runner, step: Step, ctx) -> Tuple[int, str]:
    """Chaque enregistrement A (et AAAA) créé ou mis à jour chez Cloudflare,
    depuis CE processus ; le jeton vient de `apply(secrets=…)`."""
    token = (ctx.get("secrets") or {}).get("cloudflare")
    if not token:
        return 1, Message("No Cloudflare token given")
    args = step.action_args
    proxied = bool(args.get("proxied"))
    wanted = [("A", _value(args.get("a"), ctx))]
    if args.get("aaaa"):
        wanted.append(("AAAA", _value(args.get("aaaa"), ctx)))
    lines = []
    for name in args.get("records") or []:
        for rtype, content in wanted:
            if not content:
                continue
            result = dns_record.upsert_record(
                token, name, content, rtype=rtype, proxied=proxied
            )
            lines.append(
                "%s %s %s %s"
                % (result.get("action"), rtype, name, result.get("content"))
            )
    return 0, "\n".join(lines)


def _action_stop_port(runner: Runner, step: Step, ctx) -> Tuple[int, str]:
    """Arrête l'Odoo en premier plan qui écoute sur `port`.

    La cible est le processus maître (son parent n'écoute pas sur le
    port) ; il doit appartenir à l'utilisateur, puis reçoit TERM, et le
    port doit se fermer dans les 10 s.
    """
    port = int(step.action_args["port"])
    probe = ["ss", "-ltnpH", "sport = :%d" % port]
    rc, out = runner.capture(probe)
    if rc != 0:
        return rc, out
    if not out.strip():
        return 0, Message("Port {port} is not listening", {"port": port})
    pids = sorted({int(p) for p in re.findall(r"pid=(\d+)", out)})
    if not pids:
        return 1, Message(
            "Port {port} is held by {user}, not by this user",
            {"port": port, "user": "?"},
        )
    master = pids[0]
    for pid in pids:
        _rc, parent = runner.capture(["ps", "-o", "ppid=", "-p", str(pid)])
        if parent.strip() not in {str(p) for p in pids}:
            master = pid
            break
    _rc, owner = runner.capture(["ps", "-o", "user=", "-p", str(master)])
    owner = owner.strip()
    if owner != runner.facts().user:
        return 1, Message(
            "Port {port} is held by {user}, not by this user",
            {"port": port, "user": owner or "?"},
        )
    rc, out = runner.capture(["kill", "-TERM", str(master)])
    if rc != 0:
        return rc, out
    waited = 0.0
    while waited < _STOP_WAIT_SECONDS:
        runner._sleep(_STOP_POLL_SECONDS)
        waited += _STOP_POLL_SECONDS
        rc, out = runner.capture(probe)
        if rc == 0 and not out.strip():
            return 0, "stopped %d" % master
    return 1, Message("Port {port} is still listening", {"port": port})


def _action_restore(runner: Runner, step: Step, ctx) -> Tuple[int, str]:
    """Remet la sauvegarde que cette application a faite de `path`, ou,
    sans sauvegarde (fichier neuf), retire le fichier et son lien.
    `keep_new` laisse en place un fichier neuf : seul un fichier remplacé
    revient (RESTORE_KEEP_SCRIPT, sans la branche qui retire).

    Un seul appel (RESTORE_SCRIPT) : l'existence de la sauvegarde se lit
    dans le shell qui agit, jamais d'un appel séparé dont l'échec se
    confondrait avec son absence."""
    args = step.action_args
    path = args["path"]
    link = args.get("link")
    sudo = bool(args.get("sudo"))
    backup = "%s.bak-%s" % (path, ctx.get("ts"))
    script = RESTORE_KEEP_SCRIPT if args.get("keep_new") else RESTORE_SCRIPT
    argv = ["sh", "-c", script, "sh", backup, path]
    return runner.capture(argv + ([link] if link else []), sudo=sudo)


def _action_ufw_sync(runner: Runner, step: Step, ctx) -> Tuple[int, str]:
    """Nos règles ufw remises en ligne, calculées SUR la cible au moment
    d'appliquer : `ufw show added`, puis les suppressions et insertions
    de firewall.ufw_sync_commands en un seul `sh -c` sous `set -e`. Une
    règle étrangère équivalente est gardée et signalée ; un conflit
    arrête l'étape sans rien lancer.

    Des règles réinsérées par `ufw prepend` passent AU-DESSUS des
    bannissements que l'action ufw de fail2ban a posés en tête (`ufw
    prepend`) : fail2ban, s'il tourne, est redémarré après la synchro
    pour les remettre en tête."""
    rules = [
        firewall.FirewallRule.from_dict(item)
        for item in step.action_args.get("rules") or []
    ]
    rc, out = runner.capture(["ufw", "show", "added"], sudo=True, timeout=30)
    if rc != 0:
        return rc, out
    try:
        commands, kept = firewall.ufw_sync_commands(out, rules)
    except ValidationError as err:
        return 1, Message(err.key, dict(err.params))
    emit = ctx.get("emit")
    for spec in kept:
        if emit is not None:
            emit(
                {
                    "type": "message",
                    "message": Message(
                        "A rule that is not ours already does this and is"
                        " kept: {rule}",
                        {"rule": "ufw " + spec},
                    ).to_dict(),
                }
            )
    if not commands:
        return 0, Message("The ERPLibre ufw rules are already in place")
    script = "set -e; " + "; ".join(quote_argv(c) for c in commands)
    script += "; systemctl try-restart fail2ban || true"
    return runner.run(["sh", "-c", script], sudo=True, timeout=120)


def _action_confirm_ssh(runner: Runner, step: Step, ctx) -> Tuple[int, str]:
    """L'accès SSH éprouvé après le changement du pare-feu.

    « ssh » : une connexion neuve depuis cette machine (SshRunner). Une
    authentification refusée prouve aussi que le port répond.
    « prompt » : l'opérateur, connecté par SSH à la cible locale, ouvre
    lui-même une nouvelle session puis répond ; le ticket sudo est
    ensuite renouvelé pour le désarmement. Un code non nul déclenche la
    remise en état (on_failure).
    """
    args = step.action_args
    mode = args.get("mode")
    if mode == "ssh":
        if not isinstance(runner, SshRunner):
            return 1, Message(
                "Unknown action: {action}", {"action": step.action}
            )
        verdict, _out = runner.fresh_probe(
            attempts=int(args.get("attempts") or 3),
            delay=float(args.get("delay") or 5),
            timeout=int(args.get("timeout") or 10),
            family=args.get("family"),
        )
        if verdict in ("ok", "reachable"):
            return 0, Message("A new SSH connection reaches the host")
        return 1, Message(
            "No new SSH connection reaches the host: the firewall is rolled"
            " back"
        )
    if runner.confirm is None:
        return 1, Message(
            "No terminal to confirm the SSH access: the firewall is rolled"
            " back"
        )
    if not runner.confirm(
        Message("Open a NEW SSH connection to this host now. Does it work?")
    ):
        return 1, Message(
            "No new SSH connection reaches the host: the firewall is rolled"
            " back"
        )
    if not runner.refresh_sudo():
        return 1, Message(
            "sudo could not be refreshed: the SSH guard will roll the"
            " firewall back"
        )
    return 0, Message("A new SSH connection reaches the host")


# Un gestionnaire rend (code, sortie) ; une sortie `Message` est une phrase
# du moteur, que `_apply_step` émet en événement « message » à traduire.
ACTIONS: Dict[str, Callable[[Runner, Step, dict], Tuple[int, str]]] = {
    "odoo_conf.edit": _action_conf_edit,
    "odoo_conf.addons_path": _action_addons_path,
    "env.update": _action_env_update,
    "build.image_ref": _action_image_ref,
    "cert.ini_mode": _action_ini_mode,
    "cert.staging_lineage": _action_staging,
    "dns.public_ip": _action_public_ip,
    "dns.upsert": _action_dns_upsert,
    "process.stop_port": _action_stop_port,
    "file.restore": _action_restore,
    "firewall.ufw_sync": _action_ufw_sync,
    "firewall.confirm_ssh": _action_confirm_ssh,
}


def runner_for(target: str, ssh_params: Optional[dict] = None, **kw) -> Runner:
    """« local » ou « ssh:user@hôte » → l'exécuteur correspondant."""
    if not target or target == "local":
        return LocalRunner(**kw)
    if target.startswith("ssh:"):
        params = dict(ssh_params or {})
        params.setdefault("SSH_HOST", target[len("ssh:") :])
        return SshRunner.from_params(params, **kw)
    raise ValidationError("Unknown target: {target}", target=target)


def gather_facts(runner: Runner) -> HostFacts:
    return runner.facts()
