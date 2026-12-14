#!/usr/bin/env python3
# © 2026 TechnoLibre (http://www.technolibre.ca)
# License AGPL-3.0 or later (http://www.gnu.org/licenses/agpl)

"""Le protoc hôte de l'application mobile : script/mobile/lib_host_protoc.sh.

La bibliothèque ne calcule rien : elle demande au script de l'application,
android/tools/build-host-protoc.sh, le chemin du protoc requis
(`--print-path`), puis le fait construire. Ici ce script est un faux, posé
dans une application inventée : FAUX_CHEMIN est ce que rend `--print-path`,
FAUX_ECHEC le fait échouer, et chaque construction est notée dans un
journal. Rien n'est cloné ni compilé.

el_host_protoc_ready garde compile_and_run.sh : Entrée seule vaut non ; sans
terminal ou sous EL_NON_INTERACTIVE=1, rien n'est construit et la commande
est donnée. el_host_protoc_install est l'étape d'installation : elle
construit sans question.
"""

import os
import select
import subprocess
import tempfile
import unittest
from pathlib import Path

RACINE = Path(__file__).resolve().parent.parent
PREAMBULE = (
    ". ./script/install/lib_non_interactive.sh;"
    " . ./script/mobile/lib_host_protoc.sh;"
)

FAUX_SCRIPT = """#!/usr/bin/env bash
# Faux build-host-protoc.sh : connaît --print-path.
if [[ "${1:-}" == "--print-path" ]]; then
  [[ -n "${FAUX_ECHEC:-}" ]] && { echo "version illisible" >&2; exit 1; }
  [[ -n "${FAUX_CHEMIN:-}" ]] && echo "${FAUX_CHEMIN}"
  exit 0
fi
echo construit >> "${FAUX_JOURNAL}"
exit "${FAUX_CODE:-0}"
"""

ANCIEN_SCRIPT = """#!/usr/bin/env bash
# Faux script d'avant le cache partagé : construit dès qu'on le lance.
echo construit >> "${FAUX_JOURNAL}"
"""


