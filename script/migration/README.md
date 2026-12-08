
# Porting the code of Odoo modules

`port_module.py` ports the code of Odoo modules from one version to a target
version. It chains two tools for each module:

1. the OCA `odoo-module-migrator` (`script/OCA_odoo-module-migrator`), from
   `--from` to `--to`: the tool walks the intermediate versions itself;
2. when the target is 18.0 or above and the source 17.0 or below, the
   `upgrade_code` scripts of Odoo 18 (`odoo18.0/odoo/odoo/upgrade_code/`,
   today `17.5-01-tree-to-list`), run standalone with the Odoo 18 venv and
   limited to the module. The examples of that folder are never run.

```bash
# Show what would change, write nothing
.venv.erplibre/bin/python script/migration/port_module.py \
  --from 16.0 --to 18.0 --dry-run odoo18.0/addons/<repository>
# Port in place, then review with git diff and commit yourself
.venv.erplibre/bin/python script/migration/port_module.py \
  --to 18.0 --modules my_module,other_module odoo18.0/addons/<repository>
# Without argument in a terminal: a form asks for everything; TODO ›
# Execute › Code › Port Odoo modules (code only) opens it
.venv.erplibre/bin/python script/migration/port_module.py
```

A path is a module directory or an addons directory, whose subdirectories
carrying a `__manifest__.py` are all ported; `--modules` keeps only the named
ones. Without `--from`, the source version is read in each manifest
(`16.0.1.0.0` → `16.0`); modules that disagree, or whose version does not
start with an Odoo series, are refused.

In the form, **Browse…** beside the other paths opens TODO's directory
browser (`script/todo/todo_file_browser.py`) over the suspended form: `..`
goes up, `.` picks the current directory, `q`, Escape or Ctrl+C cancels the
browser only. The pick is appended to the field, unless it is already there
or its name holds a comma, the field's separator. The browser opens beside
the last directory typed in the field, else in `odoo<source>/addons`, else
in `odoo<target>/addons`.

- `--dry-run` ports a temporary copy of each module and prints the unified
  diff between the module and its ported copy. The migrator has no dry-run
  mode, and `upgrade_code --dry-run` would not see what the migrator wrote
  first: only a copy shows what both steps change together.
- Without `--dry-run`, the module is ported in place, and its git tree must be
  clean: the port is reviewed with `git diff`. A path that its repository
  ignores, such as `odoo<V>/addons/addons` in ERPLibre, is not tracked and is
  refused too. `--force` ports a dirty or untracked module anyway.
- Nothing is committed by default. `--commit` commits each step that changed
  a module, in the module's repository (`[MIG] <module>: Migration to 18.0`,
  then one commit per `upgrade_code` script); it needs a clean tree, even with
  `--force`, and a branch: on a detached HEAD, the message gives the
  `script/git/manifest_repo.py branch` command to type. `--dry-run` and
  `--commit` together are refused.
- `--copy-to DIR` first replaces `DIR/<module>` with a copy of the module, then
  ports the copy: it moves a module from the `odoo<V>.0/addons/<repository>`
  tree to the next version's. TODO › Code › Upgrade Module uses it for each
  version bump, then commits with `script/code/git_commit_migration_addons_path.py`.
- `--jobs N` ports N modules at once; `--json` prints the full report.

The report lists, for each module and each step, the files added, removed or
modified, then the migrator's warnings and errors: what is left to do by hand
(a renamed method, a removed dependency, a field to drop from a view). The exit
code is 0 when every step passed, 1 when a step failed, 2 when the port was
refused before writing anything, 130 after Ctrl+C: the modules not started yet
are left untouched, and the step that Ctrl+C stopped is never committed.

When the migrator is missing, the message says what to type from the ERPLibre
root: `make repo_configure_all` clones it (it comes from
`manifest/git_manifest_erplibre_odoo_dev.xml`), and
`cd script/OCA_odoo-module-migrator && python3 -m venv .venv && .venv/bin/pip
install -r requirements.txt` creates its venv. `--migrator-python` points to
another interpreter that has its requirements.
