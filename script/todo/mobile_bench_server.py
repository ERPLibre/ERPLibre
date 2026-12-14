#!/usr/bin/env python3
# © 2026 TechnoLibre (http://www.technolibre.ca)
# License AGPL-3.0 or later (http://www.gnu.org/licenses/agpl)
"""Le banc d'essai mobile local : la source du module, les bases et les
processus.

Ce module agit : il lit le dépôt d'addons par git, exporte le module de
chat dans `cache/mobile_bench/addons_extra`, construit le gabarit
`mobile_bench_tpl` et en copie la base `mobile_bench`, puis lance et
arrête l'Odoo du banc. Il émet aussi le certificat serveur, signé par
l'autorité du banc, et lance les deux mandataires http et https qui
exposent cet Odoo sur l'adresse LAN, le ntfy du banc, lancé depuis son
binaire, avec l'accès du téléphone, le répondeur STUN (UDP) que la
rangée `mail.ice.server` de la base désigne, et le pair web d'appel
(mobile_bench_callpeer), sur la boucle locale. Chaque commande passe par un `run`
ou un `popen` injecté, à la signature de subprocess.run ou
subprocess.Popen, que les tests remplacent ; `/proc` aussi s'injecte.

Garde-fous :

- toute suppression et toute coupure de connexions passent par
  mobile_bench.assert_bench_db, avant la moindre commande ;
- le dépôt d'addons ne reçoit que `log`, `show`, `archive` et un `fetch`
  explicite : ni checkout, ni merge, ni reset ;
- une valeur venue de l'extérieur (URL, clé, uuid) arrive à psql comme
  variable `-v`, citée par psql (`:'nom'`), jamais formatée dans le SQL.
  psql n'interpole pas les variables d'une requête passée par `-c` : le
  SQL passe donc toujours par l'entrée standard ;
- le gabarit reçoit sa clé en dernier, et la copie sa marque de fin en
  dernier : une construction ou une copie interrompue reste sans marque,
  et template_state ou copy_state la voient incomplète ;
- chaque serveur tourne dans sa propre session, son pid dans
  `cache/mobile_bench/run/<nom>.pid`. Un pid ne reçoit de signal, et
  n'est adopté, que si sa cmdline porte les arguments du banc : un pid
  repris par un autre programme après un redémarrage n'est jamais
  touché. L'adoption exige en plus que le serveur réponde ;
- les mandataires, ntfy et STUN n'écoutent que l'adresse LAN : sans elle, ou
  devant la boucle locale ou 0.0.0.0, rien n'est lancé ;
- rien ne passe par sudo : ntfy tourne sous l'utilisateur courant, avec
  la configuration et le fichier d'accès du banc, et le service ntfy du
  système reste tel quel.
"""

import ast
import contextlib
import datetime
import getpass
import http.client
import io
import json
import os
import re
import shlex
import shutil
import signal
import socket
import subprocess
import sys
import tarfile
import tempfile
import time
import urllib.request
import uuid
from pathlib import Path

from script.reverse_proxy import local_cert
from script.todo import mobile_bench as mb
from script.todo import mobile_bench_stun as stun
from script.todo import ntfy_mobile

#: La marque que copy_template pose sur `mobile_bench` une fois la copie
#: complète ; copy_state ne tient pour bonne qu'une base qui la porte.
COPY_MARK = "mobile_bench:copy-complete"

#: Lignes du journal d'Odoo citées quand une étape du gabarit échoue.
LOG_TAIL = 40

#: Le script de post-installation, lu par `odoo-bin shell` sur le gabarit.
#: Il figure dans la clé du gabarit : le modifier marque le gabarit périmé.
#: Les mots de passe, l'URL et l'URI du STUN arrivent par l'environnement
#: du processus et n'y figurent jamais. Le shell d'Odoo annule sa transaction en sortant,
#: d'où le commit final.
POST_INSTALL = """
import os

groupes = [
    env.ref("base.group_user").id,
    env.ref("project.group_project_user").id,
]
utilisateurs = {}
for login, nom, variable in (
    ("bench_phone", "Bench phone", "BENCH_PHONE_PASSWORD"),
    ("bench_peer", "Bench peer", "BENCH_PEER_PASSWORD"),
    ("bench_emu", "Bench emulator", "BENCH_EMU_PASSWORD"),
):
    utilisateurs[login] = env["res.users"].create(
        {
            "name": nom,
            "login": login,
            "password": os.environ[variable],
            "groups_id": [(6, 0, groupes)],
        }
    )
telephone = utilisateurs["bench_phone"]
pair = utilisateurs["bench_peer"]
emu = utilisateurs["bench_emu"]

# Le canal de groupe des trois utilisateurs. Créé au nom de bench_peer :
# create() ajoute l'utilisateur courant aux membres, qui serait sinon le
# superutilisateur du shell. Aucun message « a rejoint » n'est posté.
canal = (
    env["discuss.channel"]
    .with_user(pair)
    .create(
        {
            "name": "Bench chat",
            "channel_type": "group",
            "channel_partner_ids": [
                (4, telephone.partner_id.id),
                (4, emu.partner_id.id),
            ],
        }
    )
    .sudo()
)
attendus = {
    telephone.partner_id.id,
    pair.partner_id.id,
    emu.partner_id.id,
}
presents = set(canal.channel_member_ids.partner_id.ids)
if presents != attendus:
    raise Exception("Bench chat members: %s != %s" % (presents, attendus))

# Les conversations directes (`chat`) : téléphone–pair, et pair–émulateur,
# qu'un appel entre deux pairs web emprunte sans faire sonner d'appareil.
# channel_get ajoute l'utilisateur courant à la paire qu'on lui donne.
env["discuss.channel"].with_user(telephone).channel_get([pair.partner_id.id])
env["discuss.channel"].with_user(pair).channel_get([emu.partner_id.id])

# Le canal public des trois utilisateurs, créé par bench_peer, qui en est
# membre d'office.
public = env["discuss.channel"].with_user(pair).channel_create("Bench channel", None)
public.add_members(partner_ids=[telephone.partner_id.id, emu.partner_id.id])
public = public.sudo()
if public.channel_type != "channel":
    raise Exception("Bench channel type: %s" % public.channel_type)
presents = set(public.channel_member_ids.partner_id.ids)
if presents != attendus:
    raise Exception("Bench channel members: %s != %s" % (presents, attendus))

env["project.project"].create(
    {"name": "Bench project", "privacy_visibility": "employees"}
)

# Les réglages de chaque utilisateur existent d'avance : créés à la
# demande, deux requêtes simultanées qui les créent butent sur l'unicité
# de res.users.settings.
for utilisateur in utilisateurs.values():
    env["res.users.settings"]._find_or_create_for_user(utilisateur)

# Les clés VAPID tirées d'avance, pour la même raison : deux requêtes qui
# les tirent ensemble sur une base qui n'en a pas créent toutes deux le
# paramètre.
env["mail.push.device"].get_web_push_vapid_public_key()

# Le STUN du banc, seule rangée ICE : sans rangée, Odoo donne aux clients
# des serveurs STUN publics, qu'un banc hors ligne ne joint pas.
env["mail.ice.server"].create(
    {"server_type": "stun", "uri": os.environ["BENCH_STUN_URI"]}
)

parametres = env["ir.config_parameter"].sudo()
parametres.set_param("web.base.url", os.environ["BENCH_BASE_URL"])
parametres.set_param("web.base.url.freeze", "True")
env.cr.commit()
"""


def _odoo_bin(p):
    return p.root / f"odoo{mb.ODOO_VERSION}" / "odoo" / "odoo-bin"


def _filestore(p, name):
    return p.data / "filestore" / mb.assert_bench_db(name)


def _sortie(resultat):
    """stdout puis stderr d'un CompletedProcess, en texte."""
    morceaux = []
    for flux in (resultat.stdout, resultat.stderr):
        if isinstance(flux, bytes):
            flux = flux.decode("utf-8", "replace")
        if flux:
            morceaux.append(flux)
    return "".join(morceaux)


def _queue(texte, n=LOG_TAIL):
    return "\n".join(texte.splitlines()[-n:])


def _check_ref(ref):
    """BenchError pour une référence vide ou qui se lirait comme une option
    de git ; `ref` sinon."""
    if not ref or ref.startswith("-"):
        raise mb.BenchError(f"invalid git ref: {ref!r}")
    return ref


