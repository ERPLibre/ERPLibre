#!/usr/bin/env python3
# © 2026 TechnoLibre (http://www.technolibre.ca)
# License AGPL-3.0 or later (http://www.gnu.org/licenses/agpl)
"""Les certificats d'un domaine, d'après la transparence des certificats.

Interroge crt.sh pour DOMAINE et ses sous-domaines : l'API JSON en HTTPS
d'abord, puis la base PostgreSQL publique (lecture seule, compte « guest »)
quand HTTPS échoue. Le domaine visé n'est jamais contacté.

Écrit, à côté de la souche --sortie : .json (le résumé et chaque
certificat), .csv (les certificats valides) et .txt (le résumé lisible).

Codes de sortie : 0, rapports écrits ; 1, rapports écrits et au moins un
certificat valide expire dans --jours jours ; 2, arguments refusés ; 3,
aucune source n'a répondu, aucun rapport écrit ; 4, un rapport n'a pas pu
s'écrire, aucun rapport laissé.

Bibliothèque standard seule : le même fichier tourne avec le Python de
TODO et dans l'image construite depuis le Dockerfile voisin.
"""

import argparse
import collections
import csv
import datetime
import http.client
import io
import json
import os
import re
import shutil
import subprocess
import sys
import time
import urllib.error
import urllib.parse
import urllib.request

# Égale à la version de l'ImageLocale de la fiche : changer ce fichier
# sans la monter laisserait le mode conteneur sur l'image déjà construite.
VERSION = "1.0.0"
AGENT = f"erplibre-crtsh/{VERSION}"

URL = "https://crt.sh/"
# Le serveur abandonne une requête après 30 s ; la marge couvre l'envoi.
DELAI_HTTPS = 60
# Une réponse refusée (404 d'Apache, 502, 503) traduit une surcharge
# passagère : une reprise, espacée, avant de passer à PostgreSQL.
ESSAIS_HTTPS = 2
ATTENTE_HTTPS = 25

# sslmode=require chiffre sans authentifier le serveur : le certificat du
# port 5432 n'est pas tenu à jour, verify-full y échoue. Un rapport tiré de
# PostgreSQL se dit donc non authentifié. Les fichiers de libpq pointent
# vers un chemin absent : le serveur demande un certificat client, et
# celui de ~/.postgresql partirait chez lui ; un root.crt ferait de
# require un verify-ca qui échoue ; ~/.pgpass n'a rien à lui donner.
_FICHIER_ABSENT = "/nonexistent/erplibre-crtsh"
CONNEXION_PSQL = (
    "host=crt.sh port=5432 user=guest dbname=certwatch sslmode=require"
    f" sslcert={_FICHIER_ABSENT} sslkey={_FICHIER_ABSENT}"
    f" sslrootcert={_FICHIER_ABSENT} passfile={_FICHIER_ABSENT}"
    " application_name=erplibre-crtsh"
)
# L'établissement de la connexion seul prend souvent 15 à 25 s.
DELAI_CONNEXION_PSQL = "30"
DELAI_PSQL = 150
# Les variables qui détourneraient psql vers une autre base ou un autre
# compte : celles d'un poste de développement Odoo en posent souvent.
_VARIABLES_PG = re.compile(r"^PG[A-Z_]*$")

# Le plafond de lignes d'identité (un nom d'un certificat) que crt.sh
# applique lui-même, avant tout regroupement par certificat.
LIMITE = 10000

