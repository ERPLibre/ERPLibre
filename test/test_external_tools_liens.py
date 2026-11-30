#!/usr/bin/env python3
# © 2026 TechnoLibre (http://www.technolibre.ca)
# License AGPL-3.0 or later (http://www.gnu.org/licenses/agpl)
"""Les fiches de la catégorie « Liens et exploration ».

lychee, LinkChecker, muffet, Wget --spider, Scrapy et HTTrack. Chaque
crochet est appelé sur un Contexte construit par le moteur (mo.contexte)
dans un dossier temporaire, en local et en conteneur : arguments exacts,
plafonds réappliqués, araignée Scrapy qui se lit (ast.parse), résumés tirés
de rapports d'exemple inventés, rapports absents ou abîmés qui ne lèvent
pas. Le rapport de muffet est sa sortie standard, que le moteur garde
(sortie_standard) : la fiche le déclare, sans lanceur à elle.

Les cibles sont des noms et adresses réservés à la documentation et aux
essais (exemple.test, 192.0.2.0/24, 2001:db8::/32).
"""

import ast
import json
import os
import re
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from script.todo import external_tools as et
from script.todo import external_tools_moteur as mo
from script.todo import external_tools_spec as spec
from script.todo.external_tools_specs import liens

RACINE = Path(et.RACINE)
CONF = RACINE / "conf" / "external_tools"
CIBLE = "https://exemple.test/"
NOM = "exemple.test_20260101-000000"


def _contexte(fiche, nom_mode, dossier, cible=CIBLE, options=None, **kw):
    """(ctx, montages) du mode `nom_mode`, les options plafonnées comme le
    fait le menu ; la souche vit dans `dossier`/reports/."""
    mode = mo.mode_par_nom(fiche, nom_mode)
    valeurs = spec.plafonner(fiche, {**spec.defauts(fiche), **(options or {})})
    souche = os.path.join(dossier, "reports", NOM)
    os.makedirs(os.path.dirname(souche), exist_ok=True)
    return mo.contexte(
        fiche, mode, cible, valeurs, souche, racine=dossier, **kw
    )


def _valeur(args, drapeau):
    """La valeur qui suit `drapeau` dans `args`."""
    return args[args.index(drapeau) + 1]


class _Dossier(unittest.TestCase):
    """Un dossier temporaire par test, et la langue du CLI fixée."""

    langue = "fr"

    def setUp(self):
        self.dossier = tempfile.mkdtemp(prefix="liens_")
        self.addCleanup(shutil.rmtree, self.dossier, True)
        rustine = mock.patch.object(
            liens, "get_lang", return_value=self.langue
        )
        rustine.start()
        self.addCleanup(rustine.stop)

    def ecrire(self, chemin, texte):
        with open(chemin, "w", encoding="utf-8") as fichier:
            fichier.write(texte)
        return chemin


