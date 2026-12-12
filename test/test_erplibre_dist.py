#!/usr/bin/env python3
# © 2026 TechnoLibre (http://www.technolibre.ca)
# License AGPL-3.0 or later (http://www.gnu.org/licenses/agpl)
"""erplibre-dist : un ERPLibre installé devient un dépôt livrable, figé, sans
module propriétaire, installable hors ligne."""

import hashlib
import io
import json
import os
import shutil
import subprocess
import sys
import tarfile
import tempfile
import unittest
import zipfile
from pathlib import Path
from unittest import mock

from script import lib_processus
from script.deployment import erplibre_dist as X
from script.deployment import erplibre_serve as S

GIT = [
    "git",
    "-c",
    "user.name=essai",
    "-c",
    "user.email=essai@invente.test",
    "-c",
    "commit.gpgsign=false",
    "-c",
    "core.hooksPath=/dev/null",
    "-c",
    "init.defaultBranch=principale",
]


VERSION_PY = "3.12.16"
# Une publication inventée : la forme est celle de python-build-standalone.
PUB = "20991231"
URL_PY = (
    "https://github.com/astral-sh/python-build-standalone/releases/download/"
    f"{PUB}/cpython-{VERSION_PY}%2B{PUB}"
    "-x86_64-unknown-linux-gnu-install_only_stripped.tar.gz"
)


def archive_python(chemin: Path) -> str:
    """Une archive à la forme de python-build-standalone, réduite à son
    `python/bin/python3` ; rend sa somme."""
    with tarfile.open(chemin, "w:gz") as tar:
        donnees = b"#!/bin/false\n"
        info = tarfile.TarInfo("python/bin/python3")
        info.size, info.mode = len(donnees), 0o755
        tar.addfile(info, io.BytesIO(donnees))
    return hashlib.sha256(chemin.read_bytes()).hexdigest()


def verrou_mise(somme: str, version=VERSION_PY, url=URL_PY) -> str:
    """Un `mise.lock` tel que `mise lock --platform linux-x64` l'écrit."""
    return (
        f'[[tools.python]]\nversion = "{version}"\nbackend = "core:python"\n\n'
        '[tools.python."platforms.linux-x64"]\n'
        f'checksum = "sha256:{somme}"\nurl = "{url}"\n'
        'provenance = "github-attestations"\n'
    )


LDD = (
    "\tlinux-vdso.so.1 (0x00007ffd00000000)\n"
    "\tlibpq.so.5 => /usr/lib/x86_64-linux-gnu/libpq.so.5 (0x1)\n"
    "\tlibssl.so.3 => /usr/lib/x86_64-linux-gnu/libssl.so.3 (0x3)\n"
    "\tlibc.so.6 => /usr/lib/x86_64-linux-gnu/libc.so.6 (0x2)\n"
)
# libssl n'est que transitive : libpq la tire, la roue ne la lie pas.
READELF = (
    " 0x0000000000000001 (NEEDED)             Shared library: [libpq.so.5]\n"
    " 0x0000000000000001 (NEEDED)             Shared library: [libc.so.6]\n"
    " 0x000000000000000e (SONAME)             Library soname: [_c.so]\n"
)


def depot(chemin: Path, fichiers: dict) -> str:
    """Un vrai dépôt git d'un seul commit portant `fichiers` ; rend son SHA.
    Une valeur `("lien", cible)` pose un lien symbolique."""
    for rel, contenu in fichiers.items():
        f = chemin / rel
        f.parent.mkdir(parents=True, exist_ok=True)
        if isinstance(contenu, tuple):
            f.symlink_to(contenu[1])
        else:
            f.write_text(contenu)
    for argv in (["init", "-q"], ["add", "-A"], ["commit", "-q", "-m", "x"]):
        subprocess.run([*GIT, "-C", str(chemin), *argv], check=True)
    return subprocess.run(
        ["git", "-C", str(chemin), "rev-parse", "HEAD"],
        capture_output=True,
        text=True,
        check=True,
    ).stdout.strip()


SHA_CŒUR = "a" * 40
SHA_ADDONS = "b" * 40
MANIFESTE = f"""<?xml version="1.0" encoding="UTF-8"?>
<manifest>
  <remote name="Org" fetch="https://forge.invente.test/Org/" />
  <project name="odoo.git" path="odoo18.0/odoo" remote="Org"
           freeze-revision="{SHA_CŒUR}" groups="odoo,odoo18.0" />
  <project name="outils.git" path="odoo18.0/addons/Org_outils" remote="Org"
           freeze-revision="{SHA_ADDONS}" groups="addons,odoo18.0" />
  <project name="dev.git" path="odoo18.0/addons/Org_dev" remote="Org"
           freeze-revision="{"c" * 40}" groups="migration" />
  <project name="outil.git" path="script/Org_outil" remote="Org"
           revision="main" groups="odoo,code_generator" />
  <project name="fige.git" path="odoo18.0/addons/Org_fige" remote="Org"
           revision="{"e" * 40}" upstream="18.0" groups="addons,odoo18.0" />
  <!-- <project name="eteint.git" path="x" remote="Org" groups="addons" /> -->
</manifest>
"""


class LesProjets(unittest.TestCase):
    def test_groups_and_tree_filter_and_url(self):
        liste = X.projets([MANIFESTE], prefixe="odoo18.0/")
        self.assertEqual(
            [
                "odoo18.0/addons/Org_fige",
                "odoo18.0/addons/Org_outils",
                "odoo18.0/odoo",
            ],
            [p.chemin for p in liste],
        )
        self.assertEqual(
            "https://forge.invente.test/Org/odoo.git",
            [p for p in liste if p.nom == "odoo.git"][0].url,
        )

    def test_a_sha_revision_is_the_frozen_commit_a_branch_is_not(self):
        par_chemin = {p.chemin: p.freeze for p in X.projets([MANIFESTE])}
        self.assertEqual("e" * 40, par_chemin["odoo18.0/addons/Org_fige"])
        self.assertEqual("", par_chemin["script/Org_outil"])

    def test_freeze_mismatch_or_absence_is_an_ecart(self):
        liste = X.projets([MANIFESTE], prefixe="odoo18.0/odoo")
        liste += X.projets([MANIFESTE], prefixe="odoo18.0/addons/Org_outils")
        tetes = {
            "odoo18.0/odoo": SHA_CŒUR,
            "odoo18.0/addons/Org_outils": "d" * 40,
        }
        ecarts = X.ecarts_de_freeze(liste, tetes)
        self.assertEqual(1, len(ecarts))
        self.assertIn("Org_outils", ecarts[0])
        sans = liste[0]._replace(freeze="")
        self.assertIn(
            "suit sa branche",
            X.ecarts_de_freeze([sans], {sans.chemin: "x"})[0],
        )
        self.assertEqual(
            [],
            X.ecarts_de_freeze(
                liste,
                {
                    "odoo18.0/odoo": SHA_CŒUR,
                    "odoo18.0/addons/Org_outils": SHA_ADDONS,
                },
            ),
        )


