#!/usr/bin/env python3
# © 2026 TechnoLibre (http://www.technolibre.ca)
# License AGPL-3.0 or later (http://www.gnu.org/licenses/agpl)
"""Le menu du déploiement automatique mène-t-il où il le dit, et ne
fait-il que ce que l'opérateur a confirmé ?

Deux familles d'épreuves :

- le câblage, lu dans l'arbre : l'entrée du menu Déploiement, les
  vingt-quatre entrées du sous-menu et celles des sous-menus Pare-feu et
  fail2ban ont chacune la branche qui appelle leur méthode, les numéros se
  suivent, et chaque méthode existe sur TODO ;
- quelques actions jouées de bout en bout, réponses écrites d'avance sur
  click.prompt, click.confirm et getpass, avec un exécuteur factice : rien
  ne tourne, ni sudo, ni réseau, ni conteneur. L'exécuteur ne fait que
  retenir les plans qu'on lui demande d'appliquer. L'état du pare-feu et
  de fail2ban vient de faits écrits d'avance (`host_security` remplacé),
  jamais de l'hôte qui lance les tests. Les sondes de l'assistant sont
  remplacées à la frontière du moteur (`probe.probe_host`,
  `probe.probe_local`, `probe.check_external`) : ni réseau, ni SSH, ni
  ~/.ssh/config, ni coffre KeePass, ni HOME réels.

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
from types import ModuleType, SimpleNamespace
from unittest import mock

RACINE = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(RACINE))

from script.deploy_local import (  # noqa: E402
    dns_record,
    dockerhub,
    fail2ban,
    firewall,
)
from script.deploy_local import probe as probe_mod  # noqa: E402
from script.deploy_local import runner as runner_mod  # noqa: E402
from script.deploy_local import workspace as workspace_mod  # noqa: E402
from script.deploy_local.common import (  # noqa: E402
    HostFacts,
    Message,
    ProbeError,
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
        "Deploy - Assistant (all-in-one, plan before running)": (
            "_deploy_local_assistant",
            None,
        ),
        "Deploy - View workspaces": ("_deploy_local_view", None),
        "Deploy - Change target (this machine or SSH host)": (
            "_deploy_local_choose_target",
            None,
        ),
        "Deploy - New workspace with Docker": (
            "_deploy_local_new_docker",
            None,
        ),
        "Deploy - New workspace with git clone": (
            "_deploy_local_new_git",
            None,
        ),
        "Deploy - Docker image (Docker Hub tag history)": (
            "_deploy_local_image",
            None,
        ),
        "Deploy - Ports": ("_deploy_local_ports", None),
        "Deploy - Workers and queue_job": (
            "_deploy_local_workers",
            None,
        ),
        "Deploy - Database filter and database manager": (
            "_deploy_local_dbfilter",
            None,
        ),
        "Deploy - Firewall": ("_deploy_local_firewall", None),
        "Deploy - fail2ban": ("_deploy_local_fail2ban", None),
        "Deploy - nginx vhost": ("_deploy_local_nginx", None),
        "Deploy - SSL certificate": ("_deploy_local_ssl", None),
        "Deploy - Cloudflare API key": (
            "_deploy_local_cloudflare_key",
            None,
        ),
        "Deploy - Cloudflare DNS record": ("_deploy_local_dns", None),
        "Deploy - Renew certificates": ("_deploy_local_renew", None),
        "Deploy - Start": ("_deploy_local_service", "start"),
        "Deploy - Stop": ("_deploy_local_service", "stop"),
        "Deploy - Restart": ("_deploy_local_service", "restart"),
        "Deploy - Status": ("_deploy_local_service", "status"),
        "Deploy - Logs": ("_deploy_local_service", "logs"),
        "Deploy - Install systemd service (git clone)": (
            "_deploy_local_systemd",
            None,
        ),
        "Deploy - Inspect host (probes)": (
            "_deploy_local_inspect",
            None,
        ),
        "Deploy - Check external access": (
            "_deploy_local_check_external",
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
            ("Deploy - Firewall", "_deploy_local_firewall"),
            ("Deploy - fail2ban", "_deploy_local_fail2ban"),
        ):
            rang = str(libelles.index(libelle) + 1)
            self.assertEqual(branches[rang][0], methode, libelle)

    def test_le_menu_d_un_workspace_verifie_l_acces_externe_en_15(self):
        libelles, branches = cablage(MENU_PY, "_deploy_local_workspace_menu")
        self.assertEqual(len(libelles), 15)
        self.assertEqual(libelles[14], "Deploy - Check external access")
        self.assertEqual(branches["15"][0], "_deploy_local_check_external")
        self.assertEqual(branches["12"][0], "_deploy_local_assistant")

    def test_les_verifications_viennent_en_dernier(self):
        """Les numéros 1 à 22 ne bougent pas : les sondes et l'accès
        externe prennent 23 et 24, dans la section « Checks »."""
        libelles, branches = cablage(MENU_PY, "prompt_execute_deploy_local")
        self.assertEqual(len(libelles), 24)
        self.assertEqual(branches["22"][0], "_deploy_local_systemd")
        self.assertEqual(branches["23"][0], "_deploy_local_inspect")
        self.assertEqual(branches["24"][0], "_deploy_local_check_external")
        source = MENU_PY.read_text(encoding="utf-8")
        self.assertLess(
            source.index('{"section": t("Service")}'),
            source.index('{"section": t("Checks")}'),
        )

    def test_la_configuration_precede_le_web(self):
        libelles, _branches = cablage(MENU_PY, "prompt_execute_deploy_local")
        rang = libelles.index
        self.assertEqual(
            rang("Deploy - Firewall"),
            rang("Deploy - Database filter and database manager") + 1,
        )
        self.assertEqual(
            rang("Deploy - fail2ban"),
            rang("Deploy - Firewall") + 1,
        )
        self.assertEqual(
            rang("Deploy - nginx vhost"),
            rang("Deploy - fail2ban") + 1,
        )

    def test_les_actions_de_service_suivent_leurs_numeros(self):
        """SERVICE_ACTIONS donne l'ordre des entrées de service : chaque
        action garde le numéro que son libellé occupe."""
        libelles, branches = cablage(MENU_PY, "prompt_execute_deploy_local")
        for action in deploy_local_menu.SERVICE_ACTIONS:
            libelle = "Deploy - " + action.capitalize()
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
            "Automatic deployment",
        )
        self.assertIn("_deploy_local_workspace_menu", TODO._MENU_LABELS)


class TestSousMenusSecurite(unittest.TestCase):
    ATTENDU = {
        "_deploy_local_firewall": {
            "Deploy - Firewall - Configure": "_dl_firewall_configure",
            "Deploy - Firewall - Status": "_dl_firewall_status",
            "Deploy - Firewall - Remove the ERPLibre rules": (
                "_dl_firewall_remove"
            ),
            "Deploy - Firewall - Roll back now": ("_dl_firewall_rollback"),
        },
        "_deploy_local_fail2ban": {
            "Deploy - fail2ban - Configure": "_dl_fail2ban_configure",
            "Deploy - fail2ban - Status and banned IPs": (
                "_dl_fail2ban_status"
            ),
            "Deploy - fail2ban - Unban an IP": "_dl_fail2ban_unban",
            "Deploy - fail2ban - Remove the ERPLibre jails": (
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
def click_abort():
    """L'abandon d'une invite click (Ctrl+C), comme réponse écrite
    d'avance à `click.prompt`."""
    return deploy_local_menu.click.exceptions.Abort()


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
        self.ouvertures = 0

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
        self.ouvertures += 1

    def close(self):
        self.closed = True

    def apply(self, plan, secrets=None, on_event=None):
        self.plans.append(plan)
        self.secrets.append(dict(secrets or {}))
        for step in plan.steps:
            on_event({"type": "start", "step": step.id, "display": "x"})
            on_event({"type": "end", "step": step.id, "rc": 0})
        return []


def rapport_factice(target="local", **valeurs):
    """Un ProbeReport écrit d'avance : architecture, adresse publique,
    branches du dépôt ; `valeurs` ajoute ou remplace des items OK."""
    rapport = probe_mod.ProbeReport(target=target)
    rapport.add("host", "host.arch", "amd64")
    rapport.add("dns", "dns.public_ipv4", "192.0.2.10")
    rapport.add("branch", "branch.list", ["18.0", "18.0_s390x", "dev/demo"])
    rapport.add(
        "branch", "branch.suggested", {"branch": None, "input": "18.0"}
    )
    for cle, valeur in valeurs.items():
        rapport.add(cle.split(".")[0], cle, valeur)
    return rapport


