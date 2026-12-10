#!/usr/bin/env python3
# © 2026 TechnoLibre (http://www.technolibre.ca)
# License AGPL-3.0 or later (http://www.gnu.org/licenses/agpl)
"""Les fiches des outils externes et le moteur qui les lit.

Deux parties :

- le REGISTRE, parcouru fiche par fiche (subTest) : fiche valide, licence
  libre, images épinglées, sommes sha256 présentes, gabarit qui cite
  l'interface, les ports et les images, deux langues dans chaque Texte,
  ports par défaut uniques et dans le bloc de leur catégorie, catégories
  intrusives marquées, aucun Google Chrome nulle part ; les crochets d'une
  fiche rendent ce que le moteur attend ;
- les fonctions pures du moteur et la garde des outils intrusifs, sur des
  fiches inventées et des dossiers temporaires.

Les adresses et les noms sont ceux que les RFC réservent à la
documentation ou aux essais (192.0.2.0/24, 2001:db8::/32, .test).
"""

import contextlib
import io
import json
import os
import re
import shutil
import sys
import tarfile
import tempfile
import unittest
import zipfile
from pathlib import Path
from unittest import mock

from script.todo import external_tools as et
from script.todo import external_tools_moteur as mo
from script.todo import external_tools_spec as spec
from script.todo.external_tools_spec import (
    Admin,
    Ailleurs,
    Binaire,
    Conteneur,
    Git,
    ImageLocale,
    Npm,
    Outil,
    Paquet,
    Perso,
    Port,
    Question,
    Secret,
    Service,
    Texte,
    Venv,
)
from script.todo.external_tools_specs import REGISTRE, choix_menu

RACINE = Path(et.RACINE)
SPECS = RACINE / "script" / "todo" / "external_tools_specs"
CONF = RACINE / "conf" / "external_tools"
# Les marques d'un navigateur autre que le Chromium d'une distribution :
# Google Chrome, Chrome for Testing et ce qui le télécharge ou l'embarque.
CHROME = re.compile(
    r"google-chrome|chrome-for-testing|chrome-headless-shell|/opt/google/"
    r"|puppeteer/puppeteer|@puppeteer/browsers|-with-browser",
    re.I,
)
# Les modes npm installés hors du moteur, par un menu sur mesure, et qui
# téléchargent leur propre navigateur : des exceptions NOMMÉES à la règle du
# Chromium de la distribution. Aucune : le moteur installe tout mode npm
# avec PUPPETEER_SKIP_DOWNLOAD, et chaque menu sur mesure à mode npm donne
# ici l'environnement de son installation.
EXCEPTIONS_NAVIGATEUR = set()
ENVIRONNEMENTS_NPM_SUR_MESURE = {("wec", "npm"): et.environnement_npm}

# Une cible d'essai par genre de cible, pour appeler les crochets.
CIBLES_ESSAI = {
    "url": "https://exemple.test/",
    "hote": "exemple.test",
    "tls": "exemple.test:443",
    "fichier": "/tmp/acces.log",
    "domaine": "exemple.test",
    "aucune": "",
}


def _outil(**champs):
    """Une fiche inventée, valide, modifiable champ par champ."""
    base = dict(
        cle="essai",
        libelle="Essai",
        resume=Texte(en="A test tool", fr="Un outil d'essai"),
        categorie="liens",
        rang=10,
        genre="cli",
        licence="MIT",
        modes=(Conteneur(image="docker.io/exemple/essai:1.2.3"),),
        arguments=lambda c: ([c.cible, "--out", c.sortie(".json")], {}),
    )
    base.update(champs)
    return Outil(**base)


class TestRegistre(unittest.TestCase):
    """Chaque fiche du registre, contrôlée une à une."""

    def test_le_registre_n_est_pas_vide(self):
        self.assertGreaterEqual(len(REGISTRE), 4)

    def test_chaque_module_est_une_categorie(self):
        modules = {p.stem for p in SPECS.glob("*.py") if p.stem[0] != "_"}
        self.assertEqual(modules, set(spec.CLES_CATEGORIES))
        self.assertEqual(set(spec.PLAGES_PORTS), set(spec.CLES_CATEGORIES))

    def test_chaque_fiche_est_valide(self):
        for cle, fiche in REGISTRE.items():
            with self.subTest(cle=cle):
                self.assertEqual(cle, fiche.cle)
                self.assertEqual(spec.valider_outil(fiche), [])

    def test_chaque_licence_est_libre(self):
        for cle, fiche in REGISTRE.items():
            with self.subTest(cle=cle):
                self.assertTrue(spec.licence_libre(fiche.licence))
                for image in spec.images_outil(fiche):
                    licence = fiche.licences_images.get(image, fiche.licence)
                    self.assertTrue(spec.licence_libre(licence), image)

    def test_chaque_image_est_epinglee(self):
        for cle, fiche in REGISTRE.items():
            for image in spec.images_outil(fiche):
                with self.subTest(cle=cle, image=image):
                    if image.startswith("erplibre/"):
                        continue
                    self.assertTrue(spec.image_epinglee(image))

    def test_chaque_binaire_porte_ses_sommes(self):
        for cle, fiche in REGISTRE.items():
            for mode in fiche.modes:
                if mode.TYPE != "binaire":
                    continue
                with self.subTest(cle=cle, mode=mode.nom):
                    for arch in mode.archs.values():
                        self.assertRegex(
                            mode.sha256.get(arch, ""), r"^[0-9a-f]{64}$"
                        )

    def test_chaque_texte_porte_les_deux_langues(self):
        for cle, fiche in REGISTRE.items():
            for texte in spec.textes(fiche):
                with self.subTest(cle=cle, texte=texte):
                    if isinstance(texte, str):
                        continue
                    self.assertTrue(texte.en.strip())
                    self.assertTrue(texte.fr.strip())

    def test_chaque_gabarit_cite_interface_ports_et_images(self):
        for cle, fiche in REGISTRE.items():
            if not fiche.service:
                continue
            with self.subTest(cle=cle):
                gabarit = CONF / cle / "docker-compose.yml"
                self.assertTrue(gabarit.is_file(), gabarit)
                texte = gabarit.read_text(encoding="utf-8")
                self.assertIn("${" + fiche.service.bind, texte)
                for port in fiche.service.ports:
                    self.assertIn("${" + port.variable, texte)
                for image in fiche.service.images:
                    self.assertIn(f"image: {image}", texte)

    def test_une_image_de_service_construite_ici_n_est_jamais_tiree(self):
        """Le gabarit d'un service à image_locale cite son étiquette avec
        « pull_policy: never » et sans « build: » : c'est le moteur qui la
        construit, par « build », avant « up »."""
        for cle, fiche in REGISTRE.items():
            locale = mo.image_service_locale(fiche)
            if not locale:
                continue
            with self.subTest(cle=cle):
                texte = (CONF / cle / "docker-compose.yml").read_text("utf-8")
                self.assertIn(f"image: {locale}", texte)
                self.assertIn("pull_policy: never", texte)
                self.assertNotRegex(texte, r"(?m)^\s*build:")
                self.assertTrue((CONF / cle / "Dockerfile").is_file())

    def test_chaque_image_locale_a_son_dockerfile_epingle(self):
        for cle, fiche in REGISTRE.items():
            modes = list(fiche.modes)
            if fiche.service and fiche.service.image_locale:
                modes.append(fiche.service.image_locale)
            for mode in modes:
                if mode.TYPE != "image_locale":
                    continue
                with self.subTest(cle=cle):
                    dockerfile = CONF / cle / "Dockerfile"
                    self.assertTrue(dockerfile.is_file())
                    texte = dockerfile.read_text(encoding="utf-8")
                    for base in re.findall(r"^FROM\s+(\S+)", texte, re.M):
                        self.assertTrue(spec.image_epinglee(base), base)

    def test_les_ports_par_defaut_sont_uniques_et_dans_leur_bloc(self):
        vus = {}
        for cle, fiche in REGISTRE.items():
            debut, fin = spec.PLAGES_PORTS[fiche.categorie]
            for variable, defaut in spec.ports_defaut(fiche):
                if (cle, variable) in spec.PORTS_HERITES:
                    self.assertEqual(
                        spec.PORTS_HERITES[(cle, variable)], defaut
                    )
                    continue
                with self.subTest(cle=cle, variable=variable):
                    self.assertTrue(debut <= defaut <= fin, defaut)
                    self.assertNotIn(defaut, vus, vus.get(defaut))
                    vus[defaut] = (cle, variable)

    def test_les_plages_ne_se_chevauchent_pas(self):
        plages = sorted(spec.PLAGES_PORTS.values())
        for (_, fin), (debut, _) in zip(plages, plages[1:]):
            self.assertLess(fin, debut)

    def test_les_categories_intrusives_sont_marquees(self):
        for cle, fiche in REGISTRE.items():
            if fiche.categorie in spec.CATEGORIES_INTRUSIVES:
                with self.subTest(cle=cle):
                    self.assertTrue(fiche.intrusif)

    def test_les_projets_compose_sont_uniques(self):
        projets = [f.service.projet for f in REGISTRE.values() if f.service]
        self.assertEqual(len(projets), len(set(projets)))

    def test_aucun_google_chrome_dans_les_fiches_ni_les_dockerfiles(self):
        fichiers = list(SPECS.glob("*.py"))
        fichiers += list(CONF.glob("*/Dockerfile*"))
        fichiers += list(CONF.glob("*/docker-compose.yml"))
        for chemin in fichiers:
            with self.subTest(fichier=chemin.name):
                texte = chemin.read_text(encoding="utf-8")
                self.assertIsNone(CHROME.search(texte))

    def test_chaque_mode_npm_laisse_le_navigateur_au_moteur(self):
        """Un mode npm installé par le moteur ne télécharge aucun
        navigateur ; un menu sur mesure qui en installe un figure dans
        EXCEPTIONS_NAVIGATEUR."""
        for cle, fiche in REGISTRE.items():
            for mode in fiche.modes:
                if mode.TYPE != "npm":
                    continue
                with self.subTest(cle=cle, mode=mode.nom):
                    if (cle, mode.nom) in EXCEPTIONS_NAVIGATEUR:
                        continue
                    if fiche.menu:
                        env = ENVIRONNEMENTS_NPM_SUR_MESURE[(cle, mode.nom)]()
                    else:
                        env = mo.environnement_mode(cle, mode)
                    self.assertEqual(env["PUPPETEER_SKIP_DOWNLOAD"], "true")

    def test_le_registre_suit_l_ordre_du_menu(self):
        """Le nettoyage et les ports réservés parcourent le registre : leur
        ordre est celui des entrées du menu."""
        menu = [
            c["kwargs"]["cle"]
            for c in choix_menu(REGISTRE)
            if c.get("method") == "_ext_outil"
        ]
        self.assertEqual(list(REGISTRE), menu)
        self.assertEqual(list(et.OUTILS), menu)
        # Les quatre outils historiques gardent leur ordre relatif, quels
        # que soient les outils qu'une catégorie intercale.
        historiques = ["web_check", "testssl", "asqatasun", "wec"]
        self.assertEqual(
            [cle for cle in menu if cle in historiques], historiques
        )

    def test_chaque_menu_existe(self):
        from script.todo.todo import TODO

        for cle, fiche in REGISTRE.items():
            with self.subTest(cle=cle):
                menu = fiche.menu or spec.MENUS_PAR_GENRE[fiche.genre]
                self.assertTrue(hasattr(TODO, menu), menu)

    def test_les_crochets_rendent_ce_que_le_moteur_attend(self):
        """Pour chaque mode de chaque fiche générique : `arguments` rend
        des chaînes et des variables, `fichiers` des noms simples."""
        for cle, fiche in REGISTRE.items():
            if fiche.menu or not fiche.arguments:
                continue
            for mode in fiche.modes:
                with self.subTest(cle=cle, mode=mode.nom):
                    with tempfile.TemporaryDirectory() as dossier:
                        souche = os.path.join(dossier, "exemple.test_1")
                        ctx, _ = mo.contexte(
                            fiche,
                            mode,
                            CIBLES_ESSAI[fiche.cible],
                            spec.defauts(fiche),
                            souche,
                            navigateur="/usr/bin/chromium",
                        )
                        args, env = fiche.arguments(ctx)
                        self.assertTrue(
                            all(isinstance(a, str) for a in args), args
                        )
                        self.assertIsInstance(env, dict)
                        for nom in mo.fichiers_a_ecrire(fiche, ctx):
                            self.assertTrue(nom.startswith(souche + "."))

    def test_les_menus_sur_mesure_gardent_leurs_valeurs(self):
        """Noms de projet, modes retenus et images : les déploiements et
        state.json existants les citent."""
        self.assertEqual(
            et.MODES["testssl"], ("package", "source", "container")
        )
        self.assertEqual(et.MODES["wec"], ("npm", "container"))
        self.assertEqual(
            et.OUTILS["web_check"]["projet"], "erplibre_web_check"
        )
        self.assertEqual(
            et.OUTILS["asqatasun"]["projet"], "erplibre_asqatasun"
        )
        self.assertEqual(et.OUTILS["wec"]["projet"], "erplibre_wec")
        self.assertIsNone(et.OUTILS["testssl"]["projet"])
        self.assertEqual(et.OUTILS["testssl"]["images"], (et.IMAGE_TESTSSL,))
        self.assertEqual(et.OUTILS["wec"]["images"], (et.IMAGE_WEC,))
        self.assertEqual(
            et.OUTILS["asqatasun"]["ports"],
            (("ASQATASUN_WEB_PORT", 8080), ("ASQATASUN_API_PORT", 8081)),
        )


