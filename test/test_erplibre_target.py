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

Enfin, ce qui désigne une machine reste à l'écran : `lieu` y dit où est la
cible, et rien ne l'écrit ailleurs.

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


class LeRepertoireIllisible(unittest.TestCase):
    """Un répertoire en 0333 — écriture et traversée, sans lecture — porte
    des fichiers que `ls -A` ne peut pas lister. Le lire comme vide
    autoriserait la pose à écrire par-dessus : la sonde le dit PLEIN, la
    garde y sort en 3, et le verdict local le dit MUET. Les trois refusent."""

    def setUp(self):
        import tempfile

        if os.geteuid() == 0:
            self.skipTest("root lit un répertoire sans droit de lecture")
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.chemin = os.path.join(tmp.name, "ferme")
        os.mkdir(self.chemin)
        open(os.path.join(self.chemin, "notes.txt"), "w").close()
        os.chmod(self.chemin, 0o333)
        # Rendu lisible avant le nettoyage du répertoire temporaire.
        self.addCleanup(os.chmod, self.chemin, 0o755)

    def test_la_sonde_le_dit_occupe(self):
        res = subprocess.run(
            ["sh", "-c", erplibre_target.sonde_shell(self.chemin)],
            capture_output=True,
            text=True,
        )
        self.assertIn(erplibre_target.PLEIN, res.stdout.split())
        self.assertEqual(
            erplibre_target.lire_sonde(res.returncode, res.stdout),
            erplibre_target.OCCUPE,
        )
        self.assertEqual(erplibre_target.etat_local(self.chemin), erplibre_target.MUET)

    def test_la_garde_y_renonce(self):
        res = subprocess.run(
            ["sh", "-c", f"{erplibre_target._garde_shell(self.chemin)}; echo PASSE"],
            capture_output=True,
            text=True,
        )
        self.assertEqual(res.returncode, 3)
        self.assertNotIn("PASSE", res.stdout)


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
            ("git", 'mkdir -p "${@: -1}/.git"'),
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

    def test_la_reprise_rejoue_sa_garde_avant_d_ecrire(self):
        """La reprise ne rejoue pas la garde d'une pose neuve — l'arbre est
        le sien —, mais la sienne : sans témoin, rien n'est poussé ni
        installé, ici comme chez un alias."""
        for nom, bloc, ecriture in (
            (
                "copie ssh",
                erplibre_target.bloc_reprise(
                    une_cible(), cible_make=MAKE, methode=erplibre_target.COPIE
                ),
                "rsync",
            ),
            (
                "copie locale",
                erplibre_target.bloc_reprise(
                    une_cible(alias=""), cible_make=MAKE, methode=erplibre_target.COPIE
                ),
                "rsync",
            ),
            (
                "clone ssh",
                erplibre_target.bloc_reprise(une_cible(), cible_make=MAKE),
                "make install_os",
            ),
            (
                "clone local",
                erplibre_target.bloc_reprise(une_cible(alias=""), cible_make=MAKE),
                "make install_os",
            ),
        ):
            with self.subTest(nom):
                garde = bloc.index(erplibre_target.GARDE_REPRISE)
                self.assertLess(bloc.index(erplibre_target.TEMOIN_POSE), garde)
                self.assertLess(garde, bloc.index(ecriture))
                self.assertEqual(parse(bloc), (0, ""))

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

    def test_la_garde_imprime_l_avis_recu_puis_le_chemin(self):
        """Le menu passe l'avis traduit ; le shell l'imprime suivi du chemin
        qu'il a jugé, ici comme dans une reprise. Les blancs d'un avis se
        réduisent à des espaces."""
        import tempfile

        avis = "Avis   inventé, l'arbre\nreste :"
        with tempfile.TemporaryDirectory() as tmp:
            plein = os.path.join(tmp, "plein")
            os.mkdir(plein)
            open(os.path.join(plein, "note.txt"), "w").close()
            sans_temoin = une_cible(alias="", path=plein)
            for nom, bloc in (
                (
                    "clone",
                    erplibre_target.bloc_clone(
                        plein, git_url=DEPOT, cible_make=MAKE, avis_garde=avis
                    ),
                ),
                (
                    "copie locale",
                    erplibre_target.bloc_local_copie(
                        plein, cible_make=MAKE, avis_garde=avis
                    ),
                ),
                (
                    "reprise clone",
                    erplibre_target.bloc_reprise(
                        sans_temoin, cible_make=MAKE, avis_garde=avis
                    ),
                ),
                (
                    "reprise copie",
                    erplibre_target.bloc_reprise(
                        sans_temoin,
                        cible_make=MAKE,
                        methode=erplibre_target.COPIE,
                        avis_garde=avis,
                    ),
                ),
            ):
                with self.subTest(nom):
                    res = subprocess.run(
                        ["sh", "-c", bloc], capture_output=True, text=True
                    )
                    self.assertEqual(res.returncode, 3, res.stderr)
                    self.assertEqual(
                        res.stdout, f"Avis inventé, l'arbre reste : {plein}\n"
                    )

    def test_la_copie_distante_cree_le_repertoire_avant_rsync(self):
        """rsync sans `--mkpath` ne crée que le dernier segment."""
        bloc = erplibre_target.bloc_copie(une_cible(), cible_make=MAKE)
        self.assertIn('mkdir -p "$p/.git"', bloc)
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
        for exclu in ("/private/", "/.venv*", "/addons/", "/image_db/"):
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


