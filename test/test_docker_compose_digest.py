#!/usr/bin/env python3
# © 2026 TechnoLibre (http://www.technolibre.ca)
# License AGPL-3.0 or later (http://www.gnu.org/licenses/agpl)
"""Relever les empreintes des images épinglées d'un compose.

Le Hub est simulé par une table écrite à la main. Ce qui se garde :
- seules les lignes « image: …@sha256:… » changent, le reste du fichier
  octet pour octet, une image sans empreinte comprise ;
- une image reconstruite sous la même étiquette déplace l'empreinte ;
- --tag change l'étiquette d'un dépôt, et une étiquette que le Hub ne
  connaît pas garde l'image entière, en le disant ;
- sans --apply, rien n'est écrit et le code de sortie le dit ;
- une image officielle se lit au Hub sous « library/ ».
"""

import contextlib
import io
import sys
import tempfile
import unittest
from pathlib import Path

RACINE = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(RACINE))

from script.docker import compose_digest  # noqa: E402

# Empreintes inventées.
D_APP = "sha256:" + "1" * 64
D_APP_REFAIT = "sha256:" + "2" * 64
D_APP_NEUVE = "sha256:" + "3" * 64
D_BASE = "sha256:" + "4" * 64
D_BASE_REFAIT = "sha256:" + "5" * 64

COMPOSE = f"""# commentaire à garder
x-app: &app
  image: docker.io/exemple/app:1.0@{D_APP}

services:
  app:
    <<: *app
  worker:
    image: "docker.io/exemple/app:1.0@{D_APP}"
  base:
    image: docker.io/library/base:7@{D_BASE}<ESPACES>
  libre:
    image: exemple/sans-empreinte:latest
""".replace("<ESPACES>", "  ")


class FauxHub:
    def __init__(self, table):
        self.table = table
        self.calls = []

    def hub_digest(self, repo, tag):
        self.calls.append((repo, tag))
        return self.table.get((repo, tag))


def lancer(argv, hub):
    out = io.StringIO()
    with contextlib.redirect_stdout(out):
        code = compose_digest.main(argv, net=hub)
    return code, out.getvalue()


class TestRewrite(unittest.TestCase):
    def test_refs_epinglees_seulement(self):
        self.assertEqual(
            compose_digest.pinned_refs(COMPOSE),
            [
                f"docker.io/exemple/app:1.0@{D_APP}",
                f"docker.io/library/base:7@{D_BASE}",
            ],
        )

    def test_reste_du_fichier_intact(self):
        old = f"docker.io/exemple/app:1.0@{D_APP}"
        new = f"docker.io/exemple/app:1.0@{D_APP_REFAIT}"
        text = compose_digest.rewrite(COMPOSE, {old: new})
        self.assertEqual(text, COMPOSE.replace(old, new))
        self.assertIn('"docker.io/exemple/app:1.0@' + D_APP_REFAIT + '"', text)
        self.assertIn("exemple/sans-empreinte:latest\n", text)
        self.assertIn(f"base:7@{D_BASE}  \n", text)

    def test_hub_repo(self):
        self.assertEqual(
            compose_digest.hub_repo("postgres"), "library/postgres"
        )
        self.assertEqual(
            compose_digest.hub_repo("docker.io/library/redis"), "library/redis"
        )
        self.assertEqual(
            compose_digest.hub_repo("docker.io/tryton/tryton"), "tryton/tryton"
        )

    def test_parse_tags(self):
        self.assertEqual(
            compose_digest.parse_tags(["exemple/app=2.0"]),
            {"exemple/app": "2.0"},
        )
        for faux in (
            "exemple/app",
            "=2.0",
            "exemple/app=",
            "a=b@sha256:1",
            "a=2.0/../../autre",
            "a=2.0?page=1",
            "a=.2.0",
            "a=" + "x" * 129,
        ):
            with self.subTest(valeur=faux):
                with self.assertRaises(ValueError):
                    compose_digest.parse_tags([faux])


