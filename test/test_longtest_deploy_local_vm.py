#!/usr/bin/env python3
# © 2026 TechnoLibre (http://www.technolibre.ca)
# License AGPL-3.0 or later (http://www.gnu.org/licenses/agpl)
"""Le test long du déploiement automatique (long_test/deploy_local_vm.py).

Lui crée une vraie VM et y déploie deux Odoo pendant de longues minutes ;
ceux-ci tiennent ses parties pures en quelques millisecondes :

- le nom de la VM, la ligne de déploiement lue par deploy_qemu.py ;
- chaque commande du moteur, lue par l'analyseur du moteur lui-même ;
- les configs JSON, relues et validées par DeployConfig, et les plans
  qu'elles donnent ;
- les lectures : version d'Odoo, JSON du moteur, « ss », état du pare-feu,
  rapport de check-external produit par probe.check_external ;
- les phases retenues par --phases, les dépendances, le verdict et le code
  de sortie ;
- --dry-run et « --detruire --dry-run », menés sans rien lancer ;
- l'inscription au verrou des tests longs et au menu.

Les noms et les valeurs sont inventés.
"""

import contextlib
import io
import json
import os
import stat
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

sys.argv = ["todo.py"]

RACINE = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(RACINE / "long_test"))
sys.path.insert(0, str(RACINE))

import deploy_local_vm as dl  # noqa: E402
import descente  # noqa: E402

from script.deploy_local import common, firewall, plan, probe  # noqa: E402
from script.deploy_local.__main__ import build_parser  # noqa: E402

SCRIPT = RACINE / "long_test" / "deploy_local_vm.py"
NOM = "deploy-local-ubuntu-2404-20260101-000000"
ADRESSE = "192.0.2.41"


def _faits():
    """Les faits d'une VM Ubuntu fraîche, Docker posé."""
    return common.HostFacts(
        target="ssh:hote-demo",
        user="demo",
        group="demo",
        home="/srv/demo",
        os_id="ubuntu",
        os_like=["debian"],
        compose_cmd=["docker", "compose"],
        container_runtime="docker",
        commands={"openssl": True, "git": True, "apt-get": True},
    )


def _mener(*args, maison):
    """mener() dans ce processus, sur un HOME vide, sans verrou ni
    sous-processus réel. Rend (code, sortie, appels de subprocess.run)."""
    appels = []

    def faux_run(argv, *a, **k):
        appels.append(list(argv))
        return subprocess.CompletedProcess(argv, 1, "", "")

    sortie = io.StringIO()
    with (
        mock.patch.dict(os.environ, {"HOME": maison}),
        mock.patch.object(dl, "autre_descente", lambda: []),
        mock.patch.object(dl.subprocess, "run", faux_run),
        contextlib.redirect_stdout(sortie),
    ):
        code = dl.mener(list(args))
    return code, sortie.getvalue(), appels


class LaVM(unittest.TestCase):
    def test_the_name_is_a_hostname(self):
        nom = dl.nom_vm("ubuntu", "24.04", "20260101-000000")
        self.assertEqual(nom, NOM)
        self.assertRegex(nom, r"^[a-z0-9-]+$")

    def test_deploy_qemu_reads_every_option(self):
        from script.qemu import deploy_qemu

        argv = dl.argv_deploiement(NOM, "debian", "12", "/k.pub", ["--cache-bypass"])
        self.assertNotIn("sudo", argv)
        self.assertEqual(argv[:2], [dl.PYTHON_VENV, dl.DEPLOY])
        args = deploy_qemu.build_parser().parse_args(argv[2:])
        self.assertEqual((args.distro, args.version, args.name), ("debian", "12", NOM))
        self.assertEqual((args.vcpus, args.memory), (dl.VCPUS, dl.RAM_MIB))
        self.assertEqual(args.disk_size, f"{dl.DISQUE_GO}G")
        self.assertTrue(args.no_upgrade)
        self.assertTrue(args.cache_bypass)

    def test_the_key_is_optional(self):
        self.assertNotIn("--ssh-key", dl.argv_deploiement(NOM, "ubuntu", "24.04"))

    def test_only_the_two_systems_are_run(self):
        self.assertTrue(dl.systeme_valide("ubuntu", "24.04"))
        self.assertTrue(dl.systeme_valide("debian", "12"))
        self.assertFalse(dl.systeme_valide("debian", "13"))
        self.assertFalse(dl.systeme_valide("fedora", "42"))

    def test_deploy_qemu_carries_both_images(self):
        from script.qemu import deploy_qemu

        for distro, versions in dl.SYSTEMES.items():
            for version in versions:
                with self.subTest(distro=distro, version=version):
                    self.assertIn(version, deploy_qemu.DISTROS[distro][0])


