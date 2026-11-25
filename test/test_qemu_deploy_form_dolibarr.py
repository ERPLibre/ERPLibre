#!/usr/bin/env python3
# © 2026 TechnoLibre (http://www.technolibre.ca)
# License AGPL-3.0 or later (http://www.gnu.org/licenses/agpl)
"""Le profil Dolibarr dans les deux écrans de déploiement : la case
Production se grise et dit pourquoi, un système refusé est nommé sur sa
rangée, et F5 ne déploie rien qui serait refusé. L'écran « Configurer
Dolibarr… » (F10) porte la configuration commune et celle d'une rangée
jusqu'à la spec, l'historique la défait, le rappel la reçoit."""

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

from script.dolibarr import lib_dolibarr  # noqa: E402
from script.dolibarr import setup_config as sc  # noqa: E402
from script.todo import qemu_dolibarr as qd  # noqa: E402

NIXOS = {
    "distro": "nixos",
    "version": "25.11",
    "arch": "amd64",
    "name": "erplibre-nixos-2511",
    "ram": 2048,
    "disk": "40G",
}
FORMES = ("qemu", "proxmox")


def contextes():
    todo = todo_muet()
    profils = todo._qemu_install_profiles()
    with contextlib.redirect_stdout(io.StringIO()):
        qemu = todo._qemu_form_context(todo._qemu_import_module())
    pve = contexte_proxmox(todo)
    pve["install_profiles"] = profils
    pve["catalog"] = {"amd64": pve["catalog"]["amd64"] + [NIXOS]}
    doli = next(i for i, (_l, c) in enumerate(profils) if c == qd.INSTALL_CMD)
    return {"qemu": qemu, "proxmox": pve}, doli


CTX, DOLI = contextes() if TEXTUAL else ({}, 0)


def fabrique(nom):
    if nom == "qemu":
        from script.todo.qemu_deploy_form import run_deploy_form

        return run_deploy_form
    from script.todo.proxmox_deploy_form import run_proxmox_form

    return run_proxmox_form


def scenario(nom, distros, gestes, ctx=None):
    ctx = CTX[nom] if ctx is None else ctx
    rangs = {}
    for i, e in enumerate(ctx["catalog"]["amd64"]):
        rangs.setdefault(e["distro"], i)
    vu = {}

    async def corps():
        from textual.widgets import SelectionList

        app = fabrique(nom)(ctx, run_app=False)
        async with app.run_test(size=(220, 70)) as pilote:
            await pilote.pause()
            liste = app.query_one(SelectionList)
            for d in distros:
                liste.select(liste.get_option_at_index(rangs[d]).value)
            await pilote.pause()
            await pilote.pause()
            await gestes(app, pilote, vu)

    asyncio.run(corps())
    return vu


async def commun(app, pilote, rang):
    from textual.widgets import Select

    app.query_one("#f_profile_install", Select).value = rang
    await pilote.pause()
    await pilote.pause()


def spec_rendue(nom, app):
    return app._result["spec"] if nom == "qemu" else app.result


@unittest.skipUnless(TEXTUAL, "Textual absent")
class TestLaProduction(unittest.TestCase):
    def test_choosing_dolibarr_greys_production_and_says_why(self):
        for nom in FORMES:
            with self.subTest(nom):

                async def gestes(app, pilote, vu):
                    from textual.widgets import Checkbox

                    case = app.query_one("#f_prod", Checkbox)
                    case.value = True
                    await commun(app, pilote, DOLI)
                    vu["grise"] = case.disabled
                    vu["note"] = app.query_one("#t_prod_note").display
                    vu["prod"] = app._form_values()["install"]["prod"]
                    await commun(app, pilote, 0)
                    vu["rendu"] = (
                        case.disabled,
                        app._form_values()["install"]["prod"],
                        app.query_one("#t_prod_note").display,
                    )

                vu = scenario(nom, ["ubuntu"], gestes)
                self.assertTrue(vu["grise"])
                self.assertTrue(vu["note"])
                self.assertFalse(vu["prod"])
                self.assertEqual((False, True, False), vu["rendu"])


