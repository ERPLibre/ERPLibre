#!/usr/bin/env python3
# © 2021-2026 TechnoLibre (http://www.technolibre.ca)
# License AGPL-3.0 or later (http://www.gnu.org/licenses/agpl)

"""Rendre un en-tête au site migré en 17+, et en retirer la démo d'Odoo.

Odoo 17 supprime plusieurs modèles d'en-tête (centered_logo, contact,
image, magazine, slogan, hamburger_full, et les alignements de slogan et
de hamburger). Le site qui en utilisait un n'a plus d'en-tête de bureau
dès qu'une copie de site INACTIVE de `template_header_default` masque la
vue générique active : plus de menu, plus de panier. L'outil fait
correspondre l'en-tête de la source à un en-tête de la version, et
garantit qu'un seul `template_header_*` est actif par site, évalué comme
Odoo le rend : la copie du site si elle existe, sinon la vue générique.

Il retire aussi ce qu'Odoo injecte de démonstration :
- `website.header_text_element` (17+), dont le contenu de série est un
  téléphone factice ; gardé s'il était actif dans une source 17+ ou s'il a
  été retouché (arch_updated) ;
- `website.header_call_to_action` (15+), le bouton « Contact Us » ; éteint
  quand la source n'en avait pas, gardé s'il a été retouché ;
- le bloc d'entreprise factice de `website.contactus` et de
  `website.contactus_thanks` (« My Company », adresse et courriel
  inventés), remplacé par la carte de contact de la société du site — le
  contenu qu'affichait `website.company_description`, retiré en 15.

Chaque bascule d'en-tête ou d'option passe par l'écriture de site d'Odoo
(copy-on-write) : la vue générique reste intacte, une mise à jour de
module ne l'efface pas. La carte de société, elle, s'écrit en place dans
la vue que le site rend, sans créer de copie : une copie figerait la page
entière à la version du palier. Écrite dans la vue générique, elle laisse
`arch_updated` tel quel ; la mise à jour du module au palier suivant
remet le bloc de série, que l'outil, rejoué à chaque palier 17+ et à la
cible, remplace de nouveau.
La simulation exécute les mêmes écritures puis annule la transaction : ce
qu'elle annonce est ce que --apply ferait. Rejouer l'outil est sans effet.

Après coup, les contenus de démonstration encore visibles (en-têtes,
pieds, pages du site) sont listés comme avertissement.

Codes de sortie : 0 rien à faire ou fait, 1 il y a à faire (simulation),
2 échec.
"""

import argparse
import inspect
import json
import os
import subprocess
import sys

sys.path.append(
    os.path.normpath(os.path.join(os.path.dirname(__file__), "..", "..", ".."))
)
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import report_migration as report  # noqa: E402
from script.todo.todo_i18n import t  # noqa: E402

# La première version qui n'a plus les en-têtes retirés.
FIRST_VERSION = 17
# La première version qui porte le bouton « Contact Us » dans l'en-tête.
FIRST_CTA = 15
SENTINEL = "ERPLIBRE_HEADER_DEMO "

DEFAULT_HEADER = "website.template_header_default"

# En-tête retiré en 17 -> (en-tête de 17, alignement de 17 ou None). Le
# logo centré au-dessus du menu se rapproche le plus du défaut centré ; le
# hamburger plein écran, du hamburger ; les autres ne gardent de leur mise
# en page que le menu, et prennent le défaut.
REMOVED_HEADERS = {
    "website.template_header_centered_logo": (
        DEFAULT_HEADER,
        "website.template_header_default_align_center",
    ),
    "website.template_header_contact": (DEFAULT_HEADER, None),
    "website.template_header_image": (DEFAULT_HEADER, None),
    "website.template_header_magazine": (DEFAULT_HEADER, None),
    "website.template_header_slogan": (DEFAULT_HEADER, None),
    "website.template_header_hamburger_full": (
        "website.template_header_hamburger",
        None,
    ),
}
# Alignement retiré en 17 -> alignement de 17 (None : aucun équivalent).
REMOVED_ALIGNS = {
    "website.template_header_slogan_align_center": (
        "website.template_header_default_align_center"
    ),
    "website.template_header_slogan_align_right": (
        "website.template_header_default_align_right"
    ),
    "website.template_header_hamburger_align_center": None,
}
# Les en-têtes de bureau de 17, le défaut en dernier : la liste de
# `theme.utils._header_templates`, qui fait foi quand la version l'a.
MAIN_HEADERS_17 = [
    "website.template_header_hamburger",
    "website.template_header_vertical",
    "website.template_header_sidebar",
    "website.template_header_boxed",
    "website.template_header_stretch",
    "website.template_header_search",
    "website.template_header_sales_one",
    "website.template_header_sales_two",
    "website.template_header_sales_three",
    "website.template_header_sales_four",
    DEFAULT_HEADER,
]
# Ce qui distingue le bloc d'entreprise factice d'un contenu réel.
DEMO_CONTACT = (
    "Fake Buena Vista",
    "555-555-5556",
    "yourcompany.example.com",
)
# La carte de contact que rendait `website.company_description` (14) ; le
# widget « contact » produit lui-même son <address> balisé schema.org.
COMPANY_CARD = (
    '<div t-field="res_company.partner_id" t-options=\'{"widget":'
    ' "contact", "fields": ["name", "address", "phone", "email"]}\'/>'
)