class LesLicences(unittest.TestCase):
    def test_declared_default_and_unreadable(self):
        self.assertEqual("OPL-1", X.licence_de("{'license': 'OPL-1'}"))
        self.assertEqual("LGPL-3", X.licence_de("{'name': 'x'}"))
        self.assertEqual("", X.licence_de("pas un dict ("))

    def test_proprietary_modules_are_removed_from_what_is_shipped(self):
        d = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, d, True)
        for module, licence in (
            ("libre", "AGPL-3"),
            ("prive", "OPL-1"),
            ("ferme", "Other proprietary"),
            ("sans", None),
        ):
            texte = {"name": module}
            if licence:
                texte["license"] = licence
            (d / module).mkdir()
            (d / module / "__manifest__.py").write_text(repr(texte))
        self.assertEqual(
            [("ferme", "Other proprietary"), ("prive", "OPL-1")],
            X.retirer_proprietaires(d),
        )
        self.assertEqual(
            ["libre", "sans"], sorted(p.name for p in d.iterdir())
        )


class LaCopie(unittest.TestCase):
    """L'arbre du commit, extrait par git archive, avec un vrai dépôt."""

    def setUp(self):
        self.d = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.d, True)

    def test_the_commit_is_copied_not_the_working_tree(self):
        source = self.d / "projet"
        sha = depot(source, {"a.txt": "v1", ".gitignore": ".env\n"})
        (source / "a.txt").write_text("CORRECTIF LOCAL")
        (source / ".env").write_text("SECRET=1")
        (source / "non_suivi.txt").write_text("x")
        X.extraire_commit(source, sha, self.d / "copie")
        c = self.d / "copie"
        self.assertEqual("v1", (c / "a.txt").read_text())
        self.assertEqual(
            [".gitignore", "a.txt"], sorted(p.name for p in c.iterdir())
        )

    def test_an_unknown_commit_raises(self):
        source = self.d / "projet"
        depot(source, {"a.txt": "v1"})
        with self.assertRaises(RuntimeError):
            X.extraire_commit(source, "0" * 40, self.d / "copie")

    def test_a_link_leaving_the_tree_is_refused(self):
        source = self.d / "projet"
        sha = depot(source, {"sortie": ("lien", "../../../etc")})
        with self.assertRaises(RuntimeError):
            X.extraire_commit(source, sha, self.d / "copie")


class LesPieces(unittest.TestCase):
    def test_lock_line_from_a_wheel_name(self):
        self.assertEqual(
            "psycopg2==2.9.10 --hash=sha256:ab",
            X.ligne_lock("psycopg2-2.9.10-cp312-cp312-linux_x86_64.whl", "ab"),
        )
        self.assertEqual(
            "zope.event==5.0 --hash=sha256:cd",
            X.ligne_lock("zope.event-5.0-1-py3-none-any.whl", "cd"),
        )
        with self.assertRaises(ValueError):
            X.ligne_lock("pas-une-roue.tar.gz", "x")

    def test_addons_path_keeps_only_copied_projects_relative(self):
        self.assertEqual(
            "odoo18.0/odoo/addons,odoo18.0/addons/Org_outils",
            X.addons_path_relatif(
                "/r/odoo18.0/odoo/addons, /r/odoo18.0/addons/Org_outils/,"
                "/r/odoo18.0/addons/addons,/r/odoo18.0/addons/Org_outils2,"
                "/ailleurs/addons",
                "/r",
                ["odoo18.0/odoo", "odoo18.0/addons/Org_outils"],
            ),
        )

    def test_addons_path_through_a_symlinked_checkout(self):
        d = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, d, True)
        (d / "phys" / "odoo18.0" / "odoo" / "addons").mkdir(parents=True)
        (d / "lien").symlink_to(d / "phys")
        self.assertEqual(
            "odoo18.0/odoo/addons",
            X.addons_path_relatif(
                f"{d}/lien/odoo18.0/odoo/addons",
                str(d / "phys"),
                ["odoo18.0/odoo"],
            ),
        )

    def test_freeze_lines_kept_git_ones_included_odd_ones_refused(self):
        gardees, refusees = X.lignes_du_gel(
            "# en-tête\naaa==1.0\n"
            "ccc @ git+https://forge.invente.test/ccc.git@" + "1" * 40 + "\n"
            "pkg_resources==0.0.0\npkg-resources==0.0.0\n\nbizarre\n"
        )
        self.assertEqual(
            [
                "aaa==1.0",
                "ccc @ git+https://forge.invente.test/ccc.git@" + "1" * 40,
            ],
            gardees,
        )
        self.assertEqual(["bizarre"], refusees)

    def test_the_launcher_resolves_relative_entries(self):
        self.assertEqual(
            "/srv/l/odoo18.0/odoo/addons,/abs",
            S.resoudre_addons_path(
                "odoo18.0/odoo/addons,/abs", Path("/srv/l")
            ),
        )

    def test_provenance_first_line_follows_the_frozen_code(self):
        liste = X.projets([MANIFESTE])
        a = X.texte_provenance(liste, [], "odoo18.0_python3.12.16")
        b = X.texte_provenance(
            [liste[0]._replace(freeze="f" * 40)] + liste[1:],
            [],
            "odoo18.0_python3.12.16",
        )
        self.assertTrue(a.startswith("odoo18.0_python3.12.16-"))
        self.assertNotEqual(a.splitlines()[0], b.splitlines()[0])


