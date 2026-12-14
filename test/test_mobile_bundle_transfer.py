#!/usr/bin/env python3
# © 2026 TechnoLibre (http://www.technolibre.ca)
# License AGPL-3.0 or later (http://www.gnu.org/licenses/agpl)
"""Transfert des dépôts ERPLibre dans l'application mobile.

L'application embarque le code des dépôts du manifeste pour le parcourir hors
ligne. Ils y entrent en PACKS, et c'est ce qui rend la chose possible : un APK
est un ZIP borné à 65535 entrées, quand les 139 dépôts pèsent plus de 116 000
fichiers. Un fichier par source donnait « Too many zip entries 123678
(MAX=65535) » — la compilation s'arrêtait là, et l'application ne portait rien.

Regroupés en tranches de 4 Mo, ces fichiers tiennent en 391 entrées : 3 002
entrées dans l'APK pour 282 Mo, et un échantillon relu depuis les packs reste
identique octet pour octet à sa source.

Ce que ces tests vérifient : qu'un transfert vide, tronqué ou incohérent est
DIT, et non pris pour bon. Les trois pannes correspondantes ont chacune leur
fixture.
"""

import json
import os
import pathlib
import shutil
import subprocess
import sys
import tarfile
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from script.mobile import check_bundle_transfer as cbt  # noqa: E402

# Contenu des sources factices : le nom du fichier -> ses octets.
SOURCES = {
    "odoo/release.py": b"version_info = (18, 0)\n",
    "odoo/api.py": b"def method():\n    return 1\n",
    "addons/sale/i18n/fr.po": b'msgid "x"\nmsgstr "y"\n',
    "README.md": b"# ERPLibre\n",
}


def build_bundle(
    tmp: Path,
    sources=None,
    *,
    with_workspace=True,
    break_pack=False,
    drop_pack=False,
    drop_index=False,
    no_manifest=False,
):
    """Fabrique un faux bundle, et la source qui va avec.

    Les avaries sont paramétrées plutôt que codées en dur : chaque test nomme
    celle qu'il éprouve, et la fixture reste unique."""
    sources = SOURCES if sources is None else sources
    mobile = tmp / "mobile" / "erplibre_home_mobile"
    repos = mobile / "dist" / "repos"
    slug = "github-com-ERPLibre-odoo"
    repo_dir = repos / slug
    repo_dir.mkdir(parents=True)
    if not no_manifest:
        (repos / "manifest.json").write_text(
            json.dumps(
                [
                    {
                        "url": "https://github.com/ERPLibre/odoo",
                        "name": "odoo",
                        "path": "odoo18.0/odoo",
                        "slug": slug,
                        "revision": "18.0",
                    }
                ]
            )
        )
    index = [{"path": "odoo", "type": "dir"}]
    blob = b""
    items = list(sources.items())
    for pos, (rel, data) in enumerate(items):
        # L'avarie ne touche que la DERNIÈRE entrée : gonfler toutes les
        # tailles décalerait chaque lecture et ferait échouer la comparaison
        # avant le contrôle de bornes — ce n'est pas la panne qu'on éprouve.
        last = pos == len(items) - 1
        index.append(
            {
                "path": rel,
                "type": "file",
                "chunk": 0,
                "offset": len(blob),
                "size": len(data) + (7 if (break_pack and last) else 0),
            }
        )
        blob += data
    if not drop_index:
        (repo_dir / "index.json").write_text(json.dumps(index))
    if not drop_pack:
        (repo_dir / "pack-000.bin").write_bytes(blob)
    if with_workspace:
        for rel, data in sources.items():
            src = tmp / "odoo18.0/odoo" / rel
            src.parent.mkdir(parents=True, exist_ok=True)
            src.write_bytes(data)
    return mobile


