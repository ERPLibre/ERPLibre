#!/usr/bin/env python3
# © 2026 TechnoLibre (http://www.technolibre.ca)
# License AGPL-3.0 or later (http://www.gnu.org/licenses/agpl)
"""Sorties d'Odoo et de Tryton que les tests comparent à un état figé.

outputs(racine) rend {clé: texte} : le site nginx d'Odoo par version et de
Tryton, pour chaque variante d'options de VARIANTES ; la commande distante
d'une VM Odoo et d'une VM Tryton, en développement et en production pour
chaque mode d'accès web ; le guide de connexion (/etc/motd) des mêmes
VM. Le fichier GOLDEN, sous fixtures/, en garde une copie ;
test_golden_web_outputs compare le code du dépôt à cette copie, et non le
code à lui-même, sous la forme de pack().

Les sorties ne dépendent que du code : la langue est posée à « fr »,
l'éditeur de l'hôte à « vim », et l'archive base64 du kit nginx, qui
embarque tous les gabarits de script/nginx (ceux d'un ERP ajouté
compris), est remplacée par KIT. Les gabarits du kit se comparent un à un
dans test_qemu_web_access.

Le module n'importe le dépôt qu'à l'appel, depuis `racine` : le même code
régénère la copie depuis l'arbre d'un commit extrait ailleurs, par
« python3 -I golden_web_outputs.py <racine> <sortie.json> ».
"""

import hashlib
import importlib.util
import json
import os
import re
import shlex
import subprocess
import sys
import tempfile
from pathlib import Path

GOLDEN = (
    Path(__file__).resolve().parent / "fixtures" / "golden_web_outputs.json"
)
NGX_PY = "script/nginx/deploy_nginx_and_certbot.py"
# Valeurs inventées, dans les noms réservés à la documentation.
DOMAINE = "erp.example.org"
COURRIEL = "admin@example.org"
SSL_AUTO = (
    "--ssl_exist",
    "--force_ssl_dir",
    "/etc/ssl/erplibre",
    "--no_certbot_options",
)
# (nom, options) des sites rendus pour chaque ERP.
VARIANTES = (
    ("http", ()),
    ("selfsigned", SSL_AUTO),
    ("behind_tls_proxy", ("--behind_tls_proxy",)),
    ("ports", ("--default_port_http", "8100")),
    ("selfsigned_ports", (*SSL_AUTO, "--default_port_http", "8100")),
)
ODOO_VERSIONS = ("12.0", "13.0", "14.0", "15.0", "16.0", "17.0", "18.0")
ODOO_CMDS = {
    "odoo18": "make install_os && make install_odoo_18",
    "odoo16": "make install_os && make install_odoo_16",
}
# None : un bloc d'installation sans « access », écrit avant ce choix.
MODES = (None, "direct", "selfsigned", "http", "letsencrypt")
KIT = "<KIT>"
_KIT_RE = re.compile(r"(printf %s )(\S+)( \| base64 -d)")


def _sans_kit(cmd):
    """`cmd` où l'archive base64 du kit nginx devient KIT."""
    return _KIT_RE.sub(lambda m: m.group(1) + KIT + m.group(3), cmd)


def _site(racine, options):
    """Le site que le script de `racine` écrit avec `options`."""
    with tempfile.TemporaryDirectory() as tmp:
        conf = os.path.join(tmp, "site")
        r = subprocess.run(
            [
                sys.executable,
                NGX_PY,
                "--generate_nginx",
                "--default_server",
                "--nginx_conf",
                conf,
                "--domain",
                DOMAINE,
                *options,
            ],
            cwd=racine,
            capture_output=True,
            text=True,
        )
        if r.returncode:
            return f"exit {r.returncode}\n{r.stderr}"
        return Path(conf).read_text()


def nginx_sites(racine):
    """{"nginx/<erp>/<variante>": site} d'Odoo par version et de Tryton."""
    sortie = {}
    erps = [(f"odoo-{v}", ("--odoo_version", v)) for v in ODOO_VERSIONS]
    erps.append(("tryton", ("--erp", "tryton")))
    for nom, opts in erps:
        for variante, options in VARIANTES:
            sortie[f"nginx/{nom}/{variante}"] = _site(
                racine, (*opts, *options)
            )
    return sortie