def rsync_absent():
    import shutil

    return shutil.which("rsync") is None


def poser_arbre(racine, fichiers):
    """Crée chaque fichier de `fichiers` sous `racine`, parents compris."""
    for rel in fichiers:
        chemin = os.path.join(racine, rel)
        os.makedirs(os.path.dirname(chemin), exist_ok=True)
        with open(chemin, "w", encoding="utf-8") as fh:
            fh.write("x\n")


def envoyes(source, exclus):
    """Les fichiers que rsync enverrait de `source`, à blanc : `-n` ne
    touche à rien, et la destination reste un répertoire vide."""
    import shlex
    import tempfile

    with tempfile.TemporaryDirectory() as vers:
        res = subprocess.run(
            ["rsync", "-an", "--out-format=%n"]
            + shlex.split(erplibre_target._options_exclus(exclus))
            + [erplibre_target._pente(source), vers + "/"],
            capture_output=True,
            text=True,
            timeout=120,
        )
    if res.returncode:
        raise AssertionError(res.stderr)
    return {ligne for ligne in res.stdout.splitlines() if not ligne.endswith("/")}


class LaCopieAncree(unittest.TestCase):
    """Les motifs de la copie sont ANCRÉS à la racine du transfert : sans
    ancre, rsync les applique à toute profondeur, et « addons/ » emportait
    `script/addons/`, suivi par le dépôt et appelé par le Makefile. Ce qui
    ne regarde que cette machine — sauvegardes de bases, notes, objets de
    Google Repo, configuration — ne part pas."""

    ENVOYES = (
        "Makefile",
        "odoo_bin.sh",
        ".git/HEAD",
        ".claude/settings.json",
        "script/addons/install_addons.sh",
        "script/cache/garde.py",
        "doc/node_modules.md",
        "script/stream_deck/screenshots/vue.png",
        "doc/artifacts/note.md",
    )
    GARDES = (
        "private/coffre.txt",
        "image_db/base.zip",
        "tasks/todo.md",
        ".repo/manifest.xml",
        "node_modules/paquet/index.js",
        "cache/objet.bin",
        ".aider.chat.history.md",
        ".claude/settings.local.json",
        ".erplibre.error.txt",
        "config.conf",
        ".erplibre-state.json",
        ".venv.erplibre/bin/python",
        "odoo18.0/odoo-bin",
        "addons/racine.py",
        "script/__pycache__/x.cpython-312.pyc",
        "script/vieux.pyc",
        "script/OCA_outils/outil.py",
        "docker-compose.override.yml",
        "journal.log",
        "script/todo/trace.log",
        "screenshots/ecran.png",
        "screencasts/film.webm",
        "artifacts/paquet.zip",
        ".erplibre-mise-refus",
    )

    def setUp(self):
        import tempfile

        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.source = os.path.join(self.tmp.name, "src")
        poser_arbre(self.source, self.ENVOYES + self.GARDES)
        with open(
            os.path.join(self.source, erplibre_target.LISTE_REPO),
            "w",
            encoding="utf-8",
        ) as fh:
            fh.write("odoo18.0/addons/OCA_web\nscript/OCA_outils\n")

    def test_chaque_motif_hors_des_caches_est_ancre(self):
        for motif in erplibre_target.EXCLUS:
            with self.subTest(motif):
                if motif in ("__pycache__/", "*.pyc", "*.log"):
                    continue
                self.assertTrue(motif.startswith("/"), motif)

    def test_les_checkouts_de_repo_s_ajoutent_sans_doublon(self):
        exclus = erplibre_target.exclusions(self.source)
        self.assertEqual(exclus[: len(erplibre_target.EXCLUS)], erplibre_target.EXCLUS)
        self.assertEqual(
            exclus[len(erplibre_target.EXCLUS) :], ("/script/OCA_outils/",)
        )
        self.assertEqual(
            erplibre_target.exclusions(self.source, lire=self._illisible),
            erplibre_target.EXCLUS,
        )

    @staticmethod
    def _illisible(chemin):
        raise FileNotFoundError(chemin)

    @unittest.skipIf(rsync_absent(), "rsync absent")
    def test_rsync_envoie_l_arbre_et_garde_ce_qui_est_d_ici(self):
        vus = envoyes(self.source, erplibre_target.exclusions(self.source))
        for rel in self.ENVOYES:
            with self.subTest(envoye=rel):
                self.assertIn(rel, vus)
        for rel in self.GARDES:
            with self.subTest(garde=rel):
                self.assertNotIn(rel, vus)

    @unittest.skipIf(rsync_absent(), "rsync absent")
    def test_tout_fichier_suivi_hors_de_private_part(self):
        """L'épreuve sur CE dépôt : rsync à blanc depuis sa racine, comparé
        à `git ls-files`. Seul `private/` en est retenu, exprès."""
        racine = os.path.normpath(os.path.join(os.path.dirname(__file__), ".."))
        res = subprocess.run(
            ["git", "-C", racine, "ls-files", "-z"],
            capture_output=True,
            text=True,
        )
        if res.returncode:
            self.skipTest("pas un dépôt git")
        suivis = {
            f
            for f in res.stdout.split("\0")
            if f
            and not f.startswith("private/")
            and os.path.lexists(os.path.join(racine, f))
        }
        vus = envoyes(racine, erplibre_target.exclusions(racine))
        self.assertEqual(sorted(suivis - vus), [])