# La requête d'identité du site, réduite aux noms DNS : le filtre plein
# texte profite de l'index GIN, la borne sur l'année élague les partitions
# expirées. right() compare le suffixe sans LIKE, où « _ » et « % »
# seraient des jokers. :'domaine' est posé par psql, cité en littéral.
# IDENTITIES compte les lignes d'identité retenues sous la LIMIT : la
# somme des count(*) de chaque certificat, calculée après le GROUP BY,
# laisse la LIMIT arrêter le parcours.
_SQL = """\
WITH ci AS (
    SELECT min(sub.CERTIFICATE_ID) AS ID,
           min(sub.ISSUER_CA_ID) AS ISSUER_CA_ID,
           x509_commonName(sub.CERTIFICATE) AS COMMON_NAME,
           ARRAY(SELECT DISTINCT lower(n)
                   FROM x509_altNames(sub.CERTIFICATE, 2) n
                  ORDER BY 1) AS SAN_DNS,
           x509_notBefore(sub.CERTIFICATE) AS NOT_BEFORE,
           x509_notAfter(sub.CERTIFICATE) AS NOT_AFTER,
           encode(x509_serialNumber(sub.CERTIFICATE), 'hex') AS SERIAL_NUMBER,
           sum(count(*)) OVER () AS IDENTITIES
      FROM (SELECT cai.*
              FROM certificate_and_identities cai
             WHERE plainto_tsquery('certwatch', :'domaine')
                       @@ identities(cai.CERTIFICATE)
               AND cai.NAME_TYPE IN ('2.5.4.3', 'san:dNSName')
               AND (lower(cai.NAME_VALUE) = :'domaine'
                    OR right(lower(cai.NAME_VALUE), length(:'domaine') + 1)
                       = '.' || :'domaine')
{expires}             LIMIT {limite}) sub
     GROUP BY sub.CERTIFICATE
)
SELECT DISTINCT ON (ci.ISSUER_CA_ID, ci.SERIAL_NUMBER)
       ci.ID AS id,
       ci.ISSUER_CA_ID AS issuer_ca_id,
       ca.NAME AS issuer_name,
       ci.COMMON_NAME AS common_name,
       array_to_string(ci.SAN_DNS, ' ') AS san_dns,
       to_char(ci.NOT_BEFORE, 'YYYY-MM-DD"T"HH24:MI:SS') AS not_before,
       to_char(ci.NOT_AFTER, 'YYYY-MM-DD"T"HH24:MI:SS') AS not_after,
       ci.SERIAL_NUMBER AS serial_number,
       ci.IDENTITIES AS identity_rows
  FROM ci
  JOIN ca ON ca.ID = ci.ISSUER_CA_ID
 ORDER BY ci.ISSUER_CA_ID, ci.SERIAL_NUMBER, ci.ID;
"""
_SQL_VALIDES = """\
               AND coalesce(x509_notAfter(cai.CERTIFICATE),
                            'infinity'::timestamp)
                       >= date_trunc('year', now() AT TIME ZONE 'UTC')
               AND x509_notAfter(cai.CERTIFICATE)
                       >= now() AT TIME ZONE 'UTC'
"""

_ETIQUETTE = re.compile(r"^(?!-)[a-z0-9-]{1,63}(?<!-)$")

CODE_CONSTAT = 1
CODE_ARGUMENTS = 2
CODE_AUCUNE_SOURCE = 3
CODE_ECRITURE = 4

