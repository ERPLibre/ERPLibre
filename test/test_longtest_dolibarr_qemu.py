#!/usr/bin/env python3
# © 2026 TechnoLibre (http://www.technolibre.ca)
# License AGPL-3.0 or later (http://www.gnu.org/licenses/agpl)
"""Le test long qui installe et configure Dolibarr dans une VM Debian.

Lui crée une VM et prend une heure ou plus ; ceux-ci tiennent en quelques
millisecondes :

- les conventions des tests longs : essai à blanc, défaire par UUID ;
- le verrou et le défaire partagés, l'entrée du menu ;
- la configuration fictive et la commande que la VM lance ;
- la lecture de chaque réponse de la VM : page de connexion, --show,
  fuseau, API, idempotence, démonstration officielle ;
- l'essai à blanc, qui ne crée rien et ne joint aucune machine ;
- le parcours entier d'une VM, ses appels vers la VM remplacés.
"""

import contextlib
import io
import json
import os
import shutil
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

sys.argv = ["todo.py"]

RACINE = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(RACINE / "long_test"))

import dolibarr_qemu as dq  # noqa: E402

from script.dolibarr import setup_config  # noqa: E402
from script.todo import qemu_dolibarr as qd  # noqa: E402

SCRIPT = RACINE / "long_test/dolibarr_qemu.py"
SRC = SCRIPT.read_text(encoding="utf-8")

# La fiche que le registre de la VM rendrait, chemins inventés.
FICHE = {
    "url": "http://127.0.0.1:8080",
    "code_root": "/home/erplibre/git/erplibre/dolibarr/dolibarr",
    "data_root": "/home/erplibre/.local/share/ERPLibre/dolibarr/dolibarr/"
    "documents",
    "state_dir": "/home/erplibre/.local/share/ERPLibre/dolibarr/dolibarr",
    "secrets": "file:/home/erplibre/.local/share/ERPLibre/dolibarr/dolibarr/"
    "secrets.env",
    "db_name": "dolibarr_dolibarr",
    "admin_login": "admin",
}


def _etat(**dessus):
    """Un état de « setup.py --show » conforme à CONFIG, `dessus` en plus."""
    etat = {
        "consts": {
            "MAIN_INFO_SOCIETE_NOM": dq.CONFIG["company"]["name"],
            "MAIN_MONNAIE": "CAD",
            "MAIN_LANG_DEFAULT": "fr_CA",
        },
        "country": "CA",
        "state": "QC",
        "modules": sorted(setup_config.modules_of(dq.CONFIG) + ["api"]),
        "counts": {"societe": 20, "facture": 10},
        "demo": "generated",
    }
    etat.update(dessus)
    return etat


def _mener(*args, maison):
    """Le script mené dans ce processus, sur un HOME vide. Rend (code,
    sortie). Aucun sous-processus : un dolibarr_qemu.py vivant serait, pour
    les autres tests longs que le lanceur passe en parallèle, une descente
    en cours."""
    import descente

    sortie = io.StringIO()
    with (
        mock.patch.dict(os.environ, {"HOME": maison}),
        mock.patch.object(descente, "autre_descente", lambda: []),
        contextlib.redirect_stdout(sortie),
    ):
        code = dq.mener(list(args))
    return code, sortie.getvalue()


class LesConventions(unittest.TestCase):
    """Ce que long_test/ exige de ses scripts."""

    def test_undo_and_dry_run(self):
        for drapeau in ("--dry-run", "--detruire", "--garder"):
            with self.subTest(drapeau=drapeau):
                self.assertIn(drapeau, SRC)

    def test_destroyed_by_uuid(self):
        """Un nom se réutilise, et « --remove-all-storage » efface un
        disque pour de bon."""
        for attendu in ("detruire_etage1", "attendu=", "uuid_libvirt"):
            with self.subTest(attendu=attendu):
                self.assertIn(attendu, SRC)

    def test_it_is_executable(self):
        self.assertTrue(os.access(SCRIPT, os.X_OK))

    def test_tool_and_prefix(self):
        self.assertEqual(dq.OUTIL, "dolibarr_qemu")
        self.assertEqual(dq.NOM_BASE, "long-dlb")

    def test_the_official_demo_can_be_skipped(self):
        self.assertIn("--sans-demo-officielle", SRC)

    def test_the_debian_version_is_the_catalogue_default(self):
        from script.qemu.deploy_qemu import DISTROS

        self.assertEqual(dq.DISTRO, "debian")
        self.assertEqual(dq.VERSION, DISTROS["debian"][1])

    def test_vms_are_destroyed_in_process_without_a_prompt(self):
        """detruire() demande « OUI » : il ne sert qu'à --detruire."""
        self.assertEqual(SRC.count("detruire(famille"), 1)
        self.assertLess(
            SRC.index("if args.detruire:"), SRC.index("detruire(famille")
        )
        self.assertIn("retirer_alias(", SRC)