class LHistoriquePrive(unittest.TestCase):
    """La copie emporte `.git`, donc tout son historique : un fichier
    commité sous `private/` y reste lisible même retiré de l'arbre, et
    `EXCLUS` ne l'arrête pas. `prive_en_historique` compte ceux que le dépôt
    public ne versionne pas lui-même."""

    def test_seuls_les_fichiers_d_une_installation_comptent(self):
        sortie = "\n".join(
            [
                "private/.gitignore",
                "",
                "private/__init__.py",
                "private/TODO.md",
                "private/repo/.gitkeep",
                "private/exemple_inventee/notes.md",
                "",
                "private/exemple_inventee/notes.md",
                "script/ailleurs.py",
            ]
        )
        self.assertEqual(
            erplibre_target.prive_en_historique(sortie),
            ["private/exemple_inventee/notes.md"],
        )
        self.assertEqual(erplibre_target.prive_en_historique(""), [])
        self.assertEqual(erplibre_target.prive_en_historique(None), [])

    def test_la_commande_voit_un_fichier_retire_et_une_autre_branche(self):
        """Dans un dépôt temporaire, sans la configuration git du compte :
        un fichier ajouté puis retiré, et un autre commité sur une branche
        que la copie emporte aussi, restent dans l'historique."""
        import shutil
        import tempfile

        if shutil.which("git") is None:
            self.skipTest("git absent")
        racine = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, racine, ignore_errors=True)
        env = dict(
            os.environ,
            GIT_CONFIG_GLOBAL=os.devnull,
            GIT_CONFIG_NOSYSTEM="1",
            GIT_AUTHOR_NAME="essai",
            GIT_AUTHOR_EMAIL="essai@exemple.invalid",
            GIT_COMMITTER_NAME="essai",
            GIT_COMMITTER_EMAIL="essai@exemple.invalid",
        )

        def git(*args):
            subprocess.run(
                ["git", *args], cwd=racine, env=env, check=True, capture_output=True
            )

        git("init", "-q", "-b", "principale")
        poser_arbre(racine, ("private/.gitignore", "private/inventee/a.md"))
        git("add", ".")
        git("commit", "-q", "-m", "a")
        git("rm", "-q", "private/inventee/a.md")
        git("commit", "-q", "-m", "b")
        git("checkout", "-q", "-b", "autre")
        poser_arbre(racine, ("private/inventee/b.md",))
        git("add", ".")
        git("commit", "-q", "-m", "c")
        git("checkout", "-q", "principale")
        res = subprocess.run(
            list(erplibre_target.HISTORIQUE_PRIVE),
            cwd=racine,
            env=env,
            capture_output=True,
            text=True,
            check=True,
        )
        self.assertEqual(
            erplibre_target.prive_en_historique(res.stdout),
            ["private/inventee/a.md", "private/inventee/b.md"],
        )


