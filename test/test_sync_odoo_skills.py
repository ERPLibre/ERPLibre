#!/usr/bin/env python3
# © 2026 TechnoLibre (http://www.technolibre.ca)
# License AGPL-3.0 or later (http://www.gnu.org/licenses/agpl)
"""script/claude/sync_odoo_skills.sh et odoo_skills_encart.py : les skills
d'Odoo s'installent localement, jamais versionnées, avec les seuls ajouts
d'ERPLibre.

Chaque test pose un faux checkout ERPLibre, dépôt git au .gitignore vide (le
script, son outil et conf/odoo_skills copiés), et un faux dépôt amont en
file://, dont les skills sont inventées. Rien ne touche au réseau, à la
configuration git de l'utilisateur ni au vrai .claude/skills.

Ce que ces tests gardent :

- l'installation pose le commit noté, sans retirer ni réécrire une ligne
  d'Odoo : l'encart après le frontmatter, la phrase de portée au bout de la
  description, un marqueur du commit ; un ERPLIBRE.md, même modifié et non
  commité, survit ; le texte installé est ignoré par .git/info/exclude ;
- le mode par défaut réinstalle toujours ; --if-needed et --hook ne touchent
  pas au réseau quand tout est à jour, et réinstallent quand le commit noté
  change ou qu'un SKILL.md manque ;
- --hook rend toujours 0 et ne parle qu'en JSON d'une ligne : il dit
  l'installation, ou l'échec avec sa cause et la commande à relancer ;
- un échec (skill absente en amont, SKILL.md refusé, UPSTREAM mal formé,
  verrou tenu) laisse la copie installée telle quelle ; une installation
  interrompue ne perd pas d'ERPLIBRE.md et se refait à la suivante ;
- --status dit, sans réseau, une skill manquante ou d'un autre commit
  (code 1) et un renvoi d'ERPLIBRE.md sans cible (code 3) ;
- --check n'écrit qu'un fichier, le diff complet, dans le cache ; l'écran
  en porte le résumé et les renvois sans cible chez la cible ;
  --upgrade note le nouveau commit, la branche d'un --ref, la date, retire
  un fichier supprimé en amont et n'installe pas une skill nouvelle ; --ref
  refuse un SHA abrégé ;
- l'outil d'encart complète une description en bloc ou simple, et refuse
  toute forme qu'il placerait mal, ou un SKILL.md déjà complété ;
- le vrai .gitignore exclut le texte d'Odoo et garde les ERPLIBRE.md, le
  hook SessionStart de .claude/settings.json lance l'installation, et la
  Provenance du README nomme le commit d'UPSTREAM.
"""

import importlib.util
import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path

RACINE = Path(__file__).resolve().parents[1]
# Lancé seul (« python3 test/test_sync_odoo_skills.py »), le module trouve
# script.todo comme sous le lanceur.
if str(RACINE) not in sys.path:
    sys.path.insert(0, str(RACINE))
SCRIPT = RACINE / "script/claude/sync_odoo_skills.sh"
OUTIL = RACINE / "script/claude/odoo_skills_encart.py"
RENVOIS = RACINE / "script/claude/odoo_skills_renvois.py"
CONF = RACINE / "conf/odoo_skills"
SKILLS = [
    "odoo-guidelines",
    "odoo-web-guidelines",
    "odoo-review",
    "odoo-security",
    "odoo-git",
]
IDENTITE = ["-c", "user.name=Test", "-c", "user.email=test@example.invalid"]
# La configuration git de l'utilisateur (signature, hooks, exclusions) ne
# doit rien changer aux tests.
ENV_GIT = dict(
    os.environ, GIT_CONFIG_NOSYSTEM="1", GIT_CONFIG_GLOBAL=os.devnull
)


def git(depot, *args):
    return subprocess.run(
        ["git", "-C", str(depot), *IDENTITE, *args],
        check=True,
        capture_output=True,
        text=True,
        env=ENV_GIT,
    ).stdout.strip()


def skill_md(nom, phrase="Use when testing."):
    return (
        "---\n"
        f"name: {nom}\n"
        "description: >-\n"
        f"  Invented rules for {nom}, written for this test.\n"
        f"  {phrase}\n"
        "license: invented\n"
        "---\n"
        "\n"
        f"# {nom}\n"
        "\n"
        "Body line one.\n"
    )


def charger_outil(chemin=OUTIL):
    spec = importlib.util.spec_from_file_location(chemin.stem, chemin)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