class TestTraductions(unittest.TestCase):
    """Les chaînes du moteur passent par todo_i18n : chaque clé existe, en
    français et en anglais. Les chaînes propres à un outil sont des Texte."""

    def test_les_cles_du_moteur_sont_traduites(self):
        import ast

        from script.todo import external_tools_generique as generique
        from script.todo import external_tools_menu as menu
        from script.todo.todo_i18n import TRANSLATIONS

        cles = [titre for _, titre in spec.CATEGORIES]
        cles += list(generique.LIBELLES_TYPE.values())
        cles += list(generique.EFFETS_TYPE.values())
        cles += list(generique.REFUS_OPTION.values())
        cles += list(menu.LIBELLES_CATEGORIE.values())
        for fiche in REGISTRE.values():
            if fiche.service:
                cles += [
                    p.question
                    for p in fiche.service.ports
                    if isinstance(p.question, str)
                ]
        arbre = ast.parse(Path(generique.__file__).read_text("utf-8"))
        for noeud in ast.walk(arbre):
            if (
                isinstance(noeud, ast.Call)
                and isinstance(noeud.func, ast.Name)
                and noeud.func.id == "t"
                and noeud.args
                and isinstance(noeud.args[0], ast.Constant)
            ):
                cles.append(noeud.args[0].value)
        manquantes = sorted({c for c in cles if c not in TRANSLATIONS})
        self.assertEqual(manquantes, [])


class TestMenuGenere(unittest.TestCase):
    def test_une_entree_par_outil_et_le_nettoyage(self):
        choix = choix_menu(REGISTRE)
        outils = [c for c in choix if c.get("method") == "_ext_outil"]
        self.assertEqual(len(outils), len(REGISTRE))
        self.assertEqual(choix[-1]["method"], "_ext_nettoyer")

    def test_une_categorie_vide_n_a_pas_d_intertitre(self):
        from script.todo.external_tools_specs import par_categorie

        registre = {"essai": _outil()}
        self.assertEqual([c for c, _, _ in par_categorie(registre)], ["liens"])

    def test_le_rang_ordonne_une_categorie(self):
        from script.todo.external_tools_specs import par_categorie

        registre = {
            "b": _outil(cle="b", rang=20),
            "a": _outil(cle="a", rang=30),
            "c": _outil(cle="c", rang=10),
        }
        ((_, _, outils),) = par_categorie(registre)
        self.assertEqual([o.cle for o in outils], ["c", "b", "a"])


class TestControlesPurs(unittest.TestCase):
    def test_licences(self):
        self.assertTrue(spec.licence_libre("Apache-2.0 OR MIT"))
        self.assertTrue(spec.licence_libre("GPL-2.0-only WITH Classpath"))
        self.assertTrue(spec.licence_libre("(MIT OR SSPL-1.0)"))
        self.assertFalse(spec.licence_libre("SSPL-1.0"))
        self.assertFalse(spec.licence_libre("MIT AND SSPL-1.0"))
        self.assertFalse(spec.licence_libre("CC-BY-NC-ND-3.0"))
        self.assertFalse(spec.licence_libre(""))

    def test_images(self):
        epinglees = (
            "docker.io/library/postgres:16.4-alpine",
            "ghcr.io/exemple/outil:v3.11.1",
            "exemple/outil:20261124-stable",
            "registre.test:4567/a/b:v5.0.0",
            "exemple/outil@sha256:" + "0" * 64,
        )
        flottantes = (
            "exemple/outil",
            "exemple/outil:latest",
            "exemple/outil:stable",
            "docker.io/library/postgres:16",
            "docker.io/library/postgres:16-alpine",
            "exemple/outil:v3",
            "registre.test:4567/a/b",
        )
        for image in epinglees:
            self.assertTrue(spec.image_epinglee(image), image)
        for image in flottantes:
            self.assertFalse(spec.image_epinglee(image), image)

    def test_references_et_exigences(self):
        self.assertTrue(spec.reference_epinglee("v0.6.4"))
        self.assertTrue(spec.reference_epinglee("20260101"))
        self.assertTrue(
            spec.reference_epinglee("0123456789abcdef" * 2 + "0" * 8)
        )
        self.assertFalse(spec.reference_epinglee("main"))
        self.assertFalse(spec.reference_epinglee(""))
        for abrege in ("abc1234", "0123456789abcdef"):
            self.assertFalse(spec.reference_epinglee(abrege), abrege)
        self.assertTrue(spec.exigence_epinglee("locust==2.47.0"))
        self.assertTrue(spec.exigence_epinglee("uvicorn[standard]==0.30.1"))
        for flottante in ("locust>=2", "locust", "locust==", "locust~=2.4"):
            self.assertFalse(spec.exigence_epinglee(flottante), flottante)

    def test_durees(self):
        self.assertEqual(spec.duree_secondes("30s"), 30)
        self.assertEqual(spec.duree_secondes("10m"), 600)
        self.assertEqual(spec.duree_secondes("1h"), 3600)
        self.assertEqual(spec.duree_secondes("500ms"), 0.5)
        for mauvaise in ("", "10", "1d", "-5s", "5 s"):
            self.assertIsNone(spec.duree_secondes(mauvaise), mauvaise)

    def test_valider_option(self):
        entier = Question(
            "vus", Texte("Users", "Utilisateurs"), "int", 10, 1, 200
        )
        self.assertEqual(spec.valider_option(entier, "25"), (25, ""))
        self.assertEqual(spec.valider_option(entier, "x")[1], "nombre")
        self.assertEqual(spec.valider_option(entier, "0")[1], "petit")
        self.assertEqual(spec.valider_option(entier, "201")[1], "grand")
        duree = Question("duree", Texte("D", "D"), "duree", "30s", "1s", "10m")
        self.assertEqual(spec.valider_option(duree, "5m"), ("5m", ""))
        self.assertEqual(spec.valider_option(duree, "11m")[1], "grand")
        self.assertEqual(spec.valider_option(duree, "5")[1], "duree")
        choix = Question(
            "mode",
            Texte("M", "M"),
            "choix",
            "passif",
            choix=("passif", "actif"),
        )
        self.assertEqual(spec.valider_option(choix, "actif"), ("actif", ""))
        self.assertEqual(spec.valider_option(choix, "autre")[1], "choix")
        oui = Question("ok", Texte("O", "O"), "bool", False)
        self.assertEqual(spec.valider_option(oui, "o"), (True, ""))
        self.assertEqual(spec.valider_option(oui, "n"), (False, ""))
        self.assertEqual(spec.valider_option(oui, "peut-être")[1], "bool")
        texte = Question("x", Texte("X", "X"), "texte", "")
        self.assertEqual(spec.valider_option(texte, "a b")[0], "a b")
        self.assertEqual(spec.valider_option(texte, "a\nb")[1], "texte")
        self.assertEqual(spec.valider_option(texte, "a-b")[0], "a-b")
        for option in ("--output=/ailleurs", "-o"):
            self.assertEqual(spec.valider_option(texte, option)[1], "tiret")
        fiche = _outil(options=(texte,))
        self.assertEqual(
            spec.plafonner(fiche, {"x": "--output=/a"}), {"x": ""}
        )

    def test_plafonner(self):
        fiche = _outil(
            options=(
                Question("vus", Texte("U", "U"), "int", 10, 1, 200),
                Question(
                    "duree", Texte("D", "D"), "duree", "30s", "1s", "10m"
                ),
                Question(
                    "mode", Texte("M", "M"), "choix", "a", choix=("a", "b")
                ),
            )
        )
        self.assertEqual(
            spec.plafonner(
                fiche,
                {"vus": 5000, "duree": "2h", "mode": "z", "intrus": 1},
            ),
            {"vus": 200, "duree": "10m", "mode": "a"},
        )
        self.assertEqual(
            spec.plafonner(fiche, {"vus": "abc", "duree": "0s"}),
            {"vus": 10, "duree": "1s", "mode": "a"},
        )
        self.assertEqual(et.plafonner, spec.plafonner)

    def test_valider_outil_voit_les_defauts(self):
        """Chaque fiche fautive est refusée pour SA raison : le fragment
        attendu figure dans les erreurs."""
        self.assertEqual(spec.valider_outil(_outil()), [])
        cas = {
            "licence": (_outil(licence="SSPL-1.0"), "licence not free"),
            "image": (
                _outil(modes=(Conteneur(image="exemple/x:latest"),)),
                "image not pinned",
            ),
            "texte": (
                _outil(resume=Texte(en="x", fr="")),
                "missing a language",
            ),
            "intrusif": (_outil(categorie="charge"), "is intrusive"),
            "binaire_somme": (
                _outil(
                    modes=(
                        Binaire(
                            url="https://exemple.test/x-{v}-{arch}.tgz",
                            version="1.0.0",
                            sha256={"amd64": "<à remplir>", "arm64": "b" * 64},
                            executable="x",
                        ),
                    )
                ),
                "sha256 of amd64 is not pinned",
            ),
            "binaire_arch": (
                _outil(
                    modes=(
                        Binaire(
                            url="https://exemple.test/x-{v}-{arch}.tgz",
                            version="1.0.0",
                            sha256={"amd64": "a" * 64},
                            executable="x",
                        ),
                    )
                ),
                "no sha256 for arm64",
            ),
            "venv": (
                _outil(modes=(Venv(exigences=("x>=1",), executable="x"),)),
                "requirement not pinned",
            ),
            "npm": (
                _outil(
                    modes=(
                        Npm(
                            paquet="x",
                            version="^1.0.0",
                            executable="x",
                            node_min=(22, 0, 0),
                        ),
                    )
                ),
                "version not pinned",
            ),
            "git": (
                _outil(
                    modes=(
                        Git(
                            depot="https://exemple.test/x.git",
                            reference="main",
                            executable="x",
                        ),
                    )
                ),
                "floating reference",
            ),
            "git_abrege": (
                _outil(
                    modes=(
                        Git(
                            depot="https://exemple.test/x.git",
                            reference="abc1234",
                            executable="x",
                        ),
                    )
                ),
                "floating reference",
            ),
            "genre": (_outil(genre="service"), "needs a Service"),
            "question_defaut": (
                _outil(
                    options=(
                        Question("nb", Texte("N", "N"), "int", 500, 1, 10),
                    )
                ),
                "question nb: default grand",
            ),
            "question_variable": (
                _outil(
                    options=(Question("n", Texte("N", "N"), "int", 5, 1, 10),)
                ),
                "question variable 'n'",
            ),
            "intrusif_sans_hote": (
                _outil(categorie="charge", intrusif=True, cible="aucune"),
                "needs a host target",
            ),
            "intrusif_fichier": (
                _outil(categorie="securite", intrusif=True, cible="fichier"),
                "needs a host target",
            ),
            "navigateur_image_publiee": (
                _outil(navigateur=True),
                "not an unreviewed published image",
            ),
            "image_puppeteer": (
                _outil(
                    modes=(
                        Conteneur(image="ghcr.io/puppeteer/puppeteer:24.1.0"),
                    )
                ),
                "ships a browser",
            ),
            "image_avec_navigateur": (
                _outil(
                    modes=(
                        Conteneur(
                            image="docker.io/exemple/x:1.0.0-with-browser"
                        ),
                    )
                ),
                "ships a browser",
            ),
        }
        for nom, (fiche, fragment) in cas.items():
            with self.subTest(cas=nom):
                erreurs = spec.valider_outil(fiche)
                self.assertTrue(
                    any(fragment in e for e in erreurs), (fragment, erreurs)
                )

    def test_un_outil_navigateur_en_image_locale_passe(self):
        fiche = _outil(
            navigateur=True,
            modes=(
                Npm(
                    paquet="x",
                    version="1.0.0",
                    executable="x",
                    node_min=(22, 0, 0),
                ),
                ImageLocale(version="1.0.0"),
            ),
        )
        self.assertEqual(spec.valider_outil(fiche), [])

    def test_un_service_bien_forme_passe(self):
        fiche = _outil(
            genre="cli+service",
            service=Service(
                projet="erplibre_essai",
                images=("docker.io/exemple/essai:1.2.3",),
                bind="ESSAI_BIND",
                ports=(Port("ESSAI_PORT", 4500, Texte("Port", "Port")),),
                port_web="ESSAI_PORT",
            ),
        )
        self.assertEqual(spec.valider_outil(fiche), [])


