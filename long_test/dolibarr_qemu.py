#!/usr/bin/env python3
# © 2026 TechnoLibre (http://www.technolibre.ca)
# License AGPL-3.0 or later (http://www.gnu.org/licenses/agpl)
"""Dolibarr s'installe-t-il, configuré, dans une VM, sans un clic ?

Une VM Debian, à la version par défaut du catalogue QEMU (DISTROS). Elle
reçoit le code du checkout par un bundle git de HEAD, comme
install_erplibre_home.py, puis la commande distante du menu avec le profil
Dolibarr construit d'après CONFIG (qd.build_install_cmd) : instance de
développement sur MariaDB, puis setup.py avec la société fictive, CA/QC,
le préréglage « commercial » plus « stock », l'API et la démonstration
générée. Le menu garde un dépôt déjà présent : la VM ne joint jamais
GitHub pour le code d'ERPLibre. La source de Dolibarr, elle, vient de
GitHub par Google Repo, à la révision que le manifeste épingle.

Chaque contrôle (CONTROLES, puis CONTROLES_OFFICIELS) écrit sa ligne
« ── contrôle <nom> : réussi|ÉCHEC » au journal du système. Ils passent
tous, même après un échec, et le verdict nomme le premier qui est tombé.
Le second cas, la démonstration officielle, relance setup.py avec
« demo: official » sur la même VM ; « --sans-demo-officielle » le saute.

Il vit dans long_test/ et non dans test/ : il crée une vraie machine et
prend une heure ou plus.

  ./long_test/dolibarr_qemu.py                         # la course
  ./long_test/dolibarr_qemu.py --sans-demo-officielle  # sans le second cas
  ./long_test/dolibarr_qemu.py --dry-run               # le plan, rien de créé
  ./long_test/dolibarr_qemu.py --garder                # garder la VM
  ./long_test/dolibarr_qemu.py --detruire              # défaire la course
"""

import argparse
import json
import os
import shlex
import subprocess
import sys
import time

RACINE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, RACINE)
sys.path.insert(0, os.path.join(RACINE, "long_test"))

from descente import (  # noqa: E402
    Descente,
    Famille,
    capacite_hote,
    cle_publique,
    detruire,
    detruire_etage1,
    dire,
    drapeaux_cache,
    retirer_alias,
)
from install_erplibre_home import OPTIONS_SSH as _OPTIONS_SSH  # noqa: E402
from install_erplibre_home import (  # noqa: E402
    _ajouter,
    adresse_de,
    arbre_propre,
    attendre_ssh,
    creer_bundle,
    deposer_code,
    lancer,
    rafraichir_sudo,
)

from script.dolibarr import api, lib_dolibarr, setup_config  # noqa: E402
from script.dolibarr import setup as dolibarr_setup  # noqa: E402
from script.qemu.deploy_qemu import DISTROS  # noqa: E402
from script.todo import qemu_dolibarr as qd  # noqa: E402
from script.todo.todo_i18n import TRANSLATIONS  # noqa: E402

OUTIL = "dolibarr_qemu"
NOM_BASE = "long-dlb"
DISTRO = "debian"
VERSION = DISTROS[DISTRO][1]
# La famille de paquets de DISTRO, pour deposer_code (git).
FAMILLE = "debian"
JOURNAL_SYSTEME = f"{DISTRO}-{VERSION}.log"

# Le gabarit de la VM : MariaDB, PHP-FPM, nginx et le checkout de Dolibarr.
VCPUS = 2
MEMOIRE_MO = 4096
DISQUE_GO = 20
# Ce que la machine doit avoir de libre avant de créer la VM : le disque se
# compare à ce que la VM écrit (qcow2 creux), non à sa taille virtuelle.
MARGE_RAM_MO = 1024
DISQUE_ECRIT_GO = 10
MARGE_DISQUE_GO = 8

# mise pose un CPython précompilé : l'installation ne compile pas Python.
FOURNISSEUR_PYTHON = "mise"

# La configuration de la VM : la société fictive de setup_config, au
# Québec, le préréglage « commercial » plus « stock », l'API et la
# démonstration générée. Devise et langue suivent le pays (CAD, fr_CA).
CONFIG = {
    "company": dict(setup_config.FICTIVE["company"]),
    "country": "CA",
    "state": "QC",
    "modules": {"preset": "commercial", "extra": ["stock"]},
    "api": True,
    "demo": "generated",
}
# Le second cas : la même configuration, démonstration officielle.
CONFIG_OFFICIELLE = dict(CONFIG, demo="official")

