#!/usr/bin/env python3
# © 2026 TechnoLibre (http://www.technolibre.ca)
# License AGPL-3.0 or later (http://www.gnu.org/licenses/agpl)
"""script/git/freeze_resolution.py sur de vrais dépôts jetables.

Un dépôt nu tient lieu de remote, à une URL de fichier ; le clone est rangé
sous une racine factice, au chemin qu'un manifeste lui donnerait. Aucun
réseau.
"""

import os
import subprocess
import tempfile
import unittest
from pathlib import Path

from script.git import freeze_resolution as fr

CHEMIN = "odoo18.0/addons/R_test"
CHEMIN_PRIVE = "odoo18.0/addons/R_prive"
ENV_GIT = {
    **os.environ,
    "GIT_AUTHOR_NAME": "Test",
    "GIT_AUTHOR_EMAIL": "test@example.invalid",
    "GIT_COMMITTER_NAME": "Test",
    "GIT_COMMITTER_EMAIL": "test@example.invalid",
    "GIT_CONFIG_GLOBAL": os.devnull,
    "GIT_CONFIG_SYSTEM": os.devnull,
}


def git(cwd, *args):
    return subprocess.run(
        ["git", *args],
        cwd=cwd,
        env=ENV_GIT,
        check=True,
        capture_output=True,
        text=True,
    ).stdout.strip()