@contextlib.contextmanager
def sondes_factices(hote=None, local=None):
    """Les sondes remplacées à la frontière du moteur : `probe_host` rend
    un rapport écrit d'avance (ou `hote`, une fonction ou un side_effect),
    `probe_local` rend le rapport reçu. Rend les deux mocks."""
    if hote is None:

        def hote(runner, **kw):
            return rapport_factice(getattr(runner, "target", "local"))

    with (
        mock.patch.object(probe_mod, "probe_host", side_effect=hote) as h,
        mock.patch.object(
            probe_mod,
            "probe_local",
            side_effect=local or (lambda report, **kw: report),
        ) as lo,
    ):
        yield h, lo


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


class TestTicketSudoSansSudo(Banc):
    """Une cible locale sans le paquet sudo : `sudo -v` lève
    FileNotFoundError, et le menu continue sans ticket."""

    def test_sudo_absent_ne_fait_pas_planter_le_menu(self):
        runner = RunnerFactice()
        runner.sudo_ready = lambda: False
        todo = self.todo(runner)
        with mock.patch.object(
            deploy_local_menu.subprocess,
            "call",
            side_effect=FileNotFoundError("sudo"),
        ) as appel:
            todo._dl_sudo_ticket()
        appel.assert_called_once_with(["sudo", "-v"])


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


class RunnerOutils(RunnerFactice):
    """Un exécuteur dont la sonde des outils de compilation rend `sortie`
    (BUILD_PROBE_SCRIPT) ; toute autre lecture échoue."""

    def __init__(self, sortie="", **kw):
        super().__init__(**kw)
        self.sortie = sortie

    def capture(self, argv, timeout=10, **kwargs):
        if kwargs.get("stdin") == probe_mod.BUILD_PROBE_SCRIPT:
            return 0, self.sortie
        return 1, ""


class TestNouveauWorkspaceGit(Banc):
    """La question « make install_os » d'un nouveau workspace git : posée
    seulement avec l'installation, son défaut suit la sonde des outils."""

    QUESTION = "Install the system build dependencies (make install_os)?"

    def deployer(self, runner, install=True, install_os=None):
        """Joue l'entrée [5] ; rend {question: défaut proposé}. Chaque
        invite prend son défaut, sauf le workspace ; chaque confirmation
        répond non, sauf l'installation (`install`), la question
        install_os (`install_os`, None : son défaut) et l'exécution."""
        todo = self.todo(runner)
        vues = {}

        def demander(label, default=None, show_default=None, **kw):
            if label == T("Workspace directory"):
                return "~/erplibre_git"
            return default

        def confirmer(texte, default=False, **kw):
            vues[texte] = default
            if texte == T("Install Odoo after the clone (make install)?"):
                return install
            if texte == T(self.QUESTION):
                return default if install_os is None else install_os
            return texte == T("Run this plan?")

        with mock.patch.object(
            probe_mod, "list_branches", return_value=(["18.0"], None)
        ):
            with self.reponses():
                with (
                    mock.patch.object(
                        deploy_local_menu.click, "prompt", side_effect=demander
                    ),
                    mock.patch.object(
                        deploy_local_menu.click,
                        "confirm",
                        side_effect=confirmer,
                    ),
                ):
                    todo._deploy_local_new_git()
        return vues

    def test_outil_manquant_oui_par_defaut_et_etape_au_plan(self):
        runner = RunnerOutils("b_gcc=1\nb_make=1\nb_pyh=0\n")
        vues = self.deployer(runner)
        self.assertIs(True, vues[T(self.QUESTION)])
        self.assertEqual(1, len(runner.plans))
        ids = [s.id for s in runner.plans[0].steps]
        self.assertLess(ids.index("install-os"), ids.index("install"))
        self.assertTrue(runner.plans[0].config["install_os"])

    def test_tous_presents_non_par_defaut(self):
        runner = RunnerOutils("b_gcc=1\nb_make=1\nb_pyh=1\n")
        vues = self.deployer(runner)
        self.assertIs(False, vues[T(self.QUESTION)])
        ids = [s.id for s in runner.plans[0].steps]
        self.assertNotIn("install-os", ids)

    def test_cible_muette_oui_par_defaut(self):
        vues = self.deployer(RunnerOutils(""))
        self.assertIs(True, vues[T(self.QUESTION)])

    def test_sans_installation_aucune_question(self):
        runner = RunnerOutils("b_pyh=0\n")
        vues = self.deployer(runner, install=False)
        self.assertNotIn(T(self.QUESTION), vues)
        ids = [s.id for s in runner.plans[0].steps]
        self.assertNotIn("install-os", ids)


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
        todo._get_ssh_params = lambda **_kw: params
        with mock.patch.object(
            runner_mod.SshRunner, "from_params", return_value=distant
        ):
            with self.reponses(prompts=["2"]) as sortie:
                self.assertTrue(todo._deploy_local_choose_target())
        self.assertTrue(distant.opened)
        self.assertTrue(ancien.closed)
        self.assertIs(todo._deploy_local_runner, distant)
        self.assertEqual(
            todo._deploy_local_target, "ssh:exemple@hote.example.test"
        )
        self.assertIn(T("A remote host (SSH)"), sortie.getvalue())