@unittest.skipUnless(shutil.which("git"), "git absent")
class Installation(unittest.TestCase):
    def setUp(self):
        dossier = tempfile.TemporaryDirectory()
        self.addCleanup(dossier.cleanup)
        self.tmp = Path(dossier.name)
        self.env = dict(
            ENV_GIT,
            HOME=str(self.tmp),
            XDG_CACHE_HOME=str(self.tmp / "cache"),
            ODOO_SKILLS_DELAI_VERROU="2",
        )
        self.amont = self.tmp / "odoo"
        git(self.tmp, "init", "-q", "-b", "20.0", str(self.amont))
        git(self.amont, "config", "uploadpack.allowFilter", "true")
        git(self.amont, "config", "uploadpack.allowAnySHA1InWant", "true")
        for nom in SKILLS:
            self.ecrire(f"skills/{nom}/SKILL.md", skill_md(nom))
        self.ecrire("skills/odoo-guidelines/guidelines/orm.md", "ORM rules.\n")
        self.ecrire("skills/README.md", "Invented upstream readme.\n")
        self.c1 = self.commit("premier")

        self.depot = self.tmp / "erplibre"
        git(self.tmp, "init", "-q", str(self.depot))
        (self.depot / "script/claude").mkdir(parents=True)
        shutil.copy(SCRIPT, self.depot / "script/claude/")
        shutil.copy(OUTIL, self.depot / "script/claude/")
        shutil.copy(RENVOIS, self.depot / "script/claude/")
        (self.depot / "conf/odoo_skills").mkdir(parents=True)
        for nom in ("encart.md", "portee.tsv"):
            shutil.copy(CONF / nom, self.depot / "conf/odoo_skills/")
        self.noter(self.c1)
        self.erplibre_md = self.depot / ".claude/skills/odoo-git/ERPLIBRE.md"
        self.erplibre_md.parent.mkdir(parents=True)
        self.erplibre_md.write_text("ERPLibre override, edited locally.\n")

    def ecrire(self, chemin, texte):
        cible = self.amont / chemin
        cible.parent.mkdir(parents=True, exist_ok=True)
        cible.write_text(texte)

    def commit(self, message):
        git(self.amont, "add", "-A")
        git(self.amont, "commit", "-q", "-m", message)
        return git(self.amont, "rev-parse", "HEAD")

    def noter(self, commit, depot=None, branche="20.0"):
        (self.depot / "conf/odoo_skills/UPSTREAM").write_text(
            f"repository=file://{depot or self.amont}\n"
            f"branch={branche}\n"
            f"commit={commit}\n"
            "date=2026-01-01\n"
        )

    def lancer(self, *args, env=None):
        return subprocess.run(
            [
                "bash",
                str(self.depot / "script/claude/sync_odoo_skills.sh"),
                *args,
            ],
            capture_output=True,
            text=True,
            env=env or self.env,
            timeout=120,
        )

    def installe(self, nom):
        return self.depot / ".claude/skills" / nom

    def marqueurs(self):
        return {
            nom: (self.installe(nom) / ".erplibre_commit").read_text().strip()
            for nom in SKILLS
            if (self.installe(nom) / ".erplibre_commit").exists()
        }

    def diff_complet(self, fait):
        """Le diff complet qu'un --check a écrit, trouvé comme TODO le
        trouve."""
        from script.todo.todo import TODO

        chemin = TODO._diff_complet_odoo_skills(fait.stdout.splitlines())
        self.assertIsNotNone(chemin, fait.stdout)
        chemin = Path(chemin)
        self.assertEqual(chemin.parent, self.tmp / "cache/erplibre")
        self.assertIn(f"Le lire : less {chemin}", fait.stdout)
        return chemin

    def upstream(self):
        return (self.depot / "conf/odoo_skills/UPSTREAM").read_text()

    def hook(self):
        fait = self.lancer("--hook")
        self.assertEqual(fait.returncode, 0, fait.stderr)
        self.assertEqual(len(fait.stdout.splitlines()), 1, fait.stdout)
        return json.loads(fait.stdout)["systemMessage"]

    def test_installe_le_commit_note_avec_les_seuls_ajouts_erplibre(self):
        fait = self.lancer()
        self.assertEqual(fait.returncode, 0, fait.stderr)
        for nom in SKILLS:
            texte = (self.installe(nom) / "SKILL.md").read_text()
            # Chaque ligne d'Odoo est là, dans l'ordre.
            lignes = texte.split("\n")
            position = 0
            for ligne in skill_md(nom).split("\n"):
                if ligne:
                    position = lignes.index(ligne, position) + 1
            self.assertIn("> **ERPLibre:** read [ERPLIBRE.md]", texte)
            self.assertIn(self.c1, texte)
            self.assertNotIn("{commit}", texte)
        self.assertEqual(self.marqueurs(), dict.fromkeys(SKILLS, self.c1))
        git_md = (self.installe("odoo-git") / "SKILL.md").read_text()
        self.assertIn("  Use when testing.\n  In ERPLibre, only where", git_md)
        self.assertLess(
            git_md.index("In ERPLibre, only"), git_md.index("license:")
        )
        guidelines = (
            self.installe("odoo-guidelines") / "SKILL.md"
        ).read_text()
        self.assertNotIn("In ERPLibre,", guidelines.split("\n---\n")[0])
        self.assertEqual(
            (
                self.installe("odoo-guidelines") / "guidelines/orm.md"
            ).read_text(),
            "ORM rules.\n",
        )
        self.assertEqual(
            self.erplibre_md.read_text(),
            "ERPLibre override, edited locally.\n",
        )
        self.assertFalse((self.depot / ".claude/skills/README.md").exists())
        self.assertIn(f"commit={self.c1}", self.upstream())
        # Le .gitignore du faux checkout est vide : seul info/exclude cache
        # le texte d'Odoo, et ERPLIBRE.md reste visible.
        statut = git(self.depot, "status", "--porcelain", "-uall", ".claude")
        self.assertEqual(statut, "?? .claude/skills/odoo-git/ERPLIBRE.md")

    def test_le_mode_par_defaut_repare_une_skill_alteree(self):
        self.assertEqual(self.lancer().returncode, 0)
        (self.installe("odoo-review") / "SKILL.md").write_text("altéré\n")
        fait = self.lancer()
        self.assertEqual(fait.returncode, 0, fait.stderr)
        texte = (self.installe("odoo-review") / "SKILL.md").read_text()
        self.assertIn("Invented rules for odoo-review", texte)

    def test_a_jour_ni_reseau_ni_message(self):
        self.assertEqual(self.lancer().returncode, 0)
        absent = self.tmp / "absent"
        self.noter(self.c1, depot=absent)
        for option in ("--if-needed", "--hook"):
            fait = self.lancer(option)
            self.assertEqual(fait.returncode, 0, fait.stderr)
            self.assertEqual(fait.stdout, "")

    def test_hook_reinstalle_quand_le_commit_note_change(self):
        self.assertEqual(self.lancer().returncode, 0)
        self.ecrire(
            "skills/odoo-review/SKILL.md", skill_md("odoo-review", "New.")
        )
        c2 = self.commit("amont avance")
        self.noter(c2)
        message = self.hook()
        self.assertIn("installées", message)
        self.assertIn(c2[:8], message)
        self.assertEqual(self.marqueurs(), dict.fromkeys(SKILLS, c2))

    def test_if_needed_reinstalle_un_skill_md_manquant(self):
        self.assertEqual(self.lancer().returncode, 0)
        (self.installe("odoo-security") / "SKILL.md").unlink()
        fait = self.lancer("--if-needed")
        self.assertEqual(fait.returncode, 0, fait.stderr)
        self.assertTrue(
            (self.installe("odoo-security") / "SKILL.md").is_file()
        )

    def test_hook_installe_et_le_dit(self):
        message = self.hook()
        self.assertIn("installées", message)
        self.assertIn(self.c1[:8], message)
        self.assertTrue((self.installe("odoo-review") / "SKILL.md").is_file())

    def test_hook_en_echec_dit_la_cause_et_quoi_relancer(self):
        self.noter(self.c1, depot=self.tmp / "absent")
        message = self.hook()
        self.assertIn("non installées", message)
        self.assertIn("ne sert pas", message)
        self.assertIn("script/claude/sync_odoo_skills.sh", message)
        self.assertEqual(
            sorted(p.name for p in self.installe("odoo-git").iterdir()),
            ["ERPLIBRE.md"],
        )
        self.assertFalse(self.installe("odoo-review").exists())

    def test_hook_rend_0_sans_upstream_ni_python(self):
        (self.depot / "conf/odoo_skills/UPSTREAM").unlink()
        self.assertIn("introuvable", self.hook())
        self.noter(self.c1)
        # Un PATH sans python3 : git, bash et les outils de base seulement.
        outils = self.tmp / "outils"
        outils.mkdir()
        for nom in (
            "git",
            "bash",
            "sed",
            "tr",
            "wc",
            "cat",
            "mkdir",
            "find",
            "rm",
            "rmdir",
            "cp",
            "mktemp",
            "dirname",
            "basename",
            "grep",
            "flock",
            "timeout",
            "tail",
            "printf",
        ):
            chemin = shutil.which(nom)
            if chemin:
                (outils / nom).symlink_to(chemin)
        fait = self.lancer("--hook", env=dict(self.env, PATH=str(outils)))
        self.assertEqual(fait.returncode, 0, fait.stderr)
        message = json.loads(fait.stdout)["systemMessage"]
        self.assertIn("non installées", message)
        self.assertIn("Rien n'a été modifié", message)

    def test_upstream_mal_forme_refuse_sans_rien_installer(self):
        for contenu in (
            "repository=file:///x\nbranch=20.0\ndate=2026-01-01\n",
            f"repository=file:///x\nbranch=20.0\ncommit={self.c1[:12]}\n"
            "date=2026-01-01\n",
            f"repository=file:///x\nbranch=20.0\ncommit={self.c1}\n"
            f"commit={self.c1}\ndate=2026-01-01\n",
        ):
            with self.subTest(contenu=contenu):
                (self.depot / "conf/odoo_skills/UPSTREAM").write_text(contenu)
                fait = self.lancer()
                self.assertEqual(fait.returncode, 1)
                self.assertIn("mal formé", fait.stderr)
                self.assertFalse(self.installe("odoo-review").exists())

    def test_upstream_crlf_accepte(self):
        texte = self.upstream().replace("\n", "\r\n")
        (self.depot / "conf/odoo_skills/UPSTREAM").write_text(texte)
        fait = self.lancer()
        self.assertEqual(fait.returncode, 0, fait.stderr)
        self.assertEqual(self.marqueurs(), dict.fromkeys(SKILLS, self.c1))

    def test_skill_absente_en_amont_laisse_la_copie_installee(self):
        self.assertEqual(self.lancer().returncode, 0)
        shutil.rmtree(self.amont / "skills/odoo-security")
        self.noter(self.commit("retire odoo-security"))
        fait = self.lancer()
        self.assertEqual(fait.returncode, 1)
        self.assertIn("Absente en amont : odoo-security", fait.stderr)
        self.assertEqual(self.marqueurs(), dict.fromkeys(SKILLS, self.c1))

    def test_skill_md_refuse_laisse_la_copie_installee(self):
        self.assertEqual(self.lancer().returncode, 0)
        self.ecrire("skills/odoo-review/SKILL.md", "# pas de frontmatter\n")
        self.noter(self.commit("SKILL.md sans frontmatter"))
        fait = self.lancer()
        self.assertEqual(fait.returncode, 1)
        self.assertIn(
            "odoo-review : SKILL.md : pas de frontmatter", fait.stderr
        )
        self.assertIn("Rien n'a été modifié", fait.stderr)
        self.assertEqual(self.marqueurs(), dict.fromkeys(SKILLS, self.c1))
        self.assertIn(
            "Invented rules",
            (self.installe("odoo-review") / "SKILL.md").read_text(),
        )

    def test_installation_interrompue_garde_erplibre_et_se_refait(self):
        self.assertEqual(self.lancer().returncode, 0)
        self.erplibre_md.write_text("Modification non commitée.\n")
        self.noter(self.commit_vide())
        # Un « cp » qui échoue à sa 10e copie : après les 5 montages et
        # 4 skills remplacées, sur odoo-git, la dernière, celle qui a un
        # ERPLIBRE.md.
        outils = self.tmp / "cp_casse"
        outils.mkdir()
        compteur = self.tmp / "compteur"
        (outils / "cp").write_text(
            "#!/bin/sh\n"
            f'n=$(($(cat "{compteur}" 2>/dev/null || echo 0) + 1))\n'
            f'echo "$n" > "{compteur}"\n'
            '[ "$n" -eq 10 ] && exit 1\n'
            f'exec {shutil.which("cp")} "$@"\n'
        )
        (outils / "cp").chmod(0o755)
        env = dict(self.env, PATH=f"{outils}:{os.environ['PATH']}")
        self.assertNotEqual(self.lancer(env=env).returncode, 0)
        self.assertEqual(
            self.erplibre_md.read_text(), "Modification non commitée.\n"
        )
        self.assertNotIn("odoo-git", self.marqueurs())
        fait = self.lancer("--if-needed")
        self.assertEqual(fait.returncode, 0, fait.stderr)
        nouveau = git(self.amont, "rev-parse", "HEAD")
        self.assertEqual(self.marqueurs(), dict.fromkeys(SKILLS, nouveau))
        self.assertEqual(
            self.erplibre_md.read_text(), "Modification non commitée.\n"
        )

    def commit_vide(self):
        git(self.amont, "commit", "-q", "--allow-empty", "-m", "vide")
        return git(self.amont, "rev-parse", "HEAD")

    @unittest.skipUnless(shutil.which("timeout"), "timeout absent")
    def test_reseau_bloque_borne_et_dit_la_cause(self):
        # Un « git » qui bloque sur fetch, comme un réseau qui ne répond pas.
        outils = self.tmp / "git_lent"
        outils.mkdir()
        (outils / "git").write_text(
            "#!/bin/sh\n"
            'for a in "$@"; do [ "$a" = fetch ] && exec sleep 30; done\n'
            f'exec {shutil.which("git")} "$@"\n'
        )
        (outils / "git").chmod(0o755)
        env = dict(
            self.env,
            PATH=f"{outils}:{os.environ['PATH']}",
            ODOO_SKILLS_DELAI_RESEAU="1",
        )
        debut = time.monotonic()
        fait = self.lancer(env=env)
        self.assertLess(time.monotonic() - debut, 15)
        self.assertEqual(fait.returncode, 1)
        self.assertIn("dans les 1 s (réseau ?)", fait.stderr)
        self.assertFalse(self.installe("odoo-review").exists())

    @unittest.skipUnless(shutil.which("flock"), "flock absent")
    def test_verrou_tenu_refuse(self):
        verrou = self.tmp / "cache/erplibre/odoo_skills.lock"
        verrou.parent.mkdir(parents=True)
        tenant = subprocess.Popen(["flock", str(verrou), "sleep", "30"])
        self.addCleanup(tenant.wait)
        self.addCleanup(tenant.kill)
        fait = self.lancer()
        self.assertEqual(fait.returncode, 1)
        self.assertIn("tient le verrou", fait.stderr)
        self.assertFalse(self.installe("odoo-review").exists())

    def test_sans_flock_w_le_verrou_est_un_repertoire(self):
        # Un « flock » à la busybox : sans -w, il ne sert pas de verrou.
        outils = self.tmp / "flock_busybox"
        outils.mkdir()
        (outils / "flock").write_text(
            "#!/bin/sh\necho 'Usage: flock [-sxun] FD'\nexit 1\n"
        )
        (outils / "flock").chmod(0o755)
        env = dict(self.env, PATH=f"{outils}:{os.environ['PATH']}")
        verrou = self.tmp / "cache/erplibre/odoo_skills.lockdir"
        verrou.mkdir(parents=True)
        fait = self.lancer(env=env)
        self.assertEqual(fait.returncode, 1)
        self.assertIn("tient le verrou", fait.stderr)
        self.assertFalse(self.installe("odoo-review").exists())
        verrou.rmdir()
        fait = self.lancer(env=env)
        self.assertEqual(fait.returncode, 0, fait.stderr)
        self.assertEqual(self.marqueurs(), dict.fromkeys(SKILLS, self.c1))
        self.assertFalse(verrou.exists())

    def test_status_sans_reseau_dit_ce_qui_manque(self):
        self.noter(self.c1, depot=self.tmp / "absent")
        fait = self.lancer("--status")
        self.assertEqual(fait.returncode, 1)
        self.assertIn("Non installée : odoo-review", fait.stdout)
        self.noter(self.c1)
        self.assertEqual(self.lancer().returncode, 0)
        self.noter(self.c1, depot=self.tmp / "absent")
        fait = self.lancer("--status")
        self.assertEqual(fait.returncode, 0, fait.stdout)
        self.assertIn(f"au commit {self.c1[:8]}", fait.stdout)
        (self.installe("odoo-review") / ".erplibre_commit").write_text(
            "0" * 40
        )
        fait = self.lancer("--status")
        self.assertEqual(fait.returncode, 1)
        self.assertIn("Autre commit : odoo-review (00000000", fait.stdout)

    def test_status_renvoi_sans_cible(self):
        self.assertEqual(self.lancer().returncode, 0)
        self.erplibre_md.write_text(
            "## [Body](SKILL.md#odoo-git)\n"
            "## [Gone](SKILL.md#nulle-part)\n"
            "[Local](#body)\n"
        )
        fait = self.lancer("--status")
        self.assertEqual(fait.returncode, 3, fait.stdout)
        self.assertIn(
            "odoo-git/ERPLIBRE.md:2 : SKILL.md#nulle-part : section absente",
            fait.stdout,
        )
        self.assertNotIn(":1 ", fait.stdout)
        self.assertNotIn(":3 ", fait.stdout)

    def test_check_resume_et_upgrade_note_le_nouveau_commit(self):
        self.assertEqual(self.lancer().returncode, 0)
        self.ecrire(
            "skills/odoo-review/SKILL.md", skill_md("odoo-review", "New.")
        )
        self.ecrire("skills/odoo-new/SKILL.md", skill_md("odoo-new"))
        (self.amont / "skills/odoo-guidelines/guidelines/orm.md").unlink()
        guidelines_md = self.installe("odoo-guidelines") / "ERPLIBRE.md"
        guidelines_md.write_text("[ORM](guidelines/orm.md)\n")
        c2 = self.commit("amont avance")
        date = git(self.amont, "log", "-1", "--format=%cs", c2)

        fait = self.lancer("--check")
        self.assertEqual(fait.returncode, 0, fait.stderr)
        self.assertIn(
            "Nouvelle skill en amont, non installée : odoo-new", fait.stdout
        )
        # L'écran porte le résumé ; le diff complet va dans le cache, et la
        # ligne qui le nomme est celle que TODO lit pour l'ouvrir.
        self.assertNotIn("+  New.", fait.stdout)
        self.assertIn("odoo-review/SKILL.md", fait.stdout)
        diff = self.diff_complet(fait)
        self.assertIn("+  New.", diff.read_text())
        self.assertEqual(
            fait.stdout.count(
                f"Diff complet ({len(diff.read_text().splitlines())} lignes)"
            ),
            1,
        )
        self.assertIn(
            "odoo-guidelines/ERPLIBRE.md:1 : guidelines/orm.md : fichier"
            " absent",
            fait.stdout,
        )
        self.assertIn(f"commit={self.c1}", self.upstream())
        self.assertEqual(self.marqueurs(), dict.fromkeys(SKILLS, self.c1))

        fait = self.lancer("--upgrade")
        self.assertEqual(fait.returncode, 0, fait.stderr)
        self.assertIn(f"commit={c2}\n", self.upstream())
        self.assertIn(f"date={date}\n", self.upstream())
        self.assertIn(
            "  New.", (self.installe("odoo-review") / "SKILL.md").read_text()
        )
        self.assertEqual(self.marqueurs(), dict.fromkeys(SKILLS, c2))
        self.assertFalse(self.installe("odoo-new").exists())
        self.assertFalse(
            (self.installe("odoo-guidelines") / "guidelines/orm.md").exists()
        )
        self.assertTrue(self.erplibre_md.exists())

    def test_upgrade_ref_branche_puis_sha(self):
        self.assertEqual(self.lancer().returncode, 0)
        git(self.amont, "switch", "-q", "-c", "dev/21.0")
        self.ecrire(
            "skills/odoo-git/SKILL.md", skill_md("odoo-git", "Branch.")
        )
        c_branche = self.commit("branche")
        git(self.amont, "switch", "-q", "20.0")

        cache = self.tmp / "cache/erplibre"
        cache.mkdir(parents=True, exist_ok=True)
        ancien = cache / "odoo_skills_00000000_11111111.diff"
        ancien.write_text("ancien\n")
        fait = self.lancer("--check", "--ref", "dev/21.0")
        self.assertEqual(fait.returncode, 0, fait.stderr)
        diff = self.diff_complet(fait)
        self.assertIn("+  Branch.", diff.read_text())
        # Un seul diff garde sa place dans le cache : le précédent part.
        self.assertEqual(list(cache.glob("odoo_skills_*.diff")), [diff])

        fait = self.lancer("--upgrade", "--ref", "dev/21.0")
        self.assertEqual(fait.returncode, 0, fait.stderr)
        self.assertIn("branch=dev/21.0\n", self.upstream())
        self.assertIn(f"commit={c_branche}\n", self.upstream())

        fait = self.lancer("--upgrade", "--ref", self.c1)
        self.assertEqual(fait.returncode, 0, fait.stderr)
        self.assertIn("branch=dev/21.0\n", self.upstream())
        self.assertIn(f"commit={self.c1}\n", self.upstream())

    def test_check_sans_changement_ne_nomme_aucun_diff(self):
        # Un DIFF hérité de l'environnement (make, shell) ne passe pas pour
        # le diff complet.
        env = dict(self.env, DIFF="diff -u", DIFF_COMPLET="diff -u")
        fait = self.lancer("--check", "--ref", self.c1, env=env)
        self.assertEqual(fait.returncode, 0, fait.stderr)
        self.assertIn("Aucun changement en amont", fait.stdout)
        self.assertNotIn("Diff complet", fait.stdout)
        self.assertNotIn("less", fait.stdout)
        self.assertEqual(fait.stderr, "")

    def test_diff_complet_sans_couleur_et_chemin_a_espace(self):
        self.ecrire(
            "skills/odoo-review/SKILL.md", skill_md("odoo-review", "New.")
        )
        self.commit("amont avance")
        cache = self.tmp / "ca che"
        env = dict(
            self.env,
            XDG_CACHE_HOME=str(cache),
            GIT_CONFIG_COUNT="1",
            GIT_CONFIG_KEY_0="color.ui",
            GIT_CONFIG_VALUE_0="always",
        )
        fait = self.lancer("--check", env=env)
        self.assertEqual(fait.returncode, 0, fait.stderr)
        (chemin,) = (cache / "erplibre").glob("odoo_skills_*.diff")
        self.assertNotIn("\x1b[", chemin.read_text())
        self.assertIn("+  New.", chemin.read_text())
        # La commande affichée se colle telle quelle dans un shell.
        commande = fait.stdout.split("Le lire : ", 1)[1].splitlines()[0]
        lu = subprocess.run(
            ["bash", "-c", commande.replace("less ", "cat ", 1)],
            capture_output=True,
            text=True,
        )
        self.assertEqual(lu.stdout, chemin.read_text())

    def test_ref_refusee_hors_upgrade_sans_valeur_ou_abregee(self):
        for args in (
            ("--ref", "master"),
            ("--upgrade", "--ref"),
            ("--upgrade", "--ref", self.c1[:12]),
            ("--upgrade", "--ref", "bad..name"),
        ):
            with self.subTest(args=args):
                fait = self.lancer(*args)
                self.assertEqual(fait.returncode, 2, fait.stderr)
        self.assertFalse(self.installe("odoo-review").exists())


