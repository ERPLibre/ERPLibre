#!/usr/bin/env python3
# © 2026 TechnoLibre (http://www.technolibre.ca)
# License AGPL-3.0 or later (http://www.gnu.org/licenses/agpl)
"""Une installation déjà là n'est jamais écrasée, et rien ne nomme la cible.

Ce que ces tests défendent est le mode de défaillance le plus cher de la
fonctionnalité : poser un ERPLibre sur un chemin qui en porte déjà un. La
pose clone ou recopie par-dessus, et ce qui s'y trouvait est perdu sans que
rien ne lève. Deux règles l'empêchent, et les deux se testent ici.

Le chemin est sondé AVANT toute écriture, et CE QUI N'A PAS ÉTÉ LU COMPTE
POUR OCCUPÉ. Une sortie vide se produit aussi bien sur un hôte injoignable
que sur une clé refusée ou un lien coupé, et aucun de ces cas ne prouve que
le chemin est libre. Traiter le silence comme une autorisation d'écrire est
la régression que `JETON` existe pour empêcher.

Six marqueurs, parce qu'aucun n'est là dans tous les cas : un arbre poussé
par rsync n'a pas de dépôt, un clone frais n'a pas les fichiers de version —
ils se génèrent à l'installation —, et une pose interrompue n'a ni l'un ni
l'autre. Réduire la liste à `.git` rendrait « rien là » sur une installation
vivante.

Le shell fabriqué est éprouvé par `bash -n` : une suite mal groupée
installerait après un clone échoué, et « cmd && a; b » ne lie que son
premier maillon.

Enfin, rien de ce qui désigne une machine ne sort : `resume` rend une
poignée, et le détecteur du dépôt ne voit passer ni un alias SSH ni un chemin
sans nom de compte.

Les valeurs sont INVENTÉES, comme `.claude/rules/04-code-conventions.md`
l'exige, et vérifiées absentes du reste du dépôt.
"""

import os
import subprocess
import sys
import unittest

sys.path.append(os.path.normpath(os.path.join(os.path.dirname(__file__), "..")))

from script.todo import erplibre_target  # noqa: E402
from script.todo.todo_i18n import TRANSLATIONS  # noqa: E402

# Un alias, un chemin et une adresse qui ne désignent rien.
ALIAS = "atelier-nord"
CHEMIN = "/srv/fonderie/erplibre"
DEPOT = "https://exemple.invalid/erplibre.git"
MAKE = "install_odoo_18"


def une_cible(**changes):
    champs = {"handle": "cible-1", "alias": ALIAS, "path": CHEMIN}
    champs.update(changes)
    return erplibre_target.Cible(**champs)


def parse(bloc):
    """Le bloc passe-t-il `bash -n` ? Rend (code, erreur)."""
    res = subprocess.run(["bash", "-n"], input=bloc, text=True, capture_output=True)
    return res.returncode, res.stderr.strip()


