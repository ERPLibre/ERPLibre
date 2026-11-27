#!/usr/bin/env python3
# © 2026 TechnoLibre (http://www.technolibre.ca)
# License AGPL-3.0 or later (http://www.gnu.org/licenses/agpl)

"""Valider le fichier de configuration d'une instance Odoo, sans la
démarrer.

Le fichier est celui de `--file`, sinon celui que lit l'unité systemd
(`--service`, sinon l'unité dont le WorkingDirectory est ce checkout,
sinon la seule active), trouvé comme le fait `update_module.py`. Il est
relu comme Odoo le lira au prochain démarrage (`lib_ops/odoo_conf.py`) :
clés et sections répétées, lignes hors section ou sans `=`, commentaire
après une valeur, valeurs refusées par les conversions d'optparse,
limites de mémoire écrites en Mo plutôt qu'en octets, limite douce
au-dessus de la dure, limites du processus gevent, anciens noms.

Les types suivent la version d'Odoo : `--odoo-version`, sinon le
`.odoo-version` du dossier de l'unité (ou du dossier du fichier avec
`--file`), sinon un chemin `odooNN.0` de la ligne de commande de l'unité ;
inconnue, seuls les types communs aux versions 12 à 18 sont vérifiés. Les
conseils de workers et de mémoire suivent `--cpus` et `--memory-mb`,
sinon ce poste.

Lecture seule sans `--preload` ni `--trim` : le fichier n'est jamais
modifié, Odoo n'est jamais lancé. La valeur d'une clé qui ressemble à un
secret n'est jamais citée.

Écrire l'addons_path et les modules server-wide
-----------------------------------------------
- `--preload` ajoute `erplibre_preload_statics` à `server_wide_modules`,
  `base` et `web` gardés en tête : le processus maître d'Odoo 16+ bâtit
  alors une seule fois la liste des dossiers `static/` de l'addons_path,
  avant de lancer ses workers, qui en héritent. Le module doit se
  trouver dans un dossier de l'addons_path ; refus avant Odoo 16, où il
  ne fait rien, et quand l'unité passe `--load`, qui l'emporte sur le
  fichier.
- `--trim` retire de l'addons_path les dossiers qui ne portent aucun
  module installé (`lib_ops/addons_path.py`), lus en lecture seule dans
  les bases de l'instance comme le fait `health_check.py` : jamais un
  dossier absent, ni celui de `base`, de `web`, d'un module server-wide
  ou du module de préchargement. Refus quand les modules installés ne se
  lisent pas, quand un module installé n'est dans aucun dossier, quand
  l'unité passe `--addons-path`, et avec `--file` (aucune base à lire).

Les deux veulent un fichier sans erreur, en UTF-8 strict. Le nouveau texte
est relu comme Odoo le lira : seules les lignes de ces clés changent (une
clé indentée compte), et toute autre clé doit garder sa valeur. La
simulation est le défaut : les changements sont listés, puis, au
terminal, une question décide de l'écriture ; `--yes` la saute,
`--dry-run` n'écrit jamais, et sans terminal rien n'est écrit sans
`--yes`. Un fichier en lien symbolique s'écrit à sa cible. Avant
d'écrire, le fichier est copié en `<fichier>.bak-AAAAMMJJ-HHMMSS` (mêmes
droits), un nom neuf qui ne suit jamais un lien ; le nouveau texte
remplace l'ancien d'un coup (`os.replace`), propriétaire et droits
gardés, et un fichier modifié depuis sa lecture n'est pas écrasé. Odoo
lit le changement à son prochain démarrage (`update_module.py
--restart-only`). `--preload`, `--trim` et `--yes` ne viennent jamais du
profil.

Le groupe `odoo_conf` du profil de l'instance (`lib_ops/profil.py`) donne
`cpus`, `memory_mb` et `verbose` ; la ligne de commande gagne toujours.
`--file`, `--service`, `--odoo-version`, `--json`, `--dry-run` et les
options d'écriture n'en viennent jamais.

Sortie : une ligne par constat, puis le bilan. `--json` rend des clés
stables, en anglais, jamais traduites.

Codes de sortie : 0 aucune erreur (les avertissements sont listés), et
avec `--preload` ou `--trim` le fichier écrit, déjà à jour ou laissé tel
quel faute d'accord ; 1 au moins une erreur — Odoo refuserait le fichier
ou ne pourrait pas servir avec lui, et rien n'est écrit ; 2 la
vérification ou l'écriture n'a pas pu se faire (usage, détection, fichier
ou base illisible, fichier non inscriptible : conseil sudo) ; 3 écriture
refusée pour une raison que sudo ne change pas (version d'Odoo, `--load`
ou `--addons-path` de l'unité, addons_path, fichier modifié ou pas en
UTF-8) : rien n'est écrit ; 130 interrompu.

Bibliothèque standard seulement, sans syntaxe postérieure à Python 3.7 :
le programme se lance aussi par le python3 d'un serveur de production.
"""

