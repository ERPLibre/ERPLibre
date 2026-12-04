#!/usr/bin/env python3
# © 2021-2026 TechnoLibre (http://www.technolibre.ca)
# License AGPL-3.0 or later (http://www.gnu.org/licenses/agpl)

import argparse
import configparser
import fcntl
import getpass
import grp
import json
import logging
import mmap
import os
import posixpath
import pwd
import re
import shlex
import shutil
import struct
import subprocess
import sys
import tempfile
import uuid
import zipfile
from subprocess import check_output

sys.path.append(os.path.normpath(os.path.join(os.path.dirname(__file__), "..", "..")))

from script.database import pg_connexion  # noqa: E402
from script.database.migration_cluster import version_du_dump  # noqa: E402
from script.execute.execute import redact_secrets

try:
    from script.todo.todo_i18n import t
except Exception:  # pragma: no cover - repli si i18n indisponible

    def t(key: str) -> str:
        return key


try:
    from script.todo import auto_ask
except Exception:  # pragma: no cover - repli si le pilote est absent
    auto_ask = None

_logger = logging.getLogger(__name__)


def get_config():
    """Parse command line arguments, extracting the config file name,
    returning the union of config file and command line arguments

    :return: dict of config file settings and command line arguments
    """
    parser = argparse.ArgumentParser(
        formatter_class=argparse.RawDescriptionHelpFormatter,
        description="""\
DESCRIPTION
    Restore a backup into DATABASE. DATABASE is DROPPED first when it
    exists, without any question: list the databases with
    ./odoo_bin.sh db list before choosing the name.
    An image of image_db/ is restored once into a _cache_<image> database,
    not neutralized, then cloned: the next restore of that image is faster.
    The cache is found by its name only, and a path never gets one.

SUGGESTION
    ./script/database/db_restore.py -d test
    ./script/database/db_restore.py -d client_neutralize \\
        --image /path/backup.zip --neutralize --ignore_cache
""",
        epilog="""\
""",
    )
    # parser.add_argument('-d', '--dir', dest="dir", default="./",
    #                     help="Path of repo to change remote, including submodule.")
    parser.add_argument("-d", "--database", help="Database to manipulate.")
    parser.add_argument(
        "--image",
        help=(
            "Backup to restore. A name is looked up in image_db/, '.zip'"
            " optional: odoo18.0_base reads image_db/odoo18.0_base.zip. A"
            " value containing '/' is a path, used as is and never cached."
            " Default: odoo<V>_base, V read from .odoo-version."
        ),
    )
    parser.add_argument(
        "--clean_cache",
        action="store_true",
        help="Delete all database cache to clone, begin by _cache_.",
    )
    parser.add_argument(
        "--ignore_cache",
        action="store_true",
        help=(
            "Restore straight into DATABASE: neither use nor create the"
            " _cache_ copy of the image."
        ),
    )
    parser.add_argument(
        "--only_drop",
        action="store_true",
        help="Only drop DATABASE if it exists, restore nothing.",
    )
    parser.add_argument(
        "--neutralize",
        action="store_true",
        help=(
            "Neutralize the restored database with Odoo's own neutralization"
            " (scheduled actions, outgoing mail servers, payment providers"
            " and the like are disabled). Odoo 16 and later only. The"
            " _cache_ copy itself is never neutralized."
        ),
    )
    parser.add_argument(
        "--filestore_json",
        help=(
            "Write the filestore check of the restore to this JSON file:"
            " counts before, the tidy question and its answer, counts after."
            " Only a real restore writes it: cloning a ready cache checks"
            " nothing and leaves the file absent."
        ),
    )
    args = parser.parse_args()
    return args


def get_master_password():
    try:
        # _logger.info("You have 5 seconds to add master password...")
        pa = getpass.getpass(prompt="\nEnter master password... ")
        return pa
    except getpass.GetPassWarning:
        _logger.error("Password echoed, danger!")


# Assez pour une faute de frappe répétée, pas assez pour qu'une boucle
# oubliée tourne toute la nuit devant une invite que personne ne lit.
MAX_ESSAIS_MOT_DE_PASSE = 10


def password_refused(sortie):
    """Odoo a-t-il refusé le mot de passe maître, ou autre chose ?

    La distinction porte tout. Reposer la question sur n'importe quel
    échec cacherait la vraie panne derrière dix invites, et l'on
    chercherait un mot de passe alors que la base est cassée.

    Odoo lève `AccessDenied` — la classe apparaît dans la trace, et son
    message traduit peut varier. On reconnaît donc la CLASSE.
    """
    return "AccessDenied" in (sortie or "")


def probe_name():
    """Un nom de base qui ne peut appartenir à personne.

    La sonde DEMANDE une suppression : si le nom désignait une vraie
    base et que le mot de passe était bon, on la perdrait. Un uuid4 rend
    la collision impossible en pratique, et le préfixe dit d'où il vient
    à qui le verrait passer dans un journal.
    """
    return f"el_probe_{uuid.uuid4().hex}"


def commande_db(arg_base, *mots):
    """L'argv de `arg_base` suivi de `mots`, chacun un seul argument.

    `arg_base` est une commande fixe (« ./odoo_bin.sh db ») ; les mots,
    un nom de base ou le chemin d'une sauvegarde, gardent leurs espaces."""
    return arg_base.split() + [str(mot) for mot in mots]


def probe_master_password(arg_base, mot):
    """(accepté, sortie) — éprouver le mot de passe pour de vrai.

    `list` ne lit JAMAIS le mot de passe : `odoo_bin.sh db list` sort
    en 0 avec un mot de passe faux. Une sonde par `list` accepterait
    donc n'importe quel mot, et le refus n'arriverait qu'au `load`,
    une fois la base déjà supprimée.

    Seule l'action `drop` consulte le mot de passe, et elle le fait
    AVANT de regarder la base : `check_super` d'abord, l'existence
    ensuite. Avec `--if-exists`, sur un nom qui n'existe pas, elle ne
    touche donc rien et répond quand même : mauvais mot de passe → code 1
    et `AccessDenied` dans la sortie ; bon mot de passe → code 0, sans
    rien supprimer.

    Le secret passe par l'environnement, jamais par argv :
    /proc/<pid>/cmdline est lisible par tout utilisateur de la machine.
    """
    env = os.environ.copy()
    env["MASTER_PWD"] = mot
    done = subprocess.run(
        commande_db(arg_base, "drop", "--if-exists", probe_name()),
        capture_output=True,
        text=True,
        env=env,
    )
    return done.returncode == 0, (done.stdout or "") + (done.stderr or "")


def ask_master_password(arg_base, essais=MAX_ESSAIS_MOT_DE_PASSE):
    """Le mot de passe maître, redemandé tant qu'Odoo le refuse.

    None si l'on renonce — invite vide, essais épuisés, ou panne qui
    n'a rien à voir avec le mot de passe.

    Sans cette boucle, une faute de frappe arrête la migration net, sur
    une trace `CalledProcessError` que rien n'attrape, parfois après une
    heure de paliers.
    """
    for tour in range(1, essais + 1):
        mot = get_master_password()
        if not mot:
            return None
        accepte, sortie = probe_master_password(arg_base, mot)
        if accepte:
            return mot
        if not password_refused(sortie):
            # Autre chose est cassé : le dire, et ne pas noyer la panne
            # sous dix invites de mot de passe.
            _logger.error(redact_secrets(sortie.strip()[-1500:]))
            return None
        restants = essais - tour
        if restants:
            _logger.warning(f"Master password refused, {restants} attempt(s) left.")
    _logger.error("Master password refused too many times.")
    return None


def get_list_db_cache(arg_base):
    out = check_output(commande_db(arg_base, "list")).decode()
    lst_db = out.strip().split("\n")
    lst_db_cache = [a for a in lst_db if a.startswith("_cache_")]
    return lst_db, lst_db_cache


# La configuration d'Odoo et la connexion qui en découle vivent dans
# pg_connexion, que lib_analyse partage ; ces noms restent ceux du module.
chemin_config = pg_connexion.chemin_config

# Délais de « interroger », en secondes : la connexion, puis la requête.
# Le sous-processus a les deux, plus une marge, avant d'être abandonné.
PSQL_DELAI_CONNEXION = pg_connexion.DELAI_CONNEXION
PSQL_DELAI = pg_connexion.DELAI_REQUETE


def environnement_pg(database):
    """L'environnement qui connecte « psql » à `database` comme Odoo, en
    lecture seule et borné dans le temps : voir pg_connexion.environnement.
    """
    return pg_connexion.environnement(base=database)


