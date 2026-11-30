#!/usr/bin/env python3
# © 2026 TechnoLibre (http://www.technolibre.ca)
# License AGPL-3.0 or later (http://www.gnu.org/licenses/agpl)
"""Catégorie « Analyse générale » : le bilan d'un domaine et de son TLS.

Ports par défaut : 3000 à 3099 (PLAGES_PORTS["generale"]).

web-check et testssl.sh gardent leurs menus sur mesure (`menu`) : leurs
fiches les placent au menu généré et dans les contrôles du registre.

SSLyze et WhatWeb passent par le menu générique « cli » :

- SSLyze ouvre des poignées de main TLS sur le port visé, sans requête
  HTTP. Son verdict de conformité TLSRef ne s'écrit que sur sa sortie
  standard, que le moteur garde en <souche>.txt (sortie_standard) tout en
  l'affichant ; le rapport JSON porte les protocoles, les suites, le
  certificat et les vulnérabilités, que `_sslyze_apres` résume. Son code 1
  dit un constat (codes_constat), que le résumé précise ;
- WhatWeb identifie les technologies d'un site au niveau d'agression 1 :
  une requête GET par cible, plus ses redirections. Les niveaux 3 et 4
  multiplient les requêtes : ils ne sont pas proposés, la fiche n'étant pas
  intrusive. Le mode « source » clone le commit épinglé et pose ses gems
  dans un GEM_HOME privé, sans bundler : l'outil tourne depuis reports/,
  où bundler ne trouverait pas le Gemfile du clone, et ce Gemfile omet
  getoptlong et resolv-replace, sortis des gems par défaut depuis
  Ruby 3.4.
"""

import json

from script.todo import external_tools as et
from script.todo.external_tools_spec import (
    Conteneur,
    Git,
    ImageLocale,
    Outil,
    Paquet,
    Port,
    Question,
    Service,
    Texte,
    Venv,
    Version,
    tr,
)
from script.todo.todo_i18n import get_lang

# Les lignes que les résumés affichent au plus : le reste est dans le
# rapport.
LIGNES_MAX = 20
# Les technologies citées par ligne d'un résumé de WhatWeb, et les
# caractères gardés du détail de chacune.
TECHNOLOGIES_MAX = 12
DETAIL_MAX = 40
# Les caractères gardés d'une raison d'échec (validation, connexion).
RAISON_MAX = 100

# Les mots des résumés, dans la langue du CLI (_dire).
CERTIFICAT = Texte(en="certificate: {etat}", fr="certificat : {etat}")
VULNERABLE = Texte(en="vulnerable: {noms}", fr="vulnérable : {noms}")
NON_CONFORME = Texte(
    en=(
        "code 1: not compliant with the TLSRef « {config} » configuration"
        " (verdict in the .txt report)"
    ),
    fr=(
        "code 1 : non conforme à la configuration TLSRef « {config} »"
        " (verdict dans le rapport .txt)"
    ),
)
INCOMPLET = Texte(
    en="incomplete scan: {noms}", fr="balayage incomplet : {noms}"
)
NON_VERIFIE = Texte(
    en=(
        "code 1: TLSRef compliance not checked on {nombre} server(s),"
        " scan incomplete (see the .txt report)"
    ),
    fr=(
        "code 1 : conformité TLSRef non vérifiée sur {nombre} serveur(s),"
        " balayage incomplet (voir le rapport .txt)"
    ),
)


def _dire(texte):
    """`texte` dans la langue courante du CLI."""
    return tr(texte, get_lang())


WEB_CHECK = Outil(
    cle="web_check",
    libelle="web-check",
    icone="🔎",
    resume=Texte(
        en="Domain overview (DNS, TLS, headers, ports...)",
        fr="Bilan d'un domaine (DNS, TLS, en-têtes, ports…)",
    ),
    categorie="generale",
    rang=10,
    genre="service",
    licence="MIT",
    service=Service(
        projet="erplibre_web_check",
        images=(et.IMAGE_WEB_CHECK,),
        bind="WEB_CHECK_BIND",
        ports=(
            Port("WEB_CHECK_PORT", 3000, "Host port of the web interface"),
        ),
        port_web="WEB_CHECK_PORT",
        sonde="/healthz",
        delai_pret=180,
    ),
    menu="_ext_menu_web_check",
    depot="https://github.com/Lissy93/web-check",
)