from __future__ import annotations

import argparse
import datetime
import json
import os
import sys
import types

sys.path.append(os.path.normpath(os.path.join(os.path.dirname(__file__), "..", "..")))

from script.database import odoo_backup  # noqa: E402
from script.lib_ops import (  # noqa: E402
    addons_path,
    odoo_conf,
    odoo_instance,
    profil,
    report,
    service,
    systemd,
)
from script.odoo import health_check  # noqa: E402

try:
    from script.todo.todo_i18n import t
except Exception:  # pragma: no cover - repli si i18n indisponible

    def t(key: str) -> str:
        return key


RACINE = os.path.normpath(
    os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "..")
)

CODE_OK = 0
CODE_ERREUR = 1
CODE_REFUS = 2
# Un refus d'écrire qu'aucun compte ne lève : sudo n'y change rien.
CODE_REFUS_ECRITURE = 3
CODE_INTERROMPU = 130

# Groupe des réglages de cet outil dans un profil de production.
GROUPE = "odoo_conf"

N_ = service.N_
Refus = service.Refus


class RefusEcriture(Refus):
    """Un refus d'écrire qui tient au fichier, à l'unité ou à la version
    d'Odoo, et non aux droits du compte : il sort en
    CODE_REFUS_ECRITURE, que l'appelant ne relance pas sous sudo."""


def code_refus(err):
    """Le code de sortie du refus `err`."""
    return CODE_REFUS_ECRITURE if isinstance(err, RefusEcriture) else CODE_REFUS


class Systeme(service.SystemeBase):
    """Les effets de bord : systemctl (`lanceur`, hérité), psql
    (`requete`), les ressources de ce poste, le terminal (`interactif`,
    `confirmer`) et l'horloge du nom de la copie. Un test en dérive une
    classe."""

    def __init__(self, verbeux=False, interactif=None):
        super().__init__(verbeux=verbeux)
        self.interactif = (
            sys.stdin.isatty() and sys.stdout.isatty()
            if interactif is None
            else interactif
        )

    def ressources(self):
        """(processeurs, mémoire en Mo) de ce poste, None si illisible."""
        return odoo_conf.ressources_hote()

    def requete(self, argv, env, delai=odoo_backup.DELAI_REQUETE):
        """Une commande psql (`odoo_backup.interroger`) : (code, stdout,
        stderr), comme `odoo_backup.Systeme.requete`."""
        return odoo_backup.Systeme.requete(self, argv, env, delai)

    def confirmer(self, question):
        """Oui sur o/oui/y/yes ; non sur toute autre réponse, sur la fin
        de l'entrée et sur Ctrl-C."""
        try:
            reponse = input(question)
        except (EOFError, KeyboardInterrupt):
            return False
        return reponse.strip().lower() in ("o", "oui", "y", "yes")

    def horodatage(self):
        return datetime.datetime.now().strftime("%Y%m%d-%H%M%S")