# « Your Company » est aussi le libellé de série d'un champ du formulaire
# de contact (s_website_form) : une question posée au visiteur, pas une
# donnée de démonstration. Le chercher signalerait chaque page de contact.
FORM_LABELS = ("Your Company",)

SQL_SOURCE = (
    "SELECT key, COALESCE(website_id, 0), active FROM ir_ui_view"
    " WHERE key LIKE 'website.template_header_%'"
    " OR key IN ('website.header_call_to_action',"
    " 'website.header_text_element')"
)


# --------------------------------------------------------------------------
# Fonctions pures : testées seules, et injectées telles quelles dans le
# shell Odoo par build_script(). Elles ne lisent aucune variable globale.
# --------------------------------------------------------------------------


def source_state(rows, website_ids):
    """L'état d'en-tête de chaque site de la source, vu comme Odoo le rend.

    `rows` : (clé, website_id ou 0 pour la vue générique, actif) ; l'actif
    vient de psql (« t »/« f ») ou est déjà booléen. Pour chaque clé, la
    copie du site l'emporte sur la vue générique, même inactive : c'est ce
    qui masque. Rend {site: {"headers": [clés actives], "zones": [clés de
    zone éditable propres au site], "cta": bool|None, "text": bool|None}},
    None signifiant que la vue n'existe pas dans la source.
    """
    par_cle = {}
    for cle, site, actif in rows:
        actif = actif in (True, "t", "true", "True", 1, "1")
        par_cle.setdefault(cle, {}).setdefault(int(site), []).append(actif)
    etat = {}
    for site in website_ids:
        site = int(site)
        actives = {}
        zones = []
        for cle, valeurs in par_cle.items():
            if site in valeurs:
                actif = any(valeurs[site])
                if "_oe_structure_" in cle:
                    zones.append(cle)
            elif 0 in valeurs:
                actif = any(valeurs[0])
            else:
                continue
            actives[cle] = actif
        etat[site] = {
            "headers": sorted(
                c
                for c, a in actives.items()
                if a
                and c.startswith("website.template_header_")
                and "_oe_structure_" not in c
            ),
            "zones": sorted(zones),
            "cta": actives.get("website.header_call_to_action"),
            "text": actives.get("website.header_text_element"),
        }
    return etat


def desired_header(lst_key, removed, removed_aligns):
    """(en-tête, alignement) de la version pour les clés actives d'un site.

    `lst_key` : les `template_header_*` actifs dans la source, alignements
    compris. Un en-tête autre que le défaut l'emporte : c'est un choix, le
    défaut n'est que ce qui reste. Un en-tête retiré passe par `removed`,
    son alignement par `removed_aligns`. Rend (None, None) si la source
    n'avait aucun en-tête de ce nom (Odoo 12-13).
    """
    suffixes = ("_align_center", "_align_right")
    mains = [
        k
        for k in lst_key
        if not k.endswith(suffixes)
        and not k.startswith("website.template_header_mobile")
    ]
    if not mains:
        return None, None
    defaut = "website.template_header_default"
    autres = [k for k in mains if k != defaut]
    main = autres[0] if autres else mains[0]
    align = next(
        (k for k in lst_key if k in (main + s for s in suffixes)), None
    )
    cible, align_cible = removed.get(main, (main, None))
    if align in removed_aligns:
        align_cible = removed_aligns[align]
    elif align and main not in removed:
        align_cible = align
    if align_cible and not align_cible.startswith(cible + "_align"):
        # Un alignement ne vaut que pour l'en-tête qu'il prolonge.
        align_cible = None
    return cible, align_cible


