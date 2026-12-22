# -*- coding: utf-8 -*-
# © 2026 TechnoLibre (http://www.technolibre.ca)
# License AGPL-3.0 or later (http://www.gnu.org/licenses/agpl)
"""Aucun courriel envoyé, aucune relève, aucune sauvegarde, aucune tâche
planifiée, dans un processus Odoo d'une migration.

Armé par sitecustomize.py quand la variable GUARD_ENV vaut « 1 » : le
pilote de migration la pose pour toute la migration, et chaque processus
Python qu'il lance — run.sh, odoo_bin.sh, shells, OpenUpgrade, serveurs des
tests et du rapport — l'hérite. Rien ne dépend donc de la ligne de commande
de chaque appel.

Les méthodes sont remplacées sur leur classe de DÉFINITION, au moment où
Odoo importe le fichier : le registre bâtit ses classes en héritant de
celles-ci, et une surcharge d'un autre module qui appelle super() aboutit
au remplacement. Une surcharge qui n'appelle pas super(), ou un envoi par
smtplib direct, y échappe : la coupure du réseau couvre ce cas.

Ce que chaque remplacement fait :

  mail.mail.send, _send    rien ; les courriels restent « outgoing », la
                           file est intacte pour la mise en ligne. send()
                           est visé aussi : il ouvre la connexion SMTP
                           AVANT _send, et son refus marquerait tout le
                           lot « exception »
  ir.mail_server           send_email et connect lèvent l'erreur d'envoi
                           d'Odoo (MailDeliveryException) : jamais de faux
                           succès
  fetchmail.server         fetch_mail ne relève rien
  db.backup (auto_backup)  action_backup, action_backup_all et cleanup ne
                           font rien
  ir.cron                  _process_jobs et method_direct_trigger ne
                           lancent rien ; en Odoo 8 et 9, que le fil des
                           tâches appelle directement, _acquire_job rend
                           False, « rien à prendre », qui clôt sa boucle

Les chemins des modules visés changent avec la version : « openerp » en
Odoo 8 et 9, les modèles du cœur sous base/ir/ jusqu'à Odoo 11, sous
base/models/ ensuite. TARGETS les nomme tous.

Le chercheur d'import parle les deux protocoles : find_spec pour Python 3,
find_module et load_module (PEP 302) pour Python 2.7, celui d'Odoo 8 à 10,
qui appelle find_module sur chaque chercheur à chaque import.

Chaque blocage s'ajoute, en une ligne JSON, au fichier que nomme
JOURNAL_ENV ; l'import d'Odoo y écrit une ligne « armed » par processus,
qui prouve que le verrou était en place.
"""

import json
import logging
import os
import sys
import time

_logger = logging.getLogger("erplibre.outbound_guard")

GUARD_ENV = "ERPLIBRE_OUTBOUND_GUARD"
# Le paquet d'Odoo : « openerp » en 8 et 9, « odoo » ensuite. Son import
# écrit la ligne « armed ».
ROOTS = ("odoo", "openerp")
JOURNAL_ENV = "ERPLIBRE_OUTBOUND_JOURNAL"

# {module importé: [(nom de méthode, fabrique du remplacement)]}.
TARGETS = {}
_deja = set()


def active():
    return os.environ.get(GUARD_ENV) == "1"


def journal(event, **details):
    """Une ligne JSON dans le journal ; rien si la variable manque. Une
    écriture qui échoue ne fait jamais tomber le processus."""
    chemin = os.environ.get(JOURNAL_ENV)
    if not chemin:
        return
    ligne = dict(details, event=event, pid=os.getpid(), time=time.time())
    try:
        with open(chemin, "a") as fh:
            fh.write(json.dumps(ligne, default=str) + "\n")
    except Exception:  # pragma: no cover - journal en lecture seule
        pass


def _base(self):
    """Le nom de la base d'un enregistrement ou d'une classe, si lisible."""
    try:
        return self.env.cr.dbname
    except Exception:
        return ""


def _ids(self):
    try:
        return list(self.ids)[:50]
    except Exception:
        return []


