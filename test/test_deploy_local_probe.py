#!/usr/bin/env python3
# © 2026 TechnoLibre (http://www.technolibre.ca)
# License AGPL-3.0 or later (http://www.gnu.org/licenses/agpl)
"""Les sondes de l'assistant de déploiement et sa liste de contrôle.

Ce que ces tests gardent :

- le script de l'hôte : en-tête PATH/LC_ALL, chaque commande muette sur
  stderr, sudo seulement en `-n`, aucune ligne de /proc/sysinfo qui
  identifie une machine ;
- la lecture de sa sortie, même partielle, coupée ou illisible, et les
  items qu'on en tire (défauts de sshd, mises à jour, ports, disque) ;
- probe_host par un faux exécuteur : argv, délai, faits relus, sécurité
  donnée jamais relue, wget sans curl ;
- le rapport (ajout, remplacement, fusion, gravité, sérialisation) ;
- les sondes locales : branches sans invite, GitHub brut, Cloudflare
  (jeton jamais recopié), KeePass ;
- l'accès externe : HTTPS sur l'origine, TCP en une connexion, ssh -G,
  adresses publiques ;
- assess, règle par règle, et les entrées périmées.

Aucun test n'atteint le réseau, un vrai ~/.ssh/config ou un vrai coffre :
chaque appel passe par une fonction injectée.
"""

import errno
import http.client
import io
import json
import os
import re
import shutil
import socket
import ssl
import subprocess
import tempfile
import unittest
import urllib.error

from script.deploy_local import (
    certificate,
    dns_record,
    dockerhub,
    fail2ban,
    firewall,
    plan,
    probe,
    workspace,
)
from script.deploy_local.common import (
    HostFacts,
    Message,
    ProbeError,
    Secret,
)

JETON = "jeton-invente-0123456789abcdef"
CIBLE = "ssh:exemple@hote-demo"
HOME = "/home/exemple"
WS = "/home/exemple/erplibre_demo"

# --------------------------------------------------------------------------- #
# Sorties de HOST_PROBE_SCRIPT
# --------------------------------------------------------------------------- #
SORTIE_DEBIAN = """probe=1
os_pretty=Debian GNU/Linux 12 (bookworm)
kernel=6.1.0-18-amd64
dmi_vendor=QEMU
dmi_product=Standard PC
disk_path=/home/exemple
disk_total_kb=41943040
disk_free_kb=31457280
tcp_table=1
listen=0016
listen=0050
apparmor=Y
b_gcc=1
b_make=1
c_wget=1
sshd_password=no
sshd_kbd=no
sshd_pam=yes
sshd_root=without-password
sshd_source=sshd-T
cf_ini=1
unattended=apt
v_git=git version 2.39.2
v_docker=-
v_podman=-
v_fail2ban=Fail2Ban v1.0.2
b_pyh=1
hctl=Chassis: vm
hctl=Virtualization: kvm
hctl=Hardware Vendor: QEMU
virt=kvm
ai_claude=1.0.0 (Claude Code)
ai_opencode=none
"""

SORTIE_RHEL = """probe=1
os_pretty=Red Hat Enterprise Linux 9.4 (Plow)
kernel=5.14.0-427.el9.x86_64
disk_path=/home/exemple
disk_total_kb=20971520
disk_free_kb=10485760
tcp_table=1
listen=0016
sshd_source=none
unattended=none
v_git=git version 2.43.5
v_docker=-
v_podman=podman version 4.9.4
v_fail2ban=-
b_gcc=0
b_make=1
b_pyh=0
c_wget=0
ai_claude=none
ai_opencode=none
"""

SORTIE_SUSE = """probe=1
os_pretty=openSUSE Leap 15.6
kernel=6.4.0-150600.21-default
sshd_password=no
sshd_source=config
unattended=transactional-update
v_git=git version 2.43.0
"""

SORTIE_S390X = """probe=1
os_pretty=Ubuntu 24.04 LTS
kernel=6.8.0-31-generic
sysinfo=Manufacturer:         ExampleVendor
sysinfo=Type:                 1234
sysinfo=Model:                100              XY1
sysinfo=VM00 Control Program: z/VM    7.3.0
disk_path=/home/exemple
disk_total_kb=8388608
disk_free_kb=3145728
tcp_table=1
listen=0016
b_gcc=0
b_make=0
b_pyh=0
c_wget=0
sshd_source=config
unattended=none
v_git=-
v_docker=-
v_podman=-
v_fail2ban=-
ai_claude=none
ai_opencode=none
"""

SORTIE_SANS_TIMEOUT = """probe=1
kernel=6.1.0
b_gcc=1
b_make=1
unattended=?
v_git=?
v_docker=-
b_pyh=?
hctl=?
virt=?
ai_claude=?
ai_opencode=none
"""

# Coupée par les 60 s : rien après les lectures de fichiers.
SORTIE_PARTIELLE = """probe=1
os_pretty=Debian GNU/Linux 12 (bookworm)
kernel=6.1.0-18-amd64
disk_path=/home/exemple
disk_free_kb=31457280
"""

SORTIE_ILLISIBLE = "\x00\x01\n=\nkernel\n==x\nclé inconnue=1\nlisten=zz\n"


def faits(**over):
    data = dict(
        target=CIBLE,
        user="exemple",
        home=HOME,
        uid=1000,
        cpu_count=4,
        ram_mb=8192,
        arch="amd64",
        os_id="debian",
        os_version="12",
        python3="3.11.2",
        commands={
            "ss": True,
            "curl": True,
            "nginx": True,
            "git": True,
            "docker": False,
            "podman": False,
            "certbot": True,
        },
        listening=[22, 80],
        sudo_nopasswd=True,
        nginx_version="1.22.1",
        certbot_version="2.1.0",
        certbot_path="/usr/bin/certbot",
        certbot_plugins=["dns-cloudflare", "nginx"],
        certbot_timer="certbot.timer",
        ipv6=True,
    )
    data.update(over)
    return HostFacts(**data)


def items_par_cle(items):
    return {item.key: item for item in items}


class TestScriptDeLHote(unittest.TestCase):
    """Le texte du script, lu comme un texte."""

    # Les mots qui lancent un programme ou une fonction qui en lance.
    PROGRAMMES = re.compile(
        r"(?:^|[\s(|;&!`])"
        r"(uname|df|awk|sed|grep|head|cat|dirname|hostnamectl"
        r"|systemd-detect-virt|systemctl|dpkg-query|sshd|docker|podman"
        r"|fail2ban-client|python3|git|t|rd|first|en|v)(?=\s|$|\))"
    )

    def test_commence_par_path_et_lc_all(self):
        premiere = probe.HOST_PROBE_SCRIPT.splitlines()[0]
        self.assertTrue(premiere.startswith('PATH="$PATH:/usr/local/sbin'))
        self.assertIn("LC_ALL=C; export PATH LC_ALL", premiere)

    @staticmethod
    def lignes_logiques(script):
        """Les commandes du script, une par ligne logique : une fin de
        ligne en « \\ » ou dans un texte entre apostrophes la prolonge."""
        courante = ""
        for ligne in script.splitlines():
            courante = courante + "\n" + ligne if courante else ligne
            if courante.count("'") % 2 or courante.endswith("\\"):
                continue
            yield courante
            courante = ""
        if courante:
            yield courante

    def test_chaque_commande_se_tait_sur_stderr(self):
        fautives = []
        for code in self.lignes_logiques(probe.HOST_PROBE_SCRIPT):
            if "() {" in code or not code.strip():
                continue
            # Le texte entre apostrophes est un argument, et le nom passé
            # à « has » n'est pas lancé.
            sans_texte = re.sub(r"'[^']*'", "''", code)
            sans_texte = re.sub(r"\bhas \S+", "", sans_texte)
            # Chaque commande d'un tube ou d'une liste se tait elle-même.
            for morceau in re.split(r"\|\|?|;|&&", sans_texte):
                if (
                    self.PROGRAMMES.search(morceau)
                    and "2>/dev/null" not in morceau
                ):
                    fautives.append(morceau)
        self.assertEqual([], fautives)

    def test_sudo_toujours_non_interactif(self):
        for match in re.finditer(r"\bsudo\b(.{0,3})", probe.HOST_PROBE_SCRIPT):
            self.assertEqual(" -n", match.group(1))

    def test_rien_d_identifiant_de_sysinfo(self):
        self.assertNotIn("Sequence Code", probe.HOST_PROBE_SCRIPT)
        self.assertNotIn("LPAR Name", probe.HOST_PROBE_SCRIPT)
        self.assertNotIn("product_serial", probe.HOST_PROBE_SCRIPT)
        self.assertNotIn("product_uuid", probe.HOST_PROBE_SCRIPT)

    def test_sans_timeout_rien_ne_part(self):
        self.assertIn("else t() { return 125; }", probe.HOST_PROBE_SCRIPT)

    def test_argv(self):
        self.assertEqual(
            ["sh", "-s", "--", WS, "/etc/cf.ini"],
            probe.host_probe_argv(WS, "/etc/cf.ini"),
        )
        self.assertEqual(
            ["sh", "-s", "--", "~", ""], probe.host_probe_argv("")
        )


class TestLectureDuScript(unittest.TestCase):
    def test_debian(self):
        raw = probe.parse_host_probe(SORTIE_DEBIAN)
        self.assertEqual("6.1.0-18-amd64", raw["kernel"])
        self.assertEqual(["0016", "0050"], raw["listen"])
        self.assertEqual(3, len(raw["hctl"]))
        items = items_par_cle(probe.host_items(raw, faits(), WS))
        self.assertEqual("6.1.0-18-amd64", items["host.kernel"].value)
        self.assertEqual(
            {
                "chassis": "vm",
                "virtualization": "kvm",
                "vendor": "QEMU",
                "model": "Standard PC",
            },
            items["host.system"].value,
        )
        self.assertEqual("2.39.2", items["host.tool.git"].value)
        self.assertEqual("1.0.2", items["host.tool.fail2ban"].value)
        self.assertEqual(probe.WARN, items["host.tool.docker"].status)
        self.assertEqual(
            probe.OK, items["host.tool.certbot_dns_cloudflare"].status
        )
        self.assertEqual(probe.OK, items["host.tool.wget"].status)
        self.assertEqual(probe.OK, items["security.sshd"].status)
        self.assertEqual("apt", items["security.updates"].value)
        self.assertEqual("enabled", items["security.apparmor"].value)
        self.assertEqual("1.0.0", items["ai.claude"].value)
        self.assertEqual(probe.UNKNOWN, items["ai.opencode"].status)
        self.assertEqual("nopasswd", items["host.sudo"].value)
        self.assertEqual(30720, items["host.disk"].value["free_mb"])
        self.assertEqual(probe.OK, items["host.disk"].status)

    def test_rhel_selinux_et_sshd_illisible(self):
        raw = probe.parse_host_probe(SORTIE_RHEL)
        items = items_par_cle(
            probe.host_items(
                raw,
                faits(os_id="rhel", os_like=["fedora"], selinux="enforcing"),
                WS,
            )
        )
        self.assertEqual(probe.WARN, items["security.selinux"].status)
        self.assertEqual(probe.UNKNOWN, items["security.sshd"].status)
        self.assertEqual(
            "Cannot read the SSH server settings without root",
            items["security.sshd"].message.key,
        )
        self.assertEqual(probe.WARN, items["security.updates"].status)
        self.assertEqual(probe.WARN, items["host.build"].status)
        self.assertIn("gcc", items["host.build"].message.params["tools"])
        self.assertEqual(probe.WARN, items["host.disk"].status)

    def test_opensuse_disposition_du_fournisseur(self):
        raw = probe.parse_host_probe(SORTIE_SUSE)
        items = items_par_cle(
            probe.host_items(
                raw, faits(os_id="opensuse-leap", os_like=["suse"]), WS
            )
        )
        sshd = items["security.sshd"]
        # PasswordAuthentication no, mais KbdInteractive (défaut yes) seul
        # ne suffit pas : UsePAM vaut no par défaut.
        self.assertEqual(probe.OK, sshd.status)
        self.assertFalse(sshd.value["password_logins"])
        self.assertEqual(
            "transactional-update", items["security.updates"].value
        )
        # Coupé avant la fin : clés absentes, donc inconnues.
        self.assertEqual(probe.UNKNOWN, items["host.disk"].status)
        self.assertEqual(probe.UNKNOWN, items["host.build"].status)

    def test_s390x_rien_d_installe(self):
        raw = probe.parse_host_probe(SORTIE_S390X)
        items = items_par_cle(
            probe.host_items(
                raw, faits(arch="s390x", os_id="ubuntu", python3=None), WS
            )
        )
        system = items["host.system"].value
        self.assertEqual("ExampleVendor", system["manufacturer"])
        self.assertEqual("1234", system["type"])
        self.assertEqual("100 XY1", system["model"])
        self.assertEqual("z/VM 7.3.0", system["control_program"])
        for tool in ("git", "docker", "podman", "fail2ban", "python3", "wget"):
            self.assertEqual(
                probe.WARN, items["host.tool." + tool].status, tool
            )
        self.assertEqual(probe.BLOCK, items["host.disk"].status)
        self.assertEqual(
            "Not enough free disk space for {path}: {free} MiB"
            " (at least {minimum} MiB)",
            items["host.disk"].message.key,
        )

    def test_sans_timeout_les_cles_valent_inconnu(self):
        raw = probe.parse_host_probe(SORTIE_SANS_TIMEOUT)
        self.assertEqual([], raw["hctl"])
        items = items_par_cle(probe.host_items(raw, faits(), WS))
        # Présent mais version illisible.
        self.assertIs(True, items["host.tool.git"].value)
        self.assertEqual(probe.OK, items["host.tool.git"].status)
        self.assertEqual("unknown", items["security.updates"].value)
        self.assertEqual(probe.UNKNOWN, items["security.updates"].status)
        self.assertIsNone(items["host.build"].value["python3_headers"])
        self.assertIs(True, items["ai.claude"].value)
        self.assertNotIn("virtualization", items["host.system"].value or {})

    def test_sortie_partielle_et_illisible(self):
        raw = probe.parse_host_probe(SORTIE_PARTIELLE)
        items = items_par_cle(probe.host_items(raw, faits(), WS))
        self.assertEqual(probe.UNKNOWN, items["security.sshd"].status)
        # Coupé avant les versions : les faits disent git présent, rien
        # ne dit fail2ban.
        self.assertIs(True, items["host.tool.git"].value)
        self.assertEqual(probe.UNKNOWN, items["host.tool.fail2ban"].status)
        raw = probe.parse_host_probe(SORTIE_ILLISIBLE)
        self.assertNotIn("clé inconnue", raw)
        items = probe.host_items(raw, HostFacts(), "")
        self.assertTrue(items)
        self.assertEqual(
            probe.UNKNOWN, items_par_cle(items)["host.ports"].status
        )

    def test_defauts_de_sshd(self):
        # Rien de posé : PasswordAuthentication vaut yes.
        raw = probe.parse_host_probe("sshd_source=config\n")
        sshd = items_par_cle(probe.host_items(raw, faits(), WS))[
            "security.sshd"
        ]
        self.assertEqual(probe.WARN, sshd.status)
        self.assertEqual("SSH accepts password logins", sshd.message.key)
        # Clavier interactif ET PAM : des mots de passe passent aussi.
        raw = probe.parse_host_probe(
            "sshd_source=config\nsshd_password=no\nsshd_pam=yes\n"
        )
        sshd = items_par_cle(probe.host_items(raw, faits(), WS))[
            "security.sshd"
        ]
        self.assertTrue(sshd.value["password_logins"])
        raw = probe.parse_host_probe(
            "sshd_source=sshd-T\nsshd_password=no\nsshd_kbd=no\n"
            "sshd_root=yes\n"
        )
        sshd = items_par_cle(probe.host_items(raw, faits(), WS))[
            "security.sshd"
        ]
        self.assertEqual("SSH accepts root logins", sshd.message.key)

    def test_mises_a_jour_d_une_distribution_inconnue(self):
        raw = probe.parse_host_probe("unattended=none\n")
        item = items_par_cle(
            probe.host_items(raw, faits(os_id="exotique", os_like=[]), WS)
        )["security.updates"]
        self.assertEqual("unknown", item.value)
        self.assertEqual(probe.UNKNOWN, item.status)
        self.assertEqual({"os": "exotique"}, item.message.params)

    def test_ports_lus_dans_proc_sans_ss(self):
        raw = probe.parse_host_probe("tcp_table=1\nlisten=1F85\nlisten=0016\n")
        item = items_par_cle(
            probe.host_items(raw, faits(commands={"ss": False}), WS)
        )["host.ports"]
        self.assertEqual([22, 8069], item.value)
        item = items_par_cle(probe.host_items(raw, faits(), WS))["host.ports"]
        self.assertEqual([22, 80], item.value)

    def test_sudo_avec_mot_de_passe_sur_ssh(self):
        items = items_par_cle(
            probe.host_items({}, faits(sudo_nopasswd=False), WS)
        )
        self.assertEqual(probe.WARN, items["host.sudo"].status)
        items = items_par_cle(
            probe.host_items(
                {}, faits(sudo_nopasswd=False, target="local"), WS
            )
        )
        self.assertEqual(probe.OK, items["host.sudo"].status)
        items = items_par_cle(probe.host_items({}, faits(uid=0), WS))
        self.assertEqual("root", items["host.sudo"].value)

    def test_peu_de_memoire(self):
        items = items_par_cle(probe.host_items({}, faits(ram_mb=1024), WS))
        self.assertEqual(probe.WARN, items["host.ram_mb"].status)