# ─── Source du module ─────────────────────────────────────────────────────


def _fetch_hint(repo):
    return f"git -C {repo} fetch {mb.REMOTE} {mb.BRANCH}"


def module_source(repo, ref=mb.REF, run=subprocess.run):
    """Le ModuleSource du module de chat à `ref` dans `repo`, ou None
    quand la référence ou le module y manque.

    Le manifeste se lit au sha que rend `git log`, et non à `ref` : un
    fetch entre les deux appels ne mélange pas deux commits. Il s'évalue
    par ast.literal_eval, sans rien exécuter ; illisible, sa version vaut
    "". BenchError quand `ref` se lirait comme une option."""
    repo = Path(repo)
    _check_ref(ref)
    journal = run(
        ["git", "-C", str(repo), "log", "-1", "--format=%H%x00%s", ref, "--"],
        capture_output=True,
        text=True,
        check=False,
    )
    sha, nul, sujet = journal.stdout.strip().partition("\0")
    if journal.returncode != 0 or not nul or not sha:
        return None
    manifeste = run(
        ["git", "-C", str(repo), "show", f"{sha}:{mb.CHAT_MODULE}/__manifest__.py"],
        capture_output=True,
        text=True,
        check=False,
    )
    if manifeste.returncode != 0:
        return None
    try:
        lu = ast.literal_eval(manifeste.stdout)
    except (ValueError, SyntaxError, MemoryError, RecursionError):
        lu = None
    version = str(lu.get("version", "")) if isinstance(lu, dict) else ""
    return mb.ModuleSource(sha=sha, subject=sujet, version=version)


def fetch_module(repo, run=subprocess.run):
    """(ok, sortie) de `git fetch` de la branche du module depuis le
    dépôt distant https. Seule la référence de suivi bouge : la branche et
    l'arbre de travail du dépôt restent tels quels."""
    resultat = run(
        ["git", "-C", str(repo), "fetch", mb.REMOTE, mb.BRANCH],
        capture_output=True,
        text=True,
        check=False,
    )
    return resultat.returncode == 0, _sortie(resultat)


def _extraire(archive, destination):
    """Extrait l'archive tar `archive` (bytes) dans `destination`.

    Le filtre « data » de tarfile refuse un chemin absolu, une remontée
    `..`, un lien qui sort du dossier et un fichier spécial ; le test des
    noms refuse en plus tout membre hors du dossier du module. BenchError
    dans les deux cas."""
    prefixe = mb.CHAT_MODULE + "/"
    try:
        with tarfile.open(fileobj=io.BytesIO(archive), mode="r:") as tar:
            for membre in tar.getmembers():
                if membre.name != mb.CHAT_MODULE and not membre.name.startswith(
                    prefixe
                ):
                    raise mb.BenchError(
                        f"archive member outside {mb.CHAT_MODULE}: {membre.name!r}"
                    )
            tar.extractall(destination, filter="data")
    except tarfile.TarError as e:
        raise mb.BenchError(f"unusable archive of {mb.CHAT_MODULE}: {e}") from e


def export_module(p, repo, ref=mb.REF, run=subprocess.run):
    """Exporte le module de chat de `ref` dans `p.addons_extra` et rend
    son ModuleSource.

    L'archive se prend au sha lu par module_source, s'extrait dans un
    dossier temporaire sous `p.cache`, puis remplace l'ancien dossier du
    module par deux renommages dans le même système de fichiers. Un échec
    à n'importe quelle étape laisse l'ancien module en place et aucun
    dossier temporaire. BenchError qui donne la commande de fetch quand la
    référence ou le module manque."""
    repo = Path(repo)
    source = module_source(repo, ref, run=run)
    if source is None:
        raise mb.BenchError(
            f"{mb.CHAT_MODULE} not found at {ref} in {repo}; fetch it with:"
            f" {_fetch_hint(repo)}"
        )
    archive = run(
        ["git", "-C", str(repo), "archive", "--format=tar", source.sha, mb.CHAT_MODULE],
        capture_output=True,
        check=False,
    )
    if archive.returncode != 0:
        raise mb.BenchError(
            f"git archive {source.sha[:7]} failed: {_sortie(archive).strip()}"
        )
    p.cache.mkdir(parents=True, exist_ok=True)
    temporaire = Path(tempfile.mkdtemp(dir=p.cache, prefix=".export-"))
    try:
        _extraire(archive.stdout, temporaire)
        nouveau = temporaire / mb.CHAT_MODULE
        if not (nouveau / "__manifest__.py").is_file():
            raise mb.BenchError(
                f"the archive of {source.sha[:7]} has no {mb.CHAT_MODULE}/__manifest__.py"
            )
        p.addons_extra.mkdir(parents=True, exist_ok=True)
        cible = p.addons_extra / mb.CHAT_MODULE
        ancien = temporaire / "previous"
        if cible.exists():
            cible.rename(ancien)
        try:
            nouveau.rename(cible)
        except BaseException:
            if ancien.exists() and not cible.exists():
                ancien.rename(cible)
            raise
    finally:
        shutil.rmtree(temporaire, ignore_errors=True)
    return source


# ─── PostgreSQL ───────────────────────────────────────────────────────────


def psql(sql, db="postgres", run=subprocess.run, variables=None):
    """La sortie brute (-A -t), sans blancs autour, de `sql` sur `db`.

    Le SQL passe par l'entrée standard, chaque variable par `-v k=v` : le
    SQL les lit en `:'k'` (littéral) ou `:"k"` (identifiant), citées par
    psql. ON_ERROR_STOP rend un code non nul à la première erreur ;
    BenchError porte alors le message de psql."""
    argv = ["psql", "-X", "-A", "-t", "-q", "-v", "ON_ERROR_STOP=1"]
    for cle, valeur in (variables or {}).items():
        argv += ["-v", f"{cle}={valeur}"]
    argv += ["-d", db]
    resultat = run(argv, input=sql, capture_output=True, text=True, check=False)
    if resultat.returncode != 0:
        raise mb.BenchError(f"psql on {db}: {(resultat.stderr or '').strip()}")
    return (resultat.stdout or "").strip()


def db_exists(name, run=subprocess.run):
    """Vrai quand la base `name` existe."""
    sortie = psql(
        "SELECT 1 FROM pg_database WHERE datname = :'name'",
        run=run,
        variables={"name": name},
    )
    return sortie == "1"


def key_on(name, run=subprocess.run):
    """Le commentaire (COMMENT ON DATABASE) de la base `name`, "" quand
    elle n'en a pas ou n'existe pas."""
    return psql(
        "SELECT coalesce(shobj_description(oid, 'pg_database'), '')"
        " FROM pg_database WHERE datname = :'name'",
        run=run,
        variables={"name": name},
    )


def installed_modules(name, run=subprocess.run):
    """L'ensemble des noms de MODULES à l'état `installed` dans la base
    `name`, l'une des deux du banc. La liste arrive à psql comme variable
    et le SQL la découpe."""
    sortie = psql(
        "SELECT name FROM ir_module_module WHERE state = 'installed'"
        " AND name = ANY(string_to_array(:'modules', ','))",
        db=mb.assert_bench_db(name),
        run=run,
        variables={"modules": ",".join(mb.MODULES)},
    )
    return {ligne.strip() for ligne in sortie.splitlines() if ligne.strip()}


def _comment(name, value, variable, run):
    psql(
        f"COMMENT ON DATABASE :\"db\" IS :'{variable}'",
        run=run,
        variables={"db": mb.assert_bench_db(name), variable: value},
    )


def terminate(name, run=subprocess.run):
    """Coupe les connexions à la base `name`, l'une des deux du banc."""
    mb.assert_bench_db(name)
    psql(
        "SELECT pg_terminate_backend(pid) FROM pg_stat_activity"
        " WHERE datname = :'name' AND pid <> pg_backend_pid()",
        run=run,
        variables={"name": name},
    )


def drop(p, name, run=subprocess.run):
    """Supprime la base `name`, l'une des deux du banc, puis son filestore.

    Le refus d'un autre nom précède toute commande. Un dropdb en échec
    lève BenchError et laisse le filestore, qui appartient encore à une
    base vivante."""
    mb.assert_bench_db(name)
    terminate(name, run=run)
    resultat = run(
        ["dropdb", "--if-exists", name],
        capture_output=True,
        text=True,
        check=False,
    )
    if resultat.returncode != 0:
        raise mb.BenchError(f"dropdb {name}: {(resultat.stderr or '').strip()}")
    shutil.rmtree(_filestore(p, name), ignore_errors=True)


