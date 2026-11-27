#!/usr/bin/env python3
# © 2026 TechnoLibre (http://www.technolibre.ca)
# License AGPL-3.0 or later (http://www.gnu.org/licenses/agpl)
"""Le menu Production : opérer une instance servie par systemd sur ce poste.

Ce mixin ne fait que poser les questions et lancer les outils qui portent
toute la logique : `script/odoo/update_module.py` (mise à jour),
`script/database/odoo_backup.py` (sauvegarde, état, restauration d'essai,
restauration dans une nouvelle base), `script/database/orphan_tables.py`
(tables qu'aucun modèle installé ne réclame : liste, export puis
suppression),
`script/systemd/install_backup_timer.py` (sauvegarde planifiée),
`script/systemd/install_warmup_unit.py` (préchauffage profond après chaque
démarrage d'Odoo), `script/systemd/install_health_timer.py` (santé
périodique de l'instance, ou de l'hôte Proxmox VE),
`script/odoo/log_check.py` (journal d'Odoo), `script/odoo/mail_retry.py`
(courriels en échec d'envoi), `script/odoo/health_check.py` (santé de
l'instance ou d'une URL publique), `script/odoo/warmup_http.py --deep`
(préchauffage du cache), `script/odoo/odoo_conf_check.py` (validation du
fichier de configuration) et `script/proxmox/host_perf_audit.py` (audit de
performance de ce poste, en lecture seule). Le menu n'en duplique rien :
ce qui se fait depuis ici se fait aussi bien en ligne de commande.

La racine nomme l'instance visée et son profil, puis ouvre un sous-menu
par thème ; les réglages vivent dans `ops_settings.py`. Chaque commande
est construite par `_ops_commande` : `--service` quand l'outil vise une
unité, `--profile <chemin absolu>` quand le profil existe, puis les
arguments du geste. todo ne développe pas le profil : l'outil l'applique
et la simulation montre les valeurs qui en viennent.

Tout ce qui écrit passe par deux temps :

1. la simulation (`--dry-run`), lancée sous le compte courant, montre ce
   qui a été détecté et les commandes exactes ;
2. après confirmation seulement, l'exécution réelle sous `sudo`, par
   `todo_journal.lancer_au_terminal` : le terminal reste celui du
   programme, ce qui permet à sudo de demander son mot de passe et au
   programme de poser sa question quand on l'interrompt par Ctrl-C ; la
   commande et son code vont au journal de session. L'exécution réelle
   porte `--profile-sha256` : l'outil refuse un profil modifié depuis la
   simulation.

La relance seule, la liste des applications et le retrait des modules
sans code passent par `update_module.py` et ces deux temps aussi ; la
lecture de l'activité de la base (`--check-activity`) ne fait que lire. Le
retrait n'est jamais confirmé d'avance : l'exécution réelle, sans
`--yes`, liste les modules puis demande au terminal. La relance avec
PostgreSQL non plus : l'outil liste les bases qui ont des sessions et
demande au terminal. La mise à jour depuis une archive zip et celle avec
retour git sauvegardent toujours : un échec y remet le code et restaure
la base.

Le déployeur du préchauffage simule sans option : la simulation est
l'outil seul, et l'exécution réelle porte `--apply --yes` (la question est
posée par le menu) ; la clé d'API du profil lui arrive par `--credential`.
Celui de la santé périodique suit les mêmes deux temps, sans secret ;
sur un hôte Proxmox VE, le menu demande d'abord sa cible, et `--host` y
vise l'hôte plutôt que l'instance.

Une simulation qui refuse (code non nul) arrête là : il n'y a rien à
confirmer. L'état des sauvegardes, le journal d'Odoo, la liste des
courriels en échec, la santé de l'instance locale, le préchauffage et la
validation d'odoo.conf, qui n'écrivent rien dans l'instance, se lancent
directement, sans confirmation ni sudo ; quand le compte courant ne peut
pas lire ce qu'il faut (code 2), la même commande sous sudo est proposée.
Le préchargement des dossiers statiques et la réduction de l'addons_path
(`odoo_conf_check.py --preload`, `--trim`) écrivent odoo.conf : la
simulation, reprise sous sudo sur accord quand le compte courant ne lit
pas le fichier ou la base, puis l'exécution réelle sous sudo sans
`--yes` — l'outil copie le fichier et redemande au terminal. L'export puis
la suppression d'une table orpheline suit les mêmes temps : l'outil y fait
taper le nom de la table.
Le préchauffage d'une URL publique ne lit rien sur ce poste : sudo n'y est
jamais proposé. Une adresse de connexion (`--connect-to`) se tape pour la
santé et le préchauffage d'une URL ; celle du profil est proposée.
La validation d'un fichier tapé ne vise aucune unité. La santé d'une
URL publique ne lit rien sur ce poste : son code 2 est une URL refusée, et
sudo n'est jamais proposé.

Un secret du profil (référence KeePass) arrive à l'outil par le chemin
d'un fichier 0600 d'un tmpfs, jamais par sa valeur : le bloc
`fichiers_secrets` englobe toutes les tentatives d'un geste, reprise sous
sudo comprise, et retire le fichier à sa sortie.

L'audit de performance se lance sans sudo ni capture, avec un délai égal
à la durée demandée plus une marge ; le menu Proxmox réutilise les mêmes
méthodes pour l'envoyer à l'hôte retenu par ssh, le fichier sur stdin.
Ses modes (`MODES_AUDIT`) passent par les mêmes méthodes : la santé sans
mesure propose sudo, l'intérieur des invités, la latence des E/S et le
retrait du fichier d'état l'exigent (sur accord, sinon rien n'est lancé),
et l'état brut, qui décrit l'hôte, est rangé comme le rapport JSON dans un
fichier 0600 sous `private/production/audit/`, jamais ailleurs dans le
dépôt. Les réglages réversibles (`--apply`) exigent root aussi et partent
sans `--yes` : l'audit affiche la liste des changements avec leurs valeurs
actuelles — la simulation — puis pose lui-même l'unique question au
terminal, avant d'écrire son script d'annulation.

`log_check --since-last` retient sa position dans un dossier de root : le
menu propose sudo d'avance quand ce dossier n'est pas inscriptible, sinon
chaque lecture repartirait des dernières 24 h. Le diagnostic des
courriels (`log_check --with-db`) lit la base sous le compte de l'unité :
sudo y est aussi proposé d'avance, hors root. `--by-hour` reçoit un
`--timeout` qui suit le nombre de jours lus. Le renvoi des courriels
passe par sudo SANS capture : le menu de sélection de `mail_retry` a
besoin du terminal ; l'envoi espacé (`--interval`) ou immédiat
(`--send-now`) se choisit avant. La vue d'ensemble des courriels
(`--all-databases`, `--sent`) ne fait que lire.
"""

import contextlib
import datetime
import os
import shlex
import subprocess
import sys

import click

from script.execute import execute as execution
from script.lib_ops import credentials, profil, systemd
from script.todo import ops_settings, todo_journal
from script.todo.system_menu import affichable, entier
from script.todo.todo_i18n import t

# Présent sur un hôte Proxmox VE seulement : la santé périodique y demande
# alors sa cible (l'instance ou l'hôte).
DOSSIER_PVE = "/etc/pve"
# Le dossier d'état par défaut de log_check.py, quand le profil n'en donne
# pas.
ETAT_LOG_CHECK = "/var/lib/erplibre-logcheck"
# L'audit de performance, en chemin absolu : il est ouvert pour être envoyé
# sur le stdin de ssh, et lancé tel quel en local.
HOST_PERF_AUDIT_RELATIF = os.path.join("script", "proxmox", "host_perf_audit.py")
HOST_PERF_AUDIT = os.path.join(
    os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))),
    HOST_PERF_AUDIT_RELATIF,
)
# Le nombre de courriels envoyés que liste la vue d'ensemble par défaut,
# et l'intervalle proposé pour un renvoi espacé quand le profil n'en donne
# pas.
ENVOYES_MENU = 20
INTERVALLE_MENU = 30
# Durée de l'audit sans profil ni saisie, celle de host_perf_audit.py.
DUREE_AUDIT_S = 60
# Au-delà de la durée mesurée : les commandes lancées une fois (zpool, zfs,
# smartctl, chacune bornée à 20 s) et le rapport.
MARGE_AUDIT_S = 300
# Après un Ctrl-C, le temps laissé à l'audit local pour écrire son rapport.
ATTENTE_RAPPORT_S = 60
# Les modes de l'audit lancés depuis les menus : (options de l'audit, durée
# demandée, extension du fichier qui reçoit la sortie standard ou None,
# root : "exige" refuse sans sudo, "propose" le demande, None n'en dit
# rien que le conseil).
MODES_AUDIT = {
    "audit": ((), True, None, None),
    "json": (("--json",), True, "json", None),
    "health": (("--health",), False, None, "propose"),
    "raw": (("--raw-state",), False, "md", None),
    "inside": (("--inside",), True, None, "exige"),
    "io_latency": (("--io-latency",), True, None, "exige"),
    "remove_state": (("--remove-state",), False, None, "exige"),
    "apply": (("--apply",), True, None, "exige"),
}
# Délai d'un mode sans mesure (santé, état brut) : smartctl de chaque
# disque, journal du noyau, commandes de lecture bornées une à une.
DELAI_SANS_MESURE_S = 600
# Ajouté au délai de `--inside` : le script de chaque invité et les
# compteurs PostgreSQL, bornés par l'audit à 900 s.
DELAI_INTERIEUR_S = 900
# Ajouté au délai de `--apply` : le temps de lire la liste et de répondre
# à la question de l'audit, que le délai ne doit pas couper.
DELAI_APPLICATION_S = 900

# Les `dest` dont la valeur venue du profil est rappelée dans la question
# d'un geste qui écrit : elles décident de ce qui est supprimé, copié
# ailleurs ou tu. `log_keep_days` règle la purge des journaux de mise à
# jour qui suit chaque exécution ; `rollback` décide qu'un échec remet le
# code et restaure la base.
A_RAPPELER = (
    "keep_daily",
    "keep_weekly",
    "keep_monthly",
    "keep_recent_days",
    "copy_to",
    "ignore_error",
    "log_keep_days",
    "rollback",
)


def joindre(argv):
    return " ".join(shlex.quote(a) for a in argv)


def _option_valeur(argv, option):
    """La valeur qui suit `option` dans `argv`, ou None."""
    if option in argv[:-1]:
        return argv[argv.index(option) + 1]
    return None