class TestAGoodTransfer(unittest.TestCase):
    def test_it_counts_repos_files_and_packs(self):
        with tempfile.TemporaryDirectory() as d:
            tmp = Path(d)
            mobile = build_bundle(tmp)
            rep = cbt.check(mobile, tmp, min_files=1)
        self.assertEqual(1, rep["repos"])
        self.assertEqual(len(SOURCES), rep["files"])
        self.assertEqual(1, rep["packs"])

    def test_it_reads_the_files_back_from_the_pack(self):
        with tempfile.TemporaryDirectory() as d:
            tmp = Path(d)
            mobile = build_bundle(tmp)
            rep = cbt.check(mobile, tmp, min_files=1)
        self.assertEqual(len(SOURCES), rep["checked"])

    def test_it_compares_them_to_the_source(self):
        """La seule vérification qui prouve un transfert FIDÈLE, et pas
        seulement cohérent."""
        with tempfile.TemporaryDirectory() as d:
            tmp = Path(d)
            mobile = build_bundle(tmp)
            rep = cbt.check(mobile, tmp, min_files=1)
        self.assertEqual(len(SOURCES), rep["compared"])

    def test_without_a_workspace_it_still_reads_the_packs(self):
        """Hors du checkout, la comparaison n'est pas possible ; la lecture,
        elle, l'est toujours."""
        with tempfile.TemporaryDirectory() as d:
            tmp = Path(d)
            mobile = build_bundle(tmp, with_workspace=False)
            rep = cbt.check(mobile, None, min_files=1)
        self.assertEqual(len(SOURCES), rep["checked"])
        self.assertEqual(0, rep["compared"])

    def test_read_from_pack_returns_the_exact_bytes(self):
        with tempfile.TemporaryDirectory() as d:
            tmp = Path(d)
            mobile = build_bundle(tmp)
            repo_dir = mobile / "dist/repos/github-com-ERPLibre-odoo"
            index = json.loads((repo_dir / "index.json").read_text())
            entry = next(e for e in index if e["path"] == "addons/sale/i18n/fr.po")
            got = cbt.read_from_pack(repo_dir, entry)
        self.assertEqual(SOURCES["addons/sale/i18n/fr.po"], got)


class TestTheThreeFailures(unittest.TestCase):
    """Vide, tronqué, incohérent : trois pannes qu'un « build OK » ne dit pas."""

    def test_no_manifest_names_the_build(self):
        with tempfile.TemporaryDirectory() as d:
            tmp = Path(d)
            mobile = build_bundle(tmp, no_manifest=True)
            with self.assertRaises(FileNotFoundError) as ctx:
                cbt.check(mobile, tmp, min_files=1)
        self.assertIn("build", str(ctx.exception))

    def test_a_repo_without_index_is_named(self):
        with tempfile.TemporaryDirectory() as d:
            tmp = Path(d)
            mobile = build_bundle(tmp, drop_index=True)
            with self.assertRaises(FileNotFoundError) as ctx:
                cbt.check(mobile, tmp, min_files=1)
        self.assertIn("odoo", str(ctx.exception))

    def test_a_missing_pack_is_named(self):
        with tempfile.TemporaryDirectory() as d:
            tmp = Path(d)
            mobile = build_bundle(tmp, drop_pack=True)
            with self.assertRaises(FileNotFoundError) as ctx:
                cbt.check(mobile, tmp, min_files=1)
        self.assertIn("pack-000.bin", str(ctx.exception))

    def test_an_index_that_promises_too_much_is_refused(self):
        """Index et pack d'une compilation différente : le message doit nommer
        la tranche et les tailles, pas rendre un octet manquant en silence."""
        with tempfile.TemporaryDirectory() as d:
            tmp = Path(d)
            mobile = build_bundle(tmp, break_pack=True)
            with self.assertRaises(ValueError) as ctx:
                cbt.check(mobile, tmp, min_files=1)
        self.assertIn("pack-000.bin", str(ctx.exception))

    def test_an_empty_transfer_is_refused(self):
        """C'est le cas qui a existé pendant un temps : le bundle compilait,
        sans un seul dépôt dedans. « Réussi » ne voulait rien dire."""
        with tempfile.TemporaryDirectory() as d:
            tmp = Path(d)
            mobile = build_bundle(tmp, sources={"a.py": b"x\n"})
            with self.assertRaises(ValueError) as ctx:
                cbt.check(mobile, tmp)  # seuil par défaut
        self.assertIn("maigre", str(ctx.exception))

    def test_a_file_that_differs_from_the_source_is_named(self):
        with tempfile.TemporaryDirectory() as d:
            tmp = Path(d)
            mobile = build_bundle(tmp)
            (tmp / "odoo18.0/odoo/README.md").write_bytes(b"autre chose\n")
            with self.assertRaises(ValueError) as ctx:
                cbt.check(mobile, tmp, min_files=1)
        self.assertIn("README.md", str(ctx.exception))


