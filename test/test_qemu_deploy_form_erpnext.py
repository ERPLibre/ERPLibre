#!/usr/bin/env python3
# © 2026 TechnoLibre (http://www.technolibre.ca)
# License AGPL-3.0 or later (http://www.gnu.org/licenses/agpl)
"""Le profil ERPNext dans les deux écrans de déploiement : offert par le
registre en version 16, la case Production grisée, ses applications
optionnelles en cases décochées qui changent la commande du choix commun
comme celle d'une rangée, une rangée Debian 12 refusée par son nom, et un
plan Debian 13 déployé avec ses options et son disque."""

import asyncio
import sys
import unittest
from pathlib import Path

sys.argv = ["todo.py"]
sys.path.insert(0, str(Path(__file__).resolve().parent))
from test_qemu_deploy_form_tryton import (  # noqa: E402
    CTX,
    DEBIAN_12,
    DEBIAN_13,
    FORMES,
    UBUNTU,
    commun,
    fabrique,
    scenario,
    versions_offertes,
)
from test_todo_deploy_form_parity import TEXTUAL  # noqa: E402

from script.todo.qemu_erp import APP_ERPNEXT, APP_ODOO, access  # noqa: E402
from script.todo.qemu_erp import erpnext as en  # noqa: E402
from script.todo.todo_i18n import t  # noqa: E402

CMD = en.install_cmd("16")
AVEC_CRM = en.install_cmd("16", apps=("crm",))
CASES = [f"#f_appopt_erpnext_{k}" for k in ("hrms", "crm", "payments")]


async def coche(app, pilote, cle, valeur=True):
    from textual.widgets import Checkbox

    app.query_one(f"#f_appopt_erpnext_{cle}", Checkbox).value = valeur
    await pilote.pause()
    await pilote.pause()


def cases(app):
    """{id: (montrée, cochée, grisée)} des cases des options d'ERPNext."""
    from textual.widgets import Checkbox

    sortie = {}
    for sel in CASES:
        case = app.query_one(sel, Checkbox)
        sortie[sel] = (case.display, case.value, case.disabled)
    return sortie