class FauxExecuteur:
    """Un exécuteur qui enregistre ses appels et rend des sorties fixes."""

    def __init__(self, sortie="", rc=0, publiques=None, facts=None):
        self.target = CIBLE
        self.sortie = sortie
        self.rc = rc
        self.publiques = publiques or {}
        self._facts = facts or faits()
        self.appels = []
        self.facts_appels = []

    def facts(self, refresh=False):
        self.facts_appels.append(refresh)
        if isinstance(self._facts, Exception):
            raise self._facts
        return self._facts

    def capture(self, argv, *, sudo=False, timeout=10, stdin=None):
        self.appels.append((list(argv), stdin, timeout))
        if argv[:2] == ["sh", "-s"]:
            return self.rc, self.sortie
        version = 4 if dns_record.IPV4_URL in argv else 6
        return self.publiques.get((argv[0], version), (7, "échec"))


class TestProbeHost(unittest.TestCase):
    def test_argv_stdin_delai_et_faits_relus(self):
        runner = FauxExecuteur(
            SORTIE_DEBIAN,
            publiques={("curl", 4): (0, "192.0.2.10\n")},
            facts=faits(),
        )
        etapes = []
        report = probe.probe_host(
            runner,
            workspace=WS,
            cf_ini="/etc/letsencrypt/cloudflare.ini",
            security=None,
            progress=etapes.append,
        )
        self.assertEqual([True], runner.facts_appels)
        argv, stdin, timeout = runner.appels[0]
        self.assertEqual(["sh", "-s", "--", WS], argv[:4])
        self.assertEqual(probe.HOST_PROBE_SCRIPT, stdin)
        self.assertLessEqual(timeout, 60)
        self.assertEqual("192.0.2.10", report.value("dns.public_ipv4"))
        self.assertEqual(probe.UNKNOWN, report.status("dns.public_ipv6"))
        self.assertEqual(probe.OK, report.status("dns.ini"))
        self.assertEqual(CIBLE, report.target)
        self.assertEqual(
            [
                "Reading the host facts…",
                "Probing the host…",
                "Reading the firewall and fail2ban state…",
                "Reading the public address of the host…",
            ],
            [m.key for m in etapes],
        )
        self.assertEqual(probe.UNKNOWN, report.status("security.firewall"))
        self.assertEqual(probe.UNKNOWN, report.status("security.fail2ban"))

    def test_faits_donnes_non_relus_et_securite_non_relue(self):
        runner = FauxExecuteur(SORTIE_DEBIAN)
        appels = []
        original = probe.wsmod.host_security
        probe.wsmod.host_security = lambda *a, **k: appels.append(a)
        try:
            probe.probe_host(runner, facts=faits(), security=None)
        finally:
            probe.wsmod.host_security = original
        self.assertEqual([], runner.facts_appels)
        self.assertEqual([], appels)

    def test_securite_lue_sans_privilege(self):
        runner = FauxExecuteur(SORTIE_DEBIAN)
        vus = []

        def fausse_securite(runner_, records, facts_, privileged):
            vus.append(privileged)
            return workspace.HostSecurity(
                firewall=firewall.FirewallFacts(ufw=True),
                fail2ban=fail2ban.Fail2banFacts(installed=True, running=False),
                backend="ufw",
                active=False,
            )

        original = probe.wsmod.host_security
        probe.wsmod.host_security = fausse_securite
        try:
            report = probe.probe_host(runner, facts=faits())
        finally:
            probe.wsmod.host_security = original
        self.assertEqual([False], vus)
        self.assertEqual(probe.WARN, report.status("security.firewall"))
        self.assertEqual(["ufw"], report.value("security.firewall")["tools"])
        self.assertEqual(probe.WARN, report.status("security.fail2ban"))

    def test_securite_qui_leve_devient_inconnue(self):
        runner = FauxExecuteur(SORTIE_DEBIAN)

        def leve(*args, **kwargs):
            raise RuntimeError("panne")

        original = probe.wsmod.host_security
        probe.wsmod.host_security = leve
        try:
            report = probe.probe_host(runner, facts=faits())
        finally:
            probe.wsmod.host_security = original
        self.assertEqual(probe.UNKNOWN, report.status("security.firewall"))

    def test_wget_sans_curl(self):
        runner = FauxExecuteur(
            SORTIE_DEBIAN,
            publiques={
                ("wget", 4): (0, "198.51.100.7"),
                ("wget", 6): (0, "2001:db8::7"),
            },
        )
        report = probe.probe_host(
            runner,
            facts=faits(commands={"ss": True, "curl": False}),
            security=None,
        )
        outils = [a[0][0] for a in runner.appels[1:]]
        self.assertEqual(["wget", "wget"], outils)
        self.assertEqual("198.51.100.7", report.value("dns.public_ipv4"))
        self.assertEqual("2001:db8::7", report.value("dns.public_ipv6"))
        self.assertIn("-T", runner.appels[1][0])

    def test_ni_curl_ni_wget(self):
        runner = FauxExecuteur(SORTIE_RHEL)
        report = probe.probe_host(
            runner, facts=faits(commands={"curl": False}), security=None
        )
        self.assertEqual(
            "Neither curl nor wget is installed on the host",
            report.get("dns.public_ipv4").message.key,
        )

    def test_adresse_illisible_refusee(self):
        runner = FauxExecuteur(
            SORTIE_DEBIAN, publiques={("curl", 4): (0, "<html>")}
        )
        report = probe.probe_host(runner, facts=faits(), security=None)
        self.assertIsNone(report.value("dns.public_ipv4"))

    def test_sortie_coupee_lue_quand_meme(self):
        runner = FauxExecuteur(SORTIE_PARTIELLE, rc=124)
        report = probe.probe_host(runner, facts=faits(), security=None)
        self.assertEqual("6.1.0-18-amd64", report.value("host.kernel"))
        self.assertEqual(probe.UNKNOWN, report.status("security.sshd"))

    def test_seule_l_erreur_des_faits_remonte(self):
        runner = FauxExecuteur(
            facts=ProbeError(
                "Cannot read the host facts on {target}: {output}"
            )
        )
        with self.assertRaises(ProbeError):
            probe.probe_host(runner)

    def test_versions_des_workspaces_sans_les_non_geres(self):
        gere = workspace.WorkspaceRecord(
            path=WS, mode="git", odoo_version="18.0"
        )
        gere.git_branch = "18.0"
        autre = workspace.WorkspaceRecord(path=HOME + "/git/erplibre_x")
        autre.managed = False
        runner = FauxExecuteur(SORTIE_DEBIAN)
        report = probe.probe_host(
            runner, facts=faits(), records=[gere, autre], security=None
        )
        valeur = report.value("versions.workspaces")
        self.assertEqual([WS], [w["path"] for w in valeur])
        self.assertEqual("18.0", valeur[0]["branch"])


class TestRapport(unittest.TestCase):
    def test_ajout_remplacement_et_ordre(self):
        report = probe.ProbeReport()
        report.add("host", "host.arch", "amd64")
        report.add("ai", "ai.claude", None, probe.UNKNOWN)
        report.add("host", "host.arch", "s390x")
        self.assertEqual(
            ["host.arch", "ai.claude"], [i.key for i in report.items]
        )
        self.assertEqual("s390x", report.value("host.arch"))
        self.assertEqual(probe.UNKNOWN, report.status("absent"))
        self.assertEqual("x", report.value("absent", "x"))

    def test_fusion_gravite_comptes(self):
        report = probe.ProbeReport()
        report.add("host", "host.arch", "amd64")
        autre = probe.ProbeReport()
        autre.add("host", "host.arch", "arm64", probe.WARN)
        autre.add("dns", "dns.token", None, probe.BLOCK)
        self.assertIs(report, report.merge(autre))
        self.assertEqual("arm64", report.value("host.arch"))
        self.assertEqual(probe.BLOCK, report.worst())
        self.assertEqual(probe.WARN, report.worst("host"))
        self.assertEqual(probe.OK, report.worst("ai"))
        self.assertEqual(
            {"ok": 0, "warn": 1, "block": 1, "unknown": 0}, report.counts()
        )
        self.assertEqual(["host", "dns"], [c for c, _ in report.by_category()])

    def test_lignes_et_aller_retour(self):
        report = probe.ProbeReport(target=CIBLE)
        report.add(
            "host",
            "host.disk",
            {"path": HOME, "free_mb": 10, "input": "~/x"},
            probe.WARN,
            Message(
                "Little free disk space for {path}: {free} MiB",
                {"path": HOME, "free": 10},
            ),
        )
        report.add("ai", "ai.claude", True)
        lignes = report.lines(lambda k: k.upper(), category="host")
        self.assertEqual(1, len(lignes))
        debut = "🔶 host.disk: free_mb=10, path="
        self.assertTrue(lignes[0].startswith(debut))
        self.assertNotIn("input", lignes[0])
        self.assertIn("LITTLE FREE DISK SPACE FOR", lignes[0])
        self.assertEqual(["✅ ai.claude: yes"], report.lines(category="ai"))
        copie = probe.ProbeReport.from_dict(
            json.loads(json.dumps(report.to_dict()))
        )
        self.assertEqual(report.to_dict(), copie.to_dict())
        self.assertEqual(report.items[0].message, copie.items[0].message)

    def test_render_value(self):
        self.assertEqual("?", probe.render_value(None))
        self.assertEqual("no", probe.render_value(False))
        self.assertEqual("a, b", probe.render_value(["a", "b"]))
        self.assertEqual(
            "a=1, c=yes",
            probe.render_value({"c": True, "b": None, "a": 1, "input": "x"}),
        )


