#!/usr/bin/env python3
# © 2026 TechnoLibre (http://www.technolibre.ca)
# License AGPL-3.0 or later (http://www.gnu.org/licenses/agpl)
"""Le profil Tryton dans les deux écrans de déploiement : offert par le
registre en version 8.0, la case Production grisée, une rangée Debian 12
refusée par son nom, et un plan Debian 13 déployé en développement."""

import asyncio
import contextlib
import io
import sys
import unittest
from pathlib import Path
from unittest import mock

sys.argv = ["todo.py"]
sys.path.insert(0, str(Path(__file__).resolve().parent))
from test_todo_deploy_form_parity import (  # noqa: E402
    TEXTUAL,
    contexte_proxmox,
    todo_muet,
)

from script.todo import qemu_erp as erp  # noqa: E402
from script.todo.qemu_erp import APP_ODOO, APP_TRYTON  # noqa: E402
from script.todo.qemu_erp import tryton as tq  # noqa: E402

FORMES = ("qemu", "proxmox")
DEBIAN_13 = ("debian", "13")
DEBIAN_12 = ("debian", "12")
UBUNTU = ("ubuntu", "24.04")


def contextes():
    todo = todo_muet()
    with contextlib.redirect_stdout(io.StringIO()):
        qemu = todo._qemu_form_context(todo._qemu_import_module())
    pve = contexte_proxmox(todo)
    pve["install_profiles"] = todo._qemu_install_profiles()
    # Le catalogue de l'hôte Proxmox factice ne porte qu'une Ubuntu : les
    # systèmes que ces tests cochent y sont ajoutés, sur le même modèle.
    pve["catalog"] = {
        "amd64": pve["catalog"]["amd64"]
        + [
            {
                "distro": d,
                "version": v,
                "arch": "amd64",
                "name": f"erplibre-{d}-{v.replace('.', '')}",
                "ram": 2048,
                "disk": "20G",
            }
            for d, v in (DEBIAN_13, DEBIAN_12, UBUNTU)
        ]
    }
    return {"qemu": qemu, "proxmox": pve}


CTX = contextes() if TEXTUAL else {}


def fabrique(nom):
    if nom == "qemu":
        from script.todo.qemu_deploy_form import run_deploy_form

        return run_deploy_form
    from script.todo.proxmox_deploy_form import run_proxmox_form

    return run_proxmox_form


def scenario(nom, systemes, gestes):
    """Coche les systèmes (distro, version) du catalogue, puis joue
    `gestes`."""
    ctx = CTX[nom]
    rangs = {}
    for i, e in enumerate(ctx["catalog"]["amd64"]):
        rangs.setdefault((e["distro"], e["version"]), i)
    vu = {}

    async def corps():
        from textual.widgets import SelectionList

        app = fabrique(nom)(ctx, run_app=False)
        async with app.run_test(size=(220, 70)) as pilote:
            await pilote.pause()
            liste = app.query_one(SelectionList)
            for s in systemes:
                liste.select(liste.get_option_at_index(rangs[s]).value)
            await pilote.pause()
            await pilote.pause()
            await gestes(app, pilote, vu)

    asyncio.run(corps())
    return vu


async def commun(app, pilote, cle):
    from textual.widgets import Select

    app.query_one("#f_erp", Select).value = cle
    await pilote.pause()
    await pilote.pause()


def versions_offertes(app):
    from textual.widgets import Select

    return [v for _l, v in app.query_one("#f_version", Select)._options]


@unittest.skipUnless(TEXTUAL, "Textual absent")
class TestLesEcrans(unittest.TestCase):
    def test_the_catalogue_has_the_systems_these_tests_pick(self):
        for nom in FORMES:
            cles = {
                (e["distro"], e["version"])
                for e in CTX[nom]["catalog"]["amd64"]
            }
            for s in (DEBIAN_13, DEBIAN_12, UBUNTU):
                self.assertIn(s, cles, nom)

    def test_tryton_8_0_is_offered_with_production_and_web_access(self):
        for nom in FORMES:
            with self.subTest(nom):

                async def gestes(app, pilote, vu):
                    from textual.widgets import Checkbox

                    case = app.query_one("#f_prod", Checkbox)
                    case.value = True
                    await commun(app, pilote, APP_TRYTON)
                    vu["versions"] = versions_offertes(app)
                    vu["grise"] = case.disabled
                    vu["note"] = app.query_one("#t_prod_note").display
                    vu["acces"] = app.query_one("#f_access").display
                    vu["direct"] = dict(
                        (v, str(l))
                        for l, v in app.query_one("#f_access")._options
                    ).get(erp.access.DIRECT)
                    vu["install"] = app._form_values()["install"]
                    await commun(app, pilote, APP_ODOO)
                    vu["rendu"] = case.disabled

                vu = scenario(nom, [DEBIAN_13], gestes)
                self.assertEqual(["8.0"], [str(v) for v in vu["versions"]])
                self.assertFalse(vu["grise"])
                self.assertFalse(vu["note"])
                self.assertTrue(vu["acces"])
                self.assertIn(":8000", vu["direct"])
                install = vu["install"]
                self.assertTrue(install["prod"])
                self.assertEqual(erp.access.SELF_SIGNED, install["access"])
                self.assertEqual(
                    (tq.install_cmd("8.0"), APP_TRYTON, "8.0"),
                    tuple(install[k] for k in ("cmd", "app", "version")),
                )
                self.assertFalse(vu["rendu"])

    def test_a_debian_12_row_says_why(self):
        for nom in FORMES:
            with self.subTest(nom):

                async def gestes(app, pilote, vu):
                    await commun(app, pilote, APP_TRYTON)
                    vu["tetes"] = {
                        (r["vm"]["distro"], r["vm"]["version"]): app._row_head(
                            i, r
                        )
                        for i, r in enumerate(app.rows)
                    }

                tetes = scenario(nom, [UBUNTU, DEBIAN_12], gestes)["tetes"]
                self.assertIn(
                    f"✗ {tq.distro_refusal('debian', '12', 'amd64')}",
                    tetes[DEBIAN_12],
                )
                self.assertNotIn("✗", tetes[UBUNTU])

    def test_f5_refuses_debian_12_and_deploys_nothing(self):
        for nom in FORMES:
            with self.subTest(nom):

                async def gestes(app, pilote, vu):
                    await commun(app, pilote, APP_TRYTON)
                    with mock.patch.object(type(app), "notify") as dit:
                        app.action_deploy()
                        await pilote.pause()
                    vu["dit"] = " ".join(
                        str(c.args[0]) for c in dit.call_args_list
                    )
                    vu["spec"] = (
                        app._result["spec"] if nom == "qemu" else app.result
                    )

                vu = scenario(nom, [DEBIAN_12], gestes)
                self.assertIsNone(vu["spec"])
                self.assertIn("debian 12", vu["dit"])

    def test_a_debian_13_plan_deploys_tryton_in_production(self):
        async def gestes(app, pilote, vu):
            from textual.widgets import Checkbox

            app.query_one("#f_prod", Checkbox).value = True
            await commun(app, pilote, APP_TRYTON)
            app.action_deploy()
            await pilote.pause()
            vu["spec"] = app._result["spec"]

        spec = scenario("qemu", [DEBIAN_13], gestes)["spec"]
        install = spec["install"]
        self.assertEqual(tq.install_cmd("8.0"), install["cmd"])
        self.assertEqual(APP_TRYTON, install["app"])
        self.assertTrue(install["prod"])


if __name__ == "__main__":
    unittest.main(verbosity=2)