class TestCibleDepuisSshConfig(Banc):
    """[3] Changer de cible : la méthode « Depuis ~/.ssh/config » est le
    défaut dès que le fichier déclare un hôte."""

    ENTREES = [
        ("vm_demo", {"hostname": "192.0.2.10", "user": "exemple"}),
        ("autre", {}),
    ]

    def choisir(self, entrees, saisies, prompts=()):
        todo = self.todo(RunnerFactice())
        todo._ssh_config_entries = lambda path: list(entrees)
        manuel = {"SSH_HOST": "manuel.example.test", "SSH_PATH": "~/x"}
        todo._get_ssh_params = lambda **_kw: dict(manuel)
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
        todo, params, texte = self.choisir(self.ENTREES, ["", "1"])
        self.assertIn("~/.ssh/config", texte)
        self.assertIn("vm_demo (192.0.2.10) [exemple]", texte)
        self.assertEqual(
            params,
            {
                "SSH_HOST": "vm_demo",
                "SSH_USER": "",
                "SSH_PORT": "",
                "SSH_KEY": "",
                "SSH_PATH": "",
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

    def test_choix_invalide_redemande_la_cible(self):
        """Un hôte non donné repose la question de la cible ; l'abandon
        qui suit garde la cible."""
        todo, params, texte = self.choisir(
            self.ENTREES, ["9"], prompts=[click_abort()]
        )
        self.assertIsNone(params)
        self.assertEqual(todo._deploy_local_target, "local")
        self.assertEqual(texte.count(T("Which machine to run on?")), 2)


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

    def test_un_jeton_tape_sert_sans_lire_le_ini(self):
        from script.deploy_local.common import Secret

        todo, ctx = self.contexte()
        cfg = self.config_dns_kdbx()
        cfg.cloudflare.source = "ini"
        cfg.dns_record = True
        cfg.cloudflare_token = Secret("jeton-invente-42", label="cloudflare")
        todo._dl_cloudflare_token = mock.Mock(
            side_effect=AssertionError("le .ini ne se lit pas")
        )
        secrets = ctx["resolve_secrets"](cfg)
        self.assertEqual("jeton-invente-42", secrets["cloudflare"].reveal())
        with self.reponses():
            plan = ctx["build_plan"](cfg)
        ids = [s.id for s in plan.all_steps()]
        self.assertIn("cf-ini-write", ids)
        self.assertNotIn("cf-ini-check", ids)
        self.assertFalse(
            any("jeton-invente-42" in line for line in plan.display_lines())
        )

    def test_le_ini_absent_dit_ce_qu_il_contient(self):
        from script.deploy_local.certificate import CloudflareCredential

        todo, _ctx = self.contexte()
        todo._dl_sudo_ticket = lambda: None
        with self.reponses(confirms=[False]) as sortie:
            todo._dl_offer_cloudflare_ini(CloudflareCredential())
        self.assertIn("dns_cloudflare_api_token = <", sortie.getvalue())
        self.assertIn("Zone > DNS", sortie.getvalue())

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
        "report",
        "branches",
        "suggested_branch",
        "kept_values",
        "kept_target",
        "can_retarget",
        "public_ipv6",
        "roots",
    }

    def lancer(self, retour, runner=None, montre=None, confirms=()):
        """`montre` : ce que l'écran a montré (ctx["shown"]) ; par défaut
        les lignes du plan qu'il vient de construire, comme le vrai."""
        from script.deploy_local.plan import DeployConfig
        from script.todo import deploy_local_form, textual_setup

        runner = runner or RunnerFactice()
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
            if retour == "terminal":
                ctx["shown"] = (
                    vu["plan"].display_lines() if montre is None else montre
                )
            return (retour, cfg)

        with mock.patch.object(textual_setup, "ensure", return_value=True):
            with mock.patch.object(
                deploy_local_form, "run_deploy_local_form", ecran
            ):
                with mock.patch.object(
                    dockerhub, "list_tags_safe", return_value=([], None)
                ):
                    with (
                        sondes_factices(),
                        self.reponses(confirms=confirms) as sortie,
                    ):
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

    def test_un_plan_different_de_l_apercu_se_reconfirme(self):
        runner, _vu, sortie = self.lancer(
            "terminal", montre=["[1] un autre plan"], confirms=[False]
        )
        self.assertEqual(runner.plans, [])
        self.assertIn(T("Cancelled."), sortie)

    def test_une_connexion_rouverte_reconfirme_le_plan(self):
        """L'aperçu construit sur une connexion morte a pu mal lire
        l'hôte : même identique, le plan se redemande."""
        runner = RunnerFactice()
        runner.alive = lambda: runner.ouvertures > 1
        runner_2, _vu, _sortie = self.lancer(
            "terminal", runner=runner, confirms=[True]
        )
        self.assertEqual(len(runner_2.plans), 1)

    def test_une_erreur_du_moteur_n_est_pas_un_succes(self):
        from script.todo import deploy_local_form

        def ecran(ctx, run_app=True):
            from script.deploy_local.plan import DeployConfig

            ctx["results"] = []
            ctx["error"] = "This step needs passwordless sudo on the host"
            return ("done", DeployConfig(workspace="/home/exemple/x"))

        todo = self.todo(RunnerFactice())
        todo.config_file = mock.Mock()
        todo.config_file.get_config_value.return_value = None
        todo._dl_after_deploy_check = mock.Mock(
            side_effect=AssertionError("aucune vérification")
        )
        from script.todo import textual_setup

        with (
            mock.patch.object(textual_setup, "ensure", return_value=True),
            mock.patch.object(
                deploy_local_form, "run_deploy_local_form", ecran
            ),
            mock.patch.object(
                dockerhub, "list_tags_safe", return_value=([], None)
            ),
            sondes_factices(),
            self.reponses() as sortie,
        ):
            todo._deploy_local_assistant()
        self.assertIn(T("Deployment failed"), sortie.getvalue())
        todo._dl_after_deploy_check.assert_not_called()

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
        with (
            sondes_factices(),
            mock.patch.object(todo, "_dl_form_ctx", return_value=ctx),
        ):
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


# --------------------------------------------------------------------------- #
# Assistant : cible, sondes, boucle de l'écran
# --------------------------------------------------------------------------- #
class BancAssistant(Banc):
    """L'assistant avec l'écran remplacé par une liste de retours.

    Chaque retour est un tuple, None, ou une fonction de ctx. Les
    contextes reçus restent dans `self.ctxs`. L'assistant ne demande la
    cible que sur « Changer de cible », par `_deploy_local_choose_target`,
    remplacé (`cibles` : ses retours successifs ; vide, tout appel lève).
    `_dl_context` lève : la boucle ne doit jamais redécouvrir.
    """

    def preparer(self, runner=None):
        todo = self.todo(runner)
        todo.config_file = mock.Mock()
        todo.config_file.get_config_value.return_value = None
        todo.kdbx_manager = mock.Mock(_kdbx=None)
        todo.kdbx_manager.get_kdbx.side_effect = AssertionError(
            "aucun coffre ouvert par une question"
        )
        todo._dl_context = mock.Mock(
            side_effect=AssertionError("aucune redécouverte")
        )
        return todo

    def lancer(
        self,
        retours,
        todo=None,
        record=None,
        cibles=(),
        hote=None,
        prompts=(),
        confirms=(),
    ):
        from script.todo import deploy_local_form, textual_setup

        todo = todo or self.preparer()
        self.ctxs = []
        retours = list(retours)
        if not isinstance(cibles, mock.Mock):
            suite = list(cibles)

            def demander():
                if not suite:
                    raise AssertionError("cible demandée sans raison")
                retour = suite.pop(0)
                return retour() if callable(retour) else retour

            cibles = mock.Mock(side_effect=demander)
        todo._deploy_local_choose_target = cibles

        def ecran(ctx, run_app=True):
            self.ctxs.append(ctx)
            retour = retours.pop(0)
            return retour(ctx) if callable(retour) else retour

        with contextlib.ExitStack() as pile:
            pile.enter_context(
                mock.patch.object(textual_setup, "ensure", return_value=True)
            )
            pile.enter_context(
                mock.patch.object(
                    deploy_local_form, "run_deploy_local_form", ecran
                )
            )
            self.hub = pile.enter_context(
                mock.patch.object(
                    dockerhub, "list_tags_safe", return_value=([], None)
                )
            )
            self.hote, self.local = pile.enter_context(sondes_factices(hote))
            sortie = pile.enter_context(
                self.reponses(prompts=prompts, confirms=confirms)
            )
            todo._deploy_local_assistant(record)
        self.sortie = sortie.getvalue()
        return todo


class TestAssistantCible(BancAssistant):
    def test_l_assistant_sonde_la_cible_de_la_session_sans_la_demander(self):
        """[1] reprend la cible prise à l'entrée du menu : aucune question
        de cible avant les sondes ni avant l'écran."""
        runner = RunnerFactice(target="ssh:exemple@hote-demo")
        todo = self.preparer(runner)
        self.lancer([None], todo=todo)
        todo._deploy_local_choose_target.assert_not_called()
        self.hote.assert_called_once()
        self.assertEqual(self.ctxs[0]["target"], "ssh:exemple@hote-demo")
        self.assertNotIn(T("Which machine to run on?"), self.sortie)

    def test_reconfigurer_un_workspace_ne_demande_pas_la_cible(self):
        record = workspace_docker()
        self.lancer([None], record=record, cibles=())
        self.assertFalse(self.ctxs[0]["can_retarget"])
        self.assertIs(self.ctxs[0]["record"], record)
        # Les sondes regardent le workspace reconfiguré, pas un neuf.
        self.assertEqual(self.hote.call_args.kwargs["workspace"], record.path)

    def test_garder_la_cible_ssh_est_le_defaut(self):
        todo = self.todo(RunnerFactice(target="ssh:exemple@hote-demo"))
        todo._deploy_local_target = "ssh:exemple@hote-demo"
        with self.reponses(prompts=["1"]) as sortie:
            self.assertEqual(
                todo._dl_ask_target(), deploy_local_menu.TARGET_OK
            )
        texte = sortie.getvalue()
        garder = T("Keep the current target: {target}").format(
            target="ssh:exemple@hote-demo"
        )
        self.assertIn("[1] " + garder, texte)
        self.assertEqual(todo._deploy_local_target, "ssh:exemple@hote-demo")
        # Garder la cible vérifie sa connexion dans le terminal.
        self.assertTrue(todo._deploy_local_runner.opened)

    def test_sans_cible_ssh_pas_d_option_garder(self):
        todo = self.todo()
        with self.reponses(prompts=["1"]) as sortie:
            self.assertEqual(
                todo._dl_ask_target(), deploy_local_menu.TARGET_OK
            )
        texte = sortie.getvalue()
        self.assertNotIn(
            T("Keep the current target: {target}").split("{", 1)[0], texte
        )
        self.assertIn("[1] " + T("This machine"), texte)
        self.assertIn("[2] " + T("A remote host (SSH)"), texte)
        self.assertNotIn("[3]", texte)

    def test_cette_machine_remplace_une_cible_ssh(self):
        distant = RunnerFactice(target="ssh:exemple@hote-demo")
        todo = self.todo(distant)
        todo._deploy_local_target = distant.target
        todo._deploy_local_roots = ["/srv/exemple"]
        with self.reponses(prompts=["2"]) as sortie:
            self.assertEqual(
                todo._dl_ask_target(), deploy_local_menu.TARGET_OK
            )
        self.assertTrue(distant.closed)
        self.assertEqual(todo._deploy_local_target, "local")
        self.assertEqual(todo._deploy_local_roots, [])
        self.assertIn(
            T("Search roots reset for {target}").format(
                target=T("this machine")
            ),
            sortie.getvalue(),
        )


class TestAssistantBoucle(BancAssistant):
    def test_la_connexion_s_ouvre_a_chaque_tour_et_avant_le_terminal(self):
        from script.deploy_local.plan import DeployConfig

        runner = RunnerFactice()
        todo = self.preparer(runner)
        cfg = DeployConfig(workspace="/home/exemple/erplibre_3")
        # L'écran factice ne dit pas ce qu'il a montré : le plan se
        # reconfirme.
        self.lancer(
            [("reprobe", {"domains": "erp.example.test"}), ("terminal", cfg)],
            todo=todo,
            confirms=[True],
        )
        # Deux tours de sondes, puis le chemin du terminal.
        self.assertEqual(runner.ouvertures, 3)
        self.assertEqual(len(runner.plans), 1)

    def test_relancer_les_sondes_garde_les_reponses_et_la_cible(self):
        gardees = {"workspace": "~/erplibre_demo", "domains": "example.test"}
        self.lancer([("reprobe", gardees), None])
        self.assertEqual(len(self.ctxs), 2)
        self.assertIsNone(self.ctxs[0]["kept_values"])
        self.assertEqual(self.ctxs[1]["kept_values"], gardees)
        self.assertEqual(self.ctxs[1]["kept_target"], "local")
        self.assertEqual(self.hote.call_count, 2)
        # Les sondes du second tour regardent les réponses gardées.
        self.assertEqual(
            self.hote.call_args.kwargs["workspace"], "~/erplibre_demo"
        )
        self.assertEqual(
            self.local.call_args.kwargs["domains"], ["example.test"]
        )

    def test_changer_de_cible_redemande_la_cible_et_vide_les_racines(self):
        todo = self.preparer()
        todo._deploy_local_roots = ["/srv/exemple"]
        distant = RunnerFactice(target="ssh:exemple@hote-demo")
        params = {"SSH_HOST": "hote-demo", "SSH_FROM_CONFIG": "1"}

        def changer():
            todo._dl_set_target(params)
            return True

        gardees = {"domains": "example.test", "q_cpu": "8"}
        with mock.patch.object(
            runner_mod.SshRunner, "from_params", return_value=distant
        ):
            self.lancer(
                [("retarget", gardees), None],
                todo=todo,
                cibles=[changer],
            )
        self.assertEqual(todo._deploy_local_choose_target.call_count, 1)
        self.assertEqual(todo._deploy_local_roots, [])
        self.assertEqual(self.ctxs[1]["kept_values"], gardees)
        self.assertEqual(self.ctxs[1]["kept_target"], "local")
        self.assertEqual(self.ctxs[1]["target"], "ssh:exemple@hote-demo")
        self.assertTrue(distant.opened)

    def test_une_sonde_en_echec_propose_reessayer_et_garde_les_reponses(self):
        gardees = {"domains": "example.test"}
        appels = []

        def hote(runner, **kw):
            appels.append(kw)
            if len(appels) == 2:
                raise ProbeError(
                    "Cannot read the host facts on {target}: {output}",
                    target="local",
                    output="hors service",
                )
            return rapport_factice()

        self.lancer([("reprobe", gardees), None], hote=hote, prompts=["1"])
        self.assertIn(T("The probes failed"), self.sortie)
        for option in ("Retry", "Change target", "Cancel"):
            self.assertIn(T(option), self.sortie)
        self.assertIn("hors service", self.sortie)
        self.assertEqual(len(appels), 3)
        self.assertEqual(self.ctxs[1]["kept_values"], gardees)

    def test_annuler_apres_un_echec_n_ouvre_plus_l_ecran(self):
        def hote(runner, **kw):
            raise KeyboardInterrupt

        self.lancer([], hote=hote, prompts=["3"])
        self.assertEqual(self.ctxs, [])

    def test_changer_de_cible_apres_un_echec_pose_la_question(self):
        """« Changer de cible » après des sondes en échec passe par la
        question de l'entrée du menu, puis les sondes reprennent."""
        appels = []

        def hote(runner, **kw):
            appels.append(kw)
            if len(appels) == 1:
                raise ProbeError(
                    "Cannot read the host facts on {target}: {output}",
                    target="local",
                    output="hors service",
                )
            return rapport_factice()

        todo = self.lancer([None], hote=hote, prompts=["2"], cibles=[True])
        self.assertEqual(todo._deploy_local_choose_target.call_count, 1)
        self.assertEqual(len(appels), 2)
        self.assertEqual(len(self.ctxs), 1)

    def test_le_jeton_quitte_l_environnement_avant_les_faits(self):
        """Les faits d'une cible locale lancent un `sh` qui hériterait de
        l'environnement : la variable du jeton en est retirée avant."""
        from script.deploy_local.certificate import CloudflareCredential

        runner = RunnerFactice()
        vu = []
        lire = runner.facts

        def facts(refresh=False):
            vu.append("EL_TEST_CF_JETON" in deploy_local_menu.os.environ)
            return lire(refresh)

        runner.facts = facts
        todo = self.preparer(runner)
        todo._deploy_local_cf = CloudflareCredential(
            source="env", env_var="EL_TEST_CF_JETON"
        )
        with mock.patch.dict(
            deploy_local_menu.os.environ, {"EL_TEST_CF_JETON": JETON}
        ):
            self.lancer([None], todo=todo)
        self.assertTrue(vu)
        self.assertNotIn(True, vu)
        self.assertEqual(self.local.call_args.kwargs["token"].reveal(), JETON)
        self.assertNotIn(JETON, self.sortie)

    def test_le_formulaire_part_de_la_source_des_sondes(self):
        from script.deploy_local.certificate import CloudflareCredential

        todo = self.preparer()
        todo._deploy_local_cf = CloudflareCredential(
            source="ini", ini_path="/etc/exemple/cf-demo.ini"
        )
        self.lancer([None], todo=todo)
        cf = self.ctxs[0]["cloudflare"]
        self.assertEqual("ini", cf["cf_source"])
        self.assertEqual("/etc/exemple/cf-demo.ini", cf["cf_ini"])

    def test_docker_hub_se_lit_une_fois_pour_deux_tours(self):
        self.lancer([("reprobe", {}), None])
        self.assertEqual(self.hub.call_count, 1)

    def test_le_contexte_vient_du_rapport(self):
        def hote(runner, **kw):
            return rapport_factice(
                **{
                    "dns.public_ipv6": "2001:db8::7",
                    "branch.suggested": {
                        "branch": "18.0_s390x",
                        "input": "18.0",
                    },
                }
            )

        self.lancer([None], hote=hote)
        ctx = self.ctxs[0]
        self.assertEqual(ctx["public_ipv4"], "192.0.2.10")
        self.assertEqual(ctx["public_ipv6"], "2001:db8::7")
        self.assertEqual(ctx["branches"], ["18.0", "18.0_s390x", "dev/demo"])
        self.assertEqual(ctx["suggested_branch"], "18.0_s390x")
        self.assertTrue(ctx["can_retarget"])
        self.assertEqual(ctx["roots"], list(workspace_mod.DEFAULT_ROOT_GLOBS))
        self.assertIsInstance(ctx["report"], probe_mod.ProbeReport)
        # Les sondes ont reçu l'état de sécurité déjà lu : jamais relu.
        self.assertIn("security", self.hote.call_args.kwargs)

    def test_apres_un_deploiement_web_la_verification_est_proposee(self):
        from script.deploy_local.plan import DeployConfig

        cfg = DeployConfig(
            workspace="/home/exemple/erplibre_3",
            nginx=True,
            domains=["erp.example.test"],
        )
        todo = self.preparer()
        verifie = []
        todo._dl_check_external = lambda domains, ports, report: (
            verifie.append((domains, ports, report)) or rapport_factice()
        )

        def fini(ctx):
            ctx["results"] = []
            return ("done", cfg)

        self.lancer([fini], todo=todo, confirms=[True])
        self.assertEqual(len(verifie), 1)
        self.assertEqual(verifie[0][0], ["erp.example.test"])
        self.assertIsInstance(verifie[0][2], probe_mod.ProbeReport)

    def test_sans_nginx_aucune_verification_n_est_proposee(self):
        from script.deploy_local.plan import DeployConfig

        cfg = DeployConfig(
            workspace="/home/exemple/erplibre_3", domains=["example.test"]
        )
        todo = self.preparer()
        todo._dl_check_external = mock.Mock(
            side_effect=AssertionError("aucune vérification")
        )

        def fini(ctx):
            ctx["results"] = []
            return ("done", cfg)

        # Aucune confirmation n'est écrite d'avance : une question lèverait.
        self.lancer([fini], todo=todo)
        todo._dl_check_external.assert_not_called()


# --------------------------------------------------------------------------- #
# Jeton des sondes, coffre KeePass
# --------------------------------------------------------------------------- #
class FauxCoffre:
    def __init__(self, path, password=None):
        self.path = path
        self.password = password

    def find_entries_by_title(self, title, first=False):
        if title == "cloudflare_api_token":
            return SimpleNamespace(password=JETON)
        return None


class FauxCredentialsError(Exception):
    pass


def faux_pykeepass(ouvrir=FauxCoffre):
    """Les modules pykeepass et pykeepass.exceptions, factices."""
    racine = ModuleType("pykeepass")
    racine.PyKeePass = ouvrir
    exceptions = ModuleType("pykeepass.exceptions")
    exceptions.CredentialsError = FauxCredentialsError
    return {"pykeepass": racine, "pykeepass.exceptions": exceptions}


class TestJetonDesSondes(Banc):
    def test_un_coffre_abime_ne_leve_pas(self):
        class SommeFausse(Exception):
            pass

        def ouvrir(path, password=None):
            raise SommeFausse("en-tête illisible")

        todo = self.todo_sans_question(
            {("kdbx", "path"): "/tmp/x.kdbx", ("kdbx", "password"): "pw"}
        )
        with mock.patch.dict(sys.modules, faux_pykeepass(ouvrir)):
            self.assertIsNone(todo._dl_kdbx_quiet())
            self.assertEqual(
                probe_mod.LOCKED, todo._dl_kdbx_probe_lookup("entree")
            )

    def todo_sans_question(self, config=None, runner=None):
        todo = self.todo(runner)
        valeurs = dict(config or {})
        todo.config_file = mock.Mock()
        todo.config_file.get_config_value.side_effect = lambda cles: (
            valeurs.get(tuple(cles))
        )
        todo.kdbx_manager = mock.Mock(_kdbx=None)
        todo.kdbx_manager.get_kdbx.side_effect = AssertionError(
            "get_kdbx ouvrirait une question"
        )
        return todo

    def test_la_source_ini_ne_lit_rien(self):
        runner = RunnerFactice()
        runner.read_file = mock.Mock(side_effect=AssertionError("sudo"))
        todo = self.todo_sans_question(runner=runner)
        with self.reponses():
            jeton, source = todo._dl_probe_token(
                {"cf_source": "ini", "cf_ini": "/etc/exemple/cloudflare.ini"}
            )
        self.assertIsNone(jeton)
        self.assertEqual(source, "ini:/etc/exemple/cloudflare.ini")

    def test_la_variable_retiree_sert_encore_apres_un_autre_ini(self):
        from script.deploy_local.certificate import CloudflareCredential

        todo = self.todo_sans_question()
        with mock.patch.dict(
            deploy_local_menu.os.environ, {"EL_TEST_CF_JETON": JETON}
        ):
            with self.reponses():
                jeton, source = todo._dl_probe_token(
                    {"cf_source": "env", "cf_env": "EL_TEST_CF_JETON"}
                )
            self.assertNotIn("EL_TEST_CF_JETON", deploy_local_menu.os.environ)
        self.assertEqual(source, "env:EL_TEST_CF_JETON")
        self.assertEqual(jeton.reveal(), JETON)
        autre = CloudflareCredential(
            source="env",
            env_var="EL_TEST_CF_JETON",
            ini_path="/etc/exemple/autre.ini",
        )
        with self.reponses():
            self.assertIs(todo._dl_cloudflare_token(autre, False), jeton)

    def test_le_coffre_s_ouvre_avec_chemin_et_mot_de_passe(self):
        todo = self.todo_sans_question(
            {
                ("kdbx", "path"): "~/exemple.kdbx",
                ("kdbx", "password"): "mot-de-passe-invente",
            }
        )
        with (
            mock.patch.dict(sys.modules, faux_pykeepass()),
            mock.patch.dict(
                deploy_local_menu.os.environ, {"HOME": "/home/exemple"}
            ),
        ):
            coffre = todo._dl_kdbx_quiet()
            jeton, source = todo._dl_probe_token({"cf_source": "kdbx"})
        self.assertIsInstance(coffre, FauxCoffre)
        self.assertEqual(coffre.path, "/home/exemple/exemple.kdbx")
        self.assertEqual(coffre.password, "mot-de-passe-invente")
        self.assertIs(todo.kdbx_manager._kdbx, coffre)
        self.assertEqual(source, "kdbx:cloudflare_api_token")
        self.assertEqual(jeton.reveal(), JETON)
        todo.kdbx_manager.get_kdbx.assert_not_called()

    def test_un_mot_de_passe_refuse_rend_un_coffre_ferme(self):
        def refuse(path, password=None):
            raise FauxCredentialsError()

        todo = self.todo_sans_question(
            {
                ("kdbx", "path"): "/home/exemple/exemple.kdbx",
                ("kdbx", "password"): "faux",
            }
        )
        with mock.patch.dict(sys.modules, faux_pykeepass(refuse)):
            self.assertIsNone(todo._dl_kdbx_quiet())
            self.assertIs(
                todo._dl_kdbx_probe_lookup("cloudflare_api_token"),
                probe_mod.LOCKED,
            )

    def test_sans_mot_de_passe_configure_le_coffre_reste_ferme(self):
        todo = self.todo_sans_question(
            {("kdbx", "path"): "/home/exemple/exemple.kdbx"}
        )
        with mock.patch.dict(
            sys.modules, faux_pykeepass(mock.Mock(side_effect=AssertionError))
        ):
            self.assertIsNone(todo._dl_kdbx_quiet())

    def test_sous_l_ecran_un_ini_qui_demande_le_terminal_leve_sans_rien_lancer(
        self,
    ):
        from script.deploy_local.certificate import CloudflareCredential

        runner = RunnerFactice()
        runner.sudo_needs_terminal = lambda: True
        runner.read_file = mock.Mock(side_effect=AssertionError("sudo -t"))
        runner.capture = mock.Mock(side_effect=AssertionError("sudo"))
        todo = self.todo_sans_question(runner=runner)
        with self.reponses():
            with self.assertRaises(ValidationError):
                todo._dl_cloudflare_token(
                    CloudflareCredential(source="ini"), interactive=False
                )
        runner.read_file.assert_not_called()


# --------------------------------------------------------------------------- #
# Sondes affichées, accès externe
# --------------------------------------------------------------------------- #
class TestEnTeteDuPlan(Banc):
    """L'en-tête d'un plan nomme la cible comme l'en-tête du menu."""

    def afficher(self, runner):
        todo = self.todo(runner)
        plan = SimpleNamespace(
            title="Install the systemd service",
            display_lines=lambda tr: [],
            warnings=[],
        )
        with self.reponses() as sortie:
            todo._dl_show_plan(plan)
        return sortie.getvalue()

    def test_cette_machine(self):
        texte = self.afficher(RunnerFactice())
        self.assertIn(
            f"📋 {T('Install the systemd service')} — {T('this machine')}",
            texte,
        )
        self.assertNotIn("— local", texte)

    def test_hote_ssh(self):
        texte = self.afficher(RunnerFactice(target="ssh:exemple@hote-demo"))
        self.assertIn("— ssh:exemple@hote-demo", texte)


class TestInspecter(Banc):
    def test_les_sondes_s_affichent_traduites(self):
        runner = RunnerFactice()
        todo = self.todo(runner)
        todo.config_file = mock.Mock()
        todo.config_file.get_config_value.return_value = None
        todo.kdbx_manager = mock.Mock(_kdbx=None)

        def hote(runner, **kw):
            kw["progress"](Message("Probing the host…"))
            rapport = rapport_factice()
            rapport.add(
                "security",
                "security.firewall",
                None,
                probe_mod.WARN,
                Message("No active firewall on the host"),
            )
            return rapport

        with sondes_factices(hote), self.reponses() as sortie:
            todo._deploy_local_inspect()
        texte = sortie.getvalue()
        self.assertIn(
            T("Probing {target}…").format(target=T("this machine")), texte
        )
        self.assertNotIn(T("Probing {target}…").format(target="local"), texte)
        self.assertIn("⏳ " + T("Probing the host…"), texte)
        self.assertIn("🔬 " + T("Host"), texte)
        self.assertIn("🔬 " + T("Security"), texte)
        self.assertIn(T("No active firewall on the host"), texte)
        self.assertIn(
            T("Probes done: {blocks} blocking, {warnings} warning(s)").format(
                blocks=0, warnings=1
            ),
            texte,
        )
        self.assertEqual(runner.plans, [])

    def test_les_domaines_des_workspaces_vont_aux_sondes(self):
        todo = self.todo()
        record = workspace_git_nginx()
        with sondes_factices() as (_hote, local):
            with self.reponses(records=[record]):
                todo._deploy_local_inspect()
        self.assertEqual(local.call_args.kwargs["domains"], record.domains)
        # Source par défaut, un .ini : aucune sonde ne le lit.
        self.assertTrue(
            local.call_args.kwargs["token_source"].startswith("ini:")
        )
        self.assertIsNone(local.call_args.kwargs["token"])


class TestAccesExterne(Banc):
    def test_un_workspace_local_se_verifie_par_son_adresse_publique(self):
        todo = self.todo()
        record = workspace_git_nginx()
        rapport = probe_mod.ProbeReport(target="external")
        rapport.add(
            "external",
            "external.odoo.8069",
            "open",
            probe_mod.BLOCK,
            Message(
                "Odoo port {port} answers from outside on {address}",
                {"port": 8069, "address": "192.0.2.10"},
            ),
        )
        with (
            mock.patch.object(
                dns_record, "public_ip", return_value="192.0.2.10"
            ),
            mock.patch.object(
                probe_mod, "check_external", return_value=rapport
            ) as verifier,
        ):
            with self.reponses() as sortie:
                todo._deploy_local_check_external(record)
        kw = verifier.call_args.kwargs
        self.assertEqual(verifier.call_args.args[0], "192.0.2.10")
        self.assertEqual(kw["domains"], ["erp.example.test"])
        self.assertEqual(kw["odoo_ports"], [8069, 8072])
        self.assertTrue(kw["from_target"])
        texte = sortie.getvalue()
        self.assertIn("🔬 " + T("External access"), texte)
        self.assertIn(rapport.items[0].message.render(T), texte)

    def test_une_cible_ssh_se_verifie_par_son_point_d_entree(self):
        class SshFactice(RunnerFactice, runner_mod.SshRunner):
            pass

        distant = SshFactice(target="ssh:hote-demo")
        distant.host, distant.port, distant.user = "hote-demo", None, None
        todo = self.todo(distant)
        point = probe_mod.SshEndpoint("198.51.100.7", 2222)
        with (
            mock.patch.object(
                probe_mod, "ssh_endpoint", return_value=point
            ) as ssh_g,
            mock.patch.object(
                probe_mod,
                "external_address",
                return_value=("198.51.100.7", []),
            ),
            mock.patch.object(dns_record, "public_ip", return_value=None),
            mock.patch.object(
                probe_mod,
                "check_external",
                return_value=probe_mod.ProbeReport(target="external"),
            ) as verifier,
        ):
            with self.reponses():
                todo._dl_check_external(
                    ["erp.example.test"], [8069], rapport_factice()
                )
        self.assertEqual(ssh_g.call_args.args, ("hote-demo", None, None))
        kw = verifier.call_args.kwargs
        self.assertEqual(kw["ssh_port"], 2222)
        self.assertFalse(kw["from_target"])

    def test_un_domaine_mandate_se_verifie_aussi_par_cloudflare(self):
        todo = self.todo()
        rapport = rapport_factice(
            **{
                "dns.record.erp.example.test": {
                    "A": ["192.0.2.10"],
                    "AAAA": [],
                    "proxied": True,
                }
            }
        )
        with mock.patch.object(
            probe_mod,
            "check_external",
            return_value=probe_mod.ProbeReport(target="external"),
        ) as verifier:
            with self.reponses():
                todo._dl_check_external(
                    ["erp.example.test", "example.test"], [], rapport
                )
        self.assertEqual(
            verifier.call_args.kwargs["proxied"], ["erp.example.test"]
        )

    def test_sans_nginx_les_ports_odoo_ne_s_attendent_pas_fermes(self):
        todo = self.todo()
        record = workspace_docker()
        record.domains = ["erp.example.test"]
        with (
            mock.patch.object(
                dns_record, "public_ip", return_value="192.0.2.10"
            ),
            mock.patch.object(
                probe_mod,
                "check_external",
                return_value=probe_mod.ProbeReport(target="external"),
            ) as verifier,
        ):
            with self.reponses():
                todo._deploy_local_check_external(record)
        self.assertEqual([], verifier.call_args.kwargs["odoo_ports"])

    def test_en_local_ssh_ne_se_verifie_que_s_il_ecoute_sur_22(self):
        runner = RunnerFactice(
            facts=faits(listening=[80, 8069], commands={"ss": True})
        )
        todo = self.todo(runner)
        with (
            mock.patch.object(
                dns_record, "public_ip", return_value="192.0.2.10"
            ),
            mock.patch.object(
                probe_mod,
                "check_external",
                return_value=probe_mod.ProbeReport(target="external"),
            ) as verifier,
        ):
            with self.reponses():
                todo._dl_check_external(["erp.example.test"], [8069])
        self.assertIsNone(verifier.call_args.kwargs["ssh_port"])

    def test_sans_domaine_ni_saisie_rien_ne_se_verifie(self):
        todo = self.todo()
        record = workspace_docker()
        with mock.patch.object(
            probe_mod,
            "check_external",
            side_effect=AssertionError("rien à vérifier"),
        ):
            with self.reponses(prompts=[""]):
                todo._deploy_local_check_external(record)


# --------------------------------------------------------------------------- #
# Racines, cible, oubli des workspaces que la recherche ne voit pas
# --------------------------------------------------------------------------- #
class TestRacines(Banc):
    def test_les_deux_motifs_par_defaut_puis_les_ajouts(self):
        todo = self.todo()
        self.assertIsNone(todo._dl_roots())
        todo._deploy_local_roots = ["/srv/exemple"]
        self.assertEqual(
            todo._dl_roots(),
            ["~/erplibre*", "~/git/erplibre*", "/srv/exemple"],
        )

    def test_une_racine_ajoutee_garde_les_defauts_implicites(self):
        """Les racines ajoutées passent à part : un clone sans marqueur
        sous ~/git/erplibre* reste non géré."""
        todo = self.todo()
        todo._deploy_local_roots = ["/srv/exemple"]
        with self.reponses():
            with mock.patch.object(
                workspace_mod, "discover", return_value=[]
            ) as decouvrir:
                todo._dl_records(live=False)
        kw = decouvrir.call_args.kwargs
        self.assertIsNone(kw.get("roots"))
        self.assertEqual(["/srv/exemple"], kw["extra_roots"])

    def test_le_checkout_de_todo_est_exclu_en_local(self):
        todo = self.todo()
        with self.reponses() as sortie:
            with mock.patch.object(
                workspace_mod, "discover", return_value=[]
            ) as decouvrir:
                todo._dl_records(live=False)
        exclus = decouvrir.call_args.kwargs["exclude"]
        self.assertEqual(len(exclus), 1)
        self.assertTrue(exclus[0].startswith("/"))
        self.assertIn("~/git/erplibre*", sortie.getvalue())

    def test_un_workspace_non_gere_se_liste_sans_se_choisir(self):
        todo = self.todo()
        gere = workspace_docker()
        libre = workspace_docker("erplibre_libre")
        libre.path = "/home/exemple/git/erplibre_libre"
        libre.managed = False
        with self.reponses(
            prompts=["2", "0"], records=[gere, libre]
        ) as sortie:
            choisi = todo._deploy_local_pick_workspace()
        self.assertIsNone(choisi)
        texte = sortie.getvalue()
        self.assertIn("/home/exemple/git/erplibre_libre", texte)
        self.assertIn(T("(unmanaged)"), texte)
        self.assertIn(T("Command not found !"), texte)


class TestCibleRefusee(Banc):
    def test_une_connexion_refusee_garde_l_ancienne_cible(self):
        ancien = RunnerFactice()
        todo = self.todo(ancien)
        distant = RunnerFactice(target="ssh:exemple@hote-demo")
        distant.open = mock.Mock(
            side_effect=ProbeError(
                "Cannot open the SSH connection to {target}: {error}",
                target="ssh:exemple@hote-demo",
                error="rc 255",
            )
        )
        todo._get_ssh_params = lambda **_kw: {"SSH_HOST": "hote-demo"}
        with mock.patch.object(
            runner_mod.SshRunner, "from_params", return_value=distant
        ):
            with self.reponses(prompts=["2", click_abort()]) as sortie:
                self.assertFalse(todo._deploy_local_choose_target())
        self.assertIs(todo._deploy_local_runner, ancien)
        self.assertFalse(ancien.closed)
        self.assertTrue(distant.closed)
        self.assertEqual(todo._deploy_local_target, "local")
        self.assertIn("rc 255", sortie.getvalue())


class TestEntreeDuSousMenu(Banc):
    """La cible se demande en entrant dans le menu, avant ses entrées."""

    ENTREES = [("vm_demo", {"hostname": "192.0.2.10", "user": "exemple"})]

    def entrer(self, todo, prompts, saisies=(), distant=None):
        """Le menu joué de l'entrée à la sortie ; rend (retour, sortie,
        fabrique de SshRunner, fill_help_info)."""
        todo.fill_help_info = mock.Mock(return_value="MENU-DEMO")
        with (
            mock.patch.object(
                runner_mod.SshRunner,
                "from_params",
                return_value=distant or RunnerFactice(target="ssh:vm_demo"),
            ) as fabrique,
            mock.patch("builtins.input", side_effect=list(saisies)),
            self.reponses(prompts=prompts) as sortie,
        ):
            retour = todo.prompt_execute_deploy_local()
        return retour, sortie.getvalue(), fabrique, todo.fill_help_info

    def test_un_abandon_revient_sans_afficher_le_menu(self):
        todo = self.todo()
        retour, texte, _fabrique, menu = self.entrer(todo, [click_abort()])
        self.assertFalse(retour)
        menu.assert_not_called()
        self.assertIn(T("Which machine to run on?"), texte)
        self.assertIn(T("Cancelled."), texte)
        self.assertNotIn(T("Target: {target}").split("{", 1)[0], texte)

    def test_cette_machine_puis_le_menu(self):
        distant = RunnerFactice(target="ssh:exemple@hote-demo")
        todo = self.todo(distant)
        # Cible SSH en cours : « garder » vient en [1], cette machine en [2].
        retour, texte, _fabrique, menu = self.entrer(todo, ["2", "0"])
        self.assertFalse(retour)
        menu.assert_called_once()
        self.assertTrue(distant.closed)
        self.assertEqual(todo._deploy_local_target, "local")
        self.assertLess(
            texte.index(T("Which machine to run on?")),
            texte.index(
                T("Target: {target}").format(target=T("this machine"))
            ),
        )

    def test_hote_distant_choisi_dans_ssh_config(self):
        todo = self.todo()
        todo._ssh_config_entries = lambda path: list(self.ENTREES)
        retour, texte, fabrique, menu = self.entrer(
            todo, ["2", "0"], saisies=["", "1"]
        )
        self.assertFalse(retour)
        self.assertEqual(
            fabrique.call_args[0][0],
            {
                "SSH_HOST": "vm_demo",
                "SSH_USER": "",
                "SSH_PORT": "",
                "SSH_KEY": "",
                "SSH_PATH": "",
                "SSH_FROM_CONFIG": "1",
            },
        )
        menu.assert_called_once()
        self.assertIn(
            T("Target: {target}").format(target="ssh:vm_demo"), texte
        )

    def test_une_connexion_refusee_repose_la_question(self):
        todo = self.todo()
        todo._get_ssh_params = lambda **_kw: {"SSH_HOST": "hote-demo"}
        distant = RunnerFactice(target="ssh:exemple@hote-demo")
        distant.open = mock.Mock(
            side_effect=ProbeError(
                "Cannot open the SSH connection to {target}: {error}",
                target="ssh:exemple@hote-demo",
                error="rc 255",
            )
        )
        retour, texte, _fabrique, menu = self.entrer(
            todo, ["2", "1", "0"], distant=distant
        )
        self.assertFalse(retour)
        self.assertIn("rc 255", texte)
        self.assertEqual(texte.count(T("Which machine to run on?")), 2)
        self.assertEqual(todo._deploy_local_target, "local")
        menu.assert_called_once()

    def test_un_hote_non_donne_repose_la_question(self):
        todo = self.todo()
        todo._get_ssh_params = lambda **_kw: None
        retour, texte, fabrique, menu = self.entrer(todo, ["2", "1", "0"])
        self.assertFalse(retour)
        fabrique.assert_not_called()
        self.assertEqual(texte.count(T("Which machine to run on?")), 2)
        menu.assert_called_once()

    def test_l_entree_3_repose_la_meme_question(self):
        """[3] et l'entrée du menu passent par `_dl_ask_target` ; une
        réponse qui n'aboutit pas se repose, le menu reste ouvert."""
        todo = self.todo()
        ok, erreur = (
            deploy_local_menu.TARGET_OK,
            deploy_local_menu.TARGET_ERROR,
        )
        todo._dl_ask_target = mock.Mock(side_effect=[ok, erreur, ok])
        retour, _texte, _fabrique, menu = self.entrer(todo, ["3", "0"])
        self.assertFalse(retour)
        self.assertEqual(todo._dl_ask_target.call_count, 3)
        menu.assert_called_once()

    def test_changer_de_cible_dans_l_assistant_pose_la_meme_question(self):
        todo = self.todo()
        todo._dl_ask_target = mock.Mock(
            return_value=deploy_local_menu.TARGET_ABORTED
        )
        record = workspace_docker()
        self.assertIs(todo._dl_retarget(record), record)
        todo._dl_ask_target.assert_called_once_with()


class TestCheckoutDeConstruction(Banc):
    """Le choix de l'hôte ne demande aucun chemin ; le checkout ERPLibre
    de l'hôte ne se demande qu'à la construction locale de l'image."""

    def test_saisie_manuelle_sans_chemin(self):
        todo = self.todo()
        todo._ssh_config_entries = lambda path: [("vm_demo", {})]
        todo._get_ssh_params = mock.Mock(return_value={"SSH_HOST": "h"})
        with mock.patch("builtins.input", side_effect=["1"]):
            self.assertEqual({"SSH_HOST": "h"}, todo._dl_ask_ssh_params())
        todo._get_ssh_params.assert_called_once_with(ask_path=False)

    def test_get_ssh_params_sans_chemin(self):
        todo = self.todo()
        with mock.patch.object(
            deploy_local_menu.click,
            "prompt",
            side_effect=["hote-demo", "", "", ""],
        ) as prompt:
            params = todo._get_ssh_params(ask_path=False)
        self.assertEqual(4, prompt.call_count)
        self.assertEqual("", params["SSH_PATH"])
        self.assertEqual("hote-demo", params["SSH_HOST"])

    def test_construction_locale_demande_le_checkout(self):
        todo = self.todo(RunnerFactice(target="ssh:hote-demo"))
        todo._deploy_local_ssh_params = {"SSH_HOST": "hote-demo"}
        self.assertIsNone(todo._dl_checkout_root())
        with self.reponses(prompts=["~/erplibre"]) as sortie:
            chemin = todo._dl_checkout_root(ask=True)
        self.assertEqual("/home/exemple/erplibre", chemin)
        self.assertEqual(
            "~/erplibre", todo._deploy_local_ssh_params["SSH_PATH"]
        )
        self.assertEqual("/home/exemple/erplibre", todo._dl_checkout_root())
        self.assertNotIn("erplibre_deploy_2", sortie.getvalue())


class TestGarderUneCibleQuiNeRepondPas(Banc):
    """Garder la cible SSH après la sortie du menu rouvre sa connexion :
    un échec ferme l'exécuteur fabriqué, son répertoire de contrôle part
    avec lui, et la cible reste."""

    PARAMS = {"SSH_HOST": "hote-demo", "SSH_PATH": "~/erplibre_demo"}

    def session_ssh_sans_connexion(self):
        todo = self.todo()
        todo._deploy_local_runner = None
        todo._deploy_local_ssh_params = dict(self.PARAMS)
        todo._deploy_local_target = "ssh:exemple@hote-demo"
        return todo

    def test_connexion_refusee(self):
        todo = self.session_ssh_sans_connexion()
        fabrique = []

        def fabriquer(params):
            distant = RunnerFactice(target="ssh:exemple@hote-demo")
            distant.open = mock.Mock(
                side_effect=ProbeError(
                    "Cannot open the SSH connection to {target}: {error}",
                    target="ssh:exemple@hote-demo",
                    error="rc 255",
                )
            )
            fabrique.append(distant)
            return distant

        with mock.patch.object(
            runner_mod.SshRunner, "from_params", side_effect=fabriquer
        ):
            with self.reponses(prompts=["1", "1", click_abort()]) as sortie:
                self.assertFalse(todo._deploy_local_choose_target())
        self.assertEqual(len(fabrique), 2)
        for distant in fabrique:
            self.assertTrue(distant.closed)
        self.assertIsNone(todo._deploy_local_runner)
        self.assertEqual(todo._deploy_local_target, "ssh:exemple@hote-demo")
        self.assertEqual(todo._deploy_local_ssh_params, self.PARAMS)
        self.assertIn("rc 255", sortie.getvalue())

    def test_ctrl_c_a_l_invite_du_mot_de_passe(self):
        todo = self.session_ssh_sans_connexion()
        distant = RunnerFactice(target="ssh:exemple@hote-demo")
        distant.open = mock.Mock(side_effect=KeyboardInterrupt)
        with mock.patch.object(
            runner_mod.SshRunner, "from_params", return_value=distant
        ):
            with self.reponses(prompts=["1"]) as sortie:
                self.assertEqual(
                    todo._dl_ask_target(), deploy_local_menu.TARGET_ABORTED
                )
        self.assertTrue(distant.closed)
        self.assertIsNone(todo._deploy_local_runner)
        self.assertEqual(todo._deploy_local_target, "ssh:exemple@hote-demo")
        self.assertIn(T("Cancelled."), sortie.getvalue())


class TestCibleInterrompue(Banc):
    def test_ctrl_c_a_l_invite_ferme_le_nouvel_executeur(self):
        ancien = RunnerFactice()
        todo = self.todo(ancien)
        distant = RunnerFactice(target="ssh:exemple@hote-demo")
        distant.open = mock.Mock(side_effect=KeyboardInterrupt)
        with mock.patch.object(
            runner_mod.SshRunner, "from_params", return_value=distant
        ):
            with self.assertRaises(KeyboardInterrupt):
                todo._dl_set_target({"SSH_HOST": "hote-demo"})
        self.assertTrue(distant.closed)
        self.assertIs(todo._deploy_local_runner, ancien)

    def test_un_jeton_lu_dans_un_ini_ne_suit_pas_la_cible(self):
        from script.deploy_local.common import Secret as S

        todo = self.todo(RunnerFactice())
        distant = RunnerFactice(target="ssh:exemple@hote-demo")
        todo._deploy_local_cf_token = (
            ("ini", "/etc/exemple/cloudflare.ini"),
            S(JETON, label="cloudflare"),
        )
        with mock.patch.object(
            runner_mod.SshRunner, "from_params", return_value=distant
        ):
            with self.reponses():
                todo._dl_set_target({"SSH_HOST": "hote-demo"})
        self.assertIsNone(todo._deploy_local_cf_token)
        # Un jeton d'environnement, lui, reste : il ne dépend d'aucun hôte.
        todo._deploy_local_cf_token = (
            ("env", "EL_TEST_CF_JETON"),
            S(JETON, label="cloudflare"),
        )
        with self.reponses():
            todo._dl_set_target(None)
        self.assertIsNotNone(todo._deploy_local_cf_token)


class TestBrancheDuClone(Banc):
    URL = "https://example.test/depot/erplibre"

    def test_la_branche_de_l_arch_est_proposee_et_verifiee(self):
        todo = self.todo()
        reponses = iter(["inexistante", ""])

        def demander(label, default=None, show_default=None):
            # Entrée vide : le défaut proposé, comme click.
            return next(reponses) or default

        with mock.patch.object(
            probe_mod,
            "list_branches",
            return_value=(["18.0", "18.0_s390x"], None),
        ):
            with self.reponses() as sortie:
                with mock.patch.object(
                    deploy_local_menu.click, "prompt", side_effect=demander
                ):
                    branche = todo._dl_ask_branch(self.URL, "s390x", "18.0")
        self.assertEqual("18.0_s390x", branche)
        self.assertIn(
            T("Branch {branch} does not exist in {url}").format(
                branch="inexistante", url=self.URL
            ),
            sortie.getvalue(),
        )

    def test_liste_illisible_saisie_libre_et_avertissement(self):
        todo = self.todo()
        with mock.patch.object(
            probe_mod, "list_branches", return_value=(None, "timeout")
        ):
            with self.reponses(prompts=["18.0"]) as sortie:
                branche = todo._dl_ask_branch(self.URL, "s390x", "18.0")
        self.assertEqual("18.0", branche)
        texte = sortie.getvalue()
        self.assertIn(
            T("Cannot list the branches of {url}: no answer in time").format(
                url=self.URL
            ),
            texte,
        )
        self.assertIn(
            T("Branch {branch} does not mention {arch}").format(
                branch="18.0", arch="s390x"
            ),
            texte,
        )


class TestOublier(BancSecurite):
    PARTI = "/home/exemple/git/erplibre_parti"

    def test_un_workspace_disparu_s_oublie_par_defaut(self):
        self.sec = securite(state={"closed_paths": {self.PARTI: [8169]}})
        runner = RunnerFactice()
        todo = self.todo(runner)
        questions = []
        reponses = iter([False, True, True])

        def confirmer(label, default=None):
            questions.append((label, default))
            return default if "erplibre_parti" in label else next(reponses)

        # Après `reponses` : son propre click.confirm serait remplacé.
        with self.reponses(prompts=["1", "22"]) as sortie:
            with mock.patch.object(
                deploy_local_menu.click, "confirm", side_effect=confirmer
            ):
                todo._dl_firewall_configure()
        oubli = [q for q in questions if self.PARTI in q[0]]
        self.assertEqual(len(oubli), 1)
        self.assertTrue(oubli[0][1])
        self.assertEqual(
            runner.plans[0].config["firewall"]["forget"], [self.PARTI]
        )
        self.assertIn(
            T("Workspaces searched in {roots}").format(
                roots="~/erplibre*, ~/git/erplibre*"
            ),
            sortie.getvalue(),
        )

    def test_refuser_l_oubli_garde_la_regle(self):
        self.sec = securite(state={"closed_paths": {self.PARTI: [8169]}})
        runner = RunnerFactice()
        todo = self.todo(runner)
        reponses = iter([False, True, True])

        def confirmer(label, default=None):
            return False if "erplibre_parti" in label else next(reponses)

        with self.reponses(prompts=["1", "22"]):
            with mock.patch.object(
                deploy_local_menu.click, "confirm", side_effect=confirmer
            ):
                todo._dl_firewall_configure()
        self.assertEqual(runner.plans[0].config["firewall"]["forget"], [])


if __name__ == "__main__":
    unittest.main()
