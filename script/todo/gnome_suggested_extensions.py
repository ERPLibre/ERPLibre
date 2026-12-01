#!/usr/bin/env python3
# © 2026 TechnoLibre (http://www.technolibre.ca)
# License AGPL-3.0 or later (http://www.gnu.org/licenses/agpl)
"""Les extensions GNOME suggérées au développeur, et le bloc shell qui les
pose.

Une seule liste pour trois lecteurs : l'installation d'une VM QEMU
(QemuInstallMixin, par ssh), TODO › ERPLibre Home › Extensions GNOME
suggérées (sur ce poste) et le docteur d'ERPLibre Home
(erplibre_home_doctor), qui propose le lot quand l'extension tracker
manque. Bibliothèque standard seulement : le docteur l'importe sans les
dépendances de TODO.

Les blocs shell reçoivent leur fonction de traduction `tr` : chaque
appelant passe la sienne, si bien qu'une traduction remplacée chez lui
l'est dans le bloc.
"""

import shutil

# L'extension que l'extension ERPLibre Home pilote pour les minuteurs.
TRACKER_UUID = "tracker@aliakseiz.github.com"

# (binaire cherché, clé de PKGS), dans l'ordre où remote_cmd teste les
# gestionnaires : la liste affichée avant confirmation est celle que le
# bloc shell installe ensuite.
PACKAGE_MANAGERS = (
    ("apt-get", "apt"),
    ("dnf", "dnf"),
    ("zypper", "zypper"),
    ("pacman", "pacman"),
)


def package_manager(which=None):
    """La clé de PKGS du premier gestionnaire de PACKAGE_MANAGERS présent
    d'après `which` (shutil.which par défaut, lu à l'appel), ou None."""
    which = which or shutil.which
    return next(
        (cle for binaire, cle in PACKAGE_MANAGERS if which(binaire)), None
    )


def local_cmd(tr, which=None):
    """Le bloc de remote_cmd tel que TODO le lance sur ce poste : précédé de
    « sudo -v » quand un gestionnaire de paquets est présent, pour que le
    mot de passe se demande une fois, au terminal, et qu'un refus arrête
    tout ; seul sinon, réduit aux extensions du site."""
    bloc = remote_cmd(tr)
    return f"sudo -v && {{ {bloc}}}" if package_manager(which) else bloc


# Extensions GNOME suggérées, par gestionnaire de paquets. Les noms ne sont
# pas les mêmes d'une famille à l'autre (« dashtodock » sur Debian,
# « dash-to-dock » sur Fedora), et aucune liste n'existe en entier partout.
#
# D'où l'installation UNE PAR UNE : apt, dnf, zypper et pacman échouent tous
# sur la commande ENTIÈRE dès qu'un seul nom est inconnu. Un paquet absent
# est donc annoncé et sauté, au lieu de faire tomber les autres avec lui.
PKGS = {
    "apt": (
        "gnome-shell-extension-manager",
        "gnome-tweaks",
        "gnome-shell-extensions",
        "gnome-shell-extension-dashtodock",
        "gnome-shell-extension-appindicator",
        "gnome-shell-extension-caffeine",
    ),
    "dnf": (
        "gnome-extensions-app",
        "gnome-tweaks",
        "gnome-shell-extension-dash-to-dock",
        "gnome-shell-extension-appindicator",
        "gnome-shell-extension-caffeine",
        "gnome-shell-extension-user-theme",
    ),
    "zypper": (
        "gnome-shell-extensions",
        "gnome-tweaks",
        "gnome-shell-extension-dash-to-dock",
        "gnome-shell-extension-appindicator",
    ),
    "pacman": (
        "extension-manager",
        "gnome-tweaks",
        "gnome-shell-extensions",
    ),
}

# Extensions demandées nommément, par leur UUID sur extensions.gnome.org.
# Aucune n'est empaquetée par une distribution : on passe donc par le site.
#
# L'archive dépend de la version de GNOME Shell, et ce n'est pas une
# précaution de principe : le même point d'entrée sert une archive
# différente selon la version — gTile v59 pour GNOME 46, v62 pour
# GNOME 48, v52 pour GNOME 3.38.
# Une URL figée poserait donc, tôt ou tard, une archive faite pour une
# autre version.
#
# Ce que le site fait d'une version qu'il ne connaît PAS : il sert
# l'archive la plus récente, il ne répond pas 404. Sans conséquence
# fâcheuse pour autant : GNOME Shell refuse de CHARGER une extension dont
# metadata.json ne déclare pas la version courante. Une archive mal
# appariée reste donc inerte et affichée « obsolète » dans le gestionnaire
# — elle ne casse pas la session.
UUIDS = (
    "gTile@vibou",
    "freon@UshakovVasilii_Github.yahoo.com",
    TRACKER_UUID,
)

SITE = "https://extensions.gnome.org/download-extension"


