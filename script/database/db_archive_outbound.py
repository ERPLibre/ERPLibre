#!/usr/bin/env python3
# © 2021-2026 TechnoLibre (http://www.technolibre.ca)
# License AGPL-3.0 or later (http://www.gnu.org/licenses/agpl)

"""Archiver ce qui fait sortir une copie de base vers le monde réel.

Une copie de production restaurée garde ses serveurs de courriel sortant
et entrant, ses sauvegardes planifiées et ses fournisseurs de paiement :
démarrée, elle écrit aux clients, relève la boîte de production, pousse
ses sauvegardes sur le serveur de production, encaisse en mode réel.

L'outil ARCHIVE plutôt qu'il ne supprime : la configuration reste en base
et se réactive d'un clic, ce que les modules `disable_*` ne permettaient
pas. Il tourne dans `odoo shell`, de la 8 à la 19, sans rien installer :

- `ir.mail_server` et `fetchmail.server` : `active` à faux. Le relevé
  planifié ne lit que les serveurs actifs.
- `db.backup` (OCA auto_backup) n'a pas de champ `active` : ce sont ses
  tâches planifiées qui sont archivées, les destinations restent.
- `payment.provider` (16+) ou `payment.acquirer` (jusqu'à la 15) : état
  « disabled » là où il existe (13+), sinon environnement « test » ; et
  dépublié, et archivé là où le modèle porte `active`.

Un modèle absent de la base n'est pas une erreur : la plupart des bases
n'ont ni auto_backup ni paiement. Rejouer l'outil ne change rien.

Codes de sortie : 0 rien à faire ou fait, 1 il y a à faire (simulation),
2 échec.
"""

import argparse
import os
import sys

sys.path.append(
    os.path.normpath(os.path.join(os.path.dirname(__file__), "..", ".."))
)

from script import lib_processus  # noqa: E402
from script.odoo.migration import database_cleanup  # noqa: E402

try:
    from script.todo.todo_i18n import t
except Exception:  # pragma: no cover - repli si i18n indisponible

    def t(key: str) -> str:
        return key


# Le script poussé dans `odoo shell`. Il tourne sous Python 2 en 8 à 10 :
# ni f-string ni annotation. Les champs sont lus dans `_fields`, pas
# supposés : chaque version d'Odoo a les siens.
SCRIPT = """
import json
DRY = {dry}
rapport = {{"dry_run": DRY, "items": []}}


def noter(cle, modele, nombre):
    rapport["items"].append({{"key": cle, "model": modele, "count": nombre}})


def archiver(cle, modele, domaine=None):
    if modele not in env:
        return
    Modele = env[modele].sudo().with_context(active_test=False)
    lst = Modele.search((domaine or []) + [("active", "=", True)])
    noter(cle, modele, len(lst))
    if lst and not DRY:
        lst.write({{"active": False}})


try:
    archiver("mail_out", "ir.mail_server")
    archiver("mail_in", "fetchmail.server")

    if "db.backup" in env:
        Cron = env["ir.cron"].sudo().with_context(active_test=False)
        champ = "model_id.model" if "model_id" in Cron._fields else "model"
        archiver("backup", "ir.cron", [(champ, "=", "db.backup")])

    for modele in ("payment.provider", "payment.acquirer"):
        if modele not in env:
            continue
        Modele = env[modele].sudo().with_context(active_test=False)
        champs = Modele._fields
        valeurs = {{}}
        if "state" in champs:
            valeurs["state"] = "disabled"
        elif "environment" in champs:
            valeurs["environment"] = "test"
        for nom in ("is_published", "website_published", "active"):
            if nom in champs and champs[nom].store:
                valeurs[nom] = False
        # Seules les fiches qui diffèrent d'au moins une valeur : rejouer
        # l'outil n'en trouve plus aucune.
        lst = Modele.search([]).filtered(
            lambda r: any(r[k] != v for k, v in valeurs.items())
        )
        noter("payment", modele, len(lst))
        if lst and not DRY:
            lst.write(valeurs)
        break

    if not DRY:
        env.cr.commit()
except Exception as exc:
    rapport["error"] = "%s: %s" % (type(exc).__name__, exc)
print({debut!r})
print(json.dumps(rapport))
print({fin!r})
"""

LABEL = {
    "mail_out": "Outgoing mail servers",
    "mail_in": "Incoming mail servers",
    "backup": "Scheduled backups",
    "payment": "Payment providers",
}


def build_script(dry):
    return SCRIPT.format(
        dry=bool(dry),
        debut=database_cleanup.START,
        fin=database_cleanup.END,
    )


def render(rapport, dry):
    """Les lignes à afficher : une par sorte de donnée présente en base."""
    lst = []
    for item in rapport.get("items", []):
        nombre = item["count"]
        if not nombre:
            etat = t("nothing active")
        elif dry:
            etat = f"{nombre} {t('to archive')}"
        else:
            etat = f"{nombre} {t('archived item(s)')}"
        lst.append(
            f"   {t(LABEL.get(item['key'], item['key']))}"
            f" ({item['model']}) : {etat}"
        )
    if not rapport.get("items"):
        lst.append(f"   {t('No mail server, backup or payment provider.')}")
    return lst


def to_do(rapport):
    return sum(item["count"] for item in rapport.get("items", []))


def main(argv=None):
    parser = argparse.ArgumentParser(
        description=(
            "Archive the outgoing and incoming mail servers, the scheduled"
            " backups and the payment providers of a database copy, through"
            " odoo shell. Reports without writing unless --apply is given."
        )
    )
    parser.add_argument("-d", "--database", required=True)
    parser.add_argument("-c", "--config", default="config.conf")
    parser.add_argument(
        "--apply", action="store_true", help="archive (default: report only)"
    )
    config = parser.parse_args(argv)

    # Un Odoo d'une autre version ÉCRIT dans la base avant d'échouer.
    souci = database_cleanup.require_matching_version(config.database)
    if souci:
        print(f"❌ {souci}")
        return 2
    try:
        rapport = database_cleanup.run_shell(
            config.database, config.config, build_script(not config.apply)
        )
    except RuntimeError as exc:
        print(f"❌ {exc}")
        return 2
    if rapport.get("error"):
        print(f"❌ {rapport['error']}")
        return 2
    print("\n".join(render(rapport, not config.apply)))
    if config.apply:
        print(f"✅ -> {t('Archived in')} '{config.database}'.")
        return 0
    if to_do(rapport):
        print(
            f"ℹ {t('Dry-run. Add --apply to archive them in')}"
            f" '{config.database}'."
        )
        return 1
    return 0


if __name__ == "__main__":
    # Ici et non dans main() : main() sert aussi de bibliothèque. Un
    # SIGTERM ou un SIGHUP déroule ainsi le finally qui arrête odoo-bin.
    lib_processus.sortir_sur_signal()
    sys.exit(main())
