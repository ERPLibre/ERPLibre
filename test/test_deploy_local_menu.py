#!/usr/bin/env python3
# © 2026 TechnoLibre (http://www.technolibre.ca)
# License AGPL-3.0 or later (http://www.gnu.org/licenses/agpl)
"""Le menu du déploiement automatique mène-t-il où il le dit, et ne
fait-il que ce que l'opérateur a confirmé ?

Deux familles d'épreuves :

- le câblage, lu dans l'arbre : l'entrée du menu Déploiement, les
  vingt-deux entrées du sous-menu et celles des sous-menus Pare-feu et
  fail2ban ont chacune la branche qui appelle leur méthode, les numéros se
  suivent, et chaque méthode existe sur TODO ;
- quelques actions jouées de bout en bout, réponses écrites d'avance sur
  click.prompt, click.confirm et getpass, avec un exécuteur factice : rien
  ne tourne, ni sudo, ni réseau, ni conteneur. L'exécuteur ne fait que
  retenir les plans qu'on lui demande d'appliquer. L'état du pare-feu et
  de fail2ban vient de faits écrits d'avance (`host_security` remplacé),
  jamais de l'hôte qui lance les tests.

Les valeurs sont inventées : domaine en example.test, utilisateur
« exemple », jeton « jeton-invente-… », adresses des plages de
documentation (192.0.2.0/24, 198.51.100.0/24, 203.0.113.0/24).
"""

import ast
import contextlib
import io
import sys
import unittest
from pathlib import Path
from unittest import mock

RACINE = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(RACINE))

from script.deploy_local import (  # noqa: E402
    dns_record,
    dockerhub,
    fail2ban,
    firewall,
)
from script.deploy_local import runner as runner_mod  # noqa: E402
from script.deploy_local import workspace as workspace_mod  # noqa: E402
from script.deploy_local.common import (  # noqa: E402
    HostFacts,
    Message,
    Secret,
    ValidationError,
)
from script.deploy_local.workspace import WorkspaceRecord  # noqa: E402
from script.todo import deploy_local_menu  # noqa: E402
from script.todo.todo import TODO  # noqa: E402

TODO_PY = RACINE / "script" / "todo" / "todo.py"
MENU_PY = RACINE / "script" / "todo" / "deploy_local_menu.py"

JETON = "jeton-invente-0123456789abcdef"

# La langue de l'interface vient de la configuration de TODO : une sortie
# se compare à la clé traduite, jamais au texte anglais.
T = deploy_local_menu.t


# --------------------------------------------------------------------------- #
# Lecture du câblage
# --------------------------------------------------------------------------- #
def _numero(noeud):
    """Le N d'un `if status == "N"`, None pour tout autre nœud."""
    if not (
        isinstance(noeud, ast.If)
        and isinstance(noeud.test, ast.Compare)
        and isinstance(noeud.test.left, ast.Name)
        and noeud.test.left.id == "status"
        and isinstance(noeud.test.ops[0], ast.Eq)
        and isinstance(noeud.test.comparators[0], ast.Constant)
    ):
        return None
    valeur = noeud.test.comparators[0].value
    return valeur if isinstance(valeur, str) else None


def cablage(chemin, methode):
    """(libellés numérotés, {numéro: (méthode, premier argument)}).

    Les libellés suivent la liste `choices` ; une entrée « section » ne
    consomme pas de numéro, comme dans fill_help_info. Les branches suivent
    la chaîne d'`elif` qui part de `if status == "0"`."""
    arbre = ast.parse(chemin.read_text(encoding="utf-8"))
    fonction = next(
        n
        for n in ast.walk(arbre)
        if isinstance(n, ast.FunctionDef) and n.name == methode
    )
    libelles = []
    tete = None
    for noeud in ast.walk(fonction):
        if (
            isinstance(noeud, ast.Assign)
            and isinstance(noeud.value, ast.List)
            and any(
                isinstance(c, ast.Name) and c.id == "choices"
                for c in noeud.targets
            )
        ):
            for entree in noeud.value.elts:
                cles = [k.value for k in entree.keys]
                if "section" in cles:
                    continue
                textes = [
                    n.value
                    for v in entree.values
                    for n in ast.walk(v)
                    if isinstance(n, ast.Constant) and isinstance(n.value, str)
                ]
                libelles.append(textes[0])
        elif tete is None and _numero(noeud) == "0":
            tete = noeud
    branches = {}
    noeud = tete
    while noeud is not None and _numero(noeud) is not None:
        appels = [
            n
            for instruction in noeud.body
            for n in ast.walk(instruction)
            if isinstance(n, ast.Call) and isinstance(n.func, ast.Attribute)
        ]
        if appels:
            appel = appels[0]
            argument = (
                appel.args[0].value
                if appel.args and isinstance(appel.args[0], ast.Constant)
                else None
            )
            branches.setdefault(_numero(noeud), (appel.func.attr, argument))
        else:
            branches.setdefault(_numero(noeud), ("", None))
        suite = noeud.orelse
        noeud = suite[0] if len(suite) == 1 else None
    return libelles, branches


class TestEntreeDuMenuDeploiement(unittest.TestCase):
    ENTREE = "Automatic deployment (Docker or git, nginx, SSL)..."

    def setUp(self):
        self.libelles, self.branches = cablage(
            TODO_PY, "prompt_execute_deploy"
        )

    def test_elle_suit_le_proxy_socks_dans_la_section_locale(self):
        rang = self.libelles.index(self.ENTREE) + 1
        socks = self.libelles.index("Configure a SOCKS proxy over SSH") + 1
        self.assertEqual(rang, socks + 1)
        self.assertEqual(
            self.branches[str(rang)][0], "prompt_execute_deploy_local"
        )

    def test_les_entrees_suivantes_gardent_leur_ecran(self):
        attendu = {
            "SSH (remote host)...": "prompt_execute_deploy_ssh",
            "QEMU/KVM - Deploy an Ubuntu VM (libvirt)": "prompt_execute_qemu",
            "VPN - Tunnels (L2TP/IPsec, WireGuard, OpenVPN...)": (
                "prompt_execute_vpn"
            ),
        }
        for libelle, methode in attendu.items():
            rang = str(self.libelles.index(libelle) + 1)
            self.assertEqual(self.branches[rang][0], methode, libelle)

    def test_numeros_continus(self):
        numeros = sorted(int(n) for n in self.branches if n != "0")
        self.assertEqual(numeros, list(range(1, len(self.libelles) + 1)))