class Encart(unittest.TestCase):
    def setUp(self):
        self.outil = charger_outil()

    def test_description_en_bloc_recoit_la_phrase_avant_la_cle_suivante(self):
        texte = self.outil.completer(skill_md("x"), "x", "> E\n", "Scope.")
        tete, _, corps = texte.partition("\n---\n")
        self.assertIn("  Use when testing.\n  Scope.\nlicense: invented", tete)
        self.assertTrue(corps.startswith("\n> E\n\n# x\n"))

    def test_bloc_suivi_de_lignes_vides_et_commentaire_d_en_tete(self):
        texte = (
            "---\nname: x\ndescription: >-  # folded\n  Use it.\n\n"
            "license: y\n---\nBody\n"
        )
        nouveau = self.outil.completer(texte, "x", "> E", "Scope.")
        self.assertIn("  Use it.\n  Scope.\n\nlicense: y\n", nouveau)

    def test_description_simple_recoit_la_phrase(self):
        texte = "---\nname: x\ndescription: Use it.\n---\nBody\n"
        nouveau = self.outil.completer(texte, "x", "> E", "Scope.")
        self.assertIn("description: Use it. Scope.\n", nouveau)

    def test_fermeture_suivie_d_un_blanc(self):
        texte = "---\nname: x\ndescription: Use it.\n--- \n# T\n\n---\nfin\n"
        nouveau = self.outil.completer(texte, "x", "> E", None)
        self.assertTrue(nouveau.startswith("---\nname: x\n"))
        self.assertIn("---\n\n> E\n\n# T\n\n---\nfin\n", nouveau)

    def test_sans_portee_la_description_reste(self):
        nouveau = self.outil.completer(skill_md("x"), "x", "> E", None)
        self.assertEqual(
            nouveau.split("\n---\n")[0], skill_md("x").split("\n---\n")[0]
        )

    def test_formes_inattendues_refusees(self):
        for texte in (
            "# pas de frontmatter\n",
            "---\nname: x\n",
            "---\nname: x\n---\n",
            "---\nname: x\ndescription: 'citée'\n---\n",
            '---\nname: x\ndescription: "citée"\n---\n',
            "---\nname: x\ndescription:\n---\n",
            "---\nname: x\ndescription: >-\nlicense: y\n---\n",
            "---\nname: x\ndescription: >2-\n    Use it.\n---\n",
            "---\nname: x\ndescription: Use it  # court\n---\n",
            "---\nname: x\ndescription: Use it\n  on two lines.\n---\n",
        ):
            with self.subTest(texte=texte):
                with self.assertRaises(self.outil.FormatInattendu):
                    self.outil.completer(texte, "x", "> E", "Scope.")

    def test_un_second_passage_est_refuse(self):
        for phrase in ("Scope.", None):
            with self.subTest(phrase=phrase):
                une = self.outil.completer(skill_md("x"), "x", "> E", phrase)
                with self.assertRaises(self.outil.FormatInattendu):
                    self.outil.completer(une, "x", "> E", phrase)

    def test_la_phrase_n_est_jamais_ajoutee_deux_fois(self):
        for texte in (skill_md("x"), "---\ndescription: Use it.\n---\n"):
            with self.subTest(texte=texte):
                lignes = texte.split("\n")[1:-1]
                lignes = lignes[: lignes.index("---")]
                une = self.outil.ajouter_portee(lignes, "Scope.")
                with self.assertRaises(self.outil.FormatInattendu):
                    self.outil.ajouter_portee(une, "Scope.")

    def test_portee_ignore_commentaires_et_lignes_vides(self):
        with tempfile.NamedTemporaryFile(
            "w", suffix=".tsv", delete=False
        ) as f:
            f.write("# x\tcommentaire\n\nx\tScope.\ny\t\n")
        self.addCleanup(os.unlink, f.name)
        self.assertEqual(self.outil.portee_de(f.name, "x"), "Scope.")
        self.assertIsNone(self.outil.portee_de(f.name, "y"))
        self.assertIsNone(self.outil.portee_de(f.name, "# x"))