class LaConfiguration(unittest.TestCase):
    def test_it_is_the_fictive_company_and_valid(self):
        cfg = setup_config.normalize(dq.CONFIG)
        self.assertEqual(setup_config.validate(cfg), [])
        self.assertEqual(
            cfg["company"]["name"], setup_config.FICTIVE["company"]["name"]
        )
        self.assertEqual((cfg["country"], cfg["state"]), ("CA", "QC"))
        self.assertEqual(cfg["modules"]["preset"], "commercial")
        self.assertIn("stock", cfg["modules"]["extra"])
        self.assertIs(cfg["api"], True)
        self.assertEqual(cfg["demo"], "generated")

    def test_country_gives_currency_and_language(self):
        eff = setup_config.effective(setup_config.normalize(dq.CONFIG))
        self.assertEqual((eff["currency"], eff["lang"]), ("CAD", "fr_CA"))

    def test_the_official_case_only_changes_the_demo(self):
        officielle = dict(dq.CONFIG, demo="official")
        self.assertEqual(dq.CONFIG_OFFICIELLE, officielle)


class LaCommandeDeLaVM(unittest.TestCase):
    def test_the_setup_rerun_is_the_profile_one(self):
        """La relance est la commande même que le profil a lancée."""
        profil = qd.build_install_cmd(dq.CONFIG)
        setup = dq.commande_setup(dq.CONFIG)
        self.assertTrue(profil.endswith(setup), setup)
        self.assertIn("setup.py --instance dolibarr --config -", setup)
        self.assertNotIn("install_native", setup)

    def test_the_install_is_the_menu_command_with_the_profile(self):
        remote = dq.commande_installation("0" * 40)
        self.assertIn(qd.build_install_cmd(dq.CONFIG), remote)
        # Le dépôt déposé par le bundle est gardé : le menu ne clone que
        # quand ~/git/erplibre/.git manque.
        self.assertIn("if [ ! -d ~/git/erplibre/.git ]", remote)
        self.assertIn("cd ~/git/erplibre && ", remote)

    def test_head_is_put_on_a_local_branch(self):
        # repo init -b refuse un HEAD qu'aucune branche ne contient.
        cmd = dq.commande_branche()
        self.assertIn("git -C ~/git/erplibre checkout -q -B ", cmd)
        self.assertTrue(cmd.endswith(" " + dq.BRANCHE_VM))

    def test_creation_argv_has_no_desktop(self):
        argv = dq.argv_creation("long-dlb-x", "", [])
        self.assertNotIn("--desktop", argv)
        chaine = " ".join(argv)
        self.assertIn(f"--distro debian --version {dq.VERSION}", chaine)
        self.assertIn("--name long-dlb-x", chaine)

    def test_the_api_key_stays_in_the_vm(self):
        """La clé est lue DANS la VM : la commande la nomme par son
        fichier, jamais par sa valeur, et curl la lit dans un fichier
        d'en-tête temporaire plutôt que dans son argv."""
        cmd = dq.cmd_api(FICHE)
        self.assertIn("private/dolibarr/api/dolibarr.key", cmd)
        self.assertIn("DOLAPIKEY", cmd)
        self.assertIn("/api/index.php/thirdparties?limit=1", cmd)
        self.assertIn('-H @"$f"', cmd)
        self.assertNotIn('-H "DOLAPIKEY', cmd)
        self.assertIn('rm -f "$f"', cmd)

    def test_the_admin_password_never_reaches_argv(self):
        cmd = dq.cmd_connexion(FICHE)
        self.assertIn("ADMIN_PASSWORD", cmd)
        self.assertIn("password@-", cmd)


