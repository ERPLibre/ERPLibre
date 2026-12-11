#!/usr/bin/env python3
# © 2021-2026 TechnoLibre (http://www.technolibre.ca)
# License AGPL-3.0 or later (http://www.gnu.org/licenses/agpl)
"""Menu Proxmox VE : déployer et gérer des VM sur un hôte DISTANT.

Sorti de todo.py, qui passait 13 000 lignes. Toute la différence avec le menu
QEMU/KVM tient en une phrase : l'hyperviseur est ailleurs. On choisit donc
l'hôte, on le vérifie, et tout part par SSH — voir script/proxmox/README.md.

Mixin : ses méthodes vivent sur la classe TODO, elles peuvent donc appeler
librement les helpers généraux (self._is_yes, self.fill_help_info) et ceux du
menu QEMU (self._qemu_prompt_distro, self._qemu_install_erplibre_monitored),
qu'elles réutilisent volontairement plutôt que de les redire."""

import atexit
import contextlib
import functools
import json
import os
import re
import shlex
import shutil
import socket
import subprocess
import tempfile
import time
from concurrent.futures import ThreadPoolExecutor

import click

from script.posture import plan as posture_plan
from script.posture import spec as posture_spec
from script.remote import appliance_ssh, host_memory, host_probe
from script.setops import coexistence
from script.todo import (
    qemu_privilege,
    todo_journal,
    todo_prefs,
    vm_profiles,
)
from script.todo.deploy_form_lib import VM_LOGIN_READ_CMD, VM_USER_DEFAULT
from script.todo.qemu_privilege import virsh_argv
from script.todo.todo_couleur import retour
from script.todo.todo_i18n import t
from script.vm import backend as vm_backend

# La racine d'ERPLibre, deux niveaux au-dessus de ce fichier : c'est sous
# elle que se lisent le manifeste du moteur et le plan des écosystèmes.
RACINE_ERPLIBRE = os.path.normpath(
    os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "..")
)