class TestFiches(unittest.TestCase):
    def test_les_six_fiches_sont_valides_et_rangees(self):
        fiches = liens.OUTILS_CATEGORIE
        self.assertEqual(
            [f.cle for f in fiches],
            ["lychee", "linkchecker", "muffet", "wget_spider", "scrapy"]
            + ["httrack"],
        )
        self.assertEqual([f.rang for f in fiches], [10, 20, 30, 40, 50, 60])
        for fiche in fiches:
            with self.subTest(cle=fiche.cle):
                self.assertEqual(spec.valider_outil(fiche), [])
                self.assertEqual(fiche.categorie, "liens")
                self.assertEqual(fiche.genre, "cli")
                self.assertIsNone(fiche.service)
                self.assertIsNone(fiche.menu)
                self.assertFalse(fiche.navigateur)

    def test_seul_httrack_est_intrusif(self):
        self.assertEqual(
            [f.cle for f in liens.OUTILS_CATEGORIE if f.intrusif],
            ["httrack"],
        )
        self.assertIn(liens.HTTRACK.cible, spec.CIBLES_INTRUSIVES)

    def test_le_premier_mode_est_local(self):
        for fiche in liens.OUTILS_CATEGORIE:
            with self.subTest(cle=fiche.cle):
                premier = fiche.modes[0].TYPE
                if fiche.cle in ("wget_spider", "httrack"):
                    # Ni binaire publié ni installation privée : le paquet.
                    self.assertEqual(premier, "paquet")
                else:
                    self.assertIn(premier, spec.TYPES_LOCAUX)
                self.assertIn(fiche.modes[-1].TYPE, spec.TYPES_CONTENEUR)

    def test_chaque_image_locale_a_son_dockerfile(self):
        for fiche in liens.OUTILS_CATEGORIE:
            for mode in fiche.modes:
                if mode.TYPE != "image_locale":
                    continue
                with self.subTest(cle=fiche.cle):
                    texte = (CONF / fiche.cle / "Dockerfile").read_text(
                        encoding="utf-8"
                    )
                    bases = re.findall(r"^FROM\s+(\S+)", texte, re.M)
                    self.assertTrue(bases)
                    for base in bases:
                        self.assertTrue(spec.image_epinglee(base), base)
                    self.assertNotIn("webhttrack", texte)

    def test_les_codes_de_constat(self):
        """Les codes qui disent des liens cassés, rapport complet."""
        self.assertEqual(liens.LYCHEE.codes_constat, (2,))
        self.assertEqual(liens.LINKCHECKER.codes_constat, (1,))
        self.assertEqual(liens.MUFFET.codes_constat, (1,))
        self.assertEqual(liens.WGET_SPIDER.codes_constat, ())

    def test_le_dockerfile_de_scrapy_epingle_scrapy(self):
        dockerfile_scrapy = (CONF / "scrapy" / "Dockerfile").read_text(
            encoding="utf-8"
        )
        self.assertIn(f"scrapy=={liens.SCRAPY_VERSION}", dockerfile_scrapy)

    def test_les_paquets_par_famille(self):
        attendus = {
            ("lychee", "pacman"): ["lychee"],
            ("lychee", "zypper"): ["lychee"],
            ("lychee", "apt-get"): None,
            ("lychee", "dnf"): None,
            ("linkchecker", "pacman"): None,
            ("linkchecker", "apt-get"): ["linkchecker"],
            ("linkchecker", "zypper"): ["python3-linkchecker"],
            ("wget_spider", "dnf"): ["wget1"],
            ("wget_spider", "apt-get"): ["wget"],
            ("scrapy", "pacman"): ["scrapy"],
            ("scrapy", "apt-get"): ["python3-scrapy"],
            ("scrapy", "zypper"): ["python313-Scrapy"],
            ("httrack", "dnf"): ["httrack"],
        }
        fiches = {f.cle: f for f in liens.OUTILS_CATEGORIE}
        for (cle, famille), paquets in attendus.items():
            with self.subTest(cle=cle, famille=famille):
                mode = mo.mode_par_nom(fiches[cle], "package")
                resolu = mo.paquets_mode(mode, famille)
                self.assertEqual(
                    resolu if resolu is None else resolu[0], paquets
                )

    def test_les_sommes_de_lychee_couvrent_ses_architectures(self):
        mode = liens.LYCHEE.modes[0]
        self.assertEqual(set(mode.archs.values()), set(mode.sha256))
        self.assertEqual(
            mo.url_binaire(mode, "aarch64"),
            "https://github.com/lycheeverse/lychee/releases/download/"
            "lychee-v0.24.2/lychee-aarch64-unknown-linux-musl.tar.gz",
        )
        self.assertEqual(
            mo.membre_binaire(mode, "x86_64"),
            "lychee-x86_64-unknown-linux-musl/lychee",
        )

    def test_les_motifs_de_version(self):
        lire = mo.lire_version
        wget = liens.WGET_SPIDER.version
        self.assertEqual(
            lire("GNU Wget 1.25.0 built on linux-gnu.", wget.motif),
            (1, 25, 0),
        )
        # Les messages traduits séparent par une espace insécable.
        self.assertEqual(
            lire("GNU Wget\xa01.21.3 compilé", wget.motif)[:2], (1, 21)
        )
        self.assertIsNone(lire("GNU Wget2 2.3.0 - multithreaded", wget.motif))
        self.assertEqual(
            lire("lychee 0.24.2", liens.LYCHEE.version.motif), (0, 24, 2)
        )
        self.assertEqual(
            lire(
                "Scrapy 2.20.0 - no active project", liens.SCRAPY.version.motif
            ),
            (2, 20, 0),
        )
        self.assertEqual(
            lire("2.11.10\n", liens.MUFFET.version.motif), (2, 11, 10)
        )