# ─── Gabarit et copie ─────────────────────────────────────────────────────


def template_state(p, expected_key, run=subprocess.run):
    """« missing » sans gabarit, « ok » quand sa clé vaut `expected_key`,
    « stale » sinon : clé différente, ou absente parce que la construction
    s'est arrêtée avant sa dernière étape. Une clé attendue vide ne valide
    rien."""
    if not db_exists(mb.TEMPLATE, run=run):
        return "missing"
    cle = key_on(mb.TEMPLATE, run=run)
    return "ok" if expected_key and cle == expected_key else "stale"


def _echec(p, etape, resultat):
    """BenchError d'une étape d'Odoo : les LOG_TAIL dernières lignes de sa
    sortie, puis celles du journal. Avec `logfile` posé, Odoo écrit son
    journal dans le fichier ; la sortie ne porte que ce qui précède sa
    mise en place et la trace d'une exception du shell."""
    parties = []
    sortie = _sortie(resultat)
    if sortie.strip():
        parties.append(_queue(sortie))
    journal = p.log / "odoo.log"
    with contextlib.suppress(OSError):
        texte = journal.read_text(encoding="utf-8", errors="replace")
        if texte.strip():
            parties.append(f"--- {journal} ---\n{_queue(texte)}")
    detail = "\n".join(parties)
    return mb.BenchError(f"{etape} failed (exit {resultat.returncode}):\n{detail}")


def build_template(
    p, python, secrets, base_url, key, run=subprocess.run, log=print, *, stun_uri
):
    """Construit `mobile_bench_tpl` sous son nom final.

    Supprime l'ancien gabarit, installe MODULES sans démo, vérifie qu'ils
    sont tous installés, lance POST_INSTALL par `odoo-bin shell` avec les
    mots de passe, `base_url` et `stun_uri` (voir mobile_bench.stun_uri)
    dans l'environnement, et pose la clé `key`
    EN DERNIER. Une étape en échec lève BenchError avec les dernières
    lignes d'Odoo et laisse un gabarit sans clé, que template_state dit
    périmé. Lit `p.odoo_conf`, qui doit exister, et exige le module
    exporté dans `p.addons_extra` : sans lui, une autre copie du module
    sur l'addons_path s'installerait sous une clé qui nomme l'export.
    ValueError pour une clé vide ; les refus précèdent toute commande."""
    if not key:
        raise ValueError("empty template key")
    if not p.odoo_conf.is_file():
        raise mb.BenchError(f"{p.odoo_conf} is missing")
    manifeste = p.addons_extra / mb.CHAT_MODULE / "__manifest__.py"
    if not manifeste.is_file():
        raise mb.BenchError(f"{manifeste} is missing; export the module first")
    p.data.mkdir(parents=True, exist_ok=True)
    p.log.mkdir(parents=True, exist_ok=True)
    base = [str(python), str(_odoo_bin(p))]
    conf = ["-c", str(p.odoo_conf), "-d", mb.TEMPLATE]

    drop(p, mb.TEMPLATE, run=run)
    log(f"{mb.TEMPLATE}: installing {','.join(mb.MODULES)}")
    installation = run(
        base
        + conf
        + ["-i", ",".join(mb.MODULES), "--without-demo=all", "--stop-after-init"],
        capture_output=True,
        text=True,
        check=False,
    )
    if installation.returncode != 0:
        raise _echec(p, "module install", installation)
    # `-i` d'un module introuvable sur l'addons_path ne fait que l'ignorer
    # dans le journal, et Odoo sort en 0 : seule la table des modules dit
    # ce qui est réellement installé.
    manquants = sorted(set(mb.MODULES) - installed_modules(mb.TEMPLATE, run=run))
    if manquants:
        raise mb.BenchError(
            f"{mb.TEMPLATE}: not installed after -i: {', '.join(manquants)}"
            f" (see {p.log / 'odoo.log'})"
        )

    log(f"{mb.TEMPLATE}: post-install (users, chats, channel, project, STUN)")
    env = dict(os.environ)
    env.update(
        {
            "BENCH_PHONE_PASSWORD": secrets["BENCH_PHONE_PASSWORD"],
            "BENCH_PEER_PASSWORD": secrets["BENCH_PEER_PASSWORD"],
            "BENCH_EMU_PASSWORD": secrets["BENCH_EMU_PASSWORD"],
            "BENCH_BASE_URL": base_url,
            "BENCH_STUN_URI": stun_uri,
        }
    )
    post = run(
        base + ["shell"] + conf + ["--no-http"],
        input=POST_INSTALL,
        env=env,
        capture_output=True,
        text=True,
        check=False,
    )
    # Une exception du script se lit à sa trace : selon la version, le
    # shell d'Odoo ne la traduit pas toujours en code de sortie.
    if post.returncode != 0 or "Traceback" in _sortie(post):
        raise _echec(p, "post-install", post)

    _comment(mb.TEMPLATE, key, "key", run)
    log(f"{mb.TEMPLATE}: ready ({key})")


def copy_state(run=subprocess.run):
    """« missing » sans `mobile_bench`, « ok » quand elle porte COPY_MARK,
    « partial » sinon : une copie arrêtée avant sa dernière étape."""
    if not db_exists(mb.DB, run=run):
        return "missing"
    return "ok" if key_on(mb.DB, run=run) == COPY_MARK else "partial"


def copy_template(p, run=subprocess.run):
    """Crée `mobile_bench` par copie du gabarit, filestore compris, avec
    un `database.uuid` neuf, comme une base dupliquée par Odoo.

    Refuse (BenchError, sans rien toucher) quand `mobile_bench` existe
    déjà. Coupe les connexions au gabarit, que createdb exige libre. Après
    createdb, toute interruption, Ctrl+C compris, supprime la base et son
    filestore avant de relancer l'erreur ; COPY_MARK se pose en dernier."""
    if db_exists(mb.DB, run=run):
        raise mb.BenchError(f"{mb.DB} already exists; drop it first")
    terminate(mb.TEMPLATE, run=run)
    cible = _filestore(p, mb.DB)
    # Un filestore sans base : le reste d'une copie tuée avant createdb
    shutil.rmtree(cible, ignore_errors=True)
    creation = run(
        ["createdb", "-T", mb.TEMPLATE, "--strategy=file_copy", mb.DB],
        capture_output=True,
        text=True,
        check=False,
    )
    if creation.returncode != 0:
        raise mb.BenchError(f"createdb {mb.DB}: {(creation.stderr or '').strip()}")
    try:
        source = _filestore(p, mb.TEMPLATE)
        if source.is_dir():
            shutil.copytree(source, cible)
        psql(
            "UPDATE ir_config_parameter SET value = :'uuid'"
            " WHERE key = 'database.uuid'",
            db=mb.DB,
            run=run,
            variables={"uuid": str(uuid.uuid4())},
        )
        _comment(mb.DB, COPY_MARK, "mark", run)
    except BaseException:
        with contextlib.suppress(Exception):
            drop(p, mb.DB, run=run)
        raise


#: Avance la séquence qu'Odoo 18 compare, à chaque requête et à chaque
#: tour du cron (Registry.check_signaling), à la valeur qu'il a lue : un
#: écart vide le cache `default`, où ir.config_parameter._get_param garde
#: chaque paramètre (@ormcache('key')). Sans cela, un Odoo qui tourne
#: garde l'ancien `web.base.url` jusqu'à son redémarrage. Passer par
#: pg_class rend la requête inerte sur une base où Odoo n'a pas encore
#: créé la séquence : nextval('…') la résoudrait à l'analyse et
#: échouerait.
_SIGNAL_CACHE_DEFAULT = (
    "SELECT nextval(c.oid) FROM pg_class c"
    " WHERE c.relname = 'base_cache_signaling_default' AND c.relkind = 'S'"
    " AND pg_table_is_visible(c.oid)"
)


def set_base_url(url, run=subprocess.run):
    """Pose `web.base.url` de `mobile_bench` à `url`, passée à psql comme
    variable, puis signale à un Odoo en marche de vider son cache de
    paramètres, dans le même appel à psql. Sans Odoo en marche, le
    signal ne change rien : le prochain démarrage lit la table."""
    psql(
        "UPDATE ir_config_parameter SET value = :'url' WHERE key = 'web.base.url';\n"
        f"{_SIGNAL_CACHE_DEFAULT};",
        db=mb.DB,
        run=run,
        variables={"url": url},
    )