class TestGardePure(unittest.TestCase):
    def test_hote_canonique(self):
        self.assertEqual(
            et.hote_canonique("https://Www.Exemple.TEST./chemin?q=1"),
            "www.exemple.test",
        )
        self.assertEqual(
            et.hote_canonique("exemple.test:8443"), "exemple.test"
        )
        self.assertEqual(et.hote_canonique("192.0.2.10:443"), "192.0.2.10")
        self.assertEqual(
            et.hote_canonique("[2001:db8:0::1]:443"), "2001:db8::1"
        )
        self.assertEqual(
            et.hote_canonique("bücher.test"), "xn--bcher-kva.test"
        )
        for vide in ("", "   ", "https://", "a b.test"):
            self.assertIsNone(et.hote_canonique(vide), vide)

    def test_refus_intrusif(self):
        cible = "https://www.exemple.test/"
        self.assertIsNone(et.refus_intrusif(cible, "www.exemple.test"))
        self.assertIsNone(et.refus_intrusif(cible, " WWW.Exemple.Test. "))
        for autre in ("y", "oui", "exemple.test", "a.www.exemple.test"):
            self.assertEqual(et.refus_intrusif(cible, autre), "different")
        self.assertEqual(
            et.refus_intrusif(cible, "*.exemple.test"), "different"
        )
        self.assertEqual(et.refus_intrusif(cible, ""), "vide")
        self.assertIsNone(
            et.refus_intrusif("[2001:db8::1]:443", "2001:0db8:0:0::1")
        )
        self.assertEqual(
            et.refus_intrusif("192.0.2.10", "192.0.2.11"), "different"
        )

    def test_adresses_resolues(self):
        def resolveur(hote, port):
            self.assertEqual(hote, "exemple.test")
            return [
                (2, 1, 6, "", ("192.0.2.7", 0)),
                (10, 1, 6, "", ("2001:db8::7", 0, 0, 0)),
                (2, 1, 6, "", ("192.0.2.7", 0)),
            ]

        self.assertEqual(
            et.adresses_resolues("https://exemple.test/", resolveur),
            ["192.0.2.7", "2001:db8::7"],
        )
        self.assertEqual(
            et.adresses_resolues("192.0.2.9", lambda *a: 1 / 0),
            ["192.0.2.9"],
        )

        def echec(hote, port):
            raise OSError("pas de réponse")

        self.assertEqual(et.adresses_resolues("exemple.test", echec), [])

    def test_ecrire_consentement(self):
        with tempfile.TemporaryDirectory() as dossier:
            souche = os.path.join(dossier, "exemple.test_1")
            chemin = et.ecrire_consentement(
                souche,
                "k6",
                "https://exemple.test/",
                ["192.0.2.7"],
                {"vus": 5},
                "1.0.0",
            )
            self.assertEqual(chemin, souche + ".consent.json")
            with open(chemin, encoding="utf-8") as fichier:
                donnees = json.load(fichier)
        self.assertEqual(donnees["hote"], "exemple.test")
        self.assertEqual(donnees["adresses"], ["192.0.2.7"])
        self.assertEqual(donnees["options"], {"vus": 5})
        self.assertIn("horodatage", donnees)


class AvecDossier(unittest.TestCase):
    def setUp(self):
        self.dossier = tempfile.mkdtemp(prefix="ext_moteur_")
        self.addCleanup(shutil.rmtree, self.dossier, True)


class TestBinaire(AvecDossier):
    MODE = Binaire(
        url="https://exemple.test/outil-v{v}-linux-{arch}.tar.gz",
        version="1.2.3",
        sha256={"amd64": "a" * 64, "arm64": "b" * 64},
        executable="outil",
        membre="outil-v{v}-linux-{arch}/outil",
    )

    def test_architecture_et_url(self):
        self.assertEqual(mo.arch_binaire(self.MODE, "x86_64"), "amd64")
        self.assertEqual(mo.arch_binaire(self.MODE, "AMD64"), "amd64")
        self.assertEqual(mo.arch_binaire(self.MODE, "aarch64"), "arm64")
        self.assertIsNone(mo.arch_binaire(self.MODE, "riscv64"))
        self.assertEqual(
            mo.url_binaire(self.MODE, "arm64"),
            "https://exemple.test/outil-v1.2.3-linux-arm64.tar.gz",
        )

    def _tar(self, membres):
        chemin = os.path.join(self.dossier, "a.tar.gz")
        with tarfile.open(chemin, "w:gz") as archive:
            for nom, octets in membres.items():
                info = tarfile.TarInfo(nom)
                info.size = len(octets)
                archive.addfile(info, io.BytesIO(octets))
        return chemin

    def test_pose_le_seul_membre_demande(self):
        archive = self._tar(
            {
                "outil-v1.2.3-linux-amd64/outil": b"#!binaire",
                "../hors.txt": b"jamais",
            }
        )
        cible = os.path.join(self.dossier, "bin", "outil")
        mo.poser_binaire(archive, self.MODE, "amd64", cible)
        with open(cible, "rb") as fichier:
            self.assertEqual(fichier.read(), b"#!binaire")
        self.assertTrue(os.access(cible, os.X_OK))
        self.assertFalse(
            os.path.exists(
                os.path.join(os.path.dirname(self.dossier), "hors.txt")
            )
        )

    def test_un_membre_absent_leve_keyerror(self):
        archive = self._tar({"autre": b"x"})
        with self.assertRaises(KeyError):
            mo.poser_binaire(
                archive, self.MODE, "amd64", os.path.join(self.dossier, "o")
            )

    def test_zip_et_binaire_nu(self):
        chemin = os.path.join(self.dossier, "a.zip")
        with zipfile.ZipFile(chemin, "w") as archive:
            archive.writestr("outil-v1.2.3-linux-arm64/outil", b"zip")
        cible = os.path.join(self.dossier, "o")
        mo.poser_binaire(chemin, self.MODE, "arm64", cible)
        with open(cible, "rb") as fichier:
            self.assertEqual(fichier.read(), b"zip")
        nu = Binaire(
            url="https://exemple.test/o-{v}-{arch}",
            version="1",
            sha256={"amd64": "a" * 64, "arm64": "b" * 64},
            executable="o",
        )
        mo.poser_binaire(chemin, nu, "amd64", cible)
        with open(cible, "rb") as fichier, open(chemin, "rb") as zip_:
            self.assertEqual(fichier.read(), zip_.read())

    def test_somme_et_version_posee(self):
        chemin = os.path.join(self.dossier, "f")
        with open(chemin, "wb") as fichier:
            fichier.write(b"abc")
        self.assertEqual(
            mo.somme_sha256(chemin),
            "ba7816bf8f01cfea414140de5dae2223b00361a396177a9cb410ff61f20015ad",
        )
        os.makedirs(mo.dossier("essai", "bin", self.dossier))
        self.assertIsNone(mo.version_binaire_posee("essai", self.dossier))
        mo.noter_version_binaire("essai", "1.2.3", self.dossier)
        self.assertEqual(
            mo.version_binaire_posee("essai", self.dossier), "1.2.3"
        )
        with open(
            os.path.join(mo.dossier("essai", "bin", self.dossier), "outil"),
            "w",
        ):
            pass
        self.assertTrue(mo.executable("essai", self.MODE, self.dossier))
        mo.noter_version_binaire("essai", "1.0.0", self.dossier)
        self.assertIsNone(mo.executable("essai", self.MODE, self.dossier))


class TestNavigateur(AvecDossier):
    def test_chrome_est_refuse_meme_derriere_un_lien(self):
        chrome = os.path.join(self.dossier, "opt", "google-chrome", "chrome")
        os.makedirs(os.path.dirname(chrome))
        open(chrome, "w").close()
        lien = os.path.join(self.dossier, "chromium")
        os.symlink(chrome, lien)
        self.assertTrue(mo.navigateur_refuse(lien))
        self.assertTrue(mo.navigateur_refuse("/usr/bin/google-chrome-stable"))
        self.assertFalse(mo.navigateur_refuse("/usr/bin/chromium"))
        self.assertFalse(mo.navigateur_refuse("/usr/lib/chromium/chromium"))
        self.assertFalse(mo.navigateur_refuse("/snap/bin/chromium"))
        for refuse in (
            "/home/x/.cache/ms-playwright/chromium-1140/chrome-linux/chrome",
            "/opt/x/chrome-headless-shell/chrome-headless-shell",
            "/opt/x/chrome/linux-131.0.0.0/chrome-linux64/chrome",
        ):
            self.assertTrue(mo.navigateur_refuse(refuse), refuse)

    def test_le_chrome_de_puppeteer_est_refuse_derriere_un_lien(self):
        cft = os.path.join(
            self.dossier,
            ".cache",
            "puppeteer",
            "chrome",
            "linux-131.0.6778.85",
            "chrome-linux64",
            "chrome",
        )
        os.makedirs(os.path.dirname(cft))
        open(cft, "w").close()
        lien = os.path.join(self.dossier, "bin", "chromium")
        os.makedirs(os.path.dirname(lien))
        os.symlink(cft, lien)
        self.assertTrue(mo.navigateur_refuse(lien))
        self.assertEqual(
            mo.chromium_distribution(
                which=lambda n: lien if n == "chromium" else None
            ),
            (None, False),
        )
        trouve = mo.chromium_distribution(
            which=lambda n: lien if n == "chromium" else None
        )
        self.assertEqual(trouve, (None, False))

    def test_chromium_et_snap(self):
        vrai = os.path.join(self.dossier, "chromium")
        with open(vrai, "w") as fichier:
            fichier.write("ELF")
        snap = os.path.join(self.dossier, "chromium-browser")
        with open(snap, "w") as fichier:
            fichier.write('#!/bin/sh\nexec /snap/bin/chromium "$@"\n')
        noms = {"chromium": vrai, "chromium-browser": snap}
        self.assertEqual(
            mo.chromium_distribution(which=noms.get), (vrai, False)
        )
        self.assertEqual(
            mo.chromium_distribution(
                which=lambda n: snap if n == "chromium-browser" else None
            ),
            (snap, True),
        )

    def test_variables_et_paquet(self):
        env = mo.environnement_navigateur("/usr/bin/chromium")
        self.assertEqual(env["CHROME_PATH"], "/usr/bin/chromium")
        self.assertEqual(env["PUPPETEER_EXECUTABLE_PATH"], "/usr/bin/chromium")
        self.assertEqual(env["PUPPETEER_SKIP_DOWNLOAD"], "true")
        self.assertEqual(mo.paquet_chromium("ubuntu"), "chromium-browser")
        self.assertEqual(mo.paquet_chromium("debian"), "chromium")
        self.assertEqual(mo.paquet_chromium("arch"), "chromium")