class LeDepotCopie(unittest.TestCase):
    """La copie emporte `.git` : il doit être un RÉPERTOIRE. Dans un
    worktree lié, c'est un fichier « gitdir: <chemin absolu d'ici> », qui ne
    mène à rien chez la cible ; le lien d'un checkout de Google Repo non
    plus."""

    def test_seul_un_repertoire_git_se_copie(self):
        import tempfile

        with tempfile.TemporaryDirectory() as tmp:
            principal = os.path.join(tmp, "principal")
            os.makedirs(os.path.join(principal, ".git"))
            lie = os.path.join(tmp, "lie")
            os.mkdir(lie)
            with open(os.path.join(lie, ".git"), "w", encoding="utf-8") as fh:
                fh.write("gitdir: /srv/fonderie/depot/.git/worktrees/lie\n")
            lien = os.path.join(tmp, "lien")
            os.mkdir(lien)
            os.symlink(os.path.join(principal, ".git"), os.path.join(lien, ".git"))
            for chemin, attendu in (
                (principal, True),
                (lie, False),
                (lien, False),
                (os.path.join(tmp, "absent"), False),
            ):
                with self.subTest(os.path.basename(chemin)):
                    self.assertEqual(erplibre_target.depot_copiable(chemin), attendu)


class LaPoseSeReprend(unittest.TestCase):
    """Une installation qui échoue — sudo sans terminal, réseau, dépendance
    — laisse un arbre que la garde refuserait ensuite pour toujours. Le
    témoin, posé avant le premier `make` et retiré par le dernier, le
    distingue de l'installation d'un autre : la sonde l'annonce, et le
    menu propose de reprendre."""

    def setUp(self):
        import shutil
        import tempfile

        self.tmp = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.tmp, ignore_errors=True)
        self.bin = os.path.join(self.tmp, "bin")
        os.mkdir(self.bin)
        self.source = os.path.join(self.tmp, "src")
        poser_arbre(self.source, ("Makefile", ".git/HEAD"))
        self.dest = os.path.join(self.tmp, "dest")

    def doublure_make(self, code):
        chemin = os.path.join(self.bin, "make")
        with open(chemin, "w", encoding="utf-8") as fh:
            fh.write(f"#!/bin/sh\nexit {code}\n")
        os.chmod(chemin, 0o755)

    def lancer(self, bloc):
        return subprocess.run(
            ["bash", "-c", bloc],
            capture_output=True,
            text=True,
            env=dict(
                os.environ,
                PATH=self.bin + os.pathsep + os.environ.get("PATH", ""),
            ),
            timeout=60,
        )

    def sonder(self):
        res = self.lancer(erplibre_target.sonde_shell(self.dest))
        return res.stdout

    @unittest.skipIf(rsync_absent(), "rsync absent")
    def test_une_copie_ratee_se_reprend_puis_s_efface(self):
        self.doublure_make(2)
        bloc = erplibre_target.bloc_local_copie(
            self.dest, source=self.source, cible_make=MAKE
        )
        self.assertNotEqual(self.lancer(bloc).returncode, 0)
        self.assertTrue(os.path.exists(os.path.join(self.dest, "Makefile")))
        sortie = self.sonder()
        self.assertEqual(
            erplibre_target.lire_sonde(0, sortie), erplibre_target.ERPLIBRE
        )
        self.assertEqual(erplibre_target.pose_en_attente(sortie), erplibre_target.COPIE)
        self.assertEqual(
            erplibre_target.pose_en_attente_locale(self.dest), erplibre_target.COPIE
        )
        self.assertEqual(
            erplibre_target.lire_installation(0, sortie), erplibre_target.INCOMPLETE
        )
        # Une copie reprise repousse l'arbre : un fichier perdu revient.
        os.unlink(os.path.join(self.dest, "Makefile"))
        reprise = erplibre_target.bloc_reprise(
            une_cible(alias="", path=self.dest),
            cible_make=MAKE,
            methode=erplibre_target.COPIE,
            source=self.source,
        )
        self.assertNotIn(erplibre_target.GARDE, reprise)
        # La reprise échouée garde le témoin, la réussie le retire.
        self.assertNotEqual(self.lancer(reprise).returncode, 0)
        self.assertTrue(os.path.exists(os.path.join(self.dest, "Makefile")))
        self.assertTrue(erplibre_target.pose_en_attente_locale(self.dest))
        self.doublure_make(0)
        self.assertEqual(self.lancer(reprise).returncode, 0)
        self.assertFalse(erplibre_target.pose_en_attente_locale(self.dest))
        self.assertFalse(erplibre_target.pose_en_attente(self.sonder()))

    def doublures_journal(self):
        """`rsync` et `make` qui notent leur appel dans un journal, et un
        `ssh` qui fait lire sa dernière commande par `sh`, comme
        l'interpréteur de connexion d'un compte de la cible. Rend le chemin
        du journal."""
        journal = os.path.join(self.tmp, "journal")
        for nom in ("rsync", "make"):
            chemin = os.path.join(self.bin, nom)
            with open(chemin, "w", encoding="utf-8") as fh:
                fh.write(f'#!/bin/sh\necho {nom} >> "{journal}"\nexit 0\n')
            os.chmod(chemin, 0o755)
        chemin = os.path.join(self.bin, "ssh")
        with open(chemin, "w", encoding="utf-8") as fh:
            fh.write(
                '#!/bin/sh\nfor a in "$@"; do last="$a"; done\nexec sh -c "$last"\n'
            )
        os.chmod(chemin, 0o755)
        return journal

    def lancer_chez(self, bloc, home):
        return subprocess.run(
            ["bash", "-c", bloc],
            capture_output=True,
            text=True,
            env=dict(
                os.environ,
                HOME=home,
                PATH=self.bin + os.pathsep + os.environ.get("PATH", ""),
            ),
            timeout=60,
        )

    def test_une_reprise_sans_temoin_n_ecrit_rien(self):
        """Entre la sonde et l'exécution, l'installation a pu finir ailleurs
        ou l'alias mener à une autre machine : sans témoin, la reprise sort
        en 3 avant rsync et avant tout `make`. Avec lui, elle pousse puis
        installe, et le dernier `make` retire le témoin."""
        journal = self.doublures_journal()
        home = os.path.join(self.tmp, "home")
        for alias, chemin, racine in (
            ("", self.dest, self.dest),
            (ALIAS, "~/el", os.path.join(home, "el")),
        ):
            for methode in (erplibre_target.COPIE, erplibre_target.CLONE):
                with self.subTest(alias=alias, methode=methode):
                    poser_arbre(racine, ("Makefile", ".git/HEAD"))
                    temoin = os.path.join(racine, erplibre_target.TEMOIN_POSE)
                    if os.path.exists(journal):
                        os.unlink(journal)
                    bloc = erplibre_target.bloc_reprise(
                        une_cible(alias=alias, path=chemin),
                        cible_make=MAKE,
                        methode=methode,
                        source=self.source,
                    )
                    res = self.lancer_chez(bloc, home)
                    self.assertEqual(res.returncode, 3, res.stderr)
                    self.assertIn(erplibre_target.GARDE_REPRISE, res.stdout)
                    self.assertFalse(os.path.exists(journal))
                    with open(temoin, "w", encoding="utf-8") as fh:
                        fh.write(f"{methode}\n")
                    res = self.lancer_chez(bloc, home)
                    self.assertEqual(res.returncode, 0, res.stderr)
                    with open(journal, encoding="utf-8") as fh:
                        appels = fh.read().split()
                    attendus = ["make", "make"]
                    if methode == erplibre_target.COPIE:
                        attendus = ["rsync"] + attendus
                    self.assertEqual(appels, attendus)
                    self.assertFalse(os.path.exists(temoin))

    def test_le_clone_pose_le_temoin_avant_le_premier_make(self):
        bloc = erplibre_target.bloc_clone(
            CHEMIN, git_url=DEPOT, branche="master", cible_make=MAKE
        )
        temoin = bloc.index(erplibre_target.TEMOIN_POSE)
        self.assertLess(bloc.index("git clone"), temoin)
        self.assertLess(temoin, bloc.index("make install_os"))
        self.assertTrue(bloc.rstrip(" ;}").endswith(erplibre_target.TEMOIN_POSE))
        seul = erplibre_target.bloc_clone(CHEMIN, git_url=DEPOT, branche="master")
        self.assertNotIn(erplibre_target.TEMOIN_POSE, seul)

    def test_le_temoin_dit_la_methode_et_la_reprise_la_suit(self):
        """Un clone repris ne relance que les `make` ; un témoin au contenu
        inconnu se lit comme un clone : rien n'est poussé sans le savoir."""
        racine = os.path.join(self.tmp, "el")
        os.makedirs(os.path.join(racine, ".git"))
        temoin = os.path.join(racine, erplibre_target.TEMOIN_POSE)
        for contenu, attendu in (
            ("clone\n", erplibre_target.CLONE),
            ("copie\n", erplibre_target.COPIE),
            ("", erplibre_target.CLONE),
            ("autre chose\n", erplibre_target.CLONE),
        ):
            with self.subTest(contenu=contenu):
                with open(temoin, "w", encoding="utf-8") as fh:
                    fh.write(contenu)
                self.assertEqual(
                    erplibre_target.pose_en_attente_locale(racine), attendu
                )
                sortie = self.lancer(erplibre_target.sonde_shell(racine)).stdout
                self.assertEqual(erplibre_target.pose_en_attente(sortie), attendu)
        clone = erplibre_target.bloc_reprise(une_cible(), cible_make=MAKE)
        self.assertNotIn("rsync", clone)
        self.assertIn("make install_os", clone)

    def test_sans_jeton_aucune_pose_en_attente(self):
        self.assertFalse(erplibre_target.pose_en_attente(erplibre_target.EN_ATTENTE))
        self.assertFalse(erplibre_target.pose_en_attente(None))


