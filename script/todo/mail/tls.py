#!/usr/bin/env python3
# © 2026 TechnoLibre (http://www.technolibre.ca)
# License AGPL-3.0 or later (http://www.gnu.org/licenses/agpl)
"""Le contexte TLS de toutes les connexions IMAP et SMTP du client courriel.

Sans contexte explicite, `imaplib.IMAP4_SSL`, `IMAP4.starttls`,
`smtplib.SMTP_SSL` et `SMTP.starttls` prennent `ssl._create_stdlib_context`,
qui est `ssl._create_unverified_context` : ni le certificat ni le nom d'hôte
ne sont vérifiés, et le mot de passe part vers un intercepteur sans que rien
ne le signale. Chaque branche TLS de `connect()` passe donc ce contexte-ci.
"""

from __future__ import annotations

import ssl


def verified_context() -> ssl.SSLContext:
    """Un contexte neuf qui exige un certificat valide pour le nom joint.

    `check_hostname` est vrai et `verify_mode` vaut `CERT_REQUIRED`, contre
    les autorités du système. Un certificat refusé lève
    `ssl.SSLCertVerificationError` pendant la poignée de main, que `connect()`
    rend comme toute autre panne de connexion.
    """
    return ssl.create_default_context()