class LesReponses(unittest.TestCase):
    def test_login_page(self):
        page = '<form><input type="text" name="username"></form>\n200'
        self.assertTrue(dq.page_de_connexion(page))
        self.assertFalse(dq.page_de_connexion(page[:-3] + "302"))
        self.assertFalse(dq.page_de_connexion("<html></html>\n200"))
        self.assertFalse(dq.page_de_connexion(""))

    def test_show_conforms(self):
        self.assertEqual(dq.ecarts_show(_etat()), [])
        ecarts = dq.ecarts_show(
            _etat(
                consts={"MAIN_MONNAIE": "EUR", "MAIN_LANG_DEFAULT": "fr_CA"},
                modules=["societe"],
            )
        )
        self.assertTrue(any("MAIN_MONNAIE" in e for e in ecarts))
        self.assertTrue(any("MAIN_INFO_SOCIETE_NOM" in e for e in ecarts))
        self.assertTrue(any("stock" in e for e in ecarts))

    def test_json_object_read(self):
        etat = _etat()
        self.assertEqual(dq.objet_json(json.dumps(etat, indent=2)), etat)
        self.assertIsNone(dq.objet_json("No instance named dolibarr."))
        self.assertIsNone(dq.objet_json(""))
        self.assertIsNone(dq.objet_json("[1, 2]"))

    def test_counts(self):
        self.assertTrue(dq.comptes_positifs(_etat()))
        self.assertFalse(
            dq.comptes_positifs(_etat(counts={"societe": 3, "facture": 0}))
        )
        self.assertFalse(dq.comptes_positifs(_etat(counts={})))
        self.assertFalse(dq.comptes_positifs(None))

    def test_timezone(self):
        self.assertTrue(
            dq.fuseaux_concordent("America/Toronto\nAmerica/Toronto")
        )
        self.assertFalse(dq.fuseaux_concordent("America/Toronto\nUTC"))
        self.assertFalse(dq.fuseaux_concordent("America/Toronto\n"))
        self.assertFalse(dq.fuseaux_concordent("\n"))
        self.assertFalse(dq.fuseaux_concordent(""))

    def test_api(self):
        self.assertTrue(dq.api_repond('[{"id": "1", "name": "x"}]\n200'))
        self.assertFalse(dq.api_repond("[]\n200"))
        self.assertFalse(dq.api_repond('{"error": {"code": 401}}\n401'))
        self.assertFalse(dq.api_repond('[{"id": "1"}]\n401'))
        self.assertFalse(dq.api_repond("pas du json\n200"))
        self.assertFalse(dq.api_repond(""))

    def test_nothing_to_change_in_either_language(self):
        """« Nothing to change. » passe par t() : la langue de la VM ne doit
        pas décider du verdict."""
        from script.todo.todo_i18n import TRANSLATIONS

        for texte in TRANSLATIONS["Nothing to change."].values():
            with self.subTest(texte=texte):
                self.assertTrue(dq.rien_a_changer(f"blabla\n{texte}\n"))
        self.assertFalse(dq.rien_a_changer("Changes:\n  x: 1 → 2"))

    def test_after_the_official_demo_only_admin_and_api_stay_active(self):
        """setup.py refait l'API par-dessus la base chargée : son compte
        est le seul actif à côté de l'administrateur."""
        self.assertEqual(
            dq.comptes_attendus("admin"), ["admin", "erplibre_api"]
        )

    def test_sql_lines(self):
        self.assertEqual(dq.lignes(" 24.0.1 \n\n"), ["24.0.1"])
        self.assertEqual(dq.lignes(""), [])