class LeVerrouDeMise(unittest.TestCase):
    """`mise.lock` lu sans mise : la seule entrée admise est l'archive
    python-build-standalone de la version, pour x86_64 glibc."""

    SOMME = "0" * 64

    def test_the_written_format_reads(self):
        i = X.lire_verrou_mise(verrou_mise(self.SOMME), VERSION_PY)
        self.assertEqual((VERSION_PY, URL_PY, self.SOMME), i[:3])
        self.assertEqual("github-attestations", i.provenance)
        self.assertEqual(
            f"cpython-{VERSION_PY}+{PUB}-x86_64-unknown-linux-gnu"
            "-install_only_stripped.tar.gz",
            i.nom,
        )

    def test_a_nested_platform_table_reads_too(self):
        texte = (
            f'[[tools.python]]\nversion = "{VERSION_PY}"\n'
            "[tools.python.platforms.linux-x64]\n"
            f'checksum = "sha256:{self.SOMME}"\nurl = "{URL_PY}"\n'
        )
        self.assertEqual(URL_PY, X.lire_verrou_mise(texte, VERSION_PY).url)

    def test_every_other_entry_refuses(self):
        autre_pub = URL_PY.replace(f"download/{PUB}", "download/20990101")
        cas = {
            "version absente": verrou_mise(self.SOMME, version="3.12.15"),
            "somme hors sha256": verrou_mise("md5:" + "0" * 32),
            "saveur complète": verrou_mise(
                self.SOMME, url=URL_PY.replace("_stripped", "")
            ),
            "autre architecture": verrou_mise(
                self.SOMME, url=URL_PY.replace("x86_64-unknown", "aarch64-unknown")
            ),
            "autre hôte": verrou_mise(
                self.SOMME, url=URL_PY.replace("github.com", "github.invente.test")
            ),
            "publication incohérente": verrou_mise(self.SOMME, url=autre_pub),
            "url d'une autre version": verrou_mise(
                self.SOMME, url=URL_PY.replace("3.12.16", "3.12.15")
            ),
            "plateforme absente": verrou_mise(self.SOMME).replace(
                "linux-x64", "macos-arm64"
            ),
            "toml cassé": "[[tools.python",
        }
        for nom, texte in cas.items():
            with self.subTest(nom):
                with self.assertRaises(ValueError):
                    X.lire_verrou_mise(texte, VERSION_PY)


