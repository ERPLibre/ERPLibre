#!/usr/bin/env python3
# © 2026 TechnoLibre (http://www.technolibre.ca)
# License AGPL-3.0 or later (http://www.gnu.org/licenses/agpl)
"""Les étiquettes de l'image ERPLibre sur Docker Hub, sans réseau.

Ce que ces tests gardent :

- TAG_RE reconnaît les noms que produit docker_build.sh et refuse les
  autres ;
- list_tags suit la pagination, mais jamais hors de hub.docker.com, et
  s'arrête à `limit` et à `max_pages` ;
- chaque panne réseau ou JSON illisible devient une DockerHubError, que
  list_tags_safe rend au lieu de lever ;
- l'image par défaut se lit dans le docker-compose.yml du checkout.

Toute requête passe par un `opener` factice ; urlopen est remplacé par une
fonction qui échoue, pour qu'un appel oublié ne sorte jamais sur le réseau.
"""

import io
import json
import socket
import tempfile
import unittest
import urllib.error
from pathlib import Path
from unittest import mock

from script.deploy_local import common, dockerhub

RACINE = Path(__file__).resolve().parents[1]


def item(name, updated=None, archs=("amd64",), size=100):
    return {
        "name": name,
        "last_updated": updated,
        "full_size": size,
        "digest": "sha256:" + "0" * 64,
        "images": [{"architecture": a, "digest": "x"} for a in archs],
    }


class FauxHub:
    """Rend les pages données, dans l'ordre, et garde les requêtes vues."""

    def __init__(self, pages):
        self.pages = list(pages)
        self.requests = []

    def __call__(self, request, timeout):
        self.requests.append((request, timeout))
        page = self.pages.pop(0)
        if isinstance(page, Exception):
            raise page
        if isinstance(page, bytes):
            return io.BytesIO(page)
        return io.BytesIO(json.dumps(page).encode("utf-8"))


class SansReseau(unittest.TestCase):
    def setUp(self):
        patcher = mock.patch(
            "urllib.request.urlopen",
            side_effect=AssertionError("réseau interdit dans les tests"),
        )
        patcher.start()
        self.addCleanup(patcher.stop)


class TestTagRe(unittest.TestCase):
    def test_matches(self):
        cases = {
            "1.8.0": ("1.8.0", None, None, None, None),
            "1.8.0_odoo_18.0_abc1234": (
                "1.8.0",
                None,
                "18.0",
                "abc1234",
                None,
            ),
            "1.8.0_ALPHA_odoo_18.0_abc1234": (
                "1.8.0",
                "ALPHA",
                "18.0",
                "abc1234",
                None,
            ),
            "1.8.0_odoo_18.0_abc1234-arm64": (
                "1.8.0",
                None,
                "18.0",
                "abc1234",
                "arm64",
            ),
        }
        for name, groups in cases.items():
            parsed = dockerhub.Tag(name).parsed()
            self.assertEqual(
                tuple(
                    parsed[k]
                    for k in ("erplibre", "channel", "odoo", "commit", "arch")
                ),
                groups,
                name,
            )

    def test_refused(self):
        for name in ("latest", "1.8", "v1.8.0", "1.8.0_odoo_18", "1.8.0 x"):
            self.assertIsNone(dockerhub.Tag(name).parsed(), name)


class TestArch(unittest.TestCase):
    def test_arch_ok(self):
        tag = dockerhub.Tag("1.8.0", architectures=["amd64", "arm64"])
        self.assertTrue(tag.arch_ok("arm64"))
        self.assertFalse(tag.arch_ok("ppc64le"))
        self.assertIsNone(tag.arch_ok(None))
        self.assertIsNone(dockerhub.Tag("1.8.0").arch_ok("amd64"))
        suffixed = dockerhub.Tag(
            "1.8.0_odoo_18.0_abc1234-arm64", architectures=["amd64"]
        )
        self.assertTrue(suffixed.arch_ok("arm64"))
        self.assertFalse(suffixed.arch_ok("amd64"))


