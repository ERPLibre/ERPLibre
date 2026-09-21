#!/usr/bin/env python3
# © 2021-2026 TechnoLibre (http://www.technolibre.ca)
# License AGPL-3.0 or later (http://www.gnu.org/licenses/agpl)
"""Formulaire Textual de déploiement QEMU, et vue de progression.

Deux interfaces mènent au même déploiement : les invites en ligne de
`todo.py` et ce formulaire. Toutes deux produisent la MÊME structure — la
« spec » — que `TODO._qemu_run_spec` consomme. Rien n'est décidé ici qui ne
puisse l'être là-bas, et réciproquement.

- build_vms(...) / plan_rows(...) : logique pure, testable sans terminal.
- run_deploy_form(ctx, run_app=True) : le formulaire ; renvoie une spec ou None.
- run_deploy_progress(jobs, ...) : blocs repliables par VM pendant le
  déploiement, avec copie du log vers le presse-papiers (OSC 52).

Le formulaire ne lance AUCUNE commande privilégiée ni réseau : tout appel
`virsh` passe par sudo et une invite de mot de passe casserait l'affichage
Textual. Les données coûteuses (domaines existants, branches distantes) sont
préchargées par l'appelant et arrivent dans `ctx`.
"""

from __future__ import annotations

import os
import re

try:
    from script.todo.todo_i18n import t
except Exception:  # pragma: no cover - repli si i18n indisponible

    def t(key: str) -> str:
        return key


# Le socle commun aux deux formulaires (QEMU/KVM et Proxmox VE). Réexporté
# tel quel : les appelants historiques importent encore ces noms ICI.
from script.todo import vm_profiles
from script.todo.deploy_form_extras import SERVER, ExtrasMixin
from script.todo.deploy_form_history import HistoryMixin
from script.todo.deploy_form_lib import (  # noqa: F401
    CLIP_LIMIT,
    CSS_BASE,
    FREE,
    INPUT_TO_FIELD,
    RES_FIELDS,
    RES_FMT,
    SELECT_TO_FIELD,
    STABLE_IP_CHOICES,
    apply_overrides,
    apply_profile,
    balloon_max,
    branch_default,
    branch_order,
    build_spec,
    build_vms,
    clean_hostname,
    clip_payload,
    copy_name,
    disk_gb,
    disk_note,
    entry_key,
    expand_copies,
    fmt_dur,
    gib,
    hotplug_max,
    motifs_hors_ligne,
    parse_disk,
    parse_ram,
    plan_rows,
    plan_totals,
    positive_int,
    res_choices,
    res_labels,
    res_row_widgets,
    res_value,
    run_deploy_progress,
    stable_ip_choice,
    vm_name,
    vm_status,
)
from script.todo.deploy_form_plan import (  # noqa: F401
    PlanMixin,
    preview_screen,
    rename_screen,
)