class TestLychee(_Dossier):
    def test_arguments_par_defaut_en_local(self):
        ctx, _ = _contexte(liens.LYCHEE, "binary", self.dossier)
        args, env = liens.LYCHEE.arguments(ctx)
        self.assertEqual(env, {})
        self.assertEqual(args[0], CIBLE)
        self.assertEqual(_valeur(args, "--format"), "json")
        self.assertEqual(_valeur(args, "--output"), ctx.souche + ".json")
        self.assertEqual(_valeur(args, "--max-concurrency"), "8")
        self.assertEqual(_valeur(args, "--host-concurrency"), "2")
        self.assertEqual(_valeur(args, "--host-request-interval"), "500ms")
        self.assertEqual(_valeur(args, "--timeout"), "20")
        self.assertIn("--no-progress", args)
        self.assertNotIn("--include", args)
        self.assertNotIn("--cache", args)

    def test_plafonds_et_conteneur(self):
        ctx, montages = _contexte(
            liens.LYCHEE,
            "container",
            self.dossier,
            options={"concurrence": 999, "intervalle": "1h", "delai": 1},
        )
        args, _ = liens.LYCHEE.arguments(ctx)
        self.assertEqual(_valeur(args, "--max-concurrency"), "32")
        self.assertEqual(_valeur(args, "--host-concurrency"), "2")
        self.assertEqual(_valeur(args, "--host-request-interval"), "10s")
        self.assertEqual(_valeur(args, "--timeout"), "5")
        self.assertEqual(_valeur(args, "--output"), f"/reports/{NOM}.json")
        self.assertEqual(montages[0][1], "/reports")

    def test_une_concurrence_basse_borne_aussi_celle_par_hote(self):
        ctx, _ = _contexte(
            liens.LYCHEE, "binary", self.dossier, options={"concurrence": 1}
        )
        args, _ = liens.LYCHEE.arguments(ctx)
        self.assertEqual(_valeur(args, "--host-concurrency"), "1")

    def test_sans_liens_externes_seul_l_hote_passe(self):
        ctx, _ = _contexte(
            liens.LYCHEE,
            "binary",
            self.dossier,
            cible="https://exemple.test:8443/page",
            options={"externes": False},
        )
        args, _ = liens.LYCHEE.arguments(ctx)
        motif = _valeur(args, "--include")
        self.assertEqual(_valeur(args, "--exclude"), ".*")
        for url in (
            "https://exemple.test/",
            "http://exemple.test:8080/a?b",
            "https://exemple.test",
            "https://exemple.test#ancre",
        ):
            self.assertRegex(url, motif)
        for url in (
            "https://exemple.test.autre.test/",
            "https://autre.test/exemple.test/",
            "https://sous.exemple.test/",
            "https://exempleXtest/",
        ):
            self.assertNotRegex(url, motif)

    def test_motif_ipv6_et_sans_hote(self):
        motif = liens.motif_hote_interne("http://[2001:db8::1]:8080/")
        self.assertRegex("http://[2001:db8::1]/x", motif)
        self.assertNotRegex("http://[2001:db8::12]/x", motif)
        self.assertRegex(
            "https://192.0.2.10:81/",
            liens.motif_hote_interne("https://192.0.2.10/"),
        )
        self.assertEqual(liens.motif_hote_interne("pas une url"), "")

    def test_resume_d_un_rapport_invente(self):
        rapport = {
            "total": 5,
            "successful": 2,
            "errors": 1,
            "timeouts": 1,
            "excludes": 1,
            "error_map": {
                "https://exemple.test/": [
                    {
                        "url": "https://exemple.test/absent",
                        "status": {"text": "Rejected", "code": 404},
                    }
                ]
            },
            "timeout_map": {
                "https://exemple.test/b": [
                    {
                        "url": "https://192.0.2.7/lent",
                        "status": {
                            "text": "Timeout (error sending request for url"
                            " (https://192.0.2.7/lent))"
                        },
                    }
                ]
            },
        }
        self.assertEqual(
            liens.lychee_resume(rapport),
            [
                "5 liens : 2 valides, 2 cassés, 1 autres",
                "404 https://exemple.test/absent ← https://exemple.test/",
                "Timeout https://192.0.2.7/lent ← https://exemple.test/b",
            ],
        )
        self.assertEqual(liens.lychee_resume({"autre": 1}), [])
        self.assertEqual(liens.lychee_resume([]), [])

    def test_apres_lit_le_rapport(self):
        """Le code 2 se dit par le moteur (codes_constat) : le résumé ne
        le répète pas."""
        ctx, _ = _contexte(liens.LYCHEE, "binary", self.dossier)
        self.assertEqual(liens.LYCHEE.apres(ctx, 2), [])
        self.ecrire(ctx.souche + ".json", "{abîmé")
        self.assertEqual(liens.LYCHEE.apres(ctx, 2), [])
        self.ecrire(
            ctx.souche + ".json",
            json.dumps({"total": 1, "successful": 1, "errors": 0}),
        )
        self.assertEqual(len(liens.LYCHEE.apres(ctx, 0)), 1)
        self.assertEqual(len(liens.LYCHEE.apres(ctx, 2)), 1)

    def test_les_details_s_arretent_a_lignes_max(self):
        erreurs = [
            {"url": f"https://exemple.test/{n}", "status": {"code": 404}}
            for n in range(liens.LIGNES_MAX + 5)
        ]
        rapport = {"total": 25, "error_map": {CIBLE: erreurs}}
        lignes = liens.lychee_resume(rapport)
        self.assertEqual(len(lignes), 1 + liens.LIGNES_MAX + 1)
        self.assertIn("5", lignes[-1])


