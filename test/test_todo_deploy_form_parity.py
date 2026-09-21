#!/usr/bin/env python3
# © 2026 TechnoLibre (http://www.technolibre.ca)
# License AGPL-3.0 or later (http://www.gnu.org/licenses/agpl)
"""Les deux écrans de déploiement offrent les MÊMES réglages du système invité.

Type de VM, production, magasin d'applications, outils de développement,
fuseau horaire, interpréteur Python : six réglages qui décrivent l'invité, pas
la machine qui le porte. Ils valent donc mot pour mot sur libvirt et sur
Proxmox VE.

C'est ce qui avait dérivé. L'écran QEMU/KVM les portait tous les six, l'écran
Proxmox trois : une VM créée là-bas naissait serveur nu, sans outils, en UTC —
et rien ne le disait. La duplication était le mécanisme de la dérive, pas son
symptôme : chaque correctif se posait sur un seul des deux écrans.

Ce fichier teste donc la PARITÉ elle-même, et pas six comportements. Ajouter
un réglage à un seul écran le fait échouer, quel que soit ce réglage.

ET « QUEL QUE SOIT CE RÉGLAGE » SE DÉRIVE. Une liste de six identifiants ne
tenait que ces six-là : trois réglages de l'invité — l'agent de code et
l'identité git — vivaient sur le seul écran QEMU/KVM sans qu'un mot soit
dit. La comparaison porte désormais sur l'ENSEMBLE des widgets de réglage,
et ce qu'un écran porte seul doit être nommé, avec sa raison, dans
`PROPRES`."""

import asyncio
import sys
import unittest

sys.argv = ["todo.py"]
from script.todo.todo import TODO  # noqa: E402

try:
    import textual  # noqa: F401

    TEXTUAL = True
except Exception:  # pragma: no cover - dépend de l'environnement
    TEXTUAL = False

# Ce que porte le socle partagé. Les identifiants, parce qu'ils sont le
# contrat : c'est par eux que la spec est lue.
REGLAGES = (
    "f_type",
    "f_prod",
    "f_store",
    "f_tools",
    "f_tz",
    "f_python",
    # Le compte de la VM : un seul pour tout le déploiement, sur les deux
    # hyperviseurs.
    "f_vm_user",
    "f_password",
    "f_keep_pw",
    # Les Stream Deck de l'hôte passés à la VM : la même case sur les deux
    # hyperviseurs, SPICE en plus sur libvirt seulement.
    "f_usb_deck",
)

# Ce que chaque écran porte SEUL, et pourquoi. Chacun décrit la machine QUI
# PORTE la VM, jamais la VM elle-même. Un réglage de l'INVITÉ n'a rien à
# faire ici : allonger cette liste est exactement la dérive que ce fichier
# existe pour empêcher, et la raison écrite à côté est ce qui le rend
# visible à qui l'allonge.
PROPRES = {
    "QEMU/KVM": {
        "f_gpu3d": "passe un GPU de l'hôte, ce que libvirt seul sait faire",
        "f_cache_bypass": (
            "écarte UNE VM du cache ; la voie Proxmox fixe le miroir de"
            " toutes ses VM sans exception par machine"
        ),
        "f_stable_ip": (
            "réserve l'adresse dans le DHCP du réseau libvirt de la station"
        ),
        # La RAM réglable se dit dans la langue de chaque hyperviseur :
        # libvirt fixe un plafond de ballon et une zone virtio-mem, Proxmox
        # un plancher de ballon et l'ajout à chaud de « qm ».
        "f_max_ram": "le plafond du ballon, tel que libvirt le déclare",
        "f_hotplug_ram": "la zone virtio-mem que libvirt ajoute à chaud",
    },
    "Proxmox": {
        "f_storage": "où poser le disque sur l'hôte Proxmox",
        "f_bridge": "à quel pont de l'hôte rattacher la VM",
        "f_vmid": "l'identifiant que Proxmox donne à la VM",
        "f_start": "démarrer la VM une fois « qm create » passé",
        "f_balloon_min": "le plancher du ballon, tel que « qm » le déclare",
        "f_memory_hotplug": "l'ajout de RAM à chaud, tel que « qm » le pose",
    },
}