def _empreinte(commande):
    """Le sha256 du profil que `commande` passe par `--profile`, ou ""."""
    chemin = _option_valeur(commande, "--profile")
    return profil.empreinte_fichier(chemin) if chemin else ""


def _entier_positif(valeur):
    """`valeur` quand c'est un entier ≥ 1 (booléen exclu), sinon None."""
    if isinstance(valeur, bool) or not isinstance(valeur, int):
        return None
    return valeur if valeur >= 1 else None


def _a_des_secrets(groupe):
    """Vrai quand l'outil `groupe` lit un secret, le sien ou celui d'un
    autre groupe par un alias (`profil.secrets_du_groupe`)."""
    return bool(profil.secrets_du_groupe(groupe))


class OpsMenuMixin:
    """Menu Production. Voir l'en-tête du fichier pour sa frontière."""

    # -- Menus -----------------------------------------------------------

    def prompt_execute_production(self):
        # Un todo tué au milieu d'un geste a pu laisser un fichier de
        # secret : retiré sans message.
        ops_settings.purger_secrets_restants()
        while True:
            print(self._ops_entete())
            choices = [
                {"section": t("Instance")},
                {
                    "prompt_description": t("Choose the instance - {service}").format(
                        service=self._ops_service() or "—"
                    )
                },
                {"section": t("Operate")},
                {"prompt_description": t("Update - modules of the instance")},
                {
                    "prompt_description": t(
                        "Backups - now, status, restore, orphan tables"
                    )
                },
                {
                    "prompt_description": t(
                        "Journal and mail - Odoo errors, failed outgoing mail"
                    )
                },
                {"prompt_description": t("Health and warm-up")},
                {"prompt_description": t("Host audit - performance, read-only")},
                {"section": t("Configure")},
                {"prompt_description": t("systemd timers")},
                {"prompt_description": t("Settings - every option of every tool")},
            ]
            status = click.prompt(self.fill_help_info(choices))
            print()
            if status == "0":
                return False
            elif status == "1":
                self._ops_choisir_instance()
            elif status == "2":
                self._ops_menu_update()
            elif status == "3":
                self._ops_menu_backups()
            elif status == "4":
                self._ops_menu_journal_mail()
            elif status == "5":
                self._ops_menu_health()
            elif status == "6":
                self._ops_menu_host_audit()
            elif status == "7":
                self._ops_menu_timers()
            elif status == "8":
                self._ops_menu_settings()
            else:
                print(t("Command not found !"))

    def _ops_menu_update(self):
        choices = [
            {
                "prompt_description": t(
                    "Update modules - simulate, confirm, then run with sudo"
                )
            },
            {"prompt_description": t("Simulate only - show what an update would do")},
            {
                "prompt_description": t(
                    "Restart only - same guards, no update and no backup;"
                    " simulate, confirm, then run with sudo"
                )
            },
            {
                "prompt_description": t(
                    "Update the apps list - Odoo keeps running; simulate,"
                    " confirm, then run with sudo"
                )
            },
            {
                "prompt_description": t(
                    "Remove the modules without code from the apps list -"
                    " simulate, confirm, back up, then choose with sudo"
                )
            },
            {
                "prompt_description": t(
                    "Restart Odoo and PostgreSQL - every database loses its"
                    " sessions; simulate, confirm, then choose with sudo"
                )
            },
            {
                "prompt_description": t(
                    "Update from a zip archive - tar copy, code and database"
                    " put back on failure; simulate, confirm, then run with"
                    " sudo"
                )
            },
            {
                "prompt_description": t(
                    "Update with git rollback - commits noted, code and"
                    " database put back on failure; simulate, confirm, then"
                    " run with sudo"
                )
            },
            {
                "prompt_description": t(
                    "Check site activity - what an update waits for before"
                    " stopping Odoo; read-only"
                )
            },
        ]
        help_info = self.fill_help_info(choices)
        while True:
            status = click.prompt(help_info)
            print()
            if status == "0":
                return False
            elif status == "1":
                self._ops_update_modules()
            elif status == "2":
                self._ops_simulate_modules()
            elif status == "3":
                self._ops_restart_only()
            elif status == "4":
                self._ops_update_list()
            elif status == "5":
                self._ops_remove_missing()
            elif status == "6":
                self._ops_restart_postgresql()
            elif status == "7":
                self._ops_update_zip()
            elif status == "8":
                self._ops_update_git_rollback()
            elif status == "9":
                self._ops_check_activity()
            else:
                print(t("Command not found !"))

    def _ops_menu_backups(self):
        choices = [
            {"section": t("Now")},
            {
                "prompt_description": t(
                    "Verified backup now - simulate, confirm, then run with sudo"
                )
            },
            {
                "prompt_description": t(
                    "Backup status - age of the last successful backup"
                )
            },
            {"section": t("Restore")},
            {
                "prompt_description": t(
                    "Test restore of the latest backup - temporary database,"
                    " dropped afterwards"
                )
            },
            {
                "prompt_description": t(
                    "Restore a backup into a new database - simulate,"
                    " confirm, then run with sudo"
                )
            },
            {
                "prompt_description": t(
                    "Test restore of a backup file - .zip, or .tar.xz of the older tool"
                )
            },
            {"section": t("Database maintenance")},
            {
                "prompt_description": t(
                    "Orphan tables - tables no installed model owns, copied"
                    " by every backup; read-only"
                )
            },
            {
                "prompt_description": t(
                    "Export then drop an orphan table - simulate, confirm,"
                    " then type its name with sudo"
                )
            },
        ]
        help_info = self.fill_help_info(choices)
        while True:
            status = click.prompt(help_info)
            print()
            if status == "0":
                return False
            elif status == "1":
                self._ops_backup_now()
            elif status == "2":
                self._ops_backup_status()
            elif status == "3":
                self._ops_test_restore()
            elif status == "4":
                self._ops_restore_new_database()
            elif status == "5":
                self._ops_test_restore_file()
            elif status == "6":
                self._ops_orphan_tables()
            elif status == "7":
                self._ops_orphan_drop()
            else:
                print(t("Command not found !"))

    def _ops_menu_journal_mail(self):
        choices = [
            {"section": t("Odoo journal")},
            {
                "prompt_description": t(
                    "Odoo journal: errors since the last check - read-only"
                )
            },
            {
                "prompt_description": t(
                    "Odoo journal: errors of the last N hours - read-only"
                )
            },
            {
                "prompt_description": t(
                    "Odoo journal: hourly report - errors per hour over N days"
                )
            },
            {"section": t("Outgoing mail")},
            {
                "prompt_description": t(
                    "Failed outgoing mail: list - read-only, addresses masked"
                )
            },
            {
                "prompt_description": t(
                    "Failed outgoing mail: retry - confirm, then choose with sudo"
                )
            },
            {"section": t("Diagnosis")},
            {
                "prompt_description": t(
                    "Odoo journal: errors only, last N hours - no summary,"
                    " noise nor ACL refusals"
                )
            },
            {
                "prompt_description": t(
                    "Mail diagnosis: journal and database - outgoing servers,"
                    " mails by state; read-only, with sudo"
                )
            },
            {
                "prompt_description": t(
                    "Outgoing mail overview: every database and recently sent"
                    " - read-only, addresses masked"
                )
            },
        ]
        help_info = self.fill_help_info(choices)
        while True:
            status = click.prompt(help_info)
            print()
            if status == "0":
                return False
            elif status == "1":
                self._ops_log_since_last()
            elif status == "2":
                self._ops_log_last_hours()
            elif status == "3":
                self._ops_log_hourly()
            elif status == "4":
                self._ops_mail_list()
            elif status == "5":
                self._ops_mail_retry()
            elif status == "6":
                self._ops_log_errors_only()
            elif status == "7":
                self._ops_log_with_db()
            elif status == "8":
                self._ops_mail_overview()
            else:
                print(t("Command not found !"))

    def _ops_menu_health(self):
        choices = [
            {
                "prompt_description": t(
                    "Health check of this instance (local) - read-only"
                )
            },
            {
                "prompt_description": t(
                    "Health check of a public URL - TLS, redirect, database"
                    " manager, optional mail DNS"
                )
            },
            {
                "prompt_description": t(
                    "Warm up the cache (deep) - public pages and asset bundles"
                )
            },
            {
                "prompt_description": t(
                    "Validate odoo.conf - as Odoo reads it at its next start, read-only"
                )
            },
            {
                "prompt_description": t(
                    "Warm up a public URL (deep) - optional connection"
                    " address, workers behind it"
                )
            },
            {
                "prompt_description": t(
                    "Preload the static folders - adds"
                    " erplibre_preload_statics to server_wide_modules;"
                    " simulate, confirm, then write with sudo"
                )
            },
            {
                "prompt_description": t(
                    "Trim addons_path - removes the directories without any"
                    " installed module; simulate, confirm, then write with"
                    " sudo"
                )
            },
            {
                "prompt_description": t(
                    "Health check with the asset bundles (local) - each"
                    " bundle cited by the login page must answer"
                )
            },
        ]
        help_info = self.fill_help_info(choices)
        while True:
            status = click.prompt(help_info)
            print()
            if status == "0":
                return False
            elif status == "1":
                self._ops_health_local()
            elif status == "2":
                self._ops_health_url()
            elif status == "3":
                self._ops_warmup_deep()
            elif status == "4":
                self._ops_odoo_conf_check()
            elif status == "5":
                self._ops_warmup_url()
            elif status == "6":
                self._ops_odoo_conf_preload()
            elif status == "7":
                self._ops_odoo_conf_trim()
            elif status == "8":
                self._ops_health_assets()
            else:
                print(t("Command not found !"))

    def _ops_menu_host_audit(self):
        choices = [
            {
                "prompt_description": t(
                    "Host performance audit of this machine - read-only"
                )
            },
            {
                "prompt_description": t(
                    "Audit settings of this machine - duration, interval, guests"
                )
            },
            {
                "prompt_description": t(
                    "JSON report of the host audit of this machine - saved to a file"
                )
            },
            {
                "prompt_description": t(
                    "Quick health check of this machine - no measurement"
                )
            },
            {
                "prompt_description": t(
                    "Raw state of this machine - saved to a private file"
                )
            },
            {"prompt_description": t("Audit with the checks inside the guests - root")},
            {"prompt_description": t("Audit with the I/O latency per process - root")},
            {
                "prompt_description": t(
                    "Remove the audit state file of this machine - root"
                )
            },
            {
                "prompt_description": t(
                    "Apply the reversible tunings of the audit - list,"
                    " confirm, undo script, root"
                )
            },
        ]
        help_info = self.fill_help_info(choices)
        while True:
            status = click.prompt(help_info)
            print()
            if status == "0":
                return False
            elif status == "1":
                self._ops_perf_audit()
            elif status == "2":
                self._ops_settings_host_local()
            elif status == "3":
                self._ops_perf_audit_json()
            elif status == "4":
                self._ops_perf_health()
            elif status == "5":
                self._ops_perf_raw_state()
            elif status == "6":
                self._ops_perf_inside()
            elif status == "7":
                self._ops_perf_io_latency()
            elif status == "8":
                self._ops_perf_remove_state()
            elif status == "9":
                self._ops_perf_apply()
            else:
                print(t("Command not found !"))

    def _ops_menu_timers(self):
        choices = [
            {
                "prompt_description": t(
                    "Timers of this instance - read-only, credentials"
                )
            },
            {
                "prompt_description": t(
                    "Install or update the scheduled backup - simulate,"
                    " confirm, then run with sudo"
                )
            },
            {"prompt_description": t("Remove the scheduled backup - backups are kept")},
            {
                "prompt_description": t(
                    "Install or update the warm-up after each start -"
                    " simulate, confirm, then run with sudo"
                )
            },
            {
                "prompt_description": t(
                    "Remove the warm-up after each start - Odoo is not touched"
                )
            },
            {
                "prompt_description": t(
                    "Install or update the scheduled health check - of the"
                    " instance, or of this Proxmox VE host; simulate,"
                    " confirm, then run with sudo"
                )
            },
            {
                "prompt_description": t(
                    "Remove the scheduled health check - Odoo is not touched"
                )
            },
        ]
        help_info = self.fill_help_info(choices)
        while True:
            status = click.prompt(help_info)
            print()
            if status == "0":
                return False
            elif status == "1":
                self._ops_timers_status()
            elif status == "2":
                self._ops_backup_timer_install()
            elif status == "3":
                self._ops_backup_timer_remove()
            elif status == "4":
                self._ops_warmup_unit_install()
            elif status == "5":
                self._ops_warmup_unit_remove()
            elif status == "6":
                self._ops_health_timer_install()
            elif status == "7":
                self._ops_health_timer_remove()
            else:
                print(t("Command not found !"))

    def _ops_menu_settings(self):
        choices = [
            {
                "section": t("Profile of {service}").format(
                    service=self._ops_service() or "—"
                )
            },
            {"prompt_description": t("Edit the settings")},
            {
                "prompt_description": t(
                    "Show the profile - value, default, origin, excluded options"
                )
            },
            {"prompt_description": t("Check the profile with this checkout's tools")},
            {"prompt_description": t("Secrets in KeePass")},
            {"prompt_description": t("Delete the profile")},
            {"section": t("This host")},
            {
                "prompt_description": t(
                    "Host audit settings - this machine or the Proxmox host"
                )
            },
        ]
        help_info = self.fill_help_info(choices)
        while True:
            status = click.prompt(help_info)
            print()
            if status == "0":
                return False
            elif status == "1":
                self._ops_settings_edit()
            elif status == "2":
                self._ops_settings_show()
            elif status == "3":
                self._ops_settings_check()
            elif status == "4":
                self._ops_settings_secrets()
            elif status == "5":
                self._ops_settings_delete()
            elif status == "6":
                self._ops_settings_host()
            else:
                print(t("Command not found !"))

    # -- Lancements ------------------------------------------------------

    def _ops_afficher_profil(self, groupe):
        """Imprime « Profile: --keep-daily 10, … » quand le profil donne
        des valeurs à l'outil `groupe`."""
        ligne = self._ops_ligne_profil(groupe)
        if ligne:
            print(f"  {ligne}")

    def _ops_secrets(self, groupe, args, forme="option"):
        """`_ops_fichiers_secrets` pour un outil qui déclare des secrets ;
        un bloc vide sinon, sans lire le profil une seconde fois."""
        if _a_des_secrets(groupe):
            return self._ops_fichiers_secrets(groupe, args, forme=forme)
        return contextlib.nullcontext(ops_settings.SecretsFournis())

    def _ops_simuler(self, commande):
        """Lance `commande --dry-run` par `exec_command_live`, annoncée une
        seule fois ici ; rend son code."""
        simulation = joindre(commande + ["--dry-run"])
        print(f"\n{t('Will execute:')} {simulation}")
        return self.execute.exec_command_live(
            simulation, source_erplibre=False, announce=False
        )

    @staticmethod
    def _ops_au_terminal(argv):
        """Lance `argv` par `todo_journal.lancer_au_terminal`, sans
        capture ; rend son code, ou None quand il ne démarre pas."""
        print(f"\n{t('Will execute:')} {joindre(argv)}")
        try:
            return todo_journal.lancer_au_terminal(argv).returncode
        except (OSError, subprocess.SubprocessError) as err:
            print(f"  ✗ {t('Could not start it:')} {err}")
            return None

    def _ops_defaut(self, groupe, dest):
        """Le défaut de l'option `dest` de l'outil `groupe`."""
        parser = ops_settings.construire_parseurs((groupe,))[groupe]
        for action in parser._actions:
            if action.dest == dest:
                return action.default
        return None

    def _ops_question(self, groupe, question, args):
        """La question d'un geste qui écrit, précédée du service et de la
        base visés, des valeurs du profil qui décident de ce qui est
        supprimé, copié ou tu (un motif `ignore_error` par ligne), et d'un
        avertissement quand l'unité fait tourner un autre checkout."""
        service = self._ops_service()
        base = _option_valeur(args, "--db") or self._ops_valeur(groupe, "db")
        lignes = [
            t("Instance: {service} · database: {database}").format(
                service=affichable(service or "—"),
                database=affichable(base) if base else t("(detected)"),
            )
        ]
        lu = self._ops_document()
        doc = lu.doc if lu else {}
        parser = ops_settings.construire_parseurs((groupe,))[groupe]
        tapees = ops_settings.presents_de(parser, args)
        for champ in profil.champs(parser, groupe) + profil.alias(parser, groupe):
            dest = champ.action.dest
            if dest not in A_RAPPELER or dest in tapees:
                continue
            brut = (doc.get(champ.groupe) or {}).get(champ.cle)
            if brut is None:
                continue
            for valeur in brut if isinstance(brut, list) else [brut]:
                lignes.append(
                    f"  {champ.option} {ops_settings.formater(valeur)} ({t('profile')})"
                )
        alerte = self._ops_alerte_checkout(service)
        if alerte:
            lignes.append(alerte)
        lignes.append(question)
        return "\n".join(lignes)

    def _ops_lancer(
        self,
        groupe,
        args,
        question,
        simulation_seule=False,
        forme="option",
        avec_secrets=True,
    ):
        """Simulation (`--dry-run`), confirmation, puis exécution réelle
        sous sudo par `lancer_au_terminal`, avec `--profile-sha256` quand
        un profil est lu. Rend True si l'exécution réelle a été lancée.
        Les valeurs saisies sont transmises telles quelles : l'outil les
        valide et refuse avant d'agir. Les secrets du profil passent par
        un fichier temporaire, sous la forme `forme` de
        `fichiers_secrets` ; `avec_secrets` faux n'en lit aucun, pour un
        geste qui ne s'en sert pas."""
        commande = self._ops_commande(groupe, args)
        # L'empreinte est prise avant la simulation : un profil modifié
        # ensuite fait refuser l'exécution réelle.
        empreinte = _empreinte(commande)
        self._ops_afficher_profil(groupe)
        if self._ops_simuler(commande) != 0:
            print(f"  ✗ {t('The simulation refused: nothing was done.')}")
            return False
        if simulation_seule:
            return False
        if forme == "credential" and not self._ops_controle_credentials(groupe):
            return False
        if not click.confirm(self._ops_question(groupe, question, args)):
            return False
        secrets = (
            self._ops_secrets(groupe, args, forme=forme)
            if avec_secrets
            else contextlib.nullcontext(ops_settings.SecretsFournis())
        )
        with secrets as fournis:
            if fournis.abandon:
                return False
            reelle = ["sudo"] + commande + fournis.argv
            if empreinte:
                reelle += ["--profile-sha256", empreinte]
            code = self._ops_au_terminal(reelle)
        if code not in (0, None):
            print(f"  ✗ {t('The command ended with code')} {code}")
        return True

    def _ops_controle_credentials(self, groupe, lanceur=None):
        """Avant d'installer une unité qui reçoit un secret du profil : la
        version de systemd, lue sans sudo. Refus avant 247 ; avant 250 ou
        sans `systemd-creds`, le secret serait rangé en clair et la
        question l'annonce (défaut non). Rend True pour continuer ; True
        aussi quand le profil ne donne aucun secret à `groupe`."""
        lu = self._ops_document()
        doc = lu.doc if lu else {}
        a_fournir = [
            nom
            for (g, cle), nom in profil.SECRETS.items()
            if g == groupe
            and isinstance(ops_settings.valeur_du_groupe(doc, g, cle), dict)
        ]
        if not a_fournir:
            return True
        try:
            stockage = credentials.choisir_stockage(
                *credentials.detecter(lanceur or systemd.lancer)
            )
        except credentials.ErreurCredential as err:
            print(f"  ✗ {err.message(t)}")
            return False
        if stockage.chiffre:
            return True
        return click.confirm(
            t(
                "systemd {version} cannot encrypt credentials: {names} would"
                " be stored in clear, readable by root only. Continue?"
            ).format(version=stockage.version, names=", ".join(a_fournir)),
            default=False,
        )

    def _ops_lire(self, groupe, args, sudo_d_avance=False, avec_secrets=True):
        """Lance un outil qui ne fait que lire, sans sudo, par
        `exec_command_live`. Code 2 (lecture refusée au compte courant) :
        la commande sous sudo est montrée, puis lancée sur accord par
        `lancer_au_terminal`. `sudo_d_avance` : lancer directement sous
        sudo. Le bloc des secrets englobe les deux tentatives ;
        `avec_secrets` faux n'en lit aucun, pour une lecture qui ne s'en
        sert pas."""
        commande = self._ops_commande(groupe, args)
        self._ops_afficher_profil(groupe)
        secrets = (
            self._ops_secrets(groupe, args)
            if avec_secrets
            else contextlib.nullcontext(ops_settings.SecretsFournis())
        )
        with secrets as fournis:
            if fournis.abandon:
                return
            commande = commande + fournis.argv
            if sudo_d_avance:
                code = self._ops_au_terminal(["sudo"] + commande)
                if code not in (0, 1, None):
                    print(f"  ✗ {t('The command ended with code')} {code}")
                return
            print(f"\n{t('Will execute:')} {joindre(commande)}")
            status = self.execute.exec_command_live(
                joindre(commande), source_erplibre=False, announce=False
            )
            if status != 2:
                return
            print(
                f"  ✗ {t('Not readable by this account; with sudo:')}"
                f" sudo {joindre(commande)}"
            )
            if click.confirm(t("Run it with sudo?")):
                self._ops_au_terminal(["sudo"] + commande)

    def _ops_nombre(self, question, defaut, maximum=None):
        """Un entier ≥ 1 saisi en chiffres ASCII, `defaut` sur une réponse
        vide ; None sur une réponse invalide (message affiché). `maximum`
        borne la saisie comme le fait l'outil : un nombre au-delà, défaut
        compris, est refusé ici plutôt que par l'outil après sudo."""
        texte = input(question).strip()
        nombre = entier(texte) if texte else defaut
        if texte and (nombre is None or nombre < 1):
            print(t("Cancelled: expected a whole number >= 1."))
            return None
        if maximum is not None and nombre is not None and nombre > maximum:
            print(
                t("Cancelled: expected a whole number from 1 to {maximum}.").format(
                    maximum=maximum
                )
            )
            return None
        return nombre

    def _ops_base(self, groupe):
        """`--db BASE`, ou rien : l'outil prend alors la base du profil,
        sinon celle qu'il détecte."""
        du_profil = self._ops_valeur(groupe, "db")
        if du_profil:
            question = t("Database (empty = {database} from the profile): ")
            question = question.format(database=affichable(du_profil))
        else:
            question = t("Database (empty = detect from the service): ")
        base = input(question).strip()
        return ["--db", base] if base else []

    # -- Mise à jour -----------------------------------------------------

    def _ops_update_arguments(self):
        """Les arguments d'update_module.py tirés des réponses, ou None.

        Modules exigés ; base vide = celle du profil ou celle que le
        programme détecte ; sauvegarde par défaut ; traductions gardées
        par défaut (`--i18n-overwrite` sur oui) ; préchauffage profond par
        défaut (`_ops_warmup_arguments`). Les valeurs sont transmises
        telles quelles : update_module.py les valide et refuse avant
        d'arrêter quoi que ce soit.
        """
        modules = input(
            t("Modules to update (commas, * and ? patterns, or all): ")
        ).strip()
        if not modules:
            print(t("Cancelled: no module given."))
            return None
        base = self._ops_base("update_module")
        sauvegarde = self._is_yes_default_yes(
            input(t("Back up the database before the update? [Y/n] "))
        )
        args = ["--module", modules] + base
        if not sauvegarde:
            args.append("--no-backup")
        return args + self._ops_i18n_arguments() + self._ops_warmup_arguments()

    def _ops_i18n_arguments(self):
        """`--i18n-overwrite` sur oui, rien par défaut : les traductions de
        la base sont gardées."""
        if self._is_yes(
            input(
                t(
                    "Replace the translations of the database with those of"
                    " the .po files (--i18n-overwrite)? [y/N] "
                )
            )
        ):
            return ["--i18n-overwrite"]
        return []

    def _ops_warmup_arguments(self):
        """Le préchauffage profond après la relance, oui par défaut :
        `--warmup-deep` sur oui quand le profil ne le pose pas déjà, et
        `--profile-unset warmup_deep` sur non quand il le pose. Le login
        et la clé d'API du groupe `warmup` du profil suivent ; la clé
        passe par un fichier 0600 (`_ops_lancer`)."""
        du_profil = self._ops_valeur("update_module", "warmup_deep") is True
        oui = self._is_yes_default_yes(
            input(t("Deep warm-up after the restart? [Y/n] "))
        )
        if oui:
            return [] if du_profil else ["--warmup-deep"]
        return ["--profile-unset", "warmup_deep"] if du_profil else []

    def _ops_simulate_modules(self):
        """La simulation seule : jamais d'exécution réelle ni de sudo.

        Méthode distincte de `_ops_update_modules` pour que la table des
        méta-tests distingue les deux entrées par leur nom.
        """
        self._ops_update_modules(simulation_seule=True)

    def _ops_update_modules(self, simulation_seule=False):
        """Simulation, puis, sur confirmation, exécution réelle sous sudo."""
        args = self._ops_update_arguments()
        if args is None:
            return
        self._ops_lancer(
            "update_module",
            args,
            t("Run this update for real? The service stops meanwhile."),
            simulation_seule=simulation_seule,
            avec_secrets=self._ops_prechauffe(args),
        )

    def _ops_prechauffe(self, args):
        """Vrai quand update_module.py préchauffera en profondeur avec ces
        `args` : `--warmup-deep`, ou le profil sans `--profile-unset`.
        Sinon la clé d'API du profil n'est pas lue : elle ne servirait
        pas."""
        if "--warmup-deep" in args:
            return True
        return (
            self._ops_valeur("update_module", "warmup_deep") is True
            and "--profile-unset" not in args
        )

    def _ops_restart_only(self):
        """La relance seule : mêmes garde-fous qu'une mise à jour, sans
        `-u` ni sauvegarde. Simulation, accord, puis sudo."""
        args = (
            ["--restart-only"]
            + self._ops_base("update_module")
            + self._ops_warmup_arguments()
        )
        self._ops_lancer(
            "update_module",
            args,
            t("Restart the service for real? It stops meanwhile."),
            avec_secrets=self._ops_prechauffe(args),
        )

    def _ops_update_list(self):
        """La liste des applications, Odoo en marche : simulation, accord,
        puis sudo. Les modules sans code sont listés, jamais retirés."""
        self._ops_lancer(
            "update_module",
            ["--update-list"] + self._ops_base("update_module"),
            t("Update the apps list now? Odoo keeps running."),
            avec_secrets=False,
        )

    def _ops_remove_missing(self):
        """Le retrait des modules sans code : simulation, accord, puis
        sudo SANS `--yes` — l'outil liste les modules et demande au
        terminal avant de retirer quoi que ce soit. Sauvegarde par
        défaut."""
        base = self._ops_base("update_module")
        sauvegarde = self._is_yes_default_yes(
            input(t("Back up the database before the removal? [Y/n] "))
        )
        args = ["--remove-missing"] + base
        if not sauvegarde:
            args.append("--no-backup")
        self._ops_lancer(
            "update_module",
            args,
            t(
                "Update the apps list, then choose on the terminal whether"
                " to remove the modules without code?"
            ),
            avec_secrets=False,
        )

    def _ops_restart_postgresql(self):
        """La relance d'Odoo avec celle de PostgreSQL, Odoo arrêté :
        simulation, accord, puis sudo SANS `--yes` — l'outil liste les
        bases qui ont des sessions et demande au terminal avant tout
        arrêt."""
        args = (
            ["--restart-only", "--restart-postgresql"]
            + self._ops_base("update_module")
            + self._ops_warmup_arguments()
        )
        self._ops_lancer(
            "update_module",
            args,
            t(
                "Restart Odoo and PostgreSQL for real? The tool lists the"
                " databases that have sessions and asks again on the terminal."
            ),
            avec_secrets=self._ops_prechauffe(args),
        )

    def _ops_update_zip(self):
        """La mise à jour depuis une archive zip : l'archive (chemin
        absolu), le dossier d'addons (vide = celui que l'outil détecte),
        les modules (vide = ceux de l'archive), la base. La sauvegarde est
        obligatoire : un échec remet la copie tar et restaure la base."""
        archive = input(t("Zip archive of the modules: ")).strip()
        if not archive:
            print(t("Cancelled: no file given."))
            return
        dossier = input(
            t(
                "Addons directory to extract into (empty = the first one that"
                " already holds a module of the archive): "
            )
        ).strip()
        modules = input(
            t(
                "Modules to update (empty = those of the archive; commas, *"
                " and ? patterns, or all): "
            )
        ).strip()
        args = ["--zip", os.path.abspath(os.path.expanduser(archive))]
        if dossier:
            args += ["--addons-dir", dossier]
        if modules:
            args += ["--module", modules]
        args += self._ops_base("update_module")
        args += self._ops_i18n_arguments() + self._ops_warmup_arguments()
        self._ops_lancer(
            "update_module",
            args,
            t(
                "Run this update from the archive for real? The service stops"
                " meanwhile; on failure the code and the database are put"
                " back."
            ),
            avec_secrets=self._ops_prechauffe(args),
        )

    def _ops_update_git_rollback(self):
        """La mise à jour avec retour git : `--rollback git`, sauf quand le
        profil le pose déjà. La sauvegarde est obligatoire : un échec
        ramène les dépôts sur la référence et restaure la base."""
        modules = input(
            t("Modules to update (commas, * and ? patterns, or all): ")
        ).strip()
        if not modules:
            print(t("Cancelled: no module given."))
            return
        args = ["--module", modules] + self._ops_base("update_module")
        if self._ops_valeur("update_module", "rollback") != "git":
            args += ["--rollback", "git"]
        args += self._ops_i18n_arguments() + self._ops_warmup_arguments()
        self._ops_lancer(
            "update_module",
            args,
            t(
                "Run this update with git rollback for real? The service stops"
                " meanwhile; on failure the repositories and the database are"
                " put back."
            ),
            avec_secrets=self._ops_prechauffe(args),
        )

    def _ops_check_activity(self):
        """L'activité de la base lue une fois (`--check-activity`) : ce
        qu'une mise à jour ou une relance attend avant d'arrêter Odoo. Ne
        lit aucun secret ; sans sudo d'abord, sudo proposé quand le compte
        courant ne peut pas lire la base au nom de l'unité (code 2). Un
        site occupé rend 3 : l'outil l'a déjà dit."""
        self._ops_lire(
            "update_module",
            ["--check-activity"] + self._ops_base("update_module"),
            avec_secrets=False,
        )

    # -- Sauvegardes -----------------------------------------------------

    def _ops_backup_now(self):
        self._ops_lancer("backup", self._ops_base("backup"), t("Run this backup now?"))

    def _ops_backup_status(self):
        """L'état se lit sans root : fichiers d'état lisibles par tous.
        Illisible (code 2), la commande sous sudo est montrée puis lancée
        sur accord, comme pour toute lecture (`_ops_lire`)."""
        self._ops_lire("backup", ["--status"])

    def _ops_test_restore(self):
        self._ops_lancer(
            "backup",
            ["--test-restore"] + self._ops_base("backup"),
            t("Run this test restore? A temporary database is created, then dropped."),
        )

    def _ops_test_restore_file(self):
        """L'essai de restauration d'un fichier tapé : une archive gardée
        ailleurs, ou un `.tar.xz` de l'ancien outil que la rétention ne voit
        pas. Son issue est notée dans l'état de la base, comme pour la
        dernière sauvegarde."""
        fichier = input(
            t("Backup file to restore (.zip, or .tar.xz of the older tool): ")
        ).strip()
        if not fichier:
            print(t("Cancelled: no file given."))
            return
        self._ops_lancer(
            "backup",
            ["--test-restore", "--file", fichier] + self._ops_base("backup"),
            t("Run this test restore? A temporary database is created, then dropped."),
        )

    def _ops_restore_new_database(self):
        fichier = input(
            t("Backup file to restore (.zip, or .tar.xz of the older tool): ")
        ).strip()
        if not fichier:
            print(t("Cancelled: no file given."))
            return
        nouvelle = input(t("New database name (must not exist): ")).strip()
        if not nouvelle:
            print(t("Cancelled: no database given."))
            return
        self._ops_lancer(
            "backup",
            ["--restore", "--file", fichier, "--into", nouvelle],
            t("Restore into the new database {database}?").format(database=nouvelle),
        )

    def _ops_orphan_tables(self):
        """La liste des tables orphelines : lecture seule ; le compte
        courant qui ne peut pas se connecter à la base (code 2) se voit
        proposer sudo."""
        self._ops_lire("orphan_tables", self._ops_base("orphan_tables"))

    def _ops_orphan_drop(self):
        """L'export puis la suppression d'une table orpheline tapée : un
        nom que l'outil refuserait l'est ici, avant toute simulation ni
        sudo (le code 2 d'argparse passerait pour « illisible ») ; puis
        simulation, accord, puis sudo SANS `--yes` — l'outil relit le
        classement sous le verrou de la base et demande de taper le nom de
        la table au terminal (`_ops_simuler_puis_sudo`)."""
        from script.database import orphan_tables

        table = input(t("Orphan table to export then drop: ")).strip()
        if not table:
            print(t("Cancelled: no table given."))
            return
        if not orphan_tables.nom_table_valide(table):
            print(t("invalid table name: {name}").format(name=affichable(table)))
            return
        args = ["--drop", table] + self._ops_base("orphan_tables")
        self._ops_simuler_puis_sudo(
            "orphan_tables",
            args,
            t(
                "Export then drop {table} with sudo? The tool reads the"
                " tables again and asks you to type the name on the terminal."
            ).format(table=affichable(table)),
        )

    # -- Minuteries ------------------------------------------------------

    def _ops_timers_status(self):
        """Les minuteries `erplibre-*` et, pour chaque unité installée, le
        stockage de ses credentials ; un avertissement pour un credential
        rangé en clair (systemd 247 à 249). Lecture seule, sans sudo."""
        commande = ["systemctl", "list-timers", "--all", "erplibre-*"]
        print(f"\n{t('Will execute:')} {joindre(commande)}")
        self.execute.exec_command_live(
            joindre(commande), source_erplibre=False, announce=False
        )
        chemin = self._ops_chemin_profil()
        citent = set(profil.unites_citant(chemin)) if chemin else set()
        for unite, lignes in _credentials_des_unites():
            marque = f" ({t('uses this profile')})" if unite in citent else ""
            print(f"\n  {affichable(unite)}{marque}")
            for directive, nom, _chemin in lignes:
                if directive == "LoadCredentialEncrypted":
                    print(f"    {affichable(nom)} : {t('encrypted')}")
                else:
                    print(
                        f"    ⚠ [ATTN] {affichable(nom)} : "
                        + t("stored in clear, readable by root only")
                    )

    def _ops_backup_timer_install(self):
        """Installe ou met à jour la sauvegarde planifiée. La copie hors site
        et le calendrier se tapent ici ; vides, l'outil prend ceux du
        profil, sinon ses défauts (aucune copie). La question annonce le
        calendrier réel ; l'installeur valide les deux valeurs dans la
        simulation."""
        args = self._ops_base("backup_timer")
        copie = self._ops_valeur("backup", "copy_to")
        if copie:
            question = t("Off-site copy (empty = {value} from the profile): ")
            question = question.format(value=affichable(copie))
        else:
            question = t("Off-site copy [user@]host:/path (empty = no off-site copy): ")
        tapee = input(question).strip()
        if tapee:
            args += ["--copy-to", tapee]
        calendrier = self._ops_valeur(
            "backup_timer", "on_calendar"
        ) or self._ops_defaut("backup_timer", "on_calendar")
        tape = input(
            t("When to back up, OnCalendar (empty = {value}): ").format(
                value=affichable(calendrier)
            )
        ).strip()
        if tape:
            args += ["--on-calendar", tape]
            calendrier = tape
        self._ops_lancer(
            "backup_timer",
            args,
            t("Install or update the scheduled backup ({calendar})?").format(
                calendar=affichable(calendrier)
            ),
            forme="credential",
        )

    def _ops_backup_timer_remove(self):
        self._ops_lancer(
            "backup_timer",
            ["--uninstall"] + self._ops_base("backup_timer"),
            t("Remove the scheduled backup? Backups are kept."),
        )

    def _ops_warmup_unit_install(self):
        """Installe ou met à jour le préchauffage profond lancé après
        chaque démarrage d'Odoo. L'attente se tape ici ; vide, l'outil
        prend celle du profil, sinon la sienne."""
        args = self._ops_base("warmup_unit")
        delai = self._ops_valeur("warmup_unit", "delay")
        if delai is None:
            delai = self._ops_defaut("warmup_unit", "delay")
        tape = input(
            t("Seconds to wait after the start of Odoo (empty = {value}): ").format(
                value=affichable(delai)
            )
        ).strip()
        if tape:
            nombre = entier(tape)
            if nombre is None or nombre < 0:
                print(t("Cancelled: expected a whole number >= 0."))
                return
            args += ["--delay", str(nombre)]
        self._ops_deployer(
            "warmup_unit",
            args,
            t("Install or update the warm-up after each start of {service}?").format(
                service=affichable(self._ops_service() or "—")
            ),
        )

    def _ops_warmup_unit_remove(self):
        self._ops_deployer(
            "warmup_unit",
            ["--remove"] + self._ops_base("warmup_unit"),
            t("Remove the warm-up after each start? Odoo is not touched."),
            avec_secrets=False,
        )

    def _ops_sante_cible(self):
        """`[]` pour l'instance, `["--host"]` pour l'hôte, None sur une
        réponse inconnue. La question n'est posée que sur un hôte Proxmox
        VE (`DOSSIER_PVE` est un dossier) : ailleurs, c'est l'instance."""
        if not os.path.isdir(DOSSIER_PVE):
            return []
        reponse = input(
            t("Health of: 1 = the Odoo instance, 2 = this Proxmox VE host (root) [1]: ")
        ).strip()
        if reponse in ("", "1"):
            return []
        if reponse == "2":
            return ["--host"]
        print(t("Cancelled: expected 1 or 2."))
        return None

    def _ops_health_timer_install(self):
        """Installe ou met à jour la santé périodique de l'instance, ou de
        l'hôte Proxmox VE (`--host`, lancée sous root). Le calendrier se
        tape ici ; vide, l'outil prend celui du profil, sinon le sien. Le
        reste vient du profil."""
        cible = self._ops_sante_cible()
        if cible is None:
            return
        calendrier = self._ops_valeur(
            "health_timer", "on_calendar"
        ) or self._ops_defaut("health_timer", "on_calendar")
        tape = input(
            t("When to check, OnCalendar (empty = {value}): ").format(
                value=affichable(calendrier)
            )
        ).strip()
        args = list(cible)
        if tape:
            args += ["--on-calendar", tape]
            calendrier = tape
        if cible:
            question = t(
                "Install or update the scheduled health of this host ({calendar})?"
            ).format(calendar=affichable(calendrier))
        else:
            question = t(
                "Install or update the scheduled health check of {service}"
                " ({calendar})?"
            ).format(
                service=affichable(self._ops_service() or "—"),
                calendar=affichable(calendrier),
            )
        self._ops_deployer("health_timer", args, question, avec_secrets=False)

    def _ops_health_timer_remove(self):
        cible = self._ops_sante_cible()
        if cible is None:
            return
        if cible:
            question = t("Remove the scheduled health of this host?")
        else:
            question = t("Remove the scheduled health check? Odoo is not touched.")
        self._ops_deployer(
            "health_timer",
            cible + ["--remove"],
            question,
            avec_secrets=False,
        )

    def _ops_deployer(self, groupe, args, question, avec_secrets=True):
        """Le geste d'un déployeur qui simule par défaut (`--apply` pour
        écrire) : l'outil seul, sous le compte courant, montre ce qu'il
        ferait ; un refus (code non nul) arrête là. Après confirmation,
        l'exécution réelle sous sudo porte `--apply --yes` (la question est
        déjà posée ici) et `--profile-sha256`. La clé d'API du groupe
        `warmup` rangée dans KeePass passe par `--credential`, depuis un
        fichier 0600 d'un tmpfs ; `avec_secrets` faux n'en lit aucune.
        Rend True si l'exécution réelle a été lancée."""
        commande = self._ops_commande(groupe, args)
        empreinte = _empreinte(commande)
        self._ops_afficher_profil(groupe)
        print(f"\n{t('Will execute:')} {joindre(commande)}")
        code = self.execute.exec_command_live(
            joindre(commande), source_erplibre=False, announce=False
        )
        if code != 0:
            print(f"  ✗ {t('The simulation refused: nothing was done.')}")
            return False
        if avec_secrets and not self._ops_controle_credentials("warmup"):
            return False
        if not click.confirm(self._ops_question(groupe, question, args)):
            return False
        secrets = (
            self._ops_fichiers_secrets("warmup", args, forme="credential")
            if avec_secrets
            else contextlib.nullcontext(ops_settings.SecretsFournis())
        )
        with secrets as fournis:
            if fournis.abandon:
                return False
            reelle = ["sudo"] + commande + ["--apply", "--yes"] + fournis.argv
            if empreinte:
                reelle += ["--profile-sha256", empreinte]
            code = self._ops_au_terminal(reelle)
        if code not in (0, None):
            print(f"  ✗ {t('The command ended with code')} {code}")
        return True

    # -- Journal et courriels --------------------------------------------

    def _ops_log_since_last(self):
        """La position se garde dans le dossier d'état du profil, sinon
        dans celui de l'outil : sans droit d'écriture, sudo est proposé
        d'avance (refusé, la lecture se fait quand même, sans retenir la
        position)."""
        etat = self._ops_valeur("log_check", "state_dir") or ETAT_LOG_CHECK
        sudo = False
        if os.geteuid() != 0 and not _inscriptible(etat):
            sudo = click.confirm(
                t(
                    "The position is kept in {path}, writable by root only:"
                    " run with sudo?"
                ).format(path=affichable(etat)),
                default=True,
            )
        self._ops_lire("log_check", ["--since-last"], sudo_d_avance=sudo)

    def _ops_log_last_hours(self):
        heures = self._ops_nombre(t("Number of hours [24]: "), 24)
        if heures is not None:
            self._ops_lire("log_check", ["--last", str(heures)])

    def _ops_log_hourly(self):
        """Le nombre de jours du profil sert de défaut : une réponse vide
        le laisse à l'outil, qui le lit lui-même. `--timeout` suit le
        nombre de jours lus (`log_check.delai_horaire`), jamais en deçà de
        celui du profil : une lecture de plusieurs jours n'est pas coupée
        au délai d'une lecture ordinaire."""
        du_profil = self._ops_valeur("log_check", "days")
        # 0 dit « réponse vide » : un nombre saisi vaut au moins 1.
        jours = self._ops_nombre(
            t("Number of days [{days}]: ").format(days=affichable(du_profil or 7)),
            0,
        )
        if jours is None:
            return
        if not jours and du_profil is None:
            jours = 7
        from script.odoo import log_check

        # Une valeur du profil qui n'est pas un entier ≥ 1 sera refusée
        # par l'outil ; le délai se calcule alors sur les défauts.
        delai = log_check.delai_horaire(
            jours or _entier_positif(du_profil) or log_check.JOURS_PAR_DEFAUT,
            _entier_positif(self._ops_valeur("log_check", "timeout"))
            or log_check.DELAI_LECTURE,
        )
        args = ["--timeout", str(delai), "--by-hour"]
        if jours:
            args += ["--days", str(jours)]
        self._ops_lire("log_check", args)

    def _ops_log_errors_only(self):
        """Les sections à revoir seules (`--errors-only`) des N dernières
        heures."""
        heures = self._ops_nombre(t("Number of hours [24]: "), 24)
        if heures is not None:
            self._ops_lire("log_check", ["--last", str(heures), "--errors-only"])

    def _ops_log_with_db(self):
        """Le journal des N dernières heures et l'état des courriels lu
        dans la base (`--with-db`), en lecture seule. psql tourne sous le
        compte de l'unité, ce que seuls root et ce compte peuvent : sudo
        est proposé d'avance hors root. Les données personnelles
        (`--details`) ne sont jamais demandées d'ici."""
        heures = self._ops_nombre(t("Number of hours [24]: "), 24)
        if heures is None:
            return
        args = ["--last", str(heures)] + self._ops_base("log_check")
        if self._ops_valeur("log_check", "with_db") is not True:
            args.append("--with-db")
        sudo = os.geteuid() != 0 and click.confirm(
            t(
                "Reading the database requires sudo or the account of the"
                " unit: run with sudo?"
            ),
            default=True,
        )
        self._ops_lire("log_check", args, sudo_d_avance=sudo)

    def _ops_mail_list(self):
        self._ops_lire("mail_retry", ["--list"] + self._ops_base("mail_retry"))

    def _ops_mail_overview(self):
        """La vue d'ensemble en lecture seule : la liste de la base, le
        compte par base du serveur (`--all-databases`) et les N derniers
        envoyés (`--sent`). Les données personnelles (`--details`) ne sont
        jamais demandées d'ici."""
        from script.odoo import mail_retry

        args = self._ops_base("mail_retry")
        envoyes = self._ops_nombre(
            t("Number of recently sent mails to list [{count}]: ").format(
                count=ENVOYES_MENU
            ),
            ENVOYES_MENU,
            mail_retry.ENVOYES_MAX,
        )
        if envoyes is None:
            return
        self._ops_lire(
            "mail_retry",
            ["--list", "--all-databases", "--sent", str(envoyes)] + args,
        )

    def _ops_options_envoi(self):
        """Les options du renvoi : l'envoi espacé (`--interval`, valeur
        du profil comme défaut, `--interval 0` pour écarter celle du
        profil), sinon l'envoi immédiat (`--send-now`). Rend la liste
        d'arguments, ou None sur un nombre refusé."""
        du_profil = _entier_positif(self._ops_valeur("mail_retry", "interval"))
        if click.confirm(
            t("Space the resend: each mail in its own SMTP session, N seconds apart?"),
            default=bool(du_profil),
        ):
            from script.odoo import mail_retry

            defaut = du_profil or INTERVALLE_MENU
            secondes = self._ops_nombre(
                t("Seconds between two mails [{seconds}]: ").format(seconds=defaut),
                defaut,
                mail_retry.INTERVALLE_MAX,
            )
            if secondes is None:
                return None
            return ["--interval", str(secondes)]
        args = ["--interval", "0"] if du_profil else []
        if click.confirm(
            t(
                "Send them right away instead of waiting for the scheduled"
                " action (hourly by default)?"
            ),
            default=False,
        ):
            args.append("--send-now")
        return args

    def _ops_mail_retry(self):
        """Le renvoi : sudo sans capture, après accord ; la sélection se
        fait dans le menu de mail_retry.py, qui a le terminal et n'est
        offert que si le shell d'Odoo se lance. L'envoi espacé ou immédiat
        se choisit ici."""
        args = self._ops_base("mail_retry")
        if not click.confirm(
            t("Open the failed mail list with sudo to choose which ones to resend?")
        ):
            return
        options = self._ops_options_envoi()
        if options is None:
            return
        args += options
        commande = self._ops_commande("mail_retry", args)
        self._ops_afficher_profil("mail_retry")
        code = self._ops_au_terminal(["sudo"] + commande)
        if code not in (0, 1, None):
            print(f"  ✗ {t('The command ended with code')} {code}")

    # -- Santé et préchauffage -------------------------------------------

    # `--strict-config` : une configuration illisible par ce compte rend
    # le code 2, auquel `_ops_lire` répond par l'offre de sudo, plutôt
    # qu'un passage qui saute les vérifications qui la lisent.
    SANTE_LOCALE = ["--local", "--strict-config"]

    def _ops_health_local(self):
        """L'instance seule : les URL publiques du profil sont écartées."""
        self._ops_lire("health_check", self.SANTE_LOCALE + ["--profile-unset", "url"])

    def _ops_health_assets(self):
        """La santé de l'instance seule, comme `_ops_health_local`, avec
        les paquets d'assets que cite sa page de connexion (`--assets`)."""
        self._ops_lire(
            "health_check",
            self.SANTE_LOCALE + ["--assets", "--profile-unset", "url"],
        )

    def _ops_health_url(self):
        """Les URL du profil, sur accord, sinon une URL validée ici par la
        règle de health_check.py (schéma http ou https, aucun
        identifiant), dont le `--url` remplace la liste du profil ; le
        domaine de courriel est facultatif. Aucun `--service` ni sudo :
        rien n'est lu sur ce poste."""
        from script.odoo import health_check

        urls = self._ops_valeur("health_check", "url")
        args = []
        if not (
            isinstance(urls, list)
            and urls
            and click.confirm(
                t("Use the profile URLs ({urls})?").format(
                    urls=ops_settings.formater(urls)
                ),
                default=True,
            )
        ):
            texte = input(t("Public URL (https://host): ")).strip()
            try:
                cible = health_check.normaliser_url(texte)
            except ValueError as err:
                print(
                    t("Cancelled: invalid URL ({reason}).").format(reason=t(str(err)))
                )
                return
            args = ["--url", cible.url]
            domaine = input(t("Sending mail domain to check (empty = none): ")).strip()
            if domaine:
                if health_check.RE_DOMAINE.fullmatch(domaine) is None:
                    print(t("Cancelled: invalid domain."))
                    return
                args += ["--mail-domain", domaine]
        # L'adresse du profil s'applique d'elle-même avec une URL : seuls
        # un autre choix ou « aucune » changent la commande.
        du_profil = self._ops_valeur("health_check", "connect_to")
        adresse = self._ops_saisir_connect_to(du_profil)
        if adresse is None:
            return
        if adresse and adresse != du_profil:
            args += ["--connect-to", adresse]
        elif not adresse and du_profil:
            args += ["--profile-unset", "connect_to"]
        commande = self._ops_commande("health_check", args)
        self._ops_afficher_profil("health_check")
        print(f"\n{t('Will execute:')} {joindre(commande)}")
        self.execute.exec_command_live(
            joindre(commande), source_erplibre=False, announce=False
        )

    def _ops_warmup_deep(self):
        self._ops_lire("warmup", ["--deep", "--local"])

    def _ops_saisir_connect_to(self, defaut):
        """L'adresse de connexion `HOTE[:PORT]` saisie, validée par la règle
        de `connect_to.analyser` : `defaut` (le `connect_to` du profil) sur
        une réponse vide, "" pour aucune (« - », ou vide sans défaut) ;
        None sur une saisie refusée (message affiché)."""
        from script.lib_ops import connect_to

        if defaut:
            question = t(
                "Connect to HOST[:PORT] instead of the public name (empty ="
                " {value} from the profile, - = none): "
            ).format(value=affichable(defaut))
        else:
            question = t(
                "Connect to HOST[:PORT] instead of the public name (empty = none): "
            )
        texte = input(question).strip()
        if texte == "-":
            return ""
        if not texte:
            return defaut or ""
        try:
            connect_to.analyser(texte)
        except ValueError as err:
            print(
                t("Cancelled: invalid --connect-to ({reason}).").format(
                    reason=t(str(err))
                )
            )
            return None
        return texte

    def _ops_warmup_url(self):
        """Le préchauffage profond d'une URL publique, validée ici par la
        règle de health_check.py. L'adresse de connexion du profil (groupe
        health_check) est proposée ; le nombre de workers derrière l'URL,
        inconnu d'ici, se tape (vide : une seule voie). Lecture seule,
        sans `--service` ni sudo ; la clé d'API du profil passe par un
        fichier 0600.

        Le login, la clé d'API et la base de l'instance ne partent vers
        l'URL tapée que si son hôte est celui d'une URL `health_check.url`
        du profil, ou sur un accord qui nomme l'hôte destinataire ; sans
        accord, `--profile-unset login` et `database` les écartent et
        aucun secret n'est lu."""
        from script.odoo import health_check

        texte = input(t("Public URL (https://host): ")).strip()
        try:
            cible = health_check.normaliser_url(texte)
        except ValueError as err:
            print(t("Cancelled: invalid URL ({reason}).").format(reason=t(str(err))))
            return
        args = ["--deep", "--url", cible.url]
        adresse = self._ops_saisir_connect_to(
            self._ops_valeur("health_check", "connect_to")
        )
        if adresse is None:
            return
        if adresse:
            args += ["--connect-to", adresse]
        workers = input(
            t("Prefork workers behind the URL (empty = unknown, one lane): ")
        ).strip()
        if workers:
            nombre = entier(workers)
            if nombre is None or nombre < 0:
                print(t("Cancelled: expected a whole number >= 0."))
                return
            args += ["--workers", str(nombre)]
        identite = self._ops_identite_vers(cible)
        if not identite:
            args += ["--profile-unset", "login", "--profile-unset", "database"]
        commande = self._ops_commande("warmup", args)
        self._ops_afficher_profil("warmup")
        secrets = (
            self._ops_secrets("warmup", args)
            if identite
            else contextlib.nullcontext(ops_settings.SecretsFournis())
        )
        with secrets as fournis:
            if fournis.abandon:
                return
            commande = commande + fournis.argv
            print(f"\n{t('Will execute:')} {joindre(commande)}")
            self.execute.exec_command_live(
                joindre(commande), source_erplibre=False, announce=False
            )

    def _ops_identite_vers(self, cible):
        """Vrai quand le login, la clé d'API et la base du profil peuvent
        partir vers `cible` (`health_check.normaliser_url`) : le profil
        n'en donne aucun, l'hôte est celui d'une URL `health_check.url`
        du profil, ou l'opérateur l'accepte à une question qui nomme
        l'hôte (non par défaut)."""
        from script.odoo import health_check

        login = self._ops_valeur("warmup", "login")
        base = self._ops_valeur("warmup", "database")
        if not login and not base:
            return True
        urls = self._ops_valeur("health_check", "url") or []
        if isinstance(urls, str):
            urls = [urls]
        hotes = set()
        for url in urls:
            try:
                hotes.add(health_check.normaliser_url(url).hote.lower())
            except (ValueError, AttributeError, TypeError):
                continue
        if cible.hote.lower() in hotes:
            return True
        return click.confirm(
            t(
                "{host} is not a URL of the profile (health_check.url): send"
                " it the login, the API key and the database of {service}?"
            ).format(
                host=affichable(cible.hote),
                service=affichable(self._ops_service() or "—"),
            ),
            default=False,
        )

    def _ops_odoo_conf_check(self):
        """Le fichier de l'instance (réponse vide), ou un fichier tapé, qui
        doit exister : sans `--service` alors. Lecture seule ; un fichier
        illisible au compte courant (code 2) propose sudo."""
        chemin = input(
            t("odoo.conf to check (empty = the one of the instance): ")
        ).strip()
        args = []
        if chemin:
            chemin = os.path.abspath(os.path.expanduser(chemin))
            if not os.path.isfile(chemin):
                print(
                    t("Cancelled: file not found: {path}").format(
                        path=affichable(chemin)
                    )
                )
                return
            args = ["--file", chemin]
        self._ops_lire("odoo_conf", args)

    def _ops_odoo_conf_preload(self):
        """`odoo_conf_check.py --preload` sur le fichier de l'instance."""
        self._ops_odoo_conf_ecrire(
            "--preload",
            t(
                "Write erplibre_preload_statics into server_wide_modules of"
                " odoo.conf with sudo? The tool copies the file to .bak and"
                " asks again on the terminal; restart the service afterwards."
            ),
        )

    def _ops_odoo_conf_trim(self):
        """`odoo_conf_check.py --trim` sur le fichier de l'instance."""
        self._ops_odoo_conf_ecrire(
            "--trim",
            t(
                "Remove these directories from addons_path of odoo.conf with"
                " sudo? The tool copies the file to .bak and asks again on"
                " the terminal; restart the service afterwards."
            ),
        )

    def _ops_odoo_conf_ecrire(self, option, question):
        """Écrire odoo.conf par `option` (`--preload`, `--trim`) : voir
        `_ops_simuler_puis_sudo`. Un refus d'écrire que sudo ne change pas
        (code 3) tient à la version d'Odoo, à la ligne de commande de
        l'unité ou à l'addons_path ; l'outil relit tout, liste les
        changements et demande au terminal avant de copier puis d'écrire
        le fichier."""
        self._ops_simuler_puis_sudo("odoo_conf", [option], question)

    def _ops_simuler_puis_sudo(self, groupe, args, question):
        """Un geste dont l'outil redemande au terminal : la simulation
        (`--dry-run`) sous le compte courant ; quand il ne lit pas le
        fichier ou la base (code 2), la même simulation sous sudo, sur
        accord. Un refus que sudo ne change pas (code 3) arrête là, sans
        proposer sudo. Puis, après accord, l'exécution réelle sous sudo
        SANS `--yes`, avec `--profile-sha256` quand un profil est lu."""
        commande = self._ops_commande(groupe, args)
        empreinte = _empreinte(commande)
        self._ops_afficher_profil(groupe)
        code = self._ops_simuler(commande)
        if code == 2:
            print(
                f"  ✗ {t('Not readable by this account; with sudo:')}"
                f" sudo {joindre(commande + ['--dry-run'])}"
            )
            if not click.confirm(t("Run it with sudo?")):
                return
            code = self._ops_au_terminal(["sudo"] + commande + ["--dry-run"])
        if code != 0:
            print(f"  ✗ {t('The simulation refused: nothing was done.')}")
            return
        if not click.confirm(self._ops_question(groupe, question, args)):
            return
        reelle = ["sudo"] + commande
        if empreinte:
            reelle += ["--profile-sha256", empreinte]
        code = self._ops_au_terminal(reelle)
        if code not in (0, None):
            print(f"  ✗ {t('The command ended with code')} {code}")

    # -- Audit de performance --------------------------------------------

    def _ops_perf_duree(self, defaut=None):
        """La durée saisie, validée par la règle de host_perf_audit.py
        (1 s à 7 jours), en secondes ; `defaut` (valeur du profil) ou
        DUREE_AUDIT_S sur une réponse vide ; None si refusée. Rend
        `(secondes, saisie)` : `saisie` est faux quand la réponse était
        vide. Seul ce nombre est transmis : rien de ce qui est tapé
        n'atteint un shell distant."""
        from script.proxmox import host_perf_audit

        if defaut is None:
            defaut = DUREE_AUDIT_S
        texte = input(
            t("Audit duration (90, 30s, 10m, 2h; default {default}): ").format(
                default=affichable(defaut)
            )
        ).strip()
        try:
            return host_perf_audit.duree_valide(texte or str(defaut)), bool(texte)
        except ValueError:
            print(
                t(
                    "Cancelled: duration refused (1 second to 7 days, e.g."
                    " 90, 10m, 1h30m)."
                )
            )
            return None, False

    @staticmethod
    def _ops_profil_hote(slug):
        """Le document du profil d'hôte `slug`, ou {} (absent ou refusé,
        un avertissement le dit)."""
        try:
            return ops_settings.lire_hote(slug)
        except profil.ErreurProfil as err:
            print(
                "  ⚠ [ATTN] "
                + t("Profile {path}: {error}").format(
                    path=ops_settings.chemin_hote(slug), error=err.message(t)
                )
            )
            return {}

    def _ops_perf_audit(self, runner=None, rapport_json=False, mode=None):
        """L'audit de performance de CE poste, avec son profil d'hôte
        `local` : la durée du profil sert de défaut, et une durée tapée
        l'emporte sur lui. `mode` (clé de MODES_AUDIT, "audit" par défaut,
        "json" avec `rapport_json`) ajoute ses options ; un mode sans
        mesure ne demande pas de durée. Un mode qui exige root passe par
        sudo, sur accord, quand le compte courant ne l'est pas ; la santé
        le propose. La sortie d'un mode à fichier (JSON, état brut) est
        rangée dans `ops_settings.chemin_rapport_audit`. Le retrait du
        fichier d'état est confirmé d'abord."""
        mode = mode or ("json" if rapport_json else "audit")
        options, avec_duree, extension, root = MODES_AUDIT[mode]
        if mode == "remove_state" and not click.confirm(
            t(
                "Remove the audit state file of this machine? The next run"
                " has no previous run to compare with."
            )
        ):
            print(t("Cancelled."))
            return
        doc = self._ops_profil_hote("local")
        defaut = (doc.get(ops_settings.GROUPE_HOTE) or {}).get("duration")
        args, secondes = [], DELAI_SANS_MESURE_S
        if avec_duree:
            secondes, saisie = self._ops_perf_duree(defaut)
            if secondes is None:
                return
            if saisie or defaut is None:
                args = ["--duration", str(secondes)]
        args += list(options)
        argv = self._ops_commande(ops_settings.GROUPE_HOTE, args)
        argv[1] = HOST_PERF_AUDIT
        argv = self._ops_perf_root(argv, root)
        if argv is None:
            return
        self._ops_afficher_profil(ops_settings.GROUPE_HOTE)
        rapport = None
        if extension:
            rapport = ops_settings.chemin_rapport_audit("local", extension=extension)
        if mode == "inside":
            secondes += DELAI_INTERIEUR_S
        if mode == "apply":
            secondes += DELAI_APPLICATION_S
            print(
                "  "
                + t(
                    "The audit measures, prints its report and lists each"
                    " reversible change with its current value, then asks"
                    " once before changing anything; the undo script is"
                    " written first."
                )
            )
        self._ops_perf_lancer(argv, secondes, runner=runner, rapport=rapport, mode=mode)

    @staticmethod
    def _ops_perf_rappel_annulation(mode):
        """En mode `apply`, un audit arrêté (délai, Ctrl-C) a pu faire une
        partie des changements : redit où est le script d'annulation."""
        if mode != "apply":
            return
        from script.proxmox import host_perf_audit

        message = t(
            "Changes may already have been made: the undo script"
            " {directory}/undo-*.sh shown above restores the previous"
            " values."
        ).format(directory=host_perf_audit.ETAT_DOSSIER)
        print(f"  ⚠ [ATTN] {message}")

    @staticmethod
    def _ops_perf_root(argv, root):
        """`argv`, précédé de sudo quand le mode le demande et que le
        compte courant n'est pas root, ou None (annulé). "exige" : sudo
        sur accord, sinon rien n'est lancé ; "propose" : sudo sur accord,
        sinon tel quel ; None : tel quel, avec le conseil de sudo."""
        if root is None:
            conseil = t(
                "SMART health and some ZFS details need root; for a complete report:"
            )
            print(f"  {conseil} sudo {joindre(argv[:2])}")
            return argv
        if os.geteuid() == 0:
            return argv
        if root == "exige":
            question = t("This mode needs root: run it with sudo?")
        else:
            question = t("SMART and the kernel journal need root: run it with sudo?")
        if click.confirm(question, default=True):
            return ["sudo"] + argv
        if root == "exige":
            print(t("Cancelled."))
            return None
        return argv

    def _ops_perf_audit_json(self, runner=None):
        """L'audit de CE poste en rapport JSON, rangé dans un fichier."""
        self._ops_perf_audit(runner=runner, rapport_json=True)

    def _ops_perf_health(self, runner=None):
        """La santé de CE poste en quelques secondes, sans mesure."""
        self._ops_perf_audit(runner=runner, mode="health")

    def _ops_perf_raw_state(self, runner=None):
        """L'état brut de CE poste, rangé dans un fichier 0600 privé."""
        self._ops_perf_audit(runner=runner, mode="raw")

    def _ops_perf_inside(self, runner=None):
        """L'audit de CE poste avec le script lancé dans chaque invité."""
        self._ops_perf_audit(runner=runner, mode="inside")

    def _ops_perf_io_latency(self, runner=None):
        """L'audit de CE poste avec l'attente des E/S par processus."""
        self._ops_perf_audit(runner=runner, mode="io_latency")

    def _ops_perf_remove_state(self, runner=None):
        """Retire le fichier d'état de l'audit de CE poste."""
        self._ops_perf_audit(runner=runner, mode="remove_state")

    def _ops_perf_apply(self, runner=None):
        """Les réglages réversibles conseillés par l'audit de CE poste :
        simulation (la liste et les valeurs actuelles), une confirmation
        au terminal, puis les changements après le script d'annulation."""
        self._ops_perf_audit(runner=runner, mode="apply")

    def _ops_perf_lancer(
        self,
        argv,
        secondes,
        runner=None,
        distant=False,
        rapport=None,
        mode="audit",
    ):
        """Affiche puis lance `argv` sans capture, avec un délai de
        `secondes` + MARGE_AUDIT_S ; `distant` envoie le fichier de l'audit
        sur son stdin. `rapport` (chemin) reçoit la sortie standard, le
        JSON de `--json` ou l'état brut de `--raw-state` : créé en 0600
        (ouvrir_rapport), retiré s'il reste vide ; la progression reste sur
        le terminal. La commande puis son code vont au journal de session.
        `mode` choisit le bilan du code de sortie. Rend le code de sortie,
        ou None (délai, Ctrl-C, lancement impossible). `runner(argv,
        stdin=, timeout=[, stdout=])` est remplacé par les tests."""
        runner = runner or lancer_en_direct
        affichee = joindre(argv)
        if distant:
            affichee += " < " + HOST_PERF_AUDIT_RELATIF
        if rapport:
            affichee += " > " + shlex.quote(rapport)
        print(f"\n{t('Will execute:')} {affichee}")
        heure = f"{datetime.datetime.now():%H:%M:%S}"
        execution._journaliser(
            f"\n[{heure}] $ {execution.redact_secrets(affichee)}"
            f"  ({t('output on the terminal')})\n"
        )
        delai = secondes + MARGE_AUDIT_S
        options = {"timeout": delai}
        if rapport:
            try:
                options["stdout"] = ouvrir_rapport(rapport)
            except OSError as err:
                if mode == "raw":
                    message = t("The raw state file could not be created:")
                else:
                    message = t("The JSON report could not be created:")
                print(f"  ✗ {message} {err}")
                execution._journaliser("[code —]\n")
                return None
        code = None
        try:
            if distant:
                with open(HOST_PERF_AUDIT, "rb") as fichier:
                    code = runner(argv, stdin=fichier, **options)
            else:
                code = runner(argv, stdin=None, **options)
        except subprocess.TimeoutExpired:
            message = t("The audit did not finish in time and was stopped.")
            print(f"  ✗ {message}")
            self._ops_perf_rappel_annulation(mode)
            return None
        except KeyboardInterrupt:
            if distant:
                message = t(
                    "The remote audit ended without its report: a local"
                    " Ctrl-C closes the connection. To stop early and still"
                    " get a report, run the script on the host itself."
                )
                print(f"  ✗ {message}")
            else:
                message = t(
                    "Interrupted: the report above covers the samples already taken."
                )
                print(f"  {message}")
            self._ops_perf_rappel_annulation(mode)
            return None
        except OSError as err:
            print(f"  ✗ {t('Could not start it:')} {err}")
            return None
        finally:
            execution._journaliser(f"[code {'—' if code is None else code}]\n")
            if rapport:
                options["stdout"].close()
                if mode == "raw":
                    bilan_rapport(rapport, t("Raw state saved (private):"))
                else:
                    bilan_rapport(rapport)
        self._ops_perf_bilan(code, distant, mode)
        return code

    @staticmethod
    def _ops_perf_bilan(code, distant, mode="audit"):
        """Le message d'un code de sortie de l'audit ; rien pour 0, sauf
        la santé, dont 0, 1 et 3 disent sain, à surveiller et problème."""
        if mode == "health" and code in (0, 1, 3):
            if code == 0:
                print(f"  ✓ {t('Healthy: nothing to watch.')}")
            elif code == 1:
                print(f"  ⚠ {t('Something to watch: see the findings above.')}")
            else:
                print(f"  ✗ {t('A problem to fix: see the findings above.')}")
            return
        if code == 0:
            return
        if mode == "apply" and code == 4:
            message = t(
                "The tunings stopped after a failure: run the undo script"
                " shown above to restore the previous values."
            )
            print(f"  ✗ {message}")
            return
        if distant and code == 127:
            print(f"  ✗ {t('python3 is missing on the Proxmox host.')}")
        elif distant and code == 255:
            print(f"  ✗ {t('The SSH connection failed (code 255).')}")
        elif code == 2:
            message = t("The audit could not run (code 2): see the message above.")
            print(f"  ✗ {message}")
        else:
            print(f"  ✗ {t('The command ended with code')} {code}")