class TestLinkChecker(_Dossier):
    CSV = (
        "# created by LinkChecker at 2026-01-01 00:00:00+000\n"
        "# Read the documentation at https://exemple.test/doc\n"
        "urlname;parentname;base;result;warningstring;infostring;valid;url;"
        "line;column;name;dltime;size;checktime;cached;level;modified\n"
        "absent.html;https://exemple.test/;;404 Not Found;;;False;"
        "https://exemple.test/absent.html;3;1;x;-1;460;0.3;0;1;\n"
        "lent.html;https://exemple.test/a;;;Slow;;True;"
        "https://exemple.test/lent.html;1;2;y;-1;460;0.3;0;2;\n"
        "# Stopped checking at 2026-01-01 00:00:03+000 (3 seconds)\n"
    )

    def test_arguments_en_local(self):
        ctx, _ = _contexte(liens.LINKCHECKER, "venv", self.dossier)
        args, env = liens.LINKCHECKER.arguments(ctx)
        self.assertEqual(args[-1], CIBLE)
        self.assertIn("--recursion-level=3", args)
        self.assertIn("--threads=4", args)
        self.assertIn("--timeout=30", args)
        self.assertNotIn("--check-extern", args)
        sorties = [a for a in args if a.startswith(("csv/", "html/"))]
        self.assertEqual(
            sorties,
            [
                f"csv/utf-8/{ctx.souche}.csv",
                f"html/utf-8/{ctx.souche}.html",
            ],
        )
        # Un chemin absolu donne la double barre que LinkChecker attend.
        self.assertIn("utf-8//", sorties[0])
        xdg = os.path.join(et.chemin_prive("linkchecker", self.dossier), "xdg")
        self.assertEqual(env["XDG_CONFIG_HOME"], f"{xdg}/config")
        self.assertEqual(env["XDG_DATA_HOME"], f"{xdg}/data")

    def test_plafonds_externes_et_conteneur(self):
        ctx, _ = _contexte(
            liens.LINKCHECKER,
            "container",
            self.dossier,
            options={"profondeur": 99, "fils": 99, "externes": True},
        )
        args, env = liens.LINKCHECKER.arguments(ctx)
        self.assertIn("--recursion-level=10", args)
        self.assertIn("--threads=10", args)
        self.assertIn("--check-extern", args)
        self.assertIn(f"csv/utf-8//reports/{NOM}.csv", args)
        self.assertEqual(env["XDG_CONFIG_HOME"], "/tmp/linkchecker/config")

    def test_lecture_et_resume_du_csv(self):
        lignes = liens.linkchecker_lire_csv(self.CSV)
        self.assertEqual(len(lignes), 2)
        self.assertEqual(lignes[0]["valid"], "False")
        self.assertEqual(
            liens.linkchecker_resume(lignes),
            [
                "1 liens cassés, 1 avertissements",
                "404 Not Found https://exemple.test/absent.html ←"
                " https://exemple.test/",
            ],
        )
        self.assertEqual(liens.linkchecker_lire_csv("# rien\n"), [])
        self.assertEqual(liens.linkchecker_lire_csv("a;b\n1;2\n"), [])

    def test_apres(self):
        ctx, _ = _contexte(liens.LINKCHECKER, "venv", self.dossier)
        self.assertEqual(liens.LINKCHECKER.apres(ctx, 1), [])
        self.ecrire(ctx.souche + ".csv", "n'importe quoi")
        self.assertEqual(
            liens.LINKCHECKER.apres(ctx, 0),
            ["0 liens cassés, 0 avertissements"],
        )
        self.ecrire(ctx.souche + ".csv", self.CSV)
        lignes = liens.LINKCHECKER.apres(ctx, 1)
        self.assertEqual(len(lignes), 2)
        self.assertFalse(lignes[-1].startswith("Code 1"))


