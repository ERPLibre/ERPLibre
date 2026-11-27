# © 2026 TechnoLibre (http://www.technolibre.ca)
# License AGPL-3.0 or later (http://www.gnu.org/licenses/agpl)

"""Détecter l'instance Odoo qu'une unité systemd fait tourner.

Ce que plusieurs outils d'exploitation partagent : retrouver l'unité, son
compte, son dossier de travail, sa ligne de commande, son environnement,
le fichier de configuration qu'Odoo lit et la base visée ; construire une
commande lancée sous le compte de l'unité, ou y exécuter une fonction
(`SystemeBase.sous_le_compte`) ; construire l'`odoo shell` de l'unité à
partir de son ExecStart (`commande_shell`) et lire le JSON qu'un script de
ce shell rend entre deux sentinelles (`lire_bilan`) ; savoir si ce compte
peut écrire dans un dossier.

Les fonctions `detecter_*` remplissent un objet `plan` quelconque, par
attributs (`unite`, `namespace`, `utilisateur`, `wd`, `execstart`,
`config_path`, `base`…), et lèvent `Refus` sur ce qui manque. Ce module
ne traduit rien : `Refus` porte le MODÈLE anglais du message et ses
valeurs, et l'outil qui l'attrape le traduit par sa propre fonction `t()`
(`message(t)`). Les modèles sont marqués par `N_()`, qui ne fait rien à
l'exécution et permet à un test de vérifier qu'ils ont tous une
traduction.

`SystemeBase` regroupe les effets de bord communs ; un test en dérive une
classe qui les remplace, et aucune commande réelle n'est lancée.

Bibliothèque standard seulement, sans syntaxe postérieure à Python 3.7.
"""

from __future__ import annotations

import argparse
import errno
import grp
import json
import os
import pwd
import re
import shlex
import stat
import sys
import time
import types

from script.lib_ops import lock, odoo_instance, postgres, systemd

RE_UTILISATEUR = re.compile(r"[A-Za-z0-9_.][A-Za-z0-9_.-]*")

# Options de run.sh propres à ERPLibre : run.sh les retire avant de lancer
# Odoo, dont l'analyseur les refuserait.
OPTIONS_RUN_SH = (
    "--auto-erplibre",
    "--no-cli-erplibre",
    "--erplibre-disable-warmup-http",
)

# Ce que `commande_shell` ajoute après les options de l'unité : ni HTTP, ni
# workers, ni cron. Odoo retient la dernière valeur d'une option.
OPTIONS_SHELL = ("--no-http", "--workers=0", "--max-cron-threads=0")


def N_(texte):
    """Marque un modèle de message à traduire par l'outil appelant."""
    return texte


class Refus(Exception):
    """Refus avant toute action : `modele` (anglais) et ses `valeurs`.

    `str()` rend le message anglais formé ; `message(t)` le rend traduit.
    Un message déjà traduit et formé passe aussi, sans valeurs.
    """

    def __init__(self, modele, **valeurs):
        self.modele = modele
        self.valeurs = valeurs
        super().__init__(modele.format(**valeurs) if valeurs else modele)

    def message(self, t=None):
        texte = t(self.modele) if t else self.modele
        return texte.format(**self.valeurs) if self.valeurs else texte


class Interruption(BaseException):
    """SIGTERM ou SIGHUP reçu. Hérite de BaseException comme
    KeyboardInterrupt : un `except Exception` d'étape ne l'avale pas."""


class EchecSousCompte(OSError):
    """La fonction lancée par `SystemeBase.sous_le_compte` a levé dans le
    processus enfant ; porte son message. Hérite d'OSError : l'appelant
    qui traite déjà l'échec d'une écriture traite aussi celui-ci."""


def nom_verrou(base):
    """Le nom du verrou d'une base, partagé par tous les outils qui la
    touchent : `erplibre-db-<base>` (fichier `<nom>.lock`)."""
    return f"erplibre-db-{base}"


def joindre(argv):
    """La commande telle qu'on la taperait dans un shell."""
    return " ".join(shlex.quote(str(a)) for a in argv)