# --------------------------------------------------------------------------- #
# Formulaire Textual
# --------------------------------------------------------------------------- #
def run_deploy_form(ctx, run_app: bool = True):
    """Formulaire de déploiement. Renvoie une spec, ou None si annulé.
    `run_app=False` renvoie l'instance sans la lancer (tests headless)."""
    from textual.app import App, ComposeResult
    from textual.binding import Binding
    from textual.containers import Horizontal, Vertical, VerticalScroll
    from textual.widgets import (
        Button,
        Checkbox,
        Footer,
        Header,
        Input,
        RadioButton,
        RadioSet,
        Select,
        SelectionList,
        Static,
    )

    # Textual 8 a ramené Select.BLANK à un alias déprécié valant False ; le
    # sentinelle « rien de choisi » est Select.NULL. Comparer à BLANK ne
    # filtrait donc plus rien, et NoSelection — dépourvu de __bool__, donc
    # tenu pour vrai — passait pour une valeur jusque dans les totaux.
    SELECT_NULL = getattr(Select, "NULL", Select.BLANK)

    catalog = ctx["catalog"]
    arches = ctx["arches"]
    domains = set(ctx.get("domains") or [])
    profiles = ctx.get("install_profiles") or []
    # {système: (libellé, commande)} — ce qu'un système impose d'installer.
    distro_profiles = ctx.get("distro_profiles") or {}
    # Les commandes qui ne posent PAS ERPLibre : sa marge disque ne les suit
    # pas. DÉDUITES des profils imposés — une seconde clé de contexte à tenir
    # en accord avec la première aurait fini par en différer, et la marge
    # serait revenue sans qu'on le voie. Jugé sur la commande effective de la
    # rangée : un choix explicite compte donc autant que la règle du système.
    no_erplibre = {impose[1].strip() for impose in distro_profiles.values() if impose}
    branches = branch_order(
        ctx.get("branches") or ["master"], ctx.get("branch_current")
    )
    host_cpu = ctx.get("host_cpu") or 2
    free_ram = ctx.get("free_ram") or 0
    free_disk = ctx.get("free_disk") or 0
    total_disk = ctx.get("total_disk") or 0
    base_vcpus = ctx.get("base_vcpus") or 2
    extra_disk = ctx.get("extra_disk_gb") or 0
    # {clé de saveur: suffixe de nom}, fourni par todo.py qui décrit les
    # saveurs — on ne le redéfinit pas ici.
    desktop_suffixes = dict(ctx.get("desktop_suffixes") or {})
    defaults = ctx.get("defaults") or {}
    # Le cache est-il en marche sur cet hôte ? Lu du CONTEXTE, comme les
    # autres mesures de la machine, et non de « defaults » : celui-là ne porte
    # que ce qu'on veut PRÉ-COCHER, et il est vide au premier affichage — la
    # case ne paraissait donc jamais, quel que soit l'état du cache.
    cache_offert = bool(ctx.get("cache_offert"))
    result = {"spec": None}

    AUTO = "__auto__"

    def entry_label(e):
        star = " *" if e.get("default") else ""
        return (
            f"{e['distro']} {e['version']}{star} [{e['arch']}]  "
            f"RAM≥{e['ram']}Mo  {e['disk']}"
        )

    class DeployForm(HistoryMixin, ExtrasMixin, PlanMixin, App):
        # Le socle porte la mise en page et les modales ; ne reste ici que ce
        # qui nomme les widgets propres à QEMU/KVM.
        CSS = (
            CSS_BASE
            + """
        SelectionList { height: 10; border: solid $panel; }
        RadioSet { height: auto; layout: horizontal; }
        /* Ces deux règles portent « .vmrow Select » EN PLUS de leur classe :
        « .vmrow Select » (une classe + un type) l'emporte sur « .vmbranch »
        (une classe) par spécificité CSS. Écrites simplement, elles étaient
        silencieusement écrasées à 15 — et le test, qui ne vérifiait que la
        présence de la classe, passait sans rien prouver. La branche porte des
        noms longs (« 1.6.0 », « develop », « feature/xyz ») : trop étroite, la
        liste les tronque et on ne sait plus ce qu'on a choisi. */
        .vmrow Select.vmbranch { width: 34; }
        .vmrow Select.vmprof { width: 40; }
        """
        )
        # Touches de fonction plutôt que ctrl+lettre : ctrl+p est pris par la
        # palette de commandes de Textual, et une lettre seule serait avalée
        # par le champ de saisie qui a le focus.
        BINDINGS = [
            ("f5", "deploy", t("Deploy")),
            ("f4", "clear_vm", t("Reset VM")),
            ("f3", "preview", t("Preview")),
            ("f9", "dump_state", t("Diagnostic dump")),
            ("f6", "select_all", t("All")),
            ("f7", "select_main", t("Main versions")),
            ("f8", "select_none", t("None")),
            ("f1", "help", t("Help")),
            # « ? » aussi, parce que c'est la touche qu'on essaie d'abord.
            # Cachée du pied de page : la même action deux fois s'y lirait
            # comme deux aides. Un champ de saisie qui a le focus l'avale, et
            # c'est pourquoi F1 existe à côté.
            Binding("?", "help", t("Help"), show=False),
            # « h » ouvre l'historique, mais un champ de saisie qui a le
            # focus l'avale, comme « ? » : F2 l'ouvre de partout, et
            # ctrl+z / ctrl+y, qu'aucun champ ne prend, reculent et
            # avancent d'un pas sans l'ouvrir.
            ("h", "history", t("History")),
            Binding("f2", "history", t("History"), show=False),
            # Cachées du pied de page : elles y repousseraient Échap hors de
            # l'écran. La liste de l'historique les nomme.
            Binding("ctrl+z", "undo", t("Undo"), show=False),
            Binding("ctrl+y", "redo", t("Redo"), show=False),
            ("escape", "cancel", t("Cancel")),
        ]

        def __init__(self):
            super().__init__()
            self.arch = ctx.get("native") or arches[0]
            self.profile = "1"
            self.custom = {}
            self._free = {}
            self.overrides = {}
            # Vrai pendant qu'on repositionne les widgets nous-mêmes : sans
            # ce verrou, poser une valeur déclencherait on_select_changed, qui
            # réécrirait une surcharge — une boucle qui se nourrit seule.
            self._syncing = False
            # Jeu de VM actuellement monté dans le panneau droit.
            self._shown_ids = ()
            self.extras_init(ctx, branches, profiles)
            # Génération du jeu de rangées monté. Les identifiants de widgets
            # portent un RANG, et le rang se décale quand on coche ou décoche
            # une entrée : un événement émis par un widget déjà détruit
            # s'appliquerait alors à la VM qui a pris sa place. Chaque widget
            # de rangée retient sa génération ; ceux d'une génération périmée
            # sont ignorés.
            self._gen = 0
            # VM dont les ressources sont FIGÉES, par identité de catalogue.
            # Distinct des surcharges : une VM peut être modifiée sans être
            # verrouillée, et le verrou fige TOUT, pas seulement ce qu'on a
            # touché.
            self.locked = set()
            # {clé de base: nombre d'exemplaires EN PLUS du premier}.
            self.copies = {}
            self.rows = []
            self.vms = []
            self.rows = []
            # Valeur du suivi avant que la coupure ne le force : posée ici
            # pour que l'historique la garde dès l'ouverture.
            self._suivi_avant = True
            self.hist_init()

        # -- construction de l'écran ----------------------------------- #
        def compose(self) -> ComposeResult:
            yield Header()
            with Horizontal(id="body"):
                with VerticalScroll(id="fields"):
                    # Une LIGNE, et non un choix : ce chemin ne pilote que
                    # le backend local, et offrir une main qu'on ne peut pas
                    # jouer vaut moins que de dire laquelle est en jeu. Elle
                    # se change dans Deploy › Backends de VM.
                    yield Static(
                        f"{t('Backend:')} {ctx.get('backend', '')}",
                        id="t_backend",
                        classes="grouptitle",
                    )
                    # La posture est un CHOIX, là où le backend n'est qu'une
                    # ligne : celle-ci, ce chemin sait l'honorer. Elle est
                    # au niveau du déploiement, juste sous la machine, parce
                    # qu'elle décrit le réseau de la machine et non ce qu'on
                    # installe dedans.
                    yield Static(t("Network posture"), classes="grouptitle")
                    # LES LIBELLÉS, et la valeur reste le nom de posture :
                    # c'est lui que la spec porte. Le repli sur les noms
                    # bruts garde l'écran utilisable si un contexte plus
                    # ancien ne porte pas encore les choix.
                    choix = ctx.get("posture_choices") or vm_profiles.choices()
                    yield Select(
                        choix,
                        # LE PREMIER CHOIX OFFERT, et non un blanc : un
                        # Select sans blanc autorisé REFUSE une liste vide
                        # et une valeur absente. Le repli d'avant était un
                        # contexte plus ancien — donc une liste vide, donc
                        # l'écran qui ne monte pas du tout.
                        value=ctx.get("posture") or choix[0][1],
                        allow_blank=False,
                        id="f_posture",
                    )
                    # CE QU'ELLE APPLIQUE, sous elle. Un nom sans cette
                    # ligne vend l'assurance que le registre s'interdit de
                    # donner : une politique déclarée sans mécanisme se
                    # comporte comme l'absence de politique.
                    yield Static("", id="t_posture_effet", classes="hint")
                    # Sous la posture parce qu'on les lit ensemble, et
                    # SÉPARÉE d'elle parce qu'aucune des deux ne se déduit
                    # de l'autre : le déploiement refuse le couple
                    # incohérent, il ne le devine pas.
                    yield Checkbox(
                        t("This machine carries real data"),
                        value=bool(ctx.get("real_data", False)),
                        id="f_real_data",
                    )
                    yield Static(t("Architecture"), classes="grouptitle")
                    with RadioSet(id="f_arch"):
                        for a in arches:
                            label = a if a != "all" else t("all archs")
                            yield RadioButton(label, value=a == self.arch)
                    yield Static(t("Catalog"), classes="grouptitle")
                    yield SelectionList(id="f_catalog")
                    yield Static(
                        t("Resources — applied to ALL VMs"),
                        classes="grouptitle",
                    )
                    with RadioSet(id="f_profile"):
                        for label in ("x1", "x2", "x3", "x4"):
                            yield RadioButton(label, value=label == "x1")
                        yield RadioButton(t("custom"))
                    # Chaque ressource offre ses suggestions plus « libre… »,
                    # qui révèle une saisie. C'est l'équivalent TUI de la règle
                    # de la CLI : une lettre choisit une suggestion, un chiffre
                    # vaut pour lui-même.
                    yield Select(
                        [(str(c), c) for c in ctx["cpu_presets"]]
                        + [(t("free value…"), FREE)],
                        prompt=t("vCPU"),
                        id="f_vcpus",
                        disabled=True,
                    )
                    yield Input(
                        placeholder=t("vCPU"),
                        id="c_vcpus",
                        classes="freeval",
                        disabled=True,
                    )
                    yield Select(
                        [(f"{m} ({m // 1024}G)", m) for m in ctx["ram_presets"]]
                        + [(t("free value…"), FREE)],
                        prompt=t("RAM: 2048 or 8G"),
                        id="f_ram",
                        disabled=True,
                    )
                    yield Input(
                        placeholder=t("RAM: 2048 or 8G"),
                        id="c_ram",
                        classes="freeval",
                        disabled=True,
                    )
                    yield Select(
                        [(d, d) for d in ctx["disk_presets"]]
                        + [(t("free value…"), FREE)],
                        prompt=t("Disk"),
                        id="f_disk",
                        disabled=True,
                    )
                    yield Input(
                        placeholder=t("Disk (e.g. 250G, 1.5T)"),
                        id="c_disk",
                        classes="freeval",
                        disabled=True,
                    )
                    yield Static(
                        f"  {t('The profile and these fields change EVERY VM.')}"
                        f"\n  {t('A VM edited on the right (marked) keeps its own.')}",
                        id="scopetarget",
                    )
                    yield from self.compose_vm_type()
                    # La case commande TOUTE installation — ERPLibre, Odoo, mais
                    # aussi l'hyperviseur Proxmox VE. Nommée « ERPLibre », elle
                    # laissait croire qu'un système Proxmox s'installerait
                    # quand même : rapporté, une VM Proxmox est restée une
                    # Debian nue. Placée SOUS le type de VM, juste avant les
                    # sections qu'elle commande.
                    yield Static(
                        t("Installation"),
                        id="t_install",
                        classes="grouptitle",
                    )
                    yield Checkbox(
                        t("Install software in the VM"),
                        value=defaults.get("install", True),
                        id="f_install",
                    )
                    yield Select(
                        [(b, b) for b in branches],
                        value=branch_default(branches, ctx.get("branch_current")),
                        allow_blank=False,
                        id="f_branch",
                    )
                    yield Select(
                        [(lbl, i) for i, (lbl, _c) in enumerate(profiles)],
                        value=0 if profiles else SELECT_NULL,
                        allow_blank=not profiles,
                        id="f_profile_install",
                    )
                    yield from self.compose_install_extras()
                    # Aucune case pour le cache : l'interception est
                    # transparente et vaut pour tout le pont, donc une VM ne
                    # peut pas s'y soustraire. Décocher aurait produit une VM
                    # détournée SANS l'autorité, cassée sur chaque
                    # téléchargement HTTPS. Le seul contournement est
                    # d'arrêter le service, ce que le guide dit.
                    yield from self.compose_timezone()
                    yield Static("SSH", classes="grouptitle")
                    yield Input(
                        value=ctx.get("ssh_key") or "",
                        placeholder=t("SSH public key path"),
                        id="f_key",
                    )
                    yield Checkbox(
                        t("Add each VM to ~/.ssh/config"),
                        value=defaults.get("add_ssh_config", True),
                        id="f_sshcfg",
                    )
                    # Rangée avec SSH : c'est l'adresse que l'entrée
                    # ~/.ssh/config et known_hosts retiennent qui doit
                    # survivre au redémarrage.
                    yield Static(
                        f"  {t('Stable IP address across reboots')}",
                        classes="grouptitle",
                    )
                    yield Select(
                        [(t(lbl), val) for val, lbl in STABLE_IP_CHOICES],
                        value=stable_ip_choice(defaults.get("stable_ip")),
                        allow_blank=False,
                        id="f_stable_ip",
                    )
                    yield from self.compose_credentials()
                    yield from self.compose_python()
                    # Hors de la section « Installation » : le suivi
                    # regarde la VM ARRIVER, même quand rien ne s'installe.
                    # Rangé dans cette section, il se serait grisé avec elle —
                    # et décocher ERPLibre avait déjà fait disparaître le
                    # tableau de bord une fois.
                    yield Static(
                        t("Monitoring and parallelism"),
                        id="t_deploy",
                        classes="grouptitle",
                    )
                    yield Checkbox(
                        t("Monitoring dashboard"),
                        value=defaults.get("monitor", True),
                        id="f_monitor",
                    )
                    # Indépendante du type de VM : une machine sans console
                    # peut vouloir un virtio-gpu accéléré — rendu hors écran,
                    # ou émulateur qui tourne dedans. Sans écran,
                    # « egl-headless » n'ouvre aucun port.
                    yield Checkbox(
                        t("3D acceleration (host GPU), even without a screen"),
                        value=defaults.get("gpu3d", False),
                        id="f_gpu3d",
                    )
                    # Matériel de la VM, comme la 3D : le Stream Deck de
                    # l'hôte et l'affichage SPICE de la redirection USB.
                    yield from self.compose_usb_deck()
                    # Le plafond du ballon, pour tout le parc : vide, chaque
                    # VM démarre comme avant, son plafond égal à sa RAM.
                    yield Static(f"  {t('RAM max (balloon)')}")
                    yield Input(
                        value=str(defaults.get("max_ram") or ""),
                        placeholder=t("RAM max (balloon): empty = RAM"),
                        id="f_max_ram",
                    )
                    yield Static(
                        "  "
                        + t(
                            "Above the RAM, the VM can grow up to it without"
                            " a reboot; the guest reserves ~1.6% of it."
                        )
                    )
                    # virtio-mem, pour tout le parc : vide, aucune VM n'en
                    # reçoit ; x86_64 seulement, le récapitulatif le dit.
                    yield Static(f"  {t('RAM hotplug (virtio-mem)')}")
                    yield Input(
                        value=str(defaults.get("hotplug_ram") or ""),
                        placeholder=t("RAM hotplug (virtio-mem): empty = none"),
                        id="f_hotplug_ram",
                    )
                    yield Static(
                        "  "
                        + t(
                            "The most RAM the VM can reach while it runs,"
                            " plugged by virtio-mem; nothing is reserved"
                            " until it is added, and the guest needs Linux"
                            " 5.8 or later."
                        )
                    )
                    # Offerte seulement là où elle a un effet : sans cache
                    # actif, rien n'intercepte, et une case qui ne change
                    # rien apprend au lecteur une chose fausse.
                    if cache_offert:
                        yield Checkbox(
                            t("Keep this VM out of the download cache"),
                            value=defaults.get("cache_bypass", False),
                            id="f_cache_bypass",
                        )
                    # Révélés par la case « AI coding tools » du bloc des
                    # outils : sans elle, ni l'agent ni l'identité git n'ont
                    # d'objet, et trois widgets de plus encombrent un écran
                    # déjà dense. Le nom et le courriel sont pré-remplis avec
                    # l'identité de l'HÔTE — c'est ce que la VM reçoit
                    # aujourd'hui, et un champ vide la ferait croire absente.
                    yield Static(
                        f"  {t('AI coding tools')}",
                        id="t_ai",
                        classes="grouptitle",
                    )
                    yield Select(
                        [("Claude Code", "claude"), ("opencode", "opencode")],
                        value=defaults.get("ai_agent") or "claude",
                        allow_blank=False,
                        id="f_ai_agent",
                    )
                    yield Input(
                        value=defaults.get("git_name", ""),
                        placeholder=t("Name for git"),
                        id="f_git_name",
                    )
                    yield Input(
                        value=defaults.get("git_email", ""),
                        placeholder=t("Email for git"),
                        id="f_git_email",
                    )
                    # Le parallélisme reste dans « Déploiement » : c'est le
                    # nombre de VM menées de front, pas une option
                    # d'installation.
                    yield Static(f"  {t('Parallelism')}")
                    # Cochée, la case donne une exécution PAR installation :
                    # le plafond du nombre de CPU ne s'applique plus. Décochée,
                    # le nombre reprend la main, et son défaut suit l'hôte —
                    # la CLI comptait déjà les CPU, la TUI restait figée à 4.
                    yield Checkbox(
                        t("One run per install"),
                        value=defaults.get("par_per_install", True),
                        id="f_par_all",
                    )
                    yield Select(
                        [(str(n), n) for n in range(1, host_cpu + 1)],
                        value=host_cpu,
                        allow_blank=False,
                        disabled=True,
                        id="f_par",
                    )
                    # Offerte seulement là où le cache tourne : sans lui il
                    # n'y a pas d'amont à couper, et la case ne ferait rien.
                    # Elle coupe l'internet du cache, la sortie directe des VM
                    # et la résolution des noms par l'internet, le temps du
                    # déploiement ; les VM gardent l'hôte : le cache, et des
                    # noms que l'hôte leur répond seul.
                    if cache_offert:
                        yield Static(
                            t("Network"),
                            id="t_network",
                            classes="grouptitle",
                        )
                        yield Checkbox(
                            t("No internet connection"),
                            value=defaults.get("offline", False),
                            id="f_offline",
                        )
                        yield Static(
                            f"  {t('Cuts internet for the cache and the VMs: proves')}"
                        )
                        yield Static(
                            f"  {t('the install builds from what the cache holds.')}"
                        )
                        # Découvert par la case, comme le bloc IA : ce qui
                        # suit ne concerne que celui qui vient de la cocher.
                        yield Static(
                            f"  ⚠ {t('The cut hits every user of the cache:')}",
                            id="t_offline_w1",
                        )
                        yield Static(
                            f"    {t('a deployment run from another terminal')}",
                            id="t_offline_w2",
                        )
                        yield Static(
                            f"    {t('goes offline too, without asking for it.')}",
                            id="t_offline_w3",
                        )
                        # La fin de la coupure suit celle des installations,
                        # pas celle du tableau de bord : c'est ce qu'on ne
                        # devine pas, le tableau de bord étant détachable.
                        yield Static(
                            f"  {t('Nothing is cut before F5: the upstream falls')}",
                            id="t_offline_w4",
                        )
                        yield Static(
                            f"    {t('at launch and comes back when the last install')}",
                            id="t_offline_w5",
                        )
                        yield Static(
                            f"    {t('ends (12 h at most), even with the monitor closed.')}",
                            id="t_offline_w6",
                        )
                        # Dit pourquoi le suivi est grisé : seul le chemin
                        # suivi confie ce retour à une unité systemd. Sans
                        # lui, l'amont revient dès que les VM ont une adresse
                        # quand rien ne s'installe, ou reste coupé pour de
                        # bon si le terminal se ferme pendant une
                        # installation synchrone.
                        yield Static(
                            f"  {t('The monitor stays ticked: it is what arms that return.')}",
                            id="t_offline_w7",
                        )
                with Vertical(id="right"):
                    # Une liste de widgets, pas un tableau : chaque VM porte
                    # SES listes déroulantes, modifiables sur place. Un
                    # DataTable ne sait pas héberger de widget.
                    yield VerticalScroll(id="plan")
                    yield Static("", id="totals")
            yield Footer()

        # Les widgets que la case « AI coding tools » découvre.
        _AI_WIDGETS = ("#t_ai", "#f_ai_agent", "#f_git_name", "#f_git_email")

        # L'avertissement que la case « Sans connexion internet » découvre.
        _OFFLINE_WIDGETS = tuple(f"#t_offline_w{n}" for n in range(1, 8))

        def _sync_offline(self) -> None:
            """Montre l'avertissement quand la coupure est demandée, et y
            force le suivi.

            Il dit ce qu'on ne devine pas : la coupure vaut pour TOUS les
            usagers du cache ; elle ne tombe qu'au lancement — cocher la case
            ne coupe rien, l'écran reste utilisable — et ne se lève qu'à la
            fin de la dernière installation, tableau de bord fermé ou non.

            Cette dernière promesse n'est tenue que par le déploiement suivi,
            le seul qui confie la levée à une unité systemd. Le suivi est donc
            coché et grisé tant que la case l'est ; la décocher le rend
            modifiable, avec la valeur qu'il avait avant.
            """
            case = self.query("#f_offline")
            vu = bool(case) and bool(case.first(Checkbox).value)
            for sel in self._OFFLINE_WIDGETS:
                for widget in self.query(sel):
                    widget.display = vu
            suivi = self.query_one("#f_monitor", Checkbox)
            if vu and not suivi.disabled:
                self._suivi_avant = suivi.value
                suivi.value = True
                suivi.disabled = True
            elif not vu and suivi.disabled:
                suivi.disabled = False
                suivi.value = getattr(self, "_suivi_avant", True)

        def _sync_ai(self) -> None:
            """Montre ou cache le bloc IA selon la case des outils.

            Cacher plutôt que griser : un champ grisé occupe la place et se
            lit comme un réglage qu'on aurait le droit de changer."""
            case = self.query("#f_tool_aidev")
            vu = bool(case) and bool(case.first(Checkbox).value)
            for sel in self._AI_WIDGETS:
                for widget in self.query(sel):
                    widget.display = vu

        def on_mount(self) -> None:
            self.title = t("Deploy ERPLibre VM(s)!")
            self._reload_catalog(first_load=True)
            self._sync_install_deps()
            self._sync_ai()
            self._sync_offline()
            self._sync_credentials()
            # L'origine de l'historique : prise au premier silence, une fois
            # passés les échos du montage.
            self._hist_touch()
            self._sync_posture()

        def _sync_posture(self) -> None:
            """Écrit sous le sélecteur ce que la posture choisie APPLIQUE.

            La ligne est composée par `vm_profiles` : ici il ne reste qu'une
            affectation, parce que ce fichier est du Textual et qu'aucune
            épreuve unitaire ne le pilote.
            """
            try:
                choisie = self.query_one("#f_posture", Select).value
                ligne = self.query_one("#t_posture_effet", Static)
            except Exception:  # pragma: no cover - widget absent
                return
            # `ctx` est la FERMETURE : la classe est définie dans
            # `run_deploy_form`, et le reste du fichier la lit ainsi.
            ligne.update((ctx.get("posture_screen") or {}).get(choisie, ""))

        # -- catalogue et recalcul ------------------------------------- #
        def _entries(self):
            return catalog.get(self.arch, [])

        def _reload_catalog(self, first_load=False):
            """(Re)charge la liste à cocher.

            RIEN n'est coché d'avance : déployer coûte cher, et une case
            pré-cochée ferait créer une VM que personne n'a demandée. Le « * »
            marque toujours la version principale, et F7 les coche toutes.

            Après un changement d'architecture, les cases déjà cochées sont
            conservées quand l'entrée existe encore — l'identité est
            (distro, version, archi), pas le rang dans la liste."""
            widget = self.query_one("#f_catalog", SelectionList)
            keep = (
                set()
                if first_load
                else {
                    entry_key(self._entries_before[i])
                    for i in widget.selected
                    if i < len(self._entries_before)
                }
            )
            widget.clear_options()
            entries = self._entries()
            for i, e in enumerate(entries):
                widget.add_option((entry_label(e), i, entry_key(e) in keep))
            self._entries_before = entries
            self._recompute()

        def _selected_entries(self):
            widget = self.query_one("#f_catalog", SelectionList)
            entries = self._entries()
            return [entries[i] for i in sorted(widget.selected)]

        # ------------------------------------------------------------ #
        # Ce que le socle du plan attend de nous
        # ------------------------------------------------------------ #
        def _presets(self):
            """Choix offerts par ressource. Le socle s'en sert pour savoir
            quand une valeur est « libre »."""
            return {
                "vcpus": ctx["cpu_presets"],
                "ram": ctx["ram_presets"],
                "disk": ctx["disk_presets"],
            }

        def _auto_name(self, index):
            """Le nom du catalogue, suffixé du bureau : ce que la VM
            reprendrait si on effaçait son nom."""
            return vm_name(
                self._plan_entries()[index]["name"],
                self.rows[index]["vm"].get("desktop"),
                desktop_suffixes,
            )

        def _lock_fields(self, index):
            """TOUT ce que la VM tient d'un choix commun est recopié, pas
            seulement les ressources : la branche et le profil Odoo en font
            partie. Les oublier laissait une VM « figée » changer de version
            d'ERPLibre dès qu'on touchait au choix générique, ce qui vide le
            mot de son sens.

            Les deux se résolvent AVANT d'être figés : « » y signifie « celle
            du formulaire », et geler une chaîne vide ne gèlerait rien."""
            vm = self.rows[index]["vm"]
            return {
                "vcpus": vm["vcpus"],
                "ram": vm["ram"],
                "disk": vm["disk"],
                "desktop": vm.get("desktop") or "",
                "branch": vm.get("branch") or self._branch(),
                "install_cmd": (vm.get("install_cmd") or self._row_default_cmd(index)),
                "install_label": (
                    vm.get("install_label")
                    or (profiles[self._row_profile_index(index)][0] if profiles else "")
                ),
            }

        def _recompute(self):
            entries = self._plan_entries()
            self.vms = build_vms(
                entries,
                self.profile,
                base_vcpus,
                host_cpu,
                self.custom,
                self.overrides,
                self._default_desktop(),
                desktop_suffixes,
                # Un bureau que le système de la VM n'installe pas la laisse
                # serveur, et une VM graphique reçoit le plancher de RAM d'un
                # bureau : les totaux et la spec lisent alors la vraie valeur.
                by_distro=self._extras["desktops_by_distro"],
                min_ram=self._extras["desktop_min_ram"],
            )
            # Ce qu'un système IMPOSE d'installer, posé sur le MODÈLE et pas
            # seulement à l'écran : le déploiement lit « install_cmd » VM par
            # VM, et une VM Proxmox laissée à vide recevait la commande
            # commune — donc ERPLibre et Odoo 18 sur un hyperviseur.
            for vm in self.vms:
                impose = distro_profiles.get(vm["distro"])
                if impose and not vm.get("install_cmd"):
                    vm["install_label"], vm["install_cmd"] = (
                        impose[0],
                        impose[1],
                    )
            self.rows = plan_rows(self.vms, domains)
            # ERPLibre et GNOME pèsent chacun sur le disque, et se cumulent.
            # Le supplément d'ERPLibre ne vaut que pour les VM qui l'auront
            # VRAIMENT : l'ajouter à une VM Proxmox gonflait son disque de
            # cinq gigaoctets pour un dépôt qu'elle ne clonera pas.
            installe = self.query_one("#f_install", Checkbox).value
            # Le bureau pèse sur le disque de la VM QUI LE PORTE, et d'elle
            # seule : un supplément commun mentait dès que les types
            # différaient d'une machine à l'autre.
            tools = self._vm_tools()
            for i, row in enumerate(self.rows):
                cmd_vm = row["vm"].get("install_cmd") or self._profile_cmd() or ""
                if installe and cmd_vm.strip() not in no_erplibre:
                    row["disk_gb"] += extra_disk
                # Le bureau et les outils ne pèsent que sur les VM qui
                # les reçoivent RÉELLEMENT : Android Studio n'existe qu'en
                # x86_64, les extensions GNOME n'ont de sens que sous GNOME.
                row["disk_gb"] += self._extras_disk_gb(row["vm"], tools)
            # Le plan doit MONTRER qu'une VM a été personnalisée : sans marque,
            # deux lignes aux ressources différentes n'ont aucune explication à
            # l'écran, et la surcharge est oubliée à la relecture. Le drapeau
            # vit sur la ligne d'affichage, jamais sur la VM : celle-ci part
            # telle quelle dans la spec, que la CLI produit à l'identique.
            for row, entry in zip(self.rows, entries):
                key = entry_key(entry)
                row["custom"] = bool(self.overrides.get(key))
                row["locked"] = key in self.locked
            self._render_plan()
            self.render_extras()
            # Tout changement du modèle passe par ici, y compris ceux qu'aucun
            # message ne porte : le renommage, F4, les copies, le verrou.
            self._hist_touch()

        # -- historique : ce que la mixin attend de ce formulaire -------- #
        def _hist_model_attrs(self):
            return (
                "arch",
                "profile",
                "custom",
                "_free",
                "overrides",
                "locked",
                "copies",
                "_suivi_avant",
            )

        def _hist_catalog(self):
            """Les cases cochées par IDENTITÉ : le rang change avec
            l'architecture, l'identité non."""
            entries = self._entries()
            return tuple(
                sorted(
                    entry_key(entries[i])
                    for i in self._catalog().selected
                    if i < len(entries)
                )
            )

        def _hist_restore_catalog(self, snap):
            widget = self._catalog()
            keys = set(snap["catalog"])
            entries = self._entries()
            if getattr(self, "_entries_before", None) is not entries:
                # Une autre architecture : la liste elle-même change.
                widget.clear_options()
                for i, e in enumerate(entries):
                    widget.add_option((entry_label(e), i, entry_key(e) in keys))
                self._entries_before = entries
                return
            # Même liste : la reconstruire perdrait sa position de défilement.
            widget.deselect_all()
            for i, e in enumerate(entries):
                if entry_key(e) in keys:
                    widget.select(i)

        def _hist_restore_radios(self, snap):
            self._hist_put(
                "f_arch",
                arches.index(self.arch) if self.arch in arches else -1,
            )
            self._hist_put(
                "f_profile",
                4 if self.profile == "custom" else int(self.profile) - 1,
            )

        def _hist_sync_derived(self, snap):
            """Ce que les gestionnaires auraient posé en recevant ces
            valeurs : les champs grisés, les saisies révélées."""
            custom = self.profile == "custom"
            for field, (sel, _inp) in RES_FIELDS.items():
                self.query_one(sel, Select).disabled = not custom
                self._show_free(field, custom and self._free.get(field))
            self.query_one("#f_par", Select).disabled = self.query_one(
                "#f_par_all", Checkbox
            ).value
            fuseau, saisie = self._widget("#f_tz_sel"), self._widget("#f_tz")
            if fuseau is not None and saisie is not None:
                saisie.display = fuseau.value is FREE
                saisie.disabled = fuseau.value is not FREE
            self._sync_install_deps()
            self._sync_ai()
            self._sync_credentials()
            # _sync_offline réécrit le suivi et sa mémoire depuis l'état
            # qu'elle quitte : ceux de l'instantané l'emportent.
            self._sync_offline()
            self._suivi_avant = snap.get("_suivi_avant", True)
            self._hist_put("f_monitor", snap["widgets"].get("f_monitor"))

        def _hist_sync_rows(self):
            self._sync_install_deps()
            self._sync_free_inputs()

        def _hist_rebuild(self):
            # None et non () : un plan restauré VIDE ne différerait pas de ()
            # et ses anciennes cartes resteraient à l'écran.
            self._shown_ids = None
            self._recompute()

        # -- panneau droit : une rangée de widgets par VM ---------------- #
        def _mount_rows(self) -> None:
            """(Re)construit le panneau droit.

            Le verrou couvre TOUT le montage : poser « value= » sur un Select
            fait émettre un Changed à Textual, qu'on_select_changed prendrait
            pour une saisie : les trois champs de CHAQUE VM recevraient une
            surcharge dès l'affichage, le profil x1..x4 ne changerait plus
            rien, et toutes les lignes porteraient la marque ✎. Il est relâché
            après le rafraîchissement, une fois ces messages consommés."""
            self._syncing = True
            self._gen += 1
            plan = self.query_one("#plan", VerticalScroll)
            plan.remove_children()
            widgets = []
            keys = []
            for i, r in enumerate(self.rows):
                vm = r["vm"]
                item = self._plan_entries()[i]
                key = entry_key(item)
                keys.append(key)
                row = Horizontal(
                    # « + » ajoute un exemplaire de CETTE entrée ; « - » ne
                    # s'affiche que sur une copie, pour qu'on ne puisse pas
                    # retirer l'original par mégarde.
                    Button("+", id=f"p{i}", classes="vmcopy"),
                    Button("✎", id=f"r{i}", classes="vmcopy"),
                    Button(
                        "🔒" if key in self.locked else "🔓",
                        id=f"l{i}",
                        variant="success" if key in self.locked else "default",
                        classes="vmlock",
                    ),
                    # Le triplet vCPU / RAM / disque vient du socle
                    # commun : c'est la partie que le formulaire Proxmox pose
                    # à l'identique, et la seule que les deux dupliquaient.
                    *res_row_widgets(
                        i,
                        vm,
                        {
                            "vcpus": ctx["cpu_presets"],
                            "ram": ctx["ram_presets"],
                            "disk": ctx["disk_presets"],
                        },
                        labels={"vcpus": "vCPU"},
                        null=SELECT_NULL,
                    ),
                    (
                        Button("−", id=f"m{i}", classes="vmcopy")
                        if item.get("instance")
                        else Static("", classes="vmcopy")
                    ),
                    *self.install_row_widgets(i, SELECT_NULL),
                    classes="vmrow",
                )
                widgets.append(
                    Vertical(
                        Static(self._row_head(i, r), id=f"h{i}"),
                        row,
                        # Pas d'id sur la carte : « remove_children() » est
                        # ASYNCHRONE, les anciennes sont encore là au montage
                        # et Textual refuse deux frères de même id. Les ids
                        # des champs vivent un niveau plus bas, dans un parent
                        # neuf — la collision ne les touche pas. On atteint
                        # donc la carte par son RANG.
                        classes=("vmcard locked" if key in self.locked else "vmcard"),
                    )
                )

            # Marque de génération, posée sur CHAQUE widget de rangée, avec la
            # clé de sa VM : un geste désigne sa rangée par cette clé, son
            # rang pouvant nommer une autre VM pendant une restauration.
            # « walk_children() » ne voit RIEN avant le montage : les enfants
            # passés au constructeur attendent dans « _pending_children ».
            def mark(node, key):
                node._el_gen = self._gen
                node._el_key = key
                for child in getattr(node, "_pending_children", None) or []:
                    mark(child, key)

            for card, key in zip(widgets, keys):
                mark(card, key)
            # Le montage vient APRÈS le marquage, jamais avant : « mount_all »
            # consomme « _pending_children » et le vide. Marquer ensuite était
            # une COURSE — gagnée sur une machine, perdue sur une autre. Perdue,
            # les listes des rangées n'avaient plus de génération, TOUS les
            # changements par VM étaient rejetés en silence, et seuls les
            # réglages globaux semblaient agir.
            if widgets:
                plan.mount_all(widgets)
            self._shown_ids = self._row_ids()
            # Les saisies libres ne se révèlent qu'après le montage : leur
            # style ne peut pas être touché avant qu'elles existent.
            self.call_after_refresh(self._after_mount_rows)

        def _after_mount_rows(self) -> None:
            self._sync_install_deps()
            self._sync_free_inputs()
            self._syncing = False

        def _refresh_row_widgets(self) -> None:
            """Remet les listes de chaque rangée sur ce que la VM vaut MAINTENANT.

            Sans cela, changer le profil x1..x4 mettait les totaux à jour mais
            laissait les listes sur leurs anciennes valeurs : l'écran affichait
            8192 pendant que la VM valait 4096. Les rangées ne sont remontées
            que si le JEU de VM change — pour ne pas voler le focus — donc ce
            rafraîchissement doit se faire à la main.

            Aucun risque de boucle : on_select_changed ignore une valeur déjà
            égale à celle du modèle, et le modèle vient précisément d'être
            recalculé.

            Une liste à peine montée peut avoir sa partie « valeur courante »
            sans encore son libellé : y poser une valeur lève alors NoMatches
            dans Textual. Une telle liste est sautée, et le rafraîchissement
            reprend après le suivant."""
            en_attente = False
            for i, r in enumerate(self.rows):
                vm = r["vm"]
                for field, presets in (
                    ("vcpus", ctx["cpu_presets"]),
                    ("ram", ctx["ram_presets"]),
                    ("disk", ctx["disk_presets"]),
                ):
                    try:
                        sel = self.query_one(f"#v{i}_{field}", Select)
                    except Exception:
                        continue
                    if not self._select_ready(sel):
                        en_attente = True
                        continue
                    # Une liste posée sur « libre… » ne doit PAS être remise
                    # sur une valeur : l'utilisateur vient de la choisir, et
                    # tant qu'il n'a rien tapé la VM vaut encore celle du
                    # profil — on la lui reprendrait sous les doigts.
                    if sel.value is FREE:
                        continue
                    # Une valeur libre déjà saisie n'est dans aucune liste :
                    # liste vide, la saisie à côté porte le nombre.
                    sel.value = vm[field] if vm[field] in presets else SELECT_NULL
                for wid, value in (
                    (f"#v{i}_type", vm.get("desktop") or SERVER),
                    (f"#v{i}_branch", vm.get("branch") or self._branch()),
                    (f"#v{i}_prof", self._row_profile_index(i)),
                ):
                    try:
                        sel = self.query_one(wid, Select)
                    except Exception:
                        continue
                    if not self._select_ready(sel):
                        en_attente = True
                        continue
                    try:
                        sel.value = value
                    except Exception:
                        pass
            self._sync_free_inputs()
            if en_attente:
                self.call_after_refresh(self._refresh_row_widgets)

        @staticmethod
        def _select_ready(sel) -> bool:
            """La liste accepte-t-elle une valeur ? Pas encore construite, oui
            — Textual la reprend au montage ; construite, oui ; entre les
            deux, sa partie « valeur courante » sans son libellé, non."""
            courant = sel.query("SelectCurrent")
            return not courant or bool(courant.first().query("#label"))

        def _render_plan(self):
            # Le JEU de VM a-t-il changé ? Si oui on remonte les widgets, sinon
            # on se contente des titres : remonter à chaque frappe volerait le
            # focus au champ en cours de saisie.
            if self._row_ids() != self._shown_ids:
                self._mount_rows()
            else:
                for i, r in enumerate(self.rows):
                    try:
                        self.query_one(f"#h{i}", Static).update(self._row_head(i, r))
                    except Exception:
                        pass
                self._refresh_row_widgets()
            if not self.rows:
                # Rien de coché : un total à zéro n'apprend rien, on dit
                # plutôt comment remplir la liste.
                self.query_one("#totals", Static).update(
                    f"  {t('Tick what to deploy')} — {t('F7 main versions · F6 all')}"
                )
                return
            n, cpus, ram, disk = plan_totals(self.rows)
            # Une liste et non un seul avertissement : la RAM, les cœurs et le
            # disque sont trois limites distinctes, et n'en montrer qu'une
            # cachait les autres — on corrigeait la première pour découvrir la
            # suivante au déploiement.
            alertes = []
            if free_ram and ram > free_ram:
                alertes.append(t("> host free RAM"))
            if free_disk and disk > free_disk:
                alertes.append(t("> host free disk"))
            if cpus > host_cpu:
                alertes.append(f"{t('> host cores')} ({host_cpu})")
            warn = f"   ⚠ {' · '.join(alertes)}" if alertes else ""
            dupes = len({vm["name"] for vm in self.vms}) != len(self.vms)
            dup_txt = (
                f"\n  ⚠ {t('Duplicate names detected; keeping as entered.')}"
                if dupes
                else ""
            )
            # Une VM DÉJÀ DÉFINIE n'est pas recréée : elle ne consomme rien
            # de neuf, donc plan_totals l'écarte. Mais un total à zéro sans
            # explication se lit comme un bogue — on a cru que les réglages
            # par VM n'avaient aucun effet, alors qu'ils portaient sur une
            # machine qui ne sera pas créée.
            skipped = sum(1 for r in self.rows if r["state"] == "exists")
            skip_txt = (
                f"   ({skipped} {t('already defined, not counted')})" if skipped else ""
            )
            self.query_one("#totals", Static).update(
                f"  {n} {t('VMs')} · {cpus} vCPU · {ram} Mo · "
                f"{disk_note(disk, free_disk, total_disk)}"
                f"{skip_txt}{warn}{dup_txt}"
            )

        # -- réactions aux champs -------------------------------------- #
        def on_radio_set_changed(self, event) -> None:
            if event.radio_set.id == "f_arch":
                self.arch = arches[event.radio_set.pressed_index]
                self._reload_catalog()
            elif event.radio_set.id == "f_type":
                self._clear_overrides(("desktop",))
                # Le type est l'autre moitié de la décision : un bureau seul
                # garde le magasin d'applications et les outils utiles.
                self._sync_install_deps()
                # Recalcul : le disque annonce inclut le bureau, et la
                # colonne Statut affiche le type de VM.
                self._recompute()
            elif event.radio_set.id == "f_profile":
                index = event.radio_set.pressed_index
                self.profile = "custom" if index == 4 else str(index + 1)
                # Un multiplicateur x1..x4 ne touche QUE les vCPU et la RAM —
                # apply_profile y laisse le disque du catalogue. Y effacer une
                # taille de disque réglée à la main la faisait disparaître sans
                # rien mettre à la place : on revenait à 20G sans l'avoir
                # demandé. Le disque n'est rendu au commun que par le profil
                # « personnalisé », qui en porte un.
                fields = ("vcpus", "ram")
                if self.profile == "custom":
                    fields += ("disk",)
                self._clear_overrides(fields)
                custom = self.profile == "custom"
                for field, (sel, _inp) in RES_FIELDS.items():
                    self.query_one(sel, Select).disabled = not custom
                    self._show_free(field, custom and self._free.get(field))
                self._recompute()

        # -- rangées du panneau droit ------------------------------- #
        def on_selection_list_selected_changed(self, event) -> None:
            self._recompute()

        def on_select_changed(self, event) -> None:
            if self._syncing:
                return
            wid = event.select.id or ""
            if wid == "f_posture":
                # Réécrit avant tout le reste : ce que la posture applique
                # est la seule information de cet écran qui change de sens
                # d'un choix à l'autre.
                self._sync_posture()
            row = re.match(r"v(\d+)_(vcpus|ram|disk|type|branch|prof)$", wid)
            if row and not self._is_current(event.select):
                # Widget d'une génération périmée : son rang ne désigne plus
                # la même VM. L'appliquer écraserait le réglage d'une voisine.
                return
            if row:
                index, field = int(row.group(1)), row.group(2)
                if index >= len(self.rows):
                    return
                # Poser « value= » au montage fait émettre un Changed que
                # Textual délivre APRÈS coup : un verrou temporel ne l'attrape
                # pas. Pris pour une saisie, il surchargerait les trois champs
                # de chaque VM dès l'affichage et rendrait le profil x1..x4
                # inopérant. On compare donc à ce que le modèle dit déjà : une
                # valeur identique n'est pas une saisie, c'est l'écho.
                #
                # Cas limite assumé : choisir explicitement la valeur que le
                # profil donne déjà n'enregistre pas de surcharge. La VM
                # suivra donc le profil s'il change — ce qui est aussi le plus
                # attendu quand on n'a rien changé de visible.
                if self.extras_on_row_select(event, index, field):
                    return
                # Ne restent ici que les RESSOURCES : elles n'ont pas de
                # défaut à comparer, mais une saisie libre à révéler.
                if event.value is FREE:
                    self._row_free(index, field, True)
                    self._set_override(index, field, self._read_row_free(index, field))
                elif event.value is not SELECT_NULL:
                    if self._row_echo(index, field, event.value):
                        return
                    self._row_free(index, field, False)
                    self._set_override(index, field, event.value)
                self._recompute()
                return
            # Les choix GLOBAUX de branche et de profil ne portent aucune
            # valeur de ressource : ils tombaient donc dans le « return »
            # ci-dessous sans rien recalculer, et les rangées restaient sur
            # l'ancienne version. Elles n'en gardent pas de copie — « » y
            # veut dire « celle du formulaire » — il suffit de redessiner.
            if self.extras_on_select(event):
                return
            if event.select.id in ("f_branch", "f_profile_install"):
                self._clear_overrides(
                    ("branch",) if event.select.id == "f_branch" else ("install_cmd",)
                )
                self._recompute()
                return
            field = SELECT_TO_FIELD.get(event.select.id)
            if not field:
                return
            if event.value is FREE:
                # La valeur retenue est celle de la saisie, pas ce choix-ci.
                self._free[field] = True
                self._show_free(field, True)
                self.query_one(RES_FIELDS[field][1], Input).focus()
                self._apply_free(field)
            elif event.value is not SELECT_NULL:
                self._free[field] = False
                self._show_free(field, False)
                self.custom[field] = event.value
                self._clear_overrides((field,))
            self._recompute()

        def on_input_changed(self, event) -> None:
            if self._syncing:
                return
            wid = event.input.id or ""
            row = re.match(r"c(\d+)_(vcpus|ram|disk)$", wid)
            if row and not self._is_current(event.input):
                return
            # Un champ de la génération courante peut avoir QUITTÉ le DOM : à
            # la fermeture, l'écran retire ses widgets pendant que les Changed
            # de leur montage attendent encore. Cherché par son id, il n'est
            # plus trouvé ; sa valeur ne compte plus.
            if row and not event.input.is_attached:
                return
            if row:
                index, field = int(row.group(1)), row.group(2)
                valeur = self._read_row_free(index, field)
                # Même règle que pour les listes : poser « value= » au montage
                # émet un Changed. L'écrire comme surcharge marquait ✎ une
                # rangée que personne n'avait touchée — visible dès qu'une
                # entrée du catalogue porte une taille absente des
                # préréglages, comme les 32 G de Proxmox VE.
                if self._row_echo(index, field, valeur):
                    return
                self._set_override(index, field, valeur)
                self._recompute()
                return
            field = INPUT_TO_FIELD.get(event.input.id)
            if field:
                self._apply_free(field)
                self._recompute()

        def on_button_pressed(self, event) -> None:
            # La VM visée est celle que porte le bouton, pas son rang : voir
            # `_hist_row`.
            key = getattr(event.button, "_el_key", None)
            match = re.match(r"([pm])\d+$", event.button.id or "")
            if match:
                delta = 1 if match.group(1) == "p" else -1
                self._hist_row(key, lambda i: self._add_copy(i, delta))
                return
            if re.match(r"r\d+$", event.button.id or ""):
                self._hist_row(key, self._rename)
                return
            if re.match(r"l\d+$", event.button.id or ""):
                self._hist_row(key, lambda i: self._set_lock(i, key not in self.locked))

        def on_checkbox_changed(self, event) -> None:
            if self.credentials_on_checkbox(event):
                return
            if event.checkbox.id == "f_install":
                self._sync_install_deps()
                self._recompute()  # le disque annoncé inclut le +5 G ERPLibre
            elif event.checkbox.id == "f_par_all":
                self.query_one("#f_par", Select).disabled = event.value
            elif event.checkbox.id == "f_tool_aidev":
                self._sync_ai()
                self._recompute()
            elif event.checkbox.id == "f_offline":
                self._sync_offline()
            elif str(event.checkbox.id or "").startswith("f_tool_"):
                # Un IDE de plus, c'est un disque plus grand : le plan doit le
                # montrer AVANT de déployer, pas après une heure d'installation.
                self._recompute()

        # -- actions ---------------------------------------------------- #
        def action_clear_vm(self) -> None:
            """Rend au profil commun la VM dont un widget a le focus. Sans
            cette sortie, un réglage posé par erreur ne se défait qu'en
            rouvrant le formulaire.

            La VM est désignée par la clé que porte le widget, lue à la
            frappe, et retrouvée dans le plan au moment de jouer : un F4 reçu
            pendant une restauration vise la VM qu'on voyait, pas celle qui
            prend son rang dans le plan restauré."""
            if self._focused_row() is None:
                return
            key = getattr(self.focused, "_el_key", None)

            def remettre():
                if key not in self._row_ids() or key not in self.overrides:
                    return
                self.overrides.pop(key, None)
                # Les widgets de la rangée portent encore l'ancienne valeur :
                # on les remonte pour qu'ils disent la vérité.
                self._recompute()
                self._mount_rows()

            self._hist_gesture(f"F4 {t('Reset VM')}", remettre)

        def _form_values(self):
            # La case n'existe que si le cache tourne : la chercher toujours
            # ferait lever le formulaire là où il n'y a pas de cache,
            # c'est-à-dire sur la plupart des hôtes.
            offline = bool(
                self.query("#f_offline")  # type: ignore[union-attr]
                and self.query_one("#f_offline", Checkbox).value
            )
            # Hors ligne, le suivi est exigé : seul son chemin confie la levée
            # à une unité systemd. L'écran force déjà la case ; la valeur
            # l'est aussi ici, pour qu'aucun état du widget ne mène à une
            # coupure sans levée bornée.
            monitor = offline or self.query_one("#f_monitor", Checkbox).value
            install = None
            if self.query_one("#f_install", Checkbox).value and profiles:
                index = self.query_one("#f_profile_install", Select).value
                label, cmd = profiles[index if isinstance(index, int) else 0]
                install = {
                    "branch": self.query_one("#f_branch", Select).value,
                    "prod": self.query_one("#f_prod", Checkbox).value,
                    "label": label,
                    "cmd": cmd,
                    "monitor": monitor,
                }
            key = self.query_one("#f_key", Input).value.strip()
            return {
                # Il vient du CONTEXTE et d'aucun widget : l'écran l'affiche
                # et ne le choisit pas. La spec le porte quand même, pour que
                # le point de passage du déploiement puisse refuser ce qu'il
                # ne sait pas piloter.
                "backend": ctx.get("backend", ""),
                # Elle, l'écran la CHOISIT : ce chemin sait la poser.
                "posture": self.query_one("#f_posture", Select).value,
                "real_data": self.query_one("#f_real_data", Checkbox).value,
                # Le suivi est demandé au NIVEAU DU DÉPLOIEMENT, pas de
                # l'installation : décocher ERPLibre emportait la case avec
                # elle, et le tableau de bord ne s'ouvrait plus du tout.
                "monitor": monitor,
                "gpu3d": self.query_one("#f_gpu3d", Checkbox).value,
                # Illisible, il vaut 0 ici ; F5 le refuse en le disant.
                "max_ram": parse_ram(self.query_one("#f_max_ram", Input).value),
                "hotplug_ram": parse_ram(self.query_one("#f_hotplug_ram", Input).value),
                # La case n'existe que si le cache tourne : la chercher
                # toujours ferait lever le formulaire là où il n'y a pas de
                # cache, c'est-à-dire sur la plupart des hôtes.
                "cache_bypass": bool(
                    self.query("#f_cache_bypass")  # type: ignore[union-attr]
                    and self.query_one("#f_cache_bypass", Checkbox).value
                ),
                "offline": offline,
                "ai_agent": self.query_one("#f_ai_agent", Select).value,
                "git_name": self.query_one("#f_git_name", Input).value.strip(),
                "git_email": self.query_one("#f_git_email", Input).value.strip(),
                "res_label": (
                    t("custom") if self.profile == "custom" else f"x{self.profile}"
                ),
                "ssh_key": os.path.expanduser(key) if key else "",
                **self.extras_values(),
                "install": install,
                "add_ssh_config": self.query_one("#f_sshcfg", Checkbox).value,
                "stable_ip": stable_ip_choice(
                    self.query_one("#f_stable_ip", Select).value
                ),
                # Une exécution par installation : le nombre de VM retenues
                # fait foi. Le déploiement le borne ensuite à ce même nombre,
                # donc une valeur haute ne crée jamais de travailleur inutile.
                "parallelism": (
                    max(1, len(self.vms))
                    if self.query_one("#f_par_all", Checkbox).value
                    else self.query_one("#f_par", Select).value
                ),
            }

        def action_preview(self) -> None:
            if self._hist_wait(self.action_preview):
                return
            spec = build_spec(self.vms, domains, self._form_values())
            build = ctx.get("build_command")
            if not build:
                return
            # L'aperçu passe par le constructeur du déploiement, qui calcule
            # l'empreinte du mot de passe : le clair doit être en mémoire.
            self.hand_over_vm_secret()
            try:
                lines = [build(vm, spec, True) for vm in spec["vms"]]
            except RuntimeError as exc:
                # Empreinte incalculable : l'écran le dit et reste ouvert.
                self.notify(str(exc), severity="error", markup=False)
                return
            self.push_screen(preview_screen()(lines or [t("Nothing selected.")]))

        def action_dump_state(self) -> None:
            """Écrit l'état COMPLET dans un fichier, widgets ET modèle.

            Une capture d'écran ne dit pas si l'écart vient de ce qu'on voit
            ou de ce qui sera déployé. Ce vidage met les deux côte à côte, VM
            par VM : si la liste affiche 16384 et que le modèle dit 1024, le
            défaut est dans la prise en compte ; s'ils s'accordent et que la
            VM déployée diffère, il est en aval."""
            path = os.path.expanduser("~/.erplibre/deploy-form-dump.txt")
            os.makedirs(os.path.dirname(path), exist_ok=True)
            out = [
                "=== formulaire de deploiement ===",
                f"profil={self.profile}  custom={self.custom}",
                f"verrous={sorted(self.locked)}",
                f"surcharges={self.overrides}",
                f"generation={self._gen}  jeu_monte={self._shown_ids}",
                f"branche_globale={self._branch()}",
                f"profil_odoo_global={self._profile_cmd()}",
                "",
                "  # widget -> modele, VM par VM",
            ]
            for i, r in enumerate(self.rows):
                vm = r["vm"]
                shown = {}
                for f in ("vcpus", "ram", "disk", "type", "branch", "prof"):
                    try:
                        shown[f] = self.query_one(f"#v{i}_{f}", Select).value
                    except Exception:
                        shown[f] = "-"
                    try:
                        free = self.query_one(f"#c{i}_{f}", Input)
                        if free.display:
                            shown[f] = f"libre:{free.value!r}"
                    except Exception:
                        pass
                out.append(f"  [{i}] {vm['name']}  etat={r['state']}")
                out.append(f"      widgets = {shown}")
                out.append(
                    f"      modele  = vcpus={vm['vcpus']} ram={vm['ram']} "
                    f"disk={vm['disk']} desktop={vm.get('desktop')!r} "
                    f"branch={vm.get('branch')!r} cmd={vm.get('install_cmd')!r}"
                )
            spec = build_spec(self.vms, domains, self._form_values())
            out.append("")
            out.append("  # spec qui partirait au deploiement")
            for vm in spec["vms"]:
                out.append(
                    f"    {vm['name']}: ram={vm['ram']} vcpus={vm['vcpus']} "
                    f"disk={vm['disk']}"
                )
            out.append(f"    ignorees (existent deja) = {spec['existing']}")
            # Le compte sans son mot de passe : la spec ne dit que s'il est
            # le défaut public.
            out.append(
                f"    compte={spec['user']} "
                f"mdp_defaut={spec['login_default']} "
                f"garder_dans_vm={spec['keep_login_in_vm']}"
            )
            with open(path, "w", encoding="utf-8") as fh:
                fh.write("\n".join(out) + "\n")
            self.notify(f"{t('State written to')} {path}")

        def action_deploy(self) -> None:
            # Pendant une restauration, self.vms est encore le plan d'avant.
            if self._hist_wait(self.action_deploy):
                return
            if not self.vms:
                self.notify(t("Nothing selected."), severity="warning")
                return
            if not self.credentials_check():
                return
            spec = build_spec(self.vms, domains, self._form_values())
            if not spec["vms"]:
                self.notify(
                    t("Nothing to create - every VM already exists."),
                    severity="warning",
                )
                return
            _plafond, erreur = balloon_max(
                self.query_one("#f_max_ram", Input).value,
                spec["vms"],
                self._extras["desktop_min_ram"],
                spec.get("desktop", ""),
            )
            if erreur:
                self.notify(erreur, severity="error", markup=False)
                return
            _a_chaud, erreur = hotplug_max(
                self.query_one("#f_hotplug_ram", Input).value,
                spec["vms"],
                self._extras["desktop_min_ram"],
                spec.get("desktop", ""),
                parse_ram(self.query_one("#f_max_ram", Input).value),
            )
            if erreur:
                self.notify(erreur, severity="error", markup=False)
                return
            # Hors ligne : ce que le cache ne détient pas, aucune VM ne
            # pourra le lire. Dit MAINTENANT, et non après une heure
            # d'installation qui échoue sur « Impossible de trouver le
            # paquet ». F5 à nouveau vaut passage outre — le journal peut
            # avoir tourné, ou le cache avoir été rempli autrement.
            if spec.get("offline") and not getattr(self, "_offline_ack", False):
                motifs = motifs_hors_ligne(spec["vms"])
                if motifs:
                    self._offline_ack = True
                    self.notify(
                        " — ".join(motifs + [t("press F5 again to confirm")]),
                        severity="error",
                        timeout=20,
                    )
                    return
            orphans = [r for r in self.rows if r["state"] == "orphan"]
            if orphans and not getattr(self, "_orphan_ack", False):
                # Le premier F5 annonce que le terminal proposera d'effacer
                # ces disques avant toute création ; le second confirme.
                # Renommer la VM dans le formulaire est l'autre issue.
                self._orphan_ack = True
                self.notify(
                    t("orphan disk - deletion offered at launch")
                    + f" ({len(orphans)}) — "
                    + t("press F5 again to confirm"),
                    severity="error",
                    timeout=15,
                )
                return
            # LE COUPLE (libellé choisi, installation choisie). Ici, et pas
            # au déploiement : l'écran SAIT qu'un libellé a été choisi —
            # c'est lui qui l'a montré — alors qu'un spec ne porte qu'une
            # posture, que les invites en ligne posent sans libellé. Un
            # avertissement et non un refus : servir autre chose sur la même
            # posture reste légitime, et c'est la raison même pour laquelle
            # le registre sépare les deux.
            commande = (spec.get("install") or {}).get("cmd", "")
            verdict = vm_profiles.check_install(
                vm_profiles.label_of(spec.get("posture", "")), commande
            )
            if verdict != vm_profiles.INSTALL_OK and not getattr(
                self, "_serves_ack", False
            ):
                self._serves_ack = True
                self.notify(
                    vm_profiles.install_sentence(verdict)
                    + " — "
                    + t("press F5 again to confirm"),
                    severity="warning",
                    timeout=12,
                )
                return
            self.hand_over_vm_secret()
            result["spec"] = spec
            self.exit()

        def action_cancel(self) -> None:
            self.drop_vm_secret()
            self.exit()

    app = DeployForm()
    # Exposé pour les tests headless (run_app=False), qui pilotent l'app
    # eux-mêmes et ont besoin de lire la spec produite.
    app._result = result
    if not run_app:
        return app
    app.run()
    return result["spec"]


# --------------------------------------------------------------------------- #
# Vue de progression : un bloc repliable par VM
# --------------------------------------------------------------------------- #