class TestSousMenu(unittest.TestCase):
    # Chaque entrée, par sa clé i18n, et la méthode (avec son argument)
    # qu'elle DOIT atteindre. Le rang se lit dans la liste, jamais en dur.
    ATTENDU = {
        "Local deploy - Assistant (all-in-one, plan before running)": (
            "_deploy_local_assistant",
            None,
        ),
        "Local deploy - View workspaces": ("_deploy_local_view", None),
        "Local deploy - Choose target (this machine or SSH host)": (
            "_deploy_local_choose_target",
            None,
        ),
        "Local deploy - New workspace with Docker": (
            "_deploy_local_new_docker",
            None,
        ),
        "Local deploy - New workspace with git clone": (
            "_deploy_local_new_git",
            None,
        ),
        "Local deploy - Docker image (Docker Hub tag history)": (
            "_deploy_local_image",
            None,
        ),
        "Local deploy - Ports": ("_deploy_local_ports", None),
        "Local deploy - Workers and queue_job": (
            "_deploy_local_workers",
            None,
        ),
        "Local deploy - Database filter and database manager": (
            "_deploy_local_dbfilter",
            None,
        ),
        "Local deploy - Firewall": ("_deploy_local_firewall", None),
        "Local deploy - fail2ban": ("_deploy_local_fail2ban", None),
        "Local deploy - nginx vhost": ("_deploy_local_nginx", None),
        "Local deploy - SSL certificate": ("_deploy_local_ssl", None),
        "Local deploy - Cloudflare API key": (
            "_deploy_local_cloudflare_key",
            None,
        ),
        "Local deploy - Cloudflare DNS record": ("_deploy_local_dns", None),
        "Local deploy - Renew certificates": ("_deploy_local_renew", None),
        "Local deploy - Start": ("_deploy_local_service", "start"),
        "Local deploy - Stop": ("_deploy_local_service", "stop"),
        "Local deploy - Restart": ("_deploy_local_service", "restart"),
        "Local deploy - Status": ("_deploy_local_service", "status"),
        "Local deploy - Logs": ("_deploy_local_service", "logs"),
        "Local deploy - Install systemd service (git clone)": (
            "_deploy_local_systemd",
            None,
        ),
    }

    def test_chaque_entree_mene_a_sa_methode(self):
        libelles, branches = cablage(MENU_PY, "prompt_execute_deploy_local")
        self.assertEqual(sorted(libelles), sorted(self.ATTENDU))
        for rang, libelle in enumerate(libelles, 1):
            self.assertEqual(
                branches.get(str(rang)), self.ATTENDU[libelle], libelle
            )
        numeros = sorted(int(n) for n in branches if n != "0")
        self.assertEqual(numeros, list(range(1, len(libelles) + 1)))

    def test_le_menu_d_un_workspace_suit_son_affichage(self):
        libelles, branches = cablage(MENU_PY, "_deploy_local_workspace_menu")
        numeros = sorted(int(n) for n in branches if n.isdigit() and n != "0")
        self.assertEqual(numeros, list(range(1, len(libelles) + 1)))

    def test_le_menu_d_un_workspace_mene_au_pare_feu_et_a_fail2ban(self):
        libelles, branches = cablage(MENU_PY, "_deploy_local_workspace_menu")
        for libelle, methode in (
            ("Local deploy - Firewall", "_deploy_local_firewall"),
            ("Local deploy - fail2ban", "_deploy_local_fail2ban"),
        ):
            rang = str(libelles.index(libelle) + 1)
            self.assertEqual(branches[rang][0], methode, libelle)

    def test_la_configuration_precede_le_web(self):
        libelles, _branches = cablage(MENU_PY, "prompt_execute_deploy_local")
        rang = libelles.index
        self.assertEqual(
            rang("Local deploy - Firewall"),
            rang("Local deploy - Database filter and database manager") + 1,
        )
        self.assertEqual(
            rang("Local deploy - fail2ban"),
            rang("Local deploy - Firewall") + 1,
        )
        self.assertEqual(
            rang("Local deploy - nginx vhost"),
            rang("Local deploy - fail2ban") + 1,
        )

    def test_les_actions_de_service_suivent_leurs_numeros(self):
        """SERVICE_ACTIONS donne l'ordre des entrées de service : chaque
        action garde le numéro que son libellé occupe."""
        libelles, branches = cablage(MENU_PY, "prompt_execute_deploy_local")
        for action in deploy_local_menu.SERVICE_ACTIONS:
            libelle = "Local deploy - " + action.capitalize()
            rang = str(libelles.index(libelle) + 1)
            self.assertEqual(
                branches[rang], ("_deploy_local_service", action), libelle
            )

    def test_les_methodes_existent_sur_todo(self):
        for methode, _argument in self.ATTENDU.values():
            self.assertTrue(callable(getattr(TODO, methode, None)), methode)
        self.assertTrue(callable(TODO.prompt_execute_deploy_local))

    def test_le_fil_d_ariane_nomme_les_deux_menus(self):
        self.assertEqual(
            TODO._MENU_LABELS.get("prompt_execute_deploy_local"),
            "Local deploy",
        )
        self.assertIn("_deploy_local_workspace_menu", TODO._MENU_LABELS)


class TestSousMenusSecurite(unittest.TestCase):
    ATTENDU = {
        "_deploy_local_firewall": {
            "Local deploy - Firewall - Configure": "_dl_firewall_configure",
            "Local deploy - Firewall - Status": "_dl_firewall_status",
            "Local deploy - Firewall - Remove the ERPLibre rules": (
                "_dl_firewall_remove"
            ),
            "Local deploy - Firewall - Roll back now": (
                "_dl_firewall_rollback"
            ),
        },
        "_deploy_local_fail2ban": {
            "Local deploy - fail2ban - Configure": "_dl_fail2ban_configure",
            "Local deploy - fail2ban - Status and banned IPs": (
                "_dl_fail2ban_status"
            ),
            "Local deploy - fail2ban - Unban an IP": "_dl_fail2ban_unban",
            "Local deploy - fail2ban - Remove the ERPLibre jails": (
                "_dl_fail2ban_remove"
            ),
        },
    }

    def test_chaque_entree_mene_a_sa_methode(self):
        for menu, attendu in self.ATTENDU.items():
            libelles, branches = cablage(MENU_PY, menu)
            self.assertEqual(libelles, list(attendu), menu)
            for rang, libelle in enumerate(libelles, 1):
                self.assertEqual(
                    branches.get(str(rang)), (attendu[libelle], None), libelle
                )
            numeros = sorted(int(n) for n in branches if n != "0")
            self.assertEqual(numeros, list(range(1, len(libelles) + 1)))

    def test_les_methodes_existent_sur_todo(self):
        for menu, attendu in self.ATTENDU.items():
            self.assertTrue(callable(getattr(TODO, menu, None)), menu)
            for methode in attendu.values():
                self.assertTrue(
                    callable(getattr(TODO, methode, None)), methode
                )


