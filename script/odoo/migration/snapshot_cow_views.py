#!/usr/bin/env python3
# © 2021-2026 TechnoLibre (http://www.technolibre.ca)
# License AGPL-3.0 or later (http://www.gnu.org/licenses/agpl)

"""Snapshot the website COW views, and diff two snapshots.

Why
---
A version bump rewrites website views in ways nobody announces: OpenUpgrade
converts Bootstrap markup on every ``website_id IS NOT NULL`` view, modules
rewrite the copies they own, and some copies simply disappear. Without a
before/after record, "the site looks wrong" is unanswerable.

Taking a snapshot before and after each jump turns that into a diff: which copy
lost its arch, which changed mode, which was renamed, which vanished.

Snapshots hold customer template content, so they belong under ``private/``
and are never versioned.

Usage::

    snapshot_cow_views.py -d <database> --label before_13
    snapshot_cow_views.py -d <database> --label after_13
    snapshot_cow_views.py --diff <before.json> <after.json>
"""

import argparse
import datetime
import hashlib
import json
import os
import subprocess
import sys

sys.path.append(
    os.path.normpath(os.path.join(os.path.dirname(__file__), "..", "..", ".."))
)

try:
    from script.todo.todo_i18n import t
except Exception:  # pragma: no cover - repli si i18n indisponible

    def t(key: str) -> str:
        return key


# Columns worth recording. ir_ui_view does not expose the same set across 12.0
# to 18.0, so the query keeps only those that actually exist.
WANTED_COLUMN = [
    "id",
    "key",
    "name",
    "type",
    "mode",
    "active",
    "priority",
    "website_id",
    "inherit_id",
    "arch_fs",
    "arch_updated",
]
DEFAULT_DIR = os.path.join("private", "odoo", "migration")


def run_psql(database, sql):
    """Run a read-only query and return stdout."""
    result = subprocess.run(
        ["psql", "-d", database, "-tAc", sql],
        capture_output=True,
        text=True,
    )
    if result.returncode:
        raise RuntimeError(f"Query failed on '{database}': {result.stderr.strip()}")
    return result.stdout


def existing_columns(database):
    """Column names of ir_ui_view present in this database."""
    output = run_psql(
        database,
        "SELECT column_name FROM information_schema.columns"
        " WHERE table_name = 'ir_ui_view';",
    )
    return {line.strip() for line in output.splitlines() if line.strip()}


def collect(database):
    """Return the list of COW views as plain dicts, arch included.

    The rows come back as JSON straight from Postgres: an arch holds newlines
    and pipes, so no hand-made separator survives it.
    """
    available = existing_columns(database)
    # website_id vient du module website : sans lui, aucune copie COW.
    if "website_id" not in available:
        return []
    lst_column = [name for name in WANTED_COLUMN if name in available]
    select = ", ".join(f"v.{name}" for name in lst_column) + (
        ", v.arch_db::text AS arch_db"
        # La vue standard de même clé, celle du module, sans site : le
        # tableau de bord en montre la différence avec la copie.
        ", (SELECT s.arch_db::text FROM ir_ui_view s"
        " WHERE s.key = v.key AND s.website_id IS NULL"
        " ORDER BY s.id LIMIT 1) AS std_arch_db"
    )
    output = run_psql(
        database,
        "SELECT COALESCE(json_agg(row_to_json(t)), '[]'::json) FROM ("
        f" SELECT {select} FROM ir_ui_view v"
        " WHERE v.website_id IS NOT NULL ORDER BY v.id) t;",
    )
    lst_view = json.loads(output or "[]")
    for view in lst_view:
        arch = view.pop("arch_db", None) or ""
        view["arch_md5"] = hashlib.md5(arch.encode("utf-8")).hexdigest()
        view["arch_len"] = len(arch)
        view["arch_db"] = arch
        if not view.get("std_arch_db"):
            view.pop("std_arch_db", None)
    return lst_view


def save(database, label, output_dir):
    """Write a snapshot and return its path."""
    directory = output_dir or os.path.join(DEFAULT_DIR, database, "cow_snapshots")
    os.makedirs(directory, exist_ok=True)
    lst_view = collect(database)
    payload = {
        "database": database,
        "label": label,
        "taken_at": datetime.datetime.now().isoformat(timespec="seconds"),
        "count": len(lst_view),
        "views": lst_view,
    }
    file_path = os.path.join(directory, f"{label}.json")
    with open(file_path, "w", encoding="utf-8") as f:
        json.dump(payload, f, indent=2, ensure_ascii=False)
    print(f"✅ -> {len(lst_view)} {t('COW view(s) recorded in')} {file_path}")
    return file_path


def load(file_path):
    with open(file_path, "r", encoding="utf-8") as f:
        return json.load(f)


def identity(view):
    """(key, website_id) of a copy, or None when it has no key.

    A version bump deletes copies and recreates them under a new id; the key
    and the website are what survive, so they are what ties the two together.
    """
    if not view.get("key"):
        return None
    return view.get("key"), view.get("website_id")