class Renvois(unittest.TestCase):
    def setUp(self):
        self.outil = charger_outil(RENVOIS)
        dossier = tempfile.TemporaryDirectory()
        self.addCleanup(dossier.cleanup)
        self.tmp = Path(dossier.name)
        self.skill = self.tmp / "odoo-x"
        (self.skill / "guidelines").mkdir(parents=True)
        (self.skill / "SKILL.md").write_text(
            "# Odoo X\n## Use the ORM, parameterize SQL\n## `eval` is evil\n"
            "## Notes\n## Notes\n```\n## Not a title\n```\n"
        )
        (self.skill / "guidelines/python.md").write_text("## Imports\n")

    def sans_cible(self, texte):
        (self.skill / "ERPLIBRE.md").write_text(texte)
        return self.outil.renvois_sans_cible(self.tmp, self.tmp, "odoo-x")

    def test_ancres_a_la_github(self):
        self.assertEqual(
            self.outil.ancres(self.skill / "SKILL.md"),
            {
                "odoo-x",
                "use-the-orm-parameterize-sql",
                "eval-is-evil",
                "notes",
                "notes-1",
            },
        )
        self.assertEqual(self.outil.ancre("[Fields](f.md#fields)"), "fields")

    def test_cibles_trouvees(self):
        self.assertEqual(
            self.sans_cible(
                "## [Imports](guidelines/python.md#imports)\n"
                "[a](SKILL.md#use-the-orm-parameterize-sql) [b](SKILL.md)\n"
                "[c](SKILL.md#notes-1) [d](#imports) [e](https://x.invalid/y)\n"
                "```\n[f](absent.md)\n```\n"
            ),
            [],
        )

    def test_cibles_manquantes(self):
        self.assertEqual(
            self.sans_cible(
                "[a](guidelines/stable.md#x)\n[b](SKILL.md#not-a-title)\n"
                "[c](#nulle-part)\n"
            ),
            [
                (1, "guidelines/stable.md#x", "fichier absent"),
                (2, "SKILL.md#not-a-title", "section absente"),
                (3, "#nulle-part", "section absente"),
            ],
        )

    def test_sans_erplibre_md_rien_a_verifier(self):
        self.assertEqual(
            self.outil.renvois_sans_cible(self.tmp, self.tmp, "odoo-y"), []
        )