def _credentials_des_unites(dossier=None):
    """[(unité, [(directive, nom, chemin)])] des unités `erplibre-*` de
    `dossier` (`profil.DOSSIER_UNITES`) qui chargent un credential. Lecture
    sans sudo : une unité illisible est sautée."""
    dossier = dossier or profil.DOSSIER_UNITES
    try:
        noms = sorted(os.listdir(dossier))
    except OSError:
        return []
    trouvees = []
    for nom in noms:
        if not profil.RE_UNITE_ERPLIBRE.fullmatch(nom):
            continue
        try:
            with open(os.path.join(dossier, nom), encoding="utf-8") as f:
                lignes = credentials.lignes_citees(f.read())
        except (OSError, UnicodeDecodeError):
            continue
        if lignes:
            trouvees.append((nom, lignes))
    return trouvees


def ouvrir_rapport(chemin):
    """Le fichier `chemin` créé en 0600, son dossier en 0700, ouvert en
    écriture binaire : jamais un fichier existant ni un lien (O_EXCL,
    O_NOFOLLOW). Lève OSError."""
    os.makedirs(os.path.dirname(chemin), mode=0o700, exist_ok=True)

    def ouvreur(nom, drapeaux):
        return os.open(nom, drapeaux | getattr(os, "O_NOFOLLOW", 0), 0o600)

    return open(chemin, "xb", opener=ouvreur)