class TestMuffet(_Dossier):
    def test_le_code_1_sans_rapport_ne_parle_pas_de_constats(self):
        """muffet sort aussi en 1 quand la page de départ ou robots.txt ne
        se lit pas : sans rapport, le bilan dit l'arrêt et l'échec, jamais
        un constat."""
        import io

        from script.todo import external_tools_generique as generique
        from script.todo.todo_i18n import t

        ctx, _ = _contexte(liens.MUFFET, "binary", self.dossier)
        with (
            mock.patch("script.todo.todo_i18n.get_lang", return_value="fr"),
            mock.patch("sys.stdout", new_callable=io.StringIO) as ecran,
        ):
            constat = t(
                "{outil} ended with code {code}: it reports findings,"
                " see the summary."
            ).format(outil=liens.MUFFET.libelle, code=1)
            ok = generique.ExternalToolsGenericMenuMixin()._ext_bilan(
                liens.MUFFET, ctx, 1, ctx.souche, {}, None
            )
        self.assertFalse(ok)
        self.assertNotIn(constat, ecran.getvalue())
        self.assertIn("(code 1)", ecran.getvalue())

    def test_binaire_epingle_et_image_publiee(self):
        """Le binaire vérifié par sha256 et l'image publiée ; le rapport
        est la sortie standard, gardée sans être affichée, et la durée
        maximale passe par le moteur."""
        binaire, conteneur = liens.MUFFET.modes
        self.assertEqual((binaire.TYPE, binaire.nom), ("binaire", "binary"))
        self.assertEqual(
            mo.url_binaire(binaire, "arm64"),
            "https://github.com/raviqqe/muffet/releases/download/"
            "v2.11.10/muffet_linux_arm64.tar.gz",
        )
        self.assertEqual(mo.membre_binaire(binaire, "amd64"), "muffet")
        for somme in liens.MUFFET_SHA256.values():
            self.assertRegex(somme, r"^[0-9a-f]{64}$")
        self.assertEqual(conteneur.TYPE, "conteneur")
        self.assertEqual(
            conteneur.image, f"docker.io/raviqqe/muffet:{liens.MUFFET_VERSION}"
        )
        self.assertEqual(liens.MUFFET.sortie_standard, ".json")
        self.assertFalse(liens.MUFFET.sortie_ecran)
        self.assertEqual(liens.MUFFET.duree_max, "duree_max")
        self.assertFalse((CONF / "muffet").exists())
        self.assertEqual(
            mo.captures_console(liens.MUFFET, os.path.join("/r", NOM)), []
        )

    def test_arguments_identiques_en_local_et_en_conteneur(self):
        for nom in ("binary", "container"):
            with self.subTest(mode=nom):
                ctx, _ = _contexte(liens.MUFFET, nom, self.dossier)
                args, env = liens.MUFFET.arguments(ctx)
                self.assertEqual(env, {})
                self.assertEqual(args[-1], CIBLE)
                self.assertEqual(args[0], "--format=json")
                self.assertIn("--max-connections=16", args)
                self.assertIn("--max-connections-per-host=4", args)
                self.assertIn("--rate-limit=5", args)
                self.assertIn("--follow-robots-txt", args)
                self.assertNotIn("--one-page-only", args)
                self.assertFalse(any(".json" in a for a in args))

    def test_plafonds_robots_et_une_page(self):
        options = spec.plafonner(
            liens.MUFFET,
            {
                "connexions": 64,
                "debit": 500,
                "robots": False,
                "une_page": True,
                "duree_max": "9h",
            },
        )
        self.assertEqual(options["duree_max"], "4h")
        ctx, _ = _contexte(
            liens.MUFFET, "binary", self.dossier, CIBLE, options
        )
        args, _ = liens.MUFFET.arguments(ctx)
        self.assertIn("--max-connections-per-host=8", args)
        self.assertIn("--rate-limit=20", args)
        self.assertNotIn("--follow-robots-txt", args)
        self.assertIn("--one-page-only", args)

    def test_rapport_absent_selon_robots_et_duree(self):
        """robots.txt n'est évoqué que s'il était suivi ; l'échéance de
        la durée maximale se dit, rapport absent ou tronqué."""
        vide = "Aucun rapport : muffet s'est arrêté avant de vérifier"
        for robots in (True, False):
            with self.subTest(robots=robots):
                ctx, _ = _contexte(
                    liens.MUFFET,
                    "binary",
                    self.dossier,
                    options={"robots": robots},
                )
                lignes = liens.MUFFET.apres(ctx, 1)
                self.assertTrue(lignes[0].startswith(vide), lignes)
                self.assertEqual(
                    any("robots.txt" in ligne for ligne in lignes), robots
                )
                self.assertEqual(len(lignes), 2 if robots else 1)
                for texte in (None, '[{"url": "https://exemple.test/"'):
                    if texte is not None:
                        self.ecrire(ctx.souche + ".json", texte)
                    lignes = liens.MUFFET.apres(ctx, spec.CODE_DUREE_MAX)
                    self.assertEqual(len(lignes), 1)
                    self.assertTrue(
                        lignes[0].startswith("Durée maximale atteinte"),
                        lignes,
                    )
                os.remove(ctx.souche + ".json")

    def test_liens_casses_et_apres(self):
        rapport = [
            {
                "url": "https://exemple.test/",
                "links": [
                    {"url": "https://exemple.test/absent", "error": "404"},
                    {"url": "https://exemple.test/ok"},
                ],
            },
            "abîmé",
        ]
        self.assertEqual(
            liens.muffet_casses(rapport),
            [("https://exemple.test/", "https://exemple.test/absent", "404")],
        )
        self.assertEqual(liens.muffet_casses({"url": 1}), [])
        ctx, _ = _contexte(liens.MUFFET, "binary", self.dossier)
        self.assertEqual(liens.MUFFET.apres(ctx, 0), [])
        self.ecrire(ctx.souche + ".json", "[abîmé")
        self.assertEqual(liens.MUFFET.apres(ctx, 1), [])
        self.ecrire(ctx.souche + ".json", "[]")
        self.assertEqual(
            liens.MUFFET.apres(ctx, 0), ["Aucun lien cassé trouvé."]
        )
        self.ecrire(ctx.souche + ".json", json.dumps(rapport[:1]))
        self.assertEqual(
            liens.MUFFET.apres(ctx, 1),
            [
                "1 liens cassés",
                "404 https://exemple.test/absent ← https://exemple.test/",
            ],
        )