class LeMoteur(unittest.TestCase):
    """Chaque commande de la course passe l'analyseur du moteur."""

    def _lire(self, argv):
        self.assertEqual(argv[1:3], ["-m", "script.deploy_local"])
        return build_parser().parse_args(argv[3:])

    def test_the_alias_reads_the_ssh_config(self):
        acces = dl.acces_moteur("alias", NOM, ADRESSE, "/k")
        args = self._lire(dl.argv_moteur(acces, "--json", "probe"))
        self.assertEqual((args.ssh_host, args.ssh_config), (NOM, True))
        self.assertIsNone(args.ssh_user)
        self.assertIsNone(args.ssh_key)
        self.assertEqual((args.command, args.json), ("probe", True))
        self.assertEqual(args.sudo_mode, "nopasswd")

    def test_the_explicit_access_names_host_user_and_key(self):
        acces = dl.acces_moteur("explicite", NOM, ADRESSE, "/k")
        args = self._lire(dl.argv_moteur(acces, "firewall", "plan"))
        self.assertEqual(args.ssh_host, ADRESSE)
        self.assertEqual(args.ssh_user, "erplibre")
        self.assertEqual(args.ssh_key, "/k")
        self.assertFalse(args.ssh_config)
        self.assertEqual((args.command, args.action), ("firewall", "plan"))

    def test_an_unknown_access_is_refused(self):
        with self.assertRaises(ValueError):
            dl.acces_moteur("autre", NOM)

    def test_every_command_of_the_run_parses(self):
        acces = dl.acces_moteur("alias", NOM)
        for args, attendu in (
            (("--yes", "apply", "deploy", "--config", "c.json"), "apply"),
            (("plan", "deploy", "--config", "c.json"), "plan"),
            (("--json", "probe", "--config", "c.json"), "probe"),
            (("--json", "firewall", "status"), "firewall"),
            (("--yes", "firewall", "apply"), "firewall"),
            (("--yes", "firewall", "remove"), "firewall"),
            (("--yes", "fail2ban", "apply"), "fail2ban"),
            (
                (
                    "--json",
                    "check-external",
                    "--workspace",
                    dl.WS_DOCKER,
                    "--address",
                    ADRESSE,
                ),
                "check-external",
            ),
        ):
            with self.subTest(args=args):
                lu = self._lire(dl.argv_moteur(acces, *args))
                self.assertEqual(lu.command, attendu)
                # Les options globales restent devant la sous-commande :
                # le « --ssh-port » de firewall n'est pas celui de SSH.
                self.assertEqual(lu.ssh_host, NOM)


