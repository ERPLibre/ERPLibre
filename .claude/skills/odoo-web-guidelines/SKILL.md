---
name: odoo-web-guidelines
description: >-
  House rules for the web framework code of Odoo addons: the JavaScript,
  Owl templates and SCSS in static/src/ and static/tests/ of any addon
  (community, enterprise, or custom). Use when writing, reviewing, or
  moving files under static/ in an Odoo addon. Not for the ERPLibre
  mobile app under mobile/, which is not an addon.
---

# Odoo web guidelines

> **ERPLibre:** read [ERPLIBRE.md](ERPLIBRE.md) in this directory before
> applying anything below. Its entries override this text where Odoo 18
> (ERPLibre's default) or an earlier version differs from the master/20
> version it was written for, and where ERPLibre or OCA conventions apply.
>
> Modified by ERPLibre since 2026-11-05 from Odoo's original (Copyright Odoo
> S.A., LGPL-3.0),
> distributed here under GPL-3.0 only (see conf/odoo_skills/README.md):
> changes in conf/odoo_skills/erplibre.patch, against the commit and date in
> conf/odoo_skills/UPSTREAM.

These rules apply to the web framework code an addon ships in `static/src/` and
`static/tests/`: JavaScript, Owl templates (XML) and SCSS. They do not apply to
`static/lib/`, which holds vendored or library-style code, nor to the images and
`static/description/` an addon ships alongside. They are house rules, not general web
development advice.

Guidelines are grouped by domain, one file per domain in `guidelines/`, one section per
guideline. No rule outranks another. Read the sections that match the code you are
touching instead of loading whole files.

| Guideline | Read it when |
| --- | --- |
| [Organize files by feature](guidelines/javascript.md#organize-files-by-feature-not-by-type) | creating a file, or deciding where new code lives |
| [Avoid getters](guidelines/javascript.md#avoid-getters) | adding a computed value to a class or a component |
| [Avoid patching JavaScript code](guidelines/javascript.md#avoid-patching-javascript-code) | extending or overriding behaviour that already exists |
| [SCSS and CSS](guidelines/scss.md#scss-and-css) | touching `*.scss` |
| [Assets](guidelines/assets.md#assets) | adding an image, font, or library |

To add a guideline, follow [AUTHORING.md](AUTHORING.md).