@unittest.skipUnless(TEXTUAL, "Textual absent")
class TestLesSystemesRefuses(unittest.TestCase):
    def test_a_nixos_row_says_why(self):
        for nom in FORMES:
            with self.subTest(nom):

                async def gestes(app, pilote, vu):
                    await commun(app, pilote, DOLI)
                    vu["tetes"] = {
                        r["vm"]["distro"]: app._row_head(i, r)
                        for i, r in enumerate(app.rows)
                    }

                tetes = scenario(nom, ["ubuntu", "nixos"], gestes)["tetes"]
                self.assertIn(
                    f"✗ {qd.distro_refusal('nixos')}", tetes["nixos"]
                )
                self.assertNotIn("✗", tetes["ubuntu"])

    def test_f5_refuses_and_deploys_nothing(self):
        for nom in FORMES:
            with self.subTest(nom):

                async def gestes(app, pilote, vu):
                    await commun(app, pilote, DOLI)
                    with mock.patch.object(type(app), "notify") as dit:
                        app.action_deploy()
                        await pilote.pause()
                    vu["dit"] = " ".join(
                        str(c.args[0]) for c in dit.call_args_list
                    )
                    vu["spec"] = spec_rendue(nom, app)

                vu = scenario(nom, ["ubuntu", "nixos"], gestes)
                self.assertIsNone(vu["spec"])
                self.assertIn(t_nixos(), vu["dit"])

    def test_a_per_vm_choice_is_judged_too(self):
        for nom in FORMES:
            with self.subTest(nom):

                async def gestes(app, pilote, vu):
                    from textual.widgets import Select

                    i = next(
                        k
                        for k, r in enumerate(app.rows)
                        if r["vm"]["distro"] == "nixos"
                    )
                    app.query_one(f"#v{i}_prof", Select).value = DOLI
                    await pilote.pause()
                    await pilote.pause()
                    vu["tete"] = app._row_head(i, app.rows[i])

                vu = scenario(nom, ["ubuntu", "nixos"], gestes)
                self.assertIn("✗", vu["tete"])

    def test_a_supported_plan_deploys_dolibarr_in_dev(self):
        async def gestes(app, pilote, vu):
            from textual.widgets import Checkbox

            app.query_one("#f_prod", Checkbox).value = True
            await commun(app, pilote, DOLI)
            app.action_deploy()
            await pilote.pause()
            vu["spec"] = app._result["spec"]

        install = scenario("qemu", ["ubuntu"], gestes)["spec"]["install"]
        self.assertEqual(qd.INSTALL_CMD, install["cmd"])
        self.assertFalse(install["prod"])


# Une société inventée, pour que la spec la reconnaisse sans ambiguïté.
NOM_COMMUN = "Atelier Ficelle Ondine"
NOM_RANGEE = "Comptoir Ondine Bis"


def ctx_dolibarr(nom, recu):
    """Le contexte de l'écran `nom`, avec une configuration de départ connue
    et un rappel qui consigne dans `recu` au lieu d'écrire sur le disque."""
    ctx = dict(CTX[nom])
    ctx["defaults"] = dict(ctx.get("defaults") or {})
    ctx["defaults"]["dolibarr"] = sc.normalize(sc.FICTIVE)
    ctx["dolibarr_sink"] = recu.append
    return ctx


async def calme(pilote, n=4):
    for _ in range(n):
        await pilote.pause()


async def ouvrir_et_saisir(app, pilote, nom_societe, enregistrer=True):
    """Dans l'écran ouvert : écrit le nom de la société, puis enregistre."""
    from textual.widgets import Input

    await calme(pilote)
    ecran = app.screen
    ecran.query_one("#dlb_name", Input).value = nom_societe
    await calme(pilote)
    if enregistrer:
        ecran.query_one("#dlb_save").press()
        await calme(pilote)