class Base(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.tmp = Path(tmp.name)
        self.app = self.tmp / "app"
        self.outils = self.app / "android" / "tools"
        self.outils.mkdir(parents=True)
        self.journal = self.tmp / "journal"
        self.ecrire_script(FAUX_SCRIPT)
        self.protoc = self.tmp / "cache" / "protoc-36.2" / "bin" / "protoc"

    def ecrire_script(self, texte):
        script = self.outils / "build-host-protoc.sh"
        script.write_text(texte, encoding="utf-8")
        script.chmod(0o755)

    def poser_protoc(self):
        self.protoc.parent.mkdir(parents=True)
        self.protoc.write_text("#!/bin/sh\n", encoding="utf-8")
        self.protoc.chmod(0o755)

    def env(self, **extra):
        env = {
            k: v
            for k, v in os.environ.items()
            if k not in ("BUNDLE_SKIP_WHISPER", "EL_NON_INTERACTIVE")
        }
        env["FAUX_JOURNAL"] = str(self.journal)
        env["FAUX_CHEMIN"] = str(self.protoc)
        env.update(extra)
        return env

    def constructions(self):
        if not self.journal.exists():
            return 0
        return len(self.journal.read_text(encoding="utf-8").splitlines())

    def sans_terminal(self, fonction, **extra):
        return subprocess.run(
            ["bash", "-c", f"{PREAMBULE} {fonction} {self.app}"],
            cwd=RACINE,
            env=self.env(**extra),
            input="o\n",
            capture_output=True,
            text=True,
            check=False,
        )

    def au_terminal(self, reponse, **extra):
        """Lance la garde sur un pseudo-terminal et y tape `reponse`."""
        maitre, esclave = os.openpty()
        proc = subprocess.Popen(
            ["bash", "-c", f"{PREAMBULE} el_host_protoc_ready {self.app}"],
            cwd=RACINE,
            env=self.env(**extra),
            stdin=esclave,
            stdout=esclave,
            stderr=esclave,
        )
        os.close(esclave)
        os.write(maitre, (reponse + "\n").encode())
        code = proc.wait(timeout=10)
        lu = b""
        while select.select([maitre], [], [], 0.2)[0]:
            try:
                morceau = os.read(maitre, 4096)
            except OSError:
                break
            if not morceau:
                break
            lu += morceau
        os.close(maitre)
        return code, lu.decode(errors="replace")


class TestGarde(Base):
    def test_skip_whisper_checks_nothing(self):
        proc = self.sans_terminal(
            "el_host_protoc_ready", BUNDLE_SKIP_WHISPER="1", FAUX_ECHEC="1"
        )
        self.assertEqual(0, proc.returncode, proc.stdout + proc.stderr)
        self.assertEqual(0, self.constructions())

    def test_no_app_script_passes(self):
        (self.outils / "build-host-protoc.sh").unlink()
        proc = self.sans_terminal("el_host_protoc_ready")
        self.assertEqual(0, proc.returncode, proc.stdout)

    def test_script_without_print_path_is_never_run(self):
        self.ecrire_script(ANCIEN_SCRIPT)
        proc = self.sans_terminal("el_host_protoc_ready")
        self.assertEqual(0, proc.returncode, proc.stdout)
        self.assertEqual(0, self.constructions())

    def test_no_protoc_required_passes(self):
        proc = self.sans_terminal("el_host_protoc_ready", FAUX_CHEMIN="")
        self.assertEqual(0, proc.returncode, proc.stdout)
        self.assertEqual("", proc.stdout)

    def test_present_protoc_passes_silently(self):
        self.poser_protoc()
        proc = self.sans_terminal("el_host_protoc_ready")
        self.assertEqual(0, proc.returncode, proc.stdout)
        self.assertEqual("", proc.stdout)
        self.assertEqual(0, self.constructions())

    def test_print_path_failure_stops(self):
        proc = self.sans_terminal("el_host_protoc_ready", FAUX_ECHEC="1")
        self.assertEqual(1, proc.returncode)
        self.assertIn("version illisible", proc.stderr)

    def test_missing_without_terminal_gives_command_builds_nothing(self):
        proc = self.sans_terminal("el_host_protoc_ready")
        self.assertEqual(1, proc.returncode)
        self.assertEqual(0, self.constructions())
        self.assertIn(str(self.protoc), proc.stdout)
        self.assertIn(
            str(self.outils / "build-host-protoc.sh"), proc.stdout
        )
        self.assertIn("BUNDLE_SKIP_WHISPER=1", proc.stdout)

    def test_missing_non_interactive_asks_nothing(self):
        code, sortie = self.au_terminal("o", EL_NON_INTERACTIVE="1")
        self.assertEqual(1, code, sortie)
        self.assertEqual(0, self.constructions())
        self.assertNotIn("[o/N]", sortie)

    def test_yes_builds(self):
        for reponse in ("o", "oui", "y", "YES"):
            with self.subTest(reponse=reponse):
                self.journal.unlink(missing_ok=True)
                code, sortie = self.au_terminal(reponse)
                self.assertEqual(0, code, sortie)
                self.assertIn("[o/N]", sortie)
                self.assertEqual(1, self.constructions())

    def test_failed_build_stops(self):
        code, sortie = self.au_terminal("o", FAUX_CODE="1")
        self.assertEqual(1, code, sortie)
        self.assertEqual(1, self.constructions())

    def test_enter_or_no_stops_without_building(self):
        for reponse in ("", "n", "non"):
            with self.subTest(reponse=reponse):
                code, sortie = self.au_terminal(reponse)
                self.assertEqual(1, code, sortie)
                self.assertEqual(0, self.constructions())
                self.assertIn("BUNDLE_SKIP_WHISPER=1", sortie)


class TestInstallation(Base):
    def test_missing_is_built_without_question(self):
        proc = self.sans_terminal("el_host_protoc_install")
        self.assertEqual(0, proc.returncode, proc.stdout)
        self.assertEqual(1, self.constructions())

    def test_build_failure_is_returned(self):
        proc = self.sans_terminal("el_host_protoc_install", FAUX_CODE="1")
        self.assertEqual(1, proc.returncode, proc.stdout)

    def test_present_or_not_required_builds_nothing(self):
        self.poser_protoc()
        for extra in ({}, {"FAUX_CHEMIN": ""}):
            with self.subTest(extra=extra):
                proc = self.sans_terminal("el_host_protoc_install", **extra)
                self.assertEqual(0, proc.returncode, proc.stdout)
                self.assertEqual(0, self.constructions())

    def test_old_or_absent_app_script_builds_nothing(self):
        self.ecrire_script(ANCIEN_SCRIPT)
        proc = self.sans_terminal("el_host_protoc_install")
        self.assertEqual(0, proc.returncode, proc.stdout)
        self.assertEqual(0, self.constructions())
        (self.outils / "build-host-protoc.sh").unlink()
        proc = self.sans_terminal("el_host_protoc_install")
        self.assertEqual(0, proc.returncode, proc.stdout)


class TestBranchements(unittest.TestCase):
    """compile_and_run.sh garde AVANT le bundle web ; l'installation mobile
    construit après avoir cloné l'application."""

    def test_build_scripts_guard_before_npm(self):
        """La garde vérifie l'application que le script choisit (APP_DIR,
        que compile_and_run.sh tire de MOBILE_APP_DIR), avant d'y entrer et
        avant npm."""
        for script in ("compile_and_run.sh", "compile_and_run_livereload.sh"):
            with self.subTest(script=script):
                texte = (RACINE / "mobile" / script).read_text(encoding="utf-8")
                self.assertNotIn("el_host_protoc_ready ./mobile/", texte)
                garde = texte.index('el_host_protoc_ready "${APP_DIR}" || exit 1')
                self.assertLess(texte.index("APP_DIR="), garde)
                self.assertLess(
                    texte.index(". ./script/mobile/lib_host_protoc.sh"), garde
                )
                self.assertLess(
                    texte.index(". ./script/install/lib_non_interactive.sh"),
                    garde,
                )
                self.assertLess(garde, texte.index('cd "${APP_DIR}"'))
                self.assertLess(garde, texte.index("npm install"))

    def test_install_builds_after_cloning_the_app(self):
        texte = (RACINE / "mobile/install_mobile_dev.sh").read_text(
            encoding="utf-8"
        )
        clone = texte.index("update_manifest_local_mobile.sh")
        self.assertLess(
            clone, texte.index("el_host_protoc_install ./mobile/erplibre_home_mobile")
        )


if __name__ == "__main__":
    unittest.main()
