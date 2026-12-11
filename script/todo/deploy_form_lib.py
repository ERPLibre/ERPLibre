#!/usr/bin/env python3
# © 2021-2026 TechnoLibre (http://www.technolibre.ca)
# License AGPL-3.0 or later (http://www.gnu.org/licenses/agpl)
"""Socle commun des formulaires de déploiement (QEMU/KVM et Proxmox VE).

Ce fichier existe pour une raison simple : les deux formulaires posent les
mêmes questions de fond — combien de processeurs, combien de mémoire, quel
disque, quelles machines, et montre-moi le plan avant de lancer. Seul CE QUI
VARIE reste dans les fichiers de formulaire : le catalogue et les options
propres à chaque hyperviseur.

Trois couches, du plus sûr au plus fragile :

1. La LOGIQUE PURE (lecture d'une taille, d'un entier, calcul du plan et des
   totaux, assemblage de la spec). Aucune dépendance à Textual, donc
   vérifiable sans terminal — c'est là que vivent les pièges déjà payés :
   « 128G » qui rendait 0, une spec qui perdait une clé.
2. Le SOCLE VISUEL : les règles CSS que les deux formulaires partagent, et les
   fabriques des sélecteurs « préréglages + saisie libre ».
3. La VUE DE PROGRESSION (`run_deploy_progress`), déjà générique : elle prend
   des travaux « (id, nom, argv) » et rend « (nom, code, sortie, durée) ».
   Elle ne sait rien de libvirt ni de qm, et sert donc les deux tels quels.

Compatibilité : `qemu_deploy_form` réexporte ce module, si bien que les
appelants historiques (`from script.todo.qemu_deploy_form import parse_ram`)
continuent de fonctionner.
"""

import os
import re
import time

from script.posture.registry import DEFAULT_POSTURE
from script.vm.backend import LIBVIRT

try:
    from script.todo.todo_i18n import t
except Exception:  # pragma: no cover - repli si i18n indisponible

    def t(key: str) -> str:
        return key


# --------------------------------------------------------------------------- #
# Logique pure — aucune dépendance à Textual, testable telle quelle
# --------------------------------------------------------------------------- #
def version_key(version) -> tuple:
    """Clé de tri d'une version : ses nombres comparés comme des nombres.

    « 9 » vient avant « 10 » et « 24.04 » avant « 26.04 », là où un tri de
    chaînes mettrait « 10 » devant « 9 ». Un nom (« tumbleweed », « latest »)
    vient après les numéros. Chaque morceau rend un triplet de même forme,
    donc deux clés se comparent toujours."""
    return tuple(
        (0, int(part), "") if part.isdigit() else (1, 0, part.lower())
        for part in re.findall(r"\d+|\D+", str(version))
    )


def catalog_order(entries) -> list:
    """Le catalogue tel que le formulaire le liste : par système, en ordre
    alphabétique, puis par version, puis par architecture."""
    return sorted(
        entries,
        key=lambda e: (
            str(e["distro"]).lower(),
            version_key(e["version"]),
            str(e["arch"]),
        ),
    )


def entry_key(entry) -> tuple:
    """Identité stable d'une VM du plan, indépendante de son rang d'affichage :
    surcharges et verrous y survivent quand la sélection change.

    Le quatrième membre est le numéro d'EXEMPLAIRE. Sans lui, deux copies de
    la même entrée de catalogue partageaient une identité : régler la première
    réglait la seconde, et les verrous se marchaient dessus."""
    return (
        entry["distro"],
        entry["version"],
        entry["arch"],
        entry.get("instance", 0),
    )


def copy_name(base: str, instance: int) -> str:
    """Nom du n-ième exemplaire. Le premier garde le nom du catalogue, pour
    que les déploiements d'avant gardent le leur."""
    return base if not instance else f"{base}-{instance + 1}"


def expand_copies(entries, copies):
    """[entrée] + {clé de base: exemplaires en plus} -> [entrée par VM].

    Chaque exemplaire est une COPIE du dictionnaire, avec son numéro et son
    nom : rien n'est partagé, donc régler l'un ne touche pas l'autre."""
    out = []
    for e in entries:
        base = (e["distro"], e["version"], e["arch"])
        for i in range(1 + max(0, (copies or {}).get(base, 0))):
            item = dict(e)
            item["instance"] = i
            item["name"] = copy_name(e["name"], i)
            out.append(item)
    return out


def parse_disk(value):
    """« 60 », « 60G », « 1T », « 1,5T » -> « <n>G », ou None si invalide.
    Même règle que `TODO._qemu_parse_disk` : tout le reste de la chaîne
    raisonne en gigaoctets."""
    txt = str(value).strip().upper().replace(",", ".")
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


def disk_gb(value) -> int:
    """« 60G » -> 60 (best effort), pour les totaux."""
    parsed = parse_disk(value)
    return int(parsed[:-1]) if parsed else 0


def positive_int(value, fallback):
    """Entier strictement positif, sinon `fallback`.

    Ces valeurs viennent de widgets : une liste déroulante sans choix rend un
    sentinelle, une saisie libre rend du texte, éventuellement vide. Aucun des
    deux ne doit atteindre les totaux, qui les additionnent."""
    try:
        number = int(value)
    except (TypeError, ValueError):
        return fallback
    return number if number > 0 else fallback


def parse_ram(value):
    """« 2048 », « 128G », « 1,5G » -> mébioctets, ou 0 si invalide.

    Les valeurs proposées s'affichent en G — « 2G », « 16G » — alors que la
    saisie libre comptait en Mo. Taper « 128G », ce que l'affichage invite à
    faire, rendait 0 : la surcharge était alors RETIRÉE et la VM revenait à la
    valeur du catalogue, sans un mot. On accepte donc les deux écritures, un
    nombre nu restant des mébioctets."""
    txt = str(value or "").strip().upper().replace(",", ".")
    factor = 1
    if txt.endswith("GI"):
        factor, txt = 1024, txt[:-2]
    elif txt.endswith(("G", "T")):
        factor = 1024 * (1024 if txt.endswith("T") else 1)
        txt = txt[:-1]
    elif txt.endswith(("M", "MI")):
        txt = txt.rstrip("IM")
    try:
        mib = int(float(txt) * factor)
    except ValueError:
        return 0
    return mib if mib > 0 else 0


def balloon_max(value, vms, floor=0, desktop=""):
    """Champ « RAM max (ballon) » -> (Mo, message d'erreur).

    Vide : (0, "") — pas de plafond, la VM démarre comme avant. Lu par
    parse_ram, il doit couvrir la RAM de CHAQUE VM : un plafond sous la RAM
    serait refusé par libvirt (currentMemory > memory). Une VM dont la RAM
    l'égale le reçoit sans marge, c'est-à-dire sans changement.

    La RAM comparée est celle que recevra la VM, plancher d'un bureau
    compris (`desktop_ram` avec `floor`, `desktop` étant le type commun
    d'une VM qui n'en porte pas) : _qemu_build_deploy_parts compare le
    plafond à cette valeur-là et l'abandonne s'il ne la dépasse pas.
    """
    if not str(value or "").strip():
        return 0, ""
    mib = parse_ram(value)
    if not mib:
        return 0, t("RAM max (balloon): unreadable value")
    rams = [
        positive_int(desktop_ram(vm.get("ram"), vm.get("desktop", desktop), floor), 0)
        for vm in vms or ()
    ]
    plus_haute = max(rams, default=0)
    if mib < plus_haute:
        return 0, (
            t("RAM max (balloon) is below the RAM of a VM")
            + f" ({mib} < {plus_haute} Mo)"
        )
    return mib, ""