class TestInstallations(AvecDossier):
    def test_choix_python(self):
        mode = Venv(exigences=("x==1",), executable="x", python_min=(3, 11))
        vus = [((3, 13, 1), "/u/python3.13"), ((3, 10, 2), "/u/python3")]
        self.assertEqual(mo.choix_python(mode, vus, "/u/uv"), ("uv", "/u/uv"))
        self.assertEqual(
            mo.choix_python(mode, vus), ("python", "/u/python3.13")
        )
        self.assertEqual(mo.choix_python(mode, vus[1:]), (None, (3, 10, 2)))
        self.assertEqual(mo.choix_python(mode, []), (None, None))

    def test_commandes_venv(self):
        mode = Venv(exigences=("x==1.0",), executable="x", binaires_seuls=True)
        uv = mo.commandes_venv("essai", mode, "uv", "/u/uv", self.dossier)
        self.assertEqual(
            uv[0][:5],
            ["/u/uv", "venv", "--allow-existing", "--python", ">=3.10"],
        )
        self.assertIn("--only-binary=:all:", uv[1])
        self.assertEqual(uv[1][-1], "x==1.0")
        py = mo.commandes_venv("essai", mode, "python", "/u/py", self.dossier)
        self.assertEqual(py[0][:3], ["/u/py", "-m", "venv"])
        self.assertTrue(
            py[1][0].endswith(os.path.join("venv", "bin", "python"))
        )

    def test_node(self):
        self.assertEqual(
            mo.choix_node((22, 0, 0), (24, 1, 0), True, True), "systeme"
        )
        self.assertEqual(
            mo.choix_node((22, 0, 0), (20, 1, 0), True, True), "mise"
        )
        self.assertEqual(
            mo.choix_node((22, 0, 0), (24, 1, 0), False, True), "mise"
        )
        self.assertIsNone(mo.choix_node((22, 0, 0), None, False, False))
        mode = Npm(
            paquet="outil",
            version="1.2.3",
            executable="outil",
            node_min=(22, 19, 0),
            supplements=("autre@4.5.6",),
        )
        cmd = mo.commande_npm("essai", mode, "mise", self.dossier)
        self.assertEqual(cmd[1:4], ["exec", "node@22", "--"])
        self.assertIn("--save-exact", cmd)
        self.assertEqual(cmd[-2:], ["outil@1.2.3", "autre@4.5.6"])
        env = mo.environnement_mode("essai", mode, self.dossier)
        self.assertEqual(env["PUPPETEER_SKIP_DOWNLOAD"], "true")

    def test_git_clone_puis_mise_a_la_reference(self):
        mode = Git(
            depot="https://exemple.test/x.git",
            reference="v1.0.0",
            executable="bin/x",
            etapes=(("npm", "ci", "--prefix", "{dossier}"),),
            node_min=(22, 0, 0),
            environnement={"GEM_HOME": "{prive}/gems"},
        )
        cmds = mo.commandes_git("essai", mode, "systeme", self.dossier)
        base = mo.dossier_mode("essai", mode, self.dossier)
        self.assertEqual(cmds[0][0], ["git", "init", "--quiet", base])
        self.assertEqual(
            cmds[1][0],
            ["git", "-C", base, "remote", "add", "origin", mode.depot],
        )
        self.assertEqual(cmds[2][0][-1], "v1.0.0")
        self.assertIn("FETCH_HEAD", cmds[3][0])
        self.assertEqual(cmds[4], (["npm", "ci", "--prefix", base], base))
        self.assertNotIn("clone", [a for c, _ in cmds for a in c])
        os.makedirs(os.path.join(base, ".git"))
        cmds = mo.commandes_git("essai", mode, "systeme", self.dossier)
        self.assertIn("fetch", cmds[0][0])
        self.assertIn("FETCH_HEAD", cmds[1][0])
        env = mo.environnement_mode("essai", mode, self.dossier)
        self.assertEqual(
            env["GEM_HOME"],
            os.path.join(et.chemin_prive("essai", self.dossier), "gems"),
        )

    def test_git_installe_une_etiquette_ou_un_commit(self):
        """Les commandes de commandes_git, lancées sur un dépôt local, posent
        la référence demandée : étiquette comme commit complet."""
        import subprocess

        if not shutil.which("git"):
            self.skipTest("git absent")
        amont = os.path.join(self.dossier, "amont")
        env = {
            **os.environ,
            "GIT_AUTHOR_NAME": "Essai",
            "GIT_AUTHOR_EMAIL": "essai@exemple.test",
            "GIT_COMMITTER_NAME": "Essai",
            "GIT_COMMITTER_EMAIL": "essai@exemple.test",
            "GIT_CONFIG_GLOBAL": os.devnull,
            "GIT_CONFIG_NOSYSTEM": "1",
        }

        def git(*args, cwd=None):
            return subprocess.run(
                ["git", *args],
                cwd=cwd,
                env=env,
                check=True,
                capture_output=True,
                text=True,
            ).stdout.strip()

        git("init", "--quiet", amont)
        for numero in (1, 2):
            with open(os.path.join(amont, "x"), "w") as fichier:
                fichier.write(str(numero))
            git("add", "x", cwd=amont)
            git("commit", "--quiet", "-m", str(numero), cwd=amont)
            if numero == 1:
                premier = git("rev-parse", "HEAD", cwd=amont)
                git("tag", "v1.0.0", cwd=amont)
        for reference, attendu in (("v1.0.0", premier), (premier, premier)):
            with self.subTest(reference=reference):
                racine = tempfile.mkdtemp(dir=self.dossier)
                mode = Git(
                    depot=f"file://{amont}",
                    reference=reference,
                    executable="x",
                )
                for cmd, cwd in mo.commandes_git("essai", mode, racine=racine):
                    subprocess.run(
                        cmd, cwd=cwd, env=env, check=True, capture_output=True
                    )
                base = mo.dossier_mode("essai", mode, racine)
                self.assertEqual(git("rev-parse", "HEAD", cwd=base), attendu)

    def test_paquet_propre_a_une_famille(self):
        mode = Paquet(
            binaires=("zap.sh",),
            commun={},
            par_famille={"pacman": {"zap": "zaproxy"}, "apt-get": None},
        )
        self.assertEqual(mo.paquets_mode(mode, "pacman"), (["zaproxy"], []))
        self.assertEqual(mo.paquets_mode(mode, "dnf"), ([], []))
        self.assertIsNone(mo.paquets_mode(mode, "apt-get"))
        mixte = Paquet(
            binaires=("x",),
            commun={"x": "x"},
            par_famille={"dnf": {"x": "x-rpm", "y": "y-rpm"}},
        )
        self.assertEqual(
            mo.paquets_mode(mixte, "dnf"), (["x-rpm", "y-rpm"], [])
        )
        self.assertEqual(mo.paquets_mode(mixte, "pacman"), (["x"], []))

    def test_paquet_non_empaquete(self):
        mode = Paquet(
            binaires=("x",),
            commun={"x": "paquet-x"},
            par_famille={"apt-get": None, "dnf": {"x": "x-rpm"}},
        )
        self.assertIsNone(mo.paquets_mode(mode, "apt-get"))
        self.assertEqual(mo.paquets_mode(mode, "dnf"), (["x-rpm"], []))
        self.assertEqual(mo.paquets_mode(mode, "pacman"), (["paquet-x"], []))

    def test_version_declaree(self):
        fiche = _outil()
        self.assertEqual(
            mo.version_declaree(fiche, fiche.modes[0]),
            "docker.io/exemple/essai:1.2.3",
        )
        locale = ImageLocale(version="1.0.0")
        self.assertEqual(
            spec.etiquette_locale("essai", locale), "erplibre/essai:1.0.0"
        )


class TestLancement(AvecDossier):
    def _souche(self):
        rapports = et.creer_dossier_prive(
            et.chemin_rapports("essai", self.dossier)
        )
        return os.path.join(rapports, "exemple.test_20260101-000000")

    def test_contexte_local(self):
        fiche = _outil(navigateur=True)
        mode = Venv(exigences=("x==1",), executable="x")
        souche = self._souche()
        ctx, montages = mo.contexte(
            fiche,
            mode,
            "https://exemple.test/",
            {},
            souche,
            navigateur="/usr/bin/chromium",
            racine=self.dossier,
        )
        self.assertEqual(montages, [])
        self.assertEqual(ctx.sortie(".json"), souche + ".json")
        self.assertEqual(ctx.fichier("plan.js"), souche + ".plan.js")
        self.assertEqual(ctx.navigateur, "/usr/bin/chromium")
        self.assertFalse(ctx.conteneur)

    def test_contexte_conteneur(self):
        fiche = _outil(cible="fichier", navigateur=True)
        mode = Conteneur(image="docker.io/exemple/essai:1.2.3")
        souche = self._souche()
        scenario = os.path.join(self.dossier, "scenarios", "mon.js")
        ctx, montages = mo.contexte(
            fiche,
            mode,
            "/var/log/acces.log",
            {},
            souche,
            scenario=scenario,
            racine=self.dossier,
        )
        nom = os.path.basename(souche)
        self.assertEqual(ctx.sortie(".html"), f"/reports/{nom}.html")
        self.assertEqual(ctx.fichier("plan.js"), f"/reports/{nom}.plan.js")
        self.assertEqual(ctx.scenario, "/scenarios/mon.js")
        self.assertEqual(ctx.cible, f"/reports/{nom}.input.log")
        self.assertEqual(ctx.navigateur, "/usr/bin/chromium")
        # Seuls les dossiers de l'outil se montent : jamais celui du
        # fichier analysé, que « :z » réétiquetterait.
        self.assertEqual(
            montages,
            [
                (os.path.dirname(souche), "/reports"),
                (os.path.dirname(scenario), "/scenarios", True),
            ],
        )
        self.assertEqual(
            mo.entree_a_copier(fiche, mode, "/var/log/acces.log", souche),
            ("/var/log/acces.log", souche + ".input.log"),
        )

    def test_la_copie_de_l_entree(self):
        souche = self._souche()
        self.assertEqual(
            mo.chemin_copie_entree(souche, "/x/acces.log.gz"),
            souche + ".input.gz",
        )
        self.assertEqual(
            mo.chemin_copie_entree(souche, "/x/journal"), souche + ".input"
        )
        self.assertEqual(
            mo.chemin_copie_entree(souche, "/x/a.b c"), souche + ".input"
        )
        fiche = _outil(cible="fichier")
        local = Venv(exigences=("x==1",), executable="x")
        self.assertIsNone(mo.entree_a_copier(fiche, local, "/x/a.log", souche))
        self.assertIsNone(
            mo.entree_a_copier(_outil(), fiche.modes[0], "/x/a.log", souche)
        )
        ctx, montages = mo.contexte(
            fiche, local, "/x/a.log", {}, souche, racine=self.dossier
        )
        self.assertEqual((ctx.cible, montages), ("/x/a.log", []))

    def test_fichiers_a_ecrire(self):
        souche = self._souche()
        fiche = _outil(fichiers=lambda c: {"plan.js": "export default 1"})
        ctx, _ = mo.contexte(fiche, fiche.modes[0], "x", {}, souche)
        self.assertEqual(
            mo.fichiers_a_ecrire(fiche, ctx),
            {souche + ".plan.js": "export default 1"},
        )
        for mauvais in ("../x.js", "a/b.js", ".."):
            fiche = _outil(fichiers=lambda c, n=mauvais: {n: ""})
            with self.assertRaises(ValueError):
                mo.fichiers_a_ecrire(fiche, ctx)

    def test_commande_locale(self):
        fiche = _outil(navigateur=True)
        mode = Venv(exigences=("x==1",), executable="x")
        souche = self._souche()
        venv_bin = os.path.join(
            mo.dossier_mode("essai", mode, self.dossier), "bin"
        )
        os.makedirs(venv_bin)
        open(os.path.join(venv_bin, "x"), "w").close()
        ctx, montages = mo.contexte(
            fiche,
            mode,
            "https://exemple.test/",
            {},
            souche,
            navigateur="/usr/bin/chromium",
            racine=self.dossier,
        )
        cmd, env, cwd = mo.commande_lancement(
            fiche, mode, ctx, montages, racine=self.dossier
        )
        self.assertEqual(cmd[0], os.path.join(venv_bin, "x"))
        self.assertEqual(
            cmd[1:], ["https://exemple.test/", "--out", souche + ".json"]
        )
        self.assertEqual(cwd, et.chemin_rapports("essai", self.dossier))
        self.assertEqual(env["CHROME_PATH"], "/usr/bin/chromium")
        self.assertTrue(env["PATH"].startswith(venv_bin))

    def test_commande_conteneur(self):
        fiche = _outil()
        mode = Conteneur(
            image="docker.io/exemple/essai:1.2.3", options=("--shm-size=1g",)
        )
        souche = self._souche()
        ctx, montages = mo.contexte(
            fiche, mode, "https://exemple.test/", {}, souche
        )
        moteur = {"moteur": "podman", "sans_sudo": True}
        cmd, env, cwd = mo.commande_lancement(
            fiche, mode, ctx, montages, moteur
        )
        self.assertIsNone(env)
        self.assertIsNone(cwd)
        self.assertIn("--shm-size=1g", cmd)
        self.assertIn(f"{os.path.dirname(souche)}:/reports:z", cmd)
        self.assertIn("docker.io/exemple/essai:1.2.3", cmd)

    def test_montage_en_lecture_seule(self):
        moteur = {"moteur": "podman", "sans_sudo": True}
        cmd = et.commande_conteneur(
            moteur, "exemple/x:1.0.0", [], montages=[("/a", "/b", True)]
        )
        self.assertIn("/a:/b:ro,z", cmd)

    def test_produits_et_scenarios(self):
        souche = self._souche()
        for suffixe in (".json", ".html", ".consent.json", ".plan.js"):
            open(souche + suffixe, "w").close()
        open(souche + "-2.json", "w").close()
        noms = [os.path.basename(p) for p in mo.produits(souche)]
        base = os.path.basename(souche)
        self.assertEqual(
            noms, [base + ".html", base + ".json", base + ".plan.js"]
        )
        fiche = _outil(scenarios=(".js",))
        dossier = mo.dossier_scenarios("essai", self.dossier)
        os.makedirs(dossier)
        for nom in ("b.js", "a.js", "notes.txt"):
            open(os.path.join(dossier, nom), "w").close()
        self.assertEqual(
            [os.path.basename(s) for s in mo.scenarios(fiche, self.dossier)],
            ["a.js", "b.js"],
        )
        self.assertEqual(mo.scenarios(_outil(), self.dossier), [])

    def test_les_scenarios_sont_une_categorie_a_part(self):
        dossier = mo.dossier_scenarios("essai", self.dossier)
        os.makedirs(dossier)
        open(os.path.join(dossier, "a.js"), "w").close()
        categories = {
            c["categorie"]
            for c in et.categories_fichiers("essai", self.dossier)
        }
        self.assertEqual(categories, {"scenarios"})