class LeRefusDEcraser(unittest.TestCase):
    def test_chaque_marqueur_suffit_seul_a_refuser(self):
        """Aucun marqueur n'est présent dans tous les cas : chacun doit
        refuser à lui seul, sans quoi une installation poussée par rsync —
        qui n'a pas de dépôt — se lirait comme un chemin libre."""
        for marqueur in erplibre_target.MARQUEURS:
            with self.subTest(marqueur):
                attendu = os.path.join(CHEMIN, marqueur)
                etat = erplibre_target.etat_local(
                    CHEMIN,
                    exists=lambda p: p in (CHEMIN, attendu),
                    listdir=lambda p: [marqueur],
                )
                self.assertEqual(etat, erplibre_target.ERPLIBRE)

    def test_un_repertoire_non_vide_refuse_meme_sans_marqueur(self):
        """Ce qui s'y trouve appartient à quelqu'un, ERPLibre ou non."""
        etat = erplibre_target.etat_local(
            CHEMIN,
            exists=lambda p: p == CHEMIN,
            listdir=lambda p: ["notes.txt"],
        )
        self.assertEqual(etat, erplibre_target.OCCUPE)

    def test_un_chemin_absent_ou_vide_est_libre(self):
        self.assertEqual(
            erplibre_target.etat_local(CHEMIN, exists=lambda p: False),
            erplibre_target.LIBRE,
        )
        self.assertEqual(
            erplibre_target.etat_local(
                CHEMIN, exists=lambda p: p == CHEMIN, listdir=lambda p: []
            ),
            erplibre_target.LIBRE,
        )

    def test_un_repertoire_illisible_compte_pour_occupe(self):
        """Ne pas avoir pu lire n'est pas avoir lu que c'était vide."""

        def refuse(_):
            raise OSError("permission denied")

        self.assertEqual(
            erplibre_target.etat_local(
                CHEMIN, exists=lambda p: p == CHEMIN, listdir=refuse
            ),
            erplibre_target.MUET,
        )

    def test_une_sonde_sans_jeton_est_muette_quel_que_soit_le_code(self):
        """Un hôte injoignable, une clé refusée et un lien coupé rendent
        tous une sortie vide. Aucun ne prouve qu'il n'y a rien là-bas, et se
        tromper dans ce sens détruit le travail de quelqu'un."""
        for code in (0, 1, 255):
            with self.subTest(code=code):
                self.assertEqual(
                    erplibre_target.lire_sonde(code, ""), erplibre_target.MUET
                )
        self.assertEqual(
            erplibre_target.lire_sonde(0, "un message d'erreur"), erplibre_target.MUET
        )

    def test_le_jeton_seul_dit_libre(self):
        self.assertEqual(
            erplibre_target.lire_sonde(0, f"{erplibre_target.JETON}\n"),
            erplibre_target.LIBRE,
        )

    def test_un_marqueur_nomme_l_occupant(self):
        sortie = f"{erplibre_target.MARQUE} .git\n{erplibre_target.PLEIN}\n{erplibre_target.JETON}\n"
        self.assertEqual(
            erplibre_target.lire_sonde(0, sortie), erplibre_target.ERPLIBRE
        )
        self.assertEqual(erplibre_target.marqueurs_vus(sortie), [".git"])

    def test_plein_sans_marqueur_reste_occupe(self):
        sortie = f"{erplibre_target.PLEIN}\n{erplibre_target.JETON}\n"
        self.assertEqual(erplibre_target.lire_sonde(0, sortie), erplibre_target.OCCUPE)
        self.assertEqual(erplibre_target.marqueurs_vus(sortie), [])

    def test_la_sonde_et_le_verdict_local_disent_la_meme_chose(self):
        """Les deux chemins de code jugent le même arbre : s'ils divergent,
        une pose locale refuse là où une pose distante accepte."""
        import tempfile

        with tempfile.TemporaryDirectory() as tmp:
            cas = {}
            cas["absent"] = os.path.join(tmp, "rien")
            cas["vide"] = os.path.join(tmp, "vide")
            os.mkdir(cas["vide"])
            cas["occupe"] = os.path.join(tmp, "occupe")
            os.mkdir(cas["occupe"])
            open(os.path.join(cas["occupe"], "note.txt"), "w").close()
            cas["erplibre"] = os.path.join(tmp, "el")
            os.makedirs(os.path.join(cas["erplibre"], "script", "todo"))
            open(
                os.path.join(cas["erplibre"], "script", "todo", "todo.py"),
                "w",
            ).close()
            for nom, chemin in cas.items():
                with self.subTest(nom):
                    res = subprocess.run(
                        ["bash", "-c", erplibre_target.sonde_shell(chemin)],
                        capture_output=True,
                        text=True,
                    )
                    self.assertEqual(
                        erplibre_target.lire_sonde(res.returncode, res.stdout),
                        erplibre_target.etat_local(chemin),
                    )