class LaConstruction(unittest.TestCase):
    """De bout en bout sur un faux ERPLibre aux VRAIS dépôts git, un faux
    exécuteur à la place de pip et d'Odoo."""

    def setUp(self):
        self.d = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.d, True)
        r = self.racine = self.d / "erplibre"
        sha_coeur = depot(
            r / "odoo18.0" / "odoo",
            {"odoo-bin": "", "odoo/addons/base/__manifest__.py": "{}"},
        )
        sha_outils = depot(
            r / "odoo18.0" / "addons" / "Org_outils",
            {
                "libre/__manifest__.py": repr({"license": "AGPL-3"}),
                "prive/__manifest__.py": repr({"license": "OPL-1"}),
                ".gitignore": ".env\n",
            },
        )
        sha_fige = depot(r / "odoo18.0" / "addons" / "Org_fige", {"L": "x"})
        (r / "odoo18.0" / "odoo" / "odoo-bin").write_text("CORRECTIF LOCAL")
        outils = r / "odoo18.0" / "addons" / "Org_outils"
        (outils / ".env").write_text("SECRET=1")
        (outils / "non_suivi.txt").write_text("x")
        (r / ".repo" / "local_manifests").mkdir(parents=True)
        (r / X.MANIFESTE_FUSIONNE).write_text(
            MANIFESTE.replace(SHA_CŒUR, sha_coeur)
            .replace(SHA_ADDONS, sha_outils)
            .replace("e" * 40, sha_fige)
        )
        (r / ".erplibre-version").write_text("odoo18.0_python3.12.16")
        (r / ".odoo-version").write_text("18.0")
        (r / "conf").mkdir()
        (r / "conf" / "supported_version_erplibre.json").write_text(
            json.dumps({"odoo18.0_python3.12.16": {"odoo_version": "18.0"}})
        )
        self.images(["libre"])
        (r / "script" / "deployment").mkdir(parents=True)
        (r / "script" / "deployment" / "erplibre_serve.py").write_text("# x")
        (r / "config.conf").write_text(
            f"[options]\naddons_path = {r}/odoo18.0/odoo/addons,"
            f"{r}/odoo18.0/addons/Org_outils\n"
        )
        self.sortie = self.d / "dist"
        self.joues = []
        self.gel = (
            "aaa==1.0\nccc @ git+https://forge.invente.test/ccc.git@"
            + "1" * 40
            + "\nbbb==2.0\npkg_resources==0.0.0\n"
        )
        self.roues = [
            "aaa-1.0-py3-none-any.whl",
            "bbb-2.0-cp312-cp312-linux_x86_64.whl",
            "ccc-3.0-py3-none-any.whl",
            "ddd-4.0-cp312-cp312-manylinux_2_17_x86_64.whl",
        ]
        self.gel += "ddd==4.0\n"
        self.archive = self.d / "pbs.tar.gz"
        self.somme = archive_python(self.archive)
        self.verrou = verrou_mise(self.somme)
        self.ldd = LDD
        self.version_rendue = VERSION_PY
        self.cache = self.d / "cache"
        self.telecharges = []
        rustine = mock.patch.object(X, "_mise", return_value="mise")
        rustine.start()
        self.addCleanup(rustine.stop)

    def telecharger(self, url, chemin):
        self.telecharges.append(url)
        shutil.copy(self.archive, chemin)

    def images(self, modules):
        """Le profil du faux ERPLibre : l'image odoo18.0_base."""
        (self.racine / "conf" / "module_list_image_db_odoo.json").write_text(
            json.dumps({"odoo18.0_base": {"image_list": [{"module": modules}]}})
        )

    def executer(self, tetes=None, odoo_rc=0):
        tetes = tetes or {}

        def faux(argv, capture_output=False, text=False, **_k):
            self.joues.append(argv)
            if argv[0] == "git":
                if argv[3:] == ["rev-parse", "HEAD"] and argv[2] in tetes:
                    return subprocess.CompletedProcess(
                        argv, 0, tetes[argv[2]] + "\n", ""
                    )
                return subprocess.run(argv, capture_output=True, text=True)
            if argv[1:3] == ["-m", "pip"] and argv[3] == "freeze":
                return subprocess.CompletedProcess(argv, 0, self.gel, "")
            if argv[1:3] == ["-m", "pip"] and argv[3] == "wheel":
                dossier = Path(argv[argv.index("-w") + 1])
                dossier.mkdir(parents=True, exist_ok=True)
                for nom in self.roues:
                    with zipfile.ZipFile(dossier / nom, "w") as z:
                        z.writestr(f"{nom[:3]}/__init__.py", "")
                        if "x86_64" in nom:
                            z.writestr(f"{nom[:3]}/_c.cpython-312.so", "")
                return subprocess.CompletedProcess(argv, 0, "", "")
            if argv[:2] == ["mise", "lock"]:
                (Path(_k["cwd"]) / "mise.lock").write_text(self.verrou)
                return subprocess.CompletedProcess(argv, 0, "", "")
            if argv[0] == "ldd":
                return subprocess.CompletedProcess(argv, 0, self.ldd, "")
            if argv[:2] == ["readelf", "-d"]:
                return subprocess.CompletedProcess(argv, 0, READELF, "")
            if argv[:2] == ["dpkg", "-S"]:
                paquet = {
                    "libpq": "libpq5",
                    "libc.": "libc6",
                    "libssl": "libssl3t64",
                }
                lignes = [
                    f"{nom}:amd64: {chemin}"
                    for chemin in argv[2:]
                    for cle, nom in paquet.items()
                    if cle in chemin
                ]
                return subprocess.CompletedProcess(
                    argv, 0, "\n".join(lignes) + "\n", ""
                )
            if "-c" in argv and "python_version" in argv[-1]:
                return subprocess.CompletedProcess(
                    argv, 0, self.version_rendue + "\n", ""
                )
            if "--stop-after-init" in argv:
                return subprocess.CompletedProcess(argv, odoo_rc, "", "boum")
            return subprocess.CompletedProcess(argv, 0, "", "")

        return faux

    def test_a_built_distribution_is_complete_and_free(self):
        ecarts = X.construire(
            self.racine,
            self.sortie,
            executer=self.executer(),
            epreuve=False,
            dire=lambda *_a: None,
        )
        self.assertEqual([], ecarts)
        s = self.sortie
        outils = s / "odoo18.0/addons/Org_outils"
        self.assertTrue((outils / "libre").is_dir())
        self.assertFalse((outils / "prive").exists())
        self.assertFalse(any(s.rglob(".git")))
        self.assertEqual("", (s / "odoo18.0/odoo/odoo-bin").read_text())
        self.assertFalse((outils / ".env").exists())
        self.assertFalse((outils / "non_suivi.txt").exists())
        self.assertFalse((s / "odoo18.0/addons/Org_dev").exists())
        self.assertTrue((s / "odoo18.0/addons/Org_fige/L").is_file())
        self.assertFalse((s / "script/Org_outil").exists())
        verrou = (s / "requirements.lock.txt").read_text().splitlines()
        self.assertEqual(4, len(verrou))
        self.assertTrue(all("--hash=sha256:" in ligne for ligne in verrou))
        requis = (s / "requirements.txt").read_text()
        self.assertIn("ccc @ git+", requis)
        self.assertNotIn("pkg_resources", requis)
        self.assertEqual(
            "odoo18.0/odoo/addons,odoo18.0/addons/Org_outils",
            S.addons_path_de((s / "config.conf").read_text()),
        )
        self.assertIn("prive\tOPL-1", (s / "PROVENANCE.lock").read_text())
        self.assertEqual(
            S.Versions("odoo18.0_python3.12.16", "18.0"), S.versions(s)
        )

    def test_an_unfrozen_project_refuses_and_writes_nothing(self):
        ecarts = X.construire(
            self.racine,
            self.sortie,
            executer=self.executer(
                {str(self.racine / "odoo18.0/odoo"): "f" * 40}
            ),
            epreuve=False,
            dire=lambda *_a: None,
        )
        self.assertEqual(1, len(ecarts))
        self.assertFalse(self.sortie.exists())

    def construit(self, **kw):
        return X.construire(
            self.racine,
            kw.pop("sortie", self.sortie),
            executer=self.executer(),
            epreuve=False,
            dire=lambda *_a: None,
        )

    def test_the_gap_with_manifest_is_checked_unless_frozen(self):
        """Le venv de ce faux ERPLibre manque : sans --figer, la construction
        le dit et continue ; après --figer, la question ne se pose pas."""
        for fige in (False, True):
            with self.subTest(fige=fige):
                dits = []
                ecarts = X.construire(
                    self.racine,
                    self.sortie,
                    executer=self.executer(),
                    epreuve=False,
                    dire=dits.append,
                    fige=fige,
                )
                self.assertEqual([], ecarts)
                avertis = [d for d in dits if "gel de manifest/" in d]
                self.assertEqual(0 if fige else 1, len(avertis))

    def test_a_freeze_line_without_a_reproducible_version_refuses(self):
        self.gel = "aaa==1.0\nbizarre\n"
        ecarts = self.construit()
        self.assertEqual(1, len(ecarts))
        self.assertIn("bizarre", ecarts[0])

    def test_a_dependency_without_its_wheel_is_an_ecart(self):
        self.roues = self.roues[:2]
        self.assertEqual(["4 dépendances mais 2 roues"], self.construit())

    def test_the_contract_declares_the_locked_interpreter(self):
        self.assertEqual([], self.construit())
        contrat = (self.sortie / X.CONTRAT).read_text()
        self.assertIn(f'version_runtime: "{VERSION_PY}"', contrat)
        self.assertIn(f"interpreteur_sha256: {self.somme}", contrat)
        self.assertIn("roues_verrou: requirements.lock.txt", contrat)
        self.assertIn("--venv-courant --port {port}", contrat)
        provenance = (self.sortie / "PROVENANCE.lock").read_text()
        self.assertIn(f"interpreteur\t{URL_PY}\tsha256:{self.somme}", provenance)

    def test_the_contract_names_what_compiled_wheels_link(self):
        """Les bibliothèques liées directement, pas celles qu'apt tire ;
        la roue manylinux embarque les siennes et n'est pas lue."""
        self.assertEqual([], self.construit())
        contrat = (self.sortie / X.CONTRAT).read_text()
        self.assertIn("paquets:\n  - libc6\n  - libpq5\n", contrat)
        self.assertNotIn("libssl3t64", contrat)
        lus = [j[1] for j in self.joues if j[0] == "ldd"]
        self.assertEqual(1, len(lus))
        self.assertIn("bbb-2.0", lus[0])

    def test_a_library_the_build_host_lacks_refuses(self):
        self.ldd = "\tlibldap.so.2 => not found\n"
        ecarts = self.construit()
        self.assertEqual(1, len(ecarts))
        self.assertIn("bibliothèque système", ecarts[0])
        self.assertIn("libldap.so.2", ecarts[0])
        self.assertFalse((self.sortie / X.CONTRAT).exists())

    def test_an_interpreter_mise_cannot_lock_refuses_before_any_copy(self):
        for verrou in (
            verrou_mise(self.somme, version="3.12.15"),
            verrou_mise("abc"),
            verrou_mise(self.somme, url=URL_PY.replace("_stripped", "")),
        ):
            with self.subTest(verrou=verrou[:60]):
                self.verrou = verrou
                ecarts = self.construit()
                self.assertEqual(1, len(ecarts))
                self.assertIn("interpréteur", ecarts[0])
                self.assertFalse(self.sortie.exists())

    def test_without_mise_nothing_is_built(self):
        with mock.patch.object(X, "_mise", return_value=None):
            ecarts = self.construit()
        self.assertEqual(["interpréteur : mise absent : il verrouille"
                          " l'interpréteur"], ecarts)

    def test_the_proof_runs_on_the_declared_interpreter(self):
        self.assertEqual([], self.eprouve())
        venv = [j for j in self.joues if j[1:3] == ["-m", "venv"]]
        self.assertTrue(venv[0][0].endswith("python/bin/python3"))
        self.assertEqual([URL_PY], self.telecharges)
        self.assertTrue((self.cache / X.Interpreteur(
            VERSION_PY, URL_PY, self.somme, "").nom).is_file())
        self.assertEqual([], self.eprouve())
        self.assertEqual([URL_PY], self.telecharges, "le cache sert")

    def test_an_interpreter_of_another_version_fails_the_proof(self):
        self.version_rendue = "3.12.15"
        ecarts = self.eprouve()
        self.assertEqual(1, len(ecarts))
        self.assertIn("3.12.15", ecarts[0])
        self.assertFalse(any(j[1:3] == ["-m", "venv"] for j in self.joues))

    def test_a_cached_archive_whose_sum_differs_is_fetched_again(self):
        nom = X.Interpreteur(VERSION_PY, URL_PY, self.somme, "").nom
        self.cache.mkdir()
        (self.cache / nom).write_bytes(b"altere")
        self.assertEqual([], self.eprouve())
        self.assertEqual([URL_PY], self.telecharges)
        self.assertEqual(self.archive.read_bytes(), (self.cache / nom).read_bytes())

    def test_a_download_whose_sum_differs_is_refused_and_not_cached(self):
        self.archive.write_bytes(b"autre chose")
        ecarts = self.eprouve()
        self.assertEqual(1, len(ecarts))
        self.assertIn("somme", ecarts[0])
        self.assertEqual([], list(self.cache.iterdir()))

    def test_an_output_overlapping_the_checkout_is_refused(self):
        temoin = self.racine / "odoo18.0" / "odoo" / "odoo-bin"
        for sortie in (self.racine, self.d, self.racine / "odoo18.0" / "x"):
            with self.subTest(sortie=sortie):
                ecarts = self.construit(sortie=sortie)
                self.assertIn("chevauche", ecarts[0])
                self.assertTrue(temoin.is_file())

    def test_a_directory_that_is_no_bundle_is_never_emptied(self):
        autre = self.d / "maison"
        (autre / ".ssh").mkdir(parents=True)
        ecarts = self.construit(sortie=autre)
        self.assertIn("pas un livrable", ecarts[0])
        self.assertTrue((autre / ".ssh").is_dir())

    def test_a_rebuild_keeps_the_bundle_s_git_and_nothing_stale(self):
        (self.sortie / ".git").mkdir(parents=True)
        (self.sortie / ".git" / "HEAD").write_text("ref")
        (self.sortie / "PROVENANCE.lock").write_text("ancien\n")
        (self.sortie / "perime.txt").write_text("x")
        self.assertEqual([], self.construit())
        self.assertEqual("ref", (self.sortie / ".git" / "HEAD").read_text())
        self.assertFalse((self.sortie / "perime.txt").exists())

    def eprouve(self, **kw):
        return X.construire(
            self.racine,
            self.sortie,
            executer=self.executer(**kw),
            dire=lambda *_a: None,
            cache=self.cache,
            telecharger=self.telecharger,
        )

    def test_the_proof_installs_offline_and_drops_its_base(self):
        ecarts = self.eprouve()
        self.assertEqual([], ecarts)
        installe = [j for j in self.joues if "install" in j]
        self.assertTrue(installe)
        self.assertIn("--no-index", installe[0])
        self.assertIn("--require-hashes", installe[0])
        self.assertEqual(
            ["dropdb", "--if-exists", X.BASE_EPREUVE], self.joues[-1]
        )
        odoo = [j for j in self.joues if "--stop-after-init" in j]
        self.assertEqual("libre", odoo[0][odoo[0].index("-i") + 1])

    def test_the_profile_travels_with_the_bundle(self):
        self.assertEqual([], self.construit())
        self.assertEqual(
            ("libre",),
            S.profil(self.sortie, S.Versions("odoo18.0_python3.12.16", "18.0")),
        )

    def test_a_profile_module_the_bundle_lacks_refuses(self):
        """`prive` est OPL-1, retiré du livrable : l'initialiser échouerait
        sur l'hôte, la construction le dit avant de bâtir les roues."""
        self.images(["libre", "prive"])
        self.assertEqual(
            ["module du profil absent du livrable : prive"], self.construit()
        )
        self.assertFalse(any("wheel" in j for j in self.joues))

    def test_a_core_module_counts_as_present(self):
        """`base` vit dans les addons du cœur, qu'Odoo ajoute de lui-même
        et que l'addons_path ne nomme pas."""
        self.images(["base", "libre"])
        self.assertEqual([], self.construit())

    def test_a_bundle_without_profile_refuses(self):
        (self.racine / "conf" / "module_list_image_db_odoo.json").write_text(
            "{}"
        )
        ecarts = self.construit()
        self.assertEqual(1, len(ecarts))
        self.assertIn("odoo18.0_base", ecarts[0])

    def test_a_failed_proof_is_an_ecart_and_still_drops_its_base(self):
        ecarts = self.eprouve(odoo_rc=1)
        self.assertEqual(1, len(ecarts))
        self.assertIn("épreuve", ecarts[0])
        self.assertEqual("dropdb", self.joues[-1][0])