# ----------------------------------------------------------------------
# Les champs du lancement, des bornes de version et des services


def _service(**champs):
    """Un Service inventé, valide, modifiable champ par champ."""
    base = dict(
        projet="erplibre_essai",
        images=("docker.io/exemple/essai:1.2.3",),
        bind="ESSAI_BIND",
        ports=(Port("ESSAI_PORT", 4500, Texte("Port", "Port")),),
        port_web="ESSAI_PORT",
    )
    base.update(champs)
    return Service(**base)


QUESTION_DUREE = Question("duree", Texte("D", "D"), "duree", "1m", "1s", "1h")


class TestValiderChampsLancementEtServices(unittest.TestCase):
    """valider_outil sur les champs du lancement, des bornes et des
    services : chaque fiche fautive l'est pour SA raison."""

    def test_une_fiche_complete_passe(self):
        locale = ImageLocale(version="1.0.0")
        fiche = _outil(
            genre="cli+service",
            modes=(
                Venv(
                    exigences=("x==1",),
                    executable="x",
                    python_min=(3, 12),
                    python_max=(3, 15),
                ),
                Npm(
                    paquet="x",
                    version="1.0.0",
                    executable="x",
                    node_min=(18, 0, 0),
                    node_max=(23,),
                ),
                Conteneur(
                    image="docker.io/exemple/essai:1.2.3",
                    volumes={"modeles": "/home/outil/modeles"},
                ),
            ),
            options=(QUESTION_DUREE,),
            codes_constat=(1, 2),
            sortie_standard=".json",
            erreurs_standard=".log",
            duree_max="duree",
            service=_service(
                images=("erplibre/essai:1.0.0", "docker.io/exemple/b:1.0.0"),
                image_locale=locale,
                secrets=(Secret("ESSAI_CLE", 64, "hex"),),
                indice_demarrage=Texte("Hint", "Indice"),
            ),
        )
        self.assertEqual(spec.valider_outil(fiche), [])

    def test_chaque_defaut_se_dit(self):
        cas = {
            "python_max": (
                _outil(
                    modes=(
                        Venv(
                            exigences=("x==1",),
                            executable="x",
                            python_min=(3, 12),
                            python_max=(3, 12),
                        ),
                    )
                ),
                "python_max not above",
            ),
            "node_max": (
                _outil(
                    modes=(
                        Npm(
                            paquet="x",
                            version="1.0.0",
                            executable="x",
                            node_min=(22, 0, 0),
                            node_max=(22,),
                        ),
                    )
                ),
                "node_max not above",
            ),
            "git_node_max": (
                _outil(
                    modes=(
                        Git(
                            depot="https://exemple.test/x.git",
                            reference="v1.0.0",
                            executable="x",
                            node_max=(23,),
                        ),
                    )
                ),
                "node_max without node_min",
            ),
            "volume_reserve": (
                _outil(
                    modes=(
                        Conteneur(
                            image="docker.io/exemple/essai:1.2.3",
                            volumes={"reports": "/x"},
                        ),
                    )
                ),
                "volume folder",
            ),
            "volume_point": (
                _outil(
                    modes=(
                        Conteneur(
                            image="docker.io/exemple/essai:1.2.3",
                            volumes={"modeles": "/reports"},
                        ),
                    )
                ),
                "volume mount point",
            ),
            "volume_relatif": (
                _outil(
                    modes=(
                        ImageLocale(
                            version="1.0.0", volumes={"modeles": "relatif"}
                        ),
                    )
                ),
                "volume mount point",
            ),
            "volume_reseau_hote": (
                _outil(
                    modes=(
                        Conteneur(
                            image="docker.io/exemple/essai:1.2.3",
                            options=("--network=host",),
                            reseau_hote=False,
                        ),
                    )
                ),
                "host network with reseau_hote=False",
            ),
            "alphabet": (
                _outil(
                    genre="cli+service",
                    service=_service(secrets=(Secret("ESSAI_S", 32, "b64"),)),
                ),
                "secret alphabet",
            ),
            "image_locale_absente": (
                _outil(
                    genre="cli+service",
                    service=_service(
                        image_locale=ImageLocale(version="1.0.0")
                    ),
                ),
                "image_locale not in images",
            ),
            "image_construite_par_rien": (
                _outil(
                    genre="cli+service",
                    service=_service(images=("erplibre/essai:1.0.0",)),
                ),
                "is built by nothing",
            ),
            "service_intrusif": (
                _outil(
                    categorie="charge",
                    intrusif=True,
                    genre="cli+service",
                    service=_service(),
                ),
                "needs exposition_confirmee",
            ),
            "codes_constat": (_outil(codes_constat=(0,)), "codes_constat"),
            "code_du_delai": (
                _outil(
                    options=(QUESTION_DUREE,),
                    duree_max="duree",
                    codes_constat=(spec.CODE_DUREE_MAX,),
                ),
                "takes the timeout code",
            ),
            "sortie_standard": (
                _outil(sortie_standard="txt"),
                "sortie_standard",
            ),
            "erreurs_seules": (
                _outil(erreurs_standard=".log"),
                "erreurs_standard needs sortie_standard",
            ),
            "meme_fichier": (
                _outil(sortie_standard=".txt", erreurs_standard=".txt"),
                "share a file",
            ),
            "duree_max": (
                _outil(
                    options=(
                        Question("nb", Texte("N", "N"), "int", 5, 1, 10),
                    ),
                    duree_max="nb",
                ),
                "duree_max must name a duration question",
            ),
        }
        for nom, (fiche, fragment) in cas.items():
            with self.subTest(cas=nom):
                erreurs = spec.valider_outil(fiche)
                self.assertTrue(
                    any(fragment in e for e in erreurs), (fragment, erreurs)
                )

    def test_un_point_de_montage_se_compare_normalise(self):
        """« .. », la racine, l'intérieur des rapports ou des scénarios et
        une destination prise deux fois sont refusés, sous toutes leurs
        écritures ; un chemin propre passe."""
        refuses = (
            "/home/../",
            "/reports/../etc",
            "/reports/sous",
            "/reports/./",
            "/scenarios/x",
            "//",
            "/",
        )
        for point in refuses:
            with self.subTest(point=point):
                mode = Conteneur(
                    image="docker.io/exemple/essai:1.2.3",
                    volumes={"modeles": point},
                )
                self.assertTrue(
                    any(
                        "volume mount point" in e
                        for e in spec.valider_outil(_outil(modes=(mode,)))
                    )
                )
        double = ImageLocale(
            version="1.0.0", volumes={"a": "/donnees", "b": "/donnees/"}
        )
        self.assertTrue(
            any(
                "twice" in e
                for e in spec.valider_outil(_outil(modes=(double,)))
            )
        )
        propre = Conteneur(
            image="docker.io/exemple/essai:1.2.3",
            rapports="/zap/wrk",
            volumes={"a": "/zap", "b": "/reports-cache"},
        )
        self.assertEqual(spec.valider_outil(_outil(modes=(propre,))), [])

    def test_l_indice_de_demarrage_est_un_texte_controle(self):
        fiche = _outil(
            genre="cli+service",
            service=_service(indice_demarrage=Texte(en="Hint", fr="")),
        )
        self.assertIn(fiche.service.indice_demarrage, spec.textes(fiche))
        self.assertTrue(
            any("missing a language" in e for e in spec.valider_outil(fiche))
        )

    def test_le_contexte_parle_la_langue_du_lancement(self):
        texte = Texte(en="{n} links", fr="{n} liens")
        with tempfile.TemporaryDirectory() as dossier:
            souche = os.path.join(dossier, "exemple.test_1")
            fiche = _outil()
            for langue, attendu in (("fr", "3 liens"), ("en", "3 links")):
                ctx, _ = mo.contexte(
                    fiche, fiche.modes[0], "x", {}, souche, langue=langue
                )
                self.assertEqual(ctx.langue, langue)
                self.assertEqual(ctx.dire(texte, n=3), attendu)
            self.assertEqual(ctx.dire(Texte(en="{brut}", fr="x")), "{brut}")


class TestBornes(unittest.TestCase):
    def test_dans_bornes(self):
        self.assertTrue(mo.dans_bornes((3, 14, 2), (3, 12), (3, 15)))
        self.assertFalse(mo.dans_bornes((3, 15, 0), (3, 12), (3, 15)))
        self.assertFalse(mo.dans_bornes((3, 11, 9), (3, 12), (3, 15)))
        self.assertTrue(mo.dans_bornes((22, 23, 5), (18, 0, 0), (23,)))
        self.assertFalse(mo.dans_bornes((26, 1, 0), (18, 0, 0), (23,)))
        self.assertTrue(mo.dans_bornes((26, 1, 0), (18, 0, 0)))
        self.assertFalse(mo.dans_bornes(None, (18, 0, 0)))

    def test_choix_python_dans_la_plage(self):
        mode = Venv(
            exigences=("x==1",),
            executable="x",
            python_min=(3, 12),
            python_max=(3, 15),
        )
        vus = [
            ((3, 15, 0), "/u/python3.15"),
            ((3, 13, 1), "/u/python3.13"),
            ((3, 11, 2), "/u/python3"),
        ]
        self.assertEqual(
            mo.choix_python(mode, vus), ("python", "/u/python3.13")
        )
        self.assertEqual(
            mo.choix_python(mode, vus[:1], mise="/u/mise"), ("mise", "/u/mise")
        )
        self.assertEqual(mo.choix_python(mode, vus[:1]), (None, (3, 15, 0)))
        self.assertEqual(mo.contrainte_python(mode), ">=3.12,<3.15")
        self.assertEqual(mo.python_mise(mode), "python@3.12")

    def test_commandes_venv_par_mise(self):
        mode = Venv(exigences=("x==1.0",), executable="x", python_min=(3, 12))
        with tempfile.TemporaryDirectory() as dossier:
            cmds = mo.commandes_venv("essai", mode, "mise", "/u/mise", dossier)
            base = mo.dossier_mode("essai", mode, dossier)
        self.assertEqual(
            cmds[0],
            ["/u/mise", "exec", "python@3.12", "--", "python3", "-m"]
            + ["venv", base],
        )
        self.assertEqual(cmds[1][-1], "x==1.0")

    def test_choix_node_sous_le_maximum(self):
        self.assertEqual(
            mo.choix_node((18, 0, 0), (22, 1, 0), True, True, (23,)),
            "systeme",
        )
        self.assertEqual(
            mo.choix_node((18, 0, 0), (26, 1, 0), True, True, (23,)), "mise"
        )
        self.assertIsNone(
            mo.choix_node((18, 0, 0), (26, 1, 0), True, False, (23,))
        )

    def test_node_au_lancement(self):
        mode = Npm(
            paquet="x",
            version="1.0.0",
            executable="x",
            node_min=(18, 0, 0),
            node_max=(23,),
        )
        self.assertEqual(
            mo.node_au_lancement(mode, "systeme", (22, 4, 0), False),
            "systeme",
        )
        self.assertEqual(
            mo.node_au_lancement(mode, "systeme", (26, 0, 0), True), "mise"
        )
        self.assertIsNone(
            mo.node_au_lancement(mode, "systeme", (26, 0, 0), False)
        )
        self.assertEqual(
            mo.node_au_lancement(mode, "mise", (26, 0, 0), False), "mise"
        )