TESTSSL = Outil(
    cle="testssl",
    libelle="testssl.sh",
    icone="🔐",
    resume=Texte(
        en="TLS/SSL configuration of a server",
        fr="Configuration TLS/SSL d'un serveur",
    ),
    categorie="generale",
    rang=20,
    genre="cli",
    licence="GPL-2.0-only",
    cible="tls",
    modes=(
        Paquet(
            binaires=et.TESTSSL_BINAIRES,
            commun=et.TESTSSL_PAQUETS,
            par_famille=et.TESTSSL_PAQUETS_FAMILLE,
            darwin="brew install testssl",
        ),
        Git(
            depot=et.TESTSSL_DEPOT,
            reference=et.TESTSSL_BRANCHE,
            executable="testssl.sh",
        ),
        Conteneur(image=et.IMAGE_TESTSSL),
    ),
    rapports=(".json", ".html"),
    menu="_ext_menu_testssl",
    depot="https://github.com/testssl/testssl.sh",
)


# ----------------------------------------------------------------------
# SSLyze

SSLYZE_VERSION = "7.0.0"
IMAGE_SSLYZE = f"docker.io/nablac0d3/sslyze:{SSLYZE_VERSION}"
# Les configurations TLSRef que --tls_config accepte depuis la 7.0 ;
# « disable » coupe le contrôle de conformité.
SSLYZE_CONFIGURATIONS = ("intermediate", "modern", "disable")
# Les commandes de balayage des protocoles, dans l'ordre d'affichage.
SSLYZE_PROTOCOLES = (
    ("ssl_2_0_cipher_suites", "SSL 2.0"),
    ("ssl_3_0_cipher_suites", "SSL 3.0"),
    ("tls_1_0_cipher_suites", "TLS 1.0"),
    ("tls_1_1_cipher_suites", "TLS 1.1"),
    ("tls_1_2_cipher_suites", "TLS 1.2"),
    ("tls_1_3_cipher_suites", "TLS 1.3"),
)
# Les protocoles qu'un serveur ne devrait plus accepter.
SSLYZE_PROTOCOLES_OBSOLETES = frozenset(
    {"SSL 2.0", "SSL 3.0", "TLS 1.0", "TLS 1.1"}
)
# Les commandes que le contrôle de conformité TLSRef exige terminées
# (SCAN_COMMANDS_NEEDED_BY_TLS_CONFIG_CHECKER de SSLyze) : qu'une seule
# échoue, et SSLyze rend 1 sans juger le serveur.
SSLYZE_COMMANDES_CONFORMITE = (
    *(commande for commande, _ in SSLYZE_PROTOCOLES),
    "heartbleed",
    "robot",
    "openssl_ccs_injection",
    "tls_fallback_scsv",
    "tls_compression",
    "session_renegotiation",
    "certificate_info",
    "supported_groups",
    "tls_extended_master_secret",
    "encrypted_client_hello",
)
# Les vulnérabilités lues dans le rapport : (commande, champ, libellé).
# Le champ vaut True quand le serveur est vulnérable.
SSLYZE_VULNERABILITES = (
    ("heartbleed", "is_vulnerable_to_heartbleed", "Heartbleed"),
    ("openssl_ccs_injection", "is_vulnerable_to_ccs_injection", "CCS"),
    ("tls_compression", "supports_compression", "CRIME"),
)


def _sslyze_arguments(ctx):
    """Le rapport JSON vers ctx.sortie(".json"), la configuration TLSRef
    choisie, la connexion lente sur demande, puis la cible « hôte:port »
    (une adresse IPv6 entre crochets, que SSLyze lit)."""
    args = [
        f"--json_out={ctx.sortie('.json')}",
        f"--tls_config={ctx.options['tls_config']}",
    ]
    if ctx.options.get("lent"):
        args.append("--slow_connection")
    return args + [ctx.cible], {}


def _resultat(scan, commande):
    """Le `result` d'une commande de balayage terminée, sinon None."""
    entree = scan.get(commande) or {}
    if entree.get("status") != "COMPLETED":
        return None
    return entree.get("result") or None