# --------------------------------------------------------------------------- #
# Sondes locales
# --------------------------------------------------------------------------- #
class FausseCapture:
    def __init__(self, rc=0, sortie=""):
        self.rc = rc
        self.sortie = sortie
        self.appels = []

    def __call__(self, argv, timeout=None, input=None, env=None, cwd=None):
        self.appels.append(
            {"argv": argv, "timeout": timeout, "input": input, "env": env}
        )
        return self.rc, self.sortie


LS_REMOTE = (
    "aaaa\trefs/heads/18.0\n"
    "bbbb\trefs/heads/dev/demo\n"
    "cccc\trefs/heads/18.0_s390x\n"
    "dddd\trefs/tags/1.0\n"
)


class TestBranches(unittest.TestCase):
    URL = "https://example.test/depot/erplibre"

    def test_liste_sans_invite(self):
        capture = FausseCapture(0, LS_REMOTE)
        names, reason = probe.list_branches(self.URL, capture=capture)
        self.assertEqual(["18.0", "18.0_s390x", "dev/demo"], names)
        self.assertIsNone(reason)
        appel = capture.appels[0]
        self.assertEqual("", appel["input"])
        self.assertEqual(probe.LS_REMOTE_TIMEOUT, appel["timeout"])
        self.assertEqual(
            [
                "git",
                "-c",
                "credential.helper=",
                "-c",
                "core.askPass=true",
                "ls-remote",
                "--heads",
                "--",
                self.URL,
            ],
            appel["argv"],
        )
        env = appel["env"]
        self.assertEqual("0", env["GIT_TERMINAL_PROMPT"])
        self.assertEqual("true", env["GIT_ASKPASS"])
        self.assertEqual("never", env["SSH_ASKPASS_REQUIRE"])
        self.assertEqual("never", env["GCM_INTERACTIVE"])
        self.assertIn("BatchMode=yes", env["GIT_SSH_COMMAND"])

    def test_echec_delai_et_url_refusee(self):
        names, reason = probe.list_branches(
            self.URL,
            capture=FausseCapture(
                128, "fatal: could not read from https://u:s3cret@x.test/r"
            ),
        )
        self.assertIsNone(names)
        self.assertNotIn("s3cret", reason)
        self.assertIn("https://***@x.test/r", reason)
        self.assertEqual(
            (None, "timeout"),
            probe.list_branches(self.URL, capture=FausseCapture(124, "")),
        )
        capture = FausseCapture()
        self.assertEqual(
            (None, "invalid URL"),
            probe.list_branches("file:///tmp/x", capture=capture),
        )
        self.assertEqual(
            (None, "invalid URL"),
            probe.list_branches("--upload-pack=x", capture=capture),
        )
        self.assertEqual([], capture.appels)

    def test_mask_url(self):
        self.assertEqual(
            "https://***@example.test/x",
            probe.mask_url("https://exemple:secret@example.test/x"),
        )
        self.assertEqual(
            "git@example.test:x.git", probe.mask_url("git@example.test:x.git")
        )

    def test_github_et_url_brute(self):
        self.assertEqual(
            "exemple/erplibre",
            probe.github_repo("https://github.com/exemple/erplibre.git/"),
        )
        self.assertIsNone(probe.github_repo("git@github.com:exemple/x.git"))
        self.assertIsNone(probe.github_repo("https://example.test/a/b"))
        urls = []

        def opener(request, timeout):
            urls.append(request.full_url)
            return io.BytesIO(
                json.dumps(
                    {
                        "odoo16.0_python3.10.18": {},
                        "odoo18.0_python3.12.16": {},
                        "autre": {},
                    }
                ).encode()
            )

        versions = probe.branch_odoo_versions(
            "https://github.com/exemple/erplibre", "dev/demo", opener=opener
        )
        self.assertEqual(["18.0", "16.0"], versions)
        self.assertEqual(
            "https://raw.githubusercontent.com/exemple/erplibre/refs/heads/"
            "dev/demo/conf/supported_version_erplibre.json",
            urls[0],
        )

        def panne(request, timeout):
            raise urllib.error.URLError("hors ligne")

        self.assertIsNone(
            probe.branch_odoo_versions(
                "https://github.com/exemple/erplibre", "18.0", opener=panne
            )
        )

    def test_branche_suggeree(self):
        branches = ["18.0", "16.0_s390x", "18.0_s390x_long", "18.0_s390x"]
        self.assertEqual(
            "18.0_s390x", probe.suggest_branch(branches, "s390x", "18.0")
        )
        self.assertEqual("16.0_s390x", probe.suggest_branch(branches, "s390x"))
        # Aucune ne porte la version : la plus courte.
        self.assertEqual(
            "16.0_s390x", probe.suggest_branch(branches, "s390x", "17.0")
        )
        # La casse ne compte pas.
        self.assertEqual(
            "16.0_S390X", probe.suggest_branch(["16.0_S390X"], "s390x")
        )
        self.assertIsNone(probe.suggest_branch(branches, "amd64"))
        self.assertIsNone(probe.suggest_branch(None, "s390x"))
        self.assertTrue(probe.needs_arch_branch("s390x"))
        self.assertFalse(probe.needs_arch_branch(None))
        self.assertFalse(probe.needs_arch_branch("arm64"))


def etiquette(name, archs):
    return dockerhub.Tag(name=name, architectures=archs)


class TestImages(unittest.TestCase):
    def test_image_available(self):
        tags = [
            etiquette("1.6.0_odoo_18.0_abc1234", ["amd64", "arm64"]),
            etiquette("1.6.0_odoo_17.0_abc1234", ["amd64", "s390x"]),
        ]
        filtrees = dockerhub.filter_tags(tags, arch="s390x")
        self.assertIs(False, probe.image_available(filtrees, "18.0"))
        self.assertIs(True, probe.image_available(filtrees, "17.0"))
        self.assertIs(True, probe.image_available(filtrees, "17"))
        self.assertIsNone(probe.image_available([], "18.0"))
        self.assertIsNone(
            probe.image_available(dockerhub.filter_tags(tags), "18.0")
        )

    def test_is_hub_image(self):
        self.assertTrue(probe.is_hub_image("technolibre/erplibre"))
        self.assertTrue(
            probe.is_hub_image("docker.io/technolibre/erplibre:1.6.0")
        )
        self.assertFalse(probe.is_hub_image("registry.example.test/x:1"))
        self.assertFalse(probe.is_hub_image(None))

    def test_split_domains(self):
        self.assertEqual(
            ["erp.example.test", "*.example.test"],
            probe.split_domains(
                "ERP.example.test, *.example.test  erp.example.test"
            ),
        )
        self.assertEqual(["a.test"], probe.split_domains(["a.test", ""]))


class FauxCloudflare:
    """Un opener urllib : chaque URL rend un corps JSON ou une erreur."""

    def __init__(self, routes):
        self.routes = routes
        self.urls = []

    def __call__(self, request, timeout=None):
        url = request.full_url
        self.urls.append(url)
        for motif, reponse in self.routes:
            if motif in url:
                if isinstance(reponse, Exception):
                    raise reponse
                if isinstance(reponse, int):
                    raise urllib.error.HTTPError(
                        url,
                        reponse,
                        "refus",
                        {},
                        io.BytesIO(
                            json.dumps(
                                {"errors": [{"message": "bad " + JETON}]}
                            ).encode()
                        ),
                    )
                return io.BytesIO(json.dumps(reponse).encode())
        return io.BytesIO(json.dumps({"success": True, "result": []}).encode())


def zone(nom, ident):
    return (
        "zones?name=" + nom.replace("*", "%2A"),
        {"result": [{"id": ident, "name": nom}]},
    )


ACTIF = ("/user/tokens/verify", {"result": {"status": "active"}})


def enregistrements(nom, *records):
    return (
        "dns_records?name=" + nom.replace("*", "%2A"),
        {"result": list(records)},
    )


class TestCloudflare(unittest.TestCase):
    IPS = {4: "192.0.2.10"}

    def sonde(self, routes, domains=("erp.example.test",), **kw):
        opener = FauxCloudflare(routes)
        kw.setdefault("public_ips", self.IPS)
        items = probe.probe_cloudflare(
            Secret(JETON),
            source="env:CLOUDFLARE_API_TOKEN",
            domains=list(domains),
            opener=opener,
            **kw,
        )
        texte = json.dumps([i.to_dict() for i in items])
        self.assertNotIn(JETON, texte)
        for item in items:
            self.assertNotIn(JETON, item.line())
        return items_par_cle(items), opener

    def test_jeton_actif_et_enregistrement_juste(self):
        items, _ = self.sonde(
            [
                ACTIF,
                zone("example.test", "z1"),
                enregistrements(
                    "erp.example.test",
                    {"type": "A", "content": "192.0.2.10"},
                ),
            ]
        )
        self.assertEqual(probe.OK, items["dns.token"].status)
        self.assertEqual(
            "env:CLOUDFLARE_API_TOKEN", items["dns.token"].value["input"]
        )
        self.assertEqual(probe.OK, items["dns.zone.example.test"].status)
        self.assertEqual(probe.OK, items["dns.record.erp.example.test"].status)

    def test_jeton_absent(self):
        items = items_par_cle(
            probe.probe_cloudflare(None, source="kdbx:cloudflare_api_token")
        )
        self.assertEqual(probe.UNKNOWN, items["dns.token"].status)
        self.assertFalse(items["dns.token"].value["found"])

    def test_jeton_refuse(self):
        items, _ = self.sonde([("/user/tokens/verify", 401)], domains=())
        self.assertEqual(probe.BLOCK, items["dns.token"].status)
        self.assertEqual(
            "The Cloudflare token is rejected by Cloudflare",
            items["dns.token"].message.key,
        )

    def test_jeton_de_compte_accepte_par_la_zone(self):
        items, _ = self.sonde(
            [("/user/tokens/verify", 401), zone("example.test", "z1")]
        )
        self.assertEqual(probe.OK, items["dns.token"].status)
        self.assertEqual(
            {"zone": "example.test"}, items["dns.token"].message.params
        )

    def test_limite_de_requetes_inconnue(self):
        items, _ = self.sonde([("/user/tokens/verify", 429)], domains=())
        self.assertEqual(probe.UNKNOWN, items["dns.token"].status)
        self.assertEqual(
            "Cloudflare API error: {status} {reason}",
            items["dns.token"].message.key,
        )

    def test_injoignable_arrete_tout(self):
        items, opener = self.sonde(
            [("/user/tokens/verify", urllib.error.URLError("hors ligne"))],
            domains=("erp.example.test", "www.other.test"),
        )
        self.assertEqual(1, len(opener.urls))
        for key in (
            "dns.token",
            "dns.record.erp.example.test",
            "dns.record.www.other.test",
        ):
            self.assertEqual(probe.UNKNOWN, items[key].status, key)
            self.assertEqual(
                "Cloudflare API unreachable: {reason}", items[key].message.key
            )

    def test_deux_zones_et_cache(self):
        items, opener = self.sonde(
            [
                ACTIF,
                zone("example.test", "z1"),
                zone("other.test", "z2"),
                enregistrements(
                    "erp.example.test", {"type": "A", "content": "203.0.113.5"}
                ),
                enregistrements("www.example.test"),
                enregistrements(
                    "www.other.test",
                    {"type": "A", "content": "203.0.113.5", "proxied": True},
                ),
            ],
            domains=("erp.example.test", "www.example.test", "www.other.test"),
        )
        self.assertIn("dns.zone.example.test", items)
        self.assertIn("dns.zone.other.test", items)
        rec = items["dns.record.erp.example.test"]
        self.assertEqual(probe.WARN, rec.status)
        self.assertEqual(
            "{name} points to {current}, not to the host ({public})",
            rec.message.key,
        )
        self.assertEqual(
            "No DNS record for {name}",
            items["dns.record.www.example.test"].message.key,
        )
        self.assertEqual(
            "{name} is proxied by Cloudflare",
            items["dns.record.www.other.test"].message.key,
        )
        # « example.test » n'est demandé qu'une fois pour deux noms.
        zones_demandees = [
            u for u in opener.urls if "zones?name=example.test" in u
        ]
        self.assertEqual(1, len(zones_demandees))

    def test_sans_zone(self):
        items, _ = self.sonde([ACTIF], domains=("erp.example.test",))
        self.assertEqual(
            probe.BLOCK, items["dns.zone.erp.example.test"].status
        )
        self.assertNotIn("dns.record.erp.example.test", items)

    def test_adresse_publique_inconnue(self):
        items, _ = self.sonde(
            [
                ACTIF,
                zone("example.test", "z1"),
                enregistrements(
                    "erp.example.test", {"type": "A", "content": "192.0.2.10"}
                ),
            ],
            public_ips={},
        )
        self.assertEqual(
            probe.UNKNOWN, items["dns.record.erp.example.test"].status
        )

    def test_budget_depasse(self):
        temps = iter([0, 1, 100, 100, 100, 100])
        items, opener = self.sonde(
            [ACTIF, zone("example.test", "z1")],
            clock=lambda: next(temps),
        )
        self.assertEqual(probe.OK, items["dns.token"].status)
        self.assertEqual(
            "Skipped: the Cloudflare checks took too long",
            items["dns.record.erp.example.test"].message.key,
        )
        self.assertEqual(1, len(opener.urls))


