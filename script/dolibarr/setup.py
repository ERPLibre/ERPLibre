#!/usr/bin/env python3
# © 2026 TechnoLibre (http://www.technolibre.ca)
# License AGPL-3.0 or later (http://www.gnu.org/licenses/agpl)
"""Configure une instance Dolibarr depuis un JSON, sans navigateur.

    ./script/dolibarr/setup.py --instance erp --config config.json
        [--dry-run] [--confirm erp] [--force-country] [--demo-again]
    ./script/dolibarr/setup.py --instance erp --config -   # JSON sur stdin
    ./script/dolibarr/setup.py --instance erp --show       # état relu

Le schéma du JSON est celui de setup_config. La commande relit l'état de
l'instance (un appel PHP), en tire un plan de changements, puis l'applique
dans l'ordre de admin/company.php : le pays et la province d'abord (ils
activent les modules qu'exige le pays et fixent les taxes locales), la
société ensuite. Viennent alors les modules (activateModule, qui filtre les
dépendances par le pays), l'API REST (api.py enable, utilisateur
erplibre_api) et la démonstration. Chaque étape PHP charge master.inc.php
et appelle les fonctions du cœur ; ses données arrivent en JSON sur stdin,
jamais dans argv, et elle répond par une ligne témoin ERPLIBRE_SETUP_OK ou
ERPLIBRE_SETUP_ERR <liste JSON>.

La démonstration « generated » lance dev/initdata/generate-*.php du
checkout de développement (absent du code de production et de l'image
conteneur), qui exigent le login « admin » ; une marque ERPLIBRE_SETUP_DEMO
empêche de rajouter ces données à chaque relance, sauf --demo-again.
La démonstration « official » remplace la base par le vidage de
dev/initdemo (demo_official.load) : pays, société et modules de la
configuration ne s'appliquent pas, et l'API se refait après elle avec une
clé neuve, l'utilisateur technique n'existant pas dans la base chargée.

Rejouable, « absent = intact » : une valeur absente ou vide ne touche
rien, une valeur égale non plus, une valeur différente écrase et --dry-run
la montre (ancienne → nouvelle) sans rien écrire. Rien n'est effacé, sauf
la province d'un pays qu'on quitte sans en donner une nouvelle : elle
désignerait une province d'un autre pays. Un module actif n'est jamais
désactivé (module.py disable s'en charge). Changer le pays d'une instance
qui a déjà des tiers ou des factures est refusé, sauf --force-country. Un
pays, une province ou une devise inconnus de Dolibarr, un module inconnu,
un module dont l'activation en désactiverait un autre (conflictwith), une
API demandée à un site arrêté ou une démonstration impossible sont refusés
avant toute écriture. Une production exige son nom retapé avec --confirm,
sauf pour --show et --dry-run qui n'écrivent rien.

Sorties : 0 fait (ou rien à faire), 1 échec, 2 refus avant toute écriture.
"""

import argparse
import collections
import json
import os
import re
import shlex
import sys
import tempfile

new_path = os.path.normpath(
    os.path.join(os.path.dirname(__file__), "..", "..")
)
if new_path not in sys.path:
    sys.path.append(new_path)

from script.dolibarr import (  # noqa: E402
    api,
    backup,
    debug,
    fleet,
    lib_dolibarr,
    module,
    setup_config,
)

ROOT = new_path
t = backup.t

COMPANY_CONSTS = {
    "name": "MAIN_INFO_SOCIETE_NOM",
    "address": "MAIN_INFO_SOCIETE_ADDRESS",
    "zip": "MAIN_INFO_SOCIETE_ZIP",
    "town": "MAIN_INFO_SOCIETE_TOWN",
    "email": "MAIN_INFO_SOCIETE_MAIL",
    "phone": "MAIN_INFO_SOCIETE_TEL",
    "web": "MAIN_INFO_SOCIETE_WEB",
}
# Clé de configuration -> constante, dans l'ordre où le plan les liste.
OTHER_CONSTS = (("currency", "MAIN_MONNAIE"), ("lang", "MAIN_LANG_DEFAULT"))
VAT_CONST = "FACTURE_TVAOPTION"
COUNTRY_CONST = "MAIN_INFO_SOCIETE_COUNTRY"
STATE_CONST = "MAIN_INFO_SOCIETE_STATE"
DEMO_CONST = "ERPLIBRE_SETUP_DEMO"
MODULE_PREFIX = "MAIN_MODULE_"
API_LOGIN = "erplibre_api"
# Script de dev/initdata -> nombre d'enregistrements, dans l'ordre où ils
# tournent : les propositions, commandes et factures piochent parmi les
# tiers et produits déjà créés.
DEMO_COUNTS = {
    "thirdparty": 20,
    "product": 20,
    "proposal": 10,
    "order": 10,
    "invoice": 10,
}
# Constantes que read_state relit (voir _PHP_STATE).
READ_CONSTS = (
    tuple(COMPANY_CONSTS.values())
    + tuple(c for _k, c in OTHER_CONSTS)
    + (
        VAT_CONST,
        "FACTURE_LOCAL_TAX1_OPTION",
        "FACTURE_LOCAL_TAX2_OPTION",
        COUNTRY_CONST,
        STATE_CONST,
        DEMO_CONST,
    )
)

Change = collections.namedtuple("Change", "kind name old new")


class Refused(Exception):
    """Le plan refuse la configuration : sortie 2, rien n'est écrit."""


class Failed(Exception):
    """Une lecture préalable a échoué, motif déjà dit : sortie 1, rien
    n'est écrit."""


