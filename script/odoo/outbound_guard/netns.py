# -*- coding: utf-8 -*-
# © 2026 TechnoLibre (http://www.technolibre.ca)
# License AGPL-3.0 or later (http://www.gnu.org/licenses/agpl)
"""Les processus Odoo d'une migration, sans réseau sortant.

Le verrou des envois (erplibre_outbound_guard.py) arrête ce qui passe par
les méthodes d'Odoo. Un module qui ouvre lui-même une connexion — smtplib
direct, API de paiement, IAP, SFTP — y échappe : dans un espace de noms
réseau à lui (`unshare --user --map-root-user --net`), le processus n'a que
sa boucle locale, montée au départ. PostgreSQL reste joignable par son
socket Unix, pas par TCP : la coupure n'est armée que dans ce cas.

Trois points d'entrée :

  odoo_bin.sh       se relance lui-même dans l'espace quand NETNS_ENV
                    vaut « 1 » : run.sh, les scripts d'addons, OpenUpgrade
                    depuis 14 et tout appel Python qui passe par lui
  wrap_argv         les lancements directs d'odoo-bin (report_migration,
                    OpenUpgrade jusqu'à 13)
  wrap_command      les outils qui démarrent un serveur ET l'interrogent :
                    ils tournent entiers dans l'espace, sinon leur client
                    ne joindrait pas leur serveur

INSIDE_ENV marque un processus déjà dans l'espace : rien n'est relancé
une seconde fois, ce qui isolerait un serveur de son propre client.

Le corps exécuté dans l'espace (body) monte la boucle locale en root de
l'espace, puis redescend au vrai utilisateur avant d'exécuter la commande :
ce module, lancé en script avec --drop, crée un second espace utilisateur
qui associe l'uid et le gid réels, relevés hors de l'espace, au root du
premier. La commande voit donc son vrai uid — Odoo 8 refuse de démarrer
en root. La redescente se fait en Python plutôt que par
`unshare --map-user`, que util-linux n'offre qu'à partir de 2.38. PGUSER
garde le vrai nom, pour psql.
"""

import os
import pwd
import re
import shlex
import shutil
import subprocess
import sys

NETNS_ENV = "ERPLIBRE_NETNS"
INSIDE_ENV = "ERPLIBRE_IN_NETNS"

# Les outils qui démarrent un serveur Odoo et l'interrogent par HTTP.
HTTP_TOOLS = re.compile(r"(report_migration|smoke_public_url|smoke_internal_ui)\.py")


def requested(environ=None):
    """Vrai quand la coupure est demandée et que ce processus est dehors."""
    environ = os.environ if environ is None else environ
    return environ.get(NETNS_ENV) == "1" and not environ.get(INSIDE_ENV)


# Le drapeau CLONE_NEWUSER de unshare(2), pour un Python sans os.unshare.
CLONE_NEWUSER = 0x10000000

# Chemins absolus calculés à l'import : un changement de répertoire courant
# ultérieur ne les déplace pas.
SCRIPT = os.path.abspath(__file__)
RACINE = os.path.dirname(os.path.dirname(os.path.dirname(os.path.dirname(SCRIPT))))


def real_user():
    """Le nom de l'utilisateur réel ; "" quand son uid n'a pas d'entrée
    dans la base des comptes."""
    try:
        return pwd.getpwuid(os.getuid()).pw_name
    except KeyError:
        return ""


def tooling_python():
    """L'interpréteur de l'outillage, .venv.erplibre du checkout, chemin
    absolu ; à défaut, celui qui exécute ce module."""
    venv = os.path.join(RACINE, ".venv.erplibre", "bin", "python")
    if os.access(venv, os.X_OK):
        return venv
    return sys.executable or "python3"


def drop_argv(uid=None, gid=None):
    """Le début de la commande qui, dans l'espace, redescend à uid/gid —
    par défaut ceux de ce processus, relevés hors de l'espace — puis
    exécute les mots qui suivent. -I tient le PYTHONPATH du verrou hors de
    cet interpréteur ; l'environnement passe intact à la commande."""
    return [
        tooling_python(),
        "-I",
        SCRIPT,
        "--drop",
        str(os.getuid() if uid is None else uid),
        str(os.getgid() if gid is None else gid),
        "--",
    ]


def body(uid=None, gid=None):
    """Le corps shell exécuté dans l'espace, sans la commande : boucle
    locale montée, puis exec de la redescente. Seul constructeur de ce
    corps, pour tous les points d'entrée."""
    return "ip link set lo up && exec %s" % " ".join(
        shlex.quote(a) for a in drop_argv(uid, gid)
    )


def drop_to(uid, gid):
    """Crée un espace utilisateur où uid/gid correspondent au root de
    l'espace courant : le processus y porte uid et gid, sans capacité
    après exec. Lève OSError quand le noyau refuse."""
    if hasattr(os, "unshare"):
        os.unshare(CLONE_NEWUSER)
    else:
        import ctypes

        libc = ctypes.CDLL(None, use_errno=True)
        if libc.unshare(CLONE_NEWUSER) != 0:
            numero = ctypes.get_errno()
            raise OSError(numero, os.strerror(numero))
    for chemin, contenu in (
        ("/proc/self/setgroups", "deny"),
        ("/proc/self/uid_map", "%d 0 1" % uid),
        ("/proc/self/gid_map", "%d 0 1" % gid),
    ):
        with open(chemin, "w") as fh:
            fh.write(contenu)