class LesConfigs(unittest.TestCase):
    def test_each_config_is_a_valid_deploy_config(self):
        faits = _faits()
        for config in (
            dl.config_docker(dl.PORTS_DOCKER),
            dl.config_docker(dl.PORTS_REDEPLOY),
            dl.config_git(),
        ):
            with self.subTest(mode=config["mode"], ports=config["ports"]):
                cfg = plan.DeployConfig.from_dict(config).normalized(faits)
                self.assertEqual(cfg.validate(faits), [])
                self.assertTrue(cfg.workspace.startswith("/srv/demo/"))

    def test_the_docker_workspace_hides_odoo_behind_nginx(self):
        cfg = plan.DeployConfig.from_dict(dl.config_docker(dl.PORTS_DOCKER))
        cfg = cfg.normalized(_faits())
        self.assertEqual(cfg.bind, "127.0.0.1")
        self.assertEqual(cfg.ssl_mode, "selfsigned")
        self.assertEqual(cfg.domains, [dl.DOMAINE])
        self.assertTrue(cfg.image)

    def test_the_redeploy_only_moves_the_ports(self):
        avant = dl.config_docker(dl.PORTS_DOCKER)
        apres = dl.config_docker(dl.PORTS_REDEPLOY)
        self.assertNotEqual(avant["ports"], apres["ports"])
        del avant["ports"], apres["ports"]
        self.assertEqual(avant, apres)
        ports = set(dl.PORTS_DOCKER.values()) | set(dl.PORTS_REDEPLOY.values())
        self.assertFalse(ports & set(dl.PORTS_GIT.values()))

    def test_the_plans_carry_what_the_phases_check(self):
        faits = _faits()
        docker = plan.DeployConfig.from_dict(dl.config_docker(dl.PORTS_DOCKER))
        git = plan.DeployConfig.from_dict(dl.config_git())
        ids_docker = {s.id for s in plan.plan_deploy(docker, faits).all_steps()}
        ids_git = {s.id for s in plan.plan_deploy(git, faits).all_steps()}
        self.assertIn("cert-selfsigned", ids_docker)
        self.assertTrue(any(i.startswith("nginx-test") for i in ids_docker))
        for etape in ("git-clone", "install-os", "install", "unit-enable"):
            with self.subTest(etape=etape):
                self.assertIn(etape, ids_git)

    def test_the_file_is_private_and_reads_back(self):
        with tempfile.TemporaryDirectory() as dossier:
            chemin = dl.ecrire_config(os.path.join(dossier, "c.json"), dl.config_git())
            self.assertEqual(stat.S_IMODE(os.stat(chemin).st_mode), 0o600)
            with open(chemin, encoding="utf-8") as fh:
                self.assertEqual(json.load(fh), dl.config_git())


class LesLectures(unittest.TestCase):
    def test_the_version_request_goes_through_nginx(self):
        argv = dl.argv_version_https(dl.DOMAINE, ADRESSE)
        self.assertIn(f"{dl.DOMAINE}:443:{ADRESSE}", argv)
        self.assertIn("-sk", argv)
        self.assertEqual(argv[-1], f"https://{dl.DOMAINE}:443{dl.ROUTE_VERSION}")
        direct = dl.argv_version_http(ADRESSE, 8369)
        self.assertEqual(direct[-1], f"http://{ADRESSE}:8369{dl.ROUTE_VERSION}")

    def test_the_version_is_read_from_the_json_rpc_answer(self):
        reponse = {"jsonrpc": "2.0", "result": {"server_version": "18.0"}}
        self.assertEqual(dl.lire_version(json.dumps(reponse)), "18.0")
        for texte in ("", "<html>502</html>", '{"error": {}}', "[]"):
            with self.subTest(texte=texte):
                self.assertEqual(dl.lire_version(texte), "")

    def test_the_last_json_object_wins(self):
        texte = 'bruit\n{"a": 1}\n{"report": {"items": []}}\n'
        self.assertEqual(dl.dernier_json(texte), {"report": {"items": []}})
        self.assertEqual(dl.dernier_json("rien\n{tronqué"), {})

    def test_ss_is_read_by_port(self):
        texte = (
            "LISTEN 0 4096 127.0.0.1:8269 0.0.0.0:*\n"
            "LISTEN 0 4096 [::]:22 [::]:*\n"
            "LISTEN 0 4096 0.0.0.0:22 0.0.0.0:*\n"
            "LISTEN 0 511 0.0.0.0:443 0.0.0.0:*\n"
        )
        self.assertEqual(dl.adresses_a_l_ecoute(texte, 8269), ["127.0.0.1"])
        self.assertEqual(dl.adresses_a_l_ecoute(texte, 22), ["::", "0.0.0.0"])
        self.assertEqual(dl.adresses_a_l_ecoute(texte, 8169), [])