class LeShellDistant(unittest.TestCase):
    """sshd fait lire la commande par l'interpréteur de CONNEXION du compte,
    qui peut être fish ou tcsh. Le bloc part donc dans « sh -c '…' », que
    tous lisent ; et l'installation a un terminal, sans lequel sudo ne peut
    pas demander son mot de passe."""

    def commande_recue(self, ligne):
        """La commande que l'interpréteur de là-bas reçoit de `ligne`."""
        import shlex

        argv = shlex.split(ligne)
        self.assertEqual(argv[0], "ssh")
        return argv[-1]

    def test_le_bloc_part_dans_sh_c(self):
        import shlex

        sonde = erplibre_target.sonde_shell("~/erplibre")
        recue = self.commande_recue(erplibre_target.bloc_distant(ALIAS, sonde))
        self.assertEqual(shlex.split(recue), ["sh", "-c", sonde])

    def test_un_interpreteur_posix_rend_le_jeton(self):
        recue = self.commande_recue(
            erplibre_target.bloc_distant(ALIAS, erplibre_target.sonde_shell(CHEMIN))
        )
        res = subprocess.run(["sh", "-c", recue], capture_output=True, text=True)
        self.assertEqual(
            erplibre_target.lire_sonde(0, res.stdout), erplibre_target.LIBRE
        )

    def test_aucun_bloc_ne_porte_ce_que_fish_ou_tcsh_relirait(self):
        """fish lit une barre oblique inverse jusque dans les apostrophes,
        tcsh refuse un saut de ligne entre elles."""
        for nom, bloc in (
            ("sonde", erplibre_target.sonde_shell("~/erplibre")),
            (
                "clone",
                erplibre_target.bloc_clone(CHEMIN, git_url=DEPOT, cible_make=MAKE),
            ),
            ("prepare", erplibre_target._prepare_copie(CHEMIN)),
            (
                "reprise",
                erplibre_target.bloc_reprise(une_cible(alias=""), cible_make=MAKE),
            ),
            ("garde de reprise", erplibre_target._garde_reprise("~/erplibre")),
            (
                "garde traduite",
                erplibre_target.bloc_distant(
                    ALIAS,
                    erplibre_target._prepare_copie(
                        CHEMIN, TRANSLATIONS[erplibre_target.GARDE]["fr"]
                    ),
                ),
            ),
            (
                "reprise traduite",
                erplibre_target.bloc_reprise(
                    une_cible(),
                    cible_make=MAKE,
                    avis_garde=TRANSLATIONS[erplibre_target.GARDE_REPRISE]["fr"],
                ),
            ),
            (
                "avis sur deux lignes",
                erplibre_target._garde_reprise("~/el", "une\nphrase"),
            ),
        ):
            with self.subTest(nom):
                self.assertNotIn("\\", bloc)
                self.assertNotIn("\n", bloc)

    def test_l_installation_distante_a_un_terminal(self):
        import shlex

        bloc = erplibre_target.bloc_copie(une_cible(), cible_make=MAKE)
        prepare, _, reste = bloc.partition(" && rsync ")
        self.assertNotIn(" -t ", prepare)
        installation = reste.partition(" && ")[2].strip("{}; ")
        self.assertEqual(
            shlex.split(installation)[:4], ["ssh", "-o", "BatchMode=yes", "-t"]
        )
        self.assertIn("make install_os", installation)
        self.assertNotIn("-t", shlex.split(erplibre_target.bloc_distant(ALIAS, "true")))


