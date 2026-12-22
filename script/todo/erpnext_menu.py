#!/usr/bin/env python3
# © 2026 TechnoLibre (http://www.technolibre.ca)
# License AGPL-3.0 or later (http://www.gnu.org/licenses/agpl)
"""ERPNext dans TODO, sur l'hôte : l'entrée du menu Installation et le
sous-menu Exécution › ERPNext.

Chaque geste vit dans ErpHostMenuMixin (erp_host_menu.py), ERPNEXT en
premier argument ; ce fichier tient la liste affichée et sa répartition,
que test/test_erp_host_menu.py garde alignées.
"""

import os

from script.erpnext import lib_erpnext
from script.todo.erp_host_menu import ErpSpec
from script.todo.todo_i18n import t


def _ports_free(port, is_free):
    """Les cinq ports du bench, que --port décale ensemble, sont libres ;
    faux aussi quand l'un sort de 1024 à 65535."""
    ports = lib_erpnext.bench_ports(port)
    return ports is not None and all(is_free(p) for p in ports.values())


def _nginx_args(entry):
    """Les options du site nginx d'ERPNext : gunicorn et socketio aux ports
    de la fiche, le dossier sites/ de son bench et son site frappe."""
    return [
        "--default_port_http",
        str(entry["port"]),
        "--default_port_websocket",
        str(entry["ports"]["socketio_port"]),
        "--sites_path",
        os.path.join(entry["bench"], "sites"),
        "--frappe_site",
        entry["site"],
    ]


ERPNEXT = ErpSpec(
    key="erpnext",
    name="ERPNext",
    lib=lib_erpnext,
    profile_label="ERPNext %s (MariaDB)",
    pin_error_key="ERPNext pin unreadable: %s",
    registry_error_key="ERPNext registry unreadable: %s",
    no_instance_key="No ERPNext instance.",
    compose_port_var="ERPNEXT_PORT",
    compose_bind_var="ERPNEXT_BIND",
    compose_default_port=8080,
    compose_password_var="ERPNEXT_ADMIN_PASSWORD",
    ports_free=_ports_free,
    nginx_args=_nginx_args,
    optional_apps=True,
    encryption_key=True,
)


class ErpnextMenuMixin:
    def _erpnext_install_entry(self, key):
        """(clé, libellé, None) pour prompt_install, ou None."""
        return self._erp_install_entry(ERPNEXT, key)

    def prompt_install_erpnext(self):
        """Le parcours d'installation d'ERPNext (ErpHostMenuMixin)."""
        return self._erp_install(ERPNEXT)

    def _erpnext_step(self, step, action=None):
        """Le geste `step` d'ERP_STEPS sur ERPNext, `action` pour « run ».

        Les branches du sous-menu l'appellent en mots-clés littéraux, la
        forme que l'écran de télémétrie relit et rejoue.
        """
        return self._erp_step(ERPNEXT, step, action)

    def prompt_execute_erpnext(self):
        """Installer, lancer, suivre et entretenir les instances ERPNext."""
        import click

        choices = [
            {"section": t("Instances")},
            {"prompt_description": t("ERPNext - Install an instance")},
            {"prompt_description": t("ERPNext - Start an instance")},
            {"prompt_description": t("ERPNext - Stop an instance")},
            {"prompt_description": t("ERPNext - Restart an instance")},
            {"prompt_description": t("ERPNext - Instance status")},
            {"prompt_description": t("ERPNext - Instance logs")},
            {"prompt_description": t("ERPNext - Open the web page")},
            {"prompt_description": t("ERPNext - Login and password")},
            {"section": t("Maintenance")},
            {"prompt_description": t("ERPNext - Update the pinned version")},
            {"prompt_description": t("ERPNext - Upgrade an instance")},
            {"prompt_description": t("ERPNext - Health and security")},
            {"prompt_description": t("ERPNext - Integrity against the pin")},
            {"prompt_description": t("ERPNext - Back up an instance")},
            {"prompt_description": t("ERPNext - Restore a backup")},
            {"section": t("Inventory")},
            {"prompt_description": t("ERPNext - List the instances")},
            {"prompt_description": t("ERPNext - Remove an instance")},
            {
                "prompt_description": t(
                    "ERPNext - Find installations (local or SSH)"
                )
            },
            {"section": t("Containers")},
            {
                "prompt_description": t(
                    "ERPNext - Docker / Podman: start, stop, status, logs"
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
                self.prompt_install_erpnext()
            elif status == "2":
                self._erpnext_step(step="run", action="start")
            elif status == "3":
                self._erpnext_step(step="run", action="stop")
            elif status == "4":
                self._erpnext_step(step="run", action="restart")
            elif status == "5":
                self._erpnext_step(step="run", action="status")
            elif status == "6":
                self._erpnext_step(step="run", action="logs")
            elif status == "7":
                self._erpnext_step(step="open_web")
            elif status == "8":
                self._erpnext_step(step="credentials")
            elif status == "9":
                self._erpnext_step(step="pin")
            elif status == "10":
                self._erpnext_step(step="upgrade")
            elif status == "11":
                self._erpnext_step(step="doctor")
            elif status == "12":
                self._erpnext_step(step="integrity")
            elif status == "13":
                self._erpnext_step(step="backup")
            elif status == "14":
                self._erpnext_step(step="restore")
            elif status == "15":
                self._erpnext_step(step="fleet_list")
            elif status == "16":
                self._erpnext_step(step="remove")
            elif status == "17":
                self._erpnext_step(step="detect")
            elif status == "18":
                self._erpnext_step(step="compose")
            else:
                print(t("Command not found !"))