def detecter(args, systeme):
    """(chemin, version, unité, plan) du fichier à valider ; `plan` porte
    l'unité détectée (compte, dossier, ExecStart), None avec `--file`.
    Lève Refus sur ce qui manque."""
    if args.file:
        chemin = os.path.abspath(args.file)
        version = args.odoo_version or odoo_conf.version_du_dossier(
            os.path.dirname(chemin)
        )
        return chemin, version, "", None
    application = getattr(args, "profil", None)
    plan = types.SimpleNamespace()
    props = service.detecter_unite(
        args.service,
        systeme,
        RACINE,
        plan,
        devinee=getattr(application, "unite_devinee", None),
    )
    service.detecter_compte_et_dossier(None, systeme, plan, props)
    try:
        chemin, _origine = odoo_instance.trouver_config(
            plan.execstart, plan.wd, plan.env_unite
        )
    except odoo_instance.ErreurDetection:
        raise Refus(N_("No Odoo configuration file found (try --file)."))
    version = args.odoo_version or odoo_conf.version_instance(plan.wd, plan.execstart)
    plan.config_path = chemin
    return chemin, version, plan.unite, plan


def lire(chemin, version, cpus, memoire):
    """La `Verification` du fichier ; Refus s'il ne se lit pas (conseil
    sudo pour un refus de permission)."""
    try:
        return odoo_conf.verifier(chemin, version, cpus, memoire)
    except PermissionError:
        raise Refus(N_("Cannot read {path}: run with sudo."), path=chemin)
    except OSError as err:
        raise Refus(
            N_("Cannot read {path}: {error}"),
            path=chemin,
            error=err.strerror or err,
        )


def ecrire_texte(rapport, verification, unite, cpus, memoire, application=None):
    """Le titre, le profil lu, le fichier visé, puis un constat par ligne
    et le bilan."""
    rapport.texte(
        "{} — {}".format(
            t("Odoo configuration check"),
            datetime.datetime.now().strftime("%Y-%m-%d %H:%M"),
        )
    )
    if application is not None:
        profil.afficher(application, rapport, t)
    fichier = verification.chemin
    if unite:
        fichier = t("{path} (unit {unit})").format(path=fichier, unit=unite)
    rapport.champ(t("File"), fichier)
    rapport.champ(
        t("Odoo version"),
        str(verification.version) if verification.version else t("unknown"),
    )
    if cpus and memoire:
        rapport.champ(
            t("This machine"),
            t("{cpus} CPU, {memory} MB").format(cpus=cpus, memory=memoire),
        )
    for constat in verification.constats:
        texte = constat.decrire(t)
        if constat.niveau == odoo_conf.ERREUR:
            rapport.fail(texte)
        elif constat.niveau == odoo_conf.AVERTISSEMENT:
            rapport.attn(texte)
        else:
            rapport.detail("ℹ " + texte)
    compte = verification.compter()
    rapport.texte()
    if verification.refuse:
        rapport.fail(
            t(
                "{count} error(s): Odoo refuses this file at its next start,"
                " or cannot serve with it."
            ).format(count=compte[odoo_conf.ERREUR])
        )
    else:
        rapport.ok(
            t("No error: Odoo reads this file ({warnings} warning(s)).").format(
                warnings=compte[odoo_conf.AVERTISSEMENT]
            )
        )


def resume_json(
    verification,
    unite,
    cpus,
    memoire,
    code,
    application=None,
    modification=None,
):
    """Le résumé JSON, clés stables en anglais ; `changes` avec
    `--preload` ou `--trim`."""
    resume = {"tool": "odoo_conf_check", "service": unite or None}
    resume.update(verification.json())
    resume["host"] = {"cpus": cpus, "memory_mb": memoire}
    if modification is not None:
        resume["changes"] = modification.json()
    resume["exit_code"] = code
    bloc = application.json() if application is not None else None
    if bloc is not None:
        resume["profile"] = bloc
    return resume


# --- Écriture de l'addons_path et des modules server-wide ------------------


