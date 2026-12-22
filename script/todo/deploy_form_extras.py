#!/usr/bin/env python3
# © 2021-2026 TechnoLibre (http://www.technolibre.ca)
# License AGPL-3.0 or later (http://www.gnu.org/licenses/agpl)
"""Ce qu'on installe DANS la VM, et qui ne regarde pas l'hyperviseur.

Type de VM, production, magasin d'applications, outils de développement,
fuseau horaire, interpréteur Python : six réglages qui décrivent le système
invité, pas la machine qui le porte. Ils valent donc mot pour mot sur libvirt
et sur Proxmox VE — et c'est exactement ce qui avait dérivé. L'écran QEMU/KVM
les portait tous, l'écran Proxmox trois : une VM créée là-bas naissait sans
bureau, sans outils et en UTC, sans que rien ne le dise.

La duplication était le mécanisme de la dérive, pas son symptôme : chaque
correctif se posait sur un seul des deux écrans. Ce module met les six ici,
une seule fois, widgets ET logique. Un formulaire hérite d'`ExtrasMixin`,
appelle `extras_init(ctx)` puis pose les fragments de `compose_*` où sa mise
en page les veut.

Le contrat côté formulaire, court exprès : l'attribut `vms` (les VM retenues)
et une case `#f_install`. Rien d'autre — ce module ne connaît ni stockage, ni
pont, ni domaine libvirt.

Chaque accès aux widgets est gardé : un formulaire n'est pas tenu de poser
tous les fragments, et lire un widget absent ne doit pas casser l'écran.

Le compte de la VM (`compose_credentials`) vit ici pour la même raison : UN
compte pour tout le déploiement, le même sur les deux hyperviseurs. Son mot
de passe en clair ne passe ni par la spec ni par l'historique : il quitte
l'écran par le rappel `vm_secret_sink` du contexte, qui le pose en mémoire
du processus todo.
"""

import re

from script.todo import qemu_erp as erp
from script.todo.deploy_form_lib import (
    FREE,
    VM_LOGIN_FILE,
    VM_LOGIN_READ_CMD,
    VM_PASSWORD_DEFAULT,
    VM_USER_DEFAULT,
    desktop_ram,
    desktops_for,
    desktops_for_fleet,
    generate_vm_password,
    t,
    validate_vm_user,
    vm_login_value_error,
)

# « Serveur » est un CHOIX, pas une absence de choix : lui donner « » le
# rendrait indistinguable de la sentinelle « rien de sélectionné ».
SERVER = "__server__"

# Ce que l'écran lit du contexte. Une seule liste, parce que les deux
# formulaires doivent en recevoir autant : c'est en fournissant un
# sous-ensemble que l'écran Proxmox avait perdu la moitié des réglages.
_TABLES = (
    ("desktops", list, "desktops"),
    ("desktop_disk", int, "desktop_disk_gb"),
    # {système: [saveurs installables]} : vide, toutes les saveurs restent
    # offertes partout (desktops_for).
    ("desktops_by_distro", dict, "desktops_by_distro"),
    # Plancher de RAM d'une VM graphique, en Mo ; 0 n'en impose aucun.
    ("desktop_min_ram", int, "desktop_min_ram_mb"),
    ("app_stores", list, "app_stores"),
    ("snap_distros", set, "snap_distros"),
    ("timezones", list, "timezones"),
    ("timezone", str, "timezone"),
    ("vm_tools", list, "vm_tools"),
    ("tool_help", dict, "vm_tool_help"),
    ("tool_disk", dict, "vm_tool_disk"),
    ("tool_phases", dict, "vm_tool_phases"),
    ("tool_arches", dict, "vm_tool_arches"),
    ("tool_desktops", dict, "vm_tool_desktops"),
    ("tool_needs_desktop", dict, "vm_tool_needs_desktop"),
    ("tool_families", dict, "vm_tool_families"),
    # {outil: systèmes exclus} : la famille de paquets ne suffit pas quand
    # un outil dépend d'un paquet absent d'une distribution de la famille.
    ("tool_distros_excluded", dict, "vm_tool_distros_excluded"),
    ("distro_family", dict, "distro_family"),
    ("mise_arches", set, "mise_arches"),
    ("defaults", dict, "defaults"),
    # Périphériques USB de l'hôte (qemu_usb.host_usb_devices), lus AVANT
    # l'écran : aucune sonde pendant que Textual affiche.
    ("usb_devices", list, "host_usb_devices"),
)


# Ce que chaque réglage POSE, pour l'aide « ? ». Une clé de table en tête
# quand le bloc n'a de sens que si l'écran offre le réglage ; None quand il le
# porte toujours. Les textes disent l'effet dans la VM, pas la manœuvre à
# l'écran : le libellé de la case dit déjà où cliquer.
INSTALL_HELP = (
    (
        None,
        # Le titre de la case, et non « ERPLibre » : elle commande TOUTE
        # installation, l'hyperviseur Proxmox VE compris.
        "Install software in the VM",
        (
            "clone of the checkout, then the make target of the profile",
            "in ~/git/erplibre, or /opt/erplibre in production",
            "unchecked: the VM stays a bare distribution",
            "about +5 Go of disk",
        ),
    ),
    (
        None,
        "Production (/opt, confined)",
        (
            "/opt/erplibre instead of ~/git/erplibre",
            "Odoo registered as a systemd service",
            "automatic updates left ON, unlike a dev VM",
        ),
    ),
    (
        "desktops",
        "VM type",
        (
            "server: SSH only, no graphical session",
            "graphical: the chosen desktop plus its remote access",
            "an IDE needs a desktop, the build tools do not",
        ),
    ),
    (
        "app_stores",
        "Application store",
        (
            "deb/rpm: packages of the distribution only",
            "snap: snapd kept active where the distribution has it",
        ),
    ),
    (
        "timezones",
        "Timezone",
        (
            "IANA name written by cloud-init at first boot",
            "a misspelled name is IGNORED: the VM stays in UTC",
        ),
    ),
    (
        None,
        "VM account",
        (
            "one account for every VM of the deployment, with sudo",
            "default erplibre / erplibre: public, change it on an exposed VM",
            "only its SHA-512 hash reaches the VM creation command",
            "a GNOME desktop reads it once for its RDP login",
            "kept in the VM: a root-only file, read with",
            # Une commande, pas un texte : t() la rend telle quelle.
            "  " + VM_LOGIN_READ_CMD,
            "not kept: a server VM never receives it,",
            "a GNOME VM deletes it once its RDP login is checked,",
            "or keeps it for a relaunch if the install stops before",
        ),
    ),
    (
        "mise_arches",
        "Python interpreter",
        (
            "mise poses a precompiled CPython, in minutes",
            "pyenv compiles it, which is much longer",
            "mise publishes no binary for every architecture",
        ),
    ),
)


def extras_tables(ctx) -> dict:
    """Les tables lues du contexte, chacune ramenée à son type.

    Ramenées, et non prises telles quelles : une clé absente rend un vide du
    bon type, donc les prédicats plus bas n'ont aucun cas particulier à
    porter. Un formulaire qui n'offre pas les outils passe simplement un
    contexte sans « vm_tools »."""
    ctx = ctx or {}
    return {nom: kind(ctx.get(cle) or kind()) for nom, kind, cle in _TABLES}


def tools_for_vm(vm, tools, tab, install_cmd=None) -> list:
    """Outils qu'une VM donnée recevra VRAIMENT.

    Le même filtre que côté déploiement, et c'est le point : une VM ARM ne
    verra jamais Android Studio, une VM Cinnamon jamais les extensions GNOME,
    un serveur aucun des IDE — mais un serveur reçoit bien la compilation
    mobile, qui n'a rien à afficher, et une distribution sans apt ne la
    reçoit pas, son installateur n'existant que là.

    Filtrer ici plutôt que dans la commande distante permet d'annoncer
    l'écart AVANT le déploiement, au lieu de le laisser découvrir dans un
    journal d'installation d'une heure.

    `install_cmd`, la commande que la VM installe, écarte aussi les outils
    dont son ERP ne pose pas le venv (qemu_erp.venv_tools_skipped), comme
    QemuInstallMixin._qemu_tools_for ; None n'écarte rien."""
    out = []
    sautes = (
        erp.venv_tools_skipped(tools, erp.app_for_cmd(install_cmd))
        if install_cmd is not None
        else ()
    )
    for key in tools or ():
        if key in sautes:
            continue
        arches = tab["tool_arches"].get(key) or ()
        desks = tab["tool_desktops"].get(key) or ()
        fams = tab["tool_families"].get(key) or ()
        if tab["tool_needs_desktop"].get(key) and not vm.get("desktop"):
            continue
        if arches and vm.get("arch") not in arches:
            continue
        if desks and vm.get("desktop") not in desks:
            continue
        if fams and tab["distro_family"].get(vm.get("distro"), "") not in fams:
            continue
        if vm.get("distro") in (tab["tool_distros_excluded"].get(key) or ()):
            continue
        out.append(key)
    return out