# --------------------------------------------------------------------------- #
# Fonctions pures
# --------------------------------------------------------------------------- #
class TestAffichage(unittest.TestCase):
    def test_etat_selon_la_sonde(self):
        record = WorkspaceRecord(path="/home/exemple/erplibre_demo")
        self.assertEqual(deploy_local_menu.etat_workspace(record), "?")
        record.live = {"listening": {"http": False, "longpolling": False}}
        self.assertEqual(deploy_local_menu.etat_workspace(record), "stopped")
        record.live = {"listening": {"http": True}}
        self.assertEqual(deploy_local_menu.etat_workspace(record), "running")
        record.live = {
            "listening": {},
            "containers": [{"name": "x", "state": "running"}],
        }
        self.assertEqual(deploy_local_menu.etat_workspace(record), "running")

    def test_la_ligne_porte_ports_domaines_et_jours(self):
        record = WorkspaceRecord(
            path="/home/exemple/erplibre_demo",
            mode="docker",
            odoo_version="18.0",
            ports={"http": 8069, "longpolling": 8072, "xmlrpcs": None},
            workers=4,
            domains=["*.example.test", "example.test"],
            certificates=[{"days_left": 40}, {"days_left": 12}],
        )
        ligne = deploy_local_menu.ligne_workspace(1, record)
        self.assertIn("erplibre_demo", ligne)
        self.assertIn("8069/8072", ligne)
        self.assertIn("*.example.test", ligne)
        self.assertIn(" 12 ", ligne)

    def test_premier_port_libre(self):
        self.assertEqual(
            deploy_local_menu.premier_port_libre(8069, {8069, 8070}), 8071
        )
        self.assertEqual(
            deploy_local_menu.premier_port_libre(8069, set()), 8069
        )

    def test_lire_liste_et_ports(self):
        self.assertEqual(
            deploy_local_menu.lire_liste(
                " 192.0.2.10, 203.0.113.0/24 192.0.2.10"
            ),
            ["192.0.2.10", "203.0.113.0/24"],
        )
        self.assertEqual(deploy_local_menu.lire_liste(""), [])
        self.assertEqual(deploy_local_menu.lire_ports("22, 2222"), [22, 2222])
        with self.assertRaises(ValidationError):
            deploy_local_menu.lire_ports("22,ssh")

    def test_lire_domaines(self):
        self.assertEqual(
            deploy_local_menu.lire_domaines(" *.Example.test, example.test. "),
            ["*.example.test", "example.test"],
        )


# --------------------------------------------------------------------------- #
# Actions jouées
# --------------------------------------------------------------------------- #
def faits(**kw):
    valeurs = dict(
        target="local",
        user="exemple",
        group="exemple",
        home="/home/exemple",
        uid=1000,
        cpu_count=4,
        ram_mb=8192,
        arch="amd64",
        os_id="debian",
        listening=[22],
        commands={"docker": True, "nginx": True, "systemctl": True},
        container_runtime="docker",
        container_cmd=["docker"],
        compose_cmd=["docker", "compose"],
        docker_without_sudo=True,
        rootless=False,
        postgresql_unit=True,
    )
    valeurs.update(kw)
    return HostFacts(**valeurs)


def workspace_docker(nom="erplibre_demo", http=8069, longpolling=8072):
    return WorkspaceRecord(
        path="/home/exemple/" + nom,
        mode="docker",
        mode_source="marker",
        odoo_version="18.0",
        image="docker.io/technolibre/erplibre:1.8.0_odoo_18.0_abc1234",
        image_tag="1.8.0_odoo_18.0_abc1234",
        config_method="compose",
        compose_project=nom,
        compose_managed=True,
        ports={"http": http, "longpolling": longpolling, "xmlrpcs": None},
        bind="0.0.0.0",
        workers=2,
        run_mode="compose",
        live={"listening": {"http": True, "longpolling": True}},
    )


class RunnerFactice:
    """Un exécuteur qui ne lance rien : `apply` retient le plan et ses
    secrets ; chaque sonde rend un échec, donc aucun fichier n'existe."""

    def __init__(self, facts=None, target="local"):
        self._facts = facts or faits()
        self.target = target
        self.dry_run = False
        self.plans = []
        self.secrets = []
        self.closed = False
        self.opened = False

    def facts(self, refresh=False):
        return self._facts

    def capture(self, argv, timeout=10, **kwargs):
        return 1, ""

    def sudo_ready(self):
        return True

    def read_file(self, path, sudo=False):
        return None

    def exists(self, path, sudo=False):
        return False

    def open(self):
        self.opened = True

    def close(self):
        self.closed = True

    def apply(self, plan, secrets=None, on_event=None):
        self.plans.append(plan)
        self.secrets.append(dict(secrets or {}))
        for step in plan.steps:
            on_event({"type": "start", "step": step.id, "display": "x"})
            on_event({"type": "end", "step": step.id, "rc": 0})
        return []


class Banc(unittest.TestCase):
    def todo(self, runner=None):
        todo = TODO.__new__(TODO)
        todo._deploy_local_runner = runner or RunnerFactice()
        todo._deploy_local_target = todo._deploy_local_runner.target
        # Jamais le ~/.ssh/config de la machine qui lance les tests : sans
        # hôte déclaré, le choix de la cible passe droit à la saisie.
        todo._ssh_config_entries = lambda path: []
        return todo

    @staticmethod
    @contextlib.contextmanager
    def reponses(prompts=(), confirms=(), secrets=(), records=()):
        """Réponses écrites d'avance ; la découverte rend `records`."""
        sortie = io.StringIO()
        click = deploy_local_menu.click
        with contextlib.ExitStack() as pile:
            pile.enter_context(
                mock.patch.object(click, "prompt", side_effect=list(prompts))
            )
            pile.enter_context(
                mock.patch.object(click, "confirm", side_effect=list(confirms))
            )
            pile.enter_context(
                mock.patch.object(
                    deploy_local_menu.getpass,
                    "getpass",
                    side_effect=list(secrets),
                )
            )
            pile.enter_context(
                mock.patch.object(
                    workspace_mod, "discover", return_value=list(records)
                )
            )
            pile.enter_context(
                mock.patch.object(
                    deploy_local_menu.subprocess,
                    "call",
                    side_effect=AssertionError("aucun sudo -v attendu"),
                )
            )
            pile.enter_context(contextlib.redirect_stdout(sortie))
            yield sortie