def _sslyze_certificat(scan):
    """« certificat : ✓ » quand chaque magasin de confiance valide la
    chaîne (nom d'hôte compris), sinon les magasins qui la refusent et la
    première raison ; None sans résultat."""
    resultat = _resultat(scan, "certificate_info")
    if not resultat:
        return None
    validations = [
        v
        for d in resultat.get("certificate_deployments") or []
        for v in d.get("path_validation_results") or []
    ]
    refus = [v for v in validations if not v.get("was_validation_successful")]
    if not validations:
        etat = "?"
    elif refus:
        magasins = sorted(
            {(v.get("trust_store") or {}).get("name", "?") for v in refus}
        )
        etat = "✗ " + ", ".join(magasins)
        raison = next(
            (
                v.get("validation_error")
                for v in refus
                if v.get("validation_error")
            ),
            None,
        )
        if raison:
            etat += f" ({_couper(str(raison))})"
    else:
        etat = "✓"
    return _dire(CERTIFICAT).format(etat=etat)


def _couper(texte, longueur=RAISON_MAX):
    """`texte` sur une ligne, coupé à `longueur` caractères."""
    texte = " ".join(texte.split())
    return texte if len(texte) <= longueur else texte[: longueur - 1] + "…"


def _erreur_connexion(serveur):
    """La raison d'un serveur injoignable : la dernière ligne de la trace
    que le rapport garde, après sa flèche « -> » quand elle en porte une ;
    à défaut, l'état de connectivité."""
    trace = serveur.get("connectivity_error_trace")
    lignes = [ligne for ligne in str(trace or "").splitlines() if ligne]
    if not lignes:
        return serveur.get("connectivity_status") or "?"
    return _couper(lignes[-1].rsplit("-> ", 1)[-1].strip(' ".'))


def _statut(scan, commande):
    """L'état d'une commande de balayage : COMPLETED, ERROR,
    NOT_SCHEDULED, ou None quand le rapport ne la porte pas."""
    entree = scan.get(commande)
    return entree.get("status") if isinstance(entree, dict) else None


def _a_echoue(scan, commande):
    """La commande a-t-elle été lancée sans se terminer ? Son résultat est
    alors inconnu, ni accepté ni refusé."""
    return _statut(scan, commande) not in (None, "COMPLETED", "NOT_SCHEDULED")


def _protocole_accepte(scan, commande):
    """Le protocole de la commande est-il accepté par le serveur ?"""
    resultat = _resultat(scan, commande) or {}
    if "is_tls_version_supported" in resultat:
        return bool(resultat["is_tls_version_supported"])
    return bool(resultat.get("accepted_cipher_suites"))


def _protocole(scan, commande, libelle):
    """Le libellé d'un protocole accepté (⚠ s'il est obsolète), suivi de
    « ? » quand sa commande a échoué ; None s'il est refusé ou non
    balayé."""
    if _a_echoue(scan, commande):
        return f"{libelle} ?"
    if not _protocole_accepte(scan, commande):
        return None
    return libelle + (" ⚠" if libelle in SSLYZE_PROTOCOLES_OBSOLETES else "")


def _conformite_jugee(serveur):
    """SSLyze a-t-il pu juger la conformité TLSRef du serveur ? Il faut
    le serveur joint, son balayage terminé, et chacune des
    SSLYZE_COMMANDES_CONFORMITE terminée ; sinon SSLyze rend 1 sans
    verdict de conformité."""
    if serveur.get("connectivity_status") != "COMPLETED":
        return False
    if serveur.get("scan_status", "COMPLETED") != "COMPLETED":
        return False
    scan = serveur.get("scan_result") or {}
    return all(
        _statut(scan, commande) == "COMPLETED"
        for commande in SSLYZE_COMMANDES_CONFORMITE
    )


