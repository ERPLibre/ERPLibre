#!/usr/bin/env python3
# © 2026 TechnoLibre (http://www.technolibre.ca)
# License AGPL-3.0 or later (http://www.gnu.org/licenses/agpl)
"""Chaque phrase que le déploiement local affiche a sa traduction.

Le moteur (`script/deploy_local`) ne traduit rien : ses erreurs, ses
avertissements, ses descriptions d'étapes et ses titres de plans portent une
clé anglaise, que le menu et l'assistant passent à `t()`. Une clé absente de
`TRANSLATIONS` ne lève pas : `t()` rend la clé, et l'interface française
affiche de l'anglais sans que rien ne le signale.

Les clés se lisent dans l'arbre syntaxique des fichiers :

- le premier argument littéral de `t`, `tr`, `Message` et des exceptions
  du moteur ;
- les arguments nommés `description=` et `title=` ;
- l'argument `key`, `description` ou `title` d'une fonction des mêmes
  fichiers qui le transmet (`record.warn(clé)`, `_message_step(id, clé)`) ;
- les valeurs des tables de libellés (`_SERVICE_TITLES`, `SSL_CHOICES`,
  `_SHARED_KEYS`, `CATEGORY_LABELS`, `SECTION_LABELS`), et le libellé,
  second élément, des valeurs (id, clé) de `_F2B_WRITES`.
"""

import ast
import sys
import unittest
from pathlib import Path

RACINE = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(RACINE))

from script.deploy_local.probe import (  # noqa: E402
    CATEGORY_LABELS,
    SECTION_LABELS,
)
from script.todo.todo_i18n import TRANSLATIONS  # noqa: E402

MENU = RACINE / "script" / "todo" / "deploy_local_menu.py"
FICHIERS = sorted((RACINE / "script" / "deploy_local").glob("*.py")) + [
    MENU,
    RACINE / "script" / "todo" / "deploy_local_form.py",
]

# Les appels dont le premier argument est une clé.
APPELS = {
    "t",
    "tr",
    "Message",
    "DeployLocalError",
    "ValidationError",
    "MissingDependency",
    "ProbeError",
    "StepFailed",
    "DockerHubError",
    "CloudflareError",
    "CloudflareUnreachable",
}
NOMMES = {"description", "title"}
PARAMETRES = {"key", "description", "title"}
# Des fonctions dont un paramètre s'appelle « key » sans être une clé de
# traduction : option d'odoo.conf, variable d'environnement, entrée KeePass.
PAS_DES_CLES = {
    "get",
    "has",
    "set",
    "unset",
    "__init__",
    "pop_env_secret",
    "_dl_kdbx_lookup",
    "_flag",
    "_read_bool",
    "_read_int",
    "_read_text",
    "_unit_value",
    "_options",
    "_append",
}
# Les tables dont les valeurs passent par t().
TABLES = {
    "_SERVICE_TITLES",
    "SSL_CHOICES",
    "_SHARED_KEYS",
    "_F2B_WRITES",
    "CATEGORY_LABELS",
    "SECTION_LABELS",
}
# La description d'argparse : l'aide de la CLI reste en anglais.
HORS_TRADUCTION = {
    "ERPLibre local deployment engine (Docker or git clone, nginx, SSL),"
    " on this machine or an SSH host."
}


def _nom(fonction):
    if isinstance(fonction, ast.Name):
        return fonction.id
    if isinstance(fonction, ast.Attribute):
        return fonction.attr
    return None


def _texte(noeud):
    if isinstance(noeud, ast.Constant) and isinstance(noeud.value, str):
        return noeud.value
    return None


def _relais(arbres):
    """{fonction: {(rang, paramètre)}} des fonctions qui reçoivent une
    clé en paramètre ; le rang ne compte pas `self`."""
    relais = {}
    for arbre in arbres:
        for noeud in ast.walk(arbre):
            if not isinstance(noeud, ast.FunctionDef):
                continue
            if noeud.name in PAS_DES_CLES:
                continue
            noms = [a.arg for a in noeud.args.args]
            decalage = 1 if noms and noms[0] in ("self", "cls") else 0
            for rang, nom in enumerate(noms):
                if nom in PARAMETRES:
                    relais.setdefault(noeud.name, set()).add(
                        (rang - decalage, nom)
                    )
    return relais


def _cles_de_l_appel(appel, relais):
    nom = _nom(appel.func)
    if nom in APPELS and appel.args and _texte(appel.args[0]):
        yield _texte(appel.args[0])
    for mot in appel.keywords:
        if mot.arg in NOMMES and _texte(mot.value):
            yield _texte(mot.value)
    if nom in relais and nom not in APPELS:
        for rang, parametre in relais[nom]:
            if 0 <= rang < len(appel.args) and _texte(appel.args[rang]):
                yield _texte(appel.args[rang])
            for mot in appel.keywords:
                if mot.arg == parametre and _texte(mot.value):
                    yield _texte(mot.value)