class LeTilde(unittest.TestCase):
    """Le chemin sondé doit être le chemin écrit.

    `shlex.quote` protège le tilde, qui y perd son sens : « '~/erplibre' »
    désigne un répertoire NOMMÉ « ~ ». Une spécification distante de rsync, au
    contraire, laisse le shell de là-bas le développer. Les deux formes se
    côtoyaient, et le chemin par défaut est justement « ~/erplibre » : la
    sonde jugeait un répertoire que personne n'habite pendant que rsync
    écrivait sur l'installation vivante.
    """

    def test_le_tilde_de_tete_devient_le_compte_de_la_cible(self):
        self.assertEqual(erplibre_target.chemin_shell("~"), '"$HOME"')
        self.assertEqual(erplibre_target.chemin_shell("~/erplibre"), '"$HOME"/erplibre')
        self.assertEqual(erplibre_target.chemin_shell("/srv/el"), "/srv/el")

    def test_un_tilde_ailleurs_qu_en_tete_reste_cite(self):
        self.assertEqual(erplibre_target.chemin_shell("/srv/~x"), "'/srv/~x'")

    def test_le_compte_d_autrui_se_reconnait_pour_etre_refuse(self):
        """Personne ici ne sait où vit le compte d'autrui sur la cible."""
        self.assertTrue(erplibre_target.tilde_etranger("~bob/erplibre"))
        self.assertFalse(erplibre_target.tilde_etranger("~/erplibre"))
        self.assertFalse(erplibre_target.tilde_etranger("~"))
        self.assertFalse(erplibre_target.tilde_etranger("/srv/el"))

    def test_aucun_bloc_ne_cite_le_tilde_de_tete(self):
        """La régression se voit à un « '~ » dans n'importe quel bloc."""
        blocs = (
            erplibre_target.sonde_shell("~/erplibre"),
            erplibre_target.bloc_clone(
                "~/erplibre", git_url=DEPOT, branche="master", cible_make=MAKE
            ),
            erplibre_target.bloc_local_copie("~/erplibre", cible_make=MAKE),
            erplibre_target.bloc_clone("~/erplibre", git_url=DEPOT, branche="master"),
        )
        for bloc in blocs:
            with self.subTest(bloc[:40]):
                self.assertNotIn("'~", bloc)
                self.assertIn('"$HOME"', bloc)

    def test_la_sonde_lit_bien_le_compte_et_non_un_repertoire_nomme(self):
        """Le cas réel : une installation sous le compte de la cible doit
        être VUE par une sonde qui reçoit « ~/erplibre »."""
        import tempfile

        with tempfile.TemporaryDirectory() as home:
            os.makedirs(os.path.join(home, "erplibre", "script", "todo"))
            open(
                os.path.join(home, "erplibre", "script", "todo", "todo.py"),
                "w",
            ).close()
            res = subprocess.run(
                ["bash", "-c", erplibre_target.sonde_shell("~/erplibre")],
                capture_output=True,
                text=True,
                env=dict(os.environ, HOME=home),
            )
            self.assertEqual(
                erplibre_target.lire_sonde(res.returncode, res.stdout),
                erplibre_target.ERPLIBRE,
            )

    def test_le_clone_ne_cree_pas_un_repertoire_nomme_tilde(self):
        """`git` et `make` sont des doublures placées en tête du PATH : le bloc
        tourne sans réseau. La doublure de `git` crée son dernier argument
        comme le ferait un clone, ce qui rend visible le chemin effectivement
        reçu — développé sous `$HOME`, ou littéral sous un répertoire « ~ »."""
        import shutil
        import tempfile

        bin_ = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, bin_, ignore_errors=True)
        for nom, corps in (
            ("git", 'mkdir -p "${@: -1}"'),
            ("make", "exit 0"),
        ):
            doublure = os.path.join(bin_, nom)
            with open(doublure, "w", encoding="utf-8") as fh:
                fh.write(f"#!/usr/bin/env bash\n{corps}\n")
            os.chmod(doublure, 0o755)

        with tempfile.TemporaryDirectory() as home:
            fini = subprocess.run(
                [
                    "bash",
                    "-c",
                    erplibre_target.bloc_clone(
                        "~/nulle-part",
                        git_url="https://exemple.invalid/x.git",
                        branche="master",
                        cible_make=MAKE,
                    ),
                ],
                capture_output=True,
                text=True,
                env=dict(
                    os.environ,
                    HOME=home,
                    PATH=bin_ + os.pathsep + os.environ.get("PATH", ""),
                ),
                cwd=home,
                timeout=60,
            )
            self.assertEqual(fini.returncode, 0, fini.stderr)
            self.assertTrue(os.path.isdir(os.path.join(home, "nulle-part")))
            self.assertFalse(os.path.exists(os.path.join(home, "~")))