class TestListTags(SansReseau):
    def test_pagination_sort_and_request(self):
        hub = FauxHub(
            [
                {
                    "results": [
                        item("1.7.0", "2026-01-01T00:00:00Z"),
                        item("latest", None),
                    ],
                    "next": dockerhub.HUB_PREFIX + "v2/page2",
                },
                {
                    "results": [
                        item(
                            "1.8.0",
                            "2026-03-01T00:00:00.123Z",
                            archs=("amd64", "unknown", "arm64", "amd64"),
                        )
                    ],
                    "next": None,
                },
            ]
        )
        tags = dockerhub.list_tags(opener=hub, timeout=3)
        self.assertEqual([t.name for t in tags], ["1.8.0", "1.7.0", "latest"])
        self.assertEqual(tags[0].architectures, ["amd64", "arm64"])
        self.assertEqual(tags[0].size, 100)
        request, timeout = hub.requests[0]
        self.assertEqual(timeout, 3)
        self.assertEqual(
            request.get_header("User-agent"), dockerhub.USER_AGENT
        )
        self.assertTrue(
            request.full_url.startswith(
                "https://hub.docker.com/v2/repositories/"
                + common.HUB_REPO
                + "/tags?"
            )
        )
        self.assertIn("ordering=last_updated", request.full_url)
        self.assertIn("page_size=100", request.full_url)
        self.assertEqual(
            hub.requests[1][0].full_url, dockerhub.HUB_PREFIX + "v2/page2"
        )
        json.dumps([t.to_dict() for t in tags])

    def test_foreign_next_not_followed(self):
        hub = FauxHub(
            [
                {
                    "results": [item("1.8.0")],
                    "next": "https://ailleurs.example.test/v2/page2",
                }
            ]
        )
        self.assertEqual(len(dockerhub.list_tags(opener=hub)), 1)
        self.assertEqual(len(hub.requests), 1)

    def test_limit_and_max_pages(self):
        page = {
            "results": [item("1.%d.0" % i) for i in range(3)],
            "next": dockerhub.HUB_PREFIX + "suite",
        }
        hub = FauxHub([page] * 10)
        self.assertEqual(len(dockerhub.list_tags(opener=hub, limit=4)), 4)
        self.assertEqual(len(hub.requests), 2)
        hub = FauxHub([page] * 10)
        self.assertEqual(
            len(dockerhub.list_tags(opener=hub, max_pages=3, limit=100)), 9
        )
        self.assertEqual(len(hub.requests), 3)

    def test_errors(self):
        errors = [
            urllib.error.URLError("nom introuvable"),
            urllib.error.HTTPError("u", 503, "indisponible", {}, None),
            socket.timeout("timeout"),
            ConnectionResetError("coupé"),
            b"<html>pas du json</html>",
            b"\xff\xfe",
            [1, 2],
        ]
        for error in errors:
            with self.assertRaises(dockerhub.DockerHubError) as ctx:
                dockerhub.list_tags(opener=FauxHub([error]))
            self.assertEqual(
                ctx.exception.key, "Docker Hub unreachable: {reason}"
            )

    def test_safe(self):
        tags, err = dockerhub.list_tags_safe(
            opener=FauxHub([urllib.error.URLError("hors ligne")])
        )
        self.assertEqual(tags, [])
        self.assertIsInstance(err, dockerhub.DockerHubError)
        tags, err = dockerhub.list_tags_safe(
            opener=FauxHub([{"results": [item("1.8.0")]}])
        )
        self.assertEqual([t.name for t in tags], ["1.8.0"])
        self.assertIsNone(err)

    def test_invalid_repo(self):
        for repo in ("", "erplibre", "a/b/c", "A/b", "a/b?x=1"):
            with self.assertRaises(common.ValidationError):
                dockerhub.list_tags(repo=repo, opener=FauxHub([]))


class TestFilterTags(unittest.TestCase):
    def test_filter(self):
        tags = [
            dockerhub.Tag("1.8.0", architectures=["amd64"]),
            dockerhub.Tag("1.8.0_odoo_18.0_abc1234", architectures=["arm64"]),
            dockerhub.Tag("1.8.0_odoo_16.0_abc1234"),
            dockerhub.Tag("latest"),
        ]
        result = dockerhub.filter_tags(tags, odoo_version="18.0", arch="amd64")
        self.assertEqual(
            [(t.name, ok) for t, ok in result],
            [("1.8.0", True), ("1.8.0_odoo_18.0_abc1234", False)],
        )
        result = dockerhub.filter_tags(
            tags, odoo_version="16", erplibre_only=False
        )
        self.assertEqual(
            [t.name for t, _ in result],
            ["1.8.0", "1.8.0_odoo_16.0_abc1234", "latest"],
        )
        self.assertEqual(len(dockerhub.filter_tags(tags)), 3)


