#!/usr/bin/env python3
# © 2026 TechnoLibre (http://www.technolibre.ca)
# License AGPL-3.0 or later (http://www.gnu.org/licenses/agpl)
"""Tryton dans TODO, sur l'hôte : l'entrée du menu Installation et le
sous-menu Exécution › Tryton.

Chaque geste vit dans ErpHostMenuMixin (erp_host_menu.py), TRYTON en
premier argument ; ce fichier tient la liste affichée et sa répartition,
que test/test_erp_host_menu.py garde alignées.
"""

from script.todo.erp_host_menu import ErpSpec
from script.todo.todo_i18n import t
from script.tryton import lib_tryton


def _ports_free(port, is_free):
    """trytond n'écoute que sur son port web."""
    return is_free(port)


def _nginx_args(entry):
    """Les options du site nginx de Tryton : gunicorn sur le port de la
    fiche."""
    return ["--default_port_http", str(entry["port"])]


TRYTON = ErpSpec(
    key="tryton",
    name="Tryton",
    lib=lib_tryton,
    profile_label="Tryton %s (PostgreSQL)",
    pin_error_key="Tryton pin unreadable: %s",
    registry_error_key="Tryton registry unreadable: %s",
    no_instance_key="No Tryton instance.",
    compose_port_var="TRYTON_PORT",
    compose_bind_var="TRYTON_BIND",
    compose_default_port=8000,
    compose_password_var="TRYTON_ADMIN_PASSWORD",
    ports_free=_ports_free,
    nginx_args=_nginx_args,
    integrity_files=True,
)


class TrytonMenuMixin:
    def _tryton_install_entry(self, key):
        """(clé, libellé, None) pour prompt_install, ou None."""
        return self._erp_install_entry(TRYTON, key)

    def prompt_install_tryton(self):
        """Le parcours d'installation de Tryton (ErpHostMenuMixin)."""
        return self._erp_install(TRYTON)

    def _tryton_step(self, step, action=None):
        """Le geste `step` d'ERP_STEPS sur Tryton, `action` pour « run ».

        Les branches du sous-menu l'appellent en mots-clés littéraux, la
        forme que l'écran de télémétrie relit et rejoue.
        """
        return self._erp_step(TRYTON, step, action)

    def prompt_execute_tryton(self):
        """Installer, lancer, suivre et entretenir les instances Tryton."""
        import click

        choices = [
            {"section": t("Instances")},
            {"prompt_description": t("Tryton - Install an instance")},
            {"prompt_description": t("Tryton - Start an instance")},
            {"prompt_description": t("Tryton - Stop an instance")},
            {"prompt_description": t("Tryton - Restart an instance")},
            {"prompt_description": t("Tryton - Instance status")},
            {"prompt_description": t("Tryton - Instance logs")},
            {"prompt_description": t("Tryton - Open the web page")},
            {"prompt_description": t("Tryton - Login and password")},
            {"section": t("Maintenance")},
            {"prompt_description": t("Tryton - Update the pinned version")},
            {"prompt_description": t("Tryton - Upgrade an instance")},
            {"prompt_description": t("Tryton - Health and security")},
            {"prompt_description": t("Tryton - Integrity against the pin")},
            {"prompt_description": t("Tryton - Back up an instance")},
            {"prompt_description": t("Tryton - Restore a backup")},
            {"section": t("Inventory")},
            {"prompt_description": t("Tryton - List the instances")},
            {"prompt_description": t("Tryton - Remove an instance")},
            {
                "prompt_description": t(
                    "Tryton - Find installations (local or SSH)"
                )
            },
            {"section": t("Containers")},
            {
                "prompt_description": t(
                    "Tryton - Docker / Podman: start, stop, status, logs"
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
                self.prompt_install_tryton()
            elif status == "2":
                self._tryton_step(step="run", action="start")
            elif status == "3":
                self._tryton_step(step="run", action="stop")
            elif status == "4":
                self._tryton_step(step="run", action="restart")
            elif status == "5":
                self._tryton_step(step="run", action="status")
            elif status == "6":
                self._tryton_step(step="run", action="logs")
            elif status == "7":
                self._tryton_step(step="open_web")
            elif status == "8":
                self._tryton_step(step="credentials")
            elif status == "9":
                self._tryton_step(step="pin")
            elif status == "10":
                self._tryton_step(step="upgrade")
            elif status == "11":
                self._tryton_step(step="doctor")
            elif status == "12":
                self._tryton_step(step="integrity")
            elif status == "13":
                self._tryton_step(step="backup")
            elif status == "14":
                self._tryton_step(step="restore")
            elif status == "15":
                self._tryton_step(step="fleet_list")
            elif status == "16":
                self._tryton_step(step="remove")
            elif status == "17":
                self._tryton_step(step="detect")
            elif status == "18":
                self._tryton_step(step="compose")
            else:
                print(t("Command not found !"))