class LaGardeEstRejoueePartout(unittest.TestCase):
    """Entre la sonde du menu et l'écriture, il y a le temps de lire une
    commande et de retaper un chemin. Le shell est le seul des deux à tourner
    là où l'on écrit, et les TROIS méthodes doivent le rejouer."""

    def test_les_trois_blocs_portent_la_garde(self):
        blocs = {
            "clone": erplibre_target.bloc_clone(
                CHEMIN, git_url=DEPOT, branche="master", cible_make=MAKE
            ),
            "copie ssh": erplibre_target.bloc_copie(une_cible(), cible_make=MAKE),
            "copie locale": erplibre_target.bloc_local_copie(CHEMIN, cible_make=MAKE),
        }
        for nom, bloc in blocs.items():
            with self.subTest(nom):
                self.assertIn(erplibre_target.GARDE, bloc)
                self.assertIn("exit 3", bloc)

    def test_la_garde_precede_l_ecriture_dans_chaque_bloc(self):
        for nom, bloc, ecriture in (
            (
                "clone",
                erplibre_target.bloc_clone(
                    CHEMIN,
                    git_url=DEPOT,
                    branche="master",
                    cible_make=MAKE,
                ),
                "git clone",
            ),
            (
                "copie ssh",
                erplibre_target.bloc_copie(une_cible(), cible_make=MAKE),
                "rsync",
            ),
            (
                "copie locale",
                erplibre_target.bloc_local_copie(CHEMIN, cible_make=MAKE),
                "rsync",
            ),
        ):
            with self.subTest(nom):
                self.assertLess(bloc.index(erplibre_target.GARDE), bloc.index(ecriture))

    def test_la_garde_dit_la_meme_chose_que_la_sonde(self):
        """Un répertoire VIDE est libre pour la sonde : la garde doit le
        laisser passer, sans quoi le menu accepte et le shell refuse."""
        import tempfile

        with tempfile.TemporaryDirectory() as tmp:
            vide = os.path.join(tmp, "vide")
            os.mkdir(vide)
            self.assertEqual(erplibre_target.etat_local(vide), erplibre_target.LIBRE)
            res = subprocess.run(
                ["bash", "-c", f"{erplibre_target._garde_shell(vide)}; echo PASSE"],
                capture_output=True,
                text=True,
            )
            self.assertIn("PASSE", res.stdout)

    def test_la_garde_arrete_un_repertoire_occupe(self):
        import tempfile

        with tempfile.TemporaryDirectory() as tmp:
            plein = os.path.join(tmp, "plein")
            os.mkdir(plein)
            open(os.path.join(plein, "note.txt"), "w").close()
            res = subprocess.run(
                ["bash", "-c", f"{erplibre_target._garde_shell(plein)}; echo PASSE"],
                capture_output=True,
                text=True,
            )
            self.assertEqual(res.returncode, 3)
            self.assertNotIn("PASSE", res.stdout)

    def test_la_copie_distante_cree_le_repertoire_avant_rsync(self):
        """rsync sans `--mkpath` ne crée que le dernier segment."""
        bloc = erplibre_target.bloc_copie(une_cible(), cible_make=MAKE)
        self.assertIn('mkdir -p "$p"', bloc)
        self.assertLess(bloc.index("mkdir -p"), bloc.index("rsync"))