class TestTheThreshold(unittest.TestCase):
    def test_the_default_threshold_rules_out_an_empty_bundle(self):
        """Le seul dépôt odoo en porte près de 40 000 : mille est un plancher
        qu'un vrai transfert dépasse de deux ordres de grandeur."""
        self.assertGreaterEqual(cbt.MIN_FILES, 1000)

    def test_the_sample_is_deterministic(self):
        """Une graine fixe : deux exécutions lisent les MÊMES fichiers, donc un
        échec est reproductible."""
        self.assertIsInstance(cbt.SEED, int)
        with tempfile.TemporaryDirectory() as d:
            tmp = Path(d)
            mobile = build_bundle(tmp)
            first = cbt.check(mobile, tmp, min_files=1)
            second = cbt.check(mobile, tmp, min_files=1)
        self.assertEqual(first, second)


class TestTheCommandLine(unittest.TestCase):
    def test_it_says_the_counts_and_returns_zero(self):
        import contextlib
        import io

        with tempfile.TemporaryDirectory() as d:
            tmp = Path(d)
            mobile = build_bundle(tmp, sources=SOURCES)
            argv = [
                "check_bundle_transfer.py",
                str(mobile),
                "--workspace",
                str(tmp),
            ]
            buf = io.StringIO()
            with unittest.mock.patch.object(sys, "argv", argv), mock_min(1):
                with contextlib.redirect_stdout(buf):
                    code = cbt.main()
        self.assertEqual(0, code)
        self.assertIn("dépôts", buf.getvalue())

    def test_a_failure_is_one_line_not_a_traceback(self):
        """Le message part dans un journal d'installation : une trace Python y
        serait illisible, et la cause noyée."""
        import contextlib
        import io

        with tempfile.TemporaryDirectory() as d:
            tmp = Path(d)
            argv = ["check_bundle_transfer.py", str(tmp / "nulle-part")]
            buf = io.StringIO()
            with unittest.mock.patch.object(sys, "argv", argv):
                with contextlib.redirect_stdout(buf):
                    code = cbt.main()
        self.assertEqual(1, code)
        self.assertIn("⚠", buf.getvalue())
        self.assertNotIn("Traceback", buf.getvalue())

    def _main(self, mobile, *options):
        import contextlib
        import io

        argv = ["check_bundle_transfer.py", str(mobile), *options]
        buf = io.StringIO()
        with unittest.mock.patch.object(sys, "argv", argv):
            with contextlib.redirect_stdout(buf):
                code = cbt.main()
        return code, buf.getvalue()

    def test_the_default_threshold_refuses_a_small_transfer(self):
        """Sans --min-files, MIN_FILES s'applique : quatre fichiers ne sont
        pas un transfert."""
        with tempfile.TemporaryDirectory() as d:
            code, sortie = self._main(build_bundle(Path(d)))
        self.assertEqual(1, code)
        self.assertIn(f"au moins {cbt.MIN_FILES}", sortie)

    def test_min_files_admits_a_reduced_manifest(self):
        """Un manifeste réduit à quelques dépôts passe sous --min-files 1, et
        chacun de ses fichiers promis reste relu."""
        with tempfile.TemporaryDirectory() as d:
            mobile = build_bundle(Path(d))
            code, sortie = self._main(mobile, "--min-files", "1")
        self.assertEqual(0, code, sortie)
        self.assertIn("1 dépôts, 4 fichiers", sortie)

    def test_min_files_still_refuses_an_empty_transfer(self):
        """Le seuil abaissé à 1 refuse encore un manifest.json vide, ce que
        produit une compilation qui n'a trouvé aucun des dépôts choisis."""
        with tempfile.TemporaryDirectory() as d:
            mobile = build_bundle(Path(d))
            (mobile / "dist" / "repos" / "manifest.json").write_text("[]")
            code, sortie = self._main(mobile, "--min-files", "1")
        self.assertEqual(1, code)
        self.assertIn("transfert trop maigre", sortie)

    def test_min_files_below_one_is_a_usage_error(self):
        """Zéro accepterait un transfert vide : argparse le refuse."""
        import contextlib
        import io

        for valeur in ("0", "-3", "beaucoup"):
            with self.subTest(valeur=valeur):
                with tempfile.TemporaryDirectory() as d:
                    with contextlib.redirect_stderr(io.StringIO()):
                        with self.assertRaises(SystemExit) as fin:
                            self._main(Path(d), "--min-files", valeur)
                self.assertEqual(2, fin.exception.code)