class TestService(Banc):
    def test_l_etat_ne_demande_aucune_confirmation(self):
        runner = RunnerFactice()
        todo = self.todo(runner)
        with self.reponses(prompts=["1"], records=[workspace_docker()]):
            todo._deploy_local_service("status")
        self.assertEqual(len(runner.plans), 1)
        step = runner.plans[0].steps[0]
        self.assertEqual(step.id, "service-status")
        self.assertIn("ps", step.argv)

    def test_un_refus_n_arrete_rien(self):
        runner = RunnerFactice()
        todo = self.todo(runner)
        with self.reponses(
            prompts=["1"], confirms=[False], records=[workspace_docker()]
        ):
            todo._deploy_local_service("stop")
        self.assertEqual(runner.plans, [])

    def test_zero_revient_sans_rien_lancer(self):
        runner = RunnerFactice()
        todo = self.todo(runner)
        with self.reponses(prompts=["0"], records=[workspace_docker()]):
            todo._deploy_local_service("start")
        self.assertEqual(runner.plans, [])


class TestPorts(Banc):
    def test_les_nouveaux_ports_vont_dans_env(self):
        runner = RunnerFactice()
        todo = self.todo(runner)
        with self.reponses(
            prompts=["1", "8169", "8172"],
            confirms=[True],
            records=[workspace_docker()],
        ):
            todo._deploy_local_ports()
        self.assertEqual(len(runner.plans), 1)
        etapes = {s.id: s for s in runner.plans[0].steps}
        self.assertIn("env-update", etapes)
        self.assertIn("compose-up", etapes)
        valeurs = etapes["env-update"].action_args["values"]
        self.assertEqual(valeurs["ERPLIBRE_HTTP_PORT"], "8169")
        self.assertEqual(valeurs["ERPLIBRE_LONGPOLLING_PORT"], "8172")

    def test_un_port_d_un_autre_workspace_est_refuse_sans_trace(self):
        runner = RunnerFactice()
        todo = self.todo(runner)
        autre = workspace_docker("erplibre_autre", 8169, 8172)
        with self.reponses(
            prompts=["1", "8169", "8172"],
            confirms=[True],
            records=[workspace_docker(), autre],
        ) as sortie:
            todo._deploy_local_ports()
        self.assertEqual(runner.plans, [])
        self.assertIn("erplibre_autre", sortie.getvalue())
        self.assertNotIn("Traceback", sortie.getvalue())


class TestCloudflare(Banc):
    def test_le_jeton_part_dans_le_fichier_jamais_a_l_ecran(self):
        runner = RunnerFactice()
        todo = self.todo(runner)
        with mock.patch.object(
            dns_record, "verify_token", return_value=True
        ) as verify:
            with self.reponses(
                prompts=["1", "/etc/letsencrypt/erplibre/cloudflare.ini"],
                confirms=[True],
                secrets=[JETON],
            ) as sortie:
                todo._deploy_local_cloudflare_key()
        self.assertNotIn(JETON, sortie.getvalue())
        plan = runner.plans[0]
        ecriture = next(s for s in plan.steps if s.id == "cf-ini-write")
        self.assertIsInstance(ecriture.write.content, Secret)
        self.assertIn(JETON, ecriture.write.content.reveal())
        self.assertEqual(ecriture.write.mode, 0o600)
        self.assertNotIn(JETON, "\n".join(plan.display_lines()))
        self.assertEqual(verify.call_args[0][0].reveal(), JETON)

    def test_hors_ligne_la_verification_avertit(self):
        runner = RunnerFactice()
        todo = self.todo(runner)
        panne = dns_record.CloudflareUnreachable(
            "Cloudflare API unreachable: {reason}", reason="hors ligne"
        )
        with mock.patch.object(dns_record, "verify_token", side_effect=panne):
            with self.reponses(
                prompts=["1", "/etc/letsencrypt/erplibre/cloudflare.ini"],
                confirms=[True],
                secrets=[JETON],
            ) as sortie:
                todo._deploy_local_cloudflare_key()
        self.assertIn("hors ligne", sortie.getvalue())
        self.assertEqual(len(runner.plans), 1)

    def test_la_variable_d_environnement_est_retiree(self):
        runner = RunnerFactice()
        todo = self.todo(runner)
        with mock.patch.dict(
            deploy_local_menu.os.environ, {"EL_TEST_CF_JETON": JETON}
        ):
            with mock.patch.object(
                dns_record, "verify_token", return_value=True
            ):
                with self.reponses(prompts=["3", "EL_TEST_CF_JETON"]):
                    todo._deploy_local_cloudflare_key()
            self.assertNotIn("EL_TEST_CF_JETON", deploy_local_menu.os.environ)
        self.assertEqual(runner.plans, [])
        self.assertEqual(todo._deploy_local_cf_token[1].reveal(), JETON)


class TestImageDocker(Banc):
    def test_hors_ligne_une_image_saisie_s_applique(self):
        runner = RunnerFactice()
        todo = self.todo(runner)
        panne = dockerhub.DockerHubError(
            "Docker Hub unreachable: {reason}", reason="hors ligne"
        )
        image = "docker.io/technolibre/erplibre:1.8.1_odoo_18.0_def5678"
        with mock.patch.object(
            dockerhub, "list_tags_safe", return_value=([], panne)
        ):
            with self.reponses(
                prompts=["1", image],
                confirms=[True],
                records=[workspace_docker()],
            ) as sortie:
                todo._deploy_local_image()
        self.assertIn("hors ligne", sortie.getvalue())
        etapes = {s.id: s for s in runner.plans[0].steps}
        self.assertEqual(
            etapes["env-update"].action_args["values"]["ERPLIBRE_IMAGE"],
            image,
        )
        self.assertIn("compose-pull", etapes)