# Fonctions PHP communes aux étapes. erplibre_input rend le JSON de stdin
# et échoue s'il manque ou ne se décode pas en objet : une étape ne tourne
# jamais sur une entrée vide. erplibre_state_rowid rend le rowid de la
# province active de code `code` dans le pays d'id `cid`, 0 sinon.
# erplibre_set écrit à l'entité courante et rend false sur un refus de
# dolibarr_set_const.
# erplibre_local_taxes suit les cases « taxe locale » de company.php : une
# taxe est utilisée si la TVA l'est et que le dictionnaire c_tva du pays de
# $mysoc en porte une (Societe::useLocalTax) ; taux et mode de calcul, que
# le formulaire poste à 0 par défaut, ne sont posés que s'ils manquent.
_PHP_FUNCTIONS = r"""
function erplibre_fail($errors) {
    echo "ERPLIBRE_SETUP_ERR ", json_encode(array_values($errors)), "\n";
    exit(1);
}
function erplibre_input() {
    $in = json_decode(trim(stream_get_contents(STDIN)), true);
    if (!is_array($in)) erplibre_fail(array("unreadable input on stdin"));
    return $in;
}
function erplibre_state_rowid($cid, $code) {
    global $db;
    $r = $db->query("SELECT d.rowid FROM ".MAIN_DB_PREFIX."c_departements as d, "
        .MAIN_DB_PREFIX."c_regions as r WHERE d.fk_region = r.code_region"
        ." AND r.fk_pays = ".((int) $cid)." AND d.code_departement = '"
        .$db->escape($code)."' AND d.active = 1 AND r.active = 1");
    if (!$r) erplibre_fail(array($db->lasterror()));
    $o = $db->fetch_object($r);
    return $o ? (int) $o->rowid : 0;
}
function erplibre_set($k, $v) {
    global $db, $conf;
    return dolibarr_set_const($db, $k, $v, "chaine", 0, "", $conf->entity) >= 0;
}
function erplibre_local_taxes($vat) {
    global $mysoc;
    $ok = true;
    foreach (array(1, 2) as $n) {
        $on = $vat && $mysoc->useLocalTax($n);
        $ok = erplibre_set("FACTURE_LOCAL_TAX".$n."_OPTION",
            $on ? "localtax".$n."on" : "localtax".$n."off") && $ok;
        foreach (array("MAIN_INFO_VALUE_LOCALTAX", "MAIN_INFO_LOCALTAX_CALC") as $p) {
            if ($on && getDolGlobalString($p.$n) === "") {
                $ok = erplibre_set($p.$n, "0") && $ok;
            }
        }
    }
    return $ok;
}
"""

# stdin : {"names": [...], "currencies": [...], "country": code ou "",
# "state": code ou ""}. Les constantes se lisent comme conf.class.php les
# charge : à l'entité 0 et à l'entité courante, celle-ci lue en dernier et
# l'emportant. Un module core_enabled ou always_enabled (api, user) est
# activé à l'entité 0 seulement. Pays et province sont gardés sous la forme
# « id:code:libellé » ; une ancienne valeur réduite à l'id passe par le
# dictionnaire. « modules » sort brut, {constante: valeur} de chaque
# MAIN_MODULE_* : read_state le trie par active_modules. « currencies » dit,
# pour chaque code demandé, s'il est actif dans c_currencies ; « places »
# dit si le pays demandé est connu, et si la province demandée l'est dans ce
# pays (sinon dans celui de $mysoc), comme _PHP_COUNTRY les résout : plan
# refuse ainsi un code inconnu avant toute écriture.
_PHP_STATE = (
    'require_once DOL_DOCUMENT_ROOT."/core/lib/company.lib.php";'
    + _PHP_FUNCTIONS
    + r"""
function erplibre_code($value, $isstate) {
    global $db;
    if ($value === "") return "";
    $p = explode(":", $value);
    if (isset($p[1])) return $p[1];
    $r = $isstate ? getState((int) $p[0], "all", $db, 0, null, 0)
        : getCountry((int) $p[0], "all", $db, null, 0);
    return is_array($r) ? (string) $r["code"] : "";
}
$in = erplibre_input();
$ent = (int) $conf->entity;
$k = array();
foreach ($in["names"] as $n) {
    $r = $db->query("SELECT value FROM ".MAIN_DB_PREFIX."const WHERE name = '"
        .$db->escape($n)."' AND entity IN (0, ".$ent.") ORDER BY entity");
    if (!$r) erplibre_fail(array($n.": ".$db->lasterror()));
    while ($o = $db->fetch_object($r)) $k[$n] = (string) $o->value;
}
$m = array();
$r = $db->query("SELECT name, value FROM ".MAIN_DB_PREFIX."const"
    ." WHERE name LIKE 'MAIN_MODULE_%' AND entity IN (0, ".$ent.") ORDER BY entity");
if (!$r) erplibre_fail(array($db->lasterror()));
while ($o = $db->fetch_object($r)) $m[$o->name] = (string) $o->value;
$counts = array();
foreach (array("societe", "facture") as $t) {
    $r = $db->query("SELECT COUNT(*) AS n FROM ".MAIN_DB_PREFIX.$t
        ." WHERE entity = ".$ent);
    $o = $r ? $db->fetch_object($r) : null;
    if (!$o) erplibre_fail(array("count ".$t.": ".$db->lasterror()));
    $counts[$t] = (int) $o->n;
}
$cur = array();
$asked = isset($in["currencies"]) && is_array($in["currencies"])
    ? $in["currencies"] : array();
foreach ($asked as $code) {
    $r = $db->query("SELECT code_iso FROM ".MAIN_DB_PREFIX."c_currencies"
        ." WHERE code_iso = '".$db->escape($code)."' AND active = 1");
    if (!$r) erplibre_fail(array($db->lasterror()));
    $cur[$code] = (bool) $db->fetch_object($r);
}
$places = array();
$cid = (int) $mysoc->country_id;
if (isset($in["country"]) && is_string($in["country"]) && $in["country"] !== "") {
    $c = getCountry($in["country"], "all", $db, null, 0);
    $places["country"] = is_array($c) && !empty($c["id"]);
    if ($places["country"]) $cid = (int) $c["id"];
}
if (isset($in["state"]) && is_string($in["state"]) && $in["state"] !== "") {
    $places["state"] = erplibre_state_rowid($cid, $in["state"]) > 0;
}
$get = function ($n) use ($k) { return isset($k[$n]) ? $k[$n] : ""; };
echo "ERPLIBRE_SETUP_STATE ", json_encode(array(
    "consts" => (object) $k,
    "country" => erplibre_code($get("MAIN_INFO_SOCIETE_COUNTRY"), false),
    "state" => erplibre_code($get("MAIN_INFO_SOCIETE_STATE"), true),
    "modules" => (object) $m,
    "counts" => $counts,
    "demo" => $get("ERPLIBRE_SETUP_DEMO"),
    "currencies" => (object) $cur,
    "places" => (object) $places,
), JSON_INVALID_UTF8_SUBSTITUTE), "\n";
"""
)