class LePareFeu(unittest.TestCase):
    def test_the_signature_fields_exist_in_the_engine_status(self):
        """Un champ renommé dans FirewallFacts rendrait la comparaison
        aveugle : il vaudrait False avant comme après."""
        connus = firewall.FirewallFacts().to_dict()
        for champ in dl.CHAMPS_PARE_FEU:
            with self.subTest(champ=champ):
                self.assertIn(champ, connus)

    def test_an_untouched_host_filters_nothing(self):
        neuf = dl.signature_pare_feu(firewall.FirewallFacts().to_dict())
        self.assertFalse(dl.pare_feu_actif(neuf))

    def test_undetermined_and_false_are_the_same_state(self):
        avant = dl.signature_pare_feu({"ufw_active": None, "nft_table": None})
        apres = dl.signature_pare_feu({"ufw_active": False, "ufw_added": []})
        self.assertEqual(dl.ecarts_pare_feu(avant, apres), [])

    def test_a_rule_or_a_tool_left_behind_is_named(self):
        avant = dl.signature_pare_feu({})
        apres = dl.signature_pare_feu(
            {"ufw_active": True, "ufw_added": ["erplibre:ssh:allow:tcp/22:any"]}
        )
        self.assertTrue(dl.pare_feu_actif(apres))
        self.assertEqual(dl.ecarts_pare_feu(avant, apres), ["ufw_active", "ufw_added"])


class LeControleExterne(unittest.TestCase):
    """juger_externe lit le rapport que probe.check_external produit."""

    def _rapport(self, https, ports):
        def tcp(adresse, port, banner=False):
            return ports.get(port, "closed")

        rapport = probe.check_external(
            ADRESSE,
            domains=[dl.DOMAINE],
            odoo_ports=list(dl.PORTS_REDEPLOY.values()),
            ssh_port=22,
            https=lambda domaine, connect_to=None, now=None: https,
            tcp=tcp,
        )
        return rapport.to_dict()

    def test_the_self_signed_certificate_is_the_only_admitted_block(self):
        auto_signe = probe.HttpsResult(
            status=None, verified=False, error="self-signed certificate"
        )
        rapport = self._rapport(auto_signe, {22: "open", 80: "open"})
        ecarts = dl.juger_externe(rapport, dl.DOMAINE, dl.PORTS_REDEPLOY.values())
        self.assertEqual(ecarts, [])

    def test_an_open_odoo_port_is_named(self):
        auto_signe = probe.HttpsResult(status=None, verified=False, error="x")
        rapport = self._rapport(auto_signe, {22: "open", 80: "open", 8269: "open"})
        ecarts = dl.juger_externe(rapport, dl.DOMAINE, dl.PORTS_REDEPLOY.values())
        self.assertEqual(len(ecarts), 1)
        self.assertIn("external.odoo.8269", ecarts[0])

    def test_an_https_that_does_not_answer_is_named(self):
        muet = probe.HttpsResult(status=None, verified=None, error="refused")
        rapport = self._rapport(muet, {22: "open", 80: "open"})
        ecarts = dl.juger_externe(rapport, dl.DOMAINE, dl.PORTS_REDEPLOY.values())
        self.assertEqual(len(ecarts), 1)
        self.assertIn(f"external.https.{dl.DOMAINE}", ecarts[0])

    def test_a_missing_item_is_named(self):
        ecarts = dl.juger_externe({"items": []}, dl.DOMAINE, [8269])
        self.assertIn("external.ssh absent", ecarts)
        self.assertIn("external.odoo.8269 absent", ecarts)