# Les contrôles, dans l'ordre où ils passent. Chaque nom est unique : le
# verdict nomme le premier qui tombe.
CONTROLES = (
    "login-page",
    "admin-login",
    "show",
    "timezone",
    "api",
    "counts",
    "idempotent",
)
CONTROLES_OFFICIELS = (
    "official-setup",
    "official-version",
    "official-admin-login",
    "official-users",
    "official-locks",
)

# Le checkout de la VM, celui que le profil suppose et que deposer_code pose.
DEPOT = "~/git/erplibre"
# La branche locale qui porte HEAD dans ce checkout : voir commande_branche.
BRANCHE_VM = "long-test-dolibarr"
# « Nothing to change. » passe par t(), et env_var.sh de la VM l'emporte
# sur EL_LANG : chaque traduction est acceptée.
RIEN_A_CHANGER = tuple(TRANSLATIONS["Nothing to change."].values())

# Chaque attente est bornée : une étape bloquée rend un verdict FAILED.
DELAI_CREATION = 1800
DELAI_SSH = 600
DELAI_PREPARATION = 1800
DELAI_INSTALL = 7200
DELAI_SETUP = 1800
DELAI_OFFICIELLE = 3600
DELAI_CONTROLE = 180


def version_epinglee():
    """La version de Dolibarr que conf/supported_version_dolibarr.json
    épingle, celle que la démonstration officielle doit atteindre."""
    return lib_dolibarr.read_pin(RACINE)["version"]


def commande_setup(cfg):
    """La commande setup.py que build_install_cmd(cfg) lance après
    « run.py start » : la configuration en base64 sur l'entrée standard.
    Relancée telle quelle, elle doit ne rien changer."""
    profil = qd.build_install_cmd(cfg)
    return profil.split(f"{qd.START_CMD} && ", 1)[1]


def commande_installation(head):
    """La commande distante du menu QEMU, profil Dolibarr de CONFIG.

    Le menu garde un ~/git/erplibre/.git présent et ne clone qu'à défaut :
    `head`, le commit du bundle déposé avant, n'est que la branche
    nommée à ce clone qui n'a pas lieu. Prologue compris : attente de
    cloud-init, coupure des mises à jour automatiques, curl, git, make.
    """
    sys.argv = ["todo.py"]
    from script.todo.todo import TODO

    return TODO.__new__(TODO)._qemu_erplibre_remote_cmd(
        head,
        final_cmd=qd.build_install_cmd(CONFIG),
        python_provider=FOURNISSEUR_PYTHON,
        distro=DISTRO,
    )


def commande_branche():
    """HEAD du checkout de la VM sous une branche locale.

    deposer_code y laisse HEAD détaché, et la source de Dolibarr passe par
    « repo init -b <branche> » contre le démon git du checkout :
    manifest_revision refuse un HEAD qu'aucune branche ne contient. Le
    clone du menu, lui, extrait toujours une branche."""
    return f"git -C {DEPOT} checkout -q -B {BRANCHE_VM}"


def commande_preparation():
    """L'attente de cloud-init du menu, puis l'index apt rafraîchi :
    deposer_code installe git avant que la commande du menu ne tourne, et
    l'image cloud n'a pas d'index."""
    sys.argv = ["todo.py"]
    from script.todo.todo import TODO

    return (
        TODO._qemu_cloud_init_wait()
        + "sudo DEBIAN_FRONTEND=noninteractive apt-get"
        " -o DPkg::Lock::Timeout=600 update -qq"
    )


# Les options ssh d'install_erplibre_home.py, OpenSSH réduit aux erreurs :
# avec UserKnownHostsFile=/dev/null, il écrit sinon « Warning: Permanently
# added … » sur stderr à chaque connexion.
OPTIONS_SSH = _OPTIONS_SSH + ["-o", "LogLevel=ERROR"]


def ssh_base(cible):
    """argv de ssh vers `cible`, la commande distante à ajouter."""
    return ["ssh"] + OPTIONS_SSH + [cible]


def _q(texte):
    return shlex.quote(str(texte))


def _secrets(fiche):
    return fiche.get("secrets", "").removeprefix("file:")


def _dans_depot(commande):
    return f"cd {DEPOT} && {commande}"


# La fiche de l'instance au registre de la VM, en JSON sur une ligne.
CMD_REGISTRE = _dans_depot(
    f"{qd.PYTHON} -c "
    + _q(
        "import json; from script.dolibarr import lib_dolibarr as l;"
        f" print(json.dumps(l.load_registry('.')[{qd.INSTANCE!r}]))"
    )
)
CMD_SHOW = _dans_depot(
    f"{qd.PYTHON} script/dolibarr/setup.py --instance {qd.INSTANCE} --show"
)