class LEssaiABlanc(unittest.TestCase):
    def setUp(self):
        self.maison = tempfile.mkdtemp(prefix="dlb-blanc-")
        self.addCleanup(shutil.rmtree, self.maison, ignore_errors=True)

    def _rapports(self):
        dossier = os.path.join(self.maison, ".erplibre/longtest")
        return sorted(f for f in os.listdir(dossier) if f.endswith(".json"))

    def _essai(self, *args):
        """L'essai à blanc, tout ce qui joindrait une machine refusé."""

        def refus(*a, **k):
            raise AssertionError(f"appel refusé à blanc : {a}")

        with (
            mock.patch.object(dq, "creer_vm", wraps=dq.creer_vm) as creer,
            mock.patch.object(dq, "distant", refus),
            mock.patch.object(dq, "lancer", refus),
            mock.patch.object(dq, "attendre_ssh", refus),
            mock.patch.object(dq, "adresse_de", refus),
            mock.patch.object(dq.Descente, "uuid_libvirt", refus),
        ):
            code, sortie = _mener("--dry-run", *args, maison=self.maison)
        return code, sortie, creer

    def test_the_plan_creates_nothing(self):
        code, sortie, creer = self._essai()
        self.assertEqual(0, code, sortie)
        self.assertEqual(creer.call_count, 1)
        self.assertTrue(creer.call_args.args[-1])
        self.assertIn(f"--distro debian --version {dq.VERSION}", sortie)
        self.assertIn("--name long-dlb-debian-", sortie)
        self.assertNotIn("--desktop", sortie)
        self.assertNotIn("sudo", sortie)
        for nom in dq.CONTROLES + dq.CONTROLES_OFFICIELS:
            with self.subTest(nom=nom):
                self.assertIn(nom, sortie)
        self.assertIn(setup_config.summary(dq.CONFIG), sortie)
        rapports = self._rapports()
        self.assertEqual(len(rapports), 1)
        self.assertTrue(rapports[0].endswith("-dryrun.json"))
        chemin = os.path.join(self.maison, ".erplibre/longtest", rapports[0])
        with open(chemin, encoding="utf-8") as fh:
            rapport = json.load(fh)
        self.assertEqual(rapport["outil"], "dolibarr_qemu")
        self.assertTrue(rapport["dry_run"])
        self.assertEqual(rapport["etages"], [])

    def test_without_the_official_demo(self):
        code, sortie, _creer = self._essai("--sans-demo-officielle")
        self.assertEqual(0, code, sortie)
        for nom in dq.CONTROLES_OFFICIELS:
            with self.subTest(nom=nom):
                self.assertNotIn(nom, sortie)


class VMSimulee:
    """Les réponses d'une VM où tout va bien, par commande reconnue.

    `pannes` : noms de réponses à fausser (voir repondre)."""

    def __init__(self, pannes=()):
        self.pannes = set(pannes)
        self.setups = []

    def repondre(self, cible, commande, delai=0):
        p = self.pannes
        if "load_registry" in commande:
            return 0, json.dumps(FICHE)
        if "setup.py --instance dolibarr --show" in commande:
            etat = _etat()
            if "counts-move" in p and len(self.setups) > 0:
                etat["counts"] = {"societe": 40, "facture": 20}
            return 0, json.dumps(etat)
        if "--config -" in commande:
            self.setups.append(commande)
            # La relance de la configuration, puis la démonstration
            # officielle.
            officielle = len(self.setups) == 2
            if "official" in p and officielle:
                return 1, "The demo stopped"
            if len(self.setups) == 1 and "idempotent" not in p:
                return 0, "Nothing to change.\n"
            return 0, 'Changes:\n  demo: "generated" → "official"\n'
        if "timedatectl" in commande:
            return 0, "America/Toronto\nAmerica/Toronto"
        if "DOLAPIKEY" in commande:
            if "api" in p:
                return 0, '{"error": {"code": 401}}\n401'
            return 0, '[{"id": "1"}]\n200'
        if "password@-" in commande:
            return 0, "ok"
        if "-w" in commande and "index.php" in commande:
            return 0, '<input name="username">\n200'
        if "MAIN_VERSION_LAST_UPGRADE" in commande:
            return 0, dq.version_epinglee() + "\n"
        if "llx_user" in commande:
            if "demo-account" in p:
                return 0, "admin\nerplibre_api\ndemo_user\n"
            return 0, "erplibre_api\nadmin\n"
        if "install.lock" in commande:
            return 0, "ok"
        raise AssertionError(f"commande inattendue : {commande[:120]}")