class LesPhases(unittest.TestCase):
    def test_every_phase_has_its_function_and_description(self):
        self.assertEqual(set(dl.PHASES), set(dl.DEPENDANCES))
        self.assertEqual(set(dl.PHASES), set(dl.FONCTIONS))
        self.assertEqual(set(dl.PHASES), set(dl.DESCRIPTION))

    def test_a_phase_only_depends_on_earlier_ones(self):
        for rang, phase in enumerate(dl.PHASES):
            for avant in dl.DEPENDANCES[phase]:
                with self.subTest(phase=phase, avant=avant):
                    self.assertLess(dl.PHASES.index(avant), rang)

    def test_all_phases_by_default(self):
        self.assertEqual(dl.phases_choisies(""), list(dl.PHASES))

    def test_a_subset_brings_its_dependencies(self):
        self.assertEqual(dl.phases_choisies("git"), ["vm", "git"])
        self.assertEqual(
            dl.phases_choisies("check-external,probe"),
            ["vm", "probe", "docker", "redeploy", "firewall", "check-external"],
        )

    def test_an_unknown_phase_is_refused(self):
        with self.assertRaises(ValueError):
            dl.phases_choisies("vm,inconnue")

    def test_a_failed_dependency_skips(self):
        verdicts = {"vm": "PASSED", "docker": "FAILED"}
        self.assertEqual(dl.bloquee_par("redeploy", verdicts), ["docker"])
        self.assertEqual(dl.bloquee_par("git", verdicts), [])

    def test_each_phase_prints_pass_or_fail(self):
        self.assertEqual(
            dl.ligne_verdict({"etape": "vm", "verdict": "PASSED", "detail": ""}),
            "  PASS vm : PASSED",
        )
        self.assertEqual(
            dl.ligne_verdict(
                {"etape": "git", "verdict": "FAILED", "detail": "git-unit"}
            ),
            "  FAIL git : FAILED(git-unit)",
        )

    def test_the_exit_code_is_non_zero_on_any_failure(self):
        ok = {"etape": "vm", "verdict": "PASSED"}
        garde = {"etape": "cleanup", "verdict": "SKIPPED", "detail": "--garder"}
        saute = {"etape": "git", "verdict": "SKIPPED", "detail": "after vm"}
        tombe = {"etape": "docker", "verdict": "FAILED", "detail": "docker-odoo"}
        self.assertEqual(dl.code_sortie([ok, garde]), 0)
        self.assertEqual(dl.code_sortie([ok, saute]), 1)
        self.assertEqual(dl.code_sortie([ok, tombe]), 1)


class LaLigneDeCommande(unittest.TestCase):
    def setUp(self):
        self.maison = tempfile.mkdtemp()
        self.addCleanup(lambda: __import__("shutil").rmtree(self.maison))

    def test_the_dry_run_creates_nothing(self):
        code, sortie, appels = _mener("--dry-run", maison=self.maison)
        self.assertEqual(code, 0)
        self.assertEqual(appels, [])
        for phase in dl.PHASES:
            self.assertIn(phase, sortie)
        self.assertIn("--distro ubuntu --version 24.04", sortie)
        self.assertIn("--ssh-config --sudo-mode nopasswd --yes apply deploy", sortie)
        self.assertIn("rien n'a été créé", sortie)
        rapports = list(Path(self.maison, ".erplibre/longtest").glob("*.json"))
        self.assertEqual(len(rapports), 1)
        self.assertTrue(rapports[0].name.endswith("-dryrun.json"))
        self.assertTrue(json.loads(rapports[0].read_text())["dry_run"])

    def test_debian_and_a_subset(self):
        code, sortie, appels = _mener(
            "--dry-run",
            "--distro",
            "debian",
            "--acces",
            "explicite",
            "--phases",
            "git",
            maison=self.maison,
        )
        self.assertEqual(code, 0)
        self.assertEqual(appels, [])
        self.assertIn("--distro debian --version 12", sortie)
        self.assertIn("--ssh-user erplibre", sortie)
        self.assertNotIn("firewall", sortie)

    def test_an_unknown_system_or_phase_is_refused(self):
        for args in (("--distro", "debian", "--version", "13"), ("--phases", "x")):
            with self.subTest(args=args):
                with contextlib.redirect_stderr(io.StringIO()):
                    with self.assertRaises(SystemExit):
                        _mener("--dry-run", *args, maison=self.maison)

    def _rapport(self, nom, **champs):
        dossier = Path(self.maison, ".erplibre/longtest")
        dossier.mkdir(parents=True, exist_ok=True)
        rapport = {"outil": dl.OUTIL, "dry_run": False, "pid": 0, **champs}
        (dossier / nom).write_text(json.dumps(rapport))

    def test_undo_dry_run_lists_without_touching(self):
        self._rapport(
            "deploy-local-20260101-000000.json",
            etages=[{"nom": "deploy-local-ubuntu-2404-c", "uuid": "u-2"}],
            known_hosts=[ADRESSE],
        )
        code, sortie, appels = _mener("--detruire", "--dry-run", maison=self.maison)
        self.assertEqual(code, 0)
        self.assertEqual(appels, [])
        self.assertIn("deploy-local-ubuntu-2404-c (u-2)", sortie)
        self.assertIn(f"known_hosts  {ADRESSE}", sortie)
        self.assertIn("rien ne sera défait", sortie)

    def test_nothing_to_undo(self):
        code, sortie, appels = _mener("--detruire", maison=self.maison)
        self.assertEqual(code, 0)
        self.assertEqual(appels, [])
        self.assertIn("rien à faire", sortie)