def bilan_rapport(chemin, annonce=None):
    """Annonce le rapport `chemin` s'il a un contenu, par `annonce`
    (traduite, « JSON report saved: » par défaut), sinon le retire : un
    audit qui n'a rien écrit (refusé, interrompu) ne laisse pas de fichier
    vide."""
    try:
        taille = os.path.getsize(chemin)
    except OSError:
        return
    if taille:
        print(f"  ✓ {annonce or t('JSON report saved:')} {chemin}")
        return
    try:
        os.unlink(chemin)
    except OSError:
        pass


def lancer_en_direct(argv, stdin=None, timeout=None, stdout=None):
    """Lance `argv` SANS capture (la sortie s'affiche au fil de l'eau) et
    rend son code ; `stdout` (fichier ouvert) reçoit la sortie standard à
    la place du terminal.

    Délai dépassé : TERM, puis KILL, et TimeoutExpired remonte. Ctrl-C :
    un programme local reçoit le même SIGINT (même groupe de processus) ;
    on lui laisse ATTENTE_RAPPORT_S pour écrire son rapport, puis
    KeyboardInterrupt remonte. Un second Ctrl-C l'arrête net.
    `subprocess.run` ne convient pas : sur Ctrl-C, il tue l'enfant après
    un quart de seconde, au milieu du rapport."""
    proc = subprocess.Popen(argv, stdin=stdin, stdout=stdout)
    try:
        return proc.wait(timeout=timeout)
    except subprocess.TimeoutExpired:
        _arreter(proc)
        raise
    except KeyboardInterrupt:
        try:
            proc.wait(timeout=ATTENTE_RAPPORT_S)
        except (KeyboardInterrupt, subprocess.TimeoutExpired):
            _arreter(proc)
        raise


def _arreter(proc):
    """TERM, puis KILL après 10 s."""
    proc.terminate()
    try:
        proc.wait(timeout=10)
    except subprocess.TimeoutExpired:
        proc.kill()
        proc.wait()


def _inscriptible(dossier):
    """True si le compte courant peut écrire dans `dossier`, ou le créer
    dans son parent existant le plus proche."""
    while dossier and not os.path.exists(dossier):
        parent = os.path.dirname(dossier)
        if parent == dossier:
            break
        dossier = parent
    return os.access(dossier, os.W_OK)