def _sslyze_serveur(serveur):
    """Les lignes du résumé d'un serveur du rapport."""
    lieu = serveur.get("server_location") or {}
    nom = f"{lieu.get('hostname', '?')}:{lieu.get('port', '?')}"
    if serveur.get("connectivity_status") != "COMPLETED":
        return [f"{nom} — ✗ {_erreur_connexion(serveur)}"]
    scan = serveur.get("scan_result") or {}
    acceptes = [
        texte
        for commande, libelle in SSLYZE_PROTOCOLES
        if (texte := _protocole(scan, commande, libelle))
    ]
    lignes = [f"{nom} — {', '.join(acceptes) or '?'}"]
    echecs = [commande for commande in scan if _a_echoue(scan, commande)]
    if echecs:
        noms = ", ".join(echecs)
        lignes.append(f"  ? {_dire(INCOMPLET).format(noms=noms)}")
    certificat = _sslyze_certificat(scan)
    if certificat:
        lignes.append(f"  {certificat}")
    vulnerable = [
        libelle
        for commande, champ, libelle in SSLYZE_VULNERABILITES
        if (_resultat(scan, commande) or {}).get(champ) is True
    ]
    robot = (_resultat(scan, "robot") or {}).get("robot_result", "")
    if robot.startswith("VULNERABLE"):
        vulnerable.append("ROBOT")
    if vulnerable:
        noms = ", ".join(vulnerable)
        lignes.append(f"  ⚠ {_dire(VULNERABLE).format(noms=noms)}")
    return lignes


def _sslyze_apres(ctx, code):
    """Le résumé du rapport JSON : protocoles acceptés (⚠ les obsolètes,
    « ? » ceux dont la commande a échoué), commandes en échec, validation
    du certificat, vulnérabilités ; [] sans rapport lisible.

    SSLyze rend 1 dans deux cas que seule sa sortie standard distingue : un
    serveur n'atteint pas la configuration TLSRef choisie, ou un serveur
    n'a pas pu être jugé (injoignable, ou une commande qu'exige le
    contrôle a échoué). La dernière ligne dit lequel : NON_CONFORME quand
    chaque serveur a pu être jugé, NON_VERIFIE sinon, avec leur nombre.
    """
    try:
        with open(ctx.souche + ".json", encoding="utf-8") as fichier:
            rapport = json.load(fichier)
        serveurs = rapport["server_scan_results"]
        lignes = [
            ligne for serveur in serveurs for ligne in _sslyze_serveur(serveur)
        ]
        non_juges = sum(not _conformite_jugee(s) for s in serveurs)
        lignes += [
            f"✗ {invalide.get('server_string', '?')}:"
            f" {invalide.get('error_message', '?')}"
            for invalide in rapport.get("invalid_server_strings") or []
        ]
    except (OSError, ValueError, KeyError, TypeError, AttributeError):
        return []
    lignes = lignes[:LIGNES_MAX]
    if code == 1 and ctx.options.get("tls_config") != "disable":
        if non_juges:
            verdict = _dire(NON_VERIFIE).format(nombre=non_juges)
        else:
            verdict = _dire(NON_CONFORME).format(
                config=ctx.options.get("tls_config")
            )
        lignes.append(verdict)
    return lignes


SSLYZE = Outil(
    cle="sslyze",
    libelle="SSLyze",
    icone="🔏",
    resume=Texte(
        en="TLS scanner and TLSRef compliance (handshakes only)",
        fr="Analyse TLS et conformité TLSRef (poignées de main seulement)",
    ),
    categorie="generale",
    rang=30,
    genre="cli",
    licence="AGPL-3.0-only",
    cible="tls",
    modes=(
        Venv(
            exigences=(f"sslyze=={SSLYZE_VERSION}",),
            executable="sslyze",
            python_min=(3, 11),
            binaires_seuls=True,
        ),
        Conteneur(image=IMAGE_SSLYZE),
    ),
    # SSLyze n'a pas de --version : l'aide l'annonce en tête. Le minimum
    # tient à --tls_config, apparu en 7.0.
    version=Version(
        ("--help",), r"SSLyze version (\d+)\.(\d+)\.(\d+)", (7, 0, 0)
    ),
    options=(
        Question(
            "tls_config",
            Texte(
                en="TLSRef configuration to check against",
                fr="Configuration TLSRef de référence",
            ),
            "choix",
            "intermediate",
            choix=SSLYZE_CONFIGURATIONS,
        ),
        Question(
            "lent",
            Texte(
                en="Slow connection (fewer simultaneous handshakes)",
                fr="Connexion lente (moins de poignées de main simultanées)",
            ),
            "bool",
            False,
        ),
    ),
    arguments=_sslyze_arguments,
    apres=_sslyze_apres,
    rapports=(".json", ".txt"),
    codes_constat=(1,),
    sortie_standard=".txt",
    note=Texte(
        en=(
            "Opens many TLS handshakes on the port, no HTTP request. Code 1"
            " means not compliant with the chosen TLSRef configuration, or"
            " an incomplete scan: the summary says which."
        ),
        fr=(
            "Ouvre de nombreuses poignées de main TLS sur le port, sans"
            " requête HTTP. Le code 1 signifie non conforme à la"
            " configuration TLSRef choisie, ou un balayage incomplet : le"
            " résumé dit lequel."
        ),
    ),
    depot="https://github.com/nabla-c0d3/sslyze",
)