class TestNouveauWorkspace(Banc):
    # Réponses : chemin, version, image (1 = défaut), méthode (1 = compose),
    # ports http et longpolling, puis dbfilter. Les confirmations : workers
    # (non), nginx (non), gestionnaire de bases (non), puis l'exécution du
    # plan.
    def test_un_nouveau_workspace_docker_se_deploie(self):
        runner = RunnerFactice()
        todo = self.todo(runner)
        with self.reponses(
            prompts=["~/erplibre_2", "18.0", "1", "1", "8069", "8072", ""],
            confirms=[False, False, False, True],
        ):
            todo._deploy_local_new_docker()
        self.assertEqual(len(runner.plans), 1)
        ids = [s.id for s in runner.plans[0].steps]
        for attendu in (
            "ws-mkdir",
            "env-write",
            "compose-write",
            "compose-up",
        ):
            self.assertIn(attendu, ids)
        self.assertEqual(
            runner.plans[0].config["workspace"], "/home/exemple/erplibre_2"
        )

    def test_un_projet_compose_deja_pris_arrete_avant_le_plan(self):
        """Le nom du projet compose vient du nom du répertoire : un autre
        workspace du même nom, ailleurs, partagerait ses volumes."""
        runner = RunnerFactice()
        todo = self.todo(runner)
        ailleurs = workspace_docker("erplibre_2")
        ailleurs.path = "/home/exemple/autre/erplibre_2"
        with self.reponses(
            prompts=["~/erplibre_2", "18.0", "1", "1", "8070", "8073", ""],
            confirms=[False, False, False, True],
            records=[ailleurs],
        ) as sortie:
            todo._deploy_local_new_docker()
        self.assertEqual(runner.plans, [])
        self.assertIn("/home/exemple/autre/erplibre_2", sortie.getvalue())

    def test_une_autre_version_d_odoo_ne_propose_pas_l_image_par_defaut(self):
        """L'image du checkout est celle d'Odoo 18 : pour Odoo 16, le
        choix 1 est une étiquette Docker Hub, saisie ici à la main."""
        runner = RunnerFactice()
        todo = self.todo(runner)
        image = "docker.io/technolibre/erplibre:1.8.0_odoo_16.0_abc1234"
        with mock.patch.object(
            dockerhub, "list_tags_safe", return_value=([], None)
        ):
            with self.reponses(
                prompts=[
                    "~/erplibre_2",
                    "16.0",
                    "1",
                    image,
                    "1",
                    "8069",
                    "8072",
                    "",
                ],
                confirms=[False, False, False, True],
            ) as sortie:
                todo._deploy_local_new_docker()
        self.assertNotIn("1.8.0_odoo_18.0", sortie.getvalue())
        self.assertEqual(runner.plans[0].config["image"], image)

    def test_le_gestionnaire_de_bases_en_compose_propose_odoo_conf(self):
        runner = RunnerFactice()
        todo = self.todo(runner)
        with self.reponses(
            prompts=["~/erplibre_2", "18.0", "1", "1", "8069", "8072", ""],
            confirms=[False, False, True, True, True],
            secrets=["mot-de-passe-invente", "mot-de-passe-invente"],
        ):
            todo._deploy_local_new_docker()
        config = runner.plans[0].config
        self.assertEqual(config["config_method"], "conf")
        self.assertTrue(config["list_db"])


class TestCible(Banc):
    def test_un_hote_ssh_devient_la_cible_de_la_session(self):
        ancien = RunnerFactice()
        todo = self.todo(ancien)
        distant = RunnerFactice(target="ssh:exemple@hote.example.test")
        params = {
            "SSH_HOST": "hote.example.test",
            "SSH_USER": "exemple",
            "SSH_PORT": "22",
            "SSH_KEY": "",
            "SSH_PATH": "~/erplibre_deploy_2",
        }
        todo._get_ssh_params = lambda: params
        with mock.patch.object(
            runner_mod.SshRunner, "from_params", return_value=distant
        ):
            with self.reponses(prompts=["2"]) as sortie:
                todo._deploy_local_choose_target()
        self.assertTrue(distant.opened)
        self.assertTrue(ancien.closed)
        self.assertIs(todo._deploy_local_runner, distant)
        self.assertIn("ssh:exemple@hote.example.test", sortie.getvalue())


class TestCibleDepuisSshConfig(Banc):
    """[3] Choisir la cible : la méthode « Depuis ~/.ssh/config » est le
    défaut dès que le fichier déclare un hôte."""

    ENTREES = [
        ("vm_demo", {"hostname": "192.0.2.10", "user": "exemple"}),
        ("autre", {}),
    ]

    def choisir(self, entrees, saisies, prompts=()):
        todo = self.todo(RunnerFactice())
        todo._ssh_config_entries = lambda path: list(entrees)
        manuel = {"SSH_HOST": "manuel.example.test", "SSH_PATH": "~/x"}
        todo._get_ssh_params = lambda: dict(manuel)
        distant = RunnerFactice(target="ssh:vm_demo")
        with (
            mock.patch.object(
                runner_mod.SshRunner, "from_params", return_value=distant
            ) as fabrique,
            mock.patch("builtins.input", side_effect=list(saisies)),
        ):
            with self.reponses(prompts=["2"] + list(prompts)) as sortie:
                todo._deploy_local_choose_target()
        params = fabrique.call_args[0][0] if fabrique.called else None
        return todo, params, sortie.getvalue()

    def test_alias_par_defaut(self):
        todo, params, texte = self.choisir(
            self.ENTREES, ["", "1"], prompts=["~/erplibre_demo"]
        )
        self.assertIn("~/.ssh/config", texte)
        self.assertIn("vm_demo (192.0.2.10) [exemple]", texte)
        self.assertEqual(
            params,
            {
                "SSH_HOST": "vm_demo",
                "SSH_USER": "",
                "SSH_PORT": "",
                "SSH_KEY": "",
                "SSH_PATH": "~/erplibre_demo",
                "SSH_FROM_CONFIG": "1",
            },
        )
        self.assertEqual(todo._deploy_local_ssh_params, params)

    def test_saisie_manuelle(self):
        _todo, params, _texte = self.choisir(self.ENTREES, ["1"])
        self.assertEqual(params["SSH_HOST"], "manuel.example.test")
        self.assertNotIn("SSH_FROM_CONFIG", params)

    def test_sans_hote_declare_la_question_n_est_pas_posee(self):
        _todo, params, _texte = self.choisir([], [])
        self.assertEqual(params["SSH_HOST"], "manuel.example.test")

    def test_choix_invalide_garde_la_cible(self):
        todo, params, _texte = self.choisir(self.ENTREES, ["9"])
        self.assertIsNone(params)
        self.assertEqual(todo._deploy_local_target, "local")


class TestVue(Banc):
    def test_detail_json_puis_action_sur_le_workspace(self):
        """Le tableau, le choix d'un workspace, son JSON, puis l'état : le
        plan appliqué est celui du workspace choisi."""
        runner = RunnerFactice()
        todo = self.todo(runner)
        todo.fill_help_info = lambda choices: "menu"
        record = workspace_docker()
        with mock.patch.object(workspace_mod, "inspect", return_value=record):
            with self.reponses(
                prompts=["1", "j", "4", "0", "0"], records=[record]
            ) as sortie:
                todo._deploy_local_view()
        texte = sortie.getvalue()
        self.assertIn("erplibre_demo", texte)
        self.assertIn('"compose_project": "erplibre_demo"', texte)
        self.assertEqual(len(runner.plans), 1)
        self.assertEqual(runner.plans[0].steps[0].id, "service-status")
        self.assertIn(record.path, runner.plans[0].steps[0].cwd)


