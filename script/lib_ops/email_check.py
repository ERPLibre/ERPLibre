# © 2026 TechnoLibre (http://www.technolibre.ca)
# License AGPL-3.0 or later (http://www.gnu.org/licenses/agpl)

"""Contrôler une adresse de courriel sans rien envoyer ni contacter.

`verifier(adresse)` rend la raison pour laquelle une adresse est
invalide ou probablement mal tapée (modèle anglais marqué par `N_()`,
traduit par l'outil appelant), et une correction quand elle se devine
sans savoir qui est la personne : `(raison, suggestion)`, `(None, None)`
pour une adresse sans défaut.

Deux contrôles, hors ligne :

- la syntaxe pratique des RFC 5321 et 5322 (une seule `@`, partie locale
  de 64 caractères au plus faite de caractères admis, domaine d'au moins
  deux étiquettes valides, domaine de premier niveau alphabétique ou en
  `xn--`) ; les formes citées entre guillemets, qu'Odoo ne produit pas,
  sont refusées ;
- les fautes courantes de domaine : virgule, point-virgule ou apostrophe
  à la place d'un point, points doublés, extension mal tapée d'un grand
  fournisseur (`FAUTES_CONNUES`), nom à une ou deux lettres de celui d'un
  grand fournisseur sous la même extension (`FOURNISSEURS`). Un domaine
  de redirection (`REDIRECTIONS`) ou un vrai domaine voisin d'un
  fournisseur (`DOMAINES_REELS`) ressemble à une faute sans en être une :
  il n'est jamais corrigé.

La distance ne compare que le nom placé devant l'extension, et seulement
avec un fournisseur de la même extension : `hotmail.ca` ou
`protonmail.ch`, domaines de pays des fournisseurs, ne sont jamais
« corrigés » en `.com`. Elle ne vaut que pour un nom d'au moins
`NOM_MIN` caractères, et la distance de deux lettres pour un nom d'au
moins `NOM_MIN_DEUX` : un vrai domaine court (`aon.com`, `ge.com`) est
souvent à une ou deux lettres d'un grand fournisseur.

Ce module ne lit ni DNS ni réseau, et ne traduit rien. Bibliothèque
standard seulement, sans syntaxe postérieure à Python 3.7.
"""

from __future__ import annotations

import re


def N_(texte):
    """Marque un modèle de message à traduire par l'outil appelant."""
    return texte


# Grands fournisseurs de boîtes aux lettres : la cible d'une correction
# par distance.
FOURNISSEURS = (
    "gmail.com",
    "googlemail.com",
    "hotmail.com",
    "outlook.com",
    "live.com",
    "msn.com",
    "yahoo.com",
    "icloud.com",
    "me.com",
    "aol.com",
    "gmx.com",
    "protonmail.com",
    "proton.me",
)

# Domaines de redirection d'adresses : une vraie adresse, valide, qui
# renvoie vers la boîte de la personne.
REDIRECTIONS = (
    "mozmail.com",
    "duck.com",
    "simplelogin.com",
    "simplelogin.io",
    "anonaddy.com",
    "anonaddy.me",
)

# Vrais domaines de boîtes aux lettres à une lettre d'un grand fournisseur
# sous la même extension.
DOMAINES_REELS = (
    "mail.com",
    "email.com",
    "ymail.com",
)

# Longueur minimale du nom devant l'extension pour une correction par
# distance d'une lettre, puis de deux.
NOM_MIN = 4
NOM_MIN_DEUX = 5

# Extensions mal tapées qu'une distance ne départage pas sans risque.
FAUTES_CONNUES = {
    "gmail.co": "gmail.com",
    "gmail.con": "gmail.com",
    "gmail.cm": "gmail.com",
    "gmail.om": "gmail.com",
    "gmail.comm": "gmail.com",
    "gmail.cmo": "gmail.com",
    "gmailcom": "gmail.com",
    "hotmail.co": "hotmail.com",
    "hotmail.con": "hotmail.com",
    "hotmailcom": "hotmail.com",
    "outlook.co": "outlook.com",
    "outlook.con": "outlook.com",
    "yahoo.co": "yahoo.com",
    "yahoo.con": "yahoo.com",
    "icloud.co": "icloud.com",
    "icloud.con": "icloud.com",
}

RE_LOCALE = re.compile(
    r"[A-Za-z0-9!#$%&'*+/=?^_`{|}~-]+(?:\.[A-Za-z0-9!#$%&'*+/=?^_`{|}~-]+)*"
)
RE_ETIQUETTE = re.compile(r"(?!-)[A-Za-z0-9-]{1,63}(?<!-)")
RE_TLD = re.compile(r"[A-Za-z]{2,63}|xn--[A-Za-z0-9-]{2,59}")
# Ce qui tient lieu d'un point dans un domaine mal tapé.
RE_FAUX_POINT = re.compile(r"[,;'`´’:]+")