class TestKeePass(unittest.TestCase):
    def test_fichier(self):
        vus = []

        def isfile(path):
            vus.append(path)
            return True

        items = items_par_cle(
            probe.probe_keepass(
                "~/coffre.kdbx", isfile=isfile, access=lambda p, m: True
            )
        )
        self.assertFalse(vus[0].startswith("~"))
        self.assertEqual(probe.OK, items["keepass.file"].status)
        items = items_par_cle(
            probe.probe_keepass("/x/coffre.kdbx", isfile=lambda p: False)
        )
        self.assertEqual(probe.WARN, items["keepass.file"].status)
        items = items_par_cle(probe.probe_keepass(None))
        self.assertEqual(probe.UNKNOWN, items["keepass.file"].status)

    def test_entree(self):
        def sonde(resultat):
            return items_par_cle(
                probe.probe_keepass(
                    "/x/coffre.kdbx",
                    isfile=lambda p: True,
                    access=lambda p, m: True,
                    lookup=lambda entry: resultat,
                    entry="cloudflare_api_token",
                )
            )["keepass.entry"]

        self.assertEqual(probe.UNKNOWN, sonde(probe.LOCKED).status)
        self.assertEqual(probe.WARN, sonde(None).status)
        trouve = sonde(JETON)
        self.assertEqual(probe.OK, trouve.status)
        self.assertNotIn(JETON, json.dumps(trouve.to_dict()))


class TestProbeLocal(unittest.TestCase):
    def test_branches_suggestion_versions_et_dns(self):
        report = probe.ProbeReport(target=CIBLE)
        report.add("dns", "dns.public_ipv4", "192.0.2.10")
        etapes = []

        def opener(request, timeout=None):
            if "raw.githubusercontent" in request.full_url:
                return io.BytesIO(b'{"odoo18.0_python3.12.16": {}}')
            return FauxCloudflare(
                [
                    ACTIF,
                    zone("example.test", "z1"),
                    enregistrements(
                        "erp.example.test",
                        {"type": "A", "content": "192.0.2.10"},
                    ),
                ]
            )(request, timeout)

        probe.probe_local(
            report,
            git_url="https://github.com/exemple/erplibre",
            arch="s390x",
            odoo_version="18.0",
            token=Secret(JETON),
            token_source="env:EL_DEPLOY_CF_TOKEN",
            domains=["erp.example.test"],
            kdbx_path="/x/coffre.kdbx",
            kdbx_lookup=lambda entry: probe.LOCKED,
            kdbx_entry="cloudflare_api_token",
            capture=FausseCapture(0, LS_REMOTE),
            opener=opener,
            isfile=lambda p: False,
            progress=etapes.append,
        )
        self.assertEqual(
            "18.0_s390x", report.value("branch.suggested")["branch"]
        )
        self.assertEqual("18.0", report.value("branch.suggested")["input"])
        self.assertEqual(
            {"branch": "18.0_s390x", "odoo": ["18.0"]},
            report.value("versions.branch"),
        )
        self.assertEqual(
            probe.OK, report.status("dns.record.erp.example.test")
        )
        self.assertEqual(probe.UNKNOWN, report.status("keepass.entry"))
        self.assertEqual(
            [
                "Listing the branches of {url}…",
                "Checking the Cloudflare token…",
                "Checking the KeePass vault…",
            ],
            [m.key for m in etapes],
        )
        self.assertNotIn(JETON, json.dumps(report.to_dict()))

    def test_delai_de_ls_remote_saute_github(self):
        appels = []

        def opener(request, timeout=None):
            appels.append(request.full_url)
            raise AssertionError("GitHub ne doit pas être lu")

        report = probe.probe_local(
            probe.ProbeReport(),
            git_url="https://github.com/exemple/erplibre",
            branch="18.0",
            capture=FausseCapture(124, ""),
            opener=opener,
        )
        self.assertEqual([], appels)
        self.assertEqual(probe.UNKNOWN, report.status("versions.branch"))
        self.assertEqual(probe.UNKNOWN, report.status("branch.list"))
        self.assertNotIn("dns.token", [i.key for i in report.items])
        self.assertNotIn("keepass.file", [i.key for i in report.items])


# --------------------------------------------------------------------------- #
# Accès externe
# --------------------------------------------------------------------------- #
class FausseSocketTls:
    def __init__(self, journal, reponse=b"HTTP/1.1 200 OK\r\n\r\n", cert=None):
        self.journal = journal
        self.reponse = reponse
        self.cert = cert or {"notAfter": "Jan  1 00:00:00 2030 GMT"}

    def getpeercert(self):
        self.journal.append("getpeercert")
        return self.cert

    def sendall(self, data):
        self.journal.append(("sendall", data))

    def makefile(self, mode="rb", *args, **kwargs):
        return io.BytesIO(self.reponse)

    def close(self):
        self.journal.append("close")


class FauxContexte:
    def __init__(self, journal, erreur=None, **kw):
        self.journal = journal
        self.erreur = erreur
        self.kw = kw

    def wrap_socket(self, sock, server_hostname=None):
        self.journal.append(("wrap", server_hostname))
        if self.erreur is not None:
            raise self.erreur
        return FausseSocketTls(self.journal, **self.kw)


class FausseSocket:
    def __init__(self, banniere=b""):
        self.banniere = banniere
        self.fermee = False

    def settimeout(self, value):
        pass

    def recv(self, size):
        if isinstance(self.banniere, Exception):
            raise self.banniere
        return self.banniere[:size]

    def close(self):
        self.fermee = True


class TestHttps(unittest.TestCase):
    def test_origine_sni_et_certificat_avant_la_requete(self):
        journal = []
        connexions = []

        def connect(address, timeout=None):
            connexions.append(address)
            return FausseSocket()

        result = probe.https_get(
            "erp.example.test",
            connect_to="192.0.2.10",
            connect=connect,
            context=FauxContexte(journal),
            now=ssl.cert_time_to_seconds("Dec 22 00:00:00 2029 GMT"),
        )
        self.assertEqual([("192.0.2.10", 443)], connexions)
        self.assertEqual(("wrap", "erp.example.test"), journal[0])
        self.assertEqual("getpeercert", journal[1])
        self.assertEqual("sendall", journal[2][0])
        self.assertIn(b"HEAD / HTTP/1.1", journal[2][1])
        self.assertIn(b"Host: erp.example.test", journal[2][1])
        self.assertEqual(200, result.status)
        self.assertTrue(result.verified)
        self.assertEqual(10, result.days_left)
        self.assertEqual("2030-01-01T00:00:00+00:00", result.not_after)

    def test_certificat_invalide(self):
        erreur = ssl.SSLCertVerificationError("certificate verify failed")
        result = probe.https_get(
            "erp.example.test",
            connect=lambda a, timeout=None: FausseSocket(),
            context=FauxContexte([], erreur=erreur),
        )
        self.assertIs(False, result.verified)
        self.assertIsNone(result.status)
        self.assertTrue(result.error)

    def test_ne_repond_pas(self):
        def connect(address, timeout=None):
            raise socket.timeout("timed out")

        result = probe.https_get("erp.example.test", connect=connect)
        self.assertIsNone(result.status)
        self.assertEqual("timed out", result.error)


class TestTcp(unittest.TestCase):
    def etat(self, erreur=None, **kw):
        def connect(address, timeout=None):
            if erreur is not None:
                raise erreur
            return self.socket

        self.socket = FausseSocket(kw.pop("banniere", b""))
        return probe.tcp_check("192.0.2.10", 22, connect=connect, **kw)

    def test_etats(self):
        self.assertEqual("open", self.etat())
        self.assertTrue(self.socket.fermee)
        self.assertEqual("closed", self.etat(ConnectionRefusedError()))
        self.assertEqual(
            "rejected", self.etat(OSError(errno.EHOSTUNREACH, "no route"))
        )
        self.assertEqual(
            "error", self.etat(OSError(errno.ENETUNREACH, "unreachable"))
        )
        self.assertEqual("filtered", self.etat(socket.timeout()))
        self.assertEqual("error", self.etat(socket.gaierror(-2, "inconnu")))

    def test_banniere(self):
        self.assertEqual(
            "open", self.etat(banner=True, banniere=b"SSH-2.0-OpenSSH\r\n")
        )
        self.assertEqual(
            "not-ssh", self.etat(banner=True, banniere=b"HTTP/1.1 400")
        )
        self.assertEqual(
            "not-ssh", self.etat(banner=True, banniere=socket.timeout())
        )
        self.assertTrue(self.socket.fermee)


class TestSshEtAdresses(unittest.TestCase):
    def test_ssh_g(self):
        capture = FausseCapture(
            0,
            "user exemple\nhostname 192.0.2.10\nport 2222\n"
            "proxyjump none\nproxycommand none\n",
        )
        point = probe.ssh_endpoint("hote-demo", capture=capture)
        self.assertEqual(probe.SshEndpoint("192.0.2.10", 2222, None), point)
        self.assertEqual(
            ["ssh", "-G", "--", "hote-demo"], capture.appels[0]["argv"]
        )
        capture = FausseCapture(0, "hostname 10.0.0.5\nproxyjump bastion\n")
        point = probe.ssh_endpoint("hote-demo", 22, "exemple", capture=capture)
        self.assertEqual("proxyjump", point.via)
        self.assertEqual(
            ["ssh", "-G", "-p", "22", "-l", "exemple", "--", "hote-demo"],
            capture.appels[0]["argv"],
        )
        point = probe.ssh_endpoint(
            "hote-demo", 2200, capture=FausseCapture(255, "")
        )
        self.assertEqual(probe.SshEndpoint("hote-demo", 2200), point)

    def test_has_route(self):
        demandes = []

        def resolve(host, port, family, kind):
            demandes.append((host, family))
            if family == socket.AF_INET6:
                return [(family, kind, 6, "", ("2001:db8::7", 22, 0, 0))]
            return [(family, kind, 6, "", ("192.0.2.10", 22))]

        class FausseSocket:
            sans_route = set()

            def __init__(self, family, kind):
                # UDP : connect() lit la table de routage sans rien envoyer.
                demandes.append(("socket", kind))
                self.family = family

            def connect(self, address):
                if self.family in self.sans_route:
                    raise OSError(errno.ENETUNREACH, "Network unreachable")

            def close(self):
                pass

        self.assertTrue(
            probe.has_route(
                "[erp.example.test]",
                4,
                resolve=resolve,
                sock_factory=FausseSocket,
            )
        )
        self.assertEqual(
            [
                ("erp.example.test", socket.AF_INET),
                ("socket", socket.SOCK_DGRAM),
            ],
            demandes,
        )
        FausseSocket.sans_route = {socket.AF_INET}
        self.assertFalse(
            probe.has_route(
                "erp.example.test",
                4,
                resolve=resolve,
                sock_factory=FausseSocket,
            )
        )
        self.assertTrue(
            probe.has_route(
                "erp.example.test",
                6,
                resolve=resolve,
                sock_factory=FausseSocket,
            )
        )

        def introuvable(*_args):
            raise socket.gaierror("inconnu")

        self.assertFalse(
            probe.has_route("hote-demo", 4, resolve=introuvable)
        )

    def test_adresses_publiques(self):
        for privee in ("10.0.0.5", "100.64.0.9", "fd00::5", "127.0.0.1"):
            self.assertIs(False, probe.is_public_address(privee), privee)
        self.assertIs(True, probe.is_public_address("192.0.2.10"))
        self.assertIs(True, probe.is_public_address("[2001:db8::7]"))

        def resolve(name, port):
            return [(None, None, None, "", ("198.51.100.7", 0))]

        self.assertIs(
            True, probe.is_public_address("erp.example.test", resolve=resolve)
        )

        def melange(name, port):
            return [
                (None, None, None, "", ("198.51.100.7", 0)),
                (None, None, None, "", ("10.0.0.5", 0)),
            ]

        self.assertIs(
            False, probe.is_public_address("erp.example.test", resolve=melange)
        )

        def echec(name, port):
            raise socket.gaierror(-2, "inconnu")

        self.assertIsNone(
            probe.is_public_address("erp.example.test", resolve=echec)
        )

    def test_adresse_externe(self):
        direct = probe.SshEndpoint("192.0.2.10")
        address, items = probe.external_address(direct, None)
        self.assertEqual("192.0.2.10", address)
        self.assertEqual(probe.OK, items[0].status)
        rebond = probe.SshEndpoint("10.0.0.5", via="proxyjump")
        address, items = probe.external_address(rebond, "198.51.100.7")
        self.assertEqual("198.51.100.7", address)
        self.assertEqual(probe.WARN, items[0].status)
        self.assertIn("proxy jump", items[0].message.key)
        self.assertEqual({"address": "198.51.100.7"}, items[0].message.params)
        privee = probe.SshEndpoint("10.0.0.5")
        address, items = probe.external_address(privee, "198.51.100.7")
        self.assertIn("is private", items[0].message.key)
        address, items = probe.external_address(privee, "100.64.0.9")
        self.assertIsNone(address)
        self.assertEqual(
            "No public address to check: the SSH and Odoo checks are skipped",
            items[0].message.key,
        )
        address, items = probe.external_address(
            direct, None, local_public_ipv4="192.0.2.10"
        )
        self.assertEqual(
            ["external.address", "external.nat"], [i.key for i in items]
        )