# stdin : {"country": code ou "", "state": code ou "", "vat": bool,
# "drop_state": bool}. drop_state efface la province quand le pays change
# sans nouvelle province, comme company.php quand aucune n'est choisie.
# Suit l'action update de admin/company.php : getCountry, refus de quitter
# la France sous une version ALNE, MAIN_PROFID1_IN_ADDRESS en arrivant en
# France, MAIN_INFO_SOCIETE_COUNTRY = « id:code:libellé », puis
# activateModulesRequiredByCountry une fois $mysoc à jour (activateModule
# filtre les dépendances par son pays). La province se cherche par son code
# parmi celles du pays, puis getState. Tout est résolu avant la première
# écriture : un code inconnu ne laisse rien à moitié fait. Seul ce qui
# diffère de l'instance s'écrit ; les taxes locales ne se recalculent que si
# le pays change.
_PHP_COUNTRY = (
    'require_once DOL_DOCUMENT_ROOT."/core/lib/company.lib.php";'
    + _PHP_FUNCTIONS
    + r"""
$in = erplibre_input();
$err = array();
$c = null;
if ($in["country"] !== "") {
    $c = getCountry($in["country"], "all", $db, null, 0);
    if (!is_array($c) || empty($c["id"])) {
        $err[] = "unknown country ".$in["country"];
        $c = null;
    }
}
$changed = $c && $c["code"] != $mysoc->country_code;
if ($changed && $mysoc->country_code == "FR") {
    $f = DOL_DOCUMENT_ROOT."/blockedlog/lib/blockedlog.lib.php";
    if (is_readable($f)) include_once $f;
    if (function_exists("isALNERunningVersion") && isALNERunningVersion()) {
        $err[] = "BlockedLogCountryChangeNotAllowedFR";
    }
}
$s = null;
if ($in["state"] !== "") {
    $cid = $c ? (int) $c["id"] : (int) $mysoc->country_id;
    $sid = erplibre_state_rowid($cid, $in["state"]);
    $s = $sid ? getState($sid, "all", $db, 0, null, 0) : null;
    if (!is_array($s)) {
        $err[] = "unknown state ".$in["state"];
        $s = null;
    }
}
if ($err) erplibre_fail($err);
if ($changed) {
    if ($c["code"] == "FR") {
        if (!erplibre_set("MAIN_PROFID1_IN_ADDRESS", "1")) $err[] = "MAIN_PROFID1_IN_ADDRESS";
    }
    if (!erplibre_set("MAIN_INFO_SOCIETE_COUNTRY", $c["id"].":".$c["code"].":".$c["label"])) {
        erplibre_fail(array("MAIN_INFO_SOCIETE_COUNTRY"));
    }
    $mysoc->setMysoc($conf);
    activateModulesRequiredByCountry($c["code"]);
}
if ($s) {
    if (!erplibre_set("MAIN_INFO_SOCIETE_STATE", $s["id"].":".$s["code"].":".$s["label"])) {
        $err[] = "MAIN_INFO_SOCIETE_STATE";
    }
} elseif ($changed && !empty($in["drop_state"])) {
    if (dolibarr_del_const($db, "MAIN_INFO_SOCIETE_STATE", $conf->entity) < 0) {
        $err[] = "MAIN_INFO_SOCIETE_STATE";
    }
}
$mysoc->setMysoc($conf);
if ($changed && !erplibre_local_taxes(!empty($in["vat"]))) $err[] = "local taxes";
if ($err) erplibre_fail($err);
echo "ERPLIBRE_SETUP_OK\n";
"""
)

# stdin : {"set": [[constante, valeur], ...], "vat": bool ou null}. La devise
# est vérifiée contre c_currencies avant toute écriture. Une TVA qui change
# recalcule les taxes locales : company.php refuse une taxe locale sans TVA.
# Comme company.php, l'avertissement « société à configurer » s'efface.
_PHP_CONSTS = _PHP_FUNCTIONS + r"""
$in = erplibre_input();
$err = array();
foreach ($in["set"] as $p) {
    if ($p[0] != "MAIN_MONNAIE") continue;
    $r = $db->query("SELECT code_iso FROM ".MAIN_DB_PREFIX."c_currencies"
        ." WHERE code_iso = '".$db->escape($p[1])."' AND active = 1");
    if (!$r || !$db->fetch_object($r)) $err[] = "unknown currency ".$p[1];
}
if ($err) erplibre_fail($err);
foreach ($in["set"] as $p) {
    if (!erplibre_set($p[0], $p[1])) $err[] = $p[0];
}
if ($in["vat"] !== null && !erplibre_local_taxes($in["vat"])) $err[] = "local taxes";
dolibarr_del_const($db, "MAIN_INFO_SOCIETE_SETUP_TODO_WARNING", $conf->entity);
if ($err) erplibre_fail($err);
echo "ERPLIBRE_SETUP_OK\n";
"""


# stdin : {"classes": [...]}. Chaque nom de classe vient de l'inventaire
# des descripteurs (module.find_classes) et se vérifie encore ici avant
# qu'activateModule ne l'instancie. activateModule active aussi les
# dépendances, filtrées par le pays de $mysoc ; il ne fait rien pour un
# module déjà actif. La première erreur arrête l'étape : les modules
# suivants peuvent dépendre de celui-là.
_PHP_MODULES = _PHP_FUNCTIONS + r"""
$in = erplibre_input();
$classes = isset($in["classes"]) && is_array($in["classes"])
    ? $in["classes"] : array();
foreach ($classes as $cls) {
    if (!is_string($cls) || !preg_match('/^mod\w+$/', $cls)) {
        erplibre_fail(array("invalid module class"));
    }
}
foreach ($classes as $cls) {
    $r = activateModule($cls);
    if (!empty($r["errors"])) {
        $err = array();
        foreach ($r["errors"] as $e) $err[] = $cls.": ".$e;
        erplibre_fail($err);
    }
}
echo "ERPLIBRE_SETUP_OK\n";
"""