@unittest.skipUnless(TEXTUAL, "Textual absent")
class TestLaConfigurationDolibarr(unittest.TestCase):
    def test_f10_opens_the_screen_only_for_dolibarr(self):
        for nom in FORMES:
            with self.subTest(nom):

                async def gestes(app, pilote, vu):
                    await commun(app, pilote, 0)
                    await pilote.press("f10")
                    await calme(pilote)
                    vu["odoo"] = app.screen.__class__.__name__
                    await commun(app, pilote, DOLI)
                    await pilote.press("f10")
                    await calme(pilote)
                    vu["doli"] = app.screen.__class__.__name__

                vu = scenario(nom, ["ubuntu"], gestes, ctx_dolibarr(nom, []))
                self.assertNotEqual("DolibarrScreen", vu["odoo"])
                self.assertEqual("DolibarrScreen", vu["doli"])

    def test_saved_config_reaches_the_spec(self):
        for nom in FORMES:
            with self.subTest(nom):

                async def gestes(app, pilote, vu):
                    await commun(app, pilote, DOLI)
                    await pilote.press("f10")
                    await ouvrir_et_saisir(app, pilote, NOM_COMMUN)
                    vu["ecran"] = app.screen.__class__.__name__
                    app.action_deploy()
                    await pilote.pause()
                    vu["spec"] = spec_rendue(nom, app)

                vu = scenario(nom, ["ubuntu"], gestes, ctx_dolibarr(nom, []))
                self.assertNotEqual("DolibarrScreen", vu["ecran"])
                dolibarr = vu["spec"]["install"]["dolibarr"]
                self.assertEqual(NOM_COMMUN, dolibarr["company"]["name"])
                self.assertEqual([], sc.validate(dolibarr))

    def test_odoo_alone_carries_no_dolibarr_config(self):
        for nom in FORMES:
            with self.subTest(nom):

                async def gestes(app, pilote, vu):
                    await commun(app, pilote, 0)
                    vu["install"] = app._form_values()["install"]

                vu = scenario(nom, ["ubuntu"], gestes, ctx_dolibarr(nom, []))
                self.assertNotIn("dolibarr", vu["install"])

    def test_row_override_reaches_the_vm(self):
        for nom in FORMES:
            with self.subTest(nom):

                async def gestes(app, pilote, vu):
                    await commun(app, pilote, DOLI)
                    app.action_dolibarr_config_row(0)
                    await ouvrir_et_saisir(app, pilote, NOM_RANGEE)
                    vu["tete"] = app._row_head(0, app.rows[0])
                    app.action_deploy()
                    await pilote.pause()
                    vu["spec"] = spec_rendue(nom, app)

                vu = scenario(nom, ["ubuntu"], gestes, ctx_dolibarr(nom, []))
                spec = vu["spec"]
                self.assertEqual(
                    NOM_RANGEE, spec["vms"][0]["dolibarr"]["company"]["name"]
                )
                self.assertEqual(
                    sc.FICTIVE["company"]["name"],
                    spec["install"]["dolibarr"]["company"]["name"],
                )
                self.assertIn("✎", vu["tete"])

    def test_the_row_button_shows_only_on_dolibarr_rows(self):
        for nom in FORMES:
            with self.subTest(nom):

                async def gestes(app, pilote, vu):
                    await commun(app, pilote, 0)
                    await calme(pilote)
                    vu["odoo"] = app.query_one("#v0_dlb").display
                    await commun(app, pilote, DOLI)
                    await calme(pilote)
                    vu["doli"] = app.query_one("#v0_dlb").display

                vu = scenario(nom, ["ubuntu"], gestes, ctx_dolibarr(nom, []))
                self.assertFalse(vu["odoo"])
                self.assertTrue(vu["doli"])

    def test_undo_restores_the_previous_config(self):
        for nom in FORMES:
            with self.subTest(nom):

                async def gestes(app, pilote, vu):
                    await commun(app, pilote, DOLI)
                    await calme(pilote)
                    app._hist_settle()
                    await pilote.press("f10")
                    await ouvrir_et_saisir(app, pilote, NOM_COMMUN)
                    vu["apres"] = app.dolibarr_config["company"]["name"]
                    await pilote.press("ctrl+z")
                    await calme(pilote)
                    vu["annule"] = app.dolibarr_config["company"]["name"]
                    vu["resume"] = str(
                        app.query_one("#t_dolibarr_sum").content
                    )
                    vu["libelle"] = app._hist.entries[-1]["label"]

                vu = scenario(nom, ["ubuntu"], gestes, ctx_dolibarr(nom, []))
                self.assertEqual(NOM_COMMUN, vu["apres"])
                self.assertEqual(sc.FICTIVE["company"]["name"], vu["annule"])
                self.assertNotIn(NOM_COMMUN, vu["resume"])
                self.assertIn(t_key("Dolibarr configuration"), vu["libelle"])

    def test_sink_receives_the_saved_config(self):
        for nom in FORMES:
            with self.subTest(nom):
                recu = []

                async def gestes(app, pilote, vu):
                    await commun(app, pilote, DOLI)
                    # Échap : rien n'est gardé.
                    await pilote.press("f10")
                    await calme(pilote)
                    await pilote.press("escape")
                    await calme(pilote)
                    vu["apres_echap"] = list(recu)
                    await pilote.press("f10")
                    await ouvrir_et_saisir(app, pilote, NOM_COMMUN)
                    vu["config"] = app.dolibarr_config

                vu = scenario(nom, ["ubuntu"], gestes, ctx_dolibarr(nom, recu))
                self.assertEqual([], vu["apres_echap"])
                self.assertEqual([vu["config"]], recu)

    def test_a_row_override_is_not_kept_for_next_time(self):
        # Seule la configuration commune devient le départ de la fois
        # suivante : la surcharge d'une VM n'est le défaut de personne.
        for nom in FORMES:
            with self.subTest(nom):
                recu = []

                async def gestes(app, pilote, vu):
                    await commun(app, pilote, DOLI)
                    app.action_dolibarr_config_row(0)
                    await ouvrir_et_saisir(app, pilote, NOM_RANGEE)
                    vu["surcharge"] = list(recu)
                    vu["rangee"] = app.rows[0]["vm"].get("dolibarr")
                    await pilote.press("f10")
                    await ouvrir_et_saisir(app, pilote, NOM_COMMUN)

                vu = scenario(nom, ["ubuntu"], gestes, ctx_dolibarr(nom, recu))
                self.assertEqual([], vu["surcharge"])
                self.assertEqual(NOM_RANGEE, vu["rangee"]["company"]["name"])
                self.assertEqual(
                    [NOM_COMMUN], [c["company"]["name"] for c in recu]
                )

    def test_summary_line_follows_the_config(self):
        for nom in FORMES:
            with self.subTest(nom):

                async def gestes(app, pilote, vu):
                    resume = app.query_one("#t_dolibarr_sum")
                    bouton = app.query_one("#f_dolibarr_cfg")
                    await commun(app, pilote, 0)
                    vu["odoo"] = (resume.display, bouton.display)
                    await commun(app, pilote, DOLI)
                    vu["doli"] = (resume.display, bouton.display)
                    await pilote.press("f10")
                    await ouvrir_et_saisir(app, pilote, NOM_COMMUN)
                    vu["texte"] = str(resume.content)
                    vu["config"] = app.dolibarr_config

                vu = scenario(nom, ["ubuntu"], gestes, ctx_dolibarr(nom, []))
                self.assertEqual((False, False), vu["odoo"])
                self.assertEqual((True, True), vu["doli"])
                self.assertIn(sc.summary(vu["config"]), vu["texte"])
                self.assertIn(NOM_COMMUN, vu["texte"])

    def test_official_demo_greys_company_country_modules(self):
        async def gestes(app, pilote, vu):
            from textual.widgets import Select

            await commun(app, pilote, DOLI)
            await pilote.press("f10")
            await calme(pilote)
            ecran = app.screen
            ids = ("#dlb_name", "#dlb_country", "#dlb_preset", "#dlb_extra")
            vu["avant"] = [ecran.query_one(i).disabled for i in ids]
            ecran.query_one("#dlb_demo", Select).value = "official"
            await calme(pilote)
            vu["apres"] = [ecran.query_one(i).disabled for i in ids]
            vu["note"] = ecran.query_one("#dlb_official").display
            vu["devise"] = ecran.query_one("#dlb_currency").disabled
            # Le changement de liste n'a pas atteint le formulaire.
            vu["surcharges"] = dict(app.overrides)

        vu = scenario("qemu", ["ubuntu"], gestes, ctx_dolibarr("qemu", []))
        self.assertEqual([False] * 4, vu["avant"])
        self.assertEqual([True] * 4, vu["apres"])
        self.assertTrue(vu["note"])
        self.assertFalse(vu["devise"])
        self.assertEqual({}, vu["surcharges"])

    def test_an_invalid_value_keeps_the_screen_open(self):
        recu = []

        async def gestes(app, pilote, vu):
            from textual.widgets import Input

            await commun(app, pilote, DOLI)
            await pilote.press("f10")
            await calme(pilote)
            ecran = app.screen
            ecran.query_one("#dlb_email", Input).value = "pas-un-courriel"
            await calme(pilote)
            with mock.patch.object(type(app), "notify") as dit:
                ecran.query_one("#dlb_save").press()
                await calme(pilote)
            vu["dit"] = " ".join(str(c.args[0]) for c in dit.call_args_list)
            vu["ecran"] = app.screen.__class__.__name__

        vu = scenario("qemu", ["ubuntu"], gestes, ctx_dolibarr("qemu", recu))
        self.assertEqual("DolibarrScreen", vu["ecran"])
        self.assertIn("company.email", vu["dit"])
        self.assertEqual([], recu)