class LeShellFabrique(unittest.TestCase):
    def test_tous_les_blocs_sont_du_shell_valide(self):
        blocs = {
            "sonde": erplibre_target.sonde_shell(CHEMIN),
            "clone": erplibre_target.bloc_clone(
                CHEMIN, git_url=DEPOT, branche="master", cible_make=MAKE
            ),
            "copie": erplibre_target.bloc_copie(une_cible(), cible_make=MAKE),
            "copie_locale": erplibre_target.bloc_local_copie(CHEMIN, cible_make=MAKE),
            "clone_seul": erplibre_target.bloc_clone(
                CHEMIN, git_url=DEPOT, branche="master"
            ),
        }
        for nom, bloc in blocs.items():
            with self.subTest(nom):
                code, erreur = parse(bloc)
                self.assertEqual(code, 0, f"{nom} : {erreur}")

    def test_un_chemin_avec_une_espace_survit(self):
        """Un chemin cité de travers découperait la commande en deux."""
        for bloc in (
            erplibre_target.sonde_shell("/srv/atelier nord/el"),
            erplibre_target.bloc_clone(
                "/srv/atelier nord/el",
                git_url=DEPOT,
                branche="master",
                cible_make=MAKE,
            ),
        ):
            code, erreur = parse(bloc)
            self.assertEqual(code, 0, erreur)

    def test_la_garde_precede_le_clone(self):
        """La garde est rejouée là où l'écriture aura lieu, et AVANT elle :
        entre l'écran et le shell, le temps de retaper un chemin."""
        bloc = erplibre_target.bloc_clone(
            CHEMIN, git_url=DEPOT, branche="master", cible_make=MAKE
        )
        self.assertLess(bloc.index("[ -e "), bloc.index("git clone"))
        self.assertIn(erplibre_target.GARDE, bloc)

    def test_le_clone_seul_ne_lance_aucun_make_et_garde_la_garde(self):
        """Sans cible d'installation, le bloc s'arrête au dépôt : la garde
        reste en tête, aucun `make` ne suit."""
        bloc = erplibre_target.bloc_clone(CHEMIN, git_url=DEPOT, branche="master")
        self.assertNotIn("make", bloc)
        self.assertIn(erplibre_target.GARDE, bloc)
        self.assertLess(bloc.index(erplibre_target.GARDE), bloc.index("git clone"))

    def test_l_installation_est_groupee_par_accolades(self):
        """« cmd && a; b » ne lie que son premier maillon : b tournerait
        après un clone échoué."""
        bloc = erplibre_target.bloc_clone(
            CHEMIN, git_url=DEPOT, branche="master", cible_make=MAKE
        )
        self.assertIn("&& {", bloc)

    def test_la_copie_emporte_le_depot(self):
        """Sans `.git`, l'installation ne sait pas résoudre la branche de
        son manifeste : « make ssh_push » exclut le dépôt, et l'installation
        qui suit s'arrête. La copie d'ici ne l'exclut donc pas."""
        bloc = erplibre_target.bloc_copie(une_cible(), cible_make=MAKE)
        self.assertNotIn("--exclude='.git/'", bloc)
        self.assertNotIn(".git", erplibre_target.EXCLUS)

    def test_la_copie_laisse_le_prive_et_les_environnements(self):
        """`private/` porte le coffre et les identifiants ; les
        environnements virtuels se reconstruisent et pèsent des
        gigaoctets."""
        bloc = erplibre_target.bloc_copie(une_cible(), cible_make=MAKE)
        for exclu in ("private/", ".venv.*/", "addons/"):
            with self.subTest(exclu):
                self.assertIn(exclu, bloc)

    def test_la_source_porte_sa_barre_oblique(self):
        """Sans elle, rsync crée `dst/src/` et l'installation ne trouve
        plus son Makefile."""
        bloc = erplibre_target.bloc_local_copie(
            CHEMIN, source="/tmp/x", cible_make=MAKE
        )
        self.assertIn("/tmp/x/", bloc)

    def test_la_commande_distante_part_en_un_seul_argument(self):
        """Sans la citation, l'interpréteur d'ici découperait la commande et
        ssh n'en recevrait que le premier mot."""
        bloc = erplibre_target.bloc_distant(ALIAS, "echo un deux trois")
        self.assertIn("BatchMode=yes", bloc)
        self.assertIn("'echo un deux trois'", bloc)