# Lecture seule. stdin : {"classes": [...], "country": code}. Instancie
# chaque classe trouvée dans dolGetModulesDirs, comme activateModule, puis
# ses dépendances, et rend pour chacune « depends » et « conflictwith » ;
# null pour une classe sans fichier. Les dépendances sont filtrées comme
# activateModule les filtre : une clé ni numérique ni « always* » ne compte
# que si elle commence par le code du pays. activateModule désactive chaque
# module de « conflictwith » : plan le refuse avant toute écriture.
_PHP_MODINFO = _PHP_FUNCTIONS + r"""
$in = erplibre_input();
$country = isset($in["country"]) && is_string($in["country"])
    ? $in["country"] : "";
$todo = isset($in["classes"]) && is_array($in["classes"])
    ? $in["classes"] : array();
$dirs = dolGetModulesDirs();
$out = array();
while ($todo) {
    $cls = array_shift($todo);
    if (!is_string($cls) || !preg_match('/^mod\w+$/', $cls)) continue;
    if (array_key_exists($cls, $out)) continue;
    $out[$cls] = null;
    foreach ($dirs as $dir) {
        if (file_exists($dir.$cls.".class.php")) {
            include_once $dir.$cls.".class.php";
            break;
        }
    }
    if (!class_exists($cls)) continue;
    $m = new $cls($db);
    $deps = array();
    $all = isset($m->depends) && is_array($m->depends) ? $m->depends : array();
    foreach ($all as $key => $v) {
        if (!is_numeric($key) && !preg_match('/^always/', $key)
            && $country !== "" && strpos($key, $country) !== 0) continue;
        foreach ((is_array($v) ? $v : array($v)) as $d) $deps[] = (string) $d;
    }
    $cw = isset($m->conflictwith) && is_array($m->conflictwith)
        ? $m->conflictwith : array();
    $out[$cls] = array(
        "depends" => $deps,
        "conflictwith" => array_values(array_map("strval", $cw)),
    );
    foreach ($deps as $d) $todo[] = $d;
}
echo "ERPLIBRE_SETUP_MODINFO ", json_encode((object) $out), "\n";
"""

# stdin : {"name": constante, "value": valeur}, posée à l'entité courante.
# Sert à la marque de démonstration, écrite une fois toutes les données
# chargées : une démonstration interrompue n'est pas marquée, et la relance
# la refait en entier, par-dessus ce qu'elle avait déjà créé.
_PHP_DEMO = _PHP_FUNCTIONS + r"""
$in = erplibre_input();
if (!isset($in["name"], $in["value"]) || !is_string($in["name"])
    || !is_string($in["value"])) {
    erplibre_fail(array("invalid mark"));
}
if (!erplibre_set($in["name"], $in["value"])) erplibre_fail(array($in["name"]));
echo "ERPLIBRE_SETUP_OK\n";
"""


def _refused(out):
    """Dit pourquoi PHP a refusé : sa liste ERR, sinon la fin de sa sortie."""
    print(t("Dolibarr refused:"))
    m = re.search(r"^ERPLIBRE_SETUP_ERR (.*)$", out, re.M)
    try:
        reasons = json.loads(m.group(1)) if m else None
    except ValueError:
        reasons = None
    if isinstance(reasons, list):
        print("; ".join(str(r) for r in reasons))
    else:
        print(out.strip()[-1000:])


def _write(target, body, payload):
    """Un appel PHP d'écriture ; vrai sur sa ligne OK et un code 0."""
    rc, out = target.php_admin(body, json.dumps(payload))
    if rc == 0 and re.search(r"^ERPLIBRE_SETUP_OK\b", out, re.M):
        return True
    _refused(out)
    return False


def _truthy(value):
    """Vrai comme une chaîne PHP : ni vide ni « 0 »."""
    return value not in ("", "0", None)


# Le tri de conf.class.php (setValues) : une constante MAIN_MODULE_* non
# vide est un onglet si elle porte _TABS_, une partie (TRIGGERS, CSS,
# HOOKS...) si elle finit par « _ » et des lettres seules, et sinon un
# module, dont le nom peut porter « _ ». Le nom est rendu tel que la
# constante le porte, en minuscules, sans les renommages historiques de
# conf.class.php (propale reste propale).
_MODULE_TAB = re.compile(r"^MAIN_MODULE_[0-9A-Z_]+_TABS_", re.I)
_MODULE_PART = re.compile(r"^MAIN_MODULE_[0-9A-Z_]+_[A-Z]+$", re.I)
_MODULE = re.compile(r"^MAIN_MODULE_([0-9A-Z_]+)$", re.I)


def active_modules(consts):
    """Noms triés des modules actifs parmi {constante: valeur}."""
    names = set()
    for key, value in consts.items():
        if not _truthy(value) or _MODULE_TAB.match(key):
            continue
        if _MODULE_PART.match(key):
            continue
        m = _MODULE.match(key)
        if m:
            names.add(m.group(1).lower())
    return sorted(names)


def read_state(entry, system, currencies=(), country="", province=""):
    """L'état relu de l'instance (voir _PHP_STATE), ou None après avoir dit
    pourquoi. « modules » y est la liste d'active_modules. Si `currencies`
    nomme des codes, « currencies » dit lesquels Dolibarr connaît (un code
    absent de la réponse compte pour inconnu) ; sinon la clé n'y est pas.
    Si `country` ou `province` (code de province) est donné, « places »
    dit {"country": bool, "state": bool} de ceux-là ; sinon la clé n'y est
    pas."""
    target = debug.Target(entry, system)
    rc, out = target.php_admin(
        _PHP_STATE,
        json.dumps(
            {
                "names": list(READ_CONSTS),
                "currencies": list(currencies),
                "country": country,
                "state": province,
            }
        ),
    )
    m = re.search(r"^ERPLIBRE_SETUP_STATE (\{.*\})$", out, re.M)
    if rc == 0 and m:
        try:
            state = json.loads(m.group(1))
            state["modules"] = active_modules(state.get("modules") or {})
            known = state.pop("currencies", None)
            if currencies:
                state["currencies"] = known if isinstance(known, dict) else {}
            places = state.pop("places", None)
            if country or province:
                state["places"] = places if isinstance(places, dict) else {}
            return state
        except (ValueError, AttributeError):
            pass
    _refused(out)
    return None


