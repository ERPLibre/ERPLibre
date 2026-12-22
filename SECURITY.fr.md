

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