MESSAGES = {
    "https": {"fr": "crt.sh en HTTPS…", "en": "crt.sh over HTTPS…"},
    "https_echec": {
        "fr": "HTTPS a échoué : {raison}",
        "en": "HTTPS failed: {raison}",
    },
    "reprise": {
        "fr": "Nouvel essai dans {secondes} s.",
        "en": "Retrying in {secondes} s.",
    },
    "psql": {
        "fr": "crt.sh par PostgreSQL (port 5432)…",
        "en": "crt.sh through PostgreSQL (port 5432)…",
    },
    "psql_echec": {
        "fr": "PostgreSQL a échoué : {raison}",
        "en": "PostgreSQL failed: {raison}",
    },
    "psql_absent": {
        "fr": "psql est absent : installez le client PostgreSQL",
        "en": "psql is missing: install the PostgreSQL client",
    },
    "non_authentifie": {
        "fr": "PostgreSQL : connexion chiffrée, serveur non authentifié.",
        "en": "PostgreSQL: encrypted connection, server not authenticated.",
    },
    "ecriture": {
        "fr": "Rapport non écrit : {raison}",
        "en": "Report not written: {raison}",
    },
    "aucune": {
        "fr": "Aucune source n'a répondu : aucun rapport écrit.",
        "en": "No source answered: no report written.",
    },
    "bilan": {
        "fr": "{source} : {certificats} certificats, {noms} noms,"
        " {valides} valides, {expirent} expirent d'ici {jours} jours.",
        "en": "{source}: {certificats} certificates, {noms} names,"
        " {valides} valid, {expirent} expire within {jours} days.",
    },
    "limite": {
        "fr": "crt.sh plafonne la recherche à {limite} lignes : la liste"
        " peut être incomplète.",
        "en": "crt.sh caps the search at {limite} rows: the list may be"
        " incomplete.",
    },
    "titre": {
        "fr": "crt.sh — transparence des certificats pour {domaine}",
        "en": "crt.sh — certificate transparency for {domaine}",
    },
    "entete": {
        "fr": "Source : {source} ; interrogé le {date} (UTC) ; {portee}.",
        "en": "Source: {source}; queried on {date} (UTC); {portee}.",
    },
    "portee_valides": {
        "fr": "certificats non expirés seulement",
        "en": "unexpired certificates only",
    },
    "portee_historique": {
        "fr": "tout l'historique, certificats expirés compris",
        "en": "full history, expired certificates included",
    },
    "section_expire": {
        "fr": "Expirent d'ici {jours} jours ({n})",
        "en": "Expiring within {jours} days ({n})",
    },
    "section_noms": {
        "fr": "Sous-domaines uniques ({n})",
        "en": "Unique subdomains ({n})",
    },
    "section_valides": {
        "fr": "Certificats valides ({n})",
        "en": "Valid certificates ({n})",
    },
    "section_emetteurs": {
        "fr": "Certificats valides par émetteur",
        "en": "Valid certificates per issuer",
    },
    "aucun": {"fr": "(aucun)", "en": "(none)"},
    "jours_restants": {"fr": "{n} j", "en": "{n} d"},
    "limites": {
        "fr": "Les journaux CT sont indexés avec retard et la révocation"
        " n'est pas vérifiée : un certificat listé valide peut être"
        " révoqué.",
        "en": "CT logs are indexed with a delay and revocation is not"
        " checked: a certificate listed as valid may be revoked.",
    },
}


class EchecSource(Exception):
    """Une source qui n'a pas rendu de résultat exploitable."""


def dire(cle, langue, **valeurs):
    """Le message `cle` dans `langue` (anglais à défaut), formaté."""
    textes = MESSAGES[cle]
    texte = textes.get(langue, textes["en"])
    return texte.format(**valeurs) if valeurs else texte


# ----------------------------------------------------------------------
# Les noms


def valider_domaine(texte):
    """Le domaine en minuscules, sans point final, ou None.

    Les étiquettes sont celles d'un nom DNS en ASCII : rien qui puisse
    passer pour une option de psql ni sortir d'un littéral SQL. Une seule
    étiquette est refusée : crt.sh n'a rien à dire d'un nom sans point.
    """
    domaine = (texte or "").strip().lower().rstrip(".")
    if not domaine or len(domaine) > 253 or "." not in domaine:
        return None
    if all(_ETIQUETTE.match(e) for e in domaine.split(".")):
        return domaine
    return None


def nom_couvert(nom, domaine):
    """`nom` normalisé s'il est `domaine` ou l'un de ses sous-domaines,
    joker « *. » compris ; None sinon.

    crt.sh rend aussi des noms qui CONTIENNENT le domaine
    (m.exempletest.test pour exemple.test), une adresse de courriel ou le
    nom d'une autorité : seul le suffixe exact, après un point, compte.
    """
    nom = (nom or "").strip().lower().rstrip(".")
    if not (nom == domaine or nom.endswith("." + domaine)):
        return None
    reste = nom[2:] if nom.startswith("*.") else nom
    if all(_ETIQUETTE.match(e) for e in reste.split(".")):
        return nom
    return None


def noms_couverts(noms, domaine):
    """Les noms de `noms` couverts par `domaine`, triés, sans doublon."""
    return sorted(
        {n for n in (nom_couvert(x, domaine) for x in noms) if n is not None}
    )


# ----------------------------------------------------------------------
# HTTPS


def url_https(domaine, historique):
    """L'URL de l'API JSON ; une recherche d'identité couvre déjà les
    sous-domaines."""
    parametres = {"q": domaine, "output": "json"}
    if not historique:
        parametres["exclude"] = "expired"
    return URL + "?" + urllib.parse.urlencode(parametres)