def plan(state, cfg, force_country=False, demo_again=False):
    """Les changements qui mènent l'instance relue (`state`) à `cfg`.

    Pur : ne lit ni n'écrit rien. Devise et langue vides suivent le pays de
    `cfg` (setup_config.effective) seulement quand ce pays est posé pour la
    première fois ou change ; sinon elles restent intactes. Une valeur vide
    ne produit rien, une valeur égale non plus. Si `state` porte
    « currencies » (read_state), une devise qu'il ne dit pas connue lève
    Refused ; s'il porte « places », un nouveau pays ou une province à
    écrire qu'il dit inconnus aussi. La TVA compare des booléens : une
    option absente vaut « non assujetti ». Lève Refused pour un pays déjà
    posé qui changerait alors que l'instance a des enregistrements, sauf
    `force_country`.

    Un module du préréglage ou de la liste libre absent de « modules »
    donne un changement « module » (MAIN_MODULE_<NOM> : "" → "1") ; aucun
    n'est retiré. L'API demandée donne un changement « api » si le module
    api est éteint, ou si `state` porte « api_key » faux (clé absente de
    private/, que main relève). La démonstration demandée donne un
    changement « demo » si la marque diffère, ou toujours avec
    `demo_again`.

    Une démonstration qui remplace la base (Demo.replaces_base) écarte
    pays, province, société et modules : la base chargée les écraserait.
    Quand elle tourne, l'API se refait par-dessus la nouvelle base."""
    demo = cfg.get("demo") or "none"
    old_demo = state.get("demo") or ""
    demo_runs = demo != "none" and (demo != old_demo or demo_again)
    replaces = demo in DEMOS and DEMOS[demo].replaces_base
    changes = []
    if not replaces:
        changes = _base_changes(state, cfg, force_country)
    active = set(state.get("modules") or ())
    if cfg.get("api"):
        if replaces and demo_runs:
            changes.append(Change("api", "api", "replaced", "on"))
        elif "api" not in active:
            changes.append(Change("api", "api", "off", "on"))
        elif not state.get("api_key", True):
            changes.append(Change("api", "api", "no key", "on"))
    if demo_runs:
        changes.append(Change("demo", DEMO_CONST, old_demo, demo))
    return changes


def _base_changes(state, cfg, force_country):
    """Pays, province, société, devise, langue, TVA et modules de plan."""
    consts = state.get("consts") or {}
    changes = []
    old_country = state.get("country") or ""
    country = cfg.get("country") or ""
    country_changed = bool(country) and country != old_country
    places = state.get("places") or {}
    if country_changed and places.get("country") is False:
        raise Refused(t("Unknown country: %s") % country)
    if country_changed:
        cfg = setup_config.effective(cfg)
    if country_changed:
        records = {k: n for k, n in (state.get("counts") or {}).items() if n}
        if old_country and records and not force_country:
            raise Refused(
                t(
                    "The country is already %s and the instance holds"
                    " records (%s): --force-country changes it anyway."
                )
                % (
                    old_country,
                    ", ".join("%s: %s" % kv for kv in sorted(records.items())),
                )
            )
        changes.append(Change("country", COUNTRY_CONST, old_country, country))
    old_state = state.get("state") or ""
    new_state = cfg.get("state") or ""
    # Une province se résout dans son pays : un nouveau pays la réécrit, ou
    # l'efface s'il n'en donne pas (new ""), car l'ancienne désigne alors
    # une province d'un autre pays. Même pays sans province : intacte.
    old_raw = old_state or consts.get(STATE_CONST, "")
    if new_state and (new_state != old_state or country_changed):
        if places.get("state") is False:
            raise Refused(
                t("Unknown state %s in country %s.")
                % (new_state, country or old_country or "?")
            )
        changes.append(Change("state", STATE_CONST, old_state, new_state))
    elif country_changed and not new_state and old_raw:
        changes.append(Change("state", STATE_CONST, old_raw, ""))
    pairs = [
        (const, cfg["company"].get(key) or "")
        for key, const in COMPANY_CONSTS.items()
    ]
    pairs += [(const, cfg.get(key) or "") for key, const in OTHER_CONSTS]
    known = state.get("currencies")
    for const, new in pairs:
        old = consts.get(const, "")
        if not new or new == old:
            continue
        if (
            const == "MAIN_MONNAIE"
            and known is not None
            and not known.get(new)
        ):
            raise Refused(t("Unknown currency: %s") % new)
        changes.append(Change("const", const, old, new))
    vat = bool(cfg.get("vat_subject"))
    old_vat = consts.get(VAT_CONST, "")
    if vat != _truthy(old_vat):
        changes.append(
            Change("const", VAT_CONST, old_vat, "1" if vat else "0")
        )
    active = set(state.get("modules") or ())
    for name in setup_config.modules_of(cfg):
        if name not in active:
            changes.append(
                Change("module", MODULE_PREFIX + name.upper(), "", "1")
            )
    return changes


def module_name(change):
    """Le nom de module d'un changement « module », en minuscules."""
    return change.name[len(MODULE_PREFIX) :].lower()


def apply_country(target, cfg, drop_state=False):
    """Pays et province de `cfg` (configuration effective) ; `drop_state`
    efface la province si le pays change. Vrai si fait."""
    return _write(
        target,
        _PHP_COUNTRY,
        {
            "country": cfg.get("country") or "",
            "state": cfg.get("state") or "",
            "vat": bool(cfg.get("vat_subject")),
            "drop_state": bool(drop_state),
        },
    )


def apply_consts(target, changes):
    """Les changements de genre « const », dans l'ordre ; vrai si fait."""
    consts = [c for c in changes if c.kind == "const"]
    vat = [c.new == "1" for c in consts if c.name == VAT_CONST]
    return _write(
        target,
        _PHP_CONSTS,
        {
            "set": [[c.name, c.new] for c in consts],
            "vat": vat[0] if vat else None,
        },
    )


def apply_modules(target, classes):
    """activateModule pour chaque classe, dans l'ordre, en un appel PHP ;
    vrai si fait."""
    return _write(target, _PHP_MODULES, {"classes": list(classes)})