def build_archive_bundle(tmp: Path, sources=None, *, ghost=None, file_count=None):
    """Fabrique un faux bundle en ARCHIVE, et la source qui va avec.

    Disposition du plugin de compilation : un `<slug>.tar.gz` aux membres
    préfixés par « ./ » (`tar -czf … -C <stage> .`) et un index `<slug>
    .index.json` à côté, tous deux désignés par le manifeste (`archive`,
    `indexUrl`). Aucun `<slug>/index.json` : l'index n'est trouvable que par
    `indexUrl`.

    `ghost` : un chemin que l'index promet sans que l'archive le porte.
    `file_count` : le `fileCount` annoncé par le manifeste, absent si None."""
    sources = SOURCES if sources is None else sources
    mobile = tmp / "mobile" / "erplibre_home_mobile"
    repos = mobile / "dist" / "repos"
    repos.mkdir(parents=True)
    slug = "github-com-ERPLibre-odoo"
    stage = tmp / "stage"
    index = [{"path": "odoo", "type": "dir"}]
    for rel, data in sources.items():
        dst = stage / rel
        dst.parent.mkdir(parents=True, exist_ok=True)
        dst.write_bytes(data)
        index.append({"path": rel, "type": "file", "size": len(data)})
    if ghost:
        index.append({"path": ghost, "type": "file", "size": 1})
    (stage / "index.json").write_text(json.dumps(index))
    with tarfile.open(repos / f"{slug}.tar.gz", "w:gz") as tar:
        tar.add(stage, arcname=".")
    (repos / f"{slug}.index.json").write_text(json.dumps(index))
    proj = {
        "url": "https://github.com/ERPLibre/odoo",
        "name": "odoo",
        "path": "odoo18.0/odoo",
        "slug": slug,
        "revision": "18.0",
        "archive": f"repos/{slug}.tar.gz",
        "indexUrl": f"repos/{slug}.index.json",
    }
    if file_count is not None:
        proj["fileCount"] = file_count
    (repos / "manifest.json").write_text(json.dumps([proj]))
    for rel, data in sources.items():
        src = tmp / "odoo18.0/odoo" / rel
        src.parent.mkdir(parents=True, exist_ok=True)
        src.write_bytes(data)
    return mobile


class TestTheArchiveLayout(unittest.TestCase):
    """Un tar.gz par dépôt, désigné par `archive` et `indexUrl`."""

    def test_an_archive_repo_is_counted_as_an_archive(self):
        with tempfile.TemporaryDirectory() as d:
            tmp = Path(d)
            mobile = build_archive_bundle(tmp)
            rep = cbt.check(mobile, tmp, min_files=1)
        self.assertEqual(1, rep["archives"])
        self.assertEqual(0, rep["packs"])
        self.assertEqual(len(SOURCES), rep["files"])

    def test_the_index_is_found_through_index_url(self):
        """L'index d'une archive est le fichier voisin que nomme `indexUrl`,
        relatif à dist/ : le chercher sous `<slug>/index.json` ne trouve
        rien et déclare absent un transfert complet."""
        with tempfile.TemporaryDirectory() as d:
            tmp = Path(d)
            mobile = build_archive_bundle(tmp)
            repos = mobile / "dist" / "repos"
            proj = json.loads((repos / "manifest.json").read_text())[0]
            got = cbt.index_path(repos, proj)
            self.assertEqual(repos / "github-com-ERPLibre-odoo.index.json", got)

    def test_dot_slash_members_are_read_back_and_compared(self):
        """L'index porte le chemin nu, l'archive le membre « ./chemin » :
        sans la correspondance, aucun fichier promis n'est trouvé."""
        with tempfile.TemporaryDirectory() as d:
            tmp = Path(d)
            mobile = build_archive_bundle(tmp)
            rep = cbt.check(mobile, tmp, min_files=1)
        self.assertEqual(len(SOURCES), rep["checked"])
        self.assertEqual(len(SOURCES), rep["compared"])
        self.assertEqual(len(SOURCES), rep["present"])

    def test_a_promised_file_missing_from_the_archive_is_named(self):
        """La présence se prouve pour CHAQUE fichier promis, et non pour le
        seul échantillon : un fichier que l'échantillon ne tire pas est
        refusé quand même."""
        with tempfile.TemporaryDirectory() as d:
            tmp = Path(d)
            mobile = build_archive_bundle(tmp, ghost="odoo/fantome.py")
            with unittest.mock.patch.object(cbt, "SAMPLE", 0):
                with self.assertRaises(FileNotFoundError) as ctx:
                    cbt.check(mobile, tmp, min_files=1)
        self.assertIn("odoo/fantome.py", str(ctx.exception))