# Ce qu'OpenSSH écrit sur stderr à chaque connexion quand
# UserKnownHostsFile=/dev/null et que LogLevel laisse passer INFO.
AVERTISSEMENT_SSH = (
    "Warning: Permanently added '192.0.2.10' (ED25519) to the list of known"
    " hosts."
)


def _ssh_simule(vm):
    """Un subprocess.run qui répond comme ssh vers la VM simulée : la
    réponse de `vm` sur stdout, l'avertissement d'OpenSSH sur stderr, ou
    mêlés quand l'appelant demande stderr=STDOUT."""
    import subprocess

    def run(argv, **kw):
        assert argv[0] == "ssh", argv
        code, sortie = vm.repondre(argv[-2], argv[-1])
        erreur = AVERTISSEMENT_SSH + "\n"
        if kw.get("stderr") == subprocess.STDOUT:
            return subprocess.CompletedProcess(argv, code, erreur + sortie)
        return subprocess.CompletedProcess(argv, code, sortie, erreur)

    return run


class LaSortieDeSsh(unittest.TestCase):
    """OpenSSH écrit sur stderr à chaque connexion : seule stdout se lit."""

    def test_stdout_only_is_parsed_and_stderr_is_kept(self):
        etat = _etat()
        vm = mock.Mock()
        vm.repondre = lambda cible, commande: (0, json.dumps(etat))
        with mock.patch.object(dq.subprocess, "run", _ssh_simule(vm)):
            code, sortie, erreur = dq.distant("vm", dq.CMD_SHOW)
        self.assertEqual(code, 0)
        self.assertEqual(dq.objet_json(sortie), etat)
        self.assertIn("Permanently added", erreur)

    def test_ssh_is_quiet_below_errors(self):
        vus = []

        def run(argv, **kw):
            import subprocess

            vus.append(argv)
            return subprocess.CompletedProcess(argv, 0, "", "")

        with mock.patch.object(dq.subprocess, "run", run):
            dq.distant("vm", "true")
        self.assertIn("LogLevel=ERROR", vus[0])
        self.assertEqual(dq.ssh_base("vm")[-1], "vm")
        self.assertIn("LogLevel=ERROR", dq.ssh_base("vm"))

    def test_stderr_reaches_the_failure_log(self):
        vm = mock.Mock()
        vm.repondre = lambda cible, commande: (1, "")
        log = os.path.join(tempfile.mkdtemp(prefix="dlb-log-"), "x.log")
        self.addCleanup(shutil.rmtree, os.path.dirname(log))
        with mock.patch.object(dq.subprocess, "run", _ssh_simule(vm)):
            c = dq.Controle("vm", log, "show")
            c.lire(dq.CMD_SHOW)
            c.clore(False)
        with open(log, encoding="utf-8") as fh:
            self.assertIn("Permanently added", fh.read())