def main(argv):
    """Deux usages en script :

      --enter -- COMMANDE...         exécute la commande dans l'espace
                                     (wrap_argv), ou telle quelle quand la
                                     coupure n'est pas demandée
      --drop UID GID -- COMMANDE...  dans l'espace, redescend à uid/gid
                                     puis exécute la commande

    Rend 2 sur un appel mal formé, 1 quand l'exec ou la redescente échoue."""
    try:
        if len(argv) >= 3 and argv[0] == "--enter" and argv[1] == "--":
            commande = wrap_argv(argv[2:])
            os.execvp(commande[0], commande)
        if len(argv) >= 5 and argv[0] == "--drop" and argv[3] == "--":
            drop_to(int(argv[1]), int(argv[2]))
            os.execvp(argv[4], argv[4:])
    except (OSError, ValueError) as exc:
        sys.stderr.write("netns: %s\n" % exc)
        return 1
    sys.stderr.write(
        "usage: netns.py --enter -- COMMAND... | --drop UID GID -- COMMAND...\n"
    )
    return 2


def prefix(environ=None):
    """Le début d'une commande qui entre dans l'espace : [argv]. PGUSER
    n'est posé que s'il a une valeur, reçue ou trouvée."""
    environ = os.environ if environ is None else environ
    argv = [
        "unshare",
        "--user",
        "--map-root-user",
        "--net",
        "env",
        "%s=1" % INSIDE_ENV,
    ]
    utilisateur = environ.get("PGUSER") or real_user()
    if utilisateur:
        argv.append("PGUSER=%s" % utilisateur)
    return argv


def wrap_argv(argv, environ=None):
    """argv lancé dans l'espace, la boucle locale montée ; inchangé quand
    la coupure n'est pas demandée ou déjà en place."""
    if not requested(environ):
        return list(argv)
    return prefix(environ) + ["bash", "-c", body() + ' "$@"', "netns"] + list(argv)


def shell_prefix(environ=None):
    """Le préfixe shell qui fait entrer les mots suivants dans l'espace,
    espace final compris ; "" quand la coupure n'est pas demandée."""
    if not requested(environ):
        return ""
    corps = body() + ' "$@"'
    return (
        " ".join(
            shlex.quote(a) for a in prefix(environ) + ["bash", "-c", corps, "netns"]
        )
        + " "
    )


def wrap_command(command, environ=None):
    """Une commande shell d'un outil HTTP, lancée entière dans l'espace ;
    les autres commandes restent telles quelles."""
    if not requested(environ) or not HTTP_TOOLS.search(command or ""):
        return command
    corps = "%s bash -c %s" % (body(), shlex.quote(command))
    return " ".join(
        [shlex.quote(a) for a in prefix(environ)] + ["bash", "-c", shlex.quote(corps)]
    )


def postgresql_by_socket(environ=None, config_path="config.conf"):
    """Vrai quand libpq et Odoo joignent PostgreSQL par un socket Unix :
    PGHOST vide ou un chemin, et db_host de la configuration vide."""
    environ = os.environ if environ is None else environ
    hote = environ.get("PGHOST", "")
    if hote and not hote.startswith("/"):
        return False
    try:
        with open(config_path) as fh:
            for ligne in fh:
                cle, _sep, valeur = ligne.partition("=")
                if cle.strip() == "db_host":
                    valeur = valeur.strip()
                    if valeur not in ("", "False", "None") and not valeur.startswith(
                        "/"
                    ):
                        return False
    except OSError:
        pass
    return True


def available(environ=None, config_path="config.conf", run=subprocess.run):
    """(vrai, raison) : l'espace se crée, la boucle s'y monte, la
    redescente rend le vrai uid, et PostgreSQL est joint par socket. La
    sonde passe par le même corps que les lancements réels. La raison dit
    ce qui manque."""
    for outil in ("unshare", "ip"):
        if not shutil.which(outil):
            return False, "%s not found" % outil
    if not postgresql_by_socket(environ, config_path):
        return False, "PostgreSQL is reached over TCP, not a socket"
    attendu = os.getuid()
    try:
        fait = run(
            prefix(environ) + ["bash", "-c", body() + " id -u"],
            capture_output=True,
            text=True,
            timeout=30,
        )
    except (OSError, subprocess.TimeoutExpired) as exc:
        return False, str(exc).splitlines()[0][:200]
    if fait.returncode:
        erreur = (fait.stderr or fait.stdout or "unshare").strip().splitlines()
        return False, (erreur[-1] if erreur else "unshare")[:200]
    obtenu = (fait.stdout or "").strip()
    if obtenu != str(attendu):
        return False, ("uid %s instead of %d" % (obtenu or "?", attendu))[:200]
    return True, ""


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