def cmd_setup(cfg):
    """setup.py avec `cfg`, dans le checkout de la VM, en anglais quand
    env_var.sh ne nomme pas de langue."""
    return "export EL_LANG=en; " + _dans_depot(commande_setup(cfg))


def cmd_page(fiche):
    """Le corps de la page d'accueil, puis le code HTTP seul en dernière
    ligne."""
    return f"curl -sS -w '\\n%{{http_code}}' {_q(fiche['url'] + '/index.php')}"


def cmd_connexion(fiche):
    """« ok » quand l'administrateur se connecte par le formulaire.

    Le jeton CSRF vient de la page de connexion, la session d'un fichier de
    cookies temporaire. Le mot de passe, lu dans secrets.env, passe à curl
    par son entrée standard (« password@- ») et jamais par argv. Connecté,
    Dolibarr sert une page qui porte le lien de déconnexion.
    """
    login = fiche.get("admin_login") or qd.ADMIN_LOGIN
    url = _q(fiche["url"] + "/index.php")
    return (
        'j=$(mktemp) || exit 1; r=""; '
        f'tok=$(curl -sS -c "$j" -b "$j" {url}'
        ' | sed -n \'s/.*name="token" value="\\([^"]*\\)".*/\\1/p\''
        " | head -n 1); "
        f"sed -n 's/^ADMIN_PASSWORD=//p' {_q(_secrets(fiche))}"
        " | tr -d '\\n'"
        ' | curl -sS -L -c "$j" -b "$j" --data-urlencode "token=$tok"'
        " --data-urlencode actionlogin=login"
        " --data-urlencode loginfunction=loginfunction"
        f" --data-urlencode {_q('username=' + login)}"
        f" --data-urlencode password@- {url}"
        ' | grep -q "user/logout.php" && r=ok; rm -f "$j"; echo "$r"'
    )


def cmd_fuseau(fiche):
    """Deux lignes : le fuseau de l'OS, puis le date.timezone du pool
    PHP-FPM de développement."""
    pool = os.path.join(fiche["state_dir"], "run", "php-fpm.conf")
    return (
        'printf "%s\\n%s\\n" "$(timedatectl show -p Timezone --value)"'
        " \"$(sed -n 's/^php_admin_value\\[date.timezone\\] = //p' "
        f'{_q(pool)})"'
    )


def cmd_api(fiche):
    """Le corps de GET /api/index.php/thirdparties?limit=1, puis le code
    HTTP. La clé est lue dans la VM, sous private/, et n'en sort pas :
    printf, intégré au shell, l'écrit dans un fichier d'en-tête de mktemp
    (0600), que curl lit par « -H @fichier » ; elle n'est dans l'argv
    d'aucun processus. Le fichier est retiré, et le code de curl rendu."""
    cle = f"{DEPOT}/{api.KEYS}/{qd.INSTANCE}.key"
    url = _q(fiche["url"] + "/api/index.php/thirdparties?limit=1")
    return (
        f"f=$(mktemp) || exit 1; k=$(cat {cle})"
        ' && printf \'DOLAPIKEY: %s\\n\' "$k" > "$f"'
        f" && curl -sS -H @\"$f\" -w '\\n%{{http_code}}' {url};"
        ' r=$?; rm -f "$f"; exit $r'
    )


def cmd_sql(fiche, requete):
    """`requete` en MariaDB, une valeur par ligne, sous le compte de
    l'instance ; son mot de passe passe par MYSQL_PWD."""
    base = _q(fiche["db_name"])
    return (
        f"MYSQL_PWD=\"$(sed -n 's/^DB_PASSWORD=//p' {_q(_secrets(fiche))})\""
        f" mariadb -u {base} {base} -N -B -e {_q(requete)}"
    )


def cmd_verrous(fiche):
    """« ok » quand install.lock est dans le dossier de données et dans
    htdocs/ du checkout."""
    donnees = os.path.join(fiche["data_root"], "install.lock")
    htdocs = os.path.join(fiche["code_root"], "htdocs", "install.lock")
    return f"test -f {_q(donnees)} && test -f {_q(htdocs)} && echo ok"


REQ_VERSION = (
    "SELECT value FROM llx_const WHERE name = 'MAIN_VERSION_LAST_UPGRADE'"
)
REQ_ACTIFS = "SELECT login FROM llx_user WHERE statut <> 0"