def interroger(database, sql, **variables):
    """La réponse de « psql » à `sql` sur `database`, ou None sans réponse.

    `sql` passe par l'entrée standard : « psql » n'interpole ses variables
    (« :'nom' ») que là, jamais dans un « -c ». Une valeur venue d'un nom
    de base passe ainsi en variable, citée par « psql », et jamais collée
    dans la requête. « -w » interdit toute invite de mot de passe : sans
    terminal, une invite bloquerait le script ; « -X » écarte le
    « ~/.psqlrc » de qui lance, dont la sortie fausserait la réponse.
    """
    commande = ["psql", "-XtAqw", "-v", "ON_ERROR_STOP=1"]
    for nom, valeur in variables.items():
        commande += ["-v", f"{nom}={valeur}"]
    try:
        out = check_output(
            commande,
            input=sql.encode(),
            env=environnement_pg(database),
            stderr=subprocess.DEVNULL,
            timeout=PSQL_DELAI_CONNEXION + PSQL_DELAI + 10,
        )
    except Exception as erreur:  # noqa: BLE001
        _logger.error(f"{database} : « psql » ne répond pas ({erreur})")
        return None
    return out.decode().strip()


def est_chargee(database):
    """Une base porte-t-elle vraiment ses tables ? True, False, ou None.

    LE SILENCE QUE CE CONTRÔLE ROMPT. Odoo restaure en lançant « psql »
    avec sa sortie JETÉE (« stdout=DEVNULL, stderr=STDOUT »), et « psql »
    rend ZÉRO même quand chaque instruction a échoué — sans
    « ON_ERROR_STOP », une erreur SQL n'est pas un code de retour. Une
    restauration peut donc s'annoncer réussie et laisser une base VIDE.

    Le coût de ce silence n'est pas la base vide, c'est ce qui vient
    après : le clone recopie le vide sans rien dire, puis la première
    commande qui ouvre la copie échoue sur « Database not initialized » —
    un message qui accuse la copie, à trois étapes de la cause.

    Odoo crée d'ailleurs la base AVANT d'extraire : une extraction qui
    échoue, ou qu'on interrompt, laisse elle aussi une base vide derrière
    elle. Le même contrôle sert donc deux fois — après une restauration,
    et avant de cloner un cache qu'un passage précédent a pu laisser vide.

    Le contrôle est délibérément grossier — l'existence d'une table du
    noyau d'Odoo. Compter les modules ou comparer des chiffres demanderait
    de savoir à quoi ressemble CETTE base ; « elle a des tables » suffit à
    séparer une restauration d'un silence. « to_regclass » la trouve quels
    que soient les droits du rôle connecté, là où « information_schema »
    ne montre que les tables sur lesquelles il a un privilège.

    None quand « psql » ne répond pas : l'état est alors INCONNU, et aucun
    appelant ne le prend pour un vide — on ne supprime pas une base sur
    une question restée sans réponse.
    """
    reponse = interroger(
        database, "select to_regclass('public.ir_module_module') is not null"
    )
    if reponse is None:
        return None
    return reponse == "t"


def base_existe(database):
    """La base existe-t-elle dans PostgreSQL ? True, False, ou None.

    Lu dans « pg_database », que tout rôle peut lire, et non dans la liste
    d'Odoo : celle-ci ne montre que les bases du rôle d'Odoo, et sa
    commande « drop » peut sortir en zéro sans rien faire sur un nom
    qu'elle ne liste pas. Seul ce contrôle dit si une base a vraiment disparu.

    None quand « psql » ne répond pas.
    """
    reponse = interroger(
        "postgres",
        "select count(*) from pg_database where datname = :'nom'",
        nom=database,
    )
    if reponse is None:
        return None
    return reponse == "1"


def version_serveur():
    """La version majeure du serveur PostgreSQL d'Odoo, ou None.

    « server_version_num » vaut 160004 pour une 16.4 : depuis la 10, la
    majeure en est le quotient par 10000. None quand « psql » ne répond pas
    ou rend autre chose qu'un nombre.
    """
    reponse = interroger("postgres", "show server_version_num")
    try:
        return int(reponse) // 10000
    except (TypeError, ValueError):
        return None


def refus_version_pg(image):
    """None quand le serveur peut charger le dump de `image` ; sinon le
    refus, avec la commande qui le lève.

    Un serveur PostgreSQL ne charge pas le dump d'une majeure plus récente :
    le dump porte la syntaxe de sa version, et « psql », lancé par Odoo
    sans « ON_ERROR_STOP », saute chaque instruction refusée puis rend
    zéro. La restauration s'annonce réussie, une partie des tables en
    moins. Le contrôle se fait donc AVANT de toucher à la base cible ou au
    cache : un refus ici ne laisse rien à nettoyer.

    La version du dump est lue dans l'en-tête de « dump.sql », sans rien
    extraire (« version_du_dump »). Ne refusent rien : une archive absente
    ou illisible, que la restauration signale avec son propre message ; un
    dump sans en-tête, ou un serveur muet, qui laissent la compatibilité
    inconnue — le journal le dit.
    """
    chemin = chemin_image(image)
    if not os.access(chemin, os.R_OK):
        return None
    dump = version_du_dump(chemin)
    if dump is None:
        _logger.info(
            f"## {chemin} : aucune version PostgreSQL en tête de dump.sql,"
            " compatibilité avec le serveur non vérifiée ##"
        )
        return None
    serveur = version_serveur()
    if serveur is None:
        _logger.warning(
            f"## {chemin} vient de PostgreSQL {dump} ; version du serveur"
            " inconnue, compatibilité non vérifiée ##"
        )
        return None
    if dump <= serveur:
        return None
    return (
        f"❌ {chemin} vient de PostgreSQL {dump}, le serveur est en"
        f" PostgreSQL {serveur} : il ne charge pas le dump d'une version plus"
        " récente, et « psql » en sauterait des tables sans échouer.\n"
        f"   Installez PostgreSQL {dump} : make install_os PG_VERSION={dump}\n"
        "   puis, pour les bases existantes : TODO › Exécution › Database ›"
        " « Mettre à niveau le serveur PostgreSQL »."
    )


# Une définition de table de « pg_dump » en texte, UNLOGGED comprise, dans
# le schéma « public ». Le nom est nu, ou entre guillemets quand il en a
# besoin, un guillemet interne doublé.
CREATE_TABLE = re.compile(
    r'CREATE (?:UNLOGGED )?TABLE public\.("(?:[^"]|"")+"|[^\s("]+)'
)

# Le début de la section des données d'un dump : « COPY », ou « INSERT »
# pour un dump fait avec « --inserts ».
DEBUT_DONNEES = (b"COPY ", b"INSERT INTO ")


def tables_du_dump(chemin_zip):
    """Les tables que le dump.sql de `chemin_zip` crée dans « public ».

    « pg_dump » écrit toutes les définitions (section pre-data) avant la
    première donnée : la lecture s'arrête au premier « COPY » ou
    « INSERT », sans décompresser les données, qui font l'essentiel d'un
    dump. Rien n'est écrit sur disque.

    Un ensemble vide quand l'archive, ou son dump.sql, est illisible.
    """
    tables = set()
    try:
        with zipfile.ZipFile(chemin_zip) as archive:
            with archive.open("dump.sql") as dump:
                for brute in dump:
                    if brute.startswith(DEBUT_DONNEES):
                        break
                    trouve = CREATE_TABLE.match(
                        brute.decode("utf-8", "replace")
                    )
                    if not trouve:
                        continue
                    nom = trouve.group(1)
                    if nom.startswith('"'):
                        nom = nom[1:-1].replace('""', '"')
                    tables.add(nom)
    except (OSError, KeyError, zipfile.BadZipFile):
        return set()
    return tables


def tables_presentes(database):
    """Les tables du schéma « public » de `database`, ou None sans réponse.

    Lues dans « pg_class », que tout rôle peut lire, quels que soient ses
    droits sur les tables elles-mêmes.
    """
    reponse = interroger(
        database,
        "select c.relname from pg_class c"
        " join pg_namespace n on n.oid = c.relnamespace"
        " where n.nspname = 'public' and c.relkind in ('r', 'p')",
    )
    if reponse is None:
        return None
    return set(reponse.splitlines())