@unittest.skipUnless(TEXTUAL, "Textual absent")
class TestLesEcrans(unittest.TestCase):
    def test_erpnext_16_is_offered_with_production_and_web_access(self):
        for nom in FORMES:
            with self.subTest(nom):

                async def gestes(app, pilote, vu):
                    from textual.widgets import Checkbox

                    case = app.query_one("#f_prod", Checkbox)
                    case.value = True
                    vu["odoo"] = cases(app)
                    await commun(app, pilote, APP_ERPNEXT)
                    vu["versions"] = versions_offertes(app)
                    vu["grise"] = case.disabled
                    vu["note"] = app.query_one("#t_prod_note").display
                    vu["acces"] = app.query_one("#f_access").display
                    vu["direct"] = dict(
                        (v, str(l))
                        for l, v in app.query_one("#f_access")._options
                    ).get(access.DIRECT)
                    vu["erpnext"] = cases(app)
                    vu["install"] = app._form_values()["install"]

                vu = scenario(nom, [DEBIAN_13], gestes)
                self.assertEqual(["16"], [str(v) for v in vu["versions"]])
                self.assertFalse(vu["grise"])
                self.assertFalse(vu["note"])
                self.assertTrue(vu["acces"])
                self.assertIn(":8000", vu["direct"])
                for sel in CASES:
                    self.assertFalse(vu["odoo"][sel][0], sel)
                    self.assertEqual((True, False, False), vu["erpnext"][sel])
                install = vu["install"]
                self.assertTrue(install["prod"])
                self.assertEqual(access.SELF_SIGNED, install["access"])
                self.assertEqual(
                    (CMD, APP_ERPNEXT, "16"),
                    tuple(install[k] for k in ("cmd", "app", "version")),
                )
                self.assertEqual(
                    {"hrms": False, "crm": False, "payments": False},
                    install["options"],
                )

    def test_a_ticked_option_changes_the_common_command(self):
        for nom in FORMES:
            with self.subTest(nom):

                async def gestes(app, pilote, vu):
                    await commun(app, pilote, APP_ERPNEXT)
                    await coche(app, pilote, "crm")
                    vu["install"] = app._form_values()["install"]
                    vu["rangee"] = app._row_cmd(0)
                    await commun(app, pilote, APP_ODOO)
                    vu["odoo"] = app._form_values()["install"]
                    vu["cachees"] = cases(app)
                    await commun(app, pilote, APP_ERPNEXT)
                    vu["retour"] = app._form_values()["install"]["cmd"]

                vu = scenario(nom, [DEBIAN_13], gestes)
                install = vu["install"]
                self.assertEqual(AVEC_CRM, install["cmd"])
                self.assertEqual(AVEC_CRM, vu["rangee"])
                self.assertEqual(
                    {"hrms": False, "crm": True, "payments": False},
                    install["options"],
                )
                self.assertEqual(
                    f"{t(en.PROFILE_LABEL) % '16'} + CRM", install["label"]
                )
                self.assertEqual(APP_ODOO, vu["odoo"]["app"])
                self.assertEqual({}, vu["odoo"]["options"])
                # Cachée, la case garde sa coche : elle revient avec ERPNext.
                self.assertEqual(
                    (False, True), vu["cachees"]["#f_appopt_erpnext_crm"][:2]
                )
                self.assertEqual(AVEC_CRM, vu["retour"])

    def test_a_row_that_picks_erpnext_follows_the_boxes(self):
        for nom in FORMES:
            with self.subTest(nom):

                async def gestes(app, pilote, vu):
                    from textual.widgets import Select

                    app.query_one("#v0_erp", Select).value = APP_ERPNEXT
                    await pilote.pause()
                    await pilote.pause()
                    vu["avant"] = app._row_cmd(0)
                    vu["montrees"] = cases(app)
                    await coche(app, pilote, "hrms")
                    vu["apres"] = app._row_cmd(0)
                    vu["commun"] = app._profile_cmd()
                    vu["champs"] = app._row_install_fields(0)

                vu = scenario(nom, [DEBIAN_13], gestes)
                self.assertEqual(CMD, vu["avant"])
                for sel in CASES:
                    self.assertTrue(vu["montrees"][sel][0], sel)
                self.assertEqual(
                    en.install_cmd("16", apps=("hrms",)), vu["apres"]
                )
                self.assertIn("install_odoo", vu["commun"])
                self.assertEqual(APP_ERPNEXT, vu["champs"]["app"])
                self.assertTrue(vu["champs"]["app_options"]["hrms"])

    def test_a_debian_12_row_says_why(self):
        for nom in FORMES:
            with self.subTest(nom):

                async def gestes(app, pilote, vu):
                    await commun(app, pilote, APP_ERPNEXT)
                    vu["tetes"] = {
                        (r["vm"]["distro"], r["vm"]["version"]): app._row_head(
                            i, r
                        )
                        for i, r in enumerate(app.rows)
                    }

                tetes = scenario(nom, [UBUNTU, DEBIAN_12], gestes)["tetes"]
                self.assertIn(
                    f"✗ {en.distro_refusal('debian', '12', 'amd64')}",
                    tetes[DEBIAN_12],
                )
                self.assertNotIn("✗", tetes[UBUNTU])

    def test_the_plan_counts_erpnext_s_disk(self):
        for nom in FORMES:
            with self.subTest(nom):

                async def gestes(app, pilote, vu):
                    vu["odoo"] = app.rows[0]["disk_gb"]
                    await commun(app, pilote, APP_ERPNEXT)
                    vu["erpnext"] = app.rows[0]["disk_gb"]

                vu = scenario(nom, [DEBIAN_13], gestes)
                self.assertEqual(en.EXTRA_DISK_GB, vu["erpnext"] - vu["odoo"])

    def test_a_debian_13_plan_deploys_erpnext_with_its_apps(self):
        async def gestes(app, pilote, vu):
            await commun(app, pilote, APP_ERPNEXT)
            await coche(app, pilote, "crm")
            await coche(app, pilote, "payments")
            app.action_deploy()
            await pilote.pause()
            vu["spec"] = app._result["spec"]

        spec = scenario("qemu", [DEBIAN_13], gestes)["spec"]
        install = spec["install"]
        self.assertEqual(
            en.install_cmd("16", apps=("crm", "payments")), install["cmd"]
        )
        self.assertEqual(APP_ERPNEXT, install["app"])
        self.assertEqual(
            {"hrms": False, "crm": True, "payments": True}, install["options"]
        )
        self.assertFalse(install["prod"])
        # La RAM de la VM est relevée au minimum d'ERPNext au déploiement
        # (raise_app_ram), pas par le formulaire.
        self.assertTrue(spec["vms"])


@unittest.skipUnless(TEXTUAL, "Textual absent")
class TestLHistorique(unittest.TestCase):
    def _annuler_puis_refaire(self, nom):
        """(commande cochée, après ctrl+z, après ctrl+y) du choix commun
        sur l'écran `nom`, une case crm cochée puis annulée et refaite."""

        async def corps():
            from textual.widgets import SelectionList

            ctx = CTX[nom]
            app = fabrique(nom)(ctx, run_app=False)
            rang = next(
                i
                for i, e in enumerate(ctx["catalog"]["amd64"])
                if (e["distro"], e["version"]) == DEBIAN_13
            )
            async with app.run_test(size=(220, 70)) as pilote:
                await pilote.pause()
                liste = app.query_one(SelectionList)
                liste.select(liste.get_option_at_index(rang).value)
                await pilote.pause()
                await commun(app, pilote, APP_ERPNEXT)
                app._hist_settle()
                await coche(app, pilote, "crm")
                app._hist_settle()
                avec = (app._profile_cmd(), cases(app)[CASES[1]][1])
                app.action_undo()
                await pilote.pause()
                await pilote.pause()
                sans = (app._profile_cmd(), cases(app)[CASES[1]][1])
                app.action_redo()
                await pilote.pause()
                await pilote.pause()
                refait = (app._profile_cmd(), cases(app)[CASES[1]][1])
                return avec, sans, refait

        return asyncio.run(corps())

    def test_undo_restores_the_ticked_option(self):
        """ctrl+z décoche la case et rend la commande sans l'option,
        ctrl+y la recoche et la lui rend, sur les deux écrans."""
        for nom in FORMES:
            with self.subTest(nom):
                avec, sans, refait = self._annuler_puis_refaire(nom)
                self.assertEqual((AVEC_CRM, True), avec)
                self.assertEqual((CMD, False), sans)
                self.assertEqual((AVEC_CRM, True), refait)


if __name__ == "__main__":
    unittest.main(verbosity=2)