def apply_api(name, entry, root, system, rotate=False):
    """api.py enable pour l'utilisateur technique ; son code de sortie (0 si
    l'API répond avec la clé). La clé gardée dans private/ est reprise, sauf
    `rotate` : api.py ne la repose pas sur un utilisateur qu'il crée, et une
    base remplacée n'a plus l'utilisateur."""
    return api.enable(name, entry, API_LOGIN, rotate, root, system)


def _initdata(entry):
    return os.path.join(entry.get("code_root") or "", "dev", "initdata")


# Ce que les scripts de dev/initdata impriment quand ils échouent tout en
# sortant à 0, dans l'ordre : l'utilisateur « admin » absent (exit nu) ;
# « Error: » d'un tiers refusé ou d'un PHP CGI ; « Error <n> - » d'un
# produit refusé, collé au début de sa ligne ; « KO » d'une proposition ou
# d'une commande ; « err » d'une lecture refusée, imprimé sans retour à la
# ligne ; dol_print_error en ligne de commande (une ligne « > …: » puis le
# nom du script, quelle que soit la langue), et sa variante quand
# dolibarr_main_prod la masque. Une ligne qui réussit n'en porte aucun.
_DEMO_FAILURE = re.compile(
    r'A user with login "admin"'
    r"|^Error:"
    r"|Error -?\d+ - "
    r"| KO\b"
    r"|^(?:err)+(?![a-z])"
    r"|> [^\n]*:\n\S*generate-[\w-]+\.php$"
    r"|failed after a technical error",
    re.M,
)
# Genre de script -> table dont read_state compte les lignes.
_DEMO_TABLES = {"thirdparty": "societe", "invoice": "facture"}


def _guard_rights(m):
    """L'affectation « $user->rights->… = v » de `m`, précédée de la
    création de chaque objet intermédiaire absent."""
    indent, path, value = m.groups()
    parts = path.split("->")
    lines = []
    for i in range(1, len(parts)):
        obj = "$user->rights->" + "->".join(parts[:i])
        lines.append(
            "%sif (!isset(%s) || !is_object(%s)) { %s = new stdClass(); }"
            % (indent, obj, obj, obj)
        )
    lines.append("%s$user->rights->%s = %s;" % (indent, path, value))
    return "\n".join(lines)


# Ce que les scripts de dev/initdata supposent de la base de démonstration
# officielle ou d'une version passée, et que initdata_generator corrige
# pour une instance neuve : (motif, remplacement).
_INITDATA_FIXES = (
    # User::loadRights ne charge aucun droit *_advance sans
    # MAIN_USE_ADVANCED_PERMS : l'objet intermédiaire reste null, et PHP 8
    # arrête le script sur « Attempt to assign property … on null ».
    (
        re.compile(
            r"^([ \t]*)\$user->rights->(\w+(?:->\w+)+)\s*=\s*([^;\n]+);",
            re.M,
        ),
        _guard_rights,
    ),
    # L'auteur de chaque document est tiré parmi des ids de la base de
    # démonstration (1 ou 2, 12, 13 ou 16) : sur une instance neuve, ils
    # n'existent pas ou désignent l'utilisateur de l'API, en lecture seule,
    # et la validation rend ErrorPermissionDenied. $user est le login
    # « admin », chargé avec ses droits.
    (re.compile(r"\$fuser->fetch\([^;\n]*\);"), "$fuser->fetch($user->id);"),
    # La numérotation des commandes lit $object->date ; le script ne pose
    # que date_commande, la référence perd son année-mois et la suivante
    # reprend le même numéro (Duplicate entry … uk_commande_ref).
    (
        re.compile(r"^([ \t]*)(\$object->date_commande\s*=\s*[^;\n]+;)", re.M),
        r"\1\2\n\1$object->date = $object->date_commande;",
    ),
)
# Le dossier du script, tel que les scripts de dev/initdata l'écrivent.
_SCRIPT_DIR = re.compile(r"__DIR__|dirname\(__FILE__\)")


def initdata_generator(source, folder):
    """Le source d'un generate-*.php adapté à une instance neuve par
    _INITDATA_FIXES, ou None s'il n'y a rien à adapter.

    La copie tourne hors de `folder` : __DIR__ et dirname(__FILE__) y
    deviennent `folder`, d'où le script charge master.inc.php."""
    patched = source
    for pattern, replacement in _INITDATA_FIXES:
        patched = pattern.sub(replacement, patched)
    if patched == source:
        return None
    return _SCRIPT_DIR.sub(lambda _m: _php_str(folder), patched)


def _php_str(text):
    """`text` en chaîne PHP entre apostrophes."""
    return "'%s'" % text.replace("\\", "\\\\").replace("'", "\\'")


def _generator_path(folder, script, workdir):
    """Le chemin du generate-*.php à lancer : l'original, ou sa copie
    initdata_generator écrite dans `workdir` sous le même nom."""
    original = os.path.join(folder, script)
    try:
        with open(original, encoding="utf-8") as fh:
            source = fh.read()
    except OSError:
        return script
    patched = initdata_generator(source, folder)
    if patched is None:
        return script
    copy = os.path.join(workdir, script)
    with open(copy, "w", encoding="utf-8") as fh:
        fh.write(patched)
    return copy


def apply_demo_generated(name, entry, root, system, counts=DEMO_COUNTS):
    """Chaque generate-<genre>.php de `counts`, dans l'ordre, lancé depuis
    dev/initdata ; puis la marque ERPLIBRE_SETUP_DEMO = generated.

    Un script échoue sur un code non nul ou sur _DEMO_FAILURE dans sa
    sortie. Les tiers et les factures, comptés avant et après, doivent
    avoir augmenté. Au premier échec, rien de plus ne tourne et la marque
    n'est pas posée ; vrai si fait."""
    before = read_state(entry, system)
    if before is None:
        return False
    folder = _initdata(entry)
    with tempfile.TemporaryDirectory(prefix="erplibre-initdata-") as work:
        for kind, count in counts.items():
            script = "generate-%s.php" % kind
            path = _generator_path(folder, script, work)
            print("php %s %d" % (script, count), flush=True)
            rc, out = system.run(
                [
                    "sh",
                    "-c",
                    "cd %s && exec php %s %d"
                    % (shlex.quote(folder), shlex.quote(path), count),
                ]
            )
            if rc or _DEMO_FAILURE.search(out):
                print(t("Demo script failed: %s") % script)
                print(out.strip()[-1000:])
                return False
    after = read_state(entry, system)
    if after is None:
        return False
    for kind, table in _DEMO_TABLES.items():
        old = (before.get("counts") or {}).get(table, 0)
        new = (after.get("counts") or {}).get(table, 0)
        if counts.get(kind) and new <= old:
            print(
                t(
                    "The demo scripts added no records to %s (still %d):"
                    " the demo is not marked as done."
                )
                % (table, new)
            )
            return False
    return _write(
        debug.Target(entry, system),
        _PHP_DEMO,
        {"name": DEMO_CONST, "value": "generated"},
    )