def balloon_min(value, vms):
    """Champ « RAM min (ballon) » de Proxmox -> (Mo ou None, erreur).

    Vide : (None, "") — aucun « --balloon », le défaut de Proxmox. « 0 » :
    (0, "") — la VM n'a pas de périphérique ballon. Sinon lu par parse_ram,
    il ne doit dépasser la RAM d'AUCUNE VM : Proxmox refuse balloon >
    memory, et accepte l'égalité. La RAM comparée est `vm["ram"]` tel quel :
    les rangées de Proxmox portent déjà le plancher d'un bureau, posé par
    apply_profile avec min_ram.
    """
    brut = str(value or "").strip()
    if not brut:
        return None, ""
    if brut == "0":
        return 0, ""
    mib = parse_ram(brut)
    if not mib:
        return None, t("RAM min (balloon): unreadable value")
    rams = [positive_int(vm.get("ram"), 0) for vm in vms or ()]
    plus_basse = min((r for r in rams if r), default=0)
    if plus_basse and mib > plus_basse:
        return None, (
            t("RAM min (balloon) is above the RAM of a VM")
            + f" ({mib} > {plus_basse} Mo)"
        )
    return mib, ""


def hotplug_max(value, vms, floor=0, desktop="", max_ram=0):
    """Champ « RAM à chaud (virtio-mem) » -> (Mo, message d'erreur).

    Vide : (0, "") — pas de virtio-mem. Lu par parse_ram, il doit couvrir
    la RAM de démarrage de CHAQUE VM : la plus haute des RAM, plancher d'un
    bureau compris comme pour balloon_max, et `max_ram`, le plafond du
    ballon s'il est donné. Égal à elle, il ne donne aucun périphérique.
    """
    if not str(value or "").strip():
        return 0, ""
    mib = parse_ram(value)
    if not mib:
        return 0, t("RAM hotplug (virtio-mem): unreadable value")
    rams = [
        positive_int(desktop_ram(vm.get("ram"), vm.get("desktop", desktop), floor), 0)
        for vm in vms or ()
    ]
    boot = max(rams + [positive_int(max_ram, 0)])
    if mib < boot:
        return 0, (
            t("RAM hotplug (virtio-mem) is below the RAM max of a VM")
            + f" ({mib} < {boot} Mo)"
        )
    return mib, ""


def apply_profile(entries, profile, base_vcpus, host_cpu, custom=None, desktop=""):
    """Applique le profil de ressources aux entrées choisies.

    Reproduit à l'identique `TODO._qemu_prompt_resources` : un multiplicateur
    monte la RAM minimale du catalogue et les vCPU en se bornant aux cœurs de
    l'hôte ; « custom » impose les mêmes valeurs à tout le parc, une valeur
    absente gardant celle du catalogue."""
    out = []
    for e in entries:
        if profile == "custom":
            cus = custom or {}
            ram = positive_int(cus.get("ram"), e["ram"])
            disk = parse_disk(cus.get("disk")) or e["disk"]
            vcpus = positive_int(cus.get("vcpus"), base_vcpus)
        else:
            mult = int(profile)
            ram = e["ram"] * mult
            disk = e["disk"]
            vcpus = min(base_vcpus * mult, host_cpu)
        out.append(
            {
                "name": e["name"],
                "distro": e["distro"],
                "version": e["version"],
                "arch": e["arch"],
                "ram": ram,
                "disk": disk,
                "vcpus": vcpus,
                # Type de VM (« » = serveur). Il vit sur la VM et non sur la
                # spec entière depuis qu'il se choisit machine par machine ;
                # `desktop` n'est plus que le défaut commun.
                "desktop": desktop,
                # Branche ERPLibre. Même raison : « » signifie « celle du
                # formulaire », et une surcharge la remplace pour cette VM.
                "branch": "",
                # Profil d'installation (« ERPLibre + Odoo 18 »). Même
                # convention : « » = celui du formulaire.
                "install_cmd": "",
                # Libelle du profil, pour que le recapitulatif puisse dire
                # « Odoo 18 » sans connaitre la liste des profils.
                "install_label": "",
            }
        )
    return out


def apply_overrides(vms, entries, overrides):
    """Réapplique les réglages par VM (nom, vCPU, RAM, disque) après un
    recalcul du profil. `overrides` est indexé par `entry_key`."""
    for vm, e in zip(vms, entries):
        for field, value in (overrides.get(entry_key(e)) or {}).items():
            vm[field] = value
    return vms


def clean_hostname(value):
    """Nom d'hote valide (RFC 1123) tire de la saisie, ou None.

    Le nom d'une VM devient son NOM D'HOTE : une majuscule ou un point de
    trop et cloud-init l'ignore en silence, la machine reste « ubuntu ».
    Mieux vaut refuser ici que le decouvrir sur une VM deja deployee."""
    txt = str(value or "").strip().lower()
    if not txt or len(txt) > 63:
        return None
    if not re.fullmatch(r"[a-z0-9]([a-z0-9-]*[a-z0-9])?", txt):
        return None
    return txt


# Compte de la VM : UN pour tout le déploiement. Le mot de passe par défaut
# est public ; un autre ne vit qu'en mémoire du processus todo, et seule son
# empreinte SHA-512 crypt atteint la spec et la commande de création.
VM_USER_DEFAULT = "erplibre"
VM_PASSWORD_DEFAULT = "erplibre"
# Fichier root 0600 de l'invité où arrive le mot de passe en clair, par
# l'entrée standard de ssh. Le bloc GNOME Remote Desktop le relit, puis le
# retire sauf si l'option « garder dans la VM » est cochée.
VM_LOGIN_FILE = "/etc/erplibre/vm-password"
VM_LOGIN_READ_CMD = f"sudo cat {VM_LOGIN_FILE}"

# Noms déjà pris dans l'invité. Un COMPTE que l'image, le système ou un
# service déclarent : cloud-init le reprendrait au lieu d'en créer un, avec
# ses groupes et son shell, et un service qui crée le sien au besoin (« git »
# de Forgejo) tournerait sous le compte de connexion. Un GROUPE qui existe
# déjà, dont ceux que la création donne au compte (deploy_qemu.user_groups,
# GPU_GROUPS) : useradd refuse un compte qui porterait son nom, et la VM
# démarre sans compte, donc injoignable.
VM_USER_RESERVED = frozenset(
    (
        "root",
        "nixos",
        "ubuntu",
        "debian",
        "fedora",
        "arch",
        "admin",
        "postgres",
        "gnome-remote-desktop",
        "cloud-user",
        "almalinux",
        "rocky",
        "opensuse",
        "daemon",
        "bin",
        "sys",
        "nobody",
        "sshd",
        "gdm",
        "lightdm",
        # Comptes de service que posent les scripts d'installation.
        "git",
        "ntfy",
        "asterisk",
        "elqcache",
        # Groupes présents sur les images, ou créés pour le compte.
        "adm",
        "audio",
        "cdrom",
        "dialout",
        "disk",
        "input",
        "kvm",
        "libvirt",
        "plugdev",
        "render",
        "sudo",
        "tty",
        "users",
        "video",
        "wheel",
    )
)