# Les clés de spec qu'un seul écran produit, mêmes raisons. « backend » dit
# quel hyperviseur reçoit la spec ; « host » nomme l'hôte Proxmox.
CLES_PROPRES = {
    "QEMU/KVM": (
        "backend",
        "cache_bypass",
        "hotplug_ram",
        "max_ram",
        "stable_ip",
    ),
    "Proxmox": (
        "balloon",
        "bridge",
        "host",
        "memory_hotplug",
        "nameservers",
        "start",
        "storage",
    ),
}

CATALOGUE = [
    {
        "distro": "ubuntu",
        "version": "26.04",
        "arch": "amd64",
        "name": "erplibre-ubuntu-2604",
        "ram": 2048,
        "disk": "20G",
    },
]


def todo_muet():
    todo = TODO.__new__(TODO)
    todo._qemu_list_domains = lambda: []
    todo._qemu_branch_list = lambda: ["develop", "master"]
    return todo


def contexte_proxmox(todo):
    """Le contexte de l'écran Proxmox, hôte simulé — aucune VM n'est créée."""
    return dict(
        host={"target": "pve", "label": "pve"},
        node="pve",
        arches=["amd64"],
        native="amd64",
        catalog={"amd64": list(CATALOGUE)},
        names=[],
        vmids=[],
        next_vmid=100,
        storages=["local-lvm"],
        storage="local-lvm",
        storage_avail={"local-lvm": 500 << 30},
        bridges=["vmbr0"],
        bridge="vmbr0",
        ipconfig=lambda _p, _v: "ip=dhcp",
        nameservers=["1.1.1.1"],
        branches=["develop", "master"],
        branch_current="develop",
        install_profiles=[
            ("ERPLibre + Odoo 18", "make install_os && make install_odoo_18")
        ],
        distro_profiles={},
        ssh_key="~/.ssh/id_ed25519.pub",
        cpu_presets=(1, 2, 4),
        ram_presets=(2048, 4096),
        disk_presets=(20, 40),
        base_vcpus=2,
        host_cpu=8,
        free_ram=16000,
        extra_disk_gb=5,
        # LE BLOC RÉSEAU EST OFFERT DES DEUX CÔTÉS. Les deux écrans ne le
        # composent que si un cache tourne ; ce contexte-ci est bâti à la
        # main et l'oubliait, si bien que « f_offline » passait pour propre
        # à l'autre écran. Fixé ici plutôt que lu sur la station : une
        # parité qui dépend de ce qui tourne ne se compare pas deux fois
        # de suite.
        cache_offert=True,
        **todo._qemu_guest_context(),
    )


def releve(fabrique, ctx, gestes=None):
    """Monte l'écran, choisit la première entrée, et relève ce qu'il porte."""
    vu = {}

    async def scenario():
        from textual.widgets import SelectionList

        app = fabrique(ctx, run_app=False)
        async with app.run_test(size=(220, 70)) as pilote:
            await pilote.pause()
            liste = app.query_one(SelectionList)
            liste.select(liste.get_option_at_index(0).value)
            await pilote.pause()
            await pilote.pause()
            if gestes:
                await gestes(app, pilote)
            vu["ids"] = {w.id for w in app.query("#fields *") if w.id}
            vu["spec"] = app._form_values()
            vu["noms"] = [r["vm"]["name"] for r in app.rows]
            vu["rangee"] = [w.id for w in app.query("#plan *") if w.id]
            vu["disques"] = [r["disk_gb"] for r in app.rows]

    asyncio.run(scenario())
    return vu


def liaison(entree):
    """(touche, action) d'une entrée de BINDINGS.

    Textual en accepte DEUX formes : le tuple, et l'objet Binding quand la
    liaison porte un réglage — « show=False » pour un raccourci qui doublerait
    une ligne du pied de page. Lire les deux ici évite qu'un écran ait à
    choisir sa forme pour plaire à un test.
    """
    if isinstance(entree, tuple):
        return entree[0], entree[1]
    return entree.key, entree.action


