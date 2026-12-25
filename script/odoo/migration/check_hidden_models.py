#!/usr/bin/env python3
# © 2021-2026 TechnoLibre (http://www.technolibre.ca)
# License AGPL-3.0 or later (http://www.gnu.org/licenses/agpl)

"""Les modèles qui ont des données que PLUS PERSONNE ne peut voir.

Le mode de défaillance
----------------------
Une migration peut changer le modèle de sécurité sans toucher aux données.
OCA DMS pose une règle GLOBALE sur une permission accordée par un
`dms.access.group`, et la conversion depuis MuK n'en crée aucun, faute
d'équivalent à convertir : les documents restent intacts en base, et
personne ne les voit plus.

Les comptages de lignes disent « tout est là », et c'est vrai. Le test de
fumée ouvre des pages publiques, et elles répondent. Le trou est
exactement entre les deux : des données présentes, et une règle qui les
masque intégralement.

Ce qu'on cherche
----------------
Un modèle tel que : il a des lignes, il porte au moins une règle GLOBALE,
et AUCUN utilisateur interne actif n'en voit une seule. « Aucun » est le
mot important — un modèle que seul un comptable voit est normal ; un
modèle que personne ne voit est soit une refonte de sécurité ratée, soit
des données devenues inatteignables.

Pourquoi pas en SQL
-------------------
Une règle est un domaine Odoo, parfois avec `user.`, `company_ids`, ou un
champ calculé cherchable — `permission_read` de DMS en est un, et il
déclenche une sous-requête que rien dans `ir_rule` ne laisse deviner. Il
faut l'ORM pour l'évaluer, donc le shell.

Le super-utilisateur est exclu : les règles ne s'appliquent pas à lui, et
un comptage fait en son nom déclarerait saine une base muette. C'est
précisément l'erreur qui aurait laissé passer le cas DMS.

Codes de sortie : 0 rien à signaler, 1 des trouvailles, 2 l'outil a échoué.
"""

import argparse
import os
import sys

sys.path.append(
    os.path.normpath(os.path.join(os.path.dirname(__file__), "..", "..", ".."))
)

from script import lib_processus  # noqa: E402
from script.odoo.migration import database_cleanup  # noqa: E402

try:
    from script.todo.todo_i18n import t
except Exception:  # pragma: no cover - repli si i18n indisponible

    def t(key: str) -> str:
        return key


DEBUT = database_cleanup.START
FIN = database_cleanup.END

# Ces modèles sont invisibles PAR DESSEIN : ils portent des règles globales
# et ne s'adressent à personne en particulier. Les signaler à chaque
# migration noierait la vraie trouvaille sous le bruit, et un rapport
# qu'on apprend à ignorer ne sert plus à rien.
ATTENDUS = (
    "ir.rule",
    "ir.model.access",
    "res.users.log",
    "bus.bus",
    "bus.presence",
    "mail.notification",
    "ir.logging",
    "ir.autovacuum",
)

SCRIPT = """
import json
LIMITE = {limite}
ATTENDUS = set({attendus!r})
rapport = {{"models": [], "checked": 0, "users": []}}
try:
    # Les utilisateurs INTERNES actifs, sans le super-utilisateur : les
    # règles ne s'appliquent pas à lui, et compter en son nom
    # déclarerait saine une base que personne ne peut lire.
    membres = env["res.users"].sudo().search([
        ("active", "=", True),
        ("id", "!=", 1),
        ("share", "=", False),
    ], limit=LIMITE)
    rapport["users"] = membres.mapped("login")
    # Les témoins ORDINAIRES : ceux qui ne sont pas administrateurs.
    # Un modèle que seuls les administrateurs peuvent lire passe au vert
    # si tous les témoins en sont — la forme du masquage DMS, vue d'un
    # autre angle. Une base dont TOUS les utilisateurs internes sont
    # membres de base.group_system n'a aucun témoin ordinaire.
    rapport["ordinary"] = [
        u.login for u in membres if not u.has_group("base.group_system")
    ]
    if not membres:
        rapport["no_user"] = True
    else:
        vus = set(
            env["ir.rule"].sudo()
            .search([("global", "=", True), ("active", "=", True)])
            .mapped("model_id.model")
        )
        # La COUVERTURE : combien de modèles portent une règle globale,
        # et non combien on a pu éprouver. « 37 éprouvés » sans dire
        # « sur 91 » laisse croire à un examen complet.
        rapport["with_rule"] = len(vus - ATTENDUS)
        for nom in sorted(vus - ATTENDUS):
            # L'Environment d'Odoo 8 et 9 n'est pas un Mapping, sans get(),
            # et leurs modèles n'ont pas d'attribut _abstract.
            try:
                modele = env[nom]
            except KeyError:
                continue
            if getattr(modele, "_abstract", False) or modele._transient:
                continue
            try:
                total = modele.sudo().search_count([])
            except Exception:
                continue
            if not total:
                continue
            rapport["checked"] += 1
            # Court-circuit : dès qu'UN utilisateur voit une ligne, le
            # modèle n'est pas muet. Inutile d'interroger les autres.
            visible = False
            # Un témoin sans droit de lecture sur le modèle (ir.model.access)
            # est refusé avant toute règle : s'il n'y a que ceux-là, le
            # masquage vient des droits d'accès, et le rapport le dit.
            droit = False
            for membre in membres:
                try:
                    # with_user() depuis la 13 ; avant, sudo(user) change
                    # d'utilisateur sans passer superutilisateur. Sans ce
                    # repli, l'AttributeError passait pour un refus d'accès
                    # et chaque modèle d'une base 11 ou 12 semblait muet.
                    if hasattr(modele, "with_user"):
                        comme = modele.with_user(membre)
                    else:
                        comme = modele.sudo(membre)
                    # has_access depuis la 18, check_access_rights avant. Lu
                    # sur la classe : un champ du même nom n'est pas appelable.
                    if callable(getattr(type(comme), "has_access", None)):
                        permis = comme.has_access("read")
                    else:
                        permis = comme.check_access_rights(
                            "read", raise_exception=False
                        )
                    if not permis:
                        continue
                    droit = True
                    if comme.search([], limit=1):
                        visible = True
                        break
                except Exception:
                    # Un refus d'accès n'est pas une ligne visible.
                    continue
            if not visible:
                rapport["models"].append(
                    {{"model": nom, "rows": total, "no_read_right": not droit}}
                )
except Exception as exc:
    rapport["error"] = "%s: %s" % (type(exc).__name__, exc)
print({debut!r})
print(json.dumps(rapport))
print({fin!r})
"""