class TestWget(_Dossier):
    JOURNAL = (
        "2026-01-01 00:00:00 URL:https://exemple.test/ [210/210] ->"
        ' "index.html.tmp.tmp" [1]\n'
        "2026-01-01 00:00:01 URL:https://exemple.test/robots.txt [23/23] ->"
        ' "robots.txt" [1]\n'
        "https://exemple.test/absent.html:\n"
        "Remote file does not exist -- broken link!!!\n"
        "2026-01-01 00:00:02 URL: https://exemple.test/logo.png 200 OK\n"
        "2026-01-01 00:00:03 URL:https://exemple.test/ [210/210] ->"
        ' "index.html.tmp.tmp" [1]\n'
        "Found 2 broken links.\n"
        "\n"
        "https://exemple.test/absent.html\n"
        "https://exemple.test/disparu/x.html\n"
        "\n"
        "FINISHED --2026-01-01 00:00:04--\n"
        "Total wall clock time: 4.0s\n"
    )

    def test_arguments_en_local_et_en_conteneur(self):
        for nom, rapports in (("package", None), ("local-image", "/reports")):
            with self.subTest(mode=nom):
                ctx, _ = _contexte(liens.WGET_SPIDER, nom, self.dossier)
                args, env = liens.WGET_SPIDER.arguments(ctx)
                self.assertEqual(env, {"LC_ALL": "C"})
                self.assertEqual(args[-1], CIBLE)
                self.assertEqual(args[:2], ["--spider", "--recursive"])
                self.assertIn("--level=3", args)
                self.assertIn("--wait=1", args)
                self.assertIn("--random-wait", args)
                self.assertIn("--execute=robots=on", args)
                self.assertIn("--no-directories", args)
                self.assertNotIn("--span-hosts", args)
                self.assertIn(f"--output-file={ctx.sortie('.log')}", args)
                attendu = rapports or os.path.dirname(ctx.souche)
                self.assertIn(f"--directory-prefix={attendu}", args)

    def test_plafonds(self):
        ctx, _ = _contexte(
            liens.WGET_SPIDER,
            "package",
            self.dossier,
            options={"profondeur": 50, "attente": 0, "delai": 999},
        )
        args, _ = liens.WGET_SPIDER.arguments(ctx)
        self.assertIn("--level=10", args)
        self.assertIn("--wait=1", args)
        self.assertIn("--timeout=120", args)

    def test_lecture_du_journal(self):
        lu = liens.wget_lire_journal(self.JOURNAL)
        self.assertEqual(
            lu["verifiees"],
            [
                "https://exemple.test/",
                "https://exemple.test/robots.txt",
                "https://exemple.test/logo.png",
            ],
        )
        self.assertEqual(
            lu["casses"],
            [
                "https://exemple.test/absent.html",
                "https://exemple.test/disparu/x.html",
            ],
        )
        self.assertTrue(lu["termine"])
        sans = liens.wget_lire_journal("Found no broken links.\n\nFINISHED\n")
        self.assertEqual(sans["casses"], [])
        self.assertEqual(
            liens.wget_lire_journal(""),
            {"verifiees": [], "casses": [], "termine": False},
        )

    def test_apres_resume_le_journal_sans_rien_ecrire(self):
        ctx, _ = _contexte(liens.WGET_SPIDER, "package", self.dossier)
        self.assertEqual(liens.WGET_SPIDER.apres(ctx, 8), [])
        self.assertFalse(os.path.exists(ctx.souche + ".json"))
        self.ecrire(ctx.souche + ".log", self.JOURNAL)
        lignes = liens.WGET_SPIDER.apres(ctx, 8)
        self.assertEqual(
            lignes[:4],
            [
                "3 adresses ont répondu",
                "2 liens cassés",
                "https://exemple.test/absent.html",
                "https://exemple.test/disparu/x.html",
            ],
        )
        self.assertTrue(lignes[4].startswith("Code 8"))
        self.assertEqual(len(lignes), 5)
        self.assertEqual(
            os.listdir(os.path.dirname(ctx.souche)), [NOM + ".log"]
        )
        self.assertEqual(liens.WGET_SPIDER.rapports, (".log",))

    def test_apres_d_une_panne_reseau(self):
        ctx, _ = _contexte(liens.WGET_SPIDER, "package", self.dossier)
        self.ecrire(ctx.souche + ".log", "failed: Connection refused.\n")
        lignes = liens.WGET_SPIDER.apres(ctx, 4)
        self.assertIn("Aucun lien cassé trouvé.", lignes)
        self.assertTrue(any(ligne.startswith("Code 4") for ligne in lignes))