VIDE = N_("empty address")
ESPACE = N_("space in the address")
SANS_AROBASE = N_("no @ sign")
PLUSIEURS_AROBASES = N_("several @ signs")
LOCALE_VIDE = N_("nothing before the @ sign")
LOCALE_LONGUE = N_("part before the @ sign longer than 64 characters")
LOCALE_INVALIDE = N_("invalid character or dot before the @ sign")
DOMAINE_VIDE = N_("nothing after the @ sign")
DOMAINE_INVALIDE = N_("invalid domain name")
DOMAINE_SANS_POINT = N_("domain without a dot")
TLD_INVALIDE = N_("invalid top-level domain")
FAUTE_DOMAINE = N_("probable typo in the domain")


def distance(a, b, limite=3):
    """La distance de Damerau-Levenshtein entre `a` et `b` (une
    transposition de deux lettres voisines compte 1), arrêtée à
    `limite`."""
    if abs(len(a) - len(b)) >= limite:
        return limite
    avant, courante = None, list(range(len(b) + 1))
    for i, ca in enumerate(a, 1):
        ligne = [i] + [0] * len(b)
        for j, cb in enumerate(b, 1):
            ligne[j] = min(
                courante[j] + 1, ligne[j - 1] + 1, courante[j - 1] + (ca != cb)
            )
            if avant is not None and j > 1 and ca == b[j - 2] and a[i - 2] == cb:
                ligne[j] = min(ligne[j], avant[j - 2] + 1)
        if min(ligne) >= limite:
            return limite
        avant, courante = courante, ligne
    return min(courante[-1], limite)


def erreur_syntaxe(adresse):
    """Le modèle de la raison qui rend `adresse` invalide, ou None."""
    if not adresse:
        return VIDE
    if any(c.isspace() for c in adresse):
        return ESPACE
    if adresse.count("@") != 1:
        return SANS_AROBASE if "@" not in adresse else PLUSIEURS_AROBASES
    locale, domaine = adresse.split("@")
    if not locale:
        return LOCALE_VIDE
    if len(locale) > 64:
        return LOCALE_LONGUE
    if not RE_LOCALE.fullmatch(locale):
        return LOCALE_INVALIDE
    if not domaine:
        return DOMAINE_VIDE
    try:
        ascii_ = domaine.encode("idna").decode("ascii")
    except UnicodeError:
        return DOMAINE_INVALIDE
    if len(ascii_) > 253:
        return DOMAINE_INVALIDE
    etiquettes = ascii_.rstrip(".").split(".")
    if len(etiquettes) < 2:
        return DOMAINE_SANS_POINT
    if not all(RE_ETIQUETTE.fullmatch(e) for e in etiquettes):
        return DOMAINE_INVALIDE
    if not RE_TLD.fullmatch(etiquettes[-1]):
        return TLD_INVALIDE
    return None


def _domaine_proche(domaine):
    """Le grand fournisseur de même extension que `domaine` dont le nom
    devant l'extension est à une lettre du sien (nom d'au moins `NOM_MIN`
    caractères), ou à deux (au moins `NOM_MIN_DEUX`) ; None sinon, et
    pour un domaine sans point."""
    if "." not in domaine:
        return None
    nom, extension = domaine.rsplit(".", 1)
    if len(nom) < NOM_MIN:
        return None
    meilleur, ecart = None, 3
    for fournisseur in FOURNISSEURS:
        nom_f, extension_f = fournisseur.rsplit(".", 1)
        if extension_f != extension:
            continue
        d = distance(nom, nom_f)
        if d < ecart:
            meilleur, ecart = fournisseur, d
    if meilleur and (ecart == 1 or (ecart == 2 and len(nom) >= NOM_MIN_DEUX)):
        return meilleur
    return None


def suggerer(adresse):
    """L'adresse corrigée d'une faute qui se corrige sans deviner qui est
    la personne, ou None : espaces, `@` doublée, faux point, points
    doublés ou en bord, extension connue mal tapée, domaine proche d'un
    grand fournisseur. La partie locale n'est jamais changée, hormis ses
    espaces et ses points de bord."""
    texte = re.sub(r"\s+", "", (adresse or "").strip().strip("<>"))
    texte = re.sub(r"@+", "@", texte)
    if texte.count("@") != 1:
        return None
    locale, domaine = texte.split("@")
    locale = locale.strip(".")
    domaine = RE_FAUX_POINT.sub(".", domaine.lower())
    domaine = re.sub(r"\.{2,}", ".", domaine).strip(".")
    domaine = FAUTES_CONNUES.get(domaine, domaine)
    if domaine in REDIRECTIONS or domaine in DOMAINES_REELS:
        return None
    if domaine not in FOURNISSEURS:
        domaine = _domaine_proche(domaine) or domaine
    corrigee = f"{locale}@{domaine}"
    if corrigee == adresse or erreur_syntaxe(corrigee):
        return None
    return corrigee


def verifier(adresse):
    """(raison, suggestion) pour `adresse` : la raison est un modèle
    anglais (syntaxe invalide, ou faute probable de domaine quand la
    syntaxe passe mais qu'une correction change le domaine) ou None ; la
    suggestion, une adresse corrigée ou None."""
    adresse = (adresse or "").strip()
    raison = erreur_syntaxe(adresse)
    suggestion = suggerer(adresse)
    if raison is None:
        domaine = adresse.split("@", 1)[1].lower()
        if suggestion and suggestion.split("@", 1)[1] != domaine:
            raison = FAUTE_DOMAINE
        else:
            suggestion = None
    return raison, suggestion