def set_stun(uri, run=subprocess.run):
    """Remplace toutes les rangées `mail.ice.server` de type `stun` de
    `mobile_bench` par une seule, d'URI `uri` passée à psql comme
    variable, dans une transaction ; puis signale le cache comme
    set_base_url. Les rangées TURN restent telles quelles. Odoo relit la
    table à chaque `join_call` : l'appel suivant prend la nouvelle URI."""
    psql(
        "BEGIN;\n"
        "DELETE FROM mail_ice_server WHERE server_type = 'stun';\n"
        "INSERT INTO mail_ice_server (server_type, uri, create_date, write_date)"
        " VALUES ('stun', :'uri', now() AT TIME ZONE 'UTC',"
        " now() AT TIME ZONE 'UTC');\n"
        "COMMIT;\n"
        f"{_SIGNAL_CACHE_DEFAULT};",
        db=mb.DB,
        run=run,
        variables={"uri": uri},
    )


# ─── Processus, pidfiles et ports ─────────────────────────────────────────

#: Port SMTP de la conf d'Odoo. Sous 1024, seul root peut y écouter, et
#: rien n'y écoute sur un poste de développement : un envoi de courriel
#: échoue aussitôt par un refus de connexion.
DEAD_SMTP_PORT = 1

#: Délai, en secondes, entre deux sondes d'un processus qu'on attend.
POLL = 0.5

_NOM_PROCESSUS = re.compile(r"[a-z][a-z0-9_]*")
_SS_UTILISATEUR = re.compile(r'users:\(\("([^"]*)",pid=(\d+)')


def _direct_open(request, timeout):
    """urlopen sans mandataire : les variables http_proxy de
    l'environnement ne détournent pas une requête vers le banc."""
    return urllib.request.build_opener(urllib.request.ProxyHandler({})).open(
        request, timeout=timeout
    )


def _pidfile(p, name):
    if not _NOM_PROCESSUS.fullmatch(name or ""):
        raise ValueError(f"invalid process name: {name!r}")
    return p.run / f"{name}.pid"


def _read_pid(fichier):
    """Le pid du pidfile, ou None : absent, illisible, ou ≤ 1. Un pid 0 ou
    négatif viserait, par killpg, le groupe de l'appelant ou tous les
    processus ; 1 est init."""
    try:
        pid = int(fichier.read_text(encoding="utf-8").strip())
    except (OSError, ValueError):
        return None
    return pid if pid > 1 else None


def _cmdline(proc, pid):
    """Les arguments du processus `pid` lus dans `<proc>/<pid>/cmdline`, ou
    None quand il n'existe plus. Un zombie a une cmdline vide : il compte
    pour mort."""
    try:
        brut = (Path(proc) / str(pid) / "cmdline").read_bytes()
    except OSError:
        return None
    if not brut:
        return None
    return [
        a.decode("utf-8", "surrogateescape") for a in brut.rstrip(b"\0").split(b"\0")
    ]


def _is_ours(proc, pid, marker):
    """Vrai quand le processus `pid` vit et que chaque chaîne de `marker`
    (une chaîne ou un tuple) est l'un de ses arguments, en entier : un
    éditeur ouvert sur la conf du banc ne passe pas pour Odoo."""
    args = _cmdline(proc, pid)
    if args is None:
        return False
    marqueurs = (marker,) if isinstance(marker, str) else tuple(marker)
    return bool(marqueurs) and all(m in args for m in marqueurs)


def _unlink(fichier):
    with contextlib.suppress(FileNotFoundError):
        fichier.unlink()


def _write_atomic(path, text, mode):
    """Écrit `text` dans `path` par un temporaire du même dossier, créé en
    0600 par mkstemp, puis os.replace ; `path` finit en `mode`."""
    fd, temporaire = tempfile.mkstemp(dir=path.parent, prefix=f".{path.name}.")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            f.write(text)
        os.chmod(temporaire, mode)
        os.replace(temporaire, path)
    except BaseException:
        with contextlib.suppress(FileNotFoundError):
            os.unlink(temporaire)
        raise


def odoo_marker(p):
    """Les arguments qui désignent l'Odoo du banc : son odoo-bin et sa
    conf, tous deux présents dans la cmdline."""
    return (str(_odoo_bin(p)), str(p.odoo_conf))


def odoo_argv(p, python):
    """La commande de l'Odoo du banc."""
    return [str(python), str(_odoo_bin(p)), "-c", str(p.odoo_conf)]


def spawn(name, argv, p, popen=subprocess.Popen, env=None):
    """Lance `argv` dans sa propre session, sortie et erreurs ajoutées à
    `p.log/<name>.out`, depuis la racine du checkout, et écrit son pid dans
    `p.run/<name>.pid`. Rend le pid. Sa propre session fait de lui le
    meneur d'un groupe que stop signale en entier, et le tient à l'écart
    des signaux du terminal de l'appelant. ValueError pour un nom qui
    n'est pas un identifiant en minuscules, avant tout lancement."""
    fichier = _pidfile(p, name)
    p.run.mkdir(parents=True, exist_ok=True)
    p.log.mkdir(parents=True, exist_ok=True)
    with open(p.log / f"{name}.out", "ab") as sortie:
        processus = popen(
            [str(a) for a in argv],
            stdin=subprocess.DEVNULL,
            stdout=sortie,
            stderr=subprocess.STDOUT,
            start_new_session=True,
            close_fds=True,
            cwd=str(p.root),
            env=env,
        )
    _write_atomic(fichier, f"{processus.pid}\n", 0o644)
    return processus.pid


def adopt(name, p, marker, health, proc=Path("/proc")):
    """Le pid du processus `name` déjà lancé par le banc, ou None.

    Adopté seulement quand le pid du pidfile vit, que sa cmdline porte
    `marker` (voir _is_ours) ET que `health()` répond vrai. Un pid mort,
    illisible ou repris par un autre programme (redémarrage, pid
    réutilisé) : le pidfile part, et rien n'est signalé. Un processus du
    banc qui ne répond pas garde son pidfile, pour que stop l'arrête."""
    fichier = _pidfile(p, name)
    if not fichier.exists():
        return None
    pid = _read_pid(fichier)
    if pid is None or not _is_ours(proc, pid, marker):
        _unlink(fichier)
        return None
    return pid if health() else None


def stop(
    name, p, marker, *, kill=os.killpg, proc=Path("/proc"), sleep=time.sleep, grace=10.0
):
    """Arrête le processus `name` du banc et retire son pidfile.

    Ne signale que le pid d'un pidfile dont la cmdline porte `marker` :
    sans pidfile, ou pour un pid mort ou étranger, aucun signal ne part.
    SIGTERM au groupe, puis SIGKILL quand il vit encore après `grace`
    secondes, sondé toutes les POLL secondes."""
    fichier = _pidfile(p, name)
    if not fichier.exists():
        return
    pid = _read_pid(fichier)
    if pid is None or not _is_ours(proc, pid, marker):
        _unlink(fichier)
        return
    try:
        kill(pid, signal.SIGTERM)
        restant = grace
        while restant > 0 and _is_ours(proc, pid, marker):
            pas = min(POLL, restant)
            sleep(pas)
            restant -= pas
        if _is_ours(proc, pid, marker):
            kill(pid, signal.SIGKILL)
    except ProcessLookupError:
        pass
    except PermissionError as e:
        raise mb.BenchError(f"cannot signal {name} (pid {pid}): {e}") from e
    _unlink(fichier)