def replace_demo_contact(arch, markers, card):
    """L'arch avec la carte de contact à la place du bloc factice, ou None.

    Le bloc factice est la liste `ul` qui porte un des `markers` ; le titre
    texte qui la précède dans la même colonne (« My Company ») part avec
    elle. `card` est inséré à sa place. None si l'arch n'en porte aucun.
    """
    from lxml import etree

    arbre = etree.fromstring(arch)
    trouve = False
    for liste in arbre.iter("ul"):
        texte = "".join(liste.itertext())
        if not any(m in texte for m in markers):
            continue
        colonne = liste.getparent()
        avant = liste.getprevious()
        if (
            avant is not None
            and avant.tag in ("h1", "h2", "h3", "h4", "h5", "h6")
            and not len(avant)
        ):
            colonne.remove(avant)
        carte = etree.fromstring(card)
        carte.tail = liste.tail
        colonne.replace(liste, carte)
        trouve = True
        break
    if not trouve:
        return None
    return etree.tostring(arbre, encoding="unicode")


def find_placeholders(texte, lst_placeholder):
    """Les contenus de démonstration de `lst_placeholder` présents.

    Un contenu inclus dans un autre trouvé (« 555-555-5556 » dans
    « +1 555-555-5556 ») n'est pas répété.
    """
    trouves = [f for f in lst_placeholder if f in (texte or "")]
    return [f for f in trouves if not any(f != g and f in g for g in trouves)]


PURE_FUNCTIONS = (
    desired_header,
    replace_demo_contact,
    find_placeholders,
)

SCRIPT = r"""
import json

DATA = json.loads(%(data)r)
DRY = DATA["dry"]
resultat = {"sites": [], "warnings": [], "placeholders": []}
"""