def _generated_refusal(name, entry, root):
    """Pourquoi la démonstration générée est impossible ici, ou None."""
    if entry.get("mode") != "dev" or entry.get("runtime") == "container":
        return t("Generated demo data needs a native development instance.")
    folder = _initdata(entry)
    if not os.path.isdir(folder):
        return (
            t(
                "Generated demo data needs %s, which only the development"
                " checkout has."
            )
            % folder
        )
    login = entry.get("admin_login", "admin")
    if login != "admin":
        reason = t('Generated demo data needs the login "admin"; %s uses %s.')
        return reason % (name, login)
    return None


def _official_refusal(name, entry, root):
    """Pourquoi la démonstration officielle est impossible ici, ou None :
    demo_official.refusal, contre la version de l'épinglage de `root`."""
    from script.dolibarr import demo_official

    try:
        version = lib_dolibarr.read_pin(root)["version"]
    except lib_dolibarr.PinError as e:
        return t("Dolibarr pin unreadable: %s") % e
    code_root = entry.get("code_root") or ""
    return demo_official.refusal(entry, code_root, version) or None


def apply_demo_official(name, entry, root, system):
    """demo_official.load vers la version de l'épinglage ; vrai si fait."""
    from script.dolibarr import demo_official

    try:
        version = lib_dolibarr.read_pin(root)["version"]
    except lib_dolibarr.PinError as e:
        print(t("Dolibarr pin unreadable: %s") % e)
        return False
    stamp = backup._now()
    return demo_official.load(name, entry, system, root, version, stamp) == 0


# Une démonstration : refusal(nom, fiche, racine) rend un motif ou None,
# vérifié avant toute écriture ; action(nom, fiche, racine, système) rend
# vrai si faite ; replaces_base dit qu'elle remplace la base, ce qui écarte
# du plan pays, société et modules, et fait passer l'API après elle.
Demo = collections.namedtuple("Demo", "refusal action replaces_base")
DEMOS = {
    "generated": Demo(_generated_refusal, apply_demo_generated, False),
    "official": Demo(_official_refusal, apply_demo_official, True),
}


def _site_answers(entry, system):
    """Vrai si le site de l'instance répond, même par une erreur client."""
    base, host = fleet._local_base(entry)
    code, _body = system.http(base + "/", host, {})
    return 0 < code < 500


def read_module_info(entry, system, classes, country):
    """{classe: {"depends": [...], "conflictwith": [...]} ou None} des
    classes et de leurs dépendances (voir _PHP_MODINFO), ou None après
    avoir dit pourquoi."""
    rc, out = debug.Target(entry, system).php_admin(
        _PHP_MODINFO,
        json.dumps({"classes": list(classes), "country": country}),
    )
    m = re.search(r"^ERPLIBRE_SETUP_MODINFO (\{.*\})$", out, re.M)
    if rc == 0 and m:
        try:
            info = json.loads(m.group(1))
            if isinstance(info, dict):
                return info
        except ValueError:
            pass
    _refused(out)
    return None


def conflicts(info, planned, active):
    """[(classe, classe désactivée)] que l'activation de `planned` (classes)
    provoquerait. Une classe activée l'est avec ses dépendances, sauf celles
    déjà actives, qu'activateModule ne réinitialise pas ; chacune désactive
    sa liste « conflictwith » si ce module est actif ou activé ici.
    `active` : noms de modules actifs, en minuscules."""
    info = {k.lower(): v for k, v in info.items() if isinstance(v, dict)}
    turned_on, queue = [], list(planned)
    while queue:
        cls = queue.pop(0)
        low = cls.lower()
        if low in (c.lower() for c in turned_on) or low[3:] in active:
            continue
        turned_on.append(cls)
        queue += (info.get(low) or {}).get("depends", [])
    on = {c.lower() for c in turned_on}
    found = []
    for cls in turned_on:
        for other in (info.get(cls.lower()) or {}).get("conflictwith", []):
            low = other.lower()
            if low != cls.lower() and (low[3:] in active or low in on):
                found.append((cls, other))
    return found


def prepare(name, entry, system, changes, state, cfg, root):
    """Ce que les étapes exigent hors de la base, vérifié avant toute
    écriture : la classe de chaque module à activer, qu'aucun n'en
    désactive un autre, un site qui répond pour l'API, une démonstration
    possible sur cette instance. Rend {module: classe} ; lève Refused,
    module.Unreachable si l'inventaire des modules ne se lit pas, Failed si
    les descripteurs ne se lisent pas."""
    names = [module_name(c) for c in changes if c.kind == "module"]
    classes = module.find_classes(entry, system, names) if names else {}
    unknown = [n for n in names if classes[n] is None]
    if unknown:
        raise Refused(t("No module %s on %s.") % (", ".join(unknown), name))
    if names:
        planned = [classes[n] for n in names]
        country = cfg.get("country") or state.get("country") or ""
        info = read_module_info(entry, system, planned, country)
        if info is None:
            raise Failed()
        active = set(state.get("modules") or ())
        found = conflicts(info, planned, active)
        if found:
            raise Refused(
                "\n".join(
                    t(
                        "%s would deactivate %s: Dolibarr does not run them"
                        " together; nothing was changed."
                    )
                    % pair
                    for pair in found
                )
            )
    if any(c.kind == "api" for c in changes) and not _site_answers(
        entry, system
    ):
        raise Refused(
            t("%s does not answer: start it first (run.py start).") % name
        )
    for change in changes:
        if change.kind != "demo":
            continue
        if change.new not in DEMOS:
            raise Refused(t("Demo %s is not available.") % change.new)
        reason = DEMOS[change.new].refusal(name, entry, root)
        if reason:
            raise Refused(reason)
    return classes