class TestCheckExternal(unittest.TestCase):
    def https(self, resultats):
        appels = []

        def fake(domain, connect_to=None, now=None, **kw):
            appels.append((domain, connect_to))
            return resultats[(domain, connect_to)]

        return fake, appels

    def tcp(self, etats):
        appels = []

        def fake(host, port, banner=False, **kw):
            appels.append((host, port, banner))
            return etats.get((host, port), "closed")

        return fake, appels

    def test_tout_va_bien(self):
        https, _ = self.https(
            {
                ("erp.example.test", "192.0.2.10"): probe.HttpsResult(
                    status=200, verified=True, days_left=60
                )
            }
        )
        tcp, appels = self.tcp(
            {("192.0.2.10", 80): "open", ("192.0.2.10", 22): "open"}
        )
        report = probe.check_external(
            "192.0.2.10",
            domains=["erp.example.test", "*.example.test"],
            odoo_ports=[8069, 8072],
            https=https,
            tcp=tcp,
        )
        self.assertEqual(probe.OK, report.worst("external"))
        self.assertIn(("192.0.2.10", 22, True), appels)
        self.assertNotIn(
            "external.https.*.example.test", [i.key for i in report.items]
        )

    def test_bloquants_et_ipv6(self):
        https, _ = self.https(
            {
                ("erp.example.test", "192.0.2.10"): probe.HttpsResult(
                    status=200, verified=True, days_left=3
                ),
                ("erp.example.test", None): probe.HttpsResult(
                    status=522, verified=True
                ),
            }
        )
        tcp, _ = self.tcp(
            {
                ("192.0.2.10", 8069): "open",
                ("192.0.2.10", 22): "filtered",
                ("2001:db8::7", 8069): "open",
            }
        )
        report = probe.check_external(
            "192.0.2.10",
            domains=["erp.example.test"],
            odoo_ports=[8069],
            public_ipv6="2001:db8::7",
            proxied=["erp.example.test"],
            from_target=True,
            https=https,
            tcp=tcp,
        )
        self.assertEqual(
            probe.WARN, report.status("external.https.erp.example.test")
        )
        self.assertEqual(
            probe.BLOCK, report.status("external.edge.erp.example.test")
        )
        self.assertEqual(probe.BLOCK, report.status("external.odoo.8069"))
        self.assertEqual(probe.BLOCK, report.status("external.odoo6.8069"))
        self.assertEqual(probe.BLOCK, report.status("external.ssh"))
        self.assertEqual(probe.WARN, report.status("external.web.80"))
        self.assertEqual(probe.WARN, report.status("external.from_target"))
        self.assertEqual(probe.BLOCK, report.worst("external"))

    def test_sans_adresse(self):
        https, appels = self.https(
            {("erp.example.test", None): probe.HttpsResult(error="refused")}
        )
        tcp, tcp_appels = self.tcp({})
        report = probe.check_external(
            None,
            domains=["erp.example.test"],
            odoo_ports=[8069],
            https=https,
            tcp=tcp,
        )
        self.assertEqual([("erp.example.test", None)], appels)
        self.assertEqual([], tcp_appels)
        for key in ("external.ssh", "external.web.80", "external.odoo.8069"):
            self.assertEqual(probe.UNKNOWN, report.status(key), key)
        self.assertEqual(
            "{domain} does not answer on HTTPS: {reason}",
            report.get("external.https.erp.example.test").message.key,
        )

    def test_aucun_domaine_concret(self):
        report = probe.check_external(
            "192.0.2.10",
            domains=["*.example.test"],
            tcp=self.tcp({})[0],
        )
        self.assertEqual(probe.UNKNOWN, report.status("external.https"))


# --------------------------------------------------------------------------- #
# assess
# --------------------------------------------------------------------------- #
def reponses(**over):
    """Des réponses complètes d'un déploiement git sans nginx."""
    values = {
        "workspace": WS,
        "mode": "git",
        "odoo_version": "18.0",
        "image": "",
        "build_local": False,
        "git_url": "https://github.com/exemple/erplibre",
        "git_branch": "18.0",
        "install": True,
        "http": "8069",
        "longpolling": 8072,
        "xmlrpcs": "",
        "nginx": False,
        "domains": "",
        "list_db": False,
        "admin_passwd_set": False,
        "ssl_mode": "none",
        "cert_email": "",
        "cert_path": "",
        "key_path": "",
        "cf_source": "ini",
        "cf_ini": "/etc/letsencrypt/cloudflare.ini",
        "cf_kdbx": "cloudflare_api_token",
        "cf_env": "CLOUDFLARE_API_TOKEN",
        "dns_record": False,
        "dns_ipv4": "",
        "dns_ipv6": "",
        "fw": False,
        "fw_ssh_restrict": False,
        "fw_ssh_allow": "",
        "f2b": False,
        "tuning_error": None,
        "tuning_notes": [],
    }
    values.update(over)
    return values


def nginx_dns(**over):
    values = reponses(
        nginx=True,
        domains="erp.example.test",
        ssl_mode="certbot_dns",
        cert_email="admin@example.test",
        cf_source="env",
    )
    values.update(over)
    return values


def rapport(*items, target=CIBLE):
    report = probe.ProbeReport(target=target)
    for item in items:
        report.add(*item)
    return report


def messages(etat, quoi):
    return [m.key for m in getattr(etat, quoi)]


class TestAssessGeneral(unittest.TestCase):
    def test_complet_sans_rapport(self):
        checklist = probe.assess(reponses(), None, facts=faits())
        self.assertEqual(
            list(probe.SECTIONS), [s.section for s in checklist.sections]
        )
        self.assertEqual(
            [probe.COMPLETE] * 9, [s.state for s in checklist.sections]
        )
        self.assertFalse(checklist.blocked)
        self.assertFalse(checklist.get("ssl_dns").applicable)
        self.assertIn("➖ SSL / DNS", checklist.lines())
        json.dumps(checklist.to_dict())

    def test_valeurs_illisibles_ne_levent_pas(self):
        checklist = probe.assess(
            {"http": object(), "domains": 3, "tuning_notes": "x"}, None
        )
        self.assertTrue(checklist.sections)
        checklist = probe.assess(None, None)
        self.assertEqual(probe.MISSING, checklist.get("target").state)

    def test_bloque_puis_plan_bloque(self):
        checklist = probe.assess(reponses(http="abc"), None, facts=faits())
        self.assertEqual(probe.BLOCK, checklist.get("ports").state)
        self.assertEqual(
            ["Fix the blocking items first"],
            messages(checklist.get("plan"), "blocks"),
        )
        self.assertTrue(checklist.blocked)
        self.assertEqual(
            [
                Message(
                    "Invalid port for {role}: {port}",
                    {"role": "http", "port": "abc"},
                )
            ],
            checklist.blocking()[:1],
        )

    def test_manquants_comptes_dans_plan(self):
        checklist = probe.assess(
            reponses(workspace="", http=""), None, facts=faits()
        )
        plan_ = checklist.get("plan")
        self.assertEqual(probe.MISSING, plan_.state)
        self.assertEqual({"count": 2}, plan_.missing[0].params)
        self.assertEqual(2, checklist.missing_count())
        lignes = checklist.lines(lambda k: k)
        self.assertIn("📝 Target", lignes)
        self.assertIn("    📝 Workspace directory missing", lignes)

    def test_values_from_config(self):
        cfg = plan.DeployConfig(
            workspace=WS,
            mode="git",
            git_branch="18.0_s390x",
            nginx=True,
            domains=["erp.example.test"],
            ssl_mode="certbot_dns",
            cert_email="admin@example.test",
            cloudflare=certificate.CloudflareCredential(source="env"),
            firewall=firewall.FirewallConfig(ssh_allow=["203.0.113.0/24"]),
            fail2ban=fail2ban.Fail2banConfig(),
            admin_passwd=Secret("mot-de-passe-invente"),
        )
        values = probe.values_from_config(cfg)
        self.assertEqual(set(probe.ASSESS_KEYS), set(values))
        self.assertTrue(values["admin_passwd_set"])
        self.assertNotIn("mot-de-passe-invente", json.dumps(values))
        self.assertTrue(values["fw_ssh_restrict"])
        self.assertEqual(8069, values["http"])
        checklist = probe.assess(values, None, facts=faits())
        self.assertFalse(checklist.blocked)
        self.assertEqual(probe.COMPLETE, checklist.get("security").state)
        self.assertEqual(
            "env:CLOUDFLARE_API_TOKEN", probe.cf_token_source(values)
        )


class TestAssessCible(unittest.TestCase):
    def section(self, values=None, report=None, **kw):
        kw.setdefault("facts", faits())
        return probe.assess(values or reponses(), report, **kw).get("target")

    def test_workspace_manquant_et_invalide(self):
        self.assertEqual(
            ["Workspace directory missing"],
            messages(self.section(reponses(workspace="  ")), "missing"),
        )
        self.assertEqual(
            ["Invalid workspace path: {path}"],
            messages(self.section(reponses(workspace="/a b")), "blocks"),
        )

    def test_tilde_developpe(self):
        report = rapport(
            (
                "host",
                "host.disk",
                {"input": "~/erplibre_demo", "free_mb": 1},
                probe.BLOCK,
                Message(
                    "Not enough free disk space for {path}:"
                    " {free} MiB (at least {minimum} MiB)"
                ),
            ),
        )
        etat = self.section(reponses(workspace="~/erplibre_demo"), report)
        self.assertEqual(probe.BLOCK, etat.state)
        # HOME inconnu : le chemin brut se compare au chemin brut.
        etat = self.section(
            reponses(workspace="~/erplibre_demo"), report, facts=None
        )
        self.assertEqual(probe.BLOCK, etat.state)

    def test_disque_et_memoire(self):
        report = rapport(
            (
                "host",
                "host.disk",
                {"input": WS, "free_mb": 5000},
                probe.WARN,
                Message("Little free disk space for {path}: {free} MiB"),
            ),
            (
                "host",
                "host.ram_mb",
                1024,
                probe.WARN,
                Message("Little memory on the host: {ram} MiB"),
            ),
        )
        etat = self.section(report=report)
        self.assertEqual(
            [
                "Little free disk space for {path}: {free} MiB",
                "Little memory on the host: {ram} MiB",
            ],
            messages(etat, "warnings"),
        )

    def test_disque_perime(self):
        report = rapport(
            (
                "host",
                "host.disk",
                {"input": HOME + "/autre", "free_mb": 1},
                probe.BLOCK,
                Message("x"),
            ),
        )
        etat = self.section(report=report)
        self.assertEqual([], etat.blocks)
        self.assertEqual({"what": "workspace"}, etat.warnings[0].params)

    def test_deja_un_workspace(self):
        record = workspace.WorkspaceRecord(path=WS, mode="git")
        record.managed = False
        etat = self.section(records=[record])
        self.assertEqual(
            ["{path} is already a workspace: the plan reconfigures it"],
            messages(etat, "warnings"),
        )
        etat = self.section(records=[record], record=record)
        self.assertEqual([], etat.warnings)

    def test_hors_des_racines(self):
        racines = ["~/erplibre*", "~/git/erplibre*"]
        self.assertEqual([], self.section(roots=racines).warnings)
        etat = self.section(
            reponses(workspace=HOME + "/git/erplibre_demo"), roots=racines
        )
        self.assertEqual([], etat.warnings)
        etat = self.section(
            reponses(workspace=HOME + "/erplibre_demo/sous"), roots=racines
        )
        self.assertEqual([], etat.warnings)
        etat = self.section(reponses(workspace="/srv/erp/x"), roots=racines)
        self.assertEqual(
            [
                "{path} is outside the searched roots: later firewall and"
                " fail2ban runs will not see it"
            ],
            messages(etat, "warnings"),
        )
        # « * » ne traverse pas « / » : deux niveaux plus bas, hors racine.
        etat = self.section(
            reponses(workspace=HOME + "/erplibre_demo/a/b"), roots=racines
        )
        self.assertEqual(1, len(etat.warnings))


S390X = faits(arch="s390x")


class TestAssessMode(unittest.TestCase):
    TAGS = dockerhub.filter_tags(
        [dockerhub.Tag("1.6.0_odoo_18.0_abc1234", architectures=["amd64"])],
        arch="s390x",
    )

    def section(self, values, report=None, **kw):
        kw.setdefault("facts", faits())
        return probe.assess(values, report, **kw).get("mode")

    def test_version_et_image_manquantes(self):
        etat = self.section(reponses(mode="docker", odoo_version="", image=""))
        self.assertEqual(
            ["Odoo version missing", "Docker image missing"],
            messages(etat, "missing"),
        )

    def test_image_publiee_absente_pour_l_arch(self):
        etat = self.section(
            reponses(mode="docker", image="docker.io/technolibre/erplibre:1"),
            facts=S390X,
            tags=self.TAGS,
        )
        self.assertEqual(probe.BLOCK, etat.state)
        etat = self.section(
            reponses(mode="docker", image="registry.example.test/erp:1"),
            facts=S390X,
            tags=self.TAGS,
        )
        self.assertEqual(
            ["Check that the image {image} exists for {arch}"],
            messages(etat, "warnings"),
        )
        etat = self.section(
            reponses(mode="docker", build_local=True),
            facts=S390X,
            tags=self.TAGS,
        )
        self.assertEqual(
            [
                "Building the image on {arch} needs base images for that"
                " architecture"
            ],
            messages(etat, "warnings"),
        )

    def test_ni_docker_ni_podman(self):
        raw = probe.parse_host_probe(SORTIE_DEBIAN)
        report = rapport()
        for item in probe.host_items(raw, faits(), WS):
            report._put(item)
        etat = self.section(
            reponses(mode="docker", image="technolibre/erplibre:1"), report
        )
        self.assertEqual(
            ["Neither Docker nor Podman is installed on the host"],
            messages(etat, "warnings"),
        )

    def test_git_sur_s390x_sans_outils(self):
        raw = probe.parse_host_probe(SORTIE_S390X)
        report = rapport()
        for item in probe.host_items(
            raw, faits(arch="s390x", python3=None), WS
        ):
            report._put(item)
        etat = self.section(reponses(), report, facts=faits(arch="s390x"))
        cles = messages(etat, "warnings")
        self.assertIn("{tool} is not installed on the host", cles)
        self.assertIn(
            "No prebuilt wheels for {arch}: the install compiles, and needs"
            " {tools}: enable Install the system build dependencies in the"
            " Git clone tab",
            cles,
        )
        self.assertEqual(
            ["git", "python3"],
            [m.params["tool"] for m in etat.warnings if "tool" in m.params],
        )