class TestReseauDuConteneur(unittest.TestCase):
    def test_cible_boucle_locale(self):
        for cible in (
            "http://127.0.0.1:8069/",
            "127.10.0.1",
            "[::1]:443",
            "http://localhost/",
            "https://app.localhost/",
        ):
            self.assertTrue(mo.cible_boucle_locale(cible), cible)
        for cible in ("https://exemple.test/", "192.0.2.10", "2001:db8::1"):
            self.assertFalse(mo.cible_boucle_locale(cible), cible)

    def test_l_adresse_non_specifiee_et_les_formes_abregees(self):
        """0.0.0.0 et :: joignent la machine locale ; « 127.1 », « 0 » et
        « 0x7f.1 » sont des écritures de la libc pour la boucle."""
        for cible in (
            "0.0.0.0",
            "http://0.0.0.0:8069",
            "[::]:80",
            "http://127.1/",
            "0x7f.1",
            "http://0/",
            "2130706433",
        ):
            self.assertTrue(mo.cible_boucle_locale(cible), cible)
        for cible in ("192.0.2.1", "http://192.1/", "fade.test", "deadbeef"):
            self.assertFalse(mo.cible_boucle_locale(cible), cible)

    def test_reseau_hote_possible(self):
        linux = "linux"
        vide = {"DOCKER_CONFIG": "/nonexistent-docker-config"}
        self.assertTrue(
            mo.reseau_hote_possible(
                {"moteur": "podman", "sans_sudo": True}, linux, vide
            )
        )
        self.assertTrue(
            mo.reseau_hote_possible({"moteur": "docker"}, linux, vide)
        )
        self.assertFalse(
            mo.reseau_hote_possible(
                {"moteur": "docker", "rootless": True}, linux, vide
            )
        )
        self.assertFalse(
            mo.reseau_hote_possible(
                {"moteur": "docker", "docker_host": "unix:///x/docker.sock"},
                linux,
                vide,
            )
        )
        self.assertFalse(
            mo.reseau_hote_possible({"moteur": "podman"}, "darwin", vide)
        )
        self.assertFalse(mo.reseau_hote_possible(None, linux, vide))

    def test_un_moteur_joint_ailleurs_n_offre_pas_le_reseau_de_l_hote(self):
        """DOCKER_HOST ou CONTAINER_HOST hors socket unix, une connexion
        Podman nommée, un contexte Docker autre que « default » : le
        réseau de l'hôte est celui d'une autre machine."""
        linux = "linux"
        docker = {"moteur": "docker"}
        podman = {"moteur": "podman", "sans_sudo": True}
        base = {"DOCKER_CONFIG": "/nonexistent-docker-config"}
        for moteur, environ in (
            (docker, {**base, "DOCKER_HOST": "tcp://192.0.2.1:2376"}),
            (docker, {**base, "DOCKER_HOST": "ssh://exemple.test"}),
            (docker, {**base, "DOCKER_CONTEXT": "desktop-linux"}),
            (podman, {"CONTAINER_HOST": "ssh://exemple.test/run/p.sock"}),
            (podman, {"CONTAINER_CONNECTION": "distante"}),
        ):
            with self.subTest(environ=environ):
                self.assertFalse(
                    mo.reseau_hote_possible(moteur, linux, environ)
                )
        for environ in (
            {**base, "DOCKER_HOST": "unix:///var/run/docker.sock"},
            {**base, "DOCKER_CONTEXT": "default"},
        ):
            self.assertTrue(mo.reseau_hote_possible(docker, linux, environ))
        self.assertTrue(
            mo.reseau_hote_possible(
                podman, linux, {"CONTAINER_HOST": "unix:///run/p.sock"}
            )
        )

    def test_le_contexte_docker_se_lit_dans_la_configuration(self):
        with tempfile.TemporaryDirectory() as dossier:
            environ = {"DOCKER_CONFIG": dossier}
            self.assertEqual(mo.contexte_docker(environ), "")
            chemin = os.path.join(dossier, "config.json")
            with open(chemin, "w") as fichier:
                json.dump({"currentContext": "desktop-linux"}, fichier)
            self.assertEqual(mo.contexte_docker(environ), "desktop-linux")
            self.assertFalse(
                mo.reseau_hote_possible({"moteur": "docker"}, "linux", environ)
            )
            with open(chemin, "w") as fichier:
                fichier.write("{illisible")
            self.assertEqual(mo.contexte_docker(environ), "")
            self.assertEqual(
                mo.contexte_docker({**environ, "DOCKER_CONTEXT": "x"}), "x"
            )

    def test_un_mode_qui_refuse_le_reseau_de_l_hote_ne_le_recoit_pas(self):
        fiche = _outil()
        mode = Conteneur(
            image="docker.io/exemple/essai:1.2.3", reseau_hote=False
        )
        with tempfile.TemporaryDirectory() as dossier:
            souche = os.path.join(dossier, "exemple.test_1")
            ctx, montages = mo.contexte(fiche, mode, "x", {}, souche)
            with self.assertRaises(ValueError):
                mo.commande_lancement(
                    fiche,
                    mode,
                    ctx,
                    montages,
                    {"moteur": "podman", "sans_sudo": True},
                    options=(mo.OPTION_RESEAU_HOTE,),
                )

    def test_reseau_choisi(self):
        self.assertTrue(mo.reseau_choisi(("--network=host",)))
        self.assertTrue(mo.reseau_choisi(("--net", "host")))
        self.assertFalse(mo.reseau_choisi(("--shm-size=1g",)))

    def test_le_reseau_de_l_hote_s_ajoute_aux_options_du_mode(self):
        fiche = _outil()
        mode = Conteneur(
            image="docker.io/exemple/essai:1.2.3", options=("--shm-size=1g",)
        )
        with tempfile.TemporaryDirectory() as dossier:
            souche = os.path.join(dossier, "exemple.test_1")
            ctx, montages = mo.contexte(fiche, mode, "x", {}, souche)
            cmd, _, _ = mo.commande_lancement(
                fiche,
                mode,
                ctx,
                montages,
                {"moteur": "podman", "sans_sudo": True},
                options=(mo.OPTION_RESEAU_HOTE,),
            )
        self.assertLess(
            cmd.index("--shm-size=1g"), cmd.index("--network=host")
        )
        self.assertLess(
            cmd.index("--network=host"),
            cmd.index("docker.io/exemple/essai:1.2.3"),
        )


class TestVolumesEtGabarits(AvecDossier):
    def test_les_volumes_du_mode_se_montent(self):
        fiche = _outil()
        mode = Conteneur(
            image="docker.io/exemple/essai:1.2.3",
            volumes={"modeles": "/home/outil/modeles"},
        )
        souche = os.path.join(self.dossier, "exemple.test_1")
        _, montages = mo.contexte(
            fiche, mode, "x", {}, souche, racine=self.dossier
        )
        prive = os.path.join(et.chemin_prive("essai", self.dossier), "modeles")
        self.assertIn((prive, "/home/outil/modeles"), montages)
        self.assertEqual(
            mo.volumes_mode(fiche, mode, self.dossier),
            [(prive, "/home/outil/modeles")],
        )
        local = Venv(exigences=("x==1",), executable="x")
        self.assertEqual(mo.volumes_mode(fiche, local, self.dossier), [])

    def test_copier_gabarit_emporte_les_reglages_voisins(self):
        conf = os.path.join(self.dossier, et.CONF, "essai")
        os.makedirs(os.path.join(conf, "sous"))
        gabarit = (
            "services:\n  s:\n    volumes:\n"
            "      - ./reglage.xml:/etc/r.xml:ro\n"
            "      - ./lanceur.sh:/usr/local/bin/lanceur:ro\n"
            "      - ./absent.xml:/etc/a.xml:ro\n"
            "      - ../ailleurs.xml:/etc/b.xml:ro\n"
            "      - ./.env:/etc/env:ro\n"
            "      - ./Dockerfile:/etc/d:ro\n"
        )
        for nom, contenu in (
            ("docker-compose.yml", gabarit),
            ("reglage.xml", "<r/>\n"),
            ("lanceur.sh", "#!/bin/sh\n"),
            ("aide-locale.sh", "#!/bin/sh\n"),
            ("Dockerfile", "FROM x\n"),
            (".env", "SECRET=jamais\n"),
        ):
            with open(os.path.join(conf, nom), "w") as fichier:
                fichier.write(contenu)
        os.chmod(os.path.join(conf, "lanceur.sh"), 0o755)
        prive = et.creer_dossier_prive(et.chemin_prive("essai", self.dossier))
        with open(os.path.join(prive, ".env"), "w") as fichier:
            fichier.write("SECRET=du_deploiement\n")
        self.assertEqual(
            et.fichiers_voisins("essai", self.dossier),
            ["lanceur.sh", "reglage.xml"],
        )
        et.copier_gabarit("essai", self.dossier)
        self.assertEqual(
            sorted(os.listdir(prive)),
            [".env", "docker-compose.yml", "lanceur.sh", "reglage.xml"],
        )
        self.assertEqual(
            os.stat(os.path.join(prive, "lanceur.sh")).st_mode & 0o777, 0o755
        )
        with open(os.path.join(prive, ".env")) as fichier:
            self.assertEqual(fichier.read(), "SECRET=du_deploiement\n")

    def test_l_image_construite_ici_n_est_pas_tiree(self):
        fiche = _outil(
            genre="cli+service",
            service=_service(
                images=("erplibre/essai:1.0.0", "docker.io/exemple/b:1.0.0"),
                image_locale=ImageLocale(version="1.0.0"),
            ),
        )
        self.assertEqual(
            mo.image_service_locale(fiche), "erplibre/essai:1.0.0"
        )
        self.assertEqual(
            mo.images_service_a_tirer(fiche), ["docker.io/exemple/b:1.0.0"]
        )
        self.assertIsNone(mo.image_service_locale(_outil()))


class TestCapture(AvecDossier):
    """todo_journal.lancer_capture et le délai, sur de vrais processus."""

    def test_la_sortie_standard_va_au_fichier(self):
        from script.todo import todo_journal

        sortie = os.path.join(self.dossier, "r.json")
        with mock.patch("sys.stdout", io.StringIO()) as ecran:
            code = todo_journal.lancer_capture(
                ["sh", "-c", 'echo "{}"; echo erreur >&2; exit 3'],
                sortie,
                ecran=False,
            )
        self.assertEqual(code, 3)
        with open(sortie) as fichier:
            self.assertEqual(fichier.read(), "{}\n")
        self.assertEqual(os.stat(sortie).st_mode & 0o777, 0o600)
        self.assertIn("erreur", ecran.getvalue())
        self.assertNotIn("{}", ecran.getvalue())

    def test_la_sortie_d_erreur_a_son_fichier(self):
        from script.todo import todo_journal

        sortie = os.path.join(self.dossier, "r.txt")
        erreurs = os.path.join(self.dossier, "r.log")
        with mock.patch("sys.stdout", io.StringIO()) as ecran:
            todo_journal.lancer_capture(
                ["sh", "-c", "echo verdict; echo erreur >&2"],
                sortie,
                erreurs,
            )
        with open(erreurs) as fichier:
            self.assertEqual(fichier.read(), "erreur\n")
        self.assertIn("verdict", ecran.getvalue())

    def test_le_delai_arrete_la_commande(self):
        from script.todo import todo_journal

        with mock.patch("sys.stdout", io.StringIO()):
            code = todo_journal.lancer_journalise(
                ["sh", "-c", "sleep 30"], delai=0.2
            )
            capture = todo_journal.lancer_capture(
                ["sh", "-c", "sleep 30"],
                os.path.join(self.dossier, "r.txt"),
                delai=0.2,
            )
        self.assertEqual(code, todo_journal.CODE_DELAI)
        self.assertEqual(capture, todo_journal.CODE_DELAI)
        self.assertEqual(todo_journal.CODE_DELAI, spec.CODE_DUREE_MAX)