def dossier_inscriptible(dossier, utilisateur):
    """True si le compte `utilisateur` peut créer un fichier dans `dossier`.

    Lit le propriétaire, le groupe et le mode du dossier et les compare au
    compte (uid, groupe principal et groupes secondaires de passwd/group) :
    `os.access` répondrait pour le compte courant, root le plus souvent.
    Il faut l'écriture ET la traversée de la classe qui s'applique — la
    première qui correspond, comme le noyau. False si le dossier ou le
    compte n'existe pas.
    """
    try:
        info = os.stat(dossier)
        compte = pwd.getpwnam(utilisateur)
    except (OSError, KeyError):
        return False
    if not stat.S_ISDIR(info.st_mode):
        return False
    if compte.pw_uid == 0:
        return True
    if info.st_uid == compte.pw_uid:
        bits = stat.S_IWUSR | stat.S_IXUSR
    else:
        try:
            groupes = os.getgrouplist(utilisateur, compte.pw_gid)
        except OSError:
            groupes = [compte.pw_gid] + [
                g.gr_gid for g in grp.getgrall() if utilisateur in g.gr_mem
            ]
        if info.st_gid in groupes:
            bits = stat.S_IWGRP | stat.S_IXGRP
        else:
            bits = stat.S_IWOTH | stat.S_IXOTH
    return info.st_mode & bits == bits