def build_report(gcc=True, make=True, pyh=True):
    """Un rapport dont seul l'item host.build est rempli, par
    `_build_item` comme la sonde de l'hôte ; None : indéterminé."""
    flag = {True: "1", False: "0", None: "?"}
    item = probe._build_item(
        {"b_gcc": flag[gcc], "b_make": flag[make], "b_pyh": flag[pyh]}
    )
    report = rapport()
    report._put(item)
    return report


class TestAssessBuildTools(unittest.TestCase):
    """Outils de compilation absents en mode git : posés par le plan
    (make install_os) ou signalés avec la case à cocher."""

    INFO = "{tools} will be installed by the plan (make install_os)"
    S390X_WARN = (
        "No prebuilt wheels for {arch}: the install compiles, and needs"
        " {tools}: enable Install the system build dependencies in the"
        " Git clone tab"
    )
    WARN = (
        "The install compiles, and needs {tools}: enable Install the"
        " system build dependencies in the Git clone tab"
    )
    NO_WHEELS = (
        "No prebuilt wheels for {arch}: the install compiles, and needs"
        " {tools}"
    )

    def section(self, values, report, arch="amd64"):
        return probe.assess(values, report, facts=faits(arch=arch)).get("mode")

    def test_manquants_et_case_cochee_info_sans_avertissement(self):
        for arch in ("s390x", "amd64"):
            etat = self.section(
                reponses(install_os=True), build_report(pyh=False), arch
            )
            self.assertEqual([self.INFO], messages(etat, "infos"), arch)
            self.assertEqual([], messages(etat, "warnings"), arch)
            self.assertEqual("python3_headers", etat.infos[0].params["tools"])

    def test_manquants_case_decochee_s390x_sans_wheel(self):
        etat = self.section(
            reponses(install_os=False),
            build_report(gcc=False, pyh=False),
            "s390x",
        )
        self.assertEqual([self.S390X_WARN], messages(etat, "warnings"))
        self.assertEqual(
            {"arch": "s390x", "tools": "gcc, python3_headers"},
            etat.warnings[0].params,
        )
        self.assertEqual([], messages(etat, "infos"))

    def test_manquants_case_decochee_x86_64_message_generique(self):
        etat = self.section(reponses(), build_report(make=False), "amd64")
        self.assertEqual([self.WARN], messages(etat, "warnings"))
        self.assertEqual("make", etat.warnings[0].params["tools"])

    def test_tous_presents_rien(self):
        for install_os in (True, False):
            etat = self.section(
                reponses(install_os=install_os), build_report(), "s390x"
            )
            self.assertEqual([], messages(etat, "warnings"))
            self.assertEqual([], messages(etat, "infos"))

    def test_sonde_inconnue_rien(self):
        for report in (None, build_report(None, None, None)):
            etat = self.section(reponses(install_os=False), report, "s390x")
            self.assertEqual([], messages(etat, "warnings"))
            self.assertEqual([], messages(etat, "infos"))

    def test_sans_installation_seule_l_arch_sans_wheel_avertit(self):
        etat = self.section(
            reponses(install=False), build_report(pyh=False), "s390x"
        )
        self.assertEqual([self.NO_WHEELS], messages(etat, "warnings"))
        etat = self.section(
            reponses(install=False), build_report(pyh=False), "amd64"
        )
        self.assertEqual([], messages(etat, "warnings"))

    def test_hors_mode_git_rien(self):
        etat = self.section(
            reponses(mode="docker", image="technolibre/erplibre:1"),
            build_report(gcc=False),
        )
        self.assertNotIn(self.WARN, messages(etat, "warnings"))
        self.assertEqual([], messages(etat, "infos"))

    def test_valeurs_de_la_config(self):
        cfg = plan.DeployConfig(workspace=WS, mode="git")
        self.assertFalse(probe.values_from_config(cfg)["install_os"])
        cfg.install_os = True
        self.assertTrue(probe.values_from_config(cfg)["install_os"])
        self.assertIn("install_os", probe.ASSESS_KEYS)


class TestInstallOsDefault(unittest.TestCase):
    def test_regle(self):
        absent = {"gcc": True, "make": True, "python3_headers": False}
        present = {"gcc": True, "make": True, "python3_headers": True}
        partiel = {"gcc": True, "make": None, "python3_headers": True}
        self.assertTrue(probe.install_os_default(absent))
        self.assertFalse(probe.install_os_default(present))
        self.assertTrue(probe.install_os_default(partiel))
        self.assertTrue(probe.install_os_default(None))

    def test_outils_manquants(self):
        self.assertEqual(
            ["gcc", "python3_headers"],
            probe.missing_build_tools(
                {"python3_headers": False, "make": True, "gcc": False}
            ),
        )
        self.assertEqual([], probe.missing_build_tools(None))


class TestSondeDesOutilsDeCompilation(unittest.TestCase):
    """BUILD_PROBE_SCRIPT : les trois lignes b_* de la sonde de l'hôte,
    seules, par un aller-retour court."""

    class Runner:
        def __init__(self, out, rc=0):
            self.out, self.rc, self.calls = out, rc, []

        def capture(self, argv, **kw):
            self.calls.append((argv, kw))
            return self.rc, self.out

    def test_sortie_lue(self):
        runner = self.Runner("b_gcc=1\nb_make=1\nb_pyh=0\n")
        item = probe.probe_build_tools(runner)
        self.assertEqual(
            {"gcc": True, "make": True, "python3_headers": False}, item.value
        )
        self.assertEqual(probe.WARN, item.status)
        argv, kw = runner.calls[0]
        self.assertEqual(["sh", "-s"], argv)
        self.assertEqual(probe.BUILD_PROBE_SCRIPT, kw["stdin"])

    def test_cible_muette(self):
        item = probe.probe_build_tools(self.Runner("", rc=255))
        self.assertIsNone(item.value)
        self.assertEqual(probe.UNKNOWN, item.status)

    @unittest.skipUnless(shutil.which("sh"), "sh absent")
    def test_le_script_tourne_dans_sh(self):
        out = subprocess.run(
            ["sh", "-s"],
            input=probe.BUILD_PROBE_SCRIPT,
            capture_output=True,
            text=True,
            timeout=30,
        ).stdout
        raw = probe.parse_host_probe(out)
        for key in ("b_gcc", "b_make", "b_pyh"):
            self.assertIn(raw.get(key), ("0", "1", "?"), key)

    def test_meme_sonde_que_l_hote(self):
        self.assertIn(probe._BUILD_CHECKS, probe.HOST_PROBE_SCRIPT)
        self.assertEqual(1, probe.HOST_PROBE_SCRIPT.count('echo "b_pyh=1"'))
        for key in ("b_gcc", "b_make", "b_pyh"):
            self.assertIn(key + "=", probe.BUILD_PROBE_SCRIPT)


class TestAssessBranche(unittest.TestCase):
    URL = "https://github.com/exemple/erplibre"

    def section(self, values, report=None, **kw):
        kw.setdefault("facts", faits())
        return probe.assess(values, report, **kw).get("branch")

    def liste(self, names=("18.0", "18.0_s390x")):
        return (
            "branch",
            "branch.list",
            list(names),
            probe.OK,
            Message(
                "{count} branch(es) in {url}",
                {"count": len(names), "url": self.URL},
            ),
        )

    def test_non_applicable_en_docker(self):
        etat = self.section(reponses(mode="docker", image="x"))
        self.assertFalse(etat.applicable)
        self.assertEqual(probe.COMPLETE, etat.state)

    def test_url_manquante_et_liste_inconnue(self):
        etat = self.section(reponses(git_url=""))
        self.assertEqual(
            ["Git repository URL missing"], messages(etat, "missing")
        )
        report = rapport(
            (
                "branch",
                "branch.list",
                None,
                probe.UNKNOWN,
                Message(
                    "Cannot list the branches of {url}: {reason}",
                    {"url": self.URL, "reason": "timeout"},
                ),
            ),
        )
        etat = self.section(reponses(), report)
        self.assertEqual(
            ["Cannot list the branches of {url}: {reason}"],
            messages(etat, "warnings"),
        )

    def test_branche_inexistante(self):
        etat = self.section(
            reponses(git_branch="dev/demo"), rapport(self.liste())
        )
        self.assertEqual(
            ["Branch {branch} does not exist in {url}"],
            messages(etat, "blocks"),
        )
        # Une autre URL : la liste ne vaut plus.
        etat = self.section(
            reponses(git_branch="dev/demo", git_url="https://example.test/x"),
            rapport(self.liste()),
        )
        self.assertEqual([], etat.blocks)
        self.assertEqual("Git repository URL", etat.warnings[0].params["what"])

    def test_arch_dans_le_nom(self):
        report = rapport(self.liste())
        etat = self.section(reponses(), report, facts=S390X)
        self.assertEqual(
            ["Branch {branch} does not mention {arch}"],
            messages(etat, "warnings"),
        )
        etat = self.section(reponses(git_branch=""), report, facts=S390X)
        self.assertEqual(
            ["The default branch does not mention {arch}"],
            messages(etat, "warnings"),
        )
        etat = self.section(
            reponses(git_branch="18.0_s390x"), report, facts=S390X
        )
        self.assertEqual(probe.COMPLETE, etat.state)

    def test_versions_de_la_branche(self):
        report = rapport(
            self.liste(),
            (
                "versions",
                "versions.branch",
                {"branch": "18.0", "odoo": ["17.0"]},
                probe.OK,
            ),
        )
        etat = self.section(reponses(), report)
        self.assertEqual(
            ["Branch {branch} does not offer Odoo {version}"],
            messages(etat, "warnings"),
        )
        etat = self.section(reponses(git_branch="18.0_s390x"), report)
        self.assertEqual({"what": "branch"}, etat.warnings[0].params)

    def test_url_ssh_lue_d_ici(self):
        url = "git@example.test:exemple/erplibre.git"
        etat = self.section(reponses(git_url=url), rapport())
        self.assertEqual(
            [
                "The branch list was read from this machine: the host needs"
                " its own access to {url}"
            ],
            messages(etat, "warnings"),
        )
        etat = self.section(reponses(git_url=url), rapport(target="local"))
        self.assertEqual([], etat.warnings)

    def test_changement_de_branche_d_un_workspace(self):
        record = workspace.WorkspaceRecord(path=WS, mode="git")
        record.git_branch = "16.0"
        etat = self.section(reponses(), None, records=[record])
        self.assertEqual(
            ["{path} is on {current}: the plan switches it to {branch}"],
            messages(etat, "warnings"),
        )
        etat = self.section(reponses(install=False), None, record=record)
        self.assertEqual(
            ["Switching the branch of {path} needs the install step"],
            messages(etat, "blocks"),
        )


class TestAssessPorts(unittest.TestCase):
    def section(self, values, report=None, **kw):
        kw.setdefault("facts", faits(listening=[22]))
        return probe.assess(values, report, **kw).get("ports")

    def test_manquants_et_invalides(self):
        etat = self.section(reponses(http="", longpolling=None))
        self.assertEqual(
            ["HTTP port missing", "Longpolling port missing"],
            messages(etat, "missing"),
        )
        etat = self.section(reponses(http="70000", xmlrpcs="x"))
        self.assertEqual(2, len(etat.blocks))
        etat = self.section(reponses(http=8072))
        self.assertEqual(
            ["Port {port} is used twice ({first} and {second})"],
            messages(etat, "blocks"),
        )

    def test_texte_et_entier(self):
        self.assertEqual(
            probe.COMPLETE, self.section(reponses(http="8069")).state
        )
        self.assertEqual(
            probe.COMPLETE, self.section(reponses(http=8069)).state
        )

    def test_conflits(self):
        etat = self.section(reponses(), facts=faits(listening=[8069]))
        self.assertEqual(
            ["Port {port} ({role}) is already listening on the target"],
            messages(etat, "blocks"),
        )
        # Sans faits : les ports du rapport.
        report = rapport(("host", "host.ports", [8072], probe.OK))
        etat = self.section(reponses(), report, facts=None)
        self.assertEqual(1, len(etat.blocks))
        autre = workspace.WorkspaceRecord(
            path=HOME + "/erplibre_autre",
            ports={"http": 8069, "longpolling": 8073, "xmlrpcs": None},
        )
        etat = self.section(reponses(), records=[autre])
        self.assertEqual(
            ["Port {port} ({role}) is already declared by {path}"],
            messages(etat, "blocks"),
        )
        autre.managed = False
        self.assertEqual([], self.section(reponses(), records=[autre]).blocks)

    def test_ports_du_workspace_reconfigure(self):
        record = workspace.WorkspaceRecord(
            path=WS, ports={"http": 8069, "longpolling": 8072, "xmlrpcs": None}
        )
        etat = self.section(
            reponses(), facts=faits(listening=[8069, 8072]), record=record
        )
        self.assertEqual([], etat.blocks)


class TestAssessWorkersWeb(unittest.TestCase):
    def test_workers(self):
        etat = probe.assess(
            reponses(
                tuning_error=Message(
                    "Invalid number: {value}", {"value": "x"}
                ),
                tuning_notes=[Message("Few workers")],
            ),
            None,
        ).get("workers")
        self.assertEqual(["Invalid number: {value}"], messages(etat, "blocks"))
        self.assertEqual(["Few workers"], messages(etat, "warnings"))

    def test_web(self):
        etat = probe.assess(reponses(nginx=True), None).get("web")
        self.assertEqual(["Domain missing"], messages(etat, "missing"))
        etat = probe.assess(
            reponses(nginx=True, domains="pas un domaine"), None
        ).get("web")
        self.assertEqual(
            ["Invalid domain: {domain}"] * 3, messages(etat, "blocks")
        )
        report = rapport(
            (
                "host",
                "host.tool.nginx",
                None,
                probe.WARN,
                Message(
                    "{tool} is not installed on the host", {"tool": "nginx"}
                ),
            ),
        )
        etat = probe.assess(
            reponses(nginx=True, domains="erp.example.test", list_db=True),
            report,
        ).get("web")
        self.assertEqual(
            ["The database manager is open without a master password"],
            messages(etat, "warnings"),
        )
        self.assertEqual(
            ["nginx will be installed by the plan"], messages(etat, "infos")
        )
        etat = probe.assess(
            reponses(list_db=True, admin_passwd_set=True), None
        ).get("web")
        self.assertEqual([], etat.warnings)