def racine_avec_venv(dossier: Path) -> Path:
    """Une racine dont `.venv.erplibre/bin/python` existe et s'exécute ;
    le faux exécuteur ne le lance jamais."""
    python = dossier / X.PYTHON_ERPLIBRE
    python.parent.mkdir(parents=True)
    python.write_text("#!/bin/sh\n")
    python.chmod(0o755)
    return dossier


class LeFigeage(unittest.TestCase):
    """Le figeage passe par les gardes de master, jouées dans le venv
    d'ERPLibre, avant la cible qui fusionne et synchronise."""

    MAKE = ["make", "--no-print-directory", "repo_configure_all", "FREEZE=1"]

    def setUp(self):
        self.d = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.d, True)
        self.racine = racine_avec_venv(self.d)
        self.vus = []

    def faux(self, garde_rc=0, garde_sortie="", make_rc=0):
        def faux(argv, **kw):
            self.vus.append((argv, kw.get("cwd")))
            if argv[1:3] == ["-c", X.SCRIPT_GARDE]:
                return subprocess.CompletedProcess(
                    argv, garde_rc, garde_sortie, ""
                )
            return subprocess.CompletedProcess(argv, make_rc, "", "sync refusé")

        return faux

    def test_freezing_runs_erplibre_s_own_target_in_the_checkout(self):
        self.assertEqual(
            [], X.figer(self.racine, self.faux(), lambda *_a: None)
        )
        python = str(self.racine / X.PYTHON_ERPLIBRE)
        self.assertEqual(
            [
                ([python, "-c", X.SCRIPT_GARDE], str(self.racine)),
                (self.MAKE, str(self.racine)),
            ],
            self.vus,
        )

    def test_a_failed_freeze_is_an_ecart_and_nothing_is_built(self):
        ecarts = X.figer(self.racine, self.faux(make_rc=2), lambda *_a: None)
        self.assertEqual(1, len(ecarts))
        self.assertIn("sync refusé", ecarts[0])
        self.assertEqual(
            ["-c", self.MAKE], [self.vus[0][0][1], self.vus[1][0]]
        )
        construit = []
        with (
            mock.patch.object(X, "figer", lambda _r: ["figer : non"]),
            mock.patch.object(
                X, "construire", lambda *a, **k: construit.append(1) or []
            ),
        ):
            code = X.principal(["--racine", "/r", "--sortie", "/s", "--figer"])
        self.assertEqual(1, code)
        self.assertEqual([], construit)

    def test_a_guard_refusal_names_each_repository_and_runs_no_make(self):
        sortie = (
            "odoo18.0/addons/Org_a : … git -C odoo18.0/addons/Org_a"
            " switch -c <branche>\n"
            "odoo18.0/addons/Org_b : … git -C odoo18.0/addons/Org_b"
            " switch -c <branche>\n"
        )
        ecarts = X.figer(
            self.racine,
            self.faux(garde_rc=1, garde_sortie=sortie),
            lambda *_a: None,
        )
        self.assertEqual(2, len(ecarts))
        self.assertIn("git -C odoo18.0/addons/Org_b switch -c", ecarts[1])
        self.assertEqual(1, len(self.vus))
        self.assertNotIn(self.MAKE, [argv for argv, _cwd in self.vus])

    def test_without_erplibre_s_venv_nothing_is_frozen(self):
        vide = self.d / "sans_venv"
        vide.mkdir()
        ecarts = X.figer(vide, self.faux(), lambda *_a: None)
        self.assertEqual(1, len(ecarts))
        self.assertIn(str(X.PYTHON_ERPLIBRE), ecarts[0])
        self.assertEqual([], self.vus)