class TestContexteDeLAssistant(Banc):
    """L'assistant appelle build_plan et resolve_secrets PENDANT l'écran
    Textual : aucun des deux ne doit lire le terminal."""

    def contexte(self):
        runner = RunnerFactice()
        todo = self.todo(runner)
        todo.config_file = mock.Mock()
        todo.config_file.get_config_value.return_value = None
        todo.kdbx_manager = mock.Mock(_kdbx=None)
        todo.kdbx_manager.get_kdbx.side_effect = AssertionError(
            "le coffre ne s'ouvre pas sous l'écran"
        )
        with mock.patch.object(
            dockerhub, "list_tags_safe", return_value=([], None)
        ):
            with self.reponses():
                ctx = todo._dl_form_ctx()
        return todo, ctx

    def config_dns_kdbx(self):
        from script.deploy_local.certificate import CloudflareCredential
        from script.deploy_local.plan import DeployConfig

        return DeployConfig(
            workspace="/home/exemple/erplibre_3",
            nginx=True,
            domains=["*.example.test", "example.test"],
            ssl_mode="certbot_dns",
            cert_email="exemple@example.test",
            cloudflare=CloudflareCredential(source="kdbx"),
        )

    def test_un_coffre_ferme_ne_s_ouvre_pas_sous_l_ecran(self):
        from script.deploy_local.common import ValidationError

        todo, ctx = self.contexte()
        with self.assertRaises(ValidationError):
            ctx["resolve_secrets"](self.config_dns_kdbx())

    def test_l_apercu_sans_jeton_verifie_le_ini(self):
        todo, ctx = self.contexte()
        with self.reponses():
            plan = ctx["build_plan"](self.config_dns_kdbx())
        ids = [s.id for s in plan.all_steps()]
        self.assertIn("cf-ini-check", ids)
        self.assertNotIn("cf-ini-write", ids)

    def test_un_jeton_donne_fait_ecrire_le_ini(self):
        todo, ctx = self.contexte()
        jeton = Secret(JETON, label="cloudflare")
        with self.reponses():
            plan = ctx["build_plan"](self.config_dns_kdbx(), token=jeton)
        ids = [s.id for s in plan.all_steps()]
        self.assertIn("cf-ini-write", ids)
        self.assertNotIn(JETON, "\n".join(plan.display_lines()))


class TestCoutureAvecLAssistant(Banc):
    """`_deploy_local_assistant` ↔ `run_deploy_local_form` : le contexte
    porte chaque clé que l'écran lit, et chaque retour de l'écran mène où
    il le dit. L'écran est remplacé par une fonction : rien de Textual."""

    CLES = {
        "target",
        "facts",
        "records",
        "tags",
        "tags_error",
        "default_image",
        "public_ipv4",
        "checkout_root",
        "kdbx_available",
        "record",
        "build_plan",
        "runner",
        "resolve_secrets",
        "security",
    }

    def lancer(self, retour):
        from script.deploy_local.plan import DeployConfig
        from script.todo import deploy_local_form, textual_setup

        runner = RunnerFactice()
        todo = self.todo(runner)
        todo.config_file = mock.Mock()
        todo.config_file.get_config_value.return_value = None
        vu = {}

        def ecran(ctx, run_app=True):
            vu["cles"] = set(ctx)
            cfg = DeployConfig(workspace="/home/exemple/erplibre_3")
            vu["plan"] = ctx["build_plan"](cfg)
            if retour == "done":
                ctx["results"] = []
            return (retour, cfg)

        with mock.patch.object(textual_setup, "ensure", return_value=True):
            with mock.patch.object(
                deploy_local_form, "run_deploy_local_form", ecran
            ):
                with mock.patch.object(
                    dockerhub, "list_tags_safe", return_value=([], None)
                ):
                    with self.reponses() as sortie:
                        todo._deploy_local_assistant()
        return runner, vu, sortie.getvalue()

    def test_le_contexte_porte_ce_que_l_ecran_lit(self):
        _runner, vu, _sortie = self.lancer("done")
        self.assertLessEqual(self.CLES, vu["cles"])
        self.assertTrue(vu["plan"].steps)

    def test_terminal_applique_le_plan_sans_redemander(self):
        runner, _vu, _sortie = self.lancer("terminal")
        self.assertEqual(len(runner.plans), 1)
        self.assertEqual(
            runner.plans[0].config["workspace"], "/home/exemple/erplibre_3"
        )

    def test_done_n_applique_rien_de_plus(self):
        runner, _vu, sortie = self.lancer("done")
        self.assertEqual(runner.plans, [])
        self.assertTrue(sortie.strip())


class TestBaseDeDonnees(Banc):
    def test_compose_et_liste_des_bases_propose_de_la_cacher(self):
        from script.todo import todo_i18n

        runner = RunnerFactice()
        todo = self.todo(runner)
        # Le texte cherché est anglais : la langue est fixée sans être
        # persistée (`_current_lang`, jamais set_lang).
        with mock.patch.object(todo_i18n, "_current_lang", "en"):
            with self.reponses(
                prompts=["1", "", "2"],
                confirms=[True, True],
                records=[workspace_docker()],
            ) as sortie:
                todo._deploy_local_dbfilter()
        self.assertIn("master password", sortie.getvalue())
        self.assertEqual(len(runner.plans), 1)
        self.assertFalse(runner.plans[0].config["list_db"])


class TestApresNginx(Banc):
    def test_nginx_ajoute_propose_proxy_mode_ecoute_locale_et_dbfilter(self):
        """Après le vhost : proxy_mode, ERPLIBRE_BIND=127.0.0.1 et, pour un
        joker, dbfilter ^%d$, par une reconfiguration confirmée."""
        runner = RunnerFactice()
        todo = self.todo(runner)
        record = workspace_docker()
        record.list_db = False
        with mock.patch.object(workspace_mod, "index_nginx", return_value=[]):
            with self.reponses(
                prompts=["1", "*.example.test"],
                confirms=[True, True, True, True, True],
                records=[record],
            ):
                todo._deploy_local_nginx()
        self.assertEqual(len(runner.plans), 2)
        valeurs = runner.plans[1].steps[0].action_args["values"]
        self.assertEqual(valeurs["ERPLIBRE_BIND"], "127.0.0.1")
        self.assertIn("--proxy-mode", valeurs["ERPLIBRE_ODOO_ARGS"])
        self.assertIn("--db-filter=^%d$", valeurs["ERPLIBRE_ODOO_ARGS"])


class TestRenouvellement(Banc):
    def test_un_certificat_auto_signe_ne_demande_pas_d_essai(self):
        runner = RunnerFactice()
        todo = self.todo(runner)
        record = workspace_docker()
        record.ssl_mode = "selfsigned"
        record.domains = ["example.test"]
        record.nginx = [{"path": "/etc/nginx/conf.d/x.conf", "tls": True}]
        with self.reponses(confirms=[True]):
            todo._deploy_local_renew(record)
        ids = [s.id for s in runner.plans[0].steps]
        self.assertIn("cert-selfsigned", ids)