class UneCourseSimulee(unittest.TestCase):
    """Une VM du début à la fin, chaque appel vers elle remplacé."""

    def setUp(self):
        self.maison = tempfile.mkdtemp(prefix="dlb-course-")
        self.addCleanup(shutil.rmtree, self.maison, ignore_errors=True)
        self.detruites = []

    def _courir(self, vm, *args, installe=0):
        self.lances = []

        def lancer(argv, *a, **k):
            self.lances.append(argv[-1])
            return installe if "install_native" in argv[-1] else 0

        with (
            mock.patch.object(
                dq,
                "creer_vm",
                lambda nom, journal, dry_run: (nom, "uuid-0001", True),
            ),
            mock.patch.object(dq, "adresse_de", lambda nom, j: "192.0.2.10"),
            mock.patch.object(dq, "attendre_ssh", lambda nom, j: True),
            mock.patch.object(dq, "lancer", lancer),
            mock.patch.object(dq, "deposer_code", lambda *a: True),
            mock.patch.object(dq, "arbre_propre", lambda r: True),
            mock.patch.object(dq, "plan_tient", lambda j: True),
            mock.patch.object(
                dq, "creer_bundle", lambda d, j: ("a" * 40, "/x.bundle")
            ),
            mock.patch.object(dq.subprocess, "run", _ssh_simule(vm)),
            mock.patch.object(
                dq,
                "detruire_etage1",
                lambda j, nom, attendu=None: self.detruites.append(
                    (nom, attendu)
                )
                or True,
            ),
            mock.patch.object(dq, "retirer_alias", lambda *a: None),
        ):
            code, sortie = _mener(*args, maison=self.maison)
        return code, sortie

    def _rapport(self):
        dossier = os.path.join(self.maison, ".erplibre/longtest")
        (nom,) = [f for f in os.listdir(dossier) if f.endswith(".json")]
        with open(os.path.join(dossier, nom), encoding="utf-8") as fh:
            return json.load(fh)

    def test_everything_passes_and_the_vm_is_destroyed(self):
        vm = VMSimulee()
        code, sortie = self._courir(vm)
        self.assertEqual(0, code, sortie)
        rapport = self._rapport()
        ligne = rapport["systeme"]
        self.assertEqual(ligne["verdict"], "PASSED", sortie)
        self.assertIsNone(ligne["etape"])
        noms = [c["nom"] for c in ligne["controles"]]
        self.assertEqual(noms, list(dq.CONTROLES + dq.CONTROLES_OFFICIELS))
        self.assertEqual(len(vm.setups), 2)
        self.assertIn("official", json.dumps(ligne))
        # La VM, nommée par son UUID, part ; le rapport n'en garde rien.
        self.assertEqual(len(self.detruites), 1)
        self.assertEqual(self.detruites[0][1], "uuid-0001")
        self.assertEqual(rapport["etages"], [])
        # La branche locale est posée avant la commande du menu.
        branche = self.lances.index(dq.commande_branche())
        install = next(
            i for i, c in enumerate(self.lances) if "install_native" in c
        )
        self.assertLess(branche, install)

    def test_each_check_is_a_named_line_of_the_system_log(self):
        self._courir(VMSimulee())
        dossier = os.path.join(self.maison, ".erplibre/longtest")
        (sous,) = [
            d
            for d in os.listdir(dossier)
            if os.path.isdir(os.path.join(dossier, d))
        ]
        with open(
            os.path.join(dossier, sous, dq.JOURNAL_SYSTEME), encoding="utf-8"
        ) as fh:
            log = fh.read()
        for nom in dq.CONTROLES + dq.CONTROLES_OFFICIELS:
            with self.subTest(nom=nom):
                self.assertIn(f"── contrôle {nom} : réussi", log)

    def test_the_first_failure_names_the_verdict(self):
        code, sortie = self._courir(VMSimulee(pannes={"api"}))
        self.assertEqual(1, code)
        ligne = self._rapport()["systeme"]
        self.assertEqual(ligne["verdict"], "FAILED")
        self.assertEqual(ligne["etape"], "api")
        # Les autres contrôles passent quand même : un seul échec ne cache
        # pas l'état du reste.
        ok = {c["nom"]: c["ok"] for c in ligne["controles"]}
        self.assertTrue(ok["counts"])
        self.assertTrue(ok["official-locks"])

    def test_a_rerun_that_changes_something_is_not_idempotent(self):
        code, _ = self._courir(VMSimulee(pannes={"idempotent"}))
        self.assertEqual(1, code)
        self.assertEqual(self._rapport()["systeme"]["etape"], "idempotent")

    def test_counts_that_move_are_not_idempotent(self):
        code, _ = self._courir(VMSimulee(pannes={"counts-move"}))
        self.assertEqual(1, code)
        self.assertEqual(self._rapport()["systeme"]["etape"], "idempotent")

    def test_a_demo_account_left_active_fails(self):
        code, _ = self._courir(VMSimulee(pannes={"demo-account"}))
        self.assertEqual(1, code)
        self.assertEqual(self._rapport()["systeme"]["etape"], "official-users")

    def test_a_failed_official_demo_stops_its_checks(self):
        code, _ = self._courir(VMSimulee(pannes={"official"}))
        self.assertEqual(1, code)
        ligne = self._rapport()["systeme"]
        self.assertEqual(ligne["etape"], "official-setup")
        noms = [c["nom"] for c in ligne["controles"]]
        self.assertNotIn("official-version", noms)

    def test_without_the_official_demo(self):
        vm = VMSimulee()
        code, sortie = self._courir(vm, "--sans-demo-officielle")
        self.assertEqual(0, code, sortie)
        noms = [c["nom"] for c in self._rapport()["systeme"]["controles"]]
        self.assertEqual(noms, list(dq.CONTROLES))
        self.assertEqual(len(vm.setups), 1)

    def test_a_failed_install_skips_the_checks(self):
        code, _ = self._courir(VMSimulee(), installe=1)
        self.assertEqual(1, code)
        ligne = self._rapport()["systeme"]
        self.assertEqual(ligne["etape"], "install")
        self.assertEqual(ligne["controles"], [])

    def test_kept_vm_stays_in_the_report(self):
        code, _ = self._courir(VMSimulee(), "--garder")
        self.assertEqual(0, code)
        self.assertEqual(self.detruites, [])
        (etage,) = self._rapport()["etages"]
        self.assertEqual(etage["uuid"], "uuid-0001")
        self.assertEqual(etage["niveau"], 1)

    def test_a_dirty_tree_stops_before_anything(self):
        with mock.patch.object(dq, "arbre_propre", lambda r: False):
            with mock.patch.object(
                dq, "creer_vm", side_effect=AssertionError("VM créée")
            ):
                code, sortie = _mener(maison=self.maison)
        self.assertEqual(1, code)
        self.assertIn("fichiers suivis", sortie)