class LInscription(unittest.TestCase):
    def test_it_is_executable(self):
        self.assertTrue(os.access(SCRIPT, os.X_OK))

    def test_the_lock_and_the_undo_know_it(self):
        from script.todo.longtest_menu import SCRIPTS_DEFAISABLES

        self.assertIn("deploy_local_vm.py", descente.SCRIPTS)
        self.assertIn("deploy_local_vm.py", SCRIPTS_DEFAISABLES)

    def test_a_real_deployment_is_not_a_long_test(self):
        # Le moteur, lancé par -m, ne prend pas le verrou des tests longs ;
        # le test long, lui, le prend.
        moteur = ["python3", "-m", "script.deploy_local", "apply", "deploy"]
        self.assertFalse(descente._execute_un_script(moteur))
        test_long = ["python3", "./long_test/deploy_local_vm.py", "--garder"]
        self.assertTrue(descente._execute_un_script(test_long))

    def test_the_menu_dispatches_plan_and_runs(self):
        from script.todo.todo import TODO

        todo = TODO.__new__(TODO)
        vus = []
        todo.fill_help_info = lambda choix: ""
        todo._longtest_run = lambda nom, args="", demander=None: vus.append((nom, args))
        with mock.patch(
            "script.todo.longtest_menu.click.prompt",
            side_effect=["22", "23", "24", "0"],
        ):
            with contextlib.redirect_stdout(io.StringIO()):
                todo.prompt_execute_longtest()
        self.assertEqual(
            vus,
            [
                ("deploy_local_vm.py", "--dry-run"),
                ("deploy_local_vm.py", ""),
                ("deploy_local_vm.py", "--distro debian --version 12"),
            ],
        )

    def test_every_label_is_translated(self):
        from script.todo.todo_i18n import TRANSLATIONS

        for cle in (
            "Automatic deployment on a VM: plan only (dry-run)",
            "Automatic deployment on a VM: run it",
            "Automatic deployment on a VM: run it on Debian 12",
        ):
            with self.subTest(cle=cle):
                self.assertTrue(TRANSLATIONS[cle].get("fr"))
                self.assertTrue(TRANSLATIONS[cle].get("en"))

    def test_it_is_documented_in_both_languages(self):
        doc = (RACINE / "long_test" / "README.base.md").read_text(encoding="utf-8")
        self.assertEqual(doc.count("## deploy_local_vm.py"), 2)


if __name__ == "__main__":
    unittest.main()