# Alphabet du générateur : lettres et chiffres sans les caractères qui se
# confondent à la lecture (0 O 1 l I). Ni guillemet, ni « $ », ni espace : la
# valeur traverse un shell et se tape dans un client RDP.
_VM_PASSWORD_LETTERS = "abcdefghijkmnopqrstuvwxyzABCDEFGHJKLMNPQRSTUVWXYZ"
VM_PASSWORD_ALPHABET = _VM_PASSWORD_LETTERS + "23456789"
VM_PASSWORD_LENGTH = 16


def validate_vm_user(name):
    """Message d'erreur (traduit) pour un nom de compte refusé, ou None.

    Le nom atteint le YAML de cloud-init, le preseed et une ligne sudoers
    sans guillemets : seule la forme POSIX courte passe, première lettre
    minuscule ou « _ », 32 caractères au plus. Un nom de compte ou de
    groupe déjà pris dans l'invité est refusé (VM_USER_RESERVED)."""
    txt = str(name or "")
    if not txt:
        return t("The VM user cannot be empty.")
    if not re.fullmatch(r"[a-z_][a-z0-9_-]{0,31}", txt):
        return t(
            "Invalid VM user: lowercase letters, digits, '_' and '-',"
            " starting with a letter or '_', 32 characters at most."
        )
    if txt in VM_USER_RESERVED:
        return t(
            "This name is already taken by an account or a group of the images: {name}"
        ).format(name=txt)
    return None


def vm_login_value_error(password):
    """Message d'erreur (traduit) pour un mot de passe refusé, ou None.

    Le clair voyage sur une ligne (printf '%s\\n' vers l'entrée standard de
    ssh) et grdctl le reçoit en argument : un caractère de contrôle couperait
    la ligne, un « - » en tête se lirait comme une option. L'empreinte, elle,
    accepte tout."""
    txt = str(password or "")
    if not txt:
        return t("The VM password cannot be empty.")
    if any(ord(c) < 32 or ord(c) == 127 for c in txt):
        return t("The VM password cannot contain control characters.")
    if txt.startswith("-"):
        return t("The VM password cannot start with '-'.")
    return None


class VmSecret(str):
    """Mot de passe en clair dont repr() ne montre rien.

    Une trace qui affiche les variables locales de chaque cadre (celle de
    Textual, rich.traceback avec show_locals) passe par repr() ; une
    tranche aussi, quand la valeur dépasse la longueur qu'elle affiche, d'où
    __getitem__ qui rend encore un VmSecret. Toute autre opération (f-string,
    concaténation, encodage, str()) rend une str ordinaire : le masque ne
    protège que l'objet tenu en mémoire, pas ce qu'on en tire."""

    __slots__ = ()

    def __repr__(self):
        return "'<VM password>'"

    def __getitem__(self, key):
        return VmSecret(str.__getitem__(self, key))


def generate_vm_password(length=VM_PASSWORD_LENGTH):
    """Mot de passe aléatoire de `length` caractères tirés par `secrets`
    dans VM_PASSWORD_ALPHABET. Le premier est une lettre : une valeur qui
    commence par « - » se lirait comme une option sur une ligne de
    commande."""
    import secrets

    length = max(int(length), 1)
    return secrets.choice(_VM_PASSWORD_LETTERS) + "".join(
        secrets.choice(VM_PASSWORD_ALPHABET) for _ in range(length - 1)
    )


def vm_name(base, desktop, suffixes):
    """Nom de VM, suffixé du bureau quand il y en a un.

    Le nom sert de nom d'hôte ET de clé de collision : une VM graphique et sa
    jumelle serveur doivent donc porter des noms différents, sinon la seconde
    est signalée « existe déjà » et silencieusement ignorée. Idempotent, le
    nom étant recalculé à chaque frappe."""
    suffix = (suffixes or {}).get(desktop or "")
    if not suffix or base.endswith(f"-{suffix}"):
        return base
    return f"{base}-{suffix}"


# Adresse stable d'une VM : deux mécanismes indépendants, que deploy_qemu.py
# active tous les deux par défaut. La réservation DHCP vit sur l'HÔTE, dans le
# réseau libvirt ; le bail gardé vit dans l'INVITÉ, qui ne le relâche plus à
# l'arrêt. Une seule question les règle ensemble : (valeur, libellé à
# traduire), dans l'ordre où le formulaire les propose.
STABLE_IP_DEFAULT = "both"
STABLE_IP_CHOICES = (
    ("both", "DHCP reservation and kept lease"),
    ("reservation", "DHCP reservation only"),
    ("lease", "Kept lease only"),
    ("none", "Neither: the address may change on reboot"),
)


def stable_ip_choice(value):
    """La réponse reconnue, ou le défaut pour une valeur absente ou inconnue.

    Une spec écrite avant la question n'a pas la clé : elle reçoit les deux
    mécanismes, comme une commande deploy_qemu.py lancée sans option.
    """
    return value if value in dict(STABLE_IP_CHOICES) else STABLE_IP_DEFAULT


def stable_ip_flags(value):
    """Les options deploy_qemu.py qui retirent ce que la réponse écarte.

    Le défaut n'ajoute rien : les deux mécanismes sont déjà ceux de
    deploy_qemu.py, et la commande affichée reste courte.
    """
    choix = stable_ip_choice(value)
    flags = []
    if choix in ("lease", "none"):
        flags.append("--no-ip-reservation")
    if choix in ("reservation", "none"):
        flags.append("--no-keep-lease")
    return flags


def stable_ip_label(value):
    """Le libellé, à traduire, d'une réponse ; celui du défaut si inconnue."""
    return dict(STABLE_IP_CHOICES)[stable_ip_choice(value)]


def desktop_ram(ram, desktop, floor):
    """RAM, en Mo, qu'une VM reçoit une fois son type connu.

    Le minimum du catalogue est celui d'un SERVEUR : 1024 Mo pour Debian ou
    Arch. Une VM graphique y loge l'écran de connexion, la session de bureau
    et l'installation d'ERPLibre, sur une image cloud sans swap, et manque de
    mémoire. Elle reçoit donc au moins `floor` ; une valeur déjà au-dessus
    est gardée, un serveur garde la sienne, et `floor` nul ne change rien.
    Une valeur illisible est rendue telle quelle."""
    try:
        ram = int(ram)
    except (TypeError, ValueError):
        return ram
    if desktop and floor and ram < int(floor):
        return int(floor)
    return ram


def raise_desktop_ram(vms, floor):
    """`desktop_ram` appliqué EN PLACE à chaque VM de la liste.

    Rend les VM dont la RAM a été relevée, pour que l'appelant dise ce qu'il
    a changé : une valeur montée en silence se lit au plan comme une erreur
    de saisie."""
    relevees = []
    for vm in vms or ():
        avant = vm.get("ram")
        apres = desktop_ram(avant, vm.get("desktop"), floor)
        if apres != avant:
            vm["ram"] = apres
            relevees.append(vm)
    return relevees


def desktops_for(distro, desktops, by_distro):
    """Clés de `desktops` installables sur `distro`, dans l'ordre reçu.

    `by_distro` est {système: [saveurs]}. Vide, ou muet sur ce système, il ne
    dit rien : toutes les saveurs restent offertes plutôt que d'en retirer à
    l'aveugle. Un système qui y figure avec une liste vide (NixOS) n'en
    reçoit aucune, son installation de bureau n'existant pas."""
    if not by_distro or distro not in by_distro:
        return list(desktops)
    permis = set(by_distro.get(distro) or ())
    return [k for k in desktops if k in permis]


