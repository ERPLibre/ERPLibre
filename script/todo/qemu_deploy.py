#!/usr/bin/env python3
# © 2021-2026 TechnoLibre (http://www.technolibre.ca)
# License AGPL-3.0 or later (http://www.gnu.org/licenses/agpl)
"""Menu QEMU/KVM : d\u00e9cider et lancer un d\u00e9ploiement.\n\nLe chemin complet d'une cr\u00e9ation : les ressources (pr\u00e9r\u00e9glages vCPU/RAM/disque\net saisie libre), le plan et son r\u00e9capitulatif, les v\u00e9rifications de l'h\u00f4te\n(groupe libvirt, KVM), le contexte du formulaire TUI, la collecte en ligne, et\nl'ex\u00e9cution d'une spec \u2014 la M\u00caME structure quelle que soit l'interface, ce qui\npermet aux invites et au formulaire de partager tout le reste.\n\nFronti\u00e8re claire : ici on d\u00e9cide ; dans qemu_install.py on \u00e9crit ce qui sera\nex\u00e9cut\u00e9 dans l'invit\u00e9."""

import contextlib
import fcntl
import getpass
import grp
import json
import os
import shlex
import signal
import subprocess
import sys
import threading
import time

from script.todo import todo_prefs, ui
from script.todo.deploy_form_lib import (
    VM_LOGIN_READ_CMD,
    VM_PASSWORD_DEFAULT,
    VM_USER_DEFAULT,
    VmSecret,
)
from script.todo.qemu_privilege import (
    needs_sudo,
    sudo_non_interactif,
    sudo_prefix,
)
from script.todo.todo_i18n import get_lang, t


class _SansInternetImpossible(Exception):
    """La coupure demandée n'a pas pu être posée : rien n'est déployé.

    Une exception et non un code de retour : le déploiement est enveloppé
    d'un gestionnaire de contexte, et seule une exception l'empêche d'entrer
    dans le bloc.
    """