class TestLancementGenerique(AvecDossier):
    """Le bilan d'une analyse, la capture, le réseau et le Node du
    lancement, sur des fiches inventées, sans terminal ni moteur."""

    def setUp(self):
        super().setUp()
        for nom in (
            "script.todo.todo_i18n.get_lang",
            "script.todo.external_tools_menu.get_lang",
        ):
            correctif = mock.patch(nom, return_value="en")
            correctif.start()
            self.addCleanup(correctif.stop)

    def _todo(self):
        from script.todo.todo import TODO

        todo = TODO.__new__(TODO)
        todo.execute = mock.Mock()
        return TODO, todo

    def _analyser(self, fiche, code=0, ecrit=(".json",), lancement=None):
        """Lance _ext_cli_analyser sur `fiche` (mode venv) ; le lancement
        rend `code` et écrit les suffixes `ecrit`. Rend (résultat, texte
        affiché, arguments nommés reçus par _ext_lancer)."""
        TODO, todo = self._todo()
        souche = os.path.join(self.dossier, "exemple.test_1")
        recu = {}

        def lancer(cmd, env=None, cwd=None, **nommes):
            recu.update(nommes)
            for suffixe in ecrit:
                open(souche + suffixe, "w").close()
            return code

        correctifs = [
            mock.patch.object(mo, "outil", return_value=fiche),
            mock.patch.object(et, "mode_retenu", return_value="venv"),
            mock.patch.object(mo, "executable", return_value="/bin/true"),
            mock.patch.object(et, "souche_rapport", return_value=souche),
            mock.patch.object(et, "lu", return_value=None),
            mock.patch.object(
                TODO,
                "_ext_demander_cible",
                return_value="https://exemple.test/",
            ),
            mock.patch.object(
                TODO, "_ext_demander_options", return_value=spec.defauts(fiche)
            ),
            mock.patch.object(TODO, "_ext_lancer", side_effect=lancer),
            mock.patch("sys.stdout", io.StringIO()),
        ]
        if lancement:
            correctifs.append(
                mock.patch.object(
                    mo, "commande_lancement", return_value=lancement
                )
            )
        with contextlib.ExitStack() as pile:
            for correctif in correctifs:
                pile.enter_context(correctif)
            resultat = todo._ext_cli_analyser("essai")
            texte = sys.stdout.getvalue()
        return resultat, texte, recu

    VENV = (Venv(exigences=("x==1",), executable="x"),)

    def test_un_code_de_constat_est_une_reussite(self):
        fiche = _outil(modes=self.VENV, codes_constat=(2,))
        ok, texte, _ = self._analyser(fiche, code=2)
        self.assertTrue(ok)
        self.assertIn("findings", texte)
        self.assertNotIn("incomplete", texte)
        ok, texte, _ = self._analyser(_outil(modes=self.VENV), code=2)
        self.assertFalse(ok)
        self.assertIn("incomplete", texte)

    def test_un_resultat_parti_ailleurs_est_une_reussite(self):
        fiche = _outil(
            modes=self.VENV,
            apres=lambda c, code: ["ligne", Ailleurs("Sur le serveur")],
        )
        ok, texte, _ = self._analyser(fiche, ecrit=())
        self.assertTrue(ok)
        self.assertIn("✅ Sur le serveur", texte)
        self.assertNotIn("No report written", texte)
        self.assertNotIn("Aucun rapport", texte)
        fiche = _outil(modes=self.VENV, apres=lambda c, code: ["ligne"])
        self.assertFalse(self._analyser(fiche, ecrit=())[0])

    def test_la_duree_maximale_arrete_l_outil(self):
        fiche = _outil(
            modes=self.VENV, options=(QUESTION_DUREE,), duree_max="duree"
        )
        ok, texte, recu = self._analyser(fiche, code=spec.CODE_DUREE_MAX)
        self.assertEqual(recu["delai"], 60)
        self.assertFalse(ok)
        self.assertIn("1m", texte)

    def test_la_sortie_standard_devient_le_rapport(self):
        """Une vraie commande : sa sortie standard devient <souche>.txt ;
        une sortie vide ne laisse aucun fichier."""
        souche = os.path.join(self.dossier, "exemple.test_1")
        fiche = _outil(
            modes=self.VENV, rapports=(".txt",), sortie_standard=".txt"
        )
        lancement = (["sh", "-c", "echo verdict"], {}, self.dossier)
        ok, texte, _ = self._analyser(fiche, ecrit=(), lancement=lancement)
        self.assertTrue(ok)
        with open(souche + ".txt") as fichier:
            self.assertEqual(fichier.read(), "verdict\n")
        os.remove(souche + ".txt")
        lancement = (["sh", "-c", "true"], {}, self.dossier)
        ok, _, _ = self._analyser(fiche, ecrit=(), lancement=lancement)
        self.assertFalse(ok)
        self.assertFalse(os.path.exists(souche + ".txt"))

    def test_la_console_capturee_ne_prouve_aucun_rapport(self):
        """Une fiche qui attend un .json et capture sa console en .txt :
        un code de constat sans .json est un échec, sans « constats » ;
        avec le .json, une réussite qui liste la console à part."""
        souche = os.path.join(self.dossier, "exemple.test_1")
        fiche = _outil(
            modes=self.VENV,
            rapports=(".json", ".txt"),
            codes_constat=(1,),
            sortie_standard=".txt",
        )
        plante = (["sh", "-c", "echo connexion; exit 1"], {}, self.dossier)
        ok, texte, _ = self._analyser(fiche, ecrit=(), lancement=plante)
        self.assertFalse(ok)
        self.assertNotIn("findings", texte)
        self.assertIn("No report written (code 1)", texte)
        self.assertIn(f"Tool console: {souche}.txt", texte)
        self.assertNotIn("Report:", texte)
        constat = (
            ["sh", "-c", f"echo verdict; echo '{{}}' > {souche}.json; exit 1"],
            {},
            self.dossier,
        )
        ok, texte, _ = self._analyser(fiche, ecrit=(), lancement=constat)
        self.assertTrue(ok)
        self.assertIn("findings", texte)
        self.assertIn(f"Report: {souche}.json", texte)
        self.assertIn(f"Tool console: {souche}.txt", texte)

    def test_la_sortie_d_erreur_capturee_ne_prouve_aucun_rapport(self):
        fiche = _outil(
            modes=self.VENV,
            sortie_standard=".json",
            erreurs_standard=".log",
        )
        lancement = (["sh", "-c", "echo trace >&2"], {}, self.dossier)
        ok, texte, _ = self._analyser(fiche, ecrit=(), lancement=lancement)
        self.assertFalse(ok)
        self.assertIn("Tool console:", texte)

    def test_un_code_de_constat_sans_rapport_ne_parle_pas_de_constats(self):
        """La sortie standard EST le rapport : vide, elle s'efface, et le
        code de constat ne se dit pas à côté de « aucun rapport »."""
        fiche = _outil(
            modes=self.VENV,
            codes_constat=(1,),
            sortie_standard=".json",
        )
        lancement = (["sh", "-c", "exit 1"], {}, self.dossier)
        ok, texte, _ = self._analyser(fiche, ecrit=(), lancement=lancement)
        self.assertFalse(ok)
        self.assertNotIn("findings", texte)
        self.assertNotIn("incomplete", texte)
        self.assertIn("No report written (code 1)", texte)
        lancement = (["sh", "-c", "echo '[]'; exit 1"], {}, self.dossier)
        ok, texte, _ = self._analyser(fiche, ecrit=(), lancement=lancement)
        self.assertTrue(ok)
        self.assertIn("findings", texte)

    def test_le_node_hors_bornes_passe_par_mise(self):
        TODO, todo = self._todo()
        fiche = _outil(
            modes=(
                Npm(
                    paquet="x",
                    version="1.0.0",
                    executable="x",
                    node_min=(18, 0, 0),
                    node_max=(23,),
                ),
            )
        )
        with (
            mock.patch.object(et, "lu", return_value="systeme"),
            mock.patch.object(et, "version_node", return_value=(26, 0, 0)),
            mock.patch("shutil.which", return_value="/u/mise"),
            mock.patch("sys.stdout", io.StringIO()),
        ):
            self.assertEqual(
                todo._ext_node_lancement(fiche, fiche.modes[0]), "mise"
            )
        with (
            mock.patch.object(et, "lu", return_value="systeme"),
            mock.patch.object(et, "version_node", return_value=(26, 0, 0)),
            mock.patch("shutil.which", return_value=None),
            mock.patch("sys.stdout", io.StringIO()),
        ):
            self.assertIsNone(todo._ext_node_lancement(fiche, fiche.modes[0]))

    def test_une_cible_en_boucle_locale_propose_le_reseau_de_l_hote(self):
        TODO, todo = self._todo()
        fiche = _outil()
        mode = fiche.modes[0]
        podman = {"moteur": "podman", "sans_sudo": True}
        rootless = {"moteur": "docker", "rootless": True}
        cible = "http://127.0.0.1:8069/"
        local = {
            k: v
            for k, v in os.environ.items()
            if k not in ("CONTAINER_HOST", "CONTAINER_CONNECTION")
        }
        environnement = mock.patch.dict(os.environ, local, clear=True)
        environnement.start()
        self.addCleanup(environnement.stop)
        with (
            mock.patch("sys.platform", "linux"),
            mock.patch("sys.stdout", io.StringIO()),
            mock.patch.object(TODO, "_ext_oui", return_value=True),
        ):
            self.assertEqual(
                todo._ext_reseau_boucle(fiche, mode, podman, cible),
                ("--network=host",),
            )
            self.assertEqual(
                todo._ext_reseau_boucle(
                    fiche, mode, podman, "https://exemple.test/"
                ),
                (),
            )
            hote = Conteneur(
                image="docker.io/exemple/essai:1.2.3",
                options=("--network=host",),
            )
            self.assertEqual(
                todo._ext_reseau_boucle(fiche, hote, podman, cible), ()
            )
            self.assertEqual(
                todo._ext_reseau_boucle(fiche, mode, rootless, cible), ()
            )
        with (
            mock.patch("sys.platform", "linux"),
            mock.patch("sys.stdout", io.StringIO()) as ecran,
            mock.patch.object(TODO, "_ext_oui", return_value=False),
        ):
            self.assertIsNone(
                todo._ext_reseau_boucle(fiche, mode, rootless, cible)
            )
        self.assertIn("local mode", ecran.getvalue())

    def test_un_mode_qui_refuse_le_reseau_de_l_hote_n_en_propose_pas(self):
        TODO, todo = self._todo()
        fiche = _outil()
        mode = Conteneur(
            image="docker.io/exemple/essai:1.2.3", reseau_hote=False
        )
        podman = {"moteur": "podman", "sans_sudo": True}
        for continuer, attendu in ((True, ()), (False, None)):
            with (
                mock.patch("sys.platform", "linux"),
                mock.patch("sys.stdout", io.StringIO()) as ecran,
                mock.patch.object(
                    TODO, "_ext_oui", return_value=continuer
                ) as oui,
            ):
                self.assertEqual(
                    todo._ext_reseau_boucle(
                        fiche, mode, podman, "http://0.0.0.0:8069/"
                    ),
                    attendu,
                )
            self.assertNotIn("--network=host", oui.call_args.args[0])
            self.assertIn("never runs on the host network", ecran.getvalue())


class TestServicesGeneriques(AvecDossier):
    """Le déploiement d'un service inventé : image construite ici, mise en
    garde d'un outil intrusif, note, secrets hexadécimaux, indice."""

    def setUp(self):
        super().setUp()
        for nom in (
            "script.todo.todo_i18n.get_lang",
            "script.todo.external_tools_menu.get_lang",
        ):
            correctif = mock.patch(nom, return_value="en")
            correctif.start()
            self.addCleanup(correctif.stop)

    def _todo(self):
        from script.todo.todo import TODO

        todo = TODO.__new__(TODO)
        todo.execute = mock.Mock()
        return TODO, todo

    def test_la_construction_precede_le_tirage_des_seules_publiees(self):
        TODO, todo = self._todo()
        fiche = _outil(
            genre="cli+service",
            service=_service(
                images=("erplibre/essai:1.0.0", "docker.io/exemple/b:1.0.0"),
                image_locale=ImageLocale(
                    version="1.0.0", arguments_build={"V": "1"}
                ),
            ),
        )
        conf = os.path.join(self.dossier, "conf")
        os.makedirs(conf)
        open(os.path.join(conf, "Dockerfile"), "w").close()
        lances = []
        moteur = {"moteur": "podman", "sans_sudo": True}
        with (
            mock.patch.object(et, "registre", return_value={"essai": fiche}),
            mock.patch.object(et, "chemin_conf", return_value=conf),
            mock.patch.object(
                TODO,
                "_ext_lancer",
                side_effect=lambda c: lances.append(c) or 0,
            ),
            mock.patch.object(TODO, "_ext_compose") as compose,
            mock.patch("sys.stdout", io.StringIO()),
        ):
            self.assertTrue(todo._ext_images_service(moteur, "essai"))
        compose.assert_not_called()
        self.assertEqual(
            lances[0][:4], ["podman", "build", "-t", "erplibre/essai:1.0.0"]
        )
        self.assertIn("V=1", lances[0])
        self.assertNotIn("buildx", lances[0])
        self.assertEqual(
            lances[1:], [["podman", "pull", "docker.io/exemple/b:1.0.0"]]
        )

    def test_sans_image_locale_compose_tire(self):
        TODO, todo = self._todo()
        with (
            mock.patch.object(
                et, "registre", return_value={"essai": _outil()}
            ),
            mock.patch.object(TODO, "_ext_compose", return_value=0) as compose,
        ):
            self.assertTrue(todo._ext_images_service({}, "essai"))
        compose.assert_called_once_with({}, "essai", ["pull"])

    def test_un_service_intrusif_redit_la_garde_et_se_confirme(self):
        TODO, todo = self._todo()
        fiche = _outil(
            categorie="charge",
            intrusif=True,
            genre="cli+service",
            note=Texte("Note of the tool", "Note de l'outil"),
            service=_service(exposition_confirmee=True),
        )
        with (
            mock.patch.object(et, "registre", return_value={"essai": fiche}),
            mock.patch.object(et, "OUTILS", {"essai": {"bind": "ESSAI_BIND"}}),
            mock.patch.object(et, "deploye", return_value=True),
            mock.patch.object(TODO, "_ext_oui", return_value=False) as oui,
            mock.patch.object(TODO, "_ext_fiche_compose") as moteur,
            mock.patch("sys.stdout", io.StringIO()) as ecran,
        ):
            self.assertFalse(todo._ext_deployer("essai"))
            self.assertFalse(todo._ext_demarrer("essai"))
        self.assertEqual(oui.call_count, 2)
        moteur.assert_not_called()
        texte = ecran.getvalue()
        # La note se dit avant la mise en garde de l'outil intrusif.
        note = max(texte.find("Note of the tool"), texte.find("Note de l'"))
        self.assertGreaterEqual(note, 0)
        self.assertLess(note, texte.find("⚠"))
        with (
            mock.patch.object(
                et, "registre", return_value={"essai": _outil()}
            ),
            mock.patch.object(TODO, "_ext_oui") as oui,
        ):
            self.assertTrue(todo._ext_service_intrusif("essai"))
        oui.assert_not_called()

    def test_un_secret_hexadecimal_se_tire_hexadecimal(self):
        TODO, todo = self._todo()
        fiche = _outil(
            genre="cli+service",
            service=_service(
                secrets=(
                    Secret("ESSAI_HEX", 64, "hex"),
                    Secret("ESSAI_MDP"),
                )
            ),
        )
        with (
            mock.patch.object(et, "registre", return_value={"essai": fiche}),
            mock.patch(
                "script.todo.container_runtime.ressources_projet",
                return_value={},
            ),
        ):
            nouvelles = todo._ext_options_service(
                {}, "essai", "127.0.0.1", {"ESSAI_PORT": 4500}, {}
            )
        self.assertRegex(nouvelles["ESSAI_HEX"], r"^[0-9a-f]{64}$")
        self.assertRegex(nouvelles["ESSAI_MDP"], r"^[A-Za-z0-9]{32}$")

    def test_l_indice_de_demarrage_suit_l_adresse(self):
        TODO, todo = self._todo()
        fiche = _outil(
            genre="cli+service",
            service=_service(
                indice_demarrage=Texte("Start hint", "Indice de démarrage"),
                admin=Admin(indice=Texte("Admin hint", "Indice admin")),
            ),
        )
        with (
            mock.patch.object(et, "registre", return_value={"essai": fiche}),
            mock.patch.object(TODO, "_ext_attendre", return_value=True),
            mock.patch.object(
                et, "url_service", return_value="http://127.0.0.1:4500/"
            ),
            mock.patch("sys.stdout", io.StringIO()) as ecran,
        ):
            self.assertTrue(todo._ext_apres_demarrage({}, "essai", {}))
        texte = ecran.getvalue()
        self.assertTrue(
            "Start hint" in texte or "Indice de démarrage" in texte
        )

    def test_un_mode_perso_dit_son_effet(self):
        from script.todo import external_tools_generique as generique

        self.assertTrue(generique.EFFETS_TYPE["perso"].strip())

    def test_un_mode_perso_sans_etape_ne_dit_aucun_effet(self):
        """Un mode Perso qui n'installe rien n'annonce pas d'étapes."""
        from script.todo import external_tools_generique as generique

        effet = generique.ExternalToolsGenericMenuMixin._ext_effet_mode
        avec = Perso(
            nom="p",
            libelle=Texte(en="P", fr="P"),
            commandes=lambda dossier: [(["true"], {}, dossier)],
            executable=lambda dossier: "/bin/true",
        )
        sans = Perso(
            nom="p",
            libelle=Texte(en="P", fr="P"),
            commandes=lambda dossier: [],
            executable=lambda dossier: "/bin/true",
        )
        self.assertTrue(effet("essai", avec))
        self.assertEqual(effet("essai", sans), "")
        self.assertTrue(
            effet("essai", Conteneur(image="docker.io/exemple/essai:1.2.3"))
        )