def lire_https(domaine, historique, ouvrir=urllib.request.urlopen):
    """Les lignes JSON de crt.sh ; lève EchecSource sinon.

    Seule une réponse 200 en application/json est admise : une base
    surchargée se traduit par la page 404 d'Apache, un 502 ou un 503, et
    une erreur de paramètre par un 200 en HTML.
    """
    requete = urllib.request.Request(
        url_https(domaine, historique),
        headers={"User-Agent": AGENT, "Accept": "application/json"},
    )
    try:
        with ouvrir(requete, timeout=DELAI_HTTPS) as reponse:
            statut = getattr(reponse, "status", 200)
            genre = reponse.headers.get("Content-Type", "")
            corps = reponse.read()
    except urllib.error.HTTPError as err:
        raise EchecSource(f"HTTP {err.code}") from err
    except (
        urllib.error.URLError,
        OSError,
        http.client.HTTPException,
    ) as err:
        # Une réponse coupée en route (IncompleteRead) ou une ligne d'état
        # illisible relève de HTTPException, hors d'OSError ; son texte
        # peut être vide, d'où le nom de la classe.
        raison = str(getattr(err, "reason", err)) or type(err).__name__
        raise EchecSource(raison) from err
    if statut != 200:
        raise EchecSource(f"HTTP {statut}")
    if not genre.lower().startswith("application/json"):
        raise EchecSource(f"HTTP {statut}, {genre or 'no Content-Type'}")
    try:
        lignes = json.loads(corps.decode("utf-8"))
    except (UnicodeDecodeError, ValueError) as err:
        raise EchecSource(f"JSON: {err}") from err
    if not isinstance(lignes, list):
        raise EchecSource("JSON: not a list")
    return lignes


def identites_https(lignes):
    """Les lignes d'identité que couvrent les lignes JSON : result_count
    par certificat, une à défaut."""
    total = 0
    for ligne in lignes:
        if isinstance(ligne, dict):
            try:
                total += max(int(ligne.get("result_count") or 1), 1)
            except (TypeError, ValueError):
                total += 1
    return total


def identites_psql(lignes):
    """Les lignes d'identité retenues sous la LIMIT, que la requête
    répète sur chaque ligne ; 0 sans ligne."""
    try:
        return int(lignes[0]["identity_rows"]) if lignes else 0
    except (KeyError, TypeError, ValueError):
        return len(lignes)


def certificats_https(lignes, domaine):
    """Les certificats normalisés depuis les lignes JSON.

    `name_value` porte les seules identités trouvées, une par ligne.
    """
    certificats = []
    for ligne in lignes:
        if not isinstance(ligne, dict):
            continue
        noms = [ligne.get("common_name") or ""]
        noms += str(ligne.get("name_value") or "").splitlines()
        certificats.append(
            _certificat(
                ligne.get("id"),
                ligne.get("issuer_ca_id"),
                ligne.get("issuer_name"),
                ligne.get("common_name"),
                noms_couverts(noms, domaine),
                ligne.get("not_before"),
                ligne.get("not_after"),
                ligne.get("serial_number"),
            )
        )
    return certificats


# ----------------------------------------------------------------------
# PostgreSQL


def sql(historique):
    """La requête, avec ou sans le filtre des certificats expirés."""
    return _SQL.format(
        expires="" if historique else _SQL_VALIDES, limite=LIMITE
    )


def environnement_psql(environ=None):
    """L'environnement de psql : sans aucune variable PG*, délai de
    connexion posé."""
    environ = os.environ if environ is None else environ
    propre = {k: v for k, v in environ.items() if not _VARIABLES_PG.match(k)}
    propre["PGCONNECT_TIMEOUT"] = DELAI_CONNEXION_PSQL
    return propre


def commande_psql(psql, domaine):
    """psql sans ~/.psqlrc (-X), sans invite de mot de passe (-w), en CSV ;
    la requête arrive par l'entrée standard."""
    return [
        psql,
        "-X",
        "-w",
        "-q",
        "--csv",
        "-v",
        "ON_ERROR_STOP=1",
        "-v",
        f"domaine={domaine}",
        "-d",
        CONNEXION_PSQL,
        "-f",
        "-",
    ]


