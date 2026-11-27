#!/usr/bin/env python3
# © 2021-2026 TechnoLibre (http://www.technolibre.ca)
# License AGPL-3.0 or later (http://www.gnu.org/licenses/agpl)
"""Menu QEMU/KVM : ce qui s'installe DANS la VM.\n\nCe fichier ne cr\u00e9e aucune VM : il fabrique les commandes distantes qu'on y\nex\u00e9cutera. Profils ERPLibre et service Odoo, bureau GNOME et ses saveurs,\nmagasins d'applications, fuseaux, miroirs de paquets, et les outils de\nd\u00e9veloppement (PyCharm, Android Studio, extensions GNOME, compilation mobile,\nAVD, Forgejo).\n\nFronti\u00e8re claire : ici on \u00e9crit du shell destin\u00e9 \u00e0 l'invit\u00e9 ; dans\nqemu_deploy.py on d\u00e9cide QUELLES VM le recevront."""

import base64
import re
import shlex

from script.todo import dev_tools
from script.todo import gnome_suggested_extensions as suggested
from script.todo.deploy_form_lib import VM_LOGIN_FILE, VM_LOGIN_READ_CMD
from script.todo.todo_i18n import t

# Première adresse IPv4 globale de l'invité, à placer dans « $( … ) ».
# « ip » (iproute2) est dans toutes les images du catalogue ; « hostname »
# manque à l'image cloud d'Arch, et son « -I » n'existe que dans net-tools.
QEMU_GUEST_IP_SH = (
    "ip -4 -o addr show scope global 2>/dev/null | awk '{print $4; exit}' | cut -d/ -f1"
)