class LePlancherPostgreSQL(unittest.TestCase):
    """install_os reçoit le PostgreSQL qu'exige la version d'Odoo que la cible
    installe, et non celui du `.odoo-version` que la copie apporte de la
    source."""

    def test_la_cible_make_fixe_le_plancher(self):
        from unittest.mock import patch

        demandees = []

        def requise(version, catalogue=None):
            demandees.append(version)
            return 21

        with patch("script.todo.version_manager.postgresql_requise", requise):
            for nom, bloc in (
                ("copie", erplibre_target.bloc_copie(une_cible(), cible_make=MAKE)),
                (
                    "clone",
                    erplibre_target.bloc_reprise(une_cible(), cible_make=MAKE),
                ),
            ):
                with self.subTest(nom):
                    self.assertIn("make install_os PG_VERSION=21 && ", bloc)
        self.assertEqual(set(demandees), {"18.0"})

    def test_le_catalogue_reel_exige_18_pour_odoo_18(self):
        """Le catalogue se lit dans le checkout, même hors de sa racine."""
        import tempfile

        ici = os.getcwd()
        with tempfile.TemporaryDirectory() as ailleurs:
            os.chdir(ailleurs)
            try:
                bloc = erplibre_target.bloc_copie(une_cible(), cible_make=MAKE)
            finally:
                os.chdir(ici)
        self.assertIn("make install_os PG_VERSION=18 && make install_odoo_18", bloc)

    def test_sans_exigence_la_commande_reste_nue(self):
        from unittest.mock import patch

        with patch(
            "script.todo.version_manager.postgresql_requise", return_value=None
        ):
            bloc = erplibre_target.bloc_copie(une_cible(), cible_make=MAKE)
        self.assertIn("make install_os && make install_odoo_18", bloc)
        self.assertNotIn("PG_VERSION", bloc)
        self.assertNotIn(
            "PG_VERSION",
            erplibre_target.bloc_copie(
                une_cible(), cible_make="install_odoo_all_version"
            ),
        )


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