class TestMenus(AvecDossier):
    """Les étapes du menu générique, sans terminal ni moteur."""

    def _todo(self):
        from script.todo.todo import TODO

        todo = TODO.__new__(TODO)
        todo.execute = mock.Mock()
        return TODO, todo

    def test_le_menu_sur_mesure_l_emporte(self):
        TODO, todo = self._todo()
        with mock.patch.object(TODO, "_ext_menu_testssl") as menu:
            todo._ext_outil("testssl")
        menu.assert_called_once_with()

    def test_le_menu_du_genre_recoit_la_cle(self):
        TODO, todo = self._todo()
        fiche = _outil()
        with (
            mock.patch.object(mo, "outil", return_value=fiche),
            mock.patch.object(TODO, "_ext_menu_cli") as menu,
        ):
            todo._ext_outil("essai")
        menu.assert_called_once_with(cle="essai")

    def test_le_fil_d_ariane_nomme_l_outil(self):
        TODO, todo = self._todo()
        with (
            mock.patch.object(
                TODO, "_ext_menu_testssl", lambda self: self._menu_header()
            ),
            mock.patch("script.todo.todo_telemetry.record"),
        ):
            entete = todo._ext_outil("testssl")
        self.assertIn("testssl.sh", entete)

    def _garde(self, saisie, tty=True):
        TODO, todo = self._todo()
        fiche = _outil(
            categorie="charge",
            intrusif=True,
            options=(Question("vus", Texte("U", "U"), "int", 10, 1, 200),),
        )
        souche = os.path.join(self.dossier, "exemple.test_1")
        with (
            mock.patch("sys.stdin") as entree,
            mock.patch("builtins.input", return_value=saisie),
            mock.patch.object(
                et, "adresses_resolues", return_value=["192.0.2.7"]
            ),
            mock.patch("builtins.print"),
        ):
            entree.isatty.return_value = tty
            ok = todo._ext_garde_intrusive(
                fiche, "https://exemple.test/", {"vus": 10}, souche, "1.0"
            )
        return ok, os.path.exists(souche + ".consent.json")

    def test_la_garde_accepte_l_hote_retape(self):
        self.assertEqual(self._garde("exemple.test"), (True, True))

    def test_la_garde_refuse_un_autre_hote_ou_un_oui(self):
        self.assertEqual(self._garde("y"), (False, False))
        self.assertEqual(self._garde("autre.test"), (False, False))
        self.assertEqual(self._garde(""), (False, False))

    def test_la_garde_refuse_sans_terminal(self):
        self.assertEqual(
            self._garde("exemple.test", tty=False), (False, False)
        )

    def test_l_analyse_ne_lance_rien_quand_la_garde_refuse(self):
        TODO, todo = self._todo()
        fiche = _outil(
            categorie="charge",
            intrusif=True,
            modes=(Venv(exigences=("x==1",), executable="x"),),
        )
        souche = os.path.join(self.dossier, "exemple.test_1")
        with (
            mock.patch.object(mo, "outil", return_value=fiche),
            mock.patch.object(et, "mode_retenu", return_value="venv"),
            mock.patch.object(mo, "executable", return_value="/bin/true"),
            mock.patch.object(et, "souche_rapport", return_value=souche),
            mock.patch.object(et, "lu", return_value=None),
            mock.patch.object(
                TODO,
                "_ext_demander_cible",
                return_value="https://exemple.test/",
            ),
            mock.patch.object(
                TODO, "_ext_garde_intrusive", return_value=False
            ) as garde,
            mock.patch.object(TODO, "_ext_lancer") as lancer,
        ):
            self.assertFalse(todo._ext_cli_analyser("essai"))
        garde.assert_called_once()
        lancer.assert_not_called()

    def test_l_analyse_lance_apres_la_garde_et_liste_les_rapports(self):
        TODO, todo = self._todo()
        fiche = _outil(
            categorie="charge",
            intrusif=True,
            modes=(Venv(exigences=("x==1",), executable="x"),),
            fichiers=lambda c: {"plan.js": "1"},
        )
        souche = os.path.join(self.dossier, "exemple.test_1")
        ordre = []

        def lancer(cmd, env=None, cwd=None):
            ordre.append("lancer")
            open(souche + ".json", "w").close()
            return 0

        def garde(*args):
            ordre.append("garde")
            return True

        with (
            mock.patch.object(mo, "outil", return_value=fiche),
            mock.patch.object(et, "mode_retenu", return_value="venv"),
            mock.patch.object(mo, "executable", return_value="/bin/true"),
            mock.patch.object(et, "souche_rapport", return_value=souche),
            mock.patch.object(et, "lu", return_value=None),
            mock.patch.object(
                TODO,
                "_ext_demander_cible",
                return_value="https://exemple.test/",
            ),
            mock.patch.object(TODO, "_ext_garde_intrusive", side_effect=garde),
            mock.patch.object(TODO, "_ext_lancer", side_effect=lancer),
            mock.patch("builtins.print"),
        ):
            self.assertTrue(todo._ext_cli_analyser("essai"))
        self.assertEqual(ordre, ["garde", "lancer"])
        self.assertTrue(os.path.exists(souche + ".plan.js"))

    def test_le_conteneur_lit_une_copie_de_l_entree(self):
        """Une cible « fichier » en conteneur : la copie est posée avant le
        lancement, 0600, puis retirée ; elle n'est pas un rapport."""
        TODO, todo = self._todo()
        fiche = _outil(cible="fichier")
        source = os.path.join(self.dossier, "acces.log")
        with open(source, "w") as fichier:
            fichier.write("ligne\n")
        rapports = et.creer_dossier_prive(os.path.join(self.dossier, "r"))
        souche = os.path.join(rapports, "acces.log_1")
        vu = {}

        def lancer(cmd, env=None, cwd=None):
            copie = souche + ".input.log"
            with open(copie) as fichier:
                vu["contenu"] = fichier.read()
            vu["mode"] = os.stat(copie).st_mode & 0o777
            vu["cmd"] = cmd
            open(souche + ".json", "w").close()
            return 0

        with (
            mock.patch.object(mo, "outil", return_value=fiche),
            mock.patch.object(et, "mode_retenu", return_value="container"),
            mock.patch.object(et, "souche_rapport", return_value=souche),
            mock.patch.object(
                TODO,
                "_ext_fiche",
                return_value={"moteur": "podman", "sans_sudo": True},
            ),
            mock.patch.object(et, "conteneur_en_root", return_value=False),
            mock.patch.object(
                TODO, "_ext_demander_cible", return_value=source
            ),
            mock.patch.object(TODO, "_ext_lancer", side_effect=lancer),
            mock.patch("builtins.print"),
        ):
            self.assertTrue(todo._ext_cli_analyser("essai"))
        self.assertEqual(vu["contenu"], "ligne\n")
        self.assertEqual(vu["mode"], 0o600)
        self.assertIn("/reports/acces.log_1.input.log", vu["cmd"])
        self.assertFalse(any(self.dossier + ":" in a for a in vu["cmd"]))
        self.assertFalse(os.path.exists(souche + ".input.log"))
        self.assertTrue(os.path.exists(source))

    def test_une_option_texte_sans_defaut_rend_vide(self):
        TODO, todo = self._todo()
        question = Question("entete", Texte("H", "H"), "texte", None)
        with mock.patch(
            "click.prompt", side_effect=lambda texte, **o: o["default"]
        ) as invite:
            self.assertEqual(todo._ext_demander_option(question), "")
        self.assertEqual(invite.call_args.kwargs["default"], "")
        self.assertFalse(invite.call_args.kwargs["show_default"])

    def test_le_navigateur_trouve_sans_question(self):
        TODO, todo = self._todo()
        with (
            mock.patch.object(
                mo,
                "chromium_distribution",
                return_value=("/usr/bin/chromium", False),
            ),
            mock.patch("builtins.print"),
        ):
            self.assertEqual(todo._ext_navigateur(), "/usr/bin/chromium")

    def test_sans_navigateur_l_installation_se_propose(self):
        TODO, todo = self._todo()
        with (
            mock.patch.object(
                mo, "chromium_distribution", return_value=(None, False)
            ),
            mock.patch("sys.platform", "linux"),
            mock.patch(
                "script.todo.todo_install.os_id", return_value="debian"
            ),
            mock.patch(
                "script.todo.todo_install.family", return_value="apt-get"
            ),
            mock.patch(
                "script.todo.todo_install.ask_and_install", return_value=None
            ) as installer,
            mock.patch("builtins.print"),
        ):
            self.assertIsNone(todo._ext_navigateur())
        etapes = installer.call_args[0][1]
        self.assertIn("chromium", etapes[-1])

    def test_le_mode_installe_est_retenu(self):
        TODO, todo = self._todo()
        fiche = _outil(cle="testssl")
        with (
            mock.patch.object(mo, "outil", return_value=fiche),
            mock.patch.object(
                TODO, "_ext_fiche_silencieuse", return_value=None
            ),
            mock.patch.object(
                TODO, "_container_choix_numerote", return_value=0
            ),
            mock.patch.object(
                TODO, "_ext_installer_conteneur", return_value=True
            ),
            mock.patch.object(et, "retenir") as retenir,
            mock.patch("builtins.print"),
        ):
            self.assertTrue(todo._ext_installer("testssl"))
        retenir.assert_called_once_with("testssl", mode="container")

    def test_l_arbre_de_la_telemetrie_suit_le_registre(self):
        from script.todo import todo_telemetry

        arbre = todo_telemetry.build_code_tree()

        def trouver(noeud, libelle):
            if noeud["label"] == libelle:
                return noeud
            for enfant in noeud["children"]:
                trouve = trouver(enfant, libelle)
                if trouve:
                    return trouve
            return None

        outils = trouver(arbre, "External tools")
        libelles = [c["label"] for c in outils["children"] if c["is_menu"]]
        self.assertEqual(
            sorted(libelles), sorted(f.libelle for f in REGISTRE.values())
        )


if __name__ == "__main__":
    unittest.main()