def tables_manquantes(image, database):
    """Les tables que le dump de `image` crée et que `database` n'a pas,
    triées.

    Ce que « est_chargee » ne voit pas : une base qui porte ses tables,
    mais pas TOUTES. « psql » saute l'instruction qu'il refuse et rend
    zéro ; une table dont la définition est refusée manque alors sans
    qu'aucun code de retour ne le dise.

    Une liste vide quand rien ne manque, et aussi quand le contrôle ne peut
    pas se faire — dump illisible, ou « psql » muet, que le journal dit.
    """
    attendues = tables_du_dump(chemin_image(image))
    if not attendues:
        return []
    presentes = tables_presentes(database)
    if presentes is None:
        _logger.warning(
            f"## {database} : tables non vérifiées, « psql » ne répond pas ##"
        )
        return []
    return sorted(attendues - presentes)


# Le nombre de tables manquantes nommées dans un échec : au-delà, le
# message dit combien d'autres manquent.
TABLES_NOMMEES = 10


def chemin_image(image):
    """Le chemin de l'archive de `image`, construit comme Odoo le construit.

    « cli/db.py » n'ajoute « .zip » que si le nom ne le porte pas déjà :
    « --image x » et « --image x.zip » désignent la même archive. Une
    valeur qui contient « / » est un chemin, gardé tel quel ; un nom nu vit
    dans image_db/. Ce qui lit l'archive ici doit suivre la même règle,
    sinon il cherche une archive qu'Odoo ne lit pas et conclut à une image
    absente qu'Odoo, lui, restaure.
    """
    nom = image if image.endswith(".zip") else f"{image}.zip"
    if "/" in nom:
        return nom
    return os.path.join("image_db", nom)


def _compte(uid):
    try:
        return pwd.getpwuid(uid).pw_name
    except KeyError:
        return str(uid)


def _groupe(gid):
    try:
        return grp.getgrgid(gid).gr_name
    except KeyError:
        return str(gid)


def _proprietaire(chemin):
    """« compte:groupe, mode 0640 » de `chemin`, ou « ? » sans stat."""
    try:
        etat = os.stat(chemin)
    except OSError:
        return "?"
    return (
        f"{_compte(etat.st_uid)}:{_groupe(etat.st_gid)},"
        f" mode {oct(etat.st_mode & 0o7777)[2:].zfill(4)}"
    )


def _a_moi(chemin):
    """Vrai si `chemin` appartient au compte courant : un chmod suffit
    alors, sans sudo."""
    try:
        return os.stat(chemin).st_uid == os.geteuid()
    except OSError:
        return False


def _dossier_bloquant(chemin):
    """Le premier dossier de `chemin` que ce compte ne peut pas traverser,
    de la racine vers la feuille, ou None."""
    courant = os.sep
    for partie in os.path.abspath(chemin).split(os.sep)[1:]:
        if not os.access(courant, os.X_OK):
            return courant
        courant = os.path.join(courant, partie)
    if os.path.isdir(courant) and not os.access(courant, os.X_OK):
        return courant
    return None


def acces_image(image):
    """None quand rien n'empêche de lire l'archive de `image` ; sinon le
    refus de permission, expliqué.

    Un refus ne se présente pas comme tel. Sur un dossier que ce compte ne
    peut pas traverser, « os.path.exists » rend faux et l'archive passe
    pour absente ; sur un fichier lisible par son seul propriétaire, Odoo
    avale l'erreur de lecture dans zipfile.is_zipfile et répond « Not a
    zipped dump file ». Le cas ordinaire est une archive déposée sous un
    compte et restaurée sous celui d'Odoo. Le message nomme donc le compte
    qui lit, le propriétaire et le mode, et la commande qui corrige.

    Une archive vraiment absente n'est pas un refus : None, et la
    restauration la signale avec son propre message, comme avant.
    """
    chemin = chemin_image(image)
    compte = _compte(os.geteuid())
    try:
        os.stat(chemin)
    except FileNotFoundError:
        return None
    except PermissionError:
        bloquant = _dossier_bloquant(os.path.dirname(chemin) or ".")
        if bloquant:
            correctif = (
                f"chmod u+x {bloquant}"
                if _a_moi(bloquant)
                else f"sudo chmod o+x {bloquant}"
            )
            return (
                f"❌ Le dossier {bloquant} refuse le passage au compte"
                f" {compte} ({_proprietaire(bloquant)}) : {chemin} ne peut"
                f" être ni vu ni lu. Par exemple : {correctif}"
            )
        return f"❌ {chemin} est inaccessible au compte {compte}."
    if not os.access(chemin, os.R_OK):
        correctif = (
            f"chmod u+r {chemin}"
            if _a_moi(chemin)
            else f"sudo chown {compte}: {chemin}"
        )
        return (
            f"❌ {chemin} n'est pas lisible par le compte {compte}"
            f" ({_proprietaire(chemin)}). Par exemple : {correctif}"
        )
    return None


def nom_cache(image):
    """Le cache de `image`, ou None quand l'image est un chemin.

    Le même nom pour « x » et « x.zip », qui désignent la même archive.
    Un chemin n'a pas de cache : deux archives de même nom dans deux
    dossiers partageraient le leur, et l'une serait restaurée à la place
    de l'autre sans que rien ne le dise.
    """
    if "/" in image:
        return None
    nom = image[: -len(".zip")] if image.endswith(".zip") else image
    return f"_cache_{nom}"


def verify_filestore(database, image, json_path=None):
    """Contrôler qu'une restauration a bien posé ses fichiers.

    Une seule fois, à la restauration d'origine. Après un clone il n'y a
    rien à vérifier : `copytree` recopie la source telle quelle, défauts
    compris — le contrôle appartient à ce qui a créé le défaut, pas à ce
    qui l'a dupliqué.

    Le contrôle n'interrompt pas : la base est restaurée et utilisable,
    c'est la DISPOSITION des fichiers qui est suspecte. Refuser ici
    casserait des chaînes qui marchent, pour un défaut qui se répare
    d'une commande.

    `json_path` reçoit le contrôle, voir `write_filestore_record` : le
    pilote de la migration le reporte dans sa progression.
    """
    chemin = chemin_image(image)
    if not os.path.isfile(chemin):
        return
    try:
        from script.analyse import check_filestore
    except Exception:  # pragma: no cover - l'outil d'analyse est optionnel
        return
    avant = rapport = check_filestore.verify_restore(database, chemin)
    for ligne in check_filestore.render_verify(rapport):
        print(ligne)
    if rapport.get("nested") and offer_tidy(check_filestore, rapport):
        # Le journal garde l'état APRÈS rangement : sans ce second
        # contrôle, l'avertissement d'avant resterait la dernière ligne
        # lue et annoncerait des fichiers qui sont désormais en place.
        # Un rangement interrompu en a déjà déplacé une partie : il se
        # recontrôle aussi.
        rapport = check_filestore.verify_restore(database, chemin)
        for ligne in check_filestore.render_verify(rapport):
            print(ligne)
    write_filestore_record(json_path, avant, rapport)


# Les comptes d'un contrôle de `check_filestore.verify_restore` gardés
# dans l'enregistrement ; `root`, un chemin absolu, n'y entre pas.
FILESTORE_COUNTS = (
    "expected",
    "placed",
    "nested",
    "nested_in_backup",
    "missing",
)


def filestore_record(database, avant, apres):
    """Le contrôle du filestore d'une restauration, en un dict JSON.

    {database, expected, placed, nested, nested_in_backup, missing, tidy,
    after}. `tidy` est la trace que `offer_tidy` laisse dans `avant`, None
    quand rien n'était niché. `after` porte les comptes du second contrôle,
    None quand aucun rangement n'a eu lieu.
    """
    record = {"database": database}
    record.update({cle: avant.get(cle) or 0 for cle in FILESTORE_COUNTS})
    record["tidy"] = avant.get("tidy")
    record["after"] = (
        None
        if apres is avant
        else {cle: apres.get(cle) or 0 for cle in FILESTORE_COUNTS}
    )
    return record


def write_filestore_record(json_path, avant, apres):
    """Écrire `filestore_record` dans `json_path`, si un chemin est donné.

    Une erreur d'écriture avertit sans faire échouer une restauration
    déjà faite.
    """
    if not json_path:
        return
    record = filestore_record(avant.get("database") or "", avant, apres)
    try:
        dossier = os.path.dirname(json_path)
        if dossier:
            os.makedirs(dossier, exist_ok=True)
        with open(json_path, "w", encoding="utf-8") as fichier:
            json.dump(record, fichier, ensure_ascii=False, indent=2)
    except OSError as erreur:
        print(f"⚠  {t('Cannot write the filestore check:')} {erreur}")


