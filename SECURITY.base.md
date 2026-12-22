<!---------------------------->
<!-- multilingual suffix: en, fr -->
<!-- no suffix: en -->
<!---------------------------->

<!-- [en] -->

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

<!-- [fr] -->

# Politique de sécurité

## Versions prises en charge

Les correctifs de sécurité vont à la dernière version d'ERPLibre sur Odoo
18.0, la version qu'ERPLibre prend officiellement en charge.

| ERPLibre | Odoo | Correctifs de sécurité |
| -------- | ---- | ---------------------- |
| 1.8.x | 18.0 | :white_check_mark: |
| 1.8.x | 8.0 à 17.0, 19.0, 20.0 | :x: au mieux, sans engagement |
| < 1.8 | toutes | :x: |

Odoo 8.0 à 15.0 sont dépréciées dans ERPLibre. Passez à la dernière version
sur Odoo 18.0 pour recevoir les correctifs.

## Signaler une vulnérabilité

N'ouvrez pas d'issue, de pull request ni de discussion publique pour un
problème de sécurité.

Signalez-le en privé par GitHub : sur ce dépôt, ouvrez l'onglet
**Security** et cliquez sur **Report a vulnerability**. Le signalement ne
reste visible que de vous et des mainteneurs jusqu'à la publication d'un
correctif et d'un avis.

Merci d'indiquer :

- la version d'ERPLibre et celle d'Odoo ;
- le composant touché : script, module et son dépôt, ou l'installation ;
- les étapes pour reproduire, et ce qu'un attaquant y gagne ;
- une preuve de concept si vous en avez une. Utilisez une instance de test,
  jamais les données de quelqu'un d'autre.

## La suite

- **Sous 7 jours** : nous accusons réception de votre signalement.
- **Sous 30 jours** : nous vous disons s'il est accepté ou refusé, et
  pourquoi.
- **Une fois accepté** : nous préparons le correctif en privé, convenons
  avec vous d'une date de divulgation, puis publions le correctif et un avis
  de sécurité GitHub. Vous êtes cité dans l'avis si vous le souhaitez.

## Hors de portée

Une vulnérabilité d'Odoo lui-même ou d'un module qu'ERPLibre reprend d'un
autre projet, comme l'OCA, relève de ce projet : signalez-la-lui, selon sa
propre politique de sécurité. Prévenez-nous aussi si ERPLibre livre le code
touché, afin que nous appliquions son correctif.