# ----------------------------------------------------------------------
# WhatWeb

WHATWEB_VERSION = "0.6.4"
# Le commit de l'étiquette v0.6.4 : le mode source le récupère par son
# identifiant, qu'une étiquette déplacée ne change pas, et le Dockerfile de
# l'image locale vérifie l'étiquette contre lui (ARG WHATWEB_COMMIT).
WHATWEB_COMMIT = "d279d93042d034f3fd29d5a893d44ccc0595d3f8"
WHATWEB_DEPOT = "https://github.com/urbanadventurer/WhatWeb"
# Le GEM_HOME privé du mode « source », hors du clone : effacer le clone
# garde les gems, effacer l'installation (gems/) les retire.
GEMS_WHATWEB = "{prive}/gems"
# Les gems de WhatWeb, chacune épinglée, dans l'ordre d'installation ;
# toutes en Ruby pur, sans extension à compiler. --ignore-dependencies les
# pose telles quelles : public_suffix, seule dépendance d'addressable, est
# épinglée ici plutôt que résolue au plus récent. json reste la gem par
# défaut de Ruby, toujours chargeable malgré un GEM_PATH privé : la sienne
# compile une extension C. getoptlong et resolv-replace, gems « bundled »
# depuis Ruby 3.4, vivent dans le dossier de gems de Ruby, que le GEM_PATH
# privé masque : elles se posent ici. Le Dockerfile de l'image locale
# reprend la même liste.
GEMS_WHATWEB_EPINGLEES = (
    ("public_suffix", "6.0.2"),
    ("addressable", "2.9.2"),
    ("ipaddr", "1.3.0"),
    ("getoptlong", "0.2.1"),
    ("resolv-replace", "0.1.1"),
)


# Les greffons qui décrivent la réponse plutôt qu'une technologie
# (adresse, pays, titre, en-têtes de sécurité…) : le résumé les tait, le
# rapport les garde.
WHATWEB_INFORMATIFS = frozenset(
    {
        "Content-Language",
        "Cookies",
        "Country",
        "Email",
        "Frame",
        "HTML5",
        "HttpOnly",
        "IP",
        "Index-Of",
        "Meta-Author",
        "Open-Graph-Protocol",
        "OpenSearch",
        "PasswordField",
        "RedirectLocation",
        "Script",
        "Strict-Transport-Security",
        "Title",
        "UncommonHeaders",
        "X-Frame-Options",
        "X-UA-Compatible",
        "X-XSS-Protection",
    }
)


def etapes_gems_whatweb(gems=GEMS_WHATWEB_EPINGLEES):
    """Une commande « gem install » par gem : la commande refuse « -v »
    avec plusieurs noms."""
    return tuple(
        (
            "gem",
            "install",
            "--no-document",
            "--ignore-dependencies",
            "--install-dir",
            GEMS_WHATWEB,
            nom,
            "-v",
            version,
        )
        for nom, version in gems
    )


def _whatweb_arguments(ctx):
    """Agression 1, sans couleur, trois rapports à la souche (JSON,
    texte détaillé, XML), puis l'URL validée."""
    return (
        [
            "--colour=never",
            "--aggression=1",
            f"--log-json={ctx.sortie('.json')}",
            f"--log-verbose={ctx.sortie('.txt')}",
            f"--log-xml={ctx.sortie('.xml')}",
            ctx.cible,
        ],
        {},
    )


def _whatweb_technologie(nom, details):
    """« Nom[1.2] » : le greffon et ses versions, sinon ses chaînes (le
    serveur de HTTPServer, le générateur de MetaGenerator), coupées à
    DETAIL_MAX caractères ; « Nom » seul sans l'une ni l'autre."""
    details = details if isinstance(details, dict) else {}
    valeurs = details.get("version") or details.get("string") or []
    if isinstance(valeurs, str):
        valeurs = [valeurs]
    detail = ",".join(map(str, valeurs))
    if len(detail) > DETAIL_MAX:
        detail = detail[: DETAIL_MAX - 1] + "…"
    return f"{nom}[{detail}]" if detail else nom


