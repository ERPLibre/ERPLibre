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
une seconde fois, ce qui isolerait un serveur de son propre client. Dans
l'espace, l'utilisateur apparaît comme root : PGUSER garde le vrai nom,
pour psql.
"""

import os
import pwd
import re
import shlex
import shutil
import subprocess

NETNS_ENV = "ERPLIBRE_NETNS"
INSIDE_ENV = "ERPLIBRE_IN_NETNS"

# Les outils qui démarrent un serveur Odoo et l'interrogent par HTTP.
HTTP_TOOLS = re.compile(r"(report_migration|smoke_public_url|smoke_internal_ui)\.py")


def requested(environ=None):
    """Vrai quand la coupure est demandée et que ce processus est dehors."""
    environ = os.environ if environ is None else environ
    return environ.get(NETNS_ENV) == "1" and not environ.get(INSIDE_ENV)


def real_user():
    return pwd.getpwuid(os.getuid()).pw_name


def prefix(environ=None):
    """Le début d'une commande qui entre dans l'espace : [argv]."""
    environ = os.environ if environ is None else environ
    return [
        "unshare",
        "--user",
        "--map-root-user",
        "--net",
        "env",
        "%s=1" % INSIDE_ENV,
        "PGUSER=%s" % (environ.get("PGUSER") or real_user()),
    ]


def wrap_argv(argv, environ=None):
    """argv lancé dans l'espace, la boucle locale montée ; inchangé quand
    la coupure n'est pas demandée ou déjà en place."""
    if not requested(environ):
        return list(argv)
    corps = 'ip link set lo up && exec "$@"'
    return prefix(environ) + ["bash", "-c", corps, "netns"] + list(argv)


def shell_prefix(environ=None):
    """Le préfixe shell qui fait entrer les mots suivants dans l'espace,
    espace final compris ; "" quand la coupure n'est pas demandée."""
    if not requested(environ):
        return ""
    corps = 'ip link set lo up && exec "$@"'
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
    corps = "ip link set lo up && %s" % command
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
    """(vrai, raison) : l'espace se crée, la boucle s'y monte, et PostgreSQL
    est joint par socket. La raison dit ce qui manque."""
    for outil in ("unshare", "ip"):
        if not shutil.which(outil):
            return False, "%s not found" % outil
    if not postgresql_by_socket(environ, config_path):
        return False, "PostgreSQL is reached over TCP, not a socket"
    try:
        fait = run(
            [
                "unshare",
                "--user",
                "--map-root-user",
                "--net",
                "ip",
                "link",
                "set",
                "lo",
                "up",
            ],
            capture_output=True,
            text=True,
            timeout=30,
        )
    except (OSError, subprocess.TimeoutExpired) as exc:
        return False, str(exc).splitlines()[0][:200]
    if fait.returncode:
        erreur = (fait.stderr or fait.stdout or "unshare").strip().splitlines()
        return False, (erreur[-1] if erreur else "unshare")[:200]
    return True, ""