def lire_psql(domaine, historique, psql=None, executer=subprocess.run):
    """Les lignes CSV de la base publique ; lève EchecSource sinon."""
    psql = psql if psql is not None else shutil.which("psql")
    if not psql:
        raise EchecSource("psql")
    try:
        fini = executer(
            commande_psql(psql, domaine),
            input=sql(historique),
            capture_output=True,
            text=True,
            env=environnement_psql(),
            timeout=DELAI_PSQL,
        )
    except subprocess.TimeoutExpired as err:
        raise EchecSource(f"timeout {DELAI_PSQL} s") from err
    except OSError as err:
        raise EchecSource(str(err)) from err
    if fini.returncode:
        erreur = (fini.stderr or "").strip().splitlines()
        raise EchecSource(erreur[-1] if erreur else f"code {fini.returncode}")
    return list(csv.DictReader(io.StringIO(fini.stdout)))


def certificats_psql(lignes, domaine):
    """Les certificats normalisés depuis les lignes CSV ; `san_dns` porte
    TOUS les noms DNS du certificat, filtrés ici."""
    return [
        _certificat(
            ligne.get("id"),
            ligne.get("issuer_ca_id"),
            ligne.get("issuer_name"),
            ligne.get("common_name"),
            noms_couverts(
                [ligne.get("common_name") or ""]
                + (ligne.get("san_dns") or "").split(),
                domaine,
            ),
            ligne.get("not_before"),
            ligne.get("not_after"),
            ligne.get("serial_number"),
        )
        for ligne in lignes
    ]


# ----------------------------------------------------------------------
# L'analyse


def _entier(valeur):
    try:
        return int(valeur)
    except (TypeError, ValueError):
        return None


def _date(texte):
    """Une date ISO de crt.sh (UTC, sans fuseau), naïve ; None sinon."""
    try:
        date = datetime.datetime.fromisoformat(str(texte))
    except ValueError:
        return None
    if date.tzinfo is not None:
        date = date.astimezone(datetime.timezone.utc).replace(tzinfo=None)
    return date


def _certificat(
    ident,
    emetteur_id,
    emetteur,
    nom_commun,
    noms,
    debut,
    fin,
    serie,
):
    return {
        "id": _entier(ident),
        "issuer_ca_id": _entier(emetteur_id),
        "issuer_name": str(emetteur or ""),
        "common_name": str(nom_commun or ""),
        "names": list(noms),
        "not_before": str(debut or ""),
        "not_after": str(fin or ""),
        "serial_number": str(serie or "").lower(),
    }


def dedoublonner(certificats):
    """Un certificat par (émetteur, numéro de série) : le précertificat et
    le certificat final n'en font qu'un. Le plus petit identifiant reste,
    les noms s'unissent. Une ligne sans série garde son identifiant pour
    clé."""
    uniques = {}
    for cert in certificats:
        if cert["serial_number"]:
            cle = (cert["issuer_ca_id"], cert["serial_number"])
        else:
            cle = ("id", cert["id"])
        deja = uniques.get(cle)
        if deja is None:
            uniques[cle] = dict(cert, names=list(cert["names"]))
            continue
        deja["names"] = sorted(set(deja["names"]) | set(cert["names"]))
        if cert["id"] is not None and (
            deja["id"] is None or cert["id"] < deja["id"]
        ):
            deja["id"] = cert["id"]
    return list(uniques.values())


def analyser(certificats, maintenant, jours):
    """Le résumé : noms uniques, certificats valides triés par échéance,
    ceux qui expirent d'ici `jours` jours, décompte par émetteur.

    Valide : not_before <= maintenant < not_after, en UTC. Un certificat
    sans nom couvert (une autorité intermédiaire qui cite le domaine) ne
    compte nulle part.
    """
    retenus = [c for c in dedoublonner(certificats) if c["names"]]
    limite = maintenant + datetime.timedelta(days=jours)
    valides = []
    for cert in retenus:
        debut, fin = _date(cert["not_before"]), _date(cert["not_after"])
        if debut is None or fin is None or not debut <= maintenant < fin:
            continue
        restant = (fin - maintenant).total_seconds() / 86400
        valides.append(dict(cert, days_left=int(restant)))
    valides.sort(key=lambda c: (c["not_after"], c["id"] or 0))
    expirent = [c for c in valides if _date(c["not_after"]) <= limite]
    emetteurs = collections.Counter(c["issuer_name"] for c in valides)
    noms = sorted({n for c in retenus for n in c["names"]})
    return {
        "names": noms,
        "valid": valides,
        "expiring": expirent,
        "issuers": sorted(emetteurs.items(), key=lambda e: (-e[1], e[0])),
        "certificates": sorted(retenus, key=lambda c: c["id"] or 0),
    }