class LInstallationPrete(unittest.TestCase):
    """Le transfert de la configuration IA écrit chez un ERPLibre DÉJÀ là :
    la sonde y lit en plus l'environnement Python et l'écrivain, et seul un
    ERPLibre qui porte les trois reçoit quoi que ce soit."""

    def sonder(self, chemin):
        res = subprocess.run(
            ["bash", "-c", erplibre_target.sonde_shell(chemin)],
            capture_output=True,
            text=True,
        )
        return res.returncode, res.stdout

    def test_sans_jeton_rien_n_a_ete_lu(self):
        for sortie in ("", "un message d'erreur", f"{erplibre_target.MARQUE} .git"):
            with self.subTest(sortie):
                self.assertEqual(
                    erplibre_target.lire_installation(0, sortie),
                    erplibre_target.MUET,
                )

    def test_les_verdicts_d_apres_la_sortie(self):
        marque = f"{erplibre_target.MARQUE} .git"
        venv = erplibre_target.VENV
        ecrivain = erplibre_target.ECRIVAIN
        jeton = erplibre_target.JETON
        for lignes, attendu in (
            ([jeton], erplibre_target.ABSENTE),
            ([erplibre_target.PLEIN, jeton], erplibre_target.ABSENTE),
            ([marque, jeton], erplibre_target.INCOMPLETE),
            ([marque, venv, jeton], erplibre_target.TROP_ANCIENNE),
            ([marque, ecrivain, jeton], erplibre_target.INCOMPLETE),
            ([marque, venv, ecrivain, jeton], erplibre_target.PRETE),
        ):
            with self.subTest(lignes):
                self.assertEqual(
                    erplibre_target.lire_installation(0, "\n".join(lignes)),
                    attendu,
                )

    def test_les_lignes_neuves_ne_changent_pas_le_verdict_de_la_pose(self):
        """Un chemin qui porte un ERPLibre prêt reste occupé pour la pose."""
        sortie = (
            f"{erplibre_target.MARQUE} .git\n{erplibre_target.PLEIN}\n"
            f"{erplibre_target.VENV}\n{erplibre_target.ECRIVAIN}\n"
            f"{erplibre_target.JETON}\n"
        )
        self.assertEqual(
            erplibre_target.lire_sonde(0, sortie), erplibre_target.ERPLIBRE
        )
        self.assertEqual(erplibre_target.marqueurs_vus(sortie), [".git"])

    def test_la_sonde_executee_rend_chaque_verdict(self):
        import tempfile

        with tempfile.TemporaryDirectory() as tmp:
            vide = os.path.join(tmp, "vide")
            os.mkdir(vide)
            clone = os.path.join(tmp, "clone")
            os.makedirs(os.path.join(clone, ".git"))
            installees = {}
            for nom, ecrivain in (
                ("prete", "    def set_config_value(self, keys, value):\n"),
                ("ancienne", "    def get_config_value(self, keys):\n"),
            ):
                racine = os.path.join(tmp, nom)
                os.makedirs(os.path.join(racine, ".git"))
                os.makedirs(os.path.join(racine, ".venv.erplibre", "bin"))
                python = os.path.join(racine, erplibre_target.VENV_PYTHON)
                with open(python, "w", encoding="utf-8") as fh:
                    fh.write("#!/bin/sh\n")
                os.chmod(python, 0o755)
                os.makedirs(os.path.join(racine, "script", "config"))
                with open(
                    os.path.join(racine, erplibre_target.ECRIVAIN_FICHIER),
                    "w",
                    encoding="utf-8",
                ) as fh:
                    fh.write(ecrivain)
                installees[nom] = racine
            for chemin, attendu in (
                (os.path.join(tmp, "rien"), erplibre_target.ABSENTE),
                (vide, erplibre_target.ABSENTE),
                (clone, erplibre_target.INCOMPLETE),
                (installees["ancienne"], erplibre_target.TROP_ANCIENNE),
                (installees["prete"], erplibre_target.PRETE),
            ):
                with self.subTest(os.path.basename(chemin)):
                    self.assertEqual(
                        erplibre_target.lire_installation(*self.sonder(chemin)),
                        attendu,
                    )

    def test_meme_installation_voit_a_travers_un_lien_et_le_tilde(self):
        import tempfile
        from unittest.mock import patch

        with tempfile.TemporaryDirectory() as home:
            arbre = os.path.join(home, "el")
            os.mkdir(arbre)
            lien = os.path.join(home, "lien")
            os.symlink(arbre, lien)
            autre = os.path.join(home, "autre")
            os.mkdir(autre)
            with patch.dict(os.environ, {"HOME": home}):
                self.assertTrue(erplibre_target.meme_installation(lien, arbre))
                self.assertTrue(erplibre_target.meme_installation("~/el", arbre))
                self.assertFalse(erplibre_target.meme_installation(autre, arbre))