def offer_tidy(check_filestore, rapport, ask=None):
    """Proposer de ranger TOUT DE SUITE, là où le défaut naît.

    C'est le seul endroit qui vaille. Le nichage se produit une fois, à
    la restauration, puis le clone le recopie tel quel : chaque base d'une
    chaîne de clones porte les mêmes fichiers nichés. Ranger ici, c'est
    ranger une fois ; ranger plus tard, c'est autant de fois qu'il y a de
    copies.

    Oui par défaut : le rangement remonte ce qu'Odoo ne lit pas et
    n'efface que des doublons vérifiés identiques octet par octet, donc
    il ne perd rien et rend un filestore juste. La question passe par
    `auto_ask` : en mode auto, le compte à rebours prend ce défaut, la
    TUI du lot voit l'invite en attente, et le journal des réponses en
    garde la trace. Sans terminal et sans mode auto, personne ne peut
    répondre : on ne demande rien et rien ne bouge.

    `ask(question, default)` se remplace pour l'épreuve : il rend la
    réponse, ou (réponse, how) comme `auto_ask.ask_how`. Rend True si le
    rangement a été lancé, même interrompu par une erreur : le filestore
    a pu changer et appelle un second contrôle.

    Ce qui s'est passé reste dans `rapport["tidy"]`, pour le rapport de
    migration : {asked, answer, how, to_move, duplicates, moved, removed,
    error, skipped}. `skipped` vaut « no_terminal » quand personne ne
    peut répondre, « no_answer » quand stdin se ferme sur la question.
    Après une erreur en cours de rangement, `moved` et `removed` comptent
    ce qui était déjà fait ; `error` est la forme courte de `_short_error`.
    """
    trace = rapport["tidy"] = {"asked": False}
    if ask is None:
        if auto_ask is None:
            if not sys.stdin.isatty():
                trace["skipped"] = "no_terminal"
                return False
            ask = _input_or_default
        else:
            if not sys.stdin.isatty() and not auto_ask.enabled():
                trace["skipped"] = "no_terminal"
                return False
            ask = auto_ask.ask_how
    try:
        remonter, doublons = check_filestore.tidy_nested_plan(rapport)
    except OSError as erreur:
        print(f"⚠  {t('Tidying failed, the restore goes on:')} {erreur}")
        trace["error"] = _short_error(erreur)
        return False
    trace["to_move"], trace["duplicates"] = len(remonter), len(doublons)
    if not remonter and not doublons:
        return False
    print(f"   {len(remonter)} {t('file(s) to move up')}")
    print(f"   {len(doublons)} {t('pure duplicate(s) to delete')}")
    try:
        reponse = ask(f"💬 {t('Tidy now?')} (Y/n) : ", "y")
    except EOFError:
        trace["skipped"] = "no_answer"
        return False
    if isinstance(reponse, tuple):
        reponse, how = reponse
    else:
        how = "typed" if reponse else "enter"
    reponse = (reponse or "y").strip().lower()
    trace.update(asked=True, answer=reponse, how=how)
    if reponse not in ("y", "yes", "o", "oui"):
        print(f"ℹ️  {t('Nothing was moved.')}")
        return False
    # Une erreur d'E/S ne doit pas faire échouer une restauration déjà
    # faite (voir `verify_filestore`). Le plan se recalcule à chaque
    # appel : un rangement interrompu se reprend sans rien perdre.
    try:
        deplaces, effaces = check_filestore.tidy_nested(
            rapport, remonter, doublons
        )
    except OSError as erreur:
        print(f"⚠  {t('Tidying failed, the restore goes on:')} {erreur}")
        trace["error"] = _short_error(erreur)
        trace["moved"], trace["removed"] = getattr(erreur, "tidied", (0, 0))
        return True
    trace["moved"], trace["removed"] = deplaces, effaces
    print(
        f"✅ {deplaces} {t('moved up')}, {effaces}"
        f" {t('duplicate(s) removed')}."
    )
    return True


def _short_error(erreur):
    """Une OSError sans chemin absolu, pour le rapport de migration.

    `str(erreur)` porte le chemin complet du fichier, donc le dossier
    personnel et le nom de la base : seuls la cause et le nom du fichier
    restent, « Permission denied (3f2a) ».
    """
    cause = erreur.strerror or type(erreur).__name__
    if erreur.filename:
        return f"{cause} ({os.path.basename(str(erreur.filename))})"
    return cause


def _input_or_default(question, default):
    """`input()` dont la réponse vide vaut le défaut, sans `auto_ask`.

    Rend (réponse, how), comme `auto_ask.ask_how`.
    """
    reponse = input(question).strip()
    return (reponse, "typed") if reponse else (default, "enter")


GIO = 1073741824

# La page d'un tmpfs : chaque fichier y occupe un nombre ENTIER de pages,
# et c'est ce nombre que le quota compte — un fichier d'un octet en coûte
# une page entière, 4 Kio sur x86-64. Un filestore fait de centaines de
# milliers de petites pièces jointes pèse ainsi en tmpfs bien plus que la
# somme de ses tailles.
PAGE = mmap.PAGESIZE

# Ce que coûte en mémoire noyau une entrée d'un tmpfs, fichier ou dossier :
# son inode et sa dentrée, de l'ordre d'un kilooctet. Le quota ne le compte
# pas — un dossier ou un fichier vide n'y pèse rien —, la mémoire vive si.
# Le compter dans le besoin sert la décision mémoire, et donne au quota une
# marge qui grandit avec le nombre de fichiers.
SURCOUT_ENTREE = 1024

# La marge au-dessus du besoin calculé. D'autres processus écrivent dans le
# même temporaire pendant l'extraction, sans qu'on puisse le prévoir : une
# marge proportionnelle seule est trop mince pour une petite image, une
# marge fixe seule trop mince pour une grande. Les deux s'additionnent.
MARGE_PROPORTION = 0.25
MARGE_FIXE = 256 * 1048576

# Au-delà de ce besoin, une extraction quitte un temporaire en mémoire
# même quand elle y tiendrait — voir « raison_d_extraire_ailleurs ».
SEUIL_TMPFS = GIO
FRACTION_MEMOIRE = 4

# Les systèmes de fichiers dont les pages SONT de la mémoire vive.
FS_EN_MEMOIRE = ("tmpfs", "ramfs")


def quota_restant(chemin):
    """Les octets que le quota de l'utilisateur laisse écrire là, ou None.

    « shutil.disk_usage » rend la place du SYSTÈME DE FICHIERS. Un quota
    par utilisateur est plus bas et ne s'y voit pas : une écriture échoue
    alors sur « Disk quota exceeded » là où « df » annonçait des
    gigaoctets libres. C'est le cas exact d'un « /tmp » en tmpfs monté
    avec « usrquota ».

    LE QUOTA SE LIT PAR « quotactl_fd » ET PAR LUI SEUL sur un système de
    fichiers sans périphérique bloc : l'ancien « quotactl » exige un
    « /dev/... » et rend « Block device required » sur un tmpfs. Les
    outils « quota » ne sont pas toujours installés, et leur absence ne
    dit rien sur la présence d'un quota : il peut être posé, actif, et
    invisible à qui ne l'interroge pas par cet appel.

    None sans quota, ou si l'appel n'est pas disponible : l'appelant s'en
    tient alors à la place du système de fichiers, ce qui ne refuse rien.
    """
    try:
        import ctypes

        libc = ctypes.CDLL("libc.so.6", use_errno=True)
        buf = ctypes.create_string_buffer(120)
        fd = os.open(chemin, os.O_RDONLY | os.O_DIRECTORY)
        try:
            # 443 = quotactl_fd ; 0x800007 = Q_GETQUOTA ; 0 = USRQUOTA
            code = libc.syscall(443, fd, (0x800007 << 8) | 0, os.getuid(), buf)
        finally:
            os.close(fd)
        if code != 0:
            return None
        # « struct if_dqblk » du noyau : trois u64 en tête, dans l'ordre
        # d'octets de la machine.
        dur, _doux, utilise = struct.unpack("=3Q", buf.raw[:24])
        if not dur:
            return None
        # La limite est en blocs de 1 Kio, l'usage courant en octets.
        return max(0, dur * 1024 - utilise)
    except Exception:
        return None


def espace_utilisable(chemin):
    """La place qu'on peut VRAIMENT écrire là, quota compris."""
    libre = shutil.disk_usage(chemin).free
    quota = quota_restant(chemin)
    return libre if quota is None else min(libre, quota)


def inodes_libres(chemin):
    """Les entrées qu'on peut encore créer là, ou None si rien ne les borne.

    Un tmpfs a un nombre d'inodes fixé au montage (« nr_inodes ») : un
    filestore d'un million de fichiers l'épuise, et l'extraction s'arrête
    sur « No space left on device » alors que la place en octets suffit.
    Un système de fichiers qui alloue ses inodes à la demande annonce
    zéro inode au total ; il n'y a alors rien à compter.
    """
    try:
        etat = os.statvfs(chemin)
    except OSError:
        return None
    if not etat.f_files:
        return None
    return etat.f_favail


