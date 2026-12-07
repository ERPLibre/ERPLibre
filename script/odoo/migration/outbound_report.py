#!/usr/bin/env python3
# © 2021-2026 TechnoLibre (http://www.technolibre.ca)
# License AGPL-3.0 or later (http://www.gnu.org/licenses/agpl)

"""Ce qui partirait de la base migrée à sa mise en ligne, et la preuve que
rien n'est parti pendant la migration.

Une référence est relevée juste après la restauration (`baseline`) : le plus
grand id de mail_mail et ses comptes par état, les serveurs de courriel et
de relève actifs, les destinations de sauvegarde. Le relevé final
(`final`) la compare à la base migrée :

  courriels   créés pendant la migration (id au-delà de la référence), par
              état. Un « sent » ou une « exception » parmi eux est un
              échec : un envoi a eu lieu, ou a été tenté et a vidé la file.
              Les « outgoing » partiront à la mise en ligne, avec ceux
              hérités de la sauvegarde ; le rapport les compte par modèle.
  tâches      les tâches planifiées actives en retard : elles s'exécutent
              dans la minute qui suit le premier démarrage.
  serveurs    les serveurs de courriel et de relève actifs, à comparer
              avec la référence ; les destinations de sauvegarde.
  verrou      le journal du verrou des envois (outbound_guard.jsonl) depuis
              le début de la migration : processus armés, blocages, et
              coupure du réseau armée ou non.

Tout est lu en lecture seule, par comptes : ni corps, ni adresses, ni
sujets de courriel.
"""

import json
import os
import subprocess

try:
    from script.todo.todo_i18n import t
except Exception:  # pragma: no cover - repli si i18n indisponible

    def t(key: str) -> str:
        return key


def _psql(database, sql):
    """(sortie, erreur) d'une requête en lecture seule."""
    env = os.environ.copy()
    env["PGOPTIONS"] = "-c default_transaction_read_only=on"
    env["PSQLRC"] = ""
    fait = subprocess.run(
        ["psql", "-X", "-w", "-d", database, "-tA", "-c", sql],
        capture_output=True,
        text=True,
        env=env,
    )
    if fait.returncode:
        erreur = (fait.stderr or fait.stdout).strip().splitlines()
        return None, erreur[0] if erreur else "psql"
    return fait.stdout, ""


# Les tables que tous les modules ne créent pas, et ce qu'on y compte.
OPTIONNELLES = {
    "mail_servers": ("ir_mail_server", "active"),
    "fetchmail_servers": ("fetchmail_server", "active"),
    "backups": ("db_backup", "true"),
}


def existing_tables(database):
    """{table} parmi celles d'OPTIONNELLES que porte la base, ou None."""
    tables = sorted({t for t, _c in OPTIONNELLES.values()})
    sql = "SELECT " + ", ".join(
        f"to_regclass('{table}') IS NOT NULL" for table in tables
    )
    sortie, erreur = _psql(database, sql)
    if erreur:
        return None
    reponses = sortie.strip().split("|")
    return {table for table, oui in zip(tables, reponses) if oui == "t"}


def counts_sql(presentes):
    """Les comptes des tables optionnelles, -1 pour une table absente."""
    morceaux = []
    for cle, (table, condition) in OPTIONNELLES.items():
        valeur = (
            f"(SELECT count(*) FROM {table} WHERE {condition})"
            if table in presentes
            else "-1"
        )
        morceaux.append(f"'{cle}', {valeur}")
    return ", ".join(morceaux)


def baseline(database):
    """{mail_max_id, mail_states, mail_servers, fetchmail_servers, backups},
    ou {error} quand la base ne répond pas."""
    presentes = existing_tables(database)
    if presentes is None:
        return {"error": "psql"}
    sql = (
        "SELECT json_build_object("
        "'mail_max_id', (SELECT coalesce(max(id), 0) FROM mail_mail),"
        "'mail_states', (SELECT coalesce(json_object_agg(state, n), '{}')"
        " FROM (SELECT state, count(*) AS n FROM mail_mail GROUP BY state) s),"
        + counts_sql(presentes)
        + ")"
    )
    sortie, erreur = _psql(database, sql)
    if erreur:
        return {"error": erreur}
    return json.loads(sortie.strip())