def desktops_for_fleet(distros, desktops, by_distro):
    """Union de `desktops_for` sur les systèmes du parc, dans l'ordre de
    `desktops`. C'est ce qu'offre un choix posé UNE fois pour tout le parc :
    une saveur qu'au moins une VM peut recevoir."""
    offertes = set()
    for d in distros:
        offertes.update(desktops_for(d, desktops, by_distro))
    return [k for k in desktops if k in offertes]


def build_vms(
    entries,
    profile,
    base_vcpus,
    host_cpu,
    custom,
    overrides,
    desktop="",
    suffixes=None,
    by_distro=None,
    min_ram=0,
):
    """Catalogue choisi + profil + surcharges -> liste de VM de la spec.

    `by_distro` ({système: [saveurs]}) ramène au serveur une VM dont le
    système n'installe pas la saveur reçue du choix commun. `min_ram` est le
    plancher de RAM d'une VM graphique (`desktop_ram`)."""
    vms = apply_overrides(
        apply_profile(entries, profile, base_vcpus, host_cpu, custom, desktop),
        entries,
        overrides,
    )
    # APRÈS les surcharges : c'est là seulement que le type de chaque VM est
    # connu, puisqu'il se choisit machine par machine. Le type se règle avant
    # le nom, qui en prend le suffixe, et avant la RAM, qui en dépend.
    for vm in vms:
        if vm.get("desktop") and not desktops_for(
            vm.get("distro"), [vm["desktop"]], by_distro
        ):
            vm["desktop"] = ""
    raise_desktop_ram(vms, min_ram)
    for vm, e in zip(vms, entries):
        if (overrides or {}).get(entry_key(e), {}).get("name"):
            # Nom donne a la main : il gagne, sans suffixe ajoute. Y coller
            # « -gnome » reviendrait a corriger l'utilisateur.
            continue
        vm["name"] = vm_name(vm["name"], vm.get("desktop"), suffixes)
    return vms


def libvirt_orphan(name) -> bool:
    """Un disque qcow2 sans domaine, sur CETTE machine.

    Propre à QEMU/KVM : un Proxmox distant n'a pas ce répertoire, et ses
    disques vivent dans un stockage que seul l'hôte connaît.
    """
    return os.path.exists(f"/var/lib/libvirt/images/{name}.qcow2")


def vm_status(name, domains, orphelin=None):
    """État d'un nom face à l'existant : ('new'|'exists'|'orphan', message).

    Les deux collisions n'ont pas la même gravité — une VM définie est
    ignorée, un qcow2 resté seul bloque deploy_qemu, qui refuse d'écraser
    sans --force. Son effacement est proposé dans le terminal après le
    formulaire (TODO._qemu_offer_orphan_removal) : le formulaire, lui, ne
    peut pas demander le mot de passe de sudo.

    `orphelin` dit comment reconnaître un disque resté seul. Le défaut regarde
    le répertoire de libvirt ; un hyperviseur distant passe le sien, ou
    `lambda _n: False` s'il n'a pas de disque orphelin à craindre."""
    if name in domains:
        return "exists", t("exists - skipped")
    if (orphelin or libvirt_orphan)(name):
        return "orphan", t("orphan disk - deletion offered at launch")
    return "new", ""


def plan_rows(vms, domains, extra_disk_gb=0, orphelin=None):
    """Lignes du tableau du plan : une par VM, avec son état."""
    rows = []
    for vm in vms:
        state, note = vm_status(vm["name"], domains, orphelin)
        rows.append(
            {
                "vm": vm,
                "state": state,
                "note": note,
                "disk_gb": disk_gb(vm["disk"]) + extra_disk_gb,
            }
        )
    return rows


# Les branches qu'on veut voir en premier. « ls-remote » les rend par ordre
# alphabétique : sans elles, une branche de robot (« dependabot/… ») vient en
# tête et serait proposée par défaut. master reçoit le travail fusionné.
BRANCHES_EN_TETE = ("master",)


def branch_default(branches, courante=""):
    """La branche à proposer : celle du DÉPÔT d'abord.

    Déployer avec la branche qu'on a sous les yeux est le cas courant ; à
    défaut « master ». Le premier de la liste alphabétique n'a aucune raison
    d'être un bon défaut : c'est souvent une branche de dependabot.
    """
    liste = list(branches or ())
    if not liste:
        return ""
    for candidate in (courante,) + BRANCHES_EN_TETE:
        if candidate and candidate in liste:
            return candidate
    return liste[0]


def branch_order(branches, courante=""):
    """La liste réordonnée : la branche du dépôt, master, puis le reste, et
    les branches de robot à la fin.

    Une liste de soixante entrées qui commence par six « dependabot/pip/… »
    demande de dérouler pour trouver ce qu'on cherche.
    """
    liste = list(branches or ())
    # Dédoublonnée : la branche du dépôt EST souvent « master », et la voir
    # deux fois de suite ferait douter de la liste.
    tete, vues = [], set()
    for b in (courante,) + BRANCHES_EN_TETE:
        if b and b in liste and b not in vues:
            tete.append(b)
            vues.add(b)
    milieu, robots = [], []
    for b in liste:
        if b in vues:
            continue
        vues.add(b)
        (robots if b.startswith("dependabot/") else milieu).append(b)
    return tete + milieu + robots


def gib(nbytes) -> int:
    """Octets -> Gio entiers. Le plan compte en Go partout ailleurs : mêler
    des unités sur la même ligne de totaux la rendrait illisible."""
    try:
        return int(nbytes) // (1 << 30)
    except (TypeError, ValueError):
        return 0


def disk_note(plan_gb, free_gb, total_gb=0) -> str:
    """« ~50 G / 20 G libres sur 270 G » — la demande, le reste, la capacité.

    La demande seule ne dit pas si ça rentre : c'est le rapprochement qui
    décide, et c'est pourquoi la place s'affiche là même où la demande était
    déjà écrite. Les deux nombres ne sont pas redondants — 20 Go libres sur
    270 se lit autrement que 20 sur 24. Sans mesure (0), on n'invente rien :
    la demande s'affiche seule.
    """
    if not free_gb:
        return f"~{plan_gb} G"
    if not total_gb:
        return f"~{plan_gb} G / {free_gb} G {t('free')}"
    return f"~{plan_gb} G / {free_gb} G {t('free of')} {total_gb} G"


def _depots_declares(version=""):
    """Les dépôts git que les manifestes déclarent, ou [] si on ne sait pas.

    La lecture vit dans le menu du cache, qui la porte déjà ; l'import est
    DIFFÉRÉ pour que le socle des formulaires ne traîne pas ce menu entier
    quand personne ne coupe le réseau. Toute défaillance rend une liste vide :
    le verdict se tait plutôt que d'annoncer des miroirs manquants sur une
    lecture qui a échoué.

    La lecture est BORNÉE à une version d'Odoo : un déploiement n'en installe
    qu'une, et compter les dépôts des autres versions — les dépréciées
    comprises — nomme comme manquants des dépôts que personne ne clonera.
    Vide, celle que le dépôt porte dans « .odoo-version », qui est ce qu'un
    déploiement pose par défaut.
    """
    import os

    try:
        from script.todo.qemu_cache_menu import depots_des_manifestes
    except Exception:
        return []
    racine = os.path.dirname(
        os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    )
    if not version:
        try:
            with open(os.path.join(racine, ".odoo-version"), encoding="utf-8") as fh:
                version = fh.read().strip()
        except OSError:
            version = ""
    try:
        return depots_des_manifestes(racine, version)
    except Exception:
        return []