def type_systeme_fichiers(chemin, mounts="/proc/mounts"):
    """Le type du système de fichiers qui porte `chemin`, ou None.

    Le point de montage retenu est le plus long qui préfixe le chemin réel ;
    à longueur égale, le dernier listé, car un montage posé par-dessus un
    autre au même endroit le masque. « /proc/mounts » écrit l'espace et
    quelques autres caractères en octal (« \\040 ») : ils sont décodés.
    """
    try:
        with open(mounts) as fichier:
            lignes = fichier.read().splitlines()
    except OSError:
        return None
    reel = os.path.realpath(chemin)
    meilleur, trouve = None, None
    for ligne in lignes:
        champs = ligne.split()
        if len(champs) < 3:
            continue
        point = re.sub(r"\\([0-7]{3})", lambda m: chr(int(m.group(1), 8)), champs[1])
        dedans = point == "/" or reel == point or reel.startswith(point + "/")
        if dedans and (meilleur is None or len(point) >= len(meilleur)):
            meilleur, trouve = point, champs[2]
    return trouve


def memoire_disponible(meminfo="/proc/meminfo"):
    """« MemAvailable » en octets, ou None si le noyau ne la donne pas."""
    try:
        with open(meminfo) as fichier:
            for ligne in fichier:
                if ligne.startswith("MemAvailable:"):
                    return int(ligne.split()[1]) * 1024
    except (OSError, ValueError, IndexError):
        return None
    return None


def membres_extraits(chemin_zip):
    """(nom, taille décompressée) de ce qu'Odoo extrait d'une image.

    Le filtre est celui de « restore_db » : « dump.sql » et ce qui est sous
    « filestore/ », rien d'autre — le manifeste n'est jamais écrit.
    """
    with zipfile.ZipFile(chemin_zip) as archive:
        return [
            (info.filename, info.file_size)
            for info in archive.infolist()
            if info.filename == "dump.sql" or info.filename.startswith("filestore/")
        ]