def _whatweb_apres(ctx, code):
    """Une ligne par cible du rapport JSON : URL, statut HTTP et les
    technologies reconnues, hors WHATWEB_INFORMATIFS ; [] sans rapport
    lisible.

    WhatWeb écrit un tableau JSON, une entrée par URL visitée (chaque
    redirection en est une) ; un tableau resté ouvert par un arrêt
    brutal ne se lit pas, et rend [].
    """
    try:
        with open(ctx.souche + ".json", encoding="utf-8") as fichier:
            entrees = json.load(fichier)
        if not isinstance(entrees, list):
            return []
        lignes = []
        for entree in entrees[:LIGNES_MAX]:
            greffons = entree.get("plugins") or {}
            noms = [
                _whatweb_technologie(nom, details)
                for nom, details in sorted(greffons.items())
                if nom not in WHATWEB_INFORMATIFS
            ]
            if len(noms) > TECHNOLOGIES_MAX:
                reste = len(noms) - TECHNOLOGIES_MAX
                noms = noms[:TECHNOLOGIES_MAX] + [f"+{reste}"]
            lignes.append(
                f"{entree.get('target', '?')}"
                f" [{entree.get('http_status', '?')}] {', '.join(noms)}"
            )
    except (OSError, ValueError, TypeError, AttributeError):
        return []
    return lignes


WHATWEB = Outil(
    cle="whatweb",
    libelle="WhatWeb",
    icone="🧬",
    resume=Texte(
        en="Technologies of a website (stealthy, one request)",
        fr="Technologies d'un site (discret, une requête)",
    ),
    categorie="generale",
    rang=40,
    genre="cli",
    licence="GPL-2.0-or-later",
    modes=(
        Git(
            depot=WHATWEB_DEPOT,
            reference=WHATWEB_COMMIT,
            executable="whatweb",
            etapes=etapes_gems_whatweb(),
            environnement={"GEM_HOME": GEMS_WHATWEB, "GEM_PATH": GEMS_WHATWEB},
        ),
        Paquet(
            binaires=("whatweb",),
            commun={"whatweb": "whatweb"},
            par_famille={"pacman": None, "zypper": None},
            notes={
                "apt-get": Texte(
                    en=(
                        "The distribution's WhatWeb may predate 0.6.4"
                        " (0.5.5 in Debian 12 and 13, Ubuntu 24.04);"
                        " the source mode installs 0.6.4."
                    ),
                    fr=(
                        "Le WhatWeb de la distribution peut précéder la"
                        " 0.6.4 (0.5.5 dans Debian 12 et 13, Ubuntu"
                        " 24.04) ; le mode source pose la 0.6.4."
                    ),
                ),
                "dnf": Texte(
                    en=(
                        "The distribution's WhatWeb may predate 0.6.4"
                        " (0.5.5 in Fedora 43 and EPEL 9); the source"
                        " mode installs 0.6.4."
                    ),
                    fr=(
                        "Le WhatWeb de la distribution peut précéder la"
                        " 0.6.4 (0.5.5 dans Fedora 43 et EPEL 9) ; le"
                        " mode source pose la 0.6.4."
                    ),
                ),
            },
        ),
        # conf/external_tools/whatweb/Dockerfile : Ruby de l'image
        # officielle, même étiquette et mêmes gems que le mode source.
        ImageLocale(version=WHATWEB_VERSION),
    ),
    # « --version » charge les gems : il échoue sans le GEM_HOME du mode
    # source, d'où l'absence de minimum, qui refuserait l'installation.
    version=Version(("--version",), r"WhatWeb version (\d+)\.(\d+)\.(\d+)"),
    arguments=_whatweb_arguments,
    apres=_whatweb_apres,
    rapports=(".json", ".txt", ".xml"),
    note=Texte(
        en=(
            "The source mode needs Ruby (ruby and gem in the PATH); without"
            " it, choose the package or the local image."
        ),
        fr=(
            "Le mode source demande Ruby (ruby et gem dans le PATH) ; sans"
            " lui, choisir le paquet ou l'image locale."
        ),
    ),
    depot=WHATWEB_DEPOT,
)

OUTILS_CATEGORIE = [WEB_CHECK, TESTSSL, SSLYZE, WHATWEB]