class TestTheAnnouncedFileCount(unittest.TestCase):
    def test_a_file_count_that_differs_from_the_index_is_refused(self):
        """Un index plus court que le compte du manifeste est un transfert
        tronqué que rien d'autre ne signale."""
        with tempfile.TemporaryDirectory() as d:
            tmp = Path(d)
            mobile = build_archive_bundle(tmp, file_count=len(SOURCES) + 1)
            with self.assertRaises(ValueError) as ctx:
                cbt.check(mobile, tmp, min_files=1)
        message = str(ctx.exception)
        self.assertIn("github-com-ERPLibre-odoo", message)
        self.assertIn(str(len(SOURCES) + 1), message)
        self.assertIn(str(len(SOURCES)), message)

    def test_a_matching_file_count_is_accepted(self):
        with tempfile.TemporaryDirectory() as d:
            tmp = Path(d)
            mobile = build_archive_bundle(tmp, file_count=len(SOURCES))
            rep = cbt.check(mobile, tmp, min_files=1)
        self.assertEqual(len(SOURCES), rep["files"])


class TestARepoWithoutContainer(unittest.TestCase):
    def test_a_repo_with_neither_archive_nor_pack_names_the_pack(self):
        """Le refus ne dépend pas de l'échantillon : un dépôt sans conteneur
        que le tirage ne touche pas est refusé quand même, et le message
        nomme la tranche ATTENDUE plutôt qu'un motif."""
        with tempfile.TemporaryDirectory() as d:
            tmp = Path(d)
            mobile = build_bundle(tmp, drop_pack=True)
            repo_dir = mobile / "dist/repos/github-com-ERPLibre-odoo"
            index = json.loads((repo_dir / "index.json").read_text())
            for entry in index:
                if entry["type"] == "file":
                    entry["chunk"] = 2
            (repo_dir / "index.json").write_text(json.dumps(index))
            with unittest.mock.patch.object(cbt, "SAMPLE", 0):
                with self.assertRaises(FileNotFoundError) as ctx:
                    cbt.check(mobile, tmp, min_files=1)
        message = str(ctx.exception)
        self.assertIn("github-com-ERPLibre-odoo", message)
        self.assertIn("pack-002.bin", message)


REPO = Path(__file__).resolve().parent.parent
MOBILE = REPO / "mobile" / "erplibre_home_mobile"
# Le plafond d'entrees d'un ZIP, et donc d'un APK.
ZIP_ENTRY_LIMIT = 65535