class TestScrapy(_Dossier):
    def test_l_araignee_generee_se_lit_et_cite_la_cible(self):
        cible = "https://exemple.test/a'b\"c"
        ctx, _ = _contexte(liens.SCRAPY, "venv", self.dossier, cible=cible)
        fichiers = liens.SCRAPY.fichiers(ctx)
        self.assertEqual(list(fichiers), ["araignee.py"])
        arbre = ast.parse(fichiers["araignee.py"])
        valeurs = {
            n.targets[0].id: ast.literal_eval(n.value)
            for n in arbre.body
            if isinstance(n, ast.Assign)
        }
        self.assertEqual(valeurs["CIBLE"], cible)
        classes = [n.name for n in arbre.body if isinstance(n, ast.ClassDef)]
        self.assertEqual(classes, ["AraigneeSite"])
        texte = fichiers["araignee.py"]
        for interdit in (
            "open(",
            "eval(",
            "exec(",
            "FormRequest",
            "subprocess",
        ):
            self.assertNotIn(interdit, texte)
        self.assertIn("allowed_domains", texte)
        self.assertIn('process_request="garder_hote"', texte)

    def test_arguments_en_local(self):
        ctx, _ = _contexte(liens.SCRAPY, "venv", self.dossier)
        args, env = liens.SCRAPY.arguments(ctx)
        self.assertEqual(env, {"PYTHONDONTWRITEBYTECODE": "1"})
        self.assertEqual(args[:2], ["runspider", ctx.fichier("araignee.py")])
        self.assertEqual(_valeur(args, "-a"), f"start_url={CIBLE}")
        self.assertEqual(_valeur(args, "-O"), ctx.souche + ".jsonl")
        reglages = dict(
            args[i + 1].split("=", 1) for i, a in enumerate(args) if a == "-s"
        )
        self.assertEqual(
            reglages,
            {
                "DEPTH_LIMIT": "3",
                "CLOSESPIDER_PAGECOUNT": "500",
                "CLOSESPIDER_TIMEOUT": "1800",
                "DOWNLOAD_DELAY": "1",
                "CONCURRENT_REQUESTS_PER_DOMAIN": "1",
                "AUTOTHROTTLE_ENABLED": "True",
                "ROBOTSTXT_OBEY": "True",
                "HTTPERROR_ALLOW_ALL": "True",
                "TELNETCONSOLE_ENABLED": "False",
                "REMOTE_CONTROL_ENABLED": "False",
                "LOG_LEVEL": "INFO",
            },
        )

    def test_plafonds_conteneur_et_scenario_de_l_operateur(self):
        scenario = os.path.join(self.dossier, "scenarios", "maison.py")
        ctx, montages = _contexte(
            liens.SCRAPY,
            "local-image",
            self.dossier,
            options={
                "profondeur": 99,
                "pages": 10**6,
                "attente": "1ms",
                "duree_max": "9h",
            },
            scenario=scenario,
        )
        args, _ = liens.SCRAPY.arguments(ctx)
        self.assertEqual(args[1], "/scenarios/maison.py")
        self.assertEqual(_valeur(args, "-O"), f"/reports/{NOM}.jsonl")
        self.assertIn("DEPTH_LIMIT=20", args)
        self.assertIn("CLOSESPIDER_PAGECOUNT=5000", args)
        self.assertIn("DOWNLOAD_DELAY=0.5", args)
        self.assertIn("CLOSESPIDER_TIMEOUT=14400", args)
        self.assertIn(
            (os.path.dirname(scenario), "/scenarios", True), montages
        )

    def test_resume_et_apres(self):
        lignes = [
            {"url": CIBLE, "status": 200, "referer": None},
            {
                "url": "https://exemple.test/absent",
                "status": 404,
                "referer": CIBLE,
            },
            {"url": "https://exemple.test/b", "status": 200},
            {"url": "https://exemple.test/c", "status": 503, "referer": None},
        ]
        texte = "\n".join(json.dumps(e) for e in lignes) + "\n{abîmé\n[1]\n"
        self.assertEqual(
            liens.scrapy_resume(texte),
            [
                "4 réponses : 200×2, 404×1, 503×1",
                f"404 https://exemple.test/absent ← {CIBLE}",
                "503 https://exemple.test/c",
            ],
        )
        self.assertEqual(liens.scrapy_resume(""), [])
        ctx, _ = _contexte(liens.SCRAPY, "venv", self.dossier)
        self.assertEqual(liens.SCRAPY.apres(ctx, 0), [])
        self.ecrire(ctx.souche + ".jsonl", texte)
        self.assertEqual(len(liens.SCRAPY.apres(ctx, 0)), 3)

    @unittest.skipUnless(
        shutil.which("scrapy")
        or os.path.isfile(
            os.path.join(et.chemin_prive("scrapy"), "venv", "bin", "scrapy")
        ),
        "Scrapy absent",
    )
    def test_l_araignee_se_charge_dans_scrapy(self):
        """L'interprète de Scrapy importe l'araignée générée et
        l'instancie : la classe se charge sur la version épinglée, et
        l'hôte autorisé se tire de start_url, port retiré. La règle de
        suivi garde l'hôte exact, port quelconque, et écarte un
        sous-domaine, que allowed_domains laisserait passer."""
        prive = os.path.join(
            et.chemin_prive("scrapy"), "venv", "bin", "scrapy"
        )
        scrapy = prive if os.path.isfile(prive) else shutil.which("scrapy")
        ctx, _ = _contexte(liens.SCRAPY, "venv", self.dossier)
        chemin = self.ecrire(
            os.path.join(self.dossier, "araignee.py"),
            liens.SCRAPY.fichiers(ctx)["araignee.py"],
        )
        code = (
            "import importlib.util,sys;"
            "s=importlib.util.spec_from_file_location('a',sys.argv[1]);"
            "m=importlib.util.module_from_spec(s);s.loader.exec_module(m);"
            "a=m.AraigneeSite(start_url='https://exemple.test:8443/x');"
            "print(a.allowed_domains[0], a.start_urls[0]);"
            "from scrapy import Request;"
            "f=a._rules[0].process_request;"
            "print(*[f(Request(u),None) is not None for u in sys.argv[2:]])"
        )
        python = os.path.join(os.path.dirname(scrapy), "python")
        if not os.path.isfile(python):
            self.skipTest("interprète de Scrapy introuvable")
        fini = subprocess.run(
            [
                python,
                "-I",
                "-c",
                code,
                chemin,
                "https://exemple.test/a",
                "http://EXEMPLE.test:8080/b",
                "https://sous.exemple.test/c",
                "https://exemple.test.example/d",
                "https://192.0.2.1/e",
            ],
            capture_output=True,
            text=True,
            cwd=self.dossier,
            timeout=60,
        )
        self.assertEqual(fini.returncode, 0, fini.stderr)
        self.assertEqual(
            fini.stdout.split(),
            [
                "exemple.test",
                "https://exemple.test:8443/x",
                "True",
                "True",
                "False",
                "False",
                "False",
            ],
        )