class Modification:
    """Ce que `--preload` et `--trim` changent dans un fichier : l'analyse
    de l'addons_path, le texte lu et le nouveau, les dossiers retirés et
    les modules server-wide avant et après (`apres` None quand ils ne
    changent pas), `valeurs` des clés changées. `copie` et `ecrit` sont
    posés par `ecrire`."""

    def __init__(self, chemin, analyse, texte, nouveau, retires, avant, apres):
        self.chemin = chemin
        self.analyse = analyse
        self.texte = texte
        self.nouveau = nouveau
        self.retires = retires
        self.avant = avant
        self.apres = apres
        self.bases = []
        self.copie = None
        self.ecrit = False
        # Les clés que le nouveau texte change, et leur nouvelle valeur.
        self.valeurs = {}

    @property
    def change(self):
        return self.nouveau != self.texte

    def json(self):
        resume = {"addons_path": self.analyse.json()}
        resume["addons_path"]["databases"] = list(self.bases)
        resume.update(
            removed_paths=[d.chemin for d in self.retires],
            server_wide_before=self.avant,
            server_wide_after=self.apres,
            changed=self.change,
            written=self.ecrit,
            backup=self.copie,
        )
        return resume


def preparer_modification(args, chemin, version, plan, systeme):
    """La `Modification` de `--preload` et `--trim` sur le fichier
    `chemin`, déjà validé sans erreur. Lève Refus sur tout ce qui
    empêche d'écrire juste : rien n'est écrit ici. Le fichier doit se
    décoder en UTF-8 strict : un octet invalide, remplacé à la lecture,
    serait réécrit autrement, et une valeur comme un mot de passe
    changerait sans qu'aucune ligne visée ne la touche."""
    try:
        with open(chemin, "rb") as fichier:
            brut = fichier.read()
    except OSError as err:
        raise Refus(
            N_("Cannot read {path}: {error}"),
            path=chemin,
            error=err.strerror or err,
        )
    try:
        texte = brut.decode("utf-8")
    except UnicodeDecodeError:
        raise RefusEcriture(
            N_(
                "{path} is not valid UTF-8: rewriting it would change the"
                " bytes that do not decode. Nothing was written."
            ),
            path=chemin,
        )
    config = odoo_instance.lire_config(chemin)
    execstart = plan.execstart if plan is not None else []
    dossier = plan.wd if plan is not None else os.path.dirname(chemin)
    valeur, origine_dossiers = addons_path.addons_path_effectif(execstart, config)
    modules_sw, origine_sw = addons_path.server_wide(execstart, config)
    module = addons_path.PRECHARGEMENT
    if args.preload:
        if origine_sw == "argv":
            raise RefusEcriture(
                N_(
                    "The unit passes --load, which wins over"
                    " server_wide_modules of {path}: add {module} to its"
                    " --load instead. Nothing was written."
                ),
                path=chemin,
                module=module,
            )
        if version is not None and version < addons_path.VERSION_PRECHARGEMENT:
            raise RefusEcriture(
                N_(
                    "{module} lists the static folders of Odoo 16 and later;"
                    " Odoo {version} has none to list. Nothing was"
                    " written."
                ),
                module=module,
                version=version,
            )
    installes, bases = None, []
    if args.trim:
        if origine_dossiers == "argv":
            raise RefusEcriture(
                N_(
                    "The unit passes --addons-path, which wins over"
                    " addons_path of {path}: trim it in the unit instead."
                    " Nothing was written."
                ),
                path=chemin,
            )
        if not addons_path.liste(valeur):
            raise RefusEcriture(
                N_("No addons_path in {path}: nothing to trim."), path=chemin
            )
        installes, bases, raison = health_check.lire_installes(plan, config, systeme)
        if installes is None:
            gabarit, valeurs = raison
            raise Refus(
                N_(
                    "Installed modules not read ({reason}): addons_path is"
                    " never trimmed blind. Nothing was written."
                ),
                reason=t(gabarit).format(**valeurs),
            )
    analyse = addons_path.analyser(valeur, dossier, installes, modules_sw)
    if args.trim and analyse.manquants:
        raise RefusEcriture(
            N_(
                "Installed module(s) found in no addons_path directory:"
                " {names}. addons_path is never trimmed blind. Nothing was"
                " written."
            ),
            names=", ".join(analyse.manquants[:20]),
        )
    if args.preload and analyse.dossier_prechargement is None:
        raise RefusEcriture(
            N_(
                "{module} is in no addons_path directory of {path}: add the"
                " directory of ERPLibre_erplibre_addons first, or Odoo"
                " could not load it. Nothing was written."
            ),
            module=module,
            path=chemin,
        )
    nouveau = texte
    valeurs = {}
    retires = list(analyse.inutiles) if args.trim else []
    if retires:
        if not analyse.gardes:
            raise RefusEcriture(
                N_(
                    "--trim would leave addons_path empty in {path}. Nothing"
                    " was written."
                ),
                path=chemin,
            )
        valeurs["addons_path"] = ",".join(d.brut for d in analyse.gardes)
        nouveau = addons_path.remplacer_cle(
            nouveau, "addons_path", valeurs["addons_path"]
        )
    apres = None
    if args.preload and not analyse.prechargement_actif:
        apres = addons_path.server_wide_avec_prechargement(modules_sw)
        valeurs["server_wide_modules"] = ",".join(apres)
        nouveau = addons_path.remplacer_cle(
            nouveau, "server_wide_modules", valeurs["server_wide_modules"]
        )
    modification = Modification(
        chemin, analyse, texte, nouveau, retires, modules_sw, apres
    )
    modification.bases = bases
    modification.valeurs = valeurs
    return modification