class LeVerrouEtLeMenu(unittest.TestCase):
    def setUp(self):
        from script.todo.todo import TODO

        self.todo = TODO.__new__(TODO)

    def test_it_shares_the_lock_and_the_undo(self):
        import descente

        from script.todo.longtest_menu import SCRIPTS_DEFAISABLES

        self.assertIn("dolibarr_qemu.py", descente.SCRIPTS)
        self.assertIn("dolibarr_qemu.py", SCRIPTS_DEFAISABLES)

    def test_the_menu_dispatches_plan_and_run(self):
        """15 : le plan, 16 : la course."""
        vus = []
        self.todo.fill_help_info = lambda choix: ""
        self.todo._longtest_run = lambda nom, args="", demander=None: (
            vus.append((nom, args))
        )
        with mock.patch(
            "script.todo.longtest_menu.click.prompt",
            side_effect=["15", "16", "0"],
        ):
            with contextlib.redirect_stdout(io.StringIO()):
                self.todo.prompt_execute_longtest()
        self.assertEqual(
            vus,
            [("dolibarr_qemu.py", "--dry-run"), ("dolibarr_qemu.py", "")],
        )

    def test_every_label_is_translated(self):
        from script.todo.todo_i18n import TRANSLATIONS

        for cle in (
            "Dolibarr in a configured VM: plan only (dry-run)",
            "Dolibarr in a configured VM: run it",
        ):
            with self.subTest(cle=cle):
                self.assertIn(cle, TRANSLATIONS)
                self.assertTrue(TRANSLATIONS[cle].get("fr"))
                self.assertTrue(TRANSLATIONS[cle].get("en"))


class LeReadme(unittest.TestCase):
    def test_the_readme_documents_it_in_both_languages(self):
        """La source est le .base.md ; les deux .md en sont générés."""
        base = (RACINE / "long_test/README.base.md").read_text(
            encoding="utf-8"
        )
        self.assertEqual(base.count("## dolibarr_qemu.py"), 2)
        for nom in ("README.md", "README.fr.md"):
            with self.subTest(nom=nom):
                texte = (RACINE / "long_test" / nom).read_text(
                    encoding="utf-8"
                )
                self.assertIn("## dolibarr_qemu.py", texte)


if __name__ == "__main__":
    unittest.main()