def _web(mode):
    if mode is None:
        return None
    return {"access": mode, "domain": DOMAINE, "email": COURRIEL}


def remote_cmds(todo, cmds):
    """{"remote/<profil>/<dev|prod>/<mode>": commande} des profils
    `cmds` {nom: commande}."""
    sortie = {}
    for nom, cmd in cmds.items():
        sortie[f"remote/{nom}/dev"] = _sans_kit(
            todo._qemu_erplibre_remote_cmd("develop", cmd, False)
        )
        for mode in MODES:
            sortie[f"remote/{nom}/prod/{mode or 'none'}"] = _sans_kit(
                todo._qemu_erplibre_remote_cmd(
                    "develop", cmd, True, web_access=_web(mode)
                )
            )
    return sortie


def motds(dq):
    """{"motd/<erp>/<lang>/<dev|prod>/<mode>": guide} d'Odoo et de
    Tryton."""
    sortie = {}
    for app, make in (("odoo", "install_odoo_18"), ("tryton", "")):
        for lang in ("fr", "en"):
            base = f"motd/{app}/{lang}"
            sortie[f"{base}/dev"] = dq.build_motd(
                "debian",
                "13",
                "amd64",
                lang,
                "~/git/erplibre",
                make,
                "vim",
                app=app,
            )
            for mode in MODES[1:]:
                sortie[f"{base}/prod/{mode}"] = dq.build_motd(
                    "ubuntu",
                    "24.04",
                    "amd64",
                    lang,
                    "/opt/erplibre",
                    make,
                    "vim",
                    app=app,
                    access=mode,
                    domain=DOMAINE if mode == "letsencrypt" else "",
                )
    return sortie


def outputs(racine):
    """{clé: texte} de toutes les sorties figées, rendues par le code de
    `racine`, importé depuis sys.path."""
    racine = Path(racine).resolve()
    if str(racine) not in sys.path:
        sys.path.insert(0, str(racine))
    from script.todo import todo_i18n
    from script.todo.qemu_erp import tryton as tq
    from script.todo.todo import TODO

    spec = importlib.util.spec_from_file_location(
        "deploy_qemu_golden", racine / "script" / "qemu" / "deploy_qemu.py"
    )
    dq = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(dq)
    langue = todo_i18n._current_lang
    todo_i18n._current_lang = "fr"
    try:
        todo = TODO.__new__(TODO)
        todo._qemu_editor_pkg = lambda: "vim"
        cmds = dict(ODOO_CMDS, tryton=tq.install_cmd("8.0"))
        sortie = nginx_sites(racine)
        sortie.update(remote_cmds(todo, cmds))
        sortie.update(motds(dq))
    finally:
        todo_i18n._current_lang = langue
    return sortie


def pack(sorties):
    """La forme du fichier GOLDEN : {"outputs": {clé: empreinte},
    "texts": {empreinte: texte}}. Un texte rendu à l'identique par
    plusieurs clés (le site de deux versions d'Odoo) n'y figure qu'une
    fois ; l'empreinte est le sha256 du texte."""
    cles, textes = {}, {}
    for cle, texte in sorties.items():
        empreinte = hashlib.sha256(texte.encode()).hexdigest()
        cles[cle] = empreinte
        textes[empreinte] = texte
    return {"outputs": cles, "texts": textes}


def unpack(contenu):
    """{clé: texte} du contenu `contenu` du fichier GOLDEN (pack)."""
    return {
        cle: contenu["texts"][empreinte]
        for cle, empreinte in contenu["outputs"].items()
    }


def main(argv):
    """Écrit pack(outputs(argv[0])) en JSON dans argv[1]."""
    racine, sortie = argv
    os.chdir(racine)
    texte = json.dumps(pack(outputs(racine)), indent=2, sort_keys=True)
    Path(sortie).write_text(texte + "\n", encoding="utf-8")
    print(shlex.join(["wrote", sortie]))


if __name__ == "__main__":
    main(sys.argv[1:])