class MenuTodo(unittest.TestCase):
    """Les questions du sous-menu des skills Odoo : Ctrl-D et Ctrl-C
    valent non et ramènent au menu, sans quitter TODO."""

    def test_eof_et_ctrl_c_valent_non(self):
        from unittest import mock

        from script.todo.todo import TODO

        todo = TODO.__new__(TODO)
        for erreur in (EOFError, KeyboardInterrupt):
            with (
                mock.patch("builtins.input", side_effect=erreur),
                mock.patch("builtins.print"),
            ):
                self.assertFalse(todo._oui_odoo_skills("? "))
        with mock.patch("builtins.input", return_value="o"):
            self.assertTrue(todo._oui_odoo_skills("? "))

    def test_le_diff_ne_s_ouvre_que_sur_un_terminal(self):
        from unittest import mock

        from script.todo.todo import TODO

        todo = TODO.__new__(TODO)
        with tempfile.NamedTemporaryFile(suffix=".diff") as diff:
            lignes = [f"Diff complet (3 lignes) : {diff.name}"]
            self.assertEqual(TODO._diff_complet_odoo_skills(lignes), diff.name)
            with (
                mock.patch("sys.stdout.isatty", return_value=False),
                mock.patch("builtins.input") as demande,
                mock.patch("subprocess.run") as lance,
            ):
                todo._lire_diff_odoo_skills(lignes)
            demande.assert_not_called()
            lance.assert_not_called()
        self.assertIsNone(TODO._diff_complet_odoo_skills(lignes))