@unittest.skipUnless(TEXTUAL, "Textual absent")
class TestLesDeuxEcrans(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        from script.todo.proxmox_deploy_form import run_proxmox_form
        from script.todo.qemu_deploy_form import run_deploy_form

        todo = todo_muet()
        mod = todo._qemu_import_module()
        cls.qemu = releve(
            run_deploy_form,
            dict(todo._qemu_form_context(mod), cache_offert=True),
        )
        cls.pve = releve(run_proxmox_form, contexte_proxmox(todo))

    def _porte(self, vu, ident):
        """Un réglage est là s'il a son widget — les outils sont une case par
        outil, donc un préfixe."""
        if ident == "f_tools":
            return any(i.startswith("f_tool_") for i in vu["ids"])
        return ident in vu["ids"]

    def test_both_screens_offer_the_same_guest_settings(self):
        for ident in REGLAGES:
            with self.subTest(reglage=ident):
                self.assertTrue(self._porte(self.qemu, ident), "QEMU/KVM")
                self.assertTrue(self._porte(self.pve, ident), "Proxmox")

    def test_neither_screen_keeps_a_setting_widget_to_itself(self):
        """La parité, DÉRIVÉE : tout widget de réglage présent d'un seul
        côté doit être nommé, avec sa raison.

        C'est la seule forme qui tient « quel que soit ce réglage » : une
        liste des réglages à surveiller ne surveille que ceux qu'on a pensé
        à y mettre, et trois y avaient manqué.
        """
        q = {i for i in self.qemu["ids"] if i.startswith("f_")}
        p = {i for i in self.pve["ids"] if i.startswith("f_")}
        self.assertEqual(set(PROPRES["QEMU/KVM"]), q - p)
        self.assertEqual(set(PROPRES["Proxmox"]), p - q)

    def test_nothing_is_screen_specific_without_a_reason(self):
        """Contrôle positif : tout verser dans « PROPRES » ferait passer
        l'épreuve ci-dessus sans qu'aucune parité soit tenue."""
        for ecran, propres in PROPRES.items():
            for ident, raison in propres.items():
                with self.subTest(ecran=ecran, widget=ident):
                    self.assertTrue(raison.strip())

    def test_neither_spec_carries_a_guest_key_of_its_own(self):
        """Un réglage peut atteindre la spec sans widget : le contrôle des
        widgets ne couvre donc pas celui des clés."""
        q, p = set(self.qemu["spec"]), set(self.pve["spec"])
        self.assertEqual(set(CLES_PROPRES["QEMU/KVM"]), q - p)
        self.assertEqual(set(CLES_PROPRES["Proxmox"]), p - q)

    def test_both_specs_carry_the_same_guest_keys(self):
        from script.todo.deploy_form_extras import ExtrasMixin

        attendues = set(ExtrasMixin.extras_values(self._faux()))
        for nom, vu in (("QEMU/KVM", self.qemu), ("Proxmox", self.pve)):
            with self.subTest(ecran=nom):
                self.assertTrue(attendues <= set(vu["spec"]), nom)

    def _faux(self):
        """Un porteur du socle sans écran : la liste des clés ne dépend pas
        des widgets, et c'est justement ce qu'on veut vérifier."""
        from script.todo.deploy_form_extras import ExtrasMixin

        class Vide(ExtrasMixin):
            vms = ()
            rows = ()

            def query_one(self, _s, *_a):
                raise LookupError

        vide = Vide()
        vide.extras_init({})
        return vide

    def test_both_screens_offer_the_same_per_vm_choices(self):
        """Branche, profil, type : ce qu'une VM peut prendre à elle seule.

        L'écran Proxmox n'en offrait aucun, alors qu'on y déploie le plus
        souvent un parc MIXTE — un hyperviseur imbriqué à côté de VM
        ERPLibre — c'est-à-dire le cas où ils servent le plus."""
        for ident in ("v0_branch", "v0_prof", "v0_type"):
            with self.subTest(reglage=ident):
                self.assertIn(ident, self.qemu["rangee"], "QEMU/KVM")
                self.assertIn(ident, self.pve["rangee"], "Proxmox")

    def test_both_screens_bind_the_same_catalog_shortcuts(self):
        # « Versions principales » (F7) manquait à l'écran Proxmox, qui
        # affiche pourtant le même catalogue, drapeau « default » compris.
        from script.todo.proxmox_deploy_form import run_proxmox_form
        from script.todo.qemu_deploy_form import run_deploy_form

        todo = todo_muet()
        mod = todo._qemu_import_module()
        touches = {}
        for nom, app in (
            ("QEMU/KVM", run_deploy_form(todo._qemu_form_context(mod), False)),
            ("Proxmox", run_proxmox_form(contexte_proxmox(todo), False)),
        ):
            paires = [liaison(b) for b in app.BINDINGS]
            touches[nom] = {
                touche: action
                for touche, action in paires
                if action.startswith("select_")
            }
        self.assertEqual(touches["QEMU/KVM"], touches["Proxmox"])
        self.assertIn("select_main", touches["Proxmox"].values())

    def test_both_screens_bind_the_same_history_keys(self):
        # Les deux écrans partagent l'historique ; une touche qui ne
        # marcherait que d'un côté se découvrirait au pire moment.
        from script.todo.proxmox_deploy_form import run_proxmox_form
        from script.todo.qemu_deploy_form import run_deploy_form

        todo = todo_muet()
        mod = todo._qemu_import_module()
        touches = {}
        for nom, app in (
            ("QEMU/KVM", run_deploy_form(todo._qemu_form_context(mod), False)),
            ("Proxmox", run_proxmox_form(contexte_proxmox(todo), False)),
        ):
            touches[nom] = {
                touche: action
                for touche, action in (liaison(b) for b in app.BINDINGS)
                if action in ("history", "undo", "redo")
            }
        self.assertEqual(touches["QEMU/KVM"], touches["Proxmox"])
        self.assertEqual({"history", "undo", "redo"}, set(touches["Proxmox"].values()))

    def test_parallelism_follows_the_host_on_both_screens(self):
        # L'écran Proxmox plafonnait à quatre choix et en proposait UN, quel
        # que soit le nombre de cœurs de l'hôte.
        for nom, vu in (("QEMU/KVM", self.qemu), ("Proxmox", self.pve)):
            with self.subTest(ecran=nom):
                self.assertIn("f_par_all", vu["ids"], nom)


@unittest.skipUnless(TEXTUAL, "Textual absent")
@unittest.skipUnless(TEXTUAL, "Textual absent")
class TestLaLocaleDesTroisVoies(unittest.TestCase):
    """La locale décrit l'INVITÉ : elle vaut sur les trois voies.

    Les deux écrans ne la posaient pas du tout. Leur spec n'en portait
    aucune, « --locale » ne partait donc jamais, et le déploiement retombait
    sur SON défaut — « fr_CA.UTF-8 », qui n'est pas celui d'ici. Chaque VM
    née d'un écran payait un locale-gen DANS l'invité, que la voie par
    invites évite depuis toujours : sa docstring en chiffre le coût à 36 s
    sur une architecture émulée.

    Ni le nom de la locale ni celui du défaut ne sont écrits ici : les deux
    se lisent où ils sont décidés.
    """

    @classmethod
    def setUpClass(cls):
        from script.todo.proxmox_deploy_form import run_proxmox_form
        from script.todo.qemu_deploy_form import run_deploy_form

        todo = todo_muet()
        mod = todo._qemu_import_module()
        cls.qemu = releve(
            run_deploy_form,
            dict(todo._qemu_form_context(mod), cache_offert=True),
        )
        cls.pve = releve(run_proxmox_form, contexte_proxmox(todo))

    # CHAQUE ÉCRAN A SON ASSEMBLÉE. Les mesurer toutes deux avec celle de
    # libvirt laisserait la seconde sans épreuve — et c'est justement là
    # que les quatre réglages d'invité s'arrêtaient.
    ASSEMBLEES = {
        "QEMU/KVM": "script.todo.deploy_form_lib",
        "Proxmox": "script.todo.proxmox_deploy_form",
    }

    @classmethod
    def assemblee(cls, ecran, vu):
        """La spec que le DÉPLOIEMENT reçoit, pas celle de l'écran.

        Le banc capture `_form_values()`, un cran trop tôt : c'est
        `build_spec` qui compose ce qui part, et elle ÉNUMÈRE — donc elle
        oublie. La locale y était perdue alors qu'elle traversait l'écran,
        et l'épreuve qui regardait l'écran ne pouvait pas le voir.
        """
        import importlib

        module = importlib.import_module(cls.ASSEMBLEES[ecran])
        return module.build_spec(CATALOGUE[:1], [], vu["spec"])

    def test_both_screens_carry_one(self):
        for nom, vu in (("QEMU/KVM", self.qemu), ("Proxmox", self.pve)):
            with self.subTest(ecran=nom):
                self.assertTrue(self.assemblee(nom, vu).get("locale"), nom)

    def test_the_assembly_loses_nothing_the_shared_base_poses(self):
        """LA GARDE QUI AURAIT ATTRAPÉ LE TROU. `build_spec` énumère ses
        clés une par une : une clé posée par le socle et absente de son
        énumération est perdue EN SILENCE, et le déploiement retombe sur
        ses propres défauts sans qu'un mot soit dit."""
        from script.todo.deploy_form_extras import ExtrasMixin

        pose = set(ExtrasMixin.extras_values(self._socle()))
        for nom, vu in (("QEMU/KVM", self.qemu), ("Proxmox", self.pve)):
            with self.subTest(ecran=nom):
                self.assertEqual(
                    set(), pose - set(self.assemblee(nom, vu)), nom
                )

    @staticmethod
    def _socle():
        """Un porteur du socle sans écran : la liste des clés ne dépend
        pas des widgets, et c'est ce qu'on veut comparer."""
        from script.todo.deploy_form_extras import ExtrasMixin

        class Vide(ExtrasMixin):
            vms = ()
            rows = ()

            def query_one(self, _s, *_a):
                raise LookupError

        vide = Vide()
        vide.extras_init({})
        return vide

    def test_they_carry_the_one_that_costs_nothing(self):
        """« C.UTF-8 » est le seul choix qui ne déclenche aucun
        locale-gen. Le défaut du déploiement, lui, en déclenche un."""
        from script.todo.deploy_form_extras import ExtrasMixin

        for nom, vu in (("QEMU/KVM", self.qemu), ("Proxmox", self.pve)):
            with self.subTest(ecran=nom):
                self.assertEqual(
                    ExtrasMixin.LOCALE_DEFAUT,
                    self.assemblee(nom, vu)["locale"],
                    nom,
                )

    def test_it_is_not_the_deploy_script_own_default(self):
        """Contrôle positif : si les deux valeurs étaient les mêmes, les
        épreuves ci-dessus passeraient sans qu'aucune locale ne parte."""
        import argparse
        import io as _io
        from contextlib import redirect_stderr, redirect_stdout

        from script.todo.deploy_form_extras import ExtrasMixin

        todo = todo_muet()
        mod = todo._qemu_import_module()
        analyseur = None
        for nom in ("build_parser", "make_parser", "parser"):
            if hasattr(mod, nom):
                analyseur = getattr(mod, nom)
                break
        if analyseur is None:
            self.skipTest("deploy_qemu n'expose pas son analyseur")
        with redirect_stdout(_io.StringIO()), redirect_stderr(_io.StringIO()):
            defauts = analyseur().parse_args([])
        self.assertNotEqual(
            ExtrasMixin.LOCALE_DEFAUT,
            getattr(defauts, "locale", None),
            "le défaut du déploiement et celui du socle se confondent",
        )

    def test_a_locale_in_the_spec_reaches_the_command(self):
        """Sans cela, la poser à l'écran ne changerait rien."""
        todo = todo_muet()
        todo.config_file = None
        spec = {
            "posture": "open",
            "real_data": False,
            "vms": [],
            "install": None,
            "add_ssh_config": False,
            "parallelism": 1,
            "locale": "C.UTF-8",
        }
        vm = dict(CATALOGUE[0], vcpus=2)
        parts = todo._qemu_deploy_parts_for(vm, spec, dry_run=True)
        self.assertIn("--locale", parts)
        self.assertIn("C.UTF-8", parts)


class TestCeQueLeBureauChange(unittest.TestCase):
    """Choisir un bureau doit se voir sur les DEUX écrans, et de la même
    façon : le nom prend un suffixe, le disque grossit."""

    def _bureau(self):
        async def gestes(app, pilote):
            from textual.widgets import Checkbox

            list(app.query("#f_type RadioButton"))[1].value = True
            await pilote.pause()
            app.query_one("#f_tool_pycharm", Checkbox).value = True
            await pilote.pause()
            await pilote.pause()

        return gestes

    def test_the_name_gets_the_desktop_suffix(self):
        from script.todo.proxmox_deploy_form import run_proxmox_form

        todo = todo_muet()
        vu = releve(run_proxmox_form, contexte_proxmox(todo), gestes=self._bureau())
        # Sans suffixe, une VM graphique et sa jumelle serveur portent le même
        # nom : la seconde est signalée « existe déjà » et ignorée.
        self.assertTrue(vu["noms"][0].endswith("-gnome"), vu["noms"])

    def test_the_disk_grows_by_the_desktop_and_the_tools(self):
        from script.todo.proxmox_deploy_form import run_proxmox_form

        todo = todo_muet()
        ctx = contexte_proxmox(todo)
        nu = releve(run_proxmox_form, ctx)
        avec = releve(run_proxmox_form, ctx, gestes=self._bureau())
        attendu = ctx["desktop_disk_gb"] + ctx["vm_tool_disk"]["pycharm"]
        self.assertEqual(
            avec["disques"][0] - nu["disques"][0],
            attendu,
            "le plan doit annoncer le surcoût AVANT de déployer",
        )

    def test_the_created_disk_matches_what_the_plan_announced(self):
        # C'est le pont entre l'écran et « qm resize » : le plan annonçait
        # 36 Go et la commande en demandait 20.
        todo = todo_muet()
        taille = todo._pve_disk_with_margin(
            {"disk": "20G", "arch": "amd64", "distro": "ubuntu"},
            {
                "install": {
                    "branch": "develop",
                    "cmd": "make install_os && make install_odoo_18",
                },
                "desktop": "gnome",
                "vm_tools": ("pycharm",),
            },
        )
        self.assertEqual(taille, "36G")


class TestCeQueSontCesVm(unittest.TestCase):
    """L'architecture d'une VM Proxmox venait de « virsh », qui ne connaît que
    les domaines d'ICI.

    Elle décide des outils : une VM ARM prise pour x86_64 recevait Android
    Studio, que Google ne publie pas pour elle — l'installation s'arrête, une
    heure plus tard. Même famille que le « s » qui partait vers la machine
    interne : on jugeait sur le nom."""

    def _outils(self, meta):
        vu = {}
        todo = TODO.__new__(TODO)
        todo._qemu_import_module = lambda: object()
        todo._qemu_resolve_ips = lambda noms: {n: "10.0.0.1" for n in noms}
        todo._qemu_vm_meta = lambda nom, mod: ("ubuntu", "26.04", "amd64")
        todo._qemu_erplibre_remote_cmd = lambda *a, **kw: ""

        def capture(vms, branche, remote):
            vu["archs"] = [v["arch"] for v in vms]
            raise SystemExit

        import script.todo.qemu_install_monitor as mon

        vrai = mon.launch_installs
        mon.launch_installs = capture
        try:
            todo._qemu_install_erplibre_monitored(
                ["vm-arm"], "develop", {"vm-arm": "10.0.0.1"}, meta=meta
            )
        except SystemExit:
            pass
        finally:
            mon.launch_installs = vrai
        return vu.get("archs")

    def test_the_caller_knows_better_than_virsh(self):
        self.assertEqual(
            self._outils({"vm-arm": ("ubuntu", "26.04", "arm64")}), ["arm64"]
        )

    def test_without_it_virsh_still_answers(self):
        # La voie libvirt ne régresse pas : ses domaines sont bien ici.
        self.assertEqual(self._outils(None), ["amd64"])


class TestLeFuseauDUneVmProxmox(unittest.TestCase):
    """« qm set » ne pose pas de fuseau : le cloud-init de Proxmox ne règle
    que l'utilisateur, la clé et le réseau. Une VM créée là restait en UTC, et
    on ne s'en aperçoit qu'aux horodatages."""

    def _pose(self, spec):
        vu = {}
        todo = TODO.__new__(TODO)
        todo._pve_ssh = lambda cible, cmd, **kw: (
            vu.setdefault("cmd", cmd),
            (0, ""),
        )[1]
        todo._pve_set_timezone("vm", spec)
        return vu.get("cmd", "")

    def test_the_timezone_reaches_the_vm(self):
        self.assertIn(
            "sudo timedatectl set-timezone America/Montreal",
            self._pose({"timezone": "America/Montreal"}),
        )

    def test_a_free_value_is_quoted(self):
        # La liste laisse la saisie libre : ce qui en sort part dans une
        # commande distante, donc il est cité.
        self.assertIn("'a b; rm -rf /'", self._pose({"timezone": "a b; rm -rf /"}))

    def test_no_timezone_means_no_command(self):
        self.assertEqual(self._pose({}), "")

    def test_the_prompt_path_still_gets_one(self):
        """La voie par questions laissait la VM en UTC, là où la voie
        libvirt reprend le fuseau de l'hôte depuis toujours.

        Cette épreuve cherchait une LIGNE DE CODE — « "timezone":
        self._qemu_host_timezone() » — et elle est tombée le jour où cette
        voie s'est mise à POSER la question au lieu de prendre un défaut.
        La propriété n'avait pas bougé, elle s'était renforcée : ce que le
        motif tenait, c'était sa propre écriture.
        """
        import ast
        from pathlib import Path

        src = Path("script/todo/proxmox_menu.py").read_text(encoding="utf-8")
        for noeud in ast.walk(ast.parse(src)):
            if (
                isinstance(noeud, ast.FunctionDef)
                and noeud.name == "_pve_deploy_prompts"
            ):
                appels = {
                    n.func.attr
                    for n in ast.walk(noeud)
                    if isinstance(n, ast.Call)
                    and isinstance(n.func, ast.Attribute)
                }
                break
        else:
            raise AssertionError("_pve_deploy_prompts introuvable")
        # Ou bien elle POSE la question par l'invite partagée, ou bien elle
        # reprend le fuseau de l'hôte. Ce qui est interdit, c'est ni l'un
        # ni l'autre — la VM démarre alors en UTC et on ne s'en aperçoit
        # qu'aux horodatages.
        self.assertTrue(
            appels & {"_deploy_ask_guest", "_qemu_host_timezone"},
            "le spec des invites doit porter un fuseau",
        )

    def test_the_shared_prompt_is_what_carries_it(self):
        """Contrôle positif : traverser l'invite partagée ne vaut que si
        elle rend vraiment un fuseau."""
        todo = todo_muet()
        todo._qemu_ask_timezone = lambda: "America/Montreal"
        todo._qemu_ask_locale = lambda: "C.UTF-8"
        todo._qemu_ask_desktop = lambda *_a: ""
        todo._qemu_desktop_suffixes = lambda: {}
        todo._qemu_ask_app_store = lambda _vms: "deb"
        todo._qemu_ask_vm_tools = lambda _vms: ()
        todo._qemu_ask_python_provider = lambda _a: ""
        todo._qemu_ask_ai_tools = lambda _t: ("", "", "")
        fragment = todo._deploy_ask_guest([{"name": "vm1", "arch": "amd64"}])
        self.assertEqual("America/Montreal", fragment["timezone"])


if __name__ == "__main__":
    unittest.main(verbosity=2)