# ---------------------------------------------------------------------------
# Les lectures : pures, une réponse de la VM en entrée.
# ---------------------------------------------------------------------------


def _corps_et_code(sortie):
    """(corps, code HTTP) d'une sortie « corps\\ncode » ; code "" sinon."""
    corps, _sep, code = (sortie or "").rpartition("\n")
    return corps, code.strip()


def page_de_connexion(sortie):
    """Vrai quand la page répond 200 et porte le champ « username »."""
    corps, code = _corps_et_code(sortie)
    return code == "200" and 'name="username"' in corps


def objet_json(sortie):
    """L'objet JSON de `sortie` (l'état de « setup.py --show », la fiche
    du registre), ou None quand elle n'en est pas un."""
    try:
        etat = json.loads(sortie or "")
    except ValueError:
        return None
    return etat if isinstance(etat, dict) else None


def ecarts_show(etat):
    """Ce qui, dans l'état relu, diffère de CONFIG : société, devise,
    langue, modules. [] quand tout est conforme."""
    eff = setup_config.effective(setup_config.normalize(CONFIG))
    consts = (etat or {}).get("consts") or {}
    attendu = {
        "MAIN_INFO_SOCIETE_NOM": eff["company"]["name"],
        "MAIN_MONNAIE": eff["currency"],
        "MAIN_LANG_DEFAULT": eff["lang"],
    }
    ecarts = [
        f"{nom}: {consts.get(nom)!r} ≠ {valeur!r}"
        for nom, valeur in attendu.items()
        if consts.get(nom) != valeur
    ]
    actifs = set((etat or {}).get("modules") or [])
    for module in setup_config.modules_of(eff):
        if module not in actifs:
            ecarts.append(f"module {module} inactif")
    return ecarts


def _comptes(etat):
    return ((etat or {}).get("counts")) or {}


def comptes_positifs(etat):
    """Vrai quand l'instance a des tiers et des factures."""
    comptes = _comptes(etat)
    return comptes.get("societe", 0) > 0 and comptes.get("facture", 0) > 0


def fuseaux_concordent(sortie):
    """Vrai quand les deux lignes de cmd_fuseau sont égales et non
    vides."""
    lus = (sortie or "").split("\n")
    if len(lus) < 2:
        return False
    os_, pool = lus[0].strip(), lus[1].strip()
    return bool(os_) and os_ == pool


def api_repond(sortie):
    """Vrai quand l'API répond 200 avec une liste JSON non vide."""
    corps, code = _corps_et_code(sortie)
    if code != "200":
        return False
    try:
        valeur = json.loads(corps)
    except ValueError:
        return False
    return isinstance(valeur, list) and bool(valeur)


def rien_a_changer(sortie):
    """Vrai quand setup.py dit n'avoir rien à changer, dans l'une ou
    l'autre langue."""
    return any(texte in (sortie or "") for texte in RIEN_A_CHANGER)


def comptes_attendus(login):
    """Les comptes actifs après la démonstration officielle, triés :
    l'administrateur `login`, et le compte de l'API que setup.py refait
    par-dessus la base chargée quand CONFIG_OFFICIELLE demande l'API.
    Aucun compte du vidage."""
    comptes = {login}
    if CONFIG_OFFICIELLE.get("api"):
        comptes.add(dolibarr_setup.API_LOGIN)
    return sorted(comptes)


def lignes(sortie):
    """Les lignes non vides de `sortie`, rognées."""
    return [x.strip() for x in (sortie or "").splitlines() if x.strip()]


# ---------------------------------------------------------------------------
# La course : ce qui touche à la machine.
# ---------------------------------------------------------------------------


def distant(cible, commande, delai=DELAI_CONTROLE):
    """(code, stdout, stderr) d'une commande lancée en ssh sur `cible`,
    rognées ; (None, "", message) quand elle n'a pas abouti dans `delai`.

    Les deux flux restent séparés : les lectures ne voient que stdout, là
    où ssh et la commande écrivent aussi leurs avertissements sur stderr.
    """
    try:
        fini = subprocess.run(
            ssh_base(cible) + [commande],
            input="",
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            timeout=delai,
        )
    except (OSError, subprocess.SubprocessError) as souci:
        return None, "", str(souci)
    return (
        fini.returncode,
        (fini.stdout or "").strip(),
        (fini.stderr or "").strip(),
    )