class QemuInstallMixin:
    """Menu QEMU/KVM : ce qui s'installe DANS la VM.\n\nCe fichier ne cr\u00e9e aucune VM : il fabrique les commandes distantes qu'on y\nex\u00e9cutera. Profils ERPLibre et service Odoo, bureau GNOME et ses saveurs,\nmagasins d'applications, fuseaux, miroirs de paquets, et les outils de\nd\u00e9veloppement (PyCharm, Android Studio, extensions GNOME, compilation mobile,\nAVD, Forgejo).\n\nFronti\u00e8re claire : ici on \u00e9crit du shell destin\u00e9 \u00e0 l'invit\u00e9 ; dans\nqemu_deploy.py on d\u00e9cide QUELLES VM le recevront."""

    # Préparation hôte QEMU/libvirt du profil « ERPLibre Déploiement ».
    # Délègue à deploy_qemu.py --setup-host : les noms de paquets y sont déjà
    # définis pour apt/dnf/pacman/zypper/brew (TOOL_PACKAGES, DAEMON_PACKAGES),
    # et il fait ce que l'ancien one-liner ne faisait PAS — démarrer le démon,
    # ajouter l'utilisateur au groupe libvirt et activer le réseau « default ».
    # Sans le groupe, virt-install retombe sur qemu:///session où « default »
    # n'existe pas : la VM échoue alors que tous les paquets sont installés.
    # L'ancien one-liner finissait par « || true » et masquait ses erreurs.
    # Le redémarrage est consenti ICI et nulle part ailleurs : la VM vient
    # d'être créée, personne ne la regarde, et le noyau fraîchement installé
    # doit être chargé avant que libvirt puisse monter virbr0. Sur un poste de
    # travail, la question se pose — voir _qemu_ensure_tools.
    _QEMU_QEMU_PKGS = (
        "./script/qemu/deploy_qemu.py --setup-host --assume-yes"
        " --reboot-if-needed --assume-yes-reboot"
    )

    def _qemu_ask_prod(self):
        """Environnement cible : dev (défaut) ou prod. En PROD : ERPLibre est
        installé dans /opt/erplibre (au lieu de ~/git/erplibre) et le service
        systemd reste CONFINÉ par SELinux (pas d'unconfined)."""
        print(f"\n{t('Target environment?')}")
        print(f"  [1] {t('Development (~/git/erplibre, SELinux relaxed)')} *")
        print(f"  [2] {t('Production (/opt/erplibre, SELinux enforced)')}")
        sel = input(t("Choice (1-2, default 1): ")).strip()
        return sel == "2"

    @staticmethod
    def _qemu_odoo_versions():
        """Versions majeures du catalogue, la version par défaut en tête —
        elle est le profil proposé par défaut —, puis de la plus récente à
        la plus ancienne. Une version ajoutée au catalogue devient
        installable dans une VM sans toucher à cette liste."""
        from script.todo.version_manager import get_odoo_version

        versions, _installees, _active = get_odoo_version()
        defaut = [v["odoo_version"] for v in versions if v.get("default")]
        autres = sorted(
            (v["odoo_version"] for v in versions if not v.get("default")),
            key=float,
            reverse=True,
        )
        return [v.split(".")[0] for v in defaut + autres]

    def _qemu_install_profiles(self):
        """Profils installables : [(libellé, commande)]. Le premier est le
        défaut. Partagé par l'invite en ligne et le formulaire TUI."""
        profiles = [
            (
                f"ERPLibre + Odoo {v}",
                f"make install_os && make install_odoo_{v}",
            )
            for v in self._qemu_odoo_versions()
        ]
        profiles += [
            (
                t("ERPLibre + all Odoo versions"),
                "make install_os && make install_odoo_all_version",
            ),
            (
                t("ERPLibre only (no Odoo)"),
                "make install_os && ./script/install/install_erplibre.sh",
            ),
            (
                t("ERPLibre mobile (home)"),
                "make install_os && ./mobile/install_and_run.sh",
            ),
            # La base d'ERPLibre Home, sans « make install_os » :
            # l'installateur apporte ses propres paquets, et la VM est prête
            # en quelques minutes. Le bureau est posé avant cette commande,
            # d'où gnome-shell qu'il exige ; .venv.erplibre aussi, d'où il
            # prend repo. La case « erplibre_home_streamdeck » y ajoute le
            # niveau Stream Deck.
            (
                t("ERPLibre Home (no Odoo)"),
                f"{self._QEMU_ERPLIBRE_VENV_CMD} && "
                "./script/install/install_erplibre_home.sh",
            ),
            (
                t("ERPLibre Deployment (+ QEMU + dev)"),
                "make install_os && make install_dev && " + self._QEMU_QEMU_PKGS,
            ),
            (
                t("Proxmox VE hypervisor (no Odoo)"),
                "./script/proxmox/install_proxmox.sh",
            ),
        ]
        return profiles

    # Un système qui IMPOSE ce qu'on installe dessus. Choisir « Proxmox VE »
    # comme système, c'est demander qu'il soit installé : ni ERPLibre, ni
    # Odoo n'ont leur place sur un hyperviseur, et les y poser par défaut
    # était le contraire de ce que le choix exprimait.
    _QEMU_DISTRO_PROFILE = {"proxmox": "Proxmox VE hypervisor (no Odoo)"}

    # Pose .venv.erplibre quand il manque, depuis la racine du checkout.
    # install_erplibre_home.sh prend repo dans ce venv et sort en 1 sans lui :
    # le profil « sans Odoo », les deux cases ERPLibre Home et le test long
    # le lancent avant l'installateur. Un venv déjà là n'est pas reposé.
    # Groupe entre accolades : lié par « && », son échec arrête la chaîne.
    # Lancée sans terminal, sur une image où « make install_os » n'a posé ni
    # compilateur ni en-têtes : EL_NON_INTERACTIVE=1 et EL_INSTALL_MISE=1 font
    # poser mise, et son CPython précompilé, sans rien demander, quand la
    # distribution n'a pas la version de conf/python-erplibre-version. Sans
    # eux, pyenv compilerait, et échouerait.
    _QEMU_ERPLIBRE_VENV_CMD = (
        "{ test -d .venv.erplibre || EL_NON_INTERACTIVE=1 EL_INSTALL_MISE=1"
        " ./script/install/install_erplibre.sh; }"
    )

    def _qemu_distro_profile(self, distro):
        """(libellé, commande) du profil qu'un système impose, ou None.

        Une seule règle, lue par l'invite en ligne comme par le formulaire :
        chacun la redisait, et le formulaire l'avait justement oubliée."""
        voulu = self._QEMU_DISTRO_PROFILE.get(distro)
        if not voulu:
            return None
        cible = t(voulu)
        for entree in self._qemu_install_profiles():
            if entree[0] == cible:
                return entree
        return None

    def _qemu_no_erplibre_cmds(self):
        """Les commandes d'installation qui NE posent pas ERPLibre.

        Déduites de la table des systèmes imposés : le profil hyperviseur
        Proxmox n'installe ni ERPLibre ni Odoo. Rien n'est écrit en dur ici,
        pour qu'ajouter un système à la table suffise."""
        cmds = set()
        for distro in self._QEMU_DISTRO_PROFILE:
            impose = self._qemu_distro_profile(distro)
            if impose:
                cmds.add(impose[1])
        return cmds

    def _qemu_installs_erplibre(self, branch, install_cmd=""):
        """Cette VM va-t-elle VRAIMENT poser ERPLibre ?

        Décidé sur la COMMANDE, pas sur la case : elle seule sait si le dépôt
        sera cloné. C'est ce qui règle les cinq gigaoctets de marge et la
        section ERPLibre du guide affiché à la connexion. Sans commande
        connue, on répond oui : mieux vaut cinq gigaoctets de trop qu'une
        installation qui remplit le disque."""
        if not branch:
            return False
        if not install_cmd:
            return True
        return install_cmd.strip() not in self._qemu_no_erplibre_cmds()

    def _qemu_pick_install_profile(self, distro=""):
        """Choix de CE QU'ON installe sur la VM. Renvoie (label, commande
        finale exécutée dans ~/git/erplibre).

        Le profil qu'un système impose passe en tête, et devient donc le
        défaut de la réponse vide.
        """
        profiles = self._qemu_install_profiles()
        impose = self._qemu_distro_profile(distro)
        if impose:
            profiles.sort(key=lambda p: p[0] != impose[0])
        print(f"\n{t('What to install on the VM(s)?')}")
        for i, (label, _cmd) in enumerate(profiles, 1):
            print(f"  [{i}] {label}{' *' if i == 1 else ''}")
        sel = input(t("Choice (number, blank = Odoo 18): ")).strip()
        try:
            idx = int(sel) - 1
            if 0 <= idx < len(profiles):
                return profiles[idx]
        except ValueError:
            pass
        return profiles[0]  # défaut : ERPLibre + Odoo 18

    @staticmethod
    def _qemu_install_dir(prod):
        """Répertoire d'installation ERPLibre dans la VM : /opt/erplibre en
        PROD (hors /home -> service SELinux confiné possible), sinon
        ~/git/erplibre (dev)."""
        return "/opt/erplibre" if prod else "$HOME/git/erplibre"

    @staticmethod
    def _qemu_guide_dir(prod):
        """Répertoire d'ERPLibre tel que le GUIDE de connexion l'annonce.

        « ~/git/erplibre » plutôt que « $HOME/git/erplibre » : ce chemin n'est
        pas exécuté par un script, il est lu par quelqu'un qui recopie la ligne
        dans son shell — où les deux marchent — et le tilde est la forme qu'il
        reconnaît. En production le chemin est absolu et la question ne se pose
        pas."""
        return "/opt/erplibre" if prod else "~/git/erplibre"

    @staticmethod
    def _qemu_make_target(install_cmd):
        """Cible make qui installe Odoo dans `install_cmd`, pour le guide.

        Les profils s'écrivent « make install_os && make install_odoo_18 » : la
        cible utile est la SECONDE, celle qui installe Odoo, et c'est aussi
        celle qu'on relance après un « git pull ». Les profils qui n'en ont pas
        (« ERPLibre seul », « mobile », « Déploiement ») rendent une chaîne
        vide : le guide s'arrête alors à « git pull » plutôt que d'annoncer une
        cible qui n'est pas celle de cette VM."""
        found = re.findall(r"make\s+(install_odoo\S*)", install_cmd or "")
        return found[-1] if found else ""

    def _qemu_odoo_service_cmd(self, prod=False):
        """Snippet shell (exécuté dans la VM) qui installe ERPLibre/Odoo comme
        service systemd puis l'active. N'est ajouté QUE pour les profils Odoo.

        DEV : ERPLibre sous ~/home. Un service système ne peut PAS exécuter
        du user_home_t sous SELinux, et « SELinuxContext=unconfined » ne suffit
        pas (transition init_t -> unconfined_t refusée -> toujours 203/EXEC).
        Sur une VM de dev jetable, on passe donc SELinux en PERMISSIF (relâché).
        PROD : ERPLibre sous /opt/erplibre (hors user_home_t) -> le service
        reste CONFINÉ par SELinux ; on restaure les contextes (restorecon)."""
        svc_dir = self._qemu_install_dir(prod)
        selinux_shell = 'SELINUX_LINE=""; '  # pas de SELinuxContext (inefficace)
        if prod:
            pre = (
                "command -v restorecon >/dev/null 2>&1 && "
                "sudo restorecon -R /opt/erplibre >/dev/null 2>&1 || true; "
            )
        else:
            # DEV : SELinux permissif (persistant) si actif -> le service peut
            # exécuter run.sh/venv sous /home.
            pre = (
                "if command -v getenforce >/dev/null 2>&1 && "
                '[ "$(getenforce)" = "Enforcing" ]; then '
                "sudo setenforce 0 || true; "
                "sudo sed -i 's/^SELINUX=enforcing/SELINUX=permissive/' "
                "/etc/selinux/config 2>/dev/null || true; fi; "
            )
        # NixOS est reconnu DANS la VM, et non d'après ce que l'hôte croit
        # savoir : la même commande sert au déploiement, au test long et à un
        # « --hote » qu'on n'a pas créé. /etc y est généré depuis le store et
        # monté en lecture seule — le tee plus bas échoue sur « Read-only file
        # system », et l'installation rend 1 à sa dernière étape après que
        # tout le reste a réussi. L'unité vient du module déclaratif posé par
        # « make install_os » ; il ne reste qu'à la relancer, une fois le
        # dépôt en place.
        nixos = (
            "if [ -f /etc/os-release ] && grep -q '^ID=nixos' "
            "/etc/os-release; then "
            "if systemctl cat erplibre.service >/dev/null 2>&1; then "
            "sudo systemctl restart erplibre.service; "
            "else "
            'echo "erplibre.service non déclaré : '
            '« make install_os » pose le module NixOS qui le porte." >&2; '
            "exit 1; fi; "
            "else "
        )
        # SVC_DIR est posé AVANT l'aiguillage : la vérification qui suit le
        # « fi » lit $SVC_DIR/config.conf sur les deux voies.
        return (
            f'SVC_DIR="{svc_dir}"; '
            + nixos
            + "SVC_USER=$(whoami); SVC_GROUP=$(id -gn); "
            + pre
            + selinux_shell
            + "sudo tee /etc/systemd/system/erplibre.service >/dev/null <<UNIT\n"
            "[Unit]\n"
            "Description=ERPLibre\n"
            "Requires=postgresql.service\n"
            "After=network.target network-online.target postgresql.service\n"
            "\n"
            "[Service]\n"
            "Type=simple\n"
            "User=$SVC_USER\n"
            "Group=$SVC_GROUP\n"
            "Restart=always\n"
            "RestartSec=5\n"
            "ExecStart=/bin/bash $SVC_DIR/run.sh\n"
            "WorkingDirectory=$SVC_DIR\n"
            "StandardOutput=journal+console\n"
            "$SELINUX_LINE\n"
            "\n"
            "[Install]\n"
            "WantedBy=multi-user.target\n"
            "UNIT\n"
            "sudo systemctl daemon-reload; "
            # restart et non « enable --now » : ce dernier ne touche pas un
            # service qui tourne déjà, et une machine où l'on installe une
            # autre version d'Odoo continuait de servir l'ancienne — la
            # nouvelle n'était lancée qu'au prochain démarrage.
            "sudo systemctl enable erplibre.service; "
            "sudo systemctl restart erplibre.service; "
            "fi; " + self._qemu_odoo_health_cmd()
        )

    @staticmethod
    def _qemu_odoo_health_cmd(delai=600):
        """Snippet shell (exécuté dans la VM, $SVC_DIR posé) qui vérifie
        qu'Odoo SERT, une fois son service démarré, et sort en 1 sinon.

        Un service actif et un port 8069 ouvert ne prouvent rien : sans rôle
        PostgreSQL, Odoo 14 rend « Internal Server Error » à chaque page, et
        Odoo 15 à 17 affichent le sélecteur de bases, sans qu'aucune base ne
        puisse s'y créer. Deux épreuves, donc :

        - PostgreSQL, par psql, avec le db_user de config.conf, sur le socket
          local comme Odoo quand db_host vaut False. Avec un db_host
          explicite, Odoo passe par TCP et un mot de passe que psql n'a pas :
          l'épreuve est sautée plutôt que fausse ;
        - HTTP sur /web/login, jusqu'à `delai` secondes. Une réponse 5xx deux
          fois de suite échoue. Aucune réponse au bout du délai n'échoue que
          si le service a redémarré ou ne tourne plus : sous émulation, le
          premier démarrage d'Odoo peut dépasser le délai sans que rien ne
          soit cassé, et l'installation entière ne se jette pas pour une
          lenteur.

        Chaque échec nomme la commande à taper sur la VM, puis montre la fin
        du journal du service. Sans psql ou sans curl, l'épreuve
        correspondante est sautée en le disant."""
        journal = (
            'echo "   Journal du service (sudo journalctl -u erplibre) :"; '
            "sudo journalctl -u erplibre.service -n 30 --no-pager -o cat "
            "2>/dev/null | sed 's/^/     /'; "
        )
        return (
            'echo "== Vérification d\'Odoo =="; '
            'EL_CONF="$SVC_DIR/config.conf"; '
            "EL_DBHOST=$(sed -n 's/^db_host *= *//p' \"$EL_CONF\" "
            "2>/dev/null | head -n1); "
            "EL_DBUSER=$(sed -n 's/^db_user *= *//p' \"$EL_CONF\" "
            "2>/dev/null | head -n1); "
            'EL_DBUSER="${EL_DBUSER:-$(whoami)}"; '
            "if ! command -v psql >/dev/null 2>&1; then "
            'echo "   psql absent : connexion PostgreSQL non vérifiée."; '
            'elif [ -n "$EL_DBHOST" ] && [ "$EL_DBHOST" != False ]; then '
            'echo "   db_host = $EL_DBHOST : connexion PostgreSQL non'
            ' vérifiée (TCP, mot de passe)."; '
            'elif ! EL_PG=$(cd / && psql -XAt -U "$EL_DBUSER" -d postgres '
            "-c 'SELECT 1' 2>&1); then "
            'echo "❌ Odoo ne peut pas se connecter à PostgreSQL en tant'
            ' que $EL_DBUSER :"; '
            'echo "   $EL_PG"; '
            'echo "   Si le rôle manque, sur la VM :"; '
            'echo "     sudo runuser -u postgres -- createuser -s $EL_DBUSER'
            ' && sudo systemctl restart erplibre"; '
            "exit 1; "
            "else "
            'echo "   PostgreSQL : connexion en tant que $EL_DBUSER réussie."; '
            "fi; "
            "if ! command -v curl >/dev/null 2>&1; then "
            'echo "   curl absent : réponse HTTP d\'Odoo non vérifiée."; '
            "else "
            "EL_URL=http://127.0.0.1:8069/web/login; "
            f"EL_FIN=$(( $(date +%s) + {delai} )); EL_5XX=0; EL_CODE=000; "
            "while :; do "
            # « || true » : la commande distante tourne sous « set -e », actif
            # ici quand ce bloc ferme la chaîne « && ». Sans réponse, curl
            # écrit 000 et rend 7, ce qui terminerait le shell à la première
            # tentative.
            "EL_CODE=$(curl -s -o /dev/null -m 10 -w '%{http_code}' "
            '"$EL_URL" 2>/dev/null || true); '
            'case "$EL_CODE" in '
            "[1-4]??) break ;; "
            "5??) EL_5XX=$((EL_5XX + 1)); "
            '[ "$EL_5XX" -ge 2 ] && break ;; '
            "*) EL_5XX=0 ;; "
            "esac; "
            '[ "$(date +%s)" -ge "$EL_FIN" ] && break; '
            "sleep 5; "
            "done; "
            # Le verdict porte sur EL_5XX, et non sur le dernier code : un 5xx
            # isolé reçu à l'échéance n'est pas « deux de suite », et rejoint
            # le cas sans réponse. NRestarts distingue un démarrage lent d'un
            # service qui plante en boucle : avec Restart=always et
            # RestartSec=5, systemd relance sans fin, et un unique
            # « is-active » tombe le plus souvent pendant un essai.
            "EL_REDEM=$(systemctl show -p NRestarts --value erplibre.service "
            "2>/dev/null || true); "
            'if [ "${EL_CODE#[1-4]}" != "$EL_CODE" ]; then '
            'echo "   HTTP : $EL_URL répond $EL_CODE."; '
            'elif [ "$EL_5XX" -ge 2 ]; then '
            'echo "❌ Odoo répond HTTP $EL_CODE sur $EL_URL."; '
            + journal
            + 'echo "   Sur la VM : sudo journalctl -u erplibre -f,'
            ' puis rechargez la page."; '
            "exit 1; "
            'elif [ "${EL_REDEM:-0}" -gt 0 ] 2>/dev/null; then '
            'echo "❌ Le service erplibre a redémarré $EL_REDEM fois, et'
            ' Odoo ne répond pas sur $EL_URL."; ' + journal + "exit 1; "
            "elif systemctl is-active --quiet erplibre.service; then "
            f"echo \"   ⚠ Odoo n'a pas répondu en {delai} s, mais son"
            " service tourne : premier démarrage lent ? Sur la VM :"
            ' curl -sI $EL_URL"; '
            "else "
            'echo "❌ Le service erplibre ne tourne plus, et Odoo ne répond'
            ' pas sur $EL_URL."; ' + journal + "exit 1; "
            "fi; "
            "fi"
        )

    # Bureaux disponibles, par gestionnaire de paquets. Une seule source pour
    # la TUI et la CLI. Les noms ont été relevés distribution par
    # distribution, pas déduits : Arch n'a PAS xrdp dans ses dépôts officiels
    # (AUR seulement) et prend TigerVNC, avec un port et un client différents.
    #
    # Côté dnf on installe un ENVIRONNEMENT, pas un groupe : le groupe
    # « gnome-desktop » d'AlmaLinux apporte gdm et gnome-shell mais PAS
    # « base-x », donc aucun serveur X — vérifié dans son comps.xml. Les
    # environnements diffèrent selon la famille (RHEL / Fedora) : « dnf_env »
    # est la cascade des RHEL-likes, le premier qui existe gagne, et
    # « dnf_fedora » ce que Fedora installe à la place. Sans « dnf_fedora »,
    # Fedora suit la cascade.
    #
    # « remote » choisit l'accès distant. « grd » : GNOME Remote Desktop en
    # mode système, le seul serveur RDP qui ouvre une session GNOME sans X11 —
    # xrdp et TigerVNC lancent une session X11 que GNOME 49 et suivants ne
    # livrent plus. Ses paquets sont donc nommés avec le bureau, sur chaque
    # famille. « x11 » : la table _QEMU_DESKTOP_REMOTE, par famille.
    #
    # Les systèmes qui reçoivent chaque saveur sont dans
    # _QEMU_DESKTOP_RELEASES, par version : une famille de paquets ne suffit
    # pas à le dire.
    #
    # Une ligne de paquets est une chaîne, ou un dict résolu par
    # _qemu_desktop_value : « distro:version », puis « distro », puis « * ».
    # Une ligne absente pour le système fait échouer la commande sur ce
    # gestionnaire.
    #
    # Champs des saveurs ajoutées après GNOME et Cinnamon :
    #   dnf          ligne « dnf install » (@environnements et paquets) ; à
    #                défaut, la cascade dnf_env des deux premières saveurs ;
    #   dnf_exclude  paquets écartés (« -x ») de cette ligne, retentée sans
    #                eux si dnf refuse : un groupe peut en exiger un ;
    #   probe        binaire du bureau, cherché une fois les paquets posés
    #                (comme pour GNOME et Cinnamon) ;
    #   dm_force     « systemctl enable --force » : plusieurs gestionnaires
    #                d'affichage déclarent display-manager.service, et le
    #                premier installé garde l'alias sans --force ;
    #   apt_dm       (paquet, binaire) du gestionnaire sur apt : la réponse
    #                debconf shared/default-x-display-manager, et le contenu
    #                de /etc/X11/default-display-manager, que l'unité sddm
    #                de Debian vérifie avant de démarrer ;
    #   suse_dm      l'alternative default-displaymanager d'openSUSE ;
    #   system_done  témoin système d'un assistant de premier démarrage ;
    #   x_session    commande de session que xrdp lance par ~/.xsession et
    #                ~/.Xclients, pour une saveur à accès « x11 » ;
    #   vnc_session  session X de TigerVNC sur Arch (nom du fichier de
    #                /usr/share/xsessions, sans .desktop).
    #
    # « remote » peut dépendre du système (dict) : grd, x11 (xrdp, TigerVNC
    # sur Arch), krdp, wayvnc, ou console (aucun serveur posé).
    _QEMU_DESKTOP = {
        "gnome": {
            "label": "GNOME",
            "apt": "gnome-core dbus-x11 gnome-remote-desktop openssl",
            "dnf_env": "graphical-server-environment "
            "workstation-product-environment gnome-desktop",
            "dnf_fedora": "workstation-product-environment",
            # Paquet exclu (« -x ») de l'installation Fedora : l'image cloud
            # n'a pas de pare-feu, et le groupe « core » de l'environnement
            # de poste de travail en apporte un, activé au prochain
            # démarrage, qui fermerait 3389. Propre à GNOME : le groupe
            # cinnamon-desktop exige firewall-config, qui requiert firewalld,
            # et l'exclure y ferait échouer toute l'installation.
            "dnf_fedora_exclude": "firewalld",
            # Posés après l'environnement, en étape gardée : le groupe
            # gnome-desktop les apporte déjà, et leur absence ne coûte que
            # l'accès distant, pas le bureau.
            "dnf_remote": "gnome-remote-desktop openssl",
            "pacman": "gnome gdm gnome-remote-desktop openssl",
            # grdctl --system se relance par pkexec, paquet à part sur
            # openSUSE : sans lui, chaque appel échoue en rendant 0.
            "zypper": "patterns-gnome-gnome_basic gdm "
            "gnome-remote-desktop openssl pkexec",
            "service": "gdm",
            # Fichier témoin, sous le $HOME de l'utilisateur de la VM, qui
            # dit l'assistant de premier démarrage déjà passé : sans lui, il
            # s'ouvre à la première connexion, console comme RDP, et le
            # groupe gnome-desktop de Fedora le rend obligatoire.
            "first_login_done": ".config/gnome-initial-setup-done",
            # Le binaire du bureau, cherché une fois les paquets posés. Un
            # groupe ou un environnement peut réussir sans l'apporter, et un
            # bureau sans son shell n'est pas un bureau.
            "probe": "gnome-shell",
            "remote": "grd",
            # Suffixe ajouté au nom de VM, donc au nom d'hôte. Une VM
            # graphique se reconnaît alors d'un « virsh list », et deux VM de
            # même distribution mais de types différents ne se marchent plus
            # dessus — le nom sert aussi de clé de collision.
            "suffix": "gnome",
        },
        "cinnamon": {
            "label": "Cinnamon (Linux Mint)",
            # Le bureau de Linux Mint, depuis les dépôts de la distribution :
            # Ubuntu 24.04 livre Cinnamon 6.0.4, la 25.10 la 6.4.12. Le dépôt
            # de Mint lui-même n'est pas utilisé — il est en HTTP nu et ne
            # publie que i386/amd64, ce qui exclurait arm64 et s390x.
            "apt": "cinnamon-desktop-environment dbus-x11",
            "dnf_env": "cinnamon-desktop",
            # EPEL 9 livre Cinnamon sans groupe comps : une liste de paquets,
            # et le serveur X du groupe base-x, absent d'une image cloud.
            "dnf": {
                "almalinux": "@base-x cinnamon lightdm lightdm-gtk dbus-x11",
                "rocky": "@base-x cinnamon lightdm lightdm-gtk dbus-x11",
            },
            "pacman": "cinnamon lightdm lightdm-gtk-greeter",
            # Ni greeter, ni serveur X, ni pilote d'entrée, ni police ne
            # viennent avec cinnamon sur openSUSE : lightdm échoue sans les
            # deux premiers, la console reste sans clavier ni souris ni texte
            # sans les deux autres.
            "zypper": "cinnamon lightdm lightdm-gtk-greeter xorg-x11-server "
            "xf86-input-libinput dejavu-fonts",
            "service": "lightdm",
            "probe": "cinnamon",
            # Le paquet cinnamon d'openSUSE ne désigne aucun gestionnaire :
            # display-manager-legacy.service suit l'alternative, et échoue
            # sans elle.
            "dm_force": True,
            "suse_dm": "lightdm",
            "remote": "x11",
            "x_session": "cinnamon-session",
            "vnc_session": "cinnamon",
            # « mint » plutôt que « cinnamon » : c'est le nom retenu pour le
            # parc. Le paquet installé reste bien Cinnamon, depuis les dépôts
            # de la distribution et non ceux de Mint.
            "suffix": "mint",
        },
        # Plasma 6 seulement : Ubuntu 24.04, Debian 12 et EPEL 9 n'ont que la
        # 5.27, et la saveur n'y est pas offerte. Le gestionnaire est
        # plasma-login-manager là où l'environnement l'impose (Fedora, EPEL
        # 10, plasma-meta d'Arch), SDDM ailleurs ; sddm-qt6 sur openSUSE, où
        # le paquet « sddm » est la version Qt5, en conflit.
        "plasma": {
            "label": "KDE Plasma 6",
            "probe": "plasmashell",
            # Ubuntu et Debian gardent une session X11, que xrdp ouvre :
            # leur KRdp est trop ancien (Debian) ou sans mode exclusif. Elle
            # n'est installée que nommée.
            # sddm recommande « sddm-theme-debian-breeze | sddm-theme ».
            # Ubuntu n'a pas le premier, et apt satisfait alors le paquet
            # virtuel par le premier fournisseur venu, budgie-sddm-theme :
            # son /etc/sddm.conf.d impose le thème clair de Budgie à l'écran
            # de connexion de Plasma. Nommer sddm-theme-breeze satisfait la
            # recommandation, et l'alternative sddm-ubuntu-theme, le thème
            # par défaut du SDDM d'Ubuntu, désigne alors Breeze.
            "apt": {
                "*": "kde-plasma-desktop sddm",
                "ubuntu": "kde-plasma-desktop sddm sddm-theme-breeze "
                "plasma-session-x11 kwin-x11",
                "debian": "kde-plasma-desktop sddm kwin-x11",
            },
            "dnf": "@kde-desktop-environment krdp openssl",
            "dnf_exclude": "firewalld firewall-config",
            "pacman": "plasma-meta krdp openssl ttf-dejavu",
            "zypper": {
                "*": "patterns-kde-kde_plasma sddm-qt6 krdp6 openssl",
                "opensuse:16.0": "patterns-kde-kde_plasma sddm-qt6",
            },
            "service": {
                "*": "sddm",
                "fedora": "plasmalogin",
                "almalinux": "plasmalogin",
                "rocky": "plasmalogin",
                "arch": "plasmalogin",
            },
            "dm_force": True,
            "apt_dm": ("sddm", "/usr/bin/sddm"),
            "suse_dm": "sddm",
            # plasma-setup, l'assistant de Fedora, tourne avant le
            # gestionnaire d'affichage tant que ce fichier manque.
            "system_done": "/etc/plasma-setup-done",
            # KRdp (_qemu_krdp_setup_cmd) là où Plasma n'a plus que Wayland
            # et un KRdp 6.7 ou plus ; xrdp sur la session X11 d'Ubuntu et
            # Debian ; la console sur Leap 16.0, dont le KRdp 6.4 n'a pas
            # d'authentification PAM et dont xrdp n'a pas xorgxrdp.
            "remote": {
                "*": "krdp",
                "ubuntu": "x11",
                "debian": "x11",
                "opensuse:16.0": "console",
            },
            "x_session": "startplasma-x11",
            "suffix": "plasma",
        },
        "xfce": {
            "label": "Xfce",
            "probe": "xfce4-session",
            # Le xfdesktop 4.20 d'Ubuntu nomme par défaut
            # /usr/share/xfce4/backdrops/xubuntu-wallpaper.png, que seul
            # xubuntu-wallpapers livre : sans lui, le bureau est noir. Le
            # greeter y trouve aussi son fond (_qemu_greeter_background_cmd).
            "apt": {
                "*": "xfce4 xfce4-goodies lightdm lightdm-gtk-greeter dbus-x11",
                "ubuntu": "xfce4 xfce4-goodies lightdm lightdm-gtk-greeter "
                "dbus-x11 xubuntu-wallpapers",
            },
            # EPEL 9 n'a que le groupe xfce-desktop, qui nomme gdm par défaut.
            "dnf": {
                "*": "@xfce-desktop-environment",
                "almalinux": "@base-x @xfce-desktop lightdm lightdm-gtk "
                "xfce4-terminal dbus-x11",
                "rocky": "@base-x @xfce-desktop lightdm lightdm-gtk "
                "xfce4-terminal dbus-x11",
            },
            "dnf_exclude": {
                "*": "firewalld firewall-config",
                "almalinux": "gdm",
                "rocky": "gdm",
            },
            "pacman": "xfce4 xfce4-goodies lightdm lightdm-gtk-greeter ttf-dejavu",
            # Le motif ne fait que RECOMMANDER le gestionnaire : il est nommé.
            "zypper": "patterns-xfce-xfce lightdm lightdm-gtk-greeter xorg-x11-server",
            "service": "lightdm",
            "dm_force": True,
            "apt_dm": ("lightdm", "/usr/sbin/lightdm"),
            "suse_dm": "lightdm",
            "remote": "x11",
            "x_session": "startxfce4",
            "vnc_session": "xfce",
            "suffix": "xfce",
        },
        # COSMIC n'existe que sur Fedora, Tumbleweed et Arch. Sur Arch,
        # cosmic-session plutôt que le groupe « cosmic », qui ajoute
        # l'assistant de premier démarrage ; vulkan-swrast est nommé, sans
        # quoi --noconfirm prend le premier fournisseur de vulkan-driver,
        # celui de NVIDIA. Tumbleweed n'a ni motif ni méta-paquet.
        "cosmic": {
            "label": "COSMIC",
            "probe": "cosmic-session",
            "dnf": "@cosmic-desktop-environment",
            "dnf_exclude": "firewalld firewall-config",
            "pacman": "cosmic-session vulkan-swrast",
            "zypper": "cosmic-session cosmic-comp cosmic-greeter "
            "cosmic-panel cosmic-applets cosmic-app-library cosmic-bg "
            "cosmic-files cosmic-icons cosmic-idle cosmic-launcher "
            "cosmic-notifications cosmic-osd cosmic-randr cosmic-screenshot "
            "cosmic-settings cosmic-settings-daemon cosmic-term "
            "cosmic-workspaces xdg-desktop-portal-cosmic greetd "
            "greetd-branding-upstream",
            "service": "cosmic-greeter",
            "dm_force": True,
            "first_login_done": ".config/cosmic-initial-setup-done",
            "remote": "console",
            "suffix": "cosmic",
        },
        # greetd et tuigreet en gestionnaire, configurés par
        # _qemu_desktop_post_cmd. openSUSE exige un fournisseur de
        # greetd-branding, et en choisirait un seul parmi plusieurs qui
        # s'excluent : il est nommé. Arch n'a aucune police dans son image
        # cloud, et kitty ne démarre pas sans.
        "hyprland": {
            "label": "Hyprland",
            "probe": "Hyprland",
            "apt": "hyprland xdg-desktop-portal-hyprland hyprlock kitty "
            "greetd tuigreet wayvnc openssl",
            "pacman": "hyprland xdg-desktop-portal-hyprland hyprlock kitty "
            "greetd greetd-tuigreet wayvnc openssl ttf-dejavu",
            "zypper": "hyprland xdg-desktop-portal-hyprland hyprlock kitty "
            "greetd greetd-branding-upstream tuigreet wayvnc openssl",
            "service": "greetd",
            "dm_force": True,
            "apt_dm": ("greetd", ""),
            "remote": "wayvnc",
            "suffix": "hyprland",
        },
        # dmenu n'est sur apt qu'un paquet virtuel de suckless-tools. Le
        # groupe i3 de Fedora ne contient aucun terminal. Leap 16.0 n'a pas
        # i3status, seulement i3status-rust, qui exige sa propre
        # configuration : la barre y est laissée sans état. L'image minimale
        # d'openSUSE n'a aucune police : la barre s'y réduit à 3 pixels.
        "i3": {
            "label": "i3",
            "probe": "i3",
            "apt": "i3-wm i3status i3lock suckless-tools xterm lightdm "
            "lightdm-gtk-greeter dbus-x11",
            "dnf": {
                "*": "@i3-desktop-environment xterm",
                "almalinux": "@base-x i3 i3status i3lock dmenu xterm "
                "lightdm lightdm-gtk dbus-x11",
                "rocky": "@base-x i3 i3status i3lock dmenu xterm "
                "lightdm lightdm-gtk dbus-x11",
            },
            "dnf_exclude": {"*": "firewalld firewall-config"},
            "pacman": "i3-wm i3status i3lock dmenu xterm ttf-dejavu lightdm "
            "lightdm-gtk-greeter",
            "zypper": {
                "*": "i3 i3status i3lock dmenu xterm xorg-x11-server "
                "lightdm lightdm-gtk-greeter dejavu-fonts",
                "opensuse:16.0": "i3 i3lock dmenu xterm xorg-x11-server "
                "lightdm lightdm-gtk-greeter dejavu-fonts",
            },
            "service": "lightdm",
            "dm_force": True,
            "apt_dm": ("lightdm", "/usr/sbin/lightdm"),
            "suse_dm": "lightdm",
            "remote": "x11",
            "x_session": "i3",
            "vnc_session": "i3",
            "suffix": "i3",
        },
    }

    # Systèmes qui reçoivent chaque saveur : {saveur: {distribution:
    # (versions…)}}, aux clés de version de deploy_qemu.DISTROS. Ce qui n'y
    # figure pas n'en reçoit AUCUNE — Proxmox VE, une distribution inconnue,
    # une version ajoutée au catalogue sans y être inscrite ici. NixOS les
    # reçoit toutes, par un module déclaratif (_QEMU_NIXOS_DESKTOP).
    #
    # Ubuntu 25.10, en fin de vie, garde GNOME et Cinnamon sans en recevoir
    # d'autre. EL10 n'a pas de serveur X : ni Cinnamon, ni Xfce, ni i3 ;
    # EPEL 10 n'a pas Cinnamon. Plasma 6 manque à Ubuntu 24.04, Debian 12 et
    # EL9 ; COSMIC à tout ce qui n'est ni Fedora, ni Tumbleweed, ni Arch ;
    # Hyprland à Fedora, EL, Leap et Debian 12. Debian 13 ne le trouve que
    # dans trixie-backports et ne le reçoit pas.
    _QEMU_DESKTOP_RELEASES = {
        "gnome": {
            "ubuntu": ("24.04", "25.10", "26.04"),
            "debian": ("12", "13"),
            "fedora": ("44", "45"),
            "almalinux": ("9", "10"),
            "rocky": ("9", "10"),
            "opensuse": ("16.0", "tumbleweed"),
            "arch": ("latest",),
            "nixos": ("26.05",),
        },
        # Tumbleweed : cinnamon y est lié à libgirepository-1.0 et cjs à la
        # 2.0 ; les deux chargés dans le même processus, Cinnamon se bloque au
        # démarrage, à la console comme par xrdp.
        "cinnamon": {
            "ubuntu": ("24.04", "25.10", "26.04"),
            "debian": ("12", "13"),
            "fedora": ("44", "45"),
            "almalinux": ("9",),
            "rocky": ("9",),
            "opensuse": ("16.0",),
            "arch": ("latest",),
            "nixos": ("26.05",),
        },
        "plasma": {
            "ubuntu": ("26.04",),
            "debian": ("13",),
            "fedora": ("44", "45"),
            "almalinux": ("10",),
            "rocky": ("10",),
            "opensuse": ("16.0", "tumbleweed"),
            "arch": ("latest",),
            "nixos": ("26.05",),
        },
        "xfce": {
            "ubuntu": ("24.04", "26.04"),
            "debian": ("12", "13"),
            "fedora": ("44", "45"),
            "almalinux": ("9",),
            "rocky": ("9",),
            "opensuse": ("16.0", "tumbleweed"),
            "arch": ("latest",),
            "nixos": ("26.05",),
        },
        "cosmic": {
            "fedora": ("44", "45"),
            "opensuse": ("tumbleweed",),
            "arch": ("latest",),
            "nixos": ("26.05",),
        },
        "hyprland": {
            "ubuntu": ("26.04",),
            "opensuse": ("tumbleweed",),
            "arch": ("latest",),
            "nixos": ("26.05",),
        },
        "i3": {
            "ubuntu": ("24.04", "26.04"),
            "debian": ("12", "13"),
            "fedora": ("44", "45"),
            "almalinux": ("9",),
            "rocky": ("9",),
            "opensuse": ("16.0", "tumbleweed"),
            "arch": ("latest",),
            "nixos": ("26.05",),
        },
    }

    # Accès distants qui ont besoin du mot de passe en clair dans l'invité.
    _QEMU_REMOTE_NEEDS_LOGIN = ("grd",)

    # Hyprland lit sa configuration en Lua à partir de la 0.55, en hyprlang
    # avant. Les deux systèmes qui suivent la version courante l'ont en Lua,
    # comme NixOS 26.05, qui livre la 0.55.
    _QEMU_HYPRLAND_LUA = (
        ("arch", "latest"),
        ("opensuse", "tumbleweed"),
        ("nixos", "26.05"),
    )

    # Déclarations NixOS de chaque saveur, corps du module
    # /etc/nixos/erplibre-desktop.nix (_qemu_nixos_desktop_module).
    # « @EL_USER@ » devient le compte de la VM au moment où le module
    # s'écrit. Les ports du pare-feu viennent du genre d'accès distant.
    #
    # Ce que la commande ferait ailleurs à l'exécution est déclaré ici :
    # /etc/systemd et /etc/pam.d sont produits par la construction et en
    # lecture seule, un « systemctl enable » d'unité système n'y tient pas
    # au redémarrage.
    #   gnome     l'unité système de GNOME Remote Desktop n'a pas de
    #             WantedBy : elle est rattachée à graphical.target ;
    #   x11       xrdp ouvre la session de la saveur (defaultWindowManager) ;
    #   i3        /etc/i3/config, la configuration du paquet, que la
    #             commande copie dans le compte pour taire l'assistant ;
    #             posée par environment.etc et non par configFile, qui
    #             lancerait « i3 -c /etc/i3/config » à la console et y
    #             ignorerait la copie du compte ;
    #   plasma    session ouverte d'office ; KRdp n'a pas de module : son
    #             unité utilisateur est déclarée sous le nom de l'unité
    #             livrée, dont le portail tire l'identifiant
    #             org.kde.krdpserver ;
    #   hyprland  greetd ouvre la session d'office ; programs.wayvnc pose le
    #             service PAM « wayvnc » ; l'unité utilisateur de wayvnc est
    #             déclarée, Hyprland la démarre. hypridle, qu'active
    #             programs.hyprlock, n'a pas de configuration et reste
    #             coupé.
    _QEMU_NIXOS_DESKTOP = {
        "gnome": (
            "services.displayManager.gdm.enable = true;",
            "services.desktopManager.gnome.enable = true;",
            'systemd.services.gnome-remote-desktop.wantedBy = [ "graphical.target" ];',
        ),
        "cinnamon": (
            "services.xserver.enable = true;",
            "services.xserver.displayManager.lightdm.enable = true;",
            "services.xserver.desktopManager.cinnamon.enable = true;",
        ),
        "plasma": (
            "services.displayManager.sddm.enable = true;",
            "services.displayManager.sddm.wayland.enable = true;",
            "services.desktopManager.plasma6.enable = true;",
            'services.displayManager.defaultSession = "plasma";',
            "services.displayManager.autoLogin.enable = true;",
            'services.displayManager.autoLogin.user = "@EL_USER@";',
            'systemd.user.services."app-org.kde.krdpserver" = {',
            '  description = "KRdp server";',
            '  wantedBy = [ "plasma-workspace.target" ];',
            "  after = [",
            '    "plasma-core.target"',
            '    "plasma-xdg-desktop-portal-kde.service"',
            "  ];",
            '  serviceConfig.ExecStart = "${pkgs.kdePackages.krdp}/bin/krdpserver";',
            '  serviceConfig.Restart = "on-failure";',
            "};",
        ),
        "xfce": (
            "services.xserver.enable = true;",
            "services.xserver.displayManager.lightdm.enable = true;",
            "services.xserver.desktopManager.xfce.enable = true;",
        ),
        "cosmic": (
            "services.desktopManager.cosmic.enable = true;",
            "services.displayManager.cosmic-greeter.enable = true;",
        ),
        "hyprland": (
            "programs.hyprland.enable = true;",
            "programs.hyprlock.enable = true;",
            "services.hypridle.enable = lib.mkForce false;",
            "programs.wayvnc.enable = true;",
            "services.greetd.enable = true;",
            "services.greetd.settings.default_session.command ="
            ' "${pkgs.tuigreet}/bin/tuigreet --time --cmd start-hyprland";',
            "services.greetd.settings.initial_session = {",
            '  command = "start-hyprland";',
            '  user = "@EL_USER@";',
            "};",
            "systemd.user.services.wayvnc = {",
            '  description = "wayvnc VNC server for the Hyprland session";',
            '  after = [ "graphical-session.target" ];',
            '  serviceConfig.ExecStart = "${pkgs.wayvnc}/bin/wayvnc";',
            '  serviceConfig.Restart = "on-failure";',
            "  serviceConfig.RestartSec = 2;",
            "};",
            "fonts.enableDefaultPackages = true;",
        ),
        "i3": (
            "services.xserver.enable = true;",
            "services.xserver.displayManager.lightdm.enable = true;",
            "services.xserver.windowManager.i3.enable = true;",
            'environment.etc."i3/config".source = "${pkgs.i3}/etc/i3/config";',
            "services.xserver.windowManager.i3.extraPackages ="
            " [ pkgs.i3status pkgs.i3lock pkgs.dmenu ];",
            'services.displayManager.defaultSession = "none+i3";',
        ),
    }

    # Paquets du système qu'ajoute le module de bureau NixOS, en plus de
    # ceux de la saveur : openssl crée les clés de GNOME Remote Desktop, de
    # KRdp et de wayvnc, et n'est pas dans le système de base.
    _QEMU_NIXOS_PACKAGES = {"hyprland": ("kitty",), "i3": ("xterm",)}

    # Le module de bureau NixOS et son import dans configuration.nix.
    NIXOS_DESKTOP_MODULE = "/etc/nixos/erplibre-desktop.nix"

    # Ubuntu remplace trois applications par des paquets de TRANSITION dont le
    # postinst lance « snap install ». Or snapd est coupé juste avant, pour
    # empêcher ses rafraîchissements pendant l'installation : le postinst ne
    # joint alors pas le store et RÉESSAIE UNE MINUTE DURANT TRENTE MINUTES.
    # L'installation paraît figée et rien dans le log ne dit pourquoi.
    #
    # La famille est CLOSE et relevée dans l'index du dépôt, pas devinée : trois
    # paquets sources portent une version « …snap1… », firefox, chromium-browser
    # et thunderbird — avec toutes leurs déclinaisons (firefox-locale-*,
    # chromium-codecs-*). Les corriger un à un a coûté deux VM figées : firefox
    # sous GNOME, puis thunderbird sous Cinnamon.
    #
    # Les trois ne sont que RECOMMANDÉS, et avec des solutions de rechange :
    #   Recommends: firefox-esr | firefox | chromium | epiphany-browser | …
    #   Recommends: thunderbird | evolution | geary | mail-reader
    # On les écarte donc, et on nomme deux vrais .deb pour satisfaire les
    # recommandations. Les nommer rend le résultat déterministe : laissé à apt,
    # le premier repli était « chromium-browser », un paquet de transition lui
    # aussi.
    #
    # Un épinglage apt sur « Pin: version *snap1* » aurait été plus général —
    # essayé en glob et en regex, il ne bloque rien. Mesuré sur une VM 26.04 :
    # avec cette liste, GNOME (844 paquets) et Cinnamon (1167) n'en tirent
    # AUCUN, sans erreur apt.
    _QEMU_APT_NO_SNAP = (
        "epiphany-browser evolution firefox- chromium- chromium-browser- thunderbird-"
    )

    # Magasin d'applications d'une VM graphique. Ubuntu livre snapd dans son
    # image cloud (vérifié : 2.75.2 en 26.04) et gnome-core RECOMMANDE
    # « firefox », qui n'y est plus qu'un paquet de transition lançant
    # « snap install ». Trois réponses possibles, et il faut choisir :
    #
    #   deb      rien que des .deb. snapd coupé, paquets-snap écartés,
    #            epiphany-browser comme navigateur. Le plus léger, et rien à
    #            télécharger en plus pendant un déploiement déjà long.
    #   flatpak  l'outillage Flatpak en plus, SANS dépôt Flathub ni
    #            installation : la machine est prête, l'administrateur ajoute
    #            les dépôts qu'il veut.
    #   snap     le comportement d'Ubuntu, snapd laissé actif et Firefox en
    #            snap. Lent sous émulation, mais c'est le défaut de la distro.
    #
    # La question n'a de sens que pour une VM Ubuntu GRAPHIQUE : sur un
    # serveur, rien ne tire de snap.
    QEMU_APP_STORES = (
        ("deb", "deb only (epiphany-browser)"),
        ("flatpak", "Flatpak tooling, no Flathub"),
        ("snap", "snap (Ubuntu default, Firefox)"),
    )

    QEMU_SNAP_DISTROS = ("ubuntu",)

    # Fuseaux proposés au déploiement. Des NOMS IANA, pas des décalages :
    # cloud-init écrit /etc/timezone et refuse « UTC-5 », qui ne dit d'ailleurs
    # rien de l'heure d'été. Un nom porte ses propres règles de bascule.
    #
    # Liste courte et ordonnée par usage réel plutôt qu'exhaustive : la base
    # IANA en compte près de six cents, illisibles dans une liste déroulante.
    # Le Québec d'abord, le reste du Canada ensuite, puis les places qu'on
    # rencontre en pratique. La saisie libre reste offerte pour le reste.
    QEMU_TIMEZONES = (
        "America/Montreal",
        "America/Toronto",
        "America/Halifax",
        "America/Winnipeg",
        "America/Edmonton",
        "America/Vancouver",
        "America/St_Johns",
        "UTC",
        "America/New_York",
        "America/Chicago",
        "America/Denver",
        "America/Los_Angeles",
        "America/Sao_Paulo",
        "Europe/London",
        "Europe/Paris",
        "Europe/Brussels",
        "Europe/Zurich",
        "Europe/Madrid",
        "Europe/Berlin",
        "Africa/Casablanca",
        "Asia/Dubai",
        "Asia/Kolkata",
        "Asia/Shanghai",
        "Asia/Tokyo",
        "Australia/Sydney",
    )

    @classmethod
    def _qemu_timezone_choices(cls, current=""):
        """Liste à proposer : le fuseau de l'hôte en tête, sans doublon.

        Le mettre en premier plutôt que de le supposer présent : une machine
        hors de cette liste doit quand même voir le sien en un coup d'œil."""
        out = [current] if current else []
        out += [z for z in cls.QEMU_TIMEZONES if z != current]
        return out

    @classmethod
    def _qemu_desktop_suffixes(cls):
        """{clé de saveur: suffixe de nom}. La TUI le reçoit par son contexte
        plutôt que de le redéfinir : un seul endroit décrit les saveurs."""
        return {k: v["suffix"] for k, v in cls._QEMU_DESKTOP.items()}

    @classmethod
    def _qemu_split_desktop_suffix(cls, name):
        """(nom sans suffixe, saveur) d'un nom de VM, ou (nom, None).

        Inverse de deploy_form_lib.vm_name, qui ajoute « -<suffixe> » en
        DERNIER, après l'architecture : c'est ce qui permet de retrouver le
        système d'une VM graphique à partir de son nom."""
        for key, de in cls._QEMU_DESKTOP.items():
            tail = f"-{de['suffix']}"
            if name and name.endswith(tail) and len(name) > len(tail):
                return name[: -len(tail)], key
        return name, None

    @classmethod
    def _qemu_desktops_for(cls, distro, version):
        """[clé de saveur] installable sur (`distro`, `version`), dans
        l'ordre de _QEMU_DESKTOP.

        Fermé : un couple absent de _QEMU_DESKTOP_RELEASES, une distribution
        vide ou inconnue, ne reçoit rien. Offrir une saveur que la commande
        distante ne sait pas installer coûte une heure de déploiement qui
        échoue à la fin."""
        return [
            k
            for k in cls._QEMU_DESKTOP
            if version
            and version in cls._QEMU_DESKTOP_RELEASES.get(k, {}).get(distro, ())
        ]

    @classmethod
    def _qemu_desktops_by_release(cls):
        """{distribution: {version: [saveurs]}} pour chaque couple qui reçoit
        au moins une saveur : la table des formulaires, tirée de la même
        fonction que la CLI. Un couple absent n'en reçoit aucune
        (deploy_form_lib.desktops_for). Des clés imbriquées plutôt qu'un
        couple : le contexte passe en JSON."""
        table = {}
        for par_distro in cls._QEMU_DESKTOP_RELEASES.values():
            for d, versions in par_distro.items():
                for v in versions:
                    table.setdefault(d, {})[v] = cls._qemu_desktops_for(d, v)
        return table

    @staticmethod
    def _qemu_desktop_value(de, key, distro="", version=""):
        """Valeur d'un champ de saveur pour (`distro`, `version`).

        Une chaîne vaut partout. Un dict se lit à la clé la plus précise :
        « distro:version », puis « distro », puis « * ». None quand rien ne
        s'applique."""
        val = de.get(key)
        if not isinstance(val, dict):
            return val
        for k in (f"{distro}:{version}", distro, "*"):
            if k in val:
                return val[k]
        return None

    @classmethod
    def _qemu_remote_kind(cls, flavour, distro="", version=""):
        """Genre d'accès distant de `flavour` sur (`distro`, `version`) :
        grd, x11, krdp, wayvnc ou console. "" pour une saveur vide ou
        inconnue, que l'appelant traite comme l'absence de bureau."""
        de = cls._QEMU_DESKTOP.get(flavour or "")
        if de is None:
            return ""
        return cls._qemu_desktop_value(de, "remote", distro, version) or ""

    @classmethod
    def _qemu_remote_port(cls, remote, distro=""):
        """(port, client) du serveur que l'accès `remote` pose sur `distro`,
        ou None quand rien n'écoute : console, genre vide ou inconnu.

        x11 suit la famille de paquets (_QEMU_DESKTOP_REMOTE) : xrdp sur
        3389, TigerVNC sur 5901 sous pacman."""
        if remote in ("grd", "krdp"):
            return 3389, "RDP"
        if remote == "wayvnc":
            return 5900, "VNC"
        if remote == "x11":
            famille = cls._QEMU_DISTRO_FAMILY.get(distro, "")
            acces = cls._QEMU_DESKTOP_REMOTE.get(famille)
            if acces:
                return acces["port"], acces["client"]
        return None

    @classmethod
    def _qemu_apt_store_pkgs(cls, app_store, distro="", flavour="gnome"):
        """Paquets apt à ajouter au bureau `flavour` selon le magasin retenu.

        La liste anti-snap ne vaut que pour les distributions à snap : sur
        Debian, elle installerait epiphany-browser et evolution à côté du
        firefox-esr que gnome-core recommande déjà. Une distribution vide
        (inconnue) la garde, c'est le choix prudent.

        evolution ne remplace thunderbird que pour GNOME et Cinnamon, dont
        les paquets le recommandent ; Plasma écarte en plus le greffon snap
        de Discover. Le greffon Flatpak est celui du magasin de la saveur :
        GNOME Logiciels, Discover, ou aucun pour une saveur qui n'a pas de
        magasin graphique. Discover est nommé avec son greffon :
        kde-plasma-desktop ne l'installe pas, et un greffon sans magasin ne
        sert à rien."""
        if app_store == "snap":
            # On ne retire rien : Firefox arrivera en snap, comme sur une
            # Ubuntu ordinaire, et snapd est resté actif pour le servir.
            return ""
        pkgs = ""
        if not distro or distro in cls.QEMU_SNAP_DISTROS:
            pkgs = cls._QEMU_APT_NO_SNAP
            if flavour not in ("gnome", "cinnamon"):
                pkgs = pkgs.replace(" evolution", "")
            if flavour == "plasma":
                pkgs += " plasma-discover-backend-snap-"
        if app_store == "flatpak":
            # Aucun « remote-add » ici : le dépôt reste un choix explicite.
            pkgs += {
                "gnome": " flatpak gnome-software-plugin-flatpak",
                "cinnamon": " flatpak gnome-software-plugin-flatpak",
                "plasma": " flatpak plasma-discover plasma-discover-backend-flatpak",
            }.get(flavour, " flatpak")
        return pkgs.strip()

    # Test shell : xrdp est-il installé ? Debian et openSUSE le posent dans
    # /usr/sbin, hors du PATH d'un compte ordinaire, et NixOS ne le met dans
    # aucun PATH : l'unité, celle que le bloc active ou coupe, fait foi.
    _QEMU_XRDP_PRESENT = (
        "{ [ -x /usr/sbin/xrdp ] || command -v xrdp >/dev/null 2>&1 "
        "|| systemctl cat xrdp.service >/dev/null 2>&1; }"
    )

    # Booléen SELinux d'openSUSE qui permet à un service non confiné d'ouvrir
    # la session d'un utilisateur non confiné ; coupé par défaut.
    _QEMU_XRDP_SEBOOL = "unconfined_service_transition_to_unconfined_user"

    def _qemu_xrdp_tuning_cmd(self):
        """Bloc shell : réglages d'xrdp posés avant son redémarrage.

        - Glamor coupé : xorgxrdp 0.9 (Debian 12, Ubuntu 24.04) accélère
          par le nœud de rendu que nomme DRMDevice, dans
          /etc/X11/xrdp/xorg.conf ; sur le GPU virgl d'une VM, les pixels
          relus sont faux, et le client voit un bureau cisaillé, partiel ou
          noir (Cinnamon, qui dessine par GL, toujours noir). Une valeur
          vide fait échouer l'ouverture du nœud : rendu logiciel. Retirer la
          ligne ne suffit pas, xorgxrdp prend alors le nœud par défaut.
        - SELinux sur openSUSE : pam_selinux donne au processus de session
          le contexte de l'utilisateur, et xrdp-sesman, service non
          confiné, n'a le droit d'y passer qu'avec _QEMU_XRDP_SEBOOL. Sans
          lui, chaque exec de la session est refusé (xauth, Xvnc,
          xrdp-chansrv) et le client reçoit « VNC error ».
        - xrdp-selinux sur dnf : Fedora et EPEL en font le module SELinux
          d'xrdp, mais xrdp ne fait que le recommander, et dnf écarte cette
          dépendance faible quand le module exige une politique plus
          récente que celle de l'image ; sans lui, xrdp-sesman ne peut
          lancer aucun programme de session (« X server could not be
          started »). Le nommer met la politique à niveau avec lui."""
        conf = "/etc/X11/xrdp/xorg.conf"
        opt = '[[:space:]]*Option[[:space:]]*"DRMDevice"'
        bool_ko = t("SELinux boolean not set; xrdp cannot open a session")
        sel_ko = t("xrdp-selinux not installed; xrdp cannot start X")
        return (
            "if command -v dnf >/dev/null 2>&1 && rpm -q xrdp >/dev/null 2>&1 "
            "&& ! rpm -q xrdp-selinux >/dev/null 2>&1 "
            "&& [ -e /sys/fs/selinux/enforce ]; then "
            f'sudo dnf install -y xrdp-selinux || echo "   ⚠ {sel_ko}"; fi; '
            f"if [ -f {conf} ] "
            f"&& grep -q 'Driver[[:space:]]*\"xrdpdev\"' {conf} "
            f"&& ! grep -q '^{opt}[[:space:]]*\"\"' {conf}; then "
            f"if grep -q '^{opt}' {conf}; then "
            f"sudo sed -i 's|^\\([[:space:]]*\\)Option[[:space:]]*"
            f'"DRMDevice".*|\\1Option "DRMDevice" ""|\' {conf}; '
            'else sudo sed -i \'/^[[:space:]]*Driver[[:space:]]*"xrdpdev"/a'
            f'\\    Option "DRMDevice" ""\' {conf}; fi; fi; '
            "if command -v zypper >/dev/null 2>&1 "
            f"&& [ -e /sys/fs/selinux/booleans/{self._QEMU_XRDP_SEBOOL} ]; "
            "then sudo semanage boolean -m --on "
            f"{self._QEMU_XRDP_SEBOOL} >/dev/null 2>&1 "
            f'|| echo "   ⚠ {bool_ko}"; fi; '
        )

    # Accès distant des saveurs « x11 », par famille. Les saveurs « grd »
    # n'y passent qu'en repli, quand grdctl n'a pas de mode système.
    _QEMU_DESKTOP_REMOTE = {
        "apt": {"packages": "xrdp", "port": 3389, "client": "RDP"},
        # Le paquet xrdp de Fedora et d'EPEL ne tire pas xorgxrdp, son
        # serveur X : sans lui, chaque session échoue à « waiting for the X
        # server ». apt l'installe en dépendance.
        "dnf": {"packages": "xrdp xorgxrdp", "port": 3389, "client": "RDP"},
        "pacman": {
            "packages": "tigervnc openssl",
            "port": 5901,
            "client": "VNC",
        },
        "zypper": {"packages": "xrdp", "port": 3389, "client": "RDP"},
        # Déclaré par le module de bureau NixOS, rien à installer.
        "nix": {"packages": "", "port": 3389, "client": "RDP"},
    }

    # Place que prend un bureau complet, annoncée dans le plan : sur une image
    # cloud de 40 G, l'oublier remplit le disque en pleine installation.
    QEMU_DESKTOP_EXTRA_DISK_GB = 6

    # Mémoire minimale d'une VM qui reçoit un bureau. Une session GNOME, son
    # écran de connexion et le rendu logiciel d'une carte virtio sans
    # accélération ne tiennent pas dans les 1 à 2 Gio du minimum catalogue de
    # Debian, Arch et Fedora : la session s'arrête faute de mémoire avant
    # d'afficher quoi que ce soit.
    QEMU_DESKTOP_MIN_RAM_MB = 4096

    @staticmethod
    def _qemu_ca_exports():
        """Donne l'autorité du cache à TOUT ce que la commande distante lance.

        Les quatre familles impératives posent l'autorité dans le magasin du
        système, et curl, git et le reste la trouvent seuls. NixOS n'a pas
        d'ancre par fichier : l'autorité y est un faisceau sous un chemin
        inscriptible, que rien ne consulte sans qu'on le dise — nix mis à
        part, qui a son fragment de service.

        PAS par /etc/environment : mesuré sur une VM, le pam_env de sshd porte
        « readenv=0 » et son fichier de configuration est un lien vers le
        store. Aucun chemin PAM n'est inscriptible avant la première
        reconstruction, et c'est précisément avant elle que le clone a lieu.
        La commande porte donc ses variables elle-même.

        GARDÉ par l'existence du fichier : ailleurs il n'y en a pas, et
        pointer SSL_CERT_FILE sur un fichier absent couperait TLS partout. Un
        « if » et non un « && » : sous « set -e », une garde fausse en fin de
        liste ET-OU est un cas limite qui dépend du shell.
        """
        faisceau = "/var/lib/erplibre/ca-bundle.crt"
        variables = (
            "NIX_SSL_CERT_FILE",
            "SSL_CERT_FILE",
            "CURL_CA_BUNDLE",
            "GIT_SSL_CAINFO",
            "REQUESTS_CA_BUNDLE",
            "NODE_EXTRA_CA_CERTS",
            "PIP_CERT",
        )
        export = " ".join(f"{v}={faisceau}" for v in variables)
        return f"if [ -r {faisceau} ]; then export {export}; fi; "

    @staticmethod
    def _qemu_cloud_init_wait():
        """Attend la fin de cloud-init, qui tient le verrou apt/dnf/pacman
        pendant sa phase « paquets ».

        L'attente dure jusqu'à 15 min et n'écrivait RIEN : sur une architecture
        émulée, le log restait muet un quart d'heure juste après avoir annoncé
        le début de l'installation, ce qui se lit comme un blocage. Deux lignes
        l'encadrent, et le « status » final dit si elle a abouti ou expiré.

        « cloud-init status --wait » NE SUFFIT PAS. La pose de l'agent invité
        est lancée en service DÉTACHÉ — « systemd-run --no-block » — pour que
        cloud-init rende la main en quelques secondes ; ce service, lui, fait
        un « apt-get update » puis une installation, et garde donc le verrou
        des paquets bien après que cloud-init s'est dit terminé. L'étape
        suivante trouvait le verrou pris, échouait jusqu'à sa borne, puis
        installait sur un index jamais rafraîchi : « Impossible de trouver le
        paquet », un message qui n'accuse personne."""
        from script.qemu.deploy_qemu import (
            attente_cloud_final,
            cache_env_reload,
        )

        return (
            "if command -v cloud-init >/dev/null 2>&1; then "
            'echo "== '
            + t("Waiting for cloud-init to finish (up to 15 min)")
            + ' =="; '
            "sudo timeout 900 cloud-init status --wait >/dev/null 2>&1 "
            "|| true; "
            + f'echo "   {t("cloud-init:")} $(cloud-init status 2>/dev/null '
            '| head -1)"; '
            "fi; "
            # Le service détaché de l'agent invité, s'il court encore. Le nom
            # est celui que le déploiement lui donne ; « --collect » l'efface
            # une fois fini, donc « is-active » redevient faux tout seul.
            "if systemctl is-active --quiet erplibre-qga 2>/dev/null; then "
            f'echo "   {t("waiting for the guest agent install (apt lock)")}"; '
            "n=0; while systemctl is-active --quiet erplibre-qga 2>/dev/null; "
            "do n=$((n+1)); [ $n -ge 150 ] && break; sleep 2; done; "
            "fi; "
            # « status --wait » rend la main dès que cloud-init se déclare en
            # ERREUR, alors que son étape finale écrit encore l'autorité, les
            # variables et le sudoers : attendre l'unité, faute de quoi elles
            # arrivent après cette session, qui vivra sans elles.
            + attente_cloud_final()
            + "; "
            # Les variables du cache sont écrites par cloud-init PENDANT
            # l'attente : cette session, ouverte avant, ne les a pas reçues.
            + cache_env_reload()
            + "; "
            # ICI, et nulle part avant. Le faisceau que ces exports désignent
            # est écrit par cloud-init lui aussi : mesuré sur une VM, la
            # session ssh est acceptée une seconde avant qu'il existe, donc
            # une garde évaluée en tête de commande est fausse et n'exporte
            # rien. Tout ce qui suit perd alors l'autorité — le clone du dépôt
            # échoue sur « self-signed certificate », quand nix, qui lit son
            # fragment au moment de s'en servir, télécharge très bien.
            + QemuInstallMixin._qemu_ca_exports()
        )

    @staticmethod
    def _qemu_vm_ready_report():
        """Relevé de mise en route, pour une VM où l'on n'installe RIEN.

        Sans lui, la commande distante valait « true » : le suivi affichait un
        ✅ instantané sur un journal vide, ce qui n'apprend rien de la machine
        qu'on vient de créer. Ici, il y a une fin claire (le marqueur de sortie
        que pose le lanceur) et de quoi juger qu'elle est prête : système,
        noyau, adresse, disque, mémoire, et le verdict de cloud-init.
        """
        return (
            f'echo "===> {t("VM start-up")}"; '
            ". /etc/os-release 2>/dev/null || true; "
            f'echo "   {t("system:")} ${{PRETTY_NAME:-?}}"; '
            f'echo "   {t("kernel:")} $(uname -r) ($(uname -m))"; '
            f'echo "   {t("address:")} '
            f'$({QEMU_GUEST_IP_SH})"; '
            f'echo "   {t("disk:")} '
            '$(df -h / | awk \'NR==2 {print $3"/"$2" ("$5")"}\')"; '
            f'echo "   {t("memory:")} '
            '$(free -h 2>/dev/null | awk \'NR==2 {print $3"/"$2}\')"; '
            f'echo "   {t("uptime:")} $(uptime -p 2>/dev/null || true)"; '
            f'echo "<=== {t("VM start-up")}"; '
        )

    @staticmethod
    def _qemu_no_auto_upgrade(prod, app_store="deb"):
        """Coupe les mises à jour automatiques sur une VM de DÉVELOPPEMENT.

        unattended-upgrades, déclenché en pleine migration Odoo, redémarre le
        cluster PostgreSQL (« received fast shutdown request ») : OpenUpgrade
        perd sa connexion et la base intermédiaire reste à moitié migrée. Effet
        secondaire bienvenu : les timers apt-daily ne tiennent plus le verrou
        apt pendant l'installation. En PROD on ne touche à rien : les
        correctifs de sécurité automatiques doivent rester actifs."""
        if prod:
            return ""
        return (
            "if command -v apt-get >/dev/null 2>&1; then "
            # Les SERVICES autant que les minuteurs. « disable --now » sur un
            # minuteur l'empêche de repartir mais n'interrompt pas l'apt-get
            # qu'il a DÉJÀ lancé : celui-ci garde /var/lib/apt/lists/lock
            # jusqu'au bout de sa mise à jour, et l'installation qui suit
            # répète « Impossible d'obtenir le verrou » pendant des minutes.
            "sudo systemctl stop apt-daily.service apt-daily-upgrade.service "
            ">/dev/null 2>&1 || true; "
            "sudo systemctl disable --now unattended-upgrades.service "
            "apt-daily.timer apt-daily-upgrade.timer "
            ">/dev/null 2>&1 || true; "
            'printf \'APT::Periodic::Update-Package-Lists "0";\\n'
            'APT::Periodic::Unattended-Upgrade "0";\\n\' '
            "| sudo tee /etc/apt/apt.conf.d/99-erplibre-no-auto-upgrade "
            ">/dev/null; "
            "fi; "
            "if command -v dnf >/dev/null 2>&1; then "
            "sudo systemctl disable --now dnf-automatic.timer "
            "dnf-automatic-install.timer >/dev/null 2>&1 || true; "
            "fi; "
            # snapd : 57 s sur le CHEMIN CRITIQUE du démarrage, mesurés par
            # « systemd-analyze critical-chain » sur une VM s390x —
            # multi-user.target attend snapd.seeded. C'est du temps payé pour
            # rien quand aucun snap n'est voulu. On désactive plutôt que
            # désinstaller, pour rester réversible d'un « systemctl enable ».
            #
            # Sauf si le magasin RETENU est snap : le couper puis laisser un
            # postinst appeler « snap install » est exactement ce qui figeait
            # une VM graphique trente minutes durant.
            + (
                ""
                if app_store == "snap"
                else "sudo systemctl disable --now snapd.seeded.service "
                "snapd.service snapd.socket snapd.apparmor.service "
                ">/dev/null 2>&1 || true; "
            )
        )

    # Miroirs openSUSE préférés, du plus proche au dernier recours. Le
    # redirecteur officiel n'est PAS géographique pour cette distribution :
    # download.opensuse.org sert depuis l'Europe, là où un miroir
    # nord-américain répond en une fraction du temps sur les mêmes
    # métadonnées. Les trois familles dnf, elles, choisissent déjà un miroir
    # proche toutes seules ; rien à faire de ce côté.
    #
    # Chaque miroir est SONDÉ sur le chemin de l'architecture ET du produit
    # courants, puis le premier qui répond gagne. C'est nécessaire : aucun ne
    # réplique tout — l'un sert Leap mais pas Tumbleweed, l'autre les ports
    # zsystems mais pas x86_64. D'où plusieurs entrées plutôt qu'une : avec un
    # seul miroir, sa panne renvoie tout le monde sur le redirecteur, servi
    # d'Europe. Aucun sondage concluant : on garde les dépôts de l'image,
    # donc le comportement d'avant.
    _QEMU_ZYPPER_MIRRORS = (
        "https://mirror.csclub.uwaterloo.ca/opensuse",
        "https://mirrors.rit.edu/opensuse",
        "https://mirror.us.leaseweb.net/opensuse",
    )

    # Miroirs Arch canadiens, du plus rapide au suivant. Le miroir
    # « géographique » officiel, geo.mirror.pkgbuild.com, n'est pas le plus
    # rapide depuis l'Amérique du Nord : d'où une liste explicite plutôt que
    # lui. Arch n'est proposé qu'en amd64 dans le catalogue,
    # et ces deux-là ne servent que x86_64 (Arch Linux ARM a ses propres
    # miroirs) : la garde d'architecture le dit quand même.
    _QEMU_PACMAN_MIRRORS = (
        "https://mirror.quantum5.ca/archlinux/$repo/os/$arch",
        "https://mirror.xenyth.net/archlinux/$repo/os/$arch",
    )

    def _qemu_pacman_mirror_cmd(self):
        """Place les miroirs canadiens EN TÊTE de la mirrorlist.

        reflector écrase le fichier avec « --save » : il faut donc écrire
        après lui, pas avant. Ses miroirs restent dessous, comme repli."""
        # « \\n » et non un vrai saut de ligne : la commande distante est UNE
        # chaîne, passée à bash -c après shlex.quote. Un retour littéral y
        # survivrait, mais rendrait la chaîne illisible et fragile à relire.
        # « $repo » et « $arch » restent littéraux : c'est pacman qui les
        # substitue, d'où les guillemets SIMPLES autour du format.
        lines = "".join(f"Server = {m}\\n" for m in self._QEMU_PACMAN_MIRRORS)
        first = self._QEMU_PACMAN_MIRRORS[0].split("/")[2]
        return (
            '[ "$(uname -m)" = x86_64 ] && { '
            # Idempotent : la préparation Arch passe deux fois quand une VM
            # est graphique (bureau puis ERPLibre), et empiler les mêmes
            # miroirs à chaque passage allongerait la liste sans rien gagner.
            f'grep -q "{first}" /etc/pacman.d/mirrorlist 2>/dev/null || {{ '
            f"printf '{lines}' | sudo tee /etc/pacman.d/mirrorlist.el "
            "> /dev/null; "
            "sudo sh -c 'cat /etc/pacman.d/mirrorlist "
            ">> /etc/pacman.d/mirrorlist.el "
            "&& mv /etc/pacman.d/mirrorlist.el /etc/pacman.d/mirrorlist'; "
            "}; }; "
        )

    def _qemu_pacman_prepare_cmd(self):
        """Préparation Arch : verrou, trousseau, mise à niveau COMPLÈTE,
        miroirs proches.

        Tout cela précède la moindre installation. Une image cloud Arch est
        un instantané dont la base de paquets pointe des versions déjà
        retirées des miroirs : « pacman -S » s'y arrête sur « failed
        retrieving file … 404 ». Arch ne supporte pas la mise à jour
        partielle.

        Le bureau l'appelle, puis l'installation ERPLibre : le second passage
        ne trouve plus rien à faire. Un échec définitif sort en 1 avec un
        message nommé, sur les deux chemins, au lieu de laisser la suite
        installer sur un système à moitié mis à niveau."""
        # « {sync} » vaut « -Sy » au premier essai, « -Syy » à la reprise.
        up = (
            "if ! {{ sudo pacman {sync} --needed --noconfirm "
            "archlinux-keyring && sudo pacman -Su --needed --noconfirm "
            "reflector; }}; then "
        )
        retry = t("pacman full upgrade failed, retrying after a forced refresh")
        stop = t("pacman full upgrade failed: system not upgraded, install stopped")
        fail = f'echo "   ❌ {stop}"; exit 1; '
        return (
            "if command -v pacman >/dev/null 2>&1; then "
            # Verrou périmé (cloud-init interrompu) : le retirer SEULEMENT si
            # aucun pacman ne tourne, sinon on attend qu'il se libère.
            "pgrep -x pacman >/dev/null 2>&1 "
            "|| sudo rm -f /var/lib/pacman/db.lck; "
            # Le trousseau d'abord, puis la mise à niveau COMPLÈTE, reflector
            # compris dans la même transaction : installé seul après un
            # « -Sy », il tirerait python contre un système resté ancien,
            # exactement la mise à jour partielle à éviter. Un trousseau
            # périmé fait refuser les signatures des paquets récents, d'où
            # son passage en tête.
            #
            # Un échec est REPRIS une fois après « -Syy », qui force la
            # relecture des index : un miroir en cours de synchronisation sert
            # un index qui pointe des fichiers absents. Un second échec
            # ARRÊTE l'installation : la suite, bureau ou ERPLibre, poserait
            # des paquets neufs sur un système ancien.
            + up.format(sync="-Sy")
            + f'echo "   ⚠ {retry}"; '
            + up.format(sync="-Syy")
            + fail
            + "fi; fi; "
            # reflector d'abord, nos miroirs ensuite : « --save » écrase le
            # fichier, écrire avant lui ne servirait à rien.
            "sudo reflector --latest 20 --protocol https --sort rate "
            "--save /etc/pacman.d/mirrorlist || true; "
            + self._qemu_pacman_mirror_cmd()
            # Peu coûteux après la mise à niveau : relit les index des
            # nouveaux miroirs, qui servent les mêmes versions. Sans
            # « || true » : un échec ici laisserait des index que le système
            # ne suit pas.
            + "sudo pacman -Syu --noconfirm || { "
            + fail
            + "}; "
            "fi; "
        )

    @staticmethod
    def _qemu_yay_install_cmd():
        """Pose yay, l'assistant AUR, sur un invité Arch.

        « yay-bin » et non « yay » : le paquet source compile son propre Go,
        ce qui coûte plusieurs minutes et le compilateur avec ; le binaire
        précompilé donne le même outil.

        makepkg REFUSE de tourner en root et sort en erreur ; le clonage et la
        construction restent donc sous l'utilisateur de la VM, qui appelle
        sudo pour la seule installation finale. Le NOPASSWD posé par
        cloud-init rend ce sudo silencieux.

        yay est un bonus, pas une condition : le bloc se termine par « true »
        pour qu'un AUR injoignable ne fasse pas échouer, sous « set -e », une
        installation par ailleurs complète.
        """
        return (
            "command -v yay >/dev/null 2>&1 || { "
            "sudo pacman -S --needed --noconfirm base-devel git && "
            "yd=$(mktemp -d) && "
            "git clone --depth 1 https://aur.archlinux.org/yay-bin.git "
            '"$yd" && ( cd "$yd" && makepkg -si --noconfirm ); '
            # « rm -rf » sur une variable vide rend 0 en silence sous -f : le
            # nettoyage n'a donc pas besoin de savoir si le clonage a eu lieu.
            'rm -rf "$yd"; '
            # « || true » ferme le groupe ENTIER, et il porte. Le groupe est
            # le DERNIER membre de la liste « || », donc set -e s'y applique
            # et le premier sudo en échec emporterait toute l'installation.
            # Un membre de plus l'y suspend, et rend le bloc inoffensif.
            "} || true; "
            "command -v yay >/dev/null 2>&1 "
            '&& echo "   yay installé" || echo "   ⚠ yay non installé"; '
        )

    def _qemu_zypper_mirror_cmd(self):
        """Réécrit l'hôte des dépôts zypper vers un miroir plus proche."""
        mirrors = " ".join(self._QEMU_ZYPPER_MIRRORS)
        # Leap et Tumbleweed n'ont pas le même arbre de dépôts : la rolling
        # isole les architectures secondaires sous /ports/, Leap 16 unifie tout
        # et garde s390x dans l'arbre principal (les /ports/ y rendent 404).
        return (
            ". /etc/os-release; "
            'case "$ID" in *tumbleweed*) zp=tumbleweed; '
            '[ "$(uname -m)" = s390x ] && zp=ports/zsystems/tumbleweed;; '
            '*) zp="distribution/leap/$VERSION_ID";; esac; '
            f"for zm in {mirrors}; do "
            "if curl -fsS --max-time 20 -o /dev/null "
            '"$zm/$zp/repo/oss/repodata/repomd.xml"; then '
            "sudo sed -i "
            '"s|https\\?://download\\.opensuse\\.org|$zm|g" '
            "/etc/zypp/repos.d/*.repo 2>/dev/null || true; "
            f'echo "   {t("openSUSE mirror:")} $zm"; break; fi; done; '
        )

    @staticmethod
    def _qemu_tunnel_hint(port, kind):
        """Deux lignes imprimees DANS la VM : le tunnel a monter depuis le
        poste de travail, avec l'adresse deja remplie.

        Un port annonce sans chemin pour y arriver n'aide personne : le reseau
        libvirt n'est pas route depuis l'exterieur de son hote."""
        local = port + 1
        return (
            f"ip=$({QEMU_GUEST_IP_SH}); "
            f'echo "     {t("From your workstation:")} '
            f'ssh -L {local}:$ip:{port} <user>@<hote-libvirt>"; '
            f'echo "     {t("then point your client at")} '
            f'localhost:{local}  ({kind})"; '
        )

    # Dossier de l'utilisateur système de GNOME Remote Desktop où vivent sa
    # clé et son certificat TLS, sous son propre $HOME : c'est là que la
    # documentation amont (docs/configuration.md) les fait générer, et le
    # démon, qui tourne sous cet utilisateur, doit pouvoir les lire.
    _QEMU_GRD_USER = "gnome-remote-desktop"

    def _qemu_grd_remote_cmd(self, keep_login=False, nix=False):
        """Bloc shell : GNOME Remote Desktop en mode SYSTÈME, RDP sur 3389.

        Le mode système (« remote login ») ouvre l'écran de connexion de GDM
        à distance, sans session déjà ouverte ni X11 : c'est le seul chemin
        RDP vers un GNOME 49 ou plus récent, qui n'a plus de session X11.

        Rend `EL_REM` à « grd » quand l'état RELU le confirme, à « off »
        sinon, après un avertissement. Le tout est la condition d'un « if » :
        sous « set -e », un échec ne fait jamais tomber le bureau, dont la
        console reste l'accès premier.

        « grdctl --system » rend 0 quoi qu'il arrive : il relance la commande
        sous l'utilisateur du démon (pkexec) et ne lit pas le statut de cet
        enfant. Une clé introuvable, des identifiants refusés, tout passe. Ses
        codes de retour ne servent donc de garde à rien, et c'est la relecture
        par « status --show-credentials » qui décide : identifiants, clé et
        état activé, puis l'unité active.

        Le mot de passe RDP est celui du compte de la VM, lu dans
        VM_LOGIN_FILE (root 0600), que l'hôte dépose par l'entrée standard
        de ssh avant cette commande. La commande ne porte donc aucun secret,
        et sudo ne journalise que le texte littéral du script root qui lit
        le fichier.

        Le compte en argument, le mot de passe sur l'ENTRÉE STANDARD de
        grdctl, redirigée depuis le fichier. « grdctl --system » se relance
        par pkexec avec ses propres arguments, et pkexec journalise cette
        ligne de commande dans l'invité : un mot de passe en argument y
        resterait. grdctl 47 et suivants lisent la valeur absente sur leur
        entrée standard, une ligne par valeur manquante ; une seule manque
        ici, celle que deux lectures successives perdraient ne se pose pas.
        grdctl 46 n'a que la forme en arguments, que son aide trahit
        (« set-credentials <username> <password> ») : il la reçoit, et le
        clair passe alors par le journal de pkexec dans l'invité.

        La relecture compare le mot de passe que rend « status
        --show-credentials » au contenu du fichier, dans un shell root qui
        les lit tous deux : une valeur perdue en route ne s'annonce pas.
        Fichier absent (relance d'un suivi rouvert, VM recréée sans le clair
        en mémoire) : un avertissement, et les identifiants déjà posés ne
        changent pas ; sans eux, la relecture échoue et EL_REM passe à
        « off ».

        `keep_login` : faux, le fichier est retiré une fois la relecture
        réussie ; un échec le laisse pour qu'une relance le relise. Vrai, il
        reste, et l'annonce dit comment le lire.

        `nix` : l'unité est rattachée à graphical.target par le module NixOS,
        et « enable » échouerait sur /etc/systemd en lecture seule ; elle
        est seulement (re)démarrée.

        Rejouable : la clé et le certificat existants sont gardés, et
        grdctl réécrit ses réglages à l'identique."""
        u = self._QEMU_GRD_USER
        pw_file = shlex.quote(VM_LOGIN_FILE)
        own = f"sudo install -d -o {u} -g {u} -m 700"
        grd = "sudo grdctl --system"
        echec = t(
            "GNOME Remote Desktop not configured; the VM console remains available"
        )
        absent = t("VM password file absent: RDP credentials left unchanged")
        # « $1 » plutôt que « $(id -un) » dans le script : celui-ci tourne
        # sous root, et c'est le compte de la VM qui doit être nommé.
        credentials = (
            "if grdctl --help 2>/dev/null "
            "| grep -qF '[<username> [<password>]]'; then "
            "sudo sh -c 'grdctl --system rdp set-credentials "
            f'"$1" < {pw_file}\' sh "$(id -un)"; '
            "else sudo sh -c 'grdctl --system rdp set-credentials "
            f'"$1" "$(cat {pw_file})"\' sh "$(id -un)"; fi'
        )
        # Le mot de passe relu contre le fichier. « printf » est interne au
        # shell ; le shell root lit l'un sur son entrée, l'autre par « cat ».
        # En mode système, « status » n'a que la section RDP, donc une seule
        # ligne « Password: ».
        relu = (
            'printf "%s\\n" "$EL_GRD_S" '
            "| sed -n 's/^[[:space:]]*Password: //p' "
            f'| sudo sh -c \'[ "$(cat)" = "$(cat {pw_file})" ]\''
        )
        retire = "" if keep_login else f"sudo rm -f {pw_file} || true; "
        return (
            f"if sudo test -s {pw_file}; then EL_PW_F=1; "
            f"else EL_PW_F=0; echo {shlex.quote('   ⚠ ' + absent)}; fi; "
            f"EL_GRD_H=$(getent passwd {u} | cut -d: -f6); "
            'EL_GRD_D="$EL_GRD_H/.local/share/gnome-remote-desktop"; '
            # xrdp, posé par un passage précédent, tient 3389 : les deux
            # serveurs ne peuvent pas écouter sur le même port, et xrdp n'a
            # aucune session GNOME à ouvrir. Une unité absente n'est pas une
            # erreur, d'où la boucle plutôt qu'un seul « disable » à deux
            # unités, qui s'arrêterait sur la première inconnue.
            f"if {self._QEMU_XRDP_PRESENT}; then "
            "for u in xrdp xrdp-sesman; do "
            'sudo systemctl disable --now "$u" >/dev/null 2>&1 || true; '
            "done; fi; "
            'if [ -n "$EL_GRD_H" ] && [ "$EL_GRD_H" != / ] '
            # Chaque niveau nommé : « install -d » ne donne propriétaire et
            # mode qu'au dernier composant, les parents créés en route
            # resteraient à root et fermeraient le chemin au démon.
            f'&& {{ [ -d "$EL_GRD_H" ] || {own} "$EL_GRD_H"; }} '
            f'&& {own} "$EL_GRD_H/.local" "$EL_GRD_H/.local/share" '
            '"$EL_GRD_D" '
            # Générés SOUS l'utilisateur du démon, qui doit les lire. 3072
            # bits : le niveau de 128 bits que vise TLS, pour une génération
            # bien plus courte que 4096 sur une architecture émulée. Dix ans,
            # pour qu'une VM de développement ne voie jamais son accès
            # expirer. « sudo test » : le dossier est en 700, l'utilisateur
            # de la VM n'y voit rien.
            '&& { { sudo test -s "$EL_GRD_D/tls.key" '
            '&& sudo test -s "$EL_GRD_D/tls.crt"; } '
            f"|| sudo -u {u} openssl req -new -x509 -newkey rsa:3072 "
            '-nodes -days 3650 -subj "/CN=$(uname -n)" '
            '-keyout "$EL_GRD_D/tls.key" -out "$EL_GRD_D/tls.crt" '
            ">/dev/null 2>&1; } "
            # Sans garde entre eux : leur code de retour ne dit rien.
            f'&& {{ {grd} rdp set-tls-key "$EL_GRD_D/tls.key"; '
            f'{grd} rdp set-tls-cert "$EL_GRD_D/tls.crt"; '
            f'{{ [ "$EL_PW_F" = 0 ] || {credentials}; }}; '
            f"{grd} rdp enable; }} >/dev/null 2>&1 "
            # Un démon déjà lancé, par le paquet ou un passage précédent, ne
            # relit pas ses réglages : le redémarrer les applique.
            + (
                ""
                if nix
                else "&& sudo systemctl enable --now gnome-remote-desktop.service "
            )
            + "&& sudo systemctl restart gnome-remote-desktop.service "
            # La relecture : une ligne par réglage, préfixée d'une
            # tabulation. Sans identifiants, le serveur écoute mais refuse
            # toute connexion ; sans clé, il refuse la poignée TLS.
            f"&& EL_GRD_S=$({grd} status --show-credentials 2>/dev/null) "
            '&& printf "%s\\n" "$EL_GRD_S" | grep -q "Username: $(id -un)$" '
            '&& printf "%s\\n" "$EL_GRD_S" '
            '| grep -qF "TLS key: $EL_GRD_D/tls.key" '
            '&& printf "%s\\n" "$EL_GRD_S" | grep -q "Status: enabled" '
            f'&& {{ [ "$EL_PW_F" = 0 ] || {relu}; }} '
            "&& systemctl is-active --quiet gnome-remote-desktop.service; "
            f"then EL_REM=grd; {retire}"
            f'else EL_REM=off; echo "   ⚠ {echec}"; fi; '
        )

    def _qemu_xrdp_fallback_cmd(self):
        """Bloc shell : pose xrdp, pour un GNOME dont grdctl n'a pas de mode
        système (GNOME 45 et plus anciens), qui garde une session X11.

        Gardé : un xrdp absent des dépôts coûte l'accès distant, pas le
        bureau. pacman n'a pas de branche, xrdp n'y étant que dans l'AUR."""
        rem = self._QEMU_DESKTOP_REMOTE
        rate = t("xrdp not installed; the VM console remains available")
        poses = (
            (
                "apt-get",
                "sudo DEBIAN_FRONTEND=noninteractive "
                "apt-get -o DPkg::Lock::Timeout=600 install -y",
                "apt",
            ),
            # xrdp n'est sur EL que dans EPEL, déjà activé en tête de la
            # branche dnf (_qemu_epel_cmd).
            ("dnf", "sudo dnf install -y", "dnf"),
            (
                "zypper",
                "sudo zypper --non-interactive install --auto-agree-with-licenses",
                "zypper",
            ),
        )
        # « el » entre deux branches : « if …; elif …; elif …; fi ».
        branches = "el".join(
            f"if command -v {cmd} >/dev/null 2>&1; then "
            f"{pose} {rem[fam]['packages']} "
            f'|| echo "   ⚠ {rate}"; '
            for cmd, pose, fam in poses
        )
        return (
            f'echo "   {t("grdctl has no system mode: xrdp instead")}"; '
            + branches
            + "fi; "
        )

    # Services PAM des gestionnaires d'affichage, qui n'ont aucun terminal où
    # montrer un MOTD. GDM en tête : la garde d'idempotence de
    # _qemu_dm_motd_skip_cmd reconnaît la règle à « service in gdm- ».
    _QEMU_DM_PAM_SERVICES = (
        "gdm-password",
        "gdm-autologin",
        "gdm-fingerprint",
        "gdm-smartcard",
        "lightdm",
        "lightdm-autologin",
        "sddm",
        "sddm-autologin",
        "plasmalogin",
        "plasmalogin-autologin",
        "greetd",
        "cosmic-greeter",
    )

    def _qemu_dm_motd_skip_cmd(self):
        """Bloc shell : retire pam_motd de l'ouverture de session graphique.

        Là où pam_motd est dans la pile commune des connexions
        (/etc/pam.d/system-login, que GDM et LightDM incluent sur Arch), le
        guide de /etc/motd arrive au greeter comme un message PAM. Le greeter
        GNOME tient chaque message un temps proportionnel à sa longueur avant
        de lancer la session : le guide la retarde d'environ une minute.

        Une règle pam_succeed_if posée juste avant pam_motd le saute pour ces
        seuls services ; ssh et la console texte gardent le guide. Idempotent,
        et sans effet là où le fichier ou la ligne n'existe pas. Le fichier
        est une configuration du paquet : une mise à jour le laisse en place et
        dépose sa version à côté."""
        pl = "/etc/pam.d/system-login"
        motd = "^session[[:space:]].*pam_motd\\.so"
        regle = (
            "session    [success=1 default=ignore] pam_succeed_if.so "
            f"service in {':'.join(self._QEMU_DM_PAM_SERVICES)} quiet"
        )
        ok = t("connection guide kept out of the graphical login")
        ko = t("pam_motd left in the graphical login; it delays it")
        return (
            f"if [ -f {pl} ] && grep -q '{motd}' {pl} "
            f"&& ! grep -qF 'pam_succeed_if.so service in gdm-' {pl}; then "
            f"if sudo sed -i '/{motd}/i {regle}' {pl}; "
            f'then echo "   {ok}"; else echo "   ⚠ {ko}"; fi; fi; '
        )

    @staticmethod
    def _qemu_firewall_rdp_cmd(service="rdp"):
        """Bloc shell : ouvre `service` (« rdp », 3389 ; « vnc-server »,
        5900 à 5903) dans firewalld, s'il existe.

        Une image cloud n'a pas de pare-feu, mais un environnement graphique
        peut en apporter un, activé au prochain démarrage par les presets :
        3389 répond alors jusqu'au premier redémarrage, puis plus du tout.

        « firewall-offline-cmd » écrit la configuration permanente, démon
        arrêté ou non ; « firewall-cmd », qui exige le démon, n'est appelé
        que s'il tourne, pour ouvrir le port tout de suite. Rien ici ne fait
        échouer l'installation."""
        if service == "rdp":
            ok = t("firewalld: rdp service opened")
            ko = t("firewalld: rdp service not opened, 3389 may be blocked")
        else:
            ok = t("firewalld: vnc-server service opened")
            ko = t("firewalld: vnc-server service not opened, 5900 may be blocked")
        return (
            "if command -v firewall-cmd >/dev/null 2>&1; then "
            "EL_FW=0; "
            f"if sudo firewall-offline-cmd --add-service={service} "
            ">/dev/null 2>&1; then EL_FW=1; fi; "
            "if systemctl is-active --quiet firewalld 2>/dev/null; then "
            f"if sudo firewall-cmd --permanent --add-service={service} "
            ">/dev/null 2>&1 && sudo firewall-cmd --reload >/dev/null 2>&1; "
            "then EL_FW=1; else EL_FW=0; fi; fi; "
            f'if [ "$EL_FW" = 1 ]; then echo "   {ok}"; '
            f'else echo "   ⚠ {ko}"; fi; '
            "fi; "
        )

    @staticmethod
    def _qemu_epel_cmd():
        """Bloc shell : active EPEL et CRB sur la famille RHEL (AlmaLinux,
        Rocky, CentOS Stream, RHEL — ID ou ID_LIKE contient « rhel »), et ne
        fait rien ailleurs, Fedora comprise, où EPEL n'existe pas.

        xrdp et les bureaux d'EL autres que GNOME (Cinnamon, Xfce et i3 sur
        EL 9, Plasma et KRdp sur EL 10) ne sont pas dans les dépôts de base
        de cette famille : EPEL les porte, et demande CRB pour une partie de
        leurs dépendances. D'où un appel en tête de la branche dnf, avant la
        ligne de la saveur comme avant la cascade des environnements. Même
        ordre d'essais que install_fedora_dependency.sh :
        « crb », qui vient avec epel-release, puis « config-manager » en
        repli. « crb » se cherche dans le PATH, et non par un chemin absolu,
        pour qu'un banc d'essai le remplace ; dnf-plugins-core apporte
        « config-manager ». Aucun échec ici n'arrête le bloc : un
        avertissement le nomme, et l'installation qui suit dit ce qui
        manque.

        La famille se lit dans un sous-shell : sourcer os-release dans le
        shell courant y laisserait NAME, VERSION et les autres."""
        return (
            'case "$( . /etc/os-release 2>/dev/null; '
            'echo " ${ID:-} ${ID_LIKE:-} ")" in *" rhel "*) '
            "sudo dnf install -y epel-release dnf-plugins-core || "
            f'echo "   ⚠ {t("epel-release unavailable")}"; '
            "sudo crb enable >/dev/null 2>&1 "
            "|| sudo dnf config-manager --set-enabled crb >/dev/null 2>&1 "
            f'|| echo "   ⚠ {t("CRB not enabled")}";; esac; '
        )

    def _qemu_desktop_remote_cmd(
        self,
        flavour="gnome",
        app_store="deb",
        distro="",
        version="",
        keep_login=False,
    ):
        """Bloc shell installant le bureau choisi + son accès distant, quelle
        que soit la distribution. Même aiguillage que l'installation ERPLibre,
        et même traitement du verrou apt : cette étape passe par la commande
        distante et non par cloud-init, où ses 1 à 2 Go allongeraient un
        démarrage déjà long sans laisser la moindre trace dans le suivi.

        `distro` et `version` (clés du catalogue) choisissent les lignes de
        paquets de la saveur (_qemu_desktop_value) et bornent la liste
        anti-snap d'apt aux distributions à snap ; vide, la liste anti-snap
        s'applique sans condition. L'aiguillage par gestionnaire de paquets
        reste fait dans l'invité ; NixOS, choisi ici, déclare la saveur par
        un module (_qemu_nixos_desktop_cmd).

        Un bureau qui ne s'installe pas fait échouer la commande ; un accès
        distant qui ne se configure pas n'est qu'un avertissement. Une saveur
        inconnue lève ValueError : elle n'est jamais remplacée par une autre.

        `keep_login` : le fichier du mot de passe du compte reste dans la
        VM (voir _qemu_grd_remote_cmd). Faux, le repli xrdp le retire aussi :
        xrdp passe par PAM et n'en a pas l'usage."""
        from script.qemu.deploy_qemu import KRDP_BEFORE_6_8

        de = self._QEMU_DESKTOP.get(flavour) if flavour else None
        if de is None:
            raise ValueError(f"unknown desktop flavour: {flavour!r}")
        # NixOS se décide ici et non dans l'invité : nix-env existe aussi
        # hors de NixOS, et le bureau s'y déclare au lieu de s'installer.
        nix = distro == "nixos"
        rem = self._QEMU_DESKTOP_REMOTE
        label = de["label"]
        remote = self._qemu_desktop_value(de, "remote", distro, version)
        grd = remote == "grd"
        x11_remote = remote == "x11"
        pw_file = shlex.quote(VM_LOGIN_FILE)
        retire_pw = "" if keep_login else f"sudo rm -f {pw_file} || true; "

        def line(key):
            return self._qemu_desktop_value(de, key, distro, version)

        def x11(family):
            """Paquets d'accès distant à poser avec le bureau : ceux de la
            table par famille pour une saveur X11, aucun ailleurs — les
            paquets de « grd » sont déjà dans la ligne du bureau."""
            return " " + rem[family]["packages"] if x11_remote else ""

        def absent(gestionnaire):
            """Branche d'un gestionnaire qui n'a pas de ligne pour la saveur :
            la commande échoue en le disant."""
            pas = t("no package line for this system")
            return f'echo "   ❌ {label} ({gestionnaire}) : {pas}"; exit 1; '

        service = line("service")
        apt_line = line("apt")
        apt_dm = de.get("apt_dm")
        apt_pre = (
            "echo 'shared/default-x-display-manager select "
            f"{apt_dm[0]}' | sudo debconf-set-selections "
            ">/dev/null 2>&1 || true; "
            if apt_dm
            else ""
        )
        apt_post = (
            f"echo {apt_dm[1]} | sudo tee /etc/X11/default-display-manager "
            ">/dev/null || true; "
            if apt_dm and apt_dm[1]
            else ""
        )
        apt_pkgs = " ".join(
            p
            for p in (
                (apt_line or "") + x11("apt"),
                self._qemu_apt_store_pkgs(app_store, distro, flavour),
            )
            if p.strip()
        )
        dnf_line = line("dnf")
        fedora_envs = de.get("dnf_fedora", de.get("dnf_env", ""))
        fedora_x = (
            f"-x {de['dnf_fedora_exclude']}" if de.get("dnf_fedora_exclude") else ""
        )
        # Posé par l'utilisateur de la VM, qui ouvrira la session : la
        # commande distante tourne sous son compte.
        done = de.get("first_login_done")
        done_cmd = (
            f'mkdir -p "$(dirname "$HOME/{done}")" && touch "$HOME/{done}" || true; '
            if done
            else ""
        )
        if de.get("system_done"):
            done_cmd += f"sudo touch {de['system_done']} || true; "
        no_env = t("No dnf graphical environment could be installed for")
        probe = de["probe"]
        # Une seule ligne, et un code non nul : la commande distante rend
        # alors l'échec au lieu d'annoncer un bureau qui n'existe pas.
        sonde_ko = (
            f'{{ echo "   ✗ {t("desktop not installed:")} {label}'
            f' ({probe} {t("missing")})"; exit 1; }}; '
        )
        if grd:
            sans = t("GNOME Remote Desktop packages not installed")
            dnf_remote = (
                f'sudo dnf install -y {de["dnf_remote"]} || echo "   ⚠ {sans}"; '
            )
        elif x11_remote:
            sans = t("xrdp not installed; the VM console remains available")
            dnf_remote = (
                f'sudo dnf install -y {rem["dnf"]["packages"]} || echo "   ⚠ {sans}"; '
            )
        else:
            dnf_remote = ""
        dnf_branch = (
            self._qemu_dnf_line_cmd(dnf_line, line("dnf_exclude"), label)
            if dnf_line
            else (
                (
                    # Fedora d'un côté, les RHEL-likes de l'autre, lus dans
                    # os-release.
                    #
                    # Fedora : son environnement propre, moins les paquets que
                    # la saveur exclut (« dnf_fedora_exclude », « -x » de dnf).
                    #
                    # RHEL-likes : cascade d'environnements, le premier qui
                    # existe gagne. Un environnement absent fait rendre 1 à dnf
                    # sans rien installer, d'où le « || » plutôt qu'une
                    # détection préalable.
                    'if [ "$EL_OS" = fedora ]; then '
                    f'EL_ENVS="{fedora_envs}"; EL_X="{fedora_x}"; '
                    f'else EL_ENVS="{de["dnf_env"]}"; EL_X=""; fi; '
                    "de_ok=0; "
                    "for e in $EL_ENVS; do "
                    'sudo dnf -y $EL_X group install "$e" '
                    "&& { de_ok=1; break; }; done; "
                    # Sans bureau, rien de ce qui suit n'a de sens : la commande
                    # échoue, comme la branche apt quand son installation échoue.
                    f'[ "$de_ok" = 1 ] || {{ echo "   ❌ {no_env} {label}"; '
                    "exit 1; }; "
                )
                if de.get("dnf_env")
                else absent("dnf")
            )
        )
        pacman_line = line("pacman")
        zypper_line = line("zypper")
        suse_dm = (
            "sudo update-alternatives --set default-displaymanager "
            f"/usr/lib/X11/displaymanagers/{de['suse_dm']} "
            ">/dev/null 2>&1 || true; "
            if de.get("suse_dm")
            else ""
        )
        enable = (
            f"sudo systemctl enable --force {service} >/dev/null 2>&1 || true; "
            if de.get("dm_force")
            else f"sudo systemctl enable {service} >/dev/null 2>&1 || true; "
        )
        return (
            f'echo "== {t("Installing the desktop (long):")} {label} =="; '
            + (
                self._qemu_nixos_desktop_cmd(flavour, label)
                if nix
                else "if command -v apt-get >/dev/null 2>&1; then "
                # « DPkg::Lock::Timeout » ne couvre PAS le verrou des listes :
                # il ne vaut que pour celui de dpkg. « apt-get update » échoue
                # donc en moins d'une seconde quand une tâche quotidienne le
                # tient, et dormir dix secondes entre deux essais coûte des
                # minutes à ne rien faire. On repasse plus souvent, et on rend la
                # main dès que le verrou se libère.
                # Bornée par le TEMPS, et non par un nombre d'essais. Un essai
                # coûte moins d'une seconde quand le verrou est tenu, mais des
                # MINUTES quand le cache répond 504 sur chaque index : soixante
                # essais valaient alors des heures d'attente muette, là où on
                # voulait cinq minutes.
                "fin=$(( $(date +%s) + 300 )); "
                "until sudo apt-get -o DPkg::Lock::Timeout=120 update -qq; do "
                '[ "$(date +%s)" -ge "$fin" ] && '
                # Le dire ICI. Sans cette ligne, l'installation continue sur un
                # index jamais rafraîchi et échoue plus bas sur « Impossible de
                # trouver le paquet », qui accuse le dépôt et non le verrou.
                f'{{ echo "   ⚠ {t("apt-get update never succeeded in 5 min (lock held, or nothing served)")}"; '
                "break; }; sleep 2; done; "
                + (
                    apt_pre + "sudo DEBIAN_FRONTEND=noninteractive "
                    "apt-get -o DPkg::Lock::Timeout=600 install -y "
                    f"{apt_pkgs}; " + apt_post
                    if apt_line
                    else absent("apt")
                )
                + "elif command -v dnf >/dev/null 2>&1; then "
                + self._qemu_epel_cmd()
                # Fedora ou RHEL-like, lu dans os-release (dans un sous-shell,
                # pour ne pas semer ses variables dans la suite de la commande).
                + 'EL_OS=$(. /etc/os-release 2>/dev/null; echo "${ID:-}"); '
                + dnf_branch
                + dnf_remote
                + "elif command -v pacman >/dev/null 2>&1; then "
                # Le verrou périmé est retiré par la préparation, qui fait
                # ensuite la mise à niveau complète : le bureau s'installe sur
                # un système à jour, jamais en mise à jour partielle.
                + (
                    self._qemu_pacman_prepare_cmd()
                    + f"sudo pacman -S --needed --noconfirm {pacman_line}"
                    f"{x11('pacman')}; "
                    if pacman_line
                    else absent("pacman")
                )
                + "elif command -v zypper >/dev/null 2>&1; then "
                + (
                    "sudo zypper --non-interactive refresh || true; "
                    # « --auto-agree-with-licenses » appartient à la
                    # SOUS-COMMANDE install, pas aux options globales : placé
                    # avant, zypper répond « The flag --auto-agree-with-licenses
                    # is not known ».
                    "sudo zypper --non-interactive install "
                    f"--auto-agree-with-licenses {zypper_line}{x11('zypper')}; "
                    + suse_dm
                    if zypper_line
                    else absent("zypper")
                )
                + "else echo 'Gestionnaire de paquets inconnu'; exit 1; fi; "
                # Le gestionnaire a pu rendre 0 sans poser le bureau : le
                # binaire du bureau tranche, pour toutes les familles, avant
                # tout ce qui suppose un bureau. Sous NixOS, le verdict du
                # module en tient lieu.
                + f"command -v {probe} >/dev/null 2>&1 || {sonde_ko}"
            )
            + done_cmd
            + self._qemu_desktop_post_cmd(flavour, distro, version)
            # Avant le démarrage du greeter : la première connexion compte.
            + self._qemu_dm_motd_skip_cmd()
            # Le bureau ne sert à rien s'il ne démarre pas tout seul : les
            # images cloud démarrent en multi-user.target.
            # NixOS : la cible par défaut et le service sont déclarés par
            # le module, /etc/systemd y est en lecture seule.
            + (
                ""
                if nix
                else "sudo systemctl set-default graphical.target || true; " + enable
            )
            # Et il faut le DÉMARRER, pas seulement l'activer. Deux raisons :
            #
            #   - graphical.target est DÉJÀ atteinte quand le paquet arrive,
            #     et une cible active ne rattrape pas un service ajouté après
            #     coup : display-manager.service reste inactif ;
            #   - sur Debian et Ubuntu, « systemctl enable gdm » rend 0 sans
            #     rien faire — l'unité n'a pas de « WantedBy », seulement
            #     « Alias=display-manager.service » que le paquet a déjà posé.
            #
            # Sans ce démarrage, la console de la VM reste en mode texte
            # jusqu'au premier redémarrage, alors que l'écran est justement ce
            # qu'on vient chercher sur une VM graphique.
            + "if sudo systemctl start display-manager.service 2>/dev/null || "
            f"sudo systemctl start {service} 2>/dev/null; then "
            f'echo "   {t("graphical session started")}"; '
            f'else echo "   ⚠ {t("graphical session not started; reboot the VM")}"; '
            "fi; "
            # Accès distant. Une saveur « grd » le choisit à l'EXÉCUTION, sur
            # la capacité de grdctl et non sur un numéro de version : le mode
            # système existe ou non, quelle que soit la distribution. Le
            # « || true » rend la sonde indépendante de « pipefail » : grep
            # -q peut refermer le tube avant la fin de l'aide, et grdctl,
            # coupé, rendrait alors un échec qui ne dit rien de sa capacité.
            + (
                # dbus-broker relit sa politique pendant la transaction dnf,
                # avant que le compte gnome-remote-desktop n'existe, et en
                # écarte la règle qui lui laisse prendre son nom de bus :
                # le service attend alors 90 s et échoue (EL 10).
                "sudo busctl call org.freedesktop.DBus /org/freedesktop/DBus "
                "org.freedesktop.DBus ReloadConfig >/dev/null 2>&1 || true; "
                "EL_REM=; "
                "if { grdctl --help 2>&1 || true; } "
                "| grep -q -- --system; then "
                + self._qemu_grd_remote_cmd(keep_login, nix)
                + "else "
                + retire_pw
                + self._qemu_xrdp_fallback_cmd()
                + "fi; "
                if grd
                else (
                    "EL_REM=; "
                    if x11_remote
                    # KRdp et wayvnc sont posés avant le démarrage du
                    # gestionnaire d'affichage (_qemu_desktop_post_cmd) et
                    # démarrent avec la session ouverte d'office ; « off » écarte
                    # la chaîne xrdp ci-dessous.
                    else "EL_REM=off; "
                    + self._qemu_wayland_remote_say(
                        remote, (distro, version) in KRDP_BEFORE_6_8
                    )
                )
            )
            + 'if [ "$EL_REM" = grd ]; then '
            f'echo "   {t("Remote desktop:")} RDP 3389 '
            '(GNOME Remote Desktop)"; '
            # Le défaut public se nomme, d'après le mot de passe que GNOME
            # Remote Desktop a relu (EL_GRD_S) ; un mot de passe choisi ne
            # s'écrit jamais.
            "if printf '%s\\n' \"$EL_GRD_S\" "
            "| grep -qx '[[:space:]]*Password: erplibre'; "
            "then EL_PW_SAY=erplibre; "
            f"else EL_PW_SAY={shlex.quote(t('password chosen at deployment'))}"
            "; fi; "
            f'echo "     {t("RDP credentials:")} $(id -un) / $EL_PW_SAY"; '
            # Le chemin, jamais la valeur : le journal est lisible de tous.
            f"if sudo test -s {pw_file}; then "
            f'echo "     {t("Password kept in the VM, read it with:")} '
            f'{VM_LOGIN_READ_CMD}"; fi; '
            + self._qemu_tunnel_hint(3389, "RDP")
            # xrdp là où il existe, pour une saveur X11 ou en repli. « off » :
            # GNOME Remote Desktop a été retenu mais n'a pas pris, et xrdp,
            # sans session à ouvrir, ne le remplacerait pas.
            + f'elif [ "$EL_REM" != off ] && {self._QEMU_XRDP_PRESENT}; then '
            # La clé TLS de Debian 12 (lien vers celle de ssl-cert, en 0640)
            # n'est lisible qu'au groupe ssl-cert, où le paquet ne met pas le
            # compte xrdp : xrdp retombe alors sur la sécurité RDP classique,
            # que les clients FreeRDP 3 refusent (somme MAC rejetée). Le
            # redémarrage applique l'appartenance au démon déjà lancé par le
            # paquet.
            + "if getent group ssl-cert >/dev/null 2>&1 "
            "&& id xrdp >/dev/null 2>&1; then "
            "sudo usermod -aG ssl-cert xrdp >/dev/null 2>&1 || true; fi; "
            + self._qemu_xrdp_tuning_cmd()
            + "sudo systemctl enable xrdp >/dev/null 2>&1 || true; "
            "sudo systemctl restart xrdp >/dev/null 2>&1 || true; "
            f'echo "   {t("Remote desktop:")} RDP 3389"; '
            # L'IP est sur le réseau PRIVÉ de libvirt : annoncer le port sans
            # dire comment l'atteindre ne sert à rien. La VM connaît sa propre
            # adresse ; seul le nom de l'hôte libvirt manque, et c'est le
            # lecteur qui l'a. La console de l'hyperviseur, elle, n'écoute
            # que sur la boucle locale de cet hôte.
            + self._qemu_tunnel_hint(3389, "RDP")
            # TigerVNC sur Arch, pour une saveur X11 seulement : posé en
            # service par _qemu_tigervnc_setup_cmd. Il ouvre une session X11,
            # que GNOME n'a plus.
            + (
                "elif command -v vncserver >/dev/null 2>&1; then "
                f'echo "   {t("Remote desktop:")} VNC 5901 '
                f'(TigerVNC, VeNCrypt, {t("VM account and password")})"; '
                + self._qemu_tunnel_hint(5901, "VNC")
                if x11_remote
                else ""
            )
            + "fi; "
            + (
                self._qemu_firewall_rdp_cmd()
                if remote in ("grd", "x11", "krdp")
                else (
                    self._qemu_firewall_rdp_cmd("vnc-server")
                    if remote == "wayvnc"
                    else ""
                )
            )
        )

    def _qemu_nixos_desktop_module(self, flavour, version="26.05"):
        """Texte du module /etc/nixos/erplibre-desktop.nix de la saveur
        `flavour` : ses déclarations (_QEMU_NIXOS_DESKTOP), xrdp pour un
        accès « x11 », le port du serveur ouvert dans le pare-feu.

        allowReboot reste forcé à faux : autoUpgrade, actif, ne redémarre
        jamais une VM dont la session est ouverte. erplibre-vm.nix le force
        déjà ; le répéter couvre une NixOS qu'ERPLibre n'a pas créée.
        « @EL_USER@ » reste à substituer."""
        de = self._QEMU_DESKTOP[flavour]
        remote = self._qemu_desktop_value(de, "remote", "nixos", version)
        lignes = list(self._QEMU_NIXOS_DESKTOP[flavour])
        paquets = ("openssl",) + self._QEMU_NIXOS_PACKAGES.get(flavour, ())
        lignes.append(
            "environment.systemPackages = [ "
            + " ".join(f"pkgs.{p}" for p in paquets)
            + " ];"
        )
        if remote == "x11":
            lignes += [
                "services.xrdp.enable = true;",
                "services.xrdp.openFirewall = true;",
                f'services.xrdp.defaultWindowManager = "{de["x_session"]}";',
                "security.polkit.extraConfig = ''\n"
                + self._QEMU_POLKIT_REMOTE
                + "\n'';",
            ]
        else:
            acces = self._qemu_remote_port(remote, "nixos")
            if acces:
                lignes.append(f"networking.firewall.allowedTCPPorts = [ {acces[0]} ];")
        # GNOME, Cinnamon et COSMIC activent NetworkManager, qui prendrait le
        # réseau de l'image cloud et heurte son networking.wireless.
        lignes.append("networking.networkmanager.enable = lib.mkForce false;")
        lignes.append("system.autoUpgrade.allowReboot = lib.mkForce false;")
        corps = "".join(f"  {ligne}\n" for ligne in lignes)
        return (
            f"# Bureau {de['label']}, posé par ERPLibre : réécrit à chaque\n"
            "# déploiement du bureau.\n"
            "{ lib, pkgs, ... }:\n{\n" + corps + "}\n"
        )

    def _qemu_nixos_desktop_cmd(self, flavour, label):
        """Bloc shell : le bureau `flavour` déclaré sur NixOS.

        Le module s'écrit (base64, le compte de la VM substitué), s'importe
        une fois dans configuration.nix, puis « nixos-rebuild switch »
        l'applique. Il rend 4 quand une unité n'a pas redémarré, système
        activé quand même : un avertissement. Tout autre échec arrête la
        commande — une VM qui avait déjà un bureau garderait sinon l'ancien
        sous l'annonce du nouveau. L'unité display-manager.service, qu'aucune
        NixOS sans bureau n'a, confirme ensuite le système activé.
        L'autorité du cache, quand la VM en a une, est donnée à la
        construction de root, qui télécharge elle-même."""
        module = self._qemu_nixos_desktop_module(flavour)
        b64 = base64.b64encode(module.encode()).decode()
        dst = self.NIXOS_DESKTOP_MODULE
        nom = dst.rsplit("/", 1)[-1]
        conf = "/etc/nixos/configuration.nix"
        sans_import = t("no imports block in /etc/nixos/configuration.nix")
        rebuild = t("nixos-rebuild returned an error; checking the system")
        echec = t("nixos-rebuild failed; the system is unchanged")
        sans_dm = t("the rebuilt system has no display manager")
        return (
            f'echo {b64} | base64 -d | sed "s/@EL_USER@/$(id -un)/g" '
            f"| sudo tee {dst} >/dev/null; "
            f"grep -q {nom} {conf} || sudo sed -i "
            f"'0,/imports *= *\\[/s//imports = [\\n    .\\/{nom}/' {conf}; "
            f"grep -q {nom} {conf} || "
            f'{{ echo "   ❌ {label} (nix) : {sans_import}"; exit 1; }}; '
            # En argument de sudo : le nix de root ne lit que
            # NIX_SSL_CERT_FILE, et la règle env_keep de /etc/sudoers.d ne
            # vaut plus une fois /etc/sudoers reconstruit, qui ne l'inclut
            # pas. Une règle « ALL » emporte SETENV.
            "B=/var/lib/erplibre/ca-bundle.crt; "
            'if [ -r $B ]; then EL_NIXCA="NIX_SSL_CERT_FILE=$B"; '
            "else EL_NIXCA=; fi; "
            "EL_RC=0; sudo $EL_NIXCA nixos-rebuild switch || EL_RC=$?; "
            f'case $EL_RC in 0) ;; 4) echo "   ⚠ {rebuild}";; '
            f'*) echo "   ❌ {label} (nix) : {echec}"; exit 1;; esac; '
            "systemctl cat display-manager.service >/dev/null 2>&1 || "
            f'{{ echo "   ❌ {label} (nix) : {sans_dm}"; exit 1; }}; '
            # Système reconstruit sur une version plus récente que celle qui
            # a démarré : PID 1 se réexécute, logind reste l'ancien, et
            # pam_systemd de la nouvelle version voit son CreateSession
            # refusé — l'écran de connexion de GDM ne s'ouvre pas. Le
            # relancer rend les deux d'une même version ; les sessions
            # ouvertes survivent à sa relance.
            'if [ "$(readlink -f /run/booted-system/systemd)" != '
            '"$(readlink -f /run/current-system/systemd)" ]; then '
            "sudo systemctl restart systemd-logind || true; fi; "
        )

    def _qemu_wayland_remote_say(self, remote, tls_only=False):
        """Lignes d'annonce de l'accès distant d'une saveur Wayland : le port,
        le client, le compte de la VM et le tunnel, ou la console seule.

        `tls_only` : la version est dans deploy_qemu.KRDP_BEFORE_6_8, dont le
        KRdp refuse NLA par PAM ; l'annonce demande la sécurité TLS."""
        compte = t("VM account and password")
        if remote == "krdp":
            tls = (
                f'echo "     {t("RDP client in TLS security, not NLA")}"; '
                if tls_only
                else ""
            )
            return (
                f'echo "   {t("Remote desktop:")} RDP 3389 (KRdp, {compte})"; '
                + tls
                + self._qemu_tunnel_hint(3389, "RDP")
            )
        if remote == "wayvnc":
            return (
                f'echo "   {t("Remote desktop:")} VNC 5900 '
                f'(wayvnc, {compte})"; ' + self._qemu_tunnel_hint(5900, "VNC")
            )
        return (
            f'echo "   {t("Remote desktop:")} '
            f'{t("none, the hypervisor console only")}"; '
        )

    def _qemu_dnf_line_cmd(self, pkgs, exclude, label):
        """Bloc shell de la branche dnf d'une saveur à ligne « dnf ».

        `pkgs` : environnements (« @… ») et paquets, en un seul
        « dnf install ». `exclude` : paquets écartés par « -x » ; si dnf
        refuse la transaction ainsi bornée — un groupe peut exiger un paquet
        exclu —, elle est retentée sans eux. EPEL et CRB sont déjà activés,
        pour toute la famille RHEL, par _qemu_epel_cmd en tête de la branche
        dnf.

        Un bureau qui ne s'installe pas fait échouer la commande."""
        ko = t("No dnf graphical environment could be installed for")
        x = " ".join(f"-x {p}" for p in (exclude or "").split())
        retente = f"elif sudo dnf -y install {pkgs}; then :; " if x else ""
        return (
            f"if sudo dnf -y {x + ' ' if x else ''}install {pkgs}; "
            "then :; " + retente + f'else echo "   ❌ {ko} {label}"; exit 1; fi; '
        )

    @staticmethod
    def _qemu_sh_lines(texte):
        """Arguments de « printf '%s\\n' » qui reproduisent `texte` ligne à
        ligne : la commande distante reste sur une seule ligne."""
        return " ".join(shlex.quote(x) for x in texte.splitlines())

    def _qemu_write_if_absent(self, chemin, texte, mode=""):
        """Bloc shell : écrit `texte` dans `chemin` (sous le compte de la
        VM) seulement si le fichier n'existe pas, puis lui donne `mode`.
        Rejoué, il laisse en place ce que l'administrateur a modifié."""
        chmod = f'chmod {mode} "{chemin}" 2>/dev/null || true; ' if mode else ""
        return (
            f'[ -f "{chemin}" ] || '
            f"printf '%s\\n' {self._qemu_sh_lines(texte)} > \"{chemin}\"; " + chmod
        )

    def _qemu_desktop_post_cmd(self, flavour, distro="", version=""):
        """Bloc shell posé après les paquets d'une saveur, avant le
        démarrage du gestionnaire d'affichage : ce que ses paquets ne
        configurent pas seuls. Il tourne sous le compte de la VM. Vide pour
        une saveur qui n'a besoin de rien.

        Accès « x11 » : ~/.xsession (Debian, Ubuntu, openSUSE) et
        ~/.Xclients (Fedora, EL) lancent la session de la saveur, que xrdp
        ouvre ; sur Arch, TigerVNC la sert (_qemu_tigervnc_setup_cmd).

        i3 : ~/.config/i3/config copié de /etc/i3/config, rendu inscriptible
        (sous NixOS, l'original est un fichier du store en 0444). L'assistant
        i3-config-wizard, que la configuration système lance, s'arrête alors
        sans rien demander ; sur Leap 16.0, qui n'a pas i3status, la barre
        perd sa ligne status_command.

        Plasma à accès KRdp : _qemu_krdp_setup_cmd.

        Hyprland : _qemu_hyprland_setup_cmd.

        Versions de _QEMU_X_NO_GLAMOR : Xorg sans glamor sur le virtio-gpu
        (_qemu_x_no_glamor_cmd).

        NixOS : ce qui touche /etc est déclaré par le module de bureau
        (_QEMU_NIXOS_DESKTOP) ; seuls les fichiers du compte s'écrivent ici.

        Rejoué sur une VM qui a déjà la saveur, le bloc ne réécrit aucun
        fichier de l'utilisateur qui existe déjà."""
        de = self._QEMU_DESKTOP[flavour]
        remote = self._qemu_desktop_value(de, "remote", distro, version)
        out = ""
        if remote == "x11" and de.get("x_session"):
            session = f"exec {de['x_session']}"
            for nom in (".xsession", ".Xclients"):
                out += self._qemu_write_if_absent(
                    f"$HOME/{nom}", f"#!/bin/sh\n{session}", "755"
                )
            if distro == "arch" and de.get("vnc_session"):
                out += self._qemu_tigervnc_setup_cmd(de["vnc_session"])
        if flavour == "i3":
            cfg = '"$HOME/.config/i3/config"'
            leap = (
                f"sed -i '/^[[:space:]]*status_command/d' {cfg} 2>/dev/null || true; "
                if (distro, version) == ("opensuse", "16.0")
                else ""
            )
            out += (
                'mkdir -p "$HOME/.config/i3"; '
                f"if [ ! -f {cfg} ] && [ -r /etc/i3/config ]; then "
                f"cp /etc/i3/config {cfg} && chmod 644 {cfg}; fi; " + leap
            )
        nix = distro == "nixos"
        if not nix:
            out += self._qemu_locale_cmd()
            out += self._qemu_nm_auto_default_cmd()
            # « grd » : le repli xrdp de GNOME (grdctl sans mode système)
            # ouvre lui aussi des sessions xrdp.
            if remote in ("x11", "grd"):
                out += self._qemu_polkit_remote_cmd()
            if flavour == "cinnamon":
                out += self._qemu_cinnamon_wallpaper_cmd()
            if flavour == "gnome":
                out += self._qemu_gnome_welcome_cmd()
            if self._qemu_desktop_value(de, "service", distro, version) == ("lightdm"):
                out += self._qemu_greeter_background_cmd()
                out += self._qemu_greeter_no_blank_cmd()
            if (distro, version) in self._QEMU_X_NO_GLAMOR:
                out += self._qemu_x_no_glamor_cmd()
            if flavour == "xfce" and distro == "opensuse":
                ko = t("Xfce volume plugin not installed")
                out += (
                    "sudo zypper --non-interactive install "
                    "--auto-agree-with-licenses "
                    "xfce4-panel-plugin-pulseaudio >/dev/null 2>&1 "
                    f'|| echo "   ⚠ {ko}"; '
                )
        if flavour == "plasma":
            out += self._qemu_plasma_welcome_cmd()
        if remote == "krdp":
            from script.qemu.deploy_qemu import KRDP_PORTAL_RACE

            out += self._qemu_krdp_setup_cmd(
                self._qemu_desktop_value(de, "service", distro, version),
                nix,
                (distro, version) in KRDP_PORTAL_RACE,
            )
        if flavour == "hyprland":
            out += self._qemu_hyprland_setup_cmd(distro, version, nix)
        return out

    def _qemu_tigervnc_setup_cmd(self, session):
        """Bloc shell : TigerVNC en service, VNC 5901, sur Arch.

        vncserver@:1, lancé au démarrage pour le compte de la VM
        (/etc/tigervnc/vncserver.users), ouvre la session X `session`. Le
        client s'authentifie avec le compte et le mot de passe de la VM :
        X509Plain seul, PlainUsers limité au compte, PAM par /etc/pam.d/vnc,
        écrit ici — Arch n'en livre pas, et le service « other » refuse
        tout. Xvnc tourne sous le compte : pam_unix n'y vérifie que son
        propre mot de passe, le seul admis. Certificat auto-signé, clé en
        0600 ; aucun mot de passe VNC à part.

        Rejoué, le bloc complète ~/.config/tigervnc/config clé par clé sans
        réécrire celles qui existent."""
        d = "$HOME/.config/tigervnc"
        pam = (
            "#%PAM-1.0\nauth     required  pam_unix.so\naccount  required  pam_unix.so"
        )
        pas_cert = t("VNC certificate not generated")
        cles = (
            ("session", session),
            ("securitytypes", "X509Plain"),
            ("plainusers", "$(id -un)"),
            ("x509cert", f"{d}/vnc.crt"),
            ("x509key", f"{d}/vnc.key"),
        )
        conf = "".join(
            f'grep -q "^{k}=" "{d}/config" 2>/dev/null '
            f'|| echo "{k}={v}" >> "{d}/config"; '
            for k, v in cles
        )
        return (
            f'mkdir -p "{d}"; '
            f'[ -f "{d}/vnc.key" ] || openssl req -nodes -new -x509 '
            f'-keyout "{d}/vnc.key" -out "{d}/vnc.crt" -days 3650 -batch '
            '-subj "/CN=$(uname -n)" >/dev/null 2>&1 '
            f'|| echo "   ⚠ {pas_cert}"; '
            f'chmod 600 "{d}/vnc.key" 2>/dev/null || true; '
            + conf
            + "[ -f /etc/pam.d/vnc ] || "
            f"printf '%s\\n' {self._qemu_sh_lines(pam)} "
            "| sudo tee /etc/pam.d/vnc >/dev/null; "
            "grep -q '^:1=' /etc/tigervnc/vncserver.users 2>/dev/null "
            '|| echo ":1=$(id -un)" '
            "| sudo tee -a /etc/tigervnc/vncserver.users >/dev/null; "
            "sudo systemctl enable --now vncserver@:1 >/dev/null 2>&1 "
            "|| true; "
        )

    # Actions polkit qu'une session xrdp déclenche dès son ouverture et que
    # la règle par défaut réserve à la session locale active : colord, qui
    # crée le profil couleur de l'écran virtuel, et le contrôle réseau de
    # NetworkManager. Sans règle, une boîte d'authentification couvre le
    # bureau à chaque connexion.
    _QEMU_POLKIT_REMOTE = (
        "polkit.addRule(function (action, subject) {\n"
        '  if (subject.user == "@EL_USER@" &&\n'
        '      (action.id.indexOf("org.freedesktop.color-manager.") == 0 ||\n'
        '       action.id == "org.freedesktop.NetworkManager.network-control"))'
        "\n"
        "    return polkit.Result.YES;\n"
        "});"
    )

    def _qemu_polkit_remote_cmd(self):
        """Bloc shell : la règle _QEMU_POLKIT_REMOTE pour le compte de la
        VM, écrite si absente, là où polkit lit /etc/polkit-1/rules.d. Le
        dossier est fermé au compte (750 ou 700, à polkitd) : la présence se
        teste sous sudo. Un échec n'est qu'un avertissement."""
        r = "/etc/polkit-1/rules.d/45-erplibre-remote.rules"
        ko = t("polkit rule not written; xrdp sessions may ask for a password")
        return (
            f"if [ -d /etc/polkit-1 ] && ! sudo test -e {r}; then "
            f"printf '%s\\n' {self._qemu_sh_lines(self._QEMU_POLKIT_REMOTE)} "
            '| sed "s/@EL_USER@/$(id -un)/" '
            f"| sudo install -D -m 644 /dev/stdin {r} "
            f'|| echo "   ⚠ {ko}"; fi; '
        )

    def _qemu_nm_auto_default_cmd(self):
        """Bloc shell : rend à NetworkManager sa connexion automatique.

        Le groupe graphical-server-environment d'EL, que GNOME installe,
        tire NetworkManager-config-server : no-auto-default=* y coupe la
        connexion filaire créée d'office. Sur une image dont la carte n'est
        décrite par aucune connexion (Rocky 10 : cloud-init écrit eth0, la
        carte s'appelle enp1s0), la VM n'a plus de réseau au redémarrage
        suivant. Une surcharge dans /etc rétablit la valeur par défaut ;
        elle prend effet au démarrage suivant, sans couper la session qui
        installe."""
        conf = "/etc/NetworkManager/conf.d/90-erplibre-auto-default.conf"
        return (
            "if [ -f /usr/lib/NetworkManager/conf.d/00-server.conf ] "
            f"&& [ ! -e {conf} ]; then "
            f"printf '[main]\\nno-auto-default=\\n' "
            f"| sudo tee {conf} >/dev/null || true; fi; "
        )

    def _qemu_locale_cmd(self):
        """Bloc shell : installe la locale que /etc/locale.conf nomme.

        Les images cloud d'EL n'ont que glibc-langpack-en, celles d'openSUSE
        que glibc-locale-base (C, en_US) : i3status y quitte sur « Could not
        set locale » et la barre d'i3 affiche une erreur ; Cinnamon retombe
        sur la locale C. openSUSE n'a pas de paquet par langue."""
        ko = t("locale not installed")
        return (
            'EL_LC=$(sed -n \'s/^LANG="\\{0,1\\}\\([^"]*\\)"\\{0,1\\}$/\\1/p\' '
            "/etc/locale.conf 2>/dev/null || true); "
            'case "$EL_LC" in ""|C|C.*|POSIX) ;; *) '
            "EL_LN=$(printf '%s' \"$EL_LC\" "
            "| sed 's/\\.[Uu][Tt][Ff]-\\{0,1\\}8$/.utf8/'); "
            'if ! locale -a 2>/dev/null | grep -qxF "$EL_LN"; then '
            "if command -v dnf >/dev/null 2>&1; then "
            'sudo dnf install -y "glibc-langpack-${EL_LC%%_*}" >/dev/null 2>&1 '
            f'|| echo "   ⚠ {ko} : $EL_LC"; '
            "elif command -v zypper >/dev/null 2>&1; then "
            "sudo zypper --non-interactive install --auto-agree-with-licenses "
            "glibc-locale >/dev/null 2>&1 "
            f'|| echo "   ⚠ {ko} : $EL_LC"; fi; fi;; esac; '
        )

    def _qemu_cinnamon_wallpaper_cmd(self):
        """Bloc shell : un fond d'écran pour Cinnamon quand le sien manque.

        Le schéma org.cinnamon.desktop.background nomme par défaut
        /usr/share/backgrounds/gnome/adwaita-timed.xml, que gnome-backgrounds
        48 ne livre plus (Leap 16.0) ; Cinnamon peint alors l'écran en noir.
        Une surcharge de schéma nomme le fond de la distribution. Rien n'est
        écrit tant que le fichier par défaut existe."""
        sch = "/usr/share/glib-2.0/schemas"
        ovr = f"{sch}/90_erplibre-cinnamon-background.gschema.override"
        fonds = (
            "/usr/share/wallpapers/openSUSEdefault/contents/images/default.png "
            "/usr/share/backgrounds/gnome/adwaita-l.jpg"
        )
        return (
            f"if [ -f {sch}/org.cinnamon.desktop.background.gschema.xml ] "
            f"&& [ ! -f {ovr} ]; then "
            'EL_CUR=$(sed -n \'/<key name="picture-uri"/,/<\\/key>/'
            "s|.*<default>.file://\\([^<]*\\).</default>.*|\\1|p' "
            f"{sch}/org.cinnamon.desktop.background.gschema.xml | head -1); "
            'if [ -n "$EL_CUR" ] && [ ! -e "$EL_CUR" ]; then EL_WP=; '
            f'for f in {fonds}; do [ -r "$f" ] && {{ EL_WP=$f; break; }}; done; '
            '[ -n "$EL_WP" ] && printf "[org.cinnamon.desktop.background]'
            '\\npicture-uri=\'file://%s\'\\n" "$EL_WP" '
            f"| sudo tee {ovr} >/dev/null && sudo glib-compile-schemas {sch}; "
            "fi; fi; "
        )

    def _qemu_gnome_welcome_cmd(self):
        """Bloc shell : la boîte « Bienvenue » de GNOME Shell (la visite
        guidée de gnome-tour) ne s'ouvre pas à la première session.

        GNOME Shell 40 et suivants l'ouvrent à l'ouverture d'une session tant
        que la clé org.gnome.shell welcome-dialog-last-shown-version est
        antérieure à la dernière version de la visite (« 40.beta »), puis y
        écrivent leur version. Une session xrdp survit à la déconnexion : la
        boîte, que personne n'a fermée, est encore là à chaque reconnexion.

        Une surcharge de schéma donne à la clé, par défaut, la version de
        gnome-shell installée — la valeur que le shell écrirait. Elle ne
        demande ni bus de session ni profil dconf, que l'installation, hors
        session, n'a pas ; une valeur que le compte a déjà écrite garde la
        priorité. Rien n'est écrit sans le schéma de GNOME Shell, ni quand la
        surcharge existe déjà."""
        sch = "/usr/share/glib-2.0/schemas"
        ovr = f"{sch}/90_erplibre-gnome-welcome.gschema.override"
        ko = t("GNOME welcome dialog left enabled")
        return (
            f"if [ -f {sch}/org.gnome.shell.gschema.xml ] "
            f"&& [ ! -e {ovr} ]; then "
            "EL_GSV=$(gnome-shell --version 2>/dev/null | awk '{print $NF}'); "
            'if [ -n "$EL_GSV" ]; then '
            'printf "[org.gnome.shell]\\nwelcome-dialog-last-shown-version='
            '\'%s\'\\n" "$EL_GSV" '
            f"| sudo tee {ovr} >/dev/null && sudo glib-compile-schemas {sch} "
            f'|| echo "   ⚠ {ko}"; fi; fi; '
        )

    def _qemu_plasma_welcome_cmd(self):
        """Bloc shell : le Centre d'accueil de Plasma (plasma-welcome) ne
        s'ouvre ni à la première session du compte de la VM, ni sur sa page
        des nouveautés après une mise à jour de Plasma.

        Son module kded lit le groupe [General] de
        ~/.config/plasma-welcomerc. Il lance le Centre d'accueil quand la
        clé LastSeenVersion est vide (première session), puis y écrit la
        version installée ; quand elle est antérieure à cette version, il
        ouvre la page des nouveautés, sauf si ShowUpdatePage vaut false.
        Ouvert une fois, la reprise de session de Plasma le rouvre ensuite à
        chaque connexion : les clés doivent être posées avant le démarrage
        du gestionnaire d'affichage, qui ouvre la session d'office (KRdp).

        LastSeenVersion reçoit la version que rend « plasma-welcome
        --version », lancé sur la plateforme Qt « offscreen » : sans écran,
        il s'arrête avant de répondre. ShowUpdatePage reçoit false. Le
        paquet reste en place, et le menu l'ouvre toujours.

        Chaque clé n'est écrite que si elle est absente : une valeur déjà
        posée n'est pas touchée. Sans plasma-welcome ou sans kwriteconfig6,
        rien ne se fait."""
        ko = t("Plasma welcome center left enabled")
        grp = "--file plasma-welcomerc --group General"
        vue = f"{grp} --key LastSeenVersion"
        maj = f"{grp} --key ShowUpdatePage"
        return (
            "if command -v plasma-welcome >/dev/null 2>&1 "
            "&& command -v kwriteconfig6 >/dev/null 2>&1; then "
            f'if [ -z "$(kreadconfig6 {vue} 2>/dev/null)" ]; then '
            "EL_PWV=$(QT_QPA_PLATFORM=offscreen timeout 30 plasma-welcome "
            "--version 2>/dev/null | awk '{print $NF}'); "
            f'if [ -z "$EL_PWV" ] || ! kwriteconfig6 {vue} "$EL_PWV"; '
            f'then echo "   ⚠ {ko}"; fi; fi; '
            f'if [ -z "$(kreadconfig6 {maj} 2>/dev/null)" ] '
            f"&& ! kwriteconfig6 {maj} --type bool false; "
            f'then echo "   ⚠ {ko}"; fi; fi; '
        )

    # Fonds que le greeter de LightDM reçoit quand le sien manque, le premier
    # présent gagne : celui de xubuntu-wallpapers (Ubuntu), puis ceux de
    # xfdesktop4-data (Debian, Ubuntu). Sans aucun d'eux — i3, qui n'installe
    # pas de fond —, la couleur unie : le greeter accepte « #rrggbb » à la
    # place d'un chemin, et sa valeur par défaut est le noir.
    _QEMU_GREETER_BACKGROUNDS = (
        "/usr/share/xfce4/backdrops/xubuntu-wallpaper.png",
        "/usr/share/backgrounds/xfce/xfce-x.svg",
        "/usr/share/backgrounds/xfce/xfce-teal.svg",
    )
    _QEMU_GREETER_COLOUR = "#3465a4"

    def _qemu_greeter_background_cmd(self):
        """Bloc shell : un fond pour lightdm-gtk-greeter quand le sien manque.

        Le greeter lit, dans cet ordre, les fichiers de
        /usr/share/lightdm/lightdm-gtk-greeter.conf.d, ceux de
        /etc/xdg/lightdm/lightdm-gtk-greeter.conf.d, puis
        /etc/lightdm/lightdm-gtk-greeter.conf : la dernière clé
        « background » gagne, et sans elle le fond est noir. Celle d'Ubuntu
        (01_ubuntu.conf) nomme /usr/share/backgrounds/warty-final-ubuntu.png,
        du paquet ubuntu-wallpapers, que l'image cloud n'a pas : l'écran de
        connexion est alors noir aussi.

        Quand aucune clé ne nomme de fond, ou que la valeur retenue est un
        chemin absent, un fichier de /etc/xdg/lightdm/lightdm-gtk-greeter.conf.d
        nomme le premier fond présent de _QEMU_GREETER_BACKGROUNDS, à défaut
        la couleur _QEMU_GREETER_COLOUR : le greeter reçoit toujours une
        valeur qu'il affiche. Une couleur (« #rrggbb ») ou un fichier présent
        ne change rien. Le fichier n'est jamais réécrit, et
        /etc/lightdm/lightdm-gtk-greeter.conf, lu après lui, garde le dernier
        mot."""
        g = "lightdm/lightdm-gtk-greeter.conf.d"
        ovr = f"/etc/xdg/{g}/90-erplibre-background.conf"
        ko = t("login screen background not set")
        return (
            f"if [ -d /usr/share/{g} ] && [ ! -e {ovr} ]; then "
            f"EL_GBG=$(cat /usr/share/{g}/*.conf /etc/xdg/{g}/*.conf "
            "/etc/lightdm/lightdm-gtk-greeter.conf 2>/dev/null "
            "| sed -n 's/^[[:space:]]*background[[:space:]]*=[[:space:]]*//p' "
            "| tail -1); "
            'case "$EL_GBG" in ""|/*) if [ ! -e "$EL_GBG" ]; then '
            f"EL_WP='{self._QEMU_GREETER_COLOUR}'; "
            f"for f in {' '.join(self._QEMU_GREETER_BACKGROUNDS)}; do "
            '[ -r "$f" ] && { EL_WP=$f; break; }; done; '
            "printf '[greeter]\\nbackground=%s\\n' \"$EL_WP\" "
            f"| sudo install -D -m 644 /dev/stdin {ovr} "
            f'|| echo "   ⚠ {ko}"; fi;; esac; fi; '
        )

    # Versions (distro, version) dont le serveur X perd la console QEMU
    # quand glamor l'accélère sur le virtio-gpu 3D : de Xorg 21.1.7 et Mesa
    # 22.3 (Debian 12) à Xorg 21.1.18 et Mesa 25.2 (Ubuntu 25.10). Xorg
    # 21.1.22 et Mesa 26.0 (Ubuntu 26.04) affichent leur écran de connexion
    # avec glamor.
    _QEMU_X_NO_GLAMOR = (
        ("ubuntu", "24.04"),
        ("ubuntu", "25.10"),
        ("debian", "12"),
        ("debian", "13"),
    )

    def _qemu_x_no_glamor_cmd(self):
        """Bloc shell : Xorg dessine sans glamor sur le virtio-gpu.

        Avec glamor, le tampon que Xorg présente sur le virtio-gpu 3D
        (virgl, affiché par egl-headless) n'atteint jamais la console : elle
        reste noire, ou montre une texture périmée sans la fenêtre de
        connexion. L'état reste acquis au processus QEMU : un redémarrage à
        chaud de l'invité, même en mode texte, garde l'écran noir, que seul
        un arrêt complet de la VM rétablit. Ce bloc agit donc avant le
        premier démarrage du gestionnaire d'affichage.

        La section OutputClass ne s'applique qu'au périphérique du pilote
        noyau virtio_gpu : le serveur X d'une session xrdp, sur son propre
        pilote, n'est pas touché. Elle nomme « modesetting », sans quoi Xorg
        ne retient plus aucun pilote pour ce périphérique et ne démarre pas.
        Les applications OpenGL passent alors par le rendu logiciel de Mesa.
        Un fichier déjà présent n'est pas réécrit."""
        conf = "/etc/X11/xorg.conf.d/20-erplibre-virtio-no-glamor.conf"
        texte = (
            'Section "OutputClass"\\n'
            '  Identifier "erplibre-virtio-gpu"\\n'
            '  MatchDriver "virtio_gpu"\\n'
            '  Driver "modesetting"\\n'
            '  Option "AccelMethod" "none"\\n'
            "EndSection\\n"
        )
        ko = t("graphical console acceleration not disabled")
        return (
            f"[ -e {conf} ] || printf '{texte}' "
            f"| sudo install -D -m 644 /dev/stdin {conf} "
            f'|| echo "   ⚠ {ko}"; '
        )

    def _qemu_greeter_no_blank_cmd(self):
        """Bloc shell : le serveur X de LightDM n'éteint jamais l'écran.

        Sans réglage, Xorg vide l'écran et coupe le moniteur (DPMS) après
        600 s sans entrée : l'écran de connexion devient noir à la console
        QEMU jusqu'à la première touche. LightDM lance son serveur par la
        clé « xserver-command », lue dans /usr/share/lightdm/lightdm.conf.d,
        /etc/xdg/lightdm/lightdm.conf.d, /etc/lightdm/lightdm.conf.d puis
        /etc/lightdm/lightdm.conf, la dernière valeur gagnant (Ubuntu y met
        « X -core »). Un fichier de /etc/lightdm/lightdm.conf.d reprend
        cette valeur, « X » à défaut, et lui ajoute « -s 0 -dpms » : ni
        économiseur ni DPMS. Une valeur qui porte déjà « -dpms » est
        laissée telle quelle. /etc/lightdm/lightdm.conf, lu après lui, garde
        le dernier mot, et le fichier n'est jamais réécrit. La session
        ouverte sur ce serveur hérite du réglage ; un gestionnaire
        d'énergie de bureau (celui de Xfce) le remplace par le sien."""
        d = "lightdm/lightdm.conf.d"
        conf = f"/etc/{d}/90-erplibre-no-blank.conf"
        ko = t("login screen blanking not disabled")
        return (
            f"if [ ! -e {conf} ]; then "
            f"EL_XC=$(cat /usr/share/{d}/*.conf /etc/xdg/{d}/*.conf "
            f"/etc/{d}/*.conf /etc/lightdm/lightdm.conf 2>/dev/null "
            "| sed -n 's/^[[:space:]]*xserver-command[[:space:]]*="
            "[[:space:]]*//p' | tail -1); "
            'case " $EL_XC " in *" -dpms "*) ;; *) '
            "printf '[Seat:*]\\nxserver-command=%s -s 0 -dpms\\n' "
            f'"${{EL_XC:-X}}" | sudo install -D -m 644 /dev/stdin {conf} '
            f'|| echo "   ⚠ {ko}";; esac; fi; '
        )

    def _qemu_autologin_cmd(self, service, sessions):
        """Bloc shell : ouvre d'office une session Wayland du compte de la
        VM, par un fichier de /etc/<service>.conf.d. SDDM et
        plasma-login-manager lisent la même section [Autologin] ; le nom de
        session porte son « .desktop », sans lequel plasma-login-manager
        l'ignore. Le verrou posé au démarrage de la session
        (_qemu_krdp_setup_cmd) referme aussitôt l'écran de la console.

        `sessions` : noms possibles, le premier par défaut ; le premier
        présent dans /usr/share/wayland-sessions est retenu. Un nom absent
        n'ouvre rien, sans erreur.

        Le SDDM d'openSUSE n'ouvre aucune session d'office tant que
        DISPLAYMANAGER_AUTOLOGIN, dans /etc/sysconfig/displaymanager, ne
        nomme pas le compte : la section [Autologin] seule y reste lettre
        morte."""
        dossier = f"/etc/{service}.conf.d"
        texte = "[Autologin]\\nUser=%s\\nSession=%s\\n"
        ko = t("automatic login not configured")
        choix = f"EL_SES={sessions[0]}; for s in {' '.join(sessions)}; do "
        choix += (
            '[ -f "/usr/share/wayland-sessions/$s" ] && { EL_SES=$s; break; }; done; '
        )
        sysconfig = "/etc/sysconfig/displaymanager"
        return (
            choix + f"sudo mkdir -p {dossier} && "
            f'printf "{texte}" "$(id -un)" "$EL_SES" '
            f"| sudo tee {dossier}/erplibre-autologin.conf >/dev/null "
            f'|| echo "   ⚠ {ko}"; '
            f"if [ -f {sysconfig} ]; then "
            "sudo sed -i "
            '"s/^DISPLAYMANAGER_AUTOLOGIN=.*/DISPLAYMANAGER_AUTOLOGIN=\\"$(id -un)\\"/" '
            f'{sysconfig} || echo "   ⚠ {ko}"; fi; '
        )

    def _qemu_krdp_setup_cmd(self, service, nix=False, plasma_mode=False):
        """Bloc shell : KRdp en RDP 3389 dans la session Plasma Wayland.

        KRdp ne sert qu'une session ouverte, celle de son propriétaire, et
        n'atteint pas l'écran de connexion : la session du compte de la VM
        s'ouvre d'office (`service`, le gestionnaire d'affichage) puis se
        verrouille au démarrage. Le client RDP arrive sur l'écran verrouillé
        et le déverrouille avec le mot de passe du compte.

        - SystemUserEnabled : authentification PAM du compte de la session,
          contre l'empreinte de /etc/shadow ; aucun mot de passe n'est
          écrit, Users reste vide.
        - Certificat : krdpserver n'en génère pas et refuse de démarrer
          sans ; openssl le crée, clé en 0600.
        - Unité utilisateur app-org.kde.krdpserver.service, désactivée par
          défaut : liée à plasma-workspace.target pour ce seul compte. Son
          nom donne au portail l'identifiant org.kde.krdpserver.
        - KRDP_DISABLE_H264=1 : RemoteFX Progressive. Sans encodeur H.264
          réel — Fedora, EPEL et openSUSE n'installent que le stub
          noopenh264 —, un client qui annonce H.264 n'aurait pas d'image.
        - `plasma_mode` (deploy_qemu.KRDP_PORTAL_RACE, KRdp 6.7 d'EPEL 10) :
          « krdpserver --plasma », capture par KWin au lieu du portail. Le
          mode portail de ces versions s'abonne à la réponse du portail
          APRÈS l'appel ; le portail, qui répond sans boîte de dialogue,
          la livre parfois avant, et la connexion reste sans image, une fois
          sur deux environ. Le mode Plasma n'a pas de presse-papiers.
        - Écran jamais éteint (powerdevilrc, TurnOffDisplayWhenIdle) :
          Plasma éteint la sortie une minute après le verrou, KWin ne produit
          plus d'image, et KRdp 6.7 ne la rallume pas ; le client n'aurait que
          du noir. Dans une VM, l'éteindre n'économise rien.
        - Portail : l'autorisation « kde-authorized » de PermissionStore
          évite la boîte de dialogue que xdg-desktop-portal-kde ouvre sur la
          console à la première connexion. Faute de bus de session, elle
          manque, et la première connexion se confirme sur la console.

        `nix` : l'ouverture d'office et l'unité sont déclarées par le module
        NixOS ; l'unité se trouve alors sous /etc/systemd/user."""
        k = "$HOME/.local/share/krdpserver"
        unite = "app-org.kde.krdpserver.service"
        uu = "$HOME/.config/systemd/user"
        pas_unite = t("krdpserver user unit not found; KRdp not enabled")
        pas_cert = t("KRdp certificate not generated")
        pas_veille = t("screen power-off left on; KRdp may show black")
        pas_portail = t(
            "portal not pre-authorised; confirm the first connection on the VM console"
        )
        bus = (
            "XDG_RUNTIME_DIR=/run/user/$(id -u) "
            "DBUS_SESSION_BUS_ADDRESS=unix:path=/run/user/$(id -u)/bus"
        )
        verrou = (
            "[Desktop Entry]\nType=Application\nName=Lock at start\n"
            "Exec=loginctl lock-session\nX-KDE-autostart-phase=2"
        )
        rc = (
            "[General]\nSystemUserEnabled=true\nListenPort=3389\n"
            f"Certificate={k}/krdp.crt\nCertificateKey={k}/krdp.key"
        )
        return (
            (
                ""
                if nix
                else self._qemu_autologin_cmd(
                    service, ("plasma.desktop", "plasmawayland.desktop")
                )
            )
            + f'mkdir -p "{k}" "$HOME/.config/autostart" '
            f'"{uu}/plasma-workspace.target.wants" "{uu}/{unite}.d"; '
            f'[ -f "{k}/krdp.key" ] || openssl req -nodes -new -x509 '
            f'-keyout "{k}/krdp.key" -out "{k}/krdp.crt" -days 3650 -batch '
            '-subj "/CN=$(uname -n)" >/dev/null 2>&1 '
            f'|| echo "   ⚠ {pas_cert}"; '
            f'chmod 600 "{k}/krdp.key" 2>/dev/null || true; '
            # Le chemin du certificat est développé ici, au moment où le
            # fichier s'écrit : krdpserverrc ne connaît pas $HOME.
            f'[ -f "$HOME/.config/krdpserverrc" ] || '
            f"printf '%s\\n' {self._qemu_sh_lines(rc)} "
            '| sed "s|\\$HOME|$HOME|" > "$HOME/.config/krdpserverrc"; '
            "EL_KU=; for d in /usr/lib/systemd/user /usr/share/systemd/user "
            "/etc/systemd/user; "
            f'do if [ -f "$d/{unite}" ]; then '
            f'ln -sf "$d/{unite}" "{uu}/plasma-workspace.target.wants/" '
            "&& EL_KU=1; break; fi; done; "
            f'[ -n "$EL_KU" ] || echo "   ⚠ {pas_unite}"; '
            + self._qemu_write_if_absent(
                f"{uu}/{unite}.d/erplibre.conf",
                "[Service]\nEnvironment=KRDP_DISABLE_H264=1",
            )
            # Le chemin du binaire est lu ici : /usr/bin ailleurs, le profil
            # du système sous NixOS.
            # Réécrit, ou retiré, à chaque passage : KRDP_PORTAL_RACE décide
            # seule du mode, puis l'unité est relue et KRdp relancé s'il
            # tourne déjà (VM qui avait le bureau).
            + (
                "printf '[Service]\\nExecStart=\\nExecStart=%s --plasma\\n' "
                '"$(command -v krdpserver || echo /usr/bin/krdpserver)" '
                f'> "{uu}/{unite}.d/erplibre-plasma.conf"; '
                if plasma_mode
                else f'rm -f "{uu}/{unite}.d/erplibre-plasma.conf"; '
            )
            + f"{bus} systemctl --user daemon-reload >/dev/null 2>&1 || true; "
            f"{bus} systemctl --user try-restart {unite} >/dev/null 2>&1 "
            "|| true; " + "if command -v kwriteconfig6 >/dev/null 2>&1; then "
            "kwriteconfig6 --file powerdevilrc --group AC --group Display "
            "--key TurnOffDisplayWhenIdle false "
            f'|| echo "   ⚠ {pas_veille}"; else '
            + self._qemu_write_if_absent(
                "$HOME/.config/powerdevilrc",
                "[AC][Display]\nTurnOffDisplayWhenIdle=false",
            )
            + "fi; "
            f"{bus} systemctl --user try-restart plasma-powerdevil.service "
            ">/dev/null 2>&1 || true; "
            + self._qemu_write_if_absent(
                "$HOME/.config/autostart/erplibre-lock.desktop", verrou
            )
            + f"{bus} busctl --user call "
            "org.freedesktop.impl.portal.PermissionStore "
            "/org/freedesktop/impl/portal/PermissionStore "
            "org.freedesktop.impl.portal.PermissionStore SetPermission "
            "sbssas kde-authorized true remote-desktop org.kde.krdpserver "
            "1 yes >/dev/null 2>&1 "
            f'|| echo "   ⚠ {pas_portail}"; '
        )

    def _qemu_hyprland_setup_cmd(self, distro, version, nix=False):
        """Bloc shell : la session Hyprland, son verrou et wayvnc.

        greetd ouvre d'office la session du compte de la VM
        ([initial_session]) et garde tuigreet pour les suivantes ; la session
        lance hyprlock dès son démarrage. wayvnc, en VNC 5900, ne sert que
        cette session : le client arrive sur hyprlock et le déverrouille avec
        le mot de passe du compte.

        greetd : l'utilisateur et le terminal virtuel du greeter sont relus
        dans la configuration livrée, qui diffère d'une distribution à
        l'autre. start-hyprland, ou Hyprland quand le lanceur manque. Une
        configuration qui lance déjà tuigreet reste telle quelle.

        Hyprland : la configuration, écrite d'avance, évite celle qu'il
        génère avec son bandeau, désactive le curseur matériel — invisible
        sur une carte virtio sans accélération —, lie Super+Entrée à kitty,
        puis lance hyprlock et l'unité wayvnc après avoir passé
        l'environnement Wayland au gestionnaire systemd de l'utilisateur.
        Hyprlang (.conf) ou Lua (.lua) selon _QEMU_HYPRLAND_LUA. hyprlock
        sans option : « --immediate » n'existe plus en 0.9.7.

        wayvnc : authentification PAM du compte (/etc/pam.d/wayvnc, écrit
        ici : Ubuntu et openSUSE n'en livrent pas, et celui d'Arch, en
        « nodelay », ne freine pas les essais), clé RSA-AES et certificat
        TLS pour les clients VeNCrypt, configuration en 0600. Aucun paquet
        ne livre d'unité utilisateur ; elle est écrite ici.

        `nix` : le service PAM, greetd et l'unité de wayvnc sont déclarés
        par le module NixOS, dont greetd lit la configuration dans le store
        et non dans /etc ; ni /etc ni l'unité ne s'écrivent ici, une unité
        du compte masquerait celle du module."""
        env = (
            "systemctl --user import-environment WAYLAND_DISPLAY "
            "XDG_RUNTIME_DIR HYPRLAND_INSTANCE_SIGNATURE && "
            "systemctl --user start wayvnc.service"
        )
        if (distro, version) in self._QEMU_HYPRLAND_LUA:
            nom = "hyprland.lua"
            corps = (
                'hl.on("hyprland.start", function ()\n'
                '    hl.exec_cmd("hyprlock")\n'
                f'    hl.exec_cmd("{env}")\n'
                "end)\n"
                "hl.config({\n"
                "    cursor = { no_hardware_cursors = true },\n"
                "    misc = { force_default_wallpaper = 0, "
                "disable_hyprland_logo = true, "
                "disable_splash_rendering = true },\n"
                "    ecosystem = { no_update_news = true, "
                "no_donation_nag = true },\n"
                "})\n"
                'hl.bind("SUPER + Return", hl.dsp.exec_cmd("kitty"))'
            )
        else:
            nom = "hyprland.conf"
            corps = (
                "exec-once = hyprlock\n"
                f"exec-once = {env}\n"
                "cursor {\n    no_hardware_cursors = true\n}\n"
                "misc {\n    disable_hyprland_logo = true\n"
                "    disable_splash_rendering = true\n}\n"
                "ecosystem {\n    no_update_news = true\n"
                "    no_donation_nag = true\n}\n"
                "$mod = SUPER\n"
                "bind = $mod, Return, exec, kitty\n"
                "bind = $mod SHIFT, E, exit,"
            )
        verrou = (
            "background {\n    color = rgb(30, 30, 46)\n}\n"
            "input-field {\n    size = 300, 50\n    position = 0, 0\n"
            "    halign = center\n    valign = center\n}"
        )
        w = "$HOME/.config/wayvnc"
        config = (
            "use_relative_paths=true\naddress=0.0.0.0\nport=5900\n"
            "enable_auth=true\nenable_pam=true\n"
            "rsa_private_key_file=rsa_key.pem\n"
            "certificate_file=tls_cert.pem\nprivate_key_file=tls_key.pem"
        )
        unite = (
            "[Unit]\nDescription=wayvnc VNC server for the Hyprland session\n"
            "After=graphical-session.target\n[Service]\n"
            "ExecStart=/usr/bin/wayvnc\nRestart=on-failure\nRestartSec=2"
        )
        pam = "auth    required pam_unix.so\naccount required pam_unix.so"
        gc = "/etc/greetd/config.toml"

        def cle(nom, valeur):
            """Expression sed qui rend la valeur de la clé `nom` d'un
            fichier TOML, captée par `valeur`."""
            blanc = "[[:space:]]*"
            return f"'s/^{blanc}{nom}{blanc}={blanc}{valeur}.*/\\1/p'"

        sed_user = cle("user", '"\\(.*\\)"')
        sed_vt = cle("vt", "\\([^[:space:]]*\\)")
        greetd = (
            "[terminal]\\nvt = %s\\n\\n[default_session]\\n"
            'command = \\"tuigreet --time --cmd %s\\"\\nuser = \\"%s\\"\\n\\n'
            '[initial_session]\\ncommand = \\"%s\\"\\nuser = \\"%s\\"\\n'
        )
        sans_cle = t("wayvnc keys not generated")
        return (
            f'mkdir -p "$HOME/.config/hypr" "{w}" "$HOME/.config/systemd/user"; '
            f'chmod 700 "{w}"; '
            + self._qemu_write_if_absent(f"$HOME/.config/hypr/{nom}", corps)
            + self._qemu_write_if_absent("$HOME/.config/hypr/hyprlock.conf", verrou)
            + (
                ""
                if nix
                else f"printf '%s\\n' {self._qemu_sh_lines(pam)} "
                "| sudo tee /etc/pam.d/wayvnc >/dev/null "
                f'|| echo "   ⚠ {t("wayvnc PAM service not written")}"; '
            )
            + f'{{ [ -f "{w}/rsa_key.pem" ] || ssh-keygen -q -m pem -t rsa '
            f'-N "" -f "{w}/rsa_key.pem"; }} && '
            f'{{ [ -f "{w}/tls_key.pem" ] || openssl req -x509 '
            f'-newkey rsa:3072 -nodes -keyout "{w}/tls_key.pem" '
            f'-out "{w}/tls_cert.pem" -days 3650 -subj "/CN=$(uname -n)" '
            ">/dev/null 2>&1; } "
            f'|| echo "   ⚠ {sans_cle}"; '
            + self._qemu_write_if_absent(f"{w}/config", config)
            + f'chmod 600 "{w}/config" "{w}/rsa_key.pem" "{w}/tls_key.pem" '
            "2>/dev/null || true; "
            + (
                ""
                if nix
                else self._qemu_write_if_absent(
                    "$HOME/.config/systemd/user/wayvnc.service", unite
                )
            )
            + (
                ""
                if nix
                else f"EL_GU=$(sed -n {sed_user} {gc} 2>/dev/null | sed -n 1p); "
                f"EL_VT=$(sed -n {sed_vt} {gc} 2>/dev/null | sed -n 1p); "
                f"if ! grep -q tuigreet {gc} 2>/dev/null; then "
                "EL_HS=start-hyprland; "
                "command -v start-hyprland >/dev/null 2>&1 || EL_HS=Hyprland; "
                f'printf "{greetd}" "${{EL_VT:-1}}" "$EL_HS" '
                '"${EL_GU:-greeter}" "$EL_HS" "$(id -un)" '
                f"| sudo tee {gc} >/dev/null "
                f'|| echo "   ⚠ {t("greetd not configured")}"; fi; '
            )
        )

    # ------------------------------------------------------------------ #
    # Outils de développement d'une VM graphique
    # ------------------------------------------------------------------ #
    # Chacun est une case à cocher, indépendante des autres, et chacun pèse sur
    # le disque — le plan l'annonce AVANT de déployer, sinon l'installation se
    # termine sur un disque plein après une heure d'attente.
    #
    # « disk_gb » compte le PIC, pas l'installé : l'archive téléchargée vit sur
    # le disque le temps de l'extraction. PyCharm, c'est 1,2 Go d'archive et
    # ~3 Go déplié ; Android Studio 1,5 Go et 3,5 Go, plus la place du premier
    # SDK que l'utilisateur téléchargera.
    #
    # « arches » n'est pas une précaution : Google ne publie Android Studio
    # QU'EN x86_64 (vérifié — toutes les variantes aarch64 de l'URL rendent 404,
    # et le product-info.json de l'archive ne déclare qu'une cible
    # « Linux/amd64 »). JetBrains, lui, publie bien une archive aarch64.
    _QEMU_VM_TOOLS = {
        "pycharm": {
            "label": "PyCharm",
            "help": (
                "JetBrains archive in /opt, launcher /usr/local/bin/pycharm",
                "the checkout as project, .idea written like pycharm_configure",
            ),
            "hint": "Python IDE, opens the ERPLibre checkout",
            "disk_gb": 5,
            "arches": ("amd64", "arm64"),
            "desktops": (),
            "needs_desktop": True,
            # L'archive JetBrains est liée dynamiquement : elle ne s'exécute pas
            # sur un système sans /lib64/ld-linux. Les quatre familles
            # impératives, donc, et pas « toutes ».
            "families": ("apt", "dnf", "pacman", "zypper"),
            "phase": "before",
        },
        "android": {
            "label": "Android Studio",
            "help": (
                "Android Studio in /opt, desktop launcher and studio command",
                "x86_64 only: Google publishes no other build",
            ),
            "hint": "ERPLibre mobile development (x86_64 only)",
            "disk_gb": 8,
            "arches": ("amd64",),
            "desktops": (),
            "needs_desktop": True,
            # Même raison que PyCharm : archive amont liée dynamiquement.
            "families": ("apt", "dnf", "pacman", "zypper"),
            "phase": "before",
        },
        "gnome_ext": {
            "label": "GNOME extensions",
            "help": (
                "the extension manager, plus the suggested extensions",
                "distribution packages installed without being enabled",
                "extensions named by UUID are enabled",
            ),
            "hint": "suggested extensions + extension manager",
            "disk_gb": 1,
            "arches": (),
            "desktops": ("gnome",),
            "needs_desktop": True,
            # Les paquets viennent des dépôts de la distribution, et le
            # gestionnaire d'extensions n'existe qu'à travers eux.
            "families": ("apt", "dnf", "pacman", "zypper"),
            "phase": "before",
        },
        # ERPLibre Home, deux niveaux posés par
        # script/install/install_erplibre_home.sh, seule autorité de cette
        # installation — la même commande sert les cases, le profil « sans
        # Odoo », les entrées locales de TODO et le test long.
        # « erplibre_home » pose la base : l'extension GNOME, ses schémas et
        # ses traductions, activée. « erplibre_home_streamdeck » lance
        # --stream-deck : la base au besoin, puis les paquets USB, la règle
        # udev, le programme du deck amené par repo sync et .venv.streamdeck.
        # Les deux passent d'abord .venv.erplibre, qui porte repo, quand il
        # manque.
        #
        # « desktops » les borne à GNOME : l'extension déclare GNOME Shell 45
        # à 51, et l'installateur rend 2 là où gnome-shell manque. « arches »
        # les borne à amd64, seule architecture que la matrice de validation
        # couvre. « families » : les quatre gestionnaires dont l'installateur
        # porte la table de paquets.
        #
        # Disque : la base ne pose que glib, gettext et les traductions ; le
        # niveau Stream Deck y ajoute le venv (opencv-python en roue
        # manylinux, Pillow), hidapi, libusb et wmctrl.
        #
        # APRÈS l'installation : l'installateur vit dans le dépôt. Non
        # gardés, liés par « && » : une VM qui devait recevoir ERPLibre Home
        # et ne l'a pas reçu est rouge.
        "erplibre_home": {
            "label": "ERPLibre Home",
            "help": (
                "script/install/install_erplibre_home.sh in the VM's checkout",
                "extension, schemas and translations, extension enabled",
                "log out and back in to load the extension",
            ),
            "hint": "GNOME extension, no Stream Deck",
            "disk_gb": 1,
            "arches": ("amd64",),
            "desktops": ("gnome",),
            "needs_desktop": True,
            "families": ("apt", "dnf", "pacman", "zypper"),
            "phase": "after",
        },
        "erplibre_home_streamdeck": {
            "label": "ERPLibre Home Stream Deck",
            "help": (
                "script/install/install_erplibre_home.sh --stream-deck"
                " --autostart in the VM's checkout",
                "ERPLibre Home, plus USB packages, udev rule, deck program,"
                " .venv.streamdeck",
                "log out and back in to load the extension",
            ),
            "hint": "deck controller, games, GNOME extension",
            "disk_gb": 2,
            "arches": ("amd64",),
            "desktops": ("gnome",),
            "needs_desktop": True,
            "families": ("apt", "dnf", "pacman", "zypper"),
            "phase": "after",
        },
        # Le seul outil qui ne demande PAS de bureau : il compile, il n'affiche
        # rien. Une VM serveur le prend, une VM graphique aussi — et sur
        # celle-ci le SDK est partagé avec Android Studio plutôt que doublé.
        #
        # « families » le borne à apt, et ce n'est pas un choix : l'installateur
        # du dépôt mobile, install-android.sh, commence par
        # « sudo apt install openjdk-17-jdk ». Ailleurs il s'arrête là. Lever
        # cette limite se fait dans CE script-là, pas ici.
        #
        # « distros_excluded » écarte Debian dans la famille : les noms de JDK
        # sont ceux d'Ubuntu. Debian 12 n'a pas openjdk-21-jdk, que le
        # prérequis du SDK installe, ni en principal ni en rétroportages ;
        # Debian 13 n'a plus openjdk-17-jdk, qu'exige install-android.sh.
        #
        # Disque : ~1,5 Go de SDK et plateformes, ~2,5 Go de NDK, whisper.cpp
        # et sentencepiece clonés, node_modules, et les artefacts Gradle.
        "mobile": {
            "label": "ERPLibre mobile (build)",
            "help": (
                "Android SDK, then the debug APK and the Vitest run",
                "a failed build marks the VM as failed",
            ),
            "hint": "APK debug + Vitest, validates the VM",
            "disk_gb": 12,
            "arches": ("amd64",),
            "desktops": (),
            "needs_desktop": False,
            "families": ("apt",),
            "distros_excluded": ("debian",),
            # APRÈS l'installation : le build a besoin du dépôt mobile, que le
            # manifeste ajoute, et du venv d'outils pour le synchroniser.
            "phase": "after",
        },
        # Forgejo est un SERVICE, pas un outil de bureau : une VM serveur le
        # prend aussi bien qu'une VM graphique. Son binaire est STATIQUE — le
        # même fichier sur apt, dnf, pacman et zypper — donc aucune famille de
        # paquets n'est exclue, et c'est ce qui le rend portable sur toutes les
        # plateformes ERPLibre sans une branche par distribution.
        #
        # Les architectures, elles, sont bornées par l'amont : Forgejo publie
        # amd64, arm64 et arm-6, et RIEN pour s390x. Sur celle-là il faudrait le
        # bâtir en Go ; la case se grise plutôt que de poser un binaire qui ne
        # s'exécute pas.
        #
        # Disque : ~115 Mo de binaire (34 Mo téléchargés en .xz), la base SQLite
        # et les dépôts que l'utilisateur y poussera.
        "forgejo": {
            "label": "Forgejo (git forge)",
            "help": (
                "git forge on port 3000, SQLite database",
                "system account, systemd service, admin account",
                "posed by script/forgejo/install_forgejo.sh",
            ),
            "hint": "self-hosted git forge on :3000, SQLite",
            "disk_gb": 2,
            "arches": ("amd64", "arm64"),
            "desktops": (),
            "needs_desktop": False,
            # Binaire statique, mais son installateur écrit dans /usr/local,
            # crée un compte système et pose une unité systemd à la main :
            # rien de tout cela n'a de sens sur un système déclaratif.
            "families": ("apt", "dnf", "pacman", "zypper"),
            # APRÈS l'installation : le script vit dans le dépôt, donc après le
            # clone. Rien d'autre ne l'y oblige — Forgejo ne dépend ni du venv
            # ni d'Odoo.
            "phase": "after",
        },
        # Ni bureau ni famille de paquets : l'essentiel vient d'installateurs
        # amont, qu'aucun dépôt de distribution ne porte, et les trois outils
        # de terminal (tig, htop, vim) existent sous le même nom dans les
        # quatre. Une VM serveur le prend donc aussi bien qu'une VM graphique
        # — c'est en SSH qu'on s'en sert.
        #
        # L'outil travaille en DEUX temps : les installations avant le clone,
        # puis ce qui a besoin du dépôt — hooks git et commandes Claude. La
        # phase déclarée ici est la première ; la seconde est un complément
        # gardé, ajouté par _qemu_after_remote_cmd.
        #
        # Disque : les binaires sont petits (rtk et starship sont statiques,
        # l'agent est un bundle node) ; la marge couvre leurs caches.
        "aidev": {
            "label": "AI coding tools",
            "help": (
                "tig, htop and vim",
                "rtk, plus its global auto-rewrite hook",
                "starship, hooked into ~/.bashrc",
                "the chosen agent: Claude Code or opencode",
                "git: merge.conflictStyle zdiff3, core.editor vim if unset",
                "git hooks of the checkout: commit-msg, pre-commit",
                "the Claude commands: /commit, /git_prepare_merge, /todo_*",
                "source .venv.erplibre/bin/activate in the shell history",
            ),
            "hint": "rtk, starship, one agent, git and Claude ready",
            "disk_gb": 2,
            "arches": (),
            "desktops": (),
            "needs_desktop": False,
            # Trois installateurs « curl | sh » qui posent des binaires liés
            # dynamiquement, et des paquets par le gestionnaire du
            # système : aucun des deux gestes n'existe sur NixOS.
            "families": ("apt", "dnf", "pacman", "zypper"),
            # AVANT le clone : chaque outil s'y garde lui-même, et aucun ne
            # doit faire échouer l'installation d'ERPLibre pour un curl qui
            # ne répond pas.
            "phase": "before",
        },
        # Nix sur une distribution qui n'est pas NixOS : le gestionnaire de
        # paquets seul, posé à côté de celui du système, et l'installateur
        # qui s'en sert pour porter NixOS sur une AUTRE machine, jointe par
        # SSH — un serveur loué, une VM du parc, une carte ARM.
        #
        # « families » exclut « nix » et ce n'est pas un oubli : sur NixOS,
        # nix EST le système. L'option n'y aurait rien à poser.
        #
        # Disque : le store porte la fermeture d'un système NixOS complet et
        # le noyau kexec qui le démarre à distance.
        "nixanywhere": {
            "label": "nix + nixos-anywhere",
            "help": (
                "the official multi-user installer, nix as a daemon",
                "experimental-features: nix-command and flakes",
                "nixos-anywhere, by nix profile install",
                "it installs NixOS on any machine reachable over SSH",
            ),
            "hint": ("nix, flakes, and nixos-anywhere to install NixOS elsewhere"),
            "disk_gb": 8,
            # L'amont bâtit ce qu'on lui demande plutôt que de servir un
            # binaire : les deux architectures que nix supporte pleinement.
            "arches": ("amd64", "arm64"),
            "desktops": (),
            "needs_desktop": False,
            "families": ("apt", "dnf", "pacman", "zypper"),
            # AVANT le clone, comme les autres poses amont : l'outil se garde
            # lui-même et ne fait échouer ni les autres ni ERPLibre.
            "phase": "before",
        },
        # L'émulateur n'a pas besoin de bureau DANS la VM : il s'affiche sur
        # l'écran de qui s'y connecte, par « ssh -X ». Il a besoin, lui, de KVM
        # dans la VM — donc de virtualisation imbriquée sur l'hôte, ce que le
        # bloc vérifie et annonce plutôt que de laisser découvrir.
        #
        # Disque : ~1,5 Go d'image système, ~2 Go de données d'AVD, plus
        # l'émulateur lui-même.
        "avd": {
            "label": "Android emulator (Pixel)",
            "help": (
                "Android SDK, then a Pixel AVD named erplibre",
                "software rendering: it opens over ssh -X",
                "needs nested virtualization on the host",
            ),
            "hint": "AVD viewable over ssh -X",
            "disk_gb": 6,
            "arches": ("amd64",),
            "desktops": (),
            "needs_desktop": False,
            "families": ("apt",),
            # Même SDK et même JDK que la compilation mobile : mêmes
            # distributions écartées.
            "distros_excluded": ("debian",),
            "phase": "after",
        },
    }

    # Famille de paquets de chaque distribution, pour borner un outil à ce qui
    # sait l'installer.
    _QEMU_DISTRO_FAMILY = {
        "ubuntu": "apt",
        "debian": "apt",
        "fedora": "dnf",
        "almalinux": "dnf",
        "rocky": "dnf",
        "opensuse": "zypper",
        "arch": "pacman",
        "nixos": "nix",
    }

    def _qemu_guest_context(self):
        """Ce que les DEUX écrans de déploiement doivent savoir du système
        invité : type de VM, magasin d'applications, outils, fuseaux, Python.

        Une seule méthode et non deux blocs jumeaux dans les constructeurs de
        contexte : c'est en n'en remplissant qu'un que l'écran Proxmox avait
        perdu la moitié des réglages. Rien ici ne parle d'hyperviseur — c'est
        exactement ce qui rend le bloc commun."""
        outils = self._QEMU_VM_TOOLS
        return {
            "desktops": [(k, v["label"]) for k, v in self._QEMU_DESKTOP.items()],
            # {distribution: {version: [clé de saveur]}} : les saveurs que la
            # commande distante sait installer sur chaque version. Un couple
            # absent n'en reçoit aucune.
            "desktops_by_release": self._qemu_desktops_by_release(),
            "desktop_suffixes": self._qemu_desktop_suffixes(),
            "desktop_disk_gb": self.QEMU_DESKTOP_EXTRA_DISK_GB,
            "desktop_min_ram_mb": self.QEMU_DESKTOP_MIN_RAM_MB,
            "app_stores": [(k, t(lbl)) for k, lbl in self.QEMU_APP_STORES],
            "snap_distros": self.QEMU_SNAP_DISTROS,
            "timezone": self._qemu_host_timezone(),
            "timezones": self._qemu_timezone_choices(self._qemu_host_timezone()),
            "mise_arches": self.QEMU_MISE_ARCHES,
            "vm_tools": self._qemu_vm_tool_choices(),
            "vm_tool_disk": {k: v["disk_gb"] for k, v in outils.items()},
            # Ce que l'aide « ? » du formulaire affiche, outil par outil :
            # une case cochée engage parfois huit poses, et son libellé n'en
            # nomme que trois.
            "vm_tool_help": {
                k: tuple(t(x) for x in v.get("help", ())) for k, v in outils.items()
            },
            "vm_tool_arches": {k: v["arches"] for k, v in outils.items()},
            "vm_tool_desktops": {k: v["desktops"] for k, v in outils.items()},
            # « after » = l'outil vit DANS le dépôt ERPLibre (compilation
            # mobile, AVD, script Forgejo) : sans installation, il n'existe
            # pas, et la commande distante le saute en le nommant.
            "vm_tool_phases": {k: v.get("phase", "before") for k, v in outils.items()},
            "vm_tool_needs_desktop": {k: v["needs_desktop"] for k, v in outils.items()},
            "vm_tool_families": {k: v["families"] for k, v in outils.items()},
            "vm_tool_distros_excluded": {
                k: v.get("distros_excluded", ()) for k, v in outils.items()
            },
            "distro_family": dict(self._QEMU_DISTRO_FAMILY),
            # Le mot de passe du compte de la VM quitte l'écran par ce rappel,
            # jamais par la spec : il le pose en mémoire de CE processus.
            "vm_secret_sink": self._qemu_set_vm_secret,
            "defaults": {
                "install": True,
                "add_ssh_config": True,
                "monitor": True,
                "prod": False,
                # L'identité git que la VM reçoit AUJOURD'HUI, celle de
                # l'hôte : les champs la montrent plutôt que de s'ouvrir
                # vides, ce qui la ferait croire absente. Les laisser vides
                # garde ce comportement, les modifier le remplace.
                "ai_agent": dev_tools.AGENT_DEFAUT,
                "git_name": self._qemu_host_git("user.name"),
                "git_email": self._qemu_host_git("user.email"),
            },
        }

    def _qemu_host_git(self, cle):
        """Valeur globale « git config » de l'hôte, ou ''.

        Passe par deploy_qemu, seule autorité sur cette lecture : git accepte
        DEUX emplacements pour sa configuration globale et le script sait
        lequel interroger. Sans module importable on ne devine pas — un champ
        vide reprend l'identité de l'hôte au déploiement, ce qui est déjà le
        comportement par défaut.
        """
        try:
            mod = self._qemu_import_module()
            return mod._git_global(cle, mod.invoking_home()) or ""
        except Exception:
            return ""

    @classmethod
    def _qemu_vm_tool_choices(cls):
        """[(clé, libellé, indice)] pour le formulaire et l'invite en ligne."""
        return [
            (key, t(spec["label"]), t(spec["hint"]))
            for key, spec in cls._QEMU_VM_TOOLS.items()
        ]

    @classmethod
    def _qemu_tools_for(cls, tools, arch, desktop, distro="", phase=""):
        """Outils RÉELLEMENT applicables à cette VM.

        Un outil demandé pour tout le parc ne convient pas forcément à chaque
        machine : Android Studio n'existe qu'en x86_64, les extensions GNOME
        n'ont pas de sens sous Cinnamon, et la compilation mobile ne sait
        s'installer que sur les distributions apt, Debian exceptée
        (« distros_excluded »). Filtrer ici plutôt que dans
        la commande distante évite d'annoncer une installation qui ne se fera
        pas.

        `phase` restreint au moment d'exécution : « before » avant le clone,
        « after » après l'installation. Vide, les deux sont rendus."""
        out = []
        for key in tools or ():
            spec = cls._QEMU_VM_TOOLS.get(key)
            if not spec:
                continue
            if spec["needs_desktop"] and not desktop:
                continue
            if spec["arches"] and arch not in spec["arches"]:
                continue
            if spec["desktops"] and desktop not in spec["desktops"]:
                continue
            family = cls._QEMU_DISTRO_FAMILY.get(distro, "")
            if spec["families"] and distro and family not in spec["families"]:
                continue
            if distro and distro in spec.get("distros_excluded", ()):
                continue
            if phase and spec["phase"] != phase:
                continue
            out.append(key)
        return out

    @classmethod
    def _qemu_tools_disk_gb(cls, tools, arch, desktop, distro=""):
        """Go à ajouter au disque pour les outils applicables à cette VM."""
        return sum(
            cls._QEMU_VM_TOOLS[k]["disk_gb"]
            for k in cls._qemu_tools_for(tools, arch, desktop, distro)
        )

    # Archive officielle JetBrains, et non un paquet de distribution : aucun ne
    # couvre les quatre gestionnaires (Arch l'a dans extra, Debian et Ubuntu ne
    # l'ont qu'en snap — coupé ici —, Fedora et openSUSE pas du tout).
    #
    # La ligne COMMUNITY, et non le produit unifié.
    # « code=PCC&latest » sert le build unifié, qui
    # s'arrête sur sa licence — son journal dit « NoValidIdeLicense » puis
    # « Get licenses: request requires authentication », et le projet ne
    # s'ouvre jamais. Aucune ouverture, donc aucun .idea, donc rien à
    # configurer ensuite. Community ne demande aucun compte, et elle reste
    # publiée et corrigée.
    #
    # Aucun numéro figé ici : on prend la plus récente archive
    # « pycharm-community- » du flux officiel des versions, pour
    # l'architecture de la VM.
    _QEMU_PYCHARM_FEED = (
        "https://data.services.jetbrains.com/products/releases?code=PCC&type=release"
    )

    # Repli quand le flux est injoignable : la redirection « dernière version ».
    # Elle sert le build unifié, donc on le DIT — l'utilisateur devra ouvrir un
    # compte JetBrains, et mieux vaut l'apprendre dans le journal qu'au premier
    # lancement.
    _QEMU_PYCHARM_URL = (
        "https://download.jetbrains.com/product?code=PCC&latest&distribution="
    )

    # Android Studio n'a PAS d'URL « latest » : le répertoire de version
    # (2026.1.3.8) et le nom de fichier (quail3-patch1) sont deux jetons
    # INDÉPENDANTS, l'un ne se déduit pas de l'autre, et le flux updates.xml de
    # Google ne publie ni l'un ni l'autre. On lit donc l'URL sur la page
    # officielle, qui la porte en clair, et on retombe sur celle-ci si la page
    # change de forme. Ce repli est une URL figée : elle vieillit.
    _QEMU_ANDROID_URL = (
        "https://dl.google.com/dl/android/studio/ide-zips/2026.1.3.8/"
        "android-studio-quail3-patch1-linux.tar.gz"
    )

    _QEMU_ANDROID_PAGE = "https://developer.android.com/studio"

    @staticmethod
    def _qemu_desktop_entry_cmd(name, label, exec_cmd, icon, categories):
        """Écrit un lanceur .desktop. Sans lui, un outil déplié dans /opt
        n'existe pas pour le bureau : il ne se lance qu'en tapant son chemin.
        """
        return (
            f"sudo tee /usr/share/applications/{name}.desktop >/dev/null <<DESK\n"
            "[Desktop Entry]\n"
            "Type=Application\n"
            "Version=1.0\n"
            f"Name={label}\n"
            f"Exec={exec_cmd}\n"
            f"Icon={icon}\n"
            "Terminal=false\n"
            f"Categories={categories}\n"
            "StartupNotify=true\n"
            "DESK\n"
        )

    def _qemu_jetbrains_launcher_cmd(self, root, link, alias=""):
        """Lien vers le lanceur de l'archive, quel que soit son nom.

        JetBrains a renommé « bin/pycharm.sh » en « bin/pycharm » (et
        « studio.sh » en « studio ») : les deux existent selon la version, on
        prend celui qui est là.

        `alias` : un second nom pour la même commande. L'archive d'Android
        Studio n'installe que « studio », mais personne ne tape « studio » —
        on cherche « android-studio », on ne trouve rien, et on conclut que
        l'installation a échoué alors qu'elle est bien là. Vécu."""
        return (
            f"b=$(ls {root}/bin/{link}.sh {root}/bin/{link} 2>/dev/null "
            "| head -1); "
            f'[ -n "$b" ] && sudo ln -sf "$b" /usr/local/bin/{link}; '
            + (
                f'[ -n "$b" ] && sudo ln -sf "$b" /usr/local/bin/{alias}; '
                if alias
                else ""
            )
        )

    def _qemu_pycharm_remote_cmd(self, prod=False):
        """Installe PyCharm et lui donne le dépôt ERPLibre comme projet.

        « Configuré sur git/erplibre » veut dire deux choses, et les deux sont
        faites ici : le lanceur du bureau OUVRE ce dépôt, et
        pycharm_configuration.py y écrit le .idea/ du projet (interpréteur,
        configurations d'exécution, dossiers exclus) — la même chose que
        « make pycharm_configure », mais avec le python du venv d'outils, seul à
        disposer de xmltodict.

        Tout le bloc est gardé : un IDE qui ne s'installe pas ne doit pas faire
        échouer l'installation d'ERPLibre, qui elle a duré une heure."""
        el_dir = self._qemu_install_dir(prod)
        # Hors de la f-string : une expression sur deux lignes dans ses
        # accolades ne parse qu'à partir de 3.12 (PEP 701).
        idea_note = t(
            "open the project once and close PyCharm; the .idea "
            "it writes is what the install configures"
        )
        return (
            f'echo "== {t("Installing PyCharm (long)")} =="; '
            "{ "
            'case "$(uname -m)" in x86_64) jb=linux;; '
            'aarch64|arm64) jb=linuxARM64;; *) jb="";; esac; '
            # if/else et non « || { …; false; } » : dans un groupe, un échec
            # n'interrompt PAS la suite (set -e est suspendu à gauche d'un
            # « && »), et l'architecture non servie partait quand même
            # télécharger une URL sans valeur de distribution.
            'if [ -z "$jb" ]; then '
            f'echo "   {t("no JetBrains build for")} $(uname -m)"; false; '
            "else "
            # Déjà posé ? On ne retélécharge pas. Rejouer une
            # installation est le cas NORMAL — une qui est morte, un outil
            # ajouté après coup — et le téléchargement en est la partie
            # longue : mesuré, ~5 min pour Android Studio, autant pour
            # PyCharm. Le reste de l'étape (lanceur, alias, raccourci)
            # rejoue de toute façon, lui est idempotent et bon marché.
            "if [ -x /opt/pycharm/bin/pycharm.sh ]; then "
            f'echo "   {t("already there, download skipped")}"; '
            "else "
            # /var/tmp et non /tmp : sur Fedora et dérivés /tmp est un tmpfs, en
            # RAM — 1,2 Go d'archive y tueraient une VM de 3 Go.
            # Le flux dit quelle archive Community prendre pour cette
            # architecture. En python plutôt qu'en shell : il fait la requête,
            # lit le JSON et rend une ligne — sans jq, absent des images cloud.
            "url=$(python3 - \"$jb\" <<'ELPYJB'\n"
            "import json, sys, urllib.request\n"
            "key = sys.argv[1]\n"
            "try:\n"
            f'    with urllib.request.urlopen("{self._QEMU_PYCHARM_FEED}",\n'
            "                                 timeout=30) as fh:\n"
            "        data = json.load(fh)\n"
            "except Exception:\n"
            "    sys.exit(0)\n"
            'for rel in data.get("PCC", []):\n'
            '    link = (rel.get("downloads") or {}).get(key, {}).get("link", "")\n'
            '    if "pycharm-community-" in link:\n'
            "        print(link)\n"
            "        break\n"
            "ELPYJB\n"
            "); "
            'if [ -z "$url" ]; then '
            f'url="{self._QEMU_PYCHARM_URL}$jb"; '
            f'echo "   {t("release feed unreachable: unified build, it will ask for a JetBrains account")}"; '
            "fi; "
            "tmp=$(mktemp -p /var/tmp pycharm-XXXX.tar.gz) && "
            'curl -fsSL "$url" -o "$tmp" && '
            "sudo mkdir -p /opt/pycharm && "
            'sudo tar -xzf "$tmp" -C /opt/pycharm --strip-components=1; '
            'rc=$?; rm -f "$tmp"; [ $rc -eq 0 ]; fi; fi; } && { '
            + self._qemu_jetbrains_launcher_cmd("/opt/pycharm", "pycharm")
            + self._qemu_desktop_entry_cmd(
                "pycharm",
                "PyCharm (ERPLibre)",
                f"/usr/local/bin/pycharm {el_dir}",
                "/opt/pycharm/bin/pycharm.svg",
                "Development;IDE;",
            )
            # AUCUN appel à pycharm_configuration.py ici : l'installation
            # ERPLibre le fait déjà. update_env_version.pycharm_update() teste
            # « os.path.exists('.idea') » puis lance le script — une seule
            # autorité, et elle sait se taire quand le projet n'existe pas
            # encore. Doubler l'appel ne configurait rien de plus : ça écrivait
            # « Missing ./.idea path » dans le journal d'une VM neuve, où
            # PyCharm n'a évidemment jamais ouvert le dépôt.
            + f'echo "   {t("PyCharm installed:")} /opt/pycharm '
            f'({t("command")} pycharm, {t("project")} {el_dir})"; '
            f'echo "   {idea_note}"; '
            f'}} || echo "   ⚠ {t("PyCharm not installed (see above)")}"; '
        )

    # Serveur X virtuel, par gestionnaire de paquets. Les noms ne se
    # ressemblent pas d'une famille à l'autre — relevés dans chaque dépôt, pas
    # devinés.
    _QEMU_XVFB_PKG = {
        "apt": "xvfb",
        "dnf": "xorg-x11-server-Xvfb",
        "zypper": "xorg-x11-server-Xvfb",
        "pacman": "xorg-server-xvfb",
    }

    # Attente maximale du .idea, en tours de 5 s — cinq minutes. Mesuré sur une
    # VM Ubuntu 26.04 à 16 Go : le projet est écrit en 195 s, indexation du
    # dépôt en cours. On n'attend donc PAS la fin de cette indexation, qui dure
    # bien plus et dont personne n'a besoin ici : pycharm_configuration.py ne
    # réclame que le .iml et misc.xml.
    _QEMU_PYCHARM_OPEN_TRIES = 60

    def _qemu_pkg_install_cmd(self, paquets, quiet=True):
        """Pose des paquets avec le gestionnaire de paquets présent dans la VM.

        `paquets` : une chaîne (ou une suite) quand le nom vaut pour les quatre
        familles, ou {apt, dnf, zypper, pacman} quand il diverge de l'une à
        l'autre. `quiet` renvoie la sortie au néant, pour ce qui n'a rien à
        raconter.

        Chaque branche rend 0, y compris celle qui échoue : les appelants
        posent du CONFORT — un serveur X sans écran, des outils de terminal —
        et aucun ne doit emporter l'installation d'ERPLibre. Le bloc rend 0
        aussi sur une machine qui n'a aucun des quatre gestionnaires, ce qui
        laisse « set -e » tranquille.
        """
        if isinstance(paquets, dict):
            noms = paquets
        else:
            liste = paquets if isinstance(paquets, str) else " ".join(paquets)
            noms = dict.fromkeys(("apt", "dnf", "zypper", "pacman"), liste)
        muet = " >/dev/null 2>&1" if quiet else ""
        return (
            "if command -v apt-get >/dev/null 2>&1; then "
            "sudo DEBIAN_FRONTEND=noninteractive apt-get "
            f"-o DPkg::Lock::Timeout=600 install -y {noms['apt']}"
            f"{muet} || true; "
            "elif command -v dnf >/dev/null 2>&1; then "
            f"sudo dnf install -y {noms['dnf']}{muet} || true; "
            "elif command -v zypper >/dev/null 2>&1; then "
            "sudo zypper --non-interactive install --auto-agree-with-licenses "
            f"{noms['zypper']}{muet} || true; "
            "elif command -v pacman >/dev/null 2>&1; then "
            f"sudo pacman -S --needed --noconfirm {noms['pacman']}"
            f"{muet} || true; fi; "
        )

    def _qemu_xvfb_install_cmd(self):
        """Pose Xvfb avec le gestionnaire de paquets présent, sans bruit."""
        return self._qemu_pkg_install_cmd(self._QEMU_XVFB_PKG)

    def _qemu_pycharm_project_cmd(self, prod=False):
        """Crée le .idea/ du dépôt en ouvrant PyCharm une fois, sans écran.

        C'est PyCharm, et lui seul, qui écrit ce répertoire : ni le dépôt ni
        pycharm_configuration.py ne savent le fabriquer — ce dernier exige un
        .iml puis un misc.xml, et s'arrête sinon. Sans cette ouverture, l'étape
        pycharm_update() de l'installation ne trouve rien à configurer.

        Xvfb parce que l'IDE réclame un affichage, même pour ouvrir un projet
        et s'arrêter. Il tourne DANS la VM : l'hôte qui orchestre n'a besoin
        d'aucune bibliothèque graphique, et rien ne transite par « ssh -X ».

        TROIS fenêtres bloqueraient une session où personne ne peut cliquer, et
        chacune a été rencontrée avant d'être écartée : politique de
        confidentialité, partage de données, et surtout « faites-vous confiance
        à ce projet ? ». C'est celle-là qui figeait tout — le journal s'arrêtait
        1,3 s après le démarrage, sans jamais ouvrir le projet, et il a fallu
        « idea.trust.all.projects » pour le débloquer. Le consentement, lui, est
        écrit REFUSÉ : aucune statistique ne part.

        Mesuré sur une VM Ubuntu 26.04 à 16 Go : .idea complet en 195 s, et
        pycharm_configuration.py écrit ensuite ses exclusions dans le .iml.

        Tout est gardé. Sans Xvfb, sans PyCharm, ou sans .idea au bout du
        délai, on le dit et l'installation continue : elle n'en dépend pas,
        elle en profite seulement.
        """
        el_dir = self._qemu_install_dir(prod)
        return (
            f'echo "== {t("Creating the PyCharm project (first open)")} =="; '
            "{ if ! command -v pycharm >/dev/null 2>&1; then "
            f'echo "   {t("PyCharm missing, step skipped")}"; false; '
            "else "
            "command -v xvfb-run >/dev/null 2>&1 || { "
            + self._qemu_xvfb_install_cmd()
            + "}; "
            "if ! command -v xvfb-run >/dev/null 2>&1; then "
            f'echo "   {t("no Xvfb here, open PyCharm by hand")}"; false; '
            "else "
            # Réponses aux fenêtres de première ouverture. En python plutôt
            # qu'en shell : l'horodatage en millisecondes et le « <!--…--> » de
            # la propriété se passeraient mal de guillemets imbriqués.
            "python3 - <<'ELPYC' || true\n"
            "import pathlib, time\n"
            "h = pathlib.Path.home()\n"
            'c = h / ".local/share/JetBrains/consentOptions"\n'
            "c.mkdir(parents=True, exist_ok=True)\n"
            '(c / "accepted").write_text(\n'
            '    "rsch.send.usage.stat:1.1:0:%d\\n" % (time.time() * 1000)\n'
            ")\n"
            '(h / ".pycharm-headless.vmoptions").write_text(\n'
            '    "-Djb.privacy.policy.text=<!--999.999-->\\n"\n'
            '    "-Djb.consents.confirmation.enabled=false\\n"\n'
            '    "-Didea.trust.all.projects=true\\n"\n'
            '    "-Didea.suppress.statistics.report=true\\n"\n'
            ")\n"
            "ELPYC\n"
            # « setsid » donne au tout son PROPRE groupe de processus, et
            # c'est le groupe qu'on tuera. Sans lui, « $!  » est le PID de
            # xvfb-run — un script — et le tuer n'atteint ni PyCharm, ni Xvfb,
            # ni les cef_server qu'il a lancés. Mesuré sur
            # erplibre-ubuntu-2604-gnome : PyCharm tournait encore 45 minutes
            # plus tard avec 1,9 Go, et la compilation de l'APK qui suivait
            # s'est fait tuer par le noyau, faute de mémoire.
            # Les watches inotify AVANT d'ouvrir : le dépôt mobile pose
            # 123 000 fichiers d'assets, et la limite par défaut est dépassée
            # dès l'analyse — « inotify_add_watch(...): No space left on
            # device », puis « watch root cannot be watched: -2 », puis aucun
            # .idea écrit. Mesuré sur erplibre-ubuntu-2604-gnome, deux fois.
            # 524288 est la valeur que JetBrains documente lui-même.
            "cur=$(cat /proc/sys/fs/inotify/max_user_watches 2>/dev/null "
            '|| echo 0); if [ "$cur" -lt 524288 ] 2>/dev/null; then '
            'echo "fs.inotify.max_user_watches=524288" '
            "| sudo tee /etc/sysctl.d/60-erplibre-inotify.conf >/dev/null && "
            "sudo sysctl -q -p /etc/sysctl.d/60-erplibre-inotify.conf "
            f'2>/dev/null; echo "   {t("inotify watches raised for the IDE")}"; '
            "fi; "
            # DEUX tentatives, et c'est mesuré : la première ouverture d'un
            # dépôt neuf indexe 212 000 fichiers, plante son configurateur
            # d'interpréteur (« PythonSdkConfigurator - homeDir is null ») et
            # n'écrit AUCUN .idea, même au bout de cinq minutes. La seconde, sur
            # les caches que la première a laissés, l'écrit en 25 secondes —
            # constaté sur deux VM différentes.
            ": > /tmp/pycharm-first-run.log; "
            "for attempt in 1 2; do "
            'PYCHARM_VM_OPTIONS="$HOME/.pycharm-headless.vmoptions" '
            f"setsid xvfb-run -a pycharm {el_dir} "
            ">> /tmp/pycharm-first-run.log 2>&1 & "
            "pid=$!; ok=0; "
            f"for i in $(seq 1 {self._QEMU_PYCHARM_OPEN_TRIES}); do "
            f"if ls {el_dir}/.idea/*.iml >/dev/null 2>&1 && "
            f"[ -f {el_dir}/.idea/misc.xml ]; then ok=1; break; fi; "
            "sleep 5; done; "
            # Cinq secondes de plus : les fichiers apparaissent PENDANT leur
            # écriture, et un TERM à l'instant où misc.xml naît le tronquerait.
            "sleep 5; kill -TERM -$pid 2>/dev/null || "
            "kill -TERM $pid 2>/dev/null; "
            "for i in $(seq 1 12); do kill -0 -$pid 2>/dev/null || break; "
            "sleep 5; done; kill -KILL -$pid 2>/dev/null; "
            # Filet, et il a sa raison d'être : ce qui survit ici mange la
            # mémoire de TOUTES les étapes suivantes.
            #
            # Par NOM de processus (« -x »), jamais par ligne de commande. Un
            # « pkill -f /opt/pycharm » attrape aussi le ssh QUI PORTE cette
            # installation — sa ligne de commande contient le script entier,
            # donc ce chemin. Vécu : une installation est morte en silence, sa
            # session ssh emportée, 48 minutes perdues. Mesuré ensuite : par
            # nom, 3 processus réels attrapés et 0 faux ; par ligne de commande,
            # 4 dont le ssh. Les noms sont ceux relevés dans la VM — pycharm,
            # Xvfb, fsnotifier, cef_server — et « -u » borne au compte courant.
            #
            # « pgrep -c » IMPRIME 0 et rend 1 quand il ne trouve rien : un
            # « || echo 0 » donnerait « 0\n0 », qui n'est pas « 0 ». « wc -l »
            # rend un seul nombre et un code 0.
            'left=$(pgrep -u "$(id -u)" -x '
            '"pycharm|cef_server|fsnotifier|Xvfb" 2>/dev/null | wc -l); '
            '[ "$left" = 0 ] || { '
            f'echo "   {t("closing what survived the first open:")} $left"; '
            'pkill -u "$(id -u)" -x '
            '"pycharm|cef_server|fsnotifier|Xvfb" 2>/dev/null; sleep 2; }; '
            '[ "$ok" = 1 ] && break; '
            f'echo "   {t("no project yet, second try on the warm caches")}"; '
            "done; "
            '[ "$ok" = 1 ]; fi; fi; } && '
            f'echo "   {t("project created, the install will configure it")}" '
            f'|| echo "   ⚠ {t("no .idea: open PyCharm once, then")} '
            'make pycharm_configure"; '
        )

    def _qemu_android_studio_remote_cmd(self):
        """Installe Android Studio, pour le développement mobile ERPLibre.

        L'émulateur, lui, exige KVM DANS la VM, donc la virtualisation
        imbriquée : on le dit plutôt que de laisser découvrir l'échec au premier
        lancement. Compiler et déployer sur un appareil réel par adb n'en
        dépendent pas."""
        return (
            f'echo "== {t("Installing Android Studio (long)")} =="; '
            "{ "
            'if [ "$(uname -m)" != x86_64 ]; then '
            f'echo "   {t("Android Studio: Google publishes x86_64 only")}"; '
            "false; "
            "else "
            # Déjà posé ? On ne retélécharge pas. Rejouer une
            # installation est le cas NORMAL — une qui est morte, un outil
            # ajouté après coup — et le téléchargement en est la partie
            # longue : mesuré, ~5 min pour Android Studio, autant pour
            # PyCharm. Le reste de l'étape (lanceur, alias, raccourci)
            # rejoue de toute façon, lui est idempotent et bon marché.
            "if [ -x /opt/android-studio/bin/studio ]; then "
            f'echo "   {t("already there, download skipped")}"; '
            "else "
            # La page officielle porte l'URL en clair ; le repli garde une
            # version connue qui répond, pour le jour où sa forme change.
            f"url=$(curl -fsSL --max-time 30 {self._QEMU_ANDROID_PAGE} "
            "| grep -oE 'https://[a-z0-9.-]*gvt1\\.com/[^\"]*linux\\.tar\\.gz' "
            "| head -1); "
            f'[ -n "$url" ] || url="{self._QEMU_ANDROID_URL}"; '
            "tmp=$(mktemp -p /var/tmp android-XXXX.tar.gz) && "
            'curl -fsSL "$url" -o "$tmp" && '
            "sudo mkdir -p /opt/android-studio && "
            'sudo tar -xzf "$tmp" -C /opt/android-studio '
            "--strip-components=1; "
            'rc=$?; rm -f "$tmp"; [ $rc -eq 0 ]; fi; fi; } && { '
            + self._qemu_jetbrains_launcher_cmd(
                "/opt/android-studio", "studio", alias="android-studio"
            )
            + self._qemu_desktop_entry_cmd(
                "android-studio",
                "Android Studio",
                "/usr/local/bin/studio",
                "/opt/android-studio/bin/studio.svg",
                "Development;IDE;",
            )
            +
            # Le SDK partagé, vu depuis la SESSION graphique. install-android.sh
            # écrit ses exports dans ~/.bashrc, que GNOME ne lit pas : Android
            # Studio lancé depuis le menu ne verrait donc pas le SDK et
            # proposerait d'en télécharger un second. environment.d est le
            # canal que la session utilisateur lit vraiment.
            "mkdir -p ~/.config/environment.d && "
            "printf 'ANDROID_HOME=%s/android\\nANDROID_SDK_ROOT=%s/android\\n'"
            ' "$HOME" "$HOME" '
            "> ~/.config/environment.d/10-erplibre-android.conf; "
            # repositories.cfg absent, et l'assistant de première ouverture
            # s'arrête sur une erreur au lieu de proposer quoi que ce soit.
            "mkdir -p ~/.android && touch ~/.android/repositories.cfg; "
            + f'echo "   {t("Android Studio installed:")} /opt/android-studio '
            f'({t("command")} studio / android-studio)"; '
            f'echo "   {t("SDK shared through ANDROID_HOME:")} $HOME/android"; '
            "grep -q vmx /proc/cpuinfo 2>/dev/null "
            "|| grep -q svm /proc/cpuinfo 2>/dev/null "
            f'|| echo "   {t("no nested KVM: the emulator will not run")}"; '
            f'}} || echo "   ⚠ {t("Android Studio not installed (see above)")}"; '
        )

    # Les extensions GNOME suggérées et leur bloc shell vivent dans
    # gnome_suggested_extensions, partagé avec le menu ERPLibre Home et son
    # docteur. Les blocs reçoivent le t() de ce module, lu à l'appel.
    _QEMU_GNOME_EXT_PKGS = suggested.PKGS
    _QEMU_GNOME_EXT_UUIDS = suggested.UUIDS
    _QEMU_GNOME_EXT_SITE = suggested.SITE

    def _qemu_gnome_ext_site_cmd(self):
        """Le bloc qui pose les extensions d'extensions.gnome.org :
        gnome_suggested_extensions.site_cmd."""
        return suggested.site_cmd(t)

    def _qemu_gnome_ext_remote_cmd(self):
        """Le bloc qui pose les extensions GNOME suggérées, paquets de la
        distribution puis extensions du site :
        gnome_suggested_extensions.remote_cmd."""
        return suggested.remote_cmd(t)

    # Diagnostic de la compilation mobile : motif rencontré dans le journal
    # détaillé -> cause nommée. Du plus précis au plus général, le premier qui
    # correspond gagne.
    #
    # Cette liste est faite pour GRANDIR. Une compilation Android échoue de
    # cent façons, et le journal fait des dizaines de mégaoctets : sans cette
    # traduction, « la VM est rouge » n'apprend rien et il faut tout rouvrir.
    # Chaque panne rencontrée sur une VM mérite d'y laisser sa ligne.
    _QEMU_MOBILE_DIAG = (
        ("No space left on device", "disk full"),
        ("Failed to find target with hash string", "SDK platform missing"),
        ("SDK location not found", "SDK not found (ANDROID_HOME)"),
        ("have not been accepted", "SDK licences not accepted"),
        ("NDK not configured", "NDK missing"),
        # Vécu : Capacitor 8 réclame un JDK 21 quand l'installateur amont pose
        # un 17, et Gradle s'arrête là.
        (
            "Cannot find a Java installation",
            "JDK required by the project missing",
        ),
        # Vécu aussi : le JDK est là, mais Gradle TOURNE sur un plus ancien.
        ("invalid source release", "Gradle running on too old a JDK"),
        ("cannot overwrite", "SDK already there (upstream installer replays)"),
        # Vécu : sentencepiece bâtit protoc pour la CIBLE et l'exécute sur
        # l'hôte. Le message est cryptique ; la cause, non.
        ("Exec format error", "cross-compiled protoc run on the host"),
        ("Unsupported class file major version", "JDK/Gradle mismatch"),
        ("Could not determine java version", "JDK/Gradle mismatch"),
        (
            "Could not resolve all files for configuration",
            "Gradle dependency unreachable (network?)",
        ),
        ("npm ERR!", "npm dependencies"),
        ("Test Files", "Vitest tests failed"),
        # Vécu : le manifeste rend 0 sans avoir cloné, et l'étape suivante
        # tombe sur un cd impossible. Le motif nomme la vraie cause.
        #
        # SANS APOSTROPHE, et ce n'est pas cosmétique : ces motifs partent dans
        # un « grep -q '<motif>' », entre apostrophes. « can't cd to » fermait
        # la chaîne et rendait tout le bloc invalide — attrapé par bash -n.
        ("cd: can", "mobile repository missing"),
        # Vécu aussi : sans python3.12-venv, .venv.erplibre n'existe pas, et
        # rien de ce qui suit ne peut synchroniser le manifeste.
        ("virtual environment", "ERPLibre venv missing (incomplete install)"),
        ("No module named", "ERPLibre venv incomplete (no pip: python3-venv)"),
        # Vécu sur erplibre-ubuntu-2604-gnome : le noyau a tué le démon Gradle
        # (6,8 Go de RSS sur 12 Go, sans swap), et Gradle n'en sait rien — il
        # dit seulement que son démon « a disparu ». Le motif nomme la mémoire,
        # et le contexte l'établit au lieu de le supposer.
        # Vécu, et c'est en amont : « Too many zip entries 123678 (MAX=65535) ».
        # Un APK est un ZIP classique, borné à 65 535 entrées, et le dépôt
        # mobile embarque 122 684 fichiers sous assets/public/repos — des
        # dépôts Odoo entiers — pour 337 fichiers qui sont l'application. Rien
        # ici ne peut le corriger : c'est au projet mobile de ne pas les
        # empaqueter. On le NOMME, avec le chiffre, plutôt que de laisser lire
        # 5 000 lignes de Gradle.
        (
            "Too many zip entries",
            "too many asset files for one APK (ZIP limit: 65535 entries)",
        ),
        ("daemon disappeared", "Gradle daemon killed: out of memory", "mmem"),
        ("Cannot allocate memory", "out of memory", "mmem"),
        ("Java heap space", "Gradle heap too small", "mmem"),
        ("FAILED", "Gradle task failed"),
    )

    def _qemu_mobile_diag_cmd(self):
        """Fonction shell qui NOMME la cause d'un échec, à partir du journal.

        Un « la VM est rouge » n'apprend rien quand le journal fait des dizaines
        de mégaoctets. On cherche donc les motifs connus, et à défaut on montre
        les dernières lignes — c'est toujours mieux que rien.

        La recherche porte sur la FIN du journal, pas sur tout. Vécu : le
        diagnostic a annoncé « licences SDK non acceptées » quand la panne était
        un JDK manquant — le motif venait de la revue de licences d'une étape
        RÉUSSIE, trois étapes plus haut. Nommer la mauvaise cause coûte plus
        cher que se taire."""
        lines = ""
        for entry in self._QEMU_MOBILE_DIAG:
            pat, cause = entry[0], entry[1]
            extra = f"{entry[2]}; " if len(entry) > 2 else ""
            lines += (
                f"grep -q '{pat}' \"$d\" && {{ "
                f'echo "   {t("probable cause:")} {t(cause)}"; '
                f'{extra}rm -f "$d"; return 0; }}; '
            )
        return (
            # Le contexte mémoire, lu dans /proc et dans le journal du noyau :
            # une cause « mémoire » se PROUVE, l'affirmer sans le compte de
            # l'oom-killer serait une supposition de plus. Pas d'awk ni de sed
            # ici : leurs programmes demandent des guillemets, et tout ceci
            # voyage déjà dans un ssh entre apostrophes.
            "mmem() { m=$(grep MemTotal /proc/meminfo | tr -dc 0-9); "
            "w=$(grep SwapTotal /proc/meminfo | tr -dc 0-9); "
            "k=$(sudo dmesg 2>/dev/null | grep -c oom-kill); "
            f'echo "   {t("memory:")} $((m/1024)) {t("MB RAM,")} '
            f'$((w/1024)) {t("MB swap, kernel OOM kills:")} $k"; }}; '
            'mdiag() { d=$(mktemp); tail -400 "$1" > "$d"; '
            + lines
            + f'echo "   {t("no known pattern, last lines:")}"; '
            'tail -12 "$1" | sed "s/^/     /"; rm -f "$d"; }; '
        )

    def _qemu_android_prologue_cmd(self):
        """Ce que la compilation mobile et l'émulateur partagent : le journal
        détaillé, le coureur d'étapes, le diagnostic, et l'environnement du SDK.

        Écrit UNE fois même quand les deux options sont cochées — deux
        prologues, ce serait deux journaux et deux SDK."""
        return (
            self._qemu_mobile_diag_cmd() +
            # Le détail va dans un fichier À PART. Une compilation Gradle écrit
            # des dizaines de milliers de lignes, dont des centaines portant le
            # mot « error » sans qu'aucune ne soit une panne : les verser dans
            # le journal d'installation rendrait son compteur d'erreurs
            # inutilisable, et le diagnostic illisible.
            'M="$HOME/erplibre-mobile-build.log"; : > "$M"; '
            f'echo "   {t("detailed log in the VM:")} $M"; '
            'mstep() { lbl="$1"; shift; echo "   -> $lbl"; '
            'if sh -c "$*" >> "$M" 2>&1; then return 0; fi; '
            f'echo "   ⚠ {t("FAILED:")} $lbl"; mdiag "$M"; return 1; }}; '
            # Le SDK vit dans $HOME/android, l'emplacement qu'emploie
            # l'installateur du dépôt. Android Studio, s'il est là, le trouvera
            # par ANDROID_HOME : un seul SDK sur la machine, pas deux.
            'export ANDROID_HOME="$HOME/android"; '
            'export ANDROID_SDK_ROOT="$HOME/android"; '
            'export PATH="$PATH:$ANDROID_HOME/cmdline-tools/latest/bin'
            ':$ANDROID_HOME/platform-tools:$ANDROID_HOME/emulator"; '
            # ~/.bashrc n'est pas lu par un « ssh hôte commande » : ce que
            # l'installateur y écrit ne sert qu'aux sessions futures, pas à la
            # compilation qui suit immédiatement.
            #
            # Le JDK le PLUS RÉCENT installé, et non celui des alternatives.
            # Mesuré : avec JAVA_HOME sur le 17 que pose l'installateur amont,
            # Gradle tourne en 17 et s'arrête sur « invalid source release: 21 »
            # — les modules de Capacitor 8 compilent en 21. Le tri est
            # « sort -V », donc java-21 passe après java-17, pas avant.
            "export JAVA_HOME=$(ls -d /usr/lib/jvm/java-*-openjdk-* "
            "2>/dev/null | sort -V | tail -1); "
            '[ -n "$JAVA_HOME" ] || export JAVA_HOME=$(dirname $(dirname '
            "$(readlink -f $(command -v javac 2>/dev/null "
            "|| command -v java 2>/dev/null) 2>/dev/null) 2>/dev/null) "
            "2>/dev/null); "
            'export PATH="$JAVA_HOME/bin:$PATH"; '
        )

    def _qemu_android_sdk_steps(self, el_dir):
        """Les étapes qui posent le SDK : dépôt mobile, prérequis, installateur
        amont, plateforme réclamée par le projet. Communes aux deux options."""
        return (
            # Le « test -f » n'est pas une ceinture de plus : c'est la seule
            # vérité disponible. update_manifest_local_mobile.sh finit par
            # « kill $DAEMON_PID » et rend donc 0 même quand il n'a rien cloné —
            # vécu, faute de .venv.erplibre. L'étape passait, et c'est le « cd »
            # suivant qui échouait, deux étapes plus loin.
            # Le venv d'ERPLibre d'abord, et nommément : tout ce qui suit en
            # dépend — c'est lui qui porte « repo », qui synchronise le
            # manifeste. Vécu avec le profil « ERPLibre seul », dont le code
            # note lui-même « problem installing with q, the script depend on
            # odoo » : sans venv, le manifeste rendait 0 sans rien cloner et
            # l'échec ne se voyait que deux étapes plus loin.
            f'mstep "{t("ERPLibre venv (everything below needs it)")}" '
            # « activate », et non « bin/python » : sans python3-venv, le venv
            # naît INFIRME — bin/python existe (un lien), mais ni pip ni
            # activate ni site-packages. La sonde passait, et l'échec ne se
            # voyait que deux étapes plus loin, en « No module named git ».
            f"'test -f {el_dir}/.venv.erplibre/bin/activate' && "
            f'mstep "{t("mobile repository (additive manifest)")}" '
            f"'cd {el_dir} && ./script/manifest/update_manifest_local_mobile.sh; "
            "test -f mobile/erplibre_home_mobile/install-android.sh' && "
            f'mstep "{t("prerequisites of the upstream installer")}" '
            # libpulse0 : l'émulateur a DEUX binaires qemu, et seul le
            # « headless » se passe de PulseAudio. Celui qui ouvre une FENÊTRE —
            # le cas d'un « ssh -X » — lie libpulse.so.0, absente des images
            # cloud, et s'arrête sur « cannot open shared object file » même
            # avec « -no-audio ». Mesuré : c'est la SEULE bibliothèque qui
            # manque, tout le reste des dépendances Qt voyage dans le bundle.
            #
            # openjdk-21 EN PLUS du 17 que pose l'installateur amont : mesuré,
            # Gradle s'arrête sur « Cannot find a Java installation matching
            # {languageVersion=21} » — les modules de Capacitor 8 réclament 21.
            # Les deux JDK cohabitent, et Gradle choisit par sa chaîne d'outils.
            # unzip et xauth, eux, manquent des images cloud.
            "'sudo DEBIAN_FRONTEND=noninteractive apt-get "
            "-o DPkg::Lock::Timeout=600 install -y unzip wget xauth "
            "libpulse0 openjdk-21-jdk' && "
            # L'installateur amont n'est PAS idempotent : au second passage il
            # s'arrête sur « mv: cannot overwrite latest/cmdline-tools ». Mesuré.
            # On ne le rejoue donc que s'il reste quelque chose à poser — un
            # déploiement qui se répète ne doit pas échouer sur une réussite
            # précédente.
            f'mstep "{t("Android SDK, licences, NDK")}" '
            f"'cd {el_dir}/mobile/erplibre_home_mobile && "
            "{ [ -x $HOME/android/cmdline-tools/latest/bin/sdkmanager ] "
            "|| ./install-android.sh; }' && "
            f'mstep "{t("SDK platform required by the project")}" '
            f"'cd {el_dir}/mobile/erplibre_home_mobile && "
            'v=$(sed -n "s/.*compileSdkVersion *= *\\([0-9]*\\).*/\\1/p" '
            'android/variables.gradle) && [ -n "$v" ] && '
            'yes | sdkmanager "platforms;android-$v" '
            '"build-tools;$v.0.0"\' && '
        )

    def _qemu_mobile_build_steps(self, el_dir):
        """Étapes de compilation de l'application mobile, puis ses tests.

        C'est la seule étape qui peut faire échouer la VM, et c'est voulu : une
        machine dont l'application ne compile pas n'est pas une machine prête.
        Le code de sortie remonte donc jusqu'au tableau de bord.

        Le dépôt mobile porte son propre installateur Android — JDK, outils en
        ligne de commande, licences acceptées, plateformes, NDK, whisper.cpp et
        sentencepiece. On l'appelle plutôt que de le réécrire : une seconde
        implémentation dériverait de la première sans prévenir. Deux choses lui
        manquent pourtant, et on les ajoute ici :
          - unzip et wget, qu'il suppose présents et qu'aucune image cloud ne
            livre ;
          - la plateforme que le projet réclame VRAIMENT. Son installateur pose
            android-34 quand android/variables.gradle demande compileSdk 36 ;
            plutôt que de figer 36 ici, on lit le chiffre dans le fichier.

        L'étape est bornée à apt (voir _QEMU_VM_TOOLS) : cet installateur
        commence par « sudo apt install openjdk-17-jdk » et s'arrête là
        ailleurs. La lever se fait dans ce script-là, pas ici.
        """
        return (
            # Du swap AVANT de compiler, et ce n'est pas de la prudence : le
            # démon Gradle a atteint 6,8 Go de RSS hors tas — son -Xmx1536m ne
            # le borne pas — sur une VM de 12 Go SANS swap, et le noyau l'a tué
            # deux fois de suite. « --max-workers=2 » n'y a rien changé :
            # mesuré, le pic est passé de 10,3 à 11,2 Go. C'est donc de la marge
            # qu'il faut, pas moins de parallélisme.
            #
            # Jamais bloquant : une image sur btrfs refuse un fichier d'échange
            # ordinaire, et une compilation qui tient en mémoire n'en a pas
            # besoin. On le dit et on continue.
            "w=$(grep SwapTotal /proc/meminfo | tr -dc 0-9); "
            'if [ "$w" -lt 2000000 ]; then '
            "if sudo fallocate -l 4G /swapfile-erplibre 2>/dev/null && "
            "sudo chmod 600 /swapfile-erplibre && "
            "sudo mkswap -q /swapfile-erplibre >/dev/null 2>&1 && "
            "sudo swapon /swapfile-erplibre 2>/dev/null; then "
            "grep -q swapfile-erplibre /etc/fstab 2>/dev/null || "
            'echo "/swapfile-erplibre none swap sw 0 0" '
            "| sudo tee -a /etc/fstab >/dev/null; "
            f'echo "   {t("4 GB of swap added for the build")}"; '
            "else sudo rm -f /swapfile-erplibre 2>/dev/null; "
            f'echo "   {t("no swap could be added; build may run short")}"; '
            "fi; fi; "
            f'mstep "{t("npm dependencies")}" '
            f"'cd {el_dir}/mobile/erplibre_home_mobile && npm ci' && "
            f'mstep "{t("web bundle (vite build)")}" '
            f"'cd {el_dir}/mobile/erplibre_home_mobile && npm run build' && "
            # Le transfert des dépôts du manifeste DANS l'application est
            # vérifié, et son compte-rendu se lit dans le journal
            # d'installation — d'où l'appel HORS mstep, qui enverrait la sortie
            # dans le journal détaillé de la VM.
            #
            # Ces dépôts entrent en PACKS, et c'est ce qui rend la chose
            # possible : un APK est un ZIP borné à 65535 entrées, quand les
            # 139 dépôts pèsent plus de 116 000 fichiers. Un fichier par source
            # donnait « Too many zip entries 123678 (MAX=65535) » et rien du
            # tout ; regroupés, ils tiennent en 391 tranches — mesuré, avec
            # 3 002 entrées dans l'APK.
            #
            # Lié par « && » : un transfert vide fait échouer la VM, au même
            # titre qu'un APK manquant. Une application qui ne porte pas le code
            # qu'elle est censée montrer n'est pas l'application demandée.
            f'echo "   -> {t("repo transfer into the app")}" && '
            f"(cd {el_dir} && ./script/mobile/check_bundle_transfer.py"
            f" --workspace {el_dir}) && "
            f'mstep "{t("native sync (capacitor)")}" '
            f"'cd {el_dir}/mobile/erplibre_home_mobile && npx cap sync android' && "
            # UNE seule ABI, celle de la VM — qui est aussi celle de
            # l'émulateur. Deux raisons, la seconde décisive :
            #   - quatre ABI, c'est quatre fois la compilation de whisper.cpp
            #     et de sentencepiece, pour trois qui ne serviront jamais ici ;
            #   - sentencepiece bâtit son « protoc » POUR LA CIBLE puis tente de
            #     l'exécuter sur l'hôte. En arm64 cela donne « Exec format
            #     error » et la compilation s'arrête — mesuré. En x86_64 la
            #     cible et l'hôte coïncident, et le défaut ne se manifeste pas.
            #     Un APK arm64 demandera un correctif au projet mobile.
            f'mstep "{t("debug APK (gradle)")}" '
            f"'cd {el_dir}/mobile/erplibre_home_mobile/android && "
            "./gradlew --no-daemon assembleDebug "
            "-Pandroid.injected.build.abi=x86_64' && "
            f'mstep "{t("Vitest tests")}" '
            f"'cd {el_dir}/mobile/erplibre_home_mobile && npm test' && "
            # L'APK est la preuve, pas le code de sortie de Gradle : une tâche
            # peut rendre 0 sans avoir rien produit.
            # DEUX emplacements, et il faut les deux. Avec une ABI injectée,
            # AGP écrit dans « intermediates/apk/debug » et non dans
            # « outputs/apk/debug » : une compilation RÉUSSIE se rapporte
            # « aucun APK produit » dès que le contrôle ne regarde que le
            # second. Un contrôle qui cherche au mauvais endroit ne vaut pas
            # mieux que pas de contrôle.
            f"apk=$(ls {el_dir}/mobile/erplibre_home_mobile/android/app/build"
            "/outputs/apk/debug/*.apk "
            f"{el_dir}/mobile/erplibre_home_mobile/android/app/build"
            "/intermediates/apk/debug/*.apk 2>/dev/null | head -1); "
            'if [ -n "$apk" ]; then '
            f'echo "   ✅ {t("APK built:")} $apk"; '
            # Capacitor sert la même application dans un navigateur : sur une
            # VM graphique, c'est la voie de déverminage sans Android ni
            # émulateur. On la NOMME plutôt que d'imposer Chromium — sur
            # Ubuntu il n'existe qu'en snap, et snapd est justement coupé sur
            # ces VM. Le navigateur du bureau fait l'affaire.
            #
            # DANS la branche de succès, et c'est tout l'enjeu : placé après le
            # « fi », cet echo devenait la dernière commande du bloc et rendait
            # 0 — une VM sans APK repassait au vert.
            f'echo "   {t("browser debugging (no Android):")} '
            f"cd {el_dir}/mobile/erplibre_home_mobile "
            '&& npm start"; else '
            f'echo "   ⚠ {t("no APK produced")}"; false; fi'
        )

    def _qemu_avd_steps(self, el_dir):
        """Étapes créant un émulateur prêt à s'ouvrir depuis le poste de travail.

        Le modèle n'est pas figé : on demande au SDK la liste de ses profils et
        on retient le Pixel le plus récent au plus petit écran — ni Pro, ni XL,
        ni pliant, ni tablette. Sur un écran distant, chaque pixel traverse le
        réseau : le petit modèle n'est pas une coquetterie.

        L'image système suit la plateforme du projet, et redescend si elle n'est
        pas publiée — Google ne fournit pas d'image pour toutes les API.

        Le rendu est réglé en logiciel DANS la configuration de l'AVD plutôt
        qu'en option de lancement : par « ssh -X » il n'y a pas de GLX direct, et
        l'émulateur s'ouvrirait sur un écran noir. Ainsi « emulator -avd
        erplibre » suffit, sans rien à retenir.

        Le mode est « swangle » — ANGLE sur SwiftShader — et non
        « swiftshader_indirect », qui n'existe PLUS : l'émulateur 37.1 répond
        « Selected GPU option 'swiftshader_indirect' is not valid, switching to
        auto », puis « Your GPU drivers may have a bug », avant de retomber de
        lui-même sur swangle. Il fonctionnait, en affichant deux erreurs qui
        laissaient croire à une panne. Les modes valides sont exactement quatre,
        que « emulator -help-gpu » énumère : auto, host, swiftshader, swangle.
        """
        return (
            f'echo "   == {t("Android emulator (AVD)")} =="; '
            # KVM dans la VM : sans lui l'émulateur x86 refuse de démarrer. On
            # le dit ici, où c'est réparable (virtualisation imbriquée sur
            # l'hôte), plutôt qu'au premier lancement.
            "if [ ! -e /dev/kvm ]; then "
            f'echo "   ⚠ {t("no /dev/kvm: nested virtualisation is off on the host")}"; '
            "else "
            # /dev/kvm est en root:kvm 0660 : sans appartenir au groupe,
            # l'émulateur refuse de démarrer sur « ProbeKVM: This user doesn't
            # have permissions to use KVM ». Mesuré. L'appartenance ne prend
            # qu'à la prochaine session — ce qui tombe bien, la session utile
            # est justement celle du « ssh -X » qui viendra ensuite.
            "sudo usermod -aG kvm $(id -un) 2>/dev/null || true; "
            f'echo "   {t("user added to the kvm group (effective at next login)")}"; '
            "fi; "
            f'mstep "{t("emulator and system image")}" '
            '\'v=$(sed -n "s/.*compileSdkVersion *= *\\([0-9]*\\).*/\\1/p" '
            f"{el_dir}/mobile/erplibre_home_mobile/android/variables.gradle); "
            "for a in $v 36 35 34; do "
            'img="system-images;android-$a;google_apis;x86_64"; '
            'if yes | sdkmanager "emulator" "$img"; then '
            'echo "$img" > $HOME/.erplibre-avd-image; break; fi; done; '
            "test -s $HOME/.erplibre-avd-image' && "
            f'mstep "{t("Pixel profile, smallest screen")}" '
            # Le plus récent des Pixel simples : on trie sur le NUMÉRO, pas sur
            # l'ordre d'affichage, et on écarte les grands modèles.
            '\'avdmanager list device | grep -oE "pixel_[0-9]+a?" '
            '| grep -vE "pro|xl|fold|tablet" | sort -t_ -k2 -n | tail -1 '
            "> $HOME/.erplibre-avd-device; test -s $HOME/.erplibre-avd-device' && "
            f'mstep "{t("create the AVD")}" '
            "'img=$(cat $HOME/.erplibre-avd-image); "
            "dev=$(cat $HOME/.erplibre-avd-device); "
            'echo no | avdmanager create avd -n erplibre -k "$img" '
            '-d "$dev" --force && '
            # Rendu logiciel, écrit dans la config : par ssh -X il n'y a pas
            # de GLX direct, et « auto » donnerait un écran noir. Ces deux
            # clés-là SURVIVENT, elles ne viennent pas du profil du téléphone.
            #
            # L'écran, en revanche, ne s'écrit PAS ici : l'émulateur réécrit
            # config.ini depuis le profil Pixel au premier démarrage, et les
            # hw.lcd.* y étaient effacés — l'AVD repartait en 1080x2400
            # densité 420. C'est donc au LANCEMENT qu'il se règle, par
            # _QEMU_EMULATOR_FLAGS, et la commande affichée plus bas les porte.
            'printf "hw.gpu.enabled=yes\\nhw.gpu.mode=swangle\\n" '
            ">> $HOME/.android/avd/erplibre.avd/config.ini' && "
            f'echo "   ✅ {t("AVD ready:")} '
            "$(cat $HOME/.erplibre-avd-device) / "
            '$(cat $HOME/.erplibre-avd-image)"; '
            # La commande à copier, avec l'adresse déjà remplie : un émulateur
            # dont on ignore comment l'ouvrir ne sert à personne.
            f"ip=$({QEMU_GUEST_IP_SH}); "
            # Chemins ABSOLUS, et c'est le point : « ssh hôte 'commande' »
            # ne lit NI ~/.profile NI ~/.bashrc — Ubuntu place même un
            # « return » en tête du second pour les shells non interactifs.
            # Le PATH que l'installateur y écrit ne s'applique donc jamais
            # à ces commandes, et « emulator » y répond « command not
            # found ». Vécu, sur la ligne que ce message affichait lui-même.
            f'echo "   {t("open it from your workstation:")} '
            # « -XC » et non « -X » : la compression X11 change tout sur un
            # écran distant. Les autres drapeaux viennent de la même autorité
            # que le lancement du menu : écran réduit, densité qui va avec, et
            # pas d'instantané en attente si on tue l'émulateur.
            'ssh -XC $(id -un)@$ip \\"$HOME/android/emulator/emulator '
            f'-avd erplibre {self._QEMU_EMULATOR_FLAGS}\\""; '
            f'echo "   {t("then install the APK:")} '
            # « -t » : l'ABI injectée fait marquer l'APK « testOnly » par AGP,
            # et adb le refuse sans ce drapeau — « INSTALL_FAILED_TEST_ONLY ».
            # Mesuré sur l'émulateur.
            "ssh $(id -un)@$ip "
            '\\"$HOME/android/platform-tools/adb install -r -t '
            f"{el_dir}/mobile/erplibre_home_mobile/android/app/build"
            '/outputs/apk/debug/app-debug.apk\\""; '
            # La voie scrcpy, nommée ici parce que c'est la première
            # question qui vient après « ça se lance mais c'est lent » :
            # X11 transporte des pixels bruts, scrcpy un flux H.264 encodé
            # par l'appareil. Le détail du tunnel vit dans le menu
            # « Remote desktop tunnel », choix 4.
            + f'echo "   {t("smoother, without X11:")} TODO > Execute > Deploy > QEMU/KVM > tunnel > 4"'
        )

    def _qemu_forgejo_steps(self, el_dir):
        """Pose Forgejo dans la VM, par le script dédié du dépôt.

        Tout le travail est DANS le script — architecture, version, somme de
        contrôle, compte système, configuration, service, compte
        administrateur. Ce bloc ne fait que l'appeler : une seule autorité, et
        la même commande sert un déploiement de VM et une installation à la
        main sur une machine existante.

        Pas de garde, comme la compilation mobile : une VM dont la forge
        demandée n'existe pas n'est pas la VM demandée. Le script, lui, est
        rejouable — il ne retélécharge pas un binaire déjà en place et ne
        réécrit jamais une configuration existante.
        """
        return (
            f'echo "== {t("Forgejo (git forge)")} =="; '
            f"{el_dir}/script/forgejo/install_forgejo.sh"
        )

    def _qemu_erplibre_home_remote_cmd(self, prod=False, stream_deck=False):
        """Pose ERPLibre Home dans le checkout de la VM, par son installateur :
        la base, ou, avec `stream_deck`, le niveau Stream Deck, qui installe
        aussi la base au besoin.

        Rend un fragment shell sans « ; » final : le dernier maillon est
        l'installateur, dont le code de sortie devient celui du fragment — 2
        pour un système non pris en charge, 1 pour un autre échec. Aucune
        garde : la VM porte ce verdict. Avant lui, lié par « && »,
        _QEMU_ERPLIBRE_VENV_CMD pose .venv.erplibre quand il manque :
        l'installateur y prend repo, et son échec est celui du fragment.

        L'entrée dans le checkout se fait dans un sous-shell : les autres
        blocs de la phase « after » ne voient pas leur répertoire changer. Le
        chemin est entre guillemets doubles, qui laissent « $HOME » se
        développer.
        """
        el_dir = self._qemu_install_dir(prod)
        commande = "./script/install/install_erplibre_home.sh"
        titre = t("ERPLibre Home")
        if stream_deck:
            # --autostart : le service du deck est activé, donc lancé par
            # l'arrivée du deck dans la session (WantedBy du périphérique).
            # Toujours, et non selon la case USB du déploiement : le deck
            # entre dans la VM par plusieurs voies (passage à la création,
            # attachement par le menu, redirection SPICE de virt-viewer,
            # rebranchement), et sans unité activée aucune ne lance rien.
            commande += " --stream-deck --autostart"
            titre = t("ERPLibre Home Stream Deck")
        return (
            f'echo "== {titre} =="; (cd "{el_dir}" && '
            f"{self._QEMU_ERPLIBRE_VENV_CMD} && {commande})"
        )

    def _qemu_after_remote_cmd(self, tools, prod=False):
        """Phase d'APRÈS l'installation : prologue commun, SDK commun, puis ce
        qui a été coché.

        Un seul prologue et un seul SDK même quand les deux options le sont :
        deux prologues, et le second tronquerait le journal détaillé du premier.

        Les groupes sont joints par « && » et non par « ; ». C'est ce qui fait
        qu'un APK manquant reste l'échec de la VM : collé par « ; », un
        émulateur créé avec succès effacerait le verdict de la compilation."""
        picked = [
            k
            for k in (
                "aidev",
                "forgejo",
                "erplibre_home",
                "erplibre_home_streamdeck",
                "mobile",
                "avd",
            )
            if k in (tools or ()) and k in self._QEMU_VM_TOOLS
        ]
        if not picked:
            return ""
        el_dir = self._qemu_install_dir(prod)
        parts = []
        # La pré-configuration IA en tête : quelques secondes de copies, contre
        # une minute pour Forgejo et une heure pour le SDK. Elle est aussi la
        # seule à rendre toujours 0 — ce qui suit porte le verdict de la VM.
        if "aidev" in picked:
            parts.append(f"{{ {self._qemu_aidev_after_cmd(prod)}; }}")
        # Forgejo ensuite : une minute, contre une heure pour le SDK et l'APK.
        # Un échec rapide se voit tôt plutôt qu'après le long.
        if "forgejo" in picked:
            parts.append(f"{{ {self._qemu_forgejo_steps(el_dir)}; }}")
        # ERPLibre Home après Forgejo : quelques minutes de paquets, et de
        # venv pour le niveau Stream Deck, toujours moins que l'heure du SDK
        # Android. Le niveau Stream Deck inclut la base : cochées ensemble,
        # seule sa commande passe.
        if "erplibre_home_streamdeck" in picked:
            home = self._qemu_erplibre_home_remote_cmd(prod, stream_deck=True)
            parts.append(f"{{ {home}; }}")
        elif "erplibre_home" in picked:
            home = self._qemu_erplibre_home_remote_cmd(prod)
            parts.append(f"{{ {home}; }}")
        groups = []
        if "mobile" in picked:
            groups.append(self._qemu_mobile_build_steps(el_dir))
        if "avd" in picked:
            groups.append(self._qemu_avd_steps(el_dir))
        if groups:
            # UN seul prologue et un seul SDK même quand les deux options le
            # sont : deux prologues, et le second tronquerait le journal
            # détaillé du premier.
            parts.append(
                "{ "
                + f'echo "== {t("ERPLibre mobile, Android SDK (long)")} =="; '
                + self._qemu_android_prologue_cmd()
                + self._qemu_android_sdk_steps(el_dir)
                # Chaque groupe entre ACCOLADES. Sans elles, « && » ne lie que
                # la première commande du groupe suivant : mesuré, un APK
                # manquant laissait tourner l'émulateur puis rendait 0 — la VM
                # repassait au vert alors que rien n'avait compilé.
                + " && ".join(f"{{ {g}; }}" for g in groups)
                + "; }"
            )
        return " && ".join(parts) + "; "

    def _qemu_mobile_remote_cmd(self, prod=False):
        """Compilation mobile seule — la forme que testent les tests."""
        return self._qemu_after_remote_cmd(("mobile",), prod)

    def _qemu_avd_remote_cmd(self, prod=False):
        """Émulateur seul."""
        return self._qemu_after_remote_cmd(("avd",), prod)

    # Les outils de terminal qui accompagnent les assistants. Ceux-là SONT
    # empaquetés, sous le même nom dans les quatre familles : rien à résoudre.
    _QEMU_AIDEV_PKGS = "tig htop vim"

    # La commande qu'une VM neuve rend à la première flèche du haut. Le chemin
    # est relatif : le venv est à la racine du dépôt, et c'est de là qu'on
    # l'active, en dev comme en production.
    _QEMU_AIDEV_HISTORY = "source .venv.erplibre/bin/activate"

    # Les commandes Claude déployées dans la VM : nom de la commande -> gabarit
    # de conf/. La même liste qu'au menu de l'hôte. Les deux « todo_ » vont
    # ensemble — /todo_plan_max produit la spécification que /todo_add_command
    # implémente, et l'une sans l'autre laisse la moitié de la chaîne.
    _QEMU_AIDEV_CLAUDE_CMDS = (
        ("commit", "template_claude_commands_commit.md"),
        ("git_prepare_merge", "template_claude_commands_git_prepare_merge.md"),
        ("todo_plan_max", "template_claude_commands_todo_plan_max.md"),
        ("todo_add_command", "template_claude_commands_todo_add_command.md"),
        (
            "todo_generate_code",
            "template_claude_commands_todo_generate_code.md",
        ),
    )

    def _qemu_aidev_remote_cmd(self, agent=""):
        """Les outils d'assistance et leur pré-configuration, dans la VM.

        Trois installateurs amont — rtk, starship, UN agent —, trois paquets de
        terminal, et les réglages qui font qu'on s'en sert sans rien retaper :
        le hook global de rtk, l'accroche du prompt, le PATH, la configuration
        git, et une entrée d'historique pour activer le venv.

        Chaque pose est bornée dans le temps ET privée d'entrée standard. Le
        contrat de la phase « before » veut qu'un outil ne fasse échouer ni
        les autres ni l'installation d'ERPLibre : « || true » couvre l'échec,
        mais pas l'ATTENTE. Un installateur amont qui pose une question
        resterait pendu sur un SSH sans terminal, et le déploiement avec lui ;
        « </dev/null » la lui fait rater tout de suite, « timeout » borne le
        reste. C'est aussi pourquoi starship reçoit « -y ».

        Chaque installateur amont est suivi d'une ligne de verdict : la version
        du binaire quand il est là, « ⚠ … non installé (voir ci-dessus) »
        sinon. Le code de sortie de la pose ne peut pas la donner : sans
        pipefail, « curl | sh » rend celui de sh, 0 sur une entrée vide, si
        bien qu'un téléchargement raté passe pour une pose réussie. Seule la
        présence du binaire tranche.

        Les lignes ajoutées à un fichier du HOME le sont UNE fois : sans le
        « grep » qui précède, chaque redéploiement d'une même VM rallonge son
        ~/.bashrc — ou son historique — d'une ligne identique.

        Le répertoire est écrit en « $HOME » et non en « ~ » : entre
        guillemets, le tilde n'est pas étendu par le shell, et le PATH
        porterait alors un chemin qui n'existe pas.

        Ce que le dépôt seul peut donner — hooks git, commandes Claude — n'est
        pas ici : voir _qemu_aidev_after_cmd.
        """
        # Une valeur vide ou inconnue retombe sur le défaut : un choix
        # inattendu ne doit pas faire tomber un déploiement.
        nom_agent = agent if agent in dev_tools.AGENTS else dev_tools.AGENT_DEFAUT
        commande, repertoire = dev_tools.AGENTS[nom_agent]
        repertoire = repertoire.replace("~/", "$HOME/", 1)
        prompt = dev_tools.STARSHIP_LINE["bash"]
        path_line = f'export PATH="{repertoire}:$PATH"'
        # rtk se pose dans ~/.local/bin, que le PATH d'un shell ne porte pas
        # partout. La ligne de l'agent ne couvre ce répertoire que pour Claude
        # Code ; avec opencode, qui s'installe ailleurs, rtk resterait
        # introuvable. Les deux lignes se dédoublonnent d'elles-mêmes, le grep
        # portant sur le répertoire.
        local_bin = "$HOME/.local/bin"
        local_line = f'export PATH="{local_bin}:$PATH"'

        def pose(cmd, secondes):
            return f"timeout {secondes} sh -c {shlex.quote(cmd)} </dev/null || true; "

        def une_fois(ligne, motif, fichier="~/.bashrc"):
            return (
                f"grep -qF {shlex.quote(motif)} {fichier} 2>/dev/null"
                f" || echo {shlex.quote(ligne)} >> {fichier}; "
            )

        def verdict(var, nom, repli=""):
            # `var` reçoit le chemin du binaire : « command -v » d'abord, puis
            # `repli`, le chemin où l'installateur le pose hors du PATH de ce
            # shell. Aucune ligne ne peut faire tomber « set -e » : l'« if »
            # absorbe le test, et la version se lit sous « timeout », sans
            # entrée, comme une pose.
            trouve = f'echo "{repli}"' if repli else "true"
            return (
                f'{var}="$(command -v {nom} || {trouve})"; '
                f'if [ -x "${var}" ]; then echo "   {nom}: '
                f'$(timeout 10 "${var}" --version </dev/null 2>&1'
                ' | head -n 1 || true)"; '
                f'else echo "   ⚠ {nom} {t("not installed (see above)")}"; '
                "fi; "
            )

        return (
            f'echo "== {t("AI coding tools")} =="; '
            + self._qemu_pkg_install_cmd(self._QEMU_AIDEV_PKGS)
            + pose(dev_tools.RTK_UPSTREAM, 300)
            # Par son chemin absolu, et non par « rtk » nu : le PATH de cette
            # commande distante a été figé au démarrage du shell SSH, avant que
            # l'installateur ne pose le binaire. Le code 127 qu'on obtiendrait
            # sinon ne dirait pas que le hook n'a pas été écrit.
            + verdict("RTK", "rtk", f"{local_bin}/rtk")
            + '[ -x "$RTK" ] && timeout 60 "$RTK" init --global'
            " </dev/null >/dev/null 2>&1 || true; "
            # En root, starship atterrit dans /usr/local/bin, que le PATH de
            # ce shell porte déjà : « command -v » le trouve sans repli. Ces
            # 300 s ne bornent que curl : l'installateur root porte sa propre
            # borne, plus courte, derrière sudo — voir STARSHIP_UPSTREAM_VM.
            + pose(dev_tools.STARSHIP_UPSTREAM_VM, 300)
            + verdict("STARSHIP", "starship")
            + une_fois(prompt, "starship init bash")
            + pose(commande, 600)
            + verdict("AGENT", nom_agent, f"{repertoire}/{nom_agent}")
            + une_fois(local_line, local_bin)
            # Claude Code s'installe DANS ~/.local/bin : la ligne serait la
            # même, écrite deux fois dans le journal pour un seul effet.
            + (une_fois(path_line, repertoire) if repertoire != local_bin else "")
            + self._qemu_aidev_git_cmd()
            + une_fois(
                self._QEMU_AIDEV_HISTORY,
                self._QEMU_AIDEV_HISTORY,
                "~/.bash_history",
            )
            # bash crée son historique en 600 ; une redirection le crée selon
            # l'umask, soit lisible par tous sur les images visées.
            + "chmod 600 ~/.bash_history 2>/dev/null || true; "
        )

    def _qemu_aidev_git_cmd(self):
        """Les deux réglages git globaux de la pré-configuration.

        zdiff3 ajoute la base commune aux marqueurs de conflit et sort de la
        zone contestée les lignes que les deux côtés ont en commun : il reste
        moins à arbitrer à la main. Le style demande git 2.35, que toutes les
        plateformes supportées dépassent.

        L'éditeur, lui, n'est posé QUE s'il n'y en a pas : deploy_qemu.py
        transmet celui de l'hôte dans le ~/.gitconfig de la VM et l'annonce
        dans le guide de connexion, et l'écraser ici ferait deux autorités sur
        un même réglage. vim est le repli, et son paquet vient d'être posé.

        Le tout dans un « if » : la phase « before » d'une VM sans installation
        ERPLibre n'a pas vu l'amorçage qui pose git, et « set -e » ferait
        tomber le déploiement sur une commande introuvable.
        """
        return (
            "if command -v git >/dev/null 2>&1; then "
            "git config --global merge.conflictStyle zdiff3 || true; "
            "git config --global --get core.editor >/dev/null 2>&1 "
            "|| git config --global core.editor vim || true; fi; "
        )

    def _qemu_aidev_after_cmd(self, prod=False):
        """La part de la pré-configuration qui a besoin du dépôt cloné.

        Les hooks vivent dans le dépôt (`script/git/hooks`) et les gabarits des
        commandes Claude dans `conf/` : avant le clone, ni l'un ni l'autre
        n'existe. Le bit d'exécution fait partie de l'installation des hooks —
        sans lui git les ignore SANS RIEN DIRE, et le garde-fou du message de
        commit passe inaperçu.

        Rendu SANS point-virgule final, comme les autres étapes de la phase
        « après » : l'appelant enveloppe le bloc dans des accolades, et un
        « ; ; » y est une erreur de syntaxe qui emporte tout le groupe.

        Le bloc rend toujours 0. Une pré-configuration est un confort : c'est
        l'installation qui porte le verdict de la VM, pas elle.
        """
        el_dir = self._qemu_install_dir(prod)
        hooks = self._GIT_HOOKS_PATH
        cibles = " ".join(f"{el_dir}/{hooks}/{h}" for h in self._GIT_HOOKS)
        etapes = [
            f'echo "== {t("AI coding tools, pre-configuration")} =="',
            # « git -C » et non le cwd : le dépôt porte des dépôts imbriqués
            # (odoo18.0/addons/…), et core.hooksPath écrit dans l'un d'eux
            # laisserait la racine sans garde-fou, sans le moindre message.
            f"git -C {el_dir} config core.hooksPath {hooks} || true",
            f"chmod +x {cibles} 2>/dev/null || true",
            "mkdir -p ~/.claude/commands || true",
        ]
        etapes += [
            f"cp -f {el_dir}/conf/{gabarit}"
            f" ~/.claude/commands/{nom}.md 2>/dev/null || true"
            for nom, gabarit in self._QEMU_AIDEV_CLAUDE_CMDS
        ]
        etapes.append(self._qemu_aidev_identity_cmd())
        etapes.append(
            'echo "   ~/.claude/commands: '
            "$(ls ~/.claude/commands/*.md 2>/dev/null | wc -l)"
            f'/{len(self._QEMU_AIDEV_CLAUDE_CMDS)}"'
        )
        return "; ".join(etapes)

    # Ce que le gabarit de /commit porte en exemple, et que l'identité de la
    # VM remplace : une ligne « git -c user.name=… » qu'on recopie.
    _QEMU_AIDEV_PLACEHOLDERS = (
        ("Your Name", "user.name"),
        ("your@email.com", "user.email"),
    )

    def _qemu_aidev_identity_cmd(self):
        """Substitue l'identité git de la VM dans la commande /commit.

        En python3 et non en sed : le remplacement se fait alors sur du texte
        littéral, là où un nom qui porterait « & » ou le séparateur choisi
        changerait de sens dans un « s/// ». python3 est présent dans toutes
        les images visées — cloud-init, qui les amorce, en dépend lui-même.

        Une identité absente laisse le gabarit tel quel : l'exemple reste
        lisible, et rien ne prétend une identité qu'on n'a pas.
        """
        remplacements = "".join(
            f'.replace("{marque}", g("{cle}") or "{marque}")'
            for marque, cle in self._QEMU_AIDEV_PLACEHOLDERS
        )
        code = (
            "import pathlib,subprocess as s;"
            'g=lambda k:s.run(["git","config","--global","--get",k],'
            "capture_output=True,text=True).stdout.strip();"
            'p=pathlib.Path("~/.claude/commands/commit.md").expanduser();'
            f"p.write_text(p.read_text(){remplacements})"
        )
        return (
            "command -v python3 >/dev/null 2>&1 && "
            f"python3 -c {shlex.quote(code)} 2>/dev/null || true"
        )

    # L'installateur OFFICIEL, en mode multi-utilisateur : il pose /nix, le
    # groupe nixbld et le démon. C'est le mode qui survit à plusieurs comptes
    # sur la machine, là où le mode mono-utilisateur donne /nix à celui qui
    # installe. « --yes » donne d'avance la confirmation que personne ne
    # tapera : la pose se fait par SSH, sans terminal.
    _QEMU_NIX_UPSTREAM = (
        "curl -fsSL https://nixos.org/nix/install -o /tmp/nix-install.sh"
        " && sh /tmp/nix-install.sh --daemon --yes"
    )

    # Ces deux fonctions restent « expérimentales » en amont, et
    # nixos-anywhere ne se distribue QUE par un flake : sans elles,
    # « nix profile install github:… » refuse la référence.
    _QEMU_NIX_FEATURES = "nix-command flakes"
    _QEMU_NIX_CONF_LINE = f"experimental-features = {_QEMU_NIX_FEATURES}"

    # L'installateur de NixOS À DISTANCE, par nix-community : il démarre la
    # machine cible sur un noyau kexec, partitionne, et y pose le système
    # décrit par un flake. La cible n'a besoin que d'un SSH root.
    _QEMU_NIXANYWHERE_FLAKE = "github:nix-community/nixos-anywhere"

    def _qemu_nixanywhere_remote_cmd(self):
        """Nix et nixos-anywhere dans la VM, sur le moule d'aidev.

        Trois gestes : l'installateur amont, les fonctions expérimentales que
        les flakes réclament, puis nixos-anywhere dans le profil de
        l'utilisateur. La VM devient alors une machine d'où l'on INSTALLE
        NixOS ailleurs — elle-même reste sur sa distribution.

        Chaque pose est bornée par « timeout » et privée d'entrée standard,
        pour la raison qui vaut pour toute la phase « before » : « || true »
        couvre l'échec, pas l'ATTENTE, et un installateur qui pose une
        question resterait pendu sur un SSH sans terminal.

        Nix est appelé par son CHEMIN ABSOLU. Le PATH de cette commande
        distante a été figé à l'ouverture du shell SSH, avant que
        l'installateur ne pose quoi que ce soit ; « nix » nu rendrait 127 sans
        dire que rien n'a été installé. Les fonctions expérimentales sont
        redonnées sur la ligne de commande en plus d'être écrites dans
        /etc/nix/nix.conf : l'écriture demande sudo et peut échouer, l'appel
        doit réussir quand même.
        """
        nix = "/nix/var/nix/profiles/default/bin/nix"
        outil = "$HOME/.nix-profile/bin/nixos-anywhere"

        def pose(cmd, secondes):
            return f"timeout {secondes} sh -c {shlex.quote(cmd)} </dev/null || true; "

        conf = (
            "sudo mkdir -p /etc/nix 2>/dev/null || true; "
            f"grep -qF {shlex.quote(self._QEMU_NIX_CONF_LINE)}"
            " /etc/nix/nix.conf 2>/dev/null"
            f" || echo {shlex.quote(self._QEMU_NIX_CONF_LINE)}"
            " | sudo tee -a /etc/nix/nix.conf >/dev/null || true; "
            "sudo systemctl restart nix-daemon 2>/dev/null || true; "
        )
        installe = (
            f'[ -x "{nix}" ] && timeout 900 "{nix}"'
            " --extra-experimental-features"
            f" {shlex.quote(self._QEMU_NIX_FEATURES)}"
            f" profile install {shlex.quote(self._QEMU_NIXANYWHERE_FLAKE)}"
            " </dev/null >/dev/null 2>&1 || true; "
        )
        return (
            f'echo "== {t("nix + nixos-anywhere")} =="; '
            + pose(self._QEMU_NIX_UPSTREAM, 900)
            + conf
            + installe
            # Rien n'est ajouté à ~/.bashrc, et c'est délibéré : l'installateur
            # écrit lui-même /etc/bash.bashrc, /etc/profile.d/nix.sh et les
            # fichiers zsh et fish. Une ligne de plus dans le ~/.bashrc de
            # l'utilisateur serait posée APRÈS le « return » que ce fichier
            # exécute pour tout shell non interactif — donc jamais atteinte par
            # « ssh hôte 'commande' », le seul cas qu'elle prétendait couvrir.
            #
            # Le verdict porte sur le BINAIRE, pas sur le code de retour des
            # poses : toutes rendent 0 par construction.
            + f'[ -x "{outil}" ]'
            f' && echo "  {t("nixos-anywhere ready")}"'
            f' || echo "  {t("nixos-anywhere missing, see the log above")}"; '
        )

    def _qemu_tools_remote_cmd(self, tools, prod=False, phase="before", ai_agent=""):
        """Bloc des outils cochés pour cette PHASE, du plus utile au plus lourd.

        « before » : posé avant le clone. Chaque outil s'y garde lui-même —
        aucun ne fait échouer les autres, ni l'installation d'ERPLibre.

        « after » : la compilation mobile, qui vient après l'installation dont
        elle dépend, et qui elle NE se garde PAS. C'est le contrat demandé : une
        VM dont l'application ne compile pas doit être rouge."""
        if phase == "after":
            # Un seul bloc pour toutes les options : voir
            # _qemu_after_remote_cmd. « aidev » y entre bien qu'il soit déclaré
            # « before » — ses installations le sont, son complément non.
            return self._qemu_after_remote_cmd(tools, prod)
        blocks = {
            # En tête : quelques secondes de curl, contre des minutes pour un
            # IDE. Ce qui échoue vite se voit tôt.
            "aidev": lambda: self._qemu_aidev_remote_cmd(ai_agent),
            "nixanywhere": self._qemu_nixanywhere_remote_cmd,
            "gnome_ext": self._qemu_gnome_ext_remote_cmd,
            "pycharm": lambda: self._qemu_pycharm_remote_cmd(prod),
            "android": self._qemu_android_studio_remote_cmd,
        }
        return "".join(fn() for k, fn in blocks.items() if k in (tools or ()))

    def _qemu_editor_pkg(self):
        """Paquet de l'éditeur de l'hôte, à installer dans la VM.

        L'éditeur atteint déjà la VM par deux chemins, tous deux posés par
        deploy_qemu.py : « core.editor » dans son ~/.gitconfig, et la ligne
        « éditer le serveur » du guide de connexion. Encore faut-il que le
        binaire y soit — les images cloud n'ont ni nano ni vim garantis, et
        certaines n'ont même pas vi. On l'ajoute donc aux outils d'amorçage, avec
        curl, git et make, là où les dépôts viennent d'être rafraîchis.

        La table des éditeurs vit dans deploy_qemu.py : une seule autorité décide
        du paquet installé, de la commande affichée et de core.editor. Sans
        module importable, on n'installe rien plutôt que de deviner un nom."""
        try:
            mod = self._qemu_import_module()
            return mod.vm_editor(mod.invoking_home())[0]
        except Exception:
            return ""

    def _qemu_editor_suffix(self):
        """« vim » -> « vim » précédé d'une espace, rien du tout sinon.

        La liste des outils d'amorçage est une chaîne shell entre apostrophes :
        y concaténer une chaîne vide sans précaution laisserait une espace en
        trop, inoffensive mais visible dans chaque log d'installation."""
        pkg = self._qemu_editor_pkg()
        return f" {pkg}" if pkg else ""

    # mise ne publie de binaire que pour ces architectures : 46 assets à la
    # v2026.8.4, aucun s390x — son propre script d'installation refuse cette
    # plateforme. Ailleurs, le choix « mise » est sans objet et on reste sur
    # pyenv, ce que le formulaire et l'invite disent avant de déployer.
    QEMU_MISE_ARCHES = ("amd64", "arm64")

    def _qemu_mise_remote_cmd(self, python_provider):
        """Pose mise DANS la VM et fixe EL_PYTHON_PROVIDER pour l'installation.

        mise s'installe par défaut dans ~/.local/bin, qui n'est PAS dans le
        PATH d'un « ssh hôte 'commande' » : ni ~/.profile ni ~/.bashrc n'y sont
        lus. On le pose donc dans /usr/local/bin, présent dans le PATH par
        défaut — même raison que pour cargo et rustc.

        Sans mise utilisable, rien n'est écrit : lib_python_provider.sh
        retombe alors sur pyenv toute seule.

        L'installateur est téléchargé dans un fichier, PUIS exécuté. Dans
        « curl … | sh || repli », le statut du tube est celui de sh, qui rend
        0 sur une entrée vide : sans pipefail, le repli ne se déclencherait
        jamais, et un téléchargement raté passerait pour une pose réussie. Le
        statut de curl, lu seul, distingue les deux échecs — rien obtenu,
        ou un installateur qui a échoué — et chacun a son message. Aucun ne
        fait tomber « set -e » : ils sont testés dans un « if ».

        Le fichier ne s'obtient que de mktemp : un nom aléatoire, créé par ce
        compte seul. Sans mktemp, rien n'est téléchargé. Un nom fixe dans
        /tmp, qu'un autre compte peut créer d'avance, serait exécuté par
        root."""
        if python_provider == "pyenv":
            # Explicite : même si mise se trouvait déjà dans l'image, on ne
            # l'utilise pas. Sans cela le mode « auto » du dépôt le prendrait.
            return "export EL_PYTHON_PROVIDER=pyenv; "
        if python_provider != "mise":
            return ""
        return (
            f'echo "== {t("Installing mise (precompiled Python)")} =="; '
            "if command -v mise >/dev/null 2>&1; then "
            'echo "   mise: $(mise --version)"; '
            "else "
            # L'affectation est DANS la condition : un mktemp qui échoue prend
            # la branche du téléchargement impossible au lieu de faire tomber
            # « set -e ». `f` y reste vide, et « rm -f "" » rend 0.
            "if ! f=$(mktemp 2>/dev/null) "
            '|| ! curl -fsSL https://mise.run -o "$f"; then '
            'echo "   ⚠ '
            + t("mise download impossible (network or cache): pyenv will take over")
            + '"; '
            # La variable est passée À sudo, pas exportée avant : « sudo -E »
            # dépend de env_reset dans sudoers et n'est pas garanti.
            + 'elif ! sudo MISE_INSTALL_PATH=/usr/local/bin/mise sh "$f"'
            " </dev/null; then "
            + f'echo "   ⚠ {t("mise installer failed: pyenv will take over")}"; '
            + 'fi; rm -f "$f"; '
            "fi; "
            # « auto », et non « mise » : si l'installation ci-dessus a échoué,
            # lib_python_provider.sh doit pouvoir retomber sur pyenv.
            "export EL_PYTHON_PROVIDER=auto; "
        )