class SystemeBase:
    """Les effets de bord communs aux outils d'exploitation.

    `verbeux` trace chaque commande sur stderr (`+ commande`).
    `dossier_verrou` remplace /run/lock (un test y met un dossier
    temporaire).
    """

    def __init__(self, verbeux=False, dossier_verrou=None):
        self.verbeux = verbeux
        self.dossier_verrou = dossier_verrou

    def _tracer(self, argv):
        if self.verbeux:
            print(f"+ {joindre(argv)}", file=sys.stderr, flush=True)

    def lanceur(self, argv, timeout=60):
        """Le lanceur passé à `systemd` : (code, sortie), ne lève pas."""
        self._tracer(argv)
        return systemd.lancer(argv, timeout)

    def lanceur_entree(self, argv, donnees, timeout=60):
        """`argv` avec les octets `donnees` sur son entrée standard
        (`systemd.lancer_entree`) : (code, sortie), ne lève pas. Seul
        `argv` est tracé, jamais `donnees`."""
        self._tracer(argv)
        return systemd.lancer_entree(argv, donnees, timeout)

    def euid(self):
        return os.geteuid()

    def utilisateur_courant(self):
        try:
            return pwd.getpwuid(os.geteuid()).pw_name
        except KeyError:
            return str(os.geteuid())

    def home(self, utilisateur):
        """Le dossier personnel de passwd. `runuser -u` garde celui de
        root, où Odoo poserait son data_dir et chercherait le filestore."""
        try:
            return pwd.getpwnam(utilisateur).pw_dir
        except KeyError:
            return "/nonexistent"

    def maintenant(self):
        return time.time()

    def verrou(self, base):
        """Le verrou de la base, partagé entre outils et entre comptes : il
        ne se replie jamais ailleurs que /run/lock (voir lock.py). Le
        dossier absent lève VerrouIndisponible dès la construction."""
        return lock.Verrou(nom_verrou(base), self.dossier_verrou, True)

    def inscriptible(self, dossier, utilisateur):
        return dossier_inscriptible(dossier, utilisateur)

    def uid(self, utilisateur):
        """L'uid du compte. Lève KeyError s'il n'existe pas."""
        return pwd.getpwnam(utilisateur).pw_uid

    def chown(self, chemin, utilisateur):
        """Donne `chemin` au compte, groupe principal de passwd compris,
        sans suivre un lien symbolique. Lève OSError ou KeyError."""
        compte = pwd.getpwnam(utilisateur)
        os.chown(chemin, compte.pw_uid, compte.pw_gid, follow_symlinks=False)

    def fchown(self, fd, utilisateur):
        """Donne au compte le fichier ouvert sur `fd` : le changement vise
        l'inode ouvert, quoi que soit devenu son nom entre-temps. Lève
        OSError ou KeyError."""
        compte = pwd.getpwnam(utilisateur)
        os.fchown(fd, compte.pw_uid, compte.pw_gid)

    def mkdir(self, dossier, mode):
        """Crée `dossier` au compte courant, `mode` appliqué malgré
        l'umask, sur le dossier créé lui-même (voir `_ouvrir_cree`)."""
        os.mkdir(dossier, mode)
        try:
            fd = _ouvrir_cree(dossier)
            try:
                os.fchmod(fd, mode)
            finally:
                os.close(fd)
        except OSError:
            _retirer_vide(dossier)
            raise

    def creer_dossier(self, dossier, utilisateur, mode=0o750):
        """Crée `dossier` (`mode`, umask ignoré) et le donne au compte
        `utilisateur`. Lève OSError ou KeyError ; un dossier créé dont le
        chown échoue est retiré, pour qu'il ne reste pas un dossier de root
        où le compte ne peut pas écrire.

        Mode et propriétaire se posent par descripteur sur le dossier que
        CET appel a créé : un nom remplacé entre `mkdir` et le `chown` par
        un lien, ou par un autre dossier, refuse au lieu de donner sa cible
        au compte."""
        compte = pwd.getpwnam(utilisateur)
        os.mkdir(dossier, mode)
        try:
            fd = _ouvrir_cree(dossier)
            try:
                os.fchmod(fd, mode)
                os.fchown(fd, compte.pw_uid, compte.pw_gid)
            finally:
                os.close(fd)
        except OSError:
            _retirer_vide(dossier)
            raise

    def devenir(self, utilisateur):
        """Prend l'identité du compte dans le processus courant : groupes
        secondaires, groupe principal, puis uid, dans cet ordre — après
        `setuid`, plus rien ne se change. Sans retour possible : réservé
        au processus enfant de `sous_le_compte`."""
        compte = pwd.getpwnam(utilisateur)
        os.setgroups(os.getgrouplist(utilisateur, compte.pw_gid))
        os.setgid(compte.pw_gid)
        os.setuid(compte.pw_uid)

    def sous_le_compte(self, utilisateur, fonction, *arguments):
        """`fonction(*arguments)` exécutée sous le compte `utilisateur` ;
        rend sa valeur, qui doit s'écrire en JSON.

        Hors root, l'appel est direct : le compte courant est déjà le bon.
        Sous root, un processus enfant (`fork`) prend l'identité du compte
        (`devenir`) avant d'appeler `fonction`, et renvoie sa valeur ou son
        erreur par un tube. Tout ce que `fonction` écrit l'est donc avec
        les droits du compte : un lien qu'il aurait posé ne mène nulle part
        où il ne pourrait pas écrire lui-même. L'enfant hérite des
        descripteurs ouverts (un zip déjà ouvert se lit), sort par
        `os._exit` sans vider les tampons du parent, et le parent attend
        sa fin même interrompu. Lève EchecSousCompte si `fonction` lève.
        """
        if self.euid() != 0:
            return fonction(*arguments)
        lecture, ecriture = os.pipe()
        pid = os.fork()
        if pid == 0:  # pragma: no cover - processus enfant
            os.close(lecture)
            code = 1
            try:
                self.devenir(utilisateur)
                reponse = {"valeur": fonction(*arguments)}
                code = 0
            except BaseException as err:
                reponse = {"erreur": str(err) or type(err).__name__}
            try:
                donnees = json.dumps(reponse).encode("utf-8")
                while donnees:
                    donnees = donnees[os.write(ecriture, donnees) :]
            finally:
                os._exit(code)
        os.close(ecriture)
        morceaux = []
        try:
            while True:
                bloc = os.read(lecture, 65536)
                if not bloc:
                    break
                morceaux.append(bloc)
        finally:
            os.close(lecture)
            _attendre(pid)
        try:
            reponse = json.loads(b"".join(morceaux).decode("utf-8"))
        except ValueError:
            reponse = {}
        if "valeur" in reponse:
            return reponse["valeur"]
        raise EchecSousCompte(reponse.get("erreur") or f"{utilisateur}: no answer")