def site_cmd(tr):
    """Installe les extensions nommées depuis extensions.gnome.org.

    Celles-là, on les ACTIVE — à la différence des paquets de la
    distribution, dont on ne connaît pas l'UUID. Deux raisons : le site
    rend l'archive faite pour le GNOME Shell du poste visé, et une archive
    mal appariée n'est de toute façon jamais chargée par GNOME, qui
    compare metadata.json à sa propre version. Ce
    n'est donc pas l'activation qui peut casser une session.

    Le tout dans un groupe gardé : ni une panne de réseau ni une extension
    retirée du site ne doivent faire échouer une installation d'une heure.

    Deux échecs, deux messages. Un téléchargement raté — réseau coupé,
    cache qui n'a pas l'archive — n'apprend rien sur la version de GNOME :
    le site sert une archive même à une version qu'il ne connaît pas. Seul
    un refus de « gnome-extensions install » la met en cause. Et l'appel à
    se reconnecter ne vient que si au moins une extension a été posée :
    sans quoi il n'y a rien à charger.
    """
    uuids = " ".join(UUIDS)
    site = SITE
    return (
        "{ "
        # « gnome-shell --version » rend « GNOME Shell 48.2 » : le dernier
        # champ suffit, et évite une expression régulière à rallonge.
        "v=$(gnome-shell --version 2>/dev/null | awk '{print $NF}'); "
        'if [ -z "$v" ]; then '
        + f'echo "   {tr("GNOME Shell not found, site extensions skipped")}"; '
        + "else "
        # Le site attend le numéro MAJEUR depuis GNOME 40 (« 48 ») et
        # « majeur.mineur » avant (« 3.38 ») : sans la bonne forme, il ne
        # renvoie aucune archive.
        "maj=${v%%.*}; "
        'if [ "$maj" -ge 40 ] 2>/dev/null; then sv="$maj"; '
        'else sv=$(echo "$v" | cut -d. -f1,2); fi; '
        # gnome-extensions écrit dans ~/.local/share, mais l'activation
        # passe par GSettings : sans bus de session — le cas d'un
        # « ssh hôte commande » — dconf ne peut rien écrire.
        # dbus-run-session en fournit un le temps de l'appel, et
        # l'écriture atterrit bien dans le dconf de l'utilisateur.
        'gx() { if [ -z "$DBUS_SESSION_BUS_ADDRESS" ] && '
        "command -v dbus-run-session >/dev/null 2>&1; then "
        'dbus-run-session -- gnome-extensions "$@"; '
        'else gnome-extensions "$@"; fi; }; '
        # `n` compte les extensions réellement posées.
        + f"n=0; for u in {uuids}; do "
        # L'archive ne va que dans un nom tiré par mktemp, créé par ce
        # compte seul : un nom fixe dans /var/tmp, ouvert à tous, pourrait
        # y être posé d'avance par un autre. L'affectation est DANS la
        # condition, si bien qu'un mktemp qui échoue ne fait pas tomber
        # « set -e » ; « z » reste alors vide, et l'extension est sautée
        # comme un téléchargement raté, sans rien à effacer.
        + "if ! z=$(mktemp -p /var/tmp gext-XXXX.zip 2>/dev/null); "
        + 'then z=""; fi; '
        + 'if [ -z "$z" ] || ! curl -fsSL --max-time 120 "'
        + site
        + '/$u.shell-extension.zip?shell_version=$sv" -o "$z"; then '
        + f'echo "   ⚠ {tr("download impossible (network or cache):")} '
        + '$u"; '
        + 'elif ! gx install --force "$z" >/dev/null 2>&1; then '
        + f'echo "   {tr("not available for this GNOME, skipped:")} '
        + '$u (GNOME $sv)"; '
        + "else "
        + 'gx enable "$u" >/dev/null 2>&1 || true; n=$((n+1)); '
        + f'echo "   {tr("installed and enabled:")} $u"; '
        + 'fi; if [ -n "$z" ]; then rm -f "$z"; fi; done; '
        + 'if [ "$n" -gt 0 ]; then '
        + f'echo "   {tr("log out and back in to load them")}"; fi; '
        + "fi; } || true; "
    )


def remote_cmd(tr):
    """Pose les extensions GNOME suggérées.

    Deux sources, et deux politiques, pour une raison :
      - les paquets de la DISTRIBUTION sont installés sans être activés. On
        ne connaît pas leur UUID de façon fiable, et activer à l'aveugle une
        extension incompatible avec la version de GNOME Shell laisse la
        session sur un écran noir — panne qu'on ne diagnostique pas depuis
        une console série. Le gestionnaire graphique est posé pour choisir ;
      - les extensions nommées par leur UUID sont, elles, ACTIVÉES : le site
        rend l'archive faite pour ce GNOME-là, et une archive mal appariée
        n'est jamais chargée par GNOME plutôt que de casser la session.
    """
    pkgs = PKGS
    return (
        f'echo "== {tr("Suggested GNOME extensions")} =="; '
        "if command -v apt-get >/dev/null 2>&1; then "
        f"EXT='{' '.join(pkgs['apt'])}'; "
        "I='sudo DEBIAN_FRONTEND=noninteractive apt-get "
        "-o DPkg::Lock::Timeout=600 install -y'; "
        "elif command -v dnf >/dev/null 2>&1; then "
        f"EXT='{' '.join(pkgs['dnf'])}'; I='sudo dnf install -y'; "
        "elif command -v zypper >/dev/null 2>&1; then "
        f"EXT='{' '.join(pkgs['zypper'])}'; "
        "I='sudo zypper --non-interactive install "
        "--auto-agree-with-licenses'; "
        "elif command -v pacman >/dev/null 2>&1; then "
        f"EXT='{' '.join(pkgs['pacman'])}'; "
        "I='sudo pacman -S --needed --noconfirm'; "
        'else EXT=""; fi; '
        'for p in $EXT; do $I "$p" >/dev/null 2>&1 '
        f'|| echo "   {tr("not in the repos, skipped:")} $p"; done; '
        f'echo "   {tr("Enable them from Extension Manager, or:")} '
        'gnome-extensions enable <uuid>"; ' + site_cmd(tr)
    )