class LEcartAvecManifest(unittest.TestCase):
    """Sans --figer, le livrable suit le manifeste local ; un projet que
    manifest/ gèle sur un autre commit est signalé, sans refus."""

    def setUp(self):
        self.d = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.d, True)
        self.liste = [
            X.Projet("a.git", "odoo18.0/addons/Org_a", "u", "1" * 40),
            X.Projet("b.git", "odoo18.0/addons/Org_b", "u", "2" * 40),
            X.Projet("c.git", "odoo18.0/addons/Org_c", "u", ""),
            X.Projet("d.git", "odoo18.0/addons/Org_d", "u", "4" * 40),
        ]

    def lire(self, racine, rc=0, sortie=""):
        vus = []

        def faux(argv, **kw):
            vus.append((argv, kw.get("cwd")))
            return subprocess.CompletedProcess(argv, rc, sortie, "illisible")

        return X.ecarts_avec_manifest(racine, self.liste, faux), vus

    def test_each_project_frozen_elsewhere_in_manifest_is_named(self):
        racine = racine_avec_venv(self.d)
        gel = {
            "odoo18.0/addons/Org_a": "1" * 40,
            "odoo18.0/addons/Org_b": "9" * 40,
            "odoo18.0/addons/Org_c": "8" * 40,
        }
        lignes, vus = self.lire(racine, sortie=json.dumps(gel))
        self.assertEqual(
            [
                f"odoo18.0/addons/Org_b : manifeste local sur {'2' * 40},"
                f" manifest/ gèle {'9' * 40} — relancer avec --figer pour"
                " suivre manifest/",
                f"odoo18.0/addons/Org_c : manifeste local sur sa branche,"
                f" manifest/ gèle {'8' * 40} — relancer avec --figer pour"
                " suivre manifest/",
            ],
            lignes,
        )
        self.assertEqual(
            [
                (
                    [
                        str(racine / X.PYTHON_ERPLIBRE),
                        "-c",
                        X.SCRIPT_GEL_MANIFESTE,
                    ],
                    str(racine),
                )
            ],
            vus,
        )

    def test_an_unreadable_freeze_says_so(self):
        racine = racine_avec_venv(self.d)
        for rc, sortie in ((1, ""), (0, "pas du json"), (0, "[]")):
            with self.subTest(rc=rc, sortie=sortie):
                lignes, _vus = self.lire(racine, rc, sortie)
                self.assertEqual(1, len(lignes))
                self.assertIn("non lu", lignes[0])
        lignes, vus = self.lire(self.d / "absente")
        self.assertIn("non lu", lignes[0])
        self.assertEqual([], vus)

    def test_principal_skips_the_check_once_frozen(self):
        vus = []
        with (
            mock.patch.object(X, "figer", lambda _r: []),
            mock.patch.object(
                X, "construire", lambda *a, **k: vus.append(k["fige"]) or []
            ),
        ):
            X.principal(["--racine", "/r", "--sortie", "/s", "--figer"])
            X.principal(["--racine", "/r", "--sortie", "/s"])
        self.assertEqual([True, False], vus)