class Controle:
    """Un contrôle nommé, et ce qu'il a lancé pour trancher.

    `clore(ok)` écrit au journal du système « ── contrôle <nom> :
    réussi|ÉCHEC », puis « $ <commande> » pour chaque commande lancée ;
    sur un échec, son code, sa stdout et sa stderr la suivent.
    """

    def __init__(self, cible, log, nom):
        self.cible = cible
        self.log = log
        self.nom = nom
        self.lus = []

    def lancer(self, commande, delai=DELAI_CONTROLE):
        """distant() sur la cible ; rend (code, stdout), inscrits avec la
        stderr."""
        code, sortie, erreur = distant(self.cible, commande, delai)
        reponse = f"[{code}] {sortie}"
        if erreur:
            reponse += f"\n     stderr : {erreur}"
        self.lus.append((commande, reponse))
        return code, sortie

    def lire(self, commande, delai=DELAI_CONTROLE):
        """La sortie d'une commande qui a rendu 0, "" sinon."""
        code, sortie = self.lancer(commande, delai)
        return sortie if code == 0 else ""

    def clore(self, ok, detail=""):
        _ajouter(
            self.log,
            f"── contrôle {self.nom} : {'réussi' if ok else 'ÉCHEC'}",
        )
        if detail:
            _ajouter(self.log, f"   {detail}")
        for commande, reponse in self.lus:
            _ajouter(self.log, f"   $ {commande}")
            if not ok:
                _ajouter(self.log, f"   → {reponse or '(aucune réponse)'}")
        return bool(ok)


def nom_vm(horodatage):
    """Le nom de domaine libvirt, qui sert aussi d'alias ssh."""
    return f"{NOM_BASE}-{DISTRO}-{VERSION}-{horodatage}".replace(".", "-")


def argv_creation(nom, cle_pub="", drapeaux=()):
    """La ligne de deploy_qemu.py, sans « sudo » ni bureau."""
    argv = [
        os.path.join(RACINE, ".venv.erplibre/bin/python"),
        os.path.join(RACINE, "script/qemu/deploy_qemu.py"),
        "--distro",
        DISTRO,
        "--version",
        VERSION,
        "--name",
        nom,
        "--vcpus",
        str(VCPUS),
        "--memory",
        str(MEMOIRE_MO),
        "--disk-size",
        f"{DISQUE_GO}G",
    ]
    if cle_pub:
        argv += ["--ssh-key", cle_pub]
    return argv + list(drapeaux)


def creer_vm(nom, journal, dry_run):
    """La VM, par la CLI du dépôt, sous sudo hors essai à blanc.

    Rend (nom, uuid, ok). Une création qui échoue après avoir défini le
    domaine rend quand même son nom et son UUID, ok faux : inscrite au
    rapport, elle reste défaisable. Un nom que libvirt connaît déjà n'est
    pas à cette course : (None, "", False).
    """
    if not dry_run and Descente.uuid_libvirt(nom):
        dire(
            f"      ✗ {nom} existe déjà, elle n'est pas à cette course",
            journal,
        )
        return None, "", False
    argv = ([] if dry_run else ["sudo"]) + argv_creation(
        nom, cle_publique(), drapeaux_cache()
    )
    if dry_run:
        dire("      " + " ".join(shlex.quote(a) for a in argv), journal)
        return nom, "", True
    ok = False
    try:
        fini = subprocess.run(argv, timeout=DELAI_CREATION)
        ok = fini.returncode == 0
    except (OSError, subprocess.SubprocessError) as souci:
        dire(f"      ✗ la création de {nom} s'est arrêtée : {souci}", journal)
    if not ok:
        dire(f"      ✗ la création de {nom} a échoué", journal)
    uuid = Descente.uuid_libvirt(nom)
    if not ok and not uuid:
        return None, "", False
    return nom, uuid, ok


def chemins_de_course():
    """(journal, dossier) de la course ; le dossier, du même nom sans
    extension, reçoit le bundle et le journal du système."""
    base = os.path.expanduser(
        f"~/.erplibre/longtest/{NOM_BASE}-{time.strftime('%Y%m%d-%H%M%S')}"
    )
    os.makedirs(os.path.dirname(base), exist_ok=True)
    return base + ".log", base