# --------------------------------------------------------------------------- #
# Sécurité : pare-feu et fail2ban
# --------------------------------------------------------------------------- #
def securite(alerts=(), **fw):
    """Un HostSecurity lu « avec sudo » : ufw installé, inactif, SSH sur
    22, fail2ban en marche avec le journal ; `fw` remplace des champs du
    pare-feu."""
    valeurs = dict(
        privileged=True,
        ufw=True,
        ufw_version="0.36.2",
        ufw_enabled=False,
        ufw_active=False,
        ufw_default_incoming="deny",
        ufw_ipv6=True,
        sshd_ports=[22],
        systemd_run=True,
    )
    valeurs.update(fw)
    return workspace_mod.HostSecurity(
        firewall=firewall.FirewallFacts(**valeurs),
        fail2ban=fail2ban.Fail2banFacts(
            privileged=True,
            installed=True,
            version="1.0.2",
            running=True,
            journal=True,
            systemd_module=True,
        ),
        backend="ufw",
        active=False,
        alerts=list(alerts),
    )


def workspace_git_nginx():
    """Un workspace git derrière nginx, Odoo en boucle locale, proxy_mode
    éteint, lancé par une unité systemd."""
    return WorkspaceRecord(
        path="/home/exemple/erplibre_demo",
        name="erplibre_demo",
        mode="git",
        odoo_version="18.0",
        ports={"http": 8069, "longpolling": 8072, "xmlrpcs": None},
        bind="127.0.0.1",
        proxy_mode=False,
        run_mode="systemd",
        service={"unit": "erplibre_demo", "scope": "system"},
        nginx=[{"path": "/etc/nginx/conf.d/erp.example.test.conf"}],
        domains=["erp.example.test"],
    )


class BancSecurite(Banc):
    """Banc dont `host_security` rend `self.sec` et retient ses appels."""

    def setUp(self):
        self.sec = securite()
        patch = mock.patch.object(
            workspace_mod, "host_security", side_effect=self._lire
        )
        self.lu = patch.start()
        self.addCleanup(patch.stop)

    def _lire(self, runner, records, facts, privileged=False):
        return self.sec


class TestPareFeu(BancSecurite):
    def test_configurer_restreint_ssh_et_garde_le_docker_tel_quel(self):
        runner = RunnerFactice()
        todo = self.todo(runner)
        docker = workspace_docker()
        docker.nginx = [{"path": "/etc/nginx/conf.d/erp.example.test.conf"}]
        with self.reponses(
            prompts=["1", "22", "203.0.113.0/24"],
            # restreindre, fermer les ports Odoo, PAS de publication en
            # 127.0.0.1, appliquer
            confirms=[True, True, False, True],
            records=[docker],
        ) as sortie:
            todo._dl_firewall_configure()
        self.assertTrue(self.lu.call_args.kwargs["privileged"])
        self.assertEqual(len(runner.plans), 1)
        plan = runner.plans[0]
        self.assertEqual(plan.title, "Configure the firewall")
        cfg = plan.config["firewall"]
        self.assertEqual(cfg["ssh_allow"], ["203.0.113.0/24"])
        self.assertEqual(cfg["ssh_ports"], [])
        self.assertFalse(cfg["docker_bind_loopback"])
        texte = sortie.getvalue()
        self.assertIn(T("SSH port(s): {ports}").format(ports="22"), texte)
        rappel = T(
            "Only these addresses will reach SSH: keep the current one in"
            " the list."
        )
        self.assertIn(rappel, texte)

    def test_une_session_ssh_locale_demande_le_delai_de_la_garde(self):
        self.sec = securite(ssh_client="198.51.100.7")
        runner = RunnerFactice()
        todo = self.todo(runner)
        with self.reponses(
            prompts=["2", "22", "15"],
            confirms=[False, True, True],
        ):
            todo._dl_firewall_configure()
        plan = runner.plans[0]
        self.assertEqual(plan.config["firewall"]["backend"], "ufw")
        self.assertEqual(plan.config["firewall"]["guard_minutes"], 15)
        self.assertIn("fw-guard-confirm", [s.id for s in plan.all_steps()])
        # La confirmation de l'accès passe par le terminal, non par défaut.
        with mock.patch.object(
            deploy_local_menu.click, "confirm", return_value=True
        ) as question:
            self.assertTrue(runner.confirm(Message("Does it work?")))
        self.assertFalse(question.call_args.kwargs["default"])

    def test_une_garde_en_attente_refuse_avant_toute_question(self):
        self.sec = securite(rollback_armed=True)
        runner = RunnerFactice()
        todo = self.todo(runner)
        with self.reponses() as sortie:
            todo._dl_firewall_configure()
        self.assertEqual(runner.plans, [])
        self.assertIn("[4]", sortie.getvalue())

    def test_des_faits_sans_sudo_sont_refuses(self):
        self.sec = securite(privileged=None)
        runner = RunnerFactice()
        todo = self.todo(runner)
        with self.reponses() as sortie:
            todo._dl_firewall_configure()
        self.assertEqual(runner.plans, [])
        self.assertIn(
            T("Reading the firewall state needs sudo"), sortie.getvalue()
        )

    def test_annuler_sans_garde_le_dit(self):
        runner = RunnerFactice()
        todo = self.todo(runner)
        with self.reponses() as sortie:
            todo._dl_firewall_rollback()
        self.assertEqual(runner.plans, [])
        self.assertIn(T("No SSH guard is pending."), sortie.getvalue())

    def test_annuler_une_garde_en_attente(self):
        self.sec = securite(rollback_armed=True, guard_pending=True)
        runner = RunnerFactice()
        todo = self.todo(runner)
        with self.reponses(confirms=[True]):
            todo._dl_firewall_rollback()
        ids = [s.id for s in runner.plans[0].steps]
        self.assertEqual(ids[0], "fw-guard-fire")

    def test_le_sous_menu_revient_sur_zero(self):
        todo = self.todo()
        todo.fill_help_info = lambda choices: "menu"
        with self.reponses(prompts=["9", "0"]) as sortie:
            self.assertFalse(todo._deploy_local_firewall())
        self.assertIn(T("Command not found !"), sortie.getvalue())