def no_mail_send(original):
    def _send(self, *args, **kwargs):
        ids = _ids(self)
        journal("mail_blocked", db=_base(self), ids=ids)
        _logger.warning(
            "outbound guard: %s mail.mail kept outgoing, not sent", len(ids)
        )
        return True

    return _send


def _delivery_error():
    for nom in (
        "odoo.addons.base.models.ir_mail_server",
        "odoo.addons.base.ir.ir_mail_server",
        "openerp.addons.base.ir.ir_mail_server",
    ):
        module = sys.modules.get(nom)
        if module is not None and hasattr(module, "MailDeliveryException"):
            return module.MailDeliveryException
    return Exception


def refuse_smtp(original):
    def refus(self, *args, **kwargs):
        journal("smtp_blocked", db=_base(self), method=original.__name__)
        erreur = _delivery_error()
        message = "Outbound mail blocked during the migration (ERPLibre)"
        # Odoo 12 : except_orm, deux arguments (titre, valeur).
        try:
            exc = erreur(message)
        except TypeError:
            exc = erreur("Mail Delivery Failed", message)
        raise exc

    return refus


def no_op(evenement):
    def fabrique(original):
        def rien(self, *args, **kwargs):
            journal(evenement, db=_base(self), method=original.__name__)
            _logger.warning(
                "outbound guard: %s blocked during the migration",
                original.__name__,
            )
            return True

        return rien

    return fabrique


def no_cron(original):
    """_process_jobs est une méthode de classe : le premier argument est le
    nom de la base. Un seul enregistrement par base et par processus, le
    fil des tâches rappelle cette méthode chaque minute."""

    def rien(cls, *args, **kwargs):
        base = args[0] if args else kwargs.get("db_name", "")
        if ("cron", base) not in _deja:
            _deja.add(("cron", base))
            journal("cron_blocked", db=base)
        return True

    return rien


def no_cron_job(original):
    """_acquire_job d'Odoo 8 et 9, méthode de classe que le fil des tâches
    rappelle tant qu'elle rend vrai : False dit « rien à prendre » et clôt
    sa boucle. Un enregistrement par base et par processus."""

    def rien(cls, *args, **kwargs):
        base = args[0] if args else kwargs.get("db_name", "")
        if ("cron", base) not in _deja:
            _deja.add(("cron", base))
            journal("cron_blocked", db=base)
        return False

    return rien


_MAIL = [("send", no_mail_send), ("_send", no_mail_send)]
_SMTP = [("send_email", refuse_smtp), ("connect", refuse_smtp)]
_FETCH = [("fetch_mail", no_op("fetchmail_blocked"))]
_CRON = [
    ("_process_jobs", no_cron),
    ("method_direct_trigger", no_op("cron_blocked")),
]
_CRON_8 = [
    ("_acquire_job", no_cron_job),
    ("method_direct_trigger", no_op("cron_blocked")),
]

TARGETS.update(
    {
        # Odoo 8 et 9.
        "openerp.addons.mail.mail_mail": _MAIL,
        "openerp.addons.mail.models.mail_mail": _MAIL,
        "openerp.addons.base.ir.ir_mail_server": _SMTP,
        "openerp.addons.fetchmail.fetchmail": _FETCH,
        "openerp.addons.base.ir.ir_cron": _CRON_8,
        # Odoo 10 et 11 : le cœur range ses modèles sous base/ir/.
        "odoo.addons.base.ir.ir_mail_server": _SMTP,
        "odoo.addons.base.ir.ir_cron": _CRON,
        # Odoo 10 et suivants.
        "odoo.addons.mail.models.mail_mail": _MAIL,
        "odoo.addons.fetchmail.models.fetchmail": _FETCH,
        "odoo.addons.auto_backup.models.db_backup": [
            ("action_backup", no_op("backup_blocked")),
            ("action_backup_all", no_op("backup_blocked")),
            ("cleanup", no_op("backup_blocked")),
        ],
        # Odoo 12 et suivants : base/models/. fetchmail entre dans mail en 16.
        "odoo.addons.base.models.ir_mail_server": _SMTP,
        "odoo.addons.base.models.ir_cron": _CRON,
        "odoo.addons.mail.models.fetchmail": _FETCH,
    }
)