class QemuDeployMixin:
    """Menu QEMU/KVM : d\u00e9cider et lancer un d\u00e9ploiement.\n\nLe chemin complet d'une cr\u00e9ation : les ressources (pr\u00e9r\u00e9glages vCPU/RAM/disque\net saisie libre), le plan et son r\u00e9capitulatif, les v\u00e9rifications de l'h\u00f4te\n(groupe libvirt, KVM), le contexte du formulaire TUI, la collecte en ligne, et\nl'ex\u00e9cution d'une spec \u2014 la M\u00caME structure quelle que soit l'interface, ce qui\npermet aux invites et au formulaire de partager tout le reste.\n\nFronti\u00e8re claire : ici on d\u00e9cide ; dans qemu_install.py on \u00e9crit ce qui sera\nex\u00e9cut\u00e9 dans l'invit\u00e9."""

    def _qemu_erplibre_remote_cmd(
        self,
        branch,
        final_cmd=None,
        prod=False,
        desktop=False,
        python_provider="",
        app_store="deb",
        tools=(),
        ai_agent="",
        distro="",
        keep_login=False,
    ):
        """Script exécuté DANS la VM. `branch` à None n'installe QUE le bureau
        — le choix graphique ne dépend pas d'ERPLibre, et une VM peut être
        voulue en bureau seul.

        `final_cmd` par défaut : install_os + install_odoo_18. `prod` :
        installe dans /opt/erplibre (au lieu de ~/git/erplibre) + service
        SELinux confiné. `desktop` : ajoute GNOME et son accès distant.
        `python_provider` : « mise » pour un CPython précompilé, sinon le
        comportement par défaut du dépôt (pyenv, qui compile). `tools` : outils
        de développement cochés (PyCharm, Android Studio, extensions GNOME),
        posés APRÈS ERPLibre — PyCharm a besoin du venv du dépôt pour écrire la
        configuration du projet. `distro` : système de la VM, transmis au bloc
        du bureau, dont les paquets et l'accès distant en dépendent au-delà
        du seul gestionnaire de paquets ; « » quand l'appelant l'ignore.
        `keep_login` : le bloc GNOME Remote Desktop laisse en place le
        fichier du mot de passe après l'avoir relu (voir
        _qemu_grd_remote_cmd)."""
        if not branch:
            # Bureau seul : ni clone ni make, mais on garde le prologue —
            # attente de cloud-init et coupure des mises à jour automatiques,
            # sans quoi le verrou apt ferait échouer l'installation du bureau.
            if not desktop:
                # Rien à installer : le suivi n'a alors qu'à regarder la VM
                # ARRIVER. Un « true » rendait un journal vide et un ✅
                # instantané — et c'est pourquoi le suivi « ne marchait plus »
                # dès qu'on décochait ERPLibre.
                return (
                    "set -e; "
                    + self._qemu_cloud_init_wait()
                    + self._qemu_vm_ready_report()
                )
            # Les outils de la phase « after » vivent DANS le dépôt — la
            # compilation mobile, l'AVD, le script Forgejo. Sans clone, ils
            # n'existent pas ici. Les écarter en silence laissait croire qu'une
            # case cochée avait été honorée : on la NOMME.
            deferred = [
                k
                for k in (tools or ())
                if self._QEMU_VM_TOOLS.get(k, {}).get("phase") == "after"
            ]
            note = (
                f'echo "   ⚠ {t("needs the ERPLibre install, skipped:")}'
                f' {" ".join(deferred)}"; '
                if deferred
                else ""
            )
            # « aidev » n'est pas dans « deferred » : ses installations, elles,
            # ont bien lieu. C'est sa MOITIÉ de pré-configuration qui reste
            # dehors, les hooks et les gabarits vivant dans le dépôt.
            if "aidev" in (tools or ()):
                saute = t("no checkout: git hooks and Claude commands skipped")
                note += f'echo "   ⚠ {saute}"; '
            return (
                "set -e; "
                + self._qemu_cloud_init_wait()
                + self._qemu_no_auto_upgrade(prod, app_store)
                + self._qemu_desktop_remote_cmd(
                    desktop,
                    app_store,
                    distro=distro,
                    keep_login=keep_login,
                )
                + self._qemu_tools_remote_cmd(tools, prod, ai_agent=ai_agent)
                + note
            )
        if not final_cmd:
            final_cmd = f"make install_os && make {self.ERPLIBRE_ODOO_TARGET}"
        # Profils AVEC Odoo (install_odoo*) uniquement : après l'install, on
        # enregistre Odoo comme service systemd (enable + start). Pas pour
        # « ERPLibre seul », « mobile » ni « Déploiement ».
        if "install_odoo" in final_cmd:
            # Le snippet de service est une SUITE d'instructions séparées par
            # « ; ». Collé tel quel après « && », l'opérateur ne lie que la
            # première : tout le reste s'exécute même quand le make a échoué, et
            # comme « systemctl enable » réussit, la commande distante rend 0 —
            # l'install était rapportée ✅ alors qu'elle avait échoué. « set -e »
            # ne rattrape pas : il n'interrompt pas sur un maillon d'une liste
            # « && ». Les accolades font porter le && sur le bloc entier.
            svc = self._qemu_odoo_service_cmd(prod).strip().rstrip(";")
            final_cmd = f"{final_cmd} && {{ {svc}; }}"
        # VM de DÉVELOPPEMENT uniquement : couper les mises à jour automatiques.
        # unattended-upgrades REDÉMARRE le cluster PostgreSQL sous lui-même —
        # « received fast shutdown request » — et une migration Odoo en cours y
        # perd sa connexion : OpenUpgrade s'arrête et la base intermédiaire
        # reste à moitié migrée. Effet secondaire bienvenu : les timers
        # apt-daily ne tiennent plus le verrou apt pendant l'installation. En
        # PROD on ne touche à rien : les correctifs de sécurité automatiques
        # doivent rester actifs.
        no_auto_upgrade = self._qemu_no_auto_upgrade(prod, app_store)
        tools_cmd = self._qemu_tools_remote_cmd(
            tools, prod, "before", ai_agent
        )
        # La compilation mobile vient APRÈS l'installation : elle a besoin du
        # dépôt, du venv d'outils qui synchronise le manifeste, et de node que
        # « make install_os » installe. Liée par « && » et NON gardée, pour que
        # son échec soit celui de la VM.
        after_cmd = self._qemu_tools_remote_cmd(tools, prod, "after")
        # APRÈS le make : sur un dépôt cloné mais pas installé, PyCharm
        # n'écrit AUCUN .idea — son configurateur d'interpréteur Python
        # échoue faute de venv, et il renonce. Le même appel sur un dépôt
        # installé l'écrit en quelques minutes : erplibre.iml, misc.xml,
        # modules.xml, vcs.xml.
        #
        # On ouvre donc quand l'interpréteur existe, puis on demande la
        # configuration explicitement : le pycharm_update() que lance
        # l'installation ne fait rien sans .idea, et PyCharm n'a pas encore
        # été ouvert à ce moment-là.
        open_step = (
            self._qemu_pycharm_project_cmd(prod)
            # Le venv du dépôt, comme le fait update_env_version.
            # pycharm_update() : le script importe xmltodict, absent du python
            # système ; lancé par celui-ci, il s'arrête sur
            # « No module named 'xmltodict' ».
            + "./.venv.erplibre/bin/python "
            "./script/ide/pycharm_configuration.py --init || true; "
            if "pycharm" in (tools or ())
            else ""
        )
        # Le groupe de PyCharm rend toujours 0 — un bonus, pas une condition —
        # là où la phase mobile porte le verdict de la VM.
        chain = [final_cmd]
        if open_step:
            chain.append(f"{{ {open_step} }}")
        if after_cmd:
            chain.append(f"{{ {after_cmd} }}")
        install_chain = " && ".join(chain)
        return (
            "set -e; "
            + self._qemu_cloud_init_wait()
            # Coupé AVANT les apt-get ci-dessous : sinon apt-daily peut reprendre
            # le verrou entre l'attente cloud-init et l'installation.
            + no_auto_upgrade
            # Le bureau d'abord : il repose sur les dépôts de la distribution,
            # là où l'installation ERPLibre compile longuement. Un échec ici se
            # voit donc tôt plutôt qu'après une heure.
            + (
                self._qemu_desktop_remote_cmd(
                    desktop,
                    app_store,
                    distro=distro,
                    keep_login=keep_login,
                )
                if desktop
                else ""
            )
            +
            # Outils d'amorçage (absents des images cloud minimales) : curl,
            # git, make. Chaque branche RAFRAÎCHIT d'abord les dépôts pour que
            # la VM soit la plus rapide possible (miroirs à jour / les plus
            # rapides), puis installe. Supporte apt (Debian/Ubuntu), dnf/yum
            # (Fedora) et pacman (Arch).
            #
            # L'éditeur de l'hôte voyage avec eux : deploy_qemu.py a déjà écrit
            # « core.editor » dans le ~/.gitconfig de la VM et l'a nommé dans le
            # guide de connexion, mais aucune image cloud ne garantit vim ni
            # nano. Le poser ici plutôt que par cloud-init : les dépôts y sont
            # déjà rafraîchis, et une installation de paquet au premier boot
            # retarderait le démarrage sans laisser de trace dans le suivi.
            f"PKGS='curl git make{self._qemu_editor_suffix()}'; "
            "if command -v apt-get >/dev/null 2>&1; then "
            "fin=$(( $(date +%s) + 300 )); "
            "until sudo apt-get -o DPkg::Lock::Timeout=120 update -qq; do "
            '[ "$(date +%s)" -ge "$fin" ] && break; '
            'echo "apt indisponible, nouvel essai dans 10s..."; sleep 10; '
            "done; "
            "sudo apt-get -o DPkg::Lock::Timeout=600 install -y $PKGS; "
            "elif command -v dnf >/dev/null 2>&1; then "
            # makecache (dnf5 choisit les miroirs les plus rapides) puis
            # install --refresh ; retry avec « clean all » car les images
            # cloud fraîches ratent parfois la vérif GPG/checksum d'un miroir.
            "sudo dnf -q makecache || true; "
            "sudo dnf install -y --refresh $PKGS || "
            "{ sudo dnf clean all; sudo dnf install -y --refresh $PKGS; }; "
            "elif command -v pacman >/dev/null 2>&1; then "
            + self._qemu_pacman_prepare_cmd()
            # bash-completion n'est PAS dans une image cloud Arch, là où les
            # images Debian et Fedora l'embarquent : sans lui, la tabulation
            # ne complète que les noms de fichiers, pas les sous-commandes.
            + "sudo pacman -S --needed --noconfirm $PKGS bash-completion; "
            + self._qemu_yay_install_cmd()
            + "elif command -v zypper >/dev/null 2>&1; then "
            # openSUSE : « --non-interactive » vaut le -y des autres, et
            # « --auto-agree-with-licenses », qui va APRÈS « install »,
            # évite un blocage sur une licence à accepter.
            # Tumbleweed étant rolling, on rafraîchit avant d'installer.
            + self._qemu_zypper_mirror_cmd()
            + "sudo zypper --non-interactive refresh || true; "
            # Tumbleweed est ROLLING et ne supporte pas les mises à jour
            # partielles, exactement comme Arch. L'image cloud est un
            # instantané figé : ses dépôts ont avancé depuis, et un
            # « install » simple bute sur une incohérence : un paquet neuf
            # réclame une dépendance bâtie contre une version plus récente
            # que celle de l'image. zypper propose alors des solutions et
            # attend un choix ; « --non-interactive » prend le défaut,
            # « c » = annuler, et l'installation s'arrête là.
            #
            # Sur Leap, « dup » sert à CHANGER de version : l'y appeler irait
            # contre la raison même de la choisir. « up » y suffit, l'image et
            # ses dépôts portant la même version.
            # $ID est déjà posé par le bloc miroir juste au-dessus ; on le
            # relit quand même, pour ne pas dépendre de l'ordre de deux
            # méthodes qui s'ignorent.
            ". /etc/os-release; "
            'case "$ID" in *tumbleweed*) '
            "sudo zypper --non-interactive dup --auto-agree-with-licenses "
            "--allow-vendor-change || true;; "
            "*) sudo zypper --non-interactive up "
            "--auto-agree-with-licenses || true;; esac; "
            "sudo zypper --non-interactive install "
            "--auto-agree-with-licenses $PKGS; "
            "elif command -v yum >/dev/null 2>&1; then "
            "sudo yum makecache -q || true; sudo yum install -y $PKGS; "
            # NixOS n'a aucun des cinq, et c'est là que l'installation
            # s'arrêtait : « Aucun gestionnaire de paquets », avant même le
            # clone. Le système est DÉCLARATIF, mais l'amorçage est le seul
            # moment où on ne peut pas l'être — le module qui déclare git et
            # make vit DANS le dépôt qu'il faut git pour cloner.
            #
            # Le profil de l'utilisateur tranche ce nœud : les outils y sont
            # posés pour la durée du clone, et « make install_os » les
            # redéclare ensuite pour le système entier. Rien n'est écrit dans
            # /etc/nixos avant que le dépôt ne soit là pour le faire.
            #
            # « <nixpkgs> » et non un canal : l'utilisateur n'en a aucun sur
            # cette image, là où NIX_PATH est posé pour tout le monde et
            # pointe les canaux de root.
            #
            # Les noms sont ceux de nixpkgs, où make s'appelle gnumake — $PKGS
            # porte les noms des quatre autres familles et ne vaut pas ici.
            #
            # python3 s'y ajoute, et seulement ici : les images des quatre
            # autres familles l'embarquent — cloud-init est écrit en Python et
            # le pose sur le PATH. Sur NixOS il vit dans le store, hors PATH,
            # et « make install_os » s'arrêtait sur « env: python3: No such
            # file or directory » à sa première recette. Sa version importe
            # peu : l'installation choisit ensuite le Python d'Odoo, que le
            # module déclare et que le profil du système porte, cherché avant
            # celui de l'utilisateur.
             + "elif command -v nix-env >/dev/null 2>&1; then "
            "nix-env -f '<nixpkgs>' -iA git gnumake curl python3"
            f"{self._qemu_editor_suffix()}; "
            # Le PATH de cette commande distante a été figé à l'ouverture du
            # shell SSH, avant que nix-env ne pose quoi que ce soit : sans
            # cette ligne, le contrôle juste en dessous déclare git manquant
            # sur une machine où il vient d'être installé.
            'export PATH="$HOME/.nix-profile/bin:$PATH"; '
            + "else echo 'Aucun gestionnaire de paquets "
            "(apt/dnf/pacman/zypper/yum/nix)'; exit 1; fi; "
            # Vérifie explicitement que tout est là : erreur nette plutôt
            # qu'un « command not found » cryptique plus loin.
            "for t in curl git make; do command -v $t >/dev/null 2>&1 || "
            '{ echo "Outil manquant apres installation: $t '
            '(reseau de la VM ?)"; exit 1; }; done; '
            + self._qemu_mise_remote_cmd(python_provider)
            # Les outils AVANT le clone et le make, et l'ordre compte : c'est
            # PyCharm qui écrit le .idea du dépôt, en l'ouvrant une fois, et
            # c'est l'installation qui, ensuite, y lance
            # pycharm_configuration.py. Posés après, ils arrivaient trop tard
            # pour cette étape-là.
            #
            # Le code de sortie de la commande distante reste celui de
            # l'installation : chaque bloc d'outil se garde lui-même et rend 0,
            # donc aucun ne peut faire passer un make échoué pour un succès.
            + tools_cmd
            # Clone : /opt/erplibre en PROD (racine, puis chown à l'utilisateur
            # pour que make/venv s'exécutent sans sudo), ~/git/erplibre en dev.
            # Un dépôt déjà là est gardé tel quel, et le journal le dit : la
            # branche choisie n'y est alors PAS rechargée.
            + (
                (
                    "sudo mkdir -p /opt; "
                    "if [ ! -d /opt/erplibre/.git ]; then "
                    f"sudo git clone --branch {shlex.quote(branch)} "
                    f"{self.ERPLIBRE_GIT_URL} /opt/erplibre; "
                    "sudo chown -R $(id -un):$(id -gn) /opt/erplibre; "
                    f"else {self._qemu_checkout_garde('/opt/erplibre')}; fi; "
                    + self._qemu_commit_line("/opt/erplibre")
                    + f"cd /opt/erplibre && {install_chain}"
                )
                if prod
                else (
                    "mkdir -p ~/git; "
                    "if [ ! -d ~/git/erplibre/.git ]; then "
                    f"git clone --branch {shlex.quote(branch)} "
                    f"{self.ERPLIBRE_GIT_URL} ~/git/erplibre; "
                    f"else {self._qemu_checkout_garde('~/git/erplibre')}; fi; "
                    + self._qemu_commit_line("~/git/erplibre")
                    + f"cd ~/git/erplibre && {install_chain}"
                )
            )
        )

    @staticmethod
    def _qemu_checkout_garde(depot):
        """Ligne du journal quand le clone est sauté : le dépôt existant est
        gardé, sans mise à jour."""
        note = f"   {t('Existing checkout kept, not updated:')} {depot}"
        return f"echo {shlex.quote(note)}"

    @staticmethod
    def _qemu_commit_line(depot):
        """Ligne du journal qui nomme le commit que la VM exécute vraiment.

        Lu DANS la VM, après le clone : c'est la seule source sûre. Hors
        ligne, le clone vient du miroir du cache, qui peut retarder sur le
        dépôt distant comme sur le checkout de l'hôte. `depot` n'est pas
        cité : « ~ » doit s'y développer. « || true » : sous « set -e », une
        ligne d'information ne doit jamais faire échouer l'installation.
        """
        fmt = shlex.quote("   Commit       : %h %s")
        return (
            f"git -C {depot} log -1 --abbrev=12 --format={fmt} "
            "2>/dev/null || true; "
        )

    def _qemu_install_erplibre_monitored(
        self,
        names,
        branch,
        ip_map=None,
        final_cmd=None,
        prod=False,
        desktop=False,
        python_provider="",
        app_store="deb",
        vm_tools=(),
        pve=None,
        meta=None,
        notes=None,
        ai_agent="",
        guet_hors_ligne=False,
        deploy_started=None,
        hors_ligne=None,
        identity="",
        session=None,
        specs=None,
        remplace=False,
        users=None,
        created=(),
        keep_login=False,
        vm_password=None,
    ):
        """Lance l'install ERPLibre en parallèle DÉTACHÉE sur les VM et ouvre
        le dashboard Textual. Quitter le dashboard n'arrête pas les installs.
        `guet_hors_ligne` : l'amont du cache est coupé ; sa levée est confiée
        au guet entre le lancement et l'ouverture du tableau de bord.
        `deploy_started` : début du déploiement (epoch), recopié dans le
        manifeste ; None n'y écrit rien.
        `hors_ligne` : l'amont du cache était-il coupé pour ce déploiement ?
        Recopié dans le manifeste, où le bilan hors ligne le lit ; None, pour
        un appelant qui ne le sait pas, n'y écrit rien.
        `identity` : clé privée que présente chaque ssh du suivi ; « » s'en
        remet aux clés que ssh essaie de lui-même.
        `ip_map` : IP déjà résolues (sinon on résout ici, EN PARALLÈLE).
        `final_cmd` : commande d'install selon le profil choisi.
        `prod` : install /opt/erplibre + service SELinux confiné.
        `vm_tools` : outils cochés pour tout le parc, filtrés machine par
        machine (Android Studio n'existe qu'en x86_64, les extensions GNOME
        n'ont pas de sens sous Cinnamon).
        `notes` : {nom: [lignes]} — ce que l'hôte a décidé pour cette VM
        avant l'installation, recopié en tête de son journal.
        `meta` : {nom: (distro, version, arch)} quand l'appelant SAIT ce que
        sont ces VM. Sans elle, on le demande à virsh — juste ici, donc faux
        pour une VM qui vit sur un Proxmox distant.
        `session` : session.json d'un suivi déjà ouvert. Les installations
        s'y ajoutent (`launch_installs(session=...)`) et la méthode rend les
        nouvelles entrées du manifeste, [] s'il n'y en a aucune. Elle n'ouvre
        alors aucun tableau, n'imprime pas les chemins de fermeture et ne
        confie aucune levée de coupure : c'est le tableau ouvert qui suit.
        `specs` : {nom: spec réduite à cette VM}, gardée à côté de son journal
        pour que le suivi puisse la RECRÉER à l'identique.
        `remplace` : avec `session`, une VM déjà suivie voit son entrée
        remplacée au lieu d'être refusée — la recréation d'une VM du suivi.
        `users` : {nom: compte de la VM} ; absent, VM_USER_DEFAULT.
        `created` : noms des VM que CE déploiement crée. Elles seules
        reçoivent `vm_password`, le mot de passe en clair du compte, et
        suivent `keep_login` (« garder dans la VM ») : une VM existante
        garde le compte de sa création, et le fichier qu'elle porterait
        n'est jamais retiré. Le clair n'est remis qu'à celles qui en ont
        besoin (_qemu_vm_login_file_needed)."""
        from script.todo.qemu_install_monitor import (
            launch_installs,
            run_monitor,
        )

        # `desktop` accepte une SAVEUR unique (toutes les VM) ou un dict
        # {nom: saveur} depuis que le type se choisit machine par machine. La
        # commande distante en dépend, donc elle se construit par VM ; celle-ci
        # reste le défaut pour les noms absents du dict.
        desk_map = desktop if isinstance(desktop, dict) else {}
        # Même contrat que `desktop` : une chaîne pour tout le parc, ou
        # une carte {nom: branche} quand elles diffèrent d'une VM à l'autre.
        branch_map = branch if isinstance(branch, dict) else {}
        branch_def = "" if branch_map else branch
        # Idem pour le profil : « ERPLibre + Odoo 18 » peut differer d'une
        # machine a l'autre, on valide alors deux versions d'un coup.
        cmd_map = final_cmd if isinstance(final_cmd, dict) else {}
        cmd_def = None if cmd_map else final_cmd
        remote = self._qemu_erplibre_remote_cmd(
            branch_def,
            cmd_def,
            prod,
            "" if desk_map else desktop,
            python_provider,
            app_store,
            ai_agent=ai_agent,
            keep_login=keep_login,
        )
        try:
            mod = self._qemu_import_module()
        except Exception:
            mod = None
        if ip_map is None:
            ip_map = self._qemu_resolve_ips(names)
        vms = []
        for name in names:
            ip = ip_map.get(name)
            if ip:
                # Ce que l'appelant sait d'abord. Sinon virsh — mais virsh
                # ne connaît QUE les domaines d'ici : sur une VM posée sur un
                # Proxmox distant il ne répond rien, ou pire, il répond pour
                # un domaine local qui porte le même nom. L'architecture
                # décide des outils installés : une VM ARM prise pour x86_64
                # recevait Android Studio, qui n'existe pas pour elle.
                d, v, a = (meta or {}).get(name) or (
                    self._qemu_vm_meta(name, mod)
                    if mod
                    else (None, None, None)
                )
                # Le bureau de CETTE VM : sa saveur propre si la carte en
                # donne une, sinon celle du parc. Prendre « rien » quand la
                # carte est vide privait de bureau toute VM dont seule la
                # branche ou le profil différait — la commande par défaut,
                # elle, l'a toujours porté.
                vm_desktop = desk_map.get(name, "" if desk_map else desktop)
                cree = name in created
                vm_keep = keep_login if cree else True
                entry = {
                    "name": name,
                    "ip": ip,
                    "distro": d,
                    "version": v,
                    "arch": a,
                    "user": (users or {}).get(name) or VM_USER_DEFAULT,
                }
                if (
                    cree
                    and vm_password
                    and self._qemu_vm_login_file_needed(vm_desktop, vm_keep)
                ):
                    entry["push_login"] = True
                # {nom: {target, sudo, vmid}} quand la VM vit sur un hôte
                # Proxmox : le suivi lui demandera son état, virsh ne le
                # connaît pas.
                if (pve or {}).get(name):
                    entry["pve"] = pve[name]
                # Ce que l'hôte a décidé AVANT de lancer l'installation :
                # écrit en tête du journal, là où on le cherche quand ça a
                # échoué. La console qui l'a dit a défilé depuis.
                if (notes or {}).get(name):
                    entry["notes"] = list(notes[name])
                if (specs or {}).get(name):
                    entry["spec"] = specs[name]
                # Les outils imposent une commande PAR VM même quand tout le
                # reste est commun : ils dépendent de l'architecture de la
                # machine et de sa saveur de bureau, que seule cette boucle
                # connaît. Le bureau aussi : son bloc dépend du système de la
                # VM, que la commande commune ignore.
                if desk_map or branch_map or cmd_map or vm_tools or desktop:
                    entry["remote_cmd"] = self._qemu_erplibre_remote_cmd(
                        branch_map.get(name, branch_def),
                        cmd_map.get(name, cmd_def),
                        prod,
                        vm_desktop,
                        python_provider,
                        app_store,
                        self._qemu_tools_for(vm_tools, a, vm_desktop, d),
                        ai_agent,
                        distro=d or "",
                        keep_login=vm_keep,
                    )
                vms.append(entry)
            else:
                print(f"  {name}: {t('no IP, skipped.')}")
        if not vms:
            print(t("No VM to install."))
            return [] if session else None
        # Le mot-clé ne part que s'il porte une valeur : un lanceur de
        # remplacement à trois arguments reste alors appelable.
        debut = {}
        if deploy_started is not None:
            debut["deploy_started"] = deploy_started
        if hors_ligne is not None:
            debut["hors_ligne"] = bool(hors_ligne)
        if identity:
            debut["identity"] = identity
        if session:
            debut["session"] = session
            if remplace:
                debut["replace"] = True
        if any(v.get("push_login") for v in vms):
            debut["secret"] = vm_password
        manifest = launch_installs(
            vms,
            branch_def or next(iter(branch_map.values()), ""),
            remote,
            **debut,
        )
        if session:
            # Les entrées de CES VM, dans l'ordre de `vms`, cherchées par nom :
            # une entrée remplacée garde sa place dans le manifeste, elle
            # n'est pas en queue.
            with open(manifest, encoding="utf-8") as _fh:
                par_nom = {
                    e.get("name"): e for e in json.load(_fh).get("vms", [])
                }
            return [par_nom[v["name"]] for v in vms if v["name"] in par_nom]
        if guet_hors_ligne:
            self._qemu_confier_la_levee(manifest)
        print(f"\n🖥  {t('Opening the interactive monitor...')}")
        # Affiche tous les chemins de log (pour les consulter/partager même si
        # on quitte le dashboard avant la fin).
        print(f"  {t('Log files:')}")
        with open(manifest, encoding="utf-8") as _fh:
            for entry in json.load(_fh)["vms"]:
                print(f"    {entry['log']}")
        try:
            run_monitor(manifest, todo=self)
        except ImportError:
            # textual absent : les installs tournent déjà (détachées), on ne
            # plante donc pas — on propose de l'installer pour rouvrir.
            from script.todo import textual_setup

            if textual_setup.ensure():
                run_monitor(manifest, todo=self)
        print(
            f"\n{t('Monitor closed. Installs keep running in the background.')}"
        )
        logdir = os.path.dirname(manifest)
        print(f"  {t('Logs:')} {logdir}")
        # Commande prête à copier pour relire/partager tous les logs.
        print(f"  {t('Read the logs:')} tail -n +1 {logdir}/*.log")

    def _qemu_install_erplibre_vm(
        self,
        name,
        ssh_key,
        branch,
        ip=None,
        final_cmd=None,
        prod=False,
        desktop=False,
        python_provider="",
        app_store="deb",
        vm_tools=(),
        ai_agent="",
        user="",
        keep_login=False,
        vm_password=None,
    ):
        """Clone ERPLibre (branche donnée) dans la VM puis exécute la commande
        d'install du profil choisi (streamé). `ip` : IP déjà résolue ;
        `final_cmd` : commande d'install ; `prod` : /opt + SELinux confiné ;
        `vm_tools` : outils de développement cochés. `user` : compte de la
        VM ; vide, VM_USER_DEFAULT.

        `vm_password` : mot de passe en clair du compte, déposé dans
        l'invité avant l'installation quand elle en a besoin
        (_qemu_vm_login_file_needed) ; None, rien n'est déposé. Il ne passe
        que par l'environnement de la commande (new_env) et l'entrée
        standard de ssh : la commande affichée et journalisée ne porte que
        le nom de la variable. `keep_login` : voir
        _qemu_erplibre_remote_cmd."""
        from script.todo.qemu_install_monitor import (
            VM_LOGIN_ENV,
            vm_login_push_cmd,
        )

        user = user or VM_USER_DEFAULT
        if ip is None:
            ip = self._qemu_vm_ip(name)
        if not ip:
            print(
                f"  {name}: {t('no IP obtained, ERPLibre install skipped.')}"
            )
            return
        # Attend que le SSH soit prêt (évite « Connection refused » quand
        # l'install démarre avant le sshd de la VM).
        print(f"  {name} ({ip}): {t('waiting for SSH...')}")
        if not self._qemu_wait_ssh(ip, user=user):
            print(
                f"  {name} ({ip}): "
                f"{t('SSH not reachable, ERPLibre install skipped.')}"
            )
            return
        # Distribution et architecture de CETTE VM : les outils s'y filtrent
        # (Android Studio n'existe qu'en x86_64, la compilation mobile qu'en
        # apt). Sans module lisible on ne filtre plus sur la distribution
        # plutôt que d'écarter à tort.
        try:
            mod = self._qemu_import_module()
            vm_distro, _v, vm_arch = self._qemu_vm_meta(name, mod)
        except Exception:
            vm_distro, vm_arch = "", self._qemu_vm_arch(name)
        remote = self._qemu_erplibre_remote_cmd(
            branch,
            final_cmd,
            prod,
            desktop,
            python_provider,
            app_store,
            self._qemu_tools_for(
                vm_tools, vm_arch or "amd64", desktop, vm_distro or ""
            ),
            ai_agent,
            distro=vm_distro or "",
            keep_login=keep_login,
        )
        cible = shlex.quote(f"{user}@{ip}")
        if vm_password and self._qemu_vm_login_file_needed(
            desktop, keep_login
        ):
            self.execute.exec_command_live(
                vm_login_push_cmd(cible),
                source_erplibre=False,
                new_env={VM_LOGIN_ENV: vm_password},
            )
        ssh_opts = (
            "-o StrictHostKeyChecking=no -o UserKnownHostsFile=/dev/null "
            "-o ConnectTimeout=15"
        )
        cmd = f"ssh {ssh_opts} {cible} {shlex.quote(remote)}"
        print(f"\n  📦 {name} ({ip}): {t('installing ERPLibre')} ({branch})")
        print(f"  {t('Will execute:')} {cmd}")
        self.execute.exec_command_live(cmd, source_erplibre=False)

    # Suggestions proposées aux invites de taille. Les lettres démarrent à « a »
    # pour ne JAMAIS entrer en conflit avec une valeur tapée directement : toute
    # saisie commençant par un chiffre est lue comme la valeur elle-même.
    _QEMU_DISK_PRESETS = (
        "20G",
        "30G",
        "40G",
        "50G",
        "60G",
        "80G",
        "100G",
        "120G",
        "160G",
        "200G",
        "400G",
        "600G",
        "800G",
        "1T",
        "1.5T",
        "2T",
    )

    # Jusqu'à 256 Go : les hôtes de virtualisation récents dépassent largement
    # 32 Go, et l'invite est en Mo — l'équivalent en Go est donc affiché.
    _QEMU_RAM_PRESETS = (
        1024,
        2048,
        3072,
        4096,
        5120,
        6144,
        7168,
        8192,
        9216,
        10240,
        11264,
        12288,
        13312,
        14336,
        15360,
        16384,
        32768,
        65536,
        131072,
        262144,
    )

    # KVM autorise plus de vCPU que de cœurs (surengagement) : on prévient
    # plutôt que d'écrêter, contrairement au multiplicateur x1..x4 qui, lui,
    # est un calcul automatique et se borne aux cœurs de l'hôte.
    _QEMU_CPU_PRESETS = (
        1,
        2,
        3,
        4,
        5,
        6,
        7,
        8,
        9,
        10,
        11,
        12,
        13,
        14,
        15,
        16,
        24,
        32,
    )

    @staticmethod
    def _qemu_parse_disk(value):
        """Normalise une taille de disque en « <n>G », ou None si invalide.

        Accepte « 60 », « 60G », « 1T », « 1,5T ». Le suffixe T est converti
        (1 T = 1024 G) : tout le reste de la chaîne — nom de fichier qcow2,
        argument --disk-size — raisonne en gigaoctets.
        """
        txt = value.strip().upper().replace(",", ".")
        factor = 1
        if txt.endswith("T"):
            factor, txt = 1024, txt[:-1]
        elif txt.endswith("G"):
            txt = txt[:-1]
        try:
            gigs = int(float(txt) * factor)
        except ValueError:
            return None
        return f"{gigs}G" if gigs > 0 else None

    @staticmethod
    def _qemu_ram_label(mb):
        """« 65536 (64G) » : l'invite est en Mo, on raisonne en Go."""
        return f"{mb} ({mb // 1024}G)" if mb >= 1024 else str(mb)

    @staticmethod
    def _qemu_ask_value(label, current, presets, fmt=str):
        """Invite avec raccourcis lettrés, une question texte du port.
        Renvoie '' pour « garder ».

        Une lettre choisit une suggestion, un chiffre reste une valeur
        littérale, vide garde la valeur actuelle ; une lettre hors des
        suggestions est dite et la question revient. Ctrl+D (EOFError)
        remonte : c'est à l'appelant de la rattraper et d'abandonner son
        formulaire. Les suggestions sont réparties sur plusieurs lignes pour
        rester lisibles.
        """
        lst_item = [
            f"[{chr(ord('a') + i)}] {fmt(p)}" for i, p in enumerate(presets)
        ]
        for start in range(0, len(lst_item), 5):
            print("    " + "  ".join(lst_item[start : start + 5]))
        while True:
            answer = ui.ask(f"  {label} ({current}): ").strip()
            if len(answer) != 1 or not answer.isalpha():
                return answer
            index = ord(answer.lower()) - ord("a")
            if 0 <= index < len(presets):
                return str(presets[index])
            print(f"    ⚠ {t('Invalid size.')}")

    def _qemu_ask_disk(self, label, current):
        raw = self._qemu_ask_value(label, current, self._QEMU_DISK_PRESETS)
        if not raw:
            return None
        parsed = self._qemu_parse_disk(raw)
        if not parsed:
            print(f"    ⚠ {t('Invalid size.')}")
        return parsed

    def _qemu_ask_ram(self, label, current):
        raw = self._qemu_ask_value(
            label, current, self._QEMU_RAM_PRESETS, fmt=self._qemu_ram_label
        )
        if not raw:
            return None
        try:
            mb = int(raw)
        except ValueError:
            mb = 0
        if mb <= 0:
            print(f"    ⚠ {t('Invalid size.')}")
            return None
        return mb

    def _qemu_ask_cpu(self, label, current, host_cpu):
        raw = self._qemu_ask_value(label, current, self._QEMU_CPU_PRESETS)
        if not raw:
            return None
        try:
            n = int(raw)
        except ValueError:
            n = 0
        if n <= 0:
            print(f"    ⚠ {t('Invalid vCPU count.')}")
            return None
        if n > host_cpu:
            print(f"    ⚠ {t('More vCPU than host cores')} ({host_cpu}).")
        return n

    @staticmethod
    def _qemu_shared_value(values, fmt=str):
        """Valeur commune à toutes les VM, ou « varié » si elles diffèrent.
        Sert d'« actuel » aux invites globales, où une seule réponse couvre un
        parc qui n'est pas forcément homogène."""
        uniq = set(values)
        return fmt(uniq.pop()) if len(uniq) == 1 else t("varies")

    # vCPU de base (x1) par VM. Le multiplicateur monte de là.
    _QEMU_BASE_VCPUS = 2

    def _qemu_prompt_resources(self, selected, host_cpu, free_ram):
        """Ressources par VM : multiplicateur x1..x4, ou « Personnalisé ».

        x1..x4 multiplie la RAM (base = minimum de la version) et les vCPU
        (base _QEMU_BASE_VCPUS) en bornant ces derniers aux cœurs de l'hôte.
        « Personnalisé » pose les mêmes trois questions que la personnalisation
        par VM, mais une seule fois pour tout le parc.

        `selected` = liste de (d, v, ram_min, disk, arch). Renvoie
        (label, selected) où selected porte désormais les valeurs FINALES et
        un vCPU par VM : (d, v, ram, disk, arch, vcpus) ; None pour [0], ou
        pour Ctrl+D à une valeur de « Personnalisé ». Le choix passe par
        `ui.choose`, x1 sur une réponse vide."""
        base_ram = sum(s[2] for s in selected)  # RAM min totale (x1)
        base_vcpus = self._QEMU_BASE_VCPUS
        cpu_txt = f"{host_cpu} vCPU"
        ram_txt = (
            f"~{free_ram} Mo {t('free')}"
            if free_ram
            else t("free RAM unknown")
        )
        labels = []
        for n in (1, 2, 3, 4):
            vcpus = min(base_vcpus * n, host_cpu)
            total = base_ram * n
            warn = ""
            if free_ram and total > free_ram:
                warn = f"   ⚠ {t('> host free RAM')}"
            labels.append(
                f"x{n}  {vcpus} vCPU/VM, {t('total RAM')} ~{total} Mo{warn}"
            )
        labels.append(t("Custom - set vCPU, RAM and disk"))
        mult = ui.choose(
            f"{t('Resources per VM (x1 = catalog minimum):')}\n"
            f"  {t('Host:')} {cpu_txt}, {ram_txt}",
            [1, 2, 3, 4, 5],
            default=1,
            labels=labels,
            names={f"x{n}": n for n in (1, 2, 3, 4)},
        )
        if mult is None:
            return None

        if mult != 5:
            vcpus = min(base_vcpus * mult, host_cpu)
            return f"x{mult}", [
                (d, v, ram * mult, disk, a, vcpus)
                for (d, v, ram, disk, a) in selected
            ]

        # Personnalisé : une réponse vide garde la valeur du catalogue, qui
        # peut différer d'une VM à l'autre — d'où « varié » comme « actuel ».
        try:
            cpu = self._qemu_ask_cpu(
                t("vCPU per VM, blank = keep"), base_vcpus, host_cpu
            )
            ram = self._qemu_ask_ram(
                t("New RAM in MB, blank = keep"),
                self._qemu_shared_value([s[2] for s in selected]),
            )
            disk = self._qemu_ask_disk(
                t("New disk size in G, blank = keep"),
                self._qemu_shared_value([s[3] for s in selected]),
            )
        except EOFError:
            return None
        return t("custom"), [
            (
                d,
                v,
                ram or vram,
                disk or vdisk,
                a,
                cpu or base_vcpus,
            )
            for (d, v, vram, vdisk, a) in selected
        ]

    def _qemu_customize_vms(self, selected, host_cpu):
        """Personnalise chaque VM avant déploiement : NOM, DISQUE, RAM et vCPU.
        `selected` = liste de (d, v, ram, disk, a, vcpus) où les valeurs sont
        déjà FINALES (profil de ressources appliqué). Les VM à modifier se
        choisissent sous les règles d'un choix multiple (`ui.choose`), par
        numéro, plage, nom ou `tout` ; une réponse vide n'en modifie aucune.
        Renvoie (names, selected_maj), ou None pour [0] et pour Ctrl+D à
        l'une des valeurs, qui abandonne toute la personnalisation."""
        names = [
            self._qemu_infra_name(d, v, a) for d, v, _r, _dk, a, _c in selected
        ]
        sel = [list(s) for s in selected]  # mutable
        chosen = ui.choose(
            t("VMs (default = no change):"),
            list(range(len(sel))),
            multi=True,
            labels=[
                f"{nm}   ({d} {v} [{a}])  {vcpus} vCPU  "
                f"RAM {ram}Mo  {t('disk')} {disk}"
                for nm, (d, v, ram, disk, a, vcpus) in zip(
                    names, sel, strict=True
                )
            ],
            names={
                nm: i for i, nm in enumerate(names) if names.count(nm) == 1
            },
        )
        if chosen is None:
            return None
        try:
            for i in chosen:
                # Pour la VM i : nom, disque, RAM, vCPU (vide = garder).
                new = ui.ask(
                    f"  {names[i]} — {t('new name (blank = keep):')} "
                ).strip()
                if new:
                    names[i] = new
                dk = self._qemu_ask_disk(
                    t("New disk size in G, blank = keep"), sel[i][3]
                )
                if dk:
                    sel[i][3] = dk
                rm = self._qemu_ask_ram(
                    t("New RAM in MB, blank = keep"), sel[i][2]
                )
                if rm:
                    sel[i][2] = rm
                cpu = self._qemu_ask_cpu(
                    t("New vCPU count, blank = keep"), sel[i][5], host_cpu
                )
                if cpu:
                    sel[i][5] = cpu
        except EOFError:
            return None
        if len(set(names)) != len(names):
            print(f"  ⚠ {t('Duplicate names detected; keeping as entered.')}")
        return names, [tuple(s) for s in sel]

    @staticmethod
    def _qemu_orphan_disks(names):
        """qcow2 présents sans VM définie, parmi `names` : [(nom, chemin)].

        Pur : ni sudo ni virsh — l'appelant fournit déjà les noms qui n'ont
        PAS de domaine. C'est ce qui permet au formulaire TUI de recalculer
        les collisions à chaque frappe sans déclencher d'invite de mot de
        passe."""
        orphans = []
        for name in names:
            path = f"/var/lib/libvirt/images/{name}.qcow2"
            if os.path.exists(path):
                orphans.append((name, path))
        return orphans

    def _qemu_offer_orphan_removal(self, names):
        """Propose d'effacer les qcow2 restés seuls. Rend False si on renonce.

        Un disque sans VM définie vient d'une création interrompue : la VM
        n'a jamais démarré, et le fichier ne porte donc rien. Il est tout de
        même PROPOSÉ et non effacé d'office — le même nom peut désigner le
        disque d'une VM retirée à la main, dont on voulait garder les données.

        Sans cet effacement, deploy_qemu refuse d'écraser et la création
        échoue, après avoir fait attendre.
        """
        orphans = self._qemu_orphan_disks(names)
        if not orphans:
            return True
        items = []
        for _name, path in orphans:
            try:
                items.append((os.path.getsize(path), path))
            except OSError:
                items.append((0, path))
        self._cleanup_delete_files(
            t("Orphan disks that would fail the deployment"),
            items,
            t("Delete them and continue?"),
        )
        restants = self._qemu_orphan_disks(names)
        if not restants:
            return True
        print(f"\n⚠  {t('Kept - the deployment of these VMs will FAIL:')}")
        for name, _path in restants:
            print(f"   {name}")
        return ui.confirm(t("Continue anyway?"), default=False)

    def _qemu_confirm_collisions(self, existing, pending_names):
        """Signale les noms qui heurtent l'existant, et demande confirmation.

        Deux cas, de gravité différente : une VM déjà définie est simplement
        ignorée — rien n'est écrasé — tandis qu'un qcow2 resté seul (VM
        supprimée sans son disque) fait échouer deploy_qemu, qui refuse
        d'écraser sans --force. Défaut NON : on ne poursuit que sur un « oui »
        explicite."""
        orphans = self._qemu_orphan_disks(pending_names)
        if not existing and not orphans:
            return True
        if existing:
            print(f"\n⚠  {t('Name collisions detected')} :")
            skipped = t("VM already defined - SKIPPED, nothing overwritten")
            for name in existing:
                print(f"   {name:<28.28} {skipped}")
        if orphans:
            return self._qemu_offer_orphan_removal(pending_names)
        return ui.confirm(
            t("Continue despite these collisions?"), default=False
        )

    @staticmethod
    def _qemu_per_vm(carte, commun):
        """Faut-il une valeur PAR VM, ou le choix commun suffit-il ?

        « len(set) > 1 » ne suffisait pas : UNE seule VM qui porte sa propre
        valeur donne un ensemble d'un élément, et tout le parc retombait alors
        sur le choix commun. Déployée seule, une VM Proxmox recevait ainsi
        ERPLibre et Odoo 18 — le défaut qu'on venait de corriger dans le
        formulaire, réintroduit à l'exécution. Même piège pour la branche."""
        return bool(carte) and set(carte.values()) != {commun}

    def _qemu_print_recap(self, spec, existing):
        """État final soumis à approbation : tout ce qui va changer sur
        l'hôte, y compris ce qui ne changera PAS (VM existantes)."""
        from script.todo.deploy_form_lib import desktop_ram

        install = spec.get("install")
        branch = install["branch"] if install else None
        print(f"\n── {t('Final review before deployment')} ──")
        print(f"  {t('VMs to create:')} {len(spec['vms'])}")
        for vm in spec["vms"]:
            # Le disque annoncé est celui qui sera réellement créé : ERPLibre
            # ajoute ERPLIBRE_EXTRA_DISK_GB à la demande initiale.
            gigs = self._parse_disk_gb(vm["disk"]) + (
                self.ERPLIBRE_EXTRA_DISK_GB
                if self._qemu_installs_erplibre(
                    branch,
                    vm.get("install_cmd") or (install or {}).get("cmd") or "",
                )
                else 0
            )
            # Ce qui S'ECARTE du choix commun se dit sur la ligne de la VM.
            # Sans cela le sommaire annoncait le profil general pour tout le
            # monde, y compris pour une VM figee sur un autre — on lisait
            # « Odoo 15 » avant de deployer une machine en Odoo 18.
            apart = []
            # Seul ce qui DIFFERE vaut d'etre signale : une VM figee sur la
            # meme branche que le global n'a rien de particulier a montrer,
            # et repeter la valeur commune sur chaque ligne la noierait.
            if install and vm.get("branch") and vm["branch"] != branch:
                apart.append(vm["branch"])
            if (
                vm.get("install_label")
                and install
                and vm.get("install_cmd") != install.get("cmd")
            ):
                apart.append(vm["install_label"])
            if vm.get("desktop") and vm["desktop"] != spec.get("desktop"):
                apart.append(
                    (self._QEMU_DESKTOP.get(vm["desktop"]) or {}).get(
                        "label", vm["desktop"]
                    )
                )
            # La RAM que recevra la VM, plancher d'un bureau compris : c'est
            # ce que _qemu_build_deploy_parts passera en « --memory ».
            ram = desktop_ram(
                vm["ram"],
                vm.get("desktop", spec.get("desktop")),
                self.QEMU_DESKTOP_MIN_RAM_MB,
            )
            print(
                f"     {vm['name']:<30} {vm['distro']} {vm['version']:<7} "
                f"[{vm['arch']:<5}] {vm['vcpus']} vCPU  RAM {ram}Mo  "
                f"{t('disk')} {gigs}G"
                + (f"  ⟵ {' · '.join(apart)}" if apart else "")
            )
        if existing:
            print(f"  {t('Existing, left untouched:')} {', '.join(existing)}")
        if install:
            env = (
                t("production (/opt, confined)")
                if install["prod"]
                else t("development (~/git)")
            )
            # « par defaut » : chaque VM peut s'en ecarter, et sa ligne le dit.
            # Ce qui sera REELLEMENT pose, pas le defaut du formulaire. Avec
            # une seule VM figee sur un autre profil, annoncer le defaut
            # revenait a nommer une version que rien n'installe — c'est
            # exactement ce qu'on relit ici pour eviter de se tromper.
            used_br = {vm.get("branch") or branch for vm in spec["vms"]}
            used_lb = {
                vm.get("install_label") or install["label"]
                for vm in spec["vms"]
            }
            varies = t("varies, see each line")
            # L'écart se mesure sur les branches RÉELLES : « varie » n'est
            # qu'un libellé, et le miroir n'a aucune branche de ce nom.
            ecart_de = sorted(used_br) if len(used_br) > 1 else None
            br_txt = used_br.pop() if len(used_br) == 1 else varies
            lb_txt = used_lb.pop() if len(used_lb) == 1 else varies
            print(
                f"  {t('Install:')} {t('branch')} {br_txt}, "
                f"{t('profile')} {lb_txt}, {env}"
            )
            # La VM ne reçoit pas CE checkout : elle CLONE la branche depuis
            # le dépôt distant, ou hors ligne depuis le miroir du cache. Un
            # correctif commité ici et non poussé n'y est donc pas, et le
            # défaut « revient » alors qu'il est corrigé.
            for ligne in self._qemu_branch_gap_lines(
                br_txt if ecart_de is None else ecart_de,
                hors_ligne=bool(spec.get("offline")),
            ):
                print(f"  {ligne}")
        else:
            print(f"  {t('Install:')} {t('no')}")
        flavour = spec.get("desktop")
        if flavour:
            label = (self._QEMU_DESKTOP.get(flavour) or {}).get(
                "label", flavour
            )
            print(
                f"  {t('VM type:')} {t('Graphical (server + desktop):')} {label}"
            )
        tools = spec.get("vm_tools") or ()
        if tools:
            # Les Go sont dits ici parce que c'est le dernier écran avant de
            # créer les disques : un IDE de plus, c'est un disque plus grand,
            # et cette page est celle qu'on relit pour s'en apercevoir.
            named = ", ".join(
                f"{t(self._QEMU_VM_TOOLS[k]['label'])} "
                f"(+{self._QEMU_VM_TOOLS[k]['disk_gb']} Go)"
                for k in tools
                if k in self._QEMU_VM_TOOLS
            )
            print(f"  {t('Development tools:')} {named}")
        prov = spec.get("python_provider")
        if prov:
            print(f"  {t('Python interpreter:')} {prov}")
        print(f"  {t('SSH key:')} {spec.get('ssh_key') or t('none')}")
        print(f"  {self._qemu_login_line(spec)}")
        if spec.get("keep_login_in_vm"):
            print(
                f"  {t('Password kept in the VM, read it with:')} "
                f"{VM_LOGIN_READ_CMD}"
            )
        cfg = (
            t("one entry per VM") if spec["add_ssh_config"] else t("untouched")
        )
        print(f"  {t('~/.ssh/config:')} {cfg}")
        print(f"  {t('Parallelism:')} {spec['parallelism']} {t('at a time')}")
        # Avant la ligne du mot de passe : le système de base d'une VM se dit
        # AVANT de la créer, pas dans un journal d'installation.
        for rang, ligne in enumerate(self._qemu_image_lines(spec)):
            print(f"  {ligne}" if rang == 0 else f"     {ligne}")
        # DERNIÈRE ligne de la page, parce que l'invite de sudo tombe juste
        # après : elle n'explique rien d'elle-même, et un mot de passe tapé
        # sans savoir ce qu'il autorise est donné à l'aveugle.
        for rang, ligne in enumerate(self._qemu_sudo_lines()):
            print(f"  {ligne}" if rang == 0 else f"     {ligne}")

    def _qemu_image_lines(self, spec):
        """Ce qu'il faut savoir de l'image des VM retenues. Vide s'il n'y a
        rien de particulier à en dire.

        Les FAITS viennent de deploy_qemu, seule autorité sur l'image qu'il
        télécharge ; leur mise en phrase revient au menu, qui parle deux
        langues. Une distribution dont l'image vient d'un tiers se dit ici, et
        une distribution où l'installation ERPLibre échouera encore aussi :
        les deux se découvrent sinon après le déploiement.
        """
        distros = {vm.get("distro") for vm in spec.get("vms") or ()}
        try:
            mod = self._qemu_import_module()
        except Exception:
            return []
        lignes = []
        for distro in sorted(d for d in distros if d):
            note = mod.image_source_note(distro)
            if not note:
                continue
            url, tag = note
            lignes.append(
                t(
                    "%s: image rebuilt by a third party, not published by the"
                    " distribution"
                )
                % distro
            )
            lignes.append(url)
            lignes.append(
                t("release pinned to %s, sha256 fixed in the repository") % tag
            )
        return lignes

    def _qemu_sudo_lines(self):
        """Pourquoi le déploiement va demander le mot de passe. Vide s'il ne
        le demandera pas.

        Les FAITS viennent de deploy_qemu, seule autorité sur ce que le
        déploiement écrit et où ; leur mise en phrase revient au menu, qui
        parle deux langues. Root ne verra aucune invite : ne rien annoncer
        vaut mieux qu'annoncer une question qui ne viendra pas.
        """
        if os.geteuid() == 0:
            return []
        try:
            faits = self._qemu_import_module().sudo_facts()
        except Exception:
            return []
        ecritures = [valeurs for cle, valeurs in faits if cle == "ecriture"]
        lignes = [t("sudo password: asked when the deployment starts")]
        for chemin, proprio, mode in ecritures:
            lignes.append(
                t("write into %s — checked: %s %s, writing refused here")
                % (chemin, proprio, mode)
            )
        lignes.append(
            t(
                "the libvirt group opens the qemu:///system socket, not this"
                " directory"
            )
            if ecritures
            else t("the system steps of the script (service, group)")
        )
        if any(
            cle == "socket" and valeurs[0] == "non" for cle, valeurs in faits
        ):
            lignes.append(
                t(
                    "the libvirt socket does not answer without sudo either:"
                    " group absent from this session, or libvirt not started"
                )
            )
        return lignes

    def _qemu_build_deploy_parts(
        self,
        d,
        v,
        arch,
        name,
        eram,
        evcpus,
        disk,
        ssh_key,
        branch,
        dry_run,
        timezone=None,
        locale=None,
        desktop=False,
        prod=False,
        install_cmd="",
        vm_tools=(),
        gpu3d=False,
        git_name="",
        git_email="",
        cache_ca="",
        cache_bypass=False,
        offline=False,
        user="",
        password_hash="",
    ):
        """Construit la commande deploy_qemu.py d'UNE VM (utilisée pour l'aperçu
        dry-run ET le déploiement réel).

        `user` : compte créé par cloud-init ; vide, VM_USER_DEFAULT.
        `password_hash` : empreinte SHA-512 crypt de son mot de passe, passée
        en « --password-hash ». Le clair n'est jamais dans la commande : elle
        s'affiche en aperçu et sudo la journalise. Vide, aucune option de mot
        de passe : le compte n'ouvre que par la clé SSH."""
        from script.todo.deploy_form_lib import desktop_ram

        # Dernier rempart du plancher de RAM d'un bureau : toute interface
        # passe par ici, et deploy_qemu.py prend « --memory » tel quel.
        eram = desktop_ram(eram, desktop, self.QEMU_DESKTOP_MIN_RAM_MB)
        parts = [] if dry_run else ["sudo"]
        parts += [
            self._qemu_script_path(),
            "--distro",
            d,
            "--version",
            v,
            "--name",
            name,
            "--memory",
            str(eram),
            "--vcpus",
            str(evcpus),
            "--user",
            user or VM_USER_DEFAULT,
        ]
        if password_hash:
            parts += ["--password-hash", password_hash]
        if not dry_run:
            # --no-wait-ip : ne bloque pas 90s/VM, l'IP est collectée après.
            parts.append("--no-wait-ip")
        if arch and arch != "amd64":
            parts += ["--arch", arch]
        if ssh_key:
            parts += ["--ssh-key", ssh_key]
        if timezone:
            # Toujours explicite, jamais implicite : la commande affichée en
            # dry-run doit produire la même VM si on la rejoue depuis une autre
            # machine, dont le fuseau serait différent.
            parts += ["--timezone", timezone]
        if locale:
            parts += ["--locale", locale]
        if desktop:
            parts.append("--desktop")
        if gpu3d:
            # « on » et non « auto » : auto s'abstient sur une VM sans écran,
            # or c'est précisément ce que la case permet de demander.
            parts += ["--gpu", "on"]
        if cache_bypass:
            # L'exception l'emporte sur l'autorité : la VM ne rencontrera
            # jamais le cache, lui faire approuver cette signature ne servirait
            # à rien. deploy_qemu.py pose l'exception AVANT de créer la VM.
            parts.append("--cache-bypass")
        elif cache_ca:
            # L'autorité du cache de téléchargement de l'hôte. La VM
            # l'approuve dès son premier démarrage, sans quoi le détournement
            # lui présente un certificat qu'elle rejette.
            parts += ["--cache-ca", cache_ca]
            if offline:
                # L'amont du cache sera coupé : ce qu'aucun cache ne rejoue,
                # l'audit de npm d'abord, est désactivé dans la VM.
                parts.append("--offline")
        # L'identité git de la VM. Sans ces options, deploy_qemu recopie celle
        # de l'HÔTE : le formulaire la montre et permet de la changer, il ne
        # la remplace pas par du vide.
        if git_name:
            parts += ["--git-name", git_name]
        if git_email:
            parts += ["--git-email", git_email]
        # Guide affiché à la connexion SSH de la VM : dans la langue du menu, et
        # avec la section ERPLibre seulement là où ERPLibre sera installé — une
        # VM déployée nue n'annonce pas un dépôt qui n'existe pas.
        parts += ["--lang", get_lang()]
        pose_erplibre = self._qemu_installs_erplibre(branch, install_cmd)
        if pose_erplibre:
            parts += ["--erplibre-dir", self._qemu_guide_dir(prod)]
            target = self._qemu_make_target(install_cmd)
            if target:
                parts += ["--erplibre-make", target]
        extra = 0
        if pose_erplibre:
            # ERPLibre dépasse le minimum : +5 Go de disque.
            extra += self.ERPLIBRE_EXTRA_DISK_GB
        if desktop:
            # GNOME et ses dépendances pèsent autant qu'ERPLibre : sans cette
            # marge, le disque se remplit en pleine installation du bureau.
            extra += self.QEMU_DESKTOP_EXTRA_DISK_GB
        # Les IDE pèsent plus lourd que tout le reste : PyCharm et Android
        # Studio, c'est l'archive téléchargée PUIS son contenu déplié. Compté
        # ici plutôt qu'au petit bonheur, sinon l'installation se termine sur un
        # disque plein après une heure.
        extra += self._qemu_tools_disk_gb(vm_tools, arch, desktop, d)
        # Ce que le guide de connexion annoncera. FILTRÉ par la machine, et
        # non la liste cochée pour le parc : Android Studio n'existe qu'en
        # x86_64 et les extensions GNOME n'ont pas de sens sans bureau —
        # annoncer un outil qui ne sera pas posé enverrait chercher une
        # commande absente. Rien n'est installé par deploy_qemu.py, qui ne
        # s'en sert que pour écrire /etc/motd.
        retenus = self._qemu_tools_for(vm_tools, arch, desktop, d)
        if retenus:
            parts += ["--vm-tools", ",".join(retenus)]
        # TOUJOURS, même sans supplément : sans le drapeau, deploy_qemu.py
        # reprend la taille par défaut du catalogue. Une VM réglée à 60 G mais
        # sans rien à installer repartait donc à 20 G, en silence.
        bigger = self._parse_disk_gb(disk) + extra
        if bigger:
            parts += ["--disk-size", f"{bigger}G"]
        parts.append("--dry-run" if dry_run else "-y")
        return parts

    def _qemu_deploy_parts_for(self, vm, spec, dry_run=False, sudo_n=False):
        """Commande deploy_qemu.py d'une VM de la spec.

        POINT DE PASSAGE UNIQUE des deux interfaces : le formulaire TUI et les
        invites en ligne produisent la même spec, donc forcément la même
        commande. C'est ce qui rend leur divergence vérifiable par un test.

        `sudo_n` : la commande commence par « sudo -n ». Sans ticket valide,
        sudo échoue alors au lieu d'afficher une invite de mot de passe, que
        personne ne verrait derrière un écran plein."""
        install = spec.get("install")
        parts = self._qemu_build_deploy_parts(
            vm["distro"],
            vm["version"],
            vm["arch"],
            vm["name"],
            vm["ram"],
            vm["vcpus"],
            vm["disk"],
            spec.get("ssh_key"),
            install["branch"] if install else None,
            dry_run=dry_run,
            timezone=spec.get("timezone"),
            locale=spec.get("locale"),
            # Le type suit la VM. Repli sur la valeur de spec pour la CLI,
            # qui ne pose la question qu'une fois pour tout le parc.
            #
            # La SAVEUR, et non un booléen : les extensions GNOME n'ont pas de
            # sens sous Cinnamon, et c'est ici que se calcule la place disque
            # des outils. « --desktop » ne regarde que la vérité de la valeur,
            # une chaîne non vide lui va aussi bien.
            desktop=vm.get("desktop", spec.get("desktop")) or "",
            # Les deux servent au guide de connexion : où ERPLibre sera posé, et
            # quelle cible make le remettra à jour.
            prod=bool(install and install.get("prod")),
            # La commande DE CETTE VM, pas seulement celle du formulaire :
            # elle décide de la marge disque et de ce que le guide annonce.
            # Une VM Proxmox recevait sinon les cinq gigaoctets d'ERPLibre et
            # une cible make qu'elle n'aurait jamais.
            install_cmd=(
                vm.get("install_cmd") or (install or {}).get("cmd") or ""
            ),
            vm_tools=spec.get("vm_tools") or (),
            gpu3d=bool(spec.get("gpu3d")),
            git_name=spec.get("git_name") or "",
            git_email=spec.get("git_email") or "",
            # L'autorité est posée dès que le service TOURNE, sans égard à
            # la case : l'interception est transparente et vaut pour tout le
            # pont, si bien qu'une VM privée de l'autorité est quand même
            # détournée et échoue sur « self-signed certificate in
            # certificate chain » à chaque téléchargement HTTPS. Le seul
            # contournement vrai est d'arrêter le service, qui emporte ses
            # règles avec lui.
            #
            # Le chemin est relu à chaque commande : désinstaller le cache
            # entre deux déploiements ne doit pas laisser une VM approuver une
            # autorité disparue.
            cache_ca=(
                self._qemu_cache_ca_path() if self._qemu_cache_active() else ""
            ),
            cache_bypass=bool(spec.get("cache_bypass")),
            offline=bool(spec.get("offline")),
            user=spec.get("user") or "",
            password_hash=self._qemu_vm_password_hash(spec),
        )
        if sudo_n and parts[:1] == ["sudo"]:
            parts.insert(1, "-n")
        return parts

    # Le mot de passe du compte de la VM, en clair, n'existe qu'ici : dans
    # l'attribut d'instance `_qemu_vm_secret`, posé par l'interface (TUI ou
    # invites) quand l'utilisateur en choisit un autre que le défaut. Il ne
    # va jamais dans la spec, un fichier, un journal ou une commande : la
    # création reçoit son empreinte, l'invité le reçoit par l'entrée
    # standard de ssh (_qemu_vm_login_push_cmd).
    _qemu_vm_secret = None

    def _qemu_set_vm_secret(self, secret):
        """Pose (ou retire, avec None ou "") le mot de passe en clair choisi
        à l'écran ou aux invites. Rappel « vm_secret_sink » des formulaires.

        Gardé en VmSecret : chaque variable qui le reçoit ensuite (mémo de
        l'empreinte, relance, enveloppe du suivi) reste masquée dans une
        trace qui affiche les variables locales."""
        self._qemu_vm_secret = VmSecret(secret) if secret else None

    def _qemu_vm_secret_restore(self, spec, secret):
        """Remet en mémoire le clair d'une spec gardée, s'il en est bien le
        mot de passe. Rend vrai quand il l'est.

        La spec d'une VM à recréer ne porte que l'empreinte : le clair saisi
        est recalculé avec son sel (deploy_qemu.password_matches_hash), puis
        posé dans `_qemu_vm_secret` et `_qemu_vm_hash_memo`, ce qui le rend à
        _qemu_vm_password pour cette spec. Un autre mot de passe ne touche à
        rien. Un calcul impossible rend faux."""
        empreinte = spec.get("password_hash") or ""
        if not secret or not empreinte:
            return False
        try:
            verifier = getattr(
                self._qemu_import_module(), "password_matches_hash"
            )
            ok = verifier(secret, empreinte)
        except (Exception, SystemExit):
            return False
        if not ok:
            return False
        self._qemu_set_vm_secret(secret)
        self._qemu_vm_hash_memo = (self._qemu_vm_secret, empreinte)
        return True

    def _qemu_vm_password(self, spec):
        """Le mot de passe en clair du compte de `spec`, ou None.

        « login_default » vrai (ou absent) : le défaut public. Sinon le
        clair en mémoire, `_qemu_vm_secret` ; None s'il manque, ou si la
        spec porte déjà l'empreinte d'un AUTRE mot de passe — la spec d'une
        VM recréée, dont le clair a quitté la mémoire. La vérification passe
        par la mémo de _qemu_vm_password_hash, sans recalcul."""
        if spec.get("login_default", True):
            return VM_PASSWORD_DEFAULT
        secret = self._qemu_vm_secret
        if not secret:
            return None
        empreinte = spec.get("password_hash")
        if empreinte and getattr(self, "_qemu_vm_hash_memo", None) != (
            secret,
            empreinte,
        ):
            return None
        return secret

    def _qemu_vm_password_hash(self, spec):
        """Empreinte SHA-512 crypt du compte de `spec`, ou "".

        Celle de la spec d'abord : une VM recréée retrouve le mot de passe de
        sa création. Sinon calculée sur l'hôte par deploy_qemu.hash_password
        à partir de _qemu_vm_password, et mémorisée avec son clair dans
        `_qemu_vm_hash_memo` : l'aperçu et chaque VM d'un même déploiement
        reçoivent la même, sans relancer le calcul. "" quand aucun clair
        n'est connu, ou quand deploy_qemu.py ne se charge pas : sans lui,
        aucune VM ne se crée de toute façon.

        Un calcul impossible lève RuntimeError, au message sans le clair :
        openssl absent (le SystemExit de deploy_qemu.need_tool, qui fermerait
        todo), introuvable au lancement ou en échec. L'exception d'origine
        n'y est pas chaînée : ses cadres, dont celui de subprocess.run qui
        tient le clair en « input », sortiraient avec elle dans une trace."""
        empreinte = spec.get("password_hash")
        if empreinte:
            return empreinte
        secret = self._qemu_vm_password(spec)
        if not secret:
            return ""
        memo = getattr(self, "_qemu_vm_hash_memo", None)
        if memo and memo[0] == secret:
            return memo[1]
        try:
            hacher = getattr(self._qemu_import_module(), "hash_password")
        except Exception:
            return ""
        try:
            empreinte = hacher(secret)
        except SystemExit as exc:
            raison = str(exc)
        except (OSError, subprocess.SubprocessError) as exc:
            raison = type(exc).__name__
        else:
            raison = ""
        if raison:
            raise RuntimeError(
                t("Cannot compute the VM password hash: {reason}").format(
                    reason=raison
                )
            )
        self._qemu_vm_hash_memo = (secret, empreinte)
        return empreinte

    @staticmethod
    def _qemu_login_line(spec):
        """Ligne « compte / mot de passe » du sommaire. Le défaut public se
        nomme ; un mot de passe choisi ne s'écrit jamais."""
        user = spec.get("user") or VM_USER_DEFAULT
        if spec.get("login_default", True):
            # Le défaut public en toutes lettres : lu dans VM_PASSWORD_DEFAULT,
            # il serait pour l'analyse de code un mot de passe qui atteint la
            # sortie.
            return f"{t('Default login:')} {user} / erplibre"
        return (
            f"{t('VM login:')} {user} / {t('password chosen at deployment')}"
        )

    def _qemu_vm_login_file_needed(self, flavour, keep):
        """Vrai si l'invité doit recevoir le mot de passe en clair : un
        bureau servi par GNOME Remote Desktop, dont grdctl veut le clair, ou
        l'option « garder dans la VM »."""
        if keep:
            return True
        if not flavour:
            return False
        # Même repli que _qemu_desktop_remote_cmd : une saveur inconnue est
        # installée comme GNOME.
        de = self._QEMU_DESKTOP.get(flavour) or self._QEMU_DESKTOP["gnome"]
        return de.get("remote") == "grd"

    # Où l'installateur du cache pose son autorité. Un test compare cette
    # valeur au défaut du script d'installation : les deux séparées, la case
    # s'offrirait sans que la VM reçoive rien.
    QEMU_CACHE_CA = "/var/lib/erplibre_go_qemu_cache/ca.crt"
    QEMU_CACHE_SERVICE = "erplibre-go-qemu-cache.service"

    @classmethod
    def _qemu_cache_ca_path(cls):
        """Chemin de l'autorité du cache, ou '' si le cache n'est pas posé.

        L'existence du FICHIER suffit à décider : une autorité approuvée alors
        que le cache est arrêté ne coûte rien à la VM, qui télécharge en
        direct. C'est l'inverse qui casse — un détournement actif sans
        autorité dans l'invité.
        """
        return cls.QEMU_CACHE_CA if os.path.isfile(cls.QEMU_CACHE_CA) else ""

    @classmethod
    def _qemu_cache_active(cls):
        """Le service du cache tourne-t-il ? Sert au DÉFAUT de la case.

        Jamais à l'offrir : c'est le fichier d'autorité qui décide de son
        existence, et l'état d'un service change entre l'affichage du
        formulaire et le déploiement.
        """
        if not cls._qemu_cache_ca_path():
            return False
        try:
            return (
                subprocess.run(
                    [
                        "systemctl",
                        "is-active",
                        "--quiet",
                        cls.QEMU_CACHE_SERVICE,
                    ],
                    check=False,
                    timeout=5,
                ).returncode
                == 0
            )
        except (OSError, subprocess.SubprocessError):
            # Hôte sans systemd, ou systemctl injoignable : on ne prétend pas
            # savoir, et la case s'offre décochée.
            return False

    def _qemu_arches_for(self, distro, arch):
        """Architectures à déployer pour cette distro selon le choix global.
        « all » = uniquement celles que la distro publie réellement."""
        if arch != "all":
            return [arch]
        # Même source que _qemu_arch_distros : « all » ne doit jamais offrir
        # une combinaison que deploy_qemu.py refusera.
        out = ["amd64"]
        for a in ("arm64", "s390x"):
            supported = self._qemu_arch_distros(a)
            if supported and distro in supported:
                out.append(a)
        return out

    def _qemu_catalog_entries(self, mod, distros, arch):
        """Catalogue APLATI : une entrée par (distro, version, architecture).

        Fonction pure, sans I/O : c'est la source unique de ce qui est
        déployable, aussi bien pour la liste granulaire de la CLI que pour la
        liste à cocher du formulaire TUI."""
        flat = []
        # Une distro peut ne publier qu'une partie de ses versions sur une
        # architecture (Fedora ne construit que la courante en s390x). La
        # table vit dans deploy_qemu.py, qui refuse aussi ces combinaisons :
        # une seule source, donc aucun écran n'offre un choix rejeté ensuite.
        only = getattr(mod, "arch_versions", None)
        # La RAM par défaut dépend aussi de l'architecture : même source que la
        # CLI, pour que le formulaire propose ce qu'un déploiement direct ferait.
        ram_for = getattr(mod, "default_ram", lambda _a, r: r)
        for d in distros:
            versions_map, default_v = mod.DISTROS[d]
            for v, (_c, _o, ram, disk) in versions_map.items():
                for a in self._qemu_arches_for(d, arch):
                    if only and v not in only(d, a, versions_map):
                        continue
                    flat.append(
                        {
                            "distro": d,
                            "version": v,
                            "arch": a,
                            "ram": ram_for(a, ram),
                            "disk": disk,
                            "default": v == default_v,
                        }
                    )
        return flat

    @staticmethod
    def _qemu_make_vm(distro, version, arch, ram, disk, vcpus, name):
        """Une VM de la spec. Un seul endroit décrit sa forme."""
        return {
            "name": name,
            "distro": distro,
            "version": version,
            "arch": arch,
            "ram": ram,
            "disk": disk,
            "vcpus": vcpus,
        }

    def _qemu_split_existing(self, vms, domains):
        """Sépare les VM à créer de celles dont le domaine existe déjà.
        `domains` est la liste des noms libvirt, obtenue UNE fois (un seul
        sudo) et non par VM. Renvoie (à_créer, noms_existants)."""
        known = set(domains)
        pending = [vm for vm in vms if vm["name"] not in known]
        existing = [vm["name"] for vm in vms if vm["name"] in known]
        return pending, existing

    def _qemu_check_libvirt_group(self):
        """Prévient si virsh n'est pas joignable sans sudo, et propose de régler.

        Le suivi d'installation tourne DÉTACHÉ, sans tty : il ne peut pas
        répondre à une demande de mot de passe. « sudo -n » y échoue sur tout
        hôte exigeant une authentification interactive, et la VM devient alors
        introuvable dès que son bail DHCP change. Le groupe libvirt est la
        seule voie qui n'exige ni root ni tty.

        Vérifié AVANT de créer quoi que ce soit : découvrir le problème après
        vingt minutes d'installation coûte bien plus cher qu'une question ici.
        """
        probe = subprocess.run(
            ["virsh", "--connect", "qemu:///system", "list", "--name"],
            capture_output=True,
            text=True,
        )
        if probe.returncode == 0:
            return  # joignable sans sudo : rien à signaler

        user = getpass.getuser()
        # Être dans /etc/group ne suffit pas : les groupes d'un processus sont
        # figés à l'ouverture de session. Distinguer les deux cas évite de
        # proposer un usermod déjà fait, et dit la vraie action attendue.
        try:
            declared = user in grp.getgrnam("libvirt").gr_mem
        except KeyError:
            declared = False
        try:
            active = grp.getgrnam("libvirt").gr_gid in os.getgroups()
        except KeyError:
            active = False

        print(f"\n⚠  {t('virsh cannot reach qemu:///system without sudo.')}")
        print(f"   {t('The install monitor runs detached and cannot type a')}")
        print(
            f"   {t('password: it would lose the VM when its lease moves.')}"
        )

        if declared and not active:
            print(
                f"\n   {t('You are in the libvirt group, but this session')}"
            )
            print(f"   {t('predates it. Log out and back in, or run:')}")
            print(f"     newgrp libvirt")
            return
        if active:
            # Groupe présent mais virsh échoue quand même : libvirtd arrêté,
            # socket absente… La cause n'est pas le groupe, ne pas la maquiller.
            print(f"\n   {t('Group is active, so the cause is elsewhere:')}")
            print(f"     {(probe.stderr or '').strip()[:200]}")
            return

        cmd = f"sudo usermod -aG libvirt {shlex.quote(user)}"
        print(f"\n   {t('Add your user to the libvirt group?')}")
        print(f"     {cmd}")
        if not ui.confirm(t("Run it now?"), default=True):
            return
        if os.system(cmd) != 0:
            print(f"   ⚠ {t('Command failed.')}")
            return
        print(f"\n✅ {t('Added. Log out and back in for it to take effect,')}")
        print(f"   {t('or start a new shell with: newgrp libvirt')}")

    def _qemu_check_kvm(self):
        """Prévient quand les VM seront ÉMULÉES faute de KVM.

        « Même architecture que l'hôte » ne veut pas dire accélérée : dans une
        VM sans virtualisation imbriquée, libvirt bascule en TCG sans le dire.
        Une VM s390x sur un hôte s390x lui-même invité KVM sort ainsi en
        « <domain type='qemu'> », et met plusieurs minutes à démarrer. Le
        savoir avant d'attendre vaut mieux que de chercher la cause après."""
        try:
            mod = self._qemu_import_module()
            if mod.kvm_available():
                return
        except Exception:
            return
        try:
            module = mod.nested_module()
        except Exception:
            module = "kvm"
        print(f"\n⚠  {t('KVM is unavailable: the VMs will be EMULATED.')}")
        print(f"   {t('A boot then takes 10-15 min, not under a minute.')}")
        print(
            f"   {t('Cause: /dev/kvm is missing. This host is itself a VM')}"
        )
        print(
            f"   {t('whose hypervisor does not expose nested virtualization.')}"
        )
        print(f"\n   {t('To fix it ON THE PARENT HYPERVISOR, not here:')}")
        print(
            f'     echo "options {module} nested=1"'
            f" | sudo tee /etc/modprobe.d/kvm-nested.conf"
        )
        print(f"     sudo modprobe -r {module} && sudo modprobe {module}")
        print(
            f"   {t('then set this VM to the host-passthrough CPU mode and')}"
        )
        print(
            f"   {t('stop it and start it again - a reboot is not enough.')}"
        )
        print(
            f"\n   {t('Without access to that hypervisor, nothing to do here.')}"
        )

    def _qemu_ask_ui(self):
        """Interface du déploiement : « tui », le formulaire, ou « cli »,
        les invites en ligne ; None pour [0]. La préférence peut trancher
        d'avance (menu Configuration) ; « ask » pose la question
        (`ui.choose`), la TUI sur une réponse vide."""
        pref = todo_prefs.get("qemu_deploy_ui")
        if pref in ("tui", "cli"):
            return pref
        return ui.choose(
            f"{t('Interface:')}\n"
            f"  {t('(change the default in TODO > Configuration)')}",
            ["tui", "cli"],
            default="tui",
            labels=[t("TUI form"), t("Classic questions (line by line)")],
        )

    def _qemu_form_context(self, mod):
        """Données préchargées pour le formulaire TUI.

        TOUT ce qui exige sudo (liste des domaines) ou le réseau (branches)
        est fait ICI, pendant que le terminal est encore à nous : une invite
        de mot de passe pendant que Textual affiche casserait l'écran."""
        from script.todo.deploy_form_lib import catalog_order

        native = self._native_arch()
        arches = ["amd64", "arm64", "s390x"]
        if native not in arches:
            arches.insert(0, native)
        arches.append("all")

        catalog = {}
        for a in arches:
            distros = list(mod.DISTROS)
            if a != "all":
                allowed = self._qemu_arch_distros(a)
                if allowed is not None:
                    distros = [d for d in distros if d in allowed]
            entries = self._qemu_catalog_entries(mod, distros, a)
            for e in entries:
                # Le nom est calculé ici : le formulaire reste pure donnée.
                e["name"] = self._qemu_infra_name(
                    e["distro"], e["version"], e["arch"]
                )
            # Trié pour la liste à cocher seulement : la CLI granulaire garde
            # l'ordre du catalogue, ses numéros sont ceux qu'on retape.
            catalog[a] = catalog_order(entries)

        print(f"\n{t('Loading (VM list, branches)...')}")
        disque_libre, disque_total = self._host_disk_gb()
        return {
            "catalog": catalog,
            "arches": arches,
            "native": native,
            "domains": self._qemu_list_domains(),
            "branches": self._qemu_branch_list() or ["master"],
            # La branche du dépôt : c'est elle qu'on déploie le plus souvent.
            "branch_current": self._qemu_repo_branch(),
            "install_profiles": self._qemu_install_profiles(),
            # Les systèmes qui IMPOSENT ce qu'on installe dessus. Sans cette
            # table, le formulaire posait ERPLibre + Odoo 18 sur une VM
            # Proxmox — l'invite en ligne, elle, savait déjà l'éviter.
            "distro_profiles": {
                d: self._qemu_distro_profile(d)
                for d in self._QEMU_DISTRO_PROFILE
                if self._qemu_distro_profile(d)
            },
            "ssh_key": self._qemu_default_ssh_key(),
            # Le cache de téléchargement de CET hôte. Lu ici, comme le reste
            # des mesures : l'écran ne doit rien interroger pendant qu'il
            # affiche. Absent, le formulaire n'offre pas la case.
            "cache_ca": self._qemu_cache_ca_path(),
            "cache_active": self._qemu_cache_active(),
            # La case « hors cache » ne s'offre que là où elle a un effet.
            # Sans service actif rien n'intercepte, et une case sans effet
            # est ce que ce menu a déjà eu, à tort.
            "cache_offert": self._qemu_cache_active(),
            "host_cpu": os.cpu_count() or 2,
            "free_ram": self._host_free_ram_mb(),
            # La place du système de fichiers qui portera les qcow2, lue
            # ICI comme le reste : une lecture disque pendant que Textual
            # affiche n'a pas sa place.
            "free_disk": disque_libre,
            "total_disk": disque_total,
            "base_vcpus": self._QEMU_BASE_VCPUS,
            "cpu_presets": self._QEMU_CPU_PRESETS,
            "ram_presets": self._QEMU_RAM_PRESETS,
            "disk_presets": self._QEMU_DISK_PRESETS,
            "extra_disk_gb": self.ERPLIBRE_EXTRA_DISK_GB,
            **self._qemu_guest_context(),
            # L'aperçu passe par le MÊME constructeur que le déploiement.
            "build_command": lambda vm, spec, dry: " ".join(
                shlex.quote(p)
                for p in self._qemu_deploy_parts_for(vm, spec, dry_run=dry)
            ),
        }

    def _qemu_deploy(self, dry_run=False):
        """Déploiement d'un parc de VM, en trois temps : collecte des choix
        (formulaire TUI ou invites en ligne), aperçu ou exécution. Les deux
        interfaces produisent la MÊME spec."""
        print(f"🚀 {t('Deploy ERPLibre VM(s)!')}")
        try:
            mod = self._qemu_import_module()
        except Exception as exc:
            print(f"{t('Cannot load QEMU catalog: ')}{exc}")
            return
        # Rappel de la dernière installation enregistrée (si historique).
        last = self._qemu_last_run_line()
        if last:
            print(last)
        # Un aperçu ne crée rien : il n'a pas à interroger sur un run en cours.
        if not dry_run and self._qemu_active_install():
            return

        self._qemu_check_libvirt_group()
        self._qemu_check_kvm()

        interface = self._qemu_ask_ui()
        if interface is None:
            return
        if interface == "tui":
            spec = self._qemu_deploy_form(mod, dry_run)
            if spec is None:
                return
            if spec:  # None = annulé, {} = repli sur la CLI
                # Le formulaire signale les disques orphelins mais ne peut pas
                # les effacer : le faire demande root, et une invite de mot de
                # passe dans une application plein écran n'a nulle part où
                # s'afficher. La proposition vient donc ici, terminal rendu.
                if not self._qemu_offer_orphan_removal(
                    [vm["name"] for vm in spec.get("vms") or []]
                ):
                    print(t("Cancelled."))
                    return
                self._qemu_run_spec(spec)
                return

        got = self._qemu_collect_vms_cli(mod)
        if not got:
            return
        res_label, vms = got

        if dry_run:
            self._qemu_print_dry_run(vms)
            return

        spec = self._qemu_collect_options_cli(vms, res_label)
        if not spec:
            return
        self._qemu_run_spec(spec)

    def _qemu_deploy_form(self, mod, dry_run):
        """Ouvre le formulaire TUI. Renvoie la spec, None si annulé, ou {}
        pour retomber sur les invites en ligne (textual absent)."""
        from script.todo import textual_setup

        if not textual_setup.ensure():
            return {}
        try:
            from script.todo.qemu_deploy_form import run_deploy_form

            ctx = self._qemu_form_context(mod)
            spec = run_deploy_form(ctx)
        except ImportError:
            return {}
        if not spec:
            print(t("Cancelled."))
            return None
        if dry_run:
            # L'entrée « aperçu » du menu ne crée rien, même depuis la TUI.
            self._qemu_print_dry_run(spec["vms"])
            return None
        self._qemu_print_recap(spec, spec.get("existing") or [])
        if not self._confirm_or_discard(t("Deploy these VMs now?")):
            # Le clair posé par le formulaire ne survit pas au refus.
            self._qemu_set_vm_secret(None)
            print(t("Cancelled."))
            return None
        return spec

    def _qemu_collect_spec_for_session(self, monitored_names):
        """Choix d'un ajout de VM à un suivi ouvert. Rend la spec, ou None.

        Pose, dans le terminal, toutes les questions du déploiement par le
        menu : groupe libvirt et KVM, formulaire, récapitulatif et
        confirmation, disques orphelins, coupure tenue par un autre
        déploiement, clé SSH, puis « sudo -v ». La spec rendue s'exécute
        ensuite sans terminal (`_qemu_deploie_spec(session=...)`), et chaque
        invite doit donc avoir eu lieu ici.

        `monitored_names` : noms déjà dans le suivi. Une VM à créer qui en
        porte un est refusée ; une VM existante qui en porte un est retirée
        de « existing », puisqu'elle est déjà suivie. Le mode hors ligne est
        refusé : sa coupure se lève à la fin du bloc qui la pose, et ce bloc
        ne couvre pas un suivi déjà ouvert."""
        try:
            mod = self._qemu_import_module()
        except Exception as exc:
            print(f"{t('Cannot load QEMU catalog: ')}{exc}")
            return None
        self._qemu_check_libvirt_group()
        self._qemu_check_kvm()
        spec = self._qemu_deploy_form(mod, False)
        # {} signale un formulaire indisponible : sans lui, rien à ajouter.
        if not spec:
            return None
        if spec.get("offline"):
            print(
                f"{t('Offline deployment is not available from the monitor:')}"
                f" {t('use the deployment menu.')}"
            )
            return None
        suivis = set(monitored_names or ())
        noms = [vm["name"] for vm in spec.get("vms") or []]
        deja = sorted(suivis.intersection(noms))
        if deja:
            print(
                f"{t('Already in the monitor:')} {', '.join(deja)}."
                f" {t('Cancelled.')}"
            )
            return None
        ecartees = sorted(suivis.intersection(spec.get("existing") or []))
        if ecartees:
            print(f"{t('Already in the monitor:')} {', '.join(ecartees)}.")
        spec["existing"] = [
            n for n in spec.get("existing") or [] if n not in suivis
        ]
        if not noms and not spec["existing"]:
            print(t("No VM to install."))
            return None
        if not self._qemu_offer_orphan_removal(noms):
            print(t("Cancelled."))
            return None
        if not self._qemu_en_ligne_malgre_la_coupure():
            return None
        if not self._qemu_ensure_spec_ssh_key(spec):
            return None
        # deploy_qemu.py et virsh partiront sous « sudo -n » : le ticket se
        # prend ici, là où l'invite de mot de passe a un terminal où
        # s'afficher. Des VM existantes seules l'exigent aussi quand libvirt
        # n'est joignable que par sudo.
        if os.geteuid() != 0 and (noms or needs_sudo()):
            if subprocess.run(["sudo", "-v"], check=False).returncode != 0:
                print(t("Cancelled."))
                return None
        return spec

    def _qemu_print_dry_run(self, vms):
        """Aperçu : les commandes deploy_qemu, sans rien créer (ni sudo, ni
        installation). Passe par le point de passage unique, donc montre
        exactement ce qui serait lancé."""
        spec = {"vms": vms, "ssh_key": self._qemu_default_ssh_key()}
        print(f"\n{t('Preview (dry-run):')}")
        for vm in vms:
            parts = self._qemu_deploy_parts_for(vm, spec, dry_run=True)
            print("  " + " ".join(shlex.quote(p) for p in parts))

    def _qemu_collect_vms_cli(self, mod):
        """Invites en ligne : architecture, catalogue, ressources, noms.
        Renvoie (étiquette_de_profil, vms) ou None si rien à faire."""
        distros = list(mod.DISTROS)

        # 0) Architecture du parc (défaut : native ; « all », la dernière
        # option, prend TOUTES les archis supportées ; [0] renonce). Pour une
        # arch précise non-amd64, on restreint le catalogue aux distros qui la
        # publient ; pour « all », chaque distro reçoit uniquement les archis
        # QU'ELLE publie.
        arch = self._qemu_prompt_infra_arch()  # amd64/arm64/s390x/all
        if arch is None:
            return None
        distros = self._qemu_distros_for_arch(distros, arch)
        if not distros:
            print(t("Nothing selected."))
            return None

        # 1) Distributions, sous les règles d'un choix multiple, ou l'une de
        # trois actions : [c] le catalogue complet, [p] la version par défaut
        # de chaque distro (marquée d'un *), [g] la liste à plat de TOUTES les
        # versions × archis. Avec l'architecture « all », chaque version se
        # décline en une VM par archi. Une réponse vide ne prend rien.
        labels = []
        for d in distros:
            default_v = mod.DISTROS[d][1]
            vers = ", ".join(
                (v + " *" if v == default_v else v) for v in mod.DISTROS[d][0]
            )
            labels.append(f"{d} ({vers}){self._qemu_stat_avg('distro', d)}")
        raw = ui.choose(
            t("Distributions:"),
            distros,
            multi=True,
            labels=labels,
            names=dict(zip(distros, distros)),
            letters={
                "c": t("Whole catalog (every version)"),
                "p": t("The main version of each distro (marked *)"),
                "g": t("Pick exact versions (flat list)"),
            },
        )
        if not raw:
            if raw == []:
                print(t("Nothing selected."))
            return None
        selected = self._qemu_pick_versions(mod, distros, arch, raw)
        if selected is None:
            return None
        if not selected:
            print(t("Nothing selected."))
            return None

        # 2b) Ressources par VM : multiplicateur x1..x4 ou « Personnalisé ».
        # Le profil est CUIT dans `selected`, qui porte dès lors les valeurs
        # finales — RAM, disque et vCPU — pour chaque VM.
        host_cpu = os.cpu_count() or 2
        free_ram = self._host_free_ram_mb()
        got = self._qemu_prompt_resources(selected, host_cpu, free_ram)
        if got is None:
            return None
        res_label, selected = got

        # 2c) Personnalisation par VM : nom, disque, RAM, vCPU (à la demande).
        got = self._qemu_customize_vms(selected, host_cpu)
        if got is None:
            return None
        names, selected = got

        vms = [
            self._qemu_make_vm(d, v, a, ram, disk, vcpus, names[i])
            for i, (d, v, ram, disk, a, vcpus) in enumerate(selected)
        ]
        self._qemu_print_plan(vms, res_label, host_cpu, free_ram)
        return res_label, vms

    def _qemu_distros_for_arch(self, distros, arch):
        """Les distributions de `distros` qui publient une image pour
        `arch` ; toutes pour « all », où chacune reçoit ensuite les seules
        archis qu'elle publie. Les distributions écartées sont dites."""
        if arch == "all":
            return distros
        allowed = self._qemu_arch_distros(arch)
        if allowed is None:
            return distros
        keep = [d for d in distros if d in allowed]
        dropped = [d for d in distros if d not in keep]
        if dropped:
            print(
                f"  ⚠ {t('images for this arch only exist for:')} "
                f"{', '.join(allowed)} "
                f"({t('ignored:')} {', '.join(dropped)})"
            )
        return keep

    def _qemu_pick_versions(self, mod, distros, arch, raw):
        """Les VM que désigne `raw`, la réponse aux distributions : une
        liste de distributions, dont chacune demande ses versions, ou
        l'action [c], [p] ou [g]. Rend des (distro, version, ram_mb,
        disque, arch), une par archi de chaque version retenue, ou None
        quand une question de version reçoit [0] ou Ctrl+D."""

        def arches_for(distro):
            return self._qemu_arches_for(distro, arch)

        catalog_all = raw == "c"
        selected = []  # (distro, version, ram_mb, disk_str, arch)
        # RAM par défaut selon l'architecture : celle du catalogue partagé.
        ram_for = getattr(mod, "default_ram", lambda _a, r: r)
        if raw == "g":
            # Liste APLATIE distro + version + ARCHITECTURE : on choisit des
            # combinaisons précises. La liste vient du catalogue partagé avec
            # le formulaire TUI.
            flat = self._qemu_catalog_entries(mod, distros, arch)
            chosen = ui.choose(
                t("All versions:"),
                flat,
                multi=True,
                labels=[
                    f"{e['distro']} {e['version']}"
                    f"{' *' if e['default'] else ''} [{e['arch']}]"
                    f"  (RAM≥{e['ram']}Mo, {e['disk']})"
                    for e in flat
                ],
            )
            if chosen is None:
                return None
            for e in chosen:
                selected.append(
                    (e["distro"], e["version"], e["ram"], e["disk"], e["arch"])
                )
        elif raw == "p":
            # Une VM par distro (version par défaut) × chaque archi supportée.
            for d in distros:
                versions_map, default_v = mod.DISTROS[d]
                _c, _o, ram, disk = versions_map[default_v]
                for a in arches_for(d):
                    selected.append((d, default_v, ram_for(a, ram), disk, a))
        else:
            # 2) Versions par distro (choix multiple) ; toutes si catalogue.
            # [0] renonce au déploiement entier.
            for d in distros if catalog_all else raw:
                versions_map = mod.DISTROS[d][0]
                chosen = list(versions_map)
                if not catalog_all:
                    chosen = ui.choose(
                        f"{t('Versions for')} {d.capitalize()} :",
                        chosen,
                        multi=True,
                        labels=[
                            f"{v}  (RAM≥{ram}Mo, {disk})"
                            f"{self._qemu_stat_avg('version', v, d)}"
                            for v, (_c, _o, ram, disk) in versions_map.items()
                        ],
                        names=dict(zip(chosen, chosen)),
                    )
                if chosen is None:
                    return None
                for v in chosen:
                    _c, _o, ram, disk = versions_map[v]
                    for a in arches_for(d):
                        selected.append((d, v, ram_for(a, ram), disk, a))
        return selected

    def _qemu_print_plan(self, vms, res_label, host_cpu, free_ram):
        """Plan + estimation des ressources de l'hôte."""
        total_ram = sum(vm["ram"] for vm in vms)
        total_disk = sum(self._parse_disk_gb(vm["disk"]) for vm in vms)
        total_cpu = sum(vm["vcpus"] for vm in vms)
        print(f"\n{t('Deployment plan')} ({len(vms)} VM, {res_label}) :")
        for vm in vms:
            print(
                f"  - {vm['name']:<30} {vm['distro']} {vm['version']:<7} "
                f"[{vm['arch']:<5}] {vm['vcpus']} vCPU  RAM {vm['ram']}Mo  "
                f"{t('disk')} {vm['disk']}"
            )
        cpu_warn = (
            f"   ⚠ {t('> host cores')} ({host_cpu})"
            if (total_cpu > host_cpu)
            else ""
        )
        print(f"\n  {t('Total vCPU (all running):')} {total_cpu}{cpu_warn}")
        print(f"  {t('Total RAM (all running):')} {total_ram} Mo")
        print(f"  {t('Total virtual disk (thin qcow2):')} ~{total_disk} G")
        if free_ram:
            print(f"  {t('Host RAM available:')} {free_ram} Mo")
            if total_ram > free_ram:
                warn = t(
                    "Total RAM exceeds host free RAM: not all VMs will run"
                    " at once."
                )
                print(f"  ⚠ {warn}")

    def _qemu_raise_desktop_ram_cli(self, vms):
        """Relève au plancher d'un bureau la RAM des VM graphiques, le dit en
        une ligne, puis refait le contrôle de la RAM libre de l'hôte sur le
        nouveau total : celui du plan, affiché plus haut, ne la comptait pas.
        Rend les VM relevées."""
        from script.todo.deploy_form_lib import raise_desktop_ram

        plancher = self.QEMU_DESKTOP_MIN_RAM_MB
        relevees = raise_desktop_ram(vms, plancher)
        if not relevees:
            return relevees
        noms = ", ".join(vm["name"] for vm in relevees)
        print(
            f"  ⚠ {t('RAM raised to the desktop minimum')} ({plancher} Mo):"
            f" {noms}"
        )
        total = sum(vm["ram"] for vm in vms)
        print(f"  {t('Total RAM (all running):')} {total} Mo")
        libre = self._host_free_ram_mb()
        if libre and total > libre:
            warn = t(
                "Total RAM exceeds host free RAM: not all VMs will run"
                " at once."
            )
            print(f"  ⚠ {warn}")
        return relevees

    def _qemu_ask_desktop(self, distros=None):
        """Serveur, ou serveur plus un bureau. Renvoie "" ou la saveur.

        Serveur par défaut : c'est ce que sert une image cloud, et le bureau
        ajoute une à deux heures d'installation sur une architecture émulée.

        `distros` : systèmes du parc. La question est posée une fois pour
        tout le parc, elle offre donc les saveurs qu'au moins l'un d'eux
        installe ; sans aucune, elle n'est pas posée et rend "". None :
        toutes. Une saveur se choisit aussi par son nom affiché ; None pour
        [0]."""
        from script.todo.deploy_form_lib import desktops_for_fleet

        flavours = list(self._QEMU_DESKTOP)
        if distros is not None:
            flavours = desktops_for_fleet(
                distros,
                flavours,
                {d: self._qemu_desktops_for(d) for d in distros},
            )
            if not flavours:
                return ""
        shown = {self._QEMU_DESKTOP[key]["label"]: key for key in flavours}
        return ui.choose(
            t("VM type:"),
            ["", *flavours],
            default="",
            labels=[
                t("Server (no graphical interface)"),
                *(f"{t('Graphical (server + desktop):')} {s}" for s in shown),
            ],
            names=shown,
        )

    @classmethod
    def _qemu_app_store_needed(cls, vms):
        """Vrai si au moins une VM du parc est à la fois graphique et d'une
        distribution qui livre snapd. Ailleurs la question n'a pas d'objet :
        un serveur ne tire aucun snap, et Debian ou Fedora n'en livrent pas."""
        return any(
            vm.get("desktop") and vm.get("distro") in cls.QEMU_SNAP_DISTROS
            for vm in vms
        )

    def _qemu_ask_app_store(self, vms):
        """Magasin d'applications des VM graphiques Ubuntu : « deb »,
        « flatpak » ou « snap », par son numéro ou ce nom (`ui.choose`),
        deb sur une réponse vide ; None pour [0]. « deb » sans question
        quand aucune VM de `vms` n'en a l'usage
        (`_qemu_app_store_needed`)."""
        if not self._qemu_app_store_needed(vms):
            return "deb"
        keys = [key for key, _label in self.QEMU_APP_STORES]
        return ui.choose(
            f"{t('Application store (graphical Ubuntu VMs):')}\n"
            f"  ⚠ {t('snap needs the store; slow under emulation.')}",
            keys,
            default=keys[0],
            labels=[t(label) for _key, label in self.QEMU_APP_STORES],
            names={key: key for key in keys},
        )

    def _qemu_ask_vm_tools(self, vms):
        """Outils de développement des VM graphiques : un choix multiple
        (`ui.choose`), par numéro, plage, nom ou `tout`, vide pour aucun ;
        un tuple de clés, ou None pour [0].

        Ne montre que ce qu'au moins une VM du parc peut recevoir : les IDE
        graphiques disparaissent d'un parc de serveurs, où ils n'auraient rien
        pour s'afficher, et la compilation mobile reste offerte — elle compile,
        elle n'affiche pas. La réponse vaut pour tout le parc et sera filtrée
        machine par machine. Une liste plutôt que quatre questions oui/non,
        qui alourdiraient une séquence d'invites déjà longue."""
        choices = [
            c
            for c in self._qemu_vm_tool_choices()
            if any(
                self._qemu_tools_for(
                    (c[0],),
                    vm.get("arch", "amd64"),
                    vm.get("desktop", ""),
                    vm.get("distro", ""),
                )
                for vm in vms
            )
        ]
        if not choices:
            return ()
        question = t("Development tools:")
        # Le mobile fait échouer la VM quand l'application ne compile pas :
        # c'est le but, mais il vaut mieux le savoir avant de cocher.
        if any(k == "mobile" for k, _l, _h in choices):
            question += (
                f"\n  ⚠ {t('a failed mobile build marks the VM as failed')}"
            )
        gb = ", ".join(
            f"{label} +{self._QEMU_VM_TOOLS[key]['disk_gb']} Go"
            for key, label, _hint in choices
        )
        keys = [key for key, _label, _hint in choices]
        picked = ui.choose(
            f"{question}\n  {t('Disk needed:')} {gb}",
            keys,
            multi=True,
            labels=[f"{label} — {hint}" for _key, label, hint in choices],
            names={label: key for key, label, _hint in choices},
        )
        return None if picked is None else tuple(picked)

    def _qemu_ask_vm_account(self):
        """Le compte de la VM, aux invites. Rend (utilisateur, mot de passe
        par défaut ?, garder dans la VM ?), ou None pour [0] au choix du
        mot de passe ou Ctrl+D à l'une des questions : le clair en mémoire
        est alors retiré, aucun n'est posé.

        Le mot de passe se choisit par `ui.choose` : le défaut public, marqué,
        un mot de passe généré ou un mot de passe tapé. Le clair choisi part
        à _qemu_set_vm_secret, jamais dans la valeur rendue. Un mot de passe
        généré s'écrit sur sys.__stdout__ : le sys.stdout de todo
        (todo_journal.Duplicateur) recopie au journal ce qu'il affiche, le
        flux d'origine non. Un mot de passe tapé passe par `ui.secret`, qui
        ne l'affiche pas, puis se confirme."""
        from script.todo.deploy_form_lib import (
            generate_vm_password,
            validate_vm_user,
        )

        print(f"\n{t('VM account')}")
        try:
            while True:
                user = (
                    ui.ask(f"  {t('VM user')} [{VM_USER_DEFAULT}] : ").strip()
                    or VM_USER_DEFAULT
                )
                erreur = validate_vm_user(user)
                if not erreur:
                    break
                print(f"  ⚠ {erreur}")
            choix = ui.choose(
                f"{t('VM password')} :",
                ["public", "generate", "type"],
                labels=[
                    t("Keep {default}, the public password").format(
                        default=VM_PASSWORD_DEFAULT
                    ),
                    t("Generate password"),
                    t("Type it"),
                ],
                default="public",
            )
            if choix is None:
                self._qemu_set_vm_secret(None)
                return None
            secret = None
            if choix == "generate":
                secret = generate_vm_password()
                sys.__stdout__.write(
                    f"  {t('Generated password, note it now:')} {secret}\n"
                )
                sys.__stdout__.flush()
            elif choix == "type":
                secret = self._qemu_type_vm_password()
            keep = ui.confirm(
                t("Keep the password in the VM?"), default=False, back=True
            )
        except EOFError:
            keep = None
        if keep is None:
            self._qemu_set_vm_secret(None)
            return None
        if keep:
            print(f"    {t('Read it with:')} {VM_LOGIN_READ_CMD}")
        self._qemu_set_vm_secret(secret)
        return user, secret is None, keep

    @staticmethod
    def _qemu_type_vm_password():
        """Mot de passe tapé deux fois par `ui.secret`, ou None pour garder
        le défaut public : une première saisie vide, ou le défaut lui-même.
        Une saisie refusée par vm_login_value_error, ou deux saisies qui
        diffèrent, reposent la question. Ctrl+D lève EOFError, que
        l'appelant lit comme un retour."""
        from script.todo.deploy_form_lib import vm_login_value_error

        while True:
            premier = ui.secret(f"  {t('VM password')} : ")
            if not premier:
                print(f"  {t('Empty: the default password is kept.')}")
                return None
            erreur = vm_login_value_error(premier)
            if erreur:
                print(f"  ⚠ {erreur}")
                continue
            if ui.secret(f"  {t('Confirm the password')} : ") != premier:
                print(f"  ⚠ {t('The passwords do not match.')}")
                continue
            return None if premier == VM_PASSWORD_DEFAULT else premier

    def _qemu_ask_ai_tools(self, vm_tools):
        """(agent, nom, courriel) — rien à poser si l'outil n'est pas coché ;
        None pour [0] au choix de l'agent (`ui.choose`), ou pour Ctrl+D au
        nom ou au courriel.

        Le nom et le courriel sont proposés avec l'identité de l'HÔTE, qui
        est ce que la VM reçoit aujourd'hui : une réponse vide la garde. Sans
        ce défaut affiché, un champ vide se lirait comme une identité absente
        et inviterait à la ressaisir pour rien.
        """
        from script.todo import dev_tools

        if "aidev" not in (vm_tools or ()):
            return "", "", ""
        agent = ui.choose(
            f"{t('AI coding tools')} :",
            list(dev_tools.AGENTS),
            default=dev_tools.AGENT_DEFAUT,
        )
        if agent is None:
            return None
        hote_nom = self._qemu_host_git("user.name")
        hote_mail = self._qemu_host_git("user.email")
        try:
            nom = ui.ask(f"    {t('Name for git')} [{hote_nom}] : ").strip()
            mail = ui.ask(f"    {t('Email for git')} [{hote_mail}] : ").strip()
        except EOFError:
            return None
        return agent, nom, mail

    def _qemu_ask_python_provider(self, arches):
        """« mise » (CPython précompilé) ou « pyenv » (compilation), par
        son numéro ou ce nom (`ui.choose`), mise sur une réponse vide ;
        None pour [0].

        `arches` : les architectures du parc à déployer. mise ne publie pas de
        binaire pour toutes — sans aucune de QEMU_MISE_ARCHES la question n'a
        pas de sens : rien n'est posé, et la réponse est « »."""
        usable = [a for a in arches if a in self.QEMU_MISE_ARCHES]
        if not usable:
            # Rien, pas « pyenv » : le mode automatique doit rester libre de
            # préférer un Python de la distribution. Voir _python_provider()
            # dans le formulaire, même raisonnement.
            return ""
        question = t("Python interpreter:")
        skipped = [a for a in arches if a not in self.QEMU_MISE_ARCHES]
        if skipped:
            # Dit AVANT le déploiement plutôt que découvert dans un log.
            question += (
                f"\n  ⚠ {t('mise has no binary for:')} "
                f"{', '.join(sorted(set(skipped)))} — "
                f"{t('those VMs use pyenv')}"
            )
        return ui.choose(
            question,
            ["mise", "pyenv"],
            default="mise",
            labels=[
                t("mise (precompiled, faster)"),
                t("pyenv (compiles from source)"),
            ],
            names={"mise": "mise", "pyenv": "pyenv"},
        )

    def _qemu_host_timezone(self):
        """Fuseau de l'hôte. Défini une seule fois, dans deploy_qemu.py, qui
        est aussi ce qui l'écrit dans le cloud-config : l'invite ne peut donc
        pas proposer un défaut différent de celui réellement appliqué."""
        try:
            mod = self._qemu_import_module()
            return mod.host_timezone()
        except Exception:
            return "UTC"

    def _qemu_ask_timezone(self):
        """Fuseau des VM à créer, celui de l'hôte par défaut ; None pour
        Ctrl+D.

        Une VM qui hérite du fuseau de son opérateur horodate ses journaux et
        ses bases comme lui ; en UTC l'écart ne se remarque qu'après coup."""
        default = self._qemu_host_timezone()
        try:
            answer = ui.ask(f"{t('Timezone for the VMs')} ({default}): ")
        except EOFError:
            return None
        answer = answer.strip()
        if not answer:
            return default
        # Un fuseau inconnu ne casse pas cloud-init : il l'ignore en silence et
        # la VM reste en UTC. Mieux vaut le refuser ici que le découvrir plus
        # tard sur des horodatages faux.
        if not os.path.exists(os.path.join("/usr/share/zoneinfo", answer)):
            print(f"⚠  {t('Unknown timezone, keeping')} {default}")
            return default
        return answer

    def _qemu_ask_locale(self):
        """Locale des VM. « C.UTF-8 » par défaut : les autres déclenchent un
        locale-gen dans l'invité, de l'ordre de 30 s sur s390x — payé à chaque
        déploiement pour un confort dont une VM jetable n'a pas besoin.
        None pour Ctrl+D."""
        default = "C.UTF-8"
        try:
            answer = ui.ask(f"{t('Locale for the VMs')} ({default}): ")
        except EOFError:
            return None
        return answer.strip() or default

    def _qemu_collect_guest_cli(self, vms):
        """Invites en ligne du système invité, dans l'ordre : clé SSH,
        fuseau, locale, puis les listes du type de VM, du magasin
        d'applications, des outils de développement et de l'interpréteur
        Python. Rend {ssh_key, timezone, locale, desktop, vm_tools,
        python_provider, app_store}, les clés dans l'ordre de la spec, ou
        None dès qu'une liste rend None ([0], Ctrl+D) ou que Ctrl+D répond à
        la clé, au fuseau ou à la locale, sans poser les suivantes.

        Le type choisi est posé sur chaque VM de `vms` qui n'en porte pas,
        et le nom de chacune prend le suffixe de son bureau, avant la
        question du magasin."""
        # Clé SSH (partagée par tout le parc). Sans clé, cloud-init n'en
        # injecte aucune : la VM démarre sans accès SSH, donc sans
        # installation ni vérification possibles. On propose donc d'en créer
        # une plutôt que de laisser passer un déploiement inutilisable.
        default_key = self._qemu_default_ssh_key()
        if not default_key:
            print(f"\n⚠  {t('No SSH public key found in ~/.ssh.')}")
            print(f"   {t('Without one the VMs start with no SSH access.')}")
            if ui.confirm(t("Generate one now?"), default=True):
                default_key = self._ssh_ensure_key()
        key_hint = default_key or t("none")
        try:
            ssh_key = ui.ask(f"{t('SSH public key path')} ({key_hint}): ")
        except EOFError:
            return None
        ssh_key = ssh_key.strip() or default_key
        if ssh_key:
            ssh_key = os.path.expanduser(ssh_key)

        timezone = self._qemu_ask_timezone()
        if timezone is None:
            return None
        locale = self._qemu_ask_locale()
        if locale is None:
            return None
        # [0] à l'une des listes qui suivent renonce au déploiement, sans un
        # mot, rien n'étant encore créé.
        desktop = self._qemu_ask_desktop(
            sorted({vm.get("distro") or "" for vm in vms})
        )
        if desktop is None:
            return None
        # La CLI ne pose qu'un type pour tout le parc : on le recopie sur chaque
        # VM avant de décider du magasin, qui ne concerne que les graphiques.
        # Le nom suit le type, exactement comme dans le formulaire — c'est la
        # même fonction, pas une seconde implémentation.
        from script.todo.qemu_deploy_form import vm_name

        suffixes = self._qemu_desktop_suffixes()
        restent_serveurs = []
        for _vm in vms:
            _vm.setdefault("desktop", desktop)
            # Une saveur que le système de la VM n'installe pas ferait
            # échouer son installation : la VM reste un serveur, et on le dit.
            offertes = self._qemu_desktops_for(_vm.get("distro") or "")
            if _vm.get("desktop") and _vm["desktop"] not in offertes:
                _vm["desktop"] = ""
                restent_serveurs.append(_vm["name"])
            _vm["name"] = vm_name(_vm["name"], _vm.get("desktop"), suffixes)
        if restent_serveurs:
            note = t("No such desktop for their system, kept as servers:")
            print(f"  ⚠ {note} {', '.join(restent_serveurs)}")
        # Les ressources ont été choisies AVANT le type : une VM graphique
        # monte ici au plancher de RAM d'un bureau, et le récapitulatif comme
        # le contrôle de la RAM libre lisent la valeur relevée.
        self._qemu_raise_desktop_ram_cli(vms)
        app_store = self._qemu_ask_app_store(vms)
        if app_store is None:
            return None
        vm_tools = self._qemu_ask_vm_tools(vms)
        if vm_tools is None:
            return None
        python_provider = self._qemu_ask_python_provider(
            [vm["arch"] for vm in vms]
        )
        if python_provider is None:
            return None
        return {
            "ssh_key": ssh_key,
            "timezone": timezone,
            "locale": locale,
            "desktop": desktop,
            "vm_tools": vm_tools,
            "python_provider": python_provider,
            "app_store": app_store,
        }

    @staticmethod
    def _qemu_ask_parallelism(n_jobs):
        """Nombre de déploiements en parallèle, une question texte du port,
        pour `n_jobs` VM à créer ; None pour Ctrl+D.

        Par défaut UNE EXÉCUTION PAR INSTALLATION : le plafond du nombre de
        CPU ne s'applique pas, c'est le nombre de VM qui fait foi. « n »
        retombe sur ce plafond, et un nombre vaut pour lui-même, 1 au
        moins — même règle que les autres invites. Une faute est dite et la
        question revient."""
        default_par = n_jobs or 1
        cpu_par = min(n_jobs, os.cpu_count() or 4) or 1
        print(f"  [n] {t('limit to host cores')} ({cpu_par})")
        while True:
            try:
                raw = ui.ask(
                    f"{t('Parallel deployments (default:')} {default_par}, "
                    f"{n_jobs} {t('VMs')}): "
                )
            except EOFError:
                return None
            raw = raw.strip().lower()
            if raw == "n":
                return cpu_par
            if not raw:
                return default_par
            try:
                return max(1, int(raw))
            except ValueError:
                print(f"{t('Invalid choice: ')}{raw}")

    def _qemu_collect_options_cli(self, vms, res_label):
        """Invites en ligne : système invité (`_qemu_collect_guest_cli`),
        installation ERPLibre, ~/.ssh/config, parallélisme, puis
        récapitulatif et confirmation.
        Renvoie la spec complète, ou None si l'utilisateur renonce."""
        guest = self._qemu_collect_guest_cli(vms)
        if guest is None:
            return None

        # 4) Option : installer ERPLibre dans ~/git/erplibre de chaque VM.
        install = None
        ans = ui.confirm(
            t("Install ERPLibre into ~/git/erplibre on each VM?"), default=True
        )
        if not ans and any(v.get("distro") == "proxmox" for v in vms):
            # C'est par cette étape que passe l'installation de Proxmox : sans
            # elle la VM reste une Debian nue, ce qui n'est pas ce qu'on a
            # demandé en choisissant « Proxmox VE » comme système.
            print(
                f"\n  ⚠ {t('Proxmox will NOT be installed: plain Debian VM.')}"
            )
            print(
                f"    {t('Later, in the VM:')}"
                " sudo ./script/proxmox/install_proxmox.sh"
            )
        if ans:
            # [0] à la branche, à dev ou prod (~/git et SELinux relâché, ou
            # /opt et confiné) ou au profil renonce au déploiement, dont
            # rien n'est encore créé.
            answers = self._qemu_install_questions(
                "proxmox"
                if any(v.get("distro") == "proxmox" for v in vms)
                else ""
            )
            if answers is None:
                return None
            branch, prod, (label, cmd) = answers
            monitor = ui.confirm(
                t("Interactive monitoring dashboard?"), default=True
            )
            install = {
                "branch": branch,
                "prod": prod,
                "label": label,
                "cmd": cmd,
                "monitor": monitor,
            }
        else:
            # Rien à installer : le suivi garde tout son sens — il regarde les
            # VM arriver (cloud-init, puis relevé système) et porte le tableau
            # d'état, de débit d'écriture, de RAM et de disque. La question
            # était posée DANS la branche ERPLibre : refuser l'une emportait
            # l'autre sans qu'on l'ait demandé.
            monitor = ui.confirm(
                t("Watch the VMs start (no install)?"), default=True
            )

        # Posée même sans bureau : une VM sans console peut vouloir un
        # virtio-gpu accéléré, et c'est ce que « auto » n'accorde jamais.
        gpu3d = ui.confirm(
            t("3D acceleration (host GPU), even without a screen?"),
            default=False,
        )

        # Posée seulement quand un cache tourne : ailleurs, la réponse ne
        # changerait rien et la question ferait croire le contraire.
        cache_bypass = False
        if self._qemu_cache_active():
            cache_bypass = ui.confirm(
                t("Keep this VM out of the download cache?"), default=False
            )

        # Ces trois réponses n'ont d'objet que si l'outil est coché : les
        # poser toujours ferait trois questions de plus à qui n'en veut pas.
        ai_tools = self._qemu_ask_ai_tools(guest["vm_tools"])
        if ai_tools is None:
            return None
        ai_agent, git_name, git_email = ai_tools

        add_ssh_config = ui.confirm(
            t("Add each VM to ~/.ssh/config?"), default=True
        )
        # Posé après le type de VM : un bureau GNOME ouvre sa session RDP
        # avec ce mot de passe.
        # [0] ou Ctrl+D au compte renonce, rien n'étant encore créé.
        account = self._qemu_ask_vm_account()
        if account is None:
            return None
        vm_user, login_default, keep_login = account

        # 5) Sépare les VM à CRÉER des déjà existantes AVANT de proposer le
        # parallélisme : on connaît alors le vrai nombre à déployer (affiché
        # dans le prompt) et on peut numéroter chaque tâche.
        pending, existing = self._qemu_split_existing(
            vms, self._qemu_list_domains()
        )
        n_jobs = len(pending)

        # Collisions de noms : une VM déjà définie est ignorée (rien n'est
        # écrasé), mais un qcow2 orphelin fera ÉCHOUER deploy_qemu, qui refuse
        # d'écraser sans --force. On le dit avant, pas après l'attente. Un
        # refus renonce : le clair ne survit pas, comme au refus final.
        if not self._qemu_confirm_collisions(
            existing, [vm["name"] for vm in pending]
        ):
            self._qemu_set_vm_secret(None)
            print(t("Cancelled."))
            return None
        if not pending:
            self._qemu_set_vm_secret(None)
            print(t("Nothing to create - every VM already exists."))
            return None

        # Ctrl+D au parallélisme renonce : le clair part comme aux autres
        # refus.
        parallelism = self._qemu_ask_parallelism(n_jobs)
        if parallelism is None:
            self._qemu_set_vm_secret(None)
            print(t("Cancelled."))
            return None

        spec = {
            "res_label": res_label,
            "vms": pending,
            "existing": existing,
            **guest,
            "install": install,
            # Au niveau du déploiement : le suivi survit à une installation
            # décochée (voir _qemu_run_spec).
            "monitor": monitor,
            "gpu3d": gpu3d,
            "cache_bypass": cache_bypass,
            "ai_agent": ai_agent,
            "git_name": git_name,
            "git_email": git_email,
            "add_ssh_config": add_ssh_config,
            "parallelism": parallelism,
            # Le compte, sans le clair : il est dans _qemu_vm_secret.
            "user": vm_user,
            "login_default": login_default,
            "keep_login_in_vm": keep_login,
        }

        # 6) Récapitulatif final, puis confirmation. Toutes les réponses
        # données jusqu'ici sont rassemblées ici : c'est le dernier point où
        # une erreur de saisie se rattrape sans avoir rien créé.
        self._qemu_print_recap(spec, existing)
        if not self._confirm_or_discard(t("Deploy these VMs now?")):
            self._qemu_set_vm_secret(None)
            print(t("Cancelled."))
            return None
        return spec

    def _qemu_deploy_jobs_cli(self, jobs, workers, stdin=None):
        """Déploiement parallèle, sortie texte. Renvoie
        [(nom, rc, sortie, durée)] — même contrat que la vue TUI.

        `stdin` : l'entrée des travaux. subprocess.DEVNULL derrière un suivi
        ouvert, dont la boucle lit le même terminal : un ssh qui en hérite lui
        vole des frappes pendant toute la création. Hors du suivi, l'entrée
        reste ouverte, une invite sudo pouvant y attendre."""
        from concurrent.futures import ThreadPoolExecutor, as_completed

        def _run(job):
            jid, jname, jparts = job
            j0 = time.time()
            res = subprocess.run(
                jparts, capture_output=True, text=True, stdin=stdin
            )
            out = (res.stdout or "") + (res.stderr or "")
            return jid, jname, res.returncode, out, time.time() - j0

        outcome = []
        with ThreadPoolExecutor(max_workers=workers) as pool:
            futures = [pool.submit(_run, j) for j in jobs]
            # done = ordre de COMPLÉTION (les résultats reviennent dans le
            # désordre) ; jid = ordre de préparation (stable). Durée par VM.
            for done, fut in enumerate(as_completed(futures), 1):
                jid, jname, rc, out, secs = fut.result()
                mark = "✅" if rc == 0 else "❌"
                print(
                    f"\n[{done}/{len(jobs)}] {mark} [{jid}] {jname} "
                    f"(rc={rc}, {self._fmt_dur(secs)})"
                )
                lignes = [ln for ln in out.strip().splitlines() if ln]
                # Une VM qui réussit n'a rien à raconter ; une qui échoue a
                # UNE ligne qui compte, et elle est écrite par l'outil, pas
                # par nous. Quatre lignes ne suffisent pas à l'atteindre :
                # l'épilogue « Échec de la commande » et sa ligne de commande
                # les occupent, et le message de virt-install tombe juste
                # au-dessus de la fenêtre.
                for line in lignes[-4:] if rc == 0 else lignes[-30:]:
                    print(f"    {line}")
                if rc != 0:
                    chemin = self._qemu_save_failure_log(jname, out)
                    if chemin:
                        print(f"    {t('Full output:')} {chemin}")
                    # La 3D est décidée DANS deploy_qemu.py, pas dans l'argv :
                    # sa présence se lit sur la commande que le journal a
                    # rapportée. Le menu n'expose pas « --gpu off », donc la
                    # seule issue depuis ici est de la nommer.
                    if "accel3d=on" in out or "egl-headless" in out:
                        print(f"    {t('3D was on; retry without it:')}")
                        print("      ./script/qemu/deploy_qemu.py --gpu off …")
                outcome.append((jname, rc, out, secs))
        return outcome

    @staticmethod
    def _qemu_save_failure_log(name, out):
        """Écrit la sortie complète d'une création ratée. Rend le chemin.

        L'appelant jette `out` après la boucle : sans ce fichier, l'unique
        trace d'un échec est ce qui a défilé à l'écran. Rend None si l'écriture
        échoue — perdre le journal ne doit pas faire perdre le déploiement.
        """
        try:
            from script.todo.qemu_install_monitor import session_dir

            sur = "".join(
                c if c.isalnum() or c in "-_." else "_" for c in name
            )
            chemin = session_dir() / f"{sur}-create.log"
            chemin.write_text(out, encoding="utf-8", errors="replace")
            return chemin
        except Exception:
            return None

    def _qemu_deploy_jobs_tui(self, jobs, workers):
        """Même chose, en blocs repliables Textual. Renvoie None si textual
        manque, pour que l'appelant retombe sur la sortie texte."""
        from script.todo import textual_setup

        if not textual_setup.ensure():
            return None
        try:
            from script.todo.qemu_deploy_form import run_deploy_progress

            return run_deploy_progress(jobs, workers)
        except ImportError:
            return None

    @contextlib.contextmanager
    def _qemu_sans_internet(self, actif):
        """Coupe l'amont du cache le temps du bloc, et le rebranche toujours.

        Deux sorties tombent : celle du service du cache, et celle que l'hôte
        relaie pour les VM, et la résolution des noms par l'internet. Ce
        qu'une VM demande à l'hôte lui-même reste joignable : le cache, et
        les noms, auxquels l'hôte répond seul une adresse que le cache
        intercepte. Tout ce qui arrive encore dans une VM vient donc du
        disque du cache, et un pas qui prendrait un autre chemin échoue.

        La coupure vaut pour la spec ENTIÈRE, installation comprise : c'est
        l'installation qui télécharge, et une coupure levée avant elle ne
        mesurerait plus rien.

        Elle vaut aussi pour les AUTRES usagers du cache pendant ce temps —
        un déploiement mené en parallèle depuis un autre terminal se
        retrouvera hors ligne sans l'avoir demandé.

        La table est UNIQUE et partagée : deux coupures n'en font qu'une, et
        la première levée ôte les deux. D'où le refus quand un guet tourne
        encore — sa fin lèverait la coupure de ce déploiement-ci en cours de
        route — et la question quand une table est posée sans guet.

        Sur la voie suivie, la levée est confiée au guet dès le lancement des
        installations (`_qemu_confier_la_levee`) ; le « finally » ne la fait
        alors pas, il dit jusqu'à quand l'amont reste coupé. Ailleurs, il lève
        et VÉRIFIE : « rebranché » ne s'affiche que constaté.

        Hors ligne, un verrou de fichier tient le bloc ENTIER, relevés
        compris : deux déploiements lancés ensemble passeraient sinon tous
        deux les relevés avant que l'un ait posé son guet. Tant que la
        coupure est tenue, SIGHUP et SIGTERM déroulent le « finally » au lieu
        de tuer le processus sur place. La commande de coupure elle-même
        tourne DANS le « try » qui lève : un signal reçu pendant qu'elle
        s'exécute, la table déjà posée, trouve la levée sur son chemin. Seule
        une coupure qui rend un échec n'est pas levée — le sudo qui l'a
        refusée refuserait le retrait aussi, et redemanderait un mot de passe.

        En ligne, rien n'est coupé, mais une coupure tenue par un autre
        déploiement ferait tourner celui-ci hors ligne : on le dit et on
        demande (`_qemu_en_ligne_malgre_la_coupure`).
        """
        if not actif:
            if not self._qemu_en_ligne_malgre_la_coupure():
                raise _SansInternetImpossible()
            yield False
            return
        from script.qemu import cache_offline

        # Sans dnsmasq, la coupure des noms ne peut pas se poser, et
        # `cut_cmd` échouerait sans dire pourquoi : on le dit avant de rien
        # toucher.
        if not cache_offline.dnsmasq():
            print(f"\n  ✗ {t('dnsmasq is missing on the host: names cannot')}")
            print(
                f"    {t('be cut. Install the dnsmasq package, then F5.')} "
                f"{t('Nothing deployed.')}"
            )
            raise _SansInternetImpossible()
        with self._qemu_verrou_hors_ligne() as libre:
            if not libre:
                print(
                    f"\n  ✗ {t('Another offline deployment is starting or')}"
                )
                print(
                    f"    {t('running in another terminal.')} "
                    f"{t('Nothing deployed.')}"
                )
                raise _SansInternetImpossible()
            if not self._qemu_coupure_libre():
                raise _SansInternetImpossible()
            anciens = self._qemu_signaux_de_sortie()
            lever = True
            try:
                try:
                    if self._qemu_shell(cache_offline.cut_cmd()):
                        lever = False
                        # Refuser plutôt que déployer quand même : une VM
                        # bâtie avec l'amont debout se bâtit toujours, et son
                        # succès se lirait comme une preuve hors ligne qu'elle
                        # n'est pas.
                        print(
                            f"\n  ✗ {t('Upstream not cut: nothing deployed.')}"
                        )
                        faux = t(
                            "The result would look offline without being so."
                        )
                        print(f"    {faux}")
                        raise _SansInternetImpossible()
                    print(
                        f"\n  ✂ {t('Cache upstream cut for this deployment.')}"
                    )
                    yield True
                finally:
                    if lever:
                        self._qemu_rebrancher()
            finally:
                self._qemu_signaux_rendus(anciens)

    @staticmethod
    def _qemu_verrou_hors_ligne_chemin():
        """Fichier du verrou des déploiements hors ligne, dans le répertoire
        des sessions d'installation."""
        from script.todo.qemu_install_monitor import session_dir

        return session_dir() / ".coupure-hors-ligne.lock"

    @contextlib.contextmanager
    def _qemu_verrou_hors_ligne(self):
        """Tient le verrou exclusif des déploiements hors ligne le temps du
        bloc. Rend False s'il est déjà tenu ailleurs, True sinon.

        `flock` non bloquant : un second terminal est refusé sur-le-champ
        plutôt que mis en attente d'un déploiement qui dure des heures. Le
        verrou tombe avec le descripteur, donc aussi à la mort du processus,
        même par SIGKILL : aucun reste à nettoyer. Le descripteur n'est pas
        hérité (PEP 446) : les installations détachées ne le gardent pas.

        Un fichier impossible à ouvrir rend True : le verrou ne ferme que la
        course entre deux terminaux, les relevés qui suivent tiennent encore.
        """
        try:
            fd = os.open(
                self._qemu_verrou_hors_ligne_chemin(),
                os.O_RDWR | os.O_CREAT,
                0o600,
            )
        except OSError:
            yield True
            return
        try:
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
            libre = True
        except BlockingIOError:
            libre = False
        except OSError:
            # Système de fichiers sans flock : même règle qu'un fichier
            # impossible à ouvrir.
            libre = True
        try:
            yield libre
        finally:
            os.close(fd)

    def _qemu_verrou_tenu_ailleurs(self):
        """Un déploiement hors ligne tient-il le verrou ? Lecture seule.

        Le fichier n'est pas créé : absent, personne ne le tient. Le verrou
        n'est pris qu'un instant pour le sonder, puis rendu.
        """
        try:
            fd = os.open(self._qemu_verrou_hors_ligne_chemin(), os.O_RDWR)
        except OSError:
            return False
        try:
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            return True
        except OSError:
            return False
        finally:
            os.close(fd)
        return False

    def _qemu_coupure_tenue_ailleurs(self):
        """La coupure hors ligne est-elle tenue par un autre déploiement ?
        Lecture seule, sans question : True si son guet attend encore ses
        installations, ou s'il est en train de se lancer (verrou tenu).

        Les deux, et pas le seul verrou : il tombe dès que le déploiement
        hors ligne a confié la levée à son guet, alors que la table reste en
        place jusqu'à la fin de sa dernière installation."""
        from script.qemu import cache_offline

        return (
            self._qemu_shell(cache_offline.guet_actif_cmd()) == 0
            or self._qemu_verrou_tenu_ailleurs()
        )

    def _qemu_en_ligne_malgre_la_coupure(self):
        """Un déploiement EN LIGNE peut-il partir ? True si oui.

        La table est partagée par tout le cache : tant qu'un autre
        déploiement la tient — son guet attend ses installations, ou il est
        encore en train de se lancer —, celui-ci tournerait hors ligne sans
        l'avoir demandé, et ses échecs de téléchargement se liraient comme
        des pannes. On le dit et on demande, « non » par défaut.

        Aucun sudo ici : `guet_actif_cmd` lit l'état d'une unité, et le
        verrou est un fichier de l'utilisateur. Sans guet ni verrou tenu,
        rien n'est demandé.
        """
        from script.qemu import cache_offline

        if self._qemu_shell(cache_offline.guet_actif_cmd()) == 0:
            heures = cache_offline.DUREE_MAX_GUET // 3600
            print(f"\n  ⚠ {t('An offline deployment is still installing.')}")
            print(f"    {t('The cache upstream stays cut until the last')}")
            print(f"    {t('installation ends, at most')} {heures} h.")
            print(f"    {t('This deployment would therefore run offline.')}")
            print(
                f"    {t('Lift it now with:')} "
                f"{cache_offline.lever_maintenant_cmd()}"
            )
        elif self._qemu_verrou_tenu_ailleurs():
            print(f"\n  ⚠ {t('An offline deployment is starting in another')}")
            print(
                f"    {t('terminal: the cache upstream is cut until it ends.')}"
            )
            print(f"    {t('This deployment would therefore run offline.')}")
        else:
            return True
        if not ui.confirm(t("Deploy anyway, offline?"), default=False):
            print(f"  {t('Nothing deployed.')}")
            return False
        return True

    @staticmethod
    def _qemu_signaux_de_sortie():
        """Fait de SIGHUP et SIGTERM une sortie qui déroule les « finally ».

        Leur action par défaut tue le processus sur place : un terminal fermé
        ou une session ssh perdue laisse alors la coupure posée sans fin.
        Ici, le premier signal lève SystemExit(128 + signal) ; les suivants
        sont sans effet, pour qu'un second signal n'interrompe pas la levée en
        cours. Un signal déjà ignoré le reste : lancé sous « nohup », le
        déploiement doit survivre à son terminal.

        Rend {signal: ancien gestionnaire}, à passer à `_qemu_signaux_rendus`.
        Hors du fil principal, `signal.signal` lève ValueError : rien n'est
        posé et le dictionnaire est vide.
        """
        if threading.current_thread() is not threading.main_thread():
            return {}
        deja = []

        def sortir(signum, _frame):
            if deja:
                return
            deja.append(signum)
            raise SystemExit(128 + signum)

        anciens = {}
        for nom in ("SIGHUP", "SIGTERM"):
            num = getattr(signal, nom, None)
            if num is None or signal.getsignal(num) == signal.SIG_IGN:
                continue
            try:
                anciens[num] = signal.signal(num, sortir)
            except (ValueError, OSError):
                continue
        return anciens

    @staticmethod
    def _qemu_signaux_rendus(anciens):
        """Remet les gestionnaires que rend `_qemu_signaux_de_sortie`.

        Un ancien gestionnaire posé hors de Python se lit None : il redevient
        l'action par défaut, la seule qu'on sache rétablir.
        """
        for num, ancien in anciens.items():
            try:
                signal.signal(
                    num, signal.SIG_DFL if ancien is None else ancien
                )
            except (ValueError, OSError, TypeError):
                continue

    def _qemu_coupure_libre(self):
        """Peut-on poser une coupure ? True si oui, False si rien ne doit
        être déployé — l'appelant n'a plus rien à dire, tout est affiché.

        Un guet actif refuse d'office, que la table soit posée ou non : il la
        retirera à la fin des installations qu'il attend, et celle de ce
        déploiement avec. Une table posée sans guet est un reste — processus
        tué, installation synchrone menée depuis un autre terminal — que
        seul l'utilisateur peut juger : on demande, « non » par défaut.
        """
        from script.qemu import cache_offline

        if self._qemu_shell(cache_offline.guet_actif_cmd()) == 0:
            print(
                f"\n  ✗ {t('An offline deployment is still running: the cut')}"
            )
            print(
                f"    {t('is shared, and its end would lift yours.')} "
                f"{t('Nothing deployed.')}"
            )
            print(
                f"    {t('Lift it now with:')} "
                f"{cache_offline.lever_maintenant_cmd()}"
            )
            return False
        if self._qemu_shell(cache_offline.table_posee_cmd()) != 0:
            return True
        print(f"\n  ⚠ {t('The cache upstream is already cut, and nothing')}")
        print(f"    {t('will lift it: an interrupted deployment, or one')}")
        print(f"    {t('still installing without the monitor.')}")
        if not ui.confirm(t("Lift it and continue?"), default=False):
            print(f"  {t('Nothing deployed.')}")
            return False
        self._qemu_shell(cache_offline.restore_cmd())
        return True

    def _qemu_rebrancher(self):
        """Le « finally » de la coupure : lever, ou dire qui lèvera.

        Guet actif : les installations tournent encore, détachées, et c'est
        lui qui lèvera à la dernière. Lever ici les ferait finir en ligne.

        Sinon, TOUJOURS lever — une coupure laissée en place prive le cache de
        réseau bien après, et la panne se découvre ailleurs — puis constater :
        `restore_cmd` rend 0 même quand sudo refuse, et seul un relevé de la
        table dit si l'amont est revenu.
        """
        from script.qemu import cache_offline

        if self._qemu_shell(cache_offline.guet_actif_cmd()) == 0:
            heures = cache_offline.DUREE_MAX_GUET // 3600
            print(f"\n  ✂ {t('The cache upstream stays cut until the last')}")
            print(
                f"    {t('installation ends, at most')} {heures} h."
                f" {t('Lift it now with:')}"
            )
            print(f"    {cache_offline.lever_maintenant_cmd()}")
            return
        self._qemu_shell(cache_offline.restore_cmd())
        if self._qemu_shell(cache_offline.table_posee_cmd()) == 1:
            print(f"  {t('Cache upstream restored.')}")
            return
        print(f"\n  ✗ {t('The cache upstream may still be cut.')}")
        print(f"    {t('Lift it with:')} {cache_offline.restore_cmd()}")

    def _qemu_confier_la_levee(self, manifest):
        """Confie la levée de la coupure à root, le temps des installations.

        Appelée juste après leur lancement et AVANT le tableau de bord : le
        terminal est encore libre pour une invite de mot de passe. L'unité
        attend le marqueur de sortie de chaque journal du manifeste, puis
        lève ; elle survit à la fermeture du tableau de bord comme à la mort
        de ce processus, et le tableau de bord reste détachable.

        Rend True si le guet est posé. En cas d'échec, la coupure reste au
        « finally », c'est-à-dire à la fermeture du tableau de bord : le dire,
        puisque le fermer avant la fin fait finir les installations en ligne.
        """
        from script.qemu import cache_offline
        from script.todo.qemu_install_monitor import EXIT_MARKER

        try:
            with open(manifest, encoding="utf-8") as fh:
                journaux = [vm["log"] for vm in json.load(fh)["vms"]]
        except (OSError, ValueError, KeyError, TypeError):
            journaux = None
        heures = cache_offline.DUREE_MAX_GUET // 3600
        if (
            journaux
            and cache_offline.chemins_surs(journaux)
            and not self._qemu_shell(
                cache_offline.guet_cmd(journaux, EXIT_MARKER)
            )
        ):
            print(f"\n  ✂ {t('The cache upstream comes back when the last')}")
            print(
                f"    {t('installation ends, at most')} {heures} h,"
                f" {t('even if the monitor is closed.')}"
            )
            return True
        print(f"\n  ⚠ {t('Could not hand the lift over to systemd-run:')}")
        print(f"    {t('the cache upstream comes back when the monitor')}")
        print(
            f"    {t('closes; closing it early finishes the installs online.')}"
        )
        return False

    @staticmethod
    def _qemu_shell(cmd, timeout=60):
        """Code de retour d'une commande shell locale, 255 si elle n'a pas
        pu être lancée du tout."""
        try:
            return subprocess.run(
                cmd,
                shell=True,
                capture_output=True,
                text=True,
                timeout=timeout,
            ).returncode
        except (OSError, subprocess.SubprocessError):
            return 255

    def _qemu_run_spec(self, spec):
        """Enveloppe le déploiement de la coupure d'amont qu'il demande.

        Séparée du déploiement lui-même : la spec entière doit tenir dans le
        bloc, et un « with » autour de deux cents lignes déjà indentées se
        relit mal.
        """
        if not self._qemu_ensure_spec_ssh_key(spec):
            return
        try:
            with self._qemu_sans_internet(bool(spec.get("offline"))) as coupee:
                return self._qemu_deploie_spec(spec, coupee=coupee)
        except _SansInternetImpossible:
            return

    @staticmethod
    def _qemu_spec_uses_ssh(spec):
        """Vrai si la spec crée des VM puis les joint par SSH sans terminal.

        Le suivi, l'installation et le bureau passent par un ssh non
        interactif (BatchMode) : seule une clé y ouvre la session, le mot de
        passe n'est jamais proposé. Sans VM à créer, aucune clé n'est injectée
        et la question ne se pose pas."""
        vms = spec.get("vms") or []
        if not vms:
            return False
        return bool(
            spec.get("install")
            or spec.get("desktop")
            or any(vm.get("desktop") for vm in vms)
            or spec.get("monitor", True)
            or spec.get("offline")
        )

    def _qemu_ensure_spec_ssh_key(self, spec):
        """Garantit une clé SSH utilisable AVANT de créer la moindre VM.

        Renvoie True quand le déploiement peut partir : `spec["ssh_key"]`
        désigne alors une clé publique dont la clé privée existe. Renvoie
        False, après l'avoir dit, quand il doit être refusé.

        Une spec sans clé reçoit celle de ~/.ssh, générée au besoin par
        `_ssh_ensure_key` — le défaut que propose déjà la voie guidée. Aucune
        question n'est posée : le formulaire et les enchaînements automatiques
        appellent sans terminal. Une clé NOMMÉE mais inutilisable est refusée
        plutôt que remplacée, pour ne pas injecter une autre clé que celle
        choisie. Sans ce garde, la VM ne connaît que le mot de passe : le
        suivi sonde vingt minutes en vain, puis l'installation échoue sur
        « Permission denied »."""
        if not self._qemu_spec_uses_ssh(spec):
            return True
        pub = os.path.expanduser(spec.get("ssh_key") or "")
        if not pub:
            pub = self._ssh_ensure_key()
        if pub and os.path.isfile(pub) and self._ssh_private_key(pub):
            spec["ssh_key"] = pub
            return True
        print(
            f"\n❌ {t('No usable SSH key: the VMs would be unreachable.')} "
            f"{t('Cancelled.')}"
        )
        if pub:
            need = t("Both the public key and its private key are required:")
            print(f"   {need} {pub}")
        return False

    def _qemu_deploie_spec(self, spec, coupee=False, session=None):
        """Exécute une spec de déploiement : création des VM en parallèle,
        résolution des IP, ~/.ssh/config, installation ERPLibre.

        Ne pose AUCUNE question — tous les choix sont dans la spec, d'où
        qu'elle vienne (invites en ligne ou formulaire TUI).

        `coupee` : l'amont du cache est coupé autour de cet appel. La voie
        suivie en confie alors la levée au guet, dès le lancement.

        `session` : session.json d'un suivi déjà ouvert, qui reçoit les VM
        créées. La méthode tourne alors hors du terminal, derrière ce suivi :
        la sortie texte remplace la vue Textual, deploy_qemu.py part sous
        « sudo -n », le suivi est d'office et seule sa voie est prise, sans
        bilan final. Elle rend {"added": [entrées du manifeste], "failed":
        [noms dont la création a échoué], "no_ip": [noms sans adresse]}.
        Sans `session`, elle ne rend rien."""
        if session:
            # Derrière le suivi, aucun sudo ne doit pouvoir demander un mot de
            # passe : virsh compris, il échoue plutôt que d'attendre une
            # réponse que personne ne voit.
            with sudo_non_interactif():
                return self._qemu_deploie_spec_corps(spec, coupee, session)
        return self._qemu_deploie_spec_corps(spec, coupee, session)

    @staticmethod
    def _qemu_spec_vm(spec, vm):
        """La spec réduite à la seule VM `vm` : tous ses choix de parc, cette
        VM pour seule création, aucune VM « existante ». Rejouée par
        _qemu_deploie_spec, elle recrée cette VM-là à l'identique. La clé
        « recreate » n'y est pas gardée : c'est la demande du moment, pas un
        paramètre de la VM."""
        reduite = {
            k: v
            for k, v in spec.items()
            if k not in ("vms", "existing", "recreate")
        }
        reduite["vms"] = [dict(vm)]
        reduite["existing"] = []
        return reduite

    def _qemu_desktop_map(self, spec):
        """{nom de VM: saveur de bureau, ou "" pour un serveur}, VM à créer
        et VM existantes de la spec.

        Le type de VM est choisi machine par machine dans la TUI ; la CLI
        n'en pose qu'un pour tout le parc. Les deux se ramènent à cette
        carte. Une VM à créer qui porte la clé « desktop », même vide, garde
        sa valeur ; sans la clé, elle reçoit le bureau du parc.

        Une VM existante n'a pas de rangée : elle reçoit le bureau du parc
        si son système sait l'installer (_qemu_desktops_for), et rien sinon
        — une NixOS n'en reçoit aucun. Sa distribution se déduit de son nom
        (_qemu_vm_meta) ; inconnue, le bureau du parc reste."""
        desktop_default = spec.get("desktop") or ""
        desktop_map = {
            vm["name"]: (vm.get("desktop", desktop_default) or "")
            for vm in spec["vms"]
        }
        existantes = [
            n for n in spec.get("existing") or [] if n not in desktop_map
        ]
        if not existantes:
            return desktop_map
        if not desktop_default:
            desktop_map.update(dict.fromkeys(existantes, ""))
            return desktop_map
        try:
            mod = self._qemu_import_module()
        except Exception:
            mod = None
        for name in existantes:
            distro = (self._qemu_vm_meta(name, mod)[0] if mod else None) or ""
            offertes = self._qemu_desktops_for(distro)
            desktop_map[name] = (
                desktop_default if desktop_default in offertes else ""
            )
        return desktop_map

    def _qemu_deploie_spec_corps(self, spec, coupee, session):
        """Corps de _qemu_deploie_spec ; voir sa documentation."""
        # L'empreinte du mot de passe entre dans la spec AVANT les specs par
        # VM : une VM recréée d'après sa spec retrouve le même compte. Une
        # copie, la spec de l'appelant reste telle qu'il l'a donnée.
        spec = dict(spec)
        spec["password_hash"] = self._qemu_vm_password_hash(spec)
        pending = spec["vms"]
        deployed = list(spec.get("existing") or [])
        install = spec.get("install")
        install_branch = install["branch"] if install else None
        # `desktop` reste la reponse a « faut-il installer un bureau quelque
        # part ? », qui declenche la phase d'installation.
        desktop_map = self._qemu_desktop_map(spec)
        desktop = next((d for d in desktop_map.values() if d), "")
        python_provider = spec.get("python_provider") or ""
        app_store = spec.get("app_store") or "deb"
        ai_agent = spec.get("ai_agent") or ""
        # Outils de développement : cochés une fois pour tout le parc, puis
        # filtrés machine par machine (architecture, saveur de bureau).
        vm_tools = tuple(spec.get("vm_tools") or ())
        # Branche par VM : « » sur une VM veut dire « celle du formulaire ».
        branch_map = {
            vm["name"]: (vm.get("branch") or install_branch or "")
            for vm in pending
        }
        for _n in deployed:
            branch_map.setdefault(_n, install_branch or "")
        branch_multi = self._qemu_per_vm(branch_map, install_branch or "")
        base_cmd = install["cmd"] if install else None
        cmd_map = {
            vm["name"]: (vm.get("install_cmd") or base_cmd) for vm in pending
        }
        for _n in deployed:
            cmd_map.setdefault(_n, base_cmd)
        cmd_multi = self._qemu_per_vm(cmd_map, base_cmd)
        # La spec de chaque VM, réduite à elle seule : le suivi la garde pour
        # la recréer avec les mêmes paramètres.
        specs = {vm["name"]: self._qemu_spec_vm(spec, vm) for vm in pending}
        ssh_key = spec.get("ssh_key")
        # La clé injectée par cloud-init est celle de la spec : c'est elle que
        # doit présenter ssh, pas la première venue de l'agent ou de ~/.ssh.
        identity = self._ssh_private_key(ssh_key)
        add_ssh_config = spec["add_ssh_config"]
        parallelism = spec["parallelism"]
        n_jobs = len(pending)
        # Le compte : celui de la spec pour les VM créées ici ; une VM
        # existante garde celui de sa création (_qemu_vm_user).
        created = {vm["name"] for vm in pending}
        users = {
            n: self._qemu_vm_user(n)
            for n in spec.get("existing") or []
            if n not in created
        }
        users.update(
            dict.fromkeys(created, spec.get("user") or VM_USER_DEFAULT)
        )
        keep_login = bool(spec.get("keep_login_in_vm"))
        vm_password = self._qemu_vm_password(spec)

        # Jobs numérotés (k/N) : l'ID suit l'ORDRE de préparation, stable même
        # si les résultats reviennent dans le désordre (exécution parallèle).
        jobs = []  # (id, name, parts)
        for k, vm in enumerate(pending, 1):
            parts = self._qemu_deploy_parts_for(
                vm, spec, dry_run=False, sudo_n=bool(session)
            )
            jobs.append((f"{k}/{n_jobs}", vm["name"], parts))

        deploy_start = time.time()
        n_ok = 0
        failed = []
        if jobs:
            workers = min(parallelism, len(jobs))
            print(
                f"\n{t('Deploying')} {len(jobs)} VM "
                f"({t('parallel jobs:')} {workers})…"
            )
            # Une App Textual ne s'ouvre pas dans le suivi qui tourne déjà.
            if not session and todo_prefs.get("qemu_deploy_progress") == "tui":
                outcome = self._qemu_deploy_jobs_tui(jobs, workers)
            else:
                outcome = None
            if outcome is None:
                outcome = self._qemu_deploy_jobs_cli(
                    jobs,
                    workers,
                    stdin=subprocess.DEVNULL if session else None,
                )
            for name, rc, _out, _secs in outcome:
                if rc == 0:
                    deployed.append(name)
                    n_ok += 1
                else:
                    failed.append(name)
            print(
                f"\n{t('Deploy summary:')} {n_ok} OK, "
                f"{len(jobs) - n_ok} {t('failed')}, "
                f"{len(jobs)} {t('VMs')}, "
                f"{self._fmt_dur(time.time() - deploy_start)}"
            )

        # 6) Résolution des IP EN PARALLÈLE (réutilisée pour ssh_config +
        # install) : une boucle EN SÉRIE bloquait plusieurs minutes par VM
        # émulée SANS sortie -> le dashboard « n'ouvrait jamais ».
        ip_map = {}
        # `desktop` compte aussi : sans IP résolue, l'installation du bureau
        # n'aurait aucune VM à joindre.
        # Le suivi d'une session ouverte joint lui aussi chaque VM par son IP.
        if deployed and (
            add_ssh_config or install_branch or desktop or session
        ):
            labels = {
                nm: f"{k}/{len(deployed)}" for k, nm in enumerate(deployed, 1)
            }
            ip_map = self._qemu_resolve_ips(deployed, labels)

        if add_ssh_config:
            for name in deployed:
                ip = ip_map.get(name)
                if ip:
                    self._write_ssh_config_entry(
                        name,
                        users.get(name) or VM_USER_DEFAULT,
                        ip,
                        identity_file=identity,
                    )

        # 7) Installation ERPLibre (clone + make) et/ou bureau GNOME. Le bureau
        # ne dépend PAS d'ERPLibre : une VM peut être voulue graphique et nue.
        # Il passe par la même commande distante, donc par le même suivi.
        #
        # Et quand il n'y a RIEN à installer, le suivi s'ouvre quand même : la
        # commande distante regarde alors la VM arriver (cloud-init puis relevé
        # système). Sans cela, décocher ERPLibre ferait disparaître le tableau
        # de bord, et le suivi semblerait ne plus fonctionner. Le choix vient
        # du déploiement, pas de l'installation.
        monitor = install["monitor"] if install else spec.get("monitor", True)
        # Hors ligne, le suivi est d'office : seule sa voie confie la levée de
        # la coupure au guet, qui la tient jusqu'à la fin de la dernière
        # installation. Sans lui, la voie synchrone n'a aucun guet, et une spec
        # sans rien à installer lèverait la coupure dès les IP connues, avant
        # que cloud-init et l'agent invité aient fini de télécharger.
        if spec.get("offline") or session:
            monitor = True
        added = []
        if install or desktop or monitor:
            if monitor:
                # Installs détachées en parallèle + dashboard Textual.
                added = self._qemu_install_erplibre_monitored(
                    deployed,
                    branch_map if branch_multi else install_branch,
                    ip_map,
                    cmd_map if cmd_multi else base_cmd,
                    install["prod"] if install else False,
                    desktop=desktop_map,
                    python_provider=python_provider,
                    app_store=app_store,
                    vm_tools=vm_tools,
                    ai_agent=ai_agent,
                    guet_hors_ligne=coupee,
                    deploy_started=deploy_start,
                    # La coupure TENUE, et non la case de la spec : c'est
                    # elle qui fait qu'une réussite prouve le hors ligne.
                    hors_ligne=bool(coupee),
                    identity=identity,
                    session=session,
                    specs=specs,
                    remplace=bool(spec.get("recreate")),
                    users=users,
                    created=created,
                    keep_login=keep_login,
                    vm_password=vm_password,
                )
            elif install:
                print(
                    f"\n{t('Installing ERPLibre on each VM')} "
                    f"({install_branch})…"
                )
                for name in deployed:
                    self._qemu_install_erplibre_vm(
                        name,
                        ssh_key,
                        install_branch,
                        ip_map.get(name),
                        install["cmd"],
                        install["prod"],
                        desktop=desktop_map.get(name, ""),
                        python_provider=python_provider,
                        app_store=app_store,
                        vm_tools=vm_tools,
                        ai_agent=ai_agent,
                        user=users.get(name) or VM_USER_DEFAULT,
                        keep_login=keep_login or name not in created,
                        vm_password=vm_password if name in created else None,
                    )

        if session:
            return {
                "added": added or [],
                "failed": failed,
                "no_ip": [n for n in deployed if not ip_map.get(n)],
            }

        # Sommaire TOTAL (déploiement + résolution IP + ssh_config + install
        # synchrone ; l'install monitorée est détachée, non comptée ici).
        print(f"\n{'═' * 60}")
        print(f"  {t('TOTAL summary')}")
        print(
            f"  {t('VMs deployed:')} {n_ok}/{len(jobs) if jobs else 0}"
            f"  ({t('total incl. existing:')} {len(deployed)})"
        )
        print(
            f"  {t('Total time:')} {self._fmt_dur(time.time() - deploy_start)}"
        )
        print(f"{'═' * 60}")
        print(f"\n✅ {t('ERPLibre infra deployment done.')}")
        print(f"   {self._qemu_login_line(spec)}")
        print(f"   {t('Manage with:')} {sudo_prefix()}virsh list --all")