class Course:
    """Le rapport de la course, réécrit à chaque changement.

    Sa forme est le CONTRAT du défaire partagé (descente.py) : « outil »
    filtre les rapports, « pid » empêche de détruire sous une course
    vivante, « etages » nomme la VM tant qu'elle vit. « systeme » est à ce
    test seul.
    """

    def __init__(self, args, journal, dossier):
        self.args = args
        self.journal = journal
        self.dossier = dossier
        self.horodatage = os.path.basename(dossier)[len(NOM_BASE) + 1 :]
        self.chemin = journal[:-4] + (
            "-dryrun.json" if args.dry_run else ".json"
        )
        self.head = ""
        self.bundle = ""
        self.rapport = {
            "outil": OUTIL,
            "dry_run": args.dry_run,
            "pid": os.getpid(),
            "head": "",
            "etages": [],
            "systeme": None,
        }

    def ecrire(self):
        with open(self.chemin, "w", encoding="utf-8") as fh:
            json.dump(self.rapport, fh, indent=2)

    def inscrire(self, etage):
        """Écrit l'étage AVANT la suite : une course qui meurt laisse de
        quoi défaire sa VM."""
        self.rapport["etages"].append(etage)
        self.ecrire()

    def retirer(self, etage):
        self.rapport["etages"].remove(etage)
        self.ecrire()

    def noter(self, ligne):
        self.rapport["systeme"] = ligne
        self.ecrire()


class Verdict:
    """Les contrôles passés et l'étape qui a fait tomber la course."""

    def __init__(self):
        self.echec = None
        self.controles = []

    def etape(self, nom):
        """Une étape préalable (vm, ssh, code, install…) tombée."""
        self.echec = self.echec or nom

    def noter(self, nom, ok):
        self.controles.append({"nom": nom, "ok": bool(ok)})
        if not ok:
            self.echec = self.echec or nom
        return bool(ok)

    def ligne(self, duree_s, journal):
        return {
            "distro": DISTRO,
            "version": VERSION,
            "verdict": "FAILED" if self.echec else "PASSED",
            "etape": self.echec,
            "controles": self.controles,
            "duree_s": int(duree_s),
            "journal": journal,
        }


def _show(controle):
    return objet_json(controle.lire(CMD_SHOW, DELAI_CONTROLE))


def controler(cible, log, fiche, verdict):
    """Les CONTROLES du premier cas, tous, dans l'ordre. Rend vrai quand
    ils ont tous réussi."""
    c = Controle(cible, log, "login-page")
    verdict.noter(
        "login-page", c.clore(page_de_connexion(c.lire(cmd_page(fiche))))
    )

    c = Controle(cible, log, "admin-login")
    verdict.noter("admin-login", c.clore(c.lire(cmd_connexion(fiche)) == "ok"))

    c = Controle(cible, log, "show")
    etat = _show(c)
    ecarts = ecarts_show(etat) if etat else ["--show illisible"]
    verdict.noter("show", c.clore(not ecarts, "; ".join(ecarts)))

    c = Controle(cible, log, "timezone")
    verdict.noter(
        "timezone", c.clore(fuseaux_concordent(c.lire(cmd_fuseau(fiche))))
    )

    c = Controle(cible, log, "api")
    verdict.noter("api", c.clore(api_repond(c.lire(cmd_api(fiche)))))

    c = Controle(cible, log, "counts")
    verdict.noter(
        "counts", c.clore(comptes_positifs(etat), f"counts: {_comptes(etat)}")
    )

    # La même configuration une seconde fois : rien à changer, et ni tiers
    # ni factures de plus.
    c = Controle(cible, log, "idempotent")
    code, sortie = c.lancer(cmd_setup(CONFIG), DELAI_SETUP)
    apres = _show(c)
    stable = bool(etat) and bool(apres) and _comptes(apres) == _comptes(etat)
    verdict.noter(
        "idempotent",
        c.clore(
            code == 0 and rien_a_changer(sortie) and stable,
            f"counts: {_comptes(etat)} → {_comptes(apres)}",
        ),
    )
    return verdict.echec is None


def controler_officielle(cible, log, fiche, verdict):
    """Le second cas : setup.py avec « demo: official », puis la version
    en base, la connexion de l'administrateur, les comptes actifs et les
    deux install.lock. Un setup.py en échec arrête ses contrôles."""
    c = Controle(cible, log, "official-setup")
    code, sortie = c.lancer(cmd_setup(CONFIG_OFFICIELLE), DELAI_OFFICIELLE)
    _ajouter(log, c.lus[-1][1])
    if not verdict.noter("official-setup", c.clore(code == 0)):
        return False

    epinglee = version_epinglee()
    c = Controle(cible, log, "official-version")
    lues = lignes(c.lire(cmd_sql(fiche, REQ_VERSION)))
    verdict.noter(
        "official-version",
        c.clore(
            bool(lues) and all(v == epinglee for v in lues),
            f"MAIN_VERSION_LAST_UPGRADE {lues} ≠ {epinglee!r}",
        ),
    )

    c = Controle(cible, log, "official-admin-login")
    verdict.noter(
        "official-admin-login", c.clore(c.lire(cmd_connexion(fiche)) == "ok")
    )

    attendus = comptes_attendus(fiche.get("admin_login") or qd.ADMIN_LOGIN)
    c = Controle(cible, log, "official-users")
    actifs = sorted(lignes(c.lire(cmd_sql(fiche, REQ_ACTIFS))))
    verdict.noter(
        "official-users",
        c.clore(actifs == attendus, f"comptes actifs : {actifs}"),
    )

    c = Controle(cible, log, "official-locks")
    verdict.noter(
        "official-locks", c.clore(c.lire(cmd_verrous(fiche)) == "ok")
    )
    return verdict.echec is None