def jsonrpc(base, path, params=None, timeout=2.0, opener=_direct_open):
    """Le `result` d'un appel JSON-RPC d'Odoo à `base + path`. BenchError
    quand le serveur ne répond pas, ne rend pas de JSON, ou rend une
    erreur JSON-RPC, dont le message est repris."""
    requete = urllib.request.Request(
        base.rstrip("/") + path,
        data=json.dumps(
            {"jsonrpc": "2.0", "method": "call", "params": params or {}}
        ).encode(),
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    try:
        with opener(requete, timeout=timeout) as reponse:
            corps = json.load(reponse)
    except (OSError, http.client.HTTPException, ValueError) as e:
        raise mb.BenchError(f"{base}{path}: {e}") from e
    if not isinstance(corps, dict):
        raise mb.BenchError(f"{base}{path}: not a JSON-RPC answer")
    if corps.get("error"):
        erreur = corps["error"]
        detail = (
            erreur.get("data", {}).get("message") if isinstance(erreur, dict) else None
        )
        raise mb.BenchError(f"{base}{path}: {detail or erreur}")
    return corps.get("result")


def health_odoo(base, timeout=2.0, opener=_direct_open):
    """Vrai quand `base` répond à /web/webclient/version_info en Odoo de
    la version du banc : un autre programme sur le port ne passe pas."""
    try:
        info = jsonrpc(
            base, "/web/webclient/version_info", timeout=timeout, opener=opener
        )
        majeure = int(info["server_version_info"][0])
    except (mb.BenchError, KeyError, TypeError, ValueError, IndexError):
        return False
    return majeure == int(mb.ODOO_VERSION.split(".")[0])


def port_free(port, host="127.0.0.1", udp=False):
    """Vrai quand un serveur pourrait écouter `host:port` maintenant, en
    TCP, ou en UDP avec `udp`. En TCP, SO_REUSEADDR, que posent aussi Odoo
    et le mandataire, ignore les connexions en TIME_WAIT et refuse un port
    qu'un autre écoute. En UDP, il laisserait partager le port avec un
    autre socket qui le pose aussi : il n'est pas posé."""
    genre = socket.SOCK_DGRAM if udp else socket.SOCK_STREAM
    with socket.socket(socket.AF_INET, genre) as prise:
        if not udp:
            prise.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        try:
            prise.bind((host, port))
        except OSError:
            return False
    return True


def port_owner(port, run=subprocess.run, udp=False):
    """« <programme> (pid <n>) » de ce qui écoute le port TCP `port`, lu
    par `ss -ltnp` (le port UDP avec `udp`, par `ss -lunp`) ; « unknown
    process » quand ss ne dit pas le processus, comme pour celui d'un
    autre utilisateur ; None quand rien n'écoute ou que ss manque."""
    try:
        resultat = run(
            ["ss", "-H", "-lunp" if udp else "-ltnp", f"sport = :{port}"],
            capture_output=True,
            text=True,
            check=False,
        )
    except OSError:
        return None
    for ligne in (resultat.stdout or "").splitlines():
        if not ligne.strip() or ligne.startswith("State"):
            continue
        trouve = _SS_UTILISATEUR.search(ligne)
        if trouve:
            return f"{trouve.group(1)} (pid {trouve.group(2)})"
        return "unknown process"
    return None


def next_free_port(start, is_free, limit=100):
    """Le premier port à partir de `start` pour lequel `is_free(port)` est
    vrai, parmi `limit` ; BenchError sinon."""
    for port in range(start, min(start + limit, 65536)):
        if is_free(port):
            return port
    raise mb.BenchError(f"no free port in {start}-{start + limit - 1}")


def odoo_sha(p, run=subprocess.run):
    """Le commit du cœur d'Odoo du checkout, pour la clé du gabarit."""
    depot = _odoo_bin(p).parent
    resultat = run(
        ["git", "-C", str(depot), "rev-parse", "HEAD"],
        capture_output=True,
        text=True,
        check=False,
    )
    sha = (resultat.stdout or "").strip()
    if resultat.returncode != 0 or not sha:
        raise mb.BenchError(
            f"git rev-parse HEAD in {depot}: {_sortie(resultat).strip()}"
        )
    return sha


def write_odoo_conf(p, secrets, ports, db_user=None):
    """Écrit `p.odoo_conf` en 0600 (sous `p.private` en 0700) et rend son
    chemin. Le rôle PostgreSQL est l'utilisateur courant quand `db_user`
    est None ; le SMTP vise DEAD_SMTP_PORT."""
    mb.ensure_private(p)
    texte = mb.render_odoo_conf(
        p,
        addons=mb.addons_path(p.root),
        admin_passwd=secrets["BENCH_ADMIN_PASSWD"],
        db_user=db_user or getpass.getuser(),
        smtp_port=DEAD_SMTP_PORT,
        ports=ports,
    )
    _write_atomic(p.odoo_conf, texte, 0o600)
    return p.odoo_conf


def _await_ready(pid, marker, health, *, proc, sleep, wait):
    """None dès que `health()` répond vrai, sondé toutes les POLL secondes
    pendant `wait` secondes au plus ; sinon la cause de l'échec :
    « exited » quand `pid` ne porte plus `marker`, « did not answer
    within <wait> s » quand il vit encore."""
    restant = wait
    while True:
        if health():
            return None
        if not _is_ours(proc, pid, marker) or restant <= 0:
            break
        pas = min(POLL, restant)
        sleep(pas)
        restant -= pas
    if _is_ours(proc, pid, marker):
        return f"did not answer within {wait:g} s"
    return "exited"


def _tail(*fichiers):
    """Les LOG_TAIL dernières lignes de chaque fichier lisible et non vide,
    chacune sous le nom de son fichier."""
    parties = []
    for fichier in fichiers:
        with contextlib.suppress(OSError):
            texte = fichier.read_text(encoding="utf-8", errors="replace")
            if texte.strip():
                parties.append(f"--- {fichier} ---\n{_queue(texte)}")
    return "\n".join(parties)


def _odoo_tail(p):
    """La fin de `odoo.log` et de `odoo.out` (voir _tail)."""
    return _tail(p.log / "odoo.log", p.log / "odoo.out")


def start_odoo(
    p,
    python,
    secrets,
    ports=None,
    *,
    run=subprocess.run,
    popen=subprocess.Popen,
    proc=Path("/proc"),
    health=None,
    is_free=None,
    kill=os.killpg,
    sleep=time.sleep,
    wait=90.0,
    db_user=None,
):
    """Démarre l'Odoo du banc, ou adopte celui qui tourne ; rend son pid.

    Dans l'ordre : adopte un Odoo du banc qui répond ; arrête un Odoo du
    banc qui ne répond pas ; refuse un port occupé, en nommant son
    propriétaire et le prochain port libre ; écrit la conf en 0600 ;
    lance Odoo, avec REQUESTS_CA_BUNDLE quand `p.ca_bundle` existe, et
    attend jusqu'à `wait` secondes qu'il réponde. Un Odoo sorti ou muet
    est arrêté, et BenchError porte la fin de ses journaux. `wait = 0`
    rend le pid dès le lancement."""
    ports = ports or mb.PORTS
    port = ports["odoo"]
    if health is None:

        def health():
            return health_odoo(f"http://127.0.0.1:{port}")

    if is_free is None:

        def is_free(numero):
            return port_free(numero, "127.0.0.1")

    marqueur = odoo_marker(p)
    pid = adopt("odoo", p, marqueur, health, proc=proc)
    if pid is not None:
        return pid
    stop("odoo", p, marqueur, kill=kill, proc=proc, sleep=sleep)
    if not is_free(port):
        proprietaire = port_owner(port, run=run) or "unknown process"
        suivant = next_free_port(port + 1, is_free)
        raise mb.BenchError(
            f"port {port} is busy ({proprietaire}); next free port: {suivant}"
        )
    write_odoo_conf(p, secrets, ports, db_user=db_user)
    env = dict(os.environ)
    if p.ca_bundle.is_file():
        env["REQUESTS_CA_BUNDLE"] = str(p.ca_bundle)
    pid = spawn("odoo", odoo_argv(p, python), p, popen=popen, env=env)
    if wait <= 0:
        return pid
    cause = _await_ready(pid, marqueur, health, proc=proc, sleep=sleep, wait=wait)
    if cause is None:
        return pid
    stop("odoo", p, marqueur, kill=kill, proc=proc, sleep=sleep)
    raise mb.BenchError(f"Odoo {cause}:\n{_odoo_tail(p)}")


def stop_odoo(p, **kw):
    """Arrête l'Odoo du banc (voir stop) ; les arguments nommés vont à
    stop."""
    stop("odoo", p, odoo_marker(p), **kw)


# ─── Certificats et mandataires ───────────────────────────────────────────

#: Le pidfile de chaque mandataire, par schéma.
PROXIES = {"http": "proxy_http", "https": "proxy_https"}

_MOIS = ("Jan", "Feb", "Mar", "Apr", "May", "Jun",
         "Jul", "Aug", "Sep", "Oct", "Nov", "Dec")  # fmt: skip
_FIN_OPENSSL = re.compile(
    r"notAfter=([A-Z][a-z]{2})\s+(\d{1,2})\s+(\d{2}):(\d{2}):(\d{2})\s+(\d{4})\s+GMT"
)


def issue_cert(p, lan_ip, hostname):
    """Émet le certificat serveur du banc pour `lan_ip` et `hostname` (voir
    mobile_bench.cert_names), signé par l'autorité du banc, créée au
    premier appel sous le nom mobile_bench.CA_NAME. Rend les chemins de
    local_cert.issue.

    L'autorité se garde d'un appel à l'autre : le téléphone qui l'a
    importée accepte le nouveau certificat sans nouvel import. Les
    dossiers sont en 0700, les clés en 0600. Un mandataire https déjà
    lancé garde l'ancien certificat jusqu'à son redémarrage."""
    mb.ensure_private(p)
    tls = p.tls_ca.parent
    tls.mkdir(mode=0o700, exist_ok=True)
    os.chmod(tls, 0o700)
    return local_cert.issue(
        str(p.tls_server),
        mb.cert_names(lan_ip, hostname),
        ca_dir=str(p.tls_ca),
        ca_name=mb.CA_NAME,
    )


def cert_expiry(crt, run=subprocess.run):
    """La fin de validité du certificat `crt`, en UTC, lue par `openssl
    x509 -enddate -noout` ; None quand le fichier manque, qu'openssl
    échoue ou manque, ou que sa réponse ne se lit pas. Les mois sont lus
    par leur abréviation anglaise, celle qu'écrit openssl quelle que soit
    la locale."""
    crt = Path(crt)
    if not crt.is_file():
        return None
    try:
        resultat = run(
            ["openssl", "x509", "-enddate", "-noout", "-in", str(crt)],
            capture_output=True,
            text=True,
            check=False,
        )
    except OSError:
        return None
    if resultat.returncode != 0:
        return None
    trouve = _FIN_OPENSSL.search(resultat.stdout or "")
    if not trouve or trouve.group(1) not in _MOIS:
        return None
    mois = _MOIS.index(trouve.group(1)) + 1
    jour, heure, minute, seconde, annee = (int(g) for g in trouve.groups()[1:])
    try:
        return datetime.datetime(
            annee, mois, jour, heure, minute, seconde, tzinfo=datetime.timezone.utc
        )
    except ValueError:
        return None


def proxy_marker(p, scheme, ports):
    """Les arguments qui désignent le mandataire `scheme` du banc : le
    main.py du checkout et son port, plus le certificat du banc en https.
    L'adresse d'écoute n'en fait pas partie : un mandataire resté sur une
    ancienne adresse LAN est encore reconnu, donc arrêtable."""
    marqueur = (
        str(p.root / "script" / "reverse_proxy" / "main.py"),
        str(ports[scheme]),
    )
    if scheme == "https":
        marqueur += (str(mb.server_cert(p)[0]),)
    return marqueur


def tcp_open(host, port, timeout=1.0):
    """Vrai quand une connexion TCP à `host:port` aboutit."""
    try:
        with socket.create_connection((host, port), timeout=timeout):
            return True
    except OSError:
        return False


def start_proxies(
    p,
    lan_ip,
    ports=None,
    popen=subprocess.Popen,
    *,
    python=sys.executable,
    run=subprocess.run,
    proc=Path("/proc"),
    health=None,
    is_free=None,
    kill=os.killpg,
    sleep=time.sleep,
    wait=10.0,
):
    """Démarre les mandataires http et https du banc sur `lan_ip`, ou
    adopte ceux qui tournent ; rend {nom du pidfile: pid}.

    Avant tout lancement : BenchError « no LAN address » quand `lan_ip`
    est None, la boucle locale ou 0.0.0.0, et BenchError quand le
    certificat serveur manque. Puis, schéma par schéma, comme start_odoo :
    adopte un mandataire du banc dont `health(scheme)` répond (par défaut,
    son port s'ouvre sur `lan_ip`) ; arrête un mandataire du banc qui ne
    répond pas, celui d'une ancienne adresse LAN compris ; refuse un port
    occupé en nommant son propriétaire et le prochain port libre ; lance,
    et attend jusqu'à `wait` secondes qu'il réponde. Un échec arrête les
    mandataires que cet appel a lancés, et BenchError porte la fin de la
    sortie du mandataire en cause."""
    ports = ports or mb.PORTS
    if lan_ip is None:
        raise mb.BenchError("no LAN address")
    try:
        commandes = {s: mb.proxy_argv(p, s, lan_ip, ports, python) for s in mb.SCHEMES}
    except ValueError as e:
        raise mb.BenchError(str(e)) from e
    crt, key = mb.server_cert(p)
    if not (crt.is_file() and key.is_file()):
        raise mb.BenchError(
            f"no bench certificate in {p.tls_server}: issue it before https"
        )
    if health is None:

        def health(scheme):
            return tcp_open(lan_ip, ports[scheme])

    if is_free is None:

        def is_free(numero):
            return port_free(numero, lan_ip)

    pids = {}
    lances = []
    try:
        for scheme in mb.SCHEMES:
            nom = PROXIES[scheme]
            marqueur = proxy_marker(p, scheme, ports)

            def repond(scheme=scheme):
                return health(scheme)

            pid = adopt(nom, p, marqueur, repond, proc=proc)
            if pid is None:
                stop(nom, p, marqueur, kill=kill, proc=proc, sleep=sleep)
                port = ports[scheme]
                if not is_free(port):
                    proprietaire = port_owner(port, run=run) or "unknown process"
                    suivant = next_free_port(port + 1, is_free)
                    raise mb.BenchError(
                        f"port {port} is busy ({proprietaire}); next free port:"
                        f" {suivant}"
                    )
                pid = spawn(nom, commandes[scheme], p, popen=popen)
                lances.append(scheme)
                cause = _await_ready(
                    pid, marqueur, repond, proc=proc, sleep=sleep, wait=wait
                )
                if cause is not None:
                    raise mb.BenchError(
                        f"{nom} {cause}:\n{_tail(p.log / f'{nom}.out')}"
                    )
            pids[nom] = pid
    except BaseException:
        for scheme in lances:
            stop(
                PROXIES[scheme],
                p,
                proxy_marker(p, scheme, ports),
                kill=kill,
                proc=proc,
                sleep=sleep,
            )
        raise
    return pids


def stop_proxies(p, ports=None, **kw):
    """Arrête les deux mandataires du banc (voir stop), reconnus par
    proxy_marker avec `ports`, ceux qui les ont lancés ; les arguments
    nommés vont à stop."""
    ports = ports or mb.PORTS
    for scheme in mb.SCHEMES:
        stop(PROXIES[scheme], p, proxy_marker(p, scheme, ports), **kw)


# ─── ntfy ─────────────────────────────────────────────────────────────────

#: L'entrée du menu TODO qui installe ntfy, nommée quand son binaire manque.
#: Ses deux derniers libellés sont les textes anglais des clés i18n
#: « Deploy - Call infrastructure » et « Call infra - Install on a host
#: (coturn, ntfy) » ; lancée sur cette machine, elle pose le binaire.
NTFY_DEPLOY_ENTRY = (
    "TODO › Deploy › Call infrastructure › Install on a host (coturn, ntfy),"
    " on this machine"
)

#: L'utilisateur ntfy du téléphone du banc et le libellé de son jeton.
NTFY_PHONE_USER = ntfy_mobile.phone_user("bench")
NTFY_TOKEN_LABEL = "erplibre-mobile-bench"


def ntfy_binary(which=shutil.which):
    """Le chemin du binaire `ntfy` trouvé dans le PATH, ou None."""
    return which("ntfy")


def _ntfy_requis(which):
    binaire = ntfy_binary(which=which)
    if not binaire:
        raise mb.BenchError(
            f"the ntfy binary is not in PATH; install it with {NTFY_DEPLOY_ENTRY}"
        )
    return binaire


def ntfy_argv(p, binary):
    """La commande du ntfy du banc : `binary serve --config <server.yml>`."""
    return [str(binary), "serve", "--config", str(p.ntfy_yml)]


def ntfy_marker(p):
    """Les arguments qui désignent le ntfy du banc : `serve` et sa
    configuration, tous deux présents dans la cmdline."""
    return ("serve", str(p.ntfy_yml))


def health_ntfy(url, timeout=2.0, opener=_direct_open):
    """Vrai quand `url` répond `{"healthy": true}` à /v1/health."""
    requete = urllib.request.Request(url.rstrip("/") + "/v1/health")
    try:
        with opener(requete, timeout=timeout) as reponse:
            corps = json.load(reponse)
    except (OSError, http.client.HTTPException, ValueError):
        return False
    return isinstance(corps, dict) and corps.get("healthy") is True


def _ntfy_dirs(p):
    """Crée le dossier de configuration de ntfy en 0700 sous `p.private`,
    et son dossier de cache sous `p.cache`."""
    mb.ensure_private(p)
    p.ntfy_dir.mkdir(exist_ok=True)
    os.chmod(p.ntfy_dir, 0o700)
    p.ntfy_cache.mkdir(parents=True, exist_ok=True)


def _auth_0600(p):
    """Remet le fichier d'accès de ntfy en 0600 quand il existe : ntfy le
    crée selon le umask du processus."""
    with contextlib.suppress(FileNotFoundError):
        os.chmod(p.ntfy_auth, 0o600)


def start_ntfy(
    p,
    lan_ip,
    ports=None,
    popen=subprocess.Popen,
    *,
    which=shutil.which,
    run=subprocess.run,
    proc=Path("/proc"),
    health=None,
    is_free=None,
    kill=os.killpg,
    sleep=time.sleep,
    wait=15.0,
):
    """Démarre le ntfy du banc sur `lan_ip`, ou adopte celui qui tourne ;
    rend son pid.

    Avant tout lancement et toute écriture : BenchError « no LAN address »
    quand `lan_ip` est None, la boucle locale ou 0.0.0.0 ; BenchError qui
    nomme l'entrée d'installation de TODO quand le binaire manque, sans
    rien installer ; BenchError quand le certificat serveur manque. Puis,
    comme start_odoo : adopte un ntfy du banc dont `health()` répond (par
    défaut, /v1/health en http et le port https ouvert) ; arrête un ntfy
    du banc muet ; refuse un port occupé en nommant son propriétaire et le
    prochain port libre ; écrit `server.yml` en 0600 ; lance ntfy hors des
    variables NTFY_*, qui passeraient avant la configuration, et attend
    jusqu'à `wait` secondes qu'il réponde. Un ntfy sorti ou muet est
    arrêté, et BenchError porte la fin de sa sortie."""
    ports = ports or mb.PORTS
    if lan_ip is None:
        raise mb.BenchError("no LAN address")
    try:
        texte = mb.render_ntfy_yml(p, lan_ip, ports)
    except ValueError as e:
        raise mb.BenchError(str(e)) from e
    binaire = _ntfy_requis(which)
    crt, key = mb.server_cert(p)
    if not (crt.is_file() and key.is_file()):
        raise mb.BenchError(
            f"no bench certificate in {p.tls_server}: issue it before ntfy"
        )
    u = mb.urls(lan_ip, ports)
    if health is None:

        def health():
            return health_ntfy(u["ntfy_http"]) and tcp_open(lan_ip, ports["ntfy_https"])

    if is_free is None:

        def is_free(numero):
            return port_free(numero, lan_ip)

    marqueur = ntfy_marker(p)
    pid = adopt("ntfy", p, marqueur, health, proc=proc)
    if pid is not None:
        return pid
    stop("ntfy", p, marqueur, kill=kill, proc=proc, sleep=sleep)
    for cle in ("ntfy_http", "ntfy_https"):
        port = ports[cle]
        if not is_free(port):
            proprietaire = port_owner(port, run=run) or "unknown process"
            suivant = next_free_port(port + 1, is_free)
            raise mb.BenchError(
                f"port {port} is busy ({proprietaire}); next free port: {suivant}"
            )
    _ntfy_dirs(p)
    _write_atomic(p.ntfy_yml, texte, 0o600)
    pid = spawn(
        "ntfy",
        ntfy_argv(p, binaire),
        p,
        popen=popen,
        env=ntfy_mobile.ntfy_free_env(),
    )
    cause = _await_ready(pid, marqueur, health, proc=proc, sleep=sleep, wait=wait)
    if cause is None:
        _auth_0600(p)
        return pid
    stop("ntfy", p, marqueur, kill=kill, proc=proc, sleep=sleep)
    raise mb.BenchError(f"ntfy {cause}:\n{_tail(p.log / 'ntfy.out')}")


def stop_ntfy(p, **kw):
    """Arrête le ntfy du banc (voir stop) ; les arguments nommés vont à
    stop."""
    stop("ntfy", p, ntfy_marker(p), **kw)


def ensure_access(p, secrets, run=subprocess.run, *, which=shutil.which):
    """{BENCH_NTFY_TOKEN, BENCH_NTFY_PREFIX} de l'accès ntfy du téléphone.

    Quand `secrets` (les valeurs de `bench.env`) porte déjà un jeton et
    son préfixe, ils sont rendus tels quels, sans commande. Sinon, sous l'utilisateur courant et
    sans sudo, un `sh -c` lance le script de ntfy_mobile.access_script sur
    la configuration du banc : écriture anonyme seule sur `up*`, lecture
    seule du téléphone sur `<prefix>*`, avec un préfixe neuf et un jeton
    sans expiration. Le script retire d'abord l'utilisateur du téléphone
    resté dans le fichier d'accès sans jeton connu, que `ntfy user add`
    refuserait, et son ancien jeton avec lui. Le jeton et le préfixe vont
    dans `bench.env` (0600), après l'exécution seulement.

    BenchError, sans rien écrire : binaire ou `server.yml` absent (voir
    start_ntfy), script en échec ou sortie sans jeton, avec cette sortie."""
    if secrets.get("BENCH_NTFY_TOKEN") and secrets.get("BENCH_NTFY_PREFIX"):
        return {
            "BENCH_NTFY_TOKEN": secrets["BENCH_NTFY_TOKEN"],
            "BENCH_NTFY_PREFIX": secrets["BENCH_NTFY_PREFIX"],
        }
    if not p.ntfy_yml.is_file():
        raise mb.BenchError(f"{p.ntfy_yml} is missing; start ntfy first")
    cli = shlex.quote(_ntfy_requis(which))
    config = str(p.ntfy_yml)
    prefixe = ntfy_mobile.random_prefix()
    orphelin = (
        f"{cli} user --config {shlex.quote(config)} del"
        f" {shlex.quote(NTFY_PHONE_USER)} >/dev/null 2>&1 || true\n"
    )
    script = orphelin + ntfy_mobile.access_script(
        config, NTFY_PHONE_USER, prefixe, label=NTFY_TOKEN_LABEL, cli=cli
    )
    resultat = run(
        ["sh", "-c", script],
        capture_output=True,
        text=True,
        check=False,
        env=ntfy_mobile.ntfy_free_env(),
    )
    sortie = _sortie(resultat)
    jeton = ntfy_mobile.parse_token(sortie)
    if resultat.returncode != 0 or not jeton:
        raise mb.BenchError(
            f"ntfy access for {NTFY_PHONE_USER} failed"
            f" (exit {resultat.returncode}):\n{_queue(sortie)}"
        )
    _auth_0600(p)
    acces = {"BENCH_NTFY_TOKEN": jeton, "BENCH_NTFY_PREFIX": prefixe}
    mb.write_env(p, p.env, acces)
    return acces


def write_ca_bundle(p, certifi_path):
    """Écrit `p.ca_bundle` : le paquet d'autorités de certifi, puis
    l'autorité du banc ; rend son chemin.

    start_odoo le passe à Odoo par REQUESTS_CA_BUNDLE, qui REMPLACE le
    paquet de requests : les autorités publiques y restent, et un point de
    terminaison sur l'URL https de ntfy se vérifie aussi. L'écriture est
    atomique. BenchError, sans rien écrire, quand l'un des deux fichiers
    se lit mal."""
    ca = Path(local_cert.paths(str(p.tls_ca))["ca_crt"])
    try:
        public = Path(certifi_path).read_text(encoding="utf-8")
        banc = ca.read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError) as e:
        raise mb.BenchError(f"CA bundle not written: {e}") from e
    if public and not public.endswith("\n"):
        public += "\n"
    p.cache.mkdir(parents=True, exist_ok=True)
    _write_atomic(p.ca_bundle, public + banc, 0o644)
    return p.ca_bundle