class LIdentiteDuChemin(unittest.TestCase):
    """Un alias de `~/.ssh/config` peut mener à cette machine et à ce
    checkout : la sonde imprime l'identité de ce qu'elle a lu, et seule une
    identité COMPLÈTE et égale à celle d'ici désigne cette installation.

    Les identifiants sont inventés ; la sonde exécutée, elle, lit ceux de la
    machine qui lance la suite et les compare à `identite_locale`."""

    MACHINE = "0123456789abcdef0123456789abcdef"
    AMORCE = "00000000-0000-4000-8000-000000000001"
    INODE = "2049:4242"

    def sortie(self, *lignes, jeton=True):
        fin = [erplibre_target.JETON] if jeton else []
        return "\n".join(list(lignes) + fin) + "\n"

    def complete(self):
        return {"machine": self.MACHINE, "amorce": self.AMORCE, "inode": self.INODE}

    def test_l_identite_se_lit_ligne_par_ligne(self):
        marques = erplibre_target.IDENTITE
        sortie = self.sortie(
            f"{erplibre_target.MARQUE} .git",
            f"{marques['machine']} {self.MACHINE}",
            f"{marques['amorce']} {self.AMORCE}",
            f"{marques['inode']} {self.INODE}",
            "EL_INCONNU rien",
        )
        self.assertEqual(erplibre_target.identite(sortie), self.complete())

    def test_sans_jeton_aucune_identite(self):
        sortie = self.sortie(
            f"{erplibre_target.IDENTITE['machine']} {self.MACHINE}", jeton=False
        )
        self.assertEqual(erplibre_target.identite(sortie), {})
        self.assertEqual(erplibre_target.identite(None), {})

    def test_les_lignes_d_identite_ne_changent_pas_les_verdicts(self):
        marques = erplibre_target.IDENTITE
        sortie = self.sortie(
            f"{marques['machine']} {self.MACHINE}",
            f"{marques['inode']} {self.INODE}",
        )
        self.assertEqual(erplibre_target.lire_sonde(0, sortie), erplibre_target.LIBRE)
        self.assertEqual(
            erplibre_target.lire_installation(0, sortie), erplibre_target.ABSENTE
        )

    def test_l_identite_locale_se_lit_par_les_fonctions_injectees(self):
        class Stat:
            st_dev = 2049
            st_ino = 4242

        def lire(fichiers):
            def lecteur(chemin):
                if chemin not in fichiers:
                    raise FileNotFoundError(chemin)
                return fichiers[chemin]

            return lecteur

        etc, dbus = erplibre_target.MACHINE_ID
        boot = erplibre_target.BOOT_ID
        for nom, fichiers, attendu in (
            (
                "etc",
                {etc: self.MACHINE + "\n", boot: self.AMORCE + "\n"},
                self.complete(),
            ),
            (
                "etc_vide_puis_dbus",
                {etc: "", dbus: self.MACHINE, boot: self.AMORCE},
                self.complete(),
            ),
            (
                "sans_machine_id",
                {boot: self.AMORCE},
                {"amorce": self.AMORCE, "inode": self.INODE},
            ),
        ):
            with self.subTest(nom):
                self.assertEqual(
                    erplibre_target.identite_locale(
                        CHEMIN, lire=lire(fichiers), stat=lambda c: Stat()
                    ),
                    attendu,
                )

        def stat_absent(chemin):
            raise FileNotFoundError(chemin)

        self.assertNotIn(
            "inode",
            erplibre_target.identite_locale(CHEMIN, lire=lire({}), stat=stat_absent),
        )

    def test_seule_une_identite_complete_et_egale_refuse(self):
        ici = self.complete()
        self.assertTrue(erplibre_target.meme_identite(dict(ici), ici))
        for nom, change in (
            ("sans_machine_id", {"machine": None}),
            ("vm_clonee", {"amorce": "00000000-0000-4000-8000-000000000002"}),
            ("autre_repertoire", {"inode": "2049:4243"}),
            ("autre_machine", {"machine": "f" * 32}),
        ):
            with self.subTest(nom):
                la_bas = {k: v for k, v in {**ici, **change}.items() if v}
                self.assertFalse(erplibre_target.meme_identite(la_bas, ici))
        self.assertFalse(erplibre_target.meme_identite({}, {}))

    def test_la_sonde_executee_rend_l_identite_d_ici(self):
        """Le même répertoire, atteint par un lien, a l'identité que Python
        calcule ici ; un répertoire voisin a un autre inode."""
        import tempfile

        with tempfile.TemporaryDirectory() as tmp:
            arbre = os.path.join(tmp, "arbre")
            os.mkdir(arbre)
            lien = os.path.join(tmp, "lien")
            os.symlink(arbre, lien)
            autre = os.path.join(tmp, "autre")
            os.mkdir(autre)
            ici = erplibre_target.identite_locale(arbre)
            for chemin, meme in ((arbre, True), (lien, True), (autre, False)):
                with self.subTest(os.path.basename(chemin)):
                    res = subprocess.run(
                        ["bash", "-c", erplibre_target.sonde_shell(chemin)],
                        capture_output=True,
                        text=True,
                    )
                    vue = erplibre_target.identite(res.stdout)
                    self.assertEqual(vue.get("inode") == ici["inode"], meme)
                    for cle in ("machine", "amorce"):
                        self.assertEqual(vue.get(cle), ici.get(cle))

    def test_cdpath_ne_detourne_pas_l_inode_d_un_chemin_relatif(self):
        """Un `CDPATH` exporté qui porte un répertoire du même nom ne change
        ni le répertoire lu ni la forme « périphérique:inode »."""
        import tempfile

        with tempfile.TemporaryDirectory() as tmp:
            ici_rep = os.path.join(tmp, "ici")
            leurre = os.path.join(tmp, "leurre")
            os.makedirs(os.path.join(ici_rep, "erp"))
            os.makedirs(os.path.join(leurre, "erp"))
            attendu = erplibre_target.identite_locale(os.path.join(ici_rep, "erp"))
            res = subprocess.run(
                ["bash", "-c", erplibre_target.sonde_shell("erp")],
                capture_output=True,
                text=True,
                cwd=ici_rep,
                env={**os.environ, "CDPATH": leurre},
            )
            self.assertEqual(
                erplibre_target.identite(res.stdout).get("inode"),
                attendu["inode"],
            )

    def test_la_sonde_reste_un_shell_valide(self):
        self.assertEqual(parse(erplibre_target.sonde_shell(CHEMIN)), (0, ""))
        self.assertEqual(parse(erplibre_target.sonde_shell("~/erplibre")), (0, ""))


class LaRedaction(unittest.TestCase):
    def test_le_resume_ne_nomme_ni_l_alias_ni_le_chemin(self):
        """Le détecteur du dépôt reconnaît les adresses, les courriels et
        les chemins de compte, et ne voit passer NI un alias SSH NI un nom
        d'hôte nu : seule la structure protège ces noms."""
        resume = erplibre_target.resume(une_cible())
        self.assertIn("cible-1", resume)
        self.assertNotIn(ALIAS, resume)
        self.assertNotIn(CHEMIN, resume)

    def test_une_cible_locale_se_distingue_sans_se_nommer(self):
        self.assertIn("local", erplibre_target.resume(une_cible(alias="")))


class LesClesDePanne(unittest.TestCase):
    def test_la_garde_est_traduite(self):
        self.assertIn(erplibre_target.GARDE, TRANSLATIONS)


if __name__ == "__main__":
    unittest.main()