def _cles_des_tables(noeud):
    cibles = [c.id for c in noeud.targets if isinstance(c, ast.Name)]
    if not set(cibles) & TABLES:
        return
    if isinstance(noeud.value, ast.Dict):
        for valeur in noeud.value.values:
            if _texte(valeur):
                yield _texte(valeur)
            elif isinstance(valeur, ast.Tuple) and len(valeur.elts) == 2:
                if _texte(valeur.elts[1]):
                    yield _texte(valeur.elts[1])
    elif isinstance(noeud.value, ast.Tuple):
        for paire in noeud.value.elts:
            if isinstance(paire, ast.Tuple) and len(paire.elts) == 2:
                if _texte(paire.elts[1]):
                    yield _texte(paire.elts[1])


def cles_employees():
    """{clé: premier emplacement « fichier:ligne »}."""
    arbres = {
        chemin: ast.parse(chemin.read_text(encoding="utf-8"))
        for chemin in FICHIERS
    }
    relais = _relais(arbres.values())
    cles = {}
    for chemin, arbre in arbres.items():
        lieu = chemin.relative_to(RACINE)
        for noeud in ast.walk(arbre):
            trouvees = []
            if isinstance(noeud, ast.Call):
                trouvees = _cles_de_l_appel(noeud, relais)
            elif isinstance(noeud, ast.Assign):
                trouvees = _cles_des_tables(noeud)
            for cle in trouvees:
                cles.setdefault(cle, "%s:%d" % (lieu, noeud.lineno))
    return cles


class TestTraductionsDuDeploiementLocal(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.cles = cles_employees()

    def test_le_controle_lit_bien_quelque_chose(self):
        """Une extraction vide passerait toujours."""
        self.assertGreater(len(self.cles), 300)
        self.assertIn("Deploy a workspace", self.cles)
        self.assertIn("Start the workspace", self.cles)
        # Une table relayée par variable (record.warn(clé, …)) compte aussi.
        self.assertIn(
            "Compose project {name} is also used by {path}", self.cles
        )
        # Une table dont la valeur est un couple (id d'étape, clé).
        self.assertIn("Write the host fail2ban jails", self.cles)
        # Les entrées de l'assistant et les libellés des sondes.
        self.assertIn("Deploy - Inspect host (probes)", self.cles)
        self.assertIn("Probing {target}…", self.cles)
        self.assertTrue(set(CATEGORY_LABELS.values()) <= set(self.cles))
        self.assertTrue(set(SECTION_LABELS.values()) <= set(self.cles))

    def test_l_entree_keepass_n_est_pas_une_cle(self):
        """`_dl_kdbx_probe_lookup(entry)` reçoit le titre d'une entrée du
        coffre : son paramètre ne s'appelle ni `key` ni `title`, donc
        aucun littéral qu'on lui passe n'est lu comme une clé."""
        arbre = ast.parse(MENU.read_text(encoding="utf-8"))
        passes = {
            _texte(a)
            for n in ast.walk(arbre)
            if isinstance(n, ast.Call)
            and _nom(n.func) == "_dl_kdbx_probe_lookup"
            for a in list(n.args) + [k.value for k in n.keywords]
            if _texte(a)
        }
        self.assertIn("_dl_kdbx_probe_lookup", ast.dump(arbre))
        self.assertNotIn("_dl_kdbx_probe_lookup", _relais([arbre]))
        self.assertFalse(passes & set(self.cles), passes)

    def test_chaque_cle_a_sa_traduction(self):
        manques = sorted(
            "%s  (%s)" % (cle, lieu)
            for cle, lieu in self.cles.items()
            if cle not in TRANSLATIONS and cle not in HORS_TRADUCTION
        )
        self.assertEqual([], manques)

    def test_les_entrees_du_menu_portent_leur_icone(self):
        """L'icône précède le libellé dans les deux langues, comme les
        entrées du menu SSH voisin."""
        for cle in self.cles:
            if not cle.startswith("Deploy - ") or cle == (
                "Deploy - Assistant"
            ):
                continue
            entree = TRANSLATIONS[cle]
            icone = entree["fr"].split(" ", 1)[0]
            self.assertFalse(icone[:1].isalnum(), cle)
            self.assertEqual(icone + " " + cle, entree["en"], cle)

    def test_les_entrees_du_menu_ne_disent_pas_local(self):
        """Le menu sert cette machine comme un hôte distant : ni ses
        entrées ni le titre de l'assistant ne le qualifient de local."""
        entrees = [c for c in self.cles if c.startswith("Deploy - ")]
        self.assertGreater(len(entrees), 30)
        for cle in entrees:
            for langue, texte in TRANSLATIONS[cle].items():
                self.assertNotIn("local", texte.lower(), (cle, langue))


if __name__ == "__main__":
    unittest.main()