def ecrire(modification, version, systeme):
    """Écrit le nouveau texte dans le fichier que vise `modification.chemin`,
    lien symbolique résolu (`modification.chemin` devient ce fichier) :
    copie `.bak-<horodatage>` d'abord (mêmes octets, droits et dates, même
    propriétaire sous root), puis un fichier temporaire du même dossier,
    aux droits et au propriétaire de l'original, qui le remplace d'un
    coup.

    Le nouveau texte est relu comme Odoo le lira : refusé par Odoo, ou
    lisant une autre valeur que l'ancien pour une clé que la modification
    ne vise pas, il n'est pas écrit.

    Le dossier peut appartenir à un autre compte que celui qui écrit
    (root sur le checkout du compte de service) : tout passe par un
    descripteur du dossier, la copie et le fichier temporaire sont créés
    neufs (O_EXCL, jamais à travers un lien), et leurs droits et
    propriétaire se posent sur leur descripteur, jamais par leur nom. Un
    nom de copie déjà pris refuse.

    Lève Refus quand le fichier a changé depuis sa lecture, sur un refus
    du nouveau texte, ou sur une écriture impossible (conseil sudo) ;
    l'original reste alors tel quel."""
    chemin = os.path.realpath(modification.chemin)
    relu = odoo_conf.verifier_texte(modification.nouveau, version)
    if relu.refuse:
        raise RefusEcriture(
            N_("The new text of {path} would be refused by Odoo. Nothing was written."),
            path=chemin,
        )
    attendues = dict(odoo_conf.verifier_texte(modification.texte).valeurs)
    attendues.update(modification.valeurs)
    if relu.valeurs != attendues:
        raise RefusEcriture(
            N_(
                "The new text of {path} would change other keys than"
                " addons_path and server_wide_modules. Nothing was"
                " written."
            ),
            path=chemin,
        )
    dossier, nom = os.path.split(chemin)
    try:
        dfd = os.open(dossier, os.O_RDONLY | os.O_DIRECTORY | os.O_CLOEXEC)
        try:
            _remplacer(dfd, dossier, nom, modification, systeme)
        finally:
            os.close(dfd)
    except PermissionError:
        raise Refus(N_("Cannot write {path}: run with sudo."), path=chemin)
    except OSError as err:
        raise Refus(
            N_("Cannot write {path}: {error}"),
            path=chemin,
            error=err.strerror or err,
        )
    modification.chemin = chemin
    modification.ecrit = True