class TestAssessSslDns(unittest.TestCase):
    def section(self, values, report=None, **kw):
        kw.setdefault("facts", faits())
        return probe.assess(values, report, **kw).get("ssl_dns")

    def jeton(
        self,
        status=probe.OK,
        found=True,
        message=None,
        source="env:CLOUDFLARE_API_TOKEN",
    ):
        return (
            "dns",
            "dns.token",
            {"input": source, "found": found, "active": None},
            status,
            message,
        )

    def record(self, status=probe.OK, message=None):
        return (
            "dns",
            "dns.record.erp.example.test",
            {"A": []},
            status,
            message,
        )

    def test_courriel_et_chemins(self):
        etat = self.section(nginx_dns(cert_email="", cf_source="ini"))
        self.assertIn("Certbot e-mail missing", messages(etat, "missing"))
        etat = self.section(nginx_dns(cert_email="pas-un-courriel"))
        self.assertEqual(["Invalid email: {email}"], messages(etat, "blocks"))
        etat = self.section(
            reponses(
                nginx=True, domains="erp.example.test", ssl_mode="existing"
            )
        )
        self.assertEqual(
            ["Certificate path missing", "Key path missing"],
            messages(etat, "missing"),
        )

    def test_jeton(self):
        absent = Message(
            "Cloudflare token not found in {source}",
            {"source": "env:CLOUDFLARE_API_TOKEN"},
        )
        etat = self.section(
            nginx_dns(),
            rapport(self.jeton(probe.UNKNOWN, False, absent)),
        )
        self.assertEqual(
            ["Cloudflare token not found in {source}"],
            messages(etat, "missing"),
        )
        rejete = Message("The Cloudflare token is rejected by Cloudflare")
        etat = self.section(
            nginx_dns(), rapport(self.jeton(probe.BLOCK, True, rejete))
        )
        self.assertEqual(probe.BLOCK, etat.state)
        panne = Message(
            "Cloudflare API unreachable: {reason}", {"reason": "x"}
        )
        etat = self.section(
            nginx_dns(),
            rapport(self.jeton(probe.UNKNOWN, True, panne), self.record()),
        )
        self.assertEqual(
            ["Cloudflare API unreachable: {reason}"],
            messages(etat, "warnings"),
        )

    def test_coffre_verrouille(self):
        report = rapport(
            self.jeton(
                probe.UNKNOWN,
                False,
                Message("Cloudflare token not found in {source}"),
                source="kdbx:cloudflare_api_token",
            ),
            (
                "keepass",
                "keepass.entry",
                {"found": None},
                probe.UNKNOWN,
                Message("The KeePass vault is locked"),
            ),
        )
        etat = self.section(nginx_dns(cf_source="kdbx"), report)
        self.assertEqual([], etat.missing)
        self.assertEqual(
            [
                "The KeePass vault is locked: the token will be asked in"
                " the terminal"
            ],
            messages(etat, "warnings"),
        )

    def test_source_perimee(self):
        etat = self.section(
            nginx_dns(cf_source="kdbx"),
            rapport(self.jeton(probe.BLOCK, True, Message("x"))),
        )
        self.assertEqual([], etat.blocks)
        self.assertEqual({"what": "token source"}, etat.warnings[0].params)

    def test_domaine_ajoute_apres_les_sondes(self):
        etat = self.section(
            nginx_dns(domains="erp.example.test, www.example.test"),
            rapport(self.jeton(), self.record()),
        )
        self.assertEqual({"what": "domains"}, etat.warnings[0].params)

    def test_ini(self):
        manque = Message("Cloudflare .ini file missing on the host: {path}")
        report = rapport(
            (
                "dns",
                "dns.ini",
                {"path": "/etc/letsencrypt/cloudflare.ini", "present": False},
                probe.WARN,
                manque,
            ),
        )
        etat = self.section(nginx_dns(cf_source="ini"), report)
        self.assertEqual(
            ["Cloudflare .ini file missing on the host: {path}"],
            messages(etat, "missing"),
        )
        etat = self.section(
            nginx_dns(cf_source="ini", cf_ini="/root/autre.ini"), report
        )
        self.assertEqual({"what": "Cloudflare .ini"}, etat.warnings[0].params)
        etat = self.section(
            nginx_dns(cf_source="ini", cf_token_set=True), report
        )
        self.assertEqual([], messages(etat, "missing"))
        self.assertEqual(
            ["The plan writes {path} (root, 600) with the typed token"],
            messages(etat, "infos"),
        )

    def test_zone_et_plugin(self):
        report = rapport(
            self.jeton(),
            (
                "dns",
                "dns.zone.erp.example.test",
                None,
                probe.BLOCK,
                Message("No Cloudflare zone for {name}"),
            ),
            (
                "host",
                "host.tool.certbot_dns_cloudflare",
                None,
                probe.WARN,
                Message("{tool} is not installed on the host"),
            ),
        )
        etat = self.section(
            nginx_dns(),
            report,
            facts=faits(certbot_timer=None, certbot_plugins=["nginx"]),
        )
        self.assertEqual(
            ["No Cloudflare zone for {name}"], messages(etat, "blocks")
        )
        self.assertEqual(
            ["The certbot {plugin} plugin will be installed by the plan"],
            messages(etat, "infos"),
        )
        self.assertIn(
            "No certbot renewal timer: certificates will not renew by"
            " themselves",
            messages(etat, "warnings"),
        )
        # Sans faits, l'item de la sonde reste un avertissement.
        etat = self.section(nginx_dns(), report, facts=None)
        self.assertIn(
            "The certbot dns-cloudflare plugin is not installed on the host",
            messages(etat, "warnings"),
        )

    def test_enregistrement_dns(self):
        sans_ip = rapport(
            self.jeton(),
            self.record(),
            ("dns", "dns.public_ipv4", None, probe.UNKNOWN),
        )
        etat = self.section(nginx_dns(dns_record=True), sans_ip)
        self.assertEqual(
            ["IPv4 address of the DNS record missing"],
            messages(etat, "missing"),
        )
        avec_ip = rapport(
            self.jeton(),
            self.record(),
            ("dns", "dns.public_ipv4", "192.0.2.10", probe.OK),
        )
        etat = self.section(nginx_dns(dns_record=True), avec_ip)
        self.assertEqual([], etat.missing)
        etat = self.section(
            nginx_dns(dns_record=True, dns_ipv4="198.51.100.7"), avec_ip
        )
        self.assertEqual(
            [
                "The DNS record points to {address}, the host's public"
                " address is {public}"
            ],
            messages(etat, "warnings"),
        )
        etat = self.section(nginx_dns(dns_record=True, dns_ipv4="x"), avec_ip)
        self.assertEqual(
            ["Invalid IP address: {value}"], messages(etat, "blocks")
        )
        etat = self.section(
            nginx_dns(dns_record=True),
            avec_ip,
            facts=faits(commands={"curl": False}),
        )
        self.assertIn(
            "curl is not installed on the host: the DNS record step needs it",
            messages(etat, "warnings"),
        )

    def test_avertissement_d_enregistrement_recopie(self):
        mauvais = Message("No DNS record for {name}")
        etat = self.section(
            nginx_dns(ssl_mode="certbot_nginx"),
            rapport(self.record(probe.WARN, mauvais)),
        )
        self.assertEqual(
            ["No DNS record for {name}"], messages(etat, "warnings")
        )


class TestAssessSecurite(unittest.TestCase):
    def section(self, values, report=None):
        return probe.assess(values, report, facts=faits()).get("security")

    def test_reseaux_ssh(self):
        etat = self.section(reponses(fw=True, fw_ssh_restrict=True))
        self.assertEqual(
            ["Networks allowed to reach SSH missing"],
            messages(etat, "missing"),
        )
        etat = self.section(
            reponses(
                fw=True,
                fw_ssh_restrict=True,
                fw_ssh_allow="203.0.113.0/24, nimporte",
            )
        )
        self.assertEqual(
            ["Invalid IP address or network: {value}"],
            messages(etat, "blocks"),
        )
        etat = self.section(
            reponses(
                fw=True,
                fw_ssh_restrict=True,
                fw_ssh_allow=["203.0.113.0/24", "192.0.2.10"],
            )
        )
        self.assertEqual(probe.COMPLETE, etat.state)

    def test_avertissements_de_l_hote(self):
        report = rapport(
            (
                "security",
                "security.firewall",
                {},
                probe.WARN,
                Message("No active firewall on the host"),
            ),
            (
                "security",
                "security.fail2ban",
                {},
                probe.WARN,
                Message("fail2ban is not running on the host"),
            ),
            (
                "security",
                "security.sshd",
                {},
                probe.WARN,
                Message("SSH accepts password logins"),
            ),
            (
                "security",
                "security.selinux",
                "enforcing",
                probe.WARN,
                Message("SELinux is enforcing"),
            ),
            (
                "security",
                "security.updates",
                "none",
                probe.WARN,
                Message("Automatic security updates are not enabled"),
            ),
        )
        etat = self.section(reponses(), report)
        self.assertEqual(
            [
                "No active firewall on the host: enable it in the Security"
                " tab",
                "fail2ban is not running on the host: enable it in the"
                " Security tab",
                "SSH accepts password logins",
                "Automatic security updates are not enabled",
            ],
            messages(etat, "warnings"),
        )
        etat = self.section(
            reponses(
                fw=True, f2b=True, nginx=True, domains="erp.example.test"
            ),
            report,
        )
        self.assertEqual(
            [
                "SSH accepts password logins",
                "SELinux is enforcing",
                "Automatic security updates are not enabled",
            ],
            messages(etat, "warnings"),
        )

    def test_pare_feu_inconnu_sans_avertissement(self):
        report = rapport(
            (
                "security",
                "security.firewall",
                None,
                probe.UNKNOWN,
                Message(
                    "Cannot tell whether the firewall is active without root"
                ),
            ),
        )
        self.assertEqual([], self.section(reponses(), report).warnings)