class LaCopieHorsDeLaSource(unittest.TestCase):
    """Une copie locale vers cet arbre ou sous lui y pousserait l'arbre en
    lui-même : « rsync -a ./ sous-chemin/ » recopie l'arbre dans l'arbre."""

    def test_l_arbre_et_ce_qui_est_dessous_sont_dans_la_source(self):
        import tempfile

        with tempfile.TemporaryDirectory() as tmp:
            source = os.path.join(tmp, "src")
            os.makedirs(os.path.join(source, "sous"))
            lien = os.path.join(tmp, "lien")
            os.symlink(os.path.join(source, "sous"), lien)
            for chemin, attendu in (
                (source, True),
                (source + "/", True),
                (os.path.join(source, "erplibre2"), True),
                (os.path.join(source, "a", "b"), True),
                (os.path.join(lien, "x"), True),
                (os.path.join(source, "..", "src", "x"), True),
                (source + "2", False),
                (tmp, False),
                (os.path.join(tmp, "ailleurs"), False),
            ):
                with self.subTest(chemin=chemin):
                    self.assertEqual(
                        erplibre_target.dans_la_source(chemin, source), attendu
                    )


class LaRedaction(unittest.TestCase):
    def test_le_lieu_dit_l_alias_et_le_chemin_a_l_ecran(self):
        """`lieu` est pour l'écran : la forme de scp, et le chemin seul sur
        cette machine."""
        self.assertEqual(erplibre_target.lieu(une_cible()), f"{ALIAS}:{CHEMIN}")
        self.assertEqual(erplibre_target.lieu(une_cible(alias="")), CHEMIN)
        self.assertNotIn("cible-1", erplibre_target.lieu(une_cible()))


class LesClesDePanne(unittest.TestCase):
    def test_la_garde_est_traduite(self):
        self.assertIn(erplibre_target.GARDE, TRANSLATIONS)

    def test_la_garde_de_reprise_est_traduite(self):
        self.assertIn(erplibre_target.GARDE_REPRISE, TRANSLATIONS)


if __name__ == "__main__":
    unittest.main()