# ----------------------------------------------------------------------
# Les rapports


def _ecrire(chemin, texte):
    """Écrit `texte` en 0600 : les rapports restent ceux du compte."""
    fd = os.open(chemin, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8", newline="") as fichier:
        fichier.write(texte)


def lien(cert):
    return f"{URL}?id={cert['id']}" if cert["id"] is not None else ""


def rendre_csv(resume):
    sortie = io.StringIO()
    ecrivain = csv.writer(sortie, lineterminator="\n")
    ecrivain.writerow(
        [
            "id",
            "issuer_name",
            "common_name",
            "names",
            "not_before",
            "not_after",
            "days_left",
            "serial_number",
            "url",
        ]
    )
    for cert in resume["valid"]:
        ecrivain.writerow(
            [
                cert["id"],
                cert["issuer_name"],
                cert["common_name"],
                " ".join(cert["names"]),
                cert["not_before"],
                cert["not_after"],
                cert["days_left"],
                cert["serial_number"],
                lien(cert),
            ]
        )
    return sortie.getvalue()


def rendre_texte(resume, meta, langue):
    """Le résumé lisible : expirations en tête, puis noms, certificats
    valides et émetteurs."""
    lignes = [
        dire("titre", langue, domaine=meta["domain"]),
        dire(
            "entete",
            langue,
            source=meta["source"],
            date=meta["queried_at"],
            portee=dire(
                "portee_historique" if meta["history"] else "portee_valides",
                langue,
            ),
        ),
    ]
    if not meta["authenticated"]:
        lignes.append(dire("non_authentifie", langue))
    if meta["capped"]:
        lignes.append(dire("limite", langue, limite=LIMITE))

    def section(titre, contenu):
        lignes.extend(["", titre, "-" * len(titre)])
        lignes.extend(contenu or [dire("aucun", langue)])

    def ligne_cert(cert):
        reste = dire("jours_restants", langue, n=cert["days_left"])
        return (
            f"{cert['not_after']}  {reste:>6}  {cert['common_name']}"
            f"  [{cert['issuer_name']}]  {lien(cert)}"
        )

    section(
        dire(
            "section_expire",
            langue,
            jours=meta["days"],
            n=len(resume["expiring"]),
        ),
        [ligne_cert(c) for c in resume["expiring"]],
    )
    section(
        dire("section_noms", langue, n=len(resume["names"])),
        resume["names"],
    )
    section(
        dire("section_valides", langue, n=len(resume["valid"])),
        [ligne_cert(c) for c in resume["valid"]],
    )
    section(
        dire("section_emetteurs", langue),
        [f"{n:>5}  {nom}" for nom, n in resume["issuers"]],
    )
    lignes.extend(["", dire("limites", langue)])
    return "\n".join(lignes) + "\n"


def rendre_json(resume, meta):
    return (
        json.dumps(
            {
                **meta,
                "names": resume["names"],
                "expiring": [c["id"] for c in resume["expiring"]],
                "issuers": [
                    {"issuer_name": nom, "valid": n}
                    for nom, n in resume["issuers"]
                ],
                "valid": resume["valid"],
                "certificates": resume["certificates"],
            },
            ensure_ascii=False,
            indent=2,
        )
        + "\n"
    )


EXTENSIONS = (".json", ".csv", ".txt")


def ecrire_rapports(souche, resume, meta, langue):
    """Écrit .json, .csv et .txt ; rend leurs chemins.

    Tout ou rien : quand une écriture échoue, ceux déjà écrits sont
    retirés et l'OSError remonte. Un rapport partiel, avec le code 1,
    passerait pour une analyse complète qui signale des échéances.
    """
    chemins = []
    try:
        for extension, texte in zip(
            EXTENSIONS,
            (
                rendre_json(resume, meta),
                rendre_csv(resume),
                rendre_texte(resume, meta, langue),
            ),
        ):
            _ecrire(souche + extension, texte)
            chemins.append(souche + extension)
    except OSError:
        for chemin in chemins:
            try:
                os.remove(chemin)
            except OSError:
                pass
        raise
    return chemins


# ----------------------------------------------------------------------
# Le lancement


def interroger(
    domaine,
    historique,
    source,
    langue,
    attendre=time.sleep,
    lire_https=lire_https,
    lire_psql=lire_psql,
):
    """(nom de la source, certificats, lignes d'identité) de la première
    source qui répond ; lève EchecSource quand aucune ne répond."""
    if source in ("auto", "https"):
        for essai in range(1, ESSAIS_HTTPS + 1):
            print(dire("https", langue), flush=True)
            try:
                lignes = lire_https(domaine, historique)
            except EchecSource as err:
                print(dire("https_echec", langue, raison=err), flush=True)
                if essai < ESSAIS_HTTPS:
                    print(
                        dire("reprise", langue, secondes=ATTENTE_HTTPS),
                        flush=True,
                    )
                    attendre(ATTENTE_HTTPS)
                continue
            return (
                "https",
                certificats_https(lignes, domaine),
                identites_https(lignes),
            )
    if source in ("auto", "postgresql"):
        print(dire("psql", langue), flush=True)
        print(dire("non_authentifie", langue), flush=True)
        try:
            lignes = lire_psql(domaine, historique)
        except EchecSource as err:
            raison = dire("psql_absent", langue) if str(err) == "psql" else err
            print(dire("psql_echec", langue, raison=raison), flush=True)
        else:
            return (
                "postgresql",
                certificats_psql(lignes, domaine),
                identites_psql(lignes),
            )
    raise EchecSource("no source")


def analyser_arguments(argv):
    parseur = argparse.ArgumentParser(
        description="crt.sh: certificates of a domain and its subdomains"
    )
    parseur.add_argument("domaine")
    parseur.add_argument("--sortie", required=True, help="report stem")
    parseur.add_argument("--jours", type=int, default=30)
    parseur.add_argument("--historique", action="store_true")
    parseur.add_argument(
        "--source", choices=("auto", "https", "postgresql"), default="auto"
    )
    parseur.add_argument("--langue", default="en")
    parseur.add_argument("--version", action="version", version=VERSION)
    return parseur.parse_args(argv)


def principal(argv=None, maintenant=None, **sources):
    arguments = analyser_arguments(argv)
    langue = arguments.langue
    domaine = valider_domaine(arguments.domaine)
    if not domaine or not 1 <= arguments.jours <= 3650:
        print(f"invalid domain or days: {arguments.domaine}", file=sys.stderr)
        return CODE_ARGUMENTS
    maintenant = maintenant or datetime.datetime.now(
        datetime.timezone.utc
    ).replace(tzinfo=None, microsecond=0)
    try:
        source, certificats, identites = interroger(
            domaine, arguments.historique, arguments.source, langue, **sources
        )
    except EchecSource:
        print(dire("aucune", langue), flush=True)
        return CODE_AUCUNE_SOURCE
    resume = analyser(certificats, maintenant, arguments.jours)
    meta = {
        "tool": AGENT,
        "domain": domaine,
        "source": source,
        "queried_at": maintenant.isoformat(),
        "history": arguments.historique,
        "days": arguments.jours,
        "authenticated": source == "https",
        "identity_rows": identites,
        "capped": identites >= LIMITE,
    }
    try:
        chemins = ecrire_rapports(arguments.sortie, resume, meta, langue)
    except OSError as err:
        print(dire("ecriture", langue, raison=err), file=sys.stderr)
        return CODE_ECRITURE
    for chemin in chemins:
        print(chemin)
    print(
        dire(
            "bilan",
            langue,
            source=source,
            certificats=len(resume["certificates"]),
            noms=len(resume["names"]),
            valides=len(resume["valid"]),
            expirent=len(resume["expiring"]),
            jours=arguments.jours,
        )
    )
    if meta["capped"]:
        print(dire("limite", langue, limite=LIMITE))
    return CODE_CONSTAT if resume["expiring"] else 0


if __name__ == "__main__":
    sys.exit(principal())