# --------------------------------------------------------------------------- #
# Corrections de revue : sondes qui ne lèvent pas, réglages lus juste
# --------------------------------------------------------------------------- #
class TestAssessInstallations(unittest.TestCase):
    """Ce qui manque sur l'hôte devient une info quand le plan l'installe,
    reste un avertissement qui dit où l'activer quand la réponse le
    refuse, et bloque quand aucun gestionnaire de paquets ne le peut."""

    SANS_NGINX = {"nginx": False, "certbot": False}

    def web(self, facts, **values):
        values.setdefault("nginx", True)
        values.setdefault("domains", "erp.example.test")
        return probe.assess(reponses(**values), None, facts=facts)

    def test_nginx_installe_par_le_plan(self):
        facts = faits(commands=self.SANS_NGINX, nginx_version=None)
        etat = self.web(facts).get("web")
        self.assertEqual(probe.COMPLETE, etat.state)
        self.assertEqual(
            ["nginx will be installed by the plan"], messages(etat, "infos")
        )
        self.assertEqual([], etat.warnings)

    def test_nginx_refuse_reste_un_avertissement(self):
        facts = faits(commands=self.SANS_NGINX, nginx_version=None)
        etat = self.web(facts, install_nginx=False).get("web")
        self.assertEqual(
            [
                "nginx is not installed on the host: enable Install nginx"
                " in the Web tab"
            ],
            messages(etat, "warnings"),
        )
        self.assertEqual([], etat.infos)

    def test_nginx_sans_gestionnaire_bloque(self):
        facts = faits(
            commands=self.SANS_NGINX, nginx_version=None, os_id="inconnu"
        )
        checklist = self.web(facts)
        etat = checklist.get("web")
        self.assertEqual(probe.BLOCK, etat.state)
        self.assertEqual({"tool": "nginx"}, etat.blocks[0].params)
        self.assertIn("install it on the host", etat.blocks[0].key)
        self.assertTrue(checklist.blocked)

    def test_sans_vhost_ni_nginx_present_aucun_message(self):
        facts = faits(commands=self.SANS_NGINX, nginx_version=None)
        etat = self.web(facts, nginx=False, domains="").get("web")
        self.assertEqual(
            ([], [], []), (etat.warnings, etat.infos, etat.blocks)
        )
        etat = self.web(faits()).get("web")
        self.assertEqual(([], []), (etat.warnings, etat.infos))

    def test_certbot_et_son_greffon(self):
        facts = faits(
            commands=self.SANS_NGINX,
            nginx_version=None,
            certbot_path=None,
            certbot_version=None,
            certbot_plugins=[],
            certbot_timer=None,
        )
        etat = self.web(
            facts, ssl_mode="certbot_nginx", cert_email="admin@example.test"
        ).get("ssl_dns")
        self.assertEqual(
            ["certbot and its {plugin} plugin will be installed by the plan"],
            messages(etat, "infos"),
        )
        self.assertEqual({"plugin": "nginx"}, etat.infos[0].params)
        # Le paquet Debian pose un minuteur que le plan active.
        self.assertEqual([], etat.warnings)
        facts.os_id = "inconnu"
        etat = self.web(
            facts, ssl_mode="certbot_nginx", cert_email="admin@example.test"
        ).get("ssl_dns")
        self.assertEqual(probe.BLOCK, etat.state)
        self.assertEqual(
            {"tool": "certbot certbot-nginx"}, etat.blocks[0].params
        )

    @staticmethod
    def securite(fw_value=None, f2b_value=None):
        items = []
        if fw_value is not None:
            items.append(
                (
                    "security",
                    "security.firewall",
                    fw_value,
                    probe.OK if fw_value.get("active") else probe.WARN,
                    Message("No active firewall on the host"),
                )
            )
        if f2b_value is not None:
            items.append(
                (
                    "security",
                    "security.fail2ban",
                    f2b_value,
                    probe.OK if f2b_value.get("running") else probe.WARN,
                    Message("fail2ban is not running on the host"),
                )
            )
        return rapport(*items)

    def section(self, report, facts=None, **values):
        return probe.assess(
            reponses(**values), report, facts=facts or faits()
        ).get("security")

    def test_pare_feu(self):
        absent = self.securite(
            {"backend": "ufw", "active": False, "tools": []}
        )
        etat = self.section(absent)
        self.assertEqual(
            ["No active firewall on the host: enable it in the Security tab"],
            messages(etat, "warnings"),
        )
        etat = self.section(absent, fw=True)
        self.assertEqual([], etat.warnings)
        self.assertEqual(
            ["{backend} will be installed and enabled by the plan"],
            messages(etat, "infos"),
        )
        self.assertEqual({"backend": "ufw"}, etat.infos[0].params)
        # L'outil forcé dans les réponses l'emporte sur celui de la sonde.
        etat = self.section(absent, fw=True, fw_backend="nftables")
        self.assertEqual({"backend": "nftables"}, etat.infos[0].params)
        inactif = self.securite(
            {"backend": "ufw", "active": False, "tools": ["ufw"]}
        )
        etat = self.section(inactif, fw=True)
        self.assertEqual(
            ["{backend} will be enabled by the plan"], messages(etat, "infos")
        )
        actif = self.securite(
            {"backend": "ufw", "active": True, "tools": ["ufw"]}
        )
        etat = self.section(actif, fw=True)
        self.assertEqual(([], []), (etat.warnings, etat.infos))

    def test_pare_feu_sans_gestionnaire_bloque(self):
        report = self.securite({"backend": None, "active": False, "tools": []})
        etat = self.section(report, faits(os_id="inconnu"), fw=True)
        self.assertEqual(
            [
                "No firewall tool on the host and none can be installed:"
                " install ufw, firewalld or nftables"
            ],
            messages(etat, "blocks"),
        )
        etat = self.section(report, faits(os_id="inconnu"))
        self.assertEqual([], etat.blocks)

    def test_fail2ban(self):
        absent = self.securite(
            f2b_value={"installed": False, "running": None, "jails": []}
        )
        etat = self.section(absent)
        self.assertEqual(
            [
                "fail2ban is not running on the host: enable it in the"
                " Security tab"
            ],
            messages(etat, "warnings"),
        )
        etat = self.section(absent, f2b=True)
        self.assertEqual(
            ["fail2ban will be installed and enabled by the plan"],
            messages(etat, "infos"),
        )
        arrete = self.securite(
            f2b_value={"installed": True, "running": False, "jails": []}
        )
        etat = self.section(arrete, f2b=True)
        self.assertEqual(
            ["fail2ban will be enabled by the plan"], messages(etat, "infos")
        )
        etat = self.section(absent, faits(os_id="inconnu"), f2b=True)
        self.assertEqual({"tool": "fail2ban"}, etat.blocks[0].params)

    def test_lignes_et_dict(self):
        facts = faits(commands=self.SANS_NGINX, nginx_version=None)
        checklist = self.web(facts, list_db=True)
        lines = checklist.lines()
        web = lines.index("🔶 Web")
        self.assertEqual(
            [
                "    🔶 The database manager is open without a master"
                " password",
                "    ✅ nginx will be installed by the plan",
            ],
            lines[web + 1 : web + 3],
        )
        section = checklist.to_dict()["sections"][probe.SECTIONS.index("web")]
        self.assertEqual(
            "nginx will be installed by the plan", section["infos"][0]["key"]
        )

    def test_valeurs_d_une_config(self):
        cfg = plan.DeployConfig(
            workspace=WS,
            nginx=True,
            install_nginx=False,
            firewall=firewall.FirewallConfig(backend="firewalld"),
        )
        values = probe.values_from_config(cfg)
        self.assertFalse(values["install_nginx"])
        self.assertEqual("firewalld", values["fw_backend"])
        values = probe.values_from_config(plan.DeployConfig(workspace=WS))
        self.assertTrue(values["install_nginx"])
        self.assertEqual("auto", values["fw_backend"])


class TestCloudflareReponseInvalide(unittest.TestCase):
    def test_une_reponse_qui_n_est_pas_du_http_devient_inconnue(self):
        def opener(request, timeout=None):
            raise http.client.BadStatusLine("pas du HTTP " + JETON)

        items = items_par_cle(
            probe.probe_cloudflare(
                Secret(JETON),
                source="env:CLOUDFLARE_API_TOKEN",
                domains=["erp.example.test"],
                opener=opener,
            )
        )
        self.assertEqual(probe.UNKNOWN, items["dns.token"].status)
        self.assertNotIn(JETON, items["dns.token"].line())

    def test_http_json_traite_une_reponse_tronquee_comme_muette(self):
        def opener(request, timeout=None):
            raise http.client.IncompleteRead(b"{", 10)

        with self.assertRaises(dns_record.CloudflareUnreachable):
            dns_record.http_json(
                "GET", dns_record.API + "/zones", Secret(JETON), opener=opener
            )


class TestCommandeSshDeGit(unittest.TestCase):
    URL = "git@example.test:depot/erplibre.git"

    def test_la_commande_de_l_appelant_garde_ses_options(self):
        capture = FausseCapture(0, LS_REMOTE)
        probe.list_branches(
            self.URL,
            capture=capture,
            environ={"GIT_SSH_COMMAND": "ssh -i /home/exemple/.ssh/cle"},
        )
        env = capture.appels[-1]["env"]
        self.assertTrue(
            env["GIT_SSH_COMMAND"].startswith("ssh -i /home/exemple/.ssh/cle")
        )
        self.assertIn("BatchMode=yes", env["GIT_SSH_COMMAND"])
        # La variable donnée suffit : core.sshCommand n'est pas lu.
        self.assertEqual(1, len(capture.appels))

    def test_core_sshcommand_est_repris_pour_une_url_git_at(self):
        appels = []

        def capture(argv, timeout=None, input=None, env=None, cwd=None):
            appels.append((argv, env))
            if argv[:2] == ["git", "config"]:
                return 0, "ssh -F /home/exemple/.ssh/demo_config\n"
            return 0, LS_REMOTE

        names, _reason = probe.list_branches(
            self.URL, capture=capture, environ={}
        )
        self.assertEqual(["18.0", "18.0_s390x", "dev/demo"], names)
        self.assertEqual(
            ["git", "config", "--get", "core.sshCommand"], appels[0][0]
        )
        commande = appels[1][1]["GIT_SSH_COMMAND"]
        self.assertTrue(commande.startswith("ssh -F /home/exemple/.ssh/"))
        self.assertIn("BatchMode=yes", commande)

    def test_https_ne_lit_pas_la_config(self):
        capture = FausseCapture(0, LS_REMOTE)
        probe.list_branches(
            "https://example.test/depot/erplibre", capture=capture, environ={}
        )
        self.assertEqual(1, len(capture.appels))
        self.assertTrue(
            capture.appels[0]["env"]["GIT_SSH_COMMAND"].startswith("ssh -o")
        )

    def test_chaque_raison_choisie_a_sa_cle(self):
        url = "https://example.test/x"
        self.assertEqual(
            "Cannot list the branches of {url}: invalid URL",
            probe.branch_list_message(url, "invalid URL").key,
        )
        self.assertEqual(
            "Cannot list the branches of {url}: no answer in time",
            probe.branch_list_message(url, "timeout").key,
        )
        autre = probe.branch_list_message(url, "fatal: refus")
        self.assertEqual("fatal: refus", autre.params["reason"])


class TestConfigDeSshd(unittest.TestCase):
    """SSHD_CONFIG_SCRIPT lancé par un vrai sh sur des fichiers écrits
    dans un répertoire temporaire ; `rd` y est un simple cat."""

    def lire(self, principal, inclus=None):
        dossier = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, dossier)
        os.mkdir(os.path.join(dossier, "sshd_config.d"))
        for nom, texte in (inclus or {}).items():
            with open(os.path.join(dossier, "sshd_config.d", nom), "w") as f:
                f.write(texte)
        chemin = os.path.join(dossier, "sshd_config")
        with open(chemin, "w") as f:
            f.write(principal.replace("@D", dossier))
        script = (
            'rd() { cat "$@" 2>/dev/null; }\n'
            + probe.SSHD_CONFIG_SCRIPT
            + 'inc "$1" | awk "$A"\n'
        )
        sortie = subprocess.run(
            ["sh", "-c", script, "sh", chemin],
            capture_output=True,
            text=True,
            timeout=10,
            check=True,
        ).stdout
        return dict(
            ligne.split("=", 1)
            for ligne in sortie.splitlines()
            if "=" in ligne
        )

    def test_un_match_d_un_drop_in_ne_cache_pas_le_fichier_principal(self):
        lu = self.lire(
            "Include @D/sshd_config.d/*.conf\n"
            "PasswordAuthentication no\n"
            "UsePAM yes\n",
            {"50-sftp.conf": "Match Group sftp\n  ChrootDirectory %h\n"},
        )
        self.assertEqual("no", lu["sshd_password"])
        self.assertEqual("yes", lu["sshd_pam"])

    def test_un_drop_in_non_inclus_n_est_pas_lu(self):
        lu = self.lire(
            "PasswordAuthentication no\n",
            {"10-mot-de-passe.conf": "PasswordAuthentication yes\n"},
        )
        self.assertEqual("no", lu["sshd_password"])

    def test_l_ordre_suit_l_include(self):
        inclus = {"10-a.conf": "PasswordAuthentication yes\n"}
        avant = self.lire(
            "PasswordAuthentication no\ninclude sshd_config.d/*.conf\n",
            inclus,
        )
        self.assertEqual("no", avant["sshd_password"])
        apres = self.lire(
            "  Include sshd_config.d/*.conf\nPasswordAuthentication no\n",
            inclus,
        )
        self.assertEqual("yes", apres["sshd_password"])

    def test_un_match_du_principal_arrete_la_lecture(self):
        lu = self.lire(
            "Match User demo\nPasswordAuthentication yes\n"
            "Include @D/sshd_config.d/*.conf\n",
            {"10-a.conf": "PermitRootLogin yes\n"},
        )
        self.assertNotIn("sshd_password", lu)
        self.assertNotIn("sshd_root", lu)


class TestHoteDivers(unittest.TestCase):
    def test_le_pictogramme_du_chassis_est_retire(self):
        raw = probe.parse_host_probe(
            "probe=1\nhctl=Chassis: vm \U0001f4bd\nhctl=Virtualization: kvm\n"
        )
        items = items_par_cle(probe.host_items(raw, faits(), WS))
        self.assertEqual("vm", items["host.system"].value["chassis"])

    def test_suse_connait_os_update_et_la_tache_yast(self):
        self.assertIn("os-update.timer", probe.HOST_PROBE_SCRIPT)
        self.assertIn("online_update", probe.HOST_PROBE_SCRIPT)
        for mecanisme in ("os-update", "online-update"):
            raw = probe.parse_host_probe("unattended=%s\n" % mecanisme)
            items = items_par_cle(
                probe.host_items(raw, faits(os_id="sles"), WS)
            )
            self.assertEqual(probe.OK, items["security.updates"].status)


class TestSshLocal(unittest.TestCase):
    def test_port_22_seulement_s_il_ecoute(self):
        self.assertEqual(22, probe.local_ssh_port(faits()))
        self.assertIsNone(probe.local_ssh_port(faits(listening=[80, 8069])))
        # Écoutes inconnues : 22, comme avant.
        sans_ss = faits(commands={"ss": False}, listening=[])
        self.assertEqual(22, probe.local_ssh_port(sans_ss))

    def test_sans_port_ssh_rien_ne_bloque(self):
        etats = []

        def tcp(host, port, banner=False, **kw):
            etats.append(port)
            return "closed" if port != 80 else "open"

        report = probe.check_external(
            "192.0.2.10", ssh_port=None, tcp=tcp, https=None
        )
        item = report.get("external.ssh")
        self.assertEqual(probe.UNKNOWN, item.status)
        self.assertNotIn(22, etats)
        self.assertNotEqual(probe.BLOCK, report.worst("external"))


class TestImageNonConfirmee(unittest.TestCase):
    def test_s390x_sans_etiquettes_avertit(self):
        for tags in (None, []):
            etat = probe.assess(
                reponses(
                    mode="docker", image="docker.io/technolibre/erplibre:18.0"
                ),
                None,
                facts=S390X,
                tags=tags,
            ).get("mode")
            self.assertEqual(
                [
                    "Cannot confirm a published Docker image for {arch}:"
                    " git clone is the safe choice"
                ],
                messages(etat, "warnings"),
            )

    def test_amd64_sans_etiquettes_ne_dit_rien(self):
        etat = probe.assess(
            reponses(mode="docker", image="docker.io/technolibre/erplibre:1"),
            None,
            facts=faits(),
            tags=[],
        ).get("mode")
        self.assertEqual([], messages(etat, "warnings"))


if __name__ == "__main__":
    unittest.main()