def jouer_script(script):
    """(code de sortie, sortie standard) de `script` joué dans ce processus,
    comme le venv d'ERPLibre le joue : ses imports sont ceux du dépôt."""
    import contextlib
    import io

    sortie = io.StringIO()
    code = 0
    with contextlib.redirect_stdout(sortie):
        try:
            exec(compile(script, "<script>", "exec"), {"__name__": "__main__"})
        except SystemExit as fin:
            code = fin.code
    return code, sortie.getvalue()


class LesScriptsDuVenv(unittest.TestCase):
    """Les deux scripts que le constructeur confie au venv d'ERPLibre : la
    garde de --figer et la lecture du gel de manifest/."""

    def garde(self, sources, perdus):
        with (
            mock.patch(
                "script.todo.git_repo_menu.gel_des_sources",
                return_value=sources,
            ) as gel,
            mock.patch(
                "script.git.freeze_resolution.depots_en_danger",
                return_value=perdus,
            ) as danger,
        ):
            code, sortie = jouer_script(X.SCRIPT_GARDE)
        return code, sortie, gel, danger

    def test_the_guard_refuses_an_empty_freeze_before_reading_the_clones(self):
        code, sortie, gel, danger = self.garde((0, 5), [])
        self.assertEqual(1, code)
        self.assertIn("aucun commit gelé dans manifest/", sortie)
        gel.assert_called_once_with(".")
        danger.assert_not_called()

    def test_the_guard_names_each_repository_the_sync_would_strip(self):
        perdus = [{"path": "odoo18.0/addons/Org_a"}, {"path": "x/b"}]
        for sources in ((3, 5), None):
            with self.subTest(sources=sources):
                code, sortie, _gel, danger = self.garde(sources, perdus)
                self.assertEqual(1, code)
                lignes = sortie.splitlines()
                self.assertEqual(2, len(lignes))
                self.assertIn(
                    "git -C odoo18.0/addons/Org_a switch -c", lignes[0]
                )
                self.assertIn("git -C x/b switch -c", lignes[1])
                danger.assert_called_once_with(".", gel=True)

    def test_the_guard_passes_a_frozen_checkout_that_loses_nothing(self):
        code, sortie, _gel, _danger = self.garde((3, 5), [])
        self.assertEqual((0, ""), (code, sortie))

    def test_the_freeze_of_manifest_follows_the_last_definition(self):
        a, b = "a" * 40, "b" * 40
        un, deux = "manifest/un.xml", "manifest/deux.xml"
        p1 = {"name": "p1", "path": "x/p1"}
        p3 = {"name": "p3", "path": "x/p3"}
        definitions = {
            "p1": [(un, p1), (deux, {**p1, "freeze-revision": a})],
            "p2": [(un, {"name": "p2", "freeze-revision": b})],
            "p3": [(un, {**p3, "freeze-revision": b}), (deux, p3)],
        }
        with (
            mock.patch(
                "script.git.git_freeze_manifest.honored_freeze_sources",
                return_value=[un, deux],
            ),
            mock.patch(
                "script.git.git_freeze_manifest.read_sources",
                return_value=definitions,
            ) as lire,
        ):
            code, sortie = jouer_script(X.SCRIPT_GEL_MANIFESTE)
        self.assertEqual(0, code)
        self.assertEqual({"x/p1": a, "p2": b}, json.loads(sortie))
        lire.assert_called_once_with([un, deux])