def final_sql(mail_max_id, presentes):
    """La requête du relevé final ; mail_max_id sépare les courriels
    hérités de ceux créés pendant la migration."""
    borne = int(mail_max_id or 0)
    return (
        "SELECT json_build_object("
        f"'created', (SELECT coalesce(json_object_agg(state, n), '{{}}')"
        " FROM (SELECT state, count(*) AS n FROM mail_mail"
        f" WHERE id > {borne} GROUP BY state) s),"
        f"'inherited', (SELECT coalesce(json_object_agg(state, n), '{{}}')"
        " FROM (SELECT state, count(*) AS n FROM mail_mail"
        f" WHERE id <= {borne} GROUP BY state) s),"
        "'outgoing_models', (SELECT coalesce(json_object_agg(m, n), '{}')"
        " FROM (SELECT coalesce(model, '-') AS m, count(*) AS n"
        " FROM mail_mail m JOIN mail_message g ON g.id = m.mail_message_id"
        " WHERE m.state = 'outgoing' GROUP BY 1) s),"
        "'overdue_crons', (SELECT coalesce(json_agg(a.name::text"
        " ORDER BY c.nextcall), '[]') FROM ir_cron c"
        " JOIN ir_act_server a ON a.id = c.ir_actions_server_id"
        " WHERE c.active AND c.nextcall < (now() AT TIME ZONE 'UTC')),"
        + counts_sql(presentes)
        + ")"
    )


def cron_name(brut):
    """Le nom d'une tâche : jsonb traduit depuis 16, texte avant."""
    try:
        valeur = json.loads(brut)
    except (TypeError, ValueError):
        return brut
    if isinstance(valeur, dict):
        return valeur.get("en_US") or next(iter(valeur.values()), "")
    return str(valeur)


def read_journal(chemin, depuis=0.0):
    """{events: {event: n}, armed, netns: armed | unavailable | "", reason}
    du journal du verrou, lignes écrites depuis `depuis` (epoch)."""
    resume = {"events": {}, "armed": 0, "netns": "", "reason": ""}
    try:
        with open(chemin) as fh:
            lignes = fh.readlines()
    except OSError:
        return resume
    for ligne in lignes:
        try:
            item = json.loads(ligne)
        except ValueError:
            continue
        if float(item.get("time") or 0) < depuis:
            continue
        evenement = item.get("event") or "?"
        resume["events"][evenement] = resume["events"].get(evenement, 0) + 1
        if evenement == "armed":
            resume["armed"] += 1
        elif evenement == "netns_armed":
            resume["netns"] = "armed"
        elif evenement == "netns_unavailable":
            resume["netns"] = "unavailable"
            resume["reason"] = item.get("reason") or ""
    return resume


def verdict(etat):
    """« fail » quand un envoi a eu lieu ou a été tenté pendant la
    migration ; « warn » quand le verrou n'est pas prouvé, que le réseau
    n'était pas coupé, ou qu'une référence manque ; « ok » sinon."""
    cree = etat.get("created") or {}
    if cree.get("sent") or cree.get("exception"):
        return "fail"
    journal = etat.get("journal") or {}
    if not journal.get("armed") or journal.get("netns") != "armed":
        return "warn"
    if etat.get("baseline", {}).get("error") or etat.get("error"):
        return "warn"
    return "ok"


def final(database, base, journal_path, depuis=0.0):
    """Le relevé final de database contre la référence base."""
    etat = {"baseline": base or {}}
    presentes = existing_tables(database)
    if presentes is None:
        etat["error"] = "psql"
        etat["journal"] = read_journal(journal_path, depuis)
        etat["verdict"] = verdict(etat)
        return etat
    sortie, erreur = _psql(
        database, final_sql((base or {}).get("mail_max_id"), presentes)
    )
    if erreur:
        etat["error"] = erreur
    else:
        etat.update(json.loads(sortie.strip()))
        etat["overdue_crons"] = [
            cron_name(n) for n in etat.get("overdue_crons") or []
        ]
    etat["journal"] = read_journal(journal_path, depuis)
    etat["verdict"] = verdict(etat)
    return etat