class ProxmoxMenuMixin:
    """Menu Proxmox VE : déployer et gérer des VM sur un hôte DISTANT."""

    # ------------------------------------------------------------------ #
    # QEMU / KVM (libvirt) VM deployment
    # ------------------------------------------------------------------ #
    # ----------------------------------------------------------------- #
    # Proxmox VE : l'hyperviseur est AILLEURS
    # ----------------------------------------------------------------- #
    # Toute la différence avec QEMU/KVM tient là : ici on n'exécute rien sur
    # la machine locale. Il faut donc d'abord SAVOIR OÙ, et le retenir — sans
    # quoi chacune des dix-sept commandes reposerait la question.
    _PVE_PREF_KEY = "proxmox_host"
    # Le script qui transforme une Debian en hyperviseur. Autonome : il se
    # laisse exécuter par un tube, sans être copié d'abord.
    PVE_INSTALL_SCRIPT = "script/proxmox/install_proxmox.sh"
    # Plafond des ssh simultanés vers UN hôte Proxmox. sshd écarte au hasard
    # les connexions non encore authentifiées au-delà de 10 (MaxStartups
    # 10:30:100 par défaut d'OpenSSH), et un rebond « -J » en ouvre autant
    # vers lui : 4 laisse de la marge aux autres sessions de l'opérateur.
    _PVE_PARALLELE = 4

    def _pve_memoire(self):
        """La mémoire d'hôte de CETTE appliance, créée à la demande."""
        memoire = getattr(self, "_pve_memoire_cache", None)
        if memoire is None:
            memoire = host_memory.HostMemory(self._PVE_PREF_KEY, "PVE")
            self._pve_memoire_cache = memoire
        return memoire

    def _pve_host(self, ask=True):
        """Hôte Proxmox retenu, ou None. Demande au besoin.

        Le menu compte dix-sept entrées qui parlent toutes à la même machine :
        redemander l'hôte à chacune serait insupportable. Le choix reste
        affiché en tête du menu, et se change par son entrée dédiée.

        `_pve_host_cache` passe DEVANT la mémoire : c'est l'hôte de ce
        processus, que `_pve_host_pinned` pose le temps d'une recréation.
        Sans lui, les lectures de la création iraient à l'hôte mémorisé,
        qui peut être un autre hyperviseur.
        """
        epingle = getattr(self, "_pve_host_cache", None)
        if epingle:
            return epingle
        retenu = self._pve_memoire().get()
        if retenu:
            return retenu
        return self._pve_pick_host() if ask else None

    def _pve_forget_host(self):
        self._pve_host_cache = None
        self._pve_memoire().forget()

    def _pve_remember_host(self, host):
        self._pve_host_cache = host
        self._pve_memoire().remember(host)

    def _pve_label(self, host):
        """« compte@adresse (par rebond) — PVE 9.2 », en tête de menu."""
        return self._pve_memoire().label(host)

    def _pve_pick_host(self):
        """Choisit l'hôte Proxmox : VM locale, adresse, ou ~/.ssh/config."""
        print(f"\n{t('Which Proxmox host?')}")
        print(f"  [1] {t('From the local QEMU VMs')}")
        print(f"  [2] {t('Type an address')}")
        print(f"  [3] {t('From ~/.ssh/config')}")
        actuel = todo_prefs.get(self._PVE_PREF_KEY) or {}
        if actuel.get("target"):
            print(f"  [4] {t('Keep')} : {self._pve_label(actuel)}")
        choix = input(t("Choice: ")).strip()
        if choix == "4" and actuel.get("target"):
            self._pve_host_cache = actuel
            return actuel
        if choix == "1":
            host = self._pve_host_from_qemu()
        elif choix == "3":
            host = self._pve_host_from_ssh_config()
        elif choix == "2":
            host = self._pve_host_manual()
        else:
            print(t("Cancelled."))
            return None
        if not host:
            return None
        return self._pve_confirm_host(host)

    def _pve_host_manual(self):
        """Saisie libre. « root@ » par défaut : « qm » exige les privilèges."""
        brut = input(t("Address (user@host, default user root): ")).strip()
        if not brut:
            print(t("Cancelled."))
            return None
        cible = brut if "@" in brut else f"root@{brut}"
        jump = input(t("SSH jump host (blank = none): ")).strip()
        return {"target": cible, "jump": jump}

    def _pve_host_from_qemu(self):
        """Une VM Proxmox déployée ICI, prise dans la liste libvirt.

        C'est le cas du parc : on déploie une VM « proxmox » avec le menu
        QEMU/KVM, puis on déploie DEDANS. L'IP est celle du bail DHCP, pas une
        adresse à retaper.
        """
        noms = self._qemu_list_domains()
        if not noms:
            print(f"\n{t('No VM found.')}")
            return None
        print(f"\n{t('Local VMs:')}")
        ips = {}
        for i, nom in enumerate(noms, 1):
            ip = self._qemu_vm_ip_now(nom) or ""
            ips[nom] = ip
            etat = self._qemu_domstate(nom)
            print(f"  [{i}] {nom:<32} {ip or '-':<16} {etat}")
        sel = input(t("Selection (number): ")).strip()
        if not sel.isdigit() or not 1 <= int(sel) <= len(noms):
            print(t("Invalid selection!"))
            return None
        nom = noms[int(sel) - 1]
        ip = ips.get(nom)
        if not ip:
            print(f"  ⚠ {t('No IP for this VM: is it running?')}")
            return None
        return {"target": f"root@{ip}", "jump": "", "vm": nom}

    def _pve_host_from_ssh_config(self):
        """Un alias de ~/.ssh/config : il porte déjà utilisateur, port et
        ProxyJump — rien à redemander, et le rebond traverse."""
        entrees = self._ssh_config_entries(os.path.expanduser("~/.ssh/config"))
        if not entrees:
            print(f"\n{t('No SSH hosts found in ~/.ssh/config')}")
            return None
        choisi = self._pick_ssh_config_host(entrees, indent="  ")
        if not choisi:
            return None
        alias = choisi[0]
        # L'alias SEUL : ssh y lira l'utilisateur, le port et le ProxyJump.
        return {"target": alias, "jump": ""}

    def _pve_install_hint(self, host):
        """La commande qui poserait Proxmox VE sur cette machine.

        Le script du dépôt, poussé par le tube : il est autonome, donc
        « bash -s » suffit et il n'y a rien à copier d'abord."""
        return f"cat {self.PVE_INSTALL_SCRIPT} | ssh {host['target']} sudo bash -s"

    def _pve_add_hostkey(self, host):
        """Enregistre la clé d'hôte, après accord explicite.

        ssh-keyscan et non « StrictHostKeyChecking=no » : la clé est écrite
        UNE fois dans known_hosts, et toute substitution ultérieure sera
        détectée. Désactiver la vérification l'aurait masquée pour toujours.
        """
        cible = host["target"].split("@")[-1]
        # Un alias de ~/.ssh/config n'est pas un nom de machine : ssh seul sait
        # vers quoi il pointe.
        resolu = self._ssh_resolve(host["target"])
        nom = resolu.get("hostname") or cible
        port = resolu.get("port") or host.get("port") or "22"
        print(f"\n  ⚠ {t('SSH does not know this host key yet.')}")
        print(f"  {t('Would record:')} ssh-keyscan -p {port} {nom}")
        if not self._is_yes(input(f"  {t('Record it?')} (o/N) : ")):
            return False
        try:
            res = subprocess.run(
                ["ssh-keyscan", "-p", str(port), nom],
                capture_output=True,
                text=True,
                timeout=30,
            )
        except (OSError, subprocess.SubprocessError) as exc:
            print(f"  ✗ ssh-keyscan : {exc}")
            return False
        if res.returncode != 0 or not res.stdout.strip():
            print(f"  ✗ {t('No host key obtained.')}")
            return False
        chemin = os.path.expanduser("~/.ssh/known_hosts")
        os.makedirs(os.path.dirname(chemin), exist_ok=True)
        with open(chemin, "a", encoding="utf-8") as fh:
            fh.write(res.stdout if res.stdout.endswith("\n") else res.stdout + "\n")
        lignes = len(res.stdout.strip().splitlines())
        print(f"  ✓ {lignes} {t('key(s) recorded in ~/.ssh/known_hosts')}")
        return True

    def _pve_confirm_host(self, host):
        """Vérifie que c'en est un, et le retient. Sinon, dit ce qu'il a vu.

        « pveversion » est la preuve : une adresse saisie à la main peut être
        n'importe quelle machine, et sans ce contrôle la première commande
        « qm » échouerait sur un « command not found » qui n'explique rien.
        """
        from script.proxmox import proxmox_deploy as pve

        print(f"\n  {t('Checking')} {host['target']}…")
        verdict = host_probe.diagnose(
            host, "pveversion", pve.parse_pveversion, run=pve.run
        )
        if verdict.kind == host_probe.HOSTKEY:
            # Première connexion : ssh refuse un hôte dont il n'a pas la clé.
            # On ne DÉSACTIVE pas la vérification — un hyperviseur n'est pas
            # une VM jetable — on propose de l'enregistrer, une fois.
            if self._pve_add_hostkey(host):
                verdict = host_probe.diagnose(
                    host, "pveversion", pve.parse_pveversion, run=pve.run
                )
        if verdict.kind == host_probe.PRODUCT_ABSENT:
            print(f"  ✗ {t('Reachable, but Proxmox VE is not there:')}")
            print(
                f"    ssh {host['target']} : ok — pveversion : "
                f"{verdict.detail or t('absent')}"
            )
            print(f"  → {t('Install it:')}")
            print(f"    {self._pve_install_hint(host)}")
            print(f"  → {t('Or redeploy the VM with the hypervisor profile.')}")
            return None
        if verdict.kind in (host_probe.UNREACHABLE, host_probe.HOSTKEY):
            print(f"  ✗ {t('SSH does not get through:')}")
            print(f"    {verdict.detail or t('no answer')}")
            print(f"  → {t('Check the address, the SSH access and pveversion.')}")
            return None
        if verdict.kind == host_probe.NEEDS_ROOT:
            # « qm » exige les privilèges. La voie « VM QEMU locale » donne
            # l'accès d'erplibre, pas de root, et un sudo qui réclame un mot
            # de passe bloquerait chaque commande sur une invite invisible.
            print(f"  ✗ {t('qm needs root: no root, and sudo asks for a password.')}")
            print(f"  → {t('Connect as root@, or allow NOPASSWD sudo.')}")
            return None
        if verdict.sudo:
            print(f"  ✓ sudo")
        version = verdict.version
        host = dict(host, version=version, sudo=verdict.sudo)
        print(f"  ✓ Proxmox VE {version}")
        # Le noyau DÉCIDE de ce qui marche : sans le noyau Proxmox, ni module
        # bridge ni table NAT — donc aucun pont à créer et aucune VM à
        # démarrer. ifupdown2 peut alors répondre « Another instance of this
        # program is already running » au lieu de « Operation not
        # supported » : on le dit ici, une fois, plutôt que de laisser
        # chercher.
        noyau = pve.parse_kernel(verdict.raw)
        if noyau and "-pve" not in noyau:
            print(f"  ⚠ {t('Still on the distribution kernel:')} {noyau}")
            print(f"  → {t('Reboot the host: no bridge, no NAT until then.')}")
        self._pve_remember_host(host)
        return host

    # -- Exécution sur l'hôte ------------------------------------------ #
    def _pve_show(self, remote, timeout=120, quiet=False):
        """Exécute `remote` sur l'hôte Proxmox et montre ce qui a été lancé.

        La commande est AFFICHÉE avant sa sortie : c'est ce qui rend chaque
        étape rejouable à la main, et c'est ainsi que les pannes de ce module
        ont été diagnostiquées.
        """
        from script.proxmox import proxmox_deploy as pve

        host = self._pve_host()
        if not host:
            return 255, ""
        if not quiet:
            print(
                f"\n{t('Will execute:')} {self._pve_replay_line(remote, host)}"
            )
        code, out = pve.run(host, remote, timeout)
        if out.strip() and not quiet:
            print(out.rstrip())
        if code and not quiet:
            print(f"  ⚠ {t('exit code')} {code}")
        return code, out

    def _pve_print_command(self, host, remote):
        """Affiche « Will execute: » suivi de la commande ssh complète."""
        print(f"\n{t('Will execute:')} {self._pve_replay_line(remote, host)}")

    def _pve_replay_line(self, remote, host=None):
        """La ligne ssh que `run` lance pour `remote`, prête à copier.

        La forme RÉELLEMENT envoyée : enrobage sudo, rebond et port compris.
        Sans « -J », une ligne copiée rend « no route to host » — et c'est
        quand une étape échoue au milieu d'une réparation qu'on a besoin de
        la rejouer à la main. `host` absent, l'hôte retenu est relu sans
        rien demander ; sans hôte retenu, la commande distante seule.
        """
        from script.proxmox import proxmox_deploy as pve

        host = host or self._pve_host(ask=False)
        if not host:
            return remote
        argv = pve.ssh_argv(
            host, pve.wrap_privilege(remote, host.get("sudo") or "")
        )
        return " ".join(shlex.quote(a) for a in argv)

    def _pve_show_failure(self, remote, code, out):
        """Ce qu'une lecture faite en silence (quiet) n'a pas montré.

        La commande telle qu'envoyée, son code et les dernières lignes de
        sa sortie, erreur standard comprise : de quoi rejouer à la main un
        refus qui, sans eux, ne se diagnostique qu'en lisant le source. Un
        code 0 dit que la commande a abouti et que sa sortie ne se lit pas.
        Chaque ligne est bornée : un document JSON tient sur une seule.
        """
        print(f"  {t('Command:')} {self._pve_replay_line(remote)}")
        if code:
            print(f"  ⚠ {t('exit code')} {code}")
        else:
            print(f"  ⚠ {t('exit code 0, unreadable output')}")
        lignes = [l for l in (out or "").splitlines() if l.strip()]
        for ligne in lignes[-5:]:
            print(f"    {ligne[:200]}")

    # Ce que « --vga virtio-gl » exige de l'hôte : le chemin qui le prouve,
    # et le nom qui sert à le poser. Les noms sont ceux des paquets, car
    # c'est ce qu'un opérateur tape ; « noeud » n'en est pas un, le nœud de
    # rendu venant du matériel ou d'un GPU transmis.
    _PVE_GPU_PIECES = (
        ("/dev/dri/renderD*", "noeud"),
        ("/usr/lib/*/libvirglrenderer.so.*", "libvirglrenderer1"),
        ("/usr/lib/*/libGL.so.1", "libgl1"),
        ("/usr/lib/*/libEGL.so.1", "libegl1"),
    )

    def _pve_gpu_dispo(self):
        """Ce qui MANQUE à l'hôte Proxmox pour donner de la 3D à ses invités.

        Rend (possible, manque) : « manque » nomme les pièces absentes et
        vaut "" quand tout est là. Une case qui disparaît sans un mot ne se
        devine pas — le formulaire s'en sert pour DIRE pourquoi la 3D n'est
        pas offerte, et quoi installer.

        Une sonde qui n'aboutit pas rend (False, "") : on ne promet rien, et
        on n'accuse rien non plus. Le jeton « FIN » distingue une sonde qui a
        tout trouvé — donc muette — d'une sonde qui n'a pas tourné.

        Quatre pièces, et il les faut TOUTES. Un NŒUD DE RENDU
        (« /dev/dri/renderD* ») : un hôte sans GPU, ou lui-même virtualisé
        sans GPU transmis, n'en expose aucun. Puis les trois bibliothèques
        que Proxmox charge pour « --vga virtio-gl » : VIRGL, GL et EGL. Il
        les réclame nommément — « missing libraries for 'virtio-gl'
        detected! Please install 'libgl1' and 'libegl1' » — et refuse de
        démarrer la machine, une fois son disque écrit et sa configuration
        posée. La case promettrait alors une accélération que rien ne
        fournit, et le déploiement échouerait à la dernière étape.

        Un hôte peut en porter une sans l'autre : VIRGL et GL viennent avec
        d'autres paquets, EGL non.
        """
        sonde = "; ".join(
            f"ls {chemin} >/dev/null 2>&1 || echo {jeton}"
            for chemin, jeton in self._PVE_GPU_PIECES
        )
        code, sortie = self._pve_show(f"{sonde}; echo FIN", quiet=True)
        dites = [l.strip() for l in (sortie or "").splitlines() if l.strip()]
        if code or "FIN" not in dites:
            return False, ""
        manque = [jeton for _c, jeton in self._PVE_GPU_PIECES if jeton in dites]
        return (not manque), " ".join(manque)

    def _pve_vms(self):
        """[{vmid, name, status, …}] des VM de l'hôte ; None si « qm list »
        échoue.

        [] et None ne disent pas la même chose : [] est un hôte sans VM,
        None une liste qu'on n'a pas. Chaque appelant lit None et refuse
        d'agir — prise pour vide, elle rend tout disque orphelin, tout
        VMID libre et toute entrée ~/.ssh/config morte.
        """
        return self._pve_vms_read()[0]

    def _pve_vms_read(self):
        """(vms, lecture) : `vms` comme `_pve_vms`, et `lecture` le triplet
        (commande, code, sortie) de « qm list », qui dit POURQUOI la liste
        manque à qui doit le montrer."""
        from script.proxmox import proxmox_deploy as pve

        remote = "qm list"
        code, out = self._pve_show(remote, quiet=True)
        vms = pve.parse_qm_list(out) if code == 0 else None
        return vms, (remote, code, out)

    def _pve_pick_vm(self, titre="", multiple=False, vms=None, garde=None):
        """Choisit une VM de l'hôte (numéro de la liste, jamais le VMID à
        retaper). Renvoie un dict, une liste si `multiple`, ou None.

        `garde` dit ce que le geste fera de la VM, et décide de la
        coexistence avec Set-OPS. LE DÉFAUT EST LE PLUS STRICT : un geste
        neuf qui ne se déclare pas hérite du refus, jamais du silence. Une
        épreuve exige d'ailleurs que chaque appelant le déclare.

        `vms` réutilise une liste DÉJÀ affichée. Sans lui, l'appelant qui
        vient d'en montrer une en redemande une seconde : un aller-retour
        SSH de plus, et surtout une numérotation qui peut ne plus désigner
        les mêmes machines — une VM créée entre les deux décale tout ce qui
        la suit, et le numéro tapé porte alors sur la voisine.
        """
        garde = coexistence.REFUS if garde is None else garde
        vms = self._pve_vms() if vms is None else vms
        if vms is None:
            print(f"\n  ✗ {t('Unreadable VM list: « qm list » failed.')}")
            return [] if multiple else None
        if not vms:
            print(f"\n{t('No VM on this Proxmox host.')}")
            return [] if multiple else None
        print(f"\n{titre or t('VMs on this host:')}")
        for i, vm in enumerate(vms, 1):
            print(f"  [{i}] {vm['vmid']:<6} {vm['name']:<28} {vm['status']}")
        if multiple:
            print(f"  [all] {t('select all')}")
        brut = input(t("Selection (number): ")).strip()
        if multiple:
            if brut.lower() in ("all", "*"):
                return self._pve_permis(vms, garde)
            choisis = []
            for jeton in re.split(r"[\s,]+", brut):
                if jeton.isdigit() and 1 <= int(jeton) <= len(vms):
                    choisis.append(vms[int(jeton) - 1])
            return self._pve_permis(choisis, garde)
        if brut.isdigit() and 1 <= int(brut) <= len(vms):
            permis = self._pve_permis([vms[int(brut) - 1]], garde)
            return permis[0] if permis else None
        print(t("Invalid selection!"))
        return None

    def _pve_collisions(self):
        """Les VMID qu'un plan Set-OPS déclare et qu'une VM étrangère occupe.

        CE CONSTAT EST LE PLUS CHER DU MENU. Une flotte ne renomme pas ses
        machines pour contourner un VMID pris : on change l'INDEX de la
        flotte et on régénère — sauvegarder, raser, changer l'index,
        déployer, restaurer. Le dire AVANT un déploiement coûte une minute ;
        le découvrir pendant en coûte des heures.

        L'écran ne touche à rien : il lit le plan et la grappe, et se tait
        sur tout le reste.
        """
        print(
            f"\n🤖 {t('VMID collisions between the cluster and a Set-OPS plan')}"
        )
        armee, devis, invites = self._pve_maitrise()
        if not armee:
            print(f"  {t('Set-OPS is not set up here; nothing to compare.')}")
            return
        vues = coexistence.collisions(invites, devis)
        if vues is None:
            manque = (
                t("the plan") if devis is None else t("the cluster VM list")
            )
            print(
                f"  ✗ {t('{side} could not be read; no verdict').format(side=manque)}"
            )
            return
        if not vues:
            aucune = t(
                "no collision: {n} planned VMID(s) checked against the cluster"
            ).format(n=len(devis.proprietaire))
            print(f"  ✓ {aucune}")
            return
        print(f"\n  ⛔ {t('{n} collision(s):').format(n=len(vues))}")
        for vue in vues:
            occupant = vue.occupe_par or t("unnamed")
            pool = vue.pool_occupant or t("no pool")
            print(
                f"    {vue.vmid} — {t('planned for')} « {vue.nom_declare} »"
                f" ({vue.declare_par}), {t('held by')} « {occupant} »"
                f" ({pool})"
            )
        print(f"\n  {t('A fleet does not rename around a taken VMID.')}")
        print(f"  {t('Change the fleet index and regenerate:')}")
        for etape in (
            t("back up"),
            t("raze"),
            t("change the index"),
            t("deploy"),
            t("restore"),
        ):
            print(f"    - {etape}")
        print(f"  {t('Budget about two hours.')}")

    def _pve_dire_plan_illisible(self):
        """Refuse de créer parce que le plan des flottes ne se lit pas.

        Sans lui, le VMID choisi est un PARI sur ce que la flotte ne
        réclamera pas ; perdu, il se paie en heures et non en renommage.
        """
        print(f"\n  ⛔ {t('the Set-OPS plan could not be read')}")
        print(f"    {t('a VMID chosen blind may be one the fleet claims.')}")
        print(f"    {t('Nothing is created.')}")

    def _pve_devis(self):
        """(garde armée ?, devis des pools Set-OPS).

        Séparé de la lecture de grappe parce que le déploiement n'a besoin
        que du plan : lui imposer un aller-retour SSH de plus ne dirait rien
        de neuf.
        """
        from script.setops import ansible_env, engine, runner

        decl = engine.declaration(RACINE_ERPLIBRE)
        moteur = (
            os.path.join(RACINE_ERPLIBRE, decl.path)
            if decl is not None and decl.path
            else ""
        )
        if not moteur or not os.path.isdir(moteur):
            return False, None
        vu = runner.jouer(
            runner.cible(
                os.path.relpath(moteur, RACINE_ERPLIBRE),
                "devis-proxmox-pools",
                [("JSON", "1")],
            ),
            env=ansible_env.environnement(
                RACINE_ERPLIBRE, moteur, runner.base()
            ),
            cwd=RACINE_ERPLIBRE,
        )
        return True, (coexistence.lit_devis(vu.sortie) if vu.reussi else None)

    def _pve_reserves(self):
        """(garde armée ?, VMID qu'un plan Set-OPS réserve).

        Les réserves valent None quand le moteur est là mais que son plan ne
        se lit pas. Créer alors une VM revient à PARIER sur un VMID que la
        flotte réclamera peut-être, et ce pari-là se paie en heures : on ne
        renomme pas autour d'un VMID pris, on change l'index et on régénère.
        """
        armee, devis = self._pve_devis()
        if not armee:
            return False, frozenset()
        if devis is None:
            return True, None
        return True, frozenset(devis.proprietaire)

    def _pve_maitrise(self):
        """(garde armée ?, devis des pools, invités de la grappe).

        LA GARDE NE S'ARME QUE SI LE MOTEUR EST SUR CE POSTE. Sans Set-OPS,
        aucun objet n'a d'autre maître : refuser serait refuser pour
        personne, et fermerait le menu Proxmox de tous ceux qui n'utilisent
        pas le moteur. « Moteur présent, plan illisible » reste un refus —
        c'est le seul cas où l'appartenance ne se prouve pas.

        RIEN N'EST GARDÉ d'un écran à l'autre : l'état rendu est celui de
        l'instant. Un relevé mis de côté dirait « libre » d'une VM que le
        moteur vient de poser, et c'est quand les deux outils tournent en
        même temps que la garde compte.
        """
        from script.proxmox import proxmox_deploy as pve

        armee, devis = self._pve_devis()
        if not armee:
            return False, None, None
        code, sortie = self._pve_show(pve.cluster_vms_cmd(), quiet=True)
        bruts = pve.parse_cluster_guests(sortie) if code == 0 else None
        invites = (
            tuple(coexistence.Invite(*brut) for brut in bruts)
            if bruts is not None
            else None
        )
        return True, devis, invites

    def _pve_permis(self, choisis, garde):
        """Les VM choisies que la coexistence avec Set-OPS laisse toucher.

        Un invité du moteur est REFUSÉ au geste destructeur et fait RETAPER
        son nom au geste qui modifie : le palier suit le coût de l'erreur.
        Un état inconnu — moteur là, plan ou grappe illisibles — vaut refus :
        sans preuve d'appartenance, aucun geste.
        """
        if garde == coexistence.AUCUNE or not choisis:
            return choisis
        armee, devis, invites = self._pve_maitrise()
        if not armee:
            return choisis
        par_vmid = {i.vmid: i for i in (invites or ())}
        gardees = []
        for vm in choisis:
            vmid = vm.get("vmid")
            invite = par_vmid.get(vmid) or coexistence.Invite(
                vmid=vmid if isinstance(vmid, int) else -1,
                nom=(vm.get("name") or "").strip(),
                noeud="",
                pool="",
            )
            etat, maitre = (
                coexistence.etat(invite, devis)
                if invites is not None
                else (coexistence.INCONNU, "")
            )
            if etat == coexistence.LIBRE:
                gardees.append(vm)
            elif self._pve_dire_maitre(vm, etat, maitre, garde):
                gardees.append(vm)
        return gardees

    def _pve_dire_maitre(self, vm, etat, maitre, garde) -> bool:
        """Dit pourquoi cette VM n'est pas libre, et rend True si le geste
        peut tout de même partir.

        Le REFUS nomme le maître : un écran qui ferme sans dire par où
        passer envoie chercher la réponse ailleurs.
        """
        nom = (vm.get("name") or "").strip()
        ligne = f"{vm.get('vmid')} ({nom})" if nom else str(vm.get("vmid"))
        if etat == coexistence.INCONNU:
            raison = t("ownership could not be read")
        elif maitre:
            raison = t("administered by Set-OPS ({owner})").format(
                owner=maitre
            )
        else:
            raison = t("its VMID has the shape Set-OPS derives")
        print(f"\n  ⛔ {ligne} : {raison}")
        if garde == coexistence.REFUS:
            print(f"    {t('Set-OPS is its master; use the engine instead.')}")
            return False
        if not nom:
            print(f"    {t('no name to confirm with; refused')}")
            return False
        tape = input(
            t("Retype « {name} » to go on anyway: ").format(name=nom)
        ).strip()
        if tape != nom:
            print(f"    {t('Cancelled.')}")
            return False
        return True

    # -- Les commandes du menu ----------------------------------------- #
    def _pve_list(self):
        """« qm list », mis en tableau avec le total."""
        vms = self._pve_vms()
        if vms is None:
            print(f"\n  ✗ {t('Unreadable VM list: « qm list » failed.')}")
            return
        if not vms:
            print(f"\n{t('No VM on this Proxmox host.')}")
            return
        print(f"\n{'VMID':<7} {'Nom':<30} {'État':<10} {'RAM (Mo)':>9} {'Disque':>10}")
        print("─" * 70)
        for vm in vms:
            print(
                f"{vm['vmid']:<7} {vm['name'][:30]:<30} {vm['status']:<10}"
                f" {vm['mem']:>9} {vm['disk']:>10}"
            )
        actives = sum(1 for v in vms if v["status"] == "running")
        print(f"\n  {len(vms)} VM, {actives} {t('running')}")
        # Le pendant du sous-menu de QEMU/KVM : la liste est le bon endroit
        # pour agir sur ce qu'on vient de lire.
        print(f"\n  [1] {t('Change the state of one or more VMs')}")
        print(f"  [2] {t('Detail of one VM (uptime, CPU, memory)')}")
        choix = input(t("Choice (blank = back): ")).strip()
        if choix == "1":
            self._pve_change_state(vms)
        elif choix == "2":
            self._pve_detail(vms)

    def _pve_detail(self, vms=None):
        """Le détail d'UNE machine, là où la liste en résume cinq colonnes.

        Ici plutôt que dans le menu principal : le détail se demande sur une
        machine qu'on vient de voir, et un choix par numéro de liste évite de
        retaper un VMID — le retaper est ce qui fait agir sur la voisine.
        """
        from script.proxmox import proxmox_deploy as pve

        vm = self._pve_pick_vm(vms=vms, garde=coexistence.AUCUNE)
        if not vm:
            return
        self._pve_show(pve.status_cmd(vm["vmid"]))

    def _pve_change_state(self, vms=None):
        """Démarre, éteint ou change la RAM de VM de l'hôte, avec double
        validation.

        « shutdown » et non « stop » : on demande à l'invité de s'arrêter, ce
        qui laisse Odoo fermer ses connexions PostgreSQL. « stop » coupe le
        courant — il est offert en second, nommé pour ce qu'il est.

        Les quatre gestes passent la garde de coexistence (_pve_permis) avant
        d'agir : « stop » au palier REFUS, parce qu'il ne se rattrape pas ;
        « start », « shutdown » et le ballon au palier RETAPER. [4] change
        ensuite la RAM des VM restantes à chaud (_pve_balloon_live), sans la
        confirmation commune aux trois autres : chaque commande y est
        montrée et confirmée.
        """
        vms = vms if vms is not None else self._pve_vms()
        if vms is None:
            print(f"\n  ✗ {t('Unreadable VM list: « qm list » failed.')}")
            return
        if not vms:
            print(f"\n{t('No VM on this Proxmox host.')}")
            return
        print(f"\n{t('Available VMs:')}")
        for i, vm in enumerate(vms, 1):
            print(f"  [{i}] {vm['vmid']:<7} {vm['name'][:34]:<34} {vm['status']}")
        print(f"  [all] {t('select all')}")
        brut = input(t("Selection (numbers, or 'all'): ")).strip().lower()
        if not brut:
            print(t("Nothing selected."))
            return
        if brut in ("all", "*"):
            choisies = list(vms)
        else:
            # Par RANG, jamais par nom : deux VM du même hôte peuvent
            # porter le même nom (seul le VMID est unique sur Proxmox), et
            # cocher l'une éteignait les deux.
            rangs = self._parse_index_selection(
                brut, [str(i) for i in range(1, len(vms) + 1)]
            )
            voulus = {int(r) for r in rangs if str(r).isdigit()}
            choisies = [vm for i, vm in enumerate(vms, 1) if i in voulus]
        if not choisies:
            print(t("Nothing selected."))
            return
        print(
            f"\n  [1] {t('start')}   [2] {t('shutdown (clean)')}"
            f"   [3] {t('stop (pulls the plug)')}"
        )
        print(f"  [4] {t('Change RAM of a running VM (balloon)')}")
        geste = input(t("Choice: ")).strip()
        verbe = {"1": "start", "2": "shutdown", "3": "stop", "4": "balloon"}.get(geste)
        if not verbe:
            print(t("Cancelled."))
            return
        # LA GARDE DE COEXISTENCE PASSE ICI AUSSI. Cet écran a sa propre
        # sélection — « all » compris — et ne traverse pas le choisisseur :
        # sans cette ligne, couper le courant d'un invité que Set-OPS
        # administre se fait sans que rien ne le dise. Le palier suit le
        # geste : « stop » coupe le courant ; les autres, ballon compris,
        # se rattrapent. Elle précède donc aussi le ballon, qui réécrit
        # « memory » dans la configuration de l'invité.
        choisies = self._pve_permis(
            choisies,
            coexistence.REFUS if verbe == "stop" else coexistence.RETAPER,
        )
        if not choisies:
            print(t("Nothing selected."))
            return
        if verbe == "balloon":
            self._pve_balloon_live(choisies)
            return
        print(
            f"\n  {verbe} : "
            + ", ".join(f"{vm['name']} ({vm['vmid']})" for vm in choisies)
        )
        if not self._is_yes(input(t("Confirm? (y/N): "))):
            print(t("Cancelled."))
            return
        # Un ssh par VM, _PVE_PARALLELE à la fois : Proxmox verrouille
        # chaque VMID à part, et « qm shutdown » attend l'arrêt de l'invité,
        # si bien que l'attente totale est celle de la VM la plus lente.
        # L'hôte est résolu AVANT les fils, car _pve_host peut poser une
        # question ; les sorties, tamponnées, s'affichent dans l'ordre de la
        # sélection, chacune dès que sa VM et celles qui la précèdent ont
        # fini.
        host = self._pve_host()
        if not host:
            return
        commandes = [f"qm {verbe} {vm['vmid']}" for vm in choisies]
        for remote in commandes:
            self._pve_print_command(host, remote)
        with ThreadPoolExecutor(max_workers=self._PVE_PARALLELE) as pool:
            # Par _pve_show, muet : la commande vient d'être affichée, et
            # c'est le seul chemin par lequel une commande atteint l'hôte.
            resultats = pool.map(
                lambda remote: self._pve_show(remote, 300, quiet=True),
                commandes,
            )
            for vm, (code, out) in zip(choisies, resultats):
                if out.strip():
                    print(out.rstrip())
                if code:
                    print(f"  ⚠ {t('exit code')} {code}")
                marque = "✓" if code == 0 else "✗"
                print(f"  {marque} {vm['name']}")
        # L'état APRÈS : c'est la seule preuve que le geste a porté. Illisible,
        # il est dit tel, et non montré vide.
        apres, lecture = self._pve_vms_read()
        if apres is None:
            print(f"\n  ✗ {t('Unreadable VM list: « qm list » failed.')}")
            self._pve_show_failure(*lecture)
            return
        for vm in apres:
            if any(vm["vmid"] == c["vmid"] for c in choisies):
                print(f"    {vm['name']:<34} {vm['status']}")

    def _pve_run_all_shown(self, remotes, timeout=120, check=None):
        """Affiche TOUTES les commandes, demande un seul o/N, les lance.

        Le pendant Proxmox de _qemu_run_all_shown : chaque ligne montrée est
        celle qui part, enrobage sudo compris. Elles partent dans l'ordre, et
        la première qui échoue arrête la suite : la suivante supposait son
        effet. Échoue une commande qui rend un code non nul — il est affiché
        — ou dont `check(remote, code, sortie)` rend un texte non vide,
        affiché après « Command failed. ». `check` est appelé même après un
        code non nul : il peut y relire l'état que l'échec a laissé. Rend
        True si toutes ont réussi ; un refus ou un hôte absent rendent False
        sans rien lancer.
        """
        from script.proxmox import proxmox_deploy as pve

        host = self._pve_host()
        if not host or not remotes:
            return False
        for remote in remotes:
            self._pve_print_command(host, remote)
        if not self._is_yes(input(t("Apply these changes? (y/N): "))):
            print(t("Cancelled."))
            return False
        for remote in remotes:
            code, out = pve.run(host, remote, timeout)
            if out.strip():
                print(out.rstrip())
            if code:
                print(f"  ⚠ {t('exit code')} {code}")
            erreur = check(remote, code, out) if check else ""
            if erreur:
                print(f"  ⚠ {t('Command failed.')} {erreur}")
            if code or erreur:
                return False
        return True

    def _pve_balloon_actual(self, node, vmid):
        """Taille du ballon en Mio, None si illisible."""
        from script.proxmox import proxmox_deploy as pve

        code, out = self._pve_show(pve.balloon_status_cmd(node, vmid), quiet=True)
        return pve.balloon_actual_mib(out) if code == 0 else None

    def _pve_balloon_probe(self, node, vmid):
        """Une sonde du ballon -> (vue, horloge, MemAvailable en Mio).

        Un aller-retour ssh en lecture seule (balloon_probe_cmd) ; la vue
        vient de balloon_view. L'horloge est celle du nœud, celle d'ici si
        elle manque. Rend None quand l'état de la VM est illisible.
        """
        from script.proxmox import proxmox_deploy as pve
        from script.todo import qemu_hardware as hw

        code, out = self._pve_show(pve.balloon_probe_cmd(node, vmid), quiet=True)
        sonde = pve.parse_balloon_probe(out) if code == 0 else {}
        statut = sonde.get("status") or {}
        if not statut:
            return None
        return (
            pve.balloon_view(statut, sonde.get("config") or {}),
            sonde.get("now") or time.time(),
            hw.meminfo_available_mib(sonde.get("meminfo")),
        )

    def _pve_memory_check(self, node, vmid, memory_mib, code):
        """Relit « memory » en vigueur après memory_set_cmd ; '' s'il vaut
        `memory_mib` et que la commande a rendu 0, le texte de l'échec sinon.

        Une relecture illisible est dite telle quelle, jamais comparée. Avec
        un code 0, l'appel synchrone — que le plan n'envoie qu'à une VM dont
        la mémoire à chaud est en vigueur — a branché les modules, et ''
        laisse partir la suite : la cible du ballon, sans laquelle l'invité
        ne les verrait pas.

        Proxmox laisse EN ATTENTE la valeur qu'il n'a pas pu brancher — un
        refus, un module qui ne s'ajoute pas —, et la pose au prochain
        démarrage. Sur un échec, la valeur en attente est donc lue, montrée,
        et son annulation (memory_revert_cmd) proposée : o/N, jamais lancée
        sans un oui, et nommée sinon. Une relecture suit l'annulation.
        """
        from script.proxmox import proxmox_deploy as pve
        from script.todo import qemu_hardware as hw

        lu = self._pve_balloon_probe(node, vmid)
        en_vigueur = lu[0]["conf_mib"] if lu else 0
        if not en_vigueur:
            print(f"  ⚠ {t('the RAM max in effect could not be read again')}")
            if not code:
                return ""
        elif not code and en_vigueur == memory_mib:
            return ""
        else:
            print(
                f"  ⚠ {t('RAM max in effect:')} {hw.fmt_mib(en_vigueur)}"
                f" ({t('requested')} {hw.fmt_mib(memory_mib)})"
            )
        attente = self._pve_pending_memory(node, vmid)
        if attente:
            texte = t("Proxmox keeps this memory value pending, for the next start:")
            print(f"  ⚠ {texte} {hw.fmt_mib(attente)}")
            annuler = pve.memory_revert_cmd(node, vmid)
            if self._is_yes(
                input(f"  {t('Revert the pending memory value? (y/N): ')}")
            ):
                # La relecture qui suit dit si l'annulation a pris.
                self._pve_show(annuler, 60)
                if self._pve_pending_memory(node, vmid):
                    print(
                        f"  ⚠ {t('still pending at this reading; check with:')}"
                        f" qm pending {int(vmid)}"
                    )
            else:
                print(f"  {t('It stays pending; to drop it:')} {annuler}")
        return t("the RAM max did not reach the requested size")

    def _pve_plan_check(self, node, vmid, memory_mib, remote, code, out):
        """Le `check` de _pve_run_all_shown pour un plan de pve_memory_plan.

        Après memory_set_cmd de `memory_mib`, _pve_memory_check relit la
        config, code non nul compris. Après la cible du ballon, le texte
        d'erreur que le moniteur rend avec un code 0 (pve.monitor_error).
        """
        from script.proxmox import proxmox_deploy as pve

        if memory_mib and remote == pve.memory_set_cmd(node, vmid, memory_mib):
            return self._pve_memory_check(node, vmid, memory_mib, code)
        return "" if code else pve.monitor_error(out)

    def _pve_pending_memory(self, node, vmid):
        """« memory » en attente dans la config, en Mio ; 0 sans attente."""
        from script.proxmox import proxmox_deploy as pve

        code, out = self._pve_show(pve.pending_cmd(node, vmid), quiet=True)
        return pve.pending_memory_mib(out) if code == 0 else 0

    def _pve_balloon_live(self, vms):
        """Change la RAM de VM Proxmox ALLUMÉES : ballon virtio, et modules
        de mémoire branchés à chaud au-delà de la RAM max.

        Une sonde par VM (état, config en vigueur, horloge et MemAvailable du
        nœud) ; une VM que refuse pve_balloon_refusal — pvestatd qui la gère
        et réécrirait la cible toutes les 10 s, pas de ballon, pas de relevé
        de l'invité — est refusée AVANT la question de la taille, sauf si des
        modules s'y branchent et que pve_hotplug_refusal ne la refuse pas :
        la question est alors posée, et seule une hausse au-delà de la RAM
        max passe le plan. Après la taille, une seconde
        sonde : le plan (hw.pve_memory_plan) se juge sur elle. Ses commandes
        sont montrées ensemble, lancées dans l'ordre après un seul oui, et la
        première qui échoue arrête la suite ; une erreur que le moniteur rend
        avec un code 0 (pve.monitor_error) en est une. Après le changement de
        « memory », _pve_memory_check relit la config. Le ballon est enfin
        suivi jusqu'à la RAM visée, quand le plan en nomme une.

        La cible du ballon n'est pas écrite dans la config : au prochain
        démarrage, la VM repart à son minimum s'il existe, à sa RAM max
        sinon. Un « memory » changé, lui, reste.
        """
        from script.proxmox import proxmox_deploy as pve
        from script.todo import qemu_hardware as hw

        node = self._pve_node_name() or "localhost"
        for vm in vms:
            nom, vmid = vm["name"], vm["vmid"]
            print(f"\n── {nom} ({vmid}) ──")
            if vm.get("status") != "running":
                print(f"  ⚠ {t('Not running, RAM left untouched:')} {nom}")
                continue
            lu = self._pve_balloon_probe(node, vmid)
            if not lu:
                print(f"  ⚠ {t('Unreadable VM definition.')}")
                continue
            view, now, _dispo = lu
            print(f"  {hw.pve_ram_line(view)}")
            refus = hw.pve_balloon_refusal(view, vmid, now)
            if refus:
                print(f"  ⚠ {refus}")
                if not view["hotplug"] or hw.pve_hotplug_refusal(view, vmid, now):
                    continue
                texte = t(
                    "only a raise above the RAM max goes through, by memory hotplug"
                )
                print(f"  ⚠ {texte}")
            want = hw.parse_ram(input(f"  {t('New RAM (e.g. 6G):')} "))
            if not want:
                print(t("Cancelled."))
                continue
            # La réponse peut venir des minutes après la sonde : le plan se
            # juge sur une sonde RELUE, pour que la fraîcheur des compteurs
            # de l'invité et la MemAvailable du nœud soient celles du moment
            # où la commande part, comme le fait _qemu_balloon_live.
            lu = self._pve_balloon_probe(node, vmid)
            if not lu:
                print(f"  ⚠ {t('Unreadable VM definition.')}")
                continue
            view, now, dispo = lu
            plan = hw.pve_memory_plan(view, node, vmid, want, dispo, now)
            for warning in plan["warnings"]:
                print(f"  ⚠ {warning}")
            if not plan["ok"]:
                print(f"  ⚠ {plan['reason']}")
                continue
            print(f"  - {plan['what']}")
            verifier = functools.partial(
                self._pve_plan_check, node, vmid, plan["memory_mib"]
            )
            if not self._pve_run_all_shown(plan["cmds"], 120, verifier):
                continue
            if not plan["target_mib"]:
                continue
            self._qemu_balloon_follow(
                nom,
                plan["target_mib"],
                read_actual=lambda n=node, v=vmid: self._pve_balloon_actual(n, v),
            )

    def _pve_vm_ip(self):
        """Adresse d'une VM, par l'agent invité.

        Sans agent, Proxmox ne connaît PAS l'adresse de ses invités : il ne la
        distribue pas lui-même. Le dire vaut mieux qu'afficher « rien ».
        """
        vm = self._pve_pick_vm(garde=coexistence.AUCUNE)
        if not vm:
            return
        # _pve_guest_ip et non l'agent seul : il enchaîne agent PUIS voisinage
        # de l'hôte. L'image cloud Debian n'embarque pas qemu-guest-agent, et
        # cette entrée du menu répondait « aucune adresse » alors que « ip
        # neigh » la connaissait — deux chemins pour la même question, dont un
        # seul savait répondre.
        ip = self._pve_guest_ip(vm["vmid"], attente=20)
        if ip:
            print(f"\n  {vm['name']} : {ip}")
            hote = self._pve_host(ask=False) or {}
            compte = self._qemu_vm_user(
                vm["name"],
                {"target": hote.get("target"), "vmid": vm.get("vmid")},
            )
            print(f"  ssh {compte}@{ip}")
            return
        print(f"\n  ⚠ {t('No address for this VM.')}")
        print(f"  → {t('Is qemu-guest-agent installed and the VM started?')}")
        print(f"  → {t('A static address is visible right after creation.')}")

    def _pve_console(self):
        """Console série d'une VM. Demande un terminal : on passe donc par
        l'exécuteur du dépôt, qui en a un."""
        from script.proxmox import proxmox_deploy as pve

        vm = self._pve_pick_vm(garde=coexistence.AUCUNE)
        if not vm:
            return
        host = self._pve_host()
        if not host:
            return
        cmd = " ".join(
            shlex.quote(a)
            for a in pve.ssh_argv(
                host,
                pve.wrap_privilege(pve.console_cmd(vm["vmid"]), host.get("sudo") or ""),
                tty=True,
            )
        )
        print(f"\n  {t('Ctrl+O to quit the serial console.')}")
        print(f"\n{t('Will execute:')} {cmd}")
        self.execute.exec_command_live(cmd, source_erplibre=False)

    def _pve_resize(self):
        """Agrandit un disque. Proxmox REFUSE de rétrécir : on le dit avant."""
        from script.proxmox import proxmox_deploy as pve

        vm = self._pve_pick_vm(garde=coexistence.RETAPER)
        if not vm:
            return
        print(f"\n  ⚠ {t('Proxmox can only GROW a disk, never shrink it.')}")
        taille = input(t("Size (+10G to add, 40G for a target): ")).strip()
        if not re.match(r"^\+?\d+[MGT]$", taille):
            print(t("Invalid selection!"))
            return
        self._pve_show(pve.resize_cmd(vm["vmid"], taille))

    def _pve_delete(self):
        """Efface des VM, avec DOUBLE validation — « --purge » emporte les
        disques et les sauvegardes, il n'y a pas de retour."""
        from script.proxmox import proxmox_deploy as pve

        vms = self._pve_pick_vm(multiple=True, garde=coexistence.REFUS)
        if not vms:
            return
        noms = ", ".join(f"{v['vmid']} ({v['name']})" for v in vms)
        print(f"\n  ⚠ {t('This also destroys their disks and backups.')}")
        if not self._is_yes(input(f"{t('Apply:')} {noms} ? (o/N) : ")):
            print(t("Cancelled."))
            return
        if not self._is_yes(input(t("Confirm for real? (y/N): "))):
            print(t("Cancelled."))
            return
        # Chaque code est lu : le garde d'identité, une VM verrouillée ou un
        # hôte injoignable font échouer la suite, et l'écran ne dit détruite
        # que la VM dont la suite a rendu 0. Un délai dépassé laisse l'issue
        # inconnue : la suite peut tourner encore sur l'hôte.
        detruites, restees, inconnues = [], [], []
        for vm in vms:
            # Le nom PROUVE : il est en main depuis la liste, et c'est lui
            # qui empêche de détruire ce qui porte ce VMID maintenant. UN
            # seul appel, parce que le garde ne vaut que dans le shell qu'il
            # peut arrêter. Sans nom, rien ne part, et le bilan le compte.
            nom = (vm.get("name") or "").strip()
            if not nom:
                refus = f"{vm['vmid']} : {t('no identity proof; refused')}"
                print(f"  ⛔ {refus}")
                restees.append(refus)
                continue
            code, sortie = self._pve_show(
                pve.destroy_cmd(vm["vmid"], nom), timeout=300
            )
            ligne = f"{vm['vmid']} ({nom})"
            if pve.timed_out(code, sortie):
                inconnues.append(ligne)
            elif code:
                restees.append(f"{ligne} : {t('exit code')} {code}")
            else:
                detruites.append(ligne)
        if detruites:
            print(f"\n  ✓ {t('VMs destroyed:')}")
            for ligne in detruites:
                print(f"    {ligne}")
        if restees:
            print(f"\n  ✗ {t('VMs not destroyed:')}")
            for ligne in restees:
                print(f"    {ligne}")
        self._pve_report_unknown(inconnues, "qm list")

    def _pve_report_unknown(self, lignes, verification):
        """Section « issue inconnue » d'un bilan : ce dont le délai a expiré,
        puis `verification`, la commande qui dit où l'hôte en est. Muette
        quand `lignes` est vide."""
        if not lignes:
            return
        print(f"\n  ⚠ {t('Outcome unknown (timeout):')}")
        for ligne in lignes:
            print(f"    {ligne}")
        conseil = t(
            "The command may still be running on the host:"
            " check with « {cmd} »."
        )
        print(f"    {conseil.format(cmd=verification)}")

    def _pve_cleanup(self):
        """Volumes de disque qu'aucune VM de la GRAPPE ne réclame plus.

        Proxmox ne les efface pas de lui-même : une création interrompue ou un
        « destroy » sans « --purge » en laisse. On les liste et on demande.

        Les volumes viennent de tous les stockages d'images, partagés
        compris ; un stockage partagé porte aussi les disques des VM des
        autres nœuds, que « qm list » ne voit pas. La référence est donc la
        liste de la grappe, jointe à celle du nœud : une VM connue de l'une
        OU de l'autre garde ses volumes. Une des deux illisible, rien n'est
        offert — un volume n'est orphelin que si l'on SAIT qu'aucune VM ne
        le porte.

        Les volumes sont lus AVANT les VM : une VM créée entre les deux
        lectures figure dans la seconde, et son disque, absent de la
        première, n'est jamais pris pour orphelin.
        """
        from script.proxmox import proxmox_deploy as pve

        # Chaque refus montre la lecture qui manque : elles se font toutes
        # en silence, et un refus muet ne se diagnostique pas.
        sans_elle = t(
            "Without it, no volume can be shown to be orphaned:"
            " nothing is offered."
        )
        code, out = self._pve_show(pve.orphan_disks_cmd(), quiet=True)
        if code:
            print(f"\n  ✗ {t('Unreadable volume list.')}")
            print(f"  {sans_elle}")
            self._pve_show_failure(pve.orphan_disks_cmd(), code, out)
            return
        locales, lecture = self._pve_vms_read()
        if locales is None:
            print(f"\n  ✗ {t('Unreadable VM list: « qm list » failed.')}")
            print(f"  {sans_elle}")
            self._pve_show_failure(*lecture)
            return
        code_grappe, sortie = self._pve_show(pve.cluster_vms_cmd(), quiet=True)
        grappe = pve.parse_cluster_vmids(sortie) if code_grappe == 0 else None
        if grappe is None:
            print(f"\n  ✗ {t('Unreadable cluster VM list.')}")
            print(f"  {sans_elle}")
            self._pve_show_failure(pve.cluster_vms_cmd(), code_grappe, sortie)
            return
        # UN VMID QUE LE PLAN DÉCLARE RÉCLAME SES DISQUES, même sans VM en
        # face. Entre deux matérialisations — une flotte rasée qu'on va
        # redéployer, une VM en cours de migration — le disque existe sans
        # que la grappe porte encore la machine. Libéré, il emporte des
        # données que le moteur croit à lui.
        armee, reserves = self._pve_reserves()
        if armee and reserves is None:
            print(f"\n  ✗ {t('the Set-OPS plan could not be read')}")
            print(f"  {sans_elle}")
            return
        vmids = grappe | {v["vmid"] for v in locales} | set(reserves or ())
        orphelins = pve.parse_orphans(out, vmids)
        if not orphelins:
            print(f"\n  ✓ {t('Nothing orphaned.')}")
            return
        total = sum(t2 for _v, t2 in orphelins)
        print(f"\n{t('Orphan disks:')}")
        for volid, taille in orphelins:
            print(f"  {volid:<48} {taille / (1 << 30):>8.1f} Go")
        print(f"  {t('Total:')} {total / (1 << 30):.1f} Go")
        if not self._is_yes(input(f"{t('Free them?')} (o/N) : ")):
            print(t("Cancelled."))
            return
        # Chaque code est lu : un volume verrouillé ou un stockage à terre
        # fait échouer « pvesm free », et un rapport muet laisserait croire
        # la place rendue. Un délai dépassé n'est ni l'un ni l'autre.
        echecs, inconnus = [], []
        for volid, _taille in orphelins:
            code, sortie = self._pve_show(
                f"pvesm free {shlex.quote(volid)}", timeout=300
            )
            if pve.timed_out(code, sortie):
                inconnus.append(volid)
            elif code:
                echecs.append(volid)
        liberes = len(orphelins) - len(echecs) - len(inconnus)
        if liberes:
            print(f"\n  ✓ {t('Volumes freed:')} {liberes}")
        if echecs:
            print(f"\n  ✗ {t('Not freed:')}")
            for volid in echecs:
                print(f"    {volid}")
        stockages = sorted({v.split(":", 1)[0] for v in inconnus})
        self._pve_report_unknown(
            inconnus, "; ".join(f"pvesm list {s}" for s in stockages)
        )

    # -- USB : périphériques du nœud passés à une VM -------------------- #
    def _pve_usb_devices(self):
        """Périphériques USB passables du nœud, decks en tête (forme de
        proxmox_deploy.parse_hardware_usb), ou None quand pvesh échoue."""
        from script.proxmox import proxmox_deploy as pve

        code, out = self._pve_show(pve.usb_list_cmd(self._pve_node_name()), quiet=True)
        return None if code else pve.parse_hardware_usb(out)

    def _pve_usb_hostdev(self, valeur):
        """Sélecteurs « host= » à poser à la création d'une VM, d'après
        spec["usb_hostdev"].

        Une chaîne ou une liste de « VID:PID » / « bus-port » passe telle
        quelle ; un « bus.périphérique » se traduit en bus-port d'après les
        périphériques que pvesh lit sur le nœud. True désigne les Stream
        Deck branchés sur le nœud, lus par pvesh au moment de construire
        les commandes : chacun par VID:PID, ou par bus-port quand deux sont
        identiques. Toute autre valeur n'en donne aucun."""
        from script.proxmox import proxmox_deploy as pve

        if valeur is not True:
            choisis = pve.usb_hostdevs(valeur)
            if all(pve.usb_host_value(s) for s in choisis):
                return choisis
            # « bus.périphérique » (la forme libvirt quand deux decks sont
            # identiques) se traduit en bus-port d'après les périphériques
            # du nœud ; ce qui n'y correspond plus est écarté et nommé.
            devs = self._pve_usb_devices() or []
            hotes = []
            for s in choisis:
                hote = pve.usb_host_for(s, devs)
                if not hote:
                    avis = t("USB device not found on the Proxmox node:")
                    print(f"  ⚠ {avis} {s}")
                elif hote not in hotes:
                    hotes.append(hote)
            return hotes
        devs = self._pve_usb_devices() or []
        decks = [pve.usb_selector_for(d, devs) for d in devs if d["is_deck"]]
        if not decks:
            avis = t(
                "No Stream Deck plugged into the Proxmox node: the VM is"
                " created without one."
            )
            print(f"  ⚠ {avis}")
        return decks

    @staticmethod
    def _pve_spec_usb_hostdev(spec, vm):
        """spec["usb_hostdev"] pour la VM `vm` : la valeur de la spec pour
        la première VM graphique du parc (qemu_deploy.spec_usb_receiver),
        [] pour les autres. Un périphérique de l'hôte ne sert qu'à une VM en
        marche ; _qemu_spec_vm applique la même règle à la recréation."""
        from script.todo.qemu_deploy import spec_usb_receiver

        if vm.get("name") != spec_usb_receiver(spec, vm):
            return []
        return spec.get("usb_hostdev")

    def _pve_usb(self):
        """Périphériques USB du nœud Proxmox passés à une VM : voir,
        attacher, détacher.

        « qm set -usbN » écrit la configuration de la VM : pas de choix
        live/config comme avec libvirt, et le menu le dit avant tout.
        host=VID:PID suit le périphérique d'un rebranchement à l'autre, donc
        aucune règle udev n'est posée sur le nœud.

        Le choix de la VM ne passe pas la garde de coexistence : lire ses
        ports ne change rien. Chaque geste qui écrit la passe lui-même, au
        moment d'agir, puisque l'écran peut rester ouvert longtemps."""
        from script.proxmox import proxmox_deploy as pve

        vm = self._pve_pick_vm(garde=coexistence.AUCUNE)
        if not vm:
            return
        avis = t(
            "Proxmox USB attachments are always persistent: they are written"
            " to the VM configuration and follow a replug by VID:PID, without"
            " any udev rule."
        )
        print(f"\n  ℹ {avis}")
        while True:
            code, cfg = self._pve_show(f"qm config {int(vm['vmid'])}", quiet=True)
            if code:
                print(f"  ⚠ {t('exit code')} {code}")
                return
            ports = pve.parse_qm_config_usb(cfg)
            titre = t("USB ports of Proxmox VM")
            print(f"\n{titre} {vm['vmid']} ({vm['name']})")
            for n, valeur in sorted(ports.items()):
                print(f"  usb{n}: {valeur}")
            if not ports:
                print(f"  {t('No usbN port on this Proxmox VM.')}")
            print(f"\n  [1] {t('Attach a USB device of the Proxmox node')}")
            print(f"  [2] {t('Detach a USB device from this Proxmox VM')}")
            redir = t("Redirect a deck from this workstation (SPICE)")
            print(f"  [3] {redir}")
            print(f"  {retour()}")
            choix = input(t("Choice: ")).strip()
            if choix in ("0", ""):
                return
            if choix == "1":
                self._pve_usb_attach(vm, cfg)
            elif choix == "2":
                self._pve_usb_detach(vm, ports)
            elif choix == "3":
                self._pve_usb_spice(vm, cfg)
            else:
                print(t("Invalid selection!"))

    def _pve_usb_attach(self, vm, cfg):
        """Liste l'USB du nœud, fait choisir, prend le premier port usbN
        libre, montre la commande et l'exécute après confirmation. Un
        périphérique déjà présent dans la configuration n'est pas reposé."""
        from script.proxmox import proxmox_deploy as pve
        from script.todo import qemu_usb as qu

        if not self._pve_permis([vm], coexistence.RETAPER):
            return
        devs = self._pve_usb_devices()
        if devs is None:
            avis = t("Cannot list the USB devices of the Proxmox node.")
            print(f"  ⚠ {avis}")
            return
        if not devs:
            print(f"\n  {t('No USB device plugged into the Proxmox node.')}")
            return
        print(f"\n{t('USB devices of the Proxmox node:')}")
        for i, dev in enumerate(devs, 1):
            print(f"  [{i}] {dev['sysname'] or '-':<8} {qu.device_line(dev)}")
        brut = input(t("Selection (number): ")).strip()
        if not (brut.isdigit() and 1 <= int(brut) <= len(devs)):
            print(t("Invalid selection!"))
            return
        dev = devs[int(brut) - 1]
        selecteur = pve.usb_selector_for(dev, devs)
        ports = pve.parse_qm_config_usb(cfg)
        deja = pve.usb_slots_for(ports, selecteur)
        if deja:
            print(
                f"\n  ✓ {t('Already in this Proxmox VM:')} usb{deja[0]} ({selecteur})"
            )
            return
        hote = self._pve_host(ask=False) or {}
        total = pve.usb_slot_count(hote.get("version") or "")
        slot = pve.next_usb_slot(ports, total)
        if slot is None:
            print(
                f"  ⚠ {t('No free usbN port on this Proxmox VM:')}"
                f" usb0 … usb{total - 1}"
            )
            return
        if selecteur == dev["sysname"]:
            avis = t(
                "Two identical devices are plugged in: this one is pinned to"
                " its physical port, and a replug on another port is not"
                " followed."
            )
            print(f"\n  ℹ {avis}")
        if vm.get("status") == "running" and not pve.usb_hotplug(cfg):
            avis = t(
                "USB hotplug is off for this Proxmox VM: the device appears at"
                " its next start."
            )
            print(f"\n  ℹ {avis}")
        cmd = pve.usb_set_cmd(vm["vmid"], slot, selecteur)
        print(f"\n  {cmd}")
        if not self._is_yes(input(t("Confirm? (y/N): "))):
            print(t("Cancelled."))
            return
        code, _out = self._pve_show(cmd)
        if code == 0:
            print(f"  ✓ usb{slot}: {qu.device_label(dev)}")

    def _pve_usb_detach(self, vm, ports):
        """Fait choisir un port usbN de la VM et le retire de sa
        configuration, après confirmation."""
        from script.proxmox import proxmox_deploy as pve

        if not self._pve_permis([vm], coexistence.RETAPER):
            return
        if not ports:
            print(f"\n  {t('No usbN port on this Proxmox VM.')}")
            return
        rangs = sorted(ports)
        for i, n in enumerate(rangs, 1):
            print(f"  [{i}] usb{n}: {ports[n]}")
        brut = input(t("Selection (number): ")).strip()
        if not (brut.isdigit() and 1 <= int(brut) <= len(rangs)):
            print(t("Invalid selection!"))
            return
        cmd = pve.usb_del_cmd(vm["vmid"], rangs[int(brut) - 1])
        print(f"\n  {cmd}")
        if not self._is_yes(input(t("Confirm? (y/N): "))):
            print(t("Cancelled."))
            return
        # _pve_show dit lui-même un code de sortie non nul.
        self._pve_show(cmd)

    # -- SPICE : un deck de CE poste redirigé vers une VM --------------- #
    # Secondes laissées à remote-viewer pour lire le .vv, qu'il efface
    # lui-même (« delete-this-file ») ; passé ce délai le menu l'efface.
    _PVE_VV_WAIT = 10
    _PVE_VV_POLL = 0.5
    # Journal de remote-viewer ; vide : voir _pve_viewer_log.
    _PVE_VIEWER_LOG = ""

    def _pve_usb_spice(self, vm, cfg):
        """Redirige les Stream Deck de CE poste vers la VM par SPICE.

        Pose d'abord ce qui manque à la VM (affichage SPICE, un port
        « usbN: spice » par deck branché ici, au moins un) en un seul
        « qm set » confirmé, puis s'assure que la VM tourne avec : un
        changement d'affichage demande « qm reboot », proposé. Sans
        affichage local, la commande à lancer sur le poste est montrée.
        Sinon : accord demandé pour arrêter le service deck de ce poste,
        remote-viewer installé au besoin, tunnel ssh vers le proxy SPICE du
        nœud, billet lu par pvesh, puis seulement le service arrêté, .vv
        écrit en 0600 puis effacé, remote-viewer lancé avec le filtre qui
        redirige les decks d'office. Le service n'est donc arrêté qu'une
        fois tout le reste obtenu, et relancé si remote-viewer ne démarre
        pas."""
        from script.proxmox import proxmox_deploy as pve

        hote = self._pve_host(ask=False) or {}
        if not hote:
            return
        if not self._pve_permis([vm], coexistence.RETAPER):
            return
        display = os.environ.get("DISPLAY") or os.environ.get("WAYLAND_DISPLAY")
        decks = [d for d in (self._qemu_usb_host_devices() or []) if d["is_deck"]]
        if not decks:
            avis = t(
                "No Stream Deck plugged into this workstation: one plugged in"
                " later is redirected too."
            )
            print(f"\n  ℹ {avis}")
        total = pve.usb_slot_count(hote.get("version") or "")
        plan = pve.spice_plan(cfg, max(1, len(decks)), total)
        if plan["short"]:
            avis = t("Not enough free usbN ports for every deck; missing:")
            print(f"\n  ⚠ {avis} {plan['short']}")
            if not plan["have"] and not plan["slots"]:
                return
        cmd = pve.spice_set_cmd(vm["vmid"], plan)
        if cmd and not self._pve_spice_enable(vm, cfg, plan, cmd):
            return
        if not self._pve_spice_running(vm["vmid"]):
            return
        if not display:
            avis = t(
                "No display here: run this entry on the workstation where the"
                " deck is plugged in. It opens:"
            )
            print(f"\n  {avis}")
            print(f"    {shlex.join(pve.remote_viewer_argv('<file.vv>'))}")
            return
        arrete = False
        if decks:
            arrete = self._qemu_usb_deck_conflict()
            if arrete is None:
                return
        if not self._qemu_ensure_virt_viewer() or not shutil.which("remote-viewer"):
            print(f"  ⚠ {t('remote-viewer is missing (package virt-viewer).')}")
            return
        port = self._pve_spice_tunnel(hote)
        if port is None:
            return
        remote = pve.spiceproxy_cmd(self._pve_node_name(), vm["vmid"])
        # Montrée sans sa sortie : le billet porte un mot de passe.
        self._pve_print_command(hote, remote)
        code, out = self._pve_show(remote, quiet=True)
        data = pve.parse_spiceproxy(out) if code == 0 else {}
        if not data:
            print(f"  ⚠ {t('No SPICE ticket from the Proxmox node.')}")
            # Seules les lignes sans billet : un objet JSON mal lu porte
            # quand même le mot de passe.
            for ligne in pve.spiceproxy_noise(out)[-3:]:
                print(f"    {ligne}")
            return
        vv = pve.spice_vv_text(data, pve.spice_tunnel_proxy(port))
        if arrete:
            self._qemu_usb_exec(self._qemu_usb_service_cmd("stop"))
        if not self._pve_spice_launch(vv, display):
            if arrete:
                self._qemu_usb_exec(self._qemu_usb_service_cmd("start"))
            return
        if arrete:
            rappel = t("When the viewer is closed, restart the deck service:")
            print(f"  {rappel}")
            print(f"    {self._qemu_usb_service_cmd('start')}")

    def _pve_spice_enable(self, vm, cfg, plan, cmd):
        """Montre ce que `cmd` (spice_set_cmd) ajoute à la VM, rappelle
        qu'un changement d'affichage attend le démarrage suivant, et le
        lance après confirmation. Vrai quand il a réussi."""
        from script.proxmox import proxmox_deploy as pve

        print(f"\n{t('Missing for SPICE USB redirection:')}")
        if plan["vga"]:
            print(f"  ▶ vga: {pve.vga_type(cfg)} -> {pve.SPICE_VGA}")
        for n in plan["slots"]:
            print(f"  ▶ usb{n}: spice")
        if plan["vga"]:
            avis = t(
                "The display change takes effect at the next start of the VM"
                " (qm reboot, or stop and start), not at a reboot from inside"
                " the guest."
            )
            print(f"\n  ℹ {avis}")
        print(f"\n  {cmd}")
        if not self._is_yes(input(t("Confirm? (y/N): "))):
            print(t("Cancelled."))
            return False
        code, _out = self._pve_show(cmd)
        return code == 0

    def _pve_spice_running(self, vmid):
        """Vrai quand la VM `vmid` tourne avec la redirection SPICE en
        vigueur.

        L'état est relu (« qm status ») : la liste du menu a pu vieillir.
        En marche, la configuration en vigueur (sans l'attente) décide ;
        il lui manque la redirection : « qm reboot » est proposé, qui
        applique l'attente. Arrêtée : « qm start » est proposé. `vmid` vient
        de _pve_usb_spice, qui a déjà passé la garde de coexistence au même
        palier : la reposer ferait retaper le nom deux fois pour un geste."""
        from script.proxmox import proxmox_deploy as pve

        vmid = int(vmid)
        _c, etat = self._pve_show(f"qm status {vmid}", quiet=True)
        if re.search(r"^status:\s*running\b", etat or "", re.M):
            code, cur = self._pve_show(pve.config_current_cmd(vmid), quiet=True)
            if code == 0 and pve.spice_ready(cur):
                return True
            avis = t(
                "The running VM does not use SPICE redirection yet: it needs a restart."
            )
            print(f"\n  ⚠ {avis}")
            question = t("Restart the VM now (qm reboot)? (y/N): ")
            remote = f"qm reboot {vmid}"
        else:
            question = t("The VM is not running. Start it now? (y/N): ")
            remote = f"qm start {vmid}"
        if not self._is_yes(input(question)):
            print(t("Cancelled."))
            return False
        code, _out = self._pve_show(remote, timeout=600)
        return code == 0

    @staticmethod
    def _pve_free_port():
        """Port TCP libre sur la boucle locale de ce poste, choisi par le
        noyau."""
        with contextlib.closing(socket.socket(socket.AF_INET, socket.SOCK_STREAM)) as s:
            s.bind(("127.0.0.1", 0))
            return s.getsockname()[1]

    def _pve_spice_tunnel(self, hote):
        """Ouvre le tunnel de pve.spice_tunnel_argv vers le proxy SPICE du
        nœud ; rend le port local, ou None quand ssh échoue. ssh passe en
        arrière-plan de lui-même (« -f ») : aucun tube n'est tenu ouvert."""
        from script.proxmox import proxmox_deploy as pve

        port = self._pve_free_port()
        argv = pve.spice_tunnel_argv(hote, port)
        print(f"\n{t('Will execute:')} {shlex.join(argv)}")
        try:
            code = subprocess.run(
                argv,
                stdin=subprocess.DEVNULL,
                stdout=subprocess.DEVNULL,
                timeout=60,
            ).returncode
        except (OSError, subprocess.SubprocessError):
            code = None
        if code != 0:
            avis = t("The SSH tunnel to the SPICE proxy of the node did not open.")
            print(f"  ⚠ {avis}")
            return None
        return port

    def _pve_viewer_log(self):
        """Chemin du journal de remote-viewer : _PVE_VIEWER_LOG s'il est
        posé, sinon « erplibre/remote-viewer.log » sous $XDG_CACHE_HOME
        (~/.cache à défaut). Un dossier propre à l'utilisateur plutôt que
        /tmp partagé, où un autre compte pourrait créer le fichier avant
        lui."""
        if self._PVE_VIEWER_LOG:
            return self._PVE_VIEWER_LOG
        base = os.environ.get("XDG_CACHE_HOME") or os.path.expanduser("~/.cache")
        return os.path.join(base, "erplibre", "remote-viewer.log")

    @staticmethod
    def _pve_open_log(chemin):
        """Ouvre `chemin` en ajout, créé en 0600 dans un dossier créé en
        0700 au besoin. O_NOFOLLOW refuse un lien symbolique posé à sa
        place : l'ouverture lève OSError plutôt que d'écrire ailleurs."""
        os.makedirs(os.path.dirname(chemin), mode=0o700, exist_ok=True)
        fd = os.open(
            chemin,
            os.O_WRONLY | os.O_APPEND | os.O_CREAT | os.O_NOFOLLOW,
            0o600,
        )
        return os.fdopen(fd, "ab")

    @staticmethod
    def _pve_spice_forget(chemin):
        """Efface le .vv s'il existe encore."""
        with contextlib.suppress(OSError):
            os.unlink(chemin)

    def _pve_spice_launch(self, vv_text, display):
        """Écrit le .vv dans un fichier privé (mkstemp : 0600), lance
        remote-viewer détaché, puis efface le fichier dès que
        remote-viewer l'a lu, ou après _PVE_VV_WAIT secondes ; atexit
        l'efface aussi si le menu s'arrête avant. Vrai quand remote-viewer
        a démarré."""
        from script.proxmox import proxmox_deploy as pve

        journal = self._pve_viewer_log()
        fd, chemin = tempfile.mkstemp(prefix="erplibre-spice-", suffix=".vv")
        atexit.register(self._pve_spice_forget, chemin)
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as fh:
                fh.write(vv_text)
            argv = pve.remote_viewer_argv(chemin)
            print(f"\n  {t('Opening')} : {shlex.join(argv)}")
            with self._pve_open_log(journal) as log:
                subprocess.Popen(
                    argv,
                    stdin=subprocess.DEVNULL,
                    stdout=log,
                    stderr=log,
                    start_new_session=True,
                )
        except OSError as exc:
            print(f"  ⚠ {t('Could not start it:')} {exc}")
            self._pve_spice_forget(chemin)
            return False
        fin = time.monotonic() + self._PVE_VV_WAIT
        while os.path.exists(chemin) and time.monotonic() < fin:
            time.sleep(self._PVE_VV_POLL)
        self._pve_spice_forget(chemin)
        print(f"  {t('Window opening on your display')} ({display}).")
        print(f"  {t('Log:')} {journal}")
        print(f"  {t('Other devices: File > USB device selection.')}")
        return True

    def _pve_guest_ip(self, vmid, attente=120):
        """Adresse d'une VM Proxmox : agent invité, sinon voisinage de l'hôte.

        Deux voies parce qu'aucune ne suffit seule. L'agent est le plus sûr,
        mais l'image cloud Debian ne l'embarque pas. Le voisinage (« ip neigh »
        sur l'hôte) marche dès que la VM a émis un paquet — un bail DHCP suffit
        — et ne demande RIEN à l'invité.
        """
        from script.proxmox import proxmox_deploy as pve

        fin = time.time() + attente
        mac = ""
        while True:
            code, out = self._pve_show(pve.guest_ip_cmd(vmid), timeout=30, quiet=True)
            ips = pve.parse_guest_ips(out) if code == 0 else []
            if ips:
                return ips[0]
            if not mac:
                _c, cfg = self._pve_show(f"qm config {vmid}", timeout=30, quiet=True)
                mac = pve.mac_from_config(cfg)
            if mac:
                _c, neigh = self._pve_show("ip -4 neigh show", timeout=30, quiet=True)
                ip = pve.ip_from_neigh(neigh, mac)
                if ip:
                    return ip
            if time.time() >= fin:
                return ""
            time.sleep(5)

    def _pve_user_data(self, mod, distro, nom, cle_locale, user="", password_hash=""):
        """Le user-data du DÉPÔT pour une VM Proxmox, ou "".

        Le même que le chemin qemu envoie : un bloc « users: » explicite, avec
        le nom du compte, son shell, son sudo et ses clés. « --ciuser » et
        « --sshkeys » de Proxmox s'en remettent au compte par DÉFAUT de
        l'image, et une image qui en déclare un autre les ignore — c'est le
        cas de NixOS, dont le cloud.cfg nomme « nixos » : la VM démarre avec
        ce compte-là, sans la clé, donc injoignable.

        Rend "" quand la clé publique est illisible : mieux vaut retomber sur
        la forme d'avant, qui pose au moins un compte, que d'écrire un
        user-data sans aucun moyen d'entrer.

        `user` : le compte ; vide, VM_USER_DEFAULT. `password_hash` : son
        empreinte SHA-512 crypt. Vide, le compte n'a pas de mot de passe et
        n'ouvre que par la clé : ni GDM ni xrdp ne l'acceptent alors.
        """
        try:
            with open(os.path.expanduser(cle_locale), encoding="utf-8") as fh:
                cle = fh.read().strip()
        except OSError as exc:
            print(f"  ⚠ {t('SSH key unreadable:')} {exc}")
            return ""
        if not cle:
            return ""
        args = mod.build_parser().parse_args(
            [
                "--distro",
                distro,
                "--hostname",
                nom,
                "--user",
                user or VM_USER_DEFAULT,
            ]
        )
        return mod.build_cloud_config(args, password_hash or None, [cle])

    def _pve_push_key(self, chemin_local):
        """Recopie la clé publique SUR l'hôte : « qm set --sshkeys » attend un
        FICHIER là-bas, pas une clé en ligne."""
        try:
            with open(os.path.expanduser(chemin_local), encoding="utf-8") as fh:
                cle = fh.read().strip()
        except OSError as exc:
            print(f"  ⚠ {t('SSH key unreadable:')} {exc}")
            return ""
        distant = "/root/.ssh/erplibre-deploy.pub"
        code, _out = self._pve_show(
            f"mkdir -p /root/.ssh && printf '%s\\n' {shlex.quote(cle)} > {distant}",
            quiet=True,
        )
        return distant if code == 0 else ""

    def _pve_uplink(self):
        """Interface qui porte la route par défaut, ou '' — la sortie du NAT.

        Sans elle, le pont interne existe mais ses VM ne voient pas Internet.
        """
        _c, sortie = self._pve_show("ip -o -4 route show default", quiet=True)
        parts = (sortie or "").split()
        return parts[parts.index("dev") + 1] if "dev" in parts else ""

    def _pve_cluster_state(self, host):
        """L'état du cluster, LU UNE FOIS, plus ce qu'on peut en faire.

        Rend (etat, quoi) où `quoi` vaut "" (rien à proposer), "hosts" (le
        résolveur est en cause, une réécriture est justifiée) ou "unites" (le
        nom résout déjà, seules les unités sont à terre).

        Séparer les deux décisions, et non les fondre dans une garde unique :
        interrompue après la réécriture de /etc/hosts, la réparation laissait
        un hôte à un « systemctl start » de fonctionner — et la garde d'avant,
        qui sortait dès que « routables » était non vide, refusait alors de le
        finir. L'outil savait exactement quoi faire et s'y refusait
        définitivement.
        """
        from script.proxmox import proxmox_deploy as pve

        _c, out = pve.run(host, pve.CLUSTER_CHECK_CMD, 40)
        etat = pve.parse_cluster_check(out)
        if not etat["lu"] or etat["monte"]:
            return etat, ""
        return etat, ("unites" if etat["routables"] else "hosts")

    def _pve_cluster_reason(self, host, etat=None, quoi=None):
        """Pourquoi il n'y a AUCUN stockage. Liste vide si tout va bien.

        « Il manque le stockage » est un symptôme, pas une cause : « pvesm »
        ne parle qu'à travers /etc/pve, monté par pmxcfs. pmxcfs à terre, la
        liste est vide et l'écran s'arrête sur le symptôme — le défaut est
        trois étages plus bas, et il a fallu lire un journal pour le trouver.

        `etat`/`quoi` viennent de `_pve_cluster_state` quand l'appelant l'a
        déjà interrogé : une seule sonde, et surtout un seul verdict. Sondé
        deux fois, on annonçait une réparation que la seconde lecture
        refusait ensuite d'offrir — une promesse suivie de rien.
        """
        if etat is None:
            etat, quoi = self._pve_cluster_state(host)
        if not etat["lu"]:
            return [f"⚠ {t('The cluster probe did not answer: cause unknown.')}"]
        if etat["monte"]:
            return []
        lignes = [
            f"✗ {t('pve-cluster is down: /etc/pve is not mounted.')}",
            f"  {t('Without it pvesm answers nothing, hence no storage.')}",
        ]
        if quoi == "hosts":
            lignes += [
                f"  {t('The hostname only resolves to')}"
                f" {' '.join(etat['adresses']) or '?'}"
                f" — {t('pmxcfs needs a routable address.')}",
                f"  {t('cloud-init rewrites /etc/hosts at every boot.')}",
            ]
        else:
            # Le nom résout déjà : le résolveur n'est PAS en cause, et le dire
            # évite d'envoyer réécrire un fichier système pour rien.
            lignes.append(
                f"  {t('The hostname resolves fine: only the units are down.')}"
            )
        # La promesse UNIQUEMENT si l'offre suivra. Sinon on disait « cet écran
        # peut le réparer » puis plus rien du tout.
        lignes.append(f"→ {t('This screen can repair it (see below).')}")
        return lignes

    def _pve_depth(self, host):
        """À quel étage d'imbrication se trouve cet hôte. 1 = machine réelle.

        Comptée sur la chaîne de ProxyJump : un rebond par étage. C'est nous
        qui écrivons ces entrées, donc la mesure est exacte pour notre parc.
        """
        from script.proxmox import nesting

        return nesting.depth_from_jumps(self._ssh_jump_depth(host.get("target") or ""))

    def _pve_depth_note(self, host, cpu):
        """(cpu borné, lignes à dire). Ce que la profondeur impose.

        La capacité de l'HÔTE ne dit pas ce qu'une VM imbriquée supporte : sur
        un hôte au troisième étage ou plus profond, un invité LARGE ne démarre
        jamais — son processeur virtuel reste figé au même point, sans lire un
        octet de plus — là où deux vCPU démarrent. C'est le nombre de vCPU de
        l'invité qui compte, et non leur part des cœurs de l'hôte : il n'est
        pas absurde pour la machine, il l'est pour sa profondeur.

        Un seul levier, le vCPU : la même VM gèle au MÊME point quelle que
        soit sa mémoire, donc rogner la mémoire ne gagnerait rien et priverait
        l'étage suivant.
        """
        from script.proxmox import nesting

        profondeur = self._pve_depth(host)
        borne, _ram, raison = nesting.capped_for_depth(profondeur, cpu, 0)
        if profondeur <= nesting.PROFONDEUR_SURE:
            return cpu, []
        lignes = [
            f"⚠ {t('Nesting level')} {profondeur} —"
            f" {t('vendors document two, not more.')}",
            f"  {t('Measured at level 4: 36x slower, then a frozen kernel.')}",
        ]
        if raison:
            lignes.append(f"  {t('vCPU capped to')} {borne}")
        return borne, lignes

    def _pve_ssh_ip(self, host):
        """Adresse par laquelle NOTRE ssh atteint l'hôte, ou "".

        Lue SANS privilège, exprès : « sudo » remet l'environnement à zéro et
        efface $SSH_CONNECTION. Cette lecture n'a besoin d'aucun droit.
        """
        from script.proxmox import proxmox_deploy as pve

        _c, out = pve.run(dict(host, sudo=""), 'printf %s "$SSH_CONNECTION"', 20)
        return pve.ssh_server_ip(out)

    def _pve_restart_units(self, remonte):
        """Relance les unités et rend (pivot_ok, lignes_de_cause).

        `remonte` : /etc/pve était absent, donc les dépendants qui SEMBLENT
        actifs parlaient à un pmxcfs mort. Leur état actif ne prouve rien sur
        leur lien à pmxcfs — le même raisonnement qui impose un « restart » à
        pve-cluster vaut pour eux, et sans cela la GUI répondait
        « communication failure » après un ✓.

        La sortie de chaque unité est LUE. pve-cluster est le pivot : les
        trois suivantes le requièrent, donc s'il échoue, poursuivre ne produit
        que soixante lignes de journal après la vraie cause.
        """
        from script.proxmox import proxmox_deploy as pve

        for unite in pve.PVE_UNITS:
            _c, out = self._pve_show(
                pve.pve_unit_cmd(unite, remonte=remonte), timeout=200
            )
            texte = pve.strip_ssh_noise(out)
            if f"KO {unite}" in texte or f"SKIP {unite}" in texte:
                if unite == "pve-cluster":
                    lignes = [
                        ligne for ligne in texte.strip().splitlines() if ligne.strip()
                    ]
                    return False, lignes[-8:]
        return True, []

    def _pve_offer_cluster_fix(self, host, etat=None, quoi=None):
        """Propose de remettre pmxcfs debout, et le fait. Rend True si /etc/pve
        est monté à la sortie.

        Le pendant de `_pve_offer_bridge`, et pour la même raison : le terminal
        est encore à nous, donc c'est ICI qu'on peut poser la question et
        montrer ce qu'on exécute.

        Pourquoi le faire au lieu de conseiller : le conseil était « rejouer
        install_proxmox.sh sur l'hôte », et il ne pouvait PAS marcher. La VM
        clone le dépôt distant, donc sa copie du script est celle du distant —
        c'est-à-dire, tant que le correctif n'est pas poussé, celle qui ne
        corrige rien. Trois hôtes de suite sont tombés dessus.
        """
        from script.proxmox import proxmox_deploy as pve

        if etat is None:
            etat, quoi = self._pve_cluster_state(host)
        if not quoi:
            return bool(etat["monte"])
        print(f"\n  {t('Repair it from here?')}")
        if quoi == "hosts":
            print(f"  [1] {t('freeze cloud-init, fix /etc/hosts, restart pmxcfs')}")
        else:
            print(f"  [1] {t('restart pmxcfs only (the address is fine)')}")
        print(f"  [0] {t('leave it alone')}")
        if input(t("Choice: ")).strip() != "1":
            return False
        if quoi == "hosts":
            ip = self._pve_ssh_ip(host)
            if not ip:
                print(f"  ✗ {t('Cannot tell which address reaches this host.')}")
                return False
            print(f"  {t('address the node will answer for')} : {ip}")
            # Le gel d'abord : sans lui la correction ne survit pas au
            # prochain démarrage, et on aurait réparé pour une seule session.
            for cmd in (
                pve.cloud_hosts_freeze_cmd(),
                pve.hosts_repair_cmd(ip),
            ):
                code, sortie = self._pve_show(cmd, timeout=60)
                if code or "-KO" in pve.strip_ssh_noise(sortie):
                    print(f"  ✗ {t('Step failed, stopping here.')}")
                    return False
        pivot, cause = self._pve_restart_units(remonte=True)
        if not pivot:
            print(f"  ✗ pve-cluster {t('would not start:')}")
            for ligne in cause:
                print(f"      {ligne}")
            return False
        _c, out = self._pve_show(pve.mount_wait_cmd(), timeout=120)
        vu = pve.parse_mount_wait(out)
        if vu["verdict"] == "MONTE":
            print(f"  ✓ /etc/pve {t('mounted')}")
            return True
        if vu["verdict"] == "INCONNU":
            # Un silence du lien n'est PAS une absence de montage : conclure
            # l'inverse envoie chercher dans journalctl une panne qui n'existe
            # pas.
            print(f"  ⚠ {t('Cannot tell whether it mounted (link lost).')}")
            return False
        if vu["verdict"] == "BATTEMENT":
            # Monté puis reperdu : le dire, parce qu'un ✓ suivi d'un « pvesm ne
            # répond plus » dix secondes après est le pire des deux.
            print(f"  ⚠ /etc/pve {t('mounted then lost again')}")
        else:
            print(f"  ✗ /etc/pve {t('still absent')}")
        # L'adresse n'est mise en cause que quand pve-cluster a DÉMARRÉ et que
        # le montage manque quand même : c'est le seul cas où le résolveur
        # peut l'expliquer.
        if quoi == "hosts":
            print(f"  {t('The address written may not be the one pmxcfs needs.')}")
        return False

    def _pve_internal_cidr(self, host):
        """Réseau du futur pont interne, CHOISI d'après l'hôte.

        Pas une constante : un Proxmox dans un Proxmox hérite du réseau
        interne de son parent, et l'adresse de INTERNAL_CIDR y est celle
        de sa propre PASSERELLE. La poser sur son pont rend tout le /24 local, la
        passerelle devient injoignable, et la machine s'isole au milieu de la
        commande qui la configure : « ifup » ne rend jamais la main, et la
        machine ne répond plus, ni en ssh ni en ping.

        Rend (réseau, raison) : l'un des deux est toujours vide. LE CODE DE
        RETOUR DU RELEVÉ EST LU, parce que sa perte fabrique exactement la
        réponse que cette fonction existe pour éviter. `pve.run` rend
        (255, « timeout ») à l'expiration et (255, message) sur erreur
        système ; ce message ne contient aucun réseau, donc `parse_used_nets`
        n'en trouve AUCUN, donc « rien n'est pris », donc le PREMIER candidat
        est rendu — celui-là même que l'hôte utilise peut-être déjà.

        Les deux échecs sont NOMMÉS séparément. « Tous les candidats sont
        pris » et « le relevé n'a pas abouti » mènent au même refus, mais pas
        au même geste : le premier se corrige en libérant un réseau, le
        second en cherchant pourquoi la commande distante a cédé."""
        from script.proxmox import proxmox_deploy as pve

        code, out = pve.run(host, pve.USED_NETS_CMD, 40)
        if code:
            lignes = pve.strip_ssh_noise(out).strip().splitlines()
            detail = lignes[-1] if lignes else ""
            raison = t("Could not read the networks this host uses.")
            return "", f"{raison} {detail}".strip()
        cidr = pve.pick_internal_cidr(out)
        if not cidr:
            return "", t("No free subnet left for an internal bridge.")
        return cidr, ""

    def _pve_nat_ready(self, host):
        """(prêt ?, lignes à dire). La table NAT existe-t-elle sur cet hôte ?

        Posée ICI, au moment d'écrire un pont NAT, et non à la connexion : le
        noyau est vérifié quand on confirme l'hôte, mais l'hôte est ensuite
        MÉMORISÉ — on revient des jours plus tard créer un pont, et plus
        personne ne rappelle rien. Le garde doit être là où la conséquence
        tombe.

        Sans cette question, ifupdown2 rendait six lignes d'iptables et « code
        de retour 1 », après avoir déjà écrit la strophe dans
        /etc/network/interfaces. Rien dans ce bruit ne dit qu'il faut
        redémarrer.

        Le cas n'a rien d'exotique : notre propre install_proxmox.sh pose le
        noyau Proxmox sans redémarrer — lancé par ssh, un reboot couperait la
        session. Une Proxmox imbriquée fraîchement installée est donc TOUJOURS
        dans cet état, sur le noyau cloud de Debian, qui est dépouillé de tout
        netfilter."""
        from script.proxmox import proxmox_deploy as pve

        _c, out = pve.run(host, pve.NAT_CHECK_CMD, 40)
        etat = pve.parse_nat_check(out)
        if etat["nat"]:
            return True, []
        lignes = [
            f"✗ {t('No NAT table on this host: the bridge would lead nowhere.')}",
            f"  {t('Running kernel:')} {etat['kernel'] or '?'}",
        ]
        if etat["pve_kernel"]:
            lignes += [
                f"  {t('The distribution kernel carries no netfilter module.')}",
                f"  {t('Proxmox kernel installed:')} {etat['pve_kernel']}"
                f" — {t('taken at next boot')}",
                f"→ ssh {host.get('target', '')} sudo reboot,"
                f" {t('then come back here.')}",
            ]
        else:
            lignes.append(
                f"  {t('No Proxmox kernel installed: finish the install first.')}"
            )
        return False, lignes

    def _pve_nat_reason(self, host):
        """La même chose en UNE ligne, pour l'écran Textual."""
        ok, lignes = self._pve_nat_ready(host)
        if ok:
            return ""
        return " ".join(ligne.strip("✗→ ") for ligne in lignes[:2])

    def _pve_make_internal_bridge(self):
        """Crée le pont INTERNE et le rend, ou ('', raison). SANS rien demander.

        Appelable depuis l'écran de déploiement, où Textual tient le terminal :
        aucune invite, aucune sortie imprimée, tout est capturé. C'est possible
        parce que ce pont ne touche AUCUNE interface physique — il n'y a donc
        rien à faire arbitrer. Un pont sur le LAN, lui, déplace l'adresse de
        l'hôte et coupe la session : il reste manuel, et l'écran le dit.
        """
        from script.proxmox import proxmox_deploy as pve

        host = self._pve_host(ask=False)
        if not host:
            return "", t("No Proxmox host.")
        # AVANT d'écrire quoi que ce soit : une strophe posée puis un
        # « ifup » qui échoue laisse le fichier modifié et le pont absent.
        raison = self._pve_nat_reason(host)
        if raison:
            return "", raison
        cidr, raison = self._pve_internal_cidr(host)
        if not cidr:
            return "", raison
        uplink = self._pve_uplink()
        for cmd in pve.bridge_setup_cmds(cidr=cidr, uplink=uplink):
            code, sortie = pve.run(host, cmd, 180)
            if code:
                lignes = pve.strip_ssh_noise(sortie).strip().splitlines()
                return "", (lignes[-1] if lignes else t("Step failed"))
        _c, out = pve.run(host, "ip -o link show type bridge", 30)
        if pve.INTERNAL_BRIDGE not in pve.parse_bridges(out):
            return "", t("The bridge did not come up.")
        return pve.INTERNAL_BRIDGE, ""

    def _pve_offer_bridge(self):
        """Aucun pont sur l'hôte : en proposer un, sans risquer l'accès.

        Une Proxmox installée SUR Debian n'a pas de vmbr0 — l'ISO en crée un,
        pas la procédure sur Debian. Or « qm create » exige un pont.

        On ne propose donc PAS d'ajouter l'interface physique au pont : cela
        déplace l'adresse de la machine et coupe la session SSH en cours, sans
        retour possible à distance. Un pont INTERNE, lui, ne touche à rien —
        les VM s'y parlent, et le masquerading leur donne l'extérieur.
        """
        from script.proxmox import proxmox_deploy as pve

        host = self._pve_host(ask=False)
        # Le réseau est LU sur l'hôte avant d'être proposé : annoncer le
        # réseau par défaut pour en poser un autre serait mentir sur
        # l'écran même où l'on demande l'accord.
        cidr, raison = (
            self._pve_internal_cidr(host) if host else (pve.INTERNAL_CIDR, "")
        )
        print(f"\n  ⚠ {t('No network bridge on this host.')}")
        print(f"  {t('qm create needs one. Two ways:')}")
        if not cidr:
            print(f"  ✗ {raison}")
            print(f"  {t('do it myself (bridge-ports <nic>, needs console)')}")
            return ""
        print(
            f"  [1] {t('create an internal')} {pve.INTERNAL_BRIDGE}"
            f" ({cidr}) + NAT — {t('touches no physical NIC')}"
        )
        print(f"  [2] {t('do it myself (bridge-ports <nic>, needs console)')}")
        if input(t("Choice: ")).strip() != "1":
            print(f"\n  {t('To bridge the LAN, on the host:')}")
            print("    auto vmbr0")
            print("    iface vmbr0 inet static")
            print("        address <ip-de-l-hôte>/24")
            print("        gateway <passerelle>")
            print("        bridge-ports <interface>")
            print(f"  ⚠ {t('This moves the host address: do it from a console.')}")
            return ""
        ok, lignes = self._pve_nat_ready(host) if host else (True, [])
        if not ok:
            print()
            for ligne in lignes:
                print(f"  {ligne}")
            return ""
        uplink = self._pve_uplink()
        print(f"  {t('uplink for NAT')} : {uplink or t('none')}")
        for cmd in pve.bridge_setup_cmds(cidr=cidr, uplink=uplink):
            code, _o = self._pve_show(cmd, timeout=120)
            if code:
                print(f"  ✗ {t('Step failed, stopping here.')}")
                return ""
        _c, out = self._pve_show("ip -o link show type bridge", quiet=True)
        ponts = pve.parse_bridges(out)
        if pve.INTERNAL_BRIDGE not in ponts:
            print(f"  ✗ {t('The bridge did not come up.')}")
            return ""
        print(f"  ✓ {pve.INTERNAL_BRIDGE}")
        return pve.INTERNAL_BRIDGE

    def _pve_deploy(self, dry_run=False):
        """Déploie une ou plusieurs VM SUR l'hôte Proxmox choisi.

        L'écran d'abord, les invites en repli : c'est le même choix qu'en
        QEMU/KVM, et pour la même raison — un plan de plusieurs machines se
        vérifie d'un coup d'œil, pas en relisant vingt réponses déjà données.
        Sans terminal graphique (ou sur refus), on retombe sur les questions.
        """
        host = self._pve_host()
        if not host:
            return
        mod = self._qemu_import_module()
        # PROPOSER D'INSTALLER Textual, comme toutes les autres portes de
        # cet écran-là dans le dépôt : sans cela, un hôte sans la
        # bibliothèque tombe dans le repli par questions sans l'avoir
        # demandé, et le repli est un choix offert, pas un défaut.
        from script.todo import textual_setup

        spec = {}
        if textual_setup.ensure():
            try:
                from script.todo.proxmox_deploy_form import run_proxmox_form

                ctx = self._pve_form_context(mod, host)
                if ctx is None:
                    return
                spec = run_proxmox_form(ctx)
            except ImportError as exc:
                print(f"  ⚠ {t('TUI unavailable')} : {exc}")
                spec = {}
        if spec is None:
            print(t("Cancelled."))
            return
        if spec:
            return self._pve_run_spec(host, spec, mod, dry_run)
        return self._pve_deploy_prompts(dry_run)

    def _pve_run_spec(self, host, spec, mod, dry_run=False):
        """Enveloppe le déploiement de la coupure d'amont qu'il demande.

        La coupure est la MÊME qu'en QEMU/KVM, et elle est posée ICI, pas sur
        l'hôte distant : un hôte Proxmox qui porte l'autorité du cache est
        une VM de ce pont, et ses invités sortent derrière son adresse. Les
        règles qui coupent ce pont les couvrent donc tous.

        Le formulaire n'offre la case que dans ce cas ; une spec qui la porte
        quand même — invites textuelles, spec écrite à la main — coupe ce
        pont-ci, ce qui reste vrai pour les VM qui le traversent.
        """
        from script.todo.qemu_deploy import _SansInternetImpossible

        try:
            with self._qemu_sans_internet(bool(spec.get("offline"))) as coupee:
                return self._pve_deploy_spec(host, spec, mod, dry_run, coupee=coupee)
        except _SansInternetImpossible:
            return

    def _pve_form_context(self, mod, host):
        """Tout ce que l'écran doit savoir, LU AVANT de l'ouvrir.

        Chaque lecture passe par ssh, et certaines par sudo : une invite de
        mot de passe pendant que Textual affiche casserait l'écran. On paie
        donc tout ici, une fois, terminal encore à nous.

        Rend None, après l'avoir dit, quand la liste des VM est illisible :
        l'appelant n'ouvre alors ni l'écran ni les questions.
        """
        from script.proxmox import proxmox_deploy as pve
        from script.todo.deploy_form_lib import catalog_order

        print(f"\n{t('Loading (host, storage, bridges, VMs)...')}")
        # Les VM d'abord : sans elles, ni le prochain VMID ni les noms pris
        # ne se savent, et l'écran proposerait une supposition.
        vms = self._pve_vms()
        if vms is None:
            print(f"  ✗ {t('Unreadable VM list: « qm list » failed.')}")
            sans_elle = t(
                "Without it the next free VMID is unknown: nothing is created."
            )
            print(f"  {sans_elle}")
            return None
        native = self._native_arch()
        arches = ["amd64", "arm64", "s390x"]
        if native not in arches:
            arches.insert(0, native)
        catalog = {}
        for a in arches:
            distros = list(mod.DISTROS)
            allowed = self._qemu_arch_distros(a)
            if allowed is not None:
                distros = [d for d in distros if d in allowed]
            entries = self._qemu_catalog_entries(mod, distros, a)
            for e in entries:
                e["name"] = self._qemu_infra_name(e["distro"], e["version"], e["arch"])
            # Le même ordre que le formulaire QEMU/KVM : par système, puis par
            # version comparée comme un nombre.
            catalog[a] = catalog_order(entries)

        _c, out = self._pve_show("pvesm status --content images", quiet=True)
        stockages = pve.parse_storages(out)
        if not stockages:
            # AVANT d'ouvrir l'écran : une fois Textual à l'affiche, ces
            # lignes n'ont plus d'endroit où aller, l'écran ne dirait que
            # « aucun stockage », et surtout il ne pourrait pas POSER la
            # question — le terminal est encore à nous ici.
            #
            # UNE sonde, passée aux deux : sondé deux fois, on annonçait une
            # réparation que la seconde lecture refusait ensuite d'offrir.
            etat_pve, quoi_pve = self._pve_cluster_state(host)
            for ligne in self._pve_cluster_reason(host, etat_pve, quoi_pve):
                print(f"  {ligne}")
            if self._pve_offer_cluster_fix(host, etat_pve, quoi_pve):
                _c, out = self._pve_show("pvesm status --content images", quiet=True)
                stockages = pve.parse_storages(out)
        _c, out = self._pve_show("ip -o link show type bridge", quiet=True)
        ponts = pve.parse_bridges(out)
        if not ponts:
            # Le terminal est encore à nous : c'est ICI qu'on peut poser la
            # question. L'écran sait aussi le faire, mais sans pouvoir
            # expliquer les deux voies ni montrer ce qu'il exécute.
            if self._pve_offer_bridge():
                _c, out = self._pve_show("ip -o link show type bridge", quiet=True)
                ponts = pve.parse_bridges(out)
        _c, cfg = self._pve_show("cat /etc/network/interfaces", quiet=True)
        infos = pve.parse_bridge_config(cfg)
        cpu, ram_libre = self._pve_capacity()
        # La profondeur borne ce que l'écran offre. Ici, terminal encore à
        # nous : une fois Textual à l'affiche, ces lignes n'auraient nulle
        # part où aller.
        cpu, notes_profondeur = self._pve_depth_note(host, cpu)
        for ligne in notes_profondeur:
            print(f"  {ligne}")
        # Le DNS de l'hôte, pour les VM en adresse fixe : sans lui elles
        # routent mais ne résolvent rien, et « apt update » échoue sans que
        # rien ne l'explique.
        _c, resolv = self._pve_show(pve.RESOLV_CMD, quiet=True)
        serveurs_dns = pve.parse_nameservers(resolv)

        def ipconfig(pont, vmid):
            return pve.ipconfig_for(infos.get(pont, {}), vmid)

        def build_command(vm, spec):
            """Les commandes qui seraient lancées pour CETTE VM."""
            return self._pve_vm_commands(mod, vm, spec)

        # UNE sonde, deux réponses : ce que l'hôte peut faire, et ce qui lui
        # manque pour le faire. Sondé deux fois, l'écran pourrait offrir la
        # case et nommer en même temps ce qui l'empêche.
        gpu_possible, gpu_manque = self._pve_gpu_dispo()

        def poser_gpu(paquets):
            """Pose les paquets manquants SUR L'HÔTE. Rend True si apt a fini.

            Interactive à dessein : le terminal est rendu par l'écran avant
            l'appel, « ssh -t » ouvre un vrai terminal distant, et sudo peut
            donc demander son mot de passe. Rien n'est capturé — l'opérateur
            voit apt travailler, ce qui est la moitié de la confiance.

            Le nœud de rendu n'est pas un paquet et ne s'installe pas : il
            est écarté, et une liste qui n'en contient pas d'autre ne lance
            rien plutôt que d'appeler « apt install » les mains vides.
            """
            noms = [
                p
                for p in str(paquets or "").split()
                if p != "noeud" and re.fullmatch(r"[A-Za-z0-9.+_-]+", p)
            ]
            if not noms:
                return False
            remote = pve.wrap_privilege(
                "apt-get update && apt-get install -y " + " ".join(noms),
                host.get("sudo") or "",
            )
            argv = pve.ssh_argv(host, remote, tty=True)
            print("\n" + " ".join(shlex.quote(a) for a in argv) + "\n")
            return todo_journal.lancer_au_terminal(argv).returncode == 0

        armee, reserves = self._pve_reserves()
        if armee and reserves is None:
            self._pve_dire_plan_illisible()
            return None
        return {
            "host": dict(host, label=self._pve_label(host)),
            "node": self._pve_node_name(),
            "catalog": catalog,
            "arches": arches,
            "native": native,
            "names": [v["name"] for v in vms if v.get("name")],
            "vmids": [v["vmid"] for v in vms],
            "next_vmid": pve.next_vmid(vms, reserves=reserves or ()),
            # Les VMID qu'un plan Set-OPS réserve. L'écran les compte parmi
            # les PRIS : le rang de départ qu'on tape les enjambe comme il
            # enjambe un VMID déjà posé sur l'hôte.
            "vmid_reserves": sorted(reserves or ()),
            "storages": [s["name"] for s in stockages if s.get("actif")],
            "storage": pve.pick_storage(stockages),
            # La place libre par stockage, en octets : « pvesm status » la
            # donne dans la même sortie, donc l'écran peut dire si le plan
            # rentre sans un aller-retour de plus vers l'hôte.
            "storage_avail": {s["name"]: s.get("avail") or 0 for s in stockages},
            "bridges": ponts,
            "bridge": pve.pick_bridge(ponts),
            "ipconfig": ipconfig,
            "nameservers": serveurs_dns,
            # De quoi créer le pont DEPUIS l'écran, sans invite : le pont
            # interne ne touche à aucune interface physique.
            "make_bridge": self._pve_make_internal_bridge,
            # Le libellé « ➕ créer un interne vmbr0 (…) » doit annoncer le
            # réseau qui sera RÉELLEMENT posé — il dépend de l'hôte.
            "internal_bridge": (
                pve.INTERNAL_BRIDGE,
                (self._pve_internal_cidr(host)[0] if not ponts else "")
                or pve.INTERNAL_CIDR,
            ),
            "build_command": build_command,
            "branches": self._qemu_branch_list() or ["master"],
            # La branche du dépôt : c'est elle qu'on déploie le plus souvent.
            "branch_current": self._qemu_repo_branch(),
            "install_profiles": self._qemu_install_profiles(),
            # LES TROIS CLÉS DE POSTURE, que cet écran n'offrait pas :
            # une VM Proxmox naissait sans confinement quelle que soit la
            # demande, alors que le mécanisme existe de bout en bout.
            #
            # `after_boot` VRAI : ce chemin pose les règles une fois la
            # machine joignable, donc elle sort librement pendant tout son
            # démarrage. L'écran d'à côté écrit avant le premier boot et
            # n'a pas cet écart — le copier tel quel mentirait ici.
            **vm_profiles.form_context(after_boot=True),
            # Type de VM, magasin d'applications, outils, fuseau,
            # interpréteur Python : les réglages du système INVITÉ, qui ne
            # regardent pas l'hyperviseur. Cet écran n'en portait que trois —
            # une VM créée ici naissait sans bureau, sans outils et en UTC.
            **self._qemu_guest_context(),
            # Même règle qu'en QEMU/KVM : un système peut IMPOSER ce qu'on
            # installe dessus. Un Proxmox imbriqué recevait sinon ERPLibre et
            # Odoo 18, comme l'écran d'à côté avant correction.
            # Les périphériques USB du NŒUD, decks en tête : la case
            # « Stream Deck » les lit sous la même clé que l'écran QEMU/KVM,
            # mais ils viennent de pvesh et non du sysfs local.
            "host_usb_devices": self._pve_usb_devices() or [],
            "distro_profiles": {
                d: self._qemu_distro_profile(d)
                for d in self._QEMU_DISTRO_PROFILE
                if self._qemu_distro_profile(d)
            },
            "ssh_key": self._qemu_default_ssh_key(),
            "cpu_presets": self._QEMU_CPU_PRESETS,
            "ram_presets": self._QEMU_RAM_PRESETS,
            "disk_presets": self._QEMU_DISK_PRESETS,
            "base_vcpus": self._QEMU_BASE_VCPUS,
            # Les cœurs et la mémoire de L'HÔTE DISTANT : ceux d'ici ne
            # disent rien de ce qu'on peut y loger.
            "host_cpu": cpu,
            "free_ram": ram_libre,
            "extra_disk_gb": self.ERPLIBRE_EXTRA_DISK_GB,
            # La case « Sans connexion internet » ne s'offre que là où la
            # coupure a un effet. Un hôte Proxmox qui reçoit l'autorité du
            # cache est une VM de CE pont : ses invités sortent derrière son
            # adresse, donc la coupure de ce pont les couvre. Un hôte qui ne
            # vit pas ici ne traverse rien qu'on sache couper, et la case y
            # promettrait un hors-ligne que personne ne tient.
            "cache_offert": bool(self._pve_cache_ca(host)),
            # Lu ICI, terminal encore à nous : la sonde passe par ssh, et une
            # invite de mot de passe pendant que l'écran affiche le casserait.
            "gpu_offert": gpu_possible,
            # Ce qui manque, nommé : une case qui disparaît sans un mot se
            # lit comme une régression, et l'opérateur n'a rien à corriger.
            "gpu_manque": gpu_manque,
            # De quoi poser ce qui manque sans quitter l'écran, et de quoi
            # RELIRE l'hôte ensuite : sans la seconde, l'écran croirait sur
            # parole qu'apt a réussi.
            "installer_gpu": poser_gpu,
            "sonder_gpu": self._pve_gpu_dispo,
        }

    def _pve_capacity(self):
        """(cœurs, Mo de RAM libre) de l'hôte, ou un repli prudent.

        Deux valeurs en une commande : le formulaire s'en sert pour borner les
        vCPU et pour prévenir quand le plan demande plus de mémoire que
        l'hôte n'en a de libre."""
        code, out = self._pve_show(
            "nproc; free -m | awk '/^Mem:/ {print $7}'", quiet=True
        )
        lignes = [x.strip() for x in (out or "").splitlines() if x.strip()]
        if code or len(lignes) < 2:
            return 2, 0
        cpu = int(lignes[0]) if lignes[0].isdigit() else 2
        libre = int(lignes[1]) if lignes[1].isdigit() else 0
        return cpu, libre

    def _pve_node_name(self):
        """Nom du nœud Proxmox, tel qu'il se nomme lui-même."""
        code, out = self._pve_show("hostname", quiet=True)
        return out.strip().splitlines()[0] if code == 0 and out.strip() else ""

    def _pve_disk_with_margin(self, vm, spec):
        """Taille du disque à créer : celle du plan, marge comprise.

        La même règle que la voie libvirt, qui ajoute ERPLIBRE_EXTRA_DISK_GB à
        la demande initiale quand ERPLibre s'installe. Ici la marge se perdait
        entre l'écran et « qm resize ».
        """
        from script.todo.deploy_form_extras import (
            extras_disk_gb,
            extras_tables,
        )

        demande = vm.get("disk") or ""
        gigs = self._parse_disk_gb(demande)
        if not gigs:
            return demande
        install = spec.get("install") or {}
        cmd = vm.get("install_cmd") or install.get("cmd") or ""
        marge = 0
        if self._qemu_installs_erplibre(install.get("branch"), cmd):
            marge += self.ERPLIBRE_EXTRA_DISK_GB
        # Le bureau et les outils pèsent aussi, et sur la VM QUI LES REÇOIT :
        # une VM ARM n'aura pas Android Studio, un serveur aucun des IDE. Le
        # plan les additionne déjà à l'écran ; sans eux ici, la VM naissait
        # avec le disque d'un serveur nu et GNOME le remplissait.
        marge += extras_disk_gb(
            dict(vm, desktop=vm.get("desktop", spec.get("desktop")) or ""),
            spec.get("vm_tools") or (),
            extras_tables(self._qemu_guest_context()),
        )
        return f"{gigs + marge}G" if marge else demande

    def _pve_vm_commands(self, mod, vm, spec):
        """Les commandes de création d'UNE VM, dans l'ordre : l'image puis
        « qm ». Sert à l'aperçu comme à l'exécution — un aperçu qui ne
        montrerait pas exactement ce qui va tourner ne servirait à rien."""
        from script.proxmox import proxmox_deploy as pve

        code, _v = mod.DISTROS[vm["distro"]][0][vm["version"]][:2]
        # Le bureau choisit l'image Debian : la variante cloud n'a pas de
        # pilote d'affichage. Même lecture que _pve_disk_with_margin.
        bureau = bool(vm.get("desktop", spec.get("desktop")))
        url = mod.image_url(vm["distro"], code, vm["arch"], vm["version"], bureau)
        image = mod.default_image_name(
            vm["distro"], code, vm["arch"], vm["version"], bureau
        )
        detail = {
            "name": vm["name"],
            "memory": vm["ram"],
            # La RAM min du ballon : None (le défaut de Proxmox), 0 (pas de
            # ballon) ou des Mio, validée contre la RAM avant d'arriver ici.
            "balloon": spec.get("balloon"),
            "memory_hotplug": bool(spec.get("memory_hotplug")),
            "vcpus": vm["vcpus"],
            # La MARGE d'ERPLibre entre dans la taille réellement créée : le
            # plan l'annonçait (« 25G » pour un catalogue à 20 G) et « qm
            # resize » recevait 20 G. La VM naissait cinq gigaoctets trop
            # petite pour ce qu'on venait de lui promettre — trouvé par
            # l'audit, pas à l'usage.
            "disk": self._pve_disk_with_margin(vm, spec),
            "storage": spec["storage"],
            "bridge": spec["bridge"],
            "image": image,
            # L'image qui n'a pas de secteur d'amorçage BIOS : le catalogue le
            # sait, ce menu le transmet, et « qm create » en tire l'OVMF.
            "uefi": mod.requiert_uefi(vm.get("distro") or ""),
            "user": spec.get("user") or VM_USER_DEFAULT,
            # L'empreinte, jamais le clair : « --cipassword » l'accepte telle
            # quelle sur la forme sans user-data.
            "password_hash": self._qemu_vm_password_hash(spec),
            "start": spec.get("start", True),
            "ipconfig": vm.get("ipconfig") or "ip=dhcp",
            # Le DNS de l'hôte : « --ipconfig0 » ne le porte pas, et une VM
            # en adresse fixe se retrouvait sans résolveur.
            "nameservers": spec.get("nameservers") or (),
            # L'accélération 3D se décide à la CRÉATION : l'écran d'une VM
            # Proxmox est un choix de « qm create », et le changer ensuite
            # demande de l'éteindre.
            "gpu3d": bool(spec.get("gpu3d")),
            # Les périphériques USB du nœud, posés avant « qm start ».
            "usb_hostdev": self._pve_usb_hostdev(
                vm.get("usb_hostdev", self._pve_spec_usb_hostdev(spec, vm))
            ),
        }
        if spec.get("sshkey_path"):
            detail["sshkey_path"] = spec["sshkey_path"]
        # Le user-data du dépôt, pour TOUTES les distributions. La clé locale
        # vient de la spec de l'écran ; sans elle, on retombe sur la forme
        # d'avant, qui pose au moins un compte.
        cle_locale = spec.get("ssh_key_local") or self._qemu_default_ssh_key()
        if cle_locale:
            detail["user_data"] = self._pve_user_data(
                mod,
                vm.get("distro") or "",
                vm.get("name") or "",
                cle_locale,
                user=detail["user"],
                password_hash=detail["password_hash"],
            )
        # La somme que le dépôt porte pour cette image, quand il en a une :
        # c'est la seule chose qui distingue une image tierce revue de
        # n'importe quel fichier servi sous la même URL.
        somme = mod.pinned_sha256(vm.get("distro") or "")
        return [pve.image_fetch_cmd(url, image, sha256=somme)] + pve.create_cmds(
            vm["vmid"], detail
        )

    def _pve_posture_refused(self, spec) -> bool:
        """LA RÈGLE D'OR sur cet hôte. Vrai si le déploiement est refusé.

        UNE fonction et non un bloc recopié : les DEUX voies de cet écran
        la traversent — celle du formulaire et celle des questions, qui
        bâtit sa propre spec et appelait « qm create » sans passer par ici.
        Un refus posé d'un seul côté est le mécanisme de la dérive.

        Elle est appelée avant que la machine existe : c'est le seul moment
        où un refus ne coûte rien, puisque après « qm create » une posture
        incohérente se corrige en détruisant la VM. Une posture inconnue est
        refusée elle aussi — replier sur la plus libre déploierait en sortie
        libre une spec qui demandait du confinement.
        """
        verdict = posture_spec.check(spec)
        if verdict != posture_spec.OK:
            print(f"\n  ✗ {t('Deployment refused:')} {verdict}")
            print(
                f"  {t('Network posture')} :"
                f" « {posture_spec.posture_name(spec)} », "
                f"{t('This machine carries real data')} :"
                f" {posture_spec.real_data(spec)}"
            )
            return True
        # SECOND REFUS, MÊME PORTE. Une posture qui nomme des rôles dont le
        # site n'a donné aucune adresse ne peut pas être POSÉE. Sur cet hôte
        # les règles ne s'écrivent qu'une fois la machine debout, si bien que
        # le manque ne se découvrait qu'après « qm create » — et l'appelant
        # l'y réduisait à un avertissement. La machine naissait alors en
        # SORTIE LIBRE sous une posture qui promet l'inverse.
        #
        # Le rendu est PUR : il ne touche aucune machine, et les deux autres
        # backends le tentent déjà avant de créer quoi que ce soit.
        try:
            self._qemu_egress_rules(spec)
        except vm_backend.VmBackendError as manque:
            print(f"\n  ✗ {t('Deployment refused:')} {manque}")
            return True
        return False

    def _pve_deploy_spec(
        self,
        host,
        spec,
        mod,
        dry_run=False,
        coupee=False,
        session=None,
        remplace=False,
    ):
        """Exécute la spec rendue par l'écran.

        `session` : le manifeste d'un suivi ouvert, qui recrée une de ses VM
        (« n »). Rien n'y demande quoi que ce soit — ni confirmation, ni
        écran de progression, qui serait une seconde App dans le suivi —,
        les VM rejoignent cette session au lieu d'en ouvrir une, et la
        méthode rend {added, failed, no_ip}, comme la voie QEMU/KVM.
        `remplace` y remplace l'entrée du même nom.

        `coupee` : l'amont du cache est coupé autour de cet appel. La levée
        est alors confiée au guet, au lancement des installations, comme sur
        la voie QEMU/KVM — sans quoi elle tomberait avec ce processus, avant
        la fin de ce qui télécharge.

        Les images D'ABORD, une par une : deux téléchargements simultanés du
        même fichier se marcheraient dessus. Les VM ensuite, en parallèle si
        on l'a demandé — chacune est une suite « qm » indépendante.
        """
        from script.proxmox import proxmox_deploy as pve
        from script.todo.deploy_form_lib import run_deploy_progress

        # L'instant où CE déploiement commence : le manifeste le porte, et le
        # bilan hors ligne s'en sert pour ne relire que ce qui s'est passé
        # depuis. Pris avant la première commande, création comprise.
        debut = time.time()

        if self._pve_posture_refused(spec):
            return
        # Le stockage et le pont AVANT tout : l'écran les vérifie déjà, mais
        # cette méthode s'appelle aussi d'ailleurs. Sans ce garde-fou, des
        # centaines de Mio d'image se téléchargeraient pour finir sur
        # « net0: invalid format - missing key ».
        noms = [vm["name"] for vm in spec["vms"]]
        echec = {"added": [], "failed": noms, "no_ip": []} if session else None
        for valeur, message in (
            (spec.get("storage"), t("No storage able to hold a VM disk.")),
            (spec.get("bridge"), t("No bridge on the host.")),
        ):
            if not valeur:
                print(f"\n  ✗ {message}")
                return echec
        if not dry_run and not session and not self._pve_confirm_spec(host, spec):
            # Le clair posé par l'écran ne survit pas au refus.
            self._qemu_set_vm_secret(None)
            print(t("Cancelled."))
            return
        cle_locale = spec.get("ssh_key") or self._qemu_default_ssh_key()
        if cle_locale and not dry_run:
            if self._pve_push_key(cle_locale):
                spec["sshkey_path"] = "/root/.ssh/erplibre-deploy.pub"
            else:
                print(f"  ⚠ {t('SSH key not pushed: password login only.')}")
        # L'empreinte du mot de passe entre dans la spec avant les commandes
        # et avant les specs par VM : une VM recréée retrouve le même compte.
        spec["password_hash"] = self._qemu_vm_password_hash(spec)
        travaux, commandes = [], {}
        for vm in spec["vms"]:
            cmds = self._pve_vm_commands(mod, vm, spec)
            commandes[vm["name"]] = cmds
            if dry_run:
                print(f"\n── {vm['name']} ({t('VMID')} {vm['vmid']}) ──")
                for cmd in cmds:
                    print(f"  {cmd}")
                continue
            # UNE seule commande distante par VM : l'enchaînement par « && »
            # s'arrête à la première étape qui cède, et le journal de la VM
            # porte toute sa création.
            remote = " && ".join(cmds)
            travaux.append(
                (
                    vm["name"],
                    vm["name"],
                    pve.ssh_argv(
                        host,
                        pve.wrap_privilege(remote, host.get("sudo") or ""),
                    ),
                )
            )
        if dry_run:
            return
        if spec["existing"]:
            print(f"  ⏭ {t('already there')} : {', '.join(spec['existing'])}")
        if not travaux:
            return echec
        # Le journal AVANT de lancer : la vue de progression se referme et
        # emporte tout ce qu'elle montrait. Chaque commande et sa sortie
        # s'écrivent dans les journaux de ce répertoire, un fichier par VM,
        # qui se relisent après coup là où un défilement se perd : son chemin
        # s'affiche donc d'abord.
        journaux = self._pve_log_dir()
        print(f"\n  {t('Log:')} {journaux}")
        # Comment joindre chaque VM SANS dépendre de ~/.ssh/config, qui n'est
        # écrit qu'après : par le rebond de l'hôte, explicitement. C'est ce que
        # « s » utilise dans la vue de progression — sans quoi il partait sur
        # le nom de la VM, donc sur une locale homonyme (rapporté).
        cibles_ssh = {}
        for vm in spec["vms"]:
            ip = pve.ip_from_ipconfig(vm.get("ipconfig") or "")
            if ip:
                compte = (spec.get("user") or VM_USER_DEFAULT) + "@" + ip
                cibles_ssh[vm["name"]] = (
                    f"ssh -J {shlex.quote(host['target'])} {shlex.quote(compte)}"
                )
        # Ce qui attend derrière cet écran : sans le dire, on reste devant
        # une fenêtre « terminée » sans savoir que l'installation d'ERPLibre
        # démarre en la quittant.
        suite = ""
        if spec.get("install"):
            suite = t("Quit (q) to start the ERPLibre install")
        elif spec.get("monitor", True):
            suite = t("Quit (q) to follow the VM starting up")
        if session:
            # Sortie texte : elle part dans le journal d'ajout du suivi, et
            # une création en échec y laisse sa sortie complète.
            resultats = self._qemu_deploy_jobs_cli(
                travaux,
                max(1, min(spec.get("parallelism") or 1, len(travaux))),
                stdin=subprocess.DEVNULL,
            )
        else:
            resultats = run_deploy_progress(
                travaux,
                spec.get("parallelism") or 1,
                ssh_cmds=cibles_ssh,
                suite=suite,
            )
        reussies = [nom for nom, code, _o, _d in resultats if code == 0]
        for nom, code, sortie, duree in resultats:
            chemin = self._pve_write_log(
                journaux,
                nom,
                spec,
                commandes.get(nom) or [],
                code,
                sortie,
                duree,
            )
            marque = "✓" if code == 0 else "✗"
            print(f"  {marque} {nom} : {chemin}")
            if code:
                print(f"    {t('exit code')} {code}")
                # Les dernières lignes à l'écran, le reste dans le journal :
                # c'est l'échec qu'on veut lire tout de suite.
                propre = pve.collapse_progress(pve.strip_ssh_noise(sortie))
                for ligne in propre.rstrip().splitlines()[-12:]:
                    print(f"    {ligne}")
        echouees = [nom for nom in noms if nom not in reussies]
        if not reussies:
            return echec
        entrees = []
        joignables = self._pve_after_create(
            host,
            spec,
            reussies,
            cle_locale,
            coupee=coupee,
            debut=debut,
            session=session,
            remplace=remplace,
            entrees=entrees,
        )
        if session:
            jointes = {vm["name"] for vm in joignables or []}
            return {
                "added": entrees,
                "failed": echouees,
                "no_ip": [nom for nom in reussies if nom not in jointes],
            }
        self._pve_print_summary(spec, joignables or [], journaux)

    @staticmethod
    def _pve_log_dir():
        """Répertoire de journaux de CE déploiement, créé au besoin.

        Même esprit que ~/.erplibre/qemu-install : une session par
        déploiement, un fichier par VM. La vue de progression se referme ; le
        journal reste, et c'est lui qu'on relit quand une étape a cédé."""
        session = os.path.join(
            os.path.expanduser("~/.erplibre/proxmox-deploy"),
            time.strftime("%Y%m%d-%H%M%S"),
        )
        os.makedirs(session, exist_ok=True)
        return session

    @staticmethod
    def _pve_write_log(session, nom, spec, cmds, code, sortie, duree):
        """Écrit le journal d'UNE VM et rend son chemin.

        Les commandes AVANT leur sortie : c'est ce qui rend l'étape rejouable
        à la main, et c'est ainsi que les pannes de ce module ont été
        diagnostiquées."""
        from script.proxmox import proxmox_deploy as pve

        chemin = os.path.join(session, f"{nom}.log")
        hote = (spec.get("host") or {}).get("target", "?")
        vm = next((v for v in spec.get("vms") or [] if v["name"] == nom), {})
        entete = [
            "=" * 64,
            "  ERPLibre — création d'une VM sur Proxmox VE",
            f"  Date      : {time.strftime('%Y-%m-%d %H:%M:%S')}",
            f"  VM        : {nom}   VMID {vm.get('vmid', '?')}",
            f"  Hôte      : {hote}",
            f"  Stockage  : {spec.get('storage')}   "
            f"{t('bridge')} : {spec.get('bridge')}",
            f"  Adresse   : {(vm.get('ipconfig') or '').replace('ip=', '')}",
            f"  Ressources: {vm.get('vcpus', '?')} vCPU  "
            f"{vm.get('ram', '?')} Mo  {vm.get('disk', '?')}",
            "=" * 64,
            "",
            "---- commandes ----",
        ]
        entete += [f"  {c}" for c in cmds]
        propre = pve.collapse_progress(pve.strip_ssh_noise(sortie or ""))
        entete += ["", "---- sortie ----", propre.rstrip(), ""]
        entete += [
            (
                f"---- fin : code {code}, {duree:.0f} s ----"
                if isinstance(duree, (int, float))
                else f"---- fin : code {code} ----"
            )
        ]
        with open(chemin, "w", encoding="utf-8") as fh:
            fh.write("\n".join(entete) + "\n")
        return chemin

    @staticmethod
    def _pve_alias_chaine(host, nom):
        """« hôte+vm » : l'alias ~/.ssh/config d'une VM de cet hôte.

        UN SEUL ENDROIT LE COMPOSE. La convention était recopiée par chaque
        appelant — le déploiement qui l'écrit, l'écran qui réécrit le
        fichier — et un caractère de plus admis d'un côté suffit à ce que
        l'autre cherche un alias qui n'existe pas. Le nom composé dit où la
        machine vit, ne peut rien voler à un domaine local, et distingue
        deux VM homonymes sur deux hôtes.
        """
        court = (host.get("target") or "").split("@")[-1]
        court = re.sub(r"[^A-Za-z0-9._-]", "-", court) or "pve"
        return f"{court}+{nom}"

    def _pve_alias_names(self, nom, chaine, locaux=(), rebond=""):
        """UN seul nom pour l'entrée ~/.ssh/config : « hôte+vm ».

        Deux noms sur la même ligne « Host » — le chaîné et le court —
        étaient un doublon : ssh n'a besoin que d'un nom, et le second
        n'ajoutait qu'une façon de plus d'écrire la même adresse. Rapporté.

        Reste à choisir lequel, et c'est le chaîné. Prendre le nom court
        quand il se trouvait libre donnait un parc INCOHÉRENT : sur un même
        déploiement, deux VM recevaient « hôte+vm » — leurs noms étaient pris
        par des domaines locaux — et la troisième son nom court. Rapporté
        aussi. Une convention qui dépend de ce qui traîne dans le fichier
        n'est pas une convention.

        Le chaîné est donc systématique. Il dit où la machine vit, il ne peut
        rien voler à un domaine local, et deux VM du même nom sur deux hôtes
        Proxmox différents se distinguent d'elles-mêmes.

        Rend (noms, volé) — la seconde valeur reste pour l'appelant, qui
        signale au passage un nom qu'une VM locale porte aussi."""
        return [chaine], (t("a local VM") if nom in locaux else "")

    def _pve_alias_perime(self, nom, rebond):
        """Le nom court à RETIRER, s'il désigne encore cette VM-ci.

        La convention a changé — le nom court d'abord, puis « hôte+vm » — et
        rien ne retirerait l'ancien bloc : il ne porte pas le nom qu'on
        écrit. Deux entrées mèneraient alors à la même machine, ce qu'on
        venait justement d'enlever.

        Le ProxyJump tranche : un bloc qui rebondit par CET hôte est le nôtre.
        Celui d'une VM locale homonyme n'en a pas, et on n'y touche donc
        jamais."""
        bloc = self._ssh_config_block(nom)
        return [nom] if bloc and bloc.get("proxyjump") == rebond else []

    def _pve_set_timezone(self, cible, spec):
        """Pose le fuseau DANS la VM, par ssh.

        La voie libvirt le donne à cloud-init, qui écrit /etc/timezone au
        premier démarrage. « qm set » n'a pas d'équivalent : le cloud-init de
        Proxmox ne règle que l'utilisateur, la clé et le réseau. Une VM créée
        ici restait donc en UTC — et on ne s'en aperçoit qu'aux horodatages,
        parfois des jours plus tard.

        AVANT l'installation, pour que le journal porte déjà la bonne heure.
        Un nom IANA, jamais un décalage : « UTC-5 » ne dit rien de l'heure
        d'été, et timedatectl le refuse.
        """
        fuseau = (spec.get("timezone") or "").strip()
        if not fuseau:
            return False
        code, sortie = self._pve_ssh(
            cible, f"sudo timedatectl set-timezone {shlex.quote(fuseau)}"
        )
        if code:
            # Nommé et non tu : la VM reste en UTC, et c'est une surprise
            # qu'on veut avoir maintenant plutôt qu'au premier journal.
            print(f"  ⚠ {t('timezone not set')} : {fuseau} ({code})")
            return False
        print(f"  ✓ {t('Timezone')} : {fuseau}")
        return True

    def _pve_cache_ca(self, host):
        """L'autorité du cache à poser dans les VM de cet hôte, ou ''.

        Le cache détourne tout ce qui sort de SON pont. Un hôte Proxmox qui
        est lui-même une VM d'ici y est branché, et les machines qu'il porte
        sortent derrière son adresse : elles sont donc interceptées, sans que
        rien à l'intérieur ne l'annonce. Un hôte Proxmox qui ne vit pas ici ne
        traverse pas ce pont, et son invité n'a que faire de cette autorité.

        Le déséquilibre décide du doute : une autorité approuvée en trop ne
        signe jamais rien, tandis qu'un détournement sans autorité fait
        échouer chaque téléchargement HTTPS sur « self-signed certificate in
        certificate chain ». En cas d'hésitation, on la pose.
        """
        nom = (host.get("target") or "").split("@")[-1]
        if not nom or nom not in set(self._qemu_list_domains()):
            return ""
        return self._qemu_cache_ca_path()

    @staticmethod
    def _pve_note(vm, ligne):
        """Dit la ligne à l'écran ET la garde pour le journal de CETTE VM.

        La console défile et se perd ; le journal est ce qu'on rouvre quand
        l'installation a échoué, parfois le lendemain. Une décision prise ici
        — l'autorité du cache posée ou non, l'exception — n'explique la panne
        que si elle atteint le second. Sans cela le journal ne porte que le
        symptôme : des centaines de lignes de construction et un certificat
        refusé, sans un mot sur ce qui l'a voulu.
        """
        print(ligne)
        vm.setdefault("notes", []).append(ligne.strip())

    def _pve_cache_bypass_hote(self, host, vm, hors_ligne=False):
        """Soustrait au cache l'hôte Proxmox qui porte un invité sans magasin.

        Rend True quand l'exception est en place, False quand il n'y a rien à
        faire ou qu'elle a échoué.

        POURQUOI LA MAC DE L'HÔTE, ET NON CELLE DE L'INVITÉ. Un invité
        imbriqué sort MASQUÉ derrière son hôte : sur le pont d'ici, le cache
        ne voit jamais que la MAC de l'hôte Proxmox, et c'est donc elle
        qu'il faut excepter. Sans l'exception, une requête de l'invité vers
        un cache binaire échoue sur la vérification TLS ; avec, elle passe.

        CE QUE COÛTE L'ABSENCE DE REMÈDE. Une distribution dont le magasin de
        confiance n'a pas de forme par fichier ne peut pas recevoir
        l'autorité, et poser celle-ci par déclaration arriverait trop tard :
        sur un système déclaratif, la première reconstruction EST le premier
        téléchargement. Le gestionnaire de paquets ne lit alors plus son cache
        binaire, se rabat sur la construction depuis les sources — des
        centaines de dérivations — et ces sources échouent pour la même
        raison. L'installation part pour une heure avant de rendre 1.

        CE QU'ELLE COÛTE. L'exception vaut pour TOUT ce que l'hôte relaie, y
        compris ses propres téléchargements : il cesse de profiter du cache.
        C'est le prix, et il est dit plutôt que subi.

        JAMAIS HORS LIGNE. L'amont du cache est alors coupé et le magasin est
        la SEULE source : excepter l'hôte ne le ferait pas télécharger en
        direct, cela le priverait de tout — ses propres paquets compris. Les
        deux issues échouent pour l'invité, mais celle-ci emporte l'hôte avec
        lui. On garde donc le cache, et l'avertissement qui suit dit à
        l'invité ce qui l'attend.
        """
        if hors_ligne:
            return False
        try:
            mod = self._qemu_import_module()
        except Exception:  # pragma: no cover - dépend du module
            mod = None
        if not mod:
            # Un module qui ne se charge pas ne doit pas emporter la suite de
            # la création : sans lui on ne sait pas si l'invité a un magasin
            # de confiance, et l'autorité reste la voie par défaut.
            return False
        distro = vm.get("distro") or ""
        if not mod.cache_sans_autorite(distro):
            return False
        nom = (host.get("target") or "").split("@")[-1]
        if not nom or nom not in set(self._qemu_list_domains()):
            # Un hôte Proxmox qui ne vit pas ici ne traverse pas ce pont.
            return False
        mac = self._qemu_domain_mac(nom)
        if not mac:
            self._pve_note(vm, f"  ⚠ {t('download cache: host MAC not found')} : {nom}")
            return False
        geste = (
            f"{shlex.quote(mod.CACHE_BIN)} --bypass-add {shlex.quote(mac)}"
            f" --bypass-name {shlex.quote(nom)}"
        )
        # Le binaire écrit le fichier d'exceptions et rend sur sa sortie le
        # geste à chaud ; sans nft, seul le redémarrage du service repose la
        # chaîne entière. shell_bypass rend le code du BINAIRE : un tube
        # direct vers nft rendrait 0 sur un refus, et l'hôte serait dit
        # soustrait au cache alors que ses invités y passent encore.
        # « sudo -n » dans un bloc sudo_non_interactif : derrière le suivi,
        # une invite de mot de passe attendrait sans que personne la voie.
        sudo = qemu_privilege._sudo()
        if shutil.which("nft"):
            cmd = [*sudo, "sh", "-c", mod.shell_bypass(geste)]
        else:
            cmd = [*sudo, "sh", "-c", geste]
        # Un refus va aussi au journal de la VM : l'invité, sans exception
        # ni autorité, échoue plus tard sur le certificat du cache, et c'est
        # ce journal qu'on rouvre alors.
        try:
            fini = subprocess.run(cmd, capture_output=True, text=True)
        except (OSError, subprocess.SubprocessError) as souci:
            self._pve_note(vm, f"  ⚠ {t('download cache bypass not set')} ({souci})")
            return False
        if fini.returncode:
            motif = (fini.stderr or "").strip().splitlines()
            self._pve_note(
                vm,
                f"  ⚠ {t('download cache bypass not set')} ({fini.returncode})"
                + (f" : {motif[-1]}" if motif else ""),
            )
            return False
        self._pve_note(vm, f"  ✓ {t('host taken out of the download cache')} : {nom}")
        self._pve_note(vm, f"    {t('its own downloads stop being cached too.')}")
        return True

    def _qemu_domain_mac(self, nom):
        """Première MAC du domaine libvirt `nom`, ou ''."""
        try:
            res = subprocess.run(
                virsh_argv("domiflist", nom),
                capture_output=True,
                text=True,
                timeout=15,
            )
        except (OSError, subprocess.SubprocessError):
            return ""
        trouve = re.findall(r"[0-9a-f]{2}(?::[0-9a-f]{2}){5}", res.stdout)
        return trouve[0].lower() if trouve else ""

    def _pve_set_cache_ca(self, cible, vm, ca, hors_ligne=False):
        """Pose l'autorité du cache DANS la VM, par ssh.

        `hors_ligne` : l'amont du cache est coupé pour ce déploiement ; la VM
        reçoit en plus ce que la voie libvirt pose sous « --offline ».

        Même source que la voie libvirt — `cache_files` et `cache_commands` de
        deploy_qemu — livrée autrement : « qm set » ne sait écrire aucun
        fichier, comme pour le guide et pour le fuseau.

        AVANT l'installation : c'est elle qui télécharge. Un magasin de
        confiance relu ensuite ne rattrape rien de ce qui a déjà échoué.
        """
        import types

        try:
            mod = self._qemu_import_module()
        except Exception:  # pragma: no cover - dépend du module
            return False
        args = types.SimpleNamespace(
            distro=vm.get("distro") or "",
            cache_ca=ca,
            cache_bypass=False,
            offline=hors_ligne,
        )
        fichiers = mod.cache_files(args)
        if not fichiers:
            # Une distribution dont le magasin de confiance n'a pas de forme
            # par fichier — un système déclaratif n'a pas d'ancre où écrire —
            # ou une autorité illisible. Poser le fichier au mauvais endroit
            # ne marcherait pas.
            #
            # Mais le silence était faux : on n'arrive ici que lorsque l'hôte
            # Proxmox est lui-même une VM de CE pont, donc ses invités sont
            # détournés. Celui-ci n'aura rien pour reconnaître le cache, et
            # chaque téléchargement HTTPS échouera sur « self-signed
            # certificate in certificate chain » — plus tard, dans la VM,
            # loin d'ici. C'est pourquoi il est nommé.
            cle = "no trust store for this distribution, its downloads will fail"
            self._pve_note(vm, f"  ⚠ {t(cle)} : {vm.get('distro') or '?'}")
            return False
        morceaux = []
        for chemin, mode, contenu, _proprio in fichiers:
            q = shlex.quote(chemin)
            morceaux.append(
                f"printf '%s' {shlex.quote(contenu)} | sudo tee {q} "
                f">/dev/null && sudo chmod {mode} {q}"
            )
        morceaux += [f"sudo sh -c {shlex.quote(c)}" for c in mod.cache_commands(args)]
        code, _o = self._pve_ssh(cible, " && ".join(morceaux), timeout=120)
        if code:
            print(f"  ⚠ {t('download cache authority not installed')} ({code})")
            return False
        self._pve_note(vm, f"  ✓ {t('download cache authority installed')}")
        return True

    def _pve_attendre_ssh(self, cible, delai=300, pas=10):
        """Attend que la VM réponde en ssh. Rend False si elle ne répond pas.

        Une VM tout juste créée a une adresse bien avant d'avoir un sshd :
        cloud-init pose les comptes et les clés, et cela prend des minutes
        sur une machine émulée. Les étapes qui suivent passent toutes par
        ssh, et les lancer trop tôt les fait échouer ENSEMBLE, chacune avec
        son propre message — la panne ressemble alors à quatre pannes.

        Bornée par le TEMPS : un essai coûte le délai de connexion de ssh,
        que rien ici ne borne à l'avance.
        """
        fin = time.time() + delai
        premier = True
        while time.time() < fin:
            code, _o = self._pve_ssh(cible, "true", timeout=20)
            if code == 0:
                return True
            if premier:
                print(f"  … {t('waiting for the VM to answer ssh')}")
                premier = False
            time.sleep(pas)
        return False

    def _pve_set_apt_mirror(self, cible, vm, mod=None):
        """Fixe le miroir apt de la VM sur celui que le cache a rempli.

        Le magasin range ses index sous l'HÔTE demandé : une VM qui réclame
        « archive.ubuntu.com » ne retrouve rien de ce qu'une autre a gardé
        depuis un miroir, et hors ligne chacun de ces index manque — la suite
        échoue alors sur des dépendances introuvables, ce qui accuse le dépôt
        et non le miroir. La voie libvirt écrit le miroir dans le
        cloud-config ; « qm set » ne sait écrire aucun fichier, d'où ce
        passage par ssh.

        Ubuntu seulement : Debian, Fedora et Arch ont leurs propres dépôts, et
        y réécrire une URI ubuntu ne viserait rien. Les deux formats sont
        couverts — le « .sources » deb822 des images récentes et le
        « sources.list » des anciennes — et « security » suit le même miroir,
        que les miroirs répliquent sous le même chemin.
        """
        if (vm.get("distro") or "") != "ubuntu":
            return False
        ports = vm.get("arch") in (getattr(mod, "PORTS_ARCHES", ()) or ())
        miroirs = (
            getattr(mod, "APT_MIRRORS_PORTS", ())
            if ports
            else getattr(mod, "APT_MIRRORS_MAIN", ())
        ) or ()
        if not miroirs:
            return False
        miroir = miroirs[0]
        # Les arches « ports » ne sont pas sur archive.ubuntu.com, et amd64
        # n'est pas sur ports.ubuntu.com : le motif suit l'architecture.
        motif = (
            r"https?://ports\.ubuntu\.com/ubuntu-ports"
            if ports
            else r"https?://(archive|security)\.ubuntu\.com/ubuntu"
        )
        # « # » comme séparateur de sed : une URL en est dépourvue, alors
        # qu'elle porte des « / » en quantité.
        geste = (
            f"sudo sed -i -E 's#{motif}#{miroir}#g'"
            " /etc/apt/sources.list /etc/apt/sources.list.d/*.sources"
            " /etc/apt/sources.list.d/*.list 2>/dev/null; true"
        )
        code, _o = self._pve_ssh(cible, geste, timeout=60)
        # Au JOURNAL, pas seulement à la console : c'est en rouvrant le
        # journal qu'on cherche quel miroir a été posé, le jour où la suite
        # échoue sur des dépendances introuvables.
        if code:
            self._pve_note(vm, f"  ⚠ {t('apt mirror not pinned')} ({code})")
            return False
        self._pve_note(vm, f"  ✓ {t('apt mirror pinned')} : {miroir}")
        return True

    def _pve_set_gpu_groups(self, cible, utilisateur, mod=None):
        """Met le compte de la VM dans les groupes du GPU, par ssh.

        Le nœud de rendu appartient à « root:render » en 0660 : un compte qui
        n'y est pas retombe en rendu logiciel alors même que la négociation
        VIRGL entre l'hôte et l'invité a réussi, et rien ne le signale — le
        matériel virtuel est bien accéléré, seul l'accès manque.

        La voie libvirt pose ces groupes par le cloud-config ; « qm set » ne
        sait écrire aucun fichier, d'où ce passage par ssh. Les groupes sont
        CRÉÉS au besoin : « render » manque des images les plus anciennes, et
        « usermod -aG » sur un groupe inconnu échoue.

        Les appartenances ne valent qu'à la PROCHAINE session : celle qui
        tourne garde les siennes, ce que l'installation qui suit ne subit pas,
        chacune de ses commandes ouvrant sa propre session.
        """
        groupes = list(getattr(mod, "GPU_GROUPS", ()) or ("render", "video"))
        gestes = [f"sudo groupadd -f {g}" for g in groupes]
        gestes.append(
            f"sudo usermod -aG {','.join(groupes)} {shlex.quote(utilisateur)}"
        )
        code, _o = self._pve_ssh(cible, " && ".join(gestes), timeout=60)
        if code:
            print(f"  ⚠ {t('GPU groups not set')} ({code})")
            return False
        print(f"  ✓ {t('GPU groups set')} : {', '.join(groupes)}")
        return True

    def _pve_write_guide(self, cible, vm, spec, mod):
        """Pose le guide de connexion et l'identité git DANS la VM.

        Rend "" quand rien n'empêche d'installer sur cette VM, et sinon LA
        RAISON de le refuser, en une phrase destinée à l'écran.

        La voie libvirt les livre par le « write_files » de cloud-init ;
        « qm set » n'offre pas cela : sans ce passage, une VM Proxmox n'aurait
        AUCUN guide, quelle que soit sa distribution.

        Même contenu, livrée par ssh une fois la VM debout : `guide_files` est
        la source unique, comme sa docstring le promet. Un seul appel, tous les
        fichiers.

        LE LOT EST UN TOUT, ET SON ÉCHEC A DEUX SENS. Les fichiers et le
        chargement des règles partent dans la même chaîne « && ». Sans
        posture à tenir, l'échec ne coûte qu'un guide — on le dit, et on
        continue. Avec une posture, il laisse une VM dont le fichier de
        règles est peut-être posé et n'a PAS été chargé : elle sort
        librement tout en donnant l'apparence du contraire. Installer
        dessus tiendrait pour acquise une promesse que rien n'a vérifiée,
        et c'est précisément le couple que ce dépôt refuse.
        """
        import types

        from script.todo.todo_i18n import get_lang

        install = spec.get("install") or {}
        cmd_install = vm.get("install_cmd") or install.get("cmd") or ""
        regles, unite = self._pve_egress_texts(spec, mod)
        args = types.SimpleNamespace(
            distro=vm.get("distro") or "",
            version=vm.get("version") or "",
            arch=vm.get("arch") or "amd64",
            lang=get_lang(),
            # La section ERPLibre n'apparaît que si ERPLibre y sera : un guide
            # qui annonce un dépôt absent est un guide qui ment.
            erplibre_dir=(
                self._qemu_guide_dir(False)
                if self._qemu_installs_erplibre(install.get("branch"), cmd_install)
                else ""
            ),
            erplibre_make=self._qemu_make_target(cmd_install),
            desktop=bool(vm.get("desktop")),
            # Les outils que le guide annoncera, FILTRÉS par cette machine
            # comme la voie libvirt le fait : en annoncer un que l'
            # architecture ou l'absence de bureau écarte enverrait chercher
            # une commande qui ne sera jamais posée.
            vm_tools=",".join(
                self._qemu_tools_for(
                    spec.get("vm_tools") or (),
                    vm.get("arch") or "amd64",
                    bool(vm.get("desktop")),
                    vm.get("distro") or "",
                )
            ),
            no_git_identity=False,
            user=spec.get("user") or VM_USER_DEFAULT,
            # LES RÈGLES DE SORTIE, par la même voie que le guide.
            # `guide_files` les ajoute à sa liste dès que ces deux champs
            # sont remplis — le chemin libvirt s'en sert depuis toujours,
            # et celui-ci ne les remplissait jamais. Le mécanisme
            # n'existait pas ici parce que personne ne le demandait.
            egress_rules=regles,
            egress_unit_text=unite,
        )
        # La raison de refuser, si le lot cède. Composée ICI, à côté de ce
        # qui a été PROMIS : la recomposer chez l'appelant l'obligerait à
        # redemander la posture, et une seconde lecture est une occasion de
        # répondre autre chose.
        refus = t("egress rules did not load") if regles else ""
        try:
            fichiers = mod.guide_files(args)
        except Exception as exc:  # pragma: no cover - dépend du module
            print(f"  ⚠ {t('guide not written')} : {exc}")
            return refus
        morceaux = []
        for chemin, mode, contenu, proprio in fichiers:
            q = shlex.quote(chemin)
            morceaux.append(
                f"printf '%s' {shlex.quote(contenu)} | sudo tee {q} "
                f">/dev/null && sudo chmod {mode} {q}"
            )
            if proprio:
                morceaux.append(f"sudo chown {shlex.quote(proprio)}: {q}")
        # ARMER DANS LE MÊME LOT. `guide_files` ÉCRIT, il ne charge rien :
        # un fichier de règles posé et jamais chargé laisse la machine
        # sortir pour toujours, tout en donnant l'apparence du contraire.
        # Le chemin libvirt arme par le « runcmd » de cloud-init ; ici il
        # n'y a que ce canal, donc l'armement le suit immédiatement.
        morceaux.extend(self._pve_egress_arm(regles, unite, mod))
        code, _o = self._pve_ssh(cible, " && ".join(morceaux))
        if code:
            print(f"  ⚠ {t('guide not written')} ({code})")
            return refus
        print(f"  ✓ {t('connection guide written')}")
        if regles:
            print(f"  ✓ {t('egress rules posed and armed')}")
        return ""

    def _pve_egress_texts(self, spec, mod):
        """(règles, unité) que cette spec demande, ou ("", "").

        Le rendu vient du MÊME calcul que le chemin libvirt — une recopie
        divergerait au premier correctif, et c'est un confinement.
        """
        try:
            regles = self._qemu_egress_rules(spec)
        except Exception as exc:  # noqa: BLE001
            # DERNIER RECOURS, et il ne devrait plus servir : le rendu est
            # tenté à la porte, avant « qm create », comme le font les deux
            # autres backends. S'il échoue ICI, la machine EXISTE déjà et
            # n'aura aucune règle — s'arrêter ne la confinerait pas
            # davantage, on la mène donc jusqu'à son guide.
            #
            # LE MESSAGE DIT L'ÉTAT, et non le geste manqué. « Règles non
            # rendues » se lit comme un détail d'affichage, au milieu d'un
            # flot de déploiement ; ce qui compte est qu'une posture de
            # confinement n'est PAS tenue sur une machine qui tourne.
            print(f"  ✗ {t('This VM gets NO egress rule:')} {exc}")
            print(f"  ✗ {t('It runs with free egress, despite its posture.')}")
            return "", ""
        if not regles:
            return "", ""
        # L'unité vient du paquet posture, comme sur le chemin libvirt :
        # c'est lui qui la possède, et `deploy_qemu` ne fait que la
        # recevoir en argument.
        return regles, posture_plan.unit_text()

    @staticmethod
    def _pve_egress_arm(regles, unite, mod):
        """Les commandes qui CHARGENT les règles, [] s'il n'y en a pas.

        « enable » et « nft -f » liés : armer sans charger laisse la
        machine sortir jusqu'au premier redémarrage, charger sans armer la
        laisse sortir à partir du deuxième. C'est la raison écrite dans le
        chemin libvirt, et elle vaut mot pour mot ici.
        """
        if not regles:
            return []
        commandes = []
        if unite:
            commandes.append(
                f"sudo systemctl enable {shlex.quote(mod.EGRESS_UNIT_NAME)}"
            )
        commandes.append(f"sudo nft -f {shlex.quote(mod.EGRESS_GUEST_PATH)}")
        return commandes

    @staticmethod
    def _pve_ssh(cible, remote, timeout=60):
        """(code, sortie) d'une commande exécutée DANS la VM, par son alias.

        Par l'alias et non par l'adresse : lui seul porte le rebond vers le
        réseau interne de l'hôte."""
        from script.proxmox import proxmox_deploy as pve

        argv = [
            "ssh",
            "-o",
            "BatchMode=yes",
            "-o",
            "StrictHostKeyChecking=no",
            "-o",
            "UserKnownHostsFile=/dev/null",
            "-o",
            "ConnectTimeout=10",
            cible,
            remote,
        ]
        # Entrée fermée : BatchMode ne demande rien, et un ssh qui hériterait
        # du terminal volerait les frappes du suivi qui le lance.
        try:
            res = subprocess.run(
                argv,
                capture_output=True,
                text=True,
                timeout=timeout,
                stdin=subprocess.DEVNULL,
            )
        except (OSError, subprocess.SubprocessError) as exc:
            return 255, str(exc)
        return res.returncode, pve.strip_ssh_noise(
            (res.stdout or "") + (res.stderr or "")
        )

    def _pve_print_summary(self, spec, joignables, session):
        """Sommaire final : ce qui existe, où, et comment y entrer.

        Le pendant de celui de QEMU/KVM. Sans lui, l'écran se refermait sur la
        vue de progression et il ne restait rien à l'écran — ni l'adresse, ni
        la commande ssh, ni le chemin du journal."""
        print(f"\n{'═' * 60}")
        print(f"  {t('TOTAL summary')}")
        print(
            f"  {t('VMs deployed:')} {len(joignables)}/{len(spec['vms'])}"
            f"   {t('storage')} {spec.get('storage')}"
            f"   {t('bridge')} {spec.get('bridge')}"
        )
        for vm in joignables:
            print(
                f"    {vm['name']:<32} {t('VMID')} {vm.get('vmid', '?'):<6}"
                f" {vm.get('adresse', '?')}"
            )
            if vm.get("alias"):
                print(f"      ssh {vm['alias']}")
            # Une VM qui vient de recevoir Proxmox tourne encore le noyau de
            # son image cloud : celui-ci n'a AUCUN module netfilter, donc ni
            # pont NAT ni VM à l'intérieur.
            #
            # Le suivi s'en charge : son enveloppe tourne sur NOTRE machine,
            # donc elle survit au redémarrage de la VM, l'attend et vérifie le
            # noyau avant de conclure. La note ne sert donc QUE sans suivi —
            # la voie en série, elle, s'arrête à la fin du script. L'afficher
            # dans les deux cas demanderait un redémarrage déjà fait.
            if not spec.get("monitor", True) and self._pve_installs_proxmox(vm, spec):
                print(
                    f"      ⚠ {t('reboot it to boot the Proxmox kernel:')}"
                    f" ssh {vm.get('alias') or vm['name']} sudo reboot"
                )
        if spec.get("install"):
            print(
                f"  {t('Install:')} {spec['install'].get('label') or ''}"
                f" ({spec['install'].get('branch')})"
            )
        print(f"  {t('Log:')} {session}")

    @staticmethod
    def _pve_installs_proxmox(vm, spec) -> bool:
        """Cette VM reçoit-elle l'hyperviseur Proxmox VE ?

        Jugé sur la commande EFFECTIVE de la VM — celle que son système lui
        impose, sinon le choix commun — et non sur son nom ni sur sa
        distribution : un parc mixte est le cas normal ici."""
        cmd = vm.get("install_cmd") or (spec.get("install") or {}).get("cmd")
        return "install_proxmox.sh" in (cmd or "")

    def _pve_confirm_spec(self, host, spec):
        """Récapitulatif puis confirmation, dans le TERMINAL.

        L'écran a montré le plan, mais c'est ici que ça devient réel — et sur
        une machine qui n'est pas la nôtre. La ligne dit donc où, quoi, et
        combien, avant le mot de passe sudo que l'hôte va demander."""
        print(f"\n  {t('Proxmox host')} : {self._pve_label(host)}")
        print(
            f"  {t('storage')} {spec['storage']}   "
            f"{t('bridge')} {spec['bridge']}   [{spec['res_label']}]"
        )
        ballon = spec.get("balloon")
        if ballon is None:
            min_ram = ""
        elif ballon:
            min_ram = f" ({t('RAM min')} {ballon} Mo)"
        else:
            min_ram = f" ({t('no balloon')})"
        for vm in spec["vms"]:
            print(
                f"    {vm['name']:32} {t('VMID')} {vm['vmid']}   "
                f"{vm['vcpus']} vCPU  {vm['ram']} Mo{min_ram}"
                f"{self._pve_hotplug_note(spec, vm['ram'])}  {vm['disk']}   "
                f"{(vm.get('ipconfig') or '').replace('ip=', '')}"
            )
        print(f"  {self._qemu_login_line(spec)}")
        if spec.get("keep_login_in_vm"):
            print(
                f"  {t('Password kept in the VM, read it with:')} {VM_LOGIN_READ_CMD}"
            )
        if spec.get("install"):
            print(
                f"  ERPLibre : {spec['install'].get('label') or ''}"
                f"  ({spec['install'].get('branch')})"
            )
            # La VM CLONE la branche depuis le dépôt distant : tout ce qui
            # tourne dedans — install_proxmox.sh compris — vient de là, pas
            # d'ici. Un correctif non poussé est invisible pour elle.
            for ligne in self._qemu_branch_gap_lines(
                spec["install"].get("branch") or ""
            ):
                print(f"  {ligne}")
        return self._is_yes_default_yes(input(f"\n{t('Deploy this VM now? (Y/n): ')}"))

    def _pve_after_create(
        self,
        host,
        spec,
        reussies,
        cle_locale,
        coupee=False,
        debut=None,
        session=None,
        remplace=False,
        entrees=None,
    ):
        """Ce qui suit la création : l'adresse, ~/.ssh/config, l'installation.

        `coupee` et `debut` suivent jusqu'à l'installateur : le premier lui
        fait confier la levée de la coupure au guet, le second date le
        déploiement dans le manifeste, où le bilan hors ligne le lit.

        La spec de chaque VM part avec elle dans la session : c'est ce que
        « n » rejoue pour la recréer. `session`, `remplace` et `entrees`
        servent cette recréation : la VM rejoint le suivi ouvert, son entrée
        remplace l'ancienne, et `entrees` reçoit ce que le suivi doit
        relire.

        L'alias et non l'IP dans les étapes suivantes : ssh y lit le rebond
        par l'hôte Proxmox, et le suivi d'installation en a besoin pour
        entrer dans une VM qui n'est pas sur notre réseau."""
        from script.proxmox import proxmox_deploy as pve

        # Prises AVANT la boucle qui pose l'adresse, l'alias et les notes :
        # rien de ce que le déploiement ajoute en route n'appartient aux
        # paramètres de création.
        specs = {
            vm["name"]: self._pve_spec_vm(spec, vm)
            for vm in spec["vms"]
            if vm["name"] in reussies
        }
        # Les domaines LOCAUX : un nom partagé avec l'un d'eux fait dérailler
        # l'alias ssh et le suivi d'installation.
        locaux = set(self._qemu_list_domains())
        try:
            mod_qemu = self._qemu_import_module()
        except Exception:
            mod_qemu = None

        def alias_chaine(nom):
            return self._pve_alias_chaine(host, nom)

        # {nom de VM: alias à utiliser} — le suivi doit passer par l'alias
        # qu'on a RÉELLEMENT écrit, pas par le nom.
        alias = {}
        joignables = []
        ca_cache = self._pve_cache_ca(host)
        # Les VM jointes dont la posture n'a PAS pris, avec la raison. La
        # liste est séparée de `joignables` parce que ces machines existent
        # et doivent figurer au sommaire ; c'est l'installation qu'elles ne
        # reçoivent pas, pas la mention.
        non_confinees = []
        for vm in spec["vms"]:
            if vm["name"] not in reussies:
                continue
            ip = pve.ip_from_ipconfig(vm.get("ipconfig") or "")
            if not ip:
                print(f"\n  {t('Waiting for the VM address…')} {vm['name']}")
                ip = self._pve_guest_ip(vm["vmid"])
            if not ip:
                print(f"  ⚠ {vm['name']} : {t('No address yet. Try [6] later.')}")
                continue
            print(f"  ✓ {vm['name']} : {ip}")
            # Un nom qui existe DÉJÀ comme domaine local est un piège : l'alias
            # ~/.ssh/config serait volé à la VM locale, et le suivi
            # d'installation — qui ré-résout par virsh — irait installer
            # ERPLibre sur ELLE : une VM Proxmox homonyme d'un domaine
            # local lui prend son alias, et l'installation part sur elle.
            noms_alias, vole = self._pve_alias_names(
                vm["name"],
                alias_chaine(vm["name"]),
                locaux,
                host["target"],
            )
            if vole:
                print(
                    f"  ⚠ {t('This name is already taken by')} {vole} :"
                    f" {t('the alias goes to')} {noms_alias[0]}"
                )
            # L'entrée ~/.ssh/config est le SEUL chemin vers cette VM : elle
            # est derrière l'hôte Proxmox (pont interne), donc son adresse
            # n'est pas routable d'ici et seul le rebond y mène. Décochée
            # alors qu'une installation est demandée, l'installation suivie ne
            # pouvait pas entrer — elle est donc écrite quand même, et on le
            # dit. Sans installation ni suivi, le choix est respecté.
            besoin = bool(spec.get("install")) or spec.get("monitor", True)
            if not spec.get("add_ssh_config") and besoin:
                print(f"  → {t('~/.ssh/config written anyway (install)')}")
            if spec.get("add_ssh_config") or besoin:
                self._write_ssh_config_entry(
                    noms_alias,
                    spec.get("user") or VM_USER_DEFAULT,
                    ip,
                    identity_file=self._ssh_private_key(cle_locale),
                    proxy_jump=host["target"],
                    also_drop=self._pve_alias_perime(vm["name"], host["target"]),
                )
                alias[vm["name"]] = noms_alias[0]
                print(f"  ✓ ~/.ssh/config : ssh {noms_alias[0]}")
            vm["adresse"] = ip
            vm["alias"] = alias.get(vm["name"], vm["name"])
            # Une adresse n'est pas une machine prête : cloud-init tourne
            # encore, et sshd n'écoute pas toujours. Les quatre étapes qui
            # suivent passent TOUTES par ssh — sans cette attente, elles
            # échouaient ensemble sur une VM qui n'avait pas fini de naître,
            # et la machine partait sans guide, en UTC, sans autorité et sur
            # le miroir de son image.
            if vm["alias"] and not self._pve_attendre_ssh(vm["alias"]):
                print(f"  ⚠ {t('No ssh answer: guest left as created.')}")
                vm["alias"] = ""
            # Le guide AVANT l'installation : il doit être là même si rien ne
            # s'installe, et l'installation ne le touche pas.
            if vm["alias"] and mod_qemu:
                refus = self._pve_write_guide(vm["alias"], vm, spec, mod_qemu)
                if refus:
                    non_confinees.append((vm["name"], refus))
            if vm["alias"]:
                self._pve_set_timezone(vm["alias"], spec)
                # Après le fuseau et avant l'installation : c'est
                # l'installation qui télécharge.
                if ca_cache:
                    # Le miroir AVANT l'autorité et l'installation : le cache
                    # range ses index sous l'hôte demandé, et une VM qui en
                    # réclame un autre ne retrouve rien de ce qui est gardé.
                    self._pve_set_apt_mirror(vm["alias"], vm, mod_qemu)
                    # Un invité dont le magasin de confiance n'a pas de forme
                    # par fichier ne peut RIEN recevoir : on soustrait son
                    # hôte au cache à la place. L'autorité n'est posée que
                    # lorsqu'il y a quelqu'un pour la recevoir.
                    if not self._pve_cache_bypass_hote(
                        host, vm, hors_ligne=bool(coupee)
                    ):
                        self._pve_set_cache_ca(
                            vm["alias"],
                            vm,
                            ca_cache,
                            hors_ligne=bool(coupee),
                        )
                # Après la création, qui a posé l'écran accéléré : l'accès au
                # nœud de rendu est une affaire de COMPTE, et il se donne
                # dans l'invité.
                if spec.get("gpu3d"):
                    self._pve_set_gpu_groups(
                        vm["alias"],
                        spec.get("user") or VM_USER_DEFAULT,
                        mod_qemu,
                    )
            joignables.append(vm)
        install = spec.get("install")
        # Rendu à l'appelant pour son sommaire : lui seul sait ce qui a été
        # RÉELLEMENT joint.
        resultat = list(joignables)
        # LA RÈGLE D'OR, AU DERNIER INSTANT OÙ ELLE PEUT ENCORE TENIR. Une
        # VM dont les règles de sortie ne se sont pas chargées n'est pas
        # confinée. Elle reste dans le sommaire — elle EXISTE, et il faut
        # aller la défaire — mais elle ne reçoit ni installation ni suivi :
        # les deux se lisent comme une machine en service.
        for nom, raison in non_confinees:
            print(f"  ✗ {nom} : {raison}")
        if non_confinees:
            print(f"  ✗ {t('Not installed: these are not confined.')}")
            ecartes = {nom for nom, _ in non_confinees}
            joignables = [vm for vm in joignables if vm["name"] not in ecartes]
        # Le suivi vient du DÉPLOIEMENT, pas de l'installation — même règle
        # qu'en QEMU/KVM. Sans elle, la case « Suivre l'installation » ne
        # commandait rien : décochée, le tableau de bord s'ouvrait quand
        # même ; cochée sans rien à installer, il ne s'ouvrait jamais.
        # Une recréation rejoint TOUJOURS le suivi qui l'a demandée.
        suivi = spec.get("monitor", True) or bool(session)
        if not joignables or not (install or suivi):
            return resultat
        noms = [vm["name"] for vm in joignables]
        if install:
            print(f"  {install.get('label') or ''}")
        # Une commande PAR VM dès qu'elles diffèrent : un Proxmox imbriqué
        # installe son hyperviseur, ses voisines ERPLibre. Une commande
        # unique en aurait imposé une aux deux.
        commun = (install or {}).get("cmd") or ""
        cartes = {vm["name"]: (vm.get("install_cmd") or commun) for vm in joignables}
        finale = cartes if self._qemu_per_vm(cartes, commun) else commun
        branche = (install or {}).get("branch") or ""
        # Même règle pour la branche et pour le type de VM : depuis que le
        # plan les porte PAR RANGÉE, lire la seule valeur commune revenait à
        # jeter le choix. Un parc mixte — un hyperviseur imbriqué à côté de VM
        # ERPLibre — est justement ce qu'on déploie ici le plus souvent.
        branches_vm = {vm["name"]: (vm.get("branch") or branche) for vm in joignables}
        if self._qemu_per_vm(branches_vm, branche):
            branche = branches_vm
        bureau = spec.get("desktop") or ""
        bureaux = {vm["name"]: vm.get("desktop", bureau) or "" for vm in joignables}
        if self._qemu_per_vm(bureaux, bureau):
            bureau = bureaux
        # Le compte du déploiement : toutes ces VM viennent d'être créées
        # avec lui. Le clair ne vient que de la mémoire du processus.
        compte = spec.get("user") or VM_USER_DEFAULT
        garder = bool(spec.get("keep_login_in_vm"))
        secret = self._qemu_vm_password(spec)
        if suivi:
            # Rien à installer ? La commande distante regarde alors la VM
            # ARRIVER (cloud-init, puis relevé système) : c'est ce que le
            # tableau de bord montre.
            #
            # La carte des hôtes suit : sans elle, les colonnes vivantes
            # (état, durée, écrit/s, RAM, disque) restaient VIDES pour une VM
            # posée sur un Proxmox distant — elles viennent de virsh, qui ne
            # connaît pas cet hôte.
            cartes_pve = {
                vm["name"]: {
                    "target": host["target"],
                    "sudo": host.get("sudo") or "",
                    "jump": host.get("jump") or "",
                    "vmid": vm.get("vmid"),
                    # L'adresse INTERNE : elle n'est pas routable d'ici, mais
                    # elle l'est depuis l'hôte. Avec le rebond, le tableau de
                    # bord entre dans la VM sans dépendre de ~/.ssh/config.
                    "addr": vm.get("adresse") or "",
                }
                for vm in joignables
                if vm.get("vmid")
            }
            lancees = self._qemu_install_erplibre_monitored(
                noms,
                branche,
                {n: alias.get(n, n) for n in noms},
                finale,
                # Les réglages du système invité, qui n'atteignaient pas la
                # commande distante : la VM naissait serveur nu, sans outils.
                prod=bool(spec.get("prod")),
                desktop=bureau,
                # L'AGENT CHOISI, et non celui par défaut. Le choix se fait
                # à l'écran et voyage jusqu'ici dans la spec — il était jeté
                # à l'appel, et la VM recevait l'agent de repli quelle que
                # soit la réponse. Rien ne le disait : les deux agents
                # s'installent sans bruit.
                ai_agent=spec.get("ai_agent") or "",
                python_provider=spec.get("python_provider") or "",
                app_store=spec.get("app_store") or "deb",
                vm_tools=spec.get("vm_tools") or (),
                pve=cartes_pve,
                guet_hors_ligne=coupee,
                deploy_started=debut,
                # La coupure TENUE, et non la case de la spec : c'est elle
                # qui fait qu'une réussite prouve le hors ligne.
                hors_ligne=bool(coupee),
                # Ce que sont ces VM, pris de la SPEC. Le suivi le demandait
                # à virsh, qui ne connaît que les domaines d'ici.
                meta={
                    vm["name"]: (
                        vm.get("distro"),
                        vm.get("version"),
                        vm.get("arch") or "amd64",
                    )
                    for vm in joignables
                },
                # Ce que l'hôte a DÉCIDÉ pour chaque VM avant de lancer
                # l'installation. Sans cela, le journal ne porte que le
                # symptôme, et la cause reste sur une console qui défile.
                notes={
                    vm["name"]: vm.get("notes") or []
                    for vm in joignables
                    if vm.get("notes")
                },
                session=session,
                specs=specs,
                remplace=remplace,
                users=dict.fromkeys(noms, compte),
                created=set(noms),
                keep_login=garder,
                vm_password=secret,
            )
            if entrees is not None and session:
                entrees.extend(lancees or [])
            return resultat
        # Sans suivi mais avec quelque chose à installer : en série, sortie à
        # l'écran. C'est le pendant exact de la voie QEMU/KVM.
        etiquette = branche if isinstance(branche, str) else t("per VM")
        print(f"\n{t('Installing ERPLibre on each VM')} ({etiquette})…")
        for vm in joignables:
            self._qemu_install_erplibre_vm(
                vm["name"],
                cle_locale,
                branches_vm.get(vm["name"], ""),
                alias.get(vm["name"], vm["name"]),
                vm.get("install_cmd") or commun,
                bool(spec.get("prod")),
                desktop=bureaux.get(vm["name"], ""),
                # Même raison que la voie suivie : le choix est dans la
                # spec, et il était jeté ici.
                ai_agent=spec.get("ai_agent") or "",
                python_provider=spec.get("python_provider") or "",
                app_store=spec.get("app_store") or "deb",
                vm_tools=spec.get("vm_tools") or (),
                user=compte,
                keep_login=garder,
                vm_password=secret,
            )
        return resultat

    def _pve_spec_vm(self, spec, vm):
        """La spec de recréation d'UNE VM.

        Celle du déploiement réduite à cette VM (_qemu_spec_vm), copiée par
        JSON — c'est sous cette forme qu'elle est gardée —, et sans ce que le
        déploiement y a ajouté en route : la clé posée sur l'hôte, l'adresse,
        l'alias et les notes. Le VMID et l'ipconfig restent : la recréation
        reprend le même numéro, donc sur un pont interne la même adresse."""
        reduite = json.loads(json.dumps(self._qemu_spec_vm(spec, vm)))
        reduite.pop("sshkey_path", None)
        for une in reduite.get("vms") or []:
            for cle in ("adresse", "alias", "notes"):
                une.pop(cle, None)
        return reduite

    @contextlib.contextmanager
    def _pve_host_pinned(self, host):
        """L'hôte retenu est `host` le temps du bloc, puis redevient ce qu'il
        était. Les lectures de la création passent par _pve_host() : sans
        cela, elles iraient à l'hôte mémorisé dans les préférences, qui peut
        être un autre hyperviseur — ou poser la question de l'hôte."""
        avant = getattr(self, "_pve_host_cache", None)
        self._pve_host_cache = host
        try:
            yield
        finally:
            self._pve_host_cache = avant

    def _pve_deploie_spec(self, spec, session):
        """Recrée, pour le suivi ouvert sur `session`, la VM Proxmox de
        `spec` : le pendant de _qemu_deploie_spec.

        Ni coupure hors ligne ni confirmation : le suivi refuse une session
        hors ligne et une coupure tenue ailleurs avant d'arriver ici. sudo n'y
        demande rien — il tourne dans un fil, derrière l'écran du suivi."""
        mod = self._qemu_import_module()
        with (
            qemu_privilege.sudo_non_interactif(),
            self._pve_host_pinned(spec["host"]),
        ):
            return self._pve_deploy_spec(
                spec["host"],
                spec,
                mod,
                session=session,
                remplace=bool(spec.get("recreate")),
            )

    @staticmethod
    def _pve_hotplug_note(spec, ram):
        """« [mémoire à chaud] » pour le récapitulatif, et la RAM que
        create_cmds posera quand l'arrondi aux modules la change ; '' sans
        mémoire à chaud."""
        from script.proxmox import proxmox_deploy as pve

        if not spec.get("memory_hotplug"):
            return ""
        modules = pve.dimm_total(ram, up=True)
        if modules == ram:
            return f" [{t('memory hotplug')}]"
        return f" [{t('memory hotplug')} → {modules} Mo]"

    def _pve_ask_balloon(self, rams):
        """Invite « RAM min (ballon) » ; rend des Mo, 0, ou None si vide.

        Même règle que le champ du formulaire : `balloon_min`, contre la RAM
        de chaque VM de `rams` (en Mo). Une valeur refusée affiche la raison
        et repose la question ; 0 retire le périphérique ballon, et le dit.
        """
        from script.todo.deploy_form_lib import balloon_min

        aide = t(
            "Proxmox starts the VM at this minimum and grows it toward the"
            " RAM, 100 MiB every 10 s, while the node stays under its"
            " ballooning target (80% by default)."
        )
        print(f"  {aide}")
        while True:
            raw = input(
                t("RAM min (balloon), empty = none, 0 = no balloon device (e.g. 2G): ")
            )
            mib, erreur = balloon_min(raw, [{"ram": r} for r in rams])
            if erreur:
                print(f"  ⚠ {erreur}")
                continue
            if mib == 0:
                print(f"  {t('0: the VM gets no balloon device')}")
            return mib

    def _pve_deploy_prompts(self, dry_run=False):
        """Déploie une VM SUR l'hôte Proxmox choisi, par questions.

        Le catalogue d'images est celui du dépôt (le même que QEMU/KVM) : c'est
        une connaissance locale, indépendante de l'hyperviseur. Tout le reste
        part sur l'hôte — téléchargement compris, puisque c'est là que le
        disque sera écrit.
        """
        from script.proxmox import proxmox_deploy as pve

        host = self._pve_host()
        if not host:
            return
        mod = self._qemu_import_module()
        # LA POSTURE EN TÊTE, et le refus tout de suite : rien de ce qui
        # suit n'en dépend, et un couple incohérent ferait répondre à tout
        # le questionnaire avant de l'apprendre. `after_boot` parce que sur
        # cet hôte les règles n'arrivent qu'une fois la machine debout.
        posture = self._deploy_ask_posture(after_boot=True)
        if self._pve_posture_refused(posture):
            return
        distro = self._qemu_prompt_distro()
        version = self._qemu_prompt_version(distro)
        arch = "amd64"
        nom = (
            input(t("VM name (default: erplibre-<distro>): ")).strip()
            or f"erplibre-{distro}"
        )
        memoire = self._qemu_ask_ram(t("RAM in MB, blank = 4096"), 4096) or 4096
        vcpus = self._qemu_ask_cpu(t("vCPU, blank = 2"), 2, os.cpu_count() or 2) or 2
        ballon = self._pve_ask_balloon([memoire])
        a_chaud = self._is_yes(
            input(t("Memory hotplug, to raise the RAM while the VM runs? (y/N): "))
        )
        if a_chaud:
            note = self._pve_hotplug_note({"memory_hotplug": True}, memoire)
            print(f"  {note.strip()}")
        disque = input(t("Disk size (default 32G): ")).strip() or "32G"

        # Stockage et pont : demandés à l'HÔTE, jamais devinés. « local-lvm »
        # n'existe pas partout, et un pont inventé fait échouer « qm create ».
        _c, out = self._pve_show("pvesm status --content images", quiet=True)
        stockages = pve.parse_storages(out)
        _c, out = self._pve_show("ip -o link show type bridge", quiet=True)
        ponts = pve.parse_bridges(out)
        _c, cfg_reseau = self._pve_show("cat /etc/network/interfaces", quiet=True)
        infos_ponts = pve.parse_bridge_config(cfg_reseau)
        stockage = pve.pick_storage(stockages)
        pont = pve.pick_bridge(ponts)
        if not stockage:
            print(f"\n  ✗ {t('No storage able to hold a VM disk.')}")
            # Le symptôme ne suffit pas : dire la CAUSE quand on la connaît,
            # puis proposer d'y remédier. Une seule sonde pour les deux.
            etat_pve, quoi_pve = self._pve_cluster_state(host)
            for ligne in self._pve_cluster_reason(host, etat_pve, quoi_pve):
                print(f"  {ligne}")
            if not self._pve_offer_cluster_fix(host, etat_pve, quoi_pve):
                return
            _c, out = self._pve_show("pvesm status --content images", quiet=True)
            stockage = pve.pick_storage(pve.parse_storages(out))
            if not stockage:
                print(f"  ✗ {t('No storage able to hold a VM disk.')}")
                return
        if not pont and not dry_run:
            pont = self._pve_offer_bridge()
            if not pont:
                return
            _c, cfg_reseau = self._pve_show("cat /etc/network/interfaces", quiet=True)
            infos_ponts = pve.parse_bridge_config(cfg_reseau)
        elif not pont:
            pont = pve.INTERNAL_BRIDGE
        # Le VMID D'ABORD : l'adresse d'un pont interne s'en déduit, et
        # l'afficher avant de l'avoir choisi ne pouvait pas marcher.
        vms = self._pve_vms()
        if vms is None:
            print(f"\n  ✗ {t('Unreadable VM list: « qm list » failed.')}")
            sans_elle = t(
                "Without it the next free VMID is unknown: nothing is created."
            )
            print(f"  {sans_elle}")
            return
        armee, reserves = self._pve_reserves()
        if armee and reserves is None:
            self._pve_dire_plan_illisible()
            return
        vmid = pve.next_vmid(vms, reserves=reserves or ())
        ipconfig = pve.ipconfig_for(infos_ponts.get(pont, {}), vmid)
        print(f"\n  {t('storage')} : {stockage}   ({len(stockages)} {t('offered')})")
        print(f"  {t('bridge')}  : {pont}")
        print(f"  {t('address')} {ipconfig}")
        print(f"  VMID    : {vmid}")

        # L'installation est demandée AVANT la création parce qu'elle DÉCIDE
        # de la taille du disque : « qm create » la fige, et une marge posée
        # ensuite n'existe pas. C'est aussi ce qui la fait entrer dans
        # l'aperçu, qui montre alors le disque réellement demandé.
        install = None
        if self._is_yes_default_yes(
            input(f"\n{t('Install ERPLibre on it? (Y/n): ')}")
        ):
            branch = self._qemu_pick_branch()
            label, cmd = self._qemu_pick_install_profile(distro)
            print(f"  {label}")
            install = {"branch": branch, "cmd": cmd, "label": label}

        # LES RÉGLAGES DE L'INVITÉ, par la même invite que la voie libvirt.
        # Cette voie n'en posait AUCUN : la VM naissait serveur nu, dans le
        # magasin par défaut, sans outil, et son disque était taillé sans la
        # marge d'un bureau — que « qm create » fige pour de bon. Le
        # fragment est posé AVANT la création pour cette raison.
        # La VM telle qu'on la décrit AVANT les réglages de l'invité :
        # l'invite partagée renomme la machine selon le type choisi — sans
        # suffixe, une VM graphique et sa jumelle serveur portent le même
        # nom — et c'est ce nom-là qui doit voyager ensuite.
        vm_demande = {"name": nom, "arch": arch, "distro": distro}
        invite = self._deploy_ask_guest([vm_demande])
        nom = vm_demande["name"]

        cle_locale = self._qemu_default_ssh_key()
        # Le DNS de l'hôte, pour les VM en adresse fixe : « --ipconfig0 » ne
        # porte aucun résolveur, et sans lui la machine route sans rien
        # résoudre — « apt update » échoue alors sans que rien ne l'explique.
        _c, resolv = self._pve_show(pve.RESOLV_CMD, quiet=True)
        vm = {
            "name": nom,
            "vmid": vmid,
            "distro": distro,
            "version": version,
            "arch": arch,
            "ram": memoire,
            "vcpus": vcpus,
            "disk": disque,
            # Le type de VM vient de l'invite partagée : c'est lui qui
            # décide du suffixe du nom et de la marge de disque.
            "desktop": vm_demande.get("desktop") or "",
            "install_cmd": "",
            # DHCP sur un pont qui donne sur le LAN, adresse FIXE sur un pont
            # interne : là, aucun serveur DHCP ne répondrait et la VM
            # resterait muette.
            "ipconfig": ipconfig,
        }
        spec_finale = {
            "host": host,
            "storage": stockage,
            "bridge": pont,
            "res_label": "",
            "vms": [vm],
            "existing": [],
            "user": VM_USER_DEFAULT,
            "sshkey_path": "/root/.ssh/erplibre-deploy.pub",
            "nameservers": pve.parse_nameservers(resolv),
            "ssh_key": cle_locale or "",
            "add_ssh_config": True,
            "install": install,
            "monitor": True,
            # La RAM min du ballon et l'ajout de RAM à chaud :
            # _pve_vm_commands les lit dans la spec, pas dans la VM.
            "balloon": ballon,
            "memory_hotplug": a_chaud,
            # LE FRAGMENT DE L'INVITÉ : fuseau, locale, type de VM,
            # magasin, outils, interpréteur Python, agent de code et
            # identité git. Les mêmes clés que l'écran, par les mêmes
            # questions que la voie libvirt.
            **invite,
            # LE FRAGMENT JUSQU'ICI : c'est cette spec que lit le guide, et
            # le guide qui rend puis arme les règles. Refuser le couple
            # incohérent sans la transmettre laissait cette voie créer la VM
            # et n'en poser aucune, quelle que soit la posture choisie.
            **posture,
        }
        # LE CONSTRUCTEUR DE L'ÉCRAN, et non une description jumelle : une
        # règle ajoutée à « qm create » ne vaut que là où on l'écrit, et
        # celle-ci est la voie qu'on relit le moins. Deux s'y étaient déjà
        # perdues — le DNS de l'hôte et la marge de disque d'ERPLibre.
        etapes = self._pve_vm_commands(mod, vm, spec_finale)
        # La taille effective, et non celle qui a été tapée : une marge
        # ajoutée en silence se découvre au premier « df », sur une machine
        # dont le disque ne se reprend plus sans frais.
        taille = self._pve_disk_with_margin(vm, spec_finale)
        if taille != disque:
            print(
                f"  {t('disk')}    : {taille}  ({disque} +"
                f" {t('margin for what will be installed')})"
            )
        if dry_run:
            print(f"\n── {t('Would run on')} {host['target']} ──")
            print(f"  # {t('SSH key ->')} {spec_finale['sshkey_path']}")
            for cmd in etapes:
                print(f"  {cmd}")
            return
        if not self._is_yes_default_yes(input(f"\n{t('Deploy this VM now? (Y/n): ')}")):
            print(t("Cancelled."))
            return
        if cle_locale and not self._pve_push_key(cle_locale):
            print(f"  ⚠ {t('SSH key not pushed: password login only.')}")
            spec_finale.pop("sshkey_path", None)
            etapes = self._pve_vm_commands(mod, vm, spec_finale)
        for cmd in etapes:
            code, _out = self._pve_show(cmd, timeout=1800)
            if code:
                print(f"\n  ✗ {t('Step failed, stopping here.')}")
                return
        # Adresse fixe : c'est nous qui l'avons donnée, inutile de la
        # chercher. La découverte ne sert qu'au DHCP.
        ip = pve.ip_from_ipconfig(ipconfig)
        if ip:
            print(f"\n  {t('address given at creation:')} {ip}")
        else:
            print(f"\n  {t('Waiting for the VM address…')}")
            ip = self._pve_guest_ip(vmid)
        if not ip:
            print(f"  ⚠ {t('No address yet. Try [6] later.')}")
            return
        # ÉPILOGUE COMMUN avec l'écran, au lieu de le redire ici : cette voie
        # avait vieilli en silence — pas de protection de l'alias contre un
        # domaine local homonyme, pas de guide de connexion, pas de bloc
        # « pve » (donc aucune colonne vivante dans le suivi), pas de
        # sommaire. Trouvé par l'audit, jamais à l'usage.
        joignables = self._pve_after_create(
            host, spec_finale, [nom], cle_locale
        )
        self._pve_print_summary(spec_finale, joignables or [], "")

    def _pve_ssh_config(self):
        """Écrit une entrée ~/.ssh/config par VM de l'hôte, avec l'hôte
        Proxmox en ProxyJump — sans quoi ces VM ne sont joignables d'ici que
        si leur réseau est routé jusqu'à nous."""
        host = self._pve_host()
        if not host:
            return
        vms = self._pve_vms()
        if vms is None:
            print(f"\n  ✗ {t('Unreadable VM list: « qm list » failed.')}")
            return
        vms = [v for v in vms if v["status"] == "running"]
        if not vms:
            print(f"\n{t('No running VM on this Proxmox host.')}")
            return
        cle = self._ssh_private_key(self._qemu_default_ssh_key())
        # Les domaines LOCAUX : un nom partagé avec l'un d'eux ne doit pas lui
        # voler son alias — même règle que le déploiement.
        locaux = set(self._qemu_list_domains())
        # Seule la recherche des adresses part en fils, _PVE_PARALLELE à la
        # fois : elle ne fait que des ssh muets (quiet=True) vers l'hôte déjà
        # résolu. L'écriture de ~/.ssh/config reste en série, dans l'ordre de
        # `vms` : _pve_alias_perime relit ce que l'entrée d'avant a écrit.
        with ThreadPoolExecutor(max_workers=self._PVE_PARALLELE) as pool:
            ips = list(
                pool.map(lambda vm: self._pve_guest_ip(vm["vmid"], attente=0), vms)
            )
        for vm, ip in zip(vms, ips):
            if not ip:
                print(f"  ⚠ {vm['name']} : {t('no address, skipped')}")
                continue
            noms, vole = self._pve_alias_names(
                vm["name"],
                self._pve_alias_chaine(host, vm["name"]),
                locaux,
                host["target"],
            )
            if vole:
                print(
                    f"  ⚠ {t('This name is already taken by')} {vole} :"
                    f" {t('the alias goes to')} {noms[0]}"
                )
            # Ces VM existent déjà : leur compte vient de ce que le suivi ou
            # ~/.ssh/config ont noté pour elles, le défaut sinon.
            compte = (
                self._qemu_session_user(
                    vm["name"],
                    {"target": host["target"], "vmid": vm.get("vmid")},
                )
                or next(
                    filter(None, map(self._qemu_ssh_config_host_user, noms)),
                    "",
                )
                or self.QEMU_VM_USER
            )
            self._write_ssh_config_entry(
                noms,
                compte,
                ip,
                identity_file=cle,
                proxy_jump=host["target"],
                also_drop=self._pve_alias_perime(vm["name"], host["target"]),
            )
            print(f"  ✓ ssh {noms[0]}   ({ip} {t('through')} {host['target']})")

    def _pve_test_vm(self):
        """Ouvre Odoo (:8069) d'une VM Proxmox dans un navigateur en ligne.

        Même chose que pour QEMU, à ceci près que l'adresse vient de l'hôte
        Proxmox et non de libvirt — et qu'elle n'est joignable d'ici que si son
        réseau l'est. On le dit plutôt que d'ouvrir une page vide.
        """
        vm = self._pve_pick_vm(garde=coexistence.AUCUNE)
        if not vm:
            return
        ip = self._pve_guest_ip(vm["vmid"], attente=30)
        if not ip:
            print(f"\n  ⚠ {t('No address for this VM.')}")
            return
        if not self._qemu_ip_reachable(ip, port=8069, timeout=3):
            print(f"\n  ⚠ {ip}:8069 {t('unreachable from here.')}")
            print(f"  → {t('Use [13] to add a ProxyJump entry, then a tunnel.')}")
            return
        navigateur = self._qemu_choose_cli_browser()
        if not navigateur:
            return
        url = f"http://{ip}:8069"
        print(f"→ {navigateur} {url}")
        os.system(f"{navigateur} {shlex.quote(url)}")

    def _pve_verify_egress(self):
        """La posture d'une VM Proxmox, RELUE dans la VM, quand on le demande.

        LE CHEMIN PROXMOX NE RELISAIT JAMAIS. La voie libvirt sonde une fois
        au déploiement et autant de fois qu'on le demande ; ici, le seul
        verdict venait du code de retour du lot qui pose et charge. Un
        rechargement qui échoue à un démarrage ULTÉRIEUR — l'analyseur
        retiré, un fichier de règles réécrit — laisse alors la machine
        debout et sortante, et rien ne le dit.

        La sonde est celle du déploiement, mot pour mot : elle rend toujours
        0 et répond par un mot, de sorte qu'un transport muet se distingue
        d'une table absente. Ce qui n'a pas été lu vaut « non lu », jamais
        « chargé ».
        """
        from script.todo import deploy_verify
        from script.todo import devstack_report as report

        host = self._pve_host()
        if not host:
            return
        vm = self._pve_pick_vm(garde=coexistence.AUCUNE)
        if not vm:
            return
        alias = self._pve_alias_chaine(host, vm["name"])
        _code, sortie = self._pve_ssh(alias, posture_plan.probe_command())
        lu = posture_plan.parse_probe(sortie)
        couches = list(deploy_verify.egress_layers(lu))
        print()
        print(report.render_layers(couches, subject=vm["name"]))
        return report.aggregate_layers(couches)

    def _pve_example(self):
        """Exemple de séquence, sans rien exécuter : de quoi voir ce que
        l'outil enverrait sur l'hôte."""
        from script.proxmox import proxmox_deploy as pve

        spec = {
            "name": "demo-vm",
            "memory": 4096,
            "vcpus": 2,
            "disk": "32G",
            "storage": "local-lvm",
            "bridge": "vmbr0",
            "image": "debian-13-generic-amd64.qcow2",
            "sshkey_path": "/root/.ssh/erplibre-deploy.pub",
        }
        print(f"\n── {t('Example: demo-vm, Debian 13, on a Proxmox host')} ──")
        print(f"  {pve.image_fetch_cmd('https://…/debian-13.qcow2', spec['image'])}")
        for cmd in pve.create_cmds(101, spec):
            print(f"  {cmd}")

    def _pve_stats(self):
        """État de l'hôte et de ses VM, en une page."""
        host = self._pve_host()
        if not host:
            return
        print(f"\n══ {t('Proxmox host:')} {self._pve_label(host)} ══")
        for titre, cmd in (
            (t("uptime"), "uptime"),
            (t("memory"), "free -h | head -2"),
            (t("storages"), "pvesm status"),
        ):
            code, out = self._pve_show(cmd, quiet=True)
            print(f"\n── {titre} ──")
            print((out or "").rstrip() if code == 0 else f"  ⚠ {out.strip()}")
        self._pve_list()

    def prompt_execute_proxmox(self):
        """Sous-menu Proxmox VE : l'équivalent du menu QEMU/KVM, mais sur un
        hôte DISTANT. La première question est donc « lequel ? » — et la
        réponse est retenue pour toute la session."""
        print(f"🤖 {t('Deploy a virtual machine on Proxmox VE!')}")
        if not self._pve_host():
            return False
        choices = [
            {"section": t("Deployment")},
            {"prompt_description": t("Deploy a VM on the Proxmox host")},
            {"prompt_description": t("Preview a deployment (dry-run, nothing sent)")},
            {"prompt_description": t("Download a cloud image on the host")},
            {"prompt_description": t("Reopen install monitoring (last run / history)")},
            {"section": t("Manage")},
            {"prompt_description": t("List VMs (qm list)")},
            {"prompt_description": t("Show a VM IP address")},
            {"prompt_description": t("Open the console on a VM")},
            {"prompt_description": t("Resize a VM disk")},
            {"prompt_description": t("Delete VM(s)")},
            {"prompt_description": t("Clean up (orphan disks)")},
            {"prompt_description": t("Test a VM (open Odoo in a CLI browser)")},
            {"prompt_description": t("Statistics (host and VMs)")},
            {"prompt_description": t("SSH configuration (~/.ssh/config, ProxyJump)")},
            {"prompt_description": t("Remote desktop tunnel (VNC/RDP over SSH)")},
            {"prompt_description": t("Android emulator (start, tunnel, scrcpy)")},
            {"prompt_description": t("USB devices (Stream Deck)")},
            {"section": t("Catalog")},
            {"prompt_description": t("List available images and their specs")},
            {"prompt_description": t("Proxmox - example sequence (dry-run)")},
            {"section": t("Host")},
            {"prompt_description": t("Change the Proxmox host")},
            {"section": t("Posture")},
            # DÉCLARÉE PAR « method », et posée EN FIN DE LISTE. La chaîne
            # d'elif au-dessus est numérotée à la main : insérer une entrée
            # au milieu décalerait toutes les suivantes, et chaque numéro
            # tapé porterait sur la voisine. Au-delà de la chaîne, le repli
            # lit la clé et appelle la méthode par son nom.
            {
                "prompt_description": t(
                    "Verify a VM's egress posture, layer by layer"
                ),
                "method": "_pve_verify_egress",
            },
            {
                "prompt_description": t(
                    "VMID collisions between the cluster and a Set-OPS plan"
                ),
                "method": "_pve_collisions",
            },
        ]
        # Même extension que le menu QEMU/KVM : ce que todo.json ajoute
        # s'affiche à la suite et se lance par son numéro.
        supplement = self.config_file.get_config("proxmox_from_makefile")
        if supplement:
            choices.extend(supplement)
        help_info = self.fill_help_info(choices)
        while True:
            hote = self._pve_host(ask=False)
            print(f"\n  {t('Proxmox host:')} {self._pve_label(hote) or '-'}")
            status = click.prompt(help_info)
            print()
            if status == "0":
                return False
            elif status == "1":
                self._pve_deploy()
            elif status == "2":
                self._pve_deploy(dry_run=True)
            elif status == "3":
                self._pve_fetch_image()
            elif status == "4":
                self._qemu_reopen_monitor()
            elif status == "5":
                self._pve_list()
            elif status == "6":
                self._pve_vm_ip()
            elif status == "7":
                self._pve_console()
            elif status == "8":
                self._pve_resize()
            elif status == "9":
                self._pve_delete()
            elif status == "10":
                self._pve_cleanup()
            elif status == "11":
                self._pve_test_vm()
            elif status == "12":
                self._pve_stats()
            elif status == "13":
                self._pve_ssh_config()
            elif status == "14":
                # Les VM Proxmox sont dans ~/.ssh/config (entrée 13) : le
                # tunnel du menu QEMU les y trouve, rebond compris.
                self._qemu_tunnel_menu()
            elif status == "15":
                self._qemu_emulator_menu()
            elif status == "16":
                self._pve_usb()
            elif status == "17":
                self._qemu_list_images()
            elif status == "18":
                self._pve_example()
            elif status == "19":
                self._pve_forget_host()
                self._pve_pick_host()
            elif not self._menu_dispatch_extra(choices, status):
                print(t("Command not found !"))

    def _pve_fetch_image(self):
        """Télécharge une image cloud SUR l'hôte Proxmox.

        Là et pas ici : c'est sur l'hôte que le disque sera écrit, et faire
        descendre 325 Mio chez soi pour les renvoyer doublerait le transfert.
        """
        from script.proxmox import proxmox_deploy as pve

        mod = self._qemu_import_module()
        distro = self._qemu_prompt_distro()
        version = self._qemu_prompt_version(distro)
        code = mod.DISTROS[distro][0][version][0]
        url = mod.image_url(distro, code, "amd64", version)
        nom = mod.default_image_name(distro, code, "amd64", version)
        print(f"\n  {nom}\n  {url}")
        # La somme, ici comme au déploiement : une image téléchargée d'avance
        # est celle qu'un déploiement futur trouvera « déjà présente », et il
        # ne la regardera pas mieux que celui-ci.
        self._pve_show(
            pve.image_fetch_cmd(url, nom, sha256=mod.pinned_sha256(distro)),
            timeout=1800,
        )