class LeDetachement(unittest.TestCase):
    def setUp(self):
        self.d = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.d, True)
        self.journal = self.d / "j" / "journal.log"

    def test_the_child_is_the_same_command_without_detach_and_marked(self):
        argv = X.argv_enfant(
            [
                "--racine",
                ".",
                "--detache",
                "/j.log",
                "--figer",
                "--detache=/k.log",
            ]
        )
        self.assertEqual(sys.executable, argv[0])
        self.assertTrue(argv[1].endswith("erplibre_dist.py"))
        self.assertEqual(["--racine", ".", "--figer", "--marquer"], argv[2:])

    def test_the_child_runs_in_its_own_session_and_leaves_a_fingerprint(self):
        """Le fichier pid porte l'EMPREINTE du constructeur, et elle le
        désigne tant qu'il tourne. Le constructeur simulé est ce processus
        même : vivant, il a une empreinte réelle."""
        vus = {}

        class Proc:
            pid = os.getpid()

        def popen(argv, **kw):
            vus.update(kw)
            return Proc()

        X.lancer_detache(["x"], self.journal, popen)
        self.assertTrue(vus["start_new_session"])
        self.assertEqual(subprocess.DEVNULL, vus["stdin"])
        trace = lib_processus.empreinte(os.getpid())
        self.assertEqual(
            trace, X.fichier_pid(self.journal).read_text().strip()
        )
        self.assertEqual(trace, X.construction_en_cours(self.journal))

    def test_a_child_gone_before_its_fingerprint_leaves_its_number(self):
        class Proc:
            pid = 4242

        with mock.patch.object(lib_processus, "empreinte", lambda _p: None):
            X.lancer_detache(["x"], self.journal, lambda *a, **k: Proc())
        self.assertEqual(
            "4242", X.fichier_pid(self.journal).read_text().strip()
        )

    def test_a_reused_pid_is_not_taken_for_the_build(self):
        """Ce processus est vivant mais n'est pas un constructeur : ni une
        empreinte d'un autre démarrage, ni son numéro nu ne le désignent."""
        self.journal.parent.mkdir(parents=True)
        for texte in (f"{os.getpid()}:0", str(os.getpid()), "rien", ""):
            with self.subTest(texte=texte):
                X.fichier_pid(self.journal).write_text(f"{texte}\n")
                self.assertIsNone(X.construction_en_cours(self.journal))

    def test_a_bare_pid_carrying_the_markers_is_the_build(self):
        """Le contrôle positif du précédent : un numéro nu, écrit par un
        constructeur d'avant les empreintes, le désigne encore quand le
        processus porte les `MARQUEURS` comme arguments entiers."""
        self.journal.parent.mkdir(parents=True)
        fils = subprocess.Popen(
            [
                sys.executable,
                "-c",
                "import sys; sys.stdin.read()",
                *X.MARQUEURS,
            ],
            stdin=subprocess.PIPE,
        )
        self.addCleanup(fils.wait)
        self.addCleanup(fils.stdin.close)
        X.fichier_pid(self.journal).write_text(f"{fils.pid}\n")
        self.assertEqual(
            lib_processus.empreinte(fils.pid),
            X.construction_en_cours(self.journal),
        )

    def test_the_follow_up_copies_the_journal_and_returns_its_verdict(self):
        self.journal.parent.mkdir(parents=True)
        etapes = [
            "== début\n",
            "== début\n  · 462 roues\n",
            f"== début\n  · 462 roues\n{X.MARQUE_FIN}0\n",
        ]
        ecrit = []

        def dormir(_s):
            self.journal.write_text(etapes.pop(0))

        code = X.suivre(self.journal, lambda: False, dormir, ecrit.append)
        self.assertEqual(0, code)
        self.assertEqual(etapes, [])
        self.assertIn("462 roues", "".join(ecrit))
        self.assertEqual(1, "".join(ecrit).count("== début"))

    def test_a_finished_child_without_verdict_is_a_failure(self):
        self.journal.parent.mkdir(parents=True)
        self.journal.write_text("== début\n")
        ecrit = []
        code = X.suivre(
            self.journal, lambda: True, lambda _s: None, ecrit.append
        )
        self.assertEqual(1, code)
        self.assertIn("interrompue", ecrit[-1])

    def test_a_verdict_written_as_the_child_ends_is_still_read(self):
        self.journal.parent.mkdir(parents=True)
        self.journal.write_text(f"✗ x\n{X.MARQUE_FIN}1\n")
        self.assertEqual(
            1, X.suivre(self.journal, lambda: True, lambda _s: None, print)
        )
        self.assertEqual(None, X.verdict_du_journal("rien"))
        self.assertEqual(0, X.verdict_du_journal(f"{X.MARQUE_FIN}0"))

    def test_a_running_build_is_followed_not_started_again(self):
        """Suivie, elle est ATTENDUE : son verdict arrive après le début du
        suivi, là où une construction finie se lit d'un coup."""
        self.journal.parent.mkdir(parents=True)
        # Un fichier d'avant les empreintes : le suivi passe quand même
        # par l'empreinte complète que le processus a au moment où il est
        # reconnu.
        X.fichier_pid(self.journal).write_text("77\n")
        self.journal.write_text("== début\n")
        appels = []

        def retrouver(texte, marqueurs=()):
            appels.append(texte)
            if len(appels) == 2:
                self.journal.write_text(f"== début\n{X.MARQUE_FIN}0\n")
            return 77

        lances = []
        with (
            mock.patch.object(lib_processus, "retrouver", retrouver),
            mock.patch.object(lib_processus, "empreinte", lambda _p: "77:5"),
            mock.patch.object(
                X, "lancer_detache", lambda *a: lances.append(a)
            ),
        ):
            code = X.principal(
                [
                    "--racine",
                    ".",
                    "--sortie",
                    "/s",
                    "--detache",
                    str(self.journal),
                ]
            )
        self.assertEqual(0, code)
        self.assertEqual([], lances)
        self.assertEqual("77:5", appels[-1])
        self.assertFalse(X.fichier_pid(self.journal).exists())

    def detache(self, en_cours, lances):
        class Proc:
            pid = 99

            def poll(self_inner):
                return 0

        def lancer(_argv, journal):
            lances.append(journal)
            journal.write_text(f"{X.MARQUE_FIN}0\n")
            X.fichier_pid(journal).write_text("99\n")
            return Proc()

        with (
            mock.patch.object(
                lib_processus, "retrouver", lambda *_a: 77 if en_cours else 0
            ),
            mock.patch.object(lib_processus, "empreinte", lambda _p: "77:5"),
            mock.patch.object(X, "lancer_detache", lancer),
        ):
            return X.principal(
                [
                    "--racine",
                    ".",
                    "--sortie",
                    "/s",
                    "--detache",
                    str(self.journal),
                ]
            )

    def test_a_build_finished_offline_gives_its_verdict_once(self):
        self.journal.parent.mkdir(parents=True)
        X.fichier_pid(self.journal).write_text("77\n")
        self.journal.write_text(f"✗ x\n{X.MARQUE_FIN}1\n")
        lances = []
        self.assertEqual(1, self.detache(False, lances))
        self.assertEqual([], lances)
        self.assertFalse(X.fichier_pid(self.journal).exists())
        self.assertEqual(0, self.detache(False, lances))
        self.assertEqual(1, len(lances))

    def test_a_pid_file_naming_no_build_starts_nothing(self):
        """Un fichier pid qui ne désigne plus le constructeur — numéro
        réattribué — rend le verdict du journal, sans rien relancer. Le
        suivi est bouchonné : suivre ce processus même ne finirait pas."""
        self.journal.parent.mkdir(parents=True)
        X.fichier_pid(self.journal).write_text(f"{os.getpid()}\n")
        self.journal.write_text("== début\n")
        lances, finis = [], []

        def suivre(_journal, termine):
            finis.append(termine())
            return 1

        with (
            mock.patch.object(X, "lancer_detache", lances.append),
            mock.patch.object(X, "suivre", suivre),
            mock.patch("builtins.print"),
        ):
            code = X.principal(
                [
                    "--racine",
                    ".",
                    "--sortie",
                    "/s",
                    "--detache",
                    str(self.journal),
                ]
            )
        self.assertEqual(1, code)
        self.assertEqual([], lances)
        self.assertEqual([True], finis)

    def test_an_abbreviated_detach_is_refused(self):
        with (
            self.assertRaises(SystemExit),
            mock.patch("sys.stderr"),
        ):
            X.principal(["--racine", ".", "--sortie", "/s", "--detach", "/j"])

    def test_a_marked_build_writes_its_code_last(self):
        with (
            mock.patch.object(X, "construire", lambda *a, **k: []),
            mock.patch("builtins.print") as imprime,
        ):
            X.principal(["--racine", "/r", "--sortie", "/s", "--marquer"])
        self.assertEqual(
            f"{X.MARQUE_FIN}0", imprime.call_args_list[-1].args[0]
        )


if __name__ == "__main__":
    unittest.main()