def app_store_needed(vms, tab) -> bool:
    """Le choix du magasin n'a de sens que pour une VM GRAPHIQUE sur une
    distribution qui livre snapd. Ailleurs, rien ne tire de snap."""
    return any(
        vm.get("desktop") and vm.get("distro") in tab["snap_distros"]
        for vm in vms or ()
    )


def mise_usable(vms, tab) -> bool:
    """Au moins une VM retenue tourne sur une architecture que mise sert."""
    return any(vm.get("arch") in tab["mise_arches"] for vm in vms or ())


def extras_disk_gb(vm, tools, tab, install_cmd=None) -> int:
    """Go que le bureau et les outils ajoutent au disque de CETTE VM.

    De cette VM et d'elle seule : un supplément commun mentait dès que les
    types différaient d'une machine à l'autre, et gonflait le disque d'un
    serveur pour un bureau qu'il n'aurait pas. Les outils sont ceux de
    tools_for_vm, `install_cmd` compris."""
    gb = tab["desktop_disk"] if vm.get("desktop") else 0
    return gb + sum(
        tab["tool_disk"].get(k, 0)
        for k in tools_for_vm(vm, tools, tab, install_cmd)
    )


class ExtrasMixin:
    """Les six réglages du système invité, widgets et logique.

    Le formulaire hôte pose les fragments `compose_*` où il veut, appelle
    `render_extras()` après chaque recalcul et `extras_values()` au moment de
    bâtir sa spec."""

    def extras_init(self, ctx, branches=(), profiles=()) -> None:
        """À appeler dans `__init__`, avant tout `compose`.

        `branches` et `profiles` viennent du formulaire et non du contexte :
        chacun les ordonne à sa façon (branch_order) et l'écran les propose
        dans cet ordre-là. Ce sont les mêmes listes que portent les rangées."""
        self._extras = extras_tables(ctx)
        self._extras["branches"] = list(branches)
        self._extras["profiles"] = list(profiles)
        # Le sélecteur ERP / Version, bâti sur ces mêmes profils : le choix
        # commun et celui de chaque rangée en lisent les listes.
        self._extras["choices"] = erp.Choices(profiles)
        # L'ERP dont la liste Version porte les choix en ce moment.
        self._erp_shown = None
        self._extras["distro_profiles"] = dict(
            ctx.get("distro_profiles") or {}
        )
        # Rappel qui reçoit le mot de passe en clair (None pour le défaut
        # public) : la seule sortie du clair hors de l'écran. Absent, le clair
        # reste dans le champ et la spec dit seulement s'il est le défaut.
        self._vm_secret_sink = ctx.get("vm_secret_sink")
        # Le type commun n'offre que les saveurs qu'au moins un système du
        # catalogue installe. Filtré ICI, dans la table même, et non au
        # dessin : `_default_desktop` lit la saveur par son RANG dans cette
        # liste, et un bouton retiré à l'affichage seul décalerait le rang.
        tab = self._extras
        if tab["desktops_by_distro"]:
            cles = desktops_for_fleet(
                tab["desktops_by_distro"],
                [k for k, _lbl in tab["desktops"]],
                tab["desktops_by_distro"],
            )
            tab["desktops"] = [
                (k, lbl) for k, lbl in tab["desktops"] if k in cles
            ]

    # ------------------------------------------------------------------ #
    # Les widgets
    # ------------------------------------------------------------------ #
    def compose_vm_type(self):
        """Type de VM par défaut. Serveur d'abord : c'est ce que sert une
        image cloud, et un bureau ajoute une à deux heures sur une
        architecture émulée. Le plan annonce le surcoût disque."""
        from textual.widgets import RadioButton, RadioSet, Static

        tab = self._extras
        if not tab["desktops"]:
            return
        yield Static(t("VM type (default):"), classes="grouptitle")
        with RadioSet(id="f_type"):
            yield RadioButton(
                t("Server (no graphical interface)"),
                value=not tab["defaults"].get("desktop", ""),
            )
            for key, label in tab["desktops"]:
                yield RadioButton(
                    f"{t('Graphical (server + desktop):')} {label}",
                    value=tab["defaults"].get("desktop", "") == key,
                )

    def compose_erp_choice(self):
        """Le choix commun d'installation : l'ERP (« Aucun » compris), puis
        sa version, ou le profil sans ERP pour « Aucun ». Chaque rangée
        offre les deux mêmes listes (install_row_widgets) ; sans profil, les
        deux restent vides.

        Suivent les applications optionnelles de chaque ERP qui en déclare
        (ErpApp.app_options) : une case chacune, #f_appopt_<erp>_<clé>,
        décochée, sous un titre #t_appopt_<erp>. Elles valent pour toutes
        les VM de cet ERP, choix commun comme rangées ; _sync_app_options
        les montre quand l'un ou l'autre est cet ERP."""
        from textual.widgets import Checkbox, Select, Static

        null = getattr(Select, "NULL", Select.BLANK)
        choix = self._extras["choices"]
        app, valeur = choix.first()
        self._erp_shown = app
        yield Static(f"  {t('ERP and version:')}", id="t_erp")
        yield Select(
            choix.apps,
            value=app if choix.apps else null,
            allow_blank=not choix.apps,
            id="f_erp",
        )
        yield Select(
            choix.options(app),
            value=valeur if choix.apps else null,
            allow_blank=not choix.apps,
            id="f_version",
        )
        for desc in erp.REGISTRY:
            if not desc.app_options:
                continue
            titre = Static(
                f"  {t('%s optional apps:') % desc.name}",
                id=f"t_appopt_{desc.key}",
            )
            titre.display = desc.key == app
            yield titre
            for option in desc.app_options:
                case = Checkbox(
                    f"{option.name} — {t(option.hint)}",
                    value=False,
                    id=f"f_appopt_{desc.key}_{option.key}",
                )
                case.display = desc.key == app
                yield case

    def compose_install_extras(self):
        """Ce qui pend à la case « installer » : production et son accès
        web, magasin, outils. Posé DANS la section « Installation », après la
        branche et le profil."""
        from textual.widgets import (
            Checkbox,
            Input,
            RadioButton,
            RadioSet,
            Select,
            Static,
        )

        tab = self._extras
        yield Checkbox(
            t("Production (/opt, confined)"),
            value=tab["defaults"].get("prod", False),
            id="f_prod",
        )
        # Dit pourquoi la case se grise quand le profil commun est celui
        # d'un ERP dev_only ; _sync_install_deps la montre, la cache, et y
        # pose le prod_note de cet ERP.
        note = Static("", id="t_prod_note")
        note.display = False
        yield note
        # L'accès web de la production : montré par _sync_access quand la
        # case est cochée et active, et que l'ERP commun déclare des modes ;
        # c'est lui qui réduit la liste, posée ici avec tous les modes, à
        # ceux de cet ERP. Le domaine et le courriel ne paraissent que pour
        # Let's Encrypt.
        modes = erp.access.MODES
        defaut = tab["defaults"].get("access") or erp.access.DEFAULT
        if erp.access.get(defaut) is None:
            defaut = erp.access.DEFAULT
        titre = Static(f"  {t('Web access:')}", id="t_access")
        champ = Select(
            [(erp.access.mode_label(m), m.key) for m in modes],
            value=defaut,
            allow_blank=False,
            id="f_access",
        )
        domaine = Input(
            placeholder=t("Domain (Let's Encrypt)"), id="f_access_domain"
        )
        courriel = Input(
            placeholder=t("Admin email (Let's Encrypt)"), id="f_access_email"
        )
        for widget in (titre, champ, domaine, courriel):
            widget.display = False
            yield widget
        if tab["app_stores"]:
            yield Static(
                t("Application store:"), id="t_store", classes="grouptitle"
            )
            with RadioSet(id="f_store"):
                for i, (_k, label) in enumerate(tab["app_stores"]):
                    yield RadioButton(label, value=i == 0)
            yield Static("", id="storewarn")
        if tab["vm_tools"]:
            # Une case par outil, et non une liste déroulante : ils sont
            # indépendants, et chacun se prend ou se laisse.
            yield Static(
                f"{t('Development tools:')}   {t('(F1 or ? : details)')}",
                id="t_tools",
                classes="grouptitle",
            )
            for key, label, hint in tab["vm_tools"]:
                gb = tab["tool_disk"].get(key, 0)
                yield Checkbox(
                    f"{label} +{gb} Go — {hint}",
                    value=key in (tab["defaults"].get("tools") or ()),
                    id=f"f_tool_{key}",
                )
            yield Static("", id="toolwarn")

    def compose_timezone(self):
        """Une liste plutôt qu'une saisie : un nom IANA mal orthographié
        n'est pas refusé par cloud-init, il est IGNORÉ — la VM reste en UTC et
        on ne s'en aperçoit qu'aux horodatages. « libre… » garde la porte
        ouverte aux six cents autres fuseaux de la base."""
        from textual.widgets import Input, Select, Static

        tab = self._extras
        if not tab["timezones"]:
            return
        null = getattr(Select, "NULL", Select.BLANK)
        yield Static(t("Timezone"), classes="grouptitle")
        yield Select(
            [(z, z) for z in tab["timezones"]] + [(t("free value…"), FREE)],
            value=(tab["timezones"][0] if tab["timezones"] else null),
            allow_blank=False,
            id="f_tz_sel",
        )
        yield Input(
            value=tab["timezone"],
            placeholder=t("Timezone for the VMs"),
            id="f_tz",
            classes="freeval",
        )

    def compose_python(self):
        """mise pose un CPython PRÉCOMPILÉ, pyenv le COMPILE. Grisé quand
        aucune des VM retenues n'est sur une architecture que mise sert."""
        from textual.widgets import RadioButton, RadioSet, Static

        yield Static(
            t("Python interpreter:"), id="t_python", classes="grouptitle"
        )
        with RadioSet(id="f_python"):
            yield RadioButton(t("mise (precompiled, faster)"), value=True)
            yield RadioButton(t("pyenv (compiles from source)"))
        yield Static("", id="miswarn")

    def compose_usb_deck(self, spice=True, remote=False):
        """La case « attacher les Stream Deck branchés » et ce qu'elle vise.

        `spice` : l'hyperviseur sait poser l'affichage SPICE de la
        redirection USB (libvirt) ; faux, seul le passage des decks de
        l'hôte est offert. `remote` : les decks sont sur un hôte distant que
        l'écran ne lit pas (nœud Proxmox) ; la spec dit alors « les decks
        branchés » (True), lus à la création. Sinon, ceux du contexte
        « host_usb_devices » sont nommés et deviennent des sélecteurs.

        La case n'est montrée que si une VM retenue est graphique
        (_sync_usb_deck) : ERPLibre Home, qui prend le deck dans l'invité,
        demande une session graphique."""
        from textual.widgets import Checkbox, Static

        from script.todo.qemu_usb import device_label

        self._usb_spice = bool(spice)
        self._usb_remote = bool(remote)
        decks = [d for d in self._extras["usb_devices"] if d.get("is_deck")]
        yield Checkbox(
            t("Attach the plugged Stream Decks (USB passthrough + SPICE)")
            if spice
            else t("Attach the plugged Stream Decks (USB passthrough)"),
            value=bool(self._extras["defaults"].get("usb_deck", False)),
            id="f_usb_deck",
        )
        if remote:
            avis = t("Read from the Proxmox node when the VM is created.")
            yield Static(f"    {avis}", id="t_usb_deck")
            yield Static(
                f"    {t('They go to the first graphical VM only.')}",
                id="t_usb_deck_first",
            )
        elif decks:
            noms = ", ".join(device_label(d) for d in decks)
            yield Static(
                f"    {t('Plugged into the host:')} {noms}", id="t_usb_deck"
            )
            yield Static(
                f"    {t('They go to the first graphical VM only.')}",
                id="t_usb_deck_first",
            )
        else:
            yield Static(
                f"    {t('No Stream Deck plugged into the host.')}"
                + (f" {t('SPICE redirection only.')}" if spice else ""),
                id="t_usb_deck",
            )

    def compose_credentials(self):
        """Le compte de la VM : utilisateur, mot de passe, et l'option qui
        garde le mot de passe dans la VM.

        Les boutons portent une action (`Button(action=...)`) : Textual la
        joue sans émettre de Button.Pressed, donc sans passer par le
        `on_button_pressed` des formulaires, qui lit le rang d'une VM dans
        l'id du bouton. Le mot de passe s'affiche masqué ; « Afficher » le
        montre, « Copier » l'envoie au presse-papiers par OSC 52."""
        from textual.containers import Horizontal
        from textual.widgets import Button, Checkbox, Input, Static

        defaut = self._extras["defaults"].get("user") or VM_USER_DEFAULT
        yield Static(t("VM account"), id="t_account", classes="grouptitle")
        yield Static(f"  {t('VM user')}")
        yield Input(
            value=defaut,
            placeholder=t("VM user"),
            id="f_vm_user",
            restrict=r"[a-z0-9_-]*",
            max_length=32,
        )
        yield Static(f"  {t('VM password')}")
        yield Input(
            value=VM_PASSWORD_DEFAULT,
            placeholder=t("VM password"),
            password=True,
            id="f_password",
        )
        with Horizontal(classes="pwbar"):
            yield Button(
                t("Generate password"),
                id="f_pw_gen",
                action="app.vm_password_generate",
                compact=True,
            )
            yield Button(
                t("Copy"),
                id="f_pw_copy",
                action="app.vm_password_copy",
                compact=True,
            )
            yield Button(
                t("Show"),
                id="f_pw_show",
                action="app.vm_password_toggle",
                compact=True,
            )
        yield Checkbox(
            t("Keep the password in the VM"),
            value=False,
            id="f_keep_pw",
        )
        yield Static(
            f"  {t('Root-only file in the VM:')} {VM_LOGIN_FILE}\n"
            f"  {t('Read it with:')} {VM_LOGIN_READ_CMD}",
            id="keepnote",
        )

    # ------------------------------------------------------------------ #
    # L'aide
    # ------------------------------------------------------------------ #
    def extras_help_blocks(self) -> list:
        """[(titre, lignes)] : ce que chaque option de cet écran installe.

        Les réglages communs d'abord, dans l'ordre du formulaire, puis un bloc
        par outil OFFERT — un écran qui n'en propose pas n'a rien à en dire.
        L'aide vient de la même table que les cases : une seule autorité, et
        rien à synchroniser.

        Un outil sans texte d'aide retombe sur son indice, qui tient en une
        ligne : mieux vaut trop court que vide. Ce repli est un filet, pas une
        place où se cacher — un test exige une aide pour chaque outil.
        """
        tab = self._extras
        blocs = []
        for cle, titre, lignes in INSTALL_HELP:
            if cle and not tab[cle]:
                continue
            blocs.append((t(titre), [t(x) for x in lignes]))
        for key, label, hint in tab["vm_tools"]:
            gb = tab["tool_disk"].get(key, 0)
            lignes = list(tab["tool_help"].get(key) or [hint])
            lignes.append(f"+{gb} Go")
            blocs.append((label, lignes))
        return blocs

    def shortcuts_block(self) -> tuple:
        """(titre, lignes) : les raccourcis de cet écran, une ligne par action.

        Lus dans ses BINDINGS : une touche ajoutée à l'écran y paraît d'office,
        alors que le pied de page tronque ce qui dépasse la largeur du
        terminal et cache les liaisons marquées « show=False ». Les touches
        d'une même action partagent sa ligne."""
        from textual.binding import Binding

        lisibles = {"escape": t("Esc"), "question_mark": "?"}
        actions = {}
        for liaison in getattr(self, "BINDINGS", ()):
            key, action, label = (
                (liaison.key, liaison.action, liaison.description)
                if isinstance(liaison, Binding)
                else liaison[:3]
            )
            touche = lisibles.get(
                key, key.upper() if key[1:].isdigit() else key
            )
            touches, _ = actions.get(action, ([], label))
            touches.append(touche)
            actions[action] = (touches, label)
        colonnes = [" / ".join(k) for k, _l in actions.values()]
        large = max(map(len, colonnes), default=0)
        return (
            t("Keyboard shortcuts"),
            [
                f"{col:<{large}}  {label}"
                for col, (_k, label) in zip(colonnes, actions.values())
            ],
        )

    def action_help(self) -> None:
        """Ouvre l'aide : les raccourcis, puis ce que chaque option installe.
        Esc ou q la ferme, et rien n'a bougé."""
        from script.todo.deploy_form_plan import help_screen

        self.push_screen(
            help_screen()(
                [self.shortcuts_block()] + self.extras_help_blocks(),
                title=t("Shortcuts and options"),
            )
        )

    # ------------------------------------------------------------------ #
    # Lire les widgets
    # ------------------------------------------------------------------ #
    def _widget(self, selector):
        """Le widget, ou None s'il n'est pas de cet écran."""
        try:
            return self.query_one(selector)
        except Exception:
            return None

    def _default_desktop(self) -> str:
        """« » pour un serveur, sinon la clé de la saveur choisie. Chaque
        rangée du plan peut s'en écarter."""
        desktops = self._extras["desktops"]
        widget = self._widget("#f_type")
        if widget is None:
            return ""
        index = widget.pressed_index
        if index is None or index < 1 or index > len(desktops):
            return ""
        return desktops[index - 1][0]

    def _install_state(self):
        """(une installation ?, quelque chose à installer ?).

        Deux réponses et non une : sans installation mais avec un bureau, il
        se pose encore des paquets — le magasin d'applications et les outils
        de la phase « avant » gardent un effet."""
        widget = self._widget("#f_install")
        installe = True if widget is None else bool(widget.value)
        return installe, bool(installe or self._default_desktop())

    def _vm_tools(self) -> tuple:
        """Clés des outils cochés, dans l'ordre de la liste."""
        picked = []
        for key, _label, _hint in self._extras["vm_tools"]:
            widget = self._widget(f"#f_tool_{key}")
            if widget is not None and widget.value:
                picked.append(key)
        return tuple(picked)

    def _tools_for_vm(self, vm, tools) -> list:
        return tools_for_vm(vm, tools, self._extras)

    def _app_store_needed(self) -> bool:
        return app_store_needed(self.vms, self._extras)

    def _app_store(self) -> str:
        """Magasin retenu. Sans VM concernée, la réponse est « deb » : elle
        ne change rien, et laisser passer « snap » réactiverait snapd pour
        rien."""
        stores = self._extras["app_stores"]
        widget = self._widget("#f_store")
        if not stores or widget is None or not self._app_store_needed():
            return "deb"
        index = widget.pressed_index
        if index is None or not (0 <= index < len(stores)):
            return stores[0][0]
        return stores[index][0]

    def _mise_usable(self) -> bool:
        return mise_usable(self.vms, self._extras)

    def _python_provider(self) -> str:
        """« mise », « pyenv », ou rien — c'est-à-dire « automatique ».

        Rien, et surtout pas « pyenv », quand mise n'est servi par aucune
        architecture retenue. « mise est indisponible » ne veut pas dire
        « l'utilisateur exige pyenv » : la nuance décide de tout, puisqu'un
        choix EXPLICITE écarte le Python de la distribution. Sur s390x,
        renvoyer « pyenv » forçait la compilation de CPython — celle dont gcc
        15.2 ne revient pas."""
        widget = self._widget("#f_python")
        if widget is None or not self._mise_usable():
            return ""
        return "pyenv" if widget.pressed_index == 1 else "mise"

    def _timezone(self) -> str:
        """Le fuseau des VM. Un champ vidé retombe sur celui de l'hôte plutôt
        que sur rien : sans valeur, la VM démarrerait en UTC."""
        widget = self._widget("#f_tz")
        saisi = widget.value.strip() if widget is not None else ""
        return saisi or self._extras["timezone"]

    def _extras_disk_gb(self, vm, tools, install_cmd=None) -> int:
        return extras_disk_gb(vm, tools, self._extras, install_cmd)

    # ------------------------------------------------------------------ #
    # Le compte de la VM
    # ------------------------------------------------------------------ #
    def _vm_user(self) -> str:
        """L'utilisateur saisi ; un champ vide ou absent vaut le défaut."""
        widget = self._widget("#f_vm_user")
        saisi = widget.value.strip() if widget is not None else ""
        return saisi or VM_USER_DEFAULT

    def _vm_password(self) -> str:
        """Le mot de passe du champ, ou le défaut public sans champ. Lu au
        moment de s'en servir : aucun attribut n'en garde copie."""
        widget = self._widget("#f_password")
        return widget.value if widget is not None else VM_PASSWORD_DEFAULT

    def _keep_login(self) -> bool:
        widget = self._widget("#f_keep_pw")
        return bool(widget is not None and widget.value)

    def credentials_values(self) -> dict:
        """Le fragment de spec du compte. Il dit SI le mot de passe est le
        défaut public, jamais lequel il est."""
        return {
            "user": self._vm_user(),
            "login_default": self._vm_password() == VM_PASSWORD_DEFAULT,
            "keep_login_in_vm": self._keep_login(),
        }

    def credentials_error(self):
        """(message, sélecteur du champ fautif), ou None si le compte est
        valide. Le message est déjà traduit."""
        widget = self._widget("#f_vm_user")
        if widget is not None:
            erreur = validate_vm_user(widget.value.strip())
            if erreur:
                return erreur, "#f_vm_user"
        erreur = vm_login_value_error(self._vm_password())
        if erreur:
            return erreur, "#f_password"
        return None

    def credentials_check(self) -> bool:
        """Vrai si le compte est valide. Sinon le dit, met le focus sur le
        champ fautif et rend False : F5 s'arrête là."""
        faute = self.credentials_error()
        if faute is None:
            return True
        message, cible = faute
        self.notify(message, severity="error", markup=False)
        widget = self._widget(cible)
        if widget is not None:
            widget.focus()
        return False

    def hand_over_vm_secret(self) -> None:
        """Passe le mot de passe au rappel `vm_secret_sink` : None pour le
        défaut public, le clair sinon. Appelée avant l'aperçu et au
        déploiement, qui calculent l'empreinte de ce clair."""
        sink = getattr(self, "_vm_secret_sink", None)
        if not callable(sink):
            return
        clair = self._vm_password()
        sink(None if clair == VM_PASSWORD_DEFAULT else clair)

    def drop_vm_secret(self) -> None:
        """Retire du rappel un clair qu'un aperçu y aurait posé : appelée
        quand le formulaire est abandonné."""
        sink = getattr(self, "_vm_secret_sink", None)
        if callable(sink):
            sink(None)

    def _sync_credentials(self) -> None:
        """Montre le chemin du fichier et la commande qui le lit quand
        l'option « garder » est cochée, les cache sinon."""
        note = self._widget("#keepnote")
        if note is not None:
            note.display = self._keep_login()

    def credentials_on_checkbox(self, event) -> bool:
        """Traite la case « garder dans la VM ». True quand c'est fait."""
        if getattr(event.checkbox, "id", "") != "f_keep_pw":
            return False
        self._sync_credentials()
        return True

    def action_vm_password_generate(self) -> None:
        """Remplace le mot de passe par un tirage de generate_vm_password.
        Le masque reste tel quel : la valeur ne s'affiche qu'à la demande."""
        widget = self._widget("#f_password")
        if widget is None:
            return
        widget.value = generate_vm_password()
        widget.cursor_position = len(widget.value)
        self.notify(
            t("Password generated: copy it or show it before deploying."),
            markup=False,
        )

    def action_vm_password_copy(self) -> None:
        """Copie le mot de passe par OSC 52 (App.copy_to_clipboard). La
        notification ne le cite pas : elle reste à l'écran plusieurs
        secondes."""
        clair = self._vm_password()
        if not clair:
            self.notify(t("Nothing to copy."), severity="warning")
            return
        self.copy_to_clipboard(clair)
        self.notify(
            f"{t('Password copied.')}\n"
            f"{t('Needs an OSC 52 capable terminal.')}",
            title=t("Clipboard"),
            markup=False,
        )

    def action_vm_password_toggle(self) -> None:
        """Bascule le masque du champ ; le bouton dit l'action suivante."""
        widget = self._widget("#f_password")
        if widget is None:
            return
        widget.password = not widget.password
        bouton = self._widget("#f_pw_show")
        if bouton is not None:
            bouton.label = t("Show") if widget.password else t("Hide")

    # ------------------------------------------------------------------ #
    # Une rangée du plan : branche, profil, type — par VM
    # ------------------------------------------------------------------ #
    def _branch(self) -> str:
        """Branche du formulaire : le défaut de chaque VM."""
        widget = self._widget("#f_branch")
        valeur = widget.value if widget is not None else None
        branches = self._extras["branches"]
        return valeur if isinstance(valeur, str) else (branches or [""])[0]

    def _erp_choice(self):
        """(ERP, valeur) du choix commun, lu sur #f_erp et #f_version.

        ("", "") sans ces listes ; une version que l'ERP n'offre pas vaut
        sa version par défaut, un ERP absent le premier choix."""
        choix = self._extras["choices"]
        app_w, ver_w = self._widget("#f_erp"), self._widget("#f_version")
        if app_w is None or ver_w is None:
            return "", ""
        app, valeur = app_w.value, ver_w.value
        if choix.cmd(app, valeur):
            return app, valeur
        if isinstance(app, str) and choix.options(app):
            return app, choix.default(app)
        return choix.first()

    def _profile_cmd(self) -> str:
        """Commande du choix d'en haut, déduite de l'ERP, de sa version et
        de ses applications optionnelles cochées : le défaut de chaque
        VM."""
        app, valeur = self._erp_choice()
        return self._extras["choices"].cmd(app, valeur, self._app_options(app))

    def _app_options(self, app) -> tuple:
        """Les clés des applications optionnelles de l'ERP `app` que leurs
        cases cochent, dans leur ordre déclaré ; () pour un ERP sans option
        ou sans cases."""
        desc = erp.get(app)
        if desc.key != app:
            return ()
        cochees = []
        for option in desc.app_options:
            case = self._widget(f"#f_appopt_{desc.key}_{option.key}")
            if case is not None and case.value:
                cochees.append(option.key)
        return tuple(cochees)

    def _sync_app_options(self) -> None:
        """Montre les cases des applications optionnelles d'un ERP quand le
        choix commun ou une rangée l'installe, et les grise sans
        installation. Une case cachée garde sa coche : elle revient telle
        quelle avec son ERP."""
        installe = self._install_state()[0]
        vus = {self._erp_choice()[0]}
        for i in range(len(getattr(self, "rows", ()))):
            vus.add(erp.choice_for_cmd(self._row_cmd(i))[0])
        for desc in erp.REGISTRY:
            if not desc.app_options:
                continue
            vu = desc.key in vus
            titre = self._widget(f"#t_appopt_{desc.key}")
            if titre is not None:
                titre.display = vu
                titre.set_class(not installe, "off")
            for option in desc.app_options:
                case = self._widget(f"#f_appopt_{desc.key}_{option.key}")
                if case is not None:
                    case.display = vu
                    case.disabled = not installe

    def erp_on_checkbox(self, event) -> bool:
        """Traite une case d'application optionnelle #f_appopt_<erp>_<clé>.
        True quand c'est fait ; l'appelant recalcule ensuite son plan.

        Le choix commun suit les cases à la lecture (_profile_cmd). Chaque
        rangée non figée dont la propre commande installe cet ERP reçoit
        les mêmes options sur sa version : une case vaut pour toutes les VM
        de son ERP."""
        ident = getattr(event.checkbox, "id", "") or ""
        trouve = re.match(r"f_appopt_([a-z0-9]+)_", ident)
        if not trouve:
            return False
        app = trouve.group(1)
        options = self._app_options(app)
        choix = self._extras["choices"]
        for i in range(len(getattr(self, "rows", ()))):
            if self._row_key(i) in getattr(self, "locked", ()):
                continue
            propre = self.rows[i]["vm"].get("install_cmd") or ""
            cle, version = erp.choice_for_cmd(propre)
            if not propre or cle != app:
                continue
            cmd = choix.cmd(cle, version, options)
            if cmd and cmd != propre:
                self._set_row_install(i, cmd)
        self._sync_app_options()
        return True

    def install_choice(self) -> dict:
        """Le fragment du bloc « install » que donne le choix commun :
        libellé et commande du profil, ERP, version et options
        (qemu_erp.choice_fields)."""
        cmd = self._profile_cmd()
        return {
            "label": self._extras["choices"].label_of_cmd(cmd),
            "cmd": cmd,
            **erp.choice_fields(cmd),
        }

    def _row_default_cmd(self, i) -> str:
        """Commande qu'une rangée prend d'elle-même : celle que son système
        impose, sinon le choix commun d'en haut.

        C'est le défaut CONTRE LEQUEL on compare une saisie : sur une VM
        Proxmox, choisir Odoo 18 est une vraie surcharge même quand c'est
        aussi la valeur commune."""
        if i < len(self.rows):
            impose = self._extras["distro_profiles"].get(
                self.rows[i]["vm"]["distro"]
            )
            if impose:
                return impose[1]
        return self._profile_cmd()

    def _common_app(self):
        """Le descripteur qemu_erp du profil commun d'en haut."""
        return erp.app_for_cmd(self._profile_cmd())

    def _access_modes(self):
        """Les AccessMode que sert l'ERP du choix commun ; () pour un profil
        sans ERP ou un ERP qui n'en déclare aucun."""
        cmd = self._profile_cmd()
        if erp.choice_for_cmd(cmd)[0] == erp.APP_NONE:
            return ()
        return erp.access.modes_for(erp.app_for_cmd(cmd).access_modes)

    def _access_shown(self) -> bool:
        """Vrai quand le champ « Accès web » a un objet : la production est
        cochée et active, et l'ERP commun déclare des modes."""
        return self._prod_value() and bool(self._access_modes())

    def _sync_access(self) -> None:
        """Montre le champ « Accès web » quand il a un objet, avec les modes
        de l'ERP commun, et ses champs Let's Encrypt pour un mode
        needs_domain. Les choix ne sont remplacés que s'ils changent, sous
        prevent() : le Changed délivré après coup serait pris pour une
        saisie."""
        from textual.widgets import Select

        champ = self._widget("#f_access")
        if champ is None:
            return
        modes = self._access_modes()
        port = self._common_app().port
        options = [(erp.access.mode_label(m, port), m.key) for m in modes]
        cles = [m.key for m in modes]
        # Comparés aux choix posés, libellés compris : le libellé de DIRECT
        # porte le port de l'ERP, qui change avec lui à modes égaux.
        if cles and options != getattr(self, "_access_options", None):
            valeur = champ.value if champ.value in cles else None
            if valeur is None:
                valeur = (
                    erp.access.DEFAULT
                    if erp.access.DEFAULT in cles
                    else cles[0]
                )
            with self.prevent(Select.Changed):
                champ.set_options(options)
                champ.value = valeur
            self._access_options = options
        vu = self._access_shown()
        for sel in ("#t_access", "#f_access"):
            widget = self._widget(sel)
            if widget is not None:
                widget.display = vu
        m = erp.access.get(champ.value) if vu else None
        for sel in ("#f_access_domain", "#f_access_email"):
            widget = self._widget(sel)
            if widget is not None:
                widget.display = bool(m and m.needs_domain)
        self._sync_row_access()

    def access_values(self) -> dict:
        """{"access", "domain", "email"} que le bloc d'installation reçoit.

        access.DIRECT quand le champ n'a pas d'objet (_access_shown) ; le
        domaine et le courriel, sans espaces autour, pour un mode
        needs_domain seulement. Jugés par qemu_erp.install_refusals avant
        F5."""
        valeurs = erp.access.fields({})
        champ = self._widget("#f_access")
        if champ is None or not self._access_shown():
            return valeurs
        mode = champ.value
        if not isinstance(mode, str) or erp.access.get(mode) is None:
            return valeurs
        valeurs["access"] = mode
        if erp.access.get(mode).needs_domain:
            for cle, sel in (
                ("domain", "#f_access_domain"),
                ("email", "#f_access_email"),
            ):
                widget = self._widget(sel)
                valeurs[cle] = (
                    widget.value.strip() if widget is not None else ""
                )
        return valeurs

    def _prod_value(self) -> bool:
        """La production que la spec reçoit : la coche, sauf quand la case
        est grisée. La coche elle-même n'est jamais touchée, pour revenir
        telle quelle avec un profil Odoo."""
        widget = self._widget("#f_prod")
        if widget is None:
            return False
        return bool(widget.value) and not widget.disabled

    def _row_refusal(self, i) -> str:
        """La raison pour laquelle la rangée `i` ne recevra pas son ERP, ou
        une chaîne vide : seulement quand on installe, et que l'ERP de sa
        commande, propre ou commune, refuse son système par son
        distro_refusal."""
        if i >= len(getattr(self, "rows", ())) or not self._install_state()[0]:
            return ""
        vm = self.rows[i]["vm"]
        cmd = vm.get("install_cmd") or self._row_default_cmd(i)
        raison = erp.app_for_cmd(cmd).distro_refusal(
            vm.get("distro", ""), vm.get("version", ""), vm.get("arch", "")
        )
        if raison:
            return raison
        # L'accès web de la production, jugé sur la commande et le mode de la
        # rangée : nginx refusé sur NixOS, mode que son ERP ne sert pas.
        return erp.vm_access_refusal(*self._row_access_spec(i))

    # ------------------------------------------------------------------ #
    # L'accès web d'UNE rangée
    # ------------------------------------------------------------------ #
    def _row_access_spec(self, i):
        """(vm, install) qui décrivent l'accès web de la rangée `i` comme la
        spec le portera : sa commande effective, son système et ses
        VM_ACCESS_KEYS, face au bloc commun de production."""
        vm = self.rows[i]["vm"] if i < len(getattr(self, "rows", ())) else {}
        vue = {"install_cmd": self._row_cmd(i), "distro": vm.get("distro", "")}
        for cle in erp.VM_ACCESS_KEYS:
            vue[cle] = vm.get(cle) or ""
        return vue, {
            "prod": self._prod_value(),
            "cmd": self._profile_cmd(),
            **self.access_values(),
        }

    def _row_access_modes(self, i):
        """Les AccessMode que sert l'ERP de la rangée `i` ; () pour un
        profil sans ERP ou un ERP qui n'en déclare aucun."""
        cmd = self._row_cmd(i)
        if erp.choice_for_cmd(cmd)[0] == erp.APP_NONE:
            return ()
        return erp.access.modes_for(erp.app_for_cmd(cmd).access_modes)

    def _row_access_options(self, i, modes):
        """[(libellé, clé)] de la liste des modes `modes` de la rangée `i` :
        le libellé de DIRECT nomme le port de son ERP."""
        port = erp.app_for_cmd(self._row_cmd(i)).port
        return [(erp.access.mode_label(m, port), m.key) for m in modes]

    def _row_access_shown(self, i) -> bool:
        """Vrai quand la rangée `i` a un choix d'accès web à offrir : une
        installation, en production, d'un ERP qui déclare des modes."""
        return (
            self._install_state()[0]
            and self._prod_value()
            and bool(self._row_access_modes(i))
        )

    def _row_access(self, i) -> str:
        """Le mode que la liste de la rangée `i` montre : le sien, sinon le
        choix commun, ramené au défaut quand son ERP ne le sert pas."""
        cles = [m.key for m in self._row_access_modes(i)]
        vm = self.rows[i]["vm"] if i < len(getattr(self, "rows", ())) else {}
        mode = vm.get("access") or self.access_values()["access"]
        if mode in cles or not cles:
            return mode
        return erp.access.DEFAULT if erp.access.DEFAULT in cles else cles[0]

    def _lock_choice_fields(self, i) -> dict:
        """Ce que la rangée `i` tient d'un choix commun, résolu, que fige
        son verrou en plus de ses ressources : son type de VM, sa branche,
        son choix d'installation (_row_install_fields) et son accès web
        (_row_access_lock). « » y signifie « celle du formulaire », et
        geler une chaîne vide ne gèlerait rien : la branche se résout
        avant."""
        vm = self.rows[i]["vm"]
        return {
            "desktop": vm.get("desktop") or "",
            "branch": vm.get("branch") or self._branch(),
            **self._row_install_fields(i),
            **self._row_access_lock(i),
        }

    def _row_access_lock(self, i) -> dict:
        """Les VM_ACCESS_KEYS que fige un verrou sur la rangée `i` : son
        mode et, pour Let's Encrypt, son domaine et son courriel résolus.
        Sans choix à offrir, ses surcharges telles quelles."""
        vm = self.rows[i]["vm"] if i < len(getattr(self, "rows", ())) else {}
        if not self._row_access_shown(i):
            return {c: vm.get(c) or "" for c in erp.VM_ACCESS_KEYS}
        champs = erp.vm_access_fields(*self._row_access_spec(i))
        return {
            "access": self._row_access(i),
            "access_domain": champs["domain"],
            "access_email": champs["email"],
        }

    def access_row(self, i):
        """La seconde ligne d'une rangée, #va<i> : l'accès web propre à la
        VM (access_row_widgets), montrée quand _row_access_shown le dit ;
        _sync_row_access la tient ensuite à jour."""
        from textual.containers import Horizontal

        ligne = Horizontal(
            *self.access_row_widgets(i),
            classes="vmrow vmaccessrow",
            id=f"va{i}",
        )
        ligne.display = self._row_access_shown(i)
        return ligne

    def access_row_widgets(self, i):
        """Les widgets de l'accès web propre à la rangée `i` : un titre, la
        liste des modes de son ERP (#v<i>_access), le domaine et le courriel
        de Let's Encrypt (#v<i>_adom, #v<i>_amail), vides quand la rangée
        suit le choix commun, dont ils montrent la valeur en indication.
        Les deux champs ne paraissent que pour un mode needs_domain."""
        from textual.widgets import Input, Select, Static

        vm = self.rows[i]["vm"] if i < len(self.rows) else {}
        vu = self._row_access_shown(i)
        modes = self._row_access_modes(i) or erp.access.MODES
        mode = self._row_access(i)
        if mode not in [m.key for m in modes]:
            mode = modes[0].key
        m = erp.access.get(mode)
        commun = self.access_values()
        titre = Static(f"{t('Web access:')}", classes="vmaccesstitle")
        options = self._row_access_options(i, modes)
        champ = Select(
            options,
            value=mode,
            allow_blank=False,
            classes="vmaccess",
            id=f"v{i}_access",
        )
        champ._el_options = options
        domaine = Input(
            value=vm.get("access_domain") or "",
            placeholder=commun["domain"] or t("Domain (Let's Encrypt)"),
            classes="vmadom",
            id=f"v{i}_adom",
        )
        courriel = Input(
            value=vm.get("access_email") or "",
            placeholder=commun["email"] or t("Admin email (Let's Encrypt)"),
            classes="vmadom",
            id=f"v{i}_amail",
        )
        domaine.display = courriel.display = bool(vu and m and m.needs_domain)
        return [titre, champ, domaine, courriel]

    def _row_widget(self, selector):
        """Le widget de rangée `selector` du jeu de rangées ACTUEL, ou None.

        Le retrait des anciennes rangées est asynchrone : pendant un
        remontage, l'ancien widget et le nouveau portent le même id, et
        seul le second (_is_current) désigne encore la bonne VM."""
        try:
            trouves = self.query(selector)
        except Exception:
            return None
        return next((w for w in trouves if self._is_current(w)), None)

    def _sync_row_access(self) -> None:
        """Remet chaque rangée sur son accès web du moment : la liste reçoit
        les modes de son ERP et le mode montré, les champs Let's Encrypt
        paraissent pour un mode needs_domain. Sous prevent() : le Changed
        délivré après coup serait pris pour une saisie. Une liste pas encore
        prête à recevoir une valeur est laissée telle quelle : elle a été
        construite sur ce même mode."""
        from textual.widgets import Select

        for i in range(len(getattr(self, "rows", ()))):
            champ = self._row_widget(f"#v{i}_access")
            if champ is None:
                continue
            vu = self._row_access_shown(i)
            modes = self._row_access_modes(i)
            cles = [m.key for m in modes]
            options = self._row_access_options(i, modes)
            mode = self._row_access(i)
            try:
                with self.prevent(Select.Changed):
                    if cles and options != getattr(champ, "_el_options", None):
                        champ.set_options(options)
                        champ._el_options = options
                    if mode in cles and champ.value != mode:
                        champ.value = mode
            except Exception:
                pass
            ligne = self._row_widget(f"#va{i}")
            if ligne is not None:
                ligne.display = vu
            m = erp.access.get(mode) if vu else None
            for sel in (f"#v{i}_adom", f"#v{i}_amail"):
                widget = self._row_widget(sel)
                if widget is not None:
                    widget.display = bool(m and m.needs_domain)

    def extras_on_row_access(self, index, value) -> bool:
        """Le mode `value` choisi sur la rangée `index`. True quand le
        modèle change : l'appelant recalcule son plan.

        Le mode que la liste montre déjà est l'écho du montage, pas une
        saisie. Le choix commun retire la surcharge, la rangée le suit
        alors ; un mode sans domaine retire aussi le domaine et le courriel
        propres à la rangée."""
        if not isinstance(value, str) or value == self._row_access(index):
            return False
        commun = self.access_values()["access"]
        self._set_override(index, "access", "" if value == commun else value)
        m = erp.access.get(value)
        if not (m and m.needs_domain):
            self._set_override(index, "access_domain", "")
            self._set_override(index, "access_email", "")
        return True

    def extras_on_row_input(self, event):
        """Traite le domaine et le courriel Let's Encrypt d'UNE rangée
        (#v<i>_adom, #v<i>_amail). Rend None pour un autre champ, sinon
        True quand le modèle change — l'appelant recalcule alors — et False
        quand la valeur, sans espaces autour, est déjà la surcharge de la
        rangée : l'écho du montage.

        Un widget d'une génération périmée, ou qui a quitté le DOM, ne
        change rien : son rang peut désigner une autre VM."""
        ident = getattr(event.input, "id", "") or ""
        trouve = re.match(r"v(\d+)_(adom|amail)$", ident)
        if not trouve:
            return None
        index = int(trouve.group(1))
        if (
            not self._is_current(event.input)
            or not event.input.is_attached
            or index >= len(self.rows)
        ):
            return False
        cle = "access_domain" if trouve.group(2) == "adom" else "access_email"
        valeur = (event.value or "").strip()
        if valeur == (self.rows[index]["vm"].get(cle) or ""):
            return False
        self._set_override(index, cle, valeur)
        return True

    def _row_cmd(self, i) -> str:
        """Commande effective de la rangée `i` : la sienne, sinon son
        défaut."""
        cmd = ""
        if i < len(self.rows):
            cmd = self.rows[i]["vm"].get("install_cmd") or ""
        return cmd or self._row_default_cmd(i)

    def _row_choice(self, i):
        """(ERP, valeur) que la rangée doit AFFICHER ; une commande que la
        liste n'offre pas s'affiche sur le premier choix."""
        return self._extras["choices"].of_cmd(self._row_cmd(i))

    def _row_install_fields(self, i) -> dict:
        """Le choix d'installation de la rangée `i`, résolu : sa commande
        effective, son libellé, son ERP, sa version et ses options. Ce que
        fige un verrou."""
        cmd = self._row_cmd(i)
        vm = self.rows[i]["vm"] if i < len(self.rows) else {}
        champs = erp.choice_fields(cmd)
        return {
            "install_cmd": cmd,
            "install_label": (
                vm.get("install_label")
                or self._extras["choices"].label_of_cmd(cmd)
            ),
            "app": champs["app"],
            "app_version": champs["version"],
            "app_options": champs["options"],
        }

    def _set_row_install(self, index, cmd) -> None:
        """Écrit la commande `cmd` en surcharge de la rangée, avec son
        libellé, son ERP, sa version et ses options ; la retire quand `cmd`
        est le défaut de la rangée, qui suit alors le choix commun."""
        meme = cmd == self._row_default_cmd(index)
        champs = erp.choice_fields(cmd)
        for field, value in (
            ("install_cmd", cmd),
            ("install_label", self._extras["choices"].label_of_cmd(cmd)),
            ("app", champs["app"]),
            ("app_version", champs["version"]),
            ("app_options", champs["options"]),
        ):
            self._set_override(index, field, "" if meme else value)

    def _type_options(self, distro=None):
        """Choix du type d'UNE rangée : serveur, puis les saveurs que son
        système installe. Une saveur offerte à une VM NixOS y ferait
        échouer l'installation, faute de gestionnaire de paquets connu."""
        tab = self._extras
        cles = desktops_for(
            distro,
            [k for k, _lbl in tab["desktops"]],
            tab["desktops_by_distro"],
        )
        return [(t("Server"), SERVER)] + [
            (label, key) for key, label in tab["desktops"] if key in cles
        ]

    def install_row_widgets(self, i, null=None):
        """Les choix qu'une VM peut prendre à elle seule : branche, ERP,
        version (ou profil sans ERP), type.

        Ici et non dans un formulaire : ce sont les mêmes des deux côtés,
        écran Proxmox compris, où se déploie le plus souvent un parc MIXTE
        — un hyperviseur imbriqué à côté de VM ERPLibre."""
        from textual.widgets import Select, Static

        tab = self._extras
        if null is None:
            null = getattr(Select, "NULL", Select.BLANK)
        vm = self.rows[i]["vm"] if i < len(self.rows) else {}
        widgets = [
            Select(
                [(b, b) for b in tab["branches"]],
                classes="vmbranch",
                # Repli sur la branche du FORMULAIRE, jamais sur branches[0] :
                # les rangées sont remontées dès que le jeu de VM change (une
                # entrée cochée, une copie ajoutée, un renommage), et
                # branches[0] les ramènerait toutes à « develop » quel que
                # soit le choix commun.
                value=vm.get("branch") or self._branch(),
                allow_blank=False,
                id=f"v{i}_branch",
            ),
        ]
        choix = tab["choices"]
        if choix.apps:
            app, valeur = self._row_choice(i)
            widgets += [
                Select(
                    choix.apps,
                    value=app,
                    allow_blank=False,
                    classes="vmerp",
                    id=f"v{i}_erp",
                ),
                Select(
                    choix.options(app),
                    value=valeur,
                    allow_blank=False,
                    classes="vmver",
                    id=f"v{i}_ver",
                ),
            ]
        else:
            widgets.append(Static("", classes="vmver"))
        if tab["desktops"]:
            options = self._type_options(vm.get("distro"))
            valeur = vm.get("desktop") or SERVER
            if valeur not in [v for _lbl, v in options]:
                valeur = SERVER
            widgets.append(
                Select(
                    options,
                    value=valeur,
                    allow_blank=False,
                    id=f"v{i}_type",
                )
            )
        return widgets

    def extras_on_row_select(self, event, index, field, null=None) -> bool:
        """Traite branche / ERP / version / type / accès web d'UNE rangée.
        True quand c'est fait.

        Ce que ces choix partagent, et qui n'est pas évident : poser
        « value= » au montage fait émettre un Changed que Textual délivre
        APRÈS coup, et un verrou temporel ne l'attrape pas. Pris pour une
        saisie, cet écho surchargerait les champs de chaque VM dès
        l'affichage et rendrait le profil x1..x4 inopérant. On compare donc
        à ce que le modèle dit DÉJÀ : une valeur identique n'est pas une
        saisie, c'est l'écho.

        Cas limite assumé : choisir explicitement la valeur que le profil
        donne déjà n'enregistre pas de surcharge. La VM suivra donc le profil
        s'il change — ce qui est aussi le plus attendu quand on n'a rien
        changé de visible."""
        if field not in ("branch", "erp", "ver", "type", "access"):
            return False
        if field == "access":
            if self.extras_on_row_access(index, event.value):
                self._recompute()
                self._sync_row_access()
            return True
        vm_now = self.rows[index]["vm"]
        if field in ("erp", "ver"):
            # L'écho se reconnaît à ceci : la valeur est CELLE QU'ON VIENT
            # D'AFFICHER. Comparer les commandes ne suffit pas : une
            # commande imposée que la liste n'offre pas s'affiche sur le
            # premier choix, et l'écho de ce choix effacerait l'imposition.
            choix = self._extras["choices"]
            app, valeur = self._row_choice(index)
            if event.value == (app if field == "erp" else valeur):
                return True
            if field == "erp":
                # Un autre ERP prend la version du défaut de la rangée
                # quand c'est le même ERP, sinon sa version par défaut ; ses
                # versions ne sont pas celles que la rangée montre, d'où le
                # remontage forcé.
                app = event.value
                d_app, d_val = choix.of_cmd(self._row_default_cmd(index))
                valeur = d_val if app == d_app else choix.default(app)
                self._shown_ids = ()
            else:
                valeur = event.value
            cmd = choix.cmd(app, valeur, self._app_options(app))
            if not cmd or cmd == self._row_cmd(index):
                return True
            self._set_row_install(index, cmd)
            self._recompute()
            return True
        if field == "branch":
            # « la branche du formulaire » n'est pas une surcharge : la VM
            # doit suivre si on la change en haut.
            if event.value == (vm_now.get("branch") or self._branch()):
                return True
            self._set_override(
                index,
                "branch",
                "" if event.value == self._branch() else event.value,
            )
            self._recompute()
            return True
        nouveau = "" if event.value == SERVER else event.value
        if nouveau == (vm_now.get("desktop") or ""):
            return True
        self._set_override(index, "desktop", nouveau)
        # Devenue graphique, la VM monte au plancher de RAM d'un bureau, et
        # le relèvement est écrit en SURCHARGE : revenir au serveur ne le
        # retire pas, une valeur ne baisse jamais d'elle-même sous les yeux de
        # l'utilisateur. Une valeur déjà au-dessus du plancher reste.
        plancher = desktop_ram(
            vm_now.get("ram"), nouveau, self._extras["desktop_min_ram"]
        )
        if plancher != vm_now.get("ram"):
            self._set_override(index, "ram", plancher)
        # « Serveur » est un choix légitime, pas un retrait : on le note
        # explicitement pour qu'il tienne face au défaut.
        if event.value == SERVER:
            cle = self._row_key(index)
            if cle is not None:
                self.overrides.setdefault(cle, {})["desktop"] = ""
        self._recompute()
        return True

    # ------------------------------------------------------------------ #
    # Redessiner
    # ------------------------------------------------------------------ #
    def _render_store(self) -> None:
        """Grise le choix quand aucune VM ne le concerne, et dit pourquoi."""
        widget = self._widget("#f_store")
        if widget is None:
            return
        needed = self._app_store_needed()
        _installe, quelque_chose = self._install_state()
        widget.disabled = not (needed and quelque_chose)
        note = self._widget("#storewarn")
        if note is not None:
            note.update(
                ""
                if needed
                else f"  {t('No graphical VM on a snap-based distro.')}"
            )

    def _render_tools(self) -> None:
        """Grise chaque case qu'AUCUNE VM retenue ne peut recevoir, et NOMME
        ce qui sera écarté.

        Une case par outil, et non un blocage en bloc : sur un parc de
        serveurs les IDE se grisent, la compilation mobile reste offerte.
        Cocher Android Studio sur un parc ARM ne produit rien — le dire ici
        évite de le découvrir dans le journal d'installation."""
        tab = self._extras
        if not tab["vm_tools"]:
            return
        installe, quelque_chose = self._install_state()
        for key, _label, _hint in tab["vm_tools"]:
            widget = self._widget(f"#f_tool_{key}")
            if widget is None:
                continue
            usable = any(self._tools_for_vm(vm, (key,)) for vm in self.vms)
            # Un outil de la phase « après » vit DANS le dépôt ERPLibre :
            # sans installation, il n'a rien où s'installer, bureau ou pas.
            offert = (
                installe
                if tab["tool_phases"].get(key) == "after"
                else quelque_chose
            )
            widget.disabled = not (usable and offert)
        picked = self._vm_tools()
        skipped = sorted(
            {
                vm["name"]
                for vm in self.vms
                for k in picked
                if k not in self._tools_for_vm(vm, picked)
            }
        )
        note = self._widget("#toolwarn")
        if note is not None:
            note.update(
                f"  ⚠ {t('Partly skipped (arch or desktop):')} "
                f"{', '.join(skipped)}"
                if skipped
                else ""
            )

    def _render_mise(self) -> None:
        """Grise le choix quand aucune VM retenue n'est servie par mise, ou
        quand rien ne s'installe, et NOMME les architectures qui retomberont
        sur pyenv."""
        widget = self._widget("#f_python")
        if widget is None:
            return
        installe, _quelque_chose = self._install_state()
        widget.disabled = not (self._mise_usable() and installe)
        ecartees = sorted(
            {
                vm["arch"]
                for vm in self.vms
                if vm.get("arch") not in self._extras["mise_arches"]
            }
        )
        note = self._widget("#miswarn")
        if note is not None:
            note.update(
                f"  ⚠ {t('mise has no binary for:')} "
                f"{', '.join(ecartees)} — {t('those VMs use pyenv')}"
                if ecartees
                else ""
            )

    def render_extras(self) -> None:
        """Les quatre, dans l'ordre, puis les cases des applications
        optionnelles, qui suivent l'ERP des rangées. Appelée à la fin de
        chaque recalcul."""
        self._render_mise()
        self._render_store()
        self._render_tools()
        self._sync_usb_deck()
        self._sync_app_options()

    def _usb_offered(self) -> bool:
        """Vrai quand au moins une VM retenue est graphique et a un bus
        USB : sans elle, la case ne changerait rien."""
        from script.todo.deploy_form_lib import usb_eligible

        return any(usb_eligible(vm) for vm in getattr(self, "vms", ()) or ())

    def _sync_usb_deck(self) -> None:
        """Montre la case USB et ses lignes seulement quand elle a un objet.
        Cachée, elle vaut « non » (usb_values)."""
        vu = self._usb_offered()
        for sel in ("#f_usb_deck", "#t_usb_deck", "#t_usb_deck_first"):
            widget = self._widget(sel)
            if widget is not None:
                widget.display = vu

    def usb_values(self) -> dict:
        """Le fragment de spec de la case USB.

        « usb_hostdev » : les sélecteurs des decks de l'hôte
        (usb_deck_selectors), ou True pour un hôte distant (les decks
        branchés, lus à la création) ; « spice_usbredir » : la redirection
        SPICE. Vide quand la case est absente, cachée ou décochée."""
        from script.todo.deploy_form_lib import usb_deck_selectors

        case = self._widget("#f_usb_deck")
        coche = bool(
            case is not None
            and case.value
            and case.display
            and self._usb_offered()
        )
        if not coche:
            return {"usb_hostdev": [], "spice_usbredir": False}
        if getattr(self, "_usb_remote", False):
            hostdev = True
        else:
            hostdev = usb_deck_selectors(self._extras["usb_devices"])
        return {
            "usb_hostdev": hostdev,
            "spice_usbredir": getattr(self, "_usb_spice", True),
        }

    def _sync_install_deps(self) -> None:
        """Grise ce que le choix d'installation rend SANS EFFET.

        Trois états et non deux, parce que la commande distante en a trois :
        rien du tout, un bureau seul, ou une installation complète. Sans
        installation MAIS avec un bureau, le magasin d'applications et les
        outils de la phase « avant » servent encore — les griser mentirait
        autant que de laisser actif ce qui ne fait rien. La branche, le
        profil et l'interpréteur Python, eux, ne servent qu'à l'installation.

        Le type de VM et le suivi ne sont jamais grisés : le premier est
        l'autre moitié de la décision, le second regarde la VM arriver même
        quand rien ne s'installe. La production se grise aussi quand le
        profil commun est celui d'un ERP dev_only (Dolibarr), qui s'installe
        en développement, et une ligne dit pourquoi ; sa coche reste telle
        quelle."""
        installe, quelque_chose = self._install_state()
        app = self._common_app()
        dev_seul = installe and app.dev_only
        for cible, actif in (
            ("#f_branch", installe),
            ("#f_erp", installe),
            ("#f_version", installe),
            ("#f_prod", quelque_chose and not dev_seul),
        ):
            widget = self._widget(cible)
            if widget is not None:
                widget.disabled = not actif
        note = self._widget("#t_prod_note")
        if note is not None:
            if dev_seul:
                note.update(t(app.prod_note))
            note.display = dev_seul
        self._sync_access()
        self._sync_app_options()
        # Le magasin, les outils et l'interpréteur Python ont leur PROPRE
        # raison de se griser (architecture, bureau, distribution) : ils
        # composent les deux dans « _render_* », qui a le dernier mot.
        # Le titre suit ses champs : une section entière se lit inactive d'un
        # coup d'œil, au lieu de se déduire de trois widgets ternes.
        for cible, actif in (
            ("#t_erp", installe),
            ("#t_store", quelque_chose),
            ("#t_tools", quelque_chose),
            ("#t_python", installe),
        ):
            widget = self._widget(cible)
            if widget is not None:
                widget.set_class(not actif, "off")
        # Les rangées portent les mêmes choix, par VM.
        for i in range(len(getattr(self, "rows", ()))):
            for cible in (f"#v{i}_branch", f"#v{i}_erp", f"#v{i}_ver"):
                widget = self._widget(cible)
                if widget is not None:
                    widget.disabled = not installe

    # ------------------------------------------------------------------ #
    # Les messages, et la spec
    # ------------------------------------------------------------------ #
    def _erp_set_versions(self, app, value=None) -> None:
        """Donne à #f_version les choix de `app`, sur `value` quand elle y
        est, sinon sur la valeur par défaut de `app`. Sous prevent() : ce
        remplacement n'est pas une saisie, et son Changed, délivré après
        coup, serait pris pour une."""
        from textual.widgets import Select

        widget = self._widget("#f_version")
        if widget is None:
            return
        choix = self._extras["choices"]
        options = choix.options(app)
        if value not in [v for _l, v in options]:
            value = choix.default(app)
        with self.prevent(Select.Changed):
            widget.set_options(options)
            if options:
                widget.value = value
        self._erp_shown = app

    def erp_on_select(self, event) -> bool:
        """Traite le choix commun #f_erp / #f_version, et l'accès web
        #f_access. True quand c'est fait ; l'appelant recalcule ensuite son
        plan.

        Un autre ERP remplace les choix de la liste Version et force le
        remontage des rangées, dont les listes Version changent aussi. Le
        choix commun reprend la main sur les rangées non figées, comme
        l'ancien profil unique."""
        ident = getattr(event.select, "id", "")
        if ident == "f_access":
            # Le choix commun reprend la main sur l'accès web des rangées
            # non figées ; il change aussi le refus d'une rangée NixOS.
            self._clear_overrides(("access",))
            self._sync_access()
            return True
        if ident not in ("f_erp", "f_version"):
            return False
        if (
            ident == "f_erp"
            and isinstance(event.value, str)
            and event.value != self._erp_shown
        ):
            self._erp_set_versions(event.value)
            self._shown_ids = ()
        self._clear_overrides(("install_cmd",))
        self._sync_install_deps()
        return True

    def _hist_prepare(self, snap) -> None:
        """Appelée par l'historique avant de reposer les champs : #f_version
        reçoit les choix de l'ERP de l'instantané, sans quoi sa valeur,
        absente des choix de l'ERP affiché, serait laissée de côté.

        Un instantané de production qui ne porte pas #f_access, pris avant
        ce champ, pose l'accès direct : il se rejoue comme il a été pris."""
        widgets = snap.get("widgets") or {}
        app = widgets.get("f_erp")
        if isinstance(app, str) and app != self._erp_shown:
            self._erp_set_versions(app)
        champ = self._widget("#f_access")
        if widgets.get("f_prod") and "f_access" not in widgets and champ:
            champ.value = erp.access.DIRECT

    def extras_on_select(self, event) -> bool:
        """Traite le sélecteur de fuseau. Rend True quand c'est fait, pour
        que l'appelant s'arrête là.

        « libre… » révèle la saisie ; un fuseau choisi la referme et y
        recopie le nom, seule valeur que lit `extras_values` — un seul
        endroit porte la réponse."""
        if getattr(event.select, "id", "") != "f_tz_sel":
            return False
        free = event.value is FREE
        field = self._widget("#f_tz")
        if field is None:
            return True
        field.display = free
        field.disabled = not free
        if free:
            field.focus()
        elif isinstance(event.value, str):
            field.value = event.value
        return True

    def extras_values(self) -> dict:
        """Le fragment de spec que ces réglages produisent."""
        return {
            "timezone": self._timezone(),
            "desktop": self._default_desktop(),
            "vm_tools": self._vm_tools(),
            "python_provider": self._python_provider(),
            "app_store": self._app_store(),
            **self.credentials_values(),
            **self.usb_values(),
        }