# ─── STUN ─────────────────────────────────────────────────────────────────

#: Le module que lance start_stun ; son nom dans la cmdline désigne le STUN
#: du banc.
STUN_MODULE = "script.todo.mobile_bench_stun"


def stun_marker(p):
    """L'argument qui désigne le STUN du banc : le nom de son module. Le
    pidfile, sous `p.run`, le rattache déjà à ce checkout ; l'adresse
    d'écoute n'en fait pas partie, et un STUN resté sur une ancienne
    adresse LAN est encore reconnu, donc arrêtable."""
    return STUN_MODULE


def stun_argv(lan_ip, ports, python):
    """La commande du STUN du banc : le module lancé par `python -m`
    depuis la racine du checkout, sur `lan_ip` et `ports["stun"]`.
    ValueError pour une adresse que lan_listen_ip refuse."""
    ip = mb.lan_listen_ip(lan_ip)
    return [str(python), "-m", STUN_MODULE, "--host", ip, "--port", str(ports["stun"])]


def start_stun(
    p,
    lan_ip,
    ports=None,
    popen=subprocess.Popen,
    run=subprocess.run,
    *,
    python=sys.executable,
    proc=Path("/proc"),
    health=None,
    is_free=None,
    kill=os.killpg,
    sleep=time.sleep,
    wait=10.0,
):
    """Démarre le STUN du banc sur `lan_ip`, ou adopte celui qui tourne ;
    rend son pid.

    Avant tout lancement : BenchError « no LAN address » quand `lan_ip`
    est None, la boucle locale ou 0.0.0.0. Puis, comme start_ntfy :
    adopte un STUN du banc dont `health()` répond (par défaut, la sonde
    Binding sur `lan_ip`) ; arrête un STUN du banc muet, celui d'une
    ancienne adresse LAN compris ; refuse un port UDP occupé en nommant
    son propriétaire et le prochain port libre ; lance, et attend jusqu'à
    `wait` secondes qu'il réponde. Un STUN sorti ou muet est arrêté, et
    BenchError porte la fin de sa sortie."""
    ports = ports or mb.PORTS
    try:
        argv = stun_argv(lan_ip, ports, python)
    except ValueError as e:
        raise mb.BenchError(str(e)) from e
    port = ports["stun"]
    if health is None:

        def health():
            return stun.probe(lan_ip, port)

    if is_free is None:

        def is_free(numero):
            return port_free(numero, lan_ip, udp=True)

    marqueur = stun_marker(p)
    pid = adopt("stun", p, marqueur, health, proc=proc)
    if pid is not None:
        return pid
    stop("stun", p, marqueur, kill=kill, proc=proc, sleep=sleep)
    if not is_free(port):
        proprietaire = port_owner(port, run=run, udp=True) or "unknown process"
        suivant = next_free_port(port + 1, is_free)
        raise mb.BenchError(
            f"UDP port {port} is busy ({proprietaire}); next free port: {suivant}"
        )
    pid = spawn("stun", argv, p, popen=popen)
    cause = _await_ready(pid, marqueur, health, proc=proc, sleep=sleep, wait=wait)
    if cause is None:
        return pid
    stop("stun", p, marqueur, kill=kill, proc=proc, sleep=sleep)
    raise mb.BenchError(f"STUN {cause}:\n{_tail(p.log / 'stun.out')}")