@unittest.skipUnless(shutil.which("git"), "git absent")
class DansLeDepot(unittest.TestCase):
    def ignore(self, chemin):
        fait = subprocess.run(
            [
                "git",
                "-C",
                str(RACINE),
                "check-ignore",
                "--no-index",
                "-q",
                chemin,
            ],
            capture_output=True,
            env=ENV_GIT,
        )
        if fait.returncode not in (0, 1):
            self.skipTest("pas un dépôt git")
        return fait.returncode == 0

    def test_gitignore_exclut_odoo_et_garde_erplibre(self):
        for chemin in (
            ".claude/skills/odoo-git/SKILL.md",
            ".claude/skills/odoo-git/.erplibre_commit",
            ".claude/skills/odoo-guidelines/guidelines/orm.md",
        ):
            self.assertTrue(self.ignore(chemin), chemin)
        for chemin in (
            ".claude/skills/odoo-git/ERPLIBRE.md",
            ".claude/skills/erplibre-commands/SKILL.md",
        ):
            self.assertFalse(self.ignore(chemin), chemin)

    def test_session_start_lance_l_installation(self):
        reglages = json.loads((RACINE / ".claude/settings.json").read_text())
        for moment in ("startup", "resume"):
            commandes = [
                crochet
                for bloc in reglages["hooks"]["SessionStart"]
                if bloc["matcher"] == moment
                for crochet in bloc["hooks"]
                if "sync_odoo_skills.sh" in crochet["command"]
            ]
            self.assertEqual(len(commandes), 1, moment)
            self.assertIn("--hook", commandes[0]["command"])
            # Le script borne son travail à 80 s.
            self.assertGreater(commandes[0]["timeout"], 80)

    def test_le_readme_nomme_le_commit_d_upstream(self):
        valeurs = dict(
            ligne.split("=", 1)
            for ligne in (CONF / "UPSTREAM").read_text().splitlines()
        )
        provenance = (
            (CONF / "README.md").read_text().split("## Provenance")[1]
        ).split("\n## ")[0]
        commit = valeurs["commit"]
        self.assertIn(f"[`{commit}`]", provenance)
        self.assertIn(f"/tree/{commit}/skills)", provenance)
        self.assertIn(f"`{valeurs['branch']}`", provenance)
        self.assertIn(valeurs["date"], provenance)

    def test_portee_ne_nomme_que_des_skills_installees(self):
        for ligne in (CONF / "portee.tsv").read_text().splitlines():
            nom, _, phrase = ligne.partition("\t")
            self.assertIn(nom, SKILLS)
            self.assertTrue(phrase.startswith("In ERPLibre,"))
        self.assertIn("{commit}", (CONF / "encart.md").read_text())


if __name__ == "__main__":
    unittest.main()