def changed_fields(old, new):
    """Human-readable list of what differs between two records of one copy."""
    lst_field = []
    for field in ("key", "mode", "inherit_id", "active", "arch_md5"):
        if old.get(field) != new.get(field):
            if field == "arch_md5":
                lst_field.append(
                    f"{t('arch rewritten')} ({old.get('arch_len')} ->"
                    f" {new.get('arch_len')} {t('chars')})"
                )
            else:
                lst_field.append(f"{field}: {old.get(field)} -> {new.get(field)}")
    return lst_field


def match_recreated(map_before, map_after, removed, added):
    """Split the ids gone from the before snapshot by what became of them.

    A removed id whose (key, website_id) is held by a new id is paired with
    it: the copy was recreated. A removed id whose identity is still held by
    another id of the after snapshot was a duplicate, and its removal takes
    nothing off the site.
    Only the rest truly vanished.

    Return (lst_recreated, lst_vanished, set_added_left) where lst_recreated
    holds (old_id, new_id or None) pairs and set_added_left the new ids no
    removed copy claimed.
    """
    dct_added = {}
    for view_id in added:
        dct_added.setdefault(identity(map_after[view_id]), []).append(view_id)
    set_present = {identity(view) for view in map_after.values()}
    lst_recreated = []
    lst_vanished = []
    set_added_left = set(added)
    for view_id in removed:
        key = identity(map_before[view_id])
        candidates = dct_added.get(key) if key else None
        if candidates:
            new_id = candidates.pop(0)
            set_added_left.discard(new_id)
            lst_recreated.append((view_id, new_id))
        elif key and key in set_present:
            lst_recreated.append((view_id, None))
        else:
            lst_vanished.append(view_id)
    return lst_recreated, lst_vanished, set_added_left


def diff(path_before, path_after):
    """Print what changed between two snapshots.

    Copies are matched by id, then by (key, website_id) across ids: a copy
    recreated under a new id is listed as recreated, and only a key gone
    from the after snapshot is reported as disappeared. A disappearance is
    a warning, not an error: a version removes keys of its own.
    """
    before = load(path_before)
    after = load(path_after)
    map_before = {view["id"]: view for view in before["views"]}
    map_after = {view["id"]: view for view in after["views"]}

    removed = sorted(set(map_before) - set(map_after))
    added = sorted(set(map_after) - set(map_before))
    common = sorted(set(map_before) & set(map_after))
    lst_recreated, lst_vanished, set_added_left = match_recreated(
        map_before, map_after, removed, added
    )
    added = sorted(set_added_left)

    print(
        f"📊 {before.get('label')} ({before.get('count')} {t('views')})"
        f" -> {after.get('label')} ({after.get('count')} {t('views')})"
    )

    if lst_vanished:
        print(f"⚠️ {len(lst_vanished)} {t('COW view(s) disappeared')} :")
        for view_id in lst_vanished:
            view = map_before[view_id]
            print(f"   - id={view_id} {view.get('key')}")

    if lst_recreated:
        print(f"🔁 {len(lst_recreated)} {t('COW view(s) recreated under a new id')} :")
        for old_id, new_id in lst_recreated:
            old = map_before[old_id]
            if new_id is None:
                print(
                    f"   - id={old_id} {old.get('key')}"
                    f" ({t('duplicate removed, the key remains')})"
                )
                continue
            print(f"   - id={old_id} -> id={new_id} {old.get('key')}")
            for change in changed_fields(old, map_after[new_id]):
                print(f"       {change}")

    if added:
        print(f"➕ {len(added)} {t('COW view(s) appeared')} :")
        for view_id in added:
            view = map_after[view_id]
            print(f"   - id={view_id} {view.get('key')} ({view.get('mode')})")

    lst_changed = []
    for view_id in common:
        old, new = map_before[view_id], map_after[view_id]
        lst_field = changed_fields(old, new)
        if lst_field:
            lst_changed.append((view_id, new.get("key"), lst_field))

    if lst_changed:
        print(f"✏️ {len(lst_changed)} {t('COW view(s) changed')} :")
        for view_id, key, lst_field in lst_changed:
            print(f"   - id={view_id} {key}")
            for change in lst_field:
                print(f"       {change}")

    if not (lst_vanished or lst_recreated or added or lst_changed):
        print(f"✅ -> {t('No change on the website COW views.')}")
    return 0


def main():
    parser = argparse.ArgumentParser(
        description="Snapshot website COW views, or diff two snapshots."
    )
    parser.add_argument("-d", "--database", help="database to snapshot")
    parser.add_argument(
        "-l", "--label", help="snapshot name, e.g. before_13 or after_13"
    )
    parser.add_argument(
        "-o", "--output_dir", help="where to write (default: private/...)"
    )
    parser.add_argument(
        "--diff",
        nargs=2,
        metavar=("BEFORE", "AFTER"),
        help="compare two snapshot files instead of taking one",
    )
    config = parser.parse_args()

    if config.diff:
        return diff(*config.diff)
    if not config.database or not config.label:
        parser.error("--database and --label are required to take a snapshot")
    save(config.database, config.label, config.output_dir)
    return 0


if __name__ == "__main__":
    sys.exit(main())