def stop_stun(p, **kw):
    """Arrête le STUN du banc (voir stop) ; les arguments nommés vont à
    stop."""
    stop("stun", p, stun_marker(p), **kw)


# ─── Pair web d'appel ─────────────────────────────────────────────────────

#: Le module que lance start_callpeer ; son nom dans la cmdline désigne le
#: pair web du banc.
CALLPEER_MODULE = "script.todo.mobile_bench_callpeer"

#: Les variables de `bench.env` que le pair web reçoit par son
#: environnement : les mots de passe des utilisateurs et son jeton.
CALLPEER_SECRETS = (*mb.USER_PASSWORDS.values(), "BENCH_CALLPEER_TOKEN")


def callpeer_marker(p):
    """L'argument qui désigne le pair web du banc : le nom de son module
    (voir stun_marker)."""
    return CALLPEER_MODULE


def callpeer_port_file(p):
    """Le fichier où le pair web écrit le port de son serveur de contrôle."""
    return p.cache / "callpeer" / "port"


def callpeer_url(p):
    """`http://127.0.0.1:<port>` du serveur de contrôle du pair web, lu
    dans callpeer_port_file, ou None : fichier absent, ou port illisible
    ou hors de 1–65535."""
    try:
        port = int(callpeer_port_file(p).read_text(encoding="utf-8").strip())
    except (OSError, ValueError):
        return None
    return f"http://127.0.0.1:{port}" if 0 < port < 65536 else None