def _ouvrir_cree(dossier):
    """Un descripteur sur le dossier que l'appelant vient de créer : sans
    suivre de lien (O_NOFOLLOW), et au compte courant — un dossier d'un
    autre compte mis à sa place refuse (EPERM)."""
    fd = os.open(dossier, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    if os.fstat(fd).st_uid != os.geteuid():
        os.close(fd)
        raise OSError(errno.EPERM, "replaced after its creation", dossier)
    return fd


def _retirer_vide(dossier):
    """Retire `dossier` s'il est vide ; un échec est ignoré (rmdir ne
    suit pas de lien et ne vide rien)."""
    try:
        os.rmdir(dossier)
    except OSError:
        pass


def _attendre(pid):
    """Attend la fin du processus `pid`, interruptions ignorées : un
    enfant n'est jamais laissé derrière."""
    while True:
        try:
            os.waitpid(pid, 0)
            return
        except ChildProcessError:
            return
        except (KeyboardInterrupt, Interruption):
            continue


def detecter_unite(explicite, systeme, racine, plan, devinee=None):
    """Nomme l'unité dans `plan` (`unite`, `origine_unite`) et rend ses
    propriétés `systemctl show`.

    `devinee` est le `(nom, raison)` que la lecture du profil a déjà tiré
    de `systemd.deviner_unite` : il est repris tel quel, sans second appel
    à systemctl, et l'origine reste `workdir` ou `active`."""
    lanceur = systeme.lanceur
    if explicite:
        plan.unite, plan.origine_unite = explicite, "--service"
    elif devinee:
        plan.unite, plan.origine_unite = devinee
    else:
        try:
            plan.unite, plan.origine_unite = systemd.deviner_unite(racine, lanceur)
        except systemd.ErreurUnite as err:
            if err.candidates and str(err) == "ambiguous":
                raise Refus(
                    N_(
                        "Several Odoo services are possible, choose one"
                        " with --service: {names}"
                    ),
                    names=", ".join(err.candidates),
                )
            raise Refus(N_("No Odoo service found: name it with --service."))
    try:
        props = systemd.lire_proprietes(plan.unite, lanceur=lanceur)
    except systemd.ErreurUnite as err:
        raise Refus(
            N_("Cannot read the service {unit}: {error}"),
            unit=plan.unite,
            error=err,
        )
    if props["LoadState"] in ("", "not-found"):
        raise Refus(N_("Service {unit} not found (systemctl)."), unit=plan.unite)
    return props


def detecter_namespace(plan, props, strict=True):
    """Le LogNamespace= de l'unité dans `plan.namespace`, "" sans
    namespace : le journal de l'unité se lit alors avec `journalctl
    --namespace=`. Un nom que journalctl ne recevrait pas tel quel lève
    `Refus` avec `strict` ; sans, il est écarté : `plan.namespace` reste
    vide et `plan.namespace_ecarte` le garde pour l'affichage.
    `plan.namespace_ecarte` vaut "" dans tous les autres cas."""
    nom = (props.get("LogNamespace") or "").strip()
    plan.namespace = nom
    plan.namespace_ecarte = ""
    if nom and not systemd.namespace_valide(nom):
        if strict:
            raise Refus(
                N_("The service {unit} has an invalid LogNamespace: {name}"),
                unit=plan.unite,
                name=nom,
            )
        plan.namespace = ""
        plan.namespace_ecarte = nom


def detecter_compte_et_dossier(explicite, systeme, plan, props):
    """Compte (`utilisateur`, `courant`, `home`, et `user_unite`, le
    `User=` de l'unité, vide s'il manque), namespace du journal
    (`namespace`, voir `detecter_namespace`), ExecStart, Environment et
    dossier de travail (`wd`) dans `plan`. Le namespace ne sert qu'à lire
    le journal : un nom invalide est écarté sans refus, et la détection
    de l'unité aboutit quand même."""
    detecter_namespace(plan, props, strict=False)
    plan.courant = systeme.utilisateur_courant()
    plan.user_unite = props["User"]
    plan.utilisateur = explicite or props["User"] or plan.courant
    plan.home = systeme.home(plan.utilisateur)
    plan.execstart = systemd.argv_execstart(props["ExecStart"])
    if not plan.execstart:
        raise Refus(N_("The service {unit} has no ExecStart."), unit=plan.unite)
    plan.env_unite = systemd.environnement(props["Environment"])
    plan.wd = systemd.dossier_de_travail(props["WorkingDirectory"], plan.home)
    if not plan.wd and odoo_instance.lance_run_sh(plan.execstart):
        run_sh = [a for a in plan.execstart if os.path.basename(a) == "run.sh"]
        plan.wd = os.path.dirname(run_sh[0])
    if not plan.wd or not os.path.isdir(plan.wd):
        raise Refus(
            N_("The working directory of {unit} is unknown or missing."),
            unit=plan.unite,
        )


def detecter_config(explicite, plan):
    """Le fichier de configuration dans `plan` (`config_path`,
    `origine_config`) ; rend son contenu."""
    try:
        plan.config_path, plan.origine_config = odoo_instance.trouver_config(
            plan.execstart, plan.wd, plan.env_unite, explicite
        )
    except odoo_instance.ErreurDetection:
        raise Refus(N_("No Odoo configuration file found (try --odoo-conf)."))
    try:
        return odoo_instance.lire_config(plan.config_path)
    except OSError:
        raise Refus(N_("Cannot read {path}: run with sudo."), path=plan.config_path)


def detecter_base(explicite, plan, config):
    """La base dans `plan` (`base`, `origine_base`), validée."""
    plan.base, plan.origine_base = odoo_instance.trouver_base(
        explicite, plan.execstart, config
    )
    if not plan.base:
        raise Refus(
            N_(
                "Database not found in the service nor in its configuration:"
                " specify --db."
            )
        )
    if not postgres.nom_valide(plan.base):
        raise Refus(N_("Invalid database name: {database}"), database=plan.base)


def detecter_instance(args, systeme, racine, plan, apres_config=None):
    """Unité, compte, dossier, configuration et base, dans `plan`, depuis
    `args.service`, `args.user`, `args.odoo_conf` et `args.db`, et de
    l'unité déjà devinée par le profil (`args.profil`). Rend la
    configuration lue.

    `apres_config(plan)` est appelée dès que le fichier de configuration
    est connu, avant la base : un fichier que la lecture tolérante rend
    vide y est refusé pour sa vraie cause, pas pour la base qu'il ne
    donne plus."""
    application = getattr(args, "profil", None)
    props = detecter_unite(
        args.service,
        systeme,
        racine,
        plan,
        devinee=getattr(application, "unite_devinee", None),
    )
    detecter_compte_et_dossier(args.user, systeme, plan, props)
    config = detecter_config(args.odoo_conf, plan)
    if apres_config is not None:
        apres_config(plan)
    detecter_base(args.db, plan, config)
    return config


def env_supplementaire(plan):
    """Les variables posées devant la commande, dans cet ordre : HOME de
    passwd, l'Environment de l'unité, puis LD_LIBRARY_PATH préfixé de
    NIX_LD_LIBRARY_PATH quand il existe — psycopg2 en a besoin sous
    NixOS, et seul run.sh le fait de lui-même."""
    supp = {"HOME": plan.home}
    supp.update(plan.env_unite)
    nix = plan.env_unite.get("NIX_LD_LIBRARY_PATH") or os.environ.get(
        "NIX_LD_LIBRARY_PATH", ""
    )
    if nix:
        ld = plan.env_unite.get("LD_LIBRARY_PATH") or os.environ.get(
            "LD_LIBRARY_PATH", ""
        )
        supp["LD_LIBRARY_PATH"] = nix + (":" + ld if ld else "")
    return supp


def prefixe_sudo(utilisateur):
    """Le préfixe qui lance une commande sous `utilisateur` par sudo, sans
    jamais demander de mot de passe (`-n`). sudo remet l'environnement à
    zéro : les variables passent par `env K=V…` après lui."""
    return ["sudo", "-n", "-u", utilisateur, "--"]


def essayer_sudo(plan, systeme):
    """True quand le compte courant, qui n'est ni root ni le compte de
    l'unité, peut lancer une commande sous ce compte par `sudo -n` (une
    règle NOPASSWD) : `setsid -w sudo -n -u COMPTE -- true` réussit. Rien
    n'est demandé au terminal ; root et le compte lui-même rendent False,
    car `runuser` ou l'appel direct leur suffisent.

    La sonde tourne dans sa propre session, sans terminal de contrôle,
    comme le shell d'Odoo (`start_new_session`) : un ticket sudo mis en
    cache, lié au terminal par défaut (`timestamp_type=tty`), ne la fait
    pas réussir, alors qu'il ne servirait pas au shell. `setsid` absent
    rend 127, donc False."""
    if systeme.euid() == 0 or not plan.utilisateur:
        return False
    if plan.utilisateur == plan.courant:
        return False
    code, _sortie = systeme.lanceur(
        ["setsid", "-w"] + prefixe_sudo(plan.utilisateur) + ["true"],
        timeout=15,
    )
    return code == 0


def envelopper(argv, plan, extra=None):
    """`argv` précédé de `env K=V…`, et, quand le compte de l'unité n'est
    pas le compte courant, de `runuser -u COMPTE --` ou, si `plan.par_sudo`
    est vrai (`essayer_sudo`), de `sudo -n -u COMPTE --`. Les valeurs sont
    visibles dans la ligne de commande : jamais de secret ici."""
    supp = env_supplementaire(plan)
    supp.update(extra or {})
    prefixe = []
    if plan.utilisateur and plan.utilisateur != plan.courant:
        if getattr(plan, "par_sudo", False):
            prefixe = prefixe_sudo(plan.utilisateur)
        else:
            prefixe = ["runuser", "-u", plan.utilisateur, "--"]
    return (
        prefixe
        + ["env"]
        + [f"{cle}={valeur}" for cle, valeur in supp.items()]
        + list(argv)
    )


def sans_option_base(argv):
    """`argv` privé de ses options de base — `-d X`, `--database X`,
    `--database=X`, `-dX` —, tout le reste recopié tel quel. Le premier
    élément, le programme lancé, n'est jamais examiné, ni la valeur d'une
    option retirée."""
    garde = list(argv[:1])
    index = 1
    while index < len(argv):
        argument = argv[index]
        if argument in ("-d", "--database"):
            index += 2
            continue
        if argument.startswith("--database=") or (
            argument.startswith("-d") and not argument.startswith("--")
        ):
            index += 1
            continue
        garde.append(argument)
        index += 1
    return garde


def _lanceur_de(argv):
    """(index, nature) du premier lanceur d'Odoo de `argv` : "run.sh", ou
    "odoo" pour odoo-bin, odoo_bin.sh ou un `odoo` rangé dans un dossier
    `bin` ; (None, "") sans lanceur. Une option, ou un mot qui porte une
    espace (le script d'un `bash -c`), n'est jamais un lanceur : la
    commande qu'il cache ne se reconstruit pas."""
    for index, argument in enumerate(argv):
        if argument.startswith("-") or any(c.isspace() for c in argument):
            continue
        nom = os.path.basename(argument)
        if nom == "run.sh":
            return index, "run.sh"
        if nom in ("odoo-bin", "odoo_bin.sh") or (
            nom == "odoo" and os.path.basename(os.path.dirname(argument)) == "bin"
        ):
            return index, "odoo"
    return None, ""


def _refus_shell(plan):
    return Refus(
        N_(
            "Cannot build an Odoo shell from the ExecStart of {unit}: it"
            " names no run.sh, odoo-bin or odoo_bin.sh."
        ),
        unit=plan.unite,
    )


def programme_shell(plan):
    """Le fichier que lance `commande_shell`, en chemin absolu : le
    `odoo_bin.sh` du dossier de travail derrière run.sh, sinon le lanceur
    de l'ExecStart, relatif au dossier de travail. Lève Refus comme
    `commande_shell`."""
    index, nature = _lanceur_de(plan.execstart)
    if index is None:
        raise _refus_shell(plan)
    if nature == "run.sh":
        return os.path.join(plan.wd, "odoo_bin.sh")
    return os.path.join(plan.wd, plan.execstart[index])


def commande_shell(plan):
    """La commande d'un `odoo shell` sur `plan.base`, construite à partir
    de l'ExecStart de l'unité et lancée sous son compte (`envelopper`,
    `ODOO_RC` compris) ; le dossier de travail de l'unité est celui où
    elle se lance.

    Les options de l'unité sont gardées — un `--addons-path` passé par
    l'unité donne au shell les mêmes modules que le serveur —, sa base
    retirée (`sans_option_base`). Derrière run.sh, le shell passe par le
    `./odoo_bin.sh` que run.sh lance lui-même, sous le même interpréteur,
    et les options propres à run.sh (`OPTIONS_RUN_SH`) sont retirées ;
    sinon `shell` suit le lanceur, et remplace la sous-commande que
    l'unité y aurait mise (`server`), comme Odoo la cherche : juste après
    le lanceur, ou après un premier `--addons-path=`. Suivent `-c` (le
    fichier de la détection), `-d` et `OPTIONS_SHELL`. Lève Refus quand
    l'ExecStart ne nomme aucun lanceur."""
    argv = sans_option_base(plan.execstart)
    index, nature = _lanceur_de(argv)
    if index is None:
        raise _refus_shell(plan)
    reste = argv[index + 1 :]
    if nature == "run.sh":
        programme = (argv[:index] or ["bash"]) + ["./odoo_bin.sh", "shell"]
        reste = [a for a in reste if a not in OPTIONS_RUN_SH]
    else:
        programme = argv[: index + 1] + ["shell"]
        if reste and not reste[0].startswith("-"):
            reste = reste[1:]
        elif (
            len(reste) > 1
            and reste[0].startswith("--addons-path=")
            and not reste[1].startswith("-")
        ):
            reste = reste[:1] + reste[2:]
    commande = (
        programme
        + reste
        + ["-c", plan.config_path, "-d", plan.base]
        + list(OPTIONS_SHELL)
    )
    return envelopper(commande, plan, {"ODOO_RC": plan.config_path})


def lire_bilan(sortie, debut, fin):
    """L'objet JSON écrit entre les sentinelles `debut` et `fin` dans la
    sortie d'un shell d'Odoo, ou None : sentinelle absente, JSON invalide
    ou autre chose qu'un objet. Ce qu'Odoo écrit autour est ignoré."""
    if debut not in sortie or fin not in sortie:
        return None
    morceau = sortie.split(debut, 1)[1].split(fin, 1)[0]
    try:
        donnees = json.loads(morceau.strip())
    except ValueError:
        return None
    return donnees if isinstance(donnees, dict) else None


def types_argparse(t):
    """Les convertisseurs argparse communs, messages traduits par `t` :
    `unite`, `base`, `utilisateur`, `secondes` (entier ≥ 1), `entier`
    (entier ≥ 0)."""

    def unite(valeur):
        try:
            return systemd.nom_unite(valeur)
        except ValueError:
            raise argparse.ArgumentTypeError(
                t("invalid service name: {name}").format(name=valeur)
            )

    def base(valeur):
        if not postgres.nom_valide(valeur):
            raise argparse.ArgumentTypeError(
                t("Invalid database name: {database}").format(database=valeur)
            )
        return valeur

    def utilisateur(valeur):
        if RE_UTILISATEUR.fullmatch(valeur) is None:
            raise argparse.ArgumentTypeError(
                t("invalid user name: {name}").format(name=valeur)
            )
        return valeur

    def secondes(valeur):
        try:
            nombre = int(valeur)
        except ValueError:
            nombre = 0
        if nombre < 1:
            raise argparse.ArgumentTypeError(
                t("expected an integer >= 1: {value}").format(value=valeur)
            )
        return nombre

    def entier(valeur):
        try:
            nombre = int(valeur)
        except ValueError:
            nombre = -1
        if nombre < 0:
            raise argparse.ArgumentTypeError(
                t("expected an integer >= 0: {value}").format(value=valeur)
            )
        return nombre

    return types.SimpleNamespace(
        unite=unite,
        base=base,
        utilisateur=utilisateur,
        secondes=secondes,
        entier=entier,
    )