def lire_fiche(cible, log):
    """La fiche de l'instance au registre de la VM, ou None."""
    c = Controle(cible, log, "registry")
    fiche = objet_json(c.lire(CMD_REGISTRE))
    champs = ("url", "code_root", "data_root", "state_dir", "secrets")
    ok = bool(fiche) and all(fiche.get(k) for k in champs + ("db_name",))
    c.clore(ok)
    return fiche if ok else None


def mener_un(course, verdict):
    """La VM, de sa création au dernier contrôle. Elle reste inscrite dans
    course.rapport["etages"] ; le verdict se lit dans `verdict`."""
    log = os.path.join(course.dossier, JOURNAL_SYSTEME)
    nom, uuid, ok = creer_vm(nom_vm(course.horodatage), course.journal, False)
    if nom:
        course.inscrire(
            {"niveau": 1, "nom": nom, "uuid": uuid, "alias": nom, "cree": True}
        )
    if not ok:
        return verdict.etape("vm")
    if not adresse_de(nom, course.journal) or not attendre_ssh(
        nom, course.journal
    ):
        return verdict.etape("ssh")
    dire("    préparation, puis le code de HEAD", course.journal)
    preparation = commande_preparation()
    if lancer(ssh_base(nom) + [preparation], log, DELAI_PREPARATION, "") != 0:
        return verdict.etape("prepare")
    if not deposer_code(nom, FAMILLE, course.bundle, course.head, log):
        return verdict.etape("code")
    if (
        lancer(ssh_base(nom) + [commande_branche()], log, DELAI_CONTROLE, "")
        != 0
    ):
        return verdict.etape("code")
    dire(
        "    installation : la commande du menu, profil Dolibarr",
        course.journal,
    )
    remote = commande_installation(course.head)
    _ajouter(log, f"── installation ({len(remote)} caractères)")
    if lancer(ssh_base(nom) + [remote], log, DELAI_INSTALL, "") != 0:
        return verdict.etape("install")
    fiche = lire_fiche(nom, log)
    if not fiche:
        return verdict.etape("registry")
    dire("    contrôles", course.journal)
    controler(nom, log, fiche, verdict)
    if not course.args.sans_demo_officielle:
        dire("    démonstration officielle", course.journal)
        controler_officielle(nom, log, fiche, verdict)
    return None


def plan_tient(journal):
    """La machine peut-elle héberger la VM ? Le dire AVANT de la créer."""
    coeurs, ram, disque = capacite_hote()
    dire(
        f"  machine locale : {coeurs} cœurs, {ram} Mo disponibles,"
        f" {disque} Go de disque",
        journal,
    )
    manque = []
    if ram < MEMOIRE_MO + MARGE_RAM_MO:
        manque.append(f"RAM (il en faut {MEMOIRE_MO + MARGE_RAM_MO} Mo)")
    if disque < DISQUE_ECRIT_GO + MARGE_DISQUE_GO:
        manque.append(
            f"disque (il en faut {DISQUE_ECRIT_GO + MARGE_DISQUE_GO} Go)"
        )
    if manque:
        dire(f"  ✗ pas assez de {' ni de '.join(manque)}", journal)
        return False
    return True


def annoncer(args, journal):
    """Le plan : la VM, la configuration, les contrôles."""
    dire(
        f"  {DISTRO}:{VERSION}, une VM : {VCPUS} vCPU, {MEMOIRE_MO} Mo,"
        f" {DISQUE_GO} Go",
        journal,
    )
    dire(f"  configuration : {setup_config.summary(CONFIG)}", journal)
    dire(f"  profil : {qd.build_install_cmd(CONFIG)}", journal)
    dire(f"  contrôles : {', '.join(CONTROLES)}", journal)
    if args.sans_demo_officielle:
        dire("  démonstration officielle : sautée", journal)
    else:
        dire(
            f"  démonstration officielle (Dolibarr {version_epinglee()}) :"
            f" {', '.join(CONTROLES_OFFICIELS)}",
            journal,
        )