def steps(name, entry, root, system, cfg, changes, classes):
    """[(étape, action)] du plan, dans l'ordre d'application : pays et
    province, société, modules, API, démonstration. Les modules suivent le
    pays : activateModule filtre leurs dépendances par le pays de $mysoc.
    Une démonstration qui remplace la base passe avant l'API, qui se refait
    dans la base chargée. Chaque action rend vrai si elle a réussi."""
    target = debug.Target(entry, system)
    kinds = {c.kind for c in changes}
    drop = any(c.kind == "state" and c.new == "" for c in changes)
    out = []
    if kinds & {"country", "state"}:
        out.append(
            (
                "country",
                lambda: apply_country(
                    target, setup_config.effective(cfg), drop
                ),
            )
        )
    if "const" in kinds:
        out.append(("company", lambda: apply_consts(target, changes)))
    mods = [classes[module_name(c)] for c in changes if c.kind == "module"]
    if mods:
        out.append(("modules", lambda: apply_modules(target, mods)))
    later = []
    if "api" in kinds:
        rotate = any(c.kind == "api" and c.old == "replaced" for c in changes)
        later.append(
            (
                "api",
                lambda: apply_api(name, entry, root, system, rotate) == 0,
            )
        )
    demo = [DEMOS[c.new] for c in changes if c.kind == "demo"]
    if demo:
        step = ("demo", lambda: demo[0].action(name, entry, root, system))
        later.insert(0 if demo[0].replaces_base else len(later), step)
    return out + later


def apply(plan_steps):
    """Les étapes dans l'ordre ; s'arrête à la première qui échoue et la
    nomme. Vrai si toutes ont réussi. Les étapes faites restent : la
    relance recalcule le plan depuis l'état relu et reprend là."""
    for step, action in plan_steps:
        if not action():
            print(
                t(
                    "Step %s failed; a rerun of setup.py resumes from the"
                    " state of the instance."
                )
                % step
            )
            return False
    return True


def show(entry, system):
    """--show : l'état relu, en JSON ; 0, ou 1 s'il est illisible."""
    state = read_state(entry, system)
    if state is None:
        return 1
    print(json.dumps(state, ensure_ascii=False, indent=2, sort_keys=True))
    return 0


def _shown(value):
    return json.dumps(value, ensure_ascii=False)


def _load_config(path, stdin):
    """La configuration normalisée, ou None après avoir dit pourquoi."""
    try:
        if path == "-":
            text = (stdin or sys.stdin).read()
        else:
            with open(path, encoding="utf-8") as f:
                text = f.read()
        raw = json.loads(text)
    except (OSError, ValueError) as e:
        print(t("Unreadable configuration: %s") % e)
        return None
    if not isinstance(raw, dict):
        print(
            t("Unreadable configuration: %s") % t("a JSON object is expected.")
        )
        return None
    return setup_config.normalize(raw)


def build_parser():
    parser = argparse.ArgumentParser(
        formatter_class=argparse.RawDescriptionHelpFormatter,
        description=__doc__,
    )
    parser.add_argument("--instance", required=True)
    source = parser.add_mutually_exclusive_group(required=True)
    source.add_argument("--config", metavar="FILE")
    source.add_argument("--show", action="store_true")
    parser.add_argument("--dry-run", action="store_true")
    parser.add_argument("--confirm", default="")
    parser.add_argument("--force-country", action="store_true")
    parser.add_argument("--demo-again", action="store_true")
    return parser


def configure(name, entry, root, system, cfg, args):
    """Relit l'instance, planifie, vérifie, puis applique `cfg` (validée) ;
    le code de sortie de main."""
    asked = {cfg["currency"], setup_config.effective(cfg)["currency"]}
    state = read_state(
        entry,
        system,
        sorted(c for c in asked if c),
        cfg.get("country") or "",
        cfg.get("state") or "",
    )
    if state is None:
        return 1
    state["api_key"] = bool(api._read_key(api._key_path(root, name)))
    try:
        changes = plan(state, cfg, args.force_country, args.demo_again)
        classes = prepare(name, entry, system, changes, state, cfg, root)
    except Refused as e:
        print(e)
        return 2
    except module.Unreachable:
        print(module._unreachable(name))
        return 1
    except Failed:
        return 1
    demo = DEMOS.get(cfg.get("demo"))
    if demo and demo.replaces_base:
        print(
            t(
                "Demo %s replaces the database: the company, country and"
                " modules of the configuration are not applied."
            )
            % cfg["demo"]
        )
    if not changes:
        print(t("Nothing to change."))
        return 0
    print(t("Changes:"))
    for change in changes:
        print(
            "  %s: %s → %s"
            % (change.name, _shown(change.old), _shown(change.new))
        )
    if args.dry_run:
        return 0
    if not apply(steps(name, entry, root, system, cfg, changes, classes)):
        return 1
    print(t("Setup of %s applied.") % name)
    return 0


def main(argv=None, root=None, system=None, stdin=None):
    args = build_parser().parse_args(argv)
    root = root or ROOT
    system = system or api.System()
    try:
        known = lib_dolibarr.load_registry(root)
    except lib_dolibarr.RegistryError as e:
        print(t("Dolibarr registry unreadable: %s") % e)
        return 2
    name = args.instance
    entry = known.get(name)
    if entry is None:
        print(t("No instance named %s.") % name)
        return 2
    if args.show:
        return show(entry, system)
    cfg = _load_config(args.config, stdin)
    if cfg is None:
        return 2
    errors = setup_config.validate(cfg)
    if errors:
        for error in errors:
            print(error)
        return 2
    if (
        entry.get("mode") == "prod"
        and not args.dry_run
        and args.confirm != name
    ):
        print(t("%s is a production: retype its name with --confirm.") % name)
        return 2
    return configure(name, entry, root, system, cfg, args)


if __name__ == "__main__":
    sys.exit(main())