SCRIPT_BODY = r"""
View = env["ir.ui.view"].sudo().with_context(active_test=False)
defaut = DATA["default"]


def effectives(site, lst_key):
    # La vue que le site rend pour chaque clé : sa copie, sinon la générique.
    vues = View.with_context(website_id=site.id).search(
        [("key", "in", list(lst_key))] + site.website_domain()
    ).filter_duplicate()
    return {v.key: v for v in vues}


def basculer(site, cle, actif, actions, raison):
    vue = effectives(site, [cle]).get(cle)
    if not vue or vue.active == actif:
        return False
    vue.with_context(website_id=site.id).write({"active": actif})
    actions.append({"action": "enable" if actif else "disable",
                    "key": cle, "reason": raison})
    return True


def entetes(site, voulu, actions, alertes):
    vues = effectives(site, mains)
    actives = [k for k in mains if k in vues and vues[k].active]
    main, align = voulu
    if main and main not in existantes:
        alertes.append({"site": site.id, "warning": "header_missing",
                        "key": main})
        main, align = None, None
    if not actives:
        cible = main or defaut
        basculer(site, cible, True, actions, "no_active_header")
        if align and cible == main:
            basculer(site, align, True, actions, "header_alignment")
        return
    if len(actives) > 1:
        garde = main if main in actives else actives[0]
        for cle in actives:
            if cle != garde:
                basculer(site, cle, False, actions, "several_headers")
        actives = [garde]
    if main and actives[0] == defaut and main != defaut:
        basculer(site, main, True, actions, "source_header")
        basculer(site, defaut, False, actions, "source_header")
        actives = [main]
    if align and actives[0] == main:
        alignes = [k for k in existantes
                   if k.startswith(main + "_align")]
        vues = effectives(site, alignes)
        if not any(v.active for v in vues.values()):
            basculer(site, align, True, actions, "header_alignment")


def demo_vue(site, cle, garder, actions, alertes, raison):
    vue = effectives(site, [cle]).get(cle)
    if not vue or not vue.active or garder:
        return
    if vue.arch_updated:
        alertes.append({"site": site.id, "warning": "customized_kept",
                        "key": cle, "view": vue.id})
        return
    basculer(site, cle, False, actions, raison)


def carte_societe(site, cle, actions):
    # Remplace le bloc factice de <cle> dans la vue que le site rend,
    # générique ou copie, sans copy-on-write.
    vue = effectives(site, [cle]).get(cle)
    if not vue:
        return
    env.cr.execute("SELECT arch_db FROM ir_ui_view WHERE id = %%s",
                   (vue.id,))
    arch = env.cr.fetchone()[0]
    arch = arch if isinstance(arch, dict) else json.loads(arch)
    neuf = {}
    for langue, texte in arch.items():
        neuf[langue] = replace_demo_contact(
            texte, DATA["markers"], DATA["card"]) or texte
    if neuf == arch:
        return
    # Les écritures en attente d'abord : vidées après la requête, elles
    # recouvriraient l'arch réécrite.
    env.flush_all()
    env.cr.execute(
        "UPDATE ir_ui_view SET arch_db = %%s::jsonb WHERE id = %%s",
        (json.dumps(neuf), vue.id))
    env.invalidate_all()
    vue.with_context(website_id=site.id)._check_xml()
    actions.append({"action": "company_card", "key": cle, "view": vue.id,
                    "reason": "demo_contact"})


def reste_demo(site):
    lst = []
    vues = View.with_context(website_id=site.id).search(
        ["|", "|", "|", ("key", "=like", "website.header_%%"),
         ("key", "=like", "website.template_header_%%"),
         ("key", "=like", "website.template_footer_%%"),
         ("key", "in", ["website.footer_custom", "website.contactus",
                        "website.contactus_thanks"])]
        + site.website_domain()
    ).filter_duplicate().filtered("active")
    Page = env["website.page"].sudo().with_context(active_test=False)
    pages = {}
    for page in Page.search(site.website_domain()):
        if page.url not in pages or page.website_id.id == site.id:
            pages[page.url] = page
    vues |= View.browse([p.view_id.id for p in pages.values()
                         if p.view_id.active])
    urls = {p.view_id.id: url for url, p in pages.items()}
    for vue in vues:
        env.cr.execute("SELECT arch_db::text FROM ir_ui_view WHERE id = %%s",
                       (vue.id,))
        trouves = find_placeholders(env.cr.fetchone()[0],
                                    DATA["placeholders"])
        if trouves:
            lst.append({"site": site.id, "view": vue.id, "key": vue.key,
                        "url": urls.get(vue.id), "found": trouves})
    return lst


try:
    # Dans le try : une lecture qui échoue rend une erreur au rapport,
    # pas une trace sur la sortie.
    mains = list(getattr(env["theme.utils"], "_header_templates", None)
                 or DATA["mains"])
    existantes = set(View.search(
        [("key", "=like", "website.template_header_%%")]).mapped("key"))
    for site in env["website"].search([]):
        source = (DATA["source"] or {}).get(str(site.id))
        actions = []
        voulu = tuple(DATA["wanted"].get(str(site.id)) or (None, None))
        entetes(site, voulu, actions, resultat["warnings"])
        version_source = DATA["source_version"]
        # Le texte d'en-tête n'existe qu'à partir de la 17 : avant, son
        # contenu est forcément celui de série.
        garder_texte = bool(source and source.get("text")
                            and version_source >= 17)
        demo_vue(site, "website.header_text_element", garder_texte,
                 actions, resultat["warnings"], "demo_text")
        # Le bouton : seulement quand la source dit qu'elle n'en avait pas.
        if source is not None:
            garder_bouton = bool(version_source >= DATA["first_cta"]
                                 and source.get("cta"))
            demo_vue(site, "website.header_call_to_action", garder_bouton,
                     actions, resultat["warnings"], "demo_button")
        for cle in ("website.contactus", "website.contactus_thanks"):
            carte_societe(site, cle, actions)
        for zone in (source or {}).get("zones") or []:
            resultat["warnings"].append({"site": site.id,
                                         "warning": "zone_not_carried",
                                         "key": zone})
        resultat["sites"].append({"site": site.id, "name": site.name,
                                  "actions": actions})
    env.flush_all()
    for site in env["website"].search([]):
        resultat["placeholders"] += reste_demo(site)
    if DRY:
        env.cr.rollback()
    else:
        env.cr.commit()
except Exception as exc:
    env.cr.rollback()
    resultat["error"] = "%%s: %%s" %% (type(exc).__name__, exc)
print(%(sentinel)r + json.dumps(resultat))
"""


def build_script(data):
    """Le script du shell Odoo : données, fonctions pures, puis le corps.

    Les fonctions pures sont recopiées depuis ce module : le shell et les
    tests exécutent le même code. Elles ne passent pas par le formatage
    « %% », qui ne touche que l'en-tête et le corps.
    """
    donnees = json.dumps(data)
    tete = SCRIPT % {"data": donnees}
    fonctions = "\n\n".join(inspect.getsource(f) for f in PURE_FUNCTIONS)
    corps = SCRIPT_BODY % {"sentinel": SENTINEL}
    return tete + "\n" + fonctions + "\n" + corps


def read_source(source):
    """(version majeure, état par site) de la base source, lus par psql.

    (None, None) si la version est illisible : sans source, l'outil ne
    touche pas au bouton, qu'il ne peut savoir absent.
    """
    version = report.database_version(source)
    if not version:
        return None, None
    sites = [
        r[0] for r in report.smoke.run_psql(source, "SELECT id FROM website")
    ]
    rows = report.smoke.run_psql(source, SQL_SOURCE)
    return int(version.split(".")[0]), source_state(rows, sites)