class TestHttrack(_Dossier):
    JOURNAL = (
        "HTTrack3.49-6 launched on Thu, 01 Jan 2026 00:00:00 at"
        " https://exemple.test/\n"
        "Information, Warnings and Errors reported for this mirror:\n"
        '00:00:01\tError: \t"Not Found" (404) at link exemple.test/absent'
        " (from exemple.test/)\n"
        "00:00:02\tWarning: \tMoved Permanently\n"
        "HTTrack Website Copier/3.49-6 mirror complete in 2 seconds : 9 links"
        " scanned, 6 files written (848 bytes overall)\n"
        "(1 errors, 1 warnings, 0 messages)\n"
    )

    def test_arguments_de_la_copie(self):
        ctx, _ = _contexte(liens.HTTRACK, "package", self.dossier)
        args, env = liens.HTTRACK.arguments(ctx)
        self.assertEqual(env, {})
        self.assertEqual(args[:3], [CIBLE, "-O", ctx.souche + ".httrack"])
        for attendu in (
            "-M200000000",
            "-r3",
            "-c2",
            "-%c2",
            "-A250000",
            "-E1800",
            "-s2",
            "-q",
        ):
            self.assertIn(attendu, args)
        self.assertNotIn("--spider", args)

    def test_test_des_liens_plafonds_et_conteneur(self):
        ctx, _ = _contexte(
            liens.HTTRACK,
            "local-image",
            self.dossier,
            options={
                "action": "links",
                "profondeur": 99,
                "connexions": 99,
                "par_seconde": 99,
                "debit_ko": 10**9,
                "taille_mo": 10**9,
                "duree_max": "48h",
            },
        )
        args, _ = liens.HTTRACK.arguments(ctx)
        self.assertEqual(args[2], f"/reports/{NOM}.httrack")
        self.assertIn("--spider", args)
        self.assertFalse(any(a.startswith("-M") for a in args))
        for attendu in ("-r10", "-c4", "-%c5", "-A2000000", "-E14400"):
            self.assertIn(attendu, args)

    def test_une_action_inconnue_reprend_la_copie(self):
        options = spec.plafonner(liens.HTTRACK, {"action": "--tout"})
        self.assertEqual(options["action"], "mirror")

    def test_resume_et_apres(self):
        self.assertEqual(
            liens.httrack_resume(self.JOURNAL),
            [
                "mirror complete in 2 seconds : 9 links scanned, 6 files"
                " written (848 bytes overall)",
                "1 erreurs",
                '"Not Found" (404) at link exemple.test/absent (from'
                " exemple.test/)",
            ],
        )
        self.assertEqual(liens.httrack_resume(None), [])
        ctx, _ = _contexte(liens.HTTRACK, "package", self.dossier)
        self.assertEqual(liens.HTTRACK.apres(ctx, 0), [])
        os.makedirs(ctx.souche + ".httrack")
        self.ecrire(
            os.path.join(ctx.souche + ".httrack", "hts-log.txt"), self.JOURNAL
        )
        lignes = liens.HTTRACK.apres(ctx, 0)
        self.assertEqual(lignes[-1], f"Dossier : {ctx.souche}.httrack")


class TestAnglais(_Dossier):
    """Les résumés suivent la langue du CLI."""

    langue = "en"

    def test_les_resumes_en_anglais(self):
        self.assertEqual(
            liens.linkchecker_resume([]), ["0 broken links, 0 warnings"]
        )
        ctx, _ = _contexte(liens.MUFFET, "binary", self.dossier)
        self.ecrire(ctx.souche + ".json", "[]")
        self.assertEqual(liens.MUFFET.apres(ctx, 0), ["No broken link found."])


if __name__ == "__main__":
    unittest.main()