class TestLeScriptDeConstruction(unittest.TestCase):
    """`mobile/compile_and_run.sh` et l'APK de demonstration.

    Une reconstruction ordinaire remplace l'APK qui tolere le HTTP en clair,
    en silence : la passerelle en Wi-Fi retombe alors sur « Cleartext HTTP
    traffic not permitted », un refus d'Android qu'aucun reglage de
    l'application ne leve.
    """

    def _source(self):
        chemin = (
            pathlib.Path(__file__).resolve().parents[1]
            / "mobile"
            / "compile_and_run.sh"
        )
        return chemin.read_text(encoding="utf-8")

    def test_loption_existe_et_porte_le_drapeau_gradle(self):
        source = self._source()
        self.assertIn("--lan-cleartext", source)
        self.assertIn("-PlanCleartext", source)

    def test_sans_loption_la_construction_reste_lordinaire(self):
        """L'APK de demonstration affaiblit la protection : il ne doit pas
        devenir le defaut par inadvertance."""
        source = self._source()
        self.assertIn("npx cap run android", source)
        avant = source.index("-PlanCleartext")
        self.assertIn("LAN_CLEARTEXT", source[:avant])

    def test_un_argument_inconnu_est_refuse(self):
        """Une faute de frappe sur l'option produirait sinon un APK ordinaire
        en croyant avoir demande l'autre."""
        source = self._source()
        self.assertIn("argument inconnu", source)

    def test_le_menu_todo_sait_la_demander(self):
        """Le chemin reel passe par « TODO › Execute › Run » : une option que
        seule la ligne de commande connait n'existe pas pour qui lance la
        compilation depuis le menu."""
        todo = (
            pathlib.Path(__file__).resolve().parents[1] / "script" / "todo" / "todo.py"
        ).read_text(encoding="utf-8")
        self.assertIn("--lan-cleartext", todo)
        self.assertIn("mobile_lan_cleartext_ask", todo)

    def test_la_question_du_menu_a_ses_deux_langues(self):
        from script.todo.todo_i18n import TRANSLATIONS

        for cle in (
            "mobile_lan_cleartext_ask",
            "mobile_lan_cleartext_warning",
        ):
            self.assertIn(cle, TRANSLATIONS, cle)
            for langue in ("fr", "en"):
                self.assertTrue(TRANSLATIONS[cle][langue].strip(), cle)

    def test_loption_annonce_ce_quelle_coute(self):
        source = self._source()
        self.assertIn("en clair", source)

    # MOBILE_APP_DIR : le script construit le dépôt que la variable nomme.
    # Ces tests lancent le VRAI script, avec `bash`, dans une racine ERPLibre
    # temporaire. Le premier répertoire du PATH porte un faux `npm` qui note
    # « $PWD $* » dans un fichier et sort en 1 sur `run` : le script s'arrête
    # donc sur `npm run build || exit 1`, avant tout réseau, Gradle ou adb.
    FAUX_NPM = (
        "#!/bin/sh\n"
        'echo "$PWD $*" >> "$FAUX_NPM_JOURNAL"\n'
        'if [ "$1" = "run" ]; then exit 1; fi\n'
        "exit 0\n"
    )

    # Le script de l'application que la garde des outils hôtes interroge.
    # Celui des tests répond par `--print-path` un chemin qui n'existe pas :
    # l'outil manque toujours.
    SCRIPT_OUTILS = "android/tools/build-host-protoc.sh"
    FAUX_SCRIPT_OUTILS = (
        "#!/bin/sh\n"
        '[ "$1" = "--print-path" ] || exit 2\n'
        'echo "$PWD/cache-absent/${2:-protoc}"\n'
    )

    def _lancer(self, mobile_app_dir=None, creer=(), outils_requis=()):
        """Lance le script dans une racine temporaire.

        `creer` liste les répertoires à créer sous la racine, `outils_requis`
        ceux, parmi eux, dont l'application exige un outil hôte absent. Rend
        la racine, le résultat de `subprocess.run` et les lignes du journal
        du faux npm. Sans `mobile_app_dir`, la variable est retirée de
        l'environnement.
        """
        racine = Path(tempfile.mkdtemp()).resolve()
        self.addCleanup(shutil.rmtree, racine, True)
        for chemin in creer:
            (racine / chemin).mkdir(parents=True)
        for chemin in outils_requis:
            script_outils = racine / chemin / self.SCRIPT_OUTILS
            script_outils.parent.mkdir(parents=True)
            script_outils.write_text(self.FAUX_SCRIPT_OUTILS, encoding="utf-8")
        # Les bibliothèques que compile_and_run.sh source depuis la racine.
        source = Path(__file__).resolve().parents[1]
        for lib in [
            source / "script/install/lib_non_interactive.sh",
            *sorted((source / "script/mobile").glob("lib_*.sh")),
        ]:
            cible = racine / lib.relative_to(source)
            cible.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy(lib, cible)
        outils = racine / "outils"
        outils.mkdir()
        npm = outils / "npm"
        npm.write_text(self.FAUX_NPM, encoding="utf-8")
        npm.chmod(0o755)
        journal = racine / "npm.journal"
        env = dict(os.environ)
        env.pop("MOBILE_APP_DIR", None)
        env["PATH"] = f"{outils}{os.pathsep}{env.get('PATH', '')}"
        env["FAUX_NPM_JOURNAL"] = str(journal)
        # La racine temporaire n'est dans aucun dépôt git : la recherche de
        # git s'arrête à son parent, quel que soit TMPDIR.
        env["GIT_CEILING_DIRECTORIES"] = str(racine.parent)
        if mobile_app_dir is not None:
            env["MOBILE_APP_DIR"] = mobile_app_dir.format(racine=racine)
        script = Path(__file__).resolve().parents[1] / "mobile" / "compile_and_run.sh"
        resultat = subprocess.run(
            ["bash", str(script)],
            cwd=racine,
            env=env,
            stdin=subprocess.DEVNULL,
            capture_output=True,
            text=True,
            timeout=60,
        )
        lignes = (
            journal.read_text(encoding="utf-8").splitlines() if journal.exists() else []
        )
        return racine, resultat, lignes

    def test_mobile_app_dir_choisit_le_depot_construit(self):
        racine, resultat, lignes = self._lancer("{racine}/app", creer=("app",))
        self.assertEqual(1, resultat.returncode, resultat.stdout + resultat.stderr)
        self.assertTrue(lignes)
        for ligne in lignes:
            self.assertTrue(ligne.startswith(f"{racine}/app "), ligne)
        premiere = resultat.stdout.splitlines()[0]
        self.assertEqual(f"Application : {racine}/app (hors git)", premiere)

    def test_sans_mobile_app_dir_le_depot_par_defaut(self):
        defaut = "mobile/erplibre_home_mobile"
        racine, resultat, lignes = self._lancer(creer=(defaut,))
        self.assertEqual(1, resultat.returncode, resultat.stdout + resultat.stderr)
        self.assertTrue(lignes)
        for ligne in lignes:
            self.assertTrue(ligne.startswith(f"{racine}/{defaut} "), ligne)
        self.assertEqual(
            f"Application : {racine}/{defaut} (hors git)",
            resultat.stdout.splitlines()[0],
        )

    def test_la_garde_des_outils_hotes_verifie_le_depot_choisi(self):
        """La garde interroge l'application que MOBILE_APP_DIR nomme, pas le
        dépôt par défaut : un outil absent de l'une arrête avant npm, un
        outil absent de l'autre ne change rien."""
        defaut = "mobile/erplibre_home_mobile"
        racine, resultat, lignes = self._lancer(
            "{racine}/app", creer=("app", defaut), outils_requis=("app",)
        )
        sortie = resultat.stdout + resultat.stderr
        self.assertEqual(1, resultat.returncode, sortie)
        self.assertEqual([], lignes)
        self.assertIn("cache-absent/", sortie)
        self.assertIn(f"{racine}/app/{self.SCRIPT_OUTILS}", sortie)

        racine, resultat, lignes = self._lancer(
            "{racine}/app", creer=("app", defaut), outils_requis=(defaut,)
        )
        sortie = resultat.stdout + resultat.stderr
        self.assertNotIn("cache-absent", sortie)
        self.assertTrue(lignes, sortie)
        for ligne in lignes:
            self.assertTrue(ligne.startswith(f"{racine}/app "), ligne)

    def test_un_mobile_app_dir_absent_est_refuse(self):
        racine, resultat, lignes = self._lancer("{racine}/absent")
        self.assertEqual(1, resultat.returncode)
        self.assertEqual([], lignes)
        sortie = resultat.stdout + resultat.stderr
        self.assertIn("MOBILE_APP_DIR", sortie)
        self.assertIn(f"{racine}/absent", sortie)