def build_script(limite=25):
    return SCRIPT.format(limite=limite, attendus=list(ATTENDUS), debut=DEBUT, fin=FIN)


def render(rapport):
    if rapport.get("no_user"):
        return [f"⚠ {t('No internal user to test visibility with.')}"]
    muets = rapport.get("models") or []
    porteurs = rapport.get("with_rule")
    sur = f" {t('out of')} {porteurs}" if porteurs else ""
    lignes = [
        f"🔍 {rapport.get('checked', 0)}{sur}"
        f" {t('model(s) with a global rule and some data,')}"
        f" {t('checked against')} {len(rapport.get('users') or [])}"
        f" {t('internal user(s)')}"
    ]
    # Dire ce qu'on n'a PAS pu éprouver, avant de dire ce qu'on a trouvé.
    # Un vert qui prouve moins qu'il n'en a l'air est pire qu'un rouge.
    if "ordinary" in rapport and not rapport["ordinary"]:
        lignes.append(
            f"   ⚠ {t('Every witness is an administrator: a model only')}"
            f" {t('admins can read passes this test.')}"
        )
    lignes.append(
        f"   ℹ {t('Reads ir_rule only — masking coded in Python escapes it.')}"
    )
    if not muets:
        lignes.append(f"   ✅ {t('Every one of them is visible to someone.')}")
        return lignes
    lignes.append(
        f"   ❌ {len(muets)} {t('model(s) nobody can see a single row of')} :"
    )
    for entree in sorted(muets, key=lambda item: -item["rows"]):
        cadenas = " 🔒" if entree.get("no_read_right") else ""
        lignes.append(
            f"       {entree['model']:<38} {entree['rows']:>8}"
            f" {t('row(s)')}{cadenas}"
        )
    if any(not entree.get("no_read_right") for entree in muets):
        lignes.append(
            f"   {t('The data is there; a global rule hides all of it.')}"
        )
    if any(entree.get("no_read_right") for entree in muets):
        lignes.append(
            f"   🔒 {t('No witness has the read access right on the model:')}"
            f" {t('its access groups hide it, not a rule.')}"
        )
    return lignes


def main(argv=None):
    parser = argparse.ArgumentParser(
        description=(
            "Report models that hold data no internal user can see,"
            " because a global record rule filters every row out."
        )
    )
    parser.add_argument("-d", "--database", required=True)
    parser.add_argument("-c", "--config", default="config.conf")
    parser.add_argument(
        "--users",
        type=int,
        default=25,
        help="how many internal users to test with (default: 25)",
    )
    config = parser.parse_args(argv)

    souci = database_cleanup.require_matching_version(config.database)
    if souci:
        print(f"❌ {souci}")
        return 2
    try:
        rapport = database_cleanup.run_shell(
            config.database,
            config.config,
            build_script(config.users),
            echo=lambda texte: print(f"⧖ {texte}", flush=True),
        )
    except RuntimeError as exc:
        print(f"❌ {exc}")
        return 2
    if rapport.get("error"):
        print(f"❌ {rapport['error']}")
        return 2
    print("\n".join(render(rapport)))
    return 1 if rapport.get("models") else 0


if __name__ == "__main__":
    # Ici et non dans main() : main() sert aussi de bibliothèque. Un
    # SIGTERM ou un SIGHUP déroule ainsi le finally qui arrête odoo-bin.
    lib_processus.sortir_sur_signal()
    sys.exit(main())
