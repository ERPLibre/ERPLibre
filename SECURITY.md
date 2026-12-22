

# Security Policy

## Supported versions

Security fixes go to the latest ERPLibre release on Odoo 18.0, the version
ERPLibre supports officially.

| ERPLibre | Odoo | Security fixes |
| -------- | ---- | -------------- |
| 1.8.x | 18.0 | :white_check_mark: |
| 1.8.x | 8.0 to 17.0, 19.0, 20.0 | :x: best effort, no commitment |
| < 1.8 | any | :x: |

Odoo 8.0 to 15.0 are deprecated in ERPLibre. Upgrade to the latest release
on Odoo 18.0 to receive fixes.

## Reporting a vulnerability

Do not open a public issue, pull request or discussion for a security
problem.

Report it privately through GitHub: on this repository, open the
**Security** tab and click **Report a vulnerability**. The report stays
visible only to you and the maintainers until a fix and an advisory are
published.

Please include:

- the ERPLibre version and the Odoo version;
- the affected component: script, module and its repository, or the
  installation;
- the steps to reproduce, and what an attacker gains;
- a proof of concept if you have one. Use a test instance, never someone
  else's data.

## What happens next

- **Within 7 days**: we acknowledge your report.
- **Within 30 days**: we tell you whether the report is accepted or
  declined, and why.
- **Once accepted**: we prepare the fix privately, agree on a disclosure
  date with you, then publish the fix and a GitHub security advisory. You
  are credited in the advisory if you wish.

## Out of scope

A vulnerability in Odoo itself or in a module ERPLibre includes from another
project, such as the OCA, belongs to that project: report it to them,
following their own security policy. Tell us as well if ERPLibre ships the
affected code, so we can apply their fix.