class TestMain(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.path = Path(self.tmp.name) / "docker-compose_exemple.yml"
        self.path.write_text(COMPOSE, encoding="utf-8")

    def test_a_jour(self):
        hub = FauxHub(
            {("exemple/app", "1.0"): D_APP, ("library/base", "7"): D_BASE}
        )
        code, _out = lancer([str(self.path)], hub)
        self.assertEqual(code, 0)
        self.assertEqual(self.path.read_text(encoding="utf-8"), COMPOSE)

    def test_reconstruite_sans_apply(self):
        hub = FauxHub(
            {
                ("exemple/app", "1.0"): D_APP_REFAIT,
                ("library/base", "7"): D_BASE_REFAIT,
            }
        )
        code, _out = lancer([str(self.path)], hub)
        self.assertEqual(code, compose_digest.PENDING)
        self.assertEqual(self.path.read_text(encoding="utf-8"), COMPOSE)
        # Une référence lue une fois, même présente deux fois.
        self.assertEqual(hub.calls.count(("exemple/app", "1.0")), 1)

    def test_reconstruite_avec_apply(self):
        hub = FauxHub(
            {
                ("exemple/app", "1.0"): D_APP_REFAIT,
                ("library/base", "7"): D_BASE_REFAIT,
            }
        )
        code, _out = lancer([str(self.path), "--apply"], hub)
        self.assertEqual(code, 0)
        attendu = COMPOSE.replace(D_APP, D_APP_REFAIT).replace(
            D_BASE, D_BASE_REFAIT
        )
        self.assertEqual(self.path.read_text(encoding="utf-8"), attendu)

    def test_tag(self):
        hub = FauxHub(
            {
                ("exemple/app", "2.0"): D_APP_NEUVE,
                ("library/base", "7"): D_BASE,
            }
        )
        code, _out = lancer(
            [str(self.path), "--tag", "exemple/app=2.0", "--apply"], hub
        )
        self.assertEqual(code, 0)
        text = self.path.read_text(encoding="utf-8")
        self.assertEqual(text.count(f"exemple/app:2.0@{D_APP_NEUVE}"), 2)
        self.assertNotIn("exemple/app:1.0", text)

    def test_tag_absent_du_hub_garde_l_image(self):
        hub = FauxHub({("library/base", "7"): D_BASE})
        code, out = lancer(
            [str(self.path), "--tag", "exemple/app=9.9", "--apply"], hub
        )
        self.assertEqual(code, 0)
        self.assertIn("exemple/app:9.9", out)
        self.assertEqual(self.path.read_text(encoding="utf-8"), COMPOSE)

    def test_hub_illisible_n_est_pas_a_jour(self):
        # L'étiquette propre de l'image sans empreinte : le Hub n'a pas
        # répondu, même avec une autre image rafraîchie.
        hub = FauxHub({("library/base", "7"): D_BASE_REFAIT})
        code, out = lancer([str(self.path), "--apply"], hub)
        self.assertEqual(code, 2)
        self.assertIn("exemple/app:1.0", out)
        for faux in (
            "Digests up to date",
            "Empreintes à jour",
            "yet",
            "encore",
        ):
            self.assertNotIn(faux, out)
        self.assertEqual(self.path.read_text(encoding="utf-8"), COMPOSE)

    def test_hub_injoignable(self):
        code, out = lancer([str(self.path)], FauxHub({}))
        self.assertEqual(code, 2)
        for faux in ("Digests up to date", "Empreintes à jour"):
            self.assertNotIn(faux, out)
        self.assertEqual(self.path.read_text(encoding="utf-8"), COMPOSE)

    def test_tag_d_un_depot_absent(self):
        code, _out = lancer(
            [str(self.path), "--tag", "autre/x=1"], FauxHub({})
        )
        self.assertEqual(code, 1)

    def test_fichier_illisible(self):
        code, _out = lancer([str(self.path) + ".absent"], FauxHub({}))
        self.assertEqual(code, 2)

    def test_fichier_sans_empreinte(self):
        self.path.write_text(
            "services:\n  a:\n    image: exemple/x:1\n", encoding="utf-8"
        )
        hub = FauxHub({})
        code, _out = lancer([str(self.path), "--apply"], hub)
        self.assertEqual(code, 0)
        self.assertEqual(hub.calls, [])


class TestDepot(unittest.TestCase):
    """Les compose du dépôt : les seules images épinglées sont celles des
    compose ERP, les compose d'Odoo n'en ont aucune et ne bougent pas."""

    def test_odoo_hors_champ(self):
        for path in sorted((RACINE / "docker").glob("docker-compose_odoo_*")):
            with self.subTest(fichier=path.name):
                text = path.read_text(encoding="utf-8")
                self.assertEqual(compose_digest.pinned_refs(text), [])

    def test_erp_epingles(self):
        for name in (
            "docker-compose_tryton_8.0.yml",
            "docker-compose_erpnext_16.yml",
        ):
            with self.subTest(fichier=name):
                text = (RACINE / "docker" / name).read_text(encoding="utf-8")
                self.assertTrue(compose_digest.pinned_refs(text))


if __name__ == "__main__":
    unittest.main()
