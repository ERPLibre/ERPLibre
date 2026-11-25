#!/usr/bin/env python3
# © 2026 TechnoLibre (http://www.technolibre.ca)
# License AGPL-3.0 or later (http://www.gnu.org/licenses/agpl)
"""Questions texte de la configuration Dolibarr d'une VM.

Partagées par les invites QEMU et Proxmox : chaque question montre la valeur
courante, Entrée la garde, « - » vide un champ texte. Une réponse refusée
par setup_config.validate redonne son message et repose la même question.
`ask` est le lecteur de réponses (input, résolu à l'appel, par défaut), remplaçable en test.
"""

from script.dolibarr import setup_config as sc
from script.todo.todo_couleur import bleu_poudre

try:
    from script.todo.todo_i18n import t
except Exception:  # pragma: no cover - i18n absent hors du TUI

    def t(key):
        return key


# (clé, libellé) des coordonnées de la société, dans l'ordre posé.
_COMPANY_LABELS = (
    ("name", "Company name"),
    ("address", "Address"),
    ("zip", "Zip code"),
    ("town", "Town"),
    ("email", "Email"),
    ("phone", "Phone"),
    ("web", "Website"),
)


def _yes(answer, default):
    """Oui/non FR et EN ; une réponse vide rend `default`."""
    a = answer.strip().lower()
    if not a:
        return default
    return a in ("y", "yes", "o", "oui")


def _ask_value(cfg, ask, label, current, setter, shown=None):
    """Pose `label` jusqu'à une valeur que validate accepte.

    `setter(cfg, value)` écrit la valeur dans cfg ; Entrée garde `current`,
    « - » écrit la chaîne vide. Une erreur n'est reprochée que si elle est
    NOUVELLE : une valeur déjà fautive ailleurs ne bloque pas cette question.
    """
    before = set(sc.validate(cfg))
    shown = current if shown is None else shown
    while True:
        answer = ask(f"{label} [{shown}]: ").strip()
        if not answer:
            return
        setter(cfg, "" if answer == "-" else answer)
        errors = [e for e in sc.validate(sc.normalize(cfg)) if e not in before]
        if not errors:
            return
        for e in errors:
            print(f"  ✗ {e}")
        setter(cfg, current)


def _menu(question, options, current, ask):
    """Menu numéroté de `options` ; Entrée garde `current`, « 0 » rend None.

    Rend (True, valeur) ou (False, None) pour Retour.
    """
    while True:
        print(question)
        for i, name in enumerate(options, start=1):
            mark = "*" if name == current else " "
            print(f"  {mark}{i}: {name}")
        print(bleu_poudre(f"   0: {t('Back')}"))
        answer = ask(f"{t('Select: ')}[{current}] ").strip()
        if not answer:
            return True, current
        if answer == "0":
            return False, None
        if answer.isdigit() and 1 <= int(answer) <= len(options):
            return True, options[int(answer) - 1]
        print(f"{t('Error, cannot understand value')} '{answer}'")


def ask_config(initial, ask=None):
    """Pose la configuration Dolibarr ; rend le dict normalisé, ou None.

    None veut dire Retour (« 0 » aux menus du préréglage et de la
    démonstration, posée en premier). Avec la démonstration officielle
    choisie, la société, le pays et les modules viennent de la démo : ces
    questions sautent, avec une ligne qui le dit.
    """
    ask = ask or input
    cfg = sc.normalize(initial)
    ok, demo = _menu(
        t("Demonstration data:"), list(sc.DEMO_CHOICES), cfg["demo"], ask
    )
    if not ok:
        return None
    cfg["demo"] = demo
    official = demo == "official"
    if official:
        print(
            f"  {t('Official demo: company, country and modules come from it.')}"
        )
    else:
        for key, label in _COMPANY_LABELS:

            def set_company(c, v, key=key):
                c["company"][key] = v

            _ask_value(cfg, ask, t(label), cfg["company"][key], set_company)
        _ask_value(
            cfg,
            ask,
            t("Country (2 letters)"),
            cfg["country"],
            lambda c, v: c.__setitem__("country", v.upper()),
        )
        _ask_value(
            cfg,
            ask,
            t("State or region"),
            cfg["state"],
            lambda c, v: c.__setitem__("state", v.upper()),
        )
    # Devise et langue : le défaut montré est celui que le pays en déduit.
    deduced = sc.effective(cfg)
    _ask_value(
        cfg,
        ask,
        t("Currency"),
        cfg["currency"],
        lambda c, v: c.__setitem__("currency", v.upper()),
        shown=cfg["currency"] or deduced["currency"],
    )
    deduced = sc.effective(cfg)
    _ask_value(
        cfg,
        ask,
        t("Language"),
        cfg["lang"],
        lambda c, v: c.__setitem__("lang", v),
        shown=cfg["lang"] or deduced["lang"],
    )
    vat = cfg["vat_subject"]
    cfg["vat_subject"] = _yes(
        ask(f"{t('Subject to VAT?')} ({'Y/n' if vat else 'y/N'}): "), vat
    )
    if not official:
        ok, preset = _menu(
            t("Modules preset:"),
            list(sc.PRESETS),
            cfg["modules"]["preset"],
            ask,
        )
        if not ok:
            return None
        cfg["modules"]["preset"] = preset
        current = ", ".join(cfg["modules"]["extra"])

        def set_extra(c, v):
            c["modules"]["extra"] = [n for n in v.split(",") if n.strip()]

        _ask_value(
            cfg, ask, t("Extra modules (comma list)"), current, set_extra
        )
        cfg = sc.normalize(cfg)
    api = cfg["api"]
    cfg["api"] = _yes(
        ask(f"{t('Enable the REST API?')} ({'Y/n' if api else 'y/N'}): "), api
    )
    return sc.normalize(cfg)


def ask_overrides(vm_names, common, ask=None):
    """{nom de VM: configuration propre} pour les VM qui s'écartent.

    Boucle sur « Configuration différente pour une VM ? » ; la VM se choisit
    par son numéro, puis ask_config part de la configuration commune. Une
    seule VM n'a rien à distinguer : aucune question.
    """
    ask = ask or input
    overrides = {}
    if len(vm_names) < 2:
        return overrides
    while _yes(ask(t("Different configuration for one VM? (y/N): ")), False):
        for i, name in enumerate(vm_names, start=1):
            print(f"  {i}: {name}")
        answer = ask(t("VM number: ")).strip()
        while not (answer.isdigit() and 1 <= int(answer) <= len(vm_names)):
            print(f"{t('Error, cannot understand value')} '{answer}'")
            answer = ask(t("VM number: ")).strip()
        name = vm_names[int(answer) - 1]
        cfg = ask_config(overrides.get(name, common), ask=ask)
        if cfg is not None:
            overrides[name] = cfg
    return overrides