def _remplacer(dfd, dossier, nom, modification, systeme):
    """Le remplacement de `nom` dans le dossier ouvert `dfd`, copie
    d'abord ; voir `ecrire`. OSError remonte."""
    fd = os.open(nom, os.O_RDONLY | os.O_NOFOLLOW | os.O_CLOEXEC, dir_fd=dfd)
    with os.fdopen(fd, "rb") as entree:
        etat = os.fstat(entree.fileno())
        brut = entree.read()
    if brut != modification.texte.encode("utf-8"):
        raise RefusEcriture(
            N_("{path} changed since it was read. Nothing was written: run again."),
            path=os.path.join(dossier, nom),
        )
    copie = "{}.bak-{}".format(nom, systeme.horodatage())
    try:
        _creer(dfd, copie, brut, etat, dates=True)
    except FileExistsError:
        raise RefusEcriture(
            N_(
                "{backup} already exists: the copy is never written over"
                " an existing name. Nothing was written."
            ),
            backup=os.path.join(dossier, copie),
        )
    modification.copie = os.path.join(dossier, copie)
    temporaire = ".odoo_conf_check-" + os.urandom(8).hex()
    _creer(dfd, temporaire, modification.nouveau.encode("utf-8"), etat)
    try:
        os.replace(temporaire, nom, src_dir_fd=dfd, dst_dir_fd=dfd)
    except BaseException:
        try:
            os.unlink(temporaire, dir_fd=dfd)
        except OSError:
            pass
        raise


def _creer(dfd, nom, contenu, etat, dates=False):
    """Crée `nom`, neuf, dans le dossier ouvert `dfd` (O_EXCL et
    O_NOFOLLOW : un nom déjà pris, lien compris, lève FileExistsError sans
    rien suivre), lisible du seul compte qui écrit tant qu'il se remplit ;
    y écrit `contenu`, puis lui donne, par son descripteur, le
    propriétaire (sous root) et les droits de `etat`, et ses dates avec
    `dates`. Un échec après la création retire le fichier."""
    drapeaux = os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW | os.O_CLOEXEC
    fd = os.open(nom, drapeaux, 0o600, dir_fd=dfd)
    try:
        with os.fdopen(fd, "wb") as sortie:
            sortie.write(contenu)
            sortie.flush()
            _proprietaire(sortie.fileno(), etat)
            os.fchmod(sortie.fileno(), etat.st_mode & 0o7777)
            if dates:
                os.utime(sortie.fileno(), ns=(etat.st_atime_ns, etat.st_mtime_ns))
            os.fsync(sortie.fileno())
    except BaseException:
        try:
            os.unlink(nom, dir_fd=dfd)
        except OSError:
            pass
        raise


def _proprietaire(fd, etat):
    """Rend au fichier ouvert `fd` le propriétaire de `etat` quand ce
    compte peut le faire (root) ; ne lève pas sinon : le fichier reste au
    compte qui écrit, qui est déjà celui de l'original."""
    if (etat.st_uid, etat.st_gid) == (os.geteuid(), os.getegid()):
        return
    try:
        os.fchown(fd, etat.st_uid, etat.st_gid)
    except OSError:
        pass


def ecrire_modification(rapport, modification):
    """L'analyse de l'addons_path, puis chaque changement prévu."""
    analyse = modification.analyse
    rapport.texte()
    rapport.champ(
        t("addons_path"),
        t("{paths} directories, {modules} modules").format(
            paths=len(analyse.dossiers), modules=analyse.modules
        ),
    )
    if analyse.installes is not None:
        rapport.champ(
            t("Installed modules"),
            t("{count} (databases: {databases})").format(
                count=len(analyse.installes),
                databases=", ".join(modification.bases) or "—",
            ),
        )
    for dossier in modification.retires:
        rapport.detail(
            "− "
            + t("{path} ({count} module(s), none installed)").format(
                path=dossier.chemin, count=len(dossier.modules)
            )
        )
    if modification.apres is not None:
        rapport.detail(
            "server_wide_modules: {} → {}".format(
                ",".join(modification.avant), ",".join(modification.apres)
            )
        )
    if not modification.change:
        rapport.ok(
            t("{path} is already up to date: nothing to write.").format(
                path=modification.chemin
            )
        )