def build_data(source_version, etat, dry):
    """Les données passées au shell : état de la source et en-tête voulu."""
    voulu = {}
    for site, valeurs in (etat or {}).items():
        voulu[str(site)] = desired_header(
            valeurs["headers"], REMOVED_HEADERS, REMOVED_ALIGNS
        )
    actif = {}
    for site, valeurs in (etat or {}).items():
        cle = desired_header(valeurs["headers"], {}, {})[0]
        # Les zones éditables ne manquent que si leur en-tête est retiré.
        valeurs = dict(valeurs)
        valeurs["zones"] = [
            z
            for z in valeurs.get("zones") or []
            if cle in REMOVED_HEADERS and z.startswith(cle + "_oe_structure_")
        ]
        actif[str(site)] = valeurs
    return {
        "dry": bool(dry),
        "source": actif if etat is not None else None,
        "source_version": source_version or 0,
        "wanted": voulu,
        "mains": MAIN_HEADERS_17,
        "default": DEFAULT_HEADER,
        "first_cta": FIRST_CTA,
        "markers": list(DEMO_CONTACT),
        "card": COMPANY_CARD,
        "placeholders": [
            p for p in report.PLACEHOLDERS if p not in FORM_LABELS
        ],
    }


def run(database, version, settings, data):
    done = subprocess.run(
        report.shell_argv(version, database, settings),
        input=build_script(data),
        capture_output=True,
        text=True,
    )
    for ligne in done.stdout.splitlines():
        if ligne.startswith(SENTINEL):
            return json.loads(ligne[len(SENTINEL) :])
    return {"error": report.shell_failure(done.stderr or done.stdout)}


def print_result(rapport):
    """Afficher les actions, les avertissements et la démo qui reste."""
    for site in rapport["sites"]:
        for action in site["actions"]:
            signe = {"enable": "+", "disable": "-"}.get(action["action"], "~")
            print(
                f"   {t('Website')} {site['site']} : {signe} {action['key']}"
                f" ({action['reason']})"
            )
    for alerte in rapport["warnings"]:
        print(
            f"⚠ {t('Website')} {alerte['site']} : {alerte['warning']}"
            f" {alerte['key']}"
        )
    for reste in rapport["placeholders"]:
        ou = reste.get("url") or reste.get("key") or reste["view"]
        print(
            f"⚠ {t('Demo content still shown')} ({t('website')}"
            f" {reste['site']}, {ou}) : {', '.join(reste['found'])}"
        )


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument(
        "-d", "--database", required=True, help="migrated database, 17+"
    )
    parser.add_argument(
        "-s",
        "--source",
        help="database before the migration: header to map, button to keep",
    )
    parser.add_argument("-c", "--config", default="./config.conf")
    parser.add_argument("--json", help="write the result to this file")
    parser.add_argument("--apply", action="store_true")
    args = parser.parse_args(argv)

    version = report.database_version(args.database)
    if not version:
        print(f"❌ {t('Cannot read the Odoo version of')} '{args.database}'.")
        return 2
    if int(version.split(".")[0]) < FIRST_VERSION:
        print(f"ℹ {t('The header repair needs Odoo 17 or later:')} {version}.")
        return 0
    site = report.module_installed(args.database, "website")
    if site is None:
        print(f"❌ {t('Cannot read the modules of')} '{args.database}'.")
        return 2
    if not site:
        print(
            f"ℹ {t('The website module is not installed in')}"
            f" '{args.database}'."
        )
        return 0
    source_version, etat = (None, None)
    if args.source:
        source_version, etat = read_source(args.source)
        if source_version is None:
            print(
                f"❌ {t('Cannot read the Odoo version of')} '{args.source}'."
            )
            return 2
    rapport = run(
        args.database,
        version,
        report.read_settings(args.config),
        build_data(source_version, etat, not args.apply),
    )
    if args.json:
        os.makedirs(os.path.dirname(os.path.abspath(args.json)), exist_ok=True)
        with open(args.json, "w", encoding="utf-8") as fichier:
            json.dump(rapport, fichier, indent=2, ensure_ascii=False)
    if rapport.get("error"):
        print(f"❌ {rapport['error']}")
        return 2
    print_result(rapport)
    a_faire = any(s["actions"] for s in rapport["sites"])
    if not a_faire:
        print(f"✅ -> {t('Website header and demo content already clean.')}")
        return 0
    if not args.apply:
        print(f"ℹ {t('Dry-run. Add --apply to repair')} '{args.database}'.")
        return 1
    print(
        f"✅ -> {t('Website header and demo content repaired in')}"
        f" '{args.database}'."
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())
