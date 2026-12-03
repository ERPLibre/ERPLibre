<!-- © 2026 TechnoLibre (http://www.technolibre.ca), License AGPL-3.0 or later.
     The rest of this directory is Odoo's skill, installed by
     script/claude/sync_odoo_skills.sh and not versioned here. -->
# ERPLibre overrides: odoo-stable-policy

The upstream skill is written for Odoo's own branches; ERPLibre runs 18.0 by default.
Where an entry below names an upstream section, the entry wins; everything not named
applies as written. Odoo 12-15 are not covered: verify every API there.

## [Find out whether the checkout is a released version](SKILL.md#find-out-whether-the-checkout-is-a-released-version)

- Every series ERPLibre ships is released: `odoo<ver>/odoo/odoo/release.py` says `FINAL`
  (18.0: `version_info = (18, 0, 0, FINAL, 0, '')`), and no ERPLibre target is Odoo's
  master. `release.py` names the series; the policy follows the repository class that
  `python3 script/git/commit_convention.py <repo path> --explain` prints from the
  ERPLibre root (`odoo`, `oca` or `erplibre`), as the sections below say.
- An addons repo (`odoo<ver>/addons/<org>_<repo>/`) has no `release.py`: read the one of
  `odoo<ver>/odoo`, the core it runs with.
- The fix goes to the series in use. No bot ports a commit of an ERPLibre fork branch to
  another series (see `../odoo-git/ERPLIBRE.md`).

## [Changes in a stable version](SKILL.md#changes-in-a-stable-version)

- `odoo` (a patch to `odoo<ver>/odoo`): as written. There is no master to fix a term in,
  and an English-to-English translation cannot replace a Python code term (`_()`
  returns the source unchanged for `en_US`): leave the term.
- `oca`: fixes and backward-compatible features go on the series branch with a version
  bump, plus `migrations/<new version>/` when existing data must change. Keep
  translatable terms and XML ids. A public method signature changes only as a
  deliberate break: an `x` bump, and every override and caller found in the manifest's
  repos updated in the same change set. Do not edit `.po` (Weblate) nor `.pot` (the OCA
  bot regenerates it); a new module may ship its own `.po`.
- `erplibre`: features are allowed. Bump the version, add `migrations/<version>/` for
  any data-model change, and update `i18n/<module>.pot` (`./odoo_bin.sh -d <db>
  --modules=<module> --i18n-export=<file>.pot`) and `i18n/fr_CA.po` in the same change.
  A public method signature change follows the `oca` rule above.

## [The fix must work on a database that is not updated](SKILL.md#the-fix-must-work-on-a-database-that-is-not-updated)

- `odoo`: as written.
- `oca`: as written for a fix (a `z` bump). A change that needs `-u` bumps `x` or `y`
  and ships `migrations/<new version>/` when stored data must move.
- `erplibre`: does not apply; a change that needs `-u` bumps the manifest `version`, as
  above.

## [On master](SKILL.md#on-master)

- No ERPLibre target is Odoo's master. An `erplibre` repo gets master's latitude
  (features, signatures, templates) on its series branch, with the version bump and
  migration above.