def appliquer(args, modification, version, systeme, rapport):
    """La simulation, la question ou l'écriture de `modification`, selon
    `--dry-run`, `--yes` et le terminal. `rapport` None (JSON) : aucune
    question, rien n'est écrit sans `--yes`."""
    if not modification.change:
        return
    if args.dry_run:
        if rapport is not None:
            rapport.texte(t("Simulation: nothing was written."))
        return
    if not args.yes:
        if rapport is None or not systeme.interactif:
            if rapport is not None:
                rapport.attn(t("Not written: confirm on a terminal, or give --yes."))
            return
        question = t("Write {path}? A copy {path}.bak-… is made first. [y/N] ").format(
            path=modification.chemin
        )
        if not systeme.confirmer(question):
            rapport.texte(t("Nothing was written."))
            return
    ecrire(modification, version, systeme)
    if rapport is not None:
        rapport.ok(
            t("Written: {path} (copy: {backup}).").format(
                path=modification.chemin, backup=modification.copie
            )
        )
        rapport.texte(
            t(
                "Odoo reads it at its next start:"
                " script/odoo/update_module.py --restart-only"
            )
        )


# --- Programme -------------------------------------------------------------

TYPES = service.types_argparse(t)


def _type_version(valeur):
    version = odoo_conf.version_majeure(valeur)
    if version is None:
        raise argparse.ArgumentTypeError(
            t("expected an Odoo version from 12 to 18: {value}").format(value=valeur)
        )
    return version


def construire_parseur():
    """Le parser seul, aides dans la langue courante : ni analyse, ni
    effet de bord."""
    parser = argparse.ArgumentParser(
        description=t(
            "Check an Odoo configuration file the way Odoo reads it at its"
            " next start: repeated keys, comments after a value, types,"
            " memory limits; workers and memory advice. Read-only."
        )
    )
    parser.add_argument(
        "--file",
        metavar="PATH",
        help=t("Configuration file to check; default: the one the systemd unit reads."),
    )
    parser.add_argument(
        "--service",
        type=TYPES.unite,
        help=t(
            "systemd unit; default: the unit whose WorkingDirectory is this"
            " checkout, else the only active one."
        ),
    )
    parser.add_argument(
        "--odoo-version",
        type=_type_version,
        metavar="VERSION",
        help=t(
            "Odoo version whose types apply (12 to 18); default: the"
            " .odoo-version of the unit's directory, or of the file's"
            " directory."
        ),
    )
    parser.add_argument(
        "--cpus",
        type=TYPES.secondes,
        metavar="N",
        help=t("Processors for the workers advice; default: those of this machine."),
    )
    parser.add_argument(
        "--memory-mb",
        type=TYPES.secondes,
        metavar="MB",
        help=t(
            "Memory in MB for the workers and memory advice; default: that"
            " of this machine."
        ),
    )
    parser.add_argument(
        "--json",
        action="store_true",
        help=t("Print the summary as JSON (untranslated keys)."),
    )
    parser.add_argument(
        "-v",
        "--verbose",
        action="store_true",
        help=t("Show each system command on stderr."),
    )
    parser.add_argument(
        "--preload",
        action="store_true",
        help=t(
            "Add erplibre_preload_statics to server_wide_modules: Odoo 16+"
            " lists the static folders once, before its workers start."
            " Writes the file (copy .bak first, asks on the terminal)."
        ),
    )
    parser.add_argument(
        "--trim",
        action="store_true",
        help=t(
            "Remove from addons_path the directories that hold no installed"
            " module, read in the databases of the unit. Writes the file"
            " (copy .bak first, asks on the terminal)."
        ),
    )
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help=t("With --preload or --trim: list the changes, write nothing."),
    )
    parser.add_argument(
        "--yes",
        action="store_true",
        help=t("With --preload or --trim: write without asking on the terminal."),
    )
    return parser