# Un nom de VM inventé, donné à la main sur une rangée.
NOM_VM = "vm-fictive-essai"


def rang_de(app, distro):
    return next(
        k for k, r in enumerate(app.rows) if r["vm"]["distro"] == distro
    )


@unittest.skipUnless(TEXTUAL, "Textual absent")
class TestLaConfigurationParVm(unittest.TestCase):
    def test_lock_and_unlock_keep_the_row_config(self):
        for nom in FORMES:
            with self.subTest(nom):

                async def gestes(app, pilote, vu):
                    await commun(app, pilote, DOLI)
                    app.action_dolibarr_config_row(0)
                    await ouvrir_et_saisir(app, pilote, NOM_RANGEE)
                    app.overrides[app._row_key(0)]["name"] = NOM_VM
                    app._recompute()
                    await calme(pilote)
                    for etape, on in (("fige", True), ("libre", False)):
                        app._set_lock(0, on)
                        await calme(pilote)
                        vm = app.vms[0]
                        vu[etape] = (
                            (vm.get("dolibarr") or {}).get("company", {}),
                            vm["name"],
                            app._row_head(0, app.rows[0]),
                        )

                vu = scenario(nom, ["ubuntu"], gestes, ctx_dolibarr(nom, []))
                for etape in ("fige", "libre"):
                    societe, nom_vm, tete = vu[etape]
                    self.assertEqual(NOM_RANGEE, societe.get("name"), etape)
                    self.assertEqual(NOM_VM, nom_vm, etape)
                self.assertIn("✎", vu["libre"][2])

    def test_a_row_back_to_odoo_drops_its_config(self):
        for nom in FORMES:
            with self.subTest(nom):

                async def gestes(app, pilote, vu):
                    await commun(app, pilote, DOLI)
                    app.action_dolibarr_config_row(0)
                    await ouvrir_et_saisir(app, pilote, NOM_RANGEE)
                    await commun(app, pilote, 0)
                    vu["odoo"] = dict(app.vms[0])
                    vu["install"] = app._form_values()["install"]
                    await commun(app, pilote, DOLI)
                    vu["retour"] = dict(app.vms[0])

                vu = scenario(nom, ["ubuntu"], gestes, ctx_dolibarr(nom, []))
                self.assertNotIn("dolibarr", vu["odoo"])
                self.assertNotIn("dolibarr", vu["install"])
                self.assertEqual(
                    NOM_RANGEE, vu["retour"]["dolibarr"]["company"]["name"]
                )

    def test_odoo_common_with_one_dolibarr_row(self):
        for nom in FORMES:
            with self.subTest(nom):

                async def gestes(app, pilote, vu):
                    from textual.widgets import Select

                    await commun(app, pilote, 0)
                    i = rang_de(app, "ubuntu")
                    app.query_one(f"#v{i}_prof", Select).value = DOLI
                    await calme(pilote)
                    vu["bouton"] = app.query_one("#f_dolibarr_cfg").display
                    app.action_dolibarr_config_row(i)
                    await ouvrir_et_saisir(app, pilote, NOM_RANGEE)
                    app.action_deploy()
                    await pilote.pause()
                    vu["spec"] = spec_rendue(nom, app)

                vu = scenario(
                    nom, ["ubuntu", "nixos"], gestes, ctx_dolibarr(nom, [])
                )
                self.assertTrue(vu["bouton"])
                spec = vu["spec"]
                self.assertEqual(
                    sc.FICTIVE["company"]["name"],
                    spec["install"]["dolibarr"]["company"]["name"],
                )
                vms = {vm["distro"]: vm for vm in spec["vms"]}
                ubuntu, nixos = vms["ubuntu"], vms["nixos"]
                self.assertEqual(
                    NOM_RANGEE, ubuntu["dolibarr"]["company"]["name"]
                )
                self.assertNotIn("dolibarr", nixos)
                commune = spec["install"]["cmd"]
                self.assertEqual(
                    qd.build_install_cmd(ubuntu["dolibarr"]),
                    qd.resolve_cmd(spec, ubuntu, ubuntu["install_cmd"]),
                )
                cmd_nixos = nixos.get("install_cmd") or commune
                self.assertEqual(
                    cmd_nixos, qd.resolve_cmd(spec, nixos, cmd_nixos)
                )
                self.assertNotEqual(qd.APP_DOLIBARR, qd.profile_app(cmd_nixos))