def patch(module):
    """Remplace, dans module, chaque méthode visée sur la classe qui la
    DÉFINIT ; rend les noms remplacés."""
    remplaces = []
    for nom_methode, fabrique in TARGETS.get(module.__name__, ()):
        for valeur in list(vars(module).values()):
            if not isinstance(valeur, type):
                continue
            if valeur.__module__ != module.__name__:
                continue
            brut = valeur.__dict__.get(nom_methode)
            if brut is None:
                continue
            if isinstance(brut, classmethod):
                nouveau = classmethod(fabrique(brut.__func__))
            else:
                nouveau = fabrique(brut)
                # L'API d'Odoo lit ces attributs de décoration.
                for attribut in ("_api", "__name__", "__doc__"):
                    if hasattr(brut, attribut):
                        try:
                            setattr(nouveau, attribut, getattr(brut, attribut))
                        except Exception:
                            pass
            setattr(valeur, nom_methode, nouveau)
            remplaces.append("%s.%s" % (valeur.__name__, nom_methode))
    if remplaces:
        journal("patched", module=module.__name__, methods=remplaces)
    return remplaces


class _Chargeur(object):
    """Enveloppe d'un chargeur : exécute le module, puis le corrige."""

    def __init__(self, chargeur):
        self._chargeur = chargeur

    def create_module(self, spec):
        return self._chargeur.create_module(spec)

    def exec_module(self, module):
        self._chargeur.exec_module(module)
        _arme(module)

    def __getattr__(self, nom):
        return getattr(self._chargeur, nom)


def _arme(module):
    """Ce qui suit l'import d'un module visé : la ligne « armed » au
    premier import du paquet d'Odoo, puis le remplacement des méthodes."""
    if module.__name__ in ROOTS and ("armed", 0) not in _deja:
        _deja.add(("armed", 0))
        journal("armed", argv=sys.argv[:6])
    patch(module)


# Les noms en cours de chargement par load_module (Python 2) : le
# chercheur s'efface pour eux, et l'import ordinaire les trouve.
_en_cours = set()


class _Chercheur(object):
    """Un chercheur d'import qui enveloppe le chargeur des modules visés,
    et d'« odoo » pour la ligne « armed »."""

    def find_spec(self, fullname, path=None, target=None):
        if fullname not in ROOTS and fullname not in TARGETS:
            return None
        for chercheur in sys.meta_path:
            if chercheur is self or not hasattr(chercheur, "find_spec"):
                continue
            spec = chercheur.find_spec(fullname, path, target)
            if spec is not None:
                if spec.loader is not None and hasattr(spec.loader, "exec_module"):
                    spec.loader = _Chargeur(spec.loader)
                return spec
        return None

    def find_module(self, fullname, path=None):
        """Python 2 : rend ce chercheur comme chargeur d'un module visé,
        None pour tout autre nom — l'import ordinaire le prend alors."""
        if fullname not in ROOTS and fullname not in TARGETS:
            return None
        if fullname in _en_cours:
            return None
        return self

    def load_module(self, fullname):
        """Python 2 : importe fullname par l'import ordinaire, ce
        chercheur effacé pour ce nom, puis le corrige."""
        if fullname in sys.modules:
            return sys.modules[fullname]
        import importlib

        _en_cours.add(fullname)
        try:
            module = importlib.import_module(fullname)
        finally:
            _en_cours.discard(fullname)
        _arme(module)
        return module


def install():
    """Arme le verrou dans ce processus ; rien si la variable est absente."""
    if not active():
        return False
    if not any(isinstance(c, _Chercheur) for c in sys.meta_path):
        sys.meta_path.insert(0, _Chercheur())
    # Un module déjà importé (rare : sitecustomize passe avant Odoo) est
    # corrigé sur place.
    for nom in list(TARGETS):
        if nom in sys.modules:
            patch(sys.modules[nom])
    return True