def motifs_hors_ligne(vms):
    """Ce qu'une coupure fera échouer, en phrases, ou [] si rien ne manque.

    Les deux formulaires la partagent : une VM privée de réseau échoue de la
    même façon quel que soit l'hyperviseur qui la porte, et deux copies de ce
    texte divergeraient au premier ajustement.

    Trois verdicts se complètent, et un seul avertissement les porte — deux
    confirmations d'affilée apprendraient à les enchaîner sans les lire.
    L'appelant ajoute sa propre invite à confirmer.
    """
    from script.qemu import cache_offline

    absentes = cache_offline.suites_absentes(vms)
    # Le verdict par suite se tait dès qu'UNE url est en réserve : il ne voit
    # pas « restricted » ou « -security » absents, qui font pourtant échouer
    # l'installation sur « Unable to locate package », vingt minutes plus tard.
    composants = cache_offline.composants_absents(vms)
    # Ce que les derniers déploiements hors ligne des MÊMES VM ont manqué,
    # moins ce que le cache détient depuis.
    manques = cache_offline.manques_hors_ligne(vms)
    # Un paquet installé hors du journal que lit le cache : son absence ne
    # remonte nulle part, et l'index de sa suite peut être en réserve sans lui.
    paquets = cache_offline.paquets_absents(vms)
    # Les dépôts git déclarés qui n'ont pas de miroir. Une négociation git ne
    # se garde pas : sans miroir, le clone échoue une fois le réseau coupé.
    depots = cache_offline.miroirs_absents(_depots_declares())
    if not (absentes or composants or manques or paquets or depots):
        return []

    motifs = []
    if absentes:
        quoi = ", ".join(f"{d} {v}" for d, v in absentes)
        motifs.append(
            t("cache holds nothing for") + f" {quoi} — " + t("an offline VM will fail")
        )
    for distro, version, manque in composants:
        # Trois au plus : la liste entière tiendrait douze entrées et
        # personne ne lirait la douzième.
        exemples = ", ".join(manque[:3])
        if len(manque) > 3:
            exemples += f" (+{len(manque) - 3})"
        motifs.append(
            t("cache holds no index for")
            + f" {distro} {version} : {exemples} — "
            + t("those packages will not be found")
        )
    if paquets:
        motifs.append(
            t("the cache has no package named")
            + " "
            + ", ".join(paquets)
            + " — "
            + t("an offline VM will not install it")
        )
    if depots:
        # Trois au plus, comme pour les composants : une liste de cinquante
        # dépôts ne se lit pas, et le geste est le même pour tous.
        exemples = ", ".join(depots[:3])
        if len(depots) > 3:
            exemples += f" (+{len(depots) - 3})"
        motifs.append(
            t("these git repositories are not mirrored:")
            + f" {exemples} — "
            + t("an offline VM cannot clone them")
        )
        motifs.append(t("fill them from Cache › Git mirrors"))
    for b in manques:
        heures = int(b["age"] // 3600)
        if heures < 1:
            age = f"{int(b['age'] // 60)} min"
        elif heures < 72:
            age = f"{heures} h"
        else:
            age = f"{heures // 24} " + t("days")
        # « au moins » : l'installation s'arrête au premier manque fatal, ce
        # qui suivait n'a pas été demandé.
        motif = (
            t("the last offline run of")
            + f" {b['nom']} ("
            + t("age:")
            + f" {age}) "
            + t("lacked at least")
            + f" {len(b['manquants'])} "
            + t("addresses")
        )
        # Nommés à part : ils ne se comblent pas par l'entrée « Combler ».
        # Une négociation git se remplit par le miroir, dépôt par dépôt ; le
        # reste est nommé par sa méthode, un GET que le cache ne garde pas
        # n'étant pas un POST.
        extras = []
        if b.get("git"):
            extras.append(
                f"+{len(b['git'])} "
                + t(
                    "git repositories not mirrored: fill"
                    " them from entry 5 of the cache menu"
                )
            )
        if b["jamais"]:
            methodes = sorted({m.upper() for m, _u in b["jamais"]})
            extras.append(
                f"+{len(b['jamais'])} "
                + t("requests the cache never keeps:")
                + " "
                + ", ".join(methodes)
            )
        if extras:
            motif += " (" + "; ".join(extras) + ")"
        if b["selon_journal"]:
            motif += ", " + t("according to the log: a purge can make it wrong")
        motifs.append(motif)
    if manques:
        exemples = [url for b in manques for _m, url in b["manquants"]][:3]
        motifs.append(t("e.g.") + " " + ", ".join(exemples))
        motifs.append(t("fill them from Cache › Fill what offline runs lacked"))
    return motifs


def plan_totals(rows):
    """Totaux des VM RÉELLEMENT créées (les existantes ne consomment rien de
    neuf) : (nb, vcpus, ram_mo, disque_go)."""
    fresh = [r for r in rows if r["state"] != "exists"]
    return (
        len(fresh),
        sum(r["vm"]["vcpus"] for r in fresh),
        sum(r["vm"]["ram"] for r in fresh),
        sum(r["disk_gb"] for r in fresh),
    )


# --------------------------------------------------------------------------- #
# USB : les Stream Deck branchés, passés à la VM dès sa création
# --------------------------------------------------------------------------- #
def usb_eligible(vm) -> bool:
    """Vrai pour une VM graphique qui a un bus USB (toute arch sauf s390x).

    La case vise ERPLibre Home dans l'invité, qui demande une session
    graphique ; une VM serveur ne la reçoit pas."""
    return bool(vm.get("desktop")) and vm.get("arch") != "s390x"


def usb_spice_eligible(vm) -> bool:
    """Vrai pour une VM graphique x86 : virt-install ne pose les
    emplacements de redirection SPICE que là."""
    return usb_eligible(vm) and vm.get("arch", "amd64") in (
        "amd64",
        "x86_64",
    )


def usb_receiver(vms) -> str:
    """Nom de la VM qui reçoit les périphériques de l'hôte : la première
    VM éligible de `vms`, "" s'il n'y en a aucune.

    Un périphérique USB de l'hôte ne sert qu'à UN domaine en marche : libvirt
    refuse de démarrer le second (« in use by … domain … »). Le déploiement
    d'un parc le donne donc à une seule VM ; les autres gardent la
    redirection SPICE, qui ne prend rien à l'hôte."""
    for vm in vms or ():
        if usb_eligible(vm):
            return vm.get("name") or ""
    return ""


def usb_deck_selectors(devs) -> list:
    """Sélecteurs --usb-hostdev des Stream Deck de `devs`
    (qemu_usb.host_usb_devices), dans leur ordre.

    VID:PID quand il est unique — la forme qui survit au rebranchement ;
    « bus.dev » sans zéros de tête quand deux decks identiques sont
    branchés, la seule que libvirt accepte alors. Chaque sélecteur est
    unique."""
    from script.todo.qemu_usb import want_for

    sels = []
    for dev in devs or ():
        if not dev.get("is_deck"):
            continue
        want = want_for(dev, devs)
        sel = (
            f"{want['bus']}.{want['dev']}"
            if want.get("bus") is not None
            else f"{want['vid']}:{want['pid']}"
        )
        if sel not in sels:
            sels.append(sel)
    return sels


def build_spec(vms, domains, form):
    """Assemble la spec finale, dans la forme exacte que produit la CLI."""
    known = set(domains)
    return {
        "res_label": form["res_label"],
        "vms": [vm for vm in vms if vm["name"] not in known],
        "existing": [vm["name"] for vm in vms if vm["name"] in known],
        "ssh_key": form["ssh_key"],
        "timezone": form.get("timezone", ""),
        "desktop": form.get("desktop", ""),
        "vm_tools": tuple(form.get("vm_tools") or ()),
        "python_provider": form.get("python_provider", ""),
        "app_store": form.get("app_store", "deb"),
        "install": form["install"],
        # Au NIVEAU DU DÉPLOIEMENT, pas de l'installation : une VM sans
        # ERPLibre se suit aussi (cloud-init, puis relevé système). Absent de
        # cette assemblée, le choix du formulaire n'atteignait jamais la spec.
        "monitor": form.get("monitor", True),
        # Au niveau du déploiement : la 3D est une propriété du matériel de la
        # VM, pas de ce qu'on installe dedans.
        "gpu3d": form.get("gpu3d", False),
        # Au niveau du déploiement : les Stream Deck branchés sur l'hôte, en
        # sélecteurs --usb-hostdev (usb_deck_selectors), et l'affichage
        # SPICE qui ouvre la redirection USB de virt-viewer. Le déploiement
        # les pose sur les seules VM graphiques (usb_receiver).
        "usb_hostdev": list(form.get("usb_hostdev") or ()),
        "spice_usbredir": bool(form.get("spice_usbredir", False)),
        # Au niveau du déploiement : le plafond du ballon, en Mo, 0 sans
        # plafond. La commande d'une VM ne le reçoit que s'il dépasse sa RAM.
        "max_ram": form.get("max_ram", 0),
        # La RAM la plus haute atteignable VM allumée par virtio-mem, en Mo,
        # 0 sans. La commande d'une VM ne la reçoit que si elle dépasse sa
        # RAM de démarrage.
        "hotplug_ram": form.get("hotplug_ram", 0),
        # Au niveau du déploiement, et surtout PAS dans « install » : là, il
        # disparaîtrait dès qu'on décoche la case, emportant le choix de
        # machine avec ce qu'on installe dedans. Absent, il vaut le backend
        # local — la seule chose que ce chemin sache piloter.
        "backend": form.get("backend") or LIBVIRT,
        # Au niveau du déploiement : la posture dit ce que le RÉSEAU de la
        # machine atteint, ce qui est une propriété de la machine et non de
        # ce qu'on installe dedans. Absente, elle vaut la plus libre — les
        # invites en ligne n'en posent pas, et leur déploiement doit valoir
        # exactement ce qu'il valait.
        "posture": form.get("posture") or DEFAULT_POSTURE,
        # Au niveau du déploiement, et INDÉPENDANT de la posture comme du
        # chemin d'installation : ce que la machine PORTE ne se déduit ni de
        # ce que son réseau atteint, ni d'où le code est posé. Faux par
        # défaut — l'inverse ferait d'un formulaire incomplet une machine
        # qu'on croit protégée.
        "real_data": bool(form.get("real_data", False)),
        # Au niveau du déploiement : l'agent choisi, l'identité git et la
        # locale valent pour tout le parc, comme le fuseau ou le magasin
        # d'applications.
        #
        # CETTE ASSEMBLÉE ÉNUMÈRE, donc elle oublie. Une clé posée par le
        # socle et absente d'ici est perdue en silence : le formulaire la
        # portait, « --locale » ne partait pas, et le déploiement retombait
        # sur SON défaut — celui qui coûte un locale-gen dans l'invité.
        "locale": form.get("locale", ""),
        "ai_agent": form.get("ai_agent", ""),
        "git_name": form.get("git_name", ""),
        "git_email": form.get("git_email", ""),
        # Au niveau du déploiement : un seul compte pour tout le parc. La
        # spec ne porte que l'empreinte du mot de passe, jamais le clair,
        # qui reste en mémoire du processus (TODO._qemu_vm_secret).
        # « login_default » dit si le mot de passe est le défaut public.
        "user": form.get("user") or VM_USER_DEFAULT,
        "password_hash": form.get("password_hash", ""),
        "login_default": form.get("login_default", True),
        "keep_login_in_vm": form.get("keep_login_in_vm", False),
        # Au niveau du déploiement : soustraire une VM au cache se décide
        # avant sa création, l'exception portant sur son adresse MAC.
        "cache_bypass": form.get("cache_bypass", False),
        # Au niveau du déploiement : la coupure vise le service du cache et
        # dure le temps de la spec entière, installation comprise.
        "offline": form.get("offline", False),
        "add_ssh_config": form["add_ssh_config"],
        # Au niveau du déploiement : la réservation et le bail gardé valent
        # pour tout le parc, comme l'entrée ~/.ssh/config qu'ils protègent.
        "stable_ip": stable_ip_choice(form.get("stable_ip")),
        "parallelism": form["parallelism"],
    }


def fmt_dur(secs) -> str:
    mm, ss = divmod(int(secs), 60)
    if mm >= 60:
        return f"{mm // 60}h{mm % 60:02d}"
    return f"{mm}m{ss:02d}" if mm else f"{ss}s"


# Au-delà, un OSC 52 est tronqué par certains terminaux (xterm notamment).
# On copie alors la FIN du log — la partie qui porte l'erreur.
CLIP_LIMIT = 100_000


def clip_payload(text, limit=CLIP_LIMIT):
    """(texte_à_copier, tronqué?) — on garde la fin, pas le début."""
    if len(text) <= limit:
        return text, False
    return text[-limit:], True


# --------------------------------------------------------------------------- #
# Socle visuel — ce que les deux formulaires partagent
# --------------------------------------------------------------------------- #
# Sentinelle du dernier choix d'une liste de ressources : il ne porte pas de
# valeur, il révèle la saisie libre placée juste dessous. Partagée pour que les
# deux formulaires se comportent pareil devant « autre… ».
FREE = "__free__"

# Règles communes : la mise en page (panneau de champs à gauche, plan à droite,
# totaux dessous) et les fenêtres modales. Chaque formulaire y ajoute ses
# propres règles — celles qui nomment SES widgets.
#
# Extrait du formulaire QEMU, où elles étaient mêlées à ses spécificités. Le
# rendu du formulaire QEMU a été comparé caractère par caractère avant/après
# l'extraction : identique.
CSS_BASE = """
#body { height: 1fr; }
#fields { width: 62; border: solid $accent; overflow-y: auto; }
#right { width: 1fr; }
#plan {
    height: 1fr; border: solid $accent;
    overflow-x: auto; scrollbar-size-horizontal: 1;
}
#totals { height: auto; color: $text-muted; padding: 0 1; }
.grouptitle { color: $accent; text-style: bold; padding: 1 0 0 0; }
/* Une section que le choix d'installation rend inerte : le titre pâlit avec
ses champs, pour qu'elle se lise inactive d'un coup d'œil. */
.grouptitle.off { color: $text-muted; text-style: none; }
.freeval { display: none; width: 9; }
/* La rangée de boutons du mot de passe de la VM (deploy_form_extras). */
.pwbar { height: auto; }
.pwbar Button { margin: 0 1 0 0; }
#keepnote { color: $text-muted; }
/* « width: auto » sur la CARTE, pas seulement sur la rangée. Un conteneur
Textual vaut « width: 1fr » par défaut : la carte se bornait donc au panneau,
et c'est ELLE que « #plan » mesure pour sa largeur virtuelle. La rangée avait
beau être en « auto », son débordement était coupé dans une carte qui ne
grandissait pas, et la barre horizontale n'apparaissait jamais. */
.vmcard {
    height: auto; width: auto;
    border-bottom: solid $panel; padding: 0 1;
}
/* Une VM figée se voit à la LIGNE, pas à une case perdue au bout : c'est ce
qui permet de balayer le plan et de savoir d'un coup ce qui échappe au
profil. */
.vmcard.locked { background: $success 20%; }
.vmlock { width: 5; min-width: 5; }
.vmcopy { width: 5; min-width: 5; }
.vmhead { height: 1; }
/* « width: auto » et le défilement du plan : sans eux, une rangée plus large
que le panneau est COUPÉE au lieu d'être atteignable. */
.vmrow { height: 3; width: auto; align-vertical: middle; }
.vmrow Select { width: 15; }
.vmrow Input { width: 11; }
#reslabel { color: $text-muted; }
PreviewScreen { align: center middle; }
#prevbox {
    width: 90%; height: 70%; padding: 1 2;
    border: thick $accent; background: $surface;
}
#prevtitle { height: 1; color: $accent; text-style: bold; }
#prevbody { height: 1fr; overflow-y: auto; }
HelpScreen { align: center middle; }
#helpbox {
    width: 84%; height: 80%; padding: 1 2;
    border: thick $accent; background: $surface;
}
#helptitle { height: 1; color: $accent; text-style: bold; }
#helpbody { height: 1fr; }
.helphead { color: $accent; text-style: bold; }
HistoryScreen { align: center middle; }
#histbox {
    width: 84%; height: 80%; padding: 1 2;
    border: thick $accent; background: $surface;
}
#histtitle { height: 1; color: $accent; text-style: bold; }
#histlist { height: 1fr; }
RenameScreen { align: center middle; }
#renbox {
    width: 60; height: auto; padding: 1 2;
    border: thick $accent; background: $surface;
}
#rentitle { color: $accent; text-style: bold; }
#renhint { color: $text-muted; }
#renbtns { height: auto; padding-top: 1; }
"""


def res_choices(presets, fmt=None):
    """[(libellé, valeur)] d'une liste de préréglages, « autre… » en dernier.

    Le dernier choix est la sentinelle FREE : c'est lui qui révèle la saisie
    libre. Les deux formulaires l'utilisent, donc « autre… » se présente et se
    comporte pareil partout.
    """
    faire = fmt or (lambda v: str(v))
    return [(faire(v), str(v)) for v in presets] + [(t("other…"), FREE)]


def res_value(choix, libre, defaut, lecteur=None):
    """Valeur retenue d'un couple (liste, saisie libre).

    « autre… » sans rien taper ne veut pas dire zéro : il veut dire « laisse
    comme avant ». Ce repli est la raison d'être de cette fonction — sans lui,
    valider un formulaire à peine ouvert rétrécissait les machines.
    """
    lire = lecteur or (lambda v: positive_int(v, 0))
    if choix == FREE or choix is None:
        return lire(libre) or defaut
    return lire(choix) or defaut


# Les trois ressources que TOUT déploiement demande, et les deux widgets par
# lesquels chacune se règle : une liste de préréglages (« #f_ram ») et la
# saisie libre qu'elle révèle (« #c_ram »). Une seule table, pour que le
# lecteur d'un formulaire trouve les champs de l'autre au même endroit.
RES_FIELDS = {
    "vcpus": ("#f_vcpus", "#c_vcpus"),
    "ram": ("#f_ram", "#c_ram"),
    "disk": ("#f_disk", "#c_disk"),
}
SELECT_TO_FIELD = {sel[1:]: f for f, (sel, _i) in RES_FIELDS.items()}
INPUT_TO_FIELD = {inp[1:]: f for f, (_s, inp) in RES_FIELDS.items()}

# La mémoire s'affiche en Go alors qu'elle se compte en Mo : c'est la seule
# ressource dont la valeur ne se lit pas telle quelle.
RES_FMT = {
    "vcpus": lambda v: str(v),
    "ram": lambda v: f"{v // 1024}G",
    "disk": lambda v: str(v),
}


def res_labels():
    """Libellés des trois ressources, traduits à l'APPEL.

    Pas une constante de module : la langue est choisie après l'import, et une
    table figée à l'import resterait en anglais.
    """
    return {
        "vcpus": t("vCPU"),
        "ram": t("RAM: 2048 or 8G"),
        "disk": t("Disk"),
    }


def res_row_widgets(index, vm, presets, labels=None, null=None):
    """Les six widgets du triplet vCPU / RAM / disque d'une rangée de plan.

    Chaque ressource se présente pareil : une liste de préréglages, plus une
    saisie libre masquée que « valeur libre… » révèle. Les deux formulaires
    appellent cette fabrique, donc les ids se correspondent d'un formulaire à
    l'autre — « v3_ram » pour la liste de la quatrième rangée, « c3_ram » pour
    sa saisie libre — et le code qui relit les surcharges n'a pas à savoir
    quel formulaire a monté la rangée.

    `presets` donne les choix par champ ; `labels` permet à l'appelant de
    garder ses propres mots. `null` est la sentinelle « rien de sélectionné »
    de Textual, que l'appelant a déjà résolue selon sa version.
    """
    from textual.widgets import Input, Select

    if null is None:  # pragma: no cover - dépend de la version de Textual
        null = getattr(Select, "NULL", Select.BLANK)
    mots = res_labels()
    mots.update(labels or {})
    widgets = []
    for champ in ("vcpus", "ram", "disk"):
        choix = presets[champ]
        valeur = vm[champ]
        # « valeur dans les préréglages » décide de TOUT : la liste montre la
        # valeur, ou elle se met en retrait et la saisie libre la porte.
        connue = valeur in choix
        widgets.append(
            Select(
                [(RES_FMT[champ](c), c) for c in choix] + [(t("free value…"), FREE)],
                value=valeur if connue else null,
                prompt=mots[champ],
                id=f"v{index}_{champ}",
            )
        )
        widgets.append(
            Input(
                value="" if connue else str(valeur),
                placeholder=mots[champ],
                id=f"c{index}_{champ}",
                classes="freeval",
            )
        )
    return widgets


def run_deploy_progress(
    jobs, parallelism, run_app: bool = True, ssh_cmds=None, suite=""
):
    """Déploie `jobs` = [(id, nom, argv)] en parallèle, un bloc repliable par
    VM. Renvoie [(nom, rc, sortie, durée)]. `run_app=False` renvoie l'app.

    Un bloc reste DÉPLIÉ tant que la VM tourne, se replie dès qu'elle réussit
    — et reste ouvert si elle échoue, puisque c'est ce qu'on veut lire."""
    import shlex
    import subprocess

    shlex_quote = shlex.quote
    import threading

    from textual.app import App, ComposeResult
    from textual.containers import Vertical, VerticalScroll
    from textual.widgets import (
        Button,
        Collapsible,
        Footer,
        Header,
        RichLog,
        Static,
    )

    results = []

    def slug(name):
        """Identifiant de widget : Textual n'accepte ni point ni tiret en
        tête, et les noms de VM en contiennent."""
        return "vm_" + "".join(c if c.isalnum() else "_" for c in name)

    class Progress(App):
        CSS = """
        #blocks { height: 1fr; }
        RichLog { height: 14; border: solid $panel; }
        #summary { height: auto; color: $accent; padding: 0 1; }
        #hint { height: auto; color: $text-muted; padding: 0 1; }
        """
        BINDINGS = [
            # « s » comme dans le tableau de bord : une VM qui vient d'être
            # créée est souvent joignable tout de suite, et on veut y entrer
            # sans quitter l'écran. Rapporté comme manquant.
            ("s", "ssh", t("SSH")),
            ("c", "copy_current", t("Copy log")),
            ("C", "copy_all", t("Copy all logs")),
            ("q", "quit", t("Quit")),
        ]

        def __init__(self):
            super().__init__()
            self._out = {name: "" for _jid, name, _p in jobs}
            # Ce qui a DÉJÀ été écrit à l'écran, pour ne pas le doubler.
            self._ecrites = {}
            # Les VM créées sans erreur : celles où « s » peut entrer.
            self._reussies = []
            self._done = 0
            self._t0 = time.time()
            self._slots = threading.Semaphore(max(1, parallelism))

        def compose(self) -> ComposeResult:
            yield Header()
            with VerticalScroll(id="blocks"):
                for jid, name, _parts in jobs:
                    with Collapsible(
                        title=f"⏳ [{jid}] {name}",
                        collapsed=False,
                        id=slug(name),
                    ):
                        yield RichLog(
                            id=f"log_{slug(name)}",
                            highlight=False,
                            markup=False,
                            wrap=True,
                        )
            with Vertical():
                yield Static("", id="summary")
                yield Static(
                    f"  {t('s ssh · c copy log · C copy all · q quit')}",
                    id="hint",
                )
                yield Button(t("Copy all logs"), id="copyall")
            yield Footer()

        def on_mount(self) -> None:
            self.title = t("Deploying")
            self._refresh_summary()
            for jid, name, parts in jobs:
                self.run_job(jid, name, parts)

        def _refresh_summary(self):
            # CE QUI SUIT, dit ici : l'installation d'ERPLibre ne démarre
            # qu'au moment où l'on quitte cet écran, et rien ne le disait —
            # on attendait devant une fenêtre pourtant terminée.
            fini = self._done >= len(jobs)
            apres = f"\n  → {suite}" if (fini and suite) else ""
            self.query_one("#summary", Static).update(
                f"  {self._done}/{len(jobs)} — {fmt_dur(time.time() - self._t0)}{apres}"
            )

        # `thread=True` : subprocess.run est bloquant ; le faire dans un
        # thread garde la boucle d'événements Textual fluide. Le sémaphore
        # borne les déploiements SIMULTANÉS — sans lui, demander « 4 en
        # parallèle » en lancerait autant que de VM.
        def run_job(self, jid, name, parts):
            def _job() -> None:
                with self._slots:
                    t0 = time.time()
                    lignes = []
                    try:
                        # « Popen » et LECTURE LIGNE À LIGNE, pas
                        # « subprocess.run » : celui-ci ne rend la sortie
                        # qu'à la fin du travail, et le bloc restait vide
                        # pendant tout le déploiement — rapporté. Sur Proxmox,
                        # une VM demande le téléchargement d'une image de
                        # 325 Mio puis l'import du disque : plusieurs minutes
                        # de silence, et rien à l'écran.
                        proc = subprocess.Popen(
                            parts,
                            stdout=subprocess.PIPE,
                            stderr=subprocess.STDOUT,
                            text=True,
                            bufsize=1,
                        )
                    except (OSError, subprocess.SubprocessError) as exc:
                        self.call_from_thread(
                            self._finish,
                            jid,
                            name,
                            1,
                            str(exc),
                            time.time() - t0,
                        )
                        return
                    for ligne in proc.stdout:
                        ligne = ligne.rstrip("\n")
                        lignes.append(ligne)
                        self.call_from_thread(self._ecrire, name, ligne)
                    rc = proc.wait()
                    out = "\n".join(lignes)
                self.call_from_thread(
                    self._finish, jid, name, rc, out, time.time() - t0
                )

            self.run_worker(_job, thread=True, group="deploy", exclusive=False)

        def _ecrire(self, name, ligne):
            """Une ligne, dès qu'elle arrive. Appelée depuis le fil."""
            self._ecrites[name] = True
            try:
                self.query_one(f"#log_{slug(name)}", RichLog).write(ligne)
            except Exception:
                pass

        def _finish(self, jid, name, rc, out, secs):
            self._out[name] = out
            results.append((name, rc, out, secs))
            self._done += 1
            if rc == 0:
                self._reussies.append(name)
            # La sortie est déjà à l'écran, ligne par ligne : la réécrire
            # la doublerait. Seul un échec avant même le démarrage du
            # processus n'a rien écrit.
            if not self._ecrites.get(name):
                log = self.query_one(f"#log_{slug(name)}", RichLog)
                for line in out.strip().splitlines():
                    log.write(line)
            block = self.query_one(f"#{slug(name)}", Collapsible)
            mark = "✅" if rc == 0 else "❌"
            block.title = f"{mark} [{jid}] {name} · {fmt_dur(secs)}" + (
                "" if rc == 0 else f" · rc={rc}"
            )
            # Un succès se replie (il n'y a plus rien à y lire) ; un échec
            # reste ouvert.
            block.collapsed = rc == 0
            self._refresh_summary()

        def action_ssh(self) -> None:
            """Entre dans la VM créée, sans quitter l'écran.

            La commande vient de l'APPELANT quand il sait joindre la VM : sur
            Proxmox, l'entrée ~/.ssh/config n'est écrite qu'après le
            déploiement, et le nom de la VM peut désigner une machine LOCALE
            homonyme — « s » ouvrait alors la mauvaise. Le déploiement passe
            donc « ssh -J <hôte> user@<ip> », qui ne dépend de rien.

            « suspend() » rend le terminal : ssh a besoin du clavier, et
            Textual le tient encore.
            """
            import os

            if not self._reussies:
                self.notify(t("No VM created yet."), severity="warning")
                return
            # La dernière créée : c'est celle qu'on regarde.
            nom = self._reussies[-1]
            cmd = (ssh_cmds or {}).get(nom) or f"ssh {shlex_quote(nom)}"
            with self.suspend():
                print(f"\n→ {cmd}\n")
                os.system(f"{cmd} || true")

        # -- presse-papiers (OSC 52 : traverse SSH) --------------------- #
        def _copy(self, text, what):
            payload, cut = clip_payload(text)
            if not payload.strip():
                self.notify(t("Nothing to copy."), severity="warning")
                return
            self.copy_to_clipboard(payload)
            note = f"{what} — {len(payload)} {t('chars')}"
            if cut:
                note += f" ({t('tail only, log was truncated')})"
            self.notify(
                note + "\n" + t("Needs an OSC 52 capable terminal."),
                title=t("Clipboard"),
                timeout=8,
            )

        def action_copy_current(self) -> None:
            focused = self.focused
            for _jid, name, _p in jobs:
                node = focused
                while node is not None:
                    if getattr(node, "id", None) == slug(name):
                        self._copy(self._out[name], name)
                        return
                    node = node.parent
            self.action_copy_all()

        def action_copy_all(self) -> None:
            blob = "\n".join(
                f"───── {name} ─────\n{self._out[name]}" for _jid, name, _p in jobs
            )
            self._copy(blob, t("all logs"))

        def on_button_pressed(self, event) -> None:
            if event.button.id == "copyall":
                self.action_copy_all()

    app = Progress()
    app._results = results  # lecture par les tests headless
    if not run_app:
        return app
    app.run()
    return results
