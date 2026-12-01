
# Migration

Run this script when doing database migration. Example :

```bash
source ./.venv.odoo15.0_python3.8.20/bin/activate && cat ./script/odoo/migration/fix_migration_odoo140_to_odoo150.py | ./odoo15.0/odoo/odoo-bin shell -d DATABASE
```

Check [uninstall_module_list_odoo140_to_odoo150.txt](uninstall_module_list_odoo140_to_odoo150.txt)

## Module lists to uninstall

Before a version bump, the migration uninstalls the modules listed in
`uninstall_module_list_odoo<from>_to_odoo<to>.txt`. Two locations are read, the
private one first, and the results are merged (duplicates dropped):

1. `private/odoo/migration/<database>/uninstall_module_list_odooXX0_to_odooYY0.txt`
   — specific to ONE database, not versioned. Which modules must be dropped
   depends on the data, so this is where nearly every entry belongs.
2. `script/odoo/migration/uninstall_module_list_odooXX0_to_odooYY0.txt`
   — shared defaults, versioned, valid for every database.

Syntax: one module per line, with a justification after `#`. Commas and several
names per line are accepted; blank lines and full-line comments are ignored.
A module without a stated reason is flagged at runtime: removing a module is a
decision someone must be able to review later.

```
queue_job                        # blocks 12->13, trigger queue_job_notify
mgmtsystem_hazard                # not ported to 13.0
web_syncer                       # dropped upstream
```

## Website migration report

At the end of a migration, TODO offers an HTML report meant for the website
managers. It compares the site between the first and the last version, page by
page:

- full-page screenshots, header and footer included, on desktop (1366 px) and
  mobile (500 px: Firefox goes no narrower, and it is already Bootstrap's phone
  layout);
- the state of each page: added, removed, moved, modified, unchanged, in error;
- what changed in the text, the title, the description, the `h1` headings, the
  forms, the broken links and images, and the appearance, and the text left
  nearly invisible on its background (WCAG contrast under 1.5);
- the Odoo demo content a default template brought back (`+1 555-555-5556`);
- the menus, the 301 redirects to create, the modules without successor, and
  what each version did to the website customizations;
- for each page, its screenshot at every intermediate version and the first
  one where it changed (`--no-hops` skips them);
- the first page of each back-office application, as the test user of the
  neutralized database (`--no-backoffice` skips it);
- the theme palette of the first version against the last one's, since the
  migration converts the colour classes of the blocks but not the colours.

Each database is served by the Odoo of its own version, started from its venv:
the active version of the checkout does not matter. The report is written to
`private/odoo/migration/<source database>/report_migration/index.html`, with
its screenshots in `images/` and its data in `report.json`.

```bash
./script/odoo/migration/report_migration.py -s <base_12> -t <base_12>_upgrade_19
./script/odoo/migration/report_migration.py --apply-redirects private/odoo/migration/<base_12>/report_migration/report.json
./script/odoo/migration/report_migration.py --restore-pages private/odoo/migration/<base_12>/report_migration/report.json --path /aboutus --apply
./script/odoo/migration/report_migration.py --restore-theme private/odoo/migration/<base_12>/report_migration/report.json --apply
```