def defaire(course, journal):
    """Détruit la VM de la course par son UUID, sans question ; une
    seconde passe renouvelle d'abord le jeton de sudo. Rend vrai quand plus
    rien ne vit."""
    for passe in range(2):
        if passe:
            if not course.rapport["etages"]:
                break
            rafraichir_sudo(journal)
        for etage in list(course.rapport["etages"]):
            if detruire_etage1(
                journal, etage["nom"], attendu=etage["uuid"] or None
            ):
                retirer_alias({"etages": [etage]}, journal, NOM_BASE)
                course.retirer(etage)
    return not course.rapport["etages"]


def mener(argv):
    parseur = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parseur.add_argument("--dry-run", action="store_true")
    parseur.add_argument(
        "--garder", action="store_true", help="garder la VM après le verdict"
    )
    parseur.add_argument("--detruire", action="store_true")
    parseur.add_argument(
        "--sans-demo-officielle",
        action="store_true",
        help="sauter le second cas, la démonstration officielle",
    )
    args = parseur.parse_args(argv)

    journal, dossier = chemins_de_course()

    # Ce test ne crée aucune VM imbriquée : le défaire partagé n'appelle
    # jamais cette fonction, et le dirait s'il le faisait.
    def pas_d_imbrique(parent_alias, identite, nom, log=None):
        dire(f"      ✗ {nom} : ce test ne crée pas de VM imbriquée", log)
        return False

    if args.detruire:
        famille = Famille(OUTIL, NOM_BASE, pas_d_imbrique)
        return detruire(famille, journal, dry_run=args.dry_run)

    dire(f"  journal : {journal}", journal)
    annoncer(args, journal)
    course = Course(args, journal, dossier)

    if args.dry_run:
        dire(
            f"  installation : {len(commande_installation('HEAD'))}"
            " caractères de commande distante, celle du menu",
            journal,
        )
        creer_vm(nom_vm(course.horodatage), journal, True)
        if not arbre_propre(RACINE):
            dire(
                "  ⚠ des fichiers suivis sont modifiés : la course réelle"
                " refusera de partir",
                journal,
            )
        course.ecrire()
        dire(f"  rapport : {course.chemin}", journal)
        dire("  --dry-run : rien n'a été créé.", journal)
        return 0

    # La VM reçoit HEAD : un fichier suivi et modifié n'y serait pas.
    if not arbre_propre(RACINE):
        dire(
            "  ✗ des fichiers suivis sont modifiés ou indexés : commiter ou"
            " remiser d'abord, la VM reçoit HEAD.",
            journal,
        )
        return 1
    if not plan_tient(journal):
        return 1
    os.makedirs(dossier, exist_ok=True)
    course.head, course.bundle = creer_bundle(dossier, journal)
    if not course.bundle:
        return 1
    course.rapport["head"] = course.head
    course.ecrire()
    dire(f"  rapport : {course.chemin}", journal)

    debut = time.time()
    verdict = Verdict()
    try:
        mener_un(course, verdict)
    except Exception as souci:  # noqa: BLE001 - un verdict, pas une trace
        verdict.etape(f"exception ({souci})")
    ligne = verdict.ligne(time.time() - debut, JOURNAL_SYSTEME)
    course.noter(ligne)
    for controle in ligne["controles"]:
        marque = "✓" if controle["ok"] else "✗"
        dire(f"    {marque} {controle['nom']}", journal)
    etape = f" ({ligne['etape']})" if ligne["etape"] else ""
    marque = "✅" if ligne["verdict"] == "PASSED" else "❌"
    dire(f"  {marque} {DISTRO}:{VERSION} : {ligne['verdict']}{etape}", journal)
    dire(
        f"  journal du système : {os.path.join(dossier, JOURNAL_SYSTEME)}",
        journal,
    )

    vivante = False
    if not args.garder:
        vivante = not defaire(course, journal)
    if course.rapport["etages"]:
        dire(
            f"  {len(course.rapport['etages'])} VM gardée(s) :"
            " --detruire la défait",
            journal,
        )
    if vivante:
        return 1
    return 0 if ligne["verdict"] == "PASSED" else 1


if __name__ == "__main__":
    sys.exit(mener(sys.argv[1:]))