class TestFail2ban(BancSecurite):
    def test_configurer_montre_la_source_et_corrige_proxy_mode(self):
        runner = RunnerFactice()
        todo = self.todo(runner)
        with self.reponses(
            prompts=["198.51.100.0/24"],
            # sshd, Odoo, nginx, PAS recidive, pas de CDN, réglages
            # inchangés, corrections acceptées, appliquer
            confirms=[True, True, True, False, False, False, True, True],
            records=[workspace_git_nginx()],
        ) as sortie:
            todo._dl_fail2ban_configure()
        texte = sortie.getvalue()
        self.assertIn("_SYSTEMD_UNIT=erplibre_demo.service", texte)
        self.assertIn("proxy_mode", texte)
        self.assertIn("%(known/ignoreip)s", texte)
        plan = runner.plans[0]
        self.assertEqual(plan.title, "Configure fail2ban")
        cfg = plan.config["fail2ban"]
        self.assertEqual(cfg["ignore_ips"], ["198.51.100.0/24"])
        self.assertFalse(cfg["recidive"])
        self.assertTrue(cfg["fix_proxy_mode"])

    def test_derriere_un_cdn_la_prison_odoo_est_sautee(self):
        runner = RunnerFactice()
        todo = self.todo(runner)
        with self.reponses(
            prompts=[""],
            # sshd, Odoo, nginx, recidive, CDN, réglages inchangés,
            # appliquer (aucune correction : la prison n'existe pas)
            confirms=[True, True, True, True, True, False, True],
            records=[workspace_git_nginx()],
        ) as sortie:
            todo._dl_fail2ban_configure()
        cdn = Message(
            "{path}: the sites go through a CDN proxy: Odoo sees its"
            " addresses, the Odoo jail is skipped",
            {"path": "/home/exemple/erplibre_demo"},
        )
        self.assertIn(cdn.render(T), sortie.getvalue())
        self.assertTrue(runner.plans[0].config["fail2ban"]["behind_cdn"])

    def test_debannir_une_adresse_de_toutes_les_prisons(self):
        runner = RunnerFactice()
        todo = self.todo(runner)
        with self.reponses(prompts=["192.0.2.10", ""], confirms=[True]):
            todo._dl_fail2ban_unban()
        etape = runner.plans[0].steps[0]
        self.assertEqual(etape.id, "f2b-unban")
        self.assertEqual(
            etape.argv, ["fail2ban-client", "unban", "192.0.2.10"]
        )

    def test_une_adresse_invalide_ne_lance_rien(self):
        runner = RunnerFactice()
        todo = self.todo(runner)
        with self.reponses(prompts=["pas-une-ip"]) as sortie:
            todo._dl_fail2ban_unban()
        self.assertEqual(runner.plans, [])
        self.assertIn("pas-une-ip", sortie.getvalue())


class TestVueSecurite(BancSecurite):
    ALERTE = Message(
        "Odoo port {port} of {path} listens on {address} although nginx is"
        " in front",
        {
            "port": 8069,
            "path": "/home/exemple/erplibre_demo",
            "address": "192.0.2.10",
        },
    )

    def test_la_vue_montre_l_etat_de_l_hote_et_ses_alertes(self):
        self.sec = securite(alerts=[self.ALERTE])
        todo = self.todo()
        with self.reponses(
            prompts=["0"], records=[workspace_git_nginx()]
        ) as sortie:
            todo._deploy_local_view()
        texte = sortie.getvalue()
        self.assertIn("🛡️", texte)
        etat = Message("Firewall: {backend}, inactive", {"backend": "ufw"})
        self.assertIn(etat.render(T), texte)
        self.assertIn("⚠️  " + self.ALERTE.render(T), texte)
        self.assertFalse(self.lu.call_args.kwargs["privileged"])

    def test_le_detail_montre_les_alertes_du_workspace(self):
        autre = Message(
            self.ALERTE.key,
            dict(self.ALERTE.params, path="/home/exemple/erplibre_autre"),
        )
        self.sec = securite(alerts=[self.ALERTE, autre])
        todo = self.todo()
        with self.reponses() as sortie:
            todo._dl_print_detail(workspace_git_nginx())
        texte = sortie.getvalue()
        self.assertIn(self.ALERTE.render(T), texte)
        self.assertNotIn("erplibre_autre", texte)


class TestDeploiementSecurise(BancSecurite):
    """L'assistant demande un pare-feu : `plan_deploy` reçoit l'état lu
    avec sudo, une seule fois pour tous les aperçus."""

    def contexte(self, runner):
        todo = self.todo(runner)
        todo.config_file = mock.Mock()
        todo.config_file.get_config_value.return_value = None
        with mock.patch.object(
            dockerhub, "list_tags_safe", return_value=([], None)
        ):
            with self.reponses():
                ctx = todo._dl_form_ctx()
        return ctx

    @staticmethod
    def config():
        from script.deploy_local.plan import DeployConfig

        return DeployConfig(
            workspace="/home/exemple/erplibre_3",
            firewall=firewall.FirewallConfig(),
        )

    def test_l_etat_lu_avec_sudo_sert_tous_les_apercus(self):
        ctx = self.contexte(RunnerFactice())
        self.assertIs(ctx["security"], self.sec)
        with self.reponses():
            premier = ctx["build_plan"](self.config())
            ctx["build_plan"](self.config())
        privilegies = [
            c for c in self.lu.call_args_list if c.kwargs.get("privileged")
        ]
        self.assertEqual(len(privilegies), 1)
        self.assertIn("fw-rules", [s.id for s in premier.all_steps()])

    def test_sous_l_ecran_un_sudo_a_mot_de_passe_n_est_pas_demande(self):
        runner = RunnerFactice()
        runner.sudo_ready = lambda: False
        ctx = self.contexte(runner)
        self.sec = securite(privileged=None)
        with self.reponses():
            apercu = ctx["build_plan"](self.config())
        self.assertFalse(
            any(c.kwargs.get("privileged") for c in self.lu.call_args_list)
        )
        # L'aperçu reste exécutable : le pare-feu part au terminal, qui
        # montre puis fait confirmer le plan complet.
        ids = [s.id for s in apercu.all_steps()]
        self.assertIn("security-deferred", ids)
        self.assertNotIn("fw-rules", ids)
        self.assertTrue(apercu.interactive())
        self.assertTrue(ctx["preview"]["deferred"])

    def test_le_terminal_confirme_le_plan_complet_apres_un_apercu_differe(
        self,
    ):
        runner = RunnerFactice()
        runner.sudo_ready = lambda: False
        ctx = self.contexte(runner)
        self.sec = securite(privileged=None)
        with self.reponses():
            ctx["build_plan"](self.config())
        self.sec = securite()
        todo = self.todo(runner)
        lances = []
        with mock.patch.object(todo, "_dl_form_ctx", return_value=ctx):
            with mock.patch(
                "script.todo.deploy_local_form.run_deploy_local_form",
                return_value=("terminal", self.config()),
            ):
                with mock.patch(
                    "script.todo.textual_setup.ensure", return_value=True
                ):
                    with mock.patch.object(
                        todo,
                        "_dl_run_plan",
                        side_effect=lambda *a, **k: lances.append(k),
                    ):
                        with (
                            mock.patch.object(
                                todo, "_dl_form_secrets", return_value={}
                            ),
                            mock.patch.object(type(todo), "_dl_sudo_ticket"),
                        ):
                            with self.reponses():
                                todo._deploy_local_assistant()
        self.assertEqual([{"confirm": True}], lances)


if __name__ == "__main__":
    unittest.main()