def valider(parser, args):
    """Les contrôles d'après analyse, profil déjà posé ; un refus sort par
    `parser.error` (code 2)."""
    if args.file and args.service:
        parser.error(t("--service cannot be combined with --file."))
    if args.trim and args.file:
        parser.error(
            t("--trim reads the installed modules through the unit: not with --file.")
        )
    if args.yes and not (args.preload or args.trim):
        parser.error(t("--yes goes with --preload or --trim."))


def analyser(argv=None, lanceur=None):
    """Les arguments, profil appliqué (`args.profil`). Avec `--file`,
    l'unité n'est pas devinée : seul `--profile` donne un profil."""
    parser = construire_parseur()
    args, _application = profil.analyser(
        parser,
        argv,
        GROUPE,
        t,
        RACINE,
        lanceur=lanceur,
        utilise_service=profil.outil(GROUPE).avec_service,
    )
    valider(parser, args)
    return args


def _refuser(args, flux, err):
    message = err.message(t)
    code = code_refus(err)
    if args.json:
        resume = {
            "tool": "odoo_conf_check",
            "exit_code": code,
            "error": message,
        }
        bloc = getattr(args, "profil", None)
        bloc = bloc.json() if bloc is not None else None
        if bloc is not None:
            resume["profile"] = bloc
        print(json.dumps(resume, ensure_ascii=False), file=flux)
    print(f"❌ {message}", file=sys.stderr)
    return code


def executer(args, systeme, flux):
    application = getattr(args, "profil", None)
    try:
        chemin, version, unite, plan = detecter(args, systeme)
        cpus, memoire = systeme.ressources()
        cpus = args.cpus or cpus
        memoire = args.memory_mb or memoire
        verification = lire(chemin, version, cpus, memoire)
    except Refus as err:
        return _refuser(args, flux, err)
    code = CODE_ERREUR if verification.refuse else CODE_OK
    modification = None
    ecriture = (args.preload or args.trim) and not verification.refuse
    if ecriture:
        try:
            modification = preparer_modification(args, chemin, version, plan, systeme)
        except Refus as err:
            return _refuser(args, flux, err)
    if args.json:
        if application is not None:
            avertir = report.Rapport(flux=sys.stderr)
            for ligne in application.avertissements(t):
                avertir.attn(ligne)
        if modification is not None and args.yes and not args.dry_run:
            try:
                appliquer(args, modification, version, systeme, None)
            except Refus as err:
                return _refuser(args, flux, err)
        print(
            json.dumps(
                resume_json(
                    verification,
                    unite,
                    cpus,
                    memoire,
                    code,
                    application,
                    modification,
                ),
                ensure_ascii=False,
                indent=2,
            ),
            file=flux,
        )
        return code
    rapport = report.Rapport(flux=flux)
    ecrire_texte(rapport, verification, unite, cpus, memoire, application)
    if (args.preload or args.trim) and verification.refuse:
        rapport.fail(
            t(
                "--preload and --trim write a file without error only: fix"
                " it first. Nothing was written."
            )
        )
    if modification is not None:
        ecrire_modification(rapport, modification)
        try:
            appliquer(args, modification, version, systeme, rapport)
        except Refus as err:
            rapport.fail(err.message(t))
            return code_refus(err)
    return code


def main(argv=None, systeme=None, flux=None):
    # Le système réel se construit après l'analyse (`--verbose`) : la
    # devinette du profil passe alors par `systemd.lancer`.
    args = analyser(argv, lanceur=systeme.lanceur if systeme else systemd.lancer)
    systeme = systeme or Systeme(verbeux=args.verbose)
    flux = flux or sys.stdout
    try:
        return executer(args, systeme, flux)
    except KeyboardInterrupt:
        print(t("Interrupted."), file=sys.stderr)
        return CODE_INTERROMPU


if __name__ == "__main__":
    sys.exit(main())