@unittest.skipUnless(TEXTUAL, "Textual absent")
class TestUnEcranRobuste(unittest.TestCase):
    def test_an_unknown_demo_value_opens_on_none(self):
        for nom in FORMES:
            with self.subTest(nom):
                ctx = ctx_dolibarr(nom, [])
                ctx["defaults"]["dolibarr"] = dict(
                    ctx["defaults"]["dolibarr"], demo="inconnue"
                )

                async def gestes(app, pilote, vu):
                    await commun(app, pilote, DOLI)
                    await pilote.press("f10")
                    await calme(pilote)
                    vu["ecran"] = app.screen.__class__.__name__
                    vu["demo"] = app.screen.query_one("#dlb_demo").value
                    app.screen.query_one("#dlb_save").press()
                    await calme(pilote)
                    vu["config"] = app.dolibarr_config

                vu = scenario(nom, ["ubuntu"], gestes, ctx)
                self.assertEqual("DolibarrScreen", vu["ecran"])
                self.assertEqual("none", vu["demo"])
                self.assertEqual("none", vu["config"]["demo"])

    def test_official_demo_saves_past_greyed_invalid_values(self):
        recu = []

        async def gestes(app, pilote, vu):
            from textual.widgets import Input, Select

            await commun(app, pilote, DOLI)
            await pilote.press("f10")
            await calme(pilote)
            ecran = app.screen
            ecran.query_one("#dlb_email", Input).value = "pas-un-courriel"
            ecran.query_one("#dlb_country", Input).value = "ZZZ"
            ecran.query_one("#dlb_demo", Select).value = "official"
            await calme(pilote)
            ecran.query_one("#dlb_save").press()
            await calme(pilote)
            vu["ecran"] = app.screen.__class__.__name__
            vu["config"] = app.dolibarr_config

        vu = scenario("qemu", ["ubuntu"], gestes, ctx_dolibarr("qemu", recu))
        cfg = vu["config"]
        self.assertNotEqual("DolibarrScreen", vu["ecran"])
        self.assertEqual("official", cfg["demo"])
        self.assertEqual([], sc.validate(cfg))
        self.assertEqual("", cfg["company"]["email"])
        self.assertEqual("", cfg["country"])
        # Une valeur valide n'est pas touchée.
        self.assertEqual(sc.FICTIVE["company"]["name"], cfg["company"]["name"])
        self.assertEqual([cfg], recu)


def t_key(key):
    from script.todo.todo_i18n import t

    return t(key)


def t_nixos():
    from script.todo.todo_i18n import t

    return t(lib_dolibarr.NIXOS_DECLARE)


if __name__ == "__main__":
    unittest.main(verbosity=2)