def besoin_extraction(membres, page=PAGE, surcout=SURCOUT_ENTREE):
    """(octets, entrées) que coûte l'extraction de `membres` sur un tmpfs.

    `membres` : couples (nom, taille décompressée), noms d'archive à « / ».
    Chaque fichier compte en pages entières ; chaque fichier ET chaque
    dossier ajoute `surcout`. Les dossiers sont déduits des chemins : une
    archive zip ne liste pas toujours les siens, et l'extraction les crée
    quand même.

    La somme brute des tailles sous-estime : un filestore est surtout fait
    de petites pièces jointes, dont chacune occupe au moins une page.
    """
    octets = 0
    fichiers = 0
    dossiers = set()
    for nom, taille in membres:
        if nom.endswith("/"):
            dossiers.add(nom.rstrip("/"))
            continue
        fichiers += 1
        octets += -(-taille // page) * page
        parent = posixpath.dirname(nom)
        while parent:
            dossiers.add(parent)
            parent = posixpath.dirname(parent)
    entrees = fichiers + len(dossiers)
    return octets + entrees * surcout, entrees


def avec_marge(besoin):
    """Le besoin, augmenté de la marge proportionnelle et de la fixe."""
    return int(besoin * (1 + MARGE_PROPORTION)) + MARGE_FIXE


def seuil_tmpfs(memoire):
    """Le besoin au-delà duquel une extraction quitte un tmpfs.

    Le plus bas de « SEUIL_TMPFS » et d'une fraction de la mémoire
    disponible : sur une petite machine, le quart de ce qui reste libre
    est atteint bien avant un gigaoctet.
    """
    if not memoire:
        return SEUIL_TMPFS
    return min(SEUIL_TMPFS, memoire // FRACTION_MEMOIRE)


def raison_d_extraire_ailleurs(
    besoin, entrees, fstype, memoire, libre_fs, quota, inodes
):
    """(code, explication) si le temporaire par défaut ne convient pas.

    None quand il convient. Les codes, dans l'ordre où ils sont éprouvés :

    « tmpfs » — le temporaire est en mémoire vive et le besoin dépasse
    « seuil_tmpfs ». Ce choix ne dépend pas de la place libre : un tmpfs
    EST de la RAM. Pendant que l'extraction l'occupe, PostgreSQL charge le
    dump et remplit son cache, Odoo construit son registre ; sans swap,
    rien ne peut être évincé, et ce qui manque se paie en processus tués
    par le noyau plutôt qu'en un message. Sur disque, l'extraction ne
    coûte qu'une écriture séquentielle, lue une fois par « psql » : pour
    une grosse image, le gain du tmpfs ne vaut pas ce risque. Une petite
    image, comme une image de base, y reste, et profite de sa vitesse.

    « quota » — le quota de l'utilisateur, plus bas que la place libre,
    ne laisse pas écrire le besoin augmenté de sa marge.

    « place » — le système de fichiers lui-même n'a pas cette place.

    « inodes » — le nombre d'entrées à créer dépasse celles qui restent.
    """
    if fstype in FS_EN_MEMOIRE and besoin > seuil_tmpfs(memoire):
        return (
            "tmpfs",
            f"{fstype} en mémoire vive, {besoin / GIO:.2f} Gio à extraire"
            f" au-delà du seuil de {seuil_tmpfs(memoire) / GIO:.2f} Gio",
        )
    voulu = avec_marge(besoin)
    if quota is not None and quota < libre_fs and quota < voulu:
        return (
            "quota",
            f"le quota n'y laisse écrire que {quota / GIO:.2f} Gio pour"
            f" {voulu / GIO:.2f} Gio marge comprise",
        )
    if libre_fs < voulu:
        return (
            "place",
            f"{libre_fs / GIO:.2f} Gio libres pour {voulu / GIO:.2f} Gio"
            " marge comprise",
        )
    if inodes is not None and inodes < entrees + entrees // 10 + 1000:
        return (
            "inodes",
            f"{inodes} inodes libres pour {entrees} fichiers et dossiers",
        )
    return None


def dossier_travail():
    """Le dossier de ce script dans le répertoire personnel, sur disque.

    Il reçoit l'extraction quand le temporaire par défaut ne convient pas,
    et les verrous qui ordonnent les passages simultanés. Il est par
    utilisateur et non par dépôt : deux dépôts du même utilisateur parlent
    souvent au même serveur PostgreSQL, et donc aux mêmes caches.

    « erplibre_restore » dans le cache de l'utilisateur :
    « $XDG_CACHE_HOME », « ~/.cache » à défaut.
    """
    cache = os.environ.get("XDG_CACHE_HOME") or os.path.join(
        os.path.expanduser("~"), ".cache"
    )
    return os.path.join(cache, "erplibre_restore")


class Verrou:
    """Un verrou « flock » par nom de base, que tous les passages partagent.

    LA LISTE DES BASES NE VAUT QUE SOUS CE VERROU. « echec_restauration »
    supprime une base que la liste ne montrait pas avant la restauration,
    et « cache_utilisable » un cache qu'elle montre sans tables. Deux
    passages simultanés sur la même image cassent ces deux lectures : un
    passage lit la liste pendant qu'un autre crée le cache, puis supprime
    un cache en cours de chargement qu'il prend pour le sien ou pour un
    reste. Le verrou fait de la liste un état que personne ne change
    entre la lecture et l'action.

    Deux modes, par « prendre » :

    - partagé, pour lire la liste et cloner : des clones simultanés d'un
      même cache ne se gênent pas ;
    - exclusif, pour supprimer ou restaurer : il attend la fin de tout
      clone en cours, et aucun clone ne commence avant sa fin.

    Passer d'un mode à l'autre RELÂCHE d'abord le verrou (« flock » ne
    convertit pas atomiquement) : ce qui a été lu avant se relit après.
    Le verrou tombe à la fermeture du fichier, y compris quand le
    processus meurt — un passage tué ne bloque pas les suivants.

    Le verrou ne protège que des passages de ce script. Une base créée au
    même nom par un autre outil, entre la liste et la restauration, reste
    hors de sa portée.
    """

    def __init__(self, database):
        dossier = os.path.join(dossier_travail(), "verrous")
        os.makedirs(dossier, exist_ok=True)
        self.database = database
        self.chemin = os.path.join(dossier, database.replace(os.sep, "_") + ".lock")
        self.fichier = None

    def __enter__(self):
        self.fichier = open(self.chemin, "a")
        return self

    def __exit__(self, *_exc):
        self.fichier.close()

    def prendre(self, exclusif):
        """Prendre le verrou dans ce mode ; dire qu'on attend, s'il le faut."""
        mode = fcntl.LOCK_EX if exclusif else fcntl.LOCK_SH
        try:
            fcntl.flock(self.fichier, mode | fcntl.LOCK_NB)
        except BlockingIOError:
            _logger.info(
                f"## {self.database} : un autre passage la restaure ou la"
                " clone, attente ##"
            )
            fcntl.flock(self.fichier, mode)


def restore_env(image):
    """L'environnement d'une restauration, dont un temporaire qui TIENT.

    ODOO EXTRAIT DANS UN DOSSIER TEMPORAIRE, pas dans la base : il y écrit
    « dump.sql » ET le filestore entier avant de charger quoi que ce soit.
    Sur une machine où « /tmp » est un tmpfs — quelques gigaoctets de RAM,
    souvent avec un quota par utilisateur —, une image de production n'y
    tient pas, et l'extraction s'arrête sur « Disk quota exceeded » ou sur
    « No space left ». Le message ne nomme ni le tmpfs ni la taille
    manquante : il dit seulement que l'écriture a échoué.

    La place NÉCESSAIRE est lue dans l'archive, décompressée, plutôt
    qu'estimée depuis la taille du zip : un taux de compression varie du
    simple au décuple selon qu'une base porte surtout du texte ou surtout
    des pièces jointes déjà compressées. Elle est comptée comme un tmpfs
    la compte — voir « besoin_extraction ».

    Quand le dossier temporaire par défaut convient, il est laissé tel
    quel. Sinon — « raison_d_extraire_ailleurs » dit pourquoi, et le
    journal le répète — « TMPDIR » désigne « dossier_travail », sur le
    disque de l'utilisateur, hors mémoire vive — sauf s'il n'a ni la place
    voulue ni autant de place que le défaut, qui reste alors, avec un
    avertissement. Le déplacement final du
    filestore vers le répertoire de données n'y est un simple renommage
    que si les deux partagent un système de fichiers ; sinon c'est une
    copie, plus lente, sans autre conséquence.

    None aussi quand l'archive est absente ou illisible, avec un
    avertissement : c'est à la restauration de dire l'erreur, avec son
    propre message, pas à ce calcul de l'empêcher.
    """
    chemin = chemin_image(image)
    if not os.path.exists(chemin):
        _logger.warning(
            f"## {chemin} introuvable : extraction laissée dans"
            f" {tempfile.gettempdir()}, sans contrôle de place ##"
        )
        return None
    try:
        besoin, entrees = besoin_extraction(membres_extraits(chemin))
    except (zipfile.BadZipFile, OSError) as erreur:
        _logger.warning(f"## {chemin} illisible comme zip ({erreur}) ##")
        return None
    defaut = tempfile.gettempdir()
    raison = raison_d_extraire_ailleurs(
        besoin,
        entrees,
        type_systeme_fichiers(defaut),
        memoire_disponible(),
        shutil.disk_usage(defaut).free,
        quota_restant(defaut),
        inodes_libres(defaut),
    )
    if raison is None:
        return None
    repli = dossier_travail()
    os.makedirs(repli, exist_ok=True)
    code, explication = raison
    voulu = avec_marge(besoin)
    place_repli = espace_utilisable(repli)
    # Un repli trop petit n'est pris que s'il a au moins la place du
    # défaut : sinon l'extraction y échouerait plus tôt encore. Les inodes
    # font exception, la place en octets ne dit rien de leur manque.
    if (
        place_repli < voulu
        and code != "inodes"
        and place_repli < espace_utilisable(defaut)
    ):
        _logger.warning(
            f"## {image} : {defaut} ne convient pas ({code}) — {explication}."
            f" {repli} n'a que {place_repli / GIO:.2f} Gio pour"
            f" {voulu / GIO:.2f} voulus, moins que {defaut} : l'extraction"
            f" reste dans {defaut}, sans garantie d'y tenir ##"
        )
        return None
    _logger.info(
        f"## {image} : {defaut} écarté ({code}) — {explication}."
        f" Extraction dans {repli} ##"
    )
    if place_repli < voulu:
        _logger.warning(
            f"## {repli} n'a pas non plus {voulu / GIO:.2f} Gio"
            " libres : l'extraction risque d'y échouer aussi ##"
        )
    env = dict(os.environ)
    env["TMPDIR"] = repli
    return env


def drop_database(arg_base, database):
    """Supprimer une base par « odoo_bin.sh db drop », sortie filtrée.

    Pour une base que la liste d'Odoo vient de montrer : un échec y est
    inattendu, et lève « CalledProcessError » au lieu d'être rapporté.
    """
    print(
        redact_secrets(check_output(commande_db(arg_base, "drop", database)).decode())
    )


def bases_existantes(arg_base):
    """Les bases que la commande « db » d'Odoo liste en ce moment."""
    return get_list_db_cache(arg_base)[0]


def supprimer_base(arg_base, database):
    """Supprimer `database` et son filestore ; True si la commande réussit.

    Par la commande « db drop » d'Odoo et non par « dropdb » : elle
    retire aussi le filestore, que PostgreSQL ne connaît pas. « --if-exists »
    lui fait accepter un nom qui n'existe pas sans rien faire : l'appelant
    peut ne pas savoir si la base a été créée.

    Elle sort aussi en zéro sans rien faire sur une base qu'Odoo ne liste
    pas, par exemple celle d'un autre rôle : True dit que la commande a
    réussi, pas que la base a disparu — « base_existe » le dit.
    """
    fait = subprocess.run(
        commande_db(arg_base, "drop", "--if-exists", database),
        capture_output=True,
        text=True,
    )
    if fait.returncode != 0:
        sortie = (fait.stdout or "") + (fait.stderr or "")
        _logger.error(redact_secrets(sortie.strip()[-1500:]))
    return fait.returncode == 0


# Ce qu'écrit l'OSError d'une écriture refusée : ENOSPC (errno 28), puis
# EDQUOT (errno 122).
MANQUE_DE_PLACE = ("No space left on device", "Disk quota exceeded")

# Les cadres de trace qui situent une écriture dans l'extraction du zip.
# « restore_db » d'Odoo extrait l'image dans un TemporaryDirectory, puis
# déplace le filestore vers le data_dir par « shutil.move », qui copie
# quand les deux sont sur des disques différents. Le même ENOSPC peut donc
# venir de l'une ou de l'autre écriture, et seule la première dépend de
# TMPDIR. L'OSError d'un « write » ne nomme aucun fichier : la pile est ce
# qui les départage.
CADRES_EXTRACTION = (" in extractall", " in _extract_member")


class RepereManqueDePlace:
    """Lit une sortie ligne à ligne ; `vu` dit si l'EXTRACTION a manqué de
    place.

    Une ligne de MANQUE_DE_PLACE ne compte que si la trace en cours —
    depuis son dernier « Traceback (most recent call last) » — passe par
    un cadre de CADRES_EXTRACTION. Un manque de place sans trace, ou levé
    ailleurs, laisse `vu` à False : le conseil général reste alors, qui
    ne prétend pas savoir quel disque est plein.
    """

    def __init__(self):
        self.vu = False
        self.dans_extraction = False

    def lire(self, ligne):
        if "Traceback (most recent call last)" in ligne:
            self.dans_extraction = False
        elif ligne.lstrip().startswith("File ") and ligne.rstrip().endswith(
            CADRES_EXTRACTION
        ):
            self.dans_extraction = True
        elif self.dans_extraction and any(motif in ligne for motif in MANQUE_DE_PLACE):
            self.vu = True


def charger(args, env):
    """Lancer `args`, afficher sa sortie au fil de l'eau ; rendre (code,
    manque_de_place).

    La sortie d'erreur est fusionnée dans la sortie standard et relue ligne
    à ligne : Odoo y écrit son journal et la trace d'un échec, qui doivent
    rester visibles pendant une restauration longue. Chaque ligne passe par
    « redact_secrets » avant d'être affichée. `manque_de_place` dit si
    l'extraction de l'image a manqué de place, au sens de
    « RepereManqueDePlace » : c'est ce qui permet à « echec_restauration »
    de nommer le dossier où relancer.

    Toute exception levée pendant la lecture, KeyboardInterrupt compris,
    tue l'enfant et attend sa fin avant de remonter. « Popen » employé
    comme contexte ne le fait pas : sur KeyboardInterrupt, il attend un
    quart de seconde puis rend la main, et Odoo resterait connecté à la
    base que l'appelant va supprimer.
    """
    repere = RepereManqueDePlace()
    with subprocess.Popen(
        args,
        env=env,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        text=True,
        errors="replace",
    ) as processus:
        try:
            for ligne in processus.stdout:
                print(redact_secrets(ligne), end="", flush=True)
                repere.lire(ligne)
        except BaseException:
            processus.kill()
            processus.wait()
            raise
    return processus.returncode, repere.vu


def conseil_tmpdir(temporaire):
    """Les lignes qui disent où relancer quand l'extraction a manqué de
    place dans `temporaire`.

    La commande proposée est celle de ce lancement, « sys.argv » filtré par
    « redact_secrets », précédée de « TMPDIR= » : Python lit TMPDIR pour
    choisir son temporaire, et « restore_env » part de ce choix. Le dossier
    proposé est « dossier_travail », avec sa place mesurée quota compris,
    sauf si c'est lui qui vient de manquer de place : il faut alors un
    autre disque, que seul l'opérateur connaît.
    """
    repli = dossier_travail()
    commande = redact_secrets(shlex.join(sys.argv))
    if os.path.realpath(temporaire) == os.path.realpath(repli):
        return [
            f"   L'extraction a manqué de place dans {temporaire}, le dossier"
            " de repli. Relancez avec un dossier sur un disque qui a la"
            " place :",
            f"     TMPDIR=<dossier> {commande}",
        ]
    os.makedirs(repli, exist_ok=True)
    libre = espace_utilisable(repli) / GIO
    maison = os.path.expanduser("~")
    # « ~ » est développé par le shell dans une affectation « TMPDIR=~/… ».
    if repli.startswith(maison + os.sep):
        repli = "~" + repli[len(maison) :]
    lignes = [
        f"   L'extraction a manqué de place dans {temporaire}. {repli} a"
        f" {libre:.1f} Gio libres, quota compris. Relancez avec :",
        f"     TMPDIR={repli} {commande}",
    ]
    if os.environ.get("MAKELEVEL"):
        lignes.append(f"   ou, devant la même cible : TMPDIR={repli} make <cible>")
    return lignes


def echec_restauration(
    arg_base, image, database, existait, env, cause, manque_de_place=False
):
    """Défaire ce que la restauration a créé, puis sortir en le disant.

    Odoo crée la base AVANT d'extraire : un échec d'extraction ou de
    chargement la laisse vide, et un cache vide serait cloné tel quel au
    passage suivant. Elle est donc supprimée — mais SEULEMENT si elle
    n'existait pas avant ce passage (`existait`, lu sous le verrou juste
    avant la restauration). Une base qui existait déjà n'a pas été créée
    ici, quel que soit son état, et n'est jamais touchée.

    Ce qui reste se lit dans PostgreSQL (« base_existe ») et non dans la
    liste d'Odoo, qui peut taire une base : le message dit l'état réel —
    rien n'a été créé, la base est supprimée, ou elle est encore là avec
    la commande qui la supprime.

    `manque_de_place`, rendu par « charger », remplace le conseil général
    par la commande exacte à relancer, avec son TMPDIR.

    Ne rend pas : lève SystemExit avec un message qui dit ce qui reste et
    quoi faire.
    """
    temporaire = (env or {}).get("TMPDIR") or tempfile.gettempdir()
    lignes = [f"❌ La restauration de {image} dans {database} a échoué : {cause}."]
    a_supprimer = f"   Avant de relancer : ./odoo_bin.sh db drop {database}"
    if existait:
        lignes.append(
            f"   {database} existait avant ce passage : elle est laissée telle quelle."
        )
    elif base_existe(database) is False:
        lignes.append(
            f"   Odoo s'est arrêté avant de créer {database} : rien ne reste"
            " à nettoyer."
        )
    else:
        supprimer_base(arg_base, database)
        restante = base_existe(database)
        if restante is False:
            lignes.append(
                f"   La base {database}, laissée par l'échec, est supprimée"
                " avec son filestore : rien ne reste à nettoyer."
            )
        elif restante:
            lignes.append(f"   La base {database} existe encore.")
            lignes.append(a_supprimer)
        else:
            lignes.append(f"   Impossible de vérifier que {database} a disparu.")
            lignes.append(a_supprimer)
    if manque_de_place:
        lignes.extend(conseil_tmpdir(temporaire))
    else:
        lignes.append(
            "   Si la trace parle de « Disk quota exceeded » ou de « No space"
            f" left », l'extraction se faisait dans {temporaire} : regardez"
            " la place libre ET le quota de ce dossier, ou désignez un"
            " dossier sur disque par TMPDIR=<dossier> devant la même"
            " commande. Sinon la trace nomme la cause. Corrigez-la, puis"
            " relancez la même commande."
        )
    raise SystemExit("\n".join(lignes))


def restaurer(arg_base, image, database, neutralize=False):
    """Restaurer `image` dans `database`, puis vérifier qu'elle est chargée.

    L'appelant tient le verrou EXCLUSIF de `database` : la liste lue ici
    pour `existait` vaut alors jusqu'à la fin de la restauration.

    Tout échec — code non nul, interruption au clavier, base restée vide,
    table du dump absente — passe par « echec_restauration », qui supprime la base si ce passage
    l'a créée. L'état INCONNU (« psql » muet) n'arrête rien et ne supprime
    rien : Odoo a rendu zéro, la base est peut-être bonne, et rien ne
    prouve le contraire — un avertissement le dit.
    """
    # Avant toute chose : une archive illisible ferait répondre à Odoo
    # « Not a zipped dump file », qui accuse l'archive au lieu du droit
    # qui manque. Rien n'est encore créé : il n'y a rien à nettoyer.
    probleme = acces_image(image)
    if probleme:
        raise SystemExit(probleme)
    existait = database in bases_existantes(arg_base)
    # Ce chemin EXTRAIT, donc lui seul a besoin d'un temporaire qui tienne.
    # Le clone ne décompresse rien : lui passer cet environnement ferait
    # journaliser une extraction qui n'a pas lieu.
    env = restore_env(image)
    args = commande_db(arg_base, "load", database, "--image", image)
    if neutralize:
        args.append("--neutralize")
    # Le secret ne traverse plus argv (il est dans MASTER_PWD), mais la
    # commande peut porter d'autres options sensibles : on filtre quand
    # même, le coût est nul et la garantie ne dépend alors d'aucun appelant.
    print(redact_secrets(shlex.join(args)), flush=True)
    try:
        code, manque_de_place = charger(args, env)
    except KeyboardInterrupt:
        echec_restauration(arg_base, image, database, existait, env, "interrompue")
    if code:
        echec_restauration(
            arg_base,
            image,
            database,
            existait,
            env,
            f"Odoo a rendu le code {code}",
            manque_de_place=manque_de_place,
        )
    chargee = est_chargee(database)
    if chargee is None:
        _logger.warning(
            f"## {database} : restauration non vérifiée, « psql » ne répond"
            " pas ; la base est laissée telle qu'Odoo l'a rendue ##"
        )
        return
    if not chargee:
        echec_restauration(
            arg_base,
            image,
            database,
            existait,
            env,
            "« psql » a rendu zéro sans charger le dump, la base est VIDE",
        )
    manquantes = tables_manquantes(image, database)
    if manquantes:
        noms = ", ".join(manquantes[:TABLES_NOMMEES])
        if len(manquantes) > TABLES_NOMMEES:
            noms += f" et {len(manquantes) - TABLES_NOMMEES} autres"
        echec_restauration(
            arg_base,
            image,
            database,
            existait,
            env,
            f"« psql » a rendu zéro, mais {len(manquantes)} table(s) du dump"
            f" manquent : {noms}. « psql » saute l'instruction qu'il refuse"
            " — un dump d'un PostgreSQL plus récent que le serveur en est la"
            " cause ordinaire",
        )
    _logger.info(f"## {database} porte bien ses tables ##")


def cache_utilisable(arg_base, cache_database):
    """Le cache existant peut-il être cloné ? Sinon il est supprimé.

    Une restauration arrêtée là où ce script ne peut pas la défaire —
    processus tué, machine éteinte — laisse un cache sans tables : le
    cloner recopierait le vide. Un cache porte le préfixe « _cache_ » que
    ce script seul donne, et se recrée depuis son image : le supprimer ne
    perd rien. L'appelant tient le verrou EXCLUSIF du cache : aucun autre
    passage n'est alors en train de le charger.

    True quand il est chargé, ou quand « psql » ne répond pas — l'état
    inconnu n'est pas un vide, et l'on ne supprime pas sur un doute.
    False quand il a été supprimé et doit être recréé.
    """
    if est_chargee(cache_database) is not False:
        return True
    _logger.warning(
        f"## Cache {cache_database} sans tables : supprimé, puis recréé"
        " depuis son image ##"
    )
    if not supprimer_base(arg_base, cache_database):
        raise SystemExit(
            f"❌ Le cache vide {cache_database} n'a pas pu être supprimé."
            f" Avant de relancer : ./odoo_bin.sh db drop {cache_database}"
        )
    return False


def restore_or_clone(config, arg_base, cache_database):
    """Restaurer depuis l'image, ou cloner le cache déjà restauré.

    Sous « Verrou » : la liste des caches se relit une fois le verrou
    tenu, jamais celle d'avant. En partagé d'abord, pour le cas courant
    d'un cache prêt, que plusieurs passages clonent en même temps ; en
    exclusif seulement pour le supprimer ou le restaurer.

    Le contrôle du filestore ne suit QUE les vraies restaurations. Le
    clone recopie sa source telle quelle : contrôler le miroir dirait
    deux fois la même chose, et la seconde au mauvais endroit.

    L'appelant tient le verrou EXCLUSIF de config.database, voir
    « restaurer_cible ». Le reprendre ici bloquerait ce processus sur
    lui-même : « flock » verrouille par fichier ouvert, et un second
    « open » du même verrou en est un autre.

    `config.filestore_json`, s'il est posé, reçoit le contrôle du
    filestore de la restauration faite, directe ou celle du cache.
    """
    json_path = getattr(config, "filestore_json", None)
    if config.ignore_cache:
        _logger.info(f"## Restoring {config.image} to database {config.database} ##")
        restaurer(
            arg_base,
            config.image,
            config.database,
            neutralize=config.neutralize,
        )
        verify_filestore(config.database, config.image, json_path)
        return

    with Verrou(cache_database) as verrou:
        verrou.prendre(exclusif=False)
        lst_db_cache = get_list_db_cache(arg_base)[1]
        pret = (
            cache_database in lst_db_cache and est_chargee(cache_database) is not False
        )
        if not pret:
            verrou.prendre(exclusif=True)
            lst_db_cache = get_list_db_cache(arg_base)[1]
            if cache_database not in lst_db_cache or not cache_utilisable(
                arg_base, cache_database
            ):
                _logger.info(
                    f"## Create cache {cache_database} from image {config.image} ##"
                )
                restaurer(arg_base, config.image, cache_database)
                verify_filestore(cache_database, config.image, json_path)
            verrou.prendre(exclusif=False)

        _logger.info(
            f"## Clone cache {cache_database} to database {config.database} ##"
        )
        args = commande_db(arg_base, "duplicate", cache_database, config.database)
        if config.neutralize:
            args.append("--neutralize")
        print(redact_secrets(shlex.join(args)))
        print(redact_secrets(check_output(args).decode()))


def vider_caches(arg_base):
    """Supprimer chaque cache « _cache_<image> », sous son verrou exclusif.

    Le verrou attend la fin d'un clone ou d'une restauration en cours sur
    ce cache, et aucun ne commence pendant la suppression. La liste se
    relit une fois le verrou tenu : un autre passage a pu supprimer le
    cache entre-temps.
    """
    for cache in get_list_db_cache(arg_base)[1]:
        with Verrou(cache) as verrou:
            verrou.prendre(exclusif=True)
            if cache not in get_list_db_cache(arg_base)[1]:
                continue
            _logger.info(f"## Delete {cache} ##")
            drop_database(arg_base, cache)


def restaurer_cible(config, arg_base):
    """Supprimer config.database puis la restaurer ou la cloner, sous son
    verrou exclusif.

    Le verrou tient de la suppression jusqu'à la fin du clone : deux
    passages vers la même base ne se la suppriment pas l'un à l'autre en
    pleine restauration. La liste se relit sous le verrou. Il se prend
    AVANT celui du cache, et jamais l'inverse : deux passages ne peuvent
    s'attendre en croix. Une image donnée par un chemin est restaurée sans
    cache, voir « nom_cache ».

    Une image que le serveur ne peut pas charger (« refus_version_pg ») est
    refusée AVANT la suppression : la base cible et le cache restent
    intacts. « --only_drop » ne charge rien et n'est pas contrôlé.
    """
    cache_database = nom_cache(config.image)
    if cache_database is None and not config.ignore_cache:
        _logger.info(f"## {config.image} est un chemin : restauré sans cache ##")
        config.ignore_cache = True
    if config.database == cache_database:
        raise SystemExit(
            f"❌ {config.database} est le cache de l'image {config.image} :"
            " choisissez une autre base cible."
        )
    if not config.only_drop:
        refus = refus_version_pg(config.image)
        if refus:
            raise SystemExit(refus)
    with Verrou(config.database) as verrou:
        verrou.prendre(exclusif=True)
        if config.database in bases_existantes(arg_base):
            _logger.info(f"## Drop {config.database} ##")
            drop_database(arg_base, config.database)
        if config.only_drop:
            return
        restore_or_clone(config, arg_base, cache_database)


def mot_de_passe_maitre_requis():
    """True quand la configuration d'Odoo porte un « admin_passwd » autre
    que « admin ». Sans configuration, sans la section, sans l'option ou à
    « admin », Odoo prend « admin » et il n'y a rien à demander."""
    config_path = chemin_config()
    if not config_path:
        return False
    config_parser = configparser.ConfigParser()
    config_parser.read(config_path)
    has_admin_password = config_parser.get("options", "admin_passwd", fallback="admin")
    if not has_admin_password or has_admin_password == "admin":
        _logger.info("No master password needed... Continue")
        return False
    return True


def mot_de_passe_exporte_accepte(arg_base):
    """True quand MASTER_PWD est déjà dans l'environnement et qu'Odoo
    l'accepte, éprouvé par « probe_master_password ».

    Un appelant qui a déjà le mot de passe (un script parent, une
    exportation au shell) le transmet ainsi sans nouvelle question. Refusé,
    il est dit, et l'appelant demande comme sans lui.
    """
    mot = os.environ.get("MASTER_PWD")
    if not mot:
        return False
    accepte, sortie = probe_master_password(arg_base, mot)
    if accepte:
        return True
    if password_refused(sortie):
        _logger.warning("MASTER_PWD is set, but Odoo refuses it.")
    else:
        _logger.error(redact_secrets(sortie.strip()[-1500:]))
    return False


def poser_mot_de_passe_maitre(arg_base):
    """Rendre le mot de passe maître aux commandes « db » qui suivent.

    Rien à faire quand « mot_de_passe_maitre_requis » dit non, ni quand un
    MASTER_PWD exporté est accepté. Sinon le mot de passe est demandé,
    éprouvé par « ask_master_password », puis posé dans MASTER_PWD. True
    quand les commandes peuvent suivre, False quand l'opérateur renonce ou
    que le mot est refusé.

    Dans l'ENVIRONNEMENT, pas dans arg_base : les appels suivants sont des
    enfants de ce processus et en héritent, sans que le secret traverse
    jamais argv.
    """
    if not mot_de_passe_maitre_requis():
        return True
    if mot_de_passe_exporte_accepte(arg_base):
        return True
    master_password = ask_master_password(arg_base)
    if not master_password:
        _logger.error("Missing master password, cancel transaction.")
        return False
    os.environ["MASTER_PWD"] = master_password
    return True


def main():
    config = get_config()

    arg_base = "./odoo_bin.sh db"

    if not config.image:
        with open(".odoo-version", "r") as f:
            odoo_version = f.readline().strip()
            config.image = f"odoo{odoo_version}_base"

    # Sans cache, ou pour un chemin, l'archive servira forcément : la
    # vérifier avant le mot de passe maître évite de le taper pour rien.
    # Avec un cache, elle peut manquer sans dommage — le cache se clone —,
    # et restaurer() la vérifie au seul moment où elle sert.
    if config.database and (config.ignore_cache or "/" in config.image):
        probleme = acces_image(config.image)
        if probleme:
            print(probleme)
            sys.exit(1)

    if not poser_mot_de_passe_maitre(arg_base):
        sys.exit(1)

    if config.clean_cache:
        vider_caches(arg_base)

    if config.database:
        restaurer_cible(config, arg_base)

    if not config.clean_cache and not config.database:
        print("Nothing to do.")


if __name__ == "__main__":
    # La journalisation se règle ici et non à l'import : un module qui
    # l'importe garde la sienne.
    logging.basicConfig(level=os.environ.get("LOGLEVEL", "INFO"))
    main()