class TestImageNames(unittest.TestCase):
    def test_image_ref(self):
        self.assertEqual(
            dockerhub.image_ref("1.8.0"),
            common.DEFAULT_IMAGE_REPO + ":1.8.0",
        )
        self.assertEqual(dockerhub.image_ref("t", repo="a/b"), "a/b:t")
        for bad in ("", "-x", ".x", "a b", "a:b", "x" * 129):
            with self.assertRaises(common.ValidationError):
                dockerhub.image_ref(bad)

    def test_split_image(self):
        cases = {
            "docker.io/technolibre/erplibre:1.8.0": (
                "technolibre/erplibre",
                "1.8.0",
            ),
            "technolibre/erplibre": ("technolibre/erplibre", None),
            "registry.example.test:5000/a/b:t": (
                "registry.example.test:5000/a/b",
                "t",
            ),
            "registry.example.test:5000/a/b": (
                "registry.example.test:5000/a/b",
                None,
            ),
            "a/b@sha256:" + "f" * 64: ("a/b", None),
        }
        for image, expected in cases.items():
            self.assertEqual(dockerhub.split_image(image), expected, image)

    def test_local_build_ref(self):
        ref = dockerhub.local_build_ref("1.8.0", "18.0", "abc1234")
        self.assertEqual(ref, "technolibre/erplibre:1.8.0_odoo_18.0_abc1234")
        self.assertIsNotNone(
            dockerhub.Tag(dockerhub.split_image(ref)[1]).parsed()
        )
        for args in (
            ("1.8", "18.0", "abc1234"),
            ("1.8.0", "18", "abc1234"),
            ("1.8.0", "18.0", "ABC1234"),
            ("1.8.0", "18.0", "abc"),
        ):
            with self.assertRaises(common.ValidationError):
                dockerhub.local_build_ref(*args)


class TestDefaultImage(unittest.TestCase):
    def write(self, text):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        if text is not None:
            Path(tmp.name, "docker-compose.yml").write_text(
                text, encoding="utf-8"
            )
        return tmp.name

    def test_checkout(self):
        image = dockerhub.default_image(str(RACINE))
        self.assertTrue(
            image.startswith(common.DEFAULT_IMAGE_REPO + ":"), image
        )

    def test_cases(self):
        svc = "services:\n  ERPLibre:\n    image: %s\n"
        self.assertIsNone(dockerhub.default_image(self.write(None)))
        self.assertEqual(
            dockerhub.default_image(self.write(svc % "a/b:1")),
            "docker.io/a/b:1",
        )
        self.assertEqual(
            dockerhub.default_image(
                self.write(svc % "registry.example.test:5000/a/b:1")
            ),
            "registry.example.test:5000/a/b:1",
        )
        self.assertIsNone(
            dockerhub.default_image(self.write(svc % "${ERPLIBRE_IMAGE}"))
        )
        self.assertIsNone(dockerhub.default_image(self.write("- liste\n")))
        self.assertIsNone(
            dockerhub.default_image(
                self.write("services:\n  web:\n    image: nginx\n")
            )
        )


class TestImageOdooVersion(unittest.TestCase):
    def test_version_of_the_tag(self):
        image = "docker.io/technolibre/erplibre:1.8.0_odoo_18.0_abc1234"
        self.assertEqual(dockerhub.image_odoo_version(image), "18.0")
        self.assertTrue(dockerhub.image_matches(image, "18.0"))
        self.assertTrue(dockerhub.image_matches(image, "18"))
        self.assertFalse(dockerhub.image_matches(image, "16.0"))
        # Une étiquette muette sur la version ne se juge pas.
        self.assertIsNone(
            dockerhub.image_odoo_version("technolibre/erplibre:1.8.0")
        )
        self.assertTrue(dockerhub.image_matches("maison/odoo:latest", "16.0"))

    def test_default_image_for_filters_by_version(self):
        image = "docker.io/technolibre/erplibre:1.8.0_odoo_18.0_abc1234"
        with mock.patch.object(dockerhub, "default_image", return_value=image):
            self.assertEqual(dockerhub.default_image_for("/x", "18.0"), image)
            self.assertIsNone(dockerhub.default_image_for("/x", "17.0"))


if __name__ == "__main__":
    unittest.main()