class Banc(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        base = Path(tmp.name)
        self.nu = base / "remote.git"
        git(base, "init", "-q", "--bare", "-b", "18.0", str(self.nu))
        travail = base / "travail"
        git(base, "init", "-q", "-b", "18.0", str(travail))
        self.travail = travail
        self.c1 = self.commit("un")
        self.c2 = self.commit("deux")
        git(travail, "push", "-q", str(self.nu), "18.0")
        self.racine = base / "racine"
        self.clone = self.racine / CHEMIN
        self.clone.parent.mkdir(parents=True)
        git(base, "clone", "-q", str(self.nu), str(self.clone))
        self.url = str(self.nu)

    def commit(self, nom, cwd=None):
        cwd = cwd or self.travail
        (Path(cwd) / f"{nom}.txt").write_text(nom)
        git(cwd, "add", f"{nom}.txt")
        git(cwd, "commit", "-q", "-m", nom)
        return git(cwd, "rev-parse", "HEAD")

    def depot(self, gel, alignement, **extra):
        d = {
            "path": CHEMIN,
            "name": "R/test",
            "url": self.url,
            "head": git(self.clone, "rev-parse", "HEAD"),
            "branch": None,
            "manifest_branch": "18.0",
            "freeze_revision": gel,
            "freeze": {"alignment": alignement},
        }
        d.update(extra)
        return d

    def head(self):
        return git(self.clone, "rev-parse", "HEAD")


class TestClasser(unittest.TestCase):
    def test_classes(self):
        def d(chemin, alignement):
            return {"path": chemin, "freeze": {"alignment": alignement}}

        depots = [
            d("a", "en_retard"),
            d("b", "introuvable"),
            d("c", "en_avance"),
            d("d", "decale"),
            d("e", "conforme"),
            d("f", "en_retard"),
            {"path": "g", "freeze": None},
            # Cloné, HEAD lu, aucun gel : son premier gel est à poser.
            {"path": "h", "freeze": None, "head": "e" * 40},
            # Pas un clone du manifeste à geler.
            {"path": "i", "freeze": None, "head": "e" * 40, "state": "absent"},
        ]
        classes = fr.classer(depots, lambda depot: depot["path"] == "f")
        chemins = {k: [x["path"] for x in v] for k, v in classes.items()}
        self.assertEqual(chemins[fr.REMETTRE], ["a", "b"])
        self.assertEqual(chemins[fr.MAJ_GEL], ["c", "h"])
        self.assertEqual(fr.hors_gel(depots[7]), fr.SANS_GEL)
        self.assertIsNone(fr.hors_gel(depots[8]))
        self.assertEqual(chemins[fr.MANUELS], ["d"])
        self.assertEqual(chemins[fr.SALES], ["f"])


class TestRemettre(Banc):
    def test_en_retard_detache_sur_le_gel(self):
        git(self.clone, "checkout", "-q", "--detach", self.c1)
        ok, _ = fr.remettre_au_gel(self.racine, self.depot(self.c2, "en_retard"))
        self.assertTrue(ok)
        self.assertEqual(self.head(), self.c2)

    def test_commit_absent_rapatrie_depuis_l_url_du_manifeste(self):
        # Le remote du clone ne connaît pas le commit : seule l'URL du
        # manifeste le porte, comme pour un projet passé à un autre fork.
        c3 = self.commit("trois")
        git(self.travail, "push", "-q", self.url, "18.0")
        git(self.clone, "remote", "set-url", "origin", "/nulle/part")
        ok, message = fr.remettre_au_gel(self.racine, self.depot(c3, "introuvable"))
        self.assertTrue(ok, message)
        self.assertEqual(self.head(), c3)

    def test_chaque_commande_est_notee_depuis_la_racine(self):
        git(self.clone, "checkout", "-q", "--detach", self.c1)
        notees = []
        fr.remettre_au_gel(
            self.racine,
            self.depot(self.c2, "en_retard"),
            noter=notees.append,
        )
        self.assertEqual(notees[0], f"git -C {CHEMIN} status --porcelain")
        self.assertEqual(
            notees[-1], f"git -C {CHEMIN} checkout --quiet --detach {self.c2}"
        )

    def test_clone_modifie_jamais_touche(self):
        git(self.clone, "checkout", "-q", "--detach", self.c1)
        (self.clone / "un.txt").write_text("modifié")
        ok, message = fr.remettre_au_gel(self.racine, self.depot(self.c2, "en_retard"))
        self.assertFalse(ok)
        self.assertEqual(message, "modified files")
        self.assertEqual(self.head(), self.c1)

    def test_commits_d_une_tete_detachee_jamais_abandonnes(self):
        # Des commits faits sur une HEAD détachée ne sont sur aucune
        # branche : la quitter ne les laisserait que dans le reflog.
        git(self.clone, "checkout", "-q", "--detach", self.c2)
        local = self.commit("local", cwd=self.clone)
        ok, message = fr.remettre_au_gel(self.racine, self.depot(self.c2, "en_avance"))
        self.assertFalse(ok)
        self.assertEqual(message, "detached HEAD has commits on no branch")
        self.assertEqual(self.head(), local)

    def test_tete_detachee_publiee_seulement_a_l_url_du_manifeste(self):
        """Un commit rapatrié seul (FETCH_HEAD), comme le laisse un clone
        tronqué ou un changement de fork, n'est tenu par aucune référence
        du clone, mais il est publié à l'URL du manifeste : rien ne se
        perd, la remise au gel suivante passe."""
        git(self.clone, "checkout", "-q", "--detach", self.c2)
        for ref in git(self.clone, "for-each-ref", "--format=%(refname)").splitlines():
            git(self.clone, "update-ref", "--no-deref", "-d", ref)
        git(self.travail, "checkout", "-q", "-b", "autre", self.c1)
        autre = self.commit("autre")
        git(self.travail, "push", "-q", self.url, "autre")
        ok, message = fr.remettre_au_gel(self.racine, self.depot(autre, "introuvable"))
        self.assertTrue(ok, message)
        self.assertEqual(self.head(), autre)

    def test_commits_detaches_perdus(self):
        git(self.clone, "checkout", "-q", "--detach", self.c2)
        self.assertFalse(fr.synchro_perdrait(self.racine, self.depot(self.c2, "x")))
        self.commit("local", cwd=self.clone)
        self.assertTrue(fr.synchro_perdrait(self.racine, self.depot(self.c2, "x")))
        self.assertFalse(
            fr.synchro_perdrait(self.racine, self.depot(self.c2, "x", branch="travail"))
        )

    def test_une_tete_que_la_synchro_avance_ne_perd_rien(self):
        """HEAD détachée en retard sur son gel, tenue par aucune référence
        ni joignable : la synchronisation l'avance sans rien abandonner, et
        rien n'est demandé au réseau."""
        git(self.clone, "checkout", "-q", "--detach", self.c1)
        for ref in git(self.clone, "for-each-ref", "--format=%(refname)").splitlines():
            git(self.clone, "update-ref", "--no-deref", "-d", ref)
        depot = self.depot(self.c2, "en_retard", url="/nulle/part")
        self.assertFalse(fr.synchro_perdrait(self.racine, depot))

    def test_tete_detachee_dont_une_branche_garde_les_commits(self):
        git(self.clone, "checkout", "-q", "-b", "travail", self.c2)
        self.commit("local", cwd=self.clone)
        git(self.clone, "checkout", "-q", "--detach", "travail")
        ok, message = fr.remettre_au_gel(self.racine, self.depot(self.c2, "en_avance"))
        self.assertTrue(ok, message)
        self.assertEqual(self.head(), self.c2)

    def test_une_branche_locale_reste_ou_elle_etait(self):
        git(self.clone, "checkout", "-q", "-b", "travail", self.c1)
        fr.remettre_au_gel(self.racine, self.depot(self.c2, "en_retard"))
        self.assertEqual(git(self.clone, "rev-parse", "travail"), self.c1)
        self.assertEqual(self.head(), self.c2)


class TestSynchroBranche(Banc):
    """Une branche qui suit un amont, synchronisée par git-repo : il garde,
    rebasés, ses commits locaux depuis le plus ancien des miens
    (`user.email`) et jette ceux d'avant, tous quand aucun n'est de moi."""

    def setUp(self):
        super().setUp()
        git(self.clone, "config", "user.email", "moi@example.invalid")

    def commit_de(self, nom, courriel):
        env = {**ENV_GIT, "GIT_COMMITTER_EMAIL": courriel}
        (self.clone / f"{nom}.txt").write_text(nom)
        for args in (["add", f"{nom}.txt"], ["commit", "-q", "-m", nom]):
            subprocess.run(["git", *args], cwd=self.clone, env=env, check=True)

    def perdrait(self):
        depot = self.depot(self.c2, "en_avance", branch="18.0")
        return fr.synchro_perdrait(self.racine, depot)

    def test_un_commit_d_un_autre_seul_est_perdu(self):
        self.commit_de("autre", "autre@example.invalid")
        self.assertTrue(self.perdrait())

    def test_un_commit_d_un_autre_sous_le_mien_est_perdu(self):
        self.commit_de("autre", "autre@example.invalid")
        self.commit_de("mien", "moi@example.invalid")
        self.assertTrue(self.perdrait())

    def test_un_commit_d_un_autre_sur_le_mien_est_garde(self):
        self.commit_de("mien", "moi@example.invalid")
        self.commit_de("autre", "autre@example.invalid")
        self.assertFalse(self.perdrait())

    def test_un_commit_d_un_autre_qu_un_distant_porte_est_garde(self):
        self.commit_de("autre", "autre@example.invalid")
        git(self.clone, "push", "-q", "origin", "HEAD:partage")
        git(self.clone, "fetch", "-q", "origin")
        self.assertFalse(self.perdrait())

    def test_un_gel_pas_encore_rapatrie_ne_compte_pas_comme_une_perte(self):
        """Le gel avance vers un commit que le clone n'a pas encore : la
        synchronisation le rapatrie d'abord, et une branche sans commit
        local n'a rien à perdre."""
        depot = self.depot("f" * 40, "introuvable", branch="18.0")
        self.assertFalse(fr.synchro_perdrait(self.racine, depot))

    def test_une_branche_sans_amont_suivi_garde_ses_commits(self):
        git(self.clone, "checkout", "-q", "-b", "solo")
        self.commit_de("autre", "autre@example.invalid")
        depot = self.depot(self.c2, "en_avance", branch="solo")
        self.assertFalse(fr.synchro_perdrait(self.racine, depot))


class TestDepotsEnDanger(Banc):
    def test_un_clone_hors_manifeste_n_est_pas_verifie(self):
        """repo sync ne touche qu'aux projets du manifeste."""
        git(self.clone, "checkout", "-q", "--detach", self.c2)
        self.commit("local", cwd=self.clone)
        depot = self.depot(None, None, state="hors_manifeste")
        self.assertEqual(fr.depots_en_danger(self.racine, depots=[depot]), [])

    def test_un_bord_de_clone_tronque_est_tenu_sans_reseau(self):
        """Un commit rapatrié seul dans un clone tronqué a son parent
        absent : il vient d'un distant, sans qu'on interroge l'URL."""
        tronque = self.clone.parent / "tronque"
        git(
            self.clone.parent,
            "clone",
            "-q",
            "--depth=1",
            f"file://{self.url}",  # un chemin nu ignore --depth
            "tronque",
        )
        git(tronque, "checkout", "-q", "--detach", "HEAD")
        for ref in git(tronque, "for-each-ref", "--format=%(refname)").split():
            git(tronque, "update-ref", "--no-deref", "-d", ref)
        depot = {
            "path": os.path.relpath(tronque, self.racine),
            "head": git(tronque, "rev-parse", "HEAD"),
            "branch": None,
            "url": "/nulle/part",
            "freeze_revision": None,
        }
        self.assertFalse(fr.synchro_perdrait(self.racine, depot))

    def test_seuls_les_depots_qui_perdraient_sont_rendus(self):
        git(self.clone, "checkout", "-q", "--detach", self.c2)
        sur_son_gel = self.depot(self.c2, "conforme")
        self.commit("local", cwd=self.clone)
        detache = self.depot(self.c2, "en_avance")
        self.assertEqual(
            fr.depots_en_danger(self.racine, depots=[sur_son_gel, detache]),
            [detache],
        )


class TestPublication(Banc):
    def test_pointe_publiee(self):
        publie, detail = fr.publication(self.racine, self.depot(self.c1, "en_avance"))
        self.assertTrue(publie)
        self.assertIn("18.0", detail)

    def test_ancetre_de_la_branche_du_manifeste(self):
        git(self.clone, "checkout", "-q", "--detach", self.c1)
        publie, _ = fr.publication(self.racine, self.depot(None, "en_avance"))
        self.assertTrue(publie)

    def test_commit_local_sur_une_branche_a_pousser(self):
        git(self.clone, "checkout", "-q", "-b", "travail")
        self.commit("local", cwd=self.clone)
        publie, detail = fr.publication(
            self.racine, self.depot(self.c2, "en_avance", branch="travail")
        )
        self.assertFalse(publie)
        self.assertIn(f"push {self.url} travail", detail)

    def test_commit_local_detache(self):
        git(self.clone, "checkout", "-q", "--detach")
        self.commit("local", cwd=self.clone)
        publie, detail = fr.publication(self.racine, self.depot(self.c2, "en_avance"))
        self.assertFalse(publie)
        self.assertEqual(detail, "detached HEAD")

    def test_url_injoignable(self):
        publie, _ = fr.publication(
            self.racine, self.depot(self.c2, "en_avance", url="/nulle/part")
        )
        self.assertIsNone(publie)


class TestMettreAJourGel(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.racine = Path(tmp.name)
        (self.racine / "manifest").mkdir()
        self.ancien, self.neuf, self.autre = "a" * 40, "b" * 40, "c" * 40
        self.fichier = self.racine / "manifest" / "git_manifest_odoo18.0.xml"
        self.fichier.write_text(
            "<manifest>\n"
            "  <!-- un commentaire gardé -->\n"
            f'  <project name="R/test" path="{CHEMIN}" revision="18.0"'
            f' freeze-revision="{self.ancien}"'
            f' fork-upstream-freeze-revision="{self.autre}"/>\n'
            '  <project name="R/autre" path="odoo18.0/addons/R_autre"'
            f' revision="18.0" freeze-revision="{self.ancien}"/>\n'
            "</manifest>\n"
        )
        self.depot = {
            "path": CHEMIN,
            "name": "R/test",
            "head": self.neuf,
            "freeze_revision": self.ancien,
        }

    def test_seul_le_projet_vise_change(self):
        changes, sans_base = fr.mettre_a_jour_gel(self.racine, [self.depot])
        texte = self.fichier.read_text()
        self.assertEqual(
            changes,
            {"manifest/git_manifest_odoo18.0.xml": [f"R/test+{CHEMIN}"]},
        )
        self.assertIn(f'freeze-revision="{self.neuf}"', texte)
        # L'autre projet garde son gel, le commentaire reste.
        self.assertEqual(texte.count(f'freeze-revision="{self.ancien}"'), 1)
        self.assertIn("un commentaire gardé", texte)
        # La base amont ne vaut que pour l'ancien gel : retirée, et dite.
        self.assertNotIn("fork-upstream-freeze-revision", texte)
        self.assertEqual(sans_base, [f"R/test+{CHEMIN}"])

    def test_apercu_sans_ecrire(self):
        avant = self.fichier.read_text()
        changes, _ = fr.mettre_a_jour_gel(self.racine, [self.depot], ecrire=False)
        self.assertTrue(changes)
        self.assertEqual(self.fichier.read_text(), avant)

    def test_un_gel_qui_a_deja_change_n_est_pas_ecrase(self):
        self.depot["freeze_revision"] = "d" * 40
        changes, _ = fr.mettre_a_jour_gel(self.racine, [self.depot])
        self.assertEqual(changes, {})
        # Aucun fichier ne porte son ancien gel : le dépôt est rendu.
        self.assertEqual(fr.sans_fichier(changes, [self.depot]), [self.depot])

    def test_sans_fichier_ne_rend_que_les_depots_non_ecrits(self):
        orphelin = {
            "path": "odoo18.0/addons/R_copie",
            "name": "R/copie",
            "head": self.neuf,
            "freeze_revision": "d" * 40,
        }
        changes, _ = fr.mettre_a_jour_gel(
            self.racine, [self.depot, orphelin], ecrire=False
        )
        self.assertEqual(fr.sans_fichier(changes, [self.depot, orphelin]), [orphelin])

    def test_sans_fichier_ignore_un_depot_sans_gel(self):
        sans_gel = {
            "path": "script/outil",
            "name": "outil",
            "head": self.neuf,
            "freeze_revision": None,
        }
        self.assertEqual(fr.sans_fichier({}, [sans_gel]), [])

    def test_le_manifeste_prive_de_la_version_active_est_mis_a_jour(self):
        """Un dépôt déclaré dans le seul manifeste privé de la version
        active y reçoit son nouveau gel ; celui d'une autre version, qui
        porte le même ancien gel, n'est pas touché."""
        (self.racine / ".odoo-version").write_text("18.0\n")
        dossier = self.racine / "private" / "manifest"
        dossier.mkdir(parents=True)
        projet = (
            f'<manifest>\n  <project name="R/prive" path="{CHEMIN_PRIVE}"'
            f' revision="18.0" freeze-revision="{self.ancien}"/>\n'
            "</manifest>\n"
        )
        prive = dossier / "git_manifest_private_odoo18.0.xml"
        autre = dossier / "git_manifest_private_odoo17.0.xml"
        prive.write_text(projet)
        autre.write_text(projet)
        depot = {
            "path": CHEMIN_PRIVE,
            "name": "R/prive",
            "head": self.neuf,
            "freeze_revision": self.ancien,
        }
        changes, _ = fr.mettre_a_jour_gel(self.racine, [depot])
        self.assertEqual(
            changes,
            {
                "private/manifest/git_manifest_private_odoo18.0.xml": [
                    f"R/prive+{CHEMIN_PRIVE}"
                ]
            },
        )
        self.assertIn(f'freeze-revision="{self.neuf}"', prive.read_text())
        self.assertEqual(autre.read_text(), projet)
        self.assertEqual(
            self.fichier.read_text().count(f'freeze-revision="{self.ancien}"'),
            2,
        )

    def test_un_premier_gel_s_ecrit_dans_le_fichier_de_la_version(self):
        """Un dépôt sans gel reçoit le sien dans le fichier de la version
        active qui le déclare, privé compris ; le même projet sans gel dans
        le manifeste d'une autre version n'est pas touché."""
        (self.racine / ".odoo-version").write_text("18.0\n")
        dossier = self.racine / "private" / "manifest"
        dossier.mkdir(parents=True)
        projet = (
            f'<manifest>\n  <project name="R/prive" path="{CHEMIN_PRIVE}"'
            ' revision="18.0"/>\n</manifest>\n'
        )
        prive = dossier / "git_manifest_private_odoo18.0.xml"
        prive.write_text(projet)
        autre = self.racine / "manifest" / "git_manifest_odoo17.0.xml"
        autre.write_text(projet)
        depot = {
            "path": CHEMIN_PRIVE,
            "name": "R/prive",
            "head": self.neuf,
            "freeze_revision": None,
        }
        changes, sans_base = fr.mettre_a_jour_gel(self.racine, [depot])
        self.assertEqual(
            changes,
            {
                "private/manifest/git_manifest_private_odoo18.0.xml": [
                    f"R/prive+{CHEMIN_PRIVE}"
                ]
            },
        )
        self.assertIn(f'freeze-revision="{self.neuf}"', prive.read_text())
        self.assertEqual(autre.read_text(), projet)
        self.assertEqual(sans_base, [])

    def test_un_premier_gel_s_ecrit_dans_une_version_installee(self):
        """Une version listée dans .repo/installed_odoo_version.txt reçoit
        le premier gel de ses dépôts, comme la version active."""
        (self.racine / ".odoo-version").write_text("18.0\n")
        (self.racine / ".repo").mkdir()
        (self.racine / ".repo" / "installed_odoo_version.txt").write_text("odoo17.0\n")
        chemin = "odoo17.0/addons/R_dix_sept"
        projet = (
            f'<manifest>\n  <project name="R/dix_sept" path="{chemin}"'
            ' revision="17.0"/>\n</manifest>\n'
        )
        autre = self.racine / "manifest" / "git_manifest_odoo17.0.xml"
        autre.write_text(projet)
        depot = {
            "path": chemin,
            "name": "R/dix_sept",
            "head": self.neuf,
            "freeze_revision": None,
        }
        changes, _ = fr.mettre_a_jour_gel(self.racine, [depot])
        self.assertEqual(
            changes,
            {"manifest/git_manifest_odoo17.0.xml": [f"R/dix_sept+{chemin}"]},
        )
        self.assertIn(f'freeze-revision="{self.neuf}"', autre.read_text())

    def test_sans_version_active_le_prive_est_ignore(self):
        dossier = self.racine / "private" / "manifest"
        dossier.mkdir(parents=True)
        (dossier / "git_manifest_private_odoo18.0.xml").write_text("<manifest/>\n")
        self.assertEqual(fr.fichiers_manifeste(self.racine), [str(self.fichier)])


if __name__ == "__main__":
    unittest.main()