def health_callpeer(url, timeout=2.0, opener=_direct_open):
    """Vrai quand `url` répond `{"ok": true}` à /health."""
    requete = urllib.request.Request(url.rstrip("/") + "/health")
    try:
        with opener(requete, timeout=timeout) as reponse:
            corps = json.load(reponse)
    except (OSError, http.client.HTTPException, ValueError):
        return False
    return isinstance(corps, dict) and corps.get("ok") is True


def callpeer_argv(p, ports, python):
    """La commande du pair web : le module lancé par `python -m` depuis la
    racine du checkout, sur l'Odoo du banc par la boucle locale. Une page
    servie depuis 127.0.0.1 est un contexte sûr : le micro s'y ouvre sans
    certificat."""
    return [
        str(python),
        "-m",
        CALLPEER_MODULE,
        "--base",
        f"http://127.0.0.1:{ports['odoo']}",
        "--db",
        mb.DB,
        "--port-file",
        str(callpeer_port_file(p)),
    ]


def start_callpeer(
    p,
    secrets,
    popen=subprocess.Popen,
    *,
    ports=None,
    python=sys.executable,
    which=shutil.which,
    proc=Path("/proc"),
    health=None,
    kill=os.killpg,
    sleep=time.sleep,
    wait=15.0,
):
    """Démarre le pair web du banc, ou adopte celui qui tourne ; rend son
    pid.

    Avant tout lancement : BenchError quand `secrets` (les valeurs de
    `bench.env`) n'a pas BENCH_CALLPEER_TOKEN, ou que `chromium` n'est pas
    dans le PATH. Puis : adopte un pair du banc dont `health()` répond
    (par défaut, /health à l'adresse de callpeer_url) ; arrête un pair du
    banc muet ; lance le module avec les mots de passe et le jeton dans
    son environnement, jamais dans ses arguments, et attend jusqu'à `wait`
    secondes qu'il réponde. Un pair sorti ou muet est arrêté, et
    BenchError porte la fin de sa sortie."""
    ports = ports or mb.PORTS
    if not secrets.get("BENCH_CALLPEER_TOKEN"):
        raise mb.BenchError("bench.env has no BENCH_CALLPEER_TOKEN yet: c creates it")
    if not which("chromium"):
        raise mb.BenchError("chromium is not in PATH: the web peer needs it")
    if health is None:

        def health():
            url = callpeer_url(p)
            return url is not None and health_callpeer(url)

    marqueur = callpeer_marker(p)
    pid = adopt("callpeer", p, marqueur, health, proc=proc)
    if pid is not None:
        return pid
    stop("callpeer", p, marqueur, kill=kill, proc=proc, sleep=sleep)
    _unlink(callpeer_port_file(p))
    env = dict(os.environ)
    env.update({nom: secrets[nom] for nom in CALLPEER_SECRETS if secrets.get(nom)})
    pid = spawn("callpeer", callpeer_argv(p, ports, python), p, popen=popen, env=env)
    cause = _await_ready(pid, marqueur, health, proc=proc, sleep=sleep, wait=wait)
    if cause is None:
        return pid
    stop("callpeer", p, marqueur, kill=kill, proc=proc, sleep=sleep)
    raise mb.BenchError(f"web peer {cause}:\n{_tail(p.log / 'callpeer.out')}")


def stop_callpeer(p, **kw):
    """Arrête le pair web du banc (voir stop) et retire son fichier de
    port ; les arguments nommés vont à stop."""
    stop("callpeer", p, callpeer_marker(p), **kw)
    _unlink(callpeer_port_file(p))