class TestTheRealBundle(unittest.TestCase):
    """Le VRAI transfert, quand le dépôt mobile est installé et compilé.

    C'est ici que ces tests DÉCLARENT leur dépendance : sans
    mobile/erplibre_home_mobile, ils se disent ignorés plutôt que de passer en
    silence — un test vert sans son dépôt ne prouve rien. Le lanceur
    (script/test/run_unit_test.sh) annonce la même dépendance avant de
    commencer.

    Ce qu'ils gardent : qu'une compilation réelle range les sources dans des
    CONTENEURS — archives tar.gz ou tranches pack, les deux dispositions
    conviennent. Un retour au fichier-par-source ferait revenir la limite du
    ZIP — 123 678 entrées pour un plafond de 65 535, silencieusement, jusqu'à
    l'APK. C'est le nombre d'entrées qui compte, pas la forme du conteneur.
    """

    @classmethod
    def setUpClass(cls):
        if not MOBILE.is_dir():
            # Pas de « relative_to » : il lève quand le chemin sort du
            # dépôt, et une erreur n'est pas un « ignoré ».
            raise unittest.SkipTest(
                "mobile/erplibre_home_mobile absent : ./mobile/install_mobile_dev.sh"
            )
        cls.repos = MOBILE / "dist" / "repos"
        manifeste = cls.repos / "manifest.json"
        if not manifeste.is_file():
            raise unittest.SkipTest(
                "dépôt mobile présent mais pas compilé :"
                " ./mobile/compile_and_run.sh (ou npm run build)"
            )
        # Manifeste PRÉSENT mais VIDE : l'application a été compilée sans le
        # transfert des dépôts. C'est un choix légitime, pas une régression —
        # et le distinguer importe : un manifeste à zéro entrée et aucun
        # pack font échouer ces tests sur « aucun dépôt à vérifier », ce qui
        # se lit comme une panne du transfert.
        try:
            entrees = json.loads(manifeste.read_text())
        except (OSError, ValueError) as exc:
            raise unittest.SkipTest(f"manifeste illisible : {exc}")
        if not entrees:
            raise unittest.SkipTest(
                "compilé SANS les dépôts (manifeste vide) :"
                " relancer ./mobile/compile_and_run.sh pour les inclure"
            )
        # Manifeste PLEIN mais index MANQUANTS : un transfert interrompu, ou
        # un build qui a écrit le manifeste avant les paquets. Rapporter
        # « index.json absent » en ERREUR se lit comme une régression du
        # transfert alors que rien n'est encore transféré. Un état incomplet
        # s'IGNORE ; seule une incohérence entre ce qui est là et le dépôt
        # doit échouer.
        # L'index se cherche par la MÊME résolution que le vérificateur : la
        # chercher ici en dur, sous `<slug>/index.json`, faisait sauter ces
        # tests sur toute compilation en archives — ils regardaient ailleurs au
        # lieu de vérifier.
        for entree in entrees:
            if not isinstance(entree, dict):
                continue
            try:
                cbt.index_path(cls.repos, entree)
            except (OSError, KeyError) as exc:
                raise unittest.SkipTest(
                    f"paquet incomplet ({exc}) : relancer ./mobile/compile_and_run.sh"
                )

    def test_the_transfer_is_coherent(self):
        rep = cbt.check(MOBILE, REPO)
        self.assertGreater(rep["repos"], 1)
        self.assertGreater(rep["files"], cbt.MIN_FILES)
        # Peu importe la disposition : ce qui doit être vrai, c'est que les
        # sources soient dans des conteneurs et non une entrée ZIP chacune.
        self.assertGreater(rep["packs"] + rep["archives"], 0)

    def test_a_sample_matches_the_source(self):
        """La seule vérification qui prouve un transfert FIDÈLE."""
        rep = cbt.check(MOBILE, REPO)
        self.assertGreater(rep["compared"], 0)

    def test_the_apk_stays_under_the_zip_entry_limit(self):
        """Le garde-fou de la limite du ZIP, énoncé comme l'invariant qu'il est.

        Ce test exigeait un champ « chunk » sur chaque fichier, c'est-à-dire la
        disposition en packs. Il échouait donc sur une compilation en archives
        alors que la limite y est tenue — il testait la FORME au lieu de ce qui
        importe : combien d'entrées le ZIP de l'APK va porter. Un fichier par
        source en réclamerait 124 350 pour un plafond de 65 535."""
        man = json.loads((self.repos / "manifest.json").read_text())
        entries_in_apk = 0
        files = 0
        for proj in man:
            index = cbt.index_path(self.repos, proj)
            listing = json.loads(index.read_text())
            files += len([e for e in listing if e.get("type") == "file"])
            entries_in_apk += 1  # l'index lui-même
            if cbt.archive_path(self.repos, proj) is not None:
                entries_in_apk += 1  # une archive
                continue
            entries_in_apk += len(list((self.repos / proj["slug"]).glob("pack-*.bin")))
        self.assertGreater(files, cbt.MIN_FILES, "aucun dépôt à vérifier")
        self.assertLess(
            entries_in_apk,
            ZIP_ENTRY_LIMIT,
            f"{entries_in_apk} entrées dans l'APK pour {files} fichiers",
        )
        # Et pas seulement « sous la limite » : l'écart doit rester d'un ordre
        # de grandeur, sans quoi le prochain dépôt ajouté la ferait sauter.
        self.assertLess(entries_in_apk, files // 10)

    def test_no_bundled_test_file_lingers_as_a_source(self):
        """Effet de bord mesuré, et il compte : empaquetés, les 1 599 fichiers
        de test des dépôts Odoo ne sont plus ramassés par vitest — 1 423
        fichiers de test ramenés à 75, 35 s ramenées à 3 s."""
        stray = list(self.repos.glob("*/**/*.test.ts"))
        self.assertEqual([], stray)


import contextlib as _contextlib  # noqa: E402
import unittest.mock  # noqa: E402


@_contextlib.contextmanager
def mock_min(value):
    """Abaisse le plancher le temps d'un test de ligne de commande."""
    old = cbt.MIN_FILES
    cbt.MIN_FILES = value
    try:
        yield
    finally:
        cbt.MIN_FILES = old


if __name__ == "__main__":
    unittest.main()
